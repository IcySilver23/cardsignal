-- Migration 011: graded_quote — a published value per grade, when no sale exists.
--
-- Roadmap item 3/4. `graded_sale` holds one row per observed sale, and that is the only
-- thing the ladder should ever call a sale. But a card often has no sale we can read
-- without a paid key, and the card page then has nothing to show beside the raw price.
-- PriceCharting publishes a current value for each grade on a public page, with no key
-- and no quota. That is a quote, not a sale: nobody observed a transaction, and the
-- number is PriceCharting's own valuation.
--
-- So it gets its own table. A quote never enters `graded_sale`, never counts as a sale in
-- a median, and is labelled with the page it was read from and the day it was read. The
-- ladder may use one for a grade that has no sale, and says so on the row.
--
-- One row per (card, source, company, grade): a re-read replaces the value, because a
-- quote is a current value, not an observation that must be kept forever.

CREATE TABLE IF NOT EXISTS graded_quote (
  quote_key       TEXT PRIMARY KEY,      -- source:card:company:grade
  card_key        TEXT NOT NULL REFERENCES card(card_key),
  source_id       TEXT NOT NULL REFERENCES source(source_id),
  grading_company TEXT NOT NULL,         -- PSA, or GENERIC for a column that names no company
  grade           REAL NOT NULL CHECK (grade > 0 AND grade <= 10),
  label           TEXT NOT NULL,         -- the column heading the value came from
  value           REAL NOT NULL CHECK (value > 0),
  currency        TEXT NOT NULL,         -- as published; never converted
  observed_on     TEXT NOT NULL,         -- the day the page was read
  source_url      TEXT NOT NULL,
  read_at         TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS ix_graded_quote_card ON graded_quote(card_key, grading_company, grade);
