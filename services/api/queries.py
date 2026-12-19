"""Minimal card API + card page (Phase 2 slice).

Two things only: search the catalogue and look at one card. No indicators, no
predictions — this exists so the imported catalogue has a surface to be read
through, and so the next slice has an app to grow into.

Every query opens the database `readonly=True`: a page request must never be able
to hold the write lock the catalogue import needs.
"""

from __future__ import annotations

import json
import re
import sqlite3
from datetime import date, timedelta
from statistics import median
from typing import Any

from packages.grading import economics
from packages.indicators import build_series, summarise
from services.workers import grading_postage

# One definition of "matches": the page of rows and the match count must never
# disagree about what a search found. Names, set names/codes and card numbers match,
# including the printed form "85/124" built from card.local_id and card_set.printed_total.
SEARCH_TEXT = (
    "c.name || ' ' || COALESCE(s.name, '') || ' ' || c.set_id || ' ' || c.local_id || ' ' || "
    "COALESCE(c.local_id || '/' || s.printed_total, '') || ' ' || "
    "CASE WHEN c.local_id GLOB '[0-9]*' AND s.printed_total IS NOT NULL "
    "THEN CAST(c.local_id AS INTEGER) || '/' || s.printed_total ELSE '' END"
)
MATCH = f"{SEARCH_TEXT} LIKE ? ESCAPE '\\'"

SEARCH = f"""
SELECT c.card_key, c.name, c.set_id, s.name AS set_name, c.local_id, s.printed_total,
       c.variant, c.rarity, c.illustrator, c.image_url, c.image_url_large,
       -- Whether the card is in the owner's collection, so a search result can show it
       -- without opening the card page.
       EXISTS (SELECT 1 FROM holding h WHERE h.card_key = c.card_key) AS owned
  FROM card c
  LEFT JOIN card_set s ON s.set_id = c.set_id AND s.lang = c.lang
 WHERE {MATCH}
 ORDER BY CASE WHEN lower(c.name) = lower(?) THEN 0
               WHEN lower(c.name) LIKE ? ESCAPE '\\' THEN 1
               ELSE 2 END,
          length(c.name), c.name, c.set_id, c.local_id, c.variant
 LIMIT ? OFFSET ?
"""

CARD = """
SELECT c.card_key, c.name, c.set_id, s.name AS set_name, s.release_date,
       c.lang, c.local_id, c.variant, c.rarity, c.illustrator, c.supertype,
       c.subtypes, c.national_pokedex_numbers, c.regulation_mark,
       c.image_url, c.image_url_large,
       -- The importer stamps updated_at as it writes each card from the API payload,
       -- and nothing else writes `card`, so this is when the metadata was fetched.
       c.updated_at AS metadata_fetched_at
  FROM card c
  LEFT JOIN card_set s ON s.set_id = c.set_id AND s.lang = c.lang
 WHERE c.card_key = ?
"""

# Every printing of the same card in one set: normal, reverse holo, holo and the
# 1st edition printings. Each row is a separate card with its own price, so the card
# page can list them side by side instead of hiding the other printings on other keys.
CARD_VARIANTS = """
SELECT c.card_key, c.name, c.set_id, c.lang, s.name AS set_name, c.local_id,
       s.printed_total, c.variant, c.rarity, c.image_url, c.image_url_large
  FROM card c
  LEFT JOIN card_set s ON s.set_id = c.set_id AND s.lang = c.lang
 WHERE c.set_id = ? AND c.local_id = ? AND c.lang = ?
 ORDER BY c.variant
"""

# `printing` stays: one card can carry the same source and kind for normal and
# reverse-holofoil, and without it two price rows read as duplicates.
PRICES = """
SELECT m.source_id, m.printing, lp.price_kind, lp.value, lp.currency,
       lp.observed_date, lp.observed_at
  FROM market_product m
  JOIN latest_price lp ON lp.product_id = m.product_id
 WHERE m.card_key = ?
 ORDER BY m.source_id, lp.price_kind, m.printing
"""

SERIES = """
SELECT m.product_id, m.source_id, m.printing, m.mapping_method, m.mapping_confidence,
       b.bar_date, b.agg_market, b.agg_low, b.agg_trend, b.currency,
       b.n_observations, b.staleness_days, b.is_interpolated
  FROM market_product m
  JOIN daily_bar b ON b.product_id = m.product_id
 WHERE m.card_key = ?
 ORDER BY m.source_id, m.product_id, b.bar_date
"""

# Observed slab sales, newest first. No marketplace product is involved: a graded sale
# is identified by its card, its grader and its grade, and comes from a file the user
# imported, not from a capture job.
GRADED_SALES = """
SELECT grading_company, grade, sold_on, price, shipping, currency, source_id,
       cert_number, url
  FROM graded_sale
 WHERE card_key = ?
 ORDER BY sold_on DESC, grading_company, grade DESC
LIMIT ?
"""

# The current fee schedule, newest first per tier, and never a price list dated in the
# future: a company can publish next month's fees, and those are not what a seller pays today.
GRADING_FEES = """
SELECT * FROM grading_company_spec
 WHERE effective_date <= date('now')
   AND COALESCE(available, 1) = 1
 ORDER BY company, tier, effective_date DESC
"""


def _printing_key(value: object) -> str:
    """`reverse_holofoil` and `Reverse Holofoil` are the same printing."""
    return "".join(character for character in str(value or "").lower() if character.isalnum())


def _like(value: str) -> str:
    """Escape LIKE metacharacters so a user typing '%' searches for '%'."""
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _search_query(query: str) -> str:
    """Normalize a search term: no spaces around the slash, no leading hash."""
    text = re.sub(r"\s*/\s*", "/", (query or "").strip())
    return text[1:] if text.startswith("#") else text


def _pattern(query: str) -> str | None:
    """The LIKE pattern for a query, or None when there is nothing to search for."""
    text = _search_query(query)
    return f"%{_like(text)}%" if text else None


def search_cards(
    conn: sqlite3.Connection, query: str, limit: int = 48, offset: int = 0
) -> list[dict[str, Any]]:
    """One page of cards matching a name, set or card number; exact name first."""
    pattern = _pattern(query)
    if pattern is None:
        return []
    text = _search_query(query)
    rows = [
        dict(row)
        for row in conn.execute(
            SEARCH, (pattern, text, f"{_like(text)}%", limit, offset)
        )
    ]
    # A search result carries the same price the card page shows, from the same rule, so a
    # result cannot quote a marketplace number the card page has refused.
    for row in rows:
        row.update(NO_HEADLINE)
    prices = headline_prices(conn, [row["card_key"] for row in rows])
    for row in rows:
        row.update(prices.get(str(row["card_key"]), {}))
    return rows


SHOWCASE = """
WITH art AS (
  SELECT c.card_key, c.name, c.set_id, s.name AS set_name, s.release_date,
         c.local_id, c.variant, c.rarity, c.illustrator, c.supertype, c.subtypes,
         c.image_url, c.image_url_large,
         ROW_NUMBER() OVER (PARTITION BY c.set_id ORDER BY c.local_id DESC) AS rn
    FROM card c
    LEFT JOIN card_set s ON s.set_id = c.set_id AND s.lang = c.lang
   WHERE c.lang = 'en' AND c.image_url IS NOT NULL AND c.image_url <> ''
)
SELECT a.card_key, a.name, a.set_id, a.set_name, a.release_date, a.local_id, a.variant,
       a.rarity, a.illustrator, a.supertype, a.subtypes, a.image_url, a.image_url_large,
       -- The nightly job's numbers, so a rail can show a real 90-print change and its
       -- print count without reading 9M bars. NULL until that card has a signal row.
       cs.change_90, cs.prints_90,
       -- The stored 90-day forecast direction, where one is published for this card.
       cf.direction AS forecast_direction,
       cf.probability_rise AS forecast_probability_rise,
       cf.asof AS forecast_asof
  FROM art a
  LEFT JOIN card_signal cs ON cs.card_key = a.card_key
  LEFT JOIN card_forecast cf ON cf.card_key = a.card_key
 WHERE a.rn = 3
 ORDER BY a.release_date DESC, a.set_id
 LIMIT ?
"""


# The headline price: what one mapped printing last traded at, and how far that has
# moved over 30 bars. It is computed in one place so the card page and the discovery
# rails cannot quote two different prices for the same card.
HEADLINE = """
WITH mapped AS (
  SELECT c.card_key, c.variant, mp.product_id, mp.printing, mp.mapping_method,
         mp.mapping_confidence, mp.last_seen_at
    FROM card c
    JOIN market_product mp ON mp.card_key = c.card_key
   WHERE c.card_key IN ({keys}) AND mp.mapping_status <> 'unmapped'
),
summary AS (
  -- Two index seeks per product — its last USD bar and the thirtieth before it —
  -- instead of ranking every bar. The window now holds a year of bars per printing,
  -- so the ranking version cost ~550 ms for 140 cards; the plan here is a seek each.
  SELECT m.card_key, m.product_id,
         (SELECT MIN(b.bar_date) FROM daily_bar b
           WHERE b.product_id = m.product_id AND b.currency = 'USD') AS first_date,
         (SELECT b.agg_market FROM daily_bar b
           WHERE b.product_id = m.product_id AND b.currency = 'USD'
             AND b.agg_market IS NOT NULL
           ORDER BY b.bar_date DESC LIMIT 1) AS last_value,
         (SELECT b.bar_date FROM daily_bar b
           WHERE b.product_id = m.product_id AND b.currency = 'USD'
             AND b.agg_market IS NOT NULL
           ORDER BY b.bar_date DESC LIMIT 1) AS last_date,
         (SELECT b.agg_market FROM daily_bar b
           WHERE b.product_id = m.product_id AND b.currency = 'USD'
             AND b.agg_market IS NOT NULL
           ORDER BY b.bar_date DESC LIMIT 1 OFFSET 30) AS prior_value
    FROM mapped m
),
picked AS (
  SELECT s.card_key, s.product_id,
         ROW_NUMBER() OVER (
           PARTITION BY s.card_key
           ORDER BY CASE
                      WHEN lower(replace(m.printing, ' ', '-'))
                           = lower(replace(m.variant, '_', '-')) THEN 0 ELSE 1
                    END,
                    CASE WHEN m.mapping_method LIKE '%override%' THEN 1 ELSE 0 END,
                    m.mapping_confidence DESC,
                    s.first_date,
                    m.last_seen_at DESC
         ) AS rn
    FROM summary s
    JOIN mapped m ON m.card_key = s.card_key AND m.product_id = s.product_id
   WHERE s.last_value IS NOT NULL
)
SELECT s.card_key,
       s.product_id AS headline_product_id,
       s.last_value AS observed_price,
       -- The window is filtered to USD bars above, so the currency is known, not read.
       'USD' AS observed_currency,
       s.last_date AS observed_date,
       ROUND((s.last_value / s.prior_value - 1) * 100, 1) AS observed_change30
  FROM summary s
  JOIN picked p ON p.card_key = s.card_key AND p.product_id = s.product_id
 WHERE p.rn = 1
"""

NO_HEADLINE: dict[str, Any] = {
    "headline_product_id": None,
    "observed_price": None,
    "observed_currency": None,
    "observed_date": None,
    "observed_change30": None,
    "observed_measure": None,
}

# The same question asked of Cardmarket, which quotes EUR. It is a fallback, never a
# substitute: a card with a USD price keeps it, and a EUR price is shown in euros
# rather than converted, because converting would mix two markets into one number.
# `observed_change30` is NULL on purpose: Cardmarket history is short, and a change
# needs 31 bars of its own currency.
#
# Cardmarket publishes an average (`avg`, stored as `aggregate_market`) and a trend
# (`trend`). 4,012 of its 22,275 mapped Pokémon products have a trend and never an
# average, so a trend is the only price that source publishes for those. An average is
# always preferred; the trend is used only when the row's own price basis has none, and
# `observed_measure` says which field the number came from so no page can call a trend
# an average.
#
# One Cardmarket product carries two sets of columns: the plain ones and the `-holo`
# ones, stored by the adapter as two price-basis rows (`printing` NULL and `holofoil`).
# A card row is read only from the columns of its own version. A holofoil row must not
# quote the plain print's price, and a plain row must not quote the holo one: those are
# different printings of the card and their prices differ. Reverse holofoil has no
# column of its own in this file, so it has no Cardmarket price at all. The exception is
# a card with no plain row: it sells as one print, and the plain columns are its price.
EUR_BASIS = """(
    (c.variant IN ('normal', 'first_edition_normal') AND mp.printing IS NULL)
    OR (c.variant IN ('holofoil', 'first_edition_holofoil')
        AND (mp.printing = 'holofoil'
             OR (mp.printing IS NULL AND NOT EXISTS (
                   SELECT 1 FROM card plain
                    WHERE plain.lang = c.lang AND plain.set_id = c.set_id
                      AND plain.local_id = c.local_id
                      AND plain.variant IN ('normal', 'first_edition_normal')))))
    OR (c.variant NOT IN ('normal', 'first_edition_normal', 'holofoil',
                          'first_edition_holofoil', 'reverse_holofoil')
        AND mp.printing IS NULL)
)"""

EUR_HEADLINE = f"""
WITH mapped AS (
  SELECT c.card_key, c.variant, mp.product_id, mp.printing, mp.mapping_method,
         mp.mapping_confidence, mp.last_seen_at
    FROM card c
    JOIN market_product mp ON mp.card_key = c.card_key
   WHERE c.card_key IN ({{keys}}) AND mp.mapping_status <> 'unmapped'
     AND mp.source_id = 'cardmarket_files'
     AND {EUR_BASIS}
),
summary AS (
  SELECT m.card_key, m.product_id,
         (SELECT b.agg_market FROM daily_bar b
           WHERE b.product_id = m.product_id AND b.currency = 'EUR'
             AND b.agg_market IS NOT NULL
           ORDER BY b.bar_date DESC LIMIT 1) AS avg_value,
         (SELECT b.bar_date FROM daily_bar b
           WHERE b.product_id = m.product_id AND b.currency = 'EUR'
             AND b.agg_market IS NOT NULL
           ORDER BY b.bar_date DESC LIMIT 1) AS avg_date,
         (SELECT b.agg_trend FROM daily_bar b
           WHERE b.product_id = m.product_id AND b.currency = 'EUR'
             AND b.agg_trend IS NOT NULL
           ORDER BY b.bar_date DESC LIMIT 1) AS trend_value,
         (SELECT b.bar_date FROM daily_bar b
           WHERE b.product_id = m.product_id AND b.currency = 'EUR'
             AND b.agg_trend IS NOT NULL
           ORDER BY b.bar_date DESC LIMIT 1) AS trend_date
    FROM mapped m
),
picked AS (
  SELECT s.card_key, s.product_id,
         COALESCE(s.avg_value, s.trend_value) AS last_value,
         COALESCE(s.avg_date, s.trend_date) AS last_date,
         CASE WHEN s.avg_value IS NOT NULL THEN 'average' ELSE 'trend' END AS measure,
         ROW_NUMBER() OVER (
           PARTITION BY s.card_key
           -- The row's own basis first (it matters only for a card with no plain
           -- row, where both bases are eligible), then the average over the trend.
           ORDER BY CASE
                      WHEN lower(replace(m.printing, ' ', '-'))
                           = lower(replace(m.variant, '_', '-')) THEN 0 ELSE 1
                    END,
                    CASE WHEN s.avg_value IS NOT NULL THEN 0 ELSE 1 END,
                    m.mapping_confidence DESC,
                    COALESCE(s.avg_date, s.trend_date) DESC,
                    m.last_seen_at DESC
         ) AS rn
    FROM summary s
    JOIN mapped m ON m.card_key = s.card_key AND m.product_id = s.product_id
   WHERE s.avg_value IS NOT NULL OR s.trend_value IS NOT NULL
)
SELECT p.card_key,
       p.product_id AS headline_product_id,
       p.last_value AS observed_price,
       'EUR' AS observed_currency,
       p.last_date AS observed_date,
       NULL AS observed_change30,
       p.measure AS observed_measure
  FROM picked p
 WHERE p.rn = 1
"""


