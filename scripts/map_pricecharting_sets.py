"""Map every catalogue set to the PriceCharting set page, so no card is read from another set.

    .venv/Scripts/python.exe scripts/map_pricecharting_sets.py
    .venv/Scripts/python.exe scripts/map_pricecharting_sets.py --set lc --dry-run
    .venv/Scripts/python.exe scripts/map_pricecharting_sets.py --recheck --json

A PriceCharting card page is `/game/<set-slug>/<card-slug>`, so the set is part of the
page's address. Our reader only asked that every word of our set name appear in the path,
and `pokemon-base-set-2` carries the words of `Base Set`. That is how a card can be quoted
from another set's page, and how two pages can stay inseparable and be refused.

Every set that has a card is mapped here, not only the sets with refused cards. The mapping is read, not guessed: the candidate set slugs come from the pages our own readings
already name, from the search pages of the set's cards, and from the path our set name
would give. Each candidate is fetched as a set page, and the mapping is written only when
exactly one set page's own heading names our set. To be read, our `Neo Destiny` needs a
page headed `Neo Destiny` - and `Base Set` is not `Base Set 2`.

Our catalogue shortens a few names: our `151` is PriceCharting's `Scarlet & Violet 151`.
A page headed with our whole set name at its end is that set, unless the extra words in
front name a language or an edition (then it is a different printing of the same set, and
`Chinese Base Set` is not `Base Set`). Two pages that name our set never choose one. The
name rule itself lives in the reader (`graded_quotes.set_names_match`), because a fetched
card page's heading is judged by it too; here it only reads set pages.

PriceCharting names some sets our catalogue names differently, and no heading will ever
match: our `McDonald's Collection 2016` is their `McDonalds 2016`. A set page also lists
the cards it holds, under its own set path, so the second reading is by cards: a page that
lists every card of our set, by number and by name, is our set. The way a mapping was read
is stored with it (`evidence`: `heading` or `cards`), so a mapping never gets bolder
without saying so.

Output is ASCII only: the Windows console is cp1252.
"""

from __future__ import annotations

import argparse
import html as htmllib
import json
import re
import sys
import time
import unicodedata
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from packages.common import db  # noqa: E402
from services.workers import graded_quotes  # noqa: E402

CONSOLE_URL = "https://www.pricecharting.com/console/{slug}"

# The set page says `Prices for Pokemon Neo Destiny Pokemon Cards`; the title says
# `Pokemon Neo Destiny Card Prices`. Either is the page naming its own set.
SET_HEADING = re.compile(r"Prices for\s+(.+?)\s+Pokemon Cards", re.I | re.S)
SET_TITLE = re.compile(r"<title>\s*(.+?)\s*Card Prices", re.I | re.S)
GAME_PATH = re.compile(r"pricecharting\.com/game/([^/\"?]+)/")
CARD_LINK = re.compile(r'href="[^"]*?/game/([^/"]+)/([^"]+)"')

# A listing is only evidence when the set is big enough to tell two sets apart.
LISTING_MIN_CARDS = 3

# Set pages are cheap but not free: a rate limit costs the whole run, so a set is offered
# this many candidates at a time and the pages that name our set are the answer.
CANDIDATES = 8
STORED_URLS = 12

INSERT = """
INSERT OR REPLACE INTO pricecharting_set
  (set_id, lang, slug, page_name, page_url, read_at, evidence, evidence_detail)
VALUES (?,?,?,?,?,?,?,?)
"""


def get_html(url: str, session: requests.Session, timeout: int = 40) -> str:
    """One page, with the waits a rate limit needs. A hard failure is an empty page."""
    for attempt in range(1, 4):
        try:
            response = session.get(url, timeout=timeout)
        except requests.RequestException:
            if attempt == 3:
                return ""
            time.sleep(5 * attempt)
            continue
        if response.status_code in (429, 500, 502, 503, 504) and attempt < 3:
            time.sleep(20 * attempt)
            continue
        return response.text if response.status_code < 400 else ""
    return ""


def _text(markup: str) -> str:
    """The words of a fragment, with its tags and its `&amp;` entities removed."""
    return " ".join(re.sub(r"<[^>]+>", "", htmllib.unescape(markup)).split())


