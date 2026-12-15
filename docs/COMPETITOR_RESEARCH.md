# Competitor Feature Research

**Date:** 2026-12-07. Prices and feature sets are read from vendor pages during this research. Where a feature exists only in marketing copy and cannot be seen in documentation, it is labelled **claim**. Third-party comparison sites in this space are largely SEO-generated; they were used only where they agreed with a vendor page.

**Purpose:** the brief's Phase 0 required competitor feature research, and this document closes that gap. It answers three questions: what already exists, what a $0 local system can and cannot match, and where the honest differentiation is.

---

## 1. The competitive set is bigger than expected, and it is crowded at the low end

Three clusters:

| Cluster | Products | Typical price |
|---|---|---|
| Collection / portfolio trackers | Collectr, Dex, PriceCharting, TCGplayer app, Pokellector, TCGfish, Ludex, SlabStack (vendor POS) | $0–$8/mo |
| Price data, sold comps, market analytics | PriceCharting API, 130point, eBay Terapeak, TCGCSV, JustTCG, Scrydex, PokemonPriceTracker, PkmnPrices, Card Ladder, TCG MarketPulse, TCG Edge, CardPulse, Double Holo | $0–$50/mo |
| Signal / grading / "terminal" | SlabIndex, SetChase, Evo, Binder, TCGrader, GemRate, TAG, Arena Club, PokeSignal, PokeMiner, AltRare, TCGIndex, ChasingFoil, TCG Quant | $0–$25/mo |

Two entries matter more than the rest:

- **SlabIndex** ($9.99/mo, $19.99 Pro) is the only product in the market that is trying to be exactly what this project is: raw + slab prices, 18 ranked "signal" boards, grading EV from real population, portfolio verdicts, and — critically — **a published, timestamped, resolved track record** (531 resolved picks, 51.3% finished positive, 26.4% hit ≥+10%, mean +1.9%, 384 live). Those numbers are modest and that is exactly what makes them credible.
- **TCG MarketPulse** ($17.99/mo, $50 Elite) is the closest consumer analogue to a terminal: 23 dashboards, ~17 months of daily NM data, support/resistance, grading intelligence with PSA-10 multipliers and cross-grader arbitrage, graded-ROI after fees.

Everything else is a lookup, a tracker, or a scanner.

## 2. Capability matrix (a) portfolio P/L, (b) history depth, (c) graded vs raw, (d) grading ROI, (e) discovery/rankings, (f) social/creator, (g) news/catalyst calendar, (h) alerts, (i) forecast + published accuracy, (j) export/import, (k) Japanese

Legend: **Y** documented, **P** partial, **N** absent, **?** unverified.

| Product | Price/mo | a | b | c | d | e | f | g | h | i | j | k |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| Collectr | $0 / $4.99 | Y | Y 5y | Y | N | P | P | N | P | N | Y | P |
| TCGplayer app | $0 | P | P | N | N | P | N | N | **N** | N | P | P |
| PriceCharting | $0 / $6 / $49 | Y | Y | Y | Y | Y | N | N | Y | N | Y | Y |
| Card Ladder | $20 | P | Y to 2000 | Y | N | P | N | P | Y | P | ? | ? |
| ALT | fees / $15 | P | P | P | N | P | N | N | Y | P | N | P |
| Ludex | $4.99–24.99 | P | P | Y | N | P | N | N | ? | N | ? | ? |
| TCGfish | €49/yr | Y | Y 5y+ | Y | P | Y | N | N | Y | P | Y | Y |
| Dex | $3.99 | P | P | N | N | N | P | N | ? | N | P | **Y** |
| PSA app | $0 | P | P | Y | P | P | N | N | ? | N | ? | P |
| SlabStack | $29.99 | Y | N | P | P | N | N | P | N | N | Y | ? |
| GemRate | partner API | N | P pop only | P | P | P | N | P | N | N | P | ? |
| **SlabIndex** | $9.99 / $19.99 | Y | Y | Y | **Y** | **Y** | N | P | Y | **Y** | Y | Y |
| SetChase | $0 / $14.99 | P | Y | Y | Y | P | N | N | Y | P | Y | Y |
| Evo | $11.99 / $19.99 | P | N | P | Y | P | N | N | N | P | ? | ? |
| Binder | $7.99 | Y | Y | Y | N | P | N | N | Y | P | Y | ? |
| TCGrader | $9.99 / $19.99 | — | — | Y | Y | N | N | N | N | P | ? | ? |
| 130point | $0 / $17.99 | N | P ~20 mo | Y | N | N | N | N | N | N | N | N |
| Terapeak | $0 w/ Seller Hub | N | Y 3y | P | N | N | N | N | N | N | N | N |
| MarketPulse | $17.99 / $50 | P | Y 17 mo | Y | Y | Y | N | N | P | N | N | P |
| TCG Edge | $4.99 | Y | P 14d free | Y | N | P | N | N | Y | N | N | ? |
| Double Holo | $8.99 / $19.99 | P | P | P | Y | P | **Y** Reddit | N | Y | N | N | P |
| PokeSignal | free | N | N | N | N | N | **Y** creator | N | N | N | N | N |
| TCGIndex | free | N | N | N | N | Y | N | N | N | **Y** own picks | Y | N |

