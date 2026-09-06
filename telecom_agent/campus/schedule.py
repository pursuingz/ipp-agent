"""telecom_agent/campus/schedule.py — multi-school SynapseS schedule aggregator (T2)."""
from __future__ import annotations

import datetime
from datetime import timedelta
from typing import TYPE_CHECKING

from telecom_agent.campus.session import load_session
from telecom_agent.i18n import t
from telecom_agent.campus.synapses import (
    PARIS_TZ,
    SynapsesAuthError,
    SynapsesError,
    synapses_schedule,
)

if TYPE_CHECKING:
    from telecom_agent.campus.schools import School


def collect_schedule(schools=None, *, start=None, end=None) -> list[dict]:
    """Collect SynapseS class schedules from all enabled schools, sorted by start.

    Args:
        schools: Iterable of School instances to query.  If None, the list is
                 obtained from cfg.enabled_schools() (ConfigStore singleton).
                 Pass an explicit list for testability.
        start:   datetime.date window start (inclusive).  Defaults to the Monday
                 of the current ISO week in Europe/Paris when None.
        end:     datetime.date window end (inclusive).  Defaults to the Sunday
                 of the current ISO week in Europe/Paris when None.

    Returns:
        Flat list of event dicts (the synapses_schedule contract, tagged with
        platform="SynapseS" and school=<id>) sorted ascending by start.

    Per-school errors (SynapsesAuthError, SynapsesError) are caught and logged to
    stdout; a failing school never aborts the remaining schools.
    """
    if schools is None:
        # Lazy import to avoid a potential config↔campus import cycle.
        from telecom_agent.config import cfg
        schools = cfg.enabled_schools()

    if start is None or end is None:
        today = datetime.datetime.now(PARIS_TZ).date()
        monday = today - timedelta(days=today.weekday())
        if start is None:
            start = monday
        if end is None:
            end = monday + timedelta(days=6)  # Sunday

    accumulated: list[dict] = []

    for school in schools:
        try:
            session = load_session(school.id)
            items = synapses_schedule(school, session, start=start, end=end)
            accumulated.extend(items)
        except (SynapsesAuthError, SynapsesError) as exc:
            print(t("campus.aggregate.skipping", service="schedule", school=school.id, details=str(exc)))
            continue

    accumulated.sort(key=lambda x: x["start"])
    return accumulated
