# Data Source Feasibility Matrix

**Phase 0 verdict document.** This is the go/no-go record. It states what we will use, what we will not, what was *executed* rather than read, and what is still uncertain. `DATA_SOURCE_RESEARCH.md` holds the evidence; this file holds the decisions.

---

## 1. Verification log (what was actually executed, 2026-12-07)

| # | Check | Command target | Result | Meaning |
|---|---|---|---|---|
| V1 | TCGCSV daily archive backfill | `tcgcsv.com/archive/tcgplayer/prices-2025-01-01.ppmd.7z` (ranged GET) | **HTTP 206**, 4,096 bytes, valid 7z magic `37 7a bc af 27 1c` | **Historical TCGplayer product prices ARE obtainable** from 2024-02-08. Resolves the contested "archive withdrawn" claim — the archive is served. |
| V2 | TCGCSV archive, second date | `...prices-2026-06-01.ppmd.7z` | HTTP 206, 2,048 bytes | Not a one-off cache; the archive is systematic. |
| V3 | TCGCSV freshness | `tcgcsv.com/last-updated.txt` | `2026-12-06T20:05:18+0000` | Daily ~20:00 UTC refresh confirmed. |
| V4 | TCGCSV Pokémon set list | `tcgcsv.com/tcgplayer/3/groups` | HTTP 200, 43,296 B, 222 groups, incl. `ME07: Flowing Fists` published 2027-02-06 | Category 3 = Pokémon confirmed, incl. future sets → release-date catalyst data. |
| V5 | Cardmarket official price guide | `downloads.s3.cardmarket.com/.../price_guide_6.json` (ranged) | **HTTP 206**, `application/json`, `createdAt: 2026-12-07T01:29:50+0100` | Free official EUR price data, refreshed daily. `avg1/avg7/avg30` come back **null** → history must be self-captured. |
| V6 | TCGdex metadata | `api.tcgdex.net/v2/en/cards/swsh3-136` | HTTP 200, 3,054 B, includes `illustrator`, `variants`, `set.cardCount`, `rarity` | Primary metadata source works with no key. |
| V7 | pokemontcg.io | `api.pokemontcg.io/v2/cards?pageSize=1` | **HTTP 500** | Deprecated API already failing. **Must not** be a bootstrap dependency. |
| V8 | PSA public API schema | `api.psacard.com/publicapi/swagger.json` | HTTP 200, 15,561 B; paths `/pop/GetPSASpecPopulation/{specID}`, `/cert/GetByCertNumber/{id}`, `/cert/GetImagesByCertNumber/{id}`, `/order/GetProgress/{id}`, `/order/GetSubmissionProgress/{id}` | Population *and* submission-progress data exist behind a bearer token. |
| V9 | PokéBeach RSS | `pokebeach.com/forums/forum/-/index.rss` | HTTP 200, 45,818 B, `application/rss+xml` | Free news feed. |
| V10 | Google News RSS | `news.google.com/rss/search?q=pokemon+tcg` | HTTP 200, 118,094 B, `application/xml` | Free discovery/index layer. |
| V11 | tcgdex price-history repo | `api.github.com/repos/tcgdex/price-history` | HTTP 200 | A partial third-party daily history backfill exists (MIT). |

Not executed in Phase 0 (no credential exists yet): YouTube API calls, Reddit approved access, PSA authenticated call, eBay sandbox, Ollama model pull. Each has an explicit Stage 1–11 verification task in `DEVELOPMENT_ROADMAP.md` and an entry in `PROGRESS.md`.

---

## 2. The matrix

Legend — **Use**: ✅ v1 user / 🔶 v1, optional-gated / ⏸ deferred / ❌ rejected. **Access**: official API / official download / public RSS / user export / manual. **Hist**: can we obtain history, and how. **Cost**: v1 dollars.

