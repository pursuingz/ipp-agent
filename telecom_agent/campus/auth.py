"""telecom_agent/campus/auth.py — multi-school SSO login (Playwright).

Pure helpers (URL builder, field map) are import-safe without Playwright;
the browser flow imports playwright lazily inside login_school().
"""
from __future__ import annotations

from contextlib import ExitStack
from datetime import date
from urllib.parse import urlencode, urlparse

from telecom_agent.campus.launch import build_launch_url, parse_launch_token
from telecom_agent.campus.schools import School, school_credentials
from telecom_agent.campus.session import load_session, save_session
from telecom_agent.i18n import t

CERBERE_FIELDS = {"username": "#identifiant", "password": "#mdp"}
SIMPLESAML_FIELDS = {"username": "#username", "password": "#password"}
_LOGIN_FORMS = {
    "cerbere.telecom-paris.fr": CERBERE_FIELDS,
    "idp.telecom-paristech.fr": SIMPLESAML_FIELDS,
}


class ManualLoginRequired(Exception):
    """Raised when automated login cannot proceed (unexpected page / 2FA)."""


def build_saml_login_url(moodle_base_url: str, saml_idp: str) -> str:
    base = moodle_base_url.rstrip("/")
    return f"{base}/auth/saml2/login.php?" + urlencode({"idp": saml_idp, "passive": "off"})


def _https_origin(url: str) -> tuple[str, int] | None:
    try:
        parsed = urlparse(url)
        if (parsed.scheme != "https" or not parsed.hostname
                or parsed.username is not None or parsed.password is not None):
            return None
        return parsed.hostname, 443 if parsed.port is None else parsed.port
    except (TypeError, ValueError):
        return None


def _trusted_login(url: str) -> bool:
    origin = _https_origin(url)
    return bool(origin and origin[1] == 443 and origin[0] in _LOGIN_FORMS)


def _check_login_form(page, fields: dict[str, str], submitter) -> None:
    if not _trusted_login(page.url):
        raise ManualLoginRequired(t("campus.auth.untrusted_login"))
    form = submitter.evaluate(
        """(submitter, fields) => {
            const username = document.querySelector(fields.username);
            const password = document.querySelector(fields.password);
            const form = password?.form;
            return {
                action: submitter.hasAttribute('formaction') ? submitter.formAction : form?.action,
                method: submitter.hasAttribute('formmethod') ? submitter.formMethod : form?.method,
                same_form: !!form && username?.form === form && submitter.form === form
                    && submitter.isConnected && !submitter.matches(':disabled')
                    && ['submit', 'image'].includes(submitter.type)
            };
        }""", fields,
    )
    if (not form.get("same_form") or form.get("method", "").lower() != "post"
            or _https_origin(form.get("action")) != _https_origin(page.url)):
        raise ManualLoginRequired(t("campus.auth.unsafe_form"))


def _submit_login_form(page, username: str, password: str, school_id: str) -> None:
    if not _trusted_login(page.url):
        raise ManualLoginRequired(t("campus.auth.untrusted_login"))
    fields = _LOGIN_FORMS[_https_origin(page.url)[0]]
    try:
        for selector in fields.values():
            page.wait_for_selector(selector, timeout=15000)
    except Exception:
        raise ManualLoginRequired(t("campus.auth.missing_form", school=school_id)) from None
    # Keep one actual submitter: Enter could activate a different default button.
    handle = page.locator(fields["password"]).evaluate_handle(
        """password => Array.from(document.querySelectorAll('button, input')).find(
            button => password.form && button.form === password.form
                && ['submit', 'image'].includes(button.type) && !button.matches(':disabled')
        ) || null"""
    )
    try:
        submitter = handle.as_element()
        if submitter is None:
            raise ManualLoginRequired(t("campus.auth.unsafe_form"))
        _check_login_form(page, fields, submitter)
        page.fill(fields["username"], username)
        _check_login_form(page, fields, submitter)
        page.fill(fields["password"], password)
        _check_login_form(page, fields, submitter)
        submitter.click(timeout=15000)
    finally:
        handle.dispose()


