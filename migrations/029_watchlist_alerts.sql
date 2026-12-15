-- Migration 029: watch_card and alert_rule — the owner's watch list and on-site rules.
--
-- A watched card is the owner's own statement, like holding: nothing in a capture job
-- writes it. A rule hangs off a watched card and is checked when the site asks for
-- alerts, against the newest stored card_signal row. The rule stores only what the
-- owner asked for (kind and threshold); the current value, its date and whether the
-- condition is met are read at request time, so an alert cannot go stale silently.
--
-- Deleting a watched card removes its rules with it (ON DELETE CASCADE).

CREATE TABLE IF NOT EXISTS watch_card (
  card_key  TEXT PRIMARY KEY REFERENCES card(card_key) ON DELETE CASCADE,
  added_at  TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS ix_watch_card_added ON watch_card(added_at);

CREATE TABLE IF NOT EXISTS alert_rule (
  rule_id     INTEGER PRIMARY KEY AUTOINCREMENT,
  card_key    TEXT NOT NULL REFERENCES card(card_key) ON DELETE CASCADE,
  kind        TEXT NOT NULL CHECK (kind IN (
                 'price_above', 'price_below',
                 'move_30_up', 'move_30_down',
                 'move_90_up', 'move_90_down'
              )),
  threshold   REAL NOT NULL CHECK (threshold > 0),
  created_at  TEXT NOT NULL,
  UNIQUE (card_key, kind, threshold)
);

CREATE INDEX IF NOT EXISTS ix_alert_rule_card ON alert_rule(card_key);
