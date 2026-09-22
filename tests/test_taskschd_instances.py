"""Task Scheduler tests use an in-memory scheduler, never Windows services."""

import importlib
import json
import subprocess
import sys
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest


NS = "http://schemas.microsoft.com/windows/2004/02/mit/task"
SID = "S-1-5-21-test-user"


def fake_pythonw(executable):
    path = Path(executable).with_name("pythonw.exe")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch()


def definition(program, arguments, *, cwd="", enabled=True, source=""):
    root = ET.Element("Task", xmlns=NS, version="1.2")
    info = ET.SubElement(root, "RegistrationInfo")
    ET.SubElement(info, "Source").text = source
    principals = ET.SubElement(root, "Principals")
    principal = ET.SubElement(principals, "Principal", id="Author")
    ET.SubElement(principal, "UserId").text = SID
    ET.SubElement(principal, "LogonType").text = "InteractiveToken"
    ET.SubElement(root, "Triggers")
    settings = ET.SubElement(root, "Settings")
    ET.SubElement(settings, "Enabled").text = str(enabled).lower()
    ET.SubElement(settings, "DisallowStartIfOnBatteries").text = "true"
    ET.SubElement(settings, "StopIfGoingOnBatteries").text = "false"
    ET.SubElement(settings, "WakeToRun").text = "false"
    actions = ET.SubElement(root, "Actions", Context="Author")
    action = ET.SubElement(actions, "Exec")
    ET.SubElement(action, "Command").text = program
    ET.SubElement(action, "Arguments").text = arguments
    ET.SubElement(action, "WorkingDirectory").text = cwd
    return ET.tostring(root, encoding="unicode")


@pytest.fixture
def instance(tmp_path):
    fake_pythonw(tmp_path / "Project A" / ".venv" / "python.exe")
    return {
        "id": "campus-a", "name": "Campus A",
        "project_root": str(tmp_path / "Project A"),
        "python_executable": str(tmp_path / "Project A" / ".venv" / "python.exe"),
        "data_dir": str(tmp_path / "Data A"), "web_port": 7861,
    }


@pytest.fixture
def scheduler_os(monkeypatch):
    class FakeScheduler:
        def __init__(self):
            self.tasks = {}
            self.calls = []
            self.errors = []
            self.complete = True
            self.fail_create = 0
            self.running = set()
            self.fail_change = 0
            self.fail_run = 0
            self.start_on_disable = set()

        def run(self, command, **kwargs):
            self.calls.append((command, kwargs))
            if "-Command" in command:
                result = {
                    "tasks": [{"task_name": name, "xml": xml, "state": 4 if name in self.running else 3}
                              for name, xml in self.tasks.items()],
                    "errors": self.errors, "complete": self.complete,
                    "user_sid": SID,
                }
                return subprocess.CompletedProcess(command, 0, json.dumps(result), "")
            assert command[0] == "schtasks", command
            assert kwargs.get("timeout"), "All scheduler processes must be bounded"
            name = command[command.index("/TN") + 1]
            if "/Create" in command:
                if self.fail_create:
                    self.fail_create -= 1
                    return subprocess.CompletedProcess(command, 1, "", "private diagnostic")
                assert "/XML" in command
                path = Path(command[command.index("/XML") + 1])
                self.tasks[name] = path.read_text(encoding="utf-16")
            elif "/Change" in command:
                if self.fail_change:
                    self.fail_change -= 1
                    return subprocess.CompletedProcess(command, 1, "", "private")
                root = ET.fromstring(self.tasks[name])
                root.find(f"{{{NS}}}Settings/{{{NS}}}Enabled").text = (
                    "false" if "/Disable" in command else "true"
                )
                self.tasks[name] = ET.tostring(root, encoding="unicode")
                if "/Disable" in command and name in self.start_on_disable:
                    self.running.add(name)
                    self.start_on_disable.discard(name)
            elif "/End" in command:
                self.running.discard(name)
            elif "/Run" in command:
                if self.fail_run:
                    self.fail_run -= 1
                    return subprocess.CompletedProcess(command, 1, "", "start failed")
                self.running.add(name)
            else:
                pytest.fail(f"Unexpected scheduler mutation: {command}")
            return subprocess.CompletedProcess(command, 0, "", "")

    fake = FakeScheduler()
    monkeypatch.setattr(subprocess, "run", fake.run)
    monkeypatch.setattr(sys, "platform", "win32")
    return fake


def managed_arguments(instance, subcommand="remind-check"):
    return subprocess.list2cmdline([
        "-m", "telecom_agent", "--instance-home", instance["data_dir"],
        "--instance-id", instance["id"], *subcommand.split(),
    ])


