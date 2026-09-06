#!/usr/bin/env python3
"""
telegram_bot.py — 将 agent.py 接入 Telegram Bot

用法:
  python3 telegram_bot.py          # 正常运行（长轮询）
  python3 telegram_bot.py --test   # 只测试 token 连通性，不启动

配置（config.json）:
  telegram_token        : BotFather 给的 token
  telegram_allowed_ids  : 允许使用的 Telegram user_id 列表（整数）
                          留空列表时，bot 会对任何人回复其 chat_id，方便首次配置

命令:
  /start /help  — 帮助
  /id           — 显示自己的 chat_id（添加到白名单用）
  /reset        — 清空本次对话历史
  /reminders    — 查看提醒事项列表
"""

import base64
import importlib
import io
import json
import re
import sys
import tempfile
import threading
import datetime as _dt
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from telecom_agent.paths import CONFIG_PATH
from telecom_agent.config import ConfigStore
from telecom_agent.i18n import t

import telebot
import agent

# ── 配置加载 ──────────────────────────────────────────────────────────────────

def _load_cfg() -> dict:
    store = ConfigStore()
    store.reload_if_changed()
    return store.raw()

cfg         = _load_cfg()
BOT_TOKEN   = cfg.get("telegram_token", "")
ALLOWED_IDS = set(int(x) for x in cfg.get("telegram_allowed_ids", []))

if not BOT_TOKEN:
    print(t("bots.telegram.missing_token"))
    sys.exit(1)

bot = telebot.TeleBot(BOT_TOKEN)

# ── 会话状态（每个 chat_id 独立） ─────────────────────────────────────────────

_sessions: dict[int, dict] = {}
_locks:    dict[int, threading.Lock] = {}


def _get_session(chat_id: int) -> dict:
    if chat_id not in _sessions:
        agent_cfg = agent.load_agent_config()
        _sessions[chat_id] = {
            "messages":   [],
            "model_box":  [agent_cfg["model"]],
            "client_box": [agent._make_client(agent_cfg)],
        }
        _locks[chat_id] = threading.Lock()
    return _sessions[chat_id]


_TG_CTX = (
    "\n\n## Runtime: Telegram Bot\n"
    "- Files returned by download_assignments are sent to the user automatically. "
    "Do not ask the user to open local paths; report that the files were sent.\n"
    "- Python execution is unavailable here: only the local host terminal can approve exact code.\n"
    "- Campus authentication still requires the user to run telecom-agent login in their terminal.\n"
)


def _init_messages(sess: dict) -> None:
    """Refresh language and time, including sessions restored from old history."""
    agent.refresh_system_prompt(sess["messages"], agent.build_date_context(), _TG_CTX)


# ── 输出捕获 ──────────────────────────────────────────────────────────────────

_ANSI_RE = re.compile(r'\x1b\[[0-9;]*[mKABCDEFGHJKST]')


def _capture_turn(sess: dict, user_text: str, on_tool_result=None) -> str:
    """
    运行一轮对话，捕获 stdout，提取并返回 Agent 回复文本。
    Spinner 的 \r 控制序列和 ANSI 颜色代码会被过滤掉。
    on_tool_result: 可选回调 (tool_name, fn_args, result_str) -> None
    """
    _init_messages(sess)
    turn_start = len(sess["messages"])
    sess["messages"].append({"role": "user", "content": user_text})

    buf = io.StringIO()
    old_stdout = sys.stdout
    sys.stdout = buf
    try:
        agent._run_one_turn(
            sess["client_box"][0],
            sess["model_box"][0],
            sess["messages"],
        )
    finally:
        sys.stdout = old_stdout

    return agent.get_turn_reply(sess["messages"], turn_start)


# ── 流式推进（带工具进度回调） ──────────────────────────────────────────────

