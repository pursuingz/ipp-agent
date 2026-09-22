"""Bounded, read-only service discovery usable before runtime/config imports.

Only project-named tasks in the Windows root and TelecomAgent folder, or known
user launchd/systemd definition directories, are inspected. This is not a scan
of arbitrary folders, processes or credentials. Missing evidence stays unknown.
"""

from __future__ import annotations

import configparser
import hashlib
import json
import ntpath
import os
import plistlib
import re
import shlex
import subprocess
import sys
from pathlib import Path
from xml.etree import ElementTree as ET

NS = "http://schemas.microsoft.com/windows/2004/02/mit/task"
MAX_DEFINITION_BYTES = 65536
MAX_SERVICES = 64
MAX_DIRECTORY_ENTRIES = 4096
TIMEOUT = 15
SUFFIXES = {
    "DailyReport": "daily-report", "MorningReport": "morning-report",
    "NoonReport": "noon-report", "RemindCheck": "remind-check",
    "TelegramBot": "telegram-bot", "WeChatBot": "wechat-bot",
    "CareMorning": "care-morning", "CareEvening": "care-evening",
    "EmailWatcher": "email-watcher", "Web": "web", "CareCheck": "care-check",
    "HomeworkCheck": "homework-check", "FeishuBot": "feishu-bot", "QQBot": "qq-bot",
}

