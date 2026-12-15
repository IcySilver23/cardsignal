-- Migration 022: the observed PSA 10 rate of a set, per card.
--
-- The chance of a 10 was the owner's own number (30% by default). It can be observed:
-- PSA publishes how many copies of a card it graded and how many of those are 10s, so
-- the share is a real measurement of what people sent in. This table stores that share
-- per set, because that is the grain the free published data comes in (CardTrack's study
-- of PSA's population, CC-BY 4.0, one row per set). A card's chance is its set's share.
--
-- `set_id` is the catalogue's own set id when the import matched the set by name or by
-- the number in the code (sv8 and sv08 are the same set), so `card.set_id` joins with no
-- mapping table. `source_set_id` keeps the id the source used, for checking the match.
--
-- The rate is the share of graded copies, not the odds that a particular copy grades 10:
-- the copies people send in are the ones they think can grade high. The page says so.

CREATE TABLE IF NOT EXISTS gem_rate (
  set_id TEXT PRIMARY KEY,
  source_set_id TEXT NOT NULL,
  set_name TEXT NOT NULL,
  era TEXT,
  year INTEGER,
  cards_with_pop INTEGER,
  graded_total INTEGER NOT NULL CHECK (graded_total >= 0),
  ten_count INTEGER NOT NULL CHECK (ten_count >= 0),
  rate REAL NOT NULL CHECK (rate >= 0 AND rate <= 1),
  source TEXT NOT NULL,
  source_url TEXT NOT NULL,
  observed_on TEXT NOT NULL,
  imported_at TEXT NOT NULL,
  CHECK (ten_count <= graded_total)
);
