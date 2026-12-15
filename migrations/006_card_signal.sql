-- Migration 006: card_signal — the observation-grid indicators, one row per card.
--
-- Derived from daily_bar by services/workers/signals.py and rebuildable at any time:
-- nothing here is an observation, so a dropped row costs a recomputation, never a
-- price. It is materialised because the alternative is reading ~9.4M bars to answer
-- "which cards moved most", which is the question every rail asks.
--
-- The cohort columns carry the context in the same row. Without them a page can only
-- say "+31.8%"; with them it can say "+31.8% against a set median of +4.1%, 86th
-- percentile" — the difference between a number and a finding. A cohort thinner than
-- five priced members is left NULL rather than measured against two other cards.

CREATE TABLE IF NOT EXISTS card_signal (
  card_key          TEXT PRIMARY KEY REFERENCES card(card_key),
  product_id        TEXT NOT NULL,
  asof              TEXT NOT NULL,   -- the date of the last print the row is built from
  price             REAL NOT NULL,
  change_30         REAL,            -- percent across 30 prints, not 30 days
  change_90         REAL,
  change_180        REAL,
  range_365         REAL,            -- 0 = the window low, 1 = the window high
  high_365          REAL,
  low_365           REAL,
  drawdown_90       REAL,            -- negative percent, peak to trough
  sma_20            REAL,
  sma_50            REAL,
  rsi_14            REAL,
  vol_30            REAL,            -- log-return sd per print, never annualised
  support_price     REAL,
  support_status    TEXT,            -- confirmed | candidate
  resistance_price  REAL,
  resistance_status TEXT,
  prints_90         INTEGER,
  median_gap_days   INTEGER,
  staleness_days    INTEGER,
  set_id            TEXT,
  rarity            TEXT,
  set_median_90     REAL,
  set_pct_90        REAL,
  rarity_median_90  REAL,
  rarity_pct_90     REAL,
  computed_at       TEXT NOT NULL
);

-- "the strongest movers in this set", "the best 90-print change on the site".
CREATE INDEX IF NOT EXISTS ix_card_signal_set ON card_signal(set_id);
CREATE INDEX IF NOT EXISTS ix_card_signal_change90 ON card_signal(change_90);
CREATE INDEX IF NOT EXISTS ix_card_signal_asof ON card_signal(asof);
