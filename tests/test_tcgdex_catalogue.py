"""TCGdex catalogue: parsing, variant mapping, import idempotency and coverage.

The fixtures are trimmed copies of real payloads (api.tcgdex.net v2.49.0, fetched
2026-12-07): a modern Scarlet & Violet common, a Base Set holo, and a card whose
`variants` flags are all false. They are embedded rather than downloaded so the
suite never touches the network.
"""

from __future__ import annotations

import sqlite3

import pytest

from packages.adapters.tcgdex import (
    CardEntry,
    card_key,
    collect_externals,
    parse_card,
    parse_set,
    printing_conflicts,
    variant_for_printing,
    variants_for,
)
from packages.common import db
from services.workers.catalogue import coverage, import_catalogue
from tests.conftest import count

SET_DETAIL = {
    "id": "sv01",
    "name": "Scarlet & Violet",
    "abbreviation": {"official": "SVI"},
    "releaseDate": "2023-03-31",
    "serie": {"id": "sv", "name": "Scarlet & Violet"},
    "cardCount": {"total": 258, "official": 198, "normal": 165, "holo": 93, "reverse": 186},
    "symbol": "https://assets.tcgdex.net/univ/sv/sv01/symbol",
    "logo": "https://assets.tcgdex.net/en/sv/sv01/logo",
    "cards": [
        {"id": "sv01-001", "localId": "001", "name": "Pineco",
         "image": "https://assets.tcgdex.net/en/sv/sv01/001"},
    ],
}

BASE1_DETAIL = {
    "id": "base1",
    "name": "Base Set",
    "abbreviation": {"official": "BS"},
    "releaseDate": "1999-01-09",
    "serie": {"id": "base", "name": "Base"},
    "cardCount": {"total": 102, "official": 102},
    "cards": [
        {"id": "base1-4", "localId": "4", "name": "Charizard",
         "image": "https://assets.tcgdex.net/en/base/base1/4"},
    ],
}

SVE_DETAIL = {
    "id": "sve",
    "name": "Scarlet & Violet Energies",
    "releaseDate": "2023-03-31",
    "cardCount": {"total": 9, "official": 9},
    "cards": [
        {"id": "sve-001", "localId": "001", "name": "Grass Energy",
         "image": "https://assets.tcgdex.net/en/sve/sve/001"},
    ],
}

SETS = {"sv01": SET_DETAIL, "base1": BASE1_DETAIL, "sve": SVE_DETAIL}

MODERN_CARD = {
    "id": "sv01-001",
    "localId": "001",
    "name": "Pineco",
    "category": "Pokemon",
    "rarity": "Common",
    "illustrator": "Shigenori Negishi",
    "stage": "Basic",
    "dexId": [204],
    "regulationMark": "G",
    "variants": {"firstEdition": False, "holo": False, "normal": True, "reverse": True,
                 "wPromo": False},
    "variants_detailed": [
        {"type": "normal", "size": "standard", "variantId": "endfynwn4n10gzq"},
        {"type": "reverse", "size": "standard", "variantId": "cm4kqul3x1bwlz1f"},
    ],
    "set": {"id": "sv01", "name": "Scarlet & Violet",
            "cardCount": {"official": 198, "total": 258}},
    "thirdParty": {"cardmarket": 702298, "tcgplayer": 487828},
    "pricing": {
        "cardmarket": {"updated": "2026-12-06T15:42:06.707Z", "unit": "EUR",
                       "idProduct": 702298, "avg": 0.04},
        "tcgplayer": {"unit": "USD", "updated": "2026-12-06T15:42:20.733Z",
                      "normal": {"productId": 487828, "marketPrice": 0.11},
                      "reverse-holofoil": {"productId": 487828, "marketPrice": 0.24}},
    },
    "image": "https://assets.tcgdex.net/en/sv/sv01/001",
}

