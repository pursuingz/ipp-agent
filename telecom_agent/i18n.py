"""telecom_agent/i18n.py — tiny EN/FR message catalog.

Fixed UI strings go through t(key). LLM free-form replies are NOT translated
here; the agent is instructed to answer in the active language via prompt.
"""
from __future__ import annotations

import json
from pathlib import Path

_SUPPORTED = ("en", "fr", "zh")
_DEFAULT = "en"
_LOCALES_DIR = Path(__file__).resolve().parent / "locales"

_catalogs: dict[str, dict[str, str]] = {}
_current = _DEFAULT


def _load(lang: str) -> dict[str, str]:
    if lang not in _catalogs:
        path = _LOCALES_DIR / f"{lang}.json"
        try:
            _catalogs[lang] = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            _catalogs[lang] = {}
    return _catalogs[lang]


def set_language(lang: str) -> None:
    global _current
    _current = lang if lang in _SUPPORTED else _DEFAULT


def get_language() -> str:
    return _current


def t(key: str, **kwargs) -> str:
    text = _load(_current).get(key) or _load(_DEFAULT).get(key) or key
    if kwargs:
        try:
            return text.format(**kwargs)
        except (KeyError, IndexError):
            return text
    return text
