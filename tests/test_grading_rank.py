"""The "what to grade" list: expected profit at PSA after fees, postage and the chance of a 10.

These tests pin the arithmetic (chance x net grade 10 + rest x net grade 9 - fee - postage
- supplies - net raw), the ranking by expected profit, and the refusals: a card with no
observed chance of a 10 is listed unranked with the reason instead of priced on the 30%
assumption, and a card with only one of the two values is not on the list at all.
"""

from __future__ import annotations

from packages.grading import economics
from services.api import queries

NOW = "2026-12-07T00:00:00Z"


def add_card(conn, key: str, name: str, *, raw: float | None, local_id: str = "1",
             raw_on: str = "2026-12-06", variant: str = "normal") -> str:
    conn.execute(
        """INSERT OR IGNORE INTO card_set (set_id, game_id, lang, name, metadata_source, updated_at)
           VALUES ('sv03.5','pokemon','en','Set sv03.5','tcgdex_meta',?)""",
        (NOW,),
    )
    conn.execute(
        """INSERT OR IGNORE INTO card
             (card_key, game_id, set_id, lang, local_id, name, variant, rarity,
              metadata_source, metadata_confidence, created_at, updated_at)
           VALUES (?,'pokemon','sv03.5','en',?,?,?,'Rare','tcgdex_meta',1.0,?,?)""",
        (key, local_id, name, variant, NOW, NOW),
    )
    if raw is not None:
        conn.execute(
            """INSERT OR REPLACE INTO card_signal
                 (card_key, product_id, asof, price, computed_at)
               VALUES (?, 'tcgcsv_archive:1:Holofoil', ?, ?, ?)""",
            (key, raw_on, raw, NOW),
        )
    conn.commit()
    return key


def add_guide(
    conn,
    key: str,
    value: float,
    *,
    label: str = "Charizard [1st Edition] #4",
    day: str = "2026-12-15",
) -> None:
    """PriceCharting's ungraded value for this printing, read from a set page."""
    conn.execute(
        """INSERT OR REPLACE INTO guide_ungraded
             (card_key, source_id, value, currency, label, observed_on, source_url, read_at)
           VALUES (?, 'pricecharting_web', ?, 'USD', ?, ?,
                   'https://www.pricecharting.com/console/pokemon-base-set', ?)""",
        (key, value, label, day, NOW),
    )
    conn.commit()


def add_quote(conn, key: str, value: float, *, company: str = "PSA", grade: float = 10.0,
              currency: str = "USD", day: str = "2026-12-09") -> None:
    conn.execute(
        """INSERT OR REPLACE INTO graded_quote
             (quote_key, card_key, source_id, grading_company, grade, label, value, currency,
              observed_on, source_url, read_at)
           VALUES (?,?,'pricecharting_web',?,?,?,?,?,?,?,?)""",
        (
            f"pricecharting_web:{key}:{company}:{grade}",
            key,
            company,
            grade,
            f"{company} {grade:g}",
            value,
            currency,
            day,
            "https://www.pricecharting.com/game/pokemon-x/card-1",
            NOW,
        ),
    )
    conn.commit()


def add_fee(conn, *, fee=39.99, cap=None, tier="Value", min_cards=None):
    conn.execute(
        """INSERT INTO grading_company_spec
             (company, tier, currency, fee, ship_out, ship_return, max_declared_value,
              effective_date, source_url, verified_at, min_cards)
           VALUES ('PSA', ?, 'USD', ?, 0, 0, ?, '2026-12-01',
                   'https://www.psacard.com/fees', '2026-12-01', ?)""",
        (tier, fee, cap, min_cards),
    )
    conn.commit()


def add_set_rate(conn, rate=0.25, *, set_id="sv03.5"):
    conn.execute(
        """INSERT OR REPLACE INTO gem_rate
             (set_id, source_set_id, set_name, graded_total, ten_count, rate, source,
              source_url, observed_on, imported_at)
           VALUES (?, ?, 'Set sv03.5', 1000, ?, ?, 'CardTrack',
                   'https://cardtrack.com/data/psa-10-rate-by-set', '2026-10-13', ?)""",
        (set_id, set_id, int(round(rate * 1000)), rate, NOW),
    )
    conn.commit()


def add_card_rate(conn, key, rate=0.40):
    conn.execute(
        """INSERT OR REPLACE INTO card_pop
             (card_key, spec_id, ten_count, graded_total, rate, source, source_url,
              read_on, fetched_at, spec_source)
           VALUES (?, '999', ?, 100, ?, 'CompsAPI (PSA population)',
                   'https://www.psacard.com/spec/psa/999', '2026-12-14', ?, 'lookup')""",
        (key, int(round(rate * 100)), rate, NOW),
    )
    conn.commit()