VINTAGE_CARD = {
    "id": "base1-4",
    "localId": "4",
    "name": "Charizard",
    "category": "Pokemon",
    "rarity": "Rare",
    "illustrator": "Mitsuhiro Arita",
    "stage": "Stage2",
    "variants": {"firstEdition": True, "holo": True, "normal": False, "reverse": False,
                 "wPromo": False},
    "variants_detailed": [
        {"type": "holo", "subtype": "unlimited", "size": "standard",
         "thirdParty": {"cardmarket": 273699, "tcgplayer": 42382}},
        {"type": "holo", "subtype": "shadowless", "stamp": ["1st-edition"], "size": "standard",
         "thirdParty": {"cardmarket": 660227, "tcgplayer": 106996}},
    ],
    "set": {"id": "base1", "name": "Base Set"},
    "pricing": {
        "tcgplayer": {"unit": "USD", "updated": "2026-12-06T15:42:07.354Z",
                      "holofoil": {"productId": 42382, "marketPrice": 961.06}},
    },
    "image": "https://assets.tcgdex.net/en/base/base1/4",
}

FLAGLESS_CARD = {
    "id": "sve-001",
    "localId": "001",
    "name": "Grass Energy",
    "category": "Energy",
    "variants": {"firstEdition": False, "holo": False, "normal": False, "reverse": False,
                 "wPromo": False},
    "set": {"id": "sve", "name": "Scarlet & Violet Energies"},
    "image": "https://assets.tcgdex.net/en/sve/sve/001",
}


class FakeClient:
    """The three calls the importer makes, recorded so resume can be asserted."""

    def __init__(self) -> None:
        self.set_detail_calls: list[str] = []
        self.card_calls: list[str] = []
        self.fail_cards: set[str] = set()

    def sets(self) -> list[dict]:
        return [{"id": key, "name": detail["name"]} for key, detail in SETS.items()]

    def set_detail(self, set_id: str) -> dict:
        self.set_detail_calls.append(set_id)
        return SETS[set_id]

    def card(self, card_id: str) -> dict:
        self.card_calls.append(card_id)
        if card_id in self.fail_cards:
            raise RuntimeError("tcgdex: giving up on /en/cards/%s" % card_id)
        return {"sv01-001": MODERN_CARD, "base1-4": VINTAGE_CARD, "sve-001": FLAGLESS_CARD}[card_id]


def test_a_set_detail_yields_abbreviation_counts_and_card_briefs():
    row = parse_set(SET_DETAIL)

    assert row.set_id == "sv01"
    assert row.abbreviation == "SVI"
    assert row.series == "Scarlet & Violet"
    assert row.release_date == "2023-03-31"
    assert (row.printed_total, row.total) == (198, 258)
    assert [card.card_id for card in row.cards] == ["sv01-001"]


def test_a_modern_card_becomes_normal_and_reverse_variants():
    entry = parse_card(MODERN_CARD)

    assert [row.variant for row in entry.cards] == ["normal", "reverse_holofoil"]
    assert entry.cards[0].card_key == "pokemon:en:sv01:001:normal"
    assert entry.cards[0].name == "Pineco"
    assert entry.cards[0].rarity == "Common"
    assert entry.cards[0].illustrator == "Shigenori Negishi"
    assert entry.cards[0].supertype == "Pokemon"
    assert entry.cards[0].subtypes == "Basic"
    assert entry.cards[0].pokedex == "204"
    assert entry.cards[0].regulation_mark == "G"
    assert entry.cards[0].image_url.endswith("/001/low.webp")
    assert entry.cards[0].image_url_large.endswith("/001/high.webp")


def test_a_first_edition_holo_card_gets_both_printing_rows():
    """Base Set Charizard was sold 1st edition and unlimited: two TCGplayer products."""
    entry = parse_card(VINTAGE_CARD)

    assert [row.variant for row in entry.cards] == ["holofoil", "first_edition_holofoil"]
    assert entry.cards[1].card_key == "pokemon:en:base1:4:first_edition_holofoil"


def test_a_card_with_no_variant_flags_still_exists():
    entry = parse_card(FLAGLESS_CARD)

    assert [row.variant for row in entry.cards] == ["other"]
    assert variants_for({}) == ("other",)


