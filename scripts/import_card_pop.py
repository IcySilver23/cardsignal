"""Read the PSA population of each card you own, through CompsAPI.

The collection page used the rate of the card's set, because that is the grain the free
published file comes in. A card's own rate is better: it is the share of that card's
graded copies that came back a 10. PSA publishes it per card and CompsAPI serves it with
a free key, so this script spends one request per card you own and stores the answer.

    .venv/Scripts/python.exe scripts/import_card_pop.py
    .venv/Scripts/python.exe scripts/import_card_pop.py --card pokemon:en:sv08:238:holofoil
    .venv/Scripts/python.exe scripts/import_card_pop.py --dry-run

The key is yours: put it in `COMPSAPI_KEY` (create one free at https://app.compsapi.com/).
The free plan is 100 requests a month, so `--limit` stops a run before it spends them all,
and a card whose answer does not name that card is refused and stores nothing.
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from packages.common import db  # noqa: E402
from services.workers import card_pop  # noqa: E402

OWNED = """
SELECT h.card_key, c.name, c.set_id, s.name AS set_name, c.local_id, c.variant
  FROM holding h
  JOIN card c ON c.card_key = h.card_key
  LEFT JOIN card_set s ON s.set_id = c.set_id AND s.lang = c.lang
 ORDER BY h.added_at DESC, c.name
"""

CHOSEN = "SELECT spec_id, label FROM card_spec WHERE card_key = ?"


ONE = """
SELECT c.card_key, c.name, c.set_id, s.name AS set_name, c.local_id, c.variant
  FROM card c
  LEFT JOIN card_set s ON s.set_id = c.set_id AND s.lang = c.lang
 WHERE c.card_key = ?
"""


def cards_to_read(conn: sqlite3.Connection, keys: list[str] | None = None) -> list[dict[str, Any]]:
    """The cards you own, or the ones named on the command line.

    A named card is read even when it is not in your collection: that is how a lookup is
    checked before a card is marked, and a rate read for a card you do not own is still
    that card's own rate.
    """
    if not keys:
        return [dict(row) for row in conn.execute(OWNED)]
    found: list[dict[str, Any]] = []
    for key in keys:
        row = conn.execute(ONE, (key,)).fetchone()
        if row is None:
            print(f"no card with key {key}")
            continue
        found.append(dict(row))
    return found


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--card", action="append", help="a card key to read; repeatable")
    parser.add_argument("--limit", type=int, default=100, help="most requests this run may spend")
    parser.add_argument("--pause", type=float, default=6.5, help="seconds between requests (free plan: 10 a minute)")
    parser.add_argument("--dry-run", action="store_true", help="fetch and check, write nothing")
    parser.add_argument("--key", default=None, help="CompsAPI key; COMPSAPI_KEY is used when absent")
    args = parser.parse_args()

    conn = db.connect()
    try:
        cards = cards_to_read(conn, args.card)
        if not cards:
            print("no cards to read: mark a card as yours first, or pass --card")
            return 0
        budget = max(0, min(args.limit, len(cards)))
        cards_word = "card" if len(cards) == 1 else "cards"
        requests_word = "request" if budget == 1 else "requests"
        print(f"{len(cards)} {cards_word} owned, {budget} {requests_word} this run")

        stored = refused = failed = 0
        for index, card in enumerate(cards[:budget]):
            if index:
                time.sleep(max(0.0, args.pause))
            # A spec the owner chose is read by id: no search, no match to make.
            chosen = conn.execute(CHOSEN, (card["card_key"],)).fetchone()
            try:
                if chosen is not None:
                    payload = card_pop.fetch_spec(chosen["spec_id"], key=args.key)
                    row = card_pop.from_spec(card, payload, chosen["label"])
                else:
                    payload = card_pop.fetch(card_pop.query_for(card), key=args.key)
                    row = card_pop.to_population(card, payload)
            except card_pop.MissingCredential as error:
                print(str(error))
                return 2
            except card_pop.Refusal as error:
                refused += 1
                print(f"refused  {card['name']} {card['local_id']}: {error}")
                continue
            except card_pop.ApiError as error:
                failed += 1
                print(f"failed   {card['name']} {card['local_id']}: {error}")
                continue

            line = (
                f"{card['name']} {card['local_id']} ({card.get('set_name') or card['set_id']}): "
                f"{row['rate'] * 100:.1f}% — {row['ten_count']:,} of {row['graded_total']:,} graded are 10s"
            )
            if args.dry_run:
                print(f"would store  {line}")
            else:
                card_pop.store_population(conn, row, db.utcnow()[:10])
                print(f"stored  {line}")
            stored += 1

        print(f"{stored} stored, {refused} refused, {failed} failed")
        if args.dry_run:
            print("dry run: nothing was written")
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
