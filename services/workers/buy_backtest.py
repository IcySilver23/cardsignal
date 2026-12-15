"""buy_backtest: did the buy screen's falls beat the market, after fees?

Roadmap item 5. The buy screen marks a card as a signal when its price fell 15% to 50%
over 90 prints, it sits in the lowest third of its 365-day range, it still prints at
least 10 times in 90 days, and it falls further than the 10th-percentile bar of its set,
its rarity and the whole catalogue. This worker tests whether those bars earned the word
"signal":

1. **The screen at five past dates.** For each of the five quarterly snapshots used by
   the forecast (2025-09-01 through 2026-09-01), read only the bars up to that day and
   rebuild the same screen: change over 90 prints, position in the 365-day range, prints
   in 90 days, freshness within 14 days, price $5 to $100, the fee-aware floor (if the
   price returned to its 90-print-ago level, the sale after the 13.25% + $0.30 fee and
   $5 shipping would gain at least 10%), and the three 10th-percentile bars measured on
   that day's whole English catalogue.
2. **What a card sells for 90 days later.** Buy each screen pass and each liquid card in
   the same price band at the snapshot's last observed price, then sell 90 days later at
   its last observed price after the sale fee (13.25% + $0.30) and $5 raw shipping. The
   return is (net sale - start price) / start price, in percent. A future price must be
   observed within 14 days of the horizon to resolve.
3. **The baseline.** Every other fee-eligible liquid card in the same $5 to $100 band
   that did not clear all three bars (price in band, at least 10 prints in 90 days,
   observed within 14 days, recovery gain after fees of at least 10%, and a resolved
   90-day outcome). Screen passes that did not clear all three bars are reported as a
   separate `screen_peer` group for context; the gate compares signals with the baseline.
4. **The gate.** The screen is called a signal only when it has at least 30 resolved
   signal outcomes, its mean net return after fees is positive, it beats the baseline's
   mean net return by at least 1.0 percentage point, and it wins at least 4 of the 5
   periods (a period is a win when at least 10 signals resolved and their mean net return
   was higher than the baseline's). A failed gate stores `passed = 0` and the reasons;
   the API and buy page then call the rows screen passes, not signals.

The bars and screening use the same rule constants as `queries.buy_rank` and the same
observation-grid arithmetic as `packages.indicators`, so a historical screen cannot
describe a different rule from the one the site shows today.
"""

from __future__ import annotations

import json
import sqlite3
import time
from array import array
from bisect import bisect_left
from datetime import date
from typing import Any

from packages.common import db
from packages.common.log import get_logger
from packages.grading import economics
from services.api import queries

log = get_logger(__name__)

TEST_VERSION = "buy-screen-v2"
JOB_NAME = "derive.buy_backtest"
RUN_SOURCE = "internal"
BUDGET = 100.0
HORIZON_DAYS = 90
SNAPSHOT_DATES = ("2025-09-01", "2025-12-01", "2026-03-01", "2026-06-01", "2026-09-01")

STALE_DAYS = queries.BUY_MAX_STALENESS
MIN_PRICE = queries.BUY_MIN_PRICE
MIN_PRINTS_90 = queries.BUY_MIN_PRINTS
RANGE_CUT = queries.BUY_RANGE_CUT
FALL_MIN = queries.BUY_FALL_MIN
FALL_MAX = queries.BUY_FALL_MAX
BASELINE_MIN_CARDS = queries.BASELINE_MIN_CARDS
BASELINE_QUANTILE = queries.BASELINE_QUANTILE

MIN_SIGNAL_OUTCOMES = 30
MIN_RECOVERY_GAIN_PCT = queries.BUY_RECOVERY_GAIN_MIN
MIN_EDGE_PCT = 1.0
MIN_FOLDS = 4
MIN_SIGNAL_PER_FOLD = 10
REQUIRE_POSITIVE_RETURN = True

