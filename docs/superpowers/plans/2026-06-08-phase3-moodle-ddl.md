# Phase 3 — Moodle DDL via WS token (multi-school)

Branch: `fork/telecom-agent`. Execution mode: **subagent-driven-development**
(one fresh general-purpose subagent per task, sonnet; two-stage review between
tasks: spec compliance → code quality; TDD discipline; controller adjudicates).

## Goal

Consume the per-school Moodle WS token captured in Phase 2
(`DATA_DIR/sessions/<id>.json`) and produce an aggregated, multi-school
**assignment-deadline (DDL)** feed, wired to the `telecom-agent ddl` command.
DDLs are a **union** across all enabled schools (no priority conflict — that is
a Phase 4 concern for grades/schedule).

## Grounding — live probe (2026-06-08, read-only, token not logged)

- Moodle **4.5**, userid 30749, WS token from session file still valid, 470 WS
  functions allowed.
- `mod_assign_get_assignments` → `{courses:[{id, fullname, shortname,
  timemodified, assignments:[...]}]}`. 9 courses / 21 assignments live.
  Assignment fields used: `id` (assignid), `cmid`, `name`, `duedate`
  (unix secs, **0 = no due date**), `course`. View URL =
  `{base}/mod/assign/view.php?id={cmid}`.
- `mod_assign_get_submission_status(assignid)` → submitted iff
  `lastattempt.submission.status == "submitted"` (else `"new"`).
- `core_calendar_get_action_events_by_timesort` returns `{events:[...]}` but is
  **empty now** (summer, no future deadlines) → not testable; deferred as a
  later enhancement. Phase 3 primary source = `mod_assign_*` (real data exists).

## DDL item contract (matches existing `ddl_checker` dict shape)

```python
{
  "platform": "Moodle",
  "school":   school.id,            # NEW dimension for multi-school
  "course":   course_fullname,
  "name":     assignment_name,
  "due":      datetime,             # tz-aware Europe/Paris; sorted on this
  "submitted": bool,
  "url":      f"{base}/mod/assign/view.php?id={cmid}",
}
```

## Files

New code lives in the package (per CLAUDE.md), not root:
- `telecom_agent/campus/moodle.py` — WS client + pure parsers
- `telecom_agent/campus/ddl.py` — multi-school aggregator
- `telecom_agent/cli.py` — rewire `_cmd_ddl` (replaces passthrough to old `ddl_checker`)
- `tests/fixtures/moodle_*.json` — anonymized fixtures (real **shape**, NOT real
  course names / enrollment — no PII committed)
- `tests/test_moodle_ws.py`, `tests/test_ddl_collect.py`

Old SJTU `ddl_checker.py` stays on disk (deleted in Phase 5) but is no longer
wired to the telecom `ddl` command after Task 5.

## Tasks

### T1 — Moodle WS client + assignment parser (TDD)
`moodle.py`: `MoodleAuthError`, `MoodleWSError`;
`_ws_call(base_url, token, wsfunction, **params)` (GET
`webservice/rest/server.php`, `moodlewsrestformat=json`; raise `MoodleAuthError`
on errorcode `invalidtoken`/`accessexception`, else `MoodleWSError` on any
`exception` key); pure `parse_assignments(payload, base_url, *, tz) ->
list[dict]` (course fullname + name + due[duedate→tz-aware dt, **0 skipped**] +
cmid + assignid + url; no submitted/school/platform yet).
Fixture `moodle_assignments.json` (2 courses, ~3 assignments incl. a `duedate:0`).
Tests: shape, 0-skip, tz, url-from-cmid, empty payload.

### T2 — submission status (TDD)
`moodle.py`: pure `parse_submission_status(payload) -> bool`
(`lastattempt.submission.status == "submitted"`);
`fetch_submitted_map(base, token, assignids) -> dict[int,bool]` (one
`mod_assign_get_submission_status` per id). Fixtures submitted/new. Tests.

### T3 — per-school Moodle DDL fetch
`moodle.py`: `moodle_ddls(school, session, *, include_past=False, now=None) ->
list[dict]`. Reads `session["ws_token"]` + `school.moodle_base_url`; one
`_ws_call` for assignments → `parse_assignments` → filter `due >= now` unless
`include_past` → `fetch_submitted_map` for the survivors → tag each item with
`platform="Moodle"`, `school=school.id`, `submitted`. Missing/empty token →
`MoodleAuthError`. Tests monkeypatch `_ws_call` (no real network).

### T4 — multi-school aggregator
`ddl.py`: `collect_ddls(schools=None, *, include_past=False) -> list[dict]`.
Default `schools = cfg.enabled_schools()`. Per school: `load_session(id)` →
skip+warn if no ws_token → `moodle_ddls(...)`; **catch `MoodleAuthError`
per-school** (warn "run `telecom-agent login --school <id>`") so one expired
school doesn't abort the rest. Aggregate union, sort by `due`. Tests: union +
sort + per-school error isolation (monkeypatched `moodle_ddls`/`load_session`).

