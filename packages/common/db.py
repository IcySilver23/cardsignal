"""SQLite access helpers.

SQLite in WAL mode holds OLTP state and is Postgres-compatible in shape.
Analytical series live in the parquet lake; this module never pretends SQLite
is the analytical store (see docs/DATABASE_SCHEMA.md §11).
"""

from __future__ import annotations

import contextlib
import sqlite3
import time
from collections.abc import Callable, Iterator
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, TypeVar

from packages.common import config
from packages.common.log import get_logger

log = get_logger(__name__)

# A lock that outlasts `busy_timeout` is retried this many times, doubling the wait
# between attempts (0.5s, 1s, 2s, ... capped at 30s).
LOCK_ATTEMPTS = 7
LOCK_BASE_DELAY = 0.5
LOCK_MAX_DELAY = 30.0

T = TypeVar("T")


def connect(
    path: Path | None = None,
    *,
    readonly: bool = False,
    check_same_thread: bool = True,
) -> sqlite3.Connection:
    """Open the database.

    `check_same_thread=False` exists for the API: FastAPI runs a sync dependency and
    the route that uses it in threadpool workers, and those are not guaranteed to be
    the same thread. Each request still gets its own connection, so nothing is shared
    between threads — SQLite's serialized mode covers the handover.
    """
    config.ensure_dirs()
    db_path = Path(path or config.DB_PATH)
    if readonly:
        conn = sqlite3.connect(
            f"file:{db_path}?mode=ro", uri=True, timeout=30, check_same_thread=check_same_thread
        )
    else:
        conn = sqlite3.connect(db_path, timeout=30, check_same_thread=check_same_thread)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA busy_timeout=30000")
    # Append-only triggers must also fire on the implicit delete that REPLACE
    # performs when it resolves a uniqueness conflict. Without this, a plain
    # `INSERT OR REPLACE INTO price_observation` would rewrite a measured value
    # and never touch trg_po_no_delete (tests/test_append_only.py covers it).
    conn.execute("PRAGMA recursive_triggers=ON")
    return conn


def utcnow() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def is_lock_error(exc: BaseException) -> bool:
    """Is this SQLite's 'database is locked' / 'database table is locked'?"""
    text = str(exc).lower()
    return isinstance(exc, sqlite3.OperationalError) and ("locked" in text or "busy" in text)


def retry_locked(
    action: Callable[[], T],
    *,
    what: str,
    attempts: int = LOCK_ATTEMPTS,
    base_delay: float = LOCK_BASE_DELAY,
    max_delay: float = LOCK_MAX_DELAY,
) -> T:
    """Run a write, waiting out another writer's lock instead of failing the job.

    `busy_timeout` already absorbs a short wait inside SQLite. This is the second
    line of defence for a lock that outlasts it: the archive backfill holds one for
    minutes at a time, and on 2026-12-07 a single such lock ended an hours-long
    catalogue crawl at 73 of 221 sets with `OperationalError: database is locked`.

    The action must be safe to replay after a partial attempt; callers that write
    several statements wrap them in one action and roll back before the retry.
    """
    for attempt in range(1, attempts + 1):
        try:
            return action()
        except sqlite3.OperationalError as exc:
            if attempt >= attempts or not is_lock_error(exc):
                raise
            delay = min(max_delay, base_delay * 2 ** (attempt - 1))
            log.warning(
                "%s: database is locked (attempt %d/%d), retrying in %.1fs",
                what, attempt, attempts, delay,
            )
            time.sleep(delay)
    raise AssertionError("retry_locked: unreachable")  # pragma: no cover


def apply_migrations(conn: sqlite3.Connection) -> list[str]:
    """Apply every migrations/*.sql file in lexical order, once each."""
    conn.execute(
        """CREATE TABLE IF NOT EXISTS schema_migration (
               filename   TEXT PRIMARY KEY,
               applied_at TEXT NOT NULL,
               checksum   TEXT
           )"""
    )
    conn.commit()
    applied = {row["filename"] for row in conn.execute("SELECT filename FROM schema_migration")}
    newly: list[str] = []
    for path in sorted(config.MIGRATIONS_DIR.glob("*.sql")):
        if path.name in applied:
            continue
        log.info("applying migration %s", path.name)
        conn.executescript(path.read_text(encoding="utf-8"))
        conn.execute(
            "INSERT INTO schema_migration (filename, applied_at) VALUES (?, ?)",
            (path.name, utcnow()),
        )
        conn.commit()
        newly.append(path.name)
    return newly


