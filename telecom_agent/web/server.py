"""
telecom_agent/web/server.py — 本地 Web 配置界面 HTTP Server

使用方式：
    telecom-agent web                # 启动后自动打开浏览器
    telecom-agent web --port 8080    # 自定义端口
    telecom-agent web --no-browser   # 不自动打开浏览器
"""

from __future__ import annotations

import json
import os
import re
import sys
import time
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from telecom_agent.config import ConfigStore
from telecom_agent.i18n import SUPPORTED_LANGUAGES, get_catalog, get_language, language_context, save_language, t
from telecom_agent.paths import (
    ENV_PATH, CONFIG_PATH, AGENT_CONFIG_PATH, atomic_write_json, read_json_safe,
)

STATIC_DIR = Path(__file__).resolve().parent / "static"

# ── 预设 API 提供商 ──────────────────────────────────────────────────────────

PRESETS = {
    "deepseek": {
        "label": "DeepSeek",
        "base_url": "https://api.deepseek.com",
        "model": "deepseek-chat",
        "env_key": "DEEPSEEK_API_KEY",
    },
    "openai": {
        "label": "OpenAI",
        "base_url": "https://api.openai.com/v1",
        "model": "gpt-4o-mini",
        "env_key": "OPENAI_API_KEY",
    },
    "anthropic": {
        "label": "Anthropic (Claude)",
        "base_url": "https://api.anthropic.com",
        "model": "claude-sonnet-4-5",
        "env_key": "ANTHROPIC_API_KEY",
    },
    "custom": {
        "label": "Custom",
        "base_url": "",
        "model": "",
        "env_key": "OPENAI_API_KEY",
    },
}


# ── .env 读写 ────────────────────────────────────────────────────────────────

def _read_env() -> dict[str, str]:
    """读取 .env 文件，返回 key→value 字典（不含注释）。"""
    result: dict[str, str] = {}
    if not ENV_PATH.exists():
        return result
    for line in ENV_PATH.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if "=" in line:
            k, _, v = line.partition("=")
            result[k.strip()] = v.strip().strip('"').strip("'")
    return result


def _write_env(updates: dict[str, str]) -> None:
    """将 updates 中的键值合并写回 .env，保留原有行的顺序和注释。"""
    ENV_PATH.parent.mkdir(parents=True, exist_ok=True)
    lines: list[str] = []
    written_keys: set[str] = set()

    if ENV_PATH.exists():
        for line in ENV_PATH.read_text(encoding="utf-8").splitlines():
            stripped = line.strip()
            if stripped.startswith("#") or not stripped:
                lines.append(line)
                continue
            if "=" in stripped:
                k = stripped.split("=", 1)[0].strip()
                if k in updates:
                    lines.append(f'{k}={updates[k]}')
                    written_keys.add(k)
                    continue
            lines.append(line)

    for k, v in updates.items():
        if k not in written_keys:
            lines.append(f"{k}={v}")

    ENV_PATH.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _read_config() -> dict:
    """读取共享配置缓存，并检查外部更新。"""
    store = ConfigStore()
    store.reload_if_changed()
    return store.raw()


def _write_config(updates: dict) -> None:
    """原子更新共享配置及其缓存。"""
    ConfigStore().update(updates)


def _read_agent_config() -> dict:
    data = read_json_safe(AGENT_CONFIG_PATH)
    return data if isinstance(data, dict) else {}


def _write_agent_config(data: dict) -> None:
    atomic_write_json(AGENT_CONFIG_PATH, data)


