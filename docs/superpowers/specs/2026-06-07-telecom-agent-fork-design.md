# Fork 设计:SJTU Agent → Télécom Agent

- 日期:2026-06-07
- 目标:将 SJTU Agent fork 改造为适配 **Télécom Paris**(Institut Polytechnique de Paris 成员校)的校园助手
- 执行策略:**方案 A —— 原地分阶段 fork**(当前 repo 开新分支,按依赖顺序分阶段替换,逐阶段独立验证)

---

## 0. 背景与约束

### 现状耦合面
SJTU 耦合极深:约 1781 处引用,横跨 103 个文件。成体系而非零散:

- **认证层**:jAccount 统一登录(`login.py` + Playwright,含验证码识别)
- **数据平台**(硬编码 URL):Canvas `oc.sjtu.edu.cn`、教务 `i/jwc.sjtu.edu.cn`、体育 `aihaoke.net`、体测 `phycai`、水源 `shuiyuan`、共享 `dyweb`、选课社区 `course.sjtu.plus`
- **LLM 后端**:思源一号 `models.sjtu.edu.cn`(OpenAI 兼容)
- **领域知识**:`prompts.py` 的 `SYSTEM_PROMPT` 深度写死 SJTU 校园常识
- **附属资产**:`sjtu_templates/` 交大毕业论文 LaTeX 模板

### 关键代码事实(决定 fork 形态)
1. `ddl_checker.py`(根级 2320 行)和 `login.py` 都是**平面函数,无平台基类**。fork 不是"替换一个适配器",而是**逐函数重写**。
2. bot 层很重(`telegram_bot.py` 1348 行),混入了平台无关逻辑(LaTeX 转换、md→html、快捷意图、文件处理),加 Slack 时需**抽取共享层**而非复制。

### 目标参数(已与用户确认)
| 维度 | 决策 |
|---|---|
| 方向 | **Fork 到 IPP 多校**(School 注册表抽象,非单校焊死)—— 见 §7(2026-06-07 增补,取代本节单校假设) |
| 目标校 | 主校 Télécom Paris + École Polytechnique;预留全部 5 所 IPP 成员校槽 |
| 改名 | `telecom-agent`(包 `telecom_agent`,命令 `telecom-agent`,目录/env 前缀 `TELECOM_AGENT_*`) |
| LLM | 多后端可配置(`base_url` + `api_key` + `model`) |
| 保留模块 | DDL 聚合、作业 Agent、每日报告+提醒、Web UI+MCP |
| Bot | Telegram(已有)+ Slack(新增);WhatsApp 缓一期(预留接口) |
| 界面语言 | **英法双语切换**(`language: en\|fr`,运行时切换);专名保留原文,移除中文 |
| 评分/学制 | **已确认**(抓包):按 `Période` 学段组织、`Coeff.` 加权、`Note finale`(/20)+ 转换分、`ECTS` —— 见 §7 |

---

## 1. 目标架构

### 命名
统一改为 `telecom-agent`(比 `ipp-agent` 准确:认证/教务都是 Télécom Paris 这一所)。

### 目录结构(相对现状的变化)
```
telecom_agent/              # 原 sjtu_agent/,整包重命名
  agent/                    # 引擎不动(chat_loop / runner / prompts / tools)
  campus/                   # 【新增】校园数据逻辑收编进包
    moodle.py               #   原 fetch_canvas → Moodle 取数
    synapses.py             #   原 fetch_icourse / fetch_schedule → SynapseS 课表/成绩
    auth.py                 #   原 login.py → SAML2 联邦登录
  bots/                     # 【新增】bot 共享层
    base.py                 #   会话管理 + streamed_turn + date_ctx + 快捷意图(平台无关)
    formatting.py           #   latex_to_unicode + to_telegram_html + to_slack_mrkdwn
    telegram.py             #   原 telegram_bot.py 瘦身
    slack.py                #   新增:slack-bolt Socket Mode
  i18n.py                   # 【新增】t(key) 译文查找 + 当前语言解析
  locales/                  # 【新增】en.json / fr.json 消息目录
  scheduler/ web/ extensions/ parsing/   # 保留
```
**决策**:借 fork 把根级裸模块 `ddl_checker.py` / `login.py` 收编进包内 `campus/`,顺手清掉 CLAUDE.md 记录的历史债。这两文件本就要逐函数重写,属"在改的代码上顺手改善",非无关重构。`news_aggregator/`、`sjtu_templates/` 删除。

