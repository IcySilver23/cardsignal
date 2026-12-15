"""The collection: one decision per card, and the two writes that build it.

The plan is arithmetic on published values and a chance the owner sets, so it is pinned
here with exact numbers. The routes are pinned through the app, because a collection that
cannot be saved is not a collection.
"""

from __future__ import annotations

import json
from datetime import date

import pytest
from fastapi.testclient import TestClient

from packages.common import db
from packages.grading import economics
from services.api import collection_backup, main

NOW = "2026-12-10T00:00:00Z"


def quote(company: str, grade: float, value: float) -> dict:
    return {
        "grading_company": company,
        "grade": grade,
        "value": value,
        "currency": "USD",
        "observed_on": "2026-12-14",
        "label": f"{company} {grade:g}",
    }


FEE = {
    "company": "PSA",
    "tier": "Value",
    "fee": 39.99,
    "min_cards": None,
    "max_declared_value": 500,
    "verified_at": "2026-12-10",
    "effective_date": "2026-12-10",
}
POSTAGE = {
    "to_grader": [],
    "from_grader": [
        {
            "amount": 19.99,
            "min_cards": 1,
            "max_cards": 4,
            "max_insured_value": 2000,
            "source_kind": "published",
            "method": "USPS",
        }
    ],
}


def test_the_plan_is_arithmetic_on_the_two_guide_values() -> None:
    plan = economics.grade_plan(
        quotes=[quote("PSA", 10, 600.0), quote("GENERIC", 9, 200.0)],
        raw_price=100.0,
        raw_currency="USD",
        fee_row=FEE,
        postage=POSTAGE,
        chance_of_ten=0.30,
        today=date(2026, 12, 14),
    )
    # 100 x (1 - 13.25%) - $0.30 - $5.00 raw postage
    assert plan["raw_net"] == 81.45
    # 600 x (1 - 13.25%) - $0.30 - $8.00 slab postage
    assert plan["net_ten"] == 512.20
    assert plan["net_nine"] == 165.20
    # PSA Value $39.99 + return postage $19.99 + supplies $1.50; outbound is not set
    assert plan["cost"] == 61.48
    assert plan["expected_net"] == 269.30
    assert plan["expected_profit"] == 126.37
    assert plan["verdict"] == "grade"
    assert plan["break_even_grade"] == 9
    assert any("outbound postage is not set" in note for note in plan["notes"])
    # A flag a page can read, so the note never has to be matched by its words.
    assert plan["postage_missing"] == ["to_grader"]


def test_the_chance_of_a_ten_moves_the_expected_number() -> None:
    cheap_ten = economics.grade_plan(
        quotes=[quote("PSA", 10, 600.0), quote("GENERIC", 9, 200.0)],
        raw_price=100.0,
        raw_currency="USD",
        fee_row=FEE,
        postage=POSTAGE,
        chance_of_ten=0.0,
        today=date(2026, 12, 14),
    )
    sure_ten = economics.grade_plan(
        quotes=[quote("PSA", 10, 600.0), quote("GENERIC", 9, 200.0)],
        raw_price=100.0,
        raw_currency="USD",
        fee_row=FEE,
        postage=POSTAGE,
        chance_of_ten=1.0,
        today=date(2026, 12, 14),
    )
    assert cheap_ten["expected_net"] == 165.20
    assert sure_ten["expected_net"] == 512.20
    assert cheap_ten["expected_profit"] < sure_ten["expected_profit"]


def test_without_a_chance_the_plan_uses_30_percent_and_says_it_is_an_assumption() -> None:
    plan = economics.grade_plan(
        quotes=[quote("PSA", 10, 600.0), quote("GENERIC", 9, 200.0)],
        raw_price=100.0,
        raw_currency="USD",
        fee_row=FEE,
        postage=POSTAGE,
        chance_of_ten=None,
        today=date(2026, 12, 14),
    )
    assert plan["chance_of_ten"] == pytest.approx(0.30)
    assert any("assumption" in note for note in plan["notes"])


def test_a_missing_value_is_a_refusal_that_names_it() -> None:
    plan = economics.grade_plan(
        quotes=[quote("PSA", 10, 600.0)],
        raw_price=100.0,
        raw_currency="USD",
        fee_row=FEE,
        postage=POSTAGE,
        chance_of_ten=0.3,
        today=date(2026, 12, 14),
    )
    assert plan["verdict"] == "no_data"
    assert any("grade 9" in line for line in plan["refusals"])


