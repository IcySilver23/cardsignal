"""The observation grid and its v1 indicators, against hand-computed values."""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from packages.indicators import (
    bands,
    build_series,
    change,
    levels,
    macd,
    max_drawdown,
    print_density,
    range_position,
    rsi,
    sma,
    summarise,
    volatility,
)


def bar(day: str, value: float | None, *, carried: bool = False, staleness: int = 0) -> dict:
    return {
        "bar_date": day,
        "agg_market": value,
        "currency": "USD",
        "n_observations": 1,
        "staleness_days": staleness,
        "is_interpolated": 1 if carried else 0,
    }


def series_from(values: list[float], *, step_days: int = 1, start: str = "2026-01-01", carried_days: int = 0):
    """A series of daily prints, optionally followed by `carried_days` of no publication."""
    rows = []
    day = date.fromisoformat(start)
    for value in values:
        rows.append(bar(day.isoformat(), value))
        day += timedelta(days=step_days)
    for i in range(carried_days):
        rows.append(bar(day.isoformat(), values[-1], carried=True, staleness=i + 1))
        day += timedelta(days=1)
    return build_series(rows)


class TestBuildSeries:
    def test_carried_rows_are_charted_but_never_measured(self):
        rows = [
            bar("2026-01-01", 10.0),
            bar("2026-01-02", 10.0, carried=True),
            bar("2026-01-03", 12.0),
        ]
        series = build_series(rows)
        assert [point.date for point in series.calendar] == ["2026-01-01", "2026-01-02", "2026-01-03"]
        assert [point.date for point in series.obs] == ["2026-01-01", "2026-01-03"]
        assert series.calendar[1].state == "carried"

    def test_a_repeated_publication_is_flat_and_still_a_print(self):
        series = series_from([10.0, 10.0, 11.0])
        assert [point.state for point in series.obs] == ["observed", "flat", "observed"]
        assert len(series.obs) == 3

    def test_days_since_prev_counts_calendar_days(self):
        series = series_from([10.0, 11.0], step_days=7)
        assert series.obs[1].days_since_prev == 7

    def test_rows_without_a_price_are_skipped(self):
        series = build_series([bar("2026-01-01", None), bar("2026-01-02", 5.0)])
        assert len(series.calendar) == 1
        assert series.last == 5.0

    def test_empty_series_is_empty_not_an_error(self):
        series = build_series([])
        assert series.obs == [] and series.last is None


class TestChange:
    def test_thirty_prints_of_change(self):
        # 31 prints from 100 to 130 is +30% across 30 prints.
        values = [100 + i for i in range(31)]
        result = change(series_from(values), 30)
        assert result["value"] == pytest.approx(30.0, abs=0.01)
        assert result["n_obs"] == 31
        assert result["from"]["value"] == 100
        assert result["to"]["value"] == 130
        assert result["span_days"] == 30

    def test_below_the_minimum_is_warming_up_with_no_value(self):
        result = change(series_from([100.0, 101.0, 102.0]), 30)
        assert result["value"] is None
        assert result["validity"] == "warming_up"
        assert "3 of 31" in result["reason"]

    def test_a_stale_tail_is_flagged(self):
        # Three prints, then forty days without a publication: real but old.
        series = series_from([100.0, 110.0, 121.0], carried_days=40)
        result = change(series, 2)
        assert result["value"] == pytest.approx(21.0, abs=0.01)
        assert result["validity"] == "stale"
        assert result["staleness_days"] == 40


class TestRangeAndDrawdown:
    def test_range_position_is_zero_at_the_low_and_one_at_the_high(self):
        values = [80.0, 80.0, 100.0, 90.0, 80.0, 85.0, 95.0, 100.0, 90.0, 85.0, 90.0, 95.0, 90.0]
        result = range_position(series_from(values), 365)
        assert result["low"] == 80.0 and result["high"] == 100.0
        assert result["value"] == pytest.approx(0.5, abs=0.001)
        assert result["distance_from_high"] == pytest.approx(-10.0, abs=0.01)

    def test_range_position_needs_twelve_prints(self):
        result = range_position(series_from([10.0, 12.0, 11.0]), 365)
        assert result["value"] is None and result["validity"] == "warming_up"

    def test_max_drawdown_is_peak_to_trough(self):
        # 100 -> 120 -> 90 is a 25% fall from the 120 peak.
        values = [100.0] * 10 + [120.0] * 5 + [90.0] * 20
        result = max_drawdown(series_from(values), 90)
        assert result["value"] == pytest.approx(-25.0, abs=0.01)
        assert result["peak"]["value"] == 120.0 and result["trough"]["value"] == 90.0

    def test_a_rising_series_has_no_drawdown(self):
        result = max_drawdown(series_from([float(i) for i in range(100, 140)]), 90)
        assert result["value"] == 0.0


