"""The direction model: samples from resolved outcomes, a card split, and the gate.

A rise or sink call may appear on a card only when that direction beat the base rate on
cards the model had not seen. These tests cover the three pieces that decide that: the
historical features and outcome, the fit and out-of-sample back-test, and the store/API
surface that refuses to publish a call for a direction that did not pass the gate.
"""

from __future__ import annotations

import hashlib
import json
import math
from array import array
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from packages.common import db
from packages.indicators import build_series, summarise
from services.api import main, queries
from services.workers import forecast

NOW = "2026-12-15T00:00:00Z"


def add_set(conn, set_id: str = "sv01", name: str = "Set sv01") -> None:
    conn.execute(
        """INSERT OR IGNORE INTO card_set (set_id, game_id, lang, name, metadata_source, updated_at)
           VALUES (?,'pokemon','en',?,'tcgdex_meta',?)""",
        (set_id, name, NOW),
    )


def add_card(conn, name: str, *, set_id: str = "sv01", local_id: str = "001",
             variant: str = "normal") -> str:
    add_set(conn, set_id)
    key = f"pokemon:en:{set_id}:{local_id}:{variant}"
    conn.execute(
        """INSERT INTO card
             (card_key, game_id, set_id, lang, local_id, name, variant, rarity,
              image_url, metadata_source, metadata_confidence, created_at, updated_at)
           VALUES (?, 'pokemon', ?, 'en', ?, ?, ?, 'Common', ?, 'tcgdex_meta', 1.0, ?, ?)""",
        (key, set_id, local_id, name, variant, f"https://img/{key}.webp", NOW, NOW),
    )
    return key


def add_product(conn, card_key: str, *, product_id: str | None = None) -> str:
    product_id = product_id or f"tcgcsv_archive:{card_key.replace(':', '-')}:Holofoil"
    _, external_id, printing = product_id.split(":")
    conn.execute(
        """INSERT INTO market_product
             (product_id, source_id, external_id, card_key, printing, mapping_status,
              mapping_method, mapping_confidence, product_type, first_seen_at, last_seen_at)
           VALUES (?, 'tcgcsv_archive', ?, ?, ?, 'mapped', 'id', 1.0, 'raw', ?, ?)""",
        (product_id, external_id, card_key, printing, NOW, NOW),
    )
    return product_id


def add_bar(conn, product_id: str, day: date, value: float) -> None:
    conn.execute(
        """INSERT OR REPLACE INTO daily_bar
             (product_id, bar_date, agg_market, currency, n_observations,
              staleness_days, is_interpolated, bar_source)
           VALUES (?, ?, ?, 'USD', 1, 0, 0, 'derived')""",
        (product_id, day.isoformat(), value),
    )


def add_signal(conn, card_key: str, product_id: str, *, asof: str = "2026-11-30",
               price: float = 20.0, change_30: float | None = 1.0,
               change_90: float | None = 2.0, range_365: float | None = 0.5,
               vol_30: float | None = 1.0, prints_90: int | None = 90) -> None:
    conn.execute(
        """INSERT OR REPLACE INTO card_signal
             (card_key, product_id, asof, price, change_30, change_90, change_180,
              range_365, high_365, low_365, drawdown_90, sma_20, sma_50, rsi_14, vol_30,
              support_price, support_status, resistance_price, resistance_status,
              prints_90, median_gap_days, staleness_days, set_id, rarity,
              set_median_90, set_pct_90, rarity_median_90, rarity_pct_90, computed_at)
           VALUES (?, ?, ?, ?, ?, ?, NULL, ?, 30, 10, 0, 20, 20, 50, ?,
                   NULL, NULL, NULL, NULL, ?, 1, 0, 'sv01', 'Common', NULL, NULL, NULL, NULL, ?)""",
        (
            card_key, product_id, asof, price, change_30, change_90, range_365,
            vol_30, prints_90, NOW,
        ),
    )


