"""tests/test_schedule_collect.py — TDD tests for collect_schedule() aggregator (T2)."""
from __future__ import annotations

import datetime
from datetime import timedelta
from zoneinfo import ZoneInfo

import pytest

from telecom_agent.campus.schools import School
from telecom_agent.campus.synapses import SynapsesAuthError, SynapsesError

PARIS_TZ = ZoneInfo("Europe/Paris")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _school(school_id: str, priority: int = 1) -> School:
    return School(
        id=school_id,
        enabled=True,
        priority=priority,
        sso="cerbere",
        moodle_base_url=f"https://moodle.{school_id}.example",
        moodle_saml_idp=None,
        synapses_base_url=f"https://synapses.{school_id}.example",
        synapses_saml_idp="https://idp.example/saml2/idp",
    )


def _start(day: int, hour: int = 8) -> datetime.datetime:
    return datetime.datetime(2025, 9, day, hour, 30, 0, tzinfo=PARIS_TZ)


def _event(school_id: str, title: str, day: int, hour: int = 8) -> dict:
    return {
        "platform": "SynapseS",
        "school": school_id,
        "title": title,
        "start": _start(day, hour),
        "end": _start(day, hour) + timedelta(hours=1),
        "room": "1A23",
        "type": "Cours magistral",
        "description": "Course X",
    }


# ---------------------------------------------------------------------------
# Test 1: Union + sort — two schools, interleaved start datetimes → sorted
# ---------------------------------------------------------------------------

def test_union_and_sort(monkeypatch):
    school_a = _school("school-a")
    school_b = _school("school-b")

    canned_sessions = {
        "school-a": {"cookies": {"synapses.school-a.example": {"x": "1"}}},
        "school-b": {"cookies": {"synapses.school-b.example": {"x": "1"}}},
    }
    canned_events = {
        "school-a": [
            _event("school-a", "A-early", 15, 8),
            _event("school-a", "A-late", 18, 8),
        ],
        "school-b": [
            _event("school-b", "B-mid1", 16, 10),
            _event("school-b", "B-mid2", 17, 14),
        ],
    }

    def fake_load_session(school_id):
        return canned_sessions[school_id]

    def fake_synapses_schedule(school, session, *, start, end):
        return list(canned_events[school.id])

    monkeypatch.setattr(
        "telecom_agent.campus.schedule.load_session", fake_load_session
    )
    monkeypatch.setattr(
        "telecom_agent.campus.schedule.synapses_schedule", fake_synapses_schedule
    )

    from telecom_agent.campus.schedule import collect_schedule

    result = collect_schedule(schools=[school_a, school_b])

    assert len(result) == 4
    starts = [r["start"] for r in result]
    assert starts == sorted(starts), "Result must be sorted ascending by start"
    assert result[0]["title"] == "A-early"
    assert result[1]["title"] == "B-mid1"
    assert result[2]["title"] == "B-mid2"
    assert result[3]["title"] == "A-late"


# ---------------------------------------------------------------------------
# Test 2: Per-school error isolation — SynapsesAuthError for school A
# ---------------------------------------------------------------------------

def test_auth_error_skips_school(monkeypatch, capsys):
    school_a = _school("school-auth-err")
    school_b = _school("school-ok")

    b_items = [
        _event("school-ok", "B-item1", 15),
        _event("school-ok", "B-item2", 16),
    ]

    def fake_load_session(school_id):
        return {"cookies": {}}

    def fake_synapses_schedule(school, session, *, start, end):
        if school.id == "school-auth-err":
            raise SynapsesAuthError("no SynapseS session cookies for 'school-auth-err'")
        return list(b_items)

    monkeypatch.setattr(
        "telecom_agent.campus.schedule.load_session", fake_load_session
    )
    monkeypatch.setattr(
        "telecom_agent.campus.schedule.synapses_schedule", fake_synapses_schedule
    )

    from telecom_agent.campus.schedule import collect_schedule

    result = collect_schedule(schools=[school_a, school_b])

    assert len(result) == 2
    assert all(r["school"] == "school-ok" for r in result)

    captured = capsys.readouterr()
    assert "school-auth-err" in captured.out


# ---------------------------------------------------------------------------
# Test 3: Per-school error isolation — SynapsesError is also caught
# ---------------------------------------------------------------------------

