"""daily_bar: the lake's daily observations pivoted to one row per product per day.

Why materialise instead of reading the lake per request: measured on this machine,
reading 400 archive partitions with an Arrow product filter takes 5.5 s. `daily_bar`
is keyed (product_id, bar_date), so one card's 400 points are a handful of B-tree
seeks instead of 400 file opens.

Aggregates only. `open/high/low/close` stay NULL: no source reports transaction-level
prices, so there is nothing honest to put in them, and no candlesticks are drawn from
daily averages (docs/DATABASE_SCHEMA.md §2).

Gaps between two real observations of the same product are written as carried rows —
`is_interpolated=1`, the value of the observation being carried, `staleness_days`
counting from it — and only for gaps of at most `MAX_GAP_DAYS`. A longer absence is
missing data, and a chart should show a hole rather than a month of dashes. Nothing is
written after a product's last real observation, so no bar invents a price that was
never seen, and nothing is extrapolated forward.

Only products mapped to a card are materialised: every chart is asked for by card, and
the unmapped ~170k products would be ten times the rows to answer nothing.

Three ways in, and they share one loop:

* `build_bars()` rebuilds a window (a first fill, or a deliberate depth change). It
  replaces the window rather than appending, so it is idempotent.
* `build_product_bars()` rebuilds the same window for named products only, at any
  depth: a card whose one market value sits before the default window needs its own
  product built deeper without rebuilding the other ~90k.
* `build_missing_bars()` builds only the days newer than the last one built, which is
  what the scheduler runs after a capture. It seeds the gap state from the last built
  day, so a carry that straddles the boundary is still carried, and it drops bars whose
  product has since lost its card mapping.
"""

from __future__ import annotations

import sqlite3
import time
from collections import defaultdict
from datetime import date, timedelta
from typing import Any

from packages.common import db, lake
from packages.common.log import get_logger

log = get_logger(__name__)

BAR_SOURCE = "derived"
DEFAULT_DAYS = 400
MAX_GAP_DAYS = 7
# How far back the incremental build looks for the observation a gap carries from.
SEED_DAYS = 30

JOB_NAME = "derive.daily_bars"
# Derived jobs belong to no marketplace. `internal` is a registered source so an
# ingestion_run row can name it without pretending a capture happened.
RUN_SOURCE = "internal"

MARKET_KIND = "aggregate_market"
LOW_KIND = "aggregate_low"
# Each source's own central estimate fills `agg_trend`: TCGplayer publishes `mid`,
# Cardmarket publishes `trend`. A bar holds one source, so the two never mix.
TREND_KIND = {
    "tcgcsv_archive": "aggregate_mid",
    "tcgcsv_live": "aggregate_mid",
    "cardmarket_files": "aggregate_trend",
}
DEFAULT_TREND_KIND = "aggregate_mid"

READ_COLUMNS = ["product_id", "price_kind", "value", "currency"]

INSERT_BAR = """
INSERT OR REPLACE INTO daily_bar
  (product_id, bar_date, agg_market, agg_low, agg_trend, currency,
   n_observations, staleness_days, is_interpolated, bar_source)
VALUES (?,?,?,?,?,?,?,?,?,?)
"""

# The window is cleared before it is rebuilt. Scoped to mapped products of one source:
# a run for tcgcsv_archive must not delete Cardmarket's bars for the same days.
CLEAR = """
DELETE FROM daily_bar
 WHERE bar_date BETWEEN ? AND ?
   AND product_id IN (
         SELECT product_id FROM market_product
          WHERE source_id = ? AND card_key IS NOT NULL)
"""

RECORD_DAY = """
INSERT OR REPLACE INTO bar_day (source_id, bar_date, bars, carried, built_at)
VALUES (?,?,?,?,?)
"""

# Rebuild a lost ledger from the bars it describes.
SEED_LEDGER = """
INSERT OR IGNORE INTO bar_day (source_id, bar_date, bars, carried, built_at)
SELECT m.source_id, b.bar_date, COUNT(*), COALESCE(SUM(b.is_interpolated), 0), ?
  FROM daily_bar b
  JOIN market_product m ON m.product_id = b.product_id
 WHERE m.source_id = ?
 GROUP BY m.source_id, b.bar_date
"""

CLEAR_DAY = "DELETE FROM bar_day WHERE source_id = ? AND bar_date BETWEEN ? AND ?"

