# Phase 2 — Multi-School Login Foundation — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: use superpowers:subagent-driven-development (one fresh subagent per task, review between) to implement this plan. Steps use checkbox (`- [ ]`) tracking.

**Goal:** Build the multi-school authentication foundation: a `School` registry in config, per-school credentials in `.env`, a `telecom_agent/campus/` package with per-school session/token persistence, a Moodle SSO-launch token parser, and a Playwright **cerbère** login adapter wired to `telecom-agent login`. After this phase, the user can authenticate to any enabled school and obtain a Moodle Web Service token + Moodle/SynapseS session cookies — the prerequisite for Phase 3 (Moodle DDL) and Phase 4 (SynapseS).

**Architecture:** A typed `School` registry read from `config.json["schools"]` (id, enabled, priority, sso, moodle{base_url, saml_idp}, synapses{base_url}); per-school credentials resolved from `.env` (`SCHOOL_<ID>_USERNAME/PASSWORD`); a `campus/` package collecting `auth.py` (login adapters), `session.py` (per-school cookie+token store), and a pure `launch.py` token parser. The cerbère adapter reuses the existing `login.py` Playwright skeleton (`ManualLoginRequired`, SSO drive, cookie collection) but fills `#identifiant`/`#mdp` instead of jAccount, then visits Moodle's mobile launch endpoint to extract a WS token and visits each school's SynapseS to seed its session cookies.

**Tech stack:** Python 3.10+, pytest, Playwright (login only — lazily imported so config/parser tests run without it), platformdirs, the existing `atomic_write_json`.

**Branch:** `fork/telecom-agent`. Design authority: spec §7 (`docs/superpowers/specs/2026-06-07-telecom-agent-fork-design.md`).

**Verification interpreter:** `D:\master\sjtu-agent\.venv\Scripts\python.exe` (Python 3.12). Run pytest as `...python.exe -m pytest ...`. The venv has curated deps but NOT Playwright — pure-logic tasks (1–4, 6–7) must run green without it; the live login (Task 8) is a manual user smoke after `pip install playwright && playwright install chromium`.

**Encoding trap (Windows PS 5.1):** never rewrite source files with `Get-Content -Raw | Set-Content` (corrupts UTF-8→GBK). Use Read/Edit/Write tools.

**Captured facts this phase builds on (spec §7):**
- cerbère login = plain Django POST form: username `#identifiant`, password `#mdp`, hidden `csrfmiddlewaretoken` + `next`. Entry: `https://moodle.ip-paris.fr/auth/saml2/login.php?idp=<saml_idp>&passive=off`. No 2FA.
- Moodle WS token via `admin/tool/mobile/launch.php?service=moodle_mobile_app&passport=<rand>&urlscheme=moodle` → redirect `moodle://token=<base64>`, base64 decodes to `<signature>:::<wstoken>:::<privatetoken>`.
- SynapseS auth cookies: `ENT-SESSION` + `TPTauth` (seeded by visiting synapses base_url while cerbère-authenticated).
- telecom-paris: `saml_idp=9db0de7988a4bf8cac68ddab968afc00`, `synapses.base_url=https://synapses.telecom-paris.fr`. polytechnique SSO/idp/synapses: NOT captured — its slot stays configurable but untested this phase.

**Scope boundary (NOT in Phase 2):** Moodle data fetch (Phase 3), SynapseS parsing (Phase 4), interactive setup wizard for schools (Phase 7 — this phase uses hand-edited `config.json` + `.env`), Polytechnique concrete SSO adapter (needs capture), deleting SJTU bots/prompts (Phase 5). `login.py` stays in place this phase (its SJTU functions are removed in Phase 5); we ADD `campus/auth.py` and route the CLI to it.

---

## File Structure (created / modified in Phase 2)

- **Create:** `telecom_agent/campus/__init__.py`
- **Create:** `telecom_agent/campus/schools.py` — `School` dataclass + registry parsing
- **Create:** `telecom_agent/campus/session.py` — per-school cookie+token persistence
- **Create:** `telecom_agent/campus/launch.py` — pure Moodle launch-token parser
- **Create:** `telecom_agent/campus/auth.py` — Playwright cerbère SSO login adapter
- **Create:** `tests/test_schools.py`, `tests/test_school_credentials.py`, `tests/test_session_store.py`, `tests/test_launch_token.py`
- **Modify:** `telecom_agent/config.py` — `schools()` / `enabled_schools()` accessors
- **Modify:** `telecom_agent/cli.py` — `login` subcommand → multi-school via `campus.auth`
- **Modify:** `config.example.json`, `.env.example` — schools schema + per-school cred keys

---

## Task 1: `School` registry data model + ConfigStore accessors

