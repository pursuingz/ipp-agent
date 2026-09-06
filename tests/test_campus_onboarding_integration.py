"""The real setup registry must be consumable by the real login dispatcher."""
from __future__ import annotations

import argparse
import os
import sys
from types import SimpleNamespace

import pytest

from telecom_agent import cli, config, i18n, paths, setup_wizard as wizard

_load_env = config._load_env


@pytest.fixture
def isolated(monkeypatch, tmp_path):
    monkeypatch.setattr(os, "environ", dict(os.environ))
    for key in list(os.environ):
        if key.startswith(("SCHOOL_", "EMAIL_")):
            monkeypatch.delenv(key)
    for name, filename in (("CONFIG_PATH", "config.json"), ("AGENT_CONFIG_PATH", "agent_config.json"), ("ENV_PATH", ".env")):
        monkeypatch.setattr(paths, name, tmp_path / filename)
        monkeypatch.setattr(wizard, name, tmp_path / filename)
    monkeypatch.setattr(config.ConfigStore, "_instance", None)
    monkeypatch.setattr(config, "_load_env", lambda: None)
    monkeypatch.setattr(cli, "cfg", config.ConfigStore())
    monkeypatch.setattr(i18n, "_current", "en")
    monkeypatch.setattr(wizard.sys, "platform", "win32")
    monkeypatch.setattr(wizard.sys.stdin, "isatty", lambda: True)
    monkeypatch.setenv("SCHOOL_TELECOM_PARIS_USERNAME", "test-student")
    monkeypatch.setenv("SCHOOL_TELECOM_PARIS_PASSWORD", "test-password")
    monkeypatch.setattr(wizard, "_dependency_checks", lambda: ([], []))
    monkeypatch.setattr(wizard, "_check_playwright_chromium", lambda: {"ok": True, "detail": "test-chromium"})
    monkeypatch.setattr(wizard, "_doctor_status", lambda: {
        "config_file_exists": paths.CONFIG_PATH.exists(),
        "agent": {"configured": True, "model": "test-model", "base_url": "https://example.invalid"},
    })
    def forbidden(*args, **kwargs):
        pytest.fail("An account editor reached installation or chat startup")
    monkeypatch.setattr(wizard, "_install_playwright_chromium", forbidden)
    monkeypatch.setattr(wizard, "_install_background_services", forbidden)
    monkeypatch.setattr(wizard.SetupConversation, "launch_main_agent", forbidden)
    def parse(*arguments):
        parser = argparse.ArgumentParser()
        wizard.register_setup_parser(parser.add_subparsers(), lambda text: (22, 0))
        return parser.parse_args(["setup", "--skip-launchd", *arguments])
    return SimpleNamespace(parse=parse, forbidden=forbidden)


def answers(monkeypatch, *values):
    values = iter(values)
    monkeypatch.setattr("builtins.input", lambda prompt="": next(values))


@pytest.mark.parametrize("initial", [None, {"language": "zh", "language_selected": True}, {"telegram_enabled": False}])
def test_full_setup_supplies_a_school_to_login(isolated, monkeypatch, capsys, initial):
    if initial is not None:
        config.ConfigStore().update(initial)
    answers(monkeypatch, "no", "skip")
    assert wizard.run_setup_wizard(isolated.parse()) == 0
    from telecom_agent.campus import auth
    selected = []
    def login(school, *, headless):
        selected.append(school)
        return {"ws_token": "synthetic-token", "cookies": {}}
    monkeypatch.setattr(auth, "login_school", login)
    assert cli._cmd_login(SimpleNamespace(school=None, show=False)) == 0
    assert [school.id for school in selected] == ["telecom-paris"]
    assert selected[0].moodle_base_url == "https://moodle.ip-paris.fr"
    assert selected[0].synapses_base_url == "https://synapses.telecom-paris.fr"
    for key, value in (initial or {}).items():
        assert config.ConfigStore().get(key) == value
    output = capsys.readouterr().out
    assert "telecom-agent setup --school" in output
    assert "telecom-agent setup --email" in output


