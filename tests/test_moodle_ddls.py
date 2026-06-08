"""tests/test_moodle_ddls.py — TDD tests for moodle_ddls() orchestration (T3)."""
from __future__ import annotations

import json
import pathlib
import datetime
from zoneinfo import ZoneInfo
from unittest.mock import call

import pytest

from telecom_agent.campus.moodle import (
    MoodleAuthError,
    MoodleWSError,
    moodle_ddls,
    PARIS_TZ,
)
from telecom_agent.campus.schools import School

# ---------------------------------------------------------------------------
# Shared constants
# ---------------------------------------------------------------------------

BASE_URL = "https://moodle.ip-paris.fr"
FIXTURE = pathlib.Path(__file__).parent / "fixtures" / "moodle_assignments.json"

# Fixed "now" between the two non-zero duedates in the fixture:
#   Lab 1         duedate=1780000000 → 2026-05-28 (PAST)
#   Project Report duedate=1790000000 → 2026-09-21 (FUTURE)
# Use 2026-06-08 noon Paris time so it falls between them.
FIXED_NOW = datetime.datetime(2026, 6, 8, 12, 0, 0, tzinfo=ZoneInfo("Europe/Paris"))


def _make_school(school_id: str = "ip-paris", moodle_base_url: str = BASE_URL) -> School:
    return School(
        id=school_id,
        enabled=True,
        priority=1,
        sso="https://idp.ip-paris.fr",
        moodle_base_url=moodle_base_url,
        moodle_saml_idp=None,
        synapses_base_url=None,
        synapses_saml_idp=None,
    )


def _make_session(token: str = "valid-token") -> dict:
    return {"cookies": {}, "ws_token": token, "saved_at": "2026-06-08T00:00:00+00:00"}


def _load_fixture() -> dict:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


# Submission status payloads keyed by assignid.
# assignid 20001 (Lab 1, PAST): submitted
# assignid 20003 (Project Report, FUTURE): new (not submitted)
_SUBMISSION_STATUS = {
    20001: {
        "lastattempt": {"submission": {"status": "submitted"}, "graded": True},
        "assignmentdata": {}, "warnings": [],
    },
    20003: {
        "lastattempt": {"submission": {"status": "new"}, "graded": False},
        "assignmentdata": {}, "warnings": [],
    },
}


def _make_fake_ws(assignments_payload: dict, submission_map: dict):
    """Return a fake _ws_call that dispatches by wsfunction."""
    call_log = []

    def fake_ws_call(base_url, token, wsfunction, **params):
        call_log.append((wsfunction, params))
        if wsfunction == "mod_assign_get_assignments":
            return assignments_payload
        if wsfunction == "mod_assign_get_submission_status":
            aid = params["assignid"]
            return submission_map[aid]
        raise ValueError(f"Unexpected wsfunction: {wsfunction}")

    fake_ws_call.call_log = call_log
    return fake_ws_call


# ---------------------------------------------------------------------------
# Auth-error guard: empty token / missing key → MoodleAuthError, no WS calls
# ---------------------------------------------------------------------------

def test_empty_token_raises_auth_error(monkeypatch):
    """ws_token='' raises MoodleAuthError before any WS call."""
    ws_calls = []

    def fake_ws_call(*args, **kwargs):
        ws_calls.append((args, kwargs))
        return {}

    monkeypatch.setattr("telecom_agent.campus.moodle._ws_call", fake_ws_call)

    school = _make_school()
    session = _make_session(token="")

    with pytest.raises(MoodleAuthError, match="ip-paris"):
        moodle_ddls(school, session, now=FIXED_NOW)

    assert len(ws_calls) == 0, "_ws_call must not be called when token is empty"


def test_missing_ws_token_key_raises_auth_error(monkeypatch):
    """Session dict without 'ws_token' key raises MoodleAuthError, no WS calls."""
    ws_calls = []

    def fake_ws_call(*args, **kwargs):
        ws_calls.append((args, kwargs))
        return {}

    monkeypatch.setattr("telecom_agent.campus.moodle._ws_call", fake_ws_call)

    school = _make_school()
    session = {}  # no ws_token key

    with pytest.raises(MoodleAuthError, match="ip-paris"):
        moodle_ddls(school, session, now=FIXED_NOW)

    assert len(ws_calls) == 0


def test_none_session_raises_auth_error(monkeypatch):
    """session=None raises MoodleAuthError (treated as empty session)."""
    ws_calls = []

    def fake_ws_call(*args, **kwargs):
        ws_calls.append((args, kwargs))
        return {}

    monkeypatch.setattr("telecom_agent.campus.moodle._ws_call", fake_ws_call)

    school = _make_school()

    with pytest.raises(MoodleAuthError):
        moodle_ddls(school, None, now=FIXED_NOW)

    assert len(ws_calls) == 0


