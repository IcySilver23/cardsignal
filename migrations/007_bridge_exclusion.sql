-- Migration 007: bridge_exclusion — the id claims TCGdex gets wrong.
--
-- `card_external_id` holds what TCGdex says: card X is TCGplayer product Y. That claim
-- is sometimes wrong in a specific way: one product id is filed under two card rows
-- that are *different cards* — a set's main run and its subset reprint, a trainer kit's
-- two half-decks, a promo and the promo it shares a number with — and nothing in the
-- product's own printing can tell those rows apart. The mapper refuses them rather than
-- hanging the price on whichever row happens to come first.
--
-- The correction belongs beside the claim, not on top of it. The crawl rewrites
-- `card_external_id` on every import, so a deleted row would come back and take the
-- ambiguity with it. A row here says "product Y is not card X"; the mapper drops it
-- from the candidates before `resolve()` runs, so the printing rules decide the rest
-- as usual.
--
-- `rule` is how the decision was read off TCGplayer's own listing ('number' — the
-- product's number is this card's; 'set-name' — the product's name carries the
-- half-deck the card's set is). `evidence` keeps the line that decided it, so a
-- reviewer can check the call without re-reading 222 group listings.

CREATE TABLE IF NOT EXISTS bridge_exclusion (
  source_id   TEXT NOT NULL REFERENCES source(source_id),
  external_id TEXT NOT NULL,
  card_key    TEXT NOT NULL REFERENCES card(card_key),
  rule        TEXT NOT NULL,
  evidence    TEXT NOT NULL,
  decided_at  TEXT NOT NULL,
  PRIMARY KEY (source_id, external_id, card_key)
);
