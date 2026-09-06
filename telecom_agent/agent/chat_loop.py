"""telecom_agent/agent/chat_loop.py — 配置加载、聊天主循环、程序入口。"""
from __future__ import annotations

import json
import os
import sys
import threading
import time
import datetime as _dt
from pathlib import Path
from dotenv import load_dotenv

from telecom_agent.paths import AGENT_CONFIG_PATH, ENV_PATH, DDL_CACHE_PATH, atomic_write_json
from telecom_agent import i18n
from telecom_agent.i18n import t
from telecom_agent.terminal_ui import print_markdown_message, print_rule
from telecom_agent.agent.prompts import build_date_context, refresh_system_prompt
from telecom_agent.agent.runner import _make_client, _run_one_turn, _is_anthropic_model, Spinner
from telecom_agent.agent.tools import TOOLS, run_tool, _fetch_ddls_parallel, _ddl_cache_get, tool_check_setup, _load_reminders

load_dotenv(ENV_PATH, interpolate=False)


def _prefetch_ddls_background() -> None:
    """在独立子进程中静默预热 DDL 缓存，不阻塞主进程，不向终端输出任何内容。
    子进程的 stdout/stderr 统一重定向到 devnull，完全不干扰主进程终端。
    """
    import subprocess as _sp
    import sys as _sys
    import os as _os

    cached = _ddl_cache_get("False,False,False")
    if cached is not None:
        return  # 缓存仍有效，无需预热

    # 用 -c 片段在子进程里静默执行拉取
    _script = (
        "import sys, os; sys.path.insert(0, os.path.dirname(sys.argv[0]) or '.'); "
        "import agent as _a, ddl_checker as _dc; "
        "_a._fetch_ddls_parallel(_dc.load_config())"
    )
    try:
        _sp.Popen(
            [_sys.executable, "-c", _script],
            stdout=_sp.DEVNULL,
            stderr=_sp.DEVNULL,
            cwd=str(Path(__file__).resolve().parent),
        )
    except Exception:
        pass  # 预热失败不影响主进程




def _check_for_updates() -> None:
    """
    在后台线程中检查 git 远程是否有新提交。
    若检测到更新，启动完成后打印一行提示，引导用户运行 telecom-agent update。
    非 git 仓库 / 无网络时静默失败，不影响任何功能。
    """
    import shutil as _shutil
    import subprocess as _sub

    git = _shutil.which("git")
    if not git:
        return

    project_root = str(Path(__file__).resolve().parent)
    try:
        # 检查是否在 git 仓库内
        r = _sub.run(
            [git, "rev-parse", "--is-inside-work-tree"],
            cwd=project_root, capture_output=True, timeout=5,
        )
        if r.returncode != 0:
            return

        # 静默 fetch（只更新远端引用，不改变本地分支）
        _sub.run(
            [git, "fetch", "--quiet", "--no-tags", "origin"],
            cwd=project_root, capture_output=True, timeout=15,
        )

        # 比较本地 HEAD 与 origin/HEAD（或 origin/main）
        local_hash = _sub.run(
            [git, "rev-parse", "HEAD"],
            cwd=project_root, capture_output=True, timeout=5,
        ).stdout.decode().strip()

        # 尝试 @{u}（跟踪分支），失败则 origin/main
        r2 = _sub.run(
            [git, "rev-parse", "@{u}"],
            cwd=project_root, capture_output=True, timeout=5,
        )
        if r2.returncode == 0:
            remote_hash = r2.stdout.decode().strip()
        else:
            r3 = _sub.run(
                [git, "rev-parse", "origin/main"],
                cwd=project_root, capture_output=True, timeout=5,
            )
            if r3.returncode != 0:
                return
            remote_hash = r3.stdout.decode().strip()

        if local_hash and remote_hash and local_hash != remote_hash:
            # 统计落后几个提交
            r4 = _sub.run(
                [git, "rev-list", "--count", f"{local_hash}..{remote_hash}"],
                cwd=project_root, capture_output=True, timeout=5,
            )
            behind = r4.stdout.decode().strip() if r4.returncode == 0 else "?"
            # 存入模块级变量，启动完成后打印
            _UPDATE_AVAILABLE["behind"] = behind
    except Exception:
        pass  # 网络不通或其他异常，静默忽略


