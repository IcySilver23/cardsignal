-- Migration 023: the observed PSA 10 rate of one card.
--
-- `gem_rate` holds a set's share, because that is the grain the free published file comes
-- in. A card's own share is better, and PSA publishes it per card: how many copies of
-- that card it graded and how many are 10s. CompsAPI serves that report with a free key,
-- so the cards the owner actually holds can carry their own rate instead of their set's.
--
-- One row per card, replaced on a re-read: a population only grows, and the newest read
-- is the current one. `matched_name` and `matched_number` are what the source said the
-- card was, so a wrong match can be seen rather than trusted. `read_on` is the day the
-- report was read; PSA's report carries no as-of date of its own.

CREATE TABLE IF NOT EXISTS card_pop (
  card_key TEXT PRIMARY KEY REFERENCES card(card_key),
  spec_id TEXT,
  ten_count INTEGER NOT NULL CHECK (ten_count >= 0),
  graded_total INTEGER NOT NULL CHECK (graded_total >= 0),
  rate REAL NOT NULL CHECK (rate >= 0 AND rate <= 1),
  source TEXT NOT NULL,
  source_url TEXT,
  matched_name TEXT,
  matched_number TEXT,
  read_on TEXT NOT NULL,
  fetched_at TEXT NOT NULL,
  CHECK (ten_count <= graded_total)
);
