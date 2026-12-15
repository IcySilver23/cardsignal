# Grading Engine Design

**Scope:** raw-vs-graded economics, grade-value modelling, grade-outcome probability policy, submission budgeting, population data, and photo-based condition analysis.

**Two rules govern everything below.**

1. **A grading recommendation is a financial calculation, not an opinion.** Every number comes from `grading_company_spec`, `price_observation`, `pop_snapshot` or a user-entered assumption, and every output is reproducible from stored rows (`grading_estimate` is a persisted, re-runnable record — not a transient UI calculation).
2. **The engine is allowed to refuse.** When graded values are unknown, when only the PSA 10 price exists, when photos are insufficient, or when the grade distribution is unknown, the output is a refusal with a reason. The refusal is a supported result, not an error state.

**Fee and fee-cap figures throughout this document are as published at research time (December 2026) and must be re-verified before any real submission.** They live in `grading_company_spec` with `effective_date`, `source_url` and `verified_at`; a row older than 90 days is displayed with a staleness warning and cannot be used in a submission plan without the user confirming it.

---

## 1. The economics model

### 1.1 Inputs

| Symbol | Meaning | Source |
|---|---|---|
| `V_raw` | Raw value, per `market_product` with `product_type='raw'`, `condition` set | `price_observation` (latest, with `staleness_days`) |
| `V_g` | Graded value for grade `g` at company `c` | `grading_estimate.graded_values` (user import / manual / PriceCharting if subscribed) |
| `G_c,t` | Grading fee per card for company `c`, tier `t` | `grading_company_spec` |
| `S_out`, `S_ret` | Outbound and return shipping, per card (allocated) | User assumption, defaulted from the company's published postage chart |
| `I_out`, `I_ret` | Insurance, per card | Declared value × per-$100 rate |
| `K` | Supplies (penny sleeve, Card Saver, box share) | Assumption, default $1.50/card |
| `f_sell` | Marketplace final-value fee | Config: eBay 13.25% on the portion ≤ $7,500 (2.35% above); Facebook shipped 10% (min $0.80) |
| `f_fixed` | Per-order fixed fee / payment fee | Config, default $0.30 |
| `S_sell` | Outbound shipping paid by the seller when the sale includes it | Assumption, default $5 (raw) / $8 (graded) |
| `U` | Upcharge exposure | `P(upcharge) × (G_higher − G_tier)` |
| `P` | Purchase price (only for cards being bought to grade) | User input |
| `T` | Turnaround in days | `grading_company_spec.turnaround_days_max` |

### 1.2 Cost of grading one card

```
C_grade = G_c,t + S_out + S_ret + I_out + I_ret + K + U
```

Insurance is not optional for anything above ~$200: an uninsured loss converts a profitable submission into a total one. `I_ret` uses the *post-grading* declared value, which is why the estimated grade matters twice — it changes revenue and it changes what the return shipment should be insured for.

**Upcharge risk is real, not theoretical.** PSA's terms allow it to move a submission to the service level matching the card's actual value, and CGC's Unlimited tier is `$300 + 1% FMV`. Modelled as an expectation:

```
U = P(upcharge) × (G_higher − G_t)
```

with `P(upcharge)` estimated from the spread between declared value and the `P10/P50` graded value: if `V_p50 > max_declared_value(tier)`, `P(upcharge) = 0.8` and the plan must use the higher tier instead. The engine never plans a card into a tier whose declared-value cap its own base case exceeds.

### 1.3 Revenue from a sale at grade `g`

```
R(g) = V_g × (1 − f_sell) − f_fixed − S_sell
```

`R(g)` is net proceeds in hand. It is deliberately *not* `V_g`: a card "worth" $400 does not pay $400.

### 1.4 Profit, in the two framings that matter

**A. Card is being bought to grade** (capital at risk = purchase + grading):

```
Profit_buy(g) = R(g) − C_grade − P
ROI_buy       = E[Profit_buy] / (P + C_grade)
```

**B. Card is already owned** (purchase price is sunk; the alternative is selling raw today):