def set_slugs_in(html: str) -> list[str]:
    """The set slugs the page links cards under, in the order they appear.

    A slug can carry `&` (`pokemon-heartgold-&-soulsilver`), which the page writes as
    `&amp;`, so the entity is decoded before the slug is used as a path.
    """
    return list(dict.fromkeys(htmllib.unescape(slug) for slug in GAME_PATH.findall(html)))


def set_slug_in_url(url: str) -> str:
    """The set slug a stored card page sits under, or '' when the url names no set."""
    match = GAME_PATH.search(str(url or ""))
    return htmllib.unescape(match.group(1)) if match else ""


def slug_from_name(name: str) -> str:
    """The set path our own set name would have, as one more candidate to check.

    A search page sometimes names no set we own (`Rising Rivals` was listed nowhere among
    the results), so the obvious path is tried too. It is still only accepted when the
    page it opens names our set.
    """
    text = unicodedata.normalize("NFKD", str(name or ""))
    text = "".join(ch for ch in text if not unicodedata.combining(ch)).lower()
    text = re.sub(r"[^a-z0-9]+", "-", text.replace("&", " and ")).strip("-")
    return f"pokemon-{text}"


def page_set_name(html: str) -> str:
    """The set name a PriceCharting set page gives for itself, or '' when it names none."""
    for pattern in (SET_HEADING, SET_TITLE):
        match = pattern.search(html)
        if match:
            name = _text(match.group(1))
            return re.sub(r"^Pokemon\s+", "", name, flags=re.I).strip()
    return ""


# Words that turn a set page into another printing of the same set, and the name comparison
# itself, live in the reader: the fetched page's heading is judged by the same rule, so a
# mapping and a read can never disagree about which set a name belongs to.
compact_name = graded_quotes.compact_set_name
names_our_set = graded_quotes.set_names_match


def choose(names: dict[str, str], our_name: str) -> str | None:
    """The one set slug whose page names our set, or None when it is not exactly one.

    A page whose name is our name exactly settles the question, even when a page with
    words in front of our name is also in the list. Without one, a single page that ends
    with our name is taken; two such pages choose nothing.
    """
    wanted = compact_name(our_name)
    exact = [
        slug
        for slug, page_name in names.items()
        if page_name and compact_name(page_name) == wanted
    ]
    if exact:
        return exact[0] if len(exact) == 1 else None
    hits = [
        slug
        for slug, page_name in names.items()
        if page_name and names_our_set(page_name, our_name)
    ]
    return hits[0] if len(hits) == 1 else None


# PriceCharting files every promo card in one set, `Promo`, with no set page of its own for
# our `SWSH Black Star Promos`, `Wizards Black Star Promos` and the rest. No page will ever
# name those sets, so the mapping is read from the one page that does exist: it names a
# promo set, and the search for a card of our promo set lands on a page under it.
PROMO_SLUG = "pokemon-promo"
PROMO_WORDS = frozenset({"promo", "promos", "promotional"})


# Every set that has a card: a set with no cards cannot be read from, and a set whose
# cards were all refused is the case this mapping was first built for.
SETS = """
SELECT DISTINCT c.set_id, c.lang, s.name AS set_name
  FROM card c
  JOIN card_set s ON s.set_id = c.set_id AND s.lang = c.lang
 WHERE 1 = 1
"""

# The set paths our own readings already name: the cheapest candidates, because no search
# is needed to find them. A path that belongs to another set is still only a candidate -
# its set page has to name our set, or it is not written.
STORED_PATHS = """
SELECT q.source_url, COUNT(*) AS rows
  FROM graded_quote q
  JOIN card c ON c.card_key = q.card_key
 WHERE q.source_id = 'pricecharting_web' AND c.set_id = ? AND c.lang = ?
 GROUP BY q.source_url
 ORDER BY rows DESC
 LIMIT ?
"""

SET_CARDS = """
SELECT c.card_key, c.name, c.local_id, c.variant, c.set_id, c.lang
  FROM card c
 WHERE c.set_id = ? AND c.lang = ?
 ORDER BY c.local_id
 LIMIT 2
"""

ALL_CARDS = """
SELECT c.card_key, c.name, c.local_id
  FROM card c
 WHERE c.set_id = ? AND c.lang = ?
 ORDER BY c.local_id
"""


