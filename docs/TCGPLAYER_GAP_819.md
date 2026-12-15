# The 819 cards with no price: what TCGplayer sells, and what each one needs

Measured 2026-12-08 against the live database (32,243 cards, 30,816 priced). The 819
cards priced in neither USD nor EUR were re-checked against TCGplayer's own group
product listings, because "no id in the bridge" says nothing about whether the card
is for sale.

**Headline: 668 of the 819 are sold on TCGplayer and only need their id recorded.
81 need a printing decision, 42 need a human look, 22 have no product of their own,
3 are not listed, and 3 have an id whose price was never captured.**

**Current state, 2026-12-09 (end of day)** — recounted with `scripts/price_gap.py` after
the Trainer Gallery passes, the EUR-only bridge pass, the name-mismatch pass, the full
EUR-only run, the EUR-basis fix and the 42-row human-look pass. The catalogue holds
**32,243** cards and **31,908** of them show an observed USD price, so **335** have none
in USD: **116** are listed only on Cardmarket (EUR; the site shows that price in euros
and keeps it out of every USD figure), **59** are rows whose own version Cardmarket does
not price (no price in either currency; the sibling row holds it), **7** are mapped to a
TCGplayer product that was never observed with a market value, and **153** have no mapped
product. The audit below is
the 2026-12-08 measurement of 819 and stays as the record of that day; what the passes
since then did is at the end of this file.

| what it needs | cards |
|---|---|
| record the TCGplayer id, then re-map | **668** |
| decide what an existing id means (mapper refused it) | **81** |
| a human look: number and name do not agree | **42** |
| nothing — the product already prices a sibling row | **22** |
| nothing — TCGplayer does not list the card | **3** |
| nothing yet — no price row captured for the id | **3** |

Machine-readable: `data/reports/unmapped819.csv`, one row per card with the set, the
card, its class, the matched TCGplayer product(s) and the action.
Reproduce: `.venv/Scripts/python.exe scripts/unmapped_tcgplayer.py --limit 0 --csv data/reports/unmapped819.csv`.

## How "TCGplayer sells it" was decided

* **Group** — each set resolves to the TCGplayer group its already-mapped products sit
  in (`market_product.source_category`). A set with no mapped product is matched by
  name, and a subset's own group is tried too: `Legendary Treasures` also has
  `Legendary Treasures: Radiant Collection`, `Hidden Fates` has `Hidden Fates: Shiny
  Vault`, `Generations` has `Generations: Radiant Collection`. That is why the RC and
  SV subsets are not reported as unsold.
* **Card** — the product's `Number` field compared to the card's number, and the
  name compared after removing what TCGplayer adds and TCGdex does not (`Solosis
  (74)`, `N (Supporter) - BW100`, `Rayquaza EX -BW47`, curly vs straight apostrophes,
  accents). A number TCGplayer writes as `46/146` is compared as `46`; a product
  carrying the number inside its name (`Golduck (50a)`) is indexed by that number too.
* **Nothing is written** — this is a read-only audit. Products come from TCGCSV's
  public group listings, cached under `data/cache/tcgcsv_products/` (`--refresh`
  re-downloads).

## The 668 that need only an id

530 have no marketplace id at all and 138 carry a Cardmarket id only. The bridge
(`card_external_id`) has no TCGplayer id for them, so the mapper had nothing to
resolve — yet TCGplayer lists them, under 786 distinct product ids. Recording those
ids is a per-card write, not a matching problem: the id, the name and the number are
in the CSV.

| set | cards | id needed | other |
|---|---|---|---|
| `bwp` BW Black Star Promos | 101 | 99 | 1 manual, 1 not listed |
| `sma` Hidden Fates Shiny Vault | 94 | 94 | — |
| `xyp` XY Black Star Promos | 89 | 83 | 6 manual |
| `dpp` DP Black Star Promos | 57 | 55 | 2 not listed |
| `bw11` Legendary Treasures | 40 | 2 | 38 decide |
| `dp6` Legends Awakened | 25 | 24 | 1 sibling |
| `dp3` Secret Wonders | 16 | 16 | — |
| `ecard2` Aquapolis | 16 | 0 | 16 decide |
| `dp1` Diamond & Pearl | 15 | 15 | — |
| `sm115` Hidden Fates | 15 | 15 | — |
| `ex15` Dragon Frontiers | 14 | 14 | — |
| `dp2` Mysterious Treasures | 13 | 13 | — |

The rest of the 91 sets are 1–12 cards each.

## The 81 that need a printing decision

Their TCGplayer id is in the bridge and a product row carries it, but the mapper
refused: 80 are `ambiguous` (the id sits on two or more card rows — shadowless and
1st edition, plain and reverse, a promo shared by a set — and the product's printing
names none of them) and one is `printing_mismatch`. These are decisions, not data:
accept the product's printing as the row (an override), or reject the row. Examples:
`2021swsh:15` Litten and `2021swsh:16` Scorbunny both hold id 232341; `bw11` RC-subset
cards hold ids that name a different finish.

## The 22 with no product of their own

TCGplayer sells one product for two rows TCGdex splits. The sibling already carries
the price, so these cards cannot get one without inventing it. Example:
`base2:45:reverse_holofoil` shares id 45148 with `base2:45:normal`, which owns it.
A price on both rows would be the same product counted twice.

## The 42 that need a human look

* **16** where the number matches but the name does not. Mostly abbreviations —
  `Unit Energy GRW` for "Unit Energy GrassFireWater", `Fairy Charm L` for "Fairy
  Charm Lightning" — and two real mismatches: `base1:8` Machamp (Base Set group)
  matched Hitmonchan's #8, and `mep:120` matched a `120/094` card from another set.
* **26** where the name matches but the number does not: 22 are alternate-art `a`/`b`
  printings TCGplayer files under the base number with the suffix inside the name
  (`ecard2:50a` -> "Golduck (50a)"), and four are listed under another number
  entirely (`bwp:BW77` Pikachu as a BW54 product, `sm1:168`/`sm1:171` secret-rare
  energies TCGplayer numbers 162/163, `xyp:XY202` Pikachu as XY84).

## The 3 that are not listed

`bwp:BW78` Raichu, `dpp:DP54` Beginning Door, `dpp:DP55` Ultimate Zone — TCGplayer's
`Black and White Promos` and `Diamond and Pearl Promos` groups have no product with
those numbers. The neighbouring promos (BW79, DP53) are listed, so this is the
marketplace's gap, not the catalogue's.

## What is still not answered

* The match is number + name against TCGplayer's own product list, not a check of the
  live listing page. A product present in the group but delisted still counts as sold.
* One TCGplayer product can satisfy several of our rows; 786 ids cover 772 cards.
* Nothing was written to the database: no bridge row, no mapping status changed.