def _streamed_turn(sess: dict, user_text: str, on_progress, on_tool_result=None) -> str:
    """
    运行一轮对话，期间通过 on_progress(event_type, payload) 实时上报：
      - on_progress("tool_start", {"name": str})
      - on_progress("tool_end",   {"name": str, "elapsed_ms": int})
      - on_progress("first_token", {})           # 收到第一个文本 token
      - on_progress("text_chunk",  {"text": str}) # 累积 buffer 已超阈值
    on_tool_result: 可选回调 (tool_name, fn_args, result_str) -> None
    返回完整文本回复。tool_use 循环最多 8 轮。
    """
    import time as _time
    import json as _json

    _init_messages(sess)
    sess["messages"].append({"role": "user", "content": user_text})

    client = sess["client_box"][0]
    model = sess["model_box"][0]
    is_anthropic = agent._is_anthropic_model(model)

    full_text = ""
    MAX_ROUNDS = 20
    saw_first_token_global = [False]

    def _emit_first_token():
        if saw_first_token_global[0]:
            return
        saw_first_token_global[0] = True
        try: on_progress("first_token", {})
        except Exception: pass

    if is_anthropic:
        system_msg = sess["messages"][0]["content"] if sess["messages"][0]["role"] == "system" else ""
        api_msgs = [m for m in sess["messages"] if m["role"] != "system"]
        tools = agent._anthropic_tools()

        for _round in range(MAX_ROUNDS):
            content_blocks: list[dict] = []
            tool_inputs: dict[int, str] = {}
            text_so_far = ""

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
                            text_so_far += chunk
                            full_text += chunk
                            if content_blocks and content_blocks[-1].get("type") == "text":
                                content_blocks[-1]["text"] += chunk
                            _emit_first_token()
                        elif dtype == "input_json_delta":
                            idx = event.index
                            tool_inputs[idx] = tool_inputs.get(idx, "") + delta.partial_json

            for idx, raw_json in tool_inputs.items():
                if idx < len(content_blocks) and content_blocks[idx].get("type") == "tool_use":
                    try:
                        content_blocks[idx]["input"] = _json.loads(raw_json or "{}")
                    except Exception:
                        content_blocks[idx]["input"] = {}

            has_tool_use = any(b.get("type") == "tool_use" for b in content_blocks)
            api_msgs.append({"role": "assistant", "content": content_blocks})
            sess["messages"].append({"role": "assistant", "content": content_blocks})

            if not has_tool_use:
                return full_text

            tool_results = []
            for b in content_blocks:
                if b.get("type") != "tool_use":
                    continue
                fn_name = b["name"]
                fn_args = b["input"] if isinstance(b["input"], dict) else {}
                try: on_progress("tool_start", {"name": fn_name})
                except Exception: pass
                t0 = _time.monotonic()
                result = agent.run_tool(fn_name, fn_args)
                elapsed_ms = int((_time.monotonic() - t0) * 1000)
                try: on_progress("tool_end", {"name": fn_name, "elapsed_ms": elapsed_ms})
                except Exception: pass
                if on_tool_result:
                    try: on_tool_result(fn_name, fn_args, result)
                    except Exception: pass
                tool_results.append({"type": "tool_result", "tool_use_id": b["id"], "content": result})
            api_msgs.append({"role": "user", "content": tool_results})
            sess["messages"].append({"role": "user", "content": tool_results})

        # 超出 MAX_ROUNDS 仍在调工具：强制一次无工具调用以合成最终回复
        try:
            fallback_text = ""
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
                            fallback_text += delta.text
                            full_text += delta.text
                            _emit_first_token()
            if fallback_text:
                sess["messages"].append({
                    "role": "assistant",
                    "content": [{"type": "text", "text": fallback_text}],
                })
        except Exception:
            pass
        return full_text

    # ── OpenAI 兼容路径 ──────────────────────────────────────────────────────
    messages = list(sess["messages"])

    for _round in range(MAX_ROUNDS):
        text_so_far = ""
        tool_calls_map: dict[int, dict] = {}

        stream = client.chat.completions.create(
            model=model,
            messages=messages,
            tools=agent.TOOLS,
            tool_choice="auto",
            stream=True,
            timeout=180,
        )
        for chunk in stream:
            if not chunk.choices:
                continue
            delta = chunk.choices[0].delta
            if delta.content:
                text_so_far += delta.content
                full_text += delta.content
                _emit_first_token()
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

        if not tool_calls_map:
            sess["messages"].append({"role": "assistant", "content": text_so_far})
            return full_text

        from openai.types.chat import ChatCompletionMessageToolCall, ChatCompletionMessage
        from openai.types.chat.chat_completion_message_tool_call import Function

        tc_objs = []
        for idx in sorted(tool_calls_map):
            e = tool_calls_map[idx]
            tc_objs.append(ChatCompletionMessageToolCall(
                id=e["id"], type="function",
                function=Function(name=e["name"], arguments=e["arguments"]),
            ))
        assistant_msg = ChatCompletionMessage(
            role="assistant", content=text_so_far or None, tool_calls=tc_objs,
        )
        messages.append(assistant_msg)
        sess["messages"].append(assistant_msg)

        for tc in tc_objs:
            fn_name = tc.function.name
            try: fn_args = _json.loads(tc.function.arguments or "{}")
            except Exception: fn_args = {}
            try: on_progress("tool_start", {"name": fn_name})
            except Exception: pass
            t0 = _time.monotonic()
            result = agent.run_tool(fn_name, fn_args)
            elapsed_ms = int((_time.monotonic() - t0) * 1000)
            try: on_progress("tool_end", {"name": fn_name, "elapsed_ms": elapsed_ms})
            except Exception: pass
            if on_tool_result:
                try: on_tool_result(fn_name, fn_args, result)
                except Exception: pass
            tool_msg = {"role": "tool", "tool_call_id": tc.id, "content": result}
            messages.append(tool_msg)
            sess["messages"].append(tool_msg)

    # 超出 MAX_ROUNDS 仍在调工具：强制一次无工具调用以合成最终回复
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
            delta = chunk.choices[0].delta
            if delta.content:
                fb_text += delta.content
                full_text += delta.content
                _emit_first_token()
        if fb_text:
            sess["messages"].append({"role": "assistant", "content": fb_text})
    except Exception:
        pass

    return full_text


# ── LLM 预拦截：高频问题直接调工具，跳过整轮 LLM ─────────────────────────────

