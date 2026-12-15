# CardSignal AI — Project Specification

**Version:** 0.1 (Phase 0 deliverable)
**Date:** 2026-12-07
**Status:** Approved specification for Phase 1 build. Every claim about data access in this document is backed by `docs/DATA_SOURCE_FEASIBILITY.md`, which records whether a source was read from documentation or executed live during Phase 0.

---

## 1. What this is

CardSignal AI is a locally-hosted, desktop-first **market intelligence terminal for Pokémon TCG cards, graded cards and sealed product**.

It is not a collection tracker with AI bolted on. The primary artefact is a *research verdict*: a card, a direction, a horizon, a confidence, the evidence behind it, the evidence against it, and what would make it wrong. Collection management exists because position-specific advice ("grade this one, sell that one") requires knowing what you own and what you paid.

The WebP references attached to the project brief (TradingView, Koyfin, Finviz, LunarCrush, a single-card mobile insight screen, a Bloomberg-style terminal) are **visual and interaction references only**. No branding, layout file, icon set or proprietary asset is copied. What is borrowed is the *density and discipline*: tabular numbers, tight rows, colour reserved for meaning, no decoration that does not carry information.

## 2. The single hardest constraint

Pokémon card markets are **thin, irregular and stale**:

- A card may trade four times in a month, then not for nine weeks.
- "Market price" on a marketplace is an *aggregate of asking prices weighted by recent sales*, not a last-traded price. It is not a quote you can hit.
- The same card exists in many non-fungible variants (edition, holo pattern, language, promo stamp, error) that must never share a price series.
- Social "signal" is dominated by a handful of large channels whose recommendations are both cause and effect of price moves.

Everything in the design follows from this. Stock-market indicators are used **as descriptors of an irregular series with explicit staleness**, never as if they were computed on liquid daily bars. Confidence is bounded by data density. The system is allowed — and expected — to say *insufficient data*.

## 3. Goals and non-goals

### 3.1 Goals (v1)

| # | Goal |
|---|---|
| G1 | Build and own a local historical price database, sourced from sources that legitimately permit it, with per-observation provenance and quality flags. |
| G2 | Universal card identity that keeps languages, variants, conditions and grades separate. |
| G3 | Technical/statistical analysis of irregular series that is honest about staleness and liquidity. |
| G4 | Baseline-first forecasting with walk-forward evaluation, a permanent immutable prediction journal, and abstention when data is thin. |
| G5 | Evidence-linked opportunity scoring with risk and confidence held *separate* from opportunity. |
| G6 | Social/creator intelligence from sources that can be accessed legally, with prediction accountability for creators. |
| G7 | Grading economics: raw-vs-graded premium, fees, break-even grade, submission budgeting; CV condition *observations* without fake grade probabilities. |
| G8 | Collection/portfolio tracking with position-aware recommendations, plus paper trading that models fees, spreads and fill probability. |
| G9 | An AI analyst that answers from the database via tool calls and cites rows/URLs — never generating numbers from prose. |
| G10 | A UI that a researcher would actually keep open all day. |

### 3.2 Non-goals (explicitly out of scope for v1)

- Automatic buying, selling, bidding or listing on any marketplace.
- Bypassing logins, paywalls, CAPTCHAs, robots restrictions or rate limits.
- Reselling or republishing raw marketplace data as a product.
- Multi-user accounts, cloud sync, mobile apps (card-show mode is a responsive route, not a separate app).
- Live streaming price websockets.
- Any paid subscription dependency without explicit approval. **Total approved spend in v1: $0/month**, with two opt-in exceptions documented in the feasibility matrix (PriceCharting $49/mo, aggregator tiers) that stay switched off.
- Predicting exact prices on cards with insufficient history. The correct output is "insufficient data", not a number.

## 4. Product principles (the 25 rules, made operational)

Rules 1–5 of the brief ("never fabricate", "never present placeholder as complete", "distinguish demo from live", "never claim accuracy untested", "no guarantee of future returns") are enforced by **mechanism**, not by discipline:

| Rule | Mechanism |
|---|---|
| No fabricated data | Every price row requires `source_id`, `observed_at`, `price_kind`, `quality`. There is no code path that inserts a price without a source. A `synthetic` source exists only for unit tests and is rejected by the API layer when `APP_ENV != test`. |
| Demo ≠ live | `DATA_MODE` is a first-class row attribute (`live`, `imported`, `demo`). The UI renders a persistent badge from it. Demo datasets live in `data/demo/` and are named `*.demo.json`. |
| No untested accuracy claims | Model metrics are computed only by the backtest runner and stored in `model_version`. The UI reads stored metrics; it cannot display a metric that has not been computed on out-of-sample folds. |
| No invented confidence | Confidence is derived from `n_observations`, staleness, source agreement and model interval width via a documented function (`AI_MODEL_DESIGN.md §7`). It is never an LLM output. |
| Calculations ≠ explanations | Numeric fields are produced by Python/NumPy and persisted. The LLM receives them read-only, after the fact, and may only quote them. |
| No hidden downside | The report schema requires `contradicting_evidence[]` and `risks[]` to be non-empty or explicitly `[]` with a reason. A recommendation with an empty risk list is rejected by the validator. |
| Preserved predictions | `prediction` rows are append-only; a database trigger raises on UPDATE of price/model/feature fields. Revisions create a new row with `supersedes_id`. |
| Population ≠ probability | Any UI surface showing pop-report gem rates displays the selection-bias caveat inline, and the grading engine refuses to use pop rates as a raw-card gem prior. |
| Respect access | Each adapter declares `access_basis` (`official_api`, `official_download`, `public_rss`, `user_export`, `manual`) and `permitted_use`. An adapter without a declared basis does not run. |

