"""tests/test_ddl_collect.py — TDD tests for collect_ddls() aggregator (T4)."""
from __future__ import annotations

import datetime
from zoneinfo import ZoneInfo

import pytest

from telecom_agent.campus.moodle import DEFAULT_PAST_WINDOW, MoodleAuthError, MoodleWSError
from telecom_agent.campus.schools import School

PARIS_TZ = ZoneInfo("Europe/Paris")

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _school(school_id: str, priority: int = 1) -> School:
    return School(
        id=school_id,
        enabled=True,
        priority=priority,
        sso="",
        moodle_base_url=f"https://moodle.{school_id}.example",
        moodle_saml_idp=None,
        synapses_base_url=None,
        synapses_saml_idp=None,
    )


def _due(day: int) -> datetime.datetime:
    """Return a tz-aware datetime in June 2026 for a given day."""
    return datetime.datetime(2026, 6, day, 12, 0, 0, tzinfo=PARIS_TZ)


def _ddl(school_id: str, name: str, day: int) -> dict:
    return {
        "platform": "Moodle",
        "school": school_id,
        "course": "Course X",
        "name": name,
        "due": _due(day),
        "submitted": False,
        "url": f"https://moodle.{school_id}.example/mod/assign/view.php?id=1",
        "cmid": 1,
        "assignid": 1,
    }


# ---------------------------------------------------------------------------
# Test 1: Union + sort — two schools, interleaved due datetimes → 4 items sorted
# ---------------------------------------------------------------------------

def test_union_and_sort(monkeypatch):
    """Two schools each returning 2 items; result is all 4 sorted by due ascending."""
    school_a = _school("school-a")
    school_b = _school("school-b")

    canned_sessions = {
        "school-a": {"ws_token": "tok-a"},
        "school-b": {"ws_token": "tok-b"},
    }
    canned_ddls = {
        # school-a: days 5 and 20 (interleaved with school-b)
        "school-a": [
            _ddl("school-a", "A-early", 5),
            _ddl("school-a", "A-late", 20),
        ],
        # school-b: days 10 and 15 (interleaved with school-a)
        "school-b": [
            _ddl("school-b", "B-mid1", 10),
            _ddl("school-b", "B-mid2", 15),
        ],
    }

    def fake_load_session(school_id):
        return canned_sessions[school_id]

    def fake_moodle_ddls(
        school, session, *, include_past=False, past_window=DEFAULT_PAST_WINDOW
    ):
        return list(canned_ddls[school.id])

    monkeypatch.setattr("telecom_agent.campus.ddl.load_session", fake_load_session)
    monkeypatch.setattr("telecom_agent.campus.ddl.moodle_ddls", fake_moodle_ddls)

    from telecom_agent.campus.ddl import collect_ddls

    result = collect_ddls(schools=[school_a, school_b])

    assert len(result) == 4
    # Sorted ascending by due
    dues = [r["due"] for r in result]
    assert dues == sorted(dues), "Result must be sorted ascending by due"
    # Correct order: A-early(5), B-mid1(10), B-mid2(15), A-late(20)
    assert result[0]["name"] == "A-early"
    assert result[1]["name"] == "B-mid1"
    assert result[2]["name"] == "B-mid2"
    assert result[3]["name"] == "A-late"


# ---------------------------------------------------------------------------
# Test 2: Per-school error isolation — MoodleAuthError for school A
# ---------------------------------------------------------------------------

def test_auth_error_skips_school(monkeypatch, capsys):
    """MoodleAuthError for school A skips A; school B results still returned."""
    school_a = _school("school-auth-err")
    school_b = _school("school-ok")

    canned_sessions = {
        "school-auth-err": {},
        "school-ok": {"ws_token": "tok-ok"},
    }
    b_items = [
        _ddl("school-ok", "B-item1", 10),
        _ddl("school-ok", "B-item2", 20),
    ]

    def fake_load_session(school_id):
        return canned_sessions[school_id]

    def fake_moodle_ddls(
        school, session, *, include_past=False, past_window=DEFAULT_PAST_WINDOW
    ):
        if school.id == "school-auth-err":
            raise MoodleAuthError("no Moodle WS token for school 'school-auth-err'")
        return list(b_items)

    monkeypatch.setattr("telecom_agent.campus.ddl.load_session", fake_load_session)
    monkeypatch.setattr("telecom_agent.campus.ddl.moodle_ddls", fake_moodle_ddls)

    from telecom_agent.campus.ddl import collect_ddls

    result = collect_ddls(schools=[school_a, school_b])

    # A is skipped, B's 2 items survive
    assert len(result) == 2
    assert all(r["school"] == "school-ok" for r in result)

    # Warning must mention school A's id
    captured = capsys.readouterr()
    assert "school-auth-err" in captured.out


# ---------------------------------------------------------------------------
# Test 3: Per-school error isolation — MoodleWSError is also caught
# ---------------------------------------------------------------------------

def test_ws_error_skips_school(monkeypatch, capsys):
    """MoodleWSError for school A skips A; other schools still collected."""
    school_a = _school("school-ws-err")
    school_b = _school("school-ws-ok")

    def fake_load_session(school_id):
        return {"ws_token": "tok"}

    def fake_moodle_ddls(
        school, session, *, include_past=False, past_window=DEFAULT_PAST_WINDOW
    ):
        if school.id == "school-ws-err":
            raise MoodleWSError("server_error: something went wrong")
        return [_ddl(school.id, "item", 15)]

    monkeypatch.setattr("telecom_agent.campus.ddl.load_session", fake_load_session)
    monkeypatch.setattr("telecom_agent.campus.ddl.moodle_ddls", fake_moodle_ddls)

    from telecom_agent.campus.ddl import collect_ddls

    result = collect_ddls(schools=[school_a, school_b])

    assert len(result) == 1
    assert result[0]["school"] == "school-ws-ok"

    captured = capsys.readouterr()
    assert "school-ws-err" in captured.out


