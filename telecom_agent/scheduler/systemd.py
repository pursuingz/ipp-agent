"""
telecom_agent/scheduler/systemd.py — Linux systemd 用户单元实现

使用 ~/.config/systemd/user/ 下的 .service 和 .timer 文件管理后台服务，
通过 `systemctl --user` 命令加载和控制：
  - daily-report   : 每天定时触发的 timer + service
  - remind-check   : 每分钟循环触发的 timer + service
  - telegram-bot   : 开机自启的 service（Restart=always）
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from telecom_agent.paths import DATA_DIR, LOG_DIR
from telecom_agent.i18n import t
from .managed import resolve_instance, unsupported

_SYSTEMD_USER_DIR = Path.home() / ".config" / "systemd" / "user"

_SERVICE_SPECS = {
    "daily-report": {
        "unit_name": "telecom-agent-daily-report",
        "subcommand": "daily-report",
        "log": "daily_report.systemd.log",
        "restart": "no",
        "has_timer": True,
        "timer_type": "calendar",
    },
    "morning-report": {
        "unit_name": "telecom-agent-morning-report",
        "subcommand": "daily-report --type morning",
        "log": "morning_report.systemd.log",
        "restart": "no",
        "has_timer": True,
        "timer_type": "calendar",
    },
    "noon-report": {
        "unit_name": "telecom-agent-noon-report",
        "subcommand": "daily-report --type noon",
        "log": "noon_report.systemd.log",
        "restart": "no",
        "has_timer": True,
        "timer_type": "calendar",
    },
    "remind-check": {
        "unit_name": "telecom-agent-remind-check",
        "subcommand": "remind-check",
        "log": "remind_check.systemd.log",
        "restart": "no",
        "has_timer": True,
        "timer_type": "interval",   # OnUnitInactiveSec
    },
    "care-morning": {
        "unit_name": "telecom-agent-care-morning",
        "subcommand": "care-check",
        "log": "care_check.systemd.log",
        "restart": "no",
        "has_timer": True,
        "timer_type": "calendar",
        "at": (8, 0),               # 命中脚本内 7:00-9:00 早安关怀窗口
    },
    "care-evening": {
        "unit_name": "telecom-agent-care-evening",
        "subcommand": "care-check",
        "log": "care_check.systemd.log",
        "restart": "no",
        "has_timer": True,
        "timer_type": "calendar",
        "at": (22, 0),              # 命中脚本内 21:00-23:00 晚间关怀窗口
    },
    "telegram-bot": {
        "unit_name": "telecom-agent-telegram-bot",
        "subcommand": "telegram-bot",
        "log": "telegram_bot.systemd.log",
        "restart": "always",
        "has_timer": False,
        "wants_after": "network-online.target",
    },
    "wechat-bot": {
        "unit_name": "telecom-agent-wechat-bot",
        "subcommand": "wechat-bot",
        "log": "wechat_bot.systemd.log",
        "restart": "always",
        "has_timer": False,
        "wants_after": "network-online.target",
    },
    "email-watcher": {
        "unit_name": "telecom-agent-email-watcher",
        "subcommand": "email-watcher",
        "log": "email_watcher.systemd.log",
        "restart": "always",
        "has_timer": False,
        "wants_after": "network-online.target",
    },
}


def _write_service_unit(
    unit_name: str,
    python_executable: str,
    subcommand: str,
    log_path: Path,
    restart: str,
    wants_after: str = "network.target",
) -> Path:
    """生成并写入 .service 单元文件，返回文件路径。"""
    content = f"""\
[Unit]
Description=Telecom Agent — {subcommand}
After={wants_after}

[Service]
Type=simple
ExecStart={python_executable} -m telecom_agent {subcommand}
WorkingDirectory={DATA_DIR}
StandardOutput=append:{log_path}
StandardError=append:{log_path}
Environment=PYTHONUNBUFFERED=1
Restart={restart}
RestartSec=10

