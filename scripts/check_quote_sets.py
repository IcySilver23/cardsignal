"""Find guide values whose stored page sits under another set, and read those cards again.

    .venv/Scripts/python.exe scripts/check_quote_sets.py
    .venv/Scripts/python.exe scripts/check_quote_sets.py --refetch --limit 50
    .venv/Scripts/python.exe scripts/check_quote_sets.py --json

Every guide value names the page it came from, and a PriceCharting page's address starts
with the set it belongs to: `/game/<set-slug>/<card-slug>`. Before the set mapping existed
the reader accepted any page whose path carried the words of our set name, so
`pokemon-base-set-2` could answer for `Base Set`. Each stored page is now compared to the
set it should be under (`pricecharting_set`, built by `scripts/map_pricecharting_sets.py`).

A set with no mapping row has no set path to compare, so its stored page is read and the
page's own heading decides (`--headings`): a heading that names a set we hold and not this
card's set is another set's page.

`--refetch` reads those cards again through the reader, which only accepts a page under the
mapped set. The card's old rows are deleted first, so a re-read that finds no page leaves a
refusal and no numbers, not another set's numbers under this card.

Output is ASCII only: the Windows console is cp1252.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from packages.common import db  # noqa: E402
from scripts.map_pricecharting_sets import set_slug_in_url  # noqa: E402
from services.workers import graded_quotes  # noqa: E402

READ = """
SELECT q.card_key, q.source_url, COUNT(*) AS rows,
       c.name, c.local_id, c.variant, c.set_id, c.lang, s.name AS set_name
  FROM graded_quote q
  JOIN card c ON c.card_key = q.card_key
  LEFT JOIN card_set s ON s.set_id = c.set_id AND s.lang = c.lang
 WHERE q.source_id = 'pricecharting_web'
 GROUP BY q.card_key, q.source_url
 ORDER BY q.card_key
