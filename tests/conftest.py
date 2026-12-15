"""Test fixtures.

Every test runs against a throwaway SQLite file and a throwaway lake directory.
Nothing here may touch data/db/cardsignal.db or data/lake, because a live archive
backfill is writing to both: `isolated_lake` asserts the redirected lake path is
outside the project's data directory, so a fixture mistake fails loudly instead
of corrupting real history.
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from packages.adapters.base import PriceRecord  # noqa: E402
from packages.common import config, db, lake  # noqa: E402

# Module loggers write one file per entry point; keep the suite out of data/logs.
# `data/logs/catalogue.log` is how a multi-hour import is watched, and a test run
# writing "catalogue 3/3 sets done" into it reads as real crawl progress. Set
# before any logger is configured, because get_logger binds the path once.
config.LOG_DIR = Path(tempfile.gettempdir()) / "cardsignal-test-logs"


@pytest.fixture()
def conn(tmp_path):
    """A migrated, empty database with the real source registry loaded."""
    connection = db.connect(tmp_path / "test.db")
    db.apply_migrations(connection)
    db.sync_sources(connection)
    yield connection
    connection.close()


@pytest.fixture()
def isolated_lake(tmp_path, monkeypatch):
    """Redirect the lake at the module global the writers actually read."""
    root = tmp_path / "lake" / "prices"
    assert config.DATA_DIR not in root.parents
    monkeypatch.setattr(lake, "LAKE_ROOT", root)
    return root


@pytest.fixture()
def run_id(conn):
    """An ingestion_run row, because price_observation.run_id is a foreign key."""
    cur = conn.execute(
        """INSERT INTO ingestion_run (source_id, job_name, started_at, status)
           VALUES ('tcgcsv_live', 'test.capture', ?, 'running')""",
        (db.utcnow(),),
    )
    conn.commit()
    return int(cur.lastrowid)


def make_record(
    external_id: str = "1001",
    *,
    value: float = 1.0,
    day: str = "2026-12-07",
    price_kind: str = "aggregate_market",
    printing: str | None = None,
    currency: str = "USD",
) -> PriceRecord:
    """A valid PriceRecord; the archive and live adapters both produce this shape."""
    return PriceRecord(
        external_id=external_id,
        price_kind=price_kind,
        value=value,
        currency=currency,
        observed_date=day,
        observed_at=f"{day}T00:00:00Z",
        printing=printing,
        source_category="604",
    )


def make_records(day: str = "2026-12-07", base: float = 1.0, n: int = 3) -> list[PriceRecord]:
    return [make_record(str(1000 + i), value=base + i, day=day) for i in range(n)]


def as_row(record: PriceRecord) -> dict:
    """The dict shape lake.write_prices consumes; persist_records builds these itself."""
    return {
        "product_id": f"test:{record.external_id}:{record.printing or 'default'}",
        "external_id": record.external_id,
        "printing": record.printing,
        "source_category": record.source_category,
        "price_kind": record.price_kind,
        "value": record.value,
        "currency": record.currency,
        "observed_date": record.observed_date,
        "observed_at": record.observed_at,
        "quality": record.quality,
        "quality_reason": record.quality_reason,
    }


def as_rows(records: list[PriceRecord]) -> list[dict]:
    return [as_row(record) for record in records]


def partition_values(source_id: str, day: str) -> list[float]:
    """Every value in a partition, across all files, sorted for comparison."""
    import pyarrow.parquet as pq

    values: list[float] = []
    for path in sorted(lake.partition_dir(source_id, day).glob("*.parquet")):
        values.extend(pq.read_table(path).column("value").to_pylist())
    return sorted(values)


def count(conn, sql: str, *params) -> int:
    row = conn.execute(sql, params).fetchone()
    return int(row[0]) if row else 0