GROUPS = ("signal", "screen_peer", "baseline")
GROUP_TEXT = {
    "signal": "cards that passed the screen and fell further than all three bars",
    "screen_peer": "cards that passed the screen but did not clear all three bars",
    "baseline": (
        "every other fee-eligible liquid card in the same price band (not a signal)"
    ),
}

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

CARDS = """
SELECT c.card_key, cs.product_id, c.set_id, c.rarity,
       COALESCE(s.name, c.set_id) AS set_name
  FROM card c
  JOIN card_signal cs ON cs.card_key = c.card_key
  LEFT JOIN card_set s ON s.set_id = c.set_id AND s.lang = c.lang
 WHERE c.lang = 'en'
   AND cs.product_id IS NOT NULL
"""


def _ordinal(day: str) -> int:
    return date.fromisoformat(day).toordinal()


def _iso(ordinal: int) -> str:
    return date.fromordinal(ordinal).isoformat()


def _baseline_obj(values: list[float], min_cards: int, quantile: float) -> dict[str, Any]:
    """One group's count, median and bar, matching `queries.change_baselines`."""
    reliable = len(values) >= min_cards
    median = queries.percentile(values, 0.5)
    bar = queries.percentile(values, quantile)
    return {
        "count": len(values),
        "median": round(median, 1) if median is not None else None,
        "bar": round(bar, 1) if reliable and bar is not None else None,
        "reliable": reliable,
    }


def _change_baselines(
    rows: list[tuple[str, str | None, float]],
    min_cards: int,
    quantile: float,
) -> dict[str, Any]:
    """The bars as they stood on one snapshot: set, rarity and whole catalogue."""
    catalogue: list[float] = []
    sets: dict[str, list[float]] = {}
    rarities: dict[str, list[float]] = {}
    for set_id, rarity, change in rows:
        catalogue.append(change)
        sets.setdefault(set_id, []).append(change)
        if rarity:
            rarities.setdefault(str(rarity), []).append(change)
    return {
        "min_cards": min_cards,
        "quantile": quantile,
        "cards_measured": len(catalogue),
        "catalogue": _baseline_obj(catalogue, min_cards, quantile),
        "sets": {
            key: _baseline_obj(values, min_cards, quantile)
            for key, values in sets.items()
        },
        "rarities": {
            key: _baseline_obj(values, min_cards, quantile)
            for key, values in rarities.items()
        },
    }


def _stats(values: list[float]) -> dict[str, Any]:
    """Mean, median and positive share of net returns, in percent."""
    count = len(values)
    if not count:
        return {
            "rows": 0,
            "mean_net_return": None,
            "median_net_return": None,
            "positive_share": None,
        }
    middle = queries.percentile(values, 0.5)
    return {
        "rows": count,
        "mean_net_return": round(sum(values) / count, 2),
        "median_net_return": round(middle, 2) if middle is not None else None,
        "positive_share": round(100.0 * sum(1 for value in values if value > 0) / count, 1),
    }