@pytest.mark.parametrize("quoted_cwd", [False, True])
def test_quoted_task_paths_are_normalized_before_route_matching(scheduler_os, instance, quoted_cwd):
    from telecom_agent.scheduler import discovery
    cwd = '"' + instance["project_root"] + '"' if quoted_cwd else ""
    scheduler_os.tasks[r"\TelecomAgent-user-campus-a-RemindCheck"] = definition(
        '"' + instance["python_executable"] + '"', managed_arguments(instance), cwd=cwd)
    result = discovery.discover_existing_services(instance=instance)
    item = result["services"][0]
    assert result["complete"] is True
    assert item["program"] == instance["python_executable"]
    assert item["project_root"] == instance["project_root"]
    assert item["path_matches"] is True
    assert item["error_code"] is None


@pytest.mark.parametrize("program", [
    '"C:\\Old Project\\.venv\\Scripts\\pythonw.exe',
    'C:\\Old Project\\.venv\\Scripts\\pythonw.exe"',
    '"C:\\Old Project\\.venv\\Scripts\\pythonw.exe" -m telecom_agent',
    '"C:\\Old"Project\\.venv\\Scripts\\pythonw.exe"',
])
def test_malformed_task_path_quotes_remain_unknown(scheduler_os, program):
    from telecom_agent.scheduler import discovery
    scheduler_os.tasks[r"\TelecomAgent-RemindCheck"] = definition(program, "-m telecom_agent remind-check")
    result = discovery.discover_existing_services()
    assert result["complete"] is False
    assert result["services"][0]["error_code"] == "invalid_definition"
    assert result["services"][0]["project_root"] is None


def test_quoted_legacy_task_can_be_discovered_and_taken_over(scheduler_os, tmp_path, monkeypatch):
    from telecom_agent import bootstrap, instances
    from telecom_agent.scheduler import taskschd
    old_root, new_root = tmp_path / "Old Project", tmp_path / "New Project"
    old_home = tmp_path / "Old Data"
    new_root.mkdir()
    old_home.mkdir()
    registry = tmp_path / "registry.json"
    monkeypatch.chdir(new_root)
    monkeypatch.setenv("TELECOM_AGENT_REGISTRY", str(registry))
    monkeypatch.setenv("TELECOM_AGENT_LEGACY_SJTU_HOME", str(tmp_path / "Legacy Data"))
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path / "User Home"))
    monkeypatch.setattr(instances, "default_home", lambda app="telecom-agent": old_home)
    config = old_home / "config.json"
    original_config = {"language": "zh", "language_selected": True,
                       "schools": [{"id": "telecom-paris", "enabled": False}]}
    config.write_text(json.dumps(original_config), encoding="utf-8")
    old_program = str(old_root / ".venv" / "Scripts" / "pythonw.exe")
    old_task = r"\TelecomAgent-RemindCheck"
    xml = definition('"' + old_program + '"', "-m telecom_agent remind-check")
    scheduler_os.tasks[old_task] = xml
    answers = iter(["1", "2", "y"])
    result = bootstrap.prepare_setup(new_root, registry_file=registry, interactive=True,
        input_fn=lambda _: next(answers), output_fn=lambda _: None)
    assert result["action"] == "takeover"
    instance = result["instance"]
    assert instance["previous_project_root"] == str(old_root)
    assert instance["data_dir"] == str(old_home)
    assert json.loads(config.read_text(encoding="utf-8")) == original_config
    assert scheduler_os.tasks[old_task] == xml
    assert all("-Command" in command for command, _ in scheduler_os.calls)
    source = instance["pending_services"][0]
    fake_pythonw(instance["python_executable"])
    installed = taskschd.install(service_names=("remind-check",), instance=instance,
        replace_existing={"remind-check": source}, preserve_schedule=True)
    service = installed["services"][0]
    assert service["success"] is True
    assert Path(service["backup_path"]).read_text(encoding="utf-16") == xml