def make_daily_card(conn, index: int, *, start: float = 20.0, slope: float = 0.02) -> str:
    """One card with daily bars from 2024-02-08 to 2026-11-30."""
    key = add_card(conn, f"Card {index}", local_id=f"{index:03d}")
    product = add_product(conn, key)
    day = date(2024, 2, 8)
    end = date(2026, 11, 30)
    n = 0
    while day <= end:
        value = round(start + slope * (n % 180), 2)
        add_bar(conn, product, day, max(1.0, value))
        day += timedelta(days=1)
        n += 1
    add_signal(conn, key, product, price=start, change_30=1.0, change_90=2.0,
               range_365=0.4, vol_30=0.5, prints_90=91)
    return key


# ── samples from history ────────────────────────────────────────────────────


def test_a_sample_carries_the_same_features_the_card_page_shows(conn):
    key = add_card(conn, "Mareep")
    product = add_product(conn, key)
    start = date(2024, 5, 1)
    snapshot = date(2025, 6, 1)
    day = start
    value = 50.0
    expected_rows: list[dict] = []
    while day <= snapshot:
        # A gentle, varying path so range and volatility are both defined.
        value = round(50.0 + 5.0 * math.sin((day - start).days / 30.0), 2)
        add_bar(conn, product, day, value)
        expected_rows.append({
            "bar_date": day.isoformat(), "agg_market": value, "currency": "USD",
            "n_observations": 1, "staleness_days": 0, "is_interpolated": 0,
        })
        day += timedelta(days=1)
    # The 90 days after the snapshot settle at 125% of the snapshot's own last print.
    snapshot_price = expected_rows[-1]["agg_market"]
    while day <= date(2025, 8, 30):
        add_bar(conn, product, day, round(snapshot_price * 1.25, 2))
        day += timedelta(days=1)
    add_signal(conn, key, product)
    conn.commit()

    built = forecast.build_samples(conn, snapshots=("2025-06-01",))

    assert built["snapshots"]["2025-06-01"] == 1
    assert built["resolved"]["2025-06-01"] == 1
    sample = built["samples"][0]
    shown = summarise(build_series(expected_rows))
    assert sample["card_key"] == key
    assert sample["start_date"] == "2025-06-01"
    assert sample["start_price"] == pytest.approx(snapshot_price)
    assert sample["outcome"] == pytest.approx(25.0)
    assert sample["change_30"] == shown["change_30"]["value"]
    assert sample["change_90"] == shown["change_90"]["value"]
    assert sample["range_365"] == shown["range_365"]["value"]
    assert sample["vol_30"] == shown["volatility_30"]["value"]
    assert sample["prints_90"] == shown["prints_90d"]["prints"]
    assert "rel_change_90" in sample and "pct_c30" in sample and "market_breadth_90" in sample
    assert len(forecast.feature_values(sample)) == len(forecast.FEATURES)


def test_a_sample_resolves_with_the_last_print_within_staleness_of_the_horizon(conn):
    key = add_card(conn, "Mareep")
    product = add_product(conn, key)
    day = date(2024, 5, 1)
    last = date(2025, 6, 1) + timedelta(days=85)  # 5 days before the 90-day horizon
    n = 0
    while day <= last:
        add_bar(conn, product, day, round(20.0 + 5.0 * math.sin(n / 30.0), 2))
        day += timedelta(days=1)
        n += 1
    add_signal(conn, key, product)
    conn.commit()

    built = forecast.build_samples(conn, snapshots=("2025-06-01",))

    assert built["snapshots"]["2025-06-01"] == 1
    assert built["resolved"]["2025-06-01"] == 1
    assert len(built["samples"]) == 1
    assert built["samples"][0]["end_date"] == last.isoformat()


