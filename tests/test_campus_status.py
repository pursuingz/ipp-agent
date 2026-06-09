"""Login-state visibility (campus/status.py).

Passive `session_status` reads the saved file; active `_probe_*` ask each
platform whether the saved session still works.
"""
from types import SimpleNamespace

import telecom_agent.campus.status as status


def _school(**kw):
    return SimpleNamespace(
        id=kw.get("id", "telecom-paris"),
        moodle_base_url=kw.get("moodle_base_url", "https://moodle.ip-paris.fr"),
        synapses_base_url=kw.get("synapses_base_url", "https://synapses.telecom-paris.fr"),
    )


def test_session_status_fresh(monkeypatch):
    sess = {
        "saved_at": "2026-06-09T10:00:00+00:00",
        "ws_token": "tok",
        "cookies": {"synapses.telecom-paris.fr": {"ENT-SESSION": "x"}},
    }
    monkeypatch.setattr(status, "load_session", lambda sid: sess)
    monkeypatch.setattr(status, "_age_seconds", lambda s: 120.0)
    st = status.session_status(_school())
    assert st["has_moodle_token"] is True
    assert st["has_synapses_cookies"] is True
    assert st["likely_stale"] is False
    assert st["age_seconds"] == 120


def test_session_status_stale_and_missing(monkeypatch):
    monkeypatch.setattr(status, "load_session", lambda sid: {"saved_at": "x"})
    monkeypatch.setattr(status, "_age_seconds", lambda s: 7 * 3600.0)
    st = status.session_status(_school())
    assert st["has_moodle_token"] is False
    assert st["has_synapses_cookies"] is False
    assert st["likely_stale"] is True


def test_session_status_no_session(monkeypatch):
    monkeypatch.setattr(status, "load_session", lambda sid: {})
    monkeypatch.setattr(status, "_age_seconds", lambda s: None)
    st = status.session_status(_school())
    assert st["age_seconds"] is None
    assert st["likely_stale"] is False


def test_probe_moodle_ok(monkeypatch):
    import telecom_agent.campus.moodle as moodle
    monkeypatch.setattr(moodle, "_ws_call", lambda *a, **k: {"sitename": "x"})
    assert status._probe_moodle(_school(), {"ws_token": "tok"}) == "ok"


def test_probe_moodle_expired(monkeypatch):
    import telecom_agent.campus.moodle as moodle

    def boom(*a, **k):
        raise moodle.MoodleAuthError("invalidtoken")

    monkeypatch.setattr(moodle, "_ws_call", boom)
    assert status._probe_moodle(_school(), {"ws_token": "tok"}) == "expired"


def test_probe_moodle_missing_token():
    assert status._probe_moodle(_school(), {}) == "missing"


def test_probe_moodle_no_base():
    assert status._probe_moodle(_school(moodle_base_url=""), {"ws_token": "t"}) == "n/a"


def test_probe_synapses_ok(monkeypatch):
    import telecom_agent.campus.synapses as syn
    monkeypatch.setattr(syn, "_synapses_get", lambda *a, **k: object())
    sess = {"cookies": {"synapses.telecom-paris.fr": {"ENT-SESSION": "x"}}}
    assert status._probe_synapses(_school(), sess) == "ok"


def test_probe_synapses_expired(monkeypatch):
    import telecom_agent.campus.synapses as syn

    def boom(*a, **k):
        raise syn.SynapsesAuthError("307 -> /login")

    monkeypatch.setattr(syn, "_synapses_get", boom)
    sess = {"cookies": {"synapses.telecom-paris.fr": {"ENT-SESSION": "x"}}}
    assert status._probe_synapses(_school(), sess) == "expired"


def test_probe_synapses_missing_cookies():
    assert status._probe_synapses(_school(), {"cookies": {}}) == "missing"
