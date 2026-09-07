"""Date labels shared by campus tool results and the agent's time context."""
from __future__ import annotations

from datetime import date

from telecom_agent.i18n import t


_WEEKDAY_KEYS = (
    "calendar.weekday.monday",
    "calendar.weekday.tuesday",
    "calendar.weekday.wednesday",
    "calendar.weekday.thursday",
    "calendar.weekday.friday",
    "calendar.weekday.saturday",
    "calendar.weekday.sunday",
)


def weekday_name(day: date, *, lang: str | None = None) -> str:
    return t(_WEEKDAY_KEYS[day.weekday()], lang=lang)


def date_label(day: date, *, lang: str | None = None) -> str:
    return f"{day.isoformat()} ({weekday_name(day, lang=lang)})"
