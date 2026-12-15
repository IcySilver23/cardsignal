"""PriceCharting guide values: what the page gives, what is kept, and how the ladder uses it.

No network here. The fixture is the shape of a real card page: a `#price_data` table whose
headings are the grades and whose first row is the values. The rules under test are that a
guide value never becomes a sale, that a page for another card is refused, and that a sale
always wins over a guide value for the same grade.
"""

from __future__ import annotations

import pytest

from packages.common import db
from services.api import queries
from services.workers import graded_quotes

NOW = "2026-12-10T00:00:00Z"

PAGE = """
<h1>Charizard ex #199 Pokemon Scarlet &amp; Violet 151</h1>
<table id="price_data" class="info_box">
  <thead><tr>
    <th>Ungraded</th><th>Grade 7</th><th>Grade 8</th><th>Grade 9</th>
    <th>Grade 9.5</th><th>PSA 10</th>
  </tr></thead>
  <tbody><tr>
    <td id="used_price"><span class="price js-price">$280.00</span></td>
    <td id="complete_price"><span class="price js-price">$249.90</span></td>
    <td id="new_price"><span class="price js-price">$253.81</span></td>
    <td id="graded_price"><span class="price js-price">$305.00</span></td>
    <td id="box_only_price"><span class="price js-price">$429.00</span></td>
    <td id="manual_only_price"><span class="price js-price">$1,077.69</span></td>
  </tr></tbody>
</table>
<div id="full-prices">
<a name="full-prices"></a>
<h2>Full Price Guide: Charizard ex #199</h2>
<table>
  <tr><td>Ungraded</td><td class="price js-price">$280.00</td></tr>
  <tr><td>Grade 1</td><td class="price js-price">$325.81</td></tr>
  <tr><td>Grade 2</td><td class="price js-price">$117.00</td></tr>
  <tr><td>Grade 3</td><td class="price js-price">$130.00</td></tr>
  <tr><td>Grade 4</td><td class="price js-price">$153.00</td></tr>
  <tr><td>Grade 5</td><td class="price js-price">$180.45</td></tr>
  <tr><td>Grade 6</td><td class="price js-price">$200.00</td></tr>
  <tr><td>Grade 7</td><td class="price js-price">$249.90</td></tr>
  <tr><td>Grade 8</td><td class="price js-price">$253.81</td></tr>
  <tr><td>Grade 9</td><td class="price js-price">$305.00</td></tr>
  <tr><td>Grade 9.5</td><td class="price js-price">$429.00</td></tr>
  <tr><td>TAG 10</td><td class="price js-price">$987.50</td></tr>
  <tr><td>ACE 10</td><td class="price js-price">$670.87</td></tr>
  <tr><td>SGC 10</td><td class="price js-price">$621.42</td></tr>
  <tr><td>CGC 10</td><td class="price js-price">$500.18</td></tr>
  <tr><td>PSA 10</td><td class="price js-price">$1,077.69</td></tr>
  <tr><td>BGS 10</td><td class="price js-price">$6,988.83</td></tr>
  <tr><td>BGS 10 Black</td><td class="price js-price">$34,944.00</td></tr>
  <tr><td>CGC 10 Pristine</td><td class="price js-price">$1,649.75</td></tr>
</table>
</div>
"""


class FakeResponse:
    def __init__(self, text, status_code=200, url="https://www.pricecharting.com/game/x/charizard-ex-199"):
        self.text = text
        self.status_code = status_code
        self.url = url


class FakeSession:
    def __init__(self, response, pages=None):
        self.response = response
        self.pages = pages or {}
        self.headers = {}
        self.calls = []

    def get(self, url, timeout=None):
        self.calls.append(url)
        return self.pages.get(url, self.response)


SEARCH_TWO = """
<h1>Lugia 149 Prices</h1>
<a href="https://www.pricecharting.com/game/pokemon-30th-celebration/lugia-149">Lugia #149</a>
<a href="https://www.pricecharting.com/game/pokemon-aquapolis/lugia-149">Lugia #149</a>
"""

AQUAPOLIS = PAGE.replace("Charizard ex #199 Pokemon Scarlet &amp; Violet 151", "Lugia #149 Pokemon Aquapolis")


def card(**overrides):
    base = {
        "card_key": "pokemon:en:sv03.5:199:normal",
        "name": "Charizard ex",
        "local_id": "199",
        "printed_total": 165,
    }
    base.update(overrides)
    return base


def seed_card(conn):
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


def test_the_full_price_guide_is_read_in_page_order():
    values = graded_quotes.parse_values(PAGE)

    assert values[0] == ("Ungraded", 280.0)
    assert values[1] == ("Grade 1", 325.81)
    assert ("Grade 9.5", 429.0) in values
    assert ("TAG 10", 987.50) in values
    assert ("CGC 10", 500.18) in values
    assert ("PSA 10", 1077.69) in values
    assert ("BGS 10", 6988.83) in values
    assert len(values) == 19


