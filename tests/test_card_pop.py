"""A card's own PSA 10 rate, read through CompsAPI.

The network is never touched: a fake session stands in for CompsAPI. The rules pinned
here are the ones that keep a wrong card's rate off the page — the answer must name this
card's number and name, the rate is computed from the counts, and a missing key is a
refusal rather than a silent skip.
"""

from __future__ import annotations

import pytest

from services.workers import card_pop

CARD = {
    "card_key": "pokemon:en:sv08:238:holofoil",
    "name": "Pikachu ex",
    "set_id": "sv08",
    "set_name": "Surging Sparks",
    "local_id": "238",
}


def answer(**overrides) -> dict:
    payload = {
        "ok": True,
        "spec_id": "12168502",
        "gem_rate": 34.93,
        "total_graded": 320696,
        "grades": {
            "9": {"graded": 200000, "qualifier": 0, "total": 200000},
            "10": {"graded": 112012, "qualifier": 0, "total": 112012},
        },
        "psa_spec_url": "https://www.psacard.com/spec/psa/12168502",
        "resolved_from": {
            "card": {"subject": "Pikachu ex", "number": "238", "set": "Surging Sparks"}
        },
    }
    payload.update(overrides)
    return payload


class FakeResponse:
    def __init__(self, status_code: int = 200, body: dict | None = None) -> None:
        self.status_code = status_code
        self._body = body or {}
        self.text = str(self._body)

    def json(self) -> dict:
        return self._body


class FakeSession:
    def __init__(self, response: FakeResponse) -> None:
        self.response = response
        self.calls: list[dict] = []

    def get(self, url: str, **kwargs) -> FakeResponse:
        self.calls.append({"url": url, **kwargs})
        return self.response


def test_the_rate_is_computed_from_the_counts_not_copied_from_gem_rate() -> None:
    row = card_pop.to_population(CARD, answer(gem_rate=99.0))
    assert row["ten_count"] == 112012
    assert row["graded_total"] == 320696
    assert row["rate"] == pytest.approx(112012 / 320696)
    assert row["spec_id"] == "12168502"
    assert row["source"] == "CompsAPI (PSA population)"
    assert row["matched_number"] == "238"


def test_a_number_that_is_not_this_card_is_refused() -> None:
    payload = answer()
    payload["resolved_from"]["card"]["number"] = "239"
    with pytest.raises(card_pop.Refusal, match="card number"):
        card_pop.to_population(CARD, payload)


def test_a_name_that_is_not_this_card_is_refused() -> None:
    payload = answer()
    payload["resolved_from"]["card"]["subject"] = "Pikachu"
    with pytest.raises(card_pop.Refusal, match="matched"):
        card_pop.to_population(CARD, payload)


def test_an_answer_that_names_no_card_is_refused() -> None:
    with pytest.raises(card_pop.Refusal, match="did not say which card"):
        card_pop.to_population(CARD, answer(resolved_from={}))


def test_a_report_with_no_grade_ten_count_is_refused() -> None:
    with pytest.raises(card_pop.Refusal, match="grade 10"):
        card_pop.to_population(CARD, answer(grades={"9": {"graded": 10}}))


def test_counts_that_do_not_fit_are_refused() -> None:
    with pytest.raises(card_pop.Refusal, match="do not fit"):
        card_pop.to_population(CARD, answer(grades={"10": {"graded": 500}}, total_graded=100))


def test_a_spec_the_owner_chose_is_read_without_a_match() -> None:
    payload = answer(resolved_from=None)
    row = card_pop.from_spec(CARD, payload, "Foil · 1st Edition-Charizard · Pokemon Base Set Pack")
    assert row["rate"] == pytest.approx(112012 / 320696)
    assert row["spec_source"] == "user"
    assert "chosen by you" in row["source"]
    assert row["matched_name"] == "Foil · 1st Edition-Charizard · Pokemon Base Set Pack"


def test_a_chosen_spec_with_no_grade_ten_count_is_refused() -> None:
    with pytest.raises(card_pop.Refusal, match="grade 10"):
        card_pop.from_spec(CARD, answer(grades={"9": {"graded": 10}}))


def test_fetch_spec_asks_by_id_and_lookup_asks_by_keyword() -> None:
    session = FakeSession(FakeResponse(200, answer()))
    card_pop.fetch_spec("9788413", key="k", session=session)
    assert session.calls[0]["params"] == {"spec": "9788413"}

    session = FakeSession(FakeResponse(200, {"results": [{"spec_id": 1}]}))
    found = card_pop.lookup("Base Set Charizard", limit=25, key="k", session=session)
    assert found == [{"spec_id": 1}]
    assert session.calls[0]["url"].endswith("/lookup")
    assert session.calls[0]["params"] == {"q": "Base Set Charizard", "limit": 25}


def test_the_picker_lists_only_cards_from_this_set() -> None:
    base = {"set_name": "Base Set"}
    in_set = card_pop.in_set
    label_for = card_pop.label_for
    assert in_set({"set": "Pokemon Base Set Pack"}, base)
    assert not in_set({"set": "Pokemon Chinese Sun & Moon All Stars Collection"}, base)
    assert label_for({"subject": "Foil", "variety": "1st Edition-Charizard", "set": "Pokemon Base Set Pack", "year": "1999"}) == (
        "Foil · 1st Edition-Charizard · Pokemon Base Set Pack · 1999"
    )


def test_the_query_names_the_set_the_card_and_its_number() -> None:
    assert card_pop.query_for(CARD) == "Surging Sparks Pikachu ex 238"


def test_fetch_sends_the_key_and_the_query() -> None:
    session = FakeSession(FakeResponse(200, answer()))
    card_pop.fetch("Surging Sparks Pikachu ex 238", key="test-key", session=session)
    call = session.calls[0]
    assert call["url"].endswith("/population")
    assert call["params"] == {"q": "Surging Sparks Pikachu ex 238"}
    assert call["headers"]["X-API-Key"] == "test-key"


def test_a_rejected_key_and_a_full_quota_are_errors() -> None:
    with pytest.raises(card_pop.ApiError, match="401"):
        card_pop.fetch("q", key="k", session=FakeSession(FakeResponse(401, {"ok": False})))
    with pytest.raises(card_pop.ApiError, match="429"):
        card_pop.fetch("q", key="k", session=FakeSession(FakeResponse(429, {"ok": False})))


def test_no_key_is_a_refusal_that_names_the_variable(monkeypatch, tmp_path) -> None:
    monkeypatch.delenv("COMPSAPI_KEY", raising=False)
    monkeypatch.setattr(card_pop, "KEY_FILE", tmp_path / "missing.key")
    with pytest.raises(card_pop.MissingCredential, match="COMPSAPI_KEY"):
        card_pop.api_key()


def test_the_key_can_come_from_a_local_file(monkeypatch, tmp_path) -> None:
    monkeypatch.delenv("COMPSAPI_KEY", raising=False)
    key_file = tmp_path / "compsapi.key"
    key_file.write_text("sk_live_from_file\n", encoding="utf-8")
    monkeypatch.setattr(card_pop, "KEY_FILE", key_file)
    assert card_pop.api_key() == "sk_live_from_file"


def test_a_vintage_card_with_no_collector_number_says_why_it_is_refused() -> None:
    payload = answer()
    payload["resolved_from"]["card"]["number"] = "000"
    with pytest.raises(card_pop.Refusal, match="without a collector number"):
        card_pop.to_population(CARD, payload)
