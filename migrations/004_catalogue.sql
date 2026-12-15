-- CardSignal AI — migration 004: TCGdex catalogue bridge and import bookkeeping.
--
-- R9  card_external_id holds the marketplace ids TCGdex publishes for a card's
--     printings (TCGplayer productId, Cardmarket idProduct). Without it the
--     Phase-2 mapping would have to re-crawl ~24k card payloads to learn that
--     product 487828 *is* sv01-001, or fall back to matching names — which is how
--     variant prices get mixed up. TCGCSV's archive uses the same TCGplayer id
--     space as the live feed, so one row per id serves both.
-- R10 catalogue_fetch mirrors archive_fetch (R5): the catalogue is ~24k card
--     requests against a free API that throttles and periodically 503s, so the
--     import must be resumable per set and its progress has to be visible rather
--     than inferred from row counts.
-- R11 card_set.abbreviation: TCGdex publishes the printed set abbreviation (SVI
--     for sv01) and TCGCSV groups carry the same abbreviation, which makes the
--     set half of the mapping an equality check instead of a name guess.

CREATE TABLE IF NOT EXISTS card_external_id (
  card_key    TEXT NOT NULL REFERENCES card(card_key),
  source_id   TEXT NOT NULL REFERENCES source(source_id),
  external_id TEXT NOT NULL,
  printing    TEXT,                       -- TCGdex's own label: 'normal', 'reverse-holofoil', ...
  observed_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_cei ON card_external_id(
  card_key, source_id, external_id, COALESCE(printing, ''));
CREATE INDEX IF NOT EXISTS ix_cei_product ON card_external_id(source_id, external_id);

CREATE TABLE IF NOT EXISTS catalogue_fetch (
  set_id       TEXT NOT NULL,
  lang         TEXT NOT NULL,
  status       TEXT NOT NULL CHECK (status IN ('pending','ok','partial','failed')),
  cards_total  INTEGER,
  cards_loaded INTEGER,
  cards_failed INTEGER,
  fetched_at   TEXT,
  error        TEXT,
  PRIMARY KEY (set_id, lang)
);

ALTER TABLE card_set ADD COLUMN abbreviation TEXT;
