"""Catalogue import: TCGdex sets -> cards -> variants, plus the id bridge.

The crawl is ~24k card requests against a free API that throttles under burst, so
it is resumable *per set*: `catalogue_fetch` records what finished, and a set that
was already loaded ok is skipped unless --refresh is passed. A run interrupted
halfway resumes where it stopped instead of starting over.

Set metadata is fetched for every set first (one request each, ~217), because the
set index carries no release date; that pass is also what lets a bounded crawl
take the newest sets first instead of an alphabetical slice of 2011 promos.

Writes commit before *every* card fetch, not per set and not per batch. A request
takes about a second and a 503 retry chain takes tens of seconds; holding a write
transaction across it blocks the nightly capture and the archive backfill
(observed: `database is locked`, which cost 49 archive days on the first pass).

The other direction matters too: the archive backfill holds its own write lock for
minutes, so every write here goes through `db.retry_locked`, which waits it out
with backoff. Without that a single lock outlasting the 30s busy timeout ended an
hours-long crawl mid-run (2026-12-07: the run died at 73 of 221 sets, and nothing
restarted it).

Every set writes a progress line to `data/logs/catalogue.log` when it starts and
when it finishes (cards, failures, running totals, elapsed and remaining time), so
an eight-hour crawl can be watched with `tail -f` instead of guessed at.

Nothing here maps prices to cards. `market_product.card_key` stays NULL and
`mapping_status` stays 'unmapped'; this phase only makes the mapping possible by
recording which marketplace product ids each printing carries.

Digital-only sets are refused. TCGdex also indexes Pokémon TCG Pocket, whose cards
exist only inside an app: they cannot be owned, no marketplace prices them, and a
catalogue that lists them can only ever show an invented price beside them.
"""

from __future__ import annotations

import re
import sqlite3
import time
from collections import Counter
from typing import Any

from packages.adapters.tcgdex import (
    CardBrief,
    CardEntry,
    SetRow,
    TcgdexMeta,
    parse_card,
    parse_set,
)
from packages.common import db
from packages.common.log import get_logger
from packages.common.timeutil import utcnow_iso

log = get_logger(__name__)

SOURCE_ID = "tcgdex_meta"
DEFAULT_LANG = "en"
GAME_ID = "pokemon"

# Marketplace sources that share another source's id space. The TCGCSV archive
# publishes TCGplayer's own product ids, and the bridge records those under the
# live source, so joining archive rows on their own source_id found nothing and
# reported 0.0% coverage of every archived product.
BRIDGE_SOURCE_FOR: dict[str, str] = {"tcgcsv_archive": "tcgcsv_live"}

UPSERT_SET = """
INSERT INTO card_set
  (set_id, game_id, lang, name, series, printed_total, total, release_date,
   release_date_source, symbol_url, logo_url, metadata_source, updated_at, abbreviation)
VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)
ON CONFLICT(set_id, lang) DO UPDATE SET
  name=excluded.name, series=excluded.series, printed_total=excluded.printed_total,
  total=excluded.total, release_date=excluded.release_date,
  release_date_source=excluded.release_date_source, symbol_url=excluded.symbol_url,
  logo_url=excluded.logo_url, abbreviation=excluded.abbreviation,
  updated_at=excluded.updated_at
"""

UPSERT_CARD = """
INSERT INTO card
  (card_key, game_id, set_id, lang, local_id, name, variant, stamp, rarity, illustrator,
   supertype, subtypes, national_pokedex_numbers, image_url, image_url_large,
   regulation_mark, metadata_source, metadata_confidence, language_of_printing,
   created_at, updated_at)
VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
ON CONFLICT(card_key) DO UPDATE SET
  name=excluded.name, stamp=excluded.stamp, rarity=excluded.rarity,
  illustrator=excluded.illustrator, supertype=excluded.supertype,
  subtypes=excluded.subtypes, national_pokedex_numbers=excluded.national_pokedex_numbers,
  image_url=excluded.image_url, image_url_large=excluded.image_url_large,
  regulation_mark=excluded.regulation_mark, updated_at=excluded.updated_at
"""

INSERT_EXTERNAL = """
INSERT OR IGNORE INTO card_external_id (card_key, source_id, external_id, printing, observed_at)
VALUES (?,?,?,?,?)
"""

UPSERT_FETCH = """
INSERT INTO catalogue_fetch
  (set_id, lang, status, cards_total, cards_loaded, cards_failed, fetched_at, error)
VALUES (?,?,?,?,?,?,?,?)
ON CONFLICT(set_id, lang) DO UPDATE SET
  status=excluded.status, cards_total=excluded.cards_total,
  cards_loaded=excluded.cards_loaded, cards_failed=excluded.cards_failed,
  fetched_at=excluded.fetched_at, error=excluded.error
"""


