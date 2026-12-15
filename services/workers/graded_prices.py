"""Fetch graded sold prices from eBay, through CompsAPI's card layer.

The site should not need the user to type in what a PSA 10 sells for. eBay is where those
sales are published, and its own sold-search API is closed to new applicants, so this
reads the same sales through CompsAPI: one GET per card returns recent sold listings, and
each row names the grader and the grade the listing claimed.

What this module will and will not do:

* It stores a row only when the listing says it is graded, names a grader we know, gives a
  grade that parses, carries a price in USD, and carries a card number that matches the
  card asked about. A row without a card number is skipped: a sale we cannot tie to this
  card is not this card's price.
* It never invents a sale, never averages across graders, and never converts a currency.
* It refuses to run without a key. The key is the user's own CompsAPI key in
  `COMPSAPI_KEY`; the free plan is 100 requests a month, so a run is budgeted by request
  count, not by card count.

The rows land in `graded_sale` with `source_id='compsapi'`, beside anything imported from
a file, so the ladder and the card page read one table.
"""

from __future__ import annotations

import re
import sqlite3
import time
from datetime import date
from typing import Any

import requests

from packages.common import config, db
from services.workers import card_pop, graded

SOURCE_ID = "compsapi"
BASE_URL = "https://api.compsapi.com/v1"
USER_AGENT = "CardSignalAI/0.1 (local research tool; contact: local user)"
DEFAULT_DAYS = 90
PAGE_SIZE = 200

INSERT = """
INSERT OR IGNORE INTO graded_sale
  (sale_id, dedupe_key, card_key, source_id, grading_company, grade, sold_on,
   price, shipping, currency, cert_number, title, url, import_batch, imported_at)
VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
"""


class MissingCredential(RuntimeError):
    """No CompsAPI key is configured, so nothing can be fetched."""


class ApiError(RuntimeError):
    """CompsAPI answered with an error, or could not be reached."""


def api_key() -> str:
    """The CompsAPI key, from COMPSAPI_KEY or data/compsapi.key (one reader for both
    workers). No key means no request, never an empty one."""
    try:
        return card_pop.api_key()
    except card_pop.MissingCredential as exc:
        raise MissingCredential(str(exc)) from exc


def normalise_number(value: Any) -> str:
    """`199/165`, `199` and `0199` are the same card number."""
    text = str(value or "").strip().lower().replace(" ", "")
    text = text.split("/")[0]
    return text.lstrip("0") or text


def query_for(card: dict[str, Any]) -> str:
    """The eBay search that should find this card's slabs, and nothing else.

    Name plus collector number, with the set's printed total when we hold it: "Charizard
    ex 199/165" finds the card, where "Charizard ex" finds a hundred listings.
    """
    parts = [str(card["name"]).strip()]
    number = str(card["local_id"]).strip()
    total = card.get("printed_total")
    parts.append(f"{number}/{total}" if total else number)
    return " ".join(parts)[:300]


def fetch(
    query: str,
    *,
    key: str | None = None,
    days: int = DEFAULT_DAYS,
    size: int = PAGE_SIZE,
    session: requests.Session | None = None,
    timeout: int = 30,
) -> dict[str, Any]:
    """One page of sold listings for `query`, graded only, junk excluded."""
    key = key or api_key()
    params = {
        "q": query,
        "graded": "true",
        "lang": "en",
        "exclude": "junk",
        "days": max(1, min(int(days), 1095)),
        "size": max(10, min(int(size), 240)),
    }
    client = session or requests.Session()
    try:
        response = client.get(
            f"{BASE_URL}/sold",
            params=params,
            headers={"X-API-Key": key, "User-Agent": USER_AGENT, "Accept": "application/json"},
            timeout=timeout,
        )
    except requests.RequestException as exc:
        raise ApiError(f"could not reach CompsAPI: {exc}") from exc
    if response.status_code == 401:
        raise ApiError("CompsAPI rejected the key (401); check COMPSAPI_KEY")
    if response.status_code == 429:
        raise ApiError("CompsAPI quota or rate limit reached (429); try again later")
    if response.status_code >= 400:
        raise ApiError(f"CompsAPI answered {response.status_code}: {response.text[:200]}")
    return response.json()


YEAR = re.compile(r"\b(19|20)\d{2}\b")


def _why_not(card: dict[str, Any], parsed: dict[str, Any], title: Any) -> str | None:
    """Why a listing that names this card's number is not this card, or None.

    A number is not an identity. A 2026 reprint can carry the same name and `4/102` as
    the 1999 card; a 1st edition shares its number with the unlimited printing; a
    Shadowless copy shares its number with the standard Base Set card. Each is a
    different card with a different price. So the fields CompsAPI gives us are checked
    against the card, and the title when a field is absent. Anything that disagrees is
    dropped, and the drop is named in `skipped`.
    """
    variant = str(card.get("variant") or "")
    is_first = variant.startswith("first_edition")
    first = parsed.get("first_edition")
    text = str(title or "").lower()
    if first is True and not is_first:
        return "listing is a 1st edition, this card is not"
    if first is False and is_first:
        return "listing is not a 1st edition, this card is"
    if first is None and not is_first and (
        "1st edition" in text or "1st ed." in text or "first edition" in text
    ):
        return "listing is a 1st edition, this card is not"
    lang = str(card.get("lang") or "").lower()
    seen_lang = str(parsed.get("language") or "").lower()
    if lang and seen_lang and seen_lang != lang:
        return f"listing is in {seen_lang}, this card is in {lang}"
    set_year = card.get("release_year")
    if set_year:
        year = parsed.get("year")
        if year not in (None, ""):
            if str(year) != str(set_year):
                return f"listing names {year}, this set is from {set_year}"
        else:
            for match in YEAR.finditer(text):
                if match.group(0) != str(set_year):
                    return f"listing names {match.group(0)}, this set is from {set_year}"
    if "shadowless" in text and "shadowless" not in variant.lower():
        return "listing says shadowless, this card is not shadowless"
    # An anniversary reprint can repeat the old set name, number and art (the 30th
    # Anniversary Classic Collection reprints Base Set Charizard as #4/102).
    set_name = str(card.get("set_name") or "").lower()
    if "anniversary" in text and "anniversary" not in set_name and "anniversary" not in variant.lower():
        return "listing is an anniversary reprint, this set is not"
    return None