# 用于在主线程启动完成后读取后台更新检查结果
_UPDATE_AVAILABLE: dict = {}



def load_agent_config() -> dict:
    """加载 Agent LLM 配置，优先级：agent_config.json > OPENAI 环境变量 > DEEPSEEK 环境变量 > 空配置。

    agent_config.json 是用户在 web UI / setup 中显式配置的，最高优先级。
    OPENAI_API_KEY / DEEPSEEK_API_KEY 仅作为没有显式配置时的 fallback，
    避免环境变量永久劫持配置。
    """
    # 1. 优先：用户显式配置（web UI / setup_wizard 写入）
    if AGENT_CONFIG_PATH.exists():
        try:
            cfg = json.loads(AGENT_CONFIG_PATH.read_text())
            if str(cfg.get("provider", "")).lower() == "custom":
                return cfg if cfg.get("api_key") and cfg.get("model") else {}
            if cfg.get("api_key") and cfg.get("model"):
                return cfg
        except (json.JSONDecodeError, OSError):
            pass
    # 2. fallback：OpenAI 兼容 / DeepSeek 环境变量
    openai_key = os.environ.get("OPENAI_API_KEY", "").strip()
    if openai_key:
        return {
            "base_url": os.environ.get("OPENAI_BASE_URL", "").strip(),
            "api_key":  openai_key,
            "model":    os.environ.get("OPENAI_MODEL", "gpt-4o").strip(),
        }
    deepseek_key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
    if deepseek_key:
        return {
            "base_url": os.environ.get("DEEPSEEK_BASE_URL", "").strip() or "https://api.deepseek.com",
            "api_key":  deepseek_key,
            "model":    os.environ.get("DEEPSEEK_MODEL", "").strip() or "deepseek-v4-flash",
            "_source":  "deepseek_env",
        }
    return {}


def _test_llm_connection_simple(base_url: str, api_key: str, model: str) -> tuple[bool, str]:
    """测试 LLM API 连接是否正常。返回 (ok, error_msg)。"""
    _url = base_url.strip().rstrip("/")
    if _url and not _url.startswith(("http://", "https://")):
        return False, t("agent.config.invalid_url", url=repr(_url))
    if not api_key.strip():
        return False, t("agent.config.empty_key")
    try:
        from openai import OpenAI
        client = OpenAI(api_key=api_key.strip(), base_url=_url or None)
        client.chat.completions.create(
            model=model.strip(),
            messages=[{"role": "user", "content": "hi"}],
            max_tokens=1,
            timeout=15,
        )
        return True, ""
    except Exception as e:
        err = str(e)
        if "Connection error" in err or "UnsupportedProtocol" in err or "missing an 'http" in err:
            return False, t("agent.config.connection_error", url=_url or "https://api.openai.com/v1")
        if "401" in err or "Unauthorized" in err or "invalid api key" in err.lower():
            return False, t("agent.config.invalid_key")
        if "timeout" in err.lower() or "timed out" in err.lower():
            return False, t("agent.config.timeout")
        return False, t("agent.config.failed", error=err[:120])