## 3. What is saturated (do not compete here)

1. **Scanning and cataloguing.** Collectr, Dex, Ludex, SetChase, Pokellector and TCGplayer all scan cards, and several scan whole binder pages or slabs. A local app cannot beat 14M-user training data on card recognition. We accept manual search and defer scanning.
2. **Price lookup.** Fifteen products will tell you what a raw card is worth. Mirroring that adds nothing.
3. **Per-card price charts.** Universal. What differs is depth (Collectr 5y, Card Ladder 2000→, MarketPulse 17 months).
4. **"AI summary of the day's videos."** PokeSignal and MarketPulse's PulseLine prove this is a prompt, not a moat.

## 4. What is genuinely thin (where an honest product can differentiate)

| Gap | Evidence | Our position |
|---|---|---|
| **Published, auditable forecast accuracy** | Only SlabIndex and TCGIndex publish resolved call ledgers. Every AI grading vendor publishes no accuracy figure at all; one (CardGrading.app) self-declares **zero** verified PSA returns, and PreGradeCards quotes two different figures (91% / 89%) on its own site. | The prediction journal is append-only by database trigger, and metrics exist only if computed out-of-sample. This is the primary wedge. |
| **Grading ROI from real economics, not a multiplier** | PriceCharting has a star heuristic; SlabIndex/SetChase/CardBroker do real math; PSA's own app owns the population data and deliberately does not do the math. | Fees by tier, both shipping legs, sale fees, upcharge risk, break-even grade, and a refusal to compute when graded values are missing. |
| **Discovery ranked by expected value** | Existing "rankings" are price-change boards (TCGfish indices, Collectr trending, PSA Top Movers, Ludex Hobby Trends). | Scanners return ranked candidates with an evidence drawer, not a leaderboard of things that already moved. |
| **Non-price alerts** | Everyone does price alerts. Population-change, conviction-change and concentration alerts exist in exactly one product (SlabIndex Pro). | Population growth is the most under-used supply signal; we snapshot it ourselves from PSA's API. |
| **News/catalyst calendar tied to price** | Set-release calendars are a content-site genre (ICS feeds, blogs), never integrated into a tracker. | Catalysts are first-class objects linked to cards, with confirmed/likely/rumour labels and a reason for each link. |
| **Creator accountability** | PokeSignal, TCG Tracker and PokeMiner extract mentions. Nobody scores creators against resolved prices with sample-size-aware statistics. | Creator prediction ledger with checkpoints at 7/30/90/180/365 days, shrinkage toward base rate, Wilson intervals. A 5-for-5 creator cannot outrank 120-of-200 by construction. |
| **Cross-source disagreement as a signal** | Double Holo does Reddit tone; AltRare does "hype %"; nobody surfaces "creators loud, Reddit silent, search flat, population jumped" as a named state. | Divergence flags instead of one blended number — more defensible, and it survives scrutiny. |
| **Japanese as a first-class market** | Only Dex, SetChase, TCGfish and SlabIndex treat JP as a separate priced market. Collectr's JP coverage is its most-cited failure. | Language is part of the card key from migration 001; JP sets are their own market, not a column on an English card. |
| **Data you actually own** | PriceCharting is the only cheap self-serve API and it has **no history**; TCGplayer and Cardmarket closed their APIs; Collectr and GemRate are gated partner programs. | The parquet lake is yours, portable, and readable by DuckDB. Export is trivial because the storage format is open. |

## 5. What a $0 local system cannot replicate — blunt list

1. **The transaction firehose.** TCGplayer's Market Price, Cardmarket's guide, Terapeak and 130point are proprietary aggregations of private sales. Everything we hold is a derivative of a derivative.
2. **Graded population counts at scale.** We can snapshot PSA's public API and read CGC/BGS web reports, but cross-grader history from 2022 (GemRate) is paid.
3. **Cert-level graded comps with outlier scrubbing.** Slab OCR + Best-Offer recovery + cert verification is a full-time data product.
4. **Any eBay data beyond a user export.** Sold history is gated, capped and not programmatically available to us.
5. **Unit volume and true liquidity.** Almost nobody sells it and nothing free has it. We substitute observation density and listing depth and *say so*.
6. **Ask-side depth / order books.** Cardmarket offers need a login; TCGCSV has no SKU-level pricing.
7. **Auction-house and Japanese marketplace data** (Goldin, Heritage, Fanatics, Snkrdunk, Mercari).
8. **Image recognition and slab scanning.**
9. **A 25-year history.** Ours starts 2024-02-08 for TCGplayer and "the day we started" for Cardmarket.
10. **A commercial licence to redistribute.** Local research only.
11. **Catalogue identity resolution at 80k cards × printings × variants × languages × graders** — the unglamorous thing every paid vendor actually sells.

