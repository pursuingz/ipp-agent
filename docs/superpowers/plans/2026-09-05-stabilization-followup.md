# Stabilization Follow-up

Scope approved in conversation: finish stabilization omissions and synchronize
the user guide. This file tracks the current work; older phase records remain
historical references.

## Design

Keep Web LLM resolution in `telecom_agent/web/server.py`. One resolver serves
status, masked form values, and client creation. Explicit saved settings win;
otherwise use the selected provider's environment values and existing presets.
Custom providers never borrow another provider's key. A provider switch must
not retain the previous provider's credentials, endpoint, or model.

Use the existing `ConfigStore()` for `config.json`. Its update writes a merged
copy atomically and publishes the cache only after a successful write. Keep
`agent_config.json` on the existing atomic JSON helpers. No dependencies,
real credentials, CI configuration, schema, or deployment changes are needed.

## Work

- [x] Reproduce Web provider/default/switch bugs with isolated regression tests.
- [x] Unify Web configuration resolution and correct provider-switch saves.
- [x] Make configuration updates atomic and preserve cache on write failure.
- [x] Correct reachable old CLI names and synchronize guide/AGENTS status.
- [x] Run focused tests, full pytest, and diff review; record results here.

## Acceptance Boundary

Automated verification uses fake credentials and isolated runtime paths. Real
SSO, academic data, email, bot delivery, and browser interaction are a separate
live acceptance task. Unified host approval for non-Python tools is also deferred.

## Verification Record

- Initial focused regression run: 10 failed, 21 passed. Failures reproduced
  provider/endpoint/model mismatches, retained credentials after provider
  changes, false-ready status, and stale or prematurely updated config caches.
- Focused run after fixes: 31 passed.
- Final full suite: 311 passed in 19.99 seconds, using the project venv,
  `TELECOM_AGENT_HOME=.test_runtime_followup`, a fresh
  `--basetemp=.tmp_followup_final_0905`, and `-p no:cacheprovider`.
- Local HTTP smoke: config save, masked readback, status, and page response
  passed with a dummy custom provider. The ephemeral server was shut down.
- `setup --help` and active-command text checks agree with the updated guide.
- `git diff --check` passed; Git reports only existing LF/CRLF conversion notices.
- Independent code review identified one legacy-config regression: official
  endpoints without a saved provider were treated as custom and lost their
  environment-key fallback. Three regression cases reproduced this failure;
  the resolver now recognizes existing official presets. An extra case checks
  that explicit custom selection still never borrows environment credentials.
  All four cases are included in the final passing suite.
- No real credentials, CI workflows, commits, deployment, or legacy-file
  cleanup were performed in this follow-up.
