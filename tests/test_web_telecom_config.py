"""The local web configuration API exposes only supported Telecom fields."""
from __future__ import annotations

from pathlib import Path

import json
import pytest

from telecom_agent import paths
from telecom_agent.config import ConfigStore
from telecom_agent.web import server


def test_provider_presets_have_no_sjtu_backend():
    assert set(server.PRESETS) == {"deepseek", "openai", "anthropic", "custom"}


def test_status_uses_campus_and_email_keys(monkeypatch):
    monkeypatch.setattr(server, "_read_env", lambda: {
        "SCHOOL_TELECOM_PARIS_USERNAME": "student-26",
        "SCHOOL_TELECOM_PARIS_PASSWORD": "school-secret",
        "EMAIL_USERNAME": "student@telecom-paris.fr",
        "EMAIL_PASSWORD": "mail-secret",
        "DEEPSEEK_API_KEY": "llm-key",
    })
    monkeypatch.setattr(server, "_read_config", lambda: {
        "telegram_token": "tg", "wechat_bot_token": "wx"
    })
    monkeypatch.setattr(server, "_read_agent_config", lambda: {})

    status = server._get_status()

    assert status["campus"] is True
    assert status["email"] is True
    assert status["api"] is True
    for stale in ("canvas", "jaccount", "aihaoke", "phycai", "mooc", "zhiyuan"):
        assert stale not in status


def test_config_values_return_telecom_credentials(monkeypatch):
    monkeypatch.setattr(server, "_read_env", lambda: {
        "SCHOOL_TELECOM_PARIS_USERNAME": "student-26",
        "SCHOOL_TELECOM_PARIS_PASSWORD": "school-secret",
        "EMAIL_USERNAME": "student@telecom-paris.fr",
        "EMAIL_PASSWORD": "mail-secret",
    })
    monkeypatch.setattr(server, "_read_config", lambda: {})
    monkeypatch.setattr(server, "_read_agent_config", lambda: {})

    values = server._get_config_values()

    assert values["school_username"] == "student-26"
    assert values["school_password_set"] is True
    assert values["email_username"] == "student@telecom-paris.fr"
    assert values["email_password_set"] is True
    for stale in ("jaccount_username", "canvas_token_set", "mooc_username"):
        assert stale not in values


def test_save_credentials_writes_only_telecom_env_keys(monkeypatch):
    env_updates = []
    config_updates = []
    monkeypatch.setattr(server, "_write_env", lambda updates: env_updates.append(updates))
    monkeypatch.setattr(server, "_write_config", lambda updates: config_updates.append(updates))
    handler = object.__new__(server._Handler)

    handler._save_credentials({
        "school_username": "student-26",
        "school_password": "school-secret",
        "email_username": "student@telecom-paris.fr",
        "email_password": "mail-secret",
        "jaccount_username": "must-be-ignored",
        "canvas_token": "must-be-ignored",
        "mooc_username": "must-be-ignored",
    })

    assert env_updates == [{
        "SCHOOL_TELECOM_PARIS_USERNAME": "student-26",
        "SCHOOL_TELECOM_PARIS_PASSWORD": "school-secret",
        "EMAIL_USERNAME": "student@telecom-paris.fr",
        "EMAIL_PASSWORD": "mail-secret",
    }]
    assert config_updates == []


def test_web_page_contains_no_reachable_sjtu_product_surface():
    html = (Path(server.__file__).parent / "static" / "index.html").read_text(encoding="utf-8")

    for stale in (
        "SJTU Agent",
        "sjtu-agent",
        "jAccount",
        "中国大学MOOC",
        "Canvas Token",
        "致远一号",
        "zhiyuan",
        "browse_mysjtu",
    ):
        assert stale not in html
    assert "Telecom Agent" in html
    assert 'id="school-username"' in html


@pytest.fixture
def isolated_web_config(tmp_path, monkeypatch):
    monkeypatch.setattr(ConfigStore, "_instance", None)
    monkeypatch.setattr(paths, "CONFIG_PATH", tmp_path / "config.json")
    monkeypatch.setattr(paths, "ENV_PATH", tmp_path / "unused.env")
    monkeypatch.setattr(server, "CONFIG_PATH", paths.CONFIG_PATH)
    monkeypatch.setattr(server, "AGENT_CONFIG_PATH", tmp_path / "agent_config.json")
    monkeypatch.setattr(server, "_read_env", lambda: {})
    monkeypatch.setattr(server, "_write_env", lambda updates: None)
    return tmp_path


@pytest.mark.parametrize("provider,env,base_url,model,api_type", [
    ("deepseek", {"DEEPSEEK_API_KEY": "test-deepseek"},
     "https://api.deepseek.com", "deepseek-chat", "openai"),
    ("openai", {"OPENAI_API_KEY": "test-openai"},
     "https://api.openai.com/v1", "gpt-4o-mini", "openai"),
    ("anthropic", {"ANTHROPIC_API_KEY": "test-anthropic"},
     "https://api.anthropic.com", "claude-sonnet-4-5", "anthropic"),
    ("deepseek", {"DEEPSEEK_API_KEY": "test-deepseek",
                  "DEEPSEEK_BASE_URL": "https://llm.example.test/v1",
                  "DEEPSEEK_MODEL": "private-model"},
     "https://llm.example.test/v1", "private-model", "openai"),
])
def test_environment_config_matches_display_and_client(
    isolated_web_config, monkeypatch, provider, env, base_url, model, api_type
):
    monkeypatch.setattr(server, "_read_env", lambda: env)
    values = server._get_config_values()
    client, actual_model, actual_type = server._get_chat_client()
    try:
        assert values["provider"] == provider
        assert values["base_url"] == base_url
        assert values["model"] == model == actual_model
        assert str(client.base_url).rstrip("/") == base_url
        assert client.api_key == env[f"{provider.upper()}_API_KEY"]
        assert actual_type == api_type
    finally:
        client.close()