"""

DELETE = "DELETE FROM graded_quote WHERE card_key = ? AND source_id = ?"


def verdict(row: dict, mapped: dict[tuple[str, str], str]) -> str:
    """Where this stored page stands against the set it should be under.

    `same_set` is a page under the mapped set, `other_set` is a page under some other set
    and the card is read again, `unmapped_set` is a set with no mapping row (nothing can
    say which page is right for it), and `no_path` is an address with no set in it.
    """
    slug = set_slug_in_url(row["source_url"])
    wanted = mapped.get((row["set_id"], row["lang"]))
    if not slug:
        return "no_path"
    if not wanted:
        return "unmapped_set"
    return "same_set" if slug.lower() == str(wanted).lower() else "other_set"


def heading_verdict(page_set: str, our_set: str, catalogue: set[str]) -> str:
    """Where a stored page's own heading puts the card, against the set it should be in.

    `same_set` is a heading that names this card's set, `another_set` is a heading that
    names a different set we hold, `other_name` is a name we do not hold (PriceCharting's
    own name for the set, which only the word rule can judge) and `no_heading` is a page
    whose heading names no set at all.
    """
    if not page_set or not our_set:
        return "no_heading"
    if graded_quotes.set_names_match(page_set, our_set):
        return "same_set"
    if graded_quotes.compact_set_name(page_set) in catalogue:
        return "another_set"
    return "other_name"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Check that each guide value's page is under the card's set"
    )
    parser.add_argument(
        "--refetch", action="store_true", help="read the cards under another set again"
    )
    parser.add_argument(
        "--headings",
        action="store_true",
        help="read the stored page of each card in a set with no mapping",
    )
    parser.add_argument("--limit", type=int, default=0, help="cards to read again (0 = all)")
    parser.add_argument("--dry-run", action="store_true", help="say what would be read")
    parser.add_argument("--no-pause", action="store_true", help="do not wait between pages")
    parser.add_argument("--db", default=None, help="database to write")
    parser.add_argument("--json", action="store_true", help="print the report as JSON")
    args = parser.parse_args(argv)
    sys.stdout.reconfigure(line_buffering=True)

    conn = db.connect(Path(args.db) if args.db else None)
    db.apply_migrations(conn)
    db.sync_sources(conn)

    mapped = {
        (row["set_id"], row["lang"]): row["slug"]
        for row in conn.execute("SELECT set_id, lang, slug FROM pricecharting_set")
    }
    catalogue = graded_quotes.catalogue_set_names(conn)
    rows = [dict(row) for row in conn.execute(READ)]
    counts = {"same_set": 0, "other_set": 0, "unmapped_set": 0, "no_path": 0}
    wrong: list[dict] = []
    unchecked: list[dict] = []
    for row in rows:
        kind = verdict(row, mapped)
        counts[kind] += 1
        if kind == "other_set":
            wrong.append({**row, "why": "other_set"})
        elif kind == "unmapped_set" and args.headings:
            unchecked.append(row)

    report: dict = {
        "cards": len({row["card_key"] for row in rows}),
        "pages": counts,
        "headings": {
            "read": 0,
            "same_set": 0,
            "another_set": 0,
            "other_name": 0,
            "no_heading": 0,
            "unread": 0,
        },
        "reread": 0,
        "reread_quotes": 0,
        "lost": 0,
        "cards_detail": [],
    }
    if args.limit > 0:
        unchecked = unchecked[: args.limit]
    seen: set[str] = set()
    for row in unchecked:
        try:
            html = graded_quotes.fetch_page_url(row["source_url"])
        except graded_quotes.NoPage as exc:
            report["headings"]["unread"] += 1
            print(f"{row['card_key']}: stored page not read [{exc.kind}] - {exc}")
            continue
        page_set = graded_quotes.heading_set(html)
        kind = heading_verdict(page_set, str(row["set_name"] or ""), catalogue)
        report["headings"]["read"] += 1
        report["headings"][kind] += 1
        print(
            f"{row['card_key']}: stored page headed {page_set or '(no set)'!r}"
            f" vs set {row['set_name']!r} -> {kind}"
        )
        if kind == "another_set" and row["card_key"] not in seen:
            seen.add(row["card_key"])
            wrong.append({**row, "why": "heading"})
        graded_quotes.pause_between_requests()

    if args.limit > 0:
        wrong = wrong[: args.limit]
    for row in wrong:
        report["cards_detail"].append(
            {
                "card_key": row["card_key"],
                "stored": set_slug_in_url(row["source_url"]),
                "mapped": mapped.get((row["set_id"], row["lang"])),
                "why": row["why"],
            }
        )
        if row["why"] == "other_set":
            print(
                f"{row['card_key']}: page under {set_slug_in_url(row['source_url'])!r},"
                f" set is {mapped.get((row['set_id'], row['lang']))!r}, {row['rows']} row(s)"
            )
        else:
            print(
                f"{row['card_key']}: page headed with another set we hold,"
                f" set is {row['set_name']!r}, {row['rows']} row(s)"
            )

    if args.refetch:
        for index, row in enumerate(wrong):
            card = {
                key: row[key]
                for key in (
                    "card_key", "name", "local_id", "variant", "set_id", "lang", "set_name"
                )
            }
            try:
                page = graded_quotes.fetch_page(
                    card,
                    set_slug=mapped.get((row["set_id"], row["lang"])),
                    catalogue=catalogue,
                )
            except graded_quotes.NoPage as exc:
                report["lost"] += 1
                print(f"{row['card_key']}: no page in the mapped set [{exc.kind}] - {exc}")
                if not args.dry_run:
                    graded_quotes.record_refusal(conn, card, exc)
                    conn.execute(DELETE, (row["card_key"], graded_quotes.SOURCE_ID))
                    conn.commit()
            else:
                quotes = graded_quotes.to_quotes(
                    card, page.html, page.url, picked_by=page.picked_by
                )
                if not args.dry_run:
                    # The old rows go first: a grade the new page does not publish must
                    # not keep a value taken from another set's page.
                    conn.execute(DELETE, (row["card_key"], graded_quotes.SOURCE_ID))
                    graded_quotes.store(conn, quotes)
                    graded_quotes.clear_refusal(conn, row["card_key"])
                report["reread"] += 1
                report["reread_quotes"] += len(quotes)
                print(
                    f"{row['card_key']}: read {page.url.rsplit('/', 1)[-1]}"
                    f" ({len(quotes)} value(s), picked by {page.picked_by})"
                )
            if not args.no_pause and index + 1 < len(wrong):
                graded_quotes.pause_between_requests()
    elif wrong:
        print("\nrun again with --refetch to read these cards from their own set")

    conn.close()
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(
            f"\n{report['cards']} card(s) with a guide value: {counts['same_set']} page(s)"
            f" in the mapped set, {counts['other_set']} under another set,"
            f" {counts['unmapped_set']} in a set with no mapping, {counts['no_path']}"
            f" with no set in the address"
            + (
                f"; {report['headings']['read']} stored page(s) of unmapped sets read:"
                f" {report['headings']['same_set']} headed with their own set,"
                f" {report['headings']['another_set']} with another set we hold,"
                f" {report['headings']['other_name']} with a name we do not hold,"
                f" {report['headings']['no_heading']} with no set,"
                f" {report['headings']['unread']} not read"
                if args.headings
                else ""
            )
            + (
                f"; {report['reread']} card(s) read again, {report['lost']} lost their page"
                if args.refetch
                else ""
            )
            + (" (dry run: nothing written)" if args.dry_run else "")
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