def test_current_features_are_captured_when_the_signal_is_after_the_last_bar(conn):
    key = add_card(conn, "Mareep")
    product = add_product(conn, key)
    day = date(2024, 5, 1)
    n = 0
    while day <= date(2025, 6, 1):
        add_bar(conn, product, day, round(20.0 + 5.0 * math.sin(n / 30.0), 2))
        day += timedelta(days=1)
        n += 1
    add_signal(conn, key, product, price=20.0, asof="2025-06-01")
    conn.commit()

    built = forecast.build_samples(conn, snapshots=(), current_asof="2025-06-05")

    assert built["snapshots"] == {}
    assert key in built["current"]
    assert built["current"][key]["stale_days"] == 4


def test_a_sample_without_a_resolved_future_is_not_fitted_on(conn):
    for index in range(3):
        key = add_card(conn, f"Card {index}", local_id=f"{index:03d}")
        product = add_product(conn, key)
        day = date(2024, 5, 1)
        n = 0
        while day <= date(2025, 8, 10):  # stops 20 days before the 90-day horizon
            add_bar(conn, product, day, 20.0 + (n % 40))
            day += timedelta(days=1)
            n += 1
        add_signal(conn, key, product)
    conn.commit()

    built = forecast.build_samples(conn, snapshots=("2025-06-01",))

    assert built["snapshots"]["2025-06-01"] == 3
    assert built["samples"] == []  # the last future print is 20 days old, past the 14-day limit


# ── the model and the gate ──────────────────────────────────────────────────


def _samples(count: int, *, signal: bool, constant_outcome: float | None = None) -> list[dict]:
    rows: list[dict] = []
    snaps = list(forecast.SNAPSHOT_DATES)
    for index in range(count):
        key = f"pokemon:en:sv01:{index:04d}:normal"
        change_90 = float((index % 41) - 20)
        change_30 = float((index % 17) - 8)
        if constant_outcome is not None:
            outcome = constant_outcome
        elif signal:
            outcome = 10.0 * change_90 + 0.5 * change_30
        else:
            # No relationship to the features: the sign is a hash of the row index.
            bit = hashlib.sha1(f"noise-{index}".encode()).digest()[0] % 2
            outcome = 20.0 if bit == 0 else -20.0
        rng = (index % 10) / 10
        vol = 1.0 + (index % 5) * 0.5
        rows.append({
            "card_key": key,
            "product_id": f"p:{index}",
            "set_id": "sv01",
            "snapshot": snaps[index % len(snaps)],
            "start_date": "2025-01-01",
            "start_price": 20.0,
            "end_date": "2025-04-01",
            "end_price": 20.0 * (1 + outcome / 100),
            "outcome": outcome,
            "change_30": change_30,
            "change_60": change_90 * 0.7,
            "change_90": change_90,
            "change_180": change_90 * 1.2,
            "ret_365d": change_90 * 1.5,
            "range_365": rng,
            "vol_30": vol,
            "vol_90": vol * 1.1,
            "prints_90": 91,
            "prints_30": 30,
            "prints_180": 160,
            "sma_ratio20": change_30 * 0.1,
            "sma_ratio50": change_90 * 0.1,
            "sma_ratio100": change_90 * 0.15,
            "ma_cross": change_30 * 0.05,
            "sma20_slope": change_30 * 0.2,
            "rsi_centered": change_30 / 40,
            "macd_line": change_30 * 0.01,
            "macd_hist": change_30 * 0.005,
            "boll_z": change_30 / 20,
            "drawdown_90": min(0.0, change_90 * 0.3),
            "up_share_30": 0.5,
            "up_share_90": 0.5,
            "changed_share_90": 0.8,
            "median_gap": 1.0,
            "max_gap": 3.0,
            "high365_dist": min(0.0, change_90 * 0.2),
            "low365_dist": max(0.0, change_90 * 0.2 + 5.0),
            "high60_dist": min(0.0, change_30 * 0.2),
            "low60_dist": max(0.0, change_30 * 0.2 + 3.0),
            "high120_dist": min(0.0, change_90 * 0.1),
            "low120_dist": max(0.0, change_90 * 0.1 + 4.0),
            "slope30": change_30 * 0.2,
            "slope90": change_90 * 0.1,
            "r2_30": 0.5,
            "r2_90": 0.5,
            "stale_days": 0,
            "rel_change_90": change_90 * 0.5,
            "rel_set_90": change_90 * 0.4,
            "pct_change_90": (index % 100) / 100,
            "market_breadth_90": 0.5,
            "market_median_90": 0.0,
            "rel_c30": change_30 * 0.1,
            "pct_c30": (index % 97) / 97,
            "rel_c60": change_90 * 0.05,
            "pct_c60": (index % 89) / 89,
            "rel_vol30": 0.1,
            "pct_vol30": 0.5,
            "rel_rng": 0.1,
            "pct_rng": rng,
            "rel_prints": 0.0,
            "pct_prints": 0.5,
            "rel_sma50": change_90 * 0.05,
            "pct_sma50": (index % 83) / 83,
        })
    return rows


