# Stabilize Telecom Fork Design

## Goal

Make the current Telecom Agent fork internally consistent and safe to use before
adding more campus features. The stabilization is complete when the test suite
is green, active user-facing paths describe Telecom Paris / IP Paris, and
arbitrary Python cannot execute without a host-side human confirmation.

## Scope

1. Preserve the current Moodle policy: the default DDL view contains upcoming
   assignments plus assignments overdue by at most 15 days. `include_past=true`
   returns all dated assignments.
2. Make the setup wizard configure the LLM, required Telecom Paris school
   credentials, and Playwright. Mail credentials remain optional and must not
   keep the wizard in a loop.
3. Put `execute_python` behind a host-controlled approval flag. The model-facing
   argument object cannot grant this flag. Interactive CLI sessions show the
   exact code and ask the human; non-interactive callers receive a refusal that
   requires an interactive CLI session.
4. Remove reachable SJTU product surface from the CLI, setup status, package
   metadata, and local web configuration UI. Legacy Canvas and SJTU helpers may
   remain on disk for compatibility, but they are not advertised or written as
   side effects of Telecom setup.
5. Stop `telecom-agent update` after a failed fast-forward pull. It must never
   start a rebase automatically or recommend destructive reset commands.

## Non-Goals

- No CI/CD workflow changes.
- No deletion of legacy files or directories.
- No Canvas homework implementation or `tools.py` split.
- No full i18n rewrite or web visual redesign.
- No writes to the user's real runtime `.env` or credential files during tests.
- No Git rebase, reset, push, or deployment.

## Components

### DDL Contract

`moodle_ddls` owns filtering and exposes `DEFAULT_PAST_WINDOW`. `collect_ddls`
forwards the window unchanged. CLI and tool schema text use the same wording so
"default" never means both future-only and recent-overdue in different places.

### Setup State Machine

The next step order is LLM, Telecom school credentials, then Playwright. A
school username and password complete the campus step. Email address/password
are optional capabilities and do not affect state-machine completion.

### Python Execution Boundary

The built-in dispatcher accepts a keyword-only `allow_dangerous` value supplied
only by the host runner. Model arguments are explicitly unpacked and cannot
set it. The CLI runner stops its spinner, prints the exact code, and asks for a
yes/no decision. All bots and direct registry calls use the default denial.

### Telecom Product Surface

The local web UI keeps its current layout but exposes only supported providers,
Telecom school/mail credentials, Telegram, WeChat, and campus chat features.
Backend status/config responses use the same fields as the HTML client. Package
and CLI labels use `Telecom Agent` / `telecom-agent`.

## Verification

- Focused red/green tests for each changed contract.
- Static scans of active files for SJTU provider, credential, command, and
  Canvas setup references.
- Full `.venv/Scripts/python.exe -m pytest` with runtime and temp paths inside
  the workspace.

