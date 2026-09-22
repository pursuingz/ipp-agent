"""Reminder timing and reliability with isolated storage and fake transports."""

import datetime as dt
import importlib.util
import json
import shutil
import socket
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from uuid import uuid4

import pytest


ROOT = Path(__file__).resolve().parents[1]
START_KEY = "1:start:2026-09-08T10:00:00+00:00"


@pytest.fixture
def runtime(monkeypatch):
    home = ROOT / (".test_runtime_reminders_" + uuid4().hex)
    home.mkdir()
    for name in ("TELECOM_AGENT_HOME", "HOME", "USERPROFILE", "APPDATA",
                 "LOCALAPPDATA", "XDG_DATA_HOME", "TELECOM_AGENT_LEGACY_SJTU_HOME"):
        monkeypatch.setenv(name, str(home))
    monkeypatch.setenv("TELECOM_HOMEWORK_DIR", str(home / "assignments"))
    monkeypatch.setenv("TELECOM_PAPERS_DIR", str(home / "papers"))
    import dotenv

    monkeypatch.setattr(dotenv, "load_dotenv", lambda *a, **k: False)
    with monkeypatch.context() as migration:
        migration.setattr(shutil, "copy2", lambda *a, **k: None)
        from telecom_agent import paths
    from telecom_agent import config, i18n

    for name, value in {"DATA_DIR": home, "CONFIG_PATH": home / "config.json",
                        "ENV_PATH": home / "unused.env"}.items():
        monkeypatch.setattr(paths, name, value)
    monkeypatch.setattr(config, "_load_env", lambda: None)
    monkeypatch.setattr(config.ConfigStore, "_instance", None)

    def forbidden(*args, **kwargs):
        pytest.fail("Reminder test attempted a real notification, process or network")

    monkeypatch.setattr(socket.socket, "connect", forbidden)
    monkeypatch.setattr(socket, "create_connection", forbidden)
    monkeypatch.setattr(subprocess, "run", forbidden)
    monkeypatch.setattr(subprocess, "Popen", forbidden)

    def load(directory=home, real_transport=False):
        directory.mkdir(parents=True, exist_ok=True)
        spec = importlib.util.spec_from_file_location(
            "reminder_timing_" + uuid4().hex, ROOT / "scripts" / "remind_check.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        module.REMINDERS_PATH = directory / "reminders.json"
        module.STATE_PATH = directory / "remind_state.json"
        module.LOG_PATH = directory / "remind.log"
        monkeypatch.setattr(module, "_load_cfg", lambda: {
            "ddl_deadline_guard_enabled": False, "telegram_enabled": False})
        monkeypatch.setattr(module, "_load_pending_ddls", forbidden)
        monkeypatch.setattr(module, "_open_url", forbidden)
        if not real_transport:
            monkeypatch.setattr(module, "_send_notification", forbidden)
        return module

    with i18n.language_context("en"):
        yield SimpleNamespace(home=home, paths=paths, load=load, forbidden=forbidden)


@pytest.fixture
def rc(runtime):
    return runtime.load()


def freeze(rc, monkeypatch, when="2026-09-08T12:00:00+02:00"):
    now = dt.datetime.fromisoformat(when)

    class Clock(dt.datetime):
        @classmethod
        def now(cls, tz=None):
            return cls.fromisoformat(now.astimezone(tz).isoformat())

    monkeypatch.setattr(rc, "datetime", Clock)
    return now


def save(runtime, rc, *entries):
    runtime.paths.atomic_write_json(rc.REMINDERS_PATH, {"reminders": list(entries)})


def entry(start="2026-09-08T12:00:00+02:00", **fields):
    return {"id": 1, "title": "Meeting", "start": start, "end": "", "note": "Notes", **fields}


def accept(monkeypatch, rc):
    sent = []

    def send(*args):
        sent.append(args)
        return True

    monkeypatch.setattr(rc, "_send_notification", send)
    return sent


def test_five_minutes_in_future_does_not_send_now(runtime, rc, monkeypatch):
    freeze(rc, monkeypatch)
    save(runtime, rc, entry("2026-09-08T12:05:00+02:00"))
    sent = accept(monkeypatch, rc)
    rc.check_and_notify()
    assert sent == []
    assert rc._load_state() == {}


@pytest.mark.parametrize("field", ["start", "end"])
@pytest.mark.parametrize("seconds,expected", [(-300, 0), (-1, 0), (0, 1), (1, 1),
                                             (120, 1), (300, 1), (301, 0), (86401, 0)])
def test_target_and_bounded_late_window(runtime, rc, monkeypatch, field, seconds, expected):
    target = dt.datetime.fromisoformat("2026-09-08T12:00:00+02:00")
    freeze(rc, monkeypatch, (target + dt.timedelta(seconds=seconds)).isoformat())
    save(runtime, rc, entry(start="", **{field: target.isoformat()}) if field == "end"
         else entry(target.isoformat()))
    before = rc.REMINDERS_PATH.read_bytes()
    sent = accept(monkeypatch, rc)
    rc.check_and_notify()
    rc.check_and_notify()
    assert len(sent) == expected
    assert set(rc._load_state()) == ({f"1:{field}:2026-09-08T10:00:00+00:00"} if expected else set())
    assert rc.REMINDERS_PATH.read_bytes() == before


def test_due_then_repeated_check_sends_once(runtime, rc, monkeypatch):
    save(runtime, rc, entry("2026-09-08T12:05:00+02:00"))
    sent = accept(monkeypatch, rc)
    freeze(rc, monkeypatch)
    rc.check_and_notify()
    freeze(rc, monkeypatch, "2026-09-08T12:05:00+02:00")
    rc.check_and_notify()
    rc.check_and_notify()
    assert len(sent) == 1
    assert rc._load_state() == {"1:start:2026-09-08T10:05:00+00:00": "2026-09-08T12:05:00+02:00"}


def test_cancellation_preserves_other_entries_and_metadata(runtime, rc, monkeypatch):
    freeze(rc, monkeypatch)
    save(runtime, rc, entry("2026-09-08T12:05:00+02:00"))
    sent = accept(monkeypatch, rc)
    rc.check_and_notify()
    payload = {"reminders": [entry("2026-09-09T12:00:00+02:00", id=2)], "custom": "keep"}
    runtime.paths.atomic_write_json(rc.REMINDERS_PATH, payload)
    freeze(rc, monkeypatch, "2026-09-08T12:05:00+02:00")
    rc.check_and_notify()
    assert sent == []
    assert json.loads(rc.REMINDERS_PATH.read_text()) == payload


@pytest.mark.parametrize("outcome", [False, None, "exception"])
def test_failed_or_unknown_acceptance_is_not_success(runtime, rc, monkeypatch, outcome):
    freeze(rc, monkeypatch)
    save(runtime, rc, entry())

    def send(*args):
        if outcome == "exception":
            raise OSError("private provider error")
        return outcome

    monkeypatch.setattr(rc, "_send_notification", send)
    rc.check_and_notify()
    assert rc._load_state() == {}
    sent = accept(monkeypatch, rc)
    rc.check_and_notify()
    rc.check_and_notify()
    assert len(sent) == 1
    assert set(rc._load_state()) == {START_KEY}


def test_test_mode_is_read_only_and_does_not_consume_state(runtime, rc, monkeypatch):
    freeze(rc, monkeypatch)
    save(runtime, rc, entry(), entry("2026-09-01T12:00:00+02:00", id=2))
    runtime.paths.atomic_write_json(rc.STATE_PATH, {"old:start": "2026-09-01T12:00:00+02:00"})
    before = {path.name: path.read_bytes() for path in (rc.STATE_PATH, rc.REMINDERS_PATH)}
    rc.check_and_notify(test_mode=True)
    assert {path.name: path.read_bytes() for path in (rc.STATE_PATH, rc.REMINDERS_PATH)} == before
    sent = accept(monkeypatch, rc)
    rc.check_and_notify()
    assert len(sent) == 1


def test_test_mode_does_not_create_deduplication_files(runtime, rc, monkeypatch):
    freeze(rc, monkeypatch)
    save(runtime, rc, entry())
    rc.check_and_notify(test_mode=True)
    assert not rc.STATE_PATH.exists()
    assert not rc.STATE_PATH.with_name("remind_state.json.lock").exists()


def test_two_runtime_homes_have_independent_deduplication(runtime, monkeypatch):
    modules = [runtime.load(runtime.home / name) for name in ("one", "two")]
    all_sent = []
    for rc in modules:
        freeze(rc, monkeypatch)
        save(runtime, rc, entry())
        all_sent.append(accept(monkeypatch, rc))
        rc.check_and_notify()
        rc.check_and_notify()
    assert [len(sent) for sent in all_sent] == [1, 1]
    assert [set(rc._load_state()) for rc in modules] == [{START_KEY}, {START_KEY}]


def test_overlapping_checks_send_once(runtime, rc, monkeypatch):
    freeze(rc, monkeypatch)
    save(runtime, rc, entry())
    entered, release = Event(), Event()
    sent = []

    def send(*args):
        sent.append(args)
        entered.set()
        assert release.wait(5)
        return True

    monkeypatch.setattr(rc, "_send_notification", send)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(rc.check_and_notify)
        assert entered.wait(5)
        second = pool.submit(rc.check_and_notify)
        try:
            second.result(timeout=3)
        finally:
            release.set()
        first.result(timeout=3)
    assert len(sent) == 1
    assert set(rc._load_state()) == {START_KEY}


def test_cancelled_during_check_is_rechecked_before_next_send(runtime, rc, monkeypatch):
    freeze(rc, monkeypatch)
    save(runtime, rc, entry(), entry(id=2))
    sent = []

    def send(*args):
        sent.append(args)
        save(runtime, rc, entry())
        return True

    monkeypatch.setattr(rc, "_send_notification", send)
    rc.check_and_notify()
    assert len(sent) == 1
    assert set(rc._load_state()) == {START_KEY}


@pytest.mark.parametrize("state", [[], None, {"1:start": "legacy timestamp", "custom": {"keep": True}}])
def test_non_object_state_fails_closed_and_legacy_state_is_preserved(runtime, rc, monkeypatch, state):
    freeze(rc, monkeypatch)
    save(runtime, rc, entry())
    runtime.paths.atomic_write_json(rc.STATE_PATH, state)
    before = rc.STATE_PATH.read_bytes()
    sent = accept(monkeypatch, rc)
    rc.check_and_notify()
    assert sent == []
    assert rc.STATE_PATH.read_bytes() == before


def test_guard_keeps_advance_window_but_test_mode_does_not_consume(runtime, rc, monkeypatch):
    now = freeze(rc, monkeypatch)
    monkeypatch.setattr(rc, "_load_cfg", lambda: {"ddl_deadline_guard_open_url": False})
    monkeypatch.setattr(rc, "_load_pending_ddls", lambda: [
        {"school": "telecom-paris", "course": "Math", "name": "Assignment",
         "due": rc.datetime.fromisoformat((now + dt.timedelta(minutes=3)).isoformat())}])
    state = {}
    assert rc._check_deadline_guard(state, test_mode=True) is False
    assert state == {}
    sent = accept(monkeypatch, rc)
    assert rc._check_deadline_guard(state) is True
    assert rc._check_deadline_guard(state) is False
    assert len(sent) == 1
    assert len(state) == 1


def test_failed_guard_is_not_recorded_or_opened(runtime, rc, monkeypatch):
    now = freeze(rc, monkeypatch)
    monkeypatch.setattr(rc, "_load_cfg", lambda: {})
    monkeypatch.setattr(rc, "_load_pending_ddls", lambda: [
        {"due": rc.datetime.fromisoformat((now + dt.timedelta(minutes=3)).isoformat()),
         "url": "https://example.invalid/assignment"}])
    monkeypatch.setattr(rc, "_send_notification", lambda *args: False)
    state = {}
    assert rc._check_deadline_guard(state) is False
    assert state == {}


@pytest.mark.parametrize("system_ok,telegram_ok,expected", [
    (True, None, True), (False, None, False), (False, True, True),
    (False, False, False), (True, False, True),
])
def test_transport_reports_provider_acceptance(runtime, monkeypatch, system_ok, telegram_ok, expected):
    import urllib.request

    rc = runtime.load(real_transport=True)

    def system_notify(**kwargs):
        if not system_ok:
            raise OSError("desktop unavailable")

    monkeypatch.setitem(sys.modules, "plyer", SimpleNamespace(
        notification=SimpleNamespace(notify=system_notify)))

    def native(*args, **kwargs):
        if system_ok:
            return SimpleNamespace(returncode=0)
        raise subprocess.CalledProcessError(1, "fake-native")

    monkeypatch.setattr(subprocess, "run", native)
    monkeypatch.setattr(rc, "_load_cfg", lambda: {
        "telegram_enabled": telegram_ok is not None,
        "telegram_token": "fake-test-token", "telegram_allowed_ids": [123],
    })
    from io import BytesIO
    monkeypatch.setattr(urllib.request, "urlopen", lambda *a, **k: BytesIO(
        json.dumps({"ok": telegram_ok, "result": {"message_id": 1}}).encode()))
    assert rc._send_notification("Title", "Subtitle", "Body") is expected


def test_windows_native_checks_exit_code_and_treats_content_as_literal(runtime, monkeypatch):
    rc = runtime.load(real_transport=True)

    def unavailable(**kwargs):
        raise ImportError("no plyer backend")

    monkeypatch.setitem(sys.modules, "plyer", SimpleNamespace(
        notification=SimpleNamespace(notify=unavailable)))
    monkeypatch.setattr(sys, "platform", "win32")
    calls = []

    monkeypatch.setattr(subprocess, "CREATE_NO_WINDOW", 0x08000000, raising=False)

    def native(args, **kwargs):
        calls.append((args, kwargs))
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(subprocess, "run", native)
    assert rc._send_notification("Literal '$HOME'", '$(Do-Not-Run) "quoted"', "Body") is True
    command, options = calls[0]
    assert options["check"] is True
    assert options["creationflags"] & 0x08000000
    assert "-NonInteractive" in command
    assert "$ErrorActionPreference = 'Stop'" in command[-1]
    assert "CreateTextNode('Literal ''$HOME''')" in command[-1]


def test_success_is_persisted_before_processing_next_notification(runtime, rc, monkeypatch):
    freeze(rc, monkeypatch)
    save(runtime, rc, entry(), entry(id=2))

    def send(*args):
        if not rc.STATE_PATH.exists():
            return True
        assert set(rc._load_state()) == {START_KEY}
        return False

    monkeypatch.setattr(rc, "_send_notification", send)
    rc.check_and_notify()
    assert set(rc._load_state()) == {START_KEY}


def test_slow_ddl_fetch_does_not_send_after_deadline(runtime, rc, monkeypatch):
    freeze(rc, monkeypatch)
    monkeypatch.setattr(rc, "_load_cfg", lambda: {"ddl_deadline_guard_open_url": False})

    def fetch():
        freeze(rc, monkeypatch, "2026-09-08T12:04:00+02:00")
        return [{"due": rc.datetime.fromisoformat("2026-09-08T12:03:00+02:00")}]

    monkeypatch.setattr(rc, "_load_pending_ddls", fetch)
    sent = accept(monkeypatch, rc)
    assert rc._check_deadline_guard({}) is False
    assert sent == []


@pytest.mark.parametrize("kind", ["corrupt", "unreadable"])
def test_invalid_state_prevents_sending_and_overwrite(runtime, rc, monkeypatch, kind):
    freeze(rc, monkeypatch)
    save(runtime, rc, entry())
    runtime.paths.atomic_write_json(rc.STATE_PATH, {"old:end": "keep"})
    before = rc.STATE_PATH.read_bytes()
    original = Path.read_text

    def read(path, *args, **kwargs):
        if path == rc.STATE_PATH:
            if kind == "unreadable":
                raise PermissionError("private path")
            return "{invalid"
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", read)
    sent = accept(monkeypatch, rc)
    rc.check_and_notify()
    assert sent == []
    assert rc.STATE_PATH.read_bytes() == before


def test_atomic_write_failure_keeps_old_state_and_stops_batch(runtime, rc, monkeypatch):
    import os

    freeze(rc, monkeypatch)
    save(runtime, rc, entry(), entry(id=2))
    runtime.paths.atomic_write_json(rc.STATE_PATH, {"old:start": "keep"})
    before = rc.STATE_PATH.read_bytes()
    sent = accept(monkeypatch, rc)

    def fail_replace(*args):
        raise OSError("fake disk failure")

    monkeypatch.setattr(os, "replace", fail_replace)
    rc.check_and_notify()
    assert len(sent) == 1
    assert rc.STATE_PATH.read_bytes() == before


@pytest.mark.parametrize("start,now,expected", [
    ("2026-09-08T10:00:00+00:00", "2026-09-08T12:00:00+02:00", 1),
    ("2026-09-08T12:00:00", "2026-09-08T12:00:00+02:00", 1),
    ("2026-10-25T02:55:00+02:00", "2026-10-25T02:00:00+01:00", 1),
    ("2026-10-25T02:55:00+02:00", "2026-10-25T02:00:01+01:00", 0),
])
def test_offsets_naive_paris_times_and_dst(runtime, rc, monkeypatch, start, now, expected):
    freeze(rc, monkeypatch, now)
    save(runtime, rc, entry(start))
    sent = accept(monkeypatch, rc)
    rc.check_and_notify()
    assert len(sent) == expected


def test_locks_are_independent_and_released_on_error(runtime):
    from telecom_agent.reminders import reminder_check_lock

    one = runtime.home / "one" / "remind_state.json"
    two = runtime.home / "two" / "remind_state.json"
    with pytest.raises(RuntimeError):
        with reminder_check_lock(one) as acquired:
            assert acquired is True
            with reminder_check_lock(one) as overlap:
                assert overlap is False
            with reminder_check_lock(two) as independent:
                assert independent is True
            raise RuntimeError("fake check failure")
    with reminder_check_lock(one) as retry:
        assert retry is True
    assert one.with_name("remind_state.json.lock").exists()


@pytest.mark.parametrize("lang", ["en", "fr", "zh"])
def test_due_and_missed_labels_are_localized_without_translating_user_content(runtime, rc, monkeypatch, capsys, lang):
    from telecom_agent.i18n import language_context, t

    freeze(rc, monkeypatch)
    title = "R\u00e9union \u4e2d\u6587"
    save(runtime, rc, entry(title=title, end="2026-09-08T12:00:00+02:00"),
         entry("2026-09-08T11:00:00+02:00", id=2))
    sent = accept(monkeypatch, rc)
    with language_context(lang):
        rc.check_and_notify()
        assert len(sent) == 2
        assert sent[0][1] == t("notifications.reminder.just_started")
        assert sent[1][1] == t("notifications.reminder.just_due")
        assert all(title in message[2] for message in sent)
        rc.print_list()
        assert t("reminders.missed_window") in capsys.readouterr().out


def test_reminder_catalog_keys_and_placeholders_match(runtime):
    from string import Formatter

    catalogs = [json.loads((ROOT / "telecom_agent" / "locales" /
                           f"reminders.{lang}.json").read_text(encoding="utf-8"))
                for lang in ("en", "fr", "zh")]
    assert catalogs[0].keys() == catalogs[1].keys() == catalogs[2].keys()
    for key in catalogs[0]:
        placeholders = [{field for _, field, _, _ in Formatter().parse(catalog[key]) if field}
                        for catalog in catalogs]
        assert placeholders[0] == placeholders[1] == placeholders[2]


def test_review_windows_thread_launch_is_not_acceptance(runtime, monkeypatch):
    rc = runtime.load(real_transport=True)
    freeze(rc, monkeypatch)
    save(runtime, rc, entry())
    launched = []
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setitem(sys.modules, "plyer", SimpleNamespace(notification=SimpleNamespace(
        notify=lambda **kwargs: launched.append(kwargs))))
    native_calls = []

    def rejected(args, **kwargs):
        native_calls.append(args)
        raise subprocess.CalledProcessError(1, "fake-native")

    monkeypatch.setattr(subprocess, "run", rejected)
    rc.check_and_notify()
    assert rc._load_state() == {}
    assert native_calls and not launched


@pytest.mark.parametrize("phase", ["start", "end"])
def test_review_reused_id_new_due_not_deduplicated(runtime, rc, monkeypatch, phase):
    freeze(rc, monkeypatch)
    first = entry() if phase == "start" else entry(start="", end="2026-09-08T12:00:00+02:00")
    save(runtime, rc, first)
    sent = accept(monkeypatch, rc)
    rc.check_and_notify()
    save(runtime, rc)
    rc.check_and_notify()
    save(runtime, rc, {**first, phase: "2026-09-08T12:10:00+02:00", "title": "New event"})
    freeze(rc, monkeypatch, "2026-09-08T12:10:00+02:00")
    rc.check_and_notify()
    rc.check_and_notify()
    assert len(sent) == 2
    assert len(rc._load_state()) == 2


def test_review_unrelated_legacy_acceptance_does_not_block_new_due(runtime, rc, monkeypatch):
    freeze(rc, monkeypatch)
    save(runtime, rc, entry())
    legacy = {"1:start": "2026-09-07T12:00:00+02:00", "custom": {"keep": True}}
    runtime.paths.atomic_write_json(rc.STATE_PATH, legacy)
    sent = accept(monkeypatch, rc)
    rc.check_and_notify()
    rc.check_and_notify()
    assert len(sent) == 1
    assert all(rc._load_state()[key] == value for key, value in legacy.items())


@pytest.mark.parametrize("accepted", ["2026-09-08T11:30:00+02:00", "2026-09-08T12:00:00+02:00"])
def test_review_matching_legacy_acceptance_still_deduplicates(runtime, rc, monkeypatch, accepted):
    freeze(rc, monkeypatch)
    save(runtime, rc, entry())
    runtime.paths.atomic_write_json(rc.STATE_PATH, {"1:start": accepted})
    before = rc.STATE_PATH.read_bytes()
    sent = accept(monkeypatch, rc)
    rc.check_and_notify()
    assert sent == []
    assert rc.STATE_PATH.read_bytes() == before


def test_review_campus_fetch_does_not_block_local_poll(runtime, rc, monkeypatch):
    freeze(rc, monkeypatch)
    save(runtime, rc, entry("2026-09-08T12:01:00+02:00"))
    monkeypatch.setattr(rc, "_load_cfg", lambda: {"ddl_deadline_guard_open_url": False})
    entered, release = Event(), Event()

    def slow_fetch():
        entered.set()
        assert release.wait(8)
        return []

    monkeypatch.setattr(rc, "_load_pending_ddls", slow_fetch)
    sent = accept(monkeypatch, rc)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(rc.check_and_notify)
        assert entered.wait(5)
        freeze(rc, monkeypatch, "2026-09-08T12:01:00+02:00")
        second = pool.submit(rc.check_and_notify)
        try:
            second.result(timeout=3)
            assert len(sent) == 1
        finally:
            release.set()
        first.result(timeout=3)
    rc.check_and_notify()
    assert len(sent) == 1


@pytest.mark.parametrize("lang", ["en", "fr", "zh"])
def test_review_list_exposes_missed_start_even_with_future_end(runtime, rc, monkeypatch, capsys, lang):
    from telecom_agent.i18n import language_context, t

    freeze(rc, monkeypatch)
    save(runtime, rc, entry("2026-09-08T11:00:00+02:00", end="2026-09-08T13:00:00+02:00"))
    with language_context(lang):
        rc.print_list()
        line = next(line for line in capsys.readouterr().out.splitlines() if "Meeting" in line)
        assert t("reminders.missed_window") in line
        assert "09-08 13:00" in line


@pytest.mark.parametrize("now,due,expected", [
    ("2026-03-29T01:59:00+01:00", "2026-03-29T03:02:00+02:00", 1),
    ("2026-10-25T02:59:00+02:00", "2026-10-25T02:02:00+01:00", 1),
    ("2026-10-25T02:00:00+02:00", "2026-10-25T02:03:00+01:00", 0),
    ("2026-10-25T02:00:00+01:00", "2026-10-25T02:03:00+02:00", 0),
])
def test_review_guard_dst_uses_elapsed_minutes(runtime, rc, monkeypatch, now, due, expected):
    now_dt = dt.datetime.fromisoformat(now)

    class ParisClock(dt.datetime):
        @classmethod
        def now(cls, tz=None):
            return cls.fromtimestamp(now_dt.timestamp(), tz)

    monkeypatch.setattr(rc, "datetime", ParisClock)
    deadline = ParisClock.fromtimestamp(dt.datetime.fromisoformat(due).timestamp(), rc.PARIS_TZ)
    monkeypatch.setattr(rc, "_load_cfg", lambda: {"ddl_deadline_guard_open_url": False})
    monkeypatch.setattr(rc, "_load_pending_ddls", lambda: [{"due": deadline}])
    sent = accept(monkeypatch, rc)
    rc._check_deadline_guard({})
    assert len(sent) == expected
    if expected:
        assert sent[0][1] == "Due in 3 minutes; not submitted yet"


def test_review_guard_submission_url_is_sanitized_before_delivery_and_open(runtime, rc, monkeypatch, capsys):
    freeze(rc, monkeypatch)
    raw_url = "https://user:password-secret@moodle.test/mod/assign/view.php?id=42&token=query-secret#fragment-secret"
    monkeypatch.setattr(rc, "_load_cfg", lambda: {})
    monkeypatch.setattr(rc, "_load_pending_ddls", lambda: [{
        "due": rc.datetime.fromisoformat("2026-09-08T12:03:00+02:00"), "url": raw_url}])
    sent = accept(monkeypatch, rc)
    opened = []
    monkeypatch.setattr(rc, "_open_url", opened.append)
    assert rc._check_deadline_guard({}) is True
    assert opened == ["https://moodle.test/mod/assign/view.php?id=42"]
    assert opened[0] in sent[0][2]
    assert "secret" not in json.dumps(sent) + capsys.readouterr().out
