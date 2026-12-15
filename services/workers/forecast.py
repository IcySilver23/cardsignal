"""forecast: predict whether a card's price will rise or sink over 90 days, and gate it.

The direction model keeps the same order of operations as the original rise-and-fall
back-test:

1. **Samples from history only.** Five snapshot dates (2025-09-01, 2025-12-01,
   2026-03-01, 2026-06-01, 2026-09-01) each read the bars up to that day and compute
   the market indicators the card page shows — 30- and 90-print change, position in the
   365-day range, 30-print volatility and prints in 90 days — plus stock-market and
   chart terms from the same prints: longer momentum, moving-average trend, RSI, MACD,
   Bollinger position, drawdown, distance to highs and lows, print gaps, relative
   strength against the market and set, market breadth and within-period ranks. The
   outcome is the card's own aggregate price 90 days later. Flat outcomes (exactly 0%)
   are neither a rise nor a sink and leave the fit and the test.
2. **Cards the model has not seen.** The split is by card: a hash of the card key puts
   70% of cards in training and 30% in the test set, so no card is in both.
3. **A direction model.** A logistic regression estimates the chance that the price is
   higher 90 days later from all 69 transformed features, their square terms and
   selected interactions. Market breadth and market median are clamped to the range
   seen in the fit rows. The chance of a rise becomes a call: `rise` at 60% or more,
   `sink` at 50% or less, and `none` between those lines.
4. **The gate.** Each direction publishes cards only when, on held-out cards, it has at
   least 250 calls, its hit rate is at least 1 percentage point above the base rate (the
   share of all held-out cards that moved that way over 90 days), and it beats the base
   rate in at least 4 of the 5 periods, with at least 25 calls in each period it wins.
   A direction that fails publishes nothing.

The model is refitted on every resolved non-flat outcome only after the gate was decided,
so the published coefficients never saw the test score used to accept them. Predictions
are applied to the latest `card_signal` rows, whose indicators come from the same
`packages.indicators` definitions as the historical features.
"""

from __future__ import annotations

import hashlib
import json
import math
import sqlite3
import time
from array import array
from bisect import bisect_left, bisect_right
from datetime import date
from statistics import median
from typing import Any

from packages.common import db
from packages.common.log import get_logger

log = get_logger(__name__)

JOB_NAME = "derive.forecast_backtest"
RUN_SOURCE = "internal"
MODEL_VERSION = "logistic-direction-90d-v4"

HORIZON_DAYS = 90
SNAPSHOT_DATES = ("2025-09-01", "2025-12-01", "2026-03-01", "2026-06-01", "2026-09-01")
STALE_DAYS = 14
MIN_PRINTS_90 = 10
MIN_PRICE = 1.0

# The source indicator names used by the card page and `card_signal`.
RAW_FEATURES = ("change_30", "change_90", "range_365", "vol_30", "prints_90", "price")
# The richer model adds stock-market and chart terms from the same daily prints:
# longer momentum, moving-average trend, RSI, MACD, Bollinger position, drawdown,
# distance to highs and lows, print gaps, and relative strength against the market and set.
FEATURES = (
    "change_30", "change_90", "range_365", "vol_30", "prints_90", "price", "accel",
    "range_365_sq", "vol_30_sq", "change_30_sq", "change_90_sq",
    "change_30_range", "change_90_range", "accel_vol",
    "change_60", "change_180", "ret_365d", "rel_change_90", "rel_set_90", "pct_change_90",
    "sma20_ratio", "sma50_ratio", "sma100_ratio", "ma_cross", "sma20_slope",
    "rsi_centered", "macd_line", "macd_hist", "boll_z", "drawdown_90",
    "up_share_30", "up_share_90", "changed_share_90",
    "high365_dist", "low365_dist", "high60_dist", "low60_dist",
    "high120_dist", "low120_dist",
    "slope30", "slope90", "r2_30", "r2_90",
    "vol_90", "vol_ratio", "prints_30", "prints_180", "median_gap", "max_gap", "stale_days",
    "market_breadth_90", "market_median_90",
    "sma50_range", "rsi_vol", "change180_vol", "slope90_r2", "change30_change90",
    "rel_c30", "pct_c30", "rel_c60", "pct_c60", "rel_vol30", "pct_vol30",
    "rel_rng", "pct_rng", "rel_prints", "pct_prints", "rel_sma50", "pct_sma50",
)
# Whole-market terms that only take five values in the training periods; clamp their
# standardised value to the range seen in the fit rows so a new market cannot swing the
# score beyond that range.
MARKET_RANGE_FEATURES = ("market_breadth_90", "market_median_90")
RIDGE_ALPHA = 10.0
CLIP = 5.0
TRAIN_BUCKETS = 7  # of 10 cards; the other 3 are the test cards

RISE_THRESHOLD = 0.60  # chance of a rise needed for a rise call
SINK_THRESHOLD = 0.50  # chance of a rise at or below this is a sink call

MIN_CALLS = 250  # held-out calls needed for a direction to pass
MIN_LIFT_PP = 1.0  # hit rate must beat the base rate by this many percentage points
MIN_FOLDS = 4  # of the 5 snapshot periods
MIN_FOLD_CALLS = 25  # calls a period needs before it can count as a win

BARS = """
SELECT product_id, bar_date, agg_market
  FROM daily_bar
 WHERE currency = 'USD'
   AND is_interpolated = 0
   AND agg_market IS NOT NULL
   AND bar_date >= ?
   AND bar_date <= ?
 ORDER BY bar_date
"""

CARD_PRODUCTS = """
SELECT cs.product_id, cs.card_key, c.set_id
  FROM card_signal cs
  JOIN card c ON c.card_key = cs.card_key
"""

LATEST_SIGNAL = """
SELECT MAX(cs.asof)
  FROM card_signal cs
  JOIN card c ON c.card_key = cs.card_key
 WHERE c.lang = 'en'
"""