```
NRV_raw(g_now)  = V_raw × (1 − f_sell) − f_fixed − S_sell        # net realisable value, raw
Profit_hold(g)  = R(g) − C_grade − NRV_raw                        # incremental gain vs selling now
ROI_hold        = E[Profit_hold] / C_grade
```

**Why `P` must not appear in framing B.** The decision at hand is "grade now, or sell raw now". The purchase price cannot change either branch — it is identical in both — so including it would make a bad grading decision look acceptable because the card was bought cheaply, or a good one look bad because it was bought expensively. `P` belongs to *portfolio* profit (`ROI on lifetime position`), which is a separate report and a separate number. Both are shown, clearly labelled, never mixed.

### 1.5 Required outputs

Every `grading_estimate` row produces, and the UI must show, all of:

| Output | Definition |
|---|---|
| `expected_profit` | `Σ_g p_g × Profit(g)` over the grade distribution |
| `expected_roi` | `expected_profit / capital_at_risk`, capital per framing A/B |
| `break_even_grade` | Lowest grade `g` on the ladder with `Profit(g) ≥ 0` (null if none) |
| `break_even_purchase` | `Σ_g p_g × R(g) − C_grade`, i.e. the maximum price at which EV = 0 (framing A only) |
| `prob_profit` | `Σ_{g: Profit(g)>0} p_g`, plus `prob_loss` = 1 − prob_profit − p(breakeven) |
| `scenarios` | bear = 10th-percentile grade outcome, base = modal, bull = PSA/CGC 10, each with cash flows |
| `turnaround_days`, `capital_locked_days` | From the tier, plus expected time-to-sale by liquidity bucket |
| `cost_lines` | Itemised: fee, shipping both ways, insurance, supplies, sell fee, upcharge expectation |

### 1.6 Worked examples (all figures **illustrative**)

Assumptions common to all three: eBay 13.25% + $0.30, seller-paid shipping $5 raw / $8 graded, supplies $1.50, fee schedule as published at research time.

**A — cheap modern illustration rare.** Raw $18, PSA 10 $95, PSA 9 $45, PSA 8 $30. CGC Economy $20 (max value $1,000), shipping out $8, return $20, insurance negligible.

| Line | Value |
|---|---|
| `C_grade` | 20 + 8 + 20 + 0 + 0 + 1.50 = **49.50** |
| `NRV_raw` | 18 × 0.8675 − 0.30 − 5 = **$10.32** |
| `R(10)` | 95 × 0.8675 − 0.30 − 8 = **$74.11** |
| `R(9)` | 45 × 0.8675 − 0.30 − 8 = **$30.74** |
| `Profit_hold(10)` | 74.11 − 49.50 − 10.32 = **+$14.29** |
| `Profit_hold(9)` | 30.74 − 49.50 − 10.32 = **−$29.08** |
| Break-even grade | **PSA/CGC 10 only** |

With `p10 = 0.20, p9 = 0.55, p8 = 0.20, p7 = 0.05`: `E[Profit_hold] = −$22.2`, `prob_profit = 0.20`. **Verdict: do not grade.** This is the archetype people get wrong most often: a 5× "10 multiple" on an $18 card does not survive a 50% fee-and-shipping drag when the 10 is a 20% outcome.

**B — mid vintage holo.** Raw $220, PSA 8 $450, PSA 9 $800, PSA 10 $2,400. PSA Standard $59.99, outbound $25 insured, return $34.99 (the ≤$12,500 insured band), supplies $1.50.

| Line | Value |
|---|---|
| `C_grade` | **$121.48** |
| `NRV_raw` | 220 × 0.8675 − 0.30 − 5 = **$185.55** |
| `Profit_hold(8)` | 450 × 0.8675 − 8.30 − 121.48 − 185.55 = **+$75.20** |
| `Profit_hold(9)` | **+$378.75** |
| `Profit_hold(10)` | **+$1,766.55** |
| Break-even grade | **PSA 8** |

With `p10 = 0.15, p9 = 0.50, p8 = 0.30, p7 = 0.05`: `E[Profit_hold] = +$411`, `prob_profit = 0.95`. Robust to a two-grade miss — the economically attractive case.

