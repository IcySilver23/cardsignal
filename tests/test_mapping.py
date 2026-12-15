"""Mapping market products to card rows through the bridge.

The fixtures are built by hand rather than by running the catalogue importer, so
each case states the bridge shape it is about: one id with one row, one id with
two printing rows, and an id whose row contradicts the product's printing.
"""

from __future__ import annotations

import pytest

from packages.common import db
from services.workers.mapping import map_products, printing_overrides, resolve

NOW = "2026-12-07T00:00:00Z"


def add_card(conn, variant: str, *, set_id: str = "sv01", local_id: str = "001") -> str:
    conn.execute(
        """INSERT OR IGNORE INTO card_set
             (set_id, game_id, lang, name, metadata_source, updated_at)
           VALUES (?, 'pokemon', 'en', ?, 'tcgdex_meta', ?)""",
        (set_id, f"Set {set_id}", NOW),
    )
    key = f"pokemon:en:{set_id}:{local_id}:{variant}"
    conn.execute(
        """INSERT INTO card
             (card_key, game_id, set_id, lang, local_id, name, variant,
              metadata_source, metadata_confidence, created_at, updated_at)
           VALUES (?, 'pokemon', ?, 'en', ?, 'Test card', ?, 'tcgdex_meta', 1.0, ?, ?)""",
        (key, set_id, local_id, variant, NOW, NOW),
    )
    return key


def add_bridge(conn, card_key: str, external_id: str, printing: str | None, *,
               source_id: str = "tcgcsv_live") -> None:
    conn.execute(
        """INSERT INTO card_external_id
             (card_key, source_id, external_id, printing, observed_at)
           VALUES (?,?,?,?,?)""",
        (card_key, source_id, external_id, printing, NOW),
    )


def add_product(conn, external_id: str, printing: str | None, *,
                source_id: str = "tcgcsv_live") -> str:
    return db.product_upsert(
        conn, source_id=source_id, external_id=external_id, printing=printing
    )


def product_row(conn, product_id: str):
    return conn.execute(
        "SELECT * FROM market_product WHERE product_id=?", (product_id,)
    ).fetchone()


def modern_pair(conn) -> tuple[str, str]:
    """One card with a normal and a reverse row, both sharing product id 487828."""
    normal = add_card(conn, "normal")
    reverse = add_card(conn, "reverse_holofoil")
    add_bridge(conn, normal, "487828", "normal")
    add_bridge(conn, reverse, "487828", "reverse-holofoil")
    return normal, reverse


def test_an_id_with_one_row_is_mapped_outright(conn):
    card = add_card(conn, "normal")
    add_bridge(conn, card, "487828", "normal")
    product = add_product(conn, "487828", "Normal")

    totals = map_products(conn)

    assert totals["mapped"] == 1
    row = product_row(conn, product)
    assert row["card_key"] == card
    assert row["mapping_status"] == "mapped"
    assert row["mapping_method"] == "id"
    assert row["mapping_confidence"] == 1.0


def test_a_shared_id_is_resolved_by_the_product_printing(conn):
    normal, reverse = modern_pair(conn)
    normal_product = add_product(conn, "487828", "Normal")
    reverse_product = add_product(conn, "487828", "Reverse Holofoil")

    map_products(conn)

    # Both rows needed the tiebreak: the id alone names two cards.
    assert product_row(conn, normal_product)["card_key"] == normal
    assert product_row(conn, normal_product)["mapping_method"] == "id+printing"
    assert product_row(conn, reverse_product)["card_key"] == reverse
    assert product_row(conn, reverse_product)["mapping_method"] == "id+printing"
    assert product_row(conn, reverse_product)["mapping_confidence"] == 0.8
    assert product_row(conn, normal_product)["mapping_confidence"] == 0.8


def test_a_shared_id_without_a_printing_stays_unmapped(conn):
    modern_pair(conn)
    product = add_product(conn, "487828", None)

    totals = map_products(conn)

    row = product_row(conn, product)
    assert row["card_key"] is None
    assert row["mapping_status"] == "unmapped"
    assert row["mapping_method"] == "ambiguous"
    assert totals["unmapped"] == 1


def numbered_pair(conn, external_id: str) -> tuple[str, str]:
    """Normal + reverse rows bridged to an id with no printing claim (the name/number
    bridge), as Legendary Treasures RC1's 89382 is."""
    normal = add_card(conn, "normal")
    reverse = add_card(conn, "reverse_holofoil")
    add_bridge(conn, normal, external_id, None)
    add_bridge(conn, reverse, external_id, None)
    return normal, reverse


