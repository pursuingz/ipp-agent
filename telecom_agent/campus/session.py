"""telecom_agent/campus/session.py — per-school cookie + WS-token persistence."""
from __future__ import annotations

from datetime import datetime, timezone

from telecom_agent import paths


def _path(school_id: str):
    return paths.DATA_DIR / "sessions" / f"{school_id}.json"


def save_session(school_id: str, cookies: dict, ws_token: str = "") -> None:
    """Persist cookies and WS-token for *school_id* atomically.

    Layout: DATA_DIR/sessions/<school_id>.json =
        {"cookies": {...}, "ws_token": "...", "saved_at": "<iso-utc>"}

    NEVER log cookie/token values.
    atomic_write_json creates parent dirs, so no mkdir needed here.
    """
    data = {
        "cookies": cookies,
        "ws_token": ws_token,
        "saved_at": datetime.now(timezone.utc).isoformat(),
    }
    paths.atomic_write_json(_path(school_id), data)


def load_session(school_id: str) -> dict:
    """Return the stored session dict for *school_id*, or {} if absent/corrupt."""
    return paths.read_json_safe(_path(school_id), default={})
