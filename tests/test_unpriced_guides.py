"""Pricing the cards that show no price at all from PriceCharting's ungraded value.

The card's own page is read with `graded_quotes.fetch_page`, and the import stores the
Ungraded value only when the page's heading names this card's printing — a plain page for
a reverse holo is the other printing's value and is refused here.
"""

from __future__ import annotations

from scripts import import_set_quotes as importer
from services.workers import graded_quotes

NOW = "2026-12-15T00:00:00Z"


def add_card(conn, key: str, name: str, *, local_id: str = "1", variant: str = "normal") -> str:
    set_id = key.split(":")[2]
    conn.execute(
        """INSERT OR IGNORE INTO card_set (set_id, game_id, lang, name, metadata_source, updated_at)
           VALUES (?,'pokemon','en',?,'tcgdex_meta',?)""",
        (set_id, f"Set {set_id}", NOW),
    )
    conn.execute(
        """INSERT INTO card
             (card_key, game_id, set_id, lang, local_id, name, variant, rarity,
              metadata_source, metadata_confidence, created_at, updated_at)
           VALUES (?,'pokemon',?,?,?,?,?,'Common','tcgdex_meta',1.0,?,?)""",
        (key, set_id, "en", local_id, name, variant, NOW, NOW),
    )
    conn.commit()
    return key


def page(heading: str, ungraded: str = "$12.50") -> str:
    return (
        f"<h1>{heading}</h1>"
        '<table id="full-prices"><tbody>'
        f"<tr><td>Ungraded</td><td>{ungraded}</td></tr>"
        "<tr><td>Grade 9</td><td>$40.00</td></tr>"
        "</tbody></table>"
    )


def test_the_unpriced_list_holds_only_cards_with_no_price_of_any_kind(conn):
    nothing = add_card(conn, "pokemon:en:tst:1:normal", "Mew")
    priced = add_card(conn, "pokemon:en:tst:2:normal", "Mewtwo", local_id="2")
    conn.execute(
        """INSERT INTO card_signal (card_key, product_id, asof, price, computed_at)
           VALUES (?, 'p:1', '2026-12-06', 5.0, ?)""",
        (priced, NOW),
    )
    guided = add_card(conn, "pokemon:en:tst:3:normal", "Pikachu", local_id="3")
    conn.execute(
        """INSERT INTO guide_ungraded
             (card_key, source_id, value, currency, label, observed_on, source_url, read_at)
           VALUES (?, 'pricecharting_web', 2.0, 'USD', 'Pikachu #3', '2026-12-14',
                   'https://www.pricecharting.com/console/x', ?)""",
        (guided, NOW),
    )
    conn.commit()

    keys = [card["card_key"] for card in importer.unpriced_cards(conn)]

    assert keys == [nothing]


def test_a_page_that_names_the_printing_stores_its_ungraded_value(conn, monkeypatch):
    key = add_card(conn, "pokemon:en:tst:1:reverse_holofoil", "Mew", variant="reverse_holofoil")
    monkeypatch.setattr(
        graded_quotes,
        "fetch_page",
        lambda card, **kwargs: graded_quotes.PagePick(
            "https://www.pricecharting.com/game/pokemon-x/mew-reverse-holo-1",
            page("Mew [Reverse Holo] #1 Pokemon Set tst"),
            "search",
        ),
    )

    report = importer.read_unpriced_pages(conn, pause=0)

    assert report["written"] == 1
    row = conn.execute(
        "SELECT value, label FROM guide_ungraded WHERE card_key = ?", (key,)
    ).fetchone()
    assert row["value"] == 12.50
    assert "[Reverse Holo] #1" in row["label"]


def test_a_plain_page_for_a_reverse_holo_is_refused_and_stores_nothing(conn, monkeypatch):
    key = add_card(conn, "pokemon:en:tst:2:reverse_holofoil", "Mew", local_id="2",
                   variant="reverse_holofoil")
    monkeypatch.setattr(
        graded_quotes,
        "fetch_page",
        lambda card, **kwargs: graded_quotes.PagePick(
            "https://www.pricecharting.com/game/pokemon-x/mew-2",
            page("Mew #2 Pokemon Set tst"),
            "search",
        ),
    )

    report = importer.read_unpriced_pages(conn, pause=0)

    assert report["written"] == 0
    assert report["refused"][0]["card_key"] == key
    assert "printing" in report["refused"][0]["reason"]
    assert conn.execute(
        "SELECT COUNT(*) FROM guide_ungraded WHERE card_key = ?", (key,)
    ).fetchone()[0] == 0
    # The card page reads this row, so it can say why the card still shows no price.
    refusal = conn.execute(
        "SELECT reason_kind, detail FROM graded_quote_refusal WHERE card_key = ?", (key,)
    ).fetchone()
    assert refusal["reason_kind"] == "another_card"
    assert "printing" in refusal["detail"]


def test_a_row_naming_another_product_is_not_this_card():
    own = importer.label_names_own_product
    assert own("Watchog [League Promo] #79", "normal") is False
    assert own("Drakloak [Prize Pack] #129", "normal") is False
    assert own("Larvitar [Cosmos Holo] #110", "holofoil") is False
    assert own("Fraxure [Crosshatch Reverse Holo] #87", "reverse_holofoil") is False
    assert own("Watchog #79", "normal") is True
    assert own("Bibarel [Holo] #121", "holofoil") is True
    assert own("Bibarel [Holo] #121", "normal") is False
    assert own("Mew [Reverse Holo] #1", "reverse_holofoil") is True
    assert own("Machamp [1st Edition] #8", "first_edition_holofoil") is True
    assert own("Machamp [1st Edition] #8", "normal") is False
    assert own("Jolteon [Gold Star] #101", "normal") is True


def test_the_set_page_skips_a_league_promo_row_for_the_plain_card():
    card = {"name": "Watchog", "local_id": "79", "variant": "normal"}
    promo = {"number": "79", "marks": set(), "title": "Watchog [League Promo] #79"}
    plain = {"number": "79", "marks": set(), "title": "Watchog #79"}
    assert importer.assign([promo], card) is None
    assert importer.assign([promo, plain], card) is plain


def test_a_guide_value_from_another_product_is_replaced_or_removed(conn, monkeypatch):
    key = add_card(conn, "pokemon:en:tst:5:normal", "Watchog", local_id="5")
    conn.execute(
        """INSERT INTO guide_ungraded
             (card_key, source_id, value, currency, label, observed_on, source_url, read_at)
           VALUES (?, 'pricecharting_web', 1.95, 'USD', 'Watchog [League Promo] #5',
                   '2026-12-14', 'https://www.pricecharting.com/console/x', ?)""",
        (key, NOW),
    )
    conn.commit()
    assert [card["card_key"] for card in importer.foreign_guide_cards(conn)] == [key]
    monkeypatch.setattr(
        graded_quotes,
        "fetch_page",
        lambda card, **kwargs: (_ for _ in ()).throw(
            graded_quotes.NoPage("PriceCharting lists 2 cards for Watchog 5", kind="ambiguous")
        ),
    )

    report = importer.read_foreign_guide_pages(conn, pause=0)

    assert report["written"] == 0
    # The league promo's value is gone: the card now shows its refusal, not that value.
    assert conn.execute(
        "SELECT COUNT(*) FROM guide_ungraded WHERE card_key = ?", (key,)
    ).fetchone()[0] == 0
    assert conn.execute(
        "SELECT reason_kind FROM graded_quote_refusal WHERE card_key = ?", (key,)
    ).fetchone()["reason_kind"] == "ambiguous"