def test_a_column_that_names_no_company_is_stored_as_generic():
    assert graded_quotes.grade_for("Grade 9") == ("GENERIC", 9.0, "Grade 9 (any company)")
    assert graded_quotes.grade_for("PSA 10") == ("PSA", 10.0, "PSA 10")
    assert graded_quotes.grade_for("Ungraded") is None
    assert graded_quotes.grade_for("Grade 9.5") == ("GENERIC", 9.5, "Grade 9.5 (any company)")


def test_quotes_skip_the_ungraded_column_and_the_special_labels():
    quotes = graded_quotes.to_quotes(card(), PAGE, "https://example.test/p", observed_on="2026-12-10")

    labels = [q["label"] for q in quotes]
    assert labels[0] == "Grade 1 (any company)"
    assert "PSA 10" in labels and "CGC 10" in labels and "BGS 10" in labels and "TAG 10" in labels
    assert "BGS 10 Black" not in labels and "CGC 10 Pristine" not in labels
    assert len(quotes) == 16
    psa = next(q for q in quotes if q["label"] == "PSA 10")
    assert psa["value"] == 1077.69
    assert psa["grading_company"] == "PSA"
    assert psa["observed_on"] == "2026-12-10"


def test_a_page_for_another_card_is_refused():
    session = FakeSession(FakeResponse(PAGE.replace("#199", "#4")))

    with pytest.raises(graded_quotes.NoPage) as excinfo:
        graded_quotes.fetch_page(card(), session=session)

    assert "#199" in str(excinfo.value)


def test_each_refusal_carries_the_kind_it_was_raised_with(monkeypatch):
    # A 503 makes fetch_page wait 20 s and then 40 s before giving up; the kind is what is
    # under test here, not the wait.
    monkeypatch.setattr(graded_quotes.time, "sleep", lambda seconds: None)
    cases = {
        "another_card": FakeResponse(
            PAGE.replace("Charizard ex #199 Pokemon Scarlet &amp; Violet 151",
                         "Pikachu [Gold Star] #199 Pokemon Holon Phantoms")
        ),
        "no_page": FakeResponse("<h1>Pikachu 58 Prices</h1>"),
        "http_error": FakeResponse("busy", status_code=503),
    }

    for kind, response in cases.items():
        with pytest.raises(graded_quotes.NoPage) as excinfo:
            graded_quotes.fetch_page(card(), session=FakeSession(response))
        assert excinfo.value.kind == kind, kind


def test_an_ambiguous_search_carries_the_page_names_it_matched():
    session = FakeSession(FakeResponse(SEARCH_TWO.replace("pokemon-30th-celebration", "pokemon-aquapolis-2")))

    with pytest.raises(graded_quotes.NoPage) as excinfo:
        graded_quotes.fetch_page(
            card(name="Lugia", local_id="149", set_name="Aquapolis"), session=session
        )

    assert excinfo.value.kind == "ambiguous"
    # Two set paths carry the same page name; the names are listed once each.
    assert excinfo.value.candidates == ["lugia-149"]


TWO_PRINTINGS = """
<h1>Charizard 146 Prices</h1>
<a href="https://www.pricecharting.com/game/pokemon-legendary-collection/charizard-146">a</a>
<a href="https://www.pricecharting.com/game/pokemon-legendary-collection/charizard-reverse-holo-146">b</a>
"""

FIRST_EDITION_PAIR = """
<h1>Dark Gengar 6 Prices</h1>
<a href="https://www.pricecharting.com/game/pokemon-neo-destiny/dark-gengar-6">a</a>
<a href="https://www.pricecharting.com/game/pokemon-neo-destiny/dark-gengar-1st-edition-6">b</a>
"""


def test_a_plain_page_and_a_reverse_holo_page_are_told_apart_by_the_variant():
    legend = "https://www.pricecharting.com/game/pokemon-legendary-collection/"
    pages = {
        legend + "charizard-146": FakeResponse(
            PAGE.replace("Charizard ex #199 Pokemon Scarlet &amp; Violet 151",
                         "Charizard #146 Pokemon Legendary Collection"),
            url=legend + "charizard-146",
        ),
        legend + "charizard-reverse-holo-146": FakeResponse(
            PAGE.replace("Charizard ex #199 Pokemon Scarlet &amp; Violet 151",
                         "Charizard [Reverse Holo] #146 Pokemon Legendary Collection"),
            url=legend + "charizard-reverse-holo-146",
        ),
    }
    base = card(name="Charizard", local_id="146", set_name="Legendary Collection")

    reverse_pick = graded_quotes.fetch_page(
        base | {"variant": "reverse_holofoil"},
        session=FakeSession(FakeResponse(TWO_PRINTINGS), pages=pages),
    )
    plain_pick = graded_quotes.fetch_page(
        base | {"variant": "holofoil"},
        session=FakeSession(FakeResponse(TWO_PRINTINGS), pages=pages),
    )

    assert reverse_pick.url.endswith("charizard-reverse-holo-146")
    assert plain_pick.url.endswith("charizard-146")
    # The variant chose between two pages, so the pick says it was made by printing.
    assert reverse_pick.picked_by == "printing"
    assert plain_pick.picked_by == "printing"


