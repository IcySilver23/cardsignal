"""Back-test the buy screen: did its signals beat the market after fees?

    .venv/Scripts/python.exe scripts/buy_backtest.py
    .venv/Scripts/python.exe scripts/buy_backtest.py --json

The run rebuilds the screen at five quarterly snapshots from daily_bar, buys each screen
pass at the snapshot price, sells 90 days later after the sale fee and raw shipping, and
compares the signal group with the liquid baseline. It stores the result for
`/api/v1/buy` and the buy page; no network call is made.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from packages.common import db  # noqa: E402
from services.workers import buy_backtest  # noqa: E402


def print_report(result: dict) -> None:
    details = result["details"]
    print(f"test {result['test_version']} at {result['created_at']} | budget ${result['budget']:,.0f}")
    print(
        f"resolved signals {result['signal_rows']:,} | baseline {result['baseline_rows']:,} | "
        f"signal mean {result['signal_mean_net_return']:+.2f}% | "
        f"baseline mean {result['baseline_mean_net_return']:+.2f}% | "
        f"edge {result['edge_pct']:+.2f} pp" if result["edge_pct"] is not None else
        f"resolved signals {result['signal_rows']:,} | baseline {result['baseline_rows']:,}"
    )
    print("snapshot      signals  signal net  baseline net  edge pp  win  overlaps")
    for period in details["periods"]:
        signal = period["groups"]["signal"]
        baseline = period["groups"]["baseline"]
        peer = period["groups"]["screen_peer"]
        edge = (
            signal["mean_net_return"] - baseline["mean_net_return"]
            if signal["mean_net_return"] is not None
            and baseline["mean_net_return"] is not None
            else None
        )
        def fmt(value):
            return "     —" if value is None else f"{value:+6.2f}%"
        print(
            f"{period['snapshot']}  {signal['rows']:>7,}  {fmt(signal['mean_net_return']):>10}  "
            f"{fmt(baseline['mean_net_return']):>12}  "
            f"{(f'{edge:+7.2f}' if edge is not None else '      —')}  "
            f"{'yes' if period['win'] else ' no'}  "
            f"peers {peer['rows']:,} ({fmt(peer['mean_net_return']).strip()})"
        )
    print(f"gate: {'PASS' if result['passed'] else 'fail'} | " + result["reason"])
    print(f"({result['seconds']} s)")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="print the whole result as JSON")
    args = parser.parse_args()
    conn = db.connect()
    try:
        result = buy_backtest.run_buy_backtest_job(conn)
    finally:
        conn.close()
    if args.json:
        print(json.dumps(result, indent=2, default=str))
    else:
        print_report(result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