class TestLevels:
    def _v_series(self):
        # A price that visits 50 three times (a support) and 108 three times
        # (a resistance), five days between prints so the touches span months.
        values = [
            100, 96, 92, 88, 50, 88, 92, 96, 100, 104, 108, 104,
            100, 96, 92, 88, 51, 88, 92, 96, 100, 104, 108, 104,
            100, 96, 92, 88, 50, 88, 92, 96, 100, 104, 108, 104,
            100, 96, 92, 88, 86,
        ]
        return series_from([float(value) for value in values], step_days=5)

    def test_support_and_resistance_sit_either_side_of_the_last_print(self):
        result = levels(self._v_series())
        assert result["support"]["price"] == pytest.approx(50, abs=1)
        assert result["resistance"]["price"] == pytest.approx(108, abs=1)
        assert result["support"]["touches"] == 3
        assert result["support"]["status"] == "confirmed"

    def test_two_touches_is_a_candidate_never_a_level(self):
        values = [100, 96, 92, 88, 50, 88, 92, 96, 100, 104, 108, 104, 100, 96, 92, 88, 50, 88, 92, 96, 100, 86]
        result = levels(series_from([float(v) for v in values], step_days=5))
        support = result["support"]
        assert support is None or support["status"] == "candidate"

    def test_a_short_history_has_no_levels(self):
        result = levels(series_from([10.0, 11.0, 10.5]))
        assert result["levels"] == [] and result["validity"] == "warming_up"
        assert result["support"] is None and result["resistance"] is None


class TestPrintDensity:
    def test_median_and_max_gap(self):
        rows = [bar("2026-01-01", 10.0), bar("2026-01-02", 10.5), bar("2026-01-03", 11.0), bar("2026-03-01", 12.0)]
        result = print_density(build_series(rows), 365)
        assert result["prints"] == 4
        assert result["median_gap_days"] == 1
        assert result["max_gap_days"] == 57
        assert result["irregular"] is True

    def test_an_even_series_is_not_irregular(self):
        result = print_density(series_from([float(i) for i in range(10, 20)]), 365)
        assert result["irregular"] is False


class TestOscillators:
    def test_sma_is_the_mean_of_prints(self):
        series = series_from([10.0] * 19 + [30.0])
        assert sma(series, 20)["value"] == pytest.approx(11.0)
        assert sma(series, 20)["n_obs"] == 20

    def test_sma_below_its_minimum_is_warming_up(self):
        result = sma(series_from([10.0] * 5), 20)
        assert result["value"] is None and result["validity"] == "warming_up"

    def test_rsi_of_a_series_that_only_rises_is_100(self):
        result = rsi(series_from([float(100 + i) for i in range(40)]))
        assert result["value"] == 100.0

    def test_rsi_of_a_series_that_only_falls_is_zero(self):
        result = rsi(series_from([float(140 - i) for i in range(40)]))
        assert result["value"] == 0.0

    def test_rsi_needs_twice_its_period(self):
        result = rsi(series_from([float(100 + (i % 5)) for i in range(20)]))
        assert result["value"] is None
        assert "20 of 28" in result["reason"]

    def test_macd_is_suppressed_below_78_prints(self):
        result = macd(series_from([float(100 + (i % 5)) for i in range(70)]))
        assert result["value"] is None and result["validity"] == "warming_up"

    def test_macd_of_a_flat_series_is_zero(self):
        result = macd(series_from([50.0] * 120))
        assert result["value"] == pytest.approx(0.0, abs=1e-9)
        assert result["histogram"] == pytest.approx(0.0, abs=1e-9)

    def test_bands_bracket_the_prints(self):
        result = bands(series_from([10.0, 12.0] * 20), 20)
        assert result["lower"] < result["mean"] < result["upper"]
        assert 0 <= result["position"] <= 100

    def test_a_flat_series_has_zero_width_bands_not_a_breakout(self):
        result = bands(series_from([10.0] * 40), 20)
        assert result["upper"] == result["lower"] == 10.0
        assert result["position"] is None

    def test_volatility_is_per_print_and_zero_when_flat(self):
        assert volatility(series_from([10.0] * 40), 30)["value"] == 0.0
        alternating = volatility(series_from([100.0, 101.0] * 20), 30)
        assert alternating["value"] == pytest.approx(0.995, abs=0.05)


class TestSummarise:
    def test_every_indicator_carries_its_metadata(self):
        result = summarise(series_from([float(100 + (i % 7)) for i in range(200)]))
        assert result["grid"]["kind"] == "observation"
        assert result["grid"]["n_points"] == 200
        for name in (
            "prints_90d", "change_30", "change_90", "change_180", "sma_20", "sma_50",
            "rsi_14", "macd", "bands_20", "volatility_30", "range_365", "drawdown_90", "levels",
        ):
            payload = result[name]
            assert {"n_obs", "span_days", "staleness_days", "validity", "role", "irregular"} <= set(payload)
            assert payload["role"] == "display"

    def test_a_hundred_print_history_cannot_claim_a_180_print_change(self):
        result = summarise(series_from([float(100 + (i % 5)) for i in range(100)]))
        assert result["change_30"]["validity"] == "ok"
        assert result["change_180"]["validity"] == "warming_up"
        assert result["change_180"]["value"] is None