def test_discovery_is_stdlib_only_before_runtime_imports():
    script = """
import sys
from telecom_agent.scheduler.discovery import discover_existing_services
assert 'telecom_agent.paths' not in sys.modules
assert 'telecom_agent.config' not in sys.modules
assert 'telecom_agent.scheduler.taskschd' not in sys.modules
"""
    result = subprocess.run([sys.executable, "-I", "-c", script], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def test_discovery_parses_xml_filters_unrelated_and_derives_routes(scheduler_os, instance):
    discovery = importlib.import_module("telecom_agent.scheduler.discovery")
    scheduler_os.tasks[r"\TelecomAgent-user-campus-a-RemindCheck"] = definition(
        instance["python_executable"], managed_arguments(instance), cwd=instance["project_root"],
    )
    scheduler_os.tasks[r"\Unrelated"] = definition("secret.exe", "--password private")
    scheduler_os.tasks[r"\SJTUAgent-RemindCheck"] = definition(
        r"C:\Old Project\.venv\Scripts\pythonw.exe", "-m telecom_agent remind-check",
    )
    result = discovery.discover_existing_services(instance=instance)
    assert result["complete"] is True
    assert len(result["services"]) == 2
    service = next(s for s in result["services"] if s["instance_id"])
    assert service["name"] == "remind-check"
    assert service["data_dir"] == instance["data_dir"]
    assert service["project_root"] == instance["project_root"]
    assert service["path_matches"] is True
    assert service["power"]["disallow_start_if_on_batteries"] is True
    assert service["power"]["stop_if_going_on_batteries"] is False
    assert service["enabled"] is True
    assert all("-Command" in c for c, _ in scheduler_os.calls)


@pytest.mark.parametrize("failure,code", [
    (PermissionError("private"), "permission_denied"),
    (subprocess.TimeoutExpired("powershell", 10), "timeout"),
])
def test_discovery_failures_are_not_empty_success(monkeypatch, failure, code):
    discovery = importlib.import_module("telecom_agent.scheduler.discovery")
    monkeypatch.setattr(sys, "platform", "win32")
    def fail(*args, **kwargs):
        raise failure
    monkeypatch.setattr(subprocess, "run", fail)
    result = discovery.discover_existing_services()
    assert result["complete"] is False
    assert result["errors"][0]["error_code"] == code
    assert "private" not in json.dumps(result)


def test_malformed_own_xml_is_unknown_not_absent(scheduler_os):
    discovery = importlib.import_module("telecom_agent.scheduler.discovery")
    scheduler_os.tasks[r"\TelecomAgent-RemindCheck"] = "not xml"
    result = discovery.discover_existing_services()
    assert result["complete"] is False
    assert result["services"][0]["installed"] is True
    assert result["services"][0]["enabled"] is None
    assert result["services"][0]["error_code"] == "invalid_definition"


def test_new_instance_does_not_modify_legacy_or_other_instances(scheduler_os, instance):
    from telecom_agent.scheduler import taskschd
    old = definition(r"C:\Old\python.exe", "-m telecom_agent remind-check")
    scheduler_os.tasks[r"\TelecomAgent-RemindCheck"] = old
    scheduler_os.tasks[r"\SJTUAgent-TelegramBot"] = old
    result = taskschd.install(service_names=("remind-check",), instance=instance, load=False)
    assert result["services"][0]["success"] is True
    task = result["services"][0]["task_name"]
    assert instance["id"] in task
    assert task != r"\TelecomAgent-RemindCheck"
    assert scheduler_os.tasks[r"\TelecomAgent-RemindCheck"] == old
    assert scheduler_os.tasks[r"\SJTUAgent-TelegramBot"] == old
    root = ET.fromstring(scheduler_os.tasks[task])
    assert root.findtext(f"{{{NS}}}Actions/{{{NS}}}Exec/{{{NS}}}Command") == str(Path(instance["python_executable"]).with_name("pythonw.exe"))
    assert root.findtext(f"{{{NS}}}Actions/{{{NS}}}Exec/{{{NS}}}Arguments") == managed_arguments(instance)
    status = taskschd.status(service_names=("remind-check",), instance=instance)
    assert status["complete"] is True
    assert status["services"][0]["path_matches"] is True


def test_task_names_are_stable_user_scoped_and_instance_scoped(scheduler_os, instance):
    from telecom_agent.scheduler import taskschd
    one = taskschd.install(service_names=("remind-check",), instance=instance, load=False)
    two = taskschd.install(service_names=("remind-check",), instance={**instance, "id": "campus-b"}, load=False)
    assert one["services"][0]["task_name"] != two["services"][0]["task_name"]
    assert "campus-a-RemindCheck" in one["services"][0]["task_name"]
    assert one["services"][0]["task_name"] != r"\TelecomAgent-campus-a-RemindCheck"


def test_status_detects_wrong_interpreter_and_disabled_task(scheduler_os, instance):
    from telecom_agent.scheduler import taskschd
    result = taskschd.install(service_names=("remind-check",), instance=instance, load=False)
    name = result["services"][0]["task_name"]
    scheduler_os.tasks[name] = definition("C:\\Wrong\\python.exe", managed_arguments(instance), enabled=False)
    service = taskschd.status(service_names=("remind-check",), instance=instance)["services"][0]
    assert service["installed"] is True
    assert service["enabled"] is False
    assert service["program"] == "C:\\Wrong\\python.exe"
    assert service["path_matches"] is False
    assert service["error_code"] == "path_mismatch"


def test_permission_uncertainty_blocks_install(scheduler_os, instance):
    from telecom_agent.scheduler import taskschd
    scheduler_os.complete = False
    scheduler_os.errors = [{"error_code": "permission_denied"}]
    status = taskschd.status(service_names=("remind-check",), instance=instance)
    assert status["complete"] is False
    assert status["services"][0]["installed"] is None
    result = taskschd.install(service_names=("remind-check",), instance=instance)
    assert result["services"][0]["success"] is False
    assert not any("/Create" in c for c, _ in scheduler_os.calls)


def test_selected_owned_update_backs_up_and_rolls_back(scheduler_os, instance):
    from telecom_agent.scheduler import taskschd
    first = taskschd.install(service_names=("remind-check",), instance=instance, load=False)
    task = first["services"][0]["task_name"]
    before = scheduler_os.tasks[task]
    scheduler_os.fail_create = 1
    result = taskschd.install(service_names=("remind-check",), instance=instance, load=False)
    item = result["services"][0]
    assert item["success"] is False
    assert item["rollback_success"] is True
    assert Path(item["backup_path"]).read_text(encoding="utf-16") == before
    assert scheduler_os.tasks[task] == before
    assert "private diagnostic" not in json.dumps(result)


def test_same_name_unknown_owner_is_never_replaced(scheduler_os, instance):
    from telecom_agent.scheduler import taskschd
    first = taskschd.install(service_names=("remind-check",), instance=instance, load=False)
    task = first["services"][0]["task_name"]
    scheduler_os.tasks[task] = definition("other.exe", "--private")
    scheduler_os.calls.clear()
    result = taskschd.install(service_names=("remind-check",), instance=instance, load=False)
    assert result["services"][0]["error_code"] == "ownership_unknown"
    assert not any("/Create" in c for c, _ in scheduler_os.calls)


def test_explicit_legacy_adoption_preserves_power_and_disabled_state(scheduler_os, instance):
    discovery = importlib.import_module("telecom_agent.scheduler.discovery")
    from telecom_agent.scheduler import taskschd
    legacy = r"\TelecomAgent-RemindCheck"
    scheduler_os.tasks[legacy] = definition(
        r"C:\Old Project\.venv\Scripts\pythonw.exe", "-m telecom_agent remind-check", enabled=False,
    )
    snapshot = discovery.discover_existing_services()["services"][0]
    result = taskschd.install(
        service_names=("remind-check",), instance=instance, load=True,
        replace_existing={"remind-check": snapshot},
    )
    item = result["services"][0]
    assert item["success"] is True
    assert item["migrated_from"] == legacy
    assert Path(item["backup_path"]).exists()
    assert legacy in scheduler_os.tasks
    status = taskschd.status(service_names=("remind-check",), instance=instance)["services"][0]
    assert status["enabled"] is False
    assert status["power"]["disallow_start_if_on_batteries"] is True
    assert not any("/Run" in c for c, _ in scheduler_os.calls)


def test_changed_legacy_snapshot_blocks_takeover(scheduler_os, instance):
    discovery = importlib.import_module("telecom_agent.scheduler.discovery")
    from telecom_agent.scheduler import taskschd
    task = r"\TelecomAgent-RemindCheck"
    scheduler_os.tasks[task] = definition(r"C:\Old\python.exe", "-m telecom_agent remind-check")
    snapshot = discovery.discover_existing_services()["services"][0]
    scheduler_os.tasks[task] = definition(r"C:\Changed\python.exe", "-m telecom_agent remind-check")
    result = taskschd.install(service_names=("remind-check",), instance=instance,
                             replace_existing={"remind-check": snapshot})
    assert result["services"][0]["error_code"] == "snapshot_changed"
    assert not any("/Create" in c for c, _ in scheduler_os.calls)


def test_web_command_routes_unique_port(scheduler_os, instance):
    from telecom_agent.scheduler import taskschd
    result = taskschd.install(service_names=("web",), instance=instance, load=False)
    item = taskschd.status(service_names=("web",), instance=instance)["services"][0]
    assert "--port 7861" in item["arguments"]
    assert result["services"][0]["success"] is True


def test_empty_selection_means_no_tasks(scheduler_os, instance):
    from telecom_agent.scheduler import taskschd
    assert taskschd.install(service_names=(), instance=instance)["services"] == []
    assert scheduler_os.tasks == {}


def test_written_xml_encoding_matches_actual_bytes(scheduler_os, instance):
    from telecom_agent.scheduler import taskschd
    taskschd.install(service_names=("remind-check",), instance=instance, load=False)
    command = next(c for c, _ in scheduler_os.calls if "/Create" in c)
    data = Path(command[command.index("/XML") + 1]).read_bytes()
    assert ET.fromstring(data).tag == f"{{{NS}}}Task"


@pytest.mark.parametrize("argv", [
    ["-m", "telecom_agent", "--instance-home", "C:\\Data A\\", "--instance-id", "a", "remind-check"],
    ["", "a b", 'a"b', "\\", "a\\ b", "ends\\\\", "--x"],
])
def test_windows_arguments_roundtrip(argv):
    from telecom_agent.scheduler.discovery import split_windows_arguments
    assert split_windows_arguments(subprocess.list2cmdline(argv)) == argv


def test_status_checks_actual_subcommand(scheduler_os, instance):
    from telecom_agent.scheduler import taskschd
    first = taskschd.install(service_names=("remind-check",), instance=instance, load=False)
    name = first["services"][0]["task_name"]
    scheduler_os.tasks[name] = definition(instance["python_executable"], managed_arguments(instance, "email-watcher"), cwd=instance["project_root"])
    item = taskschd.status(service_names=("remind-check",), instance=instance)["services"][0]
    assert item["path_matches"] is False
    assert item["error_code"] == "path_mismatch"


def test_backup_failure_prevents_scheduler_mutation(scheduler_os, instance, monkeypatch):
    from telecom_agent.scheduler import taskschd
    taskschd.install(service_names=("remind-check",), instance=instance, load=False)
    scheduler_os.calls.clear()
    def fail(*args, **kwargs):
        raise PermissionError("private")
    monkeypatch.setattr(taskschd, "_definition_file", fail)
    result = taskschd.install(service_names=("remind-check",), instance=instance, load=False)
    assert result["services"][0]["error_code"] == "backup_failed"
    assert not any("/Create" in c for c, _ in scheduler_os.calls)


def test_migration_failure_restores_selected_source(scheduler_os, instance):
    from telecom_agent.scheduler import taskschd
    legacy = r"\TelecomAgent-RemindCheck"
    original = definition(r"C:\Old\python.exe", "-m telecom_agent remind-check")
    scheduler_os.tasks[legacy] = original
    snapshot = taskschd.discover_existing_services()["services"][0]
    scheduler_os.fail_change = 1
    result = taskschd.install(service_names=("remind-check",), instance=instance,
                             replace_existing={"remind-check": snapshot})
    item = result["services"][0]
    assert item["success"] is False
    assert item["rollback_success"] is True
    assert scheduler_os.tasks[legacy] == original
    assert taskschd.status(service_names=("remind-check",), instance=instance)["services"][0]["enabled"] is False


def test_running_legacy_source_cannot_overlap_new_instance(scheduler_os, instance):
    from telecom_agent.scheduler import taskschd
    legacy = r"\TelecomAgent-TelegramBot"
    scheduler_os.tasks[legacy] = definition(r"C:\Old\python.exe", "-m telecom_agent telegram-bot")
    scheduler_os.running.add(legacy)
    snapshot = taskschd.discover_existing_services()["services"][0]
    result = taskschd.install(service_names=("telegram-bot",), instance=instance,
                             replace_existing={"telegram-bot": snapshot})
    assert result["services"][0]["success"] is True
    assert legacy not in scheduler_os.running
    commands = [c for c, _ in scheduler_os.calls]
    assert next(i for i, c in enumerate(commands) if "/End" in c) < next(i for i, c in enumerate(commands) if "/Run" in c)


def test_permission_errors_retain_affected_task_path(scheduler_os):
    from telecom_agent.scheduler.discovery import discover_existing_services
    scheduler_os.errors = [{"task_name": r"\TelecomAgent-RemindCheck", "error_code": "permission_denied"}]
    scheduler_os.complete = False
    result = discover_existing_services()
    assert result["errors"][0]["task_name"] == r"\TelecomAgent-RemindCheck"


def test_malformed_discovery_envelope_never_claims_empty(monkeypatch):
    from telecom_agent.scheduler.discovery import discover_existing_services
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: subprocess.CompletedProcess(a, 0, '{"tasks":[],"complete":true}', ""))
    assert discover_existing_services()["complete"] is False


