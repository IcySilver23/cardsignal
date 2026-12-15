"""Materialise daily_bar from the parquet lake.

    .venv/Scripts/python.exe scripts/build_bars.py                  # last 400 days, mapped products
    .venv/Scripts/python.exe scripts/build_bars.py --days 1090      # the whole archive
    .venv/Scripts/python.exe scripts/build_bars.py --missing        # only days not built yet
    .venv/Scripts/python.exe scripts/build_bars.py --source tcgcsv_archive --days 30
    .venv/Scripts/python.exe scripts/build_bars.py --product-id 'tcgcsv_archive:86782:Reverse Holofoil' --days 0
    .venv/Scripts/python.exe scripts/build_bars.py --product-ids-file ids.txt --days 0
    .venv/Scripts/python.exe scripts/build_bars.py --report         # what exists now

Only products mapped to a card are built, because a chart is always asked for by
card. The window is replaced, not appended to, so re-running is idempotent; the
lake stays authoritative and this table can be dropped and rebuilt at any time.

`--missing` is what the scheduler's `derive.daily_bars` job runs after a capture: it
builds the captured days `bar_day` has not recorded, so today's price is on the chart
tonight without rebuilding 400 days. `--days` remains the deliberate depth change.

`--product-id` (repeatable) and `--product-ids-file` rebuild only the products named,
at the depth `--days` asks for; `--days 0` is the whole lake. This is how a card whose
only market value sits before the 400-day window gets its own product built deeper,
without rebuilding the other ~90k products and without touching `bar_day`.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from packages.common import config, db  # noqa: E402
from services.workers.bars import (  # noqa: E402
    DEFAULT_DAYS,
    bar_report,
    build_bars,
    build_missing_bars,
    build_product_bars,
)


def print_report(conn) -> None:
    rows = bar_report(conn)
    if not rows:
        print("no daily bars yet")
        return
    for entry in rows:
        print(
            f"{entry['source_id']:18s} {entry['bars']:>10,} bars  "
            f"{entry['products']:>7,} products  "
            f"{entry['first_date']} -> {entry['last_date']}  "
            f"{entry['interpolated'] or 0:>8,} interpolated"
        )


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Build daily_bar from the parquet lake")
    ap.add_argument(
        "--days",
        type=int,
        default=DEFAULT_DAYS,
        help=f"days of history to materialise (default {DEFAULT_DAYS}; 0 = everything held)",
    )
    ap.add_argument(
        "--source",
        action="append",
        dest="sources",
        metavar="SOURCE_ID",
        help="only this source (repeatable; default: every source with mapped products)",
    )
    ap.add_argument("--window-end", metavar="YYYY-MM-DD", help="last bar date to build")
    ap.add_argument(
        "--missing",
        action="store_true",
        help="build only captured days with no bars yet (what the scheduler runs)",
    )
    ap.add_argument(
        "--new-only",
        action="store_true",
        help="give history only to products mapped since the last build (no bars at all)",
    )
    ap.add_argument(
        "--product-id",
        action="append",
        dest="product_ids",
        metavar="ID",
        help="rebuild only this product over the --days window (repeatable)",
    )
    ap.add_argument(
        "--product-ids-file",
        metavar="PATH",
        help="file of product ids, one per line (blank lines and # comments skipped)",
    )
    ap.add_argument("--report", action="store_true", help="print what exists and exit")
    ap.add_argument("--db", metavar="PATH", help="database to write (default: data/db/cardsignal.db)")
    args = ap.parse_args(argv)

    conn = db.connect(Path(args.db) if args.db else None)
    if args.report:
        print_report(conn)
        conn.close()
        return 0

    db.apply_migrations(conn)
    db.sync_sources(conn)

    if not any(config.LAKE_DIR.glob("prices/source=*/date=*")):
        print(f"no lake partitions under {config.LAKE_DIR / 'prices'}")
        conn.close()
        return 1

    def progress(source_id: str, day: str, bars: int, carried: int) -> None:
        print(f"  {source_id:18s} {day}  {bars:>9,} bars  {carried:>8,} carried", flush=True)

    chosen = list(args.product_ids or [])
    if args.product_ids_file:
        with open(args.product_ids_file, encoding="utf-8") as handle:
            chosen += [
                line.strip()
                for line in handle
                if line.strip() and not line.lstrip().startswith("#")
            ]

    if chosen:
        if args.missing or args.new_only:
            print("--product-id is a targeted rebuild; it cannot be combined with --missing or --new-only")
            conn.close()
            return 2
        result = build_product_bars(
            conn,
            chosen,
            days=args.days,
            window_end=args.window_end,
            progress=progress,
        )
        total = result["total"]
        print()
        print(
            f"{total['bars']:,} observed bars + {total['carried']:,} carried"
            f" = {total['bars'] + total['carried']:,} rows in {total['elapsed_s']}s"
            f" for {total['products']:,} of {len(chosen):,} product ids"
        )
        if result["unmapped"]:
            print(f"not built, no card mapping ({len(result['unmapped'])}):")
            for product_id in result["unmapped"]:
                print(f"  {product_id}")
        conn.close()
        return 0

    if args.missing:
        result = build_missing_bars(conn, source_ids=args.sources, progress=progress)
    else:
        result = build_bars(
            conn,
            days=args.days,
            source_ids=args.sources,
            window_end=args.window_end,
            progress=progress,
            only_new=args.new_only,
        )
    total = result["total"]
    print()
    print(
        f"{total['bars']:,} bars ({total['carried']:,} carried) in {total['elapsed_s']}s"
        + (f", {total['pruned']:,} orphan rows dropped" if "pruned" in total else "")
    )
    print_report(conn)
    conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
