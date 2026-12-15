"""The buy list's baseline: what a 90-print fall must beat before it is a signal.

A fall is only worth pointing at next to the cards it is like. The bar for a group is the
10th percentile of its 90-print change, and a card is a signal only when it falls further
than the bar of its set, its rarity and the whole catalogue. A group too small to set a
bar sets none, and a card with no bar is not called a signal.
"""

from __future__ import annotations

from services.api import queries

NOW = "2026-12-07T00:00:00Z"


def add_set(conn, set_id: str, name: str) -> None:
    conn.execute(
        """INSERT OR IGNORE INTO card_set (set_id, game_id, lang, name, metadata_source, updated_at)
           VALUES (?,'pokemon','en',?,'tcgdex_meta',?)""",
        (set_id, name, NOW),
    )


def add_signal(
    conn,
    set_id: str,
    index: int,
    change_90: float,
    *,
    rarity: str | None = "Common",
    price: float = 20.0,
    prints_90: int = 20,
    range_365: float = 0.2,
) -> str:
    key = f"pokemon:en:{set_id}:{index}:normal"
    conn.execute(
        """INSERT INTO card
             (card_key, game_id, set_id, lang, local_id, name, variant, rarity,
              metadata_source, metadata_confidence, created_at, updated_at)
           VALUES (?,'pokemon',?,'en',?,?,'normal',?,'tcgdex_meta',1.0,?,?)""",
        (key, set_id, str(index), f"Card {index}", rarity, NOW, NOW),
    )
    conn.execute(
        """INSERT INTO card_signal
             (card_key, product_id, asof, price, change_90, range_365, low_365, high_365,
              prints_90, staleness_days, computed_at)
           VALUES (?, 'p:1', '2026-12-06', ?, ?, ?, 10, 30, ?, 1, ?)""",
        (key, price, change_90, range_365, prints_90, NOW),
    )
    conn.commit()
    return key


def test_percentile_interpolates_between_neighbours():
    assert queries.percentile([10.0, 20.0, 30.0, 40.0], 0.1) == 13.0
    assert queries.percentile([10.0, 20.0, 30.0, 40.0], 0.5) == 25.0
    assert queries.percentile([], 0.1) is None


def test_a_group_sets_a_bar_only_when_it_has_enough_cards(conn):
    add_set(conn, "big", "Big Set")
    add_set(conn, "small", "Small Set")
    for index in range(queries.BASELINE_MIN_CARDS):
        add_signal(conn, "big", index, -50.0 + index * 2.0)
    for index in range(4):
        add_signal(conn, "small", index, -50.0 + index * 10.0)

    baselines = queries.change_baselines(conn)

    big = baselines["sets"]["big"]
    assert big["reliable"] is True
    assert big["count"] == queries.BASELINE_MIN_CARDS
    assert big["bar"] is not None and big["bar"] < big["median"]
    small = baselines["sets"]["small"]
    assert small["reliable"] is False
    assert small["bar"] is None


def test_a_fall_is_a_signal_only_when_it_passes_all_three_bars(conn):
    add_set(conn, "big", "Big Set")
    # One card falls far below the group; the rest sit between -10% and +10%.
    for index in range(queries.BASELINE_MIN_CARDS):
        add_signal(conn, "big", index, -10.0 + index * 0.6)
    deep = add_signal(conn, "big", 999, -45.0)
    mild = add_signal(conn, "big", 998, -8.0)

    baselines = queries.change_baselines(conn)
    row = {"set_id": "big", "set_name": "Big Set", "rarity": "Common"}

    deep_bars = queries.baseline_for(-45.0, row, baselines)
    assert deep_bars["set"]["beats"] is True
    assert deep_bars["rarity"]["beats"] is True
    assert deep_bars["catalogue"]["beats"] is True
    assert deep_bars["clears_all"] is True

    mild_bars = queries.baseline_for(-8.0, row, baselines)
    assert mild_bars["catalogue"]["beats"] is False
    assert mild_bars["clears_all"] is False
    assert deep and mild


def test_a_card_with_no_rarity_has_no_rarity_bar(conn):
    add_set(conn, "big", "Big Set")
    for index in range(queries.BASELINE_MIN_CARDS):
        add_signal(conn, "big", index, -5.0 + index * 0.5)

    baselines = queries.change_baselines(conn)
    bars = queries.baseline_for(-40.0, {"set_id": "big", "set_name": "Big Set", "rarity": None}, baselines)

    assert bars["rarity"]["bar"] is None
    assert bars["rarity"]["beats"] is None
    assert "group" in bars["rarity"] and bars["rarity"]["reason"]
    assert bars["clears_all"] is False


def test_the_fee_rule_leaves_out_a_cheap_shallow_fall_that_costs_more_to_sell(conn):
    add_set(conn, "big", "Big Set")
    # At $20 a 30% fall recovers to $28.57, which nets $19.48 after fees: a loss.
    add_signal(conn, "big", 1, -30.0, price=20.0)
    # At $20 a 45% fall recovers to $36.36, which nets $26.24 after fees: +31.2%.
    add_signal(conn, "big", 2, -45.0, price=20.0)

    data = queries.buy_rank(conn, budget=100.0, limit=10)

    assert [row["name"] for row in data["results"]] == ["Card 2"]
    assert data["total"] == 1
    assert data["rule"]["fee_excluded"] == 1
    assert data["rule"]["min_recovery_gain_pct"] == 10.0
    assert data["results"][0]["recovery_gain_pct"] >= 10.0
    assert "Fee rule" in data["rule"]["text"]


def test_the_buy_list_marks_its_rows_with_the_bars_it_measured(conn):
    add_set(conn, "big", "Big Set")
    for index in range(queries.BASELINE_MIN_CARDS):
        add_signal(conn, "big", index, -8.0 + index * 0.5)
    add_signal(conn, "big", 999, -45.0, price=20.0, prints_90=25, range_365=0.1)

    data = queries.buy_rank(conn, budget=100.0, limit=10)

    assert data["total"] == 1
    row = data["results"][0]
    assert row["change_90"] == -45.0
    assert row["baseline"]["clears_all"] is True
    assert data["rule"]["baseline"]["clears_all"] == 1
    # No back-test is stored here, so the screen has not earned the word signal yet.
    assert data["signals_proven"] is False
    assert data["rule"]["baseline"]["signals"] == 0
    assert data["rule"]["baseline"]["catalogue"]["bar"] is not None
    assert "10th percentile" in data["rule"]["baseline"]["text"]
