-- Migration 019: pricecharting_set.evidence — how each set mapping was read.
--
-- Migration 018 wrote a mapping only when a PriceCharting set page's own heading names
-- our set. That is the strongest reading, but PriceCharting names a few sets differently
-- from our catalogue: our `McDonald's Collection 2016` is their `McDonalds 2016`, our
-- `151` is their `Scarlet & Violet 151`. Leaving those unmapped meant their cards could
-- not be read from the right page at all.
--
-- A set page also lists the cards it holds, so a second reading is possible: a page that
-- lists every card of our set, by number and by name, is our set. So that a mapping never
-- gets bolder without saying so, the way it was read is stored with it:
--
--   heading   the set page's own heading names our set
--   cards     every card of our set is listed on that set page, under its set path
--
-- `evidence_detail` keeps the observation itself: the page name that matched, or how many
-- of our cards were listed. A row written before this migration reads as `heading`, which
-- is what it was.

ALTER TABLE pricecharting_set ADD COLUMN evidence TEXT NOT NULL DEFAULT 'heading'
  CHECK (evidence IN ('heading', 'cards'));

ALTER TABLE pricecharting_set ADD COLUMN evidence_detail TEXT;
