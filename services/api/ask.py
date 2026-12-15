"""Ask AI: answers from stored rows through the local Ollama model.

The model never sees SQL and never writes. This module builds a small read-only bundle
of stored rows (catalogue counts, matched cards, movers, buy list, forecast, grading,
the owner's collection, watchlist, alerts, backup notes or site help, depending on the
question), gives that bundle to the local
model, and checks every number in the reply against the bundle. A reply with a number
or date that is not in the bundle gets one rewrite request; if it still fails, the
caller gets an honest "could not verify" reply and the source rows instead.

No question is logged or stored. Answers use the local Ollama server only.
"""

from __future__ import annotations

import json
import os
import re
from typing import Any

import requests

from services.api import collection_backup, queries
from services.api import watchlist as watch_queries

MAX_QUESTION_CHARS = 600
FALLBACK_ANSWER = (
    "I could not produce a checked answer from the stored rows. "
    "Try asking about one card, the top movers, the buy list, your cards, your watchlist, "
    "alerts, backup steps or how to use the site."
)

_DATE_RE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")
_NUMBER_RE = re.compile(r"(?<![A-Za-z0-9])[+-]?\$?\d[\d,]*(?:\.\d+)?%?")
_TOLERANCE = 0.005  # relative tolerance, so a rounded copy of a quoted number can pass

_MOVER_RE = re.compile(
    r"\b(top|movers?|gains?|gainers?|biggest|rising|rose|climb\w*|increase\w*|hot)\b"
    r"|(?<!back )(?<!look )(?<!sign )(?<!set )\bup\b",
    re.I,
)
_BUY_RE = re.compile(
    r"\b(buy|cheap\w*|dips?|bargains?|under|below|budget|bottom|fall\w*|drop\w*|down)\b",
    re.I,
)
_FORECAST_RE = re.compile(
    r"\b(forecast\w*|predict\w*|probabilit\w*|chance|rise|sink\w*|direction|model)\b",
    re.I,
)
_HOLDINGS_RE = re.compile(
    r"\b(my\s+cards?|my\s+collection|collection|owned|holdings?|portfolio)\b", re.I
)
_GRADING_RE = re.compile(r"\b(grad(e|es|ed|ing)|psa|slabs?)\b", re.I)
_WATCH_RE = re.compile(
    r"\b(watchlist|watch\s+list|watched|watching|saved\s+(?:cards?|list|items?)|heart)\b",
    re.I,
)
_ALERT_RE = re.compile(
    r"\b(alerts?|alarms?|notif\w*|triggered|alert\s+rules?|rules?\s+met|met\s+rules?)\b",
    re.I,
)
_BACKUP_RE = re.compile(
    r"\b(back\s*up|backups?|download|upload|restore|export|import|"
    r"save\s+(?:my\s+)?cards?|saving\s+(?:my\s+)?cards?)\b",
    re.I,
)
_HELP_RE = re.compile(
    r"\b("
    r"how\s+(?:do|does|can|to|should)|where\s+(?:do|does|can|is|are)|"
    r"guide|help|steps?|instructions?|tutorial|use|using|page|pages|button|buttons|"
    r"menu|click|press|shortcut|keyboard|navigate|feature|features|site|work|works|"
    r"explain|explanation|mean|means|question|questions|"
    r"what\s+(?:can|do)\s+you\s+(?:answer|know)|what\s+can\s+i\s+ask|"
    r"what\s+(?:is|does)\s+(?:this|the)\s+(?:site|page|app)"
    r")\b",
    re.I,
)
_BUDGET_RE = re.compile(
    r"(?:under|below|budget(?:\s+of)?|less\s+than|up\s+to|max)\D{0,10}\$?\s*(\d+(?:\.\d+)?)",
    re.I,
)
_DOLLAR_RE = re.compile(r"\$\s*(\d+(?:\.\d+)?)")