def test_a_1st_edition_card_picks_the_1st_edition_page():
    neo = "https://www.pricecharting.com/game/pokemon-neo-destiny/"
    pages = {
        neo + "dark-gengar-1st-edition-6": FakeResponse(
            PAGE.replace("Charizard ex #199 Pokemon Scarlet &amp; Violet 151",
                         "Dark Gengar [1st Edition] #6 Pokemon Neo Destiny"),
            url=neo + "dark-gengar-1st-edition-6",
        )
    }

    pick = graded_quotes.fetch_page(
        card(name="Dark Gengar", local_id="6", set_name="Neo Destiny",
             variant="first_edition_holofoil"),
        session=FakeSession(FakeResponse(FIRST_EDITION_PAIR), pages=pages),
    )

    assert pick.url.endswith("dark-gengar-1st-edition-6")
    assert pick.picked_by == "printing"


def test_a_page_whose_heading_names_another_printing_is_refused():
    # The page name says reverse holo, so the variant picks it, but the page's own heading
    # does not name that printing. A heading is the page answering, so this is refused
    # rather than the reverse holo address being trusted for a plain page's values.
    legend = "https://www.pricecharting.com/game/pokemon-legendary-collection/"
    pages = {
        legend + "charizard-reverse-holo-146": FakeResponse(
            PAGE.replace("Charizard ex #199 Pokemon Scarlet &amp; Violet 151",
                         "Charizard #146 Pokemon Legendary Collection"),
            url=legend + "charizard-reverse-holo-146",
        )
    }

    with pytest.raises(graded_quotes.NoPage) as excinfo:
        graded_quotes.fetch_page(
            card(name="Charizard", local_id="146", set_name="Legendary Collection",
                 variant="reverse_holofoil"),
            session=FakeSession(FakeResponse(TWO_PRINTINGS), pages=pages),
        )

    assert excinfo.value.kind == "another_card"
    assert "does not name the reverse holofoil printing" in str(excinfo.value)
    assert excinfo.value.candidates == ["charizard-reverse-holo-146"]


def test_a_promo_page_is_not_taken_for_the_plain_card():
    search = (
        '<h1>M Rayquaza EX 98 Prices</h1>'
        '<a href="https://www.pricecharting.com/game/pokemon-xy-promos/m-rayquaza-ex-jumbo-98">a</a>'
    )

    with pytest.raises(graded_quotes.NoPage) as excinfo:
        graded_quotes.fetch_page(
            card(name="M Rayquaza EX", local_id="98", set_name="XY Promos", variant="normal"),
            session=FakeSession(FakeResponse(search)),
        )

    assert excinfo.value.kind == "another_card"
    assert "not the normal printing" in str(excinfo.value)


def test_a_variant_the_rule_does_not_know_gives_no_opinion():
    assert graded_quotes.matches_variant("charizard-146", "non_holo_unknown") is False
    # And the count stands, so the card is still refused rather than guessed.
    with pytest.raises(graded_quotes.NoPage) as excinfo:
        graded_quotes.fetch_page(
            card(name="Charizard", local_id="146", set_name="Legendary Collection",
                 variant="non_holo_unknown"),
            session=FakeSession(FakeResponse(TWO_PRINTINGS)),
        )
    assert excinfo.value.kind == "ambiguous"


def test_the_same_page_linked_twice_is_one_candidate():
    search = (
        '<h1>Charizard 146 Prices</h1>'
        '<a href="https://www.pricecharting.com/game/pokemon-legendary-collection/charizard-146">a</a>'
        '<a href="https://www.pricecharting.com/game/pokemon-legendary-collection/charizard-146?t=1">b</a>'
    )
    base = card(name="Charizard", local_id="146", set_name="Legendary Collection", variant="holofoil")

    matches = graded_quotes.candidates(search, base)

    assert matches == [
        "https://www.pricecharting.com/game/pokemon-legendary-collection/charizard-146"
    ]


