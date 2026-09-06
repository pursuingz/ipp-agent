#!/usr/bin/env python3
"""
care_check.py — 定时主动关怀脚本

每天运行两次（如早8点 / 晚10点），读取用户画像，
根据情绪状态、近期事件、作息等信息判断是否需要发送关怀消息，
并通过 Telegram Bot 推送给白名单用户。

时间一律按 Europe/Paris 计算（作息时段、冷却期判断），与校园数据保持同一时区。

调度方式：由 launchd（macOS）或 Task Scheduler（Windows）定时触发。
"""

import sys
from html import escape
from pathlib import Path
from datetime import datetime, timedelta

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from telecom_agent.paths import (
    USER_PROFILE_PATH,
    CARE_STATE_PATH,
    ENV_PATH,
    atomic_write_json,
    read_json_safe,
)
from telecom_agent.campus.synapses import PARIS_TZ
from telecom_agent.config import ConfigStore
from telecom_agent.i18n import get_language, t
from dotenv import load_dotenv
load_dotenv(ENV_PATH)

# ── 关怀冷却期（同一类型的关怀最少间隔多少小时）────────────────────────────
_CARE_COOLDOWN: dict[str, int] = {
    "morning":    22,   # 早安关怀
    "evening":    22,   # 晚间关怀
    "ddl_urgent": 6,    # 紧急 DDL 提醒
    "stress":     12,   # 压力关怀
    "mood_low":   8,    # 情绪低落关怀
    "late_night": 8,    # 熬夜提醒
    "birthday":   23,   # 生日
    "exam":       6,    # 考试前提醒
}


def _load_profile() -> dict:
    return read_json_safe(USER_PROFILE_PATH, default={})


def _load_care_state() -> dict:
    return read_json_safe(CARE_STATE_PATH, default={})


def _save_care_state(state: dict) -> None:
    """原子写入关怀状态。"""
    try:
        atomic_write_json(CARE_STATE_PATH, state)
    except Exception as e:
        # 写入失败保留旧状态，下次冷却期判断仍用旧时间戳；好过把状态丢空
        print("[care_check] " + t("notifications.care.state_failed", error=type(e).__name__), flush=True)


def _can_send(state: dict, care_type: str) -> bool:
    """检查该类型的关怀是否已过冷却期。"""
    last_ts = state.get(f"last_{care_type}")
    if not last_ts:
        return True
    try:
        last_dt = datetime.fromisoformat(last_ts)
        # 兼容历史 naive 时间戳（之前版本写入时未带时区）
        if last_dt.tzinfo is None:
            last_dt = last_dt.replace(tzinfo=PARIS_TZ)
        cooldown_h = _CARE_COOLDOWN.get(care_type, 12)
        return datetime.now(PARIS_TZ) - last_dt > timedelta(hours=cooldown_h)
    except Exception:
        return True


def _mark_sent(state: dict, care_type: str) -> None:
    state[f"last_{care_type}"] = datetime.now(PARIS_TZ).isoformat()


def _send_care(message: str) -> bool:
    """通过 Telegram 推送关怀消息，返回是否发送成功。"""
    try:
        cfg = ConfigStore()
        cfg.reload_if_changed()
        token = cfg.get("telegram_token", "")
        allowed_ids = [int(x) for x in cfg.get("telegram_allowed_ids", [])]
        if not token or not allowed_ids:
            print("[care_check] " + t("notifications.telegram.missing"), flush=True)
            return False
        import telebot
        bot = telebot.TeleBot(token)
        for uid in allowed_ids:
            try:
                bot.send_message(uid, message, parse_mode="HTML")
            except Exception as e:
                print("[care_check] " + t("notifications.telegram.user_failed", uid=uid, error=type(e).__name__), flush=True)
        return True
    except Exception as e:
        print("[care_check] " + t("notifications.care.send_failed", error=type(e).__name__), flush=True)
        return False


def _get_urgent_ddls() -> list[dict]:
    """获取 24 小时内截止、尚未提交的 Moodle DDL 列表。"""
    try:
        from telecom_agent.campus.ddl import collect_ddls
        now = datetime.now(PARIS_TZ)
        deadline = now + timedelta(hours=24)
        urgent = []
        for item in collect_ddls(include_past=False):
            due = item.get("due")
            if due and now < due <= deadline and not item.get("submitted"):
                hours_left = int((due - now).total_seconds() / 3600)
                urgent.append({
                    "name": item["name"],
                    "course": item["course"],
                    "due": due.strftime("%Y-%m-%d %H:%M"),
                    "hours_left": hours_left,
                })
        return sorted(urgent, key=lambda x: x["hours_left"])
    except Exception as e:
        print("[care_check] " + t("notifications.care.ddl_failed", error=type(e).__name__), flush=True)
        return []


