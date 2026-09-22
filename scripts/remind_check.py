#!/usr/bin/env python3
"""
remind_check.py — 后台提醒检查脚本，由后台计划任务每分钟调用。

逻辑：
  - 读取 reminders.json
  - start/end 到点后才通知，最多补发迟到 5 分钟的提醒
    - 若发现未提交作业已进入最后 DDL_GUARD_WINDOW_MINUTES 分钟，触发紧急保底提醒
  - 用 remind_state.json 记录渠道已接受的请求，不代表用户已收到
  - 超出补发窗口的提醒保留原数据，可通过 --list 查看；不自动清理
  - 同一实例的重叠检查由文件锁去重，--test 不发送或写入通知状态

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
from datetime import datetime
from html import escape
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from telecom_agent.paths import REMINDERS_PATH, REMIND_CHECK_LOG_PATH, REMIND_STATE_PATH
from telecom_agent.campus.synapses import PARIS_TZ
from telecom_agent.config import ConfigStore
from telecom_agent.i18n import get_language, t
from telecom_agent.reminders import (
    notification_accepted, notification_key, reminder_check_lock, timing_status,
)

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# ── 配置 ────────────────────────────────────────────────────────────────────
STATE_PATH         = REMIND_STATE_PATH   # 渠道接受记录；保留旧键，不代表已送达
LOG_PATH           = REMIND_CHECK_LOG_PATH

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
    # Unknown/corrupt state must not turn into permission to resend everything.
    try:
        state = json.loads(STATE_PATH.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    if not isinstance(state, dict):
        raise ValueError("invalid_reminder_state")
    return state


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


def _submission_url(value: str) -> str:
    """Public submission link only: no userinfo, fragments or opaque queries."""
    if not isinstance(value, str) or any(ord(char) < 32 for char in value):
        return ""
    try:
        parsed = urlsplit(value)
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            return ""
        host = parsed.hostname
        if ":" in host:
            host = f"[{host}]"
        if parsed.port is not None:
            host += f":{parsed.port}"
        # Moodle assignment navigation needs only its numeric resource ID.
        query = urlencode([(key, val) for key, val in parse_qsl(parsed.query)
                           if key == "id" and val.isascii() and val.isdigit()])
        return urlunsplit((parsed.scheme, host, parsed.path, query, ""))
    except ValueError:
        return ""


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


def _check_deadline_guard(state: dict, test_mode: bool = False, *, save_state=None, pending=None) -> bool:
    lang = get_language()
    cfg = _load_cfg()
    if cfg.get("ddl_deadline_guard_enabled", True) is False:
        return False

    window_minutes = int(cfg.get("ddl_deadline_guard_minutes", DDL_GUARD_WINDOW_MINUTES))
    auto_open_url = bool(cfg.get("ddl_deadline_guard_open_url", True))

    changed_state = False

    for item in (_load_pending_ddls() if pending is None else pending):
        now = datetime.now(PARIS_TZ)
        due = item.get("due")
        if not isinstance(due, datetime):
            continue
        if due.tzinfo is None:
            due = due.replace(tzinfo=PARIS_TZ)
        seconds_left = due.timestamp() - now.timestamp()
        if not 0 <= seconds_left <= window_minutes * 60:
            continue

        key = _ddl_guard_key(item)
        if key in state:
            continue

        minutes_left = int(seconds_left // 60)
        course = item.get("course") or t("notifications.reminder.unknown_course", lang=lang)
        assignment = item.get("name") or t("notifications.reminder.unknown_assignment", lang=lang)
        title = f"{course} · {assignment}"
        subtitle = t("notifications.reminder.guard_due", lang=lang, minutes=minutes_left)
        lines = [t("notifications.reminder.school", lang=lang, school=item.get("school", ""))]

        assignment_url = _submission_url(item.get("url", ""))
        if assignment_url:
            lines.append(t("notifications.reminder.submission", lang=lang, url=assignment_url))

        lines.append(t("notifications.reminder.guard_note", lang=lang))
        body = "\n".join(lines)

        prefix = t("notifications.reminder.test_prefix", lang=lang) if test_mode else ""
        _log(t("notifications.reminder.guard_triggered", lang=lang, prefix=prefix, title=title, subtitle=subtitle))
        if test_mode:
            continue
        if _request_notification("⚠️ " + t("notifications.reminder.guard_title", lang=lang), subtitle, f"{title}\n{body}"):
            state[key] = datetime.now(PARIS_TZ).isoformat()
            if save_state is not None:
                save_state(state)
            changed_state = True
            if assignment_url and auto_open_url:
                _open_url(assignment_url)

    return changed_state


def _send_notification(title: str, subtitle: str, body: str) -> bool:
    """True means at least one provider accepted a request, not proven delivery.

    Once any channel accepts, the event is deduplicated as a whole. Failed other
    channels are not retried, to avoid duplicating the accepted notification.
    """
    # ── 跨平台系统通知 ────────────────────────────────────────────────────
    message = f"{subtitle}\n{body}" if body else subtitle
    accepted = False
    try:
        if sys.platform == "win32":
            # Plyer's Windows backend returns after starting a worker thread;
            # native failures there cannot confirm or reject acceptance here.
            raise ImportError("synchronous_native_required")
        from plyer import notification as _plyer_notif  # type: ignore
        _plyer_notif.notify(
            title=title,
            message=message,
            app_name="Telecom Agent",
            timeout=10,
        )
        accepted = True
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
                def literal(value: str) -> str:
                    return "'" + value.replace("'", "''") + "'"

                ps_script = (
                    "$ErrorActionPreference = 'Stop'; "
                    "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, "
                    "ContentType = WindowsRuntime] | Out-Null; "
                    "$template = [Windows.UI.Notifications.ToastNotificationManager]"
                    "::GetTemplateContent([Windows.UI.Notifications.ToastTemplateType]::ToastText02); "
                    f'$template.GetElementsByTagName("text")[0].AppendChild($template.CreateTextNode({literal(title)})) | Out-Null; '
                    f'$template.GetElementsByTagName("text")[1].AppendChild($template.CreateTextNode({literal(message)})) | Out-Null; '
                    "$toast = [Windows.UI.Notifications.ToastNotification]::new($template); "
                    "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('Telecom Agent').Show($toast)"
                )
                subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_script],
                               check=True, capture_output=True, timeout=10,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            else:
                subprocess.run(["notify-send", title, message],
                               check=True, capture_output=True, timeout=5)
            accepted = True
        except Exception as e:
            _log(t("notifications.reminder.system_failed", error=type(e).__name__))

    # ── Telegram 推送 ─────────────────────────────────────────────────────
    try:
        cfg = _load_cfg()
        if not cfg.get("telegram_enabled", True):
            return accepted
        token       = cfg.get("telegram_token", "")
        allowed_ids = [int(x) for x in cfg.get("telegram_allowed_ids", [])]
        if not token or not allowed_ids:
            return accepted
        import urllib.request
        text = f"🔔 <b>{escape(title, quote=False)}</b>\n<i>{escape(subtitle, quote=False)}</i>"
        if body:
            text += "\n" + escape(body, quote=False)
        for uid in allowed_ids:
            url  = f"https://api.telegram.org/bot{token}/sendMessage"
            data = json.dumps({"chat_id": uid, "text": text, "parse_mode": "HTML"}).encode()
            req  = urllib.request.Request(url, data=data,
                                          headers={"Content-Type": "application/json"})
            try:
                with urllib.request.urlopen(req, timeout=10) as response:
                    result = json.load(response)
                if not isinstance(result, dict) or result.get("ok") is not True:
                    _log(t("reminders.telegram_rejected"))
                    continue
                accepted = True
                _log(t("reminders.telegram_accepted"))
            except Exception as e:
                _log(t("notifications.telegram.failed", error=type(e).__name__))
    except Exception as e:
        _log(t("notifications.telegram.failed", error=type(e).__name__))
    return accepted


def _request_notification(title: str, subtitle: str, body: str) -> bool:
    try:
        accepted = _send_notification(title, subtitle, body) is True
    except Exception as error:
        _log(t("reminders.request_failed", error=type(error).__name__))
        return False
    if not accepted:
        _log(t("reminders.not_accepted"))
    return accepted


# ── 核心逻辑 ─────────────────────────────────────────────────────────────────

def check_and_notify(test_mode: bool = False) -> None:
    """Serialize checks, preserving legacy keys and all reminder list contents.

    This prevents overlapping pollers from resending an accepted request. A crash
    between provider acceptance and the atomic write is still indeterminate;
    these providers do not offer a shared exactly-once transaction with our file.
    """
    try:
        if test_mode:
            _check_reminders(test_mode=True)
            _check_deadline_guard(_load_state(), test_mode=True)
            return
        with reminder_check_lock(STATE_PATH) as acquired:
            if not acquired:
                _log(t("reminders.check_busy"))
                return
            _check_reminders()
        if _load_cfg().get("ddl_deadline_guard_enabled", True) is False:
            return
        # Campus requests can take minutes. Keep their ownership separate so
        # overlapping polls still service local reminders at their due time.
        fetch_lock = STATE_PATH.with_name(STATE_PATH.name + ".ddl-fetch")
        with reminder_check_lock(fetch_lock) as fetching:
            if not fetching:
                return
            pending = _load_pending_ddls()
            with reminder_check_lock(STATE_PATH) as acquired:
                if not acquired:
                    return
                _check_reminders()
                _check_deadline_guard(_load_state(), save_state=_save_state, pending=pending)
    except (OSError, ValueError) as error:
        _log(t("reminders.check_failed", error=type(error).__name__))


def _check_reminders(test_mode: bool = False) -> None:
    lang = get_language()
    state = _load_state()
    for reminder in _load_reminders():
        if not isinstance(reminder, dict) or "id" not in reminder or "title" not in reminder:
            continue
        for phase in ("start", "end"):
            target = _parse_dt(reminder.get(phase, ""))
            if target is None or notification_accepted(state, reminder["id"], phase, target):
                continue
            if timing_status(target, datetime.now(PARIS_TZ)) != "due":
                continue
            # Tools may cancel/edit while a previous transport request is running.
            # Never write our snapshot back or resurrect a removed reminder.
            if reminder not in _load_reminders():
                continue
            title = reminder["title"]
            subtitle = t("notifications.reminder." + (
                "just_started" if phase == "start" else "just_due"), lang=lang)
            body = reminder.get("note") or target.strftime("%Y-%m-%d %H:%M")
            prefix = t("notifications.reminder.test_prefix", lang=lang) if test_mode else ""
            _log(t("notifications.reminder." + phase + "_triggered", lang=lang,
                   prefix=prefix, id=reminder["id"], title=title, subtitle=subtitle))
            if test_mode:
                continue
            heading = ("📅 " + t("notifications.reminder.title", lang=lang) if phase == "start"
                       else "⏰ " + t("notifications.reminder.deadline_title", lang=lang))
            if _request_notification(heading, subtitle, f"{title}\n{body}"):
                key = notification_key(reminder["id"], phase, target)
                state[key] = datetime.now(PARIS_TZ).isoformat()
                _save_state(state)


def print_list() -> None:
    """打印当前所有提醒状态（--list 模式）。"""
    lang = get_language()
    now       = datetime.now(PARIS_TZ)
    reminders = _load_reminders()
    try:
        state = _load_state()
    except (OSError, ValueError) as error:
        _log(t("reminders.check_failed", error=type(error).__name__))
        return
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
        phases = {"start": start_dt, "end": end_dt}
        accepted = {phase: target is not None and notification_accepted(state, rid, phase, target)
                    for phase, target in phases.items()}
        missed = [t("notifications.reminder.column." + phase, lang=lang)
                  for phase, target in phases.items()
                  if target and timing_status(target, now) == "missed" and not accepted[phase]]
        if missed:
            status = t("reminders.missed_window", lang=lang) + " (" + ", ".join(missed) + ")"
        elif anchor and anchor.timestamp() < now.timestamp():
            status = t("notifications.reminder.status.expired", lang=lang)
        elif start_dt and start_dt.timestamp() <= now.timestamp():
            status = t("notifications.reminder.status.active", lang=lang)
        else:
            status = t("notifications.reminder.status.pending", lang=lang)

        s_notified = "✓" if accepted["start"] else " "
        e_notified = "✓" if accepted["end"] else " "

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
        print(t("reminders.test_done"))
    else:
        check_and_notify(test_mode=False)
