"""Shared facts must not turn configuration or failed checks into readiness."""
from __future__ import annotations

import importlib
import json
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest


def capabilities():
    assert importlib.util.find_spec("telecom_agent.capabilities") is not None, "Missing shared capability API"
    return importlib.import_module("telecom_agent.capabilities")


@pytest.fixture
def runtime(monkeypatch, tmp_path):
    from telecom_agent import config, i18n, paths, scheduler

    monkeypatch.setattr(config, "_load_env", lambda: None)
    monkeypatch.setattr(config.ConfigStore, "_instance", None)
    monkeypatch.setattr(i18n, "_current", "en")
    for key in tuple(os.environ):
        if key.startswith(("OPENAI_", "DEEPSEEK_", "EMAIL_", "SCHOOL_")):
            monkeypatch.delenv(key)
    for name, filename in {
        "CONFIG_PATH": "config.json", "AGENT_CONFIG_PATH": "agent_config.json",
        "REMINDERS_PATH": "reminders.json", "REMIND_STATE_PATH": "remind_state.json",
        "ENV_PATH": ".env",
    }.items():
        monkeypatch.setattr(paths, name, tmp_path / filename)
    monkeypatch.setattr(paths, "DATA_DIR", tmp_path)
    instance = dict(id="test-profile", name="Test", project_root=str(paths.PROJECT_ROOT),
                    python_executable=sys.executable, data_dir=str(tmp_path), web_port=7869)
    monkeypatch.setitem(sys.modules, "telecom_agent.instances", SimpleNamespace(runtime_instance=lambda: instance))
    services = [dict(name=name, installed=False, enabled=False, program=None,
                     arguments=[], path_matches=None, error_code=None)
                for name in (*scheduler.available_service_names(), "web")]
    status = dict(complete=True, services=services)

    def daemon_status(*, instance, **kwargs):
        assert instance["id"] == "test-profile"
        assert instance["data_dir"] == str(tmp_path)
        return status

    monkeypatch.setattr(scheduler, "daemon_status", daemon_status)
    paths.atomic_write_json(paths.CONFIG_PATH, {})
    store = config.ConfigStore()
    monkeypatch.setattr(config, "cfg", store)
    return SimpleNamespace(paths=paths, store=store, services=services, status=status, instance=instance)


def test_catalog_covers_real_tools_commands_and_deferred_boundaries(runtime):
    cap = capabilities()
    from telecom_agent.agent.tools import TOOLS
    from telecom_agent.cli import build_parser
    from argparse import _SubParsersAction

    catalog = cap.capability_catalog()
    described = {tool for fact in catalog.values() for tool in fact["tools"]}
    assert described == {tool["function"]["name"] for tool in TOOLS}
    commands = {command for fact in catalog.values() for command in fact["commands"]}
    parser = build_parser()
    active_commands = next(a.choices for a in parser._actions if isinstance(a, _SubParsersAction))
    assert set(active_commands) <= commands
    assert catalog["canvas_homework"]["support"] == "deferred"
    assert catalog["wechat_reminders"]["support"] == "unsupported"
    assert catalog["additional_school_mailboxes"]["support"] == "configuration_only"
    assert catalog["python"]["clients"] == ["cli"]
    assert catalog["mcp_server"]["exposed_tools"] == ["get_ddls", "get_schedule"]
    assert catalog["reminders"]["channels"] == ["desktop", "telegram"]
    assert catalog["daily_report"]["channels"] == ["telegram"]
    assert "win32" in catalog["reminders"]["platforms"]
    for name, fact in catalog.items():
        assert fact["id"] == name
        assert fact["description"] and fact["prerequisites"] and fact["limitations"]
    catalog["reminders"]["channels"].append("wechat")
    assert "wechat" not in cap.capability_catalog()["reminders"]["channels"]


