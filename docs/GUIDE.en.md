# Telecom Agent User Guide (English)

English | [Français](GUIDE.fr.md) | [简体中文](GUIDE.zh-CN.md)

[Project overview](../README.md)

A command-line campus assistant for Télécom Paris / IP Paris students. It aggregates
**assignment deadlines (Moodle)** and **schedules and grades (SynapseS)** across schools,
and provides an **LLM chat assistant** that can use these capabilities, along with
Telegram and WeChat bots.

> Applies to the instance management and capability-status update (2026-09-08).
> Commands use `telecom-agent` from the selected instance's environment (§2.1).

---

## 1. What It Can Do

| Capability | Command | Data source |
|---|---|---|
| Assignment deadline aggregation | `telecom-agent ddl` | Moodle (IP Paris) assignments |
| Class schedule | `telecom-agent schedule` | SynapseS calendar |
| Grades | `telecom-agent grades` | SynapseS transcript |
| Chat assistant | `telecom-agent` (default) or `telecom-agent chat` | All three above, plus reminders, email, code execution, and more |
| Bots | `telecom-agent telegram-bot` / `wechat-bot` | Same as the chat assistant |

Multi-school design: commands **iterate over all enabled schools**. Deadlines are
combined, while schedule and grade conflicts are resolved by `priority` (lower
numbers take precedence). Only `telecom-paris` is currently integrated. Other
schools, such as polytechnique, currently support only separate storage of campus
account and mailbox details; they remain disabled pending integration. Saving
these details does not enable live campus login, academic queries, or sending,
receiving, and monitoring email across multiple mailboxes.

---

## 2. Quick Start (Installation)

**Python ≥ 3.10** is required. The installation scripts create a `.venv` and install
the project in editable mode.

First, download the project from GitHub and enter its directory:

```bash
git clone https://github.com/pursuingz/ipp-agent.git
cd ipp-agent
```

```powershell
# Windows
powershell -ExecutionPolicy Bypass -File .\install\install.ps1
```
```bash
# macOS / Linux
bash install/install.sh
```

Manual installation:
```bash
python -m venv .venv
# Windows: .venv\Scripts\activate    macOS/Linux: source .venv/bin/activate
pip install -e .
python -m telecom_agent setup
```

Login requires **Playwright + Chromium** for automated browser authentication.
If the installation script did not install them, add them manually:
```bash
pip install playwright && python -m playwright install chromium
```

After completing setup, run `telecom-agent doctor` to inspect runtime paths
and configuration status.

### 2.1 Choose an Installation and Instance

On an unbound installation, interactive setup asks for your language **before**
the read-only local preflight. If discovery conclusively finds no existing
instance, it goes straight to normal configuration without an inventory report,
conflict menu or full feature inventory. Checks still run, and background changes
still require per-service confirmation. Otherwise, the four choices are:

| Choice | Effect |
|---|---|
| Use the old installation | Keep its entrypoint and end this installation's setup |
| Take over and preserve data | Bind this installation to the old instance and retain its data directory |
| Create an independent instance | Start with fresh settings, a separate data directory, task names and web port |
| Exit | Leave existing installations unchanged |

Discovery checks known local locations and tasks, not every clone on disk.
Incomplete checks, damaged configuration or permission errors are not an empty
result; unknown tasks are not automatically replaced. Canceling preflight does
not change existing credentials, tasks or PATH. Downloaded files are not deleted.

The `.telecom-instance.json` file in each installation records its binding,
without credentials; do not commit it. A bound installation continues using its
instance without repeating the choice menu. Independent instances do not import
credentials from old checkouts or inherited environments. Separate instances
do not make it safe to run two bots with the same account/token simultaneously.

**Default command:** the installer may offer to update PATH only after setup
finishes successfully in that installer session, with explicit consent, for a
clean first installation or a takeover. An earlier completed setup does not
authorize a later installer run.
An independent instance never replaces the existing default command. From the
chosen installation's directory, you can always address its environment directly:

```powershell
.\.venv\Scripts\telecom-agent.exe doctor
```
```bash
./.venv/bin/telecom-agent doctor
```

Alternatively, use `python -m telecom_agent doctor` with that instance's virtual
environment selected. Replace `doctor` with `setup`, `web` or another command as
needed. Changing directories alone does not change which `telecom-agent` PATH resolves.