## What was applied (2026-12-08)

`scripts/add_tcgplayer_bridge.py --apply` wrote **667** `card_external_id` rows
(`source_id='tcgcsv_live'`, `printing` NULL because TCGdex never gave these cards a
label). One of the 668 was skipped: `ru1:3` wanted id 87775, which already prices
`ru1:6` — Rumble reuses one product id for two cards. A `data_quality_issue` row of
kind `bridge_backfill` records the write and its provenance.

Then the normal pipeline:

| step | before | after |
|---|---|---|
| `map_products` | 87,172 products mapped | **88,364** (+1,192 printing rows) |
| cards with a mapped product | 31,424 | **32,012** (+588) |
| `build_bars --new-only` | 82,515 products with bars | **83,707** (+235,062 bars, 36 s) |
| `build_signals` | 30,816 priced | **31,401** (284 s, 611 skipped) |
| catalogue | 1,427 unpriced | **842** unpriced |

**585 of the 668 audited cards now show a price.** The other 80 did not map, and each
has a reason: 75 because TCGplayer's only price line for that product is a *different*
printing, which the sibling row already holds (`dp1:103:holofoil` -> the product's
`Normal` line lands on `dp1:103:normal`); 3 because TCGplayer lists only the reverse
holo of a card we hold as normal (`bwp:BW41`); 1 the held id; 1 with no product row
(`dpp:DP25`).

The 842 that remain: 597 Cardmarket-only, 14 mapped without a signal, and 231
unmapped — 151 left for the separate passes (81 printing decisions, 42 manual checks,
 22 sibling-owned, 3 not listed, 3 uncaptured) plus the 80 above.

## The 81 printing decisions (2026-12-08)

The 81 rows whose action was "decide id ..." hold a TCGdex bridge id the mapper refuses:
the id sits on more than one card and no printing word separates them. Nothing here is
chosen by preference. `scripts/decide_shared_ids.py` reads what TCGplayer states about
the product, in this order, and accepts a rule only when it names a single card:

| rule | what it reads | ids |
|---|---|---|
| number | the product's number (`004/025`, `074a/147`, `HGSS18`, `017`) is one card's number | 22 |
| set-name | the product's name carries the half-deck the card's set is named for | 6 |
| no-evidence | neither names a card | 1 |

Two shapes account for 28 of the 29 ids. Twenty-two are ids TCGdex files under a set's
main run *and* its subset reprint — Legendary Treasures 105 and RC19 Cinccino,
Celebrations 2 and CC020 Reshiram, Aquapolis 74a and 74b Drowzee — because TCGplayer
lists the reprint under its own product id (`105/113` vs `RC19/RC25`); the number says
which card it is. The six set-name decisions are the two-deck trainer kits (Pikachu
Libre/Suicune, Latias/Latios, Lycanroc/Alolan Raichu), where both half-decks carry one
number and the product's own name names the half: `Tierno (20 - Pikachu Libre Deck)` is
`tk-xy-p:20`, not `tk-xy-su:20`.

What `--apply` wrote (migration 007 adds `bridge_exclusion`):

* **46 bridge claims corrected.** A bridge id is TCGdex's claim and the crawl rewrites
  `card_external_id` on every import, so nothing is deleted: `bridge_exclusion` records
  "this product is not this card" (rule and the deciding line kept), and the mapper drops
  the claim before `resolve()` runs. The right card keeps the id and its printing rows
  resolve as they did before.
* **43 ids recorded for the 26 cards that were holding a sibling's id** — Scorbunny 16
  gets 232330 while Litten keeps 232341, RC19 gets 84321, `tk-xy-su:20` gets 118856 — so
  they price from their own product, picked from the same audit listing by number, then
  by the half-deck its set names.
* **2 cards left**: `np:16` is sold in two tins (`016 (EX Deck Tin)`, `016 (Target
  Promo)`) and `np:36` in seven Worlds variants; both carry the card's number, so each is
  a printing choice, not a decision.
* **1 id with no evidence**: `180716` `Scizor - 7/12` sits on Aquapolis 32 and H21 and its
  number names neither. Nothing written; both stay unpriced.

Then the ordinary pipeline, no special cases:

| step | before | after |
|---|---|---|
| `map_products` | 88,364 products mapped | **88,495** (151 rows written) |
| cards with a mapped product | 32,012 | **32,068** |
| `build_bars --new-only` | — | **35,049 bars in 33.4 s** (93 archive + 70 live products) |
| `build_signals` | 31,401 priced | **31,467** (228.6 s, 601 skipped) |
| catalogue | 842 unpriced | **776** unpriced |

**56 of the 81 rows now price.** Ten more cards outside the audit gained a price from the
same run (5 are another printing row of a decided card, 5 belong to a sibling that got its
own id), which is the whole of +66. The 25 that do not:

* **8 rows over 8 Radiant Collection cards** (`RC1`, `RC2`, `RC6`, `RC8`, `RC9`,
  `RC12`, `RC18`, `RC23`, reverse rows): their own product is the card's only printing
  and it is `Holofoil`; TCGplayer sells no reverse product for any RC card, so there is
  no market to quote. The eight base rows are now priced — see *The Radiant Collection
  rows* below.
* **4 rows** are printings TCGplayer does not sell separately (`RC19`, `RC22`, `RC3`
  reverse, `hgss4:5` normal): the card's one product is the other finish.
* **4 rows** have no product of their own to choose (`np:16` x2, `np:36`, `np:17:holofoil`).
* **1 row** has no evidence (`ecard2:H21`).

At the end of 2026-12-08 the gap was **720 = 546 Cardmarket-only with no
USD price + 7 mapped-without-a-signal + 167 unmapped** (`scripts/price_gap.py`); the 22
RC base rows moved from unpriced to priced, the Cardmarket-only bucket fell
586 -> 572 -> 549 -> 546 by exactly the fourteen, the twenty-three and the three, and
the 17 rows named above are part of what was then unmapped. These numbers have since
moved: see *Current state* at the top and the 2026-12-09 recount at the end.

## The bridge writer, re-read

`scripts/add_tcgplayer_bridge.py` was reviewed on the same pass. It now builds one map
instead of two (a card "has an id" exactly when it holds one), and the product it picks
follows TCGplayer's own listing instead of the shortest name: a lone match is taken, else
the unbracketed products ([Staff], [Winner], [Top 32] are distribution variants of the
same card), else the one carrying the card's number; two unbracketed products that both
carry it (Cosmos Holo and Cracked Ice Holo) are refused and reported. Re-run against the
668 audited rows it picks the same id as the applied run in every case and would have
left 14 for a printing decision.

## The Radiant Collection rows (2026-12-08)

