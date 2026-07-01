# Telecom Agent

面向 **Télécom Paris / IP Paris** 的可部署校园助手：一个 LLM 驱动的命令行对话
入口，聚合多校的作业 DDL、课表与成绩（Moodle Web Services + SynapseS），并提供
每日报告、提醒与主动关怀守护进程、邮件监控、Telegram / WeChat 机器人、本地 Web
配置界面，以及供 AI 智能体接入的 MCP 服务。

> 本项目由一个上海交大校园助手 fork 而来，就地改造为 Télécom / IP Paris 版本。
> Python 包为 `telecom_agent/`，命令入口为 `telecom-agent`。

## 安装

macOS / Linux：

```bash
git clone https://github.com/pursuingz/ipp-agent.git && cd ipp-agent && bash install/install.sh
```

Windows PowerShell：

```powershell
git clone https://github.com/pursuingz/ipp-agent.git; cd ipp-agent; powershell -ExecutionPolicy Bypass -File .\install\install.ps1
```

安装脚本会自动：创建 `.venv`、以可编辑模式安装依赖、安装 Playwright Chromium，
随后进入 `telecom-agent setup` 配置向导。

进阶选项（只装不进 setup / 跳过 Chromium）：

```bash
bash install/install.sh --no-setup
bash install/install.sh --skip-playwright
```

手动安装：

```bash
python3 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -U pip && pip install -e .
telecom-agent setup
```

## 配置

凭据放在运行时数据目录的 `.env` 中（`.env.example` 为最小模板）。核心项：

```bash
# 校园登录（模式：SCHOOL_<ID>_USERNAME / _PASSWORD）
SCHOOL_TELECOM_PARIS_USERNAME=你的学号
SCHOOL_TELECOM_PARIS_PASSWORD=你的密码

# LLM（OpenAI 兼容接口，二选一）
OPENAI_API_KEY=...
OPENAI_BASE_URL=...
OPENAI_MODEL=...
# 或使用 DeepSeek：
DEEPSEEK_API_KEY=...
```

`telecom-agent setup` 向导会引导你保存 LLM 配置与校园凭据。之后运行
`telecom-agent login` 通过 Playwright 完成 SSO（cerbère/WAYF）登录，会话会被
持久化供后续 `ddl` / `schedule` / `grades` 复用。

## 常用命令

```bash
telecom-agent                # 交互式对话（默认）
telecom-agent doctor         # 打印运行时路径与配置状态（--check 主动探测会话）
telecom-agent login          # 登录已启用的学校（Playwright SSO）
telecom-agent ddl            # 聚合各校 Moodle 作业 DDL
telecom-agent schedule       # 聚合 SynapseS 课表
telecom-agent grades         # 聚合 SynapseS 成绩
telecom-agent daily-report   # 生成/发送每日报告（--type morning|noon|evening）
telecom-agent web            # 打开本地 Web 配置界面（localhost:7860）
telecom-agent telegram-bot   # 启动 Telegram 机器人
telecom-agent wechat-bot     # 启动 WeChat ilink 机器人
telecom-agent email-watcher  # 监控邮箱并通过 Telegram 推送新邮件
telecom-agent mcp            # 启动 MCP 服务
telecom-agent install-daemons  # 为当前平台安装后台服务
telecom-agent update         # 拉取最新代码并重装
```

完整命令以 `telecom-agent --help` 为准。加 `--lang en|fr|zh` 可覆盖界面语言。

## MCP 与技能扩展

- `telecom-agent add-mcp-server <id> ...`：注册外部 MCP 服务（stdio / sse / http）
- `telecom-agent add-skill <name> ...` / `list-skills` / `manage-skill`：管理
  纯 prompt 技能

对话智能体自身也作为 MCP 服务对外暴露校园查询工具（`get_ddls` /
`get_schedule` / `get_grades`），可被其他 AI 智能体接入。

## 后台服务

```bash
telecom-agent install-daemons                 # 安装该平台的常驻/定时服务
telecom-agent install-daemons --services ...  # 只安装子集
telecom-agent install-daemons --daily-report-time 22:00
```

- **macOS / Linux**：生成并加载 launchd / systemd 服务。
- **Windows**：默认用任务计划程序（Task Scheduler）；`--backend psmux` 可改用
  分离会话管理常驻进程。

## 邮箱通知

配置 `EMAIL_USERNAME`（完整邮箱地址 `firstname.lastname@telecom-paris.fr`，注意
**不同于** SSO 登录 id）与 `EMAIL_PASSWORD`（IMT 共享 Zimbra `z.imt.fr`，IMAP 993 /
SMTP 587 STARTTLS）后，`telecom-agent email-watcher` 会监控收件箱并通过 Telegram
推送新邮件。

## MATLAB 图表（可选）

若安装了 MATLAB 并设置 `MATLAB_PATH`，对话智能体可调用 MATLAB 生成图表。

## 运行时数据

配置与状态存放在平台标准用户数据目录：

- Linux：`~/.local/share/telecom-agent`
- macOS：`~/Library/Application Support/telecom-agent`
- Windows：`%APPDATA%/telecom-agent`

可用 `TELECOM_AGENT_HOME` 覆盖。首次运行会自动从项目根目录（及旧版数据目录）
迁移遗留文件。

## 开发

```bash
pytest                       # 运行全部测试
telecom-agent doctor         # 排查运行时路径与配置
```

面向开发者的架构说明见 [`CLAUDE.md`](CLAUDE.md)；设计与分阶段实现记录见
`docs/superpowers/`。
