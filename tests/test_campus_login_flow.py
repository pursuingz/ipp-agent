"""SSO regression tests with fake credentials and no external browser traffic."""
from __future__ import annotations

import base64
from contextlib import contextmanager
from fnmatch import fnmatch
import importlib
import os
import socket
from types import SimpleNamespace

import dotenv
import pytest


MOODLE = "https://moodle.ip-paris.fr"
CURRENT = "https://idp.telecom-paristech.fr/idp/module.php/core/loginuserpass.php"
LEGACY = "https://cerbere.telecom-paris.fr/cas/login"
USERNAME = "test-student"
PASSWORD = " fake-password-not-for-logs ${literal} "
TOKEN = "fake-moodle-token-not-for-logs"


@pytest.fixture
def auth(tmp_path, monkeypatch):
    monkeypatch.setattr(os, "environ", os.environ.copy())
    for key in list(os.environ):
        if key.startswith(("SCHOOL_", "EMAIL_", "OPENAI_", "DEEPSEEK_")):
            monkeypatch.delenv(key)
    home = tmp_path / "runtime"
    home.mkdir()
    monkeypatch.setenv("TELECOM_AGENT_HOME", str(home))
    monkeypatch.setenv("TELECOM_AGENT_NO_MIGRATION", "1")
    monkeypatch.setenv("PYTHON_DOTENV_DISABLED", "1")
    monkeypatch.setattr(dotenv, "load_dotenv", lambda *a, **k: False)
    from telecom_agent import paths
    monkeypatch.setattr(paths, "DATA_DIR", home)
    monkeypatch.setattr(paths, "CONFIG_PATH", home / "config.json")
    monkeypatch.setattr(paths, "ENV_PATH", home / ".env")
    monkeypatch.setenv("SCHOOL_TELECOM_PARIS_USERNAME", USERNAME)
    monkeypatch.setenv("SCHOOL_TELECOM_PARIS_PASSWORD", PASSWORD)

    def no_network(*args, **kwargs):
        pytest.fail("SSO tests must never contact real services")

    monkeypatch.setattr(socket.socket, "connect", no_network)
    monkeypatch.setattr(socket.socket, "connect_ex", no_network)
    module = importlib.import_module("telecom_agent.campus.auth")
    from telecom_agent.i18n import language_context
    with language_context("en"):
        yield module


def school(*, synapses=True):
    from telecom_agent.campus.schools import School
    return School(
        "telecom-paris", True, 1, "cerbere", MOODLE,
        "f607987e0e3724673e8a34118d96dae5",
        "https://synapses.telecom-paris.fr" if synapses else None,
        "https://cerbere.telecom-paris.fr/saml2/idp" if synapses else None,
    )


class Submitter:
    def __init__(self, page, *, action=None, method=None):
        self.page = page
        self.action = action
        self.method = method
        self.attached = True
        self.disposed = False

    def as_element(self):
        return self if self.page.has_submitter else None

    def evaluate(self, script, fields):
        return {**self.page.form,
                "action": self.page.form["action"] if self.action is None else self.action,
                "method": self.page.form["method"] if self.method is None else self.method,
                "same_form": self.page.form["same_form"] and self.attached}

    def click(self, **kwargs):
        assert self.attached
        self.page.clicked.append(self)
        self.page.submitted()

    def dispose(self):
        self.disposed = True


class Page:
    def __init__(self, *, current=True, url=None, action=None, same_form=True,
                 method="post", reaches_moodle=True, token=TOKEN):
        self.entry_url = url or (CURRENT if current else LEGACY)
        self.url = self.entry_url + "?AuthState=fake-state-not-for-logs"
        self.fields = {"#username", "#password"} if current else {"#identifiant", "#mdp"}
        self.form = {"action": action or self.entry_url, "method": method, "same_form": same_form}
        self.reaches_moodle = reaches_moodle
        self.token = token
        self.filled = []
        self.pressed = []
        self.clicked = []
        self.has_submitter = True
        self.submitter = Submitter(self)
        self.after_fill = None
        self.waits = []
        self.navigate_after_username = None
        self.launch_response_url = MOODLE + "/admin/tool/mobile/launch.php?passport=fake"

    def goto(self, url, **kwargs):
        if "/auth/saml2/login.php" in url:
            self.url = self.entry_url + "?AuthState=fake-state-not-for-logs"
        elif "/admin/tool/mobile/launch.php" in url:
            self.url = url
            raise RuntimeError("Expected browser rejection of moodle:// scheme")
        else:
            self.url = url

    def wait_for_selector(self, selector, **kwargs):
        if selector not in self.fields:
            raise TimeoutError("Selector absent; AuthState=fake-state-not-for-logs")

    def locator(self, selector):
        assert selector in self.fields
        return SimpleNamespace(evaluate=lambda *args: dict(self.form),
                               evaluate_handle=lambda *args: self.submitter)

    def fill(self, selector, value):
        assert selector in self.fields
        self.filled.append((selector, value))
        if selector in {"#username", "#identifiant"} and self.navigate_after_username:
            self.url = self.navigate_after_username
        if self.after_fill:
            self.after_fill(selector)

    def press(self, selector, key):
        self.pressed.append((selector, key))
        self.submitted()

    def submitted(self):
        if self.reaches_moodle:
            self.url = MOODLE + "/my/"

    def wait_for_url(self, matcher, **kwargs):
        self.waits.append(kwargs)
        if not (matcher(self.url) if callable(matcher) else fnmatch(self.url, matcher)):
            raise TimeoutError("SAML request with fake-state-not-for-logs and " + PASSWORD)

    def wait_for_load_state(self, *args, **kwargs):
        pass

    def query_selector(self, selector):
        return None