### T5 — CLI `ddl` command + report
`cli.py`: rewrite `_cmd_ddl` → `collect_ddls(include_past=args.all)`; print a
compact grouped report (`due | school | course | name | [✓/—]`). Add `--school`
filter + `--all` (include past). Replace the `_add_passthrough_parser(... "ddl")`
with an explicit `add_parser("ddl")` + `set_defaults(func=_cmd_ddl)` (mirrors the
Phase 2 `login` rewrite). Controller then runs `telecom-agent ddl` live against
the real session for end-to-end verification.

### T6 — docs + memory
Append Phase 3 execution record to this plan; update
`memory/telecom-fork-env.md` (Phase 3 done, Moodle WS shapes, submitted rule);
commit.

## Definition of Done
- `pytest` green (new tests + existing 72).
- `telecom-agent ddl` runs against the live session, iterating enabled schools,
  prints assignment DDLs (likely "no upcoming" now in summer — verify it lists
  past ones with `--all`).
- No token/cookie VALUES printed or committed; fixtures carry no real enrollment.

## Out of scope (later phases)
Calendar/quiz event source; SynapseS schedule+grades (Phase 4); auto re-login on
token expiry; report styling parity with old SJTU report.

---

## Execution Record (2026-06-08) — Phase 3 COMPLETE ✅

Subagent-driven (one sonnet implementer per task; T1 also got an independent
cold spec+quality review → APPROVED with one non-blocking nit; T2–T5 verified by
controller line-by-line). Final suite: **135 passed**.

| Task | Commit | What landed |
|---|---|---|
| plan | `3058a7d` | this plan doc |
| T1 | `9df85bf` | `moodle.py`: `MoodleAuthError`/`MoodleWSError`, `_ws_call`, pure `parse_assignments` (duedate==0 skip, tz-aware) + anonymized fixture, 17 tests |
| T2 | `2e38d84` | `parse_submission_status` (submitted iff `lastattempt.submission.status=="submitted"`) + `fetch_submitted_map`, 10 tests |
| T3 | `38bdfce` | `PARIS_TZ` + `moodle_ddls(school, session, *, include_past, now)` — filter future, tag `platform/school/submitted`, injectable `now`, auth-error before any WS call, 18 tests |
| T4 | `2ccf31e` | `campus/ddl.py` `collect_ddls(schools=None, *, include_past)` — union + sort by `due`, **per-school MoodleAuth/WSError isolation**, 7 tests |
| T5 | `6f96d70` | `cli.py` `_cmd_ddl` rewired off the old `ddl_checker` passthrough → native `collect_ddls`; explicit `ddl` parser (`--school`/`--all`); compact report, 8 tests |
| fix | `5d46d67` | `_force_utf8_stdio()` at CLI startup — see below |

### Deviations / decisions
- **Added dependency `tzdata>=2024.1`** (requirements.txt). `ZoneInfo("Europe/Paris")`
  raises on Windows without a system tz DB; the user's machine is Windows. Installed
  into the `.venv`.
- **Primary source = `mod_assign_get_assignments`** (real data exists), not the
  calendar timesort endpoint (empty in summer, untestable). Calendar/quiz events
  deferred.
- **T1 nit accepted, not fixed:** bare `asgn["cmid"/"name"/"id"]` — these fields are
  always present in real Moodle output; harden later if ever needed.

### Live verification (real telecom-paris account, gbk PowerShell console)
- `telecom-agent ddl` → "No upcoming Moodle deadlines." (correct; summer, no future
  due dates), exit 0.
- `telecom-agent ddl --all` → **21 real assignments**, sorted by due, French accented
  course names rendered correctly, `✓`/blank submission marks correct, URLs built from
  cmid. exit 0.

### Bug caught live → fixed (`5d46d67`)
First `ddl --all` run **crashed** with `UnicodeEncodeError: 'gbk' codec can't encode
'✓'` (the `✓`), and the em-dash garbled in the header. Root cause is broader than
the report glyphs: **any** Télécom course name with French accents would crash on a
legacy Windows (cp936/gbk) console. Fix = reconfigure stdout/stderr to UTF-8 at CLI
startup (`sys.stdout.reconfigure(encoding="utf-8")`, guarded), not band-aiding the
glyphs. 3 regression tests. This is a CLI-wide i18n robustness fix the whole fork
needs, surfaced by the Phase 3 smoke.

**Phase 3 is COMPLETE + live-verified.** Next: Phase 4 (SynapseS schedule via
`/calendar/events-fc` JSON + grades via `/liste-notes/<id>` HTML, using the
ENT-SESSION/TPTauth cookies already in `sessions/<id>.json`).
