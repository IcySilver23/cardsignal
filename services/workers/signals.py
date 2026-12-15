"""card_signal: the observation-grid indicators, materialised once a night.

A rail that wants to rank cards by movement cannot read 9.4M bars per page load, and
recomputing 23k series per request would cost minutes. So the indicators are computed
once, from `daily_bar`, and written to one row per card.

What is stored is not a score. It is the evidence a score will later be allowed to
use: percent change across 30/90/180 prints, distance from the 365-day high, drawdown,
moving averages, RSI, per-print volatility, the nearest confirmed level, and how often
the marketplace republished a value. Each number came from `packages/indicators`, so
the same definitions the card page shows are the ones written here — a card's row and
its page cannot disagree about what "30 prints" means.

Cohort context rides along in the same row. A +31.8% 90-print move means nothing on
its own; against a set median of +4.1% and the 86th percentile of its rarity it does.
A cohort with fewer than five priced members is left NULL rather than measured against
two other cards, per `TECHNICAL_ANALYSIS_DESIGN.md §5`.

The whole table is replaced inside one transaction: it is derived, so a failed run
leaves yesterday's rows intact rather than a half-written set.
"""

from __future__ import annotations

import sqlite3
import time
from collections import defaultdict
from statistics import median
from typing import Any, Iterable

from packages.common import db
from packages.common.log import get_logger
from packages.indicators import build_series, summarise
from services.api import queries

log = get_logger(__name__)

JOB_NAME = "derive.card_signals"
# Derived jobs run under the `internal` source, which exists only so a run can be
# ledgered without pretending a marketplace was captured.
RUN_SOURCE = "internal"
# `headline_prices` takes a key list; 400 keeps its SQL parameter count sane.
CHUNK = 400
# Below this many priced members, a cohort median is not a benchmark (§5).
MIN_COHORT = 5

BARS = """
SELECT bar_date, agg_market, currency, n_observations, staleness_days, is_interpolated
  FROM daily_bar
 WHERE product_id = ? AND currency = 'USD'
 ORDER BY bar_date
"""

KEYS = """
SELECT DISTINCT card_key
  FROM market_product
 WHERE card_key IS NOT NULL AND mapping_status <> 'unmapped'
 ORDER BY card_key
"""

META = "SELECT card_key, set_id, rarity FROM card WHERE card_key IN ({placeholders})"

COLUMNS = [
    "card_key", "product_id", "asof", "price",
    "change_30", "change_90", "change_180",
    "range_365", "high_365", "low_365", "drawdown_90",
    "sma_20", "sma_50", "rsi_14", "vol_30",
    "support_price", "support_status", "resistance_price", "resistance_status",
    "prints_90", "median_gap_days", "staleness_days",
    "set_id", "rarity", "set_median_90", "set_pct_90",
    "rarity_median_90", "rarity_pct_90", "computed_at",
]

INSERT = (
    f"INSERT OR REPLACE INTO card_signal ({', '.join(COLUMNS)}) "
    f"VALUES ({', '.join('?' * len(COLUMNS))})"
)


def _chunks(items: list[str], size: int) -> Iterable[list[str]]:
    for start in range(0, len(items), size):
        yield items[start : start + size]


def _row(conn: sqlite3.Connection, card_key: str, headline: dict[str, Any], meta: tuple) -> dict[str, Any] | None:
    """One card's signals, or None when its headline product has no print."""
    series = build_series(conn.execute(BARS, (headline["headline_product_id"],)))
    if not series.obs:
        return None
    signals = summarise(series)
    levels = signals["levels"]
    support = levels["support"] or {}
    resistance = levels["resistance"] or {}
    grid = signals["grid"]
    prints = signals["prints_90d"]
    return {
        "card_key": card_key,
        "product_id": headline["headline_product_id"],
        "asof": grid["last"],
        "price": signals["last"],
        "change_30": signals["change_30"]["value"],
        "change_90": signals["change_90"]["value"],
        "change_180": signals["change_180"]["value"],
        "range_365": signals["range_365"]["value"],
        # A five-print card is `warming_up` and reports no high or low at all: it gets
        # NULLs, not zeros, because a zero would read as a price.
        "high_365": signals["range_365"].get("high"),
        "low_365": signals["range_365"].get("low"),
        "drawdown_90": signals["drawdown_90"]["value"],
        "sma_20": signals["sma_20"]["value"],
        "sma_50": signals["sma_50"]["value"],
        "rsi_14": signals["rsi_14"]["value"],
        "vol_30": signals["volatility_30"]["value"],
        "support_price": support.get("price"),
        "support_status": support.get("status"),
        "resistance_price": resistance.get("price"),
        "resistance_status": resistance.get("status"),
        "prints_90": prints["prints"],
        "median_gap_days": prints["median_gap_days"],
        "staleness_days": signals["change_30"]["staleness_days"],
        "set_id": meta[0] if meta else None,
        "rarity": meta[1] if meta else None,
        "set_median_90": None,
        "set_pct_90": None,
        "rarity_median_90": None,
        "rarity_pct_90": None,
    }


