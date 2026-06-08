"""telecom_agent/campus/ddl.py — multi-school DDL aggregator (T4)."""
from __future__ import annotations

from typing import TYPE_CHECKING

from telecom_agent.campus.moodle import MoodleAuthError, MoodleWSError, moodle_ddls
from telecom_agent.campus.session import load_session

if TYPE_CHECKING:
    from telecom_agent.campus.schools import School


def collect_ddls(schools=None, *, include_past: bool = False) -> list[dict]:
    """Collect Moodle DDLs from all enabled schools and return them sorted by due.

    Args:
        schools:      Iterable of School instances to query.  If None, the list
                      is obtained from cfg.enabled_schools() (ConfigStore singleton).
                      Pass an explicit list for testability.
        include_past: Forwarded verbatim to moodle_ddls(); False by default.

    Returns:
        Flat list of DDL dicts (keys: platform, school, course, name, due,
        submitted, url, cmid, assignid) sorted ascending by due datetime.

    Per-school errors (MoodleAuthError, MoodleWSError) are caught and logged to
    stdout; a failing school never aborts the remaining schools.
    """
    if schools is None:
        # Lazy import to avoid a potential config↔campus import cycle.
        from telecom_agent.config import cfg
        schools = cfg.enabled_schools()

    accumulated: list[dict] = []

    for school in schools:
        try:
            session = load_session(school.id)
            items = moodle_ddls(school, session, include_past=include_past)
            accumulated.extend(items)
        except (MoodleAuthError, MoodleWSError) as exc:
            print(f"[ddl] skipping '{school.id}': {exc}")
            continue

    accumulated.sort(key=lambda x: x["due"])
    return accumulated
