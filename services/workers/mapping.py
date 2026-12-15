"""market_product -> card_key through the TCGdex id bridge (Phase 2).

`card_external_id` already records which card row each marketplace product id
belongs to, so most of this is a lookup. Two facts keep it from being a join:

* TCGCSV's archive is the same TCGplayer catalogue, so archive products resolve
  through the `tcgcsv_live` bridge rows.
* TCGdex routinely states one product for two printings — one `productId` under
  both `normal` and `reverse-holofoil`, one id for Base Set's shadowless and
  1st-edition-shadowless entries. Those ids sit on more than one card row, and
  only `market_product.printing` can say which row the product actually is.

So an id with one candidate is mapped outright; a shared id is mapped only when
its printing names exactly one candidate, and never when that printing contradicts
the row it would land on (a "1st Edition Holofoil" product does not become the
plain holo card). The one exception is a holo-only card TCGdex files as `normal`:
TCGplayer's Radiant Collection group sells each RC card as a single "Holofoil"
product, so when the id was recorded without a printing (the name/number bridge,
not TCGdex's own claim), names exactly one card, that card has a plain row and no
holo row, and the label is a plain Holofoil, the product lands on the plain row
marked as an override. Everything else stays `unmapped` with the reason in
`mapping_method`, so the next decision is made from counts rather than a guess.
A product with no matching id is never mapped, and a row a human set to `manual`
or `rejected` is never touched.

An id TCGdex filed under the wrong card is corrected in `bridge_exclusion`, which is
dropped from the candidates before that rule runs. The correction lives beside the
claim rather than replacing it, because the crawl rewrites `card_external_id` on
every import and would restore a deleted row.

Writes go page by page (keyset on `product_id`, one commit per page): the
catalogue crawl runs against the same database, and the single long transaction
that summed up to 200k updates is exactly what starved it before.
"""

from __future__ import annotations

import sqlite3
from collections import Counter
from typing import Any

from packages.adapters.tcgdex import (
    finish_of,
    printing_conflicts,
    variant_finish,
    variant_for_printing,
)
from packages.common import db
from packages.common.log import get_logger

log = get_logger(__name__)

RUN_SOURCE = "tcgdex_meta"

# Products whose printing label is TCGplayer's own (the archive mirrors that catalogue).
TCGPLAYER_SOURCES = frozenset({"tcgcsv_live", "tcgcsv_archive"})

# The id space each market source resolves through.
BRIDGE_SOURCE = {
    "tcgcsv_live": "tcgcsv_live",
    "tcgcsv_archive": "tcgcsv_live",  # the archive mirrors TCGplayer's own ids
    "cardmarket_files": "cardmarket_files",
}

CONFIDENCE_ID = 1.0
CONFIDENCE_BY_PRINTING = 0.8
# The id is authoritative but the product's own label disagrees with the row.
CONFIDENCE_OVERRIDE = 0.6

# Mapping outcomes are written to `mapping_method` verbatim when they are not a
# successful map, so an unmapped row says why it is unmapped.
METHOD = {
    "mapped_id": "id",
    "mapped_by_printing": "id+printing",
    "mapped_with_override": "id+printing-override",
}

PAGE = 5000
IN_CHUNK = 500

SELECT_PAGE = """
SELECT product_id, source_id, external_id, printing, card_key,
       mapping_status, mapping_method
  FROM market_product
 WHERE mapping_status NOT IN ('manual','rejected')
   AND product_id > ?
 ORDER BY product_id
 LIMIT ?
"""

UPDATE_PRODUCT = """
UPDATE market_product
   SET card_key=?, mapping_status=?, mapping_confidence=?, mapping_method=?
 WHERE product_id=?
"""


def resolve(candidates: dict[str, str], printing: str | None) -> tuple[str | None, str, float]:
    """(card_key, outcome, confidence) for one product from its bridge candidates.

    `candidates` maps card_key -> variant. Pure, so the rule is testable without a
    database, and deliberately has no fallback pick: an id that names two rows and
    a printing that names neither is left unmapped.
    """
    if not candidates:
        return None, "no_id_match", 0.0
    if len(candidates) == 1:
        ((key, variant),) = candidates.items()
        if printing and printing_conflicts(printing, variant):
            return None, "printing_conflict", 0.0
        return key, "mapped_id", CONFIDENCE_ID
    if not printing:
        return None, "ambiguous", 0.0
    wanted = variant_for_printing(printing, tuple(sorted(candidates.values())))
    if wanted is None:
        return None, "printing_mismatch", 0.0
    keys = [key for key, variant in candidates.items() if variant == wanted]
    if len(keys) != 1:
        return None, "ambiguous", 0.0
    return keys[0], "mapped_by_printing", CONFIDENCE_BY_PRINTING


