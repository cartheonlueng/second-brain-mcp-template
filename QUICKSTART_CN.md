# 纯中国境内免代理部署手册（QUICKSTART_CN）

> **¥0/月 · 零梯子 · 零 ICP 备案 · 私有 Git 掌握全部原文资产**  
> 本路线专为**不想折腾科学上网、没有备案域名、但仍希望拥有「私有知识库 + 跨设备 AI 长期记忆」**的国内用户设计。

核心 3 件套（全中国大陆节点直连、永久免费额度）：
1. **Zilliz Cloud 中国版 Free**（`cloud.zilliz.com.cn`，阿里云/腾讯云节点）：存 `personal_knowledge`、`ai_memory` 与第 3 张表 `system_alerts`（替代 Cloudflare KV）。
2. **硅基流动国内站**（`cloud.siliconflow.cn`）：一 Key 两用——免费 `BAAI/bge-m3`（1024 维向量化）+ 免费 `FunAudioLLM/SenseVoiceSmall`（≤60 分钟无字幕 B 站视频 ASR）。
3. **腾讯云 CNB**（`cnb.cool`，可选但推荐）：100 GiB 免费私有 Git 仓 + 160 核时/月定时构建（原生 `Asia/Shanghai` 时区），兼任手机端收件箱。

---

## 🤖 偷懒绝招：AI 伴随式部署（强烈推荐）

如果你正在使用 **Antigravity / Cursor / Claude Code / Trae**，克隆仓库到本地后，直接把下面这段话发给 AI，让它一步步带着你配完：

```text
请先阅读本仓库的 README.md、QUICKSTART_CN.md 和 .env.example。
我要部署「纯中国境内免代理版（DEPLOY_MODE=cn）」，全程不碰 Cloudflare 和 GitHub Actions。
请分步引导我完成部署：
1. 每次只让我做 1 个需要我手动点网页或粘贴 Key 的动作，其余脚本（init_zilliz.py --with-alerts、setup_cn.py、test_cn.py）由你直接执行；
2. 绝不把 .env 或任何真实密钥写入除 .env 之外的跟踪文件；
3. 先帮我确认只配「阶段 1（2 个账号，10 分钟跑通 AI 长期记忆与知识库检索）」还是配全「阶段 2（含 CNB 每日定时采集与手机快捷指令）」。
```

---

## 阶段 1：10 分钟极简起步（仅需 2 个免费账号）

只需 **Zilliz Cloud 中国版** + **硅基流动**，即可立刻拥有带 `dsh-fish-memory` 半衰期衰减的跨设备 AI 长期记忆与中文混合检索知识库。

