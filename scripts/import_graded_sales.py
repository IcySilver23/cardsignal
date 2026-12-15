"""Import graded sold prices from a CSV the user owns.

    .venv/Scripts/python.exe scripts/import_graded_sales.py sold.csv
    .venv/Scripts/python.exe scripts/import_graded_sales.py sold.csv --dry-run
    .venv/Scripts/python.exe scripts/import_graded_sales.py --template > sold.csv

This is roadmap item 3: without a graded sale in the database the site cannot say
anything about raw-versus-graded, and inventing a PSA 10 multiple is exactly what the
project refuses to do. The file is the only honest source, so the import is strict: a row
enters `graded_sale` only when the card, the grader, the grade, the day, the price and the
currency are all stated, and every other line is reported with the reason it was refused.

The accepted columns (first name canonical, the aliases in brackets also work):

    card_key [card]                 or    set_id [set] + local_id [number, card_number]
    variant [printing]               optional; normal | holofoil | reverse_holofoil |
                                     first_edition_holofoil | first_edition_normal |
                                     shadowless | promo | error. Needed only when the
                                     set and number have more than one printing
    grading_company [grader, grading_service]   PSA | BGS | CGC | SGC | TAG | ACE
    grade                           1 to 10, half grades allowed; "PSA 10" is read as 10
    sold_on [sold_date, date]       YYYY-MM-DD (YYYY/MM/DD and MM/DD/YYYY also read)
    price [sold_price, total]       positive amount; "$" and thousands commas are fine
    shipping [postage]              optional, 0 allowed
    currency                        optional, USD (default) or EUR; never converted
    cert_number [cert, certification_number]   optional, part of the duplicate check
    title [item_title], url [item_url, link], sale_id [item_id, order_id]   optional

`--dry-run` reads and validates the file but writes nothing. Running the same file twice
imports nothing the second time: a sale is identified by its source id when the file has
one, and by a hash of the card, grader, grade, day, price and cert when it does not.

`--source` must be a source whose access basis is `user_export` (by default `ebay_csv`).
Any other source is refused before a row is read: a graded sale may never be labelled as
TCGplayer or Cardmarket data, because neither published it.

Output is ASCII only: the Windows console is cp1252.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from packages.common import db  # noqa: E402
from services.workers import graded  # noqa: E402

TEMPLATE = (
    "card_key,grading_company,grade,sold_on,price,shipping,currency,cert_number,title,sale_id\n"
    "pokemon:en:sv03.5:199:normal,PSA,10,2026-11-30,420.00,8.50,USD,12345678,"
    "Charizard ex 199/165 - PSA 10,1234567890\n"
)


def print_report(report: dict, dry_run: bool) -> None:
    verb = "would import" if dry_run else "imported"
    print(
        f"{verb} {report['imported']:,} of {report['rows']:,} rows "
        f"for {report['cards']:,} cards from {report['file']}"
        + (f" (batch {report['batch']})" if not dry_run else "")
    )
    if report["duplicates"]:
        print(f"  {report['duplicates']:,} already held (same sale id or same fields)")
    if report["refused"]:
        print(f"  {len(report['refused']):,} refused:")
        for item in report["refused"][:40]:
            print(f"    line {item['line']}: {item['reason']}")
        if len(report["refused"]) > 40:
            print(f"    ... and {len(report['refused']) - 40:,} more")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Import graded sold prices from a CSV")
    parser.add_argument("file", nargs="?", help="CSV of graded sales")
    parser.add_argument("--dry-run", action="store_true", help="validate, write nothing")
    parser.add_argument("--source", default="ebay_csv", help="registered source id")
    parser.add_argument("--batch", default=None, help="label for this file, for a rollback")
    parser.add_argument("--db", default=None, help="database to write")
    parser.add_argument("--json", action="store_true", help="print the report as JSON")
    parser.add_argument(
        "--template", action="store_true", help="print an empty header row and exit"
    )
    args = parser.parse_args(argv)

    if args.template:
        sys.stdout.write(TEMPLATE)
        return 0
    if not args.file:
        parser.error("a CSV path is required (or --template)")

    path = Path(args.file)
    if not path.exists():
        print(f"no file at {path}")
        return 2

    conn = db.connect(Path(args.db) if args.db else None)
    db.apply_migrations(conn)
    db.sync_sources(conn)

    try:
        report = graded.import_file(
            conn,
            path,
            source_id=args.source,
            batch=args.batch,
            dry_run=args.dry_run,
        )
    except ValueError as exc:  # an unusable source, or a file with no header
        conn.close()
        print(f"refused: {exc}")
        return 2
    conn.close()

    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print_report(report, args.dry_run)
    return 0 if not report["refused"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