---

## 3. Configuration (LLM, Schools, and Credentials)

The files `config.json`, `agent_config.json`, and `.env` live in the **selected
instance's runtime data directory**, not in its source checkout. Fresh managed
instances normally use:

- Linux: `~/.local/share/telecom-agent/instances/<id>`
- macOS: `~/Library/Application Support/telecom-agent/instances/<id>`
- Windows: `%LOCALAPPDATA%\telecom-agent\telecom-agent\instances\<id>`

`telecom-agent doctor` is authoritative. Takeover retains the previous data
directory, which may use an older layout. Explicit `TELECOM_AGENT_HOME` remains
supported for legacy/custom directories. A new clone follows the decision flow
in §2.1: an independent instance starts fresh, without automatically migrating
old settings or credentials; takeover deliberately retains the chosen data.

> After instance selection, `telecom-agent setup` checks **LLM → Télécom Paris
> campus account and optional mailbox → optional additional schools → Playwright**.
> Existing settings are preserved. After the primary school step, it asks whether
> to add other schools; the default is no. This option is still offered if the
> primary school account is already configured or you skipped mailbox setup.
> A mailbox is not required for campus queries. Normal first-time setup
> automatically initializes a missing school registry (§3.2).

Setup uses concise output for both new and reused installations, including
noninteractive runs. All passive checks still run; healthy dependency details,
runtime paths and the full feature catalog are available by entering `status`
in interactive setup. Failures and unresolved old-task warnings remain visible.
The final summary distinguishes saved/reused settings from verified connections
and shows school/mailbox follow-up commands once; `help` repeats that guidance.
**Completing the wizard does not mean every feature is ready.** Once local
campus settings are complete, run `telecom-agent login` to verify actual access.

Background changes still require individual opt-in confirmation (§9.2), with
Enter defaulting to no. Reminder checks, old-task takeover and Web login autostart
are explained before consent. Saving task settings does not prove activation or
notification delivery; write-only mode reports saved definitions/settings only.
Skipped tasks stay unchanged, and pending takeover means keeping the old installation.

### 3.1 LLM Backend (Required for the Chat Assistant)

The tool **does not include** an LLM; you need your own API key. The simplest option
is `telecom-agent setup`, which guides you through entering a key, choosing a model,
testing connectivity, and saving the settings to `agent_config.json`. You can also
configure them manually in `.env`. Configuration precedence is:
`agent_config.json` > `OPENAI_*` > `DEEPSEEK_*`.

The wizard currently defaults to DeepSeek (OpenAI-compatible), with the following
two model presets. Use a model that is actually available to your API account:
```ini
DEEPSEEK_API_KEY=sk-...
DEEPSEEK_MODEL=deepseek-v4-flash   # Current wizard default; the other preset is deepseek-v4-pro
# DEEPSEEK_BASE_URL=https://api.deepseek.com
```
You can also use OpenAI, any compatible API, or Anthropic Claude (model names
starting with `claude`):
```ini
OPENAI_API_KEY=sk-...
# OPENAI_BASE_URL=https://api.openai.com/v1
# OPENAI_MODEL=gpt-4o
# ANTHROPIC_API_KEY=sk-ant-...
```
> Use `/model` in chat to change the model, Base URL, or key at any time.
> Running only `ddl` / `schedule` / `grades` / `login` does not require an LLM key;
> only `chat` and the bots need one.

**Saved model settings do not prove that a real API connection has been verified.**
Entering model settings interactively triggers a connection test. When reusing
existing settings or saving settings through command-line options, configuration
status alone does not establish that an API call has succeeded.

### 3.2 Targeted School and Mailbox Setup

Normal `setup` initializes the default schools only when `config.json`
**has no `schools` field at all**. It enables Télécom Paris and adds the packaged
Moodle / SynapseS settings; other built-in schools are disabled. An explicitly
saved empty list, disabled states, custom schools, service URLs, priorities, and
language settings are all preserved. Do not overwrite a user's `config.json`
with `config.example.json`; you do not need to copy the example manually to log in.

To add or update account details later, use these commands directly:

| Command | Purpose |
|---|---|
| `telecom-agent setup --school` | Choose a school from a numbered list, then configure its campus account and optional mailbox |
| `telecom-agent setup --school polytechnique` | Configure this school's details directly; they are saved only, pending integration |
| `telecom-agent setup --email` | Choose a school, then configure only its mailbox without re-entering the campus account |
| `telecom-agent setup --school telecom-paris --email` | Configure only the primary Télécom Paris mailbox |

The school list distinguishes between saved account details and an available
integration. For schools that are not yet integrated, the limitations are explained
before credentials are collected; saving an account does not automatically enable
the school. Setting `enabled: true` cannot add support for a school with no actual
adapter.

These targeted commands do not reconfigure the LLM or install a browser or
background services. They exit when finished without starting chat. You can keep
or change existing details; pressing Enter at an existing password prompt keeps
the password without displaying it. Changing only a mailbox leaves the campus
account untouched and does not overwrite another school's account or mailbox.
Do not put passwords in command-line arguments.

Even if you do not add other schools during normal setup, the wizard shows the
commands for configuring schools and mailboxes later. Using `--yes` or
non-interactive input does not introduce additional prompts. To edit accounts
interactively, run the targeted commands above in a terminal.

### 3.3 Per-School Credentials (`.env`, Never Commit to Git)

Keys follow the pattern `SCHOOL_<SCHOOL_ID_IN_UPPERCASE_WITH_HYPHENS_REPLACED_BY_UNDERSCORES>_USERNAME / _PASSWORD`:
```ini
SCHOOL_TELECOM_PARIS_USERNAME=your-telecom-login
SCHOOL_TELECOM_PARIS_PASSWORD=your-password
```
> Credentials are stored only in the local `.env`, not uploaded or included in
> logs or source code.

For first-time configuration, run `telecom-agent setup` directly. Both campus and
mailbox passwords are entered with terminal input hidden. To prefill usernames,
you can use the automated setup options `--school-username` / `--email-username`;
see `telecom-agent setup --help` for the full list. Campus and mailbox passwords
have no command-line options. If your campus account is already configured and
you want to add a mailbox later, run
`telecom-agent setup --school telecom-paris --email`. The primary mailbox still
uses these fields:

```ini
EMAIL_USERNAME=firstname.lastname@telecom-paris.fr
EMAIL_PASSWORD=your-mailbox-password
```

The email address usually differs from the cerbère login name. Login, deadlines,
schedules, and grades remain available without a configured mailbox. Other
schools' mailboxes are stored separately under their own
`SCHOOL_<ID>_EMAIL_USERNAME` / `SCHOOL_<ID>_EMAIL_PASSWORD` keys and do not overwrite
Télécom Paris's `EMAIL_USERNAME` / `EMAIL_PASSWORD`. These additional mailboxes
are currently saved only, pending integration; they are not validated against
Télécom Paris mail servers. Existing email reading, sending, and monitoring still
use only the primary Télécom Paris mailbox.

### 3.4 Web Configuration

Run `telecom-agent web` to open the local configuration page, where you can save
LLM provider settings, campus accounts, optional mailboxes, and bot settings.
Use the address it prints: managed instances have their own assigned port, not
necessarily `7860`. `--port` is an explicit override; do not choose a port already in use.
The LLM options include the existing DeepSeek, OpenAI, and Anthropic presets,
as well as custom compatible APIs.

The web form and chat use the same configuration resolution rules: explicitly
saved settings take precedence, and missing fields are filled from the selected
provider's environment configuration and presets, including `*_BASE_URL` /
`*_MODEL`. If a legacy configuration does not specify a provider but includes
an official API URL, the corresponding provider is identified and its environment
key is used. When there is no saved LLM configuration, the web interface checks
for keys in the order DeepSeek, Anthropic, OpenAI; see §3.1 for the CLI environment
fallback order. Save a complete configuration in the web interface so that the
CLI and web interface subsequently use the same `agent_config.json`.

Leaving API Key blank for the same provider preserves its saved key. Switching
providers clears the previous provider's key, URL, and model, then uses the new
form values and the new provider's defaults. A custom API requires you to supply
its key, model, and URL; it does not borrow keys from other providers. The status
indicates whether the configuration is complete; use the connection test to
verify actual connectivity.

---

## 4. Login (The Essential Step)

```bash
telecom-agent login --school telecom-paris
# Omit --school to log in to all enabled schools
```