_STOPWORDS = frozenset(
    """
    a about all an and any are as at be been best big biggest budget buy can card cards
    change changes cheap collection compare could current currently data did do does
    doing down drop falling find for forecast from gain gains get give good grade grading
    has have here high holdings hot how i in invest investment is it its latest less
    like list look looking low market me more most mover movers moving much my new news
    now of old on or over own owned psa portfolio potential predict prediction price
    prices profit profits recent recently recommendation rise rising safe sell set sets
    should show site sink sinking some strong tell than that the their them then there
    these they this those to today top under up value values want was week were what
    whats when where which who why will with worth would year you your
    add alert alerts answer back backup backups button buttons check download explain
    explanation feature features guide help instruction instructions met open page pages
    question questions remove restore rule rules save saved step steps triggered upload
    use using watch watched watching watchlist work works
    """.split()
)

SITE_HELP: dict[str, Any] = {
    "site": {
        "pages": [
            {"name": "Discover", "use": "Open the home page. See top movers, cards under $30 and price bands."},
            {"name": "Catalogue", "use": "Open the Catalogue to see every card. Use the filter chips, the sort menu, the Cards or Table switch, and the Previous or Next buttons."},
            {"name": "Buy", "use": "Open the Buy page for the buy list of cards in the lowest quarter of their one-year range. Pick a budget chip. The list is a screen on observed prices, not a forecast."},
            {"name": "Forecast", "use": "Open the Forecast page to see cards with a stored 90-day rise or sink call. Open a card to see its forecast and how it was tested."},
            {"name": "Grade", "use": "Open the Grade page to see cards ranked by expected profit after PSA fees, postage and the chance of a 10. Use the raw price age limit chips. Set postage to the grader in the postage box. Cards with missing data are listed apart."},
            {"name": "My cards", "use": "Open My cards to see the cards you own and each grading plan. Press I own this on a card page or list row to add a card. Press Remove to take one out. Pick the chance of a 10 chip or type auto. Set postage to the grader in the postage box. Press Download backup or Upload backup for a backup."},
            {"name": "About", "use": "Read where the data comes from and what the site can and cannot say."},
        ],
        "search": "Press the search icon in the top bar or press Ctrl K. Type a card name, set name, set code or card number. Press Esc to close a panel.",
        "card_page": "Press any card to open its page. See its chart, price, changes, forecast, grading and sources. Press I own this to add it to My cards. Press Add to watchlist to save it. Use the chart range buttons to change the time window.",
        "mobile": "On a narrow screen, press the menu button in the top bar to open the pages, search, watchlist, alerts and Ask AI.",
        "ask_ai": "Press Ask AI in the top bar or menu. Type a question and press Send. Ask AI uses stored site data only. It can answer about cards, top movers, buy list, forecast, grading, My cards, watchlist, alerts, backup and how to use the site. It cannot change your data, browse the web or give buying advice.",
    },
    "watchlist": {
        "add_steps": "To add a card to your watchlist: 1. Open any card tile or card page. 2. Press the heart on the card tile, or press Add to watchlist on the card page or list row.",
        "view_steps": "To open your watchlist: 1. Press the heart icon in the top bar. In the menu or footer, press Watchlist. 2. Each saved card shows its stored price, 30-print and 90-print changes, 90-day forecast and alert rules. Press Open to view a saved card.",
        "remove_steps": "To remove a saved card: 1. Open the watchlist. 2. Press Remove on the card. This also removes its alert rules.",
        "badge": "The heart icon badge shows the number of saved cards.",
    },
    "alerts": {
        "what": "An alert rule checks a saved card against the newest stored price signal and forecast. Alerts show on this site only. Nothing is emailed or sent as a phone notification.",
        "add_steps": "To add an alert rule: 1. Open the watchlist. 2. Find a saved card. 3. Pick a rule: price at or above a dollar value, price at or below a dollar value, 30-print or 90-print rise or fall by a percent, or predicted direction change. 4. Type a value when the rule needs one. 5. Press Add alert.",
        "check_steps": "To see met alerts: 1. Press the bell icon in the top bar, or press Alerts in the menu. 2. A rule with missing data shows not met and says what is missing.",
        "remove_steps": "To remove an alert rule: 1. Open the watchlist. 2. Press Remove beside the rule. Removing a saved card removes all its rules.",
    },
    "backup": {
        "backup_steps": "To back up your cards: 1. Open My cards. 2. Press Download backup. 3. The browser downloads a file named cardsignal-collection-YYYY-MM-DD.json. 4. Keep a copy somewhere safe outside the project. The site also saves an automatic backup after every add or remove.",
        "restore_steps": "To restore cards from a downloaded file: 1. Open My cards. 2. Press Upload backup. 3. Pick a CardSignal collection backup JSON file. 4. The site adds the cards in the file to My cards. Cards already in My cards stay. Duplicates are ignored. Cards not in the current catalogue are skipped and counted. The merged collection is saved to the automatic backup.",
        "automatic": "The site saves an automatic backup after every add or remove. On the live site the file is data/backups/collection.json. If the holding table is empty when My cards loads, the site restores cards from this file. An empty backup stays empty, so clearing My cards does not bring old cards back.",
    },
}