**Files:** create `telecom_agent/campus/__init__.py`, `telecom_agent/campus/schools.py`; modify `telecom_agent/config.py`; test `tests/test_schools.py`.

- [ ] **Step 1: Write the failing test `tests/test_schools.py`**

```python
import telecom_agent.config as config_mod
from telecom_agent.campus.schools import School


SAMPLE = {
    "schools": {
        "telecom-paris": {"enabled": True, "priority": 1, "sso": "cerbere",
                          "moodle": {"base_url": "https://moodle.ip-paris.fr",
                                     "saml_idp": "9db0de7988a4bf8cac68ddab968afc00"},
                          "synapses": {"base_url": "https://synapses.telecom-paris.fr"}},
        "polytechnique": {"enabled": True, "priority": 2, "sso": "cerbere",
                          "moodle": {"base_url": "https://moodle.ip-paris.fr", "saml_idp": "x"},
                          "synapses": None},
        "ensta-paris": {"enabled": False, "priority": 3},
    }
}


def _store(monkeypatch, raw):
    store = config_mod.ConfigStore()
    monkeypatch.setattr(store, "get", lambda k, d=None: raw.get(k, d))
    return store


def test_schools_parsed(monkeypatch):
    store = _store(monkeypatch, SAMPLE)
    schools = store.schools()
    assert set(schools) == {"telecom-paris", "polytechnique", "ensta-paris"}
    tp = schools["telecom-paris"]
    assert isinstance(tp, School)
    assert tp.id == "telecom-paris"
    assert tp.enabled is True
    assert tp.sso == "cerbere"
    assert tp.moodle_base_url == "https://moodle.ip-paris.fr"
    assert tp.moodle_saml_idp == "9db0de7988a4bf8cac68ddab968afc00"
    assert tp.synapses_base_url == "https://synapses.telecom-paris.fr"
    assert schools["polytechnique"].synapses_base_url is None


def test_enabled_schools_sorted_by_priority(monkeypatch):
    store = _store(monkeypatch, SAMPLE)
    enabled = store.enabled_schools()
    assert [s.id for s in enabled] == ["telecom-paris", "polytechnique"]  # ensta disabled, sorted by priority


def test_no_schools_returns_empty(monkeypatch):
    store = _store(monkeypatch, {})
    assert store.schools() == {}
    assert store.enabled_schools() == []
```

- [ ] **Step 2: Run → FAIL** (`ModuleNotFoundError: telecom_agent.campus`).
  `...python.exe -m pytest tests/test_schools.py -v`

- [ ] **Step 3: Create `telecom_agent/campus/__init__.py`** (empty module docstring only):
```python
"""telecom_agent/campus/ — campus data + auth layer (Moodle, SynapseS, SSO)."""
```

- [ ] **Step 4: Create `telecom_agent/campus/schools.py`**
```python
"""telecom_agent/campus/schools.py — typed School registry parsed from config."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class School:
    id: str
    enabled: bool
    priority: int
    sso: str
    moodle_base_url: str | None
    moodle_saml_idp: str | None
    synapses_base_url: str | None


def parse_school(school_id: str, raw: dict) -> School:
    raw = raw or {}
    moodle = raw.get("moodle") or {}
    synapses = raw.get("synapses") or {}
    return School(
        id=school_id,
        enabled=bool(raw.get("enabled", False)),
        priority=int(raw.get("priority", 999)),
        sso=str(raw.get("sso", "")),
        moodle_base_url=(moodle.get("base_url") or None),
        moodle_saml_idp=(moodle.get("saml_idp") or None),
        synapses_base_url=(synapses.get("base_url") or None),
    )
```

- [ ] **Step 5: Add accessors to `telecom_agent/config.py`** (inside `ConfigStore`, after the `language` property added in Phase 1)
```python
    # ── Multi-school registry ───────────────────────────────────────────
    def schools(self) -> dict:
        from telecom_agent.campus.schools import parse_school
        raw = self.get("schools", {}) or {}
        return {sid: parse_school(sid, cfg) for sid, cfg in raw.items()}

    def enabled_schools(self) -> list:
        return sorted(
            (s for s in self.schools().values() if s.enabled),
            key=lambda s: s.priority,
        )
```
(Import is function-local to avoid an import cycle `config ↔ campus`.)

- [ ] **Step 6: Run → PASS** (3 tests). Then regression `...python.exe -m pytest -q` (expect 56 + 3 = 59 passed).

- [ ] **Step 7: Commit**
```
git add telecom_agent/campus/__init__.py telecom_agent/campus/schools.py telecom_agent/config.py tests/test_schools.py
git commit -m "feat: add multi-school School registry + ConfigStore accessors"
```

---

## Task 2: Per-school credential resolution from `.env`

**Files:** modify `telecom_agent/campus/schools.py` (add helper); test `tests/test_school_credentials.py`.

