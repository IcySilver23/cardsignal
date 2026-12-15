"""Read grade values for a whole set from one PriceCharting set page. No key needed.

    .venv/Scripts/python.exe scripts/import_set_quotes.py --all-sets --dry-run
    .venv/Scripts/python.exe scripts/import_set_quotes.py --all-sets
    .venv/Scripts/python.exe scripts/import_set_quotes.py --set pokemon-surging-sparks

A card page carries 16 values and costs one request, so reading the catalogue that way
takes hours. PriceCharting's set page carries one row per card with three numbers in it —
Ungraded, Grade 9 and PSA 10 — and lists 150 cards, so one request answers a whole set.
The two grades a grading decision needs are on that row; the rest of the card page's
table (grades 1-9.5, other companies) is not needed for it.

PSA 10 and Grade 9 are stored, as `graded_quote` rows: they are the same two fields the
card page's own table publishes, and a spot check of one card agreed with its stored
values to the cent. Ungraded is stored too, as a `guide_ungraded` row per card: it is the
published value of this printing, and it is what prices the 1st edition cards whose
marketplace number belongs to the other printing (migration 025). Both rows carry the set
page's URL and the day it was read.

A row is matched to a card by its number and its printing words: `Mewtwo [1st Edition]
#10` is the 1st-edition card, a row with no printing words is the plain card. When a
number has several rows and none of them is this card's printing, the card gets no value
instead of a guess. A set page lists at most 150 rows, so a set bigger than that reports
how many of its cards were not on the page.

Output is ASCII only: the Windows console is cp1252.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from packages.common import config, db  # noqa: E402
from services.workers import graded_quotes  # noqa: E402

USER_AGENT = graded_quotes.USER_AGENT
SET_URL = "https://www.pricecharting.com/console/{slug}"

ROW = re.compile(r'<tr id="product-\d+".*?</tr>', re.S)
TITLE = re.compile(r'<td class="title"[^>]*>\s*<a href="([^"]+)">([^<]+)</a>', re.S)
PRICE = {
    "ungraded": re.compile(
        r'class="price numeric used_price">\s*<span class="js-price">([^<]+)</span>', re.S
    ),
    "grade9": re.compile(
        r'class="price numeric cib_price">\s*<span class="js-price">([^<]+)</span>', re.S
    ),
    "psa10": re.compile(
        r'class="price numeric new_price">\s*<span class="js-price">([^<]+)</span>', re.S
    ),
}


def normalised_number(value: str) -> str:
    """`#013` and `#13` are the same card number; `TG01` keeps its letters."""
    text = re.sub(r"[^A-Za-z0-9]", "", str(value or "")).upper()
    return text.lstrip("0") or ("0" if text else "")


def parse_set_page(html: str) -> list[dict]:
    """Every card row on a set page: page URL, title, number, printing marks, three values."""
    rows: list[dict] = []
    for block in ROW.findall(html):
        title = TITLE.search(block)
        if not title:
            continue
        href, text = title.group(1), " ".join(title.group(2).split())
        number = text.rsplit("#", 1)[-1].strip() if "#" in text else ""
        name = text.rsplit("#", 1)[0].strip()
        values = {}
        for key, pattern in PRICE.items():
            found = pattern.search(block)
            values[key] = graded_quotes._money(found.group(1)) if found else None
        rows.append(
            {
                "href": href,
                "title": text,
                "name": name,
                "number": normalised_number(number),
                "marks": graded_quotes.printing_marks(name),
                **values,
            }
        )
    return rows


def assign(rows: list[dict], card: dict) -> dict | None:
    """The row that is this card, or None when the page does not hold it unambiguously."""
    same = [
        row for row in rows
        if row["number"] == normalised_number(card["local_id"])
        and label_names_own_product(row["title"], card.get("variant") or "")
    ]
    if not same:
        return None
    if len(same) == 1:
        # One product for this number: the page prices the card, whatever printing it is.
        # A printing word on it that the card is not (a reverse row for a plain card) means
        # the page does not price this card.
        return same[0] if graded_quotes.fits_printing(same[0]["marks"], card["variant"]) else None
    fitting = [row for row in same if graded_quotes.fits_printing(row["marks"], card["variant"])]
    return fitting[0] if len(fitting) == 1 else None


def quotes_for(card: dict, row: dict, source_url: str, observed_on: str) -> list[dict]:
    """The two graded rows the set page carries, in the shape `graded_quotes.store` wants."""
    out: list[dict] = []
    for value, company, grade, label in (
        (row.get("psa10"), "PSA", 10.0, "PSA 10"),
        (row.get("grade9"), graded_quotes.GENERIC, 9.0, "Grade 9 (any company)"),
    ):
        if value is None or value <= 0:
            continue
        out.append(
            {
                "quote_key": f"{graded_quotes.SOURCE_ID}:{card['card_key']}:{company}:{grade:g}",
                "card_key": card["card_key"],
                "grading_company": company,
                "grade": grade,
                "label": label,
                "value": value,
                "currency": "USD",
                "observed_on": observed_on,
                "source_url": source_url,
                # The value came from the set listing, not from the card's own page. The
                # card page prints this, so a reader knows which page to open.
                "picked_by": "set_page",
            }
        )
    return out


UNGRADED_INSERT = """
INSERT OR REPLACE INTO guide_ungraded
  (card_key, source_id, value, currency, label, observed_on, source_url, read_at)