def test_external_ids_come_from_every_place_the_payload_states_them():
    """thirdParty, pricing.<printing> and variants_detailed are all used, because
    no single one of them covers every printing TCGplayer sells."""
    modern = {(e.source_id, e.external_id, e.card_key, e.printing)
              for e in collect_externals(MODERN_CARD)}
    # The card-level id is the default product, so it belongs on the plain row.
    assert ("tcgcsv_live", "487828", "pokemon:en:sv01:001:normal", "normal") in modern
    assert ("cardmarket_files", "702298", "pokemon:en:sv01:001:normal", "card") in modern

    vintage = {(e.source_id, e.external_id): e.card_key
               for e in collect_externals(VINTAGE_CARD)}
    assert ("tcgcsv_live", "42382") in vintage       # pricing key 'holofoil'
    assert ("tcgcsv_live", "106996") in vintage      # variants_detailed 1st edition
    assert ("cardmarket_files", "660227") in vintage


def test_each_id_is_attached_to_the_row_for_its_own_printing():
    """Base Set Charizard: the 1st-edition product is not the unlimited holo one."""
    rows = {(e.source_id, e.external_id): e.card_key
            for e in collect_externals(VINTAGE_CARD)}

    assert rows[("tcgcsv_live", "42382")] == "pokemon:en:base1:4:holofoil"
    assert rows[("tcgcsv_live", "106996")] == "pokemon:en:base1:4:first_edition_holofoil"
    assert rows[("cardmarket_files", "660227")] == "pokemon:en:base1:4:first_edition_holofoil"
    assert rows[("cardmarket_files", "273699")] == "pokemon:en:base1:4:holofoil"


def test_a_printing_label_resolves_by_finish_and_edition():
    modern = ("normal", "reverse_holofoil")
    assert variant_for_printing("Reverse Holofoil", modern) == "reverse_holofoil"
    assert variant_for_printing("reverse-holofoil", modern) == "reverse_holofoil"
    assert variant_for_printing("Normal", modern) == "normal"

    vintage = ("holofoil", "first_edition_holofoil")
    assert variant_for_printing("1st Edition Holofoil", vintage) == "first_edition_holofoil"
    assert variant_for_printing("Unlimited Holofoil", vintage) == "holofoil"
    assert variant_for_printing("holo/unlimited", vintage) == "holofoil"

    # A finish this card does not have is not a guess the bridge is allowed to make.
    assert variant_for_printing("Holofoil", modern) is None
    assert variant_for_printing("1st Edition", ("normal", "first_edition_normal")) == (
        "first_edition_normal"
    )
    # A generic card-level label is not a printing: the caller places it.
    assert variant_for_printing("card", modern) is None
    assert variant_for_printing(None, modern) is None


def test_a_printing_contradicts_a_row_only_for_reverse_and_first_edition():
    assert printing_conflicts("Reverse Holofoil", "normal")
    assert printing_conflicts("1st Edition Holofoil", "holofoil")
    assert not printing_conflicts("Unlimited Holofoil", "holofoil")
    assert not printing_conflicts("Normal", "normal")
    assert not printing_conflicts("Holofoil", "holofoil")


def test_an_id_stated_for_two_printings_lands_on_both_them():
    """TCGdex lists one TCGplayer productId under both normal and reverse-holofoil,
    so the bridge records both printings instead of collapsing them onto the first."""
    doc = {k: v for k, v in MODERN_CARD.items() if k != "thirdParty"}

    rows = {(e.source_id, e.external_id, e.printing): e.card_key
            for e in collect_externals(doc)}

    assert rows[("tcgcsv_live", "487828", "normal")] == "pokemon:en:sv01:001:normal"
    assert rows[("tcgcsv_live", "487828", "reverse-holofoil")] == (
        "pokemon:en:sv01:001:reverse_holofoil"
    )
    # Cardmarket's single per-card product is a default, not a printing claim.
    assert rows[("cardmarket_files", "702298", "card")] == "pokemon:en:sv01:001:normal"


def test_an_id_whose_finish_the_card_lacks_is_left_out_of_the_bridge():
    doc = {k: v for k, v in MODERN_CARD.items() if k != "thirdParty"}
    doc["variants"] = {"holo": True}  # holo-only card, but the payload prices normal

    externals = collect_externals(doc)

    assert [e.card_key for e in externals if e.source_id == "tcgcsv_live"] == [None]


