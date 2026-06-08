"""telecom_agent/campus/auth.py — multi-school SSO login (Playwright).

Pure helpers (URL builder, field map) are import-safe without Playwright;
the browser flow imports playwright lazily inside login_school().
"""
from __future__ import annotations

from urllib.parse import urlparse

from telecom_agent.campus.launch import build_launch_url, parse_launch_token
from telecom_agent.campus.schools import School, school_credentials
from telecom_agent.campus.session import save_session

CERBERE_FIELDS = {"username": "#identifiant", "password": "#mdp"}


class ManualLoginRequired(Exception):
    """Raised when automated login cannot proceed (unexpected page / 2FA)."""


def build_saml_login_url(moodle_base_url: str, saml_idp: str) -> str:
    base = moodle_base_url.rstrip("/")
    return f"{base}/auth/saml2/login.php?idp={saml_idp}&passive=off"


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


def _login_synapses(page, synapses_base_url: str, idp: str) -> None:
    """Complete the SynapseS Shibboleth WAYF so the session cookies are authed.

    Flow (cerbère already authenticated from the Moodle login):
      /login?type=Shib -> SP-eduGAIN WAYF (#idp_select select2 dropdown) ->
      pick the school IdP, submit the GET form via JS (select2 overlays the
      Continuer button) -> SAML auto-chain -> back on the synapses host, authed.
    """
    base = synapses_base_url.rstrip("/")
    host = urlparse(base).netloc
    page.goto(base + "/login?type=Shib", wait_until="domcontentloaded", timeout=60000)
    # WAYF discovery may be skipped if the choice is already remembered.
    if page.query_selector("#idp_select"):
        page.evaluate(
            """(idp) => { const s = document.querySelector('#idp_select');
                 s.value = idp; s.dispatchEvent(new Event('change', {bubbles:true}));
                 s.closest('form').submit(); }""",
            idp,
        )
    page.wait_for_url(f"**{host}/**", timeout=60000)
    page.wait_for_load_state("networkidle", timeout=30000)


def _collect_cookies(context) -> dict:
    """Group Playwright cookies by domain into {domain: {name: value}}."""
    out: dict[str, dict[str, str]] = {}
    for c in context.cookies():
        dom = c["domain"].lstrip(".")
        out.setdefault(dom, {})[c["name"]] = c["value"]
    return out


def login_school(school: School, *, headless: bool = True) -> dict:
    """Drive SSO for one school, persist + return its session dict.

    Returns {"ws_token": str, "cookies": {...}}. Raises ManualLoginRequired
    on an unexpected page. Only sso == "cerbere" is implemented this phase.
    """
    if school.sso != "cerbere":
        raise ManualLoginRequired(
            f"SSO adapter '{school.sso}' for school '{school.id}' not implemented yet"
        )
    if not school.moodle_base_url or not school.moodle_saml_idp:
        raise ManualLoginRequired(f"school '{school.id}' missing moodle base_url/saml_idp")

    username, password = school_credentials(school.id)
    if not username or not password:
        raise ManualLoginRequired(
            f"missing credentials for '{school.id}' "
            f"(set SCHOOL_{school.id.upper().replace('-', '_')}_USERNAME/PASSWORD in .env)"
        )

    from playwright.sync_api import sync_playwright  # lazy

    entry = build_saml_login_url(school.moodle_base_url, school.moodle_saml_idp)
    ws_token = ""
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=headless)
        context = browser.new_context()
        page = context.new_page()

        # 1) SAML entry → cerbère login form
        page.goto(entry, wait_until="domcontentloaded")
        try:
            page.wait_for_selector(CERBERE_FIELDS["username"], timeout=15000)
        except Exception as e:
            raise ManualLoginRequired(
                f"cerbère login form not found for '{school.id}' "
                f"(2FA / page change?): {e}"
            )
        page.fill(CERBERE_FIELDS["username"], username)
        page.fill(CERBERE_FIELDS["password"], password)
        page.press(CERBERE_FIELDS["password"], "Enter")

        # 2) accept the cerbère SAML attribute-release consent (if shown), then
        #    wait until the assertion is POSTed back to the Moodle domain.
        _accept_consent(page)
        try:
            page.wait_for_url("**/moodle.ip-paris.fr/**", timeout=30000)
        except Exception:
            # some IdPs land on a different Moodle host; fall back to networkidle
            page.wait_for_load_state("networkidle")

        # 3) bootstrap a Moodle WS token via the mobile launch endpoint.
        #    Chromium refuses to navigate to the custom moodle:// scheme, so a
        #    page navigation never yields the token. Instead capture launch.php's
        #    own HTTP response and read the moodle://token=... target from its
        #    Location header (the redirect the browser cannot follow). The
        #    request carries the context's authenticated MoodleSession cookie.
        launch = build_launch_url(school.moodle_base_url)
        ws_token = ""
        try:
            with page.expect_response(
                lambda r: "launch.php" in r.url, timeout=15000
            ) as resp_info:
                try:
                    page.goto(launch, wait_until="commit", timeout=15000)
                except Exception:
                    pass  # moodle:// navigation aborts — expected; response already seen
            resp = resp_info.value
            ws_token = parse_launch_token(resp.headers.get("location", ""))
            if not ws_token:
                # diagnostic only (no token/secret): helps decide the next step
                print(f"    debug: launch.php status={resp.status}, "
                      f"has_location={'location' in resp.headers}")
        except Exception as e:
            print(f"    debug: launch token capture failed: {e}")

        # 4) authenticate the SynapseS service (separate Shibboleth WAYF)
        if school.synapses_base_url and school.synapses_saml_idp:
            try:
                _login_synapses(page, school.synapses_base_url, school.synapses_saml_idp)
            except Exception as e:
                print(f"    debug: synapses login skipped: {e}")

        cookies = _collect_cookies(context)
        context.close()
        browser.close()

    save_session(school.id, cookies=cookies, ws_token=ws_token)
    return {"ws_token": ws_token, "cookies": cookies}