def install_browser(monkeypatch, auth, page, *, synapses_error=False):
    from playwright import sync_api

    context = SimpleNamespace(
        new_page=lambda: page, closed=False,
        cookies=lambda: [{"domain": "moodle.ip-paris.fr", "name": "MoodleSession", "value": "fake-cookie"}],
    )

    def get_token(url, **kwargs):
        assert url.startswith(MOODLE + "/admin/tool/mobile/launch.php?")
        assert kwargs["max_redirects"] == 0
        raw = base64.b64encode(("passport:::" + page.token + ":::end").encode()).decode()
        return SimpleNamespace(url=page.launch_response_url, status=303,
                               headers={"location": "moodle://token=" + raw} if page.token else {},
                               dispose=lambda: None)

    context.request = SimpleNamespace(get=get_token)
    context.close = lambda: setattr(context, "closed", True)
    page.context = context
    browser = SimpleNamespace(new_context=lambda: context, closed=False)
    browser.close = lambda: setattr(browser, "closed", True)

    @contextmanager
    def playwright():
        yield SimpleNamespace(chromium=SimpleNamespace(launch=lambda **kwargs: browser))

    monkeypatch.setattr(sync_api, "sync_playwright", playwright)

    def synapses(*args, **kwargs):
        if synapses_error:
            raise TimeoutError("AuthState=fake-state-not-for-logs " + PASSWORD)
        return True

    monkeypatch.setattr(auth, "_login_synapses", synapses)
    return browser, context


@pytest.mark.parametrize("current", [True, False])
def test_known_login_forms_preserve_password_and_save_token(auth, monkeypatch, current, capsys):
    page = Page(current=current)
    browser, context = install_browser(monkeypatch, auth, page)
    result = auth.login_school(school())
    assert page.filled == [("#username" if current else "#identifiant", USERNAME),
                           ("#password" if current else "#mdp", PASSWORD)]
    assert result["ws_token"] == TOKEN
    assert result["synapses_authenticated"] is True
    from telecom_agent.campus.session import load_session
    assert load_session("telecom-paris")["ws_token"] == TOKEN
    assert browser.closed and context.closed
    output = capsys.readouterr().out
    assert TOKEN not in output and PASSWORD not in output and "fake-state-not-for-logs" not in output


@pytest.mark.parametrize("url", [
    "https://cas6.imtbs-tsp.eu/cas/login",
    "http://cerbere.telecom-paris.fr/cas/login",
    "https://cerbere.telecom-paris.fr.evil.invalid/login",
    "https://cerbere.telecom-paris.fr:8443/login",
    "https://cerbere.telecom-paris.fr:0/login",
    "https://fake-user@cerbere.telecom-paris.fr/login",
])
def test_wrong_login_origin_never_receives_credentials(auth, monkeypatch, url, capsys):
    page = Page(current=False, url=url)
    browser, context = install_browser(monkeypatch, auth, page)
    with pytest.raises(auth.ManualLoginRequired) as error:
        auth.login_school(school())
    assert page.filled == [] and page.pressed == []
    assert browser.closed and context.closed
    assert "fake-state-not-for-logs" not in str(error.value) + capsys.readouterr().out


@pytest.mark.parametrize("kwargs", [
    {"action": "https://cas6.imtbs-tsp.eu/cas/login"},
    {"action": "http://cerbere.telecom-paris.fr/login"},
    {"same_form": False},
    {"method": "get"},
])
def test_wrong_form_destination_never_receives_credentials(auth, monkeypatch, kwargs):
    page = Page(current=False, **kwargs)
    install_browser(monkeypatch, auth, page)
    with pytest.raises(auth.ManualLoginRequired):
        auth.login_school(school())
    assert page.filled == [] and page.pressed == []