TCGplayer keeps the 25 RC cards in their own group: **1465, `Legendary Treasures: Radiant
Collection`**. Its listing has one product per card, numbers `RC1/RC25` through
`RC25/RC25`, and every one of those products is priced under **one printing: Holofoil** —
the group carries no Normal and no Reverse Holofoil product at all. That is the evidence
this decision rests on, and it is the listing, not a preference.

**TCGdex says otherwise for eight of them.** It files `RC1`, `RC2`, `RC6`, `RC8`, `RC9`,
`RC12`, `RC18` and `RC23` as `normal` + `reverse` (`holo: false` in the live payload), so
their rows are `normal` and `reverse_holofoil` and there is no `holofoil` row for
their single product to land on. The rest of the subset is inconsistent in the same way:
fourteen cards are `normal` only, three are `holo` + `reverse`. A subset that TCGplayer
sells only as Holofoil cannot be all three.

The id these eight rows hold is `89382`, `89080`, `88154`, `88567`, `86472`, `89583`,
`87479`, `85194` — recorded by `add_tcgplayer_bridge.py` with `printing` NULL because
TCGdex stated no id for them at all (the id it does state is the *main-set* product:
`RC1` -> `89381`, which TCGplayer's own listing numbers `6/113`; that claim was already
excluded by number in the 81 decisions above).

**The rule, applied in `services/workers/mapping.py`** (`base_row_for_holo`): a
TCGplayer product labelled a plain Holofoil is mapped to the card's plain row as
`id+printing-override` at confidence 0.6 when all four hold:

1. the bridge row carries **no printing** — the id was matched by the card's number, so
   TCGdex never said which printing the product is;
2. the id names exactly **one card** (two cards sharing it stays a mismatch);
3. the card has a `normal` row and **no** `holofoil` row;
4. the label is a plain Holofoil (Reverse Holofoil and 1st Edition stay mismatches).

The condition in (1) is what keeps the rule from reaching anything else: across the whole
catalogue 155 TCGplayer products sit at `printing_mismatch`, and only 16 of them (these
eight cards, live and archive) have an id the bridge recorded without a printing. The
rule was measured before it was applied: **8 card rows, 16 products, every one an RC
card.** The price is marked as an override wherever it is shown, so no page reads it as
the plain printing's own price.

Applied: mapper wrote 16 rows, `build_bars --new-only` built 8 live + 8 archive products,
and `build_signals` priced the eight base rows: Snivy `RC1` $2.96, Servine `RC2` $2.35,
Piplup `RC6` $16.74, Ralts `RC8` $8.92, Kirlia `RC9` $7.02, Stunfisk `RC12` $5.81,
Minccino `RC18` $9.56, Emolga `RC23` $84.19 (market, 2026-12-06, 91 prints). The
catalogue went **776 -> 768 unpriced** (31,467 -> 31,475 priced). **The eleven reverse
rows stay unpriced on purpose**: TCGplayer's RC group has no reverse-holo product for any
of these cards, so there is no observation to quote.

### The other fourteen cards (2026-12-08)

TCGdex states no TCGplayer id at all for fourteen RC cards, so no audit ever asked for
one — they sat in the Cardmarket-only bucket because a Cardmarket id is mapped.
`scripts/add_subset_bridge.py --group 1465 --set bw11` fills that from the same group
listing. It matches on the **product's number only** (`RC4/RC25` is card `RC4`); the names
are annotated (`Meloetta EX (Full Art)`) and prove nothing. It writes `printing` NULL and
refuses a number with zero or two products, or an id another card already holds. Report
run: 16 rows in `bw11` had no TCGplayer id; 14 are RC cards with exactly one product each
in 1465; the other 2 are main-set full arts (`97`, `109`) with no product in this group
and were reported, not guessed.

The ordinary pipeline then ran: mapping wrote 14 rows (each of these cards has a single
`normal` row, so `resolve` maps the product and the existing `printing_overrides` marks
the Holofoil label at 0.6 — the new fallback is not involved), `build_bars --new-only`
gave each 400 archive + 1 live bar, `build_signals` **31,489 of 32,076 in 478.9 s**.
Prices (market, 2026-12-06): Growlithe `RC4` $33.57, Torchic `RC5` $10.45, Pikachu
`RC7` $119.48, Gardevoir `RC10` $19.05, Meloetta-EX `RC11` $16.63, Purrloin `RC13`
$8.15, Eevee `RC14` $41.20, Teddiursa `RC15` $6.04, Ursaring `RC16` $9.60, Audino `RC17`
$5.59, Elesa `RC20` $2.49, Shaymin-EX `RC21` $48.67, Mew-EX `RC24` $341.50,
Meloetta-EX `RC25` $35.56.

**The whole 25-card subset now prices**; only its eleven reverse rows are empty, because
TCGplayer sells no reverse product for any RC card. Catalogue **768 -> 754 unpriced**
(31,475 -> 31,489 priced), and the Cardmarket-only bucket fell 586 -> 572 by exactly
these fourteen.

Two cuts came out of re-reading the rule the same night. `_labelled_ids` ran its own
`card_external_id` scan over the same ids `_candidates` already read; `_candidates` now
returns the labelled ids from that one pass (one query per page instead of two, ~20 lines
fewer). And the `"holofoil" in variants` clause in `base_row_for_holo` was unreachable:
`resolve` maps a plain-Holofoil product to a holo row before the fallback is reached, so
the clause and its set build are gone. The `TCGPLAYER_SOURCES` guard was measured
redundant (after the no-printing condition, 0 non-TCGplayer products satisfy the rest) but
kept: it states the rule's domain in one line instead of relying on only bridge-written
ids ever being NULL.

The shared-id rule cannot put a price on the wrong card, and this was checked against the
written data rather than argued: **all 667 recorded ids map to the audited card and 0 to a
different one** (649 to the card, 75 of those to another printing row of it; 4 products
still unmapped, 1 id held by a sibling). The reason is structural — a product row is
assigned only when its printing names exactly one candidate, and a write is refused when
a card of the same printing already holds the id — so a shared id either adds a second
*printing* of one card or changes nothing.

## Generations' Radiant Collection (2026-12-08)

The same fill on the next subset. Generations' RC cards sit in `g1` (`RC1`–`RC32`) and
TCGplayer keeps them in group **1729, `Generations: Radiant Collection`**: 32 products,
`RC1/RC32`–`RC32/RC32`, one per card. Nine already held a `tcgcsv_live` id and priced; the
other 23 carried only a Cardmarket id, so no audit had ever asked for a USD one.

`scripts/add_subset_bridge.py --group 1729 --set g1` reported 28 rows in `g1` with no
TCGplayer id: **23 are RC cards** with exactly one product for their number, and five were
reported rather than guessed — `28a` Jolteon-EX and `67`/`68`/`69`/`73a` are main-set
cards (group 1728), so group 1729 has no product of theirs.

