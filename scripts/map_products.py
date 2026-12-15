"""Map marketplace products to card rows through the TCGdex id bridge.

    .venv/Scripts/python.exe scripts/map_products.py --dry-run   # counts only
    .venv/Scripts/python.exe scripts/map_products.py             # writes
    .venv/Scripts/python.exe scripts/map_products.py --report    # current state
    .venv/Scripts/python.exe scripts/map_products.py --db COPY --dry-run

Run --dry-run first: it reports how many products map by id, how many need the
printing tiebreak, and how many would stay unmapped, without writing anything.
Safe to re-run; only rows this step owns (`unmapped`/`mapped`) are written.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from packages.common import db  # noqa: E402
from services.workers.mapping import map_products, mapping_report  # noqa: E402


def print_report(conn) -> None:
    rows = mapping_report(conn)
    if not rows:
        print("no market products yet")
        return
    for entry in rows:
        print(
            f"{entry['source_id']:18s} {entry['status']:9s} "
            f"{entry['method']:16s} {entry['n']:>9,}"
        )


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Map market products to card rows")
    ap.add_argument("--dry-run", action="store_true", help="count outcomes, write nothing")
    ap.add_argument("--report", action="store_true", help="print current mapping state and exit")
    ap.add_argument("--db", metavar="PATH", help="database to read (default: data/db/cardsignal.db)")
    args = ap.parse_args(argv)

    conn = db.connect(Path(args.db) if args.db else None)

    if args.report:
        print_report(conn)
        conn.close()
        return 0

    db.apply_migrations(conn)
    db.sync_sources(conn)

    totals = map_products(conn, dry_run=args.dry_run)
    print(
        f"mapped {totals['mapped']:,}  unmapped {totals['unmapped']:,}  "
        f"rows written {totals['updated']:,}"
        + ("   (dry run)" if args.dry_run else "")
    )
    for source_id, counts in sorted(totals["per_source"].items()):
        detail = " | ".join(
            f"{outcome} {n:,}" for outcome, n in sorted(counts.items(), key=lambda kv: -kv[1])
        )
        print(f"  {source_id:18s} {detail}")
    if not args.dry_run:
        print()
        print_report(conn)
    conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
