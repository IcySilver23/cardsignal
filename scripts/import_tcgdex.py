"""Import the TCGdex catalogue (sets -> cards -> variants) and report coverage.

    .venv/Scripts/python.exe scripts/import_tcgdex.py --sets-only
    .venv/Scripts/python.exe scripts/import_tcgdex.py --limit 2
    .venv/Scripts/python.exe scripts/import_tcgdex.py            # full, resumable
    .venv/Scripts/python.exe scripts/import_tcgdex.py --report
    .venv/Scripts/python.exe scripts/import_tcgdex.py --refresh --reset-bridge

A full run is ~24k card requests against a keyless API; it takes hours, resumes
per set, and is safe to interrupt at any point. Progress is written per set to
data/logs/catalogue.log, so `tail -f data/logs/catalogue.log` shows it working.
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from packages.common import config, db  # noqa: E402
from services.workers.catalogue import coverage, import_catalogue  # noqa: E402


def print_coverage(report: dict) -> None:
    total_cards = report["cards"]
    print(f"sets: {report['sets']} ({report['sets_ok']} ok, {report['sets_unfinished']} unfinished)")
    print(f"cards: {total_cards:,} in {report['card_rows']:,} variant rows")
    if report["variants"]:
        detail = " | ".join(f"{k} {v:,}" for k, v in sorted(report["variants"].items()))
        print(f"variants: {detail}")
    print(f"cards with a TCGplayer product id: {report['cards_with_tcgplayer_id']:,}")
    print(f"cards with a Cardmarket product id: {report['cards_with_cardmarket_id']:,}")
    for source_id, counts in report["market"].items():
        total, matched = counts["total"], counts["matched"]
        pct = (matched / total * 100) if total else 0.0
        # Say which id space was matched, so a shared one cannot look like a miss.
        bridge = counts.get("bridge")
        via = f" via {bridge} ids" if bridge and bridge != source_id else ""
        print(f"market coverage {source_id}: {matched:,}/{total:,} products ({pct:.1f}%){via}")
    if total_cards and report["cards_with_tcgplayer_id"]:
        share = report["cards_with_tcgplayer_id"] / total_cards * 100
        print(f"id bridge density: {share:.1f}% of imported cards carry a TCGplayer id")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Import the TCGdex catalogue")
    ap.add_argument("--sets-only", action="store_true", help="set metadata only, no card payloads")
    ap.add_argument("--limit", type=int, metavar="N", help="import only the first N sets")
    ap.add_argument("--set", action="append", metavar="ID", help="import only these set ids")
    ap.add_argument("--refresh", action="store_true", help="re-fetch sets already imported ok")
    ap.add_argument(
        "--reset-bridge",
        action="store_true",
        help="delete card_external_id and re-crawl every set, rebuilding the ids "
             "under the current per-printing rule (implies --refresh)",
    )
    ap.add_argument("--oldest-first", action="store_true", help="crawl oldest sets first")
    ap.add_argument("--report", action="store_true", help="print coverage and exit")
    args = ap.parse_args(argv)

    config.ensure_dirs()
    conn = db.connect()

    if args.report:
        print_coverage(coverage(conn))
        conn.close()
        return 0

    db.apply_migrations(conn)
    db.sync_sources(conn)

    if args.reset_bridge:
        def reset() -> int:
            try:
                cleared = conn.execute("DELETE FROM card_external_id").rowcount
                conn.execute("UPDATE catalogue_fetch SET status='pending'")
                conn.commit()
            except sqlite3.OperationalError:
                conn.rollback()
                raise
            return int(cleared)

        cleared = db.retry_locked(reset, what="reset bridge")
        print(f"reset bridge: {cleared:,} rows cleared; every set will be re-crawled")

    print(f"progress: {config.LOG_DIR / 'catalogue.log'}")
    totals = import_catalogue(
        conn,
        only_sets=args.set,
        limit=args.limit,
        with_cards=not args.sets_only,
        refresh=args.refresh or args.reset_bridge,
        newest_first=not args.oldest_first,
    )
    print(f"import: {totals}")
    print_coverage(coverage(conn))
    conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
