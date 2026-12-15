"""daily_bar: one row per product per day, honest gaps, rebuildable window.

The bar builder is the only thing between the parquet lake and every chart, so these
tests pin the three claims the UI depends on: the aggregates are the source's own
values, a carried day is marked as one and says how old it is, and nothing is written
past a product's last real observation.
"""

from __future__ import annotations

from packages.common import lake
from services.workers import bars

CARD = "pokemon:en:sv01:001:normal"
SOURCE = "tcgcsv_archive"
PRODUCT = f"{SOURCE}:9001:Normal"


def add_card(conn, key: str = CARD, *, local_id: str = "001") -> str:
    conn.execute(
        """INSERT OR IGNORE INTO card_set
             (set_id, game_id, lang, name, metadata_source, updated_at)
           VALUES ('sv01', 'pokemon', 'en', 'Set sv01', 'tcgdex_meta', '2026-01-01T00:00:00Z')"""
    )
    conn.execute(
        """INSERT INTO card
             (card_key, game_id, set_id, lang, local_id, name, variant,
              metadata_source, metadata_confidence, created_at, updated_at)
           VALUES (?, 'pokemon', 'sv01', 'en', ?, 'Pineco', 'normal',
                   'tcgdex_meta', 1.0, '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')""",
        (key, local_id),
    )
    return key


def add_product(
    conn,
    product_id: str = PRODUCT,
    *,
    card_key: str | None = CARD,
    source_id: str = SOURCE,
) -> str:
    conn.execute(
        """INSERT INTO market_product
             (product_id, source_id, external_id, card_key, mapping_status, product_type,
              printing, mapping_confidence, first_seen_at, last_seen_at)
           VALUES (?, ?, ?, ?, ?, 'raw', 'Normal', 1.0, '2026-01-01', '2026-01-01')""",
        (product_id, source_id, product_id.split(":")[1], card_key, "mapped" if card_key else "unmapped"),
    )
    return product_id


def observation(day: str, kind: str, value: float, product_id: str = PRODUCT) -> dict:
    return {
        "product_id": product_id,
        "external_id": product_id.split(":")[1],
        "printing": "Normal",
        "source_category": "604",
        "price_kind": kind,
        "value": value,
        "currency": "USD",
        "observed_date": day,
        "observed_at": f"{day}T00:00:00Z",
        "quality": "normal",
        "quality_reason": None,
    }


def write_day(day: str, observations: list[dict], source_id: str = SOURCE) -> None:
    lake.write_prices(source_id, observations, mode="replace")


def bar_rows(conn) -> list[dict]:
    return [dict(row) for row in conn.execute("SELECT * FROM daily_bar ORDER BY bar_date")]


def test_each_kind_lands_in_its_own_aggregate(conn, isolated_lake):
    add_card(conn)
    add_product(conn)
    write_day(
        "2026-01-01",
        [
            observation("2026-01-01", "aggregate_market", 10.0),
            observation("2026-01-01", "aggregate_low", 5.0),
            observation("2026-01-01", "aggregate_mid", 8.0),
        ],
    )
    write_day(
        "2026-01-02",
        [
            observation("2026-01-02", "aggregate_market", 12.0),
            observation("2026-01-02", "aggregate_low", 6.0),
            observation("2026-01-02", "aggregate_mid", 9.0),
        ],
    )
    conn.commit()

    report = bars.build_bars(conn, days=10)
    rows = bar_rows(conn)

    assert report["total"]["bars"] == 2
    assert [row["bar_date"] for row in rows] == ["2026-01-01", "2026-01-02"]
    assert [row["agg_market"] for row in rows] == [10.0, 12.0]
    assert [row["agg_low"] for row in rows] == [5.0, 6.0]
    # TCGplayer has no `trend`; its `mid` is the same central estimate for this source.
    assert [row["agg_trend"] for row in rows] == [8.0, 9.0]
    assert [row["n_observations"] for row in rows] == [3, 3]
    assert [row["staleness_days"] for row in rows] == [0, 0]
    assert [row["is_interpolated"] for row in rows] == [0, 0]
    assert all(row["currency"] == "USD" for row in rows)
    assert all(row["bar_source"] == "derived" for row in rows)
    # No source reports transactions, so there is no honest OHLC to write.
    assert all(
        row[column] is None for row in rows for column in ("open", "high", "low", "close")
    )