[Install]
WantedBy=default.target
"""
    unit_path = _SYSTEMD_USER_DIR / f"{unit_name}.service"
    unit_path.write_text(content, encoding="utf-8")
    return unit_path


def _write_timer_unit(
    unit_name: str,
    timer_type: str,
    daily_report_time: tuple[int, int],
    remind_interval: int,
    at: tuple[int, int] | None = None,
) -> Path:
    """生成并写入 .timer 单元文件，返回文件路径。"""
    if timer_type == "calendar":
        hour, minute = at if at else daily_report_time
        schedule = f"OnCalendar=*-*-* {hour:02d}:{minute:02d}:00"
    else:
        # OnUnitInactiveSec：上次运行结束后等待 N 秒再次触发
        schedule = f"OnUnitInactiveSec={remind_interval}s\nOnBootSec=30s"

    content = f"""\
[Unit]
Description=Telecom Agent timer — {unit_name}

[Timer]
{schedule}
Persistent=true

[Install]
WantedBy=timers.target
"""
    timer_path = _SYSTEMD_USER_DIR / f"{unit_name}.timer"
    timer_path.write_text(content, encoding="utf-8")
    return timer_path


def _systemctl(args: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["systemctl", "--user"] + args,
        capture_output=True, text=True,
    )


def install(
    service_names: tuple[str, ...] | None = None,
    python_executable: Path | None = None,
    daily_report_time: tuple[int, int] = (22, 0),
    remind_interval: int = 60,
    load: bool = True,
    instance: dict | None = None,
    replace_existing: dict | None = None,
    **_,
) -> dict:
    """安装 systemd 用户服务。"""
    instance = resolve_instance(instance)
    if instance is not None:
        from .unix_instances import install as managed_install
        return managed_install("systemd", _SERVICE_SPECS, instance, service_names,
                               _SYSTEMD_USER_DIR, load=load, daily_report_time=daily_report_time,
                               remind_interval=remind_interval, replace_existing=replace_existing)
    if sys.platform != "linux" and not sys.platform.startswith("linux"):
        raise RuntimeError(t("runtime.platform_only", service="systemd", platform="Linux"))

    _SYSTEMD_USER_DIR.mkdir(parents=True, exist_ok=True)
    LOG_DIR.mkdir(parents=True, exist_ok=True)

    py = str(python_executable or sys.executable)
    selected = set(_SERVICE_SPECS if service_names is None else service_names)

    written: list[dict] = []

    for name, spec in _SERVICE_SPECS.items():
        if name not in selected:
            continue

        unit_name = spec["unit_name"]
        if (os.path.lexists(_SYSTEMD_USER_DIR / f"{unit_name}.service") or
                os.path.lexists(_SYSTEMD_USER_DIR / f"{unit_name}.timer")):
            written.append({"name": name, "unit_name": unit_name, "success": False,
                            "error_code": "replacement_unsupported"})
            continue
        log_path = LOG_DIR / spec["log"]
        wants_after = spec.get("wants_after", "network.target")

        service_path = _write_service_unit(
            unit_name=unit_name,
            python_executable=py,
            subcommand=spec["subcommand"],
            log_path=log_path,
            restart=spec["restart"],
            wants_after=wants_after,
        )

        timer_path: Path | None = None
        if spec["has_timer"]:
            timer_path = _write_timer_unit(
                unit_name=unit_name,
                timer_type=spec["timer_type"],
                daily_report_time=daily_report_time,
                remind_interval=remind_interval,
                at=spec.get("at"),
            )

        item: dict = {
            "name": name,
            "unit_name": unit_name,
            "service_path": str(service_path),
            "timer_path": str(timer_path) if timer_path else None,
            "log_path": str(log_path),
            "success": True, "error_code": None,
        }

        if load:
            _systemctl(["daemon-reload"])
            if timer_path:
                # 启用并启动 timer（service 由 timer 触发，不直接 enable service）
                _systemctl(["enable", f"{unit_name}.timer"])
                r = _systemctl(["start", f"{unit_name}.timer"])
            else:
                # telegram-bot：直接 enable + start service
                _systemctl(["enable", f"{unit_name}.service"])
                r = _systemctl(["start", f"{unit_name}.service"])
            item["load_success"] = r.returncode == 0
            item["load_error"] = r.stderr.strip() if r.returncode != 0 else ""

        written.append(item)

    return {
        "platform": "Linux (systemd)",
        "python_executable": py,
        "unit_dir": str(_SYSTEMD_USER_DIR),
        "services": written,
        "complete": all(item["success"] for item in written),
        "note": t("runtime.systemd_note"),
    }


def uninstall(
    service_names: tuple[str, ...] | None = None,
    instance: dict | None = None,
    **_,
) -> dict:
    """停止并卸载 systemd 用户服务。"""
    instance = resolve_instance(instance)
    if instance is not None:
        return unsupported("systemd", tuple(_SERVICE_SPECS if service_names is None else service_names))
    selected = set(_SERVICE_SPECS if service_names is None else service_names)
    removed: list[dict] = []

    _systemctl(["daemon-reload"])
    for name, spec in _SERVICE_SPECS.items():
        if name not in selected:
            continue
        unit_name = spec["unit_name"]

        if spec["has_timer"]:
            _systemctl(["stop", f"{unit_name}.timer"])
            _systemctl(["disable", f"{unit_name}.timer"])
            timer_path = _SYSTEMD_USER_DIR / f"{unit_name}.timer"
            if timer_path.exists():
                timer_path.unlink()
        else:
            _systemctl(["stop", f"{unit_name}.service"])
            _systemctl(["disable", f"{unit_name}.service"])

        service_path = _SYSTEMD_USER_DIR / f"{unit_name}.service"
        if service_path.exists():
            service_path.unlink()

        removed.append({"name": name, "unit_name": unit_name})

    _systemctl(["daemon-reload"])
    return {"platform": "Linux (systemd)", "removed": removed}


def status(
    service_names: tuple[str, ...] | None = None,
    instance: dict | None = None,
    **_,
) -> dict:
    """查询 systemd 用户服务状态。"""
    instance = resolve_instance(instance)
    if instance is not None:
        from .unix_instances import status as managed_status
        return managed_status("systemd", _SERVICE_SPECS, instance, service_names, _SYSTEMD_USER_DIR)
    selected = set(_SERVICE_SPECS if service_names is None else service_names)
    services: list[dict] = []

    for name, spec in _SERVICE_SPECS.items():
        if name not in selected:
            continue
        unit_name = spec["unit_name"]
        service_path = _SYSTEMD_USER_DIR / f"{unit_name}.service"
        timer_path = _SYSTEMD_USER_DIR / f"{unit_name}.timer"
        from .discovery import parse_definition_file
        item = parse_definition_file(service_path)
        item.update(name=name, unit_name=unit_name, service_path=str(service_path))
        installed = item["installed"]
        if spec["has_timer"]:
            item["timer_path"] = str(timer_path)
            item["timer_installed"] = timer_path.exists()

        if installed:
            check_unit = f"{unit_name}.timer" if spec["has_timer"] else f"{unit_name}.service"
            r = _systemctl(["is-active", check_unit])
            item["active"] = r.stdout.strip() == "active"
            item["error_code"] = item["error_code"] or "enablement_unknown"

        item["complete"] = item["installed"] is False
        services.append(item)

    for name in sorted(selected - _SERVICE_SPECS.keys()):
        services.extend(unsupported("systemd", (name,))["services"])

    return {
        "platform": "Linux (systemd)",
        "services": services,
        "complete": all(s["installed"] is False for s in services),
        "all_installed": bool(services) and all(s["installed"] for s in services),
    }
