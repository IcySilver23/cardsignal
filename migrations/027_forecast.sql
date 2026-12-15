-- Migration 027: forecast_model, forecast_backtest and card_forecast — the rise-and-fall
-- model, the back-test that decides whether it may publish a number, and the per-card
-- predictions it is allowed to show.
--
-- All three are derived tables: services/workers/forecast.py replaces them in one
-- transaction, so a failed run leaves the previous ones intact. Nothing here is an
-- observation of a price.
--
-- forecast_model is one row per fitted model: which features it read, the coefficients
-- that apply them, the split it was tested under, and the rules of the gate. The JSON in
-- `coefficients` is enough to recompute any prediction the run made.
--
-- forecast_backtest is the out-of-sample evidence, one row per scope (`all`, `rise` or
-- `fall`) and per period ('all' or one snapshot date). The error is mean absolute error
-- in percentage points of the 90-day change. Both baselines sit beside the model on the
-- same rows: `zero_mae` predicts no change, `drift_mae` predicts the median change of the
-- training cards.
--
-- card_forecast holds a row only for a card whose predicted direction passed the gate on
-- cards the model had not seen. A card with no row gets no predicted number on its page.

CREATE TABLE IF NOT EXISTS forecast_model (
  model_version  TEXT PRIMARY KEY,
  created_at     TEXT NOT NULL,
  method         TEXT NOT NULL,
  horizon_days   INTEGER NOT NULL,
  features       TEXT NOT NULL,        -- JSON list of feature names, in model order
  coefficients   TEXT NOT NULL,        -- JSON: intercept, weights, means, scales, alpha
  details        TEXT NOT NULL         -- JSON: target, split, snapshots, gate, rules, counts
);

CREATE TABLE IF NOT EXISTS forecast_backtest (
  model_version  TEXT NOT NULL REFERENCES forecast_model(model_version) ON DELETE CASCADE,
  scope          TEXT NOT NULL CHECK (scope IN ('all', 'rise', 'fall')),
  period         TEXT NOT NULL,        -- 'all' or the snapshot date YYYY-MM-DD
  rows           INTEGER NOT NULL,
  cards          INTEGER NOT NULL,
  model_mae      REAL NOT NULL,        -- percentage points of the 90-day change
  zero_mae       REAL NOT NULL,        -- baseline: predict no change
  drift_mae      REAL NOT NULL,        -- baseline: predict the training cards' median change
  PRIMARY KEY (model_version, scope, period)
);

CREATE TABLE IF NOT EXISTS card_forecast (
  card_key              TEXT PRIMARY KEY REFERENCES card(card_key),
  model_version         TEXT NOT NULL REFERENCES forecast_model(model_version) ON DELETE CASCADE,
  asof                  TEXT NOT NULL,   -- date of the price the prediction starts from
  price                 REAL NOT NULL,   -- that price, USD
  predicted_change_pct  REAL NOT NULL,   -- expected change over the horizon, percent
  direction             TEXT NOT NULL CHECK (direction IN ('rise', 'fall')),
  computed_at           TEXT NOT NULL
);
