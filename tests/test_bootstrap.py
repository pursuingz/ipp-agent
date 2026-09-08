"""Exercise setup choices without importing any runtime module."""
import json
import argparse
from pathlib import Path
from types import SimpleNamespace
import sys

from telecom_agent import bootstrap, instances


def choose(tmp_path, monkeypatch, scan, replies):
    outputs = []
    answers = iter(replies)
    monkeypatch.setattr(instances, "discover_instances", lambda **kw: scan)
    result = bootstrap.prepare_setup(tmp_path / "app", registry_file=tmp_path / "reg.json",
        input_fn=lambda prompt: next(answers), output_fn=outputs.append, interactive=True)
    return result, "\n".join(outputs)


def test_clean_first_install_has_no_conflict_report_or_menu(tmp_path, monkeypatch):
    result, output = choose(tmp_path, monkeypatch, {"instances": [], "errors": [], "complete": True}, ["2"])
    assert result["action"] == "new"
    assert "preferred language" in output
    assert "Existing installations" not in output
    assert "Take over" not in output


def test_cancel_before_binding_writes_nothing(tmp_path, monkeypatch):
    old = {"id": "old", "name": "Old", "project_root": str(tmp_path / "old"), "data_dir": str(tmp_path / "data"),
           "python_executable": str(tmp_path / "old" / "python.exe"), "web_port": 7860}
    result, output = choose(tmp_path, monkeypatch, {"instances": [old], "errors": [], "complete": True}, ["2", "4"])
    assert result["action"] == "exit"
    assert not (tmp_path / "reg.json").exists()
    assert not (tmp_path / "app").exists()


def test_reuse_keeps_existing_installation_untouched(tmp_path, monkeypatch):
    old = instances.create_instance(tmp_path / "old", registry_file=tmp_path / "reg.json")
    before = (tmp_path / "reg.json").read_text()
    result, output = choose(tmp_path, monkeypatch, {"instances": [old], "errors": [], "complete": True}, ["2", "1"])
    assert result["action"] == "reuse"
    assert old["project_root"] in output
    assert (tmp_path / "reg.json").read_text() == before
    assert not (tmp_path / "app").exists()


def test_unknown_discovery_cannot_silently_create(tmp_path, monkeypatch):
    result, output = choose(tmp_path, monkeypatch, {"instances": [], "errors": ["permission_denied"], "complete": False}, ["2", "4"])
    assert result["action"] == "exit"
    assert "confirm" in output.lower() or "check" in output.lower()
    assert not (tmp_path / "reg.json").exists()


def test_new_independent_requires_no_legacy_import(tmp_path, monkeypatch):
    old = instances.create_instance(tmp_path / "old", registry_file=tmp_path / "reg.json")
    (Path(old["data_dir"]) / "agent_config.json").write_text('{"api_key":"secret"}')
    result, _ = choose(tmp_path, monkeypatch, {"instances": [old], "errors": [], "complete": True}, ["2", "3", "y"])
    assert result["action"] == "new"
    assert result["instance"]["data_dir"] != old["data_dir"]
    assert not (Path(result["instance"]["data_dir"]) / "agent_config.json").exists()


def test_takeover_requires_confirmation(tmp_path, monkeypatch):
    old = instances.create_instance(tmp_path / "old", registry_file=tmp_path / "reg.json")
    before = (tmp_path / "reg.json").read_text()
    result, _ = choose(tmp_path, monkeypatch, {"instances": [old], "errors": [], "complete": True}, ["2", "2", "n"])
    assert result["action"] == "exit"
    assert (tmp_path / "reg.json").read_text() == before


def test_noninteractive_conflict_requires_explicit_choice(tmp_path, monkeypatch):
    monkeypatch.setattr(instances, "discover_instances", lambda **kw: {"instances": [], "errors": ["unknown"], "complete": False})
    result = bootstrap.prepare_setup(tmp_path / "app", registry_file=tmp_path / "reg.json", interactive=False,
        input_fn=lambda _: (_ for _ in ()).throw(AssertionError("prompted")), output_fn=lambda _: None)
    assert result["action"] == "blocked"


def test_entrypoint_routes_instance_before_loading_cli(tmp_path, monkeypatch):
    item = instances.create_instance(tmp_path / "app", registry_file=tmp_path / "reg.json")
    monkeypatch.setenv("TELECOM_AGENT_HOME", item["data_dir"])
    monkeypatch.setenv("TELECOM_AGENT_INSTANCE_ID", item["id"])
    monkeypatch.setenv("TELECOM_AGENT_NO_MIGRATION", "0")
    monkeypatch.setattr(bootstrap, "__file__", str(tmp_path / "app" / "telecom_agent" / "bootstrap.py"))
    observed = []
    monkeypatch.setitem(sys.modules, "telecom_agent.cli", SimpleNamespace(main=lambda args: observed.append(args) or 0))
    assert bootstrap.main(["--instance-home", item["data_dir"], "--instance-id", item["id"], "remind-check"]) == 0
    assert observed == [["remind-check"]]