def import_catalogue(
    conn: sqlite3.Connection,
    *,
    client: Any | None = None,
    lang: str = DEFAULT_LANG,
    only_sets: list[str] | None = None,
    limit: int | None = None,
    with_cards: bool = True,
    refresh: bool = False,
    newest_first: bool = True,
    progress_every: int = 1,
) -> dict[str, Any]:
    """Import the TCGdex catalogue. Idempotent; safe to re-run and to interrupt."""
    client = client or TcgdexMeta()
    totals: Counter[str] = Counter()
    # Present in every return value and progress line, including a run where no id
    # was ambiguous; otherwise a zero looks like the key being forgotten.
    totals["ids_unplaced"] = 0
    totals["ids_shared"] = 0

    with db.ingestion_run(conn, SOURCE_ID, "import.tcgdex_catalogue") as run:
        run_id = run["run_id"]
        wanted = {s.lower() for s in only_sets} if only_sets else None

        # Pass 1: set metadata. The index has no release date or abbreviation, so
        # each set needs its detail payload before the crawl order can be decided.
        sets: list[SetRow] = []
        for doc in client.sets():
            set_id = str(doc.get("id") or "")
            if not set_id or (wanted is not None and set_id.lower() not in wanted):
                continue
            if digital_only(set_id):
                totals["sets_digital_only"] += 1
                continue
            # A finished set needs neither its detail nor its cards again; on a
            # resumed run that turns a 221-request pass into a couple of requests.
            if not refresh:
                state = _fetch_state(conn, set_id, lang)
                if state is not None and state["status"] == "ok":
                    totals["sets_skipped"] += 1
                    continue
            try:
                row = parse_set(client.set_detail(set_id), lang)
            except Exception as exc:  # noqa: BLE001 - one flaky set must not kill the crawl
                totals["sets_failed"] += 1
                _record(
                    conn,
                    kind="tcgdex_set_failed",
                    detail=f"{set_id}: {type(exc).__name__}: {exc}",
                    run_id=run_id,
                )
                continue
            if digital_only(row.set_id, row.series):
                totals["sets_digital_only"] += 1
                continue
            _upsert_set(conn, row)
            sets.append(row)
            totals["sets"] += 1
            if progress_every and totals["sets"] % 25 == 0:
                log.info(
                    "catalogue metadata pass: %s sets so far (last: %s)",
                    totals["sets"], set_id,
                )

        sets.sort(key=lambda s: (s.release_date or "", s.set_id), reverse=newest_first)
        if limit:
            sets = sets[:limit]
        totals["sets_selected"] = len(sets)

        # Pass 2: cards, newest sets first, skipping sets already imported ok.
        started = time.monotonic()
        for index, set_row in enumerate(sets, 1):
            if not with_cards:
                continue
            if progress_every and (index - 1) % progress_every == 0:
                log.info(
                    "catalogue set %s/%s starting: %s \"%s\" (%s cards queued)",
                    index, len(sets), set_row.set_id, set_row.name, len(set_row.cards),
                )
            cards_before, failed_before = totals["card_docs"], totals["failed"]
            _import_cards(conn, client, set_row, lang, run_id, totals)
            totals["sets_done"] += 1

            if progress_every and index % progress_every == 0:
                elapsed = time.monotonic() - started
                per_set = elapsed / index
                log.info(
                    "catalogue %s/%s sets done: %s +%s cards, +%s failed | total %s docs, "
                    "%s variant rows, %s ids (%s shared, %s unplaced) | %s elapsed, ~%s left",
                    index, len(sets), set_row.set_id,
                    totals["card_docs"] - cards_before, totals["failed"] - failed_before,
                    totals["card_docs"], totals["card_rows"], totals["external_ids"],
                    totals["ids_shared"], totals["ids_unplaced"], _duration(elapsed),
                    _duration(per_set * (len(sets) - index)),
                )

        run["rows_fetched"] = totals["card_docs"]
        run["rows_loaded"] = totals["card_rows"]
        run["rows_rejected"] = totals["failed"] + totals["sets_failed"]
        if totals["failed"] or totals["sets_failed"]:
            run["status"] = "partial"
    log.info("catalogue import: %s", dict(totals))
    return dict(totals)