def test_the_right_number_on_another_card_is_refused():
    session = FakeSession(
        FakeResponse(
            PAGE.replace("Charizard ex #199 Pokemon Scarlet &amp; Violet 151",
                         "Pikachu [Gold Star] #199 Pokemon Holon Phantoms")
        )
    )

    with pytest.raises(graded_quotes.NoPage) as excinfo:
        graded_quotes.fetch_page(card(), session=session)

    assert "not Charizard ex #199" in str(excinfo.value)


def test_a_search_with_two_cards_uses_the_set_name():
    session = FakeSession(
        FakeResponse(SEARCH_TWO),
        pages={
            "https://www.pricecharting.com/game/pokemon-aquapolis/lugia-149": FakeResponse(
                AQUAPOLIS, url="https://www.pricecharting.com/game/pokemon-aquapolis/lugia-149"
            )
        },
    )

    pick = graded_quotes.fetch_page(
        card(name="Lugia", local_id="149", set_name="Aquapolis"), session=session
    )

    assert pick.url.endswith("/pokemon-aquapolis/lugia-149")
    assert "#149" in pick.html
    # One page matched, so no printing had to be chosen.
    assert pick.picked_by == "search"


def test_two_cards_from_the_same_set_are_refused_with_both_named():
    session = FakeSession(
        FakeResponse(
            SEARCH_TWO.replace("pokemon-30th-celebration", "pokemon-aquapolis-2")
        )
    )

    with pytest.raises(graded_quotes.NoPage) as excinfo:
        graded_quotes.fetch_page(
            card(name="Lugia", local_id="149", set_name="Aquapolis"), session=session
        )

    assert "2 cards" in str(excinfo.value)


def test_one_matching_page_without_a_price_table_names_that_and_not_the_count():
    session = FakeSession(
        FakeResponse(
            '<h1>Lugia 149 Prices</h1>'
            '<a href="https://www.pricecharting.com/game/pokemon-aquapolis/lugia-149">'
            "Lugia #149</a>"
        ),
        pages={
            "https://www.pricecharting.com/game/pokemon-aquapolis/lugia-149": FakeResponse(
                "<h1>Lugia #149</h1>",
                url="https://www.pricecharting.com/game/pokemon-aquapolis/lugia-149",
            )
        },
    )

    with pytest.raises(graded_quotes.NoPage) as excinfo:
        graded_quotes.fetch_page(
            card(name="Lugia", local_id="149", set_name="Aquapolis"), session=session
        )

    assert "has no price table" in str(excinfo.value)
    assert "lists" not in str(excinfo.value)
    assert excinfo.value.kind == "no_page"


def test_a_search_that_finds_no_single_card_is_refused():
    session = FakeSession(FakeResponse("<h1>Pikachu 58 Prices</h1>"))

    with pytest.raises(graded_quotes.NoPage):
        graded_quotes.fetch_page(card(), session=session)


def test_a_quote_is_written_once_and_replaced_on_a_re_read(conn):
    seed_card(conn)
    quotes = graded_quotes.to_quotes(card(), PAGE, "https://example.test/p", observed_on="2026-12-10")

    graded_quotes.store(conn, quotes)
    again = graded_quotes.to_quotes(
        card(), PAGE.replace("$1,077.69", "$1,100.00"), "https://example.test/p",
        observed_on="2026-12-11",
    )
    graded_quotes.store(conn, again)

    rows = conn.execute("SELECT COUNT(*) FROM graded_quote").fetchone()[0]
    psa = conn.execute(
        "SELECT value, observed_on FROM graded_quote WHERE grading_company = 'PSA'"
    ).fetchone()
    assert rows == 16
    assert (psa["value"], psa["observed_on"]) == (1100.0, "2026-12-11")


def test_the_way_the_page_was_picked_is_stored_with_its_quotes(conn):
    seed_card(conn)
    page = graded_quotes.PagePick(
        "https://example.test/charizard-reverse-holo-199", PAGE, "printing"
    )

    graded_quotes.store(
        conn,
        graded_quotes.to_quotes(
            card(), page.html, page.url, observed_on="2026-12-10", picked_by=page.picked_by
        ),
    )

    stored = {
        row[0]
        for row in conn.execute("SELECT DISTINCT picked_by FROM graded_quote")
    }
    assert stored == {"printing"}


def test_a_page_heading_is_judged_against_the_cards_printing():
    assert graded_quotes.page_verdict({"reverse-holo"}, "reverse_holofoil") == "names_variant"
    assert graded_quotes.page_verdict(set(), "holofoil") == "names_variant"
    assert graded_quotes.page_verdict({"reverse-holo"}, "holofoil") == "other_printing"
    assert graded_quotes.page_verdict({"1st-edition"}, "normal") == "other_printing"
    # A plain page cannot be the reverse holo printing, and the page says nothing else.
    assert graded_quotes.page_verdict(set(), "reverse_holofoil") == "no_printing"
    # A variant the rule does not know is not judged at all.
    assert graded_quotes.page_verdict({"reverse-holo"}, "non_holo_unknown") is None