## 5. Recommendation and score model (fixed for v1)

Two independent axes, never multiplied into one number:

**Opportunity score (0–100)** — weighted hypothesis, configurable in `config/weights.toml`:

| Component | Weight |
|---|---|
| Technical analysis | 25% |
| Supply & demand | 20% |
| Social sentiment | 15% |
| Fundamental analysis | 15% |
| Market momentum | 10% |
| News & catalysts | 10% |
| Historical comparisons | 5% |

**Independent axes** — `risk` (0–100, higher = worse), `confidence` (0–1), `data_quality` (0–100). An opportunity of 90 with confidence 0.3 is displayed as *"high score, weak evidence"* and cannot be labelled a buy.

**Coverage renormalisation:** when a component is unavailable (e.g. no social data for an obscure Japanese promo), its weight is redistributed proportionally across available components and `components_available` records what was used. The score is never silently computed as if the missing component were zero, and the UI shows the weight actually applied.

**Correlation guard:** `technical_strength` and `momentum` share inputs by construction (both read the price path). Their combined contribution is capped, and the pair is flagged `correlated: true` in the score breakdown so the double-counting is visible rather than hidden.

### 5.1 Recommendation categories (closed set)

`strong_research_candidate`, `potential_buy`, `early_opportunity`, `watchlist`, `hold_candidate`, `potential_sell`, `avoid`, `overvalued`, `potential_grading_opportunity`, `insufficient_data`.

Every recommendation payload requires: `why_identified`, `supporting_evidence[]` (each with source + timestamp), `contradicting_evidence[]`, `failure_modes[]`, `holding_period_days`, `entry_range`, `scenarios{bear,base,bull}`, `costs{fees,shipping,grading}`. The schema validator rejects incomplete payloads.

## 6. Scope of v1 (what "done" means)

v1 ships when, on the user's machine, with no paid keys:

1. The card catalogue is imported (EN + JA) and searchable, with variants distinct.
2. The price lake contains ≥60 days of continuously captured TCGplayer (via TCGCSV) and Cardmarket (via official files) observations, plus the 2024-02-08→present TCGCSV backfill, each row carrying source and timestamp.
3. A card page renders a real chart from that data with staleness shown, and technical descriptors computed with documented minimum-observation rules.
4. The prediction journal contains real walk-forward forecasts for the cards with enough history, with baselines beside them and honest abstentions elsewhere.
5. Scanners run on real data and return rows that link to evidence.
6. Grading calculator works from real raw and graded prices where available, and refuses where they are not.
7. The collection and paper-trading modules operate on user-entered cost basis.
8. The AI analyst answers the brief's example questions using tool calls, and says "I don't have data for that" when it does not.
9. `PROGRESS.md` records what is verified live vs. what is still a stub — with no stubs presented as features.

Anything not meeting that bar is listed as not-built in `PROGRESS.md`. Stage 1–12 sequencing is in `DEVELOPMENT_ROADMAP.md`, ordered around the two questions the product answers (Buy Radar, Grading Radar).

## 7. Glossary (used consistently across all docs)

| Term | Meaning |
|---|---|
| `card_key` | Universal identity: `{lang}:{set_id}:{local_id}:{variant}` e.g. `en:sv03.5:001:holofoil` |
| Observation | One (source, product, timestamp, price_kind, value, currency) row |
| `price_kind` | `aggregate_market`, `aggregate_low`, `aggregate_trend`, `sale`, `ask`, `estimate`, `manual` |
| Staleness | Days since the last observation for that product |
| Liquidity score | Derived from sale frequency, dispersion and listing depth — never from assumed volume |
| Abstention | A first-class forecast outcome meaning "insufficient or unstable data" |
| Live / imported / demo | Provenance class of any dataset shown in the UI |
| Verified | A Phase 0/1 check executed against the real endpoint, with output recorded in `PROGRESS.md` |

## 8. Document map

| Doc | Question it answers |
|---|---|
| `DATA_SOURCE_RESEARCH.md` | What each source actually is, what it gives, what it costs, what its terms say |
| `DATA_SOURCE_FEASIBILITY.md` | Which sources we will actually use, what we verified by execution, gaps and legal risk |
| `COMPETITOR_RESEARCH.md` | What already exists in the market, what a $0 local system cannot match, and where the honest differentiation is |
| `SYSTEM_ARCHITECTURE.md` | How the system is built, run and extended |
| `DATABASE_SCHEMA.md` | The data model, invariants and indexes |
| `AI_MODEL_DESIGN.md` | Forecasting, features, evaluation, abstention, LLM boundary |
| `TECHNICAL_ANALYSIS_DESIGN.md` | Indicators and pattern detection on irregular series |
| `SOCIAL_INTELLIGENCE_DESIGN.md` | Ingestion, extraction, creator accountability |
| `GRADING_ENGINE_DESIGN.md` | Grading economics and CV conditions analysis |
| `UI_DESIGN_GUIDE.md` | Visual language, layout, components |
| `DEVELOPMENT_ROADMAP.md` | Ordered build plan with exit criteria |
| `PROGRESS.md` | What is built, what is verified, what is blocked |
