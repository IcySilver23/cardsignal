"""card_signal: percentages that come from prints, and cohort context that means them."""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from services.workers.signals import derive_card_signals, signal_report

NOW = "2026-12-07T00:00:00Z"


def add_card(conn, name: str, *, set_id: str = "sv01", local_id: str = "001",
             variant: str = "normal", rarity: str = "Common") -> str:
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
           VALUES (?, 'pokemon', ?, 'en', ?, ?, ?, ?, ?, 'tcgdex_meta', 1.0, ?, ?)""",
        (key, set_id, local_id, name, variant, rarity, f"https://img/{key}.webp", NOW, NOW),
    )
    return key


def add_product(conn, card_key: str, *, product_id: str | None = None) -> str:
    product_id = product_id or f"tcgcsv_archive:{card_key.replace(':', '-')}:Holofoil"
    _, external_id, printing = product_id.split(":")
    conn.execute(
        """INSERT INTO market_product
             (product_id, source_id, external_id, card_key, printing, mapping_status,
              mapping_method, mapping_confidence, product_type, first_seen_at, last_seen_at)
           VALUES (?, 'tcgcsv_archive', ?, ?, ?, 'mapped', 'id', 1.0, 'raw', ?, ?)""",
        (product_id, external_id, card_key, printing, NOW, NOW),
    )
    return product_id


def add_print(conn, product_id: str, day: date, value: float) -> None:
    conn.execute(
        """INSERT INTO daily_bar
             (product_id, bar_date, agg_market, currency, n_observations,
              staleness_days, is_interpolated, bar_source)
           VALUES (?, ?, ?, 'USD', 1, 0, 0, 'derived')""",
        (product_id, day.isoformat(), value),
    )


def series_ending(conn, product_id: str, final_change: float, *, prints: int = 120) -> None:
    """`prints` prints at 100.0, then a last print at 100 * (1 + final_change).

    Every print before the last is flat, which is a publication and counts — so the
    90-print change is exactly the final step, and nothing has to be estimated.
    """
    day = date(2026, 6, 1)
    for _ in range(prints - 1):
        add_print(conn, product_id, day, 100.0)
        day += timedelta(days=1)
    add_print(conn, product_id, day, 100.0 * (1 + final_change))


def make_card(conn, name: str, final_change: float, *, set_id: str = "sv01",
              local_id: str = "001", rarity: str = "Common") -> str:
    key = add_card(conn, name, set_id=set_id, local_id=local_id, rarity=rarity)
    product = add_product(conn, key)
    series_ending(conn, product, final_change)
    conn.commit()
    return key


def row_for(conn, card_key: str) -> dict:
    row = conn.execute("SELECT * FROM card_signal WHERE card_key = ?", (card_key,)).fetchone()
    assert row is not None
    return dict(row)


def test_a_row_is_the_card_page_series_not_a_second_definition(conn):
    key = make_card(conn, "Mareep", 0.25)

    result = derive_card_signals(conn)

    assert result["cards_written"] == 1
    row = row_for(conn, key)
    assert row["price"] == pytest.approx(125.0)
    assert row["change_90"] == pytest.approx(25.0)
    assert row["change_30"] == pytest.approx(25.0)
    assert row["prints_90"] == 91
    assert row["asof"] == "2026-09-28"
    assert row["set_id"] == "sv01" and row["rarity"] == "Common"


def test_a_cohort_median_and_percentile_are_computed_within_a_set(conn):
    changes = [0.10, 0.20, 0.30, 0.40, 0.50]
    keys = [
        make_card(conn, f"Card {index}", change, local_id=f"{index:03d}")
        for index, change in enumerate(changes)
    ]

    result = derive_card_signals(conn)

    assert result["with_set_context"] == 5
    rows = [row_for(conn, key) for key in keys]
    assert all(row["set_median_90"] == pytest.approx(30.0) for row in rows)
    # Mid-rank percentiles for five distinct values: 10, 30, 50, 70, 90.
    assert [row["set_pct_90"] for row in rows] == [10.0, 30.0, 50.0, 70.0, 90.0]


def test_four_members_is_not_a_cohort(conn):
    keys = [make_card(conn, f"Thin {index}", 0.1 * (index + 1), local_id=f"{index:03d}")
            for index in range(4)]

    result = derive_card_signals(conn)

    assert result["with_set_context"] == 0
    assert all(row_for(conn, key)["set_pct_90"] is None for key in keys)


def test_ties_share_a_percentile(conn):
    keys = [
        make_card(conn, "Tie A", 0.2, local_id="001"),
        make_card(conn, "Tie B", 0.2, local_id="002"),
        make_card(conn, "Low", 0.1, local_id="003"),
        make_card(conn, "High", 0.3, local_id="004"),
        make_card(conn, "Top", 0.4, local_id="005"),
    ]

    derive_card_signals(conn)

    rows = {key: row_for(conn, key) for key in keys}
    # 0.1 / 0.2 0.2 / 0.3 / 0.4 -> mid-rank (below + ties/2) / n.
    assert rows[keys[0]]["set_pct_90"] == rows[keys[1]]["set_pct_90"] == 40.0
    assert rows[keys[2]]["set_pct_90"] == 10.0
    assert rows[keys[4]]["set_pct_90"] == 90.0


def test_rarity_context_is_computed_separately_from_set(conn):
    # Five Commons, each in its own set: the set cohort is too thin to measure, the
    # rarity cohort is not.
    keys = [
        make_card(conn, f"Common {index}", 0.1 * (index + 1), set_id=f"sv0{index + 1}",
                  local_id=f"{index + 1:03d}", rarity="Common")
        for index in range(5)
    ]

    result = derive_card_signals(conn)

    assert result["with_set_context"] == 0
    assert result["with_rarity_context"] == 5
    rows = [row_for(conn, key) for key in keys]
    assert all(row["set_pct_90"] is None for row in rows)
    assert all(row["rarity_median_90"] == pytest.approx(30.0) for row in rows)
    assert [row["rarity_pct_90"] for row in rows] == [10.0, 30.0, 50.0, 70.0, 90.0]


def test_a_rerun_replaces_the_table_instead_of_appending(conn):
    key = make_card(conn, "Mareep", 0.25)

    derive_card_signals(conn)
    derive_card_signals(conn)

    count = conn.execute("SELECT COUNT(*) FROM card_signal").fetchone()[0]
    assert count == 1
    assert row_for(conn, key)["change_90"] == pytest.approx(25.0)


def test_a_card_with_no_print_is_counted_as_skipped(conn):
    priced = make_card(conn, "Priced", 0.1, local_id="001")
    unpriced = add_card(conn, "Unpriced", local_id="002")
    add_product(conn, unpriced, product_id="tcgcsv_archive:9999:Holofoil")
    conn.commit()

    result = derive_card_signals(conn)

    assert result["cards_written"] == 1
    assert result["cards_skipped"] == 1
    assert conn.execute("SELECT COUNT(*) FROM card_signal").fetchone()[0] == 1
    assert row_for(conn, priced)["price"] == pytest.approx(110.0)


def test_the_report_counts_what_was_written(conn):
    make_card(conn, "Mareep", 0.25)

    derive_card_signals(conn)
    report = signal_report(conn)

    assert report["cards"] == 1
    assert report["with_90"] == 1
    assert report["last_asof"] == "2026-09-28"


def test_a_short_history_is_written_as_nulls_not_zeros(conn):
    """Five prints: the row exists, the long-horizon numbers do not."""
    key = add_card(conn, "Fresh", local_id="001")
    product = add_product(conn, key)
    day = date(2026, 11, 10)
    for value in (10.0, 10.5, 11.0, 10.8, 11.2):
        add_print(conn, product, day, value)
        day += timedelta(days=1)
    conn.commit()

    derive_card_signals(conn)

    row = row_for(conn, key)
    assert row["price"] == pytest.approx(11.2)
    assert row["change_90"] is None and row["change_30"] is None
    assert row["high_365"] is None and row["low_365"] is None
    assert row["range_365"] is None
    assert row["prints_90"] == 5
    assert row["set_pct_90"] is None


def test_the_scheduler_run_is_ledgered(conn):
    """Without a ledger row the job would look due again on the next tick."""
    from services.workers.signals import JOB_NAME, run_card_signals

    make_card(conn, "Mareep", 0.25)

    result = run_card_signals(conn)

    assert result["cards_written"] == 1
    row = conn.execute(
        "SELECT status, rows_loaded FROM ingestion_run WHERE job_name = ? ORDER BY started_at DESC",
        (JOB_NAME,),
    ).fetchone()
    assert row["status"] == "ok"
    assert row["rows_loaded"] == 1
