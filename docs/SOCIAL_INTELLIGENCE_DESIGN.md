# Social Intelligence Design

**Phase 0 design document.** Ingestion, extraction, aggregation, creator accountability, manipulation flagging, retention obligations, and how social data enters the opportunity score (weight: **15%**).

Governing principle: social attention is among the least reliable inputs here and the easiest to fake. It is capped, decays, and is **disabled rather than estimated** when evidence is thin.

---

## 1. Scope

In scope: YouTube discovery/metadata/comments and opt-in transcript enrichment; Reddit once approved; news/RSS as context; an optional Discord bot in user-authorized servers; creator prediction tracking; manipulation **pattern** flagging.

Out of scope, shown as unavailable rather than omitted (an empty panel with a reason is acceptable; a panel filled from a proxy of real attention is not):

| Platform | Reason | UI state |
|---|---|---|
| X / Twitter | Free tier effectively write-only (100 reads/month); pay-per-use ~$0.005/post read | `no_free_access` |
| TikTok | Research API is academic/non-profit only | `no_free_access` |
| Instagram | Graph serves managed accounts only; no public search | `no_free_access` |
| Unauthorized Discord servers | Bot install requires OAuth2 consent | `not_connected` |
| Google Trends | Official API alpha-only; `pytrends` unofficial, unmaintained | `unofficial_only` |

---

## 2. Signal model: what "social momentum" means

| Component | Definition | Now | After accumulation | Unmeasurable |
|---|---|---|---|---|
| Mention level | Independent items mentioning `card_key` in window `w` | partial | yes | absolute reach |
| Mention velocity | 7-day count vs trailing 90-day baseline (z) | no | yes, ≥90 days | unique-user reach |
| Independent sources | Distinct creators/platforms after dedupe | partial | yes | lurkers, private groups |
| Stance mix | Share of buy/sell/grade/hold/avoid, weighted | partial | yes | silent readers' intent |
| Engagement quality | Views, likes, comments, ratio sanity | **yes** | yes | watch-through, saves |
| Sentiment trend | Weighted sentiment change across windows | partial | yes | off-platform sentiment |
| Credibility-weighted mentions | Mentions weighted by `creator_scorecard.shrunk_accuracy` | no | yes, ≥90 days | real-money positions |
| Cross-platform breadth | Platforms mentioning the card | no (YouTube only) | yes if Reddit approved | X/TikTok/IG by design |
| Attention→price lead/lag | Event-study CAR around spikes | no | yes: ≥90 days history + ≥200 events total | causality |

### 2.1 The honesty mechanism: `mention_history_depth_days`

```
platform_depth_days = today - MIN(social_item.published_at)     -- per platform
card_depth_days     = today - MIN(social_mention.created_at)    -- per card
history_depth_days  = MIN(platform_depth_days, card_depth_days)
```

Stored as `social.history_depth_days` in `feature_snapshot.features` and returned by every social API response.

| Depth | Status | Effect on score |
|---|---|---|
| `< 30` | `insufficient_history` | component excluded; weight redistributed |
| `30–89` | `provisional` | included, clamped to `50 ± 15`, flagged in `rationale` |
| `≥ 90` | `estimated` | full range, still capped (§12) |
| `≥ 180` and ≥30 card mentions | `baseline_ready` | velocity z-scores enabled; lead-lag if event criteria met |

The UI reads "social history: 12 days (provisional)". No confident momentum number is derived from twelve days of YouTube.

---

## 3. Sources and schedule

| Source | Adapter | Basis | Cadence | Retention |
|---|---|---|---|---|
| YouTube Data API v3 | `youtube_api` | official API, free quota | hourly, budget-guarded | item metadata + derived signals |
| Transcripts | `youtube_transcripts` | internal endpoint, **opt-in** | on demand | signals + ≤25-word quote only |
| Reddit Data API | `reddit_api` | official, approval required | hourly once approved | **≤48h**, deletions honoured |
| Google News RSS | `news_rss` | public RSS (verified HTTP 200) | 15 min | headline/link/≤2-sentence excerpt |
| PokéBeach RSS | `news_rss` | public RSS (verified 200, 45,818 B) | 15 min | same |
| pokemon.com / tcg.pokemon.com | `pokemon_official` | polite daily poll | daily | announcements |
| Discord | `discord_bot` | bot in authorized servers | event-driven | structured messages |

