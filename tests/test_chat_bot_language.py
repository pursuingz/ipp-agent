"""Selected language reaches chat and bot boundaries without live services."""
from __future__ import annotations

import copy
import importlib
import importlib.util
import json
import socket
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from telecom_agent import i18n, paths
from telecom_agent.agent import prompts, runner
from telecom_agent.config import ConfigStore


LANGUAGES = [("en", "English"), ("fr", "French"), ("zh", "Simplified Chinese")]
ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def isolated_language(monkeypatch, tmp_path):
    monkeypatch.setattr(i18n, "_current", None)
    monkeypatch.setattr(paths, "CONFIG_PATH", tmp_path / "config.json")
    monkeypatch.setattr(paths, "ENV_PATH", tmp_path / "missing.env")
    monkeypatch.setattr(ConfigStore, "_instance", None)
    paths.atomic_write_json(paths.CONFIG_PATH, {"telegram_token": "test-token"})
    monkeypatch.setattr(socket.socket, "connect", lambda *args: pytest.fail("No network in language tests"))
    from telecom_agent.extensions import skills
    monkeypatch.setattr(skills, "build_skill_prompt", lambda: "\n\nSkill content stays original.")
    i18n.set_language("en")
    yield


@pytest.fixture
def bot_modules(monkeypatch, tmp_path):
    transport = MagicMock()
    transport.message_handler.side_effect = lambda *args, **kwargs: lambda fn: fn
    monkeypatch.setitem(sys.modules, "telebot", SimpleNamespace(TeleBot=lambda token: transport))
    monkeypatch.setitem(sys.modules, "qrcode", MagicMock())
    monkeypatch.setattr("tempfile.mkdtemp", lambda **kwargs: str(tmp_path))
    modules = {}
    for name in ("telegram", "wechat"):
        spec = importlib.util.spec_from_file_location(
            f"{name}_language_test", ROOT / "scripts" / f"{name}_bot.py"
        )
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        modules[name] = module
    return modules


@pytest.mark.parametrize("lang,language", LANGUAGES)
def test_system_prompt_uses_selected_default_and_allows_explicit_translation(lang, language):
    i18n.set_language(lang)
    prompt = prompts.build_system_prompt("\nExtra context")
    assert f"Default reply language: {language} ({lang})" in prompt
    assert "explicitly requests a translation" in prompt
    assert "Do not switch" in prompt
    assert "course names" in prompt
    assert "always answer in the same language they used" not in prompt
    assert "Skill content stays original." in prompt
    assert "Extra context" in prompt


def test_explicit_prompt_language_does_not_mutate_process_preference():
    i18n.set_language("zh")
    prompt = prompts.build_system_prompt("\nWeb context", lang="fr")
    assert "Default reply language: French (fr)" in prompt
    assert i18n.get_language() == "zh"


def test_tool_labels_follow_language_after_import():
    for lang, expected in (("en", "Fetching your grades"), ("fr", "Récupération des notes"), ("zh", "正在获取成绩")):
        i18n.set_language(lang)
        assert prompts._TOOL_LABELS.get("get_grades") == expected
        assert prompts._TOOL_LABELS.get("custom_tool", "custom_tool") == "custom_tool"


@pytest.mark.parametrize("lang", ["en", "fr", "zh"])
def test_wechat_missing_ppt_backend_uses_structured_result(bot_modules, monkeypatch, tmp_path, lang):
    module = bot_modules["wechat"]
    i18n.set_language(lang)
    warning = i18n.t("runtime.ppt_ocr_missing")
    monkeypatch.setattr(module.agent, "tool_parse_local_file", lambda *args, **kwargs: {
        "ok": True, "parser": "pptx_xml", "content": "",
        "missing_backend": "paddleocr", "warnings": [warning],
    })
    context, error = module._build_parser_context(tmp_path / "original.pptx")
    assert error == ""
    assert context == i18n.t("bots.media.missing_backend", detail=warning, backend="paddleocr")