# A targeted build clears one product's window, never the day it shares with others.
CLEAR_PRODUCT = "DELETE FROM daily_bar WHERE product_id = ? AND bar_date BETWEEN ? AND ?"

# A product that lost its card mapping must lose its bars: nothing reads them by
# card any more, and a stale series would outlive the decision that made it.
# Written against the small table, not the big one: driving from the ~170k unmapped
# products is a PK seek each, where joining every bar row instead took 90 s.
PRUNE = """
DELETE FROM daily_bar
 WHERE product_id IN (
       SELECT product_id FROM market_product WHERE card_key IS NULL)
"""

REPORT = """
SELECT m.source_id,
       COUNT(*)                        AS bars,
       COUNT(DISTINCT b.product_id)    AS products,
       MIN(b.bar_date)                 AS first_date,
       MAX(b.bar_date)                 AS last_date,
       SUM(b.is_interpolated)          AS interpolated
  FROM daily_bar b
  JOIN market_product m ON m.product_id = b.product_id
 GROUP BY m.source_id
 ORDER BY m.source_id
"""


def trend_kind(source_id: str) -> str:
    return TREND_KIND.get(source_id, DEFAULT_TREND_KIND)


def mapped_products(
    conn: sqlite3.Connection, source_ids: list[str] | None = None
) -> dict[str, set[str]]:
    """The product ids that belong to a card, grouped by market source."""
    sql = "SELECT source_id, product_id FROM market_product WHERE card_key IS NOT NULL"
    params: list[Any] = []
    if source_ids:
        sql += f" AND source_id IN ({','.join('?' * len(source_ids))})"
        params.extend(source_ids)
    found: dict[str, set[str]] = defaultdict(set)
    for row in conn.execute(sql, params):
        found[str(row["source_id"])].add(str(row["product_id"]))
    return dict(found)


def seed_bar_days(conn: sqlite3.Connection, source_id: str) -> int:
    """Record captured days that already have bars but no ledger entry.

    The ledger is derived, so it has to be re-derivable whenever it is lost or partial:
    without this, a dropped or half-written `bar_day` makes the next nightly run
    re-materialise 400 days. `INSERT OR IGNORE` keeps the pass a no-op when the ledger
    is already complete, which costs a grouped scan of one source's bars (~2 s at the
    400-day depth) once a day and nothing else.
    """
    seeded = conn.execute(SEED_LEDGER, (db.utcnow(), source_id)).rowcount
    conn.commit()
    if seeded:
        log.warning(
            "bar_day had no ledger for %s; seeded %s day(s) from the bars already built",
            source_id,
            f"{seeded:,}",
        )
    return int(seeded or 0)


def missing_days(conn: sqlite3.Connection, source_id: str) -> list[str]:
    """Captured days newer than the last day this source has materialised.

    Only the forward edge moves. Depth is a deliberate choice (`build_bars --days`),
    so a nightly run must not silently materialise the whole archive the first time it
    fires: the lake holds 1,033 days and this table would grow to ~13M rows on its own.
    A source with no bars at all gets its newest day, so a newly added source appears
    on the chart; the history behind it is a `--days` decision.
    """
    last = conn.execute(
        "SELECT MAX(bar_date) FROM bar_day WHERE source_id = ?", (source_id,)
    ).fetchone()[0]
    dates = lake.partition_dates(source_id)
    if last is None:
        return dates[-1:]
    return [day for day in dates if day > str(last)]


def _window(source_id: str, days: int, window_end: str | None) -> list[str]:
    """The last `days` captured dates for a source, oldest first."""
    dates = lake.partition_dates(source_id)
    if window_end:
        dates = [day for day in dates if day <= window_end]
    return dates[-days:] if days > 0 else dates


