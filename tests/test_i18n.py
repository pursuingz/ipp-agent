import telecom_agent.i18n as i18n


def test_default_language_is_en():
    i18n.set_language("en")
    assert i18n.get_language() == "en"
    assert i18n.t("cli.ready") == "Ready. Type your message."


def test_french_lookup():
    i18n.set_language("fr")
    assert i18n.t("cli.ready") == "Prêt. Tapez votre message."
    i18n.set_language("en")  # reset


def test_chinese_lookup():
    i18n.set_language("zh")
    assert i18n.get_language() == "zh"
    assert i18n.t("cli.ready") == "已就绪，请输入消息。"
    assert i18n.t("cli.unknown_backend", name="x") == "未知后端：x"
    i18n.set_language("en")  # reset


def test_chinese_missing_key_falls_back_to_en(monkeypatch):
    # A key absent from the zh catalog must fall through to en, not the raw key.
    i18n._load("zh")  # ensure loaded
    i18n._load("en")
    zh_without_key = {k: v for k, v in i18n._catalogs["zh"].items() if k != "cli.ready"}
    monkeypatch.setitem(i18n._catalogs, "zh", zh_without_key)
    i18n.set_language("zh")
    assert i18n.t("cli.ready") == "Ready. Type your message."  # fell back to en
    i18n.set_language("en")


def test_missing_key_returns_key():
    i18n.set_language("en")
    assert i18n.t("no.such.key") == "no.such.key"


def test_format_kwargs():
    i18n.set_language("en")
    assert i18n.t("cli.unknown_backend", name="x") == "Unknown backend: x"


def test_invalid_language_falls_back_to_en():
    i18n.set_language("de")  # unsupported
    assert i18n.get_language() == "en"