def _headline_query(
    conn: sqlite3.Connection, keys: list[str], sql: str
) -> dict[str, dict[str, Any]]:
    """Run one headline query in chunks of 400 keys and key the rows by card."""
    found: dict[str, dict[str, Any]] = {}
    for start in range(0, len(keys), 400):
        chunk = keys[start : start + 400]
        for row in conn.execute(sql.replace("{keys}", ", ".join("?" * len(chunk))), chunk):
            found[row["card_key"]] = {
                "headline_product_id": row["headline_product_id"],
                "observed_price": row["observed_price"],
                "observed_currency": row["observed_currency"],
                "observed_date": row["observed_date"],
                "observed_change30": row["observed_change30"],
                # TCGplayer's headline is its aggregate market value; Cardmarket's is
                # its average, or its trend where that is the only field it publishes.
                "observed_measure": (
                    row["observed_measure"]
                    if "observed_measure" in row.keys()
                    else "market"
                ),
            }
    return found


# A 1st edition printing sells for more than the unlimited printing of the same card.
# When the marketplace price of the 1st edition is the lower of the two, that number is
# not the 1st edition's: Base Set Charizard's 1st edition row carries $350 while its
# unlimited copy carries $961, and PriceCharting's ungraded value for the 1st edition
# printing is $4,500. So the marketplace number is refused, and where the guide publishes
# an ungraded value for this printing (migration 025) that value is the raw price instead.
# With no guide value the card has no raw price at all, and the refusal names both numbers.
FIRST_EDITION_INVERTED = """
           EXISTS (
           SELECT 1 FROM card sibling
             JOIN card_signal sibling_signal ON sibling_signal.card_key = sibling.card_key
            WHERE sibling.set_id = c.set_id AND sibling.lang = c.lang
              AND sibling.local_id = c.local_id
              AND sibling.variant = replace(c.variant, 'first_edition_', '')
              AND c.variant LIKE 'first_edition_%'
              AND sibling_signal.price > cs.price)
"""

# The raw price and the day it was observed, as the list quotes them. A 1st edition whose
# marketplace price is inverted is priced at the guide's ungraded value, which carries its
# own read date. `g` is the LEFT JOIN on `guide_ungraded` the caller must add.
# The COALESCE keeps the expression usable when the printing rule is switched off for a
# count: an inverted card with no guide value then reads as the marketplace price it has,
# which is what the "without this rule" measure is counting.
RAW_PRICE = "COALESCE(CASE WHEN {inverted} THEN g.value ELSE cs.price END, cs.price)"
RAW_ON = "COALESCE(CASE WHEN {inverted} THEN g.observed_on ELSE cs.asof END, cs.asof)"

# A list keeps an inverted card only when a guide value can price it; a card with no usable
# raw price is out of a ranking of two numbers, not ranked at zero.
FIRST_EDITION_NEEDS_GUIDE = " AND (NOT {inverted} OR g.value IS NOT NULL)"
FIRST_EDITION_BELOW_UNLIMITED = f" AND NOT {FIRST_EDITION_INVERTED}"


def first_edition_refusals(
    conn: sqlite3.Connection, card_keys: list[str]
) -> dict[str, str]:
    """Why each 1st edition card's raw price is refused, when its sibling is costlier.

    The card's own unlimited printing is the comparison: it is the same card, same set,
    same number, without the 1st edition stamp, so its price cannot be above the stamped
    card's. An inverted pair means the marketplace price belongs to the other printing,
    and no page may quote it as this card's.
    """
    keys = [key for key in dict.fromkeys(card_keys) if key]
    if not keys:
        return {}
    marks = ",".join("?" * len(keys))
    rows = conn.execute(
        f"""SELECT c.card_key, cs.price AS own_price, cs.asof AS own_on,
                   bs.price AS other_price, bs.asof AS other_on
              FROM card c
              JOIN card_signal cs ON cs.card_key = c.card_key
              JOIN card b ON b.set_id = c.set_id AND b.lang = c.lang
                        AND b.local_id = c.local_id
                        AND b.variant = replace(c.variant, 'first_edition_', '')
              JOIN card_signal bs ON bs.card_key = b.card_key
             WHERE c.card_key IN ({marks}) AND c.variant LIKE 'first_edition_%'
               AND bs.price > cs.price""",
        keys,
    ).fetchall()
    out: dict[str, str] = {}
    for row in rows:
        out[str(row["card_key"])] = (
            f"the 1st edition price (${float(row['own_price']):,.2f} on {row['own_on']}) is "
            f"below the price of the same card's unlimited printing "
            f"(${float(row['other_price']):,.2f} on {row['other_on']}); a 1st edition card "
            f"costs more than its unlimited printing, so this number belongs to another "
            f"printing and is not used as this card's raw price"
        )
    return out


def guide_ungraded_for(
    conn: sqlite3.Connection, card_keys: list[str]
) -> dict[str, dict[str, Any]]:
    """PriceCharting's ungraded value for each card's own printing, where one was read.

    A row carries the value, the day the set page was read, the page itself and the row's
    own title (`Charizard [1st Edition] #4`), so a reader can see which printing the value
    describes. It is a guide value, never a sale, and the pages say so.
    """
    keys = [key for key in dict.fromkeys(card_keys) if key]
    if not keys:
        return {}
    marks = ",".join("?" * len(keys))
    return {
        str(row["card_key"]): {
            "kind": "guide_ungraded",
            "value": round(float(row["value"]), 2),
            "currency": row["currency"],
            "label": row["label"],
            "observed_on": row["observed_on"],
            "source_id": row["source_id"],
            "source_url": row["source_url"],
        }
        for row in conn.execute(
            f"SELECT * FROM guide_ungraded WHERE card_key IN ({marks})", keys
        )
    }


def first_edition_guides(
    conn: sqlite3.Connection, refusals: dict[str, str]
) -> dict[str, dict[str, Any]]:
    """The refused 1st edition cards that a guide value can price, with that value.

    Only a refused card is offered one: a marketplace price that agrees with its printing
    stays the price, and the guide is not a second opinion on it.
    """
    guides = guide_ungraded_for(conn, list(refusals))
    return {key: guide for key, guide in guides.items() if key in refusals}


def raw_note_for(guide: dict[str, Any]) -> str:
    """Why this printing is priced from the guide, in one sentence with both numbers."""
    return (
        f"the marketplace price for this printing is below the price of the same card's "
        f"unlimited printing, so the raw price is PriceCharting's ungraded value for this "
        f"printing (${float(guide['value']):,.2f}, read {guide['observed_on']})"
    )


def guide_only_note(guide: dict[str, Any]) -> str:
    """Why a card with no marketplace price is priced from the guide, in one sentence."""
    return (
        f"no marketplace price is stored for this printing, so the price is "
        f"PriceCharting's ungraded value for it (${float(guide['value']):,.2f}, "
        f"read {guide['observed_on']})"
    )


def _apply_guides(rows: list[dict[str, Any]], guides: dict[str, dict[str, Any]]) -> None:
    """Price each guided card from the guide, in place, on any list of rows.

    One function for every list — search, catalogue, showcase, the card page — so one card
    cannot show a marketplace price in a list and a guide price on its own page. The
    marketplace number is kept beside the guide value under `marketplace_price`, so the
    list can still say what the other printing carried.
    """
    for row in rows:
        guide = guides.get(str(row.get("card_key")))
        if not guide:
            continue
        row["marketplace_price"] = row.get("observed_price")
        row["marketplace_date"] = row.get("observed_date")
        row["observed_price"] = guide["value"]
        row["observed_currency"] = guide["currency"]
        row["observed_date"] = guide["observed_on"]
        # The guide value has no print series, so it has no 30-print change.
        row["observed_change30"] = None
        row["observed_measure"] = "guide"
        row["observed_source"] = guide["source_id"]
        row["observed_url"] = guide["source_url"]
        row["raw_guide"] = guide


def guides_for(conn: sqlite3.Connection, card_keys: list[str]) -> dict[str, dict[str, Any]]:
    """The guide prices that stand in for a refused marketplace price, for these cards."""
    return first_edition_guides(conn, first_edition_refusals(conn, card_keys))


def headline_prices(
    conn: sqlite3.Connection, card_keys: list[str]
) -> dict[str, dict[str, Any]]:
    """The observed price of each card's own printing, where a mapped one exists.

    `observed_price` is the last aggregate market value in the card's own printing,
    taken from the same `daily_bar` rows the price chart draws, so a card's headline
    price and the end of its chart are the same number. `observed_change30` compares
        that bar with the one 30 bars earlier — the same definition the page uses for
    "30 prints".

    A card with no USD price falls back to its Cardmarket price, which is quoted in
    EUR and labelled as such. It is never converted and never mixed into a USD total,
    band or change. Cards with no price in either currency are absent from the result,
    not zero: the caller renders "no price observed" and draws no chart.
    """
    keys = [key for key in dict.fromkeys(card_keys) if key]
    found = _headline_query(conn, keys, HEADLINE)
    without_usd = [key for key in keys if key not in found]
    if without_usd:
        found.update(_headline_query(conn, without_usd, EUR_HEADLINE))
    # A 1st edition printing whose marketplace price belongs to the other printing is
    # priced from the guide everywhere: the card page, a search result, a catalogue row.
    # A card with neither a marketplace price nor a guide value stays absent, so a caller
    # that reads "no entry" as "no price" keeps reading it that way.
    guides = guides_for(conn, keys)
    result: dict[str, dict[str, Any]] = {}
    for key in keys:
        row = found.get(key)
        if row is None:
            if key not in guides:
                continue
            row = dict(NO_HEADLINE)
        else:
            row = dict(row)
        row["card_key"] = key
        _apply_guides([row], guides)
        result[str(key)] = {k: v for k, v in row.items() if k != "card_key"}
    # A card with no marketplace price in either currency may still have PriceCharting's
    # ungraded value for its own printing. That value has a page and a read date, so it
    # becomes the headline price, marked `guide` like a refused 1st edition's. A card that
    # does have a marketplace price keeps it: the guide is not a second opinion on it.
    missing = [key for key in keys if str(key) not in result]
    if missing:
        marks = ", ".join("?" * len(missing))
        has_price = {
            row[0]
            for row in conn.execute(
                f"SELECT card_key FROM card_signal WHERE card_key IN ({marks})", missing
            )
        }
        for key, guide in guide_ungraded_for(
            conn, [key for key in missing if key not in has_price]
        ).items():
            row = dict(NO_HEADLINE)
            row["card_key"] = key
            _apply_guides([row], {key: guide})
            result[str(key)] = {k: v for k, v in row.items() if k != "card_key"}
    return result


# The whole catalogue, not a selection: one row per card in the database. No artwork
# filter — 1,699 cards have no image in TCGdex and they are still cards, so they are
# listed with an empty frame rather than dropped from a list that claims to be all.
# Paged in SQL so the page can list everything without shipping 32k rows to a browser. Price, changes and prints all come from `card_signal`, which
# the nightly job derives from the same daily bars the card page draws — so a card
# costs the same in the list as on its own page.
CATALOGUE_WHERE = """
    FROM card c
    LEFT JOIN card_set s ON s.set_id = c.set_id AND s.lang = c.lang
    LEFT JOIN card_signal cs ON cs.card_key = c.card_key
    -- PriceCharting's ungraded value for this card's own printing, where one was read.
    -- A card with no marketplace price in either currency is priced from it.
    LEFT JOIN guide_ungraded g ON g.card_key = c.card_key
    -- The stored 90-day direction, where the model published one for this card.
    LEFT JOIN card_forecast cf ON cf.card_key = c.card_key
   WHERE c.lang = 'en'
"""

CATALOGUE_SELECT = """
SELECT c.card_key, c.name, c.set_id, s.name AS set_name, s.release_date,
       c.local_id, s.printed_total, c.variant, c.rarity, c.illustrator, c.supertype, c.subtypes,
       c.image_url, c.image_url_large,
       cs.price   AS observed_price,
       -- card_signal is built from USD bars only. A row without one may still have an
       -- observed EUR price, which `catalogue_page` fills from `headline_prices`, so
       -- the currency is read from the price instead of being assumed.
       CASE WHEN cs.card_key IS NOT NULL THEN 'USD' END AS observed_currency,
       cs.asof    AS observed_date,
       cs.change_30 AS observed_change30,
       cs.change_90, cs.prints_90,
       g.value AS guide_value,
       -- The stored 90-day forecast: a direction only when the model passed its gate.
       cf.direction AS forecast_direction,
       cf.probability_rise AS forecast_probability_rise,
       cf.asof AS forecast_asof,
       -- The catalogue list can mark a card as owned without leaving the list.
       EXISTS (SELECT 1 FROM holding h WHERE h.card_key = c.card_key) AS owned
"""

# A Cardmarket price is EUR and a TCGplayer price is USD, so the two are counted
# apart even though both are shown: adding euros to dollars would be a number that is
# neither currency. `EUR_PRICE`
# is what the card page can show (an average, or a trend where Cardmarket publishes
# no average); `EUR_AVG` is the narrower one, so the trend-only cards are counted
# separately instead of being folded in with the averages. Both use `EUR_BASIS`, the
# same rule `EUR_HEADLINE` reads, so a card counted here is a card that shows the price:
# a count of one rule with a page of another is how "priced" and "no price" end up
# disagreeing.
def _eur_exists(measure: str | None) -> str:
    condition = "AND b.agg_market IS NOT NULL" if measure == "average" else "AND (b.agg_market IS NOT NULL OR b.agg_trend IS NOT NULL)"
    return f"""EXISTS (
    SELECT 1 FROM market_product mp
      JOIN daily_bar b ON b.product_id = mp.product_id
     WHERE mp.card_key = c.card_key AND mp.source_id = 'cardmarket_files'
       AND mp.mapping_status <> 'unmapped'
       AND {EUR_BASIS}
       AND b.currency = 'EUR' {condition}
  )"""


EUR_PRICE_EXISTS = _eur_exists(None)
EUR_AVG_EXISTS = _eur_exists("average")

CATALOGUE_FILTERS: dict[str, str] = {
    "all": "",
    "priced": " AND cs.card_key IS NOT NULL",
    "priced_eur": f" AND cs.card_key IS NULL AND {EUR_PRICE_EXISTS}",
    "priced_eur_trend": f" AND cs.card_key IS NULL AND {EUR_PRICE_EXISTS} AND NOT {EUR_AVG_EXISTS}",
    # No marketplace price in either currency, but PriceCharting's ungraded value for the
    # card's own printing was read, so the card shows that value and says it is a guide.
    "priced_guide": f" AND cs.card_key IS NULL AND NOT {EUR_PRICE_EXISTS} AND g.card_key IS NOT NULL",
    # No price at all: not USD (card_signal), not EUR average, not EUR trend, not a guide.
    "unpriced": f" AND cs.card_key IS NULL AND NOT {EUR_PRICE_EXISTS} AND g.card_key IS NULL",
    "up": " AND cs.change_90 > 5",
    "down": " AND cs.change_90 < -5",
}

# Price bands count the price each row shows: its TCGplayer price in USD, or PriceCharting's
# guide value where that is the price the row shows (a 1st edition whose marketplace price
# is refused, or a card with no marketplace price in either currency). A card that shows a
# EUR price stays out: euros are not added to dollars. A card with no price is out too,
# rather than sorted into "under $10" because null is small.
BAND_EDGES: tuple[tuple[str, str], ...] = (
    ("under10", "< 10"),
    ("under25", "< 25"),
    ("under50", "< 50"),
    ("under100", "< 100"),
    ("over100", ">= 100"),
)
BAND_FILTERS = frozenset(name for name, _ in BAND_EDGES)