### 1. 注册 2 个国内免费账号拿凭证
1. **Zilliz Cloud 中国版**（[cloud.zilliz.com.cn](https://cloud.zilliz.com.cn/)）：
   * 注册并创建 1 个 **Free Serverless** 集群（选阿里云杭州/北京或腾讯云北京/上海节点）。
   * 复制集群的 **Public Endpoint**（`https://in03-xxxx...cloud.zilliz.com.cn`）与 **API Key / Token**。
2. **硅基流动国内站**（[cloud.siliconflow.cn](https://cloud.siliconflow.cn/)）：
   * 注册并在 **API 密钥** 页面新建 1 个免费 Key（`BAAI/bge-m3` 与 `SenseVoiceSmall` 均在免费档）。

### 2. 下载本仓库并安装依赖
在 CNB（推荐，国内免代理直连）或 GitHub 上使用本模板创建你自己的**私有仓库**并克隆到本地，然后安装 Python 依赖（支持清华/腾讯云国内镜像源）：

```bash
pip install -r scripts/requirements.txt -i https://mirrors.cloud.tencent.com/pypi/simple
```

### 3. 一键运行初始化向导
Windows 用户可直接双击根目录的 **`setup_cn.bat`**，或在任意系统终端运行：

```bash
python -u scripts/setup_cn.py
```

向导会自动帮你做完 5 件事：
1. 按提示粘贴刚才的 2 组 Key（后面的 B 站与 CNB 可先直接回车跳过），生成本地 `.env`（`DEPLOY_MODE=cn`）。
2. 实测硅基流动免费 `BAAI/bge-m3`（1024 维）连通性。
3. 自动在 Zilliz 中国版建好 3 张表（`personal_knowledge`、`ai_memory`、`system_alerts`）。
4. 自动写入本机 Antigravity 的本地 stdio MCP 配置与全局 AI Rules，并打印可直接复制给 Cursor / Cherry Studio / Claude Code 的 JSON 配置。
5. 跑通 `mcp_local/server.py` 实时 stdio 握手验收。

> **换另一台电脑怎么接入？**  
> 在新电脑克隆你的私有仓、复制 `.env`（只放本地不进 Git），再跑一次 `python -u scripts/setup_cn.py --non-interactive` 或粘贴下方 MCP 配置即可实时共享同一颗云端大脑：

```json
{
  "mcpServers": {
    "second-brain": {
      "command": "python",
      "args": ["-u", "<你的本地仓库绝对路径>/mcp_local/server.py"]
    }
  }
}
```
*(如本机装了 `uv`，也可用 `"command": "uv"`, `"args": ["run", "--with", "httpx", "python", "-u", "<绝对路径>/mcp_local/server.py"]` 省去手动装依赖。)*

---

## 阶段 2：再花 10 分钟补齐「公众号 + B 站每日自动收集」

### 1. 用腾讯云 CNB（`cnb.cool`）托管私有仓并开启每日定时采集
1. 注册并登录 [cnb.cool](https://cnb.cool/)，在你的组织下新建一个**私有仓库**（如 `your-group/second-brain-mcp`），把本地仓库推送上去。
2. 在同一个组织下再建一个**私有密钥仓库**（如 `your-group/secrets`），新建文件 `second-brain-env.yml` 填入你的凭证：

```yaml
DEPLOY_MODE: cn
ZILLIZ_ENDPOINT: https://in03-xxxxxxxxxxxx.serverless.ali-cn-hangzhou.cloud.zilliz.com.cn
ZILLIZ_TOKEN: 你的_zilliz_token
SILICONFLOW_API_KEY: 你的硅基流动_key
BILI_FAV_FID: 你的B站公开收藏夹数字ID
BILI_SESSDATA: 你的B站_SESSDATA_cookie
```

3. 打开本仓库根目录的 `.cnb.yml`，取消 `imports:` 两行注释并改成你自己的私有密钥仓库路径，提交推送到 `main`。
   * `.cnb.yml` 默认每天北京时间 **03:15**（CNB 原生 `Asia/Shanghai` 时区）自动执行：
     * 自动 Ping Zilliz 中国版防止 Free 集群休眠；
     * 消费手机端发来的待抓链接（CNB 私有 Issue 主通道 / 可选飞书多维表格）；
     * 抓取 B 站公开收藏夹字幕（≤60 分钟无字幕自动走硅基流动免费 ASR，转完即删音频）；
     * 自动提交推送 `01_raw/` 到私有仓。

### 2. 配置手机端 1 秒一键收藏（0 代理直连）
* **iPhone / iPad（iOS）**：无需安装第三方 App，详见 👉 **[docs/mobile_ios_shortcuts.md](./docs/mobile_ios_shortcuts.md)**（看「目标一：腾讯云 CNB 私有 Issue」）。
* **Android**：使用 `HTTP Request Shortcuts`，详见 👉 **[docs/mobile_cn_inbox.md](./docs/mobile_cn_inbox.md)**（主推 CNB 私有 Issue；文末亦提供飞书多维表格进阶可选配置及劝退说明）。

### 3. 日常洗稿入库 & 验证
1. 在本地电脑打开仓库，让你的 AI 执行主轨洗稿（¥0，遵循 `.agents/skills/clean-knowledge/SKILL.md`）写入 `02_cleaned/`。
2. 运行增量推送（`DEPLOY_MODE=cn` 下自动直连硅基流动 `bge-m3` + Zilliz 中国版，按 `content_hash` 幂等跳过未改动切片）：

```bash
python -u scripts/push_to_cloud.py
```

3. 运行境内版测试套件验证环境：

```bash
python -u scripts/test_cn.py --live
```
