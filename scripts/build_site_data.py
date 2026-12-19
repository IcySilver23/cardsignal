"""Build the static data snapshot the public GitHub Pages site reads.

Reads the local CardSignal database in read-only mode and writes compact JSON files
under ``site/data/``. The site is a snapshot of the real rows: prices, signals,
quotes, grading ladders, forecasts and chart history all come from this database.
No row is invented and missing values stay null.

Usage:
    .venv/Scripts/python.exe scripts/build_site_data.py
    .venv/Scripts/python.exe scripts/build_site_data.py --shards-only --workers 8
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from datetime import date, timedelta
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from packages.grading import economics  # noqa: E402
from packages.indicators import build_series, summarise  # noqa: E402
from services.api import queries  # noqa: E402
from services.workers import grading_postage  # noqa: E402

DB_PATH = ROOT / "data" / "db" / "cardsignal.db"
OUT_DIR = ROOT / "site" / "data"
SHARDS = 128
CHUNK = 200
# Raw-price limits published beside the full ranking, so the public site can filter
# the list without recomputing it. The local API accepts any max_raw figure.
WORTH_RAW_CAPS = (5, 10, 25, 50, 100)
WORTH_RAW_FILE = "grading-worth-raw-{cap}.json"

FORECAST_COMMON = (
    "model_version",
    "created_at",
    "last_run",
    "horizon_days",
    "target",
    "method_text",
    "rules",
    "thresholds",
    "gate",
    "scope_evidence",
    "backtest",
    "split",
    "samples",
    "cards_published",
    "features",
    "published_slices",
)


def connect() -> sqlite3.Connection:
    conn = sqlite3.connect(f"file:{DB_PATH.as_posix()}?mode=ro", uri=True, timeout=30)
    conn.row_factory = sqlite3.Row
    return conn


def write_json(path: Path, value: Any) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8", newline="\n") as fh:
        json.dump(value, fh, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    size = tmp.stat().st_size
    tmp.replace(path)
    return size


def shard_for(card_key: str) -> int:
    h = 2166136261
    for byte in card_key.encode("utf-8"):
        h ^= byte
        h = (h * 16777619) & 0xFFFFFFFF
    return h % SHARDS


def compact_series(entry: dict[str, Any] | None) -> dict[str, Any] | None:
    """Keep the primary chart series with every point, dates and values separated.

    The chart only reads the non-null market points. Dates are daily consecutive in
    every materialised series, so the dates are represented by the first date and
    the count; if a series ever has gaps, explicit day offsets are stored. Equal
    consecutive values are run-length encoded and expanded again in store.js, so the
    chart receives every original print and tip value without repeating numbers.
    """
    if entry is None:
        return None
    points = [p for p in entry.get("points", []) if p.get("market") is not None]
    if not points:
        return None
    first = date.fromisoformat(points[0]["date"])
    offsets = [(date.fromisoformat(p["date"]) - first).days for p in points]
    consecutive = offsets == list(range(len(offsets)))
    runs: list[list[Any]] = []
    last: Any = object()
    for index, point in enumerate(points):
        value = point["market"]
        if value != last:
            runs.append([index, value])
            last = value
    out: dict[str, Any] = {
        "product_id": entry.get("product_id"),
        "source_id": entry.get("source_id"),
        "printing": entry.get("printing"),
        "currency": entry.get("currency"),
        "mapping_method": entry.get("mapping_method"),
        "mapping_confidence": entry.get("mapping_confidence"),
        "first_date": entry.get("first_date"),
        "last_date": entry.get("last_date"),
        "last_print": entry.get("last_print"),
        "interpolated": entry.get("interpolated"),
        "primary": True,
        "d0": points[0]["date"],
        "n": len(points),
        "r": runs,
    }
    if not consecutive:
        out["o"] = offsets
    return out


HEADLINE_BARS = """
SELECT m.product_id, m.source_id, m.printing, m.mapping_method, m.mapping_confidence,
       b.bar_date, b.agg_market, b.agg_low, b.agg_trend, b.currency,
       b.n_observations, b.staleness_days, b.is_interpolated
  FROM market_product m
  JOIN daily_bar b ON b.product_id = m.product_id
 WHERE m.product_id = ?
 ORDER BY b.bar_date
