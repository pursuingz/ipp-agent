# Telecom Agent 使用指南（中文）

面向 Télécom Paris / IP Paris 学生的校园助手命令行工具。它能跨学校聚合
**作业截止（Moodle）**、**课表与成绩（SynapseS）**，并提供一个会调用这些能力的
**LLM 对话助手**，以及 Telegram / 微信机器人。

> 适用版本：`fork/telecom-agent` 分支（稳定化补漏，2026-09-05）。命令前缀统一为 `telecom-agent`。

---

## 1. 它能做什么

| 能力 | 命令 | 数据来源 |
|---|---|---|
| 作业 DDL 聚合 | `telecom-agent ddl` | Moodle（IP Paris）作业 |
| 课表 | `telecom-agent schedule` | SynapseS 日历 |
| 成绩 | `telecom-agent grades` | SynapseS 成绩单 |
| 对话助手 | `telecom-agent`（默认）或 `telecom-agent chat` | 上面三者 + 提醒/邮件/代码执行等 |
| 机器人 | `telecom-agent telegram-bot` / `wechat-bot` | 同对话助手 |

多学校设计：所有命令会**遍历所有已启用的学校**，DDL 取并集，课表/成绩按
`priority`（数字小者优先）解决冲突。当前只有 `telecom-paris` 接入并实测，
其余学校（polytechnique 等）为预留、默认禁用。

---

## 2. 快速开始（安装）

需要 **Python ≥ 3.10**。安装脚本会创建 `.venv` 并以可编辑模式安装。

```powershell
# Windows
powershell -ExecutionPolicy Bypass -File .\install\install.ps1
```
```bash
# macOS / Linux
bash install/install.sh
```

手动安装：
```bash
python -m venv .venv
# Windows: .venv\Scripts\activate    macOS/Linux: source .venv/bin/activate
pip install -e .
```

登录功能依赖 **Playwright + Chromium**（自动浏览器登录）。若安装脚本未装，手动补：
```bash
pip install playwright && python -m playwright install chromium
```

装好后随时用 `telecom-agent doctor` 查看运行时路径与配置状态。

---

## 3. 配置（三件事：LLM、学校、凭据）

配置文件 `config.json` 与 `.env` 都放在**运行时数据目录**（`telecom-agent doctor`
会打印具体路径；首次运行也会自动从项目根目录迁移）。

> `telecom-agent setup` 按 **LLM → Télécom Paris 学校账号 → Playwright** 检查配置，
> 已完成的步骤会跳过。学校账号步骤还可填写邮箱；邮箱是可选项，留空不会阻止
> 校园查询配置完成。学校注册表（§3.2）仍在 `config.json` 中管理。

### 3.1 LLM 后端（对话助手必需）
本工具**不自带** LLM，需你自己的 key。最简单的方式是跑 `telecom-agent setup`，
它会引导你粘贴 key、选模型、测试连通性，并写入 `agent_config.json`。也可手动在
`.env` 里配置。配置读取优先级：`agent_config.json` > `OPENAI_*` > `DEEPSEEK_*`。

**推荐 DeepSeek（OpenAI 兼容）**，支持两个模型:
```ini
DEEPSEEK_API_KEY=sk-...
DEEPSEEK_MODEL=deepseek-v4-flash   # 默认，更快更省；更强用 deepseek-v4-pro
# DEEPSEEK_BASE_URL=https://api.deepseek.com
```
也可用 OpenAI 或任意兼容接口，或 Anthropic Claude（模型名以 `claude` 开头）:
```ini
OPENAI_API_KEY=sk-...
# OPENAI_BASE_URL=https://api.openai.com/v1
# OPENAI_MODEL=gpt-4o
# ANTHROPIC_API_KEY=sk-ant-...
```
> 在对话里用 `/model` 命令可随时切换模型 / Base URL / key。
> 只跑 `ddl`/`schedule`/`grades`/`login` 不需要 LLM key；只有 `chat`/机器人才需要。

### 3.2 学校注册表（`config.json`）
`telecom-paris` 已预填好，开箱即用：
```json
"schools": {
  "telecom-paris": {
    "enabled": true, "priority": 1, "sso": "cerbere",
    "moodle":   { "base_url": "https://moodle.ip-paris.fr",
                  "saml_idp": "9db0de7988a4bf8cac68ddab968afc00" },
    "synapses": { "base_url": "https://synapses.telecom-paris.fr",
                  "saml_idp": "https://cerbere.telecom-paris.fr/saml2/idp" }
  }
}
```
要新增学校，照此结构填 `moodle.base_url` / `moodle.saml_idp` /
`synapses.base_url` / `synapses.saml_idp`，并设 `enabled: true`。

