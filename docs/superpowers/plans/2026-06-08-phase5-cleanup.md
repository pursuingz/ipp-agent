# Phase 5 — Télécom cleanup + campus agent tools + 3-language i18n foundation

Branch: `fork/telecom-agent`. Execution: controller-led targeted edits
(tools.py is 172KB — too large for a subagent). TDD where testable.

## Goal

Make the chat agent + bots actually usable for Télécom: rewrite the SJTU-only
SYSTEM_PROMPT, expose the Phase 2–4 campus features as agent tools, remove the
SJTU-portal tools, disconnect the feishu/qq bots and the SJTU-only module trees,
and add Chinese as a third UI language. Full-surface i18n (wizard/web) is a
later phase; nothing is hard-deleted (disconnect, keep files on disk).

## Scope decisions (user, 2026-06-08)
- i18n = **foundation only** (en/fr/zh switch + English language-adaptive prompt;
  no per-screen translation yet).
- Deferred SJTU modules (`news_aggregator`, `sjtu_templates`, `overleaf_client`):
  **keep on disk, disconnect**.
- Agent tools: **remove SJTU-portal tools + wire campus ddl/schedule/grades**.
- Bots: keep **wechat + telegram**; disconnect **feishu + qq** (files on disk).

## Execution Record (2026-06-08) — Phase 5 COMPLETE ✅

Final suite: **212 passed** (205 → 207 → 213 → 212; net +7 incl. removals).

| Task | Commit | What landed |
|---|---|---|
| T1 | `eb96b74` | i18n `_SUPPORTED += zh` + `locales/zh.json`; `--lang`/`config.language` accept en/fr/zh; 3-language switch verified |
| T2 | `b7d49a2` | `agent/prompts.py` SYSTEM_PROMPT rewritten in English, language-adaptive (reply in user's EN/FR/ZH); points at campus tools; dropped all SJTU portals/近期更新/QQ/templates; `_TOOL_LABELS` → English |
| T3 | `97883ee` | campus agent tools: `get_ddls`→collect_ddls, `get_schedule`→collect_schedule (day/week windows), `get_grades`→collect_grades; removed SJTU `get_next_lab`/`get_all`; 6 dispatch tests |
| T4 | `3d02089` | removed 15 SJTU-portal tools from the TOOLS schema + run_tool dispatch (browse_mysjtu, query_grades, search_courses, get_course_detail, search_campus, read_shuiyuan_topic, refresh_mysjtu_catalog, setup_course_community, setup_shuiyuan, setup_canvas, save_credentials, login_platform, download_assignments, list_canvas_assignments, submit_canvas_assignment) |
| T5 | `46d6dbd` | disconnected feishu/qq bots + email-watcher/news-digest CLI subcommands + the 5 feishu/qq agent tools; repurposed the qq-entry test; files kept on disk |
| T6 | (this) | CLAUDE.md fork note; this record; memory |

### Key decisions / findings
- **Real dispatch path**: `agent/__init__.py` sets `run_tool = run_registered_tool`
  (`extensions/registry.py`), which wraps `tools.TOOLS` + `tools.run_tool` and
  adds MCP tools — so editing `tools.py` TOOLS + run_tool is the effective change.
- **Dead SJTU `tool_*` bodies kept**: the 15 removed tools (T4) + 5 feishu/qq
  tools (T5) are gone from the agent's reachable surface, but their large,
  helper-entangled function bodies remain in the 172KB `tools.py`, deferred to
  the CLAUDE.md-earmarked tools.py split (removing them now is high-risk, cosmetic).
- **overleaf_client** was already only reachable via `scripts/feishu_bot.py`
  (now disconnected); `config.py` feishu/qq accessors are kept because the
  on-disk feishu/qq scripts still reference them.
- **i18n is barely wired** (4 keys, ~7 `t()` call sites) — adding zh is small;
  the heavy lifting (extracting hardcoded strings) is the later i18n phase.

### Verification
- `pytest -q` → 212 passed.
- `telecom-agent --help`: no feishu-bot/qq-bot/email-watcher/news-digest;
  ddl/schedule/grades + telegram-bot/wechat-bot present.
- `TOOLS`: 26 tools incl. get_ddls/get_schedule/get_grades; no SJTU/feishu/qq.
- 3-language switch: `i18n.t('cli.ready')` returns EN/FR/ZH per `set_language`.

## Out of scope (later phases)
- Full-surface translation of the wizard (54KB) + web UI (60KB) — i18n content phase.
- Physically deleting the dead `tool_*` bodies (with the tools.py split) and the
  disconnected feishu/qq scripts + SJTU module trees (only with explicit OK).
- Reworking `daily_report` / `telegram_bot` references to removed tools (they
  degrade gracefully: run_tool returns an unknown-tool error). Slack bot = Phase 6.
- polytechnique capture; adapting news/templates to Télécom sources.
