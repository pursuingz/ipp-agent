"""Phase 6 — the shared date-context injected into the system prompt is the
Télécom (Europe/Paris) one, with no SJTU semester (xnm/xqm) / query_grades math.
"""
from telecom_agent.agent import build_date_context


def test_build_date_context_is_paris():
    ctx = build_date_context()
    assert "Europe/Paris" in ctx


def test_build_date_context_has_no_sjtu_residue():
    ctx = build_date_context()
    for forbidden in ("学期", "xnm", "xqm", "query_grades"):
        assert forbidden not in ctx, f"SJTU residue leaked into date context: {forbidden!r}"
