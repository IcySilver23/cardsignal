"""Read PriceCharting's value per grade for cards the site already prices. No key needed.

    .venv/Scripts/python.exe scripts/fetch_graded_quotes.py --limit 20
    .venv/Scripts/python.exe scripts/fetch_graded_quotes.py --card pokemon:en:sv03.5:199:normal
    .venv/Scripts/python.exe scripts/fetch_graded_quotes.py --limit 5 --dry-run
    .venv/Scripts/python.exe scripts/fetch_graded_quotes.py --limit 40000 --workers 6

One page per card, no account and no quota. The page gives a current value for Ungraded,
Grade 7, Grade 8, Grade 9, Grade 9.5 and PSA 10. Those are PriceCharting's valuations,
not sales, so they are stored as quotes and the card page labels them as such; a sale from
`fetch_graded_prices.py` always wins over a quote for the same grade.

Cards are chosen by the raw price the site holds, most expensive first, skipping any card
whose quote was read inside `--days`. When several pages carry the card's name and number,
the card's variant chooses one among the printings, and the page's own heading is then read
back to check it names that printing; the pick is stored with the quotes so the card page
can say how it was made. When the card's set is mapped to its PriceCharting set
(`pricecharting_set`, built by `scripts/map_pricecharting_sets.py`), only pages under that
set are candidates, so a card is never read from another set's page. A page whose heading
names a different card number, or names a set we hold that is not this card's set, is
refused and counted, never stored. The reason for a refusal is written to
`graded_quote_refusal` (kind, sentence, the pages it matched, the day) and not only to
the log, so the card page can name it.

`--workers N` reads N pages at once, each worker keeping the source's own pause between
its requests. A page takes about 0.8 s and the pause is 1.5 s, so one worker reads about
one card every 2.3 s (21 hours for 32,000 cards) and six workers about 2.6 a second
(3.5 hours). Each worker has its own database connection, and a write is one card, so
the workers do not wait on each other. A page that answers 429 or 5xx is retried with a
wait, so a burst that is too fast slows the run instead of losing cards.

Output is ASCII only: the Windows console is cp1252.
"""

from __future__ import annotations

import argparse
import json
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from packages.common import db  # noqa: E402
from services.workers import graded_quotes  # noqa: E402

CANDIDATES = """
SELECT c.card_key, c.name, c.local_id, c.variant, c.set_id, c.lang,
       s.printed_total, s.name AS set_name, cs.price AS raw_price
  FROM card_signal cs
  JOIN card c ON c.card_key = cs.card_key
  LEFT JOIN card_set s ON s.set_id = c.set_id AND s.lang = c.lang
 WHERE cs.price >= ?
   {excluded}
   AND NOT EXISTS (
         SELECT 1 FROM graded_quote q
          WHERE q.card_key = c.card_key
            AND q.source_id = 'pricecharting_web'
            AND q.observed_on >= date('now', ?))
 ORDER BY cs.price DESC, c.card_key
 LIMIT ?
"""

# `--retry-refused` reads the cards whose last read was refused, so a fix to the matching
# can be tried on exactly those cards instead of waiting for them to come round again.
RETRY = """
SELECT c.card_key, c.name, c.local_id, c.variant, c.set_id, c.lang,
       s.printed_total, s.name AS set_name, cs.price AS raw_price
  FROM graded_quote_refusal r
  JOIN card c ON c.card_key = r.card_key
  LEFT JOIN card_set s ON s.set_id = c.set_id AND s.lang = c.lang
  LEFT JOIN card_signal cs ON cs.card_key = r.card_key
 WHERE r.source_id = 'pricecharting_web'
   AND (? IS NULL OR r.reason_kind = ?)
 ORDER BY r.attempted_on DESC, c.card_key
 LIMIT ?
"""


def card_row(conn, card_key: str) -> dict | None:
    row = conn.execute(
        """SELECT c.card_key, c.name, c.local_id, c.variant, c.set_id, c.lang,
                  s.printed_total, s.name AS set_name
             FROM card c
             LEFT JOIN card_set s ON s.set_id = c.set_id AND s.lang = c.lang
            WHERE c.card_key = ?""",
        (card_key,),
    ).fetchone()
    return dict(row) if row else None


