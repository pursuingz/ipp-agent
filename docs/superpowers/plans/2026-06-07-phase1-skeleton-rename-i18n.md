# Phase 1 — Skeleton: Rename + LLM Multi-Backend + i18n — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Rename the `sjtu_agent` package to `telecom_agent`, strip the hard-coded SJTU LLM backend default, add an EN/FR i18n layer, and delete the platform-independent dead modules — leaving a runnable, testable skeleton with no campus data logic changed yet.

**Architecture:** Mechanical package/identifier rename via `git mv` + repo-wide string replacement, plus three real feature units (a `paths.py` rename with legacy migration, a new `i18n` message-catalog layer, and a cleaned-up `load_agent_config`). Campus scrapers (`ddl_checker.py`, `login.py`) keep working as-is in this phase; they are rewritten in Phases 2–4.

**Tech Stack:** Python 3.10+, pytest, OpenAI + Anthropic SDKs (already multi-backend), platformdirs.

**Branch:** `fork/telecom-agent` (already created; the design spec lives at `docs/superpowers/specs/2026-06-07-telecom-agent-fork-design.md`).

**Scope boundary (do NOT do in Phase 1):** rewriting Moodle/SynapseS/SAML logic, deleting bot scripts (feishu/wechat/qq), rewriting `SYSTEM_PROMPT`, building the Slack bot. Those are Phases 2–7. Phase 1 only renames, adds i18n, fixes the LLM default, and removes the three fully-independent dead modules.

---

## File Structure (created / modified in Phase 1)

- **Rename (git mv):** `sjtu_agent/` → `telecom_agent/` (entire package)
- **Create:** `telecom_agent/i18n.py` — `t(key, **kwargs)` + language resolution
- **Create:** `telecom_agent/locales/en.json` — English message catalog (source of truth)
- **Create:** `telecom_agent/locales/fr.json` — French message catalog
- **Create:** `tests/test_i18n.py`, `tests/test_paths_migration.py`, `tests/test_agent_config_default.py`
- **Modify:** `pyproject.toml` (name, scripts, packages, package-data)
- **Modify:** `telecom_agent/paths.py` (APP_NAME, env var names, legacy migration)
- **Modify:** `telecom_agent/config.py` (add `language` accessor)
- **Modify:** `telecom_agent/agent/chat_loop.py` (`load_agent_config` — drop Zhiyuan default)
- **Modify:** `telecom_agent/cli.py` (`--lang` global option, wire i18n)
- **Modify:** `.env.example`, `config.example.json`, `requirements.txt`
- **Delete:** `sjtu_agent/news_aggregator/`, `sjtu_agent/sjtu_templates/`, `get_shiyuan_api.py`
- **Modify (cleanup only):** `cli.py` (`news-digest` subcommand), `scripts/telegram_bot.py` (`/news*`), `scripts/daily_report.py` (news imports)

---

## Task 1: Rename the package directory and entry points

**Files:**
- Rename: `sjtu_agent/` → `telecom_agent/`
- Modify: `pyproject.toml`

- [ ] **Step 1: git mv the package**

```bash
git mv sjtu_agent telecom_agent
```

- [ ] **Step 2: Edit `pyproject.toml`**

Change these exact fields:

```toml
[project]
name = "telecom-agent"

[project.scripts]
telecom-agent = "telecom_agent.cli:main"

[tool.setuptools.packages.find]
include = ["telecom_agent", "telecom_agent.*"]

[tool.setuptools.package-data]
"telecom_agent.web" = ["static/*"]
```

Leave `[tool.setuptools] py-modules = ["agent", "ddl_checker", "login"]` unchanged for now — those root modules are renamed/relocated in Phase 5.

- [ ] **Step 3: Verify the tree moved**

Run: `git status --short`
Expected: `sjtu_agent/...` shown as renamed to `telecom_agent/...`; `pyproject.toml` modified.

- [ ] **Step 4: Commit**

```bash
git add -A
git commit -m "refactor: rename sjtu_agent package dir to telecom_agent"
```

---

## Task 2: Repo-wide identifier replacement `sjtu_agent` → `telecom_agent`