"""


def compact_series_from_bar_rows(rows: list[sqlite3.Row]) -> dict[str, Any] | None:
    """Compress one product's daily bars without building point dicts for every day."""
    points = [row for row in rows if row["agg_market"] is not None]
    if not points:
        return None
    first = date.fromisoformat(points[0]["bar_date"])
    offsets = [(date.fromisoformat(row["bar_date"]) - first).days for row in points]
    consecutive = offsets == list(range(len(offsets)))
    runs: list[list[Any]] = []
    last: Any = object()
    for index, row in enumerate(points):
        value = row["agg_market"]
        if value != last:
            runs.append([index, value])
            last = value
    meta = rows[0]
    newest = points[-1]
    last_print = (
        date.fromisoformat(newest["bar_date"])
        - timedelta(days=int(newest["staleness_days"]))
    ).isoformat()
    out: dict[str, Any] = {
        "product_id": meta["product_id"],
        "source_id": meta["source_id"],
        "printing": meta["printing"],
        "currency": meta["currency"],
        "mapping_method": meta["mapping_method"],
        "mapping_confidence": meta["mapping_confidence"],
        "first_date": rows[0]["bar_date"],
        "last_date": rows[-1]["bar_date"],
        "last_print": last_print,
        "interpolated": sum(1 for row in rows if row["is_interpolated"]),
        "primary": True,
        "d0": points[0]["bar_date"],
        "n": len(points),
        "r": runs,
    }
    if not consecutive:
        out["o"] = offsets
    return out


def primary_series_from_rows(
    rows: list[sqlite3.Row], card_key: str, variant: str, headline_product_id: str | None
) -> tuple[dict[str, Any] | None, dict[str, Any] | None, dict[str, Any] | None]:
    """Rebuild card_series rows into (series_payload, primary_compact, signals).

    Mirrors ``queries.card_series`` and ``queries._signals`` while reading the daily
    bars only once per card.
    """
    series: dict[str, dict[str, Any]] = {}
    for row in rows:
        entry = series.get(row["product_id"])
        if entry is None:
            entry = series[row["product_id"]] = {
                "product_id": row["product_id"],
                "source_id": row["source_id"],
                "printing": row["printing"],
                "currency": row["currency"],
                "mapping_method": row["mapping_method"],
                "mapping_confidence": row["mapping_confidence"],
                "points": [],
            }
        staleness = int(row["staleness_days"])
        bar_date = str(row["bar_date"])
        entry["points"].append(
            {
                "date": bar_date,
                "market": row["agg_market"],
                "low": row["agg_low"],
                "trend": row["agg_trend"],
                "observed": (
                    date.fromisoformat(bar_date) - timedelta(days=staleness)
                ).isoformat(),
                "staleness_days": staleness,
                "is_interpolated": bool(row["is_interpolated"]),
                "n_observations": int(row["n_observations"]),
            }
        )

    windowed: list[dict[str, Any]] = []
    for entry in series.values():
        points = entry["points"]
        drawn = [point for point in points if point["market"] is not None]
        windowed.append(
            {
                **entry,
                "first_date": points[0]["date"],
                "last_date": points[-1]["date"],
                "last_print": (drawn[-1]["observed"] if drawn else points[-1]["observed"]),
                "interpolated": sum(1 for point in points if point["is_interpolated"]),
            }
        )
    windowed.sort(key=lambda entry: (entry["source_id"], entry["product_id"]))

    primary = None
    if windowed:
        if headline_product_id:
            primary = next(
                (entry for entry in windowed if entry["product_id"] == headline_product_id),
                None,
            )
        if primary is None:
            matching = [
                entry
                for entry in windowed
                if queries._printing_key(entry["printing"]) == queries._printing_key(variant)
            ]
            primary = max(
                matching or windowed,
                key=lambda entry: (
                    entry["mapping_method"] in ("id", "id+printing"),
                    len(entry["points"]),
                ),
            )
        for entry in windowed:
            entry["primary"] = entry is primary

    signals = None
    if headline_product_id:
        sig_rows = [
            {
                "bar_date": row["bar_date"],
                "agg_market": row["agg_market"],
                "currency": row["currency"],
                "n_observations": row["n_observations"],
                "staleness_days": row["staleness_days"],
                "is_interpolated": row["is_interpolated"],
            }
            for row in rows
            if row["product_id"] == headline_product_id and row["currency"] == "USD"
        ]
        sig_rows.sort(key=lambda item: item["bar_date"])
        if sig_rows:
            built = build_series(sig_rows)
            if built.obs:
                signals = summarise(built)

    payload: dict[str, Any] | None = None
    compact: dict[str, Any] | None = None
    if windowed:
        payload = {"card_key": card_key, "variant": variant, "days": 0, "series": windowed}
        compact = compact_series(primary)
    return payload, compact, signals


