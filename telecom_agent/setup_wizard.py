from __future__ import annotations

import argparse
import asyncio
import importlib
import shutil
import subprocess
import sys
import webbrowser
from pathlib import Path

from telecom_agent import i18n
from telecom_agent.i18n import t
from telecom_agent.scheduler import (
    available_service_names,
    install_daemons,
)
# macOS launchd 专属功能（plist 状态查询）按需导入
def _get_launchd_state_checker():
    """延迟导入 macOS launchd 状态查询，在非 macOS 平台返回 None。"""
    if sys.platform == "darwin":
        try:
            from telecom_agent.scheduler.launchd import status as _launchd_status
            return _launchd_status
        except ImportError:
            pass
    return None
from telecom_agent.paths import (
    AGENT_CONFIG_PATH,
    CONFIG_PATH,
    ENV_PATH,
    atomic_write_json,
    describe_runtime_paths,
)
from telecom_agent.terminal_ui import print_bullets, print_json, print_key_value, print_rule, print_status


def _print_header(title: str) -> None:
    print_rule(title)


def _confirm(prompt: str, default: bool, assume_yes: bool) -> bool:
    if assume_yes or not sys.stdin.isatty():
        answer = t("setup.control.yes" if default else "setup.control.no")
        print(f"{prompt} [{answer}]")
        return default

    suffix = t("setup.confirm.default_yes" if default else "setup.confirm.default_no")
    while True:
        raw = input(f"{prompt} {suffix} ").strip().lower()
        if not raw:
            return default
        if raw in {"y", "yes", "o", "oui", "是", "好", "好的", "可以"}:
            return True
        if raw in {"n", "no", "non", "否", "不", "不要"}:
            return False
        print(t("setup.confirm.invalid"))


def _print_check(label: str, ok: bool, detail: str = "") -> None:
    print_status(label, ok, detail)


def _dependency_checks() -> tuple[list[dict[str, object]], list[str]]:
    checks = [
        ("playwright", "playwright.sync_api", t("setup.dependency.browser"), True),
        ("python-dotenv", "dotenv", t("setup.dependency.env"), True),
        ("browser-cookie3", "browser_cookie3", t("setup.dependency.cookies"), False),
    ]

    results: list[dict[str, object]] = []
    fatal_errors: list[str] = []
    for name, module_name, purpose, required in checks:
        try:
            importlib.import_module(module_name)
            results.append({"name": name, "ok": True, "detail": purpose, "required": required})
        except Exception as exc:
            detail = t("setup.dependency.import_failed", purpose=purpose, error=exc)
            results.append({"name": name, "ok": False, "detail": detail, "required": required})
            if required:
                fatal_errors.append(f"{name}: {detail}")

    if sys.platform == "darwin":
        launchctl_path = shutil.which("launchctl")
        ok = bool(launchctl_path)
        results.append(
            {
                "name": "launchctl",
                "ok": ok,
                "detail": launchctl_path or t("setup.dependency.launchctl_missing"),
                "required": True,
            }
        )
        if not ok:
            fatal_errors.append(f"launchctl: {t('setup.dependency.launchctl_missing')}")

    return results, fatal_errors


def _check_playwright_chromium() -> dict[str, object]:
    try:
        from playwright.async_api import async_playwright
    except Exception as exc:
        return {"ok": False, "detail": t("setup.playwright.import_failed", error=exc), "path": None}

    async def find_executable() -> Path:
        # Await driver initialization before reading a local property and closing.
        async with async_playwright() as playwright:
            return Path(playwright.chromium.executable_path)

    probe = find_executable()
    try:
        executable = asyncio.run(probe)
        return {
            "ok": executable.exists(),
            "detail": str(executable),
            "path": str(executable),
        }
    except Exception as exc:
        return {"ok": False, "detail": t("setup.playwright.check_failed", error=exc), "path": None}
    finally:
        # asyncio.run can reject the call before starting the coroutine.
        probe.close()


def _install_playwright_chromium() -> bool:
    command = [sys.executable, "-m", "playwright", "install", "chromium"]
    print(t("setup.running", command=" ".join(command)))
    result = subprocess.run(command)
    return result.returncode == 0


def _doctor_status() -> dict:
    import agent

    return agent.tool_check_setup()


def _print_runtime_summary() -> None:
    paths = describe_runtime_paths()
    print_key_value(t("setup.runtime.data"), paths["data_dir"])
    print_key_value(t("setup.runtime.agent"), paths["agent_config_path"])
    print_key_value(t("setup.runtime.config"), paths["config_path"])
    print_key_value(t("setup.runtime.env"), paths["env_path"])


def _agent_config_status() -> dict[str, object]:
    import agent

    cfg = agent.load_agent_config()
    return {
        "configured": bool(cfg.get("api_key") and cfg.get("model")),
        "base_url": cfg.get("base_url") or None,
        "model": cfg.get("model") or None,
    }


def _cli_agent_updates(args: argparse.Namespace) -> dict[str, str]:
    return {
        "base_url": args.llm_base_url or "",
        "api_key": args.llm_api_key or "",
        "model": args.llm_model or "",
    }