def test_empty_moodle_base_url_raises_auth_error(monkeypatch):
    """School with no moodle_base_url raises MoodleAuthError, no WS calls."""
    ws_calls = []

    def fake_ws_call(*args, **kwargs):
        ws_calls.append((args, kwargs))
        return {}

    monkeypatch.setattr("telecom_agent.campus.moodle._ws_call", fake_ws_call)

    school = _make_school(moodle_base_url=None)
    session = _make_session()

    with pytest.raises(MoodleAuthError, match="ip-paris"):
        moodle_ddls(school, session, now=FIXED_NOW)

    assert len(ws_calls) == 0


# ---------------------------------------------------------------------------
# Default filter: include_past=False → only future assignments returned
# ---------------------------------------------------------------------------

def test_future_only_by_default(monkeypatch):
    """With include_past=False (default), only future duedates survive."""
    fake = _make_fake_ws(_load_fixture(), _SUBMISSION_STATUS)
    monkeypatch.setattr("telecom_agent.campus.moodle._ws_call", fake)

    school = _make_school()
    session = _make_session()

    result = moodle_ddls(school, session, now=FIXED_NOW)

    # Only "Project Report" (future) survives; "Lab 1" (past) filtered out.
    # "Lab 2 — no due date" is skipped by parse_assignments (duedate==0).
    assert len(result) == 1
    assert result[0]["name"] == "Project Report"


def test_include_past_returns_all(monkeypatch):
    """With include_past=True, past items are also included."""
    fake = _make_fake_ws(_load_fixture(), _SUBMISSION_STATUS)
    monkeypatch.setattr("telecom_agent.campus.moodle._ws_call", fake)

    school = _make_school()
    session = _make_session()

    result = moodle_ddls(school, session, include_past=True, now=FIXED_NOW)

    # Both "Lab 1" and "Project Report" survive (duedate==0 still skipped).
    assert len(result) == 2
    names = {r["name"] for r in result}
    assert names == {"Lab 1", "Project Report"}


# ---------------------------------------------------------------------------
# Tagging: each returned dict carries platform, school, submitted
# ---------------------------------------------------------------------------

def test_result_tagged_platform(monkeypatch):
    """Every returned item must have platform == 'Moodle'."""
    fake = _make_fake_ws(_load_fixture(), _SUBMISSION_STATUS)
    monkeypatch.setattr("telecom_agent.campus.moodle._ws_call", fake)

    result = moodle_ddls(_make_school(), _make_session(), include_past=True, now=FIXED_NOW)

    for item in result:
        assert item["platform"] == "Moodle"


def test_result_tagged_school_id(monkeypatch):
    """Every returned item must carry the school id."""
    fake = _make_fake_ws(_load_fixture(), _SUBMISSION_STATUS)
    monkeypatch.setattr("telecom_agent.campus.moodle._ws_call", fake)

    result = moodle_ddls(_make_school("ip-paris"), _make_session(), include_past=True, now=FIXED_NOW)

    for item in result:
        assert item["school"] == "ip-paris"


def test_submitted_flag_true_for_submitted(monkeypatch):
    """assignid 20001 (Lab 1, status='submitted') → submitted=True."""
    fake = _make_fake_ws(_load_fixture(), _SUBMISSION_STATUS)
    monkeypatch.setattr("telecom_agent.campus.moodle._ws_call", fake)

    result = moodle_ddls(_make_school(), _make_session(), include_past=True, now=FIXED_NOW)

    lab1 = next(r for r in result if r["name"] == "Lab 1")
    assert lab1["submitted"] is True


def test_submitted_flag_false_for_new(monkeypatch):
    """assignid 20003 (Project Report, status='new') → submitted=False."""
    fake = _make_fake_ws(_load_fixture(), _SUBMISSION_STATUS)
    monkeypatch.setattr("telecom_agent.campus.moodle._ws_call", fake)

    result = moodle_ddls(_make_school(), _make_session(), now=FIXED_NOW)

    report = next(r for r in result if r["name"] == "Project Report")
    assert report["submitted"] is False


def test_fields_carried_through(monkeypatch):
    """course, name, due, url, cmid, assignid must all be present in each item."""
    fake = _make_fake_ws(_load_fixture(), _SUBMISSION_STATUS)
    monkeypatch.setattr("telecom_agent.campus.moodle._ws_call", fake)

    result = moodle_ddls(_make_school(), _make_session(), include_past=True, now=FIXED_NOW)

    required_keys = {"platform", "school", "course", "name", "due", "submitted", "url", "cmid", "assignid"}
    for item in result:
        assert required_keys.issubset(item.keys()), f"missing keys: {required_keys - item.keys()}"