**Files:** all `.py` files importing the package (root modules `agent.py`, `ddl_checker.py`, `login.py`; everything under `scripts/`, `tests/`, `telecom_agent/`).

- [ ] **Step 1: Find all references**

Run: `git grep -n "sjtu_agent" -- "*.py"`
Expected: many hits (imports like `from sjtu_agent.paths import ...`).

- [ ] **Step 2: Replace across all tracked Python files (PowerShell)**

```powershell
$files = git grep -l "sjtu_agent" -- "*.py"
foreach ($f in $files) {
  (Get-Content $f -Raw) -replace 'sjtu_agent', 'telecom_agent' | Set-Content $f -Encoding utf8 -NoNewline
}
```

- [ ] **Step 3: Verify no references remain**

Run: `git grep -n "sjtu_agent" -- "*.py"`
Expected: no output (exit code 1).

- [ ] **Step 4: Reinstall editable and import-check**

Run:
```bash
pip install -e . --quiet
python -c "import telecom_agent; from telecom_agent.agent import chat_loop; from telecom_agent.config import cfg; print('ok')"
```
Expected: `ok` (no ImportError).

- [ ] **Step 5: Run the existing test suite as a baseline**

Run: `pytest -q`
Expected: collection succeeds. Some SJTU-specific tests may still pass (they import the package, not live services). Note any failures caused by the rename and fix them (they should only be stale `sjtu_agent` string literals, already replaced).

- [ ] **Step 6: Commit**

```bash
git add -A
git commit -m "refactor: update all imports sjtu_agent -> telecom_agent"
```

---

## Task 3: Rename runtime paths + legacy data migration

**Files:**
- Modify: `telecom_agent/paths.py:22-23,27,38-39`
- Test: `tests/test_paths_migration.py`

- [ ] **Step 1: Write the failing test**

```python
# tests/test_paths_migration.py
import importlib
import json


def test_app_name_and_env_override(tmp_path, monkeypatch):
    monkeypatch.setenv("TELECOM_AGENT_HOME", str(tmp_path))
    import telecom_agent.paths as paths
    importlib.reload(paths)
    assert paths.APP_NAME == "telecom-agent"
    assert paths.DATA_DIR == tmp_path
    assert paths.CONFIG_PATH == tmp_path / "config.json"


def test_legacy_sjtu_data_migrated(tmp_path, monkeypatch):
    # Simulate an old sjtu-agent data dir holding a config.json
    legacy = tmp_path / "legacy-sjtu"
    legacy.mkdir()
    (legacy / "config.json").write_text(json.dumps({"k": 1}), encoding="utf-8")

    new_home = tmp_path / "new-home"
    monkeypatch.setenv("TELECOM_AGENT_HOME", str(new_home))
    monkeypatch.setenv("TELECOM_AGENT_LEGACY_SJTU_HOME", str(legacy))

    import telecom_agent.paths as paths
    importlib.reload(paths)
    paths.ensure_runtime_layout()
    assert (new_home / "config.json").read_text(encoding="utf-8") == json.dumps({"k": 1})
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_paths_migration.py -v`
Expected: FAIL (`APP_NAME == "sjtu-agent"`, and no legacy migration env support).

- [ ] **Step 3: Edit `telecom_agent/paths.py`**

Replace lines 22-23:
```python
APP_NAME = "telecom-agent"
APP_AUTHOR = "telecom-agent"
```

Replace line 27:
```python
DATA_DIR = Path(os.environ.get("TELECOM_AGENT_HOME", user_data_dir(APP_NAME)))
```

Replace lines 38-39:
```python
ASSIGNMENTS_DIR = Path(os.environ.get("TELECOM_HOMEWORK_DIR", str(DATA_DIR / "assignments")))
PAPERS_DIR = Path(os.environ.get("TELECOM_PAPERS_DIR", str(DATA_DIR / "papers")))
```