def inverted_guide_keys(conn: sqlite3.Connection) -> list[str]:
    """The 1st edition cards whose marketplace price is refused, so the guide prices them.

    Read once per request and passed to the band clauses as parameters. The same
    condition written as an EXISTS per row made the count about four times slower over
    the 32,000-card catalogue.
    """
    return [
        str(row[0])
        for row in conn.execute(
            "SELECT c.card_key FROM card c JOIN card_signal cs ON cs.card_key = c.card_key"
            f" WHERE {FIRST_EDITION_INVERTED}"
        )
    ]


def _shown_price_sql(inverted: list[str]) -> str:
    """The price a catalogue row shows, in SQL, for the price bands.

    NULL where the row shows no USD figure: a card priced only by Cardmarket, or a card
    with no price at all. The guide value comes from `g`, the guide join every catalogue
    query already carries, so the count is still one scan of the catalogue.
    """
    refused = f"c.card_key IN ({', '.join('?' for _ in inverted)})" if inverted else "0"
    return (
        "CASE WHEN cs.price IS NULL THEN "
        f"CASE WHEN NOT ({EUR_PRICE_EXISTS}) THEN g.value END "
        f"ELSE CASE WHEN {refused} THEN COALESCE(g.value, cs.price) ELSE cs.price END END"
    )


def catalogue_filters(inverted: list[str]) -> dict[str, str]:
    """Every catalogue filter's SQL clause, with the price bands over the price shown."""
    shown = _shown_price_sql(inverted)
    return {
        **CATALOGUE_FILTERS,
        **{name: f" AND ({shown}) {op}" for name, op in BAND_EDGES},
    }

CATALOGUE_ORDERS: dict[str, str] = {
    "change": "ORDER BY cs.change_90 DESC NULLS LAST, c.card_key",
    "price": "ORDER BY cs.price DESC NULLS LAST, c.card_key",
    "guide": "ORDER BY g.value DESC NULLS LAST, c.card_key",
    "newest": "ORDER BY s.release_date DESC NULLS LAST, c.set_id, c.local_id",
    "name": "ORDER BY c.name, c.card_key",
}

# The EUR sort is not an SQL ORDER BY: the number it sorts on is the Cardmarket headline
# that `_headline_query` picks (average before trend, best printing first), and SQL has
# no copy of that rule. `catalogue_page` orders those rows in Python on the value the
# row shows, so the list and its sort cannot quote two different prices.
EUR_ORDER = "eur"

# A change figure comes from USD bars, so these two filters have none. Asking for
# "90-print change" there would tie every one of the 538 rows on an em dash; the filter
# is ordered by the EUR price it does show instead.
EUR_FILTERS = frozenset({"priced_eur", "priced_eur_trend"})

# A guide-only card has no USD change and no USD price, so its default sort is the guide
# value it shows. Sorting it on `cs.change_90` would tie every row on an em dash.
GUIDE_FILTERS = frozenset({"priced_guide"})


# One scan answers every filter's size. The conditions are derived from
# CATALOGUE_FILTERS, so a filter cannot mean one thing to the count and another to the
# list it heads — there is one place to write it and no second place to forget.
def _condition(clause: str) -> str:
    return clause.removeprefix(" AND ") or "1 = 1"


def catalogue_counts_sql(inverted: list[str]) -> tuple[str, list[str]]:
    """The count query and its parameters: one scan answers every filter's size."""
    filters = catalogue_filters(inverted)
    sql = (
        "SELECT COUNT(*) AS c_all, "
        + ", ".join(
            f"SUM(CASE WHEN {_condition(clause)} THEN 1 ELSE 0 END) AS c_{name}"
            for name, clause in filters.items()
            if name != "all"
        )
        + f" {CATALOGUE_WHERE}"
    )
    # Each band clause carries the refused 1st edition keys once, in the same order.
    return sql, list(inverted) * len(BAND_EDGES)


def catalogue_summary(conn: sqlite3.Connection) -> dict[str, int]:
    """How many cards fall behind each filter, keyed by filter name."""
    inverted = inverted_guide_keys(conn)
    sql, params = catalogue_counts_sql(inverted)
    row = conn.execute(sql, params).fetchone()
    return {
        name: int(row["c_all" if name == "all" else f"c_{name}"] or 0)
        for name in catalogue_filters(inverted)
    }


def catalogue_page(
    conn: sqlite3.Connection,
    offset: int = 0,
    limit: int = 60,
    filter: str = "all",
    order: str = "change",
) -> dict[str, Any]:
    """The whole catalogue, one page at a time: counts, the requested window, and the
    names that were actually applied (an unknown filter or sort falls back, and the
    caller can see which one ran)."""
    inverted = inverted_guide_keys(conn)
    filters = catalogue_filters(inverted)
    filter = filter if filter in filters else "all"
    order = order if order in CATALOGUE_ORDERS or order == EUR_ORDER else "change"
    # The EUR-only filters have no USD change to sort on, so their default sort is the
    # EUR price and the payload names the sort that actually ran. Their Price sort uses
    # the EUR price too: a sort on the missing USD price would leave all 538 rows in
    # card-key order while the header claimed they were sorted by price.
    if filter in EUR_FILTERS and order in ("change", "price"):
        order = EUR_ORDER
    if filter in GUIDE_FILTERS and order in ("change", "price"):
        order = "guide"
    counts = catalogue_summary(conn)
    rows: list[dict[str, Any]] = []
    eur: dict[str, dict[str, Any]] = {}
    if limit > 0:
        where = CATALOGUE_WHERE + filters[filter]
        # A band clause takes the refused 1st edition keys as parameters, in the order
        # `_shown_price_sql` wrote its placeholders.
        band_params = tuple(inverted) if filter in BAND_FILTERS else ()
        if order == EUR_ORDER:
            keys = [
                row["card_key"]
                for row in conn.execute(f"SELECT c.card_key {where}", band_params)
            ]
            eur = _headline_query(conn, keys, EUR_HEADLINE)
            # A card with no Cardmarket price cannot be ordered by one it does not show;
            # it keeps its place at the end, so the page still lists every card.
            keys.sort(
                key=lambda key: (
                    key not in eur,
                    -float(eur[key]["observed_price"]) if key in eur else 0.0,
                    key,
                )
            )
            window = keys[offset : offset + limit]
            if window:
                marks = ", ".join("?" * len(window))
                sql = f"{CATALOGUE_SELECT} {where} AND c.card_key IN ({marks})"
                found = {
                    row["card_key"]: row
                    for row in (dict(record) for record in conn.execute(sql, window))
                }
                rows = [found[key] for key in window if key in found]
        else:
            sql = f"{CATALOGUE_SELECT} {where} {CATALOGUE_ORDERS[order]} LIMIT ? OFFSET ?"
            rows = [dict(row) for row in conn.execute(sql, (*band_params, limit, offset))]
        # A row's USD price comes from card_signal. A row without one may still have an
        # observed EUR price; it keeps its own currency and gets no change figure.
        missing = [row["card_key"] for row in rows if row["observed_price"] is None]
        if missing and not eur:
            eur = _headline_query(conn, missing, EUR_HEADLINE)
        for row in rows:
            if row["observed_price"] is None and row["card_key"] in eur:
                row.update(eur[row["card_key"]])
        # A 1st edition priced from the guide shows that price here too, not the
        # marketplace number of the other printing.
        _apply_guides(rows, guides_for(conn, [row["card_key"] for row in rows]))
        # A card with no marketplace price in either currency is priced from the guide
        # value for its own printing, marked `guide` on the row.
        unpriced = [row["card_key"] for row in rows if row["observed_price"] is None]
        if unpriced:
            _apply_guides(rows, guide_ungraded_for(conn, unpriced))

    # `counts` holds every size, including "all" and "priced". Repeating two of them as
    # top-level keys gave the same number two names, which is how they drift apart.
    return {
        "total": counts[filter],
        "counts": counts,
        "offset": offset,
        "limit": limit,
        "filter": filter,
        "order": order,
        "returned": len(rows),
        "results": rows,
    }


def showcase_cards(conn: sqlite3.Connection, limit: int = 120) -> list[dict[str, Any]]:
    """Artwork-bearing cards spread across sets, for the discovery surfaces.

    One card per set (the third from the set's top end, where the illustration
    rares and secret rares sit), newest sets first. This is a *selection*, not a
    ranking: it exists so a page can show variety instead of 48 cards from the
    same set.

    Each card carries its observed price and its `card_signal` change where the
    catalogue has them, and null where it does not; the rails read those rather than
    inventing a number, so a card costs the same on the home page and on its own page.
    """
    rows = [dict(row) for row in conn.execute(SHOWCASE, (limit,))]
    prices = headline_prices(conn, [row["card_key"] for row in rows])
    for row in rows:
        row.update(prices.get(row["card_key"], NO_HEADLINE))
    return rows


# ── top movers ───────────────────────────────────────────────────────────────

# A top mover must be tradeable and current, and its start and end market values
# must agree with the card's own low and trend. Without that last check a broken
# aggregate value (for example $12.54 beside a $700 low) becomes a +12,000% move.
MOVER_ENDPOINT_FACTOR = 2.0
MOVER_CANDIDATE_LIMIT = 300

MOVER_CANDIDATES = """
SELECT c.card_key, c.name, c.set_id, s.name AS set_name, s.release_date,
       c.local_id, c.variant, c.rarity, c.illustrator, c.supertype, c.subtypes,
       c.image_url, c.image_url_large,
       cs.product_id, cs.price AS observed_price, 'USD' AS observed_currency,
       cs.asof AS observed_date, cs.change_30 AS observed_change30,
       cs.change_90, cs.prints_90,
       cf.direction AS forecast_direction,
       cf.probability_rise AS forecast_probability_rise,
       cf.asof AS forecast_asof
  FROM card c
  JOIN card_signal cs ON cs.card_key = c.card_key
  LEFT JOIN card_set s ON s.set_id = c.set_id AND s.lang = c.lang
  LEFT JOIN card_forecast cf ON cf.card_key = c.card_key
 WHERE c.lang = 'en'
   AND cs.change_90 IS NOT NULL
   AND cs.price IS NOT NULL AND cs.price >= ?
   AND cs.prints_90 >= ?
   AND cs.asof >= (SELECT date(MAX(asof), ?) FROM card_signal)
 ORDER BY cs.change_90 DESC, c.card_key
 LIMIT ?
"""


def _mover_endpoint_ok(market: Any, low: Any, trend: Any) -> bool:
    """A market value is usable when it is positive and not far from its own low/trend."""
    if market is None or float(market) <= 0:
        return False
    value = float(market)
    for other in (low, trend):
        if other is None or float(other) <= 0:
            continue
        reference = float(other)
        if value < reference / MOVER_ENDPOINT_FACTOR or value > reference * MOVER_ENDPOINT_FACTOR:
            return False
    return True


def _mover_curve_is_clean(conn: sqlite3.Connection, product_id: str) -> bool:
    """True when the 90-print change rests on two clean observation points."""
    rows = conn.execute(
        """SELECT agg_market, agg_low, agg_trend
             FROM daily_bar
            WHERE product_id = ? AND currency = 'USD'
              AND agg_market IS NOT NULL AND is_interpolated = 0
            ORDER BY bar_date DESC LIMIT 91""",
        (product_id,),
    ).fetchall()
    if len(rows) < 91:
        return False
    # rows[0] is the latest print, rows[-1] is 90 prints before it.
    return all(
        _mover_endpoint_ok(bar["agg_market"], bar["agg_low"], bar["agg_trend"])
        for bar in (rows[0], rows[-1])
    )


def top_movers(conn: sqlite3.Connection, limit: int = 3) -> dict[str, Any]:
    """The biggest clean 90-print gains across the whole catalogue, with their rule.

    A candidate needs a USD price of at least $5, at least 10 prints in 90 days and
    an observation no older than 14 days (the same floor the buy screen uses). Both
    the 90-prints-back value and the latest value must also sit within 2× of that
    day's low and trend, so a broken aggregate is skipped instead of becoming the
    top mover. Values are read from `card_signal`, the same row the card page and
    catalogue sort use.
    """
    cap = max(limit * 100, MOVER_CANDIDATE_LIMIT)
    candidates = conn.execute(
        MOVER_CANDIDATES,
        (BUY_MIN_PRICE, BUY_MIN_PRINTS, f"-{BUY_MAX_STALENESS} day", cap),
    ).fetchall()
    results: list[dict[str, Any]] = []
    for row in candidates:
        if not _mover_curve_is_clean(conn, str(row["product_id"])):
            continue
        results.append(dict(row))
        if len(results) >= limit:
            break
    rule = {
        "min_price": BUY_MIN_PRICE,
        "min_prints_90": BUY_MIN_PRINTS,
        "max_staleness_days": BUY_MAX_STALENESS,
        "endpoint_factor": MOVER_ENDPOINT_FACTOR,
        "text": (
            f"Rule: USD price ${BUY_MIN_PRICE:g} or more, {BUY_MIN_PRINTS} or more prints in 90 days, "
            f"seen in the last {BUY_MAX_STALENESS} days. Start and latest market values must "
            f"each be between half and double that day's low and trend."
        ),
    }
    return {"returned": len(results), "results": results, "rule": rule}


def count_cards(conn: sqlite3.Connection, query: str) -> int:
    """Every card that matches `query`, not just the page `search_cards` returns."""
    pattern = _pattern(query)
    if pattern is None:
        return 0
    row = conn.execute(
        "SELECT COUNT(*) FROM card c "
        "LEFT JOIN card_set s ON s.set_id = c.set_id AND s.lang = c.lang "
        f"WHERE {MATCH}",
        (pattern,),
    ).fetchone()
    return int(row[0]) if row else 0


def catalogue_size(conn: sqlite3.Connection) -> dict[str, int]:
    """How much catalogue has been imported — the cheap pair, not the whole snapshot."""
    return {
        "cards": int(conn.execute("SELECT COUNT(*) FROM card").fetchone()[0]),
        "sets": int(conn.execute("SELECT COUNT(*) FROM card_set").fetchone()[0]),
    }


def catalogue_progress(conn: sqlite3.Connection) -> dict[str, int]:
    """How far the set-by-set catalogue import has got, finished sets of queued."""
    total = int(conn.execute("SELECT COUNT(*) FROM catalogue_fetch").fetchone()[0])
    imported = int(
        conn.execute("SELECT COUNT(*) FROM catalogue_fetch WHERE status = 'ok'").fetchone()[0]
    )
    return {"sets_total": total, "sets_imported": imported}


def mapping_progress(conn: sqlite3.Connection) -> dict[str, int]:
    """How many marketplace products are attached to a card yet."""
    products = int(conn.execute("SELECT COUNT(*) FROM market_product").fetchone()[0])
    mapped = int(
        conn.execute(
            "SELECT COUNT(*) FROM market_product WHERE mapping_status <> 'unmapped'"
        ).fetchone()[0]
    )
    return {"products": products, "mapped_products": mapped}


COVERAGE_MAPPING = """
SELECT mapping_status, COALESCE(mapping_method, '-') AS method, COUNT(*) AS n
  FROM market_product
 GROUP BY 1, 2
"""

# A product the mapper has not resolved although the bridge now holds its id: the
# catalogue crawl has moved ahead of the last mapping run. Counted separately so the
# report says "run the mapper" instead of reading it as a property of the data.
COVERAGE_STALE = """
SELECT COUNT(DISTINCT mp.product_id)
  FROM market_product mp
  JOIN card_external_id e
    ON e.external_id = mp.external_id
   AND e.source_id = CASE mp.source_id
                       WHEN 'cardmarket_files' THEN 'cardmarket_files'
                       ELSE 'tcgcsv_live'
                     END
 WHERE mp.mapping_status = 'unmapped'
"""