def _test_llm_connection(base_url: str, api_key: str, model: str) -> tuple[bool, str]:
    """
    发一条极短的请求验证 LLM API 是否可用。
    返回 (ok, error_message)；ok=True 表示连通。
    """
    import os as _os
    # 确保 base_url 有协议头
    _url = base_url.strip().rstrip("/")
    if _url and not _url.startswith(("http://", "https://")):
        return False, t("setup.llm.invalid_url", url=_url)
    if not api_key.strip():
        return False, t("setup.llm.empty_key")
    if not model.strip():
        return False, t("setup.llm.empty_model")

    try:
        from openai import OpenAI as _OpenAI
        _client = _OpenAI(
            api_key=api_key.strip(),
            base_url=_url or None,
        )
        _client.chat.completions.create(
            model=model.strip(),
            messages=[{"role": "user", "content": "hi"}],
            max_tokens=16,  # >1 so reasoning models (deepseek-v4-flash/pro) don't 400 on the probe
            timeout=15,
        )
        return True, ""
    except Exception as e:
        err = str(e)
        # 简化常见错误信息
        if "Connection error" in err or "UnsupportedProtocol" in err or "missing an 'http" in err:
            return False, t("setup.llm.connection_error", url=_url or "https://api.openai.com/v1")
        if "401" in err or "unauthorized" in err.lower() or "invalid api key" in err.lower() or "authentication" in err.lower():
            return False, t("setup.llm.invalid_key")
        if "404" in err and "model" in err.lower():
            return False, t("setup.llm.model_missing", model=model)
        if "timeout" in err.lower() or "timed out" in err.lower():
            return False, t("setup.llm.timeout")
        return False, t("setup.llm.test_error")


def _apply_agent_config_updates(updates: dict[str, str]) -> dict[str, str] | None:
    if not any(updates.values()):
        return None

    import agent

    current = agent.load_agent_config()
    saved = {
        "base_url": updates["base_url"] or current.get("base_url") or "https://api.deepseek.com",
        "api_key": updates["api_key"] or current.get("api_key") or "",
        "model": updates["model"] or current.get("model") or "deepseek-v4-flash",
    }
    atomic_write_json(AGENT_CONFIG_PATH, saved)
    return saved


def _read_secret(prompt: str) -> str:
    import getpass

    if sys.stdin.isatty():
        return getpass.getpass(prompt)
    return input(prompt)


def _cli_credential_updates(args: argparse.Namespace) -> dict[str, str]:
    return {
        "school_username": args.school_username or "",
        "school_password": "",
        "email_username": args.email_username or "",
        "email_password": "",
    }


def _collect_credential_updates(args: argparse.Namespace, status: dict) -> dict[str, str]:
    updates = _cli_credential_updates(args)
    if args.skip_credential_prompts or args.assume_yes or not sys.stdin.isatty():
        return updates
    updates["school_username"] = input(t("setup.credentials.school_username")).strip()
    if updates["school_username"]:
        updates["school_password"] = _read_secret(t("setup.credentials.school_password")).strip()
    updates["email_username"] = input(t("setup.credentials.email_username")).strip()
    if updates["email_username"]:
        updates["email_password"] = _read_secret(t("setup.credentials.email_password")).strip()
    return updates


def _apply_credential_updates(updates: dict[str, str]) -> dict[str, object] | None:
    if not any(updates.values()):
        return None
    from telecom_agent.campus.accounts import save_account

    save_account("telecom-paris", **updates)
    labels = {
        "school_username": "tools.credentials.school_username",
        "school_password": "tools.credentials.school_password",
        "email_username": "tools.credentials.email_username",
        "email_password": "tools.credentials.email_password",
    }
    return {"success": True, "saved": [t(labels[key]) for key, value in updates.items() if value]}


def _maybe_create_skeleton_config() -> None:
    from telecom_agent.campus.accounts import ensure_default_schools

    ensure_default_schools()


def _print_setup_status(status: dict, chromium_status: dict | None = None) -> None:
    from telecom_agent.campus.accounts import campus_readiness, school_choices

    agent_status = status.get("agent") or _agent_config_status()
    agent_detail = agent_status.get("model") or str(AGENT_CONFIG_PATH)
    if agent_status.get("configured") and agent_status.get("base_url"):
        agent_detail = f"{agent_status['model']} @ {agent_status['base_url']}"
    _print_check(t("setup.llm.config"), bool(agent_status.get("configured")), str(agent_detail))
    _print_check("config.json", status["config_file_exists"], str(CONFIG_PATH))
    for row in campus_readiness()["schools"]:
        ready = row["supported"] and row["services_configured"] and row["credentials_configured"]
        _print_check(t("onboarding.ready.school", school=row["id"]), ready,
                     t("onboarding.ready.local" if ready else "onboarding.ready.incomplete"))
    if chromium_status is not None:
        _print_check(t("setup.playwright.browser"), bool(chromium_status["ok"]), str(chromium_status["detail"]))
    for row in school_choices():
        if row["id"] == "telecom-paris" or row["email_configured"] or row["account_configured"]:
            if not row["supported"] and (row["email_configured"] or row["account_configured"]):
                print(t("onboarding.saved_pending", name=row["name"]))
            detail = t("onboarding.ready.email_saved" if row["email_configured"] else "onboarding.ready.email_missing")
            _print_check(t("onboarding.ready.email", school=row["name"]), row["email_configured"], detail)


