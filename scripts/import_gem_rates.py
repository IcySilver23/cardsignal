"""Import the observed PSA 10 rate of every English set.

The chance of a 10 is not a guess any more: it is the share of the copies PSA graded that
came back a 10. CardTrack publishes that share for every English Pokémon set, taken from
PSA's population report, under CC-BY 4.0, with the counts it was computed from. This
script reads that file and stores one row per set.

    .venv/Scripts/python.exe scripts/import_gem_rates.py
    .venv/Scripts/python.exe scripts/import_gem_rates.py --csv data/raw/cardtrack_gem_by_set.csv

With no `--csv`, the script downloads the file itself, so one command refreshes every
set's rate. The download is kept at `data/raw/cardtrack_gem_by_set.csv`, and `--csv`
reads a copy you already have without touching the network.

The file has comment lines (starting with #) that name the edition and the date of the
population counts; the observed date is read from them rather than assumed. A set is
matched to the catalogue by name, then by the set code with the leading zeros removed
(sv8 and sv08 are the same set). A set that matches nothing is stored under the source's
own id, so nothing is lost and the report shows what did not match.
"""

from __future__ import annotations

import argparse
import csv
import io
import re
import sqlite3
import sys
import urllib.error
import urllib.request
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from packages.common import db  # noqa: E402

SOURCE = "CardTrack"
SOURCE_URL = "https://cardtrack.com/data/psa-10-rate-by-set"
CSV_URL = f"{SOURCE_URL}/data.csv"
DEFAULT_CSV = ROOT / "data" / "raw" / "cardtrack_gem_by_set.csv"
USER_AGENT = "CardSignal/0.1 (local collection tool; one request per refresh)"


def download(url: str, dest: Path, timeout: float = 60.0) -> str:
    """Fetch the set file and keep it, so a failed parse can be looked at.

    The file is the only input, so a download that returns a login page or an error page
    must fail here rather than become 183 sets of nothing: the text has to look like the
    study (comment lines and the set header) before it is written over the last copy.
    """
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        raw = response.read()
    text = raw.decode("utf-8", errors="replace")
    if "section,set_id,set" not in text:
        raise ValueError(
            f"{url} did not return the set file: no 'section,set_id,set' header in {len(raw)} bytes"
        )
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(text, encoding="utf-8")
    return text


def normalised_code(set_id: str) -> str:
    """`sv08` and `sv8` are one set. Only the digits lose their leading zeros."""
    return re.sub(r"(\d+)", lambda match: str(int(match.group(1))), str(set_id or "").strip().lower())


def observed_date(text: str) -> str | None:
    """The newest PSA population date the comments name.

    The block also dates the CGC counts, which are not what this table is: the PSA part
    ends where CGC starts, so a CGC date cannot become the PSA rate's date.
    """
    psa_part = text.split("CGC")[0]
    found = re.findall(r"as of (\d{4}-\d{2}-\d{2})", psa_part)
    return max(found) if found else None


def parse(text: str) -> tuple[list[dict[str, object]], str | None]:
    """Rows from the file, and the population date its header names."""
    comments = "\n".join(line for line in text.splitlines() if line.startswith("#"))
    # The file separates its comment block from the table with a blank line, and the
    # reader would take that blank line as the header row.
    body = "\n".join(line for line in text.splitlines() if line.strip() and not line.startswith("#"))
    rows: list[dict[str, object]] = []
    for row in csv.DictReader(io.StringIO(body)):
        # The file holds several tables: the sets, then era and release-year summaries
        # with a different header. Only the per-set rows are a card's chance.
        if (row.get("section") or "").strip() != "set" or "psa_graded" not in row:
            continue
        graded = int(row["psa_graded"] or 0)
        tens = int(row["psa_10"] or 0)
        if graded <= 0 or tens < 0 or tens > graded:
            continue
        # The published rate is used as printed; if it and the counts disagree by more
        # than rounding, the counts win, because they are what the rate came from.
        rate = tens / graded
        published = row.get("psa_10_rate")
        if published not in (None, ""):
            printed = float(published)
            if abs(printed - rate) <= 0.0006:
                rate = printed
        rows.append(
            {
                "source_set_id": (row["set_id"] or "").strip(),
                "set_name": (row["set"] or "").strip(),
                "era": (row.get("era") or "").strip() or None,
                "year": int(row["year"]) if row.get("year") else None,
                "cards_with_pop": int(row["cards_with_psa_count"]) if row.get("cards_with_psa_count") else None,
                "graded_total": graded,
                "ten_count": tens,
                "rate": round(rate, 6),
            }
        )
    return rows, observed_date(comments)


def catalogue_sets(conn: sqlite3.Connection) -> tuple[dict[str, str], dict[str, str]]:
    """Set name (casefolded) and normalised code → the catalogue's own set id."""
    by_name: dict[str, str] = {}
    by_code: dict[str, str] = {}
    for row in conn.execute("SELECT set_id, name FROM card_set WHERE lang = 'en' ORDER BY set_id"):
        set_id, name = row["set_id"], row["name"]
        if name:
            by_name.setdefault(str(name).strip().casefold(), set_id)
        by_code.setdefault(normalised_code(set_id), set_id)
    return by_name, by_code