def _resolve_llm_config(agent_cfg: dict, env: dict) -> dict:
    """Resolve the same provider, credentials and defaults for every Web consumer."""
    provider = str(agent_cfg.get("provider", "") or "").strip().lower()
    if provider not in PRESETS:
        base_url = str(agent_cfg.get("base_url", "") or "").strip().rstrip("/")
        official_provider = next(
            (name for name in ("deepseek", "anthropic", "openai")
             if base_url == PRESETS[name]["base_url"].rstrip("/")),
            "",
        )
        # Older setup files did not persist provider, only endpoint and model.
        if official_provider:
            provider = official_provider
        elif agent_cfg.get("api_key") or base_url:
            provider = "custom"
        elif str(agent_cfg.get("model", "")).startswith("claude"):
            provider = "anthropic"
        else:
            provider = next(
                (name for name in ("deepseek", "anthropic", "openai")
                 if env.get(PRESETS[name]["env_key"])),
                "custom",
            )

    preset = PRESETS[provider]
    prefix = provider.upper()
    use_env = provider != "custom"
    return {
        "provider": provider,
        "api_key": agent_cfg.get("api_key") or (
            env.get(preset["env_key"], "") if use_env else ""
        ),
        "base_url": agent_cfg.get("base_url") or (
            env.get(f"{prefix}_BASE_URL", "") if use_env else ""
        ) or preset["base_url"],
        "model": agent_cfg.get("model") or (
            env.get(f"{prefix}_MODEL", "") if use_env else ""
        ) or preset["model"],
        "user_agent": agent_cfg.get("user_agent") or "claude-cli/1.0.57",
    }


# ── 脱敏显示 ─────────────────────────────────────────────────────────────────

def _mask(value: str, keep: int = 4) -> str:
    """保留前 keep 个字符，其余替换为 *。"""
    if not value:
        return ""
    if len(value) <= keep:
        return "*" * len(value)
    return value[:keep] + "*" * min(len(value) - keep, 20)


# ── API 状态检测 ──────────────────────────────────────────────────────────────

def _get_status() -> dict:
    """返回各项配置是否就绪。"""
    env = _read_env()
    cfg = _read_config()
    agent_cfg = _read_agent_config()

    # 判断 LLM API 是否配置
    saved_provider = str(agent_cfg.get("provider", "") or "").strip().lower()
    has_saved_key = bool(agent_cfg.get("api_key"))
    has_deepseek = bool(
        env.get("DEEPSEEK_API_KEY") or (saved_provider == "deepseek" and has_saved_key)
    )
    has_openai = bool(
        env.get("OPENAI_API_KEY")
        or (saved_provider in {"openai", "custom", ""} and has_saved_key)
    )
    has_anthropic = bool(
        env.get("ANTHROPIC_API_KEY") or (saved_provider == "anthropic" and has_saved_key)
    )
    llm = _resolve_llm_config(agent_cfg, env)
    has_api = bool(llm["api_key"] and llm["model"])

    has_campus = bool(
        env.get("SCHOOL_TELECOM_PARIS_USERNAME")
        and env.get("SCHOOL_TELECOM_PARIS_PASSWORD")
    )
    has_email = bool(env.get("EMAIL_USERNAME") and env.get("EMAIL_PASSWORD"))

    # Telegram
    has_telegram = bool(cfg.get("telegram_token"))

    # WeChat (ilink) — token is auto-saved after QR scan
    has_wechat = bool(cfg.get("wechat_bot_token"))

    # Push channel toggles
    telegram_enabled = bool(cfg.get("telegram_enabled", True))
    wechat_enabled = bool(cfg.get("wechat_enabled", True))

    return {
        "api": has_api,
        "campus": has_campus,
        "email": has_email,
        "telegram": has_telegram,
        "wechat": has_wechat,
        "deepseek": has_deepseek,
        "openai": has_openai,
        "anthropic": has_anthropic,
        "telegram_enabled": telegram_enabled,
        "wechat_enabled": wechat_enabled,
    }


def _get_config_values(lang: str | None = None) -> dict:
    """返回当前配置值（API Key 脱敏）。"""
    env = _read_env()
    cfg = _read_config()
    agent_cfg = _read_agent_config()

    llm = _resolve_llm_config(agent_cfg, env)
    raw_key = llm["api_key"]
    lang = lang or get_language()

    return {
        "language": lang,
        "language_selected": bool(cfg.get("language_selected", False)),
        "provider": llm["provider"],
        "api_key_masked": _mask(raw_key),
        "api_key_set": bool(raw_key),
        "base_url": llm["base_url"],
        "model": llm["model"],
        "school_username": env.get("SCHOOL_TELECOM_PARIS_USERNAME", ""),
        "school_password_set": bool(env.get("SCHOOL_TELECOM_PARIS_PASSWORD")),
        "email_username": env.get("EMAIL_USERNAME", ""),
        "email_password_set": bool(env.get("EMAIL_PASSWORD")),
        "telegram_token_masked": _mask(cfg.get("telegram_token", "")),
        "telegram_token_set": bool(cfg.get("telegram_token")),
        "telegram_allowed_ids": cfg.get("telegram_allowed_ids", []),
        "wechat_set": bool(cfg.get("wechat_bot_token")),
        "telegram_enabled": bool(cfg.get("telegram_enabled", True)),
        "wechat_enabled": bool(cfg.get("wechat_enabled", True)),
        "presets": {name: {**preset, "label": t(f"web.provider.{name}", lang=lang)}
                    for name, preset in PRESETS.items()},
    }