def test_configured_profile_is_not_verified_or_background_ready(runtime):
    cap = capabilities()
    runtime.paths.atomic_write_json(runtime.paths.AGENT_CONFIG_PATH,
                                    dict(api_key="private-key", model="example-model", base_url="https://llm.test/v1"))
    runtime.store.update(dict(telegram_token="private-token", telegram_allowed_ids=[7], telegram_enabled=True))
    result = cap.capability_status()
    datetime.fromisoformat(result["checked_at"])
    assert result["check_mode"] == "passive"
    assert result["agent"]["configured"] is True
    assert result["agent"]["verified"] is None
    reminders = result["capabilities"]["reminders"]
    assert reminders["background"]["installed"] is False
    assert reminders["background_ready"] is False
    assert reminders["channels"]["telegram"]["configured"] is True
    assert reminders["channels"]["telegram"]["verified"] is None
    assert reminders["delivery"]["accepted"] is None
    assert reminders["delivery"]["delivered"] is None


def test_malformed_telegram_recipient_is_unknown(runtime):
    runtime.store.update({"telegram_token": "test-token", "telegram_allowed_ids": ["--123"]})
    result = capabilities().capability_status()
    assert result["complete"] is False
    assert result["capabilities"]["telegram"]["configured"] is None
    assert any(error["scope"] == "channels" and error["error_code"] == "invalid_data" for error in result["errors"])


@pytest.mark.parametrize("session", [
    {"ws_token": {"value": "test-token"}, "cookies": {}},
    {"ws_token": "test-token", "cookies": {"synapses.test": ["bad-cookie"]}},
    {"ws_token": "test-token", "cookies": {"synapses.test": {"session": ["bad-value"]}}},
])
def test_malformed_session_values_are_unknown(runtime, session):
    runtime.store.update({"schools": {"telecom-paris": {
        "enabled": True, "moodle": {"base_url": "https://moodle.test"},
        "synapses": {"base_url": "https://synapses.test"}}}})
    runtime.paths.atomic_write_json(runtime.paths.DATA_DIR / "sessions" / "telecom-paris.json", session)
    result = capabilities().capability_status()
    assert result["complete"] is False
    assert result["campus"]["telecom-paris"]["has_moodle_token"] is None
    assert result["campus"]["telecom-paris"]["error_code"] == "invalid_data"


@pytest.mark.parametrize("enabled,path_matches,want", [(True, True, True), (False, True, False), (True, False, False), (True, None, None)])
def test_background_requires_enabled_instance_owned_task(runtime, enabled, path_matches, want):
    service = next(s for s in runtime.services if s["name"] == "remind-check")
    service.update(installed=True, enabled=enabled, path_matches=path_matches,
                   program=sys.executable, arguments=["--token", "task-secret"])
    result = capabilities().capability_status()
    assert result["capabilities"]["reminders"]["background_ready"] is want
    assert "task-secret" not in json.dumps(result)


def test_scheduler_failure_is_unknown_not_absent_or_unsupported(runtime, monkeypatch):
    from telecom_agent import scheduler

    def denied(**kwargs):
        raise PermissionError("password=provider-secret")

    monkeypatch.setattr(scheduler, "daemon_status", denied)
    result = capabilities().capability_status()
    reminders = result["capabilities"]["reminders"]
    assert result["complete"] is False
    assert reminders["background"]["installed"] is None
    assert reminders["background_ready"] is None
    assert reminders["background"]["error_code"] == "permission_denied"
    assert "provider-secret" not in json.dumps(result)


def test_incomplete_scheduler_does_not_invent_missing_services(runtime):
    runtime.status.update(complete=False, services=[], error="sensitive stderr")
    result = capabilities().capability_status()
    assert result["complete"] is False
    assert result["capabilities"]["reminders"]["background"]["installed"] is None
    assert "sensitive stderr" not in json.dumps(result)


def test_missing_instance_api_is_unknown_not_unsupported(runtime, monkeypatch):
    monkeypatch.setitem(sys.modules, "telecom_agent.instances", SimpleNamespace())
    result = capabilities().capability_status()
    assert result["instance"]["state"] == "unknown"
    assert result["capabilities"]["reminders"]["background_ready"] is None
    assert capabilities().capability_catalog()["reminders"]["support"] == "supported"