### 配置 Schema 变化
| 删除字段 | 新增字段 |
|---|---|
| `zhiyuan_api_key` / 思源相关 | `llm.base_url` / `llm.api_key` / `llm.model` |
| `jaccount_username/password` | `telecom_username/password`(SAML IdP 凭证) |
| canvas/aihaoke/phycai/icourse cookies | `moodle.token` / `moodle.base_url` |
| `shuiyuan_*` / `dyweb_*` / 体育体测 | `synapses.base_url` + session cookie |
| `feishu_*` / `wechat_*` / `qq_*` | `slack.bot_token` / `slack.app_token` |
| —(原无) | `language`(`en` / `fr`,默认 `en`) |

同步改:`ConfigStore` 访问器、`setup_wizard.py`、`web/` 配置 UI、`.env.example`、`config.example.json`。`SJTU_AGENT_HOME` → `TELECOM_AGENT_HOME`,保留一次性迁移旧目录逻辑。

---

## 2. 数据层替换映射

### DDL / 课表 / 成绩 —— 函数级映射
| 现有(SJTU) | Télécom 对应 | 落点 | 处理 |
|---|---|---|---|
| `fetch_canvas` | Moodle 作业/事件 | `campus/moodle.py` | 重写 |
| `fetch_icourse` + `fetch_schedule` | SynapseS 课表 | `campus/synapses.py` | 重写 |
| `query_grades` | SynapseS 成绩(若暴露) | `campus/synapses.py` | 重写/待抓包确认 |
| `fetch_aihaoke` / `fetch_phycai` / `get_next_lab` | 无 | — | 删 |
| `_search_jwc` / `_search_shuiyuan` / `_search_dyweb` | 无 | — | 删 |

`tools.py` 中 `tool_get_ddls` / `tool_get_schedule` / `tool_query_grades` / `tool_download_assignments` 改数据源;`tool_get_next_lab` 等删除,并从 `TOOLS` 定义与 bot 快捷意图同步摘除。

### Moodle 取数 —— 双路线回退(关键风险)
Moodle 有官方 Web Service REST API(`/webservice/rest/server.php`,`wstoken` 鉴权;关键函数 `core_calendar_get_action_events_by_timesort` 取截止、`mod_assign_get_assignments` 取作业、`core_enrol_get_users_courses` 取课程)。但 IP Paris Moodle 是 **SAML2 联邦登录**,标准 `/login/token.php?username=&password=` 拿 token 多半走不通。

- **路 A(首选)**:抓 Moodle mobile SSO launch 流程拿 Web Service token → 纯 HTTP API,快且稳。
- **路 B(兜底)**:复用 SAML session cookie 直接打 Moodle AJAX 接口(同原 Canvas 抓取思路),确定能用但更脆。

实现时先抓包验证路 A,不行落路 B。

### SynapseS 取数
无公开 API,**只能 session 抓包**复刻课表/成绩 XHR 接口。完全依赖用户登录态。

### SAML2 登录(`campus/auth.py`,重写 `login.py`)
原 `login.py` 骨架(Playwright 自动填表 + 收集 cookie)整体复用,把"填 jAccount"换成"填 Télécom IdP":
```
1. 打开 moodle.ip-paris.fr/auth/saml2/login.php?idp=<télécom-paris>&passive=off
2. 跳转 Télécom Paris IdP 登录页 → Playwright 自动填账号密码
3. IdP 回 POST SAML assertion → 拿 Moodle session cookie
4. 收集并持久化 cookie(沿用 _collect_and_save + atomic_write_json)
5. SynapseS 是否与 Moodle 共享 IdP SSO → 待抓包;不共享则 auth.py 加第二登录目标
```
**待抓包确认**:`idp=` 具体标识符;是否有 2FA(有则复用 `ManualLoginRequired` 留人工介入口);原 jAccount 验证码识别逻辑大概率删除。