In `ensure_runtime_layout()`, replace the `old_fallback_dir` block (lines 129-131) with a legacy SJTU migration that copies any prior `sjtu-agent` data dir once:
```python
    legacy_sjtu_dir = Path(
        os.environ.get("TELECOM_AGENT_LEGACY_SJTU_HOME", user_data_dir("sjtu-agent"))
    )
    for name in list(legacy_runtime_files):
        legacy_runtime_files.setdefault(f"old::{name}", legacy_sjtu_dir / name)
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_paths_migration.py -v`
Expected: PASS (both tests).

- [ ] **Step 5: Commit**

```bash
git add telecom_agent/paths.py tests/test_paths_migration.py
git commit -m "feat: rename runtime paths to telecom-agent + migrate legacy sjtu data"
```

---

## Task 4: i18n message-catalog layer

**Files:**
- Create: `telecom_agent/i18n.py`
- Create: `telecom_agent/locales/en.json`
- Create: `telecom_agent/locales/fr.json`
- Test: `tests/test_i18n.py`

- [ ] **Step 1: Write the failing test**

```python
# tests/test_i18n.py
import telecom_agent.i18n as i18n


def test_default_language_is_en():
    i18n.set_language("en")
    assert i18n.get_language() == "en"
    assert i18n.t("cli.ready") == "Ready. Type your message."


def test_french_lookup():
    i18n.set_language("fr")
    assert i18n.t("cli.ready") == "Prêt. Tapez votre message."
    i18n.set_language("en")  # reset


def test_missing_key_returns_key():
    i18n.set_language("en")
    assert i18n.t("no.such.key") == "no.such.key"


def test_format_kwargs():
    i18n.set_language("en")
    assert i18n.t("cli.unknown_backend", name="x") == "Unknown backend: x"


def test_invalid_language_falls_back_to_en():
    i18n.set_language("de")  # unsupported
    assert i18n.get_language() == "en"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_i18n.py -v`
Expected: FAIL (`ModuleNotFoundError: telecom_agent.i18n`).

- [ ] **Step 3: Create `telecom_agent/locales/en.json`**

```json
{
  "cli.ready": "Ready. Type your message.",
  "cli.unknown_backend": "Unknown backend: {name}",
  "cli.no_api_key": "No LLM API key configured. Run `telecom-agent setup`.",
  "setup.choose_backend": "Choose an LLM backend (OpenAI-compatible base_url + api_key + model):"
}
```

- [ ] **Step 4: Create `telecom_agent/locales/fr.json`**

```json
{
  "cli.ready": "Prêt. Tapez votre message.",
  "cli.unknown_backend": "Backend inconnu : {name}",
  "cli.no_api_key": "Aucune clé API LLM configurée. Lancez `telecom-agent setup`.",
  "setup.choose_backend": "Choisissez un backend LLM (base_url + api_key + model compatibles OpenAI) :"
}
```

- [ ] **Step 5: Create `telecom_agent/i18n.py`**

```python
"""telecom_agent/i18n.py — tiny EN/FR message catalog.

Fixed UI strings go through t(key). LLM free-form replies are NOT translated
here; the agent is instructed to answer in the active language via prompt.
"""
from __future__ import annotations

import json
from pathlib import Path

_SUPPORTED = ("en", "fr")
_DEFAULT = "en"
_LOCALES_DIR = Path(__file__).resolve().parent / "locales"

_catalogs: dict[str, dict[str, str]] = {}
_current = _DEFAULT


def _load(lang: str) -> dict[str, str]:
    if lang not in _catalogs:
        path = _LOCALES_DIR / f"{lang}.json"
        try:
            _catalogs[lang] = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            _catalogs[lang] = {}
    return _catalogs[lang]


def set_language(lang: str) -> None:
    global _current
    _current = lang if lang in _SUPPORTED else _DEFAULT


def get_language() -> str:
    return _current


def t(key: str, **kwargs) -> str:
    text = _load(_current).get(key) or _load(_DEFAULT).get(key) or key
    if kwargs:
        try:
            return text.format(**kwargs)
        except (KeyError, IndexError):
            return text
    return text
```

- [ ] **Step 6: Run test to verify it passes**

Run: `pytest tests/test_i18n.py -v`
Expected: PASS (all 5 tests).

- [ ] **Step 7: Commit**

