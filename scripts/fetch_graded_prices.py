"""Fetch graded sold prices from eBay through CompsAPI, and store them.

    .venv/Scripts/python.exe scripts/fetch_graded_prices.py --check
    .venv/Scripts/python.exe scripts/fetch_graded_prices.py --limit 10
    .venv/Scripts/python.exe scripts/fetch_graded_prices.py --card pokemon:en:sv03.5:199:normal
    .venv/Scripts/python.exe scripts/fetch_graded_prices.py --owned --limit 10
    .venv/Scripts/python.exe scripts/fetch_graded_prices.py --limit 5 --dry-run

Roadmap item 4's missing input. The card page can already draw a ladder from graded sales
and a fee schedule; this is where the graded sales come from without the user typing them
in. Each request asks eBay, through CompsAPI, for the sold listings of one card, graded
only, and keeps the rows whose listing names the same card number, a known grader and a
grade that parses. Everything else is counted and named, not stored.

The key is the user's own: put it in `COMPSAPI_KEY`. The free plan is 100 requests a
month and 10 a minute, so `--limit` is a request budget, not a card count, and the run
waits between calls. `--check` spends nothing and shows what the key has left.

Cards are chosen by the price the site already holds, most expensive first, skipping any
card that already has a CompsAPI sale inside the window. That is where a grade premium
matters and where a wrong match would cost the most. `--owned` reads only the cards you
marked as yours, and skips any that already has a sale inside the window, so a second
run spends nothing on a card already read.

Output is ASCII only: the Windows console is cp1252.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from packages.common import db  # noqa: E402
from services.workers import graded_prices  # noqa: E402

CANDIDATES = """
SELECT c.card_key, c.name, c.local_id, c.variant, c.lang, s.printed_total,
       s.name AS set_name,
       CASE WHEN length(s.release_date) >= 4 THEN substr(s.release_date, 1, 4) END AS release_year,
       cs.price AS raw_price
  FROM card_signal cs
  JOIN card c ON c.card_key = cs.card_key
  LEFT JOIN card_set s ON s.set_id = c.set_id AND s.lang = c.lang
 WHERE cs.price >= ?
   AND NOT EXISTS (
         SELECT 1 FROM graded_sale g
          WHERE g.card_key = c.card_key
            AND g.source_id = 'compsapi'
            AND g.sold_on >= date('now', ?))
 ORDER BY cs.price DESC, c.card_key
 LIMIT ?
"""


OWNED = """
SELECT c.card_key, c.name, c.local_id, c.variant, c.lang, s.printed_total,
       s.name AS set_name,
       CASE WHEN length(s.release_date) >= 4 THEN substr(s.release_date, 1, 4) END AS release_year,
       cs.price AS raw_price
  FROM holding h
  JOIN card c ON c.card_key = h.card_key
  LEFT JOIN card_set s ON s.set_id = c.set_id AND s.lang = c.lang
  LEFT JOIN card_signal cs ON cs.card_key = h.card_key
 WHERE NOT EXISTS (
         SELECT 1 FROM graded_sale g
          WHERE g.card_key = h.card_key
            AND g.source_id = 'compsapi'
            AND g.sold_on >= date('now', ?))
 ORDER BY cs.price DESC, c.card_key
 LIMIT ?
"""


def card_row(conn, card_key: str) -> dict | None:
    row = conn.execute(
        """SELECT c.card_key, c.name, c.local_id, c.variant, c.lang, s.printed_total,
                  s.name AS set_name,
                  CASE WHEN length(s.release_date) >= 4 THEN substr(s.release_date, 1, 4) END
                    AS release_year
             FROM card c
             LEFT JOIN card_set s ON s.set_id = c.set_id AND s.lang = c.lang
            WHERE c.card_key = ?""",
        (card_key,),
    ).fetchone()
    return dict(row) if row else None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Fetch graded sold prices from CompsAPI")
    parser.add_argument("--card", action="append", default=[], help="card_key (repeatable)")
    parser.add_argument("--owned", action="store_true", help="read only the cards marked as owned")
    parser.add_argument("--limit", type=int, default=20, help="requests to spend (default 20)")
    parser.add_argument("--days", type=int, default=90, help="how far back to search")
    parser.add_argument("--min-price", type=float, default=0.0, help="skip cheaper raw cards")
    parser.add_argument("--dry-run", action="store_true", help="fetch and validate, write nothing")
    parser.add_argument("--check", action="store_true", help="show the key's quota and exit")
    parser.add_argument("--no-pause", action="store_true", help="do not wait between calls")
    parser.add_argument("--db", default=None, help="database to write")
    parser.add_argument("--json", action="store_true", help="print the report as JSON")
    args = parser.parse_args(argv)

    try:
        if args.check:
            print(json.dumps(graded_prices.usage(), indent=2))
            return 0
        graded_prices.api_key()
    except graded_prices.MissingCredential as exc:
        print(f"cannot fetch: {exc}")
        return 2
    except graded_prices.ApiError as exc:
        print(f"cannot fetch: {exc}")
        return 1

    conn = db.connect(Path(args.db) if args.db else None)
    db.apply_migrations(conn)
    db.sync_sources(conn)

    if args.card:
        cards = [row for key in args.card if (row := card_row(conn, key))]
        missing = [key for key in args.card if not card_row(conn, key)]
        for key in missing:
            print(f"no card with key {key!r}")
    elif args.owned:
        cards = [
            dict(row)
            for row in conn.execute(OWNED, (f"-{max(1, args.days)} days", max(1, args.limit)))
        ]
        if not cards:
            print("no owned card is missing a recent sale read; nothing to spend")
    else:
        cards = [
            dict(row)
            for row in conn.execute(
                CANDIDATES, (args.min_price, f"-{max(1, args.days)} days", max(1, args.limit))
            )
        ]

    report = {"requests": 0, "stored": 0, "duplicates": 0, "cards": [], "errors": []}
    for index, card in enumerate(cards[: max(1, args.limit)]):
        query = graded_prices.query_for(card)
        try:
            payload = graded_prices.fetch(query, days=args.days)
        except graded_prices.ApiError as exc:
            report["errors"].append({"card_key": card["card_key"], "error": str(exc)})
            print(f"stopped: {exc}")
            break
        report["requests"] += 1
        sales, skipped = graded_prices.to_sales(card, payload)
        result = graded_prices.store(conn, sales, dry_run=args.dry_run)
        report["stored"] += result["stored"]
        report["duplicates"] += result["duplicates"]
        report["cards"].append(
            {
                "card_key": card["card_key"],
                "query": query,
                "found": len(payload.get("items") or []),
                "matched": len(sales),
                "stored": result["stored"],
                "duplicates": result["duplicates"],
                "skipped": len(skipped),
            }
        )
        print(
            f"{card['card_key']}: {len(payload.get('items') or []):3d} sold, "
            f"{len(sales):3d} matched, {result['stored']:3d} stored, "
            f"{len(skipped):3d} skipped"
        )
        if not args.no_pause and index + 1 < min(len(cards), args.limit):
            graded_prices.pause_between_requests()

    conn.close()
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(
            f"\n{report['requests']} request(s), {report['stored']} sale(s) stored, "
            f"{report['duplicates']} already held"
            + (" (dry run: nothing written)" if args.dry_run else "")
        )
    return 0 if not report["errors"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
