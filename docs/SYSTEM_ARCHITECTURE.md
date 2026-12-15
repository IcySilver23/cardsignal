# System Architecture

**Target machine:** consumer Windows desktop, RTX 3060 12 GB, 16 GB RAM. Everything runs locally; no cloud dependency, no paid service, no telemetry. The only network traffic is outbound ingestion plus local model downloads.

---

## 1. Repository layout

```
cardsignal/
├─ apps/
│  └─ web/                    # Next.js 15 (App Router) + TS + Tailwind + shadcn/ui
│     ├─ app/                 # routes (see §6)
│     ├─ components/           # ui/ primitives, charts/, cards/, tables/
│     ├─ lib/                  # api client, formatting, tabular-number helpers
│     └─ stores/               # Zustand (panel layout, filters, command palette)
├─ services/
│  ├─ api/                    # FastAPI (Python 3.12), Pydantic v2, SQLAlchemy 2
│  │  ├─ routers/              # cards, market, ta, social, news, grading,
│  │  │                        # portfolio, predictions, scanner, analyst, system
│  │  ├─ scoring/              # opportunity/risk/confidence engines
│  │  ├─ analyst/              # tool-calling orchestrator + prompt templates
│  │  └─ main.py
│  └─ workers/                # APScheduler job runner (single process, SQLite-backed)
│     ├─ jobs/                 # one job per adapter + derived jobs
│     └─ scheduler.py
├─ packages/
│  ├─ adapters/               # one module per source, common interface (§3)
│  ├─ indicators/             # TA on irregular series (pure python + numpy)
│  ├─ ml/                     # features, baselines, GBM, TSFM wrapper, backtest
│  ├─ cv/                     # grading CV pipeline
│  └─ common/                 # ids, money, time, config, logging, validation
├─ data/
│  ├─ db/                     # cardsignal.db (SQLite, WAL)
│  ├─ lake/                   # parquet: prices/, populations/, social/, news/
│  ├─ raw/                    # immutable downloaded files (archives, exports)
│  └─ demo/                   # *.demo.json — clearly named demo datasets
├─ config/                    # weights.toml, sources.toml, models.yaml
├─ scripts/                   # bootstrap, backfill, import, build-index, evaluate
├─ docs/                      # these documents
└─ PROGRESS.md → docs/PROGRESS.md
```

**Why this shape:** the adapters and the lake are the durable asset; the UI is replaceable. Anything that touches an external source lives behind one interface, so a source dying (as pokemontcg.io just did) is a module swap.

## 2. Runtime topology

```
┌──────────────────────────────────────────────────────────────────────┐
│ Next.js (127.0.0.1:3000)  ──HTTP──▶  FastAPI (127.0.0.1:8000)        │
│   server components for first paint,                            │      │
│   TanStack Query for data,                                      │      │
│   Lightweight Charts + ECharts for viz                          │      │
└──────────────────────────────────────────────────────────────┬─┘      │
                                          │ SQLAlchemy (async)          │
                                          ▼                             │
                        ┌──────────────────────────────────┐              │
                        │ SQLite (WAL) cardsignal.db       │◀── APScheduler│
                        │ + DuckDB over data/lake/*.parquet│    workers    │
                        └──────────────────────────────────┘       │      │
                                          ▲                        │      │
                                          │                        ▼      │
                              ┌───────────┴────────┐      ┌────────────────┐
                              │ Adapters (network) │      │ Ollama (11434) │
                              │ ├ tcggcsv ├ cardmkt│      │ 8B instruct +  │
                              │ ├ tcgdex  ├ psa    │      │ embedding model│
                              │ ├ youtube ├ rss    │      └────────────────┘
                              │ ├ csv-import ├ ... │
                              └────────────────────┘
                                     ML/CV: Chronos-Bolt, LightGBM, statsmodels, OpenCV, SAM2/YOLO11
```