@pytest.mark.parametrize("missing", ["registry", "credentials", "browser"])
def test_finish_does_not_claim_campus_ready_when_prerequisites_missing(isolated, monkeypatch, capsys, missing):
    from telecom_agent.campus.accounts import ensure_default_schools
    ensure_default_schools()
    if missing == "registry":
        config.ConfigStore().update({"schools": {}})
    elif missing == "credentials":
        monkeypatch.delenv("SCHOOL_TELECOM_PARIS_PASSWORD")
    else:
        monkeypatch.setattr(wizard, "_check_playwright_chromium", lambda: {"ok": False, "detail": "missing"})
    answers(monkeypatch, "skip")
    assert wizard.SetupConversation(isolated.parse()).finish() == 0
    output = capsys.readouterr().out
    assert i18n.t("setup.finish.campus_ready") not in output
    assert "telecom-agent setup" in output


def test_email_only_route_does_not_touch_llm_or_browser(isolated, monkeypatch):
    monkeypatch.setattr(wizard, "_dependency_checks", isolated.forbidden)
    monkeypatch.setattr(wizard, "_check_playwright_chromium", isolated.forbidden)
    monkeypatch.setattr(wizard, "_doctor_status", isolated.forbidden)
    answers(monkeypatch, "only-mail@example.fr")
    monkeypatch.setattr(wizard, "_read_secret", lambda prompt: "mail-secret")
    assert wizard.run_setup_wizard(isolated.parse("--school", "telecom-paris", "--email")) == 0
    assert not paths.AGENT_CONFIG_PATH.exists()


@pytest.mark.parametrize("arguments,interactive", [
    (("--school", "not-a-school"), True),
    (("--school", "telecom-paris", "--yes"), True),
    (("--email",), False),
])
def test_invalid_or_noninteractive_targeted_request_has_no_writes(isolated, monkeypatch, arguments, interactive):
    monkeypatch.setattr(i18n, "_current", None)
    monkeypatch.setattr(wizard.sys.stdin, "isatty", lambda: interactive)
    monkeypatch.setattr(wizard, "_dependency_checks", isolated.forbidden)
    monkeypatch.setattr("builtins.input", isolated.forbidden)
    assert wizard.run_setup_wizard(isolated.parse(*arguments)) == 2
    assert not paths.CONFIG_PATH.exists()
    assert not paths.ENV_PATH.exists()


def test_default_registry_write_failure_stops_without_exposing_diagnostic(isolated, monkeypatch, capsys):
    def fail_write(*args, **kwargs):
        raise OSError("sensitive-value")
    monkeypatch.setattr(paths, "atomic_write_json", fail_write)
    assert wizard.run_setup_wizard(isolated.parse()) == 1
    assert "sensitive-value" not in capsys.readouterr().out


@pytest.mark.parametrize("arguments", [(), ("--school",), ("--email",), ("--school", "telecom-paris")])
@pytest.mark.parametrize("contents", ['{"private_setting": "keep-me",}', '{"schools": {"telecom_paris": {}}}'])
def test_invalid_existing_config_stops_before_language_write(isolated, monkeypatch, capsys, arguments, contents):
    paths.CONFIG_PATH.write_text(contents, encoding="utf-8")
    monkeypatch.setattr(i18n, "_current", None)
    monkeypatch.setattr("builtins.input", isolated.forbidden)
    monkeypatch.setattr(wizard, "_dependency_checks", isolated.forbidden)
    assert wizard.run_setup_wizard(isolated.parse(*arguments)) == 1
    assert paths.CONFIG_PATH.read_text(encoding="utf-8") == contents
    assert not paths.ENV_PATH.exists()
    output = capsys.readouterr().out
    assert "keep-me" not in output
    assert i18n.t("onboarding.config_invalid") in output


