"""Time helpers. Everything internal is UTC; the schedule is expressed in UTC."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def utcnow_iso() -> str:
    return utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")


def today_utc() -> date:
    return utcnow().date()


def parse_iso(value: str) -> datetime:
    text = value.replace("Z", "+00:00")
    dt = datetime.fromisoformat(text)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def date_range(start: date, end: date):
    """Inclusive date iteration."""
    cur = start
    while cur <= end:
        yield cur
        cur += timedelta(days=1)


def date_iso(d: date) -> str:
    return d.strftime("%Y-%m-%d")


def parse_date(value: str) -> date:
    return datetime.strptime(value, "%Y-%m-%d").date()
