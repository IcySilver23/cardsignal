"""The watch list and on-site alert rules.

A rule is a plain question about the newest stored card_signal row or forecast:

* `price_above` / `price_below` — the USD marketplace price against a level.
* `move_30_up` / `move_30_down` — the 30-print change against a percent threshold.
* `move_90_up` / `move_90_down` — the 90-print change against a percent threshold.
* `direction_change` — the stored predicted direction differs from the prior run's.

The rule stores only the kind and the threshold. Whether it is met, the value behind
that answer and the day that value was observed are read when the site asks. A rule
with no usable observation is not met, and the reason it cannot be checked travels with
it instead of a false alert. Nothing here forecasts or fills a missing number.
"""

from __future__ import annotations

import math
import sqlite3
from typing import Any

from packages.common import db
from services.api import queries as card_queries

RULE_KINDS = (
    "price_above",
    "price_below",
    "move_30_up",
    "move_30_down",
    "move_90_up",
    "move_90_down",
    "direction_change",
)

KIND_LABELS = {
    "price_above": "Price at or above",
    "price_below": "Price at or below",
    "move_30_up": "30-print rise of at least",
    "move_30_down": "30-print fall of at least",
    "move_90_up": "90-print rise of at least",
    "move_90_down": "90-print fall of at least",
    "direction_change": "Predicted direction changes",
}

DIRECTION_LABELS = {
    "rise": "Predicted to rise",
    "sink": "Predicted to sink",
    "none": "No clear direction",
}

DIRECTION_WORDS = {
    "rise": "rise",
    "sink": "sink",
    "none": "no clear direction",
}

WATCH_SELECT = """
SELECT w.card_key, w.added_at,
       c.name, c.set_id, s.name AS set_name, c.local_id, c.variant,
       c.image_url, c.image_url_large,
       cs.price, cs.asof, cs.change_30, cs.change_90
  FROM watch_card w
  JOIN card c ON c.card_key = w.card_key
  LEFT JOIN card_set s ON s.set_id = c.set_id AND s.lang = c.lang
  LEFT JOIN card_signal cs ON cs.card_key = w.card_key
 ORDER BY w.added_at DESC, w.card_key
"""

RULE_SELECT = """
SELECT r.rule_id, r.card_key, r.kind, r.threshold, r.created_at,
       c.name, c.set_id, s.name AS set_name, c.local_id,
       c.image_url, c.image_url_large,
       cs.price, cs.asof, cs.change_30, cs.change_90,
       cf.direction AS forecast_direction,
       cf.previous_direction AS previous_direction,
       cf.asof AS forecast_asof, cf.computed_at AS forecast_computed_at,
       cf.previous_computed_at AS previous_computed_at
  FROM alert_rule r
  JOIN card c ON c.card_key = r.card_key
  LEFT JOIN card_set s ON s.set_id = c.set_id AND s.lang = c.lang
  LEFT JOIN card_signal cs ON cs.card_key = r.card_key
  LEFT JOIN card_forecast cf ON cf.card_key = r.card_key
 ORDER BY r.created_at, r.rule_id
"""

NOTE = (
    "Alerts are checked against the newest stored price signal and forecast for each "
    "watched card. A missing price, change or predicted direction leaves the rule "
    "unchecked and says why."
)


def _number(value: Any) -> float | None:
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _money(value: float) -> str:
    return f"${value:,.2f}"


def _percent(value: float) -> str:
    return f"{value:+.1f}%"


def _base(rule: dict[str, Any]) -> dict[str, Any]:
    kind = str(rule["kind"])
    label = KIND_LABELS[kind]
    if kind == "direction_change":
        threshold = None
        threshold_text = None
        condition_text = label
    else:
        threshold = float(rule["threshold"])
        threshold_text = _money(threshold) if kind.startswith("price_") else f"{threshold:g}%"
        condition_text = f"{label} {threshold_text}"
    return {
        "rule_id": int(rule["rule_id"]),
        "card_key": rule["card_key"],
        "kind": kind,
        "kind_label": label,
        "threshold": threshold,
        "threshold_text": threshold_text,
        "condition_text": condition_text,
        "created_at": rule.get("created_at"),
        "name": rule.get("name"),
        "local_id": rule.get("local_id"),
        "set_name": rule.get("set_name"),
        "set_id": rule.get("set_id"),
        "image_url": rule.get("image_url"),
    }


