# AI Model Design

**Scope:** forecasting, features, validation, abstention, probability calibration, model governance, and the boundary between computed numbers and LLM narrative. Companion documents: `TECHNICAL_ANALYSIS_DESIGN.md` (descriptors), `GRADING_ENGINE_DESIGN.md` (graded economics), `DATABASE_SCHEMA.md` (tables), `SYSTEM_ARCHITECTURE.md` (§9 pipeline, §8 LLM boundary).

**Binding constraint:** the only price data available for free is **daily aggregate** price per marketplace product — TCGplayer via TCGCSV (archive from 2024-02-08), Cardmarket via official daily files. There are **no sold-transaction volumes**, **no graded price history** (only user CSV imports), and no intraday data. Every design choice below follows from that. Any component that would require volume, OHLC or graded prices is marked BLOCKED and is not shipped.

---

## 1. What is predicted

### 1.1 The target, and what it is not

| Candidate target | Verdict |
|---|---|
| Absolute price level at `t+h` | **Rejected as primary.** Levels are non-stationary (sets reprint, hype decays, prices reset), scale differs by four orders of magnitude across the universe, and a level model can look accurate simply by predicting today's price. |
| Log return over `h` | **Primary regression target.** Scale-free, pooled across cards, comparable to benchmarks. |
| Cross-sectional rank of `r_h` | **Primary decision target.** The product's job is "which few, not what number". Scanners, top-K lists and the opportunity score consume ranks. |
| Probability of a large move | **Secondary classifier.** Event base rate is low (§6.4), so this is evaluated as ranking, not accuracy. |
| Direction (up/down) | **Derived**, from calibrated quantiles, not a separate noisy model. |

`prediction.point_estimate` holds the *price* (for display), `prediction.expected_return` holds the modelled log return, and both come from the same predictive distribution so they cannot disagree.

### 1.2 Reference price and the staleness problem

The reference price for card `k` at `asof_date` is defined as:

```
p_ref(k, t) = last observation with observed_date <= t
              where is_estimate = 0
                and quality in ('verified','normal')
                and price_kind = 'aggregate_market'
              ordered by observed_date desc, then source priority
```

Source priority for USD: TCGCSV > user CSV sale > manual. For EUR: `cardmarket_files`. If a `sale` exists within the window it is used only for the actual-outcome evaluation, never blended into the reference series (a single sale is not a market).

Two consequences, both load-bearing:

1. **`staleness_days` is a feature, not an inconvenience.** A card last observed 40 days ago is genuinely less knowable, and the model is told so.
2. **Forward-filled days are labelled.** `daily_bar.is_interpolated = 1` marks fabricating continuity for charting. Training input never uses an interpolated day as an observation; the feature builder aggregates real observations only, and carries `days_since_last_obs` explicitly.

### 1.3 `asof_date` and look-ahead prevention

Rules, enforced in the feature builder and asserted in tests:

1. Every feature used for a prediction with `asof_date = T` is computed from rows with `observed_date <= T`.
2. The *label* uses the first real observation at or after `T + h`, subject to `label_max_lag_days` (default `max(h * 0.5, 14)`) — beyond that the sample is dropped, not imputed to a far-future price.
3. No feature may reference the index value at a date later than `T`, including "market beta", which is computed on a trailing window that ends at `T`.
4. Card-level aggregates (e.g. set median return) use only constituents with data at `T`.
5. Any card whose *first* observation is after `T - 30 days` is excluded from training, not from scoring — otherwise the model learns from cards that only exist because they later became popular.

The journal table already forbids edits (`prediction` append-only trigger). The remaining risk is the *builder* leaking, which is why rules 1–5 are test fixtures: `tests/ml/test_no_lookahead.py` builds a feature row twice, once with the future partition masked, and asserts equality.

### 1.4 Horizons

`h ∈ {7, 30, 90, 180, 365}` days, matching `prediction.horizon_days`. Aggregate daily data means the useful signal decays fast; 180- and 365-day forecasts are shipped but are explicitly labelled "low-information" in the UI whenever confidence < 0.35 (§7). There is no interval estimate in v1 shorter than 7 days, because daily aggregates cannot support it honestly.

---

## 2. Data sufficiency gates (abstention)

Abstention is a first-class, persisted outcome: `prediction.abstained = 1` with `abstain_reason`. The gate runs **before** any model, and a card that fails it never reaches a model — this prevents "the model produced something, so we showed it".

### 2.1 Monthly-observation equivalents

Daily aggregates exist for most liquid cards, but thin cards have gaps. Depth is measured in **monthly-observation equivalents** (`moe`): the number of distinct calendar months in the trailing 24 months with ≥1 real observation.

| Horizon | Min months observed (`moe`) | Min total observations | Max `staleness_days` at `asof` | Min distinct months with ≥2 obs |
|---|---|---|---|---|
| 7 | 6 | 25 | 14 | 3 |
| 30 | 9 | 45 | 21 | 5 |
| 90 | 12 | 80 | 30 | 8 |
| 180 | 15 | 120 | 45 | 10 |
| 365 | 18 | 180 | 60 | 14 |

These thresholds are a **starting hypothesis**, stored in `config/models.yaml` (`gates:` section) and revised only with a backtest showing the change improves out-of-sample ranking. They are not tuned per card.