def test_a_card_that_cannot_beat_its_raw_sale_says_sell_raw() -> None:
    plan = economics.grade_plan(
        quotes=[quote("PSA", 10, 40.0), quote("GENERIC", 9, 30.0)],
        raw_price=100.0,
        raw_currency="USD",
        fee_row=FEE,
        postage=POSTAGE,
        chance_of_ten=0.3,
        today=date(2026, 12, 14),
    )
    assert plan["verdict"] == "sell_raw"
    assert plan["break_even_grade"] is None


def sale(company: str, grade: float, price: float, sold_on: str, currency: str = "USD") -> dict:
    return {
        "grading_company": company,
        "grade": grade,
        "price": price,
        "currency": currency,
        "sold_on": sold_on,
        "source_id": "compsapi",
        "imported_at": "2026-12-14T09:00:00Z",
    }


def test_a_stored_sale_beats_the_guide_and_the_guide_is_kept_beside_it() -> None:
    plan = economics.grade_plan(
        quotes=[quote("PSA", 10, 600.0), quote("GENERIC", 9, 200.0)],
        sales=[
            sale("PSA", 10, 480.0, "2026-11-20"),
            sale("PSA", 10, 520.0, "2026-12-05"),
            sale("PSA", 10, 500.0, "2026-12-01"),
            sale("PSA", 9, 150.0, "2026-11-25"),
            sale("PSA", 9, 170.0, "2026-12-03"),
            # Not this card's market: another company, another currency.
            sale("CGC", 10, 9000.0, "2026-12-02"),
            sale("PSA", 10, 8000.0, "2026-12-02", currency="EUR"),
        ],
        raw_price=100.0,
        raw_currency="USD",
        fee_row=FEE,
        postage=POSTAGE,
        chance_of_ten=0.30,
        today=date(2026, 12, 14),
    )
    assert plan["verdict"] == "grade"
    assert plan["basis"] == "sales"
    assert plan["ten_value"] == 500.0
    assert plan["nine_value"] == 160.0
    # The guide is still there, so the row can show it beside the sale.
    assert plan["guide_ten"] == 600.0
    assert plan["guide_nine"] == 200.0
    assert plan["ten_source"] == {
        "kind": "sale",
        "company": "PSA",
        "grade": 10.0,
        "value": 500.0,
        "count": 3,
        "from": "2026-11-20",
        "to": "2026-12-05",
        "read_on": "2026-12-14",
        "source": "CompsAPI (eBay sold listings)",
    }
    assert plan["nine_source"]["kind"] == "sale"
    assert plan["nine_source"]["count"] == 2
    assert plan["nine_source"]["value"] == 160.0
    # 500 x (1 - 13.25%) - $0.30 - $8.00 slab postage
    assert plan["net_ten"] == 425.45
    assert plan["net_nine"] == 130.50
    # 0.3 x 425.45 + 0.7 x 130.50 = 218.985; minus $61.48 cost and $81.45 raw net
    assert plan["expected_net"] == 218.98
    assert plan["expected_profit"] == 76.05
    assert any("median of 3 PSA 10 sales sold 2026-11-20 to 2026-12-05" in note for note in plan["notes"])


def test_sales_alone_can_value_the_plan_and_a_missing_grade_keeps_the_guide() -> None:
    sales_only = economics.grade_plan(
        quotes=[],
        sales=[sale("PSA", 10, 500.0, "2026-12-01")],
        raw_price=100.0,
        raw_currency="USD",
        fee_row=FEE,
        postage=POSTAGE,
        chance_of_ten=0.30,
        today=date(2026, 12, 14),
    )
    assert any("grade 9" in line for line in sales_only["refusals"])

    one_grade = economics.grade_plan(
        quotes=[quote("PSA", 10, 600.0), quote("GENERIC", 9, 200.0)],
        sales=[sale("PSA", 10, 500.0, "2026-12-01")],
        raw_price=100.0,
        raw_currency="USD",
        fee_row=FEE,
        postage=POSTAGE,
        chance_of_ten=0.30,
        today=date(2026, 12, 14),
    )
    assert one_grade["basis"] == "mixed"
    assert one_grade["ten_value"] == 500.0
    assert one_grade["nine_value"] == 200.0
    assert one_grade["nine_source"]["kind"] == "guide"
    assert one_grade["nine_source"]["source"] == "PriceCharting guide (any company)"
    assert one_grade["ten_source"]["count"] == 1


# ── the routes ──────────────────────────────────────────────────────────────


