"""Confirmed Moodle-default repair, using disposable configuration only."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
import importlib
import json
import os
from pathlib import Path
import socket
from string import Formatter

import dotenv
import pytest


OLD_IDP = "9db0de7988a4bf8cac68ddab968afc00"
NEW_IDP = "f607987e0e3724673e8a34118d96dae5"
FAKE_SECRET = "fake-password-token-AuthState-secret"


@pytest.fixture(autouse=True)
def isolated_runtime(tmp_path, monkeypatch):
    monkeypatch.setattr(os, "environ", os.environ.copy())
    for key in list(os.environ):
        if key.startswith(("SCHOOL_", "EMAIL_")):
            monkeypatch.delenv(key)
    home = tmp_path / "runtime"
    home.mkdir()
    monkeypatch.setenv("TELECOM_AGENT_HOME", str(home))
    monkeypatch.setenv("TELECOM_AGENT_LEGACY_SJTU_HOME", str(tmp_path / "legacy"))
    monkeypatch.setenv("TELECOM_AGENT_NO_MIGRATION", "1")
    monkeypatch.setenv("PYTHON_DOTENV_DISABLED", "1")
    monkeypatch.setattr(dotenv, "load_dotenv", lambda *args, **kwargs: False)
    from telecom_agent import config, i18n, paths

    monkeypatch.setattr(paths, "DATA_DIR", home)
    monkeypatch.setattr(paths, "CONFIG_PATH", home / "config.json")
    monkeypatch.setattr(paths, "ENV_PATH", home / ".env")
    monkeypatch.setattr(paths, "PROJECT_ROOT", tmp_path / "no-project-example")
    monkeypatch.setattr(config.ConfigStore, "_instance", None)
    monkeypatch.setattr(i18n, "_current", "en")
    monkeypatch.setattr(i18n, "_catalogs", {})
    monkeypatch.setattr(paths, "ensure_runtime_layout", forbidden)
    monkeypatch.setattr(socket.socket, "connect", forbidden)
    monkeypatch.setattr(socket.socket, "connect_ex", forbidden)
    return paths


def forbidden(*args, **kwargs):
    pytest.fail("Unexpected I/O, prompt, migration, or network access")


def legacy_config():
    return {
        "language": "fr",
        "language_selected": True,
        "private_setting": FAKE_SECRET,
        "unrelated": {"keep": [1, {"enabled": False}]},
        "schools": {
            "telecom-paris": {
                "enabled": True,
                "priority": 3,
                "sso": "cerbere",
                "custom": {"keep": True},
                "moodle": {
                    "base_url": "https://moodle.ip-paris.fr",
                    "saml_idp": OLD_IDP,
                    "custom": {"keep": [2]},
                },
                "synapses": {
                    "base_url": "https://synapses.custom.invalid",
                    "saml_idp": "https://custom.invalid/idp?AuthState=" + FAKE_SECRET,
                    "keep": [3],
                },
            },
            "polytechnique": {"enabled": False, "priority": 9, "keep": [4]},
            "custom-campus": {
                "enabled": True, "sso": "custom",
                "moodle": {"base_url": "https://custom.invalid", "saml_idp": OLD_IDP},
            },
        },
    }


def school_from(data=None):
    from telecom_agent.campus.schools import parse_school

    return parse_school("telecom-paris", (data or legacy_config())["schools"]["telecom-paris"])


def prepare():
    module = importlib.import_module("telecom_agent.campus.setup_flow")
    helper = getattr(module, "prepare_school_login", None)
    assert callable(helper), "Task 1 must expose prepare_school_login"
    return helper


def save(paths, data):
    paths.atomic_write_json(paths.CONFIG_PATH, data)
    return paths.CONFIG_PATH.read_bytes()


def backup_files(paths):
    return [path for path in paths.DATA_DIR.iterdir() if path.name != "config.json"]


def assert_sanitized(messages, capsys, caplog):
    captured = capsys.readouterr()
    assert FAKE_SECRET not in "\n".join(messages) + captured.out + captured.err + caplog.text


def test_new_install_uses_current_moodle_entry_without_changing_synapses(isolated_runtime):
    from telecom_agent.campus.accounts import ensure_default_schools
    from telecom_agent.config import ConfigStore

    assert ensure_default_schools() is True
    school = ConfigStore().schools()["telecom-paris"]
    assert school.moodle_base_url == "https://moodle.ip-paris.fr"
    assert school.moodle_saml_idp == NEW_IDP
    assert school.synapses_base_url == "https://synapses.telecom-paris.fr"
    assert school.synapses_saml_idp == "https://cerbere.telecom-paris.fr/saml2/idp"


def test_example_matches_current_packaged_registry(isolated_runtime):
    from telecom_agent.campus.accounts import default_schools

    example = Path(__file__).resolve().parents[1] / "config.example.json"
    registry = json.loads(example.read_text(encoding="utf-8"))["schools"]
    assert school_from({"schools": registry}).moodle_saml_idp == NEW_IDP
    assert registry == default_schools()


@pytest.mark.parametrize("fields", [
    {"moodle_saml_idp": NEW_IDP},
    {"moodle_saml_idp": "custom-idp"},
    {"moodle_saml_idp": OLD_IDP + "x"},
    {"moodle_saml_idp": " " + OLD_IDP},
    {"moodle_saml_idp": None},
    {"id": "polytechnique"},
    {"enabled": False},
    {"sso": "custom"},
    {"moodle_base_url": None},
    {"moodle_base_url": "http://moodle.ip-paris.fr"},
    {"moodle_base_url": "https://moodle.ip-paris.fr.evil.invalid"},
    {"moodle_base_url": "https://moodle.ip-paris.fr/custom"},
    {"moodle_base_url": "https://moodle.ip-paris.fr?AuthState=" + FAKE_SECRET},
    {"moodle_base_url": "https://user@moodle.ip-paris.fr"},
    {"moodle_base_url": "https://custom.invalid"},
])
@pytest.mark.parametrize("interactive", [False, True])
def test_current_custom_disabled_schools_pass_through_without_io(
    isolated_runtime, monkeypatch, fields, interactive,
):
    from telecom_agent.config import ConfigStore

    run = prepare()
    school = replace(school_from(), **fields)
    monkeypatch.setattr(Path, "open", forbidden)
    monkeypatch.setattr(ConfigStore, "reload_if_changed", forbidden)
    monkeypatch.setattr(ConfigStore, "update", forbidden)
    assert run(school, interactive=interactive, read=forbidden, say=forbidden) is school


@pytest.mark.parametrize("language,answer", [("en", "yes"), ("en", " Y "), ("fr", "oui"), ("fr", "O"), ("zh", "\u662f")])
@pytest.mark.parametrize("trailing_slash", [False, True])
def test_confirmation_repairs_only_moodle_after_exact_backup(
    isolated_runtime, monkeypatch, capsys, caplog, language, answer, trailing_slash,
):
    from telecom_agent import i18n
    from telecom_agent.config import ConfigStore

    run = prepare()
    data = legacy_config()
    if trailing_slash:
        data["schools"]["telecom-paris"]["moodle"]["base_url"] += "/"
    before = save(isolated_runtime, data)
    school = school_from(data)
    expected = deepcopy(data)
    expected["schools"]["telecom-paris"]["moodle"]["saml_idp"] = NEW_IDP
    real_update = ConfigStore.update
    updates = []

    def checked_update(store, changes):
        backups = backup_files(isolated_runtime)
        assert len(backups) == 1
        assert backups[0].read_bytes() == before
        assert isolated_runtime.CONFIG_PATH.read_bytes() == before
        updates.append(changes)
        return real_update(store, changes)

    monkeypatch.setattr(ConfigStore, "update", checked_update)
    messages = []
    prompts = []

    def read(prompt):
        prompts.append(prompt)
        return answer

    with i18n.language_context(language):
        result = run(school, interactive=True, read=read, say=messages.append)
    assert result == school_from(expected)
    assert result is not school
    assert ConfigStore().raw() == expected
    assert json.loads(isolated_runtime.CONFIG_PATH.read_text(encoding="utf-8")) == expected
    assert updates == [{"schools": expected["schools"]}]
    assert len(prompts) == 1
    assert not isolated_runtime.ENV_PATH.exists()
    assert_sanitized(messages + prompts, capsys, caplog)


@pytest.mark.parametrize("answer", ["", " ", "n", "no", "non", "\u5426", "1", "maybe", "yes please"])
def test_decline_or_unknown_answer_stops_without_mutation(isolated_runtime, answer):
    run = prepare()
    before = save(isolated_runtime, legacy_config())
    prompts = []
    messages = []

    def read(prompt):
        prompts.append(prompt)
        return answer

    assert run(school_from(), interactive=True, read=read, say=messages.append) is None
    assert isolated_runtime.CONFIG_PATH.read_bytes() == before
    assert not backup_files(isolated_runtime)
    assert len(prompts) == 1 and "[no]" in prompts[0]
    assert messages


@pytest.mark.parametrize("error", [EOFError, KeyboardInterrupt])
def test_cancelled_input_stops_without_mutation(isolated_runtime, capsys, caplog, error):
    run = prepare()
    before = save(isolated_runtime, legacy_config())
    messages = []

    def interrupted(prompt):
        raise error(FAKE_SECRET)

    assert run(school_from(), interactive=True, read=interrupted, say=messages.append) is None
    assert isolated_runtime.CONFIG_PATH.read_bytes() == before
    assert not backup_files(isolated_runtime)
    assert messages
    assert_sanitized(messages, capsys, caplog)


def test_noninteractive_old_entry_stops_with_interactive_login_guidance(isolated_runtime):
    run = prepare()
    before = save(isolated_runtime, legacy_config())
    messages = []
    assert run(school_from(), interactive=False, read=forbidden, say=messages.append) is None
    assert "telecom-agent login" in "\n".join(messages)
    assert isolated_runtime.CONFIG_PATH.read_bytes() == before
    assert not backup_files(isolated_runtime)


@pytest.mark.parametrize("content", [
    b"", b"null", b"[]", b"\xff", b'{"private":"fake-password-token-AuthState-secret",',
    b'{"schools": []}', b'{"schools": null}', b'{"schools": {"telecom-paris": []}}',
])
def test_invalid_config_is_not_replaced_or_dumped(
    isolated_runtime, capsys, caplog, content,
):
    run = prepare()
    isolated_runtime.CONFIG_PATH.write_bytes(content)
    messages = []
    assert run(school_from(), interactive=True, read=forbidden, say=messages.append) is None
    assert isolated_runtime.CONFIG_PATH.read_bytes() == content
    assert not backup_files(isolated_runtime)
    assert messages
    assert_sanitized(messages, capsys, caplog)


def test_colliding_registry_keys_are_rejected_before_prompt(isolated_runtime):
    run = prepare()
    data = legacy_config()
    data["schools"]["telecom_paris"] = {"enabled": False}
    before = save(isolated_runtime, data)
    assert run(school_from(), interactive=True, read=forbidden, say=lambda _: None) is None
    assert isolated_runtime.CONFIG_PATH.read_bytes() == before
    assert not backup_files(isolated_runtime)


@pytest.mark.parametrize("change", ["missing", "empty", "disabled", "configuration_only", "custom", "synapses", "priority"])
def test_stale_school_is_rejected_before_prompt(isolated_runtime, change):
    run = prepare()
    data = legacy_config()
    entry = data["schools"]["telecom-paris"]
    if change == "missing":
        data.pop("schools")
    elif change == "empty":
        data["schools"] = {}
    elif change == "disabled":
        entry["enabled"] = False
    elif change == "configuration_only":
        entry["configuration_only"] = True
    elif change == "custom":
        entry["moodle"]["saml_idp"] = "custom-idp"
    elif change == "synapses":
        entry["synapses"] = None
    else:
        entry["priority"] = 4
    before = save(isolated_runtime, data)
    assert run(school_from(), interactive=True, read=forbidden, say=lambda _: None) is None
    assert isolated_runtime.CONFIG_PATH.read_bytes() == before
    assert not backup_files(isolated_runtime)


@pytest.mark.parametrize("change", ["invalid", "registry", "custom_field", "unrelated", "disabled"])
def test_config_changed_during_confirmation_is_rejected_even_with_same_mtime(
    isolated_runtime, capsys, caplog, change,
):
    from telecom_agent.config import ConfigStore

    run = prepare()
    data = legacy_config()
    save(isolated_runtime, data)
    ConfigStore().raw()
    previous = isolated_runtime.CONFIG_PATH.stat()
    changed = []
    messages = []

    def read(prompt):
        if change == "invalid":
            content = ('{"private":"' + FAKE_SECRET).encode()
        else:
            after = deepcopy(data)
            if change == "registry":
                after["schools"]["another-school"] = {"enabled": False}
            elif change == "custom_field":
                after["schools"]["telecom-paris"]["custom"]["keep"] = False
            elif change == "disabled":
                after["schools"]["telecom-paris"]["enabled"] = False
            else:
                after["unrelated"] = {"external_change": FAKE_SECRET}
            content = json.dumps(after).encode()
        isolated_runtime.CONFIG_PATH.write_bytes(content)
        os.utime(isolated_runtime.CONFIG_PATH, (previous.st_atime, previous.st_mtime))
        changed.append(content)
        return "yes"

    assert run(school_from(), interactive=True, read=read, say=messages.append) is None
    assert isolated_runtime.CONFIG_PATH.read_bytes() == changed[0]
    assert not backup_files(isolated_runtime)
    assert_sanitized(messages, capsys, caplog)


@pytest.mark.parametrize("failure", ["create", "flush", "update"])
def test_backup_or_write_failure_stops_with_sanitized_error(
    isolated_runtime, monkeypatch, capsys, caplog, failure,
):
    from telecom_agent.campus import accounts
    from telecom_agent.config import ConfigStore

    run = prepare()
    before = save(isolated_runtime, legacy_config())

    def fail(*args, **kwargs):
        raise PermissionError(FAKE_SECRET)

    if failure == "create":
        monkeypatch.setattr(accounts.tempfile, "NamedTemporaryFile", fail)
    elif failure == "flush":
        monkeypatch.setattr(accounts.os, "fsync", fail)
    else:
        monkeypatch.setattr(ConfigStore, "update", fail)
    messages = []
    assert run(school_from(), interactive=True, read=lambda _: "yes", say=messages.append) is None
    assert isolated_runtime.CONFIG_PATH.read_bytes() == before
    if failure == "update":
        assert any(path.read_bytes() == before for path in backup_files(isolated_runtime))
    assert messages
    assert_sanitized(messages, capsys, caplog)


def test_repeated_repair_never_overwrites_previous_backup(isolated_runtime):
    run = prepare()
    original = legacy_config()
    first = save(isolated_runtime, original)
    assert run(school_from(), interactive=True, read=lambda _: "yes", say=lambda _: None)
    first_backup, = backup_files(isolated_runtime)
    original["unrelated"] = {"later": 2}
    second = save(isolated_runtime, original)
    assert run(school_from(), interactive=True, read=lambda _: "yes", say=lambda _: None)
    assert first_backup.read_bytes() == first
    assert len(backup_files(isolated_runtime)) == 2
    assert any(path.read_bytes() == second for path in backup_files(isolated_runtime))


@pytest.mark.parametrize("stage,error", [
    ("preflight", EOFError), ("preflight", KeyboardInterrupt),
    ("preflight", RuntimeError), ("prompt", RuntimeError),
    ("backup", RuntimeError), ("update", RuntimeError),
])
def test_boundary_interrupts_and_unexpected_errors_never_escape_with_secrets(
    isolated_runtime, monkeypatch, capsys, caplog, stage, error,
):
    from telecom_agent.campus import accounts
    from telecom_agent.config import ConfigStore

    run = prepare()
    before = save(isolated_runtime, legacy_config())
    messages = []

    def fail(*args, **kwargs):
        raise error(FAKE_SECRET)

    read = lambda _: "yes"
    if stage == "preflight":
        monkeypatch.setattr(accounts, "_read_text", fail)
    elif stage == "prompt":
        read = fail
    elif stage == "backup":
        monkeypatch.setattr(accounts.os, "fsync", fail)
    else:
        monkeypatch.setattr(ConfigStore, "update", fail)
    escaped = None
    try:
        assert run(school_from(), interactive=True, read=read, say=messages.append) is None
    except (EOFError, KeyboardInterrupt, RuntimeError) as caught:
        escaped = type(caught).__name__
    assert escaped is None, f"Repair boundary leaked {escaped}"
    assert isolated_runtime.CONFIG_PATH.read_bytes() == before
    assert messages
    assert_sanitized(messages, capsys, caplog)


def test_config_changed_while_backup_is_written_is_not_overwritten(isolated_runtime, monkeypatch):
    from telecom_agent.campus import accounts

    run = prepare()
    before = save(isolated_runtime, legacy_config())
    changed = deepcopy(legacy_config())
    changed["schools"]["telecom-paris"]["enabled"] = False
    content = json.dumps(changed).encode()
    real_fsync = accounts.os.fsync

    def change_during_backup(fd):
        real_fsync(fd)
        isolated_runtime.CONFIG_PATH.write_bytes(content)

    monkeypatch.setattr(accounts.os, "fsync", change_during_backup)
    assert run(school_from(), interactive=True, read=lambda _: "yes", say=lambda _: None) is None
    assert isolated_runtime.CONFIG_PATH.read_bytes() == content
    assert any(path.read_bytes() == before for path in backup_files(isolated_runtime))


def test_warm_cache_cannot_discard_same_mtime_changes_before_prompt(isolated_runtime):
    from telecom_agent.config import ConfigStore

    run = prepare()
    data = legacy_config()
    save(isolated_runtime, data)
    ConfigStore().raw()
    previous = isolated_runtime.CONFIG_PATH.stat()
    data["unrelated"] = {"external": [7]}
    before = save(isolated_runtime, data)
    os.utime(isolated_runtime.CONFIG_PATH, (previous.st_atime, previous.st_mtime))
    assert run(school_from(), interactive=True, read=lambda _: "yes", say=lambda _: None)
    expected = deepcopy(data)
    expected["schools"]["telecom-paris"]["moodle"]["saml_idp"] = NEW_IDP
    assert json.loads(isolated_runtime.CONFIG_PATH.read_text(encoding="utf-8")) == expected
    assert any(path.read_bytes() == before for path in backup_files(isolated_runtime))


def test_repair_catalogs_have_equivalent_keys_and_placeholders(isolated_runtime):
    root = Path(__file__).resolve().parents[1] / "telecom_agent" / "locales"
    catalogs = [json.loads((root / f"onboarding.{lang}.json").read_text(encoding="utf-8"))
                for lang in ("en", "fr", "zh")]
    expected = {"onboarding.login_repair." + name for name in (
        "prompt", "cancelled", "interactive_required", "invalid", "changed", "failed", "saved",
    )}
    for catalog in catalogs:
        assert expected <= catalog.keys()
    for key in expected:
        fields = [{field for _, field, _, _ in Formatter().parse(catalog[key]) if field}
                  for catalog in catalogs]
        assert fields[0] == fields[1] == fields[2]