def test_the_page_check_is_stored_without_guessing_a_pick(conn):
    seed_card(conn)
    url = "https://www.pricecharting.com/game/pokemon-legendary-collection/charizard-146"
    # A row read before migration 016: the page is named, the pick is not.
    old_rows = [
        quote | {"picked_by": None}
        for quote in graded_quotes.to_quotes(card(), PAGE, url, observed_on="2026-12-10")
    ]
    graded_quotes.store(conn, old_rows)

    changed = graded_quotes.store_page_check(
        conn,
        "pokemon:en:sv03.5:199:normal",
        url,
        verdict="other_printing",
        marks={"reverse-holo"},
        checked_on="2026-12-11",
    )

    row = conn.execute(
        "SELECT picked_by, page_check, page_names, page_checked_at FROM graded_quote LIMIT 1"
    ).fetchone()
    assert changed == 16
    # The heading was read, but what the reader did is still unknown, so no pick is stored.
    assert tuple(row) == (None, "other_printing", "reverse-holo", "2026-12-11")
    quotes = queries.graded_quotes(conn, "pokemon:en:sv03.5:199:normal")
    assert {q["page_check"] for q in quotes} == {"other_printing"}


def test_the_page_check_leaves_a_recorded_pick_alone(conn):
    seed_card(conn)
    url = "https://www.pricecharting.com/game/pokemon-legendary-collection/charizard-146"
    graded_quotes.store(
        conn,
        graded_quotes.to_quotes(card(), PAGE, url, observed_on="2026-12-10", picked_by="printing"),
    )

    changed = graded_quotes.store_page_check(
        conn, "pokemon:en:sv03.5:199:normal", url,
        verdict="other_printing", marks={"reverse-holo"}, checked_on="2026-12-11",
    )

    assert changed == 0
    assert conn.execute(
        "SELECT COUNT(*) FROM graded_quote WHERE page_check IS NOT NULL"
    ).fetchone()[0] == 0


def test_a_stored_page_is_read_again_by_its_url_only():
    session = FakeSession(FakeResponse(PAGE))

    html = graded_quotes.fetch_page_url(
        "https://www.pricecharting.com/game/x/charizard-ex-199", session=session
    )

    assert session.calls == ["https://www.pricecharting.com/game/x/charizard-ex-199"]
    assert graded_quotes.page_printing(html) == set()


def test_a_mapped_set_keeps_another_sets_page_out():
    search = (
        '<h1>Charizard 4 Prices</h1>'
        '<a href="https://www.pricecharting.com/game/pokemon-base-set/charizard-4">a</a>'
        '<a href="https://www.pricecharting.com/game/pokemon-base-set-2/charizard-4">b</a>'
        '<a href="https://www.pricecharting.com/game/pokemon-chinese-base-set/charizard-4">c</a>'
    )
    base = card(name="Charizard", local_id="4", set_name="Base Set", variant="holofoil")

    # The word rule accepts every path that carries `base` and `set`, which is the bug.
    assert len(graded_quotes.candidates(search, base)) == 3
    assert graded_quotes.candidates(search, base, set_slug="pokemon-base-set") == [
        "https://www.pricecharting.com/game/pokemon-base-set/charizard-4"
    ]


def test_a_mapped_set_reads_the_page_in_that_set():
    base_set = "https://www.pricecharting.com/game/pokemon-base-set/charizard-4"
    pages = {
        base_set: FakeResponse(
            PAGE.replace("Charizard ex #199 Pokemon Scarlet &amp; Violet 151",
                         "Charizard #4 Pokemon Base Set"),
            url=base_set,
        )
    }
    search = (
        '<h1>Charizard 4 Prices</h1>'
        f'<a href="{base_set}">a</a>'
        '<a href="https://www.pricecharting.com/game/pokemon-base-set-2/charizard-4">b</a>'
    )

    pick = graded_quotes.fetch_page(
        card(name="Charizard", local_id="4", set_name="Base Set", variant="holofoil"),
        session=FakeSession(FakeResponse(search), pages=pages),
        set_slug="pokemon-base-set",
    )

    assert pick.url == base_set
    # One page was in the set, so no printing had to be chosen.
    assert pick.picked_by == "search"


