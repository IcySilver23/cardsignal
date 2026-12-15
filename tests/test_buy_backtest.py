"""The buy-screen back-test: 90-day net returns, the baseline and the gate.

The screen marks a card when its fall clears three bars. It earns the word signal only
when its cards' mean net return after sale fees beats the baseline's on resolved 90-day
outcomes. These tests pin the fee arithmetic, the screen rebuild from bars, the gate,
and the rule that the API and page call rows signals only after a passed back-test.
"""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from packages.grading import economics
from services.api import queries
from services.workers import buy_backtest

NOW = "2026-12-15T00:00:00Z"


def add_set(conn, set_id: str = "sv01", name: str = "Set sv01") -> None:
    conn.execute(
        """INSERT OR IGNORE INTO card_set (set_id, game_id, lang, name, metadata_source, updated_at)
           VALUES (?,'pokemon','en',?,'tcgdex_meta',?)""",
        (set_id, name, NOW),
    )


def add_card(conn, name: str, *, set_id: str = "sv01", local_id: str = "001",
             rarity: str = "Common") -> str:
    add_set(conn, set_id)
    key = f"pokemon:en:{set_id}:{local_id}:normal"
    conn.execute(
        """INSERT INTO card
             (card_key, game_id, set_id, lang, local_id, name, variant, rarity,
              metadata_source, metadata_confidence, created_at, updated_at)
           VALUES (?,'pokemon',?,'en',?,?,'normal',?, 'tcgdex_meta', 1.0, ?, ?)""",
        (key, set_id, local_id, name, rarity, NOW, NOW),
    )
    return key


def add_signal_row(
    conn,
    card_key: str,
    product_id: str,
    *,
    price: float = 20.0,
    change_90: float = 0.0,
    range_365: float = 0.2,
    prints_90: int = 25,
    staleness_days: int = 1,
) -> None:
    conn.execute(
        """INSERT OR REPLACE INTO card_signal
             (card_key, product_id, asof, price, change_90, range_365, low_365, high_365,
              prints_90, staleness_days, computed_at)
           VALUES (?, ?, '2026-12-06', ?, ?, ?, 10, 30, ?, ?, ?)""",
        (card_key, product_id, price, change_90, range_365, prints_90, staleness_days, NOW),
    )


def add_product(conn, card_key: str, *, product_id: str) -> None:
    _, external_id, printing = product_id.split(":")
    conn.execute(
        """INSERT INTO market_product
             (product_id, source_id, external_id, card_key, printing, mapping_status,
              mapping_method, mapping_confidence, product_type, first_seen_at, last_seen_at)
           VALUES (?, 'tcgcsv_archive', ?, ?, ?, 'mapped', 'id', 1.0, 'raw', ?, ?)""",
        (product_id, external_id, card_key, printing, NOW, NOW),
    )


def add_bar(conn, product_id: str, day: date, value: float) -> None:
    conn.execute(
        """INSERT OR REPLACE INTO daily_bar
             (product_id, bar_date, agg_market, currency, n_observations,
              staleness_days, is_interpolated, bar_source)
           VALUES (?, ?, ?, 'USD', 1, 0, 0, 'derived')""",
        (product_id, day.isoformat(), value),
    )


def _outcomes(signal: float, baseline: float, *, per_period: int = 20) -> dict:
    outcomes: dict[tuple[str, str], list[float]] = {}
    for snapshot in buy_backtest.SNAPSHOT_DATES:
        outcomes[(snapshot, "signal")] = [signal] * per_period
        outcomes[(snapshot, "baseline")] = [baseline] * 100
        outcomes[(snapshot, "screen_peer")] = [0.0] * 50
    return outcomes