The command uses Playwright to complete the school's SSO login and obtain a
**Moodle WS token** for `ddl`. It supports the current Télécom Paris login page
and the legacy Cerbère form. Before entering credentials it checks the HTTPS
origin and form destination; an unexpected school login stops the process.
SynapseS uses its separately configured **Shibboleth identity-provider selection
(WAYF)** and may require another login. Its session is checked with a calendar
request. Moodle token acquisition and SynapseS verification are reported
separately; a Moodle token alone does not confirm schedule or grades access.

**After updating an existing installation:** run `telecom-agent login --show`.
If the known obsolete packaged Moodle entry is detected, login asks permission
to back up the selected instance's configuration and update only that entry.
Declining or cancelling leaves it unchanged and stops login for that school;
noninteractive runs cannot approve the repair. Custom entries, other schools,
account passwords and the SynapseS configuration are not changed. Updating the
code with `telecom-agent update` does not itself replace saved school settings.

**Inspecting a failure:** `--show` displays the browser. Additional verification
can be completed there while the program waits up to two minutes for the return
to a school service. A failed Moodle login or missing token does not replace the
saved session. Never post passwords, tokens or full SAML/AuthState links in
screenshots or bug reports. Messages follow your selected language.

**Session lifetime:** Moodle tokens and SynapseS cookies may expire or be revoked,
depending on the school services. If any command reports that you are not
authenticated or need to log in, run `telecom-agent login` again.

---

## 5. Everyday Commands

### 5.1 Assignment Deadlines: `ddl`
```bash
telecom-agent ddl                 # Upcoming assignments + those due in the past 15 days, earliest first
telecom-agent ddl --all           # Include all historical assignments returned by the API, without the 15-day limit
telecom-agent ddl --school telecom-paris   # Show only one school
```
Example output (`✓` = submitted):
```
Due                St  School        Course — Assignment
----------------------------------------------------------------------
2026-03-14 17:00  [✓]  telecom-paris  CSC_4IG05 — Milestone 1
    https://moodle.ip-paris.fr/mod/assign/view.php?id=302867
```

### 5.2 Schedule: `schedule`
```bash
telecom-agent schedule                          # This week (Monday through Sunday)
telecom-agent schedule --from 2025-09-15 --to 2025-09-19   # A specific date range
telecom-agent schedule --school telecom-paris
```
Example output (events without a room display `—`):
```
When                      Room              School        Course
Mon 15 Sep 08:30–10:00    4B01 TP INFRES    telecom-paris  Introduction to computer graphics  (Cours magistral)
```

### 5.3 Grades: `grades`
```bash
telecom-agent grades
telecom-agent grades --school telecom-paris
```
Results appear in a table with columns for code, semester, coefficient, grade,
ECTS, school, and course. The grade column is blank for courses whose grades
have not yet been released.

---

## 6. Chatting with the Assistant

```bash
telecom-agent          # Start chat by default; equivalent to telecom-agent chat
```
The assistant replies by default in the language selected during initial setup.
Foreign words in a question or French course names do not automatically change
the reply language; you can explicitly ask it to translate into another language.
Its tools include `get_ddls` / `get_schedule` / `get_grades` (the data behind the
three commands above), reminders, email, reading and parsing local assignment
files, Python execution, web page fetching, and MCP / skill extensions.

For availability questions, the CLI, Web and bots share a capability catalog.
The assistant can use `check_setup` for an overview and
`get_capability_details(name="reminders")` for one capability's prerequisites,
supported clients/channels and limits. These are assistant tools, not shell
subcommands. Their passive evidence includes the check time and distinguishes
saved settings, session evidence, task installation/enabling, runtime-path
ownership, provider acceptance and confirmed delivery. An inaccessible check
stays unknown. Neither tool connects to providers, installs services or sends a
test notification; saved configuration alone does not mean a feature is ready.

For Python execution, an interactive terminal displays the full code and asks
for permission in your selected language. Code runs only after an explicit
`y` / `yes`, `o` / `oui`, or “是” / “确认”. Pressing Enter, refusing, or running
without an interactive terminal does not execute the code. Web, Telegram, and
WeChat entry points reject arbitrary Python execution by default. Approved code
runs with the current process's file and environment permissions; this
confirmation mechanism is not a sandbox.

The email-sending prompt instructs the assistant to show a draft and obtain
confirmation first, but the sending tool does not yet have the same host-enforced
confirmation mechanism as Python execution. This remains to be implemented;
a conversational agreement must not be treated as an enforced execution limit.

