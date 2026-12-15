"""Fit the 90-day rise-or-sink direction model, back-test it, and store what it may publish.

    .venv/Scripts/python.exe scripts/forecast_backtest.py
    .venv/Scripts/python.exe scripts/forecast_backtest.py --json

The run builds one sample per card per snapshot from daily_bar, fits a logistic model
on a 70% card split, scores its rise and sink calls on the other 30% of cards against
the base rate, applies the gate, and stores the model, the back-test and any published
predictions. No network call is made; every number comes from the local archive.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from packages.common import db  # noqa: E402
from services.workers import forecast  # noqa: E402


def print_report(result: dict) -> None:
    print(f"model {result['model_version']} at {result['created_at']}")
    print(
        f"samples {result['samples']:,} (flat excluded {result['flat_excluded']:,}) | "
        f"train {result['train_rows']:,} rows / {result['train_cards']:,} cards | "
        f"test {result['test_rows']:,} rows / {result['test_cards']:,} cards"
    )
    print("scope   calls   cards   hit rate   base rate   lift       periods   gate")
    for scope in ("rise", "sink"):
        part = result["backtest"][scope]
        if not part["rows"]:
            print(f"{scope:<6} {0:>6} {0:>7}   no held-out cards were called this way")
            continue
        print(
            f"{scope:<6} {part['rows']:>6,} {part['cards']:>7,} "
            f"{part['hit_rate'] * 100:>8.1f}% {part['base_rate'] * 100:>9.1f}% "
            f"{part['lift_pp']:>+7.2f}pp {part['fold_wins']:>5}/{part['periods']}   "
            f"{'PASS' if part['passes'] else 'fail'}"
        )
    directions = result.get("by_direction") or {}
    if result["published_slices"]:
        print(
            f"published directions: {', '.join(result['published_slices'])} | "
            f"{result['cards_published']:,} cards called "
            f"({directions.get('rise', 0):,} rise, {directions.get('sink', 0):,} sink, "
            f"{directions.get('none', 0):,} no clear direction) of "
            f"{result['cards_eligible']:,} eligible"
        )
    else:
        print(
            f"no direction passed the gate | {result['cards_published']:,} cards published "
            f"of {result['cards_eligible']:,} eligible; every card page states what the card "
            "did and prints these back-test numbers"
        )
    print(f"({result['seconds']} s)")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="print the whole result as JSON")
    args = parser.parse_args()
    conn = db.connect()
    try:
        result = forecast.run_forecast_job(conn)
    finally:
        conn.close()
    if args.json:
        print(json.dumps(result, indent=2, default=str))
    else:
        print_report(result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
