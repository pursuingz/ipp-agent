"""tests/test_synapses.py — TDD tests for telecom_agent.campus.synapses (T1)."""
from __future__ import annotations

import json
import pathlib
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
import requests

from telecom_agent.campus.schools import School
from telecom_agent.campus.synapses import (
    PARIS_TZ,
    SynapsesAuthError,
    SynapsesError,
    _synapses_get,
    parse_events,
    synapses_schedule,
)

FIXTURE = pathlib.Path(__file__).parent / "fixtures" / "synapses_events.json"
BASE_URL = "https://synapses.telecom-paris.fr"
COOKIES = {"ENT-SESSION": "fake-session", "TPTauth": "fake-tpt"}


def _load_fixture() -> list:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


# ---------------------------------------------------------------------------
# parse_events — pure parser
# ---------------------------------------------------------------------------

def test_parse_events_count():
    events = parse_events(_load_fixture(), tz=PARIS_TZ)
    assert len(events) == 4


def test_parse_events_contract_keys():
    events = parse_events(_load_fixture(), tz=PARIS_TZ)
    expected = {
        "platform", "title", "start", "end",
        "room", "type", "description",
    }
    for ev in events:
        assert set(ev.keys()) == expected
        assert ev["platform"] == "SynapseS"


def test_parse_events_no_school_key():
    """school tagging is T2's job — parser must not emit it."""
    events = parse_events(_load_fixture(), tz=PARIS_TZ)
    for ev in events:
        assert "school" not in ev


def test_parse_events_naive_iso_becomes_tz_aware():
    events = parse_events(_load_fixture(), tz=PARIS_TZ)
    first = events[0]
    assert isinstance(first["start"], datetime)
    assert isinstance(first["end"], datetime)
    assert first["start"].tzinfo is not None
    assert first["end"].tzinfo is not None


def test_parse_events_paris_offset_cest():
    """2025-09-15 is CEST → +02:00 in Europe/Paris."""
    events = parse_events(_load_fixture(), tz=PARIS_TZ)
    first = events[0]
    assert first["start"].utcoffset() == timedelta(hours=2)
    # wall-clock preserved exactly
    assert first["start"].replace(tzinfo=None) == datetime(2025, 9, 15, 8, 30, 0)
    assert first["end"].replace(tzinfo=None) == datetime(2025, 9, 15, 10, 0, 0)


def test_parse_events_room_extracted_class_events():
    events = parse_events(_load_fixture(), tz=PARIS_TZ)
    assert events[0]["room"] == "1A23 ROOMCODE"
    assert events[1]["room"] == "2B45 LABROOM"


def test_parse_events_room_none_when_no_salle_div():
    """'Vie étudiante' event has no <div class='evthead'>Salle</div> → None."""
    events = parse_events(_load_fixture(), tz=PARIS_TZ)
    assert events[2]["room"] is None


def test_parse_events_room_none_when_empty_titledetails():
    events = parse_events(_load_fixture(), tz=PARIS_TZ)
    assert events[3]["room"] is None


def test_parse_events_type_passthrough():
    events = parse_events(_load_fixture(), tz=PARIS_TZ)
    assert events[0]["type"] == "Cours magistral"
    assert events[1]["type"] == "Travaux dirigés"
    assert events[2]["type"] == "Vie étudiante"


def test_parse_events_description_passthrough():
    events = parse_events(_load_fixture(), tz=PARIS_TZ)
    assert events[0]["description"] == "Sample course full name"
    assert events[2]["description"] == "Événement convivial de rentrée"


def test_parse_events_title_passthrough():
    events = parse_events(_load_fixture(), tz=PARIS_TZ)
    assert events[0]["title"] == "ABC_1XY01_TP (1A23 ROOMCODE)"


def test_parse_events_empty_list():
    assert parse_events([], tz=PARIS_TZ) == []


def test_parse_events_skips_missing_start_end():
    raw = [
        {"title": "no start", "end": "2025-09-15T10:00:00", "titleDetails": ""},
        {"title": "no end", "start": "2025-09-15T08:30:00", "titleDetails": ""},
        {"title": "empty start", "start": "", "end": "2025-09-15T10:00:00",
         "titleDetails": ""},
    ]
    assert parse_events(raw, tz=PARIS_TZ) == []


def test_parse_events_description_defaults_to_empty_string():
    raw = [{
        "title": "X", "start": "2025-09-15T08:30:00", "end": "2025-09-15T10:00:00",
        "titleDetails": "", "type": "Cours magistral",
    }]
    events = parse_events(raw, tz=PARIS_TZ)
    assert events[0]["description"] == ""
    assert events[0]["type"] == "Cours magistral"