CURRENT_SIGNALS = """
SELECT cs.card_key, cs.asof, cs.price, cs.change_30, cs.change_90, cs.range_365,
       cs.vol_30, cs.prints_90
  FROM card_signal cs
  JOIN card c ON c.card_key = cs.card_key
 WHERE c.lang = 'en'
"""

CARDS_EN = "SELECT COUNT(*) FROM card WHERE lang = 'en'"


def _ordinal(day: str) -> int:
    return date.fromisoformat(day).toordinal()


def _iso(ordinal: int) -> str:
    return date.fromordinal(ordinal).isoformat()


def _ema(vals: list[float], period: int) -> float:
    alpha = 2 / (period + 1)
    value = sum(vals[:period]) / period
    for x in vals[period:]:
        value = alpha * x + (1 - alpha) * value
    return value


def _rsi(vals: list[float], period: int = 14) -> float:
    minimum = period * 2
    used = vals[-minimum:]
    deltas = [b - a for a, b in zip(used, used[1:])]
    gains = [max(d, 0.0) for d in deltas]
    losses = [max(-d, 0.0) for d in deltas]
    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period
    for gain, loss in zip(gains[period:], losses[period:]):
        avg_gain = (avg_gain * (period - 1) + gain) / period
        avg_loss = (avg_loss * (period - 1) + loss) / period
    if avg_loss == 0:
        return 100.0 if avg_gain > 0 else 50.0
    return 100 - 100 / (1 + avg_gain / avg_loss)


def _trend(vals: list[float], k: int) -> tuple[float, float]:
    """Linear trend of log price over the last k prints: total move % and R^2."""
    used = vals[-k:]
    ys = [math.log(max(v, 1e-9)) for v in used]
    n = len(ys)
    xs = list(range(n))
    mean_x = (n - 1) / 2
    mean_y = sum(ys) / n
    var_x = sum((x - mean_x) ** 2 for x in xs)
    cov = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys))
    var_y = sum((y - mean_y) ** 2 for y in ys)
    slope = cov / var_x if var_x else 0.0
    r2 = (cov * cov) / (var_x * var_y) if var_x and var_y > 1e-18 else 0.0
    return round(slope * k * 100, 2), round(min(1.0, max(0.0, r2)), 3)


def _rich_features(
    days: array, values: array, last_ord: int, last_price: float, set_id: str, stale_days: int
) -> dict[str, Any] | None:
    """Market-movement and chart features from one card's own prints at a snapshot."""
    n = len(days)
    if n < 91 or values[-91] <= 0 or values[-31] <= 0 or last_price <= 0:
        return None
    vals = list(values)
    change_30 = (last_price / vals[-31] - 1) * 100
    change_90 = (last_price / vals[-91] - 1) * 100
    tail = vals[-31:]
    returns = [math.log(b / a) for a, b in zip(tail, tail[1:]) if a > 0 and b > 0]
    if len(returns) < 2:
        return None
    mean = sum(returns) / len(returns)
    sd = math.sqrt(sum((x - mean) ** 2 for x in returns) / (len(returns) - 1))
    vol_30 = sd * 100

    start = bisect_left(days, last_ord - 365)
    window = vals[start:]
    if len(window) < 12:
        return None
    low, high = min(window), max(window)
    if high <= low:
        return None
    range_365 = (last_price - low) / (high - low)

    prints_90 = n - bisect_left(days, last_ord - 90)
    prints_30 = n - bisect_left(days, last_ord - 30)
    prints_180 = n - bisect_left(days, last_ord - 180)

    def ret(k: int) -> float | None:
        if n <= k or vals[-1 - k] <= 0:
            return None
        return round((last_price / vals[-1 - k] - 1) * 100, 2)

    part_90 = vals[-91:]
    returns_90 = [
        math.log(b / a) for a, b in zip(part_90, part_90[1:]) if a > 0 and b > 0
    ]
    if len(returns_90) >= 2:
        mean_90 = sum(returns_90) / len(returns_90)
        sd_90 = math.sqrt(
            sum((x - mean_90) ** 2 for x in returns_90) / (len(returns_90) - 1)
        )
        vol_90 = round(sd_90 * 100, 2)
    else:
        vol_90 = None
    sma20 = sum(vals[-20:]) / 20
    sma50 = sum(vals[-50:]) / 50
    sma100 = sum(vals[-100:]) / 100 if n >= 100 else sma50
    sma_ratio20 = (last_price / sma20 - 1) * 100
    sma_ratio50 = (last_price / sma50 - 1) * 100
    sma_ratio100 = (last_price / sma100 - 1) * 100
    ma_cross = (sma20 / sma50 - 1) * 100
    sma20_prev = sum(vals[-40:-20]) / 20
    sma20_slope = (sma20 / sma20_prev - 1) * 100

    rsi14 = _rsi(vals, 14)
    rsi_centered = (rsi14 - 50) / 50

    mv = vals[-min(n, 160):]
    af, aslow = 2 / 13, 2 / 27
    fast = sum(mv[:12]) / 12
    slow = sum(mv[:26]) / 26
    line: list[float] = []
    for idx in range(11, len(mv)):
        fast = af * mv[idx] + (1 - af) * fast
        if idx >= 25:
            slow = aslow * mv[idx] + (1 - aslow) * slow
            line.append(fast - slow)
    macd_signal = _ema(line, 9)
    macd_line = (line[-1] / last_price) * 100
    macd_hist = ((line[-1] - macd_signal) / last_price) * 100

    bmean = sum(vals[-20:]) / 20
    bstd = math.sqrt(sum((v - bmean) ** 2 for v in vals[-20:]) / 20)
    boll_z = (last_price - bmean) / bstd if bstd > 1e-12 else 0.0

    peak = vals[-90]
    worst = 0.0
    for v in vals[-90:]:
        if v > peak:
            peak = v
        elif peak > 0:
            worst = min(worst, v / peak - 1)
    drawdown_90 = worst * 100

    window30 = vals[-31:]
    r30 = [b / a - 1 for a, b in zip(window30, window30[1:]) if a > 0]
    up_share_30 = sum(1 for r in r30 if r > 0) / len(r30) if r30 else 0.5
    window90 = vals[-91:]
    r90 = [b / a - 1 for a, b in zip(window90, window90[1:]) if a > 0]
    up_share_90 = sum(1 for r in r90 if r > 0) / len(r90) if r90 else 0.5
    changed_share_90 = sum(1 for r in r90 if r != 0) / len(r90) if r90 else 0.0

    last90_days = days[bisect_left(days, last_ord - 90):]
    gaps = [b - a for a, b in zip(last90_days, last90_days[1:])]
    median_gap = float(median(gaps)) if gaps else 0.0
    max_gap = float(max(gaps)) if gaps else 0.0

    high60, low60 = max(vals[-60:]), min(vals[-60:])
    high120 = max(vals[-120:]) if n >= 120 else max(vals)
    low120 = min(vals[-120:]) if n >= 120 else min(vals)
    ret_365_days = (last_price / window[0] - 1) * 100 if window[0] > 0 else 0.0
    slope30, r2_30 = _trend(vals, 30)
    slope90, r2_90 = _trend(vals, 90)

    return {
        "set_id": set_id,
        "start_price": last_price,
        "change_30": round(change_30, 2),
        "change_60": ret(60) or 0.0,
        "change_90": round(change_90, 2),
        "change_180": ret(180) or 0.0,
        "ret_365d": round(ret_365_days, 2),
        "range_365": round(range_365, 3),
        "vol_30": round(vol_30, 2),
        "vol_90": vol_90 or round(vol_30, 2),
        "prints_90": prints_90,
        "prints_30": prints_30,
        "prints_180": prints_180,
        "sma_ratio20": round(sma_ratio20, 2),
        "sma_ratio50": round(sma_ratio50, 2),
        "sma_ratio100": round(sma_ratio100, 2),
        "ma_cross": round(ma_cross, 2),
        "sma20_slope": round(sma20_slope, 2),
        "rsi_centered": round(rsi_centered, 3),
        "macd_line": round(macd_line, 3),
        "macd_hist": round(macd_hist, 3),
        "boll_z": round(max(-6.0, min(6.0, boll_z)), 3),
        "drawdown_90": round(drawdown_90, 2),
        "up_share_30": round(up_share_30, 3),
        "up_share_90": round(up_share_90, 3),
        "changed_share_90": round(changed_share_90, 3),
        "median_gap": median_gap,
        "max_gap": max_gap,
        "high365_dist": round((last_price / high - 1) * 100, 2),
        "low365_dist": round((last_price / low - 1) * 100, 2),
        "high60_dist": round((last_price / high60 - 1) * 100, 2),
        "low60_dist": round((last_price / low60 - 1) * 100, 2),
        "high120_dist": round((last_price / high120 - 1) * 100, 2),
        "low120_dist": round((last_price / low120 - 1) * 100, 2),
        "slope30": slope30,
        "slope90": slope90,
        "r2_30": r2_30,
        "r2_90": r2_90,
        "stale_days": stale_days,
    }


