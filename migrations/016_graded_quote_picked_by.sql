-- Migration 016: graded_quote.picked_by — how the page behind a guide value was chosen.
--
-- A card can have more than one PriceCharting page: a plain printing, a reverse holo, a
-- 1st edition. When several pages carry the card's name and number, the card's variant
-- chooses one, so the quote comes from a page that was picked by printing rather than by
-- the search result alone. `graded_quote` as it stood named the page it came from but not
-- why that page was the one, so a wrong-printing page looked exactly like a right one.
--
--   search    the search result was already the card page, or only one candidate existed
--   printing  the variant chose the page among several printings, and the page's own
--             heading was read back to check it names that printing
--
-- NULL means the pick was not recorded: rows written before this migration carry it. They
-- still show their page URL, so a wrong printing can be seen there. Nothing is written
-- into this column by guessing.

ALTER TABLE graded_quote ADD COLUMN picked_by TEXT
  CHECK (picked_by IS NULL OR picked_by IN ('search', 'printing'));
