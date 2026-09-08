"""
telecom_agent/scheduler/launchd.py — macOS launchd 实现

使用 plist 文件 + launchctl 管理后台服务。
"""

from __future__ import annotations

import os
import plistlib
import subprocess
import sys
from pathlib import Path

from telecom_agent.paths import DATA_DIR, LOG_DIR
from .managed import resolve_instance, unsupported

_DEFAULT_OUTPUT_DIR = Path.home() / "Library" / "LaunchAgents"

_SERVICE_SPECS = {
    "daily-report": {
        "label": "com.telecom.daily-report",
        "subcommand": "daily-report",
        "log": "daily_report.launchd.log",
        "run_at_load": False,
        "schedule_type": "calendar",
    },
    "morning-report": {
        "label": "com.telecom.morning-report",
        "subcommand": "daily-report --type morning",
        "log": "morning_report.launchd.log",
        "run_at_load": False,
        "schedule_type": "calendar",
    },
    "noon-report": {
        "label": "com.telecom.noon-report",
        "subcommand": "daily-report --type noon",
        "log": "noon_report.launchd.log",
        "run_at_load": False,
        "schedule_type": "calendar",
    },
    "remind-check": {
        "label": "com.telecom.remind",
        "subcommand": "remind-check",
        "log": "remind_check.launchd.log",
        "run_at_load": True,
        "schedule_type": "interval",
        "keep_alive": False,
    },
    "care-morning": {
        "label": "com.telecom.care-morning",
        "subcommand": "care-check",
        "log": "care_check.launchd.log",
        "run_at_load": False,
        "schedule_type": "calendar",
        "at": (8, 0),           # 命中脚本内 7:00-9:00 早安关怀窗口
    },
    "care-evening": {
        "label": "com.telecom.care-evening",
        "subcommand": "care-check",
        "log": "care_check.launchd.log",
        "run_at_load": False,
        "schedule_type": "calendar",
        "at": (22, 0),          # 命中脚本内 21:00-23:00 晚间关怀窗口
    },
    "telegram-bot": {
        "label": "com.telecom.telegram-bot",
        "subcommand": "telegram-bot",
        "log": "telegram_bot.launchd.log",
        "run_at_load": True,
        "schedule_type": "none",
        "keep_alive": True,
    },
    "wechat-bot": {
        "label": "com.telecom.wechat-bot",
        "subcommand": "wechat-bot",
        "log": "wechat_bot.launchd.log",
        "run_at_load": True,
        "schedule_type": "none",
        "keep_alive": True,
    },
    "email-watcher": {
        "label": "com.telecom.email-watcher",
        "subcommand": "email-watcher",
        "log": "email_watcher.launchd.log",
        "run_at_load": True,
        "schedule_type": "none",
        "keep_alive": True,
    },
    "web": {
        "label": "com.telecom.web",
        "subcommand": "web",
        "log": "web.launchd.log",
        "run_at_load": True,
        "schedule_type": "none",
        "keep_alive": True,
    },
}


def _build_plist(
    name: str,
    python_executable: Path,
    daily_report_time: tuple[int, int],
    remind_interval: int,
    telegram_throttle: int,
) -> dict:
    spec = _SERVICE_SPECS[name]
    log_path = LOG_DIR / spec["log"]
    payload: dict = {
        "Label": spec["label"],
        "ProgramArguments": [str(python_executable), "-m", "telecom_agent", spec["subcommand"]],
        "RunAtLoad": spec["run_at_load"],
        "StandardOutPath": str(log_path),
        "StandardErrorPath": str(log_path),
        "WorkingDirectory": str(DATA_DIR),
        "EnvironmentVariables": {"PYTHONUNBUFFERED": "1"},
    }
    if spec["schedule_type"] == "calendar":
        at = spec.get("at")
        if at:
            hour, minute = at
        elif name == "morning-report":
            hour, minute = (8, 0)
        elif name == "noon-report":
            hour, minute = (12, 0)
        else:
            hour, minute = daily_report_time
        payload["StartCalendarInterval"] = {"Hour": hour, "Minute": minute}
    elif spec["schedule_type"] == "interval":
        payload["StartInterval"] = remind_interval
    if "keep_alive" in spec:
        payload["KeepAlive"] = spec["keep_alive"]
    if name == "telegram-bot" and telegram_throttle:
        payload["ThrottleInterval"] = telegram_throttle
    return payload


