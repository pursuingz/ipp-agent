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