Convention: school id `telecom-paris` → env keys `SCHOOL_TELECOM_PARIS_USERNAME` / `SCHOOL_TELECOM_PARIS_PASSWORD` (id uppercased, `-` → `_`).

- [ ] **Step 1: Write failing test `tests/test_school_credentials.py`**
```python
from telecom_agent.campus.schools import school_credentials, env_key_prefix


def test_env_key_prefix():
    assert env_key_prefix("telecom-paris") == "SCHOOL_TELECOM_PARIS"
    assert env_key_prefix("ensae") == "SCHOOL_ENSAE"


def test_credentials_from_env(monkeypatch):
    monkeypatch.setenv("SCHOOL_TELECOM_PARIS_USERNAME", "alice")
    monkeypatch.setenv("SCHOOL_TELECOM_PARIS_PASSWORD", "p#ss")
    user, pwd = school_credentials("telecom-paris")
    assert user == "alice"
    assert pwd == "p#ss"


def test_credentials_missing_returns_empty(monkeypatch):
    monkeypatch.delenv("SCHOOL_POLYTECHNIQUE_USERNAME", raising=False)
    monkeypatch.delenv("SCHOOL_POLYTECHNIQUE_PASSWORD", raising=False)
    assert school_credentials("polytechnique") == ("", "")
```

- [ ] **Step 2: Run → FAIL** (`ImportError`).

- [ ] **Step 3: Add to `telecom_agent/campus/schools.py`**
```python
import os


def env_key_prefix(school_id: str) -> str:
    return "SCHOOL_" + school_id.upper().replace("-", "_")


def school_credentials(school_id: str) -> tuple[str, str]:
    prefix = env_key_prefix(school_id)
    return (
        os.environ.get(f"{prefix}_USERNAME", "").strip(),
        os.environ.get(f"{prefix}_PASSWORD", ""),  # do NOT strip password
    )
```
NOTE: password is intentionally not `.strip()`ped (trailing/leading chars could be significant). Username is stripped.

- [ ] **Step 4: Run → PASS** (3 tests). Regression `-q` (expect 62 passed).

- [ ] **Step 5: Commit**
```
git add telecom_agent/campus/schools.py tests/test_school_credentials.py
git commit -m "feat: resolve per-school credentials from SCHOOL_<ID>_USERNAME/PASSWORD env"
```

---

## Task 3: Per-school session + token store

**Files:** create `telecom_agent/campus/session.py`; test `tests/test_session_store.py`. Reuses `paths.atomic_write_json` + `paths.read_json_safe` + `paths.DATA_DIR`.

Store layout: `DATA_DIR/sessions/<school_id>.json` = `{"cookies": {"<domain>": {"<name>": "<value>"}}, "ws_token": "...", "saved_at": "<iso>"}`.

- [ ] **Step 1: Read `telecom_agent/paths.py`** to confirm the exact names of `DATA_DIR`, `atomic_write_json`, `read_json_safe` (used below). Report any name mismatch and adapt.

- [ ] **Step 2: Write failing test `tests/test_session_store.py`**
```python
import importlib


def test_save_and_load_session(tmp_path, monkeypatch):
    monkeypatch.setenv("TELECOM_AGENT_HOME", str(tmp_path))
    import telecom_agent.paths as paths
    importlib.reload(paths)
    import telecom_agent.campus.session as session
    importlib.reload(session)

    session.save_session(
        "telecom-paris",
        cookies={"moodle.ip-paris.fr": {"MoodleSession": "abc"},
                 "synapses.telecom-paris.fr": {"ENT-SESSION": "x", "TPTauth": "y"}},
        ws_token="TOKEN123",
    )
    loaded = session.load_session("telecom-paris")
    assert loaded["ws_token"] == "TOKEN123"
    assert loaded["cookies"]["moodle.ip-paris.fr"]["MoodleSession"] == "abc"
    assert "saved_at" in loaded


def test_load_missing_returns_empty(tmp_path, monkeypatch):
    monkeypatch.setenv("TELECOM_AGENT_HOME", str(tmp_path))
    import telecom_agent.paths as paths
    importlib.reload(paths)
    import telecom_agent.campus.session as session
    importlib.reload(session)
    assert session.load_session("nope") == {}
```

- [ ] **Step 3: Run → FAIL.**

- [ ] **Step 4: Create `telecom_agent/campus/session.py`**
```python
"""telecom_agent/campus/session.py — per-school cookie + WS-token persistence."""
from __future__ import annotations

from datetime import datetime, timezone

from telecom_agent.paths import DATA_DIR, atomic_write_json, read_json_safe


def _path(school_id: str):
    return DATA_DIR / "sessions" / f"{school_id}.json"


def save_session(school_id: str, cookies: dict, ws_token: str = "") -> None:
    data = {
        "cookies": cookies,
        "ws_token": ws_token,
        "saved_at": datetime.now(timezone.utc).isoformat(),
    }
    atomic_write_json(_path(school_id), data)


def load_session(school_id: str) -> dict:
    return read_json_safe(_path(school_id))
```
NOTE: confirm `atomic_write_json` creates parent dirs; if it does not, `_path(...).parent.mkdir(parents=True, exist_ok=True)` before writing in `save_session`. Verify against the real `paths.py` from Step 1.