def add_card(
    conn,
    key: str = "pokemon:en:sv01:001:normal",
    price: float = 100.0,
    variant: str = "normal",
) -> str:
    conn.execute(
        """INSERT OR IGNORE INTO card_set
             (set_id, game_id, lang, name, metadata_source, updated_at)
           VALUES ('sv01', 'pokemon', 'en', 'Set sv01', 'tcgdex_meta', ?)""",
        (NOW,),
    )
    conn.execute(
        """INSERT INTO card
             (card_key, game_id, set_id, lang, local_id, name, variant, rarity,
              image_url, metadata_source, metadata_confidence, created_at, updated_at)
           VALUES (?, 'pokemon', 'sv01', 'en', '001', 'Test Card', ?, 'Rare',
                   'https://img/x.webp', 'tcgdex_meta', 1.0, ?, ?)""",
        (key, variant, NOW, NOW),
    )
    conn.execute(
        """INSERT INTO card_signal (card_key, product_id, price, asof, computed_at)
           VALUES (?, 'test:1:default', ?, '2026-12-14', ?)""",
        (key, price, NOW),
    )
    conn.commit()
    return key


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


def test_a_card_can_be_marked_owned_and_removed(client, conn) -> None:
    key = add_card(conn)

    added = client.post("/api/v1/holdings", json={"card_key": key})
    assert added.status_code == 200
    assert added.json() == {"card_key": key, "owned": True, "total": 1}

    again = client.post("/api/v1/holdings", json={"card_key": key})
    assert again.json()["total"] == 1, "adding the same card twice is not two cards"

    listed = client.get("/api/v1/holdings?chance=0.3").json()
    assert listed["total"] == 1
    assert listed["chance_of_ten"] == pytest.approx(0.3)
    assert listed["results"][0]["card_key"] == key
    # No guide values in this test database, so the plan refuses and says why.
    assert listed["results"][0]["plan"]["verdict"] == "no_data"

    removed = client.delete(f"/api/v1/holdings/{key}")
    assert removed.json() == {"card_key": key, "owned": False, "total": 0}
    assert client.get("/api/v1/holdings").json()["total"] == 0


def add_rate(conn, set_id: str = "sv01", rate: float = 0.4) -> None:
    conn.execute(
        """INSERT INTO gem_rate (set_id, source_set_id, set_name, era, year, cards_with_pop,
                                 graded_total, ten_count, rate, source, source_url,
                                 observed_on, imported_at)
           VALUES (?, 'sv1', 'Set sv01', 'scarlet-violet', 2026, 100, 1000, 400, ?, 'CardTrack',
                   'https://cardtrack.com/data/psa-10-rate-by-set', '2026-10-13', ?)""",
        (set_id, rate, NOW),
    )
    conn.commit()


def test_a_card_uses_the_observed_rate_of_its_own_set(client, conn) -> None:
    key = add_card(conn)
    add_rate(conn)
    client.post("/api/v1/holdings", json={"card_key": key})

    auto = client.get("/api/v1/holdings").json()
    row = auto["results"][0]
    assert auto["chance_of_ten"] is None, "no override was asked for"
    assert row["chance"]["basis"] == "set"
    assert row["chance"]["rate"] == pytest.approx(0.4)
    assert (row["chance"]["ten_count"], row["chance"]["graded_total"]) == (400, 1000)
    assert row["chance"]["source"] == "CardTrack"
    assert row["chance"]["observed_on"] == "2026-10-13"
    assert row["plan"]["chance_of_ten"] == pytest.approx(0.4)
    assert row["plan"]["chance_basis"] == "set"
    assert auto["chance"]["observed_rows"] == 1

    # The owner's own figure replaces every row's rate.
    yours = client.get("/api/v1/holdings?chance=0.5").json()
    assert yours["chance_of_ten"] == pytest.approx(0.5)
    assert yours["results"][0]["chance"]["basis"] == "yours"
    assert yours["results"][0]["plan"]["chance_of_ten"] == pytest.approx(0.5)


def add_card_pop(conn, key: str, ten: int = 300, total: int = 400) -> None:
    conn.execute(
        """INSERT INTO card_pop (card_key, spec_id, ten_count, graded_total, rate, source,
                                 source_url, matched_name, matched_number, read_on, fetched_at)
           VALUES (?, '12168502', ?, ?, ?, 'CompsAPI (PSA population)',
                   'https://www.psacard.com/spec/psa/12168502', 'Test Card', '001',
                   '2026-12-14', ?)""",
        (key, ten, total, ten / total, NOW),
    )
    conn.commit()