---

## 3. 删除清单 + Bot 层

### 删除清单(实际 git rm 在实现阶段按文件逐批再确认一次)
**整目录/整文件删:**
- `sjtu_agent/news_aggregator/`、`sjtu_agent/sjtu_templates/`、`get_shiyuan_api.py`
- `scripts/`:`feishu_bot.py`、`feishu_launcher.pyw`、`wechat_bot.py`、`qq_bot.py`、`email_watcher.py`、`shuiyuan_watcher.py`、`news_digest.py`、`care_check.py`

**文件内删段:**
- `ddl_checker.py`:体育/体测/校园搜索函数
- `cli.py`:`feishu-bot` / `qq-bot` / `wechat-bot` / `email-watcher` / `news-digest` 子命令
- `scheduler/*`:对应服务注册项
- `telegram_bot.py`:`/news*` 命令、`log_conversation` 调用、依赖 news 的快捷意图
- `daily_report.py`:若引用 news_aggregator 一并清理

**保留待复核**(平台无关):`overleaf_client.py`、`matlab_util.py`、`parsing/`、`extensions/`、`web/`、`scheduler/`、`scripts/{daily_report,remind_check,mcp_server}.py`

### Bot 层架构
目标:Telegram 与 Slack 共享一切平台无关逻辑,各自只写薄适配层。
```
bots/base.py        # 会话管理 + streamed_turn + 快捷意图 + _build_date_ctx(改 Europe/Paris)
bots/formatting.py  # latex_to_unicode(搬) + to_telegram_html(原) + to_slack_mrkdwn(新)
bots/telegram.py    # telebot 事件绑定 + 调 base/formatting
bots/slack.py       # slack-bolt Socket Mode
```
**Slack 适配层要点:**
- slack-bolt + Socket Mode(`app_token` + `bot_token`,无需公网 webhook)
- 事件:`message`、`file_shared`(复用 parse router);斜杠命令 `/report`、`/reminders`、`/reset`
- 权限:对齐 Telegram 白名单,改 Slack `user_id`;渲染走 `to_slack_mrkdwn`;文件回传用 `files_upload_v2`
- `cli.py` 加 `slack-bot` 子命令,scheduler 加对应服务

**顺手修的 bug**:`_build_date_ctx` 原硬编码北京时间 `+8` 与中式学期逻辑 → 改 Europe/Paris + Télécom 学制。

---

## 4. 分阶段执行计划

每阶段独立可验证、可单独提交。高不确定性的登录排早期。

| # | 阶段 | 主要产出 | 验证点 | 需用户配合 |
|---|---|---|---|---|
| 1 | 骨架:改名 + LLM 多后端 + i18n | 整包改名;CLI/目录/env 换;配置 schema 改 `llm.*` + 加 `language`;引入 i18n 框架(`i18n.py` + `locales/`);删纯独立模块(news_aggregator、sjtu_templates、get_shiyuan_api) | `pytest` 通过;`telecom-agent doctor` 正常;CLI chat 能用任意 OpenAI 兼容后端对话;`--lang fr` 切换 UI 文案 | 提供可用 LLM base_url+key |
| 2 | SAML 登录(`campus/auth.py`) | 重写 login.py;Playwright 自动登录 Télécom IdP,持久化 Moodle/SynapseS cookie;保留 `ManualLoginRequired` | `telecom-agent login` 跑通,产出有效 cookie | **抓包**:Moodle 登录跳转(idp、是否 2FA)+ 账号 |
| 3 | Moodle DDL(`campus/moodle.py`) | 路 A(WS token)优先,回退路 B(session AJAX);接 `tool_get_ddls` | `telecom-agent ddl` 列出真实 Moodle 作业截止 | **抓包**:确认路 A 是否可行 |
| 4 | SynapseS 课表/成绩(`campus/synapses.py`) | session 抓包复刻接口;接 `tool_get_schedule`/`tool_query_grades`;时区 Europe/Paris | 问"今天有什么课"返回真实课表 | **抓包**:SynapseS 课表/成绩 XHR |
| 5 | 收尾清理 + 系统提示词 | git rm 剩余 SJTU 残留;`grep -i sjtu` 清零;prompts.py 重写(见 §5) | `pytest` 通过;全仓 grep 无残留;各子命令能启动 | — |
| 6 | Bot 层 | 抽 base/formatting;Telegram 瘦身回归;新增 slack.py + `slack-bot` 子命令 + scheduler 服务 | Telegram 回归;Slack 能对话/查 DDL/收发文件 | 提供 Slack bot_token+app_token |
| 7 | Web UI + 向导 + 文档 + 译文补全 | setup_wizard、web/、.env.example、config.example.json、README 同步新 schema;补全 `fr.json` 全部译文 | `telecom-agent web` 能写出可用 config;en/fr 切换全链路冒烟 | — |