- [ ] **Step 5: Run → PASS** (2 tests). Regression `-q` (expect 64 passed).

- [ ] **Step 6: Commit**
```
git add telecom_agent/campus/session.py tests/test_session_store.py
git commit -m "feat: per-school session + WS-token persistence under DATA_DIR/sessions"
```

---

## Task 4: Moodle SSO-launch token parser (pure)

**Files:** create `telecom_agent/campus/launch.py`; test `tests/test_launch_token.py`.

Moodle's mobile launch returns a redirect `moodle://token=<base64>` (or `<scheme>://<host>?token=<base64>`). The base64 decodes to `<signature>:::<wstoken>:::<privatetoken>`. We extract the `token=` query/value, base64-decode, split on `:::`, and return element [1] (the WS token); if only one element, return it.

- [ ] **Step 1: Write failing test `tests/test_launch_token.py`**
```python
import base64
from telecom_agent.campus.launch import build_launch_url, parse_launch_token


def test_build_launch_url():
    url = build_launch_url("https://moodle.ip-paris.fr", passport="0.123")
    assert url.startswith("https://moodle.ip-paris.fr/admin/tool/mobile/launch.php?")
    assert "service=moodle_mobile_app" in url
    assert "passport=0.123" in url
    assert "urlscheme=moodle" in url


def _enc(parts):
    return base64.b64encode(":::".join(parts).encode()).decode()


def test_parse_triple():
    tok = _enc(["sig", "WSTOKEN", "priv"])
    assert parse_launch_token(f"moodle://token={tok}") == "WSTOKEN"


def test_parse_query_form():
    tok = _enc(["sig", "WSTOKEN", "priv"])
    assert parse_launch_token(f"moodle://host/?foo=bar&token={tok}") == "WSTOKEN"


def test_parse_single_element():
    tok = base64.b64encode(b"ONLYTOKEN").decode()
    assert parse_launch_token(f"moodle://token={tok}") == "ONLYTOKEN"


def test_parse_no_token_returns_empty():
    assert parse_launch_token("https://moodle.ip-paris.fr/?error=1") == ""
```

- [ ] **Step 2: Run → FAIL.**

- [ ] **Step 3: Create `telecom_agent/campus/launch.py`**
```python
"""telecom_agent/campus/launch.py — Moodle mobile SSO launch URL + token parsing (pure)."""
from __future__ import annotations

import base64
import random
from urllib.parse import parse_qs, urlparse


def build_launch_url(moodle_base_url: str, passport: str | None = None) -> str:
    base = moodle_base_url.rstrip("/")
    if passport is None:
        passport = f"{random.random():.16f}"
    return (
        f"{base}/admin/tool/mobile/launch.php"
        f"?service=moodle_mobile_app&passport={passport}&urlscheme=moodle"
    )


def parse_launch_token(redirect_url: str) -> str:
    # token may appear as ?token=... or directly after the scheme as token=...
    parsed = urlparse(redirect_url)
    qs = parse_qs(parsed.query)
    raw = ""
    if "token" in qs:
        raw = qs["token"][0]
    else:
        # handle "moodle://token=XXX" where XXX sits in netloc/path
        tail = redirect_url.split("token=", 1)
        if len(tail) == 2:
            raw = tail[1].split("&", 1)[0]
    if not raw:
        return ""
    try:
        decoded = base64.b64decode(raw).decode("utf-8", "replace")
    except Exception:
        return ""
    parts = decoded.split(":::")
    return parts[1] if len(parts) >= 2 else parts[0]
```

- [ ] **Step 4: Run → PASS** (5 tests). Regression `-q` (expect 69 passed).

- [ ] **Step 5: Commit**
```
git add telecom_agent/campus/launch.py tests/test_launch_token.py
git commit -m "feat: Moodle SSO-launch URL builder + WS-token parser (pure)"
```

---

## Task 5: cerbère Playwright login adapter (`campus/auth.py`)

**Files:** create `telecom_agent/campus/auth.py`. Reuses the `login.py` Playwright skeleton conceptually (do NOT import from `login.py`; it is SJTU-specific and removed in Phase 5). Playwright is imported lazily inside functions so the module imports without Playwright installed.

This task's pure pieces (form-field constants, SAML entry-URL builder) are unit-tested; the live browser flow is verified manually in Task 8.