def listed_cards(html: str, slug: str) -> list[str]:
    """The card slugs a set page lists under its own set path."""
    wanted = htmllib.unescape(slug).lower()
    return list(
        dict.fromkeys(
            htmllib.unescape(card)
            for set_path, card in CARD_LINK.findall(html)
            if htmllib.unescape(set_path).lower() == wanted
        )
    )


def number_key(text: str) -> str:
    """A card number as comparable text: `004`, `4` and `TG03`, `tg3` are the same."""
    return re.sub(r"0*(\d+)$", r"\1", str(text or "").strip().lower())


def card_is_listed(slugs: list[str], card: dict) -> bool:
    """Does one of these listed card slugs carry this card's number and every name word?"""
    number = number_key(card["local_id"])
    words = graded_quotes._words(str(card["name"]))
    return any(
        number_key(slug.rsplit("-", 1)[-1]) == number
        and all(word in slug.lower() for word in words)
        for slug in slugs
    )


def cards_listed(html: str, slug: str, cards: list[dict]) -> bool:
    """Does this set page list every card of our set, by number and by name?"""
    listed = listed_cards(html, slug)
    return bool(listed) and all(card_is_listed(listed, card) for card in cards)


def is_promo_set(name: str) -> bool:
    """Is this set one of the promo lists PriceCharting keeps in its single Promo set?"""
    return bool(set(graded_quotes._words(str(name or ""))) & PROMO_WORDS)


def promo_search_agrees(card: dict, session: requests.Session) -> bool:
    """Does PriceCharting's own search file this card in the Promo set?

    The set page is one page with 150 rows, so a big promo set is mostly off it. The
    search answer is not: it lists the promo-set page for this card, under `pokemon-promo`,
    by the card's own number and name. A search page also lists other cards and other
    sets, so only the promo-set links are judged.
    """
    html = get_html(graded_quotes.search_url(card), session)
    return card_is_listed(listed_cards(html, PROMO_SLUG), card)


