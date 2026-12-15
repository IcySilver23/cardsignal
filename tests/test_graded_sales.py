"""The graded-sale import: what enters the table, what is refused, and what it costs.

Roadmap item 3. The rules under test are the ones the site depends on: a grade without
its grader is not a grade, a price without a day is not a sale, two currencies never
share a median, and importing the same file twice does not create a second sale.
"""

from __future__ import annotations

import sqlite3

import pytest

from packages.common import db
from services.api import queries
from services.workers import graded

NOW = "2026-12-07T00:00:00Z"


def add_card(conn, *, set_id="sv03.5", local_id="199", variant="normal", name="Charizard ex"):
    conn.execute(
        """INSERT OR IGNORE INTO card_set
             (set_id, game_id, lang, name, metadata_source, updated_at)
           VALUES (?, 'pokemon', 'en', ?, 'tcgdex_meta', ?)""",
        (set_id, set_id, NOW),
    )
    key = f"pokemon:en:{set_id}:{local_id}:{variant}"
    conn.execute(
        """INSERT INTO card
             (card_key, game_id, set_id, lang, local_id, name, variant, rarity,
              image_url, metadata_source, metadata_confidence, created_at, updated_at)
           VALUES (?, 'pokemon', ?, 'en', ?, ?, ?, 'Rare', ?, 'tcgdex_meta', 1.0, ?, ?)""",
        (key, set_id, local_id, name, variant, f"https://img/{key}.webp", NOW, NOW),
    )
    conn.commit()
    return key


def write_csv(tmp_path, body: str, header: str | None = None):
    header = header or (
        "card_key,grading_company,grade,sold_on,price,shipping,currency,cert_number"
    )
    path = tmp_path / "sales.csv"
    path.write_text(header + "\n" + body, encoding="utf-8")
    return path


def test_a_stated_sale_is_imported_with_its_provenance(conn, tmp_path):
    key = add_card(conn)
    path = write_csv(
        tmp_path,
        f"{key},PSA,10,2026-11-30,420.00,8.50,USD,12345678\n",
    )

    report = graded.import_file(conn, path)

    assert report["imported"] == 1
    assert report["refused"] == []
    row = conn.execute("SELECT * FROM graded_sale").fetchone()
    assert row["card_key"] == key
    assert row["grading_company"] == "PSA"
    assert row["grade"] == 10
    assert row["sold_on"] == "2026-11-30"
    assert row["price"] == 420.0
    assert row["shipping"] == 8.5
    assert row["currency"] == "USD"
    assert row["source_id"] == "ebay_csv"
    assert row["cert_number"] == "12345678"


def test_the_same_file_twice_is_a_duplicate_not_a_second_sale(conn, tmp_path):
    key = add_card(conn)
    path = write_csv(tmp_path, f"{key},PSA,10,2026-11-30,420.00,,USD,\n")

    first = graded.import_file(conn, path)
    second = graded.import_file(conn, path)

    assert first["imported"] == 1
    assert second["imported"] == 0
    assert second["duplicates"] == 1
    assert conn.execute("SELECT COUNT(*) FROM graded_sale").fetchone()[0] == 1


def test_the_same_sale_from_two_exports_collides_on_the_fields(conn, tmp_path):
    """Different export ids, same card, grade, day, price and cert: one sale."""
    key = add_card(conn)
    header = (
        "card_key,grading_company,grade,sold_on,price,currency,cert_number,sale_id"
    )
    first = write_csv(tmp_path, f"{key},PSA,9,2026-11-02,310.00,USD,555,item-a\n", header)
    second_dir = tmp_path / "second"
    second_dir.mkdir()
    second = write_csv(
        second_dir, f"{key},PSA,9,2026-11-02,310.00,USD,555,item-b\n", header
    )

    graded.import_file(conn, first)
    report = graded.import_file(conn, second)

    assert report["duplicates"] == 1
    assert conn.execute("SELECT COUNT(*) FROM graded_sale").fetchone()[0] == 1


@pytest.mark.parametrize(
    ("body", "reason"),
    [
        ("x,PSA,10,2026-11-30,420.00,USD,", "no card with key"),
        ("CARD,BGSX,10,2026-11-30,420.00,USD,", "is not one of"),
        ("CARD,PSA,10+,2026-11-30,420.00,USD,", "range"),
        ("CARD,PSA,authentic,2026-11-30,420.00,USD,", "not a number from 1 to 10"),
        ("CARD,PSA,10,2026-13-01,420.00,USD,", "is not YYYY-MM-DD"),
        ("CARD,PSA,10,2099-01-01,420.00,USD,", "is in the future"),
        ("CARD,PSA,10,2026-11-30,0,USD,", "not a positive amount"),
        ("CARD,PSA,10,2026-11-30,abc,USD,", "price"),
        ("CARD,PSA,10,2026-11-30,420.00,,GBP,", "is not USD or EUR"),
    ],
)
def test_a_row_that_cannot_be_stated_is_refused_with_its_reason(conn, tmp_path, body, reason):
    key = add_card(conn)
    path = write_csv(tmp_path, body.replace("CARD", key) + "\n")

    report = graded.import_file(conn, path)

    assert report["imported"] == 0
    assert len(report["refused"]) == 1
    assert reason in report["refused"][0]["reason"]
    assert conn.execute("SELECT COUNT(*) FROM graded_sale").fetchone()[0] == 0


def test_an_ambiguous_printing_is_refused_and_names_the_choices(conn, tmp_path):
    add_card(conn, variant="normal")
    add_card(conn, variant="holofoil")
    header = "set_id,local_id,grading_company,grade,sold_on,price,currency"
    path = write_csv(tmp_path, "sv03.5,199,PSA,10,2026-11-30,420.00,USD\n", header)

    report = graded.import_file(conn, path)

    assert report["imported"] == 0
    assert "2 printings" in report["refused"][0]["reason"]
    assert "holofoil" in report["refused"][0]["reason"]