def test_legacy_install_still_creates_fixed_name_without_managed_flags(scheduler_os, monkeypatch, tmp_path):
    from telecom_agent.scheduler import taskschd
    monkeypatch.setattr(taskschd, "resolve_instance", lambda value: value)
    monkeypatch.setattr(taskschd, "DATA_DIR", tmp_path)
    fake_pythonw(tmp_path / "python.exe")
    result = taskschd.install(service_names=("remind-check",), python_executable=tmp_path / "python.exe", load=False)
    assert result["services"][0]["task_name"] == r"\TelecomAgent-RemindCheck"
    assert "--instance-home" not in scheduler_os.tasks[r"\TelecomAgent-RemindCheck"]


def test_same_instance_path_takeover_stops_previous_running_process(scheduler_os, instance):
    from telecom_agent.scheduler import taskschd
    first = taskschd.install(service_names=("telegram-bot",), instance=instance, load=False)
    name = first["services"][0]["task_name"]
    scheduler_os.running.add(name)
    moved = {**instance, "project_root": str(Path(instance["project_root"]).parent / "Moved"),
             "python_executable": str(Path(instance["project_root"]).parent / "Moved" / "python.exe")}
    fake_pythonw(moved["python_executable"])
    result = taskschd.install(service_names=("telegram-bot",), instance=moved)
    assert result["services"][0]["success"] is True
    assert any("/End" in c for c, _ in scheduler_os.calls)
    assert taskschd.status(service_names=("telegram-bot",), instance=moved)["services"][0]["path_matches"] is True


