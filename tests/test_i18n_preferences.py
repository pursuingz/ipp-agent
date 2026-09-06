"""Language selection uses isolated config and never touches credentials."""
import json
import ast
from string import Formatter

import pytest

from telecom_agent import config, i18n, paths


@pytest.fixture(autouse=True)
def isolated_language(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "CONFIG_PATH", tmp_path / "config.json")
    monkeypatch.setattr(paths, "ENV_PATH", tmp_path / ".env")
    monkeypatch.setattr(config.ConfigStore, "_instance", None)
    monkeypatch.setattr(i18n, "_current", None)
    yield


def select(answers):
    answers = iter(answers)
    transcript = []

    def read(prompt):
        transcript.append(prompt)
        return next(answers)

    result = i18n.ensure_language_selected(
        interactive=True, input_fn=read, output_fn=transcript.append,
    )
    return result, "\n".join(transcript)


@pytest.mark.parametrize("answer,language,confirmation", [
    ("1", "zh", "已选择简体中文"),
    ("2", "en", "Language selected: English"),
    ("3", "fr", "Langue sélectionnée : français"),
    ("", "en", "Language selected: English"),
])
def test_first_selection_is_english_then_selected_language(answer, language, confirmation):
    config.ConfigStore().update({"language": "en", "schools": {"example": {}}, "telegram_allowed_ids": [123]})
    selected, transcript = select([answer])
    assert selected == language
    assert transcript.startswith("Welcome to Telecom Agent!\nPlease choose your preferred language:")
    assert "1. 简体中文\n2. English\n3. Français" in transcript
    assert confirmation in transcript
    persisted = json.loads(paths.CONFIG_PATH.read_text(encoding="utf-8"))
    assert persisted == {"language": language, "language_selected": True,
                         "schools": {"example": {}}, "telegram_allowed_ids": [123]}
    assert i18n.get_language() == language


def test_invalid_selection_retries_without_configuring():
    selected, transcript = select(["wrong", "9", "3"])
    assert selected == "fr"
    assert transcript.count("Please enter 1, 2 or 3.") == 2


@pytest.mark.parametrize("exception", [EOFError, KeyboardInterrupt])
def test_cancellation_does_not_save(exception):
    def cancel(_):
        raise exception()

    with pytest.raises(exception):
        i18n.ensure_language_selected(interactive=True, input_fn=cancel, output_fn=lambda _: None)
    assert not paths.CONFIG_PATH.exists()


def test_failed_save_does_not_announce_success_or_change_preference(monkeypatch):
    def fail(*_):
        raise OSError("read-only")

    monkeypatch.setattr(paths, "atomic_write_json", fail)
    output = []
    with pytest.raises(OSError):
        i18n.ensure_language_selected(interactive=True, input_fn=lambda _: "3", output_fn=output.append)
    assert "Langue sélectionnée" not in "\n".join(output)
    assert i18n.get_language() == "en"


def test_saved_selection_never_prompts():
    config.ConfigStore().update({"language": "fr", "language_selected": True})
    assert select([]) == ("fr", "")


def test_transient_override_never_prompts_or_persists():
    config.ConfigStore().update({"language": "fr"})
    assert i18n.configure_language("zh") == "zh"
    assert select([]) == ("zh", "")
    assert config.ConfigStore().raw() == {"language": "fr"}
    assert i18n.configure_language() == "fr"


@pytest.mark.parametrize("saved,expected", [(None, "en"), ("fr", "fr"), ("bad", "en")])
def test_noninteractive_never_prompts_or_marks_selected(saved, expected):
    if saved:
        config.ConfigStore().update({"language": saved})

    def forbidden(_):
        pytest.fail("noninteractive language prompt")

    assert i18n.ensure_language_selected(interactive=False, input_fn=forbidden) == expected
    assert not config.ConfigStore().get("language_selected")


def test_saved_change_is_read_without_process_restart():
    config.ConfigStore().update({"language": "en"})
    assert i18n.configure_language() == "en"
    config.ConfigStore().update({"language": "fr", "language_selected": True})
    assert i18n.get_language() == "fr"
    assert i18n.t("cli.ready") == "Prêt. Tapez votre message."


def test_explicit_translation_does_not_change_global_language():
    i18n.set_language("zh")
    assert i18n.t("cli.ready", lang="fr") == "Prêt. Tapez votre message."
    assert i18n.get_catalog("en")["cli.ready"] == "Ready. Type your message."
    assert i18n.get_language() == "zh"


def test_save_language_validates_and_preserves_override():
    i18n.set_language("zh")
    with pytest.raises(ValueError):
        i18n.save_language("xx")
    assert not paths.CONFIG_PATH.exists()
    i18n.save_language("fr")
    assert i18n.get_language() == "zh"
    assert config.ConfigStore().get("language") == "fr"


def test_catalog_keys_placeholders_and_namespace_uniqueness():
    catalogs = {}
    for language in ("en", "fr", "zh"):
        catalog = {}
        for file in [i18n._LOCALES_DIR / f"{language}.json", *sorted(i18n._LOCALES_DIR.glob(f"*.{language}.json"))]:
            entries = json.loads(file.read_text(encoding="utf-8"))
            assert not catalog.keys() & entries.keys(), file
            assert all(isinstance(value, str) and value for value in entries.values()), file
            catalog.update(entries)
        catalogs[language] = catalog
    assert catalogs["en"].keys() == catalogs["fr"].keys() == catalogs["zh"].keys()
    for key in catalogs["en"]:
        fields = [{name for _, name, _, _ in Formatter().parse(catalog[key]) if name is not None}
                  for catalog in catalogs.values()]
        assert fields[0] == fields[1] == fields[2], key


def test_literal_python_translation_keys_resolve():
    root = i18n._LOCALES_DIR.parent.parent
    catalog = i18n.get_catalog("en")
    missing = []
    for directory in (root / "telecom_agent", root / "scripts"):
        for file in directory.rglob("*.py"):
            tree = ast.parse(file.read_text(encoding="utf-8-sig"))
            for node in ast.walk(tree):
                if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                        and node.func.id == "t" and node.args
                        and isinstance(node.args[0], ast.Constant)
                        and isinstance(node.args[0].value, str)):
                    key = node.args[0].value
                    if key not in catalog:
                        missing.append(f"{file.relative_to(root)}:{node.lineno}: {key}")
    assert not missing, "\n".join(missing)


def test_request_language_context_is_nested_and_restored_after_failure():
    i18n.set_language("en")
    with pytest.raises(RuntimeError):
        with i18n.language_context("fr"):
            assert i18n.get_language() == "fr"
            with i18n.language_context("zh"):
                assert i18n.get_language() == "zh"
            assert i18n.get_language() == "fr"
            raise RuntimeError("test-only failure")
    assert i18n.get_language() == "en"
