"""Proactive care is wired back into the scheduler as two daily services
(care-morning 08:00 / care-evening 22:00) across the time-based backends
(taskschd / launchd / systemd).  Because care only pushes over Telegram, it is
dropped from the default set when Telegram is disabled.  psmux has no timed
semantics, so it deliberately carries no care spec.
"""
import json

from telecom_agent import scheduler
from telecom_agent.scheduler import taskschd, launchd, systemd, psmuxd


def test_available_service_names_include_care():
    names = scheduler.available_service_names()
    assert "care-morning" in names
    assert "care-evening" in names


def test_default_includes_care_when_telegram_enabled(monkeypatch, tmp_path):
    import telecom_agent.paths as paths
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps({"telegram_enabled": True}), encoding="utf-8")
    monkeypatch.setattr(paths, "CONFIG_PATH", cfg)

    names = scheduler._default_service_names()

    assert "care-morning" in names
    assert "care-evening" in names


def test_default_drops_care_when_telegram_disabled(monkeypatch, tmp_path):
    import telecom_agent.paths as paths
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps({"telegram_enabled": False}), encoding="utf-8")
    monkeypatch.setattr(paths, "CONFIG_PATH", cfg)

    names = scheduler._default_service_names()

    assert "care-morning" not in names
    assert "care-evening" not in names
    assert "telegram-bot" not in names  # care follows telegram


def test_taskschd_care_specs_target_care_check_at_windows():
    specs = taskschd._SERVICE_SPECS
    assert specs["care-morning"]["subcommand"] == "care-check"
    assert specs["care-morning"]["at"] == (8, 0)
    assert specs["care-evening"]["at"] == (22, 0)
    assert specs["care-evening"]["schedule"] == "daily"


def test_launchd_and_systemd_care_specs_use_calendar_windows():
    assert launchd._SERVICE_SPECS["care-morning"]["at"] == (8, 0)
    assert launchd._SERVICE_SPECS["care-evening"]["schedule_type"] == "calendar"
    assert systemd._SERVICE_SPECS["care-morning"]["at"] == (8, 0)
    assert systemd._SERVICE_SPECS["care-evening"]["timer_type"] == "calendar"


def test_psmux_has_no_care_spec():
    # psmux runs services as resident sessions; a run-and-exit care job has no
    # timed meaning there, so it is intentionally absent.
    assert "care-morning" not in psmuxd._SERVICE_SPECS
    assert "care-evening" not in psmuxd._SERVICE_SPECS