VALUES (?,?,?,?,?,?,?,?)
"""


def ungraded_for(card: dict, row: dict, source_url: str, observed_on: str, read_at: str) -> dict | None:
    """The row's Ungraded value as a `guide_ungraded` row, or None when it carries none.

    `label` is the page's own title for the row, so the stored value says which printing it
    describes: `Charizard [1st Edition] #4` is not `Charizard #4`.
    """
    value = row.get("ungraded")
    if value is None or value <= 0:
        return None
    return {
        "card_key": card["card_key"],
        "source_id": graded_quotes.SOURCE_ID,
        "value": round(float(value), 2),
        "currency": "USD",
        "label": row["title"],
        "observed_on": observed_on,
        "source_url": source_url,
        "read_at": read_at,
    }


def store_ungraded(conn, rows: list[dict], *, dry_run: bool = False) -> int:
    """Write one ungraded value per card, replacing an older read of the same printing."""
    if dry_run:
        return len(rows)
    for row in rows:
        conn.execute(
            UNGRADED_INSERT,
            (
                row["card_key"],
                row["source_id"],
                row["value"],
                row["currency"],
                row["label"],
                row["observed_on"],
                row["source_url"],
                row["read_at"],
            ),
        )
    conn.commit()
    return len(rows)


# A 1st edition card whose marketplace price is below its own unlimited copy has a number
# from the other printing, so the site needs a guide value for this printing to price it.
# The set page answers most of them; a card past the page's 150-row cut has no row there.
REFUSED_WITHOUT_GUIDE = """
SELECT c.card_key, c.name, c.local_id, c.variant, c.set_id, c.lang,
       s.name AS set_name
  FROM card c
  JOIN card_signal cs ON cs.card_key = c.card_key
  JOIN card b ON b.set_id = c.set_id AND b.lang = c.lang AND b.local_id = c.local_id
            AND b.variant = replace(c.variant, 'first_edition_', '')
  JOIN card_signal bs ON bs.card_key = b.card_key
  LEFT JOIN guide_ungraded g ON g.card_key = c.card_key
  LEFT JOIN card_set s ON s.set_id = c.set_id AND s.lang = c.lang
 WHERE c.variant LIKE 'first_edition_%' AND bs.price > cs.price
   AND g.card_key IS NULL
 ORDER BY c.card_key
