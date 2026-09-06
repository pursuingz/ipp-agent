"""Account storage contracts, with only disposable runtime data and fake secrets."""
from __future__ import annotations

import copy
import importlib
import json
import os
from pathlib import Path
import shutil
import socket
import traceback

import dotenv
import pytest


@pytest.fixture(autouse=True)
def isolated_runtime(tmp_path, monkeypatch):
    # Import paths only after disabling its legacy-copy and dotenv side effects.
    monkeypatch.setattr(os, "environ", os.environ.copy())
    for key in list(os.environ):
        if key.startswith(("SCHOOL_", "EMAIL_")):
            monkeypatch.delenv(key)
    home = tmp_path / "runtime"
    home.mkdir()
    monkeypatch.setenv("TELECOM_AGENT_HOME", str(home))
    monkeypatch.setenv("TELECOM_AGENT_LEGACY_SJTU_HOME", str(tmp_path / "legacy"))
    monkeypatch.setattr(dotenv, "load_dotenv", lambda *args, **kwargs: False)
    with monkeypatch.context() as imports:
        imports.setattr(shutil, "copy2", lambda *args, **kwargs: None)
        from telecom_agent import config, paths

    monkeypatch.setattr(paths, "DATA_DIR", home)
    monkeypatch.setattr(paths, "CONFIG_PATH", home / "config.json")
    monkeypatch.setattr(paths, "ENV_PATH", home / ".env")
    monkeypatch.setattr(paths, "PROJECT_ROOT", tmp_path / "no-project-example")
    monkeypatch.setattr(config.ConfigStore, "_instance", None)

    def forbidden(*args, **kwargs):
        pytest.fail("Account storage must not migrate data or use the network")

    monkeypatch.setattr(paths, "ensure_runtime_layout", forbidden)
    monkeypatch.setattr(socket.socket, "connect", forbidden)
    monkeypatch.setattr(socket.socket, "connect_ex", forbidden)
    return paths


def accounts():
    # Keeping this import inside tests makes the initial missing module a RED failure.
    return importlib.import_module("telecom_agent.campus.accounts")


def write_config(paths, data):
    paths.atomic_write_json(paths.CONFIG_PATH, data)
    from telecom_agent.config import ConfigStore

    ConfigStore().invalidate()


def stored_config(paths):
    return json.loads(paths.CONFIG_PATH.read_text(encoding="utf-8"))


def set_campus_credentials(monkeypatch, school_id="TELECOM_PARIS"):
    monkeypatch.setenv(f"SCHOOL_{school_id}_USERNAME", "test-student")
    monkeypatch.setenv(f"SCHOOL_{school_id}_PASSWORD", "test-password")


def test_packaged_defaults_match_example_and_are_deep_copies(isolated_runtime):
    api = accounts()
    example = Path(__file__).resolve().parents[1] / "config.example.json"
    expected = json.loads(example.read_text(encoding="utf-8"))["schools"]
    first = api.default_schools()
    assert first == expected
    first["telecom-paris"]["moodle"]["base_url"] = "https://changed.invalid"
    first["ensae"]["enabled"] = True
    assert api.default_schools() == expected
    assert not isolated_runtime.CONFIG_PATH.exists()


@pytest.mark.parametrize("initial", [None, {}, {"language": "zh"}, {"canvas_token": "fake-legacy"}])
def test_seed_only_missing_schools_preserving_other_settings(isolated_runtime, initial):
    api = accounts()
    if initial is not None:
        write_config(isolated_runtime, initial)
    assert api.ensure_default_schools() is True
    assert stored_config(isolated_runtime) == {**(initial or {}), "schools": api.default_schools()}
    original = isolated_runtime.CONFIG_PATH.read_bytes()
    assert api.ensure_default_schools() is False
    assert isolated_runtime.CONFIG_PATH.read_bytes() == original


@pytest.mark.parametrize("schools", [{}, [], None, False, "explicit", {"telecom-paris": {"enabled": False}}, {"custom": {"enabled": True, "priority": 42}}])
def test_seed_preserves_every_present_registry_value(isolated_runtime, schools):
    api = accounts()
    original = {"schools": schools, "language": "fr", "other": {"keep": [1, 2]}}
    write_config(isolated_runtime, original)
    before = isolated_runtime.CONFIG_PATH.read_bytes()
    assert api.ensure_default_schools() is False
    assert isolated_runtime.CONFIG_PATH.read_bytes() == before


def test_read_only_apis_do_not_seed_or_load_agent(isolated_runtime, monkeypatch):
    import builtins

    original_import = builtins.__import__

    def guarded_import(name, *args, **kwargs):
        if name == "agent" or name.startswith(("telecom_agent.agent", "playwright", "telecom_agent.campus.auth")):
            pytest.fail("Passive accounts APIs imported the agent or browser stack")
        return original_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", guarded_import)
    api = accounts()
    choices = api.school_choices()
    assert len(choices) == 5
    assert all(not row["enabled"] for row in choices)
    assert api.campus_readiness() == {"schools": [], "ready": False}
    assert api.account_settings("telecom-paris") == dict.fromkeys(
        ["school_username", "school_password", "email_username", "email_password"], ""
    )
    assert not isolated_runtime.CONFIG_PATH.exists()
    assert not isolated_runtime.ENV_PATH.exists()


