# Technical Analysis Design

How CardSignal AI computes technical descriptors for Pokémon cards, what each one is allowed to claim, and what it is forbidden to do.

**Binding constraints from `DATA_SOURCE_FEASIBILITY.md`:**

1. The only free data is **daily aggregate prices** — TCGplayer product-level via TCGCSV daily files (archive from 2024-02-08), Cardmarket EUR `avg`/`low`/`trend` via the official daily file. Transaction-level sales arrive only later, through user CSV import.
2. There is **no unit volume**, no sold-transaction counts at scale, and **no OHLC from transactions**.
3. Therefore **candlesticks are forbidden in v1** (never synthesise OHLC from daily averages) and **all volume indicators are forbidden** (never compute volume-based indicators from estimated volume).

Everything below is downstream of those three sentences.

---

## 1. Series construction

### 1.1 Two grids, never mixed

A card has two differently-shaped series, and mixing them is the root cause of most bad technical analysis on collectibles.

| Grid | Definition | Used for |
|---|---|---|
| **Calendar grid** (dense) | Every date from first observation to `asof`, one row per date, value carried forward | Chart rendering only: the line, the shaded stale regions, level overlays, markers |
| **Observation grid** (sparse) | One point per *distinct price value* per product, each carrying `date` and `days_since_prev` | **All indicator arithmetic**: SMA, EMA, MACD, RSI, ROC, Bollinger, regression, drawdown, pivots |

Rationale: an aggregate that is republished daily but unchanged is not new information. Computing a 14-period RSI over 14 calendar days of a series that contains 3 real moves and 11 repeats measures the *publication cadence of the marketplace*, not the card. Computing it over 14 distinct prints measures the card.

`daily_bar` supplies both: `n_observations` and `is_interpolated` (see `DATABASE_SCHEMA.md §2`). The observation grid is derived without schema change:

- **OBSERVED** — `is_interpolated = 0`
- **CARRIED** — `is_interpolated = 1` (no fresh publication that day)
- **FLAT** — `is_interpolated = 0` and value equals the previous value (fresh publication, unchanged aggregate)
- **MISSING** — the product is absent from that day's source file entirely (recorded as a `data_quality_issue` of kind `stale`, and surfaced as a gap)
- **INTERPOLATED** — only ever produced by the *chart* renderer for cosmetic continuity across a gap; never enters any calculation, always drawn dashed

FLAT is the subtle one. An unchanged `agg_market` does **not** mean "no sales happened". TCGplayer's aggregate is computed from recent sales and can sit at the same cent value for weeks while trading continues. So FLAT is neither evidence of activity nor of illiquidity — and the UI never presents "flat" as "no trading".

### 1.2 The resampling contract

```python
@dataclass(frozen=True)
class SeriesPoint:
    date: date
    value: float            # aggregate_market (or aggregate_trend for the EUR series)
    days_since_prev: int
    state: Literal["observed", "flat", "carried", "missing"]
    n_observations: int     # from daily_bar
    staleness_days: int     # days since last OBSERVED point

@dataclass(frozen=True)
class CardSeries:
    points: list[SeriesPoint]     # calendar grid, dense
    obs: list[SeriesPoint]        # OBSERVED + FLAT only, sparse, one row per distinct print
    grid_kind: Literal["daily", "weekly", "monthly"]
    currency: str
    price_kind: str               # which price_kind this series reads
```

Rules:

- **One series per `(product_id, price_kind)`.** Never blend `aggregate_market` with `aggregate_low` or `aggregate_trend` in one indicator. Never blend TCGplayer USD with Cardmarket EUR; cross-source comparison converts at read time using `fx_rate` and labels the conversion date.
- **Weekly/monthly views are aggregations of the observation grid**, not of the calendar grid: a monthly point is the last OBSERVED value in that month with `n_observations` = count inside the month. A month with no publication yields **no point** (a gap), never a carried value.
- **Every indicator output carries `n_obs`, `span_days`, `staleness_days`, `validity`, `role`.** An indicator result without those five fields cannot be serialised by the API layer (Pydantic model with `required` fields).
- `span_days` is the calendar span covered by the `n_obs` prints actually used. Display shows both: `SMA20 · 20 prints over 61 days`.