def test_adoption_rejects_program_masquerading_as_python(scheduler_os, instance):
    from telecom_agent.scheduler import taskschd
    legacy = r"\TelecomAgent-RemindCheck"
    scheduler_os.tasks[legacy] = definition(r"C:\Unknown\other.exe", "-m telecom_agent remind-check")
    snapshot = taskschd.discover_existing_services()["services"][0]
    result = taskschd.install(service_names=("remind-check",), instance=instance,
                             replace_existing={"remind-check": snapshot})
    assert result["services"][0]["error_code"] == "ownership_unknown"


def test_scan_limit_retains_partial_evidence_and_reports_incomplete(scheduler_os):
    from telecom_agent.scheduler import discovery
    scheduler_os.tasks.update({fr"\TelecomAgent-user-{i}-RemindCheck": definition(
        r"C:\Old\python.exe", "-m telecom_agent remind-check") for i in range(discovery.MAX_SERVICES + 1)})
    result = discovery.discover_existing_services()
    assert result["complete"] is False
    assert len(result["services"]) == discovery.MAX_SERVICES
    assert {"error_code": "scan_limit"} in result["errors"]


def test_multiple_actions_are_unsupported_not_assumed_owned(scheduler_os):
    from telecom_agent.scheduler import discovery
    root = ET.fromstring(definition(r"C:\Old\python.exe", "-m telecom_agent remind-check"))
    ET.SubElement(root.find(f"{{{NS}}}Actions"), f"{{{NS}}}ComHandler")
    scheduler_os.tasks[r"\TelecomAgent-RemindCheck"] = ET.tostring(root, encoding="unicode")
    result = discovery.discover_existing_services()
    assert result["complete"] is False
    assert result["services"][0]["error_code"] == "invalid_definition"