def _at_service(url: str, base: str) -> bool:
    origin = _https_origin(base)
    parsed = urlparse(url)
    return bool(origin and _https_origin(url) == origin
                and not parsed.path.startswith(("/login", "/auth/")))


def _capture_moodle_token(page, base: str) -> str:
    launch = build_launch_url(base)
    expected = urlparse(launch)
    try:
        if not _https_origin(launch):
            raise ValueError("Moodle requires HTTPS")
        # This request shares browser cookies but never follows the moodle:// app redirect.
        response = page.context.request.get(launch, max_redirects=0, timeout=15000)
        try:
            location = response.headers.get("location", "")
            if (response.status in (302, 303) and location.startswith("moodle://")
                    and _https_origin(response.url) == _https_origin(launch)
                    and urlparse(response.url).path == expected.path):
                token = parse_launch_token(location)
                if token:
                    return token
        finally:
            response.dispose()
    except Exception:
        pass
    raise ManualLoginRequired(t("campus.auth.moodle_token_missing"))


def _accept_consent(page, *, timeout: int = 8000) -> bool:
    """Click "Accepter" on the cerbère SAML attribute-release consent page.

    After the password, the IdP may interpose a consent page asking to release
    the user's attributes to the service provider (button
    ``<button name="consent" value="yes">Accepter</button>``).  Until accepted,
    the SAML assertion is never POSTed back and the Moodle session is never
    established (so ``launch.php`` bounces to ``/login`` and no WS token issues).
    Ticks ``#remember`` so a reused context is not re-prompted.  Returns True if
    a consent page was found and accepted, False if none appeared in *timeout*.
    """
    if not _trusted_login(page.url):
        return False
    try:
        page.wait_for_selector("button[name='consent'][value='yes']", timeout=timeout)
    except Exception:
        return False  # no consent page (already remembered / not required)
    try:
        if page.query_selector("#remember"):
            page.check("#remember")
    except Exception:
        pass  # remember is a convenience only
    page.click("button[name='consent'][value='yes']")
    return True


def _login_synapses(page, synapses_base_url: str, idp: str, *,
                    username: str, password: str, timeout: int = 60000) -> bool:
    """Keep the configured WAYF selection; verify an authenticated calendar read."""
    from telecom_agent.campus.synapses import _synapses_get

    base = synapses_base_url.rstrip("/")
    if not _https_origin(base):
        raise ManualLoginRequired(t("campus.auth.synapses_failed"))
    host = urlparse(base).netloc
    page.goto(base + "/login?type=Shib", wait_until="domcontentloaded", timeout=60000)
    # WAYF discovery may be skipped if the choice is already remembered.
    if page.query_selector("#idp_select"):
        selected = page.evaluate(
            """(idp) => { const s = document.querySelector('#idp_select');
                 if (!s || !Array.from(s.options).some(o => o.value === idp)) return false;
                 s.value = idp; s.dispatchEvent(new Event('change', {bubbles:true}));
                 s.closest('form').submit(); return true; }""",
            idp,
        )
        if not selected:
            raise ManualLoginRequired(t("campus.auth.synapses_failed"))
    # A trusted IdP may be only a transparent handoff, not a password challenge.
    try:
        ready = page.wait_for_function(
            """({base, forms}) => {
                if (location.origin === new URL(base).origin
                    && !location.pathname.startsWith('/login')
                    && !location.pathname.startsWith('/auth/')) return 'service';
                const fields = forms[location.origin];
                if (!fields) return false;
                const visible = selector => !!document.querySelector(selector)?.getClientRects().length;
                if (visible(fields.username) && visible(fields.password)) return 'credentials';
                if (visible("button[name='consent'][value='yes']")) return 'consent';
                return false;
            }""",
            arg={"base": base, "forms": {"https://" + host: fields for host, fields in _LOGIN_FORMS.items()}},
            timeout=timeout,
        )
        try:
            state = ready.json_value()
        finally:
            ready.dispose()
    except Exception:
        raise ManualLoginRequired(t("campus.auth.synapses_failed")) from None
    # Moodle and SynapseS can use different IdPs, so a second real challenge is valid.
    if state == "credentials":
        _submit_login_form(page, username, password, "telecom-paris")
    if state in {"credentials", "consent"}:
        _accept_consent(page)
    page.wait_for_url(lambda url: _at_service(url, base), timeout=timeout)
    cookies = _collect_cookies(page.context).get(host, {})
    if cookies:
        today = date.today().isoformat()
        response = _synapses_get(base, cookies, "/calendar/events-fc",
                                 params={"start": today, "end": today})
        if response.status_code == 200 and isinstance(response.json(), list):
            return True
    raise ManualLoginRequired(t("campus.auth.synapses_failed"))