# Written out from the small table deliberately: driving from `daily_bar` made SQLite
# seek `market_product` once per bar (79 s on 4.5M rows), where this is a covering
# scan of the bar key (~10 s measured).
COVERAGE_BARS = """
SELECT COUNT(*) AS cards,
       SUM(n >= 30) AS cards_30d,
       SUM(n >= 60) AS cards_60d,
       SUM(n >= 90) AS cards_90d,
       SUM(usd > 0) AS cards_priced,
       SUM(usd >= 31) AS cards_with_change_30d,
       ROUND(AVG(n), 1) AS avg_bars
  FROM (SELECT m.card_key,
               COUNT(*) AS n,
               SUM(CASE WHEN b.currency = 'USD' AND b.agg_market IS NOT NULL
                        THEN 1 ELSE 0 END) AS usd
          FROM market_product m
          CROSS JOIN daily_bar b ON b.product_id = m.product_id
         WHERE m.card_key IS NOT NULL
         GROUP BY m.card_key)
"""


def coverage(conn: sqlite3.Connection, *, with_bars: bool = False) -> dict[str, Any]:
    """What the mapper resolved, what it did not, and how much of it carries a price.

    The mapping half is one grouped scan of `market_product` (~0.4 s on 201k rows).
    The price half reads every bar (~10 s on 4.5M), so it is opt-in: that is the
    coverage report's number, not something a page request should wait for.

    `unmapped_with_id_waiting` is the honest reading of a low mapped share — those
    products already have a bridge id and only need the mapper re-run — and the two
    halves always sum to `total`, which is what makes this a report rather than a
    sample.
    """
    by_method: dict[str, int] = {}
    by_reason: dict[str, int] = {}
    products = 0
    for row in conn.execute(COVERAGE_MAPPING):
        count = int(row["n"])
        method = str(row["method"])
        products += count
        if str(row["mapping_status"]) == "unmapped":
            by_reason[method] = by_reason.get(method, 0) + count
        else:
            by_method[method] = by_method.get(method, 0) + count

    mapped = sum(by_method.values())
    unmapped = sum(by_reason.values())
    result: dict[str, Any] = {
        **catalogue_size(conn),
        "sets_imported": catalogue_progress(conn)["sets_imported"],
        "products": {
            "total": products,
            "mapped": mapped,
            "unmapped": unmapped,
            "mapped_pct": round(100.0 * mapped / products, 1) if products else 0.0,
            "by_method": dict(sorted(by_method.items(), key=lambda item: -item[1])),
            "by_reason": dict(sorted(by_reason.items(), key=lambda item: -item[1])),
            "unmapped_with_id_waiting": int(conn.execute(COVERAGE_STALE).fetchone()[0]),
        },
        "bars": None,
    }
    if not with_bars:
        return result

    row = conn.execute(COVERAGE_BARS).fetchone()
    window = conn.execute(
        "SELECT MIN(bar_date) AS first_date, MAX(bar_date) AS last_date FROM bar_day"
    ).fetchone()
    result["bars"] = {
        "rows": int(conn.execute("SELECT COUNT(*) FROM daily_bar").fetchone()[0]),
        "first_date": window["first_date"],
        "last_date": window["last_date"],
        "cards_with_bars": int(row["cards"] or 0),
        "cards_30d": int(row["cards_30d"] or 0),
        "cards_60d": int(row["cards_60d"] or 0),
        "cards_90d": int(row["cards_90d"] or 0),
        "cards_priced": int(row["cards_priced"] or 0),
        "cards_with_change_30d": int(row["cards_with_change_30d"] or 0),
        "avg_bars": row["avg_bars"],
    }
    return result


def card_brief(conn: sqlite3.Connection, card_key: str) -> dict[str, Any] | None:
    """Just enough of a card to look it up at PSA: name, set, number, variant."""
    row = conn.execute(
        """SELECT c.card_key, c.name, c.set_id, s.name AS set_name, c.local_id, c.variant
             FROM card c
             LEFT JOIN card_set s ON s.set_id = c.set_id AND s.lang = c.lang
            WHERE c.card_key = ?""",
        (card_key,),
    ).fetchone()
    return dict(row) if row else None


def card_pop_for(conn: sqlite3.Connection, card_key: str) -> dict[str, Any] | None:
    """The observed PSA 10 rate of one card, when its population has been read.

    This is the card's own share, not its set's: the count of 10s over the count PSA
    graded for that card. None when it has not been read, so the caller can fall back to
    the set's rate and say which one it used.
    """
    row = conn.execute(
        """SELECT card_key, spec_id, ten_count, graded_total, rate, source, source_url,
                  matched_name, matched_number, read_on, spec_source
             FROM card_pop WHERE card_key = ?""",
        (card_key,),
    ).fetchone()
    return dict(row) if row else None


def card_spec_for(conn: sqlite3.Connection, card_key: str) -> dict[str, Any] | None:
    """The PSA spec the owner chose for one card, when they chose one."""
    row = conn.execute(
        "SELECT card_key, spec_id, label, chosen_at FROM card_spec WHERE card_key = ?",
        (card_key,),
    ).fetchone()
    return dict(row) if row else None


def gem_rate_for(conn: sqlite3.Connection, set_id: str | None) -> dict[str, Any] | None:
    """The observed PSA 10 rate of one set, with the counts and the source it came from.

    None when the set has no stored rate: the card page then says so instead of printing
    a share from another set or a number with no source.
    """
    if not set_id:
        return None
    row = conn.execute(
        """SELECT set_id, set_name, ten_count, graded_total, rate, source, source_url,
                  observed_on
             FROM gem_rate WHERE set_id = ?""",
        (set_id,),
    ).fetchone()
    return dict(row) if row else None


def card_variants(conn: sqlite3.Connection, card: dict[str, Any]) -> list[dict[str, Any]]:
    """Every printing of the card with the price each one shows on its own page."""
    rows = [
        dict(row)
        for row in conn.execute(
            CARD_VARIANTS, (card["set_id"], card["local_id"], card.get("lang") or "en")
        )
    ]
    if not rows:
        return []
    keys = [row["card_key"] for row in rows]
    prices = headline_prices(conn, keys)
    marks = ", ".join("?" * len(keys))
    owned = {
        row[0]
        for row in conn.execute(
            f"SELECT card_key FROM holding WHERE card_key IN ({marks})", keys
        )
    }
    for row in rows:
        row.update(NO_HEADLINE)
        row.update(prices.get(row["card_key"], {}))
        row["owned"] = row["card_key"] in owned
    return rows


def card_detail(conn: sqlite3.Connection, card_key: str) -> dict[str, Any] | None:
    """One card with its set and whatever prices are attached to it."""
    row = conn.execute(CARD, (card_key,)).fetchone()
    if row is None:
        return None
    card = {
        **dict(row),
        "prices": [dict(price) for price in conn.execute(PRICES, (card_key,))],
        **NO_HEADLINE,
    }
    card.update(headline_prices(conn, [card_key]).get(card_key, NO_HEADLINE))
    card["variants"] = card_variants(conn, card)
    card["signals"] = _signals(conn, card.get("headline_product_id"))
    card["graded"] = graded_sales(conn, card_key)
    card["quotes"] = graded_quotes(conn, card_key)
    card["quote_refusal"] = graded_quote_refusal(conn, card_key)
    refused = first_edition_refusals(conn, [card_key])
    guide = first_edition_guides(conn, refused).get(card_key)
    # The headline already carries the guide price when this printing has one, so the page
    # and every list read the same number; these fields say why that number is the guide's.
    if guide is None and card.get("observed_measure") == "guide":
        # No marketplace price in either currency: the headline is the guide value for
        # this printing, and the page says that instead of naming a marketplace number.
        guide = card.get("raw_guide")
        card["raw_note"] = guide_only_note(guide) if guide else None
    else:
        card["raw_note"] = raw_note_for(guide) if guide else None
    card["raw_guide"] = guide
    card["raw_refusal"] = None if guide else refused.get(card_key)
    card["grading"] = grading_comparison(conn, card_key)
    card["postage"] = postage_state(conn, "PSA")
    card["owned"] = bool(
        conn.execute("SELECT 1 FROM holding WHERE card_key = ?", (card_key,)).fetchone()
    )
    card["gem_rate"] = gem_rate_for(conn, card.get("set_id"))
    card["card_pop"] = card_pop_for(conn, card_key)
    card["card_spec"] = card_spec_for(conn, card_key)
    card["forecast"] = forecast_for(conn, card_key)
    signal = conn.execute(
        "SELECT change_90, prints_90 FROM card_signal WHERE card_key = ?", (card_key,)
    ).fetchone()
    card["change_90"] = signal["change_90"] if signal else None
    card["prints_90"] = signal["prints_90"] if signal else None
    return card


def grading_comparison(conn: sqlite3.Connection, card_key: str) -> dict[str, Any]:
    """The raw-versus-graded ladder for one card, with a reason for each it cannot draw.

    Three inputs, each of which must exist before a number appears: the raw headline
    price, at least one imported sale for a grade, and the fee schedule of the company
    that sold it. Postage is a fourth: a published chart cell for the return leg, or a
    number the owner set. A missing one is a refusal that names it — never a zero, a
    default fee or a grade filled in from the one beside it.
    """
    # The headline is the one raw price: it already swaps in a guide value where the
    # marketplace number belongs to another printing.
    raw = headline_prices(conn, [card_key]).get(card_key) or {}
    sales = [
        dict(row)
        for row in conn.execute(
            """SELECT grading_company, grade, price, currency, sold_on
                 FROM graded_sale WHERE card_key = ?""",
            (card_key,),
        )
    ]
    fees: dict[str, list[dict[str, Any]]] = {}
    for row in conn.execute(GRADING_FEES):
        fees.setdefault(str(row["company"]), []).append(dict(row))

    return economics.compare(
        raw_price=raw.get("observed_price"),
        raw_currency=raw.get("observed_currency"),
        sales=sales,
        fees=fees,
        quotes=graded_quotes(conn, card_key),
        postage=grading_postage.planning_rows(conn),
    )


# The catalogue-wide "what to grade" list. Every card with a PSA 10 value, a grade 9
# value and a raw price in USD is priced with the same plan the My cards page prints:
# expected profit at PSA after the sale fee, shipping, grading fee, both postage legs,
# supplies and the observed chance of a 10. Both guide values are observations of a kind:
# the raw price is a marketplace value the archive stored, the grade values are a price
# guide's valuation (or a median of stored sales where the card has them).
#
# The quote is taken at its newest read, so a re-read card does not appear twice, and the
# raw price is `card_signal.price`, the same USD number the catalogue and the card page
# quote — one card costs the same in the list as on its own page.
GRADING_RANK_WHERE = """
    FROM graded_quote q
    JOIN card c ON c.card_key = q.card_key
    LEFT JOIN card_set s ON s.set_id = c.set_id AND s.lang = c.lang
    JOIN card_signal cs ON cs.card_key = q.card_key
    LEFT JOIN guide_ungraded g ON g.card_key = q.card_key
    LEFT JOIN graded_quote nine_q ON nine_q.card_key = q.card_key
      AND nine_q.grading_company = 'GENERIC' AND nine_q.grade = 9
      AND nine_q.currency = 'USD'
      AND nine_q.observed_on = (
            SELECT MAX(older.observed_on) FROM graded_quote older
             WHERE older.card_key = q.card_key
               AND older.grading_company = 'GENERIC' AND older.grade = 9
               AND older.currency = 'USD')
   WHERE q.grading_company = 'PSA' AND q.grade = 10
     AND q.currency = 'USD'
     AND ({raw}) > 0
     AND q.observed_on = (
           SELECT MAX(newer.observed_on) FROM graded_quote newer
            WHERE newer.card_key = q.card_key AND newer.grading_company = 'PSA'
              AND newer.grade = 10)
     {suspect}
     {implausible}
     {firsted}
"""

# A guide value can be wrong at the source: PriceCharting's own page for Garchomp 97
# (Mysterious Treasures) lists a PSA 10 at $900,000 beside a grade 9 at $5,650, a ratio of
# 159. A 10 worth more than twenty times the same page's 9 is a bad value, not a market,
# so it is left out of the ranking and counted. The value stays stored: the page still
# quotes what the source published, and this rule only decides what the list calls a gap.
GRADING_SUSPECT = """
     AND NOT EXISTS (
           SELECT 1 FROM graded_quote nine
            WHERE nine.card_key = q.card_key
              AND nine.grading_company = 'GENERIC' AND nine.grade = 9
              AND nine.currency = 'USD'
              AND nine.observed_on = (
                    SELECT MAX(older.observed_on) FROM graded_quote older
                     WHERE older.card_key = q.card_key
                       AND older.grading_company = 'GENERIC' AND older.grade = 9)
              AND q.value > 20 * nine.value)
"""

# A grade 9 is a near-mint card in a slab, close to the raw card in condition, so its
# guide value cannot be a hundred times the raw price. When PriceCharting lists both
# grades far above the raw price together, the ratio between the two grades looks normal
# and the suspect rule above cannot see it: Rare Candy (Sun & Moon 129) lists $35,137 at
# PSA 10 and $29,281 at grade 9 against a $0.29 raw price. A grade 9 guide value over
# 100x the raw price is a bad value at the source, so it is left out of the ranking and
# counted. The stored values stay; the card page still quotes what the source published.
GRADING_IMPLAUSIBLE_RATIO = 100
GRADING_IMPLAUSIBLE = """
     AND NOT (nine_q.value IS NOT NULL AND nine_q.value > {ratio} * ({raw}))
"""

GRADING_RANK = """
SELECT q.card_key, q.value AS psa10, q.observed_on AS quote_on, q.source_url,
       q.source_id AS quote_source,
       nine_q.value AS grade9, nine_q.observed_on AS nine_on,
       nine_q.source_url AS nine_url, nine_q.source_id AS nine_source,
       {raw} AS raw, {raw_on} AS raw_on,
       CASE WHEN {inverted} THEN 'guide_ungraded' ELSE 'marketplace' END AS raw_basis,
       c.name, c.set_id, s.name AS set_name, c.local_id, c.variant, c.rarity,
       c.image_url, c.image_url_large,
       q.value - {raw} AS gap,
       CAST(julianday(q.observed_on) - julianday({raw_on}) AS INTEGER) AS raw_age_days
  {where}
   {fresh}
 ORDER BY gap DESC, c.name
"""

GRADING_RANK_COUNT = "SELECT COUNT(*) {where} {fresh}"

# The freshness rule. A guide value read today minus a raw price from two years ago is a
# gap between two different days, and the old price is usually the cheaper one, so those
# cards climb to the top of the list for a reason that has nothing to do with grading. The
# rule therefore compares the raw price with the day the guide value was read — not with
# today — because two numbers are only subtractable when they describe the same moment.
GRADING_FRESH = " AND {raw_on} >= date(q.observed_on, ?)"


def _rank_sql(
    template: str,
    *,
    suspect: str = "",
    firsted: bool = True,
    fresh: str = "",
    implausible: str = GRADING_IMPLAUSIBLE,
) -> str:
    """Fill one ranking template, so the select, the count and the freshness rule agree.

    The printing rule appears in all three: in the select as the price it quotes, in the
    count as the rows it keeps, and in the freshness rule as the day that price was
    observed. One formatter fills them, because three copies of a CASE would drift.
    """
    inverted = FIRST_EDITION_INVERTED
    raw = RAW_PRICE.format(inverted=inverted)
    raw_on = RAW_ON.format(inverted=inverted)
    where = GRADING_RANK_WHERE.format(
        suspect=suspect,
        implausible=(
            implausible.format(raw=raw, ratio=GRADING_IMPLAUSIBLE_RATIO)
            if implausible
            else ""
        ),
        raw=raw,
        inverted=inverted,
        firsted=FIRST_EDITION_NEEDS_GUIDE.format(inverted=inverted) if firsted else "",
    )
    return template.format(
        where=where,
        raw=raw,
        raw_on=raw_on,
        inverted=inverted,
        fresh=fresh.format(raw_on=raw_on) if fresh else "",
    )

FRESH_CHOICES = (7, 30, 90, 365)
DEFAULT_FRESH_DAYS = 30