def test_the_cards_own_rate_beats_its_sets_rate(client, conn) -> None:
    key = add_card(conn)
    add_rate(conn, rate=0.4)
    add_card_pop(conn, key, ten=300, total=400)
    client.post("/api/v1/holdings", json={"card_key": key})

    row = client.get("/api/v1/holdings").json()["results"][0]
    assert row["chance"]["basis"] == "card"
    assert row["chance"]["rate"] == pytest.approx(0.75)
    assert (row["chance"]["ten_count"], row["chance"]["graded_total"]) == (300, 400)
    assert row["chance"]["source"] == "CompsAPI (PSA population)"
    assert row["plan"]["chance_of_ten"] == pytest.approx(0.75)
    assert row["plan"]["chance_basis"] == "card"

    # The owner's own figure still wins over both.
    yours = client.get("/api/v1/holdings?chance=0.5").json()["results"][0]
    assert yours["chance"]["basis"] == "yours"
    assert yours["plan"]["chance_of_ten"] == pytest.approx(0.5)


def test_the_card_page_carries_the_cards_own_population(client, conn) -> None:
    key = add_card(conn)
    add_card_pop(conn, key, ten=300, total=400)

    body = client.get(f"/api/v1/cards/{key}").json()
    assert body["card_pop"]["rate"] == pytest.approx(0.75)
    assert body["card_pop"]["ten_count"] == 300
    assert body["card_pop"]["read_on"] == "2026-12-14"


def test_a_set_with_no_rate_falls_back_to_30_percent_and_says_so(client, conn) -> None:
    key = add_card(conn)
    client.post("/api/v1/holdings", json={"card_key": key})

    row = client.get("/api/v1/holdings").json()["results"][0]
    assert row["chance"]["basis"] == "assumption"
    assert row["plan"]["chance_of_ten"] == pytest.approx(0.30)
    assert any("assumption" in note for note in row["plan"]["notes"])


def test_the_card_page_carries_the_set_rate_and_its_source(client, conn) -> None:
    key = add_card(conn)
    add_rate(conn)

    body = client.get(f"/api/v1/cards/{key}").json()
    assert body["gem_rate"]["rate"] == pytest.approx(0.4)
    assert body["gem_rate"]["ten_count"] == 400
    assert body["gem_rate"]["graded_total"] == 1000
    assert body["gem_rate"]["source"] == "CardTrack"
    assert body["gem_rate"]["observed_on"] == "2026-10-13"


def test_a_card_whose_set_has_no_rate_says_none(client, conn) -> None:
    key = add_card(conn)
    assert client.get(f"/api/v1/cards/{key}").json()["gem_rate"] is None


def test_the_spec_picker_lists_only_candidates_from_the_cards_set(client, conn, monkeypatch) -> None:
    from services.workers import card_pop

    key = add_card(conn)
    monkeypatch.setattr(
        card_pop,
        "lookup",
        lambda query, **kw: [
            {"spec_id": 1, "subject": "Foil", "variety": "1st Edition-Test Card", "set": "Set sv01", "year": "2026"},
            {"spec_id": 2, "subject": "Test Card", "variety": None, "set": "Other Set", "year": "2026"},
        ],
    )
    body = client.get(f"/api/v1/cards/{key}/psa-specs").json()
    assert [row["spec_id"] for row in body["results"]] == [1]
    assert body["hidden"] == 1
    assert body["results"][0]["label"] == "Foil · 1st Edition-Test Card · Set sv01 · 2026"


def test_choosing_a_spec_stores_it_and_its_rate(client, conn, monkeypatch) -> None:
    from services.workers import card_pop

    key = add_card(conn)
    add_rate(conn, rate=0.4)
    monkeypatch.setattr(
        card_pop,
        "fetch_spec",
        lambda spec_id, **kw: {
            "spec_id": spec_id,
            "total_graded": 400,
            "grades": {"10": {"graded": 100}},
            "psa_spec_url": "https://www.psacard.com/spec/psa/9788413",
        },
    )
    response = client.post(
        f"/api/v1/cards/{key}/psa-spec",
        json={"spec_id": "9788413", "label": "Foil · 1st Edition-Test Card"},
    )
    assert response.status_code == 200
    assert response.json()["rate"] == pytest.approx(0.25)
    assert response.json()["ten_count"] == 100

    card = client.get(f"/api/v1/cards/{key}").json()
    assert card["card_pop"]["spec_source"] == "user"
    assert card["card_spec"]["spec_id"] == "9788413"
    assert card["card_spec"]["label"] == "Foil · 1st Edition-Test Card"

    client.post("/api/v1/holdings", json={"card_key": key})
    row = client.get("/api/v1/holdings").json()["results"][0]
    assert row["chance"]["basis"] == "card"
    assert row["chance"]["rate"] == pytest.approx(0.25)