def _observations(
    table, trend_kind_value: str
) -> dict[str, tuple[tuple[float | None, float | None, float | None], str, int]]:
    """product_id -> ((market, low, trend), currency, kinds observed) for one day."""
    ids = table.column("product_id").to_pylist()
    kinds = table.column("price_kind").to_pylist()
    values = table.column("value").to_pylist()
    currencies = table.column("currency").to_pylist()

    by_kind: dict[str, dict[str, float]] = {}
    currency_of: dict[str, str] = {}
    for index, product_id in enumerate(ids):
        by_kind.setdefault(product_id, {})[kinds[index]] = values[index]
        currency_of[product_id] = currencies[index]

    out: dict[str, tuple[tuple[float | None, float | None, float | None], str, int]] = {}
    for product_id, observed in by_kind.items():
        aggregates = (
            observed.get(MARKET_KIND),
            observed.get(LOW_KIND),
            observed.get(trend_kind_value),
        )
        if all(value is None for value in aggregates):
            continue  # nothing this table can hold: no market, low or central estimate
        out[product_id] = (aggregates, currency_of[product_id], len(observed))
    return out


def _bar(
    product_id: str,
    day: str,
    aggregates: tuple[float | None, float | None, float | None],
    currency: str,
    n_observations: int,
    staleness_days: int,
    interpolated: bool,
) -> tuple:
    market, low, trend = aggregates
    return (
        product_id,
        day,
        market,
        low,
        trend,
        currency,
        n_observations,
        staleness_days,
        1 if interpolated else 0,
        BAR_SOURCE,
    )


def _days_between(earlier: str, later: str) -> int:
    return (date.fromisoformat(later) - date.fromisoformat(earlier)).days


def _shift(day: str, days: int) -> str:
    return (date.fromisoformat(day) + timedelta(days=days)).isoformat()


def _seed_state(
    conn: sqlite3.Connection, source_id: str, before_day: str
) -> dict[str, tuple[str, tuple[float | None, float | None, float | None], str]]:
    """The last real observation per product from bars already built.

    Keyed on the observation date rather than the bar date: a bar written on the last
    built day may itself be a carried one, and carrying from it as if it were observed
    would restart the staleness count on every nightly run.
    """
    rows = conn.execute(
        """SELECT b.product_id, b.bar_date, b.staleness_days,
                  b.agg_market, b.agg_low, b.agg_trend, b.currency
             FROM daily_bar b
             JOIN market_product m ON m.product_id = b.product_id
            WHERE m.source_id = ?
              AND b.bar_date < ?
              AND b.bar_date >= date(?, ?)""",
        (source_id, before_day, before_day, f"-{SEED_DAYS} days"),
    ).fetchall()

    state: dict[str, tuple[str, tuple[float | None, float | None, float | None], str]] = {}
    for row in rows:
        product_id = str(row["product_id"])
        current = state.get(product_id)
        if current is not None and str(row["bar_date"]) <= current[0]:
            continue
        observed = _shift(str(row["bar_date"]), -int(row["staleness_days"]))
        state[product_id] = (
            observed,
            (row["agg_market"], row["agg_low"], row["agg_trend"]),
            str(row["currency"]),
        )
    return state


def _build_days(
    conn: sqlite3.Connection,
    source_id: str,
    product_ids: set[str],
    days: list[str],
    state: dict[str, tuple[str, tuple[float | None, float | None, float | None], str]],
    entry: dict[str, Any],
    progress: Any = None,
    record_days: bool = True,
) -> None:
    """Build each day in order, carrying gaps and recording the day in `bar_day`."""
    kind = trend_kind(source_id)
    for day in days:
        table = lake.read_day(source_id, day, columns=READ_COLUMNS, product_ids=product_ids)
        day_bars = day_carried = 0
        rows: list[tuple] = []

        if table is not None and table.num_rows:
            for product_id, (aggregates, currency, n_observed) in _observations(
                table, kind
            ).items():
                previous = state.get(product_id)
                if previous is not None:
                    missing = _days_between(previous[0], day) - 1
                    if 0 < missing <= MAX_GAP_DAYS:
                        for offset in range(1, missing + 1):
                            rows.append(
                                _bar(
                                    product_id,
                                    _shift(previous[0], offset),
                                    previous[1],
                                    previous[2],
                                    0,
                                    offset,
                                    True,
                                )
                            )
                            day_carried += 1
                rows.append(_bar(product_id, day, aggregates, currency, n_observed, 0, False))
                day_bars += 1
                state[product_id] = (day, aggregates, currency)

        conn.executemany(INSERT_BAR, rows)
        entry["bars"] += day_bars
        entry["carried"] += day_carried
        # A build that covers only some products must not claim the whole day: the
        # counts in `bar_day` are how `--missing` decides what is left to do.
        if record_days:
            conn.execute(RECORD_DAY, (source_id, day, day_bars, day_carried, db.utcnow()))
        conn.commit()  # per day: the catalogue crawl shares this database
        if progress is not None:
            progress(source_id, day, day_bars, day_carried)


