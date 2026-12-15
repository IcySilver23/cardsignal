"""Due-job scheduler.

Windows Task Scheduler runs this hourly. It is deliberately not cron-like: the
machine is a desktop that gets switched off, so each job's schedule is a *daily
due time* and the process only runs jobs that are due and not yet done today.
That makes the hourly trigger idempotent and catch-up-safe — a missed 20:40 still
captures as soon as the machine is next on.

A job whose previous run is still marked 'running' is skipped, so an in-flight
capture is never started twice. A run that has been 'running' for longer than
STUCK_AFTER is treated as abandoned instead: the process that owned it is gone,
so refusing to start another would stall the source until someone closed the row
by hand. When the job takes over, close_stuck() records that abandonment in
ingestion_run as 'failed', so the ledger stops showing a run that can never
finish.

Usage:
    python -m services.workers.scheduler --once
    python -m services.workers.scheduler --list
    python -m services.workers.scheduler --force tcgcsv_live
"""

from __future__ import annotations

import argparse
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from packages.common import config, db
from packages.common.log import get_logger
from packages.common.timeutil import utcnow

log = get_logger(__name__, log_file="scheduler.log")

# A run still marked 'running' after this long is abandoned, not in flight: the
# process that owned it is gone (machine powered off, task killed, tool timeout).
# Under this age it is a capture in progress, and starting the job again would
# fetch and write the same day twice.
STUCK_AFTER = timedelta(hours=2)


@dataclass(frozen=True)
class Job:
    name: str
    source_id: str
    schedule_utc: str  # "HH:MM"
    run: object  # callable(conn) -> dict


def _jobs() -> list[Job]:
    from services.workers import bars as bar_impl
    from services.workers import buy_backtest as buy_impl
    from services.workers import forecast as forecast_impl
    from services.workers import jobs as job_impl
    from services.workers import mapping as mapping_impl
    from services.workers import signals as signal_impl

    # Order matters within one tick: a capture that is running late is processed
    # before the bars that read it, so a late evening still charts the same day.
    return [
        Job("ingest.cardmarket_files", "cardmarket_files", _schedule("cardmarket_files", "02:40"),
            job_impl.run_cardmarket),
        Job("ingest.tcgcsv_live", "tcgcsv_live", _schedule("tcgcsv_live", "20:40"),
            job_impl.run_tcgcsv_live),
        # No capture, but it must run before the bars: a product mapped tonight is a
        # product whose price can be built tonight. Without this the mapper only ever
        # ran when somebody typed the script, and every set the crawl imported after
        # that stayed unpriced until a human noticed.
        Job("map.market_products", "internal", _schedule("internal", "21:00"),
            mapping_impl.run_market_mapping),
        # Derived, not captured: `internal` is a registered source only so the run can
        # be ledgered. It builds the days the lake has and daily_bar does not, then the
        # window for products mapped since the last build.
        Job("derive.daily_bars", "internal", _schedule("internal", "21:10"),
            bar_impl.run_incremental_bars),
        # Reads the bars the job above just wrote, so tonight's price is in tonight's
        # signals rather than tomorrow's. Rebuilds the whole table, so a missed night
        # heals itself on the next run.
        Job("derive.card_signals", "internal", _schedule("internal", "22:00"),
            signal_impl.run_card_signals),
        # Both read daily_bar and the signals above, so they wait their turn in this
        # list: the forecast's current predictions read card_signal, and the buy
        # back-test only reads bars. A missed night heals on the next hourly tick.
        Job("derive.forecast_backtest", "internal", _schedule("internal", "22:30"),
            forecast_impl.run_forecast_job),
        Job("derive.buy_backtest", "internal", _schedule("internal", "22:45"),
            buy_impl.run_buy_backtest_job),
    ]


def _schedule(source_id: str, default: str) -> str:
    src = config.sources().get(source_id)
    if src and src.schedule_utc():
        return str(src.schedule_utc())
    return default


def _scheduled_at(day: datetime, hhmm: str) -> datetime:
    hour, minute = (int(x) for x in hhmm.split(":"))
    return day.replace(hour=hour, minute=minute, second=0, microsecond=0)


def _parse_ts(text: str) -> datetime:
    dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def last_success(conn: sqlite3.Connection, job_name: str) -> datetime | None:
    row = conn.execute(
        """SELECT finished_at FROM ingestion_run
            WHERE job_name=? AND status IN ('ok','partial') AND finished_at IS NOT NULL
            ORDER BY finished_at DESC LIMIT 1""",
        (job_name,),
    ).fetchone()
    return _parse_ts(row["finished_at"]) if row else None


