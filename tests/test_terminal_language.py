"""Terminal status labels follow the language at call time."""
import pytest

from telecom_agent import i18n, terminal_ui


@pytest.mark.parametrize("lang,ok,expected", [
    ("en", True, "[OK]"), ("en", False, "[MISSING]"),
    ("fr", True, "[OK]"), ("fr", False, "[MANQUANT]"),
    ("zh", True, "[正常]"), ("zh", False, "[缺失]"),
])
def test_plain_status_localizes_only_owned_label(monkeypatch, capsys, lang, ok, expected):
    monkeypatch.setattr(i18n, "_current", None)
    monkeypatch.setattr(terminal_ui, "_use_rich", lambda: False)
    i18n.set_language(lang)
    terminal_ui.print_status("model-custom", ok, "C:/user/config.json")
    assert capsys.readouterr().out == f"{expected} model-custom - C:/user/config.json\n"