| Source | Use | Access basis | Metadata | Raw prices | Graded prices | Sold comps | Volume | Population | Hist | Cost | Key limitation |
|---|---|---|---|---|---|---|---|---|---|---|---|
| **TCGdex** | ✅ | official API (free, no key) + MIT self-host | ✅ name, set, number, rarity, illustrator, variants, images | ✅ per-printing current | ❌ | ❌ | ❌ | ❌ | current only | $0 | documented ID-mapping defects |
| **Cardmarket data files** | ✅ | official public download | ✅ catalogue + set/product map | ✅ EUR avg/low/trend + holo family | ❌ | ❌ | ❌ | ❌ | **self-snapshot daily** | $0 | EUR; `avg1/7/30` null; EX+ semantics |
| **TCGCSV** | ✅ | public mirror (permission implicit, storage encouraged) | ✅ products per group | ✅ per-printing market/low/mid/high | ❌ | ❌ | ❌ (no units) | ❌ | **archive 2024-02-08 → present (V1)** | $0 | no condition/SKU split, no graded, no volume; derived from TCGplayer — legal posture §6 |
| **pokemontcg.io** | ❌ | deprecated | — | — | — | — | — | — | — | — | returns 500 today; dies 2027-03-01 |
| **pokemon-tcg-data (GitHub)** | 🔶 | frozen JSON | ✅ EN only | ❌ | ❌ | ❌ | ❌ | ❌ | snapshot | $0 | no licence statement |
| **cardcorpus** | 🔶 | CC-BY-4.0 static JSON | ✅ EN/JA/ZH + cross-language links | ❌ | ❌ | ❌ | ❌ | ❌ | snapshot | $0 | unverified counts |
| **tcgdex/price-history** | 🔶 | MIT GitHub | — | partial daily | ❌ | ❌ | ❌ | ❌ | 2022→, EN/FR only | $0 | unfinished project; use as sanity backfill only |
| **TCGplayer API** | ❌ | closed to new devs | — | current only | ❌ | ❌ | ❌ | ❌ | none | — | no history endpoint at all |
| **eBay Browse API** | 🔶 | official, production = partners | ✅ listings | asks only | ❌ | ❌ | ❌ | ❌ | live only | $0 | no sold data |
| **eBay Marketplace Insights** | ❌ (apply) | Limited Release, "not open to new users" | ✅ | ✅ | ✅ | ✅ 90-day | ✅ | ❌ | 90 days | — | gated; needs Partner Network approval |
| **eBay CSV / Terapeak export** | ✅ | **user export** | ✅ | ✅ | ✅ | ✅ | ✅ | ❌ | as exported | $0 | manual, title-matched |
| **CompsAPI** | ✅ | official API (free key) | ✅ card number, set, grader, grade per row | ❌ | ✅ sold slabs, per grader/grade | ✅ eBay sold, 90-day window on free | ❌ | ❌ | 1095 days on paid tiers | $0 (100 req/mo) / $9/mo | one request per card; free quota is small; terms allow storing and showing inside our own product, not bulk redistribution |
| **PriceCharting (public pages)** | ✅ | public web page, no key | ✅ card number in the heading | ungraded | ✅ Grade 7-9.5 + PSA 10, current value | ❌ | ❌ | ❌ | current only | $0 | values are the guide's own, not sales; one page per card; read at a human pace |
| **PriceCharting (API)** | ⏸ | paid API | ✅ | ungraded | ✅ grade columns | ❌ | yearly | ❌ | **none** (documented) | $49/mo | no history; grade semantics ≠ TCGplayer |
| **Collectr** | ❌ | gated application | ✅ | ✅ | ✅ | partial | ? | ❌ | app-only, not contractual | — | must delete data on termination → incompatible with permanent local history |
| **PSA pop report + public API** | ✅ | official API w/ bearer (account) | ✅ spec IDs | ❌ | ❌ | ❌ | ❌ | ✅ per spec | **self-snapshot** | $0 (verify account tier) | spec-ID lookup, no published history |
| **CGC pop report** | 🔶 | public web | ✅ | ❌ | ❌ | ❌ | ❌ | ✅ | self-snapshot | $0 | no verified API/CSV; low-frequency labelled capture only |
| **BGS pop report** | 🔶 | public web | ✅ | ❌ | ❌ | ❌ | ❌ | ✅ | self-snapshot | $0 | same; tiers intermittently unavailable |
| **GemRate** | ⏸ | paid API | ✅ | ❌ | ❌ | ❌ | ❌ | ✅ 2022→, 3-yr window | ready-made | unknown | history not in basic plans |
| **YouTube Data API** | ✅ | official, free quota | ✅ | ❌ | ❌ | ❌ | views/likes | ❌ | since ingest | $0 | 100 `search.list`/day; derived-metric policy |
| **Transcripts (youtube-transcript-api / yt-dlp)** | 🔶 | undocumented public endpoint | — | — | — | — | — | — | since ingest | $0 | ToS risk; blocked on datacenter IPs; signals only, never stored text |
| **Reddit Data API** | 🔶 (apply now) | approval required | ✅ | ❌ | ❌ | ❌ | ✅ | ❌ | recent only | $0 | closing window (reported Mar 2027); 48h retention guidance |
| **X / Twitter** | ❌ | paid only | — | — | — | — | — | — | — | $0.005/post read | free tier is write-only |
| **TikTok** | ❌ | academic only | — | — | — | — | — | — | — | — | commercial users ineligible |
| **Instagram** | ❌ | managed accounts only | — | — | — | — | — | — | — | — | no public search |
| **Discord** | 🔶 | bot, own/authorized servers | ✅ | ❌ | ❌ | ❌ | reactions | ❌ | since install | $0 | privileged intent for content |
| **Google Trends** | ⏸ (apply alpha) | alpha application | relative interest | — | — | — | — | — | 5-yr rolling if granted | $0 | no absolute volumes |
| **PokéBeach RSS (V9)** | ✅ | public RSS | ✅ | ❌ | ❌ | ❌ | ❌ | ❌ | since ingest | $0 | forum-shaped feed |
| **Google News RSS (V10)** | ✅ | public RSS | ✅ headlines+links | ❌ | ❌ | ❌ | ❌ | ❌ | since ingest | $0 | headline + link only |
| **pokemon.com / tcg.pokemon.com** | ✅ | official site, polite poll | ✅ release dates | ❌ | ❌ | ❌ | ❌ | ❌ | since ingest | $0 | no RSS |