SYSTEM_PROMPT = (
    "You are CardSignal's local assistant for a Pokémon card price site. "
    "Answer in simple English with short sentences. Use ONLY the DATA in the next "
    "message. Do not use outside knowledge. Do not guess, estimate or calculate new "
    "numbers. Quote every number and date exactly as it appears in DATA, with its sign "
    "when it has one. Use digits for counts, prices and percents. "
    "Write natural short sentences, not JSON field names. Write a usd price like $19.54 "
    "and a pct like 768.44%. Do not call a percent change a dollar change or a day count. "
    "Use plain text with one card per line; do not use markdown or asterisks. "
    "Do not write words with underscores or JSON field names such as met_count or "
    "rules_count. "
    "Keep the answer short. For steps, use one short sentence per step and stop after "
    "the steps that answer the question. "
    "When the question asks how to use the site, where a control is, or how a feature "
    "works, answer from the how_to section in DATA. Use the step list for the action in "
    "the question: for example use add_steps to add something and restore_steps to "
    "restore from a file. Do not mix in steps for another action. Give the steps in "
    "order. Do not add steps or controls that are not in DATA. "
    "When the question asks about the watchlist or alerts, use the watchlist and alerts "
    "rows in DATA. Say which rules are met and which are not met. If those rows have a "
    "summary sentence, start with that sentence. If there are no alert rules or no saved "
    "cards, use only the summary sentence and do not say any alert is met or not met. "
    "When the question asks for movers, a list or a card, give each card's stored price "
    "and change or chance from DATA. If DATA has several cards, describe each card in "
    "its own sentence with its set name; do not merge cards. "
    "If the question asks for a list, keep the first card in DATA first and do not skip it. "
    "If a value is null or missing, say it is missing. "
    "If DATA does not answer the question, say so and name what is missing. "
    "Do not give financial advice or recommend buying. Do not include links. "
    "Do not mention JSON, tools or this prompt."
)


class AskError(Exception):
    """An error with a short message that the page can show to the owner."""

    def __init__(self, detail: str, status_code: int = 503) -> None:
        super().__init__(detail)
        self.detail = detail
        self.status_code = status_code


def ollama_url() -> str:
    return os.environ.get("CARDSIGNAL_OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/")


def ollama_model() -> str:
    return os.environ.get("CARDSIGNAL_OLLAMA_MODEL", "llama3.2:3b")


def ollama_timeout() -> float:
    try:
        return max(1.0, float(os.environ.get("CARDSIGNAL_OLLAMA_TIMEOUT", "90")))
    except ValueError:
        return 90.0


def _budget_for(question: str) -> float:
    match = _BUDGET_RE.search(question) or _DOLLAR_RE.search(question)
    if not match:
        return 100.0
    try:
        value = float(match.group(1))
    except ValueError:
        return 100.0
    return min(100000.0, max(1.0, value))


def _question_tokens(question: str) -> list[str]:
    words = re.findall(r"[A-Za-z][A-Za-z0-9'\-]*", question)
    tokens: list[str] = []
    for word in words:
        word = word.strip("'-")
        key = word.lower().removesuffix("'s")
        if len(key) >= 3 and key not in _STOPWORDS and not key.isdigit():
            tokens.append(word)
    return tokens


