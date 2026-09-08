"""Notification language contracts with fake transports and isolated state."""

import datetime as dt
import importlib.util
import json
import os
import shutil
import socket
import subprocess
from email.message import EmailMessage
from html import unescape
from pathlib import Path
from string import Formatter
from types import SimpleNamespace

import pytest


ROOT = Path(__file__).resolve().parents[1]
LANGUAGES = ("en", "fr", "zh")
COPY = {
    "en": {
        "report": "daily report", "assignments": "Assignments", "empty": "nothing urgent",
        "today": "Today's classes", "tomorrow": "Tomorrow's classes", "classes": "no classes",
        "llm_error": "Report generation unavailable", "ddl_error": "Assignments unavailable",
        "schedule_error": "Schedule unavailable", "language": "English",
        "reminder": "Reminder", "deadline": "Deadline reminder", "guard": "Urgent deadline reminder",
        "just_started": "Just started", "just_due": "Just reached the deadline",
        "guard_due": "Due in 3 minutes; not submitted yet", "school": "School:",
        "morning": "Good morning", "evening": "Good evening", "late_night": "getting late",
        "sad": "How have you been", "note": "A reminder", "idle": "No care messages",
        "stress": "one step at a time", "exam": "Remember to prepare",
        "email": "New email", "from": "From:", "subject": "Subject:", "date": "Date:",
        "preview": "Body preview:", "no_subject": "(No subject)",
        "credentials": "Credentials not configured", "imap_error": "IMAP connection failed",
        "telegram_missing": "Telegram not configured", "telegram_disabled": "Telegram disabled",
    },
    "fr": {
        "report": "rapport quotidien", "assignments": "Devoirs", "empty": "rien d'urgent",
        "today": "Cours d'aujourd'hui", "tomorrow": "Cours de demain", "classes": "aucun cours",
        "llm_error": "Génération du rapport indisponible", "ddl_error": "Devoirs indisponibles",
        "schedule_error": "Emploi du temps indisponible", "language": "French",
        "reminder": "Rappel", "deadline": "Rappel d'échéance", "guard": "Rappel d'échéance urgent",
        "just_started": "Vient de commencer", "just_due": "Échéance tout juste atteinte",
        "guard_due": "Échéance dans 3 minutes ; pas encore rendu", "school": "École :",
        "morning": "Bonjour", "evening": "Bonsoir", "late_night": "se fait tard",
        "sad": "Comment vas-tu", "note": "Petit rappel", "idle": "Aucun message de soutien",
        "stress": "une étape à la fois", "exam": "Pense à préparer",
        "email": "Nouvel e-mail", "from": "De :", "subject": "Objet :", "date": "Date :",
        "preview": "Aperçu du message :", "no_subject": "(Sans objet)",
        "credentials": "Identifiants non configurés", "imap_error": "Échec de la connexion IMAP",
        "telegram_missing": "Telegram non configuré", "telegram_disabled": "Telegram désactivé",
    },
    "zh": {
        "report": "每日报告", "assignments": "作业", "empty": "暂无紧急作业",
        "today": "今日课程", "tomorrow": "明日课程", "classes": "暂无课程",
        "llm_error": "报告生成暂不可用", "ddl_error": "作业信息暂不可用",
        "schedule_error": "课表暂不可用", "language": "Simplified Chinese",
        "reminder": "提醒", "deadline": "截止提醒", "guard": "DDL 紧急保底提醒",
        "just_started": "刚刚开始", "just_due": "刚刚截止",
        "guard_due": "还有 3 分钟截止，当前仍未提交", "school": "学校：",
        "morning": "早上好", "evening": "晚上好", "late_night": "都这么晚了",
        "sad": "最近还好吗", "note": "提醒你", "idle": "暂无需要发送的关怀消息",
        "stress": "一步一步来", "exam": "记得好好准备",
        "email": "新邮件", "from": "发件人:", "subject": "主题:", "date": "时间:",
        "preview": "正文预览:", "no_subject": "(无主题)",
        "credentials": "凭据未配置", "imap_error": "IMAP 连接失败",
        "telegram_missing": "Telegram 未配置", "telegram_disabled": "Telegram 已禁用",
    },
}


