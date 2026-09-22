"""Per-service setup operations are opt-in and scoped to the selected instance."""
from types import SimpleNamespace

import pytest

from telecom_agent import setup_features as features


@pytest.fixture
def context(tmp_path, monkeypatch):
    from telecom_agent import i18n
    i18n.set_language("en")
    item = {"id": "i-test", "name": "Test", "project_root": str(tmp_path / "app"),
            "python_executable": str(tmp_path / "app" / "python.exe"), "data_dir": str(tmp_path / "data"), "web_port": 7862}
    monkeypatch.setattr(features, "_prerequisites", lambda name: True)
    monkeypatch.setattr(features, "_save_instance", lambda row, **kw: {**row, **kw})
    calls = []
    monkeypatch.setattr(features, "_install", lambda **kw: calls.append(kw) or {"services": [{"name": kw["service_names"][0], "success": True}]})
    args = SimpleNamespace(services=["remind-check", "web"], skip_launchd=False, assume_yes=False,
                           remind_interval=60, daily_report_time=(22, 0), write_daemons_only=False)
    monkeypatch.setattr(features, "_status", lambda **kw: {"services": [
        {"name": "remind-check", "installed": False}, {"name": "web", "installed": False}], "complete": True})
    return item, args, calls


def run(context, responses):
    item, args, _ = context
    answers = iter(responses)
    return features.configure_services(item, args, read=lambda prompt: next(answers), say=lambda text: None)


def test_skip_all_does_not_install_anything(context):
    assert run(context, ["n", "n"])
    assert context[2] == []


def test_only_selected_service_installed(context):
    assert run(context, ["y", "n"])
    assert len(context[2]) == 1
    assert context[2][0]["service_names"] == ("remind-check",)
    assert context[2][0]["instance"]["id"] == "i-test"


def test_unknown_checks_do_not_allow_overwriting(context, monkeypatch):
    monkeypatch.setattr(features, "_status", lambda **kw: {"services": [], "complete": False})
    assert run(context, [])
    assert context[2] == []


def test_explicit_legacy_takeover_passes_exact_source(context):
    item, args, calls = context
    old = {"name": "remind-check", "task_name": "TelecomAgent-RemindCheck", "program": "old.exe", "arguments": "-m telecom_agent remind-check", "installed": True}
    item["pending_services"] = [old]
    assert run(context, ["y", "n"])
    assert calls[0]["replace_existing"] == {"remind-check": old}


def test_quit_stops_before_any_changes(context):
    assert not run(context, ["quit"])
    assert context[2] == []


def test_automatic_setup_never_installs_all_managed_services(context):
    context[1].assume_yes = True
    assert run(context, [])
    assert context[2] == []


def test_known_path_mismatch_can_be_repaired(context, monkeypatch):
    monkeypatch.setattr(features, "_status", lambda **kw: {"services": [
        {"name": "remind-check", "installed": True, "enabled": True, "path_matches": False, "error_code": "path_mismatch"},
        {"name": "web", "installed": False}], "complete": True})
    assert run(context, ["y", "n"])
    assert len(context[2]) == 1
    assert context[2][0]["service_names"] == ("remind-check",)


@pytest.mark.parametrize("answer, expected", [("y", 1), ("n", 0), ("", 0)])
def test_console_task_repair_requires_confirmation_and_preserves_timing(context, monkeypatch, answer, expected):
    monkeypatch.setattr(features, "_status", lambda **kw: {"services": [
        {"name": "remind-check", "installed": True, "enabled": True,
         "path_matches": True, "windowless": False, "error_code": None},
        {"name": "web", "installed": False}], "complete": True})
    assert run(context, [answer, "n"])
    assert len(context[2]) == expected
    if expected:
        assert context[2][0]["service_names"] == ("remind-check",)
        assert context[2][0]["preserve_schedule"] is True


def test_partial_takeover_is_saved_before_next_prompt(context, monkeypatch):
    item, _, calls = context
    old = {"name": "remind-check", "task_name": "old", "installed": True}
    item["pending_services"] = [old]
    saved = []
    monkeypatch.setattr(features, "_save_instance", lambda row, **kw: saved.append(kw) or {**row, **kw})
    assert not run(context, ["y", "quit"])
    assert saved == [{"pending_services": [], "takeover_pending": False}]
    assert calls[0]["preserve_schedule"] is True


def test_first_install_checks_features_without_dumping_inventory(context, monkeypatch):
    from telecom_agent import capabilities
    item = {**context[0], "first_install": True}
    checked, output = [], []
    monkeypatch.setattr(capabilities, "capability_status", lambda: checked.append(True) or {})
    features.show_feature_checks(item, say=output.append)
    assert checked == [True]
    assert output == []