"""


# Cards with no marketplace price in USD or EUR and no guide value either. The query
# drops the USD and guide cases; the EUR ones are removed from the list by the caller,
# which asks the same headline query the pages use.
UNPRICED_CANDIDATES = """
SELECT c.card_key, c.name, c.local_id, c.variant, c.set_id, c.lang,
       s.name AS set_name
  FROM card c
  LEFT JOIN card_signal cs ON cs.card_key = c.card_key
  LEFT JOIN guide_ungraded g ON g.card_key = c.card_key
  LEFT JOIN card_set s ON s.set_id = c.set_id AND s.lang = c.lang
 WHERE c.lang = 'en' AND cs.card_key IS NULL AND g.card_key IS NULL
 ORDER BY c.set_id, c.local_id
"""


def unpriced_cards(conn) -> list[dict]:
    """Every card that shows no price in any currency: no USD, no EUR, no guide value."""
    from services.api import queries  # imported here: the worker scripts stay importable alone

    candidates = [dict(row) for row in conn.execute(UNPRICED_CANDIDATES)]
    priced = queries.headline_prices(conn, [card["card_key"] for card in candidates])
    return [card for card in candidates if card["card_key"] not in priced]


def read_card_pages(conn, *, dry_run: bool = False, pause: float = 2.0) -> dict:
    """Read the card's own page for a refused 1st edition the set page did not price.

    The set page lists 150 rows, so a card past that cut has no row there even when
    PriceCharting prices it. The card page is the same source and the same value, and
    `fetch_page` refuses a page whose own heading does not name this card's printing, so
    a value is stored only when the page says it is this printing.
    """
    return _read_pages_for(conn, [dict(row) for row in conn.execute(REFUSED_WITHOUT_GUIDE)],
                           dry_run=dry_run, pause=pause)


def read_unpriced_pages(conn, *, dry_run: bool = False, pause: float = 2.0) -> dict:
    """Read the card's own page for every card that shows no price in any currency.

    Same source, same page check and same stored value as `read_card_pages`: the guide
    value is kept only when the page's heading names this card's number and printing.
    """
    return _read_pages_for(conn, unpriced_cards(conn), dry_run=dry_run, pause=pause)


# The set page lists 150 rows, so for a card number it sometimes carries only another
# product under that number: `Watchog [League Promo] #79` where the plain card has its own
# page elsewhere. A guide value stored from such a row prices another product. These are
# the labels that can name this card itself; any other bracket word is another product.
OWN_PRODUCT_LABELS = {
    "gold star": "",
    "nintendo promo": "",
    "1st edition": "first_edition_",
    "first edition": "first_edition_",
    "holo": "holofoil",
    "holofoil": "holofoil",
    "reverse holo": "reverse_holofoil",
    "reverse holofoil": "reverse_holofoil",
}


def label_names_own_product(label: str | None, variant: str) -> bool:
    """Could this set-page row label be the card itself, for this card's printing?"""
    found = re.search(r"\[([^\]]+)\]", str(label or ""))
    if not found:
        return True
    want = OWN_PRODUCT_LABELS.get(" ".join(found.group(1).lower().split()))
    if want is None:
        return False
    if want == "holofoil":
        return variant == "holofoil"
    if want == "reverse_holofoil":
        return variant == "reverse_holofoil"
    if want == "first_edition_":
        return variant.startswith("first_edition_")
    return True


def foreign_guide_cards(conn) -> list[dict]:
    """Guide-only cards whose stored label names another product (a stamp, a prize pack)."""
    from services.api import queries

    keys = [
        row["card_key"]
        for row in queries.catalogue_page(conn, filter="priced_guide", limit=1000)["results"]
    ]
    out: list[dict] = []
    for key in keys:
        label = conn.execute(
            "SELECT label FROM guide_ungraded WHERE card_key = ?", (key,)
        ).fetchone()
        card = conn.execute(
            """SELECT c.card_key, c.name, c.local_id, c.variant, c.set_id, c.lang,
                      s.name AS set_name
                 FROM card c
                 LEFT JOIN card_set s ON s.set_id = c.set_id AND s.lang = c.lang
                WHERE c.card_key = ?""",
            (key,),
        ).fetchone()
        if label is None or card is None:
            continue
        if not label_names_own_product(label["label"], card["variant"] or ""):
            out.append(dict(card))
    return out