def test_choices_merge_custom_ids_without_merging_defaults_into_config(isolated_runtime, monkeypatch):
    api = accounts()
    initial = {"schools": {"telecom-paris": {"enabled": False}, "custom-campus": {"name": "Custom Campus", "enabled": True, "moodle": {"base_url": "https://custom.invalid"}}}}
    write_config(isolated_runtime, initial)
    set_campus_credentials(monkeypatch)
    monkeypatch.setenv("SCHOOL_POLYTECHNIQUE_USERNAME", "incomplete")
    monkeypatch.setenv("SCHOOL_CUSTOM_CAMPUS_EMAIL_USERNAME", "custom@example.invalid")
    monkeypatch.setenv("SCHOOL_CUSTOM_CAMPUS_EMAIL_PASSWORD", "fake-mail-secret")
    rows = {row["id"]: row for row in api.school_choices()}
    assert set(rows) == {"telecom-paris", "polytechnique", "ensta-paris", "ensae", "telecom-sudparis", "custom-campus"}
    for row in rows.values():
        assert set(row) == {"id", "name", "supported", "enabled", "account_configured", "email_configured"}
        assert row["name"]
    assert rows["telecom-paris"]["supported"] is True
    assert rows["telecom-paris"]["enabled"] is False
    assert rows["telecom-paris"]["account_configured"] is True
    assert rows["polytechnique"]["account_configured"] is False
    assert rows["custom-campus"] == {"id": "custom-campus", "name": "Custom Campus", "supported": False, "enabled": True, "account_configured": False, "email_configured": True}
    assert stored_config(isolated_runtime) == initial


def test_settings_prefer_persisted_values_including_explicit_empty(isolated_runtime, monkeypatch):
    api = accounts()
    isolated_runtime.ENV_PATH.write_text(
        "export SCHOOL_TELECOM_PARIS_USERNAME='saved-user'\n"
        "SCHOOL_TELECOM_PARIS_PASSWORD='  saved-${NOT_EXPANDED} # password  '\n"
        "EMAIL_USERNAME=''\nEMAIL_PASSWORD\n", encoding="utf-8"
    )
    set_campus_credentials(monkeypatch)
    monkeypatch.setenv("EMAIL_USERNAME", "stale@example.invalid")
    monkeypatch.setenv("EMAIL_PASSWORD", "stale")
    assert api.account_settings("telecom-paris") == {
        "school_username": "saved-user", "school_password": "  saved-${NOT_EXPANDED} # password  ",
        "email_username": "", "email_password": "",
    }
    assert api.school_choices()[0]["account_configured"] is True
    assert api.school_choices()[0]["email_configured"] is False


def test_settings_fall_back_to_environment_only_for_absent_keys(isolated_runtime, monkeypatch):
    api = accounts()
    isolated_runtime.ENV_PATH.write_text("SCHOOL_POLYTECHNIQUE_USERNAME='saved-user'\n", encoding="utf-8")
    set_campus_credentials(monkeypatch, "POLYTECHNIQUE")
    monkeypatch.setenv("SCHOOL_POLYTECHNIQUE_EMAIL_USERNAME", "x@example.invalid")
    monkeypatch.setenv("SCHOOL_POLYTECHNIQUE_EMAIL_PASSWORD", "  fake-mail  ")
    assert api.account_settings("polytechnique") == {
        "school_username": "saved-user", "school_password": "test-password",
        "email_username": "x@example.invalid", "email_password": "  fake-mail  ",
    }


def test_two_schools_keep_separate_campus_and_mailbox_credentials(isolated_runtime):
    api = accounts()
    api.save_account("telecom-paris", school_username="telecom-user", school_password="telecom-pass", email_username="telecom@example.invalid", email_password="telecom-mail", enable=True)
    api.save_account("polytechnique", school_username="x-user", school_password="x-pass", email_username="x@example.invalid", email_password="x-mail", enable=True)
    assert dotenv.dotenv_values(isolated_runtime.ENV_PATH, interpolate=False) == {
        "SCHOOL_TELECOM_PARIS_USERNAME": "telecom-user", "SCHOOL_TELECOM_PARIS_PASSWORD": "telecom-pass",
        "EMAIL_USERNAME": "telecom@example.invalid", "EMAIL_PASSWORD": "telecom-mail",
        "SCHOOL_POLYTECHNIQUE_USERNAME": "x-user", "SCHOOL_POLYTECHNIQUE_PASSWORD": "x-pass",
        "SCHOOL_POLYTECHNIQUE_EMAIL_USERNAME": "x@example.invalid", "SCHOOL_POLYTECHNIQUE_EMAIL_PASSWORD": "x-mail",
    }
    registry = stored_config(isolated_runtime)["schools"]
    assert set(registry) == {"telecom-paris", "polytechnique"}
    assert registry["telecom-paris"]["enabled"] is True
    assert registry["polytechnique"]["enabled"] is False
    assert os.environ["EMAIL_PASSWORD"] == "telecom-mail"


