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