def add_cross_section(rows: list[dict[str, Any]]) -> None:
    """Relative-strength and market-breadth terms computed across all cards at one time."""
    if not rows:
        return
    c90 = sorted(float(row["change_90"]) for row in rows)
    mid = median(c90)
    breadth = sum(1 for value in c90 if value > 0) / len(c90)
    sets: dict[str, list[float]] = {}
    for row in rows:
        sets.setdefault(str(row.get("set_id") or ""), []).append(float(row["change_90"]))
    set_med = {
        sid: median(vals) if len(vals) >= 5 else mid for sid, vals in sets.items()
    }
    for row in rows:
        value90 = float(row["change_90"])
        row["rel_change_90"] = round(value90 - mid, 2)
        row["pct_change_90"] = round(bisect_right(c90, value90) / len(c90), 4)
        row["rel_set_90"] = round(value90 - set_med.get(str(row.get("set_id") or ""), mid), 2)
        row["market_breadth_90"] = round(breadth, 4)
        row["market_median_90"] = round(mid, 2)


def add_rank_features(rows: list[dict[str, Any]]) -> None:
    """Within-period rank and spread terms for shorter momentum, risk and liquidity."""
    groups: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        groups.setdefault(str(row.get("snapshot") or ""), []).append(row)
    specs = (
        ("c30", "change_30", True),
        ("c60", "change_60", True),
        ("vol30", "vol_30", False),
        ("rng", "range_365", False),
        ("prints", "prints_90", False),
        ("sma50", "sma_ratio50", True),
    )
    for group in groups.values():
        for short, field, use_asinh in specs:
            vals = sorted(float(row[field]) for row in group)
            mid = median(vals)
            for row in group:
                value = float(row[field])
                rel = value - mid
                row[f"rel_{short}"] = (
                    math.asinh(rel / 10.0)
                    if use_asinh
                    else math.copysign(math.log1p(abs(rel)), rel)
                )
                row[f"pct_{short}"] = bisect_right(vals, value) / len(vals) if vals else 0.5