def test_a_holo_only_card_is_mapped_to_its_plain_row_as_an_override(conn):
    """Legendary Treasures RC1: TCGdex files Snivy RC1 as normal + reverse, while
    TCGplayer's Radiant Collection group sells it as one Holofoil product. The id
    names one card, so the product is that card and the plain row holds it, flagged
    as an override rather than read as the plain printing's own price.
    """
    normal, _reverse = numbered_pair(conn, "89382")
    product = add_product(conn, "89382", "Holofoil")

    totals = map_products(conn)

    row = product_row(conn, product)
    assert row["card_key"] == normal
    assert row["mapping_method"] == "id+printing-override"
    assert row["mapping_confidence"] == 0.6
    assert totals["overrides"] == 1


def test_a_printing_the_bridge_itself_states_is_not_overridden(conn):
    """TCGdex put this id on the normal row, so it already said which printing the
    product is; a Holofoil product here stays a mismatch rather than being moved."""
    normal = add_card(conn, "normal")
    reverse = add_card(conn, "reverse_holofoil")
    add_bridge(conn, normal, "84565", "normal")
    add_bridge(conn, reverse, "84565", "reverse")
    product = add_product(conn, "84565", "Holofoil")

    map_products(conn)

    row = product_row(conn, product)
    assert row["card_key"] is None
    assert row["mapping_method"] == "printing_mismatch"


def test_the_holo_only_fallback_never_picks_between_two_cards(conn):
    """Two different cards sharing the holo id: which one the product is cannot be
    read from its finish, so it stays a mismatch."""
    first = add_card(conn, "normal", local_id="001")
    second = add_card(conn, "normal", local_id="002")
    add_bridge(conn, first, "487828", None)
    add_bridge(conn, second, "487828", None)
    product = add_product(conn, "487828", "Holofoil")

    map_products(conn)

    assert product_row(conn, product)["card_key"] is None
    assert product_row(conn, product)["mapping_method"] == "printing_mismatch"


def test_the_holo_only_fallback_does_not_take_a_reverse_or_first_edition_label(conn):
    """A reverse or 1st-edition product is a different product, not a finish TCGdex
    forgot, so it must not be pulled onto the plain row."""
    normal = add_card(conn, "normal")
    first_edition = add_card(conn, "first_edition_normal")
    for external_id in ("487829", "487830"):
        add_bridge(conn, normal, external_id, None)
        add_bridge(conn, first_edition, external_id, None)
    reverse = add_product(conn, "487829", "Reverse Holofoil")
    first = add_product(conn, "487830", "1st Edition Holofoil")

    map_products(conn)

    for product in (reverse, first):
        row = product_row(conn, product)
        assert row["card_key"] is None
        assert row["mapping_method"] == "printing_mismatch"


def test_an_id_the_bridge_files_under_a_sibling_is_excluded(conn):
    """Legendary Treasures 104 and its Radiant Collection reprint RC18 share one id;
    TCGplayer's number says the product is 104, so RC18 must not claim it."""
    main = add_card(conn, "normal", set_id="bw11", local_id="104")
    reprint = add_card(conn, "normal", set_id="bw11", local_id="RC18")
    add_bridge(conn, main, "87478", "normal")
    add_bridge(conn, reprint, "87478", "normal")
    conn.execute(
        """INSERT INTO bridge_exclusion
             (source_id, external_id, card_key, rule, evidence, decided_at)
           VALUES ('tcgcsv_live','87478',?,'number','104/113',?)""",
        (reprint, NOW),
    )
    product = add_product(conn, "87478", "Normal")

    map_products(conn)

    row = product_row(conn, product)
    assert row["card_key"] == main
    assert row["mapping_method"] == "id"


def test_a_first_edition_product_never_maps_onto_the_plain_row(conn):
    """Base Set Charizard: TCGdex gives one holo id, but the products differ."""
    card = add_card(conn, "holofoil", set_id="base1", local_id="4")
    add_bridge(conn, card, "42382", "holo")
    unlimited = add_product(conn, "42382", "Unlimited Holofoil")
    first_edition = add_product(conn, "42382", "1st Edition Holofoil")

    map_products(conn)

    assert product_row(conn, unlimited)["card_key"] == card
    assert product_row(conn, first_edition)["card_key"] is None
    assert product_row(conn, first_edition)["mapping_method"] == "printing_conflict"


def test_an_archive_product_resolves_through_the_live_bridge(conn):
    card = add_card(conn, "normal")
    add_bridge(conn, card, "487828", "normal")  # bridge rows live under tcgcsv_live
    product = add_product(conn, "487828", "Normal", source_id="tcgcsv_archive")

    map_products(conn)

    row = product_row(conn, product)
    assert row["card_key"] == card
    assert row["mapping_status"] == "mapped"


