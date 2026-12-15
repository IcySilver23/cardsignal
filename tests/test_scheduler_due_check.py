"""Contract: the hourly due-check runs a job at most once per scheduled day.

Windows Task Scheduler fires `scheduler --once` every hour, so `is_due` is the
only thing standing between the schedule and a second capture of the same day.
It has to answer five things correctly: not yet scheduled, due because it never
ran, not due because it already succeeded today, not due because the previous run
is still in flight, and due again because the last attempt failed, belongs to an
earlier day, or has been 'running' for so long that its process is gone.

The last two are what keep a hung capture from being started twice per hour, so
they are exercised through the real `main()` loop as well as the predicate.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from packages.common import config, db
from packages.common.timeutil import utcnow
from services.workers import scheduler
from services.workers.scheduler import STUCK_AFTER, Job, is_due
from tests.conftest import count

NOW = datetime(2026, 12, 7, 21, 0, tzinfo=timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _job(name: str = "ingest.fake", schedule: str = "20:40", source_id: str = "tcgcsv_live") -> Job:
    return Job(name, source_id, schedule, lambda conn: {})


def _finished(conn, job_name: str, *, status: str = "ok", when: str,
              source_id: str = "tcgcsv_live") -> None:
    """A closed ingestion_run row, the only thing last_success looks at."""
    conn.execute(
        """INSERT INTO ingestion_run (source_id, job_name, started_at, finished_at, status)
           VALUES (?,?,?,?,?)""",
        (source_id, job_name, when, when, status),
    )
    conn.commit()


def _running(conn, job_name: str, started: datetime,
             source_id: str = "tcgcsv_live") -> int:
    """A run that started and never reported finishing; returns its run_id."""
    cur = conn.execute(
        """INSERT INTO ingestion_run (source_id, job_name, started_at, status)
           VALUES (?,?,?,'running')""",
        (source_id, job_name, _iso(started)),
    )
    conn.commit()
    return int(cur.lastrowid)


def _recording_run(job_name: str, calls: list[str]):
    """A stand-in job that closes a real ingestion_run the way jobs.ingestion_run does."""

    def run(conn) -> dict[str, int]:
        with db.ingestion_run(conn, "tcgcsv_live", job_name) as run_row:
            run_row["rows_loaded"] = 1
        calls.append(job_name)
        return {"rows": 1}

    return run


def _point_scheduler_at(monkeypatch, tmp_path, jobs: list[Job]) -> None:
    monkeypatch.setattr(scheduler, "_jobs", lambda: jobs)
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "scheduler.db")


def test_nothing_is_due_before_its_scheduled_time(conn):
    """The 20:40 job must not fire on the 20:00 tick; at 20:40 exactly it is due."""
    job = _job(schedule="20:40")

    assert is_due(conn, job, NOW.replace(hour=20, minute=39)) == (False, "not until 20:40Z")
    assert is_due(conn, job, NOW.replace(hour=20, minute=40))[0] is True


@pytest.mark.parametrize("status", ["ok", "partial"])
def test_a_job_that_already_succeeded_today_is_not_due_again(conn, status):
    """`partial` counts: a run that lost a group must not re-capture every hour."""
    job = _job()
    _finished(conn, job.name, status=status, when="2026-12-07T20:41:00Z")

    assert is_due(conn, job, NOW) == (False, "already done at 2026-12-07T20:41Z")


def test_a_failed_run_does_not_count_as_done(conn):
    """Retrying after an error is what the hourly trigger is for. A sibling job's
    success is not this job's success either."""
    job = _job()
    _finished(conn, job.name, status="failed", when="2026-12-07T20:41:00Z")
    _finished(conn, "ingest.other", when="2026-12-07T20:41:00Z")

    assert is_due(conn, job, NOW) == (True, "never run")


def test_a_success_from_an_earlier_day_is_due_again(conn):
    """The catch-up case: the machine was off yesterday, so today's tick captures."""
    job = _job()
    _finished(conn, job.name, when="2026-12-06T20:41:00Z")

    assert is_due(conn, job, NOW) == (True, "last success 1d ago")


@pytest.mark.parametrize(
    "age", [timedelta(minutes=1), timedelta(minutes=90), STUCK_AFTER], ids=["fresh", "long", "boundary"]
)
def test_an_in_flight_run_blocks_the_next_tick(conn, age):
    """A capture that is still going must not be started a second time, even though
    the last *finished* run is a day old. A sibling job's running row says nothing
    about this job."""
    job = _job()
    _finished(conn, job.name, when="2026-12-06T20:41:00Z")
    _running(conn, job.name, NOW - age)
    _running(conn, "ingest.other", NOW - timedelta(minutes=1))

    expected = f"still running (started {(NOW - age).strftime('%Y-%m-%dT%H:%MZ')})"
    assert is_due(conn, job, NOW) == (False, expected)