@pytest.fixture
def isolated(monkeypatch, tmp_path):
    import dotenv

    monkeypatch.setattr(dotenv, "load_dotenv", lambda *a, **k: False)
    monkeypatch.setenv("TELECOM_AGENT_HOME", str(tmp_path))
    # paths imports migrate legacy files; never copy real config or credentials.
    with monkeypatch.context() as migration:
        migration.setattr(shutil, "copy2", lambda *a, **k: None)
        from telecom_agent import paths
    from telecom_agent import config, i18n

    monkeypatch.setattr(paths, "DATA_DIR", tmp_path)
    monkeypatch.setattr(paths, "ENV_PATH", tmp_path / "unused.env")
    monkeypatch.setattr(paths, "CONFIG_PATH", tmp_path / "config.json")
    monkeypatch.setattr(config, "_load_env", lambda: None)
    monkeypatch.setattr(config.ConfigStore, "_instance", None)
    monkeypatch.setattr(i18n, "_catalogs", {})

    def forbidden(*args, **kwargs):
        pytest.fail("A notification test attempted a real network or process operation")

    monkeypatch.setattr(socket.socket, "connect", forbidden)
    monkeypatch.setattr(subprocess, "run", forbidden)
    i18n.set_language("en")
    yield SimpleNamespace(paths=paths, config=config, i18n=i18n, home=tmp_path)
    i18n.set_language("en")


def load_script(name, isolated, monkeypatch):
    spec = importlib.util.spec_from_file_location(f"notification_test_{name}", ROOT / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    for attribute, filename in {
        "CONFIG_PATH": "config.json", "REMINDERS_PATH": "reminders.json",
        "STATE_PATH": "remind_state.json", "LOG_PATH": "remind.log",
        "USER_PROFILE_PATH": "user_profile.json", "CARE_STATE_PATH": "care_state.json",
        "_STATE_PATH": "email_watcher_state.json",
    }.items():
        if hasattr(module, attribute):
            monkeypatch.setattr(module, attribute, isolated.home / filename)
    return module


def freeze(module, monkeypatch, hour=12, minute=0):
    now = dt.datetime(2026, 9, 6, hour, minute, tzinfo=module.PARIS_TZ)

    class Clock(dt.datetime):
        @classmethod
        def now(cls, tz=None):
            value = now if tz is None else now.astimezone(tz)
            return cls.fromisoformat(value.isoformat())

    monkeypatch.setattr(module, "datetime", Clock)
    return Clock.now(module.PARIS_TZ)


def fake_llm(monkeypatch, response="", error=None):
    from telecom_agent.agent import runner

    requests = []

    def create(**kwargs):
        requests.append(kwargs)
        if error:
            raise error
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=response))])

    # Import the module explicitly: the package also exports a chat_loop function.
    import importlib
    chat_module = importlib.import_module("telecom_agent.agent.chat_loop")
    monkeypatch.setattr(chat_module, "load_agent_config", lambda: {"model": "fake-model"})
    monkeypatch.setattr(runner, "_make_client", lambda cfg: SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create))))
    return requests