# ── 聊天会话（内存，单用户） ────────────────────────────────────────────────────

_chat_history: list[dict] = []   # [{role, content}, ...]
_chat_history_lock = threading.Lock()


def _get_chat_client():
    """根据当前配置创建客户端。
    与 agent.py 的 _make_client 保持一致：
    - claude 模型 → Anthropic SDK（带 claude-cli UA，兼容中转代理）
    - 其他模型   → OpenAI SDK
    """
    llm = _resolve_llm_config(_read_agent_config(), _read_env())
    base_url = llm["base_url"] or None
    model = llm["model"]
    api_key = llm["api_key"]
    if not api_key or not model:
        raise ValueError(t("web.error.client_config"))

    if llm["provider"] == "anthropic" or model.startswith("claude"):
        from anthropic import Anthropic
        client = Anthropic(
            api_key=api_key,
            base_url=base_url,
            default_headers={"user-agent": llm["user_agent"]},
            timeout=120.0,
        )
        return client, model, "anthropic"
    else:
        from openai import OpenAI
        client = OpenAI(api_key=api_key, base_url=base_url, timeout=120.0)
        return client, model, "openai"


def _stream_chat(user_message: str, lang: str | None = None):
    """生成器：将 user_message 发给 LLM，支持完整 tool_use 循环，以 SSE 格式 yield 数据行。
    事件类型：
      {token: "..."} — 正文增量
      {tool_start: {name, input}} — 工具调用开始
      {tool_end: {name, result}} — 工具返回
      {error: "..."} — 错误
      [DONE] — 结束
    """
    global _chat_history
    lang = lang or get_language()

    # 延迟导入 agent 模块（避免循环依赖 + 启动时间）
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))
    import agent as _agent

    system = {"role": "system", "content": _agent.build_system_prompt(_agent.build_date_context(), lang=lang)}
    # Snapshot before client creation/streaming can yield to another request.
    # The prompt in this snapshot belongs only to the current request.
    user_entry = {"role": "user", "content": user_message}
    with _chat_history_lock:
        if _chat_history and _chat_history[0]["role"] == "system":
            _chat_history[0] = system
        else:
            _chat_history.insert(0, system)
        _chat_history.append(user_entry)
        request_history = [dict(message) for message in _chat_history]

    try:
        client, model, proto = _get_chat_client()
    except Exception:
        with _chat_history_lock:
            _chat_history[:] = [message for message in _chat_history if message is not user_entry]
        yield f"data: {json.dumps(_error('web.error.client_config', lang), ensure_ascii=False)}\n\n"
        yield "data: [DONE]\n\n"
        return

    MAX_TOOL_ROUNDS = 20

    def _sse(obj):
        return f"data: {json.dumps(obj, ensure_ascii=False)}\n\n"

    try:
        if proto == "anthropic":
            yield from _stream_chat_anthropic(client, model, _agent, MAX_TOOL_ROUNDS, _sse, lang, request_history)
        else:
            yield from _stream_chat_openai(client, model, _agent, MAX_TOOL_ROUNDS, _sse, lang, request_history)
    except Exception:
        yield _sse(_error("web.error.chat_failed", lang))

    yield "data: [DONE]\n\n"