# COM exposes XML and numeric HRESULTs independently of the Windows UI language.
_WINDOWS_QUERY = r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
$result = @{tasks=@(); errors=@(); complete=$true; user_sid=$null; user_name=$null}
function Add-Failure($exception, $path) {
    $code = if (($exception.HResult -band 65535) -eq 5) {'permission_denied'} else {'query_failed'}
    $result.errors += @{task_name=$path; error_code=$code}
    $result.complete = $false
}
try {
    $identity = [System.Security.Principal.WindowsIdentity]::GetCurrent()
    $result.user_sid = $identity.User.Value
    $result.user_name = $identity.Name
    $scheduler = New-Object -ComObject 'Schedule.Service'
    $scheduler.Connect()
    foreach ($path in @('\', '\TelecomAgent')) {
        try { $folder = $scheduler.GetFolder($path) }
        catch {
            if ($path -ne '\' -and ($_.Exception.HResult -band 65535) -eq 2) {continue}
            Add-Failure $_.Exception $path
            continue
        }
        try {
            $tasks = $folder.GetTasks(1)
            if ($tasks.Count -gt 4096) {
                $result.errors += @{error_code='scan_limit'; task_name=$path}
                $result.complete = $false
            }
            for ($i=1; $i -le [Math]::Min($tasks.Count,4096); $i++) {
                try {
                    $task = $tasks.Item($i)
                    if ($task.Name -notmatch '^(TelecomAgent|SJTUAgent)-') {continue}
                    if ($result.tasks.Count -ge 64) {
                        $result.errors += @{error_code='scan_limit'; task_name=$path}
                        $result.complete = $false
                        break
                    }
                    $xml = $task.Xml
                    if ($xml.Length -gt 65536) {
                        $result.errors += @{error_code='definition_too_large'; task_name=$task.Path}
                        $result.tasks += @{task_name=$task.Path; xml=$null}
                        $result.complete = $false
                    } else {
                        $result.tasks += @{task_name=$task.Path; xml=$xml; enabled=[bool]$task.Enabled; state=[int]$task.State}
                    }
                } catch { Add-Failure $_.Exception $path }
            }
        } catch { Add-Failure $_.Exception $path }
    }
} catch { Add-Failure $_.Exception '\' }
ConvertTo-Json -InputObject $result -Depth 6 -Compress
"""


def error_code(exc: Exception) -> str:
    if isinstance(exc, PermissionError):
        return "permission_denied"
    if isinstance(exc, subprocess.TimeoutExpired):
        return "timeout"
    if isinstance(exc, FileNotFoundError):
        return "backend_unavailable"
    return "query_failed"


def user_scope(identity: str) -> str:
    return hashlib.sha256(identity.encode("utf-8")).hexdigest()[:12]


def scoped_task_name(name: str, instance: dict | None, identity: str) -> str:
    suffix = next(s for s, value in SUFFIXES.items() if value == name)
    if instance is None:
        return f"\\TelecomAgent-{suffix}"
    return f"\\TelecomAgent-{user_scope(identity)}-{instance['id']}-{suffix}"


def split_windows_arguments(command: str) -> list[str]:
    """Decode CRT quoting (the inverse of subprocess.list2cmdline)."""
    args, token = [], []
    quoted = started = False
    i = 0
    while i < len(command):
        ch = command[i]
        if ch in " \t" and not quoted:
            if started:
                args.append("".join(token))
                token, started = [], False
            i += 1
            continue
        started = True
        slashes = 0
        while i < len(command) and command[i] == "\\":
            slashes += 1
            i += 1
        if i < len(command) and command[i] == '"':
            token.extend("\\" * (slashes // 2))
            if slashes % 2:
                token.append('"')
            else:
                quoted = not quoted
            i += 1
        else:
            token.extend("\\" * slashes)
            if i < len(command) and command[i] in " \t" and not quoted:
                continue
            if i < len(command):
                token.append(command[i])
                i += 1
    if quoted:
        raise ValueError("unbalanced_argument_quotes")
    if started:
        args.append("".join(token))
    return args


def path_key(path: str | None) -> str | None:
    if not path:
        return None
    if "\\" in path or ntpath.splitdrive(path)[0]:
        return ntpath.normcase(ntpath.normpath(path))
    return os.path.normpath(path)


def _project_from_program(program: str) -> str | None:
    parts = re.split(r"[\\/]", program)
    for index, part in enumerate(parts):
        if part in (".venv", "venv"):
            separator = "\\" if "\\" in program else "/"
            return separator.join(parts[:index]) or separator
    return None


def route_fields(program: str, argv: list[str], cwd: str | None = None) -> dict:
    fields = {"data_dir": None, "instance_id": None,
              "project_root": cwd or _project_from_program(program),
              "recognized_command": False}
    if argv[:2] not in (["-m", "telecom_agent"], ["-m", "sjtu_agent"]):
        return fields
    index = 2
    while index < len(argv) and argv[index] in ("--instance-home", "--instance-id"):
        flag = argv[index]
        if index + 1 >= len(argv):
            return fields
        key = "data_dir" if flag == "--instance-home" else "instance_id"
        if fields[key] is not None:
            return fields
        fields[key] = argv[index + 1]
        index += 2
    if index < len(argv) and argv[index] in SUFFIXES.values():
        fields["recognized_command"] = True
        fields["subcommand"] = argv[index:]
    return fields


def windows_python_matches(program: str, expected: str) -> bool:
    actual = ntpath.normcase(ntpath.normpath(program))
    target = ntpath.normcase(ntpath.normpath(expected))
    return actual == target or (
        ntpath.dirname(actual) == ntpath.dirname(target)
        and {ntpath.basename(actual), ntpath.basename(target)} == {"python.exe", "pythonw.exe"}
    )


def path_matches(service: dict, instance: dict | None, *, windows: bool = False) -> bool | None:
    if instance is None or not service.get("program") or service.get("arguments") is None:
        return None
    return bool(
        service.get("recognized_command")
        and (windows_python_matches(service["program"], instance["python_executable"]) if windows else
             path_key(service["program"]) == path_key(instance["python_executable"]))
        and path_key(service.get("data_dir")) == path_key(instance["data_dir"])
        and service.get("instance_id") == instance["id"]
        and path_key(service.get("project_root")) == path_key(instance["project_root"])
    )


def _empty_service(task_name: str, name: str | None = None) -> dict:
    return {"task_name": task_name, "name": name, "installed": True,
            "enabled": None, "program": None, "arguments": None,
            "data_dir": None, "instance_id": None, "project_root": None,
            "path_matches": None, "error_code": None}


def _bool(value: str | None) -> bool | None:
    return {"true": True, "false": False, "1": True, "0": False}.get(value)


def _own_task(task_name: str) -> bool:
    return bool(re.fullmatch(r"\\(?:TelecomAgent\\)?(?:TelecomAgent|SJTUAgent)-[^\\]+", task_name, re.I))


def _windows_action_path(value: str | None) -> str | None:
    if not value:
        return value
    # Legacy tasks can retain enclosing quotes in XML path fields, not just argv.
    if len(value) >= 2 and value.startswith('"') and value.endswith('"'):
        value = value[1:-1]
    if '"' in value:
        raise ValueError("invalid_action_path_quotes")
    return value


def parse_task(task_name: str, xml: str, instance: dict | None = None) -> dict:
    suffix = task_name.rsplit("-", 1)[-1]
    item = _empty_service(task_name, SUFFIXES.get(suffix))
    try:
        if not isinstance(xml, str) or len(xml.encode("utf-8")) > MAX_DEFINITION_BYTES:
            raise ValueError("definition_too_large")
        root = ET.fromstring(xml)
        if root.tag != f"{{{NS}}}Task":
            raise ValueError("invalid_task_root")
        def value(path):
            return root.findtext("/".join(f"{{{NS}}}{part}" for part in path.split("/")))
        actions = root.find(f"{{{NS}}}Actions")
        if actions is None or len(actions) != 1 or actions[0].tag != f"{{{NS}}}Exec":
            raise ValueError("unsupported_actions")
        program = _windows_action_path(value("Actions/Exec/Command"))
        working_directory = _windows_action_path(value("Actions/Exec/WorkingDirectory"))
        arguments = value("Actions/Exec/Arguments") or ""
        if not program:
            raise ValueError("missing_command")
        argv = split_windows_arguments(arguments)
        item.update(program=program, arguments=arguments, argv=argv,
                    working_directory=working_directory,
                    enabled=_bool(value("Settings/Enabled")),
                    user_id=value("Principals/Principal/UserId"),
                    logon_type=value("Principals/Principal/LogonType"),
                    run_level=value("Principals/Principal/RunLevel"),
                    source=value("RegistrationInfo/Source"),
                    definition_hash=hashlib.sha256(xml.encode("utf-8")).hexdigest(),
                    power={key: _bool(value(f"Settings/{tag}")) for key, tag in (
                        ("disallow_start_if_on_batteries", "DisallowStartIfOnBatteries"),
                        ("stop_if_going_on_batteries", "StopIfGoingOnBatteries"),
                        ("wake_to_run", "WakeToRun"),
                    )})
        item.update(route_fields(program, argv, item["working_directory"]))
        basename = ntpath.basename(program).casefold()
        item["windowless"] = basename == "pythonw.exe" if basename in ("python.exe", "pythonw.exe") else None
        item["path_matches"] = path_matches(item, instance, windows=True)
        if item["path_matches"] is False:
            item["error_code"] = "path_mismatch"
    except (ET.ParseError, ValueError, TypeError):
        item["error_code"] = "invalid_definition"
    return item


def _windows_snapshot(instance: dict | None = None, *, definitions: bool = False) -> dict:
    result = {"services": [], "errors": [], "complete": False, "user_sid": None, "user_name": None}
    try:
        process = subprocess.run(
            ["powershell.exe", "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", _WINDOWS_QUERY],
            capture_output=True, text=True, encoding="utf-8", timeout=TIMEOUT,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if process.returncode:
            result["errors"].append({"error_code": "query_failed"})
            return result
        if len(process.stdout) > MAX_SERVICES * MAX_DEFINITION_BYTES * 2:
            raise ValueError("response_too_large")
        payload = json.loads(process.stdout.lstrip("\ufeff"))
        if (not isinstance(payload, dict) or not isinstance(payload.get("tasks"), list)
                or not isinstance(payload.get("errors"), list) or type(payload.get("complete")) is not bool
                or not isinstance(payload.get("user_sid"), str) or not payload["user_sid"]):
            raise ValueError("invalid_response")
        result["complete"] = payload.get("complete") is True
        for key in ("user_sid", "user_name"):
            if isinstance(payload.get(key), str):
                result[key] = payload[key]
        allowed_codes = {"permission_denied", "query_failed", "scan_limit", "definition_too_large"}
        for failure in payload.get("errors", []):
            code = failure.get("error_code") if isinstance(failure, dict) else None
            error = {"error_code": code if code in allowed_codes else "query_failed"}
            task_name = failure.get("task_name") if isinstance(failure, dict) else None
            if isinstance(task_name, str) and (task_name in ("\\", "\\TelecomAgent") or _own_task(task_name)):
                error["task_name"] = task_name
            result["errors"].append(error)
        tasks = payload["tasks"]
        if len(tasks) > MAX_SERVICES:
            result["errors"].append({"error_code": "scan_limit"})
        for raw in tasks[:MAX_SERVICES]:
            if not isinstance(raw, dict) or not isinstance(raw.get("task_name"), str):
                raise ValueError("invalid_task_record")
            task_name = raw["task_name"]
            if not _own_task(task_name):
                continue
            item = parse_task(task_name, raw.get("xml"), instance)
            if isinstance(raw.get("enabled"), bool):
                item["enabled"] = raw["enabled"]
            state = raw.get("state")
            item["running"] = state == 4 if type(state) is int and state in (1, 2, 3, 4) else None
            if definitions:
                item["definition_xml"] = raw.get("xml")
            result["services"].append(item)
            if item["error_code"] == "invalid_definition":
                result["errors"].append({"task_name": task_name, "error_code": "invalid_definition"})
        if result["errors"]:
            result["complete"] = False
    except (OSError, subprocess.SubprocessError) as exc:
        result["errors"].append({"error_code": error_code(exc)})
    except (ValueError, TypeError, AttributeError):
        result["errors"].append({"error_code": "invalid_response"})
        result["complete"] = False
    return result


def parse_definition_file(path: Path, instance: dict | None = None) -> dict:
    item = _empty_service(str(path), path.stem)
    try:
        with path.open("rb") as handle:
            content = handle.read(MAX_DEFINITION_BYTES + 1)
        if len(content) > MAX_DEFINITION_BYTES:
            raise ValueError("definition_too_large")
        if path.suffix == ".plist":
            payload = plistlib.loads(content)
            argv = payload["ProgramArguments"]
            if not isinstance(argv, list) or not argv or not all(isinstance(a, str) for a in argv):
                raise ValueError("invalid_arguments")
            cwd = payload.get("WorkingDirectory")
            item["label"] = payload.get("Label")
        else:
            config = configparser.ConfigParser(interpolation=None, strict=True)
            config.read_string(content.decode("utf-8"))
            argv = shlex.split(config["Service"]["ExecStart"].replace("%%", "%").replace("$$", "$"))
            cwd_values = shlex.split(config["Service"].get("WorkingDirectory", "").replace("%%", "%"))
            cwd = cwd_values[0] if len(cwd_values) == 1 else None
        item.update(program=argv[0], argv=argv[1:], arguments=shlex.join(argv[1:]), working_directory=cwd)
        item.update(route_fields(argv[0], argv[1:], cwd))
        if item.get("recognized_command"):
            item["name"] = item["subcommand"][0]
            if item["subcommand"] == ["daily-report", "--type", "morning"]:
                item["name"] = "morning-report"
            elif item["subcommand"] == ["daily-report", "--type", "noon"]:
                item["name"] = "noon-report"
        item["path_matches"] = path_matches(item, instance)
        if item["path_matches"] is False:
            item["error_code"] = "path_mismatch"
    except FileNotFoundError:
        item.update(installed=False, error_code=None)
    except OSError as exc:
        item.update(installed=None, error_code=error_code(exc))
    except (ValueError, KeyError, IndexError, TypeError, configparser.Error, plistlib.InvalidFileException):
        item["error_code"] = "invalid_definition"
    return item


def _unix_discovery(instance: dict | None) -> dict:
    if sys.platform == "darwin":
        folders = [(Path.home() / "Library/LaunchAgents", ("com.telecom.", "com.sjtu."), ".plist")]
    else:
        folders = [(Path.home() / ".config/systemd/user", ("telecom-agent-", "sjtu-agent-"), ".service")]
    result = {"services": [], "errors": [], "complete": True}
    for folder, prefixes, suffix in folders:
        try:
            with os.scandir(folder) as entries:
                for index, entry in enumerate(entries):
                    if index >= MAX_DIRECTORY_ENTRIES or len(result["services"]) >= MAX_SERVICES:
                        result["errors"].append({"error_code": "scan_limit"})
                        break
                    if not entry.name.startswith(prefixes) or not entry.name.endswith(suffix):
                        continue
                    item = parse_definition_file(Path(entry.path), instance)
                    result["services"].append(item)
                    if item["error_code"] not in (None, "path_mismatch"):
                        result["errors"].append({"error_code": item["error_code"]})
        except FileNotFoundError:
            continue
        except OSError as exc:
            result["errors"].append({"error_code": error_code(exc)})
    result["complete"] = not result["errors"]
    return result


def discover_existing_services(*, instance: dict | None = None) -> dict:
    if sys.platform == "win32":
        return _windows_snapshot(instance)
    if sys.platform == "darwin" or sys.platform.startswith("linux"):
        return _unix_discovery(instance)
    return {"services": [], "errors": [{"error_code": "unsupported"}], "complete": False}
