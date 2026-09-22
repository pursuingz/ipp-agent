# AGENTS.md

This file provides guidance to Codex (Codex.ai/code) when working with code in this repository.

## Project summary

Telecom Agent is a deployable campus assistant for the Télécom Paris / IP Paris
consortium. It provides an LLM-powered CLI chat interface, cross-school DDL /
schedule / grades aggregation (Moodle Web Services + SynapseS), a daily report,
reminder and proactive-care daemons, an email watcher, Telegram and WeChat bots,
a local web config UI, and an MCP server for AI-agent integration.

> **Fork lineage.** This repo is a fork of an SJTU campus assistant, re-homed
> in-place onto Télécom Paris / IP Paris. The Python package is `telecom_agent/`
> and the CLI entry point is `telecom-agent`. Campus login/DDL/schedule/grades
> live in `telecom_agent/campus/` (Moodle WS + SynapseS, reached via
> `telecom-agent login`). The chat agent exposes `get_ddls` / `get_schedule` /
> `get_grades`; the old SJTU-portal tools and credential fields have been
> removed from its reachable surface. The `SYSTEM_PROMPT` is English; the shared
> prompt builder injects the selected default reply language (EN/FR/ZH).
> First-run setup asks for language and persists the preference. Active UI,
> bots, and notifications use the same catalogs; original content and external
> service/installer diagnostics are not translated.
>
> **Kept bots:** Telegram + WeChat. **Disconnected (files on disk, not wired
> into the CLI):** `scripts/feishu_bot.py`, `scripts/qq_bot.py`,
> `news_aggregator/`, `overleaf_client.py`, `homework_agent.py` (Canvas — deferred),
> and the `news`/`shuiyuan` watchers. `telecom_agent/sjtu_templates/` is a
> vendored LaTeX thesis template kept verbatim — do not refactor it.
>
> Local-only design specs and phase plans/records live under `docs/superpowers/`
> when present; published documentation must not require those files.

## Setup & development

```bash
# Initial setup (creates .venv, installs in editable mode, optional Playwright)
bash install/install.sh          # macOS/Linux
powershell -ExecutionPolicy Bypass -File .\install\install.ps1  # Windows

# Manual install
python -m venv .venv && source .venv/bin/activate && pip install -e .

# Configuration
cp .env.example .env         # edit with real credentials
telecom-agent setup          # interactive config wizard, writes config.json + agent_config.json

# Running
telecom-agent                # interactive CLI chat (default)
telecom-agent doctor         # print runtime paths and setup status (--check probes sessions)
telecom-agent login          # authenticate to enabled schools via Playwright SSO
telecom-agent ddl            # aggregate Moodle assignment deadlines across schools
telecom-agent schedule       # aggregate the SynapseS class schedule
telecom-agent grades         # aggregate SynapseS grades
telecom-agent daily-report   # generate/send the daily report (--type morning|noon|evening)
telecom-agent web            # open the web config UI at localhost:7860
telecom-agent telegram-bot   # start the Telegram bot daemon
telecom-agent wechat-bot     # start the WeChat ilink bot
telecom-agent remind-check   # run the reminder daemon once
telecom-agent care-check     # run the proactive-care daemon once
telecom-agent email-watcher  # watch the mailbox and push new mail over Telegram
telecom-agent mcp            # start the MCP server
telecom-agent install-daemons  # install background services for this platform
telecom-agent update         # git pull + reinstall
```

Skill/MCP management: `add-skill`, `list-skills`, `manage-skill`,
`add-mcp-server`, `install-parse-backends`. Run `telecom-agent --help` for the
full, authoritative list. Pass `--lang en|fr|zh` to override the UI language.

## Testing

```bash
pytest                          # run all tests
pytest tests/test_config.py     # run a single test file
pytest -k "test_function_name"  # run tests matching a pattern
```

Tests live in `tests/`, discovered via `pytest.ini`. On Windows, run pytest
through the project venv (`.venv/Scripts/python.exe -m pytest`) — the system
Python typically lacks `requests` and the other pinned deps.

Repository-root `.tmp_*/` and `.test_runtime_*/` directories are reserved for
isolated verification output. Use a fresh directory per run. They are ignored
by Git; do not put source code there, and do not remove them without the user's
approval. Manual preview helpers belong in `tests/` and must disable real
credential loading and legacy migration.

## Environment variables

Credentials live in `.env` (loaded at startup); `.env.example` ships the
minimal set. School logins follow the pattern `SCHOOL_<ID>_USERNAME` /
`SCHOOL_<ID>_PASSWORD`.