def test_reloaded_school_password_keeps_literal_interpolation_syntax(isolated, monkeypatch):
    from telecom_agent.campus.accounts import save_account
    from telecom_agent.campus.schools import school_credentials
    save_account("telecom-paris", school_username="student", school_password="literal-${OTHER_VALUE}")
    monkeypatch.setenv("OTHER_VALUE", "must-not-substitute")
    monkeypatch.delenv("SCHOOL_TELECOM_PARIS_USERNAME", raising=False)
    monkeypatch.delenv("SCHOOL_TELECOM_PARIS_PASSWORD", raising=False)
    _load_env()
    assert school_credentials("telecom-paris") == ("student", "literal-${OTHER_VALUE}")


@pytest.mark.parametrize("command", ["login", "ddl", "schedule", "grades"])
def test_saved_pending_school_cannot_reach_runtime_dispatch(isolated, monkeypatch, capsys, command):
    from telecom_agent.campus.accounts import save_account
    from telecom_agent.campus import auth
    config.ConfigStore().update({"schools": {"polytechnique": {"enabled": True}}})
    save_account("polytechnique", school_username="pending-student", school_password="test-secret")
    monkeypatch.setattr(auth, "login_school", isolated.forbidden)
    for name in ("collect_ddls", "collect_schedule", "collect_grades"):
        if hasattr(cli, name):
            monkeypatch.setattr(cli, name, isolated.forbidden)
    assert config.ConfigStore().get("schools")["polytechnique"]["enabled"] is True
    assert not config.ConfigStore().enabled_schools()
    assert getattr(cli, f"_cmd_{command}")(SimpleNamespace(school=None, show=False)) == 1


def test_primary_install_form_round_trips_passwords_without_losing_symbols(isolated, monkeypatch):
    from dotenv import dotenv_values
    from telecom_agent.agent import tools
    monkeypatch.setattr(tools, "ENV_PATH", paths.ENV_PATH)
    monkeypatch.setattr(tools, "CONFIG_PATH", paths.CONFIG_PATH)
    monkeypatch.setitem(sys.modules, "agent", SimpleNamespace(
        tool_save_credentials=tools.tool_save_credentials, load_agent_config=lambda: {},
    ))
    monkeypatch.delenv("SCHOOL_TELECOM_PARIS_USERNAME")
    monkeypatch.delenv("SCHOOL_TELECOM_PARIS_PASSWORD")
    monkeypatch.setattr(wizard.SetupConversation, "_test_email_login", lambda self: (True, ""))
    password = "  test #'$ ${NOT_A_VARIABLE}  "
    monkeypatch.setattr(wizard, "_read_secret", lambda prompt: password)
    answers(monkeypatch, "new-student", "test@example.fr", "no", "skip")
    assert wizard.run_setup_wizard(isolated.parse()) == 0
    stored = dotenv_values(paths.ENV_PATH, interpolate=False)
    assert stored["SCHOOL_TELECOM_PARIS_PASSWORD"] == password
    assert stored["EMAIL_PASSWORD"] == password


def test_primary_form_reuses_partial_username_and_offers_to_keep_mailbox(isolated, monkeypatch, capsys):
    from telecom_agent.campus.accounts import account_settings, ensure_default_schools, save_account
    ensure_default_schools()
    save_account("telecom-paris", email_username="existing@example.fr", email_password="existing-mail-secret")
    monkeypatch.delenv("SCHOOL_TELECOM_PARIS_PASSWORD")
    monkeypatch.setattr(wizard, "_read_secret", lambda prompt: "new-school-secret")
    monkeypatch.setattr(wizard.SetupConversation, "_test_email_login", isolated.forbidden)
    answers(monkeypatch, "", "1")
    conversation = wizard.SetupConversation(isolated.parse())
    assert conversation.handle_telecom_account({}) is True
    settings = account_settings("telecom-paris")
    assert settings["school_username"] == "test-student"
    assert settings["school_password"] == "new-school-secret"
    assert settings["email_username"] == "existing@example.fr"
    assert settings["email_password"] == "existing-mail-secret"
    output = capsys.readouterr().out
    assert "test-student" in output and "existing@example.fr" in output
    assert "new-school-secret" not in output and "existing-mail-secret" not in output
