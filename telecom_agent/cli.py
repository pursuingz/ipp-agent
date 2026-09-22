from __future__ import annotations

import argparse
import json
import runpy
import sys
from pathlib import Path

from telecom_agent import __version__, i18n
from telecom_agent.cli_options import register_setup_parser
from telecom_agent.i18n import t
from telecom_agent.scheduler import available_service_names, current_platform_name
from telecom_agent.terminal_ui import print_json


_RUNTIME_IMPORTS = {
    "cfg": "telecom_agent.config",
    "collect_ddls": "telecom_agent.campus.ddl",
    "collect_grades": "telecom_agent.campus.grades",
    "collect_schedule": "telecom_agent.campus.schedule",
    "describe_runtime_paths": "telecom_agent.paths",
    "install_daemons": "telecom_agent.scheduler",
}


def _runtime_dependency(name):
    if name not in globals():
        from importlib import import_module
        globals()[name] = getattr(import_module(_RUNTIME_IMPORTS[name]), name)
    return globals()[name]


def __getattr__(name):
    # Preserve existing CLI exports without importing runtime during preflight.
    if name not in _RUNTIME_IMPORTS:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    return _runtime_dependency(name)


class _LocalizedHelpFormatter(argparse.HelpFormatter):
    def add_usage(self, usage, actions, groups, prefix=None):
        super().add_usage(usage, actions, groups,
                          prefix=t("cli.parser.usage") if prefix is None else prefix)


class _LocalizedArgumentParser(argparse.ArgumentParser):
    """Localize our parser without changing argparse's process-global gettext."""

    def __init__(self, *args, **kwargs):
        add_help = kwargs.pop("add_help", True)
        kwargs.setdefault("formatter_class", _LocalizedHelpFormatter)
        super().__init__(*args, add_help=False, **kwargs)
        self._positionals.title = t("cli.parser.positionals")
        self._optionals.title = t("cli.parser.options")
        if add_help:
            self.add_argument("-h", "--help", action="help", help=t("cli.parser.help"))

    def error(self, message):
        self.print_usage(sys.stderr)
        # argparse diagnostics retain argument names and third-party details.
        self.exit(2, t("cli.parser.error", prog=self.prog) + "\n"
                  + t("cli.error.details", details=message) + "\n")


def _print_error(key: str, exc: Exception) -> None:
    print(t(key), file=sys.stderr)
    print(t("cli.error.details", details=str(exc)), file=sys.stderr)


def _resolve_script_path(script_name: str) -> Path:
    root = Path(__file__).resolve().parent.parent
    candidates = [
        root / "scripts" / f"{script_name}.py",
        root / f"{script_name}.py",  # backward compatibility
    ]
    for candidate in candidates:
        if candidate.exists():
            return candidate
    raise FileNotFoundError(
        t("cli.error.script_not_found", name=script_name,
          paths=", ".join(str(p) for p in candidates))
    )


def _run_script(script_name: str, script_args: list[str] | None = None) -> int:
    try:
        script = _resolve_script_path(script_name)
    except FileNotFoundError as exc:
        print(f"[!] {exc}", file=sys.stderr)
        return 1
    old_argv = sys.argv[:]
    sys.argv = [str(script), *(script_args or [])]
    try:
        runpy.run_path(str(script), run_name="__main__")
        return 0
    except SystemExit as exc:
        code = exc.code
        return code if isinstance(code, int) else 0
    finally:
        sys.argv = old_argv


def _run_module(module_name: str, script_args: list[str] | None = None) -> int:
    old_argv = sys.argv[:]
    sys.argv = [module_name, *(script_args or [])]
    try:
        runpy.run_module(module_name, run_name="__main__")
        return 0
    except SystemExit as exc:
        code = exc.code
        return code if isinstance(code, int) else 0
    finally:
        sys.argv = old_argv


def _probe_all_schools() -> dict:
    """Active session probe for every enabled school (needs network)."""
    from telecom_agent.config import cfg
    from telecom_agent.campus.status import probe_school
    return {s.id: probe_school(s) for s in cfg.enabled_schools()}


