"""Backend safety and facade contracts for managed instances."""

import importlib
import subprocess
import sys
import types
from pathlib import Path

import pytest


@pytest.mark.parametrize("backend", ["psmuxd"])
@pytest.mark.parametrize("operation", ["install", "uninstall", "status"])
def test_managed_unsupported_backends_never_touch_global_services(monkeypatch, tmp_path, backend, operation):
    module = importlib.import_module(f"telecom_agent.scheduler.{backend}")
    def fail(*args, **kwargs):
        pytest.fail("Managed unsupported backend must not run a system command")
    monkeypatch.setattr(subprocess, "run", fail)
    monkeypatch.setattr(Path, "mkdir", fail)
    result = getattr(module, operation)(service_names=("remind-check",), instance={"id": "isolated"})
    assert result["error_code"] == "unsupported"
    assert result["complete"] is False
    if operation == "status":
        assert result["services"][0]["installed"] is None
        assert result["services"][0]["enabled"] is None
        assert result["services"][0]["path_matches"] is None


@pytest.mark.parametrize("method", ["install_daemons", "daemon_status", "uninstall_daemons"])
def test_facade_resolves_runtime_instance_lazily(monkeypatch, method):
    from telecom_agent import scheduler
    from telecom_agent.scheduler import taskschd
    instance = {"id": "bound-instance"}
    monkeypatch.setitem(sys.modules, "telecom_agent.instances", types.SimpleNamespace(runtime_instance=lambda: instance))
    monkeypatch.setattr(sys, "platform", "win32")
    operation = {"install_daemons": "install", "daemon_status": "status", "uninstall_daemons": "uninstall"}[method]
    monkeypatch.setattr(taskschd, operation, lambda **kwargs: kwargs)
    result = getattr(scheduler, method)(service_names=("remind-check",))
    assert result["instance"] == instance


@pytest.mark.parametrize("backend", ["launchd", "systemd"])
def test_legacy_subset_install_preserves_unselected_definitions(monkeypatch, tmp_path, backend):
    module = importlib.import_module(f"telecom_agent.scheduler.{backend}")
    monkeypatch.setattr(module, "LOG_DIR", tmp_path / "logs")
    monkeypatch.setattr(module, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(sys, "platform", "darwin" if backend == "launchd" else "linux")
    calls = []
    def run(command, **kwargs):
        calls.append(command)
        return subprocess.CompletedProcess(command, 0, "", "")
    monkeypatch.setattr(subprocess, "run", run)
    if backend == "launchd":
        monkeypatch.setattr(module.os, "getuid", lambda: 1000, raising=False)
        marker = tmp_path / "com.telecom.telegram-bot.plist"
        kwargs = {"output_dir": tmp_path}
    else:
        monkeypatch.setattr(module, "_SYSTEMD_USER_DIR", tmp_path)
        marker = tmp_path / "telecom-agent-telegram-bot.service"
        kwargs = {}
    marker.write_text("unselected definition", encoding="utf-8")
    module.install(service_names=("remind-check",), load=False, **kwargs)
    assert marker.read_text(encoding="utf-8") == "unselected definition"
    assert not any("telegram-bot" in " ".join(c) for c in calls)


@pytest.mark.parametrize("backend", ["launchd", "systemd"])
def test_new_managed_unix_services_have_isolated_names_and_routes(monkeypatch, tmp_path, backend):
    import os
    import plistlib
    module = importlib.import_module(f"telecom_agent.scheduler.{backend}")
    monkeypatch.setattr(os, "getuid", lambda: 1000, raising=False)
    monkeypatch.setattr(sys, "platform", "darwin" if backend == "launchd" else "linux")
    monkeypatch.setattr(subprocess, "run", lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, "", ""))
    monkeypatch.setattr(module, "LOG_DIR", tmp_path / "legacy-logs")
    instance = {"id": "fresh", "name": "Fresh", "data_dir": str(tmp_path / "New Data"),
                "project_root": str(tmp_path / "New Project"),
                "python_executable": str(tmp_path / "New Project" / "python"), "web_port": 7861}
    if backend == "launchd":
        kwargs = {"output_dir": tmp_path}
    else:
        monkeypatch.setattr(module, "_SYSTEMD_USER_DIR", tmp_path)
        kwargs = {}
    result = module.install(service_names=("morning-report",), instance=instance, load=False, **kwargs)
    item = result["services"][0]
    assert item["success"] is True
    if backend == "launchd":
        payload = plistlib.loads(Path(item["plist_path"]).read_bytes())
        assert "fresh" in payload["Label"]
        argv = payload["ProgramArguments"]
        assert argv[-3:] == ["daily-report", "--type", "morning"]
        assert argv[argv.index("--instance-home") + 1] == instance["data_dir"]
        assert payload["WorkingDirectory"] == instance["project_root"]
    else:
        content = Path(item["service_path"]).read_text(encoding="utf-8")
        assert "fresh" in item["unit_name"]
        assert '--instance-home' in content and '--instance-id' in content
        assert '"' + instance["python_executable"].replace('\\', '\\\\') + '"' in content
    again = module.install(service_names=("morning-report",), instance=instance, load=False, **kwargs)
    assert again["services"][0]["error_code"] == "replacement_unsupported"