def test_passive_sessions_are_not_live_verification_and_urls_are_sanitized(runtime):
    runtime.store.update({"schools": {"telecom-paris": {
        "enabled": True, "moodle": {"base_url": "https://u:password@moodle.test/token-secret?key=query-secret#fragment-secret"},
        "synapses": {"base_url": "https://synapses.test"},
    }, "other": {"enabled": True, "configuration_only": True}}})
    runtime.paths.atomic_write_json(runtime.paths.DATA_DIR / "sessions" / "telecom-paris.json", {
        "saved_at": "2026-09-08T12:00:00+00:00", "ws_token": "session-secret",
        "cookies": {"synapses.test": {"ENT-SESSION": "cookie-secret"}},
    })
    result = capabilities().capability_status()
    school = result["campus"]["telecom-paris"]
    assert school["has_moodle_token"] is True
    assert school["has_synapses_cookies"] is True
    assert school["verified"] is None
    assert school["sources"]["moodle"] == "https://moodle.test"
    assert result["campus"]["other"]["support"] == "configuration_only"
    assert result["campus"]["other"]["enabled"] is False
    output = json.dumps(result)
    for secret in ("password", "token-secret", "query-secret", "fragment-secret", "session-secret", "cookie-secret"):
        assert secret not in output


@pytest.mark.parametrize("filename", ["config.json", "agent_config.json", "sessions/telecom-paris.json"])
def test_malformed_state_stays_unknown(runtime, filename):
    runtime.store.update({"schools": {"telecom-paris": {"enabled": True}}})
    path = runtime.paths.DATA_DIR / filename
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('{"private":', encoding="utf-8")
    result = capabilities().capability_status()
    assert result["complete"] is False
    assert any(e["error_code"] == "invalid_data" for e in result["errors"])
    if filename == "config.json":
        assert result["capabilities"]["telegram"]["configured"] is None
    elif filename == "agent_config.json":
        assert result["agent"]["configured"] is None
    else:
        assert result["campus"]["telecom-paris"]["has_moodle_token"] is None


def test_check_setup_keeps_legacy_fields_and_adds_evidence(runtime):
    from telecom_agent.agent import tools

    runtime.paths.atomic_write_json(runtime.paths.AGENT_CONFIG_PATH, {
        "api_key": "private-key", "model": "example", "base_url": "https://u:llm-secret@llm.test/a-secret?api_key=query-secret",
    })
    result = tools.tool_check_setup()
    assert {"agent", "campus", "config_file_exists"} <= result.keys()
    assert {"configured", "model", "base_url"} <= result["agent"].keys()
    assert result["agent"]["base_url"] == "https://llm.test"
    assert result["evidence"]["check_mode"] == "passive"
    assert result["agent"]["verified"] is None
    assert "secret" not in json.dumps(result)


def test_reminder_saved_and_list_do_not_promise_notifications(runtime, monkeypatch):
    from telecom_agent.agent import tools

    monkeypatch.setattr(tools, "REMINDERS_PATH", runtime.paths.REMINDERS_PATH)
    saved = tools.tool_add_reminder("exam", "2026-10-10 09:00")
    assert saved["ok"] is True
    assert saved["notification_readiness"]["background_ready"] is False
    assert saved["notification_readiness"]["delivery"]["delivered"] is None
    listed = tools.tool_list_reminders()
    assert listed["active"][0]["title"] == "exam"
    assert listed["notification_readiness"]["background_ready"] is False


def test_details_tool_dispatch_and_unknown_name_do_not_echo_input(runtime):
    from telecom_agent.agent import tools

    result = json.loads(tools.run_tool("get_capability_details", {"name": "reminders"}))
    assert result["capability"]["id"] == "reminders"
    assert result["status"]["background_ready"] is False
    unknown = capabilities().capability_details("https://u:secret@provider.test/token")
    assert unknown["error_code"] == "unknown_capability"
    assert "secret" not in json.dumps(unknown)