def test_parse_events_type_defaults_to_empty_string():
    raw = [{
        "title": "X", "start": "2025-09-15T08:30:00", "end": "2025-09-15T10:00:00",
        "titleDetails": "",
    }]
    events = parse_events(raw, tz=PARIS_TZ)
    assert events[0]["type"] == ""


def test_parse_events_winter_offset_cet():
    """A January event in Europe/Paris is CET → +01:00."""
    raw = [{
        "title": "Winter", "start": "2026-01-15T08:30:00",
        "end": "2026-01-15T10:00:00", "titleDetails": "", "type": "CM",
    }]
    events = parse_events(raw, tz=PARIS_TZ)
    assert events[0]["start"].utcoffset() == timedelta(hours=1)


def test_parse_events_returns_input_order():
    events = parse_events(_load_fixture(), tz=PARIS_TZ)
    titles = [ev["title"] for ev in events]
    assert titles == [
        "ABC_1XY01_TP (1A23 ROOMCODE)",
        "DEF_2ZW02_TD (2B45 LABROOM)",
        "Petit-déjeuner d'accueil",
        "GHI_3QR03_CM (3C67 AMPHI)",
    ]


# ---------------------------------------------------------------------------
# _synapses_get — monkeypatched (no real network)
# ---------------------------------------------------------------------------

class _FakeResponse:
    def __init__(self, status_code: int, headers: dict | None = None):
        self.status_code = status_code
        self.headers = headers or {}


def test_synapses_get_redirect_to_login_raises_auth_error(monkeypatch):
    def fake_get(url, **kwargs):
        return _FakeResponse(302, {"Location": "/login?type=Shib"})

    monkeypatch.setattr("telecom_agent.campus.synapses.requests.get", fake_get)
    with pytest.raises(SynapsesAuthError):
        _synapses_get(BASE_URL, COOKIES, "/calendar/events-fc")


def test_synapses_get_any_3xx_raises_auth_error(monkeypatch):
    def fake_get(url, **kwargs):
        return _FakeResponse(303, {"Location": "https://cas/login"})

    monkeypatch.setattr("telecom_agent.campus.synapses.requests.get", fake_get)
    with pytest.raises(SynapsesAuthError):
        _synapses_get(BASE_URL, COOKIES, "/calendar/events-fc")


def test_synapses_get_request_exception_raises_synapses_error(monkeypatch):
    def fake_get(url, **kwargs):
        raise requests.ConnectionError("connection refused")

    monkeypatch.setattr("telecom_agent.campus.synapses.requests.get", fake_get)
    with pytest.raises(SynapsesError):
        _synapses_get(BASE_URL, COOKIES, "/calendar/events-fc")


def test_synapses_get_200_returned_as_is(monkeypatch):
    resp = _FakeResponse(200)

    def fake_get(url, **kwargs):
        return resp

    monkeypatch.setattr("telecom_agent.campus.synapses.requests.get", fake_get)
    result = _synapses_get(BASE_URL, COOKIES, "/calendar/events-fc")
    assert result is resp


def test_synapses_get_builds_url_and_headers(monkeypatch):
    captured = {}

    def fake_get(url, **kwargs):
        captured["url"] = url
        captured["kwargs"] = kwargs
        return _FakeResponse(200)

    monkeypatch.setattr("telecom_agent.campus.synapses.requests.get", fake_get)
    _synapses_get(
        BASE_URL + "/", COOKIES, "/calendar/events-fc",
        params={"start": "2025-09-15"}, referer="https://synapses.telecom-paris.fr/",
    )
    assert captured["url"] == "https://synapses.telecom-paris.fr/calendar/events-fc"
    kw = captured["kwargs"]
    assert kw["cookies"] == COOKIES
    assert kw["params"] == {"start": "2025-09-15"}
    assert kw["allow_redirects"] is False
    assert kw["timeout"] == 30
    headers = kw["headers"]
    assert headers["x-requested-with"] == "XMLHttpRequest"
    assert "user-agent" in {k.lower() for k in headers}
    assert headers.get("Referer") == "https://synapses.telecom-paris.fr/"


def test_synapses_get_no_referer_header_when_omitted(monkeypatch):
    captured = {}

    def fake_get(url, **kwargs):
        captured["kwargs"] = kwargs
        return _FakeResponse(200)

    monkeypatch.setattr("telecom_agent.campus.synapses.requests.get", fake_get)
    _synapses_get(BASE_URL, COOKIES, "/calendar/events-fc")
    assert "Referer" not in captured["kwargs"]["headers"]


# ---------------------------------------------------------------------------
# synapses_schedule — monkeypatched _synapses_get (no real network)
# ---------------------------------------------------------------------------

