"""Record the TCGplayer ids the audit found, so the mapper can price those cards.

    .venv/Scripts/python.exe scripts/add_tcgplayer_bridge.py            # report only
    .venv/Scripts/python.exe scripts/add_tcgplayer_bridge.py --apply
    .venv/Scripts/python.exe scripts/add_tcgplayer_bridge.py \
        --decisions data/reports/unmapped_manual_2026-12-09.csv --apply

Reads the audit (`data/reports/unmapped819.csv`, from `scripts/unmapped_tcgplayer.py`)
and records the id for every card whose action is "add bridge id" — the cards whose
number and name both matched a product in TCGplayer's own group listing.

`--decisions` replaces that list with a CSV of ids a person decided by hand
(`card_key,external_id,decision,reason`); only `accept` rows are written, and the
same refusals apply. The reasons are the evidence for the write, so the report is
kept beside the database rather than in a commit message.

The id written is the one whose name carries the card's number (`Litten - 15/25` for
card 15). Where the audit listed two such products — a promo and its `[Winner]`
printing, a card and its `(Prerelease)` — it takes the plain one, and where that still
leaves a choice it writes nothing and reports the card: two products with the same
number is a printing decision, not something to pick at.

Three things it refuses to do, because each would turn a price into a guess:

* **Overwrite an id the card already has.** TCGdex's own id wins here. When that id is
  itself wrong (it belongs to a sibling card) the fix is a `bridge_exclusion` row, not
  a second id: `scripts/decide_shared_ids.py`.
* **Claim an id a card of the same printing already holds.** The product would then
  have two rows for one printing and the mapper would refuse both as ambiguous. An id
  shared across *different* printings is the normal case (TCGdex files one product id
  under several printings), so those rows are written.
* **Guess a product for a card no product names.** Nothing is written for it.

Sharing an id across printings cannot put a price on the wrong card: the mapper assigns
a product row to a card only when the printing names exactly one candidate, and the
same-printing rule above keeps that candidate unique.

`printing` is left NULL: that column holds TCGdex's own printing label, and TCGdex
never linked these cards, so there is no label to copy. Nothing reads it back.
"""

from __future__ import annotations

import argparse
import csv
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from packages.common import db  # noqa: E402

BRIDGE_SOURCE = "tcgcsv_live"


def products(line: str) -> list[tuple[str, str]]:
    """(id, name) for each product the audit listed, e.g. '87478:Minccino'."""
    found = []
    for part in line.split("; "):
        product_id, _, name = part.partition(":")
        if product_id:
            found.append((product_id, name))
    return found


def number_in(name: str) -> str:
    """The number TCGplayer puts in a product name.

    'Litten - 15/25' -> '15', 'Solosis (74)' -> '74', 'Tepig (BW02)' -> 'BW02'.
    """
    match = re.search(r"(?<![A-Za-z0-9])([A-Z]{0,3}\d{1,4}[a-z]?)(?=/|\)|\s|$)", name)
    return match.group(1) if match else ""


def same_number(number: str, local_id: str) -> bool:
    """'015/025' is card 15, '074a/147' is card 74a, 'BW48' is card BW48."""
    def plain(value: str) -> str:
        return value.split("/")[0].strip().lower().lstrip("0") or "0"

    return bool(number) and plain(number) == plain(local_id)


def pick_product(line: str, local_id: str) -> tuple[str, str] | None:
    """The one product that names this card, or None when the listing cannot say.

    The plain product wins over an annotated one only when both carry the card's
    number; two products that both carry it are left for a human.
    """
    options = products(line)
    if len(options) == 1:
        # The audit matched this product on the card's number and name; a lone match is
        # the card's product even when TCGplayer annotates it.
        return options[0]
    # A bracketed note is a distribution variant of the same card ([Staff], [Winner],
    # [Top 32]); the card's own printing is the unbracketed one. Two unbracketed
    # products that both carry the number (Cosmos Holo and Cracked Ice Holo) are a
    # printing decision, and taking TCGplayer's first would be a coin toss.
    unbracketed = [option for option in options if "[" not in option[1]] or options
    named = [option for option in unbracketed if same_number(number_in(option[1]), local_id)]
    if len(named) == 1:
        return named[0]
    if len(named) > 1:
        return None
    return unbracketed[0]


