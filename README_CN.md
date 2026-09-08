# Telecom Agent

[English](README.md) | [Français](README_FR.md) | 简体中文

面向 **Télécom Paris / IP Paris** 的校园助手，提供大模型对话、Moodle 作业截止日期、
SynapseS 课表和成绩查询、提醒、邮件、Telegram 和微信机器人，以及本地 Web 配置界面。

**目前已接入 Télécom Paris。其他学校的账号与邮箱可以独立保存，但尚未实现它们的
真实登录、校园查询和多邮箱操作。**

本项目由一个上海交大校园助手 fork 而来。Python 包名为 `telecom_agent`，
命令为 `telecom-agent`。

配置方法、完整命令、语言设置、故障排查和当前限制见[完整使用指南](docs/GUIDE.zh-CN.md)。

## 安装

需要 Git 和 **Python 3.10 或更新版本**。先下载项目：

```bash
git clone https://github.com/pursuingz/ipp-agent.git
cd ipp-agent
```

Windows PowerShell：

```powershell
powershell -ExecutionPolicy Bypass -File .\install\install.ps1
```

macOS / Linux：

```bash
bash install/install.sh
```

安装脚本先选择语言并检测已有实例，再在项目内创建 `.venv`，安装程序和
Playwright Chromium，继续配置向导。
手动安装方法见使用指南。macOS/Linux 安装脚本可使用 `--no-setup` 跳过向导，
或使用 `--skip-playwright` 跳过 Chromium 安装。

## 首次配置

首次交互配置会先用英文询问你希望使用 **简体中文、English 还是 Français**。
语言选择先于只读的本地实例检测；偏好会保存到选定实例，用于配置向导、命令行、
Web 界面、机器人和通知。
学校页面、原始内容和第三方日志保留原语言。

检测明确确认没有已有实例时，直接继续普通配置，不展示检测摘要、冲突菜单或完整功能清单。
检查仍会执行，后台变更仍须逐服务确认。
否则提供四种选择：

1. **沿用旧安装**：保留旧入口，结束当前安装的配置。
2. **接管并保留数据**：让当前安装使用旧实例的数据。
3. **新建独立实例**：从空配置开始，使用独立数据、后台任务和 Web 端口。
4. **退出**：不更改已有安装。

检测不完整或权限不足不等于没有实例，不会自动接管未知任务。
当前安装已有绑定时，继续使用绑定的实例。

按提示依次配置：

1. 模型服务商、API Key 和模型。聊天功能需要你自己的大模型 API 账号。
2. Télécom Paris 校园登录名和密码。
3. 可选的学校邮箱。邮箱地址可能与校园登录名不同。
4. 可选的其他学校账号和邮箱，先独立保存，供未来接入使用。

已有设置只在你选择的实例中保留；独立实例不会从旧仓库或继承环境中静默导入凭据。
密码通过隐藏输入提示填写。

只有确认无旧实例的首次安装或接管，才可在本次安装会话中成功完成配置后、经你明确同意安装器修改 PATH，
成为默认 `telecom-agent` 命令。以前完成过配置不授权后续安装器运行修改 PATH。
独立实例不抢占默认入口：在其目录内，Windows 使用
`.\.venv\Scripts\telecom-agent.exe`，macOS/Linux 使用 `./.venv/bin/telecom-agent`；
也可在该实例选定的虚拟环境中使用 `python -m telecom_agent`。

配置后，登录学校：

```bash
telecom-agent login --school telecom-paris --show
```

`--show` 会显示浏览器。保存配置不代表连接已验证，请以实际登录结果确认能否访问。

## 日常使用

```bash
telecom-agent                    # 开始对话
telecom-agent ddl                # 查询作业截止日期
telecom-agent schedule           # 查询本周课表
telecom-agent grades             # 查询成绩
telecom-agent doctor             # 查看运行路径和配置状态
telecom-agent web                # 使用此实例分配的端口打开本地界面
```

校园命令不需要大模型密钥，聊天和机器人需要。
完整命令见 `telecom-agent --help`。使用 `telecom-agent --lang fr ddl`
可临时切换本次命令的语言，不修改已保存的偏好。

## 学校和邮箱设置

以后可以单独配置账号，不用重复配置模型：

```bash
telecom-agent setup --school
telecom-agent setup --email
telecom-agent setup --school telecom-paris --email
telecom-agent setup --school polytechnique
```

不提供学校标识时，会展示编号选择列表。已有信息可以保留或修改。
这些命令不会安装依赖、测试真实连接或启动聊天。

其他学校的信息与 Télécom Paris 账号和邮箱分别保存，不会覆盖主账号，
也不会因为保存信息就启用尚未接入的功能。

## 可选功能与安全

- Telegram 和微信机器人共用助手工具；可选依赖和账号配置见使用指南。
- 日报、提醒、主动通知和邮件监控可作为后台服务。向导逐项询问；只需提醒时可明确运行
  `telecom-agent install-daemons --services remind-check`。
- 普通提醒到指定时间才触发，不提前 30 分钟，最多补发迟到 5 分钟的提醒。
  `telecom-agent remind-check --test` 不发送通知、不消耗通知状态。
  桌面或 Telegram 渠道接受请求不等于实际显示或收到；微信定时提醒尚未接通。
- 可让助手通过 `check_setup` 或 `get_capability_details(name="reminders")`
  查询共享能力事实与被动状态；保存配置不代表服务已验证或消息已送达。
- `telecom-agent mcp` 向其他 AI 智能体提供校园工具，也支持注册外部 MCP 服务和提示词技能。
- 已安装 MATLAB 并设置 `MATLAB_PATH` 时，可以调用 MATLAB 生成图表。

Windows 接管旧任务前，必须逐服务明确确认，之后才备份其定义并禁用选中的旧任务。
不删除旧文件、不清理未选服务；仍提示有待处理旧任务时，请保留旧目录。
Linux/macOS 支持新建实例专属的 systemd/launchd 定义，但拒绝接管已有任务；
psmux 不支持托管实例。Windows 原生桌面通知尚未完成手动验收，具体平台限制见指南。

交互式 CLI 执行 Python 前需要明确确认，代码使用当前账号的权限运行，不是沙箱。
Web 和机器人入口拒绝任意 Python 执行。发邮件目前还没有同样的宿主侧强制确认机制。
邮件监控可能将邮件主题和正文预览发送到 Telegram。使用前请阅读指南中的安全与隐私说明。

## 运行数据

每个安装目录的 `.telecom-instance.json` 绑定其选定实例，不包含凭据。
新建托管实例的配置与状态位于：

- Linux：`~/.local/share/telecom-agent/instances/<id>`
- macOS：`~/Library/Application Support/telecom-agent/instances/<id>`
- Windows：通常为 `%LOCALAPPDATA%\telecom-agent\telecom-agent\instances\<id>`

`telecom-agent doctor` 会打印实际路径。显式使用 `TELECOM_AGENT_HOME` 的旧式或自定义
运行目录仍兼容；接管保留原数据目录，独立新实例不自动迁移旧设置。
不要提交安装绑定，也不要把重新克隆当成重置旧数据的方法。

不要提交凭据、运行状态或含密钥的截图，也不要用示例文件覆盖已保存的配置来重置向导。

## 开发

项目规范和架构见 [AGENTS.md](AGENTS.md)。
修改正在运行的后台服务代码后，请参考[服务重载说明](docs/reload-after-code-changes.md)。

```bash
python -m pytest
```

Windows 请使用项目虚拟环境：

```powershell
.\.venv\Scripts\python.exe -m pytest
```

自动化测试不能替代真实校园账号、邮箱和机器人的验收。