### 1.3 Why naive forward-fill corrupts the indicators (worked arithmetic)

Illustrative arithmetic, not measured data. Take a card that prints at **$100**, then prints **$120** once, then does not change for 30 days.

**Wrong — compute RSI(14) on the forward-filled calendar grid.** The 14-day window contains one +20% step and thirteen 0.00 steps. Wilder average gain = 20/14 ≈ 1.43, average loss = 0, so **RSI = 100**. The UI would read "extremely overbought, momentum exhaustion" for a card whose last real move was two weeks ago.

**Right — compute RSI(14) on the observation grid.** The +20% step is one print among a sequence that also contains the other distinct prints of the prior months; if the surrounding prints include real down-moves, the smoothed average gain and loss are both non-trivial and the same economic event yields a mid-range value. The number is then comparable to another card's RSI, because both are "per distinct print", not "per day of publication".

The same defect appears in other indicators, and this is the reason for the two-grid rule:

| Indicator | What forward-fill does | Consequence |
|---|---|---|
| Bollinger Bands | σ collapses toward 0 during a flat run | Bands pinch → false "volatility compression / imminent breakout" |
| MACD | EMA increments become 0 → EMA flattens → fast crosses slow purely from flat-run length | Fabricated crossovers |
| ROC(n) | Denominator window filled with equal values | ROC mechanically decays with run length |
| Max drawdown | No effect on the drawdown value, but the *window label* lies | "Drawdown over 180 days" when only 4 prints exist |
| Regression slope / t-stat | Adds zero-residual points → R² and t inflate | False confidence in a trend |

**Therefore:** all oscillator, band, momentum and regression math runs on `obs`. `span_days`, `n_obs` and `staleness_days` ship with the value so the reader can see the density behind it. When `max_gap > 3 × median_gap`, the result is flagged `irregular = true` and rendered with a marker.

---

## 2. Indicator catalogue

`role` is the v1 default: **display** = shown on the chart/analysis tab, excluded from scoring; **provisional** = may contribute to the technical component after the promotion gate in §7; **accepted** = contributes. In v1 nothing is `accepted` before it passes the protocol, so the score's technical component is built only from `provisional` descriptors.