def grading_rank(
    conn: sqlite3.Connection,
    limit: int = 120,
    fresh_days: int = DEFAULT_FRESH_DAYS,
    max_raw: float | None = None,
) -> dict[str, Any]:
    """Cards ranked by expected profit at PSA, largest first.

    One card is ranked only when it has a raw USD price, a PSA 10 value, a grade 9
    value, a current PSA fee and an observed chance of a 10 (the card's own PSA
    population share, or its set's share when the card's own has not been read). The
    arithmetic is `economics.grade_plan`, the same plan the My cards page prints:
    expected proceeds = chance x net(grade 10) + (1 - chance) x net(grade 9); expected
    profit = expected proceeds - grading fee - postage - supplies - net(raw price).

    A card with no observed chance is not priced on the 30% assumption the My cards page
    allows: it is listed under `unranked` with its reason. A card with no grade 9 value,
    no fee or no current tier is listed there too. `total` is the number of ranked
    cards; `unranked_total` counts the rest that passed the freshness and value rules.

    `fresh_days` is the age limit on the raw price, counted back from the day the guide
    value was read: 0 means no limit. `max_raw` keeps only cards whose raw price is
    strictly below that USD figure (for example 10 for "under $10"), and the ranking
    stays highest expected profit first within that price limit. The payload reports
    the rule that ran and how many cards each rule kept or left out.
    """
    fresh_days = max(0, int(fresh_days))
    raw_cap = None if max_raw is None else float(max_raw)
    if raw_cap is not None and raw_cap <= 0:
        raw_cap = None
    if fresh_days:
        params: list[Any] = [f"-{fresh_days} days"]
        fresh = GRADING_FRESH
        rule_text = (
            f"Rule: a card is ranked only when its raw price was observed within "
            f"{fresh_days} days of the day its PSA 10 guide value was read."
        )
    else:
        params = []
        fresh = ""
        rule_text = (
            "Rule: no age limit. A raw price of any age is compared with the guide "
            "value, so a card whose raw price is a year or two old can rank high."
        )
    if raw_cap is not None:
        rule_text += (
            f" Only cards with a raw price under ${raw_cap:,.2f} are ranked."
        )

    sql = _rank_sql(GRADING_RANK, suspect=GRADING_SUSPECT, fresh=fresh)
    count_sql = _rank_sql(GRADING_RANK_COUNT, suspect=GRADING_SUSPECT, fresh=fresh)

    fees: dict[str, list[dict[str, Any]]] = {}
    for row in conn.execute(GRADING_FEES):
        fees.setdefault(str(row["company"]), []).append(dict(row))
    psa_rows = fees.get("PSA") or []
    # The current schedule per tier, newest first, and the tiers one card can enter. The
    # same rule as `economics.pick_tier`: a tier with a minimum order is not a price one
    # card can pay. Selecting the tier here once per value keeps the list fast without
    # changing the arithmetic `grade_plan` does.
    current_psa: list[dict[str, Any]] = []
    seen_tiers: set[str] = set()
    for fee_row in psa_rows:
        if fee_row.get("available") is not None and int(fee_row["available"]) == 0:
            continue
        tier = str(fee_row.get("tier") or "")
        if tier in seen_tiers:
            continue
        seen_tiers.add(tier)
        current_psa.append(fee_row)
    eligible_tiers = [
        fee_row
        for fee_row in current_psa
        if fee_row.get("min_cards") is None or int(fee_row["min_cards"]) <= 1
    ]
    fee_verified = max((str(row.get("verified_at") or "") for row in current_psa), default="")
    fee_stale = False
    if fee_verified:
        try:
            fee_stale = (
                date.today() - date.fromisoformat(fee_verified[:10])
            ).days > economics.STALE_DAYS
        except ValueError:
            fee_stale = False
    postage = grading_postage.planning_rows(conn)
    psa_postage = postage.get("PSA") or {}
    pops = {str(row["card_key"]): dict(row) for row in conn.execute("SELECT * FROM card_pop")}
    gems = {str(row["set_id"]): dict(row) for row in conn.execute("SELECT * FROM gem_rate")}
    sales: dict[str, list[dict[str, Any]]] = {}
    for row in conn.execute(
        """SELECT card_key, grading_company, grade, price, currency, sold_on, source_id,
                  imported_at
             FROM graded_sale"""
    ):
        sale = dict(row)
        sales.setdefault(str(sale["card_key"]), []).append(sale)

    ranked: list[dict[str, Any]] = []
    unranked: list[dict[str, Any]] = []
    missing_counts: dict[str, int] = {}
    assumptions = economics.DEFAULT_ASSUMPTIONS

    def fee_for(value: float) -> dict[str, Any] | None:
        covering = [
            fee_row
            for fee_row in eligible_tiers
            if fee_row.get("max_declared_value") is None
            or float(fee_row["max_declared_value"]) >= value
        ]
        if covering:
            chosen = min(covering, key=lambda item: float(item["fee"]))
        else:
            # A value above every cap takes the highest-cap single-card tier, never the
            # cheapest tier that does not cover it.
            capped = [
                fee_row
                for fee_row in eligible_tiers
                if fee_row.get("max_declared_value") is not None
            ]
            if capped:
                chosen = max(
                    capped,
                    key=lambda item: (
                        float(item["max_declared_value"]),
                        float(item["fee"]),
                    ),
                )
            else:
                chosen = (
                    min(eligible_tiers, key=lambda item: float(item["fee"]))
                    if eligible_tiers
                    else None
                )
        if chosen is not None and not fee_stale:
            # The fee schedule is current; skip the per-card date parse `grade_plan` does
            # only to write a stale-fee note. A stale schedule keeps the date so the note
            # is still written.
            chosen = {**chosen, "verified_at": None}
        return chosen

    def postage_for(value: float) -> dict[str, list[dict[str, Any]]]:
        to_leg = economics.pick_postage(
            psa_postage.get("to_grader") or [], cards=1, value=value
        )
        back_leg = economics.pick_postage(
            psa_postage.get("from_grader") or [], cards=1, value=value
        )
        return {
            "to_grader": [to_leg] if to_leg is not None else [],
            "from_grader": [back_leg] if back_leg is not None else [],
        }

    def full_plan(row: dict[str, Any], card_sales: list[dict[str, Any]]) -> dict[str, Any]:
        card_key = str(row["card_key"])
        psa10 = float(row["psa10"])
        quotes: list[dict[str, Any]] = [
            {
                "grading_company": "PSA",
                "grade": 10.0,
                "value": psa10,
                "currency": "USD",
                "observed_on": row["quote_on"],
                "source_id": row.get("quote_source"),
                "source_url": row.get("source_url"),
            }
        ]
        if row.get("grade9") is not None:
            quotes.append(
                {
                    "grading_company": "GENERIC",
                    "grade": 9.0,
                    "value": round(float(row["grade9"]), 2),
                    "currency": "USD",
                    "observed_on": row.get("nine_on"),
                    "source_id": row.get("nine_source"),
                    "source_url": row.get("nine_url"),
                }
            )
        raw_note = (
            "the marketplace price for this printing belongs to another printing, "
            "so the raw price is PriceCharting's ungraded guide value for this printing"
            if row.get("raw_basis") == "guide_ungraded"
            else None
        )
        if card_sales:
            return economics.grade_plan(
                quotes=quotes,
                sales=card_sales,
                raw_price=float(row["raw"]),
                raw_currency="USD",
                raw_note=raw_note,
                fee_rows=psa_rows,
                postage=psa_postage,
                chance_of_ten=float(row["chance"]["rate"]),
            )
        return economics.grade_plan(
            quotes=quotes,
            sales=[],
            raw_price=float(row["raw"]),
            raw_currency="USD",
            raw_note=raw_note,
            fee_row=fee_for(psa10),
            postage=postage_for(psa10),
            chance_of_ten=float(row["chance"]["rate"]),
        )

    for raw_row in conn.execute(sql, params):
        row = dict(raw_row)
        card_key = str(row["card_key"])
        raw = round(float(row["raw"]), 2)
        psa10 = round(float(row["psa10"]), 2)
        gap = round(psa10 - raw, 2)
        row["raw"] = raw
        row["psa10"] = psa10
        row["gap"] = gap
        row["gap_pct"] = round(100.0 * gap / raw, 1) if raw else None

        pop = pops.get(card_key)
        gem = gems.get(str(row.get("set_id") or ""))
        if pop is not None and pop.get("rate") is not None:
            rate = float(pop["rate"])
            chance = {
                "rate": rate,
                "basis": "card",
                "source": pop.get("source"),
                "source_url": pop.get("source_url"),
                "observed_on": pop.get("read_on"),
                "ten_count": pop.get("ten_count"),
                "graded_total": pop.get("graded_total"),
                "set_name": None,
            }
        elif gem is not None and gem.get("rate") is not None:
            rate = float(gem["rate"])
            chance = {
                "rate": rate,
                "basis": "set",
                "source": gem.get("source"),
                "source_url": gem.get("source_url"),
                "observed_on": gem.get("observed_on"),
                "ten_count": gem.get("ten_count"),
                "graded_total": gem.get("graded_total"),
                "set_name": gem.get("set_name"),
            }
        else:
            rate = None
            chance = {
                "rate": None,
                "basis": "none",
                "source": None,
                "source_url": None,
                "observed_on": None,
                "ten_count": None,
                "graded_total": None,
                "set_name": None,
            }
        row["chance"] = chance
        row["expected_profit"] = None
        row["verdict"] = None

        if rate is None:
            row["missing_kind"] = "no_chance"
            row["missing"] = (
                "no observed chance of a PSA 10 is stored for this card or its set, "
                "so it has no expected profit"
            )
            missing_counts["no_chance"] = missing_counts.get("no_chance", 0) + 1
            unranked.append(row)
            continue

        card_sales = sales.get(card_key, [])
        if card_sales:
            plan = full_plan(row, card_sales)
            row["plan"] = plan
            if plan.get("expected_profit") is None:
                refusals = plan.get("refusals") or ["the plan has no expected profit"]
                row["missing"] = "; ".join(refusals)
                kind = (
                    "no_grade9"
                    if any("grade 9" in text for text in refusals)
                    else "no_fee"
                    if any("fee" in text for text in refusals)
                    else "plan_refused"
                )
                row["missing_kind"] = kind
                missing_counts[kind] = missing_counts.get(kind, 0) + 1
                unranked.append(row)
                continue
            row["raw"] = plan["raw"]
            row["psa10"] = plan["ten_value"]
            row["gap"] = round(plan["ten_value"] - plan["raw"], 2)
            row["gap_pct"] = (
                round(100.0 * row["gap"] / plan["raw"], 1) if plan["raw"] else None
            )
            row["expected_profit"] = plan["expected_profit"]
            row["verdict"] = plan["verdict"]
            ranked.append(row)
            continue

        # The fast path computes the same arithmetic as `economics.grade_plan` without
        # building the notes, grade ladder and assumptions for rows that will not be
        # returned. The returned slice gets the full plan below.
        if row.get("grade9") is None:
            row["missing_kind"] = "no_grade9"
            row["missing"] = "no grade 9 guide value or sold price is stored for this card"
            missing_counts["no_grade9"] = missing_counts.get("no_grade9", 0) + 1
            unranked.append(row)
            continue
        fee_row = fee_for(psa10)
        if fee_row is None:
            row["missing_kind"] = "no_fee"
            row["missing"] = "no PSA grading fee has been imported"
            missing_counts["no_fee"] = missing_counts.get("no_fee", 0) + 1
            unranked.append(row)
            continue
        nine_value = round(float(row["grade9"]), 2)
        picked_postage = postage_for(psa10)
        to_leg = picked_postage["to_grader"][0] if picked_postage["to_grader"] else None
        back_leg = picked_postage["from_grader"][0] if picked_postage["from_grader"] else None
        cost = (
            float(fee_row["fee"])
            + (float(to_leg["amount"]) if to_leg is not None else 0.0)
            + (float(back_leg["amount"]) if back_leg is not None else 0.0)
            + assumptions.supplies
        )
        net_ten = economics.net_sale(
            psa10, shipping=assumptions.ship_graded, assumptions=assumptions
        )
        net_nine = economics.net_sale(
            nine_value, shipping=assumptions.ship_graded, assumptions=assumptions
        )
        raw_net = economics.net_sale(
            raw, shipping=assumptions.ship_raw, assumptions=assumptions
        )
        expected_net = round(rate * net_ten + (1 - rate) * net_nine, 2)
        expected_profit = round(expected_net - cost - raw_net, 2)
        if expected_profit >= economics.GRADE_MARGIN:
            verdict = "grade"
        elif expected_profit < 0:
            verdict = "sell_raw"
        else:
            verdict = "close_call"
        row["expected_profit"] = expected_profit
        row["verdict"] = verdict
        ranked.append(row)

    ranked.sort(
        key=lambda item: (
            -float(item["expected_profit"]),
            -float(item["gap"]),
            str(item["name"]),
        )
    )
    unranked.sort(key=lambda item: (-float(item["gap"]), str(item["name"])))

    # A raw-price cap is applied after the profit order is known: filtering preserves
    # that order, so the first row under the cap is the card with the most expected
    # profit under it.
    if raw_cap is not None:
        ranked = [item for item in ranked if float(item["raw"]) < raw_cap]
        unranked = [item for item in unranked if float(item["raw"]) < raw_cap]

    # Attach the full plan to the rows that are returned, so every displayed number is
    # the output of the same `grade_plan` the My cards page prints.
    returned = ranked[:limit]
    for item in returned:
        if item.get("plan") is None:
            item["plan"] = full_plan(item, [])

    eligible = len(ranked) + len(unranked)
    all_cards = int(
        conn.execute(_rank_sql(GRADING_RANK_COUNT, suspect=GRADING_SUSPECT)).fetchone()[0]
    )
    # How many cards each value rule removed, measured with that one rule switched off, so
    # a count never describes a query other than the one that ran.
    every_pair = int(
        conn.execute(
            _rank_sql(GRADING_RANK_COUNT, suspect="", implausible="", firsted=False)
        ).fetchone()[0]
    )
    suspect_off = int(
        conn.execute(
            _rank_sql(GRADING_RANK_COUNT, suspect="", firsted=True)
        ).fetchone()[0]
    )
    implausible_off = int(
        conn.execute(
            _rank_sql(GRADING_RANK_COUNT, suspect=GRADING_SUSPECT, implausible="")
        ).fetchone()[0]
    )
    without_printing_rule = int(
        conn.execute(
            _rank_sql(GRADING_RANK_COUNT, suspect=GRADING_SUSPECT, firsted=False)
        ).fetchone()[0]
    )
    suspect_excluded = suspect_off - all_cards
    implausible_excluded = implausible_off - all_cards
    printing_excluded = without_printing_rule - all_cards
    postage_now = postage_state(conn, "PSA")
    verdicts = {
        name: sum(1 for item in ranked if item["verdict"] == name)
        for name in ("grade", "sell_raw", "close_call")
    }
    return {
        "total": len(ranked),
        "returned": len(returned),
        "limit": limit,
        "basis": _plan_basis(returned),
        "note": (
            "Ranked by expected profit at PSA after the grading fee, postage, supplies, "
            "the sale fee and the observed chance of a 10. The PSA 10 and grade 9 numbers "
            "are PriceCharting guide values, not sales, unless a row names a sale."
        ),
        "assumptions": economics.DEFAULT_ASSUMPTIONS.as_dict(),
        "postage": postage_now,
        "fee": {
            "verified_at": fee_verified,
            "stale": fee_stale,
        },
        "rule": {
            "fresh_days": fresh_days,
            "max_raw": raw_cap,
            "compared_to": "the day the guide value was read",
            "text": rule_text,
            "eligible": eligible,
            "ranked": len(ranked),
            "unranked": len(unranked),
            "excluded_stale": all_cards - eligible,
            "excluded_suspect": suspect_excluded,
            "excluded_implausible": implausible_excluded,
            "excluded_other_printing": printing_excluded,
            "suspect_ratio": 20,
            "implausible_ratio": GRADING_IMPLAUSIBLE_RATIO,
            "cards_with_both_numbers": every_pair,
            "choices": list(FRESH_CHOICES),
            "default_days": DEFAULT_FRESH_DAYS,
            "verdicts": verdicts,
            "chance": {
                "card_rows": sum(1 for item in ranked if item["chance"]["basis"] == "card"),
                "set_rows": sum(1 for item in ranked if item["chance"]["basis"] == "set"),
                "no_rate_rows": missing_counts.get("no_chance", 0),
            },
            "missing": missing_counts,
            "postage_missing": postage_now["to_grader"] is None,
        },
        "unranked_total": len(unranked),
        "unranked_returned": len(unranked[:limit]),
        "unranked": unranked[:limit],
        "results": returned,
    }


