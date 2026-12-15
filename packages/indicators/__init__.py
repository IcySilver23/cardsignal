"""Indicators on the observation grid.

Every number here is computed from *prints* — days on which the marketplace
republished a changed (or unchanged) aggregate — never from the forward-filled
calendar. `TECHNICAL_ANALYSIS_DESIGN.md §1` has the arithmetic for why: a 14-day
RSI over a series that moved three times and repeated eleven times measures the
marketplace's publication cadence, not the card.

`daily_bar` supplies both grids without a schema change:

* **OBSERVED** — `is_interpolated = 0` and the value differs from the previous print
* **FLAT** — `is_interpolated = 0` and the value equals the previous print
* **CARRIED** — `is_interpolated = 1`; the marketplace did not publish that day

`obs` keeps OBSERVED and FLAT: a flat day is a real publication. CARRIED rows never
enter a calculation — they exist so a chart can draw a dashed stretch instead of a
hole.

Every result carries `n_obs`, `span_days`, `staleness_days`, `validity`, `role` and
`irregular`, per §1.2 — an indicator without them cannot be read honestly. Nothing
in v1 is `accepted` as a score input; everything is `display`, so no surface can
turn these numbers into a recommendation without the Stage 6 promotion gate.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date
from statistics import median
from typing import Any, Iterable, Literal

State = Literal["observed", "flat", "carried"]
Validity = Literal["ok", "warming_up", "stale", "unavailable"]

# A level needs this many touches and this much time behind it (§4.1).
LEVEL_TOUCHES = 3
CANDIDATE_TOUCHES = 2
LEVEL_SPAN_DAYS = 60
# Pivots need k prints on each side, and confirmation needs the k that follow.
PIVOT_WIDTH = 3
# How long a last print may sit before a value is called stale.
STALE_AFTER_DAYS = 30
# Above this ratio of max gap to median gap the series is called irregular (§1.3).
IRREGULAR_RATIO = 3


@dataclass(frozen=True)
class Point:
    """One row of the calendar grid, or one print on the observation grid."""

    date: str
    value: float
    state: State
    days_since_prev: int
    staleness_days: int
    n_observations: int


@dataclass(frozen=True)
class Series:
    calendar: list[Point]
    obs: list[Point]
    currency: str

    @property
    def last(self) -> float | None:
        return self.obs[-1].value if self.obs else None

    @property
    def staleness_days(self) -> int:
        return self.calendar[-1].staleness_days if self.calendar else 0


def build_series(rows: Iterable[Any]) -> Series:
    """Build both grids from `daily_bar` rows ordered by `bar_date`.

    Accepts sqlite3.Row or dict rows with `bar_date`, `agg_market`, `currency`,
    `n_observations`, `staleness_days`, `is_interpolated`. Rows without a market
    value are skipped: there is nothing to chart and nothing to measure.
    """
    calendar: list[Point] = []
    obs: list[Point] = []
    currency = "USD"
    previous: float | None = None
    previous_date: date | None = None

    for row in rows:
        value = row["agg_market"]
        if value is None:
            continue
        currency = str(row["currency"] or currency)
        day = date.fromisoformat(str(row["bar_date"]))
        carried = bool(row["is_interpolated"])
        if carried:
            state: State = "carried"
        elif previous is not None and float(value) == previous:
            state = "flat"
        else:
            state = "observed"
        point = Point(
            date=day.isoformat(),
            value=float(value),
            state=state,
            days_since_prev=(day - previous_date).days if previous_date else 0,
            staleness_days=int(row["staleness_days"]),
            n_observations=int(row["n_observations"]),
        )
        calendar.append(point)
        if not carried:
            obs.append(point)
            previous = float(value)
            previous_date = day
        else:
            previous_date = day

    return Series(calendar=calendar, obs=obs, currency=currency)


def _span_days(points: list[Point]) -> int:
    if len(points) < 2:
        return 0
    return (date.fromisoformat(points[-1].date) - date.fromisoformat(points[0].date)).days


def _gaps(points: list[Point]) -> list[int]:
    return [
        (date.fromisoformat(b.date) - date.fromisoformat(a.date)).days
        for a, b in zip(points, points[1:])
    ]


def _median_gap(points: list[Point]) -> int:
    gaps = _gaps(points)
    return int(median(gaps)) if gaps else 0


def _meta(
    series: Series,
    used: list[Point],
    *,
    validity: Validity = "ok",
    reason: str | None = None,
) -> dict[str, Any]:
    gaps = _gaps(used)
    max_gap = max(gaps) if gaps else 0
    med_gap = int(median(gaps)) if gaps else 0
    meta: dict[str, Any] = {
        "n_obs": len(used),
        "span_days": _span_days(used),
        "staleness_days": series.staleness_days,
        "validity": validity,
        "role": "display",
        "irregular": bool(med_gap and max_gap > IRREGULAR_RATIO * med_gap),
    }
    if reason:
        meta["reason"] = reason
    return meta


def _window(series: Series, days: int) -> list[Point]:
    if not series.obs:
        return []
    cutoff = date.fromisoformat(series.obs[-1].date).toordinal() - days
    return [p for p in series.obs if date.fromisoformat(p.date).toordinal() >= cutoff]


def change(series: Series, prints: int = 30) -> dict[str, Any]:
    """Percent change across `prints` prints (ROC on the observation grid)."""
    obs = series.obs
    if len(obs) < prints + 1:
        return {
            "value": None,
            **_meta(series, obs, validity="warming_up", reason=f"{len(obs)} of {prints + 1} prints"),
        }
    used = obs[-(prints + 1):]
    then, now = used[0], used[-1]
    value = (now.value / then.value - 1) * 100 if then.value else None
    return {
        "value": round(value, 2) if value is not None else None,
        "from": {"date": then.date, "value": then.value},
        "to": {"date": now.date, "value": now.value},
        **_meta(series, used, validity="stale" if series.staleness_days > STALE_AFTER_DAYS else "ok"),
    }


def range_position(series: Series, window_days: int = 365) -> dict[str, Any]:
    """Where the last print sits in the window's low–high range (0 = low, 1 = high)."""
    used = _window(series, window_days)
    if len(used) < 12:
        return {
            "value": None,
            **_meta(series, used, validity="warming_up", reason=f"{len(used)} of 12 prints in {window_days} days"),
        }
    low = min(point.value for point in used)
    high = max(point.value for point in used)
    last = used[-1].value
    position = (last - low) / (high - low) if high > low else None
    return {
        "value": round(position, 3) if position is not None else None,
        "low": low,
        "high": high,
        "distance_from_high": round((last / high - 1) * 100, 2) if high else None,
        **_meta(series, used, validity="stale" if series.staleness_days > STALE_AFTER_DAYS else "ok"),
    }


