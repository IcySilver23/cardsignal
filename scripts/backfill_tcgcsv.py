"""Resumable TCGCSV archive backfill.

Downloads each daily archive (2024-02-08 onward), extracts Pokémon product prices,
and loads them idempotently. Progress is durable per day in archive_fetch, so an
interrupted run resumes where it stopped and re-running a completed day is a no-op.

    .venv/Scripts/python.exe scripts/backfill_tcgcsv.py                # full history
    .venv/Scripts/python.exe scripts/backfill_tcgcsv.py --max-days 30  # smoke test
    .venv/Scripts/python.exe scripts/backfill_tcgcsv.py --to 2026-11-30
"""

from __future__ import annotations

import argparse
import sys
import time
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from packages.adapters.tcgcsv import TcgCsvArchive  # noqa: E402
from packages.common import config, db  # noqa: E402
from services.workers.jobs import persist_records  # noqa: E402
from packages.common.log import get_logger  # noqa: E402
from packages.common.timeutil import (  # noqa: E402
    date_iso,
    date_range,
    parse_date,
    today_utc,
    utcnow,
)

log = get_logger(__name__, log_file="backfill.log")
EARLIEST_DEFAULT = "2024-02-08"  # first archive TCGCSV publishes


def already_done(conn, day: str) -> bool:
    row = conn.execute("SELECT status FROM archive_fetch WHERE archive_date=?", (day,)).fetchone()
    return bool(row and row["status"] in ("ok", "empty"))


def mark(conn, day: str, **fields) -> None:
    cols = ", ".join(f"{k}=?" for k in fields)
    conn.execute(
        f"UPDATE archive_fetch SET {cols}, updated_at=? WHERE archive_date=?",
        (*fields.values(), db.utcnow(), day),
    )


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Backfill TCGCSV daily archives")
    ap.add_argument("--from", dest="start", default=EARLIEST_DEFAULT)
    ap.add_argument("--to", dest="end", default=None, help="default: yesterday UTC")
    ap.add_argument("--max-days", type=int, default=0, help="0 = no limit")
    ap.add_argument("--sleep", type=float, default=1.0, help="seconds between archives")
    ap.add_argument("--fail-fast", action="store_true")
    ap.add_argument(
        "--busy-timeout",
        type=float,
        default=30.0,
        help="seconds to wait for another writer's lock before failing a day "
             "(raise it when a long job is importing alongside)",
    )
    args = ap.parse_args(argv)

    config.ensure_dirs()
    conn = db.connect()
    # The importer and the capture write to this database too. Waiting is the right
    # behaviour for a backfill: it never makes the other writers wait on it.
    conn.execute(f"PRAGMA busy_timeout={int(args.busy_timeout * 1000)}")
    db.apply_migrations(conn)
    db.sync_sources(conn)

    start = parse_date(args.start)
    end = parse_date(args.end) if args.end else today_utc() - timedelta(days=1)
    if start > end:
        print(f"nothing to do: start {start} is after end {end}")
        return 0

    days = list(date_range(start, end))
    if args.max_days:
        days = days[: args.max_days]

    pending = [d for d in days if not already_done(conn, date_iso(d))]
    print(f"backfill {date_iso(start)} -> {date_iso(end)}: {len(days)} days, {len(pending)} pending")
    log.info("backfill start: %d days, %d pending", len(days), len(pending))

    adapter = TcgCsvArchive()
    cache: dict[tuple[str, str], str] = {}
    total_rows = 0
    ok = failed = empty = 0
    began = time.time()

    for i, day in enumerate(pending, start=1):
        day_s = date_iso(day)
        row = conn.execute("SELECT attempts FROM archive_fetch WHERE archive_date=?", (day_s,)).fetchone()
        attempts = (row["attempts"] if row else 0) + 1
        if row is None:
            conn.execute(
                "INSERT INTO archive_fetch (archive_date, status, attempts, updated_at) "
                "VALUES (?, 'pending', ?, ?)",
                (day_s, attempts, db.utcnow()),
            )
        else:
            mark(conn, day_s, attempts=attempts, status="pending")
        conn.commit()

        try:
            fetched = adapter.download(day_s)
            run_rows = 0
            with db.ingestion_run(conn, adapter.source_id, "ingest.tcgcsv_archive") as run:
                run_id = run["run_id"]
                records = adapter.parse_archive(fetched)
                counts = persist_records(
                    conn, source_id=adapter.source_id, records=records,
                    run_id=run_id, product_cache=cache, mode="replace",
                )
                run["bytes"] = fetched.bytes
                run["rows_loaded"] = counts["rows"]
                run["rows_fetched"] = counts["rows"] + counts["rejected"]
                run["rows_rejected"] = counts["rejected"]
                run_rows = counts["rows"]
            status = "ok" if run_rows else "empty"
            mark(conn, day_s, status=status, bytes=fetched.bytes, sha256=fetched.sha256,
                 observations=run_rows, error=None, fetched_at=db.utcnow())
            total_rows += run_rows
            if run_rows:
                ok += 1
            else:
                empty += 1
                db.record_issue(conn, severity="info", kind="empty_archive",
                                detail=f"{day_s}: archive contained no Pokémon prices",
                                source_id=adapter.source_id)
        except Exception as exc:  # noqa: BLE001 - recorded per day, run continues
            failed += 1
            mark(conn, day_s, status="failed", error=f"{type(exc).__name__}: {exc}")
            db.record_issue(conn, severity="error", kind="archive_failed",
                            detail=f"{day_s}: {type(exc).__name__}: {exc}",
                            source_id=adapter.source_id)
            log.warning("archive %s failed: %s", day_s, exc)
            if args.fail_fast:
                conn.commit()
                raise
        conn.commit()

        if i % 10 == 0 or i == len(pending):
            elapsed = time.time() - began
            rate = i / elapsed if elapsed else 0
            remaining = (len(pending) - i) / rate if rate else 0
            print(
                f"[{i}/{len(pending)}] {day_s}  rows+={total_rows:,}  products={len(cache):,}  "
                f"ok={ok} empty={empty} failed={failed}  {rate:.2f} d/s  eta={remaining/60:.1f} min",
                flush=True,
            )

    print(
        f"done: ok={ok} empty={empty} failed={failed} rows_loaded={total_rows:,} "
        f"products_seen={len(cache):,} in {(time.time()-began)/60:.1f} min"
    )
    conn.close()
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
