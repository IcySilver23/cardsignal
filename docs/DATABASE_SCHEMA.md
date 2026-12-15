# Database Schema

Portable SQL (SQLite for development, PostgreSQL-compatible: no SQLite-only types, `TEXT`/`REAL`/`INTEGER`/`BOOLEAN`, ISO-8601 UTC timestamps as `TEXT` in SQLite and `TIMESTAMPTZ` in Postgres via a compile-time mapping). Analytical scans run in DuckDB over `data/lake/*.parquet`; SQLite/Postgres holds OLTP state and materialised latest views.

---

## 0. Design rules

1. **No price row without provenance.** `price_observation` requires `source_id`, `observed_at`, `price_kind`, `currency`, `quality`.
2. **Append-only where accountability matters.** `prediction`, `creator_prediction`, `pop_snapshot`, `price_observation`, `alert` are insert-only. Triggers raise on destructive UPDATE/DELETE.
3. **Identity is synthetic.** Never use a marketplace id as a primary key.
4. **Variants never share a series.** `card_key` includes language and variant; `grade` and `condition` are columns on the *observation*, not on the card.
5. **Estimates are a first-class kind.** `price_kind='estimate'` rows are permitted and must carry `estimate_origin`; they are excluded from indices, scoring inputs and forecasts by default.
6. **Every table that can be shown in the UI carries `data_mode`** (`live|imported|demo`) or inherits it from the row's source.
7. **Soft deletes only** for user content (`deleted_at`); derived rows are recomputable and may be replaced by version key.

## 0.1 As-built deviations (Phase 1)

The migration files under `migrations/` are the executable truth; this section records where implementation deliberately differs from the design above, and why.