def add_postage(conn, direction="to_grader", amount=9.50, *, source_kind="user",
                max_insured=None, method="test"):
    url = None if source_kind == "user" else "https://www.psacard.com/shipping"
    conn.execute(
        """INSERT INTO grading_postage
             (company, direction, currency, amount, min_cards, max_cards,
              max_insured_value, method, effective_date, source_kind, source_url,
              verified_at)
           VALUES ('PSA', ?, 'USD', ?, 1, 4, ?, ?, '2026-12-01', ?, ?, '2026-12-01')""",
        (direction, amount, max_insured, method, source_kind, url),
    )
    conn.commit()


def add_ranking_inputs(conn, rate=0.25, *, postage=True):
    add_fee(conn, fee=39.99, cap=None)
    if postage:
        add_postage(conn, "to_grader", 9.50)
        add_postage(conn, "from_grader", 19.99, source_kind="published", max_insured=None)
    add_set_rate(conn, rate)


def expected_profit_for(raw, ten, nine, rate, *, fee=39.99, ship_out=9.50, ship_back=19.99):
    assumptions = economics.DEFAULT_ASSUMPTIONS
    net_ten = economics.net_sale(ten, shipping=assumptions.ship_graded, assumptions=assumptions)
    net_nine = economics.net_sale(nine, shipping=assumptions.ship_graded, assumptions=assumptions)
    raw_net = economics.net_sale(raw, shipping=assumptions.ship_raw, assumptions=assumptions)
    cost = fee + ship_out + ship_back + assumptions.supplies
    return round(round(rate * net_ten + (1 - rate) * net_nine, 2) - cost - raw_net, 2)


def test_the_list_is_ordered_by_expected_profit_and_carries_every_part(conn):
    add_fee(conn, fee=39.99)
    add_postage(conn, "from_grader", 19.99, source_kind="published", max_insured=None)
    add_postage(conn, "to_grader", 9.50)
    add_set_rate(conn, 0.25)
    # Big gap, small chance: $20 raw, $320 at grade 10, $25 at grade 9, set rate 25%.
    add_card(conn, "pokemon:en:sv03.5:1:normal", "Big Gap Low Rate", raw=20.0, local_id="1")
    add_quote(conn, "pokemon:en:sv03.5:1:normal", 320.0)
    add_quote(conn, "pokemon:en:sv03.5:1:normal", 25.0, company="GENERIC", grade=9.0)
    # Smaller gap, high chance: $100 raw, $220 at grade 10, $150 at grade 9, card rate 80%.
    add_card(conn, "pokemon:en:sv03.5:2:normal", "Small Gap High Rate", raw=100.0, local_id="2")
    add_quote(conn, "pokemon:en:sv03.5:2:normal", 220.0)
    add_quote(conn, "pokemon:en:sv03.5:2:normal", 150.0, company="GENERIC", grade=9.0)
    add_card_rate(conn, "pokemon:en:sv03.5:2:normal", 0.80)

    data = queries.grading_rank(conn)

    assert [row["name"] for row in data["results"]] == [
        "Small Gap High Rate",
        "Big Gap Low Rate",
    ]
    first = data["results"][0]
    assert first["raw"] == 100.0
    assert first["psa10"] == 220.0
    assert first["gap"] == 120.0
    assert first["raw_on"] == "2026-12-06"
    assert first["quote_on"] == "2026-12-09"
    assert first["chance"]["rate"] == 0.8
    assert first["chance"]["basis"] == "card"
    assert first["expected_profit"] == expected_profit_for(100.0, 220.0, 150.0, 0.8)
    assert first["expected_profit"] == first["plan"]["expected_profit"]
    assert first["plan"]["cost"] == round(39.99 + 9.50 + 19.99 + 1.50, 2)
    assert first["plan"]["ship_out"] == 9.50
    assert first["plan"]["ship_return"] == 19.99
    assert first["plan"]["fee"] == 39.99
    assert first["verdict"] == "grade"
    assert first["plan"]["verdict"] == "grade"
    assert data["total"] == 2
    assert data["unranked_total"] == 0
    assert data["rule"]["postage_missing"] is False
    assert data["postage"]["to_grader"]["amount"] == 9.50
    assert data["rule"]["chance"] == {"card_rows": 1, "set_rows": 1, "no_rate_rows": 0}
    assert data["rule"]["verdicts"] == {"grade": 1, "sell_raw": 1, "close_call": 0}
    assert data["basis"] == "guide"
    assert "not sales" in data["note"]

    # The fast path used to order the rows must agree with the full plan, even for a row
    # the limit leaves out of the response.
    big = data["results"][1]
    assert big["expected_profit"] == expected_profit_for(20.0, 320.0, 25.0, 0.25)
    assert big["expected_profit"] == big["plan"]["expected_profit"]
    # A $300 gap at a 25% chance and a weak grade 9 value is still a net loss.
    assert big["expected_profit"] < 0
    assert big["verdict"] == "sell_raw"
    limited = queries.grading_rank(conn, limit=1)
    assert limited["returned"] == 1 and limited["total"] == 2
    assert [row["name"] for row in limited["results"]] == ["Small Gap High Rate"]