def build_base_data(conn: sqlite3.Connection) -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    started = time.time()

    print("exporting catalogue...", flush=True)
    cat = queries.catalogue_page(conn, 0, 100000, "all", "change")
    rows = cat["results"]
    usd_keys = {row[0] for row in conn.execute("SELECT card_key FROM card_signal")}
    cols: list[str] = []
    for row in rows:
        for key in row:
            if key not in cols:
                cols.append(key)
    cols.append("_usd")
    compact_rows = []
    for row in rows:
        values = [row.get(col) for col in cols[:-1]]
        values.append(1 if row["card_key"] in usd_keys else 0)
        compact_rows.append(values)
    write_json(
        OUT_DIR / "cards.json",
        {
            "generated_at": date.today().isoformat(),
            "cols": cols,
            "counts": cat["counts"],
            "rows": compact_rows,
        },
    )
    print(f"  catalogue {len(rows)} rows in {time.time() - started:.1f}s", flush=True)

    print("exporting showcase, movers and forecast...", flush=True)
    showcase_rows = queries.showcase_cards(conn, 140)
    write_json(OUT_DIR / "showcase.json", {"returned": len(showcase_rows), "results": showcase_rows})
    write_json(OUT_DIR / "movers.json", queries.top_movers(conn, 3))
    report = queries.forecast_report(conn)
    write_json(
        OUT_DIR / "forecast.json",
        {
            "report": report,
            "rise": queries.forecast_cards(conn, "rise", 60, 0),
            "sink": queries.forecast_cards(conn, "sink", 60, 0),
        },
    )

    print("exporting rankings...", flush=True)
    worth = {}
    worth_by_cap: dict[int, dict[str, Any]] = {cap: {} for cap in WORTH_RAW_CAPS}
    for days in (7, 30, 90, 365, 0):
        t = time.time()
        worth[str(days)] = queries.grading_rank(conn, 120, days)
        for cap in WORTH_RAW_CAPS:
            worth_by_cap[cap][str(days)] = queries.grading_rank(
                conn, 120, days, max_raw=cap
            )
        print(f"  grading/worth fresh={days} in {time.time() - t:.1f}s", flush=True)
    write_json(OUT_DIR / "grading-worth.json", worth)
    for cap, payload in worth_by_cap.items():
        write_json(OUT_DIR / WORTH_RAW_FILE.format(cap=cap), payload)

    buy = {}
    for budget in (10, 25, 50, 100, 250):
        t = time.time()
        buy[str(budget)] = queries.buy_rank(conn, budget, 120)
        print(f"  buy budget={budget} in {time.time() - t:.1f}s", flush=True)
    write_json(OUT_DIR / "buy.json", buy)

    print("exporting shared metadata...", flush=True)
    gem_rates = [dict(row) for row in conn.execute("SELECT * FROM gem_rate")]
    gem_map = {}
    for row in gem_rates:
        gem_map[str(row["set_id"])] = row
    populations = {
        str(row["card_key"]): dict(row)
        for row in conn.execute("SELECT * FROM card_pop")
    }
    specs = {str(row["card_key"]): dict(row) for row in conn.execute("SELECT * FROM card_spec")}
    postage = grading_postage.planning_rows(conn)
    meta = {
        "generated_at": date.today().isoformat(),
        "status": {"db": "ok", **queries.status_snapshot(conn)},
        "forecast_report": report,
        "gem_rates": gem_map,
        "card_pops": populations,
        "card_specs": specs,
        "postage": postage,
        "assumptions": economics.DEFAULT_ASSUMPTIONS.as_dict(),
    }
    write_json(OUT_DIR / "meta.json", meta)
    print(f"base data done in {time.time() - started:.1f}s", flush=True)


