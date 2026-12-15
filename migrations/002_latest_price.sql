-- Migration 002: latest_price.
--
-- Why this exists: a day of snapshots is ~165k TCGplayer observations and
-- ~400-570k Cardmarket observations. At that rate SQLite would carry ~170M rows
-- for the archive alone (~60 GB). docs/DATABASE_SCHEMA.md §11 already specifies
-- the correct split: the parquet lake is authoritative for series, SQLite holds
-- catalogue state and a materialised "latest value" view for fast pages.
--
-- So: full observation history -> data/lake/prices/source=*/date=*/*.parquet
--     newest value per (product, kind) -> latest_price (this table)
--     true sale transactions -> price_observation / sale (small, when they exist)
--
-- Reads of history go through DuckDB over the lake; nothing here pretends to be
-- a time-series store.

CREATE TABLE IF NOT EXISTS latest_price (
  product_id    TEXT NOT NULL REFERENCES market_product(product_id),
  price_kind    TEXT NOT NULL,
  value         REAL NOT NULL CHECK (value >= 0),
  currency      TEXT NOT NULL,
  observed_at   TEXT NOT NULL,
  observed_date TEXT NOT NULL,
  source_id     TEXT NOT NULL REFERENCES source(source_id),
  quality       TEXT NOT NULL,
  is_estimate   INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (product_id, price_kind)
);
CREATE INDEX IF NOT EXISTS ix_latest_kind ON latest_price(price_kind, observed_date);
CREATE INDEX IF NOT EXISTS ix_latest_source ON latest_price(source_id, observed_date);
