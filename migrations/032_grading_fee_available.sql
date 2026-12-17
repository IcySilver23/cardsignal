-- Currentness and availability for a grading fee tier.
-- A grader can publish a fee and still close the tier (BGS sold out Base, Standard and
-- Priority in December 2026). Fee rows are append-only, so a new schedule can reopen a
-- tier later without rewriting history.
ALTER TABLE grading_company_spec
  ADD COLUMN available INTEGER NOT NULL DEFAULT 1 CHECK (available IN (0, 1));
