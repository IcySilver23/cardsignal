-- Migration 015: graded_quote_refusal — why a card has no PriceCharting value.
--
-- A card with no graded value looked the same as every other such card: nothing in
-- `graded_quote`, and one line in a log file. The log is not part of the answer, so the
-- reason could not reach the card page, and the page could not say whether PriceCharting
-- has no page for the card, lists several cards with that name and number, or answered
-- with an error.
--
-- So the reason is stored here, one row per card and source, with the sentence the worker
-- produced and the page names it matched. The kind is a small closed set, so the page can
-- group the reasons without reading the sentence:
--
--   no_page       PriceCharting has no page for the card
--   ambiguous     PriceCharting lists several cards for that name and number
--   another_card  the page found is a different card with the same number
--   http_error    PriceCharting answered with an error status
--   unreachable   the request did not get through
--
-- Not append-only, unlike the fee and postage tables: a refusal is the current state of a
-- question, not a rate that was charged. A later successful read deletes the row, so the
-- page never calls a card unreadable after a page was found.

CREATE TABLE IF NOT EXISTS graded_quote_refusal (
  card_key     TEXT NOT NULL REFERENCES card(card_key),
  source_id    TEXT NOT NULL REFERENCES source(source_id),
  reason_kind  TEXT NOT NULL CHECK (reason_kind IN
                 ('no_page', 'ambiguous', 'another_card', 'http_error', 'unreachable')),
  detail       TEXT NOT NULL,            -- the worker's sentence, verbatim
  candidates   TEXT,                     -- the page names it matched, comma separated
  search_url   TEXT,                     -- the search page that produced the answer
  attempted_on TEXT NOT NULL,            -- the day of the refused read
  read_at      TEXT NOT NULL,
  PRIMARY KEY (card_key, source_id)
);

CREATE INDEX IF NOT EXISTS ix_gqr_kind ON graded_quote_refusal(reason_kind, attempted_on);
