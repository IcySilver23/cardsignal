"""Audit old-series Cardmarket ids against TCGdex's ordinary product, like for like.

    .venv/Scripts/python.exe scripts/audit_cardmarket_versions.py
    .venv/Scripts/python.exe scripts/audit_cardmarket_versions.py --min-id 440000 --max-id 459999

Read-only. For every `card_external_id` row in the id range, TCGdex's current payload is
fetched (cached) and the audit compares two figures on the **same side of the price
guide**:

* our row's figure -- the EUR bar of the claimed id on that side: `avg-holo`/`trend-holo`
  for a holo or reverse row, `avg`/`trend` for a plain row;
* TCGdex's figure -- the same side of the card's ordinary product
  (`pricing.cardmarket.idProduct`): `avg-holo`/`trend-holo` or `avg`/`trend`.

The earlier version compared our `avg` with TCGdex's `avg-holo` and called a match
"stale", which flagged nothing: TCGdex still lists these ids under its `holo` variant.
Comparing holo with holo fixes the first error, and the price ratio is the only verdict.
Cardmarket publishes no separate reverse figure, so a reverse row is compared on the
holo side and the report says so.

Nothing is written to the database.
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
import time
import urllib.error
import urllib.request
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from packages.common import db  # noqa: E402

API = "https://api.tcgdex.net/v2/en/cards/{card}"
CACHE = Path("data/reports/tcgdex_card_cache.json")
REFUSALS = Path("data/reports/cardmarket_version_refusals.csv")
REPORT_DIR = Path("data/reports")
SLEEP = 0.7

HOLO_VARIANTS = frozenset({"holofoil", "reverse_holofoil", "first_edition_holofoil"})


def load_cache() -> dict:
    if CACHE.exists():
        try:
            return json.loads(CACHE.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            return {}
    return {}


def save_cache(cache: dict) -> None:
    CACHE.parent.mkdir(parents=True, exist_ok=True)
    CACHE.write_text(json.dumps(cache), encoding="utf-8")


def fetch(card_id: str, cache: dict) -> dict | None:
    if card_id in cache:
        return cache[card_id]
    for attempt in range(4):
        try:
            req = urllib.request.Request(API.format(card=card_id), headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=30) as resp:
                doc = json.load(resp)
            cache[card_id] = doc
            time.sleep(SLEEP)
            return doc
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                cache[card_id] = None
                return None
            time.sleep(2 * (attempt + 1))
        except Exception:  # noqa: BLE001 - network wobble, retry
            time.sleep(2 * (attempt + 1))
    return None


def load_refusals() -> set[tuple[str, str]]:
    """Claims a human has already refused, so they are not proposed a second time."""
    if not REFUSALS.exists():
        return set()
    with open(REFUSALS, encoding="utf-8", newline="") as handle:
        return {(row["card_key"], str(row["old_id"])) for row in csv.DictReader(handle)}


def side_of(variant: str | None) -> str:
    """Which half of the guide to compare: the holo figures or the plain ones."""
    return "holo" if (variant or "") in HOLO_VARIANTS or (variant or "").startswith("first_edition_holo") else "plain"


def tcgdex_price(doc: dict | None, side: str) -> tuple[float | None, str | None]:
    """TCGdex's figure for the ordinary product, on the requested side."""
    cm = ((doc or {}).get("pricing") or {}).get("cardmarket") or {}
    avg, trend = (("avg-holo", "trend-holo") if side == "holo" else ("avg", "trend"))
    if cm.get(avg) is not None:
        return float(cm[avg]), "average"
    if cm.get(trend) is not None:
        return float(cm[trend]), "trend"
    return None, None