# The buy list. One question, one rule: a card is on it when its price fell over 90 prints
# (but by no more than half, which is a collapse or a bad reading, not a dip), the price
# sits in the lowest third of its own 365-day range, the card still prints at least ten
# times in 90 days, the newest price is under two weeks old, it costs $5 to the budget,
# and the fall is big enough to pay the sale costs if the card returns to its 90-print-ago
# price. That last condition is the fee-aware rule: a $5 to $20 card can fall 20% and still
# lose money after the 13.25% + $0.30 sale fee and $5 shipping if it recovers, so it is left
# out. No score and no forecast: the rank is the 90-print change, so the number a row is
# sorted by is a number the row shows.
BUY_FIXED_SELL_COST = round(economics.SELL_FEE_FIXED + economics.SHIP_RAW, 2)
BUY_RECOVERY_GAIN_MIN = 10.0

# If the price returns to its level 90 prints ago, what percent would the seller keep after
# the sale fee and raw shipping? prior = price / (1 + change_90 / 100); net = prior *
# (1 - fee_pct) - fixed_fee - shipping; gain = (net - price) / price * 100. This is the
# same `economics.net_sale` arithmetic the grading list and My cards use, written out in
# SQL so the list, its count and its baseline can filter before the limit.
BUY_PRIOR_SQL = "cs.price / (1.0 + cs.change_90 / 100.0)"
BUY_RECOVERY_GAIN_SQL = (
    f"(((1.0 - {economics.SELL_FEE_PCT}) * 100.0) / (1.0 + cs.change_90 / 100.0) "
    f"- 100.0 - {BUY_FIXED_SELL_COST} * 100.0 / cs.price)"
)

BUY_BASE_WHERE = """
    FROM card c
    LEFT JOIN card_set s ON s.set_id = c.set_id AND s.lang = c.lang
    JOIN card_signal cs ON cs.card_key = c.card_key
   WHERE c.lang = 'en'
     AND cs.price >= ?
     AND cs.price <= ?
     AND cs.prints_90 >= ?
     AND cs.staleness_days <= ?
     AND cs.range_365 <= ?
     AND cs.change_90 BETWEEN ? AND ?
"""
BUY_FEE_WHERE = f" AND ({BUY_RECOVERY_GAIN_SQL}) >= ?"
BUY_WHERE = BUY_BASE_WHERE + BUY_FEE_WHERE

BUY_SELECT = f"""
SELECT c.card_key, c.name, c.set_id, s.name AS set_name, c.local_id, c.variant,
       c.rarity, c.image_url, c.image_url_large,
       cs.price, cs.low_365, cs.high_365, cs.range_365, cs.change_30, cs.change_90,
       cs.prints_90, cs.median_gap_days, cs.staleness_days, cs.asof,
       ({BUY_RECOVERY_GAIN_SQL}) AS recovery_gain_pct,
       ({BUY_PRIOR_SQL}) AS prior_90d
"""

BUY_ORDER = "ORDER BY cs.change_90 ASC, cs.prints_90 DESC, c.card_key"

BUY_CHOICES = (10, 25, 50, 100, 250)
BUY_MIN_PRICE = 5.0
BUY_MIN_PRINTS = 10
BUY_MAX_STALENESS = 14
BUY_RANGE_CUT = 0.35
# A fall below -50% is not a dip: a card that lost half its value in three months either
# has a cause that has not stopped, or one bad value in the series. Neither is a buy, so
# both are left out and the page names the floor.
BUY_FALL_MIN = -50.0
BUY_FALL_MAX = -15.0


# What a 90-print fall has to beat. The buy list ranks falls, but a fall only means
# something next to the cards it is like: a common card in a set that itself dropped 20%
# over the same 90 prints has not done anything a reader can point at. The bar for one
# group is the 10th percentile of `change_90` in that group: nine cards in ten in the group
# fell less. Three groups are measured for every card — its set, its rarity and the whole
# catalogue — and a card is called a signal only when it falls further than all three bars.
# A group with fewer than BASELINE_MIN_CARDS cards sets no bar: a percentile of a handful
# is one card's number wearing a statistic's name, so the bar is None and the page says so.
BASELINE_MIN_CARDS = 30
BASELINE_QUANTILE = 0.10

BASELINE_ROWS = """
SELECT c.set_id, c.rarity, cs.change_90
  FROM card c
  JOIN card_signal cs ON cs.card_key = c.card_key
 WHERE c.lang = 'en' AND cs.change_90 IS NOT NULL
"""


def percentile(values: list[float], q: float) -> float | None:
    """The value at quantile q of these numbers, by linear interpolation."""
    if not values:
        return None
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    pos = q * (len(ordered) - 1)
    low = int(pos)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (ordered[high] - ordered[low]) * (pos - low)


def _baseline(values: list[float]) -> dict[str, Any]:
    """One group's count, median and bar, all rounded to one decimal."""
    reliable = len(values) >= BASELINE_MIN_CARDS
    median = percentile(values, 0.5)
    bar = percentile(values, BASELINE_QUANTILE)
    return {
        "count": len(values),
        "median": round(median, 1) if median is not None else None,
        "bar": round(bar, 1) if reliable and bar is not None else None,
        "reliable": reliable,
    }


def change_baselines(conn: sqlite3.Connection) -> dict[str, Any]:
    """What a 90-print change must beat: its set, its rarity and the whole catalogue."""
    catalogue: list[float] = []
    sets: dict[str, list[float]] = {}
    rarities: dict[str, list[float]] = {}
    for row in conn.execute(BASELINE_ROWS):
        change = float(row["change_90"])
        catalogue.append(change)
        sets.setdefault(str(row["set_id"]), []).append(change)
        if row["rarity"]:
            rarities.setdefault(str(row["rarity"]), []).append(change)
    return {
        "min_cards": BASELINE_MIN_CARDS,
        "quantile": BASELINE_QUANTILE,
        "cards_measured": len(catalogue),
        "catalogue": _baseline(catalogue),
        "sets": {key: _baseline(values) for key, values in sets.items()},
        "rarities": {key: _baseline(values) for key, values in rarities.items()},
    }


def _beat(change: float | None, baseline: dict[str, Any] | None, label: str) -> dict[str, Any]:
    """Did this change fall further than one group's bar? With the numbers it faced."""
    if baseline is None:
        return {
            "group": label, "count": 0, "median": None, "bar": None,
            "reliable": False, "beats": None,
            "reason": "no card in this group has a 90-print change",
        }
    out = {"group": label, **baseline, "beats": None}
    if not baseline["reliable"]:
        out["reason"] = (
            f"only {baseline['count']} card(s) in this group; a bar needs {BASELINE_MIN_CARDS}"
        )
    elif change is None:
        out["reason"] = "this card has no 90-print change"
    else:
        out["beats"] = float(change) < float(baseline["bar"])
    return out


def baseline_for(change: float | None, row: dict[str, Any], baselines: dict[str, Any]) -> dict[str, Any]:
    """The three bars one card faces, and whether it clears all three."""
    set_id = str(row.get("set_id") or "")
    rarity = row.get("rarity")
    bars = {
        "set": _beat(change, baselines["sets"].get(set_id), str(row.get("set_name") or set_id)),
        "rarity": _beat(
            change,
            baselines["rarities"].get(str(rarity)) if rarity else None,
            str(rarity or "no rarity stored"),
        ),
        "catalogue": _beat(change, baselines["catalogue"], "whole catalogue"),
    }
    bars["clears_all"] = all(bars[key]["beats"] is True for key in ("set", "rarity", "catalogue"))
    return bars


LAST_JOB_RUN = """
SELECT run_id, job_name, started_at, finished_at, status, error
  FROM ingestion_run
 WHERE job_name = ?
 ORDER BY run_id DESC
 LIMIT 1
"""


def last_job_run(conn: sqlite3.Connection, job_name: str) -> dict[str, Any] | None:
    """The newest job-ledger row for a derived job, so a page can print its last run."""
    row = conn.execute(LAST_JOB_RUN, (job_name,)).fetchone()
    return dict(row) if row else None


def buy_backtest_report(conn: sqlite3.Connection) -> dict[str, Any]:
    """The latest stored buy-screen back-test, or a refusal when none is stored.

    `passed` is the only thing that lets the buy page call a screen pass a signal. A
    failed or missing test leaves `passed` false and carries the measured reason, so the
    page can print the evidence instead of the word signal. `last_run` is the newest
    ledger row of the nightly job, when the scheduler has run it.
    """
    row = conn.execute(
        """SELECT test_version, created_at, budget, horizon_days, passed, signal_rows,
                  baseline_rows, signal_mean_net_return, baseline_mean_net_return,
                  edge_pct, fold_wins, periods, details
             FROM buy_backtest
            ORDER BY created_at DESC LIMIT 1"""
    ).fetchone()
    last_run = last_job_run(conn, "derive.buy_backtest")
    if row is None:
        return {
            "status": "not_built",
            "passed": False,
            "test_version": None,
            "created_at": None,
            "last_run": last_run,
            "budget": None,
            "horizon_days": None,
            "signal_rows": 0,
            "baseline_rows": 0,
            "signal_mean_net_return": None,
            "baseline_mean_net_return": None,
            "edge_pct": None,
            "fold_wins": 0,
            "periods": 0,
            "reason": (
                "No buy-screen back-test is stored yet. Run "
                "scripts/buy_backtest.py; until it passes, no card is called a signal."
            ),
            "gate": None,
            "overall": {},
            "period_list": [],
            "costs": {},
            "screen": {},
            "baseline": {},
        }
    details = json.loads(row["details"])
    return {
        "status": "passed" if row["passed"] else "failed",
        "passed": bool(row["passed"]),
        "test_version": row["test_version"],
        "created_at": row["created_at"],
        "last_run": last_run,
        "budget": float(row["budget"]),
        "horizon_days": int(row["horizon_days"]),
        "signal_rows": int(row["signal_rows"]),
        "baseline_rows": int(row["baseline_rows"]),
        "signal_mean_net_return": row["signal_mean_net_return"],
        "baseline_mean_net_return": row["baseline_mean_net_return"],
        "edge_pct": row["edge_pct"],
        "fold_wins": int(row["fold_wins"]),
        "periods": int(row["periods"]),
        "reason": details["gate"]["reason"],
        "gate": details["gate"],
        "overall": details.get("overall", {}),
        "period_list": details.get("periods", []),
        "costs": details.get("costs", {}),
        "screen": details.get("screen", {}),
        "baseline": details.get("baseline", {}),
        "meta": details.get("meta", {}),
        "counts": details.get("counts", {}),
    }


def buy_rank(conn: sqlite3.Connection, budget: float = 100.0, limit: int = 60) -> dict[str, Any]:
    """Cards near the bottom of their own 365-day range that still trade.

    The rule is fixed and printed with the rows: price between $5 and the budget, at
    least ten prints in 90 days, newest price observed within 14 days, a position in the
    365-day range at or below 35%, a 90-print fall between 15% and 50%, and a fee-aware
    floor: if the price returned to its level 90 prints ago, the sale after the 13.25% +
    $0.30 fee and $5 shipping would gain at least 10%. Cheap cards eaten by the fixed sale
    costs are left out before the bars are measured for signals.

    This is a screen on observed prices, not a prediction: a card at its low can keep
    falling, and the page says so above the table. The payload carries the rule text and
    how many cards pass it out of how many are priced, so the page can print both. A row
    is called a signal only when the stored back-test passed the gate under the same
    budget; otherwise `rule.baseline.clears_all` counts the rows that clear the bars and
    `rule.baseline.signals` is 0.
    """
    budget = max(1.0, float(budget))
    base_params = (
        BUY_MIN_PRICE,
        budget,
        BUY_MIN_PRINTS,
        BUY_MAX_STALENESS,
        BUY_RANGE_CUT,
        BUY_FALL_MIN,
        BUY_FALL_MAX,
    )
    params = (*base_params, BUY_RECOVERY_GAIN_MIN)
    rows = [
        dict(row)
        for row in conn.execute(
            f"{BUY_SELECT} {BUY_WHERE} {BUY_ORDER} LIMIT ?", (*params, max(1, limit))
        )
    ]
    for row in rows:
        row["range_pct"] = round(100.0 * float(row["range_365"]), 1)
        row["recovery_gain_pct"] = round(float(row["recovery_gain_pct"]), 1)
        row["prior_90d"] = round(float(row["prior_90d"]), 2)

    base_eligible = int(
        conn.execute(f"SELECT COUNT(*) {BUY_BASE_WHERE}", base_params).fetchone()[0]
    )
    eligible = int(
        conn.execute(f"SELECT COUNT(*) {BUY_WHERE}", params).fetchone()[0]
    )
    fee_excluded = base_eligible - eligible
    priced = int(
        conn.execute("SELECT COUNT(*) FROM card_signal WHERE price > 0").fetchone()[0]
    )
    # What each row's fall had to beat: its set, its rarity, the whole catalogue.
    baselines = change_baselines(conn)
    for row in rows:
        row["baseline"] = baseline_for(row.get("change_90"), row, baselines)
    # Counted over every card the rule passes, not over the page the caller showed, so the
    # header's number is the list's number and not the size of the window.
    eligible_rows = [
        dict(row)
        for row in conn.execute(
            f"SELECT c.set_id, s.name AS set_name, c.rarity, cs.change_90 {BUY_WHERE}", params
        )
    ]
    clears_all = sum(
        1
        for row in eligible_rows
        if baseline_for(row["change_90"], row, baselines)["clears_all"]
    )
    backtest = buy_backtest_report(conn)
    proven = bool(backtest.get("passed")) and (
        backtest.get("budget") is not None
        and abs(float(backtest["budget"]) - budget) < 0.005
    )
    signals = clears_all if proven else 0
    return {
        "total": eligible,
        "returned": len(rows),
        "limit": limit,
        "budget": budget,
        "basis": "observed_price",
        "rule": {
            "min_price": BUY_MIN_PRICE,
            "budget": budget,
            "min_prints": BUY_MIN_PRINTS,
            "max_staleness_days": BUY_MAX_STALENESS,
            "max_range_position": BUY_RANGE_CUT,
            "fall_min": BUY_FALL_MIN,
            "fall_max": BUY_FALL_MAX,
            "choices": list(BUY_CHOICES),
            "text": (
                "Rule: the price fell 15% to 50% over 90 prints, it sits in the lowest "
                "third of the card's own 365-day range, the card printed at least 10 "
                "times in the last 90 days, the newest price was observed within 14 "
                f"days, and it costs ${BUY_MIN_PRICE:.0f} to ${budget:,.0f}. Fee rule: "
                "if the price returned to its 90-print-ago level, the sale would gain at "
                f"least {BUY_RECOVERY_GAIN_MIN:.0f}% after the "
                f"{economics.SELL_FEE_PCT * 100:.2f}% + ${economics.SELL_FEE_FIXED:.2f} "
                f"sale fee and ${economics.SHIP_RAW:.2f} shipping. Cheap cards eaten by "
                "those fixed costs are left out."
            ),
            "min_recovery_gain_pct": BUY_RECOVERY_GAIN_MIN,
            "fixed_sell_cost": BUY_FIXED_SELL_COST,
            "fee_excluded": fee_excluded,
            "fee_text": (
                f"Fee rule: {fee_excluded} card(s) pass the other conditions under "
                f"${budget:,.0f} but are left out because returning to the price 90 "
                f"prints ago would not gain {BUY_RECOVERY_GAIN_MIN:.0f}% after the "
                f"{economics.SELL_FEE_PCT * 100:.2f}% + ${economics.SELL_FEE_FIXED:.2f} "
                f"sale fee and ${economics.SHIP_RAW:.2f} shipping. The fixed part, "
                f"${BUY_FIXED_SELL_COST:.2f} per sale, is what eats cheap cards."
            ),
            "assumptions": economics.DEFAULT_ASSUMPTIONS.as_dict(),
            "eligible": eligible,
            "base_eligible": base_eligible,
            "fee_excluded": fee_excluded,
            "cards_priced": priced,
            "baseline": {
                "quantile": BASELINE_QUANTILE,
                "min_cards": BASELINE_MIN_CARDS,
                "cards_measured": baselines["cards_measured"],
                "catalogue": baselines["catalogue"],
                "clears_all": clears_all,
                "signals": signals,
                "proven": proven,
                "text": (
                    "Bar rule: a fall clears all three bars only when it is bigger than "
                    "the bar of its set, the bar of its rarity and the bar of the whole "
                    "catalogue. Each bar is that group's 10th percentile: nine cards in "
                    f"ten in the group fell less. A group with fewer than "
                    f"{BASELINE_MIN_CARDS} cards sets no bar, so its cards clear no bars. "
                    "A row is called a signal only when the back-test below beats the "
                    "baseline under the same budget."
                ),
            },
        },
        "signals_proven": proven,
        "backtest": backtest,
        "note": (
            "Prices are TCGplayer aggregate market values, not sale prices. A card at "
            "its low can keep falling; this list is a screen, not a forecast."
        ),
        "results": rows,
    }