### 测试策略
- 现有 SJTU 专属测试(`test_icourse_ddl`、`test_config` 的 `oc.sjtu` 断言等)随对应阶段改写或删除,不留误导性绿灯。
- Moodle / SynapseS 解析逻辑用抓包真实响应做 fixture,TDD(先写解析测试再写解析代码)。登录/网络副作用走手动冒烟。

### 依赖与节奏
阶段 1 无外部依赖,可立即开始。阶段 2 是全局阻塞点(登录是 3/4 取数前提且不确定性最高),紧随其后优先攻克。阶段 5/6/7 相对独立,可在 2–4 跑通后并行。

---

## 5. 系统提示词 + 界面语言

### `SYSTEM_PROMPT` 重写(结构留,内容重写)
**保留骨架**(平台无关):核心原则、启动检查、配置引导流程、查询/下载/提醒行为、`send_email` 二次确认、文件解析/MCP/skill 管理段。

**替换内容:**
| 现有段落 | 处理 |
|---|---|
| 工具选择策略(canvas/aihaoke/i.sjtu/course.sjtu.plus) | 重写为 Moodle/SynapseS 两源 |
| jAccount 配置引导 | → Télécom IdP 凭证 + Moodle 取数配置引导 |
| 成绩查询(i.sjtu) | → SynapseS;评分制改 /20 + ECTS |
| 课表段(学年第几学期) | → Télécom 学制措辞(period/semester 待确认) |
| Canvas 作业提交 | → Moodle 提交(API 支持则保留,否则降级只读) |

**直接删**:选课社区、水源/dyweb/jwc 搜索、browse_mysjtu/my.sjtu 业务、图书馆座位、物理实验、交大邮箱、微信/飞书/QQ 配置段、硬编码「近期更新」清单。
**新增**:Slack bot 配置段。

### `_TOOL_LABELS` 同步
删除已移除工具标签;Canvas→Moodle;`query_grades` 去掉"教学信息服务网"措辞;新增 Slack 相关。

### 本地化的两个实质差异(非字符串替换)
1. **评分制**:SJTU 绩点/GPA(/4)→ 法国 **/20 + ECTS**。`query_grades` 展示逻辑改 /20 平均分 + ECTS 学分,不照搬绩点公式。
2. **学制**:Télécom 可能 period 制(P1–P4)而非中式学期。`_build_date_ctx` 推算逻辑待抓包确认后改。

### 界面语言 —— 英法双语切换
引入轻量 i18n:`telecom_agent/i18n.py` 提供 `t(key, **kwargs)`,从 `locales/en.json` / `locales/fr.json` 按配置 `language`(en/fr,默认 en)查译文;运行时可切换(配置项 + CLI `--lang` + setup 选项)。
- **固定 UI 文案**(CLI 输出、bot 回复模板、web UI、setup wizard、terminal_ui、`_TOOL_LABELS`)→ 走 message catalog,en/fr 各一份。
- **LLM 自由回复**→ 不维护两份 `SYSTEM_PROMPT`;用单一英文 prompt + 按 `language` 动态注入一句 `Always respond to the user in {English|French}.`,由模型用目标语言作答。
- **专有名词**(Moodle、SynapseS、course code、notes /20 等)不翻译。
- 中文全部移除。
- 代码注释不强制翻译(不影响用户),按需处理。