def test_the_gate_passes_only_when_signals_beat_the_baseline_and_make_money():
    passing = buy_backtest.evaluate_outcomes(
        _outcomes(5.0, -10.0), buy_backtest.SNAPSHOT_DATES
    )
    losing_to_baseline = buy_backtest.evaluate_outcomes(
        _outcomes(2.0, 10.0), buy_backtest.SNAPSHOT_DATES
    )
    losing_money = buy_backtest.evaluate_outcomes(
        _outcomes(-2.0, -10.0), buy_backtest.SNAPSHOT_DATES
    )

    assert passing["passed"] is True
    assert passing["gate"]["fold_wins"] == 5
    assert passing["gate"]["edge_pct"] == pytest.approx(15.0)
    assert "cleared the gate" in passing["gate"]["reason"]

    assert losing_to_baseline["passed"] is False
    assert "edge" in losing_to_baseline["gate"]["reason"]
    assert "screen passes, not signals" in losing_to_baseline["gate"]["reason"]

    assert losing_money["passed"] is False
    assert "positive mean" in losing_money["gate"]["reason"]


def test_the_gate_needs_four_winning_periods_not_just_the_overall_mean():
    outcomes = _outcomes(5.0, 0.0)
    # Two periods lose to the baseline; overall still wins, but only 3 of 5 periods.
    for snapshot in buy_backtest.SNAPSHOT_DATES[:2]:
        outcomes[(snapshot, "signal")] = [-5.0] * 20
    result = buy_backtest.evaluate_outcomes(outcomes, buy_backtest.SNAPSHOT_DATES)

    assert result["passed"] is False
    assert result["gate"]["fold_wins"] == 3
    assert "3 of 5 periods" in result["gate"]["reason"]


def _seed_screen(conn, *, snapshot: date, signal_future: float, baseline_future: float):
    """One screen pass that clears the bars and two fee-eligible baseline cards."""
    signal_key = add_card(conn, "Signal Card", local_id="001")
    signal_product = "tcgcsv_archive:S001:Holofoil"
    add_product(conn, signal_key, product_id=signal_product)
    # A $20 card that fell 45% over 90 prints, sits at the bottom of its year range, and
    # passes the fee rule if it returns to its 90-print-ago price of $36.36.
    day = snapshot - timedelta(days=365)
    while day <= snapshot:
        if day <= snapshot - timedelta(days=90):
            value = 36.36
        else:
            step = (day - (snapshot - timedelta(days=90))).days
            value = round(36.36 - (36.36 - 20.0) * step / 90.0, 2)
        add_bar(conn, signal_product, day, value)
        day += timedelta(days=1)
    add_bar(conn, signal_product, snapshot + timedelta(days=90), signal_future)
    add_signal_row(conn, signal_key, signal_product, price=20.0, change_90=-45.0, range_365=0.0)

    baseline_keys = []
    for index, local_id in ((2, "002"), (3, "003")):
        key = add_card(conn, f"Baseline {index}", local_id=local_id)
        product = f"tcgcsv_archive:B00{index}:Holofoil"
        add_product(conn, key, product_id=product)
        # A $20 card that fell 38% (so it passes the 10% recovery-gain fee rule) but sits
        # high in its year range (0.55), so it is baseline, not a screen pass.
        day = snapshot - timedelta(days=365)
        while day <= snapshot:
            if day < snapshot - timedelta(days=335):
                value = 5.0
            elif day <= snapshot - timedelta(days=90):
                value = 31.74
            else:
                step = (day - (snapshot - timedelta(days=90))).days
                value = round(31.74 - (31.74 - 20.0) * step / 90.0, 2)
            add_bar(conn, product, day, value)
            day += timedelta(days=1)
        add_bar(conn, product, snapshot + timedelta(days=90), baseline_future)
        add_signal_row(conn, key, product, price=20.0, change_90=-38.0, range_365=0.55)
        baseline_keys.append(key)
    conn.commit()
    return signal_key, baseline_keys


def _run(conn):
    return buy_backtest.run_buy_backtest(
        conn,
        snapshots=("2025-09-01",),
        budget=100.0,
        baseline_min_cards=2,
        min_signal_outcomes=1,
        min_edge_pct=1.0,
        min_folds=1,
        min_signal_per_fold=1,
    )


