"""
telecom_agent/scheduler/taskschd.py — Windows Task Scheduler 实现

使用 schtasks 命令行工具管理后台服务：
  - daily-report   : 每天定时触发（如 22:00）
  - remind-check   : 每分钟循环触发
  - telegram-bot   : 登录时自动启动，保持常驻
"""

from __future__ import annotations

import hashlib
import json
import ntpath
import os
import re
import subprocess
import sys
import uuid
from contextlib import contextmanager
from pathlib import Path
from xml.etree import ElementTree as ET

from telecom_agent.paths import DATA_DIR, LOG_DIR, atomic_write_json
from telecom_agent.i18n import t
from . import discovery
from .managed import command_arguments, resolve_instance, unsupported, validate_instance

# Windows 任务计划程序中的任务名前缀
_TASK_PREFIX = "TelecomAgent"

# Historical names are discoverable, never implicitly removed during install.
_LEGACY_TASK_NAMES = (
    "SJTUAgent-DailyReport", "SJTUAgent-MorningReport", "SJTUAgent-NoonReport",
    "SJTUAgent-HomeworkCheck", "SJTUAgent-RemindCheck", "SJTUAgent-EmailWatcher",
    "SJTUAgent-TelegramBot", "SJTUAgent-WeChatBot", "SJTUAgent-FeishuBot",
    "SJTUAgent-QQBot", "SJTUAgent-Web", "SJTUAgent-CareCheck",
)

_SERVICE_SPECS = {
    "daily-report": {
        "task_name": f"{_TASK_PREFIX}-DailyReport",
        "subcommand": "daily-report",
        "log": "daily_report.task.log",
        "schedule": "daily",    # 每天定时
    },
    "morning-report": {
        "task_name": f"{_TASK_PREFIX}-MorningReport",
        "subcommand": "daily-report --type morning",
        "log": "morning_report.task.log",
        "schedule": "daily",
    },
    "noon-report": {
        "task_name": f"{_TASK_PREFIX}-NoonReport",
        "subcommand": "daily-report --type noon",
        "log": "noon_report.task.log",
        "schedule": "daily",
    },
    "remind-check": {
        "task_name": f"{_TASK_PREFIX}-RemindCheck",
        "subcommand": "remind-check",
        "log": "remind_check.task.log",
        "schedule": "minute",   # 每分钟
    },
    "care-morning": {
        "task_name": f"{_TASK_PREFIX}-CareMorning",
        "subcommand": "care-check",
        "log": "care_check.task.log",
        "schedule": "daily",
        "at": (8, 0),           # 命中脚本内 7:00-9:00 早安关怀窗口
    },
    "care-evening": {
        "task_name": f"{_TASK_PREFIX}-CareEvening",
        "subcommand": "care-check",
        "log": "care_check.task.log",
        "schedule": "daily",
        "at": (22, 0),          # 命中脚本内 21:00-23:00 晚间关怀窗口
    },
    "telegram-bot": {
        "task_name": f"{_TASK_PREFIX}-TelegramBot",
        "subcommand": "telegram-bot",
        "log": "telegram_bot.task.log",
        "schedule": "onlogon",  # 登录时启动
    },
    "wechat-bot": {
        "task_name": f"{_TASK_PREFIX}-WeChatBot",
        "subcommand": "wechat-bot",
        "log": "wechat_bot.task.log",
        "schedule": "onlogon",  # 登录时启动
    },
    "email-watcher": {
        "task_name": f"{_TASK_PREFIX}-EmailWatcher",
        "subcommand": "email-watcher",
        "log": "email_watcher.task.log",
        "schedule": "onlogon",  # 登录时启动，常驻轮询
    },
    "web": {
        "task_name": f"{_TASK_PREFIX}-Web",
        "subcommand": "web --no-browser",
        "log": "web.task.log",
        "schedule": "onlogon",  # 登录时启动
    },
}


def discover_existing_services(*, instance: dict | None = None) -> dict:
    return discovery.discover_existing_services(instance=instance)