def evaluate_outcomes(
    outcomes: dict[tuple[str, str], list[float]],
    snapshots: tuple[str, ...],
    *,
    screen_counts: dict[str, dict[str, int]] | None = None,
    unresolved: dict[str, dict[str, int]] | None = None,
    horizon_days: int = HORIZON_DAYS,
    budget: float = BUDGET,
    min_signal_outcomes: int = MIN_SIGNAL_OUTCOMES,
    min_edge_pct: float = MIN_EDGE_PCT,
    min_folds: int = MIN_FOLDS,
    min_signal_per_fold: int = MIN_SIGNAL_PER_FOLD,
    require_positive: bool = REQUIRE_POSITIVE_RETURN,
) -> dict[str, Any]:
    """Turn resolved net returns into per-period evidence and the gate verdict."""
    overall = {
        group: _stats(
            [
                value
                for snapshot in snapshots
                for value in outcomes.get((snapshot, group), [])
            ]
        )
        for group in GROUPS
    }
    periods: list[dict[str, Any]] = []
    fold_wins = 0
    for snapshot in snapshots:
        groups = {
            group: _stats(outcomes.get((snapshot, group), []))
            for group in GROUPS
        }
        signal = groups["signal"]
        baseline = groups["baseline"]
        win = bool(
            signal["rows"] >= min_signal_per_fold
            and baseline["rows"] > 0
            and signal["mean_net_return"] is not None
            and baseline["mean_net_return"] is not None
            and signal["mean_net_return"] > baseline["mean_net_return"]
        )
        if win:
            fold_wins += 1
        periods.append(
            {
                "snapshot": snapshot,
                "resolve": _iso(_ordinal(snapshot) + horizon_days),
                "groups": groups,
                "win": win,
                "counts": (screen_counts or {}).get(snapshot, {}),
                "unresolved": (unresolved or {}).get(snapshot, {}),
            }
        )

    signal_overall = overall["signal"]
    baseline_overall = overall["baseline"]
    edge = (
        round(
            signal_overall["mean_net_return"] - baseline_overall["mean_net_return"], 2
        )
        if signal_overall["mean_net_return"] is not None
        and baseline_overall["mean_net_return"] is not None
        else None
    )

    failures: list[str] = []
    if signal_overall["rows"] < min_signal_outcomes:
        failures.append(
            f"only {signal_overall['rows']} resolved signal outcome(s) "
            f"(the gate needs {min_signal_outcomes})"
        )
    if require_positive and (
        signal_overall["mean_net_return"] is None
        or signal_overall["mean_net_return"] <= 0
    ):
        mean_text = (
            "no resolved signal outcomes"
            if signal_overall["mean_net_return"] is None
            else f"the mean net return is {signal_overall['mean_net_return']:+.2f}%"
        )
        failures.append(f"{mean_text} after fees (the gate needs a positive mean)")
    if edge is None or edge < min_edge_pct:
        edge_text = "no edge" if edge is None else f"the edge is {edge:+.2f} pp"
        failures.append(
            f"{edge_text} over the baseline (the gate needs at least "
            f"{min_edge_pct:+.1f} pp)"
        )
    if fold_wins < min_folds:
        failures.append(
            f"it won {fold_wins} of {len(snapshots)} periods (the gate needs "
            f"{min_folds})"
        )
    passed = not failures

    gate_text = (
        "The screen is called a signal only when, over resolved 90-day outcomes, its "
        "mean net return after sale fees is positive, it beats the baseline (every "
        f"other fee-eligible liquid card in the same ${MIN_PRICE:.0f} to "
        f"${budget:,.0f} band) by at least {min_edge_pct:.1f} percentage points, and it "
        f"wins at least {min_folds} "
        f"of the {len(snapshots)} periods, with at least {min_signal_outcomes} resolved "
        f"signal outcomes. A period is a win when at least {min_signal_per_fold} signals "
        "resolved and their mean net return was higher than the baseline's."
    )
    if passed:
        reason = (
            f"The screen cleared the gate: over {signal_overall['rows']} resolved "
            f"signal outcomes its mean net return after fees was "
            f"{signal_overall['mean_net_return']:+.2f}% against "
            f"{baseline_overall['mean_net_return']:+.2f}% for the baseline "
            f"(edge {edge:+.2f} pp), and it won {fold_wins} of {len(snapshots)} periods."
        )
    else:
        reason = (
            "The screen did not clear the gate, so its cards are screen passes, not "
            "signals: " + "; ".join(failures) + "."
        )

    return {
        "passed": passed,
        "gate": {
            "min_signal_outcomes": min_signal_outcomes,
            "min_edge_pct": min_edge_pct,
            "min_folds": min_folds,
            "min_signal_per_fold": min_signal_per_fold,
            "require_positive_return": require_positive,
            "periods": len(snapshots),
            "fold_wins": fold_wins,
            "edge_pct": edge,
            "text": gate_text,
            "reason": reason,
            "passed": passed,
        },
        "overall": overall,
        "periods": periods,
    }