@pytest.mark.parametrize("password", ["  leading and trailing  ", "'double\" # $cash ${NOT_EXPANDED}'", r"two\\slashes\single\'quote", "line1\nline2\r\n\tend", "   ", "caf\u00e9-\u79d8\u5bc6"])
def test_password_round_trip_is_literal_on_disk_and_in_environment(isolated_runtime, monkeypatch, password):
    api = accounts()
    monkeypatch.setenv("NOT_EXPANDED", "must-not-appear")
    api.save_account("telecom-paris", school_password=password, email_password=password)
    values = dotenv.dotenv_values(isolated_runtime.ENV_PATH, interpolate=False)
    assert values["SCHOOL_TELECOM_PARIS_PASSWORD"] == password
    assert values["EMAIL_PASSWORD"] == password
    assert os.environ["SCHOOL_TELECOM_PARIS_PASSWORD"] == password
    assert os.environ["EMAIL_PASSWORD"] == password
    assert api.account_settings("telecom-paris")["school_password"] == password


def test_blank_fields_keep_persisted_secrets_and_unrelated_dotenv_content(isolated_runtime, monkeypatch):
    api = accounts()
    original = "# keep comment\nUNRELATED='literal-${NOT_EXPANDED}'\nSCHOOL_TELECOM_PARIS_USERNAME=old\nSCHOOL_TELECOM_PARIS_PASSWORD='  saved-pass  '\nEMAIL_PASSWORD='saved-mail'\nEMPTY=\nBARE\n"
    isolated_runtime.ENV_PATH.write_text(original, encoding="utf-8")
    set_campus_credentials(monkeypatch)
    api.save_account("telecom-paris", school_username="new")
    values = dotenv.dotenv_values(isolated_runtime.ENV_PATH, interpolate=False)
    assert values["SCHOOL_TELECOM_PARIS_USERNAME"] == "new"
    assert values["SCHOOL_TELECOM_PARIS_PASSWORD"] == "  saved-pass  "
    assert values["EMAIL_PASSWORD"] == "saved-mail"
    assert values["UNRELATED"] == "literal-${NOT_EXPANDED}"
    text = isolated_runtime.ENV_PATH.read_text(encoding="utf-8")
    assert "# keep comment\nUNRELATED='literal-${NOT_EXPANDED}'\n" in text
    assert "EMPTY=\nBARE\n" in text


def test_replacing_duplicate_and_multiline_keys_preserves_other_values(isolated_runtime):
    api = accounts()
    isolated_runtime.ENV_PATH.write_text("export EMAIL_PASSWORD='first\nsecond'\nUNRELATED=keep\nEMAIL_PASSWORD=duplicate", encoding="utf-8")
    api.save_account("telecom-paris", email_password="new-'secret'")
    assert dotenv.dotenv_values(isolated_runtime.ENV_PATH, interpolate=False) == {"EMAIL_PASSWORD": "new-'secret'", "UNRELATED": "keep"}


@pytest.mark.parametrize("initial", [None, {"schools": {}}, {"schools": {"telecom-paris": {"enabled": False}}}])
def test_primary_mailbox_only_save_does_not_add_or_enable_school(isolated_runtime, initial):
    api = accounts()
    if initial is not None:
        write_config(isolated_runtime, initial)
    api.save_account("telecom-paris", email_username="mail@example.invalid", email_password="fake-mail")
    if initial is None:
        assert not isolated_runtime.CONFIG_PATH.exists()
    else:
        assert stored_config(isolated_runtime) == initial
    assert api.account_settings("telecom-paris")["email_password"] == "fake-mail"


def test_all_blank_save_is_noop(isolated_runtime):
    api = accounts()
    api.save_account("telecom-paris")
    assert not isolated_runtime.CONFIG_PATH.exists()
    assert not isolated_runtime.ENV_PATH.exists()


def test_existing_registry_endpoints_and_disabled_state_are_preserved(isolated_runtime):
    api = accounts()
    initial = {"language": "zh", "unrelated": [1, 2], "schools": {
        "telecom-paris": {"enabled": False, "priority": 77, "sso": "custom", "moodle": {"base_url": "https://custom.invalid", "extra": 1}},
        "my-campus": {"enabled": True, "priority": 4, "custom": {"keep": "yes"}},
    }}
    write_config(isolated_runtime, initial)
    api.save_account("telecom-paris", school_password="new-secret")
    api.save_account("my-campus", school_username="custom-user", school_password="custom-secret", enable=True)
    expected = copy.deepcopy(initial)
    expected["schools"]["my-campus"]["configuration_only"] = True
    assert stored_config(isolated_runtime) == expected
    assert os.environ["SCHOOL_MY_CAMPUS_PASSWORD"] == "custom-secret"
    api.save_account("telecom-paris", enable=True)
    expected["schools"]["telecom-paris"]["enabled"] = True
    assert stored_config(isolated_runtime) == expected


def test_new_supported_school_is_disabled_without_explicit_enable(isolated_runtime):
    api = accounts()
    api.save_account("telecom-paris", school_username="test-user")
    assert stored_config(isolated_runtime)["schools"]["telecom-paris"]["enabled"] is False


