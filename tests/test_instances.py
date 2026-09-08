"""Instance registry tests never use real runtime or scheduler state."""
import json
from pathlib import Path

import pytest

from telecom_agent import instances


def inventory(root, registry, **kwargs):
    return instances.discover_instances(project_root=root, registry_file=registry,
                                        legacy_homes=[], services={"services": [], "errors": [], "complete": True}, **kwargs)


def test_clean_discovery_is_read_only(tmp_path):
    result = inventory(tmp_path / "app", tmp_path / "registry.json")
    assert result == {"instances": [], "errors": [], "complete": True}
    assert list(tmp_path.iterdir()) == []


def test_corrupt_registry_is_not_first_install(tmp_path):
    path = tmp_path / "registry.json"
    path.write_text("broken", encoding="utf-8")
    result = inventory(tmp_path / "app", path)
    assert not result["complete"]
    assert result["errors"]
    assert path.read_text() == "broken"


def test_legacy_home_detected_without_exposing_credentials(tmp_path):
    home = tmp_path / "legacy"
    home.mkdir()
    (home / "agent_config.json").write_text('{"api_key":"private-secret","model":"example"}')
    result = instances.discover_instances(project_root=tmp_path / "app", registry_file=tmp_path / "reg.json",
        legacy_homes=[home], services={"services": [], "errors": [], "complete": True})
    assert len(result["instances"]) == 1
    assert result["instances"][0]["data_dir"] == str(home.resolve())
    assert "private-secret" not in json.dumps(result)
    assert not (tmp_path / "reg.json").exists()


def test_unknown_scheduler_prevents_quiet_first_run(tmp_path):
    result = instances.discover_instances(project_root=tmp_path / "app", registry_file=tmp_path / "reg.json",
        legacy_homes=[], services={"services": [], "errors": ["permission_denied"], "complete": False})
    assert not result["complete"]


def test_create_isolated_instances_have_separate_data_and_bindings(tmp_path):
    registry = tmp_path / "registry.json"
    first = instances.create_instance(tmp_path / "app a", registry_file=registry, language="zh")
    second = instances.create_instance(tmp_path / "app b", registry_file=registry, language="fr")
    assert first["id"] != second["id"]
    assert first["data_dir"] != second["data_dir"]
    assert first["web_port"] != second["web_port"]
    assert instances.read_binding(tmp_path / "app a")["id"] == first["id"]
    assert instances.read_binding(tmp_path / "app b")["id"] == second["id"]
    assert json.loads((Path(second["data_dir"]) / "config.json").read_text())["language"] == "fr"
    assert not (Path(second["data_dir"]) / "agent_config.json").exists()


def test_takeover_keeps_identity_data_and_old_source(tmp_path):
    registry = tmp_path / "reg.json"
    old = instances.create_instance(tmp_path / "old", registry_file=registry, language="zh")
    home = Path(old["data_dir"])
    secret_file = home / "agent_config.json"
    secret_file.write_text('{"api_key":"keep-this"}')
    (home / "reminders.json").write_text('{"reminders":[{"id":1,"title":"keep"}]}')
    new = instances.create_instance(tmp_path / "new", registry_file=registry, existing=old, language="en")
    assert new["id"] == old["id"]
    assert new["data_dir"] == old["data_dir"]
    assert secret_file.read_text() == '{"api_key":"keep-this"}'
    assert (tmp_path / "old" / instances.BINDING_NAME).exists()
    assert new["previous_project_root"] == old["project_root"]
    assert json.loads((home / "config.json").read_text())["language"] == "zh"


def test_takeover_refuses_corrupt_user_configuration(tmp_path):
    registry = tmp_path / "reg.json"
    old = instances.create_instance(tmp_path / "old", registry_file=registry)
    config = Path(old["data_dir"]) / "config.json"
    config.write_text("broken")
    before = registry.read_text()
    with pytest.raises(instances.InstanceError):
        instances.create_instance(tmp_path / "new", registry_file=registry, existing=old)
    assert registry.read_text() == before
    assert config.read_text() == "broken"
    assert not (tmp_path / "new" / instances.BINDING_NAME).exists()


