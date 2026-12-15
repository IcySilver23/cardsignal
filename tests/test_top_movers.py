"""Top movers: full-catalogue clean 90-print gains, with the rule shown.

A high stored `change_90` is not enough: the card must be priced at $5 or more, have
at least 10 prints in 90 days, be observed recently, and have both ends of the 90-print
window agree with that day's own low and trend. A broken aggregate that says $1 beside
a $100 low is skipped instead of becoming a fake +500% top mover.
"""

from __future__ import annotations

from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from packages.common import db
from services.api import main, queries

NOW = "2026-12-06T00:00:00Z"


def add_set(conn) -> None:
    conn.execute(
        """INSERT OR IGNORE INTO card_set
             (set_id, game_id, lang, name, metadata_source, updated_at)
           VALUES ('sv01', 'pokemon', 'en', 'Set sv01', 'tcgdex_meta', ?)""",
        (NOW,),
    )


def add_card(
    conn,
    name: str,
    *,
    key: str,
    price: float,
    change_90: float,
    prints_90: int = 91,
    asof: str = "2026-12-06",
) -> tuple[str, str]:
    add_set(conn)
    product_id = f"test:{key}:product"
    conn.execute(
        """INSERT INTO card
             (card_key, game_id, set_id, lang, local_id, name, variant, rarity,
              image_url, metadata_source, metadata_confidence, created_at, updated_at)
           VALUES (?, 'pokemon', 'sv01', 'en', '001', ?, 'normal', 'Rare',
                   ?, 'tcgdex_meta', 1.0, ?, ?)""",
        (key, name, f"https://img/{key}.webp", NOW, NOW),
    )
    conn.execute(
        """INSERT OR IGNORE INTO source
             (source_id, name, access_basis, permitted_use, created_at)
           VALUES ('test_source', 'Test source', 'manual', 'local_research', ?)""",
        (NOW,),
    )
    conn.execute(
        """INSERT INTO market_product
             (product_id, source_id, external_id, card_key, mapping_status, product_type,
              printing, mapping_confidence, first_seen_at, last_seen_at)
           VALUES (?, 'test_source', ?, ?, 'mapped', 'raw', 'normal', 1.0, ?, ?)""",
        (product_id, key, key, NOW, NOW),
    )
    conn.execute(
        """INSERT INTO card_signal
             (card_key, product_id, price, asof, computed_at, change_30, change_90, prints_90)
           VALUES (?, ?, ?, ?, ?, 0.0, ?, ?)""",
        (key, product_id, price, asof, NOW, change_90, prints_90),
    )
    return key, product_id


def add_curve(
    conn,
    product_id: str,
    start: float,
    end: float,
    *,
    bad_start_low: float | None = None,
) -> None:
    """91 non-carried daily prints; only the first and last values are used as endpoints."""
    first = date(2026, 9, 7)
    for index in range(91):
        day = (first + timedelta(days=index)).isoformat()
        value = start if index == 0 else end
        low = bad_start_low if (index == 0 and bad_start_low is not None) else value * 0.9
        trend = bad_start_low if (index == 0 and bad_start_low is not None) else value * 1.05
        conn.execute(
            """INSERT INTO daily_bar
                 (product_id, bar_date, agg_market, agg_low, agg_trend, currency,
                  n_observations, staleness_days, is_interpolated, bar_source)
               VALUES (?, ?, ?, ?, ?, 'USD', 1, 0, 0, 'derived')""",
            (product_id, day, value, low, trend),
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

    main.app.dependency_overrides[main.get_conn] = read_connection
    with TestClient(main.app) as test_client:
        yield test_client
    main.app.dependency_overrides.clear()


def test_top_movers_uses_the_whole_catalogue_and_skips_bad_or_stale_values(conn) -> None:
    _, clean_high_pid = add_card(
        conn, "Clean High", key="pokemon:en:sv01:010:normal", price=12.5, change_90=25.0
    )
    _, clean_low_pid = add_card(
        conn, "Clean Low", key="pokemon:en:sv01:011:normal", price=24.0, change_90=20.0
    )
    _, outlier_pid = add_card(
        conn, "Broken Aggregate", key="pokemon:en:sv01:012:normal", price=6.0, change_90=500.0
    )
    add_card(
        conn, "Too Thin", key="pokemon:en:sv01:013:normal", price=100.0, change_90=300.0, prints_90=5
    )
    add_card(
        conn, "Stale", key="pokemon:en:sv01:014:normal", price=100.0, change_90=300.0, asof="2026-10-01"
    )
    add_curve(conn, clean_high_pid, 10.0, 12.5)
    add_curve(conn, clean_low_pid, 20.0, 24.0)
    add_curve(conn, outlier_pid, 1.0, 6.0, bad_start_low=100.0)

    body = queries.top_movers(conn, limit=5)

    assert [row["name"] for row in body["results"]] == ["Clean High", "Clean Low"]
    assert body["returned"] == 2
    assert body["rule"]["min_price"] == 5.0
    assert body["rule"]["min_prints_90"] == 10
    assert body["rule"]["max_staleness_days"] == 14
    assert "half and double" in body["rule"]["text"]
    assert body["results"][0]["change_90"] == 25.0


def test_top_movers_api_is_a_fixed_route_and_carries_the_rule(client, conn) -> None:
    _, product_id = add_card(
        conn, "Clean Mover", key="pokemon:en:sv01:020:normal", price=15.0, change_90=50.0
    )
    add_curve(conn, product_id, 10.0, 15.0)

    response = client.get("/api/v1/cards/movers?limit=3")

    assert response.status_code == 200
    body = response.json()
    assert body["returned"] == 1
    assert body["results"][0]["name"] == "Clean Mover"
    assert body["results"][0]["observed_price"] == 15.0
    assert body["results"][0]["observed_currency"] == "USD"
    assert body["rule"]["text"].startswith("Rule: USD price $5 or more")