def test_a_page_in_another_set_is_not_this_card():
    # The set is part of the address, so a page under another set is not this card even
    # when its name and number agree with ours.
    url = "https://www.pricecharting.com/game/pokemon-base-set-2/charizard-4"
    html = PAGE.replace(
        "Charizard ex #199 Pokemon Scarlet &amp; Violet 151",
        "Charizard #4 Pokemon Base Set 2",
    )

    with pytest.raises(graded_quotes.NoPage) as raised:
        graded_quotes._check(
            card(name="Charizard", local_id="4"), html, url, set_slug="pokemon-base-set"
        )

    assert raised.value.kind == "another_card"
    # The same page under the mapped set is this card's page.
    graded_quotes._check(
        card(name="Charizard", local_id="4"),
        html,
        "https://www.pricecharting.com/game/pokemon-base-set/charizard-4",
        set_slug="pokemon-base-set",
    )


def test_a_heading_names_the_set_at_its_end():
    assert graded_quotes.heading_set(PAGE) == "Scarlet & Violet 151"
    # A printing and a lettered number do not hide the set.
    assert (
        graded_quotes.heading_set(
            PAGE.replace(
                "Charizard ex #199 Pokemon Scarlet &amp; Violet 151",
                "Dark Gengar [1st Edition] #TG03 Pokemon Lost Origin",
            )
        )
        == "Lost Origin"
    )
    assert graded_quotes.heading_set("<h1>Lugia 149 Prices</h1>") == ""


def test_a_page_headed_with_another_set_we_hold_is_refused():
    # This set has no mapping row, so the path is judged by the old word rule. The page's
    # address carries every word of `XY Promos`, and the heading says which set it is.
    url = "https://www.pricecharting.com/game/pokemon-xy-promos/m-rayquaza-ex-98"
    html = PAGE.replace(
        "Charizard ex #199 Pokemon Scarlet &amp; Violet 151",
        "M Rayquaza EX #98 Pokemon XY Promos",
    )
    catalogue = {
        graded_quotes.compact_set_name("XY"),
        graded_quotes.compact_set_name("XY Promos"),
    }
    hero = card(name="M Rayquaza EX", local_id="98", set_name="XY", variant="holofoil")

    with pytest.raises(graded_quotes.NoPage) as excinfo:
        graded_quotes.fetch_page(
            hero, session=FakeSession(FakeResponse(html, url=url)), catalogue=catalogue
        )

    assert excinfo.value.kind == "another_card"
    assert "XY Promos" in str(excinfo.value)
    assert "another set we hold" in str(excinfo.value)
    # The same page is this card's page when the card is in the set the heading names.
    graded_quotes._check(
        hero | {"set_name": "XY Promos"}, html, url, catalogue=catalogue
    )


def test_a_heading_that_names_a_set_we_do_not_hold_is_not_refused():
    # PriceCharting names some sets differently from our catalogue. A name we do not hold
    # cannot be judged here, and the word rule stands: the card is not refused by a guess.
    url = "https://www.pricecharting.com/game/pokemon-xy-promos/m-rayquaza-ex-98"
    html = PAGE.replace(
        "Charizard ex #199 Pokemon Scarlet &amp; Violet 151",
        "M Rayquaza EX #98 Pokemon McDonalds 2016",
    )

    graded_quotes._check(
        card(name="M Rayquaza EX", local_id="98", set_name="XY Promos"),
        html,
        url,
        catalogue={graded_quotes.compact_set_name("XY")},
    )


def test_one_set_name_rule_is_shared_with_the_set_mapping():
    from scripts.map_pricecharting_sets import choose, names_our_set

    assert names_our_set is graded_quotes.set_names_match
    # Our catalogue shortens `151`, and the page name says more than we do.
    assert names_our_set("Scarlet & Violet 151", "151")
    assert names_our_set("Chinese Base Set", "Base Set") is False
    assert choose({"pokemon-chinese-base-set": "Chinese Base Set"}, "Base Set") is None


def test_a_stored_page_under_another_set_is_found():
    from scripts.check_quote_sets import set_slug_in_url, verdict

    row = {
        "set_id": "base1",
        "lang": "en",
        "source_url": "https://www.pricecharting.com/game/pokemon-base-set-2/charizard-4",
    }
    assert set_slug_in_url(row["source_url"]) == "pokemon-base-set-2"
    assert verdict(row, {("base1", "en"): "pokemon-base-set"}) == "other_set"
    assert verdict(row, {("base1", "en"): "pokemon-base-set-2"}) == "same_set"
    # A set with no mapping row cannot be judged, and an address with no set cannot either.
    assert verdict(row, {}) == "unmapped_set"
    assert verdict({**row, "source_url": "https://example.test/p"}, {}) == "no_path"


