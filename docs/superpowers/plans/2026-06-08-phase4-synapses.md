# Phase 4 — SynapseS schedule + grades (multi-school)

Branch: `fork/telecom-agent`. Execution mode: **subagent-driven-development**
(one fresh sonnet subagent per task; TDD; controller adjudicates — same as Phase 3).

## Goal

Consume the per-school SynapseS session cookies (captured at login) to produce
multi-school **class-schedule** and **grades** feeds, wired to two new CLI
commands `schedule` and `grades`. SynapseS (`synapses.telecom-paris.fr`) sits
behind the same cerbère SSO as Moodle but is a **separate Shibboleth service**.

Zero new dependencies: `requests` + `beautifulsoup4` + `lxml` already in `.venv`.

## T0 grounding — DONE (live-probed 2026-06-08, real telecom-paris account)

### Login is a TWO-service SSO; the Phase 2 seeding was incomplete (BUG)

`auth.py` step-4 only did `goto(synapses_base_url)`, which lands on the **public
catalogue** — SynapseS itself is NOT logged in (page shows "Je me connecte").
The real flow:

1. Moodle SAML login at cerbère (already implemented) → establishes the cerbère
   IdP session.
2. `goto {base}/login?type=Shib` → cerbère SP-eduGAIN **WAYF discovery** page
   (`#idp_select` is a select2-enhanced `<select name="idp">`). Options include
   Télécom Paris = **`https://cerbere.telecom-paris.fr/saml2/idp`**.
3. Set the native select to that IdP and submit the GET form **via JS**
   (`sel.value=idp; sel.dispatchEvent(change); sel.closest('form').submit()`) —
   select2 overlays the page so `.click("Continuer")` is intercepted.
4. The IdP auto-issues the assertion (already authed → no password re-prompt) and
   the SAML chain auto-POSTs back. **Wait for `**synapses.telecom-paris.fr/**`**,
   then it lands authenticated (homepage menu: Mes Documents, Enseignements,
   Salles, **Notes**, Stages + "Mon emploi du temps").

→ **`auth.py` must complete this WAYF after the Moodle login** so the saved
session holds *authenticated* synapses cookies. Add a `synapses.saml_idp` config
field (symmetric to `moodle.saml_idp`; default None → skip synapses seeding).

### Transport = PATH A (pure `requests`), confirmed