def install(
    service_names: tuple[str, ...] | None = None,
    python_executable: Path | None = None,
    daily_report_time: tuple[int, int] = (22, 0),
    remind_interval: int = 60,
    telegram_throttle: int = 10,
    load: bool = True,
    output_dir: Path | None = None,
    instance: dict | None = None,
    replace_existing: dict | None = None,
    **_,
) -> dict:
    """安装（并可选加载）launchd 服务。"""
    instance = resolve_instance(instance)
    if instance is not None:
        from .unix_instances import install as managed_install
        return managed_install("launchd", _SERVICE_SPECS, instance, service_names,
                               output_dir or _DEFAULT_OUTPUT_DIR, load=load,
                               daily_report_time=daily_report_time, remind_interval=remind_interval,
                               telegram_throttle=telegram_throttle, replace_existing=replace_existing)
    if load and sys.platform != "darwin":
        from telecom_agent.i18n import t
        raise RuntimeError(t("runtime.platform_only", service="launchd", platform="macOS"))

    out_dir = Path(output_dir or _DEFAULT_OUTPUT_DIR).expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    LOG_DIR.mkdir(parents=True, exist_ok=True)

    py = Path(os.path.abspath(python_executable or sys.executable))
    selected = set(_SERVICE_SPECS if service_names is None else service_names)

    written: list[dict] = []
    for name in _SERVICE_SPECS:
        if name not in selected:
            continue
        plist_path = out_dir / f"{_SERVICE_SPECS[name]['label']}.plist"
        if os.path.lexists(plist_path):
            written.append({"name": name, "plist_path": str(plist_path), "success": False,
                            "error_code": "replacement_unsupported"})
            continue
        payload = _build_plist(name, py, daily_report_time, remind_interval, telegram_throttle)
        with plist_path.open("xb") as f:
            plistlib.dump(payload, f, sort_keys=False)
        written.append({
            "name": name,
            "label": _SERVICE_SPECS[name]["label"],
            "plist_path": str(plist_path),
            "log_path": str(LOG_DIR / _SERVICE_SPECS[name]["log"]),
            "success": True, "error_code": None,
        })

    load_results: list[dict] = []
    if load:
        uid = os.getuid()
        for item in written:
            if not item["success"]:
                continue
            plist_path = Path(item["plist_path"])
            label = item["label"]
            item.update(success=False, error_code="scheduler_operation_failed")
            for domain in (f"gui/{uid}", f"user/{uid}"):
                result = subprocess.run(
                    ["launchctl", "bootstrap", domain, str(plist_path)],
                    capture_output=True, text=True, timeout=15,
                )
                if result.returncode == 0:
                    item.update(success=True, error_code=None)
                    load_results.append({"label": label, "domain": domain})
                    break

    return {
        "platform": "macOS (launchd)",
        "output_dir": str(out_dir),
        "python_executable": str(py),
        "services": written,
        "complete": all(item["success"] for item in written),
        "load_results": load_results,
    }


def uninstall(
    service_names: tuple[str, ...] | None = None,
    output_dir: Path | None = None,
    instance: dict | None = None,
    **_,
) -> dict:
    """卸载（bootout）launchd 服务并删除 plist 文件。"""
    instance = resolve_instance(instance)
    if instance is not None:
        return unsupported("launchd", tuple(_SERVICE_SPECS if service_names is None else service_names))
    out_dir = Path(output_dir or _DEFAULT_OUTPUT_DIR).expanduser().resolve()
    selected = set(_SERVICE_SPECS if service_names is None else service_names)
    uid = os.getuid()
    removed: list[dict] = []

    for name, spec in _SERVICE_SPECS.items():
        if name not in selected:
            continue
        label = spec["label"]
        plist_path = out_dir / f"{label}.plist"
        for domain in (f"gui/{uid}", f"user/{uid}"):
            subprocess.run(["launchctl", "bootout", f"{domain}/{label}"],
                           capture_output=True)
        if plist_path.exists():
            plist_path.unlink()
            removed.append({"name": name, "label": label, "plist_path": str(plist_path)})

    return {"platform": "macOS (launchd)", "removed": removed}


def status(
    service_names: tuple[str, ...] | None = None,
    output_dir: Path | None = None,
    instance: dict | None = None,
    **_,
) -> dict:
    """查询 launchd 服务状态（plist 文件是否存在）。"""
    instance = resolve_instance(instance)
    if instance is not None:
        from .unix_instances import status as managed_status
        return managed_status("launchd", _SERVICE_SPECS, instance, service_names, output_dir or _DEFAULT_OUTPUT_DIR)
    out_dir = Path(output_dir or _DEFAULT_OUTPUT_DIR).expanduser().resolve()
    selected = set(_SERVICE_SPECS if service_names is None else service_names)
    services: list[dict] = []

    for name, spec in _SERVICE_SPECS.items():
        if name not in selected:
            continue
        plist_path = out_dir / f"{spec['label']}.plist"
        from .discovery import parse_definition_file
        item = parse_definition_file(plist_path)
        item.update(name=name, label=spec["label"], plist_path=str(plist_path))
        if item["installed"]:
            item["error_code"] = item["error_code"] or "enablement_unknown"
        item["complete"] = item["installed"] is False
        services.append(item)

    for name in sorted(selected - _SERVICE_SPECS.keys()):
        services.extend(unsupported("launchd", (name,))["services"])

    return {
        "platform": "macOS (launchd)",
        "services": services,
        "complete": all(s["installed"] is False for s in services),
        "all_installed": bool(services) and all(s["installed"] for s in services),
    }