- **Single machine, three processes** (web, api, workers) plus Ollama. Started by `scripts/dev.ps1` / `scripts/dev.sh`.
- **SQLite for OLTP** (card identity, journal, portfolio, scores). **DuckDB over parquet** for analytical scans (indicators over 20k products × 700 days would be miserable in SQLite). Parquet is the source of truth for observation series; SQLite holds a materialised "latest + daily bars" view for fast pages.
- **Confirmed by measurement in Phase 1:** a Pokémon archive day is ~165k observations and a Cardmarket day ~569k. The full archive (~1,030 days) would therefore put ~170M rows — roughly 60 GB — into SQLite if snapshots were stored there. They are not. `packages/common/lake.py` writes `data/lake/prices/source=*/date=*/*.parquet` (zstd, ~0.9 MB per archive day), and migration 002 adds `latest_price`, so SQLite's size is bounded by the catalogue rather than by history.
- **Delta-lake-lite:** every ingestion writes an immutable parquet partition (`source=.../date=YYYY-MM-DD/part-0.parquet`) and then upserts into SQLite. Re-running a day is idempotent by `(source, product, observed_date, price_kind)` unique constraint.
- **Postgres-compatible schema:** no SQLite-only types. If the user later moves to Postgres + TimescaleDB, `DATABASE_URL` is the only change; `card_key`-partitioned hypertables map onto `price_observation`.

## 3. The adapter interface

Every source is a class implementing:

```python
class Adapter(Protocol):
    source_id: str                  # "tcgcsv", "cardmarket_files", "tcgdex", ...
    access_basis: Literal["official_api","official_download","public_rss",
                          "user_export","manual","internal_endpoint"]
    permitted_use: Literal["local_research","import_only","display_with_attribution"]
    rate_limit: RateLimit           # token bucket: rate, burst, daily_cap
    def health(self) -> HealthCheck          # cheap probe, no data
    def discover(self, ctx) -> list[Job]     # what to fetch next
    def fetch(self, job) -> RawBlob          # network/disk only, no parsing
    def parse(self, blob) -> list[Record]    # pure: blob -> typed records
    def validate(self, records) -> ValidationReport   # invariants + outliers
```

Rules enforced by the registry, not by convention:

1. A source without `access_basis` and `permitted_use` cannot be registered (`SourceNotPermitted`).
2. `fetch` never writes to the database and `parse` never touches the network — so parsing is unit-testable against stored blobs in `data/raw/`.
3. `validate` must reject rows lacking `observed_at`, `currency`, or `price_kind`. The loader will not insert unvalidated records.
4. Every run writes an `ingestion_run` row (started, finished, rows_in/out/rejected, error, bytes). The dashboard's data-source health widget reads only this table.
5. Per-source token bucket + circuit breaker: 5 consecutive failures ⇒ source marked `degraded`, retried with exponential backoff, surfaced in the UI.

### 3.1 Registered adapters (v1)

| Adapter | Basis | Cadence | Produces |
|---|---|---|---|
| `tcgcsv_live` | public mirror | 1×/day 20:30 UTC | TCGplayer product prices (USD) |
| `tcgcsv_archive` | public mirror | one-time backfill 2024-02-08→today, resumable | same, historical |
| `cardmarket_files` | official download | 1×/day 02:30 UTC | EUR avg/low/trend per idProduct, product catalogue |
| `tcgdex_meta` | official API | 1×/week (sets), on-demand (cards) | card identity, illustrator, variants, images |
| `cardcorpus_meta` | CC-BY-4.0 static | one-time + monthly | EN/JA/ZH cross-language links |
| `psa_pop` | official API | 1×/day (batched, cached) | population per spec |
| `psa_pop_manual` | manual + CSV | ad hoc | CGC/BGS/PSA fallback snapshots |
| `youtube_api` | official API | hourly budget-aware | videos, stats, comments |
| `youtube_transcripts` | internal endpoint | on-demand, opt-in | extracted signals only |
| `reddit_api` | official (approved) | 1×/hour once approved | posts for tracked subs, title-level only |
| `news_rss` | public RSS | 15 min | headlines, links, entities |
| `pokemon_official` | official site poll | 1×/day | product/release announcements |
| `ebay_csv` | user export | manual | actual sold transactions with real prices |
| `manual_import` | user entry | manual | anything the user can evidence |

**Adapter list is data**, in `config/sources.toml` — enabling/disabling never requires a code edit.

## 4. Data flow

```
fetch ──▶ data/raw/{source}/{date}/…        (immutable, checksummed)
   │
   ├─▶ parse ──▶ Record[] ──▶ validate ──▶ rejected → data_quality_issue
   │                                          │
   │                                          ▼
   │                              parquet partition (lake)
   │                                          │
   │                                          ▼
   └──────────────────────────────▶ SQLite upsert (identity + latest + daily bars)
                                              │
                                              ▼
                            derived jobs: indicators → features → forecasts
                                          → scores → alerts → briefings
```

Derived jobs run **after** ingestion and are idempotent per `(date, version)`. Nothing in the UI computes indicators, scores or forecasts on the fly except the chart overlays, which read precomputed series.

