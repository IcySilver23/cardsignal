"""The real-only contract, at the two places it can silently break.

1. A set whose cards cannot be owned (Pokémon TCG Pocket) is refused before its cards
   are fetched — not filtered out of a page later, where a missing rule would let a
   digital card appear with a price beside it.
2. The discovery payload carries the observed 90-print change and print count from
   `card_signal`, and null when a card has no signal. A rail that reads a missing value
   as zero would turn "not measured" into "did not move".
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from packages.common import db
from services.api import main, queries
from services.workers.catalogue import digital_only, import_catalogue

NOW = "2026-12-07T00:00:00Z"


def add_card(
    conn, name: str, *, local_id: str = "001", set_id: str = "sv01", variant: str = "normal"
) -> str:
    conn.execute(
        """INSERT OR IGNORE INTO card_set
             (set_id, game_id, lang, name, metadata_source, updated_at)
           VALUES (?, 'pokemon', 'en', ?, 'tcgdex_meta', ?)""",
        (set_id, f"Set {set_id}", NOW),
    )
    key = f"pokemon:en:{set_id}:{local_id}:{variant}"
    conn.execute(
        """INSERT INTO card
             (card_key, game_id, set_id, lang, local_id, name, variant, rarity,
              image_url, metadata_source, metadata_confidence, created_at, updated_at)
           VALUES (?, 'pokemon', ?, 'en', ?, ?, ?, 'Common', ?, 'tcgdex_meta', 1.0, ?, ?)""",
        (key, set_id, local_id, name, variant, f"https://img/{key}.webp", NOW, NOW),
    )
    conn.commit()
    return key


def add_signal(conn, card_key: str, *, change_90: float | None, prints_90: int | None) -> None:
    conn.execute(
        """INSERT INTO card_signal
             (card_key, product_id, asof, price, change_90, prints_90, computed_at)
           VALUES (?, 'tcgcsv_archive:1:Normal', '2026-12-06', 17.61, ?, ?, ?)""",
        (card_key, change_90, prints_90, NOW),
    )
    conn.commit()


# ── the rule ────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("set_id", ["A1", "A1a", "A2", "A2b", "B1", "B2a"])
def test_a_pocket_set_id_is_digital_only(set_id):
    assert digital_only(set_id)


@pytest.mark.parametrize("set_id", ["sv01", "sv03.5", "base1", "swsh1", "me01", "swshp", "sve"])
def test_a_physical_set_id_is_not_digital_only(set_id):
    assert not digital_only(set_id)


def test_the_series_name_catches_a_set_whose_id_looks_physical():
    """Pokémon TCG Pocket's promo set is 'P-A Promos-A': the id rule misses it, the
    series does not. Either one is enough."""
    assert not digital_only("P-A")
    assert digital_only("P-A", "Pokémon TCG Pocket")
    assert digital_only("P-A", "pokémon tcg pocket")
    assert not digital_only("P-A", "Scarlet & Violet")


def test_an_empty_id_is_not_treated_as_pocket():
    assert not digital_only("")
    assert not digital_only("", None)


# ── the import ──────────────────────────────────────────────────────────────

PHYSICAL = {
    "id": "sv01",
    "name": "Scarlet & Violet",
    "serie": {"id": "sv", "name": "Scarlet & Violet"},
    "releaseDate": "2023-03-31",
    "cardCount": {"total": 258, "official": 198},
    "cards": [{"id": "sv01-001", "localId": "001", "name": "Pineco"}],
}

POCKET = {
    "id": "A1",
    "name": "Genetic Apex",
    "serie": {"id": "tcgp", "name": "Pokémon TCG Pocket"},
    "releaseDate": "2024-10-30",
    "cardCount": {"total": 286, "official": 286},
    "cards": [{"id": "A1-001", "localId": "001", "name": "Bulbasaur"}],
}

# A set whose id passes the id rule but whose series says Pocket: the second check.
SMUGGLED = {
    "id": "P-A",
    "name": "Promos-A",
    "serie": {"id": "tcgp", "name": "Pokémon TCG Pocket"},
    "cardCount": {"total": 2, "official": 2},
    "cards": [{"id": "P-A-001", "localId": "001", "name": "Pikachu"}],
}


class Client:
    def __init__(self, sets: dict[str, dict]) -> None:
        self._sets = sets
        self.detail_calls: list[str] = []
        self.card_calls: list[str] = []

    def sets(self) -> list[dict]:
        return [{"id": key, "name": detail["name"]} for key, detail in self._sets.items()]

    def set_detail(self, set_id: str) -> dict:
        self.detail_calls.append(set_id)
        return self._sets[set_id]

    def card(self, card_id: str) -> dict:
        self.card_calls.append(card_id)
        doc = dict(next(d for d in self._sets.values() if d["id"] == card_id.split("-")[0]))
        doc["id"] = card_id
        doc["localId"] = card_id.split("-")[-1]
        return doc


def test_a_pocket_set_is_never_fetched(conn):
    client = Client({"sv01": PHYSICAL, "A1": POCKET})

    totals = import_catalogue(conn, client=client)

    assert totals["sets_digital_only"] == 1
    assert totals["sets"] == 1
    assert client.detail_calls == ["sv01"], "a Pocket set must not even be fetched"
    assert conn.execute("SELECT COUNT(*) FROM card_set WHERE set_id = 'A1'").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM card WHERE set_id = 'A1'").fetchone()[0] == 0


def test_a_pocket_set_that_slips_the_id_rule_is_refused_after_its_detail(conn):
    client = Client({"sv01": PHYSICAL, "P-A": SMUGGLED})

    totals = import_catalogue(conn, client=client)

    assert totals["sets_digital_only"] == 1
    assert client.detail_calls == ["sv01", "P-A"], "the detail is what reveals the series"
    assert client.card_calls == ["sv01-001"], "its cards must never be fetched"
    assert conn.execute("SELECT COUNT(*) FROM card_set WHERE set_id = 'P-A'").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM catalogue_fetch WHERE set_id = 'P-A'").fetchone()[0] == 0


def test_the_physical_sets_around_it_still_import(conn):
    client = Client({"sv01": PHYSICAL, "A1": POCKET, "P-A": SMUGGLED})

    totals = import_catalogue(conn, client=client)

    assert totals["sets"] == 1
    assert totals["cards"] == 1
    assert conn.execute("SELECT COUNT(*) FROM card WHERE set_id = 'sv01'").fetchone()[0] == 1


# ── the payload ─────────────────────────────────────────────────────────────


def test_the_showcase_carries_the_ninety_print_change_and_its_print_count(conn):
    key = add_card(conn, "Pineco", local_id="001")
    add_card(conn, "Pineco ex", local_id="002")
    add_card(conn, "Pineco V", local_id="003")
    add_signal(conn, key, change_90=31.8, prints_90=91)

    rows = queries.showcase_cards(conn, limit=10)

    assert len(rows) == 1
    row = rows[0]
    assert row["card_key"] == key
    assert row["change_90"] == 31.8
    assert row["prints_90"] == 91


def test_a_card_without_a_signal_reports_null_rather_than_zero(conn):
    """'Not measured' and 'did not move' are different claims; only one is honest."""
    add_card(conn, "Pineco", local_id="001")
    add_card(conn, "Pineco ex", local_id="002")
    add_card(conn, "Pineco V", local_id="003")

    row = queries.showcase_cards(conn, limit=10)[0]

    assert row["change_90"] is None
    assert row["prints_90"] is None
    assert row["observed_price"] is None, "an unmapped card has no price, not one"


def test_the_card_page_returns_the_signal_fields_and_no_invented_ones(conn):
    key = add_card(conn, "Pineco")
    add_signal(conn, key, change_90=-12.4, prints_90=44)

    card = queries.card_detail(conn, key)

    assert card["change_90"] == -12.4
    assert card["prints_90"] == 44
    # No priced printing: no headline, no indicator panel, and nothing else invented.
    assert card["observed_price"] is None
    assert card["signals"] is None


def test_an_unknown_card_is_still_a_404_not_an_empty_payload(conn):
    assert queries.card_detail(conn, "pokemon:en:sv01:999:normal") is None


# ── the shipped payload ─────────────────────────────────────────────────────


@pytest.fixture()
def api(conn):
    """The real app reading the test database, as the frontend reads it."""
    path = conn.execute("PRAGMA database_list").fetchone()["file"]

    def test_connection():
        request_conn = db.connect(path, readonly=True)
        try:
            yield request_conn
        finally:
            request_conn.close()

    main.app.dependency_overrides[main.get_conn] = test_connection
    with TestClient(main.app) as client:
        yield client
    main.app.dependency_overrides.clear()


def test_the_showcase_endpoint_ships_the_signal_fields(conn, api):
    """The frontend ranks rails on these two keys, so they have to leave the API."""
    key = add_card(conn, "Pineco", local_id="001")
    add_card(conn, "Pineco ex", local_id="002")
    add_card(conn, "Pineco V", local_id="003")
    add_signal(conn, key, change_90=31.8, prints_90=91)

    body = api.get("/api/v1/cards/showcase?limit=10").json()

    assert len(body["results"]) == 1
    row = body["results"][0]
    assert row["change_90"] == 31.8
    assert row["prints_90"] == 91
    assert row["observed_price"] is None
    # The fields a model used to fill are gone, not nulled-but-shipped.
    for invented in ("score", "risk", "confidence", "mentions", "graded10", "forecast"):
        assert invented not in row


def test_the_card_endpoint_ships_the_signal_fields_and_an_honest_absence(conn, api):
    key = add_card(conn, "Pineco")
    add_signal(conn, key, change_90=-12.4, prints_90=44)

    body = api.get(f"/api/v1/cards/{key}").json()

    assert body["change_90"] == -12.4
    assert body["prints_90"] == 44
    assert body["observed_price"] is None
    assert body["signals"] is None


def test_the_catalogue_pages_through_every_card(conn):
    """'Every card' has to be reachable by walking the pages, not just claimed."""
    keys = [add_card(conn, f"Card {i}", local_id=f"{i:03d}") for i in range(5)]
    add_signal(conn, keys[0], change_90=12.0, prints_90=50)

    seen: list[str] = []
    offset = 0
    while True:
        page = queries.catalogue_page(conn, offset=offset, limit=2, order="name")["results"]
        if not page:
            break
        seen.extend(row["card_key"] for row in page)
        offset += len(page)

    assert sorted(seen) == sorted(keys)
    assert len(seen) == len(set(seen)), "a card must appear on exactly one page"


def test_the_filter_counts_agree_with_the_filtered_list(conn):
    """Two code paths, one number: if they drifted, a tile would open a page of another size."""
    keys = [add_card(conn, f"Card {i}", local_id=f"{i:03d}") for i in range(4)]
    add_signal(conn, keys[0], change_90=12.0, prints_90=50)   # priced, $17.61, up
    add_signal(conn, keys[1], change_90=-9.0, prints_90=50)   # priced, $17.61, down

    counts = queries.catalogue_summary(conn)

    assert counts["all"] == 4
    assert counts["priced"] == 2
    for name, expected in counts.items():
        page = queries.catalogue_page(conn, limit=100, filter=name)
        assert page["total"] == expected, name
        assert len(page["results"]) == expected, name
    assert counts["unpriced"] == 2
    assert counts["up"] == 1
    assert counts["down"] == 1


def test_an_unknown_filter_falls_back_and_says_which_one_ran(conn):
    """A stale link must not 500 or silently return nothing."""
    add_card(conn, "Pineco")

    page = queries.catalogue_page(conn, filter="nonsense", order="sideways")

    assert (page["filter"], page["order"]) == ("all", "change")
    assert page["total"] == 1


def test_the_catalogue_endpoint_pages_filters_and_counts(conn, api):
    keys = [add_card(conn, f"Card {i}", local_id=f"{i:03d}") for i in range(3)]
    add_signal(conn, keys[0], change_90=12.0, prints_90=50)

    first = api.get("/api/v1/cards?limit=2&offset=0").json()
    assert (first["total"], first["counts"]["all"], first["returned"]) == (3, 3, 2)
    assert first["counts"]["priced"] == 1
    by_key = {row["card_key"] for row in first["results"]}
    assert keys[0] in by_key, "the priced card sorts first on a 90-print sort"

    second = api.get("/api/v1/cards?limit=2&offset=2").json()
    assert len({row["card_key"] for row in second["results"]} & by_key) == 0

    priced = api.get("/api/v1/cards?filter=priced").json()
    assert priced["total"] == 1
    assert priced["results"][0]["observed_price"] == 17.61
    assert priced["results"][0]["change_90"] == 12.0

    unpriced = api.get("/api/v1/cards?filter=unpriced").json()
    assert unpriced["total"] == 2
    assert all(row["observed_price"] is None for row in unpriced["results"])


def test_a_pocket_set_cannot_be_reached_through_the_catalogue_api(conn, api):
    """Belt and braces: no set the API lists is digital-only."""
    add_card(conn, "Pineco")

    cover = api.get("/api/v1/system/coverage").json()

    assert cover["sets"] == 1


# ── which price a card shows ────────────────────────────────────────────────


def add_usd_product(conn, card_key: str, external_id: str = "9001") -> str:
    product_id = f"tcgcsv_archive:{external_id}:Normal"
    conn.execute(
        """INSERT INTO market_product
             (product_id, source_id, external_id, card_key, mapping_status, product_type,
              printing, mapping_confidence, first_seen_at, last_seen_at)
           VALUES (?, 'tcgcsv_archive', ?, ?, 'mapped', 'raw', 'Normal', 1.0, ?, ?)""",
        (product_id, external_id, card_key, NOW, NOW),
    )
    return product_id


def add_eur_product(conn, card_key: str, external_id: str, printing: str | None = None) -> str:
    product_id = f"cardmarket_files:{external_id}:{printing or 'default'}"
    conn.execute(
        """INSERT INTO market_product
             (product_id, source_id, external_id, card_key, mapping_status, product_type,
              printing, mapping_method, mapping_confidence, first_seen_at, last_seen_at)
           VALUES (?, 'cardmarket_files', ?, ?, 'mapped', 'raw', ?, 'id', 1.0, ?, ?)""",
        (product_id, external_id, card_key, printing, NOW, NOW),
    )
    return product_id


def add_bar(
    conn,
    product_id: str,
    day: str,
    *,
    currency: str,
    market: float | None = None,
    trend: float | None = None,
    low: float | None = None,
) -> None:
    conn.execute(
        """INSERT INTO daily_bar
             (product_id, bar_date, agg_market, agg_low, agg_trend, currency,
              n_observations, staleness_days, is_interpolated, bar_source)
           VALUES (?, ?, ?, ?, ?, ?, 1, 0, 0, 'derived')""",
        (product_id, day, market, low, trend, currency),
    )


def test_the_price_bands_count_the_price_each_row_shows_and_keep_eur_out(conn):
    """A guide-priced card is in the band of its guide value; a EUR card is in no band."""
    guide = add_card(conn, "Umbreon", local_id="017")
    conn.execute(
        """INSERT INTO guide_ungraded
             (card_key, source_id, value, currency, label, observed_on, source_url, read_at)
           VALUES (?, 'pricecharting_web', 7088.13, 'USD', 'Umbreon [Gold Star] #17',
                   '2026-12-15', 'https://www.pricecharting.com/console/pokemon-promo', ?)""",
        (guide, NOW),
    )
    usd = add_card(conn, "Pineco", local_id="018")
    add_signal(conn, usd, change_90=1.0, prints_90=10)   # $17.61, under $25
    eur = add_card(conn, "Euro", local_id="019")
    add_bar(
        conn, add_eur_product(conn, eur, "501"), "2026-12-08",
        currency="EUR", market=500.0,
    )
    conn.commit()

    counts = queries.catalogue_summary(conn)

    assert counts["priced_guide"] == 1
    assert counts["priced_eur"] == 1
    assert counts["over100"] == 1
    assert counts["under25"] == 1
    assert counts["under100"] == 1
    assert counts["unpriced"] == 0
    page = queries.catalogue_page(conn, limit=10, filter="over100")
    assert page["total"] == 1
    assert [row["card_key"] for row in page["results"]] == [guide]
    assert page["results"][0]["observed_price"] == 7088.13
    assert page["results"][0]["observed_measure"] == "guide"


def test_a_card_shows_usd_before_a_eur_average_before_a_eur_trend(conn):
    """The order is the rule: USD, then Cardmarket's average, then its trend.

    USD is the site's own currency and every change figure comes from USD bars, so it
    wins outright. Cardmarket's average is the same measure in EUR. Its trend is the
    last resort, used only when no printing of the card has an average, and
    `observed_measure` says which one it was so no page can call a trend an average.
    """
    both = add_card(conn, "Both", local_id="001")
    average = add_card(conn, "Average", local_id="002")
    trend = add_card(conn, "Trend", local_id="003")

    # All three kinds on one card: the USD value must win.
    add_bar(conn, add_usd_product(conn, both), "2026-12-07", currency="USD", market=10.0)
    add_bar(
        conn, add_eur_product(conn, both, "101"), "2026-12-08",
        currency="EUR", market=20.0, trend=25.0,
    )

    # An average and a trend on the same card: the average wins, even against a newer
    # trend on another printing.
    add_bar(
        conn, add_eur_product(conn, average, "102"), "2026-12-07",
        currency="EUR", market=20.0, trend=25.0,
    )
    add_bar(
        conn, add_eur_product(conn, average, "103", "holofoil"), "2026-12-08",
        currency="EUR", trend=30.0,
    )

    # A trend with no average anywhere: shown, and labelled a trend.
    add_bar(
        conn, add_eur_product(conn, trend, "104"), "2026-12-08",
        currency="EUR", trend=7.0, low=12.0,
    )
    add_signal(conn, both, change_90=1.0, prints_90=10)

    found = queries.headline_prices(conn, [both, average, trend])

    assert (found[both]["observed_price"], found[both]["observed_currency"]) == (10.0, "USD")
    assert found[both]["observed_measure"] == "market"
    assert (found[average]["observed_price"], found[average]["observed_currency"]) == (20.0, "EUR")
    assert found[average]["observed_measure"] == "average"
    assert (found[trend]["observed_price"], found[trend]["observed_currency"]) == (7.0, "EUR")
    assert found[trend]["observed_measure"] == "trend"
    # A trend carries no change figure: 30 prints of it are not 30 prints of a price.
    assert found[trend]["observed_change30"] is None

    # The counts keep the three apart, and a trend is not folded into the USD total.
    counts = queries.catalogue_summary(conn)
    assert (counts["priced"], counts["priced_eur"], counts["priced_eur_trend"], counts["unpriced"]) == (
        1, 2, 1, 0,
    )
    page = queries.catalogue_page(conn, limit=10, filter="priced_eur_trend")
    assert [row["card_key"] for row in page["results"]] == [trend]
    assert (page["results"][0]["observed_currency"], page["results"][0]["observed_measure"]) == (
        "EUR", "trend",
    )


def test_a_row_reads_only_the_price_basis_of_its_own_printing(conn):
    """Cardmarket keeps a plain price and a holo price in different columns.

    A holofoil row that quoted the plain average would show the price of another
    printing; so would a plain row that quoted the holo price. Reverse holofoil has no
    column of its own, so it has no Cardmarket price. The one exception is a holo-only
    card: it sells as one print, and the plain columns are its price.
    """
    plain = add_card(conn, "Plain", local_id="001")
    holo = add_card(conn, "Holo", local_id="002", variant="holofoil")
    reverse = add_card(conn, "Reverse", local_id="003", variant="reverse_holofoil")
    lone_holo = add_card(conn, "Lone holo", local_id="004", variant="holofoil")

    for key, external in ((plain, "301"), (holo, "302"), (reverse, "303")):
        add_bar(conn, add_eur_product(conn, key, external), "2026-12-08",
                currency="EUR", market=20.0)
        add_bar(conn, add_eur_product(conn, key, external, "holofoil"), "2026-12-08",
                currency="EUR", market=7.0)
    # No holo product at all: the plain columns are the only price this card has.
    add_bar(conn, add_eur_product(conn, lone_holo, "304"), "2026-12-08",
            currency="EUR", market=20.0)

    found = queries.headline_prices(conn, [plain, holo, reverse, lone_holo])

    assert found[plain]["observed_price"] == 20.0
    assert found[plain]["observed_measure"] == "average"
    assert found[holo]["observed_price"] == 7.0, "a holofoil row must not quote the plain print"
    assert found[holo]["observed_measure"] == "average"
    assert reverse not in found, "no Cardmarket column prices a reverse print"
    assert found[lone_holo]["observed_price"] == 20.0, "a holo-only card reads the plain columns"

    # The counts use the same rule, so they agree with what the rows show.
    counts = queries.catalogue_summary(conn)
    assert (counts["all"], counts["priced_eur"], counts["unpriced"]) == (4, 3, 1)


def test_the_eur_catalogue_sorts_by_the_price_it_shows(conn):
    """A change figure is a USD number, so the EUR-only filters have none. Sorting them
    by change would tie every row on an em dash; they are ordered by the EUR price
    instead, highest first, and a card with no EUR price goes last rather than out."""
    cheap = add_card(conn, "Cheap", local_id="001")
    dear = add_card(conn, "Dear", local_id="002")
    none = add_card(conn, "None", local_id="003")
    add_bar(conn, add_eur_product(conn, cheap, "201"), "2026-12-08", currency="EUR", market=2.0)
    add_bar(conn, add_eur_product(conn, dear, "202"), "2026-12-08", currency="EUR", market=40.0)

    page = queries.catalogue_page(conn, limit=2, filter="priced_eur", order="change")

    # The default sort of this filter is the one that can work, and it says so.
    assert page["order"] == "eur"
    assert page["total"] == 2
    assert [row["card_key"] for row in page["results"]] == [dear, cheap]
    assert (page["results"][0]["observed_price"], page["results"][0]["observed_currency"]) == (
        40.0, "EUR",
    )

    # The Price sort uses the price these rows show, not the USD price they do not
    # have; a sort on the wrong column would leave them in card-key order.
    by_price = queries.catalogue_page(conn, limit=10, filter="priced_eur", order="price")
    assert by_price["order"] == "eur"
    assert [row["card_key"] for row in by_price["results"]] == [dear, cheap]

    # Over the whole catalogue the card without a EUR price comes after, not out.
    whole = queries.catalogue_page(conn, limit=10, order="eur")
    assert [row["card_key"] for row in whole["results"]] == [dear, cheap, none]
    assert whole["returned"] == 3
