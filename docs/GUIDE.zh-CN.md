# Telecom Agent 使用指南（中文）

[English](GUIDE.en.md) | [Français](GUIDE.fr.md) | 简体中文

[项目概览](../README_CN.md)

面向 Télécom Paris / IP Paris 学生的校园助手命令行工具。它能跨学校聚合
**作业截止（Moodle）**、**课表与成绩（SynapseS）**，并提供一个会调用这些能力的
**LLM 对话助手**，以及 Telegram / 微信机器人。

> 适用版本：实例管理与能力状态更新（2026-09-08）。命令使用选定实例环境中的 `telecom-agent`（§2.1）。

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
`priority`（数字小者优先）解决冲突。当前只有 `telecom-paris` 已接入，
其余学校（polytechnique 等）目前只支持独立保存账号与邮箱信息，保持禁用、等待接入。
保存这些信息不会启用真实校园登录、课程查询或多邮箱收发、监听。

---

## 2. 快速开始（安装）

需要 **Python ≥ 3.10**。安装脚本会创建 `.venv` 并以可编辑模式安装。

先从 GitHub 下载并进入项目目录：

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

手动安装：
```bash
python -m venv .venv
# Windows: .venv\Scripts\activate    macOS/Linux: source .venv/bin/activate
pip install -e .
python -m telecom_agent setup
```

登录功能依赖 **Playwright + Chromium**（自动浏览器登录）。若安装脚本未装，手动补：
```bash
pip install playwright && python -m playwright install chromium
```

完成配置后，用 `telecom-agent doctor` 查看运行时路径与配置状态。

### 2.1 选择安装与实例

安装目录尚未绑定实例时，交互配置先选择语言，再做**只读的本地预检**。
明确确认没有已有实例时，直接进入普通配置，不展示检测摘要、冲突菜单或完整功能清单。
检查仍会执行，后台变更仍须逐服务确认；否则提供四选：

| 选择 | 结果 |
|---|---|
| 沿用旧安装 | 保留旧入口，结束当前安装的配置 |
| 接管并保留数据 | 将当前安装绑定到旧实例，保留原数据目录 |
| 新建独立实例 | 从空配置开始，使用独立数据目录、任务名称和 Web 端口 |
| 退出 | 不更改已有安装 |

检测只覆盖已知本地位置与任务，不会找出磁盘上的所有克隆。检测不完整、配置损坏或
权限不足不等于没有实例，不自动替换未知任务。取消预检不修改已有凭据、任务或 PATH，
也不会自动删除已下载的文件。

每个安装目录的 `.telecom-instance.json` 保存实例绑定，不含凭据，不应提交。
已有绑定时直接使用选定实例，不重复展示选择菜单。独立实例不会从旧仓库或继承环境
导入凭据；数据隔离也不意味着同一机器人账号/token 可以安全地在两个实例中并发运行。

**默认命令**：只有确认无旧实例的首次安装或接管，才可在本次安装会话中成功完成配置、
你明确同意后，由安装器修改 PATH。以前完成过配置不授权后续安装器运行修改 PATH。
独立实例不会抢占已有默认入口。在选定安装目录内可直接运行：

```powershell
.\.venv\Scripts\telecom-agent.exe doctor
```
```bash
./.venv/bin/telecom-agent doctor
```

也可在该实例选定的虚拟环境中运行 `python -m telecom_agent doctor`。
按需把 `doctor` 换成 `setup`、`web` 等命令。仅切换当前目录不会改变 PATH 中
`telecom-agent` 指向哪个安装。

---

## 3. 配置（三件事：LLM、学校、凭据）

配置文件 `config.json`、`agent_config.json` 与 `.env` 都放在**选定实例的运行数据目录**，
不在源码目录内。新建托管实例通常使用：

- Linux：`~/.local/share/telecom-agent/instances/<id>`
- macOS：`~/Library/Application Support/telecom-agent/instances/<id>`
- Windows：`%LOCALAPPDATA%\telecom-agent\telecom-agent\instances\<id>`

以 `telecom-agent doctor` 打印的路径为准。接管保留原数据目录，可能仍是旧布局；
显式使用 `TELECOM_AGENT_HOME` 的旧式或自定义目录仍兼容。新克隆遵循 §2.1 的选择流程：
独立实例从空配置开始，不自动迁移旧设置或凭据；接管则有意保留所选数据。