def sync_sources(conn: sqlite3.Connection) -> None:
    """Mirror config/sources.toml into the source table (the availability record)."""
    now = utcnow()
    for src in config.sources().values():
        conn.execute(
            """INSERT INTO source (source_id, name, access_basis, permitted_use, base_url,
                                   rate_limit_per_min, daily_cap, attribution_text, enabled, created_at)
               VALUES (?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(source_id) DO UPDATE SET
                 name=excluded.name, access_basis=excluded.access_basis,
                 permitted_use=excluded.permitted_use, base_url=excluded.base_url,
                 rate_limit_per_min=excluded.rate_limit_per_min,
                 daily_cap=excluded.daily_cap, attribution_text=excluded.attribution_text,
                 enabled=excluded.enabled""",
            (
                src.source_id,
                src.name,
                src.access_basis,
                src.permitted_use,
                src.base_url,
                src.rate_limit_per_min,
                src.daily_cap,
                src.attribution_text,
                1 if src.enabled else 0,
                now,
            ),
        )
    conn.commit()


@contextlib.contextmanager
def ingestion_run(conn: sqlite3.Connection, source_id: str, job_name: str) -> Iterator[sqlite3.Row]:
    """Create and close an ingestion_run row; never leaves a run 'running' on error."""
    def _start() -> int:
        try:
            cur = conn.execute(
                """INSERT INTO ingestion_run (source_id, job_name, started_at, status)
                   VALUES (?,?,?,'running')""",
                (source_id, job_name, utcnow()),
            )
            conn.commit()
        except sqlite3.OperationalError:
            conn.rollback()  # one run row, not one per retry
            raise
        return int(cur.lastrowid)

    run_id = retry_locked(_start, what=f"ingestion_run {job_name} start")
    run: dict[str, Any] = {"run_id": run_id, "status": "ok", "error": None}
    try:
        yield run  # type: ignore[misc]
    except Exception as exc:  # noqa: BLE001 - recorded, then re-raised
        run["status"] = "failed"
        run["error"] = f"{type(exc).__name__}: {exc}"
        raise
    finally:
        def _finish() -> None:
            try:
                conn.execute(
                    """UPDATE ingestion_run
                          SET finished_at=?, status=?, rows_fetched=?, rows_loaded=?,
                              rows_rejected=?, bytes=?, error=?
                        WHERE run_id=?""",
                    (
                        utcnow(),
                        run["status"],
                        run.get("rows_fetched", 0),
                        run.get("rows_loaded", 0),
                        run.get("rows_rejected", 0),
                        run.get("bytes"),
                        run["error"],
                        run_id,
                    ),
                )
                conn.commit()
            except sqlite3.OperationalError:
                conn.rollback()
                raise

        retry_locked(_finish, what=f"ingestion_run {job_name} finish")


def record_issue(
    conn: sqlite3.Connection,
    *,
    severity: str,
    kind: str,
    detail: str,
    run_id: int | None = None,
    source_id: str | None = None,
    product_id: str | None = None,
) -> None:
    conn.execute(
        """INSERT INTO data_quality_issue
             (run_id, source_id, product_id, severity, kind, detail, detected_at)
           VALUES (?,?,?,?,?,?,?)""",
        (run_id, source_id, product_id, severity, kind, detail, utcnow()),
    )


def product_upsert(
    conn: sqlite3.Connection,
    *,
    source_id: str,
    external_id: str,
    printing: str | None,
    product_type: str = "other",
    source_category: str | None = None,
    display_name: str | None = None,
    currency_hint: str | None = None,
) -> str:
    """Return the internal product_id for a (source, external product, printing).

    Unmapped by design: card identity is Phase 2. Capture must not wait for it.
    """
    existing = conn.execute(
        """SELECT product_id FROM market_product
            WHERE source_id=? AND external_id=? AND COALESCE(printing,'')=COALESCE(?,'')
              AND condition IS NULL AND grading_company IS NULL AND grade IS NULL""",
        (source_id, external_id, printing),
    ).fetchone()
    if existing:
        conn.execute(
            "UPDATE market_product SET last_seen_at=? WHERE product_id=?",
            (utcnow(), existing["product_id"]),
        )
        return str(existing["product_id"])

    product_id = f"{source_id}:{external_id}:{printing or 'default'}"
    now = utcnow()
    conn.execute(
        """INSERT INTO market_product
             (product_id, source_id, external_id, card_key, mapping_status, product_type,
              source_category, printing, display_name, first_seen_at, last_seen_at, notes)
           VALUES (?,?,?,NULL,'unmapped',?,?,?,?,?,?,?)
           ON CONFLICT(product_id) DO UPDATE SET last_seen_at=excluded.last_seen_at""",
        (
            product_id,
            source_id,
            external_id,
            product_type,
            source_category,
            printing,
            display_name,
            now,
            now,
            f"currency_hint={currency_hint}" if currency_hint else None,
        ),
    )
    return product_id
