"""Regression tests for the conversational setup step ordering."""
from types import SimpleNamespace

import pytest

from telecom_agent.setup_wizard import SetupConversation


_CREDENTIAL_ENV_VARS = (
    "SCHOOL_TELECOM_PARIS_USERNAME",
    "SCHOOL_TELECOM_PARIS_PASSWORD",
    "EMAIL_USERNAME",
    "EMAIL_PASSWORD",
)


@pytest.fixture(autouse=True)
def _clear_credential_env(monkeypatch):
    for name in _CREDENTIAL_ENV_VARS:
        monkeypatch.delenv(name, raising=False)


def _conv():
    c = SetupConversation.__new__(SetupConversation)
    c.skipped_steps = set()
    c.additional_schools_done = True
    c.args = SimpleNamespace(skip_playwright_install=False)
    return c


def _set_school_credentials(monkeypatch):
    monkeypatch.setenv("SCHOOL_TELECOM_PARIS_USERNAME", "student-26")
    monkeypatch.setenv("SCHOOL_TELECOM_PARIS_PASSWORD", "school-password")


def test_next_step_agent_when_unconfigured_even_with_other_gaps():
    c = _conv()
    assert c.next_step({"agent": {"configured": False}}, {"ok": False}) == "agent"


def test_skipped_agent_advances_to_telecom_account():
    c = _conv()
    c.skipped_steps.add("agent")

    assert c.next_step({"agent": {"configured": False}}, {"ok": True}) == "telecom_account"


@pytest.mark.parametrize(
    ("school_username", "school_password"),
    [
        ("", ""),
        ("student-26", ""),
        ("", "school-password"),
        ("   ", "school-password"),
        ("student-26", "\t "),
    ],
)
def test_next_step_telecom_account_when_school_credentials_incomplete(
    monkeypatch, school_username, school_password
):
    monkeypatch.setenv("SCHOOL_TELECOM_PARIS_USERNAME", school_username)
    monkeypatch.setenv("SCHOOL_TELECOM_PARIS_PASSWORD", school_password)

    c = _conv()
    assert c.next_step({"agent": {"configured": True}}, {"ok": True}) == "telecom_account"


@pytest.mark.parametrize(
    ("email_username", "email_password"),
    [
        (None, None),
        ("student@telecom-paris.fr", None),
        (None, "email-password"),
    ],
)
def test_telecom_creds_complete_ignores_optional_email(
    monkeypatch, email_username, email_password
):
    _set_school_credentials(monkeypatch)
    if email_username is not None:
        monkeypatch.setenv("EMAIL_USERNAME", email_username)
    if email_password is not None:
        monkeypatch.setenv("EMAIL_PASSWORD", email_password)

    assert _conv()._telecom_creds_complete() is True


def test_next_step_playwright_when_school_credentials_complete(monkeypatch):
    _set_school_credentials(monkeypatch)
    c = _conv()
    assert c.next_step({"agent": {"configured": True}}, {"ok": False}) == "playwright"


def test_next_step_none_when_llm_school_credentials_and_chromium_ready(monkeypatch):
    _set_school_credentials(monkeypatch)
    c = _conv()
    assert c.next_step({"agent": {"configured": True}}, {"ok": True}) is None


def test_additional_schools_offered_after_primary_account_before_browser(monkeypatch):
    _set_school_credentials(monkeypatch)
    c = _conv()
    c.additional_schools_done = False
    assert c.next_step({"agent": {"configured": True}}, {"ok": False}) == "other_schools"


@pytest.mark.parametrize(
    ("chromium_ok", "expected"),
    [
        (False, "playwright"),
        (True, None),
    ],
)
def test_skipped_telecom_account_advances_without_credentials(chromium_ok, expected):
    c = _conv()
    c.skipped_steps.add("telecom_account")

    assert c.next_step({"agent": {"configured": True}}, {"ok": chromium_ok}) == expected


def test_skipped_playwright_finishes_when_chromium_missing(monkeypatch):
    _set_school_credentials(monkeypatch)
    c = _conv()
    c.skipped_steps.add("playwright")

    assert c.next_step({"agent": {"configured": True}}, {"ok": False}) is None


def test_skip_playwright_install_flag_finishes_when_chromium_missing(monkeypatch):
    _set_school_credentials(monkeypatch)
    c = _conv()
    c.args.skip_playwright_install = True

    assert c.next_step({"agent": {"configured": True}}, {"ok": False}) is None


def test_next_step_ignores_sjtu_status_keys(monkeypatch):
    _set_school_credentials(monkeypatch)
    c = _conv()
    status = {
        "agent": {"configured": True},
        "jaccount": {"has_credentials": False},
        "mooc": {"has_credentials": False},
        "canvas": {"has_token": False},
        "cookies": {"complete": False},
        "launchd": {"all_present": False},
    }

    assert c.next_step(status, {"ok": True}) is None