> 选择实例后，`telecom-agent setup` 按 **LLM → Télécom Paris 学校账号与可选邮箱 → 可选添加
> 其他学校 → Playwright** 检查配置，已有设置会保留。主学校步骤后会询问是否添加
> 其他学校，默认不添加；即使主学校账号已有配置，或跳过了邮箱，仍可进入这个选择。
> 邮箱不是校园查询的前置条件。普通首次配置会自动初始化缺失的学校注册表（§3.2）。

新安装、复用安装及非交互配置均默认简洁展示。所有被动检查仍会执行；在交互向导中
输入 `status` 可查看完整依赖、运行路径和功能清单。实际错误和旧任务接管未完成的
警告仍会显示。最终摘要区分已保存/沿用的设置与已验证的连接，学校和邮箱后续命令
在完整流程中只提示一次；输入 `help` 可再次查看。**向导完成不等于所有功能就绪**；
校园本地设置齐备后请运行 `telecom-agent login`，以实际登录结果确认访问。

后台变更仍须逐服务明确同意（§9.2），直接回车默认为否。提醒检查、旧任务接管和
Web 登录电脑自启的含义会在确认前说明。保存任务设置不代表已启用，也不代表通知
送达；仅写入模式只报告定义/设置已保存。跳过的任务保持原状；接管尚未完成时须保留旧安装。

### 3.1 LLM 后端（对话助手必需）
本工具**不自带** LLM，需你自己的 key。最简单的方式是跑 `telecom-agent setup`，
它会引导你粘贴 key、选模型、测试连通性，并写入 `agent_config.json`。也可手动在
`.env` 里配置。配置读取优先级：`agent_config.json` > `OPENAI_*` > `DEEPSEEK_*`。