@pytest.mark.parametrize("lang", LANGUAGES)
@pytest.mark.parametrize("slot", ("morning", "noon", "evening"))
def test_daily_prompt_uses_selected_language_not_course_language(isolated, monkeypatch, lang, slot):
    daily = load_script("daily_report", isolated, monkeypatch)
    isolated.i18n.set_language(lang)
    data = {"ddls": {"ddls": [{"course": "Probabilités", "name": "作业 A", "due": "2026-09-07", "submitted": False}]},
            "schedule": {"events": [{"course": "Réseaux", "room": "Salle A", "start": "09:00", "end": "10:00"}]}}
    monkeypatch.setattr(daily, "_collect", lambda *a: data)
    requests = fake_llm(monkeypatch, response="<b>Generated report</b>")
    assert daily.build_report(slot) == "<b>Generated report</b>"
    prompt = "\n".join(message["content"] for message in requests[0]["messages"])
    assert f"Write the report in {COPY[lang]['language']}." in prompt
    assert "Mirror the language" not in prompt
    assert "Do not switch language based on course names or input data" in prompt
    assert COPY[lang]["assignments"] in prompt
    assert COPY[lang]["tomorrow" if slot == "evening" else "today"] in prompt
    for original in ("Probabilités", "作业 A", "Réseaux", "Salle A"):
        assert original in prompt


@pytest.mark.parametrize("lang", LANGUAGES)
@pytest.mark.parametrize("reason", ("empty", "exception", "source_error"))
def test_daily_fallback_localizes_empty_and_failed_data(isolated, monkeypatch, lang, reason):
    daily = load_script("daily_report", isolated, monkeypatch)
    isolated.i18n.set_language(lang)
    data = {"ddls": {}, "schedule": {}}
    if reason == "source_error":
        data = {"ddls": {"error": "Source offline"}, "schedule": {"error": "Source offline"}}
    monkeypatch.setattr(daily, "_collect", lambda *a: data)
    fake_llm(monkeypatch, error=RuntimeError("Model offline") if reason == "exception" else None)
    report = daily.build_report("evening")
    assert COPY[lang]["report"] in report
    assert COPY[lang]["assignments"] in report
    assert COPY[lang]["tomorrow"] in report
    if reason == "source_error":
        assert COPY[lang]["ddl_error"] in report
        assert COPY[lang]["schedule_error"] in report
        assert COPY[lang]["empty"] not in report
        assert COPY[lang]["classes"] not in report
    else:
        assert COPY[lang]["empty"] in report
        assert COPY[lang]["classes"] in report
    if reason == "exception":
        assert COPY[lang]["llm_error"] in report


@pytest.mark.parametrize("lang", LANGUAGES)
def test_daily_fallback_preserves_original_names(isolated, monkeypatch, lang):
    daily = load_script("daily_report", isolated, monkeypatch)
    isolated.i18n.set_language(lang)
    data = {"ddls": {"ddls": [{"course": "Réseaux <A>", "name": "作业 & TP", "due": "2026-09-07"}]},
            "schedule": {"events": [{"course": "Algèbre", "room": "Salle B", "start": "09:00", "end": "10:00"}]}}
    monkeypatch.setattr(daily, "_collect", lambda *a: data)
    fake_llm(monkeypatch)
    report = daily.build_report("morning")
    assert COPY[lang]["today"] in report
    assert "<A>" not in report
    for original in ("Réseaux <A>", "作业 & TP", "Algèbre", "Salle B"):
        assert original in unescape(report)


@pytest.mark.parametrize("lang", LANGUAGES)
@pytest.mark.parametrize("already_started", (False, True))
def test_reminder_sends_localized_labels_preserving_user_content(isolated, monkeypatch, lang, already_started):
    remind = load_script("remind_check", isolated, monkeypatch)
    isolated.i18n.set_language(lang)
    now = freeze(remind, monkeypatch)
    start = now + dt.timedelta(minutes=-1 if already_started else 0)
    end = now + dt.timedelta(minutes=-1 if already_started else 0)
    isolated.paths.atomic_write_json(remind.REMINDERS_PATH, {"reminders": [
        {"id": 1, "title": "Réunion 张老师", "note": "Bring original notes 原文", "start": start.isoformat(), "end": end.isoformat()},
    ]})
    monkeypatch.setattr(remind, "_load_pending_ddls", lambda: [])
    sent = []
    monkeypatch.setattr(remind, "_send_notification", lambda *args: sent.append(args) or True)
    remind.check_and_notify()
    assert len(sent) == 2
    assert COPY[lang]["reminder"] in sent[0][0]
    assert COPY[lang]["deadline"] in sent[1][0]
    assert COPY[lang]["just_started"] == sent[0][1]
    assert COPY[lang]["just_due"] == sent[1][1]
    assert all("Réunion 张老师\nBring original notes 原文" == item[2] for item in sent)
    remind.check_and_notify()
    assert len(sent) == 2
    assert set(json.loads(remind.STATE_PATH.read_text())) == {
        f"1:{phase}:{target.astimezone(dt.timezone.utc).isoformat()}"
        for phase, target in (("start", start), ("end", end))
    }