def _collect_cookies(context) -> dict:
    """Group Playwright cookies by domain into {domain: {name: value}}."""
    out: dict[str, dict[str, str]] = {}
    for c in context.cookies():
        dom = c["domain"].lstrip(".")
        out.setdefault(dom, {})[c["name"]] = c["value"]
    return out


def login_school(school: School, *, headless: bool = True) -> dict:
    """Drive SSO for one school, persist + return its session dict.

    A fresh Moodle token is required before replacing the saved session.
    SynapseS status is separate: True, False, or None when not configured.
    """
    if school.sso != "cerbere":
        raise ManualLoginRequired(
            t("campus.auth.unsupported_sso", sso=school.sso, school=school.id)
        )
    if not school.moodle_base_url or not school.moodle_saml_idp:
        raise ManualLoginRequired(t("campus.auth.missing_moodle", school=school.id))

    username, password = school_credentials(school.id)
    if not username or not password:
        raise ManualLoginRequired(
            t("campus.auth.missing_credentials", school=school.id,
              prefix=f"SCHOOL_{school.id.upper().replace('-', '_')}")
        )
    if school.id != "telecom-paris":
        raise ManualLoginRequired(
            t("campus.auth.unsupported_sso", sso=school.sso, school=school.id)
        )

    from playwright.sync_api import sync_playwright  # lazy

    entry = build_saml_login_url(school.moodle_base_url, school.moodle_saml_idp)
    synapses_authenticated = None
    try:
        with sync_playwright() as pw, ExitStack() as cleanup:
            browser = pw.chromium.launch(headless=headless)
            cleanup.callback(browser.close)
            context = browser.new_context()
            cleanup.callback(context.close)
            page = context.new_page()

            page.goto(entry, wait_until="domcontentloaded")
            if not headless:
                print(t("campus.auth.visible_hint"))
            _submit_login_form(page, username, password, school.id)
            _accept_consent(page)
            try:
                page.wait_for_url(lambda url: _at_service(url, school.moodle_base_url),
                                  timeout=30000 if headless else 120000)
            except Exception:
                raise ManualLoginRequired(t("campus.auth.moodle_return_failed")) from None
            ws_token = _capture_moodle_token(page, school.moodle_base_url)

            if school.synapses_base_url and school.synapses_saml_idp:
                try:
                    synapses_authenticated = bool(_login_synapses(
                        page, school.synapses_base_url, school.synapses_saml_idp,
                        username=username, password=password,
                        timeout=60000 if headless else 120000,
                    ))
                except Exception:
                    synapses_authenticated = False
            cookies = _collect_cookies(context)
    except ManualLoginRequired:
        raise
    except Exception:
        # Browser exceptions can contain passwords, cookies or signed SAML query strings.
        raise ManualLoginRequired(t("campus.auth.flow_failed")) from None

    if synapses_authenticated is False:
        # A partial Moodle refresh must not discard a previously usable SynapseS session.
        host = urlparse(school.synapses_base_url).netloc
        previous_session = load_session(school.id)
        previous = previous_session.get("cookies", {}) if isinstance(previous_session, dict) else {}
        cookies.pop(host, None)
        if isinstance(previous, dict) and isinstance(previous.get(host), dict):
            cookies[host] = previous[host]
    save_session(school.id, cookies=cookies, ws_token=ws_token)
    return {"ws_token": ws_token, "cookies": cookies,
            "synapses_authenticated": synapses_authenticated}