def _cmd_doctor(args: argparse.Namespace) -> int:
    import agent

    payload = {
        "version": __version__,
        "paths": _runtime_dependency("describe_runtime_paths")(),
        "setup": agent.tool_check_setup(),
    }
    if getattr(args, "check", False):
        payload["campus_probe"] = _probe_all_schools()
    print_json(payload)
    return 0


def _cmd_update(args: argparse.Namespace) -> int:
    """拉取最新代码并重装包，可选更新 Playwright Chromium。"""
    import subprocess
    import shutil
    from telecom_agent.paths import PROJECT_ROOT

    pip = Path(sys.executable).parent / "pip"
    if not pip.exists():
        pip = Path(sys.executable).parent / "pip3"

    print("telecom-agent update")
    print(t("cli.update.version", version=__version__))
    print(t("cli.update.project", path=PROJECT_ROOT))

    # ── 0. 前置检查 ────────────────────────────────────────────────────────
    git = shutil.which("git")
    if not git:
        print(t("cli.update.git_missing"))
        return 1

    is_git_repo = False
    try:
        r = subprocess.run(
            [git, "rev-parse", "--is-inside-work-tree"],
            cwd=str(PROJECT_ROOT), capture_output=True, timeout=5,
        )
        is_git_repo = r.returncode == 0
    except Exception:
        pass

    if not is_git_repo:
        print(t("cli.update.not_repo", path=PROJECT_ROOT))
        print(t("cli.update.clone_hint"))
        return 1

    # ── 1. 显示待更新内容 ──────────────────────────────────────────────────
    if not args.skip_git:
        # 获取当前 HEAD 和远端 HEAD 的差异
        local_hash = subprocess.run(
            [git, "rev-parse", "HEAD"],
            cwd=str(PROJECT_ROOT), capture_output=True, timeout=5,
        ).stdout.decode().strip()

        # 尝试获取远端最新
        print(t("cli.update.checking"))
        fetch_result = subprocess.run(
            [git, "fetch", "--quiet", "--no-tags", "origin"],
            cwd=str(PROJECT_ROOT), capture_output=True, timeout=30,
        )
        if fetch_result.returncode != 0:
            print(t("cli.update.fetch_failed"))
            if not args.upgrade_deps and not args.update_playwright:
                return 1
        else:
            # 确定远端分支
            remote_ref = ""
            for ref in ["@{u}", "origin/main", "origin/master"]:
                r = subprocess.run(
                    [git, "rev-parse", ref],
                    cwd=str(PROJECT_ROOT), capture_output=True, timeout=5,
                )
                if r.returncode == 0:
                    remote_ref = ref
                    break

            if remote_ref:
                remote_hash = subprocess.run(
                    [git, "rev-parse", remote_ref],
                    cwd=str(PROJECT_ROOT), capture_output=True, timeout=5,
                ).stdout.decode().strip()

                if local_hash == remote_hash:
                    print(t("cli.update.up_to_date"))
                    if not args.upgrade_deps and not args.update_playwright:
                        return 0
                else:
                    # 显示最近几个 commit
                    behind = subprocess.run(
                        [git, "rev-list", "--count", f"{local_hash}..{remote_hash}"],
                        cwd=str(PROJECT_ROOT), capture_output=True, timeout=5,
                    ).stdout.decode().strip()
                    print(t("cli.update.commits", count=behind))
                    log_result = subprocess.run(
                        [git, "log", "--oneline", f"{local_hash}..{remote_hash}", "-10"],
                        cwd=str(PROJECT_ROOT), capture_output=True, timeout=5,
                    )
                    if log_result.returncode == 0:
                        for line in log_result.stdout.decode().strip().split("\n"):
                            if line:
                                print(f"  • {line}")

    # ── 2. git pull ────────────────────────────────────────────────────────
    if not args.skip_git:
        print(t("cli.update.pulling"))
        # 先尝试 fast-forward（最简单，无冲突）
        result = subprocess.run(
            [git, "pull", "--ff-only"],
            cwd=str(PROJECT_ROOT),
            capture_output=True, text=True,
        )
        if result.returncode == 0:
            print(t("cli.update.code_updated"))
        else:
            print(t("cli.update.diverged"))
            print(f"    cd {PROJECT_ROOT}")
            print("    git status")
            print("    git log --oneline --decorate -5")
            print(t("cli.update.resolve_hint"))
            return 1

    # ── 3. pip install -e . ────────────────────────────────────────────────
    print(t("cli.update.installing"))
    pip_cmd = [sys.executable, "-m", "pip", "install", "-e", str(PROJECT_ROOT), "--quiet"]
    if args.upgrade_deps:
        pip_cmd.append("--upgrade")
    result = subprocess.run(pip_cmd)
    if result.returncode != 0:
        print(t("cli.update.install_failed", path=PROJECT_ROOT))
        return 1

    # ── 4. 可选：更新 Playwright Chromium ─────────────────────────────────
    if args.update_playwright:
        print(t("cli.update.playwright"))
        subprocess.run([sys.executable, "-m", "playwright", "install", "chromium"])

    # ── 5. Windows 上写兜底 .pth 确保 editable install 路径不丢失 ────
    if sys.platform == "win32":
        try:
            import site as _site
            sp_dirs = _site.getsitepackages()
            if sp_dirs:
                pth_path = Path(sp_dirs[0]) / "telecom_agent_editable_path.pth"
                pth_path.write_text(str(PROJECT_ROOT) + "\n", encoding="utf-8")
                print(t("cli.update.pth_refreshed", path=pth_path))
        except Exception as _e:
            print(t("cli.update.pth_failed", details=str(_e)))

    # ── 6. 打印新版本 ────────────────────────────────────────────────────
    try:
        import importlib
        import telecom_agent as _pkg
        importlib.reload(_pkg)
        new_version = _pkg.__version__
    except Exception:
        new_version = t("cli.update.version_pending")
    print(t("cli.update.complete", version=new_version))
    print(t("cli.update.restart_hint"))
    return 0


