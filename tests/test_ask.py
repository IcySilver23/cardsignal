"""Ask AI: stored rows only, local model, numeric check and honest fallback."""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from packages.common import db
from services.api import ask, main, watchlist as watch_queries

NOW = "2026-12-06T00:00:00Z"


@pytest.fixture()
def client(conn):
    path = conn.execute("PRAGMA database_list").fetchone()["file"]

    def read_connection():
        request_conn = db.connect(path, readonly=True)
        try:
            yield request_conn
        finally:
            request_conn.close()

    main.app.dependency_overrides[main.get_conn] = read_connection
    with TestClient(main.app) as test_client:
        yield test_client
    main.app.dependency_overrides.clear()


def add_card(
    conn,
    *,
    name: str = "Umbreon",
    card_key: str = "pokemon:en:neo2:13:normal",
    local_id: str = "13",
) -> str:
    conn.execute(
        """INSERT OR IGNORE INTO card_set
             (set_id, game_id, lang, name, metadata_source, updated_at)
           VALUES ('neo2', 'pokemon', 'en', 'Neo Discovery', 'tcgdex_meta', ?)""",
        (NOW,),
    )
    conn.execute(
        """INSERT INTO card
             (card_key, game_id, set_id, lang, local_id, name, variant, rarity,
              image_url, metadata_source, metadata_confidence, created_at, updated_at)
           VALUES (?, 'pokemon', 'neo2', 'en', ?, ?, 'normal', 'Rare',
                   'https://img/umbreon.webp', 'tcgdex_meta', 1.0, ?, ?)""",
        (card_key, local_id, name, NOW, NOW),
    )
    conn.commit()
    return card_key


def add_signal(
    conn,
    card_key: str,
    *,
    price: float = 22.23,
    asof: str = "2026-12-14",
    change_30: float = -12.0,
    change_90: float = 18.0,
) -> None:
    conn.execute(
        """INSERT INTO card_signal
             (card_key, product_id, price, asof, change_30, change_90, computed_at)
           VALUES (?, 'test:1:default', ?, ?, ?, ?, ?)""",
        (card_key, price, asof, change_30, change_90, NOW),
    )
    conn.commit()


def prompt_data(messages) -> dict:
    content = messages[-1]["content"]
    assert "DATA:\n" in content
    return json.loads(content.split("DATA:\n", 1)[1])


def test_answer_numbers_must_match_the_stored_rows() -> None:
    context = {
        "site": {"cards": 32243},
        "top_movers": {"cards": [{"change_90": 768.44, "observed_price": 19.54}]},
        "forecast": {"thresholds": {"rise_min_probability": 0.6}},
        "asof": "2026-12-06",
    }

    assert ask.check_answer("The top card rose 768.4% to $19.54.", context) == []
    assert ask.check_answer("The site has 32,243 cards.", context) == []
    assert ask.check_answer("The rise line is 60%.", context) == []
    assert ask.check_answer("It was observed on 2026-12-06.", context) == []
    assert ask.check_answer("1. First card\n2. Second card", context) == []

    assert ask.check_answer("The top card rose 999.9%.", context) != []
    assert ask.check_answer("The rise line is 80%.", context) != []
    assert ask.check_answer("It was observed on 2026-12-07.", context) != []
    assert ask.check_answer("See https://example.com for more.", context) != []
    assert ask.check_answer("It has a 10% chance.", {"chance_of_10_pct": 60.0}) != []


def test_an_ungrounded_reply_gets_one_rewrite_and_can_pass(
    conn, monkeypatch
) -> None:
    replies = iter(["The price is $999.99.", "The stored rows have no price for it."])
    calls = []

    def fake_chat(messages):
        calls.append(messages)
        return next(replies)

    monkeypatch.setattr(ask, "_chat", fake_chat)

    body = ask.answer(conn, "What is the price of a card?")

    assert body["verified"] is True
    assert body["answer"] == "The stored rows have no price for it."
    assert len(calls) == 2


def test_a_reply_that_stays_ungrounded_returns_an_honest_fallback(
    conn, monkeypatch
) -> None:
    replies = iter(["The price is $999.99.", "The price is $777.77."])

    monkeypatch.setattr(ask, "_chat", lambda messages: next(replies))

    body = ask.answer(conn, "What is the price of a card?")

    assert body["verified"] is False
    assert body["answer"] == ask.FALLBACK_ANSWER


def test_ask_api_sends_stored_card_rows_and_returns_sources(
    client, conn, monkeypatch
) -> None:
    key = add_card(conn)
    seen = {}

    def fake_chat(messages):
        seen["messages"] = messages
        return "Umbreon is card 13 in Neo Discovery."

    monkeypatch.setattr(ask, "_chat", fake_chat)

    response = client.post("/api/v1/ask", json={"question": "Tell me about Umbreon"})

    assert response.status_code == 200
    body = response.json()
    assert body["verified"] is True
    assert body["answer"] == "Umbreon is card 13 in Neo Discovery."
    assert body["sources"][0]["card_key"] == key
    assert "Umbreon" in body["sources"][0]["label"]
    prompt = seen["messages"][-1]["content"]
    assert "QUESTION:" in prompt and "DATA:" in prompt
    assert "Neo Discovery" in prompt
    assert "https://img/umbreon.webp" not in prompt, "image URLs are not answer data"


def test_ask_api_reports_when_the_local_model_is_unavailable(
    client, conn, monkeypatch
) -> None:
    def down(messages):
        raise ask.AskError("Ask AI cannot reach the local model.", 503)

    monkeypatch.setattr(ask, "_chat", down)

    response = client.post("/api/v1/ask", json={"question": "What are the top movers?"})

    assert response.status_code == 503
    assert "cannot reach" in response.json()["detail"]