def test_max_raw_keeps_only_cards_under_the_price_in_profit_order(conn):
    add_ranking_inputs(conn, rate=0.5)
    # Two cards under $10, plus a pricier card with the biggest profit overall.
    add_card(conn, "pokemon:en:sv03.5:10:normal", "Cheap Winner", raw=4.0, local_id="10")
    add_quote(conn, "pokemon:en:sv03.5:10:normal", 500.0)
    add_quote(conn, "pokemon:en:sv03.5:10:normal", 60.0, company="GENERIC", grade=9.0)
    add_card(conn, "pokemon:en:sv03.5:11:normal", "Cheap Runner", raw=2.0, local_id="11")
    add_quote(conn, "pokemon:en:sv03.5:11:normal", 100.0)
    add_quote(conn, "pokemon:en:sv03.5:11:normal", 10.0, company="GENERIC", grade=9.0)
    add_card(conn, "pokemon:en:sv03.5:12:normal", "Pricey", raw=25.0, local_id="12")
    add_quote(conn, "pokemon:en:sv03.5:12:normal", 2000.0)
    add_quote(conn, "pokemon:en:sv03.5:12:normal", 200.0, company="GENERIC", grade=9.0)
    add_card(conn, "pokemon:en:sv03.5:13:normal", "Exactly Ten", raw=10.0, local_id="13")
    add_quote(conn, "pokemon:en:sv03.5:13:normal", 900.0)
    add_quote(conn, "pokemon:en:sv03.5:13:normal", 90.0, company="GENERIC", grade=9.0)

    full = queries.grading_rank(conn)
    assert full["results"][0]["name"] == "Pricey"
    assert full["total"] == 4

    capped = queries.grading_rank(conn, max_raw=10)
    assert [row["name"] for row in capped["results"]] == ["Cheap Winner", "Cheap Runner"]
    assert all(row["raw"] < 10 for row in capped["results"])
    assert capped["total"] == 2
    assert capped["returned"] == 2
    assert capped["rule"]["max_raw"] == 10.0
    assert "under $10.00" in capped["rule"]["text"]
    assert capped["rule"]["verdicts"] == {"grade": 1, "sell_raw": 1, "close_call": 0}
    assert capped["results"][0]["plan"]["expected_profit"] == capped["results"][0]["expected_profit"]


def test_a_card_with_no_observed_rate_is_unranked_and_says_so(conn):
    add_fee(conn)
    add_postage(conn, "to_grader", 9.50)
    add_postage(conn, "from_grader", 19.99, source_kind="published", max_insured=None)
    add_card(conn, "pokemon:en:sv03.5:3:normal", "No Rate", raw=10.0, local_id="3")
    add_quote(conn, "pokemon:en:sv03.5:3:normal", 900.0)
    add_quote(conn, "pokemon:en:sv03.5:3:normal", 100.0, company="GENERIC", grade=9.0)

    data = queries.grading_rank(conn)

    assert data["results"] == []
    assert data["total"] == 0
    assert data["unranked_total"] == 1
    row = data["unranked"][0]
    assert row["name"] == "No Rate"
    assert row["raw"] == 10.0 and row["psa10"] == 900.0 and row["gap"] == 890.0
    assert row["expected_profit"] is None
    assert row["verdict"] is None
    assert row["chance"]["rate"] is None
    assert row["chance"]["basis"] == "none"
    assert row["missing_kind"] == "no_chance"
    assert "no observed chance of a PSA 10" in row["missing"]
    assert "plan" not in row
    assert data["rule"]["chance"] == {"card_rows": 0, "set_rows": 0, "no_rate_rows": 1}
    assert data["rule"]["missing"]["no_chance"] == 1
    assert data["rule"]["verdicts"] == {"grade": 0, "sell_raw": 0, "close_call": 0}


def test_a_card_without_a_grade_9_value_is_unranked_with_the_reason(conn):
    add_fee(conn)
    add_postage(conn, "to_grader", 9.50)
    add_postage(conn, "from_grader", 19.99, source_kind="published", max_insured=None)
    add_set_rate(conn, 0.25)
    add_card(conn, "pokemon:en:sv03.5:4:normal", "No Grade 9", raw=10.0, local_id="4")
    add_quote(conn, "pokemon:en:sv03.5:4:normal", 900.0)

    data = queries.grading_rank(conn)

    assert data["results"] == []
    assert data["unranked_total"] == 1
    row = data["unranked"][0]
    assert row["missing_kind"] == "no_grade9"
    assert "grade 9" in row["missing"]
    assert row["expected_profit"] is None


