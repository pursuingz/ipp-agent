"""Web localization uses shared catalogs and isolated language preferences."""
from __future__ import annotations

import json
import io
import re
import sys
import shutil
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from pathlib import Path
from string import Formatter
from types import SimpleNamespace

import pytest

from telecom_agent import i18n, paths
from telecom_agent.config import ConfigStore
from telecom_agent.web import server


@pytest.fixture
def web_locale(tmp_path, monkeypatch):
    monkeypatch.setattr(ConfigStore, "_instance", None)
    monkeypatch.setattr(paths, "CONFIG_PATH", tmp_path / "config.json")
    monkeypatch.setattr(paths, "ENV_PATH", tmp_path / "unused.env")
    monkeypatch.setattr(server, "CONFIG_PATH", paths.CONFIG_PATH)
    monkeypatch.setattr(server, "AGENT_CONFIG_PATH", tmp_path / "agent_config.json")
    monkeypatch.setattr(server, "_read_env", lambda: {})
    monkeypatch.setattr(server, "_write_env", lambda _: pytest.fail("No credential writes"))
    monkeypatch.setattr(i18n, "_current", None)
    monkeypatch.setattr(i18n, "_catalogs", {})
    paths.atomic_write_json(paths.CONFIG_PATH, {
        "language": "en", "language_selected": True,
        "schools": {"telecom_paris": {"enabled": True}},
        "telegram_enabled": False, "extra": {"keep": 17},
    })
    return tmp_path


def handler(path="/api/i18n", language=None):
    obj = object.__new__(server._Handler)
    obj.path = path
    obj.headers = {"X-Telecom-Language": language} if language else {}
    replies = []
    obj._send_json = lambda data, status=200: replies.append((status, data))
    obj.send_response = lambda status: replies.append((status, {}))
    obj.end_headers = lambda: None
    return obj, replies


@pytest.mark.parametrize("lang,title", [
    ("en", "Settings"), ("fr", "Paramètres"), ("zh", "配置中心"),
])
def test_locale_api_uses_shared_explicit_catalog(web_locale, lang, title):
    i18n.set_language("zh")
    obj, replies = handler(f"/api/i18n?lang={lang}")
    obj.do_GET()
    status, data = replies.pop()
    assert status == 200
    assert data["language"] == lang
    assert data["catalog"]["web.settings.title"] == title
    assert data["catalog"] == i18n.get_catalog(lang)
    assert i18n.get_language() == "zh"


def test_locale_api_reads_updated_preference(web_locale):
    ConfigStore().update({"language": "fr"})
    obj, replies = handler()
    obj.do_GET()
    assert replies[-1][1]["language"] == "fr"
    assert server._get_config_values()["language"] == "fr"


@pytest.mark.parametrize("lang", ["en", "fr", "zh"])
def test_language_save_preserves_other_settings(web_locale, monkeypatch, lang):
    calls = []
    real_save = i18n.save_language
    monkeypatch.setattr(server, "save_language", lambda value: (calls.append(value), real_save(value)))
    obj, replies = handler()
    obj._handle_save({"section": "language", "language": lang})
    assert replies[-1][0] == 200
    assert replies[-1][1]["ok"] is True
    assert replies[-1][1]["catalog"] == i18n.get_catalog(lang)
    assert calls == [lang]
    saved = json.loads(paths.CONFIG_PATH.read_text(encoding="utf-8"))
    assert saved == {
        "language": lang, "language_selected": True,
        "schools": {"telecom_paris": {"enabled": True}},
        "telegram_enabled": False, "extra": {"keep": 17},
    }


@pytest.mark.parametrize("value", ["de", "", None, [], "FR"])
def test_invalid_language_rejected_without_writes(web_locale, value):
    before = paths.CONFIG_PATH.read_bytes()
    obj, replies = handler(language="fr")
    obj._handle_save({"section": "language", "language": value})
    assert replies[-1][0] == 400
    assert replies[-1][1]["error_key"] == "web.error.invalid_language"
    assert replies[-1][1]["error"] == i18n.t("web.error.invalid_language", lang="fr")
    assert paths.CONFIG_PATH.read_bytes() == before


def test_invalid_locale_query_is_rejected(web_locale):
    obj, replies = handler("/api/i18n?lang=de")
    obj.do_GET()
    assert replies[-1][0] == 400