def test_shared_prompt_injects_catalog_on_build_and_refresh(runtime, monkeypatch):
    cap = capabilities()
    from telecom_agent.agent import prompts

    monkeypatch.setattr(cap, "capability_summary", lambda **kwargs: "CATALOG FACTS")
    prompt = prompts.build_system_prompt(lang="fr")
    assert "CATALOG FACTS" in prompt
    assert "everything is ready" not in prompt
    assert "try the closest tool" not in prompt
    assert "get_capability_details" in prompt
    messages = [{"role": "system", "content": "stale"}, {"role": "user", "content": "hi"}]
    prompts.refresh_system_prompt(messages, lang="zh")
    assert "CATALOG FACTS" in messages[0]["content"]
    assert messages[1]["content"] == "hi"


def test_locale_parity_and_summary_is_compact(runtime):
    from string import Formatter
    from telecom_agent import i18n

    cap = capabilities()
    catalogs = [json.loads((Path(i18n.__file__).parent / "locales" / f"capabilities.{lang}.json").read_text(encoding="utf-8"))
                for lang in ("en", "fr", "zh")]
    assert catalogs[0].keys() == catalogs[1].keys() == catalogs[2].keys()
    for key in catalogs[0]:
        assert len({tuple(sorted(field for _, field, _, _ in Formatter().parse(c[key]) if field)) for c in catalogs}) == 1
    summaries = []
    for lang in ("en", "fr", "zh"):
        with i18n.language_context(lang):
            summary = cap.capability_summary()
            assert len(summary) < 5500
            assert "get_capability_details" in summary and "reminders" in summary
            assert "capabilities." not in summary
            summaries.append(summary)
    assert len(set(summaries)) == 3


@pytest.mark.parametrize("lang,expected", [("en", "Not installed"), ("fr", "Non installé"), ("zh", "未安装")])
def test_setup_can_render_localized_labels_states_and_next_actions(runtime, lang, expected):
    result = capabilities().capability_status(lang=lang)
    for name, state in result["capabilities"].items():
        assert state["label"] and state["description"]
        assert state["state_label"] and state["next_action"]
        assert not state["label"].startswith("capabilities.")
    assert result["capabilities"]["reminders"]["state"] == "background_missing"
    assert result["capabilities"]["reminders"]["state_label"] == expected


def test_scheduler_path_mismatch_error_is_known_not_ready(runtime):
    service = next(s for s in runtime.services if s["name"] == "remind-check")
    service.update(installed=True, enabled=True, path_matches=False, error_code="path_mismatch")
    result = capabilities().capability_status()
    state = result["capabilities"]["reminders"]
    assert state["background_ready"] is False
    assert state["state"] == "path_mismatch"
    assert state["error_code"] == "path_mismatch"


def test_instance_projection_does_not_forward_extra_metadata(runtime):
    runtime.instance.update(api_key="instance-secret", environ={"TOKEN": "nested-secret"},
                            pending_services=[{"arguments": ["--token", "task-secret"]}],
                            previous_project_root="private-path", takeover_pending=True)
    result = capabilities().capability_status()
    assert result["instance"]["id"] == "test-profile"
    assert "secret" not in json.dumps(result)
    assert "pending_services" not in result["instance"]


@pytest.mark.parametrize("scheme", ["https", "HTTPS"])
def test_instance_display_strings_strip_controls_and_credential_urls(runtime, scheme):
    runtime.instance["name"] = f"Test\x1b\n {scheme}://user:name-secret@provider.test/path-secret?key=query-secret"
    result = capabilities().capability_status()
    assert "\x1b" not in result["instance"]["name"]
    assert "\n" not in result["instance"]["name"]
    assert "secret" not in json.dumps(result)