def test_the_split_is_by_card_so_no_card_is_fitted_and_tested():
    rows = _samples(200, signal=True)
    train, test = forecast.split_samples(rows)
    train_cards = {row["card_key"] for row in train}
    test_cards = {row["card_key"] for row in test}
    assert len(train_cards) + len(test_cards) == 200
    assert train_cards.isdisjoint(test_cards)
    assert len(train_cards) > 0 and len(test_cards) > 0
    again_train, again_test = forecast.split_samples(rows)
    assert [r["card_key"] for r in again_train] == [r["card_key"] for r in train]
    assert [r["card_key"] for r in again_test] == [r["card_key"] for r in test]


def test_the_branch_is_right_when_the_model_beats_the_base_out_of_sample():
    rows = _samples(4000, signal=True)
    train, test = forecast.split_samples(rows)
    model = forecast.fit_logistic(train)

    result = forecast.evaluate(train, test, model)

    for scope in ("rise", "sink"):
        part = result["scopes"][scope]
        assert part["passes"] is True, scope
        assert part["rows"] >= forecast.MIN_CALLS
        assert part["hit_rate"] > part["base_rate"]
        assert part["lift_pp"] >= forecast.MIN_LIFT_PP
        assert part["fold_wins"] >= forecast.MIN_FOLDS
    assert set(result["published_slices"]) == {"rise", "sink"}


def test_a_noise_model_and_a_constant_model_do_not_clear_the_gate():
    rows = _samples(4000, signal=False)
    train, test = forecast.split_samples(rows)
    noise = forecast.evaluate(train, test, forecast.fit_logistic(train))
    assert noise["published_slices"] == []

    rows = _samples(4000, signal=False, constant_outcome=10.0)
    train, test = forecast.split_samples(rows)
    constant = forecast.evaluate(train, test, forecast.fit_logistic(train))
    assert constant["published_slices"] == []


def test_the_chance_of_a_rise_sets_the_direction():
    assert forecast.call_direction(0.60) == "rise"
    assert forecast.call_direction(0.75) == "rise"
    assert forecast.call_direction(0.50) == "sink"
    assert forecast.call_direction(0.20) == "sink"
    assert forecast.call_direction(0.55) == "none"
    rows = _samples(500, signal=True)
    model = forecast.fit_logistic(rows)
    for row in rows[:20]:
        assert 0.0 <= forecast.predict_probability(model, row) <= 1.0


def test_a_sample_and_a_signal_row_produce_the_same_feature_vector():
    sample = _samples(1, signal=True)[0]
    row = dict(sample)
    row.pop("start_price")
    row["price"] = sample["start_price"]
    assert len(forecast.feature_values(sample)) == len(forecast.FEATURES) == 69
    assert forecast.feature_values(sample) == forecast.feature_values(row)


