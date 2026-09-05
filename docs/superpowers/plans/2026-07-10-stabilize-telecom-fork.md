# Stabilize Telecom Fork Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make the Telecom fork test-green, product-consistent, and safe against unconfirmed arbitrary Python execution.

**Architecture:** Preserve existing module boundaries and repair contracts at their owners. Add a host-only approval path between the conversation runner and built-in tool dispatcher; keep non-interactive integrations denied by default. Update the existing web UI in place without adding dependencies.

**Tech Stack:** Python 3.10+, pytest, argparse, OpenAI/Anthropic tool calling, pure HTML/CSS/JavaScript.

---

### Task 1: Stabilize the DDL Contract

**Files:**
- Modify: `tests/test_ddl_collect.py`
- Modify: `tests/test_agent_campus_tools.py`
- Modify: `tests/test_cli_ddl.py`
- Modify: `telecom_agent/campus/ddl.py`
- Modify: `telecom_agent/campus/moodle.py`
- Modify: `telecom_agent/agent/tools.py`
- Modify: `telecom_agent/cli.py`

- [x] Add a collector test whose fake accepts `past_window` and records the
  forwarded value.
- [x] Run `pytest tests/test_ddl_collect.py -q` and observe the stale fake
  signature failures.
- [x] Update all collector fakes to match the real Moodle boundary.
- [x] Add assertions that the tool schema and empty CLI output say "recently
  overdue" rather than "upcoming only".
- [x] Update only the user-facing contract text needed to pass those tests.
- [x] Run the three focused test modules and confirm they pass.

### Task 2: Stabilize Setup Completion

**Files:**
- Modify: `tests/test_setup_next_step.py`
- Modify: `telecom_agent/setup_wizard.py`

- [x] Replace the obsolete "agent plus Playwright only" expectations with the
  order `agent -> telecom_account -> playwright`.
- [x] Add a failing test proving school username/password are complete without
  optional email credentials.
- [x] Run `pytest tests/test_setup_next_step.py -q` and confirm the email case
  fails for the current completion predicate.
- [x] Change `_telecom_creds_complete` to require only the two school values.
- [x] Run the focused setup tests and confirm they pass.

### Task 3: Add a Host-Side Python Execution Gate

**Files:**
- Create: `tests/test_execute_python_safety.py`
- Modify: `telecom_agent/agent/tools.py`
- Modify: `telecom_agent/agent/runner.py`
- Modify: `telecom_agent/agent/prompts.py`

- [x] Add a failing test proving ordinary `run_tool` calls do not start a
  subprocess and return `requires_confirmation`.
- [x] Add a failing test proving model arguments cannot smuggle the host-only
  approval flag.
- [x] Add runner tests for interactive yes/no decisions using a fake dispatcher.
- [x] Run the new test module and confirm the failures are caused by the missing
  gate.
- [x] Add keyword-only host approval to the built-in dispatcher and explicit
  argument unpacking for `execute_python`.
- [x] Add a runner helper that prints the exact code, asks the terminal user,
  and supplies host approval only after a yes response.
- [x] Make non-interactive callers return a refusal and update the tool prompt
  to describe this boundary.
- [x] Run the new module and existing extension/tool tests.

### Task 4: Converge Active Telecom Surfaces

**Files:**
- Create: `tests/test_telecom_surface.py`
- Create: `tests/test_web_telecom_config.py`
- Modify: `telecom_agent/agent/tools.py`
- Modify: `telecom_agent/agent/chat_loop.py`
- Modify: `telecom_agent/cli.py`
- Modify: `telecom_agent/web/server.py`
- Modify: `telecom_agent/web/static/index.html`
- Modify: `telecom_agent/__init__.py`
- Modify: `pyproject.toml`

- [x] Add tests that `tool_check_setup` has no Canvas block and school-only
  credential saves do not inject a Canvas URL.
- [x] Add a CLI update test that simulates failed `git pull --ff-only` and
  asserts no rebase command is issued.
- [x] Add web backend tests for Telecom school/email fields and absence of
  Zhiyuan, jAccount, MOOC, and Canvas status keys.
- [x] Run the new tests and observe the current SJTU surface failures.
- [x] Update package labels, setup/update command text, and check-setup output.
- [x] Replace the web provider and credential backend fields with Telecom
  equivalents, then align the existing HTML controls and JavaScript.
- [x] Run focused tests and scan active files for stale product identifiers.

### Task 5: Verify and Review

**Files:**
- Modify: this plan checklist as tasks complete

- [x] Run focused tests for every changed module.
- [x] Run the full suite with `TELECOM_AGENT_HOME`, `TEMP`, `TMP`, and pytest
  cache paths located under the workspace.
- [x] Inspect `git diff --check`, `git diff --stat`, and the final active-surface
  search output.
- [x] Perform an independent code-review pass and fix all critical or important
  findings.
- [x] Report exact pass/fail counts and any residual legacy compatibility code.
