"""grading_postage: what a card costs to ship to a grader and back, and where that came from.

Roadmap item 4 follow-up. The fee pages publish the grading fee and nothing else, so the
first fee import recorded both postage legs as 0 and every ladder understated the cost.
Both companies do publish the return leg on a separate chart; neither publishes what you
pay to ship to them, because that is your own carrier and your own box.

So a postage row is one of two things, and it says which:

* `published` — a cell of a company's own chart: one shipping method, one range of item
  counts, one ceiling of declared value. `source_url` is required.
* `user` — a number the owner set, with no page behind it. `source_url` is NULL and
  `verified_at` is the day it was set, so the page can say "your number, set on X"
  instead of dressing it up as a company rate.

A published chart is a grid (items × declared value), so the ladder picks the cell a
one-card submission lands in: the smallest band whose declared-value ceiling still covers
the card. Nothing is interpolated, and a card above every band is a refusal, not a guess.

Planning rows add an automatic, clearly labelled estimate where a leg has no usable rate:
$9.50 to ship one card to the grader (USPS Ground Advantage / Priority Mail retail and
commercial range) and $24.99 back when the grader publishes no return band for that value.
Those rows have `source_kind='estimate'` and are never stored in `grading_postage`. A user
figure still beats them, and a published chart still beats them wherever a band covers
the declared value.
"""

from __future__ import annotations

import csv
import math
import sqlite3
from datetime import date, datetime
from pathlib import Path
from typing import Any

from services.workers.graded import GRADERS

COLUMNS = {
    "company": ("company", "grading_company", "grader"),
    "direction": ("direction", "leg", "bound"),
    "amount": ("amount", "price", "cost", "rate"),
    "min_cards": ("min_cards", "min_items", "from_cards"),
    "max_cards": ("max_cards", "max_items", "to_cards"),
    "max_insured_value": ("max_insured_value", "declared_value_cap", "max_value"),
    "method": ("method", "service", "carrier"),
    "effective_date": ("effective_date", "effective", "from"),
    "source_url": ("source_url", "url", "source"),
    "verified_at": ("verified_at", "checked_at", "checked"),
    "notes": ("notes", "note"),
}

INSERT = """
INSERT OR IGNORE INTO grading_postage
  (company, direction, currency, amount, min_cards, max_cards, max_insured_value, method,
   effective_date, source_kind, source_url, verified_at, notes)
VALUES (?,?,?,?,?,?,?,?,?,'published',?,?,?)
"""

USER_INSERT = """
INSERT OR IGNORE INTO grading_postage
  (company, direction, currency, amount, min_cards, max_cards, max_insured_value, method,
   effective_date, source_kind, source_url, verified_at, notes)
VALUES (?,?,'USD',?,1,NULL,NULL,?,?, 'user', NULL, ?, ?)
"""

DIRECTIONS = ("to_grader", "from_grader")

DEFAULT_OUTBOUND_POSTAGE = 9.50
DEFAULT_RETURN_POSTAGE = 24.99
DEFAULT_POSTAGE_CHECKED = "2026-12-17"
DEFAULT_OUTBOUND_SOURCE_URL = "https://www.usps.com/business/prices.htm"


class Refusal(Exception):
    """A postage row cannot be imported, and the message says why."""


def _field(row: dict[str, str], name: str) -> str:
    for column in COLUMNS[name]:
        value = row.get(column)
        if value is not None and str(value).strip():
            return str(value).strip()
    return ""


def _money(value: str, what: str) -> float:
    text = value.strip().replace("$", "").replace(",", "")
    try:
        amount = float(text)
    except ValueError:
        raise Refusal(f"{what} {value!r} is not a number") from None
    if not math.isfinite(amount):
        raise Refusal(f"{what} {value!r} is not a real amount")
    if amount < 0:
        raise Refusal(f"{what} {amount:g} is negative")
    return round(amount, 2)


