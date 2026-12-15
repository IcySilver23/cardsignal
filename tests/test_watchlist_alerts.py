"""The watch list, on-site alert rules, and the nightly jobs' last-run records.

A watched card is stored in the local database. A rule is only a question about the
newest stored card_signal row: a price level or a 30/90-print move. A rule whose input
is missing is stored but not met, and says what is missing. The forecast and buy
back-test job wrappers write ingestion_run rows, which the reports expose as last_run.
"""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from packages.common import db
from services.api import main, queries, watchlist as watch_queries
from services.workers import buy_backtest, forecast, scheduler

NOW = "2026-12-15T00:00:00Z"


def add_set(conn, set_id: str = "sv01") -> None:
    conn.execute(
        """INSERT OR IGNORE INTO card_set
             (set_id, game_id, lang, name, metadata_source, updated_at)
           VALUES (?, 'pokemon', 'en', ?, 'tcgdex_meta', ?)""",
        (set_id, f"Set {set_id}", NOW),
    )


def add_card(
    conn,
    name: str = "Watched Card",
    *,
    local_id: str = "001",
    price: float | None = 20.0,
    change_30: float | None = -12.0,
    change_90: float | None = 18.0,
    asof: str = "2026-12-14",
) -> str:
    add_set(conn)
    key = f"pokemon:en:sv01:{local_id}:normal"
    conn.execute(
        """INSERT INTO card
             (card_key, game_id, set_id, lang, local_id, name, variant, rarity,
              image_url, metadata_source, metadata_confidence, created_at, updated_at)
           VALUES (?, 'pokemon', 'sv01', 'en', ?, ?, 'normal', 'Rare',
                   'https://img/x.webp', 'tcgdex_meta', 1.0, ?, ?)""",
        (key, local_id, name, NOW, NOW),
    )
    if price is not None:
        conn.execute(
            """INSERT INTO card_signal
                 (card_key, product_id, price, asof, change_30, change_90, computed_at)
               VALUES (?, 'test:1:default', ?, ?, ?, ?, ?)""",
            (key, price, asof, change_30, change_90, NOW),
        )
    conn.commit()
    return key


def store_forecast(
    conn,
    card_key: str,
    *,
    direction: str = "rise",
    probability: float = 0.75,
    previous_direction: str | None = None,
    previous_computed_at: str | None = None,
    asof: str = "2026-12-14",
    computed_at: str = "2026-12-15T01:00:00Z",
) -> None:
    details = {
        "target": "higher or lower in 90 days",
        "method": "logistic regression on market movement",
        "rules": {"min_prints_90": 10, "min_price": 1.0, "staleness_days": 14},
        "split": {},
        "samples": {},
        "thresholds": {"rise_min_probability": 0.6, "sink_max_probability": 0.5},
        "gate": {
            "min_calls": 250, "min_lift_pp": 1.0, "min_folds": 4, "periods": 5,
            "text": "The gate rule.", "scopes": {"rise": {}, "sink": {}},
            "published_slices": ["rise", "sink"],
        },
        "current": {"data_asof": asof},
    }
    conn.execute(
        """INSERT OR REPLACE INTO forecast_model
             (model_version, created_at, method, horizon_days, features, coefficients, details)
           VALUES ('test-model', ?, 'logistic_direction', 90, '[]', '{}', ?)""",
        (computed_at, json.dumps(details)),
    )
    conn.execute(
        """INSERT OR REPLACE INTO card_forecast
             (card_key, model_version, asof, price, probability_rise, direction, computed_at,
              previous_direction, previous_computed_at)
           VALUES (?, 'test-model', ?, 20.0, ?, ?, ?, ?, ?)""",
        (card_key, asof, probability, direction, computed_at,
         previous_direction, previous_computed_at),
    )
    conn.commit()


@pytest.fixture()
def client(conn):
    path = conn.execute("PRAGMA database_list").fetchone()["file"]

    def read_connection():
        request_conn = db.connect(path, readonly=True)
        try:
            yield request_conn
        finally:
            request_conn.close()

    def write_connection():
        write_conn = db.connect(path)
        try:
            yield write_conn
        finally:
            write_conn.close()

    main.app.dependency_overrides[main.get_conn] = read_connection
    main.app.dependency_overrides[main.get_writer] = write_connection
    with TestClient(main.app) as test_client:
        yield test_client
    main.app.dependency_overrides.clear()


