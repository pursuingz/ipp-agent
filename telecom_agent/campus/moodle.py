"""telecom_agent/campus/moodle.py — Moodle Web-Service client + assignment parser."""
from __future__ import annotations

import datetime
from typing import Any
from zoneinfo import ZoneInfo

import requests
from telecom_agent.i18n import t

# ---------------------------------------------------------------------------
# Timezone constant for IP-Paris schools
# ---------------------------------------------------------------------------

PARIS_TZ = ZoneInfo("Europe/Paris")

# How far into the past the default (include_past=False) DDL view still reaches.
# Upcoming assignments are always shown; recently-overdue ones within this window
# stay visible too (e.g. so a just-missed deadline you might still submit isn't
# silently hidden). include_past=True ignores this and returns everything.
DEFAULT_PAST_WINDOW = datetime.timedelta(days=15)


# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------

class MoodleAuthError(Exception):
    """Token rejected — expired, invalid, or no access."""


class MoodleWSError(Exception):
    """Any other Moodle Web-Service level error."""


# ---------------------------------------------------------------------------
# Low-level WS call
# ---------------------------------------------------------------------------

_AUTH_ERRORCODES = {"invalidtoken", "accessexception"}


def _ws_call(base_url: str, token: str, wsfunction: str, **params) -> Any:
    """Call a Moodle Web-Service function and return the parsed JSON.

    Raises:
        MoodleAuthError: if the token is invalid or access is denied.
        MoodleWSError:   for any other Moodle-level error or network failure.
    """
    url = f"{base_url.rstrip('/')}/webservice/rest/server.php"
    query: dict[str, Any] = {
        "wstoken": token,
        "moodlewsrestformat": "json",
        "wsfunction": wsfunction,
    }
    query.update(params)

    try:
        resp = requests.get(
            url,
            params=query,
            timeout=30,
            headers={"User-Agent": "MoodleMobile"},
        )
        resp.raise_for_status()
        data = resp.json()
    except requests.RequestException as exc:
        raise MoodleWSError(t("campus.moodle.request_failed", details=str(exc))) from exc

    if isinstance(data, dict) and "exception" in data:
        errorcode = data.get("errorcode", "")
        message = data.get("message", "")
        if errorcode in _AUTH_ERRORCODES:
            raise MoodleAuthError(t("campus.moodle.auth_failed", details=message))
        raise MoodleWSError(t("campus.moodle.api_failed", code=errorcode, details=message))

    return data


# ---------------------------------------------------------------------------
# Assignment parser (pure — no I/O)
# ---------------------------------------------------------------------------

def parse_assignments(payload: dict, base_url: str, *, tz: datetime.tzinfo) -> list[dict]:
    """Parse a mod_assign_get_assignments payload into a flat list of dicts.

    Each returned dict contains:
        course, name, due (tz-aware datetime), cmid, assignid, url.

    Assignments with duedate == 0 are skipped (no due date set).
    Missing or empty 'courses' key returns an empty list.
    This function performs no network I/O.
    """
    courses = payload.get("courses") or []
    result: list[dict] = []
    base = base_url.rstrip("/")

    for course in courses:
        course_name: str = course.get("fullname", "")
        for asgn in course.get("assignments") or []:
            duedate: int = asgn.get("duedate", 0)
            if duedate == 0:
                continue
            cmid: int = asgn["cmid"]
            result.append(
                {
                    "course": course_name,
                    "name": asgn["name"],
                    "due": datetime.datetime.fromtimestamp(duedate, tz),
                    "cmid": cmid,
                    "assignid": asgn["id"],
                    "url": f"{base}/mod/assign/view.php?id={cmid}",
                }
            )

    return result


# ---------------------------------------------------------------------------
# Submission-status parser (pure — no I/O)
# ---------------------------------------------------------------------------