> If the assistant reports empty data and suspects an expired login, follow its
> suggestion to rerun `telecom-agent login`, then ask again.

---

## 7. Switching Languages (en / fr / zh)

The first time you enter interactive setup, the language prompt appears in English:

```text
Welcome to Telecom Agent!
Please choose your preferred language:

1. 简体中文
2. English
3. Français

Enter 1, 2 or 3 [2]:
```

Enter `1`, `2`, or `3` to continue, or press Enter to choose English. This happens
before instance preflight (§2.1); the preference is saved for the selected instance,
not written into an old installation when you cancel. The setup wizard, terminal,
web interface, bots, and proactive messages share this preference. To change it
permanently, run `telecom-agent web` and choose a language from the sidebar
dropdown. To change the language for just one command, use:

```bash
telecom-agent --lang zh ddl       # Override the language for this command only
```

`--lang` does not overwrite the saved preference. Automated setup (`--yes`),
background tasks, and piped input do not wait for language selection. Course and
assignment names, email bodies, commands, and model names remain in their original
form. School login pages and third-party download logs from tools such as pip and
Playwright are not translated by this software. Installation logs shown before
language selection may still be in English.

---

## 8. Bots

**Telegram** and **WeChat** are retained; Feishu and QQ are no longer connected.
The bots can query campus data and use shared tools. Arbitrary Python execution
requires confirmation in an interactive CLI and is not performed through bots.

```bash
telecom-agent telegram-bot        # Start the Telegram bot (long polling)
telecom-agent wechat-bot          # Start the WeChat bot (scan the QR code shown in the terminal to log in)
```
To configure them, ask in chat to "connect Telegram" or "connect WeChat". The
assistant will guide you through obtaining a token or scanning a QR code.
For persistent background operation, use `telecom-agent install-daemons` to
install the daemons.

> **Dependencies:** Bots are optional, and a minimal installation does not include
> their libraries. Telegram requires `pytelegrambotapi`; WeChat requires
> `qrcode[pil]`. If startup reports a missing module or messages cannot be sent,
> install them manually: `pip install pytelegrambotapi qrcode[pil]`.
> Daily report delivery (§9) also requires `pytelegrambotapi`.

---

## 9. Other Commands

| Command | Purpose |
|---|---|
| `telecom-agent doctor` | Print runtime paths and configuration status (the first step for troubleshooting) |
| `telecom-agent setup` | Select an instance if needed, configure accounts/model/browser, review capabilities and confirm background services individually |
| `telecom-agent setup --school` / `telecom-agent setup --email` | Targeted school or mailbox setup; see §3.2 |
| `telecom-agent daily-report` | Generate and send a daily study report to Telegram (`--test` prints only; `--type morning\|noon\|evening`) |
| `telecom-agent remind-check` | Check reminders once; `--test` previews without sending or consuming state, `--list` shows saved reminder status |
| `telecom-agent care-check` | Run one proactive-care check based on the user profile and today's deadlines, with Telegram delivery; see scheduling below |
| `telecom-agent email-watcher` | Continuously monitor the mailbox (z.imt.fr, read-only) and notify via Telegram when new mail arrives (`--once` checks once; see scheduling below) |
| `telecom-agent install-daemons` | Request background installation for this instance; use `--services` to select services, subject to platform limits below |
| `telecom-agent web` | Open the local configuration interface on this instance's assigned port (legacy default: 7860) |
| `telecom-agent update` | Run `git pull --ff-only`, then reinstall while retaining the instance binding; stop if the pull fails, without automatic rebase |
| `telecom-agent mcp` | Start the MCP server, exposing get_ddls / get_schedule for other AI agents |
| `telecom-agent add-mcp-server` / `add-skill` / `list-skills` / `manage-skill` | Add and manage tool and skill extensions |

### 9.1 Reminder Timing and Delivery

An ordinary reminder's `start` and optional `end` are notification targets, not
times to subtract 30 minutes from. Times without an offset use Europe/Paris.
Checks normally run every 60 seconds: an event is eligible from its target time
through **five minutes late**, inclusive. After longer sleep or downtime, it is
not sent retrospectively; the saved item remains and `--list` shows a missed
polling window. The separate unsubmitted-assignment deadline guard still warns
**before** the deadline, within its default five-minute window.