def _stream_chat_anthropic(client, model, _agent, max_rounds, _sse, lang=None, request_history=None):
    """Anthropic Messages API 流式 + tool_use 循环。"""
    global _chat_history

    system_msg = ""
    history = request_history if request_history is not None else list(_chat_history)
    for m in history:
        if m["role"] == "system":
            system_msg = m["content"]
            break
    api_msgs = [m for m in history if m["role"] != "system"]
    with language_context(lang):
        tools = _agent._anthropic_tools()

    for _round in range(max_rounds):
        full_text = ""
        content_blocks: list[dict] = []
        tool_inputs: dict[int, str] = {}

        try:
            with client.messages.stream(
                model=model,
                max_tokens=4096,
                system=system_msg,
                messages=api_msgs,
                tools=tools,
            ) as stream:
                for event in stream:
                    etype = getattr(event, "type", "")
                    if etype == "content_block_start":
                        block = event.content_block
                        btype = getattr(block, "type", "")
                        if btype == "text":
                            content_blocks.append({"type": "text", "text": ""})
                        elif btype == "tool_use":
                            content_blocks.append({
                                "type": "tool_use",
                                "id": block.id,
                                "name": block.name,
                                "input": {},
                            })
                            tool_inputs[len(content_blocks) - 1] = ""
                    elif etype == "content_block_delta":
                        delta = event.delta
                        dtype = getattr(delta, "type", "")
                        if dtype == "text_delta":
                            chunk = delta.text
                            full_text += chunk
                            if content_blocks and content_blocks[-1].get("type") == "text":
                                content_blocks[-1]["text"] += chunk
                            yield _sse({"token": chunk})
                        elif dtype == "input_json_delta":
                            idx = event.index
                            tool_inputs[idx] = tool_inputs.get(idx, "") + delta.partial_json
        except Exception as exc:
            if _chat_history and _chat_history[-1]["role"] == "user":
                _chat_history.pop()
            yield _sse(_error("web.error.chat_failed", lang))
            return

        # 解析 tool_use input
        for idx, raw_json in tool_inputs.items():
            if idx < len(content_blocks) and content_blocks[idx].get("type") == "tool_use":
                try:
                    content_blocks[idx]["input"] = json.loads(raw_json or "{}")
                except Exception:
                    content_blocks[idx]["input"] = {}

        has_tool_use = any(b.get("type") == "tool_use" for b in content_blocks)
        api_msgs.append({"role": "assistant", "content": content_blocks})

        if not has_tool_use:
            _chat_history.append({"role": "assistant", "content": full_text})
            return

        # 执行工具
        tool_results = []
        for b in content_blocks:
            if b.get("type") != "tool_use":
                continue
            fn_name = b["name"]
            fn_args = b["input"] if isinstance(b["input"], dict) else {}
            yield _sse({"tool_start": {"name": fn_name, "input": fn_args}})
            with language_context(lang):
                result = _agent.run_tool(fn_name, fn_args)
            result_preview = result[:500] if len(result) > 500 else result
            yield _sse({"tool_end": {"name": fn_name, "result": result_preview}})
            tool_results.append({"type": "tool_result", "tool_use_id": b["id"], "content": result})
        api_msgs.append({"role": "user", "content": tool_results})

    # 超出 max_rounds 仍在调工具：强制一次无工具调用合成最终回复
    try:
        fb_text = ""
        with client.messages.stream(
            model=model,
            max_tokens=4096,
            system=system_msg,
            messages=api_msgs,
        ) as stream:
            for event in stream:
                if getattr(event, "type", "") == "content_block_delta":
                    delta = event.delta
                    if getattr(delta, "type", "") == "text_delta":
                        fb_text += delta.text
                        yield _sse({"token": delta.text})
        _chat_history.append({"role": "assistant", "content": fb_text or full_text})
    except Exception as exc:
        yield _sse(_error("web.error.chat_failed", lang))
        _chat_history.append({"role": "assistant", "content": full_text})