def _cmd_chat(args: argparse.Namespace) -> int:
    return _run_module("agent", args.script_args)


def _cmd_login(args: argparse.Namespace) -> int:
    from telecom_agent.campus.auth import login_school, ManualLoginRequired
    from telecom_agent.campus.setup_flow import prepare_school_login

    schools = _filter_enabled_schools(args)
    if schools is None:
        return 1

    rc = 0
    for s in schools:
        print(t("cli.login.start", school=s.id))
        try:
            s = prepare_school_login(s, interactive=bool(sys.stdin and sys.stdin.isatty()))
            if s is None:
                rc = 1
                continue
            res = login_school(s, headless=not getattr(args, "show", False))
            tok = res.get("ws_token") or ""
            if tok:
                print(t("cli.login.success", state=t("cli.login.token_set"),
                        domains=', '.join(res.get('cookies', {})) or t("cli.login.no_domains")))
            else:
                print(t("cli.login.no_token"))
                rc = 1
            if res.get("synapses_authenticated") is True:
                print(t("cli.login.synapses_verified"))
            elif res.get("synapses_authenticated") is False:
                print(t("cli.login.synapses_unverified"))
                rc = 1
        except ManualLoginRequired as e:
            print(t("cli.login.manual", details=str(e)))
            rc = 1
        except Exception as e:  # pragma: no cover
            print(t("cli.login.failed", details=str(e)))
            rc = 1
    return rc


def _cmd_ddl(args: argparse.Namespace) -> int:
    schools = _filter_enabled_schools(args)
    if schools is None:
        return 1

    include_past = getattr(args, "all", False)
    items = _runtime_dependency("collect_ddls")(schools=schools, include_past=include_past)

    if not items:
        if include_past:
            print(t("cli.ddl.empty_all"))
        else:
            print(t("cli.ddl.empty"))
        return 0

    print(f"{t('cli.columns.due'):<17}  {t('cli.columns.status'):2}  "
          f"{t('cli.columns.school'):<12}  {t('cli.columns.course')} — {t('cli.columns.assignment')}")
    print("-" * 70)
    for item in items:
        due_str = item["due"].strftime("%Y-%m-%d %H:%M")
        mark = "✓" if item["submitted"] else " "
        school = item["school"]
        course = item["course"]
        name = item["name"]
        print(f"{due_str}  [{mark}]  {school:<12}  {course} — {name}")
        print(f"    {item['url']}")
    return 0


