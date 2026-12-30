# second-brain-mcp-template `v1.2.0`

> **¥0/月** 个人云端知识库（微信公众号 + B 站视频）与跨设备 MCP 长期记忆系统模板。  
> 资产私有可控（Git Markdown） · 双模式支持（**海外 Serverless 版** & **纯中国境内免代理版**） · 内置借鉴 [`dsh-fish-memory`](https://github.com/Yuuyuko-uu/dsh-fish-memory) 的分类半衰期时间衰减与召回强化重排模型。

> [!IMPORTANT]
> **使用前必读**：点击页面右上角 **`Use this template` → `Create a new repository`** 时，**请务必将你的新仓库设为 `Private（私有）`**！  
> 切勿把你的个人收藏笔记、`.env` 凭证或隐私配置提交到公开仓库；也不要多人共用同一个 Token 或向量库，每人使用本模板独立部署一套同样是 **¥0/月**。

---

## 🧭 30 秒选型导流（选最适合你的那一条）

| 你的使用场景 | 推荐路线 | 梯子 / 备案 | 成本 | 入口 |
| :--- | :--- | :--- | :--- | :--- |
| **纯小白 / 极度怕折腾命令行** | 不建议自建！直接用国产现成免代码组合：**腾讯 `ima` / Get 笔记**（微信文章自动入库）+ **`flomo` 官方 MCP**（轻量跨端记忆），5 分钟开箱（代价：数据托管在厂商，无半衰期记忆与 B 站秒级空降） | **0 梯子 / 0 备案** | ¥0 起 | 直接下载对应 App 即可 |
| **国内无代理 + 坚持 ¥0 自建 + 资产归自己** | **🇨🇳 纯中国境内免代理版（CN 模式）**：Zilliz 中国版 Free + 硅基流动免费 `bge-m3`/ASR + 腾讯云 CNB + 本地轻量 MCP + 一键交互式向导 | **0 梯子 / 0 备案** | **¥0/月** | 👉 **[QUICKSTART_CN.md](./QUICKSTART_CN.md)** |
| **已有稳定代理（开发者/极客）** | **🌍 海外 Serverless 版（默认）**：Cloudflare Workers + Workers AI + Zilliz 国际版 Free + GitHub Actions，多台电脑只填 6 行 JSON 零本地依赖 | 需代理 / **0 备案** | **¥0/月** | 👉 **[QUICKSTART.md](./QUICKSTART.md)** |

---

## 核心架构：四层异步漏斗

```mermaid
flowchart TD
    subgraph S1["1. 端侧极简采集 (Android & iOS)"]
        W["微信公众号 (手机快捷指令 1 秒直推)"]
        B["B 站视频 (丢进公开专用收藏夹)"]
    end

    subgraph S2["2. 云端异步收割 (免 24h 开机)"]
        INBOX["收件箱: 海外 Worker /inbox | 境内 CNB 私有 Issue (可选飞书多维表格)"]
        CI["每日定时任务: 海外 GitHub Actions | 境内 CNB (.cnb.yml)"]
        ASR["硅基流动免费 SenseVoiceSmall (无字幕视频临时转写即删)"]
    end

    subgraph S3["3. 私有真相源与双轨洗稿"]
        RAW["私有 Git 仓库 01_raw/"]
        CLEAN["私有 Git 仓库 02_cleaned/"]
        T1["主轨 ¥0: 本地 AI Agent 洗稿"]
        T2["备轨 ~¥2/月: DeepSeek Flash 谷价兜底"]
        PUSH["content_hash 增量切片推送"]
    end

    subgraph S4["4. 跨端 MCP 大脑"]
        MCP["MCP 服务: 海外 Cloudflare Worker Remote MCP | 境内本地轻量 stdio MCP"]
        DB1["Zilliz Cloud: personal_knowledge (Dense + 中文 jieba BM25 + RRF)"]
        DB2["Zilliz Cloud: ai_memory (半衰期衰减 + 召回强化)"]
        CLIENTS["多台电脑 / 多 AI 客户端 (Antigravity / Cursor / Claude Code / Cherry Studio)"]
    end

    W --> INBOX --> CI
    B --> CI
    CI -. 无字幕且 <=60分钟 .-> ASR --> RAW
    CI --> RAW
    RAW --> T1 --> CLEAN
    RAW -. 积压兜底 .-> T2 --> CLEAN
    CLEAN --> PUSH --> MCP
    MCP --> DB1
    MCP --> DB2
    CLIENTS <--> MCP
```

### 核心特性

* **真相源与索引解耦**：私有 Git 仓库里的纯文本 Markdown（`01_raw/` → `02_cleaned/`）才是唯一真相源，向量库随时可删可重建。
* **知识库与长期记忆物理双表隔离**：
  * `personal_knowledge`：Dense 语义 + 中文 `jieba` BM25 全文 + RRF 融合 + 单文档最多 2 条跨源多样性限流 + B 站 `[MM:SS]` 自动转 `?t=秒数` 秒级空降链接。
  * `ai_memory`：分类半衰期时间衰减（`profile/preference` 衰减极慢、`temp` 短期淡出）+ 召回异步强化 + 相似度 `> 0.90` 防重。
* **零音频进 Git**：无字幕 B 站视频（≤60 分钟）仅在系统临时目录拉取最低码率 `.m4a` 纯音频，经硅基流动免费 `SenseVoiceSmall` 转写后立即销毁。
* **无感被动运维（Passive Ops）**：`bili_cookie_expired` / `new_channel_detected` / `raw_backlog_high` / `need_local_pending` 四类告警通过 MCP `[System Notice]` 由日常对话中的 AI 顺口提醒并一键清除（海外版存 Cloudflare KV，境内版存 Zilliz 第 3 张表 `system_alerts`）。
* **进阶联动：每日认知盲区小飞轮（Daily-ZPD + 邮件双向问答）**：结合 `second-brain` 知识库与历史掌握度，每天自动生成维果茨基 ZPD 跨学科深度文章 + 3 道闭环检验题，通过 `scripts/render_zpd_email.py` 渲染移动端杂志风 HTML 邮件直发手机；内置按需批改 Skill（`.agents/skills/grade-zpd-mail/SKILL.md`，零整点弹窗打扰）与 `scripts/zpd_mail.py` 防死循环/白名单/Session 联动工具，详见 👉 **[docs/daily_zpd_flywheel.md](./docs/daily_zpd_flywheel.md)**。

---

## 免费技术栈对照表（双模式均 ¥0/月）

| 层次 | 🌍 海外 Serverless 版 | 🇨🇳 纯中国境内免代理版 | 免费额度 |
| :--- | :--- | :--- | :--- |
| **MCP 入口** | Cloudflare Workers（Remote MCP） | 本地轻量 stdio MCP（`mcp_local/server.py`） | Workers 10万次/天；本地 ¥0 |
| **状态/告警存储** | Cloudflare KV | Zilliz 第 3 张表 `system_alerts` | 免费包含 |
| **多语言向量化** | Workers AI（`@cf/baai/bge-m3`） | 硅基流动免费 `BAAI/bge-m3`（1024 维） | 均免费 |
| **云端向量库** | Zilliz Cloud 国际版 Free | Zilliz Cloud 中国版 Free（阿里云/腾讯云） | 5GB + 250万 vCU/月 + 5张表 |
| **私有仓 & 定时收割** | GitHub Private Repo + Actions | 腾讯云 CNB（`cnb.cool`）私有仓 + `.cnb.yml` | GitHub 2000分/月；CNB 100G + 160核时/月 |
| **无字幕语音转写** | 硅基流动 `SenseVoiceSmall` | 硅基流动 `SenseVoiceSmall`（与向量共用 Key） | 免费开放（<50MB / <1h） |
| **结构化洗稿** | 主轨本地 AI ¥0 / 备轨 DeepSeek Flash 谷价 | 主轨本地 AI ¥0 / 备轨 DeepSeek Flash 谷价 | 主轨 ¥0 |

---

## 文档索引

* **[docs/daily_zpd_flywheel.md](./docs/daily_zpd_flywheel.md)**：🔄 个人知识库 × 每日认知盲区小飞轮（Daily-ZPD + 移动端 HTML 邮件双向批改 + Session 联动）
* **[QUICKSTART_CN.md](./QUICKSTART_CN.md)**：🇨🇳 纯中国境内免代理版 15 分钟部署手册（含一键向导 & AI 伴随式部署 Prompt）
* **[QUICKSTART.md](./QUICKSTART.md)**：🌍 海外 Serverless 版 15–30 分钟部署手册（含 AI 伴随式部署 Prompt）
* **[docs/mobile_ios_shortcuts.md](./docs/mobile_ios_shortcuts.md)**：📱 iOS 手机端一键收藏完整教程（覆盖 CNB 境内版、Worker 海外版、飞书 Webhook）
* **[docs/mobile_cn_inbox.md](./docs/mobile_cn_inbox.md)**：📱 Android 纯境内版收件箱配置指南（CNB 私有 Issue 主推 + 飞书多维表格高阶可选与劝退说明）
* **[docs/android_http_shortcuts.md](./docs/android_http_shortcuts.md)**：📱 Android 海外版配置指南（FlClash 覆写 + Worker `/inbox`）
* **[docs/multi_device_setup.md](./docs/multi_device_setup.md)**：💻 多设备跨端接入指南（Antigravity / Cursor / Claude Code / Cherry Studio）
* **[docs/second_brain_rules.md](./docs/second_brain_rules.md)**：🧠 全局 AI Rules 规则模板
* **[.agents/skills/clean-knowledge/SKILL.md](./.agents/skills/clean-knowledge/SKILL.md)**：✨ 本地 AI Agent 主轨洗稿 Skill

---

## 常用运维命令

```bash
# === 纯中国境内免代理版（CN 模式） ===
python -u scripts/setup_cn.py                 # 一键交互式初始化向导（Windows 可直接双击 setup_cn.bat）
python -u scripts/collect_inbox_cn.py         # 手动采集 CNB 私有 Issue / 飞书多维表格收件箱
python -u scripts/test_cn.py                  # 境内模式全量离线单测与本地 stdio MCP 协议测试

# === 海外 Serverless 版 ===
python -u scripts/ensure_tokens.py            # 自动生成强随机 MCP_TOKEN 与 INGEST_TOKEN 到 .env
python -u scripts/init_zilliz.py              # 初始化 Zilliz 双表（CN 模式加 --with-alerts 建 3 张表）
python -u scripts/setup_and_test_mcp.py       # 配置本机 Antigravity Remote MCP 并连通性测试

# === 双模式通用运维 ===
python -u scripts/push_to_cloud.py            # 增量推送 02_cleaned/ 至云端（自动识别海外 Worker 或境内直连）
python -u scripts/local_fallback.py           # 补录云端反爬失败的 need_local 条目
python -u scripts/clean_deepseek.py --dry-run # DeepSeek 谷价备轨试算（硬锁定 deepseek-flash）
python -u scripts/clean_deepseek.py --push    # DeepSeek 谷价备轨执行并入库
python -u scripts/test_phase5.py              # 全链路告警演练与全仓库密钥安全审计
python -u scripts/zpd_mail.py check-gate --dry-run # 检查每日知识小飞轮 Session 联动门禁状态
```

---

## License

本项目采用标准 **[MIT License](./LICENSE)** 开源，允许免费个人与商业使用、修改、分发及私有部署，只需保留版权与许可声明即可。