| Variable | Purpose |
|---|---|
| `SCHOOL_TELECOM_PARIS_USERNAME` | Télécom Paris cerbère/SSO login |
| `SCHOOL_TELECOM_PARIS_PASSWORD` | Télécom Paris cerbère/SSO password |
| `OPENAI_API_KEY` / `OPENAI_BASE_URL` / `OPENAI_MODEL` | LLM via an OpenAI-compatible endpoint |
| `DEEPSEEK_API_KEY` / `DEEPSEEK_BASE_URL` / `DEEPSEEK_MODEL` | LLM via DeepSeek (OpenAI-compatible alternative) |
| `EMAIL_USERNAME` | Full mailbox address (`firstname.lastname@telecom-paris.fr`) — differs from the SSO login id |
| `EMAIL_PASSWORD` | Mailbox password (shared IMT Zimbra `z.imt.fr`, IMAP 993 / SMTP 587 STARTTLS) |
| `EMAIL_IMAP_HOST` / `EMAIL_SMTP_HOST` | Override the default mail hosts |
| `TELECOM_AGENT_HOME` | Override the runtime data directory |
| `TELECOM_HOMEWORK_DIR` | Override the homework/assignments directory |
| `TELECOM_PAPERS_DIR` | Override the papers directory |

The interactive `setup` wizard also persists the LLM config into
`agent_config.json`, so the `.env` LLM keys are one of two supported paths.

## Architecture

### Package structure (`telecom_agent/`)

```
telecom_agent/
  cli.py              # argparse entry point — all subcommands dispatch from here
  paths.py            # centralized runtime paths (DATA_DIR, CONFIG_PATH, …) + atomic_write_json
  config.py           # ConfigStore singleton — typed, cached, hot-reloading config.json access
  setup_wizard.py     # interactive first-run configuration
  terminal_ui.py      # Rich-powered terminal helpers
  i18n.py             # UI translation lookup (en/fr/zh); strings in locales/*.json
  homework_agent.py   # Canvas homework fetching + Codex analysis (deferred, unwired)

  campus/             # cross-school login + academic data (Télécom / IP Paris)
    schools.py        # School registry + per-school config
    auth.py           # Playwright SSO login (cerbère/WAYF) → persisted sessions
    session.py        # cookie/session persistence and reuse
    moodle.py         # Moodle Web Services client (assignment deadlines)
    synapses.py       # SynapseS client (schedule + grades)
    ddl.py            # DDL aggregation across enabled schools
    schedule.py       # schedule aggregation
    calendar.py       # deterministic localized date/weekday labels for agent context
    grades.py         # grades aggregation
    status.py         # per-school setup/session status
    launch.py         # login orchestration entry

  agent/              # LLM chat engine
    __init__.py       # re-exports public symbols; wires run_tool → registry dispatch
    prompts.py        # SYSTEM_PROMPT, date-context builder, tool labels
    tools.py          # TOOLS definitions + all tool_xxx implementations (largest file)
    runner.py         # LLM client creation, single-turn execution, streaming
    chat_loop.py      # config loading, chat main loop, startup logic

  extensions/         # MCP-server + prompt-only-skill registry (run_registered_tool)
  scheduler/          # cross-platform daemon manager (launchd/systemd/taskschd/psmux)
  parsing/            # OCR/ASR parser backends (optional, install-parse-backends)
  web/                # local web config UI (pure-Python HTTP server + SPA)
  locales/            # en/fr/zh UI translation JSON

  # Disconnected — on disk, not wired into the CLI:
  news_aggregator/    # news collection + ranking (legacy SJTU, unwired)
  overleaf_client.py  # Overleaf sync (unwired)
  sjtu_templates/     # vendored LaTeX thesis template (kept verbatim)
```

### Key design patterns

**Instance management (current implementation work)**: `instances.py` owns the
stdlib-only instance registry, installation binding and read-only discovery;
`bootstrap.py` selects an instance before importing runtime/config modules.
`cli.build_parser()` must remain read-only under an explicit
`i18n.language_context(...)`. `cli_options.py` owns setup argument declarations
and lazy setup dispatch; it must not import runtime paths, configuration, dotenv
or the setup wizard while registering arguments. Help/preflight parser regression
tests belong in `tests/test_cli_bootstrap_help.py`.
`setup_features.py` presents passive feature checks and confirms individual
instance-owned background-service changes; it never installs an unselected service.
Managed instances have explicit data paths and never auto-migrate credentials.
The repository-local `.telecom-instance.json` binding contains paths/identifiers,
not credentials, and is never committed. A confirmed clean first installation
skips the discovery report and conflict menu; failed/incomplete discovery is not
an empty result. Setup must not change PATH, credentials or system tasks during
discovery or after canceling instance selection. Takeover preserves user data and
never deletes source directories; independent instances isolate state and tasks.
Runtime metadata and backups stay in the selected runtime directory or the user
registry, never in source control. Tests use fresh ignored `.test_runtime_*/`
directories and mock all OS scheduler changes and external delivery.