def test_a_grade_9_guide_over_100x_raw_is_left_out_as_implausible(conn):
    add_ranking_inputs(conn, 0.25)
    # Rare Candy shape: $35,137 at PSA 10 and $29,281 at grade 9 on a $0.29 raw card. The
    # two grades look normal next to each other, so the suspect rule cannot see it.
    candy = add_card(conn, "pokemon:en:sv03.5:129:normal", "Rare Candy", raw=0.29, local_id="129")
    add_quote(conn, candy, 35137.0)
    add_quote(conn, candy, 29281.0, company="GENERIC", grade=9.0)
    # Exactly 100x stays; the rule leaves out more than 100x, not 100x.
    edge = add_card(conn, "pokemon:en:sv03.5:130:normal", "Edge", raw=1.0, local_id="130")
    add_quote(conn, edge, 120.0)
    add_quote(conn, edge, 100.0, company="GENERIC", grade=9.0)
    # Just over the line is left out too.
    over = add_card(conn, "pokemon:en:sv03.5:131:normal", "Over", raw=1.0, local_id="131")
    add_quote(conn, over, 130.0)
    add_quote(conn, over, 100.01, company="GENERIC", grade=9.0)

    data = queries.grading_rank(conn)

    assert [row["name"] for row in data["results"]] == ["Edge"]
    assert data["rule"]["excluded_implausible"] == 2
    assert data["rule"]["implausible_ratio"] == 100
    assert data["rule"]["excluded_suspect"] == 0
    assert data["unranked_total"] == 0
    keys = [row["card_key"] for row in data["results"]]
    assert candy not in keys and over not in keys


def test_outbound_postage_defaults_and_setting_it_overrides_the_estimate(conn):
    add_fee(conn)
    add_postage(conn, "from_grader", 19.99, source_kind="published", max_insured=None)
    add_set_rate(conn, 0.25)
    add_card(conn, "pokemon:en:sv03.5:5:normal", "No Postage", raw=20.0, local_id="5")
    add_quote(conn, "pokemon:en:sv03.5:5:normal", 320.0)
    add_quote(conn, "pokemon:en:sv03.5:5:normal", 100.0, company="GENERIC", grade=9.0)

    before = queries.grading_rank(conn)

    assert before["postage"]["to_grader"]["amount"] == 9.50
    assert before["postage"]["to_grader"]["source_kind"] == "estimate"
    assert before["rule"]["postage_missing"] is False
    row = before["results"][0]
    assert row["plan"]["postage_missing"] == []
    assert row["plan"]["ship_out"] == 9.50
    assert row["expected_profit"] == expected_profit_for(20.0, 320.0, 100.0, 0.25, ship_out=9.50)
    assert not any("outbound postage is not set" in note for note in row["plan"]["notes"])

    add_postage(conn, "to_grader", 14.0)
    after = queries.grading_rank(conn)

    assert after["rule"]["postage_missing"] is False
    assert after["postage"]["to_grader"]["amount"] == 14.0
    assert after["postage"]["to_grader"]["source_kind"] == "user"
    updated = after["results"][0]
    assert updated["plan"]["postage_missing"] == []
    assert updated["plan"]["ship_out"] == 14.0
    assert updated["expected_profit"] == round(row["expected_profit"] - 4.5, 2)


def test_the_fee_tier_follows_the_grade_10_value(conn):
    add_fee(conn, fee=39.99, cap=500.0, tier="Value")
    add_fee(conn, fee=59.99, cap=2000.0, tier="Standard")
    add_fee(conn, fee=31.99, cap=None, tier="Bulk", min_cards=15)
    add_postage(conn, "to_grader", 9.50)
    add_postage(conn, "from_grader", 19.99, source_kind="published", max_insured=None)
    add_set_rate(conn, 0.25)
    add_card(conn, "pokemon:en:sv03.5:6:normal", "Cheap 10", raw=20.0, local_id="6")
    add_quote(conn, "pokemon:en:sv03.5:6:normal", 400.0)
    add_quote(conn, "pokemon:en:sv03.5:6:normal", 100.0, company="GENERIC", grade=9.0)
    add_card(conn, "pokemon:en:sv03.5:7:normal", "Dear 10", raw=100.0, local_id="7")
    add_quote(conn, "pokemon:en:sv03.5:7:normal", 900.0)
    add_quote(conn, "pokemon:en:sv03.5:7:normal", 200.0, company="GENERIC", grade=9.0)

    rows = {row["name"]: row for row in queries.grading_rank(conn)["results"]}

    # Bulk is cheapest but needs 15 cards, so one card pays Value under the $500 cap and
    # Standard once the grade 10 value is over it.
    assert rows["Cheap 10"]["plan"]["tier"] == "Value"
    assert rows["Cheap 10"]["plan"]["fee"] == 39.99
    assert rows["Dear 10"]["plan"]["tier"] == "Standard"
    assert rows["Dear 10"]["plan"]["fee"] == 59.99