_QUICK_INTENTS: list[tuple["re.Pattern", str]] = [
    # DDL 相关
    (re.compile(r"^(我?(还|目前|现在|最近)?有(哪些|什么|啥)?\s*(ddl|DDL|作业|截止|要交))\W*$"), "ddl"),
    (re.compile(r"^\s*(查|看|要|给我|帮我看?)?\s*(ddl|DDL)\s*[?？!！。.]*$"), "ddl"),
    (re.compile(r"^\s*(临近|最近|近期)\s*(的)?(ddl|DDL|作业)\W*$"), "ddl"),
    # 课表
    (re.compile(r"^(今天|今日)(我)?(有(什么|啥|哪些)?)?\s*课\W*$"), "schedule_today"),
    (re.compile(r"^(明天|明日)(我)?(有(什么|啥|哪些)?)?\s*课\W*$"), "schedule_tomorrow"),
    # 提醒列表
    (re.compile(r"^\s*(我的)?提醒(事项)?\s*(列表)?\W*$"), "list_reminders"),
]


def _try_quick_intent(user_text: str) -> tuple[str, str] | None:
    """如果命中预拦截规则，直接跑工具并返回 (label, html_reply)；否则返回 None。
    跳过 LLM 推理可省 5-10s/次。"""
    text = (user_text or "").strip()
    if len(text) > 50:
        return None  # 长消息留给 LLM
    for pattern, intent in _QUICK_INTENTS:
        if not pattern.match(text):
            continue
        try:
            if intent == "ddl":
                raw = agent.run_tool("get_ddls", {})
                return ("DDL", _format_ddls_for_telegram(raw))
            if intent == "schedule_today":
                # tool_get_schedule expects ISO date or ""=today (no zh keywords).
                raw = agent.run_tool("get_schedule", {"query_type": "day", "date": ""})
                return (t("bots.schedule.today"), _format_schedule_for_telegram(raw, t("bots.today")))
            if intent == "schedule_tomorrow":
                import datetime as _d
                from telecom_agent.campus.synapses import PARIS_TZ
                _tmr = (_d.datetime.now(PARIS_TZ).date() + _d.timedelta(days=1)).isoformat()
                raw = agent.run_tool("get_schedule", {"query_type": "day", "date": _tmr})
                return (t("bots.schedule.tomorrow"), _format_schedule_for_telegram(raw, t("bots.tomorrow")))
            if intent == "list_reminders":
                raw = agent.run_tool("list_reminders", {})
                return (t("bots.reminders.label"), _format_reminders_for_telegram(raw))
        except Exception:
            return None  # 工具失败时退回到 LLM
    return None


def _format_ddls_for_telegram(raw_json: str) -> str:
    """Render tool_get_ddls JSON (Moodle deadlines) as Telegram HTML.

    Telecom contract: each item has due ('YYYY-MM-DD HH:MM') / school / course /
    name / submitted / url. We hide submitted items and derive the remaining time
    from `due` in Europe/Paris (tool_get_ddls already formats `due` in that zone).
    """
    try:
        data = json.loads(raw_json)
    except Exception:
        return t("bots.ddl.failed")
    total = len(data.get("ddls") or [])
    ddls = [d for d in (data.get("ddls") or []) if not d.get("submitted")]
    if not ddls:
        return t("bots.ddl.empty")
    from telecom_agent.campus.synapses import PARIS_TZ
    now = _dt.datetime.now(PARIS_TZ).replace(tzinfo=None)
    lines = [t("bots.ddl.title")]
    for d in ddls[:30]:
        school = (d.get("school") or "").strip()
        course = (d.get("course") or "").strip()
        name = (d.get("name") or t("bots.ddl.unnamed")).strip()
        due = d.get("due") or ""
        left = ""
        try:
            due_dt = _dt.datetime.strptime(due, "%Y-%m-%d %H:%M")
            hours = (due_dt - now).total_seconds() / 3600
            if hours < 0:
                left = t("bots.ddl.overdue")
            elif hours < 24:
                left = t("bots.ddl.hours_left", count=int(hours))
            else:
                left = t("bots.ddl.days_left", count=int(hours / 24))
        except Exception:
            left = ""
        lines.append(f"• <b>{name}</b>")
        meta_parts = [p for p in (school, course) if p]
        if meta_parts:
            lines.append("  " + " · ".join(meta_parts))
        tail = f"  📅 {due}" + (f" · {left}" if left else "")
        lines.append(tail.rstrip())
    if total > 30:
        lines.append(t("bots.truncated", count=total, limit=30))
    return "\n".join(lines)


def _format_schedule_for_telegram(raw_json: str, label: str) -> str:
    """Render tool_get_schedule JSON (SynapseS events) as Telegram HTML.

    Telecom contract: data['events'], each with start ('YYYY-MM-DD HH:MM') /
    end ('HH:MM') / room / school / course / type.
    """
    try:
        data = json.loads(raw_json)
    except Exception:
        return t("bots.schedule.failed")
    if data.get("error"):
        return t("bots.error", error=data["error"])
    events = data.get("events") or []
    if not events:
        return t("bots.schedule.empty", label=label)
    lines = [t("bots.schedule.title", label=label)]
    for e in events:
        name = e.get("course") or t("bots.schedule.unknown_course")
        start = e.get("start") or ""
        end = e.get("end") or ""
        start_hm = start.split(" ")[-1] if start else ""
        time_range = f"{start_hm}–{end}" if (start_hm and end) else (start_hm or end)
        room = e.get("room") or ""
        etype = e.get("type") or ""
        lines.append(f"• <b>{name}</b>")
        meta_parts = [p for p in (time_range, room, etype) if p]
        if meta_parts:
            lines.append("  " + " · ".join(meta_parts))
    return "\n".join(lines)


