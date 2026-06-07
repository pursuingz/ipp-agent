import telecom_agent.config as config_mod


def test_language_default_en(monkeypatch):
    store = config_mod.ConfigStore()
    monkeypatch.setattr(store, "get", lambda k, d=None: d)  # empty config
    assert store.language == "en"


def test_language_from_config(monkeypatch):
    store = config_mod.ConfigStore()
    monkeypatch.setattr(store, "get", lambda k, d=None: "fr" if k == "language" else d)
    assert store.language == "fr"


def test_language_invalid_falls_back(monkeypatch):
    store = config_mod.ConfigStore()
    monkeypatch.setattr(store, "get", lambda k, d=None: "de" if k == "language" else d)
    assert store.language == "en"


def test_no_zhiyuan_default(monkeypatch, tmp_path):
    monkeypatch.delenv("ZHIYUAN_API_KEY", raising=False)
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    import telecom_agent.paths as paths
    monkeypatch.setattr(paths, "AGENT_CONFIG_PATH", tmp_path / "nope.json")
    import importlib, sys
    import telecom_agent.agent.chat_loop  # noqa: F401
    # NOTE: telecom_agent.agent.__init__ re-exports a `chat_loop` *function*,
    # shadowing the submodule attribute, so `import ... as cl` would bind the
    # function. Fetch the real module object from sys.modules instead.
    cl = sys.modules["telecom_agent.agent.chat_loop"]
    importlib.reload(cl)
    cfg = cl.load_agent_config()
    assert "sjtu" not in (cfg.get("base_url") or "").lower()
    assert cfg.get("api_key") == "sk-test"
