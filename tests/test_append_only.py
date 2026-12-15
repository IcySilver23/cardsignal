"""Invariant: observation history is append-only. Updates and deletes abort.

The triggers in migration 001 guard the two columns that define what a row means:
the measured value and the date it was observed. Everything else is deliberately
mutable, because the documented correction path is to quarantine a bad row rather
than rewrite or delete it. Both halves of that contract are asserted here, so a
future "just add a trigger on everything" change has to notice it is removing the
quarantine path.
"""

from __future__ import annotations

import sqlite3

import pytest

from packages.common import db
from tests.conftest import count

SOURCE = "tcgcsv_live"


def _seed(conn, run_id) -> str:
    product_id = db.product_upsert(
        conn, source_id=SOURCE, external_id="83461", printing="Holofoil", source_category="604"
    )
    conn.execute(
        """INSERT INTO price_observation
             (product_id, source_id, observed_at, observed_date, price_kind, value,
              currency, quality, run_id, ingested_at)
           VALUES (?,?,?,?,?,?,?,?,?,?)""",
        (product_id, SOURCE, "2026-12-07T00:00:00Z", "2026-12-07", "aggregate_market",
         12.5, "USD", "normal", run_id, db.utcnow()),
    )
    conn.commit()
    return product_id


def test_updating_a_value_is_rejected(conn, run_id):
    _seed(conn, run_id)

    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        conn.execute("UPDATE price_observation SET value=99.0")
    conn.rollback()

    assert [row[0] for row in conn.execute("SELECT value FROM price_observation")] == [12.5]


def test_backdating_an_observation_is_rejected(conn, run_id):
    _seed(conn, run_id)

    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        conn.execute("UPDATE price_observation SET observed_date='2026-12-01'")
    conn.rollback()

    assert [row[0] for row in conn.execute("SELECT observed_date FROM price_observation")] == [
        "2026-12-07"
    ]


def test_deleting_an_observation_is_rejected(conn, run_id):
    """Bulk and single-row deletes hit the same guard."""
    _seed(conn, run_id)
    observation_id = conn.execute("SELECT observation_id FROM price_observation").fetchone()[0]

    for statement, params in (
        ("DELETE FROM price_observation", ()),
        ("DELETE FROM price_observation WHERE observation_id=?", (observation_id,)),
    ):
        with pytest.raises(sqlite3.IntegrityError, match="may not be deleted"):
            conn.execute(statement, params)
        conn.rollback()

    assert count(conn, "SELECT COUNT(*) FROM price_observation") == 1


def test_insert_or_replace_cannot_smuggle_a_value_rewrite(conn, run_id):
    """REPLACE resolves a uniqueness conflict by deleting the old row; the guard must fire."""
    product_id = _seed(conn, run_id)

    with pytest.raises(sqlite3.IntegrityError, match="append-only|may not be deleted"):
        conn.execute(
            """INSERT OR REPLACE INTO price_observation
                 (product_id, source_id, observed_at, observed_date, price_kind, value,
                  currency, quality, run_id, ingested_at)
               VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (product_id, SOURCE, "2026-12-07T00:00:00Z", "2026-12-07", "aggregate_market",
             99.0, "USD", "normal", run_id, db.utcnow()),
        )
    conn.rollback()

    assert [row[0] for row in conn.execute("SELECT value FROM price_observation")] == [12.5]


def test_a_different_price_kind_is_a_different_row(conn, run_id):
    """An aggregate never overwrites a sale: kinds are separate rows by design."""
    product_id = _seed(conn, run_id)

    conn.execute(
        """INSERT INTO price_observation
             (product_id, source_id, observed_at, observed_date, price_kind, value,
              currency, quality, run_id, ingested_at)
           VALUES (?,?,?,?,?,?,?,?,?,?)""",
        (product_id, SOURCE, "2026-12-07T00:00:00Z", "2026-12-07", "aggregate_low",
         9.0, "USD", "normal", run_id, db.utcnow()),
    )
    conn.commit()

    assert count(conn, "SELECT COUNT(*) FROM price_observation") == 2


def test_quarantining_is_still_possible(conn, run_id):
    """The documented correction: flag the row, keep the measurement identical."""
    _seed(conn, run_id)

    conn.execute(
        "UPDATE price_observation SET quality='quarantined', quality_reason='suspected outlier'"
    )
    conn.commit()

    row = conn.execute("SELECT value, quality, quality_reason FROM price_observation").fetchone()
    assert tuple(row) == (12.5, "quarantined", "suspected outlier")


def test_the_same_day_is_one_row_so_a_second_row_is_rejected(conn, run_id):
    """A day of a series has exactly one value per kind; the identity index enforces it.

    This is why an in-day correction cannot be a second row: two rows for the same
    (source, product, date, kind) would leave the series ambiguous about which one
    is the day's value — and a replay of an already-loaded day is exactly that
    shape, so it collides instead of stacking. The in-day correction path is
    therefore to quarantine the row and record a data_quality_issue; a
    re-measurement on a later day is a new row.
    """
    product_id = _seed(conn, run_id)

    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            """INSERT INTO price_observation
                 (product_id, source_id, observed_at, observed_date, price_kind, value,
                  currency, quality, quality_reason, run_id, ingested_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
            (product_id, SOURCE, "2026-12-07T12:00:00Z", "2026-12-07", "aggregate_market",
             13.0, "USD", "verified", "corrected from source revision", run_id, db.utcnow()),
        )
    conn.rollback()

    assert count(conn, "SELECT COUNT(*) FROM price_observation") == 1


def test_a_later_measurement_is_a_new_row(conn, run_id):
    """Corrections that move the series forward append; nothing is edited."""
    product_id = _seed(conn, run_id)

    conn.execute(
        """INSERT INTO price_observation
             (product_id, source_id, observed_at, observed_date, price_kind, value,
              currency, quality, quality_reason, run_id, ingested_at)
           VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
        (product_id, SOURCE, "2026-12-08T00:00:00Z", "2026-12-08", "aggregate_market",
         13.0, "USD", "normal", "re-measured the following day", run_id, db.utcnow()),
    )
    conn.commit()

    rows = list(conn.execute(
        "SELECT observed_date, value FROM price_observation ORDER BY observed_date"
    ))
    assert [tuple(r) for r in rows] == [("2026-12-07", 12.5), ("2026-12-08", 13.0)]