def max_drawdown(series: Series, window_days: int = 90) -> dict[str, Any]:
    """Deepest peak-to-trough fall inside the window, as a negative percent."""
    used = _window(series, window_days)
    if len(used) < 30:
        return {
            "value": None,
            **_meta(series, used, validity="warming_up", reason=f"{len(used)} of 30 prints in {window_days} days"),
        }
    peak = used[0]
    worst = 0.0
    trough = peak
    for point in used:
        if point.value > peak.value:
            peak = point
            continue
        drop = point.value / peak.value - 1
        if drop < worst:
            worst, trough = drop, point
    return {
        "value": round(worst * 100, 2),
        "peak": {"date": peak.date, "value": peak.value},
        "trough": {"date": trough.date, "value": trough.value},
        **_meta(series, used),
    }


def _pivots(obs: list[Point], width: int = PIVOT_WIDTH) -> tuple[list[tuple[Point, bool]], list[tuple[Point, bool]]]:
    """Swing highs and lows as (print, confirmed).

    A pivot is a print at least as extreme as the `width` on either side; it is
    confirmed only when the `width` prints that follow all sit beyond it (§4.1).
    """
    highs: list[tuple[Point, bool]] = []
    lows: list[tuple[Point, bool]] = []
    for i in range(width, len(obs) - width):
        value = obs[i].value
        around = obs[i - width : i + width + 1]
        after = obs[i + 1 : i + 1 + width]
        if all(point.value <= value for point in around):
            highs.append((obs[i], all(point.value < value for point in after)))
        if all(point.value >= value for point in around):
            lows.append((obs[i], all(point.value > value for point in after)))
    return highs, lows


def _cluster(values: list[float], tolerance: float) -> list[list[float]]:
    """1-D agglomerative clustering on price: neighbours within tolerance merge."""
    clusters: list[list[float]] = []
    for value in sorted(values):
        if clusters and abs(math.log(value) - math.log(clusters[-1][-1])) <= tolerance:
            clusters[-1].append(value)
        else:
            clusters.append([value])
    return clusters