@pytest.mark.parametrize("bad_id", ["not-a-school", "", "../telecom-paris", "telecom-paris\nEMAIL_PASSWORD", "TELECOM-PARIS"])
def test_unknown_ids_rejected_before_any_write(isolated_runtime, bad_id):
    api = accounts()
    before = os.environ.copy()
    with pytest.raises(ValueError):
        api.save_account(bad_id, school_password="must-never-be-written", enable=True)
    with pytest.raises(ValueError):
        api.account_settings(bad_id)
    assert os.environ == before
    assert not isolated_runtime.CONFIG_PATH.exists()
    assert not isolated_runtime.ENV_PATH.exists()


@pytest.mark.parametrize("initial", [{"schools": []}, {"schools": "explicit"}, {"schools": None}])
def test_invalid_registry_not_overwritten_by_school_save(isolated_runtime, initial):
    api = accounts()
    write_config(isolated_runtime, initial)
    with pytest.raises(ValueError):
        api.save_account("telecom-paris", school_username="test-user", enable=True)
    assert stored_config(isolated_runtime) == initial
    assert not isolated_runtime.ENV_PATH.exists()


@pytest.mark.parametrize("failure", [OSError, KeyboardInterrupt])
def test_env_replace_failure_keeps_complete_file_registry_and_environment(isolated_runtime, monkeypatch, failure):
    api = accounts()
    initial = {"schools": {"telecom-paris": {"enabled": False}}, "language": "fr"}
    write_config(isolated_runtime, initial)
    isolated_runtime.ENV_PATH.write_text("EMAIL_PASSWORD='old-mail'\nUNRELATED='keep'\n", encoding="utf-8")
    before = isolated_runtime.ENV_PATH.read_bytes()
    set_campus_credentials(monkeypatch)
    env_before = os.environ.copy()
    real_replace = os.replace

    def fail_env_replace(source, target):
        if Path(target) == isolated_runtime.ENV_PATH:
            raise failure("injected new-secret old-mail")
        return real_replace(source, target)

    monkeypatch.setattr(os, "replace", fail_env_replace)
    with pytest.raises(failure) as caught:
        api.save_account("telecom-paris", school_password="new-secret", enable=True)
    assert isolated_runtime.ENV_PATH.read_bytes() == before
    assert stored_config(isolated_runtime) == initial
    assert os.environ == env_before
    if failure is OSError:
        rendered = "".join(traceback.format_exception(caught.value))
        assert "injected new-secret old-mail" not in rendered


def test_config_write_failure_preserves_credentials_and_cache(isolated_runtime, monkeypatch):
    api = accounts()
    initial = {"schools": {"telecom-paris": {"enabled": False}}, "language": "zh"}
    write_config(isolated_runtime, initial)
    isolated_runtime.ENV_PATH.write_text("SCHOOL_TELECOM_PARIS_PASSWORD='old-secret'\n", encoding="utf-8")
    before = isolated_runtime.ENV_PATH.read_bytes()
    set_campus_credentials(monkeypatch)
    env_before = os.environ.copy()

    def fail_write(*args, **kwargs):
        raise OSError("injected new-secret old-secret")

    monkeypatch.setattr(isolated_runtime, "atomic_write_json", fail_write)
    with pytest.raises(OSError) as caught:
        api.save_account("telecom-paris", school_password="new-secret", enable=True)
    assert isolated_runtime.ENV_PATH.read_bytes() == before
    assert stored_config(isolated_runtime) == initial
    from telecom_agent.config import ConfigStore

    assert ConfigStore().raw() == initial
    assert os.environ == env_before
    assert "injected new-secret old-secret" not in "".join(traceback.format_exception(caught.value))


def test_environment_changes_only_after_complete_env_replacement(isolated_runtime, monkeypatch):
    api = accounts()
    set_campus_credentials(monkeypatch)
    real_replace = os.replace
    observed = []

    def check_replace(source, target):
        if Path(target) == isolated_runtime.ENV_PATH:
            assert os.environ["SCHOOL_TELECOM_PARIS_PASSWORD"] == "test-password"
            staged = dotenv.dotenv_values(source, interpolate=False)
            assert staged["SCHOOL_TELECOM_PARIS_PASSWORD"] == "new-secret"
            assert staged["EMAIL_PASSWORD"] == "new-mail"
            observed.append(True)
        return real_replace(source, target)

    monkeypatch.setattr(os, "replace", check_replace)
    api.save_account("telecom-paris", school_password="new-secret", email_password="new-mail")
    assert observed
    assert os.environ["SCHOOL_TELECOM_PARIS_PASSWORD"] == "new-secret"


def test_failed_first_save_undoes_implicit_configstore_env_loading(isolated_runtime, monkeypatch):
    from dotenv.main import load_dotenv

    api = accounts()
    monkeypatch.setattr(dotenv, "load_dotenv", load_dotenv)

    def fail_write(*args, **kwargs):
        raise OSError("injected test failure")

    monkeypatch.setattr(isolated_runtime, "atomic_write_json", fail_write)
    before = os.environ.copy()
    with pytest.raises(OSError):
        api.save_account("telecom-paris", school_password="new-secret", enable=True)
    assert os.environ == before
    assert not isolated_runtime.ENV_PATH.exists()
    assert not isolated_runtime.CONFIG_PATH.exists()