def test_a_stored_page_headed_with_another_set_is_found():
    from scripts.check_quote_sets import heading_verdict

    catalogue = {graded_quotes.compact_set_name(name) for name in ("Brilliant Stars", "Base Set")}
    # A set with no mapping row: the stored page's own heading is what can be judged.
    assert heading_verdict("Brilliant Stars", "Base Set", catalogue) == "another_set"
    assert heading_verdict("Base Set", "Base Set", catalogue) == "same_set"
    # PriceCharting's own name for a set we hold under another name is not judged here.
    assert heading_verdict("XY Promos", "XY Black Star Promos", catalogue) == "other_name"
    assert heading_verdict("", "Base Set", catalogue) == "no_heading"


def test_set_names_are_compared_as_words():
    assert graded_quotes.normalised_set_name(
        "HeartGold SoulSilver"
    ) == graded_quotes.normalised_set_name("HeartGold & SoulSilver")
    assert graded_quotes.normalised_set_name("Pokémon Rumble") == "rumble"
    # PriceCharting writes `&` where our catalogue writes `vs`.
    assert graded_quotes.normalised_set_name(
        "Team Magma vs Team Aqua"
    ) == graded_quotes.normalised_set_name("Team Magma & Team Aqua")
    # The whole point: these are different sets, and word matching confuses them.
    assert graded_quotes.normalised_set_name("Base Set") != graded_quotes.normalised_set_name(
        "Base Set 2"
    )


def test_the_mapping_takes_only_the_set_page_that_names_our_set():
    from scripts.map_pricecharting_sets import choose, page_set_name, set_slugs_in

    names = {
        "pokemon-base-set": "Base Set",
        "pokemon-base-set-2": "Base Set 2",
        "pokemon-chinese-base-set": "Chinese Base Set",
    }
    assert choose(names, "Base Set") == "pokemon-base-set"
    assert choose(names, "Base Set 2") == "pokemon-base-set-2"
    # Two pages that both name the set choose nothing, and neither does an empty page.
    assert choose({"pokemon-a": "Neo Destiny", "pokemon-b": "neo destiny"}, "Neo Destiny") is None
    assert choose({"pokemon-a": ""}, "Neo Destiny") is None

    # Our catalogue shortens some names: `151` is PriceCharting's `Scarlet & Violet 151`.
    assert choose({"pokemon-scarlet-&-violet-151": "Scarlet & Violet 151"}, "151") == (
        "pokemon-scarlet-&-violet-151"
    )
    # Our spacing is not PriceCharting's: `FireRed` is `Fire Red`.
    assert choose(
        {"pokemon-fire-red-&-leaf-green": "Fire Red & Leaf Green"},
        "FireRed & LeafGreen",
    ) == "pokemon-fire-red-&-leaf-green"
    # Another printing of the set is not the set.
    assert choose({"pokemon-chinese-base-set": "Chinese Base Set"}, "Base Set") is None
    # An exact page is still the one that counts.
    assert choose(
        {"pokemon-base-set": "Base Set", "pokemon-expedition-base-set": "Expedition Base Set"},
        "Base Set",
    ) == "pokemon-base-set"

    html = (
        "<title>Pokemon Neo Destiny Card Prices | Holo</title>"
        "<h1>Prices for Pokemon Neo Destiny Pokemon Cards</h1>"
    )
    assert page_set_name(html) == "Neo Destiny"
    assert page_set_name("<h1>Page Not Found</h1>") == ""
    assert set_slugs_in(
        '<a href="https://www.pricecharting.com/game/pokemon-neo-destiny/shining-mewtwo-109">a</a>'
        '<a href="https://www.pricecharting.com/game/pokemon-neo-destiny/shining-mewtwo-109?t=1">b</a>'
    ) == ["pokemon-neo-destiny"]


def test_a_search_that_opens_another_set_is_read_from_the_set_page():
    # PriceCharting's search can land on a card page of another set: #8 of the 2004
    # championship deck carries the same name and number. The mapped set's own page says
    # where the card is, and the card is read from there.
    wrong = "https://www.pricecharting.com/game/pokemon-world-championships-2004/claydol-8"
    right = "https://www.pricecharting.com/game/pokemon-team-magma-&-team-aqua/claydol-8"
    console = "https://www.pricecharting.com/console/pokemon-team-magma-&-team-aqua"
    session = FakeSession(
        FakeResponse(
            PAGE.replace(
                "Charizard ex #199 Pokemon Scarlet &amp; Violet 151",
                "Claydol #8 Pokemon World Championships 2004",
            ),
            url=wrong,
        ),
        pages={
            console: FakeResponse(f'<a href="{right}">a</a>'),
            right: FakeResponse(
                PAGE.replace(
                    "Charizard ex #199 Pokemon Scarlet &amp; Violet 151",
                    "Team Magma's Claydol #8 Pokemon Team Magma &amp; Team Aqua",
                ),
                url=right,
            ),
        },
    )

    # The card's own name carries a qualifier PriceCharting drops from the card slug, so
    # the set page's listing is read by number and the fetched page's heading by name.
    pick = graded_quotes.fetch_page(
        card(
            name="Team Magma's Claydol",
            local_id="8",
            set_name="Team Magma vs Team Aqua",
            variant="holofoil",
        ),
        session=session,
        set_slug="pokemon-team-magma-&-team-aqua",
    )

    assert pick.url == right
    assert pick.picked_by == "search"
    assert console in session.calls