def test_windows_status_exposes_per_service_completeness(scheduler_os, instance):
    from telecom_agent.scheduler import taskschd
    result = taskschd.status(service_names=("remind-check", "not-a-service"), instance=instance)
    states = {item["name"]: item for item in result["services"]}
    assert states["remind-check"]["complete"] is True
    assert states["not-a-service"]["complete"] is False
    assert states["not-a-service"]["error_code"] == "unsupported"
    assert result["complete"] is False


@pytest.mark.parametrize("was_running", [False, True])
def test_migration_start_failure_restores_source_definition_and_running_state(scheduler_os, instance, was_running):
    from telecom_agent.scheduler import taskschd
    legacy = r"\TelecomAgent-TelegramBot"
    original = definition(r"C:\Old\python.exe", "-m telecom_agent telegram-bot")
    scheduler_os.tasks[legacy] = original
    if was_running:
        scheduler_os.running.add(legacy)
    source = taskschd.discover_existing_services()["services"][0]
    scheduler_os.fail_run = 1
    result = taskschd.install(service_names=("telegram-bot",), instance=instance,
                             replace_existing={"telegram-bot": source})
    item = result["services"][0]
    assert item["success"] is False
    assert item["error_code"] == "start_failed"
    assert item["rollback_success"] is True
    assert scheduler_os.tasks[legacy] == original
    assert (legacy in scheduler_os.running) is was_running
    assert taskschd.status(service_names=("telegram-bot",), instance=instance)["services"][0]["enabled"] is False


def test_source_started_since_discovery_is_stopped_before_replacement_runs(scheduler_os, instance):
    from telecom_agent.scheduler import taskschd
    legacy = r"\TelecomAgent-TelegramBot"
    scheduler_os.tasks[legacy] = definition(r"C:\Old\python.exe", "-m telecom_agent telegram-bot")
    source = taskschd.discover_existing_services()["services"][0]
    scheduler_os.start_on_disable.add(legacy)
    result = taskschd.install(service_names=("telegram-bot",), instance=instance,
                             replace_existing={"telegram-bot": source})
    assert result["services"][0]["success"] is True
    assert legacy not in scheduler_os.running
    assert len(scheduler_os.running) == 1


@pytest.mark.parametrize("arguments", ["email-watcher", "web --port invalid", "web --port 7860 --port 7861", "web --other"])
def test_web_adoption_requires_actual_web_and_valid_options(scheduler_os, instance, arguments):
    from telecom_agent.scheduler import taskschd
    legacy = r"\TelecomAgent-Web"
    scheduler_os.tasks[legacy] = definition(r"C:\Old\python.exe", "-m telecom_agent " + arguments)
    source = taskschd.discover_existing_services()["services"][0]
    result = taskschd.install(service_names=("web",), instance=instance, replace_existing={"web": source})
    assert result["services"][0]["error_code"] == "ownership_unknown"
    assert not any("/Create" in c or "/End" in c for c, _ in scheduler_os.calls)


