"""Fetching graded sold prices: what is kept, what is dropped, and what it costs.

The network is never touched here. A fake session stands in for CompsAPI, so the rules
under test are the ones that decide whether a listing becomes a price: the listing must be
graded, name a grader and a grade, carry a USD price and a card number that matches the
card asked about.
"""

from __future__ import annotations

import pytest

from packages.common import db
from services.api import queries
from services.workers import graded_prices

NOW = "2026-12-07T00:00:00Z"


class FakeResponse:
    def __init__(self, payload, status_code=200):
        self._payload = payload
        self.status_code = status_code
        self.text = str(payload)

    def json(self):
        return self._payload


class FakeSession:
    def __init__(self, payload):
        self.payload = payload
        self.calls = []

    def get(self, url, params=None, headers=None, timeout=None):
        self.calls.append({"url": url, "params": params, "headers": headers})
        return FakeResponse(self.payload)


def card(**overrides):
    base = {
        "card_key": "pokemon:en:sv03.5:199:normal",
        "name": "Charizard ex",
        "local_id": "199",
        "printed_total": 165,
    }
    base.update(overrides)
    return base


def item(*, number="199/165", grader="PSA", grade="10", price=455.0, currency="USD",
         graded=True, item_id="1234567890", sold="2026-11-30T12:00:00Z",
         title="Charizard ex 199/165 PSA 10", **card_fields):
    return {
        "item_id": item_id,
        "title": title,
        "url": f"https://www.ebay.com/itm/{item_id}",
        "price": price,
        "currency": currency,
        "last_sold": sold,
        "card": {
            "graded": graded,
            "grader": grader,
            "grade": grade,
            "card_number": number,
            **card_fields,
        },
    }


def payload(*items):
    return {"ok": True, "count": len(items), "items": list(items)}


def seed_card(conn):
    """The card a fetched sale hangs off; graded_sale.card_key is a foreign key."""
    conn.execute(
        """INSERT OR IGNORE INTO card_set
             (set_id, game_id, lang, name, metadata_source, updated_at)
           VALUES ('sv03.5','pokemon','en','Set','tcgdex_meta',?)""",
        (NOW,),
    )
    conn.execute(
        """INSERT OR IGNORE INTO card
             (card_key, game_id, set_id, lang, local_id, name, variant,
              metadata_source, metadata_confidence, created_at, updated_at)
           VALUES ('pokemon:en:sv03.5:199:normal','pokemon','sv03.5','en','199',
                   'Charizard ex','normal','tcgdex_meta',1.0,?,?)""",
        (NOW, NOW),
    )
    conn.commit()


def test_a_matching_sale_keeps_its_grader_grade_and_day():
    sales, skipped = graded_prices.to_sales(card(), payload(item()))

    assert skipped == []
    assert sales == [
        {
            "sale_id": "compsapi:1234567890",
            "card_key": "pokemon:en:sv03.5:199:normal",
            "grading_company": "PSA",
            "grade": 10.0,
            "sold_on": "2026-11-30",
            "price": 455.0,
            "currency": "USD",
            "title": "Charizard ex 199/165 PSA 10",
            "url": "https://www.ebay.com/itm/1234567890",
        }
    ]


@pytest.mark.parametrize(
    ("card_fields", "card_evidence", "title", "reason"),
    [
        ({}, {"first_edition": True}, None, "1st edition"),
        ({"variant": "first_edition_holofoil"}, {"first_edition": False}, None, "not a 1st edition"),
        ({"lang": "en"}, {"language": "ja"}, None, "in ja"),
        ({"release_year": "2024"}, {"year": 2026}, None, "names 2026"),
        ({"release_year": "2024"}, {}, "2026 Charizard ex 199/165 PSA 10", "names 2026"),
        ({"variant": "holofoil"}, {}, "1999 Charizard 4/102 Shadowless PSA 10", "shadowless"),
        ({"variant": "holofoil"}, {}, "Charizard 4/102 1st Edition PSA 10", "1st edition"),
        ({"variant": "holofoil", "set_name": "Base Set"}, {}, "Pokémon 30th Anniversary CHARIZARD #4/102 English PSA 10 GEM MINT", "anniversary reprint"),
    ],
)
def test_a_listing_for_another_printing_of_the_same_number_is_dropped(
    card_fields, card_evidence, title, reason
):
    row = item(**card_evidence)
    if title is not None:
        row["title"] = title
    sales, skipped = graded_prices.to_sales(card(**card_fields), payload(row))

    assert sales == []
    assert any(reason in line for line in skipped)