def test_a_watched_card_is_stored_listed_and_removed_with_its_rules(client, conn):
    key = add_card(conn, "Pikachu", price=22.23)

    added = client.post("/api/v1/watchlist", json={"card_key": key})
    assert added.status_code == 200
    assert added.json() == {"card_key": key, "watched": True, "total": 1}
    assert client.post("/api/v1/watchlist", json={"card_key": key}).json()["total"] == 1

    listed = client.get("/api/v1/watchlist").json()
    assert listed["total"] == 1
    row = listed["results"][0]
    assert row["name"] == "Pikachu"
    assert row["price"] == pytest.approx(22.23)
    assert row["asof"] == "2026-12-14"
    assert row["change_30"] == pytest.approx(-12.0)
    assert row["change_90"] == pytest.approx(18.0)
    assert row["alerts"] == []
    assert row["forecast"]["status"] == "not_built"
    assert row["forecast"]["direction"] is None

    rule = client.post(
        "/api/v1/alerts",
        json={"card_key": key, "kind": "price_below", "threshold": 25.0},
    )
    assert rule.status_code == 200
    assert rule.json()["triggered"] is True

    removed = client.delete(f"/api/v1/watchlist/{key}")
    assert removed.status_code == 200
    assert removed.json()["watched"] is False
    assert removed.json()["rules_removed"] == 1
    assert client.get("/api/v1/watchlist").json()["total"] == 0
    assert client.get("/api/v1/alerts").json()["total_rules"] == 0
    assert conn.execute("SELECT COUNT(*) FROM alert_rule").fetchone()[0] == 0


def test_price_level_and_move_rules_are_checked_against_the_newest_signal(client, conn):
    key = add_card(conn, "Voltorb", price=20.0, change_30=-12.0, change_90=18.0)
    rules = [
        ("price_above", 18.0, True),
        ("price_below", 15.0, False),
        ("move_30_down", 10.0, True),
        ("move_30_up", 10.0, False),
        ("move_90_up", 15.0, True),
        ("move_90_down", 15.0, False),
    ]
    for kind, threshold, expected in rules:
        response = client.post(
            "/api/v1/alerts",
            json={"card_key": key, "kind": kind, "threshold": threshold},
        )
        assert response.status_code == 200
        body = response.json()
        assert body["kind"] == kind
        assert body["triggered"] is expected
        assert body["reason"] is None
        assert body["observed_on"] == "2026-12-14"
    assert response.json()["total_rules"] == 6

    active = client.get("/api/v1/alerts").json()
    assert active["total_rules"] == 6
    assert active["triggered"] == 3
    by_kind = {rule["kind"]: rule for rule in active["results"]}
    assert set(by_kind) == {"price_above", "move_30_down", "move_90_up"}
    assert "$20.00" in by_kind["price_above"]["summary"]
    assert "2026-12-14" in by_kind["price_above"]["summary"]
    assert "-12.0%" in by_kind["move_30_down"]["summary"]
    assert "+18.0%" in by_kind["move_90_up"]["summary"]

    watched = client.get("/api/v1/watchlist").json()["results"][0]
    assert len(watched["alerts"]) == 6
    assert sum(1 for rule in watched["alerts"] if rule["triggered"]) == 3

    rule_id = active["results"][0]["rule_id"]
    deleted = client.delete(f"/api/v1/alerts/{rule_id}")
    assert deleted.json() == {"rule_id": rule_id, "deleted": True, "total_rules": 5}
    assert client.delete(f"/api/v1/alerts/{rule_id}").json()["deleted"] is False


def test_a_rule_with_no_observation_is_not_met_and_names_what_is_missing(client, conn):
    key = add_card(conn, "No Price", price=None)
    added = client.post(
        "/api/v1/alerts",
        json={"card_key": key, "kind": "price_above", "threshold": 30.0},
    )
    assert added.status_code == 200
    body = added.json()
    assert body["triggered"] is False
    assert body["value"] is None
    assert "no USD marketplace price" in body["reason"]
    assert client.get("/api/v1/alerts").json()["triggered"] == 0
    assert len(client.get("/api/v1/alerts").json()["results"]) == 0
    # Adding the rule also watched the card, so the watch list can explain it.
    watched = client.get("/api/v1/watchlist").json()
    assert watched["total"] == 1
    assert watched["results"][0]["alerts"][0]["reason"] == body["reason"]


