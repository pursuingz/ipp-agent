"""Reminder pipeline must live in Europe/Paris, not the inherited SJTU UTC+8.

Two regressions are guarded here:

1. `tool_add_reminder` stored naive user times as Asia/Shanghai (`dc.CST`),
   so a Paris user asking for "19:00" got pinned 6-7h off and the daemon fired
   at the wrong wall-clock time.  It must now anchor naive input to PARIS_TZ.

2. `remind_check`'s DDL guard used to import the dead SJTU `ddl_checker` and
   read a `platform` key.  It now consumes `campus.ddl.collect_ddls` (keys
   school/course/name/due/submitted/url) and must drop already-submitted work.
"""
import datetime
import importlib.util
import shutil
import socket
import subprocess
from pathlib import Path
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest

ROOT = Path(__file__).resolve().parent.parent
RC_PATH = ROOT / "scripts" / "remind_check.py"
PARIS_TZ = ZoneInfo("Europe/Paris")


@pytest.fixture(autouse=True)
def isolated_runtime(monkeypatch):
    home = ROOT / (".test_runtime_reminders_timezone_" + uuid4().hex)
    home.mkdir()
    for name in ("TELECOM_AGENT_HOME", "TELECOM_AGENT_LEGACY_SJTU_HOME",
                 "HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "XDG_DATA_HOME"):
        monkeypatch.setenv(name, str(home))
    monkeypatch.setenv("TELECOM_HOMEWORK_DIR", str(home / "assignments"))
    monkeypatch.setenv("TELECOM_PAPERS_DIR", str(home / "papers"))
    import dotenv

    monkeypatch.setattr(dotenv, "load_dotenv", lambda *a, **k: False)
    with monkeypatch.context() as migration:
        migration.setattr(shutil, "copy2", lambda *a, **k: None)
        from telecom_agent import paths
    from telecom_agent import config

    monkeypatch.setattr(paths, "DATA_DIR", home)
    for name, filename in {"CONFIG_PATH": "config.json", "ENV_PATH": "unused.env",
                           "REMINDERS_PATH": "reminders.json", "REMIND_STATE_PATH": "remind_state.json",
                           "REMIND_CHECK_LOG_PATH": "remind.log"}.items():
        monkeypatch.setattr(paths, name, home / filename)
    monkeypatch.setattr(config, "_load_env", lambda: None)
    monkeypatch.setattr(config.ConfigStore, "_instance", None)

    def forbidden(*args, **kwargs):
        pytest.fail("Reminder timezone test attempted a real network or process operation")

    monkeypatch.setattr(socket.socket, "connect", forbidden)
    monkeypatch.setattr(subprocess, "run", forbidden)
    monkeypatch.setattr(subprocess, "Popen", forbidden)


@pytest.fixture
def tools(monkeypatch):
    from telecom_agent.agent import tools
    from telecom_agent import scheduler

    monkeypatch.setattr(scheduler, "daemon_status", lambda **kwargs: {"services": [], "complete": False})
    return tools


# ── tool_add_reminder: store in Europe/Paris ────────────────────────────────

def test_add_reminder_anchors_naive_time_to_paris(monkeypatch, tools):
    saved: dict = {}
    monkeypatch.setattr(tools, "_load_reminders", lambda: [])
    monkeypatch.setattr(tools, "_save_reminders", lambda r: saved.update(reminders=r))

    res = tools.tool_add_reminder(title="开会", start="2026-06-15 19:00")

    assert res["ok"]
    dt = datetime.datetime.fromisoformat(res["reminder"]["start"])
    assert dt.tzinfo is not None
    # June = Paris summer time (+02:00); must never be Shanghai (+08:00).
    assert dt.utcoffset() == datetime.timedelta(hours=2)


def test_add_reminder_winter_offset_is_plus_one(monkeypatch, tools):
    monkeypatch.setattr(tools, "_load_reminders", lambda: [])
    monkeypatch.setattr(tools, "_save_reminders", lambda r: None)

    res = tools.tool_add_reminder(title="exam", start="2026-01-15 09:00")

    dt = datetime.datetime.fromisoformat(res["reminder"]["start"])
    assert dt.utcoffset() == datetime.timedelta(hours=1)  # CET, not UTC+8


# ── remind_check DDL guard: telecom collect_ddls contract ───────────────────

@pytest.fixture
def rc():
    spec = importlib.util.spec_from_file_location("remind_check_under_test", RC_PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_pending_ddls_drop_submitted(rc, monkeypatch):
    soon = datetime.datetime.now(PARIS_TZ) + datetime.timedelta(minutes=2)
    items = [
        {"school": "telecom-paris", "course": "Proba", "name": "TD1",
         "due": soon, "submitted": False, "url": "http://m/td1"},
        {"school": "telecom-paris", "course": "Proba", "name": "TD0",
         "due": soon, "submitted": True, "url": "http://m/td0"},
    ]
    monkeypatch.setattr("telecom_agent.campus.ddl.collect_ddls",
                        lambda include_past=False: items)

    pending = rc._load_pending_ddls()

    assert [p["name"] for p in pending] == ["TD1"]  # submitted TD0 filtered out


def test_deadline_guard_fires_on_unsubmitted_within_window(rc, monkeypatch):
    soon = datetime.datetime.now(PARIS_TZ) + datetime.timedelta(minutes=2)
    items = [
        {"school": "telecom-paris", "course": "Proba", "name": "TD1",
         "due": soon, "submitted": False, "url": "http://m/td1"},
        {"school": "telecom-paris", "course": "Proba", "name": "TD0",
         "due": soon, "submitted": True, "url": "http://m/td0"},
    ]
    monkeypatch.setattr("telecom_agent.campus.ddl.collect_ddls",
                        lambda include_past=False: items)
    monkeypatch.setattr(rc, "_load_cfg", lambda: {"ddl_deadline_guard_open_url": False})

    state: dict = {}
    changed = rc._check_deadline_guard(state, test_mode=True)

    assert changed is False
    assert state == {}
    monkeypatch.setattr(rc, "_send_notification", lambda *args: True)
    assert rc._check_deadline_guard(state) is True
    keys = list(state)
    # key is school-scoped (not the dead `platform`), and submitted work is absent
    assert any(k.startswith("ddl-guard:telecom-paris:Proba:TD1") for k in keys)
    assert not any("TD0" in k for k in keys)


def test_deadline_guard_quiet_when_nothing_due(rc, monkeypatch):
    monkeypatch.setattr("telecom_agent.campus.ddl.collect_ddls",
                        lambda include_past=False: [])
    monkeypatch.setattr(rc, "_load_cfg", lambda: {})

    state: dict = {}
    assert rc._check_deadline_guard(state, test_mode=True) is False
    assert state == {}