def test_a_spec_that_does_not_answer_or_is_not_a_number_is_not_stored(client, conn, monkeypatch) -> None:
    from services.workers import card_pop

    key = add_card(conn)
    bad = client.post(f"/api/v1/cards/{key}/psa-spec", json={"spec_id": "not-a-number"})
    assert bad.status_code == 400

    def wrong_id(spec_id, **kw):
        return {"spec_id": "999", "total_graded": 10, "grades": {"10": {"graded": 1}}}

    monkeypatch.setattr(card_pop, "fetch_spec", wrong_id)
    mismatch = client.post(f"/api/v1/cards/{key}/psa-spec", json={"spec_id": "9788413"})
    assert mismatch.status_code == 422

    def down(spec_id, **kw):
        raise card_pop.ApiError("quota or rate limit reached")

    monkeypatch.setattr(card_pop, "fetch_spec", down)
    unavailable = client.post(f"/api/v1/cards/{key}/psa-spec", json={"spec_id": "9788413"})
    assert unavailable.status_code == 502

    card = client.get(f"/api/v1/cards/{key}").json()
    assert card["card_spec"] is None
    assert card["card_pop"] is None


def add_quote(conn, key: str, company: str, grade: float, value: float) -> None:
    conn.execute(
        """INSERT INTO graded_quote
             (quote_key, card_key, source_id, grading_company, grade, label, value, currency,
              observed_on, source_url, read_at)
           VALUES (?, ?, 'pricecharting_web', ?, ?, ?, ?, 'USD', '2026-12-12',
                   'https://www.pricecharting.com/x', ?)""",
        (f"pricecharting_web:{key}:{company}:{grade:g}", key, company, grade, f"{company} {grade:g}", value, NOW),
    )
    conn.commit()


def add_fee(conn) -> None:
    conn.execute(
        """INSERT INTO grading_company_spec
             (company, tier, currency, fee, ship_out, ship_return, max_declared_value,
              effective_date, source_url, verified_at)
           VALUES ('PSA','Value','USD',39.99,8.0,19.99,500,'2026-12-01',
                   'https://www.psacard.com/pricing','2026-12-10')"""
    )
    conn.commit()


def add_sale(conn, key: str, sale_id: str, grade: float, price: float, sold_on: str) -> None:
    conn.execute(
        """INSERT INTO graded_sale
             (sale_id, dedupe_key, card_key, source_id, grading_company, grade, sold_on,
              price, currency, import_batch, imported_at)
           VALUES (?, ?, ?, 'compsapi', 'PSA', ?, ?, ?, 'USD', 'compsapi-2026-12-14', ?)""",
        (sale_id, f"dedupe:{sale_id}", key, grade, sold_on, price, NOW),
    )
    conn.commit()


def test_the_collection_plan_uses_the_median_sale_and_reports_its_source(client, conn) -> None:
    key = add_card(conn, price=100.0)
    add_rate(conn)
    add_fee(conn)
    add_quote(conn, key, "PSA", 10, 600.0)
    add_quote(conn, key, "GENERIC", 9, 200.0)
    add_sale(conn, key, "compsapi:1", 10, 480.0, "2026-11-20")
    add_sale(conn, key, "compsapi:2", 10, 520.0, "2026-12-05")
    add_sale(conn, key, "compsapi:3", 10, 500.0, "2026-12-01")
    add_sale(conn, key, "compsapi:4", 9, 160.0, "2026-12-03")
    client.post("/api/v1/holdings", json={"card_key": key})

    body = client.get("/api/v1/holdings").json()
    assert body["basis"] == "sales"
    plan = body["results"][0]["plan"]
    assert plan["basis"] == "sales"
    assert plan["ten_value"] == 500.0
    assert plan["nine_value"] == 160.0
    assert plan["guide_ten"] == 600.0
    assert plan["ten_source"]["kind"] == "sale"
    assert plan["ten_source"]["count"] == 3
    assert plan["ten_source"]["read_on"] == "2026-12-10"
    assert plan["nine_source"]["value"] == 160.0


