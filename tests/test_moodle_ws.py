"""tests/test_moodle_ws.py — TDD tests for telecom_agent.campus.moodle."""
from __future__ import annotations

import json
import pathlib
from datetime import datetime, timezone, timedelta
from unittest.mock import MagicMock

import pytest

from telecom_agent.campus.moodle import (
    MoodleAuthError,
    MoodleWSError,
    _ws_call,
    parse_assignments,
    parse_submission_status,
    fetch_submitted_map,
)

FIXTURE = pathlib.Path(__file__).parent / "fixtures" / "moodle_assignments.json"
# Use a fixed UTC+1 offset as a stand-in for Europe/Paris (CET).
# ZoneInfo("Europe/Paris") requires tzdata which is not installed in this venv.
# The parser only calls datetime.fromtimestamp(ts, tz) — any tzinfo works.
TZ = timezone(timedelta(hours=1), name="CET")
BASE_URL = "https://moodle.ip-paris.fr"


# ---------------------------------------------------------------------------
# parse_assignments: fixture-based tests
# ---------------------------------------------------------------------------

def _load_fixture() -> dict:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def test_parse_assignments_count():
    """duedate==0 assignment should be skipped; 2 valid assignments expected."""
    payload = _load_fixture()
    result = parse_assignments(payload, BASE_URL, tz=TZ)
    assert len(result) == 2


def test_parse_assignments_fields_first():
    payload = _load_fixture()
    result = parse_assignments(payload, BASE_URL, tz=TZ)
    first = result[0]
    assert first["course"] == "Course Alpha"
    assert first["name"] == "Lab 1"
    assert first["cmid"] == 300001
    assert first["assignid"] == 20001


def test_parse_assignments_fields_second():
    payload = _load_fixture()
    result = parse_assignments(payload, BASE_URL, tz=TZ)
    second = result[1]
    assert second["course"] == "Course Beta"
    assert second["name"] == "Project Report"
    assert second["cmid"] == 300003
    assert second["assignid"] == 20003


def test_parse_assignments_url_built_from_cmid():
    payload = _load_fixture()
    result = parse_assignments(payload, BASE_URL, tz=TZ)
    for item in result:
        expected = f"{BASE_URL}/mod/assign/view.php?id={item['cmid']}"
        assert item["url"] == expected


def test_parse_assignments_url_trailing_slash():
    """base_url with trailing slash must not produce double slash."""
    payload = _load_fixture()
    result = parse_assignments(payload, BASE_URL + "/", tz=TZ)
    for item in result:
        assert "//" not in item["url"].replace("https://", "")


def test_parse_assignments_due_is_tz_aware():
    payload = _load_fixture()
    result = parse_assignments(payload, BASE_URL, tz=TZ)
    for item in result:
        assert isinstance(item["due"], datetime)
        assert item["due"].tzinfo is not None


def test_parse_assignments_due_value():
    """due must equal datetime.fromtimestamp(duedate, tz) for each item."""
    payload = _load_fixture()
    result = parse_assignments(payload, BASE_URL, tz=TZ)
    courses = {c["fullname"]: c for c in payload["courses"]}
    for item in result:
        course_data = courses[item["course"]]
        asgn = next(a for a in course_data["assignments"] if a["id"] == item["assignid"])
        expected_due = datetime.fromtimestamp(asgn["duedate"], TZ)
        assert item["due"] == expected_due


def test_parse_assignments_no_extra_keys():
    """Parser must not emit platform/school/submitted (those are later tasks)."""
    payload = _load_fixture()
    result = parse_assignments(payload, BASE_URL, tz=TZ)
    forbidden = {"platform", "school", "submitted"}
    for item in result:
        assert not forbidden.intersection(item.keys()), (
            f"unexpected keys found: {forbidden.intersection(item.keys())}"
        )


# ---------------------------------------------------------------------------
# parse_assignments: edge cases
# ---------------------------------------------------------------------------

def test_parse_assignments_empty_payload():
    assert parse_assignments({}, BASE_URL, tz=TZ) == []


