-- Migration 014: grading_postage — what it costs to move a card to a grader and back.
--
-- The fee import recorded both postage legs as 0 because neither fee page publishes
-- postage, and a ladder that adds $0 shipping understates the cost of every grade. Both
-- companies do publish the return leg, on a chart of their own, and neither publishes
-- what you pay to ship to them: that is your own cost, so it has to be a number you set,
-- stored with the day you set it and marked as yours.
--
-- So postage lives here, per company and per direction, and `grading_company_spec`'s two
-- legs are no longer read by the ladder. A row is either
--
--   source_kind = 'published'  a rate the company publishes. `source_url` is required:
--                              a rate without the page it came from cannot be checked.
--   source_kind = 'user'       a number the owner set. There is no URL to give, so
--                              `source_url` is NULL and the page says whose number it is.
--
-- A published return chart is a grid: the number of cards in the submission against the
-- declared value of the shipment. `min_cards`, `max_cards` and `max_insured_value` keep
-- that grid, so one row is one cell and the ladder picks the cell a one-card submission
-- falls in: the smallest band whose declared-value ceiling still covers the card. A NULL
-- `max_insured_value` is the chart's open top band ("$450,001+").
--
-- Append-only, like the fee schedule: a new rate is a new row, and what was charged
-- before stays readable.

CREATE TABLE IF NOT EXISTS grading_postage (
  company            TEXT NOT NULL,           -- PSA | BGS | CGC | SGC | TAG | ACE
  direction          TEXT NOT NULL CHECK (direction IN ('to_grader', 'from_grader')),
  currency           TEXT NOT NULL DEFAULT 'USD',
  amount             REAL NOT NULL CHECK (amount >= 0),
  min_cards          INTEGER NOT NULL DEFAULT 1 CHECK (min_cards >= 1),
  max_cards          INTEGER,                 -- NULL: the band has no upper item count
  max_insured_value  REAL,                    -- NULL: the band covers any declared value
  method             TEXT,                    -- the company's shipping method, verbatim
  effective_date     TEXT NOT NULL,
  source_kind        TEXT NOT NULL CHECK (source_kind IN ('published', 'user')),
  source_url         TEXT,
  verified_at        TEXT NOT NULL,           -- the day the rate was read or set
  notes              TEXT,
  PRIMARY KEY (company, direction, min_cards, max_insured_value, effective_date),
  -- A published rate names its page; a rate the owner set names no page because there
  -- is none, and saying so is the honest record of where the number came from.
  CHECK (source_kind = 'user' OR source_url IS NOT NULL)
);

CREATE INDEX IF NOT EXISTS ix_gp_lookup
  ON grading_postage(company, direction, effective_date DESC);

CREATE TRIGGER IF NOT EXISTS trg_gp_no_update
BEFORE UPDATE ON grading_postage
BEGIN
  SELECT RAISE(ABORT, 'grading_postage is append-only: add the newer rate as a row');
END;

CREATE TRIGGER IF NOT EXISTS trg_gp_no_delete
BEFORE DELETE ON grading_postage
BEGIN
  SELECT RAISE(ABORT, 'grading_postage is append-only: a rate cannot be un-read');
END;
