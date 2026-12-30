# 进阶玩法：个人向量知识库 × 每日认知盲区小飞轮（Daily-ZPD）

如果你已经搭好 `second-brain` 个人知识库与跨设备长期记忆，最能把碎片收藏变成**真实认知复利**的玩法，就是配上一套 **「云端知识底座 + 本地 ¥0 每日认知盲区小飞轮」**：

> 每天把你刚收藏的新文章、历史知识库和长期画像结合起来，基于维果茨基的 **「最近发展区（ZPD）」** 理论，为你定制一篇跨学科深度拓展长文 + **3 道非开放性检验题**，自动渲染成手机端杂志风 HTML 邮件发到邮箱；你随时在手机点「回复」或在电脑对话里作答，AI 自动批改纠偏，并把你的 **「掌握反馈」** 回写云端 `second-brain`，动态校准明天的选题和难度。

---

## 一、五段式云端 + 本地混合飞轮架构

```mermaid
flowchart TD
    C1["03:00 云端保活 (Worker Cron / CNB keepalive)"]
    C2["03:15 云端采集 (GitHub Actions / CNB -> 01_raw/)"]
    L1["11:30 本地洗稿入库 (01_raw/ -> 02_cleaned/ -> 云端 Zilliz)"]
    L2["12:00 本地生成 ZPD 文章 + 渲染精美 HTML 发邮件 + 回写防重索引"]
    L3["12:30-18:00 分时段回信巡检 (Session 联动门禁 -> 拉取邮件回信 -> 批改纠偏 -> 更新掌握度 -> 同线程 HTML 回邮)"]
    SB["云端 second-brain (personal_knowledge + ai_memory project:daily-zpd)"]

    C1 --> C2 --> L1 --> SB
    SB --> L2
    L2 -. 手机随时看/回信 .-> L3
    L3 --> SB
```

**为什么采用「云端数据底座 + 本地算力飞轮」？**
* **状态、知识、记忆、邮件全在云端**：跨设备共享；哪怕电脑关机，手机上的收藏和回信都在云端安稳排队，下次开机自动补跑，不丢不漏。
* **深度写作与批改跑在本地 AI 客户端**：直接吃现有订阅额度（**¥0 额外大模型 API 费用**），兼顾顶级长文深度与零边际成本。

---

## 二、核心组件与安全防呆设计

本仓库已内置完整的移动端排版与双向邮件状态桥接脚本：

1. **[scripts/render_zpd_email.py](../scripts/render_zpd_email.py)**：
   * 彻底绕开普通邮件客户端 `Markdown -> HTML` 解析器容易串行、缩进过宽的痛点；
   * 输出 **100% 内联 CSS** 的移动端杂志风 HTML 邮件（深色头图、今日难度校准卡、章节蓝条、暖黄色反问/金句卡、文献卡片、独立 `Q1/Q2/Q3` 答题卡片）。
2. **[scripts/zpd_mail.py](../scripts/zpd_mail.py)**（零凭证、纯本地确定性状态机）：
   * **防自发自收死循环**：在 `state/zpd_mail/state.json`（已被 `.gitignore` 忽略，不污染 Git）中记录所有机器人消息 ID 与线程 ID，即使自己邮箱发给自己收也能 100% 精准区分“AI 发的信”与“你回的信”。
   * **防陌生人提示词注入**：只处理已登记 `Daily-ZPD` 线程中的消息，并强制校验 `From` 命中 `.env` 里的 `ZPD_ALLOW_SENDER` 白名单。
   * **Session 状态三重联动自停（`check-gate`）**：只要你当天已经在本地对话 Session 中答完题、或跨设备在 `second-brain` 写入了当日 `掌握反馈`、或通过邮件完成过批改，后续整点巡检立刻门禁拦截、自动停止轮询，不再查邮箱。
   * **自动剥离引用正文**：支持中英文 Gmail / QQ 邮箱 / Apple Mail 历史引用截断，只提取你的最新作答。

---

## 三、4 个本地定时任务配置模板（以 Antigravity + Gmail 插件为例）

> **前置准备**：
> 1. 安装并登录支持邮件收发的插件（如 Antigravity 官方 `Gmail` 插件）；
> 2. 在本地 `.env` 填好 `ZPD_ALLOW_SENDER=你的邮箱@gmail.com`（可选填 `ZPD_SESSION_ID=<12:00 复用对话 ID>`）；
> 3. **国内纯境内免代理用户**：文章生成、HTML 渲染（`render_zpd_email.py`）与 Session 联动完全通用，只需把发信/收信一步替换为你自己的 QQ/163 SMTP+IMAP 脚本或飞书机器人即可。