def test_market_terms_are_clamped_to_the_fit_range():
    rows = _samples(500, signal=True)
    model = forecast.fit_logistic(rows)
    assert set(model["ranges"]) == set(forecast.MARKET_RANGE_FEATURES)
    base = _samples(1, signal=True)[0]
    for name in forecast.MARKET_RANGE_FEATURES:
        model["weights"] = dict(model["weights"])
        model["weights"][name] = 2.0
        low, high = model["ranges"][name]
        mean = model["means"][name]
        scale = model["scales"][name]
        for edge, outside in ((low, low - 3.0), (high, high + 3.0)):
            at_edge = dict(base)
            at_edge[name] = mean + scale * edge
            beyond = dict(base)
            beyond[name] = mean + scale * outside
            assert forecast.predict_probability(model, beyond) == pytest.approx(
                forecast.predict_probability(model, at_edge)
            )
            unclamped = dict(model)
            unclamped.pop("ranges")
            assert forecast.predict_probability(unclamped, beyond) != pytest.approx(
                forecast.predict_probability(unclamped, at_edge)
            )


# ── the store and the card payload ──────────────────────────────────────────


def _store_model(conn, *, published_slices=("rise", "sink"), test_rows=1000, test_cards=300) -> str:
    scopes = {
        "rise": {
            "rows": test_rows, "cards": test_cards, "hit_rate": 0.75, "base_rate": 0.74,
            "lift_pp": 1.3, "fold_wins": 5, "periods": 5, "passes": "rise" in published_slices,
        },
        "sink": {
            "rows": 350, "cards": 300, "hit_rate": 0.42, "base_rate": 0.26,
            "lift_pp": 16.7, "fold_wins": 5, "periods": 5, "passes": "sink" in published_slices,
        },
    }
    details = {
        "target": "rise or sink over 90 days",
        "method": "logistic regression on market movement",
        "split": {
            "by": "card_key", "train_cards": 700, "test_cards": test_cards,
            "train_rows": 2400, "test_rows": test_rows,
        },
        "samples": {"snapshots": ["2025-09-01", "2025-12-01"]},
        "thresholds": {"rise_min_probability": 0.6, "sink_max_probability": 0.5},
        "gate": {
            "min_calls": 250, "min_lift_pp": 1.0, "min_folds": 4, "periods": 5,
            "min_fold_calls": 25, "text": "The gate rule.",
            "scopes": scopes,
            "published_slices": list(published_slices),
        },
        "rules": {"staleness_days": 14, "min_prints_90": 10, "min_price": 1.0},
        "current": {
            "data_asof": "2026-11-30", "cards_total": 2, "eligible": 1, "published": 0,
            "stored": 0, "by_direction": {"rise": 1, "sink": 0, "none": 0}, "excluded": {},
        },
    }
    conn.execute(
        """INSERT OR REPLACE INTO forecast_model
             (model_version, created_at, method, horizon_days, features, coefficients, details)
           VALUES ('test-model', ?, 'logistic_direction', 90, ?, ?, ?)""",
        (
            NOW,
            json.dumps(list(forecast.FEATURES)),
            json.dumps({"intercept": 0.1, "weights": {}, "means": {}, "scales": {}}),
            json.dumps(details),
        ),
    )
    conn.executemany(
        """INSERT OR REPLACE INTO forecast_backtest
             (model_version, scope, period, rows, cards, hit_rate, base_rate, lift_pp)
           VALUES ('test-model', ?, 'all', ?, ?, ?, ?, ?)""",
        [
            (scope, part["rows"], part["cards"], part["hit_rate"], part["base_rate"], part["lift_pp"])
            for scope, part in scopes.items()
        ],
    )
    conn.commit()
    return "test-model"


def test_a_card_shows_a_call_only_when_its_row_was_published(conn):
    key = add_card(conn, "Mareep")
    product = add_product(conn, key)
    add_signal(conn, key, product, price=20.0, asof="2026-11-30")
    _store_model(conn, published_slices=("rise", "sink"))
    conn.execute(
        """INSERT INTO card_forecast
             (card_key, model_version, asof, price, probability_rise, direction, computed_at)
           VALUES (?, 'test-model', '2026-11-30', 20.0, 0.82, 'rise', ?)""",
        (key, NOW),
    )
    conn.commit()

    card = queries.card_detail(conn, key)

    assert card["forecast"]["status"] == "published"
    assert card["forecast"]["prediction"]["direction"] == "rise"
    assert card["forecast"]["prediction"]["probability_rise"] == 0.82
    assert card["forecast"]["prediction"]["probability_sink"] == pytest.approx(0.18)
    assert card["forecast"]["reason"] is None


