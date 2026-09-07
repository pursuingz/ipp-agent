"""Phase 6 — the shared date-context injected into the system prompt is the
Télécom (Europe/Paris) one, with no SJTU semester (xnm/xqm) / query_grades math.
"""
import datetime as dt

import pytest

from telecom_agent.agent import build_date_context
from telecom_agent.i18n import language_context


def _freeze_time(monkeypatch, instant):
    class FrozenDateTime(dt.datetime):
        @classmethod
        def now(cls, tz=None):
            return instant.astimezone(tz)

    monkeypatch.setattr(dt, "datetime", FrozenDateTime)


def test_build_date_context_is_paris():
    ctx = build_date_context()
    assert "Europe/Paris" in ctx


def test_build_date_context_has_no_sjtu_residue():
    ctx = build_date_context()
    for forbidden in ("学期", "xnm", "xqm", "query_grades"):
        assert forbidden not in ctx, f"SJTU residue leaked into date context: {forbidden!r}"


@pytest.mark.parametrize("lang", ["en", "fr", "zh"])
def test_date_context_supplies_full_current_week_in_english(monkeypatch, lang):
    _freeze_time(monkeypatch, dt.datetime(2026, 9, 7, 10, 0, tzinfo=dt.timezone.utc))
    with language_context(lang):
        ctx = build_date_context()
    assert "2026-09-07 12:00 (Monday), Europe/Paris" in ctx
    for label in (
        "2026-09-07 (Monday)", "2026-09-08 (Tuesday)", "2026-09-09 (Wednesday)",
        "2026-09-10 (Thursday)", "2026-09-11 (Friday)", "2026-09-12 (Saturday)",
        "2026-09-13 (Sunday)",
    ):
        assert label in ctx


def test_date_context_refreshes_paris_week_across_year_boundary(monkeypatch):
    _freeze_time(monkeypatch, dt.datetime(2026, 12, 31, 23, 30, tzinfo=dt.timezone.utc))
    ctx = build_date_context()
    assert "2027-01-01 00:30 (Friday), Europe/Paris" in ctx
    assert "2026-12-28 (Monday)" in ctx
    assert "2027-01-03 (Sunday)" in ctx

    _freeze_time(monkeypatch, dt.datetime(2027, 1, 3, 23, 30, tzinfo=dt.timezone.utc))
    ctx = build_date_context()
    assert "2027-01-04 00:30 (Monday), Europe/Paris" in ctx
    assert "2027-01-04 (Monday)" in ctx
    assert "2027-01-10 (Sunday)" in ctx
    assert "2026-12-28 (Monday)" not in ctx
