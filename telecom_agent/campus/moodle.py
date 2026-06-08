"""telecom_agent/campus/moodle.py — Moodle Web-Service client + assignment parser."""
from __future__ import annotations

import datetime
from typing import Any

import requests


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
        raise MoodleWSError(str(exc)) from exc

    if isinstance(data, dict) and "exception" in data:
        errorcode = data.get("errorcode", "")
        message = data.get("message", "")
        if errorcode in _AUTH_ERRORCODES:
            raise MoodleAuthError(message)
        raise MoodleWSError(f"{errorcode}: {message}")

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
