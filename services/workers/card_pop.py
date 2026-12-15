"""One card's PSA population, through CompsAPI.

The set rate is an average over every card in a set; a card's own rate is the share of
that card's graded copies that came back a 10, which is the number the grade decision
needs. PSA publishes it per card, and CompsAPI serves it with a free key:

    GET https://api.compsapi.com/v1/population?q=<set> <name> <number>

The answer names the card it matched (`resolved_from.card`), so a lookup is accepted only
when that card's number and name are this card's. PSA files some vintage cards without a
collector number (Base Set Charizard is "Foil", number 000, under "Pokemon Base Set
Pack"), and several varieties fit one card, so an automatic match would be a guess. The
owner picks the spec instead — on the card page or with `scripts/pick_card_spec.py` — and
a chosen spec is read by id with no match to make.

The free plan is 100 requests a month, so one card is one request and the caller decides
which cards to spend them on.
"""

from __future__ import annotations

import re
import sqlite3
from pathlib import Path
from typing import Any

import requests

from packages.common import config, db

SOURCE_ID = "compsapi"
BASE_URL = "https://api.compsapi.com/v1"
USER_AGENT = "CardSignalAI/0.1 (local research tool; contact: local user)"

# A key kept in this file is read when COMPSAPI_KEY is not set, so one command works
# without an export. It is the owner's own key, on their own machine, and it is never
# written into a source file or a commit.
KEY_FILE = config.DATA_DIR / "compsapi.key"

STORE_POP = """
INSERT INTO card_pop (card_key, spec_id, ten_count, graded_total, rate, source, source_url,
                      matched_name, matched_number, read_on, fetched_at, spec_source)
VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
ON CONFLICT(card_key) DO UPDATE SET
    spec_id = excluded.spec_id, ten_count = excluded.ten_count,
    graded_total = excluded.graded_total, rate = excluded.rate,
    source = excluded.source, source_url = excluded.source_url,
    matched_name = excluded.matched_name, matched_number = excluded.matched_number,
    read_on = excluded.read_on, fetched_at = excluded.fetched_at,
    spec_source = excluded.spec_source
"""

STORE_SPEC = """
INSERT INTO card_spec (card_key, spec_id, label, chosen_at)
VALUES (?, ?, ?, ?)
ON CONFLICT(card_key) DO UPDATE SET
    spec_id = excluded.spec_id, label = excluded.label, chosen_at = excluded.chosen_at
"""


class MissingCredential(RuntimeError):
    """No CompsAPI key is configured, so no population can be read."""


class ApiError(RuntimeError):
    """CompsAPI answered with an error, or could not be reached."""


class Refusal(RuntimeError):
    """The answer was not this card's population, and says why."""


def api_key() -> str:
    cfg = config.sources().get(SOURCE_ID)
    key = cfg.credential() if cfg else None
    if not key and KEY_FILE.exists():
        key = KEY_FILE.read_text(encoding="utf-8").strip() or None
    if not key:
        raise MissingCredential(
            "COMPSAPI_KEY is not set. Create a free key at https://app.compsapi.com/ "
            f"and put it in the environment, or write it to {KEY_FILE}."
        )
    return key


def normalise_number(value: Any) -> str:
    """`238/191`, `238` and `0238` are the same card number."""
    text = str(value or "").strip().lower().replace(" ", "")
    text = text.split("/")[0]
    return text.lstrip("0") or text


def normalise_name(value: Any) -> str:
    """`Pikachu ex`, `Pikachu EX` and `Pikachu-ex` are the same name."""
    return re.sub(r"[^a-z0-9]", "", str(value or "").lower())


def query_for(card: dict[str, Any]) -> str:
    """The keyword that should find this card and no other.

    Set name, card name and collector number: "Surging Sparks Pikachu ex 238" resolves to
    one card, where "Pikachu ex" resolves to the closest one PSA has.
    """
    parts = [
        str(card.get("set_name") or card.get("set_id") or "").strip(),
        str(card.get("name") or "").strip(),
        str(card.get("local_id") or "").strip(),
    ]
    return " ".join(part for part in parts if part)[:300]


def label_for(candidate: dict[str, Any]) -> str:
    """What the picker shows for one candidate: subject, variety, set, year."""
    parts = [
        str(candidate.get("subject") or "").strip(),
        str(candidate.get("variety") or "").strip(),
        str(candidate.get("set") or "").strip(),
        str(candidate.get("year") or "").strip(),
    ]
    return " · ".join(part for part in parts if part)


def in_set(candidate: dict[str, Any], card: dict[str, Any]) -> bool:
    """Whether PSA's set name contains this card's set name.

    The keyword search is loose: "Base Set Charizard" also returns Charizards from
    Chinese and Indonesian sets. A candidate whose set does not name this card's set is
    not a candidate for this card, so it is listed apart rather than mixed in.
    """
    wanted = normalise_name(card.get("set_name") or card.get("set_id"))
    got = normalise_name(candidate.get("set"))
    return bool(wanted) and wanted in got