**Windows background execution**: Task Scheduler actions use the selected
installation's sibling `pythonw.exe`, never a console-Python fallback. Keep the
instance's interactive Python binding unchanged. Discovery accepts only the
same-directory `python.exe` / `pythonw.exe` pair as equivalent on Windows;
different environments remain mismatches. Repair existing actions only after
confirmation, retaining task backups, schedules and enabled state. Notification
subprocesses must not create console windows, and terminal helpers must tolerate
missing standard streams under pythonw. Tests must not modify real OS tasks.

**Capability facts**: `capabilities.py` owns the packaged capability catalog and
passive runtime-status projection. Shared prompts load a compact capability
summary and tools provide detailed facts on demand. Configuration presence,
verified sessions, task enablement, path ownership and delivery evidence are
separate states. Unknown/permission-denied checks must remain unknown; never
expose credentials or claim notification delivery from a successful task exit.
New instance/capability messages belong in `locales/instances.<language>.json`
and `locales/capabilities.<language>.json`, with EN/FR/ZH parity. Regression tests
belong in `tests/test_instances*.py`, `tests/test_bootstrap*.py`,
`tests/test_capabilities*.py` and focused scheduler/reminder test modules.

**Localization resources**: `locales/en.json`, `fr.json`, and `zh.json` hold
shared messages. Larger surfaces use `locales/<namespace>.<language>.json`
(for example `setup.fr.json`), merged by `i18n.py`. Keys are namespaced and
must be unique across files, with identical keys and format placeholders in
all three languages. Add translations together; do not use source-string
replacement or translate user content. Resolve messages at call time with
`t(key, lang=optional_language, **values)`. Keep tests under `tests/`, using
isolated runtime paths rather than real credentials or notification channels.

**ConfigStore singleton** (`config.py`): Access `config.json` through
`ConfigStore()` (or the exported `cfg`), not raw `json.loads()`. Call
`reload_if_changed()` at request boundaries before reading cached values.
It provides typed accessors and atomic updates. Test it with isolated paths
and a reset singleton. LLM settings in `agent_config.json` use
`read_json_safe` / `atomic_write_json` separately.

**Language lifecycle**: Initialize CLI language before building help. Persist
only explicit selection (`language` plus `language_selected`); `--lang` remains
process-only. Web tools use `language_context(lang)` with ContextVar isolation,
not global mutations. Build/refresh every chat prompt with the shared helpers;
store machine error metadata independently of translated text.

**Atomic writes** (`paths.py`): Always use `atomic_write_json(path, data)` for
persistent state files — it writes a temp file then `os.replace()`s, so a crash
never leaves a half-written file that could trigger "re-send all reminders" bugs.

**Runtime layout**: Data lives in a platform-specific user data directory
(`~/.local/share/telecom-agent` on Linux, `~/Library/Application Support/telecom-agent`
on macOS, normally `%LOCALAPPDATA%/telecom-agent/telecom-agent` on Windows),
overridable via `TELECOM_AGENT_HOME`; `doctor` shows the authoritative path.
On first run, `ensure_runtime_layout()` migrates legacy
files from the project root (and from a legacy SJTU data dir when present).

**Campus layer** (`campus/`): The multi-school abstraction. `login` drives a
Playwright SSO flow (cerbère/WAYF) and persists a reusable session; `ddl` /
`schedule` / `grades` then hit Moodle Web Services and SynapseS with that
session and aggregate across every enabled school. Add a school by extending
`schools.py` and supplying `SCHOOL_<ID>_USERNAME` / `_PASSWORD`.

**Campus login safety**: Only submit school credentials to explicitly trusted
HTTPS login origins, and check the form destination before filling it. Support
the current Telecom Paris IdP and the legacy Cerbere form independently of
translated labels. Never log passwords, tokens or SAML/AuthState query strings.
An obsolete packaged Moodle entry may be repaired only after explicit user
confirmation and a runtime-local backup; preserve custom entries and SynapseS
settings. Failed login must not overwrite an existing usable session. Report
Moodle token acquisition separately from SynapseS session verification.

