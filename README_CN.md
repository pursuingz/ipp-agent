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

安装脚本会在项目内创建 `.venv`，安装程序和 Playwright Chromium，然后进入配置向导。
手动安装方法见使用指南。macOS/Linux 安装脚本可使用 `--no-setup` 跳过向导，
或使用 `--skip-playwright` 跳过 Chromium 安装。

## 首次配置

首次交互配置会先用英文询问你希望使用 **简体中文、English 还是 Français**。
选择会保存，用于配置向导、命令行、Web 界面、机器人和通知。
学校页面、原始内容和第三方日志保留原语言。

按提示依次配置：

1. 模型服务商、API Key 和模型。聊天功能需要你自己的大模型 API 账号。
2. Télécom Paris 校园登录名和密码。
3. 可选的学校邮箱。邮箱地址可能与校园登录名不同。
4. 可选的其他学校账号和邮箱，先独立保存，供未来接入使用。

已有设置会保留。在同一台电脑重新下载项目，可能继续沿用之前的配置。
密码通过隐藏输入提示填写。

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
telecom-agent web                # 本地配置界面，localhost:7860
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
- 日报、提醒、主动通知和邮件监控可以通过 `telecom-agent install-daemons`
  安装为后台服务。
- `telecom-agent mcp` 向其他 AI 智能体提供校园工具，也支持注册外部 MCP 服务和提示词技能。
- 已安装 MATLAB 并设置 `MATLAB_PATH` 时，可以调用 MATLAB 生成图表。

交互式 CLI 执行 Python 前需要明确确认，代码使用当前账号的权限运行，不是沙箱。
Web 和机器人入口拒绝任意 Python 执行。发邮件目前还没有同样的宿主侧强制确认机制。
邮件监控可能将邮件主题和正文预览发送到 Telegram。使用前请阅读指南中的安全与隐私说明。

## 运行数据

配置和状态默认保存在项目目录之外：

- Linux：`~/.local/share/telecom-agent`
- macOS：`~/Library/Application Support/telecom-agent`
- Windows：通常为 `%LOCALAPPDATA%\telecom-agent\telecom-agent`

`telecom-agent doctor` 会打印实际路径。可通过 `TELECOM_AGENT_HOME` 指定运行目录。
首次运行可能迁移旧配置。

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
