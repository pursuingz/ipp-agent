"""telecom_agent/campus/synapses.py — SynapseS client + schedule parser.

SynapseS (synapses.telecom-paris.fr) is the Télécom Paris class-schedule /
grades portal, behind the same cerbère SSO as Moodle but a separate Shibboleth
service.  Once the WAYF handshake completes at login, the synapses-domain
session cookies replay from plain ``requests`` (PATH A) — heavy Playwright login
once, lightweight ``requests`` thereafter (same model as Moodle's WS token).

This module owns the low-level GET client and the pure FullCalendar event
parser.  Schedule fetch + aggregation and grades live in later tasks.
"""
from __future__ import annotations

import datetime
from typing import Any
from zoneinfo import ZoneInfo

import requests
from bs4 import BeautifulSoup, NavigableString

# ---------------------------------------------------------------------------
# Timezone constant — SynapseS emits naive local (Europe/Paris) ISO timestamps
# ---------------------------------------------------------------------------

PARIS_TZ = ZoneInfo("Europe/Paris")


# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------

class SynapsesAuthError(Exception):
    """Session missing or expired — the request was bounced to the login page."""


class SynapsesError(Exception):
    """Any other transport / SynapseS-level failure."""


# ---------------------------------------------------------------------------
# Low-level GET client
# ---------------------------------------------------------------------------

def _synapses_get(
    base_url: str,
    cookies: dict,
    path: str,
    *,
    params: dict | None = None,
    referer: str | None = None,
) -> requests.Response:
    """GET ``base_url + path`` with the synapses session cookies.

    An unauthenticated SynapseS session answers with a 3xx redirect to the
    login page; that is how expiry manifests under ``allow_redirects=False``.

    Args:
        base_url: SynapseS base URL (trailing slash tolerated).
        cookies:  {name: value} dict of synapses-domain cookies.
        path:     Request path, e.g. ``/calendar/events-fc``.
        params:   Optional query parameters.
        referer:  Optional Referer header.

    Returns:
        The raw ``requests.Response`` (caller decides JSON vs HTML).

    Raises:
        SynapsesAuthError: on a 3xx redirect (bounced to /login → not authed).
        SynapsesError:     on any ``requests.RequestException``.
    """
    url = f"{base_url.rstrip('/')}{path}"
    headers: dict[str, str] = {
        "x-requested-with": "XMLHttpRequest",
        "user-agent": "Mozilla/5.0",
    }
    if referer:
        headers["Referer"] = referer

    try:
        resp = requests.get(
            url,
            cookies=cookies,
            headers=headers,
            params=params,
            timeout=30,
            allow_redirects=False,
        )
    except requests.RequestException as exc:
        raise SynapsesError(str(exc)) from exc

    if 300 <= resp.status_code < 400:
        # Redirect to the /login shell — the synapses session is missing/expired.
        # Do NOT log cookie values.
        raise SynapsesAuthError(
            "SynapseS session not authenticated "
            f"(HTTP {resp.status_code} redirect to /login) — "
            "run `telecom-agent login`"
        )

    return resp


# ---------------------------------------------------------------------------
# Room extraction from the titleDetails HTML blob (pure helper)
# ---------------------------------------------------------------------------

def _extract_room(title_details: str | None) -> str | None:
    """Return the room name from a SynapseS ``titleDetails`` HTML blob.

    The room is the text node immediately AFTER a
    ``<div class="evthead">Salle</div>`` (note singular "Salle").  Non-class
    events (Vie étudiante, Relations Entreprises) have no such div → None.
    Empty / missing titleDetails → None.
    """
    if not title_details:
        return None

    soup = BeautifulSoup(title_details, "lxml")
    for div in soup.find_all("div", class_="evthead"):
        if div.get_text(strip=True) == "Salle":
            sib = div.next_sibling
            if isinstance(sib, NavigableString):
                text = sib.strip()
                return text or None
            return None
    return None


# ---------------------------------------------------------------------------
# Schedule parser (pure — no I/O)
# ---------------------------------------------------------------------------

def parse_events(raw: list, *, tz: datetime.tzinfo) -> list[dict]:
    """Parse SynapseS FullCalendar event dicts into the schedule contract.

    Each emitted dict has keys:
        platform, title, start, end, room, type, description.

    ``start`` / ``end`` are naive local ISO strings (e.g. "2025-09-15T08:30:00")
    made tz-aware by attaching ``tz``.  Events missing/empty start or end are
    skipped defensively.  ``room`` is parsed from ``titleDetails`` (None if no
    Salle div).  Input order is preserved (sorting is the aggregator's job).
    This function performs no network I/O.
    """
    result: list[dict] = []

    for ev in raw or []:
        start_raw = ev.get("start")
        end_raw = ev.get("end")
        if not start_raw or not end_raw:
            continue

        start = datetime.datetime.fromisoformat(start_raw).replace(tzinfo=tz)
        end = datetime.datetime.fromisoformat(end_raw).replace(tzinfo=tz)

        result.append({
            "platform": "SynapseS",
            "title": ev.get("title", ""),
            "start": start,
            "end": end,
            "room": _extract_room(ev.get("titleDetails")),
            "type": ev.get("type", ""),
            "description": ev.get("description", "") or "",
        })

    return result
