"""Read PriceCharting's published value per grade, with no key and no quota.

Why this exists: the card page should say what a card is worth at each grade without the
user typing anything in, and without a paid key. eBay's sold search blocks scripted reads,
PSA's auction pages now redirect to a sign-in, and CompsAPI needs a key. PriceCharting's
public card page needs none of that: one page per card, and its price table carries a
current value for Ungraded, Grade 7, Grade 8, Grade 9, Grade 9.5 and PSA 10.

What these numbers are, and are not:

* They are PriceCharting's own current values, not sales. Nobody observed a transaction
  for them, so they go to `graded_quote`, never to `graded_sale`, and the ladder marks any
  row that uses one.
* The "Grade 7/8/9/9.5" columns name no grading company, so they are stored under
  `GENERIC` and labelled "any company". They are never mixed into a PSA ladder.
* A page is accepted only when its heading names the same card number we asked for. A
  search that lands on a different card is a refusal, not a near enough match. A page
  whose heading names another set we hold is refused too, even when our set has no
  `pricecharting_set` row: the heading is the page saying which set the card is in.

The page is read once per card and the value is stored with the URL and the read date, so
the site can always show where a number came from.
"""

from __future__ import annotations

import html as htmllib
import re
import sqlite3
import time
import unicodedata
from dataclasses import dataclass
from datetime import date
from html.parser import HTMLParser
from typing import Any, Iterator
from urllib.parse import unquote

import requests

from packages.common import config, db

SOURCE_ID = "pricecharting_web"
BASE_URL = "https://www.pricecharting.com"
CONSOLE_URL = BASE_URL + "/console/{slug}"
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
GENERIC = "GENERIC"

INSERT = """
INSERT OR REPLACE INTO graded_quote
  (quote_key, card_key, source_id, grading_company, grade, label, value, currency,
   observed_on, source_url, picked_by, read_at)
VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
"""


# How many times the site answered "slow down" (429) or an error during this process.
# Reset by the caller if it wants a per-run count; never written to the database.
HTTP_BACKOFFS: dict[int, int] = {}


@dataclass(frozen=True)
class PagePick:
    """The page a card's guide values were read from, and how it was chosen.

    `picked_by` is `search` when the search result was already the card page or only one
    candidate existed, and `printing` when the card's variant chose it among several
    printings. It is read from the pick, never inferred later from the URL.
    """

    url: str
    html: str
    picked_by: str = "search"

    def __iter__(self) -> Iterator[str]:
        """Unpack as `url, html`, so a caller that only needs the page still reads plainly."""
        yield self.url
        yield self.html


class NoPage(RuntimeError):
    """PriceCharting has no page for this card, or the page is a different card.

    `kind` and `candidates` are given where the refusal is raised, not read back from the
    sentence. The sentence is written for a reader and can be reworded; a stored reason
    must not change when someone fixes a message.
    """

    KINDS = ("no_page", "ambiguous", "another_card", "http_error", "unreachable")

    def __init__(
        self,
        message: str,
        *,
        kind: str = "no_page",
        candidates: list[str] | None = None,
    ) -> None:
        super().__init__(message)
        self.kind = kind
        self.candidates = list(candidates or [])


class _PriceTable(HTMLParser):
    """The `#price_data` table: its column headings and the first row of values."""

    def __init__(self) -> None:
        super().__init__()
        self.labels: list[str] = []
        self.values: list[str] = []
        self._in_table = False
        self._in_body = False
        self._done = False
        self._cell: str | None = None
        self._buf: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes = dict(attrs)
        if tag == "table" and attributes.get("id") == "price_data":
            self._in_table = True
            return
        if not self._in_table or self._done:
            return
        if tag == "tbody":
            self._in_body = True
        elif tag in {"th", "td"}:
            self._cell = tag
            self._buf = []

    def handle_endtag(self, tag: str) -> None:
        if not self._in_table:
            return
        if tag == "table":
            self._in_table = False
            self._done = True
            return
        if self._done:
            return
        if tag in {"th", "td"} and self._cell == tag:
            text = " ".join("".join(self._buf).split())
            if tag == "th" and not self._in_body:
                self.labels.append(text)
            elif tag == "td" and self._in_body:
                self.values.append(text)
            self._cell = None
        elif tag == "tr" and self._in_body and self.values:
            self._done = True

    def handle_data(self, data: str) -> None:
        if self._cell:
            self._buf.append(data)


def _money(text: str) -> float | None:
    match = re.search(r"\$([0-9][0-9,]*(?:\.[0-9]{2})?)", text or "")
    if not match:
        return None
    try:
        value = float(match.group(1).replace(",", ""))
    except ValueError:
        return None
    return value if value > 0 else None


