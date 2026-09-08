# Telecom Agent

English | [Français](README_FR.md) | [简体中文](README_CN.md)

A campus assistant for **Télécom Paris / IP Paris**, with an LLM-powered chat,
Moodle assignment deadlines, SynapseS schedules and grades, reminders, email,
Telegram and WeChat bots, and a local web configuration interface.

**Télécom Paris is currently connected. Other schools' accounts and mailboxes
can be saved independently, but their login, academic queries and multi-mailbox
operations are not implemented.**

This project is a fork of an SJTU campus assistant. The Python package is
`telecom_agent` and the command is `telecom-agent`.

Read the [complete user guide](docs/GUIDE.en.md) for configuration, commands,
language settings, troubleshooting and current limitations.

## Installation

You need Git and **Python 3.10 or newer**. Download the project:

```bash
git clone https://github.com/pursuingz/ipp-agent.git
cd ipp-agent
```

Windows PowerShell:

```powershell
powershell -ExecutionPolicy Bypass -File .\install\install.ps1
```

macOS / Linux:

```bash
bash install/install.sh
```

The installer first selects a language and checks for existing instances, then
creates a project-local `.venv`, installs the package and Playwright Chromium,
and continues the setup wizard. See the user guide for
manual installation. On macOS/Linux, `--no-setup` skips the wizard and
`--skip-playwright` skips Chromium installation.

## First Setup

The first interactive setup asks in English whether you prefer **简体中文,
English or Français**, before the read-only local instance check. The preference
is saved for the selected instance's wizard, CLI, web interface, bots and
notifications. School pages, original content and third-party logs keep their language.

If the check conclusively finds no existing instance, setup continues without
an inventory report, conflict menu or full feature inventory. Checks still run,
and background changes still require per-service confirmation. Otherwise, choose one of four actions:

1. **Use the old installation:** keep its entrypoint and end setup here.
2. **Take over and preserve data:** use this installation with the old instance's data.
3. **Create an independent instance:** start with fresh settings and separate data, tasks and web port.
4. **Exit:** leave existing installations unchanged.

An incomplete or permission-denied check is not proof that no instance exists;
unknown tasks are not automatically taken over. An already bound installation
continues with its selected instance.

Follow the prompts to configure:

1. Your model provider, API key and model. An LLM API account is needed for chat.
2. Your Télécom Paris campus login and password.
3. Your optional school mailbox, whose address may differ from the campus login.
4. Optional accounts and mailboxes for other schools, saved for future integration.

Existing settings are retained only in the instance you choose. An independent
instance does not silently import credentials from an old checkout or inherited
environment. Passwords are entered through hidden prompts.

Only a clean first installation or a takeover may be offered as the default
`telecom-agent` command, after setup finishes successfully in that installer
session and you explicitly consent to its PATH change. An earlier completed setup
does not authorize a later installer run. An independent instance never replaces that default.
From its own directory, use `.\.venv\Scripts\telecom-agent.exe` on Windows or
`./.venv/bin/telecom-agent` on macOS/Linux; `python -m telecom_agent` also works
when `python` belongs to that instance's selected virtual environment.

Then log in to the school:

```bash
telecom-agent login --school telecom-paris --show
```

The `--show` flag displays the browser. Saved configuration is not proof of a
successful connection; use the actual login result to verify access.

## Everyday Use

```bash
telecom-agent                    # Start a conversation
telecom-agent ddl                # Assignment deadlines
telecom-agent schedule           # This week's schedule
telecom-agent grades             # Grades
telecom-agent doctor             # Runtime paths and configuration status
telecom-agent web                # Local UI at this instance's assigned port
```

Campus commands can be used without an LLM key; chat and bots require one.
Run `telecom-agent --help` for all commands. Use `telecom-agent --lang fr ddl`
to change the language for one invocation without changing your preference.

## School and Email Settings

You can configure individual accounts later without repeating model setup:

```bash
telecom-agent setup --school
telecom-agent setup --email
telecom-agent setup --school telecom-paris --email
telecom-agent setup --school polytechnique
```

Without a school ID, a numbered school selector is shown. Existing values can
be kept or edited. These commands do not install dependencies, test live
connections or start a chat.

Other schools' information stays separate from the Télécom Paris account and
mailbox. Saving it does not enable unsupported integrations.

## Optional Features and Safety

- Telegram and WeChat bots share the assistant's tools; optional dependencies
  and account setup are described in the guide.
- Daily reports, reminders, proactive notifications and email monitoring can
  run as background services. Setup asks per service; use
  `telecom-agent install-daemons --services remind-check` to request only reminders.
- User reminders fire at their specified time, not 30 minutes early, with at most
  five minutes of catch-up. `telecom-agent remind-check --test` sends nothing and
  does not consume notification state. Desktop/Telegram provider acceptance is
  not proof of display or receipt; scheduled WeChat reminders are not connected.
- Ask the assistant about availability with `check_setup` or
  `get_capability_details(name="reminders")`. These share passive capability
  evidence, not a claim that configured services have been verified or messages delivered.
- `telecom-agent mcp` exposes campus tools to other AI agents. External MCP
  servers and prompt-based skills can also be registered.
- MATLAB figure generation is available when MATLAB is installed and
  `MATLAB_PATH` is configured.

On Windows, taking over an old task requires explicit confirmation for that
service before its definition is backed up and the selected old task is disabled.
Old files are not deleted, and unselected services are left untouched. Keep the
old folder while setup warns of pending old tasks. Linux/macOS support new
instance-owned systemd/launchd definitions but refuse existing-task takeover;
managed psmux is unsupported. Native Windows notification display has not been
manually verified. The guide details these platform limits.

Interactive CLI Python execution requires explicit confirmation and runs with
your current account's permissions; it is not sandboxed. Web and bot entrypoints
reject arbitrary Python execution. Email sending does not yet have the same
host-enforced confirmation gate. Email monitoring can send subjects and body
previews to Telegram. Review the guide's security and privacy notes before use.

## Runtime Data

Each installation's `.telecom-instance.json` binds it to an instance without
containing credentials. Fresh managed instances keep configuration and state under:

- Linux: `~/.local/share/telecom-agent/instances/<id>`
- macOS: `~/Library/Application Support/telecom-agent/instances/<id>`
- Windows: usually `%LOCALAPPDATA%\telecom-agent\telecom-agent\instances\<id>`

`telecom-agent doctor` prints the actual paths. `TELECOM_AGENT_HOME` overrides
the runtime directory for explicit legacy/custom use. Takeover retains the old
data directory; a new independent instance does not automatically migrate old
settings. Do not commit installation bindings or use a new clone to reset old data.

Do not commit credentials, runtime state or screenshots containing secrets.
Never replace your saved configuration with an example file to reset setup.

## Development

Shared project rules and architecture are in [AGENTS.md](AGENTS.md).
See the [service reload note](docs/reload-after-code-changes.md) after editing
code used by a running daemon.

```bash
python -m pytest
```

On Windows, use the project virtual environment:

```powershell
.\.venv\Scripts\python.exe -m pytest
```

Automated tests do not replace real school, mailbox and bot acceptance testing.