def test_rechecks_origin_before_password(auth, monkeypatch):
    page = Page(current=False)
    page.navigate_after_username = "https://cas6.imtbs-tsp.eu/cas/login"
    install_browser(monkeypatch, auth, page)
    with pytest.raises(auth.ManualLoginRequired):
        auth.login_school(school())
    assert page.filled == [("#identifiant", USERNAME)]
    assert page.pressed == []


@pytest.mark.parametrize("current", [True, False])
@pytest.mark.parametrize("override", ["action", "method"])
def test_submitter_overrides_are_checked_before_any_credentials(auth, current, override):
    page = Page(current=current)
    setattr(page.submitter, override, "https://untrusted.invalid/collect" if override == "action" else "get")
    with pytest.raises(auth.ManualLoginRequired):
        auth._submit_login_form(page, USERNAME, PASSWORD, "telecom-paris")
    assert page.filled == []
    assert page.clicked == [] and page.pressed == []


@pytest.mark.parametrize("stage", ["username", "password"])
@pytest.mark.parametrize("override", ["action", "method", "detached"])
def test_submitter_rechecked_before_password_and_submission(auth, stage, override):
    page = Page()

    def change(selector):
        if selector != "#" + stage:
            return
        if override == "detached":
            page.submitter.attached = False
        else:
            setattr(page.submitter, override, "https://untrusted.invalid/collect" if override == "action" else "get")

    page.after_fill = change
    with pytest.raises(auth.ManualLoginRequired):
        auth._submit_login_form(page, USERNAME, PASSWORD, "telecom-paris")
    assert [selector for selector, _ in page.filled] == (
        ["#username"] if stage == "username" else ["#username", "#password"])
    assert page.clicked == [] and page.pressed == []


def test_missing_submitter_never_falls_back_to_enter(auth):
    page = Page()
    page.has_submitter = False
    with pytest.raises(auth.ManualLoginRequired):
        auth._submit_login_form(page, USERNAME, PASSWORD, "telecom-paris")
    assert page.filled == [] and page.pressed == []


def test_submission_uses_the_checked_button_even_if_default_changes(auth):
    page = Page()
    checked = page.submitter

    def insert_default(selector):
        if selector == "#password":
            page.submitter = Submitter(page, action="https://untrusted.invalid/collect")

    page.after_fill = insert_default
    auth._submit_login_form(page, USERNAME, PASSWORD, "telecom-paris")
    assert page.clicked == [checked]
    assert page.pressed == []
    assert checked.disposed


@pytest.mark.parametrize("failure", ["no_return", "no_token", "wrong_response", "missing_form"])
def test_failed_login_preserves_previous_session_and_cleans_up(auth, monkeypatch, failure, capsys):
    from telecom_agent import paths
    from telecom_agent.campus.session import save_session
    save_session("telecom-paris", {"old.invalid": {"session": "fake-old"}}, "fake-old-token")
    path = paths.DATA_DIR / "sessions" / "telecom-paris.json"
    before = path.read_bytes()
    page = Page(current=False, reaches_moodle=failure != "no_return", token="" if failure == "no_token" else TOKEN)
    if failure == "wrong_response":
        page.launch_response_url = "https://untrusted.invalid/launch.php"
    if failure == "missing_form":
        page.fields = set()
    browser, context = install_browser(monkeypatch, auth, page)
    with pytest.raises(auth.ManualLoginRequired) as error:
        auth.login_school(school())
    assert path.read_bytes() == before
    assert browser.closed and context.closed
    output = str(error.value) + capsys.readouterr().out
    assert PASSWORD not in output and "fake-state-not-for-logs" not in output


def test_synapses_failure_is_partial_not_full_success(auth, monkeypatch, capsys):
    page = Page(current=False)
    install_browser(monkeypatch, auth, page, synapses_error=True)
    result = auth.login_school(school())
    assert result["ws_token"] == TOKEN
    assert result["synapses_authenticated"] is False
    assert PASSWORD not in capsys.readouterr().out


def test_unconfigured_synapses_is_not_reported_as_verified(auth, monkeypatch):
    page = Page(current=False)
    install_browser(monkeypatch, auth, page)
    result = auth.login_school(school(synapses=False))
    assert result["synapses_authenticated"] is None


def test_visible_login_gives_time_to_complete_extra_steps(auth, monkeypatch):
    page = Page(current=False)
    install_browser(monkeypatch, auth, page)
    auth.login_school(school(), headless=False)
    assert any(wait.get("timeout", 0) >= 120000 for wait in page.waits)


