"""The rules that decide an id the mapper refuses, without a database.

Each case is one shape from the 81: a set and its subset reprint sharing a number, a
trainer kit's two half-decks sharing a number, and a product whose number names neither
card (which must decide nothing).
"""

from __future__ import annotations

import json
import sqlite3

import pytest

from scripts.decide_shared_ids import decide, own_product
from scripts.add_eur_bridge import Listings, main, match
from scripts.add_tcgplayer_bridge import classify, pick_product, same_number
from scripts.add_tcgplayer_bridge import main as bridge_main

NOW = "2026-12-07T00:00:00Z"

SETS = {
    "bw11": "Legendary Treasures",
    "tk-xy-p": "XY trainer Kit (Pikachu Libre)",
    "tk-xy-su": "XY trainer Kit (Suicune)",
    "ecard2": "Aquapolis",
    "np": "Nintendo Black Star Promos",
}


def rows(*pairs: tuple[str, str, str]) -> list[dict]:
    return [{"set_id": s, "local_id": n, "name": name} for s, n, name in pairs]


@pytest.mark.parametrize(
    ("number", "local_id", "expected"),
    [
        ("004/025", "4", True),     # leading zeros are padding, not part of the number
        ("074a/147", "74a", True),  # Aquapolis prints an `a` and a `b` of one slot
        ("074a/147", "74b", False),
        ("HGSS18", "HGSS18", True),
        ("007/012", "7", True),
        ("", "7", False),
    ],
)
def test_numbers_compare_after_stripping_padding(number, local_id, expected):
    assert same_number(number, local_id) is expected


def test_the_number_separates_a_set_from_its_subset_reprint():
    cards = rows(("bw11", "105", "Cinccino"), ("bw11", "RC19", "Cinccino"))
    product = {"name": "Cinccino", "number": "105/113"}

    assert decide(cards, product, SETS) == (("bw11", "105"), "number")


def test_the_half_deck_names_the_set_when_both_cards_share_the_number():
    cards = rows(("tk-xy-p", "20", "Tierno"), ("tk-xy-su", "20", "Tierno"))
    product = {"name": "Tierno (20 - Suicune Deck)", "number": "20/30"}

    assert decide(cards, product, SETS) == (("tk-xy-su", "20"), "set-name")


def test_a_number_that_names_neither_card_decides_nothing():
    """A 'Scizor - 7/12' promo is neither Aquapolis 32 nor its H21 box-topper."""
    cards = rows(("ecard2", "32", "Scizor"), ("ecard2", "H21", "Scizor"))
    product = {"name": "Scizor - 7/12", "number": "007/012"}

    assert decide(cards, product, SETS) == (None, "no-evidence")


def test_a_product_with_no_number_still_names_its_card():
    cards = rows(("bw11", "104", "Minccino"), ("bw11", "RC18", "Minccino"))
    product = {"name": "Minccino", "number": None}

    # The product-name rule is the last resort, and it may not decide between two cards.
    assert decide(cards, product, SETS) == (None, "no-evidence")
    assert decide(cards[:1], product, SETS) == (("bw11", "104"), "product-name")


def test_the_sibling_takes_its_own_product_from_the_half_deck_its_set_names():
    listing = "118826:Tierno (20 - Pikachu Libre Deck); 118856:Tierno (20 - Suicune Deck)"

    assert own_product(listing, {"set_id": "tk-xy-su", "local_id": "20"}, SETS) == "118856"


def test_a_card_sold_in_two_tins_is_left_for_a_human():
    """Both tins carry the same number and neither is the half-deck the set names."""
    listing = "90035:Treecko - 016 (EX Deck Tin); 153316:Treecko - 016 (Target Promo)"

    assert own_product(listing, {"set_id": "np", "local_id": "16"}, SETS) is None


def listing(*pairs: tuple[str, str, str]) -> list[dict]:
    return [{"id": pid, "name": name, "number": number} for pid, name, number in pairs]


def test_the_prism_star_symbol_finds_the_spelled_out_product():
    """TCGdex writes "Cyrus ◇"; TCGplayer writes "Cyrus Prism Star"."""
    card = {"card_key": "pokemon:en:sm5:120:normal", "local_id": "120", "name": "Cyrus \u25c7"}

    product, _ = match(card, listing(("157737", "Cyrus Prism Star", "120/156")))

    assert product is not None and product["id"] == "157737"


