"""Phase 5.1 — the setup wizard only routes to agent + playwright on the
Télécom fork; the SJTU steps (jAccount/MOOC/Canvas/cookies/launchd) are gone.

These guard `SetupConversation.next_step`. We build the instance via __new__ to
skip __init__ side effects and set only the attributes next_step reads.
"""
from types import SimpleNamespace

from telecom_agent.setup_wizard import SetupConversation


def _conv():
    c = SetupConversation.__new__(SetupConversation)
    c.skipped_steps = set()
    c.args = SimpleNamespace(skip_playwright_install=False)
    return c


def test_next_step_agent_when_unconfigured():
    c = _conv()
    assert c.next_step({"agent": {"configured": False}}, {"ok": True}) == "agent"


def test_next_step_playwright_when_chromium_missing():
    c = _conv()
    assert c.next_step({"agent": {"configured": True}}, {"ok": False}) == "playwright"


def test_next_step_none_when_llm_and_chromium_ready():
    # Regression guard: with LLM + Chromium ready, the wizard is done. It must
    # NOT return jaccount / mooc / canvas / cookies / launchd.
    c = _conv()
    assert c.next_step({"agent": {"configured": True}}, {"ok": True}) is None


def test_next_step_ignores_sjtu_status_keys():
    # next_step must not read SJTU keys: a status dict without them must not raise.
    c = _conv()
    assert c.next_step({"agent": {"configured": True}}, {"ok": True}) is None