def build_samples(
    conn: sqlite3.Connection,
    *,
    snapshots: tuple[str, ...] = SNAPSHOT_DATES,
    horizon_days: int = HORIZON_DAYS,
    staleness_days: int = STALE_DAYS,
    min_prints: int = MIN_PRINTS_90,
    min_price: float = MIN_PRICE,
    current_asof: str | None = None,
) -> dict[str, Any]:
    """One rich sample per card per snapshot whose 90-day outcome resolved.

    A sample is kept only when the snapshot had a price observed within
    `staleness_days`, the price was at least `min_price`, all features existed and the
    card printed at least `min_prints` times in the last 90 days. The outcome is the
    last observed price at or before snapshot + `horizon_days`, and the sample is kept
    only when that price was itself observed within `staleness_days` of the horizon.
    `current_asof` also captures raw rich features at the newest stored signal date.
    """
    card_by_product = {
        str(row["product_id"]): (str(row["card_key"]), str(row["set_id"] or ""))
        for row in conn.execute(CARD_PRODUCTS)
    }
    snapshot_ords = {_ordinal(s): s for s in snapshots}
    resolve_ords = {_ordinal(s) + horizon_days: s for s in snapshots}
    current_ord = _ordinal(current_asof) if current_asof else None
    needed = [(_ordinal(s) + horizon_days) for s in snapshots]
    if current_ord is not None:
        needed.append(current_ord)
    last_needed = max(needed, default=0)
    first_bar = conn.execute("SELECT MIN(bar_date) FROM daily_bar").fetchone()[0]
    result: dict[str, Any] = {
        "samples": [],
        "snapshots": {s: 0 for s in snapshots},
        "resolved": {s: 0 for s in snapshots},
        "first_bar": first_bar,
        "last_bar": None,
        "current": {},
    }
    if not first_bar or not card_by_product:
        return result

    days: dict[str, array] = {}
    values: dict[str, array] = {}
    pending: dict[str, list[dict[str, Any]]] = {s: [] for s in snapshots}
    samples: list[dict[str, Any]] = []
    event_ords = sorted(
        set(snapshot_ords) | set(resolve_ords) | ({current_ord} if current_ord is not None else set())
    )
    next_event = 0
    last_day: str | None = None

    def capture(ordinal: int, *, with_cross: bool) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for product_id, day_ord in days.items():
            info = card_by_product.get(product_id)
            if info is None:
                continue
            card_key, set_id = info
            values_ = values[product_id]
            last_ord = day_ord[-1]
            if ordinal - last_ord > staleness_days:
                continue
            price = values_[-1]
            if price < min_price:
                continue
            feats = _rich_features(day_ord, values_, last_ord, price, set_id, ordinal - last_ord)
            if feats is None or int(feats["prints_90"]) < min_prints:
                continue
            feats["card_key"] = card_key
            feats["product_id"] = product_id
            feats["_last_ord"] = last_ord
            rows.append(feats)
        if with_cross:
            add_cross_section(rows)
        return rows

    def handle(ordinal: int) -> None:
        nonlocal next_event
        while next_event < len(event_ords) and event_ords[next_event] == ordinal:
            if ordinal in snapshot_ords:
                snap = snapshot_ords[ordinal]
                rows = capture(ordinal, with_cross=True)
                pending[snap] = rows
                result["snapshots"][snap] = len(rows)
            if ordinal in resolve_ords:
                snap = resolve_ords[ordinal]
                resolved = 0
                for feats in pending[snap]:
                    product_id = feats["product_id"]
                    day_ord = days[product_id]
                    values_ = values[product_id]
                    future_ord = day_ord[-1]
                    if ordinal - future_ord > staleness_days:
                        continue
                    future_price = values_[-1]
                    price = float(feats["start_price"])
                    if price <= 0 or future_price <= 0:
                        continue
                    outcome = round((future_price / price - 1) * 100, 2)
                    sample = dict(feats)
                    start_ord = sample.pop("_last_ord")
                    sample["snapshot"] = snap
                    sample["start_date"] = _iso(start_ord)
                    sample["end_date"] = _iso(future_ord)
                    sample["end_price"] = future_price
                    sample["outcome"] = outcome
                    samples.append(sample)
                    resolved += 1
                pending[snap] = []
                result["resolved"][snap] = resolved
            if current_ord is not None and ordinal == current_ord:
                result["current"] = {
                    row["card_key"]: {
                        key: value
                        for key, value in row.items()
                        if key not in ("product_id", "_last_ord")
                    }
                    for row in capture(ordinal, with_cross=False)
                }
            next_event += 1

    current_day = None
    for product_id, day, value in conn.execute(
        BARS, (first_bar, _iso(last_needed))
    ):
        if day != current_day:
            # Every event before this day is now fully determined: all bars up to it
            # have been read. Events on this day wait until its bars are in.
            current_ord_day = _ordinal(day)
            while next_event < len(event_ords) and event_ords[next_event] < current_ord_day:
                handle(event_ords[next_event])
            current_day = day
        last_day = day
        if value is None:
            continue
        if str(product_id) not in card_by_product:
            continue
        product = str(product_id)
        day_ord = _ordinal(day)
        d = days.get(product)
        if d is None:
            d = array("i")
            w = array("d")
            days[product] = d
            values[product] = w
        else:
            w = values[product]
            if d[-1] == day_ord:
                # One bar per product per day is the table's key; keep the first value.
                continue
        d.append(day_ord)
        w.append(float(value))

    # Events near or after the last bar still resolve when their last print is within
    # the staleness limit; the handle function applies that check per card.
    while next_event < len(event_ords) and event_ords[next_event] <= last_needed:
        handle(event_ords[next_event])

    add_rank_features(samples)
    result["samples"] = samples
    result["last_bar"] = last_day
    return result


# ── the model ───────────────────────────────────────────────────────────────


def _solve(matrix: list[list[float]], vector: list[float]) -> list[float]:
    """Solve a small dense linear system by Gaussian elimination with pivoting."""
    n = len(vector)
    work = [row[:] + [vector[index]] for index, row in enumerate(matrix)]
    for col in range(n):
        pivot = max(range(col, n), key=lambda row: abs(work[row][col]))
        work[col], work[pivot] = work[pivot], work[col]
        size = work[col][col]
        if abs(size) < 1e-12:
            raise ValueError("singular normal equations")
        for row in range(n):
            if row == col:
                continue
            factor = work[row][col] / size
            if factor:
                for k in range(col, n + 1):
                    work[row][k] -= factor * work[col][k]
    return [work[index][n] / work[index][index] for index in range(n)]