def base_row_for_holo(candidates: dict[str, str], printing: str | None) -> str | None:
    """The plain row of a card TCGplayer sells only as a holo product.

    TCGdex's availability flags are the metadata spine, but they are not always
    right about the finish: it files eight Radiant Collection cards (RC1, RC2, RC6,
    RC8, RC9, RC12, RC18, RC23) as `normal` + `reverse` while TCGplayer's whole
    Radiant Collection group (25 products, numbers RC1-RC25) has exactly one
    printing per card and it is "Holofoil". The id still names one card, so the
    product is that card; the card has no holo row to hold it, so it lands on the
    plain row, and `printing_overrides` marks it at 0.6 — never as the plain
    printing's own price.

    The caller only offers ids the bridge recorded *without* a printing, because an
    id TCGdex itself put on a printing has already said which printing it is; this
    rule is for ids matched by the card's number, where TCGplayer's finish is the
    only statement.

    Refused when the id names more than one card (two cards sharing a product is
    exactly the case that must not be guessed) and for reverse or 1st-edition
    labels, which stay mismatches. A card with a `holofoil` row never gets here:
    `resolve` has already mapped the product to it.
    """
    if not candidates or not printing:
        return None
    if finish_of(printing) != "holofoil" or printing_conflicts(printing, "normal"):
        return None
    # Card identity is the key before the variant (`pokemon:en:{set}:{local}:{variant}`),
    # so two rows of one card share it and two different cards do not.
    if len({key.rsplit(":", 1)[0] for key in candidates}) != 1:
        return None
    if "normal" not in candidates.values():
        return None
    return next(key for key, variant in candidates.items() if variant == "normal")


def printing_overrides(label: str | None, variant: str) -> bool:
    """Does the product's own printing label name a different finish than its row?

    True for the pattern foils: TCGdex files a set's pokéball / master ball / cosmos
    reverse under one `reverse` type (the `foil` descriptor is not part of the id
    claim), while TCGplayer sells those products labelled "Holofoil". The id is still
    authoritative — the product is a printing of that card — so it is mapped, but the
    row's variant no longer describes the product, and a price must not be read as the
    card's base printing.
    """
    finish = finish_of(label)
    row = variant_finish(variant)
    return bool(finish and row and finish != row)


def map_products(conn: sqlite3.Connection, *, dry_run: bool = False) -> dict[str, Any]:
    """Map every eligible product. Idempotent; a re-run writes nothing new."""
    if dry_run:
        return _map(conn, write=False)
    with db.ingestion_run(conn, RUN_SOURCE, "map.market_products") as run:
        result = _map(conn, write=True, run_id=run["run_id"])
        run["rows_loaded"] = result["mapped"]
        run["rows_rejected"] = result["unmapped"]
    log.info("mapping: %s", result["outcomes"])
    return result


def run_market_mapping(conn: sqlite3.Connection) -> dict[str, Any]:
    """Scheduler entry point.

    Mapping used to run only when somebody typed the script, so every set the crawl
    imported afterwards sat with its products unmapped until a human noticed. The
    nightly order is now: capture, map, bars, signals.
    """
    return map_products(conn)