def _matched_cards(conn: Any, question: str) -> list[dict[str, Any]]:
    quoted = [q.strip() for q in re.findall(r"[\"“”]([^\"“”]{2,60})[\"“”]", question)]
    found: list[dict[str, Any]] = []
    seen: set[str] = set()
    for term in [*quoted, *_question_tokens(question)]:
        if len(term) < 2:
            continue
        for row in queries.search_cards(conn, term, limit=4):
            key = str(row["card_key"])
            if key in seen:
                continue
            seen.add(key)
            found.append(dict(row))
            if len(found) >= 6:
                return found
    return found


def _percent(value: Any) -> float | None:
    if value is None:
        return None
    try:
        return round(float(value) * 100, 2)
    except (TypeError, ValueError):
        return None


def _compact_card_detail(conn: Any, card_key: str) -> dict[str, Any] | None:
    card = queries.card_detail(conn, card_key)
    if card is None:
        return None
    forecast = card.get("forecast") or {}
    prediction = forecast.get("prediction") or {}
    signals = card.get("signals") or {}
    change_90 = signals.get("change_90") if isinstance(signals.get("change_90"), dict) else {}
    return {
        "name": card.get("name"),
        "set_name": card.get("set_name") or card.get("set_id"),
        "card_number": card.get("local_id"),
        "printing": card.get("variant"),
        "rarity": card.get("rarity"),
        "illustrator": card.get("illustrator"),
        "release_date": card.get("release_date"),
        "price": card.get("observed_price"),
        "currency": card.get("observed_currency"),
        "price_date": card.get("observed_date"),
        "price_basis": card.get("observed_measure"),
        "price_note": card.get("raw_note") or card.get("raw_refusal"),
        "change_30_prints_pct": card.get("observed_change30"),
        "change_90_prints_pct": card.get("change_90"),
        "change_window_prints": 90,
        "prints_in_90_days": card.get("prints_90"),
        "change_90_from_date": (change_90.get("from") or {}).get("date"),
        "change_90_from_price": (change_90.get("from") or {}).get("value"),
        "change_90_to_date": (change_90.get("to") or {}).get("date"),
        "change_90_to_price": (change_90.get("to") or {}).get("value"),
        "forecast": {
            "status": forecast.get("status"),
            "reason": forecast.get("reason"),
            "direction": prediction.get("direction"),
            "chance_of_rise_pct": _percent(prediction.get("probability_rise")),
            "chance_of_sink_pct": _percent(prediction.get("probability_sink")),
            "horizon_days": forecast.get("horizon_days"),
            "asof": prediction.get("asof"),
        },
        "owned": card.get("owned"),
    }


def _card_source(row: dict[str, Any]) -> dict[str, Any] | None:
    key = row.get("card_key")
    if not key:
        return None
    name = row.get("name") or str(key)
    set_label = row.get("set_name") or row.get("set_id") or ""
    number = row.get("local_id")
    label = f"{name} · {set_label}" if set_label else str(name)
    if number:
        label += f" #{number}"
    variant = str(row.get("variant") or "").replace("_", " ")
    if variant and variant != "normal":
        label += f" · {variant}"
    return {"card_key": str(key), "label": label}