def _get(
    params: dict[str, Any],
    *,
    path: str = "population",
    key: str | None = None,
    session: requests.Session | None = None,
    timeout: int = 30,
) -> dict[str, Any]:
    key = key or api_key()
    client = session or requests.Session()
    try:
        response = client.get(
            f"{BASE_URL}/{path}",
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


def fetch(
    query: str,
    *,
    key: str | None = None,
    session: requests.Session | None = None,
    timeout: int = 30,
) -> dict[str, Any]:
    """PSA's population report for the card the keyword resolves to."""
    return _get({"q": query}, key=key, session=session, timeout=timeout)


def fetch_spec(
    spec_id: str,
    *,
    key: str | None = None,
    session: requests.Session | None = None,
    timeout: int = 30,
) -> dict[str, Any]:
    """PSA's population report for one spec id, with no search and no match to make."""
    return _get({"spec": str(spec_id)}, key=key, session=session, timeout=timeout)


def lookup(
    query: str,
    *,
    limit: int = 25,
    key: str | None = None,
    session: requests.Session | None = None,
    timeout: int = 30,
) -> list[dict[str, Any]]:
    """The cards PSA has that a keyword could mean, best match first."""
    payload = _get(
        {"q": query, "limit": max(1, min(int(limit), 25))},
        path="lookup",
        key=key,
        session=session,
        timeout=timeout,
    )
    return list(payload.get("results") or [])


def candidates(
    card: dict[str, Any],
    *,
    key: str | None = None,
    session: requests.Session | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """The spec candidates for a card: those from its set, and the rest."""
    found = lookup(query_for(card), limit=25, key=key, session=session)
    here = [item for item in found if in_set(item, card)]
    elsewhere = [item for item in found if not in_set(item, card)]
    return here, elsewhere


def _counts(payload: dict[str, Any], *, what: str = "card") -> tuple[int, int]:
    """`(ten_count, graded_total)` from a report, or a refusal that names the gap."""
    ten = (payload.get("grades") or {}).get("10") or {}
    try:
        ten_count = int(ten.get("graded") if ten.get("graded") is not None else ten.get("total"))
    except (TypeError, ValueError):
        raise Refusal("the report has no count for grade 10") from None
    try:
        graded_total = int(payload.get("total_graded"))
    except (TypeError, ValueError):
        raise Refusal("the report has no total graded count") from None
    if graded_total <= 0:
        raise Refusal(f"PSA has graded no copy of this {what}, so there is no rate")
    if ten_count < 0 or ten_count > graded_total:
        raise Refusal(f"the counts do not fit: {ten_count} tens of {graded_total} graded")
    return ten_count, graded_total


def to_population(card: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
    """The stored row for one card, or a refusal naming what the source matched.

    The rate is the count of 10s over the total graded, computed from the counts rather
    than taken from `gem_rate`, so the number and the counts beside it always agree.
    """
    matched = ((payload.get("resolved_from") or {}).get("card")) or {}
    if not matched:
        raise Refusal("CompsAPI did not say which card it matched, so the rate cannot be trusted")

    wanted_number = normalise_number(card.get("local_id"))
    got_number = normalise_number(matched.get("number"))
    if wanted_number and got_number and wanted_number != got_number:
        hint = ""
        if got_number == "000":
            # PSA files some vintage cards as the pack's foil, with no collector number.
            hint = " (PSA lists this card without a collector number, so the number cannot confirm the match)"
        raise Refusal(
            f"CompsAPI matched card number {matched.get('number')!r}, not {card.get('local_id')!r}{hint}"
        )
    wanted_name = normalise_name(card.get("name"))
    got_name = normalise_name(matched.get("subject"))
    if wanted_name and got_name and wanted_name != got_name:
        raise Refusal(
            f"CompsAPI matched {matched.get('subject')!r}, not {card.get('name')!r}"
        )

    ten_count, graded_total = _counts(payload)
    return {
        "card_key": card["card_key"],
        "spec_id": str(payload.get("spec_id") or "") or None,
        "ten_count": ten_count,
        "graded_total": graded_total,
        "rate": round(ten_count / graded_total, 6),
        "source": "CompsAPI (PSA population)",
        "source_url": payload.get("psa_spec_url") or None,
        "matched_name": matched.get("subject"),
        "matched_number": matched.get("number"),
        "spec_source": "lookup",
    }


def from_spec(card: dict[str, Any], payload: dict[str, Any], label: str | None = None) -> dict[str, Any]:
    """The stored row for a spec the owner chose.

    There is no match to check here: the owner named the spec, so the answer is that
    spec's report. The label they picked is kept beside the counts, so the row can be read
    back as "Foil · 1st Edition-Charizard · Pokemon Base Set Pack" rather than a number.
    """
    ten_count, graded_total = _counts(payload, what="spec")
    return {
        "card_key": card["card_key"],
        "spec_id": str(payload.get("spec_id") or "") or None,
        "ten_count": ten_count,
        "graded_total": graded_total,
        "rate": round(ten_count / graded_total, 6),
        "source": "CompsAPI (PSA population, spec chosen by you)",
        "source_url": payload.get("psa_spec_url") or None,
        "matched_name": label,
        "matched_number": None,
        "spec_source": "user",
    }


def store_population(conn: sqlite3.Connection, row: dict[str, Any], read_on: str) -> None:
    conn.execute(
        STORE_POP,
        (
            row["card_key"], row["spec_id"], row["ten_count"], row["graded_total"],
            row["rate"], row["source"], row["source_url"], row["matched_name"],
            row["matched_number"], read_on, db.utcnow(), row.get("spec_source"),
        ),
    )
    conn.commit()


def store_spec(conn: sqlite3.Connection, card_key: str, spec_id: str, label: str | None) -> None:
    conn.execute(STORE_SPEC, (card_key, str(spec_id), label, db.utcnow()))
    conn.commit()