| # | Deviation | Reason |
|---|---|---|
| R1 | `market_product.card_key` is **nullable**, with `mapping_status ∈ {unmapped, mapped, manual, rejected}` | TCGCSV supplies `productId` + `groupId` + printing with no card identity. Capture must not be blocked on Stage 1 catalogue mapping, so unmapped products are stored explicitly rather than dropped or guessed |
| R2 | `price_kind` gains `aggregate_direct_low`, `aggregate_avg_1/7/30` | TCGCSV `directLowPrice`; Cardmarket rolling averages |
| R3 | `market_product.source_category` | TCGCSV `groupId` and Cardmarket `idCategory` mean different things and must not be conflated |
| R4 | Uniqueness uses a `COALESCE()` expression index | SQLite treats NULLs as distinct, so a plain `UNIQUE(...)` would accept duplicates on every idempotent re-run |
| R5 | `archive_fetch` table | Resumable, checksummed backfill bookkeeping |
| R6 | **`price_observation` is not the series store.** Migration 002 adds `latest_price`; full history lives in the parquet lake | A Pokémon archive day is ~165k rows and a Cardmarket day ~569k, so ~1,030 archive days ≈ 170M rows ≈ 60 GB in SQLite. The lake is authoritative; `price_observation` remains for true sale transactions and small estimate sets |
| R7 | Migrations are split: `001_core.sql` (identity, market, ops), `002_latest_price.sql`, `003_latest_known_semantics.sql`. Social, news, prediction, scoring and portfolio tables land in 004+ with their phases | Phase 1 needs only the capture path; shipping empty tables that nothing writes to would imply coverage we do not have |
| R9 | Migration 004 adds `card_external_id(card_key, source_id, external_id, printing)` — the marketplace ids TCGdex publishes per printing (TCGplayer `productId`, Cardmarket `idProduct`) | Without it the Phase-2 mapping would have to re-crawl ~24k card payloads to learn that product 487828 *is* `sv01-001`, or match on names — which is how variant prices get mixed up. `tcgcsv_archive` shares the TCGplayer id space, so one row serves both |
| R10 | Migration 004 adds `catalogue_fetch(set_id, lang, status, cards_* , fetched_at, error)` | The catalogue is ~24k requests against a free API that throttles and 503s; the import must resume per set and show progress instead of inferring it from row counts |
| R11 | `card_set.abbreviation` (e.g. `SVI` for `sv01`) | TCGCSV groups carry the same printed abbreviation, so the set half of the mapping is an equality check rather than a name guess |
| R8 | `latest_price` means **latest known**, not **current**; it is read through the `latest_known_price` and `current_price` views, which carry `age_days` / `is_current` | The archive backfill holds observations dated 2024, so the newest row we hold can be years old. A name implying freshness is how a 2024 price ends up on a page labelled "today" — see §0.2 |
| R13 | Migration 010 adds `grading_company_spec` — one row per company, tier and `effective_date` with `fee`, `ship_out`, `ship_return`, `max_declared_value`, turnaround range, `source_url` and `verified_at`; append-only by trigger | The ladder and the break-even need what a company charges and what the slab's postage costs, and no source we capture publishes either. Each number carries the page it was read from and the day it was checked, so a stale fee is flagged and a missing one refuses the ladder instead of defaulting |
| R15 | Migration 013 adds `grading_company_spec.min_cards` — the smallest order a tier accepts (PSA Bulk 15, CGC Bulk 25) | Both Bulk tiers are the cheapest on their page, so a one-card ladder that picked them would quote a price nobody can pay. `pick_tier` skips a tier whose minimum is above one card |
| R17 | Migration 015 adds `graded_quote_refusal` — one row per card and source: `reason_kind` (`no_page`, `ambiguous`, `another_card`, `http_error`, `unreachable`), the worker's `detail` sentence, the `candidates` page names it matched, `search_url`, `attempted_on` and `read_at` | A card with no PriceCharting value could only say that it had none, because the reason lived in a log file that the page cannot read. `NoPage` carries its `kind` and `candidates` where it is raised, so the stored kind never depends on the wording of a message. Not append-only: a refusal is the current state of a question, and a read that succeeds deletes the row. Writing a refusal also deletes the card's `graded_quote` rows for that source — a refusal and a guide value are two answers to one question, so the data never holds both, and the card page cannot print a number the refusal denies |
| R18 | Migration 016 adds `graded_quote.picked_by` (`search` / `printing`, NULL when unrecorded) | The same card can have several PriceCharting pages — plain, reverse holo, 1st edition — and the variant chooses one, so a quote can come from a page that was picked by printing rather than found by the search alone. The row named the page but not why it was that page, so a wrong-printing page looked like a right one. `printing` is written only after the fetched page's own heading is read back and shown to name that printing; a heading that names another printing, or none, is a refusal. Rows written before the migration keep NULL and are shown with their page URL, never backfilled by a guess |
| R20 | Migration 018 adds `pricecharting_set` — one row per catalogue set: our `set_id`/`lang`, the PriceCharting set `slug`, the `page_name` that page gives itself, its `page_url` and `read_at`; migration 019 adds `evidence` (`heading` / `cards`) and `evidence_detail` | PriceCharting's card path is `/game/<set-slug>/<card-slug>`, and our reader only asked that every word of our set name be in the path, so `pokemon-base-set-2` and `pokemon-chinese-base-set` both passed for `Base Set`. That is how one set's card could be quoted from another set's page, and how two pages stayed inseparable and were refused as ambiguous. The mapping is read, not guessed, and every set with a card is tried, not only the refused ones: candidate set slugs come from the set paths our readings already name, from the set's search pages, and from the path our set name would give, and a row is written only when exactly one of those set pages names our set in its own heading. A set PriceCharting names differently is read from its card listing instead (`McDonalds 2016` for `McDonald's Collection 2016`), which is stored as `evidence = 'cards'` so a mapping never gets bolder without saying so. A set with no row keeps the word rule, so a missing mapping makes the reader less exact, never bolder; the reader also refuses a fetched page whose own heading names another set we hold (`catalogue_set_names`), which is how a set with no row is kept from another set's page. `scripts/check_quote_sets.py` compares each stored page's set path to this mapping, and `--refetch` reads a card under another set again; a set with no mapping has no path to compare, so `--headings` reads its stored pages and checks the heading instead |
| R19 | Migration 017 adds `graded_quote.page_check` (`names_variant` / `other_printing` / `no_printing`, NULL when unchecked), `page_names` and `page_checked_at` | Migration 016 recorded the pick only for reads made after it, so the quotes taken before it still said "not recorded" while a wrong-printing page sat behind them unseen. Their `source_url` is still stored, so each of those pages is fetched again — by that URL, with no search and no new pick — and its own heading is compared to the card's variant. The result is stored here as an observation of the page: the printing words the heading used, the verdict, and the day. `picked_by` is never written from it, because a heading read afterwards cannot say what the reader did; `store_page_check` updates only rows whose `picked_by` is NULL |
| R16 | Migration 014 adds `grading_postage` — one row per company, direction (`to_grader` / `from_grader`), item-count band, declared-value ceiling and `effective_date`, with `source_kind` (`published` / `user`), `source_url` and `verified_at`; append-only by trigger | Both fee pages are silent on postage, so the first import wrote 0 for both legs and every ladder understated the cost. PSA and CGC each publish the return leg on a chart of their own (item count × declared value), so it is imported cell by cell; neither publishes inbound postage, so that leg is a number the owner sets and it is marked as theirs. `grading_company_spec.ship_out` / `ship_return` are no longer read by the ladder |
| R20 | Migration 025 adds `guide_ungraded` — one row per card: `value`, `currency`, `label` (the set page's own row title, e.g. `Charizard [1st Edition] #4`), `observed_on`, `source_url`, replaced on a re-read | A 1st edition whose marketplace price is below its own unlimited copy has a number from the other printing, so the card had no raw price the site could quote. PriceCharting's set page publishes an Ungraded value for each printing it lists, and `scripts/import_set_quotes.py` stores it here with the page and the day. It is a guide value, never a sale: the collection plan, the card page and the worth-grading list say when a raw price came from it (`raw_basis = guide_ungraded`) |
| R14 | Migration 011 adds `graded_quote` — one row per (card, source, company, grade) with `value`, `currency`, `label`, `observed_on`, `source_url`; replaced on a re-read | A price guide's value for a grade is not a sale: nobody observed a transaction. It gets its own table so it can never enter a median of sales, and the ladder marks any row that uses one. Migration 012 widens `source.access_basis` with `public_web` for a page anyone can read in a browser |
| R21 | Migration 021 adds `holding` — one row per card the owner marked, with an optional `paid_usd` and `added_at` | The collection is the owner's own statement, not a capture: nothing writes it but the two routes that add and remove a card. One row per card, not per copy, because the question is what to do with the card and two copies get the same answer. `paid_usd` has no consumer yet; it is stored because a cost basis cannot be reconstructed later |
| R22 | Migration 022 adds `gem_rate` — one row per set: `graded_total`, `ten_count`, `rate`, `source`, `source_url`, `observed_on`, plus the source's own set id and the era | The chance of a 10 was the owner's guess. PSA's population report counts every copy it graded and how many are 10s, and CardTrack republishes that share per English set under CC-BY 4.0, so the chance is observed. `set_id` is the catalogue's id when the import matched the set by name or by code without leading zeros (`sv8` = `sv08`), so `card.set_id` joins with no mapping table; an unmatched set is kept under the source's id. The rate is the share of the copies people sent in, not the odds for one copy, and the page prints that beside the number |
| R23 | Migration 023 adds `card_pop` — one row per card: `spec_id`, `ten_count`, `graded_total`, `rate`, `source`, `source_url`, the `matched_name` and `matched_number` the source returned, `read_on` and `fetched_at` | `gem_rate` is a set's share; a card's own share is the number the grade decision needs, and PSA publishes it per card. CompsAPI serves it with a free key, so the cards the owner holds can carry their own rate. The row keeps what the source said the card was, so a wrong match is visible rather than trusted; the rate is computed from the counts, so the number and the counts beside it always agree. Replaced on a re-read, because a population only grows |
| R24 | Migration 024 adds `card_spec` — one row per card: the `spec_id` the owner chose, the `label` they saw and `chosen_at`; and `card_pop.spec_source` (`lookup` / `user`) | PSA files some vintage cards without a collector number (Base Set Charizard is "Foil", number 000, under "Pokemon Base Set Pack"), and several varieties fit one card, so an automatic match would be a guess. The owner picks the spec once and the pick is stored; every later read asks for that spec by id, and the row says the spec was chosen rather than matched |
| R12 | Migration 009 adds `graded_sale` — one row per observed slab sale, keyed on `card_key` + `grading_company` + `grade`, with `sold_on`, `price`, `shipping`, `currency`, `cert_number`, `source_id` and a `dedupe_key`. Append-only by trigger | The designed `sale` table hangs off `market_product`, and no capture source publishes a graded catalogue, so a `product_id NOT NULL` would force an invented product per slab. A graded sale's identity is (card, grader, grade). The only source is a file the user owns, registered as `ebay_csv` (`user_export` / `import_only`) |

## 0.2 `latest_price` is latest known, never current

`latest_price` answers exactly one question: *what is the newest observation we hold for this (product, price_kind)?* It does not answer *what does this card cost now*.

The distinction is not academic any more. Migration 002 added the table while both capture jobs were loading one day; the archive backfill then started filling it with observations dated **2024**. Measured at 2026-12-07, `latest_price` held 173,430 `tcgcsv_archive` rows whose newest `observed_date` was 2024-03-30, alongside 201,094 live rows dated today. Those 2024 rows are correct and useful — they are the last time we saw that product — but they are not quotes.

**Contract**

- A row carries the date it was observed. That date is part of the value, not decoration.
- `latest_known_price` (view) — every row plus `age_days` and `is_current`.
- `current_price` (view) — only rows with `is_current = 1`, i.e. `observed_date` within **2 UTC days**. Two days tolerates one missed nightly capture (tcgcsv 20:40Z, cardmarket 02:40Z); beyond that the value is stale.
- Any surface that says "current price" reads `current_price`. Any surface that says "last known" reads `latest_known_price` and displays `observed_date` next to the number (`UI_DESIGN_GUIDE.md` freshness rule).
- Nothing may write `latest_price` except the capture loader, and never with an invented timestamp: archive rows carry their archive date at `00:00:00Z`, live rows carry the capture instant.

**Monotonicity.** The upsert is guarded by `excluded.observed_at >= latest_price.observed_at`, so an out-of-order archive day (a resumed backfill, a re-fetch of an older date) can never overwrite a newer known value. Equal timestamps are last-write-wins: a same-day re-run replaces the value, because it is the same measurement point re-read.

**Why the table was not renamed.** The archive backfill was writing through this name while the semantic fix landed; a rename would have broken its running writer mid-run. The honest names are the views; a physical rename to `latest_known_price` is recorded here as the follow-up, to be done when no writer is live (and with `current_price` re-pointed at it).

## 1. Identity and catalogue

```sql
CREATE TABLE game (                      -- 'pokemon' in v1; others later
  game_id TEXT PRIMARY KEY,              -- 'pokemon'
  name TEXT NOT NULL
);

CREATE TABLE source (
  source_id TEXT PRIMARY KEY,            -- 'tcgcsv','cardmarket_files','tcgdex_meta',...
  name TEXT NOT NULL,
  access_basis TEXT NOT NULL CHECK (access_basis IN
    ('official_api','official_download','public_rss','user_export','manual','internal_endpoint',
     'public_web')),   -- 'public_web': a page anyone can read in a browser, no key, no account
  permitted_use TEXT NOT NULL CHECK (permitted_use IN
    ('local_research','import_only','display_with_attribution')),
  base_url TEXT,
  rate_limit_per_min REAL,
  daily_cap INTEGER,
  attribution_text TEXT,                 -- rendered in the UI next to data
  enabled INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL
);

CREATE TABLE card_set (
  set_id TEXT NOT NULL,                  -- 'sv03.5','swsh3','base1'
  game_id TEXT NOT NULL REFERENCES game(game_id),
  lang TEXT NOT NULL,                    -- 'en','ja'
  name TEXT NOT NULL,
  series TEXT,
  printed_total INTEGER,                 -- printed on the card
  total INTEGER,                         -- including secret rares
  release_date TEXT,                     -- ISO date, nullable until verified
  release_date_source TEXT,              -- source_id
  symbol_url TEXT, logo_url TEXT,
  metadata_source TEXT NOT NULL REFERENCES source(source_id),
  updated_at TEXT NOT NULL,
  PRIMARY KEY (set_id, lang)
);

CREATE TABLE card (
  card_key TEXT PRIMARY KEY,             -- '{lang}:{set_id}:{local_id}:{variant}[+stamp]'
  game_id TEXT NOT NULL REFERENCES game(game_id),
  set_id TEXT NOT NULL,
  lang TEXT NOT NULL,
  local_id TEXT NOT NULL,                -- STRING: '007','TG05','GG12','SVA001','1a'
  name TEXT NOT NULL,
  variant TEXT NOT NULL CHECK (variant IN
    ('normal','holofoil','reverse_holofoil','first_edition_holofoil',
     'first_edition_normal','shadowless','promo','error','sealed','other')),
  stamp TEXT,                            -- e.g. 'prerelease','1st-edition-shadowless'
  rarity TEXT,
  illustrator TEXT,
  supertype TEXT, subtypes TEXT,         -- JSON array
  national_pokedex_numbers TEXT,         -- JSON array
  image_url TEXT, image_url_large TEXT,
  regulation_mark TEXT,
  metadata_source TEXT NOT NULL REFERENCES source(source_id),
  metadata_confidence REAL DEFAULT 1.0,
  language_of_printing TEXT,             -- for JA cards with no EN equivalent
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
  FOREIGN KEY (set_id, lang) REFERENCES card_set(set_id, lang)
);
CREATE INDEX ix_card_name ON card(name);
CREATE INDEX ix_card_set ON card(set_id, lang);
CREATE INDEX ix_card_illustrator ON card(illustrator);
CREATE INDEX ix_card_pokedex ON card(national_pokedex_numbers);
```

**Why `local_id` is TEXT:** real values include `TG05`, `GG12`, `H30`, `SVP001`, `1a`, and zero-padding is significant (`007` ≠ `7`). Secret rares legitimately sit above `printed_total`.

### 1.2 Catalogue bridge and import bookkeeping (as built, migration 004)

```sql
CREATE TABLE card_external_id (          -- R9: the ids that make mapping an equality check
  card_key    TEXT NOT NULL REFERENCES card(card_key),
  source_id   TEXT NOT NULL REFERENCES source(source_id),  -- 'tcgcsv_live' | 'cardmarket_files'
  external_id TEXT NOT NULL,             -- the marketplace's own product id
  printing    TEXT,                      -- TCGdex's label: 'normal', 'reverse-holofoil', 'holo', 'card'
  observed_at TEXT NOT NULL
);
CREATE UNIQUE INDEX ux_cei_card_id ON card_external_id(   -- migration 008
  card_key, source_id, external_id);
CREATE INDEX ix_cei_product ON card_external_id(source_id, external_id);

CREATE TABLE catalogue_fetch (          -- R10: resumable crawl, one row per set
  set_id TEXT NOT NULL, lang TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('pending','ok','partial','failed')),
  cards_total INTEGER, cards_loaded INTEGER, cards_failed INTEGER,
  fetched_at TEXT, error TEXT,
  PRIMARY KEY (set_id, lang)
);
```

**One row per card and id (migration 008).** The 004 index was
`(card_key, source_id, external_id, COALESCE(printing, ''))`, so one card could hold the
same id twice when the two rows disagreed about the printing: `ecard2:74b` held 84972 as
`reverse` and again with no printing, written by two bridge scripts. The printing is not
part of the identity — a row already hangs off the card row for its own printing — so 008
dropped that index and replaced it with `(card_key, source_id, external_id)`. Measured
before the change on 2026-12-09: 1 duplicate pair, removed, 0 after.

Three sources of ids are merged into `card_external_id`, because no single one covers every printing TCGplayer sells: the card-level `thirdParty` (the default product), `pricing.tcgplayer.<printing>.productId` (keyed by TCGplayer's own printing label), and `variants_detailed[].thirdParty` (per printing, including 1st-edition / pre-release / staff stamps that are separate products). The `printing` column keeps the label verbatim so the mapping step can align it with `market_product.printing` instead of collapsing printings.

Each row's `card_key` is the variant row for **that** printing — the 1st-edition product hangs off `first_edition_holofoil`, the unlimited one off `holofoil` — because the mapping step copies `card_key` into `market_product`, and a product attached to the wrong variant row silently moves a 1st-edition price onto the plain card. Resolution reads the finish (`reverse` → `reverse_holofoil`, `holo` → `holofoil`, `normal` / `unlimited` → `normal`) and, from `variants_detailed`, the stamp or subtype (`1st-edition` selects the `first_edition_*` row).

TCGdex frequently states **one product for two printings** — the same TCGplayer `productId` under both `normal` and `reverse-holofoil` for Scarlet & Violet cards, and one id shared by Base Set's shadowless and 1st-edition-shadowless entries (verified live on `sv02-010`, `sv08-050`, `neo1-9`, `base1-58`). Such an id gets one row per claimed printing rather than being collapsed onto the first, and the import counts it in `ids_shared`. Those products cannot be mapped to a single `card_key` on the id alone: the mapping step must break the tie with `market_product.printing` ("Normal" → `normal`, "Reverse Holofoil" → `reverse_holofoil`) and leave the rest unmapped. An id whose only claims name finishes the card does not carry is counted in `ids_unplaced` and written nowhere — the two counters are measurements, not silent drops.

`card_external_id` is written `INSERT OR IGNORE`: the bridge is a growing identity map, not a snapshot, so a re-import never rewrites history. `market_product` is untouched in this phase — `card_key` stays NULL and `mapping_status` stays `unmapped`.

### 1.1 Marketplace product mapping

```sql
CREATE TABLE market_product (
  product_id TEXT PRIMARY KEY,           -- internal: 'tcg:83461:holofoil' | 'cm:271439'
  source_id TEXT NOT NULL REFERENCES source(source_id),
  external_id TEXT NOT NULL,             -- marketplace's own id
  card_key TEXT NOT NULL REFERENCES card(card_key),
  product_type TEXT NOT NULL CHECK (product_type IN ('raw','graded','sealed','other')),
  printing TEXT,                         -- marketplace's own printing label, verbatim
  condition TEXT,                        -- NM/LP/... for raw single listings
  grading_company TEXT, grade REAL,      -- for graded products / sealed grade not applicable
  url TEXT,
  mapping_confidence REAL NOT NULL DEFAULT 1.0,   -- 0..1
  mapping_method TEXT,                   -- as built: 'id','id+printing', or the reason it is unmapped
                                         -- ('ambiguous','printing_mismatch','printing_conflict',
                                         --  'no_id_match','unsupported_source')
  verified_at TEXT, verified_by TEXT,
  notes TEXT,
  UNIQUE (source_id, external_id, printing, condition, grading_company, grade)
);
CREATE INDEX ix_mp_card ON market_product(card_key, source_id);
CREATE INDEX ix_mp_lowconf ON market_product(mapping_confidence) WHERE mapping_confidence < 0.8;

CREATE TABLE mapping_override (          -- human correction always wins
  card_key TEXT NOT NULL,
  source_id TEXT NOT NULL,
  chosen_product_id TEXT NOT NULL REFERENCES market_product(product_id),
  reason TEXT NOT NULL,
  created_at TEXT NOT NULL,
  PRIMARY KEY (card_key, source_id)
);
```

**How a product gets its `card_key`** (`services/workers/mapping.py`, as built): the id is looked up in `card_external_id`, with `tcgcsv_archive` resolving through the `tcgcsv_live` rows because they are the same TCGplayer catalogue. One candidate row maps the product outright (`mapping_method='id'`, confidence 1.0). A shared id — TCGdex states one product for two printings — is mapped only when `market_product.printing` names exactly one candidate (`'id+printing'`, 0.8); no printing gives `'ambiguous'`, and a printing that names none of the candidates gives `'printing_mismatch'`. A single candidate whose row contradicts the printing (a "1st Edition Holofoil" product against the plain holo row) gives `'printing_conflict'` rather than a mapping. A product whose id is not in the bridge is `'no_id_match'`. Unmapped rows keep `card_key` NULL, `mapping_confidence` 0 and the reason in `mapping_method`; `manual` and `rejected` rows are never touched, so a human decision survives every run. The step writes in pages of 5,000 products with one commit each, because the catalogue crawl writes to the same database.

## 2. Market observations

```sql
CREATE TABLE price_observation (
  observation_id INTEGER PRIMARY KEY,
  product_id TEXT NOT NULL REFERENCES market_product(product_id),
  source_id TEXT NOT NULL REFERENCES source(source_id),
  observed_at TEXT NOT NULL,             -- ISO8601 UTC, the source's own timestamp
  observed_date TEXT NOT NULL,           -- date bucket for daily series
  price_kind TEXT NOT NULL CHECK (price_kind IN
    ('aggregate_market','aggregate_low','aggregate_mid','aggregate_high',
     'aggregate_trend','sale','ask','estimate','manual')),
  value REAL NOT NULL CHECK (value >= 0),
  currency TEXT NOT NULL,                -- 'USD','EUR'
  condition TEXT,                        -- for sale/ask: 'NM','LP','MP','HP','DMG', 'EX+'
  grade REAL, grading_company TEXT,
  is_foil INTEGER,
  sales_count INTEGER,                   -- only when the source actually reports it
  listing_count INTEGER,
  is_estimate INTEGER NOT NULL DEFAULT 0,
  estimate_origin TEXT,                  -- 'graph_image','llm_extraction','user_typed'
  quality TEXT NOT NULL CHECK (quality IN ('verified','normal','suspect','quarantined')),
  quality_reason TEXT,
  run_id INTEGER NOT NULL REFERENCES ingestion_run(run_id),
  ingested_at TEXT NOT NULL,
  UNIQUE (source_id, product_id, observed_date, price_kind, condition, grading_company, grade)
);
CREATE INDEX ix_po_series ON price_observation(product_id, observed_date);
CREATE INDEX ix_po_date ON price_observation(observed_date, source_id);
```

**Invariants enforced by triggers/validators:**
- `is_estimate=1 ⇒ estimate_origin IS NOT NULL`, and estimates are excluded by default from indices, scoring and forecasting (`WHERE is_estimate=0 AND quality IN ('verified','normal')`).
- `price_kind='sale' ⇒ condition IS NOT NULL OR grading_company IS NOT NULL`.
- No row may be inserted for a `product_type='graded'` without `grading_company` and `grade`.
- An aggregate never overwrites a sale: different `price_kind` is a different row.

```sql
CREATE TABLE sale (                      -- transaction-level, when we truly have it
  sale_id TEXT PRIMARY KEY,              -- source-scoped natural key (e.g. ebay item id)
  product_id TEXT NOT NULL REFERENCES market_product(product_id),
  source_id TEXT NOT NULL REFERENCES source(source_id),
  sold_at TEXT NOT NULL,
  price REAL NOT NULL, shipping REAL, total REAL NOT NULL,
  currency TEXT NOT NULL,
  condition TEXT, grade REAL, grading_company TEXT, cert_number TEXT,
  quantity INTEGER DEFAULT 1,
  listing_type TEXT,                     -- 'auction','bin','best_offer'
  best_offer_accepted INTEGER,           -- true only when evidenced
  dedupe_hash TEXT NOT NULL,             -- cross-source duplicate detection
  suspicious INTEGER DEFAULT 0, suspicious_reason TEXT,
  raw_title TEXT, raw_url TEXT,
  run_id INTEGER NOT NULL REFERENCES ingestion_run(run_id),
  UNIQUE (source_id, sale_id),
  UNIQUE (dedupe_hash)
);
CREATE INDEX ix_sale_product ON sale(product_id, sold_at);
```

```sql
CREATE TABLE listing_snapshot (          -- active listings / supply depth
  product_id TEXT NOT NULL REFERENCES market_product(product_id),
  source_id TEXT NOT NULL REFERENCES source(source_id),
  observed_date TEXT NOT NULL,
  active_count INTEGER, lowest_ask REAL, median_ask REAL, currency TEXT,
  run_id INTEGER NOT NULL REFERENCES ingestion_run(run_id),
  PRIMARY KEY (product_id, source_id, observed_date)
);

CREATE TABLE daily_bar (                -- materialised, derived, rebuildable
  product_id TEXT NOT NULL REFERENCES market_product(product_id),
  bar_date TEXT NOT NULL,
  open REAL, high REAL, low REAL, close REAL,     -- only when transaction-level exists
  agg_market REAL, agg_low REAL, agg_trend REAL,  -- aggregates (always available)
  currency TEXT NOT NULL,
  n_observations INTEGER NOT NULL, n_sales INTEGER,
  staleness_days INTEGER NOT NULL,
  is_interpolated INTEGER NOT NULL DEFAULT 0,
  bar_source TEXT NOT NULL,                       -- 'derived'
  PRIMARY KEY (product_id, bar_date)
);
```

`daily_bar.is_interpolated` is what the chart uses to draw a dashed section instead of pretending a price existed on a day it did not. `open/high/low` stay `NULL` unless `n_sales` gives genuine intraday dispersion — **no candlesticks from daily averages.**

**As built (migration 005).** `bar_day(source_id, bar_date, bars, carried, built_at)` records which captured days are materialised, so the nightly `derive.daily_bars` job builds only the days newer than the last one instead of rebuilding the window. It is derived bookkeeping like `daily_bar` itself: an empty or partial ledger is reconciled from the bars that already exist (`seed_bar_days`) rather than triggering a rebuild, and `ix_bar_date` exists because `daily_bar`'s primary key cannot serve a date-range scan.

## 3. Grading

```sql
CREATE TABLE grading_company_spec (
  company TEXT NOT NULL, tier TEXT NOT NULL,
  fee_usd REAL NOT NULL, max_declared_value REAL, turnaround_days_min INTEGER,
  turnaround_days_max INTEGER, min_cards INTEGER DEFAULT 1, membership_required TEXT,
  effective_date TEXT NOT NULL, source_url TEXT, verified_at TEXT,
  PRIMARY KEY (company, tier, effective_date)
);

CREATE TABLE pop_snapshot (             -- append-only, our own growth series
  snapshot_id INTEGER PRIMARY KEY,
  card_key TEXT NOT NULL REFERENCES card(card_key),
  grading_company TEXT NOT NULL,
  spec_id TEXT,                          -- PSA specID or grader's own key
  grade_bucket TEXT NOT NULL,            -- '10','9','8','7','<=6','total'
  population INTEGER NOT NULL,
  observed_date TEXT NOT NULL,
  source_id TEXT NOT NULL REFERENCES source(source_id),
  run_id INTEGER NOT NULL REFERENCES ingestion_run(run_id),
  UNIQUE (card_key, grading_company, grade_bucket, observed_date)
);

CREATE TABLE grading_estimate (          -- user-facing analysis, reproducible
  estimate_id INTEGER PRIMARY KEY,
  card_key TEXT NOT NULL,
  created_at TEXT NOT NULL,
  raw_price REAL, raw_price_source TEXT, raw_price_asof TEXT,
  graded_values TEXT NOT NULL,            -- JSON {company: {grade: {value, source, asof}}}
  fees TEXT NOT NULL,                     -- JSON, from grading_company_spec
  assumptions TEXT NOT NULL,              -- JSON: fees, shipping, tax, sell_fee_pct
  expected_profit REAL, expected_roi REAL,
  break_even_grade TEXT, break_even_purchase REAL,
  scenarios TEXT NOT NULL,                -- JSON bear/base/bull
  probability_model TEXT,                 -- NULL or model_version id
  data_quality TEXT NOT NULL,
  model_version_id INTEGER REFERENCES model_version(model_version_id)
);

CREATE TABLE condition_analysis (        -- CV output, observations only
  analysis_id INTEGER PRIMARY KEY,
  card_key TEXT, user_item_id INTEGER,
  created_at TEXT NOT NULL,
  front_image_path TEXT NOT NULL, back_image_path TEXT,
  centering_front TEXT, centering_back TEXT,   -- JSON {left,right,top,bottom, ratio, confidence}
  defects TEXT NOT NULL,                  -- JSON [{region, type, severity, confidence, bbox}]
  measurements_valid INTEGER NOT NULL,    -- 0 => measurements must be discarded
  abstained INTEGER NOT NULL, abstain_reason TEXT,
  model_versions TEXT,                    -- JSON {detector, segmenter}
  user_grade_probabilities TEXT           -- JSON, optional, user-supplied
);
```

## 4. Social and creator intelligence

```sql
CREATE TABLE creator (
  creator_id TEXT PRIMARY KEY,
  platform TEXT NOT NULL CHECK (platform IN ('youtube','reddit','x','discord','blog','other')),
  handle TEXT NOT NULL, display_name TEXT, channel_url TEXT, subscriber_count INTEGER,
  first_seen TEXT NOT NULL, last_seen TEXT,
  sponsorship_disclosures TEXT,           -- JSON array, verbatim quotes
  is_followed INTEGER DEFAULT 0,
  UNIQUE (platform, handle)
);

CREATE TABLE social_item (               -- the post/video itself (metadata only)
  item_id TEXT PRIMARY KEY,              -- '{platform}:{native_id}'
  platform TEXT NOT NULL,
  creator_id TEXT REFERENCES creator(creator_id),
  published_at TEXT NOT NULL,
  title TEXT, url TEXT NOT NULL,
  views INTEGER, likes INTEGER, comments INTEGER,
  engagement_rate REAL,
  is_repost INTEGER DEFAULT 0,           -- duplicates/reposts must not count as independent
  duplicate_of TEXT,
  retention_expires_at TEXT,             -- Reddit <=48h guidance, YouTube 30d on revocation
  source_id TEXT NOT NULL REFERENCES source(source_id),
  run_id INTEGER NOT NULL REFERENCES ingestion_run(run_id)
);

CREATE TABLE social_mention (            -- extraction output, not raw text
  mention_id INTEGER PRIMARY KEY,
  item_id TEXT NOT NULL REFERENCES social_item(item_id),
  card_key TEXT REFERENCES card(card_key),
  extracted_name TEXT NOT NULL,          -- verbatim string as spoken/written
  match_confidence REAL NOT NULL,
  stance TEXT CHECK (stance IN ('buy','sell','grade','hold','avoid','neutral','unclear')),
  sentiment REAL CHECK (sentiment BETWEEN -1 AND 1),
  context_quote TEXT,                    -- <=25 words, with attribution
  timestamp_seconds INTEGER,             -- deep link into a video
  predicted_price REAL, predicted_timeframe_days INTEGER,
  reason_text TEXT,
  extractor TEXT NOT NULL,               -- 'rules-v1','llm-v1'
  extractor_confidence REAL NOT NULL,
  created_at TEXT NOT NULL
);
CREATE INDEX ix_mention_card ON social_mention(card_key, created_at);

CREATE TABLE creator_prediction (        -- append-only accountability record
  creator_prediction_id INTEGER PRIMARY KEY,
  creator_id TEXT NOT NULL REFERENCES creator(creator_id),
  item_id TEXT REFERENCES social_item(item_id),
  card_key TEXT REFERENCES card(card_key),
  published_at TEXT NOT NULL,
  stance TEXT NOT NULL,
  target_price REAL, timeframe_days INTEGER,
  price_at_publication REAL, price_currency TEXT, price_product_id TEXT,
  price_asof TEXT, price_staleness_days INTEGER,
  evidence_quote TEXT, evidence_url TEXT,
  card_match_confidence REAL NOT NULL,
  supersedes_id INTEGER REFERENCES creator_prediction(creator_prediction_id),
  created_at TEXT NOT NULL
);

CREATE TABLE creator_prediction_eval (   -- one row per checkpoint, never updated
  creator_prediction_id INTEGER NOT NULL REFERENCES creator_prediction(creator_prediction_id),
  horizon_days INTEGER NOT NULL CHECK (horizon_days IN (7,30,90,180,365)),
  evaluated_at TEXT NOT NULL,
  price_then REAL, price_now REAL, return_pct REAL,
  market_index_return_pct REAL,          -- same-window benchmark
  card_index_return_pct REAL,
  direction_correct INTEGER,
  target_reached INTEGER,
  data_sufficient INTEGER NOT NULL,
  PRIMARY KEY (creator_prediction_id, horizon_days)
);

CREATE TABLE creator_scorecard (        -- materialised, recomputed nightly
  creator_id TEXT NOT NULL REFERENCES creator(creator_id),
  asof TEXT NOT NULL,
  n_predictions INTEGER, n_evaluated INTEGER, n_distinct_cards INTEGER,
  directional_accuracy REAL, avg_return REAL, median_return REAL,
  max_drawdown REAL, excess_vs_market REAL,
  avg_days_to_peak INTEGER, early_prediction_rate REAL, consistency REAL,
  sample_size_tier TEXT,                 -- 'insufficient','small','moderate','large'
  shrunk_accuracy REAL,                  -- empirical-Bayes shrunk estimate
  ci_low REAL, ci_high REAL,
  PRIMARY KEY (creator_id, asof)
);
```

`shrunk_accuracy` exists specifically so a 5-for-5 creator is not ranked above a 120-of-200 creator: the estimate is shrunk toward the base rate with weight proportional to sample size, and the UI shows the interval.

## 5. News and catalysts

```sql
CREATE TABLE news_item (
  news_id TEXT PRIMARY KEY,
  source_id TEXT NOT NULL REFERENCES source(source_id),
  published_at TEXT NOT NULL,
  title TEXT NOT NULL, url TEXT NOT NULL UNIQUE,
  publisher TEXT, excerpt TEXT,          -- <=2 sentences, attributed
  category TEXT,                         -- 'set_release','reprint','restock','tournament','anime','policy','rumor'
  is_confirmed INTEGER,                  -- 0/1/NULL(unknown) — rumors are labelled
  retrieved_at TEXT NOT NULL
);

CREATE TABLE catalyst (
  catalyst_id INTEGER PRIMARY KEY,
  kind TEXT NOT NULL,                    -- 'set_release','reprint','game_release','anniversary','rule_change','grading_fee_change',...
  title TEXT NOT NULL,
  starts_at TEXT, ends_at TEXT,
  confidence TEXT NOT NULL CHECK (confidence IN ('confirmed','likely','rumor')),
  news_id TEXT REFERENCES news_item(news_id),
  source_url TEXT NOT NULL,
  description TEXT
);

CREATE TABLE catalyst_impact (           -- card ←→ catalyst, with reasoning
  catalyst_id INTEGER NOT NULL REFERENCES catalyst(catalyst_id),
  card_key TEXT REFERENCES card(card_key),
  pokemon_name TEXT, set_id TEXT, illustrator TEXT,
  direction TEXT CHECK (direction IN ('positive','negative','unclear')),
  rationale TEXT NOT NULL,
  strength REAL,
  PRIMARY KEY (catalyst_id, card_key)
);
```

## 6. Forecasts, scores, models

```sql
CREATE TABLE model_version (
  model_version_id INTEGER PRIMARY KEY,
  family TEXT NOT NULL,                  -- 'naive','drift','ets','arima','lightgbm_quantile','chronos_bolt'
  version TEXT NOT NULL,
  trained_at TEXT, train_window TEXT, feature_set TEXT,
  params TEXT,                           -- JSON
  artifact_path TEXT,
  status TEXT NOT NULL CHECK (status IN ('candidate','champion','retired','failed')),
  promoted_at TEXT, retired_at TEXT,
  promotion_reason TEXT
);

CREATE TABLE backtest_run (
  backtest_run_id INTEGER PRIMARY KEY,
  model_version_id INTEGER NOT NULL REFERENCES model_version(model_version_id),
  started_at TEXT NOT NULL, finished_at TEXT,
  split_scheme TEXT NOT NULL,            -- 'rolling_origin', folds, gap_days
  universe_size INTEGER, n_predictions INTEGER,
  mase REAL, mape REAL, rmse REAL, pinball_50 REAL, crps REAL,
  directional_accuracy REAL, brier REAL, calibration_slope REAL,
  coverage_80 REAL, coverage_95 REAL,
  avg_simulated_return REAL, sharpe_like REAL, max_drawdown REAL,
  after_costs_return REAL,
  baseline_comparison TEXT,              -- JSON: {baseline: {metric: value}}
  notes TEXT
);

CREATE TABLE prediction (                -- APPEND-ONLY journal
  prediction_id INTEGER PRIMARY KEY,
  card_key TEXT NOT NULL REFERENCES card(card_key),
  product_id TEXT REFERENCES market_product(product_id),
  generated_at TEXT NOT NULL,
  asof_date TEXT NOT NULL,               -- last observation used; no later data allowed
  horizon_days INTEGER NOT NULL CHECK (horizon_days IN (7,30,90,180,365)),
  model_version_id INTEGER NOT NULL REFERENCES model_version(model_version_id),
  point_estimate REAL, currency TEXT,
  p10 REAL, p50 REAL, p90 REAL,
  prob_up REAL, prob_significant_up REAL, prob_down REAL,
  expected_return REAL, downside_p10 REAL,
  bear_case REAL, base_case REAL, bull_case REAL,
  confidence REAL NOT NULL CHECK (confidence BETWEEN 0 AND 1),
  abstained INTEGER NOT NULL DEFAULT 0,
  abstain_reason TEXT,
  feature_snapshot_id INTEGER REFERENCES feature_snapshot(feature_snapshot_id),
  evidence TEXT NOT NULL,                -- JSON: sources, obs counts, warnings
  supersedes_id INTEGER REFERENCES prediction(prediction_id),
  reevaluate_by TEXT NOT NULL,
  CHECK (abstained = 1 OR point_estimate IS NOT NULL)
);
CREATE INDEX ix_pred_card ON prediction(card_key, horizon_days, generated_at);

CREATE TABLE prediction_outcome (        -- filled in later, never rewrites the prediction
  prediction_id INTEGER NOT NULL REFERENCES prediction(prediction_id),
  evaluated_at TEXT NOT NULL,
  realised_price REAL, realised_asof TEXT, price_staleness_days INTEGER,
  abs_error REAL, pct_error REAL, direction_correct INTEGER,
  within_p10_p90 INTEGER,
  data_sufficient INTEGER NOT NULL,
  PRIMARY KEY (prediction_id, evaluated_at)
);

CREATE TABLE feature_snapshot (
  feature_snapshot_id INTEGER PRIMARY KEY,
  card_key TEXT NOT NULL, asof_date TEXT NOT NULL,
  features TEXT NOT NULL,                -- JSON, versioned schema name included
  feature_set_version TEXT NOT NULL,
  n_observations INTEGER, staleness_days INTEGER,
  computed_at TEXT NOT NULL,
  UNIQUE (card_key, asof_date, feature_set_version)
);

CREATE TABLE score_snapshot (
  card_key TEXT NOT NULL, asof_date TEXT NOT NULL,
  opportunity REAL, technical_strength REAL, fundamental_value REAL,
  social_momentum REAL, supply_scarcity REAL, demand_strength REAL,
  grading_potential REAL, liquidity REAL,
  long_term_potential REAL, short_term_potential REAL,
  risk REAL, confidence REAL, data_quality REAL,
  components_available TEXT NOT NULL,     -- JSON: which components contributed
  weights_applied TEXT NOT NULL,          -- JSON: after renormalisation
  recommendation TEXT NOT NULL,
  correlated_pairs TEXT,                  -- JSON: e.g. [["technical","momentum"]]
  rationale TEXT NOT NULL,                -- JSON: per-component drivers + evidence refs
  PRIMARY KEY (card_key, asof_date)
);

CREATE TABLE market_index (
  index_id TEXT PRIMARY KEY,             -- 'pmkt_all','vintage','sv','ir','psa10','jp'
  name TEXT NOT NULL, methodology TEXT NOT NULL,   -- human-readable weighting rules
  created_at TEXT NOT NULL
);

CREATE TABLE market_index_value (
  index_id TEXT NOT NULL REFERENCES market_index(index_id),
  value_date TEXT NOT NULL,
  value REAL NOT NULL, n_constituents INTEGER NOT NULL,
  coverage_pct REAL,                     -- share of universe with usable data
  methodology_version TEXT NOT NULL,
  PRIMARY KEY (index_id, value_date)
);
```

## 7. Portfolio and paper trading

```sql
CREATE TABLE collection_item (
  item_id INTEGER PRIMARY KEY,
  card_key TEXT REFERENCES card(card_key),
  sealed_product_id TEXT,
  kind TEXT NOT NULL CHECK (kind IN ('raw','graded','sealed')),
  quantity INTEGER NOT NULL DEFAULT 1,
  condition TEXT,                        -- raw
  grading_company TEXT, grade REAL, cert_number TEXT,   -- graded
  purchase_price REAL NOT NULL, purchase_currency TEXT NOT NULL,
  purchase_date TEXT NOT NULL,
  purchase_fees REAL DEFAULT 0, purchase_source TEXT,
  collection_name TEXT,                  -- user-defined grouping
  storage_location TEXT, notes TEXT,
  image_front TEXT, image_back TEXT,
  status TEXT NOT NULL DEFAULT 'owned' CHECK (status IN ('owned','grading','sold','lost')),
  deleted_at TEXT,
  created_at TEXT NOT NULL
);

CREATE TABLE transaction (               -- realised sales
  transaction_id INTEGER PRIMARY KEY,
  item_id INTEGER REFERENCES collection_item(item_id),
  card_key TEXT,
  kind TEXT NOT NULL CHECK (kind IN ('buy','sell')),
  quantity INTEGER NOT NULL DEFAULT 1,
  price REAL NOT NULL, currency TEXT NOT NULL,
  fees REAL DEFAULT 0, shipping REAL DEFAULT 0, tax REAL DEFAULT 0,
  occurred_at TEXT NOT NULL, venue TEXT,
  note TEXT
);

CREATE TABLE grading_submission (
  submission_id INTEGER PRIMARY KEY,
  company TEXT NOT NULL, tier TEXT NOT NULL, service_level TEXT,
  submitted_at TEXT, returned_at TEXT, order_number TEXT,
  cost_total REAL, shipping_cost REAL, insurance_cost REAL,
  status TEXT NOT NULL CHECK (status IN ('planned','submitted','in_transit','grading','returned','cancelled')),
  notes TEXT
);

CREATE TABLE grading_submission_item (
  submission_id INTEGER NOT NULL REFERENCES grading_submission(submission_id),
  item_id INTEGER NOT NULL REFERENCES collection_item(item_id),
  expected_grade REAL, expected_value REAL,
  actual_grade REAL, actual_value REAL,
  PRIMARY KEY (submission_id, item_id)
);

CREATE TABLE paper_portfolio (
  paper_id INTEGER PRIMARY KEY, name TEXT NOT NULL,
  starting_balance REAL NOT NULL, currency TEXT NOT NULL,
  fee_model TEXT NOT NULL, created_at TEXT NOT NULL
);

CREATE TABLE paper_trade (
  paper_trade_id INTEGER PRIMARY KEY,
  paper_id INTEGER NOT NULL REFERENCES paper_portfolio(paper_id),
  card_key TEXT NOT NULL, side TEXT NOT NULL CHECK (side IN ('buy','sell','grade')),
  quantity INTEGER NOT NULL DEFAULT 1,
  decision_price REAL NOT NULL, executed_price REAL NOT NULL,   -- slippage modelled
  fees REAL NOT NULL, shipping REAL NOT NULL, fill_probability REAL NOT NULL,
  decided_at TEXT NOT NULL, executed_at TEXT,
  signal_source TEXT,                    -- scanner id / prediction id that triggered it
  note TEXT
);

CREATE TABLE paper_position (
  paper_id INTEGER NOT NULL, card_key TEXT NOT NULL,
  quantity INTEGER NOT NULL, cost_basis REAL NOT NULL,
  opened_at TEXT NOT NULL, closed_at TEXT,
  PRIMARY KEY (paper_id, card_key)
);
```

## 8. Operations

```sql
CREATE TABLE ingestion_run (
  run_id INTEGER PRIMARY KEY,
  source_id TEXT NOT NULL REFERENCES source(source_id),
  job_name TEXT NOT NULL, started_at TEXT NOT NULL, finished_at TEXT,
  status TEXT NOT NULL CHECK (status IN ('running','ok','partial','failed','skipped')),
  rows_fetched INTEGER DEFAULT 0, rows_loaded INTEGER DEFAULT 0,
  rows_rejected INTEGER DEFAULT 0, bytes INTEGER,
  error TEXT, next_retry_at TEXT
);

CREATE TABLE data_quality_issue (
  issue_id INTEGER PRIMARY KEY,
  run_id INTEGER REFERENCES ingestion_run(run_id),
  source_id TEXT, card_key TEXT, product_id TEXT,
  severity TEXT NOT NULL CHECK (severity IN ('info','warn','error')),
  kind TEXT NOT NULL,                    -- 'missing_source','stale','outlier','id_conflict','duplicate_sale','bad_scale'
  detail TEXT NOT NULL, detected_at TEXT NOT NULL,
  resolved_at TEXT
);

CREATE TABLE fx_rate (
  base TEXT NOT NULL, quote TEXT NOT NULL, rate_date TEXT NOT NULL,
  rate REAL NOT NULL, source TEXT NOT NULL,
  PRIMARY KEY (base, quote, rate_date)
);

CREATE TABLE alert_rule (
  rule_id INTEGER PRIMARY KEY, kind TEXT NOT NULL,
  card_key TEXT, filters TEXT,           -- JSON
  threshold REAL, sensitivity TEXT, cooldown_hours INTEGER DEFAULT 24,
  enabled INTEGER DEFAULT 1, created_at TEXT NOT NULL
);

CREATE TABLE alert (
  alert_id INTEGER PRIMARY KEY,
  rule_id INTEGER REFERENCES alert_rule(rule_id),
  card_key TEXT, kind TEXT NOT NULL,
  triggered_at TEXT NOT NULL, payload TEXT NOT NULL,
  dedupe_key TEXT NOT NULL, read_at TEXT, dismissed_at TEXT,
  UNIQUE (dedupe_key)
);

CREATE TABLE job_lock (                  -- APScheduler + advisory locks for one-off jobs
  lock_name TEXT PRIMARY KEY, owner TEXT NOT NULL,
  acquired_at TEXT NOT NULL, expires_at TEXT NOT NULL
);
```

## 9. Materialised views / indexes needed for page speed

| View | Purpose |
|---|---|
| `latest_known_price` | **built** — `latest_price` + `age_days` + `is_current` (§0.2) |
| `current_price` | **built** — the same rows filtered to `is_current = 1` |
| `v_card_latest` | latest price per (card_key, source, variant) + staleness + `data_mode` |
| `v_card_summary` | one row per card: latest raw price, latest graded prices, 7/30/90-day change, score, confidence, recommendation |
| `v_series_daily` | `daily_bar` pivoted to (card_key, date, source) for chart API |
| `v_liquidity` | observation counts, median gap between observations, listing depth → liquidity score |
| `v_scanner_base` | pre-joined feature + score + latest price table for the 14 scanners |

Indexes: `price_observation(product_id, observed_date)`, `price_observation(observed_date, source_id)`, `card(name)`, `card(set_id, lang)`, `social_mention(card_key, created_at)`, `prediction(card_key, horizon_days, generated_at)`, `sale(product_id, sold_at)`.

## 10. Append-only enforcement

```sql
CREATE TRIGGER prediction_no_update BEFORE UPDATE ON prediction
WHEN OLD.abstained = NEW.abstained AND OLD.point_estimate IS NOT NEW.point_estimate
BEGIN SELECT RAISE(ABORT, 'prediction journal is append-only; insert a superseding row'); END;
```

Equivalent guards on `creator_prediction`, `creator_prediction_eval`, `pop_snapshot`, `price_observation` (value mutation), and `sale`. Corrections are new rows plus a `data_quality_issue` reference explaining the correction — never a silent edit.

Two execution details, both tested (`tests/test_append_only.py`):

1. **`PRAGMA recursive_triggers=ON` is required.** `INSERT OR REPLACE` resolves a uniqueness conflict with an implicit delete, and SQLite does not fire `BEFORE DELETE` triggers for it unless recursive triggers are enabled. Without the pragma, `INSERT OR REPLACE INTO price_observation` rewrites a measured value and bypasses both guards. `db.connect()` sets it.
2. **A day is one row per kind.** `ux_po_identity` is keyed on `observed_date`, not `observed_at`, so an in-day correction cannot be a second row without making the day's value ambiguous. The in-day path is therefore: quarantine the row (`quality='quarantined'` + `quality_reason`) and record a `data_quality_issue`. A re-measurement on a later day is a new row.

## 11. Sizing (order of magnitude)

| Table | Rows at 1 year | Notes |
|---|---|---|
| `card` | ~40–60k | EN+JA, variants expanded |
| `market_product` | ~80–120k | TCGplayer printings + Cardmarket + graded |
| `price_observation` | ~60–100M | dominant table → parquet + DuckDB, SQLite holds snapshots |
| `daily_bar` | ~40M | derived from above |
| `social_mention` | ~0.5–2M | |
| `prediction` | ~1–5M | cards × horizons × runs with data |
| `news_item` | ~50–200k | |

`price_observation` at that scale does not belong in SQLite as the primary store. The parquet lake is authoritative for series; SQLite keeps a rolling window (e.g. 400 days) of `daily_bar` plus latest values, rebuilt from parquet. That keeps page loads fast on a consumer desktop without pretending a phone-class database can scan 100M rows.
