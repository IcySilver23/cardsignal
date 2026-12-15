"""Parquet lake: the authoritative store for observation series.

Layout:
    data/lake/prices/source={source_id}/date={YYYY-MM-DD}/part-{suffix}.parquet

One partition per source per observation date. Writes are idempotent for archives
(deterministic part name, skipped when already present) and append-with-timestamp
for live captures, so a re-run can never destroy or double-count a day.

DuckDB reads it with hive partitioning:
    SELECT * FROM read_parquet('data/lake/prices/**/*.parquet', hive_partitioning=true)

Compression is zstd; a Pokémon day of TCGCSV data is ~165k rows / ~1-2 MB.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from datetime import datetime, timezone
from pathlib import Path

from packages.common import config
from packages.common.log import get_logger

log = get_logger(__name__)

LAKE_ROOT = config.LAKE_DIR / "prices"

COLUMNS = [
    "product_id",
    "external_id",
    "printing",
    "source_category",
    "price_kind",
    "value",
    "currency",
    "observed_date",
    "observed_at",
    "quality",
    "quality_reason",
]


def _table(rows: list[dict]):
    import pyarrow as pa

    schema = pa.schema(
        [
            ("product_id", pa.string()),
            ("external_id", pa.string()),
            ("printing", pa.string()),
            ("source_category", pa.string()),
            ("price_kind", pa.string()),
            ("value", pa.float64()),
            ("currency", pa.string()),
            ("observed_date", pa.string()),
            ("observed_at", pa.string()),
            ("quality", pa.string()),
            ("quality_reason", pa.string()),
        ]
    )
    cols = {name: [r.get(name) for r in rows] for name in COLUMNS}
    return pa.Table.from_pydict(cols, schema=schema)


def partition_dir(source_id: str, observed_date: str) -> Path:
    return LAKE_ROOT / f"source={source_id}" / f"date={observed_date}"


def write_prices(
    source_id: str,
    rows: Iterable[dict],
    *,
    mode: str = "append",
    part_suffix: str | None = None,
) -> tuple[list[Path], int]:
    """Write rows grouped by observed_date. mode='replace' overwrites the partition.

    Returns (paths written, total rows written).
    """
    import pyarrow.parquet as pq

    grouped: dict[str, list[dict]] = defaultdict(list)
    for row in rows:
        grouped[str(row["observed_date"])].append(row)
    if not grouped:
        return [], 0

    written: list[Path] = []
    total = 0
    for day, day_rows in sorted(grouped.items()):
        target_dir = partition_dir(source_id, day)
        target_dir.mkdir(parents=True, exist_ok=True)
        if mode == "replace":
            for old in target_dir.glob("*.parquet"):
                old.unlink()
            name = "part-0.parquet"
        else:
            suffix = part_suffix or datetime.now(timezone.utc).strftime("%H%M%S")
            name = f"part-{suffix}.parquet"
        path = target_dir / name
        pq.write_table(_table(day_rows), path, compression="zstd")
        written.append(path)
        total += len(day_rows)
    return written, total


def has_partition(source_id: str, observed_date: str) -> bool:
    directory = partition_dir(source_id, observed_date)
    return directory.is_dir() and any(directory.glob("*.parquet"))


def partition_dates(source_id: str) -> list[str]:
    """Observation dates this source holds data for, oldest first."""
    root = LAKE_ROOT / f"source={source_id}"
    if not root.is_dir():
        return []
    prefix = "date="
    return sorted(
        path.name[len(prefix) :]
        for path in root.iterdir()
        if path.is_dir() and path.name.startswith(prefix)
    )


def read_day(
    source_id: str,
    observed_date: str,
    *,
    columns: list[str] | None = None,
    product_ids: Iterable[str] | None = None,
):
    """One partition as a pyarrow Table, or None when the day was never captured.

    `product_ids` filters inside Arrow rather than in Python: a day is ~180k rows, and
    walking 400 of those days row by row is what makes an honest lake read feel slow.
    """
    import pyarrow as pa
    import pyarrow.compute as pc
    import pyarrow.parquet as pq

    files = sorted(partition_dir(source_id, observed_date).glob("*.parquet"))
    if not files:
        return None
    wanted = None if product_ids is None else pa.array(sorted(set(product_ids)))
    tables = []
    for path in files:
        table = pq.read_table(path, columns=columns)
        if wanted is not None:
            table = table.filter(pc.is_in(table["product_id"], value_set=wanted))
        tables.append(table)
    return tables[0] if len(tables) == 1 else pa.concat_tables(tables)


def partition_rows(source_id: str, observed_date: str) -> int:
    import pyarrow.parquet as pq

    directory = partition_dir(source_id, observed_date)
    total = 0
    for path in directory.glob("*.parquet"):
        total += pq.ParquetFile(path).metadata.num_rows
    return total


def lake_stats() -> dict[str, object]:
    if not LAKE_ROOT.exists():
        return {"partitions": 0, "files": 0, "bytes": 0}
    files = list(LAKE_ROOT.rglob("*.parquet"))
    return {
        "partitions": len({p.parent for p in files}),
        "files": len(files),
        "bytes": sum(p.stat().st_size for p in files),
    }
