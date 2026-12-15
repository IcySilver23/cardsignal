-- Migration 024: the PSA spec a card was matched to, when the owner chose it.
--
-- PSA files some vintage cards without a collector number: Base Set Charizard is "Foil",
-- number 000, under "Pokemon Base Set Pack", with the printing in the variety
-- ("Unlimited-Thin Font-Charizard", "1st Edition-Charizard", ...). The number cannot
-- confirm a match there, and several varieties fit one card, so an automatic match would
-- be a guess. The owner picks the spec once; this table remembers the pick, and every
-- later read asks for that spec by id instead of searching by name.
--
-- The pick is the owner's statement, like a holding: nothing writes it but the picker.
-- `label` is what the picker showed them (subject, variety, set), so the choice can be
-- read back without another request.

CREATE TABLE IF NOT EXISTS card_spec (
  card_key TEXT PRIMARY KEY REFERENCES card(card_key),
  spec_id TEXT NOT NULL,
  label TEXT,
  chosen_at TEXT NOT NULL
);

-- How the stored population was found: by the keyword lookup, or by a spec the owner
-- chose. A row read from a chosen spec is not a match the reader made, and says so.
ALTER TABLE card_pop ADD COLUMN spec_source TEXT;