**Campus onboarding**: Packaged default schools and account persistence belong
in `campus/accounts.py`; interactive school/mailbox editing belongs in
`campus/setup_flow.py`. Setup seeds defaults only when `schools` is absent.
Validate existing config syntax and school credential-key uniqueness before
language or account writes; a structured preflight parser must reject invalid
input instead of allowing ConfigStore's read fallback to overwrite it.
Preserve explicit empty/disabled/custom registries. Additional school credentials
must not overwrite the primary mailbox: Telecom Paris keeps `EMAIL_USERNAME` /
`EMAIL_PASSWORD`; other schools use `SCHOOL_<ID>_EMAIL_USERNAME` /
`SCHOOL_<ID>_EMAIL_PASSWORD`. Their mailboxes are configuration-only until a
runtime adapter is implemented. Readiness must distinguish saved settings from
verified login; never activate an unsupported integration. Add EN/FR/ZH strings
together in `locales/onboarding.<language>.json` and regression tests in `tests/`.
Saving an unsupported school marks its registry entry `configuration_only: true`.
Keep its stored `enabled` preference, but `parse_school` must exclude such entries
from runtime login and academic queries until an adapter explicitly clears the flag.

**Agent tool system** (`agent/tools.py`): Each tool is a `tool_xxx` function
plus a `TOOLS` list entry. `agent/__init__.py` sets `run_tool =
run_registered_tool`, which dispatches registry/MCP tools and falls back to the
builtin `run_tool` for the rest. Campus queries surface as `get_ddls` /
`get_schedule` / `get_grades`. This is the largest file in the codebase; a
by-category split is a known deferred refactor (do it incrementally when a
category is being reworked, not as a big-bang move).

**Bots**: Telegram and WeChat share the same `agent/chat_loop.py` engine and add
a platform-specific message layer. A shared `build_date_context` keeps their
prompt context consistent with the CLI.

**Calendar labels**: `campus/calendar.py` computes weekdays from full dates;
translations live in `locales/calendar.<language>.json`. Schedule tool results
carry computed date labels after converting event timestamps to Europe/Paris.
Keep the original event fields compatible, and use these labels in the shared
agent prompt instead of asking the model to infer weekdays. Regression tests
belong in `tests/test_agent_campus_tools.py` and `tests/test_date_context.py`.

### Root-level layout

Three Python modules stay at repo root because they are imported as bare
top-level modules from within `telecom_agent/` (declared as `py-modules` in
`pyproject.toml`):
- `agent.py` — backwards-compat re-exports from `telecom_agent.agent`
- `ddl_checker.py` — large standalone module, not yet refactored into the package
- `login.py` — Playwright login automation

Entry-point / daemon scripts live in `scripts/`:
- `telegram_bot.py`, `wechat_bot.py` — active bot daemons
- `daily_report.py`, `remind_check.py`, `care_check.py`, `email_watcher.py`, `mcp_server.py` — scheduled daemons / servers
- `feishu_bot.py`, `feishu_launcher.pyw`, `qq_bot.py`, `news_digest.py`, `shuiyuan_watcher.py` — **disconnected**, kept on disk pending removal

Install and launcher shell scripts are in `install/`. Design docs are in `docs/`.

New code should go into `telecom_agent/`, not these root or script files.

## Docs map

Published Markdown uses an explicit allowlist in `.gitignore`:
- `README.md`, `README_FR.md`, `README_CN.md` - English, French and Chinese entrypoints
- `docs/GUIDE.en.md`, `docs/GUIDE.fr.md`, `docs/GUIDE.zh-CN.md` - equivalent complete user guides
- `AGENTS.md` - shared development rules
- `docs/reload-after-code-changes.md` — dev note: reloading running daemons after edits
- Markdown shipped inside `telecom_agent/sjtu_templates/` - vendored documents, kept verbatim

Keep language switch links and corresponding README-to-guide links current.
Update equivalent commands, limits and security notes in all three user guides.
New Markdown outside this allowlist is local-only until the rules are explicitly updated.
Do not force-add ignored Markdown.

Local-only documents include `docs/ACCEPTANCE-WINDOWS.zh-CN.md`, `docs/plan_to_do.md`,
`docs/superpowers/`, `PROJECT_SYNC.md`, and superseded `README_EN.md` / `CLAUDE.md`.
Keep their local files when removing Git tracking; do not rewrite Git history.
Public docs must not link to local-only files. Never delete local verification
notes or planning records without the user's approval.

## Fork status

The fork has progressed through phases 1–7 (skeleton rename + i18n foundation →
multi-school login → Moodle DDL → SynapseS schedule/grades → SJTU cleanup →
telecom-ized CLI/bots → close-out). First-run language selection and active
EN/FR/ZH surfaces are implemented; real-service multilingual acceptance remains
to be run by users. Remaining known work: the `tools.py` by-category split (deferred, incremental),
removal of the disconnected `scripts/` bots after backup, and adaptation of
the deferred Canvas homework flow to Moodle. `.github/workflows/test.yml`
runs pytest on Linux with Python 3.11 and 3.13 for main pushes and pull
requests targeting main; remote results and Windows coverage remain to be
verified. `.github/workflows/pages.yml` handles the existing showcase deploy.
