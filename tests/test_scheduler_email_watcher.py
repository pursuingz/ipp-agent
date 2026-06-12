"""The mailbox watcher (email_watcher.py) is a resident polling service: it logs
into Zimbra z.imt.fr read-only every 60s and pushes new mail over Telegram.  It
is wired back into the scheduler alongside the other resident services
(telegram-bot / wechat-bot / web) across all four backends.  Because its only
push channel is Telegram, it is dropped from the default set when Telegram is
disabled — exactly like proactive care.

It also inherited an Asia/Shanghai timestamp; the wired script must stamp state
and logs in Europe/Paris.
"""
import importlib.util
import json
from pathlib import Path

from telecom_agent import scheduler
from telecom_agent.scheduler import taskschd, launchd, systemd, psmuxd
from telecom_agent.campus.synapses import PARIS_TZ

ROOT = Path(__file__).resolve().parent.parent
EW_PATH = ROOT / "scripts" / "email_watcher.py"


def _load_email_watcher():
    spec = importlib.util.spec_from_file_location("email_watcher_under_test", EW_PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_available_service_names_include_email_watcher():
    assert "email-watcher" in scheduler.available_service_names()


def test_default_includes_email_watcher_when_telegram_enabled(monkeypatch, tmp_path):
    import telecom_agent.paths as paths
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps({"telegram_enabled": True}), encoding="utf-8")
    monkeypatch.setattr(paths, "CONFIG_PATH", cfg)

    assert "email-watcher" in scheduler._default_service_names()


def test_default_drops_email_watcher_when_telegram_disabled(monkeypatch, tmp_path):
    import telecom_agent.paths as paths
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps({"telegram_enabled": False}), encoding="utf-8")
    monkeypatch.setattr(paths, "CONFIG_PATH", cfg)

    names = scheduler._default_service_names()
    assert "email-watcher" not in names      # follows telegram
    assert "telegram-bot" not in names


def test_taskschd_email_watcher_is_resident_onlogon():
    spec = taskschd._SERVICE_SPECS["email-watcher"]
    assert spec["subcommand"] == "email-watcher"
    assert spec["schedule"] == "onlogon"      # resident, not a timed job


def test_resident_backends_keep_email_watcher_alive():
    # launchd: RunAtLoad + KeepAlive; systemd: Restart=always, no timer
    assert launchd._SERVICE_SPECS["email-watcher"]["keep_alive"] is True
    assert launchd._SERVICE_SPECS["email-watcher"]["run_at_load"] is True
    assert systemd._SERVICE_SPECS["email-watcher"]["restart"] == "always"
    assert systemd._SERVICE_SPECS["email-watcher"]["has_timer"] is False
    assert "email-watcher" in psmuxd._SERVICE_SPECS


def test_email_watcher_stamps_paris_not_shanghai():
    mod = _load_email_watcher()
    # The Asia/Shanghai CST constant is gone; the script anchors on PARIS_TZ.
    assert not hasattr(mod, "CST")
    assert mod.PARIS_TZ is PARIS_TZ
