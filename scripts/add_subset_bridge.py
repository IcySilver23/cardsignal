"""Record the TCGplayer ids for a subset group's cards that have none.

    .venv/Scripts/python.exe scripts/add_subset_bridge.py                 # report only
    .venv/Scripts/python.exe scripts/add_subset_bridge.py --apply

TCGdex states no TCGplayer id for some cards, even though TCGplayer sells them, so
those cards sit unpriced while their products sit in `market_product` at `no_id_match`.
The 586-card Cardmarket-only bucket hides this: the card can have a Cardmarket id, so
the audit never asked for a TCGplayer one.

This fills the gap from TCGplayer's own group listing, and only from its number. In a
subset group every card's product carries the card's number (`RC4/RC25` for RC4,
`SV1/SV94` for SV1), exactly one product per card, and the product name often carries
an annotation the card name does not (`Meloetta EX (Full Art)`), so the number is the
evidence and the name is not consulted. Groups used so far: 1465 `Legendary Treasures:
Radiant Collection`, 1729 `Generations: Radiant Collection`, 2594 `Hidden Fates: Shiny
Vault`.

Nothing is written when the listing gives zero or two products for the number, when the
card already holds a `tcgcsv_live` id, or when the product is already on a row of a
different card. `printing` is NULL: TCGdex states no printing for these cards, and the
mapper reads the product's own label.

    .venv/Scripts/python.exe scripts/add_subset_bridge.py --group 1465 --set bw11
    .venv/Scripts/python.exe scripts/add_subset_bridge.py --group 1729 --set g1 --apply
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from add_tcgplayer_bridge import BRIDGE_SOURCE, same_number  # noqa: E402
from packages.common import db  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Fill missing ids from a group listing")
    ap.add_argument("--group", default="1465", help="TCGplayer group id")
    ap.add_argument("--set", default="bw11", dest="set_id", help="TCGdex set id")
    ap.add_argument("--cache", default="data/cache/tcgcsv_products")
    ap.add_argument("--apply", action="store_true", help="write; without it, report only")
    ap.add_argument("--db", metavar="PATH")
    args = ap.parse_args(argv)

    listing = json.loads(
        (Path(args.cache) / f"{args.group}.json").read_text(encoding="utf-8")
    )
    conn = db.connect(Path(args.db) if args.db else None)
    cards = conn.execute(
        """SELECT c.card_key, c.local_id, c.name, c.variant
             FROM card c
            WHERE c.set_id = ?
              AND NOT EXISTS (SELECT 1 FROM card_external_id e
                               WHERE e.card_key = c.card_key AND e.source_id = ?)
            ORDER BY c.local_id, c.variant""",
        (args.set_id, BRIDGE_SOURCE),
    ).fetchall()
    holders: dict[str, set[str]] = {}
    for card_key, external_id in conn.execute(
        "SELECT card_key, external_id FROM card_external_id WHERE source_id = ?",
        (BRIDGE_SOURCE,),
    ):
        holders.setdefault(str(external_id), set()).add(card_key)

    writes: list[tuple[str, str, str]] = []
    unclear: list[tuple[str, list[str]]] = []
    held: list[tuple[str, str, str]] = []
    for card in cards:
        options = [
            str(item["id"])
            for item in listing
            if same_number(str(item.get("number") or ""), card["local_id"])
        ]
        if len(options) != 1:
            unclear.append((card["card_key"], options))
            continue
        product_id = options[0]
        others = holders.get(product_id, set()) - {card["card_key"]}
        if others:
            held.append((card["card_key"], product_id, sorted(others)[0]))
            continue
        writes.append((card["card_key"], product_id, f"{card['local_id']} number"))

    print(
        f"group {args.group} / set {args.set_id}: {len(cards)} card rows without a "
        f"TCGplayer id | {len(writes)} to write | {len(unclear)} no single product | "
        f"{len(held)} product already on another card"
    )
    for card_key, options in unclear:
        print(f"  unclear: {card_key} -> products {options or 'none'}")
    for card_key, product_id, owner in held:
        print(f"  held: {card_key} -> {product_id} is already on {owner}")

    if not args.apply:
        print("dry run: nothing written (add --apply)")
        conn.close()
        return 0

    now = db.utcnow()
    with conn:
        conn.executemany(
            """INSERT OR IGNORE INTO card_external_id
                 (card_key, source_id, external_id, printing, observed_at)
               VALUES (?,?,?,NULL,?)""",
            [(card_key, BRIDGE_SOURCE, product_id, now) for card_key, product_id, _ in writes],
        )
        db.record_issue(
            conn,
            severity="info",
            kind="bridge_backfill",
            detail=(
                f"{len(writes)} TCGplayer ids written for {args.set_id} from group "
                f"{args.group}'s own listing, matched on the product's number; "
                f"{len(unclear)} cards had no single product for their number and "
                f"{len(held)} were left because the product already prices another card. "
                f"scripts/add_subset_bridge.py, docs/TCGPLAYER_GAP_819.md"
            ),
        )
    conn.close()
    print(f"wrote {len(writes)} bridge rows; run map_products, build_bars --new-only, build_signals")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