# The cards the owner marked as theirs. One row per card, newest addition first. The
# cards themselves come from the catalogue, and the raw value from `card_signal`, so a
# card costs the same here as on its own page.
HOLDING_ROWS = """
SELECT h.card_key, h.paid_usd, h.added_at,
       c.name, c.set_id, s.name AS set_name, c.local_id, c.variant, c.rarity,
       c.image_url, c.image_url_large,
       cs.price AS raw, cs.asof AS raw_on,
       -- The observed share of this card's set that PSA graded a 10, and what it came from.
       g.rate AS gem_rate, g.ten_count AS gem_ten, g.graded_total AS gem_graded,
       g.set_name AS gem_set_name, g.source AS gem_source,
       g.source_url AS gem_source_url, g.observed_on AS gem_observed_on,
       -- The card's own population, when it has been read: it beats the set's rate.
       p.rate AS pop_rate, p.ten_count AS pop_ten, p.graded_total AS pop_graded,
       p.source AS pop_source, p.source_url AS pop_source_url, p.read_on AS pop_read_on
  FROM holding h
  JOIN card c ON c.card_key = h.card_key
  LEFT JOIN card_set s ON s.set_id = c.set_id AND s.lang = c.lang
  LEFT JOIN card_signal cs ON cs.card_key = h.card_key
  LEFT JOIN gem_rate g ON g.set_id = c.set_id
  LEFT JOIN card_pop p ON p.card_key = h.card_key
 ORDER BY h.added_at DESC, c.name
"""


def postage_state(conn: sqlite3.Connection, company: str = "PSA") -> dict[str, Any]:
    """The postage the page needs: outbound amount, source and the day it was checked.

    A figure the owner saved wins. Otherwise the automatic default estimate is returned,
    so adding a card needs no postage setup; `source_kind` says whether the amount is the
    user's figure, a published chart or an estimate.
    """
    rows = grading_postage.planning_rows(conn).get(company) or {}
    leg = (rows.get("to_grader") or [None])[0]
    return {
        "company": company,
        "to_grader": (
            {
                "amount": round(float(leg["amount"]), 2),
                "set_on": leg["verified_at"],
                "source_kind": leg["source_kind"],
                "basis": leg["source_kind"],
            }
            if leg is not None
            else None
        ),
    }


def holdings(conn: sqlite3.Connection, chance_of_ten: float | None = None) -> dict[str, Any]:
    """The owner's cards, each with a grade-or-sell-raw plan and a chance of a 10.

    One decision per card: what the card sells for raw today, what it sells for at grade 9
    and 10 after the sale fee and shipping, what grading costs (PSA fee, automatic estimate
    for postage both ways unless the grader publishes a return band or the owner saved a
    figure, supplies), the break-even grade at guide
    values, and the expected profit at the chance of a 10.

    The chance is observed where it can be: PSA's own population report says how many
    copies of a set it graded and how many of those are 10s, and that share is stored per
    set. `chance_of_ten` is the owner's override for every card (None = use each card's
    own rate). A card whose set has no rate, and no override, falls back to 30% and says
    that 30% is an assumption. Every result carries the rate, where it came from and what
    it is based on, so a row cannot show a number without its source.
    """
    override = None if chance_of_ten is None else min(1.0, max(0.0, float(chance_of_ten)))
    fees: dict[str, list[dict[str, Any]]] = {}
    for row in conn.execute(GRADING_FEES):
        fees.setdefault(str(row["company"]), []).append(dict(row))
    psa_rows = fees.get("PSA") or []
    postage = grading_postage.planning_rows(conn)

    results: list[dict[str, Any]] = []
    held = [dict(row) for row in conn.execute(HOLDING_ROWS)]
    refused = first_edition_refusals(conn, [row["card_key"] for row in held])
    guided = first_edition_guides(conn, refused)
    # A held card with no marketplace price is priced from the guide value for its own
    # printing, the same number its card page shows.
    unpriced = [
        row["card_key"] for row in held
        if row.get("raw") is None and row["card_key"] not in guided
    ]
    if unpriced:
        guided.update(guide_ungraded_for(conn, unpriced))
    for card in held:
        guide = guided.get(card["card_key"])
        refusal = None if guide else refused.get(card["card_key"])
        card["raw"] = guide["value"] if guide else (None if refusal else card.get("raw"))
        card["raw_guide"] = guide
        card["raw_note"] = (
            raw_note_for(guide) if card["card_key"] in refused else guide_only_note(guide)
        ) if guide else None
        card["raw_refusal"] = refusal
        # Your own figure wins; then this card's own population; then its set's rate;
        # then 30%, which the plan itself labels as an assumption.
        if override is not None:
            rate, basis = override, "yours"
        elif card.get("pop_rate") is not None:
            rate, basis = float(card["pop_rate"]), "card"
        elif card.get("gem_rate") is not None:
            rate, basis = float(card["gem_rate"]), "set"
        else:
            rate, basis = None, "assumption"

        card["chance"] = {
            "rate": rate,
            "basis": basis,
            "set_name": card.get("gem_set_name"),
            "ten_count": card.get("pop_ten") if basis == "card" else card.get("gem_ten"),
            "graded_total": card.get("pop_graded") if basis == "card" else card.get("gem_graded"),
            "source": card.get("pop_source") if basis == "card" else card.get("gem_source"),
            "source_url": card.get("pop_source_url") if basis == "card" else card.get("gem_source_url"),
            "observed_on": card.get("pop_read_on") if basis == "card" else card.get("gem_observed_on"),
        }
        card["plan"] = economics.grade_plan(
            quotes=graded_quotes(conn, card["card_key"]),
            sales=psa_slab_sales(conn, card["card_key"]),
            raw_price=card["raw"],
            raw_currency="USD" if card["raw"] is not None else None,
            raw_note=card["raw_note"],
            fee_rows=psa_rows,
            postage=postage.get("PSA") or {},
            chance_of_ten=rate,
            raw_refusal=card["raw_refusal"],
        )
        card["plan"]["chance_basis"] = basis
        results.append(card)

    def total(field: str) -> float:
        return round(sum(float(item[field]) for item in results if item.get(field) is not None), 2)

    verdicts = {
        name: sum(1 for item in results if item["plan"].get("verdict") == name)
        for name in ("grade", "sell_raw", "close_call", "no_data")
    }
    rates = [item["chance"]["rate"] for item in results if item["chance"]["rate"] is not None]
    return {
        "total": len(results),
        # The override in force, or None when each row uses its own observed rate.
        "chance_of_ten": override,
        "chance": {
            "card_rows": sum(1 for item in results if item["chance"]["basis"] == "card"),
            "observed_rows": sum(1 for item in results if item["chance"]["basis"] == "set"),
            "assumed_rows": sum(1 for item in results if item["chance"]["basis"] == "assumption"),
            "min_rate": min(rates) if rates else None,
            "max_rate": max(rates) if rates else None,
        },
        "totals": {
            "raw": total("raw"),
            "expected_profit": round(
                sum(
                    float(item["plan"]["expected_profit"])
                    for item in results
                    if item["plan"].get("expected_profit") is not None
                ),
                2,
            ),
            **verdicts,
        },
        "basis": _plan_basis(results),
        "note": (
            "Each plan compares grading at PSA with selling the card raw today. A card "
            "with stored slab sales uses the median sold price for grade 9 and 10 "
            "(CompsAPI, eBay sold listings) and shows the PriceCharting guide beside it; "
            "a card without sales uses the guide value. The chance of a 10 is the share of "
            "the card's set that PSA graded a 10, which describes the cards people sent "
            "in, not the odds for one copy."
        ),
        "assumptions": economics.DEFAULT_ASSUMPTIONS.as_dict(),
        "postage": postage_state(conn, "PSA"),
        "results": results,
    }


def _plan_basis(results: list[dict[str, Any]]) -> str:
    """What the verdicts in a collection rest on: sales, guide values, or both."""
    kinds = {
        source["kind"]
        for row in results
        for source in (row["plan"].get("ten_source"), row["plan"].get("nine_source"))
        if source
    }
    if kinds == {"sale"}:
        return "sales"
    if kinds == {"guide"} or not kinds:
        return "guide"
    return "mixed"


def graded_quotes(conn: sqlite3.Connection, card_key: str) -> list[dict[str, Any]]:
    """Published values per grade for one card, newest read first.

    A quote is not a sale: it is what a price guide says a grade is worth, and the card
    page labels it that way. It is only ever used for a grade that has no sale.

    `page_check` is the read-back of an older quote's page: rows read before the pick was
    recorded carry `picked_by` NULL, so their page was fetched again and its heading
    compared to the card's variant. It never fills `picked_by`.
    """
    rows = conn.execute(
        """SELECT grading_company, grade, label, value, currency, observed_on,
                  source_id, source_url, picked_by, page_check, page_names, page_checked_at
             FROM graded_quote
            WHERE card_key = ?
            ORDER BY grading_company, grade DESC""",
        (card_key,),
    ).fetchall()
    return [dict(row) for row in rows]


def graded_quote_refusal(
    conn: sqlite3.Connection, card_key: str
) -> dict[str, Any] | None:
    """Why the guide read refused this card, or None when it was never refused.

    A card with no guide value used to say only that it had none. The worker knows the
    reason — no page, several cards with that name and number, a page for a different
    card, an error — and stores it, so the page can say which one it was instead of
    leaving the reader to guess whether the read failed or the card does not exist.
    """
    row = conn.execute(
        """SELECT source_id, reason_kind, detail, candidates, search_url,
                  attempted_on, read_at
             FROM graded_quote_refusal
            WHERE card_key = ?
            ORDER BY attempted_on DESC
            LIMIT 1""",
        (card_key,),
    ).fetchone()
    return dict(row) if row else None


def psa_slab_sales(conn: sqlite3.Connection, card_key: str) -> list[dict[str, Any]]:
    """The stored PSA 9 and 10 sales for one card, newest first, with day and source."""
    rows = conn.execute(
        """SELECT grading_company, grade, price, currency, sold_on, source_id, imported_at
             FROM graded_sale
            WHERE card_key = ? AND grading_company = 'PSA' AND grade IN (9, 10)
            ORDER BY sold_on DESC""",
        (card_key,),
    )
    return [dict(row) for row in rows]


def graded_sales(
    conn: sqlite3.Connection, card_key: str, limit: int = 200
) -> dict[str, Any]:
    """The slab sales imported for one card, and a median per grader and grade.

    The rows are evidence: each is one sale, with its own day, price and source. The
    median is arithmetic on those rows, not a valuation, and it is only given when the
    sales it summarises share one currency — a median of dollars and euros would be a
    number no one could buy or sell at. A grade with no sales has no entry at all; the
    site never fills a missing grade from a neighbouring one.
    """
    rows = conn.execute(GRADED_SALES, (card_key, limit)).fetchall()
    sales = [dict(row) for row in rows]

    groups: dict[tuple[str, float], list[dict[str, Any]]] = {}
    for sale in sales:
        groups.setdefault((sale["grading_company"], sale["grade"]), []).append(sale)

    grades: list[dict[str, Any]] = []
    for (company, grade), members in sorted(groups.items()):
        currencies = {member["currency"] for member in members}
        prices = [float(member["price"]) for member in members]
        grades.append(
            {
                "grading_company": company,
                "grade": grade,
                "count": len(members),
                "currency": currencies.pop() if len(currencies) == 1 else None,
                "median": (
                    round(median(prices), 2) if len(currencies) <= 1 else None
                ),
                "low": min(prices),
                "high": max(prices),
                "first_sold": min(member["sold_on"] for member in members),
                "last_sold": max(member["sold_on"] for member in members),
            }
        )

    return {"count": len(sales), "sales": sales, "grades": grades}


def _signals(conn: sqlite3.Connection, product_id: str | None) -> dict[str, Any] | None:
    """The observation-grid indicators for one product, or None without a price.

    Computed from the same `daily_bar` rows the chart draws, on the prints alone:
    the chart's forward-filled days never reach an indicator. One product's bars
    are ~400 rows, so this is a single indexed read per card page.
    """
    if not product_id:
        return None
    rows = conn.execute(
        """
        SELECT bar_date, agg_market, currency, n_observations, staleness_days, is_interpolated
          FROM daily_bar
         WHERE product_id = ? AND currency = 'USD'
         ORDER BY bar_date
        """,
        (product_id,),
    )
    series = build_series(rows)
    if not series.obs:
        return None
    return summarise(series)


def status_snapshot(conn: sqlite3.Connection) -> dict[str, Any]:
    """The four numbers a page can actually show.

    Deliberately not a row count of `latest_price` (990k rows, shown nowhere) and
    not crawl progress (`catalogue_fetch`, shown nowhere yet).
    """
    return {**catalogue_size(conn), **mapping_progress(conn)}


def site_brief(conn: sqlite3.Connection) -> dict[str, Any]:
    """The small catalogue overview Ask AI may quote, read from stored rows only."""
    return {
        **status_snapshot(conn),
        "cards_with_usd_price": int(
            conn.execute("SELECT COUNT(*) FROM card_signal WHERE price > 0").fetchone()[0]
        ),
        "newest_signal_date": conn.execute("SELECT MAX(asof) FROM card_signal").fetchone()[0],
    }


def card_exists(conn: sqlite3.Connection, card_key: str) -> bool:
    return conn.execute("SELECT 1 FROM card WHERE card_key = ?", (card_key,)).fetchone() is not None


