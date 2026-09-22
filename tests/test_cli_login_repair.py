"""Exercise upgrade confirmation through the actual CLI login entry point."""
from types import SimpleNamespace

import pytest

from tests.test_campus_login_repair import (
    FAKE_SECRET, NEW_IDP, isolated_runtime, legacy_config, save,
)


@pytest.mark.parametrize("lang,answer", [("en", "yes"), ("fr", "oui"), ("zh", "\u662f")])
def test_login_uses_repaired_school_in_same_invocation(isolated_runtime, monkeypatch, capsys, lang, answer):
    from telecom_agent import cli, i18n
    from telecom_agent.campus import auth
    from telecom_agent.config import ConfigStore

    before = save(isolated_runtime, legacy_config())
    monkeypatch.setattr(cli, "cfg", ConfigStore())
    monkeypatch.setattr(cli.sys, "stdin", SimpleNamespace(isatty=lambda: True))
    prompts = []
    calls = []

    def read(prompt):
        prompts.append(prompt)
        return answer

    def login(school, *, headless):
        calls.append((school.moodle_saml_idp, headless))
        return {"ws_token": "fake-cli-token", "cookies": {}, "synapses_authenticated": True}

    monkeypatch.setattr("builtins.input", read)
    monkeypatch.setattr(auth, "login_school", login)
    with i18n.language_context(lang):
        assert cli._cmd_login(SimpleNamespace(school="telecom-paris", show=True)) == 0
    assert calls == [(NEW_IDP, False)]
    assert len(prompts) == 1
    backups = list(isolated_runtime.DATA_DIR.glob("config.json.moodle-login.*.bak"))
    assert len(backups) == 1 and backups[0].read_bytes() == before
    assert ConfigStore().schools()["telecom-paris"].moodle_saml_idp == NEW_IDP
    output = capsys.readouterr().out + "".join(prompts)
    assert FAKE_SECRET not in output and "fake-cli-token" not in output


@pytest.mark.parametrize("interactive,answer", [(False, "yes"), (True, "no"), (True, "")])
def test_login_stops_without_repair_or_browser_when_unapproved(isolated_runtime, monkeypatch, capsys, interactive, answer):
    from telecom_agent import cli
    from telecom_agent.campus import auth
    from telecom_agent.config import ConfigStore

    before = save(isolated_runtime, legacy_config())
    monkeypatch.setattr(cli, "cfg", ConfigStore())
    monkeypatch.setattr(cli.sys, "stdin", SimpleNamespace(isatty=lambda: interactive))
    prompts = []
    calls = []
    monkeypatch.setattr("builtins.input", lambda prompt: prompts.append(prompt) or answer)
    monkeypatch.setattr(auth, "login_school", lambda *a, **k: calls.append("browser"))
    assert cli._cmd_login(SimpleNamespace(school="telecom-paris", show=True)) == 1
    assert calls == []
    assert len(prompts) == int(interactive)
    assert isolated_runtime.CONFIG_PATH.read_bytes() == before
    assert list(isolated_runtime.DATA_DIR.glob("config.json.moodle-login.*.bak")) == []
    assert FAKE_SECRET not in capsys.readouterr().out + "".join(prompts)
