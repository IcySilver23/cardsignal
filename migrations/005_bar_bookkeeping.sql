-- Migration 005: incremental daily_bar bookkeeping.
--
-- daily_bar is derived and rebuildable, but a full rebuild costs minutes, so the
-- nightly job must know which lake days are already materialised instead of
-- rebuilding the window to find out. bar_day is that ledger: one row per source
-- per day, written in the same transaction as the bars it describes.
--
-- It is not the source of truth for the bars themselves — daily_bar is — so a
-- dropped row here only causes that day to be built again, never a wrong value.

CREATE TABLE IF NOT EXISTS bar_day (
  source_id TEXT NOT NULL REFERENCES source(source_id),
  bar_date  TEXT NOT NULL,
  bars      INTEGER NOT NULL,
  carried   INTEGER NOT NULL,
  built_at  TEXT NOT NULL,
  PRIMARY KEY (source_id, bar_date)
);

-- An existing database gets its ledger from the bars it already holds on the first
-- incremental run (services/workers/bars.py `seed_bar_days`), not from this file: the
-- ledger is derived, so it must be re-derivable whenever it is lost, and a migration
-- runs once while that can happen at any time.

-- The incremental build seeds gap-carrying state from the days just before the
-- first missing one, and every chart/scan asks for a date range across products.
-- daily_bar's primary key is (product_id, bar_date), so neither can use it.
CREATE INDEX IF NOT EXISTS ix_bar_date ON daily_bar(bar_date);
