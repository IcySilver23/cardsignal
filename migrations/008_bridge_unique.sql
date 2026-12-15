-- Migration 008: one card_external_id row per card and marketplace id.
--
-- Migration 004 made the key (card_key, source_id, external_id, printing), so the same
-- id could sit twice on one card when the two rows disagreed about the printing. That is
-- how `ecard2:74b:reverse_holofoil` came to hold id 84972 twice, once as 'reverse' and
-- once with no printing: not two statements about the card, but one claim written by two
-- bridge scripts. Nothing in the app wants that second row — the mapper reads at most one
-- printing claim per row — so the printing is not part of the identity.
--
-- With this index `INSERT OR IGNORE` behaves as the bridge scripts already assumed: a
-- second row for one card and id is ignored instead of inserted. Measured 2026-12-09
-- before writing it: 1 duplicate pair in the table, 0 after the older row was removed.
--
-- The 004 index is dropped, not kept beside this one: (card_key, source_id, external_id)
-- is a prefix-stricter key, so every row it allows is already allowed here and the old
-- one would only carry a constraint this one has replaced.

DROP INDEX IF EXISTS ux_cei;
CREATE UNIQUE INDEX IF NOT EXISTS ux_cei_card_id ON card_external_id(
  card_key, source_id, external_id);