# ── per-shard card details (run in worker processes) ────────────────────────

_W: dict[str, Any] = {}


def init_worker() -> None:
    conn = connect()
    report = queries.forecast_report(conn)
    queries.forecast_report = lambda _conn: report  # type: ignore[assignment]
    quotes_map: dict[str, list[dict[str, Any]]] = {}
    for row in conn.execute(
        """SELECT card_key, grading_company, grade, label, value, currency, observed_on,
                  source_id, source_url, picked_by, page_check, page_names, page_checked_at
             FROM graded_quote
            ORDER BY card_key, grading_company, grade DESC"""
    ):
        item = dict(row)
        key = item.pop("card_key")
        quotes_map.setdefault(key, []).append(item)
    refusal_map: dict[str, dict[str, Any]] = {}
    for row in conn.execute(
        """SELECT card_key, source_id, reason_kind, detail, candidates, search_url,
                  attempted_on, read_at
             FROM graded_quote_refusal
            ORDER BY attempted_on DESC"""
    ):
        item = dict(row)
        key = item.pop("card_key")
        refusal_map.setdefault(key, item)
    guide_map: dict[str, dict[str, Any]] = {}
    for row in conn.execute("SELECT * FROM guide_ungraded"):
        item = dict(row)
        key = str(item["card_key"])
        guide_map[key] = {
            "kind": "guide_ungraded",
            "value": round(float(item["value"]), 2),
            "currency": item["currency"],
            "label": item["label"],
            "observed_on": item["observed_on"],
            "source_id": item["source_id"],
            "source_url": item["source_url"],
        }
    cs_prices = {
        str(row["card_key"]): row["price"]
        for row in conn.execute("SELECT card_key, price FROM card_signal")
    }
    gem_map = {
        str(row["set_id"]): dict(row) for row in conn.execute("SELECT * FROM gem_rate")
    }
    pop_map = {
        str(row["card_key"]): dict(row) for row in conn.execute("SELECT * FROM card_pop")
    }
    psa_fees = [
        dict(row)
        for row in conn.execute(queries.GRADING_FEES)
        if str(row["company"]) == "PSA"
    ]
    psa_postage = grading_postage.planning_rows(conn).get("PSA") or {}
    meta_card = {
        str(row["card_key"]): {
            "metadata_fetched_at": row["updated_at"],
            "national_pokedex_numbers": row["national_pokedex_numbers"],
            "regulation_mark": row["regulation_mark"],
            "variant": row["variant"],
        }
        for row in conn.execute(
            "SELECT card_key, updated_at, national_pokedex_numbers, regulation_mark, variant FROM card"
        )
    }
    _W.update(
        conn=conn,
        quotes=quotes_map,
        refusals=refusal_map,
        guides=guide_map,
        cs_prices=cs_prices,
        gem=gem_map,
        pops=pop_map,
        psa_fees=psa_fees,
        psa_postage=psa_postage,
        meta_card=meta_card,
    )


