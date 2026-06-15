# Phase 7 — Fork 收口计划（post-fork roadmap）

> 创建于 2026-06-12，分支 `fork/telecom-agent`。
> 这是 Phase 1–6 之后的收口计划。**不替代 `docs/plan_to_do.md`（那份保持不动，作为调研存档）**。
> 凡与 plan_to_do.md 冲突处，以本文件为准。

## 决策记录（2026-06-12，Will 拍板）

| 议题 | 决策 | 备注 |
|---|---|---|
| 飞书 / QQ bot | **正式删除**（代码 + 引用 + 依赖 + 测试一起清） | 原由飞书承载的推送改走 Telegram |
| `homework_agent` | **推迟**，本阶段不改造 | 删飞书时**不动**它内部的飞书推送代码，连同模块一起搁置；未来改造时数据源 Canvas→Moodle、推送→Telegram |
| `email_watcher` 推送 | 维持现状 | 已是 Telegram-push（resident service），删飞书不影响 |
| `care_check` | **保留** | 依赖已 telecom 化 |
| `overleaf_client` | **保留** | 模板暂缺（IP Paris 官方 LaTeX 模板未找到）；"拉模板"功能暂时空转，可接受 |
| `sjtu_templates/` | 暂留盘 | 等 IP Paris 模板找到后再替换目录结构 |

## 文档债（顺手清，无需拍板）

- **`AGENTS.md` 整个过时**：仍是 SJTU 状态（feishu/qq/news_aggregator/Canvas 全在），且正文把 "Claude" 机械替换成 "Codex"（"Canvas + Codex"、"Codex Haiku"）。同步成 telecom 现状，或直接删除。
- **`docs/plan_to_do.md` 的 mail 章节过时**：#6 仍在问邮箱服务器/OAuth，但已定（z.imt.fr，IMAP 993 / SMTP 587 STARTTLS，基本认证）。本文件已记录，plan_to_do.md 按约定保持不动。

---

## P0 — 删除飞书 / QQ（基本完成，2026-06-12）

目标：让 telecom fork 不再有飞书/QQ 的任何可达代码、配置项、依赖、入口、测试。

**进度（2026-06-12）：除 `scripts/feishu_bot.py`/`scripts/qq_bot.py` 待 Will 备份后再删，其余全部完成。**全量 `pytest` 258 passed；`grep feishu|qq`（排除微信 `weixin.qq.com`）仅剩 docs/superpowers 历史档、`homework_agent`（已搁置）、`taskschd.py` 的清理名单（故意保留）。

涉及文件（基于 2026-06-12 grep）：

1. ⏳ `scripts/feishu_bot.py`、`scripts/qq_bot.py` — **待删**：Will 备份后再删，本阶段不动。
2. ✅ `telecom_agent/cli.py` — feishu/qq 子命令早已未注册；第 243 行提示文案已去掉 "feishu-bot"。
3. ✅ `telecom_agent/config.py` — feishu/qq 访问器（含 `*_enabled`）已删，仅留 telegram/wechat。
4. ✅ `telecom_agent/web/server.py` — 飞书状态标志、config 字段、`_start_feishu_bot()`、`/api/feishu/start` 路由、`section=="feishu"` 分发、`_save_feishu()`、push-channels 映射全删；前端 `web/static/index.html` 的飞书卡片/`saveFeishu`/`startFeishuBot`/状态点/配置回填一并清除。
5. 🔵 `telecom_agent/scheduler/taskschd.py` — 见 P2；`_LEGACY_TASK_NAMES` 里的 `SJTUAgent-FeishuBot/QQBot` **故意保留**作为孤儿任务清理名单。launchd/psmuxd/systemd 的 .py 源已无 feishu/qq。
6. ✅ `telecom_agent/agent/tools.py` — 8 个飞书/QQ 死函数（`tool_setup_feishu`/`tool_setup_qq`/`tool_qq_*`/`_*_qq_users`，约 280 行）已删；编译通过、import OK（26 工具）。
7. ✅ `telecom_agent/news_aggregator/aggregator.py` — 复核无飞书/qq 引用，无需改动。
8. ✅ `requirements.txt` — `lark-oapi`、`qq-botpy` 已移除。
9. ✅ `tests/test_cli_qq_entry.py` — 保留为「断言 qq-bot/feishu-bot 入口不存在」的回归测试。
10. ✅ `tests/test_config.py` — `test_qq_fields_parsed` 已删。