### 2.2 Hard gates (any one triggers abstention)

| Gate | Condition | Reason code |
|---|---|---|
| Depth | `moe` or observation count below §2.1 | `INSUFFICIENT_OBS` |
| Recency | `staleness_days > horizon-specific ceiling` | `STALE_SERIES` |
| Identity | `market_product.mapping_confidence < 0.8` for the only product | `LOW_CONFIDENCE_MAPPING` |
| Ambiguity | two or more candidate products with disputing price levels (>35% spread) | `VARIANT_AMBIGUOUS` |
| Discontinuity | a >60% single-observation jump with no matching move in ≥2 comparable cards | `PRICE_DISCONTINUITY` |
| Newness | set `release_date` within 60 days of `asof` | `NEWLY_RELEASED` |
| Single source | only one product and no cross-source corroboration, and its series is <90 days | `SINGLE_SOURCE_THIN` |
| Zero information | trailing 90-day price variance below the marketplace's own reporting granularity | `DEGENERATE_SERIES` |
| Post-event | a reprint/discontinuation catalyst inside the horizon, unresolved | `PENDING_CATALYST` |

`PRICE_DISCONTINUITY` is deliberately conservative: a genuine 60% move on a hyped card is exactly what the product exists to find, so it must be corroborated by comparables before being trusted, and quarantined (`price_observation.quality='suspect'` with `quality_reason`) rather than discarded.

### 2.3 What abstention looks like downstream

- `score_snapshot.recommendation = 'insufficient_data'` — never a fabricated `potential_buy`.
- The card page shows *which* gate failed and what would unblock it ("needs 12 months of observations; currently 7").
- Scanners exclude abstained cards by default and expose an explicit toggle to include them with a warning badge.
- Collection intelligence may still say "this card has too little history to value; last known price $X as of Y", which is useful and honest.

---

## 3. Feature set

Grouped as they appear in `feature_snapshot.features` (JSON, with `feature_set_version`). `AVAIL` = computable today from the free stack. `BLOCKED` = requires data we do not have; listed so the gap is explicit rather than quietly omitted. Illustrative counts, not a promise of exact totals.

### 3.1 Price dynamics (AVAIL)

| Feature | Definition |
|---|---|
| `ret_7`, `ret_30`, `ret_90`, `ret_180` | log change in `p_ref` over the window, `null` if `p_ref` at start is missing |
| `ret_excess_index_30/90` | card return minus the relevant market index return (§3.9) |
| `ret_excess_set_30/90` | minus same-set median return |
| `vol_30`, `vol_90` | stdev of daily log returns on observation days only |
| `max_drawdown_180`, `max_runup_180` | on the observed series |
| `dist_from_high_180`, `dist_from_low_180` | ratio vs trailing max/min |
| `ma_ratio_7_30`, `ma_ratio_30_90` | ratio of observation-weighted moving averages (see TA doc) |
| `trend_slope_90` | OLS slope on log price vs day index, per 30 days |
| `trend_r2_90` | goodness of fit — a trend that explains nothing is not a trend |
| `drawdown_recovery_flag` | 1 if recovered >50% of a >30% drawdown within 60 days |

### 3.2 Liquidity and staleness (AVAIL)

| Feature | Definition |
|---|---|
| `n_obs_90`, `n_obs_365` | real observations, interpolated days excluded |
| `days_since_last_obs` | staleness at `asof` |
| `median_gap_days_180` | median spacing between observations |
| `p90_gap_days_180` | tail spacing — the "how stuck am I" measure |
| `obs_density_change` | `n_obs_30` vs trailing 90-day mean, a demand proxy that is *not* volume |
| `cross_source_spread` | |TCGCSV price − Cardmarket price in USD| / mean, when both exist |
| `price_dispersion_30` | stdev of observed prices in the window / median (condition noise proxy) |
| `liquidity_score` | composite of the above, 0–100, computed in `packages/ml` and displayed as-is |

### 3.3 Supply proxies (partial)

| Feature | Status | Note |
|---|---|---|
| `listing_count` trend (TCGplayer-style counts if present in a feed) | **BLOCKED** for TCGCSV | TCGCSV gives prices, not counts |
| `lowest_ask_over_market` | AVAIL where a source provides both `aggregate_low` and `aggregate_market` (Cardmarket `low` vs `trend`) | |
| `ask_depth_proxy` | partial: from `aggregate_low/aggregate_market` ratio, not true depth | |
| `pop_growth_30/90` | **BLOCKED now, AVAIL later** — requires our own `pop_snapshot` series; usable after ~90 days of snapshots | growth, not level |
| `pop_total` | AVAIL (PSA spec population snapshot) | level, static-ish |
| `new_listing_velocity` | **BLOCKED** | needs listing-level deltas we cannot observe |

### 3.4 Graded economics (mostly BLOCKED)

| Feature | Status |
|---|---|
| `graded_price_psa10`, `graded_price_psa9` | **BLOCKED** until a source or user CSV provides them |
| `raw_to_graded_premium` | **BLOCKED** (depends on the above) |
| `grading_roi_expected` | **BLOCKED** — the grading engine refuses to compute without graded values (§GRADING_ENGINE_DESIGN) |
| `pop_gem_rate` | AVAIL but **intentionally excluded as a feature** — selected-sample statistic, and the spec forbids using it as a raw-card prior |
| `set_pop_density` | AVAIL: total pop for the set / total printed cards, an aggregate scarcity descriptor |