def test_a_collection_without_sales_still_says_its_verdict_rests_on_the_guide(client, conn) -> None:
    key = add_card(conn, price=100.0)
    add_rate(conn)
    add_fee(conn)
    add_quote(conn, key, "PSA", 10, 600.0)
    add_quote(conn, key, "GENERIC", 9, 200.0)
    client.post("/api/v1/holdings", json={"card_key": key})

    body = client.get("/api/v1/holdings").json()
    assert body["basis"] == "guide"
    plan = body["results"][0]["plan"]
    assert plan["basis"] == "guide"
    assert plan["ten_source"]["kind"] == "guide"
    assert plan["ten_source"]["observed_on"] == "2026-12-12"
    assert plan["ten_value"] == 600.0


def test_the_plan_refuses_a_1st_edition_price_below_its_unlimited_copy(client, conn) -> None:
    first = add_card(
        conn,
        key="pokemon:en:sv01:001:first_edition_normal",
        price=350.0,
        variant="first_edition_normal",
    )
    # The same card without the 1st edition stamp, priced higher: the stamped card's
    # number cannot be its own price.
    add_card(conn, key="pokemon:en:sv01:001:normal", price=961.06)
    add_rate(conn)
    add_fee(conn)
    add_quote(conn, first, "PSA", 10, 271125.0)
    add_quote(conn, first, "GENERIC", 9, 47580.84)
    client.post("/api/v1/holdings", json={"card_key": first})

    row = client.get("/api/v1/holdings").json()["results"][0]
    assert row["raw"] is None
    assert row["plan"]["verdict"] == "no_data"
    refusal = row["plan"]["refusals"][0]
    assert "1st edition price" in refusal
    assert "$350.00" in refusal and "$961.06" in refusal
    assert "unlimited printing" in refusal

    card = client.get(f"/api/v1/cards/{first}").json()
    assert "$350.00" in card["raw_refusal"]
    assert "$961.06" in card["raw_refusal"]


def test_the_page_sets_the_postage_and_the_plan_then_includes_it(client, conn) -> None:
    # The outbound leg is the one figure no source publishes, so the page writes it. Until
    # then the plan says it leaves the leg out, and the flag says the same in a form a page
    # can read without matching text.
    key = add_card(conn, price=100.0)
    add_rate(conn)
    add_fee(conn)
    add_quote(conn, key, "PSA", 10, 600.0)
    add_quote(conn, key, "GENERIC", 9, 200.0)
    client.post("/api/v1/holdings", json={"card_key": key})

    before = client.get("/api/v1/holdings").json()
    assert before["postage"]["to_grader"] is None
    plan = before["results"][0]["plan"]
    assert "to_grader" in plan["postage_missing"]
    assert plan["ship_out"] is None
    assert any("outbound postage is not set" in note for note in plan["notes"])
    cost_without = plan["cost"]

    saved = client.post("/api/v1/grading/postage", json={"company": "PSA", "to_grader": 9.5})
    assert saved.status_code == 200
    assert saved.json()["to_grader"]["amount"] == 9.5
    assert saved.json()["to_grader"]["source_kind"] == "user"

    after = client.get("/api/v1/holdings").json()
    assert after["postage"]["to_grader"]["amount"] == 9.5
    plan = after["results"][0]["plan"]
    assert "to_grader" not in plan["postage_missing"]
    assert plan["ship_out"] == 9.5
    assert plan["cost"] == round(cost_without + 9.5, 2)
    # The cost is its parts, so a cost cell can print them and add up. A leg that is not
    # set is the missing side, and the plan names it instead of charging zero silently.
    parts = [plan["fee"], plan["ship_out"], plan["ship_return"], plan["supplies"]]
    assert plan["postage_missing"] == ["from_grader"]
    assert round(sum(part for part in parts if part is not None), 2) == plan["cost"]
    assert not any("outbound postage is not set" in note for note in plan["notes"])

    card = client.get(f"/api/v1/cards/{key}").json()
    assert card["postage"]["to_grader"]["amount"] == 9.5


def test_a_postage_save_with_no_amount_is_refused(client) -> None:
    assert client.post("/api/v1/grading/postage", json={"company": "PSA"}).status_code == 422


def test_a_postage_figure_that_is_not_a_real_number_is_refused(client, conn) -> None:
    # An infinity would pass through the cost arithmetic as a value and turn every verdict
    # false, so the request itself refuses it.
    for bad in ("1e999", "NaN"):
        response = client.post(
            "/api/v1/grading/postage",
            content=f'{{"company":"PSA","to_grader":{bad}}}',
            headers={"Content-Type": "application/json"},
        )
        assert response.status_code == 400
        assert "real amount" in response.json()["detail"]
    assert client.get("/api/v1/grading/postage").json()["to_grader"] is None
    assert conn.execute("SELECT COUNT(*) FROM grading_postage").fetchone()[0] == 0