### 1. 每日 `11:30`：知识库洗稿入库（为 12:00 备料）
* **Cron**：`CRON_TZ=Asia/Shanghai 30 11 * * *`
* **任务内容**：执行 `git pull --rebase origin main` → 按 `.agents/skills/clean-knowledge/SKILL.md` 将 `01_raw/` 中新增文章/B 站视频洗稿至 `02_cleaned/` → 运行 `python -u scripts/push_to_cloud.py` 增量推送至云端 → 提交推送 Git。

### 2. 每日 `12:00`：认知盲区文章推送 + 精美 HTML 发信
* **Cron**：`CRON_TZ=Asia/Singapore 0 12 * * *`（建议开启同对话续写 `--reuse-conversation`）
* **核心 Prompt 模板**：

```text
请先调用 second-brain 的 search_memory（同时检索 global 个人背景记忆与 scope="project:daily-zpd" 的历史学习记录与掌握反馈）和 search_knowledge 了解我的背景、近期关注点与已收藏知识，并结合以往已经推送过的文章（严格避免重复）。

请基于你对我的了解，结合维果茨基的「最近发展区」理论，每天为我写一篇拓展我认知边界的文章。主动探索那些我尚未掌握、但经过适当引导和独立思考就能理解的知识，参考既往掌握反馈动态调整学习难度，通过案例、反问和跨学科联想，引导我深入思考，真正理解和内化知识。请为关键观点附上真实、可核实的参考来源及链接。最后，提出三个具体、可回答且非开放性的问题，检验我是否真正理解了核心原理。

文章生成后，依次完成：
1. 调用 second-brain 的 update_memory 将今天的「日期｜领域：主题与核心概念」追加到 scope="project:daily-zpd" 的滚动索引中（不存在则 save_memory）；
2. 将完整文章保存为 UTF-8 文件 state/zpd_mail/tmp/latest_article.md，运行 `python -u scripts/zpd_mail.py render-article --input state/zpd_mail/tmp/latest_article.md --date <今日YYYY-MM-DD>` 生成移动端精美 HTML 与本地归档；
3. 调用 `gmail mutate send --to <你的邮箱> --subject "<subject>" --html --body-file "<html_path>"` 发送邮件，并用 `zpd_mail.py record-sent` 登记消息 ID 与线程 ID（如遇无人值守发信限制则降级为 `create-draft`）。
```

### 3. `12:30` / `13:30` + `13:00–18:00` 整点：分时段邮件回信批改巡检
为了让午间高频、午后低频且 18:00 后彻底静默（零多余空跑），推荐拆为互补的两个精准触发器，共用同一段任务逻辑：
* **午间半小时补巡**：`CRON_TZ=Asia/Singapore 30 12,13 * * *`（覆盖 `12:30`、`13:30`）
* **午后整点巡检**：`CRON_TZ=Asia/Singapore 0 13-18 * * *`（覆盖 `13:00`、`14:00`、`15:00`、`16:00`、`17:00`、`18:00`，18:00 为当天最后一次）

**巡检执行流程**：
1. 先运行 `python -u scripts/zpd_mail.py check-gate`：若当日已在对话 Session 或邮件中作答，直接停止轮询；
2. 复核 `second-brain`（`scope="project:daily-zpd"`）当日记录是否已含 `掌握反馈`：若有，运行 `zpd_mail.py mark-session-answered` 并停止轮询；
3. 检索近 7 天 `subject:(Daily-ZPD)` 邮件，交由 `zpd_mail.py find-pending` 过滤出未处理回信；
4. 对每条新回信：校验发件人白名单并剥离引用（`zpd_mail.py parse-reply`）→ 对照归档原文与 3 道原题批改纠偏 → 回写 `second-brain` 掌握反馈 → 用 `zpd_mail.py render-reply` 渲染 HTML 点评卡片同线程回复 → 调用 `zpd_mail.py mark-processed` 防重。

---

## 四、常用本地调试命令

```bash
# 查看今日 Session 联动门禁状态（不改写 state.json）
python -u scripts/zpd_mail.py check-gate --dry-run

# 预览将一篇 Markdown 文章渲染为移动端 HTML 邮件
python -u scripts/zpd_mail.py render-article --input path/to/article.md --date 2026-12-30

# 手动标记某日已在其他渠道完成作答（停止当日剩余邮件轮询）
python -u scripts/zpd_mail.py mark-session-answered --date 2026-12-30 --source manual
```