def test_a_card_between_the_lines_gets_no_clear_direction(conn):
    key = add_card(conn, "Mareep")
    product = add_product(conn, key)
    add_signal(conn, key, product, price=20.0, asof="2026-11-30")
    _store_model(conn, published_slices=("rise", "sink"))
    conn.execute(
        """INSERT INTO card_forecast
             (card_key, model_version, asof, price, probability_rise, direction, computed_at)
           VALUES (?, 'test-model', '2026-11-30', 20.0, 0.55, 'none', ?)""",
        (key, NOW),
    )
    conn.commit()

    f = queries.forecast_for(conn, key)

    assert f["status"] == "no_call"
    assert f["prediction"]["direction"] == "none"
    assert "no clear direction" in f["reason"]
    assert "55.0%" in f["reason"]


def test_a_card_without_a_published_row_gets_the_refusal_not_a_call(conn):
    key = add_card(conn, "Mareep")
    product = add_product(conn, key)
    add_signal(conn, key, product, price=20.0, asof="2026-11-30")
    _store_model(conn, published_slices=())

    card = queries.card_detail(conn, key)

    f = card["forecast"]
    assert f["status"] == "refused"
    assert f["prediction"] is None
    assert "did not pass the gate" in f["reason"]
    assert "75.0%" in f["reason"] and "74.0%" in f["reason"]
    assert f["eligibility"]["eligible"] is True


def test_a_card_missing_the_model_inputs_says_which_ones(conn):
    key = add_card(conn, "Mareep")
    product = add_product(conn, key)
    add_signal(conn, key, product, price=0.4, asof="2026-11-01", prints_90=4)
    _store_model(conn, published_slices=("rise", "sink"))

    f = queries.forecast_for(conn, key)

    assert f["status"] == "refused"
    assert f["prediction"] is None
    assert f["eligibility"]["eligible"] is False
    missing = " ".join(f["eligibility"]["missing"])
    assert "prints in the last 90 days" in missing
    assert "$1.00" in missing
    assert "newest price" in missing


def test_the_forecast_report_names_the_gate_and_the_backtest(conn):
    _store_model(conn, published_slices=())

    report = queries.forecast_report(conn)

    assert report["status"] == "refused"
    assert report["scope_evidence"]["rise"]["hit_rate"] == 0.75
    assert report["backtest"]["rise"]["overall"]["rows"] == 1000
    assert report["thresholds"]["rise_min_probability"] == 0.6


def test_forecast_cards_orders_by_chance_and_reports_the_direction(conn):
    _store_model(conn, published_slices=("rise", "sink"))
    rows = [
        ("A", "001", 0.70, "rise"),
        ("B", "002", 0.95, "rise"),
        ("C", "003", 0.20, "sink"),
        ("D", "004", 0.45, "sink"),
    ]
    for name, local_id, probability, direction in rows:
        key = add_card(conn, name, local_id=local_id)
        product = add_product(conn, key)
        add_signal(conn, key, product, price=20.0, asof="2026-11-30")
        conn.execute(
            """INSERT INTO card_forecast
                 (card_key, model_version, asof, price, probability_rise, direction, computed_at)
               VALUES (?, 'test-model', '2026-11-30', 20.0, ?, ?, ?)""",
            (key, probability, direction, NOW),
        )
    conn.commit()

    rise = queries.forecast_cards(conn, "rise", 10, 0)
    sink = queries.forecast_cards(conn, "sink", 10, 0)

    assert rise["total"] == 2
    assert [row["name"] for row in rise["results"]] == ["B", "A"]
    assert sink["total"] == 2
    assert [row["name"] for row in sink["results"]] == ["C", "D"]
    assert sink["results"][0]["probability_sink"] == pytest.approx(0.8)