def build_card_entry(card_key: str, base: dict[str, Any], refused: dict[str, str]) -> dict[str, Any]:
    conn: sqlite3.Connection = _W["conn"]
    quotes_map = _W["quotes"]
    refusal_map = _W["refusals"]
    guide_map = _W["guides"]
    cs_prices = _W["cs_prices"]
    gem_map = _W["gem"]
    pop_map = _W["pops"]
    psa_fees = _W["psa_fees"]
    psa_postage = _W["psa_postage"]

    hp = queries.headline_prices(conn, [card_key]).get(card_key, dict(queries.NO_HEADLINE))
    variant = str(base.get("variant") or "")
    headline = hp.get("headline_product_id")
    if headline:
        bar_rows = conn.execute(HEADLINE_BARS, (headline,)).fetchall()
        series_compact = compact_series_from_bar_rows(bar_rows) if bar_rows else None
        sig_rows = [
            {
                "bar_date": row["bar_date"],
                "agg_market": row["agg_market"],
                "currency": row["currency"],
                "n_observations": row["n_observations"],
                "staleness_days": row["staleness_days"],
                "is_interpolated": row["is_interpolated"],
            }
            for row in bar_rows
            if row["currency"] == "USD"
        ]
        signals_from_rows = None
        if sig_rows:
            built = build_series(sig_rows)
            if built.obs:
                signals_from_rows = summarise(built)
    else:
        rows = conn.execute(queries.SERIES, (card_key,)).fetchall()
        _payload, series_compact, signals_from_rows = primary_series_from_rows(
            rows, card_key, variant, headline
        )

    guide = guide_map.get(card_key) if card_key in refused else None
    if guide is None and hp.get("observed_measure") == "guide":
        guide = hp.get("raw_guide")
        raw_note = queries.guide_only_note(guide) if guide else None
    else:
        raw_note = queries.raw_note_for(guide) if guide else None
    raw_guide = guide
    raw_refusal = None if guide else refused.get(card_key)

    graded = queries.graded_sales(conn, card_key)
    quotes = quotes_map.get(card_key, [])
    quote_refusal = refusal_map.get(card_key)
    grading = queries.grading_comparison(conn, card_key)
    forecast = queries.forecast_for(conn, card_key)
    fc = {k: v for k, v in forecast.items() if k not in FORECAST_COMMON}

    # Holdings plan: the same arithmetic and inputs as queries.holdings, computed for
    # this card with the automatic observed chance and no user postage.
    own_guide = guide_map.get(card_key)
    raw_cs = cs_prices.get(card_key)
    if card_key in refused and own_guide is not None:
        hraw = own_guide["value"]
        hguide = own_guide
        hnote = queries.raw_note_for(own_guide)
        hrefusal = None
    elif card_key in refused:
        hraw = None
        hguide = None
        hnote = None
        hrefusal = refused.get(card_key)
    elif raw_cs is None and own_guide is not None:
        hraw = own_guide["value"]
        hguide = own_guide
        hnote = queries.guide_only_note(own_guide)
        hrefusal = None
    elif raw_cs is None:
        hraw = None
        hguide = None
        hnote = None
        hrefusal = None
    else:
        hraw = raw_cs
        hguide = None
        hnote = None
        hrefusal = None
    pop = pop_map.get(card_key)
    gem = gem_map.get(str(base.get("set_id") or ""))
    if pop and pop.get("rate") is not None:
        rate = float(pop["rate"])
    elif gem and gem.get("rate") is not None:
        rate = float(gem["rate"])
    else:
        rate = None
    plan = economics.grade_plan(
        quotes=quotes,
        sales=queries.psa_slab_sales(conn, card_key),
        raw_price=hraw,
        raw_currency="USD" if hraw is not None else None,
        raw_note=hnote,
        fee_rows=psa_fees,
        postage=psa_postage,
        chance_of_ten=rate,
        raw_refusal=hrefusal,
    )

    entry: dict[str, Any] = {
        "headline_product_id": hp.get("headline_product_id"),
        "observed_measure": hp.get("observed_measure"),
        "observed_price": hp.get("observed_price"),
        "observed_currency": hp.get("observed_currency"),
        "observed_date": hp.get("observed_date"),
        "observed_change30": hp.get("observed_change30"),
        "observed_source": hp.get("observed_source"),
        "observed_url": hp.get("observed_url"),
        "marketplace_price": hp.get("marketplace_price"),
        "marketplace_date": hp.get("marketplace_date"),
        "signals": signals_from_rows,
        "graded": graded if graded.get("count") else None,
        "quotes": quotes,
        "quote_refusal": quote_refusal,
        "raw_note": raw_note,
        "raw_guide": raw_guide,
        "raw_refusal": raw_refusal,
        "grading": grading,
        "fc": fc,
        "hraw": hraw,
        "hguide": hguide,
        "hnote": hnote,
        "hrefusal": hrefusal,
        "plan": plan,
        "series": series_compact,
    }
    mc = _W["meta_card"].get(card_key) or {}
    for key in ("metadata_fetched_at", "national_pokedex_numbers", "regulation_mark"):
        entry[key] = mc.get(key)
    return entry