def _build_recommendations(status: dict, chromium_status: dict | None = None) -> list[str]:
    from telecom_agent.campus.accounts import campus_readiness

    recommendations: list[str] = []
    if not status["agent"]["configured"]:
        recommendations.append(t("setup.recommendation.llm", path=AGENT_CONFIG_PATH))
    campus = campus_readiness()
    if not campus["schools"]:
        recommendations.append(t("onboarding.ready.no_school"))
    for row in campus["schools"]:
        if not (row["supported"] and row["services_configured"] and row["credentials_configured"]):
            recommendations.append(t("onboarding.ready.school_missing", school=row["id"]))
    if chromium_status is not None and not chromium_status["ok"]:
        recommendations.append(t("onboarding.ready.browser"))
    return recommendations


def _print_outcome_summary(status: dict, chromium_status: dict, *, say=print,
                           outcomes: dict | None = None, instance: dict | None = None) -> None:
    from telecom_agent.campus.accounts import campus_readiness, school_choices
    from telecom_agent.setup_features import service_name

    say(t("setup.finish.summary"))
    pending = (outcomes or {}).get("pending", bool((instance or {}).get("pending_services")))
    if pending:
        say(t("instances.pending_tasks"))
        if outcomes is not None:
            outcomes["pending_warned"] = True
    configured = (status.get("agent") or {}).get("configured")
    model_state = "saved" if configured is True else "missing" if configured is False else "unknown"
    say(t(f"setup.summary.model_{model_state}"))
    schools = campus_readiness()["schools"]
    if not schools:
        say(t("onboarding.ready.no_school"))
    campus_ready = bool(schools) and chromium_status["ok"]
    for row in schools:
        ready = row["supported"] and row["services_configured"] and row["credentials_configured"]
        campus_ready = campus_ready and ready
        say(t("onboarding.ready.school", school=row["id"]) + ": " +
            t("onboarding.ready.local" if ready else "onboarding.ready.incomplete"))
    for row in school_choices():
        if not row["supported"] and (row["email_configured"] or row["account_configured"]):
            say(t("onboarding.saved_pending", name=row["name"]))
        if row["email_configured"]:
            say(t("onboarding.ready.email", school=row["name"]) + ": " + t("onboarding.ready.email_saved"))
    if campus_ready:
        say(t("setup.summary.campus_login"))
    if not chromium_status["ok"]:
        _print_check(t("setup.playwright.browser"), False, str(chromium_status["detail"]))
    groups: dict[str, list[str]] = {}
    for name, key in (outcomes or {}).get("services", {}).items():
        groups.setdefault(key, []).append(service_name(name))
    if groups:
        say(t("setup.summary.background", states="; ".join(
            t("instances.service_done", name=", ".join(names), state=t(key))
            for key, names in groups.items())))
    elif (outcomes or {}).get("unchecked"):
        say(t("setup.summary.background_unchecked"))
    else:
        say(t("setup.services.unchanged"))


def _ready_for_daemons(status: dict) -> bool:
    import os
    has_runtime_inputs = any(
        [
            bool(os.environ.get("SCHOOL_TELECOM_PARIS_USERNAME", "").strip()),
            bool(os.environ.get("EMAIL_USERNAME", "").strip()),
        ]
    )
    return status["config_file_exists"] and has_runtime_inputs


def _install_background_services(args: argparse.Namespace) -> dict[str, object]:
    """跨平台安装后台服务，调用统一调度层。"""
    platform_kwargs: dict = {}
    if hasattr(args, "output_dir") and args.output_dir:
        platform_kwargs["output_dir"] = Path(args.output_dir)
    if hasattr(args, "telegram_throttle"):
        platform_kwargs["telegram_throttle"] = args.telegram_throttle
    return install_daemons(
        service_names=tuple(args.services) if args.services else None,
        python_executable=Path(args.python_executable),
        daily_report_time=args.daily_report_time,
        remind_interval=args.remind_interval,
        load=not args.write_daemons_only,
        **platform_kwargs,
    )


def _daemon_state(args: argparse.Namespace) -> dict[str, object]:
    """查询当前平台后台服务安装状态。"""
    from telecom_agent.scheduler import daemon_status
    platform_kwargs: dict = {}
    if hasattr(args, "output_dir") and args.output_dir:
        platform_kwargs["output_dir"] = Path(args.output_dir)
    result = daemon_status(
        service_names=tuple(args.services) if args.services else None,
        **platform_kwargs,
    )
    services = result.get("services", [])
    return {
        "services": services,
        "existing": [s for s in services if s.get("installed")],
        "missing":  [s for s in services if not s.get("installed")],
        "all_present": result.get("all_installed", False),
    }


# 向后兼容别名（供 SetupConversation 内部使用）
_install_launchd = _install_background_services
_launchd_state   = _daemon_state


