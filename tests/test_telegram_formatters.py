"""Phase 6 — Telegram quick-intent formatters must speak the telecom tool
contract (tool_get_schedule -> `events`, tool_get_ddls -> submitted flag), not
the old SJTU shapes that made schedule silently render as "没有课".

The bot module reads CONFIG_PATH and constructs telebot.TeleBot at import time,
and telebot is not in the curated venv — so we stub `telebot` and point
CONFIG_PATH at a throwaway config, then load the module to exercise its pure
formatter functions.
"""
import importlib.util
import json
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest

ROOT = Path(__file__).resolve().parent.parent
TG_PATH = ROOT / "scripts" / "telegram_bot.py"


@pytest.fixture
def tg(monkeypatch, tmp_path):
    from telecom_agent import i18n
    from telecom_agent.config import ConfigStore
    monkeypatch.setattr(i18n, "_current", "zh")
    monkeypatch.setattr(ConfigStore, "_instance", None)
    monkeypatch.setitem(sys.modules, "telebot", MagicMock())
    import telecom_agent.paths as paths
    cfg = tmp_path / "config.json"
    cfg.write_text(
        json.dumps({"telegram_token": "dummy", "telegram_allowed_ids": []}),
        encoding="utf-8",
    )
    monkeypatch.setattr(paths, "CONFIG_PATH", cfg)
    spec = importlib.util.spec_from_file_location("telegram_bot_under_test", TG_PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_schedule_formatter_reads_events(tg):
    # Regression: tool_get_schedule returns `events`. The old formatter read
    # data["classes"]/["items"] and therefore always answered "没有课".
    raw = json.dumps({
        "window": {"start": "2026-06-09", "end": "2026-06-09"},
        "count": 1,
        "events": [
            {"start": "2026-06-09 10:15", "end": "11:45", "room": "B312",
             "school": "telecom-paris", "course": "Probabilités", "type": "CM"},
        ],
    })
    out = tg._format_schedule_for_telegram(raw, "今天")
    assert "Probabilités" in out
    assert "10:15" in out and "11:45" in out
    assert "B312" in out
    assert "没有课" not in out


def test_schedule_formatter_empty(tg):
    assert "没有课" in tg._format_schedule_for_telegram(json.dumps({"events": []}), "今天")


def test_ddl_formatter_filters_submitted(tg):
    raw = json.dumps({
        "count": 2,
        "ddls": [
            {"due": "2099-01-01 23:59", "school": "ip-paris", "course": "Algo",
             "name": "TP1", "submitted": False, "url": "http://x"},
            {"due": "2099-01-02 23:59", "school": "ip-paris", "course": "Algo",
             "name": "TP2-done", "submitted": True, "url": "http://y"},
        ],
    })
    out = tg._format_ddls_for_telegram(raw)
    assert "TP1" in out
    assert "TP2-done" not in out


def test_ddl_formatter_all_submitted_is_clear(tg):
    raw = json.dumps({
        "count": 1,
        "ddls": [
            {"due": "2099-01-01 23:59", "school": "ip-paris", "course": "Algo",
             "name": "done", "submitted": True, "url": "http://y"},
        ],
    })
    assert "没有未完成" in tg._format_ddls_for_telegram(raw)
