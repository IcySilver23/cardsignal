"""Print one card's observation-grid indicators, arithmetic included.

    .venv/Scripts/python.exe scripts/signals.py --card pokemon:en:sv03.5:001:holofoil
    .venv/Scripts/python.exe scripts/signals.py --card KEY --card KEY2 --json

This is the roadmap's acceptance check for `packages/indicators`: every number is
printed with the prints it came from, so one card's signals can be recomputed by
hand from the same bars the chart draws. It reads the card's headline product — the
same product the home page and the card page quote — so the signals describe the
price a reader actually sees.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from packages.common import db  # noqa: E402
from packages.indicators import build_series, summarise  # noqa: E402
from services.api import queries  # noqa: E402

BARS = """
SELECT bar_date, agg_market, currency, n_observations, staleness_days, is_interpolated
  FROM daily_bar
 WHERE product_id = ? AND currency = 'USD'
 ORDER BY bar_date
"""


def card_signals(conn, card_key: str) -> dict:
    headline = queries.headline_prices(conn, [card_key]).get(card_key)
    if not headline:
        return {"card_key": card_key, "error": "no mapped product with a USD price"}
    product_id = headline["headline_product_id"]
    rows = list(conn.execute(BARS, (product_id,)))
    series = build_series(rows)
    card = conn.execute(
        "SELECT name, set_id, local_id, variant FROM card WHERE card_key = ?", (card_key,)
    ).fetchone()
    return {
        "card_key": card_key,
        "name": card["name"] if card else None,
        "set_id": card["set_id"] if card else None,
        "number": card["local_id"] if card else None,
        "variant": card["variant"] if card else None,
        "product_id": product_id,
        "price": headline["observed_price"],
        "signals": summarise(series),
    }


def _pct(value) -> str:
    return "—" if value is None else f"{value:+.1f}%"


def print_signals(payload: dict) -> None:
    if "error" in payload:
        print(f"{payload['card_key']}: {payload['error']}")
        return
    grid = payload["signals"]["grid"]
    print(f"{payload['card_key']}")
    print(f"  {payload['name']}  #{payload['number']}  {payload['variant']}")
    print(f"  product {payload['product_id']}  last {payload['price']:.2f} {grid['currency']}"
          f"  on {grid['last']}")
    print(f"  grid: {grid['n_points']} prints over {grid['n_calendar']} calendar days"
          f" | median gap {grid['median_gap_days']}d | max gap {grid['max_gap_days']}d"
          f" | first {grid['first']}")

    for key, label in (("change_30", "30 prints"), ("change_90", "90 prints"), ("change_180", "180 prints")):
        signal = payload["signals"][key]
        if signal["value"] is None:
            print(f"  change {label:10s} warming up - {signal.get('reason', '')}")
            continue
        print(f"  change {label:10s} {_pct(signal['value']):>8s}"
              f"   {signal['to']['value']:.2f} / {signal['from']['value']:.2f} - 1"
              f"   ({signal['from']['date']} -> {signal['to']['date']}, {signal['span_days']}d)")

    span = payload["signals"]["range_365"]
    if span["value"] is None:
        print(f"  range 365      warming up - {span.get('reason', '')}")
    else:
        print(f"  range 365      {span['value']:.2f} of the range   low {span['low']:.2f}"
              f" high {span['high']:.2f}   {_pct(span['distance_from_high'])} from the high")

    drawdown = payload["signals"]["drawdown_90"]
    if drawdown["value"] is None:
        print(f"  drawdown 90    warming up - {drawdown.get('reason', '')}")
    else:
        print(f"  drawdown 90    {_pct(drawdown['value']):>8s}   peak {drawdown['peak']['value']:.2f}"
              f" {drawdown['peak']['date']} -> trough {drawdown['trough']['value']:.2f}"
              f" {drawdown['trough']['date']}")

    signals = payload["signals"]
    def _num(signal, digits: int = 2, field: str = "value") -> str:
        value = signal.get(field)
        return "—" if value is None else f"{value:.{digits}f}"

    print(f"  sma 20 / 50    {_num(signals['sma_20'])} / {_num(signals['sma_50'])}"
          f"   ({signals['sma_20']['n_obs']} / {signals['sma_50']['n_obs']} prints)")
    print(f"  rsi 14         {_num(signals['rsi_14'], 1)}   ({signals['rsi_14']['n_obs']} prints)")
    print(f"  macd           {_num(signals['macd'], 3)}   signal {_num(signals['macd'], 3, 'signal')}"
          f"   ({signals['macd']['validity']})")
    bands20 = signals["bands_20"]
    print(f"  bands 20       {_num(bands20, 2, 'lower')} .. {_num(bands20, 2, 'upper')}"
          f"   position {_num(bands20, 1, 'position')}%")
    print(f"  vol per print  {_num(signals['volatility_30'], 1)}%")

    levels = payload["signals"]["levels"]
    for name, where in (("support", "below"), ("resistance", "above")):
        level = levels[name]
        if not level:
            print(f"  {name:14s} no level {where} the last print")
            continue
        noted = "" if level["status"] == "confirmed" else "  (weak: short or few touches)"
        print(f"  {name:14s} {level['price']:.2f}   {level['touches']} touches over"
              f" {level['span_days']}d, last {level['last_touch']}{noted}")

    density = payload["signals"]["prints_90d"]
    print(f"  prints 90d     {density['prints']} prints, {density['distinct_prices']} distinct"
          f" prices, median gap {density['median_gap_days']}d, max {density['max_gap_days']}d"
          f"{'  (irregular)' if density['irregular'] else ''}")
    print(f"  staleness      {payload['signals']['change_30']['staleness_days']}d since the last"
          f" changed print; every value above is display-only, not a score input")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--card", action="append", default=[], help="card key (repeatable)")
    parser.add_argument("--db", default="data/db/cardsignal.db")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    cards = args.card or ["pokemon:en:sv03.5:001:holofoil"]
    conn = db.connect(args.db, readonly=True)
    payloads = [card_signals(conn, key) for key in cards]
    if args.json:
        print(json.dumps(payloads, indent=2))
        return 0
    for index, payload in enumerate(payloads):
        if index:
            print()
        print_signals(payload)
    return 1 if any("error" in payload for payload in payloads) else 0


if __name__ == "__main__":
    raise SystemExit(main())