def run_care_check() -> None:
    lang = get_language()
    now = datetime.now(PARIS_TZ)
    hour = now.hour
    profile = _load_profile()
    state = _load_care_state()
    messages_to_send: list[str] = []
    care_types_sent: list[str] = []

    name = profile.get("name", "")
    greeting = t("notifications.care.greeting", lang=lang, name=escape(name, quote=False)) if name else ""
    stress = profile.get("stress_level", "")
    mood = profile.get("mood", "")
    sleep_pattern = profile.get("sleep_pattern", "")
    recent_events = profile.get("recent_events", [])
    care_notes = profile.get("care_notes", [])

    # ── 早安关怀（7:00-9:00）──────────────────────────────────────────────
    if 7 <= hour < 9 and _can_send(state, "morning"):
        lines = ["☀️ " + t("notifications.care.morning", lang=lang, greeting=greeting)]

        # 检查今日 DDL
        urgent_ddls = _get_urgent_ddls()
        if urgent_ddls:
            lines.append("\n⚠️ " + t("notifications.care.due_soon", lang=lang, count=len(urgent_ddls)))
            for ddl in urgent_ddls[:3]:
                item = escape(f"• {ddl['course']} · {ddl['name']}", quote=False)
                lines.append(item + "  " + t("notifications.care.hours_left", lang=lang, hours=ddl["hours_left"]))

        # 考试加油
        exam_events = [e for e in recent_events if "考" in e or "exam" in e.lower()]
        if exam_events:
            lines.append("\n🎯 " + t("notifications.care.exam", lang=lang, event=escape(exam_events[0], quote=False)))

        # 压力高时额外鼓励
        if stress in ("high", "overwhelmed"):
            lines.append("\n💪 " + t("notifications.care.stress", lang=lang))

        messages_to_send.append("\n".join(lines))
        care_types_sent.append("morning")

    # ── 晚间关怀（21:30-23:00）────────────────────────────────────────────
    elif 21 <= hour < 23 and _can_send(state, "evening"):
        lines = ["🌙 " + t("notifications.care.evening", lang=lang, greeting=greeting)]

        # 明日 DDL
        urgent_ddls = _get_urgent_ddls()
        if urgent_ddls:
            lines.append("\n⏰ " + t("notifications.care.due_soon", lang=lang, count=len(urgent_ddls)))
            for ddl in urgent_ddls[:2]:
                lines.append(escape(f"• {ddl['course']} · {ddl['name']}", quote=False))

        if mood in ("tired", "anxious", "sad"):
            lines.append("\n🫂 " + t("notifications.care.rest_tired", lang=lang))
        else:
            lines.append("\n" + t("notifications.care.rest", lang=lang))

        messages_to_send.append("\n".join(lines))
        care_types_sent.append("evening")

    # ── 熬夜提醒（0:00-2:00）─────────────────────────────────────────────
    elif 0 <= hour < 2 and _can_send(state, "late_night"):
        if sleep_pattern == "late_night" or mood in ("anxious", "tired"):
            msg = "🌙 " + t("notifications.care.late_night", lang=lang, greeting=greeting)
            messages_to_send.append(msg)
            care_types_sent.append("late_night")

    # ── 情绪关怀（任何时段，基于 mood 字段）──────────────────────────────
    if mood == "sad" and _can_send(state, "mood_low") and not messages_to_send:
        msg = "🤗 " + t("notifications.care.mood_low", lang=lang, greeting=greeting)
        messages_to_send.append(msg)
        care_types_sent.append("mood_low")

    # ── 特殊关怀备注（care_notes）─────────────────────────────────────────
    if care_notes and 8 <= hour < 22 and _can_send(state, "stress") and not messages_to_send:
        note = care_notes[0]  # 取第一条
        msg = "📌 " + t("notifications.care.note", lang=lang, greeting=greeting, note=escape(note, quote=False))
        messages_to_send.append(msg)
        care_types_sent.append("stress")

    # ── 发送并记录 ──────────────────────────────────────────────────────
    if messages_to_send:
        for msg in messages_to_send:
            sent = _send_care(msg)
            if sent:
                print("[care_check] " + t("notifications.care.sent", lang=lang, preview=msg[:30] + "..."), flush=True)
        for ct in care_types_sent:
            _mark_sent(state, ct)
        _save_care_state(state)
    else:
        print("[care_check] " + t("notifications.care.idle", lang=lang, time=now.strftime('%H:%M')), flush=True)


if __name__ == "__main__":
    run_care_check()
