"""The raw-versus-graded ladder: the arithmetic, the break-even, and every refusal.

Roadmap item 4. The rules under test: a ladder exists only when the raw price, a graded
sale and the company's fee schedule all exist; the break-even grade is the lowest grade
whose profit is not negative; and nothing is filled in for a grade or a company that has
no row.
"""

from __future__ import annotations

from datetime import date

import pytest

from packages.grading import economics
from services.api import queries
from services.workers import grading_fees

NOW = "2026-12-07T00:00:00Z"
TODAY = date(2026, 12, 10)


def add_card(conn, *, raw: float | None = 18.0, currency: str = "USD") -> str:
    conn.execute(
        """INSERT OR IGNORE INTO card_set
             (set_id, game_id, lang, name, metadata_source, updated_at)
           VALUES ('sv03.5','pokemon','en','Set sv03.5','tcgdex_meta',?)""",
        (NOW,),
    )
    key = "pokemon:en:sv03.5:199:normal"
    conn.execute(
        """INSERT OR IGNORE INTO card
             (card_key, game_id, set_id, lang, local_id, name, variant, rarity,
              metadata_source, metadata_confidence, created_at, updated_at)
           VALUES (?,'pokemon','sv03.5','en','199','Charizard ex','normal','Rare',
                   'tcgdex_meta',1.0,?,?)""",
        (key, NOW, NOW),
    )
    conn.execute(
        """INSERT OR IGNORE INTO market_product
             (product_id, source_id, external_id, card_key, mapping_status, product_type,
              printing, first_seen_at, last_seen_at)
           VALUES ('tcgcsv_archive:1:Holofoil','tcgcsv_archive','1',?,'mapped','raw',
                   'Holofoil',?,?)""",
        (key, NOW, NOW),
    )
    if raw is not None:
        conn.execute(
            """INSERT OR REPLACE INTO daily_bar
                 (product_id, bar_date, agg_market, currency, n_observations,
                  staleness_days, is_interpolated, bar_source)
               VALUES ('tcgcsv_archive:1:Holofoil','2026-12-06',?,?,1,0,0,'derived')""",
            (raw, currency),
        )
    conn.commit()
    return key


def add_sale(conn, key, *, company="PSA", grade=10.0, price=455.0, currency="USD", day="2026-11-30"):
    conn.execute(
        """INSERT OR IGNORE INTO graded_sale
             (sale_id, dedupe_key, card_key, source_id, grading_company, grade, sold_on,
              price, currency, imported_at)
           VALUES (?,?,?,?,?,?,?,?,?,?)""",
        (
            f"{key}-{company}-{grade}-{day}-{price}",
            f"d-{key}-{company}-{grade}-{day}-{price}",
            key,
            "ebay_csv",
            company,
            grade,
            day,
            price,
            currency,
            NOW,
        ),
    )
    conn.commit()


def add_fee(conn, *, company="PSA", tier="Value", fee=24.99, ship_out=8.0, ship_return=19.99,
            effective="2026-12-01", verified="2026-12-05", cap=499.0):
    conn.execute(
        """INSERT OR IGNORE INTO grading_company_spec
             (company, tier, currency, fee, ship_out, ship_return, max_declared_value,
              turnaround_days_min, turnaround_days_max, effective_date, source_url,
              verified_at)
           VALUES (?,?,'USD',?,?,?,?,20,45,?,?,?)""",
        (company, tier, fee, ship_out, ship_return, cap, effective,
         "https://www.psacard.com/pricing", verified),
    )
    # Postage is its own table: the fee row's legs are not read by the ladder. The outbound
    # leg is the owner's own number; the return leg is a chart cell.
    add_postage(conn, company=company, direction="to_grader", amount=ship_out,
                basis="user", verified=verified)
    add_postage(conn, company=company, direction="from_grader", amount=ship_return,
                basis="published", verified=verified)
    conn.commit()


def add_postage(conn, *, company="PSA", direction="from_grader", amount=19.99,
                basis="published", cap=None, min_cards=1, max_cards=4,
                verified="2026-12-05", effective="2026-12-01"):
    conn.execute(
        """INSERT INTO grading_postage
             (company, direction, currency, amount, min_cards, max_cards,
              max_insured_value, method, effective_date, source_kind, source_url,
              verified_at, notes)
           VALUES (?,?,'USD',?,?,?,?,?,?,?,?,?,NULL)""",
        (
            company, direction, amount, min_cards, max_cards, cap,
            "Domestic return shipping", effective, basis,
            None if basis == "user" else "https://www.psacard.com/info/postage",
            verified,
        ),
    )
    conn.commit()


