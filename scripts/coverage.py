"""Coverage report: what is mapped, what is not and why, and what carries a price.

    .venv/Scripts/python.exe scripts/coverage.py            # everything (reads every bar)
    .venv/Scripts/python.exe scripts/coverage.py --fast      # mapping only (~2 s)
    .venv/Scripts/python.exe scripts/coverage.py --json
    .venv/Scripts/python.exe scripts/coverage.py --db COPY

The same numbers the API serves at `/api/v1/system/coverage`, printed so a mapping run
can be judged without a page: every product is either mapped or unmapped with a stated
reason, and the report fails its own check line if they do not sum to the total.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from packages.common import db  # noqa: E402
from services.api import queries  # noqa: E402
from services.workers.mapping import mapping_report  # noqa: E402


def _pairs(counts: dict[str, int]) -> str:
    return " | ".join(f"{key} {count:,}" for key, count in counts.items()) or "none"


def print_report(conn, *, with_bars: bool) -> int:
    body = queries.coverage(conn, with_bars=with_bars)
    products = body["products"]

    print(f"catalogue: {body['cards']:,} cards | {body['sets']:,} sets "
          f"({body['sets_imported']:,} imported)")
    print(f"products:  {products['total']:,} | mapped {products['mapped']:,} "
          f"({products['mapped_pct']}%) | unmapped {products['unmapped']:,}")
    print(f"  mapped by method:   {_pairs(products['by_method'])}")
    print(f"  unmapped by reason: {_pairs(products['by_reason'])}")
    if products["unmapped_with_id_waiting"]:
        print(f"  {products['unmapped_with_id_waiting']:,} unmapped product(s) already have a "
              f"bridge id - re-run scripts/map_products.py")

    print("\nby source:")
    for entry in mapping_report(conn):
        print(f"  {entry['source_id']:18s} {entry['status']:9s} {entry['method']:18s} "
              f"{entry['n']:>9,}")

    bars = body["bars"]
    if bars:
        print(f"\nbars: {bars['rows']:,} rows {bars['first_date']} -> {bars['last_date']} | "
              f"{bars['cards_with_bars']:,} cards | avg {bars['avg_bars']} bars")
        print(f"  cards 30d {bars['cards_30d']:,} | 60d {bars['cards_60d']:,} | "
              f"90d {bars['cards_90d']:,}")
        print(f"  cards with a USD price {bars['cards_priced']:,} | "
              f"with a 30-bar change {bars['cards_with_change_30d']:,}")
    else:
        print("\nbars: not measured (--fast)")

    total = products["mapped"] + products["unmapped"]
    ok = total == products["total"]
    # ASCII only: this prints to a Windows console whose default code page has no check
    # mark, and a report that crashes on its own last line reports nothing.
    print(f"\ncheck: {products['mapped']:,} + {products['unmapped']:,} = {total:,} "
          f"of {products['total']:,} products {'ok' if ok else 'DOES NOT SUM'}")
    return 0 if ok else 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Report price coverage of the catalogue")
    ap.add_argument("--fast", action="store_true", help="mapping only, skip the bar pass")
    ap.add_argument("--json", action="store_true", help="print the payload the API serves")
    ap.add_argument("--db", metavar="PATH", help="database to read (default: data/db/cardsignal.db)")
    args = ap.parse_args(argv)

    conn = db.connect(Path(args.db) if args.db else None, readonly=True)
    try:
        if args.json:
            print(json.dumps(queries.coverage(conn, with_bars=not args.fast), indent=2))
            return 0
        return print_report(conn, with_bars=not args.fast)
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
