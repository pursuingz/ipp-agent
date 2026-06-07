import telecom_agent.i18n as i18n


def test_default_language_is_en():
    i18n.set_language("en")
    assert i18n.get_language() == "en"
    assert i18n.t("cli.ready") == "Ready. Type your message."


def test_french_lookup():
    i18n.set_language("fr")
    assert i18n.t("cli.ready") == "Prêt. Tapez votre message."
    i18n.set_language("en")  # reset


def test_missing_key_returns_key():
    i18n.set_language("en")
    assert i18n.t("no.such.key") == "no.such.key"


def test_format_kwargs():
    i18n.set_language("en")
    assert i18n.t("cli.unknown_backend", name="x") == "Unknown backend: x"


def test_invalid_language_falls_back_to_en():
    i18n.set_language("de")  # unsupported
    assert i18n.get_language() == "en"