def read_foreign_guide_pages(conn, *, dry_run: bool = False, pause: float = 2.0) -> dict:
    """Read the card's own page for a guide-only card priced from another product's row.

    A value found on the card's own page replaces the old one. When the card's own page
    cannot be decided, the old value (which named a league promo, a prize pack or a stamp)
    is removed, so the card shows its refusal instead of another product's value.
    """
    return _read_pages_for(
        conn, foreign_guide_cards(conn), dry_run=dry_run, pause=pause, drop_foreign=True
    )


def drop_foreign_value(conn, card: dict) -> bool:
    """Remove an old guide value whose set-page label named another product."""
    row = conn.execute(
        "SELECT label FROM guide_ungraded WHERE card_key = ? AND source_id = ?",
        (card["card_key"], graded_quotes.SOURCE_ID),
    ).fetchone()
    if row is None or label_names_own_product(row["label"], card.get("variant") or ""):
        return False
    conn.execute(
        "DELETE FROM guide_ungraded WHERE card_key = ? AND source_id = ?",
        (card["card_key"], graded_quotes.SOURCE_ID),
    )
    conn.commit()
    return True


def _read_pages_for(
    conn, cards: list[dict], *, dry_run: bool = False, pause: float = 2.0,
    drop_foreign: bool = False,
) -> dict:
    written = 0
    refused: list[dict] = []
    catalogue = graded_quotes.catalogue_set_names(conn)
    for card in cards:
        slug_row = conn.execute(
            "SELECT slug FROM pricecharting_set WHERE set_id = ? AND lang = ?",
            (card["set_id"], card["lang"]),
        ).fetchone()
        try:
            pick = graded_quotes.fetch_page(
                card,
                set_slug=slug_row["slug"] if slug_row else None,
                catalogue=catalogue,
            )
        except graded_quotes.NoPage as exc:
            refused.append({"card_key": card["card_key"], "reason": str(exc)})
            if not dry_run:
                # Stored, so the card page says why it still shows no guide value.
                graded_quotes.store_refusal(
                    conn, card, kind=exc.kind, detail=str(exc), candidates=exc.candidates
                )
                if drop_foreign:
                    drop_foreign_value(conn, card)
            continue
        # A search can open a card page directly, and that path checks the number, the name
        # and the set but not the printing. A plain page for a reverse holo is the other
        # printing's value, so the heading is read here before anything is stored:
        # `fits_printing` is the same rule the search pick uses.
        title = graded_quotes._heading(pick.html)
        marks = graded_quotes.page_printing(pick.html)
        if not graded_quotes.fits_printing(marks, card.get("variant") or ""):
            reason = (
                f"the page's heading {title!r} names "
                + (", ".join(sorted(marks)) if marks else "no printing")
                + f", not this card's printing ({card.get('variant')})"
            )
            refused.append({"card_key": card["card_key"], "reason": reason})
            if not dry_run:
                graded_quotes.store_refusal(conn, card, kind="another_card", detail=reason)
                if drop_foreign:
                    drop_foreign_value(conn, card)
            continue
        values = dict(graded_quotes.parse_values(pick.html))
        ungraded = next(
            (value for label, value in values.items() if label.lower().startswith("ungraded")),
            None,
        )
        row = {"title": graded_quotes._heading(pick.html), "ungraded": ungraded}
        guide = ungraded_for(card, row, pick.url, date.today().isoformat(), db.utcnow())
        if guide is None:
            refused.append(
                {"card_key": card["card_key"], "reason": "the page carries no ungraded value"}
            )
            if not dry_run and drop_foreign:
                drop_foreign_value(conn, card)
            continue
        store_ungraded(conn, [guide], dry_run=dry_run)
        if not dry_run:
            # A value found now is the answer; an older refusal for this card is not.
            graded_quotes.clear_refusal(conn, card["card_key"])
        written += 1
        if pause and not dry_run:
            time.sleep(pause)
    return {"cards": len(cards), "written": written, "refused": refused}