def feature_values(row: dict[str, Any]) -> list[float]:
    """The model inputs from one rich feature row.

    Returns, ratios and spreads are compressed with asinh or log1p so one extreme print
    cannot dominate. Squared terms and interactions let the fit bend at the edges of a
    run. Both the historical sample and the current snapshot go through this function.
    """
    price = row.get("price")
    if price is None:
        price = row.get("start_price")
    c30 = math.asinh(float(row["change_30"]) / 10.0)
    c90 = math.asinh(float(row["change_90"]) / 10.0)
    rng = float(row["range_365"])
    vol = math.log1p(max(0.0, float(row["vol_30"])))
    prints = math.log(max(1.0, float(row["prints_90"])))
    log_price = math.log(max(0.01, float(price)))
    accel = math.asinh((float(row["change_30"]) - float(row["change_90"])) / 10.0)
    c60 = math.asinh(float(row["change_60"]) / 10.0)
    c180 = math.asinh(float(row["change_180"]) / 10.0)
    c365 = math.asinh(float(row["ret_365d"]) / 10.0)
    rel90 = math.asinh(float(row["rel_change_90"]) / 10.0)
    relset = math.asinh(float(row["rel_set_90"]) / 10.0)
    sma20 = math.asinh(float(row["sma_ratio20"]) / 10.0)
    sma50 = math.asinh(float(row["sma_ratio50"]) / 10.0)
    sma100 = math.asinh(float(row["sma_ratio100"]) / 10.0)
    macross = math.asinh(float(row["ma_cross"]) / 10.0)
    sma20slope = math.asinh(float(row["sma20_slope"]) / 10.0)
    rsi = float(row["rsi_centered"])
    drawdown = math.asinh(float(row["drawdown_90"]) / 10.0)
    high365 = math.asinh(float(row["high365_dist"]) / 10.0)
    low365 = math.asinh(float(row["low365_dist"]) / 10.0)
    high60 = math.asinh(float(row["high60_dist"]) / 10.0)
    low60 = math.asinh(float(row["low60_dist"]) / 10.0)
    high120 = math.asinh(float(row["high120_dist"]) / 10.0)
    low120 = math.asinh(float(row["low120_dist"]) / 10.0)
    vol90 = math.log1p(max(0.0, float(row["vol_90"])))
    vol_ratio = math.log(
        (max(0.0, float(row["vol_30"])) + 0.05) / (max(0.0, float(row["vol_90"])) + 0.05)
    )
    prints30 = math.log(max(1.0, float(row["prints_30"])))
    prints180 = math.log(max(1.0, float(row["prints_180"])))
    gap_med = math.log1p(max(0.0, float(row["median_gap"])))
    gap_max = math.log1p(max(0.0, float(row["max_gap"])))
    breadth = float(row["market_breadth_90"])
    market_med = math.asinh(float(row["market_median_90"]) / 10.0)
    slope90 = float(row["slope90"])
    r2_90 = float(row["r2_90"])
    return [
        c30, c90, rng, vol, prints, log_price, accel,
        rng * rng, vol * vol, c30 * c30, c90 * c90,
        c30 * rng, c90 * rng, accel * vol,
        c60, c180, c365, rel90, relset, float(row["pct_change_90"]),
        sma20, sma50, sma100, macross, sma20slope,
        rsi, float(row["macd_line"]), float(row["macd_hist"]), float(row["boll_z"]), drawdown,
        float(row["up_share_30"]), float(row["up_share_90"]), float(row["changed_share_90"]),
        high365, low365, high60, low60, high120, low120,
        float(row["slope30"]), slope90, float(row["r2_30"]), r2_90,
        vol90, vol_ratio, prints30, prints180, gap_med, gap_max, float(row["stale_days"]),
        breadth, market_med,
        sma50 * rng, rsi * vol, c180 * vol, slope90 * r2_90, c30 * c90,
        float(row["rel_c30"]), float(row["pct_c30"]), float(row["rel_c60"]), float(row["pct_c60"]),
        float(row["rel_vol30"]), float(row["pct_vol30"]), float(row["rel_rng"]), float(row["pct_rng"]),
        float(row["rel_prints"]), float(row["pct_prints"]), float(row["rel_sma50"]),
        float(row["pct_sma50"]),
    ]


def fit_logistic(rows: list[dict[str, Any]], alpha: float = RIDGE_ALPHA) -> dict[str, Any]:
    """Logistic regression on 'the price is higher 90 days later', fitted by Newton steps.

    Features are standardised on the fit rows and clipped at `CLIP` standard deviations.
    The market breadth and median terms also store the fit rows' standardised range for
    clamping at prediction time. The intercept is not penalised; every weight is shrunk
    toward zero by `alpha`.
    """
    if not rows:
        raise ValueError("no samples to fit")
    feats = [feature_values(row) for row in rows]
    ys = [1.0 if float(row["outcome"]) > 0 else 0.0 for row in rows]
    count = len(feats)
    width = len(FEATURES)
    means = [sum(feature[j] for feature in feats) / count for j in range(width)]
    scales: list[float] = []
    for j in range(width):
        variance = sum((feature[j] - means[j]) ** 2 for feature in feats) / count
        scales.append(math.sqrt(variance) or 1.0)
    design = [
        [1.0] + [
            max(-CLIP, min(CLIP, (feature[j] - means[j]) / scales[j]))
            for j in range(width)
        ]
        for feature in feats
    ]
    weights = [0.0] * (width + 1)
    for _ in range(12):
        gradient = [0.0] * (width + 1)
        hessian = [[0.0] * (width + 1) for _ in range(width + 1)]
        for z, y in zip(design, ys):
            eta = max(-30.0, min(30.0, sum(weights[j] * z[j] for j in range(width + 1))))
            prob = 1.0 / (1.0 + math.exp(-eta))
            diff = prob - y
            curvature = prob * (1.0 - prob)
            for j in range(width + 1):
                gradient[j] += diff * z[j]
                if curvature > 1e-9:
                    for k in range(j + 1):
                        hessian[j][k] += curvature * z[j] * z[k]
        for j in range(width + 1):
            for k in range(j):
                hessian[k][j] = hessian[j][k]
        for j in range(1, width + 1):
            gradient[j] += alpha * weights[j]
            hessian[j][j] += alpha
        hessian[0][0] += 1e-6
        step = _solve(hessian, gradient)
        weights = [weights[j] - step[j] for j in range(width + 1)]
        if max(abs(value) for value in step) < 1e-7:
            break
    ranges: dict[str, list[float]] = {}
    for name in MARKET_RANGE_FEATURES:
        index = FEATURES.index(name)
        mean = means[index]
        scale = scales[index]
        standardized = [(feature[index] - mean) / scale for feature in feats]
        ranges[name] = [min(standardized), max(standardized)]
    return {
        "intercept": weights[0],
        "weights": {name: weights[index + 1] for index, name in enumerate(FEATURES)},
        "means": {name: means[index] for index, name in enumerate(FEATURES)},
        "scales": {name: scales[index] for index, name in enumerate(FEATURES)},
        "ranges": ranges,
        "alpha": alpha,
        "clip": CLIP,
        "link": "logit",
    }