def _stream_chat_openai(client, model, _agent, max_rounds, _sse, lang=None, request_history=None):
    """OpenAI Chat Completions 流式 + tool_calls 循环。"""
    global _chat_history

    messages = list(request_history if request_history is not None else _chat_history)

    for _round in range(max_rounds):
        full_text = ""
        tool_calls_map: dict[int, dict] = {}

        try:
            stream = client.chat.completions.create(
                model=model,
                messages=messages,
                tools=_agent.TOOLS,
                tool_choice="auto",
                stream=True,
                timeout=180,
            )
            for chunk in stream:
                if not chunk.choices:
                    continue
                delta = chunk.choices[0].delta
                if delta.content:
                    full_text += delta.content
                    yield _sse({"token": delta.content})
                if delta.tool_calls:
                    for tc in delta.tool_calls:
                        idx = tc.index
                        if idx not in tool_calls_map:
                            tool_calls_map[idx] = {"id": tc.id or "", "name": "", "arguments": ""}
                        if tc.id:
                            tool_calls_map[idx]["id"] = tc.id
                        if tc.function:
                            if tc.function.name:
                                tool_calls_map[idx]["name"] = tc.function.name
                            if tc.function.arguments:
                                tool_calls_map[idx]["arguments"] += tc.function.arguments
        except Exception as exc:
            if _chat_history and _chat_history[-1]["role"] == "user":
                _chat_history.pop()
            yield _sse(_error("web.error.chat_failed", lang))
            return

        if not tool_calls_map:
            _chat_history.append({"role": "assistant", "content": full_text})
            messages.append({"role": "assistant", "content": full_text})
            return

        # 构建 assistant 消息
        from openai.types.chat import ChatCompletionMessageToolCall
        from openai.types.chat.chat_completion_message_tool_call import Function
        from openai.types.chat import ChatCompletionMessage

        tc_objs = []
        for idx in sorted(tool_calls_map):
            e = tool_calls_map[idx]
            tc_objs.append(ChatCompletionMessageToolCall(
                id=e["id"], type="function",
                function=Function(name=e["name"], arguments=e["arguments"]),
            ))
        assistant_msg = ChatCompletionMessage(
            role="assistant", content=full_text or None, tool_calls=tc_objs,
        )
        messages.append(assistant_msg)

        # 执行工具
        for tc in tc_objs:
            fn_name = tc.function.name
            fn_args = json.loads(tc.function.arguments or "{}")
            yield _sse({"tool_start": {"name": fn_name, "input": fn_args}})
            with language_context(lang):
                result = _agent.run_tool(fn_name, fn_args)
            result_preview = result[:500] if len(result) > 500 else result
            yield _sse({"tool_end": {"name": fn_name, "result": result_preview}})
            messages.append({"role": "tool", "tool_call_id": tc.id, "content": result})

    # 超出 max_rounds 仍在调工具：强制一次无工具调用合成最终回复
    try:
        fb_text = ""
        fb_stream = client.chat.completions.create(
            model=model,
            messages=messages,
            stream=True,
            timeout=180,
        )
        for chunk in fb_stream:
            if not chunk.choices:
                continue
            d = chunk.choices[0].delta
            if d.content:
                fb_text += d.content
                yield _sse({"token": d.content})
        _chat_history.append({"role": "assistant", "content": fb_text or full_text})
    except Exception as exc:
        yield _sse(_error("web.error.chat_failed", lang))
        _chat_history.append({"role": "assistant", "content": full_text})


def _error(key: str, lang: str | None = None, **values) -> dict:
    return {"ok": False, "error": t(key, lang=lang, **values),
            "error_key": key, "error_values": values}


def _test_api(api_key: str, base_url: str, model: str, lang: str | None = None) -> dict:
    """发送一条测试消息，返回是否成功和延迟。"""
    try:
        from openai import OpenAI
    except ImportError:
        return _error("web.error.openai_missing", lang)

    if not api_key:
        return _error("web.error.api_key_empty", lang)
    if not base_url:
        return _error("web.error.base_url_empty", lang)
    if not model:
        return _error("web.error.model_empty", lang)

    try:
        import httpx
        client = OpenAI(
            api_key=api_key,
            base_url=base_url,
            timeout=15.0,  # 15s 超时，防止卡住
        )
        t0 = time.time()
        resp = client.chat.completions.create(
            model=model,
            messages=[{"role": "user", "content": "hi"}],
            max_tokens=5,
        )
        latency = int((time.time() - t0) * 1000)
        # 部分非标准 API 实现可能返回 str 或其他类型
        if hasattr(resp, "choices") and resp.choices:
            reply = resp.choices[0].message.content or ""
        else:
            reply = str(resp)[:80]
        return {"ok": True, "latency_ms": latency, "reply": reply}
    except Exception as exc:
        err = str(exc)
        # 提取关键错误信息
        key = "web.error.api_failed"
        if "401" in err or "Unauthorized" in err or "invalid_api_key" in err.lower():
            key = "web.error.api_unauthorized"
        elif "timed out" in err.lower() or "timeout" in err.lower():
            key = "web.error.api_timeout"
        elif "Connection" in err or "connect" in err.lower():
            key = "web.error.api_connection"
        elif "model" in err.lower() and ("not found" in err.lower() or "not exist" in err.lower()):
            return _error("web.error.api_model_missing", lang, model=model)
        elif "choices" in err:
            key = "web.error.api_format"
        return _error(key, lang)