def _map(
    conn: sqlite3.Connection, *, write: bool, run_id: int | None = None
) -> dict[str, Any]:
    outcomes: Counter[str] = Counter()
    per_source: dict[str, Counter[str]] = {}
    mapped = unmapped = updated = overrides = 0
    last = ""

    while True:
        page = conn.execute(SELECT_PAGE, (last, PAGE)).fetchall()
        if not page:
            break
        last = str(page[-1]["product_id"])
        bridge_rows, labelled = _candidates(
            conn, {row["external_id"] for row in page}
        )

        for row in page:
            source_id = str(row["source_id"])
            bridge_source = BRIDGE_SOURCE.get(source_id)
            if bridge_source is None:
                outcome = "unsupported_source"
                card, confidence = None, 0.0
            else:
                candidates = bridge_rows.get((bridge_source, row["external_id"]), {})
                card, outcome, confidence = resolve(candidates, row["printing"])
                if (
                    card is None
                    and outcome == "printing_mismatch"
                    and source_id in TCGPLAYER_SOURCES
                    and (bridge_source, row["external_id"]) not in labelled
                ):
                    # A holo-only card TCGdex files as plain: the id was matched by
                    # number (no printing claim), names one card and the product's
                    # finish is absent from its rows, so the base row holds it,
                    # flagged below as an override.
                    card = base_row_for_holo(candidates, row["printing"])
                    if card is not None:
                        outcome, confidence = "mapped_with_override", CONFIDENCE_OVERRIDE
                # The id names the card, but the product's own label names another
                # finish: map it and say so, rather than reading its price as the
                # card's base printing.
                if card is not None and printing_overrides(
                    row["printing"], candidates.get(card, "")
                ):
                    outcome, confidence = "mapped_with_override", CONFIDENCE_OVERRIDE
            outcomes[outcome] += 1
            per_source.setdefault(source_id, Counter())[outcome] += 1
            if card is None:
                unmapped += 1
            else:
                mapped += 1
                if outcome == "mapped_with_override":
                    overrides += 1
            if not write:
                continue

            status = "mapped" if card else "unmapped"
            method = METHOD.get(outcome, outcome)
            if (row["card_key"], row["mapping_status"], row["mapping_method"]) == (
                card,
                status,
                method,
            ):
                continue
            conn.execute(UPDATE_PRODUCT, (card, status, confidence, method, row["product_id"]))
            updated += 1

        if write:
            conn.commit()

    if write and overrides and run_id is not None:
        # One row per run, not one per product: this is a property of how the two
        # marketplaces label printings, and 2,301 rows saying it would bury the
        # ledger that /system/data-quality has to read.
        db.record_issue(
            conn,
            severity="info",
            kind="printing_override",
            run_id=run_id,
            detail=(
                f"{overrides:,} product(s) are mapped by id to a card row whose printing "
                f"differs from the product's own label (pattern foils: TCGdex files a "
                f"set's pok\u00e9ball / master ball / cosmos reverse under one 'reverse' "
                f"printing). Recorded at confidence {CONFIDENCE_OVERRIDE} so they are not "
                f"read as the card's base printing"
            ),
        )
        conn.commit()

    return {
        "mapped": mapped,
        "unmapped": unmapped,
        "updated": updated,
        "overrides": overrides,
        "outcomes": dict(outcomes),
        "per_source": {source: dict(counts) for source, counts in per_source.items()},
    }


def _candidates(
    conn: sqlite3.Connection, external_ids: set[str]
) -> tuple[dict[tuple[str, str], dict[str, str]], set[tuple[str, str]]]:
    """({(bridge source, id): {card_key: variant}}, ids the bridge labelled) for one page.

    The second set is the ids whose bridge row carries a printing: TCGdex stated which
    printing that product is, so the mapper's own rules decide it. An id the
    name/number bridge added has no printing, and only those are offered to the
    holo-only fallback.
    """
    found: dict[tuple[str, str], dict[str, str]] = {}
    labelled: set[tuple[str, str]] = set()
    ids = sorted(external_ids)
    for start in range(0, len(ids), IN_CHUNK):
        chunk = ids[start:start + IN_CHUNK]
        marks = ",".join("?" * len(chunk))
        for row in conn.execute(
            f"""SELECT e.source_id, e.external_id, e.card_key, c.variant, e.printing
                  FROM card_external_id e
                  JOIN card c ON c.card_key = e.card_key
                 WHERE e.external_id IN ({marks})
                   AND NOT EXISTS (SELECT 1 FROM bridge_exclusion x
                                    WHERE x.source_id = e.source_id
                                      AND x.external_id = e.external_id
                                      AND x.card_key = e.card_key)""",
            chunk,
        ):
            key = (row["source_id"], row["external_id"])
            found.setdefault(key, {})[row["card_key"]] = row["variant"]
            if row["printing"] is not None:
                labelled.add(key)
    return found, labelled


def mapping_report(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """Current mapping state by source, status and method. Read-only."""
    return [
        {"source_id": row[0], "status": row[1], "method": row[2], "n": int(row[3])}
        for row in conn.execute(
            """SELECT source_id, mapping_status, COALESCE(mapping_method,'-'), COUNT(*)
                 FROM market_product
                GROUP BY 1, 2, 3
                ORDER BY 1, 2, 4 DESC"""
        )
    ]
