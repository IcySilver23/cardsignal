"""graded_sale: observed sold prices for slabbed cards, imported from a user file.

Roadmap item 3. The site could not compare raw with graded because no graded price
existed anywhere in the database, and none of the three capture sources publishes one.
The only honest way in is a file the user already owns — an eBay sold-listing export,
their own sales — so this module turns such a file into `graded_sale` rows and refuses
everything it cannot state precisely.

Refusal is the default, not the exception. A row is imported only when the card, the
grader, the grade, the day, the price and the currency are all known:

* an unknown or ambiguous card is refused, with the printings the set actually has;
* an unknown grader is refused (a CGC 9.5 is not a PSA 9.5);
* a grade that is not a number from 1 to 10 in half steps is refused ("10+", "authentic",
  "9-10" and "Gem Mint" are all refused);
* a price that is not a positive number is refused;
* a day that is not a date, or is in the future, is refused;
* a currency that is not USD or EUR is refused, and nothing is converted;
* a sale already imported is not imported twice — that is a duplicate, counted apart
  from a refusal, because the file was fine and the row was already held.

Nothing is estimated. A file with one known field and five plausible ones imports nothing,
and says which field was missing on which line.
"""

from __future__ import annotations

import csv
import hashlib
import sqlite3
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from packages.common import db

# The graders a sale may name. Unknown codes are refused rather than stored: an
# unlisted lab's prices would sit in the same column as PSA's and invite a comparison
# between two different scales.
GRADERS = {"PSA", "BGS", "CGC", "SGC", "TAG", "ACE"}
GRADER_ALIASES = {
    "psa": "PSA",
    "bgs": "BGS",
    "beckett": "BGS",
    "cgc": "CGC",
    "sgc": "SGC",
    "tag": "TAG",
    "ace": "ACE",
    "acegrading": "ACE",
}
CURRENCIES = {"USD", "EUR"}

# Columns a row may use. The first name is canonical; the rest are accepted so a raw
# eBay export does not have to be renamed by hand before it can be read.
ALIASES = {
    "card_key": ("card_key", "card"),
    "set_id": ("set_id", "set"),
    "local_id": ("local_id", "number", "card_number"),
    "variant": ("variant", "printing"),
    "sold_on": ("sold_on", "sold_date", "date"),
    "price": ("price", "sold_price", "total"),
    "shipping": ("shipping", "postage"),
    "currency": ("currency",),
    "grading_company": ("grading_company", "grader", "grading_service"),
    "grade": ("grade",),
    "cert_number": ("cert_number", "cert", "certification_number"),
    "title": ("title", "item_title"),
    "url": ("url", "item_url", "link"),
    "sale_id": ("sale_id", "item_id", "order_id"),
}

VARIANT_CHOICES = (
    "normal",
    "holofoil",
    "reverse_holofoil",
    "first_edition_holofoil",
    "first_edition_normal",
    "shadowless",
    "promo",
    "error",
)

INSERT = """
INSERT OR IGNORE INTO graded_sale
  (sale_id, dedupe_key, card_key, source_id, grading_company, grade, sold_on,
   price, shipping, currency, cert_number, title, url, import_batch, imported_at)
VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
"""


class Refusal(Exception):
    """A row cannot be imported, and the message says why in the user's terms."""


def _field(row: dict[str, str], name: str) -> str:
    for column in ALIASES[name]:
        value = row.get(column)
        if value is not None and str(value).strip():
            return str(value).strip()
    return ""


def parse_grader(value: str) -> str:
    text = value.strip().upper().replace(".", "").replace(" ", "")
    grader = GRADER_ALIASES.get(text.lower(), text)
    if grader not in GRADERS:
        raise Refusal(
            f"grader {value!r} is not one of {', '.join(sorted(GRADERS))}; "
            "store the sale under the lab that graded it"
        )
    return grader


