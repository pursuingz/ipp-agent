"""Localized onboarding with isolated storage and no external side effects."""
from __future__ import annotations

import argparse
import json
import re
import string
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from telecom_agent import config, i18n, paths, setup_wizard as wizard


@pytest.fixture
def setup_env(monkeypatch, tmp_path):
    for name in ("CONFIG_PATH", "AGENT_CONFIG_PATH", "ENV_PATH"):
        target = tmp_path / {"CONFIG_PATH": "config.json", "AGENT_CONFIG_PATH": "agent_config.json", "ENV_PATH": ".env"}[name]
        monkeypatch.setattr(paths, name, target)
        monkeypatch.setattr(wizard, name, target)
    monkeypatch.setattr(paths, "DATA_DIR", tmp_path)
    monkeypatch.setenv("TELECOM_AGENT_HOME", str(tmp_path))
    monkeypatch.setattr(config.ConfigStore, "_instance", None)
    monkeypatch.setattr(config, "cfg", config.ConfigStore())
    for name in ("SCHOOL_TELECOM_PARIS_USERNAME", "SCHOOL_TELECOM_PARIS_PASSWORD", "EMAIL_USERNAME", "EMAIL_PASSWORD"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(i18n, "_current", None)
    i18n.set_language("en")
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(wizard.sys, "platform", "win32")
    dependency_checks = wizard._dependency_checks
    monkeypatch.setattr(wizard, "_dependency_checks", lambda: ([], []))
    monkeypatch.setattr(wizard, "_check_playwright_chromium", lambda: {"ok": True, "detail": "chromium.exe", "path": "chromium.exe"})

    def forbidden(*args, **kwargs):
        pytest.fail("Unexpected external operation")

    monkeypatch.setattr(wizard, "_install_playwright_chromium", forbidden)
    monkeypatch.setattr(wizard, "_install_background_services", forbidden)
    monkeypatch.setattr(wizard.SetupConversation, "_test_email_login", forbidden)
    monkeypatch.setattr(wizard.SetupConversation, "launch_main_agent", forbidden)
    saved_credentials = []

    def load_agent_config():
        if paths.AGENT_CONFIG_PATH.exists():
            return json.loads(paths.AGENT_CONFIG_PATH.read_text(encoding="utf-8"))
        return {}

    def save_credentials(**updates):
        saved_credentials.append(updates)
        if updates.get("school_username") and updates.get("school_password"):
            monkeypatch.setenv("SCHOOL_TELECOM_PARIS_USERNAME", updates["school_username"])
            monkeypatch.setenv("SCHOOL_TELECOM_PARIS_PASSWORD", updates["school_password"])
        return {"success": True, "saved": ["SCHOOL_TELECOM_PARIS_USERNAME", "SCHOOL_TELECOM_PARIS_PASSWORD"]}

    monkeypatch.setitem(sys.modules, "agent", SimpleNamespace(load_agent_config=load_agent_config, tool_save_credentials=save_credentials))
    monkeypatch.setattr(wizard, "_apply_credential_updates", lambda updates: save_credentials(**updates) if any(updates.values()) else None)

    def doctor():
        current = load_agent_config()
        return {"config_file_exists": paths.CONFIG_PATH.exists(), "agent": {"configured": bool(current.get("api_key") and current.get("model")), "model": current.get("model"), "base_url": current.get("base_url")}}

    monkeypatch.setattr(wizard, "_doctor_status", doctor)
    parser = argparse.ArgumentParser()
    wizard.register_setup_parser(parser.add_subparsers(), lambda value: (22, 0))
    args = parser.parse_args(["setup", "--skip-launchd"])
    yield SimpleNamespace(args=args, saved=saved_credentials, doctor=doctor, dependency_checks=dependency_checks)


def replies(monkeypatch, values):
    values = iter(values)

    def read(prompt=""):
        print(prompt, end="")
        return next(values)

    monkeypatch.setattr("builtins.input", read)


@pytest.mark.parametrize("lang,skip,greeting,account,finished", [
    ("en", "skip", "Let's configure Telecom Agent.", "campus account", "Setup is complete"),
    ("fr", "passer", "Commençons la configuration de Telecom Agent.", "compte Télécom Paris", "La configuration est terminée"),
    ("zh", "跳过", "现在开始配置 Telecom Agent。", "校园账号", "配置向导已完成"),
])
def test_complete_conversation_in_selected_language(setup_env, monkeypatch, capsys, lang, skip, greeting, account, finished):
    monkeypatch.setattr(wizard, "_test_llm_connection", lambda *args: (True, ""))
    def select(**kwargs):
        print("LANGUAGE SELECTION")
        i18n.set_language(lang)
        return lang

    monkeypatch.setattr(i18n, "ensure_language_selected", select, raising=False)
    replies(monkeypatch, ["sk-test-key-1234567890", "", "", "student-26", skip, skip, skip])
    secrets = iter(["test-password", "test-password"])
    monkeypatch.setattr(wizard, "_read_secret", lambda prompt: next(secrets))
    assert wizard.run_setup_wizard(setup_env.args) == 0
    output = capsys.readouterr().out
    assert output.startswith("LANGUAGE SELECTION\n")
    assert greeting in output
    assert account in output
    assert finished in output
    assert not re.search(r"\b(?:setup|terminal)\.[a-z_]", output)
    assert "sk-test-key-1234567890" not in output
    assert "test-password" not in output
    assert setup_env.saved[0]["school_username"] == "student-26"
    assert setup_env.saved[0]["email_username"] == ""
    assert setup_env.saved[0]["email_password"] == ""
    saved_model = json.loads(paths.AGENT_CONFIG_PATH.read_text(encoding="utf-8"))
    assert saved_model["model"] == "deepseek-v4-flash"


@pytest.mark.parametrize("assume_yes,tty", [(True, True), (False, False), (True, False)])
@pytest.mark.parametrize("lang,finished", [("en", "Setup wizard finished"), ("fr", "Assistant de configuration terminé"), ("zh", "配置向导已结束")])
def test_automatic_setup_never_prompts(setup_env, monkeypatch, capsys, assume_yes, tty, lang, finished):
    setup_env.args.assume_yes = assume_yes
    monkeypatch.setattr(sys.stdin, "isatty", lambda: tty)

    def select(*, interactive=None, **kwargs):
        assert interactive is False
        i18n.set_language(lang)
        return lang

    monkeypatch.setattr(i18n, "ensure_language_selected", select, raising=False)
    monkeypatch.setattr("builtins.input", lambda *args: pytest.fail("Noninteractive setup requested input"))
    assert wizard.run_setup_wizard(setup_env.args) == 0
    output = capsys.readouterr().out
    assert finished in output
    assert not re.search(r"\b(?:setup|terminal)\.[a-z_]", output)
    assert setup_env.saved == []


@pytest.mark.parametrize("error,code", [(EOFError(), 0), (KeyboardInterrupt(), 0), (OSError("private diagnostic"), 1)])
def test_selection_failure_stops_before_credentials_or_greeting(setup_env, monkeypatch, capsys, error, code):
    def select(**kwargs):
        raise error

    monkeypatch.setattr(i18n, "ensure_language_selected", select, raising=False)
    monkeypatch.setattr(wizard, "_dependency_checks", lambda: pytest.fail("Continued after failed language selection"))
    setup_env.args.llm_api_key = "secret-not-to-save"
    assert wizard.run_setup_wizard(setup_env.args) == code
    output = capsys.readouterr().out
    assert "Let's configure" not in output
    assert "private diagnostic" not in output
    assert not paths.AGENT_CONFIG_PATH.exists()
    assert not paths.ENV_PATH.exists()
    assert not setup_env.saved


@pytest.mark.parametrize("raw,intent", [
    ("oui", "yes"), ("continuer", "yes"), ("démarrer", "yes"), ("passer", "skip"),
    ("plus tard", "skip"), ("non", "skip"), ("quitter", "quit"), ("annuler", "quit"),
    ("aide", "help"), ("état", "status"), ("statut", "status"), ("pourquoi ?", "question"),
    ("继续启动", "yes"), ("不", "skip"), ("是", "yes"), ("skip-26", "text"),
    ("exit-26", "text"), ("helpful-26", "text"), ("student@example.fr", "text"),
])
def test_localized_controls_do_not_consume_user_identifiers(raw, intent):
    assert wizard._classify_reply(raw) == intent


@pytest.mark.parametrize("lang,answer,expected", [("fr", "oui", True), ("fr", "non", False), ("zh", "是", True), ("zh", "否", False), ("en", "yes", True)])
def test_confirm_accepts_localized_answers(setup_env, monkeypatch, lang, answer, expected):
    i18n.set_language(lang)
    replies(monkeypatch, [answer])
    assert wizard._confirm("?", False, False) is expected


@pytest.mark.parametrize("lang,invalid", [("en", "Please answer"), ("fr", "Répondez"), ("zh", "请输入")])
def test_confirm_validation_is_localized(setup_env, monkeypatch, capsys, lang, invalid):
    i18n.set_language(lang)
    replies(monkeypatch, ["invalid", "yes"])
    assert wizard._confirm("?", False, False)
    assert invalid in capsys.readouterr().out


@pytest.mark.parametrize("lang,fragment", [("en", "API key is empty"), ("fr", "clé API est vide"), ("zh", "API Key 为空")])
def test_llm_validation_is_localized(setup_env, monkeypatch, lang, fragment):
    previous = i18n.get_language()
    i18n.set_language(lang)
    try:
        ok, error = wizard._test_llm_connection("https://example.invalid", "", "test-model")
        assert not ok
        assert fragment in error
    finally:
        i18n.set_language(previous)


def test_setup_catalogs_have_equivalent_keys_and_placeholders():
    root = Path(wizard.__file__).parent / "locales"
    catalogs = {}
    for lang in ("en", "fr", "zh"):
        path = root / f"setup.{lang}.json"
        assert path.exists(), f"Missing setup catalog: {lang}"
        catalogs[lang] = json.loads(path.read_text(encoding="utf-8"))
    assert catalogs["en"].keys() == catalogs["fr"].keys() == catalogs["zh"].keys()
    formatter = string.Formatter()
    for key in catalogs["en"]:
        assert key.startswith("setup.") or key.startswith("terminal.")
        placeholders = [{field for _, field, _, _ in formatter.parse(catalog[key]) if field is not None} for catalog in catalogs.values()]
        assert placeholders[0] == placeholders[1] == placeholders[2], key
        assert all(catalog[key].strip() for catalog in catalogs.values()), key


@pytest.mark.parametrize("lang,choice,skip,greeting", [
    ("en", "", "skip", "Let's configure Telecom Agent."),
    ("fr", "3", "passer", "Commençons la configuration de Telecom Agent."),
    ("zh", "1", "跳过", "现在开始配置 Telecom Agent。"),
])
def test_real_language_selection_precedes_output_and_preserves_settings(setup_env, monkeypatch, capsys, lang, choice, skip, greeting):
    paths.atomic_write_json(paths.CONFIG_PATH, {"language": "en", "schools": {"test": {"enabled": True}}, "telegram_enabled": False})
    i18n.configure_language()
    replies(monkeypatch, [choice, skip, skip, skip])
    assert wizard.run_setup_wizard(setup_env.args) == 0
    output = capsys.readouterr().out
    assert output.startswith("Welcome to Telecom Agent!\nPlease choose your preferred language:")
    assert output.index("Enter 1, 2 or 3") < output.index(greeting)
    assert greeting in output
    saved = json.loads(paths.CONFIG_PATH.read_text(encoding="utf-8"))
    assert saved == {"language": lang, "language_selected": True, "schools": {"test": {"enabled": True}}, "telegram_enabled": False}
    assert setup_env.saved == []


def test_language_save_failure_is_reported_once_without_secret_processing(setup_env, monkeypatch, capsys):
    i18n.configure_language()
    replies(monkeypatch, ["3"])

    def fail_save(self, changes):
        raise OSError("secret diagnostic")

    monkeypatch.setattr(config.ConfigStore, "update", fail_save)
    setup_env.args.llm_api_key = "must-not-save"
    assert wizard.run_setup_wizard(setup_env.args) == 1
    output = capsys.readouterr().out
    error = i18n.t("language.save_failed", lang="fr")
    assert output.count(error) == 1
    assert "Commençons" not in output
    assert "secret diagnostic" not in output
    assert not paths.AGENT_CONFIG_PATH.exists()
    assert setup_env.saved == []


def test_process_override_is_not_persisted_by_setup(setup_env, monkeypatch, capsys):
    paths.atomic_write_json(paths.CONFIG_PATH, {"language": "fr", "language_selected": True})
    i18n.configure_language("zh")
    replies(monkeypatch, ["跳过", "跳过", "跳过"])
    assert wizard.run_setup_wizard(setup_env.args) == 0
    output = capsys.readouterr().out
    assert "现在开始配置" in output
    assert "Please choose" not in output
    assert json.loads(paths.CONFIG_PATH.read_text(encoding="utf-8"))["language"] == "fr"


@pytest.mark.parametrize("stage", ["model", "url"])
@pytest.mark.parametrize("lang,control,quit", [("en", "skip", False), ("fr", "passer", False), ("zh", "退出", True)])
def test_controls_during_model_fields_do_not_test_or_save_api(setup_env, monkeypatch, stage, lang, control, quit):
    i18n.set_language(lang)
    values = ["sk-test-123456789012345"]
    if stage == "url":
        values.append("custom-model-v2")
    values.append(control)
    replies(monkeypatch, values)
    monkeypatch.setattr(wizard, "_test_llm_connection", lambda *args: pytest.fail("Control was sent to the model API"))
    conversation = wizard.SetupConversation(setup_env.args)
    assert conversation.handle_agent(setup_env.doctor()) is (not quit)
    assert not paths.AGENT_CONFIG_PATH.exists()
    if not quit:
        assert "agent" in conversation.skipped_steps


def test_skip_credential_flag_prevents_conversational_account_prompt(setup_env, monkeypatch, capsys):
    setup_env.args.skip_credential_prompts = True
    replies(monkeypatch, ["skip"])
    assert wizard.run_setup_wizard(setup_env.args) == 0
    assert "Enter your cerbère" not in capsys.readouterr().out
    assert setup_env.saved == []


@pytest.mark.parametrize("lang,failed,saved", [
    ("en", "Connection test failed", "Connection test passed"),
    ("fr", "Le test de connexion a échoué", "Le test de connexion a réussi"),
    ("zh", "连接测试失败", "连接测试通过"),
])
def test_model_retry_then_success_preserves_custom_identifiers(setup_env, monkeypatch, capsys, lang, failed, saved):
    i18n.set_language(lang)
    attempts = iter([(False, "provider diagnostic"), (True, "")])
    probes = []

    def probe(url, key, model):
        probes.append((url, key, model))
        return next(attempts)

    monkeypatch.setattr(wizard, "_test_llm_connection", probe)
    replies(monkeypatch, ["sk-first-1234567890123", "custom-model", "https://example.invalid/v1", "sk-second-1234567890123", "custom-model-2", "https://example.invalid/v2"])
    conversation = wizard.SetupConversation(setup_env.args)
    assert conversation.handle_agent(setup_env.doctor())
    output = capsys.readouterr().out
    assert failed in output and saved in output
    assert "sk-first" not in output and "sk-second" not in output
    persisted = json.loads(paths.AGENT_CONFIG_PATH.read_text(encoding="utf-8"))
    assert persisted == {"base_url": "https://example.invalid/v2", "api_key": "sk-second-1234567890123", "model": "custom-model-2"}
    assert len(probes) == 2


@pytest.mark.parametrize("lang,mismatch", [("en", "passwords do not match"), ("fr", "mots de passe ne correspondent pas"), ("zh", "两次输入不一致")])
def test_password_confirmation_retries_without_printing_password(setup_env, monkeypatch, capsys, lang, mismatch):
    i18n.set_language(lang)
    secrets = iter(["test-a", "test-b", "test-c", "test-c"])
    monkeypatch.setattr(wizard, "_read_secret", lambda prompt: next(secrets))
    conversation = wizard.SetupConversation(setup_env.args)
    assert conversation._read_password_confirmed("label") == "test-c"
    output = capsys.readouterr().out
    assert mismatch in output
    assert not re.search("test-[abc]", output)


@pytest.mark.parametrize("lang,good,bad", [("en", "Email login succeeded", "Unable to connect"), ("fr", "Connexion à la messagerie réussie", "Impossible de se connecter"), ("zh", "邮箱登录成功", "邮箱连接失败")])
@pytest.mark.parametrize("ok", [True, False])
def test_email_results_have_localized_summary_without_raw_secrets(setup_env, monkeypatch, capsys, lang, good, bad, ok):
    i18n.set_language(lang)
    replies(monkeypatch, ["student-26", "user@telecom-paris.fr"])
    secrets = iter(["school-test", "school-test", "mail-test", "mail-test"])
    monkeypatch.setattr(wizard, "_read_secret", lambda prompt: next(secrets))
    monkeypatch.setattr(wizard.SetupConversation, "_test_email_login", lambda self: (ok, "raw diagnostic containing mail-test"))
    assert wizard.SetupConversation(setup_env.args).handle_telecom_account(setup_env.doctor())
    output = capsys.readouterr().out
    assert (good if ok else bad) in output
    assert "raw diagnostic" not in output
    assert "mail-test" not in output
    assert setup_env.saved[0]["email_username"] == "user@telecom-paris.fr"


@pytest.mark.parametrize("lang,purpose,failed", [("en", "browser automation", "import failed"), ("fr", "automatisation du navigateur", "échec du chargement"), ("zh", "浏览器自动化", "导入失败")])
def test_dependency_purposes_and_import_errors_are_localized(setup_env, monkeypatch, lang, purpose, failed):
    i18n.set_language(lang)

    def import_module(name):
        raise ImportError("diagnostic")

    monkeypatch.setattr(wizard.importlib, "import_module", import_module)
    results, fatal = setup_env.dependency_checks()
    assert len(results) == 3 and len(fatal) == 2
    assert purpose in results[0]["detail"]
    assert failed in results[0]["detail"]
    assert "diagnostic" in results[0]["detail"]


@pytest.mark.parametrize("lang,fragment", [("en", "required dependencies"), ("fr", "dépendances requises"), ("zh", "必需依赖")])
@pytest.mark.parametrize("automatic", [True, False])
def test_dependency_failure_stops_before_saving_credentials(setup_env, monkeypatch, capsys, lang, fragment, automatic):
    i18n.set_language(lang)
    setup_env.args.assume_yes = automatic
    setup_env.args.llm_api_key = "do-not-save"
    monkeypatch.setattr(wizard, "_dependency_checks", lambda: ([], ["dependency diagnostic"]))
    assert wizard.run_setup_wizard(setup_env.args) == 1
    assert fragment in capsys.readouterr().out
    assert not paths.AGENT_CONFIG_PATH.exists()
    assert setup_env.saved == []


@pytest.mark.parametrize("lang,fragment", [("en", "installation failed"), ("fr", "installation de Playwright Chromium a échoué"), ("zh", "安装失败")])
@pytest.mark.parametrize("automatic", [True, False])
def test_chromium_install_failure_is_localized(setup_env, monkeypatch, capsys, lang, fragment, automatic):
    i18n.set_language(lang)
    monkeypatch.setattr(wizard, "_install_playwright_chromium", lambda: False)
    monkeypatch.setattr(wizard, "_check_playwright_chromium", lambda: {"ok": False, "detail": "missing.exe"})
    if automatic:
        setup_env.args.assume_yes = True
        assert wizard.run_setup_wizard(setup_env.args) == 1
    else:
        conversation = wizard.SetupConversation(setup_env.args)
        assert conversation.handle_playwright(setup_env.doctor())
        assert "playwright" in conversation.skipped_steps
    assert fragment in capsys.readouterr().out


@pytest.mark.parametrize("lang,expected", [
    ("en", ["Unable to connect", "invalid or expired", "was not found", "timed out", "API test failed"]),
    ("fr", ["Impossible de joindre", "invalide ou a expiré", "est introuvable", "a expiré après", "test de l'API a échoué"]),
    ("zh", ["无法连接", "无效或已失效", "未找到模型", "连接超时", "API 测试失败"]),
])
@pytest.mark.parametrize("index,error", list(enumerate(["Connection error", "Invalid API key", "404 model not found", "timed out", "secret-key-test raw provider error"])))
def test_llm_provider_errors_are_summarized_without_leaking_secrets(setup_env, monkeypatch, lang, expected, index, error):
    i18n.set_language(lang)

    def create(**kwargs):
        assert kwargs["model"] == "custom-model"
        assert kwargs["max_tokens"] == 16
        assert kwargs["timeout"] == 15
        raise RuntimeError(error)

    def client(**kwargs):
        assert kwargs["api_key"] == "secret-key-test"
        assert kwargs["base_url"] == "https://example.invalid/v1"
        return SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))

    monkeypatch.setitem(sys.modules, "openai", SimpleNamespace(OpenAI=client))
    ok, summary = wizard._test_llm_connection("https://example.invalid/v1/", "secret-key-test", "custom-model")
    assert ok is False
    assert expected[index] in summary
    assert "secret-key-test" not in summary