@pytest.mark.parametrize("lang", LANGUAGES)
def test_guard_sends_localized_warning_and_preserves_course(isolated, monkeypatch, lang):
    remind = load_script("remind_check", isolated, monkeypatch)
    isolated.i18n.set_language(lang)
    now = freeze(remind, monkeypatch)
    monkeypatch.setattr(remind, "_load_pending_ddls", lambda: [
        {"school": "Télécom Paris", "course": "Probabilités", "name": "TD 中文", "due": now + dt.timedelta(minutes=3), "url": "https://example.invalid/td"},
    ])
    monkeypatch.setattr(remind, "_load_cfg", lambda: {"ddl_deadline_guard_open_url": False})
    sent = []
    monkeypatch.setattr(remind, "_send_notification", lambda *args: sent.append(args) or True)
    state = {}
    assert remind._check_deadline_guard(state)
    title, subtitle, body = sent[0]
    assert COPY[lang]["guard"] in title
    assert COPY[lang]["guard_due"] == subtitle
    assert COPY[lang]["school"] in body
    for original in ("Télécom Paris", "Probabilités", "TD 中文", "https://example.invalid/td"):
        assert original in body
    assert not remind._check_deadline_guard(state)
    assert len(sent) == 1


@pytest.mark.parametrize("lang", LANGUAGES)
@pytest.mark.parametrize("scenario,hour,profile,expected", [
    ("morning", 8, {"stress_level": "high", "recent_events": ["exam Réseaux 原文"]}, "morning"),
    ("evening", 22, {}, "evening"),
    ("evening", 22, {"mood": "tired"}, "evening"),
    ("late_night", 1, {"sleep_pattern": "late_night"}, "late_night"),
    ("mood_low", 12, {"mood": "sad"}, "sad"),
    ("stress", 12, {"care_notes": ["Appeler 张老师, ne pas traduire"]}, "note"),
    ("idle", 12, {}, "idle"),
])
def test_care_messages_use_selected_language(isolated, monkeypatch, capsys, lang, scenario, hour, profile, expected):
    care = load_script("care_check", isolated, monkeypatch)
    isolated.i18n.set_language(lang)
    freeze(care, monkeypatch, hour=hour)
    isolated.paths.atomic_write_json(care.USER_PROFILE_PATH, {"name": "Élodie 张", **profile})
    monkeypatch.setattr(care, "_get_urgent_ddls", lambda: [
        {"course": "Probabilités", "name": "TD 中文", "hours_left": 3},
    ])
    sent = []
    monkeypatch.setattr(care, "_send_care", lambda message: sent.append(message) or True)
    care.run_care_check()
    if scenario == "idle":
        assert not sent
        assert COPY[lang][expected] in capsys.readouterr().out
        return
    assert len(sent) == 1
    assert COPY[lang][expected] in sent[0]
    assert "Élodie 张" in sent[0]
    if scenario in ("morning", "evening"):
        assert "Probabilités" in sent[0] and "TD 中文" in sent[0]
    if scenario == "morning":
        assert COPY[lang]["stress"] in sent[0]
        assert COPY[lang]["exam"] in sent[0]
        assert "exam Réseaux 原文" in sent[0]
    if scenario == "stress":
        assert "Appeler 张老师, ne pas traduire" in sent[0]
    assert f"last_{scenario}" in json.loads(care.CARE_STATE_PATH.read_text())