class SynapsesPage(Page):
    def __init__(self, *, current=True, has_idp=True, login_url=None, mode="credentials"):
        super().__init__(current=current, url=login_url)
        self.has_idp = has_idp
        self.context = SimpleNamespace(cookies=lambda: [
            {"domain": "synapses.telecom-paris.fr", "name": "ENT-SESSION", "value": "fake-session"}])
        self.selected_idp = None
        self.mode = mode
        self.state_waits = []
        if mode != "credentials":
            self.fields = set()

    def goto(self, url, **kwargs):
        self.url = "https://discovery.invalid/wayf"

    def query_selector(self, selector):
        return object() if selector == "#idp_select" and "discovery.invalid" in self.url else None

    def evaluate(self, script, idp):
        if not self.has_idp:
            return False
        self.selected_idp = idp
        self.url = self.entry_url
        return True

    def submitted(self):
        self.url = "https://synapses.telecom-paris.fr/"

    def wait_for_function(self, script, *, arg, timeout):
        self.state_waits.append(timeout)
        if self.mode == "stalled":
            raise TimeoutError("Synthetic SAML handoff timeout")
        if self.mode == "transparent":
            self.url = "https://synapses.telecom-paris.fr/"
        state = "service" if self.url == "https://synapses.telecom-paris.fr/" else (
            "consent" if self.mode == "consent" else "credentials")
        return SimpleNamespace(json_value=lambda: state, dispose=lambda: None)

    def wait_for_selector(self, selector, **kwargs):
        if self.mode == "consent" and selector == "button[name='consent'][value='yes']":
            return
        super().wait_for_selector(selector, **kwargs)

    def click(self, selector):
        assert selector == "button[name='consent'][value='yes']"
        self.clicked.append("consent")
        self.submitted()


@pytest.mark.parametrize("current", [True, False])
def test_synapses_can_request_a_second_trusted_login(auth, monkeypatch, current):
    from telecom_agent.campus import synapses
    page = SynapsesPage(current=current)
    calls = []

    def get(base, cookies, path, **kwargs):
        calls.append((base, cookies, path))
        return SimpleNamespace(status_code=200, json=lambda: [])

    monkeypatch.setattr(synapses, "_synapses_get", get)
    assert auth._login_synapses(page, "https://synapses.telecom-paris.fr",
                                "https://cerbere.telecom-paris.fr/saml2/idp",
                                username=USERNAME, password=PASSWORD) is True
    assert page.filled[-1][1] == PASSWORD
    assert page.selected_idp == "https://cerbere.telecom-paris.fr/saml2/idp"
    assert calls == [("https://synapses.telecom-paris.fr", {"ENT-SESSION": "fake-session"}, "/calendar/events-fc")]


@pytest.mark.parametrize("current", [True, False])
@pytest.mark.parametrize("mode", ["transparent", "consent"])
def test_synapses_handoff_without_credentials_is_verified(auth, monkeypatch, current, mode):
    from telecom_agent.campus import synapses

    page = SynapsesPage(current=current, mode=mode)
    calls = []

    def get(base, cookies, path, **kwargs):
        calls.append((base, cookies, path))
        return SimpleNamespace(status_code=200, json=lambda: [])

    monkeypatch.setattr(synapses, "_synapses_get", get)
    assert auth._login_synapses(page, "https://synapses.telecom-paris.fr", "configured-idp",
                               username=USERNAME, password=PASSWORD, timeout=1500) is True
    assert page.filled == [] and page.pressed == []
    assert page.clicked == (["consent"] if mode == "consent" else [])
    assert calls == [("https://synapses.telecom-paris.fr", {"ENT-SESSION": "fake-session"}, "/calendar/events-fc")]
    assert all(0 < timeout <= 1500 for timeout in page.state_waits)


def test_synapses_handoff_timeout_does_not_probe_or_fill(auth, monkeypatch):
    from telecom_agent.campus import synapses

    page = SynapsesPage(mode="stalled")
    calls = []
    monkeypatch.setattr(synapses, "_synapses_get", lambda *a, **k: calls.append("probe"))
    with pytest.raises(auth.ManualLoginRequired):
        auth._login_synapses(page, "https://synapses.telecom-paris.fr", "configured-idp",
                             username=USERNAME, password=PASSWORD, timeout=500)
    assert not calls and not page.filled and not page.clicked


