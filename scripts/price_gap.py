"""Where the price gap is, per set: unmapped cards versus mapped cards with no price.

    .venv/Scripts/python.exe scripts/price_gap.py            # every set with a gap
    .venv/Scripts/python.exe scripts/price_gap.py --limit 30 # the worst 30

A card with no USD price is one of these, and they need different work:

* **priced**      — `card_signal` has a row: a USD bar exists for a mapped printing.
* **CM only**     — the card is mapped only to Cardmarket, which quotes EUR. Most of
                    them show that price in euros, labelled, out of the USD totals;
                    the summary names how many do. The rest are rows whose own version
                    Cardmarket does not price (a holofoil row whose product is the
                    plain print, a reverse row with no column of its own), and they
                    have no price at all — the sibling row holds it.
* **to build**    — a TCGplayer product is mapped but no signal exists: the build has
                    not run since the mapping, or the lake never carried an
                    observation for that product.
* **unmapped**    — no marketplace product points at the card at all: either the
                    marketplace does not sell it, or the id bridge does not know it.

Read-only. Aggregated in Python over a few small scans: a four-way join against 12.6M
bars per card takes minutes for a table.
"""

from __future__ import annotations

import argparse
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from packages.common import db  # noqa: E402
from services.api.queries import EUR_PRICE_EXISTS  # noqa: E402

CARDS = """
SELECT c.card_key, c.set_id, COALESCE(s.name, c.set_id) AS set_name
  FROM card c
  LEFT JOIN card_set s ON s.set_id = c.set_id AND s.lang = c.lang
"""

PRICED = "SELECT card_key FROM card_signal"

# Which currency a card could be priced in follows from its source, not its bars:
# TCGplayer's two feeds quote USD, Cardmarket quotes EUR and nothing else. Probing
# 12.6M bars per product to prove it took four minutes; this is a fact about the source.
USD_MAPPED = """
SELECT DISTINCT card_key FROM market_product
 WHERE card_key IS NOT NULL AND mapping_status <> 'unmapped'
   AND source_id IN ('tcgcsv_archive', 'tcgcsv_live')
"""

CM_MAPPED = """
SELECT DISTINCT card_key FROM market_product
 WHERE card_key IS NOT NULL AND mapping_status <> 'unmapped'
   AND source_id = 'cardmarket_files'
"""

# Of those, the cards the page actually prices: the row's own basis must have a bar.
CM_SHOWN = f"SELECT c.card_key FROM card c WHERE {EUR_PRICE_EXISTS}"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Per-set price gap: unmapped vs unbuilt")
    ap.add_argument("--limit", type=int, default=0, help="show only the worst N sets")
    ap.add_argument("--db", metavar="PATH", help="database to read")
    args = ap.parse_args(argv)

    conn = db.connect(Path(args.db) if args.db else None, readonly=True)
    priced_keys = {row[0] for row in conn.execute(PRICED)}
    usd_keys = {row[0] for row in conn.execute(USD_MAPPED)}
    cm_keys = {row[0] for row in conn.execute(CM_MAPPED)}
    cm_shown = {row[0] for row in conn.execute(CM_SHOWN)}

    per_set: dict[str, list] = defaultdict(lambda: [None, 0, 0, 0, 0, 0])
    cm_only_keys: set[str] = set()
    for row in conn.execute(CARDS):
        bucket = per_set[row["set_id"]]
        bucket[0] = row["set_name"]
        bucket[1] += 1
        key = row["card_key"]
        if key in priced_keys:
            bucket[2] += 1
        elif key not in usd_keys and key in cm_keys:
            bucket[3] += 1
            cm_only_keys.add(key)
        elif key in usd_keys:
            bucket[4] += 1
        else:
            bucket[5] += 1
    conn.close()

    per_set = {name: b for name, b in per_set.items() if b[1] > b[2]}
    ordered = sorted(per_set.items(), key=lambda kv: (-(kv[1][1] - kv[1][2]), kv[0]))
    shown = ordered[: args.limit] if args.limit else ordered

    print(f"{'set':8s} {'name':30s} {'cards':>6s} {'priced':>7s} {'CM':>4s} "
          f"{'to build':>9s} {'unmapped':>9s} {'gap':>6s}")
    print("-" * 92)
    for set_id, b in shown:
        print(f"{set_id:8s} {b[0][:30]:30s} {b[1]:6d} {b[2]:7d} {b[3]:4d} "
              f"{b[4]:9d} {b[5]:9d} {b[1] - b[2]:6d}")

    cards = sum(b[1] for _, b in ordered)
    priced = sum(b[2] for _, b in ordered)
    cm_only = sum(b[3] for _, b in ordered)
    to_build = sum(b[4] for _, b in ordered)
    unmapped = sum(b[5] for _, b in ordered)
    print("-" * 92)
    print(f"{len(ordered)} sets with a gap | {cards:,} cards in them | priced {priced:,} | "
          f"Cardmarket only {cm_only:,} | to build {to_build:,} | unmapped {unmapped:,}")
    shown = len(cm_only_keys & cm_shown)
    print(f"catalogue: gap {cards - priced:,} cards in those sets "
          f"({cm_only:,} Cardmarket-only, {to_build:,} mapped-but-unbuilt, "
          f"{unmapped:,} unmapped)")
    print(f"of the {cm_only:,} Cardmarket-only, {shown:,} show a EUR price and "
          f"{cm_only - shown:,} have no price in either currency (their own version is "
          f"not priced by the Cardmarket file)")
    if args.limit and len(ordered) > args.limit:
        print(f"({len(ordered) - args.limit} more sets not shown; totals cover every set)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