def eur_side(conn, external_id: str, side: str) -> tuple[float | None, str | None, str | None]:
    """Our EUR bar for this product on the same side, newest first.

    A `cardmarket_files` product has one row per price basis: printing NULL carries
    `avg`/`trend`, printing 'holofoil' carries `avg-holo`/`trend-holo`.
    """
    printing = None if side == "plain" else "holofoil"
    row = conn.execute(
        """SELECT b.agg_market, b.agg_trend, b.bar_date FROM market_product mp
             JOIN daily_bar b ON b.product_id = mp.product_id
            WHERE mp.source_id = 'cardmarket_files' AND mp.external_id = ?
              AND mp.printing IS ? AND b.currency = 'EUR'
            ORDER BY b.bar_date DESC LIMIT 1""",
        (external_id, printing),
    ).fetchone()
    if not row:
        return None, None, None
    if row[0] is not None:
        return row[0], "average", row[2]
    if row[1] is not None:
        return row[1], "trend", row[2]
    return None, None, row[2]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--min-id", type=int, default=440000)
    ap.add_argument("--max-id", type=int, default=459999)
    ap.add_argument("--limit", type=int, default=40, help="how many above-guide rows to print")
    ap.add_argument("--refresh", action="store_true", help="ignore the cached TCGdex payloads")
    args = ap.parse_args(argv)

    conn = db.connect()
    claims = list(
        conn.execute(
            """SELECT ce.card_key, ce.external_id, ce.printing, c.name, c.variant, c.set_id, c.local_id
                 FROM card_external_id ce LEFT JOIN card c ON c.card_key = ce.card_key
                WHERE ce.source_id = 'cardmarket_files'
                  AND CAST(ce.external_id AS INTEGER) BETWEEN ? AND ?
                ORDER BY ce.card_key, ce.external_id""",
            (args.min_id, args.max_id),
        )
    )
    per_row: dict[str, list] = {}
    for row in claims:
        per_row.setdefault(row[0], []).append(row)

    cache = {} if args.refresh else load_cache()
    refused = load_refusals()
    out = []
    print(f"{len(claims)} claims on {len(per_row)} card rows; fetching TCGdex (cached)")
    for done, (card_key, rows) in enumerate(sorted(per_row.items()), 1):
        card_id = f"{rows[0][5]}-{rows[0][6]}"
        doc = fetch(card_id, cache)
        if done % 50 == 0:
            save_cache(cache)
            print(f"  {done}/{len(per_row)} cards", flush=True)
        new_id = str(((doc or {}).get("pricing") or {}).get("cardmarket", {}).get("idProduct"))
        for card_key_, ext_id, printing, name, variant, set_id, local_id in rows:
            side = side_of(variant)
            old_price, old_measure, old_date = eur_side(conn, str(ext_id), side)
            new_price, new_measure = tcgdex_price(doc, side)
            ratio = old_price / new_price if old_price is not None and new_price else None
            if (card_key_, str(ext_id)) in refused:
                # A person already decided this claim stays as it is (the ordinary id is
                # shared by several cards, so a move cannot be undone cleanly).
                verdict = "refused: id shared"
            elif str(ext_id) == new_id:
                # The stored id already is TCGdex's ordinary product, so there is nothing
                # to move. A price gap on the same id is a measure or date difference,
                # not a version problem, and must not appear as one.
                verdict = "already the ordinary id"
            elif ratio is None:
                verdict = "no comparison"
            elif ratio >= 5:
                verdict = "far above guide"
            elif ratio >= 2:
                verdict = "above guide"
            else:
                verdict = "near guide"
            out.append(
                {
                    "card_key": card_key_,
                    "name": name,
                    "set_id": set_id,
                    "local_id": local_id,
                    "variant": variant,
                    "side": side,
                    "claim_printing": printing,
                    "old_id": str(ext_id),
                    "old_eur": old_price,
                    "old_measure": old_measure,
                    "old_date": old_date,
                    "tcgdex_id": new_id,
                    "tcgdex_eur": new_price,
                    "tcgdex_measure": new_measure,
                    "ratio": round(ratio, 2) if ratio is not None else None,
                    "verdict": verdict,
                }
            )
    save_cache(cache)

    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    path = REPORT_DIR / f"cardmarket_version_audit_{date.today().isoformat()}.csv"
    with open(path, "w", encoding="utf-8", newline="") as handle:
        w = csv.DictWriter(handle, fieldnames=list(out[0].keys()) if out else ["card_key"])
        w.writeheader()
        w.writerows(out)

    counted: dict[str, int] = {}
    for r in out:
        counted[r["verdict"]] = counted.get(r["verdict"], 0) + 1
    print(f"\nclaims: {len(out)} on {len({r['card_key'] for r in out})} card rows")
    for verdict, n in sorted(counted.items(), key=lambda kv: -kv[1]):
        print(f"  {verdict:16s} {n:>4}")

    above = [r for r in out if r["verdict"] in ("far above guide", "above guide")]
    print(f"\nclaims whose own figure sits above TCGdex's ordinary product ({len(above)}):")
    print(
        f"  {'card row':36s} {'old id':>7s} {'own EUR':>8s} {'TCGdex id':>9s} {'guide EUR':>9s}"
        f" {'x':>5s}  name"
    )
    for r in sorted(above, key=lambda r: -(r["ratio"] or 0))[: args.limit]:
        print(
            f"  {r['card_key']:36s} {r['old_id']:>7s} {(r['old_eur'] or 0):8.2f}"
            f" {r['tcgdex_id']:>9s} {(r['tcgdex_eur'] or 0):9.2f} {r['ratio']:5.0f}  {r['name']}"
        )
    print(f"\nreport: {path}")
    conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