当前向导默认使用 DeepSeek（OpenAI 兼容），预设了以下两个模型；请使用你的 API 账号实际可用的模型：
```ini
DEEPSEEK_API_KEY=sk-...
DEEPSEEK_MODEL=deepseek-v4-flash   # 当前向导默认值；另一预设为 deepseek-v4-pro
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

**已保存模型设置不等于真实 API 连接已验证。** 交互式填写模型时会进行连接测试；
沿用已有设置或通过参数保存设置时，不能仅凭配置状态认定 API 调用成功。

### 3.2 学校与邮箱的定向配置

普通 `setup` 仅在 `config.json` **完全缺少 `schools` 字段**时初始化默认学校：
启用 Télécom Paris，并补入随程序发布的 Moodle / SynapseS 设置；其他内置学校禁用。
明确保存的空列表、禁用状态、自定义学校、服务地址、优先级和语言设置均会保留。
不要用 `config.example.json` 覆盖用户的 `config.json`，也不用手工照抄示例才能登录。

以后补填或修改账号，直接使用以下命令：

| 命令 | 作用 |
|---|---|
| `telecom-agent setup --school` | 先从编号列表选择学校，再配置校园账号及可选邮箱 |
| `telecom-agent setup --school polytechnique` | 直接配置该校信息，仅保存、等待接入 |
| `telecom-agent setup --email` | 先选择学校，再只配置该校邮箱，不重填校园账号 |
| `telecom-agent setup --school telecom-paris --email` | 只配置 Télécom Paris 主邮箱 |

学校列表会区分“账号已保存”和“功能已接入”。尚未接入的学校在收集凭据前会说明限制，
不会因保存账号而自动启用。没有实际适配的学校不能靠改成 `enabled: true` 获得支持。

这些定向命令不重新配置 LLM、不安装浏览器或后台服务，完成后直接退出、不启动聊天。
已有信息可选择保留或修改；已有密码直接回车保留，且不会显示原密码。只改邮箱不会
改校园账号，也不会覆盖其他学校的账号或邮箱。不要把密码写进命令行参数。

普通配置时不添加其他学校，也会展示以后配置学校和邮箱的命令。使用 `--yes` 或
非交互式输入不会新增问答；需要交互编辑账号时，请在终端运行上述定向命令。

### 3.3 每校凭据（`.env`，永不进 git）
key 形如 `SCHOOL_<学校ID大写、连字符转下划线>_USERNAME / _PASSWORD`：
```ini
SCHOOL_TELECOM_PARIS_USERNAME=你的_telecom_登录名
SCHOOL_TELECOM_PARIS_PASSWORD=你的密码
```
> 凭据只存在本地 `.env`，不上传、不进日志、不进代码。

首次配置可直接运行 `telecom-agent setup`，学校和邮箱密码均在终端隐藏输入。
需要预填账号时，可使用自动配置参数 `--school-username` / `--email-username`；
完整参数见 `telecom-agent setup --help`。学校和邮箱密码不提供命令行参数。
校园账号已配置、后来想补邮箱时，运行
`telecom-agent setup --school telecom-paris --email`。主邮箱仍使用以下字段保存：

```ini
EMAIL_USERNAME=firstname.lastname@telecom-paris.fr
EMAIL_PASSWORD=你的邮箱密码
```

邮箱地址通常不同于 cerbère 登录名。邮箱未配置时，登录、DDL、课表和成绩查询仍可使用。
其他学校的邮箱使用各自的 `SCHOOL_<ID>_EMAIL_USERNAME` / `SCHOOL_<ID>_EMAIL_PASSWORD`
独立保存，不覆盖 Télécom Paris 的 `EMAIL_USERNAME` / `EMAIL_PASSWORD`。
这些额外邮箱目前仅保存、等待接入，不会用 Télécom Paris 邮件服务器验证它们。
现有邮件读取、发送和监听仍只使用 Télécom Paris 主邮箱。

### 3.4 Web 配置

`telecom-agent web` 使用实例分配的端口，不一定是 `7860`；请以启动时显示的地址为准。
`--port` 是显式覆盖选项，不要选择已占用的端口。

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

它使用 Playwright 完成学校单点登录，获取供 `ddl` 使用的 **Moodle WS token**。
程序同时支持当前 Télécom Paris 登录页和旧 Cerbère 表单；填写凭据前会检查
HTTPS 域名和表单提交地址，遇到非预期学校的登录页会停止。SynapseS 仍使用独立配置的
**Shibboleth 身份选择（WAYF）**，可能需要再登录一次；程序通过课表请求验证其会话。
Moodle 令牌获取和 SynapseS 验证会分别报告，不会因为取得 Moodle 令牌就宣称课表和成绩也可用。

**已有安装更新后**：运行 `telecom-agent login --show`。如果检测到项目早期提供的旧 Moodle 入口，
程序会先征求同意，再备份所选副本的配置并仅更新该入口。拒绝或取消不会改动配置，也不会
继续登录该学校；非交互运行不会自动同意。自定义入口、其他学校、账号密码和 SynapseS 配置保持不变。
`telecom-agent update` 只更新代码，不会自动替换已保存的学校设置。

**查看登录问题**：`--show` 会显示浏览器，如出现额外验证，可在其中完成；程序最多等待两分钟返回学校服务。
Moodle 登录失败或未获取令牌时，不会覆盖原有会话。截图或反馈时，不要提供密码、令牌或完整的 SAML/AuthState 链接。
提示语言随你的选择变化。

**会话时效**：Moodle token 和 SynapseS cookie 可能过期或被撤销，具体取决于学校服务。
任何命令报"未认证 / 需要登录"时，请重新运行 `telecom-agent login`。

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

CLI、Web 和机器人共用能力清单。询问可用功能时，助手可调用 `check_setup` 查看概况，
或调用 `get_capability_details(name="reminders")` 查看单项能力的前提、支持入口、渠道和限制。
它们是助手工具，不是 shell 子命令。被动证据附检查时间，并区分已保存配置、会话证据、
任务安装/启用、运行路径归属、渠道接受请求和实际送达；无法检查的项目保持未知。
这两个工具不连接服务商、不安装服务、不发送测试通知，不能把保存配置当成功能已就绪。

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

首次语言选择发生在实例预检之前（§2.1），偏好保存在选定实例中；取消预检不会把
这次选择写入旧安装。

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
| `telecom-agent setup` | 按需选择实例，配置账号/模型/浏览器，查看能力状态并逐项确认后台服务 |
| `telecom-agent setup --school` / `telecom-agent setup --email` | 定向配置学校或邮箱，详见 §3.2 |
| `telecom-agent daily-report` | 生成并推送每日学习日报到 Telegram（`--test` 只打印；`--type morning\|noon\|evening`） |
| `telecom-agent remind-check` | 检查一次提醒；`--test` 预览、不发送或消耗状态，`--list` 查看已保存提醒状态 |
| `telecom-agent care-check` | 跑一次主动关怀检查（按用户画像 + 当日 DDL，经 Telegram 推送；定时见下） |
| `telecom-agent email-watcher` | 常驻监控邮箱（z.imt.fr，只读），有新邮件经 Telegram 推送（`--once` 只查一次；定时见下） |
| `telecom-agent install-daemons` | 为此实例请求安装后台服务，使用 `--services` 选择，受下方平台限制约束 |
| `telecom-agent web` | 使用实例分配的端口打开本地配置界面，旧式默认端口为 7860 |
| `telecom-agent update` | `git pull --ff-only` 后重新安装并保留实例绑定；拉取失败即停止，不自动 rebase |
| `telecom-agent mcp` | 启动 MCP server（对外暴露 get_ddls / get_schedule 供其他 AI agent 调用） |
| `telecom-agent add-mcp-server` / `add-skill` / `list-skills` / `manage-skill` | 扩展工具与技能 |

### 9.1 提醒时间与送达

普通提醒的 `start` 和可选 `end` 就是通知目标，不再提前 30 分钟。未带时区偏移的时间
按 Europe/Paris 解释。默认每 60 秒检查一次，从目标时间到**迟到 5 分钟以内（含边界）**
可以触发。睡眠或停机更久后不补发，原记录保留，`--list` 显示错过补发窗口。
独立的未提交作业紧急保底提醒仍在**截止前**触发，默认窗口为 5 分钟。

```bash
telecom-agent remind-check --test
telecom-agent remind-check --list
```

`--test` 不发送通知、不打开提交页、不消耗通知状态。正常检查保留取消结果，隔离实例，
防止重叠检查重复请求。发送失败不记录成功，仅在补发窗口内允许重试。
定时提醒支持桌面和已配置的 Telegram，**微信定时提醒尚未接通**。

至少一个渠道接受请求后，该事件不再重复尝试；这不证明桌面已显示、收件人已收到，
也不证明每个渠道都成功。接受请求与保存状态之间发生崩溃仍可能重复。
Windows 原生桌面通知**尚未完成手动验收**，任务成功退出不是送达回执，不能视为重要提醒的保证。

### 9.2 后台服务与接管限制

向导先展示被动检查，再逐服务询问；仅保存凭据不会安装全部服务。
`install-daemons` 是变更命令，不是状态检查。例如
`telecom-agent install-daemons --services remind-check` 只请求安装提醒；
省略 `--services` 则请求符合条件的默认服务集合。
**未选择的服务不删除、不禁用**，已经安装的服务也保持原状。

| 平台/后端 | 托管实例支持范围 |
|---|---|
| Windows 任务计划程序 | 实例专属名称与显式运行路径；接管必须逐服务明确确认，之后才备份并禁用选中的旧任务 |
| Linux systemd / macOS launchd | 支持新建实例专属定义；已有任务的替换/接管返回 `replacement_unsupported`，保持旧任务不变 |
| Windows psmux | 不支持托管实例，不能作为接管的替代后端 |

Windows 接管会保留旧任务定义备份，不删除旧源码目录或用户数据。权限不足或归属未知时
拒绝替换。仍提示有待处理旧任务时，**保留旧目录**，直到逐项处理完依赖；跳过的任务
可能还在引用它。原生会话、登录和电源条件可能阻止运行，存在任务定义不等于一定执行。

**Windows 定时弹出黑色窗口：** 后台任务现在使用此安装的 `pythonw.exe`。
仅更新代码不会重写已有任务的启动方式。请在受影响的安装目录运行
`telecom-agent setup`，看到现有服务的“无窗口启动”修复提示后确认。
只检查提醒服务可运行 `telecom-agent setup --services remind-check`。
修复前备份任务定义，保留原执行时间及启用/禁用状态；拒绝则不改任务。
如果缺少 `pythonw.exe`，停止任务变更，不会退回有窗口的启动方式。无需创建新副本。

> **定时日报**：选择对应日报服务后，注册每日任务——
> morning **08:00** / noon **12:00** / evening **22:00**（evening 时间可用
> `--daily-report-time HH:MM` 改）。这些钟点按**运行机器的本地时区**触发；而日报
> **内容**里的日期、今/明天课表按**巴黎时区**计算。日报只走 Telegram，未配置
> Telegram 或未装 `pytelegrambotapi` 时自动跳过。装守护进程之前，日报只能手动
> `telecom-agent daily-report` 触发。

> **定时关怀**：可在向导中明确选择两个每日任务——care-morning **08:00** /
> care-evening **22:00**，按用户画像（情绪 / 作息 / 近期事件）+ 当日 DDL 经 Telegram
> 推送主动关怀。只走 Telegram，`telegram_enabled=false` 时连同 Telegram 机器人一起
> 跳过；安装时用 `--services` 排除这两个任务，只阻止新安装，不会停止已有任务。

> **邮件监控**：选中 email-watcher 后安装为**常驻**服务；与机器人类似，启动受平台和
> 用户会话条件影响。每 60s 用**只读** IMAP 登录 z.imt.fr 查新邮件，有新邮件把
> 「发件人 / 主题 / 时间 / 正文预览」推到 Telegram。只读，绝不发送/删除/标记邮件。
> 需要 `EMAIL_USERNAME/PASSWORD`（或 `SCHOOL_TELECOM_PARIS_*`）+ Telegram 凭据，缺则
> 静默跳过。只走 Telegram，`telegram_enabled=false` 时一并跳过；安装时用
> `--services` 排除 `email-watcher` 只阻止新安装，已有服务保持不变。**隐私提示**：邮件主题与正文预览会进入 Telegram
> 聊天记录（第三方服务器）。本地侧：状态文件 `email_watcher_state.json` 只存 UID 数字
> 与时间戳（无邮件内容）；运行日志只 print「主题前 30 字」一行（无正文、无发件人），
> 且 Windows 任务计划用 `pythonw.exe` 跑、print 被丢弃不落盘，systemd/launchd 才会写到
> `logs/email_watcher.*.log`。

---

## 10. 故障排查

- **新版本仍提示没有已启用学校** → 在 `git pull` 更新到包含校园引导修复的版本、
  并按需重新安装后，运行 `telecom-agent setup`。旧配置若缺少 `schools`，向导会补入
  默认学校并保留语言等已有设置。更新保留选定实例；新克隆遵循 §2.1 的选择流程，
  不会自动共享或重置旧设置。
  若你曾明确保存空列表或禁用学校，普通向导不会自动恢复启用，请运行
  `telecom-agent setup --school` 选择 Télécom Paris 并按提示配置。不要把示例文件复制
  覆盖到用户配置上，也不要删除旧配置来“重装”。
- **后来补填邮箱或修改学校账号** → 使用 §3.2 的定向命令，无需重走模型配置。
- **响应的不是预期副本，或提醒未出现** → 用目标安装的 `.venv` 运行 `doctor`（§2.1），
  再让助手查看 `check_setup` 和提醒能力详情，核对数据路径、任务归属和 5 分钟补发窗口（§9.1）。
  提醒已保存或渠道接受请求都不代表已收到。
- **`ddl` 没结果 / 提示需要登录** → 多半是 Moodle token 过期或上次登录没抓到 token。
  重跑 `telecom-agent login --school telecom-paris`，检查 token 已设置的提示。
- **`schedule` / `grades` 报未认证** → SynapseS cookie 过期，同样重新 `login`。
- **登录卡住 / 报错找不到登录框** → 可能学校 SSO 页面有变，或需要先 `python -m
  playwright install chromium`。
- **Windows 控制台中文/法文重音乱码或报 `gbk` 编码错** → 本工具启动时已强制
  stdout/stderr 用 UTF-8；若仍异常，可在 PowerShell 里设 `$env:PYTHONIOENCODING="utf-8"`。
- **`python` 版本太低** → 需 ≥3.10；务必用安装脚本建的 `.venv` 里的解释器。
- 不要提交运行配置、会话文件或含个人信息的截图。默认运行数据位于仓库之外，
  `.env` 和 `config.json` 也被 Git 忽略；这不能保护你手动复制、改名或强制添加的文件。
  反馈截图和日志前应遮住密钥、密码、token 和个人信息。

---

## 11. 当前范围与已知限制

- **实际接入仅 telecom-paris**：polytechnique 等学校的 SSO/门户尚未接入。
  它们的账号和邮箱可独立保存，但保持禁用、等待接入；不支持真实查询或多邮箱操作。
- **三语边界**：软件自己的提示与默认回复跟随所选语言；学校页面、第三方日志和原始内容保持原样。
- **断开接线、文件保留**：飞书 / QQ 机器人、news_aggregator、Overleaf 客户端、
  旧 Canvas 作业助手及新闻/水源监控。SJTU 论文模板按现有约定原样保留。
- **配置并启用后可用**：email-watcher、日报、提醒及主动关怀。定时提醒支持桌面/Telegram，不支持微信。
- **平台限制**：见 §9.2。支持新建 systemd/launchd 定义，但拒绝接管已有任务；psmux 不支持托管实例。
- **验证范围**：自动化测试覆盖配置和校园接口契约；本次稳定化之后的真实账号
  全流程、Web 浏览器交互及机器人投递仍需单独验收。Windows 原生桌面通知尚未手动验证，
  渠道接受请求、任务成功退出都不是送达确认。
- **CI 已有**：仓库配置了 Linux / Python 3.11、3.13 的 pytest 工作流；远端运行
  结果和 Windows 覆盖需继续核查。
- 后续计划：补齐其余敏感工具的宿主侧授权、真实服务三语验收、tools.py 渐进拆分、更多学校接入；
  作业助手若恢复，应将旧 Canvas 数据源改为 Moodle，推送改为 Telegram。
