"""Invariant: re-running a day must not double-count.

The scheduler is an hourly due-check, so a capture that already ran today is
skipped — but it *will* be re-run after a failure, after a timezone-shifted
retry, or by hand while debugging. Both capture jobs therefore write
mode="replace". These tests hold that behaviour down at the level where it can
actually break: the parquet partition, the product catalogue and latest_price.
"""

from __future__ import annotations

import types

from packages.common import lake
from services.workers.jobs import persist_records
from tests.conftest import count, make_record, make_records, partition_values

SOURCE = "tcgcsv_live"
DAY = "2026-12-07"


def test_rerun_replaces_the_partition_instead_of_appending(conn, isolated_lake, run_id):
    records = make_records(DAY, base=1.0)

    first = persist_records(conn, source_id=SOURCE, records=records, run_id=run_id, mode="replace")
    assert first["rows"] == 3
    assert lake.partition_rows(SOURCE, DAY) == 3

    second = persist_records(conn, source_id=SOURCE, records=records, run_id=run_id, mode="replace")

    assert second["rows"] == 3
    assert lake.partition_rows(SOURCE, DAY) == 3, "a re-run must not add rows to the same day"
    assert len(list(lake.partition_dir(SOURCE, DAY).glob("*.parquet"))) == 1
    assert partition_values(SOURCE, DAY) == [1.0, 2.0, 3.0]


def test_rerun_does_not_duplicate_catalogue_or_latest_price_rows(conn, isolated_lake, run_id):
    records = make_records(DAY)

    persist_records(conn, source_id=SOURCE, records=records, run_id=run_id, mode="replace")
    persist_records(conn, source_id=SOURCE, records=records, run_id=run_id, mode="replace")

    # Three products, not six: stable identity across runs is what keeps latest_price
    # from accumulating one row per capture.
    assert count(conn, "SELECT COUNT(*) FROM market_product") == 3
    assert count(conn, "SELECT COUNT(*) FROM latest_price") == 3


def test_a_rerun_with_new_values_replaces_them_everywhere(conn, isolated_lake, run_id):
    """Replace, not merge: the old numbers are gone from the lake and from latest_price."""
    persist_records(conn, source_id=SOURCE, records=make_records(DAY, base=1.0),
                    run_id=run_id, mode="replace")
    persist_records(conn, source_id=SOURCE, records=make_records(DAY, base=99.0),
                    run_id=run_id, mode="replace")

    assert partition_values(SOURCE, DAY) == [99.0, 100.0, 101.0]
    assert lake.partition_rows(SOURCE, DAY) == 3
    assert count(conn, "SELECT COUNT(*) FROM latest_price") == 3
    values = [r[0] for r in conn.execute("SELECT value FROM latest_price ORDER BY product_id")]
    assert values == [99.0, 100.0, 101.0]


def test_writing_a_new_day_does_not_disturb_an_earlier_day(conn, isolated_lake, run_id):
    persist_records(conn, source_id=SOURCE, records=make_records("2026-12-06", base=1.0),
                    run_id=run_id, mode="replace")
    persist_records(conn, source_id=SOURCE, records=make_records("2026-12-07", base=50.0),
                    run_id=run_id, mode="replace")

    assert partition_values(SOURCE, "2026-12-06") == [1.0, 2.0, 3.0]
    assert partition_values(SOURCE, "2026-12-07") == [50.0, 51.0, 52.0]


def test_printings_are_distinct_products_not_duplicates(conn, isolated_lake, run_id):
    records = [
        make_record("83461", value=10.0, printing=None),
        make_record("83461", value=25.0, printing="Holofoil"),
    ]
    persist_records(conn, source_id=SOURCE, records=records, run_id=run_id, mode="replace")
    persist_records(conn, source_id=SOURCE, records=records, run_id=run_id, mode="replace")

    assert count(conn, "SELECT COUNT(*) FROM market_product") == 2
    assert partition_values(SOURCE, DAY) == [10.0, 25.0]


def test_an_empty_batch_writes_nothing(conn, isolated_lake, run_id):
    result = persist_records(conn, source_id=SOURCE, records=[], run_id=run_id, mode="replace")

    assert result == {"rows": 0, "rejected": 0, "products": 0, "bytes": 0}
    assert not lake.partition_dir(SOURCE, DAY).exists()


def test_invalid_records_are_rejected_and_never_stored(conn, isolated_lake, run_id):
    """A record missing its date or currency is counted, not silently loaded."""
    bad = types.SimpleNamespace(
        external_id="9999", printy=None, printing=None, source_category=None,
        display_name=None, price_kind="aggregate_market", value=5.0,
        currency="", observed_date="2026-12-07", observed_at="2026-12-07T00:00:00Z",
        quality="normal", quality_reason=None,
    )
    result = persist_records(conn, source_id=SOURCE, records=[bad], run_id=run_id, mode="replace")

    assert result["rows"] == 0
    assert result["rejected"] == 1
    assert count(conn, "SELECT COUNT(*) FROM latest_price") == 0
    assert not lake.partition_dir(SOURCE, DAY).exists()