**C — expensive chase card.** Raw $1,800, PSA 10 $9,500, PSA 9 $3,200, PSA 8 $2,100. PSA Express $199, shipping out $60 (insured), return $34.99, supplies $1.50, `P(upcharge) = 0.35` with the higher tier at $349 (so `U = $52.50`).

| Line | Value |
|---|---|
| `C_grade` | 199 + 60 + 34.99 + 52.50 + 1.50 = **$347.99** |
| `NRV_raw` | 1800 × 0.8675 − 0.30 − 8 = **$1,553.40** |
| `Profit_hold(10)` | 9,500 × 0.8675 − 8.30 − 347.99 − 1,553.40 = **+$6,330.71** |
| `Profit_hold(9)` | **+$924.71** |
| `Profit_hold(8)` | **≈ −$2** (break-even grade is 8, with no margin) |
| `Profit_hold(7)` | **≈ −$900** |

With `p10 = 0.12, p9 = 0.45, p8 = 0.30, p7 = 0.13`: `E[Profit_hold] = +$1,050`, `prob_profit = 0.87`, but the bear case loses ~$900 and the capital is locked for 20–90 days. Note that the *purchase-price* framing (`P = $1,800`) gives `E[Profit_buy] = −$750`, because at $1,800 raw the card is already priced near its PSA 9 outcome. Same card, two framings, two correct answers to two different questions.

---

## 2. Grade-value modelling

The engine needs a value for **each grade**, not one number. Four legitimate sources, in priority order:

| Priority | Source | Stored as |
|---|---|---|
| 1 | User-imported completed sales for that exact grade (eBay CSV, own sales) | `sale` rows with `grade`, `grading_company` |
| 2 | User-entered graded value with a date and a URL | `price_observation` with `price_kind='manual'`, `source_id='manual_import'` |
| 3 | PriceCharting grade columns (only if the user subscribes, $49/mo) | `price_observation`, `price_kind='aggregate_market'`, grade-specific product |
| 4 | Nothing | **Refuse** |

**Rules.**

- Each grade value carries `asof` and `staleness_days`. Graded prices move slower than raw, but a 120-day-old PSA 10 comp on a card in an active hype cycle is not a price; it is a memory. Values older than 120 days downgrade `data_quality` and are flagged inline.
- **Only the 10 is known ⇒ refuse.** If a user supplies `V_10` alone, the engine will not extrapolate 9/8/lower. Ratios between grades vary by era, card and population by multiples; inventing a 9 from a 10 is exactly the fabrication the project forbids. The refusal names what to supply: *"Need a value for PSA 9 (or a completed sale) to evaluate this submission."*
- **Never interpolate across companies.** A CGC 9.5 is not a PSA 9 and the price difference is often large.
- Graded values from different companies are stored per company and never averaged into a single "graded price".

**If three or more grade points exist and one is missing** (e.g. 8, 9, 10 known; 9.5 unknown), the engine may show a *bounded* range only when the user asks for it, labelled `estimate` with `estimate_origin='monotone_interpolation'`, constrained to lie between the adjacent known grades, and excluded from `expected_profit` unless the user opts in. It never becomes a headline value.

---

## 3. Grade-outcome probability: the honest hierarchy

The single most abused number in this market is the gem rate. The engine's policy is a strict hierarchy.

### 3.1 Level A — user-entered probabilities (the default)

The user enters `p` for each grade bucket for their own card. Stored in `condition_analysis.user_grade_probabilities` and echoed into `grading_estimate.assumptions`. Displayed as **"user-supplied estimate"** with the author's name attached. The engine normalises to 1 and warns if the input sums outside 0.98–1.02.

This is not a cop-out: the user is the only party with the card in hand, and their judgement about *their* copy is genuinely informative. It is simply not ours to invent.

### 3.2 Level B — population-conditioned estimate (explicitly labelled, never a prior)

Population data is a **selected sample**. Submitters pre-screen; obvious flaws are never mailed in; low-value cards are never submitted at all; PSA itself notes its report excludes rejected cards and most low-quality examples. Therefore a pop-report gem rate approximates *"share of submitted cards that gemmed"*, not *"probability that a random raw card gems"*.

Permitted use, and only this: when the user has submitted a card and the engine knows the population of the *specific spec*, it may display:

> "PSA 10 share of **submitted** population for this card: 61% (n = 4,120). This is a selected sample — submitters pre-screen — and is not the probability that your copy will grade 10."

Hard constraints, enforced in code (`grading/population.py`):

- `pop_rate` may **never** be passed as `p_g` into the EV calculation. A unit test asserts that `expected_profit` is invariant to pop data when user probabilities are absent (it becomes `None`, not a pop-derived number).
- The 61%-style figure is rendered with `is_selected_sample=True`, which forces the caveat paragraph into the same component. There is no API shape that returns the rate without the caveat flag.
- Population is used where it legitimately belongs: as a **supply** input (`supply_scarcity`, §6), and as context for how much of a card's population sits at each grade.

### 3.3 Level C — abstain

No user probabilities and no validated model ⇒ `grading_estimate.probability_model = NULL`, `expected_profit = NULL`, and the UI shows the deterministic grade ladder (`Profit(g)` for each grade) plus `break_even_grade`. The user can read the trade off the table without the engine pretending to know the distribution.

### 3.4 Level D — the ordinal model (only when labelled data exists)

When enough of the user's own submissions have returned with grades *and* photos, fit a **cumulative link (ordinal) model** rather than a multiclass classifier, because grades are ordered and adjacent errors are not equivalent to distant ones:

```
P(G ≤ k | x) = σ(θ_k − xᵀβ)          # proportional-odds, or a flexible link if violated
p_k          = P(G ≤ k) − P(G ≤ k−1)
```

- Features: measured centering (front/back, both axes), defect counts and severities per region, card era, print-run characteristics, surface-photo quality flags, and — critically — nothing that is a proxy for "is this card valuable", because value correlates with careful pre-screening and would leak selection into the model.
- Validation split **by physical card**, never by photo (multiple photos of one card are near-duplicates and would inflate accuracy).
- Calibration per grade bucket (reliability curves), not just overall; report `within-one-grade` accuracy because that is the decision-relevant metric.
- **Reject option:** if the predicted distribution's entropy exceeds a threshold, or image quality flags fire, the model abstains and returns no distribution. A confident wrong distribution is worse than an abstention.
- Minimum before any display: see §9.

**How we get there — the only unbiased sample available to us.** The user's own submissions, where `grading_submission_item.actual_grade` is the label and `condition_analysis` holds the pre-submission photos and measurements. That sample is unbiased *with respect to our own process* (we do not select which of the user's cards go out beyond what they chose), which is exactly the population the model is used to advise. It is a small sample, so the model ships late, narrow, and with wide intervals — or not at all.

---

## 4. Risk: the distribution, not the point

`expected_profit` alone is not a decision. The engine also computes:

| Metric | Definition | Why it matters |
|---|---|---|
| `prob_loss` | `Σ p_g` over grades with `Profit(g) < 0` | A positive EV trade can lose most of the time (archetype A) |
| `loss_at_p10` | 10th percentile of `Profit(g)` | The realistic bad outcome, not the worst case |
| `max_loss` | `min_g Profit(g)` | Bounded by the card's floor value + costs |
| `capital_locked_days` | `T` + expected days-to-sale (from liquidity bucket) | Opportunity cost; a 110-day bulk turnaround ties money up for a season |
| `grade_sensitivity` | `Δ profit` per one-grade step | How brittle the trade is |
| `break_even_shift` | How far `V_g` can fall before EV ≤ 0 | Price risk during the turnaround |

**Sensitivity table** (rendered as a small grid, archetype B, illustrative):

| p(PSA 10) ↓ / fee → | $59.99 | $79.99 | $199 |
|---|---|---|---|
| 0.25 | +$520 | +$500 | +$380 |
| 0.15 | +$411 | +$391 | +$271 |
| 0.05 | +$302 | +$282 | +$162 |

The lesson the engine must make visible: on mid-value cards, **the grade distribution matters more than the fee tier**, while on cheap cards the fee and shipping dominate entirely.

**The two-grade-miss test.** For every candidate the engine reports `Profit(g_max − 2)`. If that number is deeply negative and `p(g_max)` is below ~35%, the recommendation is `insufficient` or `avoid` regardless of EV, because the modal outcome is a loss.