def _counts_dict(snapshots: tuple[str, ...]) -> dict[str, dict[str, int]]:
    return {
        snapshot: {"signal": 0, "screen_peer": 0, "baseline": 0}
        for snapshot in snapshots
    }


def build_and_evaluate(
    conn: sqlite3.Connection,
    *,
    snapshots: tuple[str, ...] = SNAPSHOT_DATES,
    horizon_days: int = HORIZON_DAYS,
    staleness_days: int = STALE_DAYS,
    min_prints: int = MIN_PRINTS_90,
    min_price: float = MIN_PRICE,
    budget: float = BUDGET,
    range_cut: float = RANGE_CUT,
    fall_min: float = FALL_MIN,
    fall_max: float = FALL_MAX,
    min_recovery_gain_pct: float = MIN_RECOVERY_GAIN_PCT,
    baseline_min_cards: int = BASELINE_MIN_CARDS,
    baseline_quantile: float = BASELINE_QUANTILE,
    min_signal_outcomes: int = MIN_SIGNAL_OUTCOMES,
    min_edge_pct: float = MIN_EDGE_PCT,
    min_folds: int = MIN_FOLDS,
    min_signal_per_fold: int = MIN_SIGNAL_PER_FOLD,
    require_positive: bool = REQUIRE_POSITIVE_RETURN,
    assumptions: economics.Assumptions = economics.DEFAULT_ASSUMPTIONS,
) -> dict[str, Any]:
    """Rebuild the screen at each past snapshot and resolve 90-day net returns."""
    product_info = {
        str(row["product_id"]): {
            "card_key": str(row["card_key"]),
            "set_id": str(row["set_id"]),
            "rarity": row["rarity"],
            "set_name": str(row["set_name"]),
        }
        for row in conn.execute(CARDS)
    }
    snapshot_ords = {_ordinal(s): s for s in snapshots}
    resolve_ords = {_ordinal(s) + horizon_days: s for s in snapshots}
    first_row = conn.execute(
        "SELECT bar_date FROM daily_bar ORDER BY bar_date LIMIT 1"
    ).fetchone()
    first_bar = str(first_row[0]) if first_row else None
    last_needed = _iso(max(resolve_ords)) if resolve_ords else None
    meta: dict[str, Any] = {
        "first_bar": first_bar,
        "last_bar": None,
        "cards_mapped": len(product_info),
        "snapshots": list(snapshots),
    }
    outcomes: dict[tuple[str, str], list[float]] = {}
    screen_counts = {
        snapshot: {
            "liquid": 0, "fee_eligible": 0, "screen_passes": 0,
            "bars_cleared": 0, "signals": 0,
        }
        for snapshot in snapshots
    }
    unresolved = _counts_dict(snapshots)
    if not first_bar or not product_info or last_needed is None:
        result = evaluate_outcomes(
            outcomes,
            snapshots,
            screen_counts=screen_counts,
            unresolved=unresolved,
            horizon_days=horizon_days,
            budget=budget,
            min_signal_outcomes=min_signal_outcomes,
            min_edge_pct=min_edge_pct,
            min_folds=min_folds,
            min_signal_per_fold=min_signal_per_fold,
            require_positive=require_positive,
        )
        result["meta"] = meta
        return result

    days: dict[str, array] = {}
    values: dict[str, array] = {}
    pending: dict[str, list[tuple[str, str, float, bool, bool]]] = {
        snapshot: [] for snapshot in snapshots
    }
    event_ords = sorted(set(snapshot_ords) | set(resolve_ords))
    next_event = 0

    def handle(ordinal: int) -> None:
        nonlocal next_event
        while next_event < len(event_ords) and event_ords[next_event] == ordinal:
            if ordinal in snapshot_ords:
                snapshot = snapshot_ords[ordinal]
                changes: list[tuple[str, str | None, float]] = []
                liquid: list[dict[str, Any]] = []
                for product_id, day_ords in days.items():
                    info = product_info.get(product_id)
                    if info is None:
                        continue
                    day_values = values[product_id]
                    if not day_ords or not day_values:
                        continue
                    last_ord = day_ords[-1]
                    if last_ord > ordinal:
                        continue
                    last_price = float(day_values[-1])
                    if last_price <= 0:
                        continue
                    count = len(day_values)
                    change_90 = (
                        round((last_price / float(day_values[-91]) - 1) * 100, 2)
                        if count >= 91 and float(day_values[-91]) > 0
                        else None
                    )
                    if change_90 is not None:
                        changes.append((info["set_id"], info["rarity"], change_90))
                    staleness = ordinal - last_ord
                    prints_90 = count - bisect_left(day_ords, last_ord - 90)
                    if not (
                        min_price <= last_price <= budget
                        and prints_90 >= min_prints
                        and staleness <= staleness_days
                    ):
                        continue
                    start = bisect_left(day_ords, last_ord - 365)
                    window = day_values[start:]
                    if len(window) >= 12:
                        low = min(window)
                        high = max(window)
                        range_365 = (
                            round((last_price - low) / (high - low), 3)
                            if high > low
                            else None
                        )
                    else:
                        range_365 = None
                    recovery_gain = None
                    if change_90 is not None:
                        prior = last_price / (1.0 + change_90 / 100.0)
                        recovery_net = economics.net_sale(
                            round(prior, 2),
                            shipping=assumptions.ship_raw,
                            assumptions=assumptions,
                        )
                        recovery_gain = round(
                            (recovery_net - last_price) / last_price * 100.0, 2
                        )
                    liquid.append(
                        {
                            "product_id": product_id,
                            "card_key": info["card_key"],
                            "set_id": info["set_id"],
                            "set_name": info["set_name"],
                            "rarity": info["rarity"],
                            "price": last_price,
                            "change_90": change_90,
                            "range_365": range_365,
                            "recovery_gain_pct": recovery_gain,
                        }
                    )
                baselines = _change_baselines(
                    changes, baseline_min_cards, baseline_quantile
                )
                fee_eligible_rows = [
                    row
                    for row in liquid
                    if row["recovery_gain_pct"] is not None
                    and row["recovery_gain_pct"] >= min_recovery_gain_pct
                ]
                passes = 0
                cleared = 0
                for row in fee_eligible_rows:
                    passes_screen = (
                        row["range_365"] is not None
                        and row["range_365"] <= range_cut
                        and row["change_90"] is not None
                        and fall_min <= row["change_90"] <= fall_max
                    )
                    clears_all = False
                    if passes_screen:
                        bars = queries.baseline_for(
                            row["change_90"],
                            {
                                "set_id": row["set_id"],
                                "set_name": row["set_name"],
                                "rarity": row["rarity"],
                            },
                            baselines,
                        )
                        clears_all = bool(bars["clears_all"])
                    if passes_screen:
                        passes += 1
                    if clears_all:
                        cleared += 1
                    pending[snapshot].append(
                        (
                            row["product_id"],
                            row["card_key"],
                            row["price"],
                            clears_all,
                            passes_screen,
                        )
                    )
                screen_counts[snapshot] = {
                    "liquid": len(liquid),
                    "fee_eligible": len(fee_eligible_rows),
                    "fee_excluded": len(liquid) - len(fee_eligible_rows),
                    "screen_passes": passes,
                    "bars_cleared": cleared,
                    "signals": cleared,
                    "cards_measured_for_bars": baselines["cards_measured"],
                    "catalogue_bar": baselines["catalogue"]["bar"],
                }
            if ordinal in resolve_ords:
                snapshot = resolve_ords[ordinal]
                for product_id, _card_key, start_price, is_signal, passes_screen in pending[snapshot]:
                    day_ords = days.get(product_id)
                    day_values = values.get(product_id)
                    if not day_ords or not day_values:
                        future_ord = None
                    else:
                        future_ord = day_ords[-1]
                    resolved = (
                        future_ord is not None
                        and ordinal - future_ord <= staleness_days
                        and float(day_values[-1]) > 0
                    )
                    if not resolved:
                        if is_signal:
                            unresolved[snapshot]["signal"] += 1
                        else:
                            if passes_screen:
                                unresolved[snapshot]["screen_peer"] += 1
                            unresolved[snapshot]["baseline"] += 1
                        continue
                    end_price = float(day_values[-1])
                    net_end = economics.net_sale(
                        end_price,
                        shipping=assumptions.ship_raw,
                        assumptions=assumptions,
                    )
                    net_return = round(
                        (net_end - start_price) / start_price * 100.0, 4
                    )
                    if is_signal:
                        outcomes.setdefault((snapshot, "signal"), []).append(net_return)
                    else:
                        if passes_screen:
                            outcomes.setdefault((snapshot, "screen_peer"), []).append(
                                net_return
                            )
                        outcomes.setdefault((snapshot, "baseline"), []).append(net_return)
                pending[snapshot] = []
            next_event += 1

    current_day: str | None = None
    last_day: str | None = None
    for product_id_raw, day, value in conn.execute(BARS, (first_bar, last_needed)):
        product_id = str(product_id_raw)
        if day != current_day:
            current_ord = _ordinal(str(day))
            while next_event < len(event_ords) and event_ords[next_event] < current_ord:
                handle(event_ords[next_event])
            current_day = str(day)
        last_day = str(day)
        if product_id not in product_info or value is None:
            continue
        day_ord = _ordinal(str(day))
        d = days.get(product_id)
        if d is None:
            d = array("i")
            w = array("d")
            days[product_id] = d
            values[product_id] = w
        else:
            w = values[product_id]
            if d[-1] == day_ord:
                continue
        d.append(day_ord)
        w.append(float(value))
    if last_day is not None:
        last_ord = _ordinal(last_day)
        while next_event < len(event_ords) and event_ords[next_event] <= last_ord:
            handle(event_ords[next_event])

    meta["last_bar"] = last_day
    result = evaluate_outcomes(
        outcomes,
        snapshots,
        screen_counts=screen_counts,
        unresolved=unresolved,
        horizon_days=horizon_days,
        budget=budget,
        min_signal_outcomes=min_signal_outcomes,
        min_edge_pct=min_edge_pct,
        min_folds=min_folds,
        min_signal_per_fold=min_signal_per_fold,
        require_positive=require_positive,
    )
    result["meta"] = meta
    result["assumptions"] = assumptions.as_dict()
    result["rules"] = {
        "budget": budget,
        "min_price": min_price,
        "min_prints_90": min_prints,
        "max_staleness_days": staleness_days,
        "max_range_position": range_cut,
        "fall_min": fall_min,
        "fall_max": fall_max,
        "min_recovery_gain_pct": min_recovery_gain_pct,
        "fixed_sell_cost": queries.BUY_FIXED_SELL_COST,
        "baseline_min_cards": baseline_min_cards,
        "baseline_quantile": baseline_quantile,
    }
    return result