def _uncheckable(rule: dict[str, Any], reason: str) -> dict[str, Any]:
    return {
        **_base(rule),
        "triggered": False,
        "value": None,
        "value_text": None,
        "observed_on": rule.get("asof"),
        "reason": reason,
        "summary": f"{_base(rule)['condition_text']} — not checked: {reason}",
    }


def evaluate_rule(rule: dict[str, Any]) -> dict[str, Any]:
    """Whether one rule is met by the card's newest stored signal or forecast."""
    kind = str(rule["kind"])
    base = _base(rule)
    if kind == "direction_change":
        current = rule.get("forecast_direction")
        previous = rule.get("previous_direction")
        if not current:
            return _uncheckable(rule, "no current predicted direction is stored for this card")
        if not previous:
            return _uncheckable(
                rule,
                f"no earlier predicted direction is stored for this card (current "
                f"{DIRECTION_WORDS.get(str(current), str(current))})",
            )
        triggered = current != previous
        when = rule.get("forecast_asof") or rule.get("asof") or "date not stored"
        if triggered:
            summary = (
                f"Predicted direction changed from {DIRECTION_WORDS.get(str(previous), str(previous))} "
                f"to {DIRECTION_WORDS.get(str(current), str(current))} (forecast data {when})."
            )
        else:
            summary = (
                f"Predicted direction is still {DIRECTION_WORDS.get(str(current), str(current))} "
                f"(forecast data {when})."
            )
        return {
            **base,
            "triggered": triggered,
            "value": current,
            "value_text": DIRECTION_LABELS.get(str(current), str(current)),
            "observed_on": rule.get("forecast_asof"),
            "reason": None,
            "summary": summary,
            "current_direction": current,
            "previous_direction": previous,
        }
    threshold = float(rule["threshold"])
    if kind.startswith("price_"):
        price = _number(rule.get("price"))
        if price is None or price <= 0:
            return _uncheckable(rule, "no USD marketplace price is stored for this card")
        triggered = price >= threshold if kind == "price_above" else price <= threshold
        direction = "at or above" if kind == "price_above" else "at or below"
        value_text = _money(price)
        summary = (
            f"Price is {value_text}, {direction} your {_money(threshold)} level"
            f" (observed {rule.get('asof') or 'date not stored'})."
        )
        return {
            **base,
            "triggered": triggered,
            "value": price,
            "value_text": value_text,
            "observed_on": rule.get("asof"),
            "reason": None,
            "summary": summary,
        }

    window = "30" if kind.startswith("move_30") else "90"
    field = "change_30" if window == "30" else "change_90"
    value = _number(rule.get(field))
    if value is None:
        return _uncheckable(rule, f"no {window}-print change is stored for this card")
    up = kind.endswith("_up")
    triggered = value >= threshold if up else value <= -threshold
    direction = "rise" if up else "fall"
    value_text = _percent(value)
    summary = (
        f"{window}-print change is {value_text}, meeting your {direction} of at least "
        f"{threshold:g}% (observed {rule.get('asof') or 'date not stored'})."
    )
    return {
        **base,
        "triggered": triggered,
        "value": value,
        "value_text": value_text,
        "observed_on": rule.get("asof"),
        "reason": None,
        "summary": summary,
    }


def _forecast_view(conn: sqlite3.Connection, card_key: str) -> dict[str, Any]:
    """The model's position on one watched card, in the same words the card page uses."""
    state = card_queries.forecast_for(conn, card_key)
    prediction = state.get("prediction")
    if prediction:
        direction = prediction.get("direction")
        previous = prediction.get("previous_direction")
        return {
            "status": state["status"],
            "direction": direction,
            "direction_label": DIRECTION_LABELS.get(str(direction)),
            "probability_rise": prediction.get("probability_rise"),
            "probability_sink": prediction.get("probability_sink"),
            "asof": prediction.get("asof"),
            "computed_at": prediction.get("computed_at"),
            "previous_direction": previous,
            "previous_direction_label": DIRECTION_LABELS.get(str(previous)) if previous else None,
            "previous_computed_at": prediction.get("previous_computed_at"),
            "reason": state.get("reason"),
        }
    return {
        "status": state["status"],
        "direction": None,
        "direction_label": None,
        "probability_rise": None,
        "probability_sink": None,
        "asof": None,
        "computed_at": None,
        "previous_direction": None,
        "previous_direction_label": None,
        "previous_computed_at": None,
        "reason": state.get("reason"),
    }