| Indicator | Formula / reference | Params | Min obs (distinct prints) | Under staleness | v1 role |
|---|---|---|---|---|---|
| SMA | mean of last *n* prints | 7, 20, 30, 50, 100, 200 | *n* | Value valid but `staleness_days` shown; if `staleness > n/2` of the span in days, mark `stale` | display (SMA50/200 regime also provisional) |
| EMA | α = 2/(n+1), seeded with SMA(n) | 12, 20, 26, 50, 200 | 3n (warm-up) | Warm-up flag until 3n; never shown as "EMA200" with 40 prints | display |
| MACD | EMA12 − EMA26; signal EMA9 of MACD; histogram | 12/26/9 | 78 (3×26) | Suppressed entirely below minimum — histogram from a warming EMA is noise | display |
| RSI | Wilder, on observation grid, `days_since_prev` recorded | 14 (also 7) | 28 (2n) | Show with `n_distinct` and `max_gap`; if `max_gap > 30 days`, prefix "sparse:" | display |
| ROC | (p_t / p_{t−n}) − 1 | 7, 30, 90, 180 | n+1 | Return computed across the same *n prints*, `span_days` displayed | display (ROC30 provisional) |
| Momentum | p_t − p_{t−n} | same as ROC | n+1 | as ROC | display |
| Momentum acceleration | Δ momentum between consecutive windows | 30 | 61 | Suppressed if either window has < n prints | display |
| Bollinger Bands | SMA(n) ± k·σ(n) on the observation grid | 20, k = 2 | 20 | σ from prints only; band width percentile needs 100 prints to be meaningful → show raw bands, withhold percentile | display |
| Historical volatility | σ of log returns per print; plus 30/90-day realised from *weekly-bucketed* returns | 30, 90 | 30 prints / 12 weekly buckets | Never annualise an event-spaced σ — report "per print" σ and a clearly labelled weekly-based figure | display |
| Standard deviation | σ(price, n) | 20, 90 | n | as Bollinger | display |
| Max drawdown | max peak-to-trough on `obs` within window | 90, 365, all | 30 | Window labelled by `span_days` and print count, plus `coverage` = prints/window | display (dd90 provisional) |
| ATR-analogue | mean(agg_high − agg_low)/agg_market over n prints — **not** true ATR | 14 | 10 | Uses the marketplace's own high/low *aggregates*; labelled "aggregate range", never "ATR" | display |
| Trend strength (R²) | R² of OLS of log(price) on observation index | 30, 90 | 20 | `span_days` reported; suspiciously high R² on few prints is flagged | **provisional** |
| Linear regression slope | Theil–Sen slope of log(price) on calendar time | 30, 90, 180 | 20 | Robust to spikes; report slope **and** t-stat **and** `n_obs` | **provisional** |
| MA crossover | sign change of SMA(a) − SMA(b) on `obs` | 20/50, 50/200 | max(a,b) | A crossover needs both MAs non-warming; annotate the print index where it occurred | display |
| ADX / ATR / stochastic | require true OHLC | — | — | **Not implemented**: no OHLC exists. Substituted by R² + slope t-stat, which use only closes | forbidden |

Every row appears in `v_card_ta` with `(value, n_obs, span_days, staleness_days, validity, role, irregular)`.

