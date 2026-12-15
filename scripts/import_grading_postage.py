"""Import a grading company's published postage chart from a CSV.

    .venv/Scripts/python.exe scripts/import_grading_postage.py postage.csv
    .venv/Scripts/python.exe scripts/import_grading_postage.py postage.csv --dry-run
    .venv/Scripts/python.exe scripts/import_grading_postage.py --template > postage.csv

Roadmap item 4 follow-up. The fee pages carry the grading fee and no postage, so the
first import left both legs at 0 and every ladder understated the cost. Both companies
publish the return leg on a chart of their own: item count against declared value. That
chart is what this imports, one row per cell, with the page it was read from and the day
it was read. Inbound postage is not on either page because the submitter ships it, so
that leg is a number you set yourself with `scripts/set_grading_postage.py`.

Columns (first name canonical, aliases also work):

    company [grading_company, grader]     PSA | BGS | CGC | SGC | TAG | ACE
    direction [leg, bound]                to_grader | from_grader
    amount [price, cost, rate]            the charge, in USD
    min_cards, max_cards                  the item-count band this cell belongs to
    max_insured_value                     the declared-value ceiling; empty = open top band
    method [service, carrier]             the company's own wording, verbatim
    effective_date [effective, from]      YYYY-MM-DD
    source_url [url, source]              the http(s) page the rate was read from
    verified_at [checked_at, checked]     optional; defaults to today
    notes                                 optional

A row without a source page is refused. Running the same file twice adds nothing.
Output is ASCII only: the Windows console is cp1252.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from packages.common import db  # noqa: E402
from services.workers import grading_postage  # noqa: E402

TEMPLATE = (
    "company,direction,amount,min_cards,max_cards,max_insured_value,method,"
    "effective_date,source_url,verified_at,notes\n"
    "PSA,from_grader,19.99,1,4,2000,Domestic return shipping & insurance,"
    "2026-12-10,https://www.psacard.com/info/postage,2026-12-10,"
    "1-4 items up to $2,000 declared\n"
)


def print_report(report: dict, dry_run: bool) -> None:
    verb = "would import" if dry_run else "imported"
    print(f"{verb} {report['imported']:,} of {report['rows']:,} postage rows from {report['file']}")
    if report["duplicates"]:
        print(f"  {report['duplicates']:,} already held (same company, direction, band and date)")
    if report["refused"]:
        print(f"  {len(report['refused']):,} refused:")
        for item in report["refused"][:40]:
            print(f"    line {item['line']}: {item['reason']}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Import a published postage chart from a CSV")
    parser.add_argument("file", nargs="?", help="CSV of postage rows")
    parser.add_argument("--dry-run", action="store_true", help="validate, write nothing")
    parser.add_argument("--db", default=None, help="database to write")
    parser.add_argument("--json", action="store_true", help="print the report as JSON")
    parser.add_argument("--template", action="store_true", help="print an example row and exit")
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
        report = grading_postage.import_file(conn, path, dry_run=args.dry_run)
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
