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
import re
import time
import urllib.parse
from typing import TYPE_CHECKING
from zoneinfo import ZoneInfo

import requests
from bs4 import BeautifulSoup, NavigableString

if TYPE_CHECKING:
    from telecom_agent.campus.schools import School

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
    xhr: bool = True,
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
        xhr:      When True (default) send ``x-requested-with: XMLHttpRequest``.
                  The authenticated homepage (``/``) must be fetched WITHOUT
                  that header — with it the server returns the public catalogue
                  shell (no personal anchors); without it, the full authed HTML.
                  AJAX fragments (events-fc, liste-notes) want it True.

    Returns:
        The raw ``requests.Response`` (caller decides JSON vs HTML).

    Raises:
        SynapsesAuthError: on a 3xx redirect (bounced to /login → not authed).
        SynapsesError:     on any ``requests.RequestException``.
    """
    url = f"{base_url.rstrip('/')}{path}"
    headers: dict[str, str] = {
        "user-agent": "Mozilla/5.0",
    }
    if xhr:
        headers["x-requested-with"] = "XMLHttpRequest"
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


# ---------------------------------------------------------------------------
# Schedule fetch + per-school tagging
# ---------------------------------------------------------------------------

def synapses_schedule(
    school: "School",
    session: dict,
    *,
    start,
    end,
) -> list[dict]:
    """Fetch one school's SynapseS class schedule for the [start, end] window.

    Args:
        school:  The School whose synapses_base_url + cookies to query.
        session: The persisted session dict ({"cookies": {host: {...}}, ...}).
        start:   datetime.date (or datetime) — window start, inclusive.
        end:     datetime.date (or datetime) — window end, inclusive.

    Returns:
        Parsed events (the parse_events contract) each tagged with
        ``event["school"] = school.id``.  Not sorted (the aggregator sorts).

    Raises:
        SynapsesAuthError: if synapses_base_url is unset or no synapses-domain
                           cookies are stored — raised BEFORE any network call.
        SynapsesError:     on a non-JSON or non-list response body.
    """
    if not school.synapses_base_url:
        raise SynapsesAuthError(
            f"no SynapseS base_url configured for school '{school.id}' — "
            f"run `telecom-agent login --school {school.id}`"
        )

    host = urllib.parse.urlparse(school.synapses_base_url).netloc
    cookies = (session.get("cookies") or {}).get(host, {})
    if not cookies:
        raise SynapsesAuthError(
            f"no SynapseS session cookies for school '{school.id}' — "
            f"run `telecom-agent login --school {school.id}`"
        )

    params = {
        "start": start.strftime("%Y-%m-%d"),
        "end": end.strftime("%Y-%m-%d"),
        "_": int(time.time() * 1000),
    }

    resp = _synapses_get(
        school.synapses_base_url, cookies, "/calendar/events-fc", params=params
    )

    try:
        data = resp.json()
    except ValueError as exc:
        raise SynapsesError(
            f"SynapseS schedule response for '{school.id}' was not JSON"
        ) from exc

    if not isinstance(data, list):
        raise SynapsesError(
            f"SynapseS schedule response for '{school.id}' was not a JSON list"
        )

    events = parse_events(data, tz=PARIS_TZ)
    for event in events:
        event["school"] = school.id
    return events


# ---------------------------------------------------------------------------
# Grades parser (pure — no I/O)
# ---------------------------------------------------------------------------

# Column index → grade-contract key, for the 12-column grades table.
# Index 0 is an empty checkbox column.
_GRADE_COLS = {
    1: "code",
    2: "title",
    3: "period",
    4: "domain",
    5: "state",
    6: "group",
    7: "coeff",
    8: "note_initial",
    9: "note",
    10: "note_transposed",
    11: "ects",
}


def parse_grades(html: str) -> list[dict]:
    """Parse the SynapseS ``/liste-notes/<id>`` HTML fragment into grade rows.

    The fragment carries two tables; the grades one is the ``<table>`` whose
    class list contains ``tablesorter`` (fallback: the table holding a ``<th>``
    with text "Code UE").  Body rows mix:

    - **section** rows (a single ``<td class="rowGrouping ...">`` spanning the
      table) — skipped,
    - **data** rows of 12 ``<td>`` mapped by index per ``_GRADE_COLS``,
    - a trailing **recap** row whose Code UE (cell 1) is empty — skipped.

    Each kept row emits the grade contract with ``platform="SynapseS"`` and
    **no** ``school`` key (the fetch fn tags that).  Performs no network I/O.
    Empty/invalid HTML → ``[]``.
    """
    if not html:
        return []

    soup = BeautifulSoup(html, "lxml")

    table = None
    for tbl in soup.find_all("table"):
        classes = tbl.get("class") or []
        if "tablesorter" in classes:
            table = tbl
            break
    if table is None:
        # Fallback: the table containing a <th> "Code UE".
        for tbl in soup.find_all("table"):
            ths = tbl.find_all("th")
            if any(th.get_text(strip=True) == "Code UE" for th in ths):
                table = tbl
                break
    if table is None:
        return []

    result: list[dict] = []

    for tr in table.find_all("tr"):
        # Header row: cells are <th> → skip.
        if tr.find("th") is not None:
            continue

        cells = tr.find_all("td")
        if not cells:
            continue

        # Section rows: a single spanning cell, OR a cell with a rowGrouping class.
        if len(cells) == 1:
            continue
        if any("rowGrouping" in (c.get("class") or []) for c in cells):
            continue

        # Data rows need the full 12-cell width.
        if len(cells) < 12:
            continue

        code = cells[1].get_text(" ", strip=True)
        if not code:
            # Trailing recap row — empty Code UE.
            continue

        row = {"platform": "SynapseS"}
        for idx, key in _GRADE_COLS.items():
            row[key] = cells[idx].get_text(" ", strip=True)
        # group is parsed but not part of the emitted contract.
        row.pop("group", None)
        result.append(row)

    return result


# ---------------------------------------------------------------------------
# ID discovery from the authenticated homepage HTML (pure)
# ---------------------------------------------------------------------------

_INSCRIPTION_RE = re.compile(r"/inscriptions-pedagogiques/demandes/(\d+)")
_DOSSIER_RE = re.compile(r"/mon-dossier-pedagogique/(\d+)")


def discover_dossier_ids(landing_html: str) -> tuple[str | None, list[str]]:
    """Extract the dossier id + inscription ids from the authed homepage HTML.

    Returns ``(dossier_id_or_None, [inscription_ids])``.  Inscription ids are
    deduped preserving first-seen order.  A catalogue-shell page (no personal
    anchors) yields ``(None, [])``.
    """
    dossier_match = _DOSSIER_RE.search(landing_html or "")
    dossier_id = dossier_match.group(1) if dossier_match else None

    inscription_ids: list[str] = []
    for iid in _INSCRIPTION_RE.findall(landing_html or ""):
        if iid not in inscription_ids:
            inscription_ids.append(iid)

    return dossier_id, inscription_ids


# ---------------------------------------------------------------------------
# Grades fetch + per-school tagging
# ---------------------------------------------------------------------------

def synapses_grades(school: "School", session: dict) -> list[dict]:
    """Fetch one school's SynapseS grades across all its enrollment years.

    Flow: fetch the authed homepage (``/`` with ``xhr=False``) → discover the
    dossier id + inscription ids → for each inscription id fetch
    ``/liste-notes/<id>`` (referer = ``/mon-dossier-pedagogique/<dossier>``) →
    parse → tag each row with ``row["school"] = school.id``.  The union is
    returned in enrollment/table order (no sort — grades have no natural key).

    Raises:
        SynapsesAuthError: if synapses_base_url is unset, no synapses-domain
                           cookies are stored (both BEFORE any network call), or
                           the homepage yields zero inscription ids (the
                           catalogue shell → session not authenticated).
        SynapsesError:     on transport failure (propagated from _synapses_get).
    """
    if not school.synapses_base_url:
        raise SynapsesAuthError(
            f"no SynapseS base_url configured for school '{school.id}' — "
            f"run `telecom-agent login --school {school.id}`"
        )

    base = school.synapses_base_url
    host = urllib.parse.urlparse(base).netloc
    cookies = (session.get("cookies") or {}).get(host, {})
    if not cookies:
        raise SynapsesAuthError(
            f"no SynapseS session cookies for school '{school.id}' — "
            f"run `telecom-agent login --school {school.id}`"
        )

    home = _synapses_get(base, cookies, "/", xhr=False).text
    dossier_id, inscription_ids = discover_dossier_ids(home)
    if not inscription_ids:
        raise SynapsesAuthError(
            f"SynapseS session for school '{school.id}' is not authenticated "
            "(no enrollments visible on the homepage) — "
            f"run `telecom-agent login --school {school.id}`"
        )

    referer = (
        f"{base.rstrip('/')}/mon-dossier-pedagogique/{dossier_id}"
        if dossier_id
        else None
    )

    result: list[dict] = []
    for iid in inscription_ids:
        resp = _synapses_get(
            base, cookies, f"/liste-notes/{iid}", referer=referer
        )
        rows = parse_grades(resp.text)
        for row in rows:
            row["school"] = school.id
        result.extend(rows)

    return result