def _full_price_pairs(html: str) -> list[tuple[str, float]]:
    """The `Full Price Guide` table: every grade and every company the page publishes.

    That table is a plain two-column list, `Ungraded / Grade 1 ... Grade 9.5 / TAG 10 /
    ACE 10 / SGC 10 / CGC 10 / PSA 10 / BGS 10`, and it is the only place the page names
    a grading company for a grade below 10.
    """
    start = html.find('id="full-prices"')
    if start < 0:
        return []
    end = html.find("</table>", start)
    segment = html[start : end if end > 0 else start + 20000]
    pairs: list[tuple[str, float]] = []
    for label, text in re.findall(
        r"<tr>\s*<td>([^<]+)</td>\s*<td[^>]*>\s*([^<]*?)\s*</td>", segment
    ):
        value = _money(text)
        if value is not None:
            pairs.append((" ".join(label.split()), value))
    return pairs


def parse_values(html: str) -> list[tuple[str, float]]:
    """The (label, value) pairs the page publishes, in page order.

    The full price guide is preferred: it carries the same grades as the summary table and
    adds the company columns (TAG, ACE, SGC, CGC, PSA, BGS). The summary table is the
    fallback for a page that has no full guide.
    """
    pairs = _full_price_pairs(html)
    if pairs:
        return pairs
    parser = _PriceTable()
    parser.feed(html)
    summary: list[tuple[str, float]] = []
    for label, text in zip(parser.labels, parser.values):
        value = _money(text)
        if value is not None:
            summary.append((label, value))
    return summary


def grade_for(label: str) -> tuple[str, float, str] | None:
    """`PSA 10` -> (PSA, 10, "PSA 10"); `Grade 9` -> (GENERIC, 9, "Grade 9 (any company)").

    `Ungraded` is None: the site already holds a raw price from its own capture, and a
    second one from a different source would only invite the two to be compared.
    """
    text = " ".join(label.split())
    if text.lower().startswith("ungraded"):
        return None
    match = re.fullmatch(r"Grade\s+([0-9]+(?:\.[0-9])?)", text, re.IGNORECASE)
    if match:
        grade = float(match.group(1))
        return GENERIC, grade, f"Grade {grade:g} (any company)"
    match = re.fullmatch(r"(PSA|BGS|CGC|SGC|TAG|ACE)\s+([0-9]+(?:\.[0-9])?)", text, re.IGNORECASE)
    if match:
        company = match.group(1).upper()
        grade = float(match.group(2))
        return company, grade, f"{company} {grade:g}"
    # `BGS 10 Black` and `CGC 10 Pristine` are separate products with their own values, and
    # folding either into the plain 10 would overwrite it. They are left out, not merged.
    return None


def number_forms(number: Any) -> list[str]:
    """The ways a card number is written: our catalogue keeps `053`, the page says `53`.

    Letters stay as they are (`TG01`, `SV001`, `H12`); only a leading zero on a plain
    number is dropped, as `normalised_number` does on a set page.
    """
    text = str(number or "").strip().lower()
    short = re.sub(r"^0+(?=[0-9])", "", text)
    return [text] if short == text else [text, short]


def search_url(card: dict[str, Any]) -> str:
    number = number_forms(card["local_id"])[-1]
    query = f"{card['name']} {number}".strip()
    return f"{BASE_URL}/search-products?q={requests.utils.quote(query)}&type=prices"


def _heading(html: str) -> str:
    """The page's own `<h1>`, with its tags and its entities removed.

    A set name can carry `&`, which the page writes as `&amp;`; the entity is decoded so a
    heading reads as the words it shows. `Scarlet &amp; Violet 151` is `Scarlet & Violet 151`.
    """
    heading = re.search(r"<h1[^>]*>(.*?)</h1>", html, re.S)
    if not heading:
        return ""
    text = htmllib.unescape(re.sub(r"<[^>]+>", "", heading.group(1)))
    return " ".join(text.split())


# A card page's heading is `<Name> [Printing] #<num> Pokemon <Set>`, so the words after
# `Pokemon` are the page's own answer to which set this card is in.
CARD_SET_IN_HEADING = re.compile(r"#\s*[^\s]+\s+Pok[e\u00e9]mon\s+(.+)$", re.I)


def heading_set(html: str) -> str:
    """The set a card page's own heading puts the card in, or '' when it names none."""
    match = CARD_SET_IN_HEADING.search(_heading(html))
    return match.group(1).strip() if match else ""

def _words(text: str) -> list[str]:
    return [word for word in re.split(r"[^a-z0-9]+", text.lower()) if len(word) > 2]