**Scenario tree** (stored in `grading_estimate.scenarios`):

```
buy/own ──▶ submit(tier) ──▶ grade outcome
                              ├─ 10  : R(10) − C − basis      [p10, value]
                              ├─ 9   : R(9)  − C − basis      [p9]
                              ├─ 8   : R(8)  − C − basis      [p8]
                              ├─ ≤7  : R(≤7) − C − basis      [p_low]
                              └─ lost/damaged in transit: −(C + basis), insured recovery noted
```

The transit-loss branch is included because it is the one outcome that wipes out a year of grading profit, and insurance is the only mitigation.

---

## 5. Submission builder

### 5.1 It is a constrained optimisation, so it is implemented as one

Items: `i = 1..n` (cards the user is considering). Choose `x_i ∈ {0,1}`, plus a tier `t` per company.

```
maximise    Σ_i x_i · s_i
subject to  Σ_i x_i · (C_grade,i + declared_value_i limit checks) ≤ B          # budget
            Σ_{i∈t} x_i ≥ min_cards_t                       for each tier used  # 15 (PSA Bulk), 25 (CGC Bulk)
            V_p50,i ≤ max_declared_value_t(i)               for each i          # tier eligibility
            Σ_i x_i · loss_prob_i ≤ L_max                   where loss_prob_i = P(Profit_i < 0)
            x_i = 0 if grade distribution unknown or values incomplete
```

Objective `s_i` is **risk-adjusted expected profit**, not raw EV:

```
s_i = E[Profit_i] − λ · σ[Profit_i]          # λ from config, default 0.5
```

An alternative CVaR objective (`E[Profit | worst 20%]`) is available for users who prefer a hard floor; both are shown side by side when they disagree, because disagreement is information.

### 5.2 Algorithm

1. **Eligibility filter.** Drop items with no grade distribution, no graded values, `C_grade ≥ E[R]`, or `p10 < p_min` (default 0.15 unless the loss is tiny).
2. **Budget discretisation.** Costs rounded up to $1; budget in integer dollars. That keeps the DP state small.
3. **Exact DP over budget with tier cardinality** when `n ≤ 25` and the only tier constraint is a minimum count: state `(budget_used, count_per_tier_vector)`, which is exact and runs in milliseconds for realistic sizes. Otherwise:
4. **Greedy by `s_i / capital_i`** (profit per dollar of locked capital), respecting tier minimums by pre-seeding the cheapest qualifying set for each tier that must be used.
5. **Local search.** 1-swap / 1-out-2-in moves until no improvement, with a hard check that constraints still hold. Deterministic given the same inputs (sorted tie-break by `card_key`) so the plan is reproducible.
6. **Report** per item: EV, σ, `prob_loss`, break-even grade, why included or excluded; and per plan: total cost, total EV, plan-level `prob_loss`, expected completion date, and the tier mix.

Shipping consolidation is modelled by allocating a single outbound leg across selected cards (`S_out_total / n`) and keeping per-card return shipping at the company's published band for the parcel's item count — which is why batching cheap cards with an expensive one is often the difference between viable and not.

### 5.3 Worked example — $200 budget (illustrative)

Six candidates after filtering. CGC Economy $20, outbound pooled $12 total, return $24 pooled, supplies $1.50 each.

| Card | Capital | E[Profit] | σ | `s = EV − 0.5σ` | s/capital | Loss prob |
|---|---|---|---|---|---|---|
| A vintage holo | $46.50 | $75 | $40 | $55.0 | 1.18 | 0.15 |
| B vintage holo | $46.50 | $62 | $38 | $43.0 | 0.92 | 0.18 |
| C modern IR | $46.50 | $14 | $30 | −$1.0 | — | 0.55 |
| D modern IR | $46.50 | $9 | $29 | −$5.5 | — | 0.58 |
| E promo | $46.50 | $31 | $26 | $18.0 | 0.39 | 0.30 |
| F promo | $46.50 | $28 | $27 | $14.5 | 0.31 | 0.32 |