def _format_reminders_for_telegram(raw_json: str) -> str:
    try:
        data = json.loads(raw_json)
    except Exception:
        return t("bots.reminders.failed")
    reminders = data.get("reminders") or []
    if not reminders:
        return t("bots.reminders.empty")
    lines = [t("bots.reminders.title")]
    for r in reminders[:30]:
        title = (r.get("title") or "").strip()
        start = r.get("start") or ""
        end = r.get("end") or ""
        when = start or end or ""
        line = f"• <b>{title}</b>"
        if when:
            line += f"\n  📅 {when}"
        lines.append(line)
    return "\n".join(lines)


# ── Markdown → Telegram HTML 转换 ────────────────────────────────────────────

def _latex_to_unicode(text: str) -> str:
    r"""
    将 LaTeX 数学公式转换为可读的 Unicode 文本。
    处理行内公式 \(...\) 和块级公式 \[...\] 及 $$...$$。
    """
    import re as _re

    _SYMBOLS = [
        # 分数优先（嵌套时需多次迭代）
        (r"\\frac\{([^{}]+)\}\{([^{}]+)\}", r"(\1)/(\2)"),
        # 希腊字母
        (r"\\omega", "ω"), (r"\\alpha", "α"), (r"\\beta", "β"), (r"\\gamma", "γ"),
        (r"\\delta", "δ"), (r"\\epsilon", "ε"), (r"\\theta", "θ"), (r"\\lambda", "λ"),
        (r"\\mu", "μ"), (r"\\pi", "π"), (r"\\sigma", "σ"), (r"\\tau", "τ"),
        (r"\\phi", "φ"), (r"\\psi", "ψ"), (r"\\rho", "ρ"), (r"\\eta", "η"),
        (r"\\Omega", "Ω"), (r"\\Delta", "Δ"), (r"\\Sigma", "Σ"), (r"\\Pi", "Π"),
        (r"\\Lambda", "Λ"), (r"\\Phi", "Φ"), (r"\\Psi", "Ψ"), (r"\\Gamma", "Γ"),
        # 运算符和关系
        (r"\\times", "×"), (r"\\cdot", "·"), (r"\\div", "÷"),
        (r"\\leq", "≤"), (r"\\geq", "≥"), (r"\\neq", "≠"), (r"\\approx", "≈"),
        (r"\\pm", "±"), (r"\\mp", "∓"), (r"\\infty", "∞"),
        (r"\\Rightarrow", "⇒"), (r"\\rightarrow", "→"), (r"\\leftarrow", "←"),
        (r"\\Leftrightarrow", "⟺"), (r"\\leftrightarrow", "↔"),
        (r"\\to", "→"), (r"\\gets", "←"),
        (r"\\partial", "∂"), (r"\\nabla", "∇"), (r"\\int", "∫"), (r"\\sum", "Σ"),
        (r"\\prod", "∏"),
        (r"\\sqrt\{([^{}]+)\}", r"√(\1)"),
        (r"\\sqrt", "√"),
        # 上下标
        (r"\^2", "²"), (r"\^3", "³"), (r"\^n", "ⁿ"), (r"\^T", "ᵀ"),
        (r"_\{([^{}]+)\}", r"_\1"),
        (r"_0", "₀"), (r"_1", "₁"), (r"_2", "₂"), (r"_3", "₃"),
        (r"_n", "ₙ"), (r"_i", "ᵢ"), (r"_m", "ₘ"),
        # 其他
        (r"\\boxed\{([^{}]+)\}", r"【\1】"),
        (r"\\left", ""), (r"\\right", ""),
        (r"\\quad", "  "), (r"\\,", " "), (r"\\;", " "),
        (r"\\!", ""), (r"\\ ", " "),
        (r"\\text\{([^{}]+)\}", r"\1"),
        (r"\\mathrm\{([^{}]+)\}", r"\1"),
        (r"\\mathbf\{([^{}]+)\}", r"\1"),
        (r"\\[a-zA-Z]+", ""),
        (r"[{}]", ""),
    ]

    def _convert(expr: str) -> str:
        s = expr
        # 多次迭代处理嵌套（如 \frac{\sqrt{k}}{M}）
        for _ in range(5):
            prev = s
            for pattern, repl in _SYMBOLS:
                s = _re.sub(pattern, repl, s)
            if s == prev:
                break
        return s.strip()

    # 块级公式 \[...\] → 独立行
    text = _re.sub(
        r"\\\[(.+?)\\\]",
        lambda m: "\n" + _convert(m.group(1)) + "\n",
        text, flags=_re.DOTALL,
    )
    # 块级公式 $$...$$
    text = _re.sub(
        r"\$\$(.+?)\$\$",
        lambda m: "\n" + _convert(m.group(1)) + "\n",
        text, flags=_re.DOTALL,
    )
    # 行内公式 \(...\)
    text = _re.sub(
        r"\\\((.+?)\\\)",
        lambda m: _convert(m.group(1)),
        text, flags=_re.DOTALL,
    )
    # 行内公式 $...$（单个 $，排除 $$）
    text = _re.sub(
        r"(?<!\$)\$(?!\$)(.+?)(?<!\$)\$(?!\$)",
        lambda m: _convert(m.group(1)),
        text,
    )
    return text


