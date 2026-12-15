"""Mapping a catalogue set to its PriceCharting set page.

The mapping is read, never guessed: a page has to name our set, list our cards, or — for
the promo lists, which PriceCharting keeps in one Promo set — the site's own search has to
file our card there. These tests pin the three readings and the rule that a promo page is
never read as a whole set (its numbers repeat across the promo lists).
"""

from __future__ import annotations

from scripts import map_pricecharting_sets as mapper
from services.workers import graded_quotes

NOW = "2026-12-15T00:00:00Z"


def test_a_promo_set_is_the_one_pricecharting_files_as_promo():
    assert mapper.is_promo_set("SWSH Black Star Promos")
    assert mapper.is_promo_set("Wizards Black Star Promos")
    assert mapper.is_promo_set("Miscellaneous Promos")
    assert not mapper.is_promo_set("Neo Genesis")
    assert not mapper.is_promo_set("Celebrations Classic Collection")


def test_a_page_names_our_set_only_when_it_ends_with_our_name():
    assert graded_quotes.set_names_match("Neo Destiny", "Neo Destiny")
    assert not graded_quotes.set_names_match("Base Set 2", "Base Set")
    assert not graded_quotes.set_names_match("Chinese Base Set", "Base Set")


def test_the_promo_page_is_chosen_only_when_it_names_a_promo_set():
    assert mapper.choose({"pokemon-promo": "Promo"}, "SWSH Black Star Promos") is None


def test_a_card_is_listed_when_its_number_and_every_name_word_are_in_the_slug():
    assert mapper.card_is_listed(["pikachu-1"], {"name": "Pikachu", "local_id": "1"})
    assert mapper.card_is_listed(["grookey-swsh1"], {"name": "Grookey", "local_id": "SWSH001"})
    assert not mapper.card_is_listed(["pikachu-2"], {"name": "Pikachu", "local_id": "1"})
    # A stamped or promo variant of the same number counts as a listing, so a mapping is
    # not refused for it; the reader still refuses the card when two printings match.
    assert mapper.card_is_listed(["pikachu-on-the-ball-1"], {"name": "Pikachu", "local_id": "1"})


def test_a_promo_mapping_is_allowed_by_the_table(conn):
    conn.execute(
        """INSERT OR IGNORE INTO card_set (set_id, game_id, lang, name, metadata_source, updated_at)
           VALUES ('swshp','pokemon','en','SWSH Black Star Promos','tcgdex_meta',?)""",
        (NOW,),
    )
    conn.execute(
        """INSERT INTO pricecharting_set
             (set_id, lang, slug, page_name, page_url, read_at, evidence, evidence_detail)
           VALUES ('swshp','en','pokemon-promo','Promo',
                   'https://www.pricecharting.com/console/pokemon-promo',?,'promo','read')""",
        (NOW,),
    )
    row = conn.execute(
        "SELECT slug, evidence FROM pricecharting_set WHERE set_id = 'swshp'"
    ).fetchone()
    assert row["slug"] == "pokemon-promo"
    assert row["evidence"] == "promo"
