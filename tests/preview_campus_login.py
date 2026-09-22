"""Offline browser check: fake forms, intercepted requests, no real account loading."""
from __future__ import annotations

import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit


def check_form(browser, auth, *, host="idp.telecom-paristech.fr", legacy=False,
               action="", method="post", submit_attrs="", submit_tag="input",
               script="", expected=True, expected_filled=0, missing_submitter=False):
    user_id, password_id = ("identifiant", "mdp") if legacy else ("username", "password")
    context = browser.new_context(service_workers="block", offline=True)
    submissions = []
    submitter = (f'<input id="submit" type="submit" {submit_attrs} value="Login">'
                 if submit_tag == "input" else f'<button id="submit" {submit_attrs}>Login</button>')
    form = (f'<form id="login-form" method="{method}" action="{action}">'
            f'<input id="{user_id}" name="username">'
            f'<input id="{password_id}" name="password" type="password">'
            + ("" if missing_submitter else submitter) + '</form><script>' + script + '</script>')

    def route_request(route):
        request = route.request
        url = urlsplit(request.url)
        payload = parse_qs(request.post_data or "") if request.method == "POST" else parse_qs(url.query)
        if "password" in payload:
            submissions.append((url.hostname, request.method, payload))
        if url.hostname == host and url.path in {"/login", "/submit"}:
            body = ("<script>location.replace('https://moodle.ip-paris.fr/my/')</script>"
                    if "password" in payload else form)
            route.fulfill(status=200, content_type="text/html", body=body)
        elif url.hostname == "moodle.ip-paris.fr" and url.path == "/my/":
            route.fulfill(status=200, content_type="text/html", body="<h1>Fake Moodle</h1>")
        else:
            route.abort()

    try:
        context.route("**/*", route_request)
        page = context.new_page()
        page.goto(f"https://{host}/login")
        rejected = False
        try:
            auth._submit_login_form(page, "fake-browser-user", " fake-browser-password ", "telecom-paris")
        except auth.ManualLoginRequired:
            rejected = True
        if expected:
            assert not rejected, "Valid submission was rejected"
            page.wait_for_url("https://moodle.ip-paris.fr/my/", timeout=3000)
            assert submissions == [(host, "POST", {
                "username": ["fake-browser-user"], "password": [" fake-browser-password "]})], "Unexpected submission"
        else:
            assert rejected, "Unsafe form was not rejected"
            assert not submissions, "Unsafe form submitted credentials"
            assert bool(page.locator(f"#{user_id}").input_value()) == (expected_filled >= 1), "Unexpected username fill"
            assert bool(page.locator(f"#{password_id}").input_value()) == (expected_filled >= 2), "Unexpected password fill"
    finally:
        context.close()


def check_synapses(browser, auth, *, mode, legacy=False):
    from telecom_agent.campus import synapses

    base = "https://synapses.telecom-paris.fr"
    host = "cerbere.telecom-paris.fr" if legacy else "idp.telecom-paristech.fr"
    user_id, password_id = ("identifiant", "mdp") if legacy else ("username", "password")
    context = browser.new_context(service_workers="block", offline=True)
    probes = []
    credential_posts = []
    consent_posts = []
    consent = '<form method="post" action="/consent"><button name="consent" value="yes">Accepter</button></form>'

    def route_request(route):
        request = route.request
        url = urlsplit(request.url)
        if url.hostname == "synapses.telecom-paris.fr" and url.path == "/login":
            body = f"<script>location.replace('https://{host}/handoff')</script>"
        elif url.hostname == host and url.path == "/handoff":
            if mode == "transparent":
                body = f"<script>setTimeout(() => location.replace('{base}/'), 500)</script>"
            elif mode == "consent":
                body = consent
            else:
                body = (f'<form method="post" action="/credentials"><input id="{user_id}" name="username">'
                        f'<input id="{password_id}" type="password" name="password">'
                        '<input type="submit"></form>')
        elif url.hostname == host and url.path == "/credentials" and request.method == "POST":
            credential_posts.append(parse_qs(request.post_data or ""))
            body = consent
        elif url.hostname == host and url.path == "/consent" and request.method == "POST":
            consent_posts.append(True)
            body = f"<script>location.replace('{base}/')</script>"
        elif url.hostname == "synapses.telecom-paris.fr" and url.path == "/":
            route.fulfill(status=200, content_type="text/html", body="<h1>Fake SynapseS</h1>",
                          headers={"Set-Cookie": "ENT-SESSION=fake-browser-session; Path=/; Secure; HttpOnly"})
            return
        else:
            route.abort()
            return
        route.fulfill(status=200, content_type="text/html", body=body)

    def probe(url, cookies, path, **kwargs):
        probes.append((url, cookies, path))
        return SimpleNamespace(status_code=200, json=lambda: [])

    try:
        context.route("**/*", route_request)
        page = context.new_page()
        with patch.object(synapses, "_synapses_get", probe):
            assert auth._login_synapses(page, base, "https://cerbere.telecom-paris.fr/saml2/idp",
                                        username="fake-browser-user", password=" fake-browser-password ",
                                        timeout=3000), "SynapseS handoff failed"
        assert probes == [(base, {"ENT-SESSION": "fake-browser-session"}, "/calendar/events-fc")], "Session not verified"
        assert len(credential_posts) == (1 if mode == "credentials" else 0), "Unexpected credential submission"
        assert len(consent_posts) == (0 if mode == "transparent" else 1), "Unexpected consent submission"
    finally:
        context.close()