def test_a_run_stuck_for_hours_is_due_again(conn):
    """Past STUCK_AFTER the owning process is gone, so refusing to start the job
    would stall the source until someone fixed the row by hand."""
    job = _job()
    _finished(conn, job.name, when="2026-12-06T20:41:00Z")
    _running(conn, job.name, NOW - timedelta(hours=13))

    assert is_due(conn, job, NOW) == (True, "stuck since 2026-12-07T08:00Z")


def test_close_stuck_fails_only_the_runs_past_the_threshold(conn):
    """The takeover records the abandonment; a capture still in flight, and another
    job's run, are left exactly as they were."""
    stuck = _running(conn, "ingest.fake", NOW - timedelta(hours=6))
    fresh = _running(conn, "ingest.fake", NOW - timedelta(minutes=5))
    other = _running(conn, "ingest.other", NOW - timedelta(hours=6))

    assert scheduler.close_stuck(conn, "ingest.fake", NOW) == [stuck]

    rows = {
        row[0]: (row[1], row[2], row[3])
        for row in conn.execute(
            "SELECT run_id, status, error, finished_at FROM ingestion_run"
        )
    }
    status, error, finished_at = rows[stuck]
    assert status == "failed"
    assert error == (
        "abandoned: still running after 2h; scheduler took over at 2026-12-07T21:00Z"
    )
    assert finished_at == "2026-12-07T21:00:00Z"
    # rows_fetched/rows_loaded stay 0: the run never reported anything.
    assert rows[fresh][:2] == ("running", None)
    assert rows[other][:2] == ("running", None)


def test_closing_stuck_runs_is_idempotent_and_scoped(conn):
    """A second tick closes nothing, and one job's takeover never closes another's."""
    stuck = _running(conn, "ingest.fake", NOW - timedelta(hours=6))

    assert scheduler.close_stuck(conn, "ingest.other", NOW) == []
    assert scheduler.close_stuck(conn, "ingest.fake", NOW) == [stuck]
    assert scheduler.close_stuck(conn, "ingest.fake", NOW) == []

    assert count(conn, "SELECT COUNT(*) FROM ingestion_run WHERE status='running'") == 0


def test_the_hourly_trigger_runs_each_job_only_once_a_day(monkeypatch, tmp_path):
    """Drive main(--once) three times, as the hour trigger would, against a throwaway DB."""
    calls: list[str] = []
    jobs = [
        Job("ingest.fake_a", "tcgcsv_live", "00:00", _recording_run("ingest.fake_a", calls)),
        Job("ingest.fake_b", "tcgcsv_live", "00:00", _recording_run("ingest.fake_b", calls)),
    ]
    _point_scheduler_at(monkeypatch, tmp_path, jobs)

    assert scheduler.main(["--once"]) == 0
    assert scheduler.main(["--once"]) == 0
    assert scheduler.main(["--once"]) == 0

    assert sorted(calls) == ["ingest.fake_a", "ingest.fake_b"]


def test_a_stuck_run_does_not_stop_the_trigger(monkeypatch, tmp_path):
    """End to end: a 'running' row from six hours ago must not block today's capture,
    must not make it run twice, and must not survive the takeover as a phantom
    'running' row."""
    calls: list[str] = []
    job = Job("ingest.fake_a", "tcgcsv_live", "00:00", _recording_run("ingest.fake_a", calls))

    seed = db.connect(tmp_path / "scheduler.db")
    db.apply_migrations(seed)
    db.sync_sources(seed)
    stuck_id = _running(seed, "ingest.fake_a", utcnow() - timedelta(hours=6))
    seed.close()

    _point_scheduler_at(monkeypatch, tmp_path, [job])

    assert scheduler.main(["--once"]) == 0
    assert scheduler.main(["--once"]) == 0

    assert calls == ["ingest.fake_a"]

    check = db.connect(tmp_path / "scheduler.db")
    status, error = check.execute(
        "SELECT status, error FROM ingestion_run WHERE run_id=?", (stuck_id,)
    ).fetchone()
    assert status == "failed"
    assert error.startswith("abandoned: still running after 2h; scheduler took over at ")
    assert count(check, "SELECT COUNT(*) FROM ingestion_run WHERE status='running'") == 0
    assert count(check, "SELECT COUNT(*) FROM ingestion_run WHERE status='ok'") == 1
    check.close()
