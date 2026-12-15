"""Set your own postage for a grading company, and see what is recorded now.

    .venv/Scripts/python.exe scripts/set_grading_postage.py --show
    .venv/Scripts/python.exe scripts/set_grading_postage.py --show --company PSA
    .venv/Scripts/python.exe scripts/set_grading_postage.py --company PSA --to-grader 9.50
    .venv/Scripts/python.exe scripts/set_grading_postage.py --company PSA --to-grader 9.50 --from-grader 19.99

Roadmap item 4 follow-up. Neither PSA nor CGC publishes what you pay to ship cards to
them: that is your box, your carrier and your label, so it can only be your number. A
number you set is stored with the day you set it and is marked as yours, so no page ever
presents it as a company rate.

The return leg has a published chart per company, and that is used when it exists. Setting
`--from-grader` overrides it with your own figure, for example when you pay your own
insured label; the page then says the number is yours, not the chart's.

Rows are append-only: setting a new number adds a row, so the old one stays readable.
Output is ASCII only: the Windows console is cp1252.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from packages.common import db  # noqa: E402
from services.workers import grading_postage  # noqa: E402


def show(conn, company: str | None) -> int:
    rows = db_show(conn, company)
    if not rows:
        print("no postage rows recorded")
        return 0
    print(f"{'COMPANY':8} {'DIRECTION':12} {'AMOUNT':>9}  {'SOURCE':9} {'SET/READ':10} BAND")
    for row in rows:
        band = (
            f"{row['min_cards']}-{row['max_cards']} cards"
            if row["max_cards"]
            else f"{row['min_cards']}+ cards"
        )
        ceiling = (
            f", up to ${float(row['max_insured_value']):,.0f} declared"
            if row["max_insured_value"] is not None
            else ", any declared value"
        )
        print(
            f"{row['company']:8} {row['direction']:12} {float(row['amount']):>9,.2f}  "
            f"{row['source_kind']:9} {row['verified_at']:10} {band}{ceiling}"
        )
    return 0


def db_show(conn, company: str | None):
    sql = """SELECT * FROM grading_postage WHERE effective_date <= date('now')"""
    args: list[str] = []
    if company:
        sql += " AND company = ?"
        args.append(company.upper())
    sql += " ORDER BY company, direction, effective_date DESC, amount DESC"
    return [dict(row) for row in conn.execute(sql, args)]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Set your own postage per grading company, or show what is recorded"
    )
    parser.add_argument("--company", help="PSA | BGS | CGC | SGC | TAG | ACE")
    parser.add_argument("--to-grader", type=float, help="what you pay to ship a card to them, USD")
    parser.add_argument("--from-grader", type=float, help="what you pay to get it back, USD")
    parser.add_argument("--note", help="why this number, e.g. 'USPS Priority flat rate box'")
    parser.add_argument("--day", help="the day you are setting it, YYYY-MM-DD; defaults to today")
    parser.add_argument("--show", action="store_true", help="print what is recorded and exit")
    parser.add_argument("--db", default=None, help="database to write")
    parser.add_argument("--json", action="store_true", help="print the result as JSON")
    args = parser.parse_args(argv)

    conn = db.connect(Path(args.db) if args.db else None)
    db.apply_migrations(conn)
    db.sync_sources(conn)

    if args.show:
        code = show(conn, args.company)
        conn.close()
        return code

    if args.to_grader is None and args.from_grader is None:
        conn.close()
        parser.error("give --to-grader and/or --from-grader, or use --show")
    if not args.company:
        conn.close()
        parser.error("--company is required when setting a number")

    written = []
    try:
        if args.to_grader is not None:
            written.append(
                grading_postage.set_user(
                    conn, args.company, "to_grader", args.to_grader, note=args.note, day=args.day
                )
            )
        if args.from_grader is not None:
            written.append(
                grading_postage.set_user(
                    conn, args.company, "from_grader", args.from_grader, note=args.note, day=args.day
                )
            )
    except grading_postage.Refusal as exc:
        conn.close()
        print(f"refused: {exc}")
        return 2

    if args.json:
        import json

        print(json.dumps(written, indent=2))
    else:
        for item in written:
            leg = "to" if item["direction"] == "to_grader" else "back from"
            print(
                f"set {item['company']} postage {leg} the company: "
                f"${item['amount']:,.2f}, recorded {item['set_on']} as your own figure"
            )
    conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
