-- Migration 021: the cards the owner has.
--
-- One row per card, not per copy: the question this table answers is "what should I do
-- with this card", and two copies of one card get the same answer. `paid_usd` is optional
-- and has no consumer yet; it is here because a cost basis cannot be reconstructed later,
-- and a card added today with no price paid is a card whose history is lost.
--
-- Nothing is written by a capture job: a holding is the owner's own statement, like a
-- postage figure they set (grading_postage.source_kind = 'user').

CREATE TABLE IF NOT EXISTS holding (
  card_key TEXT PRIMARY KEY REFERENCES card(card_key),
  paid_usd REAL CHECK (paid_usd IS NULL OR paid_usd >= 0),
  added_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS ix_holding_added ON holding(added_at);
