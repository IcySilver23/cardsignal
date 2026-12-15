-- Migration 017: graded_quote.page_check — the old pages read back against the variant.
--
-- Rows written before migration 016 keep `picked_by` NULL, so a page that was chosen for
-- the wrong printing looks the same as one the search found. Their `source_url` is still
-- stored, so each of those pages is read again and its own heading is compared to the
-- card's variant. The answer is an observation of that page, never a pick:
--
--   names_variant   the heading names the printing this card is
--   other_printing  the heading names a different printing
--   no_printing     the heading names no printing, and the card is a printing this
--                   catalogue names as one of several (so the plain printing is another)
--
-- `page_names` keeps the printing words the heading used, so the card page can say which
-- printing the page claims. `page_checked_at` is the day of the read-back, as the quote's
-- `observed_on` is the day of the price read. NULL `page_check` means the page was not read
-- back yet, or the rule has no opinion about this variant. `picked_by` is never written
-- from this: it records only what the reader did, and nothing here guesses it.

ALTER TABLE graded_quote ADD COLUMN page_check TEXT
  CHECK (page_check IS NULL OR page_check IN
           ('names_variant', 'other_printing', 'no_printing'));
ALTER TABLE graded_quote ADD COLUMN page_names TEXT;
ALTER TABLE graded_quote ADD COLUMN page_checked_at TEXT;