def _check(
    card: dict[str, Any],
    html: str,
    url: str,
    *,
    set_slug: str | None = None,
    catalogue: set[str] | None = None,
) -> tuple[str, str]:
    """Accept a page only when its heading names the same card number *and* the same name.

    The number alone is not enough: a search for `Charizard Star 104` lands on a Pikachu
    Gold Star #104 page, because PriceCharting's search is fuzzy and both are #104. The
    heading carries the name, so every word of it must be there.

    With the card's set mapped to a PriceCharting set (`set_slug`), the page's address
    must be under that set. A search can open a card page directly, and its own idea of
    which card this is can come from a set of the same name: `pokemon-base-set-2` carries
    the words of `Base Set`. The set is part of the address, so the address is checked
    even when the search settles on one page.

    `catalogue` is every set name we hold, folded by `compact_set_name`. A set with no
    mapping row is still read by the word rule, so the heading is checked instead: a page
    that names a set we hold, and not this card's set, is another set's page.
    """
    number = str(card["local_id"]).strip()
    title = _heading(html)
    if not any(f"#{form}" in title.lower() for form in number_forms(number)):
        raise NoPage(
            f"PriceCharting matched {title!r}, which is not #{number}", kind="another_card"
        )
    missing = [word for word in _words(str(card["name"])) if word not in title.lower()]
    if missing:
        raise NoPage(
            f"PriceCharting matched {title!r}, which is not {card['name']} #{number}",
            kind="another_card",
        )
    if set_slug and f"/game/{set_slug.lower()}/" not in url.lower():
        raise NoPage(
            f"PriceCharting's page for {card['name']} #{number}"
            f" ({url.rsplit('/', 1)[-1]}) is in another set, not in {set_slug}",
            kind="another_card",
            candidates=[url.rsplit("/", 1)[-1]],
        )
    our_set = str(card.get("set_name") or "")
    page_set = heading_set(html)
    if catalogue and our_set and page_set and not set_names_match(page_set, our_set):
        if compact_set_name(page_set) in catalogue:
            name = url.split("?")[0].rsplit("/", 1)[-1]
            raise NoPage(
                f"PriceCharting's page for {card['name']} #{number} ({name}) is headed"
                f" {page_set!r}, which is another set we hold; this card is in"
                f" {our_set!r}",
                kind="another_card",
                candidates=[name],
            )
    return url, html


# PriceCharting puts the printing in the page name: `charizard-1st-edition-4`,
# `charizard-reverse-holo-146`, `m-rayquaza-ex-jumbo-98`. Our card names its own printing
# in `variant`, so a page that names a different printing is not this card — and when a
# plain page and a reverse-holo page both carry the name and number, the variant is the
# only thing that can choose between them.
# The variants our catalogue names, and so the ones that can pick a printing. Any other
# variant gets no opinion from this rule and the page count stands.
PRINTING_VARIANTS = (
    "normal",
    "holofoil",
    "reverse_holofoil",
    "first_edition_holofoil",
    "first_edition_normal",
)
REVERSE_MARKS = ("reverse-holo", "reverse-holofoil", "reverse-foil")
FIRST_EDITION_MARKS = ("1st-edition", "first-edition")
OTHER_PRINT_MARKS = (
    "jumbo",
    "winner",
    "staff",
    "prerelease",
    "pre-release",
    "shadowless",
    "1999-2000",
    "error",
)


def printing_marks(text: str) -> set[str]:
    """The printing words in a page name or heading, so a variant can be compared to it.

    A page name writes `1st-edition`; a page heading writes `[1st Edition]`. Both are
    folded to the same hyphenated form here, so one rule reads either.
    """
    text = re.sub(r"[\s_]+", "-", str(text or "").lower())
    return {
        mark
        for mark in REVERSE_MARKS + FIRST_EDITION_MARKS + OTHER_PRINT_MARKS
        if mark in text
    }


def page_printing(html: str) -> set[str]:
    """The printing words the page itself names, read from its heading.

    The URL is what the search asked for; the heading is what the page says it is. So the
    check after a printing pick reads the heading and nothing else: a page whose heading
    names no printing has not shown that it is the printing we wanted. PriceCharting does
    name it — `Mewtwo [1st Edition] #10`, `Rayquaza [Reverse Holo] #20`.
    """
    return printing_marks(_heading(html))


def matches_variant(slug: str, variant: str) -> bool:
    """Is this page the printing our card is, when the variant says which printing it is?

    An unknown or empty variant accepts nothing by this rule: it cannot pick a page, so the
    count stays ambiguous rather than a printing being guessed.
    """
    return fits_printing(printing_marks(slug), variant)


# When several pages carry the card's name, number and printing, PriceCharting usually has
# one product for the card itself and extra products for a stamped, patterned or giveaway
# copy of it: `watchog-league-promo-79`, `greavard-cosmos-holo-100`,
# `drakloak-prize-pack-129`, `fraxure-crosshatch-reverse-holo-87`. The slug says which is
# which: the card's own page is its name and its number and nothing else, plus its printing
# words for a card that has them (`holo` for a holofoil card, `reverse-holo` for a reverse
# holo). A page with any other word in its slug names a different product, not this card.