def test_a_missing_day_is_carried_and_marked_as_carried(conn, isolated_lake):
    add_card(conn)
    add_product(conn)
    write_day("2026-01-01", [observation("2026-01-01", "aggregate_market", 10.0)])
    write_day("2026-01-03", [observation("2026-01-03", "aggregate_market", 20.0)])
    conn.commit()

    bars.build_bars(conn, days=10)
    rows = bar_rows(conn)

    assert [row["bar_date"] for row in rows] == ["2026-01-01", "2026-01-02", "2026-01-03"]
    carried = rows[1]
    assert carried["agg_market"] == 10.0  # the value the observation is carried from
    assert carried["is_interpolated"] == 1
    assert carried["staleness_days"] == 1  # one day since that observation
    assert carried["n_observations"] == 0
    assert rows[2]["is_interpolated"] == 0  # the real observation is not flagged


def test_a_long_absence_is_a_hole_not_a_month_of_dashes(conn, isolated_lake):
    add_card(conn)
    add_product(conn)
    write_day("2026-01-01", [observation("2026-01-01", "aggregate_market", 10.0)])
    write_day("2026-01-20", [observation("2026-01-20", "aggregate_market", 20.0)])
    conn.commit()

    bars.build_bars(conn, days=30)
    rows = bar_rows(conn)

    assert [row["bar_date"] for row in rows] == ["2026-01-01", "2026-01-20"]
    assert sum(row["is_interpolated"] for row in rows) == 0


def test_nothing_is_written_past_a_products_last_observation(conn, isolated_lake):
    """A product priced once is not carried through the rest of the window."""
    add_card(conn)
    add_product(conn)
    older = f"{SOURCE}:9002:Normal"
    add_card(conn, "pokemon:en:sv01:002:normal")
    add_product(conn, older, card_key="pokemon:en:sv01:002:normal")
    write_day(
        "2026-01-01",
        [
            observation("2026-01-01", "aggregate_market", 10.0),
            observation("2026-01-01", "aggregate_market", 3.0, older),
        ],
    )
    for day in ("2026-01-02", "2026-01-03", "2026-01-04"):
        write_day(day, [observation(day, "aggregate_market", 11.0)])
    conn.commit()

    bars.build_bars(conn, days=10)

    assert conn.execute(
        "SELECT COUNT(*) FROM daily_bar WHERE product_id = ?", (older,)
    ).fetchone()[0] == 1


def test_a_rebuild_replaces_the_window_instead_of_appending(conn, isolated_lake):
    add_card(conn)
    add_product(conn)
    for day in ("2026-01-01", "2026-01-02", "2026-01-03"):
        write_day(day, [observation(day, "aggregate_market", 10.0)])
    conn.commit()

    bars.build_bars(conn, days=10)
    first = len(bar_rows(conn))
    bars.build_bars(conn, days=10)

    assert len(bar_rows(conn)) == first == 3


def test_the_window_is_the_last_n_captured_days(conn, isolated_lake):
    add_card(conn)
    add_product(conn)
    for day in ("2026-01-01", "2026-01-02", "2026-01-03", "2026-01-04"):
        write_day(day, [observation(day, "aggregate_market", 10.0)])
    conn.commit()

    bars.build_bars(conn, days=2)

    assert [row["bar_date"] for row in bar_rows(conn)] == ["2026-01-03", "2026-01-04"]


def test_unmapped_products_are_not_materialised(conn, isolated_lake):
    add_card(conn)
    unmapped = f"{SOURCE}:9003:Normal"
    add_product(conn, unmapped, card_key=None)
    write_day("2026-01-01", [observation("2026-01-01", "aggregate_market", 10.0, unmapped)])
    conn.commit()

    report = bars.build_bars(conn, days=10)

    assert bar_rows(conn) == []
    assert report["total"]["bars"] == 0