```bash
git add telecom_agent/i18n.py telecom_agent/locales tests/test_i18n.py
git commit -m "feat: add EN/FR i18n message-catalog layer"
```

---

## Task 5: Config `language` accessor, defaulting to env then "en"

**Files:**
- Modify: `telecom_agent/config.py` (add property after `telegram_allowed_ids`, ~line 154)
- Test: `tests/test_agent_config_default.py` (shared file with Task 6; create here)

- [ ] **Step 1: Write the failing test**

```python
# tests/test_agent_config_default.py
import telecom_agent.config as config_mod


def test_language_default_en(monkeypatch):
    store = config_mod.ConfigStore()
    monkeypatch.setattr(store, "get", lambda k, d=None: d)  # empty config
    assert store.language == "en"


def test_language_from_config(monkeypatch):
    store = config_mod.ConfigStore()
    monkeypatch.setattr(store, "get", lambda k, d=None: "fr" if k == "language" else d)
    assert store.language == "fr"


def test_language_invalid_falls_back(monkeypatch):
    store = config_mod.ConfigStore()
    monkeypatch.setattr(store, "get", lambda k, d=None: "de" if k == "language" else d)
    assert store.language == "en"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_agent_config_default.py -v`
Expected: FAIL (`AttributeError: 'ConfigStore' object has no attribute 'language'`).

- [ ] **Step 3: Edit `telecom_agent/config.py`**

Add inside `ConfigStore`, right after the `telegram_allowed_ids` property (around line 154):

```python
    # ── UI language ─────────────────────────────────────────────────────
    @property
    def language(self) -> str:
        lang = str(self.get("language", "en")).strip().lower()
        return lang if lang in ("en", "fr") else "en"
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_agent_config_default.py -v`
Expected: PASS (3 tests).

- [ ] **Step 5: Commit**

```bash
git add telecom_agent/config.py tests/test_agent_config_default.py
git commit -m "feat: add ConfigStore.language accessor (en/fr, default en)"
```

---

## Task 6: Drop the SJTU/Zhiyuan default from `load_agent_config`

**Files:**
- Modify: `telecom_agent/agent/chat_loop.py:23-160` (the `_ZHIYUAN_*` constants and the Zhiyuan branch in `load_agent_config`)
- Test: `tests/test_agent_config_default.py` (append)

Context: `load_agent_config()` currently resolves in order: `agent_config.json` → `ZHIYUAN_API_KEY` (defaulting `base_url` to `https://models.sjtu.edu.cn/api/v1`) → `DEEPSEEK_API_KEY`. We remove the Zhiyuan branch entirely; the generic `agent_config.json` and a generic `OPENAI_API_KEY` fallback remain.

- [ ] **Step 1: Read the current function**

Run: `sed -n '120,165p' telecom_agent/agent/chat_loop.py` (or open in editor)
Expected: see `_ZHIYUAN_DEFAULT_BASE`, `_ZHIYUAN_DEFAULT_MODEL`, the `zhiyuan_key = os.environ.get("ZHIYUAN_API_KEY")` branch returning `base_url=zhiyuan_base or _ZHIYUAN_DEFAULT_BASE`.

- [ ] **Step 2: Write the failing test (append to `tests/test_agent_config_default.py`)**

```python
def test_no_zhiyuan_default(monkeypatch, tmp_path):
    # No agent_config.json, only a generic OPENAI_API_KEY -> generic config, no sjtu url
    monkeypatch.delenv("ZHIYUAN_API_KEY", raising=False)
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    import telecom_agent.paths as paths
    monkeypatch.setattr(paths, "AGENT_CONFIG_PATH", tmp_path / "nope.json")
    import importlib, telecom_agent.agent.chat_loop as cl
    importlib.reload(cl)
    cfg = cl.load_agent_config()
    assert "sjtu" not in (cfg.get("base_url") or "").lower()
    assert cfg.get("api_key") == "sk-test"
```

- [ ] **Step 3: Run test to verify it fails**

Run: `pytest tests/test_agent_config_default.py::test_no_zhiyuan_default -v`
Expected: FAIL (no `OPENAI_API_KEY` branch yet; returns empty or deepseek).