def _md_to_tg_html(text: str) -> str:
    """
    将 agent 输出的 Markdown 文本转换为 Telegram 支持的 HTML 格式。
    Telegram HTML 只支持：<b> <i> <u> <s> <code> <pre> <a>
    LaTeX 公式先转换为 Unicode 可读形式。
    """
    import html as _html
    import re as _re

    # 先把 LaTeX 公式转成 Unicode
    text = _latex_to_unicode(text)

    # 1. 先转义 HTML 特殊字符（避免内容中的 < > & 被解析为标签）
    #    但要跳过已有的 HTML 标签（如日报里的 <b>）
    #    检测是否已经是 HTML：包含明确的 <b> <i> 等标签
    if _re.search(r'<(b|i|u|code|pre|a)\b[^>]*>', text):
        # 已经是 HTML 格式，直接返回
        return text

    # 转义纯文本中的 HTML 字符
    def _escape_non_tag(s: str) -> str:
        return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

    lines = text.split("\n")
    result = []

    for line in lines:
        # 水平分隔线
        if _re.match(r"^\s*[-*_]{3,}\s*$", line):
            result.append("")
            continue

        # ### 标题 → <b>
        m = _re.match(r"^#{1,6}\s+(.*)", line)
        if m:
            content = _escape_non_tag(m.group(1).strip())
            # 移除标题内的 ** 标记
            content = _re.sub(r"\*\*(.*?)\*\*", r"\1", content)
            result.append(f"<b>{content}</b>")
            continue

        # 普通行：转义后处理内联样式
        line = _escape_non_tag(line)

        # **bold** → <b>bold</b>
        line = _re.sub(r"\*\*(.*?)\*\*", r"<b>\1</b>", line)

        # *italic* 或 _italic_ → <i>italic</i>（避免误伤正常下划线）
        line = _re.sub(r"\*([^*\n]+?)\*", r"<i>\1</i>", line)

        # `code` → <code>code</code>
        line = _re.sub(r"`([^`\n]+?)`", r"<code>\1</code>", line)

        # [text](url) → <a href="url">text</a>
        line = _re.sub(r"\[([^\]]+?)\]\((https?://[^\)]+?)\)", r'<a href="\2">\1</a>', line)

        result.append(line)

    return "\n".join(result)


# ── 消息发送工具 ──────────────────────────────────────────────────────────────

def _send_chunks(chat_id: int, text: str, max_len: int = 4000, parse_mode: str = "") -> None:
    """自动分割超长消息（Telegram 限制 4096 字节）。"""
    while text:
        bot.send_message(chat_id, text[:max_len], parse_mode=parse_mode or None)
        text = text[max_len:]


def _keep_typing(chat_id: int, stop_event: threading.Event) -> None:
    """在处理期间持续发送 typing 动作（每 4 秒一次）。"""
    while not stop_event.wait(4):
        try:
            bot.send_chat_action(chat_id, "typing")
        except Exception:
            pass


# ── 权限检查 ──────────────────────────────────────────────────────────────────

def _is_authorized(chat_id: int, message) -> bool:
    if not ALLOWED_IDS:
        bot.reply_to(
            message,
            t("bots.telegram.no_allowlist", chat_id=chat_id),
            parse_mode="HTML",
        )
        return False
    if chat_id not in ALLOWED_IDS:
        bot.reply_to(message, t("bots.telegram.unauthorized", chat_id=chat_id))
        return False
    return True


# ── 命令处理 ──────────────────────────────────────────────────────────────────

@bot.message_handler(commands=["start", "help"])
def cmd_start(msg):
    chat_id = msg.chat.id
    if not _is_authorized(chat_id, msg):
        return
    bot.reply_to(msg, t("bots.telegram.help"), parse_mode="HTML")


@bot.message_handler(commands=["id"])
def cmd_id(msg):
    bot.reply_to(msg, t("bots.telegram.id", chat_id=msg.chat.id), parse_mode="HTML")


@bot.message_handler(commands=["reset"])
def cmd_reset(msg):
    if not _is_authorized(msg.chat.id, msg):
        return
    _sessions.pop(msg.chat.id, None)
    bot.reply_to(msg, t("bots.reset"))