def test_a_product_whose_id_is_unknown_stays_unmapped(conn):
    add_card(conn, "normal")
    product = add_product(conn, "999999", "Normal")

    map_products(conn)

    row = product_row(conn, product)
    assert row["card_key"] is None
    assert row["mapping_method"] == "no_id_match"


def test_a_human_decision_is_not_overwritten(conn):
    normal = add_card(conn, "normal")
    other = add_card(conn, "reverse_holofoil")
    add_bridge(conn, normal, "487828", "normal")
    product = add_product(conn, "487828", "Normal")
    conn.execute(
        "UPDATE market_product SET mapping_status='manual', card_key=?, "
        "mapping_method='manual' WHERE product_id=?",
        (other, product),
    )

    map_products(conn)

    row = product_row(conn, product)
    assert row["mapping_status"] == "manual"
    assert row["card_key"] == other


@pytest.mark.parametrize(
    ("label", "variant", "expected"),
    [
        # A pattern foil: TCGdex files it under `reverse`, TCGplayer labels it Holofoil.
        ("Holofoil", "reverse_holofoil", True),
        ("Holo", "normal", True),
        ("Reverse Holofoil", "reverse_holofoil", False),
        ("Holofoil", "holofoil", False),
        ("Unlimited Holofoil", "holofoil", False),
        ("Normal", "normal", False),
        (None, "normal", False),
        # A finish the schema does not model is not an opinion about the row.
        ("Lenticular", "other", False),
        ("Holofoil", "other", False),
    ],
)
def test_a_printing_override_is_a_finish_disagreement(label, variant, expected):
    assert printing_overrides(label, variant) is expected


def test_a_pattern_foil_is_mapped_with_its_printing_marked_as_an_override(conn):
    """Prismatic Evolutions Eevee: the pok\u00e9ball reverse is TCGplayer product 610590,
    labelled Holofoil there and filed under `reverse` by TCGdex."""
    reverse = add_card(conn, "reverse_holofoil")
    add_bridge(conn, reverse, "610590", "reverse")
    product = add_product(conn, "610590", "Holofoil")

    totals = map_products(conn)

    row = product_row(conn, product)
    assert row["card_key"] == reverse  # the id names this card: it stays mapped
    assert row["mapping_method"] == "id+printing-override"
    assert row["mapping_confidence"] == 0.6
    assert totals["overrides"] == 1

    issue = conn.execute(
        "SELECT detail FROM data_quality_issue WHERE kind='printing_override'"
    ).fetchone()
    assert issue is not None and "1 product" in issue["detail"]


def test_a_matching_printing_is_not_an_override(conn):
    reverse = add_card(conn, "reverse_holofoil")
    add_bridge(conn, reverse, "610429", "reverse")
    product = add_product(conn, "610429", "Reverse Holofoil")

    totals = map_products(conn)

    assert product_row(conn, product)["mapping_method"] == "id"
    assert totals["overrides"] == 0
    assert conn.execute(
        "SELECT COUNT(*) FROM data_quality_issue WHERE kind='printing_override'"
    ).fetchone()[0] == 0


def test_a_second_run_writes_nothing(conn):
    card = add_card(conn, "normal")
    add_bridge(conn, card, "487828", "normal")
    add_product(conn, "487828", "Normal")

    first = map_products(conn)
    second = map_products(conn)

    assert first["updated"] == 1
    assert second["updated"] == 0
    assert second["mapped"] == 1


def test_a_dry_run_counts_without_writing(conn):
    card = add_card(conn, "normal")
    add_bridge(conn, card, "487828", "normal")
    product = add_product(conn, "487828", "Normal")

    totals = map_products(conn, dry_run=True)

    assert totals["mapped"] == 1
    assert totals["updated"] == 0
    row = product_row(conn, product)
    assert row["card_key"] is None
    assert row["mapping_status"] == "unmapped"


@pytest.mark.parametrize(
    ("candidates", "printing", "expected"),
    [
        ({}, "Normal", (None, "no_id_match", 0.0)),
        ({"k:normal": "normal"}, None, ("k:normal", "mapped_id", 1.0)),
        ({"k:normal": "normal"}, "Reverse Holofoil", (None, "printing_conflict", 0.0)),
        ({"k:normal": "normal"}, "1st Edition", (None, "printing_conflict", 0.0)),
        ({"k:normal": "normal", "k:reverse": "reverse_holofoil"}, None,
         (None, "ambiguous", 0.0)),
        ({"k:normal": "normal", "k:reverse": "reverse_holofoil"}, "Reverse Holofoil",
         ("k:reverse", "mapped_by_printing", 0.8)),
    ],
)
def test_the_resolution_rule(candidates, printing, expected):
    assert resolve(candidates, printing) == expected
