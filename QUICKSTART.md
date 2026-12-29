# 快速部署手册（QUICKSTART）

本手册提供两条上车路线，按你的实际需求选择即可：
* **路线 A（10 分钟极简版）**：只配「跨设备 AI 长期记忆（Remote MCP）」——只需 **2 个免费账号**（Zilliz + Cloudflare）。
* **路线 B（30 分钟完整版）**：在路线 A 基础上，补齐「微信公众号 + B 站自动收集 + 无字幕免费 ASR + 双轨洗稿」全闭环。

---

## 🤖 偷懒绝招：AI 伴随式零基础部署（强烈推荐）

如果你正在使用 **Antigravity / Cursor / Claude Code**，把模板建好私有仓并克隆到本地后，**直接把下面这段提示词发给你的 AI**，让它一步步带着你配完并自动跑通测试：

```text
请先阅读本仓库的 README.md、QUICKSTART.md 和 .env.example。
我刚通过模板创建了这个私有仓库，准备部署我自己的 second-brain-mcp。
请分步引导我完成部署：
1. 每次只让我做 1 个需要我手动点网页或填凭证的动作，其余命令（生成 Token、初始化 Zilliz、配置 Wrangler、跑烟雾测试与安全审计）由你直接执行；
2. 绝不把我的 .env 或任何真实密钥写入除 .env 之外的跟踪文件；
3. 先问我要走「路线 A（仅跨设备 AI 长期记忆）」还是「路线 B（完整知识库 + 长期记忆）」。
```

---

## 第 0 步：创建你的私有仓库

1. 在本模板仓库页面右上角点击 **`Use this template` → `Create a new repository`**。
2. 仓库名建议填 `second-brain-mcp`，**可见性务必选择 `Private（私有）`**。
3. 克隆到本地：

```bash
git clone https://github.com/<你的用户名>/second-brain-mcp.git
cd second-brain-mcp
```

4. 安装 Python 依赖（Python 3.10+）与 Node 依赖（Node 18+）：

```bash
pip install -r scripts/requirements.txt
cd worker && npm install && cd ..
```

---

## 路线 A：10 分钟跑通「跨设备 AI 长期记忆」（必填基础）

### 1. 注册 2 个免费账号并拿凭证