def _maybe_install_background_services(args: argparse.Namespace, status: dict) -> bool:
    if args.skip_launchd:
        return False
    from telecom_agent.instances import runtime_instance
    instance = runtime_instance()
    if instance:
        from telecom_agent.setup_features import configure_services
        configure_services(instance, args)
        return False

    ready = _ready_for_daemons(status)
    if not ready:
        print(t("setup.services.incomplete"))

    platform_label = t("setup.services.macos" if sys.platform == "darwin" else "setup.services.label")
    if not _confirm(t("setup.services.confirm", services=platform_label), ready, args.assume_yes):
        return False

    try:
        payload = _install_background_services(args)
    except RuntimeError as exc:
        print(t("setup.services.failed", error=exc))
        return False

    output_dir = payload.get("output_dir") or payload.get("unit_dir") or ""
    if output_dir:
        print(t("setup.services.installed", path=output_dir))
    for service in payload.get("services", []):
        name = service.get("name") or service.get("task_name") or service.get("unit_name") or ""
        path = service.get("plist_path") or service.get("service_path") or service.get("task_name") or ""
        print(f"  - {name} -> {path}")

    # Wait for web service to come up, then open browser
    import time
    import webbrowser
    import urllib.request
    url = "http://127.0.0.1:7860"
    print(t("setup.services.wait_web", url=url))
    for _ in range(15):
        try:
            urllib.request.urlopen(url + "/api/status", timeout=1)
            break
        except Exception:
            time.sleep(1)
    webbrowser.open(url)
    return True


def _run_automatic_setup(args: argparse.Namespace) -> int:
    print(t("setup.automatic.title"))
    print(t("setup.dependency.checking"))
    dependency_results, fatal_errors = _dependency_checks()
    for result in dependency_results:
        if not result["ok"]:
            _print_check(str(result["name"]), False, str(result["detail"]))
    if fatal_errors:
        print("\n" + t("setup.dependency.blocked"))
        for item in fatal_errors:
            print("  -", item)
        print(t("setup.dependency.reinstall"))
        return 1

    chromium_status = _check_playwright_chromium()
    if not chromium_status["ok"]:
        _print_check(t("setup.playwright.browser"), False, str(chromium_status["detail"]))
    if not chromium_status["ok"] and not args.skip_playwright_install:
        print(t("setup.playwright.installing"))
        if not _install_playwright_chromium():
            print(t("setup.playwright.install_failed"))
            return 1
        chromium_status = _check_playwright_chromium()
        if not chromium_status["ok"]:
            _print_check(t("setup.playwright.browser"), False, str(chromium_status["detail"]))
            print(t("setup.playwright.still_missing"))
            return 1

    from telecom_agent.instances import runtime_instance
    from telecom_agent.setup_features import configure_services, show_feature_checks
    instance = runtime_instance()
    if instance:
        show_feature_checks(instance)
    agent_save = _apply_agent_config_updates(_cli_agent_updates(args))
    if agent_save:
        print(t("setup.llm.saved_cli", model=agent_save["model"], url=agent_save["base_url"]))
    status = _doctor_status()
    updates = _collect_credential_updates(args, status)
    save_result = _apply_credential_updates(updates)
    if save_result:
        print(t("setup.credentials.saved", fields=", ".join(save_result.get("saved", [])) or t("setup.credentials.nothing_new")))
    elif args.skip_credential_prompts and any(updates.values()):
        print(t("setup.credentials.applied_cli"))
    _maybe_create_skeleton_config()
    status = _doctor_status()
    outcomes: dict = {}
    if instance:
        automatic_args = argparse.Namespace(**{**vars(args), "assume_yes": True})
        configure_services(instance, automatic_args, outcomes=outcomes)
    else:
        _maybe_install_background_services(args, status)
        outcomes["unchecked"] = not args.skip_launchd
    _print_outcome_summary(status, chromium_status, outcomes=outcomes, instance=instance)
    print("\n" + t("setup.automatic.finished"))
    from telecom_agent.campus.setup_flow import later_configuration

    later_configuration()
    return 0


def _classify_reply(raw: str) -> str:
    text = raw.strip().casefold()
    if not text:
        return "empty"
    # Match whole controls so usernames, model names and pasted keys stay intact.
    control = text.rstrip(".!。！~～ ")
    controls = {
        "quit": {"退出", "结束", "取消", "quit", "exit", "cancel", "quitter", "annuler", "arrêter", "arreter"},
        "help": {"帮助", "help", "怎么用", "能做什么", "命令", "aide"},
        "status": {"状态", "体检", "summary", "status", "doctor", "检查", "état", "etat", "statut", "bilan"},
        "skip": {"跳过", "先不", "稍后", "later", "skip", "不用", "不要", "不需要", "不了", "不", "否", "no", "n", "non", "passer", "ignorer", "plus tard"},
        "yes": {"继续", "继续启动", "开始", "安装", "执行", "导入", "保存", "打开", "可以", "好的", "好", "行", "嗯", "对", "是", "yes", "y", "ok", "okay", "sure", "continue", "go", "yep", "yeah", "oui", "o", "continuer", "démarrer", "demarrer", "installer", "d'accord"},
    }
    for intent, words in controls.items():
        if control in words:
            return intent
    if text.endswith(("?", "？")) or text.startswith(("为什么", "为何", "怎么", "什么", "why ", "how ", "what ", "where ", "pourquoi ", "comment ", "où ", "ou ", "quel ", "quelle ")):
        return "question"
    return "text"