- [ ] **Step 4: Edit `telecom_agent/agent/chat_loop.py`**

Delete the two module constants near line 23:
```python
_ZHIYUAN_DEFAULT_BASE  = "https://models.sjtu.edu.cn/api/v1"
_ZHIYUAN_DEFAULT_MODEL = "deepseek-chat"   # delete this line and the base line
```

In `load_agent_config()`, delete the entire `ZHIYUAN_API_KEY` branch (the block returning `base_url: zhiyuan_base or _ZHIYUAN_DEFAULT_BASE`). Replace it with a generic OpenAI fallback placed before the DeepSeek branch:
```python
    openai_key = os.environ.get("OPENAI_API_KEY", "").strip()
    if openai_key:
        return {
            "base_url": os.environ.get("OPENAI_BASE_URL", "").strip(),
            "api_key":  openai_key,
            "model":    os.environ.get("OPENAI_MODEL", "gpt-4o").strip(),
        }
```

Keep the existing DeepSeek branch as a secondary convenience fallback.

- [ ] **Step 5: Run test to verify it passes**

Run: `pytest tests/test_agent_config_default.py -v`
Expected: PASS (all tests including `test_no_zhiyuan_default`).

- [ ] **Step 6: Grep to confirm the SJTU LLM URL is gone from chat_loop**

Run: `git grep -n "models.sjtu" -- telecom_agent/agent/chat_loop.py`
Expected: no output. (The setup-wizard prompt text on line ~196 mentioning 致远一号 is also removed in this edit — replace it with `i18n.t("setup.choose_backend")` plus a neutral example `https://api.openai.com/v1`.)

- [ ] **Step 7: Commit**

```bash
git add telecom_agent/agent/chat_loop.py tests/test_agent_config_default.py
git commit -m "feat: drop Zhiyuan/SJTU LLM default, add generic OpenAI fallback"
```

---

## Task 7: CLI `--lang` global option wiring i18n

**Files:**
- Modify: `telecom_agent/cli.py` (in `build_parser`, add global arg; in `main`, call `i18n.set_language`)

- [ ] **Step 1: Edit `telecom_agent/cli.py` — add the global flag**

In `build_parser()`, right after `parser.add_argument("--version", ...)`:
```python
    parser.add_argument(
        "--lang",
        choices=["en", "fr"],
        default=None,
        help="UI language (en/fr); overrides config.json `language`",
    )
```

- [ ] **Step 2: Edit `telecom_agent/cli.py` — apply language early in `main`**

At the top of `main()`, after parsing args and before dispatch:
```python
    from telecom_agent import i18n
    from telecom_agent.config import cfg
    i18n.set_language(args.lang or cfg.language)
```

- [ ] **Step 3: Manual verification — EN**

Run: `telecom-agent --lang en doctor`
Expected: runs, prints JSON runtime paths (no crash). `data_dir` contains `telecom-agent`.

- [ ] **Step 4: Manual verification — FR language is active**

Run:
```bash
python -c "import sys; sys.argv=['telecom-agent','--lang','fr','doctor']; from telecom_agent.cli import main; main()" ; python -c "from telecom_agent import i18n; print(i18n.get_language())"
```
Expected: the doctor JSON prints; (the language is process-local, this just confirms `--lang fr` is accepted without error). A fuller end-to-end FR check happens in Phase 7 once UI strings are migrated.

- [ ] **Step 5: Commit**

```bash
git add telecom_agent/cli.py
git commit -m "feat: add --lang global flag wiring i18n language selection"
```

---

## Task 8: Delete fully-independent dead modules + clean references

**Files:**
- Delete: `telecom_agent/news_aggregator/`, `telecom_agent/sjtu_templates/`, `get_shiyuan_api.py`
- Modify: `telecom_agent/cli.py` (remove `news-digest` subcommand + `_cmd_news_digest`)
- Modify: `scripts/telegram_bot.py` (remove `/news*` handlers + `log_conversation` import)
- Modify: `scripts/daily_report.py` (remove any `news_aggregator` import)