def read_set_pages(
    slugs: list[str],
    session: requests.Session,
    names: dict[str, str],
    pages: dict[str, str],
    pause: bool,
) -> None:
    """Fetch each set page once: the set name it gives for itself, and its card listing."""
    for slug in slugs[:CANDIDATES]:
        if slug in names:
            continue
        html = get_html(CONSOLE_URL.format(slug=slug), session)
        pages[slug] = html
        names[slug] = page_set_name(html)
        if pause:
            time.sleep(1.5)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Map catalogue sets to PriceCharting set pages"
    )
    parser.add_argument("--set", action="append", default=[], help="set_id (repeatable)")
    parser.add_argument("--limit", type=int, default=0, help="sets to map (0 = all)")
    parser.add_argument(
        "--recheck", action="store_true", help="map a set that already has a row again"
    )
    parser.add_argument("--dry-run", action="store_true", help="read the pages, write nothing")
    parser.add_argument("--no-pause", action="store_true", help="do not wait between pages")
    parser.add_argument("--db", default=None, help="database to write")
    parser.add_argument("--json", action="store_true", help="print the report as JSON")
    args = parser.parse_args(argv)

    sys.stdout.reconfigure(line_buffering=True)
    conn = db.connect(Path(args.db) if args.db else None)
    db.apply_migrations(conn)
    db.sync_sources(conn)

    already = "" if args.recheck else """
       AND NOT EXISTS (SELECT 1 FROM pricecharting_set p
                        WHERE p.set_id = c.set_id AND p.lang = c.lang)"""
    wanted = "" if not args.set else (
        " AND c.set_id IN (" + ",".join("?" * len(args.set)) + ")"
    )
    sets = [
        dict(row)
        for row in conn.execute(
            SETS + already + wanted + " ORDER BY s.name, c.set_id",
            tuple(args.set),
        )
    ]
    if args.limit > 0:
        sets = sets[: args.limit]

    session = requests.Session()
    session.headers.setdefault("User-Agent", graded_quotes.USER_AGENT)
    session.headers.setdefault("Accept-Language", "en-US,en;q=0.9")

    report: dict = {"mapped": 0, "unmapped": 0, "sets": []}
    for index, row in enumerate(sets):
        our_name = str(row["set_name"] or "")
        stored: list[str] = []
        for reading in conn.execute(
            STORED_PATHS, (row["set_id"], row["lang"], STORED_URLS)
        ):
            slug = set_slug_in_url(reading["source_url"])
            if slug and slug not in stored:
                stored.append(slug)
        first = list(dict.fromkeys([slug_from_name(our_name), *stored]))
        names: dict[str, str] = {}
        pages: dict[str, str] = {}
        read_set_pages(first, session, names, pages, pause=not args.no_pause)
        slug = choose(names, our_name)
        evidence, detail = "heading", names.get(slug or "")
        if slug is None:
            # No page we already knew names our set, so the search pages of this set's
            # cards are asked which set paths they lead to - still only written when a
            # set page names our set.
            found: list[str] = []
            for card in conn.execute(SET_CARDS, (row["set_id"], row["lang"])):
                for candidate in set_slugs_in(
                    get_html(graded_quotes.search_url(dict(card)), session)
                ):
                    if candidate not in first and candidate not in found:
                        found.append(candidate)
                if not args.no_pause:
                    time.sleep(1.5)
            read_set_pages(found, session, names, pages, pause=not args.no_pause)
            slug = choose(names, our_name)
            detail = names.get(slug or "")
        if slug is None and is_promo_set(our_name):
            # Every promo list sits in PriceCharting's one Promo set, so the mapping is
            # read from that page and from the search answer for this set's cards. Both
            # have to agree: the page names a promo set, and a card of ours is filed
            # under it. A promo set whose cards the search cannot place stays unmapped.
            if PROMO_SLUG not in names:
                read_set_pages([PROMO_SLUG], session, names, pages, pause=not args.no_pause)
            page_name = names.get(PROMO_SLUG, "")
            if set(graded_quotes._words(page_name)) & PROMO_WORDS:
                cards = [
                    dict(card)
                    for card in conn.execute(SET_CARDS, (row["set_id"], row["lang"]))
                ]
                agreed = [
                    card
                    for card in cards
                    if promo_search_agrees(card, session)
                ]
                if agreed:
                    slug, evidence = PROMO_SLUG, "promo"
                    detail = (
                        f"{page_name!r} files every promo card in one set; our "
                        f"{agreed[0]['name']} {agreed[0]['local_id']} searches to it"
                    )
                    if len(agreed) < len(cards):
                        print(
                            f"{row['set_id']}: {len(cards) - len(agreed)} of {len(cards)}"
                            f" sampled card(s) did not search to {PROMO_SLUG}"
                        )
        if slug is None:
            # No page's name is ours. Some sets are named differently there, so the set
            # page's own card listing is read instead: the page that lists every card of
            # our set is our set. A set of one or two cards is too little to tell.
            cards = [
                dict(card)
                for card in conn.execute(ALL_CARDS, (row["set_id"], row["lang"]))
            ]
            if len(cards) >= LISTING_MIN_CARDS:
                listing = [
                    candidate
                    for candidate, html in pages.items()
                    if cards_listed(html, candidate, cards)
                ]
                if len(listing) == 1:
                    slug, evidence = listing[0], "cards"
                    detail = f"all {len(cards)} card(s) listed"
        seen = ", ".join(f"{key}={value or 'no set name'}" for key, value in names.items())
        if slug is None:
            report["unmapped"] += 1
            report["sets"].append(
                {"set_id": row["set_id"], "set_name": our_name, "seen": names}
            )
            print(
                f"{row['set_id']}: not mapped, no single page names {our_name!r}"
                f" or lists its cards ({seen})"
            )
        else:
            if not args.dry_run:
                conn.execute(
                    INSERT,
                    (
                        row["set_id"],
                        row["lang"],
                        slug,
                        names.get(slug) or "",
                        CONSOLE_URL.format(slug=slug),
                        db.utcnow(),
                        evidence,
                        detail,
                    ),
                )
                conn.commit()
            report["mapped"] += 1
            report["sets"].append(
                {
                    "set_id": row["set_id"],
                    "set_name": our_name,
                    "slug": slug,
                    "page_name": names.get(slug, ""),
                    "evidence": evidence,
                }
            )
            print(
                f"{row['set_id']}: {our_name} -> {slug}"
                f" (read by {evidence}: {detail or 'no set name'})"
            )
        if not args.no_pause and index + 1 < len(sets):
            time.sleep(1.5)

    conn.close()
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(
            f"\n{report['mapped']} set(s) mapped, {report['unmapped']} not mapped"
            + (" (dry run: nothing written)" if args.dry_run else "")
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
