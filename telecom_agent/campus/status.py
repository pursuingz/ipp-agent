"""telecom_agent/campus/status.py — report per-school login/session state.

Two layers, because a saved session file can look complete (cookie + token on
disk) while the server has already expired it — which is exactly the case that
silently broke `grades`/`schedule`:

  * ``session_status(school)`` — PASSIVE. Reads the saved session file only, no
    network. Cheap; safe to embed in ``tool_check_setup`` / ``doctor`` by
    default. Includes a coarse ``likely_stale`` age heuristic.
  * ``probe_school(school)`` — ACTIVE. Hits one minimal authenticated endpoint
    per platform to learn whether the server still accepts the saved session.
    This is the only reliable way to detect server-side expiry. Needs network.
"""
from __future__ import annotations

import datetime
import time
import urllib.parse

from telecom_agent.campus.session import load_session

# SynapseS ENT-SESSION cookies are short-lived (hours); Moodle WS tokens live
# much longer. Past this age we *warn* (without probing) that the session is
# likely stale — it's a hint, not a verdict. `--check` gives the real answer.
_LIKELY_STALE_AFTER_SECONDS = 6 * 3600


def _age_seconds(saved_at) -> float | None:
    """Seconds since ``saved_at`` (an ISO-8601 string), or None if unparseable."""
    if not saved_at or not isinstance(saved_at, str):
        return None
    try:
        ts = datetime.datetime.fromisoformat(saved_at)
    except ValueError:
        return None
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=datetime.timezone.utc)
    now = datetime.datetime.now(datetime.timezone.utc)
    return (now - ts).total_seconds()


def _synapses_host_cookies(school, session: dict) -> dict:
    """The saved cookie jar for the school's SynapseS host, or {}."""
    base = getattr(school, "synapses_base_url", "") or ""
    if not base:
        return {}
    host = urllib.parse.urlparse(base).netloc
    return (session.get("cookies") or {}).get(host, {})


def session_status(school) -> dict:
    """Passive, no-network view of a school's saved session."""
    session = load_session(school.id)
    age = _age_seconds(session.get("saved_at"))
    return {
        "saved_at": session.get("saved_at"),
        "age_seconds": int(age) if age is not None else None,
        "has_moodle_token": bool(session.get("ws_token")),
        "has_synapses_cookies": bool(_synapses_host_cookies(school, session)),
        "likely_stale": age is not None and age > _LIKELY_STALE_AFTER_SECONDS,
    }


def _probe_moodle(school, session: dict) -> str:
    """ok | expired | missing | n/a | error — does the Moodle token still work?"""
    from telecom_agent.campus.moodle import _ws_call, MoodleAuthError

    base = getattr(school, "moodle_base_url", "") or ""
    token = (session or {}).get("ws_token") or ""
    if not base:
        return "n/a"
    if not token:
        return "missing"
    try:
        _ws_call(base, token, "core_webservice_get_site_info")
        return "ok"
    except MoodleAuthError:
        return "expired"
    except Exception:
        return "error"


def _probe_synapses(school, session: dict) -> str:
    """ok | expired | missing | n/a | error — is the SynapseS session still authed?"""
    from telecom_agent.campus.synapses import _synapses_get, SynapsesAuthError

    base = getattr(school, "synapses_base_url", "") or ""
    if not base:
        return "n/a"
    cookies = _synapses_host_cookies(school, session)
    if not cookies:
        return "missing"
    today = datetime.date.today().isoformat()
    params = {"start": today, "end": today, "_": int(time.time() * 1000)}
    try:
        _synapses_get(base, cookies, "/calendar/events-fc", params=params)
        return "ok"
    except SynapsesAuthError:
        return "expired"
    except Exception:
        return "error"


def probe_school(school) -> dict:
    """Active probe: ask each platform whether the saved session still works."""
    session = load_session(school.id)
    return {
        "moodle": _probe_moodle(school, session),
        "synapses": _probe_synapses(school, session),
    }
