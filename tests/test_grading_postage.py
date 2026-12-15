"""Postage: the band a one-card submission falls in, the source it carries, and its refusals.

Roadmap item 4 follow-up. The rule under test is the one the fee import broke: postage is
never 0 because a fee page is silent. A return leg is a published chart cell or a number
the owner set, and a ladder with neither says so instead of charging nothing.
"""

from __future__ import annotations

from datetime import date

import pytest

from packages.grading import economics
from packages.common import db
from services.workers import grading_postage

TODAY = date(2026, 12, 10)


def chart(value, *, company="PSA", direction="from_grader", basis="published"):
    return {
        "company": company,
        "direction": direction,
        "amount": value,
        "min_cards": 1,
        "max_cards": 4,
        "max_insured_value": None,
        "method": "Domestic return shipping",
        "effective_date": "2026-12-01",
        "source_kind": basis,
        "source_url": None if basis == "user" else "https://www.psacard.com/info/postage",
        "verified_at": "2026-12-10",
    }


def band(value, cap, **extra):
    row = chart(value, **extra)
    row["max_insured_value"] = cap
    return row


def test_the_band_is_the_smallest_ceiling_that_still_covers_the_card():
    rows = [band(19.99, 2000), band(34.99, 12500), band(49.99, 25000), band(139.99, None)]

    assert economics.pick_postage(rows, value=500)["amount"] == 19.99
    assert economics.pick_postage(rows, value=2001)["amount"] == 34.99
    assert economics.pick_postage(rows, value=13100)["amount"] == 49.99
    assert economics.pick_postage(rows, value=800000)["amount"] == 139.99


def test_a_number_you_set_beats_the_chart_and_says_it_is_yours():
    rows = [band(34.99, 12500), chart(12.0, basis="user")]

    picked = economics.pick_postage(rows, value=3000)

    assert picked["amount"] == 12.0
    assert picked["source_kind"] == "user"


def test_a_band_for_a_bigger_submission_is_not_used_for_one_card():
    big = band(55.00, 5000)
    big["min_cards"], big["max_cards"] = 101, 300

    assert economics.pick_postage([big], value=1000) is None


def test_a_card_above_every_band_has_no_postage_rather_than_the_top_one():
    rows = [band(19.99, 2000), band(34.99, 12500)]

    assert economics.pick_postage(rows, value=20000) is None


def test_a_chart_is_imported_with_its_page_and_a_duplicate_is_not_written_twice(conn, tmp_path):
    path = tmp_path / "postage.csv"
    path.write_text(
        "company,direction,amount,min_cards,max_cards,max_insured_value,method,"
        "effective_date,source_url\n"
        "PSA,from_grader,19.99,1,4,2000,Domestic,2026-12-01,https://www.psacard.com/info/postage\n"
        "CGC,return,25.00,1,5,5000,FedEx Ground,2026-12-01,https://www.cgcgrading.com/rates\n",
        encoding="utf-8",
    )

    first = grading_postage.import_file(conn, path)
    second = grading_postage.import_file(conn, path)

    assert first["imported"] == 2
    assert second["imported"] == 0 and second["duplicates"] == 2
    rows = grading_postage.rows_for(conn)
    assert rows["PSA"]["from_grader"][0]["amount"] == 19.99
    assert rows["CGC"]["from_grader"][0]["amount"] == 25.00


def test_a_postage_row_without_its_page_is_refused(conn, tmp_path):
    path = tmp_path / "postage.csv"
    path.write_text(
        "company,direction,amount,min_cards,max_cards,max_insured_value,effective_date,source_url\n"
        "PSA,from_grader,19.99,1,4,2000,2026-12-01,\n"
        "XYZ,from_grader,19.99,1,4,2000,2026-12-01,https://example.com\n"
        "PSA,sideways,19.99,1,4,2000,2026-12-01,https://www.psacard.com/info/postage\n",
        encoding="utf-8",
    )

    report = grading_postage.import_file(conn, path)

    assert report["imported"] == 0
    reasons = " | ".join(item["reason"] for item in report["refused"])
    assert "source_url" in reasons
    assert "is not one of" in reasons
    assert "direction" in reasons


