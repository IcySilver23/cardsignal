"""HTTP-level tests for the card pages and both 404s.

These drive the FastAPI app through its ASGI interface, so a route that is renamed,
dropped from the app, or stops working with the connection dependency fails here
instead of in a browser. The database is the per-test throwaway file from
`tests/conftest.py`; the app's read-only connection dependency is pointed at it.
"""

from __future__ import annotations

import re
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from packages.common import db
from services.api import main, queries

NOW = "2026-12-07T00:00:00Z"


def add_set(conn, set_id: str = "sv01", name: str = "Set sv01") -> None:
    conn.execute(
        """INSERT OR IGNORE INTO card_set
             (set_id, game_id, lang, name, metadata_source, updated_at)
           VALUES (?, 'pokemon', 'en', ?, 'tcgdex_meta', ?)""",
        (set_id, name, NOW),
    )


def add_card(
    conn,
    name: str,
    *,
    set_id: str = "sv01",
    local_id: str = "001",
    variant: str = "normal",
) -> str:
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


@pytest.fixture()
def client(conn):
    """The real app, reading the test database instead of data/db/cardsignal.db."""
    path = conn.execute("PRAGMA database_list").fetchone()["file"]

    def test_connection():
        # A fresh read-only connection per request, in the request's own thread —
        # the same shape as production, where the app opens one per request.
        request_conn = db.connect(path, readonly=True)
        try:
            yield request_conn
        finally:
            request_conn.close()

    main.app.dependency_overrides[main.get_conn] = test_connection
    with TestClient(main.app) as test_client:
        yield test_client
    main.app.dependency_overrides.clear()


def test_search_page_reports_the_true_match_count(client, conn):
    for number in range(1, 56):
        add_card(conn, "Eevee", local_id=f"{number:03d}")
    conn.commit()

    response = client.get("/", params={"q": "eevee"})

    assert response.status_code == 200
    # 55 match; the page can only show PAGE_SIZE of them, and must say both numbers.
    assert "55 results for “eevee”" in response.text
    assert f"showing 1–{main.PAGE_SIZE}" in response.text
    assert response.text.count('class="card"') == main.PAGE_SIZE


def test_page_two_reaches_the_remaining_matches(client, conn):
    for number in range(1, 56):
        add_card(conn, "Eevee", local_id=f"{number:03d}")
    conn.commit()

    first = client.get("/", params={"q": "eevee"})
    second = client.get("/", params={"q": "eevee", "page": 2})

    assert second.status_code == 200
    assert "55 results for “eevee”" in second.text
    assert "showing 49–55" in second.text
    assert "page 2 of 2" in second.text
    assert 'href="/?q=eevee&amp;page=1"' in second.text
    assert 'href="/?q=eevee&amp;page=2"' in first.text

    shown = [
        set(re.findall(r'href="/cards/([^"]+)"', page.text)) for page in (first, second)
    ]
    assert len(shown[0]) == main.PAGE_SIZE
    assert len(shown[0] | shown[1]) == 55  # every match is reachable
    assert shown[0].isdisjoint(shown[1])  # and none is shown twice


def test_a_page_past_the_end_shows_the_last_page(client, conn):
    for number in range(1, 56):
        add_card(conn, "Eevee", local_id=f"{number:03d}")
    conn.commit()

    response = client.get("/", params={"q": "eevee", "page": 99})

    assert response.status_code == 200
    assert "showing 49–55" in response.text
    assert response.text.count('class="card"') == 7


def test_search_page_reports_a_single_match_without_a_page_note(client, conn):
    add_card(conn, "Pineco")
    conn.commit()

    response = client.get("/", params={"q": "Pineco"})

    assert response.status_code == 200
    assert "1 result for “Pineco”" in response.text
    assert "showing the first" not in response.text


def test_search_page_says_when_nothing_matches(client, conn):
    add_card(conn, "Pineco")
    conn.commit()

    response = client.get("/", params={"q": "zzzz"})

    assert response.status_code == 200
    assert "No card matches “zzzz”" in response.text
    assert 'class="card"' not in response.text


def test_search_page_without_a_query_shows_the_catalogue_and_the_form(client, conn):
    add_card(conn, "Pineco")
    conn.commit()

    response = client.get("/")

    assert response.status_code == 200
    assert '<input type="search" name="q"' in response.text
    assert "0 mapped" in response.text