def test_a_1st_edition_price_below_its_unlimited_copy_is_not_ranked(conn):
    # One card, two printings. The stamped 1st edition sells for more than the unlimited
    # copy, so a lower price there is the other printing's price (Base Set Charizard: $350
    # against $961), and it cannot become the gap the list ranks.
    add_card(conn, "pokemon:en:sv03.5:5:first_edition_normal", "First Edition", raw=350.0,
             local_id="5", variant="first_edition_normal")
    add_card(conn, "pokemon:en:sv03.5:5:normal", "Unlimited", raw=961.0, local_id="5")
    add_quote(conn, "pokemon:en:sv03.5:5:first_edition_normal", 271125.0)

    data = queries.grading_rank(conn)

    assert data["results"] == []
    assert data["rule"]["excluded_other_printing"] == 1


def test_a_1st_edition_the_guide_prices_is_ranked_at_the_guide_value(conn):
    # The marketplace row for this printing is the unlimited copy's price, but the guide
    # publishes an ungraded value for the 1st edition printing. That value is the raw price,
    # with its own read date, so the card is ranked instead of refused.
    add_ranking_inputs(conn, 0.10)
    add_card(conn, "pokemon:en:sv03.5:5:first_edition_normal", "First Edition", raw=350.0,
             local_id="5", variant="first_edition_normal")
    add_card(conn, "pokemon:en:sv03.5:5:normal", "Unlimited", raw=961.0, local_id="5")
    add_quote(conn, "pokemon:en:sv03.5:5:first_edition_normal", 271125.0)
    add_quote(conn, "pokemon:en:sv03.5:5:first_edition_normal", 20000.0,
              company="GENERIC", grade=9.0)
    add_guide(conn, "pokemon:en:sv03.5:5:first_edition_normal", 4500.0)

    data = queries.grading_rank(conn)

    assert [row["name"] for row in data["results"]] == ["First Edition"]
    row = data["results"][0]
    assert row["raw"] == 4500.0
    assert row["raw_basis"] == "guide_ungraded"
    assert row["raw_on"] == "2026-12-15"
    assert row["gap"] == 266625.0
    assert data["rule"]["excluded_other_printing"] == 0


def test_a_guide_value_does_not_price_a_pair_that_agrees(conn):
    # The guide is not a second opinion on a marketplace price that fits its printing.
    add_ranking_inputs(conn, 0.10)
    add_card(conn, "pokemon:en:sv03.5:7:first_edition_normal", "First Edition", raw=1200.0,
             local_id="7", variant="first_edition_normal")
    add_card(conn, "pokemon:en:sv03.5:7:normal", "Unlimited", raw=400.0, local_id="7")
    add_quote(conn, "pokemon:en:sv03.5:7:first_edition_normal", 9000.0)
    add_quote(conn, "pokemon:en:sv03.5:7:first_edition_normal", 1000.0,
              company="GENERIC", grade=9.0)
    add_guide(conn, "pokemon:en:sv03.5:7:first_edition_normal", 1500.0)

    data = queries.grading_rank(conn)

    row = data["results"][0]
    assert row["raw"] == 1200.0
    assert row["raw_basis"] == "marketplace"


def test_a_card_with_no_marketplace_price_is_priced_from_the_guide(conn):
    # The guide value is a published number with a page and a read date, so a card with no
    # marketplace price in either currency shows it, marked `guide` on every surface.
    key = add_card(conn, "pokemon:en:pop5:17:holofoil", "Umbreon", raw=None,
                   local_id="17", variant="holofoil")
    add_guide(conn, key, 7088.13, label="Umbreon [Gold Star] #17")

    headline = queries.headline_prices(conn, [key])[key]
    assert headline["observed_price"] == 7088.13
    assert headline["observed_measure"] == "guide"
    assert headline["observed_date"] == "2026-12-15"
    assert headline["observed_url"].endswith("pokemon-base-set")

    counts = queries.catalogue_summary(conn)
    assert counts["priced_guide"] == 1
    assert counts["unpriced"] == 0
    assert counts["priced"] == 0

    page = queries.catalogue_page(conn, limit=10, filter="priced_guide")
    assert page["total"] == 1
    row = page["results"][0]
    assert row["observed_price"] == 7088.13
    assert row["observed_measure"] == "guide"
    assert row["raw_guide"]["label"] == "Umbreon [Gold Star] #17"