def levels(series: Series) -> dict[str, Any]:
    """Support and resistance from confirmed swing pivots (§4.1).

    A level needs three touches spanning sixty days; two touches is a candidate and
    is labelled weak. Touches closer than the tolerance and within five prints of
    each other are one touch — a flat run is not evidence of a level.
    """
    obs = series.obs
    last = obs[-1].value if obs else None
    if len(obs) < 2 * PIVOT_WIDTH + 1 or last is None:
        return {
            "levels": [],
            "support": None,
            "resistance": None,
            **_meta(series, obs, validity="warming_up", reason="not enough prints for a pivot"),
        }

    recent = obs[-20:]
    moves = [abs(b.value - a.value) for a, b in zip(recent, recent[1:])]
    median_move = median(moves) if moves else 0.0
    tolerance = max(0.03, (1.5 * median_move / last) if last else 0.03)

    highs, lows = _pivots(obs)
    touched: list[tuple[float, Point]] = []
    for print_, confirmed in highs + lows:
        if confirmed:
            touched.append((print_.value, print_))
    if not touched:
        return {
            "levels": [],
            "support": None,
            "resistance": None,
            **_meta(series, obs, validity="ok", reason="no confirmed pivots"),
        }

    found: list[dict[str, Any]] = []
    for cluster in _cluster([value for value, _ in touched], tolerance):
        members = [point for value, point in touched if value in cluster]
        # One flat run is one touch, not several.
        members.sort(key=lambda point: point.date)
        kept: list[Point] = []
        for point in members:
            if kept:
                index_gap = obs.index(point) - obs.index(kept[-1])
                if abs(math.log(point.value) - math.log(kept[-1].value)) <= tolerance and index_gap < 5:
                    continue
            kept.append(point)
        if len(kept) < CANDIDATE_TOUCHES:
            continue
        price = median([point.value for point in kept])
        span = _span_days(kept)
        last_touch = kept[-1].date
        recency = 0.5 ** ((date.fromisoformat(obs[-1].date) - date.fromisoformat(last_touch)).days / 180)
        status = "confirmed" if len(kept) >= LEVEL_TOUCHES and span >= LEVEL_SPAN_DAYS else "candidate"
        found.append(
            {
                "price": round(price, 2),
                "touches": len(kept),
                "span_days": span,
                "last_touch": last_touch,
                "status": status,
                "strength": round(min(1.0, len(kept) / 4) * recency, 2),
            }
        )

    below = [level for level in found if level["price"] <= last]
    above = [level for level in found if level["price"] >= last]
    support = max(below, key=lambda level: level["price"]) if below else None
    resistance = min(above, key=lambda level: level["price"]) if above else None
    found.sort(key=lambda level: level["price"])
    return {
        "levels": found,
        "support": support,
        "resistance": resistance,
        **_meta(series, obs),
    }


def sma(series: Series, prints: int = 20) -> dict[str, Any]:
    """Mean of the last `prints` prints — never of the last `prints` days."""
    obs = series.obs
    if len(obs) < prints:
        return {
            "value": None,
            **_meta(series, obs, validity="warming_up", reason=f"{len(obs)} of {prints} prints"),
        }
    used = obs[-prints:]
    return {
        "value": round(sum(point.value for point in used) / prints, 2),
        **_meta(series, used),
    }


def _ema(values: list[float], period: int) -> float:
    """EMA seeded with the SMA of its first `period` values (§2)."""
    alpha = 2 / (period + 1)
    value = sum(values[:period]) / period
    for price in values[period:]:
        value = alpha * price + (1 - alpha) * value
    return value


def rsi(series: Series, prints: int = 14) -> dict[str, Any]:
    """Wilder RSI over prints. Needs 2n prints: n to seed, n of smoothing."""
    obs = series.obs
    minimum = prints * 2
    if len(obs) < minimum:
        return {
            "value": None,
            **_meta(series, obs, validity="warming_up", reason=f"{len(obs)} of {minimum} prints"),
        }
    used = obs[-minimum:]
    values = [point.value for point in used]
    deltas = [b - a for a, b in zip(values, values[1:])]
    gains = [max(delta, 0.0) for delta in deltas]
    losses = [max(-delta, 0.0) for delta in deltas]
    avg_gain = sum(gains[:prints]) / prints
    avg_loss = sum(losses[:prints]) / prints
    for gain, loss in zip(gains[prints:], losses[prints:]):
        avg_gain = (avg_gain * (prints - 1) + gain) / prints
        avg_loss = (avg_loss * (prints - 1) + loss) / prints
    if avg_loss == 0:
        value = 100.0 if avg_gain > 0 else 50.0
    else:
        value = 100 - 100 / (1 + avg_gain / avg_loss)
    return {
        "value": round(value, 1),
        "max_gap_days": max(_gaps(used)),
        **_meta(series, used),
    }