@pytest.mark.parametrize("lang,url_error,model_error", [("en", "Invalid Base URL", "Model name is empty"), ("fr", "URL de base doit commencer", "nom du modèle est vide"), ("zh", "Base URL 格式不正确", "模型名称为空")])
def test_localized_validation_runs_before_api_client_creation(setup_env, monkeypatch, lang, url_error, model_error):
    i18n.set_language(lang)
    monkeypatch.setitem(sys.modules, "openai", SimpleNamespace(OpenAI=lambda **kwargs: pytest.fail("Invalid settings reached API client")))
    assert url_error in wizard._test_llm_connection("example.invalid", "fake-key", "model")[1]
    assert model_error in wizard._test_llm_connection("https://example.invalid", "fake-key", " ")[1]


@pytest.mark.parametrize("lang,fragment", [("en", "Unable to save configuration"), ("fr", "Impossible d'enregistrer la configuration"), ("zh", "配置保存失败")])
def test_model_save_failure_does_not_continue_to_credentials(setup_env, monkeypatch, capsys, lang, fragment):
    i18n.set_language(lang)
    replies(monkeypatch, ["sk-test-12345678901234", "", ""])
    monkeypatch.setattr(wizard, "_test_llm_connection", lambda *args: (True, ""))

    def fail_write(*args, **kwargs):
        raise OSError("secret diagnostic")

    monkeypatch.setattr(wizard, "atomic_write_json", fail_write)
    assert wizard.run_setup_wizard(setup_env.args) == 1
    output = capsys.readouterr().out
    assert fragment in output
    assert "secret diagnostic" not in output
    assert "sk-test-12345678901234" not in output
    assert not paths.AGENT_CONFIG_PATH.exists()
    assert setup_env.saved == []


