"""Replace a subset row's main-set TCGplayer id with the subset group's own product.

    .venv/Scripts/python.exe scripts/fix_subset_claims.py                # report only
    .venv/Scripts/python.exe scripts/fix_subset_claims.py --apply

TCGplayer numbers a set that carries a subset in two groups: Brilliant Stars is group
2948 for the main run (`062/172`) and group 3020 for its Trainer Gallery
(`TG06/TG30`). TCGdex states the main-set product id for six Trainer Gallery cards
and for the two printings of two more, so those rows hold a product that prices a
*different* card: `swsh9tg:TG06` holds 263778, which is `062/172 Dusknoir`, already
claimed by `swsh9:062`. The Trainer Gallery's own product for TG06 (264214) sat
unmapped at `no_id_match`.

The rule is TCGplayer's own numbering, read from both listings:

* the id a subset row holds is a product of the set's **main** group, and its name is
  the row's name -> it is the main-set print, not the subset print;
* the subset group lists exactly one product whose number is the row's own number
  (`TG06/TG30` for `TG06`) -> that is the row's product.

A bridge id is TCGdex's claim and is not deleted (the crawl would restore it), so the
correction is a `bridge_exclusion` row beside it, exactly as `decide_shared_ids.py`
does, plus the subset product's id as a second claim. The row then has one excluded
id and one real one, and the mapper maps the product.

One product prices one row: where the row's card has two printings (TG24 and TG26 are
sold as holo and reverse in TCGdex but as a single \"Holofoil\" product by TCGplayer),
the product's label picks the row through `variant_for_printing`, the same function
the mapper uses. When the label picks no row or two, nothing is written and the row is
reported.

A re-run reports the rows it already fixed and writes nothing new: the claim it would
add is already there, and the exclusion is an insert-or-ignore.

Nothing is written when the held id is not in the main group, when the names differ,
when the subset lists no product for the row's number, or when that product is already
claimed by a different card.

    .venv/Scripts/python.exe scripts/fix_subset_claims.py --set swsh9tg \\
        --main-group 2948 --group 3020
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from add_tcgplayer_bridge import BRIDGE_SOURCE, same_number  # noqa: E402
from packages.adapters.tcgdex import variant_for_printing  # noqa: E402
from packages.common import db  # noqa: E402


def words(text: str) -> set[str]:
    """The lowercase words of a name, so 'TG06 Dusknoir' and 'Dusknoir' compare."""
    return set(re.findall(r"[a-z0-9]+", str(text).lower()))


def listing(path: Path) -> dict[str, dict]:
    """The cached TCGplayer group listing, keyed by product id."""
    items = json.loads(path.read_text(encoding="utf-8"))
    return {str(item["id"]): item for item in items}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Replace a subset's main-set id claims")
    ap.add_argument("--group", default="3020", help="subset group id (Trainer Gallery)")
    ap.add_argument("--main-group", default="2948", help="the set's main group id")
    ap.add_argument("--set", default="swsh9tg", dest="set_id", help="TCGdex set id")
    ap.add_argument("--cache", default="data/cache/tcgcsv_products")
    ap.add_argument("--apply", action="store_true", help="write; without it, report only")
    ap.add_argument("--db", metavar="PATH")
    args = ap.parse_args(argv)

    cache = Path(args.cache)
    main_items = listing(cache / f"{args.main_group}.json")
    own_items = listing(cache / f"{args.group}.json")
    conn = db.connect(Path(args.db) if args.db else None)

    # Every claim, so a product already on a row is recognised and never claimed twice.
    holders: dict[str, set[str]] = {}
    for card_key, external_id in conn.execute("SELECT card_key, external_id FROM card_external_id"):
        holders.setdefault(str(external_id), set()).add(card_key)

    rows = conn.execute(
        """SELECT e.card_key, e.external_id, c.set_id, c.local_id, c.name, c.variant
             FROM card_external_id e
             JOIN card c ON c.card_key = e.card_key
            WHERE e.source_id = ? AND c.set_id = ?
            ORDER BY c.local_id, c.variant""",
        (BRIDGE_SOURCE, args.set_id),
    ).fetchall()

    # A card's rows keyed by variant, so a product can be given to the one row its
    # label names. Keyed this way because a row holding two ids appears twice in `rows`.
    variants: dict[tuple[str, str], dict[str, str]] = {}
    for row in rows:
        variants.setdefault((row["set_id"], row["local_id"]), {})[row["variant"]] = row["card_key"]

    exclusions: list[tuple[str, str, str]] = []
    links: list[tuple[str, str]] = []
    linked: dict[str, str] = {}
    left: list[tuple[str, str]] = []

    print(
        f"set {args.set_id}: {len(rows)} rows holding a {BRIDGE_SOURCE} id | "
        f"main group {args.main_group}, subset group {args.group}"
    )
    for row in rows:
        external_id = str(row["external_id"])
        item = main_items.get(external_id)
        if item is None:
            continue
        label = f"{item.get('name')!r} no. {item.get('number') or '-'}"
        if not words(row["name"]) <= words(item.get("name") or ""):
            left.append((row["card_key"], f"{external_id} is {label}, a different name"))
            continue
        owners = sorted(holders.get(external_id, set()) - {row["card_key"]})
        if not owners:
            left.append((row["card_key"], f"{external_id} {label} is on no other card"))
            continue

        card = (row["set_id"], row["local_id"])
        card_rows = variants.get(card, {})
        options = [
            (product_id, product)
            for product_id, product in own_items.items()
            if same_number(str(product.get("number") or ""), row["local_id"])
            and words(row["name"]) <= words(product.get("name") or "")
        ]
        print(
            f"{row['card_key']:<40} holds {external_id:>7} = {label:<32} "
            f"({args.main_group}, on {owners[0]})"
        )
        if len(options) != 1:
            left.append((row["card_key"], f"{args.group} lists {len(options)} products "
                                          f"for no. {row['local_id']}"))
            continue
        product_id, product = options[0]

        others = sorted(holders.get(product_id, set()) - set(card_rows.values()))
        if others:
            left.append((row["card_key"], f"{product_id} already prices {others[0]}"))
            continue
        already = sorted(holders.get(product_id, set()) & set(card_rows.values()))
        if already:
            print(f"    -> already fixed: {product_id} is on {already[0]}")
            continue

        # One product, one row: pick the row its label names, as `resolve` would.
        labels = sorted(
            {
                p["printing"]
                for p in conn.execute(
                    "SELECT DISTINCT printing FROM market_product WHERE external_id = ?",
                    (product_id,),
                )
                if p["printing"]
            }
        )
        wanted = (
            variant_for_printing(labels[0], tuple(sorted(card_rows)))
            if len(labels) == 1
            else None
        )
        targets = [key for variant, key in card_rows.items() if variant == wanted]
        evidence = (
            f"{label} is group {args.main_group}'s product for a card of the main run and "
            f"{args.set_id}:{row['local_id']} is the subset's own {product.get('number')}"
        )
        if len(labels) != 1 or len(targets) != 1:
            exclusions.append((external_id, row["card_key"], evidence))
            left.append((row["card_key"], f"{product_id} label {labels or '?'} names "
                                          f"{len(targets)} of the card's rows"))
            continue
        if product_id in linked:
            print(f"    -> own product {product_id} already given to {linked[product_id]}")
            exclusions.append((external_id, row["card_key"], evidence))
            continue

        print(
            f"    -> own product {product_id} {product.get('number')} "
            f"{product.get('name')!r}, label {labels[0]}, row {targets[0]}"
        )
        exclusions.append((external_id, row["card_key"], evidence))
        links.append((targets[0], product_id))
        linked[product_id] = targets[0]

    print()
    print(
        f"{len({key for key, _ in links})} rows to price from {len(links)} subset "
        f"products | {len(exclusions)} main-set claims to exclude on "
        f"{len({key for _, key, _ in exclusions})} rows | {len(left)} left alone"
    )
    for card_key, why in left:
        print(f"  left: {card_key} -- {why}")

    if not args.apply:
        print("dry run: nothing written (add --apply)")
        conn.close()
        return 0

    now = db.utcnow()
    with conn:
        conn.executemany(
            """INSERT OR IGNORE INTO bridge_exclusion
                 (source_id, external_id, card_key, rule, evidence, decided_at)
               VALUES (?,?,?,?,?,?)""",
            [
                (BRIDGE_SOURCE, external_id, card_key, "subset-number", evidence, now)
                for external_id, card_key, evidence in exclusions
            ],
        )
        conn.executemany(
            """INSERT OR IGNORE INTO card_external_id
                 (card_key, source_id, external_id, printing, observed_at)
               VALUES (?,?,?,NULL,?)""",
            [(card_key, BRIDGE_SOURCE, product_id, now) for card_key, product_id in links],
        )
        db.record_issue(
            conn,
            severity="info",
            kind="subset_id_fix",
            detail=(
                f"{len(exclusions)} main-set TCGplayer id claims excluded on {args.set_id} "
                f"and {len(links)} subset group {args.group} ids recorded for "
                f"{len({key for key, _ in links})} rows; both listings were read by number "
                f"and name. {len(left)} rows left alone. "
                f"scripts/fix_subset_claims.py, docs/TCGPLAYER_GAP_819.md"
            ),
        )
    conn.close()
    print(
        f"wrote {len(exclusions)} exclusions, {len(links)} subset ids; "
        "run map_products, build_bars --new-only, build_signals"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
