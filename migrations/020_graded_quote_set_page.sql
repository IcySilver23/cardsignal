-- Migration 020: a guide value can come from a set page.
--
-- A card page gives 16 values and costs one request. A set page gives Ungraded, Grade 9 and
-- PSA 10 for up to 150 cards in one request, which is how the catalogue gets values in
-- minutes instead of hours. That page is a third way to pick a value, so `picked_by` needs
-- a third word for it. SQLite cannot change a CHECK constraint in place, so the table is
-- rebuilt with the same columns and the wider rule, and its index is recreated.

PRAGMA foreign_keys=OFF;

BEGIN;

CREATE TABLE graded_quote_new (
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
  read_at         TEXT NOT NULL,
  picked_by       TEXT
    CHECK (picked_by IS NULL OR picked_by IN ('search', 'printing', 'set_page')),
  page_check      TEXT
    CHECK (page_check IS NULL OR page_check IN
             ('names_variant', 'other_printing', 'no_printing')),
  page_names      TEXT,
  page_checked_at TEXT
);

INSERT INTO graded_quote_new
  (quote_key, card_key, source_id, grading_company, grade, label, value, currency,
   observed_on, source_url, read_at, picked_by, page_check, page_names, page_checked_at)
SELECT quote_key, card_key, source_id, grading_company, grade, label, value, currency,
       observed_on, source_url, read_at, picked_by, page_check, page_names, page_checked_at
  FROM graded_quote;

DROP TABLE graded_quote;
ALTER TABLE graded_quote_new RENAME TO graded_quote;

CREATE INDEX IF NOT EXISTS ix_graded_quote_card
  ON graded_quote(card_key, grading_company, grade);

COMMIT;

PRAGMA foreign_keys=ON;