def test_the_team_flare_label_is_not_needed_to_name_the_card():
    card = {"card_key": "pokemon:en:xy4:97:normal", "local_id": "97", "name": "Head Ringer Team Flare Hyper Gear"}

    product, _ = match(card, listing(("94665", "Head Ringer", "97/119")))

    assert product is not None and product["id"] == "94665"


def test_a_bracketed_subtitle_still_names_the_card():
    card = {"card_key": "pokemon:en:dp1:111:normal", "local_id": "111", "name": "Pok\u00e9dex HANDY910is"}

    product, _ = match(card, listing(("88202", "Pokedex (HANDY910is)", "111/130")))

    assert product is not None and product["id"] == "88202"


def test_the_filler_words_alone_do_not_name_another_card():
    """"Energy ◇" must not take "Beast Energy Prism Star", which shares its number."""
    card = {"card_key": "pokemon:en:sm6:117:normal", "local_id": "117", "name": "Energy \u25c7"}

    product, why = match(card, listing(("165779", "Beast Energy Prism Star", "117/131")))

    assert product is None and "name differs" in why


def test_two_products_in_the_same_spelling_are_left_for_a_human():
    """XY176 is sold as a 2016 and a 2017 card; the number alone cannot choose."""
    card = {"card_key": "pokemon:en:xyp:XY176:normal", "local_id": "XY176", "name": "Champions Festival"}
    products = listing(
        ("199330", "Champions Festival (2016)", "XY176"),
        ("201001", "Champions Festival (2017)", "XY176"),
    )

    product, why = match(card, products)

    assert product is None and "products match" in why


def test_a_group_missing_from_the_cache_is_not_judged(tmp_path):
    listings = Listings(tmp_path, fetch=False)

    assert listings.get("2848", allow_fetch=False) is None
    assert listings.rows == {}


def _eur_only_set(conn) -> tuple[str, str]:
    """One set with a mapped sibling (so it has a group) and one EUR-only card."""
    set_id = "tst1"
    conn.execute(
        """INSERT INTO card_set (set_id, game_id, lang, name, metadata_source, updated_at)
           VALUES (?, 'pokemon', 'en', 'Test set', 'tcgdex_meta', ?)""",
        (set_id, NOW),
    )

    def card(local_id: str, name: str) -> str:
        key = f"pokemon:en:{set_id}:{local_id}:normal"
        conn.execute(
            """INSERT INTO card (card_key, game_id, set_id, lang, local_id, name, variant,
                                  metadata_source, metadata_confidence, created_at, updated_at)
               VALUES (?, 'pokemon', ?, 'en', ?, ?, 'normal', 'tcgdex_meta', 1.0, ?, ?)""",
            (key, set_id, local_id, name, NOW, NOW),
        )
        return key

    sibling = card("1", "Sibling")
    target = card("2", "Cyrus \u25c7")
    conn.execute(
        """INSERT INTO market_product
             (product_id, source_id, external_id, card_key, mapping_status, product_type, printing,
              mapping_method, mapping_confidence, source_category, first_seen_at, last_seen_at)
           VALUES ('tcgcsv_live:9001:Normal', 'tcgcsv_live', '9001', ?, 'mapped', 'raw', 'Normal',
                   'id', 1.0, '9999', ?, ?)""",
        (sibling, NOW, NOW),
    )
    conn.execute(
        """INSERT INTO market_product
             (product_id, source_id, external_id, card_key, mapping_status, product_type, printing,
              mapping_method, mapping_confidence, first_seen_at, last_seen_at)
           VALUES ('cardmarket_files:7001:default', 'cardmarket_files', '7001', ?, 'mapped', 'raw',
                   NULL, 'id', 1.0, ?, ?)""",
        (target, NOW, NOW),
    )
    conn.execute(
        """INSERT INTO daily_bar
             (product_id, bar_date, agg_market, currency, n_observations, staleness_days,
              is_interpolated, bar_source)
           VALUES ('cardmarket_files:7001:default', '2026-12-07', 20.0, 'EUR', 1, 0, 0, 'derived')"""
    )
    conn.commit()
    return target, set_id


