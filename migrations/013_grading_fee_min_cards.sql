-- Migration 013: grading_company_spec.min_cards — the smallest order a tier accepts.
--
-- The first fee import recorded PSA Bulk at $31.99 and CGC Bulk at $17, which are the
-- cheapest tiers on both pages. They are also the only tiers with a minimum order: PSA
-- Bulk needs 15 cards and CGC Bulk needs 25. A ladder for one card that used them would
-- quote a price nobody can pay, so the minimum becomes part of the row and `pick_tier`
-- skips a tier a single card cannot enter.
--
-- The two Bulk rows already imported are backfilled from the same pages they were read
-- from. The append-only trigger is dropped for the backfill and put back unchanged: this
-- adds a fact the first import missed, it does not rewrite a published fee.

DROP TRIGGER IF EXISTS trg_gcs_no_update;

ALTER TABLE grading_company_spec ADD COLUMN min_cards INTEGER;

UPDATE grading_company_spec SET min_cards = 15
 WHERE company = 'PSA' AND tier = 'Bulk' AND min_cards IS NULL;

UPDATE grading_company_spec SET min_cards = 25
 WHERE company = 'CGC' AND tier = 'Bulk' AND min_cards IS NULL;

CREATE TRIGGER IF NOT EXISTS trg_gcs_no_update
BEFORE UPDATE ON grading_company_spec
BEGIN
  SELECT RAISE(ABORT, 'grading_company_spec is append-only: add the newer schedule as a row');
END;