@bot.message_handler(commands=["reminders"])
def cmd_reminders(msg):
    if not _is_authorized(msg.chat.id, msg):
        return
    result = agent.tool_list_reminders()
    active  = result.get("active", [])
    expired = result.get("expired", [])
    lines   = [f"🕐 {result['current_time']}\n"]
    if active:
        lines.append(t("bots.reminders.active", count=len(active)))
        for r in active:
            end  = f" → {r['end'][:16]}" if r.get("end") else ""
            note = f"\n   <i>{r['note']}</i>" if r.get("note") else ""
            lines.append(f"• [{r['id']}] {r['title']}  {r['start'][:16]}{end}{note}")
    else:
        lines.append(t("bots.reminders.no_active"))
    if expired:
        lines.append(t("bots.reminders.expired", count=len(expired)))
        for r in expired:
            lines.append(f"• [{r['id']}] {r['title']}")
    bot.reply_to(msg, "\n".join(lines), parse_mode="HTML")


# ── 文件 / 图片处理辅助 ───────────────────────────────────────────────────────

# 临时文件目录（每次启动复用，进程退出后由 OS 自动清理）
_TMP_DIR = Path(tempfile.mkdtemp(prefix="telecom_tg_"))


def _download_tg_file(file_id: str, filename: str) -> Path:
    """从 Telegram 服务器下载文件，保存到临时目录，返回本地路径。"""
    file_info = bot.get_file(file_id)
    file_bytes = bot.download_file(file_info.file_path)
    save_path = _TMP_DIR / filename
    save_path.write_bytes(file_bytes)
    return save_path


def _model_supports_vision(model: str) -> bool:
    """简单判断当前模型是否支持图片输入。"""
    m = model.lower()
    return any(kw in m for kw in [
        "vision", "gpt-4o", "gpt-4-turbo", "claude-3", "claude-4",
        "gemini", "qwen-vl", "qwen3vl", "glm-4v", "internvl",
        "sonnet-4", "opus-4", "haiku-4",  # Claude 4 系列（支持下划线和连字符）
    ])


def _capture_turn_multimodal(sess: dict, content: list) -> str:
    """
    与 _capture_turn 类似，但 user 消息使用多模态 content list。
    content 格式：OpenAI 多模态消息 content 数组，如
      [{"type": "text", "text": "..."}, {"type": "image_url", "image_url": {"url": "data:..."}}]
    """
    _init_messages(sess)
    turn_start = len(sess["messages"])
    sess["messages"].append({"role": "user", "content": content})

    buf = io.StringIO()
    old_stdout = sys.stdout
    sys.stdout = buf
    try:
        agent._run_one_turn(
            sess["client_box"][0],
            sess["model_box"][0],
            sess["messages"],
        )
    finally:
        sys.stdout = old_stdout

    return agent.get_turn_reply(sess["messages"], turn_start)


def _run_with_typing(chat_id: int, lock, fn):
    """在 typing 动作下运行 fn()，统一处理异常并发送结果。"""
    sess = _get_session(chat_id)
    if lock.locked():
        bot.send_message(chat_id, t("bots.busy"))
        return

    stop_typing = threading.Event()
    threading.Thread(target=_keep_typing, args=(chat_id, stop_typing), daemon=True).start()
    try:
        with lock:
            reply = fn(sess)
        html_reply = _md_to_tg_html(reply)
        _send_chunks(chat_id, html_reply, parse_mode="HTML")
    except Exception as e:
        bot.send_message(chat_id, t("bots.error", error=e))
    finally:
        stop_typing.set()


# ── 文档消息处理（PDF / 任意文件）────────────────────────────────────────────

@bot.message_handler(content_types=["document"])
def handle_document(msg):
    chat_id = msg.chat.id
    if not _is_authorized(chat_id, msg):
        return

    doc      = msg.document
    caption  = (msg.caption or "").strip()
    filename = doc.file_name or f"file_{doc.file_id[:8]}"

    lock = _locks.get(chat_id) or _get_session(chat_id) and _locks[chat_id]
    if lock.locked():
        bot.reply_to(msg, t("bots.busy"))
        return

    bot.send_chat_action(chat_id, "upload_document")

    def run():
        sess = _get_session(chat_id)
        stop_typing = threading.Event()
        threading.Thread(target=_keep_typing, args=(chat_id, stop_typing), daemon=True).start()
        try:
            # 1. 下载文件到临时目录
            local_path = _download_tg_file(doc.file_id, filename)

            # 2. 构造传给 agent 的用户消息：告知文件已保存到本地路径
            suffix = local_path.suffix.lower()
            extra_context = ""
            extract_error = ""
            # 优先走 parse router（支持多文件格式）；失败后回退到 legacy reader
            try:
                parse_result = agent.tool_parse_local_file(
                    str(local_path),
                    max_chars=4000,
                    start_page=1,
                    strategy="auto",
                )
                extracted = (parse_result or {}).get("content", "")
                if extracted:
                    parser_name = parse_result.get("parser", "unknown")
                    extra_context = t("bots.media.extracted", parser=parser_name, content=extracted[:3000])
                else:
                    extract_error = (parse_result or {}).get("error", "")
            except Exception as ex:
                extract_error = str(ex)

            # 3. 构建系统消息，明确告知 agent 文件已就绪、无需再让用户重发
            file_size_kb = local_path.stat().st_size // 1024
            user_text = t("bots.telegram.file_context", name=filename, path=local_path, size=file_size_kb)
            if extra_context:
                user_text += extra_context
            elif extract_error:
                user_text += t("bots.telegram.extract_error", error=extract_error)
            elif suffix == ".pdf":
                user_text += t("bots.telegram.read_pdf")

            user_text += t("bots.telegram.file_ready")
            user_text += t("bots.media.caption", text=caption) if caption else t("bots.media.ask_file_task")

            with lock:
                reply = _capture_turn(sess, user_text)
            _send_chunks(chat_id, _md_to_tg_html(reply), parse_mode="HTML")
        except Exception as e:
            bot.send_message(chat_id, t("bots.file_error", error=e))
        finally:
            stop_typing.set()

    threading.Thread(target=run, daemon=True).start()


