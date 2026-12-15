-- Migration 012: allow `public_web` as an access basis.
--
-- PriceCharting publishes a value per grade on a page anyone can open in a browser, with
-- no key and no account. None of the existing bases describe that: it is not an official
-- API, not a download, not a feed, not a user export and not manual entry. Rather than
-- file it under a basis that would be untrue, the check is widened by one value.
--
-- SQLite cannot alter a CHECK constraint, so the table is rebuilt. Foreign keys are off
-- for the rebuild only: other tables reference `source(source_id)` by name, and the name
-- survives the swap.

PRAGMA foreign_keys=OFF;

BEGIN;

CREATE TABLE source_new (
  source_id        TEXT PRIMARY KEY,
  name             TEXT NOT NULL,
  access_basis     TEXT NOT NULL CHECK (access_basis IN
                     ('official_api','official_download','public_rss',
                      'user_export','manual','internal_endpoint','public_web')),
  permitted_use    TEXT NOT NULL CHECK (permitted_use IN
                     ('local_research','import_only','display_with_attribution')),
  base_url         TEXT,
  rate_limit_per_min REAL,
  daily_cap        INTEGER,
  attribution_text TEXT,
  enabled          INTEGER NOT NULL DEFAULT 1,
  created_at       TEXT NOT NULL
);

INSERT INTO source_new
  (source_id, name, access_basis, permitted_use, base_url, rate_limit_per_min,
   daily_cap, attribution_text, enabled, created_at)
SELECT source_id, name, access_basis, permitted_use, base_url, rate_limit_per_min,
       daily_cap, attribution_text, enabled, created_at
  FROM source;

DROP TABLE source;
ALTER TABLE source_new RENAME TO source;

COMMIT;

PRAGMA foreign_keys=ON;