def prune_orphan_bars(conn: sqlite3.Connection) -> int:
    """Drop bars whose product no longer carries a card mapping."""
    deleted = conn.execute(PRUNE).rowcount
    conn.commit()
    return int(deleted or 0)


def new_product_ids(
    conn: sqlite3.Connection, source_ids: list[str] | None = None
) -> dict[str, set[str]]:
    """Mapped products with no bar at all: what a re-map created and a build has not
    covered yet. A product mapped after the last full window has no history until
    something builds it, and the nightly `--missing` run cannot: its days were already
    recorded, so the day looks done."""
    built = {row[0] for row in conn.execute("SELECT DISTINCT product_id FROM daily_bar")}
    return {
        source: ids - built
        for source, ids in mapped_products(conn, source_ids).items()
        if ids - built
    }


def build_bars(
    conn: sqlite3.Connection,
    *,
    days: int = DEFAULT_DAYS,
    source_ids: list[str] | None = None,
    window_end: str | None = None,
    progress: Any = None,
    only_new: bool = False,
) -> dict[str, Any]:
    """Rebuild `days` of daily bars for every mapped product. Idempotent.

    `only_new` restricts the run to products that have no bar yet, and clears and
    records per product instead of per day, so it can run in minutes after a re-map
    without disturbing the days the rest of the catalogue already has.
    """
    started = time.time()
    products_by_source = (new_product_ids if only_new else mapped_products)(conn, source_ids)
    report: dict[str, Any] = {}
    total_bars = total_carried = 0

    for source_id in sorted(products_by_source):
        product_ids = products_by_source[source_id]
        dates = _window(source_id, days, window_end)
        entry: dict[str, Any] = {
            "products": len(product_ids),
            "dates": len(dates),
            "first_date": dates[0] if dates else None,
            "last_date": dates[-1] if dates else None,
            "bars": 0,
            "carried": 0,
        }
        report[source_id] = entry
        if not product_ids or not dates:
            continue

        if only_new:
            # Per product: a day-wide delete would take the other products' bars with it.
            for product_id in product_ids:
                conn.execute(CLEAR_PRODUCT, (product_id, dates[0], dates[-1]))
        else:
            conn.execute(CLEAR, (dates[0], dates[-1], source_id))
            conn.execute(CLEAR_DAY, (source_id, dates[0], dates[-1]))
        conn.commit()
        _build_days(
            conn, source_id, product_ids, dates, {}, entry, progress,
            record_days=not only_new,
        )

        total_bars += entry["bars"]
        total_carried += entry["carried"]
        log.info("bars %s: %s", source_id, entry)

    report["total"] = {
        "bars": total_bars,
        "carried": total_carried,
        "elapsed_s": round(time.time() - started, 1),
    }
    return report


def build_product_bars(
    conn: sqlite3.Connection,
    product_ids: list[str],
    *,
    days: int = 0,
    window_end: str | None = None,
    progress: Any = None,
) -> dict[str, Any]:
    """Rebuild the window for the named products only, at any depth.

    A card whose only market value is older than the default 400-day window cannot be
    priced by `build_bars`: at that depth its days hold no market value. This rebuilds
    exactly the products named, over `days` of the lake (`0` is everything held), and
    leaves `bar_day` alone — the days were built for the whole catalogue already, and a
    targeted run must not claim them. Each product's window is cleared first, so a
    re-run is idempotent. It refuses nothing silently: an id with no card mapping is
    returned under `unmapped`, because a bar nothing reads by card is wasted work.
    """
    started = time.time()
    wanted = list(dict.fromkeys(str(product_id) for product_id in product_ids))
    known: dict[str, sqlite3.Row] = {}
    for start in range(0, len(wanted), 500):  # SQLite caps bound parameters
        chunk = wanted[start : start + 500]
        for row in conn.execute(
            "SELECT product_id, source_id, card_key FROM market_product WHERE product_id IN ("
            + ",".join("?" * len(chunk))
            + ")",
            chunk,
        ):
            known[str(row["product_id"])] = row

    unmapped = [
        product_id
        for product_id in wanted
        if product_id not in known or known[product_id]["card_key"] is None
    ]
    by_source: dict[str, set[str]] = defaultdict(set)
    for product_id in wanted:
        row = known.get(product_id)
        if row is not None and row["card_key"] is not None:
            by_source[str(row["source_id"])].add(product_id)

    report: dict[str, Any] = {}
    total_bars = total_carried = 0
    for source_id in sorted(by_source):
        product_set = by_source[source_id]
        dates = _window(source_id, days, window_end)
        entry = _entry(len(product_set))
        entry.update(
            dates=len(dates),
            first_date=dates[0] if dates else None,
            last_date=dates[-1] if dates else None,
        )
        report[source_id] = entry
        if not dates:
            continue
        # Per product: a day-wide delete would take the other products' bars with it.
        for product_id in sorted(product_set):
            conn.execute(CLEAR_PRODUCT, (product_id, dates[0], dates[-1]))
        conn.commit()
        _build_days(
            conn, source_id, product_set, dates, {}, entry, progress, record_days=False
        )
        total_bars += entry["bars"]
        total_carried += entry["carried"]
        log.info("product bars %s: %s", source_id, entry)

    report["unmapped"] = unmapped
    report["total"] = {
        "products": len(wanted) - len(unmapped),
        "bars": total_bars,
        "carried": total_carried,
        "elapsed_s": round(time.time() - started, 1),
    }
    return report