def test_registry_profile_switch_does_not_reuse_old_configuration(runtime, monkeypatch, tmp_path):
    from telecom_agent import config, scheduler

    runtime.store.update({"telegram_token": "old-profile-secret", "telegram_allowed_ids": [7]})
    assert capabilities().capability_status()["capabilities"]["telegram"]["configured"] is True
    other = tmp_path / "independent"
    other.mkdir()
    runtime.instance.update(id="independent", data_dir=str(other))
    monkeypatch.setattr(runtime.paths, "DATA_DIR", other)
    monkeypatch.setattr(runtime.paths, "CONFIG_PATH", other / "config.json")
    monkeypatch.setattr(runtime.paths, "AGENT_CONFIG_PATH", other / "agent_config.json")
    monkeypatch.setattr(config.ConfigStore, "_instance", None)
    monkeypatch.setattr(scheduler, "daemon_status", lambda **kwargs: runtime.status)
    result = capabilities().capability_status()
    assert result["instance"]["id"] == "independent"
    assert result["capabilities"]["telegram"]["configured"] is False
    assert result["config_file_exists"] is False
    assert not list(other.iterdir())


def test_saved_extensions_are_not_validated_or_returned(runtime):
    runtime.store.update({"mcp_servers": {"demo": {
        "enabled": True, "command": "custom-provider", "args": ["--secret", "mcp-secret"],
        "url": "https://u:password@example.test/?token=query-secret", "headers": {"Authorization": "header-secret"},
    }}, "skills": {"enabled": ["example"]}})
    result = capabilities().capability_status()
    mcp = result["capabilities"]["mcp_client"]
    assert mcp["configured"] is True and mcp["verified"] is None
    assert mcp["registered_count"] == 1 and mcp["enabled_count"] == 1
    assert result["capabilities"]["skills"]["enabled_count"] == 1
    assert "secret" not in json.dumps(result)


def test_cold_api_import_and_status_do_not_initialize_runtime(tmp_path):
    cold_home = tmp_path / "not-created"
    code = """
import json, sys
from telecom_agent.capabilities import capability_catalog, capability_summary, capability_status
catalog = capability_catalog()
summary = capability_summary()
status = capability_status()
assert 'reminders' in catalog and 'get_capability_details' in summary
assert 'telecom_agent.paths' not in sys.modules
assert 'telecom_agent.config' not in sys.modules
assert status['complete'] is False
assert status['errors'][0]['error_code'] == 'runtime_not_initialized'
print('passive-cold-ok')
"""
    env = {**os.environ, "TELECOM_AGENT_HOME": str(cold_home), "TELECOM_AGENT_NO_MIGRATION": "1"}
    result = subprocess.run([sys.executable, "-c", code], env=env, text=True, capture_output=True, timeout=20)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "passive-cold-ok"
    assert not cold_home.exists()


def test_passive_checks_never_probe_or_write_runtime(runtime, monkeypatch):
    from telecom_agent.campus import status
    import requests

    def forbidden(*args, **kwargs):
        pytest.fail("Passive capability check attempted migration or network")

    monkeypatch.setattr(runtime.paths, "ensure_runtime_layout", forbidden)
    monkeypatch.setattr(status, "probe_school", forbidden)
    monkeypatch.setattr(requests.sessions.Session, "request", forbidden)
    before = {p.relative_to(runtime.paths.DATA_DIR): p.read_bytes()
              for p in runtime.paths.DATA_DIR.rglob("*") if p.is_file()}
    result = capabilities().capability_status()
    after = {p.relative_to(runtime.paths.DATA_DIR): p.read_bytes()
             for p in runtime.paths.DATA_DIR.rglob("*") if p.is_file()}
    assert before == after
    assert result["check_mode"] == "passive"


@pytest.mark.parametrize("credentials,want", [
    ({"SCHOOL_TELECOM_PARIS_USERNAME": "sso-id", "SCHOOL_TELECOM_PARIS_PASSWORD": "sso-secret"}, False),
    ({"EMAIL_USERNAME": "first.last@telecom-paris.fr", "EMAIL_PASSWORD": "mail-secret"}, True),
    ({"SCHOOL_TELECOM_PARIS_USERNAME": "first.last@telecom-paris.fr", "SCHOOL_TELECOM_PARIS_PASSWORD": "mail-secret"}, True),
    ({"EMAIL_USERNAME": "not-a-mailbox", "EMAIL_PASSWORD": "mail-secret"}, False),
])
def test_email_requires_a_real_mailbox_not_an_inferred_sso_address(runtime, monkeypatch, credentials, want):
    for key, value in credentials.items():
        monkeypatch.setenv(key, value)
    result = capabilities().capability_status()
    assert result["capabilities"]["email"]["configured"] is want
    assert result["capabilities"]["email"]["verified"] is None
    assert "secret" not in json.dumps(result)