# ── 图片消息处理 ──────────────────────────────────────────────────────────────

@bot.message_handler(content_types=["photo"])
def handle_photo(msg):
    chat_id = msg.chat.id
    if not _is_authorized(chat_id, msg):
        return

    caption = (msg.caption or "").strip()
    # 取最高分辨率（photos[-1]）
    photo   = msg.photo[-1]
    lock = _locks.get(chat_id) or _get_session(chat_id) and _locks[chat_id]
    if lock.locked():
        bot.reply_to(msg, t("bots.busy"))
        return

    bot.send_chat_action(chat_id, "typing")

    def run():
        sess = _get_session(chat_id)
        stop_typing = threading.Event()
        threading.Thread(target=_keep_typing, args=(chat_id, stop_typing), daemon=True).start()
        try:
            local_path = _download_tg_file(photo.file_id, f"photo_{photo.file_id[:8]}.jpg")
            model = sess["model_box"][0]

            if _model_supports_vision(model):
                # 读取图片并 base64 编码，构造多模态消息
                img_bytes = local_path.read_bytes()
                b64 = base64.b64encode(img_bytes).decode()
                content: list = []
                if caption:
                    content.append({"type": "text", "text": caption})
                else:
                    content.append({"type": "text", "text": t("bots.media.image_prompt")})
                # Anthropic 与 OpenAI 的图片块格式不同，按当前模型选择
                if agent._is_anthropic_model(model):
                    content.append({
                        "type": "image",
                        "source": {
                            "type": "base64",
                            "media_type": "image/jpeg",
                            "data": b64,
                        },
                    })
                else:
                    content.append({
                        "type": "image_url",
                        "image_url": {"url": f"data:image/jpeg;base64,{b64}"},
                    })
                with lock:
                    reply = _capture_turn_multimodal(sess, content)
            else:
                # 不支持视觉的模型：以文本说明代替
                user_text = t("bots.telegram.no_vision", path=local_path, model=model)
                user_text += t("bots.media.caption", text=caption) if caption else t("bots.media.no_caption")
                with lock:
                    reply = _capture_turn(sess, user_text)

            _send_chunks(chat_id, _md_to_tg_html(reply), parse_mode="HTML")
        except Exception as e:
            bot.send_message(chat_id, t("bots.image_error", error=e))
        finally:
            stop_typing.set()

    threading.Thread(target=run, daemon=True).start()


# ── 普通消息处理 ──────────────────────────────────────────────────────────────

@bot.message_handler(func=lambda m: True)
def handle_text(msg):
    chat_id = msg.chat.id
    cfg = _load_cfg()
    if not cfg.get("telegram_enabled", True):
        return
    if not _is_authorized(chat_id, msg):
        return
    if not msg.text:
        bot.reply_to(msg, t("bots.telegram.unsupported_message"))
        return

    sess = _get_session(chat_id)
    lock = _locks[chat_id]

    if lock.locked():
        bot.reply_to(msg, t("bots.busy"))
        return

    user_text = msg.text.strip()

    # ── 预拦截：高频问题直接调工具，跳过 LLM ─────────────────────────────
    quick = _try_quick_intent(user_text)
    if quick is not None:
        _, html_reply = quick
        try:
            bot.send_chat_action(chat_id, "typing")
            _send_chunks(chat_id, html_reply, parse_mode="HTML")
        except Exception as e:
            bot.send_message(chat_id, t("bots.error", error=e))
        return

    bot.send_chat_action(chat_id, "typing")

    def run():
        # 进度状态消息：用 edit_message_text 反复更新
        progress_msg = None
        try:
            progress_msg = bot.send_message(chat_id, t("bots.thinking"))
        except Exception:
            progress_msg = None

        progress_lines: list[str] = []
        last_edit_at = [0.0]
        EDIT_THROTTLE_SEC = 0.6

        import time as _t

        def _edit_progress(force: bool = False):
            if progress_msg is None:
                return
            now = _t.monotonic()
            if not force and (now - last_edit_at[0] < EDIT_THROTTLE_SEC):
                return
            last_edit_at[0] = now
            text = "\n".join(progress_lines) or t("bots.thinking")
            try:
                bot.edit_message_text(
                    chat_id=chat_id,
                    message_id=progress_msg.message_id,
                    text=text,
                    parse_mode="HTML",
                )
            except Exception:
                pass  # 编辑失败（被删/限流）忽略，最终回复仍会单独发

        def on_progress(event_type: str, payload: dict):
            if event_type == "tool_start":
                label = agent._TOOL_LABELS.get(payload["name"], payload["name"])
                progress_lines.append(f"⚙️ {label}…")
                _edit_progress()
            elif event_type == "tool_end":
                if progress_lines:
                    label = agent._TOOL_LABELS.get(payload["name"], payload["name"])
                    elapsed = payload.get("elapsed_ms", 0)
                    sec = elapsed / 1000
                    progress_lines[-1] = t("bots.tool_completed", label=label, seconds=sec)
                    _edit_progress(force=True)
            elif event_type == "first_token":
                progress_lines.append(t("bots.generating"))
                _edit_progress(force=True)

        def on_tool_result(tool_name: str, fn_args: dict, result_str: str):
            """工具执行完后，如果是文件下载类工具，把文件发给用户。"""
            if tool_name not in ("download_assignments",):
                return
            import json as _j
            try:
                data = _j.loads(result_str)
            except Exception:
                return
            # files 是字符串路径列表（来自 ddl_checker.download_assignments）
            for item in data.get("items", []):
                for f in item.get("files", []):
                    path_str = f if isinstance(f, str) else f.get("path", "")
                    if not path_str:
                        continue
                    p = Path(path_str)
                    if not p.exists():
                        continue
                    try:
                        with p.open("rb") as fh:
                            bot.send_document(chat_id, fh, visible_file_name=p.name)
                    except Exception as e:
                        bot.send_message(chat_id, t("bots.telegram.send_file_error", name=p.name, error=e))

        try:
            with lock:
                reply = _streamed_turn(sess, user_text, on_progress, on_tool_result)
            html_reply = _md_to_tg_html(reply) if reply else t("bots.done")
            # 删除进度消息，发送最终回复（避免长留闪烁信息）
            if progress_msg is not None:
                try:
                    bot.delete_message(chat_id, progress_msg.message_id)
                except Exception:
                    pass
            _send_chunks(chat_id, html_reply, parse_mode="HTML")
        except Exception as e:
            try:
                if progress_msg is not None:
                    bot.delete_message(chat_id, progress_msg.message_id)
            except Exception:
                pass
            bot.send_message(chat_id, t("bots.error", error=e))

    threading.Thread(target=run, daemon=True).start()


