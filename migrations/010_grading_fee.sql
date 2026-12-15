-- Migration 010: grading_company_spec — what a company charges to grade one card.
--
-- Roadmap item 4. The ladder and the break-even are arithmetic, but the arithmetic is
-- only as good as its inputs, and the two inputs the site cannot derive are the grading
-- fee and the postage the slab travels with. Both are published by each company and both
-- change, so each row carries the day the schedule took effect, the page it was read from
-- and the day it was checked. A row older than 90 days is still shown, marked stale.
--
-- Nothing is seeded. A company with no row here has no ladder on any card page: the page
-- says which company is missing a fee rather than computing with a guessed one.
--
-- `company + tier + effective_date` is the key, so a new price list is a new row and the
-- old one stays as the record of what was true before. Corrections are new rows for the
-- same reason: a fee that was read and a fee that was mis-read are not distinguishable
-- after an overwrite.

CREATE TABLE IF NOT EXISTS grading_company_spec (
  company          TEXT NOT NULL,            -- PSA | BGS | CGC | SGC | TAG | ACE
  tier             TEXT NOT NULL,            -- the company's own tier name, verbatim
  currency         TEXT NOT NULL DEFAULT 'USD',
  fee              REAL NOT NULL CHECK (fee > 0),
  ship_out         REAL NOT NULL CHECK (ship_out >= 0),     -- per card, to the company
  ship_return      REAL NOT NULL CHECK (ship_return >= 0),  -- per card, back to the seller
  max_declared_value REAL,                   -- the tier's declared-value cap, when it has one
  turnaround_days_min INTEGER,
  turnaround_days_max INTEGER,
  effective_date   TEXT NOT NULL,            -- the day this price list took effect
  source_url       TEXT NOT NULL,            -- the page the figures were read from
  verified_at      TEXT NOT NULL,            -- the day they were checked
  notes            TEXT,
  PRIMARY KEY (company, tier, effective_date)
);

-- "the current fee for this company", newest schedule first.
CREATE INDEX IF NOT EXISTS ix_gcs_company ON grading_company_spec(company, effective_date);

-- A fee row is evidence: correcting one means writing the newer schedule, not editing what
-- was published before, so the record of when a number was in force survives.
CREATE TRIGGER IF NOT EXISTS trg_gcs_no_update
BEFORE UPDATE ON grading_company_spec
BEGIN
  SELECT RAISE(ABORT, 'grading_company_spec is append-only: add the newer schedule as a row');
END;

CREATE TRIGGER IF NOT EXISTS trg_gcs_no_delete
BEFORE DELETE ON grading_company_spec
BEGIN
  SELECT RAISE(ABORT, 'grading_company_spec is append-only: a fee cannot be un-read');
END;