def test_the_forecast_routes_serve_the_report_and_the_cards(conn):
    key = add_card(conn, "Mareep")
    product = add_product(conn, key)
    add_signal(conn, key, product, price=20.0, asof="2026-11-30")
    _store_model(conn, published_slices=("rise", "sink"))
    conn.execute(
        """INSERT INTO card_forecast
             (card_key, model_version, asof, price, probability_rise, direction, computed_at)
           VALUES (?, 'test-model', '2026-11-30', 20.0, 0.82, 'rise', ?)""",
        (key, NOW),
    )
    conn.commit()
    path = conn.execute("PRAGMA database_list").fetchone()["file"]

    def test_connection():
        request_conn = db.connect(path, readonly=True)
        try:
            yield request_conn
        finally:
            request_conn.close()

    main.app.dependency_overrides[main.get_conn] = test_connection
    try:
        with TestClient(main.app) as client:
            report = client.get("/api/v1/forecast")
            cards = client.get("/api/v1/forecast/cards?direction=rise")
            bad = client.get("/api/v1/forecast/cards?direction=sideways")
    finally:
        main.app.dependency_overrides.clear()
    assert report.status_code == 200
    assert report.json()["status"] == "published"
    assert report.json()["scope_evidence"]["rise"]["rows"] == 1000
    assert cards.status_code == 200
    assert cards.json()["total"] == 1
    assert cards.json()["results"][0]["direction"] == "rise"
    assert bad.status_code == 400


def test_catalogue_and_showcase_rows_carry_the_forecast_direction(conn):
    keys = [
        add_card(conn, "Card A", local_id="001"),
        add_card(conn, "Card B", local_id="002"),
        add_card(conn, "Card C", local_id="003"),
    ]
    _store_model(conn, published_slices=("rise", "sink"))
    conn.executemany(
        """INSERT INTO card_forecast
             (card_key, model_version, asof, price, probability_rise, direction, computed_at)
           VALUES (?, 'test-model', '2026-11-30', 20.0, ?, ?, ?)""",
        [(keys[0], 0.82, "rise", NOW), (keys[1], 0.55, "none", NOW)],
    )
    conn.commit()

    page = queries.catalogue_page(conn, limit=10, order="name")
    by_name = {row["name"]: row for row in page["results"]}
    assert by_name["Card A"]["forecast_direction"] == "rise"
    assert by_name["Card A"]["forecast_probability_rise"] == pytest.approx(0.82)
    assert by_name["Card A"]["forecast_asof"] == "2026-11-30"
    assert by_name["Card B"]["forecast_direction"] == "none"
    assert by_name["Card C"]["forecast_direction"] is None

    showcase = queries.showcase_cards(conn, limit=10)
    shown = next(row for row in showcase if row["card_key"] == keys[0])
    assert shown["forecast_direction"] == "rise"
    assert shown["forecast_probability_rise"] == pytest.approx(0.82)
    assert shown["forecast_asof"] == "2026-11-30"


def test_a_card_with_no_model_says_it_is_not_built(conn):
    key = add_card(conn, "Mareep")
    product = add_product(conn, key)

    card = queries.card_detail(conn, key)

    assert card["forecast"]["status"] == "not_built"
    assert card["forecast"]["prediction"] is None
    assert "No forecast model" in card["forecast"]["reason"]


# ── the whole run on a tiny database ───────────────────────────────────────