C and D fail eligibility (`s < 0`). Four candidates, budget $200 ⇒ **four cards at $46.50 = $186** (shipping pooled at four items). Plan: A, B, E, F — total EV $173, plan σ ≈ $62, plan `prob_loss ≈ 0.10`, 90-day turnaround. Selecting only A and B would leave $107 idle for a lower-EV use, so the builder reports both a "max EV" plan and a "max EV per dollar locked" plan when they diverge.

---

## 6. Population reports

### 6.1 Capture

`pop_snapshot` is append-only: `(card_key, grading_company, grade_bucket, observed_date)` unique, `population`, `spec_id`, `source_id`, `run_id`.

- **PSA:** public API `GET /pop/GetPSASpecPopulation/{specID}` (schema verified live in Phase 0), bearer token, one call per spec, cached 24h, batched nightly inside a token bucket. `spec_id` is resolved from `market_product` where `product_type='graded'` and `grading_company='PSA'`; unresolved specs are recorded as `data_quality_issue(kind='missing_source')` rather than guessed.
- **CGC / BGS:** no verified API. Labelled, low-frequency manual snapshots (`source_id='psa_pop_manual'`-style separate manual source), with the URL and capture date attached. Deliberately not automated against the web pages.
- Every snapshot is a **net** change since the last one: reclassifications and corrections move counts too, so growth is an estimate of new supply, not a count of cards mailed in.

### 6.2 Growth

Per grade bucket and overall:

```
g_window = (P_t − P_{t−w}) / max(P_{t−w}, 1)      w ∈ {30, 90, 365} days
g_annual = (1 + g_365)^(365/days_covered) − 1     only when ≥ 200 days of snapshots
```

Minimum-history rules: `g_30` needs ≥ 2 snapshots 25–35 days apart; `g_90` ≥ 2 snapshots 80–100 days apart; `g_annual` requires ≥ 200 days. Below that, the field is `NULL` with reason `insufficient_snapshot_history`, and the UI says "population growth not yet measurable — history starts <date>". A single snapshot is never turned into a trend.

### 6.3 Use inside `supply_scarcity`

Population growth enters as **one** of the supply inputs, weighted and capped:

| Signal | Weight within supply component |
|---|---|
| Listing depth change (`listing_snapshot`) | 40% |
| Population growth at grade 10 (if measurable) | 25% |
| Raw supply proxies (observation density, low-ask behaviour) | 20% |
| Set age / print-run context | 15% |

Caps: population contributes at most 25% of the supply component and at most 5% of total opportunity weight, and only when `g_90` is measurable with ≥ 2 snapshots. A card whose population doubled is not automatically "abundant" — grading submissions rise *because* demand rose, so the sign of the effect is genuinely ambiguous and the score says so (`notes: "population growth may reflect demand, not supply"`).

---

## 7. Photo-based condition analysis (CV)

### 7.1 Capture protocol

**Minimum viable set (required):** front and back, flat on a matte surface, diffuse light, no sleeve, card filling ≥ 80% of frame, camera parallel (no tilt beyond ~10°), ≥ 1600 px on the long edge, no flash.

**Optional but materially better:** an angled/raking-light shot at ~10–20° for surface defects, and a macro of each corner for both faces when the user is considering an expensive submission.

**Rejected at intake** (with the specific reason, not a generic failure): motion blur, blown highlights over > 5% of the card area, sleeve glare, card edges outside frame, resolution below threshold, non-card detected. Rejection is preferable to measuring a bad photo, because a confident centering number derived from a blurred edge is worse than "retake the photo".

### 7.2 Pipeline

```
images ──▶ quality gate ──▶ card detection (YOLO11) ──▶ boundary refine (SAM 2.1 tiny/small)
        ──▶ perspective rectify (4-point homography, OpenCV) ──▶ canonical 1000×1400 canvas
        ──▶ [centering] border detection on both faces
        ──▶ [defects]   corner crops · edge bands · surface analysis (raking light if present)
        ──▶ observations JSON ──▶ condition_analysis row
```

All stages run locally; SAM 2.1 (39M–224M params) and YOLO11 fit comfortably in 12 GB and run on demand, one at a time (see `SYSTEM_ARCHITECTURE.md §10`).

### 7.3 Centering measurement

