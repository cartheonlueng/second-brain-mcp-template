---
name: clean-knowledge
description: >-
  当用户说“洗稿”、“清理 01_raw”、“把新收的文章/B站视频入库”、“同步知识库”时触发。
  执行第二大脑主轨（¥0 API 费用）流水线：拉取仓库最新原文、按 state/prompts/ 规范分批洗稿至 02_cleaned/、增量推送到云端 Zilliz 知识库并提交推送 Git。
---

# 个人知识库主轨洗稿与入库流程（Antigravity Primary Track）

## 执行步骤

1. **同步仓库最新原文**
   * 在项目根目录执行 `git pull --rebase origin main`，确保拿到 GitHub Actions 凌晨抓回的最新 `01_raw/` 与 `state/manifest.json`。

2. **列出待洗稿队列（控制单批规模防上下文膨胀）**
   * 读取 `state/manifest.json`，筛选所有 `status == "raw"` 的条目。
   * 若队列超过 **10 篇**，本轮先处理最早的 **5–10 篇**，处理完后再询问用户是否继续下一批。

3. **按统一规范逐篇洗稿到 `02_cleaned/`**
   * 微信公众号文章严格遵循 `state/prompts/clean_wechat.md`，输出至 `02_cleaned/wechat/<与原文件同名>.md`。
   * B 站视频严格遵循 `state/prompts/clean_bilibili.md`，输出至 `02_cleaned/bilibili/<原文件名去掉.raw>.md`。
   * 务必在顶部 YAML 填入 `tags`、`cleaned_by: "antigravity"` 和 `cleaned_at`（当前 Unix 秒级时间戳），并保证 B 站有字幕视频的每个 `###` 小节带有准确 `[MM:SS]` 起始时间戳。

4. **增量推送云端向量库并更新状态**
   * 运行 `python -u scripts/push_to_cloud.py`：
     * 自动解析 `02_cleaned/` 的摘要卡（`summary`）与正文小节（`detail`），为 B 站带 `[MM:SS]` 的小节拼装 `?t=秒数` 精确跳转链接。
     * 按 `content_hash` 仅推送新增或修改的切片到 Cloudflare Worker `/ingest`（Workers AI `bge-m3` 向量化 → Zilliz Cloud 混合检索表）。
     * 自动更新 `state/manifest.json`（标记为 `indexed`）并刷新/清除 `raw_backlog_high` 告警。

5. **提交并推送仓库**
   * 检查 `git status`，仅暂存 `02_cleaned/` 与 `state/manifest.json`（绝不提交 `.env` 或临时音视频文件），提交并 `git push origin main`。
   * 向用户简要汇报本轮入库篇数、切片总数及剩余待洗稿数量。