def test_landing_page_shows_how_far_the_catalogue_import_has_got(client, conn):
    for index, state in enumerate(("ok", "ok", "pending")):
        conn.execute(
            "INSERT INTO catalogue_fetch (set_id, lang, status, fetched_at) "
            "VALUES (?, 'en', ?, ?)",
            (f"set{index}", state, NOW),
        )
    add_card(conn, "Pineco")
    conn.commit()

    response = client.get("/")

    assert response.status_code == 200
    assert "2 of 3 sets imported" in response.text


def test_card_page_and_json_say_when_the_metadata_was_fetched(client, conn):
    key = add_card(conn, "Pineco")
    conn.commit()

    page = client.get(f"/cards/{key}")
    body = client.get(f"/api/v1/cards/{key}").json()

    assert "Metadata fetched" in page.text
    assert NOW in page.text
    assert body["metadata_fetched_at"] == NOW


def test_card_page_renders_the_card_it_was_asked_for(client, conn):
    key = add_card(conn, "Pineco", set_id="sv01", local_id="001")
    conn.commit()

    response = client.get(f"/cards/{key}")

    assert response.status_code == 200
    assert "Pineco" in response.text
    assert "Set sv01" in response.text
    assert "No prices connected to this card yet" in response.text


def test_unknown_card_page_is_a_404(client):
    response = client.get("/cards/pokemon:en:nope:1:normal")

    assert response.status_code == 404
    assert "No card with that key" in response.text


def test_unknown_card_api_is_a_404(client):
    response = client.get("/api/v1/cards/pokemon:en:nope:1:normal")

    assert response.status_code == 404
    assert response.json()["detail"].startswith("no card with key")


def test_search_api_separates_total_from_the_page(client, conn):
    for number in range(1, 51):
        add_card(conn, "Eevee", local_id=f"{number:03d}")
    conn.commit()

    body = client.get("/api/v1/cards/search", params={"q": "eevee", "limit": 10}).json()

    assert body["total"] == 50
    assert body["returned"] == 10
    assert len(body["results"]) == 10


def test_search_api_walks_past_the_first_page(client, conn):
    for number in range(1, 51):
        add_card(conn, "Eevee", local_id=f"{number:03d}")
    conn.commit()

    walked: list[str] = []
    for offset in (0, 10, 20, 30, 40):
        body = client.get(
            "/api/v1/cards/search", params={"q": "eevee", "limit": 10, "offset": offset}
        ).json()
        assert body["total"] == 50
        assert body["offset"] == offset
        assert body["returned"] == 10
        walked.extend(card["card_key"] for card in body["results"])

    assert len(set(walked)) == 50  # every match was reached, exactly once

    past_the_end = client.get(
        "/api/v1/cards/search", params={"q": "eevee", "limit": 10, "offset": 60}
    ).json()

    assert past_the_end["total"] == 50
    assert past_the_end["returned"] == 0
    assert past_the_end["results"] == []


def test_discovery_site_shell_and_assets_are_served(client):
    shell = client.get("/ui/")

    assert shell.status_code == 200
    assert "CardSignal" in shell.text
    assert "./site.css" in shell.text
    assert "./app.js" in shell.text

    # An edited script must be revalidated on a normal reload, not served from cache.
    assert shell.headers["cache-control"] == "no-cache"
    for asset in ("site.css", "app.js", "store.js", "views.js", "fonts.css"):
        got = client.get(f"/ui/{asset}")
        assert got.status_code == 200, asset
        assert got.headers["cache-control"] == "no-cache", asset
        assert client.head(f"/ui/{asset}").headers["cache-control"] == "no-cache", asset


def test_the_demo_dashboard_is_gone(client):
    """The terminal was a second app whose every figure — index level, portfolio,
    sentiment, grade population — was generated. It is deleted, not unlinked."""
    assert client.get("/ui/terminal/").status_code == 404
    for orphan in ("data.js", "screens.js", "ui.js", "styles.css"):
        assert client.get(f"/ui/{orphan}").status_code == 404, orphan


def test_the_site_does_not_link_a_demo_dashboard(client):
    shell = client.get("/ui/")

    assert shell.status_code == 200
    assert "/ui/terminal" not in shell.text


def test_status_route_reads_the_database(client, conn):
    add_card(conn, "Pineco")
    conn.commit()

    body = client.get("/api/v1/system/status").json()

    assert body["db"] == "ok"
    assert body["cards"] == 1
    assert body["sets"] == 1