def _run(*args: str) -> dict:
    try:
        result = subprocess.run(
            ["schtasks", *args], capture_output=True, text=True,
            timeout=discovery.TIMEOUT, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return {"success": result.returncode == 0,
                "error_code": None if result.returncode == 0 else "scheduler_operation_failed"}
    except (OSError, subprocess.SubprocessError) as exc:
        return {"success": False, "error_code": discovery.error_code(exc)}


def _definition_file(data_dir: Path, name: str, xml: str, *, backup: bool = False) -> Path:
    # Definitions and recovery snapshots are retained under the selected runtime,
    # never the checkout. Unique exclusive files cannot overwrite earlier backups.
    folder = data_dir / "scheduler" / ("backups" if backup else "definitions")
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{name}-{uuid.uuid4().hex}.xml"
    with path.open("x", encoding="utf-16", newline="") as handle:
        handle.write(xml)
        handle.flush()
        os.fsync(handle.fileno())
    return path


def _set(root, path, text):
    node = root
    for part in path.split("/"):
        child = node.find(f"{{{discovery.NS}}}{part}")
        if child is None:
            child = ET.SubElement(node, f"{{{discovery.NS}}}{part}")
        node = child
    node.text = str(text)
    return node


def _xml(name, task_name, instance, program, user_sid, daily_report_time, remind_interval,
         previous=None, migrating=False, preserve_schedule=False):
    spec = _SERVICE_SPECS[name]
    root = ET.fromstring(previous["definition_xml"]) if previous else ET.Element(
        f"{{{discovery.NS}}}Task", version="1.2")
    _set(root, "RegistrationInfo/URI", task_name)
    if instance is not None:
        _set(root, "RegistrationInfo/Source", f"TelecomAgent:{discovery.user_scope(user_sid)}:{instance['id']}")
    if not previous or not preserve_schedule:
        triggers = _set(root, "Triggers", "")
        triggers.clear()
        if spec["schedule"] == "onlogon":
            trigger = ET.SubElement(triggers, f"{{{discovery.NS}}}LogonTrigger")
            _set(trigger, "Enabled", "true")
            _set(trigger, "UserId", user_sid)
        elif spec["schedule"] == "daily":
            hour, minute = spec.get("at", (8, 0) if name == "morning-report" else
                                    (12, 0) if name == "noon-report" else daily_report_time)
            trigger = ET.SubElement(triggers, f"{{{discovery.NS}}}CalendarTrigger")
            _set(trigger, "StartBoundary", f"2020-01-01T{hour:02d}:{minute:02d}:00")
            _set(trigger, "Enabled", "true")
            _set(trigger, "ScheduleByDay/DaysInterval", "1")
        else:
            trigger = ET.SubElement(triggers, f"{{{discovery.NS}}}TimeTrigger")
            _set(trigger, "Repetition/Interval", f"PT{max(1, (remind_interval + 59) // 60)}M")
            _set(trigger, "Repetition/StopAtDurationEnd", "false")
            _set(trigger, "StartBoundary", "2020-01-01T00:00:00")
            _set(trigger, "Enabled", "true")
    if not previous:
        principal = _set(root, "Principals/Principal", "")
        principal.set("id", "Author")
        _set(principal, "UserId", user_sid)
        _set(principal, "LogonType", "InteractiveToken")
        _set(principal, "RunLevel", "LeastPrivilege")
        for tag, value in (
            ("MultipleInstancesPolicy", "IgnoreNew"), ("DisallowStartIfOnBatteries", "false"),
            ("StopIfGoingOnBatteries", "false"), ("StartWhenAvailable", "true"),
            ("Enabled", "true"), ("WakeToRun", "false"),
            ("ExecutionTimeLimit", "PT0S" if spec["schedule"] == "onlogon" else "PT1H"),
        ):
            _set(root, f"Settings/{tag}", value)
    if migrating:
        _set(root, "Settings/Enabled", "false")
    actions = _set(root, "Actions", "")
    if not previous:
        actions.set("Context", "Author")
    _set(root, "Actions/Exec/Command", program)
    _set(root, "Actions/Exec/Arguments", subprocess.list2cmdline(command_arguments(instance, spec["subcommand"])))
    _set(root, "Actions/Exec/WorkingDirectory", instance["project_root"] if instance else DATA_DIR)
    ET.register_namespace("", discovery.NS)
    return ET.tostring(root, encoding="utf-16", xml_declaration=True).decode("utf-16")


def _valid_web_arguments(argv):
    if not argv or argv[0] != "web":
        return False
    seen = set()
    index = 1
    while index < len(argv):
        flag = argv[index]
        if flag not in ("--no-browser", "--port") or flag in seen:
            return False
        seen.add(flag)
        index += 1
        if flag == "--port":
            if index >= len(argv) or not argv[index].isascii() or not argv[index].isdigit():
                return False
            if not 1 <= int(argv[index]) <= 65535:
                return False
            index += 1
    return True


def _owned(item, name, instance, snapshot, *, adopting=False):
    if not item or not item.get("recognized_command") or item.get("name") != name:
        return False
    if item.get("error_code") not in (None, "path_mismatch") or item.get("enabled") is None:
        return False
    if not re.fullmatch(r"pythonw?(?:3(?:\.\d+)?)?(?:\.exe)?", ntpath.basename(item["program"]), re.I):
        return False
    if item.get("running") is None:
        return False
    expected = command_arguments(None, _SERVICE_SPECS[name]["subcommand"])[2:]
    if name == "web" and not _valid_web_arguments(item.get("subcommand")):
        return False
    if name != "web" and item.get("subcommand") != expected:
        return False
    user_id = (item.get("user_id") or "").casefold()
    owners = {(snapshot.get(key) or "").casefold() for key in ("user_sid", "user_name")}
    if not user_id or user_id not in owners or item.get("logon_type") != "InteractiveToken":
        return False
    if instance is None:
        return item.get("instance_id") is None and adopting
    if item.get("instance_id") is None:
        return adopting and item["task_name"] in (
            f"\\{_SERVICE_SPECS[name]['task_name']}",
            f"\\{_SERVICE_SPECS[name]['task_name'].replace('TelecomAgent-', 'SJTUAgent-')}",
        )
    return (item["instance_id"] == instance["id"]
            and discovery.path_key(item.get("data_dir")) == discovery.path_key(instance["data_dir"])
            and item.get("source") == f"TelecomAgent:{discovery.user_scope(snapshot['user_sid'])}:{instance['id']}")


def _same_snapshot(before, now):
    return all(before.get(key) == now.get(key) for key in (
        "task_name", "program", "arguments", "definition_hash", "user_id", "enabled",
    )) and bool(before.get("definition_hash"))


def _same_action(current, expected):
    return all(current.get(key) == expected.get(key) for key in (
        "program", "arguments", "user_id", "source", "working_directory",
    ))


def _retry_receipt_path(instance, task_name):
    # One consumed/rolled-back receipt per scoped target, beside retained XML
    # backups. Receipts contain hashes and a backup basename, never credentials.
    key = hashlib.sha256(task_name.casefold().encode("utf-8")).hexdigest()
    return Path(instance["data_dir"]) / "scheduler" / "backups" / f"{key}.retry.json"


def _retry_target_owned(target, name, instance, snapshot):
    return bool(instance and target and snapshot["complete"]
                and target.get("enabled") is False and target.get("running") is False
                and _owned(target, name, instance, snapshot)
                and discovery.windows_python_matches(target["program"], instance["python_executable"])
                and target.get("data_dir") == instance["data_dir"]
                and target.get("working_directory") == instance["project_root"]
                and target.get("argv") == command_arguments(instance, _SERVICE_SPECS[name]["subcommand"]))


def _record_failed_takeover(previous, backup, replacement, instance):
    if not instance or not replacement or previous["task_name"].casefold() == replacement["task_name"].casefold():
        return
    snapshot = discovery._windows_snapshot(instance, definitions=True)
    tasks = {s["task_name"].casefold(): s for s in snapshot["services"]}
    source = tasks.get(previous["task_name"].casefold())
    target = tasks.get(replacement["task_name"].casefold())
    if (not source or not _same_snapshot(previous, source)
            or not _retry_target_owned(target, previous["name"], instance, snapshot)
            or not _same_action(target, replacement)):
        return
    atomic_write_json(_retry_receipt_path(instance, target["task_name"]), {
        "state": "rolled_back", "backup": Path(backup).name,
        "source_task": source["task_name"].casefold(), "source_hash": source["definition_hash"],
        "target_task": target["task_name"].casefold(), "target_hash": target["definition_hash"],
    })


def _verified_retry(previous, target, name, instance, snapshot):
    if not _retry_target_owned(target, name, instance, snapshot):
        return None
    path = _retry_receipt_path(instance, target["task_name"])
    try:
        if path.is_symlink():
            return None
        with path.open(encoding="utf-8") as handle:
            receipt = json.loads(handle.read(discovery.MAX_DEFINITION_BYTES + 1))
        expected = {"state": "rolled_back", "source_task": previous["task_name"].casefold(),
                    "source_hash": previous["definition_hash"], "target_task": target["task_name"].casefold(),
                    "target_hash": target["definition_hash"]}
        if not isinstance(receipt, dict) or any(receipt.get(k) != v for k, v in expected.items()):
            return None
        filename = receipt.get("backup")
        if not isinstance(filename, str) or not re.fullmatch(rf"{re.escape(name)}-[a-f0-9]{{32}}\.xml", filename):
            return None
        backup = path.parent / filename
        if backup.is_symlink():
            return None
        with backup.open(encoding="utf-16") as handle:
            original = handle.read(discovery.MAX_DEFINITION_BYTES + 1)
        if hashlib.sha256(original.encode("utf-8")).hexdigest() != previous["definition_hash"]:
            return None
    except (OSError, ValueError):
        return None
    return path


def _quiesce(previous, instance, activity=None):
    """Disable future triggers, then verify/stop the current selected process."""
    name = previous["task_name"]
    outcome = {**_run("/Change", "/TN", name, "/Disable"), "was_running": bool(previous.get("running"))}
    if not outcome["success"]:
        return outcome
    for attempt in range(2):
        snapshot = discovery._windows_snapshot(instance)
        current = next((s for s in snapshot["services"] if s["task_name"].casefold() == name.casefold()), None)
        if (not snapshot["complete"] or not current or current.get("enabled") is not False
                or current.get("running") is None):
            return {**outcome, "success": False, "error_code": "quiescence_unknown"}
        if not _same_action(current, previous):
            return {**outcome, "success": False, "error_code": "snapshot_changed"}
        outcome["was_running"] |= current["running"]
        if activity is not None:
            activity["was_running"] |= current["running"]
        if not current["running"]:
            if activity is not None:
                activity["source_quiesced"] = True
            return outcome
        if attempt == 0:
            stopped = _run("/End", "/TN", name)
            if not stopped["success"]:
                return {**outcome, **stopped}
    return {**outcome, "success": False, "error_code": "source_still_running"}


def _restore_source(previous, backup, was_running, instance, replacement=None):
    if replacement is not None and not _quiesce(replacement, instance)["success"]:
        return False
    snapshot = discovery._windows_snapshot(instance)
    current = next((s for s in snapshot["services"]
                    if s["task_name"].casefold() == previous["task_name"].casefold()), None)
    allowed = [previous]
    if replacement and replacement["task_name"].casefold() == previous["task_name"].casefold():
        allowed.append(replacement)
    if (not snapshot["complete"] or not current or current.get("running") is None
            or not any(_same_action(current, expected) for expected in allowed)):
        return False
    restored = _run("/Create", "/TN", previous["task_name"], "/XML", str(backup), "/F")
    if restored["success"] and was_running and not current["running"]:
        restored = _run("/Run", "/TN", previous["task_name"])
    if restored["success"]:
        try:
            _record_failed_takeover(previous, backup, replacement, instance)
        except OSError:
            # Runtime recovery succeeded, but missing proof must block retry.
            pass
    return restored["success"]


@contextmanager
def _installation_transaction(previous, backup, replacement, instance):
    activity = {"was_running": bool(previous and previous.get("running")), "source_quiesced": False}
    try:
        yield activity
    except BaseException as interruption:
        recovered = False
        try:
            snapshot = discovery._windows_snapshot(instance)
            tasks = {item["task_name"].casefold(): item for item in snapshot["services"]}
            target = tasks.get(replacement["task_name"].casefold())
            target_matches = target is not None and _same_action(target, replacement)
            if snapshot["complete"]:
                if previous:
                    current = tasks.get(previous["task_name"].casefold())
                    if (not activity["source_quiesced"] and current and _same_action(current, previous)):
                        activity["was_running"] |= current.get("running") is True
                    recovered = _restore_source(previous, backup, activity["was_running"], instance,
                                                replacement if target_matches else None)
                elif target is None:
                    recovered = True
                elif target_matches:
                    recovered = _quiesce(replacement, instance)["success"]
        except BaseException:
            # A second interruption or unavailable scheduler cannot be called a
            # successful recovery. Preserve the original exception and backup.
            recovered = False
        interruption.scheduler_rollback_success = recovered
        interruption.scheduler_backup_path = str(backup) if backup else None
        raise


def install(
    service_names: tuple[str, ...] | None = None,
    python_executable: Path | None = None,
    daily_report_time: tuple[int, int] = (22, 0),
    remind_interval: int = 60,
    load: bool = True,
    instance: dict | None = None,
    replace_existing: dict | None = None,
    preserve_schedule: bool = False,
    **_,
) -> dict:
    """
    安装 Windows 任务计划服务。

    注意：
      - remind_interval 在 Windows 下会被自动换算为分钟（最小精度 1 分钟）。
      - 任务以当前登录用户身份运行，不需要提升权限。
    """
    if sys.platform != "win32":
        raise RuntimeError(t("runtime.platform_only", service="Task Scheduler", platform="Windows"))

    instance = resolve_instance(instance)
    if instance is not None:
        validate_instance(instance)
    selected = tuple(_SERVICE_SPECS if service_names is None else service_names)
    if any(name not in _SERVICE_SPECS for name in selected):
        raise ValueError("unknown_service")
    py = Path(instance["python_executable"] if instance else python_executable or sys.executable).with_name("pythonw.exe")
    if selected and not py.is_file():
        raise RuntimeError(t("instances.windowless_python_missing"))
    py = str(py)
    data_dir = Path(instance["data_dir"]) if instance else DATA_DIR
    result = {"platform": "Windows (Task Scheduler)", "python_executable": py,
              "services": [], "complete": True, "errors": []}
    for name in selected:
        snapshot = discovery._windows_snapshot(instance, definitions=True)
        item = {"name": name, "success": False, "error_code": None}
        result["services"].append(item)
        if not snapshot["complete"] or not snapshot.get("user_sid"):
            item["error_code"] = (snapshot["errors"] or [{"error_code": "ownership_unknown"}])[0]["error_code"]
            result["errors"].extend(snapshot["errors"])
            continue
        task_name = discovery.scoped_task_name(name, instance, snapshot["user_sid"])
        item.update(task_name=task_name, log_path=str(data_dir / "logs" / _SERVICE_SPECS[name]["log"]))
        tasks = {s["task_name"].casefold(): s for s in snapshot["services"]}
        target = tasks.get(task_name.casefold())
        confirmed = (replace_existing or {}).get(name)
        previous = target
        retry = None
        if confirmed is not None:
            previous = tasks.get(str(confirmed.get("task_name", "")).casefold())
            if not previous or not _same_snapshot(confirmed, previous):
                item["error_code"] = "snapshot_changed"
                continue
            if target and target is not previous:
                retry = _verified_retry(previous, target, name, instance, snapshot)
                if retry is None:
                    item["error_code"] = "target_exists"
                    continue
        if previous and not _owned(previous, name, instance, snapshot, adopting=confirmed is not None):
            item["error_code"] = "ownership_unknown"
            continue
        migrating = previous is not None and previous["task_name"].casefold() != task_name.casefold()
        try:
            backup = None
            if previous:
                backup = _definition_file(data_dir, name, previous["definition_xml"], backup=True)
                item["backup_path"] = str(backup)
            xml = _xml(name, task_name, instance, py, snapshot["user_sid"], daily_report_time,
                       remind_interval, previous, migrating, preserve_schedule)
            definition = _definition_file(data_dir, name, xml)
        except OSError:
            item["error_code"] = "backup_failed" if previous else "definition_write_failed"
            continue
        replacement = discovery.parse_task(task_name, xml, instance)
        if retry is not None:
            current = discovery._windows_snapshot(instance, definitions=True)
            tasks = {s["task_name"].casefold(): s for s in current["services"]}
            old_now = tasks.get(previous["task_name"].casefold())
            target_now = tasks.get(task_name.casefold())
            if (not old_now or not target_now or not _same_snapshot(previous, old_now)
                    or not _same_snapshot(target, target_now)
                    or _verified_retry(old_now, target_now, name, instance, current) is None):
                item["error_code"] = "snapshot_changed"
                continue
            try:
                atomic_write_json(retry, {"state": "consumed"})
            except OSError:
                item["error_code"] = "backup_failed"
                continue
        with _installation_transaction(previous, backup, replacement, instance) as activity:
            if target and not migrating:
                stopped = _quiesce(previous, instance, activity)
                if not stopped["success"]:
                    item.update(stopped)
                    item["rollback_success"] = _restore_source(previous, backup, activity["was_running"], instance)
                    continue
            created = _run("/Create", "/TN", task_name, "/XML", str(definition), *(('/F',) if target else ()))
            item.update(created)
            if not created["success"]:
                if target and backup:
                    item["rollback_success"] = _restore_source(previous, backup, activity["was_running"], instance,
                                                                replacement if migrating else None)
                continue
            if migrating:
                item["migrated_from"] = previous["task_name"]
                # Register disabled first, then stop the selected source's future
                # triggers before enabling the replacement. Never delete the source.
                changed = _quiesce(previous, instance, activity)
                if changed["success"] and previous["enabled"]:
                    changed = _run("/Change", "/TN", task_name, "/Enable")
                if not changed["success"]:
                    item.update(success=False, error_code="migration_failed",
                                rollback_success=_restore_source(previous, backup, activity["was_running"], instance, replacement))
                    continue
            enabled = previous["enabled"] if previous else True
            if load and enabled and _SERVICE_SPECS[name]["schedule"] == "onlogon":
                started = _run("/Run", "/TN", task_name)
                item["start_success"] = started["success"]
                if not started["success"]:
                    item.update(success=False, error_code="start_failed")
                    if previous:
                        item["rollback_success"] = _restore_source(previous, backup, activity["was_running"], instance, replacement)
    result["complete"] = all(item["success"] for item in result["services"])
    return result


def uninstall(
    service_names: tuple[str, ...] | None = None,
    instance: dict | None = None,
    **_,
) -> dict:
    """删除 Windows 任务计划中的服务。"""
    if sys.platform != "win32":
        raise RuntimeError(t("runtime.platform_only", service="Task Scheduler", platform="Windows"))

    instance = resolve_instance(instance)
    if instance is not None:
        validate_instance(instance)
    selected = tuple(_SERVICE_SPECS if service_names is None else service_names)
    snapshot = discovery._windows_snapshot(instance, definitions=True)
    removed = []
    for name in selected:
        item = {"name": name, "success": False, "error_code": "ownership_unknown"}
        removed.append(item)
        if not snapshot["complete"] or not snapshot["user_sid"]:
            continue
        task_name = discovery.scoped_task_name(name, instance, snapshot["user_sid"])
        existing = next((s for s in snapshot["services"] if s["task_name"].casefold() == task_name.casefold()), None)
        item.update(task_name=task_name, was_present=existing is not None)
        if existing is None:
            item.update(success=True, error_code=None)
        elif _owned(existing, name, instance, snapshot, adopting=instance is None):
            try:
                backup = _definition_file(Path(instance["data_dir"]) if instance else DATA_DIR,
                                          name, existing["definition_xml"], backup=True)
                item["backup_path"] = str(backup)
                item.update(_run("/Delete", "/TN", task_name, "/F"))
            except OSError:
                item["error_code"] = "backup_failed"
    return {"platform": "Windows (Task Scheduler)", "removed": removed,
            "complete": all(item["success"] for item in removed), "errors": snapshot["errors"]}


def status(
    service_names: tuple[str, ...] | None = None,
    instance: dict | None = None,
    **_,
) -> dict:
    """查询 Windows 任务计划服务状态。"""
    instance = resolve_instance(instance)
    if instance is not None:
        validate_instance(instance)
    selected = set(_SERVICE_SPECS if service_names is None else service_names)
    snapshot = discovery._windows_snapshot(instance)
    services: list[dict] = []

    for name, spec in _SERVICE_SPECS.items():
        if name not in selected:
            continue
        task_name = discovery.scoped_task_name(name, instance, snapshot.get("user_sid") or "unknown")
        found = next((s for s in snapshot["services"] if s["task_name"].casefold() == task_name.casefold()), None)
        if found:
            if instance is not None and found.get("argv") != command_arguments(instance, spec["subcommand"]):
                found.update(path_matches=False, error_code="path_mismatch")
            services.append({**found, "name": name})
        else:
            known = snapshot["complete"] and (instance is None or bool(snapshot.get("user_sid")))
            services.append({"name": name, "task_name": task_name,
                             "installed": False if known else None,
                             "enabled": None, "program": None, "arguments": None,
                             "path_matches": None, "error_code": None if known else
                             (snapshot["errors"] or [{"error_code": "ownership_unknown"}])[0]["error_code"]})

    for item in services:
        item["complete"] = item["installed"] is not None and (not item["installed"] or item["enabled"] is not None)
    for name in sorted(selected - _SERVICE_SPECS.keys()):
        services.extend(unsupported("Windows (Task Scheduler)", (name,))["services"])

    return {
        "platform": "Windows (Task Scheduler)",
        "services": services,
        "complete": snapshot["complete"] and all(s["complete"] for s in services),
        "errors": snapshot["errors"],
        "all_installed": bool(services) and all(s["installed"] is True for s in services),
    }
