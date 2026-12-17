"""Card API queries: search ranking, LIKE escaping, card detail, status counts.

These exercise the query layer directly rather than over HTTP, so the suite needs
no test client; the routes themselves are thin wrappers around these functions and
were checked with real requests against the running server.
"""

from __future__ import annotations

import threading

from packages.common import db
from services.api import queries

NOW = "2026-12-07T00:00:00Z"


def add_card(
    conn,
    name: str,
    *,
    set_id: str = "sv01",
    local_id: str = "001",
    variant: str = "normal",
    rarity: str = "Common",
    printed_total: int | None = None,
) -> str:
    conn.execute(
        """INSERT OR IGNORE INTO card_set
             (set_id, game_id, lang, name, metadata_source, updated_at)
           VALUES (?, 'pokemon', 'en', ?, 'tcgdex_meta', ?)""",
        (set_id, f"Set {set_id}", NOW),
    )
    if printed_total is not None:
        conn.execute(
            "UPDATE card_set SET printed_total = ? WHERE set_id = ? AND lang = 'en'",
            (printed_total, set_id),
        )
    key = f"pokemon:en:{set_id}:{local_id}:{variant}"
    conn.execute(
        """INSERT INTO card
             (card_key, game_id, set_id, lang, local_id, name, variant, rarity,
              image_url, metadata_source, metadata_confidence, created_at, updated_at)
           VALUES (?, 'pokemon', ?, 'en', ?, ?, ?, ?, ?, 'tcgdex_meta', 1.0, ?, ?)""",
        (key, set_id, local_id, name, variant, rarity, f"https://img/{key}.webp", NOW, NOW),
    )
    return key


def names(rows: list[dict]) -> list[str]:
    return [str(row["name"]) for row in rows]


def test_search_is_case_insensitive_and_matches_by_name(conn):
    add_card(conn, "Pineco")
    add_card(conn, "Charizard", local_id="004")

    assert names(queries.search_cards(conn, "pine")) == ["Pineco"]
    assert names(queries.search_cards(conn, "PINE")) == ["Pineco"]


def test_an_exact_name_outranks_a_longer_one(conn):
    add_card(conn, "Charizard ex", local_id="006")
    add_card(conn, "Charizard", local_id="004")

    assert names(queries.search_cards(conn, "charizard")) == ["Charizard", "Charizard ex"]


def test_like_metacharacters_are_searched_literally(conn):
    add_card(conn, "100% Zard", local_id="050")
    add_card(conn, "Pineco")

    assert names(queries.search_cards(conn, "%")) == ["100% Zard"]
    assert names(queries.search_cards(conn, "_")) == []


def test_an_empty_query_returns_nothing(conn):
    add_card(conn, "Pineco")

    assert queries.search_cards(conn, "   ") == []


def test_search_matches_a_card_number_with_its_printed_total(conn):
    key = add_card(conn, "Rayquaza-EX", set_id="bw6", local_id="85", printed_total=124)
    add_card(conn, "Pikachu", set_id="sv01", local_id="025", printed_total=165)

    assert [row["card_key"] for row in queries.search_cards(conn, "85/124")] == [key]
    assert queries.count_cards(conn, "85 / 124") == 1
    assert [row["card_key"] for row in queries.search_cards(conn, "#85/124")] == [key]


def test_card_detail_carries_its_set_and_current_prices(conn):
    key = add_card(conn, "Pineco")

    card = queries.card_detail(conn, key)

    assert card is not None
    assert card["name"] == "Pineco"
    assert card["set_name"] == "Set sv01"
    # Nothing is mapped yet, so there is nothing to price — an empty list, not a zero.
    assert card["prices"] == []


def test_card_detail_lists_each_variant_with_its_own_price(conn):
    normal = add_card(conn, "Snivy", set_id="bw1", local_id="001", variant="normal")
    reverse = add_card(conn, "Snivy", set_id="bw1", local_id="001", variant="reverse_holofoil")
    add_card(conn, "Snivy", set_id="bw1", local_id="002", variant="normal")
    for key, product_id, value in (
        (normal, "tcgcsv_archive:9001:Normal", 0.36),
        (reverse, "tcgcsv_archive:9002:Reverse Holofoil", 4.63),
    ):
        _, external_id, printing = product_id.split(":")
        conn.execute(
            """INSERT INTO market_product
                 (product_id, source_id, external_id, card_key, mapping_status, product_type,
                  printing, mapping_confidence, first_seen_at, last_seen_at)
               VALUES (?, 'tcgcsv_archive', ?, ?, 'mapped', 'raw', ?, 1.0, ?, ?)""",
            (product_id, external_id, key, printing, NOW, NOW),
        )
        conn.execute(
            """INSERT INTO daily_bar
                 (product_id, bar_date, agg_market, currency, n_observations,
                  staleness_days, is_interpolated, bar_source)
               VALUES (?, '2026-12-07', ?, 'USD', 1, 0, 0, 'derived')""",
            (product_id, value),
        )

    card = queries.card_detail(conn, normal)

    variants = {row["variant"]: row for row in card["variants"]}
    assert set(variants) == {"normal", "reverse_holofoil"}
    assert variants["normal"]["card_key"] == normal
    assert variants["normal"]["observed_price"] == 0.36
    assert variants["reverse_holofoil"]["card_key"] == reverse
    assert variants["reverse_holofoil"]["observed_price"] == 4.63


def test_an_unknown_card_key_returns_none(conn):
    assert queries.card_detail(conn, "pokemon:en:nope:1:normal") is None


def test_the_api_connection_is_usable_from_a_different_thread(tmp_path):
    """uvicorn runs the connection dependency and the route on different pool threads.

    A connection bound to its creating thread raised ProgrammingError on close and
    turned into an intermittent HTTP 500, so the flag the API relies on is pinned here.
    """
    path = tmp_path / "threaded.db"
    db.connect(path).close()

    connection = db.connect(path, readonly=True, check_same_thread=False)
    failures: list[BaseException] = []

    def use_and_close() -> None:
        try:
            connection.execute("SELECT 1").fetchone()
            connection.close()
        except BaseException as exc:  # noqa: BLE001 - surfacing it is the assertion
            failures.append(exc)

    worker = threading.Thread(target=use_and_close)
    worker.start()
    worker.join()

    assert failures == []


def test_status_counts_what_is_stored(conn):
    add_card(conn, "Pineco")
    add_card(conn, "Charizard", local_id="004")
    db.product_upsert(conn, source_id="tcgcsv_live", external_id="1", printing="Normal")

    snapshot = queries.status_snapshot(conn)

    assert snapshot["cards"] == 2
    assert snapshot["sets"] == 1
    assert snapshot["products"] == 1
    assert snapshot["mapped_products"] == 0
    # Only the four numbers a page shows: no latest_price row count, no crawl state.
    assert set(snapshot) == {"cards", "sets", "products", "mapped_products"}
