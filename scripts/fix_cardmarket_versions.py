"""Repoint EUR rows at the Cardmarket version TCGdex lists as the card's product.

    .venv/Scripts/python.exe scripts/fix_cardmarket_versions.py --csv FILE          # dry run
    .venv/Scripts/python.exe scripts/fix_cardmarket_versions.py --csv FILE --write  # write

The CSV has `card_key,old_id,new_id,name`, one row per claim to change.

A row can hold the **special** id next to the ordinary one already. When it does, the fix
is to drop the special claim and nothing else; when it does not, the claim moves to the
ordinary id. Where one row holds two special claims (Loudred, Delibird), the first moves
and the second is dropped, because one card and one id cannot sit in the table twice.

The printing written on the claim is the row's own side, so the mapper can resolve the
product against it: `holofoil` for a holo row, `reverse` for a reverse row, `normal` for
a plain one.

Nothing is deleted from `market_product` or `daily_bar`: the old products become
`unmapped` at the next `map_products.py` run, and their bars stay in the table. Every
claim this script changed is written to `data/reports/cardmarket_fix_<day>.csv` first,
so the change can be reversed by hand.

After writing:

    .venv/Scripts/python.exe scripts/map_products.py
    .venv/Scripts/python.exe scripts/build_bars.py --days 0 --product-ids-file <products file>
"""

from __future__ import annotations

import argparse
import csv
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from packages.common import db  # noqa: E402
from packages.common.timeutil import utcnow_iso  # noqa: E402

SOURCE = "cardmarket_files"
REPORT_DIR = Path("data/reports")
LABEL = {"holofoil": "holofoil", "reverse_holofoil": "reverse", "normal": "normal"}


def label_for(variant: str | None) -> str:
    """The printing label to write on the claim, from the row's own finish."""
    return LABEL.get(variant or "", "normal")


def load_fixes(path: Path) -> list[dict]:
    with open(path, encoding="utf-8", newline="") as handle:
        return [dict(row) for row in csv.DictReader(handle)]


def claims(conn, card_key: str) -> list:
    return list(
        conn.execute(
            """SELECT external_id, printing FROM card_external_id
                WHERE card_key = ? AND source_id = ?""",
            (card_key, SOURCE),
        )
    )


def old_price(conn, external_id: str):
    row = conn.execute(
        """SELECT b.agg_market, b.agg_trend FROM market_product mp
             JOIN daily_bar b ON b.product_id = mp.product_id
            WHERE mp.source_id = ? AND mp.external_id = ? AND b.currency = 'EUR'
            ORDER BY b.bar_date DESC LIMIT 1""",
        (SOURCE, external_id),
    ).fetchone()
    if not row:
        return None, None
    return (row[0], "average") if row[0] is not None else (row[1], "trend")


def plan_rows(conn, fixes: list[dict]) -> list[dict]:
    """One entry per claim, with the action it would take and any reason to refuse."""
    plan = []
    for fix in fixes:
        card_key, old_id, new_id = fix["card_key"], str(fix["old_id"]), str(fix["new_id"])
        card = conn.execute("SELECT variant FROM card WHERE card_key = ?", (card_key,)).fetchone()
        held = {str(r[0]) for r in claims(conn, card_key)}
        identity = card_key.rsplit(":", 1)[0]
        other_cards = [
            r[0]
            for r in conn.execute(
                "SELECT card_key FROM card_external_id WHERE source_id = ? AND external_id = ?",
                (SOURCE, new_id),
            )
            if not r[0].startswith(identity + ":")
        ]
        entry = {
            "card_key": card_key,
            "name": fix.get("name") or "",
            "variant": card[0] if card else "",
            "label": label_for(card[0] if card else None),
            "old_id": old_id,
            "new_id": new_id,
            "already_holds": new_id in held,
            "action": "drop the special claim" if new_id in held else "move the claim",
            "old_price": old_price(conn, old_id)[0],
            "problems": [],
        }
        if old_id not in held:
            entry["problems"].append("old id is not on this row")
        if other_cards:
            entry["problems"].append("new id is claimed by " + ", ".join(other_cards))
        plan.append(entry)
    return plan


def print_plan(plan: list[dict]) -> None:
    print(f"{'card row':36s} {'label':9s} {'old id':>7s} {'old EUR':>8s} {'new id':>7s}  action")
    for e in plan:
        price = f"{e['old_price']:.2f}" if e["old_price"] is not None else "-"
        print(
            f"{e['card_key']:36s} {e['label']:9s} {e['old_id']:>7s} {price:>8s}"
            f" {e['new_id']:>7s}  {e['action']}"
        )
    bad = [e for e in plan if e["problems"]]
    if bad:
        print("\nrefused:")
        for e in bad:
            print(f"  {e['card_key']} {e['old_id']}: " + "; ".join(e["problems"]))
    else:
        print(f"\nall {len(plan)} claims are ready")


def apply(conn, plan: list[dict], day: str, label: str = "") -> tuple[Path, Path]:
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    suffix = f"_{label}" if label else ""
    csv_path = REPORT_DIR / f"cardmarket_fix_{day}{suffix}.csv"
    products_path = REPORT_DIR / f"cardmarket_fix_{day}{suffix}_products.txt"
    stamp = utcnow_iso()
    written: set[str] = set()
    with (
        open(csv_path, "w", encoding="utf-8", newline="") as handle,
        open(products_path, "w", encoding="utf-8") as products,
    ):
        w = csv.writer(handle)
        w.writerow(["card_key", "name", "old_id", "old_printing", "new_id", "action"])
        for e in plan:
            if e["problems"]:
                continue
            old_printing = next(
                (r[1] for r in claims(conn, e["card_key"]) if str(r[0]) == e["old_id"]), None
            )
            held = {str(r[0]) for r in claims(conn, e["card_key"])}
            if e["new_id"] in held:
                conn.execute(
                    """DELETE FROM card_external_id
                        WHERE card_key = ? AND source_id = ? AND external_id = ?""",
                    (e["card_key"], SOURCE, e["old_id"]),
                )
                action = "dropped the special claim, row already held the ordinary id"
            else:
                conn.execute(
                    """UPDATE card_external_id SET external_id = ?, printing = ?, observed_at = ?
                        WHERE card_key = ? AND source_id = ? AND external_id = ?""",
                    (e["new_id"], e["label"], stamp, e["card_key"], SOURCE, e["old_id"]),
                )
                action = f"moved to the ordinary id with printing {e['label']}"
            w.writerow([e["card_key"], e["name"], e["old_id"], old_printing, e["new_id"], action])
            if e["new_id"] not in written:
                written.add(e["new_id"])
                for printing in ("default", "holofoil"):
                    products.write(f"{SOURCE}:{e['new_id']}:{printing}\n")
        conn.commit()
    return csv_path, products_path


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--csv", required=True, metavar="PATH", help="card_key,old_id,new_id,name")
    ap.add_argument("--write", action="store_true", help="apply the change (default: dry run)")
    ap.add_argument("--label", default="", help="suffix for the backup files, e.g. leftover")
    args = ap.parse_args(argv)

    conn = db.connect()
    db.apply_migrations(conn)
    plan = plan_rows(conn, load_fixes(Path(args.csv)))
    print_plan(plan)
    if any(e["problems"] for e in plan):
        print("\nnothing written")
        conn.close()
        return 1
    if not args.write:
        conn.close()
        return 0
    csv_path, products_path = apply(conn, plan, date.today().isoformat(), args.label)
    print(f"\nwrote {len(plan)} claim changes; backup: {csv_path}")
    print(f"product ids to rebuild: {products_path}")
    conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