---

## 6. 待办的不确定性 —— 2026-06-07 抓包后状态

1. ~~Télécom IdP `idp=` + 2FA~~ → **已解**:`idp=9db0de7988a4bf8cac68ddab968afc00`,SSO = cerbère,**无 2FA**(见 §7)
2. ~~Moodle 路 A(WS token)可行性~~ → **已解**:`token.php` 密码路废(SAML-only `invalidlogin`);改 Playwright cerbère 登录 → `admin/tool/mobile/launch.php` 取 token(见 §7)
3. ~~SynapseS 接口 + 是否共享 SSO~~ → **已解**:与 Moodle 共享 cerbère SSO;课表 `calendar/events-fc`(JSON)、成绩 `liste-notes/<id>`(HTML 表)已抓(见 §7)
4. ~~评分/学制~~ → **已解**:`Période` 学段 + `Coeff.` + `Note finale`/20 + 转换分 + ECTS(见 §7)

**剩余待抓(用到时再抓,非当前阻塞):** École Polytechnique 的 SSO 表单字段 + 其 Moodle `saml_idp` + SynapseS 地址;cerbère 密码页的表单 selector(Phase 2 实现时抓一次)。

---

## 7. 多校架构 + 抓包结论(2026-06-07 增补,取代前文单校假设)

用户在 Phase 1 完成后提出:**跨多所 IPP 成员校都有课,需预留多校接口**。这推翻 §0/§1 的"单校 fork"前提与 §1 的"单校不必抽象"判断。以下为新的权威设计。

### 7.1 用户实际拓扑(已确认)
| 事实 | 内容 |
|---|---|
| 凭据 | **每校一套独立账号密码**(Télécom 一套、Polytechnique 一套…) |
| SSO | 共用 **cerbère**(`cerbere.telecom-paris.fr`)作 Moodle IdP 入口;各校 IdP 不同,**无 2FA** |
| Moodle 跨校 | **不跨校**:Télécom 账号登 `moodle.ip-paris.fr` 只见 Télécom 课;Polytechnique 课需 Polytechnique 账号单独登 |
| SynapseS 跨校 | **不对称**:Télécom 账号能看 Télécom+Polytechnique 两校课/成绩;Polytechnique 账号只看自己 |
| 当前选课 | Télécom + Polytechnique 两校;注册表预留 5 所(+ ENSTA / ENSAE / Télécom SudParis) |

### 7.2 School 注册表(取代 §1 配置 Schema 的扁平 telecom_* 字段)
每个"学校"是一个配置实体;登录 / Moodle / SynapseS 连接器**遍历已启用学校**,不焊死 Télécom。

```json
"schools": {
  "telecom-paris": { "enabled": true, "priority": 1, "sso": "cerbere",
                     "moodle":   { "base_url": "https://moodle.ip-paris.fr",
                                   "saml_idp": "9db0de7988a4bf8cac68ddab968afc00" },
                     "synapses": { "base_url": "https://synapses.telecom-paris.fr" } },
  "polytechnique": { "enabled": true, "priority": 2, "sso": "<待抓>",
                     "moodle":   { "base_url": "<待抓>", "saml_idp": "<待抓>" },
                     "synapses": { "base_url": "<待抓>" } },
  "ensta-paris":      { "enabled": false, "priority": 3 },
  "ensae":            { "enabled": false, "priority": 4 },
  "telecom-sudparis": { "enabled": false, "priority": 5 }
}
```

- **凭据进 `.env`,按校命名**(密钥不进 config.json,守红线):`SCHOOL_TELECOM_PARIS_USERNAME/PASSWORD`、`SCHOOL_POLYTECHNIQUE_USERNAME/PASSWORD`…;`setup_wizard` 负责写入。
- **`sso`** = 登录适配器标识:`cerbere` 对应一套 Playwright 表单 selector;各 IdP 一个小适配器。这就是现在被多校需求**正当化**的登录抽象(§1 曾以 YAGNI 否决,作废)。
- **`priority`**(数字小=优先):跨校数据合并的冲突裁决依据。