## 6. Vendor claims we should treat as claims, not benchmarks

| Claim | Source | Status |
|---|---|---|
| "87% accurate prediction" | BinderAI | Internal, no method, no dataset published |
| "91% within ±1 PSA grade" vs "89% grade accuracy" | PreGradeCards | Two different figures on its own site |
| "98.7% match in blind study" | Digital Grading Co | Internal; one 21-card community test is the only external check found |
| "99.2%" | CardGrader.AI | No methodology |
| Grade distribution parity with PSA (Cohen's d = 0.032) | Arena Club / SSRN study (Jul 2026) | Measures *consistency*, not accuracy against ground truth |
| "Most accurate condition analysis available" | TAG Grading | Vendor assertion; DIG imaging is real, the comparative claim is not audited |
| AltRank / Galaxy Score | LunarCrush | Proprietary, unpublished weights; brand-level Pokémon topic only, no card-level product |
| "69% of picks finished higher, +13.3% avg at day 30" | TCGIndex | Self-reported but publicly scored — the right *format*, unverified numbers |
| "75.7% of 466 signals identified supply contraction" | TCG Quant | Self-reported |

The pattern is that **the products with the strongest claims publish the least evidence, and the one product that publishes evidence publishes modest numbers.** That asymmetry is the opportunity.

## 7. What we deliberately copy (interaction patterns, not assets)

| Pattern | Source of the pattern | How we use it |
|---|---|---|
| Universe → filter → view mode (table / chart / heatmap) → save → alert | TradingView, Finviz, Koyfin | Scanner results as a table with a heatmap view; saved screener becomes a watchlist |
| Watchlist-wide alerts (one rule, many symbols) | TradingView | Alert rules target a saved screener, not one card at a time |
| Relative-volume score instead of a raw count | Stocktwits message volume | Mention volume as a z-score against the card's own baseline, so a niche promo is not drowned by Charizard |
| Change in attention beats level of attention | Stocktwits watchers | Mention velocity, not totals |
| Grading ladder (raw → 8 → 9 → 10 with multiples) | SlabIndex, PriceCharting | Show the full ladder or show nothing — never a single PSA-10 number treated as the prize |
| Portfolio verdicts at the position level | SlabIndex Smart Analysis, PSA folder gain/loss | Recommendations are position-aware: owned vs not owned changes the answer |
| Refusal to grade a sleeved card / disagreeing photos | SetChase | Our CV grader abstains on bad capture rather than guessing |
| Public resolved track record | SlabIndex, TCGIndex | Encoded in the schema: `prediction` is append-only, `prediction_outcome` never rewrites it |

## 8. Pricing landscape (for the "should we ever pay for a source" question)

| Tier | Product | Cost | What it buys us |
|---|---|---|---|
| Free | 130point search, Terapeak (with Seller Hub), TCGCSV, TCGdex, Cardmarket files, GemRate web | $0 | everything we currently use |
| Cheap | PriceCharting Collector $6, PkmnPrices Pro $14.99, TCG Edge $4.99 | ≤$15/mo | graded prices, eBay solds, pop |
| Mid | PriceCharting Legendary $49, JustTCG Professional $49, PokemonPriceTracker Business $99 | $49–99/mo | history + eBay solds + bulk CSV |
| High | Scrydex $399, GemRate partner | unpriced/$399+ | deep metadata, cross-grader pop history |

None is enabled. Each is one adapter plus one key, so the decision stays reversible and is the user's.

## 9. Implications for this project

1. **Do not try to win on data breadth.** Win on accountability, evidence quality and the specific gaps in §4. The market has 25 products and none of them can tell you whether their own last prediction was right.
2. **The two features worth more than the rest:** the append-only prediction journal with published metrics, and grading economics computed from real fees and a real grade ladder. Both are cheap to build and expensive to fake.
3. **Scripted scanning, hot takes and "AI summaries" are commodity.** Refuse them as differentiators.
4. **Naming risk:** "cardbase" is three different products, "slabstack" is also construction software, "GemRate Labs" is not GemRate. Competitor references in this project must carry a URL.
5. **The biggest structural risk is not competition, it is data access** (`DATA_SOURCE_FEASIBILITY.md` §6). Every competitor above either owns a marketplace, owns a grader, or pays for a feed. We own neither, which is why the local lake and the honesty mechanisms are the product.