def run_buy_backtest_job(conn: sqlite3.Connection) -> dict[str, Any]:
    """Scheduler entry point: back-test and store, with a job-ledger row."""
    with db.ingestion_run(conn, RUN_SOURCE, JOB_NAME) as run:
        result = run_buy_backtest(conn)
        run["rows_fetched"] = int(result["signal_rows"]) + int(result["baseline_rows"])
        run["rows_loaded"] = int(result["signal_rows"])
    return result


def run_buy_backtest(
    conn: sqlite3.Connection,
    *,
    snapshots: tuple[str, ...] = SNAPSHOT_DATES,
    horizon_days: int = HORIZON_DAYS,
    budget: float = BUDGET,
    test_version: str = TEST_VERSION,
    **kwargs: Any,
) -> dict[str, Any]:
    """Build, test, store and return the buy-screen back-test."""
    started = time.time()
    evaluated = build_and_evaluate(
        conn,
        snapshots=snapshots,
        horizon_days=horizon_days,
        budget=budget,
        **kwargs,
    )
    overall = evaluated["overall"]
    gate = evaluated["gate"]
    signal = overall["signal"]
    baseline = overall["baseline"]
    assumptions = evaluated.get("assumptions") or economics.DEFAULT_ASSUMPTIONS.as_dict()
    rules = evaluated.get("rules") or {"budget": budget}
    details = {
        "test_version": test_version,
        "screen": {
            "budget": budget,
            "text": (
                "Rule: the price fell 15% to 50% over 90 prints, it sits in the lowest "
                "third of the card's own 365-day range, the card printed at least 10 "
                "times in the last 90 days, the newest price was observed within 14 "
                f"days, and it costs ${MIN_PRICE:.0f} to ${budget:,.0f}. Fee rule: if "
                "the price returned to its 90-print-ago level, the sale would gain at "
                f"least {MIN_RECOVERY_GAIN_PCT:.0f}% after the "
                f"{assumptions['sell_fee_pct'] * 100:.2f}% + "
                f"${assumptions['sell_fee_fixed']:.2f} sale fee and "
                f"${assumptions['ship_raw']:.2f} shipping. Cheap cards eaten by those "
                "fixed costs are left out."
            ),
            "rules": rules,
            "groups": GROUP_TEXT,
        },
        "costs": {
            **assumptions,
            "text": (
                "Each card is bought at the snapshot's last observed price and sold 90 "
                "days later at its last observed price after the sale fee "
                f"({assumptions['sell_fee_pct'] * 100:.2f}% + "
                f"${assumptions['sell_fee_fixed']:.2f}) and "
                f"${assumptions['ship_raw']:.2f} raw shipping. The return is "
                "(net sale - start price) / start price."
            ),
        },
        "baseline": {
            "text": (
                "The baseline is every other fee-eligible liquid card in the same price "
                f"band: price ${MIN_PRICE:.0f} to ${budget:,.0f}, at least 10 prints in "
                "90 days, observed within 14 days, a recovery gain of at least "
                f"{MIN_RECOVERY_GAIN_PCT:.0f}% after fees, resolved 90 days later, and "
                "not a signal."
            ),
            "groups": GROUP_TEXT,
        },
        "gate": gate,
        "overall": overall,
        "periods": evaluated["periods"],
        "meta": evaluated.get("meta", {}),
        "counts": {
            snapshot: {
                "counts": (evaluated.get("periods") or [])[index].get("counts", {}),
                "unresolved": (evaluated.get("periods") or [])[index].get("unresolved", {}),
            }
            for index, snapshot in enumerate(snapshots)
        },
    }
    stamp = db.utcnow()
    with conn:
        conn.execute("DELETE FROM buy_backtest")
        conn.execute(
            """INSERT INTO buy_backtest
                 (test_version, created_at, budget, horizon_days, passed, signal_rows,
                  baseline_rows, signal_mean_net_return, baseline_mean_net_return,
                  edge_pct, fold_wins, periods, details)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                test_version,
                stamp,
                budget,
                horizon_days,
                1 if evaluated["passed"] else 0,
                int(signal["rows"]),
                int(baseline["rows"]),
                signal["mean_net_return"],
                baseline["mean_net_return"],
                gate["edge_pct"],
                int(gate["fold_wins"]),
                len(snapshots),
                json.dumps(details),
            ),
        )
    result = {
        "test_version": test_version,
        "created_at": stamp,
        "budget": budget,
        "horizon_days": horizon_days,
        "passed": bool(evaluated["passed"]),
        "signal_rows": int(signal["rows"]),
        "baseline_rows": int(baseline["rows"]),
        "signal_mean_net_return": signal["mean_net_return"],
        "baseline_mean_net_return": baseline["mean_net_return"],
        "edge_pct": gate["edge_pct"],
        "fold_wins": gate["fold_wins"],
        "periods": len(snapshots),
        "reason": gate["reason"],
        "details": details,
        "seconds": round(time.time() - started, 1),
    }
    log.info("buy screen back-test: %s", {k: v for k, v in result.items() if k != "details"})
    return result