def match(row: dict[str, object], by_name: dict[str, str], by_code: dict[str, str]) -> tuple[str, str] | None:
    """The catalogue set id and how it was found: `name`, `code`, or nothing."""
    name = str(row["set_name"]).strip().casefold()
    if name in by_name:
        return by_name[name], "name"
    code = normalised_code(str(row["source_set_id"]))
    if code in by_code:
        return by_code[code], "code"
    return None


def store(conn: sqlite3.Connection, rows: list[dict[str, object]], *, observed_on: str) -> dict[str, int]:
    by_name, by_code = catalogue_sets(conn)
    counts = {"stored": 0, "matched_name": 0, "matched_code": 0, "unmatched": 0}
    now = db.utcnow()
    for row in rows:
        hit = match(row, by_name, by_code)
        if hit is None:
            counts["unmatched"] += 1
            set_id = str(row["source_set_id"])
        else:
            set_id, how = hit
            counts[f"matched_{how}"] += 1
        conn.execute(
            """
            INSERT INTO gem_rate (set_id, source_set_id, set_name, era, year, cards_with_pop,
                                  graded_total, ten_count, rate, source, source_url,
                                  observed_on, imported_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(set_id) DO UPDATE SET
                source_set_id = excluded.source_set_id,
                set_name = excluded.set_name,
                era = excluded.era,
                year = excluded.year,
                cards_with_pop = excluded.cards_with_pop,
                graded_total = excluded.graded_total,
                ten_count = excluded.ten_count,
                rate = excluded.rate,
                source = excluded.source,
                source_url = excluded.source_url,
                observed_on = excluded.observed_on,
                imported_at = excluded.imported_at
            """,
            (
                set_id,
                row["source_set_id"],
                row["set_name"],
                row["era"],
                row["year"],
                row["cards_with_pop"],
                row["graded_total"],
                row["ten_count"],
                row["rate"],
                SOURCE,
                SOURCE_URL,
                observed_on,
                now,
            ),
        )
        counts["stored"] += 1
    conn.commit()
    return counts


def coverage(conn: sqlite3.Connection) -> dict[str, int]:
    """How much of the catalogue now has an observed chance of a 10."""
    total = conn.execute("SELECT COUNT(*) FROM card").fetchone()[0]
    with_rate = conn.execute(
        "SELECT COUNT(*) FROM card c JOIN gem_rate g ON g.set_id = c.set_id"
    ).fetchone()[0]
    sets = conn.execute("SELECT COUNT(*) FROM card_set").fetchone()[0]
    sets_with_rate = conn.execute(
        "SELECT COUNT(*) FROM card_set s JOIN gem_rate g ON g.set_id = s.set_id"
    ).fetchone()[0]
    return {"cards": total, "cards_with_rate": with_rate, "sets": sets, "sets_with_rate": sets_with_rate}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--csv", type=Path, default=None, help="read this copy instead of downloading")
    parser.add_argument("--url", default=CSV_URL, help="where to download the set file")
    parser.add_argument("--observed-on", default=None, help="population date (YYYY-MM-DD); read from the file when absent")
    parser.add_argument("--dry-run", action="store_true", help="download, parse and match, write nothing")
    args = parser.parse_args()

    if args.csv is not None:
        if not args.csv.exists():
            print(f"no file at {args.csv}")
            return 2
        text = args.csv.read_text(encoding="utf-8")
        print(f"reading {args.csv}")
    else:
        try:
            text = download(args.url, DEFAULT_CSV)
        except (urllib.error.URLError, TimeoutError, ValueError) as error:
            print(f"download failed: {error}")
            if DEFAULT_CSV.exists():
                print(f"the last copy is still at {DEFAULT_CSV}; pass --csv {DEFAULT_CSV} to use it")
            return 2
        print(f"downloaded {args.url} → {DEFAULT_CSV.relative_to(ROOT)} ({len(text):,} bytes)")
    rows, dated = parse(text)
    observed_on = args.observed_on or dated or date.today().isoformat()
    print(f"{len(rows)} sets, counts observed {observed_on}")

    conn = db.connect()
    try:
        by_name, by_code = catalogue_sets(conn)
        unmatched = [row for row in rows if match(row, by_name, by_code) is None]
        for row in unmatched[:15]:
            print(f"  no catalogue set for {row['source_set_id']} {row['set_name']}")
        if args.dry_run:
            print(f"dry run: {len(rows) - len(unmatched)} would match, {len(unmatched)} would not")
            return 0
        counts = store(conn, rows, observed_on=observed_on)
        print(
            f"stored {counts['stored']} sets: {counts['matched_name']} by name, "
            f"{counts['matched_code']} by code, {counts['unmatched']} under the source's own id"
        )
        cover = coverage(conn)
        print(
            f"catalogue: {cover['cards_with_rate']:,} of {cover['cards']:,} cards and "
            f"{cover['sets_with_rate']:,} of {cover['sets']:,} sets now have an observed chance of a 10"
        )
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