1. **Zilliz Cloud 国际版 Free**（推荐选 `gcp-us-west1` 或海外免费区域，与 Cloudflare 同城低延迟）：
   * 前往 [cloud.zilliz.com](https://cloud.zilliz.com/) 创建 1 个 **Free Serverless** 集群。
   * 复制集群的 **Public Endpoint**（`https://in03-xxxx.serverless....cloud.zilliz.com`）与 **API Key / Token**。
2. **Cloudflare 账号**：
   * 前往 [dash.cloudflare.com](https://dash.cloudflare.com/) 注册免费账号即可（无需绑卡也能用免费 Workers + Workers AI + KV）。

### 2. 生成本地 `.env` 与强随机密钥

```bash
cp .env.example .env
```

打开 `.env`（已被 `.gitignore` 严格忽略，不会提交到 Git），先填入刚才拿到的 `ZILLIZ_ENDPOINT` 和 `ZILLIZ_TOKEN`，然后运行自动生成强随机通信密钥：

```bash
python -u scripts/ensure_tokens.py
```

脚本会自动为你写入 `MCP_TOKEN` 和 `INGEST_TOKEN`。

### 3. 初始化云端物理双表

```bash
python -u scripts/init_zilliz.py
```

成功后会在你的 Zilliz 集群中建好两张物理隔离的 Collection：`personal_knowledge`（Dense + 中文 `jieba` BM25）和 `ai_memory`（Dense + 时间衰减字段）。

### 4. 部署 Cloudflare Worker（Remote MCP 网关）

进入 `worker/` 目录，登录 Cloudflare、创建 KV 命名空间并上传 4 个密钥：

```bash
cd worker
npx wrangler login
npx wrangler kv namespace create STATE_KV
```

把终端返回的 KV `id` 填入 `worker/wrangler.toml` 中的 `YOUR_KV_NAMESPACE_ID`，然后把 `.env` 中的 4 个值依次写入 Worker Secret（按提示粘贴即可）：

```bash
npx wrangler secret put ZILLIZ_ENDPOINT
npx wrangler secret put ZILLIZ_TOKEN
npx wrangler secret put MCP_TOKEN
npx wrangler secret put INGEST_TOKEN
npx wrangler deploy
```

部署完成后，终端会输出你的专属域名，例如 `https://second-brain-mcp.<your-subdomain>.workers.dev`。  
把它写回本地 `.env` 的 `WORKER_BASE_URL=` 字段。

### 5. 接入 AI 客户端并验收

```bash
cd ..
python -u scripts/test_phase1.py
python -u scripts/setup_and_test_mcp.py
```

看到 `ALL PHASE 1 END-TO-END TESTS PASSED!` 且 `setup_and_test_mcp.py` 6 步全绿，说明你的云端大脑已经上线！  
其它电脑或客户端（Cursor / Claude Code / Cherry Studio）的 6 行接入配置详见 [docs/multi_device_setup.md](./docs/multi_device_setup.md)。

> 如果你只需要「跨设备 AI 长期记忆」，到这里就可以直接开用了！

---

## 路线 B：再花 20 分钟补齐「公众号 + B 站个人知识库」全闭环

### 1. 准备 B 站与免费 ASR 凭证（写入 `.env`）

* **B 站公开专用收藏夹（`BILI_FAV_FID`）**：在 B 站新建一个**公开**收藏夹（例如叫 `AI 知识库`），打开该收藏夹页面，从浏览器地址栏复制 `fid=xxxxxxxxxx` 里的纯数字填入 `.env`。
* **B 站字幕 Cookie（`BILI_SESSDATA`）**：在浏览器登录 B 站 → 按 `F12` → `Application` → `Cookies` → `https://www.bilibili.com` → 复制 `SESSDATA` 的值填入 `.env`（用于读取官方/AI 字幕；过期时 AI 会自动提醒你更新）。
* **硅基流动免费 ASR（`SILICONFLOW_API_KEY`，可选但强烈推荐）**：注册 [cloud.siliconflow.cn](https://cloud.siliconflow.cn/) 创建免费 API Key 填入 `.env`。用于自动给 ≤60 分钟的无字幕 B 站视频做免费语音转写（音频只在系统临时目录存在，转完即删）。
* **DeepSeek 谷价备轨（`DEEPSEEK_API_KEY`，可选）**：如偶尔希望全自动 API 洗稿兜底再填；平时用本地 AI Agent 主轨洗稿完全 ¥0。

### 2. 配置 GitHub Actions 每日自动收割（已内置调度，填完凭证即生效）

> **⚠️ 重要说明**：本模板已自带每日自动采集调度（`.github/workflows/daily-collect.yml`，默认每日北京时间 `03:15`，受 GitHub Actions 免费队列影响可能会延后几小时触发）。**在你填写下方凭证之前，每日定时任务会自动静默跳过（不会报错也不会抓数据）；填好凭证后才会真正开始每日收割。**

> **🚨 真实踩坑提醒（强烈建议按独立单键填写，不要打包进单个 Secret）**：  
> GitHub 的 Repository Secret 采用**「只写不可读」**机制——点开已有 Secret 编辑时输入框永远是**全空**的。如果把多个密钥打包塞进单个 `ACTIONS_SECRETS`，日后单独更新 B 站 `BILI_SESSDATA` 或补填硅基流动 Key 时，很容易只粘贴新增的那一行并点保存，导致把原先配好的 `WORKER_BASE_URL` / `INGEST_TOKEN` 整段覆盖清空！因此**强烈推荐采用下方的「独立单键 Secret」方案**。

打开你的**私有** GitHub 仓库 → **Settings → Secrets and variables → Actions → New repository secret**：

#### 推荐做法：逐项创建独立 Secret（一劳永逸，永不误覆盖）

依次新建以下独立 Secret（**Name 严格按表填写，Value 只填 `.env` 等号后面的纯 ASCII 值，不带键名、引号或中文提示字**）：

| Secret Name | 是否必填 | 说明 |
| :--- | :--- | :--- |
| `WORKER_BASE_URL` | **必填** | 例如 `https://second-brain-mcp.<your-subdomain>.workers.dev` |
| `INGEST_TOKEN` | **必填** | 本地 `.env` 中生成的 `sbm_ing_...` |
| `BILI_FAV_FID` | 抓 B 站必填 | B 站公开收藏夹纯数字 ID |
| `BILI_SESSDATA` | 抓 B 站字幕必填 | B 站登录 Cookie（日后过期只需单独更新这一项） |
| `SILICONFLOW_API_KEY` | 可选（推荐） | 硅基流动免费 ASR Key（无字幕 B 站视频转文字） |
| `DEEPSEEK_API_KEY` | 可选 | DeepSeek 谷价备轨洗稿 Key |

<details>
<summary>备选做法（不推荐）：全部打包进单个 <code>ACTIONS_SECRETS</code></summary>

如果确实只想维护一个 Secret，可新建名为 `ACTIONS_SECRETS` 的项并贴入完整多行（⚠️ 日后任何一次修改都**必须把全部行重新完整粘贴**，切勿只贴改动的那一行）：

```env
WORKER_BASE_URL=https://second-brain-mcp.<your-subdomain>.workers.dev
INGEST_TOKEN=<你的 INGEST_TOKEN>
BILI_FAV_FID=<你的 B 站收藏夹数字 ID>
BILI_SESSDATA=<你的 B 站 SESSDATA>
SILICONFLOW_API_KEY=<你的硅基流动 Key，可选>
DEEPSEEK_API_KEY=<你的 DeepSeek Key，可选>
```

</details>

配置完成后，进入仓库的 **Actions → Daily Knowledge Collector → Run workflow** 手动触发一次（手动触发会严格校验凭证完整性），验证绿色通过即可。  
如需调整定时时间，修改 `.github/workflows/daily-collect.yml` 中的 `cron`（注意 GitHub Actions 使用 **UTC** 时区，北京时间需减 8 小时）。

### 3. 配置手机端 1 秒收件箱

* **Android**：按 [docs/android_http_shortcuts.md](./docs/android_http_shortcuts.md) 配置代理 `workers.dev` 规则覆写 + `HTTP Request Shortcuts` 纯文本快捷指令。
* **iOS**：按同一文档末尾的「iOS 快捷指令」4 步配置，同样 1 分钟搞定。

### 4. 日常洗稿入库 & 安全自检

* **主轨洗稿（¥0）**：在支持 Skill 的本地 AI 客户端（如 Antigravity）中打开本仓库，直接说 **“帮我洗一下 `01_raw/` 里的新内容并入库”**，或配合本地定时任务自动拉取洗稿。
* **备轨洗稿（~¥2/月）**：长期积压时可运行 `python -u scripts/clean_deepseek.py --dry-run` 试算费用，确认后 `--push` 执行（已硬锁 `deepseek-flash` + 北京时间谷价时段防呆）。
* **反爬本地补录**：若 AI 提醒 `need_local_pending`，在家用宽带运行 `python -u scripts/local_fallback.py`。
* **最终安全体检**：

```bash
python -u scripts/test_phase2.py
python -u scripts/test_phase5.py
```

确认输出 `0 secret leaks, 0 audio binaries, .env untracked`，即可安心长期使用。