def main() -> None:
    root = Path(__file__).resolve().parents[1]
    runtime = Path(tempfile.mkdtemp(prefix=".test_runtime_login_browser_", dir=root))
    for name in list(os.environ):
        if name.startswith(("TELECOM_", "SCHOOL_", "EMAIL_", "OPENAI_", "DEEPSEEK_", "TELEGRAM_", "WECHAT_")):
            del os.environ[name]
    os.environ.update(TELECOM_AGENT_HOME=str(runtime / "home"),
                      TELECOM_AGENT_NO_MIGRATION="1",
                      PYTHON_DOTENV_DISABLED="1",
                      TELECOM_AGENT_REGISTRY=str(runtime / "registry.json"),
                      TELECOM_AGENT_LEGACY_SJTU_HOME=str(runtime / "legacy"))
    sys.path.insert(0, str(root))
    import dotenv
    dotenv.load_dotenv = lambda *args, **kwargs: False
    from playwright.sync_api import sync_playwright
    from telecom_agent.campus import auth
    from telecom_agent.i18n import language_context

    failures = []
    with language_context("en"), sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        try:
            cases = [
                ("current", {}),
                ("legacy", {"host": "cerbere.telecom-paris.fr", "legacy": True}),
                ("wrong-host", {"host": "cas6.imtbs-tsp.eu", "legacy": True, "expected": False}),
                ("wrong-action", {"action": "https://wrong.invalid/login", "expected": False}),
                ("get-form", {"method": "get", "expected": False}),
                ("submit-action-external", {"submit_attrs": 'formaction="https://wrong.invalid/collect"', "expected": False}),
                ("submit-method-get", {"submit_attrs": 'formmethod="get"', "expected": False}),
                ("button-action-external", {"submit_tag": "button", "submit_attrs": 'formaction="https://wrong.invalid/collect"', "expected": False}),
                ("safe-submitter-overrides", {"action": "https://wrong.invalid/collect", "method": "get",
                                               "submit_attrs": 'formaction="/submit" formmethod="post"'}),
                ("missing-submitter", {"missing_submitter": True, "expected": False}),
            ]
            for field, filled in (("username", 1), ("password", 2)):
                for attribute, value in (("formaction", "https://wrong.invalid/collect"), ("formmethod", "get")):
                    script = (f"document.querySelector('#{field}').addEventListener('input', () => "
                              f"document.querySelector('#submit').setAttribute('{attribute}', '{value}'));" )
                    cases.append((f"changed-{attribute}-after-{field}", {
                        "script": script, "expected": False, "expected_filled": filled}))
            cases.append(("same-checked-submitter", {"script": """
                document.querySelector('#password').addEventListener('input', () => {
                    const button = document.createElement('button');
                    button.formAction = 'https://wrong.invalid/collect';
                    button.textContent = 'New default';
                    document.querySelector('form').prepend(button);
                });
            """}))
            for name, options in cases:
                try:
                    check_form(browser, auth, **options)
                    print(name + ": PASS")
                except Exception as error:
                    failures.append(name)
                    print(name + ": FAIL (" + type(error).__name__ + ")")
            for legacy in (False, True):
                for mode in ("transparent", "consent", "credentials"):
                    name = "synapses-" + ("legacy-" if legacy else "current-") + mode
                    try:
                        check_synapses(browser, auth, mode=mode, legacy=legacy)
                        print(name + ": PASS")
                    except Exception as error:
                        failures.append(name)
                        print(name + ": FAIL (" + type(error).__name__ + ")")
        finally:
            browser.close()
    if failures:
        print(f"{len(failures)} offline browser checks failed; exception details withheld.")
        raise SystemExit(1)
    print("21 offline browser checks passed; all page requests fulfilled or aborted, probes mocked.")


if __name__ == "__main__":
    main()
