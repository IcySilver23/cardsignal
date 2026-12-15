-- Migration 025: PriceCharting's ungraded value for one printing.
--
-- `card_signal` holds the marketplace value of the product mapped to a card's printing.
-- When that number contradicts the printing — a 1st edition priced below its own
-- unlimited copy, which happens where the marketplace row belongs to the other printing —
-- the card has no raw price the site may quote, and the grading list and the plan refuse
-- it. PriceCharting's set page publishes an Ungraded column for every printing it lists,
-- matched to the card by number and printing words, so the card can carry a published
-- value with the page it was read from and the day it was read.
--
--   card_key     one row per card, replaced by the next read
--   value        the Ungraded column, USD, never converted
--   label        the row's own title on the set page, e.g. `Charizard [1st Edition] #4`,
--                kept as the evidence of which printing was read
--   observed_on  the day the set page was read
--
-- Written by `scripts/import_set_quotes.py` from the same page and the same printing match
-- that write the grade values there.

CREATE TABLE IF NOT EXISTS guide_ungraded (
  card_key    TEXT PRIMARY KEY REFERENCES card(card_key),
  source_id   TEXT NOT NULL REFERENCES source(source_id),
  value       REAL NOT NULL CHECK (value > 0),
  currency    TEXT NOT NULL,
  label       TEXT NOT NULL,
  observed_on TEXT NOT NULL,
  source_url  TEXT NOT NULL,
  read_at     TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS ix_guide_ungraded_card ON guide_ungraded(card_key);