def test_the_price_bands_count_a_guide_value_at_the_price_the_row_shows(conn):
    # A card priced from the guide is in the band of its guide value, not in no band.
    dear = add_card(conn, "pokemon:en:pop5:17:holofoil", "Umbreon", raw=None,
                    local_id="17", variant="holofoil")
    add_guide(conn, dear, 7088.13, label="Umbreon [Gold Star] #17")
    cheap = add_card(conn, "pokemon:en:pop5:18:holofoil", "Espeon", raw=None,
                     local_id="18", variant="holofoil")
    add_guide(conn, cheap, 4.0, label="Espeon #18")

    counts = queries.catalogue_summary(conn)

    assert counts["over100"] == 1
    assert counts["under10"] == 1
    assert counts["under25"] == 1
    assert counts["under100"] == 1
    page = queries.catalogue_page(conn, limit=10, filter="over100")
    assert page["total"] == counts["over100"]
    assert [row["card_key"] for row in page["results"]] == [dear]
    assert page["results"][0]["observed_price"] == 7088.13


def test_a_refused_first_edition_counts_at_its_guide_value_not_its_marketplace_one(conn):
    first = add_card(conn, "pokemon:en:sv03.5:7:first_edition_normal", "First Edition",
                     raw=2.49, local_id="7", variant="first_edition_normal")
    add_card(conn, "pokemon:en:sv03.5:7:normal", "Unlimited", raw=5.10, local_id="7")
    add_guide(conn, first, 4500.0, label="First Edition [1st Edition] #7")

    counts = queries.catalogue_summary(conn)

    # The unlimited printing is in under $10 at its own price; the 1st edition shows the
    # guide value, so it is in $100 and up, not in under $10 at the refused $2.49.
    assert counts["over100"] == 1
    assert counts["under10"] == 1
    page = queries.catalogue_page(conn, limit=10, filter="over100")
    assert [row["card_key"] for row in page["results"]] == [first]
    assert page["results"][0]["observed_price"] == 4500.0


def test_a_marketplace_price_stays_the_price_when_a_guide_exists(conn):
    key = add_card(conn, "pokemon:en:pop5:18:holofoil", "Espeon", raw=5.0,
                   local_id="18", variant="holofoil")
    add_guide(conn, key, 9.0, label="Espeon [Gold Star] #18")

    # The guide is not a second opinion on a marketplace price that exists.
    assert queries.headline_prices(conn, [key]).get(key, {}).get("observed_measure") != "guide"
    assert queries.catalogue_summary(conn)["priced_guide"] == 0
    row = next(
        item
        for item in queries.catalogue_page(conn, limit=10, filter="all")["results"]
        if item["card_key"] == key
    )
    assert row["observed_price"] == 5.0
    assert row.get("observed_measure") != "guide"


def test_a_card_with_no_price_and_no_guide_stays_unpriced(conn):
    key = add_card(conn, "pokemon:en:pop5:19:holofoil", "Vaporeon", raw=None,
                   local_id="19", variant="holofoil")

    assert key not in queries.headline_prices(conn, [key])
    counts = queries.catalogue_summary(conn)
    assert counts["unpriced"] == 1
    assert counts["priced_guide"] == 0


def test_a_refused_card_past_the_set_page_cut_is_read_from_its_own_page(conn, monkeypatch):
    # The set page lists 150 rows, so a card past that cut has no row there. Its own page
    # carries the same Ungraded value, and the page's heading must name this printing.
    from scripts import import_set_quotes as importer
    from services.workers import graded_quotes

    first = add_card(conn, "pokemon:en:sv03.5:8:first_edition_normal", "First Edition",
                     raw=2.49, local_id="8", variant="first_edition_normal")
    add_card(conn, "pokemon:en:sv03.5:8:normal", "Unlimited", raw=5.10, local_id="8")
    html = (
        '<h1>First Edition [1st Edition] #8 Pokemon Set sv03.5</h1>'
        '<table id="full-prices"><tbody>'
        '<tr><td>Ungraded</td><td>$2.47</td></tr>'
        '<tr><td>Grade 9</td><td>$24.41</td></tr>'
        '</tbody></table>'
    )
    monkeypatch.setattr(
        graded_quotes,
        "fetch_page",
        lambda card, **kwargs: graded_quotes.PagePick(
            "https://www.pricecharting.com/game/pokemon-x/first-edition-1st-edition-8",
            html,
            "printing",
        ),
    )

    report = importer.read_card_pages(conn, pause=0)

    assert report["cards"] == 1 and report["written"] == 1
    row = conn.execute(
        "SELECT value, label, source_url FROM guide_ungraded WHERE card_key = ?", (first,)
    ).fetchone()
    assert row["value"] == 2.47
    assert "[1st Edition] #8" in row["label"]
    assert row["source_url"].endswith("first-edition-1st-edition-8")