def _int(value: str, what: str) -> int | None:
    if not value.strip():
        return None
    try:
        return int(float(value))
    except ValueError:
        raise Refusal(f"{what} {value!r} is not a whole number") from None


def _date(value: str, what: str) -> str:
    text = value.strip()[:10]
    for fmt in ("%Y-%m-%d", "%Y/%m/%d"):
        try:
            return datetime.strptime(text, fmt).date().isoformat()
        except ValueError:
            continue
    raise Refusal(f"{what} {value!r} is not YYYY-MM-DD")


def read_rows(path: Path) -> list[dict[str, str]]:
    with Path(path).open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        if not reader.fieldnames:
            raise ValueError(f"{path} has no header row")
        return [
            {"__line__": str(line), **{(k or "").strip().lower(): (v or "") for k, v in row.items()}}
            for line, row in enumerate(reader, start=2)
        ]


def import_rows(
    conn: sqlite3.Connection, rows: list[dict[str, str]], *, dry_run: bool = False
) -> dict[str, Any]:
    today = date.today().isoformat()
    report: dict[str, Any] = {"imported": 0, "duplicates": 0, "refused": []}

    for row in rows:
        line = row.get("__line__", "?")
        try:
            company = _field(row, "company").upper()
            if company not in GRADERS:
                raise Refusal(f"company {company!r} is not one of {', '.join(sorted(GRADERS))}")
            direction = _field(row, "direction").lower().replace("-", "_").replace(" ", "_")
            if direction in ("out", "to", "outbound", "to_grader"):
                direction = "to_grader"
            elif direction in ("return", "back", "from", "inbound", "from_grader"):
                direction = "from_grader"
            if direction not in DIRECTIONS:
                raise Refusal(
                    f"direction {direction!r} is not to_grader or from_grader"
                )
            amount = _money(_field(row, "amount"), "amount")
            min_cards = _int(_field(row, "min_cards"), "min_cards") or 1
            if min_cards < 1:
                raise Refusal(f"min_cards {min_cards} is not a positive number of cards")
            max_cards = _int(_field(row, "max_cards"), "max_cards")
            if max_cards is not None and max_cards < min_cards:
                raise Refusal(f"max_cards {max_cards} is below min_cards {min_cards}")
            cap_text = _field(row, "max_insured_value")
            cap = _money(cap_text, "max_insured_value") if cap_text else None
            effective = _date(_field(row, "effective_date"), "effective_date")
            checked = _date(_field(row, "verified_at") or today, "verified_at")
            url = _field(row, "source_url")
            if not url.startswith(("http://", "https://")):
                raise Refusal("source_url must be the http(s) page the rate was read from")
            values = (
                company,
                direction,
                "USD",
                amount,
                min_cards,
                max_cards,
                cap,
                _field(row, "method") or None,
                effective,
                url,
                checked,
                _field(row, "notes") or None,
            )
        except Refusal as exc:
            report["refused"].append({"line": line, "reason": str(exc)})
            continue

        exists = conn.execute(
            """SELECT 1 FROM grading_postage
                WHERE company = ? AND direction = ? AND min_cards = ?
                  AND max_insured_value IS ? AND effective_date = ?""",
            (company, direction, min_cards, cap, effective),
        ).fetchone()
        if exists:
            report["duplicates"] += 1
            continue
        if dry_run:
            report["imported"] += 1
            continue

        cursor = conn.execute(INSERT, values)
        if cursor.rowcount:
            report["imported"] += 1
        else:
            report["duplicates"] += 1

    if not dry_run:
        conn.commit()
    report["rows"] = len(rows)
    return report


def import_file(
    conn: sqlite3.Connection, path: Path, *, dry_run: bool = False
) -> dict[str, Any]:
    report = import_rows(conn, read_rows(path), dry_run=dry_run)
    report["file"] = str(path)
    return report