def test_staging_failure_preserves_existing_credentials(isolated_runtime, monkeypatch):
    api = accounts()
    isolated_runtime.ENV_PATH.write_text("EMAIL_PASSWORD='original'\n", encoding="utf-8")
    before = isolated_runtime.ENV_PATH.read_bytes()

    def fail_sync(*args, **kwargs):
        raise OSError("injected original new-secret")

    monkeypatch.setattr(os, "fsync", fail_sync)
    with pytest.raises(OSError) as caught:
        api.save_account("telecom-paris", email_password="new-secret")
    assert isolated_runtime.ENV_PATH.read_bytes() == before
    assert "EMAIL_PASSWORD" not in os.environ
    assert not isolated_runtime.CONFIG_PATH.exists()
    assert "injected original new-secret" not in "".join(traceback.format_exception(caught.value))


def test_malformed_dotenv_is_not_rewritten_or_logged(isolated_runtime, caplog):
    api = accounts()
    original = "EMAIL_PASSWORD='unfinished-fake-secret\n"
    isolated_runtime.ENV_PATH.write_text(original, encoding="utf-8")
    with pytest.raises(OSError) as caught:
        api.save_account("telecom-paris", email_password="new-secret")
    assert isolated_runtime.ENV_PATH.read_text(encoding="utf-8") == original
    assert not isolated_runtime.CONFIG_PATH.exists()
    assert "unfinished-fake-secret" not in str(caught.value) + caplog.text


def test_env_read_failure_cannot_replace_unreadable_secrets(isolated_runtime, monkeypatch):
    api = accounts()
    isolated_runtime.ENV_PATH.write_text("EMAIL_PASSWORD=original\n", encoding="utf-8")
    original_open = Path.open

    def fail_env_read(path, *args, **kwargs):
        if path == isolated_runtime.ENV_PATH:
            raise OSError("injected original new-secret")
        return original_open(path, *args, **kwargs)

    with monkeypatch.context() as failure:
        failure.setattr(Path, "open", fail_env_read)
        with pytest.raises(OSError) as caught:
            api.save_account("telecom-paris", email_password="new-secret")
    assert isolated_runtime.ENV_PATH.read_text(encoding="utf-8") == "EMAIL_PASSWORD=original\n"
    assert "EMAIL_PASSWORD" not in os.environ
    assert "injected original new-secret" not in "".join(traceback.format_exception(caught.value))


@pytest.mark.parametrize("failure", [OSError, KeyboardInterrupt])
def test_failed_rollback_keeps_a_complete_recovery_copy(isolated_runtime, monkeypatch, failure):
    api = accounts()
    isolated_runtime.ENV_PATH.write_text("EMAIL_PASSWORD=original\n", encoding="utf-8")
    initial = isolated_runtime.ENV_PATH.read_bytes()
    before = os.environ.copy()
    real_replace = os.replace
    env_replacements = 0

    def fail_rollback(source, target):
        nonlocal env_replacements
        if Path(target) == isolated_runtime.ENV_PATH:
            env_replacements += 1
            if env_replacements == 1:
                real_replace(source, target)
                raise OSError("injected post-replacement interruption")
            if env_replacements == 2:
                raise failure("injected original new-secret")
        return real_replace(source, target)

    monkeypatch.setattr(os, "replace", fail_rollback)
    with pytest.raises((OSError, KeyboardInterrupt)) as caught:
        api.save_account("telecom-paris", email_password="new-secret", enable=True)
    assert any(path.read_bytes() == initial for path in isolated_runtime.DATA_DIR.glob(".env.*.tmp"))
    assert os.environ == before
    assert isinstance(caught.value, OSError)
    assert "recovery" in str(caught.value)
    assert "injected" not in "".join(traceback.format_exception(caught.value))


def test_config_read_errors_are_sanitized_before_saving(isolated_runtime, monkeypatch):
    from telecom_agent.config import ConfigStore

    api = accounts()

    def fail_read(*args, **kwargs):
        raise OSError("injected fake-secret")

    monkeypatch.setattr(ConfigStore, "reload_if_changed", fail_read)
    with pytest.raises(OSError) as caught:
        api.save_account("telecom-paris", school_password="fake-secret")
    assert "injected fake-secret" not in "".join(traceback.format_exception(caught.value))
    assert not isolated_runtime.ENV_PATH.exists()


def test_invalid_secret_value_is_rejected_before_disk_changes(isolated_runtime):
    api = accounts()
    with pytest.raises(ValueError) as caught:
        api.save_account("telecom-paris", school_password="fake-secret\0", enable=True)
    assert not isolated_runtime.ENV_PATH.exists()
    assert not isolated_runtime.CONFIG_PATH.exists()
    assert "fake-secret" not in str(caught.value)


@pytest.mark.parametrize("schools", [None, {}, [], {"telecom-paris": {"enabled": False}}])
def test_readiness_requires_an_enabled_school(isolated_runtime, schools):
    api = accounts()
    write_config(isolated_runtime, {"schools": schools})
    assert api.campus_readiness() == {"schools": [], "ready": False}