Every run writes `ingestion_run`; failures set source health and appear in `/system/sources`.

---

## 4. YouTube ingestion

### 4.1 The binding constraint is searches, not units

`search.list` has its **own bucket: 100 calls/day, 1 unit each**. Everything else draws on 10,000 units/day: `videos.list`, `commentThreads.list`, `channels.list`, `playlistItems.list` = 1; `captions.list` = 50; `captions.download` = 200 and works only for channels we own — never usable here.

Design consequences: **channel tracking never uses search** (poll each channel's uploads playlist `UU…` via `playlistItems.list`, 1 unit per 50 uploads); search is reserved for discovery and topic sweeps.

### 4.2 Daily budget allocator

```python
DAILY = {"search_calls": 100, "units_pool": 10000}
PLAN  = {"keyword_sweeps": 45, "new_creator_probe": 25,
         "reply_harvest": 12, "discretionary": 12, "reserve": 6}
```

A persisted ledger (`data/api_quota.yaml`, atomic rewrite) reserves before each call and reconciles from quota errors. It fails closed: an unreadable ledger skips jobs rather than guessing.

Sweep queries (user-editable): `pokemon cards to buy now`, `pokemon tcg market watch`, `undervalued pokemon cards`, `pokemon cards to grade`, `pokemon sealed investing`, `pokemon card price spike`, `pokemon market crash`, `[set] pull rates`, `[set] chase cards`. Each runs at most once per 24h with `publishedAfter` set to the last successful run, bounding pagination to 1–2 pages.

### 4.3 Hydration and comments

- `search.list` returns ids; hydrate with `videos.list` in batches of **50** (`part=snippet,statistics,contentDetails`). 600 new videos/day ≈ 12 calls ≈ 12 units.
- Refresh `views/likes/comments` for 14 days after publication, then freeze.
- Comments: top 40 videos by engagement plus every mention-producing video; ≤2 pages each (`order=relevance`, 100/page); comment bodies are extraction input only — the persisted output is `social_mention`.

### 4.4 Quota accounting (typical day)

| Job | Calls | Units | Bucket |
|---|---|---|---|
| Keyword sweeps (45, 1 page) | 45 | 45 | search (45/100) |
| New-creator probes (25) | 25 | 25 | search (70/100) |
| Reply harvest (12) | 12 | 12 | search (82/100) |
| Channel uploads (60) | 60 | 60 | pool |
| Video hydration (600/50) | 12 | 12 | pool |
| Channel metadata (40) | 1 | 1 | pool |
| Comment sampling (40×2) | 80 | 80 | pool |
| **Total** | **235** | **235** | ≈2.4% of pool |

### 4.5 Backoff and exhaustion

403 `quotaExceeded`/429 → backoff 1/2/4/8 min (cap 60), then skip for the UTC day and record `exhausted_at`. Five consecutive failures ⇒ degraded.

**Degradation is visible:** top-bar freshness pill ("YouTube: quota exhausted, last sync 14:02"), per-panel item staleness, and `score_snapshot.rationale.social_status='stale'`. No interpolated or estimated counts are ever produced to fill the gap.

---

## 5. Card mention extraction

### 5.1 Pipeline

```
title + description + transcript segments + pinned/sampled comments
  → normalise (unicode, whitespace, number forms) → segment
  → candidate spans (alias dictionary + pattern grammar)
  → catalogue matching (name, local_id, set, illustrator)
  → disambiguation (set/number/variant/context)
  → confidence (§5.3) → stance (§6)
  → social_mention (quote ≤25 words, timestamp, extractor, confidence)
```

Rules first, LLM second: the dictionary/grammar pass is deterministic and testable; the LLM handles only `ambiguous` spans and stance. Every row records `extractor` (`rules-v1`/`llm-v1`), so regressions are attributable.

### 5.2 Ambiguity

```yaml
# config/social_aliases.yaml
"moonbreon":         {card_key: "en:swsh7:215:holofoil"}
"charizard base":    {card_key: "en:base1:4:holofoil"}
"shining charizard": {card_key: "en:neo4:107:holofoil"}
"that charizard":    {resolve: "ambiguous"}
```

Resolution order:

1. Explicit set or number in the sentence ("Umbreon VMAX 215/203") → 0.90.
2. Item-level context (title/description/set named elsewhere) → 0.75.
3. Exactly one variant of that name mentioned → 0.70.
4. Japanese-language item → prefer the `ja:` card with the same local id.
5. Otherwise **do not guess**: record in `unresolved`, create no `social_mention`.

`Charizard` alone never becomes a card; `Charizard ex` resolves only to a printing group until set/number narrows it. "PSA 10 Charizard Base" targets the raw `card_key`, with the grade recorded in `reason_text` — never used to invent a graded price series.

### 5.3 Confidence

```python
conf = base + set + number + variant − ambiguity
# base: 0.60 exact | 0.45 partial | 0.35 nickname
# set 0.15 | number 0.15 | variant 0.05 | ambiguity −0.20
conf = clamp(conf, 0.0, 0.95)   # text is not identity: never 1.0
```

`≥ 0.70` to store a mention; `≥ 0.85` to create a `creator_prediction`; below 0.70 goes to a review queue.

### 5.4 Extraction output schema

```json
{
  "item_id": "youtube:dQw4w9WgXcQ",
  "extractor": "rules-v1",
  "extractor_confidence": 0.82,
  "mentions": [{
    "card_key": "en:swsh7:215:holofoil",
    "extracted_name": "Moonbreon",
    "match_confidence": 0.88,
    "match_method": "alias+set_context",
    "stance": "buy",
    "sentiment": 0.6,
    "context_quote": "the Moonbreon is still the safest long hold in this set",
    "timestamp_seconds": 412,
    "predicted_price": null,
    "predicted_timeframe_days": null,
    "reason_text": "cited print scarcity and steady demand",
    "evidence_url": "https://www.youtube.com/watch?v=...&t=412s"
  }],
  "unresolved": [{
    "extracted_name": "that Charizard",
    "context_quote": "that Charizard is overhyped",
    "reason": "no set/number/printing"
  }]
}
```

### 5.5 Golden set

150–300 hand-labelled items stratified across single-card deep dives, listicles, market updates, sealed videos, negatives (openings/gameplay), and adversarial cases (sarcasm, "don't buy", sponsor reads, a card named only in a negative context).

Ship gates are **targets until measured**: precision ≥0.90 on `match_confidence ≥0.85` is required before mentions may feed creator predictions; until recorded, mentions display but do not feed scorecards.

---

## 6. Stance classification

### 6.1 Taxonomy (closed set, matches `social_mention.stance`)

| Stance | Meaning | Example |
|---|---|---|
| `buy` | positive purchase recommendation | "I'd be buying these here" |
| `sell` | exit/avoid-holding recommendation | "time to move these" |
| `grade` | recommends grading | "worth sending in" |
| `hold` | hold, no new purchase | "hold what you have" |
| `avoid` | says not to buy / overhyped | "overhyped, don't buy" |
| `neutral` | descriptive | "prices moved sideways" |
| `unclear` | insufficient/contradictory | "we'll see" |

The brief's acid test: **"this card is overhyped and should not be purchased" is `avoid`, never `buy`.** Keyword sentiment fails because "overhyped" looks topical and "purchase" looks like intent.

### 6.2 Rules vs LLM

| Decision | Owner | Why |
|---|---|---|
| Card identity | rules + catalogue (LLM only for ambiguous spans) | deterministic, auditable |
| Whether a recommendation exists | rules (imperative/hedge/modality grammar), LLM confirms | precision first |
| Which stance | **LLM**, constrained to taxonomy, must return the supporting quote | needs negation/condition/sarcasm reading |
| Sentiment magnitude | derived from stance + modifiers | blocks invented precision |
| Acceptance | validator: quote must contain the card span and a stance cue | blocks hallucinated labels |

Negation/hedging rules: negation scope within a clause ("not", "don't", "never", "avoid", "stay away", "overhyped", "trap", "bagholder", "exit liquidity") flips or voids a positive cue; "if it drops below $200 I'd buy" → `buy` marked conditional and excluded from directional accuracy; past/hypothetical ("should have bought in 2021") → `neutral`; third-party reporting ("everyone says buy") → `neutral` with attribution; obvious sarcasm → review queue on rule/LLM disagreement.

### 6.3 Validation gate (hard rule)

```yaml
# config/social_validation.yaml
stance_classifier:
  version: stance-rules-1
  dev_set_size: 212
  per_class_precision: {buy: 0.0, sell: 0.0, grade: 0.0, hold: 0.0, avoid: 0.0}
  macro_f1: 0.0
  validated_at: null      # null => not validated
  gate_open: false
```

While closed: stance labels display as *unvalidated*; `creator_prediction` rows are still recorded (evidence preserved); `creator_scorecard` is **not published**; social component clamped to `50 ± 10`. Opening requires per-class precision ≥0.85 for `buy`/`sell`/`avoid`, macro-F1 ≥0.75 held-out, and a documented confusion matrix. `avoid` **recall** is reported alongside precision, because under-detecting bearish calls systematically inflates apparent bullish consensus.

---

## 7. Aggregation into per-card metrics

Computed by `derive.features` into `feature_snapshot.features` under `social.*`; every value is recomputable, no schema change.

### 7.1 Independence

| Rule | Implementation |
|---|---|
| Reposts don't count | `social_item.is_repost`/`duplicate_of` when near-duplicate ≥0.9 (MinHash on normalised text) or re-upload |
| Same-creator cap | max **1** independent mention per creator per card per 24h; extras stored with `independent=0` |
| Same person, two platforms | creator resolution (§8.1) collapses a video and its Reddit post into one source |
| Listicles | weight divided by `log2(list_length)` |
| Overlapping transcript | merge segments, keep strongest quote |

`social.independent_source_count_30d` — not raw mention count — is what most surfaces display.

### 7.2 Velocity vs level

- Levels: `mentions_7d`, `mentions_30d`, `independent_sources_30d`.
- Velocity: `z = (mentions_7d − mean_weekly_90d) / (std_weekly_90d + 1)`, `null` (not zero) below 13 weeks of history.
- Zero history then five mentions is **not** z = ∞: reported `emerging` with `baseline_thin=true`, score contribution halved rather than saturated.

### 7.3 Engagement weighting (anti-gaming)

```python
engagement_weight  = log1p(views) * (0.5 + 0.5*engagement_quality) * exp(-age_days/14)
engagement_quality = clamp((likes + 2*comments) / (views + 1) / 0.05, 0, 1)
```

| Anomaly | Rule | Action |
|---|---|---|
| Implausible like rate | `(likes+comments)/views > 0.25` | weight ×0.3, `suspect_engagement` |
| Views, no likes, new channel | views >1000, likes = 0, channel <30d | weight ×0.2 |
| Channel <30 days | `channels.list.publishedAt` | weight ×0.4, `new_channel` |
| Unverified reach | subs <500, views >200k | flagged, weight ×0.5 |

### 7.4 Sentiment aggregation (not a naive mean)

```python
weighted     = Σ(w_i * s_i) / Σ(w_i)              # w_i = engagement_weight * credibility_i
disagreement = 1 - |Σ(w_i * sign(s_i))| / Σ(w_i)
adjusted     = weighted * (1 - 0.5*disagreement)
```

`s_i`: buy +1, grade +0.6, hold +0.2, neutral 0, sell −0.7, avoid −1, unclear excluded. `credibility_i = 0.5 + 0.5*shrunk_accuracy` when a scorecard exists, else 0.5, never above 1.0. Single creator capped at 25% of weight. Under 3 independent sources → `low_evidence` and clamp (§12).

### 7.5 Attention → price lead/lag (design, not a claim)

Runs only when `history_depth_days ≥ 90` and the card has ≥3 spikes:

1. Spike = `mentions_7d` z > 3 with ≥4 independent sources.
2. Align `daily_bar.agg_market` at t = 0.
3. `CAR(t)` vs the same-set index over `[−30,+30]`.
4. Classify: `led` (CAR >+5% in `[+7,+30]`), `coincident` (±5% in `[−3,+3]`), `lagged` (move in `[−30,−1]`), `none`.
5. Report the class distribution, median CAR, and the survivorship caveat (we only track cards that got mentioned).

No causality is implied. Label: "attention vs price, historical co-occurrence (n = N events)". Under N = 200 universe-wide, the panel says "not yet measurable" and shows the rows.

---

## 8. Creator intelligence

### 8.1 Identity resolution

`creator` is keyed `(platform, handle)`; cross-platform merges need: an explicit self-link (confidence 0.9), identical display name + avatar hash (0.75), or a user override (1.0). **Anything else is not merged** — false merges corrupt scorecards, which is worse than duplicates. Every merge records method and confidence; unmerging is supported.

### 8.2 Prediction extraction

Required: `card_key` at `match_confidence ≥0.85`; `stance` in buy/sell/grade/hold/avoid; `published_at`; `evidence_quote` (≤25 words) + deep-linked `evidence_url`.

`target_price` and `timeframe_days` are optional and **never invented**: "could double by summer" stays in `reason_text`.

Excluded: card in thumbnail with no spoken stance; past/hypothetical statements; sponsor reads (flagged via `creator.sponsorship_disclosures` and phrases like "thanks to", "sponsored by", "use code"); "cards to watch" with no direction.

### 8.3 Price at publication

```sql
price_at_publication = last agg_market observation with observed_date <= published_at
price_asof           = that observation's date
price_staleness_days = published_at::date - price_asof
```

No observation within 14 days before publication ⇒ `NULL`, prediction marked `unevaluable` — recorded for accountability, excluded from accuracy. Never backfilled with today's price.

### 8.4 Checkpoints

`eval.creator_predictions` appends one `creator_prediction_eval` row per horizon (7/30/90/180/365d):

| Field | Computation |
|---|---|
| `price_then` | `price_at_publication` |
| `price_now` | last `agg_market` at/before `published_at + horizon`; `data_sufficient=0` if >21 days stale |
| `return_pct` | `(price_now/price_then) − 1`, signed by stance (sell/avoid score positively when price falls) |
| `market_index_return_pct` | overall index, same window |
| `card_index_return_pct` | the card's own set index, same window |
| `direction_correct` | sign agreement; `NULL` when `data_sufficient=0` |
| `target_reached` | only when `target_price` exists |

Benchmarking against **both** market and same-set index matters: a rising tide should not look like skill, and a set-wide reprint should not discredit every card in it.

### 8.5 Early vs late

```python
prior_move_30d   = price_then / price_{t-30} - 1
prior_percentile = cross-sectional percentile among all cards with data on that date
early = prior_percentile < 50 and return_pct_90d > card_index_return_90d
late  = prior_percentile > 80
early_prediction_rate = early_count / evaluable_count      # needs n >= 20
```

Percentiles, not fixed thresholds: "up 30%" means different things in a flat month and a mania.

---

## 9. Creator scorecard math

Nightly into `creator_scorecard`; every figure is stored and displayed with its denominator.

| Field | Definition | Note |
|---|---|---|
| `n_predictions` / `n_evaluated` | all recorded / with ≥1 `data_sufficient=1` | `n_evaluated` is the honest denominator |
| `n_distinct_cards` | unique `card_key` | <10 ⇒ concentration warning |
| `directional_accuracy` | `mean(direction_correct)` at 90d, also per horizon | base rate shown beside it |
| `avg_return` / `median_return` | mean / median signed return | median is the UI default |
| `max_drawdown` | max peak-to-trough of the equal-weight implied series | aligned at publication |
| `excess_vs_market` | `mean(return_pct − market_index_return_pct)` at 90d | headline skill metric |
| `avg_days_to_peak` | days to the local maximum in-window | right-censored peaks flagged |
| `early_prediction_rate` | §8.5 | `NULL` below n = 20 |
| `consistency` | `1 − 2*σ(quarterly_accuracy)` clamped [0,1] | `NULL` under 4 quarters |

### 9.1 Three honesty mechanisms

**1. Tier gate** (`sample_size_tier`)

| Tier | `n_evaluated` | Display | Feeds consensus / social weight |
|---|---|---|---|
| `insufficient` | <20 | accuracy hidden: "too few evaluated calls" | no |
| `small` | 20–49 | wide interval shown | no |
| `moderate` | 50–199 | normal | yes, weight 0.5–0.8 |
| `large` | ≥200 | normal | yes, weight 1.0 |

**2. Beta shrinkage**: `p0 = 0.52`, `k = 20` pseudo-observations, `shrunk = (successes + k*p0)/(n + k)`.

**3. Wilson 95% interval**: `centre = (p̂ + z²/2n)/(1 + z²/n)`, `half = z*sqrt(p̂(1−p̂)/n + z²/4n²)/(1 + z²/n)`.

### 9.2 Worked example — *illustrative numbers, not measured*

| Creator | Raw | Shrunk | Wilson 95% | Tier | Ranked? |
|---|---|---|---|---|---|
| A: 5/5 | 1.000 | (5+10.4)/25 = **0.616** | [0.566, 0.999] | `insufficient` | **No** |
| B: 120/200 | 0.600 | (120+10.4)/220 = **0.593** | [0.531, 0.665] | `large` | **Yes** |

Shrinkage nearly ties them, which is correct: five coin flips carry little information. Note the trap — A's Wilson **lower bound is higher** (0.566 vs 0.531), so interval-only ranking would wrongly promote the 5-for-5. The tier gate is what puts B above A: B is *rankable*, not higher-scoring. The UI always shows `n_evaluated`, the interval, the base rate and the horizon; a bare accuracy percentage is never rendered.

---

## 10. Manipulation and hype detection

We flag **patterns**, not people. The UI never says an account manipulated a market; it shows an anomaly, the rule, the window and the evidence rows.

| Signal | Rule | Source | Expected false positives |
|---|---|---|---|
| Mention spike shape | `mentions_7d` z >3 and >60% within 48h | YouTube/Reddit | set release, reprint announcement |
| Creator clustering | ≥4 independent creators, same `buy` card, within 48h, pairwise text similarity <0.5 | YouTube | legitimate shared news; new chase card |
| One-sided sentiment | `adjusted > 0.8`, ≥5 independent sources, zero `avoid` | YouTube | genuinely strong card; small samples |
| Supply depletion without price move | `listing_snapshot.active_count` −40% over 14d while `agg_market` <±5% | TCGCSV/Cardmarket | seasonal illiquidity; delisting to grade |
| Price move without attention | `agg_market` +25% in 7d, `mentions_30d = 0` | price + social | thin market, one large sale |
| New-channel pump | channel <30d, engagement anomaly, same card as ≥2 other new channels | `channels.list.publishedAt` | new legitimate creators |
| Engagement/mention anomaly | engagement top 1% while subs bottom 10% | YouTube | viral one-off, Shorts amplification |
| Recycled content | ≥3 items, similarity >0.85, different channels, same card | YouTube | scripted news formats, affiliate templates |

On firing: write `alert` (`kind='hype_anomaly'`, `dedupe_key` per card+kind+week) and `data_quality_issue` (`kind='suspicious_activity'`); set `risk.manipulation_flags[]`, which **raises `risk` and lowers `confidence`** — it never silently lowers the opportunity score, which would hide the finding; show an amber banner with rule name and window. Two independent signals are required before a card can be labelled `overvalued` on hype grounds alone.

Prohibited: naming or accusing individuals; inferring intent; scraping private groups; calling price movement alone manipulation.

---

## 11. Retention and compliance

| Data | Where | Retention | Obligation |
|---|---|---|---|
| YouTube item metadata | `social_item` | while used; `retention_expires_at` set | YouTube ToS: distinct labelling; derived scores need the amendment |
| Extracted signals, ≤25-word quotes | `social_mention` | with the item | must not reconstruct transcript bodies |
| Transcript bodies | staging only | discarded after signal write | opt-in extraction |
| YouTube data after auth revocation | both tables | **purged within 30 days** | Developer Policies |
| Reddit content | both tables | **48h guidance**; deletions honoured next sync | Data API terms; no ad-bearing surfaces |
| News | `news_item` | headline/link/date/≤2-sentence excerpt | publisher terms; link out |
| Creator predictions/evaluations | `creator_prediction*` | permanent, append-only | accountability |

Nightly `maintenance.prune`: `reddit_retention` (delete past expiry / unresolvable items), `youtube_revocation` (30-day deadline tracked in `job_lock`), `transcript_staging` (drop raw text immediately after extraction), `stale_mentions` (mark orphaned rather than imply live evidence).

Aggregates recompute from what remains; when source rows are purged, affected social features become `null` with a reason, not stale truth.

---

## 12. Contribution to the opportunity score (15%)

```python
def social_component(f):
    if f.social.history_depth_days < 30 or f.social.independent_sources_30d == 0:
        return None                                    # excluded; weight renormalised

    s  = 50.0
    s += 18.0 * tanh((f.social.mention_velocity_z or 0.0) / 2.0)   # saturating
    s += 12.0 * clamp(f.social.independent_sources_30d / 6.0, 0, 1)
    s += 15.0 * f.social.adjusted_sentiment                       # [-1, 1]
    s +=  8.0 * f.social.credibility_weighted_mentions_norm        # [0, 1]
    s -= 10.0 * f.social.hype_penalty
    s -=  8.0 * f.social.one_sided_penalty

    if f.social.baseline_thin:
        s = 50.0 + 0.5 * (s - 50.0)                    # emerging: half strength
    if f.social.history_depth_days < 90:
        s = clamp(s, 35.0, 65.0)                       # provisional clamp
    return clamp(s, 0.0, 100.0)
```

Constants are **initial hypotheses in `config/weights.toml`**, not calibrated values; the UI marks them "unvalidated defaults" until `AI_MODEL_DESIGN.md` has out-of-sample evidence.

| Cap | Value | Rationale |
|---|---|---|
| Single item | ≤35% of evidence weight | one video is one opinion |
| Single creator | ≤25% of weighted sentiment | reputation cannot buy a score |
| Velocity term | saturating `tanh`, max +18 | spikes are bounded |
| Provisional clamp | `50 ± 15` under 90 days | normal is unknown |
| Breadth | ≥3 independent sources for full credit | reposts ≠ confirmation |

Illustrative: z = +6, 2 sources, sentiment +0.7 from one unscored creator, 45 days history → `50 + 17.3 + 4.0 + 10.5 + 2.4 ≈ 84`, clamped to **65** by the provisional rule and further diluted by the single-creator cap. One video moves it a bounded amount; ten independent creators agreeing is what moves it materially.

**Missing data:** `None` is not zero. `components_available` drops `social_sentiment`; the 0.15 weight is redistributed proportionally; `weights_applied` records actual weights; the UI shows "social sentiment: unavailable (no independent mentions) — weights renormalised". An obscure Japanese promo gets a score from price/supply evidence with a visible note, not a fabricated neutral 50 dragging it to the middle.

**Risk/confidence separation:** social evidence scales `confidence` (0.85 `low_evidence`, 0.95 `provisional`, 1.0 `baseline_ready`) and hype flags raise `risk` and add `failure_modes[]`. A card can therefore read `opportunity: 82, risk: 71, confidence: 0.34 → watchlist` — the intended honest outcome for a hyped card with thin evidence.

---

## 13. Failure modes

| Failure | Detection | Mitigation |
|---|---|---|
| Stance inverted on bearish calls | dev-set confusion matrix; `avoid` share monitor | gate closed; per-class precision + macro-F1 required |
| Extraction drift after a set release | unresolved-rate and confidence distribution per run | alert at ±2σ; re-run golden set |
| One listicle dominates | single-item/creator caps + list-length divisor | enforced in code, visible in `rationale` |
| Lucky small sample ranked high | tier gate + shrinkage + intervals | unrankable below `moderate` |
| Quota exhaustion read as "no discussion" | source health + item staleness passed to component | component returns `None`, never 0 |
| Reposts counted as agreement | MinHash dedupe + independence rules | `independent_source_count` displayed |
| Retention breach | `retention_expires_at` sweeps | nightly purge, logged |

Open questions for real data: whether YouTube attention leads Pokémon card price at all (the collectibles literature is sceptical); whether per-creator volume ever leaves `insufficient` tier; whether Reddit approval lands before the reported March 2027 closure; whether the derived-metrics amendment is required before showing YouTube-derived sentiment alongside other sources (currently assumed **yes**, so it stays behind the opt-in surface).