Pipeline, no special cases: mapping wrote 23 rows — **11 as `id+printing-override`** (those
products are labelled Holofoil while the card's row is Normal, the same shape eight of the
nine existing RC rows already had) and **12 as a plain `id`**, because 13 of the subset's 32
products are labelled Normal. `build_bars --new-only` built 32 archive + 32 live products
at 400 bars each, and `build_signals` priced **31,512 of 32,076 in 682.9 s**.

**All 32 Generations RC rows now price** (market, 2026-12-06): Chikorita `RC1` $13.17,
Shroomish `RC2` $4.34, Charmander `RC3` $17.90, Charmeleon `RC4` $16.75, Charizard `RC5`
$46.59, Flareon-EX `RC6` $87.33, Snorunt `RC7` $7.97, Froslass `RC8` $5.49, Raichu `RC9`
$14.98, Dedenne `RC10` $23.80, Wobbuffet `RC11` $5.86, Gulpin `RC12` $9.77, Jirachi
`RC13` $24.07, Espurr `RC14` $24.47, Meowstic `RC15` $9.77, Yveltal `RC16` $5.24,
Flabébé `RC17` $5.51, Floette `RC18` $4.45, Swirlix `RC19` $17.73, Slurpuff `RC20`
$8.00, Sylveon-EX `RC21` $98.72, Diancie `RC22` $6.57, Swablu `RC23` $6.89, Altaria
`RC24` $26.02, Fletchling `RC25` $5.45, Floral Crown `RC26` $2.72, Wally `RC27` $4.43,
Flareon-EX `RC28` $180.28, Pikachu `RC29` $135.07, Gardevoir-EX `RC30` $95.89,
M Gardevoir-EX `RC31` $104.42, Sylveon-EX `RC32` $191.11.

Catalogue **754 -> 731 unpriced** (31,489 -> 31,512 priced), and the Cardmarket-only
bucket fell 572 -> 549 by exactly the 23. The five main-set rows are the ones that stayed
unpriced: they need group 1728, not this group — see *The five Generations main-set rows*
below.

## The named subset groups that had nothing to fill

Hidden Fates' Shiny Vault (group **2594**, 94 products `SV1/SV94`–`SV94/SV94`) was already
complete: `--set sma` reports **0** rows without a TCGplayer id and all 94 cards price —
the 667-id write had filled it. Shining Fates' Shiny Vault (`swsh4.5sv`, group 2781) is
the same.

The Trainer Gallery sets do have their own groups (3020, 3172, 3068, 17674, 17689), but
`add_subset_bridge.py` reports 0 rows to fill for each of them, because every row already
holds an id. Those ids are **not** all right: `swsh9tg:TG06` holds 263778, which prices
`swsh9:062` and is not in group 3020's listing at all, so the 9 unpriced Trainer Gallery
cards were a wrong-id-claim decision, not a fill — see the next section. The other four
groups were checked on 2026-12-09 (see *The other four Trainer Gallery groups*).

## The 9 Trainer Gallery rows: replaced, not filled (2026-12-09)

TCGplayer numbers Brilliant Stars in two groups: **2948** for the main run
(`062/172`, 172 products) and **3020** for its Trainer Gallery (`TG01/TG30`-`TG30/TG30`,
30 products, one per card, every one labelled **Holofoil**). All 30 of group 3020's
products were already in `market_product` and 28 of them already priced their own
Trainer Gallery row; the 7 left at `no_id_match` were exactly the cards whose bridge id
is a main-group product.

`scripts/fix_subset_claims.py` (report first, `--apply` after) reads both listings. Its
rule is TCGplayer's own numbering and nothing else: an id a subset row holds whose
product is in the set's **main** group and carries the row's name is the main-set print;
the subset group's product for the row's own number (`TG06/TG30` for `TG06`) is the
row's product. A bridge id is not deleted (the crawl restores it), so the correction is
one `bridge_exclusion` row (`rule = subset-number`) beside it and the subset product as
a second claim. Where the card has two printings and the group lists one product, the
product's label picks the row through `variant_for_printing` — the same function the
mapper uses.

| row | held (group 2948) | really is | own product (group 3020) | price |
|---|---|---|---|---|
| `TG06` Dusknoir | 263778 | `062/172` Dusknoir | 264214 | $2.69 |
| `TG07` Dedenne | 263783 | `067/172` Dedenne | 264215 | $6.87 |
| `TG08` Alcremie | 263787 | `071/172` Alcremie | 264216 | $3.63 |
| `TG16` Mimikyu V | 263784 | `068/172` Mimikyu V | 264221 | $85.44 |
| `TG17` Mimikyu VMAX | 263785 | `069/172` Mimikyu VMAX | 264222 | $65.69 |
| `TG24` Acerola's Premonition | 263852 | `129/172` | 264228 | $8.03 |
| `TG24` reverse | 263852 | `129/172` | none | — |
| `TG26` Gloria | 263863 | `141/172` | 264229 | $4.97 |
| `TG26` reverse | 263863 | `141/172` | none | — |

Pipeline, no special cases: 9 exclusions and 7 ids written, mapper, `build_bars
--new-only` (4,824 bars in 36.1 s), `build_signals` **31,535 of 32,080 in 271.4 s**
(31,523 -> 31,535). Catalogue **720 -> 708 unpriced**. Twelve rows priced, not seven:
the seven Trainer Gallery rows above and the five main-set rows whose ids had been
shared — `swsh9:062` holo $0.24, `068` holo $4.06, `069` holo $14.74, `129` reverse
$0.22, `141` reverse $0.23 — so **`swsh9` now has no unpriced row**.

The two reverse rows are the real remainder: group 3020 sells one Holofoil product per
card and no reverse product, so `TG24` and `TG26` reverse stay unpriced until a source
sells them. `swsh9tg` therefore stands at 2 unpriced rows of 32.

## The other four Trainer Gallery groups: nothing to replace (2026-12-09)

Brilliant Stars was the only Trainer Gallery set where a row held a main-set product.
The other four were measured the same way, from both listings of each set, cached under
`data/cache/tcgcsv_products/` by the same `group_products()` call that the audit uses:

| set | subset group | products | main group | products |
|---|---|---|---|---|
| `swsh11tg` Lost Origin Trainer Gallery | 3172 | 30 | 3118 | 217 |
| `swsh10tg` Astral Radiance Trainer Gallery | 3068 | 30 | 3040 | 216 |
| `swsh12tg` Silver Tempest Trainer Gallery | 17674 | 30 | 3170 | 215 |
| `swsh12.5gg` Crown Zenith Galarian Gallery | 17689 | 70 | 17688 | 160 |