@pytest.mark.parametrize("exception", [EOFError, KeyboardInterrupt])
def test_password_cancellation_does_not_save_partial_credentials(setup_env, monkeypatch, exception):
    replies(monkeypatch, ["skip", "student-26"])

    def cancel(prompt):
        raise exception()

    monkeypatch.setattr(wizard, "_read_secret", cancel)
    assert wizard.run_setup_wizard(setup_env.args) == 0
    assert setup_env.saved == []
    assert not paths.ENV_PATH.exists()


@pytest.mark.parametrize("lang,word,fragment", [("en", "help", "API key"), ("fr", "aide", "clé API"), ("zh", "帮助", "API Key")])
def test_help_and_status_during_model_choice_are_not_saved_as_model(setup_env, monkeypatch, capsys, lang, word, fragment):
    i18n.set_language(lang)
    replies(monkeypatch, ["sk-test-1234567890123", word, "status", "custom-model", ""])
    monkeypatch.setattr(wizard, "_test_llm_connection", lambda *args: (True, ""))
    assert wizard.SetupConversation(setup_env.args).handle_agent(setup_env.doctor())
    output = capsys.readouterr().out
    assert fragment in output
    assert "config.json" in output
    assert json.loads(paths.AGENT_CONFIG_PATH.read_text(encoding="utf-8"))["model"] == "custom-model"