def _rank(rows: list[dict[str, Any]], cohort: str, median_field: str, pct_field: str) -> int:
    """Write the cohort median and the card's percentile of it, in place.

    The percentile is mid-rank on ties: `(below + ties/2) / n`. Two cards at the same
    value get the same percentile, and the field cannot sum past 100.
    """
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        if row[cohort] and row["change_90"] is not None:
            groups[row[cohort]].append(row)
    measured = 0
    for members in groups.values():
        if len(members) < MIN_COHORT:
            continue
        values = [row["change_90"] for row in members]
        middle = median(values)
        for row in members:
            value = row["change_90"]
            below = sum(1 for other in values if other < value)
            ties = sum(1 for other in values if other == value)
            row[median_field] = round(middle, 2)
            row[pct_field] = round((below + ties / 2) / len(values) * 100, 1)
            measured += 1
    return measured


def derive_card_signals(
    conn: sqlite3.Connection,
    *,
    keys: list[str] | None = None,
    limit: int | None = None,
) -> dict[str, Any]:
    """Recompute every card's signals and replace the table."""
    started = time.time()
    card_keys = list(keys) if keys is not None else [row[0] for row in conn.execute(KEYS)]
    if limit:
        card_keys = card_keys[:limit]

    rows: list[dict[str, Any]] = []
    skipped = 0
    for chunk in _chunks(card_keys, CHUNK):
        headlines = queries.headline_prices(conn, chunk)
        placeholders = ",".join("?" * len(chunk))
        meta = {
            row["card_key"]: (row["set_id"], row["rarity"])
            for row in conn.execute(META.format(placeholders=placeholders), chunk)
        }
        for key in chunk:
            headline = headlines.get(key)
            row = _row(conn, key, headline, meta.get(key)) if headline else None
            if row is None:
                skipped += 1
                continue
            rows.append(row)

    in_set = _rank(rows, "set_id", "set_median_90", "set_pct_90")
    in_rarity = _rank(rows, "rarity", "rarity_median_90", "rarity_pct_90")

    computed_at = db.utcnow()
    for row in rows:
        row["computed_at"] = computed_at

    with conn:
        conn.execute("DELETE FROM card_signal")
        conn.executemany(INSERT, [[row[column] for column in COLUMNS] for row in rows])

    result = {
        "cards_considered": len(card_keys),
        "cards_written": len(rows),
        "cards_skipped": skipped,
        "with_set_context": in_set,
        "with_rarity_context": in_rarity,
        "seconds": round(time.time() - started, 1),
        "computed_at": computed_at,
    }
    log.info("card signals: %s", result)
    return result


def run_card_signals(conn: sqlite3.Connection) -> dict[str, Any]:
    """Scheduler entry point."""
    with db.ingestion_run(conn, RUN_SOURCE, JOB_NAME) as run:
        result = derive_card_signals(conn)
        run["rows_loaded"] = result["cards_written"]
        run["rows_fetched"] = result["cards_considered"]
    return result


def signal_report(conn: sqlite3.Connection) -> dict[str, Any]:
    """What is materialised now. Read-only."""
    row = conn.execute(
        """SELECT COUNT(*) AS cards,
                  COUNT(change_90) AS with_90,
                  COUNT(set_pct_90) AS with_set_context,
                  MIN(asof) AS first_asof,
                  MAX(asof) AS last_asof,
                  MAX(computed_at) AS computed_at
             FROM card_signal"""
    ).fetchone()
    return dict(row)