### 3.3 每校凭据（`.env`，永不进 git）
key 形如 `SCHOOL_<学校ID大写、连字符转下划线>_USERNAME / _PASSWORD`：
```ini
SCHOOL_TELECOM_PARIS_USERNAME=你的_telecom_登录名
SCHOOL_TELECOM_PARIS_PASSWORD=你的密码
```
> 凭据只存在本地 `.env`，不上传、不进日志、不进代码。

首次配置可直接运行 `telecom-agent setup`，学校密码在终端隐藏输入。
需要预填账号时，可使用自动配置参数 `--school-username` / `--email-username`；
完整参数见 `telecom-agent setup --help`。学校和邮箱密码不提供命令行参数。
校园账号已配置、后来想补邮箱时，可打开 Web 配置页填写以下两个字段：

```ini
EMAIL_USERNAME=firstname.lastname@telecom-paris.fr
EMAIL_PASSWORD=你的邮箱密码
```

邮箱地址通常不同于 cerbère 登录名。邮箱未配置时，登录、DDL、课表和成绩查询仍可使用。

### 3.4 Web 配置

运行 `telecom-agent web` 打开本地配置页，可保存 LLM 提供商、学校账号、可选邮箱
和机器人设置。LLM 支持现有 DeepSeek、OpenAI、Anthropic 预设及自定义兼容接口。

Web 表单与聊天使用同一套解析规则：显式保存的设置优先，缺少的字段再从所选
提供商的环境配置和预设补齐，包括 `*_BASE_URL` / `*_MODEL`。旧配置未标明提供商、
但保存了官方接口地址时，会识别对应提供商并读取它的环境密钥。没有已保存的 LLM
配置时，Web 按 DeepSeek、Anthropic、OpenAI 的顺序检查密钥；CLI 的环境回退顺序见 §3.1。
建议在 Web 中保存完整配置，使后续 CLI 和 Web 使用同一份 `agent_config.json`。

同一提供商留空 API Key 时保留已保存的密钥。切换提供商会清除上一提供商的密钥、
地址和模型，再采用新表单值及新提供商的默认设置。自定义接口需自行填写密钥、
模型和地址，不会借用其他提供商的密钥。状态显示的是配置是否齐全，实际连通性
需使用连接测试验证。

---

## 4. 登录（关键一步）

```bash
telecom-agent login --school telecom-paris
# 不带 --school 则登录所有已启用学校
```

它用 Playwright 无头浏览器走一遍 **cerbère 单点登录**：填账号密码 → 自动点过
SAML 属性释放同意页 → 抓取 **Moodle WS token**（给 ddl 用）→ 再走 SynapseS 的
**Shibboleth 身份选择（WAYF）**，自动选中你学校的 IdP → 抓取 SynapseS 会话
cookie（给 schedule/grades 用）。成功时会打印 `ws_token=set` 和三个 cookie 域名。

**会话时效**：Moodle token 和 SynapseS cookie 都是会话级，**会过期**（通常数小时到一天）。
任何命令报"未认证 / 需要登录"时，重跑一次 `telecom-agent login` 即可。

---

## 5. 日常命令

### 5.1 作业 DDL — `ddl`
```bash
telecom-agent ddl                 # 即将截止 + 最近 15 天内已截止的作业，按时间升序
telecom-agent ddl --all           # 包含接口返回的全部历史作业，不限 15 天
telecom-agent ddl --school telecom-paris   # 只看某校
```
输出示例（`✓` = 已提交）：
```
Due                St  School        Course — Assignment
----------------------------------------------------------------------
2026-03-14 17:00  [✓]  telecom-paris  CSC_4IG05 — Milestone 1
    https://moodle.ip-paris.fr/mod/assign/view.php?id=302867
```

### 5.2 课表 — `schedule`
```bash
telecom-agent schedule                          # 本周（周一至周日）
telecom-agent schedule --from 2025-09-15 --to 2025-09-19   # 指定日期范围
telecom-agent schedule --school telecom-paris
```
输出示例（无教室的活动显示 `—`）：
```
When                      Room              School        Course
Mon 15 Sep 08:30–10:00    4B01 TP INFRES    telecom-paris  Introduction to computer graphics  (Cours magistral)
```

