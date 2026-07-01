# Telecom Agent

A deployable campus assistant for **Télécom Paris / IP Paris**: an LLM-powered
CLI chat interface that aggregates assignment deadlines, class schedules and
grades across schools (Moodle Web Services + SynapseS), plus a daily report,
reminder and proactive-care daemons, an email watcher, Telegram / WeChat bots, a
local web config UI, and an MCP server for AI-agent integration.

> This project is a fork of an SJTU campus assistant, re-homed in-place onto
> Télécom / IP Paris. The Python package is `telecom_agent/` and the CLI entry
> point is `telecom-agent`.

## Install

macOS / Linux:

```bash
git clone https://github.com/pursuingz/ipp-agent.git && cd ipp-agent && bash install/install.sh
```

Windows PowerShell:

```powershell
git clone https://github.com/pursuingz/ipp-agent.git; cd ipp-agent; powershell -ExecutionPolicy Bypass -File .\install\install.ps1
```

The installer creates `.venv`, installs the package in editable mode, installs
Playwright Chromium, and then launches the `telecom-agent setup` wizard.

Advanced options (install without setup / skip Chromium):

```bash
bash install/install.sh --no-setup
bash install/install.sh --skip-playwright
```

Manual install:

```bash
python3 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -U pip && pip install -e .
telecom-agent setup
```

## Configuration

Credentials live in `.env` inside the runtime data directory (`.env.example` is
the minimal template). Core keys:

```bash
# School login (pattern: SCHOOL_<ID>_USERNAME / _PASSWORD)
SCHOOL_TELECOM_PARIS_USERNAME=your-id
SCHOOL_TELECOM_PARIS_PASSWORD=your-password

# LLM (OpenAI-compatible endpoint; pick one)
OPENAI_API_KEY=...
OPENAI_BASE_URL=...
OPENAI_MODEL=...
# or use DeepSeek:
DEEPSEEK_API_KEY=...
```

`telecom-agent setup` walks you through saving the LLM config and school
credentials. Then run `telecom-agent login` to complete the Playwright SSO flow
(cerbère/WAYF); the session is persisted and reused by `ddl` / `schedule` /
`grades`.

## Common commands

```bash
telecom-agent                # interactive chat (default)
telecom-agent doctor         # print runtime paths and setup status (--check probes sessions)
telecom-agent login          # authenticate to enabled schools (Playwright SSO)
telecom-agent ddl            # aggregate Moodle assignment deadlines
telecom-agent schedule       # aggregate the SynapseS class schedule
telecom-agent grades         # aggregate SynapseS grades
telecom-agent daily-report   # generate/send the daily report (--type morning|noon|evening)
telecom-agent web            # open the local web config UI (localhost:7860)
telecom-agent telegram-bot   # start the Telegram bot
telecom-agent wechat-bot     # start the WeChat ilink bot
telecom-agent email-watcher  # watch the mailbox and push new mail over Telegram
telecom-agent mcp            # start the MCP server
telecom-agent install-daemons  # install background services for this platform
telecom-agent update         # pull latest code and reinstall
```

Run `telecom-agent --help` for the authoritative list. Pass `--lang en|fr|zh` to
override the UI language.

## MCP & skill extensions

- `telecom-agent add-mcp-server <id> ...`: register an external MCP server
  (stdio / sse / http)
- `telecom-agent add-skill <name> ...` / `list-skills` / `manage-skill`: manage
  prompt-only skills

The chat agent itself is also exposed as an MCP server providing campus query
tools (`get_ddls` / `get_schedule` / `get_grades`) for other AI agents.

## Background services

```bash
telecom-agent install-daemons                 # install this platform's services
telecom-agent install-daemons --services ...  # install a subset
telecom-agent install-daemons --daily-report-time 22:00
```

- **macOS / Linux**: generates and loads launchd / systemd services.
- **Windows**: defaults to Task Scheduler; `--backend psmux` manages resident
  processes via detached sessions instead.

## Email notifications

Set `EMAIL_USERNAME` (the full mailbox address
`firstname.lastname@telecom-paris.fr`, which **differs** from the SSO login id)
and `EMAIL_PASSWORD` (shared IMT Zimbra `z.imt.fr`, IMAP 993 / SMTP 587
STARTTLS), then `telecom-agent email-watcher` watches your inbox and pushes new
mail over Telegram.

## MATLAB figures (optional)

With MATLAB installed and `MATLAB_PATH` set, the chat agent can call MATLAB to
generate figures.

## Runtime data

Config and state live in the platform-standard user data directory:

- Linux: `~/.local/share/telecom-agent`
- macOS: `~/Library/Application Support/telecom-agent`
- Windows: `%APPDATA%/telecom-agent`

Override with `TELECOM_AGENT_HOME`. On first run, legacy files are migrated from
the project root (and from a legacy data directory when present).

## Development

```bash
pytest                       # run all tests
telecom-agent doctor         # inspect runtime paths and config
```

See [`CLAUDE.md`](CLAUDE.md) for the developer-facing architecture guide; design
and phased implementation records live under `docs/superpowers/`.