def test_the_run_stores_the_model_and_publishes_nothing_when_the_gate_fails(conn):
    for index in range(30):
        make_daily_card(conn, index, start=10.0 + index, slope=0.05 * index)
    conn.commit()

    result = forecast.run_forecast(conn)

    assert result["samples"] > 0
    assert result["published_slices"] == []
    assert result["cards_published"] == 0
    assert conn.execute("SELECT COUNT(*) FROM forecast_model").fetchone()[0] == 1
    stored = queries.forecast_report(conn)
    assert stored["status"] == "refused"
    assert stored["backtest"]["rise"]["overall"] is not None
    coefficients = json.loads(
        conn.execute("SELECT coefficients FROM forecast_model").fetchone()[0]
    )
    assert set(coefficients["ranges"]) == set(forecast.MARKET_RANGE_FEATURES)
    # Every eligible card gets the refusal, and the card_forecast table stays empty.
    assert conn.execute("SELECT COUNT(*) FROM card_forecast").fetchone()[0] == 0
    key = conn.execute("SELECT card_key FROM card_signal ORDER BY card_key LIMIT 1").fetchone()[0]
    card = queries.card_detail(conn, key)
    assert card["forecast"]["status"] == "refused"
    assert card["forecast"]["prediction"] is None


def test_a_new_run_keeps_the_previous_direction_and_counts_changes():
    stamp = "2026-12-15T02:00:00Z"
    old = "2026-12-14T02:00:00Z"
    forecasts = [
        ("a", "m", "2026-12-14", 10.0, 0.8, "rise", stamp),
        ("b", "m", "2026-12-14", 10.0, 0.55, "none", stamp),
        ("c", "m", "2026-12-14", 10.0, 0.2, "sink", stamp),
        ("d", "m", "2026-12-14", 10.0, 0.55, "none", stamp),
    ]
    prior = {
        "a": ("sink", old),
        "b": ("none", old),
        "d": ("rise", old),
    }

    rows, changes = forecast.attach_previous_directions(forecasts, prior)

    assert changes == 2
    assert rows[0][-2:] == ("sink", old)
    assert rows[1][-2:] == ("none", old)
    assert rows[2][-2:] == (None, None)
    assert rows[3][-2:] == ("rise", old)


def test_current_predictions_keep_only_the_published_direction(conn):
    key = add_card(conn, "Mareep")
    product = add_product(conn, key)
    add_signal(conn, key, product, price=20.0, asof="2026-11-30")

    def constant_model(probability: float) -> dict:
        intercept = math.log(probability / (1.0 - probability))
        return {
            "intercept": intercept,
            "weights": {name: 0.0 for name in forecast.FEATURES},
            "means": {name: 0.0 for name in forecast.FEATURES},
            "scales": {name: 1.0 for name in forecast.FEATURES},
            "alpha": forecast.RIDGE_ALPHA,
            "clip": forecast.CLIP,
            "link": "logit",
        }

    days = array("i", [738000 + i for i in range(120)])
    vals = array("d", [20.0 + 0.05 * i + 0.5 * math.sin(i / 5) for i in range(120)])
    feats = forecast._rich_features(days, vals, days[-1], vals[-1], "sv01", 0)
    assert feats is not None
    current = {key: feats}

    rise = forecast.current_predictions(
        conn, constant_model(0.80), [], current_features=current
    )
    assert rise["eligible"] == 1
    assert rise["forecasts"] == []
    assert rise["by_direction"]["rise"] == 1

    published = forecast.current_predictions(
        conn, constant_model(0.80), ["rise"], current_features=current
    )
    assert len(published["forecasts"]) == 1
    row = published["forecasts"][0]
    assert row[0] == key and row[4] == pytest.approx(0.8) and row[5] == "rise"
    assert published["published"] == 1

    sink = forecast.current_predictions(
        conn, constant_model(0.20), ["rise"], current_features=current
    )
    assert sink["forecasts"] == []
    assert sink["by_direction"]["sink"] == 1

    none = forecast.current_predictions(
        conn, constant_model(0.55), ["rise"], current_features=current
    )
    assert len(none["forecasts"]) == 1
    assert none["forecasts"][0][5] == "none"
    assert none["published"] == 0
    assert none["stored"] == 1