def set_user(
    conn: sqlite3.Connection,
    company: str,
    direction: str,
    amount: float,
    *,
    note: str | None = None,
    day: str | None = None,
) -> dict[str, Any]:
    """Record a postage number the owner set, dated the day they set it.

    It carries no URL because there is no page to cite: the source is the owner, and
    `source_kind='user'` is what stops it from being read as a company rate.
    """
    company = company.strip().upper()
    if company not in GRADERS:
        raise Refusal(f"company {company!r} is not one of {', '.join(sorted(GRADERS))}")
    direction = direction.strip().lower().replace("-", "_")
    if direction in ("out", "to", "outbound"):
        direction = "to_grader"
    elif direction in ("return", "back", "from", "inbound"):
        direction = "from_grader"
    if direction not in DIRECTIONS:
        raise Refusal(f"direction {direction!r} is not to_grader or from_grader")
    if not math.isfinite(float(amount)):
        raise Refusal("a postage amount must be a real number, not infinity or not-a-number")
    if amount < 0:
        raise Refusal("a postage amount cannot be negative")
    stamp = _date(day or date.today().isoformat(), "day")
    conn.execute(
        USER_INSERT,
        (
            company,
            direction,
            round(float(amount), 2),
            "set by the owner",
            stamp,
            stamp,
            note or "Your own postage figure, not a company rate.",
        ),
    )
    conn.commit()
    return {"company": company, "direction": direction, "amount": round(float(amount), 2), "set_on": stamp}


def rows_for(conn: sqlite3.Connection) -> dict[str, dict[str, list[dict[str, Any]]]]:
    """Every current postage row, keyed company → direction, newest first.

    A rate dated in the future is left out: a company can publish next month's chart, and
    that is not what a submission sent today pays.
    """
    found: dict[str, dict[str, list[dict[str, Any]]]] = {}
    for row in conn.execute(
        """SELECT * FROM grading_postage
            WHERE effective_date <= date('now')
            ORDER BY company, direction, effective_date DESC, rowid DESC"""
    ):
        entry = found.setdefault(str(row["company"]), {"to_grader": [], "from_grader": []})
        entry[str(row["direction"])].append(dict(row))
    return found


def _estimate_row(company: str, direction: str, amount: float) -> dict[str, Any]:
    outbound = direction == "to_grader"
    return {
        "company": company,
        "direction": direction,
        "currency": "USD",
        "amount": round(float(amount), 2),
        "min_cards": 1,
        "max_cards": None,
        "max_insured_value": None,
        "method": (
            "USPS Ground Advantage / Priority Mail estimate"
            if outbound
            else "Insured return shipping estimate"
        ),
        "effective_date": DEFAULT_POSTAGE_CHECKED,
        "source_kind": "estimate",
        "source_url": DEFAULT_OUTBOUND_SOURCE_URL if outbound else None,
        "verified_at": DEFAULT_POSTAGE_CHECKED,
        "notes": (
            "Default estimate for one card; change it if you know your own cost."
            if outbound
            else "Default estimate while the grader publishes no return rate for this value."
        ),
    }


def planning_rows(conn: sqlite3.Connection) -> dict[str, dict[str, list[dict[str, Any]]]]:
    """Stored postage plus automatic estimates for legs with no usable rate.

    Returns a new dict; nothing is written to the database. The returned rows are what
    the ladder and the pages should use, so adding a card needs no postage setup.
    """
    found = rows_for(conn)
    for company in sorted(GRADERS):
        entry = found.setdefault(company, {"to_grader": [], "from_grader": []})
        if not entry["to_grader"]:
            entry["to_grader"].append(
                _estimate_row(company, "to_grader", DEFAULT_OUTBOUND_POSTAGE)
            )
        # A published open-top band already covers every value; otherwise add a labelled
        # estimate so a high-value or uncharted return leg is not silently zero.
        if not any(row.get("max_insured_value") is None for row in entry["from_grader"]):
            entry["from_grader"].append(
                _estimate_row(company, "from_grader", DEFAULT_RETURN_POSTAGE)
            )
    return found