- [ ] **Step 1: Write failing test `tests/test_auth_helpers.py`**
```python
from telecom_agent.campus.auth import build_saml_login_url, CERBERE_FIELDS, ManualLoginRequired


def test_build_saml_login_url():
    url = build_saml_login_url("https://moodle.ip-paris.fr", "ABC123")
    assert url == ("https://moodle.ip-paris.fr/auth/saml2/login.php"
                   "?idp=ABC123&passive=off")


def test_cerbere_field_names():
    assert CERBERE_FIELDS == {"username": "#identifiant", "password": "#mdp"}


def test_manual_login_required_is_exception():
    assert issubclass(ManualLoginRequired, Exception)
```

- [ ] **Step 2: Run → FAIL.**

- [ ] **Step 3: Create `telecom_agent/campus/auth.py`**
```python
"""telecom_agent/campus/auth.py — multi-school SSO login (Playwright).

Pure helpers (URL builder, field map) are import-safe without Playwright;
the browser flow imports playwright lazily inside login_school().
"""
from __future__ import annotations

from telecom_agent.campus.launch import build_launch_url, parse_launch_token
from telecom_agent.campus.schools import School, school_credentials
from telecom_agent.campus.session import save_session

CERBERE_FIELDS = {"username": "#identifiant", "password": "#mdp"}


class ManualLoginRequired(Exception):
    """Raised when automated login cannot proceed (unexpected page / 2FA)."""


def build_saml_login_url(moodle_base_url: str, saml_idp: str) -> str:
    base = moodle_base_url.rstrip("/")
    return f"{base}/auth/saml2/login.php?idp={saml_idp}&passive=off"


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

        # 2) wait until we are back on the Moodle domain (SAML assertion posted)
        try:
            page.wait_for_url("**/moodle.ip-paris.fr/**", timeout=30000)
        except Exception:
            # some IdPs land on a different Moodle host; fall back to networkidle
            page.wait_for_load_state("networkidle")

        # 3) bootstrap a Moodle WS token via the mobile launch endpoint
        launch = build_launch_url(school.moodle_base_url)
        try:
            with page.expect_navigation(wait_until="commit", timeout=15000) as nav:
                page.goto(launch, wait_until="commit")
            final = nav.value.url if nav.value else page.url
        except Exception:
            final = page.url
        ws_token = parse_launch_token(final)

        # 4) seed the school's SynapseS session cookies (shared cerbère SSO)
        if school.synapses_base_url:
            try:
                page.goto(school.synapses_base_url, wait_until="networkidle", timeout=30000)
            except Exception:
                pass  # synapses seeding is best-effort; not fatal for Moodle token

        cookies = _collect_cookies(context)
        context.close()
        browser.close()

    save_session(school.id, cookies=cookies, ws_token=ws_token)
    return {"ws_token": ws_token, "cookies": cookies}
```
NOTE for the implementer: the launch-token interception via `expect_navigation` to a custom `moodle://` scheme can be browser-dependent — Chromium may refuse to navigate to an unknown scheme and leave `page.url` on an intermediate page. If `ws_token` comes back empty during the Task 8 smoke, the fallback is to read the `Location` header of the launch response directly (use `context.request.get(launch, max_redirects=0)` and parse its `location`). Leave a `# TODO(phase2-smoke)` ONLY if the live test shows the navigation approach fails — do not pre-emptively add dead code.

- [ ] **Step 4: Run → PASS** (3 helper tests). Regression `-q` (expect 72 passed) — confirms `auth.py` imports WITHOUT Playwright installed (lazy import works).

- [ ] **Step 5: Commit**
```
git add telecom_agent/campus/auth.py tests/test_auth_helpers.py
git commit -m "feat: cerbère Playwright SSO login adapter + WS-token bootstrap"
```

---

## Task 6: Wire `telecom-agent login` to multi-school auth

**Files:** modify `telecom_agent/cli.py`.

Context (Phase 1): `cli.py` has `_cmd_login` calling `_run_script("login", ...)` (the old SJTU `login.py`). Repoint it at `campus.auth`, iterating enabled schools, with an optional `--school <id>` filter and `--show` (headful) flag.

- [ ] **Step 1: Read the current `_cmd_login` + its parser registration** in `cli.py`. Report exactly how it is wired today.

