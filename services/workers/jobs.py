"""Ingestion jobs.

Pipeline per source: adapter fetch -> adapter parse (pure) -> persist.

Persist writes the full series to the parquet lake and keeps a materialised
`latest_price` row per (product, price_kind) in SQLite. SQLite deliberately does
not hold the series: see migrations/002_latest_price.sql for the arithmetic.

Nothing here invents a value. A record that fails validation is counted as
rejected and written to the quality ledger rather than being dropped silently.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterable

from packages.adapters.base import PriceRecord
from packages.adapters.cardmarket import CardmarketPriceGuide
from packages.adapters.tcgcsv import TcgCsvLive
from packages.common import db, lake
from packages.common.log import get_logger
from packages.common.timeutil import utcnow_iso

log = get_logger(__name__)

UPSERT_LATEST = """
INSERT INTO latest_price
  (product_id, price_kind, value, currency, observed_at, observed_date, source_id, quality, is_estimate)
VALUES (?,?,?,?,?,?,?,?,0)
ON CONFLICT(product_id, price_kind) DO UPDATE SET
  value=excluded.value, currency=excluded.currency, observed_at=excluded.observed_at,
  observed_date=excluded.observed_date, source_id=excluded.source_id, quality=excluded.quality
WHERE excluded.observed_at >= latest_price.observed_at
"""


def persist_records(
    conn: sqlite3.Connection,
    *,
    source_id: str,
    records: Iterable[PriceRecord],
    run_id: int,
    product_cache: dict[tuple[str, str], str] | None = None,
    mode: str = "append",
) -> dict[str, int]:
    """Load records into the lake + latest_price. Idempotent per (source, date, kind)."""
    cache = product_cache if product_cache is not None else {}
    rows: list[dict] = []
    rejected = 0

    for rec in records:
        if not rec.observed_date or not rec.currency or not rec.price_kind or rec.value < 0:
            rejected += 1
            continue
        key = (rec.external_id, rec.printing or "")
        product_id = cache.get(key)
        if product_id is None:
            product_id = db.product_upsert(
                conn,
                source_id=source_id,
                external_id=rec.external_id,
                printing=rec.printing,
                source_category=rec.source_category,
                display_name=rec.display_name,
            )
            cache[key] = product_id
        rows.append(
            {
                "product_id": product_id,
                "external_id": rec.external_id,
                "printing": rec.printing,
                "source_category": rec.source_category,
                "price_kind": rec.price_kind,
                "value": rec.value,
                "currency": rec.currency,
                "observed_date": rec.observed_date,
                "observed_at": rec.observed_at,
                "quality": rec.quality,
                "quality_reason": rec.quality_reason,
            }
        )

    if not rows:
        conn.commit()
        return {"rows": 0, "rejected": rejected, "products": len(cache), "bytes": 0}

    paths, written = lake.write_prices(source_id, rows, mode=mode)
    conn.executemany(
        UPSERT_LATEST,
        [
            (
                r["product_id"],
                r["price_kind"],
                r["value"],
                r["currency"],
                r["observed_at"],
                r["observed_date"],
                source_id,
                r["quality"],
            )
            for r in rows
        ],
    )
    conn.commit()
    return {
        "rows": written,
        "rejected": rejected,
        "products": len(cache),
        "bytes": sum(p.stat().st_size for p in paths),
    }


def run_tcgcsv_live(conn: sqlite3.Connection) -> dict[str, int]:
    """Daily TCGplayer product prices for every Pokémon group (live snapshot).

    All groups are collected before writing so the day is a single replaceable
    partition. Writing per group produced one parquet file per group (~222 files
    per day) and made a re-run append duplicates instead of replacing the day.
    """
    adapter = TcgCsvLive()
    totals = {"rows": 0, "rejected": 0, "products": 0, "groups": 0, "bytes": 0}
    with db.ingestion_run(conn, adapter.source_id, "ingest.tcgcsv_live") as run:
        run_id = run["run_id"]
        observed_at = utcnow_iso()
        groups = adapter.groups()
        collected = []
        for group in groups:
            gid = group.get("groupId")
            if gid is None:
                continue
            try:
                collected.extend(adapter.parse_group(gid, observed_at))
            except Exception as exc:  # noqa: BLE001 - one bad group must not kill the run
                db.record_issue(
                    conn,
                    severity="warn",
                    kind="group_fetch_failed",
                    detail=f"group {gid} ({group.get('name')}): {exc}",
                    run_id=run_id,
                    source_id=adapter.source_id,
                )
                continue
            totals["groups"] += 1
        counts = persist_records(
            conn, source_id=adapter.source_id, records=collected, run_id=run_id, mode="replace"
        )
        totals["rows"] = counts["rows"]
        totals["rejected"] = counts["rejected"]
        totals["bytes"] = counts["bytes"]
        totals["products"] = counts["products"]
        run["rows_fetched"] = totals["rows"] + totals["rejected"]
        run["rows_loaded"] = totals["rows"]
        run["rows_rejected"] = totals["rejected"]
        run["bytes"] = totals["bytes"]
        if totals["groups"] < len(groups):
            run["status"] = "partial"
    log.info("tcgcsv_live: %s", totals)
    return totals


def run_cardmarket(conn: sqlite3.Connection) -> dict[str, int]:
    """Daily Cardmarket price guide snapshot (EUR)."""
    adapter = CardmarketPriceGuide()
    with db.ingestion_run(conn, adapter.source_id, "ingest.cardmarket_files") as run:
        run_id = run["run_id"]
        path, created_at = adapter.download()
        records = adapter.parse_file(path)
        # One full snapshot per day: replace, so a same-day re-run cannot double-count.
        counts = persist_records(
            conn, source_id=adapter.source_id, records=records, run_id=run_id, mode="replace"
        )
        run["rows_fetched"] = counts["rows"] + counts["rejected"]
        run["rows_loaded"] = counts["rows"]
        run["rows_rejected"] = counts["rejected"]
        run["bytes"] = path.stat().st_size
        log.info("cardmarket_files: %s (file createdAt=%s)", counts, created_at)
        return counts