def test_a_first_edition_sale_belongs_to_the_first_edition_card_only():
    row = item(number="4/102", first_edition=True, year=1999, language="en", item_id="77")
    first = card(
        card_key="pokemon:en:base1:4:first_edition_holofoil",
        name="Charizard",
        local_id="4",
        printed_total=102,
        variant="first_edition_holofoil",
        lang="en",
        release_year="1999",
    )
    unlimited = card(
        card_key="pokemon:en:base1:4:holofoil",
        name="Charizard",
        local_id="4",
        printed_total=102,
        variant="holofoil",
        lang="en",
        release_year="1999",
    )
    sales, skipped = graded_prices.to_sales(first, payload(row))
    assert len(sales) == 1
    assert skipped == []

    refused, why = graded_prices.to_sales(unlimited, payload(row))
    assert refused == []
    assert any("1st edition" in line for line in why)


@pytest.mark.parametrize(
    ("row", "reason"),
    [
        (item(number="4/102"), "card number"),
        (item(number=None), "names no card number"),
        (item(graded=False), "not a graded listing"),
        (item(grader=""), "grader"),
        (item(grade="authentic"), "not a number from 1 to 10"),
        (item(currency="EUR"), "price is in EUR"),
        (item(price=0), "not positive"),
        (item(sold=""), "no sold date"),
        (item(item_id=""), "no item id"),
    ],
)
def test_a_listing_that_cannot_be_tied_to_the_card_is_dropped(row, reason):
    sales, skipped = graded_prices.to_sales(card(), payload(row))

    assert sales == []
    assert any(reason in line for line in skipped)


def test_the_query_names_the_card_and_its_number():
    assert graded_prices.query_for(card()) == "Charizard ex 199/165"
    assert graded_prices.query_for(card(printed_total=None)) == "Charizard ex 199"


def test_fetch_asks_for_graded_listings_only_and_sends_the_key():
    session = FakeSession(payload(item()))

    graded_prices.fetch("Charizard ex 199/165", key="test-key", session=session)

    call = session.calls[0]
    assert call["url"].endswith("/sold")
    assert call["params"]["graded"] == "true"
    assert call["params"]["exclude"] == "junk"
    assert call["params"]["lang"] == "en"
    assert call["headers"]["X-API-Key"] == "test-key"


def test_no_key_is_a_clear_refusal(monkeypatch, tmp_path):
    from services.workers import card_pop

    monkeypatch.delenv("COMPSAPI_KEY", raising=False)
    # The owner's key file is not part of a test run: point the reader at a missing file.
    monkeypatch.setattr(card_pop, "KEY_FILE", tmp_path / "missing.key")

    with pytest.raises(graded_prices.MissingCredential) as excinfo:
        graded_prices.api_key()

    assert "COMPSAPI_KEY" in str(excinfo.value)


def test_stored_sales_are_held_once_and_named_to_their_source(conn):
    seed_card(conn)
    sales, _ = graded_prices.to_sales(card(), payload(item()))

    first = graded_prices.store(conn, sales)
    second = graded_prices.store(conn, sales)

    assert first == {"stored": 1, "duplicates": 0}
    assert second == {"stored": 0, "duplicates": 1}
    row = conn.execute("SELECT source_id, grading_company, grade FROM graded_sale").fetchone()
    assert (row["source_id"], row["grading_company"], row["grade"]) == ("compsapi", "PSA", 10)


def test_a_dry_run_writes_nothing(conn):
    seed_card(conn)
    sales, _ = graded_prices.to_sales(card(), payload(item()))

    result = graded_prices.store(conn, sales, dry_run=True)

    assert result["stored"] == 1
    assert conn.execute("SELECT COUNT(*) FROM graded_sale").fetchone()[0] == 0


def test_fetched_sales_feed_the_ladder(conn):
    seed_card(conn)
    conn.execute(
        """INSERT INTO market_product (product_id, source_id, external_id, card_key,
                                       mapping_status, product_type, printing,
                                       first_seen_at, last_seen_at)
           VALUES ('tcgcsv_archive:1:Holofoil','tcgcsv_archive','1',
                   'pokemon:en:sv03.5:199:normal','mapped','raw','Holofoil',?,?)""",
        (NOW, NOW),
    )
    conn.execute(
        """INSERT INTO daily_bar (product_id, bar_date, agg_market, currency,
                                  n_observations, staleness_days, is_interpolated, bar_source)
           VALUES ('tcgcsv_archive:1:Holofoil','2026-12-06',18.0,'USD',1,0,0,'derived')"""
    )
    conn.execute(
        """INSERT INTO grading_company_spec
             (company, tier, currency, fee, ship_out, ship_return, max_declared_value,
              effective_date, source_url, verified_at)
           VALUES ('PSA','Value','USD',24.99,8.0,19.99,499,'2026-12-01',
                   'https://www.psacard.com/pricing','2026-12-05')"""
    )
    conn.commit()

    sales, _ = graded_prices.to_sales(card(), payload(item(price=455.0)))
    graded_prices.store(conn, sales)

    result = queries.grading_comparison(conn, "pokemon:en:sv03.5:199:normal")

    ladder = result["ladders"][0]
    assert ladder["rows"][0]["median"] == 455.0
    assert ladder["break_even_grade"] == 10.0