def _school(school_id: str = "telecom-paris",
            base_url: str = BASE_URL) -> School:
    return School(
        id=school_id,
        enabled=True,
        priority=1,
        sso="cerbere",
        moodle_base_url="https://moodle.example",
        moodle_saml_idp=None,
        synapses_base_url=base_url,
        synapses_saml_idp="https://cerbere.telecom-paris.fr/saml2/idp",
    )


def _session_with_cookies(host: str = "synapses.telecom-paris.fr") -> dict:
    return {"cookies": {host: COOKIES}}


class _JsonResponse:
    def __init__(self, payload):
        self._payload = payload

    def json(self):
        if isinstance(self._payload, ValueError):
            raise self._payload
        return self._payload


def test_synapses_schedule_tags_school_and_platform(monkeypatch):
    raw = _load_fixture()

    def fake_get(base_url, cookies, path, *, params=None, referer=None):
        return _JsonResponse(raw)

    monkeypatch.setattr(
        "telecom_agent.campus.synapses._synapses_get", fake_get
    )

    school = _school("telecom-paris")
    events = synapses_schedule(
        school, _session_with_cookies(),
        start=datetime(2025, 9, 15).date(),
        end=datetime(2025, 9, 21).date(),
    )

    assert len(events) == 4
    for ev in events:
        assert ev["school"] == "telecom-paris"
        assert ev["platform"] == "SynapseS"


def test_synapses_schedule_passes_formatted_window_and_epoch(monkeypatch):
    captured = {}

    def fake_get(base_url, cookies, path, *, params=None, referer=None):
        captured["base_url"] = base_url
        captured["cookies"] = cookies
        captured["path"] = path
        captured["params"] = params
        return _JsonResponse([])

    monkeypatch.setattr(
        "telecom_agent.campus.synapses._synapses_get", fake_get
    )

    synapses_schedule(
        _school(), _session_with_cookies(),
        start=datetime(2025, 9, 15).date(),
        end=datetime(2025, 9, 21).date(),
    )

    assert captured["path"] == "/calendar/events-fc"
    assert captured["base_url"] == BASE_URL
    assert captured["cookies"] == COOKIES
    assert captured["params"]["start"] == "2025-09-15"
    assert captured["params"]["end"] == "2025-09-21"
    assert isinstance(captured["params"]["_"], int)


def test_synapses_schedule_missing_base_raises_auth_error_before_call(monkeypatch):
    called = {"n": 0}

    def fake_get(*a, **k):
        called["n"] += 1
        return _JsonResponse([])

    monkeypatch.setattr(
        "telecom_agent.campus.synapses._synapses_get", fake_get
    )

    school = _school(base_url=None)
    with pytest.raises(SynapsesAuthError):
        synapses_schedule(
            school, _session_with_cookies(),
            start=datetime(2025, 9, 15).date(),
            end=datetime(2025, 9, 21).date(),
        )
    assert called["n"] == 0, "must raise before any network call"


def test_synapses_schedule_missing_cookies_raises_auth_error_before_call(monkeypatch):
    called = {"n": 0}

    def fake_get(*a, **k):
        called["n"] += 1
        return _JsonResponse([])

    monkeypatch.setattr(
        "telecom_agent.campus.synapses._synapses_get", fake_get
    )

    # session has no cookies under the synapses host
    with pytest.raises(SynapsesAuthError):
        synapses_schedule(
            _school(), {"cookies": {}},
            start=datetime(2025, 9, 15).date(),
            end=datetime(2025, 9, 21).date(),
        )
    assert called["n"] == 0, "must raise before any network call"


def test_synapses_schedule_non_list_json_raises_synapses_error(monkeypatch):
    def fake_get(*a, **k):
        return _JsonResponse({"not": "a list"})

    monkeypatch.setattr(
        "telecom_agent.campus.synapses._synapses_get", fake_get
    )

    with pytest.raises(SynapsesError):
        synapses_schedule(
            _school(), _session_with_cookies(),
            start=datetime(2025, 9, 15).date(),
            end=datetime(2025, 9, 21).date(),
        )


def test_synapses_schedule_non_json_body_raises_synapses_error(monkeypatch):
    def fake_get(*a, **k):
        return _JsonResponse(ValueError("not json"))

    monkeypatch.setattr(
        "telecom_agent.campus.synapses._synapses_get", fake_get
    )

    with pytest.raises(SynapsesError):
        synapses_schedule(
            _school(), _session_with_cookies(),
            start=datetime(2025, 9, 15).date(),
            end=datetime(2025, 9, 21).date(),
        )
