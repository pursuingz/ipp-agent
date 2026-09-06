#!/usr/bin/env python3
"""
remind_check.py — 后台提醒检查脚本，由后台计划任务每分钟调用。

逻辑：
  - 读取 reminders.json
  - 若某条提醒的 start 或 end 距现在不超过 NOTIFY_WINDOW 分钟，发送系统通知
    - 若发现未提交作业已进入最后 DDL_GUARD_WINDOW_MINUTES 分钟，触发紧急保底提醒
  - 用 remind_state.json 记录已发送的通知，避免重复弹出
  - 若提醒已过期超过 EXPIRE_CLEANUP_HOURS 小时，自动从列表移除

用法：
  python3 remind_check.py            # 正常后台运行（计划任务调用）
  python3 remind_check.py --test     # 打印将要触发的通知，不实际弹出
  python3 remind_check.py --list     # 打印当前所有提醒状态

可选配置（config.json）：
    ddl_deadline_guard_enabled   : 是否启用 DDL 紧急保底提醒，默认 true
    ddl_deadline_guard_minutes   : 距截止多少分钟内触发，默认 5
    ddl_deadline_guard_open_url  : 触发时是否自动打开作业提交页，默认 true
"""

import json
import subprocess
import sys
from datetime import datetime, timedelta
from html import escape
from pathlib import Path
from telecom_agent.paths import REMINDERS_PATH, REMIND_CHECK_LOG_PATH, REMIND_STATE_PATH
from telecom_agent.campus.synapses import PARIS_TZ
from telecom_agent.config import ConfigStore
from telecom_agent.i18n import get_language, t

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# ── 配置 ────────────────────────────────────────────────────────────────────
STATE_PATH         = REMIND_STATE_PATH   # 记录已发送通知
LOG_PATH           = REMIND_CHECK_LOG_PATH

NOTIFY_WINDOW      = 30    # 提前多少分钟发通知
EXPIRE_CLEANUP_HOURS = 24  # 过期超过多少小时后自动清理
DDL_GUARD_WINDOW_MINUTES = 5

# ── 工具函数 ─────────────────────────────────────────────────────────────────

def _log(msg: str) -> None:
    ts = datetime.now(PARIS_TZ).strftime("%Y-%m-%d %H:%M:%S")
    line = f"[{ts}] {msg}"
    print(line)
    try:
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(line + "\n")
        # 限制日志大小：超过 200KB 截断到最后 100KB
        if LOG_PATH.stat().st_size > 200 * 1024:
            content = LOG_PATH.read_bytes()
            LOG_PATH.write_bytes(content[-100 * 1024:])
    except Exception:
        pass


def _load_reminders() -> list[dict]:
    if not REMINDERS_PATH.exists():
        return []
    try:
        return json.loads(REMINDERS_PATH.read_text(encoding="utf-8")).get("reminders", [])
    except Exception as e:
        _log(t("notifications.reminder.load_failed", error=type(e).__name__))
        return []


def _save_reminders(reminders: list[dict]) -> None:
    from telecom_agent.paths import atomic_write_json
    atomic_write_json(REMINDERS_PATH, {"reminders": reminders})


def _load_state() -> dict:
    from telecom_agent.paths import read_json_safe
    return read_json_safe(STATE_PATH, default={})


def _save_state(state: dict) -> None:
    """原子写入；失败时仍抛出异常，让调用方决定是否回滚已发送标记。"""
    from telecom_agent.paths import atomic_write_json
    atomic_write_json(STATE_PATH, state)


def _parse_dt(s: str) -> datetime | None:
    if not s:
        return None
    try:
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=PARIS_TZ)
        return dt
    except Exception:
        return None


def _load_cfg() -> dict:
    try:
        cfg = ConfigStore()
        cfg.reload_if_changed()
        return cfg.raw()
    except Exception as e:
        _log(t("notifications.config.failed", error=type(e).__name__))
        return {}


