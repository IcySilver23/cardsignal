"""Backup and restore the owner's card collection.

The collection lives in the `holding` table of the local SQLite database. To keep a
database reset, migration mistake or accidental table wipe from losing it, every add
and remove also writes a small JSON backup atomically. If the table is empty on a
normal read and the backup has cards, the rows are restored into the database.

The backup path follows the database file: the live database at `data/db/cardsignal.db`
writes `data/backups/collection.json`, so removing or recreating the database folder's
file does not remove the backup. Tests use a temporary database, so their backup stays
beside that temporary file. Set `CARDSIGNAL_COLLECTION_BACKUP` to choose another path.
"""

from __future__ import annotations

import json
import logging
import os
import threading
from pathlib import Path
from typing import Any

from packages.common import config, db

log = logging.getLogger(__name__)

BACKUP_VERSION = 1
BACKUP_FILENAME = "collection.json"
_SAVE_LOCK = threading.Lock()


def _db_file(conn: Any) -> Path | None:
    """The database file behind a connection, or None for an in-memory database."""
    row = conn.execute("PRAGMA database_list").fetchone()
    if row is None:
        return None
    value = row["file"] if hasattr(row, "keys") and "file" in row.keys() else row[2]
    return Path(value) if value else None


def backup_path(conn: Any = None) -> Path:
    """Where the collection backup lives for the database behind `conn`."""
    override = os.environ.get("CARDSIGNAL_COLLECTION_BACKUP")
    if override:
        return Path(override)
    db_file = _db_file(conn) if conn is not None else None
    if db_file is None:
        db_file = Path(config.DB_PATH)
    db_dir = db_file.resolve().parent
    # Live layout: data/db/cardsignal.db -> data/backups/collection.json.
    base = db_dir.parent if db_dir.name == "db" else db_dir
    return base / "backups" / BACKUP_FILENAME


def _holding_rows(conn: Any) -> list[dict[str, Any]]:
    rows = conn.execute(
        """SELECT h.card_key, c.name, c.set_id, h.paid_usd, h.added_at
             FROM holding h
             LEFT JOIN card c ON c.card_key = h.card_key
            ORDER BY h.added_at, h.card_key"""
    ).fetchall()
    return [dict(row) for row in rows]


def backup_payload(conn: Any) -> dict[str, Any]:
    """The current collection in the same shape as the disk backup file."""
    rows = _holding_rows(conn)
    return {
        "version": BACKUP_VERSION,
        "saved_at": db.utcnow(),
        "count": len(rows),
        "holdings": rows,
    }


def backup_download(conn: Any) -> tuple[str, str]:
    """A dated file name and the JSON text for a collection download."""
    filename = f"cardsignal-collection-{db.utcnow()[:10]}.json"
    text = json.dumps(backup_payload(conn), indent=2, ensure_ascii=False) + "\n"
    return filename, text


def save_collection_backup(conn: Any) -> bool:
    """Write the current holdings to the backup file. Never raises on disk errors."""
    path = backup_path(conn)
    try:
        with _SAVE_LOCK:
            payload = backup_payload(conn)
            path.parent.mkdir(parents=True, exist_ok=True)
            temp = path.with_name(path.name + ".tmp")
            with temp.open("w", encoding="utf-8") as handle:
                json.dump(payload, handle, indent=2, ensure_ascii=False)
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp, path)
        return True
    except (OSError, ValueError) as exc:
        # The database commit already succeeded. A backup failure must not make the
        # add or remove look failed to the page.
        log.warning("collection backup could not be written (%s): %s", path, exc)
        return False


def _insert_entries(conn: Any, entries: list[Any]) -> tuple[int, int, int]:
    """Insert backup entries that exist in the catalogue. Returns added, missing, skipped."""
    restored = 0
    missing = 0
    skipped = 0
    for entry in entries:
        if not isinstance(entry, dict):
            skipped += 1
            continue
        card_key = entry.get("card_key")
        if not isinstance(card_key, str) or not card_key:
            skipped += 1
            continue
        if conn.execute("SELECT 1 FROM card WHERE card_key = ?", (card_key,)).fetchone() is None:
            missing += 1
            continue
        paid = entry.get("paid_usd")
        if paid is not None:
            try:
                paid = float(paid)
            except (TypeError, ValueError):
                paid = None
        added = entry.get("added_at")
        if not isinstance(added, str) or not added:
            added = db.utcnow()
        inserted = conn.execute(
            "INSERT OR IGNORE INTO holding (card_key, paid_usd, added_at) VALUES (?, ?, ?)",
            (card_key, paid, added),
        )
        restored += int(inserted.rowcount or 0)
    return restored, missing, skipped


def restore_if_empty(conn: Any) -> dict[str, Any]:
    """Restore backup holdings into an empty collection table.

    Only cards that exist in the catalogue are inserted: a foreign key failure must
    not stop the whole read. A backup with an empty list stays empty, so a collection
    the owner deliberately cleared is not brought back.
    """
    current = int(conn.execute("SELECT COUNT(*) FROM holding").fetchone()[0])
    if current:
        return {"restored": 0, "reason": "collection not empty"}

    path = backup_path(conn)
    if not path.exists():
        return {"restored": 0, "reason": "no backup"}

    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        log.warning("collection backup could not be read (%s): %s", path, exc)
        return {"restored": 0, "reason": "unreadable backup"}
    entries = payload.get("holdings", []) if isinstance(payload, dict) else []
    if not isinstance(entries, list) or not entries:
        return {"restored": 0, "reason": "backup empty"}

    db_file = _db_file(conn)
    if db_file is None:
        return {"restored": 0, "reason": "database has no file"}

    writer = db.connect(db_file)
    try:
        restored, missing, skipped = _insert_entries(writer, entries)
        writer.commit()
    finally:
        writer.close()

    if restored:
        log.info("restored %d collection card(s) from %s", restored, path)
    return {
        "restored": restored,
        "missing_catalogue": missing,
        "skipped": skipped,
        "backup": str(path),
    }


def restore_from_holdings(conn: Any, entries: list[Any]) -> dict[str, Any]:
    """Add cards from an uploaded backup file to the collection.

    Existing cards stay. Duplicate cards are ignored. Cards not in the current
    catalogue are skipped and counted. The automatic backup file is saved from the
    merged collection so later automatic restores include the uploaded cards.
    """
    restored, missing, skipped = _insert_entries(conn, entries)
    conn.commit()
    save_collection_backup(conn)
    total = int(conn.execute("SELECT COUNT(*) FROM holding").fetchone()[0])
    return {
        "restored": restored,
        "missing_catalogue": missing,
        "skipped": skipped,
        "total": total,
    }