### 7.3 聚合语义:遍历 + 优先级去重(取代早先 `covers` 优化)
Moodle DDL/作业、SynapseS 课表/成绩**一律**:遍历所有 `enabled` 且配了对应数据源的学校 → 各登各抓 → 合并 → 去重 → **冲突按 `priority` 高者胜**。
- 去重键:成绩 = `Code UE` + `Période`;课表 = 标题 + 起止时间(或事件 id);Moodle 作业 = 课程 + 作业标题 + 截止。
- 实例化到当前用户:Télécom SynapseS 本就返回两校数据,若同时启用 Polytechnique SynapseS 则 Polytechnique 课重复 → priority 留一份。用户也可关掉 Polytechnique 的 `synapses` 靠 Télécom 单源顶,设计两者皆支持。

### 7.4 登录(`campus/auth.py`)—— 已确认方案
- **token.php 密码路废**:带 `service=moodle_mobile_app` 仍返回 `invalidlogin`(账号是 SAML-only,本地无密码,密码在 cerbère)。
- **方案**:Playwright 按 `school.sso` 驱动 IdP 登录(无 2FA 可全自动)→ 直打 `auth/saml2/login.php?idp=<saml_idp>&passive=off` 跳过选校页直达 cerbère → 拿 `MoodleSession`;再访问 `admin/tool/mobile/launch.php?service=moodle_mobile_app&passport=<rand>&urlscheme=moodle` 截 `moodle://token=<base64>` 取 WS token。SynapseS 走同一 SSO 拿 `ENT-SESSION` + `TPTauth`。
- 每校独立会话缓存;`ManualLoginRequired` 兜底保留。

### 7.5 SynapseS 接口形状(`campus/synapses.py`)—— 已抓(base `synapses.telecom-paris.fr`)
- 认证:cookie `ENT-SESSION` + `TPTauth`;请求头需 `x-requested-with: XMLHttpRequest`。
- **课表**:`GET /calendar/events-fc?start=<ISO>&end=<ISO>&_=<ms>` → FullCalendar JSON 数组。字段 `title`/`start`/`end`/`type`/`typeCode`/`description`/`color`;教室在 `titleDetails`(HTML,`<div class="evthead">Salles</div>…`)里解析。
- **成绩**:`GET /liste-notes/<id>`(referer `mon-dossier-pedagogique/<id2>`) → HTML 单表(thead/tbody ~22 行,12 列):`Code UE`/`Intitulé UE`/`Période`/`Domaine`/`État`/`Groupe`/`Coeff.`/`Note initiale`/`Note finale`(强调)/`Note finale transposée`/`ECTS`。BeautifulSoup 解析。
- 待解:`<id>`/`<id2>` 是按学生的数字 id —— 实现时从登录后 `mon-dossier-pedagogique` 落地页抓链接推导。

### 7.6 落地顺序(更新 §4 的 2–4)
- **Phase 1 已完成**(2026-06-07,见 plan 的 Execution Record):改名 + i18n + LLM 默认 + 删 `get_shiyuan_api`。偏差:`news_aggregator`/`sjtu_templates` 经用户决定保留/缓到 Phase 5。
- **Phase 2**:School 注册表 + ConfigStore 多校访问器 + `.env` 按校凭据 + 向导;`campus/auth.py` 通用登录(先实现 `cerbere` 适配器 + launch.php 取 token)。
- **Phase 3**:`campus/moodle.py` Moodle DDL/作业,遍历学校(先 Télécom;Polytechnique Moodle 待抓 idp 后增量)。
- **Phase 4**:`campus/synapses.py` 课表(JSON)+成绩(HTML),遍历学校 + priority 去重(先 Télécom 单源覆盖两校)。
- Phase 5/6/7 不变(收尾+prompts / bots+Slack / web+向导+译文)。