def predict_probability(model: dict[str, Any], row: dict[str, Any]) -> float:
    """The fitted chance that the price is higher over the horizon, 0 to 1."""
    values = feature_values(row)
    clip = float(model.get("clip", CLIP))
    ranges = model.get("ranges") or {}
    z = float(model["intercept"])
    for index, name in enumerate(FEATURES):
        standard = (values[index] - float(model["means"][name])) / float(model["scales"][name])
        bound = ranges.get(name)
        if bound is not None:
            low, high = float(bound[0]), float(bound[1])
            standard = max(low, min(high, standard))
        z += float(model["weights"][name]) * max(-clip, min(clip, standard))
    z = max(-30.0, min(30.0, z))
    return 1.0 / (1.0 + math.exp(-z))


def call_direction(probability: float) -> str:
    """Rise at 60% or more, sink at 50% or less, and no clear direction in between."""
    if probability >= RISE_THRESHOLD:
        return "rise"
    if probability <= SINK_THRESHOLD:
        return "sink"
    return "none"


def card_is_train(card_key: str) -> bool:
    """Deterministic card-level split: the same card is always on the same side."""
    bucket = int(hashlib.sha1(card_key.encode("utf-8")).hexdigest()[:8], 16) % 10
    return bucket < TRAIN_BUCKETS