def test_the_import_writes_sets_cards_variants_and_ids(conn):
    client = FakeClient()

    totals = import_catalogue(conn, client=client)

    assert totals["sets"] == 3
    assert totals["cards"] == 3
    # 2 modern variants + 2 vintage printings + 1 flagless card
    assert totals["card_rows"] == 5
    assert totals["failed"] == 0
    assert count(conn, "SELECT COUNT(*) FROM card_set WHERE abbreviation='SVI'") == 1
    assert count(conn, "SELECT COUNT(*) FROM card") == 5
    # One row per (id, card row): 3 for the modern card (its one TCGplayer product
    # is stated for both normal and reverse), 4 for the vintage one.
    assert count(conn, "SELECT COUNT(*) FROM card_external_id") == 7
    assert totals["ids_shared"] == 1
    assert totals["ids_unplaced"] == 0
    # Nothing is attached to a variant row that is not its own printing.
    assert count(
        conn,
        """SELECT COUNT(*) FROM card_external_id e
             JOIN card c ON c.card_key = e.card_key
            WHERE e.printing = 'reverse-holofoil' AND c.variant <> 'reverse_holofoil'""",
    ) == 0
    assert count(conn, "SELECT COUNT(*) FROM catalogue_fetch WHERE status='ok'") == 3
    # The catalogue never maps market products; that is the next phase.
    assert count(conn, "SELECT COUNT(*) FROM card WHERE metadata_source='tcgdex_meta'") == 5


def test_a_second_import_does_not_duplicate_anything(conn):
    import_catalogue(conn, client=FakeClient())
    before = (
        count(conn, "SELECT COUNT(*) FROM card"),
        count(conn, "SELECT COUNT(*) FROM card_external_id"),
        count(conn, "SELECT COUNT(*) FROM card_set"),
    )

    import_catalogue(conn, client=FakeClient(), refresh=True)

    after = (
        count(conn, "SELECT COUNT(*) FROM card"),
        count(conn, "SELECT COUNT(*) FROM card_external_id"),
        count(conn, "SELECT COUNT(*) FROM card_set"),
    )
    assert before == after == (5, before[1], 3)


def test_a_set_already_imported_ok_is_not_fetched_again(conn):
    client = FakeClient()
    import_catalogue(conn, client=client)
    first_cards = list(client.card_calls)
    first_details = list(client.set_detail_calls)
    assert sorted(first_details) == ["base1", "sv01", "sve"]

    totals = import_catalogue(conn, client=client)

    assert totals["sets_skipped"] == 3
    assert client.card_calls == first_cards, "a finished set must not be re-crawled"
    assert client.set_detail_calls == first_details, (
        "a resumed run must not re-fetch metadata for finished sets either"
    )


def test_a_flaky_set_does_not_kill_the_crawl(conn):
    """One set that 503s through every retry is recorded and skipped; the rest load."""
    client = FakeClient()
    real_detail = client.set_detail

    def flaky(set_id: str) -> dict:
        if set_id == "base1":
            raise RuntimeError("tcgdex: giving up on /en/sets/base1")
        return real_detail(set_id)

    client.set_detail = flaky  # type: ignore[method-assign]

    totals = import_catalogue(conn, client=client)

    assert totals["sets"] == 2
    assert totals["sets_failed"] == 1
    assert totals["card_rows"] == 3  # sv01's two variants + sve's single 'other'
    assert count(
        conn, "SELECT COUNT(*) FROM data_quality_issue WHERE kind='tcgdex_set_failed'"
    ) == 1


def test_the_write_lock_is_released_before_every_card_fetch(conn):
    """No transaction may be open while the importer waits on the network.

    A held write lock is what starved the archive backfill and the daily capture:
    one fetch is ~1s, a 503 retry chain tens of seconds.
    """
    client = FakeClient()
    states: list[bool] = []
    inner = client.card

    def recording_card(card_id: str) -> dict:
        states.append(conn.in_transaction)
        return inner(card_id)

    client.card = recording_card  # type: ignore[method-assign]

    import_catalogue(conn, client=client)

    assert states == [False, False, False], "a write transaction was open during a fetch"


