-- Migration 031: show forecast direction in the watch list and alert on a change.
--
-- `card_forecast` keeps the direction stored by the previous forecast run beside the
-- new one. A direction change rule compares those two values. When there is no current
-- or earlier direction, the rule is not met and names what is missing.
--
-- `direction_change` takes no threshold, so `alert_rule` is rebuilt to allow a NULL
-- threshold for that kind only. SQLite cannot alter a CHECK constraint in place.
-- One direction change rule per card is enforced by a partial unique index.

PRAGMA foreign_keys=OFF;

BEGIN;

ALTER TABLE card_forecast
  ADD COLUMN previous_direction TEXT
    CHECK (previous_direction IS NULL OR previous_direction IN ('rise', 'sink', 'none'));

ALTER TABLE card_forecast
  ADD COLUMN previous_computed_at TEXT;

CREATE TABLE alert_rule_new (
  rule_id     INTEGER PRIMARY KEY AUTOINCREMENT,
  card_key    TEXT NOT NULL REFERENCES card(card_key) ON DELETE CASCADE,
  kind        TEXT NOT NULL CHECK (kind IN (
                 'price_above', 'price_below',
                 'move_30_up', 'move_30_down',
                 'move_90_up', 'move_90_down',
                 'direction_change'
              )),
  threshold   REAL CHECK (threshold IS NULL OR threshold > 0),
  created_at  TEXT NOT NULL,
  CHECK (
    (kind = 'direction_change' AND threshold IS NULL)
    OR (kind <> 'direction_change' AND threshold IS NOT NULL)
  ),
  UNIQUE (card_key, kind, threshold)
);

INSERT INTO alert_rule_new (rule_id, card_key, kind, threshold, created_at)
SELECT rule_id, card_key, kind, threshold, created_at
  FROM alert_rule;

DROP TABLE alert_rule;
ALTER TABLE alert_rule_new RENAME TO alert_rule;

CREATE INDEX IF NOT EXISTS ix_alert_rule_card ON alert_rule(card_key);
CREATE UNIQUE INDEX IF NOT EXISTS ux_alert_rule_direction
  ON alert_rule(card_key)
  WHERE kind = 'direction_change';

COMMIT;

PRAGMA foreign_keys=ON;
