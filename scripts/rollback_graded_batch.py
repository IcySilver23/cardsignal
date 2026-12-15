"""Remove every graded sale stored by one import batch.

    .venv/Scripts/python.exe scripts/rollback_graded_batch.py --batch compsapi-2026-12-14
    .venv/Scripts/python.exe scripts/rollback_graded_batch.py --batch compsapi-2026-12-14 --yes

`graded_sale` is append-only on purpose: its triggers refuse DELETE and UPDATE, because a
sale that was seen should not quietly disappear. The one exception the schema reserves
is a bad import: every row carries the batch it came in, so the whole batch can be
removed together. This script is that exception and nothing else — it removes all rows
of the named batch, drops the two guard triggers inside one transaction, removes the
rows, and puts the triggers back exactly as they were. A partial rollback is not offered.

Without `--yes` it only prints what would go. The script refuses an empty or unknown
batch name. After a rollback, fetch again with the current rules.
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from packages.common import db  # noqa: E402

TRIGGERS = ("trg_graded_no_update", "trg_graded_no_delete")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--batch", required=True, help="the import_batch to remove")
    parser.add_argument("--yes", action="store_true", help="really remove the rows")
    parser.add_argument("--db", default=None, help="database to write")
    args = parser.parse_args(argv)
    if not args.batch.strip():
        parser.error("--batch must not be empty")

    conn = db.connect(Path(args.db) if args.db else None)
    try:
        rows = conn.execute(
            """SELECT card_key, count(*) AS n FROM graded_sale
                WHERE import_batch = ? GROUP BY card_key ORDER BY card_key""",
            (args.batch,),
        ).fetchall()
        total = sum(int(row["n"]) for row in rows)
        if not total:
            print(f"no graded sale came from batch {args.batch!r}; nothing to do")
            return 0
        for row in rows:
            print(f"  {row['card_key']}: {row['n']} sale(s)")
        if not args.yes:
            print(f"{total} sale(s) would be removed from batch {args.batch!r}; pass --yes to do it")
            return 0

        triggers = [
            row["sql"]
            for row in conn.execute(
                "SELECT sql FROM sqlite_master WHERE type = 'trigger' AND name IN (?, ?)",
                TRIGGERS,
            )
        ]
        if len(triggers) != len(TRIGGERS):
            print("refused: the graded_sale guard triggers are missing; nothing removed")
            return 1
        with conn:
            for name in TRIGGERS:
                conn.execute(f"DROP TRIGGER {name}")
            removed = conn.execute(
                "DELETE FROM graded_sale WHERE import_batch = ?", (args.batch,)
            ).rowcount
            for sql in triggers:
                conn.execute(sql)
        print(f"removed {removed} sale(s) from batch {args.batch!r}; the guard triggers are back")
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