@pytest.mark.parametrize("adapter", ["telegram", "wechat"])
@pytest.mark.parametrize("lang,language", LANGUAGES)
@pytest.mark.parametrize("multimodal", [False, True])
def test_bot_refreshes_restored_and_reset_sessions_without_altering_content(
    bot_modules, monkeypatch, adapter, lang, language, multimodal
):
    module = bot_modules[adapter]
    i18n.set_language(lang)
    original = [{"role": "user", "content": "Probabilités, 你好"}, {"role": "assistant", "content": "Original answer"}]
    sess = {"messages": [{"role": "system", "content": "STALE preference"}] + copy.deepcopy(original), "client_box": [object()], "model_box": ["test"]}
    captured = []

    def run_turn(client, model, messages):
        captured.append(copy.deepcopy(messages))
        print("Agent: This terminal output is not the model reply")
        messages.append({"role": "assistant", "content": "Original answer with Agent: marker"})

    monkeypatch.setattr(module.agent, "_run_one_turn", run_turn)
    monkeypatch.setattr("builtins.input", lambda *args: pytest.fail("Bots must never prompt"))
    content = [{"type": "text", "text": "Describe image 原样"}] if multimodal else "Please translate into Spanish"
    capture = module._capture_turn_multimodal if multimodal else module._capture_turn
    assert capture(sess, content) == "Original answer with Agent: marker"
    assert f"Default reply language: {language} ({lang})" in captured[-1][0]["content"]
    assert "STALE" not in captured[-1][0]["content"]
    assert captured[-1][1:3] == original
    assert captured[-1][-1]["content"] == content
    sess["messages"].clear()
    capture(sess, content)
    assert f"Default reply language: {language} ({lang})" in captured[-1][0]["content"]


@pytest.mark.parametrize("lang,language", LANGUAGES)
def test_telegram_stream_refreshes_language_at_next_request(bot_modules, lang, language):
    module = bot_modules["telegram"]
    captured = []

    def create(**kwargs):
        captured.append(copy.deepcopy(kwargs["messages"]))
        return iter([SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content="Réponse 原文", tool_calls=None))])])

    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    sess = {"messages": [], "client_box": [client], "model_box": ["test"]}
    module._streamed_turn(sess, "First", lambda *args: None)
    i18n.set_language(lang)
    assert module._streamed_turn(sess, "课程名称", lambda *args: None) == "Réponse 原文"
    assert f"Default reply language: {language} ({lang})" in captured[-1][0]["content"]


@pytest.mark.parametrize("lang,help_text,reset_text", [("en", "Commands", "cleared"), ("fr", "Commandes", "effacé"), ("zh", "命令", "清空")])
def test_telegram_commands_are_localized_at_call_time(bot_modules, lang, help_text, reset_text):
    module = bot_modules["telegram"]
    module.ALLOWED_IDS = {42}
    msg = SimpleNamespace(chat=SimpleNamespace(id=42))
    i18n.set_language(lang)
    module.cmd_start(msg)
    assert help_text in module.bot.reply_to.call_args.args[1]
    module.cmd_reset(msg)
    assert reset_text in module.bot.reply_to.call_args.args[1]


@pytest.mark.parametrize("lang,needle", [("en", "No classes"), ("fr", "Aucun cours"), ("zh", "没有课")])
def test_telegram_fixed_formatters_use_preference_not_query_language(bot_modules, lang, needle):
    module = bot_modules["telegram"]
    i18n.set_language(lang)
    text = module._format_schedule_for_telegram('{"events": []}', "2026-09-06")
    assert needle in text
    assert "2026-09-06" in text


@pytest.mark.parametrize("lang,needle,answer", [("en", "exact code", "yes"), ("fr", "code exact", "oui"), ("zh", "这段代码", "是")])
def test_localized_python_confirmation_still_shows_exact_code(monkeypatch, capsys, lang, needle, answer):
    i18n.set_language(lang)
    monkeypatch.setattr(runner, "_can_prompt_for_python_confirmation", lambda: True)
    seen = []
    monkeypatch.setattr("builtins.input", lambda prompt: seen.append(prompt) or answer)
    assert runner._confirm_python_execution({"code": "print('原样')"}) is True
    assert needle in seen[0]
    assert "print('原样')" in capsys.readouterr().out