def add_mapped_product(
    conn,
    card_key: str,
    product_id: str = "tcgcsv_archive:9001:Normal",
    source_id: str = "tcgcsv_archive",
) -> str:
    _, external_id, printing = product_id.split(":")
    conn.execute(
        """INSERT INTO market_product
             (product_id, source_id, external_id, card_key, mapping_status, product_type,
              printing, mapping_confidence, first_seen_at, last_seen_at)
           VALUES (?, ?, ?, ?, 'mapped', 'raw', ?, 1.0, ?, ?)""",
        (product_id, source_id, external_id, card_key, printing, NOW, NOW),
    )
    return product_id


def add_bar(
    conn,
    product_id: str,
    day: str,
    market: float,
    *,
    staleness: int = 0,
    interpolated: int = 0,
    currency: str = "USD",
) -> None:
    conn.execute(
        """INSERT INTO daily_bar
             (product_id, bar_date, agg_market, currency, n_observations,
              staleness_days, is_interpolated, bar_source)
           VALUES (?, ?, ?, ?, ?, ?, ?, 'derived')""",
        (product_id, day, market, currency, 0 if interpolated else 1, staleness, interpolated),
    )


def test_card_page_charts_the_printing_the_card_actually_is(client, conn):
    key = add_card(conn, "Eevee", variant="normal")
    foil = add_mapped_product(conn, key, product_id="tcgcsv_archive:9002:Holofoil")
    plain = add_mapped_product(conn, key, product_id="tcgcsv_archive:9003:Normal")
    for day, value in (("2026-01-01", 80.0), ("2026-01-02", 90.0)):
        add_bar(conn, foil, day, value)
    for day, value in (("2026-01-01", 4.0), ("2026-01-02", 5.0)):
        add_bar(conn, plain, day, value)
    conn.commit()

    page = client.get(f"/cards/{key}")

    # Both series exist and are returned, but the chart shows the normal printing, not
    # whichever happened to come first.
    assert "low 4.00 / high 5.00" in page.text
    assert "low 80.00" not in page.text


def test_series_api_marks_the_card_s_own_printing_as_primary(client, conn):
    """A card can collect several marketplace products; exactly one is the card's own."""
    key = add_card(conn, "Eevee", variant="reverse_holofoil")
    plain = add_mapped_product(conn, key, product_id="tcgcsv_archive:9002:Reverse Holofoil")
    pattern = add_mapped_product(conn, key, product_id="tcgcsv_archive:9003:Holofoil")
    for day, value in (("2026-01-01", 4.0), ("2026-01-02", 5.0)):
        add_bar(conn, plain, day, value)
        add_bar(conn, pattern, day, value * 10)
    conn.commit()

    body = client.get(f"/api/v1/market/{key}/series").json()

    assert body["variant"] == "reverse_holofoil"
    assert len(body["series"]) == 2  # both are real products and neither is hidden
    primaries = [entry for entry in body["series"] if entry["primary"]]
    assert len(primaries) == 1
    assert primaries[0]["printing"] == "Reverse Holofoil"


def test_series_api_reports_source_and_staleness_per_point(client, conn):
    key = add_card(conn, "Pineco")
    product = add_mapped_product(conn, key)
    add_bar(conn, product, "2026-01-01", 10.0)
    add_bar(conn, product, "2026-01-02", 10.0, staleness=1, interpolated=1)
    conn.commit()

    body = client.get(f"/api/v1/market/{key}/series", params={"days": 30}).json()

    assert body["card_key"] == key
    assert body["days"] == 30
    assert len(body["series"]) == 1
    series = body["series"][0]
    assert series["source_id"] == "tcgcsv_archive"
    assert series["currency"] == "USD"
    assert series["interpolated"] == 1

    observed, carried = series["points"]
    assert observed["date"] == "2026-01-01"
    assert observed["market"] == 10.0
    assert observed["observed"] == "2026-01-01"
    assert observed["staleness_days"] == 0
    assert observed["is_interpolated"] is False

    # A carried point says which day its value really came from, not just its own date.
    assert carried["date"] == "2026-01-02"
    assert carried["observed"] == "2026-01-01"
    assert carried["staleness_days"] == 1
    assert carried["is_interpolated"] is True


def test_series_api_trims_to_the_requested_window(client, conn):
    key = add_card(conn, "Pineco")
    product = add_mapped_product(conn, key)
    for day, value in (("2026-01-01", 10.0), ("2026-01-02", 11.0), ("2026-01-03", 12.0)):
        add_bar(conn, product, day, value)
    conn.commit()

    body = client.get(f"/api/v1/market/{key}/series", params={"days": 2}).json()

    assert [point["date"] for point in body["series"][0]["points"]] == [
        "2026-01-02",
        "2026-01-03",
    ]
    assert body["series"][0]["first_date"] == "2026-01-02"