def _entry(product_count: int) -> dict[str, Any]:
    return {
        "products": product_count,
        "dates": 0,
        "first_date": None,
        "last_date": None,
        "bars": 0,
        "carried": 0,
    }


def build_missing_bars(
    conn: sqlite3.Connection,
    *,
    source_ids: list[str] | None = None,
    progress: Any = None,
) -> dict[str, Any]:
    """Build only the captured days that have no bars yet. What the scheduler runs."""
    started = time.time()
    pruned = prune_orphan_bars(conn)
    products_by_source = mapped_products(conn, source_ids)
    report: dict[str, Any] = {
        source_id: _entry(len(product_ids))
        for source_id, product_ids in products_by_source.items()
    }
    pending = {
        source_id: missing_days(conn, source_id) for source_id in products_by_source
    }
    total_bars = total_carried = 0

    # Nothing captured since the last build: stop before the ledger scan and the seed,
    # which together read every bar row. The hourly trigger must stay cheap. Pending
    # work is also what reconciles a lost ledger, so this cannot skip the repair path.
    if any(pending.values()):
        for source_id, product_ids in sorted(products_by_source.items()):
            if not pending[source_id]:
                continue
            seed_bar_days(conn, source_id)
            dates = missing_days(conn, source_id)
            if not dates or not product_ids:
                continue
            entry = report[source_id]
            entry.update(
                dates=len(dates), first_date=dates[0], last_date=dates[-1]
            )
            state = _seed_state(conn, source_id, dates[0])
            _build_days(conn, source_id, product_ids, dates, state, entry, progress)
            total_bars += entry["bars"]
            total_carried += entry["carried"]
            log.info("bars %s: %s", source_id, entry)

    report["total"] = {
        "bars": total_bars,
        "carried": total_carried,
        "pruned": pruned,
        "elapsed_s": round(time.time() - started, 1),
    }
    return report


def run_incremental_bars(conn: sqlite3.Connection) -> dict[str, Any]:
    """Scheduler entry point: today's capture into the chart, plus history for
    products mapped since the last build.

    The missing-days pass keeps the chart current; the new-product pass is what stops
    a re-mapped card from waiting for its next observation. Its days were already
    recorded, so without it a card mapped last night has no price for weeks.
    """
    with db.ingestion_run(conn, RUN_SOURCE, JOB_NAME) as run:
        result = build_missing_bars(conn)
        backfill = build_bars(conn, only_new=True)
        for key in ("bars", "carried", "elapsed_s"):
            result["total"][key] = result["total"].get(key, 0) + backfill["total"][key]
        result["new_products"] = {
            source: entry["products"] for source, entry in backfill.items() if source != "total"
        }
        run["rows_loaded"] = result["total"]["bars"]
        run["rows_fetched"] = result["total"]["bars"] + result["total"]["carried"]
    log.info("daily bars: %s", result["total"])
    return result


def bar_report(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """What is materialised now, per source. Read-only."""
    return [dict(row) for row in conn.execute(REPORT)]