def test_html_bootstraps_shared_catalog_without_script_injection(web_locale, monkeypatch):
    monkeypatch.setattr(server, "get_catalog", lambda lang: {"web.test": "</script>"})
    obj, _ = handler(language="fr")
    obj.send_header = lambda *args: None
    obj.wfile = io.BytesIO()
    obj._send_file(server.STATIC_DIR / "index.html")
    html = obj.wfile.getvalue().decode("utf-8")
    assert '<script id="web-locale" type="application/json">' in html
    assert '\\u003c/script>' in html
    assert '"language": "fr"' in html
    assert "<!--WEB_LOCALE_BOOTSTRAP-->" not in html


def test_failed_language_write_reports_localized_failure(web_locale, monkeypatch):
    def fail(_):
        raise OSError("private diagnostic details")
    monkeypatch.setattr(server, "save_language", fail)
    obj, replies = handler(language="fr")
    obj._handle_save({"section": "language", "language": "zh"})
    status, data = replies[-1]
    assert status == 500
    assert data["ok"] is False
    assert data["error"] == i18n.t("web.error.save_failed", lang="fr")
    assert "private" not in json.dumps(data)
    assert ConfigStore().language == "en"


@pytest.mark.parametrize("lang", ["en", "fr", "zh"])
def test_empty_chat_and_api_validation_are_localized(web_locale, lang):
    obj, replies = handler("/api/chat", language=lang)
    obj._read_body = lambda: {"message": "  "}
    obj.do_POST()
    assert replies[-1][0] == 400
    assert replies[-1][1]["error"] == i18n.t("web.error.empty_message", lang=lang)
    result = server._test_api("", "", "", lang=lang)
    assert result["error"] == i18n.t("web.error.api_key_empty", lang=lang)


@pytest.mark.parametrize("restored", [False, True])
def test_chat_refreshes_shared_prompt_and_preserves_content(web_locale, monkeypatch, restored):
    seen = []
    fake_agent = SimpleNamespace(
        SYSTEM_PROMPT="legacy prompt",
        build_date_context=lambda: "date context",
        build_system_prompt=lambda *parts, lang=None: seen.append((parts, lang)) or "shared French preference",
    )
    monkeypatch.setitem(sys.modules, "agent", fake_agent)
    previous = [{"role": "system", "content": "stale"},
                {"role": "assistant", "content": "original 中文 course"}] if restored else []
    monkeypatch.setattr(server, "_chat_history", previous)
    monkeypatch.setattr(server, "_get_chat_client", lambda: (object(), "model", "openai"))
    monkeypatch.setattr(server, "_stream_chat_openai", lambda *args: iter(()))
    ConfigStore().update({"language": "fr"})
    list(server._stream_chat("Bonjour"))
    assert seen == [(("date context",), "fr")]
    assert server._chat_history[0] == {"role": "system", "content": "shared French preference"}
    if restored:
        assert server._chat_history[1]["content"] == "original 中文 course"
    assert server._chat_history[-1] == {"role": "user", "content": "Bonjour"}


def test_chat_explicit_locale_wins_without_global_mutation(web_locale, monkeypatch):
    from telecom_agent.agent import prompts
    monkeypatch.setitem(sys.modules, "agent", SimpleNamespace(
        build_system_prompt=prompts.build_system_prompt,
        build_date_context=lambda: "",
    ))
    monkeypatch.setattr(server, "_chat_history", [])
    monkeypatch.setattr(server, "_get_chat_client", lambda: (object(), "model", "openai"))
    monkeypatch.setattr(server, "_stream_chat_openai", lambda *args: iter(()))
    i18n.set_language("zh")
    list(server._stream_chat("English message", lang="fr"))
    assert "French" in server._chat_history[0]["content"]
    assert i18n.get_language() == "zh"


@pytest.mark.parametrize("lang", ["en", "fr", "zh"])
def test_sse_client_failure_is_localized(web_locale, monkeypatch, lang):
    monkeypatch.setitem(sys.modules, "agent", SimpleNamespace(
        build_system_prompt=lambda *args, **kwargs: "prompt",
        build_date_context=lambda: "",
    ))
    monkeypatch.setattr(server, "_chat_history", [])
    def fail():
        raise ValueError("private details")
    monkeypatch.setattr(server, "_get_chat_client", fail)
    events = list(server._stream_chat("hello", lang=lang))
    data = json.loads(events[0].removeprefix("data: "))
    assert data["error"] == i18n.t("web.error.client_config", lang=lang)
    assert "private" not in "".join(events)
    assert events[-1] == "data: [DONE]\n\n"
    assert not any(m["role"] == "user" for m in server._chat_history)