- [ ] **Step 2: Replace `_cmd_login`** with a multi-school driver:
```python
def _cmd_login(args: argparse.Namespace) -> int:
    from telecom_agent.config import cfg
    from telecom_agent.campus.auth import login_school, ManualLoginRequired

    schools = cfg.enabled_schools()
    if getattr(args, "school", None):
        schools = [s for s in schools if s.id == args.school]
        if not schools:
            print(f"No enabled school with id '{args.school}'. "
                  f"Check config.json 'schools'.")
            return 1
    if not schools:
        print("No enabled schools configured. Add them under 'schools' in config.json.")
        return 1

    rc = 0
    for s in schools:
        print(f"[*] Logging in to {s.id} …")
        try:
            res = login_school(s, headless=not getattr(args, "show", False))
            tok = res.get("ws_token") or ""
            print(f"    ok — ws_token={'set' if tok else 'EMPTY'}, "
                  f"cookie domains: {', '.join(res.get('cookies', {})) or 'none'}")
            if not tok:
                print("    warning: no Moodle WS token captured "
                      "(see Phase 2 smoke note); session cookies still saved.")
        except ManualLoginRequired as e:
            print(f"    manual login required: {e}")
            rc = 1
        except Exception as e:  # pragma: no cover
            print(f"    failed: {e}")
            rc = 1
    return rc
```

- [ ] **Step 3: Update the `login` subparser** so it accepts `--school` and `--show`. Find the existing `login` registration (likely `_add_passthrough_parser(subparsers, "login", ...)`); replace it with an explicit parser:
```python
    login_p = subparsers.add_parser("login", help="authenticate to enabled schools (Playwright SSO)")
    login_p.add_argument("--school", default=None, help="only this school id (default: all enabled)")
    login_p.add_argument("--show", action="store_true", help="run the browser headful (debug)")
    login_p.set_defaults(func=_cmd_login)
```
Remove the old passthrough `login` registration so there is exactly one.

- [ ] **Step 4: Import-check (no Playwright needed for parse/dispatch wiring)**
```
...python.exe -c "import telecom_agent.cli; print('ok')"
...python.exe -m telecom_agent.cli login --help
```
Expected: `ok`; `--help` shows `--school` and `--show`. (Do NOT run `login` itself here — that needs Playwright + creds; it is the Task 8 smoke.)

- [ ] **Step 5: Regression** `...python.exe -m pytest -q` (still 72 passed; if a Phase-1 test asserted the old passthrough `login`, update it).

- [ ] **Step 6: Commit**
```
git add telecom_agent/cli.py
git commit -m "feat: route telecom-agent login to multi-school campus.auth"
```

---

## Task 7: Update `config.example.json` + `.env.example` with the schools schema

**Files:** modify `config.example.json`, `.env.example` (use Write/Edit; UTF-8).

- [ ] **Step 1: Edit `config.example.json`** — replace the flat `moodle_*` / `synapses_*` keys (added as placeholders in Phase 1) with the `schools` registry:
```json
{
  "_comment": "Copy to config.json and fill real values. config.json is git-ignored.",

  "language": "en",

  "_schools_comment": "Per-school registry. Credentials live in .env as SCHOOL_<ID>_USERNAME/PASSWORD. priority: lower wins on cross-school conflicts.",
  "schools": {
    "telecom-paris": {
      "enabled": true, "priority": 1, "sso": "cerbere",
      "moodle":   { "base_url": "https://moodle.ip-paris.fr",
                    "saml_idp": "9db0de7988a4bf8cac68ddab968afc00" },
      "synapses": { "base_url": "https://synapses.telecom-paris.fr" }
    },
    "polytechnique": {
      "enabled": false, "priority": 2, "sso": "cerbere",
      "moodle":   { "base_url": "https://moodle.ip-paris.fr", "saml_idp": "" },
      "synapses": null
    },
    "ensta-paris":      { "enabled": false, "priority": 3 },
    "ensae":            { "enabled": false, "priority": 4 },
    "telecom-sudparis": { "enabled": false, "priority": 5 }
  },

  "telegram_token": "",
  "telegram_allowed_ids": [],
  "telegram_enabled": true,

  "slack_bot_token": "",
  "slack_app_token": "",

  "_mcp_comment": "External MCP servers. Use telecom-agent add-mcp-server.",
  "mcp_servers": {},

  "_skills_comment": "Prompt-only skills loaded into the agent system prompt.",
  "skills": { "enabled": [], "dirs": [] }
}
```
Validate it parses: `...python.exe -c "import json; json.load(open('config.example.json', encoding='utf-8')); print('json ok')"`.

- [ ] **Step 2: Edit `.env.example`** — replace the single `TELECOM_USERNAME/PASSWORD` block with per-school keys:
```
# -- Per-school SSO credentials (one pair per enabled school) --
# Key = SCHOOL_<ID>_USERNAME / _PASSWORD, where <ID> is the school id
# from config.json "schools" uppercased with - -> _ . The setup wizard
# writes these in Phase 7; for now fill them by hand.
SCHOOL_TELECOM_PARIS_USERNAME=your_telecom_login
SCHOOL_TELECOM_PARIS_PASSWORD=your_password
# SCHOOL_POLYTECHNIQUE_USERNAME=
# SCHOOL_POLYTECHNIQUE_PASSWORD=

# -- LLM backend (any OpenAI-compatible endpoint, or Anthropic) --
OPENAI_API_KEY=sk-...
# OPENAI_BASE_URL=https://api.openai.com/v1
# OPENAI_MODEL=gpt-4o
# ANTHROPIC_API_KEY=sk-ant-...

# -- UI language: en | fr (default en) --
# Set in config.json ("language": "fr") or pass --lang fr on the CLI.
```