def running_since(conn: sqlite3.Connection, job_name: str) -> datetime | None:
    """Start of the newest run of this job that never reported finishing."""
    row = conn.execute(
        """SELECT started_at FROM ingestion_run
            WHERE job_name=? AND status='running'
            ORDER BY started_at DESC LIMIT 1""",
        (job_name,),
    ).fetchone()
    return _parse_ts(row["started_at"]) if row else None


def close_stuck(
    conn: sqlite3.Connection, job_name: str, now: datetime | None = None
) -> list[int]:
    """Close runs of this job that never finished and are past STUCK_AFTER.

    Called where the scheduler takes over, not from is_due(): that predicate is
    also what --list shows, and a report must not rewrite the ledger. The run
    keeps its (unreported) row counts; only the status, the finish time and a
    reason are recorded, because the real finish time is unknown.
    """
    at = now or utcnow()
    rows = conn.execute(
        """SELECT run_id, started_at FROM ingestion_run
            WHERE job_name=? AND status='running'""",
        (job_name,),
    ).fetchall()
    closed: list[int] = []
    for row in rows:
        if at - _parse_ts(row["started_at"]) <= STUCK_AFTER:
            continue
        conn.execute(
            """UPDATE ingestion_run
                  SET status='failed', finished_at=?, error=?
                WHERE run_id=? AND status='running'""",
            (
                at.strftime("%Y-%m-%dT%H:%M:%SZ"),
                f"abandoned: still running after {int(STUCK_AFTER.total_seconds() // 3600)}h; "
                f"scheduler took over at {at.strftime('%Y-%m-%dT%H:%MZ')}",
                row["run_id"],
            ),
        )
        closed.append(int(row["run_id"]))
    if closed:
        conn.commit()
    return closed


def is_due(conn: sqlite3.Connection, job: Job, now: datetime) -> tuple[bool, str]:
    scheduled = _scheduled_at(now, job.schedule_utc)
    if now < scheduled:
        return False, f"not until {job.schedule_utc}Z"

    # An in-flight run of this job blocks the tick; a stale one does not, or a
    # capture killed mid-run would never be retried. This predicate stays read-only
    # (--list calls it); the stale row is closed as failed by close_stuck() when
    # run_job() actually takes over.
    running = running_since(conn, job.name)
    stuck = None
    if running is not None:
        stamp = running.strftime("%Y-%m-%dT%H:%MZ")
        if now - running <= STUCK_AFTER:
            return False, f"still running (started {stamp})"
        stuck = stamp

    done = last_success(conn, job.name)
    if done is not None and done >= scheduled:
        return False, f"already done at {done.strftime('%Y-%m-%dT%H:%MZ')}"
    if stuck is not None:
        return True, f"stuck since {stuck}"
    if done is None:
        return True, "never run"
    behind = (now - done).days
    return True, f"last success {behind}d ago"


def run_job(conn: sqlite3.Connection, job: Job) -> bool:
    closed = close_stuck(conn, job.name)
    if closed:
        log.warning(
            "took over from %d stuck run(s) of %s: %s", len(closed), job.name, closed
        )
    log.info("running %s", job.name)
    try:
        job.run(conn)  # type: ignore[operator]
        return True
    except Exception as exc:  # noqa: BLE001
        log.exception("job %s failed: %s", job.name, exc)
        db.record_issue(conn, severity="error", kind="job_failed",
                        detail=f"{job.name}: {type(exc).__name__}: {exc}",
                        source_id=job.source_id)
        conn.commit()
        return False


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="CardSignal due-job scheduler")
    ap.add_argument("--once", action="store_true", help="run every due job and exit")
    ap.add_argument("--force", metavar="JOB", help="run one job regardless of schedule")
    ap.add_argument("--list", action="store_true", help="show schedule and last run state")
    args = ap.parse_args(argv)

    config.ensure_dirs()
    conn = db.connect()
    db.apply_migrations(conn)
    db.sync_sources(conn)

    jobs = _jobs()
    now = utcnow()

    if args.list:
        for job in jobs:
            due, why = is_due(conn, job, now)
            print(f"{job.name:28s} {job.schedule_utc}Z  due={str(due):5s}  {why}")
        return 0

    if args.force:
        match = [j for j in jobs if j.name == args.force or j.source_id == args.force]
        if not match:
            print(f"unknown job {args.force!r}; known: {[j.name for j in jobs]}")
            return 2
        return 0 if run_job(conn, match[0]) else 1

    if not args.once:
        ap.print_help()
        return 0

    ran = 0
    failed = 0
    for job in jobs:
        due, why = is_due(conn, job, now)
        log.info("%s: due=%s (%s)", job.name, due, why)
        if not due:
            continue
        ran += 1
        if not run_job(conn, job):
            failed += 1
    if ran == 0:
        log.info("nothing due")
    conn.close()
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