### 3.5 Catalogue fundamentals (AVAIL)

| Feature | Definition |
|---|---|
| `set_age_days` | `asof − card_set.release_date` |
| `set_printed_total`, `set_total` | print-run scale |
| `is_secret_rare` | `local_id` above `printed_total` |
| `rarity_ordinal` | mapped rarity rank (common→special illustration rare), documented mapping table |
| `illustrator_card_count` | number of cards by this illustrator in the catalogue |
| `illustrator_avg_ret_90` | mean 90-day return across that illustrator's cards with data (an illustrator "artist effect", the closest analogue to the fine-art literature's dominant feature) |
| `pokemon_card_count`, `pokemon_avg_ret_90` | same, by `national_pokedex_numbers` |
| `variant_scarcity` | variant class prior (1st edition holo ≫ reverse holo) |
| `lang_is_ja` | language premium indicator (JA sets often lead EN) |
| `promo_flag`, `stamp_present` | promo/stamped cards behave differently |
| `regulation_legal` | standard/expanded legality at `asof` (rotations are catalysts) |

### 3.6 Social (AVAIL where YouTube coverage exists; sparse)

| Feature | Definition |
|---|---|
| `mention_count_7/30`, `mention_growth_30` | distinct `social_item`s with a `card_key` match, `is_repost = 0` |
| `creator_count_30` | distinct creators — independence matters more than raw volume |
| `credible_creator_count_30` | creators with `sample_size_tier in ('moderate','large')` and `excess_vs_market > 0` |
| `stance_balance_30` | (buy+grade − sell+avoid) / total, from `social_mention.stance` |
| `sentiment_mean_30`, `sentiment_dispersion` | from `social_mention.sentiment` |
| `mention_history_depth_days` | how long we have been observing — displayed with every social score |
| `social_attention_lead` | correlation of mention growth with price change *lagged forward* in the validation window; if it is contemporaneous only, it is not a leading indicator and the signal is down-weighted |

`social_attention_lead` is the honest brake on this whole component: a mention spike that coincides with a price spike tells us nothing about the future. Computed as the mean of `corr(mention_growth_t, ret_{t+30})` across the evaluation universe, persisted in `backtest_run.notes`, and used to scale the social component's weight (documented in `SOCIAL_INTELLIGENCE_DESIGN.md`).

### 3.7 Catalysts (AVAIL, sparse)