def _slug_parts(slug: str) -> list[str]:
    """The words of a page slug, decoded and folded the way a card name is compared."""
    tail = htmllib.unescape(str(slug or "")).split("?")[0].rsplit("/", 1)[-1].lower()
    text = unicodedata.normalize("NFKD", unquote(tail))
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    return [word for word in re.split(r"[^a-z0-9]+", text) if word]


def _name_parts(name: str) -> list[str]:
    text = unicodedata.normalize("NFKD", str(name or ""))
    text = "".join(ch for ch in text if not unicodedata.combining(ch)).lower()
    return [word for word in re.split(r"[^a-z0-9]+", text) if word]


def page_form(slug: str, card: dict[str, Any]) -> str | None:
    """Which product a page slug is: the plain card, or its holo, reverse or 1st edition
    printing. None means the slug has other words in it (a league promo, a prize pack, a
    cosmos holo, a crosshatch pattern, a stamp), which is a different product.
    """
    words = _slug_parts(slug)
    number = number_forms(card.get("local_id"))
    if number and len(words) > 1 and words[-1] in number:
        words = words[:-1]
    name = _name_parts(str(card.get("name") or ""))
    if not name or words[: len(name)] != name:
        return None
    tail = words[len(name):]
    if not tail:
        return "plain"
    if tail in (["holo"], ["holofoil"]):
        return "holo"
    if tail in (["reverse", "holo"], ["reverse", "holofoil"], ["reverse", "foil"]):
        return "reverse"
    if tail in (["1st", "edition"], ["first", "edition"]):
        return "first_edition"
    return None


# What a card's printing looks like in a page slug, in the order to try it. A holofoil
# card prefers the page PriceCharting names `holo` and takes the plain page only when no
# `holo` page exists; a normal card takes the plain page; a reverse holo or a 1st edition
# card takes the page that names its printing.
FORM_PREFERENCE: dict[str, tuple[str, ...]] = {
    "normal": ("plain",),
    "unlimited": ("plain",),
    "holofoil": ("holo", "plain"),
    "reverse_holofoil": ("reverse",),
    "first_edition_normal": ("first_edition",),
    "first_edition_holofoil": ("first_edition",),
}


def pick_by_form(matches: list[str], card: dict[str, Any]) -> str | None:
    """The one page a card's printing picks among pages for the same name and number.

    A page whose slug carries any other word is a different product and is left out. Two
    pages of the same form still cannot be told apart, so nothing is chosen then and the
    refusal stands.
    """
    variant = str(card.get("variant") or "").lower()
    order = FORM_PREFERENCE.get(variant)
    if not order:
        return None
    forms: dict[str, list[str]] = {}
    for slug in matches:
        form = page_form(slug, card)
        if form:
            forms.setdefault(form, []).append(slug)
    for want in order:
        found = forms.get(want) or []
        if len(found) == 1:
            return found[0]
        if len(found) > 1:
            return None
    return None


def fits_printing(marks: set[str], variant: str) -> bool:
    """Do these printing words belong to a card of this variant?

    One rule, two readers: a candidate's page name before the fetch, and the fetched
    page's own heading after it. If the two ever disagree, the page is refused.
    """
    variant = (variant or "").lower()
    if "reverse" in variant:
        return bool(marks & set(REVERSE_MARKS)) and not (
            marks & (set(FIRST_EDITION_MARKS) | set(OTHER_PRINT_MARKS))
        )
    if "first_edition" in variant:
        return bool(marks & set(FIRST_EDITION_MARKS)) and not (
            marks & (set(REVERSE_MARKS) | set(OTHER_PRINT_MARKS))
        )
    if variant in ("normal", "holofoil", "unlimited"):
        return not marks
    return False


def page_verdict(marks: set[str], variant: str) -> str | None:
    """What a page's heading says about a card's printing, in one word.

    `names_variant` is the printing this card is; `other_printing` is a printing it is not;
    `no_printing` is a page that names none while the card is one of several printings.
    None means the rule has no opinion about this variant, so no verdict is invented.
    """
    variant = (variant or "").lower()
    if not (
        variant in ("normal", "holofoil", "unlimited")
        or "reverse" in variant
        or "first_edition" in variant
    ):
        return None
    if fits_printing(marks, variant):
        return "names_variant"
    if marks:
        return "other_printing"
    return "no_printing"


def normalised_set_name(text: str) -> str:
    """A set name as comparable words: case, accents, punctuation and joining words do not count.

    `HeartGold SoulSilver` and `HeartGold & SoulSilver` are the same set, and so are
    `Team Magma vs Team Aqua` and `Team Magma & Team Aqua`; `Base Set 2` is not `Base Set`,
    so after this folding the remaining words are compared exactly.
    """
    text = unicodedata.normalize("NFKD", str(text or ""))
    text = "".join(ch for ch in text if not unicodedata.combining(ch)).lower()
    text = text.replace("&", " and ")
    words = [word for word in re.split(r"[^a-z0-9]+", text) if word]
    return " ".join(
        word for word in words if word not in ("and", "vs", "the", "pokemon")
    )


