# Data Source Research

**Date:** 2026-12-07. Every row marked **[verified live]** was executed against the real endpoint during Phase 0 and the result is reproducible; everything else is read from vendor documentation or third-party reporting and is marked with its confidence. Where a source's documentation contradicts observed behaviour, the observation wins and both are recorded.

---

## 0. Summary of the state of the ecosystem

Three things dominate the design:

1. **The two primary marketplace APIs are closed to new applicants.** TCGplayer: *"We are no longer granting new API access at this time"* (`docs.tcgplayer.com/docs/getting-started`, and a Sept 2026 seller blog post announcing re-certification of existing keys). Cardmarket: *"Currently, we are not accepting applications for access to the Cardmarket API"* (`help.cardmarket.com/en/cardmarket-api`). Any integration design that assumes either is available to a new developer is dead on arrival.
2. **The obvious open card API is dying.** `pokemontcg.io` is deprecated: no new registrations, existing keys work only through 2027-03-01, migrate to Scrydex. **[verified live]** A request to `api.pokemontcg.io/v2/cards?pageSize=1` on 2026-12-07 returned **HTTP 500** — the API is already unreliable and must not be a bootstrap dependency.
3. **eBay sold data, the ground truth for "what it actually traded at", is paywalled behind a Limited Release partnership.** Marketplace Insights (the 90-day sold-listings API) states it is *"restricted and not open to new users"*. The legacy Finding API was decommissioned 2025-02-04. The Browse API returns **active listings only**.

The consequence: a legitimate free stack exists, but it is built on **daily snapshot files and public reports we persist ourselves**, not on historical price APIs. The database we accumulate is the asset.

---

## 1. Card metadata

### 1.1 TCGdex — **primary metadata source** ✅

- Base `https://api.tcgdex.net/v2/{lang}/...`; endpoints `/cards`, `/cards/{id}`, `/sets`, `/sets/{set}/{localId}`, `/series`, plus lookup lists (`/rarities`, `/illustrators`, `/types`).
- Languages: `en, fr, es, es-mx, it, pt, pt-br, pt-pt, ja, zh-cn, zh-tw, ko, th`. Japanese is a first-class language with partial coverage.
- **[verified live]** `GET /v2/en/cards/swsh3-136` → HTTP 200, 3,054 bytes, returning:
  `{"id":"swsh3-136","localId":"136","name":"Furret","illustrator":"tetsuya koizumi","rarity":"Uncommon","set":{"id":"swsh3","name":"Darkness Ablaze","cardCount":{"official":189,"total":201}},"variants":{...},"image":"https://assets.tcgdex.net/en/swsh/swsh3/136"}`
- Includes `illustrator` (essential for the fundamental-analyst module), `variants{normal, reverse, holo, firstEdition}`, and `pricing{cardmarket, tcgplayer}` blocks.
- No published hard rate limit; FAQ asks for local caching for bulk use. Self-hostable: `tcgdex/cards-database` ships a Dockerfile + compose (MIT).
- **Known defects to design around:** the project's own FAQ documents wrong marketplace IDs, two printings mapped to the same external listing, and missing pricing for old EX/Full Art; one commit corrected ~2,600 Cardmarket IDs, and crossed holo/non-holo IDs were reported in Aquapolis/Skyridge (issues #906, #2325). → Pricing from TCGdex must be stored with a `mapping_confidence` and be overrideable.

### 1.2 `PokemonTCG/pokemon-tcg-data` (GitHub) — seed only

Frozen JSON snapshot: `sets/en.json` + `cards/en/{setId}.json`, ~20.6k English cards, **no prices**, no JP, no explicit licence file. Useful as an offline identity cross-check, not as a source of truth.

### 1.3 `cardcorpus/pokemon-card-dataset` — multilingual fallback

CC-BY-4.0, ~223k cards / 2,244 sets / 323,887 variants / 915,703 cross-language links / 495 artists, static JSON at `pokemon.cardcorpus.com/v1/index.json`. The only plausible source of **cross-language variant linkage** (EN↔JA↔ZH), which the universal identifier needs. Treat the claimed counts as vendor-claimed until we ingest and count.

### 1.4 Japanese specifics