def test_synapses_missing_configured_idp_does_not_select_another_school(auth, monkeypatch):
    page = SynapsesPage(has_idp=False)
    with pytest.raises(auth.ManualLoginRequired):
        auth._login_synapses(page, "https://synapses.telecom-paris.fr", "configured-idp",
                             username=USERNAME, password=PASSWORD)
    assert page.filled == [] and page.selected_idp is None


@pytest.mark.parametrize("status,payload", [(302, []), (500, []), (200, {"error": "not logged in"}), (200, "login HTML")])
def test_synapses_return_url_alone_is_not_success(auth, monkeypatch, status, payload):
    from telecom_agent.campus import synapses
    page = SynapsesPage()
    monkeypatch.setattr(synapses, "_synapses_get", lambda *a, **k:
                        SimpleNamespace(status_code=status, json=lambda: payload))
    with pytest.raises(auth.ManualLoginRequired):
        auth._login_synapses(page, "https://synapses.telecom-paris.fr", "configured-idp",
                             username=USERNAME, password=PASSWORD)


@pytest.mark.parametrize("token,synapses,code", [(TOKEN, True, 0), (TOKEN, False, 1), (TOKEN, None, 0), ("", False, 1)])
def test_cli_reports_partial_login_without_claiming_complete_success(auth, monkeypatch, capsys, token, synapses, code):
    from telecom_agent import cli
    monkeypatch.setattr(cli.cfg, "enabled_schools", lambda: [school(synapses=synapses is not None)])
    monkeypatch.setattr(auth, "login_school", lambda *a, **k: {
        "ws_token": token, "cookies": {"moodle.ip-paris.fr": {}}, "synapses_authenticated": synapses})
    assert cli._cmd_login(SimpleNamespace(school=None, show=False)) == code
    out = capsys.readouterr().out
    assert TOKEN not in out and PASSWORD not in out
    assert "Moodle" in out
    if synapses is False:
        assert "SynapseS" in out and "not verified" in out.lower()


def test_cli_does_not_launch_browser_when_repair_is_declined(auth, monkeypatch):
    from telecom_agent import cli
    from telecom_agent.campus import setup_flow
    monkeypatch.setattr(cli.cfg, "enabled_schools", lambda: [school()])
    monkeypatch.setattr(setup_flow, "prepare_school_login", lambda *a, **k: None)
    calls = []
    monkeypatch.setattr(auth, "login_school", lambda *a, **k: calls.append("login"))
    assert cli._cmd_login(SimpleNamespace(school=None, show=False)) == 1
    assert calls == []


def test_partial_login_preserves_old_synapses_cookies(auth, monkeypatch):
    from telecom_agent.campus.session import load_session, save_session
    save_session("telecom-paris", {"synapses.telecom-paris.fr": {"ENT-SESSION": "fake-old-session"}}, "fake-old-token")
    page = Page(current=False)
    install_browser(monkeypatch, auth, page, synapses_error=True)
    result = auth.login_school(school())
    saved = load_session("telecom-paris")
    assert saved["ws_token"] == TOKEN
    assert saved["cookies"]["synapses.telecom-paris.fr"] == {"ENT-SESSION": "fake-old-session"}
    assert result["synapses_authenticated"] is False


def test_partial_login_ignores_non_object_previous_session(auth, monkeypatch):
    from telecom_agent import paths
    from telecom_agent.campus.session import load_session, save_session

    save_session("telecom-paris", {}, "fake-old-token")
    paths.atomic_write_json(paths.DATA_DIR / "sessions" / "telecom-paris.json", [])
    page = Page(current=False)
    install_browser(monkeypatch, auth, page, synapses_error=True)
    result = auth.login_school(school())
    assert result["ws_token"] == TOKEN
    assert result["synapses_authenticated"] is False
    assert "synapses.telecom-paris.fr" not in result["cookies"]
    assert load_session("telecom-paris")["ws_token"] == TOKEN


def test_moodle_launch_uses_context_cookies_without_following_app_redirect(auth):
    raw = base64.b64encode(("passport:::" + TOKEN + ":::end").encode()).decode()
    calls = []
    response = SimpleNamespace(status=303,
                               url=MOODLE + "/admin/tool/mobile/launch.php",
                               headers={"location": "moodle://token=" + raw}, disposed=False)
    response.dispose = lambda: setattr(response, "disposed", True)

    def get(url, **kwargs):
        calls.append((url, kwargs))
        return response

    page = SimpleNamespace(context=SimpleNamespace(request=SimpleNamespace(get=get)))
    assert auth._capture_moodle_token(page, MOODLE) == TOKEN
    assert len(calls) == 1
    assert calls[0][0].startswith(MOODLE + "/admin/tool/mobile/launch.php?")
    assert calls[0][1]["max_redirects"] == 0
    assert response.disposed