> **RED LINE:** deletion requires explicit user confirmation per project rules. Before running the `git rm` commands below, confirm with the user the exact paths in this task. Do not proceed silently.

- [ ] **Step 1: Confirm there are no other importers**

Run: `git grep -n "news_aggregator\|sjtu_templates\|get_shiyuan_api"`
Expected: a finite list. Every hit outside the files in this task must be neutralized in Step 3 before deletion.

- [ ] **Step 2: Delete the modules**

```bash
git rm -r telecom_agent/news_aggregator telecom_agent/sjtu_templates
git rm get_shiyuan_api.py
```

- [ ] **Step 3: Remove references**

In `telecom_agent/cli.py`: delete `_cmd_news_digest` and its `_add_passthrough_parser(subparsers, "news-digest", ...)` line.

In `scripts/telegram_bot.py`: delete the `@bot.message_handler(commands=["news"])`, `["news_block"]`, `["news_unblock"]`, `["news_reset"]` handlers; delete the `cmd_news` function bodies; remove the `from telecom_agent.news_aggregator...` and `log_conversation` import + call (the `try/except` block near the end of `_streamed_turn`); remove the `news*` entries from the `set_my_commands([...])` list.

In `scripts/daily_report.py`: delete any `from telecom_agent.news_aggregator import ...` line and the code path that uses it (if a `--news` flag exists, drop it).

- [ ] **Step 4: Verify no dangling references**

Run: `git grep -n "news_aggregator\|sjtu_templates\|get_shiyuan_api\|news_digest"`
Expected: no output.

- [ ] **Step 5: Import-check + test suite**

Run:
```bash
python -c "import telecom_agent.cli; print('ok')"
pytest -q
```
Expected: `ok`; pytest collects and runs (delete any test file that targeted the removed modules, e.g. news tests, in Task 10).

- [ ] **Step 6: Commit**

```bash
git add -A
git commit -m "chore: remove news_aggregator, sjtu_templates, get_shiyuan_api + refs"
```

---

## Task 9: Rewrite `.env.example`, `config.example.json`, `requirements.txt`

**Files:**
- Modify: `.env.example`, `config.example.json`, `requirements.txt`

- [ ] **Step 1: Overwrite `.env.example`**

```bash
# Copy this file to .env and fill in real values (.env is git-ignored)

# ── Télécom Paris credentials (SAML IdP login; used in Phase 2+) ─────────
TELECOM_USERNAME=your_telecom_paris_login
TELECOM_PASSWORD=your_password

# ── LLM backend (any OpenAI-compatible endpoint, or Anthropic) ───────────
# Preferred: configure via `telecom-agent setup` (writes agent_config.json).
# Or set one of these env fallbacks:
OPENAI_API_KEY=sk-...
# OPENAI_BASE_URL=https://api.openai.com/v1
# OPENAI_MODEL=gpt-4o
# ANTHROPIC_API_KEY=sk-ant-...

# ── UI language: en | fr (default en) ───────────────────────────────────
# Set in config.json ("language": "fr") or pass --lang fr on the CLI.
```

- [ ] **Step 2: Overwrite `config.example.json`**

