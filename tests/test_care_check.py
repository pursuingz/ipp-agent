"""care_check is platform-agnostic (profile -> Telegram), but it inherited two
SJTU couplings: it scraped DDLs through the dead `ddl_checker` (Canvas/aihaoke)
and timed everything in Asia/Shanghai.  It must now read campus.collect_ddls
and live in Europe/Paris so the morning/evening windows and cooldowns line up
with the user's actual wall clock.

care_check imports cleanly (telebot is only imported inside _send_care), so we
load it from file and exercise its pure helpers.
"""
import datetime
import importlib.util
from datetime import timedelta
from pathlib import Path

import pytest

from telecom_agent.campus.synapses import PARIS_TZ

ROOT = Path(__file__).resolve().parent.parent
CC_PATH = ROOT / "scripts" / "care_check.py"


@pytest.fixture
def care():
    spec = importlib.util.spec_from_file_location("care_check_under_test", CC_PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_urgent_ddls_keep_only_unsubmitted_within_24h(care, monkeypatch):
    now = datetime.datetime.now(PARIS_TZ)
    items = [
        {"school": "x", "course": "Proba", "name": "TD1",
         "due": now + timedelta(hours=5), "submitted": False, "url": ""},
        {"school": "x", "course": "Algo", "name": "TD2",      # already submitted
         "due": now + timedelta(hours=5), "submitted": True, "url": ""},
        {"school": "x", "course": "Phys", "name": "TD3",      # outside 24h window
         "due": now + timedelta(hours=50), "submitted": False, "url": ""},
    ]
    monkeypatch.setattr("telecom_agent.campus.ddl.collect_ddls",
                        lambda include_past=False: items)

    out = care._get_urgent_ddls()

    assert [d["name"] for d in out] == ["TD1"]
    assert out[0]["course"] == "Proba"
    assert out[0]["hours_left"] in (4, 5)  # int truncation of ~5h


def test_can_send_respects_cooldown(care):
    now = datetime.datetime.now(PARIS_TZ)
    fresh = {"last_morning": (now - timedelta(hours=1)).isoformat()}
    assert care._can_send(fresh, "morning") is False   # 22h cooldown not elapsed
    assert care._can_send({}, "morning") is True        # never sent
    old = {"last_morning": (now - timedelta(hours=23)).isoformat()}
    assert care._can_send(old, "morning") is True       # past cooldown


def test_mark_sent_timestamps_in_paris(care):
    state: dict = {}
    care._mark_sent(state, "evening")
    dt = datetime.datetime.fromisoformat(state["last_evening"])
    assert dt.utcoffset() in (timedelta(hours=1), timedelta(hours=2))  # CET/CEST, not +08:00