class SetupConversation:
    def __init__(self, args: argparse.Namespace) -> None:
        self.args = args
        self.skipped_steps: set[str] = set()
        self.additional_schools_done = bool(getattr(args, "skip_credential_prompts", False))
        self.service_outcomes: dict = {}
        self.exit_code = 1

    def say(self, message: str) -> None:
        print(message)

    def quit_setup(self) -> bool:
        self.exit_code = 0
        if self.service_outcomes.get("pending") and not self.service_outcomes.get("pending_warned"):
            self.say(t("instances.pending_tasks"))
            self.service_outcomes["pending_warned"] = True
        self.say(t("setup.cancelled"))
        return False

    def prompt(self) -> str:
        try:
            return input(t("setup.role.user_prompt")).strip()
        except (EOFError, KeyboardInterrupt):
            print()
            self.quit_setup()
            raise SystemExit(0)

    def show_status(self, status: dict) -> None:
        self.say(t("setup.status.intro"))
        _print_runtime_summary()
        dependency_results, _ = _dependency_checks()
        for result in dependency_results:
            _print_check(str(result["name"]), bool(result["ok"]), str(result["detail"]))
        chromium_status = _check_playwright_chromium()
        _print_setup_status(status, chromium_status)
        from telecom_agent.instances import runtime_instance
        from telecom_agent.setup_features import show_feature_checks
        instance = runtime_instance()
        if instance:
            show_feature_checks(instance, say=self.say, detailed=True)
        recommendations = _build_recommendations(status, chromium_status)
        if recommendations:
            print_bullets(recommendations, title=t("setup.next"))
        else:
            self.say(t("setup.status.ready"))

    def show_help(self, step: str) -> None:
        self.say(t("setup.help.controls"))
        from telecom_agent.campus.setup_flow import later_configuration
        later_configuration(self.say)
        if step == "agent":
            self.say(t("setup.help.llm"))

    def answer_question(self, raw: str, step: str, status: dict) -> str:
        text = raw.strip().lower()
        paths = describe_runtime_paths()
        if any(word in text for word in ("llm", "模型", "model", "modèle", "api key", "clé api", "base url")):
            return t("setup.help.llm_details")
        if "playwright" in text or "chromium" in text or "浏览器自动化" in text:
            return t("setup.help.playwright")
        if any(word in text for word in ("launchd", "后台", "自动启动", "telegram", "background", "arrière-plan")):
            return t("setup.help.services")
        if any(word in text for word in ("文件", "保存", "目录", "在哪里", "file", "save", "directory", "where", "fichier", "enregistr", "dossier", "où")):
            return t("setup.help.paths", data=paths["data_dir"], config=paths["config_path"], env=paths["env_path"])
        if step == "launchd":
            return t("setup.help.services_details")
        return t("setup.help.general")

    def open_canvas_page(self) -> None:
        import agent

        canvas_info = agent.tool_setup_canvas(open_browser=True)
        settings_url = canvas_info.get("settings_url", "https://oc.sjtu.edu.cn/profile/settings")
        self.say(f"Canvas 设置页已经尝试打开：{settings_url}")
        if canvas_info.get("can_auto_fetch"):
            self.say("如果你想让我再自动试一次，直接回复 auto canvas。")
            return
        self.say("你只需要在页面里点 New Access Token，复制弹出的 token 发给我即可。")

    def handle_common(self, raw: str, step: str, status: dict) -> str:
        intent = _classify_reply(raw)
        if intent == "help":
            self.show_help(step)
            return "handled"
        if intent == "status":
            self.show_status(status)
            return "handled"
        if intent == "quit":
            return "quit"
        if intent == "question":
            self.say(self.answer_question(raw, step, status))
            return "handled"
        return intent

    def next_step(self, status: dict, chromium_status: dict[str, object]) -> str | None:
        # Télécom fork: setup configures the LLM, the Télécom account + mailbox
        # credentials (telecom_account), and installs Playwright (needed by
        # `telecom-agent login`). The old SJTU steps (MOOC / Canvas / cookies /
        # launchd) are no longer routed here; their handlers remain on disk.
        if not status["agent"]["configured"] and "agent" not in self.skipped_steps:
            return "agent"
        if (not self._telecom_creds_complete()
                and "telecom_account" not in self.skipped_steps
                and not getattr(self.args, "skip_credential_prompts", False)):
            return "telecom_account"
        if not self.additional_schools_done:
            return "other_schools"
        if not chromium_status["ok"] and not self.args.skip_playwright_install and "playwright" not in self.skipped_steps:
            return "playwright"
        return None

    def handle_other_schools(self, status: dict) -> bool:
        from telecom_agent.campus.setup_flow import SchoolSetupFlow

        self.additional_schools_done = True
        return SchoolSetupFlow(self).offer_additional(show_later=False)

    def handle_agent(self, status: dict) -> bool:
        _DEFAULT_BASE = "https://api.deepseek.com"
        _DEFAULT_MODEL = "deepseek-v4-flash"
        _MODEL_CHOICES = {"1": "deepseek-v4-flash", "2": "deepseek-v4-pro"}

        import re as _re
        _API_KEY_RE = _re.compile(r'^[A-Za-z0-9_\-]{16,}$')

        self.say(" ".join(t(key) for key in (
            "setup.llm.intro", "setup.llm.provider", "setup.llm.choices", "setup.llm.compatible")))
        self.say(t("setup.llm.ask_key"))
        while True:
            raw = self.prompt()

            # API Key 优先判断：如果输入看起来像 key（长度 ≥ 16 且只含字母数字 - _），
            # 直接跳过 handle_common 防止 key 中的子串（ok/go/y 等）被误判为 intent。
            stripped = raw.strip()
            if stripped and _API_KEY_RE.match(stripped):
                # 当作 API Key 直接处理，不走 intent 分类
                pass
            else:
                intent = self.handle_common(raw, "agent", status)
                if intent == "handled":
                    continue
                if intent == "quit":
                    return self.quit_setup()
                if intent == "skip":
                    self.skipped_steps.add("agent")
                    self.say(t("setup.llm.skipped"))
                    return True
                if intent in {"yes", "empty"}:
                    self.say(t("setup.llm.ask_key"))
                    continue

            api_key = stripped
            if not api_key:
                self.say(t("setup.llm.ask_key"))
                continue

            fields = {}
            for field, message in (
                ("model", t("setup.llm.ask_model", model=_DEFAULT_MODEL)),
                ("base_url", t("setup.llm.ask_url", url=_DEFAULT_BASE)),
            ):
                self.say(message)
                while True:
                    value = self.prompt()
                    intent = self.handle_common(value, "agent", status)
                    if intent == "handled":
                        continue
                    if intent == "quit":
                        return self.quit_setup()
                    if intent == "skip":
                        self.skipped_steps.add("agent")
                        self.say(t("setup.llm.skipped"))
                        return True
                    fields[field] = value
                    break
            model_raw = fields["model"]
            model = _MODEL_CHOICES.get(model_raw, model_raw) or _DEFAULT_MODEL
            base_url = fields["base_url"] or _DEFAULT_BASE

            # ── 保存前先测试连通性 ──────────────────────────────────────────
            self.say(t("setup.llm.testing"))
            ok, err_msg = _test_llm_connection(base_url, api_key, model)
            if not ok:
                self.say(t("setup.llm.failed", error=err_msg))
                self.say(t("setup.llm.retry"))
                continue

            # ── 保存到 agent_config.json（load_agent_config 的最高优先级来源）──
            saved = {"base_url": base_url, "api_key": api_key, "model": model}
            atomic_write_json(AGENT_CONFIG_PATH, saved)

            self.say(t("setup.llm.saved", path=AGENT_CONFIG_PATH.name))
            self.say(t("setup.llm.summary", model=model, url=base_url))
            self.say(t("setup.llm.ready"))
            return True

    def handle_playwright(self, status: dict) -> bool:
        self.say(t("setup.playwright.intro"))
        self.say(t("setup.playwright.installing"))
        if not _install_playwright_chromium():
            self.say(t("setup.playwright.install_failed"))
            self.skipped_steps.add("playwright")
            return True
        chromium_status = _check_playwright_chromium()
        if not chromium_status["ok"]:
            self.say(t("setup.playwright.still_missing"))
            self.skipped_steps.add("playwright")
            return True
        self.say(t("setup.playwright.available"))
        return True

    def _telecom_creds_complete(self) -> bool:
        import os
        return bool(
            os.environ.get("SCHOOL_TELECOM_PARIS_USERNAME", "").strip()
            and os.environ.get("SCHOOL_TELECOM_PARIS_PASSWORD", "").strip()
        )

    def _test_email_login(self) -> tuple[bool, str]:
        try:
            from telecom_agent.agent.tools import tool_read_emails
            r = tool_read_emails(limit=1)
            if isinstance(r, dict) and r.get("error"):
                return False, str(r["error"])
            return True, ""
        except Exception as e:
            return False, str(e)

    def _read_password_confirmed(self, label: str) -> str:
        """读两遍密码，不一致就重读。第一遍直接回车返回空（由调用方决定含义）。"""
        while True:
            first = _read_secret(f"{label}: ")
            if not first:
                return ""
            self.say(t("setup.password.confirm", label=label))
            again = _read_secret(t("setup.password.repeat", label=label))
            if first == again:
                return first
            self.say(t("setup.password.mismatch"))

    def handle_telecom_account(self, status: dict) -> bool:
        from telecom_agent.campus.accounts import account_settings
        from telecom_agent.campus.setup_flow import SchoolSetupFlow

        if any(account_settings("telecom-paris").values()):
            completed = SchoolSetupFlow(self).edit("telecom-paris")
            if not self._telecom_creds_complete():
                self.skipped_steps.add("telecom_account")
            return completed
        self.say(t("setup.account.intro"))
        self.say(t("setup.account.ask_username"))
        while True:
            raw = self.prompt()
            intent = self.handle_common(raw, "telecom_account", status)
            if intent == "handled":
                continue
            if intent == "quit":
                return self.quit_setup()
            if intent == "skip":
                self.skipped_steps.add("telecom_account")
                self.say(t("setup.account.skipped"))
                return True
            if intent == "empty":
                self.say(t("setup.account.empty_username"))
                continue
            school_username = raw.strip()
            break

        self.say(t("setup.account.ask_password"))
        school_password = self._read_password_confirmed(t("setup.password.school"))
        if not school_password:
            self.skipped_steps.add("telecom_account")
            self.say(t("setup.account.no_password"))
            return True

        self.say(t("setup.email.intro"))
        self.say(t("setup.email.ask_address"))
        while True:
            email_username = self.prompt().strip()
            intent = self.handle_common(email_username, "telecom_account", status)
            if intent == "handled":
                continue
            if intent == "quit":
                return self.quit_setup()
            if intent in {"skip", "empty"}:
                email_username = ""
                self.say(t("setup.email.skipped"))
            break
        email_password = ""
        if email_username:
            self.say(t("setup.email.ask_password"))
            email_password = self._read_password_confirmed(t("setup.password.email"))

        if email_username and not email_password:
            email_username = ""
            self.say(t("onboarding.email_not_saved"))
        result = _apply_credential_updates({
            "school_username": school_username,
            "school_password": school_password,
            "email_username": email_username,
            "email_password": email_password,
        })
        saved = ", ".join(result.get("saved", [])) if result else ""
        self.say(t("setup.credentials.saved", fields=saved or t("setup.account.label")))

        if email_username and email_password:
            self.say(t("setup.email.testing"))
            ok, err = self._test_email_login()
            if ok:
                self.say(t("setup.email.connected"))
            else:
                self.say(t("setup.email.failed"))
                self.say(t("setup.email.retry"))
        return True

    def handle_canvas(self, status: dict) -> bool:
        import agent

        def attempt_auto_canvas() -> bool:
            self.say("我现在开始自动尝试创建 Canvas token。你会先看到一个浏览器窗口；如果自动流程失败，我会回退到手动方式。")
            auto_result = agent.tool_setup_canvas(open_browser=False, auto_create=True)
            if auto_result.get("success"):
                self.say("Canvas token 已经自动创建并保存好了。")
                return True
            self.say(f"自动创建没有成功：{auto_result.get('error', '未知错误')}。")
            self.say("我现在回退到手动方式。你可以直接把 token 粘贴给我，或者回复 open canvas 打开设置页。")
            return False

        canvas_info = agent.tool_setup_canvas(open_browser=False)
        settings_url = canvas_info.get("settings_url", "https://oc.sjtu.edu.cn/profile/settings")
        if canvas_info.get("can_auto_fetch"):
            self.say("Canvas 这一步我会先直接替你自动尝试创建 token；如果失败，再回退到手动。")
            if attempt_auto_canvas():
                return True
        else:
            reason = canvas_info.get("auto_fetch_reason") or "当前还不满足自动创建条件"
            self.say("Canvas 这一步暂时还不能自动完成。")
            self.say(f"原因：{reason}。你可以直接把 token 粘贴给我，或者回复 open canvas 打开 {settings_url}。")
        while True:
            raw = self.prompt()
            intent = self.handle_common(raw, "canvas", status)
            if intent == "handled":
                continue
            if intent == "quit":
                return self.quit_setup()
            if intent == "skip":
                self.skipped_steps.add("canvas")
                self.say("好，Canvas token 这一步先跳过。")
                return True
            if intent == "auto_canvas":
                if attempt_auto_canvas():
                    return True
                continue
            if intent == "yes":
                self.open_canvas_page()
                self.say("页面打开后，你可以自己复制 token 发给我；如果你想让我再自动试一次，也可以回复 auto canvas。")
                continue
            if intent == "empty":
                if canvas_info.get("can_auto_fetch"):
                    self.say("如果你想让我再自动试一次，直接回复 auto canvas；否则可以 open canvas、直接粘贴 token，或者 skip。")
                else:
                    self.say("如果你还没准备好 token，可以回复 open canvas 或者 skip。")
                continue

            result = _apply_credential_updates({"canvas_token": raw})
            verify = agent.tool_setup_canvas(open_browser=False)
            if verify.get("existing_token_valid") is False:
                self.say("我已经保存这个 Canvas token，但接口校验没有通过。常见原因是复制不完整、token 失效，或者不是当前学校 Canvas 的 token。")
            else:
                saved = ", ".join(result.get("saved", [])) if result else "Canvas token"
                self.say(f"已保存：{saved}。")
            return True

    def handle_launchd(self, status: dict) -> bool:
        launchd_info = _launchd_state(self.args)
        existing = [item["label"] for item in launchd_info["existing"]]
        missing = [item["label"] for item in launchd_info["missing"]]
        if existing:
            self.say(t("setup.services.detected", services=", ".join(existing)))
        if missing:
            self.say(t("setup.services.missing", services=", ".join(missing)))
        self.say(t("setup.services.offer"))
        while True:
            raw = self.prompt()
            intent = self.handle_common(raw, "launchd", status)
            if intent == "handled":
                continue
            if intent == "quit":
                return self.quit_setup()
            if intent == "skip":
                self.skipped_steps.add("launchd")
                self.say(t("setup.services.unchanged"))
                return True
            if intent in {"yes", "empty", "text"}:
                try:
                    payload = _install_launchd(self.args)
                except RuntimeError as exc:
                    self.say(t("setup.services.failed", error=exc))
                    self.skipped_steps.add("launchd")
                    return True
                self.say(t("setup.services.installed", path=payload["output_dir"]))
                for service in payload["services"]:
                    print(f"- {service['label']} -> {service['plist_path']}")
                return True
            self.say(t("setup.services.controls"))

    def finish(self) -> int:
        from telecom_agent.campus.setup_flow import later_configuration

        from telecom_agent.instances import runtime_instance, update_instance
        instance = runtime_instance()
        if instance:
            import os
            update_instance(instance, setup_completed=True, setup_session=os.environ.get("TELECOM_AGENT_SETUP_SESSION", ""))

        _maybe_create_skeleton_config()
        status = _doctor_status()
        chromium_status = _check_playwright_chromium()
        _print_outcome_summary(status, chromium_status, say=self.say,
                               outcomes=self.service_outcomes, instance=instance)
        later_configuration(self.say)
        if not status["agent"]["configured"]:
            return 0
        self.say(t("setup.finish.offer"))
        while True:
            raw = self.prompt()
            intent = self.handle_common(raw, "finish", status)
            if intent == "handled":
                continue
            if intent in {"quit", "skip"}:
                if intent == "quit":
                    self.quit_setup()
                    return 0
                self.say(t("setup.finish.closed"))
                return 0
            if intent in {"yes", "empty"}:
                return self.launch_main_agent()
            self.say(t("setup.finish.controls"))

    def launch_main_agent(self) -> int:
        self.say(t("setup.finish.launching"))
        old_argv = sys.argv[:]
        sys.argv = ["agent"]
        try:
            from telecom_agent.agent.chat_loop import main as agent_main
            agent_main()
            return 0
        except SystemExit as exc:
            code = exc.code
            return code if isinstance(code, int) else 0
        finally:
            sys.argv = old_argv

    def run(self) -> int:
        self.say(t("setup.conversation.greeting"))
        self.say(t("setup.conversation.intro"))
        self.say(t("setup.help.controls"))

        self.say(t("setup.dependency.checking"))
        dependency_results, fatal_errors = _dependency_checks()
        for result in dependency_results:
            if not result["ok"]:
                _print_check(str(result["name"]), False, str(result["detail"]))
        if fatal_errors:
            self.say(t("setup.dependency.blocked"))
            for item in fatal_errors:
                print(f"- {item}")
            self.say(t("setup.dependency.retry"))
            return 1

        chromium_status = _check_playwright_chromium()
        if not chromium_status["ok"]:
            _print_check(t("setup.playwright.browser"), False, str(chromium_status["detail"]))

        from telecom_agent.instances import runtime_instance
        instance = runtime_instance()
        if instance:
            from telecom_agent.setup_features import show_feature_checks
            self.service_outcomes["pending"] = bool(instance.get("pending_services"))
            show_feature_checks(instance, say=self.say)

        initial_agent_save = _apply_agent_config_updates(_cli_agent_updates(self.args))
        if initial_agent_save:
            self.say(t("setup.llm.saved_cli", model=initial_agent_save["model"], url=initial_agent_save["base_url"]))

        initial_updates = _cli_credential_updates(self.args)
        initial_save = _apply_credential_updates(initial_updates)
        if initial_save:
            self.say(t("setup.credentials.applied_cli"))

        status = _doctor_status()
        while True:
            step = self.next_step(status, chromium_status)
            if step is None:
                break
            handler = getattr(self, f"handle_{step}")
            if not handler(status):
                return self.exit_code
            chromium_status = _check_playwright_chromium()
            status = _doctor_status()

        if instance:
            from telecom_agent.setup_features import configure_services
            if not configure_services(instance, self.args, read=lambda message: input(message),
                                      say=self.say, outcomes=self.service_outcomes):
                self.quit_setup()
                return self.exit_code
        return self.finish()