# Words that make a name another printing of the same set, not the set itself:
# `Chinese Base Set` carries the name of `Base Set`, and it is not `Base Set`.
OTHER_PRINTING_WORDS = {
    "japanese",
    "chinese",
    "korean",
    "german",
    "french",
    "italian",
    "spanish",
    "portuguese",
    "dutch",
    "russian",
    "english",
    "thai",
    "indonesian",
    "1st",
    "first",
    "edition",
    "shadowless",
    "unlimited",
    "reprint",
}


def compact_set_name(text: str) -> str:
    """A set name as one run of letters and digits, so the gaps between words do not count.

    Our `FireRed & LeafGreen` is PriceCharting's `Fire Red & Leaf Green`: the same words
    written with different spaces. Folding the words into one string compares the letters
    and the digits, and leaves `Base Set` apart from `Base Set 2`.
    """
    return "".join(normalised_set_name(text).split())


def set_names_match(page_name: str, our_name: str) -> bool:
    """Does this page's set name name our set?

    Compared as folded words, so case, accents, spacing and `&`/`vs` do not matter. Our
    catalogue shortens a few names, so a name that ends with our whole name is our set too
    (`Scarlet & Violet 151` for our `151`); a language or an edition in the name makes it
    another printing instead.
    """
    page_words = normalised_set_name(page_name).split()
    ours = compact_set_name(our_name)
    if not page_words or not ours:
        return False
    page = "".join(page_words)
    if page == ours:
        return True
    if len(page) <= len(ours) or not page.endswith(ours):
        return False
    return not any(word in OTHER_PRINTING_WORDS for word in page_words)


def catalogue_set_names(conn: sqlite3.Connection) -> set[str]:
    """Every set name we hold, folded to the one key `_check` compares a heading with."""
    return {
        compact_set_name(row[0])
        for row in conn.execute("SELECT name FROM card_set")
        if row[0]
    }


def candidates(
    html: str,
    card: dict[str, Any],
    set_slug: str | None = None,
    *,
    strict_name: bool = True,
) -> list[str]:
    """The search results that could be this card: same number, and our set in the url.

    A search for `Lugia 149` finds two cards, one from Aquapolis and one from a 30th
    anniversary set. The set is what tells them apart. When our set is mapped to its
    PriceCharting set (`pricecharting_set`, migration 018) the path must be exactly that
    set, because word matching accepts `pokemon-base-set-2` and `pokemon-chinese-base-set`
    for `pokemon-base-set`. An unmapped set keeps the word rule; anything else is not this
    card.

    `strict_name=False` is for a set page's own card listing, where the path is already
    known to be our set: PriceCharting drops the qualifier from a card slug
    (`claydol-8` for `Team Magma's Claydol`), so the fetched page's heading is what checks
    the name there.
    """
    number = str(card["local_id"]).strip().lower()
    forms = number_forms(number)
    set_words = _words(str(card.get("set_name") or ""))
    name_words = _words(str(card["name"]))
    found: list[str] = []
    seen: set[str] = set()
    # A search page writes absolute links and a set page's listing writes them from the
    # root, and both write `&` in a set slug as `&amp;`, so the link is decoded and made
    # absolute before its path is compared.
    for href in re.findall(
        r'href="((?:https?://www\.pricecharting\.com)?/game/[^"]+)"', html
    ):
        url = htmllib.unescape(href).split("?")[0]
        if url.startswith("/"):
            url = BASE_URL + url
        path = url.lower()
        if not any(re.search(rf"-{re.escape(form)}$", path) for form in forms):
            continue
        if strict_name and name_words and not all(word in path for word in name_words):
            continue
        if set_slug:
            if f"/game/{set_slug.lower()}/" not in path:
                continue
        elif set_words and not all(word in path for word in set_words):
            continue
        # The same product is often linked more than once on a results page, sometimes
        # with a tracking query. Counting it twice turns one page into a false ambiguity,
        # so a page is kept once, by its path, and fetched without the query.
        if path in seen:
            continue
        seen.add(path)
        found.append(url)
    return found