def test_the_backtest_rebuilds_the_screen_and_measures_net_return_after_fees(conn, monkeypatch):
    _seed_screen(
        conn,
        snapshot=date(2025, 9, 1),
        signal_future=30.0,
        baseline_future=20.0,
    )

    result = _run(conn)

    assert result["passed"] is True
    assert result["signal_rows"] == 1
    assert result["baseline_rows"] == 2
    expected_signal = round(
        (economics.net_sale(30.0, shipping=5.0, assumptions=economics.DEFAULT_ASSUMPTIONS) - 20.0)
        / 20.0
        * 100.0,
        2,
    )
    expected_baseline = round(
        (economics.net_sale(20.0, shipping=5.0, assumptions=economics.DEFAULT_ASSUMPTIONS) - 20.0)
        / 20.0
        * 100.0,
        2,
    )
    assert result["signal_mean_net_return"] == pytest.approx(expected_signal)
    assert result["baseline_mean_net_return"] == pytest.approx(expected_baseline)
    assert result["edge_pct"] == pytest.approx(round(expected_signal - expected_baseline, 2))
    period = result["details"]["periods"][0]
    assert period["snapshot"] == "2025-09-01"
    assert period["resolve"] == "2025-11-30"
    assert period["groups"]["signal"]["rows"] == 1
    assert period["groups"]["baseline"]["rows"] == 2
    assert period["win"] is True

    # A passed back-test is what lets the API call the row a signal.
    monkeypatch.setattr(queries, "BASELINE_MIN_CARDS", 2)
    report = queries.buy_backtest_report(conn)
    assert report["status"] == "passed"
    data = queries.buy_rank(conn, budget=100.0, limit=10)
    assert data["signals_proven"] is True
    assert data["rule"]["baseline"]["clears_all"] == 1
    assert data["rule"]["baseline"]["signals"] == 1
    assert data["backtest"]["passed"] is True


def test_a_losing_backtest_keeps_the_page_from_calling_the_screen_a_signal(conn, monkeypatch):
    _seed_screen(
        conn,
        snapshot=date(2025, 9, 1),
        signal_future=18.0,
        baseline_future=30.0,
    )

    result = _run(conn)

    assert result["passed"] is False
    assert result["signal_mean_net_return"] < 0
    report = queries.buy_backtest_report(conn)
    assert report["status"] == "failed"
    assert report["passed"] is False
    assert "not signals" in report["reason"]

    monkeypatch.setattr(queries, "BASELINE_MIN_CARDS", 2)
    data = queries.buy_rank(conn, budget=100.0, limit=10)
    assert data["signals_proven"] is False
    assert data["rule"]["baseline"]["clears_all"] == 1
    assert data["rule"]["baseline"]["signals"] == 0


def test_a_backtest_passes_only_for_the_budget_it_tested(conn, monkeypatch):
    _seed_screen(
        conn,
        snapshot=date(2025, 9, 1),
        signal_future=30.0,
        baseline_future=20.0,
    )
    _run(conn)
    monkeypatch.setattr(queries, "BASELINE_MIN_CARDS", 2)

    under_100 = queries.buy_rank(conn, budget=100.0, limit=10)
    under_25 = queries.buy_rank(conn, budget=25.0, limit=10)

    assert under_100["signals_proven"] is True
    assert under_100["rule"]["baseline"]["signals"] == 1
    assert under_25["signals_proven"] is False
    assert under_25["rule"]["baseline"]["signals"] == 0


def test_the_api_exposes_the_backtest_and_the_buy_payload(conn):
    from fastapi.testclient import TestClient
    from packages.common import db
    from services.api import main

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
            response = client.get("/api/v1/buy/backtest")
            buy = client.get("/api/v1/buy?budget=100&limit=5")
    finally:
        main.app.dependency_overrides.clear()
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "not_built"
    assert body["passed"] is False
    assert buy.status_code == 200
    assert buy.json()["signals_proven"] is False
    assert buy.json()["backtest"]["status"] == "not_built"