---

## 3. What this means, in plain terms

### 3.1 What we CAN build honestly today, for $0

1. **A real price history.** TCGplayer product-level daily prices back to 2024-02-08 via the TCGCSV archive (V1/V2), then daily appends. Cardmarket EUR daily via official files (V5), snapshotted from day one. That is roughly 22 months of daily English-market price data on first run plus everything we accumulate after.
2. **A real card catalogue** with illustrator, rarity, set, release date and variants (V6), plus Japanese coverage and cross-language linkage.
3. **Real population data per PSA spec**, snapshotted over time to derive growth (V8).
4. **Real news and release-date catalysts** (V9/V10 + official site + TCGCSV future set groups, V4).
5. **Real YouTube discovery and engagement metrics** within 100 searches/day, and transcripts as an internal-only enrichment layer.

### 3.2 What we CANNOT do, and must not fake

| Gap | Why | What the product does instead |
|---|---|---|
| **True sold-transaction prices at scale** | eBay solds are gated; TCGCSV/TCGdex give aggregates only | Shows `aggregate_market` as an *aggregate*, labelled as such, with no pretence it is a last-trade price. Real solds arrive through user CSV import. On the card page, "last sale" is `null` — not a synthetic number. |
| **Volume in units** | No free source reports units sold | **No volume indicators.** The brief forbids inventing volume, so "sales volume" panels show *listing counts* and *price-observation counts* (which we do have) and explicitly label volume as unavailable. |
| **Graded prices** | PriceCharting is paid and history-free; PSA pop ≠ price | Graded prices exist only from user CSV imports until a source is chosen. Grading economics refuse to run without them. |
| **Candlesticks** | No transaction-level data ⇒ no OHLC | Line/step charts of aggregates only. Candlestick mode is disabled with an inline explanation. |
| **Reddit/X/TikTok sentiment** | Access gated or paid | Reddit: approval applied for; X/TikTok/IG: shown as "no legitimate free access" — visible absence, not hidden absence. |
| **Historical social mention series** | APIs return recent windows | We start accumulating on day one; before that, `mention_history_depth_days` is displayed honestly and social scores are marked `low_confidence`. |
| **Grade probability from photos** | No labelled dataset, no inter-rater study, surface defects invisible | Measurements + observations + abstention; user-entered probabilities accepted and stored as user input. |

### 3.3 Consequences for the roadmap

- **Catalogue coverage (Stage 1) is not blocked** and can start immediately on TCGdex.
- **Market data was the critical path** and is now live: daily snapshots plus the 2024-02-08→present backfill. Every day not captured is a day of history permanently missing, so nothing in the build order may pause it.
- **Social (Stage 7) starts with YouTube only**; Reddit arrives when approval does.
- **Forecasting (Stage 5) must start with baselines**, because with ~22 months of daily aggregates the naive/ETS baselines will be hard to beat — which the collectibles literature predicts and which we will report rather than hide.
- **Grading (Stage 3)** ships the economics engine before the CV, because economics needs no labelled dataset — and because the grading radar is half the product, not a late module.

