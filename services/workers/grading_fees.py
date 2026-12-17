"""grading_company_spec: the fee schedule the ladder and the break-even read.

Roadmap item 4. The website cannot know what PSA charges this month, so it does not
guess: a card page computes a ladder only for a company whose fee, both postage legs and
the page they were read from are stored here. This module imports that schedule from a
CSV and refuses a row it cannot stand behind.

A row is refused when the company is unknown, the fee or a postage leg is not a number or
is negative, a date is not a date, the source page is missing (a fee without the page it
came from is a rumour), or the same company, tier and effective date is already held.
`available` defaults to 1; a tier a grader has closed (for example a sold-out BGS tier)
is imported with `available=0` so the ladder skips it.

`verified_at` defaults to the day of import: it is the day these figures were checked,
which is what the 90-day staleness warning counts from.
"""

from __future__ import annotations

import csv
import sqlite3
from datetime import date, datetime
from pathlib import Path
from typing import Any

from packages.common import db
from services.workers.graded import GRADERS

COLUMNS = {
    "company": ("company", "grading_company", "grader"),
    "tier": ("tier", "service", "service_level"),
    "fee": ("fee", "price", "cost"),
    "ship_out": ("ship_out", "outbound", "shipping_out"),
    "ship_return": ("ship_return", "return", "shipping_return"),
    "currency": ("currency",),
    "max_declared_value": ("max_declared_value", "declared_value_cap", "max_value"),
    "min_cards": ("min_cards", "min_items", "minimum_cards"),
    "turnaround_days_min": ("turnaround_days_min", "min_days"),
    "turnaround_days_max": ("turnaround_days_max", "max_days"),
    "effective_date": ("effective_date", "effective", "from"),
    "source_url": ("source_url", "url", "source"),
    "verified_at": ("verified_at", "checked_at", "checked"),
    "available": ("available", "is_available", "open", "status"),
    "notes": ("notes", "note"),
}

INSERT = """
INSERT OR IGNORE INTO grading_company_spec
  (company, tier, currency, fee, ship_out, ship_return, max_declared_value, min_cards,
   turnaround_days_min, turnaround_days_max, effective_date, source_url, verified_at,
   available, notes)
VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
"""


class Refusal(Exception):
    """A fee row cannot be imported, and the message says why."""


def _field(row: dict[str, str], name: str) -> str:
    for column in COLUMNS[name]:
        value = row.get(column)
        if value is not None and str(value).strip():
            return str(value).strip()
    return ""


def _money(value: str, what: str, *, allow_zero: bool) -> float:
    text = value.strip().replace("$", "").replace(",", "")
    try:
        amount = float(text)
    except ValueError:
        raise Refusal(f"{what} {value!r} is not a number") from None
    if amount < 0 or (amount == 0 and not allow_zero):
        raise Refusal(f"{what} {amount:g} is not a positive amount")
    return round(amount, 2)


def _date(value: str, what: str) -> str:
    text = value.strip()[:10]
    for fmt in ("%Y-%m-%d", "%Y/%m/%d"):
        try:
            return datetime.strptime(text, fmt).date().isoformat()
        except ValueError:
            continue
    raise Refusal(f"{what} {value!r} is not YYYY-MM-DD")


def _int(value: str, what: str) -> int | None:
    if not value.strip():
        return None
    try:
        return int(float(value))
    except ValueError:
        raise Refusal(f"{what} {value!r} is not a number of days") from None


def _availability(value: str) -> int:
    text = value.strip().lower()
    if not text:
        return 1
    if text in ("1", "true", "yes", "y", "open", "available"):
        return 1
    if text in ("0", "false", "no", "n", "sold_out", "sold out", "sold-out", "closed", "paused", "unavailable"):
        return 0
    raise Refusal(f"available {value!r} is not yes/no or open/sold_out")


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
                raise Refusal(
                    f"company {company!r} is not one of {', '.join(sorted(GRADERS))}"
                )
            tier = _field(row, "tier")
            if not tier:
                raise Refusal("no tier named")
            currency = (_field(row, "currency") or "USD").upper()
            if currency != "USD":
                raise Refusal(
                    f"currency {currency!r} is not USD; the sell-side assumptions are USD"
                )
            fee = _money(_field(row, "fee"), "fee", allow_zero=False)
            ship_out = _money(_field(row, "ship_out"), "ship_out", allow_zero=True)
            ship_return = _money(
                _field(row, "ship_return"), "ship_return", allow_zero=True
            )
            cap_text = _field(row, "max_declared_value")
            cap = _money(cap_text, "max_declared_value", allow_zero=False) if cap_text else None
            min_cards = _int(_field(row, "min_cards"), "min_cards")
            if min_cards is not None and min_cards < 1:
                raise Refusal(f"min_cards {min_cards} is not a positive number of cards")
            effective = _date(_field(row, "effective_date"), "effective_date")
            checked = _date(_field(row, "verified_at") or today, "verified_at")
            available = _availability(_field(row, "available"))
            url = _field(row, "source_url")
            if not url.startswith(("http://", "https://")):
                raise Refusal("source_url must be the http(s) page the figures were read from")
            values = (
                company,
                tier,
                currency,
                fee,
                ship_out,
                ship_return,
                cap,
                min_cards,
                _int(_field(row, "turnaround_days_min"), "turnaround_days_min"),
                _int(_field(row, "turnaround_days_max"), "turnaround_days_max"),
                effective,
                url,
                checked,
                available,
                _field(row, "notes") or None,
            )
        except Refusal as exc:
            report["refused"].append({"line": line, "reason": str(exc)})
            continue

        if dry_run:
            exists = conn.execute(
                """SELECT 1 FROM grading_company_spec
                    WHERE company = ? AND tier = ? AND effective_date = ?""",
                (company, tier, effective),
            ).fetchone()
            if exists:
                report["duplicates"] += 1
            else:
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
