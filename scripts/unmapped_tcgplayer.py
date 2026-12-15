"""Do the cards the site cannot price exist on TCGplayer, and what does each one need?

    .venv/Scripts/python.exe scripts/unmapped_tcgplayer.py --limit 0
    .venv/Scripts/python.exe scripts/unmapped_tcgplayer.py --csv data/reports/unmapped819.csv
    .venv/Scripts/python.exe scripts/unmapped_tcgplayer.py --refresh

Every card without a USD price is one of three cases, and only the first two need work:

* **tcg id, unmapped** — the TCGdex bridge has a TCGplayer id for the card, but the
  product's printing contradicts (or does not disambiguate) the row it would land on,
  so the mapper refused it. Needs a decision about that product, not a new id.
* **cardmarket only**  — TCGdex links the card to Cardmarket and to no TCGplayer
  product. Needs a TCGplayer id if TCGplayer sells it.
* **no id**            — TCGdex links the card to no marketplace at all. Same need.

So the question is the same for the last two: is there a TCGplayer product for this
card? TCGplayer's own group listings answer it directly. A set can span several
TCGplayer groups — "Legendary Treasures" also has a "Radiant Collection" group for
its RC subset, "Hidden Fates" a "Shiny Vault" for its SV subset — so each card is
tried against every group its set could be in, and a hit is matched on the card
number first, then the name.

Read-only against the database. Network reads are cached under data/cache, so a
second run over the same groups is offline; --refresh re-downloads.
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from packages.adapters.tcgcsv import TcgCsvLive  # noqa: E402
from packages.common import db  # noqa: E402

CACHE = Path("data/cache/tcgcsv_products")
TCG_SOURCES = ("tcgcsv_live", "tcgcsv_archive")

# Set names diverge between TCGdex and TCGplayer mainly on the promo families, where
# every TCGplayer group is called "… Promos" and the abbreviation is not the set code.
ALIASES = {
    "bwp": "black and white promos",
    "xyp": "xy promos",
    "dpp": "diamond and pearl promos",
    "hgssp": "hgss promos",
    "smp": "sm promos",
    "swshp": "sword shield promo cards",
    "svp": "scarlet violet promo cards",
    "mep": "mega evolution promo",
    "pgo": "pokemon go",
}

VERDICT_KEY = {"sold": "sold", "number only": "number_only", "name only": "name_only", "not listed": "not listed"}


def norm_number(value: str | None) -> str:
    """`46/146` -> `46`, `BW01` -> `BW1`, `SV1/SV94` -> `SV1`, `H01/H32` -> `H1`.

    TCGplayer writes a card number as the fraction printed on the card ("46/146") and
    TCGdex writes the numerator alone, so the denominator goes and the padding goes
    with it: the comparison is of the number, not its formatting.
    """
    text = str(value or "").upper().split("/")[0]
    text = re.sub(r"[^A-Z0-9]", "", text)
    match = re.match(r"^([A-Z]*)(\d+)$", text)
    if match:
        return f"{match.group(1)}{int(match.group(2))}"
    return text


def norm_name(value: str | None) -> str:
    """The card's name with the annotations TCGplayer adds and TCGdex does not.

    "Rayquaza EX -BW47", "Solosis (74)", "N (Supporter) - BW100" and "Poke Ball" are
    the same cards as "Rayquaza-EX", "Solosis", "N" and "Poké Ball" once the printing
    note and the accent are removed.
    """
    text = unicodedata.normalize("NFKD", str(value or ""))
    text = text.encode("ascii", "ignore").decode()
    text = text.replace("'", "").replace("’", "").lower()  # Rocket's == Rockets
    text = re.sub(r"\([^)]*\)", " ", text)  # "(74)", "(Team Plasma)"
    text = text.split(" - ")[0].split(" -")[0]  # " - BW47", " -BW47"
    text = re.sub(r"[^a-z0-9]+", " ", text)
    return " ".join(text.split())


NUMBER_TOKEN = re.compile(r"[A-Za-z]{0,4}\d{1,3}[a-z]?")


def numbers_in(name: str) -> set[str]:
    """Card numbers TCGplayer puts in the product name instead of its number field.

    A card that shares a printed number with another printing is sold as
    "Golduck (50a)" or "Rayquaza EX - BW47", and its number field just says "50".
    Without this the alternate-art cards of a set look unsold.
    """
    return {norm_number(token) for token in NUMBER_TOKEN.findall(name)}


def words(value: str) -> set[str]:
    return {w for w in norm_name(value).split() if w}


def same_card(ours: str, theirs: str) -> bool:
    """Same name, allowing the subtitle one side has and the other drops.

    "Pokedex HANDY910is" vs "Pokedex (HANDY910is)" and "N" vs "N (Supporter)" are the
    same card; the number already matched, and this is the name agreeing on every word
    the two have in common. Equal names are the common case.
    """
    a, b = words(ours), words(theirs)
    return bool(a) and bool(b) and (a == b or a <= b or b <= a)


def group_score(set_name: str, set_id: str, group_name: str) -> float:
    """Overlap between our set name and a TCGplayer group name, 0..1."""
    alias = ALIASES.get(set_id)
    if alias and alias in norm_name(group_name):
        return 1.0
    ours = words(set_name) - {"promos", "promo", "cards", "black", "star"}
    theirs = words(group_name) - {"promos", "promo", "cards"}
    if not ours or not theirs:
        return 0.0
    return len(ours & theirs) / len(ours | theirs)


def load_gap(conn) -> list[dict]:
    """The cards with no USD price and no mapped product, with the ids they do have."""
    priced = {row[0] for row in conn.execute("SELECT card_key FROM card_signal")}
    mapped = {
        row[0]
        for row in conn.execute(
            "SELECT DISTINCT card_key FROM market_product "
            "WHERE card_key IS NOT NULL AND mapping_status <> 'unmapped'"
        )
    }
    tcg_ids: dict[str, list[str]] = defaultdict(list)
    cm_ids: dict[str, list[str]] = defaultdict(list)
    for row in conn.execute("SELECT card_key, source_id, external_id FROM card_external_id"):
        target = tcg_ids if row[1] in TCG_SOURCES else cm_ids
        target[row[0]].append(str(row[2]))

    # The product rows that carry each unmapped id, so the report can say what the
    # mapper refused and why.
    products: dict[tuple[str, str], list[dict]] = defaultdict(list)
    owners: dict[tuple[str, str], str] = {}
    for row in conn.execute(
        "SELECT external_id, source_id, printing, mapping_method, mapping_status, card_key "
        "FROM market_product"
    ):
        key = (row[1], str(row[0]))
        if row[4] == "unmapped":
            products[key].append({"printing": row[2], "method": row[3]})
        elif row[5]:
            owners[key] = row[5]

    cards = []
    for row in conn.execute(
        """SELECT c.card_key, c.set_id, c.local_id, c.name, c.variant, s.name AS set_name
             FROM card c
             LEFT JOIN card_set s ON s.set_id = c.set_id AND s.lang = c.lang"""
    ):
        key = row["card_key"]
        if key in priced or key in mapped:
            continue
        ids = sorted(set(tcg_ids.get(key, [])))
        case = "tcg_id_unmapped" if ids else ("cardmarket_only" if cm_ids.get(key) else "no_id")
        cards.append(
            {
                "card_key": key,
                "set_id": row["set_id"],
                "set_name": row["set_name"] or row["set_id"],
                "local_id": row["local_id"],
                "name": row["name"],
                "variant": row["variant"],
                "case": case,
                "tcg_ids": ids,
                "cm_id": (sorted(cm_ids.get(key, [])) or [None])[0],
                "id_products": [
                    p for source in TCG_SOURCES for p in products.get((source, ids[0]), [])
                ]
                if ids
                else [],
                "id_owner": next(
                    (owners[(source, ids[0])] for source in TCG_SOURCES if (source, ids[0]) in owners),
                    None,
                )
                if ids
                else None,
            }
        )
    return cards


def set_group_votes(conn) -> dict[str, list[str]]:
    """Our set -> the TCGplayer groups its already-mapped products sit in, by size."""
    votes: dict[str, Counter] = defaultdict(Counter)
    for row in conn.execute(
        """SELECT c.set_id, mp.source_category, COUNT(*) AS n
             FROM market_product mp
             JOIN card c ON c.card_key = mp.card_key
            WHERE mp.source_id IN ('tcgcsv_live','tcgcsv_archive')
              AND mp.mapping_status <> 'unmapped'
              AND mp.source_category IS NOT NULL
            GROUP BY 1, 2"""
    ):
        votes[row[0]][str(row[1])] += row[2]
    return {set_id: [gid for gid, _ in counts.most_common()] for set_id, counts in votes.items()}


def candidate_groups(
    set_id: str, set_name: str, known: dict[str, list[str]], groups: list[tuple[str, str]]
) -> list[tuple[str, str, str]]:
    """[(group id, group name, how)] to try for a set, most likely first."""
    names = dict(groups)
    out: list[tuple[str, str, str]] = []
    seen: set[str] = set()
    for gid in known.get(set_id, []):
        if gid in names and gid not in seen:
            out.append((gid, names[gid], "siblings"))
            seen.add(gid)
    # A set whose products are not mapped yet has no vote; its name (or a subset group
    # named after it, "Legendary Treasures: Radiant Collection") finds the group.
    scored = sorted(
        ((group_score(set_name, set_id, gname), gid, gname) for gid, gname in groups),
        reverse=True,
    )
    for score, gid, gname in scored:
        if gid in seen:
            continue
        subset = norm_name(gname).startswith(norm_name(set_name) + " ")
        if score < 0.5 and not subset:
            continue
        out.append((gid, gname, "name"))
        seen.add(gid)
    return out


def group_products(client: TcgCsvLive, group_id: str, *, refresh: bool) -> list[dict]:
    """One group's single-card products, cached: [{id, name, number, rarity}]."""
    CACHE.mkdir(parents=True, exist_ok=True)
    path = CACHE / f"{group_id}.json"
    if path.exists() and not refresh:
        return json.loads(path.read_text(encoding="utf-8"))
    doc = client.get_json(f"{client.cfg.base_url}/tcgplayer/3/{group_id}/products")
    rows = []
    for product in doc.get("results") or []:
        ext = {e.get("name"): e.get("value") for e in product.get("extendedData") or []}
        number = ext.get("Number")
        if not number:
            continue  # sealed product, not a card
        rows.append(
            {
                "id": str(product.get("productId")),
                "name": str(product.get("name") or ""),
                "number": str(number),
                "rarity": ext.get("Rarity"),
            }
        )
    path.write_text(json.dumps(rows), encoding="utf-8")
    return rows


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Do the unpriced cards exist on TCGplayer?")
    ap.add_argument("--csv", metavar="PATH", help="write one row per card")
    ap.add_argument("--limit", type=int, default=20, help="sets to show (0 = all)")
    ap.add_argument("--refresh", action="store_true", help="re-download group listings")
    ap.add_argument("--db", metavar="PATH")
    args = ap.parse_args(argv)

    conn = db.connect(Path(args.db) if args.db else None, readonly=True)
    cards = load_gap(conn)
    known = set_group_votes(conn)
    conn.close()

    client = TcgCsvLive()
    groups = [(str(g.get("groupId")), str(g.get("name") or "")) for g in client.groups()]
    group_names = dict(groups)

    candidates = {
        set_id: candidate_groups(set_id, next(c["set_name"] for c in cards if c["set_id"] == set_id),
                                  known, groups)
        for set_id in {card["set_id"] for card in cards}
    }

    listings: dict[str, list[dict]] = {}
    for options in candidates.values():
        for gid, _gname, _how in options:
            if gid not in listings:
                listings[gid] = group_products(client, gid, refresh=args.refresh)

    index: dict[str, dict[str, list[dict]]] = {}
    for gid, rows in listings.items():
        by_number: dict[str, list[dict]] = defaultdict(list)
        for row in rows:
            by_number[norm_number(row["number"])].append(row)
            for token in numbers_in(row["name"]) - {norm_number(row["number"])}:
                by_number[token].append(row)
        index[gid] = by_number

    for card in cards:
        options = candidates[card["set_id"]]
        number = norm_number(card["local_id"])
        best: tuple[str, str, str, list[dict], str] | None = None
        for gid, gname, how in options:
            found = index.get(gid, {}).get(number, [])
            if not found:
                continue
            named = [p for p in found if same_card(card["name"], p["name"])]
            verdict = "sold" if named else "number only"
            if best is None or (verdict == "sold" and best[4] != "sold"):
                best = (gid, gname, how, named or found, verdict)
            if verdict == "sold":
                break
        if best is None:
            # No number matched. Before calling the card unsold, ask whether the name is
            # there under another number: Classic Collection cards are listed as the
            # reprint's number, and a card can be sold with its number missing a suffix.
            for gid, gname, how in options:
                found = [p for p in listings.get(gid, []) if same_card(card["name"], p["name"])]
                if found:
                    best = (gid, gname, how, found, "name only")
                    break
        if best is None:
            # A pseudo-set with no group of its own ("Yellow A Alternate") still holds
            # cards TCGplayer sells inside their parent set's group, so look in every
            # group already loaded — requiring both the number and the name.
            for gid, gname in group_names.items():
                found = [
                    p
                    for p in index.get(gid, {}).get(number, [])
                    if same_card(card["name"], p["name"])
                ]
                if found:
                    best = (gid, gname, "searched", found, "sold")
                    break
        if best is None:
            gid, gname, how = options[0] if options else ("", "", "none")
            card.update(group_id=gid, group_name=gname, group_how=how, matches=[], verdict="not listed")
        else:
            gid, gname, how, matches, verdict = best
            card.update(group_id=gid, group_name=gname, group_how=how, matches=matches, verdict=verdict)

    # What each one needs.
    for card in cards:
        ids = ", ".join(
            f"{m['id']} ({m['name']}{', ' + m['rarity'] if m['rarity'] else ''})"
            for m in card["matches"]
        )
        if card["case"] == "tcg_id_unmapped" and card["id_owner"]:
            # TCGplayer sells one product for two rows TCGdex split (shadowless vs
            # 1st edition, plain vs reverse). The sibling already owns the price.
            card["action"] = (
                f"no separate price: id {card['tcg_ids'][0]} already prices "
                f"{card['id_owner']}"
            )
        elif card["case"] == "tcg_id_unmapped" and card["id_products"]:
            product = (card["id_products"] or [{}])[0]
            method = product.get("method") or "unmapped"
            printing = product.get("printing") or "?"
            card["action"] = (
                f"decide id {card['tcg_ids'][0]}: product printing '{printing}' vs card "
                f"printing '{card['variant']}', mapper refused it as {method}"
            )
        elif card["case"] == "tcg_id_unmapped":
            card["action"] = f"nothing yet: no price row captured for id {card['tcg_ids'][0]}"
        elif card["verdict"] == "sold":
            card["action"] = f"add bridge id {ids} then re-map"
        elif card["verdict"] == "number only":
            card["action"] = f"check by hand: number {card['local_id']} is {ids}, name differs"
        elif card["verdict"] == "name only":
            card["action"] = f"check by hand: TCGplayer lists {ids} under another number"
        elif card["group_id"]:
            card["action"] = "nothing: TCGplayer lists no card with this number in this group"
        else:
            card["action"] = "find the TCGplayer group first: no set match"

    per_set: dict[str, dict] = {}
    for card in cards:
        entry = per_set.setdefault(
            card["set_id"],
            {
                "name": card["set_name"],
                "groups": [],
                "cards": 0,
                "sold": 0,
                "number_only": 0,
                "name_only": 0,
                "not listed": 0,
                "cases": Counter(),
            },
        )
        label = f"{card['group_id']} {group_names.get(card['group_id'], '')}".strip()
        if label and label not in entry["groups"]:
            entry["groups"].append(label)
        entry["cards"] += 1
        entry["cases"][card["case"]] += 1
        entry[VERDICT_KEY[card["verdict"]]] += 1

    ordered = sorted(per_set.items(), key=lambda kv: -kv[1]["cards"])
    shown = ordered if args.limit == 0 else ordered[: args.limit]
    print(f"{'set':9s} {'cards':>5s} {'sold':>5s} {'num?':>5s} {'name?':>5s} {'none':>5s}  "
          f"{'no id':>5s} {'cm':>4s} {'tcg?':>5s}  tcgplayer group")
    print("-" * 110)
    for set_id, e in shown:
        print(
            f"{set_id:9s} {e['cards']:5d} {e['sold']:5d} {e['number_only']:5d} "
            f"{e['name_only']:5d} {e['not listed']:5d}  {e['cases']['no_id']:5d} "
            f"{e['cases']['cardmarket_only']:4d} {e['cases']['tcg_id_unmapped']:5d}  "
            f"{'; '.join(e['groups'])[:46] or '-'}"
        )
    if args.limit and len(ordered) > args.limit:
        print(f"({len(ordered) - args.limit} more sets not shown)")

    totals = Counter(card["verdict"] for card in cards)
    cases = Counter(card["case"] for card in cards)
    unique = len({card["card_key"] for card in cards})
    print("-" * 110)
    print(
        f"{len(cards):,} rows ({unique:,} distinct cards) in {len(ordered)} sets | "
        f"sold on TCGplayer {totals['sold']:,} (needs a bridge id) | number matches, name "
        f"differs {totals['number only']:,} | name listed under another number "
        f"{totals['name only']:,} | not listed {totals['not listed']:,}"
    )
    print(
        f"by case: no marketplace id {cases['no_id']:,} | Cardmarket only "
        f"{cases['cardmarket_only']:,} | TCGplayer id refused {cases['tcg_id_unmapped']:,}"
    )

    if args.csv:
        path = Path(args.csv)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", newline="", encoding="utf-8") as fh:
            writer = csv.writer(fh)
            writer.writerow(
                ["card_key", "set_id", "set_name", "local_id", "name", "variant",
                 "case", "verdict", "tcgplayer_group", "group_name", "group_source",
                 "tcgplayer_products", "action"]
            )
            for card in sorted(cards, key=lambda c: (c["set_id"], norm_number(c["local_id"]))):
                writer.writerow(
                    [card["card_key"], card["set_id"], card["set_name"], card["local_id"],
                     card["name"], card["variant"], card["case"], card["verdict"],
                     card["group_id"], card["group_name"], card["group_how"],
                     "; ".join(f"{m['id']}:{m['name']}" for m in card["matches"]),
                     card["action"]]
                )
        print(f"wrote {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