def build_shard(shard: int, base_rows: list[dict[str, Any]]) -> tuple[int, int, int]:
    conn: sqlite3.Connection = _W["conn"]
    keys = [row["card_key"] for row in base_rows]
    refused = queries.first_edition_refusals(conn, keys)
    entries: dict[str, Any] = {}
    for base in base_rows:
        key = base["card_key"]
        entries[key] = build_card_entry(key, base, refused)
    path = OUT_DIR / "card" / f"{shard:03d}.json"
    size = write_json(path, entries)
    return shard, len(entries), size


def build_shards(workers: int, force: bool = False) -> None:
    conn = connect()
    started = time.time()
    print("loading catalogue index...", flush=True)
    cat = queries.catalogue_page(conn, 0, 100000, "all", "change")
    base_by_key = {row["card_key"]: row for row in cat["results"]}
    keys = list(base_by_key.keys())
    groups: dict[int, list[dict[str, Any]]] = {}
    for key in keys:
        groups.setdefault(shard_for(key), []).append(base_by_key[key])
    (OUT_DIR / "card").mkdir(parents=True, exist_ok=True)
    todo: dict[int, list[dict[str, Any]]] = {}
    skipped = 0
    total_bytes = 0
    for shard, shard_rows in sorted(groups.items()):
        path = OUT_DIR / "card" / f"{shard:03d}.json"
        if not force and path.exists() and path.stat().st_size > 1000:
            skipped += len(shard_rows)
            total_bytes += path.stat().st_size
        else:
            todo[shard] = shard_rows
    print(
        f"{len(keys)} cards in {len(groups)} shards; {skipped} cards already built; "
        f"{len(todo)} shards to build; workers={workers}",
        flush=True,
    )
    done = skipped
    if workers <= 1:
        init_worker()
        for shard, shard_rows in sorted(todo.items()):
            s, n, size = build_shard(shard, shard_rows)
            done += n
            total_bytes += size
            print(f"  shard {s:03d}: {n} cards, {size / 1024:.0f} KB ({done}/{len(keys)}) {time.time() - started:.0f}s", flush=True)
    else:
        with ProcessPoolExecutor(max_workers=workers, initializer=init_worker) as pool:
            futures = {
                pool.submit(build_shard, shard, shard_rows): shard
                for shard, shard_rows in sorted(todo.items())
            }
            for future in as_completed(futures):
                s, n, size = future.result()
                done += n
                total_bytes += size
                elapsed = time.time() - started
                print(
                    f"  shard {s:03d}: {n} cards, {size / 1024:.0f} KB "
                    f"({done}/{len(keys)}, {elapsed:.0f}s)",
                    flush=True,
                )
    print(f"card shards done: {done} cards, {total_bytes / (1024 * 1024):.1f} MB in {time.time() - started:.0f}s", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--shards-only", action="store_true", help="only rebuild site/data/card")
    parser.add_argument("--base-only", action="store_true", help="only rebuild the top-level data files")
    parser.add_argument("--workers", type=int, default=max(1, min(8, os.cpu_count() or 1)))
    parser.add_argument("--force-shards", action="store_true", help="rebuild card shards that already exist")
    args = parser.parse_args()
    if not DB_PATH.exists():
        raise SystemExit(f"database not found: {DB_PATH}")
    if not args.shards_only:
        conn = connect()
        build_base_data(conn)
        conn.close()
    if not args.base_only:
        build_shards(args.workers, force=args.force_shards)


if __name__ == "__main__":
    main()