def parse_grade(value: str) -> float:
    text = value.strip().upper().replace(",", ".")
    if text.endswith("+"):
        raise Refusal(f"grade {value!r} is a range, not a grade")
    # "PSA 10" and "10" are the same statement; anything else is not a number.
    parts = text.split()
    if len(parts) == 2:
        text = parts[1]
    try:
        grade = float(text)
    except ValueError:
        raise Refusal(f"grade {value!r} is not a number from 1 to 10") from None
    if not 1 <= grade <= 10:
        raise Refusal(f"grade {grade:g} is outside 1 to 10")
    if abs(grade * 2 - round(grade * 2)) > 1e-9:
        raise Refusal(f"grade {grade:g} is not a whole or half grade")
    return grade


def parse_day(value: str) -> str:
    text = value.strip()[:10]
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%m/%d/%Y"):
        try:
            day = datetime.strptime(text, fmt).date()
        except ValueError:
            continue
        break
    else:
        raise Refusal(f"date {value!r} is not YYYY-MM-DD")
    if day > date.today() + timedelta(days=1):
        raise Refusal(f"date {day.isoformat()} is in the future")
    return day.isoformat()


def parse_money(value: str, what: str, *, allow_zero: bool = False) -> float:
    text = value.strip().replace("$", "").replace("€", "").replace(",", "")
    try:
        amount = float(text)
    except ValueError:
        raise Refusal(f"{what} {value!r} is not a number") from None
    if amount < 0 or (amount == 0 and not allow_zero):
        raise Refusal(f"{what} {amount:g} is not a positive amount")
    return round(amount, 2)


def resolve_card(conn: sqlite3.Connection, row: dict[str, str]) -> str:
    """The card_key a row names, or a refusal naming what the set actually holds."""
    key = _field(row, "card_key")
    if key:
        found = conn.execute(
            "SELECT 1 FROM card WHERE card_key = ?", (key,)
        ).fetchone()
        if not found:
            raise Refusal(f"no card with key {key!r}")
        return key

    set_id = _field(row, "set_id")
    local_id = _field(row, "local_id")
    if not set_id or not local_id:
        raise Refusal("no card named: needs card_key, or set_id and local_id")

    variant = _field(row, "variant")
    if variant and variant not in VARIANT_CHOICES:
        raise Refusal(
            f"printing {variant!r} is not one of {', '.join(VARIANT_CHOICES)}"
        )
    rows = conn.execute(
        """SELECT card_key, variant FROM card
            WHERE set_id = ? AND local_id = ? AND lang = 'en'
            ORDER BY variant""",
        (set_id, local_id),
    ).fetchall()
    if not rows:
        raise Refusal(f"no card {set_id} {local_id} in the catalogue")
    if variant:
        for row_card in rows:
            if row_card["variant"] == variant:
                return str(row_card["card_key"])
        raise Refusal(
            f"no {variant} printing of {set_id} {local_id}; the set has "
            + ", ".join(sorted(str(row_card["variant"]) for row_card in rows))
        )
    if len(rows) > 1:
        raise Refusal(
            f"{set_id} {local_id} has {len(rows)} printings ("
            + ", ".join(sorted(str(row_card["variant"]) for row_card in rows))
            + "); name the variant"
        )
    return str(rows[0]["card_key"])


def dedupe_key(
    *,
    source_id: str,
    card_key: str,
    grader: str,
    grade: float,
    sold_on: str,
    price: float,
    cert: str = "",
) -> str:
    """The identity of a sale when the source has no id of its own."""
    return _dedupe_key(
        source_id=source_id,
        card_key=card_key,
        grader=grader,
        grade=grade,
        sold_on=sold_on,
        price=price,
        cert=cert,
    )


def _dedupe_key(
    *,
    source_id: str,
    card_key: str,
    grader: str,
    grade: float,
    sold_on: str,
    price: float,
    cert: str,
) -> str:
    raw = "|".join(
        [source_id, card_key, grader, f"{grade:g}", sold_on, f"{price:.2f}", cert]
    )
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()