**边界**：`telecom_agent/homework_agent.py` 内部的飞书推送（`_get_feishu_config`、`tenant_access_token`、`im/v1/messages`）**本阶段不动**——homework_agent 已决定推迟，连同模块搁置。

验证：`pytest`；`telecom-agent --help` 不再出现 feishu/qq；grep `feishu|qq` 仅剩 docs/superpowers 历史档与 homework_agent。

## P0 — tools.py 拆分 + 删 dead SJTU 工具体（未做，飞书/QQ 部分已先行完成）

- ✅ 飞书/QQ 死函数已从 tools.py 删除（见上节 #6）。
- ⬜ `telecom_agent/agent/tools.py`（删完飞书后约 4503 行）按类别拆分 —— **未做**。
- ⬜ 拆分时删除已不可达的 SJTU `tool_*` 函数体：libseat 座位预约、`tool_browse_mysjtu`、水源社区授权/热帖等。
- ⚠️ 原计划"与飞书清理一轮做完"已不成立（飞书已单独删完）；拆分时注意别再次翻动飞书改动区。
- 验证：`pytest`；CLI 与 bot 启动正常，campus 工具（`get_ddls`/`get_schedule`/`get_grades`）可达。

## P2 — scheduler 其余后端 SJTU 残留（✅ 已完成，2026-06-15 核查）

- 核查结论：四个后端已全部 telecom 化，无 feishu/qq/`com.sjtu.*` 残留。
  - `launchd.py` label `com.telecom.*`；`systemd.py` unit `telecom-agent-*`（`Description=Telecom Agent`）；`psmuxd.py` namespace `telecom-agent`；`taskschd.py` prefix `TelecomAgent`。
  - 四者注册的服务统一为 daily/morning/noon-report、remind、care-morning/evening、telegram、wechat、email-watcher、web。
- 唯一的 `SJTUAgent-*`（含 `FeishuBot`/`QQBot`）只在 `taskschd.py` 的 `_LEGACY_TASK_NAMES` 里，是 install 时清理旧版孤儿任务的名单（**故意保留**）。
- 本项实为之前 care-check / email-watcher telecom 化时一并清掉，原计划基于过时 grep 的误判，无需再动。

---

## P2 — 功能补齐（新投入）

- **全界面 i18n**：en/fr/zh 目前只有"地基"（语言开关 + 助手自适应）。补 web 配置页、setup 向导的逐句翻译。
- **Slack bot**：原 Phase 6 顺延项。删掉飞书/QQ 后，新 bot 建议直接基于（尚未抽取的）`BaseBotRunner` 实现。
- **更多学校接入**：多校架构就绪，仅 telecom-paris 真账号实测过。polytechnique 等 SSO/门户需真账号验证后再接。

## P3 — 工程债（不阻塞交付）

- **`BaseBotRunner` 抽取**：telegram/wechat ~65% 重复（REFACTOR_PLAN §2.2）。**在 P0 删完飞书/QQ 之后做**最省事，且为 Slack bot 铺路。
- **onlogon 自启"拒绝访问"**：telegram/wechat/web 开机自启任务装不上（权限/同名占用）。仅在需要 bot 开机自启时处理；手动跑不受影响。

## 推迟 / 阻塞项（记录，暂不动）

- `homework_agent` 改造（数据源→Moodle，推送→Telegram）——已决定推迟。
- `news_aggregator` 适配——仅 Moodle 通告源可直接做（已有 WS token），但等整体排期；其余源等 telecom 网站 URL。
- `overleaf` + `sjtu_templates`——等 IP Paris 官方 LaTeX 模板。

---

## 建议执行顺序

1. **P0 飞书/QQ 删除** + **tools.py 拆分/删 dead 体** + **scheduler 残留**（这三者在 tools.py / taskschd.py 上有重叠，一轮做完最省）。
2. 文档债（AGENTS.md）。
3. P2 i18n → Slack（Slack 前先 P3 的 BaseBotRunner）。
4. 多校接入（需真账号）。
