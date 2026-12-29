# second-brain-mcp-template

> **¥0/月** 个人云端知识库（微信公众号 + B 站视频）与跨设备 Remote MCP 长期记忆系统模板。  
> 资产私有可控（Git Markdown） · 检索跨端直连（Cloudflare Workers + Zilliz Cloud） · 内置借鉴 [`dsh-fish-memory`](https://github.com/Yuuyuko-uu/dsh-fish-memory) 的分类半衰期时间衰减与召回强化重排模型。

> [!IMPORTANT]
> **使用前必读**：
> 1. 点击页面右上角 **`Use this template` → `Create a new repository`** 时，**请务必将你的新仓库设为 `Private（私有）`**！切勿把个人收藏笔记或 `.env` 凭证提交到公开仓库；也不要多人共用同一个 `MCP_TOKEN` / 向量库，每人独立部署一套同样是 **¥0/月**。
> 2. **已内置每日定时采集调度，但需先填写凭证才会实际运行**：仓库自带 `.github/workflows/daily-collect.yml`（默认每日北京时间 `03:15` 定时执行）。在你于仓库 **Settings → Secrets** 中填好凭证之前，定时任务会自动静默跳过（不报红叉、不发报错邮件）；**强烈推荐逐项创建独立 Secret**（避免打包进单个 Secret 导致日后更新单个 Key 时误覆盖全部旧值），详见 [QUICKSTART.md](./QUICKSTART.md)。

---

## 核心架构：四层异步漏斗

```mermaid
flowchart TD
    subgraph S1["1. 端侧极简采集"]
        W["微信公众号 (手机快捷指令直推 /inbox)"]
        B["B 站视频 (丢进公开专用收藏夹)"]
    end

    subgraph S2["2. 云端异步收割"]
        INBOX["Cloudflare Worker /inbox (KV 队列)"]
        GHA["GitHub Actions (每日定时收割)"]
        ASR["硅基流动免费 SenseVoiceSmall (无字幕视频临时转写即删)"]
    end

    subgraph S3["3. 私有真相源与双轨洗稿"]
        RAW["私有 Git 仓库 01_raw/"]
        CLEAN["私有 Git 仓库 02_cleaned/"]
        T1["主轨 ¥0: 本地 AI Agent 洗稿"]
        T2["备轨 ~¥2/月: DeepSeek Flash 谷价兜底"]
        PUSH["content_hash 增量切片推送"]
    end

    subgraph S4["4. 跨端 Remote MCP 大脑"]
        MCP["Cloudflare Worker Remote MCP + bge-m3 向量化"]
        DB1["Zilliz Cloud: personal_knowledge (Dense + BM25 + RRF)"]
        DB2["Zilliz Cloud: ai_memory (半衰期衰减 + 召回强化)"]
        CLIENTS["多台电脑 / 多 AI 客户端 (Antigravity / Cursor / Claude Code / Cherry Studio)"]
    end

    W --> INBOX --> GHA
    B --> GHA
    GHA -. 无字幕且 <=60分钟 .-> ASR --> RAW
    GHA --> RAW
    RAW --> T1 --> CLEAN
    RAW -. 积压兜底 .-> T2 --> CLEAN
    CLEAN --> PUSH --> MCP
    MCP --> DB1
    MCP --> DB2
    CLIENTS <--> MCP
```

### 核心特性

* **真相源与索引解耦**：私有 Git 仓库里的纯文本 Markdown（`01_raw/` → `02_cleaned/`）是唯一真相源，向量库随时可删可重建。
* **知识库与长期记忆物理双表隔离**：
  * `personal_knowledge`：Dense 语义 + 中文 `jieba` BM25 全文 + RRF 融合 + 单文档最多 2 条跨源多样性限流 + B 站 `[MM:SS]` 自动转 `?t=秒数` 秒级空降链接。
  * `ai_memory`：分类半衰期时间衰减（`profile/preference` 衰减极慢、`temp` 短期淡出）+ 召回异步强化 + 相似度 `> 0.90` 防重。
* **零音频进 Git**：无字幕 B 站视频（≤60 分钟）仅在系统临时目录拉取最低码率 `.m4a` 纯音频，经硅基流动免费 `SenseVoiceSmall` 转写后立即销毁。
* **无感被动运维（Passive Ops）**：`bili_cookie_expired` / `new_channel_detected` / `raw_backlog_high` / `need_local_pending` 四类告警统一存于 KV，通过 MCP `[System Notice]` 由日常对话中的 AI 顺口提醒并一键清除。

---

## 免费技术栈账单（全永久免费额度）

| 层次 | 组件 | 免费额度 |
| :--- | :--- | :--- |
| 云端网关 & Remote MCP | Cloudflare Workers + KV | 100,000 次请求/天 |
| 多语言向量化 | Cloudflare Workers AI（`@cf/baai/bge-m3`） | 10,000 Neurons/天（约 930 万 tokens） |
| 云端向量库 | Zilliz Cloud 国际版 Free | 5GB 存储 + 250 万 vCU/月 |
| 私有原文仓 & 定时收割 | GitHub Private Repo + Actions | 2,000 分钟/月 |
| 无字幕视频语音转写 | 硅基流动 `FunAudioLLM/SenseVoiceSmall` | 免费开放（单文件 < 50MB / < 1h） |
| 结构化洗稿 | 主轨：本地 AI Agent；备轨：DeepSeek Flash 谷价 | 主轨 ¥0；备轨约 ¥2/月 |

---

## 快速上手（两条路线按需上车）

详细步骤与 **AI 伴随式部署 Prompt** 请直接阅读 👉 **[QUICKSTART.md](./QUICKSTART.md)**：

* **路线 A（10 分钟极简版）**：只部署 Cloudflare Worker + Zilliz Cloud Free，立刻获得跨电脑、跨客户端的带时间衰减 **Remote MCP 长期记忆**。
* **路线 B（30 分钟完整版）**：再补上 GitHub Actions + B 站收藏夹 + 硅基流动免费 ASR + 手机快捷指令，跑通「公众号 + B 站自动收集 → 洗稿 → 检索」全闭环。

---

## 文档索引

* [QUICKSTART.md](./QUICKSTART.md)：15–30 分钟保姆级部署手册（含 AI 伴随式零基础引导 Prompt）
* [docs/android_http_shortcuts.md](./docs/android_http_shortcuts.md)：Android / iOS 手机端一键收藏配置指南
* [docs/multi_device_setup.md](./docs/multi_device_setup.md)：多设备接入指南（Antigravity / Cursor / Claude Code / Cherry Studio）
* [docs/second_brain_rules.md](./docs/second_brain_rules.md)：全局 AI Rules 规则模板
* [.agents/skills/clean-knowledge/SKILL.md](./.agents/skills/clean-knowledge/SKILL.md)：本地 AI Agent 主轨洗稿 Skill

---

## 常用运维命令

```bash
# 1. 自动生成强随机 MCP_TOKEN 与 INGEST_TOKEN 到 .env
python -u scripts/ensure_tokens.py

# 2. 初始化 Zilliz Cloud 物理隔离双表（personal_knowledge + ai_memory）
python -u scripts/init_zilliz.py

# 3. 配置本机 Antigravity MCP + 全局 Rules 并运行实时连通性测试
python -u scripts/setup_and_test_mcp.py

# 4. 增量推送 02_cleaned/ 至云端 Zilliz（按 content_hash 幂等跳过未改动切片）
python -u scripts/push_to_cloud.py

# 5. 补录云端反爬失败的 need_local 条目（在本地宽带运行）
python -u scripts/local_fallback.py

# 6. DeepSeek 谷价备轨试算 / 执行（已硬锁定 deepseek-flash）
python -u scripts/clean_deepseek.py --dry-run
python -u scripts/clean_deepseek.py --push

# 7. 全链路告警演练与全仓库密钥安全审计
python -u scripts/test_phase5.py
```

---

## License

本项目采用 **[MIT + No Capture License (MITNC-1.1)](./LICENSE)**（`SPDX-License-Identifier: LicenseRef-MITNC-1.1`）。

* 对所有个人开发者、普通团队与商业项目：享有与标准 MIT 一致的宽松授权（免费个人/商业使用、修改、分发与私有部署）。
* 依据第 2 条约定，本协议明确保留文本与数据挖掘（TDM）权利，并排除触发不对称研究限制或排他性 VIP 门禁的特定 AI 模型训练主体（Excluded Parties）；该协议属于 **Source-Available** 协议而非 OSI 认证开源协议，详情请阅读 [LICENSE](./LICENSE) 全文。
