"""Import a grading company's fee schedule from a CSV you read from its own page.

    .venv/Scripts/python.exe scripts/import_grading_fees.py fees.csv
    .venv/Scripts/python.exe scripts/import_grading_fees.py fees.csv --dry-run
    .venv/Scripts/python.exe scripts/import_grading_fees.py --template > fees.csv

Roadmap item 4. A ladder and a break-even are only arithmetic, and the arithmetic needs
what the company charges: the grading fee, the postage to the company and the postage
back. Those are published on each company's site and they change, so every row carries the
day the schedule took effect, the page it was read from, and the day it was checked. A fee
without its source page is refused: a number with no origin cannot be re-verified.

Accepted columns (first name canonical, the aliases also work):

    company [grading_company, grader]   PSA | BGS | CGC | SGC | TAG | ACE
    tier [service, service_level]       the company's own name, verbatim
    fee [price, cost]                   per card, positive
    ship_out [outbound, shipping_out]   per card; 0 allowed
    ship_return [return, shipping_return]   per card; 0 allowed
    effective_date [effective, from]    YYYY-MM-DD, the day the price list took effect
    source_url [url, source]            the http(s) page the figures were read from
    currency                            optional; USD only
    max_declared_value [declared_value_cap, max_value]   optional
    turnaround_days_min, turnaround_days_max             optional
    verified_at [checked_at, checked]   optional; defaults to today
    notes                               optional

Running the same file twice adds nothing the second time: company, tier and effective date
are the key, and a newer price list is a new row rather than an edit of the old one.

Output is ASCII only: the Windows console is cp1252.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from packages.common import db  # noqa: E402
from services.workers import grading_fees  # noqa: E402

TEMPLATE = (
    "company,tier,fee,ship_out,ship_return,effective_date,source_url,"
    "max_declared_value,turnaround_days_min,turnaround_days_max,notes\n"
    "PSA,Value,24.99,8.00,19.99,2026-12-01,https://www.psacard.com/pricing,"
    "499,20,45,read from the published price list\n"
)


def print_report(report: dict, dry_run: bool) -> None:
    verb = "would import" if dry_run else "imported"
    print(
        f"{verb} {report['imported']:,} of {report['rows']:,} fee rows from {report['file']}"
    )
    if report["duplicates"]:
        print(f"  {report['duplicates']:,} already held (same company, tier and date)")
    if report["refused"]:
        print(f"  {len(report['refused']):,} refused:")
        for item in report["refused"][:40]:
            print(f"    line {item['line']}: {item['reason']}")
        if len(report["refused"]) > 40:
            print(f"    ... and {len(report['refused']) - 40:,} more")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Import a grading fee schedule from a CSV")
    parser.add_argument("file", nargs="?", help="CSV of fee rows")
    parser.add_argument("--dry-run", action="store_true", help="validate, write nothing")
    parser.add_argument("--db", default=None, help="database to write")
    parser.add_argument("--json", action="store_true", help="print the report as JSON")
    parser.add_argument(
        "--template", action="store_true", help="print an example row and exit"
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
        report = grading_fees.import_file(conn, path, dry_run=args.dry_run)
    except ValueError as exc:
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