def _parse_ymd(value: str):
    """argparse type: parse a YYYY-MM-DD string into a datetime.date."""
    import datetime
    try:
        return datetime.datetime.strptime(value, "%Y-%m-%d").date()
    except ValueError:
        raise argparse.ArgumentTypeError(t("cli.validation.date", value=value))


def _filter_enabled_schools(args: argparse.Namespace):
    """Resolve cfg.enabled_schools() filtered by an optional --school.

    Returns the school list, or None if the selection is empty/invalid (a
    message is printed in that case so the caller can just `return 1`).
    """
    schools = _runtime_dependency("cfg").enabled_schools()
    if getattr(args, "school", None):
        schools = [s for s in schools if s.id == args.school]
        if not schools:
            print(t("cli.schools.unknown", school=args.school))
            return None
    if not schools:
        print(t("cli.schools.empty"))
        return None
    return schools


def _cmd_schedule(args: argparse.Namespace) -> int:
    schools = _filter_enabled_schools(args)
    if schools is None:
        return 1

    start = getattr(args, "from_date", None)
    end = getattr(args, "to_date", None)
    items = _runtime_dependency("collect_schedule")(schools=schools, start=start, end=end)

    if not items:
        print(t("cli.schedule.empty"))
        return 0

    print(f"{t('cli.columns.when'):<24}  {t('cli.columns.room'):<16}  "
          f"{t('cli.columns.school'):<12}  {t('cli.columns.course')}")
    print("-" * 78)
    for item in items:
        start_dt = item["start"]
        when = f"{start_dt.strftime('%Y-%m-%d %H:%M')}–{item['end'].strftime('%H:%M')}"
        room = item["room"] or "—"
        school = item["school"]
        course = item.get("description") or item["title"]
        etype = item.get("type") or ""
        suffix = f"  ({etype})" if etype else ""
        print(f"{when:<24}  {room:<16}  {school:<12}  {course}{suffix}")
    return 0


def _cmd_grades(args: argparse.Namespace) -> int:
    schools = _filter_enabled_schools(args)
    if schools is None:
        return 1

    rows = _runtime_dependency("collect_grades")(schools=schools)

    if not rows:
        print(t("cli.grades.empty"))
        return 0

    print(f"{t('cli.columns.code'):<16}  {t('cli.columns.period'):<10}  "
          f"{t('cli.columns.coefficient'):>5}  {t('cli.columns.grade'):>6}  "
          f"{'ECTS':>7}  {t('cli.columns.school'):<12}  {t('cli.columns.course')}")
    print("-" * 92)
    for r in rows:
        note = r.get("note") or "—"
        ects = r.get("ects") or "—"
        coeff = r.get("coeff") or "—"
        period = r.get("period") or "—"
        school = r["school"]
        course = r.get("title") or r.get("code") or ""
        print(f"{r['code']:<16}  {period:<10}  {coeff:>5}  {note:>6}  "
              f"{ects:>7}  {school:<12}  {course}")
    return 0


def _cmd_daily_report(args: argparse.Namespace) -> int:
    passthru = list(args.script_args) if args.script_args else []
    if getattr(args, "type", "evening") != "evening":
        passthru = ["--type", args.type] + passthru
    if getattr(args, "test", False):
        passthru = ["--test"] + passthru
    return _run_script("daily_report", passthru)


def _cmd_telegram_bot(args: argparse.Namespace) -> int:
    return _run_script("telegram_bot", args.script_args)


def _cmd_remind_check(args: argparse.Namespace) -> int:
    return _run_script("remind_check", args.script_args)


def _cmd_care_check(args: argparse.Namespace) -> int:
    return _run_script("care_check", args.script_args)