def test_an_incremental_run_builds_only_the_new_day(conn, isolated_lake):
    add_card(conn)
    add_product(conn)
    write_day("2026-01-01", [observation("2026-01-01", "aggregate_market", 10.0)])
    conn.commit()
    assert bars.build_missing_bars(conn)["total"]["bars"] == 1

    # The lake value for the already-built day changes; its bar must not follow it.
    write_day("2026-01-01", [observation("2026-01-01", "aggregate_market", 99.0)])
    write_day("2026-01-02", [observation("2026-01-02", "aggregate_market", 20.0)])
    conn.commit()

    report = bars.build_missing_bars(conn)
    rows = bar_rows(conn)

    assert report["total"]["bars"] == 1  # only the new day
    assert [row["bar_date"] for row in rows] == ["2026-01-01", "2026-01-02"]
    assert rows[0]["agg_market"] == 10.0
    assert rows[1]["agg_market"] == 20.0


def test_a_second_incremental_run_has_nothing_to_build(conn, isolated_lake):
    add_card(conn)
    add_product(conn)
    write_day("2026-01-01", [observation("2026-01-01", "aggregate_market", 10.0)])
    conn.commit()

    bars.build_missing_bars(conn)
    second = bars.build_missing_bars(conn)

    assert second["total"]["bars"] == 0
    assert conn.execute("SELECT COUNT(*) FROM bar_day").fetchone()[0] == 1


def test_a_gap_across_the_incremental_boundary_is_still_carried(conn, isolated_lake):
    """The nightly run seeds from the last built day, so a gap it straddles is carried."""
    add_card(conn)
    add_product(conn)
    write_day("2026-01-01", [observation("2026-01-01", "aggregate_market", 10.0)])
    conn.commit()
    bars.build_missing_bars(conn)

    write_day("2026-01-03", [observation("2026-01-03", "aggregate_market", 20.0)])
    conn.commit()
    bars.build_missing_bars(conn)

    rows = bar_rows(conn)
    assert [row["bar_date"] for row in rows] == ["2026-01-01", "2026-01-02", "2026-01-03"]
    carried = rows[1]
    assert carried["agg_market"] == 10.0
    assert carried["is_interpolated"] == 1
    assert carried["staleness_days"] == 1


def test_a_carried_last_day_does_not_restart_its_own_staleness(conn, isolated_lake):
    """Seeding from a bar must use the observation it carries, not the bar's own date."""
    add_card(conn)
    add_product(conn)
    write_day("2026-01-01", [observation("2026-01-01", "aggregate_market", 10.0)])
    write_day("2026-01-03", [observation("2026-01-03", "aggregate_market", 20.0)])
    conn.commit()
    bars.build_missing_bars(conn)  # builds 01-01, 01-02 (carried), 01-03

    write_day("2026-01-05", [observation("2026-01-05", "aggregate_market", 30.0)])
    conn.commit()
    bars.build_missing_bars(conn)

    rows = {row["bar_date"]: row for row in bar_rows(conn)}
    assert rows["2026-01-04"]["agg_market"] == 20.0
    assert rows["2026-01-04"]["staleness_days"] == 1


def test_a_lost_ledger_does_not_rebuild_the_window(conn, isolated_lake):
    """bar_day is derived: dropping it must cost a re-read, not 400 days of rebuilding."""
    add_card(conn)
    add_product(conn)
    for day in ("2026-01-01", "2026-01-02", "2026-01-03"):
        write_day(day, [observation(day, "aggregate_market", 10.0)])
    conn.commit()
    bars.build_bars(conn, days=10)

    conn.execute("DELETE FROM bar_day")
    conn.commit()
    report = bars.build_missing_bars(conn)

    assert report["total"]["bars"] == 0
    assert conn.execute("SELECT COUNT(*) FROM bar_day").fetchone()[0] == 3