def fetch_page(
    card: dict[str, Any],
    *,
    session: requests.Session | None = None,
    timeout: int = 40,
    set_slug: str | None = None,
    catalogue: set[str] | None = None,
) -> PagePick:
    """The card's PriceCharting page. Refuses a page for another card or printing.

    `set_slug` is the PriceCharting set this card's set was mapped to. With it, only pages
    under that set are candidates, so a card cannot be quoted from a set of the same name
    and number. `catalogue` is every set name we hold (`catalogue_set_names`): a set with
    no mapping row keeps the word rule, so the fetched page's heading is checked against
    it instead.
    """
    client = session or requests.Session()
    client.headers.setdefault("User-Agent", USER_AGENT)
    client.headers.setdefault("Accept-Language", "en-US,en;q=0.9")
    response = None
    for attempt in range(1, 4):
        try:
            response = client.get(search_url(card), timeout=timeout)
        except requests.RequestException as exc:
            if attempt == 3:
                raise NoPage(
                    f"could not reach PriceCharting: {exc}", kind="unreachable"
                ) from exc
            time.sleep(5 * attempt)
            continue
        # A long backfill will meet the rate limit; wait it out rather than lose the card.
        if response.status_code in (429, 500, 502, 503, 504) and attempt < 3:
            # Counted, so a pass can say how hard the site throttled it instead of only
            # being slow: a 429 means the pause is too short, not that the page is bad.
            HTTP_BACKOFFS[response.status_code] = (
                HTTP_BACKOFFS.get(response.status_code, 0) + 1
            )
            time.sleep(20 * attempt)
            continue
        break
    if response is None or response.status_code >= 400:
        raise NoPage(
            f"PriceCharting answered {response.status_code if response else 'nothing'}",
            kind="http_error",
        )
    html = response.text
    if 'id="price_data"' in html:
        try:
            url, page_html = _check(
                card, html, response.url, set_slug=set_slug, catalogue=catalogue
            )
        except NoPage as exc:
            # The search opened a card page in another set. That page says nothing about
            # where this card lives, so it is not the end of the read: our set is mapped,
            # and the set's own page lists the card pages that are in it.
            if not set_slug or exc.kind != "another_card":
                raise
            try:
                console = client.get(
                    CONSOLE_URL.format(slug=set_slug), timeout=timeout
                )
            except requests.RequestException as failure:
                raise NoPage(
                    f"could not reach PriceCharting: {failure}", kind="unreachable"
                ) from failure
            html = console.text if console.status_code < 400 else ""
            listed_by_set = True
        else:
            return PagePick(url, page_html, "search")
    else:
        listed_by_set = False

    matches = candidates(html, card, set_slug, strict_name=not listed_by_set)
    # A search often finds the same card twice, once plain and once as a reverse holo or a
    # 1st edition. The variant says which printing our card is, so it decides between them
    # instead of both being refused. A variant the rule does not know gives no opinion.
    variant = str(card.get("variant") or "").lower()
    fitting = [
        match for match in matches if matches_variant(match, variant)
    ] if variant in PRINTING_VARIANTS else matches
    only_other_products = False
    if len(fitting) > 1:
        # Several pages carry the name, number and printing. The slug tells the card's own
        # page from a stamped, league, prize-pack or patterned copy of that card.
        chosen = pick_by_form(fitting, card)
        if chosen is not None:
            fitting = [chosen]
        else:
            forms = {slug: page_form(slug, card) for slug in fitting}
            allowed = FORM_PREFERENCE.get(variant, ())
            if all(form is None for form in forms.values()):
                only_other_products = True
            elif allowed and not any(form in allowed for form in forms.values()):
                # Every page is a printing this card is not: a holo page for a normal card.
                seen_forms = sorted({form for form in forms.values() if form})
                printing = variant.replace("_", " ")
                raise NoPage(
                    f"PriceCharting's pages for {card['name']} {card['local_id']}"
                    f" ({', '.join(slug.rsplit('/', 1)[-1] for slug in fitting)}) are"
                    f" {', '.join(seen_forms)} pages, not the {printing} printing this card is",
                    kind="another_card",
                    candidates=[slug.rsplit("/", 1)[-1] for slug in fitting],
                )

    if len(fitting) == 1:
        url = fitting[0]
        try:
            page = client.get(url, timeout=timeout)
        except requests.RequestException as exc:
            raise NoPage(
                f"could not reach PriceCharting: {exc}", kind="unreachable"
            ) from exc
        if page.status_code < 400 and 'id="price_data"' in page.text:
            # When the variant chose among printings, the page must show that printing:
            # a page name can promise one thing and the page be another, and a wrong
            # printing's values must never be attached to this card.
            if variant in PRINTING_VARIANTS and len(matches) > 1:
                if not fits_printing(page_printing(page.text), variant):
                    raise NoPage(
                        f"PriceCharting's page {page.url.rsplit('/', 1)[-1]!r} is titled"
                        f" {_heading(page.text)!r}, which does not name the"
                        f" {variant.replace('_', ' ')} printing this card is",
                        kind="another_card",
                        candidates=[page.url.rsplit("/", 1)[-1]],
                    )
                picked = _check(
                    card, page.text, page.url, set_slug=set_slug, catalogue=catalogue
                )
                return PagePick(picked[0], picked[1], "printing")
            picked = _check(
                card, page.text, page.url, set_slug=set_slug, catalogue=catalogue
            )
            return PagePick(picked[0], picked[1], "search")
        # One page matched and it carries no price table, so the count is not the reason:
        # saying "lists 1 cards" would blame an ambiguity that does not exist.
        raise NoPage(
            f"PriceCharting's page for {card['name']} {card['local_id']}"
            f" ({url.rsplit('/', 1)[-1]}) has no price table"
        )
    if matches:
        names = list(
            dict.fromkeys(match.rsplit("/", 1)[-1] for match in (fitting or matches))
        )
        printing = variant.replace("_", " ")
        if not fitting:
            raise NoPage(
                f"PriceCharting's only page{'s' if len(matches) > 1 else ''} for "
                f"{card['name']} {card['local_id']} ({', '.join(names)}) "
                f"{'are other printings' if len(matches) > 1 else 'is another printing'},"
                f" not the {printing} printing this card is",
                kind="another_card",
                candidates=names,
            )
        if only_other_products:
            # Every page for this number names another product: a stamp, a league promo,
            # a prize pack, a cosmos holo or a pattern copy. None is the card itself.
            raise NoPage(
                f"PriceCharting lists only other products under {card['name']}"
                f" {card['local_id']} ({', '.join(names)}); none is the card itself",
                kind="ambiguous",
                candidates=names,
            )
        # More than one page carries the printing our card is — PriceCharting lists the
        # same page under more than one set path — so the printing alone cannot choose.
        raise NoPage(
            f"PriceCharting lists {len(matches)} cards for {card['name']} {card['local_id']}"
            f" ({', '.join(names)}), and {len(fitting)} of them are the {printing} printing",
            kind="ambiguous",
            candidates=names,
        )
    raise NoPage(
        f"PriceCharting has no page for {card['name']} {card['local_id']}", kind="no_page"
    )