def test_a_negative_postage_figure_is_refused(client) -> None:
    response = client.post("/api/v1/grading/postage", json={"company": "PSA", "to_grader": -5})
    assert response.status_code == 400
    assert "negative" in response.json()["detail"]


def test_a_1st_edition_the_guide_prices_gets_that_value_as_its_raw_price(client, conn) -> None:
    # The marketplace number is refused, but the guide publishes an ungraded value for this
    # printing: that value is the raw price, with its page and its read date, so the plan can
    # still compare grading with selling raw.
    first = add_card(
        conn,
        key="pokemon:en:sv01:007:first_edition_normal",
        price=350.0,
        variant="first_edition_normal",
    )
    add_card(conn, key="pokemon:en:sv01:007:normal", price=961.06)
    add_rate(conn)
    add_fee(conn)
    add_quote(conn, first, "PSA", 10, 271125.0)
    add_quote(conn, first, "GENERIC", 9, 47580.84)
    conn.execute(
        """INSERT INTO guide_ungraded
             (card_key, source_id, value, currency, label, observed_on, source_url, read_at)
           VALUES (?, 'pricecharting_web', 4500.0, 'USD', 'Charizard [1st Edition] #4',
                   '2026-12-15',
                   'https://www.pricecharting.com/console/pokemon-base-set', ?)""",
        (first, NOW),
    )
    conn.commit()
    client.post("/api/v1/holdings", json={"card_key": first})

    row = client.get("/api/v1/holdings").json()["results"][0]
    assert row["raw"] == 4500.0
    assert row["raw_refusal"] is None
    assert row["raw_guide"]["kind"] == "guide_ungraded"
    assert row["raw_guide"]["label"] == "Charizard [1st Edition] #4"
    assert row["raw_guide"]["observed_on"] == "2026-12-15"
    assert row["plan"]["verdict"] != "no_data"
    assert any("PriceCharting's ungraded value" in note for note in row["plan"]["notes"])

    card = client.get(f"/api/v1/cards/{first}").json()
    assert card["raw_refusal"] is None
    assert card["observed_price"] == 4500.0
    assert card["observed_measure"] == "guide"
    assert "PriceCharting's ungraded value" in card["raw_note"]


def test_a_1st_edition_price_above_its_unlimited_copy_is_used(client, conn) -> None:
    first = add_card(
        conn,
        key="pokemon:en:sv01:002:first_edition_normal",
        price=1200.0,
        variant="first_edition_normal",
    )
    add_card(conn, key="pokemon:en:sv01:002:normal", price=400.0)
    add_rate(conn)
    add_fee(conn)
    add_quote(conn, first, "PSA", 10, 9000.0)
    add_quote(conn, first, "GENERIC", 9, 2000.0)
    client.post("/api/v1/holdings", json={"card_key": first})

    row = client.get("/api/v1/holdings").json()["results"][0]
    assert row["raw"] == 1200.0
    assert row["raw_refusal"] is None
    assert row["plan"]["verdict"] != "no_data"


def test_a_search_result_and_the_catalogue_say_a_card_is_owned(client, conn) -> None:
    key = add_card(conn)
    client.post("/api/v1/holdings", json={"card_key": key})

    found = client.get("/api/v1/cards/search?q=Test").json()["results"]
    assert [row["owned"] for row in found] == [1]

    listed = client.get("/api/v1/cards?limit=10").json()["results"]
    assert listed[0]["owned"] == 1


def test_an_unknown_card_cannot_be_marked_owned(client) -> None:
    response = client.post("/api/v1/holdings", json={"card_key": "pokemon:en:nope:1:normal"})
    assert response.status_code == 404


def test_the_collection_backup_restores_after_the_holding_table_is_wiped(client, conn) -> None:
    key = add_card(conn)
    client.post("/api/v1/holdings", json={"card_key": key})

    path = collection_backup.backup_path(conn)
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["count"] == 1
    assert payload["holdings"][0]["card_key"] == key
    assert payload["holdings"][0]["name"] == "Test Card"

    conn.execute("DELETE FROM holding")
    conn.commit()
    restored = client.get("/api/v1/holdings").json()
    assert restored["total"] == 1
    assert restored["results"][0]["card_key"] == key
    assert conn.execute("SELECT COUNT(*) FROM holding").fetchone()[0] == 1