def split_samples(
    samples: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    train = [row for row in samples if card_is_train(str(row["card_key"]))]
    test = [row for row in samples if not card_is_train(str(row["card_key"]))]
    return train, test


def _hit(row: dict[str, Any], scope: str) -> bool:
    outcome = float(row["outcome"])
    return outcome > 0 if scope == "rise" else outcome < 0


def _base_rate(rows: list[dict[str, Any]], scope: str) -> float:
    if not rows:
        return 0.0
    return sum(1 for row in rows if _hit(row, scope)) / len(rows)


def evaluate(
    train: list[dict[str, Any]],
    test: list[dict[str, Any]],
    model: dict[str, Any],
    snapshots: tuple[str, ...] = SNAPSHOT_DATES,
) -> dict[str, Any]:
    """The out-of-sample back-test of each direction, overall and per snapshot period.

    A direction passes the gate when it has at least `MIN_CALLS` held-out calls, its hit
    rate is at least `MIN_LIFT_PP` percentage points above the base rate — the share of
    all held-out cards that moved that way over 90 days — and it beats that period's base
    rate in at least `MIN_FOLDS` periods, with at least `MIN_FOLD_CALLS` calls in each
    period it wins.
    """
    probabilities = [predict_probability(model, row) for row in test]
    calls = [call_direction(probability) for probability in probabilities]
    scopes: dict[str, Any] = {}
    table_rows: list[tuple] = []
    for scope in ("rise", "sink"):
        indices = [index for index, call in enumerate(calls) if call == scope]
        called = [test[index] for index in indices]
        base_rate = _base_rate(test, scope)
        if not called:
            scopes[scope] = {
                "rows": 0, "cards": 0, "hit_rate": None, "base_rate": round(base_rate, 4),
                "lift_pp": None, "fold_wins": 0, "periods": len(snapshots), "passes": False,
            }
            continue
        hit_rate = sum(1 for row in called if _hit(row, scope)) / len(called)
        lift_pp = (hit_rate - base_rate) * 100
        fold_rows: list[tuple] = []
        fold_wins = 0
        for snap in snapshots:
            part_indices = [index for index in indices if test[index]["snapshot"] == snap]
            if not part_indices:
                continue
            part = [test[index] for index in part_indices]
            period_rows = [row for row in test if row["snapshot"] == snap]
            fold_base = _base_rate(period_rows, scope)
            fold_hit = sum(1 for row in part if _hit(row, scope)) / len(part)
            if len(part) >= MIN_FOLD_CALLS and fold_hit > fold_base:
                fold_wins += 1
            fold_rows.append(
                (
                    scope, snap, len(part), len({str(row["card_key"]) for row in part}),
                    round(fold_hit, 4), round(fold_base, 4),
                    round((fold_hit - fold_base) * 100, 2),
                )
            )
        passes = (
            len(called) >= MIN_CALLS
            and lift_pp >= MIN_LIFT_PP
            and fold_wins >= MIN_FOLDS
        )
        scopes[scope] = {
            "rows": len(called),
            "cards": len({str(row["card_key"]) for row in called}),
            "hit_rate": round(hit_rate, 4),
            "base_rate": round(base_rate, 4),
            "lift_pp": round(lift_pp, 2),
            "fold_wins": fold_wins,
            "periods": len(snapshots),
            "passes": passes,
        }
        table_rows.append(
            (
                scope, "all", len(called), scopes[scope]["cards"],
                round(hit_rate, 4), round(base_rate, 4), round(lift_pp, 2),
            )
        )
        table_rows.extend(fold_rows)
    published = [scope for scope in ("rise", "sink") if scopes[scope]["passes"]]
    return {"scopes": scopes, "rows": table_rows, "published_slices": published}


# ── applying the model to today's cards ─────────────────────────────────────


def current_predictions(
    conn: sqlite3.Connection,
    model: dict[str, Any],
    published_slices: list[str],
    *,
    current_features: dict[str, dict[str, Any]] | None = None,
    staleness_days: int = STALE_DAYS,
    min_prints: int = MIN_PRINTS_90,
    min_price: float = MIN_PRICE,
    model_version: str = MODEL_VERSION,
    computed_at: str | None = None,
) -> dict[str, Any]:
    """Apply the refitted model to today's `card_signal` rows, keeping eligible cards.

    `current_features` is the raw rich feature row for each card captured from its
    prints at the newest signal date. A card below the price floor, without enough
    prints, with a stale last print or missing a feature is counted in `excluded` and
    never gets a row. The cross-sectional terms are computed over the eligible cards
    together, exactly as the historical snapshots did.
    """
    stamp = computed_at or db.utcnow()
    rows = [dict(row) for row in conn.execute(CURRENT_SIGNALS)]
    data_asof = max((str(row["asof"]) for row in rows if row["asof"]), default=None)
    cutoff = (
        date.fromordinal(_ordinal(data_asof) - staleness_days).isoformat()
        if data_asof
        else None
    )
    total_cards = int(conn.execute(CARDS_EN).fetchone()[0])
    excluded = {
        "no_signal": max(0, total_cards - len(rows)),
        "missing_feature": 0,
        "too_few_prints": 0,
        "below_price_floor": 0,
        "stale": 0,
    }
    features_by_card = current_features or {}
    pending: list[tuple[dict[str, Any], dict[str, Any]]] = []
    for row in rows:
        missing = any(row[name] is None for name in RAW_FEATURES if name != "price")
        if missing:
            excluded["missing_feature"] += 1
            continue
        if int(row["prints_90"]) < min_prints:
            excluded["too_few_prints"] += 1
            continue
        if row["price"] is None or float(row["price"]) < min_price:
            excluded["below_price_floor"] += 1
            continue
        if cutoff is not None and (not row["asof"] or str(row["asof"]) < cutoff):
            excluded["stale"] += 1
            continue
        raw = features_by_card.get(str(row["card_key"]))
        if raw is None:
            excluded["missing_feature"] += 1
            continue
        pending.append((row, dict(raw)))
    add_cross_section([raw for _, raw in pending])
    add_rank_features([raw for _, raw in pending])
    eligible = len(pending)
    directions = {"rise": 0, "sink": 0, "none": 0}
    forecasts: list[tuple] = []
    published = 0
    for row, raw in pending:
        probability = predict_probability(model, raw)
        direction = call_direction(probability)
        directions[direction] += 1
        rounded = round(probability, 4)
        keep = direction == "none" if published_slices else False
        if direction in ("rise", "sink"):
            keep = direction in published_slices
            if keep:
                published += 1
        if keep:
            forecasts.append(
                (
                    row["card_key"], model_version, row["asof"], float(row["price"]),
                    rounded, direction, stamp,
                )
            )
    return {
        "forecasts": forecasts,
        "data_asof": data_asof,
        "cards_total": total_cards,
        "eligible": eligible,
        "by_direction": directions,
        "excluded": excluded,
        "published": published,
        "stored": len(forecasts),
    }


# ── the run ─────────────────────────────────────────────────────────────────


def attach_previous_directions(
    forecasts: list[tuple], prior: dict[str, tuple[str, str | None]]
) -> tuple[list[tuple], int]:
    """Add each card's direction from the prior run and count direction changes."""
    rows: list[tuple] = []
    changes = 0
    for row in forecasts:
        key, direction = row[0], row[5]
        old = prior.get(key)
        previous_direction = old[0] if old else None
        previous_computed_at = old[1] if old else None
        if previous_direction is not None and previous_direction != direction:
            changes += 1
        rows.append((*row, previous_direction, previous_computed_at))
    return rows, changes


def run_forecast(
    conn: sqlite3.Connection,
    *,
    snapshots: tuple[str, ...] = SNAPSHOT_DATES,
    horizon_days: int = HORIZON_DAYS,
    staleness_days: int = STALE_DAYS,
    min_prints: int = MIN_PRINTS_90,
    min_price: float = MIN_PRICE,
    alpha: float = RIDGE_ALPHA,
) -> dict[str, Any]:
    """Build the samples, fit, back-test, gate, refit and store the result.

    The database ends with one `forecast_model` row, its `forecast_backtest` rows and a
    `card_forecast` row for each eligible card that may show a direction or chance. A
    failed gate for both directions leaves `card_forecast` empty: no card shows a call.
    """
    started = time.time()
    current_asof = conn.execute(LATEST_SIGNAL).fetchone()[0]
    built = build_samples(
        conn,
        snapshots=snapshots,
        horizon_days=horizon_days,
        staleness_days=staleness_days,
        min_prints=min_prints,
        min_price=min_price,
        current_asof=current_asof,
    )
    resolved = built["samples"]
    samples = [row for row in resolved if float(row["outcome"]) != 0]
    if not samples:
        raise ValueError("no resolved non-flat 90-day outcomes in daily_bar for these snapshots")
    train, test = split_samples(samples)
    if not train or not test:
        raise ValueError("the card split left one side empty")
    fitted = fit_logistic(train, alpha)
    backtest = evaluate(train, test, fitted, snapshots)
    published_slices = backtest["published_slices"]

    # Refit on every resolved non-flat sample only after the gate was decided on unseen cards.
    final_model = fit_logistic(samples, alpha)
    stamp = db.utcnow()
    current = current_predictions(
        conn,
        final_model,
        published_slices,
        current_features=built.get("current", {}),
        staleness_days=staleness_days,
        min_prints=min_prints,
        min_price=min_price,
        computed_at=stamp,
    )
    prior = {
        str(row["card_key"]): (row["direction"], row["computed_at"])
        for row in conn.execute("SELECT card_key, direction, computed_at FROM card_forecast")
    }
    forecast_rows, direction_changes = attach_previous_directions(
        current["forecasts"], prior
    )
    details: dict[str, Any] = {
        "target": (
            "Whether the TCGplayer aggregate price is higher (rise) or lower (sink) "
            "90 days later. Outcomes of exactly 0% are neither and are left out."
        ),
        "method": (
            f"Logistic regression on {len(FEATURES)} transformed market-movement and chart features: "
            "30-, 60-, 90- and 180-print change, one-year return, position in the 365-day "
            "range, 30- and 90-print volatility, print count and print gaps, price, "
            "moving-average ratios and cross, RSI, MACD, Bollinger position, drawdown, "
            "distance from highs and lows, trend slopes and R^2, relative strength "
            "against the market and set, market breadth and median, their squared terms and "
            "selected interactions. Features are "
            f"standardised on the training cards and clipped at {CLIP:g} standard "
            f"deviations; market breadth and market median are clamped to their fit "
            f"range; alpha is {alpha}. The chance of a rise becomes a direction: "
            f"rise at {RISE_THRESHOLD:.0%} or more, sink at {SINK_THRESHOLD:.0%} or less, "
            "and no clear direction in between."
        ),
        "split": {
            "by": "card_key",
            "rule": f"sha1(card_key) % 10 < {TRAIN_BUCKETS} trains; the rest are test cards",
            "train_cards": len({row["card_key"] for row in train}),
            "test_cards": len({row["card_key"] for row in test}),
            "train_rows": len(train),
            "test_rows": len(test),
        },
        "samples": {
            "cards": len({row["card_key"] for row in samples}),
            "rows": len(samples),
            "resolved_rows": len(resolved),
            "flat_excluded": len(resolved) - len(samples),
            "snapshots": list(snapshots),
            "horizon_days": horizon_days,
            "eligible_per_snapshot": built["snapshots"],
            "resolved_per_snapshot": built["resolved"],
            "first_bar": built["first_bar"],
            "last_bar": built["last_bar"],
        },
        "thresholds": {
            "rise_min_probability": RISE_THRESHOLD,
            "sink_max_probability": SINK_THRESHOLD,
        },
        "gate": {
            "min_calls": MIN_CALLS,
            "min_lift_pp": MIN_LIFT_PP,
            "min_folds": MIN_FOLDS,
            "periods": len(snapshots),
            "min_fold_calls": MIN_FOLD_CALLS,
            "text": (
                "A direction publishes cards only when, on cards the model has not seen, "
                f"at least {MIN_CALLS} cards were called that way, its hit rate is at "
                f"least {MIN_LIFT_PP:.1f} percentage points above the base rate (the "
                "share of all held-out cards that moved that way over 90 days), and it "
                f"beats the base rate in at least {MIN_FOLDS} of the {len(snapshots)} "
                f"periods, with at least {MIN_FOLD_CALLS} calls in each period it wins."
            ),
            "scopes": backtest["scopes"],
            "published_slices": published_slices,
        },
        "rules": {
            "staleness_days": staleness_days,
            "min_prints_90": min_prints,
            "min_price": min_price,
        },
        "current": {
            "data_asof": current["data_asof"],
            "cards_total": current["cards_total"],
            "eligible": current["eligible"],
            "published": current["published"],
            "stored": current["stored"],
            "by_direction": current["by_direction"],
            "excluded": current["excluded"],
            "direction_changes": direction_changes,
        },
    }
    coefficients = {
        "intercept": final_model["intercept"],
        "weights": final_model["weights"],
        "means": final_model["means"],
        "scales": final_model["scales"],
        "ranges": final_model["ranges"],
        "alpha": final_model["alpha"],
        "clip": final_model["clip"],
        "link": final_model["link"],
    }
    with conn:
        conn.execute("DELETE FROM card_forecast")
        conn.execute("DELETE FROM forecast_backtest")
        conn.execute("DELETE FROM forecast_model")
        conn.execute(
            """INSERT INTO forecast_model
                 (model_version, created_at, method, horizon_days, features, coefficients, details)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (
                MODEL_VERSION, stamp, "logistic_direction", horizon_days,
                json.dumps(list(FEATURES)), json.dumps(coefficients), json.dumps(details),
            ),
        )
        conn.executemany(
            """INSERT INTO forecast_backtest
                 (model_version, scope, period, rows, cards, hit_rate, base_rate, lift_pp)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            [(MODEL_VERSION, *row) for row in backtest["rows"]],
        )
        conn.executemany(
            """INSERT INTO card_forecast
                 (card_key, model_version, asof, price, probability_rise, direction,
                  computed_at, previous_direction, previous_computed_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            forecast_rows,
        )

    result = {
        "model_version": MODEL_VERSION,
        "created_at": stamp,
        "samples": len(samples),
        "flat_excluded": len(resolved) - len(samples),
        "train_rows": len(train),
        "test_rows": len(test),
        "train_cards": details["split"]["train_cards"],
        "test_cards": details["split"]["test_cards"],
        "backtest": backtest["scopes"],
        "published_slices": published_slices,
        "cards_eligible": current["eligible"],
        "cards_published": current["published"],
        "cards_stored": current["stored"],
        "by_direction": current["by_direction"],
        "direction_changes": direction_changes,
        "seconds": round(time.time() - started, 1),
    }
    log.info("forecast backtest: %s", result)
    return result


def run_forecast_job(conn: sqlite3.Connection) -> dict[str, Any]:
    """Scheduler entry point: fit, back-test and store, with a job-ledger row."""
    with db.ingestion_run(conn, RUN_SOURCE, JOB_NAME) as run:
        result = run_forecast(conn)
        run["rows_fetched"] = int(result["samples"])
        run["rows_loaded"] = int(result["cards_stored"])
    return result