Once the full WAYF handshake completes, the synapses-domain cookies
**`ENT-SESSION` + `TPTauth`** replay perfectly from `requests` (non-browser UA):
`events-fc` returned **200 application/json, 299 events**, honoring an explicit
`start`/`end` range. So: heavy Playwright login once → lightweight `requests` for
schedule/grades (same model as Moodle's WS token). The client forwards *all*
cookies stored under `synapses.telecom-paris.fr`.

### Schedule — `GET {base}/calendar/events-fc?start=<YYYY-MM-DD>&end=<YYYY-MM-DD>&_=<ms>`

Header `x-requested-with: XMLHttpRequest`. Returns a JSON **array**; range is
honored. Event fields used:
- `title` (e.g. `"CSC_4IG01_TP (4B01 TP INFRES)"` — code + room),
- `start` / `end` = **naive local ISO** `"2025-09-15T08:30:00"` (Europe/Paris;
  attach PARIS_TZ),
- `type` (e.g. `"Cours magistral"`, `"Vie étudiante"`, `"événement Relations Entreprises"`),
- `description` (course full name),
- `titleDetails` (HTML) — **room** = text right after
  `<div class="evthead">Salle</div>` (note singular **Salle**). Non-class events
  (RE, vie étudiante) have **no** Salle div → room `None`.

### Grades — `GET {base}/liste-notes/<inscriptionId>`

Returns an HTML fragment with **2 tables**; the grades table is the one whose
`class` contains **`tablesorter`** (also identifiable by a header cell `"Code UE"`).
12 columns:
`['', 'Code UE', 'Intitulé UE', 'Période', 'Domaine', 'Etat', 'Groupe', 'Coeff.',
'Note initiale', 'Note finale', 'Note finale transposée', 'ECTS']`.
Body mixes **section rows** (a single cell like "Enseignement de Master" — skip)
and **data rows** of 12 `<td>` → map: code=1, title=2, period=3, domain=4,
state=5, group=6, coeff=7, note_initial=8, note=9, note_transposed=10, ects=11.

### ID discovery (resolved) — parse the AUTHED homepage HTML

- **dossier id** (15638): `href="/mon-dossier-pedagogique/(\d+)"` (also in
  `/assiduite/0/bilan/(\d+)/`).
- **inscription id(s)** for grades (24913): `href="/inscriptions-pedagogiques/demandes/(\d+)"`.
  A student may have several (per year) → fetch `/liste-notes/<id>` for each, union.

## Item contracts

```python
# schedule event
{ "platform": "SynapseS", "school": school.id,
  "title": str, "start": datetime, "end": datetime,   # tz-aware Europe/Paris
  "room": str|None, "type": str, "description": str }  # sorted by start

# grade row
{ "platform": "SynapseS", "school": school.id,
  "code": str, "title": str, "period": str, "domain": str, "state": str,
  "coeff": str, "note_initial": str, "note": str, "note_transposed": str, "ects": str }
```

## File layout (package; per CLAUDE.md)

- `telecom_agent/campus/synapses.py` — client + pure parsers (mirror `moodle.py`).
- `telecom_agent/campus/schedule.py` — `collect_schedule` (mirror `ddl.py`).
- `telecom_agent/campus/grades.py` — `collect_grades`.
- `telecom_agent/campus/schools.py` — add `synapses_saml_idp` field.
- `telecom_agent/campus/auth.py` — complete the SynapseS WAYF login.
- `telecom_agent/cli.py` — `schedule` + `grades` commands.
- `tests/fixtures/synapses_events.json`, `tests/fixtures/synapses_grades.html`
  (anonymized real **shape** — renamed courses/rooms/grades, no real PII).
- `tests/test_synapses.py`, `tests/test_schedule_collect.py`,
  `tests/test_grades_collect.py`, `tests/test_cli_schedule_grades.py`.

## Tasks

### T1 — SynapseS client + schedule parser (TDD)
`synapses.py`: `SynapsesAuthError`, `SynapsesError`, `PARIS_TZ`;
`_synapses_get(base_url, cookies, path, *, params=None, referer=None) -> requests.Response`
(GET with synapses cookies + `x-requested-with`; a redirect to `/login` /
non-JSON-where-JSON-expected / HTML login shell → `SynapsesAuthError`;
`RequestException` → `SynapsesError`); pure `parse_events(raw_list, *, tz) ->
list[dict]` (naive ISO → tz-aware; room from `titleDetails` via bs4; emit the
event contract). Anonymized fixture `synapses_events.json` (≥1 class event with
Salle, ≥1 event without). Tests: shape, tz attach, room present/absent, empty.

### T2 — schedule fetch + aggregator + LOGIN FIX (TDD)
- `synapses.py`: `synapses_schedule(school, session, *, start, end) -> list[dict]`
  (cookies = `session["cookies"]["<synapses host>"]`, base = `school.synapses_base_url`;
  build events-fc params; parse; tag `platform/school`; missing cookies/base →
  `SynapsesAuthError`).
- `campus/schedule.py`: `collect_schedule(schools=None, *, start=None, end=None)`
  (default schools = `cfg.enabled_schools()`; default window = current ISO week
  Mon–Sun in PARIS_TZ; `load_session` per school; union; sort by `start`;
  per-school `SynapsesAuthError`/`SynapsesError` isolation).
- `schools.py`: add `synapses_saml_idp` (parse from `synapses.saml_idp`).
- `auth.py`: after Moodle login, if `school.synapses_base_url` and
  `synapses_saml_idp` → drive the WAYF (T0 steps 2–4) so saved cookies are authed.
  Keep best-effort (failure logged, not fatal for the Moodle token).
- `config.example.json` / `.env.example`: add `synapses.saml_idp` for telecom-paris
  (`https://cerbere.telecom-paris.fr/saml2/idp`).
Tests monkeypatch `_synapses_get`/`load_session` (no network). Controller then
re-runs `telecom-agent login` live so the session is authed.

### T3 — grades parser + fetch + aggregator (TDD)
`synapses.py`: pure `parse_grades(html) -> list[dict]` (bs4; pick the
`tablesorter`/`Code UE` table; skip section rows; emit the grade contract);
`discover_dossier_ids(landing_html) -> tuple[str|None, list[str]]` (dossier id +
inscription ids via the regexes above); `synapses_grades(school, session) ->
list[dict]` (GET authed homepage → discover inscription ids → `/liste-notes/<id>`
per id with referer `/mon-dossier-pedagogique/<dossier>` → parse → tag; no
cookies/ids → `SynapsesAuthError`). `campus/grades.py`: `collect_grades(schools=None)`
(union in priority order; per-school error isolation). Anonymized fixture
`synapses_grades.html`. Fixture + monkeypatched tests.

### T4 — CLI `schedule` + `grades`
`cli.py`: `_cmd_schedule` (report `start | end | room | course | type`; `--school`,
`--from`/`--to`, default this week) + `_cmd_grades` (report `code | title | period
| coeff | note | ects`; `--school`). Explicit `add_parser` + `set_defaults`
(mirror the Phase 3 `ddl` rewire). Controller runs both live end-to-end.

### T5 — docs + memory
Append execution record here; update `memory/telecom-fork-env.md` + `MEMORY.md`;
commit.

## Definition of Done
- `pytest` green (new tests + existing 135).
- After `telecom-agent login` (now completing the SynapseS WAYF),
  `telecom-agent schedule` lists this week's classes with rooms and
  `telecom-agent grades` prints the grade table — both verified live.
- No cookie/token VALUES printed or committed; fixtures carry no real enrollment.
- Per-school error isolation holds.

## Out of scope (later phases)
- polytechnique SynapseS (IdP/portal not yet captured — telecom-paris only; the
  aggregators are multi-school-ready but only one live school).
- Same-course-across-schools priority **dedup** (add when a 2nd live school exists).
- agent `tool_xxx` / bot surfacing (Phase 5+); auto re-login on cookie expiry.

---

## Execution Record (2026-06-08) — Phase 4 COMPLETE ✅

T0 = controller live probe (no subagent); T1/T2/T3 = one sonnet subagent each
(TDD), controller line-by-line review + live verification per task; T4 done
inline (mechanical CLI mirror) with TDD. Final suite: **205 passed** (135 → 158
→ 171 → 195 → 205).

| Task | Commit | What landed |
|---|---|---|
| plan | `c47ba4d` | this doc + T0 grounding |
| T1 | `725bfee` | `synapses.py`: `_synapses_get` (Path A, 3xx→auth error), pure `parse_events` (naive ISO→Paris tz, room from `titleDetails` Salle div via bs4) + anonymized fixture, 23 tests |
| T2 | `89147ff` | `synapses_schedule` + `schedule.py collect_schedule` (this-week default, per-school isolation); **`auth.py` completes the SynapseS WAYF**; `School.synapses_saml_idp`; config example |
| T3 | `fc9e994` | `parse_grades` (tablesorter table, skip section/recap), `discover_dossier_ids`, `synapses_grades` (homepage `xhr=False` id discovery), `grades.py collect_grades`; `_synapses_get` `xhr` toggle, 24 tests |
| T4 | `86b9e23` | `cli.py` `_cmd_schedule` (`--school`/`--from`/`--to`) + `_cmd_grades` (`--school`), `_filter_enabled_schools`/`_parse_ymd` helpers, 10 tests |

### Key findings / decisions (live-probed, real telecom-paris account)
- **SynapseS is a SECOND Shibboleth service** behind cerbère, NOT covered by the
  Moodle login. The Phase 2 seeding (`goto synapses root`) left it logged OUT
  (public catalogue). The working login completes a **WAYF IdP-discovery**
  (`/login?type=Shib` → select2 `#idp_select` = `https://cerbere.telecom-paris.fr/saml2/idp`
  → JS `form.submit()` → SAML auto-chain → authed). Folded into `auth.py`; gated
  on a new `synapses.saml_idp` config field. **The runtime `config.json` also
  needs that field** (added live to the user's data-dir config).
- **Transport = Path A (pure `requests`)**: after the full WAYF, `ENT-SESSION` +
  `TPTauth` replay from `requests` and `events-fc` honors arbitrary `start`/`end`.
  Heavy Playwright login once, lightweight requests thereafter (Moodle-token model).
- **ID discovery quirk**: the personal anchors (`/inscriptions-pedagogiques/demandes/<id>`,
  `/mon-dossier-pedagogique/<id>`) appear in the homepage HTML **only when the GET
  omits `x-requested-with`** (with that header the server returns the AJAX
  catalogue shell). Hence `_synapses_get(..., xhr=False)` for the landing page.
- Schedule `start`/`end` are **naive local** (Europe/Paris) ISO → attach PARIS_TZ.
  Room from `titleDetails` after `<div class="evthead">Salle</div>` (singular).
- Grades table = `table.tablesorter`; skip `rowGrouping` section rows + the recap
  row (empty Code UE). `group` column parsed but dropped from the contract.

### Live verification
- `telecom-agent schedule` → this-week event; `--from 2025-09-15 --to 2025-09-19`
  → 5 real class/RE events, rooms + accented French names render (UTF-8 fix).
- `telecom-agent grades` → 14 real UE rows (9 graded, 5 pending), section/recap
  rows correctly skipped.
- No cookie/token VALUES and no real grades committed; both fixtures synthetic.

**Phase 4 COMPLETE + live-verified.** Next: Phase 5 (cleanup + SYSTEM_PROMPT
rewrite + delete SJTU feishu/wechat/qq bots; handle deferred news_aggregator /
sjtu_templates / overleaf_client). polytechnique SSO/Moodle-idp/synapses-idp
still to capture.