- [ ] **Step 3: Import-check** `...python.exe -c "import telecom_agent; print('ok')"`.

- [ ] **Step 4: Commit**
```
git add config.example.json .env.example
git commit -m "chore: example config/env for multi-school registry + per-school creds"
```

---

## Task 8: Verification — full suite + manual live login smoke

**Files:** none (verification + a short doc note).

- [ ] **Step 1: Full suite** `...python.exe -m pytest -q` — expect all green (72 passed). No failures/errors.

- [ ] **Step 2: Import + CLI wiring smoke**
```
...python.exe -c "import telecom_agent.cli, telecom_agent.campus.auth, telecom_agent.campus.schools, telecom_agent.campus.session, telecom_agent.campus.launch; print('imports ok (no playwright)')"
...python.exe -m telecom_agent.cli login --help
```
Expect: imports succeed without Playwright; help shows `--school`/`--show`.

- [ ] **Step 2b: Confirm config round-trips the registry**
```
...python.exe -c "import json,shutil,os; shutil.copy('config.example.json','/tmp/cfg.json'); os.environ['TELECOM_AGENT_HOME']='/tmp'; import telecom_agent.config as c; import importlib, telecom_agent.paths as p; importlib.reload(p); s=c.ConfigStore(); print([x.id for x in s.enabled_schools()])"
```
Expect: `['telecom-paris']` (only it is enabled in the example). (Path handling differs on Windows — the implementer may adapt this one-liner; the assertion is that `enabled_schools()` returns telecom-paris from the example config.)