```json
{
  "_comment": "Copy to config.json and fill real values. config.json is git-ignored.",

  "language": "en",

  "moodle_base_url": "https://moodle.ip-paris.fr",
  "moodle_token": "",

  "synapses_base_url": "https://synapses.ip-paris.fr",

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

> Note: `moodle_token` / `synapses_base_url` are placeholders for Phases 3–4; Slack keys for Phase 6. Listing them now keeps the example aligned with the target schema. They are unused until those phases.

- [ ] **Step 3: Edit `requirements.txt` — add Slack, drop CN-only bots**

Add: `slack-bolt>=1.18.0`
Remove: `lark-oapi>=1.4.0`, `qq-botpy>=1.2.1` (feishu/qq bots are deleted in Phase 5; removing the deps now is safe since Phase 1 doesn't import them — but if `scripts/feishu_bot.py` / `scripts/qq_bot.py` still exist and are imported by anything, defer this removal to Phase 5). **Verify first:**

Run: `git grep -n "lark_oapi\|botpy" -- "*.py"`
If only `scripts/feishu_bot.py` / `scripts/qq_bot.py` reference them (both deleted in Phase 5), it is safe to remove the deps now. Otherwise leave them and remove in Phase 5.

- [ ] **Step 4: Reinstall + import-check**

Run:
```bash
pip install -e . --quiet
python -c "import telecom_agent; print('ok')"
```
Expected: `ok`.

- [ ] **Step 5: Commit**

```bash
git add .env.example config.example.json requirements.txt
git commit -m "chore: rewrite example config/env + deps for telecom-agent skeleton"
```

---

## Task 10: Fix/remove affected tests + full smoke verification

**Files:**
- Modify/Delete: tests under `tests/` that asserted SJTU URLs or removed modules
- Test: whole suite

- [ ] **Step 1: Identify SJTU-coupled tests**

Run: `git grep -ln "oc.sjtu\|icourse\|shuiyuan\|news_aggregator\|zhiyuan\|models.sjtu" -- tests`
Expected: a list (e.g. `tests/test_config.py`, `tests/test_icourse_ddl.py`).

- [ ] **Step 2: Triage each**

For each hit:
- If it tests a module deleted in Task 8 (news) → `git rm` the test file.
- If it asserts a now-removed default (e.g. `models.sjtu` LLM base, `canvas_base_url == https://oc.sjtu.edu.cn`) → either delete the assertion or mark the test `@pytest.mark.skip(reason="campus rewrite pending Phase 2-4")` if it targets `ddl_checker`/`login` behavior that Phase 1 intentionally leaves unchanged.

Decision rule: Phase 1 must not leave a *failing* suite, and must not leave a *misleadingly green* SJTU assertion. Skip-with-reason is acceptable only for campus scraper tests deferred to Phases 2–4.

- [ ] **Step 3: Run the full suite**

Run: `pytest -q`
Expected: all green (passed or explicitly skipped-with-reason). No failures, no errors.

- [ ] **Step 4: Smoke-test the CLI end to end**

Run:
```bash
telecom-agent doctor
telecom-agent --version
telecom-agent --lang fr doctor
```
Expected: `doctor` prints JSON with `data_dir` containing `telecom-agent`; `--version` prints `telecom-agent <version>`; `--lang fr` runs without error.

- [ ] **Step 5: Smoke-test a real LLM turn (no campus tools needed)**

Set a working backend (e.g. `OPENAI_API_KEY` or `agent_config.json`), then:
```bash
echo "say hello in one word" | telecom-agent chat
```
Expected: a model reply prints (confirms multi-backend client + chat loop work post-rename). If no key is available, skip this step and note it.

- [ ] **Step 6: Final grep audit for Phase-1 scope**

Run: `git grep -in "sjtu_agent" -- "*.py" "*.toml"`
Expected: no output. (Note: `sjtu`/`jaccount`/`oc.sjtu` references inside `ddl_checker.py`, `login.py`, `prompts.py`, and bot scripts are EXPECTED to remain — they are Phases 2–5. Phase 1 only guarantees the *package identifier* `sjtu_agent` is gone.)

- [ ] **Step 7: Commit**

```bash
git add -A
git commit -m "test: fix/skip SJTU-coupled tests + green suite for telecom skeleton"
```

---

## Phase 1 Done — Definition of Done

- `telecom-agent` CLI runs; package imports as `telecom_agent`.
- `pytest -q` is fully green (passed or skipped-with-reason).
- LLM works against any OpenAI-compatible / Anthropic backend with no SJTU default URL anywhere in `chat_loop.py`.
- `--lang fr` / `config.json "language"` selects language; i18n catalog layer in place (UI string *migration* is incremental, completed in Phase 7).
- `news_aggregator`, `sjtu_templates`, `get_shiyuan_api` deleted.
- Runtime data dir is `telecom-agent`, with one-time migration from a prior `sjtu-agent` dir.

**Not done (later phases):** campus scrapers still SJTU (Phases 2–4), `SYSTEM_PROMPT` still SJTU (Phase 5), feishu/wechat/qq bots still present (Phase 5), Slack bot (Phase 6), full UI-string FR translation (Phase 7).