- Official `pokemon-card.com/card-search/` — searchable, no API, no bulk export, terms not read → assume restrictive, do not scrape.
- `limitlesstcg.com/cards/jp`, `serebii.net/card/japanese.shtml`, `artofpkm.com` — fan databases useful for release-date and set-code verification by hand.
- **Modelling rule:** Japanese sets are not translations of English sets — different card counts, different numbering, earlier release, and cards that never get an English printing. Language is part of the set key, not a column on an English card.

---

## 2. Market pricing

### 2.1 TCGplayer — no API, but daily snapshots are obtainable

| Aspect | Finding |
|---|---|
| Official API | Closed to new developers. Current version is v1.39.0; pricing endpoints (`/pricing/product/{ids}`, `/pricing/group/{groupId}`) return **current** values only — there is no historical endpoint, and no date parameter anywhere in the contract |
| Terms | ToS: *"You agree not to crawl, scrape or spider any of our websites without express permission"*; Community Guidelines prohibit repeated scripted hits. robots.txt is permissive (`Crawl-Delay: 10`, `Allow: /`) — **robots.txt is not permission; the ToS governs** |
| Bot protection | No Cloudflare/Akamai challenge observed in a 2026 third-party probe (plain CloudFront). Treat as time-varying; we do not scrape TCGplayer directly regardless |

**TCGCSV** (`tcgcsv.com`) — free, unofficial, openly-run mirror of TCGplayer's product-level prices:

- `GET https://tcgcsv.com/tcgplayer/3/groups` → category 3 = Pokémon. **[verified live]** HTTP 200, 43,296 bytes, 222 groups, e.g. `{"groupId":24955,"name":"ME07: Flowing Fists","publishedOn":"2027-02-06T00:00:00"}` — confirming future-set metadata is present.
- `GET https://tcgcsv.com/tcgplayer/3/{groupId}/products` and `.../prices` → product-level `market/low/mid/high` per **printing**.
- **[verified live]** `https://tcgcsv.com/last-updated.txt` → `2026-12-06T20:05:18+0000` (daily ~20:00 UTC refresh).
- **Daily archives: LIVE.** `https://tcgcsv.com/archive/tcgplayer/prices-YYYY-MM-DD.ppmd.7z` — a ranged GET of the 2025-01-01 archive returned **HTTP 206 with a valid 7z signature** (`37 7a bc af 27 1c`) on 2026-12-07, and 2026-06-01 likewise. This resolves the single most contested fact in the research: the archive is served, not withdrawn. History goes back to **2024-02-08**, ~2–4 MB/day, ~1 GB total. The docs page itself is live and asks users to sync once per 24h and not to pull the archive repeatedly — we will do one bulk backfill, then daily appends.
- FAQ: *"How do I get permission to use TCGCSV? You don't. Permission is implicit"*; storing to disk is explicitly encouraged.
- **Schema limits:** product-level aggregates only. No condition/SKU breakdown, no graded prices, no eBay solds, no volume in units.

### 2.2 Cardmarket — **free official daily downloads** ✅

- API 2.0 exists but is closed to new applicants, restricted to professional sellers, OAuth 1.0a, 30,000 requests/day, and its `priceguide`/`productlist` endpoints were deprecated 2024-06-05. Domain migrates `api.cardmarket.com` → `apiv2.cardmarket.com` with a 2026-05-01 deadline.
- Since June 2024 the **price guide and product catalogue are public downloads**, no key:
  - `https://downloads.s3.cardmarket.com/productCatalog/priceGuide/price_guide_6.json` (game id 6 = Pokémon)
  - `.../productCatalog/productList/products_singles_6.json`, `products_nonsingles_6.json`
- **[verified live]** ranged GET → HTTP 206, `application/json`, well-formed:
  `{"version":1,"createdAt":"2026-12-07T01:29:50+0100","priceGuides":[{"idProduct":271439,"idCategory":52,"avg":171.75,"low":120,"trend":187.12,"avg1":null,"avg7":null,"avg30":null,"avg-holo":null,"trend-holo":3.93}]}`
  Note `avg1/avg7/avg30` are **null** in the current file — the rolling averages we hoped for are not populated, which makes our own daily snapshotting the only route to history.