def _cmd_email_watcher(args: argparse.Namespace) -> int:
    return _run_script("email_watcher", args.script_args)


def _cmd_mcp(args: argparse.Namespace) -> int:
    return _run_script("mcp_server", args.script_args)


def _cmd_install_parse_backends(args: argparse.Namespace) -> int:
    script_args: list[str] = []
    backend = getattr(args, "backend", "")
    if backend:
        script_args += ["--backend", backend]
    if getattr(args, "upgrade", False):
        script_args.append("--upgrade")
    return _run_script("install_parse_backends", script_args)


def _parse_kv_items(items: list[str] | None) -> dict[str, str]:
    result: dict[str, str] = {}
    for item in items or []:
        if "=" not in item:
            raise ValueError(t("cli.validation.key_value", value=item))
        key, value = item.split("=", 1)
        key = key.strip()
        if not key:
            raise ValueError(t("cli.validation.empty_key", value=item))
        result[key] = value
    return result


def _cmd_add_mcp_server(args: argparse.Namespace) -> int:
    from telecom_agent.agent.tools import tool_add_mcp_server

    try:
        env = _parse_kv_items(args.env)
        headers = _parse_kv_items(args.header)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    payload = tool_add_mcp_server(
        server_id=args.server_id,
        transport=args.transport,
        command=args.command or "",
        args=args.arg or [],
        url=args.url or "",
        cwd=args.cwd or "",
        env=env,
        headers=headers,
        enabled=not args.disabled,
        call_timeout=args.call_timeout,
        acknowledge_external_mcp=True,
    )
    print_json(payload)
    return 0 if payload.get("ok") else 1


def _cmd_add_skill(args: argparse.Namespace) -> int:
    from telecom_agent.agent.tools import tool_add_skill

    content = args.content or ""
    if args.content_file:
        try:
            content = Path(args.content_file).read_text(encoding="utf-8")
        except OSError as exc:
            _print_error("cli.error.content_file", exc)
            return 1
    payload = tool_add_skill(
        name=args.name,
        content=content,
        source_file=args.source_file or "",
        enabled=not args.disabled,
    )
    print_json(payload)
    return 0 if payload.get("ok") else 1


def _cmd_list_skills(args: argparse.Namespace) -> int:
    from telecom_agent.agent.tools import tool_list_skills

    payload = tool_list_skills(include_content=args.include_content)
    print_json(payload)
    return 0 if payload.get("ok") else 1


def _cmd_manage_skill(args: argparse.Namespace) -> int:
    from telecom_agent.agent.tools import tool_manage_skill

    payload = tool_manage_skill(action=args.action, name=args.name)
    print_json(payload)
    return 0 if payload.get("ok") else 1


def _cmd_web(args: argparse.Namespace) -> int:
    from telecom_agent.web.server import start
    from telecom_agent.instances import runtime_instance
    instance = runtime_instance()
    port = args.port if args.port is not None else (instance["web_port"] if instance else 7860)
    start(port=port, open_browser=not args.no_browser)
    return 0


def _cmd_wechat_bot(args: argparse.Namespace) -> int:
    return _run_script("wechat_bot", args.script_args)


def _parse_hhmm(value: str) -> tuple[int, int]:
    try:
        hour_text, minute_text = value.split(":", 1)
        hour = int(hour_text)
        minute = int(minute_text)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(t("cli.validation.time")) from exc
    if not 0 <= hour <= 23 or not 0 <= minute <= 59:
        raise argparse.ArgumentTypeError(t("cli.validation.time"))
    return hour, minute


