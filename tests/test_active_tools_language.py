"""Active tool copy follows the current language without changing tool contracts."""
import json
import sys
from pathlib import Path
from string import Formatter
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from telecom_agent import i18n
from telecom_agent.agent import tools


@pytest.fixture(autouse=True)
def isolated_tools(monkeypatch, tmp_path):
    monkeypatch.setattr(i18n, "_current", "en")
    monkeypatch.setattr(i18n, "_catalogs", {})
    for name in ("CONFIG_PATH", "USER_PROFILE_PATH", "REMINDERS_PATH"):
        monkeypatch.setattr(tools, name, tmp_path / name.lower())
    monkeypatch.setattr(tools, "_get_email_creds", lambda: ("", ""))
    monkeypatch.setattr(tools.requests, "get", Mock(side_effect=AssertionError("No network")))


@pytest.mark.parametrize("lang,school_label,email_label", [
    ("en", "School account", "Email password"),
    ("fr", "Compte scolaire", "Mot de passe de messagerie"),
    ("zh", "学校账号", "邮箱密码"),
])
def test_credential_result_localizes_labels_without_exposing_values(monkeypatch, lang, school_label, email_label):
    i18n.set_language(lang)
    monkeypatch.setattr(tools, "ENV_PATH", Mock(exists=lambda: False))
    monkeypatch.setattr(tools, "os", SimpleNamespace(environ={}))
    result = tools.tool_save_credentials(school_id="test-school", school_username="test-user", email_password="test-only")
    assert result == {"saved": [school_label, email_label], "success": True}
    assert "test-only" not in json.dumps(result)


@pytest.mark.parametrize("lang,blocked,confirm", [
    ("en", "host did not approve", "confirmation"),
    ("fr", "hôte", "confirmation"),
    ("zh", "宿主", "确认"),
])
def test_python_approval_stays_host_only_in_every_language(monkeypatch, lang, blocked, confirm):
    i18n.set_language(lang)
    monkeypatch.setattr(tools.subprocess, "run", Mock(side_effect=AssertionError("Must not execute")))
    result = json.loads(tools.run_tool("execute_python", {"code": "print('original')", "_host_approved": True}))
    assert result["ok"] is False and result["requires_confirmation"] is True
    assert result["code"] == "print('original')"
    assert blocked in result["error"]
    assert confirm in result["next_action"]


@pytest.mark.parametrize("lang,time_error,missing,email,unknown", [
    ("en", "Cannot parse time", "No reminder", "Email account", "Unknown tool"),
    ("fr", "Impossible d'analyser", "Aucun rappel", "Compte de messagerie", "Outil inconnu"),
    ("zh", "无法解析时间", "未找到", "邮箱账号", "未知工具"),
])
def test_validation_messages_and_machine_fields(lang, time_error, missing, email, unknown):
    i18n.set_language(lang)
    assert time_error in tools.tool_add_reminder("Original", "not-a-date")["error"]
    assert "not-a-date" in tools.tool_add_reminder("Original", "not-a-date")["error"]
    assert missing in tools.tool_remove_reminder(987)["error"]
    result = tools.tool_read_emails()
    assert email in result["error"]
    assert "EMAIL_USERNAME" in result["hint"]
    assert unknown in json.loads(tools.run_tool("external_unknown", {}))["error"]


@pytest.mark.parametrize("lang,summary", [("en", "IMAP login failed"), ("fr", "Connexion IMAP impossible"), ("zh", "IMAP 登录失败")])
def test_email_error_preserves_external_details(monkeypatch, lang, summary):
    i18n.set_language(lang)
    monkeypatch.setattr(tools, "_imap_connect", Mock(side_effect=RuntimeError("Original server detail 503")))
    error = tools.tool_search_emails("Original keyword")["error"]
    assert summary in error and "Original server detail 503" in error