@pytest.mark.parametrize("lang", ["en", "fr", "zh"])
@pytest.mark.parametrize("exception,key", [
    ("401 Unauthorized", "web.error.api_unauthorized"),
    ("request timeout", "web.error.api_timeout"),
    ("Connection error", "web.error.api_connection"),
    ("model not found", "web.error.api_model_missing"),
    ("bad choices", "web.error.api_format"),
    ("private diagnostic", "web.error.api_failed"),
])
def test_provider_failures_have_localized_summaries(web_locale, monkeypatch, lang, exception, key):
    def fail(**kwargs):
        raise RuntimeError(exception)
    monkeypatch.setitem(sys.modules, "openai", SimpleNamespace(OpenAI=fail))
    data = server._test_api("fake", "https://example.test", "original-model", lang=lang)
    assert data["error"] == i18n.t(key, lang=lang, model="original-model")
    assert data["error_key"] == key
    assert "private" not in json.dumps(data)


def test_page_javascript_locale_updates_only_fixed_copy():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js unavailable; browser QA still required")
    html = (server.STATIC_DIR / "index.html").read_text(encoding="utf-8")
    source = html.split("<script>\n", 1)[1].split("</script>", 1)[0]
    catalogs = {lang: i18n.get_catalog(lang) for lang in ("en", "fr", "zh")}
    program = r'''
const fs = require('node:fs');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const {source, catalogs} = JSON.parse(fs.readFileSync(0, 'utf8'));
new vm.Script(source);
const elements = new Map();
class Element {
  constructor() {
    this.dataset = {}; this.attributes = {}; this.value = ''; this.textContent = '';
    this.style = {}; this.children = []; this.classList = {toggle() {}, remove() {}, add() {}};
  }
  getAttribute(key) { return this.attributes[key]; }
  setAttribute(key, value) {
    this.attributes[key] = value;
    if (key.startsWith('data-')) this.dataset[key.slice(5).replace(/-([a-z])/g, (_, c) => c.toUpperCase())] = value;
  }
  addEventListener() {}
  appendChild(el) { this.children.push(el); }
  querySelector() { return null; }
}
const get = id => {
  if (!elements.has(id)) elements.set(id, new Element());
  return elements.get(id);
};
get('web-locale').textContent = JSON.stringify({language: 'en', catalog: catalogs.en});
const fixed = get('fixed'); fixed.setAttribute('data-i18n', 'web.settings.title');
const placeholder = get('placeholder'); placeholder.setAttribute('data-i18n-placeholder', 'web.api.key_placeholder');
placeholder.value = 'user original 中文';
const greeting = get('greeting'); greeting.setAttribute('data-i18n-html', 'web.chat.greeting');
const original = get('original'); original.textContent = 'course 中文 original';
const image = get('qr-image'); image.setAttribute('data-i18n-alt', 'web.qr.alt');
const context = {
  assert, catalogs, fixed, placeholder, greeting, original, image,
  document: {
    documentElement: {}, head: new Element(), getElementById: get,
    querySelectorAll: selector => selector.includes('data-i18n') ? [...elements.values()] : [],
    createElement: () => new Element(),
  },
  fetch: async () => ({ok: true, json: async () => ({})}),
  setTimeout: () => 0, setInterval: () => 0,
};
vm.createContext(context);
vm.runInContext(source, context);
vm.runInContext(`
  applyLocale({language: 'fr', catalog: catalogs.fr});
  assert.equal(fixed.textContent, 'Paramètres');
  assert.equal(document.documentElement.lang, 'fr');
  assert.equal(placeholder.getAttribute('placeholder'), catalogs.fr['web.api.key_placeholder']);
  assert.equal(placeholder.value, 'user original 中文');
  assert.equal(original.textContent, 'course 中文 original');
  assert.equal(greeting.innerHTML, catalogs.fr['web.chat.greeting']);
  assert.equal(image.getAttribute('alt'), catalogs.fr['web.qr.alt']);
  localize(fixed, 'web.api.connected', {latency: 42});
  applyLocale({language: 'zh', catalog: catalogs.zh});
  assert.equal(fixed.textContent, tr('web.api.connected', {latency: 42}));
  assert.equal(document.documentElement.lang, 'zh-CN');
  assert.equal(placeholder.value, 'user original 中文');
`, context);
'''
    result = subprocess.run([node, "-e", program], input=json.dumps({"source": source, "catalogs": catalogs}),
                            text=True, encoding="utf-8", capture_output=True, timeout=20)
    assert result.returncode == 0, result.stderr