def _wechat_qr_status(qrcode_key: str, ilink_base: str, lang: str | None = None) -> dict:
    """轮询微信二维码扫码状态，扫码成功后保存 token 并尝试启动守护进程。"""
    try:
        import httpx as _httpx
        resp = _httpx.get(
            f"{ilink_base}/ilink/bot/get_qrcode_status?qrcode={qrcode_key}",
            timeout=10,
        )
        status = resp.json()
    except Exception as e:
        return {"status": "error", **_error("web.error.qr_status", lang)}

    code = status.get("code", -1)
    if code == 0:
        token      = status["bot_token"]
        account_id = status.get("account_id", "")
        user_id    = status.get("user_id", "")
        cfg = _read_config()
        cfg["wechat_bot_token"]   = token
        cfg["wechat_account_id"] = account_id
        cfg["wechat_user_id"]    = user_id
        _write_config(cfg)
        started = False
        try:
            import subprocess as _sp, os as _os
            uid = _os.getuid()
            r = _sp.run(
                ["launchctl", "kickstart", "-k", f"gui/{uid}/com.sjtu.wechat-bot"],
                capture_output=True, timeout=10,
            )
            started = r.returncode == 0
        except Exception:
            pass
        return {"status": "success", "daemon_started": started}
    elif code in (1, 2):
        return {"status": "pending"}
    else:
        return {"status": "expired", "code": code}


# ── HTTP Handler ──────────────────────────────────────────────────────────────