def macd(series: Series) -> dict[str, Any]:
    """EMA12 − EMA26, its 9-print signal and the histogram.

    Suppressed below 78 prints (§2): a histogram from two warming EMAs is noise.
    """
    obs = series.obs
    minimum = 26 * 3
    if len(obs) < minimum:
        return {
            "value": None,
            "signal": None,
            "histogram": None,
            **_meta(series, obs, validity="warming_up", reason=f"{len(obs)} of {minimum} prints"),
        }
    values = [point.value for point in obs]
    alpha_fast, alpha_slow = 2 / 13, 2 / 27
    fast_ema = sum(values[:12]) / 12
    slow_ema = sum(values[:26]) / 26
    line: list[float] = []
    for index in range(11, len(values)):
        fast_ema = alpha_fast * values[index] + (1 - alpha_fast) * fast_ema
        if index >= 25:
            slow_ema = alpha_slow * values[index] + (1 - alpha_slow) * slow_ema
            line.append(fast_ema - slow_ema)
    signal = _ema(line, 9)
    return {
        "value": round(line[-1], 3),
        "signal": round(signal, 3),
        "histogram": round(line[-1] - signal, 3),
        **_meta(series, obs[-minimum:]),
    }


def bands(series: Series, prints: int = 20, width: float = 2.0) -> dict[str, Any]:
    """Bollinger bands on the observation grid, plus where the last print sits."""
    obs = series.obs
    if len(obs) < prints:
        return {
            "upper": None,
            "lower": None,
            "position": None,
            **_meta(series, obs, validity="warming_up", reason=f"{len(obs)} of {prints} prints"),
        }
    used = obs[-prints:]
    values = [point.value for point in used]
    mean = sum(values) / prints
    sigma = math.sqrt(sum((value - mean) ** 2 for value in values) / prints)
    upper, lower = mean + width * sigma, mean - width * sigma
    span = upper - lower
    return {
        "upper": round(upper, 2),
        "lower": round(lower, 2),
        "mean": round(mean, 2),
        "position": round((values[-1] - lower) / span * 100, 1) if span else None,
        **_meta(series, used),
    }


def volatility(series: Series, prints: int = 30) -> dict[str, Any]:
    """Standard deviation of log returns *per print* — never annualised (§2)."""
    obs = series.obs
    if len(obs) < prints + 1:
        return {
            "value": None,
            **_meta(series, obs, validity="warming_up", reason=f"{len(obs)} of {prints + 1} prints"),
        }
    used = obs[-(prints + 1):]
    values = [point.value for point in used]
    returns = [math.log(b / a) for a, b in zip(values, values[1:]) if a > 0 and b > 0]
    if len(returns) < 2:
        return {
            "value": None,
            **_meta(series, used, validity="unavailable", reason="non-positive price"),
        }
    mean = sum(returns) / len(returns)
    sigma = math.sqrt(sum((value - mean) ** 2 for value in returns) / (len(returns) - 1))
    return {
        "value": round(sigma * 100, 2),
        **_meta(series, used),
    }


def print_density(series: Series, window_days: int = 90) -> dict[str, Any]:
    """How often the marketplace republished a value, and how evenly."""
    used = _window(series, window_days)
    gaps = _gaps(used)
    distinct = len({point.value for point in used})
    return {
        "prints": len(used),
        "distinct_prices": distinct,
        "median_gap_days": int(median(gaps)) if gaps else None,
        "max_gap_days": max(gaps) if gaps else None,
        **_meta(series, used, validity="ok" if len(used) >= 3 else "warming_up"),
    }


def summarise(series: Series) -> dict[str, Any]:
    """Every v1 indicator for one card, plus the grid's own description."""
    grid = print_density(series)
    return {
        "grid": {
            "kind": "observation",
            "n_points": len(series.obs),
            "n_calendar": len(series.calendar),
            "median_gap_days": grid["median_gap_days"],
            "max_gap_days": grid["max_gap_days"],
            "currency": series.currency,
            "first": series.obs[0].date if series.obs else None,
            "last": series.obs[-1].date if series.obs else None,
        },
        "last": series.last,
        "prints_90d": grid,
        "change_30": change(series, 30),
        "change_90": change(series, 90),
        "change_180": change(series, 180),
        "sma_20": sma(series, 20),
        "sma_50": sma(series, 50),
        "rsi_14": rsi(series, 14),
        "macd": macd(series),
        "bands_20": bands(series, 20),
        "volatility_30": volatility(series, 30),
        "range_365": range_position(series, 365),
        "drawdown_90": max_drawdown(series, 90),
        "levels": levels(series),
    }
