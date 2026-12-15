"""Telling a card's own page from a special copy of it when both carry the same number.

PriceCharting lists a card and, beside it, a league promo, a prize pack, a cosmos holo or a
stamped copy of the same name and number. The slug says which is which: the card's own page
is its name, its number and (for a printing that has one) its printing word. Anything else
in the slug is another product, so it cannot be this card.
"""

from __future__ import annotations

from services.workers import graded_quotes

SET = "https://www.pricecharting.com/game/pokemon-x/"


def test_a_plain_page_is_the_name_and_the_number_only():
    card = {"name": "Watchog", "local_id": "79", "variant": "normal"}
    assert graded_quotes.page_form(SET + "watchog-79", card) == "plain"
    assert graded_quotes.page_form(SET + "watchog-league-promo-79", card) is None
    assert graded_quotes.page_form(SET + "watchog-cosmos-holo-79", card) is None


def test_a_holo_or_reverse_page_names_its_printing():
    card = {"name": "Bibarel", "local_id": "121", "variant": "holofoil"}
    assert graded_quotes.page_form(SET + "bibarel-holo-121", card) == "holo"
    assert graded_quotes.page_form(SET + "bibarel-121", card) == "plain"
    assert graded_quotes.page_form(SET + "bibarel-prize-pack-holo-121", card) is None
    reverse = {"name": "Fraxure", "local_id": "87", "variant": "reverse_holofoil"}
    assert graded_quotes.page_form(SET + "fraxure-reverse-holo-87", reverse) == "reverse"
    assert graded_quotes.page_form(SET + "fraxure-crosshatch-reverse-holo-87", reverse) is None


def test_a_holofoil_card_takes_its_holo_page_and_a_normal_card_the_plain_one():
    holofoil = {"name": "Fighting Energy", "local_id": "110", "variant": "holofoil"}
    normal = {"name": "Fighting Energy", "local_id": "110", "variant": "normal"}
    pages = [SET + "fighting-energy-holo-110", SET + "fighting-energy-110",
             SET + "fighting-energy-play-promo-110"]
    assert graded_quotes.pick_by_form(pages, holofoil).endswith("fighting-energy-holo-110")
    assert graded_quotes.pick_by_form(pages, normal).endswith("fighting-energy-110")


def test_a_special_page_beside_the_plain_page_leaves_the_plain_page():
    card = {"name": "Drakloak", "local_id": "129", "variant": "normal"}
    pages = [SET + "drakloak-prize-pack-129", SET + "drakloak-129", SET + "drakloak-league-129"]
    assert graded_quotes.pick_by_form(pages, card).endswith("drakloak-129")
    reverse = {"name": "Fraxure", "local_id": "87", "variant": "reverse_holofoil"}
    assert graded_quotes.pick_by_form(
        [SET + "fraxure-crosshatch-reverse-holo-87", SET + "fraxure-reverse-holo-87"], reverse
    ).endswith("fraxure-reverse-holo-87")


def test_a_leading_zero_number_is_the_same_number():
    assert graded_quotes.number_forms("053") == ["053", "53"]
    assert graded_quotes.number_forms("53") == ["53"]
    assert graded_quotes.number_forms("TG01") == ["tg01"]
    assert graded_quotes.number_forms("H12") == ["h12"]
    zero = {"name": "Charmander", "local_id": "026", "variant": "holofoil"}
    assert graded_quotes.page_form(SET + "charmander-holo-26", zero) == "holo"
    assert graded_quotes.page_form(SET + "charmander-26", zero) == "plain"
    assert graded_quotes.pick_by_form(
        [SET + "charmander-26", SET + "charmander-holo-26"], zero
    ).endswith("charmander-holo-26")
    card = {"name": "Cetoddle", "local_id": "053", "variant": "holofoil"}
    page = (
        '<a href="/game/pokemon-paldea-evolved/cetoddle-53">Cetoddle #53</a>'
    )
    assert graded_quotes.candidates(page, card, "pokemon-paldea-evolved") == [
        "https://www.pricecharting.com/game/pokemon-paldea-evolved/cetoddle-53"
    ]


def test_two_pages_of_the_same_form_are_still_ambiguous():
    card = {"name": "Watchog", "local_id": "79", "variant": "normal"}
    pages = [SET + "watchog-79", "https://www.pricecharting.com/game/pokemon-y/watchog-79"]
    assert graded_quotes.pick_by_form(pages, card) is None
    # A variant the rule does not name gets no opinion, so nothing is chosen.
    unknown = {"name": "Watchog", "local_id": "79", "variant": "mystery"}
    assert graded_quotes.pick_by_form([SET + "watchog-79"], unknown) is None