def _import_cards(
    conn: sqlite3.Connection,
    client: Any,
    set_row: SetRow,
    lang: str,
    run_id: int,
    totals: Counter[str],
) -> None:
    briefs: tuple[CardBrief, ...] = set_row.cards
    loaded = failed = 0
    now = utcnow_iso()

    for brief in briefs:
        # Release the write lock before the network wait. The fetch below is ~1s and
        # a 503 retry chain is tens of seconds, so a transaction held across it keeps
        # every other writer — the archive backfill, the daily capture — waiting on
        # this crawl. Committing a card's writes costs a WAL append, nothing more.
        db.retry_locked(conn.commit, what=f"catalogue commit before {brief.card_id}")
        try:
            entry = parse_card(client.card(brief.card_id), lang)
        except Exception as exc:  # noqa: BLE001 - one card must not kill the set
            failed += 1
            _record(
                conn,
                kind="tcgdex_card_failed",
                detail=f"{brief.card_id}: {type(exc).__name__}: {exc}",
                run_id=run_id,
            )
            continue

        totals["card_docs"] += 1
        rows, ids, unplaced, shared = _write_card(conn, entry, now)
        loaded += rows
        totals["card_rows"] += rows
        totals["external_ids"] += ids
        totals["ids_unplaced"] += unplaced
        totals["ids_shared"] += shared
        totals["cards"] += 1

    def finish() -> None:
        try:
            conn.execute(
                UPSERT_FETCH,
                (
                    set_row.set_id,
                    lang,
                    "ok" if not failed else "partial",
                    len(briefs),
                    loaded,
                    failed,
                    now,
                    None if not failed else f"{failed} card(s) failed",
                ),
            )
            conn.commit()
        except sqlite3.OperationalError:
            conn.rollback()
            raise

    db.retry_locked(finish, what=f"catalogue set {set_row.set_id} state")
    totals["failed"] += failed


def _write_card(conn: sqlite3.Connection, entry: CardEntry, now: str) -> tuple[int, int, int, int]:
    """Write one card's rows and marketplace ids: (rows, ids, unplaced, shared).

    The whole burst is one replayable unit. Every statement in it is an upsert or
    an `INSERT OR IGNORE`, so a burst rolled back after a lock can simply be
    rewritten — and rolling it back keeps a half-written card out of the database
    while the retry waits.
    """

    def write() -> tuple[int, int, int, int]:
        rows = ids = unplaced = 0
        for card in entry.cards:
            conn.execute(
                UPSERT_CARD,
                (
                    card.card_key, GAME_ID, card.set_id, card.lang, card.local_id,
                    card.name, card.variant, card.stamp, card.rarity, card.illustrator,
                    card.supertype, card.subtypes, card.pokedex, card.image_url,
                    card.image_url_large, card.regulation_mark, SOURCE_ID, 1.0,
                    card.lang, now, now,
                ),
            )
            rows += 1
        rows_per_id: dict[tuple[str, str], set[str]] = {}
        for external in entry.externals:
            if external.card_key is None:
                # The payload names the id but claims only finishes this card does
                # not carry. Counted, never guessed onto a row.
                unplaced += 1
                continue
            conn.execute(
                INSERT_EXTERNAL,
                (external.card_key, external.source_id, external.external_id,
                 external.printing, now),
            )
            ids += 1
            rows_per_id.setdefault((external.source_id, external.external_id), set()).add(
                external.card_key
            )
        conn.commit()
        # One product stated for two printings: recorded on both, and counted so the
        # mapping step knows which products need `printing` to break the tie.
        shared = sum(1 for keys in rows_per_id.values() if len(keys) > 1)
        return rows, ids, unplaced, shared

    def attempt() -> tuple[int, int, int, int]:
        try:
            return write()
        except sqlite3.OperationalError:
            conn.rollback()
            raise

    return db.retry_locked(attempt, what="catalogue card write")


def _record(conn: sqlite3.Connection, *, kind: str, detail: str, run_id: int) -> None:
    """Record a per-card or per-set failure without letting a lock end the crawl."""

    def write() -> None:
        try:
            db.record_issue(
                conn,
                severity="warn",
                kind=kind,
                detail=detail,
                run_id=run_id,
                source_id=SOURCE_ID,
            )
            conn.commit()
        except sqlite3.OperationalError:
            conn.rollback()
            raise

    db.retry_locked(write, what=f"catalogue issue {kind}")


# Sets that exist only inside an app. Pokémon TCG Pocket ids are a letter plus a
# digit (A1, A2b, B1...), while physical set ids are lowercase series codes
# (sv03.5, swsh1, base1). The id check catches a set whose detail has not been
# fetched yet; the series check catches one that would slip a new letter past it.
POCKET_SERIES = "Pokémon TCG Pocket"
POCKET_SET_ID = re.compile(r"^[AB]\d")


