-- Migration 018: pricecharting_set — our set, and the PriceCharting set page it is.
--
-- A PriceCharting card page lives at /game/<set-slug>/<card-slug>, and the slug is the set.
-- Our matching only asked that every word of our set name appear in the path, so for
-- `Base Set` the path `pokemon-base-set-2` (Base Set 2) and `pokemon-chinese-base-set`
-- both passed, and a Base Set card could be quoted from another set's page — or refused
-- as ambiguous when two pages stayed. The set is known exactly, so it is mapped exactly:
--
--   set_id, lang   our `card_set` row
--   slug           PriceCharting's set path, e.g. `pokemon-neo-destiny`
--   page_name      the set name the PriceCharting page itself uses, kept as evidence
--   page_url       the set page it was read from
--   read_at        the day of that read
--
-- Written by `scripts/map_pricecharting_sets.py` only when the set page's own heading names
-- our set and no other candidate does. A set with no row keeps the old word rule, so a
-- missing mapping makes the reader no bolder, only less exact.

CREATE TABLE IF NOT EXISTS pricecharting_set (
  set_id    TEXT NOT NULL,
  lang      TEXT NOT NULL,
  slug      TEXT NOT NULL,
  page_name TEXT NOT NULL,
  page_url  TEXT NOT NULL,
  read_at   TEXT NOT NULL,
  PRIMARY KEY (set_id, lang),
  FOREIGN KEY (set_id, lang) REFERENCES card_set(set_id, lang)
);

CREATE INDEX IF NOT EXISTS ix_pcs_slug ON pricecharting_set(slug);