def read_card(
    conn,
    card: dict,
    set_slugs: dict,
    catalogue: set[str],
    *,
    dry_run: bool,
    session=None,
) -> tuple[dict, int, str]:
    """Read one card and store what the page says. Returns (report entry, written, log line)."""
    set_slug = set_slugs.get((card.get("set_id"), card.get("lang")))
    try:
        page = graded_quotes.fetch_page(
            card, session=session, set_slug=set_slug, catalogue=catalogue
        )
        url, html = page
    except graded_quotes.NoPage as exc:
        # The reason is a fact about the card, so it goes to the database as well as
        # the log: the card page has to be able to say why no guide value is shown.
        if not dry_run:
            graded_quotes.record_refusal(conn, card, exc)
        # The kind goes in the log beside the sentence, so a line can be read back
        # without the kind being guessed from its wording.
        return (
            {"card_key": card["card_key"], "refused": str(exc)},
            0,
            f"{card['card_key']}: refused [{exc.kind}] - {exc}",
        )
    quotes = graded_quotes.to_quotes(card, html, url, picked_by=page.picked_by)
    result = graded_quotes.store(conn, quotes, dry_run=dry_run)
    if not dry_run:
        # A card that has a value now must not keep the reason it once had none.
        graded_quotes.clear_refusal(conn, card["card_key"])
    summary = ", ".join(f"{q['label']} ${q['value']:,.2f}" for q in quotes) or "no grade value"
    # A page chosen by printing is said so in the log: it is the one pick a reader
    # cannot check from the card's name and number alone.
    how = (
        f" [page picked by {page.picked_by}: {url.rsplit('/', 1)[-1]}]"
        if page.picked_by != "search"
        else ""
    )
    how += f" [set {set_slug}]" if set_slug else ""
    return (
        {
            "card_key": card["card_key"],
            "url": url,
            "picked_by": page.picked_by,
            "set_slug": set_slug,
            "quotes": [
                {"label": q["label"], "value": q["value"], "currency": q["currency"]}
                for q in quotes
            ],
        },
        result["written"],
        f"{card['card_key']}: {summary}{how}",
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Read PriceCharting grade values")
    parser.add_argument("--card", action="append", default=[], help="card_key (repeatable)")
    parser.add_argument("--limit", type=int, default=20, help="cards to read (default 20)")
    parser.add_argument("--days", type=int, default=7, help="re-read a card after this many days")
    parser.add_argument("--min-price", type=float, default=0.0, help="skip cheaper raw cards")
    parser.add_argument(
        "--exclude-variant",
        action="append",
        default=[],
        help="skip this printing, e.g. reverse_holofoil (repeatable)",
    )
    parser.add_argument("--dry-run", action="store_true", help="read and parse, write nothing")
    parser.add_argument(
        "--retry-refused",
        action="store_true",
        help="read the cards whose last read was refused, instead of the most valuable",
    )
    parser.add_argument(
        "--kind",
        choices=list(graded_quotes.NoPage.KINDS),
        default=None,
        help="with --retry-refused, retry only this kind of refusal",
    )
    parser.add_argument("--no-pause", action="store_true", help="do not wait between pages")
    parser.add_argument(
        "--pause",
        type=float,
        default=None,
        help="seconds each worker waits between its pages (default: the source's rate)",
    )
    parser.add_argument(
        "--workers",
        type=int,
        default=1,
        help="pages read at once, each keeping the source's pause (default 1)",
    )
    parser.add_argument("--db", default=None, help="database to write")
    parser.add_argument("--json", action="store_true", help="print the report as JSON")
    args = parser.parse_args(argv)

    db_path = Path(args.db) if args.db else None
    conn = db.connect(db_path)
    db.apply_migrations(conn)
    db.sync_sources(conn)

    if args.card:
        cards = [row for key in args.card if (row := card_row(conn, key))]
        for key in args.card:
            if not card_row(conn, key):
                print(f"no card with key {key!r}")
    elif args.retry_refused:
        cards = [
            dict(row)
            for row in conn.execute(RETRY, (args.kind, args.kind, max(1, args.limit)))
        ]
    else:
        excluded = [variant for variant in args.exclude_variant if variant]
        sql = CANDIDATES.format(
            excluded=(
                f"AND c.variant NOT IN ({', '.join('?' for _ in excluded)})"
                if excluded
                else ""
            )
        )
        cards = [
            dict(row)
            for row in conn.execute(
                sql,
                (
                    args.min_price,
                    *excluded,
                    f"-{max(1, args.days)} days",
                    max(1, args.limit),
                ),
            )
        ]
    cards = cards[: max(1, args.limit)]

    # Our set mapped to its PriceCharting set (migration 018): a card is then read only
    # from a page under that set, not from any page that happens to carry the set's words.
    set_slugs = {
        (row["set_id"], row["lang"]): row["slug"]
        for row in conn.execute("SELECT set_id, lang, slug FROM pricecharting_set")
    }
    # Every set name we hold, for the sets with no mapping row: their pages keep the word
    # rule, so a page whose heading names another set we hold is refused instead.
    catalogue = graded_quotes.catalogue_set_names(conn)

    workers = max(1, min(8, args.workers))
    report: dict = {"cards": [], "written": 0, "refused": 0}
    started = time.monotonic()
    done = 0
    lock = threading.Lock()
    local = threading.local()
    pause = args.pause

    def worker_session():
        """One HTTP session per worker, so connections are reused between pages."""
        if not hasattr(local, "session"):
            local.session = requests.Session()
        return local.session

    def worker_conn():
        """One connection per worker thread: SQLite connections are not shared."""
        if not hasattr(local, "conn"):
            local.conn = db.connect(db_path)
        return local.conn

    def run(index: int, card: dict) -> tuple[int, dict, int, str]:
        entry, written, line = read_card(
            worker_conn(), card, set_slugs, catalogue, dry_run=args.dry_run,
            session=worker_session(),
        )
        if not args.no_pause:
            if pause is None:
                graded_quotes.pause_between_requests()
            else:
                time.sleep(max(0.0, pause))
        return index, entry, written, line

    if workers == 1:
        for index, card in enumerate(cards):
            _, entry, written, line = run(index, card)
            report["cards"].append(entry)
            report["written"] += written
            report["refused"] += 1 if "refused" in entry else 0
            print(line, flush=True)
    else:
        print(
            f"reading {len(cards)} cards with {workers} workers "
            f"(about {workers / 2.3:.1f} cards a second)",
            flush=True,
        )
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [pool.submit(run, index, card) for index, card in enumerate(cards)]
            for future in as_completed(futures):
                index, entry, written, line = future.result()
                with lock:
                    report["cards"].append((index, entry))
                    report["written"] += written
                    report["refused"] += 1 if "refused" in entry else 0
                    done += 1
                    if done % 25 == 0 or done == len(cards):
                        elapsed = time.monotonic() - started
                        rate = done / elapsed if elapsed else 0.0
                        left = (len(cards) - done) / rate if rate else 0.0
                        print(
                            f"[{done}/{len(cards)}] {rate:.1f} cards/s, "
                            f"{report['written']} values written, {report['refused']} refused, "
                            f"about {left / 60:.0f} min left",
                            flush=True,
                        )
        # The report keeps the order the cards were chosen in, not the order they finished.
        report["cards"] = [entry for _, entry in sorted(report["cards"], key=lambda p: p[0])]

    conn.close()
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(
            f"\n{report['written']} quote(s) written, {report['refused']} page(s) refused"
            + (" (dry run: nothing written)" if args.dry_run else "")
        )
        if graded_quotes.HTTP_BACKOFFS:
            waits = ", ".join(
                f"{code} x{count}" for code, count in sorted(graded_quotes.HTTP_BACKOFFS.items())
            )
            print(f"the site asked us to slow down: {waits}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