# ── 公共函数（供 remind_check.py 调用） ──────────────────────────────────────

def send_reminder_via_telegram(title: str, subtitle: str, body: str) -> None:
    """
    向 telegram_allowed_ids 中所有用户推送提醒通知。
    由 remind_check.py 在找到匹配提醒时调用。
    """
    allowed = set(int(x) for x in _load_cfg().get("telegram_allowed_ids", []))
    if not allowed:
        return
    text = f"🔔 <b>{title}</b>\n<i>{subtitle}</i>"
    if body:
        text += f"\n{body}"
    _bot = telebot.TeleBot(BOT_TOKEN)
    for uid in allowed:
        try:
            _bot.send_message(uid, text, parse_mode="HTML")
        except Exception as e:
            print(t("bots.telegram.push_error", user_id=uid, error=e))


# ── 入口 ──────────────────────────────────────────────────────────────────────

import time as _time


def _wait_for_network(max_wait: int = 120, interval: int = 5) -> "telebot.types.User":
    """等待网络就绪后获取 bot 信息，开机时 DNS 可能尚未就绪，故加重试。"""
    deadline = _time.monotonic() + max_wait
    attempt = 0
    while True:
        attempt += 1
        try:
            return bot.get_me()
        except Exception as e:
            remaining = deadline - _time.monotonic()
            if remaining <= 0:
                print(t("bots.telegram.network_timeout", seconds=max_wait, error=e))
                raise
            wait = min(interval, remaining)
            print(t("bots.telegram.network_retry", attempt=attempt, seconds=wait, error=e))
            _time.sleep(wait)


if __name__ == "__main__":
    if "--test" in sys.argv:
        me = bot.get_me()
        print(t("bots.telegram.connected", username=me.username, name=me.first_name))
        print(t("bots.telegram.allowlist", ids=ALLOWED_IDS or t("bots.telegram.allowlist_unset")))
        sys.exit(0)

    me = _wait_for_network()
    print(t("bots.telegram.started", username=me.username))
    print(t("bots.telegram.allowlist", ids=ALLOWED_IDS or t("bots.telegram.allowlist_unset")))

    # ── 启动上线通知 ──────────────────────────────────────────────────────────
    if ALLOWED_IDS:
        startup_time = _dt.datetime.now().strftime("%H:%M")
        startup_text = t("bots.telegram.online", time=startup_time)
        for _uid in ALLOWED_IDS:
            try:
                bot.send_message(_uid, startup_text, parse_mode="HTML")
            except Exception as _e:
                print(t("bots.telegram.startup_error", user_id=_uid, error=_e))

    # 向 Telegram 服务器注册命令列表，用户输入 / 时会弹出自动补全菜单
    from telebot.types import BotCommand
    bot.set_my_commands([
        BotCommand("reminders", t("bots.command.reminders")),
        BotCommand("reset", t("bots.command.reset")),
        BotCommand("id", t("bots.command.id")),
        BotCommand("help", t("bots.command.help")),
    ])
    print(t("bots.telegram.commands_registered", count=4))
    print(t("bots.waiting"))
    bot.infinity_polling(timeout=30, long_polling_timeout=30)