def test_direct_chat_selects_language_before_configuration(monkeypatch):
    module = importlib.import_module("telecom_agent.agent.chat_loop")
    events = []
    monkeypatch.setattr(i18n, "ensure_language_selected", lambda **kwargs: events.append("language") or "en", raising=False)
    monkeypatch.setattr(module, "load_agent_config", lambda: events.append("config") or {"api_key": "test", "model": "test"})
    monkeypatch.setattr(module, "_make_client", lambda cfg: object())
    monkeypatch.setattr(module, "chat_loop", lambda client, model: events.append("chat"))
    module.main()
    assert events == ["language", "config", "chat"]


@pytest.mark.parametrize("lang,language", LANGUAGES)
def test_cli_chat_refreshes_language_after_model_reset(monkeypatch, tmp_path, lang, language):
    module = importlib.import_module("telecom_agent.agent.chat_loop")
    monkeypatch.setattr(i18n, "ensure_language_selected", lambda **kwargs: i18n.get_language(), raising=False)
    monkeypatch.setattr(module, "_prefetch_ddls_background", lambda: None)
    monkeypatch.setattr(module, "_check_for_updates", lambda: None)
    monkeypatch.setattr(module, "tool_check_setup", lambda: {"agent": {"configured": True}})
    monkeypatch.setattr(module, "_load_reminders", lambda: [])
    monkeypatch.setattr(module, "AGENT_CONFIG_PATH", tmp_path / "agent.json")
    monkeypatch.setattr(module, "load_agent_config", lambda: {"model": "test", "api_key": "dummy"})
    monkeypatch.setattr(module, "_make_client", lambda cfg: object())
    answers = iter(["First", "/model", "", "", "", "Next", "quit"])
    monkeypatch.setattr("builtins.input", lambda prompt: next(answers))
    requests = []

    def run_turn(client, model, messages):
        requests.append(copy.deepcopy(messages))
        i18n.set_language(lang)

    monkeypatch.setattr(module, "_run_one_turn", run_turn)
    module.chat_loop(object(), "test")
    assert "Default reply language: English (en)" in requests[0][0]["content"]
    assert f"Default reply language: {language} ({lang})" in requests[-1][0]["content"]


@pytest.mark.parametrize("namespace", ["agent", "bots"])
def test_chat_catalogs_have_identical_keys_and_placeholders(namespace):
    from string import Formatter
    catalogs = [json.loads((ROOT / "telecom_agent" / "locales" / f"{namespace}.{lang}.json").read_text(encoding="utf-8")) for lang, _ in LANGUAGES]
    assert set(catalogs[0]) == set(catalogs[1]) == set(catalogs[2])
    for key in catalogs[0]:
        fields = [{name for _, name, _, _ in Formatter().parse(catalog[key]) if name is not None} for catalog in catalogs]
        assert fields[0] == fields[1] == fields[2], key


@pytest.mark.parametrize("adapter", ["telegram", "wechat"])
def test_existing_bot_session_tracks_saved_language_changes(bot_modules, adapter):
    module = bot_modules[adapter]
    i18n.configure_language()
    sess = {"messages": []}
    i18n.save_language("fr")
    module._init_messages(sess)
    assert "Default reply language: French (fr)" in sess["messages"][0]["content"]
    i18n.save_language("zh")
    module._init_messages(sess)
    assert "Default reply language: Simplified Chinese (zh)" in sess["messages"][0]["content"]
    assert "Default reply language: French" not in sess["messages"][0]["content"]


def test_prompt_refresh_preserves_sdk_objects_and_removes_all_stale_system_messages():
    from openai.types.chat import ChatCompletionMessage
    original = ChatCompletionMessage(role="assistant", content="Original SDK reply")
    messages = [{"role": "system", "content": "old preference"}, original, {"role": "system", "content": "another old preference"}]
    prompts.refresh_system_prompt(messages, "\nWeb context", lang="fr")
    assert len(messages) == 2
    assert messages[1] is original
    assert "old preference" not in messages[0]["content"]
    assert "Default reply language: French (fr)" in messages[0]["content"]


