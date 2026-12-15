"""Decide the cards whose TCGplayer id the mapper refuses, from TCGplayer's own label.

    .venv/Scripts/python.exe scripts/decide_shared_ids.py            # report only
    .venv/Scripts/python.exe scripts/decide_shared_ids.py --apply

The audit (`scripts/unmapped_tcgplayer.py`) lists 81 card rows whose action is
"decide id ...": the card holds a TCGdex bridge id, a price row exists for that id, and
the mapper still refuses it because the id sits on more than one card the product's
printing does not separate — a set's main run and its subset reprint both carrying
`105`, a trainer kit's two half-decks both carrying `20`, a promo filed under the next
promo. There is no printing word to tell those rows apart, so `resolve()` stops.

Every one of them is decided here from something TCGplayer states about the product
itself, never from a preference. Each rule is tried in this order and must name a
single card:

* **number** — the product's number (`004/025`, `074a/147`, `HGSS18`, `017`) is one
  candidate's card number. This separates a set's main run from its subset reprint:
  `Cinccino` `105/113` is Legendary Treasures 105, not RC19.
* **set-name** — the product's name carries the half-deck a trainer-kit set is named
  for: `Tierno (20 - Pikachu Libre Deck)` is the Pikachu Libre kit, not the Suicune one.
* **product-name** — only when the listing carries no number that settles it.
* **no-evidence** — none of the above names one candidate. Nothing is written for it.

The decided card keeps the id, and the product's own printing rows resolve to it as
they always did. Each other holder of that id is written to `bridge_exclusion`, which
the mapper reads: a bridge id is TCGdex's claim and is never deleted (the crawl would
only restore it), so the correction is stored beside it. Where the other card has a
product of its own in the audit — its own number, or the half-deck its set is named for
— that id is recorded too, so it prices from its own product instead of its sibling's.
Where the audit lists two products and neither rule separates them, the card is left
unpriced and reported.
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from add_tcgplayer_bridge import (  # noqa: E402
    BRIDGE_SOURCE,
    number_in,
    products,
    same_number,
)
from packages.common import db  # noqa: E402


def words(text: str) -> set[str]:
    """The lowercase words of a name, so 'Mr. Mime' and 'Mr. Mime (95b)' compare."""
    return set(re.findall(r"[a-z0-9]+", text.lower()))


def half_deck(set_name: str) -> set[str]:
    """The half-deck a trainer-kit set is named for: 'XY trainer Kit (Pikachu Libre)'.

    Empty for a set whose name carries no parenthetical, which is every set that is
    not one of these two-deck kits. Empty is "no opinion", never a match.
    """
    match = re.search(r"\(([^)]+)\)", set_name)
    return words(match.group(1)) if match else set()


def names_half_deck(row: dict, product_name: str, set_names: dict[str, str]) -> bool:
    """Does the product's name carry the half-deck this card's set is named for?

    A set whose name carries no parenthetical has no opinion, so it never matches.
    """
    named = half_deck(set_names.get(row["set_id"], ""))
    return bool(named) and named <= words(product_name)


def decide(
    rows: list[dict], product: dict, set_names: dict[str, str]
) -> tuple[tuple[str, str] | None, str]:
    """((set, number) of the card the product is, the rule that says so) or None.

    `rows` are the card rows holding the id, one per printing. A decision names a card,
    not a printing, so the answer is the card's (set, number). Pure, so the rules are
    testable without a database.
    """
    named = [row for row in rows if words(row["name"]) <= words(product["name"])] or rows
    number = product.get("number") or ""
    tests = (
        ("number", [row for row in named if same_number(number, row["local_id"])]),
        ("set-name", [
            row for row in named if names_half_deck(row, product["name"], set_names)
        ]),
        ("product-name", named),
    )
    for rule, kept in tests:
        cards = {(row["set_id"], row["local_id"]) for row in kept}
        if len(cards) == 1:
            return cards.pop(), rule
    return None, "no-evidence"


def own_product(line: str, card: dict, set_names: dict[str, str]) -> str | None:
    """The one product that is this card, from the listings the audit matched for it.

    Applying the same rules as `decide`: the number first, then the half-deck. Two
    products that neither rule separates (a promo sold in two deck tins) are left to a
    human, so the card stays unpriced rather than taking whichever comes first.
    """
    options = products(line)
    if len(options) == 1:
        return options[0][0]
    numbered = [option for option in options if same_number(number_in(option[1]), card["local_id"])]
    pools = (numbered, [
        option
        for option in options
        if names_half_deck(card, option[1], set_names)
    ])
    for pool in pools:
        if len({option[0] for option in pool}) == 1:
            return pool[0][0]
    return None


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Decide the ids the mapper refuses")
    ap.add_argument("--csv", default="data/reports/unmapped819.csv")
    ap.add_argument("--cache", default="data/cache/tcgcsv_products")
    ap.add_argument("--apply", action="store_true", help="write; without it, report only")
    ap.add_argument("--db", metavar="PATH")
    args = ap.parse_args(argv)

    audited = [
        row
        for row in csv.DictReader(Path(args.csv).open(encoding="utf-8"))
        if row["action"].startswith("decide id")
    ]
    catalogue: dict[str, dict] = {}
    for path in Path(args.cache).glob("*.json"):
        for item in json.loads(path.read_text(encoding="utf-8")):
            catalogue[str(item["id"])] = item

    conn = db.connect(Path(args.db) if args.db else None)
    set_names = {row[0]: row[1] for row in conn.execute("SELECT set_id, name FROM card_set")}
    holders: dict[str, set[str]] = {}
    for card_key, external_id in conn.execute(
        "SELECT card_key, external_id FROM card_external_id WHERE source_id = ?",
        (BRIDGE_SOURCE,),
    ):
        holders.setdefault(str(external_id), set()).add(card_key)
    card_group = {
        row[0]: (row[1], row[2])
        for row in conn.execute("SELECT card_key, set_id, local_id FROM card")
    }
    audited_by_card: dict[str, dict] = {}
    for row in audited:
        audited_by_card.setdefault(row["card_key"], row)

    ids = sorted({row["action"].split()[2].rstrip(":") for row in audited})
    exclusions: list[tuple[str, str, str, str]] = []
    links: list[tuple[str, str]] = []
    left: list[tuple[str, str, str]] = []
    unresolved: list[tuple[str, dict]] = []
    rules: dict[str, int] = {}
    siblings = 0

    print(f"{len(audited):,} audited card rows over {len(ids)} ids")
    for product_id in ids:
        rows = [
            dict(row)
            for row in conn.execute(
                """SELECT e.card_key, c.set_id, c.local_id, c.name, c.variant
                     FROM card_external_id e
                     JOIN card c ON c.card_key = e.card_key
                    WHERE e.source_id = ? AND e.external_id = ?""",
                (BRIDGE_SOURCE, product_id),
            )
        ]
        product = catalogue.get(product_id)
        card, rule = decide(rows, product, set_names) if product else (None, "no cached listing")
        rules[rule] = rules.get(rule, 0) + 1
        label = f"{product['name']!r} no. {product.get('number') or '-'}" if product else "?"
        if card is None:
            unresolved.append((product_id, product or {}))
            print(f"{product_id:>7}  {label:<52} rule={rule}")
            continue

        # Every other card holding this id is not this product: exclude each of its
        # printing rows, then give the card its own product when the audit names one.
        others: dict[tuple[str, str], list[str]] = {}
        for row in rows:
            if (row["set_id"], row["local_id"]) != card:
                others.setdefault((row["set_id"], row["local_id"]), []).append(row["card_key"])
        print(f"{product_id:>7}  {label:<52} rule={rule:<12} -> {card[0]}:{card[1]}")
        for other, card_keys in sorted(others.items()):
            evidence = (
                f"'{product['name']}' no. {product.get('number') or '-'} is {card[0]}:{card[1]} "
                f"({rule}), not {other[0]}:{other[1]}"
            )
            for card_key in card_keys:
                exclusions.append((product_id, card_key, rule, evidence))
            row = next((audited_by_card.get(key) for key in card_keys if key in audited_by_card), None)
            product_own = (
                own_product(
                    row["tcgplayer_products"],
                    {"set_id": other[0], "local_id": other[1]},
                    set_names,
                )
                if row
                else None
            )
            siblings += 1
            if product_own is None:
                left.append((other, product_id, "no single product of its own"))
            elif {key for key in holders.get(product_own, ()) if card_group.get(key) != other}:
                # The same card reading its own product under another printing is the
                # normal shared-id case, so only a *different* card holding it stops this.
                left.append(
                    (other, product_id, f"{product_own} prices another card")
                )
            else:
                links.extend((card_key, product_own) for card_key in card_keys)
                print(f"         {other[0]}:{other[1]} is not this product; own id {product_own}")

    print()
    decided = len(ids) - len(unresolved)
    print(f"{decided} ids decided | {len(unresolved)} with no evidence | "
          f"rules: {', '.join(f'{k}={v}' for k, v in sorted(rules.items()))}")
    print(f"{len(exclusions)} exclusion rows | {len(links)} own ids to record | "
          f"{len(left)} of {siblings} sibling cards left alone")
    for other, product_id, why in left:
        print(f"  left: {other[0]}:{other[1]} (via {product_id}) -- {why}")
    for product_id, product in unresolved:
        print(f"  no evidence: {product_id} {product.get('name')!r} no. {product.get('number') or '-'}")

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
            [(BRIDGE_SOURCE, pid, card_key, rule, evidence, now)
             for pid, card_key, rule, evidence in exclusions],
        )
        conn.executemany(
            """INSERT OR IGNORE INTO card_external_id
                 (card_key, source_id, external_id, printing, observed_at)
               VALUES (?,?,?,NULL,?)""",
            [(card_key, BRIDGE_SOURCE, product_own, now) for card_key, product_own in links],
        )
        db.record_issue(
            conn,
            severity="info",
            kind="bridge_decision",
            detail=(
                f"{len(exclusions)} bridge id claims corrected: TCGplayer's own product "
                f"number and name were read to say which card the id belongs to "
                f"({', '.join(f'{k}={v}' for k, v in sorted(rules.items()))}), and the other "
                f"holder excluded; {len(links)} sibling row(s) given their own product id. "
                f"{len(unresolved)} id(s) had no such evidence and were left alone. "
                f"scripts/decide_shared_ids.py, docs/TCGPLAYER_GAP_819.md"
            ),
        )
    conn.close()
    print(f"wrote {len(exclusions)} exclusions, {len(links)} sibling ids; "
          "run map_products, build_bars --new-only, build_signals")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
