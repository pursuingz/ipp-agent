# Onboarding Language Implementation Plan

> **For agentic workers:** Use subagent-driven-development for bounded, independently tested tasks. Keep this checklist current; do not commit or push automatically.

**Goal:** Ask for English, French, or Simplified Chinese before first setup, remember the choice, and apply it consistently to active user-facing surfaces.

**Architecture:** Extend the existing i18n and ConfigStore APIs. Merge namespace catalogs from the existing locales directory. Keep configuration, prompts, and UI translations shared across adapters.

**Tech Stack:** Python, pytest, PowerShell/Bash installers, existing vanilla-JS Web UI.

**Status:** Implemented and locally verified on 2026-09-06. User acceptance
against real campus/model/bot services remains separate.

## Global Constraints

- Approved spec: `docs/superpowers/specs/2026-09-05-onboarding-language-design.md`.
- No real credential writes, sends, system changes, CI edits, deletions, commits, or pushes.
- Keep identifiers and original course/mail/user content unchanged.
- Language choice precedes all setup-owned output; external installer logs may remain original.
- Use the existing feature branch and apply_patch; preserve unrelated files.

## Shared Interfaces

```python
# telecom_agent.i18n
SUPPORTED_LANGUAGES = ("en", "fr", "zh")
def t(key: str, *, lang: str | None = None, **kwargs) -> str: ...
def get_catalog(lang: str | None = None) -> dict[str, str]: ...
def get_language() -> str: ...  # process override, otherwise hot-reloaded config
def set_language(lang: str) -> None: ...  # process-only override
def configure_language(override: str | None = None) -> str: ...
def save_language(lang: str) -> None: ...  # ConfigStore.update; language_selected=True
def language_context(lang: str | None = None): ...  # request-only ContextVar scope
def ensure_language_selected(*, interactive: bool | None = None,
                             input_fn=None, output_fn=None) -> str: ...
# EOF/KeyboardInterrupt propagate; a failed save raises OSError, never announces success.
# configure_language is called at the CLI boundary; workers should not erase --lang.
# t(..., lang=...) and get_catalog(...) allow per-request language without global mutation.
```

Namespace ownership: core JSON/main; setup JSON/setup worker; web JSON/Web worker;
agent and bots JSON/chat worker; notifications JSON/notification worker; cli and
installer JSON/main. Every namespace has en/fr/zh files. Existing package-data
glob must include all JSON resources.

## Task 1: Core Language Preference (Main)

Files: `i18n.py`, core catalogs, `tests/test_i18n_preferences.py`.
- [x] Add tests for first selection, blank/invalid/cancel, save failure, saved preference, override, noninteractive behavior, and config preservation.
- [x] Run targeted tests to observe the missing behavior (16 failures before implementation).
- [x] Implement APIs above with ConfigStore atomic updates and call-time catalogs.
- [x] Validate catalog parity and named format placeholders (37 core/config tests passed; full catalog check repeated at integration).

## Task 2: Setup Conversation (Setup Worker)

Files: `setup_wizard.py`, `terminal_ui.py`, `locales/setup.*.json`, setup tests.
- [x] Test language selection before greeting and all three localized prompt flows using mocked credentials/dependency probes.
- [x] Call ensure_language_selected before any wizard-owned output; --yes and non-TTY must never prompt.
- [x] Translate reachable setup messages, runtime labels, validation, help, confirmations, optional-email skip and finish. Accept localized controls alongside English.
- [x] Run setup and terminal tests with isolated paths (170 related tests; independent review also exercised 12 actual CLI dispatch scenarios).

## Task 3: Web (Web Worker)

Files: `web/server.py`, `web/static/index.html`, `locales/web.*.json`, Web tests.
- [x] Test locale API and preference writes preserving other settings; reject invalid language.
- [x] Serve get_catalog(language) through existing server and use named keys in HTML/JS.
- [x] Add persistent language setting; update document language, fixed copy, dynamic state and errors.
- [x] Use the shared system-prompt builder for new/restored conversations.
- [x] Verify server tests and desktop/mobile en/fr/zh rendering (1365x900 and 390x844; no horizontal overflow; language switching and refresh persistence verified).

## Task 4: Chat and Bots (Chat Worker)