def test_partial_instance_selector_does_not_launch_cli(tmp_path, monkeypatch):
    monkeypatch.setitem(sys.modules, "telecom_agent.cli", SimpleNamespace(main=lambda args: (_ for _ in ()).throw(AssertionError("launched"))))
    assert bootstrap.main(["--instance-home", str(tmp_path), "remind-check"]) == 2


def test_installer_preflight_is_before_path_change():
    root = Path(__file__).resolve().parents[1]
    for script in (root / "install" / "install.ps1", root / "install" / "install.sh"):
        text = script.read_text(encoding="utf-8-sig")
        assert "--prepare-install" in text
        assert text.index("--prepare-install") < text.index('log "Installing Telecom Agent"' if script.suffix == ".sh" else 'Write-Log "Installing Telecom Agent"')


def test_packaged_entrypoints_use_pre_runtime_bootstrap():
    root = Path(__file__).resolve().parents[1]
    assert 'telecom_agent.bootstrap:main' in (root / "pyproject.toml").read_text()
    assert 'from telecom_agent.bootstrap import main' in (root / "telecom_agent" / "__main__.py").read_text()


def test_cancelled_setup_cannot_request_path_changes(monkeypatch):
    monkeypatch.setattr(instances, "runtime_instance", lambda: {"default_launch": True, "setup_completed": False})
    monkeypatch.setattr("builtins.input", lambda _: (_ for _ in ()).throw(AssertionError("prompted after cancel")))
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    assert bootstrap.confirm_default_launch() is False


def test_previous_completed_setup_is_not_this_installers_completion(tmp_path, monkeypatch):
    monkeypatch.setenv("TELECOM_AGENT_SETUP_SESSION", "this-run")
    monkeypatch.setattr(instances, "runtime_instance", lambda: {
        "default_launch": True, "setup_completed": True, "setup_session": "previous-run", "data_dir": str(tmp_path)})
    monkeypatch.setattr("builtins.input", lambda _: (_ for _ in ()).throw(AssertionError("stale consent")))
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    assert bootstrap.confirm_default_launch() is False


def test_equals_language_option_enters_setup_without_runtime_imports(monkeypatch):
    monkeypatch.delenv("TELECOM_AGENT_HOME", raising=False)
    monkeypatch.delenv("TELECOM_AGENT_INSTANCE_ID", raising=False)
    monkeypatch.setattr(instances, "runtime_instance", lambda: None)
    calls = []
    monkeypatch.setattr(bootstrap, "prepare_setup", lambda: calls.append("prepare") or {"action": "exit"})
    def build():
        parser = argparse.ArgumentParser()
        parser.add_argument("--lang")
        parser.add_subparsers(dest="command").add_parser("setup")
        return parser
    monkeypatch.setitem(sys.modules, "telecom_agent.cli", SimpleNamespace(build_parser=build))
    assert bootstrap.main(["--lang=fr", "setup"]) == 0
    assert calls == ["prepare"]


def test_setup_help_and_invalid_options_do_not_create_instance(monkeypatch):
    monkeypatch.delenv("TELECOM_AGENT_HOME", raising=False)
    monkeypatch.delenv("TELECOM_AGENT_INSTANCE_ID", raising=False)
    monkeypatch.setattr(instances, "runtime_instance", lambda: None)
    monkeypatch.setattr(bootstrap, "prepare_setup", lambda: (_ for _ in ()).throw(AssertionError("created")))
    def build():
        parser = argparse.ArgumentParser()
        parser.add_subparsers(dest="command").add_parser("setup")
        return parser
    monkeypatch.setitem(sys.modules, "telecom_agent.cli", SimpleNamespace(build_parser=build))
    assert bootstrap.main(["setup", "--help"]) == 0
    assert bootstrap.main(["setup", "--wrong-option"]) == 2


def test_reuse_displays_a_valid_powershell_launch_command(tmp_path, monkeypatch):
    old = instances.create_instance(tmp_path / "old's app", registry_file=tmp_path / "reg.json")
    monkeypatch.setattr(sys, "platform", "win32")
    result, output = choose(tmp_path, monkeypatch, {"instances": [old], "complete": True, "errors": []}, ["2", "1"])
    assert result["action"] == "reuse"
    assert "& '" in output
    assert "old''s app" in output