def test_saved_custom_config_wins_over_environment(isolated_web_config, monkeypatch):
    paths.atomic_write_json(server.AGENT_CONFIG_PATH, {
        "provider": "custom", "api_key": "test-custom", "model": "private-model",
        "base_url": "https://custom.example.test/v1",
    })
    monkeypatch.setattr(server, "_read_env", lambda: {"DEEPSEEK_API_KEY": "test-other"})
    client, model, api_type = server._get_chat_client()
    try:
        assert client.api_key == "test-custom"
        assert str(client.base_url).rstrip("/") == "https://custom.example.test/v1"
        assert model == "private-model"
        assert api_type == "openai"
    finally:
        client.close()


@pytest.mark.parametrize("base_url", [
    "https://custom.example.test/v1", "https://api.openai.com/v1",
])
def test_incomplete_custom_config_does_not_claim_ready(isolated_web_config, monkeypatch, base_url):
    paths.atomic_write_json(server.AGENT_CONFIG_PATH, {
        "provider": "custom", "model": "private-model",
        "base_url": base_url,
    })
    monkeypatch.setattr(server, "_read_env", lambda: {"OPENAI_API_KEY": "test-unrelated"})
    assert server._get_config_values()["api_key_set"] is False
    assert server._get_status()["api"] is False


@pytest.mark.parametrize("provider,base_url,model,api_type", [
    ("deepseek", "https://api.deepseek.com", "deepseek-chat", "openai"),
    ("openai", "https://api.openai.com/v1", "gpt-4o-mini", "openai"),
    ("anthropic", "https://api.anthropic.com/", "claude-sonnet-4-5", "anthropic"),
])
def test_legacy_official_endpoint_uses_matching_environment_key(
    isolated_web_config, monkeypatch, provider, base_url, model, api_type
):
    paths.atomic_write_json(server.AGENT_CONFIG_PATH, {"base_url": base_url, "model": model})
    monkeypatch.setattr(server, "_read_env", lambda: {
        "DEEPSEEK_API_KEY": "test-deepseek",
        "OPENAI_API_KEY": "test-openai",
        "ANTHROPIC_API_KEY": "test-anthropic",
    })
    client, actual_model, actual_type = server._get_chat_client()
    try:
        assert client.api_key == f"test-{provider}"
        assert str(client.base_url).rstrip("/") == base_url.rstrip("/")
        assert actual_model == model
        assert actual_type == api_type
        assert server._get_config_values()["provider"] == provider
    finally:
        client.close()


@pytest.mark.parametrize("provider,env,expected_key,base_url,model", [
    ("deepseek", {"DEEPSEEK_API_KEY": "test-new"}, "test-new",
     "https://api.deepseek.com", "deepseek-chat"),
    ("anthropic", {"ANTHROPIC_API_KEY": "test-new"}, "test-new",
     "https://api.anthropic.com", "claude-sonnet-4-5"),
    ("custom", {"OPENAI_API_KEY": "test-unrelated"}, "", "", ""),
])
def test_provider_switch_drops_previous_settings(
    isolated_web_config, monkeypatch, provider, env, expected_key, base_url, model
):
    paths.atomic_write_json(server.AGENT_CONFIG_PATH, {
        "provider": "openai", "api_key": "test-old", "model": "old-model",
        "base_url": "https://old.example.test/v1", "max_tokens": 1234,
    })
    monkeypatch.setattr(server, "_read_env", lambda: env)
    handler = object.__new__(server._Handler)
    handler._save_api({"provider": provider, "api_key": "", "base_url": "", "model": ""})
    saved = server._read_agent_config()
    assert saved["provider"] == provider
    assert saved["api_key"] == expected_key
    assert saved["base_url"] == base_url
    assert saved["model"] == model
    assert saved["max_tokens"] == 1234


def test_same_provider_blank_key_keeps_saved_key(isolated_web_config):
    original = {
        "provider": "custom", "api_key": "test-saved", "model": "private-model",
        "base_url": "https://custom.example.test/v1",
    }
    paths.atomic_write_json(server.AGENT_CONFIG_PATH, original)
    object.__new__(server._Handler)._save_api({"provider": "custom", "api_key": ""})
    assert server._read_agent_config() == original


def test_web_write_preserves_external_updates_and_refreshes_cache(isolated_web_config):
    paths.atomic_write_json(paths.CONFIG_PATH, {"language": "en", "telegram_enabled": True})
    store = ConfigStore()
    assert store.language == "en"
    paths.atomic_write_json(paths.CONFIG_PATH, {"language": "fr", "telegram_enabled": True})
    # Avoid filesystem timestamp granularity affecting reload detection.
    import os
    os.utime(paths.CONFIG_PATH, (store._mtime + 2, store._mtime + 2))
    server._write_config({"telegram_enabled": False})
    assert store.language == "fr"
    assert store.telegram_enabled is False
    assert server._read_config() == {"language": "fr", "telegram_enabled": False}


@pytest.mark.parametrize("writer,path_name", [
    (server._write_config, "CONFIG_PATH"),
    (server._write_agent_config, "AGENT_CONFIG_PATH"),
])
def test_web_failed_serialization_preserves_file(isolated_web_config, writer, path_name):
    path = getattr(server, path_name)
    paths.atomic_write_json(path, {"language": "fr"})
    with pytest.raises(TypeError):
        writer({"invalid": object()})
    assert json.loads(path.read_text(encoding="utf-8")) == {"language": "fr"}