def test_watchlist_question_sends_saved_cards_and_returns_sources(
    client, conn, monkeypatch
) -> None:
    key = add_card(conn, name="Pikachu")
    add_signal(conn, key)
    watch_queries.add_watch(conn, key)
    seen = {}

    def fake_chat(messages):
        seen["messages"] = messages
        return "Pikachu is on your watchlist at $22.23, observed 2026-12-14."

    monkeypatch.setattr(ask, "_chat", fake_chat)

    response = client.post("/api/v1/ask", json={"question": "What is on my watchlist?"})

    assert response.status_code == 200
    body = response.json()
    assert body["verified"] is True
    assert body["answer"] == "Pikachu is on your watchlist at $22.23, observed 2026-12-14."
    assert body["sources"][0]["card_key"] == key
    data = prompt_data(seen["messages"])
    watch = data["watchlist"]
    assert watch["count"] == 1
    card = watch["cards"][0]
    assert card["name"] == "Pikachu"
    assert card["price_usd"] == pytest.approx(22.23)
    assert card["price_date"] == "2026-12-14"
    assert "1 saved card" in watch["summary"]
    assert set(data["how_to"]) == {"watchlist"}
    assert "heart" in data["how_to"]["watchlist"]["add_steps"]
    assert "Remove" in data["how_to"]["watchlist"]["remove_steps"]


def test_alerts_question_sends_rules_and_met_state(client, conn, monkeypatch) -> None:
    key = add_card(conn, name="Voltorb")
    add_signal(conn, key, price=20.0)
    watch_queries.add_rule(conn, key, "price_below", 25.0)
    watch_queries.add_rule(conn, key, "price_above", 30.0)
    seen = {}

    def fake_chat(messages):
        seen["messages"] = messages
        return (
            "Voltorb is on your watchlist. The Price at or below $25.00 rule is met. "
            "The Price at or above $30.00 rule is not met."
        )

    monkeypatch.setattr(ask, "_chat", fake_chat)

    response = client.post("/api/v1/ask", json={"question": "Which of my alerts are met?"})

    assert response.status_code == 200
    body = response.json()
    assert body["verified"] is True
    assert body["sources"][0]["card_key"] == key
    alerts = prompt_data(seen["messages"])["alerts"]
    assert alerts["rules_count"] == 2
    assert alerts["met_count"] == 1
    by_condition = {rule["condition"]: rule for rule in alerts["rules"]}
    assert by_condition["Price at or below $25.00"]["met"] is True
    assert by_condition["Price at or above $30.00"]["met"] is False
    assert "2 alert rules" in alerts["summary"]
    assert "1 is met" in alerts["summary"]
    how_to = prompt_data(seen["messages"])["how_to"]
    assert set(how_to) == {"alerts"}
    assert "Add alert" in how_to["alerts"]["add_steps"]


def test_backup_question_sends_steps_and_automatic_backup_status(
    client, conn, monkeypatch
) -> None:
    seen = {}

    def fake_chat(messages):
        seen["messages"] = messages
        return (
            "Open My cards. Press Download backup to save the file. "
            "Press Upload backup to restore cards from a file. Existing cards stay and "
            "duplicates are ignored. The site also writes an automatic backup after "
            "every add or remove."
        )

    monkeypatch.setattr(ask, "_chat", fake_chat)

    response = client.post("/api/v1/ask", json={"question": "How do I back up my cards?"})

    assert response.status_code == 200
    body = response.json()
    assert body["verified"] is True
    data = prompt_data(seen["messages"])
    backup = data["how_to"]["backup"]
    assert "Download backup" in backup["backup_steps"]
    assert "Upload backup" in backup["restore_steps"]
    assert "data/backups/collection.json" in backup["automatic"]
    assert data["backup"]["auto_backup_exists"] is False
    assert data["backup"]["auto_backup_cards"] is None
    assert "top_movers" not in data, "back up must not pull the top-mover list"
    assert set(data["how_to"]) == {"backup"}
    assert body["sources"] == []


def test_site_help_question_sends_page_guide(client, monkeypatch) -> None:
    seen = {}

    def fake_chat(messages):
        seen["messages"] = messages
        return (
            "Use the top bar to open Discover, Buy, Forecast, Grade, My cards, Catalogue "
            "or About. Press the menu button on a narrow screen. Press the search icon or "
            "Ctrl K to search cards. Press Ask AI in the top bar to ask a question."
        )

    monkeypatch.setattr(ask, "_chat", fake_chat)

    response = client.post("/api/v1/ask", json={"question": "How do I use this site?"})

    assert response.status_code == 200
    body = response.json()
    assert body["verified"] is True
    data = prompt_data(seen["messages"])
    site = data["how_to"]["site"]
    assert [page["name"] for page in site["pages"]] == [
        "Discover",
        "Catalogue",
        "Buy",
        "Forecast",
        "Grade",
        "My cards",
        "About",
    ]
    assert "Ctrl K" in site["search"]
    assert "I own this" in site["card_page"]
    assert "Add to watchlist" in site["card_page"]
    assert set(data["how_to"]) == {"site"}


def test_chat_reports_a_stopped_ollama_with_a_short_message(monkeypatch) -> None:
    def fail(*args, **kwargs):
        raise ask.requests.ConnectionError("connection refused")

    monkeypatch.setattr(ask.requests, "post", fail)

    with pytest.raises(ask.AskError) as error:
        ask._chat([{"role": "user", "content": "hello"}])

    assert error.value.status_code == 503
    assert "Start Ollama" in error.value.detail
