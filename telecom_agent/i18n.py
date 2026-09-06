"""Shared EN/FR/ZH UI messages and persistent language preference.

Fixed UI strings go through t(key). LLM free-form replies are NOT translated
here; the agent is instructed to answer in the active language via prompt.
"""
from __future__ import annotations

import json
import sys
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path

SUPPORTED_LANGUAGES = ("en", "fr", "zh")
_SUPPORTED = SUPPORTED_LANGUAGES
_DEFAULT = "en"
_LOCALES_DIR = Path(__file__).resolve().parent / "locales"

_catalogs: dict[str, dict[str, str]] = {}
_current: str | None = None
_request_language: ContextVar[str | None] = ContextVar("telecom_agent_language", default=None)


def _load(lang: str) -> dict[str, str]:
    if lang not in _catalogs:
        catalog = {}
        files = [_LOCALES_DIR / f"{lang}.json", *sorted(_LOCALES_DIR.glob(f"*.{lang}.json"))]
        for path in files:
            try:
                entries = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if not isinstance(entries, dict):
                continue
            duplicates = catalog.keys() & entries.keys()
            if duplicates:
                raise ValueError(f"Duplicate translation keys in {path.name}: {sorted(duplicates)}")
            catalog.update(entries)
        _catalogs[lang] = catalog
    return _catalogs[lang]


def set_language(lang: str) -> None:
    """Set a process-only override; never persist --lang to user config."""
    global _current
    _current = lang if lang in _SUPPORTED else _DEFAULT


def get_language() -> str:
    requested = _request_language.get()
    if requested is not None:
        return requested
    if _current is not None:
        return _current
    from telecom_agent.config import ConfigStore

    store = ConfigStore()
    store.reload_if_changed()
    return store.language


@contextmanager
def language_context(lang: str | None = None):
    """Scope tool/UI messages to one request without changing process preference."""
    language = get_language() if lang is None else lang
    if language not in _SUPPORTED:
        raise ValueError(f"Unsupported language: {language}")
    token = _request_language.set(language)
    try:
        yield
    finally:
        _request_language.reset(token)


def configure_language(override: str | None = None) -> str:
    """Initialize at the CLI boundary; daemons otherwise read the live preference."""
    global _current
    _current = override if override in _SUPPORTED else None
    return get_language()


def save_language(lang: str) -> None:
    if lang not in _SUPPORTED:
        raise ValueError(f"Unsupported language: {lang}")
    from telecom_agent.config import ConfigStore

    ConfigStore().update({"language": lang, "language_selected": True})


def ensure_language_selected(*, interactive: bool | None = None,
                             input_fn=None, output_fn=None) -> str:
    """Ask once before setup, with English instructions for every first-time user.

    EOF/interrupt and failed persistence propagate so callers can stop setup.
    No success is announced, and no account questions follow, on failed save.
    """
    from telecom_agent.config import ConfigStore

    store = ConfigStore()
    store.reload_if_changed()
    if _current is not None:
        return get_language()
    if store.get("language_selected") is True and store.get("language") in _SUPPORTED:
        return get_language()
    if interactive is None:
        interactive = bool(sys.stdin and sys.stdin.isatty())
    if not interactive:
        return get_language()

    read = input_fn or input
    write = output_fn or print
    write("Welcome to Telecom Agent!\nPlease choose your preferred language:\n\n"
          "1. 简体中文\n2. English\n3. Français\n")
    choices = {"1": "zh", "2": "en", "3": "fr", "": "en"}
    while True:
        answer = read("Enter 1, 2 or 3 [2]: ").strip()
        if answer not in choices:
            write("Please enter 1, 2 or 3.")
            continue
        language = choices[answer]
        try:
            save_language(language)
        except OSError:
            write(t("language.save_failed", lang=language))
            raise
        write(t("language.confirmed", lang=language))
        return language


def get_catalog(lang: str | None = None) -> dict[str, str]:
    language = lang if lang in _SUPPORTED else get_language()
    return {**_load(_DEFAULT), **_load(language)}


def t(key: str, *, lang: str | None = None, **kwargs) -> str:
    language = lang if lang in _SUPPORTED else get_language()
    text = _load(language).get(key) or _load(_DEFAULT).get(key) or key
    if kwargs:
        try:
            return text.format(**kwargs)
        except (KeyError, IndexError):
            return text
    return text
