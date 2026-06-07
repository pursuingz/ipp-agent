"""telecom_agent/campus/launch.py — Moodle mobile SSO launch URL + token parsing (pure)."""
from __future__ import annotations

import base64
import random
from urllib.parse import parse_qs, urlparse


def build_launch_url(moodle_base_url: str, passport: str | None = None) -> str:
    base = moodle_base_url.rstrip("/")
    if passport is None:
        passport = f"{random.random():.16f}"
    return (
        f"{base}/admin/tool/mobile/launch.php"
        f"?service=moodle_mobile_app&passport={passport}&urlscheme=moodle"
    )


def parse_launch_token(redirect_url: str) -> str:
    # token may appear as ?token=... or directly after the scheme as token=...
    parsed = urlparse(redirect_url)
    qs = parse_qs(parsed.query)
    raw = ""
    if "token" in qs:
        raw = qs["token"][0]
    else:
        # handle "moodle://token=XXX" where XXX sits in netloc/path
        tail = redirect_url.split("token=", 1)
        if len(tail) == 2:
            raw = tail[1].split("&", 1)[0]
    if not raw:
        return ""
    try:
        decoded = base64.b64decode(raw).decode("utf-8", "replace")
    except Exception:
        return ""
    parts = decoded.split(":::")
    return parts[1] if len(parts) >= 2 else parts[0]
