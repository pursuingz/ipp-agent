"""telecom_agent/campus/grades.py — multi-school SynapseS grades aggregator (T3)."""
from __future__ import annotations

from typing import TYPE_CHECKING

from telecom_agent.campus.session import load_session
from telecom_agent.i18n import t
from telecom_agent.campus.synapses import (
    SynapsesAuthError,
    SynapsesError,
    synapses_grades,
)

if TYPE_CHECKING:
    from telecom_agent.campus.schools import School


def collect_grades(schools=None) -> list[dict]:
    """Collect SynapseS grade rows from all enabled schools (no sort).

    Args:
        schools: Iterable of School instances to query.  If None, the list is
                 obtained from cfg.enabled_schools() (ConfigStore singleton),
                 already priority-sorted.  Pass an explicit list for testability.

    Returns:
        Flat list of grade dicts (the synapses_grades contract, tagged with
        platform="SynapseS" and school=<id>) in school + table order.  Grades
        have no natural sort key, so the union is NOT sorted.

    Per-school errors (SynapsesAuthError, SynapsesError) are caught and logged to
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
            items = synapses_grades(school, session)
            accumulated.extend(items)
        except (SynapsesAuthError, SynapsesError) as exc:
            print(t("campus.aggregate.skipping", service="grades", school=school.id, details=str(exc)))
            continue

    return accumulated