def test_parse_status_tracks_actual_routes_without_loading_models(runtime, monkeypatch):
    from telecom_agent.parsing import router

    monkeypatch.setattr(router, "_has_module", lambda name: name in {"paddleocr", "docling", "mineru"})
    result = capabilities().capability_status()
    ocr = result["capabilities"]["ocr"]
    assert ocr["backends"]["paddleocr"]["configured"] is True
    assert ocr["backends"]["pdf_ocr"]["configured"] is False
    assert ocr["backends"]["paddleocr"]["verified"] is None
    assert result["capabilities"]["asr"]["backends"]["whisper"]["configured"] is False
    parsing = result["capabilities"]["parsing"]
    assert parsing["backends"]["docling"]["support"] == "disconnected"
    assert parsing["backends"]["mineru"]["support"] == "disconnected"
    assert parsing["backends"]["video"]["support"] == "metadata_only"


@pytest.mark.parametrize("field,value", [("name", {"token": "nested-secret"}), ("web_port", "https://secret@invalid")])
def test_malformed_instance_fields_are_unknown_not_forwarded(runtime, field, value):
    runtime.instance[field] = value
    result = capabilities().capability_status()
    assert result["instance"]["state"] == "unknown"
    assert "secret" not in json.dumps(result)


@pytest.mark.parametrize("payload", [
    [{"name": {"secret": "bad"}}],
    [{"name": "remind-check", "error_code": ["secret"]}],
    [{"name": "remind-check", "installed": True, "enabled": True, "path_matches": None}],
])
def test_incomplete_or_malformed_scheduler_fields_have_error_metadata(runtime, payload):
    runtime.status["services"] = payload
    result = capabilities().capability_status()
    assert result["complete"] is False
    assert result["capabilities"]["reminders"]["background_ready"] is None
    assert result["capabilities"]["reminders"]["background"]["error_code"]
    assert "secret" not in json.dumps(result)


def test_incomplete_task_snapshot_preserves_permission_error(runtime):
    runtime.status.update(complete=False, services=[], errors=[{"error_code": "permission_denied", "details": "provider-secret"}])
    result = capabilities().capability_status()
    assert result["capabilities"]["reminders"]["background"]["error_code"] == "permission_denied"
    assert "provider-secret" not in json.dumps(result)


def test_invalid_llm_config_has_error_metadata_not_configured_true(runtime):
    runtime.paths.atomic_write_json(runtime.paths.AGENT_CONFIG_PATH, {"model": {"nested": "secret"}, "api_key": "key"})
    result = capabilities().capability_status()
    assert result["agent"]["configured"] is None
    assert result["agent"]["error_code"] == "invalid_data"


def test_explicit_custom_provider_does_not_fall_back_to_ambient_credentials(runtime, monkeypatch):
    runtime.paths.atomic_write_json(runtime.paths.AGENT_CONFIG_PATH, {"provider": "CUSTOM", "model": "selected", "api_key": ""})
    monkeypatch.setenv("OPENAI_API_KEY", "ambient-secret")
    monkeypatch.setenv("OPENAI_MODEL", "ambient-model")
    result = capabilities().capability_status()
    assert result["agent"]["configured"] is False
    assert result["agent"]["model"] != "ambient-model"
    assert "ambient-secret" not in json.dumps(result)


def test_tool_error_boundary_does_not_return_raw_status_failure(runtime, monkeypatch):
    from telecom_agent.agent import tools

    def failed(**kwargs):
        raise RuntimeError("provider-password-secret")

    monkeypatch.setattr(capabilities(), "capability_status", failed)
    result = json.loads(tools.run_tool("check_setup", {}))
    assert result["error_code"] == "check_failed"
    assert "provider-password-secret" not in json.dumps(result)