def test_a_card_page_that_names_another_printing_stores_nothing(conn, monkeypatch):
    from scripts import import_set_quotes as importer
    from services.workers import graded_quotes

    first = add_card(conn, "pokemon:en:sv03.5:9:first_edition_normal", "First Edition",
                     raw=2.49, local_id="9", variant="first_edition_normal")
    add_card(conn, "pokemon:en:sv03.5:9:normal", "Unlimited", raw=5.10, local_id="9")

    def refuse(card, **kwargs):
        raise graded_quotes.NoPage("the page is another printing", kind="another_card")

    monkeypatch.setattr(graded_quotes, "fetch_page", refuse)

    report = importer.read_card_pages(conn, pause=0)

    assert report["written"] == 0
    assert report["refused"][0]["card_key"] == first
    assert conn.execute(
        "SELECT COUNT(*) FROM guide_ungraded WHERE card_key = ?", (first,)
    ).fetchone()[0] == 0


def test_a_search_result_and_a_catalogue_row_show_the_guide_price(conn):
    # One raw price per card: the lists read the same headline the card page does, so a
    # search result cannot quote a marketplace number the card page has replaced.
    key = add_card(conn, "pokemon:en:sv03.5:5:first_edition_normal", "First Edition",
                   raw=350.0, local_id="5", variant="first_edition_normal")
    add_card(conn, "pokemon:en:sv03.5:5:normal", "Unlimited", raw=961.0, local_id="5")
    add_guide(conn, key, 4500.0)

    found = next(
        row for row in queries.search_cards(conn, "First Edition") if row["card_key"] == key
    )
    assert found["observed_price"] == 4500.0
    assert found["observed_currency"] == "USD"
    assert found["observed_date"] == "2026-12-15"
    assert found["observed_measure"] == "guide"
    # No bars for this card in the test database, so there is no marketplace number to keep.
    assert found["marketplace_price"] is None

    page = queries.catalogue_page(conn, limit=10, filter="all")
    row = next(item for item in page["results"] if item["card_key"] == key)
    assert row["observed_price"] == 4500.0
    assert row["observed_change30"] is None
    assert row["raw_guide"]["label"] == "Charizard [1st Edition] #4"


def test_a_1st_edition_price_above_its_unlimited_copy_stays_ranked(conn):
    add_ranking_inputs(conn, 0.10)
    add_card(conn, "pokemon:en:sv03.5:6:first_edition_normal", "First Edition", raw=1200.0,
             local_id="6", variant="first_edition_normal")
    add_card(conn, "pokemon:en:sv03.5:6:normal", "Unlimited", raw=400.0, local_id="6")
    add_quote(conn, "pokemon:en:sv03.5:6:first_edition_normal", 9000.0)
    add_quote(conn, "pokemon:en:sv03.5:6:first_edition_normal", 1000.0,
              company="GENERIC", grade=9.0)

    data = queries.grading_rank(conn)

    assert [row["name"] for row in data["results"]] == ["First Edition"]
    assert data["rule"]["excluded_other_printing"] == 0


def test_a_card_with_only_a_guide_value_or_only_a_raw_price_is_not_ranked(conn):
    # Guide value, no raw price: nothing to subtract.
    add_card(conn, "pokemon:en:sv03.5:3:normal", "No Raw", raw=None, local_id="3")
    add_quote(conn, "pokemon:en:sv03.5:3:normal", 900.0)
    # Raw price, no PSA 10 guide: nothing to compare against.
    add_card(conn, "pokemon:en:sv03.5:4:normal", "No Guide", raw=40.0, local_id="4")

    data = queries.grading_rank(conn)

    assert data["results"] == []
    assert data["total"] == 0


def test_a_euro_guide_value_is_not_ranked_against_a_dollar_price(conn):
    add_card(conn, "pokemon:en:sv03.5:5:normal", "Euro Guide", raw=100.0, local_id="5")
    add_quote(conn, "pokemon:en:sv03.5:5:normal", 400.0, currency="EUR")

    assert queries.grading_rank(conn)["results"] == []


def test_a_generic_grade_column_does_not_stand_in_for_psa_10(conn):
    add_card(conn, "pokemon:en:sv03.5:6:normal", "Generic Only", raw=50.0, local_id="6")
    add_quote(conn, "pokemon:en:sv03.5:6:normal", 250.0, company="GENERIC")

    assert queries.grading_rank(conn)["results"] == []


