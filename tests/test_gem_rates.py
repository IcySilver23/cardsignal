"""The observed chance of a 10: the set file's numbers, not a guess.

CardTrack's file holds comment lines, a set table, then era and year tables with other
headers. The parser has to read the first table only, date it from the PSA counts and
not from the CGC counts, and keep the counts when a printed rate disagrees with them.
"""

from __future__ import annotations

import urllib.request

import pytest

from scripts.import_gem_rates import download, match, normalised_code, observed_date, parse, store

SAMPLE = """# CardTrack data study: PSA 10 gem rate by set. Test edition, published 2026-10-17.
# PSA counts from GemRate as of 2026-10-13 (10 cards) or PSA's report of 2026-09-28 (2 cards); CGC as of 2026-10-16.
# Describes the cards people sent in, not the odds any one copy grades 10.

section,set_id,set,era,year,released,cards_with_psa_count,psa_graded,psa_10,psa_10_rate,one_in,two_most_graded_cards_share
set,sv8,Surging Sparks,scarlet-violet,2024,2024-11-08,250,1000,400,0.4000,3,0.1
set,sv09,Journey Together,scarlet-violet,2025,2025-03-28,190,1000,400,0.5000,2,0.1
set,zz9,Not In The Catalogue,x,2000,2000-01-01,10,100,10,0.1000,10,0.2

section,group,cards,psa_graded,psa_10,psa_10_rate,one_in
all,all,450,2100,810,0.3857,3
era,scarlet-violet,440,2000,800,0.4,3
"""


class FakeResponse:
    def __init__(self, body: bytes) -> None:
        self.body = body

    def read(self) -> bytes:
        return self.body

    def __enter__(self) -> "FakeResponse":
        return self

    def __exit__(self, *args: object) -> bool:
        return False


def test_download_writes_the_file_it_gets(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(urllib.request, "urlopen", lambda *a, **k: FakeResponse(SAMPLE.encode()))
    dest = tmp_path / "raw" / "gem.csv"
    text = download("https://example.test/data.csv", dest)
    assert "section,set_id,set" in text
    assert dest.read_text(encoding="utf-8") == text


def test_a_page_that_is_not_the_study_does_not_replace_the_last_copy(tmp_path, monkeypatch) -> None:
    dest = tmp_path / "gem.csv"
    dest.write_text("the last good copy", encoding="utf-8")
    monkeypatch.setattr(
        urllib.request, "urlopen", lambda *a, **k: FakeResponse(b"<html>sign in</html>")
    )
    with pytest.raises(ValueError, match="did not return the set file"):
        download("https://example.test/data.csv", dest)
    assert dest.read_text(encoding="utf-8") == "the last good copy"


def test_parse_reads_only_the_set_table_and_dates_it_from_the_psa_counts() -> None:
    rows, dated = parse(SAMPLE)
    assert [row["source_set_id"] for row in rows] == ["sv8", "sv09", "zz9"]
    # 2026-10-13 is the PSA date; 2026-10-16 is the CGC date and is not this table's.
    assert dated == "2026-10-13"
    first = rows[0]
    assert (first["graded_total"], first["ten_count"], first["rate"]) == (1000, 400, 0.4)
    assert first["set_name"] == "Surging Sparks"
    assert first["year"] == 2024


def test_a_printed_rate_that_disagrees_with_its_counts_is_not_used() -> None:
    # 400 of 1000 is 40%, not the 50% printed: the counts are where the rate came from.
    rows, _ = parse(SAMPLE)
    journey = rows[1]
    assert (journey["graded_total"], journey["ten_count"]) == (1000, 400)
    assert journey["rate"] == 0.4


def test_observed_date_ignores_a_cgc_date() -> None:
    assert observed_date("# PSA counts as of 2026-10-13; CGC as of 2026-10-16.") == "2026-10-13"
    assert observed_date("# no dates here") is None


def test_a_set_code_matches_across_leading_zeros() -> None:
    assert normalised_code("sv08") == normalised_code("sv8") == "sv8"
    assert normalised_code("me02.5") == normalised_code("me2.5") == "me2.5"
    by_name = {"surging sparks": "sv08"}
    by_code = {"sv8": "sv08"}
    row = {"set_name": "Surging Sparks", "source_set_id": "sv8"}
    assert match(row, by_name, by_code) == ("sv08", "name")
    # A name the catalogue writes differently still matches on the code.
    row = {"set_name": "Surging Sparks (EN)", "source_set_id": "sv8"}
    assert match(row, by_name, by_code) == ("sv08", "code")
    assert match({"set_name": "Nope", "source_set_id": "zz9"}, by_name, by_code) is None


def test_store_joins_on_the_catalogue_set_id_and_keeps_unmatched_sets(conn) -> None:
    conn.execute(
        """INSERT INTO card_set (set_id, game_id, lang, name, metadata_source, updated_at)
           VALUES ('sv08', 'pokemon', 'en', 'Surging Sparks', 'tcgdex_meta', '2026-12-10')"""
    )
    conn.commit()
    rows, dated = parse(SAMPLE)

    counts = store(conn, rows, observed_on=dated or "2026-10-13")
    assert counts == {"stored": 3, "matched_name": 1, "matched_code": 0, "unmatched": 2}

    stored = dict(conn.execute("SELECT set_id, rate FROM gem_rate").fetchall())
    assert stored["sv08"] == pytest.approx(0.4)
    # The catalogue's id is the key, and the source's id is kept for checking the match.
    assert conn.execute("SELECT source_set_id FROM gem_rate WHERE set_id = 'sv08'").fetchone()[0] == "sv8"
    # An unmatched set is still stored, under the source's own id.
    assert stored["zz9"] == pytest.approx(0.1)
    meta = conn.execute(
        "SELECT source, observed_on, source_url FROM gem_rate WHERE set_id = 'sv08'"
    ).fetchone()
    assert meta["source"] == "CardTrack"
    assert meta["observed_on"] == "2026-10-13"
    assert "cardtrack.com" in meta["source_url"]