@pytest.mark.parametrize("preserve", [False, True])
@pytest.mark.parametrize("service", ["daily-report", "remind-check"])
def test_reinstall_applies_requested_schedule_unless_preservation_is_explicit(scheduler_os, instance, preserve, service):
    from telecom_agent.scheduler import taskschd
    first = taskschd.install(service_names=(service,), instance=instance, load=False,
                            daily_report_time=(22, 0), remind_interval=60)
    task_name = first["services"][0]["task_name"]
    updated = taskschd.install(service_names=(service,), instance=instance, load=False,
                              daily_report_time=(19, 30), remind_interval=300, preserve_schedule=preserve)
    assert updated["services"][0]["success"] is True
    root = ET.fromstring(scheduler_os.tasks[task_name])
    if service == "daily-report":
        assert root.findtext(f"{{{NS}}}Triggers/{{{NS}}}CalendarTrigger/{{{NS}}}StartBoundary").endswith(
            "22:00:00" if preserve else "19:30:00")
    else:
        assert root.findtext(f"{{{NS}}}Triggers/{{{NS}}}TimeTrigger/{{{NS}}}Repetition/{{{NS}}}Interval") == (
            "PT1M" if preserve else "PT5M")


def test_rollback_refuses_newly_changed_source_ownership(scheduler_os, instance):
    from telecom_agent.scheduler import taskschd
    task_name = r"\TelecomAgent-TelegramBot"
    original = definition(r"C:\Old\python.exe", "-m telecom_agent telegram-bot")
    previous = taskschd.discovery.parse_task(task_name, original)
    scheduler_os.tasks[task_name] = definition(r"C:\Foreign\python.exe", "-m telecom_agent email-watcher")
    backup = taskschd._definition_file(Path(instance["data_dir"]), "telegram-bot", original, backup=True)
    assert taskschd._restore_source(previous, backup, False, instance) is False
    assert not any("/Create" in c for c, _ in scheduler_os.calls)


def test_valid_web_takeover_preserves_source_schedule_when_requested(scheduler_os, instance):
    from telecom_agent.scheduler import taskschd
    task_name = r"\TelecomAgent-Web"
    original = definition(r"C:\Old\python.exe", "-m telecom_agent web --no-browser --port 7999")
    scheduler_os.tasks[task_name] = original
    previous = taskschd.discover_existing_services()["services"][0]
    result = taskschd.install(service_names=("web",), instance=instance, load=False,
                             replace_existing={"web": previous}, preserve_schedule=True)
    item = result["services"][0]
    assert item["success"] is True
    root = ET.fromstring(scheduler_os.tasks[item["task_name"]])
    assert len(root.find(f"{{{NS}}}Triggers")) == 0
    assert "--port 7861" in root.findtext(f"{{{NS}}}Actions/{{{NS}}}Exec/{{{NS}}}Arguments")


@pytest.mark.parametrize("exception_type", [KeyboardInterrupt, SystemExit])
@pytest.mark.parametrize("phase", ["/Create", "/Disable", "/End", "/Enable", "/Run"])
def test_interrupted_migration_rolls_back_and_reraises_original(scheduler_os, instance, monkeypatch, exception_type, phase):
    from telecom_agent.scheduler import taskschd
    legacy = r"\TelecomAgent-TelegramBot"
    original = definition(r"C:\Old\python.exe", "-m telecom_agent telegram-bot")
    scheduler_os.tasks[legacy] = original
    scheduler_os.running.add(legacy)
    source = taskschd.discover_existing_services()["services"][0]
    run = scheduler_os.run
    fired = False
    interrupt = exception_type()
    def interrupted(command, **kwargs):
        nonlocal fired
        result = run(command, **kwargs)
        if phase in command and not fired:
            fired = True
            raise interrupt
        return result
    monkeypatch.setattr(subprocess, "run", interrupted)
    with pytest.raises(exception_type) as caught:
        taskschd.install(service_names=("telegram-bot",), instance=instance,
                         replace_existing={"telegram-bot": source}, preserve_schedule=True)
    assert caught.value is interrupt
    assert scheduler_os.tasks[legacy] == original
    assert legacy in scheduler_os.running
    for name, xml in scheduler_os.tasks.items():
        if name != legacy:
            assert ET.fromstring(xml).findtext(f"{{{NS}}}Settings/{{{NS}}}Enabled") == "false"
            assert name not in scheduler_os.running
    assert caught.value.scheduler_rollback_success is True

    retried = taskschd.install(service_names=("telegram-bot",), instance=instance,
                               replace_existing={"telegram-bot": source}, preserve_schedule=True)
    assert retried["services"][0]["success"] is True
    assert scheduler_os.running == {retried["services"][0]["task_name"]}


def test_interrupted_new_registration_leaves_only_disabled_owned_task(scheduler_os, instance, monkeypatch):
    from telecom_agent.scheduler import taskschd
    run = scheduler_os.run
    fired = False
    def interrupted(command, **kwargs):
        nonlocal fired
        result = run(command, **kwargs)
        if "/Create" in command and not fired:
            fired = True
            raise KeyboardInterrupt
        return result
    monkeypatch.setattr(subprocess, "run", interrupted)
    with pytest.raises(KeyboardInterrupt) as caught:
        taskschd.install(service_names=("telegram-bot",), instance=instance)
    assert caught.value.scheduler_rollback_success is True
    assert all(ET.fromstring(xml).findtext(f"{{{NS}}}Settings/{{{NS}}}Enabled") == "false"
               for xml in scheduler_os.tasks.values())


