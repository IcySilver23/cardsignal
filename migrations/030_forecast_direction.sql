-- Migration 030: replace the failed percent-error forecast tables with a direction model.
--
-- All three tables are derived: services/workers/forecast.py replaces them in one
-- transaction, so a failed run leaves the previous ones intact. Nothing here is an
-- observation of a price.
--
-- forecast_backtest is the out-of-sample evidence, one row per direction (`rise` or
-- `sink`) and per period (`all` or one snapshot date): how many held-out cards were
-- called that way, the share that moved that way (hit_rate), the share of all held-out
-- cards that moved that way (base_rate), and their difference in percentage points
-- (lift_pp).
--
-- card_forecast holds one row per eligible card. `probability_rise` is the fitted
-- chance that the price is higher 90 days later; `direction` is `rise` when the chance
-- is at least rise_min_probability, `sink` when at most sink_max_probability, and
-- `none` when the model has no clear direction. A card in a direction that did not
-- pass the gate gets no row.

DROP TABLE IF EXISTS card_forecast;
DROP TABLE IF EXISTS forecast_backtest;
DROP TABLE IF EXISTS forecast_model;

CREATE TABLE forecast_model (
  model_version  TEXT PRIMARY KEY,
  created_at     TEXT NOT NULL,
  method         TEXT NOT NULL,
  horizon_days   INTEGER NOT NULL,
  features       TEXT NOT NULL,        -- JSON list of feature names, in model order
  coefficients   TEXT NOT NULL,        -- JSON: intercept, weights, means, scales, alpha, clip
  details        TEXT NOT NULL         -- JSON: target, split, snapshots, thresholds, gate, rules, counts
);

CREATE TABLE forecast_backtest (
  model_version  TEXT NOT NULL REFERENCES forecast_model(model_version) ON DELETE CASCADE,
  scope          TEXT NOT NULL CHECK (scope IN ('rise', 'sink')),
  period         TEXT NOT NULL,        -- 'all' or the snapshot date YYYY-MM-DD
  rows           INTEGER NOT NULL,     -- held-out cards called in this direction
  cards          INTEGER NOT NULL,
  hit_rate       REAL NOT NULL,        -- share of called cards that moved that way
  base_rate      REAL NOT NULL,        -- share of all held-out cards that moved that way
  lift_pp        REAL NOT NULL,        -- hit_rate minus base_rate, percentage points
  PRIMARY KEY (model_version, scope, period)
);

CREATE TABLE card_forecast (
  card_key          TEXT PRIMARY KEY REFERENCES card(card_key),
  model_version     TEXT NOT NULL REFERENCES forecast_model(model_version) ON DELETE CASCADE,
  asof              TEXT NOT NULL,      -- date of the price the prediction starts from
  price             REAL NOT NULL,      -- that price, USD
  probability_rise  REAL NOT NULL CHECK (probability_rise >= 0 AND probability_rise <= 1),
  direction         TEXT NOT NULL CHECK (direction IN ('rise', 'sink', 'none')),
  computed_at       TEXT NOT NULL
);
