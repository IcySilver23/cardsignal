-- CardSignal AI — migration 001: core identity, market, operations.
-- Implements the Phase-1 subset of docs/DATABASE_SCHEMA.md. Tables for social,
-- news, prediction, scoring and portfolio arrive in later migrations (002+).
--
-- Refinements discovered while implementing against real TCGCSV data
-- (recorded here because the design doc is the spec and drift must be visible):
--   R1 market_product.card_key is NULLABLE with mapping_status. TCGCSV gives us
--      productId + groupId + printing with no card identity. Capture must not be
--      blocked on catalogue mapping (Phase 2), so unmapped products are stored
--      explicitly as 'unmapped' rather than being dropped or faked.
--   R2 price_kind gains 'aggregate_direct_low' (TCGCSV directLowPrice) and
--      'aggregate_avg_1/7/30' for Cardmarket rolling averages.
--   R3 market_product gains source_category (TCGCSV groupId / Cardmarket idCategory)
--      because category semantics differ per source and must not be conflated.
--   R4 price_observation uniqueness uses a COALESCE() expression index: SQLite
--      treats NULLs as distinct, so a plain UNIQUE(...) would accept duplicate
--      rows on every re-run of an idempotent job.
--   R5 archive_fetch tracks the TCGCSV archive backfill (resumable, checksummed).
--
-- Timestamps are ISO-8601 UTC TEXT. Identifiers are TEXT (card numbers are
-- alphanumeric and zero-padding is significant).