def test_synapses_error_skips_school(monkeypatch, capsys):
    school_a = _school("school-err")
    school_b = _school("school-ok")

    def fake_load_session(school_id):
        return {"cookies": {}}

    def fake_synapses_schedule(school, session, *, start, end):
        if school.id == "school-err":
            raise SynapsesError("response was not a JSON list")
        return [_event(school.id, "item", 15)]

    monkeypatch.setattr(
        "telecom_agent.campus.schedule.load_session", fake_load_session
    )
    monkeypatch.setattr(
        "telecom_agent.campus.schedule.synapses_schedule", fake_synapses_schedule
    )

    from telecom_agent.campus.schedule import collect_schedule

    result = collect_schedule(schools=[school_a, school_b])

    assert len(result) == 1
    assert result[0]["school"] == "school-ok"

    captured = capsys.readouterr()
    assert "school-err" in captured.out


# ---------------------------------------------------------------------------
# Test 4: Default window = current ISO week (Mon–Sun date objects) in PARIS_TZ
# ---------------------------------------------------------------------------

def test_default_window_is_current_iso_week(monkeypatch):
    school = _school("school-x")
    received: dict = {}

    def fake_load_session(school_id):
        return {"cookies": {}}

    def fake_synapses_schedule(school, session, *, start, end):
        received["start"] = start
        received["end"] = end
        return []

    monkeypatch.setattr(
        "telecom_agent.campus.schedule.load_session", fake_load_session
    )
    monkeypatch.setattr(
        "telecom_agent.campus.schedule.synapses_schedule", fake_synapses_schedule
    )

    from telecom_agent.campus.schedule import collect_schedule

    collect_schedule(schools=[school])

    today = datetime.datetime.now(PARIS_TZ).date()
    monday = today - timedelta(days=today.weekday())
    sunday = monday + timedelta(days=6)

    assert received["start"] == monday
    assert received["end"] == sunday
    assert isinstance(received["start"], datetime.date)
    assert isinstance(received["end"], datetime.date)
    assert received["start"].weekday() == 0  # Monday
    assert received["end"].weekday() == 6     # Sunday


# ---------------------------------------------------------------------------
# Test 5: Explicit start/end are passed through verbatim (no defaulting)
# ---------------------------------------------------------------------------

def test_explicit_window_passed_through(monkeypatch):
    school = _school("school-x")
    received: dict = {}

    def fake_load_session(school_id):
        return {"cookies": {}}

    def fake_synapses_schedule(school, session, *, start, end):
        received["start"] = start
        received["end"] = end
        return []

    monkeypatch.setattr(
        "telecom_agent.campus.schedule.load_session", fake_load_session
    )
    monkeypatch.setattr(
        "telecom_agent.campus.schedule.synapses_schedule", fake_synapses_schedule
    )

    from telecom_agent.campus.schedule import collect_schedule

    s = datetime.date(2025, 3, 3)
    e = datetime.date(2025, 3, 9)
    collect_schedule(schools=[school], start=s, end=e)

    assert received["start"] == s
    assert received["end"] == e


# ---------------------------------------------------------------------------
# Test 6: Empty schools list → []
# ---------------------------------------------------------------------------

def test_empty_schools_list(monkeypatch):
    call_log: list = []

    def fake_load_session(school_id):
        call_log.append(school_id)
        return {}

    def fake_synapses_schedule(school, session, *, start, end):
        call_log.append(school.id)
        return []

    monkeypatch.setattr(
        "telecom_agent.campus.schedule.load_session", fake_load_session
    )
    monkeypatch.setattr(
        "telecom_agent.campus.schedule.synapses_schedule", fake_synapses_schedule
    )

    from telecom_agent.campus.schedule import collect_schedule

    result = collect_schedule(schools=[])

    assert result == []
    assert call_log == []


# ---------------------------------------------------------------------------
# Test 7: schools=None uses the config accessor
# ---------------------------------------------------------------------------

def test_none_uses_config_accessor(monkeypatch):
    school = _school("cfg-school")
    config_calls: list = []

    class FakeCfg:
        def enabled_schools(self):
            config_calls.append(True)
            return [school]

    def fake_load_session(school_id):
        return {"cookies": {}}

    def fake_synapses_schedule(school_obj, session, *, start, end):
        return [_event(school_obj.id, "item", 15)]

    monkeypatch.setattr(
        "telecom_agent.campus.schedule.load_session", fake_load_session
    )
    monkeypatch.setattr(
        "telecom_agent.campus.schedule.synapses_schedule", fake_synapses_schedule
    )

    import telecom_agent.config as config_mod
    monkeypatch.setattr(config_mod, "cfg", FakeCfg())

    from telecom_agent.campus.schedule import collect_schedule

    result = collect_schedule(schools=None)

    assert config_calls == [True], "cfg.enabled_schools() must have been called"
    assert len(result) == 1
    assert result[0]["school"] == "cfg-school"