def watchlist(conn: sqlite3.Connection) -> dict[str, Any]:
    """Every watched card, its newest observation, forecast direction and alert rules."""
    cards = [dict(row) for row in conn.execute(WATCH_SELECT)]
    rules = {
        int(row["rule_id"]): evaluate_rule(dict(row))
        for row in conn.execute(RULE_SELECT)
    }
    for card in cards:
        card["alerts"] = []
        card["forecast"] = _forecast_view(conn, card["card_key"])
    by_key = {card["card_key"]: card for card in cards}
    for rule in rules.values():
        card = by_key.get(rule["card_key"])
        if card is not None:
            card["alerts"].append(rule)
    triggered = sum(1 for rule in rules.values() if rule["triggered"])
    return {
        "total": len(cards),
        "total_rules": len(rules),
        "triggered": triggered,
        "results": cards,
        "note": NOTE,
    }


def alerts(conn: sqlite3.Connection) -> dict[str, Any]:
    """Only the rules whose condition the newest stored signal meets."""
    state = watchlist(conn)
    active = [
        rule
        for card in state["results"]
        for rule in card["alerts"]
        if rule["triggered"]
    ]
    return {
        "total_rules": state["total_rules"],
        "triggered": len(active),
        "evaluated_at": db.utcnow(),
        "results": active,
        "note": state["note"],
    }


def watch_count(conn: sqlite3.Connection) -> int:
    row = conn.execute("SELECT COUNT(*) FROM watch_card").fetchone()
    return int(row[0]) if row else 0


def rule_count(conn: sqlite3.Connection) -> int:
    row = conn.execute("SELECT COUNT(*) FROM alert_rule").fetchone()
    return int(row[0]) if row else 0


def add_watch(conn: sqlite3.Connection, card_key: str) -> int:
    conn.execute(
        "INSERT OR IGNORE INTO watch_card (card_key, added_at) VALUES (?, ?)",
        (card_key, db.utcnow()),
    )
    conn.commit()
    return watch_count(conn)


def remove_watch(conn: sqlite3.Connection, card_key: str) -> tuple[int, int]:
    """Remove a watched card and its rules; returns (watched cards, rules removed)."""
    removed_rules = conn.execute(
        "DELETE FROM alert_rule WHERE card_key = ?", (card_key,)
    ).rowcount
    conn.execute("DELETE FROM watch_card WHERE card_key = ?", (card_key,))
    conn.commit()
    return watch_count(conn), int(removed_rules or 0)


def add_rule(
    conn: sqlite3.Connection, card_key: str, kind: str, threshold: float | None = None
) -> dict[str, Any]:
    """Add a rule (idempotent for the same card, kind and threshold) and evaluate it."""
    kind = str(kind or "").strip().lower()
    if kind not in RULE_KINDS:
        raise ValueError(
            f"unknown alert kind {kind!r}; expected one of {', '.join(RULE_KINDS)}"
        )
    if kind == "direction_change":
        if threshold is not None:
            raise ValueError("a predicted direction change rule takes no threshold")
        amount: float | None = None
    else:
        if threshold is None:
            raise ValueError("this alert kind needs a threshold above zero")
        amount = float(threshold)
        if not math.isfinite(amount) or amount <= 0:
            raise ValueError("the alert threshold must be a real number above zero")
    now = db.utcnow()
    conn.execute(
        "INSERT OR IGNORE INTO watch_card (card_key, added_at) VALUES (?, ?)",
        (card_key, now),
    )
    conn.execute(
        """INSERT OR IGNORE INTO alert_rule (card_key, kind, threshold, created_at)
           VALUES (?, ?, ?, ?)""",
        (card_key, kind, amount, now),
    )
    conn.commit()
    select = RULE_SELECT.replace("ORDER BY r.created_at, r.rule_id", "")
    if kind == "direction_change":
        row = conn.execute(
            f"{select} WHERE r.card_key = ? AND r.kind = ? AND r.threshold IS NULL",
            (card_key, kind),
        ).fetchone()
    else:
        row = conn.execute(
            f"{select} WHERE r.card_key = ? AND r.kind = ? AND r.threshold = ?",
            (card_key, kind, amount),
        ).fetchone()
    if row is None:
        raise RuntimeError("the alert rule was not stored")
    result = evaluate_rule(dict(row))
    result["total_rules"] = rule_count(conn)
    return result


def remove_rule(conn: sqlite3.Connection, rule_id: int) -> tuple[bool, int]:
    cursor = conn.execute("DELETE FROM alert_rule WHERE rule_id = ?", (rule_id,))
    conn.commit()
    return bool(cursor.rowcount), rule_count(conn)