def test_your_own_number_is_stored_as_yours_with_its_date(conn):
    grading_postage.set_user(conn, "PSA", "to_grader", 9.5, note="USPS flat rate box", day="2026-12-10")

    row = conn.execute("SELECT * FROM grading_postage").fetchone()

    assert row["amount"] == 9.5
    assert row["source_kind"] == "user"
    assert row["source_url"] is None
    assert row["verified_at"] == "2026-12-10"
    assert row["notes"] == "USPS flat rate box"


def test_the_ladder_charges_the_published_return_leg_and_the_owner_leg():
    result = economics.compare(
        raw_price=100.0,
        raw_currency="USD",
        sales=[{"grading_company": "PSA", "grade": 10.0, "price": 3000.0, "currency": "USD"}],
        fees={"PSA": [{"tier": "Value", "fee": 39.99, "effective_date": "2026-12-01",
                       "source_url": "https://www.psacard.com/services/tradingcardgrading",
                       "verified_at": "2026-12-10", "max_declared_value": 500,
                       "turnaround_days_max": 85}]},
        postage={"PSA": {
            "to_grader": [chart(9.5, direction="to_grader", basis="user")],
            "from_grader": [band(19.99, 2000), band(34.99, 12500)],
        }},
        today=TODAY,
    )

    ladder = result["ladders"][0]
    # $3,000 declared falls in the $12,500 band, so the return leg is $34.99 and not $19.99.
    assert ladder["ship_out"] == 9.5
    assert ladder["ship_return"] == 34.99
    assert ladder["cost"] == pytest.approx(39.99 + 9.5 + 34.99 + 1.5)
    assert ladder["postage"]["from_grader"]["source_url"] == "https://www.psacard.com/info/postage"
    assert ladder["postage"]["to_grader"]["basis"] == "user"
    assert ladder["postage_missing"] == []


def test_a_postage_figure_that_is_not_a_real_number_is_refused_by_the_worker(conn):
    with pytest.raises(grading_postage.Refusal):
        grading_postage.set_user(conn, "PSA", "to_grader", float("inf"))
    with pytest.raises(grading_postage.Refusal):
        grading_postage.set_user(conn, "PSA", "to_grader", float("nan"))
    assert grading_postage.rows_for(conn) == {}


def test_a_ladder_with_no_inbound_postage_says_so_and_points_at_the_page():
    result = economics.compare(
        raw_price=100.0,
        raw_currency="USD",
        sales=[{"grading_company": "PSA", "grade": 10.0, "price": 300.0, "currency": "USD"}],
        fees={"PSA": [{"tier": "Value", "fee": 39.99, "effective_date": "2026-12-01",
                       "source_url": "https://www.psacard.com/services/tradingcardgrading",
                       "verified_at": "2026-12-10", "max_declared_value": 500,
                       "turnaround_days_max": 85}]},
        postage={"PSA": {"to_grader": [], "from_grader": [band(19.99, 2000)]}},
        today=TODAY,
    )

    ladder = result["ladders"][0]
    assert ladder["ship_out"] is None
    # A flag for the page and a sentence for the reader: the reader is told the numbers are
    # a little too high and that the figure is theirs to set here, not in a script.
    assert ladder["postage_missing"] == ["to_grader"]
    assert any("a little too high" in line for line in ladder["refusals"])
    assert any("on this page" in line for line in ladder["refusals"])
    assert not any("set_grading_postage.py" in line for line in ladder["refusals"])


def test_the_card_page_uses_the_imported_chart(conn):
    from tests.test_grading_ladder import add_card, add_fee, add_sale
    from services.api import queries

    key = add_card(conn)
    add_sale(conn, key, price=455.0)
    add_fee(conn, fee=39.99, ship_out=7.0, ship_return=19.99)

    ladder = queries.grading_comparison(conn, key)["ladders"][0]

    assert ladder["ship_out"] == 7.0
    assert ladder["ship_return"] == 19.99
    assert ladder["cost"] == pytest.approx(39.99 + 7.0 + 19.99 + 1.5)
    assert ladder["postage"]["from_grader"]["basis"] == "published"