def to_sales(
    card: dict[str, Any], payload: dict[str, Any]
) -> tuple[list[dict[str, Any]], list[str]]:
    """The rows of one answer that can be stored, and a reason for each one dropped."""
    wanted = normalise_number(card["local_id"])
    sales: list[dict[str, Any]] = []
    skipped: list[str] = []

    for item in payload.get("items") or []:
        parsed = item.get("card") or {}
        if not parsed.get("graded"):
            skipped.append("not a graded listing")
            continue
        try:
            grader = graded.parse_grader(str(parsed.get("grader") or ""))
            grade = graded.parse_grade(str(parsed.get("grade") or ""))
        except graded.Refusal as exc:
            skipped.append(str(exc))
            continue
        number = parsed.get("card_number")
        if not number:
            skipped.append("listing names no card number")
            continue
        if normalise_number(number) != wanted:
            skipped.append(f"card number {number!r} is not {card['local_id']!r}")
            continue
        why = _why_not(card, parsed, item.get("title"))
        if why:
            skipped.append(why)
            continue
        currency = str(item.get("currency") or "USD").upper()
        if currency != "USD":
            skipped.append(f"price is in {currency}")
            continue
        try:
            price = float(item.get("price"))
        except (TypeError, ValueError):
            skipped.append("no price on the sale")
            continue
        if price <= 0:
            skipped.append("price is not positive")
            continue
        sold_at = str(item.get("last_sold") or "")[:10]
        if len(sold_at) != 10:
            skipped.append("no sold date on the sale")
            continue
        item_id = str(item.get("item_id") or "").strip()
        if not item_id:
            skipped.append("no item id on the sale")
            continue
        sales.append(
            {
                "sale_id": f"{SOURCE_ID}:{item_id}",
                "card_key": card["card_key"],
                "grading_company": grader,
                "grade": grade,
                "sold_on": sold_at,
                "price": round(price, 2),
                "currency": currency,
                "title": item.get("title"),
                "url": item.get("url"),
            }
        )
    return sales, skipped


def store(
    conn: sqlite3.Connection,
    sales: list[dict[str, Any]],
    *,
    batch: str | None = None,
    dry_run: bool = False,
) -> dict[str, int]:
    """Write the sales that are not already held; the table itself refuses duplicates."""
    now = db.utcnow()
    stamp = batch or f"{SOURCE_ID}-{date.today().isoformat()}"
    stored = duplicates = 0
    for sale in sales:
        dedupe = graded.dedupe_key(
            source_id=SOURCE_ID,
            card_key=sale["card_key"],
            grader=sale["grading_company"],
            grade=sale["grade"],
            sold_on=sale["sold_on"],
            price=sale["price"],
        )
        if dry_run:
            exists = conn.execute(
                "SELECT 1 FROM graded_sale WHERE sale_id = ? OR dedupe_key = ?",
                (sale["sale_id"], dedupe),
            ).fetchone()
            if exists:
                duplicates += 1
            else:
                stored += 1
            continue
        cursor = conn.execute(
            INSERT,
            (
                sale["sale_id"],
                dedupe,
                sale["card_key"],
                SOURCE_ID,
                sale["grading_company"],
                sale["grade"],
                sale["sold_on"],
                sale["price"],
                None,
                sale["currency"],
                None,
                sale.get("title"),
                sale.get("url"),
                stamp,
                now,
            ),
        )
        if cursor.rowcount:
            stored += 1
        else:
            duplicates += 1
    if not dry_run:
        conn.commit()
    return {"stored": stored, "duplicates": duplicates}


def usage(key: str | None = None, *, session: requests.Session | None = None) -> dict[str, Any]:
    """What the key has left this month. Free to call, so a run can check before it spends."""
    key = key or api_key()
    client = session or requests.Session()
    response = client.get(
        f"{BASE_URL}/usage",
        headers={"X-API-Key": key, "User-Agent": USER_AGENT, "Accept": "application/json"},
        timeout=30,
    )
    if response.status_code >= 400:
        raise ApiError(f"CompsAPI answered {response.status_code}: {response.text[:200]}")
    return response.json()


def pause_between_requests() -> None:
    """The free plan allows 10 requests a minute; a run waits between calls."""
    cfg = config.sources().get(SOURCE_ID)
    interval = cfg.min_interval_seconds if cfg else 6.0
    time.sleep(interval)