1. Detect the **outer card boundary** (4 lines from the rectified image via Hough/contour + RANSAC).
2. Detect the **inner printed border** — the harder step, because it is design-dependent, can be off-centre by design on some promos, and has low contrast on dark cards. Where the inner border cannot be found with confidence, centering is **not reported**.
3. Sample the four border widths at multiple scan lines (≥ 20 per axis), take the **median**, and report the ratio per axis (`left/right`, `top/bottom`) as `55/45`.

**Sub-pixel caveat, stated in the UI.** Edge localisation carries roughly ±0.5–1 px error at 1000 px width, i.e. ±0.5–1 percentage point on a border ratio. Therefore:

- Ratios are reported to whole percent, never to decimals.
- `confidence` combines edge-fit residual, scan-line dispersion and rectification error; below threshold the measurement is marked invalid (`measurements_valid = 0`) and must be discarded rather than shown with a warning.
- The UI displays tolerance: *"56/44 ± 1.2% (front, left/right)"*. A card measured at 60/40 is genuinely near PSA's 10/90 tolerance boundary; a card measured 52/48 is not distinguishable from 50/50 by photograph, and the copy says so rather than implying false precision.

**Design centring is not a defect.** Cards whose printed border is intentionally off-centre (certain promos, some Japanese releases) are flagged by set metadata where known; CV cannot resolve this alone, which is another reason centering is an observation, not a verdict.

### 7.4 Defect detection by region

| Region | Method | Output | Reliability |
|---|---|---|---|
| **Corners** | 200×200 px crops of the four corners on both faces; whitening estimated by Lab-space clustering of near-white pixels outside the print area, plus a fine-tuned small CNN once labels exist (published work reports 78–83% on corner-*defect classification*, not grade prediction) | `{corner, face, whitening_area_pct, severity, confidence}` | Moderate for visible whitening; weak for wear that is colour-neutral |
| **Edges** | Border band along each side; whitening/chipping as above; edge-straightness deviation | `{edge, face, severity, length_pct, confidence}` | Moderate |
| **Surface** | Requires the raking-light shot. Glare mask first (any specular region is excluded, not analysed), then gradient/GLCM/texture deviations, plus line detection for print lines | `{region, type, severity, confidence}` | **Low.** Holofoil scratches, print lines and shallow dents are frequently invisible in ordinary photos; when only flat shots exist, the surface section reports "not assessed" |
| **Centering** | §7.3 | `{axis, ratio, tolerance, confidence}` | Moderate-good when borders are detected |

Model outputs are **observations with confidences**, never grades. Surface findings always carry the explicit caveat that a photo cannot substitute for inspection under magnification (CGC defines its Pristine 10 under 10× magnification, which is a useful reminder of what a phone photo is not).

### 7.5 Manual correction contract

CV is a first draft. Every measurement is user-overridable, and overrides are first-class data:

- **Card boundary:** four draggable corner handles; snapping to detected edges is optional and off by default when the user drags.
- **Inner border:** four draggable lines per axis; moving one re-derives the centering ratio and its confidence.
- **Defects:** add/remove boxes, choose type and severity, with the CV suggestion retained as `cv_original` alongside `user_value`.
- On save: `condition_analysis.measurements_valid = 1`, `defects` and `centering_*` hold the user's values, `model_versions` records which CV produced the draft, and `user_grade_probabilities` accepts the user's own distribution.
- **Override rate is a quality metric.** If users routinely move the detected border by more than 2%, the detector is miscalibrated and the disagreement rate appears on `/system/data-quality` rather than being silently absorbed.
- Overrides always win downstream: the grading economics use the user's centering, not the CV's.

---

## 8. What the grader must never output

**Banned constructs** (rejected by the response validator, not left to reviewer discipline):

| Banned | Why |
|---|---|
| "This card will grade a PSA 9" / "PSA 10 candidate" / "PSA 10 likely" | A photograph cannot establish a grade; the graders inspect physically |
| Any probability distribution without a validated ordinal model | Would be an invented number |
| "Expected grade: 9.4" | False precision and an unvalidated claim |
| Any numeric score presented as a grade equivalent ("87/100 grade") | Meaningless mapping |
| Gem-rate-derived probability for the user's own copy | Selected-sample fallacy |
| Reassurance phrasing ("looks clean, should gem") | Implies a guarantee |
| Anything about a card it did not measure (e.g. surface from flat photos only) | Claims evidence it does not have |