def test_language_is_resolved_at_call_time_for_profile_and_mcp(monkeypatch):
    tools.USER_PROFILE_PATH.write_text("{broken", encoding="utf-8")
    for lang,profile,warning in [("en", "Cannot read user profile", "external MCP server"), ("fr", "Impossible de lire le profil", "serveur MCP externe"), ("zh", "无法读取用户画像", "外部 MCP 服务器")]:
        i18n.set_language(lang)
        assert profile in tools.tool_get_user_profile()["error"]
        result = tools.tool_add_mcp_server("sample", command="test-command")
        assert warning in result["message"]
        assert result["requires_confirmation"] is True
        assert result["external_target"] == "test-command"
        assert not tools.CONFIG_PATH.exists()


@pytest.mark.parametrize("lang,scan", [("en", "Scan"), ("fr", "Scannez"), ("zh", "扫描")])
def test_wechat_qr_pending_message(monkeypatch, lang, scan):
    import httpx

    i18n.set_language(lang)
    monkeypatch.setattr(httpx, "get", lambda *a, **k: SimpleNamespace(json=lambda: {"qrcode": "original-key", "qrcode_img_content": "https://example.invalid/qr"}))
    qr = Mock()
    qr.make_image.return_value.save.side_effect = lambda buf, **kw: buf.write(b"fake-png")
    monkeypatch.setitem(sys.modules, "qrcode", SimpleNamespace(QRCode=lambda **kw: qr))
    result = tools.tool_setup_wechat()
    assert result["pending"] is True and result["success"] is False
    assert scan in result["message"]
    assert result["qrcode_key"] == "original-key"
    assert result["qr_url"] == "https://example.invalid/qr"


def test_active_file_and_skill_validation_in_french(tmp_path):
    i18n.set_language("fr")
    assert "introuvable" in tools.tool_parse_local_file(str(tmp_path / "original.txt"))["error"]
    assert "original.txt" in tools.tool_parse_local_file(str(tmp_path / "original.txt"))["error"]
    assert "vide" in tools.tool_parse_local_files([])["error"]
    assert "requis" in tools.tool_add_skill("sample")["error"]
    assert "nom" in tools.tool_create_skill()["questions"][0]


def test_generated_skill_copy_keeps_original_requirements():
    i18n.set_language("fr")
    result = tools.tool_create_skill(
        name="original-skill", purpose="原始需求", triggers=["Original trigger"],
        instructions="Original instructions", constraints="Original constraints",
        examples="Original examples",
    )
    content = Path(result["path"]).read_text(encoding="utf-8")
    assert "Utilisez ce skill lorsque 原始需求" in content
    assert "## Déclencheurs" in content and "## Contraintes" in content
    assert "Original instructions" in content and "Original examples" in content


@pytest.mark.parametrize("lang,expired,timeout,success,failure", [
    ("en", "expired", "timed out", "login succeeded", "setup failed"),
    ("fr", "expiré", "Délai", "réussie", "Échec"),
    ("zh", "已过期", "超时", "登录成功", "配置失败"),
])
def test_wechat_terminal_states_are_localized(monkeypatch, capsys, lang, expired, timeout, success, failure):
    i18n.set_language(lang)
    qr = Mock()
    qr.make_image.side_effect = RuntimeError("No image backend")
    monkeypatch.setitem(sys.modules, "qrcode", SimpleNamespace(QRCode=lambda **kw: qr))
    initial = {"qrcode": "original-key", "qrcode_img_content": "https://example.invalid/qr"}

    def use_status(payload):
        responses = iter([initial, payload])
        monkeypatch.setitem(sys.modules, "httpx", SimpleNamespace(get=lambda *a, **k: SimpleNamespace(json=lambda: next(responses))))

    use_status({"code": 9})
    result = tools.tool_setup_wechat()
    assert expired in result["error"] and "code=9" in result["error"]
    assert {"en": "Scan", "fr": "Scannez", "zh": "二维码"}[lang] in capsys.readouterr().out
    for started in (False, True):
        use_status({"code": 0, "bot_token": "synthetic", "account_id": "original-account", "user_id": "original-user"})
        monkeypatch.setattr(tools, "_try_start_wechat_daemon", lambda: started)
        result = tools.tool_setup_wechat()
        assert success in result["message"] and result["daemon_started"] is started
        assert result["success"] is True
        if not started:
            assert "telecom-agent wechat-bot" in result["message"]
    use_status({"code": 9})
    ticks = iter([0, 301])
    monkeypatch.setitem(sys.modules, "time", SimpleNamespace(monotonic=lambda: next(ticks)))
    assert timeout in tools.tool_setup_wechat()["error"]
    monkeypatch.setitem(sys.modules, "httpx", SimpleNamespace(get=Mock(side_effect=RuntimeError("Original API error"))))
    result = tools.tool_setup_wechat()
    assert failure in result["error"] and "Original API error" in result["error"]


