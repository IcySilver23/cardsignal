# Roadmap

Ordered by dependency: each step is what the next one needs.

1. **Price every card in the catalogue — closed 2026-12-09.** 31,908 of 32,243 cards show
   an observed USD price (99.0%). The 335 left are three separate problems: **116** are
   listed only on Cardmarket, so they show its EUR price with the currency named (83 its
   average, 33 its trend) and stay out of every USD total, band and change; **7** are
   mapped to a TCGplayer product the lake never observed a market value for; **153** have
   no mapped product. Today's pass closed the last decisions the 2026-12-08 audit left
   (`docs/TCGPLAYER_GAP_819.md`): **13 rows priced** from a same-number match whose name
   was an abbreviation or a TCGplayer typo (`neo4:33`, `sm10:172`, `sm5:137`/`138`/`170`/
   `171`, `sm6:118`/`146`, `sm8:174`-`177`), and **29 recorded as having no product of
   their own** (22 alternate-art `a`/`b` rows whose one product already prices the base
   row, 4 not listed, 2 that would put one product on two cards, 1 already priced). The
   EUR-basis fix the same day moved 59 rows that used to show EUR to no price, because
   their own version — holo rows whose product is the plain print, reverse rows — is not
   in the Cardmarket file; the plain sibling row holds that price. `scripts/price_gap.py`
   prints the split per set and how many of the Cardmarket-only rows show EUR,
   `scripts/unmapped_tcgplayer.py` per card, and the nightly order is capture -> map ->
   bars -> signals. **Next: item 3.**

2. **Give every priced card its history — closed 2026-12-10.** The series API defaults
to `days=0`, which returns every bar the card has instead of the last 365, and each
series carries `last_print`: the day the newest drawable value was observed, not the
carried bar's own date. `build_bars --days 0` then rebuilt the whole lake for every
mapped product on 2026-12-10: 31,397,217 archive bars for 33,625 products over 1,033
days (2024-02-08 to 2026-12-06, 16,230 carried) in 5,452 s, plus the live and Cardmarket
bars, for 31,564,203 rows. `build_signals` followed over that deeper history and wrote
31,908 of 32,090 cards in 1,581.9 s, its as-of dates now running 2024-03-13 to
2026-12-06. The band still opens on `All`, and a checked card page (`bw11:RC1`) states
`1,033 prints · USD · tcgcsv_archive · 2024-02-08 to 2026-12-06 · last print 2026-12-06`
and draws a line through all 1,033 points; `30D`, `90D` and `1Y` (365 days) still narrow
the view. The database is now 6.1 GB. Two follow-ups, neither blocking: the scheduler's
`--missing` run still builds the default 400-day window, so the deeper history only
changes when `--days 0` is run on purpose; and the page states the print count from the
series it drew, so a card whose product starts late shows its own first date, not the
lake's.