def test_readiness_requires_complete_services_and_credentials_but_no_mailbox(isolated_runtime, monkeypatch):
    api = accounts()
    api.ensure_default_schools()
    assert api.campus_readiness() == {"schools": [{"id": "telecom-paris", "supported": True, "services_configured": True, "credentials_configured": False}], "ready": False}
    set_campus_credentials(monkeypatch)
    assert api.campus_readiness() == {"schools": [{"id": "telecom-paris", "supported": True, "services_configured": True, "credentials_configured": True}], "ready": True}
    isolated_runtime.ENV_PATH.write_text("SCHOOL_TELECOM_PARIS_PASSWORD=''\n", encoding="utf-8")
    assert api.campus_readiness()["ready"] is False


@pytest.mark.parametrize("password,configured", [(" \t\r\n", False), ("  significant-space  ", True)])
def test_whitespace_only_password_is_not_configured_but_is_preserved(isolated_runtime, password, configured):
    api = accounts()
    api.ensure_default_schools()
    api.save_account(
        "telecom-paris", school_username="test-user", school_password=password,
        email_username="mail@example.invalid", email_password=password,
    )
    settings = api.account_settings("telecom-paris")
    assert settings["school_password"] == password
    assert settings["email_password"] == password
    row = api.school_choices()[0]
    assert row["account_configured"] is configured
    assert row["email_configured"] is configured
    assert api.campus_readiness()["ready"] is configured


@pytest.mark.parametrize("service,field", [("moodle", "base_url"), ("moodle", "saml_idp"), ("synapses", "base_url"), ("synapses", "saml_idp"), (None, "sso")])
def test_readiness_missing_required_service_setting(isolated_runtime, monkeypatch, service, field):
    api = accounts()
    schools = api.default_schools()
    target = schools["telecom-paris"][service] if service else schools["telecom-paris"]
    target[field] = ""
    write_config(isolated_runtime, {"schools": schools})
    set_campus_credentials(monkeypatch)
    report = api.campus_readiness()
    assert report["ready"] is False
    assert report["schools"][0]["services_configured"] is False


def test_one_enabled_unsupported_school_blocks_aggregate_readiness(isolated_runtime, monkeypatch):
    api = accounts()
    schools = api.default_schools()
    schools["polytechnique"] = {**copy.deepcopy(schools["telecom-paris"]), "priority": 2}
    write_config(isolated_runtime, {"schools": schools})
    set_campus_credentials(monkeypatch)
    set_campus_credentials(monkeypatch, "POLYTECHNIQUE")
    report = api.campus_readiness()
    assert report == {"schools": [
        {"id": "telecom-paris", "supported": True, "services_configured": True, "credentials_configured": True},
        {"id": "polytechnique", "supported": False, "services_configured": True, "credentials_configured": True},
    ], "ready": False}


def test_reads_refresh_after_external_registry_update(isolated_runtime):
    api = accounts()
    api.ensure_default_schools()
    assert api.school_choices()[0]["enabled"] is True
    initial_stat = isolated_runtime.CONFIG_PATH.stat()
    isolated_runtime.atomic_write_json(isolated_runtime.CONFIG_PATH, {"schools": {}})
    os.utime(isolated_runtime.CONFIG_PATH, (initial_stat.st_atime, initial_stat.st_mtime + 2))
    assert all(not row["enabled"] for row in api.school_choices())
    assert api.campus_readiness() == {"schools": [], "ready": False}


@pytest.mark.parametrize("content", [
    b'{"schools": {"telecom-paris": {"enabled": false}}, "other": "fake-secret"',
    b"", b"null", b"[]", b'"fake-secret"', b"\xff",
])
@pytest.mark.parametrize("operation", ["validate", "seed", "save", "mailbox"])
def test_invalid_config_is_not_treated_as_first_install(
    isolated_runtime, content, operation,
):
    api = accounts()
    isolated_runtime.CONFIG_PATH.write_bytes(content)
    isolated_runtime.ENV_PATH.write_text("EMAIL_PASSWORD=original\n", encoding="utf-8")
    env_before = isolated_runtime.ENV_PATH.read_bytes()
    process_before = os.environ.copy()
    with pytest.raises(OSError) as caught:
        if operation == "validate":
            api.validate_account_config()
        elif operation == "seed":
            api.ensure_default_schools()
        elif operation == "save":
            api.save_account("telecom-paris", school_password="new-secret", enable=True)
        else:
            api.save_account("telecom-paris", email_password="new-secret")
    assert isolated_runtime.CONFIG_PATH.read_bytes() == content
    assert isolated_runtime.ENV_PATH.read_bytes() == env_before
    assert os.environ == process_before
    assert "fake-secret" not in "".join(traceback.format_exception(caught.value))


