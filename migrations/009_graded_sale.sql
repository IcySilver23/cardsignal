-- Migration 009: graded_sale — observed sold prices for slabbed cards.
--
-- Roadmap item 3. Nothing on the site could compare raw with graded because no graded
-- price existed anywhere in the database: `price_observation` only holds marketplace
-- aggregates for raw products, and `market_product` has no graded product from any of
-- the three sources we capture. This table is where a graded sale arrives from a file
-- the user owns (an eBay sold-listing export, their own sales), one row per sale.
--
-- Why it is not the designed `sale` table: that table hangs off `market_product`, and a
-- graded sale has no marketplace product — TCGcsv and Cardmarket publish no graded
-- catalogue, so a `product_id NOT NULL` would force us to invent a product per slab.
-- The identity of a graded sale is (card, grader, grade), and that is what this table
-- keys on. A raw sale can still use the designed `sale` table when transaction data
-- arrives for it.
--
-- Provenance is not optional (§0 rule 1): every row names its source, the day it sold,
-- the grader, the grade and the currency it was quoted in. A price without a grade is
-- a raw price and does not belong here; a grade without a grader does not either (a
-- CGC 9.5 is not a PSA 9.5), so both are NOT NULL.
--
-- `sale_id` is the source's own id when the export carries one (an eBay item id), and a
-- hash of the natural fields when it does not. `dedupe_key` is always the hash, so the
-- same file imported twice is a no-op and two exports that share a sale collide on it
-- even when their ids differ.

CREATE TABLE IF NOT EXISTS graded_sale (
  sale_id         TEXT PRIMARY KEY,      -- source's own id, or a hash of the row
  dedupe_key      TEXT NOT NULL,         -- sha1 of (source, card, grader, grade, day, price, cert)
  card_key        TEXT NOT NULL REFERENCES card(card_key),
  source_id       TEXT NOT NULL REFERENCES source(source_id),
  grading_company TEXT NOT NULL,         -- PSA | BGS | CGC | SGC | TAG | ACE
  grade           REAL NOT NULL CHECK (grade > 0 AND grade <= 10),
  sold_on         TEXT NOT NULL,         -- ISO date the sale happened, the source's own
  price           REAL NOT NULL CHECK (price > 0),
  shipping        REAL CHECK (shipping IS NULL OR shipping >= 0),
  currency        TEXT NOT NULL,         -- as quoted; never converted
  cert_number     TEXT,
  title           TEXT,
  url             TEXT,
  import_batch    TEXT,                  -- the file this row came from, for a bad import's rollback
  imported_at     TEXT NOT NULL
);

-- "the graded prices for this card", newest first, per grader and grade.
CREATE INDEX IF NOT EXISTS ix_graded_card ON graded_sale(
  card_key, grading_company, grade, sold_on);

-- Two exports of the same sale must not become two sales.
CREATE UNIQUE INDEX IF NOT EXISTS ux_graded_dedupe ON graded_sale(dedupe_key);

-- A graded sale is an observation, not a mutable record: a wrong price is corrected by
-- importing the right one (which has its own key), never by rewriting what was seen.
CREATE TRIGGER IF NOT EXISTS trg_graded_no_update
BEFORE UPDATE ON graded_sale
BEGIN
  SELECT RAISE(ABORT, 'graded_sale is append-only: import the correction as a new row');
END;

CREATE TRIGGER IF NOT EXISTS trg_graded_no_delete
BEFORE DELETE ON graded_sale
BEGIN
  SELECT RAISE(ABORT, 'graded_sale is append-only: a deleted sale cannot be audited');
END;