# ---------------------------------------------------------------------------
# Test 4: include_past is threaded through to moodle_ddls
# ---------------------------------------------------------------------------

def test_include_past_threaded_through(monkeypatch):
    """include_past=True must be forwarded to moodle_ddls."""
    school = _school("school-x")
    received_include_past: list[bool] = []

    def fake_load_session(school_id):
        return {"ws_token": "tok"}

    def fake_moodle_ddls(
        school_obj, session, *, include_past=False, past_window=DEFAULT_PAST_WINDOW
    ):
        received_include_past.append(include_past)
        return []

    monkeypatch.setattr("telecom_agent.campus.ddl.load_session", fake_load_session)
    monkeypatch.setattr("telecom_agent.campus.ddl.moodle_ddls", fake_moodle_ddls)

    from telecom_agent.campus.ddl import collect_ddls

    collect_ddls(schools=[school], include_past=True)

    assert received_include_past == [True], (
        f"moodle_ddls must receive include_past=True, got {received_include_past}"
    )


def test_include_past_false_by_default(monkeypatch):
    """Default filtering options are forwarded unchanged to moodle_ddls."""
    school = _school("school-y")
    received: list[tuple[bool, datetime.timedelta]] = []

    def fake_load_session(school_id):
        return {"ws_token": "tok"}

    def fake_moodle_ddls(
        school_obj, session, *, include_past=False, past_window=DEFAULT_PAST_WINDOW
    ):
        received.append((include_past, past_window))
        return []

    monkeypatch.setattr("telecom_agent.campus.ddl.load_session", fake_load_session)
    monkeypatch.setattr("telecom_agent.campus.ddl.moodle_ddls", fake_moodle_ddls)

    from telecom_agent.campus.ddl import collect_ddls

    collect_ddls(schools=[school])

    assert received == [(False, DEFAULT_PAST_WINDOW)]


def test_past_window_threaded_through(monkeypatch):
    """A custom past_window must be forwarded unchanged to moodle_ddls."""
    school = _school("school-window")
    custom_window = datetime.timedelta(days=3)
    received: list[datetime.timedelta] = []

    def fake_load_session(school_id):
        return {"ws_token": "tok"}

    def fake_moodle_ddls(
        school_obj, session, *, include_past=False, past_window=DEFAULT_PAST_WINDOW
    ):
        received.append(past_window)
        return []

    monkeypatch.setattr("telecom_agent.campus.ddl.load_session", fake_load_session)
    monkeypatch.setattr("telecom_agent.campus.ddl.moodle_ddls", fake_moodle_ddls)

    from telecom_agent.campus.ddl import collect_ddls

    collect_ddls(schools=[school], past_window=custom_window)

    assert received == [custom_window]


# ---------------------------------------------------------------------------
# Test 5: Empty schools list → []
# ---------------------------------------------------------------------------

def test_empty_schools_list(monkeypatch):
    """Passing an empty schools list returns an empty list immediately."""
    call_log: list = []

    def fake_load_session(school_id):
        call_log.append(school_id)
        return {}

    def fake_moodle_ddls(
        school, session, *, include_past=False, past_window=DEFAULT_PAST_WINDOW
    ):
        call_log.append(school.id)
        return []

    monkeypatch.setattr("telecom_agent.campus.ddl.load_session", fake_load_session)
    monkeypatch.setattr("telecom_agent.campus.ddl.moodle_ddls", fake_moodle_ddls)

    from telecom_agent.campus.ddl import collect_ddls

    result = collect_ddls(schools=[])

    assert result == []
    assert call_log == [], "No load_session or moodle_ddls calls expected for empty list"


# ---------------------------------------------------------------------------
# Test 6: schools=None uses the config accessor
# ---------------------------------------------------------------------------

def test_none_uses_config_accessor(monkeypatch):
    """When schools=None, collect_ddls must call cfg.enabled_schools()."""
    school = _school("cfg-school")
    config_calls: list = []

    class FakeCfg:
        def enabled_schools(self):
            config_calls.append(True)
            return [school]

    def fake_load_session(school_id):
        return {"ws_token": "tok"}

    def fake_moodle_ddls(
        school_obj, session, *, include_past=False, past_window=DEFAULT_PAST_WINDOW
    ):
        return [_ddl(school_obj.id, "item", 10)]

    monkeypatch.setattr("telecom_agent.campus.ddl.load_session", fake_load_session)
    monkeypatch.setattr("telecom_agent.campus.ddl.moodle_ddls", fake_moodle_ddls)

    # Patch the cfg singleton inside the ddl module's namespace
    import telecom_agent.campus.ddl as ddl_mod
    import importlib
    # Re-import to ensure the module is loaded before patching
    importlib.reload(ddl_mod)

    monkeypatch.setattr("telecom_agent.campus.ddl.load_session", fake_load_session)
    monkeypatch.setattr("telecom_agent.campus.ddl.moodle_ddls", fake_moodle_ddls)

    # Patch the lazy import: replace 'cfg' at the module scope after lazy import
    # We patch the config module's cfg attribute
    import telecom_agent.config as config_mod
    monkeypatch.setattr(config_mod, "cfg", FakeCfg())

    result = ddl_mod.collect_ddls(schools=None)

    assert config_calls == [True], "cfg.enabled_schools() must have been called"
    assert len(result) == 1
    assert result[0]["school"] == "cfg-school"