def run_setup_wizard(args: argparse.Namespace) -> int:
    from telecom_agent.campus.accounts import school_choices, validate_account_config

    interactive = not args.assume_yes and sys.stdin.isatty()
    targeted = getattr(args, "school", None) is not None or getattr(args, "email", False)
    if targeted and (not interactive or args.skip_credential_prompts):
        print(t("onboarding.interactive_required"))
        return 2
    try:
        # Language selection persists config too, so validate before any prompt.
        validate_account_config()
        if targeted and args.school and args.school not in {row["id"] for row in school_choices()}:
            print(t("onboarding.unknown_school", school=args.school))
            return 2
    except (OSError, ValueError):
        print(t("onboarding.config_invalid"))
        return 1
    try:
        i18n.ensure_language_selected(interactive=interactive)
    except (EOFError, KeyboardInterrupt):
        print(t("setup.cancelled"))
        return 0
    except OSError:
        # The shared selector has already printed its localized save error.
        return 1
    try:
        if targeted:
            from telecom_agent.campus.setup_flow import SchoolSetupFlow, later_configuration

            conversation = SetupConversation(args)
            ok = SchoolSetupFlow(conversation).edit(args.school, email_only=args.email)
            later_configuration(conversation.say)
            return 0 if ok else conversation.exit_code
        _maybe_create_skeleton_config()
        if not interactive:
            return _run_automatic_setup(args)
        return SetupConversation(args).run()
    except (EOFError, KeyboardInterrupt):
        print(t("setup.cancelled"))
        return 0
    except (OSError, ValueError):
        print(t("setup.save_failed"))
        return 1


def register_setup_parser(subparsers: argparse._SubParsersAction[argparse.ArgumentParser], parse_hhmm) -> None:
    from telecom_agent.cli_options import register_setup_parser as register
    register(subparsers, parse_hhmm)