def test_a_failed_card_is_counted_and_the_set_is_marked_partial(conn):
    client = FakeClient()
    client.fail_cards = {"base1-4"}

    totals = import_catalogue(conn, client=client)

    assert totals["failed"] == 1
    assert totals["cards"] == 2
    assert count(conn, "SELECT COUNT(*) FROM catalogue_fetch WHERE status='partial'") == 1
    assert count(conn, "SELECT COUNT(*) FROM data_quality_issue WHERE kind='tcgdex_card_failed'") == 1


def test_coverage_joins_market_products_on_the_bridge_ids(conn, isolated_lake, run_id):
    """The point of the bridge: a market product is 'covered' when its own id is known."""
    db.product_upsert(conn, source_id="tcgcsv_live", external_id="487828",
                      printing=None, source_category="22912")
    db.product_upsert(conn, source_id="tcgcsv_live", external_id="999999",
                      printing=None, source_category="22912")

    import_catalogue(conn, client=FakeClient())
    report = coverage(conn)

    assert report["sets"] == 3
    assert report["cards"] == 3
    assert report["variants"] == {"first_edition_holofoil": 1, "holofoil": 1, "normal": 1,
                                 "other": 1, "reverse_holofoil": 1}
    assert report["market"] == {"tcgcsv_live": {"total": 2, "matched": 1, "bridge": "tcgcsv_live"}}
    assert report["cards_with_tcgplayer_id"] == 2  # Pineco and Charizard, not their variants


def test_archive_products_are_covered_through_the_live_tcgplayer_id_space(conn):
    """The archive mirrors TCGplayer's own product ids, so the live bridge covers it.

    Joining archive rows on their own source_id reported 0.0% coverage of every
    archived product, because no bridge row is ever written under 'tcgcsv_archive'.
    """
    for source_id, external_id in (
        ("tcgcsv_live", "487828"),
        ("tcgcsv_archive", "487828"),
        ("tcgcsv_archive", "999999"),
    ):
        db.product_upsert(conn, source_id=source_id, external_id=external_id,
                          printing=None, source_category="22912")

    import_catalogue(conn, client=FakeClient())
    market = coverage(conn)["market"]

    assert market["tcgcsv_archive"] == {"total": 2, "matched": 1, "bridge": "tcgcsv_live"}
    assert market["tcgcsv_live"] == {"total": 1, "matched": 1, "bridge": "tcgcsv_live"}


class _LockedFirst:
    """A connection whose first `failures` commits raise 'database is locked'."""

    def __init__(self, conn, failures: int) -> None:
        self._conn = conn
        self.failures = failures

    def __getattr__(self, name):
        return getattr(self._conn, name)

    def commit(self):
        if self.failures:
            self.failures -= 1
            raise sqlite3.OperationalError("database is locked")
        return self._conn.commit()


def test_a_locked_database_is_waited_out_instead_of_ending_the_crawl(conn, monkeypatch):
    """A lock must cost a pause, not the run: 2026-12-07 the crawl died on one."""
    sleeps: list[float] = []
    monkeypatch.setattr(db.time, "sleep", lambda seconds: sleeps.append(seconds))

    totals = import_catalogue(_LockedFirst(conn, failures=2), client=FakeClient())

    assert sleeps == [0.5, 1.0], "retries must back off, not spin"
    assert totals["card_rows"] == 5
    assert count(conn, "SELECT COUNT(*) FROM card_external_id") == 7
    assert count(conn, "SELECT COUNT(*) FROM ingestion_run WHERE status='ok'") == 1


def test_retry_locked_gives_up_and_keeps_the_real_error(monkeypatch):
    monkeypatch.setattr(db.time, "sleep", lambda seconds: None)
    calls: list[int] = []

    def always_locked():
        calls.append(1)
        raise sqlite3.OperationalError("database is locked")

    with pytest.raises(sqlite3.OperationalError, match="database is locked"):
        db.retry_locked(always_locked, what="test", attempts=3)

    assert len(calls) == 3


def test_card_keys_are_language_scoped():
    assert card_key("en", "sv01", "001", "normal") == "pokemon:en:sv01:001:normal"
    assert card_key("ja", "sv01", "001", "normal") != card_key("en", "sv01", "001", "normal")


def test_a_card_without_a_name_is_rejected_rather_than_stored(conn):
    broken = dict(MODERN_CARD)
    broken["name"] = "  "

    with pytest.raises(ValueError):
        parse_card(broken)