@pytest.mark.parametrize("lang,fragment", [("en", "background service installation"), ("fr", "installation des services en arrière-plan"), ("zh", "跳过后台服务安装")])
def test_setup_help_uses_language_at_parser_construction(setup_env, lang, fragment):
    i18n.set_language(lang)
    parser = argparse.ArgumentParser()
    subparsers = parser.add_subparsers()
    wizard.register_setup_parser(subparsers, lambda value: (22, 0))
    help_text = subparsers.choices["setup"].format_help()
    assert fragment in help_text
    assert "--skip-launchd" in help_text
    assert not re.search(r"\bsetup\.[a-z_]", help_text)


@pytest.mark.parametrize("lang,fragment", [("en", "installation failed"), ("fr", "installation des services en arrière-plan a échoué"), ("zh", "后台服务安装失败")])
def test_background_service_failure_has_localized_summary(setup_env, monkeypatch, capsys, lang, fragment):
    i18n.set_language(lang)
    setup_env.args.skip_launchd = False
    replies(monkeypatch, ["yes"])

    def fail_install(args):
        raise RuntimeError("scheduler diagnostic")

    monkeypatch.setattr(wizard, "_install_background_services", fail_install)
    assert wizard._maybe_install_background_services(setup_env.args, setup_env.doctor()) is False
    assert fragment in capsys.readouterr().out


@pytest.mark.parametrize("lang,expected", [("en", "[no]"), ("fr", "[non]"), ("zh", "[否]")])
def test_unconfigured_services_use_default_without_prompt_in_pipe(setup_env, monkeypatch, capsys, lang, expected):
    i18n.set_language(lang)
    setup_env.args.skip_launchd = False
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    monkeypatch.setattr("builtins.input", lambda *args: pytest.fail("Pipe requested service confirmation"))
    assert wizard._maybe_install_background_services(setup_env.args, setup_env.doctor()) is False
    assert expected in capsys.readouterr().out


@pytest.mark.parametrize("lang,prefix", [("en", "Runtime data directory"), ("fr", "Dossier des données"), ("zh", "运行数据目录")])
def test_runtime_summary_translates_labels_without_changing_paths(setup_env, capsys, lang, prefix):
    i18n.set_language(lang)
    wizard._print_runtime_summary()
    output = capsys.readouterr().out
    assert output.startswith(prefix)
    for path in (paths.DATA_DIR, paths.CONFIG_PATH, paths.ENV_PATH, paths.AGENT_CONFIG_PATH):
        assert str(path) in output