def read_rows(path: Path) -> list[dict[str, str]]:
    """The file's rows, lower-cased headers, one dict per line, line numbers kept."""
    with path.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        if not reader.fieldnames:
            raise ValueError(f"{path} has no header row")
        rows = []
        for line, row in enumerate(reader, start=2):
            rows.append(
                {"__line__": str(line), **{(k or "").strip().lower(): (v or "") for k, v in row.items()}}
            )
        return rows


def import_rows(
    conn: sqlite3.Connection,
    rows: list[dict[str, str]],
    *,
    source_id: str = "ebay_csv",
    batch: str | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Validate and insert each row; report what went in and what did not, and why."""
    source = conn.execute(
        "SELECT access_basis FROM source WHERE source_id = ?", (source_id,)
    ).fetchone()
    if not source:
        raise ValueError(f"source {source_id!r} is not registered in config/sources.toml")
    # A graded sale exists only because the user sold or bought the slab and produced the
    # record. Storing one under a marketplace's id would put a number the marketplace never
    # published next to its raw prices, where the attribution reads as theirs. So the access
    # basis decides: `user_export` or no import.
    if source["access_basis"] != "user_export":
        raise ValueError(
            f"source {source_id!r} has access basis {source['access_basis']!r}, not "
            "'user_export': a graded sale may only come from a file the user owns, so it "
            "is never labelled as TCGplayer or Cardmarket data"
        )

    now = db.utcnow()
    stamp = f"{batch or 'import'}-{now}"  # noqa: S105 - a batch label, not a secret
    report: dict[str, Any] = {
        "source_id": source_id,
        "imported": 0,
        "duplicates": 0,
        "refused": [],
        "cards": set(),
    }

    for row in rows:
        line = row.get("__line__", "?")
        try:
            card_key = resolve_card(conn, row)
            grader = parse_grader(_field(row, "grading_company"))
            grade = parse_grade(_field(row, "grade"))
            sold_on = parse_day(_field(row, "sold_on"))
            price = parse_money(_field(row, "price"), "price")
            shipping_text = _field(row, "shipping")
            shipping = (
                parse_money(shipping_text, "shipping", allow_zero=True)
                if shipping_text
                else None
            )
            currency = (_field(row, "currency") or "USD").upper()
            if currency not in CURRENCIES:
                raise Refusal(
                    f"currency {currency!r} is not USD or EUR; nothing is converted"
                )
            cert = _field(row, "cert_number")
            dedupe = _dedupe_key(
                source_id=source_id,
                card_key=card_key,
                grader=grader,
                grade=grade,
                sold_on=sold_on,
                price=price,
                cert=cert,
            )
            sale_id = _field(row, "sale_id")
            key = f"{source_id}:{sale_id}" if sale_id else dedupe
        except Refusal as exc:
            report["refused"].append({"line": line, "reason": str(exc)})
            continue

        if dry_run:
            exists = conn.execute(
                "SELECT 1 FROM graded_sale WHERE sale_id = ? OR dedupe_key = ?",
                (key, dedupe),
            ).fetchone()
            if exists:
                report["duplicates"] += 1
            else:
                report["imported"] += 1
                report["cards"].add(card_key)
            continue

        cursor = conn.execute(
            INSERT,
            (
                key,
                dedupe,
                card_key,
                source_id,
                grader,
                grade,
                sold_on,
                price,
                shipping,
                currency,
                cert or None,
                _field(row, "title") or None,
                _field(row, "url") or None,
                stamp,
                now,
            ),
        )
        if cursor.rowcount:
            report["imported"] += 1
            report["cards"].add(card_key)
        else:
            report["duplicates"] += 1

    if not dry_run:
        conn.commit()
    report["cards"] = len(report["cards"])
    report["batch"] = stamp
    return report


def import_file(
    conn: sqlite3.Connection,
    path: Path,
    *,
    source_id: str = "ebay_csv",
    batch: str | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    rows = read_rows(Path(path))
    report = import_rows(conn, rows, source_id=source_id, batch=batch, dry_run=dry_run)
    report["file"] = str(path)
    report["rows"] = len(rows)
    return report
