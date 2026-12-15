-- Migration 028: buy_backtest — the out-of-sample test of the buy screen.
--
-- One derived table, replaced by services/workers/buy_backtest.py in one transaction.
-- The screen is tested at five quarterly snapshots: cards it would have called signals
-- are bought at the snapshot price and sold 90 days later at the last observed price,
-- after the sale fee and raw shipping. The baseline is every other liquid card in the
-- same price band. The table keeps the headline numbers beside the full details JSON
-- (folds, counts, gate rules and the reason the gate passed or failed), so the buy page
-- can show the evidence or the refusal without recomputing anything.
--
-- Nothing here is an observation of a price.

CREATE TABLE IF NOT EXISTS buy_backtest (
  test_version              TEXT PRIMARY KEY,
  created_at                TEXT NOT NULL,
  budget                    REAL NOT NULL,
  horizon_days              INTEGER NOT NULL,
  passed                    INTEGER NOT NULL CHECK (passed IN (0, 1)),
  signal_rows               INTEGER NOT NULL,
  baseline_rows             INTEGER NOT NULL,
  signal_mean_net_return    REAL,
  baseline_mean_net_return  REAL,
  edge_pct                  REAL,
  fold_wins                 INTEGER NOT NULL,
  periods                   INTEGER NOT NULL,
  details                   TEXT NOT NULL
);