def test_the_ladder_subtracts_the_fee_the_postage_and_the_raw_sale(conn):
    key = add_card(conn)
    add_sale(conn, key, grade=10.0, price=455.0)
    add_fee(conn)

    result = economics.compare(
        raw_price=18.0,
        raw_currency="USD",
        sales=[{"grading_company": "PSA", "grade": 10.0, "price": 455.0, "currency": "USD"}],
        fees={"PSA": [dict(conn.execute("SELECT * FROM grading_company_spec").fetchone())]},
        postage={
            "PSA": {
                "to_grader": [dict(conn.execute(
                    "SELECT * FROM grading_postage WHERE direction = 'to_grader'").fetchone())],
                "from_grader": [dict(conn.execute(
                    "SELECT * FROM grading_postage WHERE direction = 'from_grader'").fetchone())],
            }
        },
        today=TODAY,
    )

    ladder = result["ladders"][0]
    row = ladder["rows"][0]
    assert ladder["cost"] == pytest.approx(24.99 + 8.0 + 19.99 + 1.50)
    assert row["net"] == pytest.approx(455.0 * 0.8675 - 0.30 - 8.0, abs=0.01)
    assert ladder["raw_net"] == pytest.approx(18.0 * 0.8675 - 0.30 - 5.0, abs=0.01)
    assert row["profit"] == pytest.approx(row["net"] - ladder["cost"] - ladder["raw_net"], abs=0.02)


def test_the_break_even_is_the_lowest_grade_that_does_not_lose_money(conn):
    key = add_card(conn, raw=220.0)
    for grade, price in ((10.0, 2400.0), (9.0, 800.0), (8.0, 450.0)):
        add_sale(conn, key, grade=grade, price=price)
    add_fee(conn, fee=59.99, ship_out=25.0, ship_return=34.99, cap=2500.0)

    result = queries.grading_comparison(conn, key)

    ladder = result["ladders"][0]
    assert ladder["break_even_grade"] == 8.0
    flags = {row["label"]: row["break_even"] for row in ladder["rows"]}
    assert flags == {"10": True, "9": True, "8": True}


def test_a_grade_that_loses_money_is_shown_as_negative_not_hidden(conn):
    key = add_card(conn, raw=220.0)
    add_sale(conn, key, grade=10.0, price=240.0)
    add_fee(conn, fee=59.99, ship_out=25.0, ship_return=34.99)

    result = queries.grading_comparison(conn, key)

    ladder = result["ladders"][0]
    assert ladder["rows"][0]["profit"] < 0
    assert ladder["break_even_grade"] is None


def test_no_fee_row_means_no_ladder_and_a_named_refusal(conn):
    key = add_card(conn)
    add_sale(conn, key)

    result = queries.grading_comparison(conn, key)

    assert result["ladders"] == []
    assert any("no PSA grading fee" in line for line in result["refusals"])


def test_no_graded_sale_means_the_comparison_refuses(conn):
    key = add_card(conn)
    add_fee(conn)

    result = queries.grading_comparison(conn, key)

    assert result["ladders"] == []
    assert any("no graded sale or grade value" in line for line in result["refusals"])


def test_no_raw_price_means_the_comparison_refuses(conn):
    key = add_card(conn, raw=None)
    add_sale(conn, key)
    add_fee(conn)

    result = queries.grading_comparison(conn, key)

    assert result["ladders"] == []
    assert any("no observed raw price" in line for line in result["refusals"])


def test_a_euro_raw_price_is_not_compared_with_dollar_sales():
    fee_row = {
        "tier": "Value",
        "fee": 24.99,
        "ship_out": 8.0,
        "ship_return": 19.99,
        "effective_date": "2026-12-01",
        "source_url": "https://www.psacard.com/pricing",
        "verified_at": "2026-12-05",
        "max_declared_value": 499.0,
        "turnaround_days_max": 45,
    }

    result = economics.compare(
        raw_price=15.0,
        raw_currency="EUR",
        sales=[{"grading_company": "PSA", "grade": 10.0, "price": 455.0, "currency": "USD"}],
        fees={"PSA": [fee_row]},
        today=TODAY,
    )

    assert result["ladders"] == []
    assert any("in EUR" in line for line in result["refusals"])


def test_a_non_usd_sale_is_kept_out_and_named(conn):
    key = add_card(conn)
    add_sale(conn, key, price=400.0, currency="EUR")
    add_sale(conn, key, price=450.0, currency="USD", day="2026-11-29")
    add_fee(conn)

    result = queries.grading_comparison(conn, key)

    ladder = result["ladders"][0]
    assert ladder["rows"][0]["sales"] == 1
    assert ladder["rows"][0]["median"] == 450.0
    assert any("not in USD" in line for line in ladder["refusals"])


def test_a_stale_fee_is_used_but_flagged(conn):
    key = add_card(conn)
    add_sale(conn, key)
    add_fee(conn, verified="2026-08-01")

    result = queries.grading_comparison(conn, key)

    ladder = result["ladders"][0]
    assert ladder["rows"]
    assert any("older than 90" in line for line in ladder["refusals"])