@pytest.mark.parametrize("lang,summary", [("en", "Email sending failed"), ("fr", "Échec de l'envoi"), ("zh", "发送邮件失败")])
def test_smtp_failure_has_local_summary(monkeypatch, lang, summary):
    import smtplib

    i18n.set_language(lang)
    monkeypatch.setattr(tools, "_get_email_creds", lambda: ("synthetic@example.invalid", "synthetic"))
    monkeypatch.setattr(smtplib, "SMTP", Mock(side_effect=RuntimeError("Original SMTP detail")))
    result = tools.tool_send_email("nobody@example.invalid", "原始主题", "Original body")
    assert summary in result["error"] and "Original SMTP detail" in result["error"]


def test_mcp_api_failure_preserves_original_details(monkeypatch):
    from telecom_agent.extensions import mcp_client

    i18n.set_language("fr")
    monkeypatch.setattr(mcp_client, "call_tool", Mock(side_effect=RuntimeError("Original API detail")))
    error = json.loads(tools.run_tool("mcp__sample__fetch", {}))["error"]
    assert "Échec de l'outil" in error and "mcp__sample__fetch" in error
    assert "Original API detail" in error


def test_python_failure_localizes_summary_not_stdout_or_stderr(monkeypatch):
    i18n.set_language("fr")
    monkeypatch.setattr(tools.subprocess, "run", lambda *a, **k: SimpleNamespace(returncode=7, stdout="Original output", stderr="Original error"))
    result = tools.tool_execute_python("original-code", _host_approved=True)
    assert result["stdout"] == "Original output" and result["stderr"] == "Original error"
    assert "code 7" in result["error"] and "Original error" in result["error"]


@pytest.mark.parametrize("lang", ["en", "fr", "zh"])
@pytest.mark.parametrize("key,backend", [
    ("runtime.pdf_dependencies", "pdf_ocr"),
    ("runtime.pdf_ocr_missing", "pdf_ocr"),
    ("runtime.ppt_ocr_missing", "paddleocr"),
    ("runtime.ocr_missing", "paddleocr"),
    ("runtime.asr_missing", "whisper"),
])
def test_localized_parser_warnings_keep_backend_detection(lang, key, backend):
    i18n.set_language(lang)
    parsed = {"ok": True, "parser": "pypdf", "content": "", "warnings": [i18n.t(key)]}
    assert tools._detect_missing_parse_backend(parsed) == backend


@pytest.mark.parametrize("namespace", ["tools", "campus"])
def test_owned_catalogs_have_matching_keys_and_placeholders(namespace):
    root = Path(i18n.__file__).parent / "locales"
    catalogs = [json.loads((root / f"{namespace}.{lang}.json").read_text(encoding="utf-8")) for lang in ("en", "fr", "zh")]
    assert catalogs[0] and catalogs[0].keys() == catalogs[1].keys() == catalogs[2].keys()
    for key in catalogs[0]:
        assert key.startswith(namespace + ".")
        fields = [{field for _, field, _, _ in Formatter().parse(catalog[key]) if field is not None} for catalog in catalogs]
        assert fields[0] == fields[1] == fields[2], key