3. **Ingest graded sales — started 2026-12-10.** `migrations/009_graded_sale.sql` added the
   table the site was missing: one row per slab sale, keyed by card, grader and grade, with
   the day, price, currency and source. It is append-only (triggers refuse UPDATE and
   DELETE), because a sale is an observation, and it hangs off `card` rather than
   `market_product` — no capture source publishes a graded catalogue, so a product id would
   have had to be invented. `scripts/import_graded_sales.py` reads a CSV the user owns (an
   eBay sold export or their own sales) with `--template`, `--dry-run` and `--json`; the same
   file twice imports nothing the second time, since a sale is identified by its item id when
   the file has one and by a hash of card, grader, grade, day, price and cert when it does
   not. A row that cannot be stated exactly is refused with its line number and reason: an
   unknown or ambiguous card (the message names the printings the set holds), a grader
   outside PSA/BGS/CGC/SGC/TAG/ACE, a grade that is not 1–10 in half steps, a date that is
   not a date or is in the future, a non-positive price, or a currency other than USD or EUR
   (nothing is converted). The card page's "Raw versus graded" panel lists the imported sales
   per grader and grade, with a median only when those sales share one currency, and says so
   plainly when a card has none. The import also checks the source's access basis: only a
   `user_export` source is accepted, so a graded sale can never be filed under `tcgcsv_live`,
   `tcgcsv_archive`, `cardmarket_files` or `internal` and read as a price those marketplaces
   published. Measured 2026-12-10: **0 rows** in the live database — there is no graded file
   to import yet, and nothing was seeded to pretend otherwise. What is left    for this item is the file itself; item 4 starts from it. **Automatic source, added
   2026-12-10:** `scripts/fetch_graded_prices.py` reads eBay sold listings through
   CompsAPI's card layer, which names the grader and the grade on every row, and stores
   them as `source_id='compsapi'` beside any imported file. A row is kept only when the
   listing is graded, names a known grader, carries a grade that parses, a USD price, a
   sold date and a card number that matches the card asked about; everything else is
   counted and named. The key is the user's own (`COMPSAPI_KEY`); the free plan is 100
   requests a month at 10 a minute, so `--limit` is a request budget and the run waits
   between calls. `--check` shows the quota and spends nothing. Nothing has been fetched
   yet: no key is configured. **Key-free path, added 2026-12-10:** `scripts/fetch_graded_quotes.py`
   reads PriceCharting's public card page, which needs no key, no account and no quota, and
   carries a current value for Ungraded, Grade 7, Grade 8, Grade 9, Grade 9.5 and PSA 10.
   Those are a price guide's valuations, not sales, so they go to `graded_quote` (migration
   011) and never to `graded_sale`; the ladder uses one only for a grade that has no sale and
   marks the row `guide`. The Grade 7-9.5 columns name no company, so they are stored as
   `GENERIC` and get no ladder — a fee schedule for "any company" does not exist. A page is
   accepted only when its heading names the same card number; a search that lands elsewhere
   is refused, and so is a page whose heading names the right number but another card — a
   search for `Charizard Star 104` lands on a Pikachu Gold Star #104 page, which the first
   version of this check accepted. **Full price guide, added 2026-12-10:** the page's
   `Full Price Guide` table carries more than the summary row — Ungraded, Grade 1 to 9.5,
   and a value for each company at grade 10 (TAG, ACE, SGC, CGC, PSA, BGS). That table is
   now what the fetcher reads, so one page gives 16 values per card. `BGS 10 Black` and
   `CGC 10 Pristine` are separate products and are left out rather than folded into the
   plain 10. Lower grades are published only as a generic grade, so a PSA 9 or a CGC 9
   value does not exist on this source and is not invented. A full-catalogue backfill runs
   at one page a second and is resumable: a card read in the last 7 days is skipped, so a
   stopped run continues where it left off. Measured 2026-12-10: 24 cards and 343 values
   when the backfill started; 8 pages refused as ambiguous (two cards with the same number
   in the same set, e.g. Rocket's Mewtwo 8 winner and jumbo).

4. **Build the raw-versus-graded comparison — started 2026-12-10.**
   **Bulk read, added 2026-12-14:** the per-card reader is no longer the main path. A
   PriceCharting set page carries Ungraded, Grade 9 and PSA 10 for 150 cards in one
   request, so `scripts/import_set_quotes.py` read all 169 mapped sets in 169 s and wrote
   30,199 values for 15,208 cards (cards with a guide value 2,992 -> 15,655). It matches a
   row by number and printing, so a reverse-holo or 1st-edition row never lands on the
   plain card. It stores the two grades a grading decision needs and leaves the card
   page's other 14 values to the per-card reader, which still runs for one card on demand
   (`--card`). Migration 020 records `picked_by='set_page'`, and the card page says the
   value came from the set page. Cards whose PSA 10 is over 20x their own grade 9 are left
   out of the worth-grading rank (774 today) because a gap that size is a source error,
   not a market.
   **The collection, added 2026-12-14:** migration 021 adds `holding` (one row per card),
   the card page gets an **I own this** button, and `#/collection` answers the second
   question the product exists for: for each card you own, what it sells for raw, what it
   sells for at grade 9 and 10, what grading costs, the expected profit at a chance of a
   10 you set, the break-even grade and a verdict. The chance is in the URL
   (`#/collection/30`) so the page, its chips and the numbers cannot disagree. The plan is
   arithmetic on guide values, and it says so; a card with no raw price, no guide value or
   no fee row says which one is missing. A card can be marked **from a search result and
   from a catalogue row or tile**, so a collection of 50 cards is 50 presses, not 50 page
   loads; the search and catalogue queries return `owned` for that.
   **The chance of a 10, added 2026-12-14:** it is observed, not assumed. PSA's population
   report says how many copies of a set it graded and how many are 10s; CardTrack
   republishes that share for every English set under CC-BY 4.0, and
   `scripts/import_gem_rates.py` stores it in `gem_rate` (migration 022). A card's chance
   is its set's share, printed with the counts, the source and the date. The owner can
   still replace it with their own figure, and a set with no rate falls back to 30% and
   says so. The share describes the copies people sent in, which is not the odds for one
   copy, and the page says that too. The importer downloads the CardTrack file itself, so
   one command refreshes every set, and the card page prints the set's rate with its
   counts, its source and its date.
   **A card's own rate, added 2026-12-14:** PSA publishes each card's count too, and
   CompsAPI serves it with a free key (100 requests a month).
   `scripts/import_card_pop.py` spends one request per card you own, refuses an answer
   that does not name that card's number and name, and stores `card_pop` (migration 023).
   The chance is then your own figure, else the card's own rate, else its set's, else 30%
   labelled as an assumption, and the row says which one it used. The key is read from
   `COMPSAPI_KEY` or from `data/compsapi.key`. A card PSA files without a collector
   number (some vintage cards are listed as the pack's foil, number 000) is refused,
   because the number cannot confirm the match.
   Sold slab prices: `scripts/fetch_graded_prices.py --owned` reads the cards you own through
   CompsAPI (eBay sold listings), stores each sale with its sold day, source and read day,
   and the collection plan uses the median sold price for grade 9 and 10, printing the
   PriceCharting guide value beside it. A listing must agree with the card's year, language
   and edition    and must not say Shadowless or anniversary reprint — a number alone is not
   an identity. The raw price gets the same treatment: a 1st-edition card whose
   marketplace price is below the same card's unlimited printing has a price from
   another printing, so the plan and the grading list refuse it and name both numbers.
   PriceCharting's set page publishes an ungraded value per printing, so the importer now
   stores it (`guide_ungraded`, migration 025) and that value prices such a card while the
   marketplace number is refused. The list and the two pages say which value is in use. For those, the card page has a **Pick the
   PSA spec for this card** block (and `scripts/pick_card_spec.py` does the same on the
   command line): it lists the candidates from this card's set and stores the one you
   pick in `card_spec` (migration 024), reading it back from PSA first. The import then
   reads that spec by id, and the card page names it. `migrations/010_grading_fee.sql`
   adds `grading_company_spec`: one row per company, tier and effective date, carrying the
   fee, both postage legs, the declared-value cap, the page the figures came from and the day
   they were checked. It is append-only, so a new price list is a new row and the old one
   stays as the record of what was in force before. `scripts/import_grading_fees.py` reads
   that schedule from a CSV and refuses a row without an http(s) source page, with a
   non-positive fee, a non-USD currency, an unknown company or a date that is not a date.
   `packages/grading/economics.py` then computes, per company, `net = median × (1 − 13.25%)
   − $0.30 − $8` and `profit = net − (fee + postage out + postage back + $1.50 supplies) −
   net(raw)`, picks the cheapest tier whose declared-value cap the top sale fits under, and
   reports the break-even grade: the lowest grade whose profit is not negative, or "none at
   these fees". The card page draws that ladder under the graded sales and refuses, naming
   the missing input, when there is no raw price, no imported sale, no fee row for that
   company, or a currency that does not match. Not modelled, and said so: upcharge risk,
   insurance, grade odds. **Fees imported 2026-12-10:** 17 rows from the two published
   pages — PSA 12 tiers (Bulk $31.99 to Premium 10 $9,999, with caps and turnaround) and CGC
   5 tiers (Bulk $17 to WalkThrough $300) — each with its source URL and check date, in
   `data/imports/grading_fees_2026-12-10.csv`. **Postage, added 2026-12-10 (migration 014):**
   neither fee page publishes postage, so the first import wrote 0 for both legs and every
   ladder understated the cost. Both companies do publish the return leg on a chart of
   their own — PSA at `psacard.com/info/postage` (item count × max insured value, $19.99
   for 1-4 items up to $2,000) and CGC at `cgcgrading.com/submit/return-shipping-rates`
   (cards × owner's declared value, $25 for 1-5 cards up to $5,000) — so 13 cells for the
   one-card band are imported with their pages and check dates in
   `data/imports/grading_postage_2026-12-10.csv`, and the ladder picks the cell the card's
   top grade value falls in. Neither publishes what you pay to ship *to* them (the PSA FAQ
   says the submitter ships and insures inbound), so that leg is a number the owner sets.
   **Set on the page, added 2026-12-14:** `POST /api/v1/grading/postage` writes a figure
   with today's date as `source_kind='user'`, and the collection page and the card page
   show a box with the amount and a Save button, so no script is needed. The sentence
   beside it says what the missing leg does to the verdicts: nothing is charged for it,
   so every profit that pays to grade reads a little too high. The same sentence says
   when a figure is set, and that it is yours rather than a company rate. `grade_plan` and
   the ladder return `postage_missing` so a page can tell without matching the words.
   `scripts/set_grading_postage.py` still writes the same rows from a shell;
   `grading_company_spec`'s two legs are no longer read. **Worth-grading list,
   added 2026-12-10:** `#/grading` ranks every card that has both a PSA 10 guide value
   and a raw USD price by one subtraction, PSA 10 minus raw, largest gap first
   (`queries.grading_rank`, `GET /api/v1/grading/worth`). It ranks two valuations and
   the page says so above the first row: the PSA 10 numbers are PriceCharting guide
   values, not sales, the fee, the postage and the odds of a 10 are not in the rank,
   and a high gap is not proof anyone paid the guide value. A card missing either
   number is not on the list, and a euro guide value stays out of the USD ranking.
   **Freshness rule, added 2026-12-10:** the first version ranked a current guide value
   against raw prices up to two years old, and the old, cheap prices carried those cards
   to the top for the age of their data rather than for their gap. The list now ranks a
   card only when its raw price was observed within 30 days of the day the guide value
   was read — measured against the guide's own read date, not against today, because two
   numbers can only be subtracted when they describe the same moment. The rule is a
   parameter (`fresh_days`; 0 = no limit), the page offers 7 days, 30 days, 90 days, a
   year and no limit as chips in the URL (`#/grading/7`, `#/grading/any`), and the page
   prints the rule that ran with how many of the 195 cards it kept and how many it left
   out. Measured 2026-12-10: 176 of 195 pass at 30 days; at no limit Rayquaza (raw
   observed 2025-02-03) returns to the top. **Why a card has no guide value, added
   2026-12-11:** the reason a read was refused lived only in the fetch log, so a card with
   no PriceCharting value could say that it had none and nothing more. Every refusal is
   now a row in `graded_quote_refusal` (`reason_kind`, the worker's sentence, the page
   names it matched, the search page and the day), written by the fetch as it happens, and
   the card page prints it under "Raw versus graded" with the note that the next pass
   tries again. A successful read deletes the row. `scripts/import_graded_refusals.py`
   reads the reasons out of an older log, because a pass that started before the change
   has them in the log only; imported rows carry the day the import ran. A single page
   that matched but carries no price table is now refused as that, not as "lists 1 cards".
   **Kinds and printing matching, added 2026-12-11:** the kind used to be read back from
   the sentence; it is now given where the refusal is raised (`NoPage(kind=...,
   candidates=...)`), the log line prints it in brackets, and the importer reads the
   bracket. Only a log line written before that carries no kind, and the importer records
   the single wording it can read for those. The "lists 2 cards" refusals — 141 of 208 —
   were mostly the same card listed twice, plain and as a reverse holo or a 1st edition.
   `candidates()` now keeps one page per path (a product linked twice with a tracking
   query is one page) and `matches_variant()` reads the printing words in the page name
   (`1st-edition`, `reverse-holo`, `jumbo`, `shadowless`, …) against the card's `variant`,
   so one page is chosen when exactly one carries the card's printing. `--retry-refused`
   re-reads the cards in the refusal table. Measured 2026-12-11: of 100 retried cards, 40
   resolved; ambiguous rows fell 209 → 164. What is left is mostly the same page name
   under two PriceCharting set paths (Base Set and Base Set Shadowless both list
   `charizard-4`), which the variant cannot separate — that needs a set-to-set mapping.
   **A printing pick is checked and recorded, added 2026-12-11:** a page chosen by the
   variant was trusted on its address alone, so a page whose URL said `reverse-holo` could
   carry another printing's values with nothing on the card page to show it. The fetched
   page's own heading is now read back and must name the card's printing — PriceCharting
   writes it there (`Mewtwo [1st Edition] #10`, `Rayquaza [Reverse Holo] #20`) — and a
   heading that names another printing, or none, is refused as `another_card` with the
   page named. The pick is stored in `graded_quote.picked_by` (`search` / `printing`,
   migration 016), the log prints `[page picked by printing: <slug>]`, and the card page
   prints the page URL with which of the two it was; an older row says the pick was not
   recorded instead of claiming one.
   **The older pages are read back, added 2026-12-11:** the pick is recorded only for reads
   made after migration 016, so the quotes taken before it said "not recorded" while a
   wrong-printing page could sit behind them unseen. `scripts/check_stored_pages.py` fetches
   each stored `source_url` again — no search, no new pick — reads its heading against the
   card's variant, and writes `page_check` (`names_variant` / `other_printing` /
   `no_printing`) plus the printing words and the day, in migration 017. The card page then
   warns when the heading names another printing, and says so plainly when it names none for
   a reverse holo or 1st edition card. `picked_by` stays NULL: a heading read afterwards is
   an observation of the page, not a record of what the reader did.
   **The set is mapped, added 2026-12-11:** a card page's address carries its set
   (`/game/pokemon-base-set/charizard-4`), and our reader only asked that every word of
   our set name appear in it. `Base Set 2` and `Chinese Base Set` carry the words of
   `Base Set`, so one set's card could be quoted from another set's page, or two pages
   could not be told apart and the card was refused as ambiguous. Migration 018 adds
   `pricecharting_set`, and `scripts/map_pricecharting_sets.py` fills it by reading, not
   guessing: the refused cards' search pages give the set slugs, and a set page is
   accepted only when its own heading names our set (`Base Set` is not `Base Set 2`;
   `HeartGold & SoulSilver` is our `HeartGold SoulSilver`, `&` and `vs` being the same
   joining word). All 32 refused sets are mapped. `fetch_page(set_slug=...)` then keeps
   only pages under that set, and the log prints `[set pokemon-neo-destiny]`. Measured
   2026-12-11: the ambiguous refusals fell 138 → 16, and 104 of the 138 cards now have
   guide values; 1,442 quote rows were written. The 16 that remain are two product pages
   inside one set (`charizard-holo-3` beside `charizard-3`, a championship promo with the
   same number), which the set path cannot separate — the variant sees no printing word in
   either. A later `--retry-refused --kind no_page` pass cleared 11 more that had failed
   under the load of three passes at once; 2,871 cards held a guide value at the end of it.
   **Every set is mapped, added 2026-12-12:** the first pass mapped only the 32 sets with
   refused cards, so the other sets still read by the word rule. All 202 sets with a card
   are now tried. 144 are mapped from a set page's own heading (case, accents, spacing and
   `&`/`vs` folded away, so `FireRed & LeafGreen` finds `Fire Red & Leaf Green`, and
   `151` finds `Scarlet & Violet 151`; `Chinese Base Set` stays another set). 25 more are
   mapped from the set page's own card listing, for the sets PriceCharting names
   differently: `McDonalds 2016` lists the twelve cards of `McDonald's Collection 2016`,
   and most of the Trainer Gallery, Shiny Vault, Galarian Gallery and trainer-kit sets are
   listed inside the set they belong to. A mapping read by cards says so (`evidence =
   'cards'`, migration 019). The 33 that stay unmapped are the eleven promo sets, which
   PriceCharting files in one `Promo` set, thirteen trainer kits, two classic collections
   (`30th Classic Collection`, `Celebrations Classic Collection`) and seven others
   (`Expedition Base Set`, `Kalos Starter Set`, `Brilliant Stars Trainer Gallery`, `Shining
   Fates Shiny Vault`, `Unseen Forces Unown Collection`, `Yellow A Alternate`, `Pokemon
   Futsal 2020`): no set page names them and no set page lists all their cards, and a
   console page shows at most 150 cards, so their cards keep the word rule. **The stored pages were checked, added 2026-12-12:** `scripts/check_quote_sets.py`
   compares the set path of every stored page to the mapping. 2,557 pages sit in their
   own set and 2 sat in another: #8 of Team Magma vs Team Aqua, whose stored page was the
   2004 championship deck's card of the same name and number. `--refetch` reads those cards
   again; a page under another set is now refused, and a search that opens one reads the
   mapped set's own page instead, so both printings of that card came back with their own
   set's values (20 rows). 479 pages belong to the sets with no mapping, so the set path
   says nothing about them; `--headings` reads those pages instead (see the next entry).
   **A page that names another set is refused, added 2026-12-12:** the 33 sets with no
   mapping keep the word rule, so a card there could still be read from another set's
   page. A fetched card page's heading names its set at the end (`Flareon #TG01 Pokemon
   Brilliant Stars`), so the heading is now compared to the card's set. When it names a set
   we hold and not this card's set, the page is refused as `another_card`, and the sentence
   says which set the page named. Read on real pages 2026-12-12: cards of `Brilliant Stars
   Trainer Gallery` and `Shining Fates Shiny Vault` are refused from the heading instead of
   being read from the `Brilliant Stars` and `Shining Fates` pages. A heading that names a
   set we do not hold is not judged there, so a set PriceCharting names differently keeps
   its word rule. The name rule (folded words, a name that ends with ours, language and
   edition words) lives in the reader, and the mapping script imports it, so a mapping and
   a read cannot disagree about which set a name belongs to.
   **The stored pages of the unmapped sets were checked, added 2026-12-13:** the new rule
   stopped new reads, but the guide values already stored could still have come from
   another set's page. `scripts/check_quote_sets.py --headings` read all 479 stored pages of
   the 17 sets with no mapping. 436 headings name no set we hold (the eleven promo sets'
   cards are headed `Promo` in one PriceCharting set), and 43 name another set we hold:
   17 of `Shining Fates Shiny Vault` were the `Shining Fates` pages, 15 of `Brilliant Stars
   Trainer Gallery` the `Brilliant Stars` pages, 8 SWSH promos the `Celebrations` pages, and
   3 `Yellow A Alternate` cards the `Fates Collide` pages of the same name and number.
   `--refetch` read those 43 cards again and the reader refused each one, so their old rows
   are deleted and a refusal naming the other set is stored: cards with a guide value fell
   from 3,036 to 2,993, and no card holds a guide value from another set's page.
   **One card held a refusal and its values at once, fixed 2026-12-13:** the check script
   deleted a refused card's rows, but the fetch itself did not, so
   `pokemon:en:si1:1:reverse_holofoil` (Mew #1, reverse holofoil, Southern Islands) kept 14
   guide values from the plain Mew #1 page under the refusal that says that page is another
   printing. Its heading names no printing and Southern Islands has no other page for Mew,
   so the refusal is the true record. A refusal now deletes the card's stored values in the
   same write (`DELETE_QUOTES` in the reader), so the data cannot hold both; the card was
   read again, the reader refused it as `another_card`, and the 14 rows went with the
   refusal (cards with a guide value 2,993 to 2,992). The page prints the refusal and no
   guide table, and no longer adds "nothing is stored yet" under a stored reason.
   CGC's Unlimited Value
   tier ($300 + 1% of value) is not imported: the schema has no percentage column, and a
   flat fee would be a wrong number. Migration 013 adds `min_cards`, because PSA Bulk needs
   15 cards and CGC Bulk 25, and the cheapest tier is not a price one card can pay.
   **A break-even now needs a sale:** a guide value can fill a row, but it cannot set the
   break-even grade, and the page says so when the only profitable rows are guide rows.
   **The what-to-grade list, added 2026-12-15:** `#/grading` now ranks expected profit at
   PSA with the same `economics.grade_plan` arithmetic the collection page prints:
   chance of a 10 × net grade 10 + the rest × net grade 9 − PSA fee (tier follows the
   grade-10 value; Bulk needs 15 cards) − postage to PSA − return postage − $1.50 supplies
   − net raw price. The chance is the card's own PSA population share when read, else its
   set's CardTrack share. The 30% assumption is not used: a card with no observed rate
   (139 today), no grade 9 value (17) or no fee is listed unranked with the reason.
   Measured 2026-12-15: 14,556 cards ranked; 3,861 grade it, 462 close call, 10,233 sell
   raw; 156 unranked. The page carries the collection's postage box: the outbound leg is
   not set today, so every expected profit omits it and says so until the owner saves a
   figure. **Implausible guide values, added 2026-12-15:** a card is left out when its
   grade 9 guide value is more than 100× its raw price — 600 cards, 598 of them inside the
   30-day freshness rule. A grade 9 copy is close to the raw card, so a grade 9 guide value
   a hundred times the raw price is a source error; the existing rule (PSA 10 over 20× its
   grade 9) cannot see it when both grades are inflated together, as on Rare Candy (Sun &
   Moon 129: $35,137 at PSA 10 and $29,281 at grade 9 against a $0.29 raw price). The list
   now ranks 13,965 cards, with 149 unranked (132 no rate, 17 no grade 9); verdicts are
   3,680 grade it, 429 close call, 9,856 sell raw. The page prints the count and the reason;
   stored values stay quoted on card pages. The list is guide arithmetic, not sales, and a
   break-even still needs a sale.

5. **Rank the moves with a baseline first.** A first screen exists (`#/buy`, built
   2026-12-14): `queries.buy_rank` lists cards whose price fell 15% to 50% over 90
   prints, sits in the lowest third of its own 365-day range, printed at least 10 times
   in 90 days, was observed within 14 days, and costs $5 to the budget. It is ranked by
   the 90-print change and the page prints the rule and the count. It is **not** a
   signal: it has no baseline yet, which is what this item still asks for. A fall below
   50% is left out on purpose (a collapse or one bad value, not a dip), and so is a card
   without a year of prints. Measured 2026-12-14: 438 cards under $50, 162 under $10. **Baseline, added 2026-12-15:** the bar for a group is the 10th percentile of `change_90` over every English card that has one (31,449 cards): nine cards in ten in that group fell less. Three bars are measured for each row — its set, its rarity and the whole catalogue (bar -18.2%, median +4.8%) — and a card is called a signal only when it falls further than all three. A group with fewer than 30 cards sets no bar, and its cards are not called signals. Measured 2026-12-15: 501 cards pass the screen under $100 and **156 clear all three bars**. The page prints the    three bars on every row and the count above the table. **Back-test, added 2026-12-15:**
   the screen was rebuilt at five quarterly snapshots (2025-09-01 to 2026-09-01) from
   `daily_bar` alone and each pass was bought at the snapshot's last observed price and
   sold 90 days later after the 13.25% + $0.30 sale fee and $5 raw shipping. The baseline
   is every other liquid card in the same $5 to $100 band. Measured 2026-12-15: 418
   resolved signal outcomes against 35,904 baseline outcomes; signal mean net return
   **-24.48%** against -37.73% (edge +13.25 pp), winning 4 of 5 periods (the latest
   snapshot lost, -42.07% against -38.20%); positive share 23.4% against 12.1%, and the
   screen passes that did not clear all three bars averaged -61.97%. The gate requires at
   least 30 outcomes, a positive mean after fees, a 1.0 pp edge and 4 of 5 period wins;
   it passes on the relative test but fails because signals still lose money after fees.
   So `signals_proven` is false, the 156 bar-clearing rows on today's $100 list are shown
   as screen passes ('clears all three bars, not called a signal'), and the page prints
   the period table and the reason. Migration 028, `services/workers/buy_backtest.py`,
   `scripts/buy_backtest.py` (187.4 s), `GET /api/v1/buy/backtest`; 6 new tests, 500 pass.
   **Fee-aware rule and re-run, 2026-12-15:** the screen now requires that if the
   price returned to its 90-print-ago level, the sale would gain at least 10% after the
   13.25% + $0.30 fee and $5 shipping. That drops **402** of the 501 rows under $100 (the
   list is now **99** rows, **57** bar-clearing; 156 before). The back-test baseline is also
   limited to fee-eligible liquid cards. Measured (`buy-screen-v2`, 194.4 s): 96 resolved
   signal outcomes, 165 baseline outcomes, 27 screen-peer outcomes. Signal mean net return
   **+15.71%** (median -16.94%, positive 32.3%) against baseline mean **+46.82%** (median
   -15.00%, positive 43.0%): edge **-31.11 pp**, winning **1 of 5 periods**. The gate still
   fails (on edge and period wins), so no card is called a signal; the page prints the fee
   rule, the gain-after-fees column and the failure reason. 1 new test, 501 pass.
   **Next: item 7.**

6. **Model rise and fall, and back-test it — closed 2026-12-15.** Fit on resolved outcomes only, test on cards the model has not seen, and publish a number only for the cards whose predictions beat the baseline out of sample. Migration 027 and `services/workers/forecast.py` build 70,917 resolved 90-day samples from five snapshots (2025-09-01 to 2026-09-01) on 15,651 cards whose price was at least $1.00 and that printed at least 10 times in 90 days, using the same five indicators the card page shows. The split is by card: 49,860 rows from 10,997 training cards, 21,057 rows from 4,654 held-out cards. A ridge regression on the log 90-day return was scored against two baselines on the held-out cards: no change (0%) and the training cards' median change (+9.18%). Measured 2026-12-15: mean absolute error 23.87 percentage points against 25.47 (no change) and 23.50 (drift), 1.57% worse than the better baseline, winning 1 of 5 periods; no held-out card was predicted to fall. The gate requires at least a 1% lower error than the better baseline, 500 held-out outcomes and wins in 4 of 5 periods. Neither direction passed, so **0 of 15,529 eligible cards show a predicted number**; every card page prints the refusal beside the scope table, and `GET /api/v1/forecast` serves the model and its back-test. `scripts/forecast_backtest.py` re-runs the job (209.7 s). 14 new tests; 489 tests pass. **Next: item 7.**
   **Update 2026-12-15 — direction model:** the percent-change ridge model above is replaced by migration 030 and `logistic-direction-90d-v2`: an L2 logistic regression (alpha 10) on the five card indicators plus nine derived terms that predicts P(price higher after 90 days), with flat outcomes excluded. A call is `rise` at a 60% chance or more, `sink` at 50% or less, and `none` in between. Each direction publishes only with at least 250 held-out calls, a lift of at least 1.0 pp over its overall held-out base rate, and wins in 4 of 5 periods (at least 25 calls each). Measured 2026-12-15 (154.8 s): 68,622 non-flat samples (70,917 resolved, 2,295 flat excluded); 48,256 train rows / 10,965 cards, 20,366 held-out rows / 4,636 cards. Rise: 18,965 calls, 75.4% hit vs 74.2% base (+1.29 pp), 5/5 periods — PASS. Sink: 348 calls, 42.5% hit vs 25.9% base (+16.68 pp), 5/5 periods — PASS. Both directions publish: 13,878 of 15,529 eligible cards called (13,444 rise, 434 sink, 1,651 no clear direction), data as of 2026-12-06. The new Forecast page lists rise and sink cards ordered by chance with the back-test, `GET /api/v1/forecast/cards?direction=rise|sink` serves the lists, and the card page shows its call or refusal. Checked in the local browser; 512 Python tests and 3 Bun tests pass.
   **Update 2026-12-15 — 69-feature direction model:** `logistic-direction-90d-v3` keeps the same snapshots, card split, alpha 10, thresholds and gate, and adds longer momentum, moving-average trend, RSI, MACD, Bollinger position, drawdown, distance from highs and lows, print gaps, relative strength against the snapshot median and set, market breadth and median, within-period rank terms and selected interactions, all computed from each card's own `daily_bar` prints. Measured 2026-12-15 (391.6 s): 68,622 non-flat samples (70,917 resolved, 2,295 flat excluded); 48,256 train rows / 10,965 cards, 20,366 held-out rows / 4,636 cards. On the same held-out cards the experiment measured AUC 0.6929 vs 0.6248 for v2 (logloss 0.5190 vs 0.5548). Rise: 17,190 calls, 79.1% hit vs 74.2% base (+4.92 pp), 5/5 periods — PASS (v2: 18,965 calls, 75.4%, +1.29 pp). Sink: 1,565 calls, 67.2% hit vs 25.9% base (+41.30 pp), 5/5 periods — PASS (v2: 348 calls, 42.5%, +16.68 pp). Both publish: 12,834 of 15,529 eligible cards called (1,497 rise, 11,337 sink, 2,695 no clear direction), data as of 2026-12-06; 13,636 changed from the prior v2 run, 475 lacked the new bar features. The current snapshot is weaker than the five training periods (eligible 90-print change median +5.8% and positive share 63.2%, against medians +7.95% to +18.38% and positive shares 0.708 to 0.843), so the model calls more sinks. API restarted; JS bundle builds; 517 Python tests and 3 Bun tests pass.
   **Update 2026-12-15 — clamp market terms:** `logistic-direction-90d-v4` stores the standardised fit range of `market_breadth_90` and `market_median_90` (the range seen in the rows used to fit the model) and clamps those two terms to it at prediction time. Clamping left every held-out result of v3 identical (AUC 0.6929, logloss 0.5190, rise 17,190 calls at 79.1% / +4.92 pp, sink 1,565 calls at 67.2% / +41.30 pp) and changed the current split to 12,445 rise / 1,385 sink / 1,699 no clear direction. Dropping the pair gave AUC 0.6916, logloss 0.5204, rise 17,180 calls at 79.0% / +4.84 pp, sink 1,525 calls at 66.2% / +40.38 pp, and current 12,179 rise / 1,585 sink / 1,765 no clear direction, so the clamped model was kept. Live v4 run (318.8 s): 68,622 non-flat samples; both directions PASS with the same held-out numbers; 13,830 of 15,529 eligible cards published, 12,647 directions changed from the prior v3 run. API restarted; JS bundle builds; 518 Python tests and 3 Bun tests pass.
   **Update 2026-12-15 — forecast cleanup:** removed the unused `vol_180` and `prints_365` feature work, fixed `build_samples` to handle remaining events up to the last needed date (near-horizon outcomes and late current snapshots), made the method text use `len(FEATURES)` and say "fit range", and added tests for both clamp terms at both bounds, stored `ranges`, near-horizon resolution and current capture after the last bar. Live re-run (403.0 s) kept the same held-out numbers (rise 17,190 calls at 79.1% / +4.92 pp; sink 1,565 calls at 67.2% / +41.30 pp) and current split (12,445 rise, 1,385 sink, 1,699 no clear direction; 13,830 published), with 0 direction changes. API restarted; 520 Python tests and 3 Bun tests pass.

7. **Refresh daily and alert on it — closed 2026-12-15.** `derive.forecast_backtest` (22:30Z) and `derive.buy_backtest` (22:45Z) now sit in the hourly scheduler after `derive.card_signals` (22:00Z), so each night's bars and signals feed both recalculations. Each job writes an `ingestion_run` row, and `/api/v1/forecast`, `/api/v1/buy/backtest` and the pages show the newest finished run (or say it is not recorded). Migration 029 adds `watch_card` and `alert_rule`; the watch list and rules live in the local database. A rule is a price level or a 30- or 90-print move. `GET /api/v1/watchlist`, `POST/DELETE /api/v1/watchlist`, `GET /api/v1/alerts` and `POST/DELETE /api/v1/alerts` serve them; a rule with no stored price or change is not met and names what is missing. The watch list sheet creates and removes rules, and the bell popover lists met rules. Alerts show on the site only; nothing is emailed. Measured 2026-12-15: both jobs ran once (forecast 188.5 s, buy back-test 153 s), both status `ok`; forecast still refuses publication and the buy screen still fails its gate (96 signal outcomes, +15.71% mean against +46.82%, edge -31.11 pp, 1 of 5 periods). 8 new tests, 509 pass. The legacy localStorage migration now keeps entries whose save fails, pinned by 3 Bun tests (`tests/test_watchlist_migration.test.mjs`); the watch list and alert panels were checked in a browser at desktop and phone widths, with layout fixes for the rule form, the 100vw sheet overflow, phone popover width and the missing phone-menu Alerts entry. The phone menu now also lists Buy, Grade and My cards. All panels move focus inside on open, trap Tab, and return focus to the opener on close. Add alert and Remove buttons ignore a second click while a request is running, and alert and watch-list re-renders keep focus inside the panel. Verified in the browser at 390px; one request per double-click. **Review fixes, 2026-12-15:** the phone menu marks the active page; clicking an open panel's own button closes it; `/` does not open search while a panel is open; the watch heart, watch Remove and My-cards own toggle share one request guard per card; and each Remove, Open and Add alert label names its card and rule.
   **Update 2026-12-15 — watch list directions and change alerts:** migration 031 adds `previous_direction` and `previous_computed_at` to `card_forecast` and adds the no-threshold `direction_change` rule kind to `alert_rule` (one per card through a partial unique index). Each forecast run keeps the prior run's direction beside the new one and counts changes. `GET /api/v1/watchlist` returns each watched card's forecast status, direction, chances, data date and reason; the watch list sheet prints the direction line and the alert menu includes "Predicted direction changes". The rule is met when the newest stored direction differs from the previous run's (including moves to or from no clear direction), and is not met with a reason when either side is missing. Live: migration applied, forecast job re-ran in 171.8 s with the same gate results and 0 changes; browser checked at 1280x900 and 390x844, test watches removed, watch list empty. 4 new tests; 516 Python tests and 3 Bun tests pass.
   **Update 2026-12-15 — forecast on catalogue rows and tiles:** the catalogue and showcase queries now left-join `card_forecast` and return `forecast_direction`, `forecast_probability_rise` and `forecast_asof`. Home rail tiles, catalogue grid tiles and catalogue table rows show a small pill (`Predicted to rise`, `Predicted to sink`, `No clear direction` or `No forecast`) with the chance and data date in its title. Browser checked at 1280x900 and 390x844: home's 8 tiles and the catalogue's first 60 rows all carry pills; table scrolls inside its wrapper on phone width with no page overflow; no console errors. 1 new test; 517 Python tests and 3 Bun tests pass.

8. **Keep the honesty surface intact.** Every step above ships with the number of cards it covers and the ones it does not. A field that has no data stays missing and says so.