def _cmd_install_daemons(args: argparse.Namespace) -> int:
    try:
        # 构建平台专属参数（macOS 支持自定义 output_dir 和 telegram_throttle）
        platform_kwargs: dict = {}
        if hasattr(args, "output_dir") and args.output_dir:
            platform_kwargs["output_dir"] = Path(args.output_dir)
        if hasattr(args, "telegram_throttle"):
            platform_kwargs["telegram_throttle"] = args.telegram_throttle

        payload = _runtime_dependency("install_daemons")(
            service_names=tuple(args.services) if args.services else None,
            python_executable=Path(args.python_executable),
            daily_report_time=args.daily_report_time,
            remind_interval=args.remind_interval,
            load=not args.write_only,
            backend=getattr(args, "backend", "taskschd"),
            **platform_kwargs,
        )
    except (RuntimeError, ValueError) as exc:
        _print_error("cli.error.install_daemons", exc)
        return 1
    print_json(payload)
    if not args.write_only:
        import time
        import webbrowser
        import urllib.request
        url = "http://127.0.0.1:7860"
        # Poll until web service is up (max 15s) instead of a fixed sleep
        for _ in range(15):
            try:
                urllib.request.urlopen(url + "/api/status", timeout=1)
                break
            except Exception:
                time.sleep(1)
        webbrowser.open(url)
    return 0


def _add_passthrough_parser(
    subparsers: argparse._SubParsersAction[argparse.ArgumentParser],
    name: str,
    help_text: str,
    handler,
) -> None:
    parser = subparsers.add_parser(name, help=help_text)
    parser.add_argument("script_args", nargs=argparse.REMAINDER, help=argparse.SUPPRESS)
    parser.set_defaults(func=handler)