@pytest.mark.parametrize("lang", LANGUAGES)
def test_email_notification_labels_preserve_mail_and_state(isolated, monkeypatch, lang):
    watcher = load_script("email_watcher", isolated, monkeypatch)
    isolated.i18n.set_language(lang)
    mail = {"uid": 7, "from": "Élodie <test@example.invalid>", "subject": "Réseaux 课程通知", "date": "Sun, 06 Sep 2026 10:00:00 +0200", "body_preview": "Bonjour, 请带上原文 <A> & B."}
    monkeypatch.setattr(watcher, "_check_new_emails", lambda *a: [mail])
    sent = []
    monkeypatch.setattr(watcher, "_push_telegram", lambda text: sent.append(text) or True)
    watcher.run_once()
    assert len(sent) == 1
    for field in ("email", "from", "subject", "date", "preview"):
        assert COPY[lang][field] in sent[0]
    for field in ("from", "subject", "date", "body_preview"):
        assert mail[field] in sent[0]
    watcher.run_once()
    assert len(sent) == 1
    assert json.loads(watcher._STATE_PATH.read_text())["sent_uids"] == [7]


@pytest.mark.parametrize("lang", LANGUAGES)
def test_email_no_subject_is_localized_with_readonly_fake_imap(isolated, monkeypatch, lang):
    watcher = load_script("email_watcher", isolated, monkeypatch)
    isolated.i18n.set_language(lang)
    message = EmailMessage()
    message["From"] = "person@example.invalid"
    message.set_content("Bonjour 原文")

    class IMAP:
        def login(self, *args):
            pass

        def select(self, mailbox, readonly):
            assert mailbox == "INBOX" and readonly is True

        def uid(self, operation, *args):
            if operation == "SEARCH":
                return "OK", [b"7"]
            assert operation == "FETCH" and args[-1] == "(BODY.PEEK[])"
            return "OK", [(b"7", message.as_bytes())]

        def logout(self):
            pass

    monkeypatch.setattr(watcher, "_get_creds", lambda: ("fake-user", "fake-password"))
    monkeypatch.setattr(watcher.imaplib, "IMAP4_SSL", lambda *a, **k: IMAP())
    mail = watcher._check_new_emails(0, set())[0]
    assert mail["subject"] == COPY[lang]["no_subject"]
    assert mail["body_preview"] == "Bonjour 原文"


@pytest.mark.parametrize("lang", LANGUAGES)
def test_notification_errors_and_disabled_status_are_localized(isolated, monkeypatch, capsys, lang):
    isolated.i18n.set_language(lang)
    watcher = load_script("email_watcher", isolated, monkeypatch)
    monkeypatch.setattr(watcher, "_get_creds", lambda: ("", ""))
    assert watcher._check_new_emails(0, set()) == []
    assert COPY[lang]["credentials"] in capsys.readouterr().out
    monkeypatch.setattr(watcher, "_get_creds", lambda: ("fake-user", "fake-password"))

    def fail(*args, **kwargs):
        raise OSError("offline")

    monkeypatch.setattr(watcher.imaplib, "IMAP4_SSL", fail)
    assert watcher._check_new_emails(0, set()) == []
    assert COPY[lang]["imap_error"] in capsys.readouterr().out
    daily = load_script("daily_report", isolated, monkeypatch)
    care = load_script("care_check", isolated, monkeypatch)
    isolated.config.ConfigStore().update({"telegram_enabled": True})
    daily._send_telegram("unused")
    assert COPY[lang]["telegram_missing"] in capsys.readouterr().out
    assert care._send_care("unused") is False
    assert COPY[lang]["telegram_missing"] in capsys.readouterr().out
    isolated.config.ConfigStore().update({"telegram_enabled": False})
    daily._send_telegram("unused")
    assert COPY[lang]["telegram_disabled"] in capsys.readouterr().out