def fetch_page_url(
    url: str, *, session: requests.Session | None = None, timeout: int = 40
) -> str:
    """Read one stored page URL again, without searching and without choosing anything.

    This is how a quote read before the pick was recorded is checked: the URL is the one
    the row already names, so nothing new is picked, and only the page's heading is used.
    """
    client = session or requests.Session()
    client.headers.setdefault("User-Agent", USER_AGENT)
    client.headers.setdefault("Accept-Language", "en-US,en;q=0.9")
    response = None
    for attempt in range(1, 4):
        try:
            response = client.get(url, timeout=timeout)
        except requests.RequestException as exc:
            if attempt == 3:
                raise NoPage(
                    f"could not reach PriceCharting: {exc}", kind="unreachable"
                ) from exc
            time.sleep(5 * attempt)
            continue
        if response.status_code in (429, 500, 502, 503, 504) and attempt < 3:
            time.sleep(20 * attempt)
            continue
        break
    if response is None or response.status_code >= 400:
        raise NoPage(
            f"PriceCharting answered {response.status_code if response else 'nothing'}"
            f" for the stored page {url.rsplit('/', 1)[-1]}",
            kind="http_error",
        )
    if not _heading(response.text):
        raise NoPage(
            f"the stored page {url.rsplit('/', 1)[-1]} has no heading to read",
            kind="no_page",
        )
    return response.text


PAGE_CHECK_UPDATE = """
UPDATE graded_quote
   SET page_check = ?, page_names = ?, page_checked_at = ?
 WHERE card_key = ? AND source_url = ? AND picked_by IS NULL
"""


def store_page_check(
    conn: sqlite3.Connection,
    card_key: str,
    url: str,
    *,
    verdict: str,
    marks: set[str],
    checked_on: str | None = None,
    dry_run: bool = False,
) -> int:
    """Store what one stored page's heading said, on rows whose pick was not recorded.

    `picked_by IS NULL` is in the statement on purpose: a row whose pick is already known
    keeps it, and this read-back never writes a pick of its own.
    """
    if verdict not in ("names_variant", "other_printing", "no_printing"):
        raise ValueError(f"{verdict!r} is not a page check verdict")
    if dry_run:
        return conn.execute(
            """SELECT COUNT(*) FROM graded_quote
                WHERE card_key = ? AND source_url = ? AND picked_by IS NULL""",
            (card_key, url),
        ).fetchone()[0]
    changed = conn.execute(
        PAGE_CHECK_UPDATE,
        (
            verdict,
            ", ".join(sorted(marks)) or None,
            checked_on or date.today().isoformat(),
            card_key,
            url,
        ),
    ).rowcount
    conn.commit()
    return changed