@pytest.mark.parametrize("platform,relative", [
    ("darwin", "Library/LaunchAgents"), ("linux", ".config/systemd/user"),
])
def test_nonwindows_discovery_checks_known_definition_directories(monkeypatch, tmp_path, platform, relative):
    import plistlib
    from telecom_agent.scheduler.discovery import discover_existing_services
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setattr(sys, "platform", platform)
    folder = tmp_path / relative
    folder.mkdir(parents=True)
    if platform == "darwin":
        (folder / "com.telecom.remind.plist").write_bytes(plistlib.dumps({
            "Label": "com.telecom.remind", "ProgramArguments": ["/old/.venv/bin/python", "-m", "telecom_agent", "remind-check"],
        }))
    else:
        (folder / "telecom-agent-remind-check.service").write_text(
            '[Service]\nExecStart=/old/.venv/bin/python -m telecom_agent remind-check\n', encoding="utf-8")
    result = discover_existing_services()
    assert result["services"][0]["program"] == "/old/.venv/bin/python"
    assert result["services"][0]["name"] == "remind-check"
    assert result["services"][0]["enabled"] is None


@pytest.mark.parametrize("backend", ["launchd", "systemd"])
def test_legacy_existing_selected_definition_is_not_blindly_overwritten(monkeypatch, tmp_path, backend):
    import os
    module = importlib.import_module(f"telecom_agent.scheduler.{backend}")
    monkeypatch.setattr(module, "resolve_instance", lambda value: value)
    monkeypatch.setattr(os, "getuid", lambda: 1000, raising=False)
    monkeypatch.setattr(sys, "platform", "darwin" if backend == "launchd" else "linux")
    monkeypatch.setattr(module, "LOG_DIR", tmp_path / "logs")
    monkeypatch.setattr(subprocess, "run", lambda c, **kw: pytest.fail("No service operation allowed"))
    if backend == "launchd":
        path = tmp_path / "com.telecom.remind.plist"
        kwargs = {"output_dir": tmp_path}
    else:
        path = tmp_path / "telecom-agent-remind-check.service"
        monkeypatch.setattr(module, "_SYSTEMD_USER_DIR", tmp_path)
        kwargs = {}
    path.write_text("unknown owner", encoding="utf-8")
    result = module.install(service_names=("remind-check",), load=False, **kwargs)
    assert path.read_text(encoding="utf-8") == "unknown owner"
    assert result["services"][0]["error_code"] == "replacement_unsupported"


@pytest.mark.parametrize("backend", ["launchd", "systemd", "psmuxd"])
def test_legacy_status_has_unknown_evidence_not_false_readiness(monkeypatch, tmp_path, backend):
    module = importlib.import_module(f"telecom_agent.scheduler.{backend}")
    monkeypatch.setattr(module, "resolve_instance", lambda value: value)
    monkeypatch.setattr(subprocess, "run", lambda c, **kw: subprocess.CompletedProcess(c, 1, "", "private"))
    kwargs = {}
    if backend == "launchd":
        (tmp_path / "com.telecom.remind.plist").write_text("invalid", encoding="utf-8")
        kwargs = {"output_dir": tmp_path}
    elif backend == "systemd":
        (tmp_path / "telecom-agent-remind-check.service").write_text("invalid", encoding="utf-8")
        monkeypatch.setattr(module, "_SYSTEMD_USER_DIR", tmp_path)
    else:
        monkeypatch.setattr(module, "_find_psmux", lambda: "psmux.exe")
    result = module.status(service_names=("remind-check",), **kwargs)
    assert result["complete"] is False
    for key in ("installed", "enabled", "program", "arguments", "path_matches", "error_code"):
        assert key in result["services"][0]


def test_systemd_generated_definition_is_readable_and_status_uses_native_enablement(monkeypatch, tmp_path):
    import os
    from telecom_agent.scheduler import systemd
    from telecom_agent.scheduler.discovery import parse_definition_file
    monkeypatch.setattr(os, "getuid", lambda: 1000, raising=False)
    monkeypatch.setattr(systemd, "_SYSTEMD_USER_DIR", tmp_path)
    instance = {"id": "status", "name": "Status", "data_dir": str(tmp_path / "A % Data"),
                "project_root": str(tmp_path / "A $ Project"),
                "python_executable": str(tmp_path / "A $ Project" / "python"), "web_port": 7861}
    installed = systemd.install(instance=instance, service_names=("remind-check",), load=False)
    item = installed["services"][0]
    parsed = parse_definition_file(Path(item["service_path"]), instance)
    assert parsed["path_matches"] is True
    monkeypatch.setattr(subprocess, "run", lambda c, **kw: subprocess.CompletedProcess(
        c, 0, "LoadState=loaded\nUnitFileState=disabled\nActiveState=inactive\n", ""))
    status = systemd.status(instance=instance, service_names=("remind-check",))
    assert status["complete"] is True
    assert status["services"][0]["enabled"] is False
    assert status["services"][0]["path_matches"] is True