def card_series(
    conn: sqlite3.Connection, card_key: str, days: int = 0
) -> dict[str, Any]:
    """The materialised daily bars for one card, one entry per marketplace product.

    A point reports the day it describes, the three aggregates that exist for it, and
    how stale it is. `observed` is the real observation the value came from — for a
    carried day it is older than `date` by exactly `staleness_days`, which is what lets
    a chart draw that stretch differently instead of calling it a price.

    `days` trims each series to its own last `days` days of bars; 0 (the default)
    returns every bar the archive holds, so the page draws the card's whole history.
    `last_print` is the day the newest drawable value was observed — a carried bar
    reports the earlier print it repeats — so a page can say when the card last
    printed without reading the staleness of the final point.

    A source is not merged with another: TCGplayer's archive and its live capture hold
    the same product id under different product rows, and Cardmarket reports EUR.
    Exactly one series is `primary`: the product the card's headline price comes from,
    so the JSON, the server-rendered chart and the card page quote the same line. A
    printing that matches the card row but costs a different currency is not a
    substitute for it.
    """
    rows = conn.execute(SERIES, (card_key,)).fetchall()
    series: dict[str, dict[str, Any]] = {}

    for row in rows:
        entry = series.get(row["product_id"])
        if entry is None:
            entry = series[row["product_id"]] = {
                "product_id": row["product_id"],
                "source_id": row["source_id"],
                "printing": row["printing"],
                "currency": row["currency"],
                "mapping_method": row["mapping_method"],
                "mapping_confidence": row["mapping_confidence"],
                "points": [],
            }
        staleness = int(row["staleness_days"])
        bar_date = str(row["bar_date"])
        entry["points"].append(
            {
                "date": bar_date,
                "market": row["agg_market"],
                "low": row["agg_low"],
                "trend": row["agg_trend"],
                "observed": (
                    date.fromisoformat(bar_date) - timedelta(days=staleness)
                ).isoformat(),
                "staleness_days": staleness,
                "is_interpolated": bool(row["is_interpolated"]),
                "n_observations": int(row["n_observations"]),
            }
        )

    windowed: list[dict[str, Any]] = []
    for entry in series.values():
        # The window ends on the last day that carries a market value, not on the last
        # bar row: a product can keep publishing low/mid/high after its last market
        # observation, and counting from those empty days would cut the price the
        # headline quotes out of the chart it is drawn from.
        priced = [point["date"] for point in entry["points"] if point["market"] is not None]
        latest = date.fromisoformat(priced[-1] if priced else entry["points"][-1]["date"])
        if days > 0:
            cutoff = (latest - timedelta(days=days - 1)).isoformat()
            points = [point for point in entry["points"] if point["date"] >= cutoff]
        else:
            points = entry["points"]
        if not points:
            continue
        drawn = [point for point in points if point["market"] is not None]
        windowed.append(
            {
                **entry,
                "points": points,
                "first_date": points[0]["date"],
                "last_date": points[-1]["date"],
                "last_print": (drawn[-1]["observed"] if drawn else points[-1]["observed"]),
                "interpolated": sum(1 for point in points if point["is_interpolated"]),
            }
        )

    windowed.sort(key=lambda entry: (entry["source_id"], entry["product_id"]))

    variant_row = conn.execute(
        "SELECT variant FROM card WHERE card_key = ?", (card_key,)
    ).fetchone()
    variant = str(variant_row["variant"]) if variant_row else ""

    if windowed:
        # The card's own series is the one its headline price came from. That product is
        # chosen once, by `HEADLINE`, and everything else on the page hangs off it, so
        # picking a different series here would let the JSON disagree with the price.
        headline_id = headline_prices(conn, [card_key]).get(card_key, {}).get(
            "headline_product_id"
        )
        primary = next(
            (entry for entry in windowed if entry["product_id"] == headline_id), None
        )
        if primary is None:
            # No headline (or no bars for it): fall back to the card's own printing,
            # then to the longest series, and never to an override over a plain mapping.
            matching = [
                entry
                for entry in windowed
                if _printing_key(entry["printing"]) == _printing_key(variant)
            ]
            primary = max(
                matching or windowed,
                key=lambda entry: (
                    entry["mapping_method"] in ("id", "id+printing"),
                    len(entry["points"]),
                ),
            )
        for entry in windowed:
            entry["primary"] = entry is primary

    result: dict[str, Any] = {
        "card_key": card_key,
        "variant": variant,
        "days": days,
        "series": windowed,
    }
    if not windowed:
        mapped = conn.execute(
            "SELECT COUNT(*) FROM market_product WHERE card_key = ?", (card_key,)
        ).fetchone()[0]
        result["reason"] = (
            "no market product is mapped to this card"
            if not mapped
            else "this card's products are mapped, but no daily bars have been built yet"
        )
    return result


# ── the rise-or-sink model ──────────────────────────────────────────────────
#
# What `services/workers/forecast.py` stores after a back-test. A direction is published
# only when it beat the base rate on cards the model had not seen; every other card gets
# the gate numbers and a sentence saying why it has no call. A card between the two
# probability lines gets its chance of a rise and no clear direction.

FORECAST_MODEL = """
SELECT model_version, created_at, method, horizon_days, features, coefficients, details
  FROM forecast_model
 ORDER BY created_at DESC, model_version DESC
 LIMIT 1
"""

FORECAST_BACKTEST = """
SELECT scope, period, rows, cards, hit_rate, base_rate, lift_pp
  FROM forecast_backtest
 WHERE model_version = ?
 ORDER BY CASE scope WHEN 'rise' THEN 0 ELSE 1 END,
          CASE period WHEN 'all' THEN '' ELSE period END
"""

FORECAST_CARD = """
SELECT probability_rise, direction, price, asof, computed_at,
       previous_direction, previous_computed_at
  FROM card_forecast
 WHERE card_key = ? AND model_version = ?
"""

FORECAST_SIGNAL = """
SELECT asof, price, change_30, change_90, range_365, vol_30, prints_90
  FROM card_signal
 WHERE card_key = ?
"""

FORECAST_NOT_BUILT = (
    "No forecast model has been fitted and back-tested yet. Run "
    "scripts/forecast_backtest.py; until then no card shows a prediction."
)

FORECAST_CARDS_SQL = """
SELECT f.card_key, f.direction, f.probability_rise, f.price, f.asof, f.computed_at,
       c.name, c.set_id, s.name AS set_name, c.local_id, c.rarity,
       c.image_url, c.image_url_large,
       cs.change_30, cs.change_90, cs.range_365, cs.prints_90
  FROM card_forecast f
  JOIN card c ON c.card_key = f.card_key
  LEFT JOIN card_set s ON s.set_id = c.set_id AND s.lang = c.lang
  LEFT JOIN card_signal cs ON cs.card_key = f.card_key
 WHERE f.model_version = ? AND f.direction = ?
 ORDER BY {order}, c.name, f.card_key
 LIMIT ? OFFSET ?
"""


def forecast_report(conn: sqlite3.Connection) -> dict[str, Any]:
    """The latest model, its out-of-sample back-test and how many cards it may publish."""
    row = conn.execute(FORECAST_MODEL).fetchone()
    last_run = last_job_run(conn, "derive.forecast_backtest")
    if row is None:
        return {
            "status": "not_built",
            "reason": FORECAST_NOT_BUILT,
            "model_version": None,
            "created_at": None,
            "last_run": last_run,
            "horizon_days": None,
            "backtest": {},
            "scope_evidence": {},
            "published_slices": [],
            "cards_published": 0,
            "cards_stored": 0,
        }
    details = json.loads(row["details"])
    backtest: dict[str, dict[str, Any]] = {
        scope: {"overall": None, "folds": []} for scope in ("rise", "sink")
    }
    for item in conn.execute(FORECAST_BACKTEST, (row["model_version"],)):
        slot = {
            "period": item["period"],
            "rows": item["rows"],
            "cards": item["cards"],
            "hit_rate": item["hit_rate"],
            "base_rate": item["base_rate"],
            "lift_pp": item["lift_pp"],
        }
        if item["period"] == "all":
            backtest[item["scope"]]["overall"] = slot
        else:
            backtest[item["scope"]]["folds"].append(slot)
    published = list(details["gate"]["published_slices"])
    return {
        "status": "published" if published else "refused",
        "reason": None if published else _forecast_gate_reason(details),
        "model_version": row["model_version"],
        "created_at": row["created_at"],
        "last_run": last_run,
        "method": row["method"],
        "horizon_days": row["horizon_days"],
        "features": json.loads(row["features"]),
        "coefficients": json.loads(row["coefficients"]),
        "target": details["target"],
        "method_text": details["method"],
        "rules": details["rules"],
        "split": details["split"],
        "samples": details["samples"],
        "thresholds": details.get("thresholds", {}),
        "gate": details["gate"],
        "scope_evidence": details["gate"]["scopes"],
        "backtest": backtest,
        "published_slices": published,
        "current": details["current"],
        "cards_published": int(
            conn.execute(
                """SELECT COUNT(*) FROM card_forecast
                    WHERE model_version = ? AND direction IN ('rise', 'sink')""",
                (row["model_version"],),
            ).fetchone()[0]
        ),
        "cards_stored": int(
            conn.execute(
                "SELECT COUNT(*) FROM card_forecast WHERE model_version = ?",
                (row["model_version"],),
            ).fetchone()[0]
        ),
    }


def _forecast_gate_reason(details: dict[str, Any]) -> str:
    """Why no card shows a call: the gate numbers, in one sentence."""
    gate = details["gate"]
    parts: list[str] = []
    for scope in ("rise", "sink"):
        part = gate["scopes"].get(scope) or {}
        if part.get("rows"):
            parts.append(
                f"predicted {scope} calls were right {part['hit_rate'] * 100:.1f}% of the "
                f"time against a {part['base_rate'] * 100:.1f}% base rate "
                f"({part['fold_wins']} of {part['periods']} periods won)"
            )
    detail = "; ".join(parts) or "no direction had a call to test"
    return (
        "The model did not pass the gate for either direction, so no card shows a "
        f"prediction. On held-out cards, {detail}. The gate needs at least "
        f"{gate['min_calls']} calls, a hit rate at least {gate['min_lift_pp']:.1f} "
        "percentage points above the base rate, and wins in at least "
        f"{gate['min_folds']} of {gate['periods']} periods."
    )


def _forecast_eligibility(
    conn: sqlite3.Connection, card_key: str, details: dict[str, Any]
) -> dict[str, Any]:
    """What this card would need for the model, and what it is missing."""
    rules = details["rules"]
    data_asof = details["current"]["data_asof"]
    row = conn.execute(FORECAST_SIGNAL, (card_key,)).fetchone()
    if row is None:
        return {"eligible": False, "missing": ["a mapped USD price series"]}
    missing: list[str] = []
    for column, label in (
        ("change_30", "a 30-print change"),
        ("change_90", "a 90-print change"),
        ("range_365", "a position in its 365-day range"),
        ("vol_30", "30-print volatility"),
    ):
        if row[column] is None:
            missing.append(label)
    prints = row["prints_90"]
    if prints is None or prints < rules["min_prints_90"]:
        missing.append(
            f"at least {rules['min_prints_90']} prints in the last 90 days "
            f"(it has {int(prints or 0)})"
        )
    price = row["price"]
    if price is None or price < rules["min_price"]:
        missing.append(
            f"a price of at least ${rules['min_price']:.2f} "
            f"(it shows {'no price' if price is None else f'${price:.2f}'})"
        )
    if data_asof:
        cutoff = (
            date.fromisoformat(data_asof) - timedelta(days=rules["staleness_days"])
        ).isoformat()
        if not row["asof"] or row["asof"] < cutoff:
            missing.append(
                f"a price observed within {rules['staleness_days']} days of the newest "
                f"data ({data_asof}); its newest price is from {row['asof'] or 'unknown'}"
            )
    return {"eligible": not missing, "missing": missing}


def forecast_for(conn: sqlite3.Connection, card_key: str) -> dict[str, Any]:
    """The model's position on one card: a call or chance, or why there is none."""
    report = forecast_report(conn)
    common: dict[str, Any] = {
        "model_version": report.get("model_version"),
        "created_at": report.get("created_at"),
        "last_run": report.get("last_run"),
        "horizon_days": report.get("horizon_days"),
        "target": report.get("target"),
        "method_text": report.get("method_text"),
        "rules": report.get("rules"),
        "thresholds": report.get("thresholds"),
        "gate": report.get("gate"),
        "scope_evidence": report.get("scope_evidence"),
        "backtest": report.get("backtest"),
        "split": report.get("split"),
        "samples": report.get("samples"),
        "cards_published": report.get("cards_published", 0),
        "features": report.get("features"),
        "published_slices": report.get("published_slices", []),
    }
    if report["status"] == "not_built":
        return {
            **common,
            "status": "not_built",
            "reason": report["reason"],
            "prediction": None,
            "eligibility": {"eligible": False, "missing": []},
        }
    details = {
        "rules": report["rules"],
        "current": report["current"],
    }
    eligibility = _forecast_eligibility(conn, card_key, details)
    if report["status"] == "published":
        row = conn.execute(
            FORECAST_CARD, (card_key, report["model_version"])
        ).fetchone()
        if row is not None:
            probability = float(row["probability_rise"])
            prediction = {
                "direction": row["direction"],
                "probability_rise": probability,
                "probability_sink": round(1.0 - probability, 4),
                "price": row["price"],
                "asof": row["asof"],
                "computed_at": row["computed_at"],
                "previous_direction": row["previous_direction"],
                "previous_computed_at": row["previous_computed_at"],
            }
            if row["direction"] == "none":
                thresholds = report.get("thresholds") or {}
                return {
                    **common,
                    "status": "no_call",
                    "reason": (
                        "The model gives no clear direction for this card: its chance of "
                        f"a rise is {probability * 100:.1f}%, between the sink line of "
                        f"{float(thresholds.get('sink_max_probability', 0.5)) * 100:.0f}% "
                        "and the rise line of "
                        f"{float(thresholds.get('rise_min_probability', 0.6)) * 100:.0f}%."
                    ),
                    "prediction": prediction,
                    "eligibility": eligibility,
                }
            return {
                **common,
                "status": "published",
                "reason": None,
                "prediction": prediction,
                "eligibility": eligibility,
            }
    if not report["published_slices"]:
        reason = report["reason"] or _forecast_gate_reason(
            {"gate": report["gate"], "split": report["split"]}
        )
    elif not eligibility["eligible"]:
        reason = (
            "The model needs more from this card: "
            + "; ".join(eligibility["missing"])
            + "."
        )
    else:
        reason = (
            "No prediction is stored for this card: the direction it leans did not pass "
            "the gate on cards the model had not seen."
        )
    return {
        **common,
        "status": "refused",
        "reason": reason,
        "prediction": None,
        "eligibility": eligibility,
    }


def forecast_cards(
    conn: sqlite3.Connection, direction: str = "rise", limit: int = 60, offset: int = 0
) -> dict[str, Any]:
    """Cards with a published call in one direction, ordered by chance.

    Rise cards come with the highest chance of a rise first; sink cards with the lowest
    chance of a rise (the highest chance of a sink) first. A direction that did not pass
    the gate returns an empty list and says why.
    """
    report = forecast_report(conn)
    base: dict[str, Any] = {
        "status": report["status"],
        "reason": report.get("reason"),
        "direction": direction,
        "model_version": report.get("model_version"),
        "created_at": report.get("created_at"),
        "last_run": report.get("last_run"),
        "horizon_days": report.get("horizon_days"),
        "thresholds": report.get("thresholds"),
        "gate": report.get("gate"),
        "scope_evidence": report.get("scope_evidence"),
        "published_slices": report.get("published_slices", []),
        "current": report.get("current"),
        "total": 0,
        "limit": limit,
        "offset": offset,
        "results": [],
    }
    if report["status"] != "published":
        return base
    if direction not in report["published_slices"]:
        base["reason"] = (
            f"The {direction} direction did not pass the gate, so no {direction} cards "
            "are published."
        )
        return base
    model_version = report["model_version"]
    total = int(
        conn.execute(
            """SELECT COUNT(*) FROM card_forecast
                WHERE model_version = ? AND direction = ?""",
            (model_version, direction),
        ).fetchone()[0]
    )
    order = "f.probability_rise DESC" if direction == "rise" else "f.probability_rise ASC"
    rows = conn.execute(
        FORECAST_CARDS_SQL.format(order=order),
        (model_version, direction, limit, offset),
    ).fetchall()
    results = []
    for row in rows:
        item = dict(row)
        probability = float(item["probability_rise"])
        item["probability_sink"] = round(1.0 - probability, 4)
        results.append(item)
    base["total"] = total
    base["results"] = results
    return base