`catalyst_within_h`, `catalyst_direction_strength`, `days_to_nearest_confirmed_catalyst`, `reprint_risk_flag` (any `kind='reprint'` linked to the card's set, resolved or not).

### 3.8 Cross-sectional comparables (AVAIL — the highest-value group)

| Feature | Definition |
|---|---|
| `set_median_ret_30/90` | median across same-set cards with data (robust to one card's spike) |
| `pokemon_median_ret_30/90` | same Pokémon, other sets |
| `illustrator_median_ret_90` | same illustrator |
| `rarity_bucket_median_ret_90` | same rarity class, all sets |
| `era_bucket_median_ret_90` | vintage / mid / modern / current cohorts |
| `price_decile_median_ret_30` | same price band — cheap cards move differently |
| `peer_relative_valuation` | card's `p_ref` vs median of its 5 nearest comparable cards by (set, rarity, price band), log ratio |
| `peer_dispersion` | spread of that peer group — high dispersion means the "fair value" anchor is weak |

`peer_relative_valuation` is the mechanism behind the "undervalued" and "comparable cards" scanners. Its weakness is that peers can be uniformly mispriced; the docstring in code says so, and the UI shows the peer set.

### 3.9 Market and index context (AVAIL)

`index_beta_90` (regression of card returns on the relevant index, trailing window ending at `asof`), `index_ret_30/90`, `index_volatility_30`, `index_coverage_pct` (how much of the universe the index actually represents — a low-coverage index is a weak benchmark).

Volumes, true order-book depth, seller concentration and authenticated-sale flags are **not available and not proxied**.

---

## 4. Model tiers

The literature makes the ordering unusually clear, so the tiers are ordered by expected value, not by sophistication.

### 4.1 Tier 0 — baselines (always computed, always shown)

| Model | Definition | Purpose |
|---|---|---|
`naive` | `p_{t+h} = p_t` | The benchmark every model must beat. If nothing beats it, the honest answer is "no signal". |
`drift` | naive plus mean log return of the observed series | Catches slow trends |
`seasonal_naive` | same-month last year, only where ≥18 months exist | Explains set-anniversary effects cheaply |
`ets` | `statsforecast` AutoETS / `statsmodels` ETS | Classical, fast, robust on short series |
`market_index` | `p_t * (1 + index_return)` | "You would have done as well buying the market" |
`set_median` | `p_t * (1 + set_median_ret)` | "You would have done as well buying the set" |

Tier 0 forecasts are persisted as ordinary `prediction` rows with their own `model_version`, so the journal holds the yardstick beside every clever model. The UI shows them on the forecast tab by default, not hidden behind a toggle.

### 4.2 Tier 1 — pooled quantile GBM (primary production model)

`lightgbm` with `objective='quantile'` at `alpha ∈ {0.1, 0.5, 0.9}`, trained **pooled across all cards** (one model, many series), on the §3 features, with card-level identifiers used only as categorical encodings of era/rarity/variant — never as high-cardinality free-text or `card_key` itself (which would let the model memorise a card instead of generalising).

Why pooled rather than per-card: the collectibles literature is consistent that the signal is **cross-sectional and hedonic**, not in each series' own autocorrelation. Fine-art work finds artist identity and prior transactions dominate, with deep sequence models the worst-performing family; trading-card work found "surprisingly accurate" SVR results traceable to cheap near-constant-price cards, and MTG trend classification at 61%/52% — failing to beat the baseline for rares. A per-card ARIMA over 40–200 points with 20% gaps is exactly the setting those papers describe as unpromising.

Configuration notes:

- Quantile models trained separately per horizon (monotonicity across alphas is not guaranteed by LightGBM, so after prediction we **sort each card's three quantiles** and record `quantile_crossings_fixed` in `evidence`).
- `objective='regression_l1'` median and `regression_l2` mean variants run as diagnostics, not champions.
- After the GBM, **conformal recalibration** via `mlforecast`/`MAPIE` on the most recent calibration window (see §5.4). Raw GBM quantiles are typically too narrow on pooled, heterogeneous data.
- CatBoost `Quantile` and XGBoost `reg:quantileerror` are evaluated as alternates on identical folds; the winner is chosen by pinball loss, not by preference.

### 4.3 Tier 2 — time-series foundation models (ensemble member only)

| Model | Role | Licensing / cost |
|---|---|---|
`chronos-bolt-small` (48M) | default zero-shot member | Apache-2.0, CPU-viable, ~1 GB VRAM at base |
`chronos-bolt-base` (205M) | when VRAM is free | Apache-2.0 |
`chronos-2` (120M) | covariate-aware, experimental | Apache-2.0 |
`TimesFM 2.5` (200M) | alternate member | Apache-2.0; 2.0 (500M) needs ≥8 GB VRAM |
`Moirai` | **excluded** | CC-BY-NC-4.0 weights — non-commercial, disqualified for a product |
`TimesFM 3.0` | **excluded** | non-commercial licence |
`Lag-Llama` | **excluded** | stale, superseded, no benefit here |

Constraints that make this a *member* and not a champion:

1. TimesFM's quantile heads are **documented as uncalibrated**, and it requires contiguous context (NaN-filled by interpolation) — which is precisely the wrong assumption for a series with 30-day gaps. Its intervals cannot be trusted as-is; they would need our own conformal layer, at which point it is no longer "zero-shot".
2. Zero-shot TSFMs are strongest at short horizons on dense, stationary series and weakest on lumpy, high-entropy domains (benchmark evidence: GIFT-Eval shows patch/ARIMA-style baselines competitive on CRPS, with foundation models losing on Web/CloudOps/Transport-style data). Collectibles look like the losing case.
3. Licensing: the two models with the best reputation on long horizons are non-commercial. This is a hard constraint, not a preference.

**Combination rule:** Tier 2 enters only as a *median-of-members* with a capped weight (`w_tsfm ≤ 0.25` of the ensemble), and only when its disagreement with Tier 1 is below a threshold. If they disagree strongly, the ensemble **widens the interval** rather than picking a winner — disagreement is information about uncertainty.

### 4.4 What is deliberately not built in v1

| Model | Why not |
|---|---|
LSTM / GRU | No evidence of benefit on 40–400-point irregular series with 20% gaps; high variance, poor calibration, and the fine-art literature places deep sequence models last. Revisit only if a pooled GBM plateaus *and* a backtest over ≥12 rolling folds shows a real pinball improvement. |
Temporal Fusion Transformer | Same, plus a 16 GB RAM desktop cannot train it comfortably alongside everything else; its covariate handling is attractive but unproven here. |
Full ARIMA per card at scale | 60k cards × seasonal ARIMA is slow, and per-series fits on thin data overfit. `statsforecast` AutoARIMA stays as a **sample-based** benchmark on the top 500 liquid cards, not a production model. |
Reinforcement learning / "AI trading agent" | No reliable simulator, no transaction-level fills, guaranteed overfitting. Paper trading (§SYSTEM_ARCHITECTURE §7) is a *scoring* exercise, not an RL environment. |
Graph neural nets on "card similarity" | Feature engineering (`peer_relative_valuation`, illustrator/Pokémon medians) captures the same structure with far less machinery and is inspectable. |

### 4.5 Honest expectation

With daily aggregates and no volume, the realistic outcome is **MASE ≈ 1.0 against naive** on 30–90 day horizons for most cards, with modest but real gains in *ranking* (top-decile lift) rather than in point accuracy. It is entirely possible that the finished system's correct verdict on many cards is "the market index baseline is as good as anything we have". That is a finding to publish in `PROGRESS.md`, not a failure to hide. Any claim stronger than the backtest supports is a violation of the specification's rules 4 and 5.

---

## 5. Walk-forward protocol

### 5.1 Scheme

Rolling-origin (walk-forward), never random K-fold. Random folds would train on 2025 and test on 2024, which is the classic leakage that makes collectibles models look excellent in notebooks and useless live.

```
for each origin T in origins (monthly, first of month):
    train  = observations with observed_date <= T - gap
    test   = labels resolving in (T, T + h]
    gap    = h  days   # equal to the horizon
```

The **gap equal to the horizon** is essential and easy to get wrong: without it, a label resolving at `T + 30` overlaps training rows observed at `T + 20`, so the model has already seen the outcome. `backtest_run.split_scheme` records `gap_days` explicitly, and the evaluator refuses a run where `gap_days < horizon_days`.

- Minimum training window: 18 months for 30/90-day horizons, 24 months for 180/365.
- Origins: monthly, minimum 12 origins before a model may be promoted; 6 origins is enough for a diagnostic run marked `notes: 'diagnostic, not promotable'`.
- Universe: all cards passing §2 gates at each origin (so the universe changes over time — that is realistic and must not be filtered to survivors, see §11).
- Refit cadence per fold: weekly for GBM (cheap), each origin for ETS/ARIMA.

### 5.2 Leakage traps specific to this dataset

| Trap | Mitigation |
|---|---|
| Forward-filled staleness features | `days_since_last_obs` computed from observations only; interpolated bars excluded from the feature builder by a `WHERE is_interpolated = 0` invariant with a test |
| Nearest-neighbour/peer features computed on the full panel | Peer medians recomputed per origin on data `<= T`; a test asserts the peer set contains no post-`T` row |
| Index contamination | Index constituents and weights frozen at `T`; a card added to an index *because* it rose cannot influence the historical index value |
| Survivorship in the universe | Universe is every card that existed at `T` and passed gates, including cards that later collapsed or stopped trading. Cards with zero observations after `T` count as data-insufficient in evaluation, not as removed |
| Label from a far-future observation | `label_max_lag_days` rule (§1.3) |
| Hyperparameter tuning on the test window | Hyperparameters chosen on an inner validation split inside the training window; the outer test window is touched once per configuration |
| Multiple comparisons | All model/hyperparameter comparisons recorded in `backtest_run`; the promotion gate (§9) uses a pre-registered metric and margin, so "try 40 configs and pick the best" cannot masquerade as progress |

### 5.3 Embargo reasoning

The gap is not just about overlap: adjacent origins share most of their training data, so fold errors are strongly autocorrelated. Two consequences:

1. Significance is assessed with a **block bootstrap** over contiguous time blocks (or a Diebold-Mariano-style test with autocorrelation-robust variance), never by treating folds as independent samples.
2. When a candidate beats the incumbent by a small margin, the correct conclusion is "no demonstrated difference", and the incumbent stays. This is deliberate conservatism.

### 5.4 Conformal recalibration

For Tier 1, residuals from the most recent `calibration_window` (default 180 days, per horizon) produce the interval adjustment via `mlforecast` conformal or `MAPIE`. Notes:

- Conformal validity assumes exchangeability; financial and collectible series violate it. MAPIE 1.6's exchangeability tests are run and the result is stored in `backtest_run.notes`. If the test rejects, the intervals are **widened by a documented safety factor** and `prediction.confidence` is capped at 0.55, with `evidence.interval_note` explaining why.
- Coverage is reported (80% and 95%) as `backtest_run.coverage_80/95`, and the UI shows realised coverage next to the nominal level. An interval that claims 80% and delivers 61% is a bug and is displayed as one.

---

## 6. Metrics, calibration and ranking

### 6.1 Point accuracy

| Metric | Use |
|---|---|
MASE | primary scale-free point accuracy. Compare to naive (MASE 1.0). Values >1 on multi-step are possible even for useful models — read it relatively, never as "worse than useless". |
RMSE / MAPE | diagnostics only; MAPE is unusable when a card's price is near zero, so it is suppressed below $1 |
Pinball loss at 0.1/0.5/0.9 | primary distributional metric for quantile models |
CRPS | full-distribution score; the mean of pinball across quantiles is the practical estimator |

### 6.2 Probabilistic calibration

- **Coverage:** realised share of outcomes inside the 80% and 95% intervals. Persisted; shown in the UI.
- **Reliability slope:** regress `P(up)` on realised outcomes; a slope near 1 with intercept near 0 indicates calibration. Plot as a reliability curve.
- **Brier score** for `prob_up` and `prob_significant_up`, plus its decomposition (reliability / resolution) where sample size allows.
- **Conditional** calibration is checked in buckets (by liquidity, by price band, by confidence tier). Pooled calibration can hide a systematically overconfident top decile, which is the only decile that matters.

### 6.3 Directional accuracy is not the goal

Directional accuracy near 50% is expected and is not evidence of failure — most cards most of the time don't move enough to be worth trading after fees. It is reported, but never used to promote a model on its own.

### 6.4 Ranking evaluation (the metric that actually matters)

Base rate of a "significant move" (defined per horizon as a return in the top decile of the cross-section, i.e. roughly 10%, or a fixed threshold like +25%/90d) is low; literature reports **1–2% "soaring price" events per period** with severe class imbalance. At those rates, accuracy is meaningless and precision is dominated by the base rate.

Therefore the system is evaluated and promoted on:

| Metric | Definition |
|---|---|
`precision@K` | share of the top-K ranked cards by `prob_significant_up` that realised a significant move |
`lift@K` | `precision@K / base_rate` |
`mean_return_top_decile` | after modelled fees and slippage, versus the universe mean |
`decile monotonicity` | whether realised mean return increases across predicted deciles (a flat or jumbled decile plot means the ranking is noise) |
`capture_rate` | share of all significant moves that appeared in the top decile (recall, reported but not optimised — it fights precision) |
`rank_correlation` | Spearman between predicted `expected_return` and realised return, per origin |

A ranking that puts the 30 true movers at positions 500–530 of 40,000 is worthless in practice; `precision@K` with `K ∈ {25, 100, 500}` reflects what a user can actually act on.

### 6.5 Simulated return (with costs)

`backtest_run.avg_simulated_return` and `after_costs_return` model: buy at `aggregate_market × (1 + spread_buy)`, sell at `aggregate_market × (1 − spread_sell − fee)`, with `fee = 0.1325` (eBay trading-card rate) and `spread` from the observed `aggregate_low / aggregate_market` ratio, floored at 3%. Holding period = horizon. No leverage, no shorting. Fill probability is not assumed to be 1 — see `paper_trade.fill_probability` in the schema and the paper-trading rules.

---

## 7. The confidence function

`prediction.confidence` is deterministic, documented, and never produced by a model or an LLM. It answers: *how much should the reader trust this specific number?* It is distinct from `score_snapshot.risk` (how much can go wrong) and `data_quality` (how good the inputs are).

### 7.1 Components

Each component returns 0–1.

```
def obs_depth_score(n_obs, moe, h):
    # saturates at 1.0 once comfortably above the gate
    need_obs = GATE[h].min_obs
    need_moe = GATE[h].min_moe
    a = min(1.0, n_obs / (2.0 * need_obs))      # 2x gate => full marks
    b = min(1.0, moe  / (1.5 * need_moe))
    return 0.5 * a + 0.5 * b

def freshness_score(staleness_days, h):
    ceiling = GATE[h].max_staleness
    if staleness_days <= 0: return 1.0
    if staleness_days >= ceiling: return 0.0
    return 1.0 - (staleness_days / ceiling)

def source_agreement_score(n_sources, cross_source_spread):
    s = 1.0 if n_sources >= 2 else 0.55      # single source caps confidence
    if cross_source_spread is None: return s * 0.9
    # 0% spread => 1.0, 35% spread => 0.0 (beyond that it is a different product)
    penalty = max(0.0, 1.0 - (cross_source_spread / 0.35))
    return s * (0.6 + 0.4 * penalty)

def interval_shape_score(p10, p50, p90, h):
    if p50 <= 0: return 0.0
    rel_width = (p90 - p10) / p50
    # calibrated bands: <=0.25 tight, >=1.5 useless
    return max(0.0, min(1.0, 1.0 - (rel_width - 0.25) / 1.25))

def model_agreement_score(point_estimates_by_family):
    if len(point_estimates_by_family) < 2: return 0.6   # cannot measure agreement
    vals = [v for v in point_estimates_by_family.values() if v]
    if len(vals) < 2: return 0.6
    med = median(vals)
    if med <= 0: return 0.0
    mad = median([abs(v - med) for v in vals]) / med
    return max(0.0, min(1.0, 1.0 - mad / 0.30))
```

### 7.2 Composition

```
conf = clip01(
      0.40 * obs_depth_score
    + 0.20 * freshness_score
    + 0.15 * source_agreement_score
    + 0.15 * interval_shape_score
    + 0.10 * model_agreement_score
)

# multiplicative penalties, each documented and logged in evidence
conf *= mapping_penalty          # 1.0 if mapping_confidence >= 0.9, else 0.85 + 0.15*(mc-0.8)/0.1
conf *= dispersion_penalty       # 1.0 if price_dispersion_30 < 0.15, else down to 0.7
conf *= (1.0 - 0.35 * catalyst_uncertainty)   # pending reprint/rumor inside horizon
conf = min(conf, 0.90)           # never claim certainty; 1.0 is unreachable by design
```

Depth dominates (40%) because it is the binding constraint in this asset class. The 0.90 cap is deliberate: even a perfect-looking card has marketplace, timing and liquidity risk that the model cannot see.

### 7.3 Display bands

| `confidence` | Band | UI treatment |
|---|---|---|
| ≥ 0.75 | High | Forecast shown plainly with intervals |
| 0.55–0.75 | Moderate | Shown with "model expectations, not a price" note |
| 0.35–0.55 | Low | Shaded; scanners down-rank; "low-information" chip |
| < 0.35 | Weak | Value displayed only in the model-performance view; excluded from opportunity scoring; scanners exclude |

### 7.4 `data_quality` (0–100), separate scale

```
dq = 100
   - 30 * (1 - mapping_confidence)
   - 20 * min(1, staleness_days / GATE[h].max_staleness)
   - 15 * (1 if n_sources < 2 else 0)
   - 15 * min(1, median_gap_days_180 / 45)
   - 10 * (1 if any quarantined observation in window else 0)
   - 10 * (1 - min(1, moe / GATE[h].min_moe))
```

Shown on the card page as "Data quality 62/100 — thin history, single source". A reader can therefore distinguish "the model is unsure" from "the data is poor", which are different problems with different remedies.

---

## 8. Probabilities

### 8.1 Derivation

From the calibrated predictive distribution for horizon `h`, with `p_ref` as the reference price:

```
prob_up            = P(p_{t+h} > p_ref)              # from the empirical predictive CDF
prob_significant_up = P(p_{t+h} > p_ref * (1 + tau_h))
prob_down          = P(p_{t+h} < p_ref * (1 - tau_h))
```

`tau_h` per horizon (starting values, stored with the model version): 7d 0.08, 30d 0.15, 90d 0.25, 180d 0.35, 365d 0.50. "Significant" is defined to clear round-trip costs, not to sound impressive.

Concrete estimator: the predictive distribution is the conformal-recalibrated quantile set expanded to a piecewise-linear CDF over the grid `{p10, p25, p50, p75, p90}` (p25/p75 produced by the same GBM at those alphas). Probabilities are integrals over that CDF, computed in `packages/ml/probabilities.py` and persisted — never recomputed in the UI.

**Reproducibility:** `prediction` stores `p10/p50/p90` as columns; the full five-point grid, the conformal offsets, `tau_h` and the isotonic knots used are stored in `prediction.evidence` (JSON). Given a prediction row alone, `probabilities.py::recompute(row)` must reproduce `prob_up`, `prob_significant_up` and `prob_down` to 1e-9 — asserted by `tests/ml/test_probability_reproducibility.py`. Without that, a scored prediction in the journal could not be audited later, which would defeat the point of preserving it.

### 8.2 Calibration is mandatory before display

1. Raw model probabilities are **not** shown. The API serves `prob_*` only from a model version whose `backtest_run.brier` and calibration slope are within tolerance (slope 0.75–1.25, intercept |·| < 0.10).
2. If the champion fails calibration, the served probabilities come from an **isotonic regression** fitted on the calibration window and stored as part of that model's artifact. If that still fails, `prob_*` is `null` and the UI shows "probability not available for this horizon" — the honest option.
3. Reliability curves for every champion are published under `/models/{id}/metrics`, so the user can see whether `0.7` has historically meant `0.7`.

### 8.3 What the numbers may not be called

- `prob_up = 0.72` is not "72% chance you make money". It ignores fees, spread, and the difference between the aggregate price and a realisable exit. The UI renders it as "chance the market aggregate is higher in 30 days", with fees shown separately in the expected-return line.
- `opportunity = 90` is not a probability and is never rendered near a percentage sign.

---

## 9. Model registry and promotion

### 9.1 States

`candidate → champion → retired` (`failed` for a model that never qualified). One champion per (family, horizon) pair; baselines are permanently "champion of their own family" so they are never retired.

### 9.2 Promotion gate (pre-registered)

A candidate replaces the incumbent for horizon `h` only if **all** hold on the same rolling-origin folds:

1. Primary metric improvement: `pinball_50` (or `crps` where intervals exist) improves by **≥ 5% relative**, and
2. `precision@100` does not degrade by more than 2% relative, and
3. `coverage_80` lands in [0.70, 0.90], and
4. the improvement holds on **≥ 2 of 3 contiguous time blocks** (not driven by one regime), and
5. the block-bootstrap 90% interval on the improvement excludes zero.

Failing (1) or (4) with a positive point estimate is the normal case and is recorded as `promotion_reason: 'insufficient improvement'`. The incumbent stays. This is the mechanism that prevents churn from noise.

### 9.3 Artifacts and rollback

- Artifact at `data/models/{model_version_id}/` with `params.json`, feature-set hash, training window, and a checksum; `model_version.artifact_path` points at it.
- Promotion writes `status='champion'`, `promoted_at`, `promotion_reason` (the gate numbers). Retirement of the previous champion writes `retired_at`.
- Rollback is a pointer change plus a new `promotion_reason` recording the reason; **predictions made under the old champion are untouched** (append-only journal) so the rollback itself is auditable.

### 9.4 Retraining triggers

| Trigger | Action |
|---|---|
| 7 days elapsed | scheduled refit (Tier 1) |
| ≥ 10% new observations in the training universe | refit |
| Rolling 90-day realised pinball degrades >20% vs the training-window value | alert + candidate retrain, champion unchanged until it passes §9.2 |
| Feature-set version bump | full re-backtest of champion and candidate on identical folds |
| Source loss (a feed dies) | champion marked `degraded` in `evidence`, confidence capped at 0.5, UI shows the affected component as unavailable |

No model is ever retrained *and* promoted automatically in the same run. Training is automatic; promotion requires the gate.

---

## 10. The LLM boundary, in practice

### 10.1 What the analyst may call

Read-only tools, each returning a typed envelope of rows plus provenance. The LLM selects tools and arguments; it never sees SQL and never writes.

| Tool | Input | Returns |
|---|---|---|
`search_cards` | query, filters | card keys, names, sets, latest price + staleness |
`get_price_series` | card_key, range | observations + `is_interpolated` flags + source |
`get_technical` | card_key, indicators | precomputed descriptor values + availability |
`run_scanner` | scanner_id, filters | ranked rows with score components |
`get_forecast` | card_key, horizon | persisted `prediction` row incl. intervals, confidence, abstain reason |
`get_scores` | card_key | latest `score_snapshot` incl. weights applied and correlations flagged |
`get_social` | card_key, window | mention/creator aggregates + depth of history |
`get_creators` | filters | scorecards incl. `shrunk_accuracy`, CI, sample tier |
`get_news_catalysts` | card_key or set | news items with URLs, catalyst confidence |
`get_grading_economics` | card_key, assumptions | persisted `grading_estimate` incl. break-even and scenarios |
`get_portfolio` | filters | positions, cost basis, unrealised/realised, per-item grading flags |
`get_model_metrics` | model_version | stored backtest metrics only |

### 10.2 The numeric validator

`services/api/analyst/validators.py`:

1. Extract every numeric token from the generated narrative (currency, percent, ratios, dates-as-numbers).
2. Build the set of numbers present in the tool-result payload, plus a small allow-list of derived-safe forms (e.g. a rounded version of a returned value, a sum of two returned values where the sum is itself returned).
3. Any narrative number not matched within tolerance (relative 0.5% or the payload's stated precision) is a **violation**: the response is rejected and regenerated with the offending sentence removed. After one failed retry the analyst returns the tool results and "I could not produce a verified summary".

Additionally: a claim with no `citation` (tool call id or source URL) is rejected; an answer with zero tool calls that contains a price or a probability is rejected outright.

### 10.3 Worked example

```
User: "Which cards under $20 have strong growth potential?"

orchestrator → run_scanner(scanner_id="early_breakout",
                           filters={price_max: 20, confidence_min: 0.55,
                                    liquidity_min: 40, horizon: 90})
            → returns 40 rows (already sorted, each with opportunity, confidence,
              data_quality, components_available, reasons[], evidence[])

orchestrator → get_forecast(card_key="en:sv03.5:001:holofoil", horizon=90)
            → returns point_estimate 14.20, p10 11.10, p90 18.60,
              prob_up 0.61, confidence 0.58, abstained=0,
              evidence{n_obs: 214, staleness_days: 1, sources: ["tcgcsv","cardmarket"]}

Answer (generated, then validated):
  "Three cards pass your filters. en:sv03.5:001:holofoil ranks first
   (opportunity 74, confidence 0.58). The 90-day distribution is $11.10–$18.60
   with a median of $14.20 against a current $13.05, so the model's probability
   of a higher aggregate in 90 days is 0.61. Confidence is moderate: 214
   observations, one day stale, two sources agreeing. Contradicting evidence:
   the set's median 90-day return is -2% and social attention has not moved.
   [citations: scanner run 8812, prediction 559103]"
```

Every number in that answer appears in a tool payload. "Three cards pass" is itself a returned count. The contradiction sentence is mandatory (§4 of the spec) and is drawn from the scanner row's `contradicting_evidence`, not invented.

---

## 11. Failure modes

| # | Failure | Why it happens here | Detection signal |
|---|---|---|---|
1 | **Survivorship in the card universe** | Catalogs are built from cards people still care about; dead promos and rotated cards vanish from feeds | Universe count per `asof` vs `card` table; if the gap widens, cards are disappearing. Compare backtest universe to `card` rows created before `T` |
2 | **Reprint shock** | A reprint collapses a card's price with no warning in the series | `reprint_risk_flag`; post-hoc residual clustering on sets with a `catalyst.kind='reprint'`; monitor share of top-decile picks from sets <18 months old |
3 | **Index contamination by illiquid cards** | A market index includes cards observed twice a year; one stale print looks like a market move | `market_index_value.coverage_pct`; flag any date where a single constituent contributes >5% of index change |
4 | **Stale-price illusion** | Aggregate price lags reality; a card already 40% down still shows the old number | `staleness_days` distribution per scanner run; divergence between `aggregate_market` and `aggregate_low`; fill-probability haircuts in paper trading |
5 | **Feature drift** | Social coverage expands, so `mention_count` means something different in month 12 than month 1 | Population stability index per feature per month; `mention_history_depth_days` gating of social features |
6 | **Regime change** | A boom (new set hype) or bust invalidates every learned coefficient | Rolling 90-day pinball degradation; `index_ret_30` beyond the training distribution; calibration slope drifting |
7 | **Overfit to a handful of liquid cards** | The top 200 cards dominate the training sample by observation count | Sample-weight cap per card (e.g. sqrt of observation count); report metrics on a liquid-only and a balanced sample separately |
8 | **Confusing correlation with causation in social** | Mentions and price move together because both respond to a third factor | `social_attention_lead` near zero ⇒ social weight scaled down automatically |
9 | **Selection bias from graded populations** | Pop data describes submitted cards, not raw ones | Hard-coded refusal to use gem rate as a prior; `graded_*` features BLOCKED until real graded prices exist |
10 | **Silent data-quality drift** | A source starts returning rounded, cached or scaled values | Per-source distribution checks (`data_quality_issue.kind='bad_scale'`), cross-source spread trend, ingestion `rows_rejected` rate |

Each signal is wired to an entry in `data_quality_issue` or `backtest_run.notes` and surfaced in `/system/data-quality`. None of them is answered by an LLM opinion; all are computed.