def test_runtime_context_ignores_binding_for_different_explicit_home(tmp_path, monkeypatch):
    item = instances.create_instance(tmp_path / "app", registry_file=tmp_path / "reg.json")
    monkeypatch.setenv("TELECOM_AGENT_HOME", str(tmp_path / "explicit"))
    monkeypatch.delenv("TELECOM_AGENT_INSTANCE_ID", raising=False)
    assert instances.runtime_instance(project_root=tmp_path / "app") is None
    monkeypatch.setenv("TELECOM_AGENT_HOME", item["data_dir"])
    assert instances.runtime_instance(project_root=tmp_path / "app")["id"] == item["id"]


def test_environment_activation_drops_inherited_credentials(tmp_path, monkeypatch):
    item = instances.create_instance(tmp_path / "app", registry_file=tmp_path / "reg.json")
    monkeypatch.setenv("OPENAI_API_KEY", "inherited-secret")
    monkeypatch.setenv("SCHOOL_TELECOM_PARIS_PASSWORD", "old-password")
    env = dict(OPENAI_API_KEY="inherited-secret", SCHOOL_TELECOM_PARIS_PASSWORD="old-password", PATH="preserved")
    instances.activate_instance(item, environ=env)
    assert "OPENAI_API_KEY" not in env
    assert "SCHOOL_TELECOM_PARIS_PASSWORD" not in env
    assert env["TELECOM_AGENT_HOME"] == item["data_dir"]
    assert env["TELECOM_AGENT_NO_MIGRATION"] == "1"
    assert env["PATH"] == "preserved"


def test_copied_binding_is_not_silently_active(tmp_path):
    item = instances.create_instance(tmp_path / "old", registry_file=tmp_path / "reg.json")
    target = tmp_path / "copy"
    target.mkdir()
    (target / instances.BINDING_NAME).write_text(json.dumps(item))
    assert instances.read_binding(target) is None


def test_old_launch_binding_resolves_new_owner_after_takeover(tmp_path, monkeypatch):
    registry = tmp_path / "reg.json"
    old = instances.create_instance(tmp_path / "old", registry_file=registry)
    new = instances.create_instance(tmp_path / "new", registry_file=registry, existing=old)
    monkeypatch.delenv("TELECOM_AGENT_HOME", raising=False)
    monkeypatch.delenv("TELECOM_AGENT_INSTANCE_ID", raising=False)
    assert instances.runtime_instance(tmp_path / "old")["project_root"] == new["project_root"]


def test_failed_takeover_does_not_change_active_ownership(tmp_path, monkeypatch):
    registry = tmp_path / "reg.json"
    old = instances.create_instance(tmp_path / "old", registry_file=registry)
    manifest = Path(old["data_dir"]) / instances.MANIFEST_NAME
    before = manifest.read_text()
    write = instances._atomic
    def fail_registry(path, value):
        if path == registry:
            raise OSError("simulated full disk")
        write(path, value)
    monkeypatch.setattr(instances, "_atomic", fail_registry)
    with pytest.raises(OSError):
        instances.create_instance(tmp_path / "new", registry_file=registry, existing=old)
    assert manifest.read_text() == before
    assert not (tmp_path / "new" / instances.BINDING_NAME).exists()


def test_orphan_manifest_is_detected_without_a_registry(tmp_path):
    registry = tmp_path / "reg.json"
    old = instances.create_instance(tmp_path / "old", registry_file=registry)
    empty_registry = tmp_path / "another-registry.json"
    result = inventory(tmp_path / "new", empty_registry)
    assert any(row["id"] == old["id"] for row in result["instances"])


def test_interrupted_takeover_restores_active_owner(tmp_path, monkeypatch):
    registry = tmp_path / "reg.json"
    old = instances.create_instance(tmp_path / "old", registry_file=registry)
    manifest = Path(old["data_dir"]) / instances.MANIFEST_NAME
    before = manifest.read_bytes()
    write = instances._atomic
    def interrupt(path, value):
        if path == tmp_path / "new" / instances.BINDING_NAME:
            raise KeyboardInterrupt()
        write(path, value)
    monkeypatch.setattr(instances, "_atomic", interrupt)
    with pytest.raises(KeyboardInterrupt):
        instances.create_instance(tmp_path / "new", registry_file=registry, existing=old)
    assert manifest.read_bytes() == before
    assert instances.read_registry(registry)[0]["project_root"] == old["project_root"]