def test_parse_assignments_empty_courses():
    assert parse_assignments({"courses": []}, BASE_URL, tz=TZ) == []


def test_parse_assignments_all_zero_duedate():
    payload = {
        "courses": [
            {
                "id": 1,
                "fullname": "Ghost Course",
                "shortname": "GHOST",
                "timemodified": 0,
                "assignments": [
                    {"id": 99, "cmid": 999, "name": "No deadline", "duedate": 0,
                     "course": 1, "activity": "assign", "timemodified": 0},
                ],
            }
        ],
        "warnings": [],
    }
    assert parse_assignments(payload, BASE_URL, tz=TZ) == []


# ---------------------------------------------------------------------------
# _ws_call: error-mapping tests (monkeypatched, no real network)
# ---------------------------------------------------------------------------

def _make_response(data: dict) -> MagicMock:
    resp = MagicMock()
    resp.json.return_value = data
    resp.raise_for_status.return_value = None
    return resp


def test_ws_call_invalidtoken_raises_auth_error(monkeypatch):
    body = {
        "exception": "moodle_exception",
        "errorcode": "invalidtoken",
        "message": "Invalid token - token not found",
    }
    monkeypatch.setattr(
        "telecom_agent.campus.moodle.requests.get",
        lambda *a, **kw: _make_response(body),
    )
    with pytest.raises(MoodleAuthError):
        _ws_call(BASE_URL, "bad-token", "core_webservice_get_site_info")


def test_ws_call_accessexception_raises_auth_error(monkeypatch):
    body = {
        "exception": "webservice_access_exception",
        "errorcode": "accessexception",
        "message": "Access control exception",
    }
    monkeypatch.setattr(
        "telecom_agent.campus.moodle.requests.get",
        lambda *a, **kw: _make_response(body),
    )
    with pytest.raises(MoodleAuthError):
        _ws_call(BASE_URL, "bad-token", "core_webservice_get_site_info")


def test_ws_call_generic_exception_raises_ws_error(monkeypatch):
    body = {
        "exception": "dml_missing_record_exception",
        "errorcode": "invalidrecord",
        "message": "Can not find data record in database table.",
    }
    monkeypatch.setattr(
        "telecom_agent.campus.moodle.requests.get",
        lambda *a, **kw: _make_response(body),
    )
    with pytest.raises(MoodleWSError):
        _ws_call(BASE_URL, "some-token", "some_function")


def test_ws_call_requests_exception_raises_ws_error(monkeypatch):
    import requests as req_lib

    def raise_conn(*a, **kw):
        raise req_lib.ConnectionError("connection refused")

    monkeypatch.setattr("telecom_agent.campus.moodle.requests.get", raise_conn)
    with pytest.raises(MoodleWSError):
        _ws_call(BASE_URL, "tok", "some_function")


def test_ws_call_success_passthrough(monkeypatch):
    """A normal (non-exception) dict response must be returned as-is."""
    body = {"userid": 42, "username": "alice"}
    monkeypatch.setattr(
        "telecom_agent.campus.moodle.requests.get",
        lambda *a, **kw: _make_response(body),
    )
    result = _ws_call(BASE_URL, "valid-token", "core_webservice_get_site_info")
    assert result == body


def test_ws_call_success_list_passthrough(monkeypatch):
    """A list response (e.g. core_course_get_courses) must also pass through."""
    body = [{"id": 1, "shortname": "CS101"}]
    resp = MagicMock()
    resp.json.return_value = body
    resp.raise_for_status.return_value = None
    monkeypatch.setattr(
        "telecom_agent.campus.moodle.requests.get",
        lambda *a, **kw: resp,
    )
    result = _ws_call(BASE_URL, "valid-token", "core_course_get_courses")
    assert result == body


# ---------------------------------------------------------------------------
# T2: parse_submission_status — pure function tests
# ---------------------------------------------------------------------------

_SUBMITTED_PAYLOAD = {
    "lastattempt": {
        "submission": {"status": "submitted", "timemodified": 1700000001},
        "graded": True,
    },
    "assignmentdata": {},
    "warnings": [],
}