Report of `scripts/fix_subset_claims.py`, one run per set and no `--apply`:

| set | rows holding an id | of those, in the main group | in its own group | priced |
|---|---|---|---|---|
| `swsh11tg` | 30 | **0** | 30 | 30 of 30 |
| `swsh10tg` | 30 | **0** | 30 | 30 of 30 |
| `swsh12tg` | 30 | **0** | 30 | 30 of 30 |
| `swsh12.5gg` | 70 | **0** | 70 | 70 of 70 |

Each run printed `0 rows to price | 0 main-set claims to exclude | 0 left alone`, so
nothing was written and no bar or signal job was needed. Every card in all four sets has
one row, that row's id is a product of the set's own subset group, the group lists a
product under the row's own number, and the row prices. The evidence is the listings:
no row's id appears in its main group's listing, so the `subset-number` rule has nothing
to exclude and nothing to replace.

## The five Generations main-set rows (2026-12-08)

The five `g1` rows the RC fill left over are main-set cards, so group **1728**
(`Generations`, 84 products numbered `n/83`) is where their products would be.
`add_subset_bridge.py --group 1728 --set g1` reported 5 rows without a TCGplayer id,
**3 to write** and 2 with no product for their number; the report was read and `--apply`
then wrote the 3.

| card | product | number |
|---|---|---|
| Poké Ball `67` | 113725 | `67/83` |
| Pokémon Center Lady `68` | 113726 | `68/83` |
| Pokémon Fan Club `69` | 113727 | `69/83` |

Each is a single product whose number and name both match the card; group 1728 lists
nothing else under those numbers, and no other card held the id.

**The two `a` rows have no product of their own.** Group 1728 holds one **Jolteon EX**
(`28/83`, 113686) and one **Team Flare Grunt** (`73/83`, 113731), and each already
prices the plain row (`g1:28`, `g1:73`). One product cannot price both rows without
quoting the same listing twice, so `28a` and `73a` stay unpriced — the "sibling-owned"
case the 819 audit counted 22 of, not a missing id.

Pipeline, no special cases: mapping wrote 29 rows — each card's Normal product maps to
its normal row as `id`, while the same product's Reverse Holofoil line stays
`printing_conflict` because the card has no reverse row, so no reverse price is invented;
`build_bars --new-only` built 3 archive + 3 live products at 400 bars each; and
`build_signals` priced **31,515 of 32,076 in 430.2 s**.

Prices (market, 2026-12-06): Poké Ball `67` $0.19, Pokémon Center Lady `68` $0.28,
Pokémon Fan Club `69` $0.30. Catalogue **731 -> 728 unpriced** (31,512 -> 31,515
priced), Cardmarket-only **549 -> 546**, and `g1` is down to 2 unpriced rows — both
`a` printings above.

## The fifteen mapped-but-unbuilt cards (2026-12-08)

`price_gap.py` counted 15 cards with a TCGplayer product mapped and no signal. The lake
says they fail for two different reasons, and only one of them is a missing build.

**No market value in the window (8, fixable by depth).** The product has an
`aggregate_market` value in the lake, but only before 2025-11-02, where the 400-day
bar window starts:

| card | product | last market day | price built |
|---|---|---|---|
| `bw1:108` Lightning Energy reverse | 86782 Reverse Holofoil | 2024-03-31 | $10.00 |
| `pop8:12` Chimchar | 84287 Holofoil | 2024-03-13 | $5.48 |
| `bwp:BW28` Tropical Beach | 90048 Normal | 2024-06-27 | $99.99 |
| `ex7:107` Mudkip ☆ | 87616 Holofoil | 2024-11-09 | $417.99 |
| `neo4:111` Shining Raichu 1st Edition | 89169 1st Edition Holofoil | 2024-11-13 | $399.99 |
| `hgssp:HGSS18` Tropical Tidal Wave | 90052 Holofoil | 2025-02-03 | $599.95 |
| `ecard3:149` Ho-oh | 86121 Holofoil | 2025-02-20 | $400.00 |
| `ex5:9` Machamp | 251241 Holofoil | 2025-03-05 | $32.95 |

Bars for these 15 products were rebuilt over the whole lake with the pipeline's own
builder: **3,179 observed bars + 97 carried = 3,276 rows** in `daily_bar`, over the
lake's **1,033-day window** (2024-02-08 -> 2026-12-06). A product gets a bar only on a
day the archive observed it, plus a carry across a gap of at most 7 days, so 1,033 is
the window, not the number of bars per product (the widest is `90056:Normal` at 812
rows, the narrowest `85466:Reverse Holofoil` at 2). No mapping, threshold or rule
changed; the window is the only difference, and the bars are the same builder's output.

Repeatable: `scripts/build_bars.py --product-id <id> [--product-id <id> ...] --days 0`
(`build_product_bars`, `record_days=False`, ids from `market_product.product_id`).
Re-run on 2026-12-09 it rebuilt the same 15 products in 23.0 s and reported the same
3,179 + 97, so the deep pass is one command rather than a throwaway caller.

**No market value ever (7, not fixable by depth).** The archive publishes only
`aggregate_low`, `aggregate_mid` and `aggregate_high` for these products, never
`aggregate_market`, so there is no market price to show at any depth:
`bw1:106` Fire Energy reverse (last data 2024-09-07), `bw1:111` Darkness Energy reverse
(2025-10-17), `ecard1:161` Fire Energy reverse (2025-03-26), `ecard1:163` Lightning
Energy reverse (2024-08-15), `dpp:DP05` Tropical Wind (2026-03-08), `dpp:DP48`
Tropical Wind (2026-07-16) and `np:5` Mudkip (2026-05-19). Quoting their low would be a
different price than every other card shows, so they stay unpriced until the currency
decision or a market value exists.

`build_signals` then priced **31,523 of 32,076 in 485.6 s** (8 more), and the gap fell
**728 -> 720**. The eight new prices are old by nature: `observed_date` runs
2024-03-13 to 2025-03-05, and the card page now states it next to the price
(`observed 2024-11-13 · tcgcsv_archive`) instead of calling the series live. The chart
is windowed from the last bar that carries a market value, not from the last bar row,
so a product that kept publishing only low/mid/high after its last market value does
not cut its own price out of the chart.

## Recount after the Trainer Gallery passes (2026-12-09)

`scripts/price_gap.py` counted the live database again after the Brilliant Stars subset
fix and after the other four Trainer Gallery groups were checked:

| what | cards |
|---|---|
| catalogue | 32,243 |
| with an observed USD price (`card_signal`) | 31,535 |
| **no price** | **708** |
| of those: Cardmarket only (EUR, no USD product mapped) | **538** |
| of those: a TCGplayer product is mapped, no market value observed | **7** |
| of those: no mapped product at all | **163** |