def test_a_second_apply_writes_no_second_row(tmp_path, conn):
    """`card_external_id` has no unique constraint, so the insert must refuse on its own."""
    target, _ = _eur_only_set(conn)
    cache = tmp_path / "cache"
    cache.mkdir()
    (cache / "9999.json").write_text(
        json.dumps([{"id": "555", "name": "Cyrus Prism Star", "number": "2/10"}]),
        encoding="utf-8",
    )
    report = tmp_path / "report.csv"
    args = [
        "--db", str(conn.execute("PRAGMA database_list").fetchone()[2]),
        "--cache", str(cache), "--offline", "--csv", str(report),
    ]

    assert main(args + ["--apply"]) == 0
    assert "write" in report.read_text(encoding="utf-8")
    assert main(args + ["--apply"]) == 0

    rows = [tuple(row) for row in conn.execute(
        "SELECT card_key, source_id, external_id FROM card_external_id WHERE card_key=?", (target,)
    )]
    assert rows == [(target, "tcgcsv_live", "555")]
    assert "already has a TCGplayer id" in report.read_text(encoding="utf-8")


def test_the_bridge_key_admits_one_row_per_card_and_id(conn):
    """Migration 008: the printing is not part of the identity."""
    target, _ = _eur_only_set(conn)
    statement = """INSERT INTO card_external_id
                     (card_key, source_id, external_id, printing, observed_at)
                   VALUES (?,?,?,?,?)"""
    conn.execute(statement, (target, "tcgcsv_live", "555", "normal", NOW))
    conn.commit()

    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(statement, (target, "tcgcsv_live", "555", None, NOW))
    conn.rollback()

    assert conn.execute(
        "SELECT COUNT(*) FROM card_external_id WHERE card_key=? AND external_id='555'", (target,)
    ).fetchone()[0] == 1


def test_the_insert_itself_adds_no_second_row(tmp_path, conn):
    """The guard is in the statement, because the table has no unique constraint to break."""
    target, _ = _eur_only_set(conn)
    for _ in range(2):
        conn.execute(
            """INSERT INTO card_external_id
                 (card_key, source_id, external_id, printing, observed_at)
               SELECT ?,?,?,NULL,?
                WHERE NOT EXISTS (SELECT 1 FROM card_external_id
                                   WHERE card_key = ? AND source_id = ? AND external_id = ?)""",
            (target, "tcgcsv_live", "555", NOW, target, "tcgcsv_live", "555"),
        )
    conn.commit()

    assert conn.execute(
        "SELECT COUNT(*) FROM card_external_id WHERE card_key=? AND external_id='555'", (target,)
    ).fetchone()[0] == 1


def test_a_product_that_already_prices_the_card_is_not_claimed_again(tmp_path, conn):
    """Cryogonal 43: the product already prices the card's normal row."""
    target, set_id = _eur_only_set(conn)
    other = f"pokemon:en:{set_id}:2:reverse_holofoil"
    conn.execute(
        """INSERT INTO card (card_key, game_id, set_id, lang, local_id, name, variant,
                              metadata_source, metadata_confidence, created_at, updated_at)
           VALUES (?, 'pokemon', ?, 'en', '2', 'Cyrus \u25c7', 'reverse_holofoil', 'tcgdex_meta', 1.0, ?, ?)""",
        (other, set_id, NOW, NOW),
    )
    conn.execute(
        """INSERT INTO card_external_id (card_key, source_id, external_id, printing, observed_at)
           VALUES (?, 'tcgcsv_live', '555', 'reverse', ?)""",
        (other, NOW),
    )
    conn.execute(
        """INSERT INTO market_product
             (product_id, source_id, external_id, card_key, mapping_status, product_type, printing,
              mapping_method, mapping_confidence, first_seen_at, last_seen_at)
           VALUES ('tcgcsv_live:555:Reverse Holofoil', 'tcgcsv_live', '555', ?, 'mapped', 'raw',
                   'Reverse Holofoil', 'id+printing', 1.0, ?, ?)""",
        (other, NOW, NOW),
    )
    conn.commit()
    cache = tmp_path / "cache"
    cache.mkdir()
    (cache / "9999.json").write_text(
        json.dumps([{"id": "555", "name": "Cyrus Prism Star", "number": "2/10"}]),
        encoding="utf-8",
    )
    report = tmp_path / "r.csv"

    main([
        "--db", str(conn.execute("PRAGMA database_list").fetchone()[2]),
        "--cache", str(cache), "--offline", "--apply", "--csv", str(report),
    ])

    assert conn.execute(
        "SELECT COUNT(*) FROM card_external_id WHERE card_key=? AND external_id='555'", (target,)
    ).fetchone()[0] == 0
    assert "the product already prices this card's reverse_holofoil row" in report.read_text(encoding="utf-8")