def test_web_catalog_parity_and_all_named_references():
    locale_dir = Path(i18n.__file__).parent / "locales"
    catalogs = [json.loads((locale_dir / f"web.{lang}.json").read_text(encoding="utf-8"))
                for lang in ("en", "fr", "zh")]
    assert catalogs[0].keys() == catalogs[1].keys() == catalogs[2].keys()
    formatter = Formatter()
    for key in catalogs[0]:
        assert key.startswith("web.")
        placeholders = [{field for _, field, _, _ in formatter.parse(c[key]) if field is not None}
                        for c in catalogs]
        assert placeholders[0] == placeholders[1] == placeholders[2], key
        assert all(field.isidentifier() for field in placeholders[0]), key
    html = (server.STATIC_DIR / "index.html").read_text(encoding="utf-8")
    source = Path(server.__file__).read_text(encoding="utf-8")
    references = set(re.findall(r"['\"](web\.[a-z_.]+)['\"]", html + source))
    assert references <= catalogs[0].keys()
    assert 'id="language-select"' in html
    assert "document.documentElement.lang" in html
    assert "data-i18n" in html
    # Chinese belongs in catalogs, not executable strings or HTML text.
    without_comments = re.sub(r"<!--.*?-->|/\*.*?\*/|(?m:^\s*//[^\n]*)", "", html, flags=re.S)
    assert not re.search(r"[\u4e00-\u9fff]", without_comments)


def test_concurrent_chat_requests_keep_their_own_prompt(web_locale, monkeypatch):
    entered = threading.Event()
    release = threading.Event()
    submitted = []
    fake_agent = SimpleNamespace(
        build_system_prompt=lambda *args, lang=None: "locale:" + lang,
        build_date_context=lambda: "",
        TOOLS=[],
    )
    monkeypatch.setitem(sys.modules, "agent", fake_agent)
    monkeypatch.setattr(server, "_chat_history", [])

    def create(**kwargs):
        submitted.append(kwargs["messages"][0]["content"])
        return iter(())

    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))

    def get_client():
        if threading.current_thread().name.startswith("french-request"):
            entered.set()
            assert release.wait(10)
        return client, "fake-model", "openai"

    monkeypatch.setattr(server, "_get_chat_client", get_client)
    with ThreadPoolExecutor(max_workers=1, thread_name_prefix="french-request") as pool:
        pending = pool.submit(lambda: list(server._stream_chat("original French request", lang="fr")))
        try:
            assert entered.wait(10)
            list(server._stream_chat("original Chinese request", lang="zh"))
        finally:
            release.set()
        pending.result(timeout=10)
    assert submitted == ["locale:zh", "locale:fr"]
    assert i18n.get_language() == "en"


@pytest.mark.parametrize("protocol", ["openai", "anthropic"])
def test_web_tools_receive_request_language_without_global_mutation(web_locale, monkeypatch, protocol):
    fake_agent = SimpleNamespace(
        build_system_prompt=lambda *args, lang=None: "locale:" + lang,
        build_date_context=lambda: "", TOOLS=[], _anthropic_tools=lambda: [],
        run_tool=lambda *args: i18n.t("cli.ready"),
    )
    monkeypatch.setitem(sys.modules, "agent", fake_agent)
    monkeypatch.setattr(server, "_chat_history", [])
    i18n.set_language("en")
    if protocol == "openai":
        tool = SimpleNamespace(index=0, id="call_test", function=SimpleNamespace(name="test_tool", arguments="{}"))
        responses = iter([
            [SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content=None, tool_calls=[tool]))])],
            [SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content="done", tool_calls=None))])],
        ])
        client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=lambda **_: iter(next(responses)))))
    else:
        responses = iter([
            [SimpleNamespace(type="content_block_start", content_block=SimpleNamespace(type="tool_use", id="call_test", name="test_tool"))],
            [SimpleNamespace(type="content_block_delta", delta=SimpleNamespace(type="text_delta", text="done"))],
        ])
        client = SimpleNamespace(messages=SimpleNamespace(stream=lambda **_: nullcontext(iter(next(responses)))))
    monkeypatch.setattr(server, "_get_chat_client", lambda: (client, "fake-model", protocol))
    events = [json.loads(event.removeprefix("data: ")) for event in server._stream_chat("original question", lang="fr")
              if "[DONE]" not in event]
    results = [event["tool_end"]["result"] for event in events if "tool_end" in event]
    assert results == ["Prêt. Tapez votre message."]
    assert i18n.get_language() == "en"
