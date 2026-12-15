"""Contract: latest_price is "latest known", never "current".

The archive backfill writes observations dated 2024 and earlier, so a row in
latest_price can be years old while still being the newest thing we hold. These
tests pin both halves: the write guard must not let an out-of-order (older)
observation overwrite a newer known value, and the read views must not present an
old row as current. Same-timestamp last-write-wins (the ordinary same-day re-run)
is covered in test_idempotent_reruns.py.
"""

from __future__ import annotations

from datetime import timedelta

from packages.common import db
from packages.common.timeutil import date_iso, today_utc
from services.workers.jobs import persist_records
from tests.conftest import count, make_record

ARCHIVE = "tcgcsv_archive"
LIVE = "tcgcsv_live"


def _known(conn, product_id: str, kind: str = "aggregate_market"):
    row = conn.execute(
        """SELECT value, observed_date, age_days, is_current
             FROM latest_known_price WHERE product_id=? AND price_kind=?""",
        (product_id, kind),
    ).fetchone()
    return tuple(row) if row else None


def test_an_older_observation_cannot_overwrite_a_newer_known_value(conn, isolated_lake, run_id):
    """A resumed or out-of-order backfill must not regress the newest value we hold."""
    newer = make_record("83461", value=40.0, day="2024-03-21")
    older = make_record("83461", value=5.0, day="2024-02-08")

    persist_records(conn, source_id=ARCHIVE, records=[newer], run_id=run_id, mode="replace")
    persist_records(conn, source_id=ARCHIVE, records=[older], run_id=run_id, mode="replace")

    product_id = conn.execute("SELECT product_id FROM market_product").fetchone()[0]
    assert _known(conn, product_id)[0] == 40.0
    assert _known(conn, product_id)[1] == "2024-03-21"


def test_a_live_capture_is_reported_as_current(conn, isolated_lake, run_id):
    today = date_iso(today_utc())
    persist_records(conn, source_id=LIVE, records=[make_record("83461", value=10.0, day=today)],
                    run_id=run_id, mode="replace")

    product_id = conn.execute("SELECT product_id FROM market_product").fetchone()[0]
    value, observed_date, age_days, is_current = _known(conn, product_id)

    assert (value, observed_date, age_days, is_current) == (10.0, today, 0, 1)
    assert count(conn, "SELECT COUNT(*) FROM current_price WHERE product_id=?", product_id) == 1


def test_an_archive_row_is_known_but_not_current(conn, isolated_lake, run_id):
    """This is the case the archive backfill created: a real value, years old."""
    day = date_iso(today_utc() - timedelta(days=800))
    persist_records(conn, source_id=ARCHIVE, records=[make_record("83461", value=7.5, day=day)],
                    run_id=run_id, mode="replace")

    product_id = conn.execute("SELECT product_id FROM market_product").fetchone()[0]
    value, observed_date, age_days, is_current = _known(conn, product_id)

    assert value == 7.5
    assert observed_date == day
    assert age_days >= 799
    assert is_current == 0
    assert count(conn, "SELECT COUNT(*) FROM current_price WHERE product_id=?", product_id) == 0
    assert count(conn, "SELECT COUNT(*) FROM latest_known_price WHERE product_id=?", product_id) == 1


def test_the_two_day_currentness_boundary(conn, isolated_lake, run_id):
    """One missed nightly capture is still current; two is stale."""
    for offset in (0, 2, 3):
        day = date_iso(today_utc() - timedelta(days=offset))
        persist_records(conn, source_id=LIVE,
                        records=[make_record(f"900{offset}", value=1.0, day=day)],
                        run_id=run_id, mode="replace")

    rows = {
        row[0]: row[1]
        for row in conn.execute(
            """SELECT m.external_id, v.is_current
                 FROM latest_known_price v JOIN market_product m USING (product_id)"""
        )
    }
    assert rows == {"9000": 1, "9002": 1, "9003": 0}


def test_both_sources_keep_their_own_latest_known_value(conn, isolated_lake, run_id):
    """Archive and live are different products: an old archive price cannot shadow a live one."""
    today = date_iso(today_utc())
    persist_records(conn, source_id=LIVE, records=[make_record("83461", value=30.0, day=today)],
                    run_id=run_id, mode="replace")
    persist_records(conn, source_id=ARCHIVE,
                    records=[make_record("83461", value=9.0, day="2024-03-21")],
                    run_id=run_id, mode="replace")

    rows = list(conn.execute(
        """SELECT source_id, value, observed_date FROM latest_known_price ORDER BY source_id"""
    ))
    assert [tuple(r) for r in rows] == [
        (ARCHIVE, 9.0, "2024-03-21"),
        (LIVE, 30.0, today),
    ]


def test_a_malformed_observed_date_is_never_current(conn):
    """Defensive: a date the view cannot parse degrades to 'not current', never to 'today'."""
    product_id = db.product_upsert(conn, source_id=LIVE, external_id="83461",
                                  printing=None, source_category="604")
    conn.execute(
        """INSERT INTO ingestion_run (source_id, job_name, started_at, status)
           VALUES (?, 'test.capture', ?, 'ok')""",
        (LIVE, db.utcnow()),
    )
    conn.execute(
        """INSERT INTO latest_price
             (product_id, price_kind, value, currency, observed_at, observed_date,
              source_id, quality, is_estimate)
           VALUES (?, 'aggregate_market', 1.0, 'USD', 'not-a-date', 'not-a-date', ?, 'normal', 0)""",
        (product_id, LIVE),
    )
    conn.commit()

    assert _known(conn, product_id)[3] == 0
    assert count(conn, "SELECT COUNT(*) FROM current_price") == 0
