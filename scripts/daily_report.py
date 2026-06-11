#!/usr/bin/env python3
"""daily_report.py — Telecom Paris / IP Paris daily study report via Telegram.

Content: Moodle assignment DDLs + SynapseS schedule + an LLM action tip.
Usage: python daily_report.py [--test] [--type morning|noon|evening]
       --test  print only, do not push

Timezone: report *content* (the date, today/tomorrow's classes) uses
Europe/Paris. *When* it gets pushed is decided by the OS scheduler in the
host's local timezone (see telecom_agent/scheduler) — by design.
"""
import argparse
import datetime as dt
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from telecom_agent.paths import CONFIG_PATH

import agent
from telecom_agent.campus.synapses import PARIS_TZ


def _send_telegram(text: str) -> None:
    cfg = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    if not cfg.get("telegram_enabled", True):
        print("[daily_report] Telegram disabled, skip")
        return
    token = cfg.get("telegram_token", "")
    allowed = cfg.get("telegram_allowed_ids", [])
    if not token or not allowed:
        print("[daily_report] Telegram not configured, skip")
        return
    try:
        import telebot
        bot = telebot.TeleBot(token)
        for i in range(0, len(text), 3500):
            chunk = text[i:i + 3500]
            for uid in allowed:
                bot.send_message(uid, chunk, parse_mode="HTML")
        print(f"[daily_report] pushed to {len(allowed)} user(s)")
    except Exception as e:
        print(f"[daily_report] Telegram push failed: {e}")


def _schedule_date(report_type: str, now: dt.datetime) -> str:
    target = now + dt.timedelta(days=1) if report_type == "evening" else now
    return target.strftime("%Y-%m-%d")


def _collect(report_type: str, now: dt.datetime) -> dict:
    out = {}
    try:
        out["ddls"] = agent.tool_get_ddls()
    except Exception as e:
        out["ddls"] = {"error": str(e)}
    try:
        out["schedule"] = agent.tool_get_schedule(
            query_type="day", date=_schedule_date(report_type, now)
        )
    except Exception as e:
        out["schedule"] = {"error": str(e)}
    return out


def _open_ddls(ddls: dict) -> list:
    if not isinstance(ddls, dict) or ddls.get("error"):
        return []
    return [d for d in ddls.get("ddls", []) if not d.get("submitted")]


def _events(sched: dict) -> list:
    if not isinstance(sched, dict) or sched.get("error"):
        return []
    return sched.get("events", [])


def _fmt_data(data: dict, date_str: str) -> str:
    parts = [f"Date: {date_str} (Europe/Paris)"]
    ddls = data.get("ddls", {})
    items = _open_ddls(ddls)
    if isinstance(ddls, dict) and ddls.get("error"):
        parts.append(f"\n[DDLs unavailable: {ddls['error']}]")
    else:
        parts.append(f"\n[Open assignments: {len(items)}]")
        for it in items[:20]:
            parts.append(
                f"  - {it.get('due','')} | {it.get('school','')} | "
                f"{it.get('course','')} | {it.get('name','')}"
            )
    sched = data.get("schedule", {})
    if isinstance(sched, dict) and sched.get("error"):
        parts.append(f"\n[Schedule unavailable: {sched['error']}]")
    else:
        evs = _events(sched)
        parts.append(f"\n[Classes: {len(evs)}]")
        for e in evs[:12]:
            parts.append(
                f"  - {e.get('start','')}-{e.get('end','')} | "
                f"{e.get('course','')} | {e.get('room','')}"
            )
    return "\n".join(parts)


_TYPE_HINT = {
    "morning": "today's classes + assignments due today + a short morning tip",
    "noon": "afternoon/evening classes + near deadlines + a midday tip",
    "evening": "today's recap + tomorrow's classes + an evening tip",
}


def build_report(report_type: str = "evening") -> str:
    now = dt.datetime.now(PARIS_TZ)
    date_str = now.strftime("%Y-%m-%d")
    data = _collect(report_type, now)
    data_ctx = _fmt_data(data, date_str)
    hint = _TYPE_HINT.get(report_type, _TYPE_HINT["evening"])
    sched_label = "Tomorrow's classes" if report_type == "evening" else "Today's classes"
    prompt = f"""You are a friendly study assistant for a Telecom Paris / IP Paris student. \
Write a concise daily study report. Mirror the language of the course names (French or English).

Rules:
- Telegram HTML only (<b> <i>); no Markdown, no * or # characters.
- Friendly and brief, like a message from a friend.
- This is the {report_type} report ({hint}).
- Output exactly this structure (one blank line between sections):

(line 1) a title with the date {date_str}
Assignments: items due today / this week (or "nothing urgent"); note time left.
{sched_label}: course name + time (or "no classes").
Suggestion: 1-2 concrete tips based on deadline pressure.

Data:
{data_ctx}"""
    try:
        from telecom_agent.agent.chat_loop import load_agent_config
        from telecom_agent.agent.runner import _make_client
        cfg = load_agent_config()
        client = _make_client(cfg)
        resp = client.chat.completions.create(
            model=cfg["model"],
            messages=[{"role": "user", "content": prompt}],
            timeout=60,
        )
        text = resp.choices[0].message.content or ""
        cleaned = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL).strip()
        return cleaned or _fallback(data, date_str)
    except Exception as e:
        return _fallback(data, date_str, str(e))


def _fallback(data: dict, date_str: str, err: str = "") -> str:
    lines = [f"<b>{date_str} - daily report</b>", ""]
    items = _open_ddls(data.get("ddls", {}))
    lines.append("<b>Assignments</b>")
    if items:
        for it in items[:10]:
            lines.append(f"  - {it.get('due','')} {it.get('course','')} {it.get('name','')}")
    else:
        lines.append("  nothing urgent")
    lines.append("")
    lines.append("<b>Classes</b>")
    evs = _events(data.get("schedule", {}))
    if evs:
        for e in evs:
            lines.append(f"  - {e.get('start','')}-{e.get('end','')} {e.get('course','')} {e.get('room','')}")
    else:
        lines.append("  no classes")
    if err:
        lines.append(f"\n<i>(LLM unavailable: {err})</i>")
    return "\n".join(lines)


def main() -> None:
    p = argparse.ArgumentParser(description="Telecom daily study report")
    p.add_argument("--test", action="store_true", help="print only, do not push")
    p.add_argument("--type", default="evening",
                   choices=["morning", "noon", "evening"], help="report slot")
    args = p.parse_args()
    report = build_report(report_type=args.type)
    print(report)
    if not args.test:
        _send_telegram(report)


if __name__ == "__main__":
    main()