def classify(
    card_key: str,
    product_id: str,
    *,
    owned: set[str],
    holders: dict[str, set[str]],
    variant: dict[str, str],
) -> tuple[str, str | None]:
    """What to do with one (card, product) claim: 'write', 'already', or 'held'.

    Both lists the script reads end here, so the two refusals cannot drift apart:
    an id the card already has is not rewritten (TCGdex's claim wins), and an id
    another row of the same printing holds is not claimed (the product would then
    price two rows of one printing and the mapper would refuse both). A shared id
    across different printings is the normal case and is written.

    'held' carries the card that owns the id, so the report names it.
    """
    if card_key in owned:
        return "already", None
    others = {
        key
        for key in holders.get(product_id, set()) - {card_key}
        if variant.get(key) == variant.get(card_key)
    }
    if others:
        return "held", sorted(others)[0]
    return "write", None


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Record the audited TCGplayer ids")
    ap.add_argument("--csv", default="data/reports/unmapped819.csv")
    ap.add_argument(
        "--decisions",
        metavar="CSV",
        help="ids decided by hand (card_key,external_id,decision,reason); accept only",
    )
    ap.add_argument("--apply", action="store_true", help="write; without it, report only")
    ap.add_argument("--db", metavar="PATH")
    args = ap.parse_args(argv)

    decided = None
    if args.decisions:
        decided = list(csv.DictReader(Path(args.decisions).open(encoding="utf-8")))
        rows = []
    else:
        rows = [
            row
            for row in csv.DictReader(Path(args.csv).open(encoding="utf-8"))
            if row["action"].startswith("add bridge id")
        ]
    conn = db.connect(Path(args.db) if args.db else None)
    holders: dict[str, set[str]] = {}
    for card_key, external_id in conn.execute(
        "SELECT card_key, external_id FROM card_external_id WHERE source_id = ?",
        (BRIDGE_SOURCE,),
    ):
        holders.setdefault(str(external_id), set()).add(card_key)
    owned = {card for cards in holders.values() for card in cards}
    variant = {row[0]: row[1] for row in conn.execute("SELECT card_key, variant FROM card")}

    claims: list[tuple[str, str]] = []
    unclear: list[tuple[str, str]] = []
    if decided is not None:
        claims = [
            (row["card_key"], row["external_id"])
            for row in decided
            if row["decision"] == "accept" and row["external_id"]
        ]
    else:
        for row in rows:
            chosen = pick_product(row["tcgplayer_products"], row["local_id"])
            if chosen is None:
                unclear.append((row["card_key"], row["tcgplayer_products"]))
            else:
                claims.append((row["card_key"], chosen[0]))

    writes: list[tuple[str, str]] = []
    already: list[str] = []
    held: list[tuple[str, str, str]] = []
    for card_key, product_id in claims:
        verdict, owner = classify(
            card_key, product_id, owned=owned, holders=holders, variant=variant
        )
        if verdict == "write":
            writes.append((card_key, product_id))
        elif verdict == "already":
            already.append(card_key)
        else:
            held.append((card_key, product_id, owner or ""))

    print(
        f"{len(rows) or len(decided or []):,} cards in the list | {len(writes):,} ids to write | "
        f"{len(already):,} already had an id | {len(held):,} id already held by the same printing | "
        f"{len(unclear):,} no single product names the card"
    )
    for card_key, product_id in writes[:20]:
        print(f"  write: {card_key} -> {product_id}")
    for card_key, product_id, owner in held[:5]:
        print(f"  held: {card_key} -> {product_id} is already on {owner}")
    for card_key, listing in unclear[:5]:
        print(f"  unclear: {card_key} -> {listing}")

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
            [(card_key, BRIDGE_SOURCE, product_id, now) for card_key, product_id in writes],
        )
        db.record_issue(
            conn,
            severity="info",
            kind="bridge_backfill",
            detail=(
                f"{len(writes):,} TCGplayer ids written from a number+name match against "
                f"TCGplayer's own group listings (scripts/add_tcgplayer_bridge.py"
                + (f", decisions {args.decisions}" if args.decisions else "")
                + f"). {len(held):,} skipped because the "
                f"product already prices another card; {len(already):,} skipped because "
                f"TCGdex had already linked the card; {len(unclear):,} skipped because no "
                f"single product carries the card's number"
            ),
        )
    stored = conn.execute(
        "SELECT COUNT(*) FROM card_external_id WHERE source_id = ? AND observed_at = ?",
        (BRIDGE_SOURCE, now),
    ).fetchone()[0]
    conn.close()
    print(f"wrote {stored:,} bridge rows; run map_products, build_bars --new-only, build_signals")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