def test_notification_catalogs_have_matching_keys_and_placeholders():
    catalogs = {}
    for lang in LANGUAGES:
        path = ROOT / "telecom_agent" / "locales" / f"notifications.{lang}.json"
        assert path.exists(), f"Missing notification catalog: {lang}"
        catalogs[lang] = json.loads(path.read_text(encoding="utf-8"))
    assert set(catalogs["en"]) == set(catalogs["fr"]) == set(catalogs["zh"])
    for key in catalogs["en"]:
        assert key.startswith("notifications.")
        placeholders = [{name for _, name, _, _ in Formatter().parse(catalogs[lang][key]) if name is not None} for lang in LANGUAGES]
        assert placeholders[0] == placeholders[1] == placeholders[2], key
        assert all(catalogs[lang][key] for lang in LANGUAGES)


@pytest.mark.parametrize("script", ("daily_report", "remind_check", "care_check", "email_watcher"))
@pytest.mark.parametrize("override", (None, "fr"))
def test_task_boundaries_reload_saved_preference_without_erasing_override(isolated, monkeypatch, script, override):
    module = load_script(script, isolated, monkeypatch)
    isolated.i18n.configure_language(override)
    sent = []
    if script == "daily_report":
        monkeypatch.setattr(module, "_collect", lambda *a: {"ddls": {}, "schedule": {}})
        fake_llm(monkeypatch)
        run = lambda: sent.append(module.build_report())
        expected = "report"
    elif script == "remind_check":
        now = freeze(module, monkeypatch)
        reminder = {"id": 1, "title": "Réunion 中文", "start": now.isoformat()}
        monkeypatch.setattr(module, "_load_reminders", lambda: [reminder])
        monkeypatch.setattr(module, "_load_pending_ddls", lambda: [])
        monkeypatch.setattr(module, "_send_notification", lambda title, *a: sent.append(title) or True)

        def run():
            reminder["id"] += 1
            module.check_and_notify()

        expected = "reminder"
    elif script == "care_check":
        freeze(module, monkeypatch, hour=8)
        monkeypatch.setattr(module, "_get_urgent_ddls", lambda: [])
        monkeypatch.setattr(module, "_load_care_state", lambda: {})
        monkeypatch.setattr(module, "_send_care", lambda text: sent.append(text) or True)
        run = module.run_care_check
        expected = "morning"
    else:
        monkeypatch.setattr(module, "_load_state", lambda: {"last_uid": 0, "sent_uids": set()})
        monkeypatch.setattr(module, "_check_new_emails", lambda *a: [
            {"uid": 7, "from": "Élodie", "subject": "原文", "date": "2026-09-06", "body_preview": "Bonjour"},
        ])
        monkeypatch.setattr(module, "_push_telegram", lambda text: sent.append(text) or True)
        run = module.run_once
        expected = "email"

    for index, language in enumerate(("en", "zh", "fr")):
        isolated.paths.atomic_write_json(isolated.paths.CONFIG_PATH, {"language": language, "language_selected": True})
        # Simulate another process updating the file, with a distinct filesystem timestamp.
        timestamp = 1_800_000_000 + index
        os.utime(isolated.paths.CONFIG_PATH, (timestamp, timestamp))
        run()
        assert COPY[override or language][expected] in sent[-1]
        assert json.loads(isolated.paths.CONFIG_PATH.read_text())["language"] == language
    assert len(sent) == 3