_NEW_PAYLOAD = {
    "lastattempt": {
        "submission": {"status": "new", "timemodified": 0},
        "graded": False,
    },
    "assignmentdata": {},
    "warnings": [],
}


def test_parse_submission_status_submitted():
    assert parse_submission_status(_SUBMITTED_PAYLOAD) is True


def test_parse_submission_status_new():
    assert parse_submission_status(_NEW_PAYLOAD) is False


def test_parse_submission_status_missing_lastattempt():
    """No lastattempt key at all — must return False without KeyError."""
    assert parse_submission_status({"assignmentdata": {}, "warnings": []}) is False


def test_parse_submission_status_missing_submission():
    """lastattempt present but no submission key — must return False."""
    payload = {"lastattempt": {"graded": False}, "warnings": []}
    assert parse_submission_status(payload) is False


def test_parse_submission_status_empty_submission():
    """lastattempt.submission is empty dict — must return False."""
    payload = {"lastattempt": {"submission": {}, "graded": False}, "warnings": []}
    assert parse_submission_status(payload) is False


# ---------------------------------------------------------------------------
# T2: fetch_submitted_map — monkeypatched _ws_call tests
# ---------------------------------------------------------------------------

def _make_status_payload(status: str) -> dict:
    return {
        "lastattempt": {
            "submission": {"status": status, "timemodified": 1700000000},
            "graded": status == "submitted",
        },
        "assignmentdata": {},
        "warnings": [],
    }


def test_fetch_submitted_map_empty_list(monkeypatch):
    """Empty assignids → {} with zero WS calls."""
    calls = []

    def fake_ws_call(*args, **kwargs):
        calls.append((args, kwargs))
        return {}

    monkeypatch.setattr("telecom_agent.campus.moodle._ws_call", fake_ws_call)
    result = fetch_submitted_map(BASE_URL, "tok", [])
    assert result == {}
    assert len(calls) == 0


def test_fetch_submitted_map_single_submitted(monkeypatch):
    canned = {20001: _make_status_payload("submitted")}

    def fake_ws_call(base_url, token, wsfunction, **params):
        aid = params["assignid"]
        return canned[aid]

    monkeypatch.setattr("telecom_agent.campus.moodle._ws_call", fake_ws_call)
    result = fetch_submitted_map(BASE_URL, "tok", [20001])
    assert result == {20001: True}


def test_fetch_submitted_map_single_new(monkeypatch):
    canned = {20002: _make_status_payload("new")}

    def fake_ws_call(base_url, token, wsfunction, **params):
        aid = params["assignid"]
        return canned[aid]

    monkeypatch.setattr("telecom_agent.campus.moodle._ws_call", fake_ws_call)
    result = fetch_submitted_map(BASE_URL, "tok", [20002])
    assert result == {20002: False}


def test_fetch_submitted_map_multiple_ids(monkeypatch):
    """Each id mapped correctly; _ws_call called exactly once per id."""
    canned = {
        20001: _make_status_payload("submitted"),
        20002: _make_status_payload("new"),
        20003: _make_status_payload("submitted"),
    }
    call_log = []

    def fake_ws_call(base_url, token, wsfunction, **params):
        call_log.append(params["assignid"])
        return canned[params["assignid"]]

    monkeypatch.setattr("telecom_agent.campus.moodle._ws_call", fake_ws_call)
    result = fetch_submitted_map(BASE_URL, "tok", [20001, 20002, 20003])
    assert result == {20001: True, 20002: False, 20003: True}
    assert sorted(call_log) == [20001, 20002, 20003]


def test_fetch_submitted_map_auth_error_propagates(monkeypatch):
    """MoodleAuthError from _ws_call must propagate out of fetch_submitted_map."""

    def fake_ws_call(*args, **kwargs):
        raise MoodleAuthError("Token expired")

    monkeypatch.setattr("telecom_agent.campus.moodle._ws_call", fake_ws_call)
    with pytest.raises(MoodleAuthError):
        fetch_submitted_map(BASE_URL, "bad-token", [20001])