def test_the_cheapest_tier_the_card_fits_in_is_the_one_used(conn):
    key = add_card(conn)
    add_sale(conn, key, price=455.0)
    add_fee(conn, tier="Bulk", fee=18.0, cap=199.0)
    add_fee(conn, tier="Value", fee=24.99, cap=499.0)
    add_fee(conn, tier="Express", fee=199.0, cap=None)

    result = queries.grading_comparison(conn, key)

    assert result["ladders"][0]["tier"] == "Value"


def test_two_companies_are_two_ladders_never_one_average(conn):
    key = add_card(conn)
    add_sale(conn, key, company="PSA", price=455.0)
    add_sale(conn, key, company="CGC", grade=9.5, price=240.0)
    add_fee(conn)
    add_fee(conn, company="CGC", tier="Economy", fee=20.0, cap=1000.0)

    result = queries.grading_comparison(conn, key)

    assert [lad["company"] for lad in result["ladders"]] == ["CGC", "PSA"]
    assert {lad["rows"][0]["median"] for lad in result["ladders"]} == {240.0, 455.0}


def test_the_card_detail_carries_the_ladder(conn):
    key = add_card(conn)
    add_sale(conn, key)
    add_fee(conn)

    card = queries.card_detail(conn, key)

    assert card["grading"]["ladders"][0]["company"] == "PSA"
    assert card["grading"]["ladders"][0]["rows"][0]["label"] == "10"


def test_a_fee_row_needs_its_source_page_and_a_real_amount(conn, tmp_path):
    header = (
        "company,tier,fee,ship_out,ship_return,effective_date,source_url"
    )
    path = tmp_path / "fees.csv"
    path.write_text(
        header
        + "\nPSA,Value,24.99,8,19.99,2026-12-01,https://www.psacard.com/pricing"
        + "\nPSA,Express,0,8,19.99,2026-12-01,https://www.psacard.com/pricing"
        + "\nPSA,Super,99,8,19.99,2026-12-01,"
        + "\nXYZ,Value,10,1,1,2026-12-01,https://example.com"
        + "\nPSA,Bad,10,1,1,2026-13-01,https://example.com\n",
        encoding="utf-8",
    )

    report = grading_fees.import_file(conn, path)

    assert report["imported"] == 1
    reasons = [item["reason"] for item in report["refused"]]
    assert any("not a positive amount" in reason for reason in reasons)
    assert any("source_url" in reason for reason in reasons)
    assert any("is not one of" in reason for reason in reasons)
    assert any("effective_date" in reason for reason in reasons)


def test_importing_the_same_fee_file_twice_changes_nothing(conn, tmp_path):
    path = tmp_path / "fees.csv"
    path.write_text(
        "company,tier,fee,ship_out,ship_return,effective_date,source_url\n"
        "CGC,Economy,20,8,15,2026-12-01,https://www.cgccards.com/pricing\n",
        encoding="utf-8",
    )

    first = grading_fees.import_file(conn, path)
    second = grading_fees.import_file(conn, path)

    assert first["imported"] == 1
    assert second["imported"] == 0
    assert second["duplicates"] == 1


def test_a_tier_with_a_minimum_order_is_not_picked_for_one_card():
    """PSA Bulk is $31.99 and needs 15 cards; a one-card ladder must use Value at $39.99."""
    rows = [
        {"tier": "Bulk", "fee": 31.99, "max_declared_value": 500, "min_cards": 15},
        {"tier": "Value", "fee": 39.99, "max_declared_value": 500, "min_cards": 1},
    ]

    picked = economics.pick_tier(rows, sales=[{"price": 300.0}])

    assert picked["tier"] == "Value"


def test_a_tier_with_no_recorded_minimum_is_still_usable():
    rows = [
        {"tier": "Bulk", "fee": 31.99, "max_declared_value": 500},
        {"tier": "Value", "fee": 39.99, "max_declared_value": 500},
    ]

    assert economics.pick_tier(rows, sales=[])["tier"] == "Bulk"


def test_a_sold_out_tier_is_skipped_and_a_value_above_every_cap_takes_the_highest_cap():
    rows = [
        {"tier": "Base", "fee": 14.95, "max_declared_value": 500, "available": 0},
        {"tier": "Express", "fee": 79.95, "max_declared_value": 2500, "available": 1},
        {"tier": "WalkThrough", "fee": 300.00, "max_declared_value": 100000, "available": 1},
    ]

    assert economics.pick_tier(rows, sales=[{"price": 500.0}])["tier"] == "Express"

    capped = [
        {"tier": "Economy", "fee": 20.00, "max_declared_value": 1000, "available": 1},
        {"tier": "WalkThrough", "fee": 300.00, "max_declared_value": 100000, "available": 1},
    ]
    assert economics.pick_tier(capped, sales=[{"price": 120000.0}])["tier"] == "WalkThrough"
