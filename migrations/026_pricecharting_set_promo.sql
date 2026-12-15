-- Migration 026: a promo set maps to PriceCharting's single Promo set.
--
-- PriceCharting keeps every promo card in one set page, `Promo`. Our catalogue keeps them
-- in nineteen lists of its own (`Wizards Black Star Promos`, `SWSH Black Star Promos`,
-- `SM Black Star Promos`, `XY Black Star Promos`, …), and no PriceCharting page will ever
-- name those sets, so the name rule and the card-listing rule cannot map them: their cards
-- keep the old word rule and can be read from another set's page or refused.
--
-- The mapping is still read, not guessed. The Promo set page names itself a promo set, and
-- PriceCharting's own search for a card of ours files that card under it, by number and by
-- name. Both are recorded, so `evidence = 'promo'` says which reading was used:
--
--   heading   the set page's own heading names our set
--   cards     every card of our set is listed on that set page, under its set path
--   promo     the Promo set names a promo set and our card is filed in it
--
-- SQLite cannot change a CHECK constraint in place, so the table is rebuilt with the old
-- allowed values and the new one. Every row is copied as it was.

CREATE TABLE pricecharting_set_new (
  set_id    TEXT NOT NULL,
  lang      TEXT NOT NULL,
  slug      TEXT NOT NULL,
  page_name TEXT NOT NULL,
  page_url  TEXT NOT NULL,
  read_at   TEXT NOT NULL,
  evidence  TEXT NOT NULL DEFAULT 'heading'
            CHECK (evidence IN ('heading', 'cards', 'promo')),
  evidence_detail TEXT,
  PRIMARY KEY (set_id, lang),
  FOREIGN KEY (set_id, lang) REFERENCES card_set(set_id, lang)
);

INSERT INTO pricecharting_set_new
  (set_id, lang, slug, page_name, page_url, read_at, evidence, evidence_detail)
SELECT set_id, lang, slug, page_name, page_url, read_at, evidence, evidence_detail
  FROM pricecharting_set;

DROP TABLE pricecharting_set;

ALTER TABLE pricecharting_set_new RENAME TO pricecharting_set;

CREATE INDEX IF NOT EXISTS ix_pcs_slug ON pricecharting_set(slug);