---

## 4. Blockers and their mitigations

| ID | Blocker | Severity | Mitigation | Owner action needed |
|---|---|---|---|---|
| B1 | TCGplayer prices are derived/second-hand under TCGplayer's ToS; redistribution is not licensed | **High (legal)** | Personal, local, non-redistributed research use only; `permitted_use='local_research'` on every adapter; no public hosting of the app; attribution everywhere; one-command switch to Cardmarket-only | None now; **do not publish this instance or its data** |
| B2 | TCGCSV archive could change or be withdrawn (research conflicted; verified live today) | High | Archive downloader is resumable and idempotent; when it fails, we still have daily capture; snapshot checksum recorded per file | None |
| B3 | eBay sold data unavailable | High | CSV import wizard; no sold-dependent metric ships as "live" | User supplies exports from their own account |
| B4 | Reddit approval pending / possible 2027 closure | Medium | Apply now; link-out-only fallback; Devvit fallback | User approves the Reddit application |
| B5 | Transcript access is a ToS-violating automated fetch | Medium (legal) | Internal-only ingestion, extract signals + ≤25-word quote, never store or display transcript bodies; off by default behind a clearly labelled toggle | User decides whether to enable |
| B6 | PSA API account tier unknown; spec-ID mapping needed | Medium | Test with the user's account in Stage 4; fall back to labelled manual snapshots | User has/creates a PSA account |
| B7 | TCGdex pricing ID defects | Medium | `mapping_confidence` + override table; cross-check against TCGCSV prices and quarantine disagreements | None |
| B8 | Free-source; every source can rate-limit | Medium | Per-source token bucket, exponential backoff, circuit breaker, `source_health` row visible in UI | None |
| B9 | 16 GB RAM ceiling for local models | Low | One TSFM at a time, Chronos-Bolt-small/base default, sequential job queue | None |
| B10 | Collectr's data-deletion clause | Low (we don't use it) | Documented; revisit only with written exception | None |
| B11 | Pop-report gem-rate misuse | Medium (correctness) | Hard-coded refusal to use pop rates as raw-card priors; inline caveat | None |

## 5. Cost summary

| Item | v1 | Optional later |
|---|---|---|
| All sources above | **$0** | — |
| PriceCharting Legendary | — | $49/mo |
| JustTCG Starter→Professional | — | $19–49/mo |
| PokemonPriceTracker Business (eBay solds + graded) | — | $99/mo |
| Scrydex | — | $29+/mo |
| X pay-per-use, 20–50 account watchlist | — | ~$20–50/mo |
| Hosted transcript API | — | ~$1.4–10 per 1k transcripts |
| Local stack (Python, Postgres/SQLite, Ollama, Chronos, OpenCV) | $0 | — |

**Nothing paid is enabled without the user's explicit approval.** Each optional item is a single adapter + a config key, so enabling one is a deliberate, reversible act.

## 6. Risk register (legal / ethical)

1. **Derived data (B1) is the real exposure**, not scraping: we never hammer a marketplace, we consume files a third party publishes. If TCGplayer presses the point, the correct response is to stop using TCGCSV and rely on Cardmarket's official files + user exports. The app is architected so that is a config change, not a rewrite.
2. **No authentication bypass.** No CAPTCHA solving, no paywall circumvention, no login sharing. Where access requires approval (eBay Insights, Reddit, GemRate, Collectr), the product treats "not approved" as "not available".
3. **Respect robots + declared basis.** Every adapter declares `access_basis` and `permitted_use`; the scheduler refuses adapters without them.
4. **Attribution and link-out** for every third-party claim (news, video, Reddit, price source) — required by schema, not by convention.
5. **Deletion obligations.** Reddit content honouring deletions on a short cycle; YouTube-derived data purged within 30 days of revoked authorization; both implemented as scheduled jobs, not manual steps.
6. **This is not investment advice.** Every recommendation carries downside scenarios, transaction costs and an explicit non-guarantee statement; prediction accuracy is only ever reported as measured out-of-sample.