def _open_url(url: str) -> None:
    if not url:
        return
    try:
        if sys.platform == "darwin":
            subprocess.run(["open", url], check=True, capture_output=True, timeout=5)
        elif sys.platform == "win32":
            subprocess.run(["start", url], shell=True, timeout=5)
        else:
            subprocess.run(["xdg-open", url], check=True, capture_output=True, timeout=5)
    except Exception as e:
        _log(t("notifications.reminder.open_failed", url=url, error=type(e).__name__))


def _ddl_guard_key(item: dict) -> str:
    due = item.get("due")
    if isinstance(due, datetime):
        due_text = due.isoformat()
    else:
        due_text = str(due)
    return f"ddl-guard:{item.get('school','')}:{item.get('course','')}:{item.get('name','')}:{due_text}"


def _load_pending_ddls() -> list[dict]:
    """拉取所有启用学校的 Moodle 未来 DDL，仅保留未提交项。"""
    try:
        from telecom_agent.campus.ddl import collect_ddls
        items = collect_ddls(include_past=False)
    except Exception as e:
        _log(t("notifications.reminder.ddl_failed", error=type(e).__name__))
        return []
    return [item for item in items if not item.get("submitted")]


def _check_deadline_guard(state: dict, test_mode: bool = False) -> bool:
    lang = get_language()
    cfg = _load_cfg()
    if cfg.get("ddl_deadline_guard_enabled", True) is False:
        return False

    window_minutes = int(cfg.get("ddl_deadline_guard_minutes", DDL_GUARD_WINDOW_MINUTES))
    auto_open_url = bool(cfg.get("ddl_deadline_guard_open_url", True))

    now = datetime.now(PARIS_TZ)
    window = timedelta(minutes=window_minutes)
    changed_state = False

    for item in _load_pending_ddls():
        due = item.get("due")
        if not isinstance(due, datetime):
            continue
        if not (now <= due <= now + window):
            continue

        key = _ddl_guard_key(item)
        if key in state:
            continue

        minutes_left = max(0, int((due - now).total_seconds() // 60))
        course = item.get("course") or t("notifications.reminder.unknown_course", lang=lang)
        assignment = item.get("name") or t("notifications.reminder.unknown_assignment", lang=lang)
        title = f"{course} · {assignment}"
        subtitle = t("notifications.reminder.guard_due", lang=lang, minutes=minutes_left)
        lines = [t("notifications.reminder.school", lang=lang, school=item.get("school", ""))]

        assignment_url = item.get("url", "")
        if assignment_url:
            lines.append(t("notifications.reminder.submission", lang=lang, url=assignment_url))

        lines.append(t("notifications.reminder.guard_note", lang=lang))
        body = "\n".join(lines)

        prefix = t("notifications.reminder.test_prefix", lang=lang) if test_mode else ""
        _log(t("notifications.reminder.guard_triggered", lang=lang, prefix=prefix, title=title, subtitle=subtitle))
        if not test_mode:
            _send_notification("⚠️ " + t("notifications.reminder.guard_title", lang=lang), subtitle, f"{title}\n{body}")
            if assignment_url and auto_open_url:
                _open_url(assignment_url)

        state[key] = now.isoformat()
        changed_state = True

    return changed_state


def _send_notification(title: str, subtitle: str, body: str) -> None:
    """同时推送系统通知 + Telegram 消息（若已配置）。支持 macOS / Windows / Linux。"""
    # ── 跨平台系统通知 ────────────────────────────────────────────────────
    message = f"{subtitle}\n{body}" if body else subtitle
    try:
        from plyer import notification as _plyer_notif  # type: ignore
        _plyer_notif.notify(
            title=title,
            message=message,
            app_name="Telecom Agent",
            timeout=10,
        )
    except Exception:
        # plyer 不可用时，降级到各平台原生方式
        try:
            if sys.platform == "darwin":
                def esc(s: str) -> str:
                    return s.replace("\\", "\\\\").replace('"', '\\"')
                script = (
                    f'display notification "{esc(body)}" '
                    f'with title "{esc(title)}" '
                    f'subtitle "{esc(subtitle)}"'
                )
                subprocess.run(["osascript", "-e", script],
                               check=True, capture_output=True, timeout=5)
            elif sys.platform == "win32":
                # Windows 10+ 内置 PowerShell 通知（不依赖第三方库）
                ps_script = (
                    "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, "
                    "ContentType = WindowsRuntime] | Out-Null; "
                    "$template = [Windows.UI.Notifications.ToastNotificationManager]"
                    "::GetTemplateContent([Windows.UI.Notifications.ToastTemplateType]::ToastText02); "
                    f'$template.GetElementsByTagName("text")[0].AppendChild($template.CreateTextNode("{title}")) | Out-Null; '
                    f'$template.GetElementsByTagName("text")[1].AppendChild($template.CreateTextNode("{message}")) | Out-Null; '
                    "$toast = [Windows.UI.Notifications.ToastNotification]::new($template); "
                    "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('Telecom Agent').Show($toast)"
                )
                subprocess.run(["powershell", "-Command", ps_script],
                               capture_output=True, timeout=10)
            else:
                subprocess.run(["notify-send", title, message],
                               check=True, capture_output=True, timeout=5)
        except Exception as e:
            _log(t("notifications.reminder.system_failed", error=type(e).__name__))

    # ── Telegram 推送 ─────────────────────────────────────────────────────
    try:
        cfg = _load_cfg()
        if not cfg.get("telegram_enabled", True):
            return
        token       = cfg.get("telegram_token", "")
        allowed_ids = [int(x) for x in cfg.get("telegram_allowed_ids", [])]
        if not token or not allowed_ids:
            return
        import urllib.request
        text = f"🔔 <b>{escape(title, quote=False)}</b>\n<i>{escape(subtitle, quote=False)}</i>"
        if body:
            text += "\n" + escape(body, quote=False)
        for uid in allowed_ids:
            url  = f"https://api.telegram.org/bot{token}/sendMessage"
            data = json.dumps({"chat_id": uid, "text": text, "parse_mode": "HTML"}).encode()
            req  = urllib.request.Request(url, data=data,
                                          headers={"Content-Type": "application/json"})
            urllib.request.urlopen(req, timeout=10)
        _log(t("notifications.telegram.sent", count=len(allowed_ids)))
    except Exception as e:
        _log(t("notifications.telegram.failed", error=type(e).__name__))


# ── 核心逻辑 ─────────────────────────────────────────────────────────────────

def check_and_notify(test_mode: bool = False) -> None:
    lang = get_language()
    now      = datetime.now(PARIS_TZ)
    window   = timedelta(minutes=NOTIFY_WINDOW)
    reminders = _load_reminders()
    state     = _load_state()
    changed_reminders = False
    changed_state     = False

    for r in list(reminders):
        rid   = r["id"]
        title = r["title"]
        note  = r.get("note", "")
        start_dt = _parse_dt(r.get("start", ""))
        end_dt   = _parse_dt(r.get("end", ""))

        # ── 自动清理过期条目 ──────────────────────────────────────────────
        expire_anchor = end_dt or start_dt
        if expire_anchor and expire_anchor < now - timedelta(hours=EXPIRE_CLEANUP_HOURS):
            _log(t("notifications.reminder.expired_cleanup", lang=lang, id=rid, title=title))
            reminders = [x for x in reminders if x["id"] != rid]
            changed_reminders = True
            # 清理状态
            for key in [f"{rid}:start", f"{rid}:end"]:
                state.pop(key, None)
            changed_state = True
            continue

        # ── 检查 start 通知 ───────────────────────────────────────────────
        if start_dt:
            key = f"{rid}:start"
            already_notified = key in state
            in_window = start_dt - window <= now <= start_dt + timedelta(minutes=2)
            if in_window and not already_notified:
                mins_left = int((start_dt - now).total_seconds() / 60)
                if mins_left >= 0:
                    subtitle = t("notifications.reminder.starts_in", lang=lang, minutes=mins_left)
                else:
                    subtitle = t("notifications.reminder.just_started", lang=lang)
                body = note if note else start_dt.strftime("%Y-%m-%d %H:%M")
                prefix = t("notifications.reminder.test_prefix", lang=lang) if test_mode else ""
                _log(t("notifications.reminder.start_triggered", lang=lang, prefix=prefix, id=rid, title=title, subtitle=subtitle))
                if not test_mode:
                    _send_notification("📅 " + t("notifications.reminder.title", lang=lang), subtitle, f"{title}\n{body}" if body else title)
                state[key] = now.isoformat()
                changed_state = True

        # ── 检查 end 通知 ─────────────────────────────────────────────────
        if end_dt:
            key = f"{rid}:end"
            already_notified = key in state
            in_window = end_dt - window <= now <= end_dt + timedelta(minutes=2)
            if in_window and not already_notified:
                mins_left = int((end_dt - now).total_seconds() / 60)
                if mins_left >= 0:
                    subtitle = t("notifications.reminder.due_in", lang=lang, minutes=mins_left)
                else:
                    subtitle = t("notifications.reminder.just_due", lang=lang)
                body = note if note else end_dt.strftime("%Y-%m-%d %H:%M")
                prefix = t("notifications.reminder.test_prefix", lang=lang) if test_mode else ""
                _log(t("notifications.reminder.end_triggered", lang=lang, prefix=prefix, id=rid, title=title, subtitle=subtitle))
                if not test_mode:
                    _send_notification("⏰ " + t("notifications.reminder.deadline_title", lang=lang), subtitle, f"{title}\n{body}" if body else title)
                state[key] = now.isoformat()
                changed_state = True

    if changed_reminders:
        _save_reminders(reminders)
    changed_state = _check_deadline_guard(state, test_mode=test_mode) or changed_state
    if changed_state:
        _save_state(state)


def print_list() -> None:
    """打印当前所有提醒状态（--list 模式）。"""
    lang = get_language()
    now       = datetime.now(PARIS_TZ)
    reminders = _load_reminders()
    state     = _load_state()
    if not reminders:
        print(t("notifications.reminder.empty", lang=lang))
        return
    print(t("notifications.reminder.current_time", lang=lang, time=now.strftime('%Y-%m-%d %H:%M %Z')))
    labels = [t("notifications.reminder.column." + name, lang=lang) for name in ("status", "title", "start", "end")]
    print(f"{'ID':>3}  {labels[0]:<12}  {labels[1]:<20}  {labels[2]:<20}  {labels[3]:<20}")
    print("-" * 80)
    for r in reminders:
        rid      = r["id"]
        title    = r["title"][:20]
        start_dt = _parse_dt(r.get("start", ""))
        end_dt   = _parse_dt(r.get("end", ""))

        anchor = end_dt or start_dt
        if anchor and anchor < now:
            status = t("notifications.reminder.status.expired", lang=lang)
        elif start_dt and start_dt - timedelta(minutes=NOTIFY_WINDOW) <= now:
            status = t("notifications.reminder.status.active", lang=lang)
        else:
            status = t("notifications.reminder.status.pending", lang=lang)

        s_notified = "✓" if f"{rid}:start" in state else " "
        e_notified = "✓" if f"{rid}:end" in state else " "

        start_str = start_dt.strftime("%m-%d %H:%M") + s_notified if start_dt else "-"
        end_str   = end_dt.strftime("%m-%d %H:%M") + e_notified if end_dt else "-"
        print(f"{rid:>3}  {status:<12}  {title:<20}  {start_str:<21}  {end_str}")


# ── 入口 ─────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    args = sys.argv[1:]
    if "--list" in args:
        print_list()
    elif "--test" in args:
        print(t("notifications.reminder.test_start", time=datetime.now(PARIS_TZ).strftime('%Y-%m-%d %H:%M')))
        check_and_notify(test_mode=True)
        print(t("notifications.reminder.test_done"))
    else:
        check_and_notify(test_mode=False)