def test_series_api_returns_the_whole_archive_by_default(client, conn):
    """The card page draws every bar the card has, not the last year, and names the day
    the card last printed even when the final bar only carries an earlier price."""
    key = add_card(conn, "Pineco")
    product = add_mapped_product(conn, key)
    add_bar(conn, product, "2024-02-08", 9.0)
    add_bar(conn, product, "2025-06-01", 10.0)
    add_bar(conn, product, "2026-01-03", 10.0, staleness=1, interpolated=1)
    conn.commit()

    body = client.get(f"/api/v1/market/{key}/series").json()

    assert body["days"] == 0
    series = body["series"][0]
    assert series["first_date"] == "2024-02-08"
    assert len(series["points"]) == 3
    assert series["last_date"] == "2026-01-03"
    # The last bar repeats a January 2 value, so the last print is January 2.
    assert series["last_print"] == "2026-01-02"

    whole = client.get(f"/api/v1/market/{key}/series", params={"days": 0}).json()
    assert whole["series"][0]["points"] == series["points"]


def test_series_api_is_a_404_for_an_unknown_card(client):
    response = client.get("/api/v1/market/pokemon:en:nope:1:normal/series")

    assert response.status_code == 404
    assert response.json()["detail"].startswith("no card with key")


def test_series_api_says_why_a_card_has_no_series(client, conn):
    unmapped = add_card(conn, "Pineco")
    conn.commit()

    body = client.get(f"/api/v1/market/{unmapped}/series").json()

    assert body["series"] == []
    assert body["reason"] == "no market product is mapped to this card"

    stale = add_card(conn, "Eevee", local_id="002")
    add_mapped_product(conn, stale)
    conn.commit()

    mapped_body = client.get(f"/api/v1/market/{stale}/series").json()

    assert mapped_body["series"] == []
    assert "no daily bars have been built" in mapped_body["reason"]


def test_card_page_draws_the_price_series_it_has(client, conn):
    key = add_card(conn, "Pineco")
    product = add_mapped_product(conn, key)
    add_bar(conn, product, "2026-01-01", 10.0)
    add_bar(conn, product, "2026-01-02", 14.0, staleness=1, interpolated=1)
    add_bar(conn, product, "2026-01-03", 12.0)
    conn.commit()

    page = client.get(f"/cards/{key}")

    assert page.status_code == 200
    assert "<svg" in page.text
    assert "3 points · 2026-01-01 → 2026-01-03" in page.text
    assert "1 carried days" in page.text
    # The carried day is drawn dashed; the two real ones are not.
    assert page.text.count('class="interp"') == 1


def test_showcase_returns_one_artworked_card_per_set(client, conn):
    """The discovery surfaces need variety, not 48 rows from one set."""
    for set_id in ("sv01", "sv02", "sv03"):
        for number in range(1, 6):
            add_card(conn, f"Card {number}", set_id=set_id, local_id=f"{number:03d}")
    conn.commit()

    body = client.get("/api/v1/cards/showcase", params={"limit": 10}).json()

    assert body["returned"] == 3
    assert len({card["set_id"] for card in body["results"]}) == 3
    assert all(card["image_url"] for card in body["results"])


def test_showcase_quotes_the_price_the_card_page_quotes(client, conn):
    """A card costs the same on the rails and on its own page: one bar, one number.

    The third card from the top of the set is the one the showcase picks, so that is
    the one given a price; the others must stay unpriced rather than at zero, which is
    what lets the page fall back to a labelled demonstration number.
    """
    for number in (1, 2, 3):
        add_card(conn, f"Card {number}", local_id=f"{number:03d}")
    priced = add_mapped_product(conn, "pokemon:en:sv01:001:normal", product_id="tcgcsv_archive:9101:Normal")
    for day in range(31):
        add_bar(conn, priced, f"2026-01-{day + 1:02d}", 10.0 + day)
    conn.commit()

    rails = client.get("/api/v1/cards/showcase", params={"limit": 10}).json()["results"][0]
    page = client.get(f"/api/v1/cards/{rails['card_key']}").json()

    assert rails["card_key"] == "pokemon:en:sv01:001:normal"
    assert rails["observed_price"] == page["observed_price"] == 40.0
    assert rails["observed_change30"] == page["observed_change30"] == 300.0
    assert rails["headline_product_id"] == page["headline_product_id"] == priced
    assert rails["observed_currency"] == "USD"


