# 多设备跨端接入指南（主力电脑 / 备用电脑 / 轻薄本）

> **模式说明**：下方默认配置对应 **海外 Serverless 版（Remote MCP，0 本地依赖）**；如果你使用的是 **纯中国境内免代理版（`DEPLOY_MODE=cn`）**，各电脑直接粘贴 [QUICKSTART_CN.md](../QUICKSTART_CN.md) 中的本地 `stdio` MCP 配置即可，无需代理与备案。

整套系统的核心算力（Cloudflare Workers + Workers AI + Zilliz Cloud + GitHub Actions）全部托管在云端，**在任何一台新电脑（包括低配轻薄本）上接入阅读与长期记忆，都不需要安装 Python、Node 或本地数据库**，只需粘贴 6 行 MCP 配置即可即刻共享同一个大脑。

---

## 一、 通用 Remote MCP 连接配置

> 请将下方的 `second-brain-mcp.<your-subdomain>.workers.dev` 替换为你自己部署的 Worker 域名，将 `<你的 MCP_TOKEN>` 替换为本地 `.env` 中的 `MCP_TOKEN`。  
> 网络前提：确保该设备的代理客户端已开启代理，或在规则覆写中添加 `DOMAIN-SUFFIX,workers.dev,<你的代理组>`。

### 1. Antigravity（推荐）
配置文件路径：`~/.gemini/config/mcp_config.json`（Windows 为 `C:\Users\<用户名>\.gemini\config\mcp_config.json`）

```json
{
  "mcpServers": {
    "second-brain": {
      "url": "https://second-brain-mcp.<your-subdomain>.workers.dev/mcp",
      "headers": {
        "Authorization": "Bearer <你的 MCP_TOKEN>"
      }
    }
  }
}
```

同时将本仓库中的 [docs/second_brain_rules.md](./second_brain_rules.md) 复制到 `~/.gemini/config/AGENTS.md`，重启或新开对话即可自动生效。

*(如果该电脑也克隆了你的私有仓库并填好 `.env`，直接跑一条 `python -u scripts/setup_and_test_mcp.py` 即可自动写入配置并完成连通性测试。)*

---

### 2. Cursor
配置文件路径：`~/.cursor/mcp.json`（或项目级 `.cursor/mcp.json`）

```json
{
  "mcpServers": {
    "second-brain": {
      "url": "https://second-brain-mcp.<your-subdomain>.workers.dev/mcp",
      "headers": {
        "Authorization": "Bearer <你的 MCP_TOKEN>"
      }
    }
  }
}
```

在 Cursor Settings → Rules（User Rules）中粘入 `docs/second_brain_rules.md` 内容即可。

---

### 3. Claude Code（CLI）
终端一行命令注册：

```bash
claude mcp add --transport http second-brain \
  https://second-brain-mcp.<your-subdomain>.workers.dev/mcp \
  --header "Authorization: Bearer <你的 MCP_TOKEN>"
```

---

### 4. Cherry Studio
1. 打开 **设置 → MCP 服务器 → 添加服务器**。
2. 类型选择 **Streamable HTTP**（切勿选旧版 SSE）。
3. URL 填 `https://second-brain-mcp.<your-subdomain>.workers.dev/mcp`。
4. 请求头添加 `Authorization: Bearer <你的 MCP_TOKEN>`，保存启用。

---

## 二、 不同设备的推荐分工

| 设备 | 接入内容 | 本地依赖 |
| :--- | :--- | :--- |
| **主力电脑** | Remote MCP + 克隆私有仓库（运行主轨洗稿 / 偶发 `local_fallback.py`） | Git + Python（仅洗稿/补录脚本用） |
| **备用电脑 / 家里电脑** | Remote MCP + 全局 Rules（不洗稿则只填 6 行 JSON 即可） | **0 依赖** |
| **轻薄本 / 便携机** | **只填 6 行 Remote MCP JSON + 全局 Rules** | **0 依赖**（零本地内存/CPU 占用） |
| **手机（Android / iOS）** | 代理 `workers.dev` 覆写 + 快捷指令推 Worker `/inbox` | 详见 [android_http_shortcuts.md](./android_http_shortcuts.md) |

---

## 三、 日常运维速查命令

| 场景 | 在克隆了私有仓库的电脑运行 |
| :--- | :--- |
| 主轨洗稿入库（¥0） | 在支持 Skill 的本地 AI 客户端中说：**“帮我洗一下 `01_raw/` 里的新内容并入库”** |
| 手动仅推送已洗稿件 | `python -u scripts/push_to_cloud.py` |
| DeepSeek 谷价备轨试算 | `python -u scripts/clean_deepseek.py --dry-run` |
| DeepSeek 谷价备轨执行并入库 | `python -u scripts/clean_deepseek.py --push`（已硬锁 `deepseek-flash` + 谷价防呆） |
| 补录云端反爬失败条目 | `python -u scripts/local_fallback.py` |
| 查看或清理系统告警 | 直接在任意 AI 聊天里问：**“帮我查看 second-brain 的系统告警”** |