def _watch_context(
    conn: Any,
) -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]]]:
    """Watched cards and alert rules from the watchlist query, trimmed for the prompt."""
    state = watch_queries.watchlist(conn)
    cards: list[dict[str, Any]] = []
    rules: list[dict[str, Any]] = []
    for row in state.get("results", []):
        forecast = row.get("forecast") or {}
        card_rules: list[dict[str, Any]] = []
        for rule in row.get("alerts") or []:
            entry = {
                "condition": rule.get("condition_text"),
                "kind": rule.get("kind"),
                "met": bool(rule.get("triggered")),
                "summary": rule.get("summary"),
                "value": rule.get("value_text"),
                "observed_on": rule.get("observed_on"),
                "reason": rule.get("reason"),
            }
            card_rules.append(entry)
            rules.append(
                {
                    "card_name": row.get("name"),
                    "set_name": row.get("set_name") or row.get("set_id"),
                    "card_number": row.get("local_id"),
                    **entry,
                }
            )
        cards.append(
            {
                "name": row.get("name"),
                "set_name": row.get("set_name") or row.get("set_id"),
                "card_number": row.get("local_id"),
                "price_usd": row.get("price"),
                "price_date": row.get("asof"),
                "change_30_prints_pct": row.get("change_30"),
                "change_90_prints_pct": row.get("change_90"),
                "forecast_status": forecast.get("status"),
                "forecast_direction": forecast.get("direction"),
                "chance_of_rise_pct": _percent(forecast.get("probability_rise")),
                "chance_of_sink_pct": _percent(forecast.get("probability_sink")),
                "alert_rules": card_rules,
            }
        )
    return state, cards, rules


def _backup_summary(conn: Any) -> dict[str, Any]:
    """Whether the automatic collection backup file exists and how many cards it holds."""
    path = collection_backup.backup_path(conn)
    exists = path.exists()
    cards = None
    if exists:
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            payload = None
        if isinstance(payload, dict):
            raw = payload.get("count")
            if isinstance(raw, int) and not isinstance(raw, bool):
                cards = raw
            elif isinstance(payload.get("holdings"), list):
                cards = len(payload["holdings"])
    return {
        "auto_backup_exists": exists,
        "auto_backup_cards": cards,
        "auto_backup_note": (
            "The automatic backup file is written after every collection add or remove. "
            "On the live site it is data/backups/collection.json."
        ),
    }


