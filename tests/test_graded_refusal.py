"""Why a card has no PriceCharting value, kept in the database instead of only the log.

A missing guide value has more than one cause: the guide has no page for the card, it
lists several cards with that name and number, its page turns out to be a different card,
or the read failed. The card page has to name the cause, so the cause is a row — with the
sentence the worker produced, the page names it matched and the day.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

from packages.common import db
from services.api import queries
from services.workers import graded_quotes

NOW = "2026-12-10T00:00:00Z"


def card(**overrides):
    base = {
        "card_key": "pokemon:en:base1:1:first_edition_holofoil",
        "name": "Alakazam",
        "local_id": "1",
    }
    base.update(overrides)
    return base


def seed_card(conn):
    conn.execute(
        """INSERT OR IGNORE INTO card_set
             (set_id, game_id, lang, name, metadata_source, updated_at)
           VALUES ('base1','pokemon','en','Base','tcgdex_meta',?)""",
        (NOW,),
    )
    conn.execute(
        """INSERT OR IGNORE INTO card
             (card_key, game_id, set_id, lang, local_id, name, variant,
              metadata_source, metadata_confidence, created_at, updated_at)
           VALUES ('pokemon:en:base1:1:first_edition_holofoil','pokemon','base1','en','1',
                   'Alakazam','first_edition_holofoil','tcgdex_meta',1.0,?,?)""",
        (NOW, NOW),
    )
    conn.commit()


def refusal(kind="no_page", detail="PriceCharting has no page for Alakazam 1", candidates=None):
    return graded_quotes.NoPage(detail, kind=kind, candidates=candidates)


def test_a_refusal_is_stored_with_the_kind_it_was_raised_with(conn):
    seed_card(conn)

    row = graded_quotes.record_refusal(
        conn,
        card(),
        refusal(
            kind="ambiguous",
            detail="PriceCharting lists 2 cards for Alakazam 1 (alakazam-1, alakazam-2)",
            candidates=["alakazam-1", "alakazam-2"],
        ),
        attempted_on="2026-12-10",
    )

    stored = queries.graded_quote_refusal(conn, card()["card_key"])
    assert stored["reason_kind"] == "ambiguous"
    assert stored["attempted_on"] == "2026-12-10"
    assert stored["candidates"] == "alakazam-1, alakazam-2"
    assert stored["search_url"].startswith("https://www.pricecharting.com/search-products")
    assert row["source_id"] == "pricecharting_web"


def test_a_kind_that_the_table_does_not_accept_is_an_error(conn):
    seed_card(conn)

    with pytest.raises(ValueError):
        graded_quotes.store_refusal(
            conn, card(), kind="looks_odd", detail="PriceCharting answered 503"
        )


def test_a_newer_refusal_replaces_the_older_one(conn):
    seed_card(conn)

    graded_quotes.record_refusal(
        conn, card(), refusal(kind="http_error", detail="PriceCharting answered 503")
    )
    graded_quotes.record_refusal(conn, card(), refusal())

    stored = queries.graded_quote_refusal(conn, card()["card_key"])
    assert stored["reason_kind"] == "no_page"
    assert conn.execute("SELECT COUNT(*) FROM graded_quote_refusal").fetchone()[0] == 1


def test_finding_the_card_clears_the_reason(conn):
    seed_card(conn)
    graded_quotes.record_refusal(conn, card(), refusal())

    graded_quotes.clear_refusal(conn, card()["card_key"])

    assert queries.graded_quote_refusal(conn, card()["card_key"]) is None


def test_the_card_page_receives_the_reason(conn):
    seed_card(conn)
    graded_quotes.record_refusal(conn, card(), refusal())

    detail = queries.card_detail(conn, card()["card_key"])

    assert detail["quote_refusal"]["reason_kind"] == "no_page"
    assert "has no page" in detail["quote_refusal"]["detail"]


def test_a_refusal_removes_the_values_stored_for_the_card(conn):
    """The page says one thing: a refusal is newer than the values, so they go with it."""
    seed_card(conn)
    graded_quotes.store(
        conn,
        [
            {
                "quote_key": "pricecharting_web:pokemon:en:base1:1:first_edition_holofoil:PSA:10",
                "card_key": card()["card_key"],
                "grading_company": "PSA",
                "grade": 10.0,
                "label": "PSA 10",
                "value": 1234.56,
                "currency": "USD",
                "observed_on": "2026-12-09",
                "source_url": "https://www.pricecharting.com/game/pokemon-base-set/alakazam-1",
                "picked_by": None,
            }
        ],
    )

    graded_quotes.record_refusal(
        conn,
        card(),
        refusal(kind="another_card", detail="PriceCharting's only page is another printing"),
    )

    assert queries.graded_quotes(conn, card()["card_key"]) == []
    assert queries.graded_quote_refusal(conn, card()["card_key"])["reason_kind"] == "another_card"


def _importer():
    path = Path(__file__).resolve().parents[1] / "scripts" / "import_graded_refusals.py"
    spec = importlib.util.spec_from_file_location("import_graded_refusals", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_a_log_line_becomes_a_key_a_kind_and_a_sentence():
    parse_line = _importer().parse_line

    # A line that names its kind is read from the bracket, not from the wording.
    assert parse_line(
        "pokemon:en:base1:1:first_edition_holofoil: refused [ambiguous] - PriceCharting lists"
    ) == ("pokemon:en:base1:1:first_edition_holofoil", "ambiguous", "PriceCharting lists")
    # An older line has no bracket, so the kind comes from the wording it was written with.
    assert parse_line(
        "pokemon:en:base1:1:first_edition_holofoil: refused - PriceCharting answered 503"
    ) == (
        "pokemon:en:base1:1:first_edition_holofoil",
        "http_error",
        "PriceCharting answered 503",
    )
    assert parse_line("pokemon:en:swsh7:215:holofoil: Grade 1 (any company) $257.25") is None
    assert parse_line("") is None


def test_the_importer_stores_the_log_lines_and_skips_unknown_cards(conn, tmp_path):
    seed_card(conn)
    log = tmp_path / "backfill.log"
    log.write_text(
        "pokemon:en:base1:1:first_edition_holofoil: refused - PriceCharting lists 6 cards "
        "for Alakazam 1 (alakazam-1, alakazam-1st-edition-1)\n"
        "pokemon:en:nothere:1:normal: refused - PriceCharting has no page for Nope 1\n"
        "pokemon:en:base1:1:first_edition_holofoil: Grade 1 (any company) $10.00\n",
        encoding="utf-8",
    )

    # The importer opens the database through db.connect, so it is given a real file.
    db_path = Path(conn.execute("PRAGMA database_list").fetchone()[2])
    assert _importer().main(["--log", str(log), "--db", str(db_path)]) == 0

    stored = queries.graded_quote_refusal(conn, "pokemon:en:base1:1:first_edition_holofoil")
    assert stored["reason_kind"] == "ambiguous"
    assert db is not None