## 5. API surface (FastAPI, all `/api/v1`)

| Group | Representative endpoints |
|---|---|
| cards | `GET /cards/search`, `GET /cards/{card_key}`, `GET /cards/{card_key}/variants`, `GET /cards/{card_key}/comparables` |
| market | `GET /market/{card_key}/series?range=`, `GET /market/sources/health`, `GET /market/indexes`, `GET /market/indexes/{id}` |
| technical | `GET /ta/{card_key}?indicators=…`, `GET /ta/{card_key}/levels`, `GET /ta/{card_key}/patterns` |
| scanner | `POST /scanner/{scanner_id}/run` (filters in body), `GET /scanner/{scanner_id}/meta` |
| predictions | `GET /predictions/{card_key}`, `GET /predictions/journal`, `GET /models`, `GET /models/{id}/metrics` |
| social | `GET /social/{card_key}/mentions`, `GET /creators`, `GET /creators/{id}/predictions`, `GET /creators/{id}/scorecard` |
| news | `GET /news`, `GET /catalysts`, `GET /catalysts/calendar` |
| grading | `POST /grading/economics`, `POST /grading/submission-plan`, `POST /grading/analyze-images`, `GET /grading/population/{card_key}` |
| portfolio | `GET/POST /portfolio/items`, `GET /portfolio/analytics`, `POST /portfolio/paper/trades` |
| analyst | `POST /analyst/chat` (SSE stream), `GET /analyst/tools` |
| system | `GET /system/status`, `GET /system/jobs`, `POST /system/jobs/{id}/run`, `GET /system/data-quality` |

Every response that includes a third-party datum carries `source`, `observed_at`, `staleness_days`, `data_mode`. There is no endpoint that returns a price without them — this is enforced by a Pydantic response base class.

## 6. Frontend structure

