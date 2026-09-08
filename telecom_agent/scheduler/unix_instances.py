"""Isolated new launchd/systemd services; existing definitions are never replaced.

Native takeover needs a separate verified snapshot/rollback implementation and
returns replacement_unsupported. No global stop, disable or reset-failed calls.
"""

import os
import plistlib
import subprocess
from pathlib import Path

from .discovery import error_code, parse_definition_file
from .managed import command_arguments, unix_name, unsupported, validate_instance


def _run(command):
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=15)
        return result.returncode == 0, result.stdout, None if result.returncode == 0 else "scheduler_operation_failed"
    except (OSError, subprocess.SubprocessError) as exc:
        return False, "", error_code(exc)


def _quote(value, *, expand_dollars=False):
    value = str(value).replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%")
    if expand_dollars:
        value = value.replace("$", "$$")
    return '"' + value + '"'


def install(backend, specs, instance, service_names, directory, *, load,
            daily_report_time=(22, 0), remind_interval=60, telegram_throttle=10,
            replace_existing=None):
    validate_instance(instance)
    selected = tuple(specs if service_names is None else service_names)
    if replace_existing:
        return unsupported(backend, selected, "replacement_unsupported")
    if any(name not in specs for name in selected):
        raise ValueError("unknown_service")
    result = {"platform": backend, "services": [], "complete": True, "errors": []}
    directory = Path(directory)
    for name in selected:
        spec = specs[name]
        label = unix_name("com.telecom." if backend == "launchd" else "telecom-agent-", instance, name)
        path = directory / f"{label}{'.plist' if backend == 'launchd' else '.service'}"
        timer = directory / f"{label}.timer" if spec.get("has_timer") else None
        item = {"name": name, "success": False, "error_code": None}
        result["services"].append(item)
        if os.path.lexists(path) or (timer and os.path.lexists(timer)):
            item["error_code"] = "replacement_unsupported"
            continue
        argv = [instance["python_executable"], *command_arguments(instance, spec["subcommand"])]
        logs = Path(instance["data_dir"]) / "logs"
        log = logs / spec["log"]
        at = spec.get("at", (8, 0) if name == "morning-report" else
                      (12, 0) if name == "noon-report" else daily_report_time)
        try:
            directory.mkdir(parents=True, exist_ok=True)
            logs.mkdir(parents=True, exist_ok=True)
            if backend == "launchd":
                payload = {
                    "Label": label, "ProgramArguments": argv,
                    "RunAtLoad": spec["run_at_load"],
                    "WorkingDirectory": instance["project_root"],
                    "EnvironmentVariables": {"PYTHONUNBUFFERED": "1", "TELECOM_AGENT_HOME": instance["data_dir"]},
                    "StandardOutPath": str(log), "StandardErrorPath": str(log),
                }
                if spec["schedule_type"] == "calendar":
                    payload["StartCalendarInterval"] = {"Hour": at[0], "Minute": at[1]}
                elif spec["schedule_type"] == "interval":
                    payload["StartInterval"] = remind_interval
                if "keep_alive" in spec:
                    payload["KeepAlive"] = spec["keep_alive"]
                if name == "telegram-bot" and telegram_throttle:
                    payload["ThrottleInterval"] = telegram_throttle
                with path.open("xb") as handle:
                    plistlib.dump(payload, handle)
                item.update(label=label, plist_path=str(path))
                if load:
                    item["success"], _, item["error_code"] = _run(["launchctl", "bootstrap", f"gui/{os.getuid()}", str(path)])
                else:
                    item["success"] = True
            else:
                content = (
                    f"[Unit]\nDescription=Telecom Agent {name}\nAfter={spec.get('wants_after', 'network.target')}\n\n"
                    f"[Service]\nType=simple\nExecStart={' '.join(_quote(a, expand_dollars=True) for a in argv)}\n"
                    f"WorkingDirectory={_quote(instance['project_root'])}\n"
                    f"Environment=PYTHONUNBUFFERED=1 {_quote('TELECOM_AGENT_HOME=' + instance['data_dir'])}\n"
                    f"StandardOutput={_quote('append:' + str(log))}\n"
                    f"StandardError={_quote('append:' + str(log))}\nRestart={spec['restart']}\nRestartSec=10\n\n"
                    "[Install]\nWantedBy=default.target\n"
                )
                with path.open("x", encoding="utf-8") as handle:
                    handle.write(content)
                item.update(unit_name=label, service_path=str(path), timer_path=str(timer) if timer else None)
                if timer:
                    schedule = (f"OnCalendar=*-*-* {at[0]:02d}:{at[1]:02d}:00" if spec["timer_type"] == "calendar"
                                else f"OnUnitInactiveSec={remind_interval}s\nOnBootSec=30s")
                    with timer.open("x", encoding="utf-8") as handle:
                        handle.write(f"[Unit]\nDescription=Telecom Agent {name} timer\n\n[Timer]\n{schedule}\n"
                                     "Persistent=true\n\n[Install]\nWantedBy=timers.target\n")
                if load:
                    loaded, _, code = _run(["systemctl", "--user", "daemon-reload"])
                    if loaded:
                        loaded, _, code = _run(["systemctl", "--user", "enable", "--now", (timer or path).name])
                    item.update(success=loaded, error_code=code)
                else:
                    item["success"] = True
            item["log_path"] = str(log)
        except OSError as exc:
            item["error_code"] = error_code(exc)
    result["complete"] = all(item["success"] for item in result["services"])
    return result


def status(backend, specs, instance, service_names, directory):
    validate_instance(instance)
    selected = tuple(specs if service_names is None else service_names)
    result = {"platform": backend, "services": [], "errors": [], "complete": True}
    for name in selected:
        if name not in specs:
            unknown = unsupported(backend, (name,))
            result["services"].extend(unknown["services"])
            result["errors"].append({"name": name, "error_code": "unsupported"})
            result["complete"] = False
            continue
        label = unix_name("com.telecom." if backend == "launchd" else "telecom-agent-", instance, name)
        path = Path(directory) / f"{label}{'.plist' if backend == 'launchd' else '.service'}"
        item = parse_definition_file(path, instance)
        if item["installed"] and item.get("argv") != command_arguments(instance, specs[name]["subcommand"]):
            item.update(path_matches=False, error_code="path_mismatch")
        item.update(name=name)
        if item["installed"]:
            if backend == "systemd":
                unit = label + (".timer" if specs[name].get("has_timer") else ".service")
                ok, output, code = _run(["systemctl", "--user", "show", unit,
                                        "--property=LoadState,UnitFileState,ActiveState"])
                values = dict(line.split("=", 1) for line in output.splitlines() if "=" in line)
                state = values.get("UnitFileState")
                if ok and state in ("enabled", "enabled-runtime", "disabled", "masked", "masked-runtime"):
                    item["enabled"] = state in ("enabled", "enabled-runtime")
                    item["active"] = values.get("ActiveState") == "active"
                else:
                    item["error_code"] = code or "enablement_unknown"
            else:
                # A plist does not prove launchctl enablement or successful load.
                item["error_code"] = item["error_code"] or "enablement_unknown"
        item["complete"] = item["installed"] is not None and (not item["installed"] or item["enabled"] is not None)
        if not item["complete"]:
            result["complete"] = False
        result["services"].append(item)
    result["all_installed"] = bool(result["services"]) and all(s["installed"] is True for s in result["services"])
    return result
