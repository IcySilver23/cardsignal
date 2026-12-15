"""The set page is one request for 150 cards, so its two rules are pinned here.

1. `parse_set_page` reads the three numbers the page publishes and the row's own title.
2. `assign` gives a row to a card only when the number matches and the printing is the
   card's own. A row for another printing is not a value for this card, and two rows that
   both fit are ambiguous, not a guess.
"""

from __future__ import annotations

from scripts.import_set_quotes import (
    assign,
    normalised_number,
    parse_set_page,
    ungraded_for,
)

ROW = """
<tr id="product-{pid}" data-product="{pid}">
  <td class="image"><div><a href="/game/{slug}"><img src="x.jpg" /></a></div></td>
  <td class="title" title="{pid}"><a href="/game/{slug}">{title}</a></td>
  <td class="price numeric used_price"><span class="js-price">${ungraded}</span></td>
  <td class="price numeric cib_price"><span class="js-price">${grade9}</span></td>
  <td class="price numeric new_price"><span class="js-price">${psa10}</span></td>
</tr>
"""


def page(*rows: tuple[str, str, str, str, str]) -> str:
    return "<table id='games_table'><tbody>" + "".join(
        ROW.format(pid=index, slug=f"pokemon-test/{title.split(' #')[0].lower().replace(' ', '-')}-{title.rsplit('#', 1)[-1]}",
                   title=title, ungraded=loose, grade9=nine, psa10=ten)
        for index, (title, loose, nine, ten) in enumerate(rows)
    ) + "</tbody></table>"


def test_parse_reads_three_values_and_the_number() -> None:
    rows = parse_set_page(page(("Pikachu ex #238", "205.55", "200.00", "644.50")))
    assert len(rows) == 1
    row = rows[0]
    assert row["number"] == "238"
    assert row["name"] == "Pikachu ex"
    assert (row["ungraded"], row["grade9"], row["psa10"]) == (205.55, 200.0, 644.5)
    assert row["marks"] == set()


def test_a_dash_means_no_value_not_zero() -> None:
    rows = parse_set_page(page(("Pikachu ex #238", "205.55", "—", "—")))
    assert rows[0]["grade9"] is None
    assert rows[0]["psa10"] is None


def test_leading_zeros_are_the_same_number() -> None:
    assert normalised_number("013") == normalised_number("13") == "13"
    assert normalised_number("#TG01") == "TG01"


def test_the_ungraded_value_is_kept_for_the_printing_it_belongs_to() -> None:
    # A 1st edition row's Ungraded column is that printing's value. It is stored with the
    # page and the day, so the card has a raw price when its marketplace number is refused.
    rows = parse_set_page(page(("Charizard [1st Edition] #4", "4500.00", "47580.84", "271125.00")))
    card = {
        "card_key": "pokemon:en:base1:4:first_edition_holofoil",
        "local_id": "4",
        "variant": "first_edition_holofoil",
    }
    row = assign(rows, card)
    assert row is not None
    guide = ungraded_for(
        card, row, "https://www.pricecharting.com/console/pokemon-base-set", "2026-12-15", "2026-12-15T09:00:00Z"
    )
    assert guide["value"] == 4500.0
    assert guide["currency"] == "USD"
    assert guide["label"] == "Charizard [1st Edition] #4"
    assert guide["observed_on"] == "2026-12-15"
    assert guide["source_id"] == "pricecharting_web"
    assert guide["source_url"].endswith("pokemon-base-set")


def test_a_row_with_no_ungraded_value_stores_nothing() -> None:
    rows = parse_set_page(page(("Charizard #4", "—", "—", "271125.00")))
    card = {"card_key": "pokemon:en:base1:4:holofoil", "local_id": "4", "variant": "holofoil"}
    row = assign(rows, card)
    assert ungraded_for(card, row, "https://example.test", "2026-12-15", "x") is None


def test_one_row_with_no_printing_word_is_the_card() -> None:
    rows = parse_set_page(page(("Pikachu ex #238", "1.00", "2.00", "3.00")))
    for variant in ("normal", "holofoil"):
        assert assign(rows, {"local_id": "238", "variant": variant}) is rows[0]


def test_a_reverse_row_is_not_the_plain_card() -> None:
    rows = parse_set_page(
        page(("Pikachu ex [Reverse Holo] #238", "1.00", "2.00", "3.00"))
    )
    assert assign(rows, {"local_id": "238", "variant": "holofoil"}) is None
    assert assign(rows, {"local_id": "238", "variant": "reverse_holofoil"}) is rows[0]


def test_two_printings_are_separated_by_the_card_variant() -> None:
    rows = parse_set_page(
        page(
            ("Mewtwo #10", "10.00", "20.00", "30.00"),
            ("Mewtwo [1st Edition] #10", "100.00", "200.00", "300.00"),
        )
    )
    plain = assign(rows, {"local_id": "10", "variant": "holofoil"})
    first = assign(rows, {"local_id": "10", "variant": "first_edition_holofoil"})
    assert plain["psa10"] == 30.0
    assert first["psa10"] == 300.0


def test_a_number_the_page_does_not_list_gets_nothing() -> None:
    rows = parse_set_page(page(("Pikachu ex #238", "1.00", "2.00", "3.00")))
    assert assign(rows, {"local_id": "239", "variant": "holofoil"}) is None