@pytest.mark.parametrize("school_ids", [
    ("telecom_paris",),
    ("polytechnique-email",),
    ("my-campus", "MY_CAMPUS"),
    ("laboratory", "laboratory-email"),
])
@pytest.mark.parametrize("operation", ["validate", "settings", "choices", "readiness", "save", "seed"])
def test_full_account_key_collisions_fail_before_credential_access(
    isolated_runtime, monkeypatch, school_ids, operation,
):
    api = accounts()
    initial = {"schools": {sid: {"enabled": False} for sid in school_ids}, "language": "fr"}
    write_config(isolated_runtime, initial)
    isolated_runtime.ENV_PATH.write_text("EMAIL_PASSWORD=original\n", encoding="utf-8")
    before_config = isolated_runtime.CONFIG_PATH.read_bytes()
    before_env = isolated_runtime.ENV_PATH.read_bytes()
    before_process = os.environ.copy()
    original_open = Path.open

    def guard_credentials(path, *args, **kwargs):
        if path == isolated_runtime.ENV_PATH:
            pytest.fail("Colliding school IDs reached credential storage")
        return original_open(path, *args, **kwargs)

    with monkeypatch.context() as guard:
        guard.setattr(Path, "open", guard_credentials)
        with pytest.raises(ValueError, match="[Cc]onflict|[Cc]ollision"):
            if operation == "validate":
                api.validate_account_config()
            elif operation == "settings":
                api.account_settings(school_ids[0])
            elif operation == "choices":
                api.school_choices()
            elif operation == "readiness":
                api.campus_readiness()
            elif operation == "save":
                api.save_account("telecom-paris", email_password="new-secret")
            else:
                api.ensure_default_schools()
    assert isolated_runtime.CONFIG_PATH.read_bytes() == before_config
    assert isolated_runtime.ENV_PATH.read_bytes() == before_env
    assert os.environ == before_process


@pytest.mark.parametrize("initial", [
    None, {}, {"language": "fr", "schools": {"telecom-paris": {"enabled": False}}},
])
@pytest.mark.parametrize("interrupt_at", ["atomic_write", "store_update"])
@pytest.mark.parametrize("env_exists", [False, True])
def test_post_json_commit_interruption_restores_both_files_and_cache(
    isolated_runtime, monkeypatch, initial, interrupt_at, env_exists,
):
    from telecom_agent.config import ConfigStore

    api = accounts()
    if initial is not None:
        write_config(isolated_runtime, initial)
    before_config = isolated_runtime.CONFIG_PATH.read_bytes() if initial is not None else None
    if env_exists:
        isolated_runtime.ENV_PATH.write_text("EMAIL_PASSWORD=original\n", encoding="utf-8")
    before_env = isolated_runtime.ENV_PATH.read_bytes() if env_exists else None
    before_process = os.environ.copy()
    if interrupt_at == "atomic_write":
        real_write = isolated_runtime.atomic_write_json

        def interrupt_write(*args, **kwargs):
            real_write(*args, **kwargs)
            raise KeyboardInterrupt("injected fake-secret")

        monkeypatch.setattr(isolated_runtime, "atomic_write_json", interrupt_write)
    else:
        real_update = ConfigStore.update

        def interrupt_update(*args, **kwargs):
            real_update(*args, **kwargs)
            raise KeyboardInterrupt("injected fake-secret")

        monkeypatch.setattr(ConfigStore, "update", interrupt_update)
    with pytest.raises(KeyboardInterrupt) as caught:
        api.save_account("telecom-paris", school_password="new-secret", enable=True)
    if before_config is None:
        assert not isolated_runtime.CONFIG_PATH.exists()
    else:
        assert isolated_runtime.CONFIG_PATH.read_bytes() == before_config
    if before_env is None:
        assert not isolated_runtime.ENV_PATH.exists()
    else:
        assert isolated_runtime.ENV_PATH.read_bytes() == before_env
    assert ConfigStore().raw() == (initial or {})
    assert os.environ == before_process
    assert "injected fake-secret" not in "".join(traceback.format_exception(caught.value))


@pytest.mark.parametrize("initial", [None, {}])
def test_environment_stays_unchanged_until_json_commit(isolated_runtime, monkeypatch, initial):
    from dotenv.main import load_dotenv

    api = accounts()
    if initial is not None:
        write_config(isolated_runtime, initial)
    monkeypatch.setattr(dotenv, "load_dotenv", load_dotenv)
    real_write = isolated_runtime.atomic_write_json
    observed = []

    def inspect_before_write(*args, **kwargs):
        observed.append((
            os.environ.get("SCHOOL_TELECOM_PARIS_PASSWORD"),
            os.environ.get("EMAIL_PASSWORD"),
        ))
        return real_write(*args, **kwargs)

    monkeypatch.setattr(isolated_runtime, "atomic_write_json", inspect_before_write)
    api.save_account(
        "telecom-paris", school_password="new-secret", email_password="new-mail", enable=True,
    )
    assert observed == [(None, None)]
    assert os.environ["SCHOOL_TELECOM_PARIS_PASSWORD"] == "new-secret"
    assert os.environ["EMAIL_PASSWORD"] == "new-mail"