---

## Self-Review

- **Spec coverage (Phase 1 rows):** rename ✓ (T1/T2/T3), LLM multi-backend default ✓ (T6, `_make_client` already multi-backend), i18n framework ✓ (T4/T5/T7), delete independent modules ✓ (T8), example config/schema `language` ✓ (T5/T9). Verification points from spec §4 row 1 (`pytest`, `doctor`, multi-backend chat, `--lang fr`) all covered in T10.
- **Placeholder scan:** no TBD/TODO; the `moodle_token`/`slack_*` keys in `config.example.json` are explicitly labelled as forward-declared schema, not Phase-1 work.
- **Type/name consistency:** `i18n.t/set_language/get_language` used identically in T4 (def), T6 (setup prompt), T7 (cli). `ConfigStore.language` defined T5, used T7. `TELECOM_AGENT_HOME` consistent across T3/T9.
- **Deferred-by-design:** `lark-oapi`/`qq-botpy` removal is gated on a grep check (T9 S3) to avoid breaking still-present Phase-5 scripts.

---

## Execution Record (2026-06-07, subagent-driven)

All tasks executed on `fork/telecom-agent`. Final state: `pytest -q` → **56 passed**; `telecom-agent --version` → `telecom-agent 0.2.0-rc7`; `--lang fr doctor` runs; no `sjtu_agent` identifier remains in `*.py`/`*.toml`.

**Commits (in order):**
- `1c21b6f` T1 rename package dir
- `9a7a09f` T2 imports `sjtu_agent`→`telecom_agent` (54 files)
- `8b238bc` T3 runtime paths + legacy sjtu data migration
- `934d963` T4 EN/FR i18n catalog
- `3317189` T5 `ConfigStore.language`
- `dd53fbe` T6 drop Zhiyuan/SJTU LLM default + generic OpenAI fallback
- `93aa881` T7 `--lang` global flag
- `a82bc5a` T8 (reduced) remove orphaned `get_shiyuan_api.py`
- `1968ae4` T9 example config/env + deps
- `a4a0c0f` T10 CLI prog name `sjtu-agent`→`telecom-agent`

**Deviations from the written plan (user-approved):**
1. **T8 scope reduced.** Plan deleted `news_aggregator/` + `sjtu_templates/` + `get_shiyuan_api.py`. User chose to **keep** `news_aggregator` (entire news feature, incl. `news_digest`, telegram `/news*`, `config.news_digest_config`, scheduler service) and **defer** `sjtu_templates/`. Only the truly-orphaned `get_shiyuan_api.py` was deleted. Reason for the templates deferral: `sjtu_templates/` is NOT fully independent — it's referenced by `telecom_agent/overleaf_client.py` and `scripts/feishu_bot.py`, both Phase-5 deletions. The plan's "fully-independent" label for `sjtu_templates` was wrong. → news cleanup + sjtu_templates/overleaf now belong to **Phase 5**.
2. **T9 deps.** `lark-oapi`/`qq-botpy` kept (gate confirmed feishu/qq scripts still import them); only `slack-bolt` added — as the plan's own gate intended.
3. **Extra fix (not a numbered task).** CLI `prog`/description carried the literal `sjtu-agent` display name, surfacing in `--version`/`--help`; renamed to `telecom-agent` to meet the DoD `--version` requirement (`a4a0c0f`).

**Environment note:** repo had no `.venv`; default `python` was 3.9 (project needs ≥3.10) with no deps. Created project-local `.venv` (Python 3.12) and installed a curated runtime+pytest set via `pip install -e . --no-deps` for verification. Heavy/optional deps (playwright, browser-use, langchain, telebot, lark/qq, mcp, docx/fpdf/qrcode, slack-bolt) are NOT installed — Phase 1 verification doesn't exercise them.

**DoD reconciliation:** the "deleted" bullet now reads, accurately: only `get_shiyuan_api` deleted in Phase 1; `news_aggregator` retained by user choice; `sjtu_templates` deferred to Phase 5. All other DoD bullets met.
