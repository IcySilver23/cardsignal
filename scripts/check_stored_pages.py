"""Read back the stored PriceCharting pages of quotes whose pick was not recorded.

    .venv/Scripts/python.exe scripts/check_stored_pages.py --limit 20
    .venv/Scripts/python.exe scripts/check_stored_pages.py --card pokemon:en:col1:20:reverse_holofoil
    .venv/Scripts/python.exe scripts/check_stored_pages.py --json

Guide values read before migration 016 keep `picked_by` NULL, so nothing says how their
page was chosen. Their page URL is still stored, so each one is fetched again and its own
heading is compared to the card's variant. A heading that names a different printing, or
names none while the card is one of several printings, is written to `page_check` so the
card page can warn about it.

This writes no pick and changes no price: `picked_by` stays NULL, because a page's heading
after the fact does not tell us what the reader did at the time. A page that cannot be read
is left unchecked and tried again on the next run.

Output is ASCII only: the Windows console is cp1252.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from packages.common import db  # noqa: E402
from services.workers import graded_quotes  # noqa: E402

UNCHECKED = """
SELECT q.card_key, q.source_url, c.name, c.local_id, c.variant,
       MAX(q.observed_on) AS read_on, COUNT(*) AS rows
  FROM graded_quote q
  JOIN card c ON c.card_key = q.card_key
 WHERE q.picked_by IS NULL
   AND q.page_check IS NULL
   AND (? IS NULL OR q.card_key = ?)
 GROUP BY q.card_key, q.source_url
 -- A card that is one of several printings is the one a plain page can be wrong for,
 -- so those are read first and any warning they raise is seen soonest.
 ORDER BY (c.variant IN ('reverse_holofoil', 'first_edition_holofoil',
                          'first_edition_normal')) DESC,
          q.card_key
"""


def stored_pages(conn, limit: int) -> list[dict]:
    rows = [dict(row) for row in conn.execute(UNCHECKED, (None, None))]
    return rows[:limit] if limit > 0 else rows


def check_card(conn, card_key: str, limit: int = 0) -> list[dict]:
    rows = [
        dict(row) for row in conn.execute(UNCHECKED, (card_key, card_key))
    ]
    return rows[:limit] if limit > 0 else rows


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Check stored PriceCharting pages against each card's printing"
    )
    parser.add_argument("--card", action="append", default=[], help="card_key (repeatable)")
    parser.add_argument("--limit", type=int, default=0, help="pages to read (0 = all)")
    parser.add_argument("--dry-run", action="store_true", help="read the pages, write nothing")
    parser.add_argument("--no-pause", action="store_true", help="do not wait between pages")
    parser.add_argument("--db", default=None, help="database to write")
    parser.add_argument("--json", action="store_true", help="print the report as JSON")
    args = parser.parse_args(argv)
    # Thousands of pages take hours, so each line goes out as it is read: a redirected
    # log that only fills at the end cannot be watched while the pass runs.
    sys.stdout.reconfigure(line_buffering=True)

    conn = db.connect(Path(args.db) if args.db else None)
    db.apply_migrations(conn)
    db.sync_sources(conn)

    pages: list[dict] = []
    for key in args.card:
        found = check_card(conn, key, args.limit)
        if not found:
            print(f"{key}: nothing unchecked for this card")
        pages.extend(found)
    if not args.card:
        pages = stored_pages(conn, args.limit)

    report: dict = {
        "checked": 0,
        "written": 0,
        "names_variant": 0,
        "other_printing": 0,
        "no_printing": 0,
        "unread": 0,
        "no_rule": 0,
        "cards": [],
    }
    for index, page in enumerate(pages):
        variant = str(page["variant"] or "").lower()
        # A variant the rule does not know gets no verdict, so the page is not fetched
        # for nothing and nothing is written that would read as a judgement.
        if graded_quotes.page_verdict(set(), variant) is None:
            report["no_rule"] += 1
            report["cards"].append(
                {"card_key": page["card_key"], "skipped": f"no printing rule for {variant!r}"}
            )
            print(f"{page['card_key']}: skipped, no printing rule for variant {variant!r}")
            continue
        try:
            html = graded_quotes.fetch_page_url(page["source_url"])
        except graded_quotes.NoPage as exc:
            report["unread"] += 1
            report["cards"].append(
                {"card_key": page["card_key"], "url": page["source_url"], "unread": f"[{exc.kind}] {exc}"}
            )
            print(f"{page['card_key']}: page not read [{exc.kind}] - {exc}")
            continue
        marks = graded_quotes.page_printing(html)
        verdict = graded_quotes.page_verdict(marks, variant)
        if verdict is None:  # pragma: no cover - the variant was checked above
            continue
        written = graded_quotes.store_page_check(
            conn,
            page["card_key"],
            page["source_url"],
            verdict=verdict,
            marks=marks,
            dry_run=args.dry_run,
        )
        report["checked"] += 1
        report[verdict] += 1
        report["written"] += written
        report["cards"].append(
            {
                "card_key": page["card_key"],
                "url": page["source_url"],
                "variant": variant,
                "names": sorted(marks),
                "page_check": verdict,
                "rows": written,
            }
        )
        named = ", ".join(sorted(marks)) or "no printing"
        print(f"{page['card_key']}: heading names {named} -> {verdict} ({written} row(s))")
        if not args.no_pause and index + 1 < len(pages):
            graded_quotes.pause_between_requests()

    conn.close()
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(
            f"\n{report['checked']} page(s) checked: {report['names_variant']} name this "
            f"card's printing, {report['other_printing']} name another, "
            f"{report['no_printing']} name none; {report['unread']} not read, "
            f"{report['no_rule']} with no rule"
            + (" (dry run: nothing written)" if args.dry_run else "")
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