def test_naming_the_printing_resolves_the_same_row(conn, tmp_path):
    add_card(conn, variant="normal")
    holo = add_card(conn, variant="holofoil")
    header = "set_id,local_id,variant,grading_company,grade,sold_on,price,currency"
    path = write_csv(tmp_path, "sv03.5,199,holofoil,PSA,10,2026-11-30,420.00,USD\n", header)

    report = graded.import_file(conn, path)

    assert report["imported"] == 1
    row = conn.execute("SELECT card_key FROM graded_sale").fetchone()
    assert row["card_key"] == holo


def test_a_dry_run_writes_nothing_but_still_counts(conn, tmp_path):
    key = add_card(conn)
    path = write_csv(tmp_path, f"{key},PSA,10,2026-11-30,420.00,,USD,\n")

    report = graded.import_file(conn, path, dry_run=True)

    assert report["imported"] == 1
    assert conn.execute("SELECT COUNT(*) FROM graded_sale").fetchone()[0] == 0


def test_an_imported_sale_becomes_a_median_the_page_can_show(conn, tmp_path):
    key = add_card(conn)
    header = "card_key,grading_company,grade,sold_on,price,currency"
    path = write_csv(
        tmp_path,
        f"{key},PSA,10,2026-11-01,400.00,USD\n"
        f"{key},PSA,10,2026-11-15,480.00,USD\n"
        f"{key},PSA,10,2026-11-30,440.00,USD\n"
        f"{key},PSA,9,2026-11-20,300.00,USD\n",
        header,
    )
    graded.import_file(conn, path)

    summary = queries.graded_sales(conn, key)

    assert summary["count"] == 4
    tens = next(g for g in summary["grades"] if g["grade"] == 10)
    assert tens["count"] == 3
    assert tens["median"] == 440.0
    assert tens["currency"] == "USD"
    nine = next(g for g in summary["grades"] if g["grade"] == 9)
    assert nine["median"] == 300.0


def test_two_currencies_never_share_a_median(conn, tmp_path):
    key = add_card(conn)
    header = "card_key,grading_company,grade,sold_on,price,currency"
    path = write_csv(
        tmp_path,
        f"{key},PSA,10,2026-11-01,400.00,USD\n"
        f"{key},PSA,10,2026-11-02,350.00,EUR\n",
        header,
    )
    graded.import_file(conn, path)

    summary = queries.graded_sales(conn, key)

    assert summary["grades"][0]["median"] is None
    assert summary["grades"][0]["currency"] is None
    assert summary["grades"][0]["count"] == 2


def test_a_sale_cannot_be_rewritten_after_it_is_imported(conn, tmp_path):
    key = add_card(conn)
    path = write_csv(tmp_path, f"{key},PSA,10,2026-11-30,420.00,,USD,\n")
    graded.import_file(conn, path)

    with pytest.raises(sqlite3.DatabaseError):
        conn.execute("UPDATE graded_sale SET price = 1")
    with pytest.raises(sqlite3.DatabaseError):
        conn.execute("DELETE FROM graded_sale")


def test_a_card_without_sales_reports_none_rather_than_an_estimate(conn):
    key = add_card(conn)

    summary = queries.graded_sales(conn, key)

    assert summary == {"count": 0, "sales": [], "grades": []}


def test_the_card_detail_carries_the_graded_summary(conn, tmp_path):
    key = add_card(conn)
    path = write_csv(tmp_path, f"{key},CGC,9.5,2026-11-30,275.00,,USD,\n")
    graded.import_file(conn, path)

    card = queries.card_detail(conn, key)

    assert card["graded"]["count"] == 1
    assert card["graded"]["grades"][0]["grade"] == 9.5
    assert card["graded"]["grades"][0]["grading_company"] == "CGC"


@pytest.mark.parametrize(
    "source_id", ["tcgcsv_live", "tcgcsv_archive", "cardmarket_files", "internal"]
)
def test_a_sale_cannot_be_imported_under_a_marketplace_source(
    conn, tmp_path, source_id
):
    """A graded sale is the user's record, never a marketplace's published price."""
    key = add_card(conn)
    path = write_csv(tmp_path, f"{key},PSA,10,2026-11-30,420.00,,USD,\n")

    with pytest.raises(ValueError) as excinfo:
        graded.import_file(conn, path, source_id=source_id)

    assert "user_export" in str(excinfo.value)
    assert conn.execute("SELECT COUNT(*) FROM graded_sale").fetchone()[0] == 0


def test_the_cli_refuses_a_marketplace_source_without_a_traceback(conn, tmp_path, capsys):
    from scripts.import_graded_sales import main

    key = add_card(conn)
    path = write_csv(tmp_path, f"{key},PSA,10,2026-11-30,420.00,,USD,\n")
    db_path = conn.execute("PRAGMA database_list").fetchone()["file"]

    code = main([str(path), "--source", "tcgcsv_live", "--db", db_path])

    assert code == 2
    assert "refused" in capsys.readouterr().out


def test_the_source_must_be_registered_before_a_sale_can_name_it(conn):
    assert (
        conn.execute("SELECT access_basis FROM source WHERE source_id = 'ebay_csv'").fetchone()[
            "access_basis"
        ]
        == "user_export"
    )


def test_the_template_is_a_header_a_file_can_start_from(capsys):
    from scripts.import_graded_sales import main

    assert main(["--template"]) == 0
    header = capsys.readouterr().out.splitlines()[0]
    assert header.startswith("card_key,grading_company,grade,sold_on,price")
