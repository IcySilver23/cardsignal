"""Pick the PSA spec for a card, once, and store it.

PSA files some vintage cards without a collector number. Base Set Charizard is "Foil",
number 000, under "Pokemon Base Set Pack", and the printing lives in the variety:
"Unlimited-Thin Font-Charizard", "Unlimited-Thick Font-Charizard", "1st Edition-Charizard",
"Shadowless-Long Crimp-Charizard" and so on. Several of those fit one card, so a reader
that picked one would be guessing. You pick instead — here or on the card page — and the
pick is stored.

    .venv/Scripts/python.exe scripts/pick_card_spec.py --card pokemon:en:base1:4:holofoil
    .venv/Scripts/python.exe scripts/pick_card_spec.py --card pokemon:en:base1:4:holofoil --spec 9788413
    .venv/Scripts/python.exe scripts/pick_card_spec.py --list
    .venv/Scripts/python.exe scripts/pick_card_spec.py --card pokemon:en:base1:4:holofoil --clear

Listing costs one request. Storing a spec costs one request, because the id is read back
before it is saved: an id that does not answer is not stored. After that,
`scripts/import_card_pop.py` reads that spec by id and spends one request per card.
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from packages.common import db  # noqa: E402
from services.workers import card_pop  # noqa: E402

CARD = """
SELECT c.card_key, c.name, c.set_id, s.name AS set_name, c.local_id, c.variant
  FROM card c
  LEFT JOIN card_set s ON s.set_id = c.set_id AND s.lang = c.lang
 WHERE c.card_key = ?
"""

CHOSEN = """
SELECT cs.card_key, c.name, c.local_id, cs.spec_id, cs.label, cs.chosen_at
  FROM card_spec cs
  JOIN card c ON c.card_key = cs.card_key
 ORDER BY cs.chosen_at DESC
"""


def card_row(conn: sqlite3.Connection, key: str) -> dict[str, Any]:
    row = conn.execute(CARD, (key,)).fetchone()
    if row is None:
        raise SystemExit(f"no card with key {key}")
    return dict(row)


def list_candidates(card: dict[str, Any], key: str | None) -> list[dict[str, Any]]:
    print(f"PSA cards that could be {card['name']} {card['local_id']} ({card.get('set_name') or card['set_id']}):")
    print(f"  search: {card_pop.query_for(card)}")
    here, elsewhere = card_pop.candidates(card, key=key)
    if not here and not elsewhere:
        print("  PSA returned no card for that search")
        return []
    for index, candidate in enumerate(here, start=1):
        print(f"  {index:2}. spec {candidate.get('spec_id')}  {card_pop.label_for(candidate)}")
    if not here:
        print("  no candidate names this card's set")
    if elsewhere:
        print(f"  ({len(elsewhere)} other card{'s' if len(elsewhere) != 1 else ''} from other sets not shown)")
    print("Pick one with --spec <id>. Nothing is stored until you do.")
    return here


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--card", help="the card key to pick a spec for")
    parser.add_argument("--spec", help="the PSA spec id to store for that card")
    parser.add_argument("--list", action="store_true", help="show the specs you have chosen")
    parser.add_argument("--clear", action="store_true", help="forget the spec chosen for --card")
    parser.add_argument("--key", default=None, help="CompsAPI key; COMPSAPI_KEY or data/compsapi.key is used when absent")
    args = parser.parse_args()

    conn = db.connect()
    try:
        if args.list:
            rows = [dict(row) for row in conn.execute(CHOSEN)]
            if not rows:
                print("no spec chosen yet")
            for row in rows:
                print(f"{row['name']} {row['local_id']}: spec {row['spec_id']} · {row['label'] or 'no label'} · chosen {row['chosen_at']}")
            return 0

        if not args.card:
            parser.error("--card is required unless --list is given")
        card = card_row(conn, args.card)

        if args.clear:
            conn.execute("DELETE FROM card_spec WHERE card_key = ?", (args.card,))
            conn.commit()
            print(f"forgot the spec for {card['name']} {card['local_id']}")
            return 0

        if not args.spec:
            list_candidates(card, args.key)
            return 0

        # Read the spec back before storing it: an id that does not answer is not saved.
        payload = card_pop.fetch_spec(args.spec, key=args.key)
        if str(payload.get("spec_id") or "") != str(args.spec):
            raise SystemExit(f"spec {args.spec} answered as {payload.get('spec_id')!r}; nothing stored")
        label = " · ".join(
            part for part in (str(payload.get("set_name") or "").strip(), f"spec {args.spec}") if part
        )
        card_pop.store_spec(conn, args.card, str(args.spec), label)
        row = card_pop.from_spec(card, payload, label)
        print(f"stored spec {args.spec} for {card['name']} {card['local_id']} · {label}")
        print(f"  that spec: {row['ten_count']:,} of {row['graded_total']:,} graded are 10s ({row['rate'] * 100:.1f}%)")
        print("  run scripts/import_card_pop.py to store the rate")
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
