"""Account editors exercise real storage with synthetic secrets and no network."""
from __future__ import annotations

import argparse
import importlib
from types import SimpleNamespace

import pytest
from dotenv import dotenv_values

from telecom_agent import config, i18n, paths, setup_wizard as wizard


@pytest.fixture
def editing(monkeypatch, tmp_path):
    monkeypatch.setattr(paths, "CONFIG_PATH", tmp_path / "config.json")
    monkeypatch.setattr(paths, "ENV_PATH", tmp_path / ".env")
    monkeypatch.setattr(wizard, "CONFIG_PATH", paths.CONFIG_PATH)
    monkeypatch.setattr(wizard, "ENV_PATH", paths.ENV_PATH)
    monkeypatch.setattr(config.ConfigStore, "_instance", None)
    monkeypatch.setattr(config, "_load_env", lambda: None)
    monkeypatch.setattr(i18n, "_current", "en")
    import os
    monkeypatch.setattr(os, "environ", dict(os.environ))
    for key in list(os.environ):
        if key.startswith(("SCHOOL_", "EMAIL_")):
            monkeypatch.delenv(key)
    accounts = importlib.import_module("telecom_agent.campus.accounts")
    flow_mod = importlib.import_module("telecom_agent.campus.setup_flow")
    args = SimpleNamespace(skip_credential_prompts=False)
    conversation = wizard.SetupConversation(args)
    def script(answers, secrets=()):
        answers, secrets = iter(answers), iter(secrets)
        monkeypatch.setattr(conversation, "prompt", lambda: next(answers))
        monkeypatch.setattr(wizard, "_read_secret", lambda prompt: next(secrets))
        return flow_mod.SchoolSetupFlow(conversation)
    return SimpleNamespace(accounts=accounts, script=script, conversation=conversation)


def test_setup_accepts_targeted_school_and_email_flags():
    parser = argparse.ArgumentParser()
    wizard.register_setup_parser(parser.add_subparsers(), lambda value: (22, 0))
    selected = parser.parse_args(["setup", "--school", "polytechnique", "--email"])
    assert selected.school == "polytechnique"
    assert selected.email is True
    assert parser.parse_args(["setup", "--school"]).school == ""


def test_additional_school_mailbox_does_not_replace_primary(editing, capsys):
    accounts = editing.accounts
    accounts.ensure_default_schools()
    accounts.save_account("telecom-paris", school_username="primary", school_password="primary-secret",
                          email_username="primary@telecom-paris.fr", email_password="primary-mail-secret")
    flow = editing.script(["second", "second@example.fr"], ["second-secret"] * 2 + ["mail-secret"] * 2)
    assert flow.edit("polytechnique") is True
    values = dotenv_values(paths.ENV_PATH)
    assert values["EMAIL_USERNAME"] == "primary@telecom-paris.fr"
    assert values["EMAIL_PASSWORD"] == "primary-mail-secret"
    assert values["SCHOOL_POLYTECHNIQUE_USERNAME"] == "second"
    assert values["SCHOOL_POLYTECHNIQUE_EMAIL_USERNAME"] == "second@example.fr"
    assert config.ConfigStore().schools()["polytechnique"].enabled is False
    output = capsys.readouterr().out
    assert "not connected" in output.lower()
    for secret in ("primary-secret", "primary-mail-secret", "second-secret", "mail-secret"):
        assert secret not in output


def test_email_only_editor_preserves_school_credentials(editing):
    editing.accounts.ensure_default_schools()
    editing.accounts.save_account("telecom-paris", school_username="primary", school_password="school-secret")
    flow = editing.script(["mail@example.fr"], [" mail #'$password "] * 2)
    assert flow.edit("telecom-paris", email_only=True) is True
    values = dotenv_values(paths.ENV_PATH, interpolate=False)
    assert values["SCHOOL_TELECOM_PARIS_USERNAME"] == "primary"
    assert values["SCHOOL_TELECOM_PARIS_PASSWORD"] == "school-secret"
    assert values["EMAIL_PASSWORD"] == " mail #'$password "


def test_invalid_school_does_not_write(editing, capsys):
    assert editing.script([]).edit("not-a-school") is False
    assert not paths.ENV_PATH.exists()
    assert not paths.CONFIG_PATH.exists()
    assert "not-a-school" in capsys.readouterr().out


def test_cancel_before_mailbox_save_keeps_existing_settings(editing):
    editing.accounts.save_account("telecom-paris", email_username="old@example.fr", email_password="original")
    before = paths.ENV_PATH.read_bytes()
    flow = editing.script(["2", "quit"])
    assert flow.edit("telecom-paris", email_only=True) is False
    assert paths.ENV_PATH.read_bytes() == before