```bash
telecom-agent remind-check --test
telecom-agent remind-check --list
```

`--test` sends no notifications, opens no submission page and does not consume
notification state. Normal checks preserve cancellations, isolate instances and
deduplicate overlapping checks. Failed requests are not recorded as successes
and may retry only within the late window. Desktop and configured Telegram are
the scheduled reminder channels; **WeChat scheduled reminders are not connected**.

At least one provider accepting a request prevents repeat attempts for that event;
it does not prove desktop display or recipient delivery, nor that every channel
succeeded. A crash between acceptance and saving state can still cause a repeat.
Native Windows notification display has **not been manually verified**. Do not
treat a successful task exit as a delivery receipt or a guarantee of an important alert.

### 9.2 Background Services and Takeover Limits

Setup shows passive checks and asks before changing each service. Merely saving
credentials does not install all services. `install-daemons` is a change command,
not a status check; for example, `telecom-agent install-daemons --services remind-check`
requests only reminders. Omitting `--services` requests the eligible default set.
**Unselected services are not removed or disabled**, including already installed ones.

| Platform/backend | Managed-instance support |
|---|---|
| Windows Task Scheduler | Instance-scoped names and explicit runtime paths; takeover requires explicit per-service confirmation before backing up and disabling the selected old task |
| Linux systemd / macOS launchd | New instance-owned definitions are supported; replacement/takeover of existing tasks is refused with `replacement_unsupported`, leaving them unchanged |
| Windows psmux | Managed instances are unsupported; do not use it as a takeover fallback |

Windows takeover keeps old task definitions as backups and does not delete the
old source folder or user data. Permission failures or uncertain ownership block
replacement. If setup warns of pending old tasks, **keep the old folder** until
each dependency has been resolved; skipped tasks may still refer to it. Native
session, login and power conditions can prevent execution even when a definition exists.

**Repeated black console windows on Windows:** Background tasks now use this
installation's `pythonw.exe`. Updating code alone does not rewrite existing task
actions. In the affected installation, run `telecom-agent setup` and confirm the
windowless-startup repair when offered for an existing service. To check only the
reminder service, use `telecom-agent setup --services remind-check`. Existing task
definitions are backed up; schedules and enabled/disabled states are preserved.
Declining leaves the task unchanged. A missing `pythonw.exe` stops task changes;
there is no fallback to a visible console. No new instance is needed.

> **Scheduled daily reports:** Select the report services to register daily tasks:
> morning at **08:00**, noon at **12:00**, and evening
> at **22:00**. Change the evening time with `--daily-report-time HH:MM`. These
> tasks run according to the **host machine's local time zone**, while dates and
> today's/tomorrow's schedules in the report **content** use the **Paris time
> zone**. Reports are delivered only through Telegram and are automatically
> skipped if Telegram is not configured or `pytelegrambotapi` is not installed.
> Before the daemons are installed, reports can only be triggered manually with
> `telecom-agent daily-report`.

> **Scheduled proactive care:** The available daily tasks are care-morning at
> **08:00** and care-evening at **22:00**; select them explicitly in setup. They
> send proactive-care messages through Telegram based on the user profile
> (mood, daily routine, and recent events) and today's deadlines. Delivery is
> Telegram-only; when `telegram_enabled=false`, these tasks are skipped along
> with the Telegram bot. Excluding these tasks with `--services` avoids new
> installation; it does not stop any existing tasks.

> **Email monitoring:** Select email-watcher to install a **persistent** service.
> Like the bots, startup depends on platform and user-session conditions.
> Every 60 seconds, it logs in to z.imt.fr via **read-only** IMAP to check
> for new mail. New messages trigger a Telegram notification containing the
> sender, subject, time, and a body preview. It is read-only: it never sends,
> deletes, or marks mail. It requires `EMAIL_USERNAME/PASSWORD` (or
> `SCHOOL_TELECOM_PARIS_*`) plus Telegram credentials and is silently skipped
> if these are missing. It uses Telegram only and is also skipped when
> `telegram_enabled=false`. Excluding `email-watcher` with `--services` prevents
> new installation but leaves an existing service unchanged. **Privacy notice:** Email subjects and body
> previews become part of your Telegram chat history on third-party servers.
> Locally, `email_watcher_state.json` stores only numeric UIDs and timestamps,
> with no email content. Runtime logging prints only one line containing the
> first 30 characters of the subject, with no body or sender. Windows Task
> Scheduler runs it with `pythonw.exe`, so printed output is discarded rather
> than written to disk; only systemd/launchd write it to
> `logs/email_watcher.*.log`.