def test_post_env_replace_interruption_restores_both_files(isolated_runtime, monkeypatch):
    api = accounts()
    initial = {"schools": {"telecom-paris": {"enabled": False}}, "language": "fr"}
    write_config(isolated_runtime, initial)
    isolated_runtime.ENV_PATH.write_text("EMAIL_PASSWORD=original\n", encoding="utf-8")
    before_env = isolated_runtime.ENV_PATH.read_bytes()
    before_config = isolated_runtime.CONFIG_PATH.read_bytes()
    before_process = os.environ.copy()
    real_replace = os.replace
    interrupted = False

    def interrupt_env_publish(source, target):
        nonlocal interrupted
        real_replace(source, target)
        if Path(target) == isolated_runtime.ENV_PATH and not interrupted:
            interrupted = True
            raise KeyboardInterrupt("injected fake-secret")

    monkeypatch.setattr(os, "replace", interrupt_env_publish)
    with pytest.raises(KeyboardInterrupt):
        api.save_account("telecom-paris", school_password="new-secret", enable=True)
    assert isolated_runtime.ENV_PATH.read_bytes() == before_env
    assert isolated_runtime.CONFIG_PATH.read_bytes() == before_config
    assert os.environ == before_process


@pytest.mark.parametrize("initial", [None, {}, {"language": "fr", "schools": {}}])
def test_config_validator_is_read_only_and_never_reads_credentials(
    isolated_runtime, monkeypatch, initial,
):
    api = accounts()
    if initial is not None:
        write_config(isolated_runtime, initial)
    before = isolated_runtime.CONFIG_PATH.read_bytes() if initial is not None else None
    original_open = Path.open

    def guard_credentials(path, *args, **kwargs):
        if path == isolated_runtime.ENV_PATH:
            pytest.fail("Config validation must not access credentials")
        return original_open(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", guard_credentials)
    assert api.validate_account_config() is None
    if before is None:
        assert not isolated_runtime.CONFIG_PATH.exists()
    else:
        assert isolated_runtime.CONFIG_PATH.read_bytes() == before
    assert not isolated_runtime.ENV_PATH.exists()


def test_config_validator_rejects_corruption_even_with_a_warm_cache(isolated_runtime):
    from telecom_agent.config import ConfigStore

    api = accounts()
    write_config(isolated_runtime, {"language": "fr"})
    assert ConfigStore().raw() == {"language": "fr"}
    previous = isolated_runtime.CONFIG_PATH.stat()
    damaged = b'{"language":"fr",}'
    isolated_runtime.CONFIG_PATH.write_bytes(damaged)
    os.utime(isolated_runtime.CONFIG_PATH, (previous.st_atime, previous.st_mtime))
    with pytest.raises(OSError):
        api.validate_account_config()
    with pytest.raises(OSError):
        api.ensure_default_schools()
    assert isolated_runtime.CONFIG_PATH.read_bytes() == damaged


@pytest.mark.parametrize("fields", [
    {"school_username": "pending-user", "school_password": "test-password"},
    {"email_username": "pending@example.invalid", "email_password": "test-mail"},
])
@pytest.mark.parametrize("school_id", ["polytechnique", "custom-campus"])
def test_saved_unsupported_school_is_configuration_only_without_losing_raw_settings(
    isolated_runtime, school_id, fields,
):
    api = accounts()
    initial = {"language": "fr", "schools": {
        school_id: {"enabled": True, "priority": 7, "moodle": {"base_url": "https://custom.invalid"}},
        "untouched-campus": {"enabled": True, "custom": {"keep": [1, 2]}},
    }}
    write_config(isolated_runtime, initial)
    api.save_account(school_id, **fields)
    expected = copy.deepcopy(initial)
    expected["schools"][school_id]["configuration_only"] = True
    assert stored_config(isolated_runtime) == expected
    rows = {row["id"]: row for row in api.school_choices()}
    assert rows[school_id]["enabled"] is False
    assert rows["untouched-campus"]["enabled"] is True
    assert [row["id"] for row in api.campus_readiness()["schools"]] == ["untouched-campus"]


@pytest.mark.parametrize("initial", [None, {"language": "fr", "schools": {}}])
def test_unsupported_mailbox_only_adds_just_its_configuration_marker(isolated_runtime, initial):
    api = accounts()
    if initial is not None:
        write_config(isolated_runtime, initial)
    api.save_account("polytechnique", email_password="pending-mail")
    assert stored_config(isolated_runtime) == {
        **(initial or {}), "schools": {"polytechnique": {"configuration_only": True}},
    }
    assert api.school_choices()[1]["enabled"] is False
    assert api.account_settings("polytechnique")["email_password"] == "pending-mail"
    assert not os.environ.get("EMAIL_PASSWORD")


def test_configuration_only_school_does_not_block_primary_readiness(isolated_runtime, monkeypatch):
    api = accounts()
    schools = api.default_schools()
    schools["polytechnique"]["enabled"] = True
    write_config(isolated_runtime, {"schools": schools})
    set_campus_credentials(monkeypatch)
    assert api.campus_readiness()["ready"] is False
    api.save_account("polytechnique", email_password="pending-mail")
    assert api.campus_readiness() == {"schools": [{
        "id": "telecom-paris", "supported": True,
        "services_configured": True, "credentials_configured": True,
    }], "ready": True}