class _Handler(BaseHTTPRequestHandler):

    def _language(self) -> str:
        requested = getattr(self, "headers", {}).get("X-Telecom-Language")
        return requested if requested in SUPPORTED_LANGUAGES else get_language()

    def log_message(self, format, *args):
        # 静默日志，只打印错误
        pass

    def _send_json(self, data: dict, status: int = 200) -> None:
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(body)

    def _send_file(self, path: Path) -> None:
        if not path.exists():
            self.send_response(404)
            self.end_headers()
            return
        ext = path.suffix.lower()
        mime = {
            ".html": "text/html; charset=utf-8",
            ".css": "text/css; charset=utf-8",
            ".js": "application/javascript; charset=utf-8",
            ".png": "image/png",
            ".ico": "image/x-icon",
        }.get(ext, "application/octet-stream")
        body = path.read_bytes()
        if path == STATIC_DIR / "index.html":
            lang = self._language()
            payload = json.dumps({"language": lang, "catalog": get_catalog(lang)}, ensure_ascii=False)
            payload = payload.replace("<", "\\u003c")
            bootstrap = f'<script id="web-locale" type="application/json">{payload}</script>'
            body = body.replace(b"<!--WEB_LOCALE_BOOTSTRAP-->", bootstrap.encode("utf-8"))
        self.send_response(200)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_body(self) -> dict:
        length = int(self.headers.get("Content-Length", 0))
        if length == 0:
            return {}
        raw = self.rfile.read(length)
        try:
            return json.loads(raw.decode("utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            return {}

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, X-Telecom-Language")
        self.end_headers()

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"
        lang = self._language()

        if path in ("/", "/index.html"):
            self._send_file(STATIC_DIR / "index.html")
        elif path == "/api/i18n":
            requested = parse_qs(parsed.query, keep_blank_values=True).get("lang", [lang])[0]
            if requested not in SUPPORTED_LANGUAGES:
                self._send_json(_error("web.error.invalid_language", lang), 400)
            else:
                self._send_json({"language": requested, "catalog": get_catalog(requested)})
        elif path == "/api/config":
            self._send_json(_get_config_values(lang))
        elif path == "/api/status":
            self._send_json(_get_status())
        elif path == "/api/wechat/qr_status":
            qs = parse_qs(urlparse(self.path).query)
            key = qs.get("key", [""])[0]
            ilink_base = qs.get("ilink_base", ["https://ilinkai.weixin.qq.com"])[0]
            if not key:
                self._send_json({"status": "error", **_error("web.error.missing_qr_key", lang)}, 400)
            else:
                self._send_json(_wechat_qr_status(key, ilink_base, lang))
        else:
            # 尝试静态文件
            file_path = STATIC_DIR / path.lstrip("/")
            if file_path.exists() and file_path.is_file():
                self._send_file(file_path)
            else:
                self.send_response(404)
                self.end_headers()

    def do_POST(self):
        parsed = urlparse(self.path)
        path = parsed.path
        lang = self._language()

        if path == "/api/config/save":
            body = self._read_body()
            self._handle_save(body)
        elif path == "/api/test/api":
            body = self._read_body()
            result = _test_api(
                api_key=body.get("api_key", ""),
                base_url=body.get("base_url", ""),
                model=body.get("model", ""),
                lang=lang,
            )
            self._send_json(result)
        elif path == "/api/chat":
            body = self._read_body()
            user_msg = body.get("message", "").strip()
            if not user_msg:
                self._send_json(_error("web.error.empty_message", lang), 400)
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("X-Accel-Buffering", "no")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            for chunk in _stream_chat(user_msg, lang):
                try:
                    self.wfile.write(chunk.encode("utf-8"))
                    self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError):
                    break
        elif path == "/api/chat/clear":
            global _chat_history
            _chat_history = []
            self._send_json({"ok": True})
        else:
            self.send_response(404)
            self.end_headers()

    def _handle_save(self, body: dict) -> None:
        section = body.get("section", "")
        lang = self._language()
        try:
            if section == "language":
                selected = body.get("language")
                if selected not in SUPPORTED_LANGUAGES:
                    self._send_json(_error("web.error.invalid_language", lang), 400)
                    return
                save_language(selected)
                self._send_json({"ok": True, "language": selected, "catalog": get_catalog(selected)})
                return
            elif section == "api":
                self._save_api(body)
            elif section == "credentials":
                self._save_credentials(body)
            elif section == "telegram":
                self._save_telegram(body)
            elif section == "push_channels":
                self._save_push_channels(body)
            else:
                self._send_json(_error("web.error.unknown_section", lang), 400)
                return
            self._send_json({"ok": True})
        except Exception:
            self._send_json(_error("web.error.save_failed", lang), 500)

    def _save_api(self, body: dict) -> None:
        provider = str(body.get("provider", "custom")).strip().lower()
        if provider not in PRESETS:
            provider = "custom"
        api_key = body.get("api_key", "").strip()
        base_url = body.get("base_url", "").strip()
        model = body.get("model", "").strip()

        env = _read_env()
        agent_cfg = _read_agent_config()
        previous = _resolve_llm_config(agent_cfg, env)
        if provider != previous["provider"]:
            # A provider switch must not reuse the previous service's secrets.
            agent_cfg.update(api_key="", base_url="", model="")
        agent_cfg["provider"] = provider
        for key, value in (("api_key", api_key), ("base_url", base_url), ("model", model)):
            if value:
                agent_cfg[key] = value
        resolved = _resolve_llm_config(agent_cfg, env)
        for key in ("api_key", "base_url", "model"):
            agent_cfg[key] = resolved[key]
        _write_agent_config(agent_cfg)

        # 写 .env
        env_updates: dict[str, str] = {}
        if api_key:
            preset = PRESETS.get(provider, PRESETS["custom"])
            env_key = preset["env_key"]
            if provider == "deepseek":
                env_updates["DEEPSEEK_API_KEY"] = api_key
            elif provider == "anthropic":
                env_updates["ANTHROPIC_API_KEY"] = api_key
            elif provider == "openai":
                env_updates[env_key] = api_key
        if env_updates:
            _write_env(env_updates)

    def _save_credentials(self, body: dict) -> None:
        env_updates: dict[str, str] = {}
        if body.get("school_username"):
            env_updates["SCHOOL_TELECOM_PARIS_USERNAME"] = body["school_username"].strip()
        if body.get("school_password"):
            env_updates["SCHOOL_TELECOM_PARIS_PASSWORD"] = body["school_password"].strip()
        if body.get("email_username"):
            env_updates["EMAIL_USERNAME"] = body["email_username"].strip()
        if body.get("email_password"):
            env_updates["EMAIL_PASSWORD"] = body["email_password"].strip()

        if env_updates:
            _write_env(env_updates)

    def _save_telegram(self, body: dict) -> None:
        cfg_updates: dict = {}
        if body.get("telegram_token"):
            cfg_updates["telegram_token"] = body["telegram_token"].strip()
        if "telegram_allowed_ids" in body:
            ids = body["telegram_allowed_ids"]
            if isinstance(ids, list):
                cfg_updates["telegram_allowed_ids"] = [int(i) for i in ids if str(i).strip().lstrip("-").isdigit()]
            elif isinstance(ids, str):
                raw_ids = [i.strip() for i in re.split(r"[,\s]+", ids) if i.strip()]
                cfg_updates["telegram_allowed_ids"] = [int(i) for i in raw_ids if i.lstrip("-").isdigit()]
        if cfg_updates:
            _write_config(cfg_updates)


    def _save_push_channels(self, body: dict) -> None:
        cfg_updates: dict = {}
        if "telegram_enabled" in body:
            cfg_updates["telegram_enabled"] = bool(body["telegram_enabled"])
        if "wechat_enabled" in body:
            cfg_updates["wechat_enabled"] = bool(body["wechat_enabled"])
        if cfg_updates:
            _write_config(cfg_updates)

        # 后台同步守护进程状态（macOS 上自动启停 bot 服务）
        # 注意：不能调用 install_daemons，因为它会处理 web 服务并触发
        # launchctl bootout，导致当前 Web Server 进程被自杀。
        def _sync() -> None:
            import sys as _sys, os, subprocess, plistlib
            if _sys.platform != "darwin":
                return
            try:
                from pathlib import Path as _P
                from telecom_agent.scheduler.launchd import (
                    _SERVICE_SPECS, _build_plist, _DEFAULT_OUTPUT_DIR,
                )

                out_dir = _P(_DEFAULT_OUTPUT_DIR).expanduser().resolve()
                py = _P(_sys.executable).absolute()
                uid = os.getuid()

                for key, enabled in cfg_updates.items():
                    name = {
                        "telegram_enabled": "telegram-bot",
                        "wechat_enabled": "wechat-bot",
                    }.get(key)
                    if name is None or name not in _SERVICE_SPECS:
                        continue
                    spec = _SERVICE_SPECS[name]
                    label = spec["label"]
                    plist_path = out_dir / f"{label}.plist"

                    if enabled:
                        payload = _build_plist(
                            name, py, (22, 0), 60, 10, (10, 0),
                        )
                        with plist_path.open("wb") as f:
                            plistlib.dump(payload, f, sort_keys=False)
                        for domain in (f"gui/{uid}", f"user/{uid}"):
                            subprocess.run(
                                ["launchctl", "bootout", f"{domain}/{label}"],
                                capture_output=True,
                            )
                            r = subprocess.run(
                                ["launchctl", "bootstrap", domain, str(plist_path)],
                                capture_output=True, text=True,
                            )
                            if r.returncode == 0:
                                break
                    else:
                        for domain in (f"gui/{uid}", f"user/{uid}"):
                            subprocess.run(
                                ["launchctl", "bootout", f"{domain}/{label}"],
                                capture_output=True,
                            )
                        if plist_path.exists():
                            plist_path.unlink()
            except Exception:
                pass

        threading.Thread(target=_sync, daemon=True).start()


# ── 启动入口 ──────────────────────────────────────────────────────────────────

def start(port: int = 7860, open_browser: bool = True) -> None:
    server = ThreadingHTTPServer(("127.0.0.1", port), _Handler)
    url = f"http://127.0.0.1:{port}"
    print("\n" + t("web.server.started", url=url))
    print(t("web.server.stop_hint") + "\n")

    if open_browser:
        # 延迟 0.5s 再打开，确保 server 已就绪
        def _open():
            time.sleep(0.5)
            webbrowser.open(url)
        threading.Thread(target=_open, daemon=True).start()

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n" + t("web.server.stopped"))
        server.server_close()