def test_nonwindows_discovery_permission_failure_is_unknown(monkeypatch, tmp_path):
    from telecom_agent.scheduler import discovery
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    def deny(*args):
        raise PermissionError("private")
    monkeypatch.setattr(discovery.os, "scandir", deny)
    result = discovery.discover_existing_services()
    assert result["complete"] is False
    assert result["errors"] == [{"error_code": "permission_denied"}]


def test_legacy_launchd_new_definition_never_boots_out_unknown_loaded_service(monkeypatch, tmp_path):
    import os
    from telecom_agent.scheduler import launchd
    monkeypatch.setattr(launchd, "resolve_instance", lambda value: value)
    monkeypatch.setattr(os, "getuid", lambda: 1000, raising=False)
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(launchd, "LOG_DIR", tmp_path / "logs")
    commands = []
    def run(command, **kwargs):
        commands.append(command)
        return subprocess.CompletedProcess(command, 1, "", "already loaded")
    monkeypatch.setattr(subprocess, "run", run)
    result = launchd.install(service_names=("remind-check",), output_dir=tmp_path, load=True)
    assert not any("bootout" in command for command in commands)
    assert result["services"][0]["success"] is False


def test_systemd_allnames_status_marks_only_unsupported_web_unknown(monkeypatch, tmp_path):
    import os
    from telecom_agent import scheduler
    from telecom_agent.scheduler import systemd
    monkeypatch.setattr(os, "getuid", lambda: 1000, raising=False)
    monkeypatch.setattr(systemd, "_SYSTEMD_USER_DIR", tmp_path)
    instance = {"id": "names", "name": "Names", "data_dir": str(tmp_path / "Data"),
                "project_root": str(tmp_path / "Project"),
                "python_executable": str(tmp_path / "Project" / "python"), "web_port": 7861}
    result = systemd.status(service_names=(*scheduler.available_service_names(), "web"), instance=instance)
    states = {row["name"]: row for row in result["services"]}
    assert states["web"]["error_code"] == "unsupported"
    assert states["web"]["installed"] is None
    assert states["web"]["complete"] is False
    assert states["remind-check"]["complete"] is True
    assert states["remind-check"]["installed"] is False
    assert result["complete"] is False


@pytest.mark.parametrize("backend", ["launchd", "systemd"])
def test_unix_status_rejects_different_service_under_expected_filename(monkeypatch, tmp_path, backend):
    import os
    import plistlib
    module = importlib.import_module(f"telecom_agent.scheduler.{backend}")
    monkeypatch.setattr(os, "getuid", lambda: 1000, raising=False)
    monkeypatch.setattr(subprocess, "run", lambda c, **kw: subprocess.CompletedProcess(
        c, 0, "LoadState=loaded\nUnitFileState=enabled\nActiveState=active\n", ""))
    instance = {"id": "wrong", "name": "Wrong", "data_dir": str(tmp_path / "Data"),
                "project_root": str(tmp_path / "Project"), "python_executable": str(tmp_path / "Project" / "python"), "web_port": 7861}
    if backend == "launchd":
        kwargs = {"output_dir": tmp_path}
    else:
        monkeypatch.setattr(module, "_SYSTEMD_USER_DIR", tmp_path)
        kwargs = {}
    result = module.install(service_names=("remind-check",), instance=instance, load=False, **kwargs)
    item = result["services"][0]
    if backend == "launchd":
        path = Path(item["plist_path"])
        payload = plistlib.loads(path.read_bytes())
        payload["ProgramArguments"][-1] = "email-watcher"
        path.write_bytes(plistlib.dumps(payload))
    else:
        path = Path(item["service_path"])
        path.write_text(path.read_text(encoding="utf-8").replace('"remind-check"', '"email-watcher"'), encoding="utf-8")
    service = module.status(service_names=("remind-check",), instance=instance, **kwargs)["services"][0]
    assert service["name"] == "remind-check"
    assert service["path_matches"] is False
    assert service["error_code"] == "path_mismatch"


def test_launchd_status_checks_managed_web_port(monkeypatch, tmp_path):
    import os
    import plistlib
    from telecom_agent.scheduler import launchd
    monkeypatch.setattr(os, "getuid", lambda: 1000, raising=False)
    instance = {"id": "port", "name": "Port", "data_dir": str(tmp_path / "Data"),
                "project_root": str(tmp_path / "Project"), "python_executable": str(tmp_path / "Project" / "python"), "web_port": 7861}
    result = launchd.install(service_names=("web",), instance=instance, load=False, output_dir=tmp_path)
    path = Path(result["services"][0]["plist_path"])
    payload = plistlib.loads(path.read_bytes())
    payload["ProgramArguments"][-1] = "7999"
    path.write_bytes(plistlib.dumps(payload))
    service = launchd.status(service_names=("web",), instance=instance, output_dir=tmp_path)["services"][0]
    assert service["path_matches"] is False
    assert service["error_code"] == "path_mismatch"