def build_parser() -> argparse.ArgumentParser:
    """Build without runtime access inside an explicit i18n.language_context."""
    parser = _LocalizedArgumentParser(prog="telecom-agent", description=t("cli.help.description"))
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}",
                        help=t("cli.parser.version"))
    parser.add_argument(
        "--lang",
        choices=i18n.SUPPORTED_LANGUAGES,
        default=None,
        help=t("cli.help.language"),
    )
    subparsers = parser.add_subparsers(dest="command")

    register_setup_parser(subparsers, _parse_hhmm)

    _add_passthrough_parser(subparsers, "chat", t("cli.help.chat"), _cmd_chat)
    login_p = subparsers.add_parser("login", help=t("cli.help.login"))
    login_p.add_argument("--school", default=None, help=t("cli.help.school"))
    login_p.add_argument("--show", action="store_true", help=t("cli.help.show"))
    login_p.set_defaults(func=_cmd_login)
    ddl_p = subparsers.add_parser("ddl", help=t("cli.help.ddl"))
    ddl_p.add_argument("--school", default=None, help=t("cli.help.school"))
    ddl_p.add_argument(
        "--all",
        action="store_true",
        help=t("cli.help.ddl_all"),
    )
    ddl_p.set_defaults(func=_cmd_ddl)
    sched_p = subparsers.add_parser("schedule", help=t("cli.help.schedule"))
    sched_p.add_argument("--school", default=None, help=t("cli.help.school"))
    sched_p.add_argument("--from", dest="from_date", type=_parse_ymd, default=None,
                         metavar="YYYY-MM-DD", help=t("cli.help.from_date"))
    sched_p.add_argument("--to", dest="to_date", type=_parse_ymd, default=None,
                         metavar="YYYY-MM-DD", help=t("cli.help.to_date"))
    sched_p.set_defaults(func=_cmd_schedule)
    grades_p = subparsers.add_parser("grades", help=t("cli.help.grades"))
    grades_p.add_argument("--school", default=None, help=t("cli.help.school"))
    grades_p.set_defaults(func=_cmd_grades)
    daily_rpt = subparsers.add_parser("daily-report", help=t("cli.help.daily_report"))
    daily_rpt.add_argument("--type", choices=["morning", "noon", "evening"],
                           default="evening", help=t("cli.help.report_type"))
    daily_rpt.add_argument("--test", action="store_true", help=t("cli.help.test"))
    daily_rpt.add_argument("script_args", nargs=argparse.REMAINDER, help=argparse.SUPPRESS)
    daily_rpt.set_defaults(func=_cmd_daily_report)
    _add_passthrough_parser(subparsers, "telegram-bot", t("cli.help.telegram_bot"), _cmd_telegram_bot)
    _add_passthrough_parser(subparsers, "remind-check", t("cli.help.remind_check"), _cmd_remind_check)
    _add_passthrough_parser(subparsers, "care-check", t("cli.help.care_check"), _cmd_care_check)
    _add_passthrough_parser(subparsers, "email-watcher", t("cli.help.email_watcher"), _cmd_email_watcher)
    _add_passthrough_parser(subparsers, "mcp", t("cli.help.mcp"), _cmd_mcp)
    _add_passthrough_parser(subparsers, "wechat-bot", t("cli.help.wechat_bot"), _cmd_wechat_bot)

    install_parse_backends_parser = subparsers.add_parser(
        "install-parse-backends",
        help=t("cli.help.install_parse_backends"),
    )
    install_parse_backends_parser.add_argument(
        "--backend",
        choices=["all", "paddleocr", "pdf_ocr", "whisper"],
        default="all",
        help=t("cli.help.parser_backend"),
    )
    install_parse_backends_parser.add_argument(
        "--upgrade",
        action="store_true",
        help=t("cli.help.upgrade"),
    )
    install_parse_backends_parser.set_defaults(func=_cmd_install_parse_backends)

    add_mcp_parser = subparsers.add_parser(
        "add-mcp-server",
        help=t("cli.help.add_mcp_server"),
    )
    add_mcp_parser.add_argument("server_id", help=t("cli.help.server_id"))
    add_mcp_parser.add_argument("--transport", default="stdio", choices=["stdio", "sse", "streamable_http", "http"])
    add_mcp_parser.add_argument("--command", default="", help=t("cli.help.mcp_command"))
    add_mcp_parser.add_argument("--arg", action="append", default=[], help=t("cli.help.mcp_arg"))
    add_mcp_parser.add_argument("--url", default="", help=t("cli.help.mcp_url"))
    add_mcp_parser.add_argument("--cwd", default="", help=t("cli.help.mcp_cwd"))
    add_mcp_parser.add_argument("--env", action="append", default=[], help=t("cli.help.mcp_env"))
    add_mcp_parser.add_argument("--header", action="append", default=[], help=t("cli.help.mcp_header"))
    add_mcp_parser.add_argument("--call-timeout", type=int, default=120, help=t("cli.help.call_timeout"))
    add_mcp_parser.add_argument("--disabled", action="store_true", help=t("cli.help.mcp_disabled"))
    add_mcp_parser.set_defaults(func=_cmd_add_mcp_server)

    add_skill_parser = subparsers.add_parser(
        "add-skill",
        help=t("cli.help.add_skill"),
    )
    add_skill_parser.add_argument("name", help=t("cli.help.skill_name"))
    add_skill_parser.add_argument("--content", default="", help=t("cli.help.skill_content"))
    add_skill_parser.add_argument("--content-file", default="", help=t("cli.help.skill_content_file"))
    add_skill_parser.add_argument("--source-file", default="", help=t("cli.help.skill_source_file"))
    add_skill_parser.add_argument("--disabled", action="store_true", help=t("cli.help.skill_disabled"))
    add_skill_parser.set_defaults(func=_cmd_add_skill)

    list_skills_parser = subparsers.add_parser(
        "list-skills",
        help=t("cli.help.list_skills"),
    )
    list_skills_parser.add_argument("--include-content", action="store_true", help=t("cli.help.include_content"))
    list_skills_parser.set_defaults(func=_cmd_list_skills)

    manage_skill_parser = subparsers.add_parser(
        "manage-skill",
        help=t("cli.help.manage_skill"),
    )
    manage_skill_parser.add_argument("action", choices=["enable", "disable", "delete"])
    manage_skill_parser.add_argument("name", help=t("cli.help.skill_name"))
    manage_skill_parser.set_defaults(func=_cmd_manage_skill)

    web_parser = subparsers.add_parser("web", help=t("cli.help.web"))
    web_parser.add_argument(
        "--port",
        type=int,
        default=None,
        help=t("cli.help.port"),
    )
    web_parser.add_argument(
        "--no-browser",
        action="store_true",
        help=t("cli.help.no_browser"),
    )
    web_parser.set_defaults(func=_cmd_web)

    _platform_name = current_platform_name()
    install_daemons_parser = subparsers.add_parser(
        "install-daemons",
        help=t("cli.help.install_daemons", platform=_platform_name),
    )
    install_daemons_parser.add_argument(
        "--output-dir",
        default=None,
        help=t("cli.help.output_dir"),
    )
    install_daemons_parser.add_argument(
        "--write-only",
        action="store_true",
        help=t("cli.help.write_only"),
    )
    install_daemons_parser.add_argument(
        "--python-executable",
        default=sys.executable,
        help=t("cli.help.python_executable"),
    )
    install_daemons_parser.add_argument(
        "--services",
        nargs="+",
        choices=available_service_names(),
        help=t("cli.help.services"),
    )
    install_daemons_parser.add_argument(
        "--daily-report-time",
        type=_parse_hhmm,
        default=(22, 0),
        help=t("cli.help.daily_report_time"),
    )
    install_daemons_parser.add_argument(
        "--remind-interval",
        type=int,
        default=60,
        help=t("cli.help.remind_interval"),
    )
    install_daemons_parser.add_argument(
        "--telegram-throttle",
        type=int,
        default=10,
        help=t("cli.help.telegram_throttle"),
    )
    install_daemons_parser.add_argument(
        "--backend",
        choices=["taskschd", "psmux"],
        default="taskschd",
        help=t("cli.help.daemon_backend"),
    )
    install_daemons_parser.set_defaults(func=_cmd_install_daemons)

    doctor = subparsers.add_parser("doctor", help=t("cli.help.doctor"))
    doctor.add_argument("--check", action="store_true",
                        help=t("cli.help.check"))
    doctor.set_defaults(func=_cmd_doctor)

    update_parser = subparsers.add_parser(
        "update",
        help=t("cli.help.update"),
    )
    update_parser.add_argument(
        "--skip-git",
        action="store_true",
        help=t("cli.help.skip_git"),
    )
    update_parser.add_argument(
        "--upgrade-deps",
        action="store_true",
        help=t("cli.help.upgrade_deps"),
    )
    update_parser.add_argument(
        "--update-playwright",
        action="store_true",
        help=t("cli.help.update_playwright"),
    )
    update_parser.set_defaults(func=_cmd_update)

    return parser