def test_the_two_refusals_live_in_one_place_for_both_lists():
    """The audit list and the hand-decisions list end at `classify`, so a rule fixed
    here is fixed for both."""
    owner = "pokemon:en:tst1:2:normal"
    holders = {"555": {owner}}
    variant = {
        "pokemon:en:tst1:1:normal": "normal",
        "pokemon:en:tst1:3:normal": "normal",
        owner: "normal",
        "pokemon:en:tst1:2:reverse_holofoil": "reverse_holofoil",
    }

    # A card that already has an id is not rewritten, even with a different product.
    assert classify("pokemon:en:tst1:1:normal", "555", owned={ "pokemon:en:tst1:1:normal" }, holders=holders, variant=variant) == ("already", None)
    # An id another plain row holds would price one printing twice.
    assert classify("pokemon:en:tst1:3:normal", "555", owned=set(), holders=holders, variant=variant) == ("held", owner)
    # The same id on another printing of the card is the normal case.
    assert classify("pokemon:en:tst1:2:reverse_holofoil", "555", owned=set(), holders=holders, variant=variant) == ("write", None)


def test_a_hand_decisions_file_writes_only_the_accepted_ids(tmp_path, conn):
    """The 42 human-look rows: the reason is part of the record, and a reject never writes."""
    target, set_id = _eur_only_set(conn)
    decisions = tmp_path / "decisions.csv"
    decisions.write_text(
        "card_key,external_id,decision,reason\n"
        f"{target},555,accept,number 2/10 matches; the name is an abbreviation\n"
        f"pokemon:en:{set_id}:2:normal,556,reject,556 is another card's number\n"
        f"pokemon:en:{set_id}:3:normal,,not listed,no product carries the number\n",
        encoding="utf-8",
    )

    assert bridge_main([
        "--db", str(conn.execute("PRAGMA database_list").fetchone()[2]),
        "--decisions", str(decisions), "--apply",
    ]) == 0

    assert [tuple(row) for row in conn.execute(
        "SELECT card_key, source_id, external_id FROM card_external_id WHERE source_id='tcgcsv_live'"
    )] == [(target, "tcgcsv_live", "555")]


def test_a_card_id_kept_under_another_source_is_not_a_duplicate(tmp_path, conn):
    """The id a Cardmarket row holds is a different id, not a second copy of this one."""
    target, _ = _eur_only_set(conn)
    conn.execute(
        """INSERT INTO card_external_id (card_key, source_id, external_id, printing, observed_at)
           VALUES (?, 'cardmarket_files', '7001', 'card', ?)""",
        (target, NOW),
    )
    conn.commit()
    cache = tmp_path / "cache"
    cache.mkdir()
    (cache / "9999.json").write_text(
        json.dumps([{"id": "555", "name": "Cyrus Prism Star", "number": "2/10"}]),
        encoding="utf-8",
    )

    main([
        "--db", str(conn.execute("PRAGMA database_list").fetchone()[2]),
        "--cache", str(cache), "--offline", "--apply", "--csv", str(tmp_path / "r.csv"),
    ])

    assert conn.execute(
        "SELECT COUNT(*) FROM card_external_id WHERE card_key=? AND source_id='cardmarket_files'",
        (target,),
    ).fetchone()[0] == 1


def test_the_audit_listing_picks_the_product_carrying_the_card_number():
    listing = "232341:Litten - 15/25"

    assert pick_product(listing, "15") == ("232341", "Litten - 15/25")
    assert pick_product("654471:Wally's Compassion - 132/132; 654515:Wally's Compassion - 176/132", "132") == (
        "654471",
        "Wally's Compassion - 132/132",
    )
