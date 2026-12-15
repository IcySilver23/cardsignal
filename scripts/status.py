"""Operational status: what data we hold, how fresh it is, what failed.

    .venv/Scripts/python.exe scripts/status.py
"""

from __future__ import annotations

import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from packages.common import config, db, lake  # noqa: E402


def scalar(conn, sql: str, *params):
    row = conn.execute(sql, params).fetchone()
    return row[0] if row else None


def lake_by_source() -> dict[str, dict[str, object]]:
    """Partition counts per source straight off the directory layout."""
    out: dict[str, dict[str, object]] = defaultdict(lambda: {"partitions": 0, "bytes": 0, "first": None, "last": None})
    root = lake.LAKE_ROOT
    if not root.exists():
        return {}
    for src_dir in root.glob("source=*"):
        source_id = src_dir.name.split("=", 1)[1]
        dates = sorted(p.name.split("=", 1)[1] for p in src_dir.glob("date=*") if p.is_dir())
        entry = out[source_id]
        entry["partitions"] = len(dates)
        entry["bytes"] = sum(f.stat().st_size for f in src_dir.rglob("*.parquet"))
        if dates:
            entry["first"] = dates[0]
            entry["last"] = dates[-1]
    return out


def main() -> int:
    conn = db.connect(readonly=True)
    print(f"database: {config.DB_PATH}")

    print("\n== observation series (parquet lake) ==")
    stats = lake_by_source()
    if not stats:
        print("  lake empty")
    for source_id, entry in sorted(stats.items()):
        print(f"  {source_id:16s} partitions={entry['partitions']:>5}  "
              f"{entry['first']} -> {entry['last']}  {entry['bytes']/1e6:>8.1f} MB")

    print("\n== latest known prices (sqlite) ==")
    print("  latest_price = newest observation we hold, NOT a current quote")
    if _has(conn, "latest_known_price", kind="view"):
        for row in conn.execute(
            """SELECT source_id, COUNT(*) AS known, SUM(is_current) AS current,
                      MIN(observed_date) AS oldest, MAX(observed_date) AS newest
                 FROM latest_known_price GROUP BY source_id ORDER BY source_id"""
        ):
            current = row["current"] or 0
            pct = 100.0 * current / row["known"] if row["known"] else 0.0
            print(f"  {row['source_id']:16s} known={row['known']:>9,}  "
                  f"current(<=2d)={current:>9,} ({pct:5.1f}%)  "
                  f"{row['oldest']} -> {row['newest']}")
    else:
        print("  migration 003 not applied: run scripts/init_db.py for freshness columns")
        for row in conn.execute(
            """SELECT source_id, COUNT(*) AS n, MAX(observed_date) AS newest
                 FROM latest_price GROUP BY source_id ORDER BY source_id"""
        ):
            print(f"  {row['source_id']:16s} rows={row['n']:>9,}  newest={row['newest']}")

    print("\n== catalog ==")
    products = scalar(conn, "SELECT COUNT(*) FROM market_product")
    unmapped = scalar(conn, "SELECT COUNT(*) FROM market_product WHERE mapping_status='unmapped'")
    print(f"  market_product: {products:,} (unmapped: {unmapped:,})")
    print(f"  cards: {scalar(conn, 'SELECT COUNT(*) FROM card'):,}   "
          f"sets: {scalar(conn, 'SELECT COUNT(*) FROM card_set'):,}")
    if _has(conn, "sale"):
        print(f"  sale rows: {scalar(conn, 'SELECT COUNT(*) FROM sale'):,}")
    else:
        print("  sale rows: table not yet created (Phase 3 migration)")

    print("\n== last runs ==")
    for row in conn.execute(
        """SELECT job_name, status, started_at, rows_loaded, rows_rejected, error
             FROM ingestion_run WHERE run_id IN (
                 SELECT MAX(run_id) FROM ingestion_run GROUP BY job_name
             ) ORDER BY job_name"""
    ):
        err = f"  error={row['error'][:60]}" if row["error"] else ""
        print(f"  {row['job_name']:26s} {row['status']:8s} {row['started_at']}  "
              f"loaded={row['rows_loaded']:,} rejected={row['rows_rejected']:,}{err}")

    print("\n== archive backfill ==")
    total = scalar(conn, "SELECT COUNT(*) FROM archive_fetch") or 0
    if total:
        for status, n in conn.execute("SELECT status, COUNT(*) FROM archive_fetch GROUP BY status ORDER BY status"):
            print(f"  {status:8s} {n}")
        row = conn.execute(
            "SELECT MIN(archive_date), MAX(archive_date) FROM archive_fetch WHERE status='ok'"
        ).fetchone()
        print(f"  ok range: {row[0]} -> {row[1]}")
    else:
        print("  no archive attempts recorded yet")

    print("\n== data quality (open issues) ==")
    rows = list(conn.execute(
        """SELECT kind, severity, COUNT(*) AS n FROM data_quality_issue
            WHERE resolved_at IS NULL GROUP BY kind, severity ORDER BY n DESC LIMIT 10"""
    ))
    if not rows:
        print("  none")
    for row in rows:
        print(f"  {row['kind']:22s} {row['severity']:6s} {row['n']}")

    print("\n== disk ==")
    raw = config.RAW_DIR
    if raw.exists():
        files = [f for f in raw.rglob("*") if f.is_file()]
        print(f"  raw store: {len(files):,} files, {sum(f.stat().st_size for f in files)/1e6:.1f} MB")
    db_size = Path(config.DB_PATH).stat().st_size if Path(config.DB_PATH).exists() else 0
    lake_total = lake.lake_stats()
    print(f"  sqlite: {db_size/1e6:.1f} MB   lake: {lake_total['files']} files, "
          f"{lake_total['bytes']/1e6:.1f} MB")
    conn.close()
    return 0


def _has(conn, name: str, *, kind: str = "table") -> bool:
    return bool(conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type=? AND name=?", (kind, name)
    ).fetchone())


if __name__ == "__main__":
    raise SystemExit(main())