538 + 7 + 163 = 708. The same counts after the EUR-only bridge pass are in *The 382
EUR-only cards that TCGplayer lists* below (31,856 priced, 387 left). `price_gap.py` counts a card as unpriced when `card_signal` has no
row, and that table holds USD bars only. The site does not leave those 538 blank: since
2026-12-09 it shows their Cardmarket price in EUR (532 its average, 6 its trend), and
the script still lists them under "CM only" because it measures the USD gap.

The 12 rows that priced since the last published count left two buckets: the gap went
**720 -> 708**, Cardmarket-only **546 -> 538** and unmapped **167 -> 163**, while
mapped-without-a-signal stayed at **7**. Eight of the twelve were counted as
Cardmarket-only before the fix and four as unmapped.

The 7 mapped-but-unbuilt cards are the same ones *The fifteen mapped-but-unbuilt cards*
above named as having no market value at any depth: `bw1:106` and `bw1:111` reverse,
`ecard1:161` and `ecard1:163` reverse, `dpp:DP05`, `dpp:DP48` and `np:5`. Nothing has
changed for them, but the currency question is no longer their blocker: it was answered
on 2026-12-09 by showing EUR with a label, and these 7 have no Cardmarket product at all
— TCGplayer publishes only low, mid and high for them, so they wait on a market value.

The 538 Cardmarket-only cards no longer stay blank. Chosen option B on 2026-12-09: the
site now shows their Cardmarket value in EUR with the currency and the source named on
the card page and in the catalogue. The value is kept out of the USD totals, the price
bands, the USD price and change sorts, and every change figure — `card_signal` still
holds USD rows only, so a euro price gets no 30-print or 90-print change. The EUR-only
filters are ordered by their own EUR price (`order=eur`, highest first), because neither
the change sort nor the USD price sort has a value there: asking for either on those two
filters runs the EUR sort and says so. The catalogue
split is now 31,535 USD + 538 EUR + 170 with no price = 32,243.

**The 6 trend-only cards (2026-12-09).** Cardmarket publishes a trend and no average
for 4,012 of its 22,275 mapped Pokémon products (18%), so a missing `avg` is normal for
that source, not damage to the data. The 6 cards are `bw5:12` Flareon, `bw10:14`
Squirtle, `pop6:4` Pachirisu, `pop7:8` Kirlia, `xyp:XY47` Heliolisk and `xyp:XY105`
Mawile Spirit Link. The decision: show the trend, never in place of an average. The same
`EUR_HEADLINE` query asks for the average first and falls back to the trend only when the
row's own price basis has none; the payload carries `observed_measure` (`market`, `average`
or `trend`) and the card page names it — "Cardmarket trend · no average published" — so
the number is never read as an average price. The catalogue counts them apart:
`priced_eur` 538 with 6 of them `priced_eur_trend`. Two of the six (Kirlia €0.46 against
a €35.99 lowest offer, Mawile €5.80 against €20.00) are thin markets, which the label
and the absent change figure say, and no chart is drawn: a trend bar holds no average
to plot.

**The 175 -> 116 EUR pass (2026-12-09).** A Cardmarket `idProduct` publishes two price
bases: the plain columns (`avg`, `trend`, stored with `printing` NULL) and the holo
columns (`avg-holo`, `trend-holo`, stored with `printing` `holofoil`). The headline used
to accept either basis for any row and then prefer the average, so a holofoil row could
show the plain print's average and a plain row the holo price. `EUR_BASIS` now makes
each card row read only its own version: `normal` and `first_edition_normal` read the
plain columns, `holofoil` and `first_edition_holofoil` the holo ones, reverse holofoil
none (Cardmarket has no reverse column), and a holo-only card — no plain row beside it —
reads the plain columns because that is its only print. The same rule drives the
`priced_eur`, `priced_eur_trend` and `unpriced` counts, so a counted card is a card that
shows the price. The EUR headline went from 175 rows to 116. 59 rows lost EUR because
their own version is not priced in this file: 50 holofoil rows whose mapped product is
the plain basis of a card that also has a plain row (the plain price stays on that
sibling row), 8 `sve` reverse rows, and 1 other. 31 rows that kept EUR changed price
because they now read their holo column (for example `bw11:97` €30.00 -> €4.68). The
catalogue split is now 31,895 USD + 116 EUR + 232 with no price = 32,243.

The 104 sets with a gap, worst first, with their Cardmarket-only count in brackets:
`xyp` 132 (126), `ex15` 67 (67), `ex13` 45 (44), `ex11` 27 (26), `sv05` 21 (11),
`ex14` 19 (16), `me01` 18 (6), `bw1` 17 (14), `sv09` 16 (6), `bw11` 13 (2). `swsh9tg`
is down to its 2 reverse rows and `swsh9` has none.

## The 382 EUR-only cards that TCGplayer lists (2026-12-09)

A card with a Cardmarket product was never asked whether TCGplayer also sells it: the
mapping pass maps products, and `scripts/unmapped_tcgplayer.py` skips a card that
already has a mapped product of any source. So the 538 cards in the EUR bucket hid a
second gap, and one the user spotted by hand: Blastoise EX `XY30` is on TCGplayer as
product 96393, with an observed market value in our own lake.

New `scripts/add_eur_bridge.py` (report first, `--apply` after) asks that question for
every EUR-only card. It reads the groups the set's already-mapped products sit in, looks
for the card's number in that group's cached listing, and accepts a product only when
the name matches too, after TCGplayer's annotations are removed. It refuses an id the
card already has, an id another card of the same printing holds, and a number carried by
more than one product.

Report before writing (`data/reports/eur538_bridge.csv`, one row per card):