- **App shell:** collapsible left sidebar (grouped exactly per the brief's nav), top bar with global search, command palette (⌘K), market status pill, data-freshness pill, notifications, analyst toggle. Right rail = AI intelligence panel, resizable, collapsible.
- **Route map (v1):** `/` dashboard, `/market`, `/market/heatmap`, `/market/indexes`, `/research/cards`, `/research/cards/[key]` (10 tabs), `/research/scanner`, `/research/screener`, `/research/sealed`, `/intel/social`, `/intel/creators`, `/intel/creators/[id]`, `/intel/news`, `/intel/catalysts`, `/intel/trending`, `/grading`, `/grading/calculator`, `/grading/submissions`, `/grading/population`, `/portfolio`, `/portfolio/analytics`, `/portfolio/watchlist`, `/portfolio/transactions`, `/portfolio/paper`, `/models`, `/models/backtests`, `/system/sources`, `/system/health`, `/settings`, `/show` (card-show mode).
- **Rendering:** Server Components fetch from the API for first paint (no client waterfall); TanStack Query handles interactive refetch; Zustand holds layout/filter state persisted to localStorage.
- **Charts:** `lightweight-charts` for price/time-series (it is genuinely fast and matches the target aesthetic), Apache ECharts for heatmaps, scatter and distributions. No chart computes statistics client-side — overlays come from the API.
- **Density rules:** 13px base, 11–12px table text, `font-variant-numeric: tabular-nums` everywhere numbers align, 28–32px table rows, 4px spacing scale. Detail in `UI_DESIGN_GUIDE.md`.

## 7. Background processing

**As built in Phase 1:** Windows Task Scheduler runs `scripts/run_due_jobs.cmd` hourly; that calls `services/workers/scheduler.py --once`, which runs only the jobs that are due and not yet completed today (catch-up safe if the machine was off). APScheduler is not used yet — a desktop that sleeps does not need an in-process cron, and the hourly plus due-check design is more robust than a timer that misses its window. The due-check also refuses to start a job whose previous run is still marked `running`, so an in-flight capture is never started twice; a run older than `STUCK_AFTER` (2 h) is treated as abandoned instead — it keeps the job runnable and is closed as `failed` with a takeover reason, so a capture killed by a reboot can neither stall its source nor leave a phantom `running` row in `ingestion_run`. If job volume grows, APScheduler/Celery can replace the entry point without changing any job.

The intended schedule, owned by `config/sources.toml` (`schedule_utc` per source):

| Job | Cadence | Notes |
|---|---|---|
| `ingest.tcgcsv_live` | daily 20:30 UTC | after TCGCSV refresh |
| `ingest.cardmarket_files` | daily 02:30 UTC | |
| `ingest.psa_pop` | daily, batched | respect rate limit; cache 24h per spec |
| `ingest.youtube` | hourly, budget-guarded | refuses to exceed 100 searches/day |
| `ingest.news` | every 15 min | conditional GET on ETag/Last-Modified |
| `derive.indicators` | daily 03:30 | for cards with new observations |
| `derive.features` | daily 04:00 | |
| `derive.forecasts` | daily 04:30 | abstains where data is thin |
| `derive.scores` | daily 05:00 | |
| `derive.alerts` | every 30 min | dedup window + cooldown |
| `derive.briefing` | daily 06:00 | LLM narrative over computed facts |
| `eval.creator_predictions` | daily | 7/30/90/180/365-day checkpoints |
| `eval.models` | weekly | rolling-origin re-evaluation |
| `maintenance.prune` | daily | Reddit ≤48h content, YouTube ≥30-day revocation purge, raw blob retention policy |

Migration path to Celery+Redis is documented and deliberately **not** taken yet: one desktop, one user, jobs measured in minutes.

## 8. The LLM boundary (architectural, not stylistic)

```
question ──▶ orchestrator ──▶ tool calls (SQL/scanner/compute only)
                    │                     │
                    │                     ▼
                    │            structured result (numbers, ids, urls)
                    ▼                     │
              narrative generation ◀──────┘   (LLM sees results read-only)
                    │
                    ▼
        answer + citations[] (row ids / urls) + "cannot answer" path
```

- The LLM never computes a price, a return, a probability or a score. It selects tools, reads their output, and writes prose around it.
- Any number in a narrative must appear in a tool result; the response validator checks extracted numerics against the tool payload and rejects mismatches (`analyst/validators.py`).
- If tools return nothing, the answer is "I don't have data for that" plus what would be needed. This path is tested.
- Model: Ollama, 8B-class instruct, Q4. Tool calling via structured JSON with a repair loop. Embeddings via a local model for RAG over news/reports.

## 9. Machine-learning pipeline

`packages/ml`: feature builder (from parquet) → dataset builder (chronological splits) → model trainers (naive/drift/ETS/ARIMA/LightGBM-quantile/Chronos-Bolt) → evaluator (MASE, pinball, CRPS, directional calibration, coverage) → registry (`model_version`, immutable artifacts under `data/models/{id}/`) → inference job writing append-only `prediction` rows. Promotion requires beating the incumbent on out-of-sample folds by a pre-registered margin; rollback is a pointer change. Details in `AI_MODEL_DESIGN.md`.

## 10. Local model budget (12 GB VRAM / 16 GB RAM)

| Component | Default | VRAM |
|---|---|---|
| Ollama 8B instruct Q4 | on demand | ~6–7 GB |
| Chronos-Bolt-base | batch job, nightly | ~1–2 GB |
| LightGBM / statsmodels | CPU | 0 |
| OpenCV + SAM2-tiny/YOLO11n (grading) | on demand | ~1–3 GB |
| Embedding model | small, resident | <1 GB |

The scheduler serialises GPU jobs; only one GPU-heavy job runs at a time. If VRAM is tight the app degrades: TSFM forecasts are skipped and baselines still run, with the UI showing which models contributed.

## 11. Observability and testing

- **Structured logging** (JSON lines) with `run_id`, `source_id`, `card_key`; rotating file in `data/logs/`.
- **Data-quality ledger:** every rejected row lands in `data_quality_issue` with reason; `/system/data-quality` shows counts by source and reason. This is the honest answer to "is my data good?".
- **Testing:** pytest for adapters (against stored blobs in `data/raw`, no network in CI), indicators (hand-computed fixtures), scoring (weight renormalisation, missing-component behaviour), journal immutability (trigger test), analyst numeric-validator (rejects fabricated numbers). Playwright is *not* used in v1; UI correctness is verified manually and recorded in `PROGRESS.md`.
- **No mocks in production paths.** The `synthetic` source exists for tests only and is blocked outside `APP_ENV=test`.

## 12. Extending to other TCGs

The only Pokémon-specific things are: `tcgdex`/`tcgcsv`/`cardmarket` game IDs, the Pokémon/illustrator entity tables, and the grading-company tier tables (which are shared anyway). `card_key` already namespaces by game via `set_id`; add a `game` column to `card_set` and new adapters, and One Piece / MTG / Lorcana work with no schema migration. The brief asks for eventual support, so the schema carries `game` from day one even though v1 only populates `pokemon`.