def test_declining_additional_schools_never_writes(editing):
    assert editing.script(["no"]).offer_additional() is True
    assert not paths.ENV_PATH.exists()
    assert not paths.CONFIG_PATH.exists()


def test_additional_school_selector_can_repeat_then_finish(editing):
    flow = editing.script(["yes", "polytechnique", "first", "", "yes", "ensae", "second", "", "no"],
                          ["first-password"] * 2 + ["second-password"] * 2)
    assert flow.offer_additional() is True
    values = dotenv_values(paths.ENV_PATH)
    assert values["SCHOOL_POLYTECHNIQUE_USERNAME"] == "first"
    assert values["SCHOOL_ENSAE_USERNAME"] == "second"
    assert "EMAIL_USERNAME" not in values


def test_existing_mailbox_can_be_kept_without_password_prompt(editing):
    editing.accounts.save_account("telecom-paris", email_username="old@example.fr", email_password="original")
    before = paths.ENV_PATH.read_bytes()
    assert editing.script([""]).edit("telecom-paris", email_only=True) is True
    assert paths.ENV_PATH.read_bytes() == before


def test_replacing_mail_address_without_password_does_not_corrupt_pair(editing):
    editing.accounts.save_account("telecom-paris", email_username="old@example.fr", email_password="original")
    before = paths.ENV_PATH.read_bytes()
    assert editing.script(["2", "new@example.fr"], [""]).edit("telecom-paris", email_only=True) is True
    assert paths.ENV_PATH.read_bytes() == before


@pytest.mark.parametrize("answer,enabled", [("no", False), ("yes", True)])
def test_existing_disabled_school_requires_explicit_enable(editing, answer, enabled):
    editing.accounts.ensure_default_schools()
    editing.accounts.save_account("telecom-paris", school_username="student", school_password="saved-password")
    schools = config.ConfigStore().get("schools")
    schools["telecom-paris"]["enabled"] = False
    config.ConfigStore().update({"schools": schools})
    before = paths.ENV_PATH.read_bytes()
    assert editing.script(["", "", answer]).edit("telecom-paris") is True
    assert config.ConfigStore().schools()["telecom-paris"].enabled is enabled
    assert paths.ENV_PATH.read_bytes() == before


def test_numeric_selector_retries_invalid_choice_and_preserves_empty_registry(editing):
    config.ConfigStore().update({"schools": {}})
    assert editing.script(["not-an-id", "2", "person", ""], ["password"] * 2).edit() is True
    assert list(config.ConfigStore().schools()) == ["polytechnique"]
    assert config.ConfigStore().schools()["polytechnique"].enabled is False


@pytest.mark.parametrize("lang", ["en", "fr", "zh"])
def test_email_edit_validation_and_save_use_selected_language(editing, monkeypatch, capsys, lang):
    monkeypatch.setattr(i18n, "_current", lang)
    flow = editing.script(["not-an-email", "student@example.fr"], ["secret"] * 2)
    assert flow.edit("polytechnique", email_only=True) is True
    output = capsys.readouterr().out
    assert i18n.t("onboarding.email_invalid") in output
    assert i18n.t("onboarding.unsupported") in output
    assert "onboarding." not in output
    assert "secret" not in output


def test_save_error_is_reported_without_diagnostic_or_secret(editing, monkeypatch, capsys):
    import telecom_agent.campus.setup_flow as flow_module
    def fail_save(*args, **kwargs):
        raise OSError("secret diagnostic")
    monkeypatch.setattr(flow_module, "save_account", fail_save)
    assert editing.script(["student@example.fr"], ["password"] * 2).edit("polytechnique", email_only=True) is False
    output = capsys.readouterr().out
    assert "secret diagnostic" not in output
    assert i18n.t("onboarding.save_failed") in output
    assert not paths.ENV_PATH.exists()


@pytest.mark.parametrize("lang,decline", [("en", "no"), ("fr", "non"), ("zh", "否")])
def test_optional_prompt_and_later_commands_are_localized(editing, monkeypatch, capsys, lang, decline):
    monkeypatch.setattr(i18n, "_current", lang)
    flow = editing.script(["help", "status", decline])
    assert flow.offer_additional() is True
    output = capsys.readouterr().out
    assert "onboarding." not in output
    assert "telecom-agent setup --school" in output
    assert "telecom-agent setup --email" in output
    assert {"en": "another school", "fr": "autre", "zh": "其他学校"}[lang] in output