Files: `agent/prompts.py`, `agent/__init__.py`, `agent/chat_loop.py`, `agent/runner.py`, active Telegram/WeChat scripts, `locales/agent.*.json`, `locales/bots.*.json`, related tests.
- [x] Test selected-language instruction in new/reset/restored sessions for every adapter.
- [x] Extend build_system_prompt with current language; keep explicit translation requests possible, remove input-language auto-switch.
- [x] Translate fixed chat/bot messages and tool-progress labels at call time; preserve host-only Python approval.
- [x] Trigger first selection for direct interactive chat; do not prompt in bots.
- [x] Run chat, approval, prompt, and bot regression tests (107 worker tests; additional WeChat metadata regression added during review).

## Task 5: Notifications (Notification Worker)

Files: active daily-report/remind/care/email scripts, package helpers if needed, `locales/notifications.*.json`, notification tests.
- [x] Capture generated messages using fake senders and isolated state in three languages.
- [x] Localize fixed titles/status and use saved language for generation prompts, not course-name language.
- [x] Read current preference at each task boundary; preserve original user/mail/course content.
- [x] Run tests without real network or notification delivery (105 related tests).

## Task 6: CLI, Campus, Installer (Main)

Files: `cli.py`, campus-owned output callsites, installer scripts, `locales/cli.*.json`, `locales/install.*.json`, related tests.
- [x] Initialize language before parser/help construction while preserving --lang transient semantics.
- [x] Translate own help, query headers, empty/errors/status; leave JSON identifiers intact.
- [x] Print installer post-setup footer through package localization without changing installer side effects (five footer tests pass; PowerShell AST parse passes).
- [x] Exercise mocked CLI results and parse installer scripts without executing installation (PowerShell parser and Git Bash `bash -n` both pass).

## Task 7: Integration and Acceptance (Main)

- [x] Audit active user-facing callsites, not disconnected legacy modules (800 keys per language; AST audit checks literal Python references).
- [x] Run full pytest with a fresh basetemp and isolated TELECOM_AGENT_HOME (final full run: 831 passed in 42.41s; no deselection or skips).
- [x] Review implementation against the approved spec; fix concrete regressions (final independent read-only review found no remaining issue in the four fixes).
- [x] Verify three first-run transcripts and three Web locales desktop/mobile (actual cli.main setup dispatch; fake dependency checks and no credentials).
- [x] Update user guide and acceptance instructions; record commands, results, and any real-service limitations.

Test command pattern:
```powershell
$env:TELECOM_AGENT_HOME='D:\master\sjtu-agent\.test_runtime_language'
$env:PYTHONIOENCODING='utf-8'
.\.venv\Scripts\python.exe -m pytest --basetemp=D:\master\sjtu-agent\.tmp_language_run1 -p no:cacheprovider -q --tb=short
```
Use a new numbered basetemp for every run to avoid clearing existing files.

## Verification Record

Final test command (2026-09-06):
```powershell
$env:TELECOM_AGENT_HOME='D:\master\sjtu-agent\.test_runtime_language_final'
$env:PYTHONIOENCODING='utf-8'
.\.venv\Scripts\python.exe -m pytest --basetemp=D:\master\sjtu-agent\.tmp_language_final_full1 -p no:cacheprovider -q --tb=short
```
Result: **831 passed in 42.41s**. `git diff --check`, PowerShell AST parsing,
and Git Bash `bash -n install/install.sh` passed. Package-data already includes
`locales/*.json`; no additional dependency or packaging change was required.

Independent review identified and prompted regression tests/fixes for:
- Web requests overwriting each other's language before client creation:
  capture a request-local history/prompt snapshot before yielding.
- Web tools reading the process language: use a scoped ContextVar and propagate
  it through MCP's thread fallback without changing the global preference.
- MCP discovery caching translated errors: cache owned error keys/parameters,
  translate on each call, and preserve external error details.
- Parser dependency detection reading translated text, including WeChat:
  add structured `missing_backend` metadata and share the detector.

Three isolated CLI setup runs selected 1/2/3, confirmed the English-first menu
and immediate localized output, then quit without credentials. Setup tests
also exercised successful configuration, retries, optional-email skips,
noninteractive runs, cancellation and write failures using fakes.

Web verification used `tests/language_web_preview.py`, which disables legacy
migration and credential loading. English/French/Chinese were checked at
1365x900 and 390x844. Switching language, localized chat greetings, refresh
persistence, and lack of horizontal overflow were verified. No browser console
warnings/errors were observed. The temporary preview server was stopped.

Not executed: real installation (changes user PATH), school authentication,
LLM requests, mailbox access, daemon installation, or actual notifications.
These remain user acceptance checks, not claims established by mocks.
Real `.env`, secrets, CI/CD, Git history, and remote branches were not changed.
Changes are local and have not been committed or pushed.