def test_the_newest_read_of_a_quote_is_the_one_ranked(conn):
    add_ranking_inputs(conn, 0.10)
    add_card(conn, "pokemon:en:sv03.5:7:normal", "Re-read", raw=100.0, local_id="7")
    add_quote(conn, "pokemon:en:sv03.5:7:normal", 200.0, day="2026-12-01")
    add_quote(conn, "pokemon:en:sv03.5:7:normal", 100.0, company="GENERIC", grade=9.0)
    # A second source read on a later day: the newer value is the one on the list.
    conn.execute(
        """INSERT OR REPLACE INTO graded_quote
             (quote_key, card_key, source_id, grading_company, grade, label, value, currency,
              observed_on, source_url, read_at)
           VALUES ('other:7','pokemon:en:sv03.5:7:normal','pricecharting_web','PSA',10,'PSA 10',
                   260,'USD','2026-12-09','https://www.pricecharting.com/game/pokemon-x/card-1',?)""",
        (NOW,),
    )
    conn.commit()

    rows = queries.grading_rank(conn)["results"]

    assert len(rows) == 1
    assert rows[0]["psa10"] == 260.0
    assert rows[0]["gap"] == 160.0


def test_an_old_raw_price_is_left_out_of_the_default_rule(conn):
    add_ranking_inputs(conn, 0.10)
    add_card(conn, "pokemon:en:sv03.5:20:normal", "Fresh", raw=100.0, local_id="20")
    add_quote(conn, "pokemon:en:sv03.5:20:normal", 900.0)
    add_quote(conn, "pokemon:en:sv03.5:20:normal", 100.0, company="GENERIC", grade=9.0)
    add_card(conn, "pokemon:en:sv03.5:21:normal", "Two Years Old", raw=50.0, local_id="21",
             raw_on="2024-11-09")
    add_quote(conn, "pokemon:en:sv03.5:21:normal", 5000.0)

    data = queries.grading_rank(conn)

    # The stale card has the bigger gap and would have sorted first without the rule.
    assert [row["name"] for row in data["results"]] == ["Fresh"]
    assert data["rule"]["fresh_days"] == 30
    assert data["rule"]["eligible"] == 1
    assert data["rule"]["excluded_stale"] == 1
    assert data["rule"]["cards_with_both_numbers"] == 2
    assert "within 30 days" in data["rule"]["text"]
    assert data["results"][0]["raw_age_days"] == 3


def test_no_age_limit_brings_the_old_price_back_and_says_so(conn):
    add_ranking_inputs(conn, 0.10)
    add_card(conn, "pokemon:en:sv03.5:22:normal", "Two Years Old", raw=50.0, local_id="22",
             raw_on="2024-11-09")
    add_quote(conn, "pokemon:en:sv03.5:22:normal", 5000.0)
    add_quote(conn, "pokemon:en:sv03.5:22:normal", 500.0, company="GENERIC", grade=9.0)

    data = queries.grading_rank(conn, fresh_days=0)

    assert [row["name"] for row in data["results"]] == ["Two Years Old"]
    assert data["rule"]["fresh_days"] == 0
    assert data["rule"]["excluded_stale"] == 0
    assert "no age limit" in data["rule"]["text"].lower()
    assert data["results"][0]["raw_age_days"] == 760


def test_the_rule_is_counted_against_the_guide_read_date_not_today(conn):
    # Both numbers are two years old but two days apart, so they describe the same moment.
    add_ranking_inputs(conn, 0.10)
    add_card(conn, "pokemon:en:sv03.5:23:normal", "Old Pair", raw=80.0, local_id="23",
             raw_on="2024-12-01")
    add_quote(conn, "pokemon:en:sv03.5:23:normal", 400.0, day="2024-12-03")
    add_quote(conn, "pokemon:en:sv03.5:23:normal", 100.0, company="GENERIC", grade=9.0,
              day="2024-12-03")

    data = queries.grading_rank(conn)

    assert [row["name"] for row in data["results"]] == ["Old Pair"]
    assert data["results"][0]["raw_age_days"] == 2


def test_the_limit_caps_the_rows_but_not_the_total(conn):
    add_ranking_inputs(conn, 0.10)
    for index in range(3):
        key = f"pokemon:en:sv03.5:{10 + index}:normal"
        add_card(conn, key, f"Card {index}", raw=10.0, local_id=str(10 + index))
        add_quote(conn, key, 100.0 + index)
        add_quote(conn, key, 60.0, company="GENERIC", grade=9.0)

    data = queries.grading_rank(conn, limit=2)

    assert data["returned"] == 2
    assert data["total"] == 3
    assert len(data["results"]) == 2