---

## 10. Troubleshooting

- **The new version still says there are no enabled schools:** After updating
  with `git pull` to a version that includes the campus setup fix, and reinstalling
  if needed, run `telecom-agent setup`. If the old configuration lacks `schools`,
  the wizard adds the default schools while preserving existing settings such as
  language. Updating retains the selected instance; a new clone follows §2.1
  rather than automatically sharing or resetting old settings. If you explicitly saved an empty list or disabled the
  school, normal setup will not automatically re-enable it. Run
  `telecom-agent setup --school`, select Télécom Paris, and follow the prompts.
  Do not copy an example file over your configuration or delete old configuration
  as a way to "reinstall".
- **Adding a mailbox or changing a campus account later:** Use the targeted
  commands in §3.2; there is no need to repeat model configuration.
- **The wrong copy responds, or a reminder is missing:** Run `doctor` through the
  intended installation's `.venv` (§2.1), then ask for `check_setup` and reminder
  capability details. Compare data paths and task ownership; check the five-minute
  late window (§9.1). A saved reminder or accepted request is not proof of receipt.
- **`ddl` returns no results or asks you to log in:** The Moodle token has probably
  expired or was not captured during the previous login. Rerun
  `telecom-agent login --school telecom-paris` and check for the message confirming
  that the token is set.
- **`schedule` / `grades` reports that you are not authenticated:** The SynapseS
  cookie has expired; run `login` again.
- **Login hangs or cannot find the login form:** The school's SSO page may have
  changed, or you may need to run `python -m playwright install chromium` first.
- **Chinese characters or French accents are garbled in the Windows console, or
  a `gbk` encoding error occurs:** The tool already forces stdout/stderr to UTF-8
  at startup. If the problem persists, set `$env:PYTHONIOENCODING="utf-8"` in
  PowerShell.
- **Your `python` version is too old:** Version ≥3.10 is required. Make sure you
  use the interpreter in the `.venv` created by the installation script.
- Do not commit runtime configuration, session files, or screenshots containing
  personal information. Runtime data is stored outside the repository by default,
  and `.env` and `config.json` are also ignored by Git. This does not protect files
  that you manually copy, rename, or force-add. Redact keys, passwords, tokens, and
  personal information before sharing screenshots or logs.

---

## 11. Current Scope and Known Limitations

- **Only telecom-paris is actually integrated:** SSO and portals for schools such
  as polytechnique are not yet connected. Their accounts and mailboxes can be
  stored separately, but remain disabled pending integration; live queries and
  multi-mailbox operations are not supported.
- **Language boundaries:** The software's own messages and default replies follow
  the selected language. School pages, third-party logs, and original content
  remain unchanged.
- **Disconnected, with files retained:** Feishu / QQ bots, news_aggregator, the
  Overleaf client, the old Canvas assignment assistant, and news/Shuiyuan watchers.
  The SJTU thesis templates are retained unchanged under the existing rules.
- **Available when configured/enabled:** email-watcher, daily reports, reminders,
  and proactive care. Scheduled reminders support desktop/Telegram, not WeChat.
- **Platform limits:** See §9.2. New systemd/launchd definitions are supported,
  but existing-task takeover is refused; managed psmux is unsupported.
- **Verification scope:** Automated tests cover configuration and campus interface
  contracts. End-to-end use with real accounts, web browser interactions, and bot
  delivery after this stabilization work still require separate acceptance checks.
  Native Windows notification display has not been manually verified; provider
  acceptance and successful task exits are not delivery confirmation.
- **CI is configured:** The repository has a pytest workflow for Linux with
  Python 3.11 and 3.13. Remote run results and Windows coverage still need to be
  checked.
- Planned work includes host-side authorization for the remaining sensitive tools,
  real-service acceptance checks in all three languages, an incremental split of
  tools.py, and support for more schools. If the assignment assistant is restored,
  its old Canvas data source should be replaced with Moodle and its notifications
  moved to Telegram.
