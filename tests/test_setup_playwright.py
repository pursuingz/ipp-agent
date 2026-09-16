"""Browser-path probes use the bundled driver, never a browser or campus login."""
from __future__ import annotations

import asyncio
import gc
import json
import os
import subprocess
import sys
import tempfile
import warnings
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace


def _isolated_probe(monkeypatch):
    root = Path(__file__).resolve().parents[1]
    runtime = Path(tempfile.mkdtemp(prefix=".test_runtime_playwright_unit_", dir=root))
    for key in list(os.environ):
        if key.startswith(("TELECOM_", "OPENAI_", "DEEPSEEK_", "EMAIL_",
                           "SCHOOL_", "TELEGRAM_", "WECHAT_", "CANVAS_")):
            monkeypatch.delenv(key)
    monkeypatch.setenv("TELECOM_AGENT_HOME", str(runtime / "data"))
    monkeypatch.setenv("TELECOM_AGENT_LEGACY_SJTU_HOME", str(runtime / "legacy"))
    monkeypatch.setenv("TELECOM_AGENT_REGISTRY", str(runtime / "registry.json"))
    monkeypatch.setenv("TELECOM_AGENT_NO_MIGRATION", "1")
    from telecom_agent import i18n, instances

    monkeypatch.setattr(instances, "runtime_instance", lambda project_root=None: None)
    monkeypatch.setattr(i18n, "_current", "en")
    from telecom_agent.setup_wizard import _check_playwright_chromium

    return _check_playwright_chromium


def test_chromium_probe_exits_cleanly():
    root = Path(__file__).resolve().parents[1]
    runtime = Path(tempfile.mkdtemp(prefix=".test_runtime_playwright_", dir=root))
    env = {key: value for key, value in os.environ.items()
           if not key.startswith(("TELECOM_", "OPENAI_", "DEEPSEEK_", "EMAIL_",
                                  "SCHOOL_", "TELEGRAM_", "WECHAT_", "CANVAS_"))}
    env.update(TELECOM_AGENT_HOME=str(runtime / "data"),
               TELECOM_AGENT_LEGACY_SJTU_HOME=str(runtime / "legacy"),
               TELECOM_AGENT_REGISTRY=str(runtime / "registry.json"),
               TELECOM_AGENT_NO_MIGRATION="1")
    script = """
import gc
import json
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from telecom_agent.setup_wizard import _check_playwright_chromium
results = []
for _ in range(3):
    result = _check_playwright_chromium()
    assert result['path'], result
    assert result['ok'] == Path(result['path']).exists(), result
    results.append(result['ok'])
    gc.collect()
print(json.dumps(results))
"""
    result = subprocess.run([sys.executable, "-I", "-B", "-c", script, str(root)],
                            cwd=runtime, env=env, stdin=subprocess.DEVNULL,
                            capture_output=True, text=True, encoding="utf-8", timeout=60,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    assert result.returncode == 0, result.stderr
    assert len(json.loads(result.stdout)) == 3
    assert "Task was destroyed" not in result.stderr, result.stderr
    assert "exception was never retrieved" not in result.stderr, result.stderr
    assert "TargetClosedError" not in result.stderr, result.stderr


def test_chromium_probe_reports_presence_after_closing(monkeypatch, tmp_path):
    _check_playwright_chromium = _isolated_probe(monkeypatch)

    executable = tmp_path / "chromium.exe"
    events = []

    @asynccontextmanager
    async def driver():
        await asyncio.sleep(0)
        events.append("initialized")
        try:
            yield SimpleNamespace(chromium=SimpleNamespace(executable_path=str(executable)))
        finally:
            await asyncio.sleep(0)
            events.append("closed")

    monkeypatch.setattr("playwright.async_api.async_playwright", driver)
    for exists in (False, True):
        if exists:
            executable.touch()
        events.clear()
        assert _check_playwright_chromium() == {
            "ok": exists, "detail": str(executable), "path": str(executable)}
        assert events == ["initialized", "closed"]


def test_chromium_probe_reports_initialization_failure(monkeypatch):
    _check_playwright_chromium = _isolated_probe(monkeypatch)
    from telecom_agent import i18n

    @asynccontextmanager
    async def driver():
        raise RuntimeError("driver startup failed")
        yield

    monkeypatch.setattr("playwright.async_api.async_playwright", driver)
    for language in ("en", "fr", "zh"):
        with i18n.language_context(language):
            result = _check_playwright_chromium()
            assert result == {"ok": False, "path": None,
                              "detail": i18n.t("setup.playwright.check_failed", error="driver startup failed")}


def test_chromium_probe_closes_after_property_failure(monkeypatch):
    _check_playwright_chromium = _isolated_probe(monkeypatch)

    events = []

    class BrowserType:
        @property
        def executable_path(self):
            raise RuntimeError("browser path unavailable")

    @asynccontextmanager
    async def driver():
        try:
            yield SimpleNamespace(chromium=BrowserType())
        finally:
            await asyncio.sleep(0)
            events.append("closed")

    monkeypatch.setattr("playwright.async_api.async_playwright", driver)
    result = _check_playwright_chromium()
    assert result["ok"] is False and result["path"] is None
    assert "browser path unavailable" in result["detail"]
    assert events == ["closed"]


def test_chromium_probe_reports_missing_dependency(monkeypatch):
    _check_playwright_chromium = _isolated_probe(monkeypatch)

    monkeypatch.setitem(sys.modules, "playwright.async_api", None)
    result = _check_playwright_chromium()
    assert result["ok"] is False and result["path"] is None
    assert "playwright.async_api" in result["detail"]


def test_chromium_probe_in_running_loop_does_not_leak_coroutine(monkeypatch):
    _check_playwright_chromium = _isolated_probe(monkeypatch)

    async def call_probe():
        return _check_playwright_chromium()

    with warnings.catch_warnings(record=True) as captured:
        warnings.simplefilter("always")
        result = asyncio.run(call_probe())
        gc.collect()
    assert result["ok"] is False and result["path"] is None
    assert "running event loop" in result["detail"]
    assert not any("was never awaited" in str(item.message) for item in captured)


if __name__ == "__main__":
    test_chromium_probe_exits_cleanly()