| outcome | cards |
|---|---|
| id written (number and name match in the set's group) | **382** |
| no group for the set: no product is mapped, so there is no group to name | 83 |
| already has a TCGplayer id (the id is not the blocker) | 26 |
| no product with the card's number in the group | 16 |
| number matches, name differs (mostly the Prism Star cards) | 29 |
| more than one product matches (4 and 7 products) | 2 |

382 + 83 + 26 + 16 + 29 + 2 = 538. The first row is Blastoise EX `XY30` -> 96393.

Pipeline, in the usual order: 382 `card_external_id` rows for `tcgcsv_live`,
`map_products.py` (**324 of the 382** cards got a TCGplayer product; 58 did not),
`build_bars.py --new-only` (121,185 bars in 46 s, 616 new live bars), and
`build_signals.py` (**31,856 of 32,077** in 396 s).

| what | before | after |
|---|---|---|
| with an observed USD price | 31,535 | **31,856** |
| Cardmarket only (EUR) | 538 | **214** |
| no price in any currency | 170 | **173** |
| the 382 written cards that now show USD | - | **324** |

31,856 + 214 + 173 = 32,243. Blastoise EX now reads **$11.18**, observed 2026-12-06,
+13.7% over 30 prints (the 400-bar archive series; the two live prints run to $14.07 on
2026-12-08 but the signal is built from the deeper series).

The 3-card difference between 324 gains and a net gain of 321 is not a lost price: in
`ex13:21` Latias, `ex13:22` Latios and `ex11:49` Metang the single TCGplayer product
moved from the holofoil row to the normal row of the same card, which is the row the
new id names. Each card still shows a price; the holofoil row now shows EUR only.

The 156 cards left alone are the next questions: 83 sets with no mapped product need
their group named, 26 already hold an id the mapper refused, 16 have no product with
their number, 31 need a human look at the name. The next section settles 30 of those 31.

## The 29 name-mismatch cards, and the 30 ids written (2026-12-09)

The 29 cards whose number matched a TCGplayer product but whose name did not were read
one by one. Three shapes, no guesswork:

* **23 Prism Star cards.** TCGdex writes the symbol ("Cyrus ◇"), TCGplayer spells it out
  ("Cyrus Prism Star"). Same number, same set group, same card.
* **5 Team Flare cards.** TCGplayer drops the printed label: "Battle Compressor Team Flare
  Gear" is sold as "Battle Compressor", "Head Ringer Team Flare Hyper Gear" as "Head
  Ringer".
* **1 Pokedex card.** `dp1:111` "Pokédex HANDY910is" is sold as "Pokedex (HANDY910is)":
  TCGdex writes the subtitle beside the name, TCGplayer in brackets.

Two changes went into `scripts/add_eur_bridge.py` before any id was written:

* **The set's own group is downloaded when the cache lacks it.** The script matched only
  against groups already in `data/cache/tcgcsv_products/`, and for Cryogonal `swsh7:43`
  that file was missing, so the card was judged against group 1840 and three other sets'
  43-number cards. It now fetches the largest-vote group of the set (one request, written
  to the same cache) and keeps `--offline` for a run that must not touch the network.
* **A second name pass.** When the plain name does not match, the comparison drops the
  words one marketplace adds and the other never writes (`prism`, `star`, `team`, `flare`,
  `gear`, `hyper`) and keeps brackets. A different card that shares only a filler word
  still does not match: "Energy ◇" does not take "Beast Energy Prism Star".

Report (`data/reports/eur_namefix.csv`, keys in `data/reports/eur_namefix_keys.txt`) for
the 31 cards: **30 to write, 1 left alone**. The one left alone is `xyp:XY176` Champions
Festival: TCGplayer lists eight XY176 products (Champion, Finalist, Semi-Finalist, Quarter
Finalist, Top Sixteen, Top Thirty-Two, Staff, and plain 2016), so the number cannot choose
and a human must. Only two of the eight carry a price in our lake.

Pipeline: 30 `card_external_id` rows, `map_products.py` (**29 of 30** cards got a TCGplayer
product), `build_bars.py --new-only` (11,256 bars in 42.9 s), `build_signals.py` (**31,885
of 32,077** in 466 s).

| what | before | after |
|---|---|---|
| with an observed USD price | 31,856 | **31,885** |
| Cardmarket only (EUR) | 214 | **185** |
| no price in any currency | 173 | **173** |

31,885 + 185 + 7 + 166 = 32,243. The live API returns the new prices from that pass: Giratina ◇
`sm5:58` **$83.17**, Jirachi ◇ `sm7:97` **$51.44**, Darkrai ◇ `sm5:77` **$46.56**, Battle
Compressor `xy4:92` **$2.69**, Pokédex HANDY910is `dp1:111` **$0.27** — all with a 400-bar
USD series to 2026-12-06.

## The full EUR-only run: 10 ids written, 72 rows already priced (2026-12-09)

The next run covered every EUR-only card (185) and downloaded the 25 groups its cache
lacked. The matches were reported before anything was written:

| outcome | cards |
|---|---|
| id already on the card | 84 |
| the product already prices this card's normal row | 56 |
| the product already prices this card's holofoil row | 16 |
| **id written** | **10** |
| no product with this number | 8 |
| number matches, name differs | 10 |
| several products match | 1 |

The 72 in the middle rows are the Cryogonal shape at scale: a card whose one TCGplayer
product already prices another of its own printing rows. Each of those 72 holding rows
carries a `card_signal`, so no price was lost by not writing them, and no product is
claimed twice. Two changes made that visible: the insert states its own `WHERE NOT EXISTS`
(`card_external_id` has no unique constraint, so `INSERT OR IGNORE` guards nothing), and a
product that already prices another row of the same card is refused instead of written.

Pipeline: 10 `card_external_id` rows, `map_products.py` (**10 of 10** cards got a product;
`sm3.5:73` needed the printing override, because TCGplayer sells the number only as a
Full Art card), `build_bars --new-only` (2,747 bars: 2,728 archive from 30 products,
19 live), `build_signals.py` (**31,895 of 32,077** in 478 s).

| what | before | after |
|---|---|---|
| with an observed USD price | 31,885 | **31,895** |
| Cardmarket only (EUR) | 185 | **175** |
| no price in any currency | 173 | **173** |

The live API reads USD on all 10: Kommo-o `30th:143` $0.82, Mewtwo ex `151` $36.53, Mew ex
`152` $69.72, Gengar ex `154` $53.46, Pikachu δ `ex12:93` $252.01, Pokémon Breeder
`sm3.5:63` $0.28 and `73` $10.98, Pokémon Catcher `sm3.5:64` $0.12 and `xy0:36` $0.38,
Poké Ball `xy0:35` $0.16.

The 10 name-differs are 2 Blend Energy cards (`bw6:117/118`: TCGplayer writes the initials
GFPD and WLFM) and 8 `sve` reverse energies whose numbers match another set's cards
(Hypno, Duskull and so on). `xyp:XY176` Champions Festival is still the one card with
several products.

The 1 card that did not map is Cryogonal `swsh7:43`. TCGplayer sells it as Normal and Reverse
Holofoil, and both products already map to our own `normal` and `reverse_holofoil` rows
of the same card. The EUR-only row is a third, `holofoil` finish TCGplayer does not sell
separately, so its bridge id was removed again. The card shows USD on its normal row and
EUR on this one.

**Correction.** The first account of that delete was wrong. It said the card held two
rows for the same id and blamed the table's missing unique constraint, which would have
written a duplicate. The two rows were the new TCGplayer row and the card's **Cardmarket**
row (`740468`, written 2026-12-07). The delete selected on the card key alone, so it took
both. The Cardmarket row was restored the same day, and no duplicate ever existed for
this card. The missing constraint was still a real trap, for a different reason:
`INSERT OR IGNORE` guards nothing when nothing is unique, and a count of the whole table
found one true duplicate (`ecard2:74b`, id 84972, written twice on 2026-12-08 by an
earlier bridge script). The older of the two rows was removed and migration 008 replaced
the printing-sensitive index with `(card_key, source_id, external_id)`, so a second row
for one card and id is now refused by the database itself. The script also states its own
`WHERE NOT EXISTS` and refuses an id that already prices another row of the same card.

## The Cardmarket version quoted on an EUR row (2026-12-09)

Cardmarket sells one card as several products: the ordinary print, and special versions
with Staff and Championship stamps, trophy cards and promos. TCGdex names a special
version for some cards' `holo` variant (`variants_detailed[].thirdParty.cardmarket`)
while `pricing.cardmarket.idProduct` names the ordinary print. The bridge had written
the special ids, so an EUR row could quote a €37.53 Raichu next to the €1.61 ordinary
product.

`scripts/audit_cardmarket_versions.py` compares like with like: the row's own figure
(the holo bar against `avg-holo`, the plain bar against `avg`) with TCGdex's figure on
the same side of the ordinary product. "TCGdex still lists the id" is not a verdict.
Report `data/reports/cardmarket_version_audit_2026-12-09.csv`: 444 claims on 432 rows
in ids 440000–459999, 292 ids — **383 already the ordinary id, 34 near guide, 14 above,
12 far above, 1 no comparison**.

A price ratio cannot see a version, so 26 ids were read on their Cardmarket page (the
URL slug names the version). **17 claims on 14 rows quoted a special version, 8 quoted
the ordinary price and stayed**, and Pokémon Collector `450098` stayed undecided.

| write | claims |
|---|---|
| first pass: moved to TCGdex's ordinary product, with the row's own printing | 12 |
| next pass: dropped the special claim (the row already held the ordinary id) | 9 |
| next pass: moved — Raichu `450203`→`299445`, Shelmet `450378`→`280134`, Espeon `449493`→`280376` | 3 |
| Loudred `ex9:35` and Delibird `bw7:38`: that pass wrote two claims each, both dropped | 4 |
| leftover: Raichu `450208` (€37.53), `450213` (€27.40), `450218` (€21.00), Delibird `449428` (€50.00) | 4 |
| **refused: Deoxys `ex8:16`** | **1** |

Reports: `cardmarket_version_fix_2026-12-09.csv` (12 rows), `cardmarket_fix_2026-12-09.csv`
(16 claims), `cardmarket_fix_2026-12-09_leftover.csv` (4 claims). The leftover pass uses
`--label` so it does not overwrite the earlier backup of the same day.

After the last pass the two rows hold one Cardmarket claim each, the ordinary product.
Delibird `bw7:38:holofoil` reads **€1.23** in the live API, from `280625`, in place of
€50.00. Raichu `sm3:41:holofoil` still shows **$1.26** because its TCGplayer product is
the headline source; its EUR claim (`299445`) carries €1.61 on that day's bar, in place
of €37.53. Bars were rebuilt for both products (6 bars; the `default` side of each has no
card mapping, so only the holo side has bars).

Deoxys `ex8:16:normal` keeps `449433`. The row also holds TCGdex's price id `276419`,
and TCGdex gives that same id to `ex8:17`, `ex8:18`, `ex8:98` and `ex8:99`, so nothing
on the row says which card the price is for. The clash is recorded in
`data/reports/cardmarket_version_refusals.csv`, which the audit reads: such a claim now
shows the verdict **refused: id shared** instead of a price ratio, so a later proposal
will not offer it again. The re-run reads 424 claims on 418 rows and 272 ids — 383
already ordinary, 30 near guide, 7 above, 2 far above, 1 refused, 1 no comparison.

## The 42 human-look rows, decided (2026-12-09)

`data/reports/unmapped_manual_2026-12-09.csv` records all 47 rows the audit left
unreached (the 42 human-look rows, the 2 printing decisions already applied, and the 3
not listed), each with the proposed id, the decision and the evidence for it.
`scripts/add_tcgplayer_bridge.py --decisions` writes only the `accept` rows and keeps the
same two refusals as the audit path: an id the card already has, and an id another row of
the same printing already holds.

| decision | rows | evidence |
|---|---|---|
| accept: same number, abbreviated name | 11 | Unit Energy GRW/LPM/FDY and Fairy Charm G/P/F/O/L carry the card's own number in the card's group |
| accept: same number, TCGplayer typo | 2 | `neo4:33` Dark Exeggutor appears as "Dark Exeggcutor"; its 1st Edition and Unlimited products price both rows |
| no product of its own: the base row holds it | 22 | the `a`/`b` alternate arts (`g1:28a`, `xy10:54a`, ... `xyp:XY67a`): TCGplayer sells one product under the base number, already mapped to the base row |
| rejected: another card's product | 4 | `base1:8` Machamp -> Hitmonchan `42496`; `mep:120` -> Grimsley's Move `662167` from `me02`; `tk-xy-n:29` Switch -> Granbull `97994` from `tk-xy-sy`; `bwp:BW77` -> Pikachu - BW54 `202379`, which already prices BW54 |
| refused: one product on two cards | 2 | `sm1:168` and `sm1:171` carry the same names as `162`/`163`, and `127201`/`127202` already price those rows |
| TCGplayer lists no product | 4 | `xyp:XY202`, `bwp:BW78`, `dpp:DP54`, `dpp:DP55` |
| already priced since the printing decisions | 2 | `cel25cc:CC020`, `CC021` |

**13 rows over 12 cards priced** (market, 2026-12-06): Dark Exeggutor `neo4:33` $8.10,
its 1st Edition $23.69, Fairy Charm Lightning `sm10:172` $0.20, Unit Energy GRW `sm5:137`
$0.46, LPM $0.52, secret GRW $19.12, secret LPM $14.85, Unit Energy FDY `sm6:118` $1.22,
secret FDY $26.49, Fairy Charm Grass $0.23, Psychic $0.22, Fighting $0.29, Dragon $0.19.

The other 29 rows need nothing: 22 are sold only as the base card, 4 have no product,
2 would put one product on two cards, and 1 already priced.

Pipeline: mapper **42 rows**, `build_bars --new-only` **17 products / 5,239 bars in
36.5 s**, `build_signals` **31,908 of 32,090 in 448.3 s**. Catalogue: USD 31,895 ->
**31,908**, EUR **116**, no price **219**; unmapped **166 -> 153**. 242 tests pass.

No card changed currency: **31,908** show an observed USD price, **116** show EUR only,
**59** are rows whose own version has no Cardmarket price, **7** are mapped but never
observed, **153** have no product.
