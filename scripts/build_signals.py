"""Compute `card_signal` from `daily_bar`.

    .venv/Scripts/python.exe scripts/build_signals.py             # every mapped card
    .venv/Scripts/python.exe scripts/build_signals.py --limit 200 # a smoke run
    .venv/Scripts/python.exe scripts/build_signals.py --report    # what is stored now
    .venv/Scripts/python.exe scripts/build_signals.py --json

This is what the scheduler runs as `derive.card_signals` at 22:00Z, after the bars job
has written today's price. The table is replaced inside one transaction, so a failed
run leaves the previous night's rows intact.

Output is ASCII only: the Windows console is cp1252 and an em dash in a print statement
has crashed a report here before.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from packages.common import db  # noqa: E402
from services.workers.signals import derive_card_signals, signal_report  # noqa: E402


def print_report(conn) -> None:
    row = signal_report(conn)
    if not row or not row["cards"]:
        print("no card signals yet")
        return
    print(
        f"card_signal: {row['cards']:,} cards | with 90-print change {row['with_90']:,} | "
        f"with set context {row['with_set_context']:,}"
    )
    print(f"  asof {row['first_asof']} -> {row['last_asof']} | computed {row['computed_at']}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, default=None, help="cards to compute (smoke run)")
    parser.add_argument(
        "--force",
        action="store_true",
        help="allow --limit to replace a table that holds more rows than it computes",
    )
    parser.add_argument("--report", action="store_true", help="print what is stored, compute nothing")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--db", default=None)
    args = parser.parse_args(argv)

    conn = db.connect(args.db)
    db.apply_migrations(conn)

    if args.report:
        if args.json:
            print(json.dumps(signal_report(conn), indent=2))
        else:
            print_report(conn)
        return 0

    # The table is replaced, not upserted: a "smoke run" of 200 cards on a real
    # database would leave the site with 200 prices. Refuse unless told twice.
    stored = conn.execute("SELECT COUNT(*) FROM card_signal").fetchone()[0]
    if args.limit is not None and stored > args.limit and not args.force:
        print(
            f"refusing to replace {stored:,} stored rows with {args.limit:,}: "
            "--limit is for a scratch database. Add --force if that is what you mean."
        )
        conn.close()
        return 2

    result = derive_card_signals(conn, limit=args.limit)
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        print(
            f"wrote {result['cards_written']:,} of {result['cards_considered']:,} cards "
            f"in {result['seconds']}s ({result['cards_skipped']:,} had no print) | "
            f"set context on {result['with_set_context']:,}, "
            f"rarity context on {result['with_rarity_context']:,}"
        )
        print_report(conn)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