def test_interrupt_immediately_after_replace_is_rolled_back(tmp_path, monkeypatch):
    path = tmp_path / "state.json"
    path.write_text('{"owner":"old"}')
    original = path.read_bytes()
    write = instances._atomic
    def interrupted(path, data):
        write(path, data)
        raise KeyboardInterrupt()
    monkeypatch.setattr(instances, "_atomic", interrupted)
    with pytest.raises(KeyboardInterrupt):
        instances._transaction([(path, {"owner": "new"})])
    assert path.read_bytes() == original


def test_invalid_registry_shape_is_unknown(tmp_path):
    registry = tmp_path / "reg.json"
    registry.write_text('{"wrong_field": []}')
    assert inventory(tmp_path / "app", registry)["complete"] is False


def test_unreadable_instance_directory_is_unknown(tmp_path, monkeypatch):
    home = tmp_path / "instances"
    home.mkdir()
    original = instances.os.scandir
    def denied(path):
        if Path(path) == home:
            raise PermissionError()
        return original(path)
    monkeypatch.setattr(instances.os, "scandir", denied)
    assert inventory(tmp_path / "app", tmp_path / "reg.json")["complete"] is False


def test_explicit_independent_recovers_without_overwriting_corrupt_registry(tmp_path, monkeypatch):
    registry = tmp_path / "reg.json"
    registry.write_text("broken")
    item = instances.create_instance(tmp_path / "new", registry_file=registry, recover_registry=True)
    assert registry.read_text() == "broken"
    updated = instances.update_instance(item, setup_completed=True)
    assert updated["setup_completed"] is True
    found = inventory(tmp_path / "another", registry)
    assert found["complete"] is False
    assert any(row["id"] == item["id"] for row in found["instances"])


def test_pending_owner_allows_only_exact_old_background_command(tmp_path):
    registry = tmp_path / "reg.json"
    old = instances.create_instance(tmp_path / "old", registry_file=registry)
    argv = ["--instance-home", old["data_dir"], "--instance-id", old["id"], "remind-check"]
    old["services"] = [{"name": "remind-check", "installed": True, "program": old["python_executable"],
                        "project_root": old["project_root"], "argv": ["-m", "telecom_agent", *argv]}]
    new = instances.create_instance(tmp_path / "new", registry_file=registry, existing=old)
    assert instances.execution_allowed(new, tmp_path / "old", argv=argv, executable=old["python_executable"])
    assert not instances.execution_allowed(new, tmp_path / "old", argv=["chat"], executable=old["python_executable"])
    assert not instances.execution_allowed(new, tmp_path / "old", argv=argv, executable=str(tmp_path / "other.exe"))
    new["pending_services"] = []
    assert not instances.execution_allowed(new, tmp_path / "old", argv=argv, executable=old["python_executable"])


def test_pending_source_missing_root_cannot_use_current_directory(tmp_path, monkeypatch):
    old_root = tmp_path / "old"
    old_root.mkdir()
    monkeypatch.chdir(old_root)
    source = {"name": "remind-check", "installed": True, "program": str(old_root / "python.exe"),
              "argv": ["-m", "telecom_agent", "remind-check"]}
    record = {"project_root": str(tmp_path / "new"), "pending_services": [source]}
    assert not instances.execution_allowed(record, old_root, argv=["remind-check"], executable=source["program"])


def test_new_instance_reserves_ports_from_orphan_manifests(tmp_path):
    old = instances.create_instance(tmp_path / "old", registry_file=tmp_path / "old-reg.json")
    new = instances.create_instance(tmp_path / "new", registry_file=tmp_path / "new-reg.json")
    assert new["web_port"] != old["web_port"]


@pytest.mark.parametrize("bad_id", ["../escape", "a b", "x;calc", ""])
def test_invalid_instance_id_rejected(tmp_path, bad_id):
    with pytest.raises(instances.InstanceError):
        instances.validate_record({"id": bad_id, "name": "test", "project_root": str(tmp_path),
                                   "python_executable": str(tmp_path / "python.exe"), "data_dir": str(tmp_path), "web_port": 7860})