def to_quotes(
    card: dict[str, Any],
    html: str,
    url: str,
    *,
    observed_on: str | None = None,
    picked_by: str = "search",
) -> list[dict[str, Any]]:
    """The grade values on one page, as rows for `graded_quote`.

    `picked_by` travels with every row, so the card page can say when the page behind a
    guide value was chosen by printing rather than found by the search alone.
    """
    observed_on = observed_on or date.today().isoformat()
    quotes: list[dict[str, Any]] = []
    for label, value in parse_values(html):
        mapped = grade_for(label)
        if mapped is None:
            continue
        company, grade, display = mapped
        quotes.append(
            {
                "quote_key": f"{SOURCE_ID}:{card['card_key']}:{company}:{grade:g}",
                "card_key": card["card_key"],
                "grading_company": company,
                "grade": grade,
                "label": display,
                "value": round(value, 2),
                "currency": "USD",
                "observed_on": observed_on,
                "source_url": url,
                "picked_by": picked_by,
            }
        )
    return quotes


def store(
    conn: sqlite3.Connection, quotes: list[dict[str, Any]], *, dry_run: bool = False
) -> dict[str, int]:
    """Write the quotes, replacing an older read of the same grade."""
    now = db.utcnow()
    written = 0
    for quote in quotes:
        if dry_run:
            written += 1
            continue
        conn.execute(
            INSERT,
            (
                quote["quote_key"],
                quote["card_key"],
                SOURCE_ID,
                quote["grading_company"],
                quote["grade"],
                quote["label"],
                quote["value"],
                quote["currency"],
                quote["observed_on"],
                quote["source_url"],
                quote.get("picked_by"),
                now,
            ),
        )
        written += 1
    if not dry_run:
        conn.commit()
    return {"written": written}


# A refusal is a fact about the card, not a line for a log: it is stored so the card page
# can say why no guide value is shown. One row per card and source, replaced by the next
# refusal and deleted by a read that succeeds.
REFUSAL_INSERT = """
INSERT OR REPLACE INTO graded_quote_refusal
  (card_key, source_id, reason_kind, detail, candidates, search_url, attempted_on, read_at)
VALUES (?,?,?,?,?,?,?,?)
"""

# A refusal and a guide value are two answers to the same question, and the page cannot say
# both. The values came from a page that this read did not accept, so the refusal takes them
# with it: a number the card's own reason denies is not kept beside that reason.
DELETE_QUOTES = "DELETE FROM graded_quote WHERE card_key = ? AND source_id = ?"


def store_refusal(
    conn: sqlite3.Connection,
    card: dict[str, Any],
    *,
    kind: str,
    detail: str,
    candidates: list[str] | None = None,
    attempted_on: str | None = None,
) -> dict[str, Any]:
    """Store why this card has no guide value, replacing an older reason and any values.

    `kind` is required and must be one the table accepts: a refusal with no kind is a
    refusal the page cannot group, so it is an error here rather than a default.

    The card's stored values are deleted in the same write. A page read again and found to
    belong to another printing leaves no numbers behind, so the data never holds both a
    refusal and the values that refusal denies.
    """
    if kind not in NoPage.KINDS:
        raise ValueError(f"{kind!r} is not a refusal kind: {', '.join(NoPage.KINDS)}")
    row = {
        "card_key": card["card_key"],
        "source_id": SOURCE_ID,
        "reason_kind": kind,
        "detail": " ".join(detail.split()),
        "candidates": ", ".join(candidates) if candidates else None,
        "search_url": search_url(card),
        "attempted_on": attempted_on or date.today().isoformat(),
        "read_at": db.utcnow(),
    }
    conn.execute(DELETE_QUOTES, (row["card_key"], SOURCE_ID))
    conn.execute(
        REFUSAL_INSERT,
        (
            row["card_key"],
            row["source_id"],
            row["reason_kind"],
            row["detail"],
            row["candidates"],
            row["search_url"],
            row["attempted_on"],
            row["read_at"],
        ),
    )
    conn.commit()
    return row


def record_refusal(
    conn: sqlite3.Connection, card: dict[str, Any], refusal: NoPage, *,
    attempted_on: str | None = None,
) -> dict[str, Any]:
    """Store a refusal with the kind and pages it was raised with, never a re-read of it."""
    return store_refusal(
        conn,
        card,
        kind=refusal.kind,
        detail=str(refusal),
        candidates=refusal.candidates,
        attempted_on=attempted_on,
    )


def clear_refusal(conn: sqlite3.Connection, card_key: str) -> None:
    """Forget the reason: a later read found the card, so there is nothing to explain."""
    conn.execute(
        "DELETE FROM graded_quote_refusal WHERE card_key = ? AND source_id = ?",
        (card_key, SOURCE_ID),
    )
    conn.commit()


def pause_between_requests() -> None:
    cfg = config.sources().get(SOURCE_ID)
    time.sleep(cfg.min_interval_seconds if cfg else 1.5)