def test_a_duplicate_rule_is_not_stored_twice_and_bad_input_is_refused(client, conn):
    key = add_card(conn, "Dup")
    first = client.post(
        "/api/v1/alerts",
        json={"card_key": key, "kind": "move_30_up", "threshold": 10},
    ).json()
    second = client.post(
        "/api/v1/alerts",
        json={"card_key": key, "kind": "move_30_up", "threshold": 10.0},
    ).json()
    assert first["rule_id"] == second["rule_id"]
    assert second["total_rules"] == 1

    assert client.post(
        "/api/v1/alerts",
        json={"card_key": key, "kind": "not_a_rule", "threshold": 10},
    ).status_code == 400
    for threshold in (0, -5):
        assert client.post(
            "/api/v1/alerts",
            json={"card_key": key, "kind": "price_above", "threshold": threshold},
        ).status_code == 400
    assert client.post(
        "/api/v1/alerts",
        json={"card_key": "pokemon:en:missing:1:normal", "kind": "price_above", "threshold": 10},
    ).status_code == 404
    assert client.post(
        "/api/v1/watchlist", json={"card_key": "pokemon:en:missing:1:normal"}
    ).status_code == 404

    change = client.post(
        "/api/v1/alerts", json={"card_key": key, "kind": "direction_change"}
    )
    assert change.status_code == 200
    assert change.json()["threshold"] is None
    assert client.post(
        "/api/v1/alerts", json={"card_key": key, "kind": "direction_change"}
    ).json()["rule_id"] == change.json()["rule_id"]
    assert client.post(
        "/api/v1/alerts",
        json={"card_key": key, "kind": "direction_change", "threshold": 1},
    ).status_code == 400
    assert client.post(
        "/api/v1/alerts", json={"card_key": key, "kind": "price_above"}
    ).status_code == 400

    direct = watch_queries
    with pytest.raises(ValueError):
        direct.add_rule(conn, key, "move_90_up", float("inf"))


def test_rule_evaluation_covers_each_kind_without_a_signal_row():
    base = {
        "rule_id": 1, "card_key": "k", "created_at": NOW, "name": "Card",
        "local_id": "1", "set_name": "Set", "set_id": "sv01", "image_url": "",
        "price": 20.0, "asof": "2026-12-14", "change_30": -12.0, "change_90": 18.0,
    }
    cases = {
        "price_above": (18.0, True),
        "price_below": (20.0, True),
        "move_30_up": (12.0, False),
        "move_30_down": (12.0, True),
        "move_90_up": (18.0, True),
        "move_90_down": (18.0, False),
    }
    for kind, (threshold, expected) in cases.items():
        result = watch_queries.evaluate_rule({**base, "kind": kind, "threshold": threshold})
        assert result["triggered"] is expected, kind
        assert result["observed_on"] == "2026-12-14"
    missing_move = watch_queries.evaluate_rule(
        {**base, "kind": "move_30_up", "threshold": 5.0, "change_30": None}
    )
    assert missing_move["triggered"] is False
    assert "no 30-print change" in missing_move["reason"]

    changed = watch_queries.evaluate_rule(
        {**base, "kind": "direction_change", "threshold": None,
         "forecast_direction": "sink", "previous_direction": "rise",
         "forecast_asof": "2026-12-14"}
    )
    assert changed["triggered"] is True
    assert changed["threshold"] is None
    assert changed["condition_text"] == "Predicted direction changes"
    assert changed["value_text"] == "Predicted to sink"
    assert "changed from rise to sink" in changed["summary"]
    no_current = watch_queries.evaluate_rule(
        {**base, "kind": "direction_change", "threshold": None,
         "forecast_direction": None, "previous_direction": "rise"}
    )
    assert no_current["triggered"] is False
    assert "no current predicted direction" in no_current["reason"]
    no_previous = watch_queries.evaluate_rule(
        {**base, "kind": "direction_change", "threshold": None,
         "forecast_direction": "rise", "previous_direction": None}
    )
    assert no_previous["triggered"] is False
    assert "no earlier predicted direction" in no_previous["reason"]


def test_the_watchlist_shows_the_forecast_direction(client, conn):
    key = add_card(conn, "Mareep")
    store_forecast(
        conn, key, direction="sink", probability=0.2,
        previous_direction="rise", previous_computed_at="2026-12-14T01:00:00Z",
    )
    client.post("/api/v1/watchlist", json={"card_key": key})

    row = client.get("/api/v1/watchlist").json()["results"][0]
    forecast = row["forecast"]

    assert forecast["status"] == "published"
    assert forecast["direction"] == "sink"
    assert forecast["direction_label"] == "Predicted to sink"
    assert forecast["probability_rise"] == pytest.approx(0.2)
    assert forecast["probability_sink"] == pytest.approx(0.8)
    assert forecast["asof"] == "2026-12-14"
    assert forecast["previous_direction"] == "rise"
    assert forecast["previous_direction_label"] == "Predicted to rise"
    assert forecast["reason"] is None


def test_a_card_with_no_clear_direction_shows_that_in_the_watchlist(client, conn):
    key = add_card(conn, "Fomantis")
    store_forecast(conn, key, direction="none", probability=0.55)
    client.post("/api/v1/watchlist", json={"card_key": key})

    forecast = client.get("/api/v1/watchlist").json()["results"][0]["forecast"]

    assert forecast["status"] == "no_call"
    assert forecast["direction"] == "none"
    assert forecast["direction_label"] == "No clear direction"
    assert "no clear direction" in forecast["reason"]
    assert forecast["asof"] == "2026-12-14"


