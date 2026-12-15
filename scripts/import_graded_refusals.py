"""Store the refusals a PriceCharting pass wrote to its log, before the database kept them.

    .venv/Scripts/python.exe scripts/import_graded_refusals.py
    .venv/Scripts/python.exe scripts/import_graded_refusals.py --log data/logs/graded_quotes_backfill.log --dry-run

`fetch_graded_quotes.py` now writes a refusal to `graded_quote_refusal` as it happens. A
pass that started before that change has the reasons in its log only, in lines of the form

    pokemon:en:base1:1:first_edition_holofoil: refused - PriceCharting lists 6 cards ...

This reads those lines back into the table, so the card page can name the reason for cards
the older pass refused. The log has no dates, so every imported row carries the day this
script ran, and the row says so: it is the day the reason was recorded, not the day of the
refused read. Running it twice is safe — one row per card and source, replaced.

A line can name its kind in brackets (`refused [ambiguous] - ...`); it is then stored with
that kind, because the kind came from the code that raised it. An older line has no kind,
so the importer reads that one wording and records the kind it names — the single place
where a sentence is read for its meaning, and only because the line predates the kind.

A line whose card is not in the catalogue is counted and skipped: the table points at
`card`, so a row for an unknown card would break that reference.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from packages.common import db  # noqa: E402
from services.workers import graded_quotes  # noqa: E402

LINE = re.compile(r"^(\S+): refused(?: \[(\w+)\])? - (.+)$")


# Lines written before the kind was logged have no kind in them. This is the only place
# the wording of a sentence is read, and it is here because the line predates the kind —
# the worker itself never reads its own messages back.
LEGACY = (
    ("PriceCharting lists ", "ambiguous"),
    ("PriceCharting matched ", "another_card"),
    ("PriceCharting answered ", "http_error"),
    ("could not reach PriceCharting", "unreachable"),
)


def legacy_kind(detail: str) -> str:
    for prefix, kind in LEGACY:
        if detail.startswith(prefix):
            return kind
    return "no_page"


def parse_line(line: str) -> tuple[str, str, str] | None:
    """`key: refused [kind] - sentence` -> (key, kind, sentence); anything else is None."""
    match = LINE.match(line.strip())
    if not match:
        return None
    kind = match.group(2) or legacy_kind(match.group(3).strip())
    return (match.group(1), kind, match.group(3).strip())


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Import refusal reasons from a fetch log")
    parser.add_argument(
        "--log",
        default="data/logs/graded_quotes_backfill.log",
        help="log written by fetch_graded_quotes.py",
    )
    parser.add_argument("--db", default=None, help="database to write")
    parser.add_argument("--dry-run", action="store_true", help="read and report, write nothing")
    args = parser.parse_args(argv)

    path = Path(args.log)
    if not path.exists():
        print(f"no log at {path}")
        return 1

    conn = db.connect(Path(args.db) if args.db else None)
    db.apply_migrations(conn)
    db.sync_sources(conn)

    seen: set[str] = set()
    stored = unknown = 0
    kinds: dict[str, int] = {}
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        parsed = parse_line(line)
        if parsed is None:
            continue
        card_key, kind, detail = parsed
        if card_key in seen:
            continue
        row = conn.execute(
            """SELECT c.card_key, c.name, c.local_id, c.variant
                 FROM card c WHERE c.card_key = ?""",
            (card_key,),
        ).fetchone()
        if row is None:
            unknown += 1
            continue
        seen.add(card_key)
        kinds[kind] = kinds.get(kind, 0) + 1
        if not args.dry_run:
            graded_quotes.store_refusal(conn, dict(row), kind=kind, detail=detail)
        stored += 1

    conn.close()
    print(
        f"{stored} refusal(s) {'read' if args.dry_run else 'stored'}, "
        f"{unknown} line(s) for a card that is not in the catalogue"
        + (" (dry run: nothing written)" if args.dry_run else "")
    )
    for kind, count in sorted(kinds.items()):
        print(f"  {kind}: {count}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