### 5.3 成绩 — `grades`
```bash
telecom-agent grades
telecom-agent grades --school telecom-paris
```
按"代码 / 学期 / 系数 / 成绩 / ECTS / 学校 / 课程"成表展示；未出分的课程成绩列留空。

---

## 6. 与助手对话

```bash
telecom-agent          # 默认进入对话；等同 telecom-agent chat
```
助手默认使用你首次配置时选择的语言回答。问题中夹杂外语、课程名称是法语时，
不会自动换语言；你明确要求翻译成另一种语言时，它可以完成翻译。
它能调用的工具包括：`get_ddls` / `get_schedule` / `get_grades`（即上面三条命令的数据）、
提醒事项、邮件、本地作业文件读取/解析、执行 Python、
抓网页、以及 MCP / 技能扩展。

执行 Python 时，交互式终端会展示完整代码，并使用所选语言询问是否执行。
只有明确输入 `y` / `yes`、`o` / `oui` 或“是” / “确认”后才执行；
回车、拒绝或没有交互终端时不会执行。
Web、Telegram 和微信入口默认拒绝任意 Python 执行。获准代码使用当前进程的
文件与环境权限运行，这个确认机制不是沙箱。

发邮件的提示词要求先展示草稿、取得确认，但目前发送工具还没有与 Python 相同的
宿主侧强制确认机制。这是待补齐项，不能把对话约定当作已经实现的执行限制。

> 若助手说数据为空且疑似登录过期，按它提示重跑 `telecom-agent login` 后再问。

---

## 7. 语言切换（en / fr / zh）

第一次进入配置问答时，先用英文询问语言：

```text
Welcome to Telecom Agent!
Please choose your preferred language:

1. 简体中文
2. English
3. Français

Enter 1, 2 or 3 [2]:
```

输入 `1`、`2` 或 `3` 后继续；直接回车选择英文。选择会保存，之后不必每次重选。
配置向导、终端、网页、机器人及主动消息共用此偏好。
要永久更换语言，运行 `telecom-agent web`，在侧栏的语言下拉框中选择。
只想临时改变某一次命令的语言，则使用：

```bash
telecom-agent --lang zh ddl       # 临时指定本次语言
```

`--lang` 不会改写保存的偏好。自动配置（`--yes`）、后台任务和管道输入不会等待语言选择。
课程/作业名称、邮件正文、命令和模型名保留原文；学校登录网页以及 pip、Playwright
等第三方下载日志不由本软件翻译。语言选择之前的安装日志仍可能为英文。

---

## 8. 机器人

保留 **Telegram** 与 **微信** 两种（飞书 / QQ 已下线）。可查询校园数据及调用
共享工具；任意 Python 执行仅支持交互式 CLI 确认，机器人入口不执行。

```bash
telecom-agent telegram-bot        # 启动 Telegram 机器人（长轮询）
telecom-agent wechat-bot          # 启动微信机器人（终端扫码登录）
```
配置方式：在对话里说"接入 Telegram / 接入微信"，助手会引导你拿 token / 扫码。
需要后台常驻可用 `telecom-agent install-daemons` 安装守护进程。

> **依赖**：机器人是可选功能，精简安装不含其库。Telegram 需 `pytelegrambotapi`，
> 微信需 `qrcode[pil]`。若启动报缺模块、或消息发不出去，手动补：
> `pip install pytelegrambotapi qrcode[pil]`。日报推送（§9）同样依赖 `pytelegrambotapi`。

---

## 9. 其他命令

| 命令 | 作用 |
|---|---|
| `telecom-agent doctor` | 打印运行时路径与配置状态（排查首选） |
| `telecom-agent setup` | LLM、学校账号、可选邮箱及 Playwright 配置向导 |
| `telecom-agent daily-report` | 生成并推送每日学习日报到 Telegram（`--test` 只打印；`--type morning\|noon\|evening`） |
| `telecom-agent care-check` | 跑一次主动关怀检查（按用户画像 + 当日 DDL，经 Telegram 推送；定时见下） |
| `telecom-agent email-watcher` | 常驻监控邮箱（z.imt.fr，只读），有新邮件经 Telegram 推送（`--once` 只查一次；定时见下） |
| `telecom-agent install-daemons` | 安装后台定时任务（日报 / 提醒 / 关怀 / 邮件监控 / 机器人常驻） |
| `telecom-agent web` | 本地 web 配置界面（localhost:7860） |
| `telecom-agent update` | `git pull --ff-only` 后重新安装；拉取失败即停止，不自动 rebase |
| `telecom-agent mcp` | 启动 MCP server（对外暴露 get_ddls / get_schedule 供其他 AI agent 调用） |
| `telecom-agent add-mcp-server` / `add-skill` / `list-skills` / `manage-skill` | 扩展工具与技能 |