**Approved phrasing set** (the UI draws from this list; free-text model output is not used for grading surfaces):

- "Measured front centering: 56/44 left-right (±1.2%). Back centering could not be measured: inner border not detected."
- "Observed: possible whitening on the back top-left corner (severity: minor, confidence: moderate)."
- "Surface not assessed — no raking-light photo supplied. Holofoil scratches and print lines are not reliably visible in flat photographs."
- "Condition observations only. No grade prediction is available: no validated grade model exists for this card type."
- "Your entered estimate: PSA 10 25%, PSA 9 50%, PSA 8 20%, PSA 7 5% (user-supplied, not a model output)."
- "Population context: PSA 10 is 61% of this card's *submitted* population (n = 4,120). Submitters pre-screen, so this is not the probability that your copy will grade 10."
- "Insufficient photo evidence: 18% of the front surface is obscured by glare. Retake without direct light."

**Abstain reasons** (enumerated, stored in `condition_analysis.abstain_reason`): `no_grade_model`, `insufficient_photo_quality`, `surface_not_assessed`, `border_not_detected`, `card_not_identified`, `out_of_distribution_card_type`, `high_uncertainty`, `no_labelled_submissions`.

---

## 9. Validation and promotion

The CV pipeline and any grade model earn trust the same way forecasts do: out of sample, on the user's own outcomes, with the metrics stored rather than asserted.

### 9.1 Labels

`grading_submission_item.actual_grade` (filled when a submission returns) joined to `condition_analysis` captured *before* mailing. Every returned submission is a free label; this is the only unbiased-for-our-process sample available, and it doubles as the calibration set for the economics engine's centering assumptions.

### 9.2 Metrics

| Metric | Target to display a distribution |
|---|---|
| Labelled returned cards with usable photos | ≥ 50 (and ≥ 10 per grade bucket being predicted) |
| Within-one-grade accuracy, temporal hold-out | ≥ 0.75 |
| Exact-grade accuracy | reported, not gated (it will be modest) |
| Per-grade calibration slope (reliability regression) | 0.8–1.2 on the hold-out |
| Brier score / ordinal CRPS vs a base-rate-only model | must beat the base rate by a margin agreed before fitting |
| Abstention rate | reported, with its accuracy trade-off; a model that abstains 70% of the time is not useful even if accurate |

### 9.3 Promotion gate

A distribution may be shown **only** when all of: the labelled count is met; it beats the base-rate model on temporal hold-out CRPS; per-grade calibration is inside the band; the abstention path is implemented and tested; and the model card records training window, feature list, metrics and known failure modes. Otherwise `probability_model = NULL` and the UI shows observations plus the deterministic grade ladder.

Demotion is automatic: if rolling calibration drifts outside the band over 20 new labels, the model reverts to `retired` and the UI returns to observations-only without anyone having to remember to do it.

---

## 10. Component contracts

| Component | Input | Output | Refuses when |
|---|---|---|---|
| `grading/economics.py` | `card_key`, framing (`buy`/`hold`), tier, grade distribution or `None` | `grading_estimate` row | graded values missing for any grade in the ladder; raw price stale > 120 days; tier fee unverified > 90 days |
| `grading/distribution.py` | user probabilities, or model version | normalised `p_g` + provenance | sums outside tolerance; any bucket missing; model not promoted |
| `grading/submission_planner.py` | candidate items, budget, constraints | plan + per-item explanation | any candidate lacking distribution or values (excluded, with reason) |
| `grading/population.py` | `spec_id` | snapshots + growth | growth window not covered; spec unresolved |
| `grading/condition.py` | photo paths | `condition_analysis` row | quality gate fails; card not detected; border not found (partial output only) |

All five write rows; none of them mutate `price_observation`, `sale` or `pop_snapshot`. Recalculation is a new `grading_estimate` row, so a recommendation made last month can be replayed against the prices and fees that were actually visible at the time — which is the only way to tell later whether the advice was sound or merely lucky.
