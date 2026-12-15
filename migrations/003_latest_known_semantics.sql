-- Migration 003: make the meaning of latest_price explicit, and executable.
--
-- latest_price answers "what is the newest observation we hold for this product
-- and price kind". It does NOT answer "what does this card cost right now". The
-- two differ whenever the newest observation we hold is old, which is the normal
-- case now: the 2024-2026 archive backfill writes rows whose observed_date is
-- years behind the live capture, and a product that stopped trading keeps its
-- last known value indefinitely.
--
-- So the contract is: reading latest_price directly gives you a value and the
-- date it was observed at, and the caller must treat the date as part of the
-- value. Two views exist so that "current" is never an accident:
--
--   latest_known_price   every row, plus age_days and is_current
--   current_price        only rows observed within the last 2 UTC days
--
-- The threshold is 2 days because each source captures daily (tcgcsv 20:40Z,
-- cardmarket 02:40Z): one missed run is tolerated, two is a stale value and must
-- be displayed as stale, with its date.
--
-- The table keeps its name: renaming it would break the writer of the archive
-- backfill that is running while this migration lands. The honest names are the
-- views; a physical rename is deferred and recorded in DATABASE_SCHEMA.md §0.2.

CREATE VIEW IF NOT EXISTS latest_known_price AS
SELECT
  lp.product_id,
  lp.price_kind,
  lp.value,
  lp.currency,
  lp.observed_at,
  lp.observed_date,
  lp.source_id,
  lp.quality,
  lp.is_estimate,
  CAST(julianday(date('now')) - julianday(lp.observed_date) AS INTEGER) AS age_days,
  CASE
    WHEN julianday(date('now')) - julianday(lp.observed_date) <= 2 THEN 1
    ELSE 0
  END AS is_current
FROM latest_price AS lp;

CREATE VIEW IF NOT EXISTS current_price AS
SELECT * FROM latest_known_price WHERE is_current = 1;