> **定时日报**：跑一次 `telecom-agent install-daemons` 后会注册三个每日任务——
> morning **08:00** / noon **12:00** / evening **22:00**（evening 时间可用
> `--daily-report-time HH:MM` 改）。这些钟点按**运行机器的本地时区**触发；而日报
> **内容**里的日期、今/明天课表按**巴黎时区**计算。日报只走 Telegram，未配置
> Telegram 或未装 `pytelegrambotapi` 时自动跳过。装守护进程之前，日报只能手动
> `telecom-agent daily-report` 触发。

> **定时关怀**：装守护进程后默认还会注册两个每日任务——care-morning **08:00** /
> care-evening **22:00**，按用户画像（情绪 / 作息 / 近期事件）+ 当日 DDL 经 Telegram
> 推送主动关怀。只走 Telegram，`telegram_enabled=false` 时连同 Telegram 机器人一起
> 跳过；不想要它每天推，可在安装时用 `--services` 指定子集排除这两个任务。

> **邮件监控**：装守护进程后默认还会注册一个**常驻**服务 email-watcher（与机器人
> 同类，开机自启），每 60s 用**只读** IMAP 登录 z.imt.fr 查新邮件，有新邮件把
> 「发件人 / 主题 / 时间 / 正文预览」推到 Telegram。只读，绝不发送/删除/标记邮件。
> 需要 `EMAIL_USERNAME/PASSWORD`（或 `SCHOOL_TELECOM_PARIS_*`）+ Telegram 凭据，缺则
> 静默跳过。只走 Telegram，`telegram_enabled=false` 时一并跳过；不想要可在安装时用
> `--services` 排除 `email-watcher`。**隐私提示**：邮件主题与正文预览会进入 Telegram
> 聊天记录（第三方服务器）。本地侧：状态文件 `email_watcher_state.json` 只存 UID 数字
> 与时间戳（无邮件内容）；运行日志只 print「主题前 30 字」一行（无正文、无发件人），
> 且 Windows 任务计划用 `pythonw.exe` 跑、print 被丢弃不落盘，systemd/launchd 才会写到
> `logs/email_watcher.*.log`。

---

## 10. 故障排查

- **`ddl` 没结果 / 提示需要登录** → 多半是 Moodle token 过期或上次登录没抓到 token。
  重跑 `telecom-agent login --school telecom-paris`，确认输出是 `ws_token=set`。
- **`schedule` / `grades` 报未认证** → SynapseS cookie 过期，同样重新 `login`。
- **登录卡住 / 报错找不到登录框** → 可能学校 SSO 页面有变，或需要先 `python -m
  playwright install chromium`。
- **Windows 控制台中文/法文重音乱码或报 `gbk` 编码错** → 本工具启动时已强制
  stdout/stderr 用 UTF-8；若仍异常，可在 PowerShell 里设 `$env:PYTHONIOENCODING="utf-8"`。
- **`python` 版本太低** → 需 ≥3.10；务必用安装脚本建的 `.venv` 里的解释器。
- 凭据/token/成绩等敏感信息**不会**进日志或 git；`.env`、`config.json`、会话文件均被忽略提交。

---

## 11. 当前范围与已知限制

- **实测仅 telecom-paris**：多校架构已就绪，但只有 telecom-paris 真账号验证过；
  polytechnique 等学校的 SSO/门户尚未接入。
- **三语边界**：软件自己的提示与默认回复跟随所选语言；学校页面、第三方日志和原始内容保持原样。
- **断开接线、文件保留**：飞书 / QQ 机器人、news_aggregator、Overleaf 客户端、
  旧 Canvas 作业助手及新闻/水源监控。SJTU 论文模板按现有约定原样保留。
- **仍在使用**：email-watcher、日报、提醒及主动关怀，推送已适配 Telegram。
- **验证范围**：自动化测试覆盖配置和校园接口契约；本次稳定化之后的真实账号
  全流程、Web 浏览器交互及机器人投递仍需单独验收。
- **CI 已有**：仓库配置了 Linux / Python 3.11、3.13 的 pytest 工作流；远端运行
  结果和 Windows 覆盖需继续核查。
- 后续计划：宿主侧工具授权、全界面三语、tools.py 渐进拆分、更多学校接入；
  作业助手若恢复，应将旧 Canvas 数据源改为 Moodle，推送改为 Telegram。