def setup_agent_config() -> dict:
    i18n.ensure_language_selected()
    print(t("agent.config.intro"))

    def _prompt(msg: str) -> str:
        """带退出检测的 input，Ctrl+C / EOF / quit / skip 均触发跳出。"""
        try:
            val = input(msg).strip()
        except (EOFError, KeyboardInterrupt):
            raise SystemExit(0)
        if val.lower() in ("quit", "exit", "skip", "q", "quitter", "passer", "退出", "跳过"):
            raise SystemExit(0)
        return val

    def _mask_secret(value: str) -> str:
        if not value:
            return ""
        if len(value) <= 8:
            return "*" * len(value)
        return f"{value[:4]}{'*' * (len(value) - 8)}{value[-4:]}"

    def _ask_keep(label: str, value: str, *, secret: bool = False) -> bool:
        shown = _mask_secret(value) if secret else value
        while True:
            ans = _prompt(t("agent.config.keep", label=label, value=shown)).lower()
            if ans in {"", "y", "yes", "o", "oui", "是", "保留"}:
                return True
            if ans in {"n", "no", "non", "否"}:
                return False
            print(t("agent.config.yes_no"))

    current = load_agent_config()
    base_url = str(current.get("base_url", "")).strip()
    api_key = str(current.get("api_key", "")).strip()
    model = str(current.get("model", "")).strip() or "deepseek-v4-flash"

    if base_url or api_key or model:
        print(t("agent.config.existing"))
        try:
            if base_url and not _ask_keep("API Base URL", base_url):
                base_url = ""
            if api_key and not _ask_keep("API Key", api_key, secret=True):
                api_key = ""
            if model and not _ask_keep(t("agent.config.model_label"), model):
                model = "deepseek-v4-flash"
        except SystemExit:
            print(t("agent.config.skipped"))
            return {"base_url": "", "api_key": "", "model": "deepseek-v4-flash"}

    while True:
        try:
            base_input = _prompt(
                t("agent.config.url_prompt", value=base_url or "https://api.openai.com/v1")
            )
            if base_input:
                base_url = base_input

            key_hint = _mask_secret(api_key) if api_key else t("agent.config.unset")
            key_input = _prompt(t("agent.config.key_prompt", value=key_hint))
            if key_input:
                api_key = key_input

            model_input = _prompt(
                t("agent.config.model_prompt", value=model or "deepseek-v4-flash")
            )
            if model_input:
                model = model_input
            if not model:
                model = "deepseek-v4-flash"
        except SystemExit:
            print(t("agent.config.skipped"))
            # 返回一个"空"配置，让 chat_loop 仍可启动（工具调用不受影响）
            return {"base_url": "", "api_key": "", "model": "deepseek-v4-flash"}

        if not api_key:
            print(t("agent.config.empty_key"))
            print(t("agent.config.retry"))
            continue

        resolved_url = base_url or "https://api.openai.com/v1"
        print(t("agent.config.testing"), end="", flush=True)
        ok, err_msg = _test_llm_connection_simple(resolved_url, api_key, model)
        if ok:
            print(t("agent.config.connected"))
            break
        print(t("agent.config.failed", error=err_msg))
        print(t("agent.config.retry"))

    cfg = {
        "base_url": resolved_url,
        "api_key":  api_key,
        "model":    model,
    }
    atomic_write_json(AGENT_CONFIG_PATH, cfg)
    print(t("agent.config.saved"))
    return cfg


# ══════════════════════════════════════════════════════════════════════════════
# 主聊天循环
# ══════════════════════════════════════════════════════════════════════════════