**Validity states:** `ok`, `warming_up` (below min obs — value withheld, never shown as partially computed), `stale` (last print older than the horizon's tolerance), `unavailable` (prerequisite data absent), `invalid` (input sanity failure, e.g. non-positive price).

---

## 3. Volume and supply: what is computable, and what is not

### 3.1 The forbidden list (verbatim from the brief, and binding)

These are **unavailable** and must render as *"unavailable — requires sale-level data"*, with an inline note of what unlocks them:

- Completed sales volume, volume moving averages, unusual sales activity
- Supply-to-demand ratio (needs demand in units)
- Average time between sales (needs sale timestamps — see 3.3)
- Any "turnover", "liquidity in dollars", or "absorption" metric

No proxy for these may be labelled with the same name. A proxy is always named after what it actually measures.

### 3.2 What we can genuinely compute today, from observations and listings

| Descriptor | Source columns | Definition | What it actually says |
|---|---|---|---|
| `obs_count_30d` | `daily_bar.n_observations` | count of OBSERVED days in 30 | how often the marketplace republished a *changed* value |
| `distinct_prints_90d` | observation grid | count of distinct values in 90 days | price-discovery activity |
| `median_days_between_prints` | observation grid | median `days_since_prev` | coarse trading cadence proxy |
| `max_flat_run_days` | calendar grid | longest FLAT+CARRIED run | stagnation of the *quote*, not of trading |
| `listing_depth` | `listing_snapshot.active_count` | active listings on the snapshot date | supply breadth where a source provides it |
| `listing_depletion_rate` | Δ `active_count` over 7/30 | (count_{t−n} − count_t)/count_{t−n} | listings disappearing or accumulating |
| `lowest_ask_gap` | `listing_snapshot.lowest_ask` vs `agg_market` | (lowest_ask/agg_market) − 1 | cheap-copy premium/discount — a real "listing sniper" input |
| `price_dispersion_cross_source` | TCGplayer vs Cardmarket, FX-converted | mean abs deviation across sources | disagreement ⇒ mapping or staleness problem |
| `coverage_sources` | count of sources with a print in 30 days | 0–3 | how well-attested the price is |
| `liquidity_score` | composite of the above, `v_liquidity` | 0–100, documented formula | *descriptive*, feeds supply/demand, not a volume number |

`liquidity_score` composition (v1, documented in `config/scoring.toml`): 40% `median_days_between_prints` (inverted, capped at 30 days), 25% `distinct_prints_90d`, 20% `listing_depth` percentile, 15% `coverage_sources`. Never presented as a dollar volume.

### 3.3 Automatic activation when real sales exist

The brief's true volume indicators unlock **only** when `sale` rows exist for the product. The gate, applied in code:

```
sales_available(product) := count(sale WHERE product_id = p AND sold_at >= now-90d) >= 30
```

Below the gate the UI shows the unavailable label. At or above it, these activate automatically and are tagged `source='sales'`:

| Activates | Definition |
|---|---|
| `sale_count_30d`, `sale_count_90d` | real counts |
| `volume_ma_30`, `volume_zscore` | MA and z-score of weekly sale counts |
| `median_days_between_sales` | from `sold_at` deltas |
| `sales_per_listing` | sale count ÷ mean active listings (a real supply/demand ratio) |
| `unusual_activity` | sale count z-score > 2 **and** price dispersion within normal range (a sale spike without dispersion is not manipulation; with dispersion it might be) |

Two hard rules for the sales path: a sale is a `price_kind='sale'` row in `sale`/`price_observation`, never inferred from an aggregate change; and `best_offer_accepted` may only be set when evidenced, because an accepted Best Offer is not the listed price.

---

## 4. Support, resistance and pattern detection

### 4.1 Pivots and levels (the only path that works on sparse data)

**Swing pivot.** On the observation grid, print *i* is a swing high if `p_i ≥ p_j` for all *j* in `[i−k, i+k]`, `k = 3` prints. Mirror for lows. Requires 7 prints to evaluate one pivot.

**Confirmation.** A pivot is `confirmed` only when the following 3 prints all sit below (high) / above (low) it. Unconfirmed pivots are stored but rendered hollow and never used for a level.

**Clustering into levels.** Cluster confirmed pivots in log-price space with 1-D agglomerative clustering, tolerance

```
τ = max(0.03 × level, 1.5 × median(|Δp| over last 20 prints))
```

A **level** requires ≥ 3 touches spanning ≥ 60 days; 2 touches is a **candidate** (rendered as a dotted line, labelled "2 touches — weak"). Strength score = touches × recency weight (half-life 180 days) × source coverage, normalised 0–1. Never claim support from two touches, and never claim a level from touches inside one flat run (dedupe touches within τ that are < 5 prints apart).

**Range/compression.** Consolidation when `range_90/price < 0.15` **and** `σ_90` percentile < 25, requiring ≥ 12 prints in the window.

### 4.2 Trendlines and channels

Theil–Sen regression through confirmed pivots only (not all prints), with two inlier-trimming passes at 1.5 × MAD residual. Accept a trendline only if: ≥ 4 pivots, span ≥ 90 days, R² ≥ 0.5, and slope t-stat |t| ≥ 2. Otherwise output `unavailable` with the failing reason.

A channel adds parallel offsets at the 10th/90th percentile of residuals; require width/price between 0.05 and 0.60 (a 3% channel is noise, a 200% channel is not a channel).

### 4.3 Pattern rules

Common conventions for all patterns: computed on the observation grid, every output carries `min_obs_met`, `status` (`confirmed` | `provisional`), `confidence` grade **A/B/C**, `validated: false` in v1, and the plain-language caveat *"pattern signal, unvalidated — not used in scoring"*.

| Pattern | Detection rule | Min obs | False-positive control | Grade |
|---|---|---|---|---|
| Double top / bottom | two confirmed pivots within τ, separated by ≥ 20 prints, intervening extreme ≥ 1.5τ from the pair | 40 | reject if the two tops differ by > 0.5τ or if a third touch breaks the level | B |
| Head and shoulders | three pivots, middle above shoulders by ≥ 1.0τ, shoulders within 0.6τ, neckline slope < 0.3 | 60 | require neckline break by > τ to confirm; else provisional | C |
| Ascending / descending triangle | two pivot-fitted lines, slopes of opposite sign, projected intersection within 30 prints | 45 | reject if either line has < 3 touches | C |
| Cup and handle | concave-up quadratic fit on pivots with R² ≥ 0.6, rim within 0.4τ, handle retrace 10–35% | 60 | requires a prior uptrend; otherwise it is just a dip | C |
| Breakout | last print beyond a level by > τ with 2 further prints beyond it | 30 (level-dependent) | requires a *level* (≥3 touches); one-print pokes are not breakouts | B |
| False breakout | beyond level, then back inside within 3 prints | 30 | recorded only if a breakout was first flagged | B |
| Consolidation | `range_90/price < 0.15` and σ percentile < 25 | 12 | needs ≥ 12 prints in 90 days | B |
| Accumulation / distribution | **requires volume — not computed.** Proxy: price range narrow + `distinct_prints_90d` rising (accumulation) or falling with drift down (distribution) | 25 | proxy is labelled `accumulation_proxy` and excluded from scoring | C |
| Price floor | level with ≥ 4 touches over ≥ 180 days and no print below it by > τ in 180 days | 40 | a floor that has been broken is deleted, not kept as "support" | B |
| Market correction | drawdown ≥ 15% from 90-day high with ≥ 8 prints | 8 + 90d | distinguish from a 2-print collapse; if the drop is one print, label "single-print repricing" instead | B |

**Honesty statement.** At 4–8 prints per month, most classic chart patterns are under-determined: a double top is two points and an absence of a third. Base rates of false positives on series this sparse are **unknown**, so no pattern affects the opportunity score in v1 and all are rendered with the unvalidated caveat. Stage 6 may promote individual patterns to score inputs only if they clear the incremental-value test in §7 with a positive coefficient of the expected sign.

---

## 5. Relative strength

Comparing a card to "the Pokémon market" requires an index built from the same observational limits — `market_index` / `market_index_value`, with `coverage_pct` stored so a thin index cannot masquerade as a market.

| Comparison | Index | Use |
|---|---|---|
| vs market | `pmkt_all` (liquidity-weighted, coverage-adjusted) | `rs_market_{30,90,365}` = card return ÷ index return − 1 |
| vs set | per-set index (`set:{set_id}`) | detects set-wide moves that are not card-specific |
| vs cohort | same Pokémon (dex number), same illustrator, same rarity tier | "is this popularity or is this the illustrator?" |
| vs grade | `psa10` / raw index | raw-versus-graded divergence (grading arbitrage input) |

**Beta.** Regress card log-returns on index log-returns at **weekly buckets** (both series bucketed to the week's last print; buckets with no print on either side are dropped). Require ≥ 30 matched buckets. Report `beta`, its 95% CI and R². Decision rule: if R² < 0.2, the index is **not** a valid benchmark for this card — display `index comparison not meaningful (R² {x})` instead of a ratio, and use the raw series for momentum scoring. A ratio computed against an unrelated index is worse than no ratio.

Cohort comparisons require ≥ 5 member cards with valid series; otherwise `unavailable`.

---

## 6. Descriptors handed to the feature builder

Only these leave the TA layer. The authoritative feature list, ordering and versioning live in `AI_MODEL_DESIGN.md`; the TA layer's contribution is grouped as:

| Group | Descriptors |
|---|---|
| price-path | `trend_slope_t30/90`, `trend_r2_90`, `dist_sma50_z`, `dist_sma200_z`, `drawdown_90`, `roc_30`, `roc_90` |
| volatility | `sigma_per_print_90`, `realised_vol_30_w`, `bandwidth_pctile` (only ≥ 100 prints) |
| activity / liquidity | `obs_count_30d`, `distinct_prints_90d`, `median_days_between_prints`, `max_flat_run_days`, `liquidity_score` |
| relative | `rs_market_30`, `rs_market_90`, `beta_market`, `beta_r2`, `rs_set_90` |
| quality gates | `staleness_days`, `n_obs_used`, `coverage_sources`, `irregular_flag` |

The last group is not optional: every feature vector carries the data-quality block so the model can learn to distrust thin rows, and so abstention rules (§`AI_MODEL_DESIGN.md`) can read it without recomputing.

---

## 7. Validation: how an indicator earns its place

Protocol, run by `scripts/evaluate` and recorded in `backtest_run`:

1. **Chronological rolling-origin splits** with a gap of one forecast horizon between train and test (no label bleed from a print that is still the "last" observation).
2. **Baseline first**: `naive`, `drift`, and a pooled model on the price-path group alone. A candidate indicator must beat those, not beat nothing.
3. **Incremental value test**: add the indicator to the pooled feature set; measure ΔMASE, Δpinball(0.1/0.5/0.9), ΔCRPS, and Δprecision@top-decile for the "significant increase" class.
4. **Admission bar**: improvement on ≥ 3 of 5 folds, no worse calibration slope (|Δ| ≤ 0.1), positive coefficient of the expected sign, and the effect must survive dropping the top 1% of observations by absolute return (spike dependence).
5. **Downgrade path**: an `accepted` indicator that fails the same test in a later re-evaluation is demoted to `provisional`, then `display`. Demotion is automatic; the score's `components_available` reflects it.

| Indicator | v1 status | Becomes `accepted` when |
|---|---|---|
| SMA / EMA distances (`dist_sma50_z`, `dist_sma200_z`) | provisional | beats baseline on ΔCRPS in ≥3/5 folds |
| Trend slope t-stat, R² | provisional | same, with sign consistency across folds |
| `roc_30`, `roc_90` | provisional | same |
| `drawdown_90` | provisional | same |
| RSI, MACD, Bollinger, ROC180, momentum acceleration | display only | never used for scoring in v1; eligible only after the protocol and a documented rationale |
| ATR-analogue, ADX-analogue | display / not implemented | not applicable (no OHLC) |
| All chart patterns | display only, `validated: false` | after a per-pattern precision study on our own history |
| Volume indicators | **unavailable** | requires `sale` rows ≥ 30/90d, then full protocol |
| `liquidity_score`, `staleness_days`, `coverage_sources` | provisional (as *risk/quality* inputs, not return predictors) | n/a — used to discount confidence, not to predict direction |

The technical component of the opportunity score in v1 is thus a small, defensible set: trend sign and strength, distance from long MAs, drawdown, and relative strength — each with an attached validity flag, and each disabled when its data gate fails. Nothing else is scored.

---

## 8. UI contract

### 8.1 `GET /api/v1/ta/{card_key}`

```json
{
  "card_key": "en:sv03.5:001:holofoil",
  "product_id": "tcg:512345:holofoil",
  "asof": "2026-12-06",
  "currency": "USD",
  "price_kind": "aggregate_market",
  "grid": { "kind": "observation", "n_points": 214, "median_gap_days": 2, "max_gap_days": 41 },
  "series": {
    "calendar": [{ "d": "2026-09-01", "v": 41.20, "state": "observed", "n": 1 }],
    "obs":      [{ "d": "2026-09-01", "v": 41.20, "gap": 3 }]
  },
  "segments": [
    { "from": "2026-10-02", "to": "2026-11-09", "state": "carried" },
    { "from": "2026-11-10", "to": "2026-11-10", "state": "missing" }
  ],
  "overlays": {
    "sma50": {
      "role": "provisional", "grid": "obs",
      "points": [{ "d": "2026-09-01", "v": 38.90 }],
      "meta": { "n_obs": 50, "span_days": 148, "staleness_days": 2,
                "validity": "ok", "irregular": false }
    }
  },
  "levels": [
    { "kind": "support", "price": 36.00, "touches": 4, "span_days": 210,
      "strength": 0.72, "status": "confirmed", "last_touch": "2026-10-14" }
  ],
  "patterns": [
    { "name": "double_bottom", "status": "provisional", "grade": "B",
      "validated": false, "at": "2026-11-28", "min_obs_met": true }
  ],
  "markers": [
    { "d": "2026-11-20", "type": "news", "label": "Set reprint announced", "url": "…" },
    { "d": "2026-11-21", "type": "creator", "label": "Recommended by …", "url": "…" }
  ],
  "warnings": [
    { "code": "sparse_window", "detail": "SMA200 valid but only 214 prints in 22 months" }
  ]
}
```

Contract rules:

- **Only `series.calendar` may be forward-carried**; `series.obs` is the arithmetic input and is never smoothed.
- `segments` exist so the UI can draw carried stretches as a **solid thin line with a hatched band**, missing stretches as a **broken line with a gap**, and interpolated stretches (cosmetic only) as **dashed**. A price that did not exist is never drawn as if it did.
- Every overlay and indicator carries its own `meta`. An indicator with `validity != "ok"` is returned with `points: []` and its reason — the UI renders "warming up (34/50 prints)" rather than a partial line.
- **No candlestick payload exists.** `GET /…/ohlc` returns `409 not_available` with `{reason: "no transaction-level data", unlocks_when: "sale rows exist"}`.
- Uncertainty bands (from the prediction journal, `AI_MODEL_DESIGN.md`) are a separate series keyed by `horizon_days` and are visually distinct from price overlays; they are never blended into the historical line.

### 8.2 Crosshair payload

```json
{ "d": "2026-11-20", "v": 42.75, "state": "observed", "source": "tcgcsv",
  "price_kind": "aggregate_market", "n_observations": 1, "staleness_days": 0,
  "indicators": { "sma50": 40.10, "rsi14": 58.2, "dist_sma50_z": 1.3 },
  "valid_at_point": ["sma50", "rsi14"], "provisional": ["sma50"],
  "markers": ["news"] }
```

Indicators are recomputed **as of that date** for the crosshair (never today's value painted backwards), `valid_at_point` lists what actually had enough prints then, and `provisional` is shown so the tooltip can mark unvalidated numbers with an asterisk.

---

## 9. Anti-patterns (explicitly forbidden)

1. **Computing RSI/MACD/Bollinger on a forward-filled calendar grid.** Produces overbought readings from publication cadence. All oscillators use the observation grid; calendar values are for drawing only.
2. **Treating an aggregate change as a sale.** `agg_market` moving is not a transaction. Only `price_kind='sale'` rows are sales, and only they may set `best_offer_accepted`, volume, or "last sale".
3. **Averaging across variants or sources to make a longer series.** `reverse_holofoil`, `holofoil`, `1st_edition_holofoil`, and Japanese printings are different assets; pooling them manufactures a series that never traded.
4. **Annualising a return or a volatility computed from 3 prints.** With `n_obs < 30` returns are reported as period returns with `n_obs`, never with an annualised figure.
5. **Comparing a raw card's SMA to a graded card's series.** `product_type='graded'` products have their own series and their own filters; a raw SMA is never overlaid on a graded chart.
6. **Running ADX/ATR/stochastic because "traders use them".** They require true OHLC, which does not exist here. The R²/slope-t substitute is used and is labelled as such.
7. **Claiming support or resistance from two touches, or from touches inside one flat run.** Minimum 3 touches over 60 days, deduped; 2 touches is a candidate and is drawn dotted.
8. **Ranking cards by an indicator value without its validity fields.** A card with `staleness_days = 45` and one with `1` are not comparable; any screener sort must display staleness and `n_obs`, and the scanner excludes rows failing the validity gate rather than sorting them to the bottom.
9. **Backfilling an indicator after the fact to look prescient.** Indicator values in a prediction are computed at `asof_date` and stored in `feature_snapshot`; the journal never re-renders history with today's knowledge.