def test_a_set_named_differently_is_read_from_its_card_listing():
    from scripts.map_pricecharting_sets import cards_listed, number_key

    html = (
        '<a href="/game/pokemon-mcdonalds-2016/vulpix-1">a</a>'
        '<a href="/game/pokemon-mcdonalds-2016/torchic-2">b</a>'
        '<a href="/game/pokemon-mcdonalds-2016/fennekin-3">c</a>'
        '<a href="/game/pokemon-mcdonalds-2016/magikarp-4">d</a>'
    )
    cards = [
        {"name": "Vulpix", "local_id": "001"},
        {"name": "Torchic", "local_id": "2"},
        {"name": "Fennekin", "local_id": "3"},
    ]
    assert cards_listed(html, "pokemon-mcdonalds-2016", cards)
    # One card of ours that the page does not list means it is not our set.
    assert not cards_listed(
        html, "pokemon-mcdonalds-2016", cards + [{"name": "Pikachu", "local_id": "6"}]
    )
    # A page is read by its own set path, so a link under another set proves nothing.
    assert not cards_listed(html, "pokemon-mcdonalds-2015", cards)
    assert number_key("TG03") == number_key("tg3")


def test_a_quote_never_enters_the_sales_table(conn):
    seed_card(conn)
    graded_quotes.store(
        conn, graded_quotes.to_quotes(card(), PAGE, "https://example.test/p", observed_on="2026-12-10")
    )

    assert conn.execute("SELECT COUNT(*) FROM graded_sale").fetchone()[0] == 0


def test_a_generic_column_gets_no_ladder(conn):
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
    conn.commit()
    graded_quotes.store(
        conn, graded_quotes.to_quotes(card(), PAGE, "https://example.test/p", observed_on="2026-12-10")
    )

    result = queries.grading_comparison(conn, "pokemon:en:sv03.5:199:normal")

    assert result["ladders"] == []
    assert not any("GENERIC" in line for line in result["refusals"])


def test_the_ladder_uses_a_guide_value_only_where_no_sale_exists(conn):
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
    conn.execute(
        """INSERT INTO graded_sale
             (sale_id, dedupe_key, card_key, source_id, grading_company, grade, sold_on,
              price, currency, import_batch, imported_at)
           VALUES ('compsapi:1','k1','pokemon:en:sv03.5:199:normal','compsapi','PSA',9,
                   '2026-11-30',300.0,'USD','test',?)""",
        (NOW,),
    )
    conn.commit()
    graded_quotes.store(
        conn, graded_quotes.to_quotes(card(), PAGE, "https://example.test/p", observed_on="2026-12-10")
    )

    result = queries.grading_comparison(conn, "pokemon:en:sv03.5:199:normal")

    ladder = result["ladders"][0]
    rows = {row["grade"]: row for row in ladder["rows"]}
    assert rows[9.0]["basis"] == "sold"
    assert rows[9.0]["median"] == 300.0
    assert rows[10.0]["basis"] == "guide"
    assert rows[10.0]["median"] == 1077.69
    assert rows[10.0]["sales"] == 0
    assert any("guide value" in line for line in ladder["refusals"])
    # The break-even comes from the sale at 9, never from the guide value at 10.
    assert ladder["break_even_grade"] == 9.0


def test_a_guide_value_cannot_set_a_break_even(conn):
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
    conn.execute(
        """INSERT INTO graded_sale
             (sale_id, dedupe_key, card_key, source_id, grading_company, grade, sold_on,
              price, currency, import_batch, imported_at)
           VALUES ('compsapi:1','k1','pokemon:en:sv03.5:199:normal','compsapi','PSA',9,
                   '2026-11-30',20.0,'USD','test',?)""",
        (NOW,),
    )
    conn.commit()
    graded_quotes.store(
        conn, graded_quotes.to_quotes(card(), PAGE, "https://example.test/p", observed_on="2026-12-10")
    )

    result = queries.grading_comparison(conn, "pokemon:en:sv03.5:199:normal")

    ladder = result["ladders"][0]
    assert ladder["break_even_grade"] is None
    assert any("guide value, not a sale" in line for line in ladder["refusals"])