@pytest.mark.parametrize("was_running", [False, True])
def test_same_id_interrupt_restores_original_runtime_state(scheduler_os, instance, monkeypatch, was_running):
    from telecom_agent.scheduler import taskschd
    first = taskschd.install(service_names=("telegram-bot",), instance=instance, load=was_running)
    task_name = first["services"][0]["task_name"]
    original = scheduler_os.tasks[task_name]
    moved = {**instance, "python_executable": str(Path(instance["project_root"]) / "Moved" / "python.exe")}
    fake_pythonw(moved["python_executable"])
    run = scheduler_os.run
    fired = False
    def interrupted(command, **kwargs):
        nonlocal fired
        result = run(command, **kwargs)
        if "/Run" in command and not fired:
            fired = True
            raise KeyboardInterrupt
        return result
    monkeypatch.setattr(subprocess, "run", interrupted)
    with pytest.raises(KeyboardInterrupt) as caught:
        taskschd.install(service_names=("telegram-bot",), instance=moved)
    assert caught.value.scheduler_rollback_success is True
    assert scheduler_os.tasks[task_name] == original
    assert (task_name in scheduler_os.running) is was_running


def test_interrupt_reports_failed_recovery_without_hiding_original(scheduler_os, instance, monkeypatch):
    from telecom_agent.scheduler import taskschd
    task_name = r"\TelecomAgent-TelegramBot"
    scheduler_os.tasks[task_name] = definition(r"C:\Old\python.exe", "-m telecom_agent telegram-bot")
    source = taskschd.discover_existing_services()["services"][0]
    run = scheduler_os.run
    fired = False
    interruption = KeyboardInterrupt()
    def interrupted(command, **kwargs):
        nonlocal fired
        result = run(command, **kwargs)
        if "/Disable" in command and not fired:
            fired = True
            scheduler_os.complete = False
            scheduler_os.errors = [{"error_code": "permission_denied"}]
            raise interruption
        return result
    monkeypatch.setattr(subprocess, "run", interrupted)
    with pytest.raises(KeyboardInterrupt) as caught:
        taskschd.install(service_names=("telegram-bot",), instance=instance,
                         replace_existing={"telegram-bot": source})
    assert caught.value is interruption
    assert caught.value.scheduler_rollback_success is False
    assert Path(caught.value.scheduler_backup_path).exists()


@pytest.fixture
def failed_takeover(scheduler_os, instance):
    from telecom_agent.scheduler import taskschd
    legacy = r"\TelecomAgent-TelegramBot"
    original = definition(r"C:\Old\python.exe", "-m telecom_agent telegram-bot")
    scheduler_os.tasks[legacy] = original
    scheduler_os.running.add(legacy)
    source = taskschd.discover_existing_services()["services"][0]
    scheduler_os.fail_run = 1
    failed = taskschd.install(service_names=("telegram-bot",), instance=instance,
                              replace_existing={"telegram-bot": source}, preserve_schedule=True)["services"][0]
    assert failed["error_code"] == "start_failed"
    assert failed["rollback_success"] is True
    assert scheduler_os.tasks[legacy] == original
    assert scheduler_os.running == {legacy}
    return source, failed


@pytest.mark.parametrize("fail_again", [False, True])
def test_failed_takeover_retry_resumes_only_the_verified_target(scheduler_os, instance, failed_takeover, fail_again):
    from telecom_agent.scheduler import taskschd
    source, failed = failed_takeover
    if fail_again:
        scheduler_os.fail_run = 1
        again = taskschd.install(service_names=("telegram-bot",), instance=instance,
                                 replace_existing={"telegram-bot": source}, preserve_schedule=True)["services"][0]
        assert again["error_code"] == "start_failed"
        assert again["rollback_success"] is True
        assert scheduler_os.running == {source["task_name"]}
    scheduler_os.calls.clear()
    retried = taskschd.install(service_names=("telegram-bot",), instance=instance,
                               replace_existing={"telegram-bot": source}, preserve_schedule=True)["services"][0]
    assert retried["success"] is True
    assert retried["task_name"] == failed["task_name"]
    assert len(scheduler_os.tasks) == 2
    assert scheduler_os.running == {retried["task_name"]}
    commands = [c for c, _ in scheduler_os.calls if "-Command" not in c]
    assert commands[0][:4] == ["schtasks", "/Create", "/TN", failed["task_name"]]
    assert "/F" in commands[0]
    assert not any("/Delete" in c for c in commands)
    assert taskschd.status(service_names=("telegram-bot",), instance=instance)["services"][0]["path_matches"] is True