- [ ] **Step 3: USER manual live login smoke (requires Playwright + real creds)** — this step is run BY THE USER, not a subagent. Provide these exact instructions in the handoff:
  1. `D:\master\sjtu-agent\.venv\Scripts\python.exe -m pip install playwright` then `... -m playwright install chromium`.
  2. Create the real config + env in the data dir (`telecom-agent doctor` prints `config_path` / `env_path`). Copy `config.example.json` → that `config.json`; put `SCHOOL_TELECOM_PARIS_USERNAME/PASSWORD` into that `.env`.
  3. Run **headful** first to watch it: `telecom-agent login --school telecom-paris --show`.
  4. Expected: a browser opens, fills cerbère, returns to Moodle, prints `ok — ws_token=set, cookie domains: moodle.ip-paris.fr, synapses.telecom-paris.fr`.
  5. Report back: did `ws_token` come back `set` or `EMPTY`? Which cookie domains were saved? (If `EMPTY`, apply the launch-token Location-header fallback from Task 5's note and re-test.)

- [ ] **Step 4: Definition of Done note** — append a short "Execution Record" to this plan (commits + whether the live smoke produced a token), mirroring the Phase 1 plan's record.

- [ ] **Step 5: Commit** any test fixups + the record:
```
git add -A
git commit -m "test: green suite for multi-school login foundation + execution record"
```

---

## Phase 2 Done — Definition of Done

- `telecom_agent/campus/` exists with `schools`, `session`, `launch`, `auth`; all import without Playwright.
- `pytest -q` fully green (≈72 passed).
- `cfg.schools()` / `cfg.enabled_schools()` parse the registry; per-school creds resolve from `.env`.
- `telecom-agent login [--school <id>] [--show]` drives cerbère SSO for enabled schools and persists `DATA_DIR/sessions/<id>.json` (cookies + ws_token).
- Live smoke (user-run) authenticates telecom-paris and saves a session; whether the WS token is captured is recorded (drives a possible Task-5 fallback).
- `config.example.json` / `.env.example` document the multi-school schema.

**Not done (later phases):** Moodle data fetch (Phase 3, consumes ws_token/session), SynapseS parsing (Phase 4, consumes ENT-SESSION/TPTauth), polytechnique SSO adapter + Moodle idp (needs capture), interactive school setup wizard (Phase 7), SJTU `login.py` removal + prompts (Phase 5).

---

## Self-Review

- **Spec §7 coverage:** School registry ✓ (T1), per-school `.env` creds ✓ (T2), session/token store ✓ (T3), launch-token (route A) ✓ (T4/T5), cerbère adapter w/ captured fields `#identifiant`/`#mdp` + `passive=off` entry ✓ (T5), iterate-enabled login ✓ (T6), example schema ✓ (T7). Iterate+priority *merge* belongs to Phases 3–4 (data), not login — out of scope here, noted.
- **No-placeholder check:** every code block is concrete; the only conditional is Task-5's launch-token fallback, explicitly gated on the live smoke result (do not add dead code pre-emptively).
- **Subagent-executability:** Tasks 1–7 are fully TDD/verifiable in the Playwright-less venv. Task 8 Step 3 is the only human-in-the-loop step (real creds + browser) — clearly marked USER-run.
- **Import-safety:** Playwright imported lazily inside `login_school`; verified by Task 5 Step 4 / Task 8 Step 2 importing `campus.auth` without Playwright.
- **Red lines:** no deletions this phase (login.py stays); credentials only in `.env` (never config.json / code); the live smoke uses the user's machine + creds, run by the user.

---

## Execution Record (2026-06-07)

Executed via subagent-driven-development (one fresh subagent per task, spec + quality review between). All on branch `fork/telecom-agent`. Verification interpreter `.venv\Scripts\python.exe` (Python 3.12, no Playwright).

**Commits (8):**
- `a36bb50` feat: add multi-school School registry + ConfigStore accessors (T1)
- `666f08a` refactor: add precise return types to ConfigStore school accessors (T1 review follow-up — `-> dict[str, School]` / `-> list[School]` via `TYPE_CHECKING` guard, keeping the runtime import cycle-free)
- `091c5cd` feat: resolve per-school credentials from SCHOOL_<ID>_USERNAME/PASSWORD env (T2)
- `6f39e2b` feat: per-school session + WS-token persistence under DATA_DIR/sessions (T3)
- `fa75e95` feat: Moodle SSO-launch URL builder + WS-token parser (pure) (T4)
- `9af67ae` feat: cerbère Playwright SSO login adapter + WS-token bootstrap (T5)
- `aed1709` feat: route telecom-agent login to multi-school campus.auth (T6)
- `b10d778` chore: example config/env for multi-school registry + per-school creds (T7)

**Automated verification (T8 Steps 1–2b) — all green:**
- Full suite: **72 passed** (56 Phase-1 baseline + 16 new).
- Import smoke: `telecom_agent.campus.{auth,schools,session,launch}` + `cli` import with `playwright NOT in sys.modules` → lazy import confirmed.
- CLI wiring: `telecom-agent login --help` shows `--school` / `--show`.
- Config round-trip: the **example** `config.json` parses through `enabled_schools()` → `['telecom-paris']` with correct `saml_idp` + synapses URL.

**Deviations / review outcomes:**
- T1 code review requested `@property` conversion (codebase convention) — **rejected** by controller: the plan, the committed test (`store.schools()`), and T6 (`cfg.enabled_schools()`) all assume method-call semantics, and these do parsing work per call. Kept as methods (deliberate divergence). Added the typed return annotations the reviewer also flagged (commit `666f08a`).
- T1 implementer renamed the `schools()` loop var `cfg`→`school_cfg` to avoid shadowing the module-level `cfg` singleton (good catch, kept).
- T7 dropped the obsolete `moodle_token` placeholder from `config.example.json` (superseded by the SAML/SSO flow).
- No `# TODO(phase2-smoke)` / launch-token fallback added — correctly gated on the live-smoke result per T5's note.

**T8 Step 3 — live login smoke: DONE (user-run, 2026-06-07).** Ran `telecom-agent login --school telecom-paris --show` with real creds.
- **First run:** SSO login succeeded — cookies saved for all three domains (`cerbere.telecom-paris.fr`, `moodle.ip-paris.fr`, `synapses.telecom-paris.fr`), confirming the full cerbère→SAML→Moodle chain + best-effort SynapseS cookie seeding all work. But `ws_token=EMPTY` — exactly the anticipated T5 case: Chromium refuses to navigate to the custom `moodle://` scheme, so `page.url` never carries the token.
- **Fallback applied (commit `42edf0d`):** replaced the page-navigation token grab with capturing launch.php's own HTTP response (`page.expect_response`) and reading `moodle://token=...` from its `Location` header. Added a failure-only diagnostic (status + has_location, no token printed).
- **Second run:** `ws_token=set`. Verified `DATA_DIR/sessions/telecom-paris.json` holds a 32-char WS token + cookies for all three domains + `saved_at`. **Phase 2 end-to-end verified with a real account.**

**Environment note:** the user's C: was full; Chromium was installed to default `%LOCALAPPDATA%\ms-playwright` after they freed space (an interim D: redirect via `PLAYWRIGHT_BROWSERS_PATH` was reverted). Playwright is now installed in the verification `.venv` (the only added dep beyond the curated set).

## Phase 2 COMPLETE ✅ — all Definition-of-Done items met; live smoke captured a token. Ready for Phase 3 (Moodle DDL via the WS token).