def cards_in_set(conn, set_id: str, lang: str) -> list[dict]:
    return [
        {"card_key": row["card_key"], "local_id": row["local_id"], "variant": row["variant"]}
        for row in conn.execute(
            """SELECT card_key, local_id, variant FROM card
                WHERE set_id = ? AND lang = ? ORDER BY card_key""",
            (set_id, lang),
        )
    ]


def read_set(conn, entry: dict, *, dry_run: bool, pause: float) -> dict:
    """One set page: fetch, parse, match, store. Returns the set's entry for the report."""
    url = SET_URL.format(slug=entry["slug"])
    started = time.monotonic()
    try:
        response = requests.get(
            url, headers={"User-Agent": USER_AGENT, "Accept-Language": "en-US,en;q=0.9"},
            timeout=40,
        )
    except requests.RequestException as exc:
        return {**entry, "error": f"could not reach PriceCharting: {exc}"}
    if response.status_code >= 400:
        return {**entry, "error": f"PriceCharting answered {response.status_code}"}
    rows = parse_set_page(response.text)
    if not rows:
        return {**entry, "error": "the set page carries no card rows"}

    cards = cards_in_set(conn, entry["set_id"], entry["lang"])
    today = date.today().isoformat()
    read_at = db.utcnow()
    written = 0
    matched = 0
    guided = 0
    quotes: list[dict] = []
    ungraded: list[dict] = []
    for card in cards:
        row = assign(rows, card)
        if row is None:
            continue
        matched += 1
        card_quotes = quotes_for(card, row, url, today)
        quotes.extend(card_quotes)
        guide = ungraded_for(card, row, url, today, read_at)
        if guide is not None:
            ungraded.append(guide)
        if card_quotes and not dry_run:
            graded_quotes.clear_refusal(conn, card["card_key"])
    if not dry_run and quotes:
        written = graded_quotes.store(conn, quotes)["written"]
    if ungraded:
        guided = store_ungraded(conn, ungraded, dry_run=dry_run)
    if pause and not dry_run:
        time.sleep(pause)
    return {
        **entry,
        "url": url,
        "rows": len(rows),
        "cards": len(cards),
        "matched": matched,
        "written": written,
        "ungraded": guided,
        "seconds": round(time.monotonic() - started, 1),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Read grade values from PriceCharting set pages")
    parser.add_argument("--set", action="append", default=[], help="PriceCharting set slug (repeatable)")
    parser.add_argument("--all-sets", action="store_true", help="every mapped set")
    parser.add_argument("--limit", type=int, default=0, help="stop after this many sets")
    parser.add_argument("--workers", type=int, default=1, help="set pages read at once (default 1)")
    parser.add_argument("--pause", type=float, default=1.2, help="seconds between pages (default 1.2)")
    parser.add_argument("--dry-run", action="store_true", help="read and match, write nothing")
    parser.add_argument(
        "--refused-card-pages",
        action="store_true",
        help="read the card page for each refused 1st edition the set page did not price",
    )
    parser.add_argument(
        "--unpriced-card-pages",
        action="store_true",
        help="read the card page for each card that shows no price in any currency",
    )
    parser.add_argument(
        "--foreign-guide-pages",
        action="store_true",
        help="read the card page for each guide-only card whose label names another product",
    )
    parser.add_argument("--db", default=None, help="database to write")
    parser.add_argument("--json", action="store_true", help="print the report as JSON")
    args = parser.parse_args(argv)

    conn = db.connect(Path(args.db) if args.db else None)
    db.apply_migrations(conn)
    db.sync_sources(conn)

    if args.refused_card_pages or args.unpriced_card_pages or args.foreign_guide_pages:
        report = (
            read_foreign_guide_pages
            if args.foreign_guide_pages
            else read_unpriced_pages if args.unpriced_card_pages else read_card_pages
        )(conn, dry_run=args.dry_run, pause=args.pause)
        conn.close()
        if args.json:
            print(json.dumps(report, indent=2))
        else:
            print(
                f"{report['cards']} refused card(s), {report['written']} ungraded value(s) written"
                + (" (dry run: nothing written)" if args.dry_run else "")
            )
            for item in report["refused"]:
                print(f"  {item['card_key']}: {item['reason']}")
        return 0

    sql = """SELECT slug, set_id, lang, evidence FROM pricecharting_set"""
    params: list[str] = []
    if args.set:
        sql += f" WHERE slug IN ({', '.join('?' for _ in args.set)})"
        params.extend(args.set)
    sql += " ORDER BY slug"
    entries = [dict(row) for row in conn.execute(sql, params)]
    # Every promo list shares PriceCharting's one Promo page, and card numbers repeat
    # across those lists (SWSH001, SM01, XY01, 001), so a row matched by number here could
    # land on another set's card. Promo cards are read one page at a time by
    # `fetch_graded_quotes.py --card`, where the card's own number and name decide.
    shared = [entry for entry in entries if entry.get("evidence") == "promo"]
    if shared:
        entries = [entry for entry in entries if entry.get("evidence") != "promo"]
        print(
            f"skipped {len(shared)} promo set(s): they share one Promo page, so read them"
            " with fetch_graded_quotes.py --card"
        )
    if args.limit:
        entries = entries[: args.limit]
    if not entries:
        print("no mapped PriceCharting set matched")
        return 1

    workers = max(1, min(8, args.workers))
    started = time.monotonic()
    report: list[dict] = []
    lock = threading.Lock()
    local = threading.local()

    def worker_conn():
        if not hasattr(local, "conn"):
            local.conn = db.connect(Path(args.db) if args.db else None)
        return local.conn

    def run(entry: dict) -> dict:
        return read_set(worker_conn(), entry, dry_run=args.dry_run, pause=args.pause)

    print(f"reading {len(entries)} set page(s) with {workers} worker(s)", flush=True)
    done = 0
    if workers == 1:
        for entry in entries:
            result = run(entry)
            report.append(result)
            done += 1
            _print_set(result)
    else:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [pool.submit(run, entry) for entry in entries]
            for future in as_completed(futures):
                result = future.result()
                with lock:
                    report.append(result)
                    done += 1
                    _print_set(result)
                    if done % 20 == 0:
                        print(f"[{done}/{len(entries)}] sets read", flush=True)

    conn.close()
    values = sum(item.get("written", 0) for item in report)
    ungraded = sum(item.get("ungraded", 0) for item in report)
    matched = sum(item.get("matched", 0) for item in report)
    errors = [item for item in report if item.get("error")]
    elapsed = round(time.monotonic() - started, 1)
    if args.json:
        print(json.dumps({"sets": report, "values": values, "matched": matched}, indent=2))
    else:
        print(
            f"\n{len(report)} set page(s), {matched} card(s) matched, {values} value(s) written"
            f", {ungraded} ungraded value(s)"
            + (" (dry run: nothing written)" if args.dry_run else "")
            + f" in {elapsed}s"
        )
        if errors:
            print(f"{len(errors)} set page(s) failed; the first is {errors[0]['slug']}: {errors[0]['error']}")
    return 0


def _print_set(result: dict) -> None:
    if result.get("error"):
        print(f"{result['slug']}: {result['error']}", flush=True)
        return
    print(
        f"{result['slug']}: {result['rows']} rows, {result['matched']}/{result['cards']} cards "
        f"matched, {result['written']} values, {result.get('ungraded', 0)} ungraded",
        flush=True,
    )


if __name__ == "__main__":
    raise SystemExit(main())