- Currency EUR, condition EX+ semantics on `low`, one `idProduct` per card with separate normal/holo families → **must be mapped per-variant with care** (§5).

### 2.3 PriceCharting — paid, no history, unapproved

- Legendary plan $49/mo is the only one with API access; ~1 call/second.
- `https://www.pricecharting.com/api/product?t=TOKEN&id=...`; prices are integer pennies; card columns are **grade-based** (Ungraded, Grade 7/8/9/9.5, PSA 10, BGS 10, and newer CGC/SGC/TAG/ACE 10s).
- **Docs state plainly: "Historic prices and historic sales are not supported."** Charts are web-only.
- Licence: internal use; no redistribution.
- **Decision:** not used in v1 (paid + no history + semantics that don't map to TCGplayer). Its role is a *manual cross-check* if the user later subscribes.

### 2.4 eBay — sold data gated

- **Browse API:** active listings only; 5,000 calls/day default; Buy APIs in production are *"intended for eBay partners only"* via the Partner Network application.
- **Marketplace Insights API** (`/buy/marketplace_insights/v1_beta/item_sales/search`): *"listings that have ended or been completed in the last 90 days"* — exactly what we need, and *"restricted and not open to new users at this time"*. Production quota unpublished.
- **Finding API:** decommissioned 2025-02-04.
- Scraping `_sold=1` violates the User Agreement and is increasingly bot-walled.
- **Decision:** v1 accepts **user CSV exports** (eBay Seller Hub / Terapeak exports) and manual entry through an import wizard. This is the legitimate route the brief explicitly allows.

### 2.5 Collectr — gated application, no perpetual archive

Official partner API exists (`getcollectr.com/api`, Swagger `PARTNER/1.0.0`), credit-metered: catalog search 2 credits, product 10 (+5 for grading data), monthly reset. Terms: approval at Collectr's sole discretion, and on termination *"you must delete any Collectr Content in your possession or control."* That clause is incompatible with the project's core requirement (a permanent local history), and the app's own 5-year price history is a consumer PRO feature, not an API guarantee.
**Decision:** do not integrate in v1. Revisit only if the user obtains a written exception.

### 2.6 Aggregators that *do* license history (all paid, all off by default)

| Service | Free tier | Paid | History | Notes |
|---|---|---|---|---|
| JustTCG | 1,000 calls/mo, non-commercial | $19 / $49 / $149 | yes | Best licensing posture: storing price points explicitly allowed, no maximum retention |
| Scrydex (successor to pokemontcg.io) | none | $29 / $99 / $399 credits | `price_history?days=` | `X-Api-Key` + `X-Team-ID`; history costs 3 credits |
| PokemonPriceTracker | 100 credits/day | $9.99 / $99 | TCGplayer daily from ~Jan 2025; eBay solds on top tier | Cheapest route to graded/eBay data |
| PkmnPrices | free tier | $14.99 | eBay solds + population | Vendor marketing; verify before trusting |

These are documented so the user can switch one on deliberately later. **None is enabled in v1.** The architecture treats them as ordinary adapters, so enabling one is a config change plus a key.

---

## 3. Grading population data

| Source | Access | History |
|---|---|---|
| **PSA** | Public report at `psacard.com/Pop`, updated daily. Public API with bearer auth (`api.psacard.com/publicapi`). **[verified live]** `swagger.json` → HTTP 200, 15,561 bytes; paths: `/pop/GetPSASpecPopulation/{specID}`, `/cert/GetByCertNumber/{certNumber}`, `/cert/GetImagesByCertNumber/{certNumber}`, `/order/GetProgress/{orderNumber}`, `/order/GetSubmissionProgress/{submissionNumber}` | **None published.** Growth must come from our own periodic snapshots |
| **CGC** | Public population report by category/set; no verified API or CSV | none |
| **Beckett (BGS)** | Public pop report; no verified API or CSV; tiers intermittently "sold out" | none |
| **GemRate** | API covering PSA/BGS/SGC/CGC; population-history endpoint with daily series from **2022-01-01**, trailing 3-year window | yes — but **history excluded from basic plans**, contact for access; no public price list |

**Decision:** PSA via the public API per spec ID (requires a PSA account; whether a free account suffices is **unverified** and must be tested in Stage 4). CGC/BGS via low-frequency, terms-respecting manual/labelled capture. GemRate is the documented upgrade path if population-growth modelling proves valuable.

**Methodological constraint (from the brief, and correct):** a gem rate is the share of *submitted* cards that graded top-tier. Submitters pre-screen. It is not the probability that a random raw card gems. The engine will never use pop rates as a raw-card prior.

### 3.1 Grading fees and selling costs (as researched; **re-verify at submission time**)

| Grader | Tiers (published) | Turnaround |
|---|---|---|
| PSA | Bulk ~$31.99 (club, 15-card min, availability varies); Value $39.99; Standard $59.99; Priority $79.99; Express $199; Super Express $349 | 20–110 business days by tier |
| CGC | Bulk $17 (25 min, ≤$500); Economy $20 (≤$1,000); Standard $55 (≤$3,000); Express $100; WalkThrough $300; Unlimited $300 + 1% FMV | 2–150 working days |
| BGS | Base $14.95 (no subgrades) / $17.95 (subgrades); Standard $34.95 | 45–90+ business days |

Shipping is real money: PSA's own postage chart (updated 2025-08-29) lists e.g. 1–4 items at $19.99 (≤$2,000 insured) or $34.99 (≤$12,500). Selling fees: eBay 13.25% on the portion up to $7,500 for trading-card categories; Facebook shipped orders 10% (min $0.80). PSA may upcharge a submission to a higher service tier if declared value is exceeded — no fixed overage fee.

---

## 4. Social, video and news

### 4.1 YouTube — the best free signal, with a hard quota

- Data API v3: default 10,000 units/day. **`search.list` now has its own bucket of 100 calls/day**, each costing 1 unit (the "100 units inside the 10k pool" figure in older tutorials is out of date). `videos.list`, `commentThreads.list`, `channels.list`, `playlistItems.list` = 1 unit each; `captions.list` = 50; `captions.download` = 200.
- Practical shape: spend ≤100 searches/day on a curated keyword/channel list; hydrate everything via `videos.list` (50 IDs per call); pull comments only on high-signal videos.
- **ToS:** may not build metrics that replace or provide data unavailable via the API; if presented alongside other sources it must be clearly distinguished. Simple arithmetic is fine; derived scores (sentiment/hype) require the **derived-metrics amendment**. Stored data must be deleted within 30 days when the user revokes authorization. Quota extensions require a Compliance Audit.

### 4.2 Transcripts — no official path

`captions.download` requires the channel owner's OAuth; third-party videos 403. The workable route is `youtube-transcript-api` (MIT) or `yt-dlp --write-auto-subs`, both of which hit the undocumented `timedtext` endpoint and are **blocked from most datacenter IPs**; they work from a residential connection (~89% success in one benchmark). YouTube's Terms prohibit automated access without written permission.

**Decision:** transcripts are used as an **internal enrichment layer on the user's own machine**, never redistributed: we persist extracted signals (card mentions, stance, quoted span ≤25 words, timestamp link) and not the transcript body. The UI links to the video. This is a deliberate, documented risk accepted by the user, not an oversight — see the risk register in `DATA_SOURCE_FEASIBILITY.md §6`.

### 4.3 Reddit — approval required, and the window is closing

- Free tier 100 QPM per OAuth client, but **explicit approval is now required**; OAuth mandatory; commercial use needs a written agreement; no Reddit content on ad-bearing surfaces; content deleted on Reddit must be deleted here; Reddit recommends deleting stored user content within **48 hours**.
- Reported migration (secondary sources, treat as unconfirmed): no new public-API requests after 2026-10-31, unregistered apps lose access 2027-01-12, free public Data API closes **March 2027**, RSS support ended 2026-11-13.
- Public `.json` endpoints and Pushshift are not viable (Pushshift is moderator-only; bulk dumps stopped).

**Decision:** apply for approved access in Phase 0→Stage 7 (free, slow). Until approved, Reddit appears only as **link-out + Google News index entries**, with no stored content. Long-term fallback: a Devvit app, or drop Reddit to link-only.

### 4.4 X / Twitter, TikTok, Instagram

- **X:** free tier is effectively write-only (100 reads/month); pay-per-use ≈ $0.005 per post read. Not a free source.
- **TikTok Research API:** academic/non-profit institutions only; commercial users explicitly ineligible.
- **Instagram Graph:** accounts you manage; Hashtag Search requires Public Content Access, 30 unique hashtags per rolling 7 days, no Stories.

**Decision:** out of scope for v1. The UI shows these as "unavailable — no legitimate free access" rather than silently ignoring them, so the absence of signal is visible.

### 4.5 Discord — free and clean

Bots via OAuth2 install only; 50 req/s global; reading message content needs the privileged `MESSAGE_CONTENT` intent (self-toggle below 10,000 unique users since 2026-06-10). Self-bots prohibited.

**Decision:** ship a CardSignal Discord bot as an *opt-in signal source* for servers the user controls, using slash commands and reaction tagging so signal arrives structured rather than as passive scraping of member chatter.

### 4.6 Google Trends

Official Trends API is **alpha, application-only**, no published quotas; when granted it gives rolling 5 years with consistently scaled values. `pytrends` is unofficial, unmaintained (last release April 2023), frequently 429s, and returns only relative interest.

**Decision:** apply for alpha access; do not make it a dependency. A weekly low-volume `pytrends` pull for a small term list is acceptable as a cosmetic trend line, clearly labelled unofficial.

### 4.7 News and RSS **[verified live]**

| Source | Endpoint | Result |
|---|---|---|
| PokéBeach forum feed | `https://www.pokebeach.com/forums/forum/-/index.rss` | HTTP 200, 45,818 bytes, `application/rss+xml` |
| Google News RSS | `https://news.google.com/rss/search?q=pokemon+tcg&hl=en-US&gl=US&ceid=US:en` | HTTP 200, 118,094 bytes, `application/xml` |
| Pokémon official | `pokemon.com/us/pokemon-news`, `tcg.pokemon.com/en-us/news/` | HTML only, no RSS/API found → daily polite poll |
| PokéGuardian / Serebii | sites live; first-party feed URLs not verified | optional |

Google News RSS gives headline + link only; the article body must be fetched from the publisher and linked out. Store title/URL/date/source/entities, plus a ≤2-sentence excerpt with attribution.

---

## 5. Identity and mapping (the part that silently ruins databases)

**Universal key:** `card_key = {lang}:{set_id}:{local_id}:{variant}` (`en:sv03.5:001:holofoil`), with optional `stamp` and `promo_source`. `local_id` is a **string** (`007`, `TG05`, `GG12`, `SVA001`, `1a`). Secret rares legitimately exceed `printedTotal` while remaining inside `total`.

Marketplace IDs are held as *mappings*, never as identity:

| Marketplace | Granularity | Consequence |
|---|---|---|
| TCGplayer | one `productId` per **printing** (`subTypeName`: Normal / Holofoil / Reverse Holofoil / 1st Edition Holofoil / 1st Edition Normal) | map `(card_key, variant) → productId` |
| Cardmarket | one `idProduct` per **card**, with parallel normal/holo families in flat fields | map `(card_key) → idProduct` + variant-family selector |
| PriceCharting | one `id` per product with grade-based columns (`loose-price` = ungraded, `manual-only-price` = PSA 10, `new-price` = graded 8/8.5) | never equate `loose` with NM market |
| eBay | free-text titles | match by set+number+grade parsed from title, with confidence |

Known traps, all of which get an explicit column or an override table rather than a silent guess:

1. Cardmarket's "holo" family on modern cards behaves like TCGplayer's *Reverse Holofoil*, not *Holofoil* — do not join on printing names.
2. WotC-era 1st Edition/Unlimited are separate products on Cardmarket but often one product with two subtypes on TCGplayer → mapping is lossy; mark `mapping_confidence='low'` and exclude from indices.
3. Free feeds contain wrong/duplicated external IDs at scale (documented in TCGdex issues). Every mapping carries `verified_at` and `confidence`.
4. TCGplayer USD vs Cardmarket EUR — store currency per row, convert only at read time with a stored FX rate and a visible date.

---

## 6. AI and ML tooling (capability check for the user's hardware)

RTX 3060 12 GB + 16 GB RAM: the GPU is not the constraint, **system RAM is**. Plan one foundation model resident at a time.

| Model | Params | Licence | Practical cost |
|---|---|---|---|
| `chronos-bolt-tiny/mini/small/base` | 9M / 21M / 48M / 205M | Apache-2.0 | CPU-viable; base ≈1–2 GB VRAM (arithmetic, not vendor-published) |
| `amazon/chronos-2` | 120M | Apache-2.0 | covariates/multivariate zero-shot |
| TimesFM 2.5 | 200M | Apache-2.0 | ≈1.2–1.8 GB VRAM |
| TimesFM 2.0 | 500M | Apache-2.0 | **≥8 GB VRAM or ≥16 GB RAM**; quantile heads *uncalibrated*; requires contiguous context |
| TimesFM 3.0 | — | **non-commercial only** | excluded |
| Moirai 1.1/2.0 | 13M–311M | **CC-BY-NC-4.0** | excluded from any non-research use |
| Lag-Llama | ~2.45M | Apache-2.0 | stale (last substantive work 2024) |

Library state: `chronos-forecasting` 2.3.2, `statsmodels` 0.15.0 (`SARIMAX` handles gaps via its `missing=` policy), `statsforecast` 2.1.1 (benchmark battery), `mlforecast` 1.1.0 (conformal intervals built in), `darts` 0.48.1, `sktime` with `ConformalIntervals`, `MAPIE` 1.6.0 (with exchangeability tests), LightGBM `objective='quantile'`, XGBoost `reg:quantileerror`, CatBoost `Quantile`. TA: **TA-Lib 0.8.x (maintained)** over `pandas-ta` (0.4.71b0 beta, maintainer warns of discontinuation) and `finta` (dead since 2021). Backtesting: `vectorbt` 1.2.1 for fast sweeps, custom event-driven harness for illiquid fills (backtrader is frozen since 2023).

**What the collectibles literature actually shows** (this shapes the model plan more than any framework choice): in fine art, *hedonic/cross-sectional* features dominate and deep sequence models are the **worst** family; in sneakers random forests beat OLS only modestly with inflated R²; in trading cards, a "surprisingly accurate" SVR result was traced to cheap, near-constant-price cards, MTG trend classification hit 61%/52% (fails to beat baseline for rares), and "soaring price" events occur in only ~1–2% of cards per period (severe class imbalance). LEGO studies disagree wildly on base returns (1.20% vs 11%/yr) but agree that **event-driven repricing** (set retirement) is where predictability lives, with gradual adjustment.

**Conclusion for design:** forecast cross-sectionally with tabular GBMs and quantile heads plus event features; use univariate TSFMs as ensemble members and sanity checks; expect MASE ≈ 1 versus naive; monetise **ranking** with calibrated probabilities, not point accuracy.

### 6.1 Local LLM

Ollama with an 8B-class instruct model (e.g. Qwen2.5/Qwen3-8B Q4) fits in ~6–7 GB VRAM and leaves headroom for a browsable UI; embeddings via a small local model (bge-m3 or nomic-embed-text) for RAG over reports and news. No cloud LLM in v1; the analyst must work offline.

### 6.2 Computer vision for grading

Measurable from photos: **centering** (corner detection → homography → inner/outer border ratio), visible corner/edge whitening, obvious creases. Not reliably measurable: holofoil scratches, print lines, shallow dents, gloss — the defects that decide 9 vs 10. Published quantitative results are limited to corner-defect classification (78% VGG-16 on 4,744 crops from 593 sports cards; 83% DenseNet in the follow-up) — *not* end-to-end grade prediction. No large public labelled Pokémon defect dataset exists; the one public centering dataset covers 320 listing photos, drawn from listings already shortlisted as grading candidates (selected sample). No peer-reviewed PSA/CGC inter-rater agreement study was found.

**Conclusion:** the grader ships **measurements + observations + abstention**, with grade probabilities only where a validated ordinal model exists. Local models that fit 12 GB and are useful as components: SAM 2.1 (39M–224M), YOLO11 (detection/segmentation), GroundingDINO (+Grounded-SAM-2) for prompted region finding, DINOv2 (ViT-S 21M / B 86M / L 300M) and CLIP ViT-B/32 or L/14 for similarity — all for *finding and describing*, none for grading.