def test_clearing_the_collection_clears_the_backup_so_it_does_not_return(client, conn) -> None:
    key = add_card(conn)
    client.post("/api/v1/holdings", json={"card_key": key})
    client.delete(f"/api/v1/holdings/{key}")

    payload = json.loads(collection_backup.backup_path(conn).read_text(encoding="utf-8"))
    assert payload["count"] == 0
    assert payload["holdings"] == []

    conn.execute("DELETE FROM holding")
    conn.commit()
    assert client.get("/api/v1/holdings").json()["total"] == 0


def test_the_collection_backup_can_be_downloaded_as_a_file(client, conn) -> None:
    key = add_card(conn)
    client.post("/api/v1/holdings", json={"card_key": key})

    response = client.get("/api/v1/holdings/backup")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/json")
    assert response.headers["content-disposition"].startswith(
        'attachment; filename="cardsignal-collection-'
    )
    assert response.headers["content-disposition"].endswith('.json"')
    payload = response.json()
    assert payload["count"] == 1
    assert payload["holdings"][0]["card_key"] == key
    assert payload["holdings"][0]["name"] == "Test Card"

    # The download also restores an empty table before it makes the file.
    conn.execute("DELETE FROM holding")
    conn.commit()
    restored = client.get("/api/v1/holdings/backup")
    assert restored.json()["count"] == 1
    assert restored.json()["holdings"][0]["card_key"] == key


def test_uploading_a_backup_file_restores_cards_and_updates_the_automatic_backup(
    client, conn
) -> None:
    old_key = add_card(conn, key="pokemon:en:sv01:001:normal")
    existing_key = add_card(conn, key="pokemon:en:sv01:002:normal")
    client.post("/api/v1/holdings", json={"card_key": old_key})
    downloaded = client.get("/api/v1/holdings/backup").json()

    # Start with one different card and no automatic backup file: only the upload can
    # bring the old card back.
    conn.execute("DELETE FROM holding")
    conn.commit()
    path = collection_backup.backup_path(conn)
    if path.exists():
        path.unlink()
    client.post("/api/v1/holdings", json={"card_key": existing_key})
    if path.exists():
        path.unlink()

    upload = {
        "version": 1,
        "holdings": [
            {
                "card_key": old_key,
                "name": "Test Card",
                "paid_usd": 12.5,
                "added_at": downloaded["holdings"][0]["added_at"],
            },
            {"card_key": "pokemon:en:nope:1:normal", "paid_usd": None, "added_at": None},
        ],
    }
    response = client.post("/api/v1/holdings/restore", json=upload)

    assert response.status_code == 200
    body = response.json()
    assert body["restored"] == 1
    assert body["missing_catalogue"] == 1
    assert body["total"] == 2
    assert conn.execute(
        "SELECT paid_usd FROM holding WHERE card_key = ?", (old_key,)
    ).fetchone()[0] == 12.5
    listed = client.get("/api/v1/holdings").json()
    assert {row["card_key"] for row in listed["results"]} == {old_key, existing_key}

    # The upload saves the merged collection to the automatic backup, so a later wipe
    # still restores it without another upload.
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["count"] == 2
    assert {row["card_key"] for row in payload["holdings"]} == {old_key, existing_key}
    conn.execute("DELETE FROM holding")
    conn.commit()
    automatic = client.get("/api/v1/holdings").json()
    assert {row["card_key"] for row in automatic["results"]} == {old_key, existing_key}


def test_uploading_a_bad_backup_file_is_refused(client, conn) -> None:
    response = client.post("/api/v1/holdings/restore", json={"holdings": ["not-a-card"]})
    assert response.status_code == 422
    assert client.get("/api/v1/holdings").json()["total"] == 0


def test_adding_a_card_after_a_wipe_restores_the_old_backup_first(client, conn) -> None:
    old_key = add_card(conn, key="pokemon:en:sv01:001:normal")
    new_key = add_card(conn, key="pokemon:en:sv01:002:normal")
    client.post("/api/v1/holdings", json={"card_key": old_key})

    # Simulate a wiped holding table while the old backup still has the first card.
    conn.execute("DELETE FROM holding")
    conn.commit()
    added = client.post("/api/v1/holdings", json={"card_key": new_key})

    assert added.status_code == 200
    assert added.json()["total"] == 2, "the old card must be restored before the new one is saved"
    listed = client.get("/api/v1/holdings").json()
    assert {row["card_key"] for row in listed["results"]} == {old_key, new_key}
    payload = json.loads(collection_backup.backup_path(conn).read_text(encoding="utf-8"))
    assert payload["count"] == 2
    assert {row["card_key"] for row in payload["holdings"]} == {old_key, new_key}