def chat_loop(client, model: str):
    i18n.ensure_language_selected()
    messages = []
    refresh_system_prompt(messages, build_date_context())
    model_box  = [model]   # 用列表包裹使内部可修改
    client_box = [client]  # 同理，切换模型时可替换 client

    # ── 启动时后台预热 DDL 缓存 + 检查更新（完全不阻塞主线程）──────────────────
    _prefetch_ddls_background()
    _update_thread = threading.Thread(target=_check_for_updates, daemon=True)
    _update_thread.start()
    # 不在这里 join()，避免 git fetch 慢网络时卡住启动

    # ── 启动检查：直接调本地函数，无需 LLM roundtrip ─────────────────────────

    print(t("agent.checking_setup"), flush=True)
    setup = tool_check_setup()
    # Télécom fork: the only thing the chat loop needs to start is a configured
    # LLM. Campus platforms (Moodle / SynapseS) are set up out-of-band via
    # `telecom-agent login`, so we no longer gate on SJTU platform cookies.
    if setup["agent"]["configured"]:
        print(t("agent.ready"))
    else:
        print(t("agent.not_configured"))
    print(t("agent.input_help"))

    # ── 启动时检查即将到期的提醒事项（30分钟内）────────────────────────────
    import datetime as _dt2
    from telecom_agent.campus.synapses import PARIS_TZ
    _now2 = _dt2.datetime.now(PARIS_TZ)
    _soon = _now2 + _dt2.timedelta(minutes=30)
    _due_reminders = []
    for _r in _load_reminders():
        for _key in ("start", "end"):
            _ts = _r.get(_key, "")
            if not _ts:
                continue
            try:
                _rdt = _dt2.datetime.fromisoformat(_ts)
                if _rdt.tzinfo is None:
                    _rdt = _rdt.replace(tzinfo=PARIS_TZ)
                if _now2 <= _rdt <= _soon:
                    _due_reminders.append(
                        t(f"agent.reminder.{_key}", title=_r["title"], time=_rdt.strftime("%H:%M"))
                        + (f"（{_r['note']}）" if _r.get("note") else "")
                    )
            except Exception:
                pass
    if _due_reminders:
        print_rule(t("agent.reminder.soon"))
        for _line in _due_reminders:
            print(_line)
        print()

    # ── 在第一次等待用户输入前，最多等 2 秒看更新检查结果 ─────────────────
    _update_thread.join(timeout=2)
    if _UPDATE_AVAILABLE.get("behind"):
        behind = _UPDATE_AVAILABLE["behind"]
        print(t("agent.update_available", count=behind))

    while True:
        try:
            user_input = input(t("agent.user_prompt", model=model_box[0])).strip()
        except (EOFError, KeyboardInterrupt):
            print("\n" + t("agent.goodbye"))
            break

        if not user_input:
            continue
        if user_input.lower() in ("quit", "exit", "退出", "q", "quitter"):
            print(t("agent.goodbye"))
            break

        # 断言命令
        if user_input.startswith("/model"):
            print_rule(t("agent.config.switch"))
            cur = load_agent_config()
            new_base = input(t("agent.config.url_prompt", value=cur.get("base_url", ""))).strip()
            new_key = input(t("agent.config.key_prompt", value="*" * 8 if cur.get("api_key") else t("agent.config.unset"))).strip()
            new_model = input(t("agent.config.model_prompt", value=cur.get("model", ""))).strip()
            updated = {
                "base_url": new_base  or cur.get("base_url", "https://api.openai.com/v1"),
                "api_key":  new_key   or cur.get("api_key", ""),
                "model":    new_model or cur.get("model", "deepseek-v4-flash"),
            }
            atomic_write_json(AGENT_CONFIG_PATH, updated)
            client_box[0] = _make_client(updated)
            model_box[0] = updated["model"]
            # 切换协议时重置对话，避免消息格式冲突
            messages.clear()
            refresh_system_prompt(messages, build_date_context())
            proto = "Anthropic" if _is_anthropic_model(updated["model"]) else "OpenAI"
            print(t("agent.config.switched", model=updated["model"], protocol=proto))
            continue

        refresh_system_prompt(messages, build_date_context())
        messages.append({"role": "user", "content": user_input})
        try:
            _run_one_turn(client_box[0], model_box[0], messages)
        except KeyboardInterrupt:
            print(t("agent.interrupted"))
            # 移除未完成的 user 消息，保持历史干净
            if messages and messages[-1].get("role") == "user":
                messages.pop()
        except Exception as e:
            print(t("agent.turn_failed", error_type=type(e).__name__, error=e))
            # 移除未完成的 user 消息
            if messages and messages[-1].get("role") == "user":
                messages.pop()


def main():
    i18n.ensure_language_selected()
    os.environ["telecom_agent_INTERACTIVE_CHAT"] = "1"
    try:
        cfg = load_agent_config()
        if not cfg or not cfg.get("api_key"):
            cfg = setup_agent_config()
        client = _make_client(cfg)
        chat_loop(client, cfg["model"])
    finally:
        os.environ.pop("telecom_agent_INTERACTIVE_CHAT", None)


if __name__ == "__main__":
    main()