def parse_submission_status(payload: dict) -> bool:
    """Return True iff the assignment has been submitted.

    Inspects payload["lastattempt"]["submission"]["status"] == "submitted".
    Defensively handles absent or empty nesting — returns False rather than
    raising KeyError.  Performs no network I/O.
    """
    last = payload.get("lastattempt") or {}
    submission = last.get("submission") or {}
    return submission.get("status", "") == "submitted"


# ---------------------------------------------------------------------------
# Submission-status fetcher
# ---------------------------------------------------------------------------

def fetch_submitted_map(
    base_url: str, token: str, assignids: list[int]
) -> dict[int, bool]:
    """Return a mapping of assignid → submitted (bool) for each id in assignids.

    Calls mod_assign_get_submission_status once per id via _ws_call.
    Empty assignids list returns {} immediately with zero WS calls.
    MoodleAuthError / MoodleWSError from _ws_call are allowed to propagate.
    """
    if not assignids:
        return {}
    result: dict[int, bool] = {}
    for aid in assignids:
        payload = _ws_call(base_url, token, "mod_assign_get_submission_status", assignid=aid)
        result[aid] = parse_submission_status(payload)
    return result


# ---------------------------------------------------------------------------
# Per-school DDL fetch (T3 orchestration glue)
# ---------------------------------------------------------------------------

def moodle_ddls(
    school,
    session: dict | None,
    *,
    include_past: bool = False,
    past_window: datetime.timedelta = DEFAULT_PAST_WINDOW,
    now: datetime.datetime | None = None,
) -> list[dict]:
    """Fetch Moodle DDLs for a single school and return a tagged list of dicts.

    Args:
        school:       A School dataclass instance (must have .id, .moodle_base_url).
        session:      Session dict with 'ws_token' key; pass {} or None if absent.
        include_past: If True, return every assignment regardless of due date.
        past_window:  When include_past is False (default), assignments due within
                      this timedelta before `now` are still kept; anything older
                      is dropped. Defaults to DEFAULT_PAST_WINDOW (15 days). Pass
                      timedelta(0) for the strict "future only" behaviour.
        now:          Reference datetime for the past/future filter.  If None,
                      defaults to datetime.datetime.now(PARIS_TZ).  Provide a
                      fixed value in tests to avoid depending on the wall clock.

    Returns:
        List of dicts, each with keys:
            platform, school, course, name, due, submitted, url, cmid, assignid.

    Raises:
        MoodleAuthError: if ws_token is empty/missing or moodle_base_url is empty.
        MoodleAuthError/MoodleWSError: propagated from _ws_call / fetch_submitted_map.

    Callers must pass the session in; this function does NOT call load_session.
    This function handles a single school; multi-school iteration is T4's job.
    """
    token: str = (session or {}).get("ws_token") or ""
    base: str = school.moodle_base_url or ""

    if not token or not base:
        raise MoodleAuthError(
            t("campus.moodle.missing_token", school=school.id)
        )

    if now is None:
        now = datetime.datetime.now(PARIS_TZ)

    # Fetch and parse all assignments (duedate==0 already skipped by parse_assignments)
    raw_payload = _ws_call(base, token, "mod_assign_get_assignments")
    assignments = parse_assignments(raw_payload, base, tz=PARIS_TZ)

    # Filter by due date. By default keep upcoming assignments plus any that
    # became overdue within past_window; include_past=True keeps everything.
    if include_past:
        survivors = assignments
    else:
        cutoff = now - past_window
        survivors = [a for a in assignments if a["due"] >= cutoff]

    # Fetch submission status only for survivors
    assignids = [a["assignid"] for a in survivors]
    submitted_map = fetch_submitted_map(base, token, assignids)

    # Tag each surviving item with platform, school, submitted
    result: list[dict] = []
    for a in survivors:
        aid = a["assignid"]
        result.append({
            "platform": "Moodle",
            "school": school.id,
            "course": a["course"],
            "name": a["name"],
            "due": a["due"],
            "submitted": submitted_map.get(aid, False),
            "url": a["url"],
            "cmid": a["cmid"],
            "assignid": aid,
        })

    return result