def test_url_and_course_values(monkeypatch):
    """Spot-check url and course values are passed through from parse_assignments."""
    fake = _make_fake_ws(_load_fixture(), _SUBMISSION_STATUS)
    monkeypatch.setattr("telecom_agent.campus.moodle._ws_call", fake)

    result = moodle_ddls(_make_school(), _make_session(), now=FIXED_NOW)

    report = result[0]  # only survivor with include_past=False
    assert report["course"] == "Course Beta"
    assert report["url"] == f"{BASE_URL}/mod/assign/view.php?id=300003"


# ---------------------------------------------------------------------------
# Submission-status only fetched for SURVIVORS (not all assignments)
# ---------------------------------------------------------------------------

def test_submission_status_fetched_only_for_survivors(monkeypatch):
    """With include_past=False, submission_status called only for future assignids."""
    fake = _make_fake_ws(_load_fixture(), _SUBMISSION_STATUS)
    monkeypatch.setattr("telecom_agent.campus.moodle._ws_call", fake)

    moodle_ddls(_make_school(), _make_session(), include_past=False, now=FIXED_NOW)

    # Only 1 survivor (Project Report, assignid=20003)
    status_calls = [
        params for wsf, params in fake.call_log
        if wsf == "mod_assign_get_submission_status"
    ]
    assert len(status_calls) == 1
    assert status_calls[0]["assignid"] == 20003


def test_submission_status_call_count_equals_survivors(monkeypatch):
    """With include_past=True, submission_status called once per survivor (2 total)."""
    fake = _make_fake_ws(_load_fixture(), _SUBMISSION_STATUS)
    monkeypatch.setattr("telecom_agent.campus.moodle._ws_call", fake)

    moodle_ddls(_make_school(), _make_session(), include_past=True, now=FIXED_NOW)

    status_calls = [
        params for wsf, params in fake.call_log
        if wsf == "mod_assign_get_submission_status"
    ]
    assert len(status_calls) == 2


# ---------------------------------------------------------------------------
# Error propagation
# ---------------------------------------------------------------------------

def test_ws_error_from_assignments_propagates(monkeypatch):
    """MoodleWSError from mod_assign_get_assignments must propagate."""

    def fake_ws_call(base_url, token, wsfunction, **params):
        raise MoodleWSError("server error")

    monkeypatch.setattr("telecom_agent.campus.moodle._ws_call", fake_ws_call)

    with pytest.raises(MoodleWSError):
        moodle_ddls(_make_school(), _make_session(), now=FIXED_NOW)


def test_ws_error_from_submission_status_propagates(monkeypatch):
    """MoodleWSError from mod_assign_get_submission_status must propagate."""

    def fake_ws_call(base_url, token, wsfunction, **params):
        if wsfunction == "mod_assign_get_assignments":
            return _load_fixture()
        raise MoodleWSError("submission error")

    monkeypatch.setattr("telecom_agent.campus.moodle._ws_call", fake_ws_call)

    with pytest.raises(MoodleWSError):
        moodle_ddls(_make_school(), _make_session(), now=FIXED_NOW)


# ---------------------------------------------------------------------------
# now parameter is injectable (not wall-clock)
# ---------------------------------------------------------------------------

def test_now_injectable_past_cutoff(monkeypatch):
    """now set to 2020 → all non-zero-duedate items are 'future', all included."""
    fake = _make_fake_ws(_load_fixture(), _SUBMISSION_STATUS)
    monkeypatch.setattr("telecom_agent.campus.moodle._ws_call", fake)

    past_now = datetime.datetime(2020, 1, 1, tzinfo=ZoneInfo("Europe/Paris"))
    result = moodle_ddls(_make_school(), _make_session(), include_past=False, now=past_now)

    # Both assignments are in the future relative to 2020
    assert len(result) == 2


def test_now_injectable_future_cutoff(monkeypatch):
    """now set to 2030 → all assignments are 'past', none included (include_past=False)."""
    fake = _make_fake_ws(_load_fixture(), _SUBMISSION_STATUS)
    monkeypatch.setattr("telecom_agent.campus.moodle._ws_call", fake)

    future_now = datetime.datetime(2030, 1, 1, tzinfo=ZoneInfo("Europe/Paris"))
    result = moodle_ddls(_make_school(), _make_session(), include_past=False, now=future_now)

    assert len(result) == 0