def test_a_direction_change_alert_fires_and_then_clears(client, conn):
    key = add_card(conn, "Mareep")
    store_forecast(
        conn, key, direction="sink", probability=0.2,
        previous_direction="rise", previous_computed_at="2026-12-14T01:00:00Z",
    )

    added = client.post(
        "/api/v1/alerts", json={"card_key": key, "kind": "direction_change"}
    )
    assert added.status_code == 200
    body = added.json()
    assert body["kind"] == "direction_change"
    assert body["condition_text"] == "Predicted direction changes"
    assert body["threshold"] is None
    assert body["triggered"] is True
    assert body["value"] == "sink"
    assert body["value_text"] == "Predicted to sink"
    assert body["observed_on"] == "2026-12-14"
    assert "changed from rise to sink" in body["summary"]
    assert body["reason"] is None

    active = client.get("/api/v1/alerts").json()
    assert active["triggered"] == 1
    assert active["results"][0]["kind"] == "direction_change"

    # The next forecast run keeps the same direction, so the rule is no longer met.
    conn.execute(
        "UPDATE card_forecast SET previous_direction = 'sink' WHERE card_key = ?", (key,)
    )
    conn.commit()
    calm = client.get("/api/v1/alerts").json()
    assert calm["triggered"] == 0
    rule = client.get("/api/v1/watchlist").json()["results"][0]["alerts"][0]
    assert rule["triggered"] is False
    assert "still sink" in rule["summary"]

    # A move to no clear direction is a change too.
    conn.execute(
        """UPDATE card_forecast
              SET direction = 'none', probability_rise = 0.55, previous_direction = 'sink'
            WHERE card_key = ?""",
        (key,),
    )
    conn.commit()
    changed = client.get("/api/v1/alerts").json()
    assert changed["triggered"] == 1
    assert "changed from sink to no clear direction" in changed["results"][0]["summary"]

    # Without an earlier direction the rule is not checked and names what is missing.
    conn.execute(
        "UPDATE card_forecast SET previous_direction = NULL WHERE card_key = ?", (key,)
    )
    conn.commit()
    missing = client.get("/api/v1/watchlist").json()["results"][0]["alerts"][0]
    assert missing["triggered"] is False
    assert "no earlier predicted direction" in missing["reason"]


def test_forecast_job_records_the_last_run_time(conn, monkeypatch):
    monkeypatch.setattr(
        forecast,
        "run_forecast",
        lambda _conn: {"samples": 12, "cards_published": 1, "cards_eligible": 5, "cards_stored": 5},
    )
    forecast.run_forecast_job(conn)

    report = queries.forecast_report(conn)
    assert report["last_run"]["job_name"] == "derive.forecast_backtest"
    assert report["last_run"]["status"] == "ok"
    assert report["last_run"]["finished_at"] is not None
    row = conn.execute(
        "SELECT rows_fetched, rows_loaded FROM ingestion_run WHERE job_name = ?",
        (forecast.JOB_NAME,),
    ).fetchone()
    assert (row["rows_fetched"], row["rows_loaded"]) == (12, 5)


def test_buy_backtest_job_records_the_last_run_time(conn, monkeypatch):
    monkeypatch.setattr(
        buy_backtest,
        "run_buy_backtest",
        lambda _conn: {"signal_rows": 4, "baseline_rows": 6},
    )
    buy_backtest.run_buy_backtest_job(conn)

    report = queries.buy_backtest_report(conn)
    assert report["status"] == "not_built"
    assert report["last_run"]["job_name"] == "derive.buy_backtest"
    assert report["last_run"]["status"] == "ok"
    assert report["last_run"]["finished_at"] is not None
    row = conn.execute(
        "SELECT rows_fetched, rows_loaded FROM ingestion_run WHERE job_name = ?",
        (buy_backtest.JOB_NAME,),
    ).fetchone()
    assert (row["rows_fetched"], row["rows_loaded"]) == (10, 4)


def test_the_scheduler_runs_both_backtests_after_the_signals():
    jobs = scheduler._jobs()
    names = [job.name for job in jobs]
    assert names.index("derive.forecast_backtest") > names.index("derive.card_signals")
    assert names.index("derive.buy_backtest") > names.index("derive.forecast_backtest")
    by_name = {job.name: job for job in jobs}
    assert by_name["derive.forecast_backtest"].schedule_utc == "22:30"
    assert by_name["derive.buy_backtest"].schedule_utc == "22:45"
    assert by_name["derive.forecast_backtest"].source_id == "internal"
    assert by_name["derive.buy_backtest"].source_id == "internal"