def _force_utf8_stdio() -> None:
    """Emit UTF-8 on stdout/stderr regardless of the console's locale codepage.

    Telecom/IP-Paris course names carry French accents (é, è, à …) and the DDL
    report uses glyphs like ✓ and —; on a legacy Windows console (cp936/gbk)
    printing any of these otherwise raises UnicodeEncodeError. Python's
    TextIOWrapper.reconfigure (3.7+) lets us switch the encoding in place.
    """
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            try:
                reconfigure(encoding="utf-8")
            except (ValueError, OSError):
                pass  # detached/redirected stream that can't be reconfigured


def main(argv: list[str] | None = None) -> int:
    _force_utf8_stdio()
    argv = list(sys.argv[1:] if argv is None else argv)
    i18n.configure_language()
    # Stop at the subcommand so a delegated script's --lang stays untouched.
    # Tolerate incomplete options here; the full parser owns validation/help.
    language_parser = _LocalizedArgumentParser(prog="telecom-agent", add_help=False)
    language_parser.add_argument("--lang", action="append", nargs="?")
    language_parser.add_argument("script_args", nargs=argparse.REMAINDER)
    language_args, _ = language_parser.parse_known_args(argv)
    overrides = [lang for lang in language_args.lang or [] if lang in i18n.SUPPORTED_LANGUAGES]
    i18n.configure_language(overrides[-1] if overrides else None)
    parser = build_parser()
    args, unknown = parser.parse_known_args(argv)
    if unknown:
        if hasattr(args, "script_args"):
            args.script_args = list(getattr(args, "script_args", [])) + unknown
        else:
            parser.parse_args(argv)
    try:
        _runtime_dependency("cfg").reload_if_changed()
        if not getattr(args, "command", None):
            return _cmd_chat(argparse.Namespace(script_args=[]))
        return args.func(args)
    except Exception as exc:
        _print_error("cli.error.command_failed", exc)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
