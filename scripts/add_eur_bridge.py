"""Record TCGplayer ids for the EUR-only cards that TCGplayer lists in their set's group.

    .venv/Scripts/python.exe scripts/add_eur_bridge.py            # report only
    .venv/Scripts/python.exe scripts/add_eur_bridge.py --apply

A card can show a Cardmarket price in EUR and still be sold on TCGplayer: the card has
a Cardmarket id, so the mapping pass and the unpriced-card audit never asked for a
TCGplayer one. `scripts/unmapped_tcgplayer.py` skips exactly those cards, because they
already have a mapped product of another source. The result is 538 cards labelled
"EUR only" that may have a USD price waiting in TCGplayer's own listing.

This script asks the question for them. It reads the card's set, finds the TCGplayer
group its already-mapped products sit in (`set_group_votes`), and looks for the card's
number in that group's cached listing (`data/cache/tcgcsv_products/<group>.json`). The
set's own group (the largest vote) is downloaded when the cache lacks it, so a card is
not judged against another set's group: that is how Cryogonal 43/203 of Evolving Skies
was once counted among four unrelated 43-number cards. `--offline` keeps the run to the
cache.

A product is the card's own when the number matches and the name matches after
TCGplayer's annotations are removed. When the plain name does not match, one more pass
ignores the words a marketplace adds or drops but TCGdex never writes: the Prism Star
symbol ("Cyrus ◇" is sold as "Cyrus Prism Star") and the Team Flare label ("Battle
Compressor Team Flare Gear" is sold as "Battle Compressor"). Brackets are kept on that
pass, so "Pokédex HANDY910is" still finds "Pokedex (HANDY910is)". Two products that both
match are left for a human.

It refuses the same cases as `scripts/add_tcgplayer_bridge.py`: an id the card already
has, and an id that a card of the same printing already holds (the mapper would then
call it ambiguous). A set with no mapped product has no group to name, so its cards are
reported, not guessed. A row the card already holds for that id is not written again:
`card_external_id` has no unique constraint, so `INSERT OR IGNORE` would insert a second
copy, and the insert now states its own `WHERE NOT EXISTS` clause.

`printing` is NULL: TCGdex states no printing for these cards, and the mapper reads the
product's own label.
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
import unicodedata
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import unmapped_tcgplayer  # noqa: E402
from add_tcgplayer_bridge import BRIDGE_SOURCE  # noqa: E402
from packages.adapters.tcgcsv import TcgCsvLive  # noqa: E402
from packages.common import db  # noqa: E402
from unmapped_tcgplayer import group_products, norm_name, norm_number, set_group_votes  # noqa: E402

CACHE = Path("data/cache/tcgcsv_products")

# Words one marketplace puts in the product name and the other does not: TCGplayer spells
# the Prism Star symbol out and leaves the Team Flare label off the card's own name.
NAME_FILLER = {"prism", "star", "team", "flare", "gear", "hyper"}

# The card this pass was asked to start with; it is printed first and written first.
FIRST = "pokemon:en:xyp:XY30:normal"

EUR_PRICE_EXISTS = """EXISTS (
    SELECT 1 FROM market_product mp
      JOIN daily_bar b ON b.product_id = mp.product_id
     WHERE mp.card_key = c.card_key AND mp.source_id = 'cardmarket_files'
       AND mp.mapping_status <> 'unmapped'
       AND b.currency = 'EUR' AND (b.agg_market IS NOT NULL OR b.agg_trend IS NOT NULL)
)"""


def eur_only_cards(conn) -> list[dict]:
    """Cards with a Cardmarket price and no USD price, in a stable order."""
    rows = list(
        conn.execute(
            f"""SELECT c.card_key, c.set_id, c.local_id, c.name, c.variant
                  FROM card c
                 WHERE c.lang = 'en'
                   AND NOT EXISTS (SELECT 1 FROM card_signal cs WHERE cs.card_key = c.card_key)
                   AND {EUR_PRICE_EXISTS}"""
        )
    )
    cards = [dict(row) for row in rows]
    cards.sort(key=lambda card: (card["card_key"] != FIRST, card["set_id"], card["local_id"], card["variant"]))
    return cards


def name_key(value: str | None) -> str:
    """The name without the words one marketplace adds and the other drops.

    Brackets are kept, because the subtitle lives there for one side and beside the name
    for the other ("Pokedex (HANDY910is)" / "Pokédex HANDY910is"), and the printing note
    after " - " goes, as in `norm_name`.
    """
    text = unicodedata.normalize("NFKD", str(value or ""))
    text = text.encode("ascii", "ignore").decode()
    text = text.replace("'", "").replace("\u2019", "").lower()
    text = text.split(" - ")[0].split(" -")[0]
    text = re.sub(r"[^a-z0-9]+", " ", text)
    return " ".join(word for word in text.split() if word and word not in NAME_FILLER)


def match(card: dict, listing: list[dict]) -> tuple[dict | None, str]:
    """The one product whose number and name name this card, or the reason there is none."""
    number = norm_number(card["local_id"])
    name = norm_name(card["name"])
    key = name_key(card["name"])
    by_number = [item for item in listing if norm_number(item.get("number")) == number]
    named = [item for item in by_number if norm_name(item.get("name")) == name]
    if len(named) == 1:
        return named[0], "number and name"
    if len(named) > 1:
        plain = [item for item in named if "[" not in str(item.get("name"))]
        if len(plain) == 1:
            return plain[0], "number and name, annotation dropped"
        return None, f"{len(named)} products match"
    spelled = [item for item in by_number if key and name_key(item.get("name")) == key]
    if len(spelled) == 1:
        return spelled[0], "number and name, marketplace spelling"
    if len(spelled) > 1:
        return None, f"{len(spelled)} products match"
    if len(by_number) == 1:
        return None, f"number matches {str(by_number[0].get('name'))!r}, name differs"
    return None, "no product with this number" if not by_number else f"{len(by_number)} products with this number"


class Listings:
    """Group listings from the cache, downloaded once when the cache lacks the set's own group."""

    def __init__(self, cache: Path, fetch: bool) -> None:
        self.cache = cache
        self.fetch = fetch
        self.rows: dict[str, list[dict]] = {}
        self.fetched: list[str] = []
        self.failed: list[str] = []
        self._client = None

    def get(self, group_id: str, *, allow_fetch: bool) -> list[dict] | None:
        """One group's products, or None when it is not cached and may not be downloaded."""
        if group_id in self.rows:
            return self.rows[group_id]
        path = self.cache / f"{group_id}.json"
        if path.exists():
            rows = json.loads(path.read_text(encoding="utf-8"))
        elif allow_fetch and self.fetch:
            if self._client is None:
                self._client = TcgCsvLive()
            try:
                unmapped_tcgplayer.CACHE = self.cache  # group_products writes the cache
                rows = group_products(self._client, group_id, refresh=False)
            except Exception as error:  # network, 404, rate limit
                self.failed.append(group_id)
                print(f"  group {group_id}: could not fetch ({error})")
                return None
            self.fetched.append(group_id)
        else:
            return None
        self.rows[group_id] = rows
        return rows


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Record TCGplayer ids for EUR-only cards")
    parser.add_argument("--cache", default=str(CACHE))
    parser.add_argument("--csv", default="data/reports/eur538_bridge.csv", help="write the match report")
    parser.add_argument("--offline", action="store_true", help="do not download a group the cache lacks")
    parser.add_argument("--only", metavar="PATH", help="file of card keys to look at, one per line")
    parser.add_argument("--apply", action="store_true", help="write; without it, report only")
    parser.add_argument("--db", metavar="PATH")
    args = parser.parse_args(argv)

    cache = Path(args.cache)
    listings = Listings(cache, fetch=not args.offline)
    conn = db.connect(Path(args.db) if args.db else None)
    cards = eur_only_cards(conn)
    if args.only:
        wanted = {line.strip() for line in Path(args.only).read_text(encoding="utf-8").splitlines() if line.strip()}
        cards = [card for card in cards if card["card_key"] in wanted]
    votes = set_group_votes(conn)
    holders: dict[str, set[str]] = {}
    for card_key, external_id in conn.execute(
        "SELECT card_key, external_id FROM card_external_id WHERE source_id = ?",
        (BRIDGE_SOURCE,),
    ):
        holders.setdefault(str(external_id), set()).add(card_key)
    owns_id = {
        card_key
        for card_key, in conn.execute(
            "SELECT card_key FROM card_external_id WHERE source_id = ?", (BRIDGE_SOURCE,)
        )
    }
    variant = {row[0]: row[1] for row in conn.execute("SELECT card_key, variant FROM card")}
    # The printed card a row belongs to, without the printing: "Wooloo 222 holo" and
    # "Wooloo 222 reverse" are one card. A product already recorded for one of them is
    # recorded for the card, so a second row would claim it twice.
    card_of = {
        row[0]: (row[1], row[2])
        for row in conn.execute("SELECT card_key, set_id, local_id FROM card")
    }
    # Rows the product already prices. A printing of the card that holds the id but never
    # mapped it (a printing conflict the mapper refused) is not a reason to skip: the EUR
    # row may be the one TCGplayer's own label fits.
    prices: dict[str, set[str]] = {}
    for external_id, card_key in conn.execute(
        """SELECT external_id, card_key FROM market_product
            WHERE source_id IN ('tcgcsv_live','tcgcsv_archive')
              AND mapping_status = 'mapped' AND card_key IS NOT NULL"""
    ):
        prices.setdefault(str(external_id), set()).add(card_key)

    rows: list[dict] = []
    writes: list[tuple[str, str, str, str]] = []
    for card in cards:
        groups = [str(group) for group in votes.get(card["set_id"], [])]
        if not groups:
            rows.append({**card, "group": "", "product_id": "", "product_name": "", "status": "no group for this set"})
            continue
        if card["card_key"] in owns_id:
            rows.append({**card, "group": groups[0], "product_id": "", "product_name": "", "status": "already has a TCGplayer id"})
            continue
        chosen = None
        reason = "no cached group for this set"
        group = groups[0]
        for index, group in enumerate(groups):
            # Only the set's own group (the largest vote) is worth a download; the other
            # groups are subsets that TCGplayer also lists only when it lists the set.
            listing = listings.get(group, allow_fetch=index == 0)
            if listing is None:
                continue
            chosen, reason = match(card, listing)
            if chosen is not None:
                break
        if chosen is None:
            rows.append({**card, "group": group, "product_id": "", "product_name": "", "status": reason})
            continue
        product_id = str(chosen["id"])
        mine = card_of.get(card["card_key"])
        same_card = {
            key
            for key in holders.get(product_id, set()) - {card["card_key"]}
            if mine is not None and card_of.get(key) == mine and key in prices.get(product_id, set())
        }
        if same_card:
            rows.append(
                {
                    **card,
                    "group": group,
                    "product_id": product_id,
                    "product_name": str(chosen.get("name")),
                    "status": f"the product already prices this card's {variant.get(sorted(same_card)[0])} row",
                }
            )
            continue
        others = {
            key
            for key in holders.get(product_id, set()) - {card["card_key"]}
            if variant.get(key) == variant.get(card["card_key"])
        }
        if others:
            rows.append(
                {
                    **card,
                    "group": group,
                    "product_id": product_id,
                    "product_name": str(chosen.get("name")),
                    "status": f"id already on {sorted(others)[0]}",
                }
            )
            continue
        rows.append(
            {
                **card,
                "group": group,
                "product_id": product_id,
                "product_name": str(chosen.get("name")),
                "status": "write",
            }
        )
        writes.append((card["card_key"], product_id, group, str(chosen.get("name"))))

    statuses = Counter(row["status"] for row in rows)
    by_set = Counter(row["set_id"] for row in rows if row["status"] == "write")
    print(
        f"{len(cards):,} EUR-only cards | {len(writes):,} ids to write | "
        f"{len(cards) - len(writes):,} left alone"
    )
    print(
        f"group listings: {len(listings.rows):,} used | {len(listings.fetched):,} downloaded"
        + (f" | {len(listings.failed):,} could not be downloaded" if listings.failed else "")
    )
    for status, count in statuses.most_common():
        print(f"  {count:>4}  {status}")
    print("sets:", ", ".join(f"{set_id} {n}" for set_id, n in by_set.most_common(12)))

    Path(args.csv).parent.mkdir(parents=True, exist_ok=True)
    with Path(args.csv).open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(
            handle, fieldnames=["card_key", "set_id", "local_id", "name", "variant", "group", "product_id", "product_name", "status"]
        )
        writer.writeheader()
        writer.writerows(rows)
    print(f"wrote {args.csv}")

    print("first matches:")
    shown = 0
    for row in rows:
        if row["status"] == "write" and shown < 8:
            print(f"  {row['card_key']} -> {row['product_id']} ({row['product_name']}, group {row['group']})")
            shown += 1

    if not args.apply:
        print("dry run: nothing written (add --apply)")
        conn.close()
        return 0

    now = db.utcnow()
    with conn:
        conn.executemany(
            """INSERT INTO card_external_id
                 (card_key, source_id, external_id, printing, observed_at)
               SELECT ?,?,?,NULL,?
                WHERE NOT EXISTS (SELECT 1 FROM card_external_id
                                   WHERE card_key = ? AND source_id = ? AND external_id = ?)""",
            [
                (card_key, BRIDGE_SOURCE, product_id, now, card_key, BRIDGE_SOURCE, product_id)
                for card_key, product_id, _, _ in writes
            ],
        )
        db.record_issue(
            conn,
            severity="info",
            kind="bridge_backfill",
            detail=(
                f"{len(writes):,} TCGplayer ids written for cards that showed a Cardmarket "
                f"price in EUR only, matched on number and name in the set's own TCGplayer "
                f"group (scripts/add_eur_bridge.py). "
                + "; ".join(f"{status} {count}" for status, count in statuses.most_common() if status != "write")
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