@pytest.mark.parametrize("lang,done", [("en", "(Done)"), ("fr", "(Terminé)"), ("zh", "（已完成）")])
def test_reply_extraction_does_not_replay_previous_turn(lang, done):
    i18n.set_language(lang)
    history = [{"role": "assistant", "content": "Previous answer"}, {"role": "user", "content": "New question"}]
    assert runner.get_turn_reply(history, 1) == done
    history.append({"role": "assistant", "content": [{"type": "text", "text": "Original 你好"}]})
    assert runner.get_turn_reply(history, 1) == "Original 你好"


@pytest.mark.parametrize("lang,needle", [("en", "Something went wrong"), ("fr", "Une erreur"), ("zh", "处理出错")])
def test_wechat_media_error_is_localized_without_real_send(bot_modules, monkeypatch, lang, needle):
    module = bot_modules["wechat"]
    i18n.set_language(lang)
    monkeypatch.setattr(module, "_save_wechat_fields", lambda **kwargs: None)
    monkeypatch.setattr(module, "_get_or_create_session", lambda: {"model_box": ["test"]})
    monkeypatch.setattr("builtins.input", lambda *args: pytest.fail("Bots must never prompt"))
    client = MagicMock()
    module.handle_message(client, {"context_token": "test", "from_user_id": "test-user", "item_list": [{"type": 4, "file_item": {}}]})
    assert needle in client.send.call_args.args[0]


@pytest.mark.parametrize("lang,needle", [("en", "still being processed"), ("fr", "en cours de traitement"), ("zh", "还在处理中")])
def test_wechat_busy_reply_is_localized(bot_modules, monkeypatch, lang, needle):
    module = bot_modules["wechat"]
    i18n.set_language(lang)
    monkeypatch.setattr(module, "_save_wechat_fields", lambda **kwargs: None)
    client = MagicMock()
    with module._reply_lock:
        module.handle_message(client, {"context_token": "test", "from_user_id": "test-user", "item_list": [{"type": 1, "text_item": {"text": "原样"}}]})
    assert needle in client.send.call_args.args[0]


@pytest.mark.parametrize("lang,needle", [("en", "is online"), ("fr", "est en ligne"), ("zh", "已上线")])
def test_wechat_startup_notification_is_localized(bot_modules, monkeypatch, lang, needle):
    module = bot_modules["wechat"]
    i18n.set_language(lang)
    monkeypatch.setattr(module, "_load_cfg", lambda: {"wechat_to_user_id": "test-user", "wechat_context_token": "test"})
    client = MagicMock()
    client.get_updates.side_effect = KeyboardInterrupt
    with pytest.raises(KeyboardInterrupt):
        module.run_bot(client)
    assert needle in client.send.call_args.args[0]


@pytest.mark.parametrize("lang,choice,heading", [("en", "2", "first-time configuration"), ("fr", "3", "Première configuration"), ("zh", "1", "首次配置")])
def test_direct_api_setup_selects_language_before_intro(monkeypatch, capsys, lang, choice, heading):
    module = importlib.import_module("telecom_agent.agent.chat_loop")
    i18n.configure_language()
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(isatty=lambda: True))
    answers = iter([choice, "skip"])
    monkeypatch.setattr("builtins.input", lambda prompt: next(answers))
    monkeypatch.setattr(module, "load_agent_config", lambda: {})
    module.setup_agent_config()
    out = capsys.readouterr().out
    assert out.index("Please choose your preferred language") < out.index(heading)
    assert ConfigStore().get("language") == lang