@pytest.mark.parametrize("lang", LANGUAGES)
def test_reminder_list_localizes_headers_and_all_statuses(isolated, monkeypatch, capsys, lang):
    module = load_script("remind_check", isolated, monkeypatch)
    isolated.i18n.set_language(lang)
    now = freeze(module, monkeypatch)
    labels = {
        "en": ("No reminders", "Status", "Title", "Start time", "Deadline", "Expired", "In progress", "Pending", "Missed polling window"),
        "fr": ("Aucun rappel", "État", "Titre", "Heure de début", "Échéance", "Expiré", "En cours", "En attente", "Délai de rappel dépassé"),
        "zh": ("暂无提醒", "状态", "标题", "开始时间", "截止时间", "已过期", "进行中", "待触发", "已错过补发窗口"),
    }[lang]
    module.print_list()
    assert labels[0] in capsys.readouterr().out
    reminders = [{"id": index, "title": f"原文 Réunion {index}", "start": (now + dt.timedelta(minutes=offset)).isoformat()}
                 for index, offset in enumerate((-60, 0, 10, -60), 1)]
    isolated.paths.atomic_write_json(module.REMINDERS_PATH, {"reminders": reminders})
    # Accepted past requests are expired; unsent past requests missed the window.
    isolated.paths.atomic_write_json(module.STATE_PATH, {"1:start": reminders[0]["start"]})
    module.print_list()
    output = capsys.readouterr().out
    for label in labels[1:]:
        assert label in output
    for reminder, status in zip(reminders, labels[5:], strict=True):
        assert reminder["title"] in output
        row = next(line for line in output.splitlines() if reminder["title"] in line)
        assert status in row


@pytest.mark.parametrize("lang", LANGUAGES)
def test_guard_missing_names_and_care_html_preserve_literal_text(isolated, monkeypatch, lang):
    isolated.i18n.set_language(lang)
    remind = load_script("remind_check", isolated, monkeypatch)
    now = freeze(remind, monkeypatch)
    monkeypatch.setattr(remind, "_load_pending_ddls", lambda: [{"due": now + dt.timedelta(minutes=3)}])
    monkeypatch.setattr(remind, "_load_cfg", lambda: {})
    sent = []
    monkeypatch.setattr(remind, "_send_notification", lambda *a: sent.append(a) or True)
    assert remind._check_deadline_guard({})
    for name in {"en": ("Unknown course", "Unknown assignment"), "fr": ("Cours inconnu", "Devoir inconnu"), "zh": ("未知课程", "未知作业")}[lang]:
        assert name in sent[0][2]

    care = load_script("care_check", isolated, monkeypatch)
    freeze(care, monkeypatch)
    isolated.paths.atomic_write_json(care.USER_PROFILE_PATH, {"name": "<Élodie> & 张", "care_notes": ["Use <A> & B"]})
    care_sent = []
    monkeypatch.setattr(care, "_send_care", lambda text: care_sent.append(text) or True)
    care.run_care_check()
    assert "<Élodie>" not in care_sent[0] and "<A>" not in care_sent[0]
    assert "<Élodie> & 张" in unescape(care_sent[0])
    assert "Use <A> & B" in unescape(care_sent[0])


@pytest.mark.parametrize("lang", LANGUAGES)
def test_failed_email_delivery_has_localized_status_and_keeps_retryable_state(isolated, monkeypatch, capsys, lang):
    isolated.i18n.set_language(lang)
    watcher = load_script("email_watcher", isolated, monkeypatch)
    monkeypatch.setattr(watcher, "_check_new_emails", lambda *a: [
        {"uid": 7, "from": "Élodie", "subject": "原文", "date": "2026-09-06", "body_preview": "Bonjour"},
    ])
    monkeypatch.setattr(watcher, "_push_telegram", lambda text: False)
    assert watcher.run_once() == 0.0
    expected = {"en": "delivery failed", "fr": "échec de l'envoi", "zh": "推送失败"}[lang]
    assert expected in capsys.readouterr().out
    assert watcher._load_state() == {"last_uid": 0, "sent_uids": set()}