CREATE TABLE IF NOT EXISTS game (
  game_id TEXT PRIMARY KEY,
  name    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS source (
  source_id        TEXT PRIMARY KEY,
  name             TEXT NOT NULL,
  access_basis     TEXT NOT NULL CHECK (access_basis IN
                     ('official_api','official_download','public_rss',
                      'user_export','manual','internal_endpoint')),
  permitted_use    TEXT NOT NULL CHECK (permitted_use IN
                     ('local_research','import_only','display_with_attribution')),
  base_url         TEXT,
  rate_limit_per_min REAL,
  daily_cap        INTEGER,
  attribution_text TEXT,
  enabled          INTEGER NOT NULL DEFAULT 1,
  created_at       TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS ingestion_run (
  run_id        INTEGER PRIMARY KEY,
  source_id     TEXT NOT NULL REFERENCES source(source_id),
  job_name      TEXT NOT NULL,
  started_at    TEXT NOT NULL,
  finished_at   TEXT,
  status        TEXT NOT NULL CHECK (status IN ('running','ok','partial','failed','skipped')),
  rows_fetched  INTEGER NOT NULL DEFAULT 0,
  rows_loaded   INTEGER NOT NULL DEFAULT 0,
  rows_rejected INTEGER NOT NULL DEFAULT 0,
  bytes         INTEGER,
  error         TEXT,
  next_retry_at TEXT
);
CREATE INDEX IF NOT EXISTS ix_run_job ON ingestion_run(job_name, started_at);
CREATE INDEX IF NOT EXISTS ix_run_status ON ingestion_run(status, started_at);

CREATE TABLE IF NOT EXISTS data_quality_issue (
  issue_id    INTEGER PRIMARY KEY,
  run_id      INTEGER REFERENCES ingestion_run(run_id),
  source_id   TEXT,
  card_key    TEXT,
  product_id  TEXT,
  severity    TEXT NOT NULL CHECK (severity IN ('info','warn','error')),
  kind        TEXT NOT NULL,
  detail      TEXT NOT NULL,
  detected_at TEXT NOT NULL,
  resolved_at TEXT
);
CREATE INDEX IF NOT EXISTS ix_dqi_kind ON data_quality_issue(kind, detected_at);

CREATE TABLE IF NOT EXISTS card_set (
  set_id           TEXT NOT NULL,
  game_id          TEXT NOT NULL REFERENCES game(game_id),
  lang             TEXT NOT NULL,
  name             TEXT NOT NULL,
  series           TEXT,
  printed_total    INTEGER,
  total            INTEGER,
  release_date     TEXT,
  release_date_source TEXT,
  symbol_url       TEXT,
  logo_url         TEXT,
  metadata_source  TEXT NOT NULL REFERENCES source(source_id),
  updated_at       TEXT NOT NULL,
  PRIMARY KEY (set_id, lang)
);

CREATE TABLE IF NOT EXISTS card (
  card_key     TEXT PRIMARY KEY,
  game_id      TEXT NOT NULL REFERENCES game(game_id),
  set_id       TEXT NOT NULL,
  lang         TEXT NOT NULL,
  local_id     TEXT NOT NULL,
  name         TEXT NOT NULL,
  variant      TEXT NOT NULL CHECK (variant IN
                 ('normal','holofoil','reverse_holofoil','first_edition_holofoil',
                  'first_edition_normal','shadowless','promo','error','sealed','other')),
  stamp        TEXT,
  rarity       TEXT,
  illustrator  TEXT,
  supertype    TEXT,
  subtypes     TEXT,
  national_pokedex_numbers TEXT,
  image_url    TEXT,
  image_url_large TEXT,
  regulation_mark TEXT,
  metadata_source TEXT NOT NULL REFERENCES source(source_id),
  metadata_confidence REAL NOT NULL DEFAULT 1.0,
  language_of_printing TEXT,
  created_at   TEXT NOT NULL,
  updated_at   TEXT NOT NULL,
  FOREIGN KEY (set_id, lang) REFERENCES card_set(set_id, lang)
);
CREATE INDEX IF NOT EXISTS ix_card_name ON card(name);
CREATE INDEX IF NOT EXISTS ix_card_set ON card(set_id, lang);
CREATE INDEX IF NOT EXISTS ix_card_illustrator ON card(illustrator);

CREATE TABLE IF NOT EXISTS market_product (
  product_id         TEXT PRIMARY KEY,
  source_id          TEXT NOT NULL REFERENCES source(source_id),
  external_id        TEXT NOT NULL,
  card_key           TEXT REFERENCES card(card_key),          -- R1: nullable
  mapping_status     TEXT NOT NULL DEFAULT 'unmapped' CHECK (mapping_status IN
                       ('unmapped','mapped','manual','rejected')),
  product_type       TEXT NOT NULL CHECK (product_type IN ('raw','graded','sealed','other')),
  source_category    TEXT,                                     -- R3
  printing           TEXT,
  condition          TEXT,
  grading_company    TEXT,
  grade              REAL,
  display_name       TEXT,
  url                TEXT,
  mapping_confidence REAL NOT NULL DEFAULT 1.0,
  mapping_method     TEXT,
  verified_at        TEXT,
  verified_by        TEXT,
  notes              TEXT,
  first_seen_at      TEXT NOT NULL,
  last_seen_at       TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_mp_card ON market_product(card_key, source_id);
CREATE UNIQUE INDEX IF NOT EXISTS ux_mp_identity ON market_product(
  source_id, external_id, COALESCE(printing,''), COALESCE(condition,''),
  COALESCE(grading_company,''), COALESCE(grade,-1)
);
CREATE INDEX IF NOT EXISTS ix_mp_unmapped ON market_product(mapping_status, source_id);

CREATE TABLE IF NOT EXISTS price_observation (
  observation_id   INTEGER PRIMARY KEY,
  product_id       TEXT NOT NULL REFERENCES market_product(product_id),
  source_id        TEXT NOT NULL REFERENCES source(source_id),
  observed_at      TEXT NOT NULL,
  observed_date    TEXT NOT NULL,
  price_kind       TEXT NOT NULL CHECK (price_kind IN
                     ('aggregate_market','aggregate_low','aggregate_mid','aggregate_high',
                      'aggregate_trend','aggregate_direct_low',
                      'aggregate_avg_1','aggregate_avg_7','aggregate_avg_30',
                      'sale','ask','estimate','manual')),
  value            REAL NOT NULL CHECK (value >= 0),
  currency         TEXT NOT NULL,
  condition        TEXT,
  grade            REAL,
  grading_company  TEXT,
  is_foil          INTEGER,
  sales_count      INTEGER,
  listing_count    INTEGER,
  is_estimate      INTEGER NOT NULL DEFAULT 0,
  estimate_origin  TEXT,
  quality          TEXT NOT NULL CHECK (quality IN ('verified','normal','suspect','quarantined')),
  quality_reason   TEXT,
  run_id           INTEGER NOT NULL REFERENCES ingestion_run(run_id),
  ingested_at      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_po_series ON price_observation(product_id, observed_date);
CREATE INDEX IF NOT EXISTS ix_po_date ON price_observation(observed_date, source_id);
CREATE UNIQUE INDEX IF NOT EXISTS ux_po_identity ON price_observation(
  source_id, product_id, observed_date, price_kind,
  COALESCE(condition,''), COALESCE(grading_company,''), COALESCE(grade,-1)
);

CREATE TABLE IF NOT EXISTS listing_snapshot (
  product_id    TEXT NOT NULL REFERENCES market_product(product_id),
  source_id     TEXT NOT NULL REFERENCES source(source_id),
  observed_date TEXT NOT NULL,
  active_count  INTEGER,
  lowest_ask    REAL,
  median_ask    REAL,
  currency      TEXT,
  run_id        INTEGER NOT NULL REFERENCES ingestion_run(run_id),
  PRIMARY KEY (product_id, source_id, observed_date)
);

CREATE TABLE IF NOT EXISTS daily_bar (
  product_id      TEXT NOT NULL REFERENCES market_product(product_id),
  bar_date        TEXT NOT NULL,
  open REAL, high REAL, low REAL, close REAL,
  agg_market REAL, agg_low REAL, agg_trend REAL,
  currency        TEXT NOT NULL,
  n_observations  INTEGER NOT NULL,
  n_sales         INTEGER,
  staleness_days  INTEGER NOT NULL,
  is_interpolated INTEGER NOT NULL DEFAULT 0,
  bar_source      TEXT NOT NULL,
  PRIMARY KEY (product_id, bar_date)
);

CREATE TABLE IF NOT EXISTS archive_fetch (      -- R5: TCGCSV backfill bookkeeping
  archive_date  TEXT PRIMARY KEY,
  status        TEXT NOT NULL CHECK (status IN ('pending','ok','empty','failed')),
  bytes         INTEGER,
  sha256        TEXT,
  observations  INTEGER,
  attempts      INTEGER NOT NULL DEFAULT 0,
  error         TEXT,
  fetched_at    TEXT,
  updated_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS fx_rate (
  base TEXT NOT NULL, quote TEXT NOT NULL, rate_date TEXT NOT NULL,
  rate REAL NOT NULL, source TEXT NOT NULL,
  PRIMARY KEY (base, quote, rate_date)
);

CREATE TABLE IF NOT EXISTS job_lock (
  lock_name   TEXT PRIMARY KEY,
  owner       TEXT NOT NULL,
  acquired_at TEXT NOT NULL,
  expires_at  TEXT NOT NULL
);

-- Append-only guard: an observation's measured value may never be silently
-- rewritten. Corrections insert a new row plus a data_quality_issue.
CREATE TRIGGER IF NOT EXISTS trg_po_no_value_update
BEFORE UPDATE ON price_observation
WHEN OLD.value IS NOT NEW.value OR OLD.observed_date IS NOT NEW.observed_date
BEGIN
  SELECT RAISE(ABORT, 'price_observation is append-only; insert a corrected row');
END;

CREATE TRIGGER IF NOT EXISTS trg_po_no_delete
BEFORE DELETE ON price_observation
BEGIN
  SELECT RAISE(ABORT, 'price_observation rows may not be deleted');
END;

INSERT OR IGNORE INTO game (game_id, name) VALUES ('pokemon', 'Pokémon TCG');