def test_an_incremental_run_drops_bars_of_a_product_that_lost_its_mapping(conn, isolated_lake):
    add_card(conn)
    product = add_product(conn)
    write_day("2026-01-01", [observation("2026-01-01", "aggregate_market", 10.0)])
    conn.commit()
    bars.build_missing_bars(conn)

    conn.execute(
        "UPDATE market_product SET card_key=NULL, mapping_status='unmapped' WHERE product_id=?",
        (product,),
    )
    conn.commit()

    report = bars.build_missing_bars(conn)

    assert bar_rows(conn) == []
    assert report["total"]["pruned"] == 1


def test_the_incremental_job_is_ledgered_in_ingestion_run(conn, isolated_lake):
    add_card(conn)
    add_product(conn)
    write_day("2026-01-01", [observation("2026-01-01", "aggregate_market", 10.0)])
    conn.commit()

    bars.run_incremental_bars(conn)

    row = conn.execute(
        "SELECT source_id, job_name, status, rows_loaded FROM ingestion_run "
        "WHERE job_name = ?",
        (bars.JOB_NAME,),
    ).fetchone()
    assert row["source_id"] == "internal"
    assert row["status"] == "ok"
    assert row["rows_loaded"] == 1


def test_bar_report_counts_what_was_built(conn, isolated_lake):
    add_card(conn)
    add_product(conn)
    write_day("2026-01-01", [observation("2026-01-01", "aggregate_market", 10.0)])
    conn.commit()

    bars.build_bars(conn, days=10)
    report = bars.bar_report(conn)

    assert len(report) == 1
    assert report[0]["source_id"] == SOURCE
    assert report[0]["bars"] == 1
    assert report[0]["products"] == 1
    assert report[0]["first_date"] == report[0]["last_date"] == "2026-01-01"


def test_a_late_mapping_gets_its_history_without_a_full_rebuild(conn, isolated_lake):
    """`--new-only` is what makes a re-map usable the same night.

    A product mapped after the last build has no bars, and `--missing` cannot help:
    its days were recorded when other products were built, so the days look done.
    The targeted build must give it history without touching the products that
    already have it, and without rewriting the per-day counts in `bar_day`.
    """
    later = "tcgcsv_archive:9002:Normal"
    later_card = "pokemon:en:sv01:002:normal"
    add_card(conn, CARD)
    add_product(conn, PRODUCT)
    for day, first, second in (("2026-01-01", 10.0, 20.0), ("2026-01-02", 12.0, 24.0)):
        write_day(
            day,
            [
                observation(day, "aggregate_market", first),
                observation(day, "aggregate_market", second, later),
            ],
        )
    conn.commit()

    bars.build_bars(conn, days=10)
    before = bar_rows(conn)
    ledger_before = [dict(row) for row in conn.execute("SELECT * FROM bar_day")]
    assert [row["product_id"] for row in before] == [PRODUCT, PRODUCT]

    # The second product is mapped after that build.
    add_card(conn, later_card, local_id="002")
    add_product(conn, later, card_key=later_card)
    conn.commit()

    assert bars.new_product_ids(conn) == {SOURCE: {later}}

    bars.build_bars(conn, days=10, only_new=True)
    after = bar_rows(conn)

    assert len(after) == 4
    assert [row for row in after if row["product_id"] == PRODUCT] == before
    assert [row["agg_market"] for row in after if row["product_id"] == later] == [20.0, 24.0]
    assert [dict(row) for row in conn.execute("SELECT * FROM bar_day")] == ledger_before, (
        "a partial build must not overwrite the day counts the --missing run depends on"
    )


def test_new_only_writes_nothing_when_every_product_already_has_bars(conn, isolated_lake):
    add_card(conn, CARD)
    add_product(conn, PRODUCT)
    write_day("2026-01-01", [observation("2026-01-01", "aggregate_market", 10.0)])
    conn.commit()
    bars.build_bars(conn, days=10)

    assert bars.new_product_ids(conn) == {}
    report = bars.build_bars(conn, days=10, only_new=True)

    assert report["total"]["bars"] == 0
    assert len(bar_rows(conn)) == 1