def build_context(conn: Any, question: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Read the stored rows the question needs, plus short source labels for the page."""
    context: dict[str, Any] = {"site": queries.site_brief(conn)}
    sources: list[dict[str, Any]] = []
    seen_sources: set[str] = set()

    def add_source(row: dict[str, Any]) -> None:
        source = _card_source(row)
        if source and source["card_key"] not in seen_sources:
            seen_sources.add(source["card_key"])
            sources.append(source)

    matches = _matched_cards(conn, question)
    if matches:
        context["matched_cards"] = [
            {
                "name": row.get("name"),
                "set_name": row.get("set_name") or row.get("set_id"),
                "card_number": row.get("local_id"),
                "printing": row.get("variant"),
                "price": row.get("observed_price"),
                "currency": row.get("observed_currency"),
                "price_date": row.get("observed_date"),
            }
            for row in matches[:3]
        ]
        details = []
        for row in matches[:2]:
            detail = _compact_card_detail(conn, str(row["card_key"]))
            if detail:
                details.append(detail)
        if details:
            context["cards"] = details
        for row in matches:
            add_source(row)

    if _MOVER_RE.search(question):
        body = queries.top_movers(conn, 3)
        rows = body.get("results", [])
        context["top_movers"] = {
            "rule": (body.get("rule") or {}).get("text"),
            "cards": [
                {
                    "name": row.get("name"),
                    "set_name": row.get("set_name"),
                    "card_number": row.get("local_id"),
                    "printing": row.get("variant"),
                    "price_usd": row.get("observed_price"),
                    "price_date": row.get("observed_date"),
                    "change_90_prints_pct": row.get("change_90"),
                    "prints_in_90_days": row.get("prints_90"),
                }
                for row in rows
            ],
        }
        for row in rows:
            add_source(row)

    if _BUY_RE.search(question):
        budget = _budget_for(question)
        body = queries.buy_rank(conn, budget, 5)
        rows = body.get("results", [])
        rule = body.get("rule") or {}
        context["buy_list"] = {
            "budget_usd": body.get("budget"),
            "total_matches": body.get("total"),
            "rule": rule.get("text"),
            "note": body.get("note"),
            "cards": [
                {
                    "name": row.get("name"),
                    "set_name": row.get("set_name"),
                    "card_number": row.get("local_id"),
                    "price_usd": row.get("price"),
                    "price_date": row.get("asof"),
                    "change_90_prints_pct": row.get("change_90"),
                    "change_30_prints_pct": row.get("change_30"),
                    "prints_in_90_days": row.get("prints_90"),
                    "range_position_pct": row.get("range_pct"),
                    "prior_90_print_price_usd": row.get("prior_90d"),
                }
                for row in rows
            ],
        }
        for row in rows:
            add_source(row)

    if _FORECAST_RE.search(question):
        rise = queries.forecast_cards(conn, "rise", 5)
        sink = queries.forecast_cards(conn, "sink", 5)

        def forecast_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
            return [
                {
                    "name": row.get("name"),
                    "set_name": row.get("set_name"),
                    "card_number": row.get("local_id"),
                    "price_usd": row.get("price"),
                    "price_date": row.get("asof"),
                    "direction": row.get("direction"),
                    "chance_of_rise_pct": _percent(row.get("probability_rise")),
                    "chance_of_sink_pct": _percent(row.get("probability_sink")),
                    "change_90_prints_pct": row.get("change_90"),
                    "prints_in_90_days": row.get("prints_90"),
                }
                for row in rows
            ]

        thresholds = rise.get("thresholds") or {}
        context["forecast"] = {
            "status": rise.get("status"),
            "reason": rise.get("reason"),
            "model_version": rise.get("model_version"),
            "horizon_days": rise.get("horizon_days"),
            "published_directions": rise.get("published_slices"),
            "rise_line_pct": _percent(thresholds.get("rise_min_probability")),
            "sink_line_pct": _percent(thresholds.get("sink_max_probability")),
            "rise_cards": forecast_rows(rise.get("results", [])),
            "sink_cards": forecast_rows(sink.get("results", [])),
        }
        for row in [*rise.get("results", []), *sink.get("results", [])]:
            add_source(row)

    if _HOLDINGS_RE.search(question):
        body = queries.holdings(conn)
        rows = body.get("results", [])
        context["collection"] = {
            "count": body.get("total"),
            "total_raw_usd": (body.get("totals") or {}).get("raw"),
            "expected_profit_after_grading_usd": (body.get("totals") or {}).get("expected_profit"),
            "chance_note": "Chance of a PSA 10.",
            "verdict_counts": {
                key: (body.get("totals") or {}).get(key)
                for key in ("grade", "sell_raw", "close_call", "no_data")
            },
            "cards": [
                {
                    "name": row.get("name"),
                    "set_name": row.get("set_name") or row.get("set_id"),
                    "card_number": row.get("local_id"),
                    "raw_price_usd": row.get("raw"),
                    "chance_of_10_pct": _percent((row.get("chance") or {}).get("rate")),
                    "chance_basis": (row.get("chance") or {}).get("basis"),
                    "verdict": (row.get("plan") or {}).get("verdict"),
                    "expected_profit_usd": (row.get("plan") or {}).get("expected_profit"),
                    "cost_to_grade_usd": (row.get("plan") or {}).get("cost"),
                }
                for row in rows[:10]
            ],
        }
        for row in rows:
            add_source(row)

    if _GRADING_RE.search(question):
        body = queries.grading_rank(conn, 5, 30)
        rows = body.get("results", [])
        context["grading"] = {
            "note": body.get("note"),
            "rule": (body.get("rule") or {}).get("text"),
            "assumptions": body.get("assumptions"),
            "cards": [
                {
                    "name": row.get("name"),
                    "set_name": row.get("set_name"),
                    "card_number": row.get("local_id"),
                    "raw_price_usd": row.get("raw"),
                    "psa10_guide_usd": row.get("psa10"),
                    "grade9_guide_usd": row.get("grade9"),
                    "expected_profit_usd": row.get("expected_profit"),
                    "verdict": row.get("verdict"),
                    "raw_price_date": row.get("raw_on"),
                    "guide_date": row.get("quote_on"),
                    "chance_of_10_pct": _percent((row.get("chance") or {}).get("rate")),
                    "chance_basis": (row.get("chance") or {}).get("basis"),
                    "chance_source": (row.get("chance") or {}).get("source"),
                }
                for row in rows
            ],
        }
        for row in rows:
            add_source(row)

    asks_watchlist = bool(_WATCH_RE.search(question))
    asks_alerts = bool(_ALERT_RE.search(question))
    if asks_watchlist or asks_alerts:
        watch_state, watch_cards, alert_rules = _watch_context(conn)
        for row in watch_state.get("results", [])[:12]:
            add_source(row)
        watched_total = int(watch_state.get("total") or 0)
        rules_total = int(watch_state.get("total_rules") or 0)
        met_total = int(watch_state.get("triggered") or 0)
        if asks_watchlist:
            summary = (
                "Your watchlist is empty."
                if watched_total == 0
                else (
                    f"You have {watched_total} saved card"
                    f"{'s' if watched_total != 1 else ''} on your watchlist. "
                    f"You have {rules_total} alert rule{'s' if rules_total != 1 else ''}, "
                    f"and {met_total} {'are' if met_total != 1 else 'is'} met."
                )
            )
            context["watchlist"] = {
                "summary": summary,
                "count": watched_total,
                "rules_count": rules_total,
                "met_count": met_total,
                "note": watch_state.get("note"),
                "cards": watch_cards[:12],
            }
        if asks_alerts:
            summary = (
                "You have no alert rules yet. Open the watchlist and add a rule to a saved card."
                if rules_total == 0
                else (
                    f"You have {rules_total} alert rule{'s' if rules_total != 1 else ''}. "
                    f"{met_total} {'are' if met_total != 1 else 'is'} met right now."
                )
            )
            context["alerts"] = {
                "summary": summary,
                "rules_count": rules_total,
                "met_count": met_total,
                "note": watch_queries.NOTE,
                "rules": alert_rules[:20],
            }

    asks_backup = bool(_BACKUP_RE.search(question))
    if asks_backup:
        context["backup"] = _backup_summary(conn)

    asks_help = bool(_HELP_RE.search(question))
    if asks_help and not (asks_watchlist or asks_alerts or asks_backup):
        context["how_to"] = {"site": SITE_HELP["site"]}
    if asks_watchlist:
        context.setdefault("how_to", {})["watchlist"] = SITE_HELP["watchlist"]
    if asks_alerts:
        context.setdefault("how_to", {})["alerts"] = SITE_HELP["alerts"]
    if asks_backup:
        context.setdefault("how_to", {})["backup"] = SITE_HELP["backup"]

    return context, sources[:10]


def _collect_allowed(
    value: Any, numbers: set[float], dates: set[str]
) -> None:
    if isinstance(value, bool) or value is None:
        return
    if isinstance(value, (int, float)):
        _add_number(numbers, float(value))
        return
    if isinstance(value, str):
        for day in _DATE_RE.findall(value):
            dates.add(day)
            for part in day.split("-"):
                _add_number(numbers, float(part))
        cleaned = _DATE_RE.sub(" ", value)
        for token in _NUMBER_RE.findall(cleaned):
            parsed = _parse_number(token)
            if parsed is not None:
                _add_number(numbers, parsed)
        return
    if isinstance(value, dict):
        # Only values count, not field names: a key like `psa10_guide_usd` must not
        # make an invented "10%" look grounded.
        for item in value.values():
            _collect_allowed(item, numbers, dates)
    elif isinstance(value, (list, tuple)):
        for item in value:
            _collect_allowed(item, numbers, dates)


def _add_number(numbers: set[float], value: float) -> None:
    numbers.add(round(value, 6))
    # A stored chance like 0.6317 may be quoted as 63.17%.
    if 0 < abs(value) <= 1:
        numbers.add(round(value * 100, 6))


def _parse_number(token: str) -> float | None:
    cleaned = token.replace("−", "-").replace("–", "-")
    cleaned = cleaned.replace("$", "").replace("%", "").replace(",", "").replace("+", "")
    if cleaned in ("", "-", ".", "-."):
        return None
    try:
        return float(cleaned)
    except ValueError:
        return None


def _number_allowed(value: float, allowed: set[float]) -> bool:
    for candidate in allowed:
        if candidate == 0:
            if abs(value) < 1e-9:
                return True
        elif abs(value - candidate) <= max(abs(candidate) * _TOLERANCE, 1e-4):
            return True
    return False


def check_answer(text: str, context: dict[str, Any]) -> list[str]:
    """Return reasons a reply cannot be shown, or an empty list when its numbers match."""
    if not text or not text.strip():
        return ["empty answer"]
    problems: list[str] = []
    if re.search(r"https?://", text, re.I):
        problems.append("link")
    numbers: set[float] = set()
    dates: set[str] = set()
    _collect_allowed(context, numbers, dates)

    for day in _DATE_RE.findall(text):
        if day not in dates:
            problems.append(day)
    cleaned = _DATE_RE.sub(" ", text).replace("−", "-").replace("–", "-")
    # "1." at the start of a line is list formatting, not a quoted data value.
    cleaned = re.sub(r"(?m)^\s{0,3}\d{1,2}[.)]\s+", "", cleaned)
    for token in _NUMBER_RE.findall(cleaned):
        value = _parse_number(token)
        if value is None:
            continue
        if not _number_allowed(value, numbers):
            problems.append(token)
    return problems


def _messages(question: str, context: dict[str, Any]) -> list[dict[str, str]]:
    data = json.dumps(context, ensure_ascii=False, indent=2)
    return [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": f"QUESTION:\n{question}\n\nDATA:\n{data}"},
    ]


def _chat(messages: list[dict[str, str]]) -> str:
    """One non-streaming call to the local Ollama chat endpoint."""
    model = ollama_model()
    body = {
        "model": model,
        "messages": messages,
        "stream": False,
        "options": {
            "temperature": 0,
            "top_p": 0.1,
            "num_predict": 500,
            "num_ctx": 8192,
        },
    }
    try:
        response = requests.post(
            f"{ollama_url()}/api/chat",
            json=body,
            timeout=(3.0, ollama_timeout()),
        )
    except requests.Timeout as exc:
        raise AskError(
            "The local model took too long to answer. Try a shorter question or try again.",
            504,
        ) from exc
    except requests.RequestException as exc:
        raise AskError(
            "Ask AI cannot reach the local model. Start Ollama on this computer, then try again.",
            503,
        ) from exc

    try:
        payload = response.json()
    except ValueError:
        payload = {}
    error_text = str(payload.get("error") or "") if isinstance(payload, dict) else ""
    if response.status_code == 404 or "not found" in error_text.lower():
        raise AskError(
            f"The local model {model} is not ready. Run: ollama pull {model}",
            503,
        )
    if not response.ok:
        raise AskError("The local model returned an error. Try again.", 502)
    message = payload.get("message") if isinstance(payload, dict) else None
    content = message.get("content") if isinstance(message, dict) else ""
    return str(content or "").strip()


def answer(conn: Any, question: str) -> dict[str, Any]:
    """Answer one question from stored rows through the local model, with a number check."""
    clean = (question or "").strip()
    if not clean:
        raise AskError("Type a question first.", 400)
    if len(clean) > MAX_QUESTION_CHARS:
        raise AskError(
            f"Keep the question to {MAX_QUESTION_CHARS} characters or less.", 400
        )

    context, sources = build_context(conn, clean)
    messages = _messages(clean, context)
    reply = _chat(messages)
    verified = not check_answer(reply, context)
    if not verified:
        rewrite = messages + [
            {"role": "assistant", "content": reply},
            {
                "role": "user",
                "content": (
                    "Rewrite the answer using only numbers and dates that appear in DATA. "
                    "Do not add other numbers. Keep it short and simple."
                ),
            },
        ]
        reply = _chat(rewrite)
        verified = not check_answer(reply, context)
    if not verified:
        reply = FALLBACK_ANSWER
    return {
        "question": clean,
        "answer": reply,
        "verified": verified,
        "model": ollama_model(),
        "sources": sources,
    }