def digital_only(set_id: str, series: str | None = None) -> bool:
    """True for a set whose cards cannot be bought, graded or priced."""
    by_id = bool(POCKET_SET_ID.match(set_id or ""))
    by_series = (series or "").strip().casefold() == POCKET_SERIES.casefold()
    return by_id or by_series


def _upsert_set(conn: sqlite3.Connection, row: SetRow) -> None:
    def write() -> None:
        try:
            conn.execute(
                UPSERT_SET,
                (
                    row.set_id, GAME_ID, row.lang, row.name, row.series, row.printed_total,
                    row.total, row.release_date, SOURCE_ID if row.release_date else None,
                    row.symbol_url, row.logo_url, SOURCE_ID, utcnow_iso(), row.abbreviation,
                ),
            )
            conn.execute(
                "INSERT OR IGNORE INTO catalogue_fetch (set_id, lang, status, fetched_at) "
                "VALUES (?,?,'pending',?)",
                (row.set_id, row.lang, utcnow_iso()),
            )
            conn.commit()
        except sqlite3.OperationalError:
            conn.rollback()
            raise

    db.retry_locked(write, what=f"catalogue set {row.set_id}")


def _duration(seconds: float) -> str:
    """'4m', '1h 07m' — enough to judge whether a crawl is alive and how long it has."""
    minutes = max(0, round(seconds / 60))
    return f"{minutes}m" if minutes < 60 else f"{minutes // 60}h {minutes % 60:02d}m"


def _fetch_state(conn: sqlite3.Connection, set_id: str, lang: str) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM catalogue_fetch WHERE set_id=? AND lang=?", (set_id, lang)
    ).fetchone()


def coverage(conn: sqlite3.Connection) -> dict[str, Any]:
    """What the imported catalogue covers, measured against what we hold."""

    def scalar(sql: str, *params: Any) -> int:
        row = conn.execute(sql, params).fetchone()
        return int(row[0]) if row and row[0] is not None else 0

    variants = {
        row["variant"]: int(row["n"])
        for row in conn.execute("SELECT variant, COUNT(*) AS n FROM card GROUP BY variant")
    }
    externals = {
        row["source_id"]: int(row["n"])
        for row in conn.execute(
            "SELECT source_id, COUNT(*) AS n FROM card_external_id GROUP BY source_id"
        )
    }
    card_identity = "card.set_id || ':' || card.lang || ':' || card.local_id"
    market: dict[str, dict[str, Any]] = {}
    for row in conn.execute(
        """SELECT source_id, COUNT(*) AS total FROM market_product
            GROUP BY source_id ORDER BY source_id"""
    ):
        source_id = str(row["source_id"])
        bridge = BRIDGE_SOURCE_FOR.get(source_id, source_id)
        market[source_id] = {
            "total": int(row["total"]),
            "matched": scalar(
                """SELECT COUNT(*) FROM market_product m
                    WHERE m.source_id = ?
                      AND EXISTS (SELECT 1 FROM card_external_id e
                                   WHERE e.source_id = ?
                                     AND e.external_id = m.external_id)""",
                source_id,
                bridge,
            ),
            "bridge": bridge,
        }
    return {
        "sets": scalar("SELECT COUNT(*) FROM card_set"),
        "sets_ok": scalar("SELECT COUNT(*) FROM catalogue_fetch WHERE status='ok'"),
        "sets_unfinished": scalar(
            "SELECT COUNT(*) FROM catalogue_fetch WHERE status IN ('pending','partial','failed')"
        ),
        "cards": scalar(f"SELECT COUNT(DISTINCT {card_identity}) FROM card"),
        "card_rows": scalar("SELECT COUNT(*) FROM card"),
        # Distinct cards, not rows: each bridge row hangs off the variant it belongs
        # to, so counting card_key would count variants instead.
        "cards_with_tcgplayer_id": scalar(
            f"""SELECT COUNT(DISTINCT {card_identity}) FROM card
                  JOIN card_external_id e ON e.card_key = card.card_key
                 WHERE e.source_id = 'tcgcsv_live'"""
        ),
        "cards_with_cardmarket_id": scalar(
            f"""SELECT COUNT(DISTINCT {card_identity}) FROM card
                  JOIN card_external_id e ON e.card_key = card.card_key
                 WHERE e.source_id = 'cardmarket_files'"""
        ),
        "variants": variants,
        "external_ids": externals,
        "market": market,
    }
