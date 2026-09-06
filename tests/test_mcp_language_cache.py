import asyncio
import json
import sys
import threading
from contextlib import asynccontextmanager
from contextvars import ContextVar
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from telecom_agent import i18n
from telecom_agent.extensions import mcp_client


_REAL_OPEN_SESSION = mcp_client._open_session


@pytest.fixture(autouse=True)
def isolated_mcp(monkeypatch, tmp_path):
    monkeypatch.setattr(mcp_client, "CONFIG_PATH", tmp_path / "config.json")
    monkeypatch.setattr(mcp_client, "_TOOLS_CACHE", {"ts": 0.0, "tools": [], "map": {}})
    monkeypatch.setattr(i18n, "_current", "en")
    monkeypatch.setattr(mcp_client, "_enabled_servers", lambda: {"demo": {"enabled": True}})
    monkeypatch.setattr(
        mcp_client, "_open_session", Mock(side_effect=AssertionError("Unexpected MCP session")),
    )


@pytest.fixture
def stub_mcp(monkeypatch):
    forbidden_io = Mock(side_effect=AssertionError("MCP transport must not run"))
    monkeypatch.setitem(sys.modules, "mcp", SimpleNamespace(
        ClientSession=forbidden_io, StdioServerParameters=forbidden_io,
    ))
    monkeypatch.setitem(sys.modules, "mcp.client.stdio", SimpleNamespace(stdio_client=forbidden_io))
    monkeypatch.setitem(sys.modules, "mcp.client.sse", SimpleNamespace(sse_client=forbidden_io))
    monkeypatch.setitem(sys.modules, "mcp.client.streamable_http", SimpleNamespace(
        streamablehttp_client=forbidden_io,
    ))
    yield
    forbidden_io.assert_not_called()


@pytest.mark.parametrize("language", ["fr", "zh"])
@pytest.mark.parametrize("server_cfg,key,params", [
    ({"transport": "stdio"}, "runtime.mcp_required", {"transport": "stdio", "field": "command"}),
    ({"transport": "sse"}, "runtime.mcp_required", {"transport": "sse", "field": "url"}),
    ({"transport": "http"}, "runtime.mcp_required", {"transport": "streamable_http", "field": "url"}),
    ({"transport": "streamable_http"}, "runtime.mcp_required", {"transport": "streamable_http", "field": "url"}),
    ({"transport": "vendor-wire"}, "runtime.mcp_transport", {"transport": "vendor-wire"}),
    ({"missing_dependency": True}, "runtime.mcp_dependency", {}),
])
def test_cached_own_failure_uses_current_language_without_rediscovery(
    language, server_cfg, key, params, monkeypatch, stub_mcp,
):
    if server_cfg.get("missing_dependency"):
        monkeypatch.setitem(sys.modules, "mcp", None)
    monkeypatch.setattr(mcp_client, "_enabled_servers", lambda: {"demo": server_cfg})
    session_mock = Mock(wraps=_REAL_OPEN_SESSION)
    monkeypatch.setattr(mcp_client, "_open_session", session_mock)

    tools = mcp_client.list_openai_tools(force_refresh=True)
    name = tools[0]["function"]["name"]
    assert json.loads(mcp_client.call_tool(name)) == {
        "error": i18n.t(key, lang="en", **params), "server": "demo",
    }

    for selected in (language, "en", language):
        i18n.set_language(selected)
        assert mcp_client.list_openai_tools() == tools
        assert json.loads(mcp_client.call_tool(name)) == {
            "error": i18n.t(key, lang=selected, **params), "server": "demo",
        }
    assert session_mock.call_count == 1


@pytest.mark.parametrize("detail", [
    "Original API detail\nHTTP 503: upstream unavailable",
    "Unsupported MCP transport: vendor-wire",
    "MCP client dependency is not installed. Run `pip install -e .`.",
])
def test_cached_external_failure_preserves_original_details(detail, monkeypatch):
    @asynccontextmanager
    async def unavailable(_server_cfg):
        raise RuntimeError(detail)
        yield

    session_mock = Mock(side_effect=unavailable)
    monkeypatch.setattr(mcp_client, "_open_session", session_mock)
    name = mcp_client.list_openai_tools(force_refresh=True)[0]["function"]["name"]
    for language in ("en", "fr", "zh"):
        i18n.set_language(language)
        assert json.loads(mcp_client.call_tool(name)) == {"error": detail, "server": "demo"}
    assert session_mock.call_count == 1


@pytest.mark.parametrize("running_loop", [False, True])
def test_async_runner_preserves_context_in_factory_and_coroutine(running_loop):
    request_language = ContextVar("test_mcp_request_language", default="en")
    caller_thread = threading.get_ident()

    async def read_context(factory_language):
        await asyncio.sleep(0)
        language = request_language.get()
        request_language.set("zh")
        return factory_language, language, threading.get_ident()

    def invoke():
        return mcp_client._run_async(lambda: read_context(request_language.get()))

    async def in_loop():
        return invoke()

    token = request_language.set("fr")
    try:
        factory_language, language, worker_thread = asyncio.run(in_loop()) if running_loop else invoke()
        assert (factory_language, language) == ("fr", "fr")
        assert (worker_thread != caller_thread) is running_loop
        assert request_language.get() == "fr"
    finally:
        request_language.reset(token)


def test_async_runner_propagates_worker_failure_with_request_context():
    request_language = ContextVar("test_mcp_failure_language", default="en")

    async def fail():
        raise ValueError(f"Original failure: {request_language.get()}")

    async def in_loop():
        token = request_language.set("fr")
        try:
            with pytest.raises(ValueError, match="^Original failure: fr$"):
                mcp_client._run_async(fail)
        finally:
            request_language.reset(token)

    asyncio.run(in_loop())


@pytest.mark.parametrize("language", ["fr", "zh"])
def test_call_tool_uses_request_language_inside_existing_event_loop(language, monkeypatch):
    monkeypatch.setattr(mcp_client, "_enabled_servers", lambda: {})

    async def in_loop():
        with i18n.language_context(language):
            return json.loads(mcp_client.call_tool("mcp__demo__unknown"))

    assert asyncio.run(in_loop()) == {
        "error": i18n.t("runtime.mcp_unknown", lang=language, name="mcp__demo__unknown"),
    }
    assert i18n.get_language() == "en"


@pytest.mark.parametrize("language", ["fr", "zh"])
def test_cached_failure_uses_request_language_inside_existing_event_loop(
    language, monkeypatch, stub_mcp,
):
    session_mock = Mock(wraps=_REAL_OPEN_SESSION)
    monkeypatch.setattr(mcp_client, "_open_session", session_mock)
    tools = mcp_client.list_openai_tools(force_refresh=True)
    name = tools[0]["function"]["name"]

    async def in_loop():
        with i18n.language_context(language):
            return json.loads(mcp_client.call_tool(name))

    assert asyncio.run(in_loop()) == {
        "error": i18n.t("runtime.mcp_required", lang=language, transport="stdio", field="command"),
        "server": "demo",
    }
    assert session_mock.call_count == 1
    assert i18n.get_language() == "en"