def test_coverage_endpoint_accounts_for_every_product(client, conn):
    """A coverage report is only worth reading if the parts sum to the whole.

    The priced half needs every bar, so it is opt-in; the default payload is the
    mapping half alone. The unmapped product already holding a bridge id is the case
    the report exists for: the crawl has moved ahead of the last mapping run.
    """
    key = add_card(conn, "Eevee")
    product = add_mapped_product(conn, key, product_id="tcgcsv_archive:9002:Normal")
    conn.execute("UPDATE market_product SET mapping_method='id' WHERE product_id=?", (product,))
    conn.execute(
        """INSERT INTO market_product
             (product_id, source_id, external_id, card_key, mapping_status, product_type,
              printing, mapping_method, first_seen_at, last_seen_at)
           VALUES ('tcgcsv_archive:9999:Normal', 'tcgcsv_archive', '9999', NULL, 'unmapped',
                   'raw', 'Normal', 'no_id_match', ?, ?)""",
        (NOW, NOW),
    )
    conn.execute(
        """INSERT INTO card_external_id (card_key, source_id, external_id, observed_at)
           VALUES (?, 'tcgcsv_live', '9999', ?)""",
        (key, NOW),
    )
    for day in range(31):
        add_bar(conn, product, f"2026-01-{day + 1:02d}", 10.0 + day)
    conn.commit()

    body = client.get("/api/v1/system/coverage").json()

    assert body["products"]["total"] == 2
    assert body["products"]["mapped"] == 1
    assert body["products"]["unmapped"] == 1
    assert body["products"]["mapped_pct"] == 50.0
    assert body["products"]["by_method"] == {"id": 1}
    assert body["products"]["by_reason"] == {"no_id_match": 1}
    assert body["products"]["unmapped_with_id_waiting"] == 1
    # The bar half is not on the route: it reads every bar, so the report prints it.
    assert body["bars"] is None

    priced = queries.coverage(conn, with_bars=True)["bars"]

    assert priced["rows"] == 31
    assert priced["cards_with_bars"] == 1
    assert priced["cards_30d"] == 1
    assert priced["cards_60d"] == 0
    assert priced["cards_priced"] == 1


def test_a_card_without_a_mapped_printing_has_no_observed_price(client, conn):
    for number in (1, 2, 3):
        add_card(conn, f"Card {number}", local_id=f"{number:03d}")
    conn.commit()

    rails = client.get("/api/v1/cards/showcase", params={"limit": 10}).json()["results"][0]

    assert rails["observed_price"] is None
    assert rails["observed_change30"] is None


def test_card_page_signals_run_on_the_observation_grid(client, conn):
    """The advanced panel reads prints, not the chart's forward-filled days."""
    key = add_card(conn, "Mareep")
    product = add_mapped_product(conn, key)
    day = date(2025, 11, 1)
    value = 10.0
    for _ in range(40):
        add_bar(conn, product, day.isoformat(), value)
        day += timedelta(days=1)
        value += 0.5
    # Three carried days after the last print: charted, never measured.
    for index in range(3):
        add_bar(conn, product, day.isoformat(), 29.5, staleness=index + 1, interpolated=1)
        day += timedelta(days=1)
    conn.commit()

    body = client.get(f"/api/v1/cards/{key}").json()
    signals = body["signals"]

    assert signals["grid"]["kind"] == "observation"
    assert signals["grid"]["n_points"] == 40
    assert signals["grid"]["n_calendar"] == 43
    # forty prints rising 0.5 each: 10.0 .. 29.5, so the 30-print change is
    # 29.5 / 14.5 - 1 and the last twenty prints (20.0 .. 29.5) average 24.75.
    assert body["observed_price"] == pytest.approx(29.5)
    assert signals["change_30"]["value"] == pytest.approx((29.5 / 14.5 - 1) * 100, abs=0.01)
    assert signals["change_30"]["n_obs"] == 31
    assert signals["sma_20"]["value"] == pytest.approx(24.75)
    assert signals["rsi_14"]["value"] == 100.0
    assert signals["change_180"]["validity"] == "warming_up"
    assert signals["levels"]["role"] == "display"


def test_a_card_without_a_price_has_no_signals(client, conn):
    key = add_card(conn, "Unpriced")
    conn.commit()

    body = client.get(f"/api/v1/cards/{key}").json()

    assert body["signals"] is None


def test_grading_worth_route_passes_the_raw_price_cap(client):
    response = client.get("/api/v1/grading/worth?max_raw=10")
    assert response.status_code == 200
    body = response.json()
    assert body["rule"]["max_raw"] == 10.0
    assert "under $10.00" in body["rule"]["text"]
    assert client.get("/api/v1/grading/worth?max_raw=0").status_code == 422
