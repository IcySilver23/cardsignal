"""Invariant: a rewritten partition replaces what was there; it never appends to it.

The live capture used to write one file per TCGCSV group (~222 files per day).
That layout is still possible on disk — an interrupted run leaves extra files —
so "replace" is tested against a multi-file partition, not just against the clean
single-file case. The append mode is tested too, because its non-idempotence is
the reason every job passes mode="replace".

Replace for the ordinary single-day case, and "another day is untouched", are
asserted through persist_records in test_idempotent_reruns.py; this file is the
lake's own contract, at the lake's own layer.
"""

from __future__ import annotations

from packages.common import lake
from tests.conftest import as_rows, make_records, partition_values

SOURCE = "tcgcsv_live"
DAY = "2026-12-07"


def test_replace_clears_a_legacy_multi_file_partition(isolated_lake):
    """A day written per-group (part-090000, part-100000, ...) must collapse to one file."""
    for suffix in ("090000", "100000", "114500"):
        lake.write_prices(SOURCE, as_rows(make_records(DAY, base=1.0)),
                          mode="append", part_suffix=suffix)
    assert len(list(lake.partition_dir(SOURCE, DAY).glob("*.parquet"))) == 3
    assert lake.partition_rows(SOURCE, DAY) == 9

    lake.write_prices(SOURCE, as_rows(make_records(DAY, base=70.0)), mode="replace")

    files = list(lake.partition_dir(SOURCE, DAY).glob("*.parquet"))
    assert [f.name for f in files] == ["part-0.parquet"]
    assert lake.partition_rows(SOURCE, DAY) == 3
    assert partition_values(SOURCE, DAY) == [70.0, 71.0, 72.0]


def test_append_adds_a_file_and_double_counts(isolated_lake):
    """Documented, deliberate asymmetry: append is not idempotent, so jobs must not use it."""
    lake.write_prices(SOURCE, as_rows(make_records(DAY, base=1.0)),
                      mode="append", part_suffix="010000")
    lake.write_prices(SOURCE, as_rows(make_records(DAY, base=1.0)),
                      mode="append", part_suffix="020000")

    assert len(list(lake.partition_dir(SOURCE, DAY).glob("*.parquet"))) == 2
    assert lake.partition_rows(SOURCE, DAY) == 6


def test_rows_are_split_by_their_own_observed_date(isolated_lake):
    rows = as_rows(make_records("2026-12-06", base=1.0, n=2) + make_records("2026-12-07", base=10.0, n=4))
    written, total = lake.write_prices(SOURCE, rows, mode="replace")

    assert total == 6
    assert len(written) == 2
    assert lake.partition_rows(SOURCE, "2026-12-06") == 2
    assert lake.partition_rows(SOURCE, "2026-12-07") == 4


def test_partition_is_discoverable_after_a_write(isolated_lake):
    assert lake.has_partition(SOURCE, DAY) is False
    lake.write_prices(SOURCE, as_rows(make_records(DAY)), mode="replace")
    assert lake.has_partition(SOURCE, DAY) is True