@pytest.mark.parametrize("lang,needle", [("en", "Fetching your grades"), ("fr", "Récupération des notes"), ("zh", "正在获取成绩")])
def test_telegram_progress_and_original_reply(bot_modules, monkeypatch, lang, needle):
    module = bot_modules["telegram"]
    module.ALLOWED_IDS = {42}
    i18n.set_language(lang)
    monkeypatch.setattr(module.agent, "load_agent_config", lambda: {"model": "test"})
    monkeypatch.setattr(module.agent, "_make_client", lambda cfg: object())
    monkeypatch.setattr(module, "_try_quick_intent", lambda text: None)

    def turn(sess, text, on_progress, on_tool_result):
        on_progress("tool_start", {"name": "get_grades"})
        on_progress("tool_end", {"name": "get_grades", "elapsed_ms": 120})
        on_progress("first_token", {})
        return "Original reply 你好"

    monkeypatch.setattr(module, "_streamed_turn", turn)
    monkeypatch.setattr(module.threading, "Thread", lambda target, **kwargs: SimpleNamespace(start=target))
    module.handle_text(SimpleNamespace(chat=SimpleNamespace(id=42), text="Probabilités"))
    progress = [call.kwargs["text"] for call in module.bot.edit_message_text.call_args_list]
    assert any(needle in text for text in progress)
    assert module.bot.send_message.call_args.args[1] == "Original reply 你好"


@pytest.mark.parametrize("lang", ["en", "fr", "zh"])
def test_python_noninteractive_never_asks_for_confirmation(monkeypatch, lang):
    i18n.set_language(lang)
    monkeypatch.setenv("telecom_agent_INTERACTIVE_CHAT", "1")
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(isatty=lambda: False))
    monkeypatch.setattr("builtins.input", lambda *args: pytest.fail("Noninteractive Python must not prompt"))
    assert runner._confirm_python_execution({"code": "print('no approval')", "allow_dangerous": True}) is False


@pytest.mark.parametrize("lang,needle", [("en", "Extracted text"), ("fr", "Texte extrait"), ("zh", "提取的文字")])
def test_wechat_attachment_context_localizes_only_wrapper(bot_modules, monkeypatch, tmp_path, lang, needle):
    module = bot_modules["wechat"]
    i18n.set_language(lang)
    monkeypatch.setattr(module.agent, "tool_parse_local_file", lambda *args, **kwargs: {"ok": True, "parser": "fixture", "content": "Probabilités 原文"})
    context, error = module._build_parser_context(tmp_path / "fixture.pdf")
    assert needle in context
    assert "Probabilités 原文" in context
    assert "fixture" in context
    assert not error


@pytest.mark.parametrize("lang,needle", [("en", "File name"), ("fr", "Nom du fichier"), ("zh", "文件名")])
def test_telegram_attachment_context_keeps_original_file_and_caption(bot_modules, monkeypatch, tmp_path, lang, needle):
    module = bot_modules["telegram"]
    i18n.set_language(lang)
    module.ALLOWED_IDS = {42}
    local_file = tmp_path / "Probabilités.txt"
    local_file.write_text("原文", encoding="utf-8")
    monkeypatch.setattr(module.agent, "load_agent_config", lambda: {"model": "test"})
    monkeypatch.setattr(module.agent, "_make_client", lambda cfg: object())
    monkeypatch.setattr(module, "_download_tg_file", lambda *args: local_file)
    monkeypatch.setattr(module.agent, "tool_parse_local_file", lambda *args, **kwargs: {"ok": True, "parser": "fixture", "content": "原文"})
    monkeypatch.setattr(module, "_keep_typing", lambda *args: None)
    monkeypatch.setattr(module.threading, "Thread", lambda target, args=(), **kwargs: SimpleNamespace(start=lambda: target(*args)))
    captured = []

    def run_turn(client, model, messages):
        captured.append(messages[-1]["content"])
        messages.append({"role": "assistant", "content": "Original answer"})

    monkeypatch.setattr(module.agent, "_run_one_turn", run_turn)
    module.handle_document(SimpleNamespace(chat=SimpleNamespace(id=42), caption="Mon texte 我的问题", document=SimpleNamespace(file_name=local_file.name, file_id="fixture")))
    assert needle in captured[0]
    assert local_file.name in captured[0]
    assert "Mon texte 我的问题" in captured[0]
    assert "原文" in captured[0]
