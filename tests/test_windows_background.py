"""Windowless task actions use fake executables and an in-memory scheduler."""

from pathlib import Path
from xml.etree import ElementTree as ET

import pytest

from tests.test_taskschd_instances import (
    NS, SID, definition, instance, managed_arguments, scheduler_os,
)


@pytest.fixture
def pythonw(instance):
    path = Path(instance["python_executable"]).with_name("pythonw.exe")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch()
    return path


@pytest.mark.parametrize("service", ["remind-check", "web", "daily-report"])
def test_managed_tasks_use_windowless_sibling(scheduler_os, instance, pythonw, service):
    from telecom_agent.scheduler import taskschd
    result = taskschd.install(service_names=(service,), instance=instance, load=False)
    assert result["complete"] is True
    task = result["services"][0]["task_name"]
    root = ET.fromstring(scheduler_os.tasks[task])
    assert root.findtext(f"{{{NS}}}Actions/{{{NS}}}Exec/{{{NS}}}Command") == str(pythonw)
    assert Path(instance["python_executable"]).name == "python.exe"
    state = taskschd.status(service_names=(service,), instance=instance)["services"][0]
    assert state["path_matches"] is True
    assert state["windowless"] is True


@pytest.mark.parametrize("program, matches", [
    (r"C:\Campus A\.venv\Scripts\python.exe", True),
    (r"C:\Campus A\.venv\Scripts\pythonw.exe", True),
    (r"c:\CAMPUS A\.venv\Scripts\PYTHONW.EXE", True),
    (r"C:\Campus B\.venv\Scripts\pythonw.exe", False),
    (r"C:\Campus A\.venv\Scripts\pythonw3.exe", False),
    (r"C:\Campus A\.venv\Scripts\other.exe", False),
])
def test_windows_matching_accepts_only_exact_sibling_pair(program, matches):
    from telecom_agent.scheduler.discovery import parse_task
    item = {"id": "campus-a", "project_root": r"C:\Campus A",
            "python_executable": r"C:\Campus A\.venv\Scripts\python.exe",
            "data_dir": r"C:\Data A"}
    task = parse_task(r"\TelecomAgent-RemindCheck",
                      definition(program, managed_arguments(item), cwd=item["project_root"]), item)
    assert task["path_matches"] is matches


@pytest.mark.parametrize("enabled", [True, False])
def test_replacing_console_action_keeps_schedule_and_state(scheduler_os, instance, pythonw, enabled):
    from telecom_agent.scheduler import discovery, taskschd
    name = discovery.scoped_task_name("remind-check", instance, SID)
    old = definition(instance["python_executable"], managed_arguments(instance),
                     cwd=instance["project_root"], enabled=enabled,
                     source=f"TelecomAgent:{discovery.user_scope(SID)}:{instance['id']}")
    root = ET.fromstring(old)
    triggers = root.find(f"{{{NS}}}Triggers")
    trigger = ET.SubElement(triggers, f"{{{NS}}}TimeTrigger")
    ET.SubElement(trigger, f"{{{NS}}}StartBoundary").text = "2026-09-22T09:23:00"
    repetition = ET.SubElement(trigger, f"{{{NS}}}Repetition")
    ET.SubElement(repetition, f"{{{NS}}}Interval").text = "PT7M"
    old = ET.tostring(root, encoding="unicode")
    scheduler_os.tasks[name] = old
    result = taskschd.install(service_names=("remind-check",), instance=instance,
                             preserve_schedule=True)
    assert result["complete"] is True
    assert Path(result["services"][0]["backup_path"]).read_text(encoding="utf-16") == old
    updated = ET.fromstring(scheduler_os.tasks[name])
    assert ET.tostring(updated.find(f"{{{NS}}}Triggers")) == ET.tostring(triggers)
    assert updated.findtext(f"{{{NS}}}Settings/{{{NS}}}Enabled") == str(enabled).lower()
    assert updated.findtext(f"{{{NS}}}Actions/{{{NS}}}Exec/{{{NS}}}Command") == str(pythonw)


def test_missing_pythonw_never_registers_console_fallback(scheduler_os, instance):
    from telecom_agent.scheduler import taskschd
    instance = {**instance, "python_executable": str(Path(instance["project_root"]) / "missing" / "python.exe")}
    with pytest.raises(RuntimeError):
        taskschd.install(service_names=("remind-check",), instance=instance)
    assert scheduler_os.tasks == {}
    assert not any(call[0][0] == "schtasks" for call in scheduler_os.calls)


def test_terminal_output_tolerates_pythonw_missing_stdout(monkeypatch):
    import sys
    from telecom_agent import terminal_ui
    with monkeypatch.context() as patch:
        patch.setattr(sys, "stdout", None)
        terminal_ui.print_json({"success": True})
