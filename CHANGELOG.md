# Changelog

All notable changes to `second-brain-mcp-template` are documented in this file.

## [v1.2.0] - 2026-12-30

### Added
- **每日认知盲区小飞轮（Daily-ZPD + 邮件双向问答闭环）**：
  - 新增 [scripts/render_zpd_email.py](./scripts/render_zpd_email.py)：全内联 CSS 移动端杂志风 HTML 邮件渲染器（深色头图、难度校准卡、章节分隔、暖黄反问卡、文献卡、`Q1/Q2/Q3` 独立答题卡）。
  - 新增 [scripts/zpd_mail.py](./scripts/zpd_mail.py)：零凭证本地邮件桥接与状态机，支持防自发自收死循环（`bot_sent_message_ids`）、发件人白名单防提示词注入、邮件历史引用自动剥离，以及三层 **Session 状态联动停轮门禁（`check-gate`）**。
  - 新增 [docs/daily_zpd_flywheel.md](./docs/daily_zpd_flywheel.md)：完整的「云端底座 + 本地 ¥0 算力飞轮」五段式时间轴、分时段巡检策略（12:30–14:00 每半小时 + 14:00–18:00 每小时至 18:00 截止）与定时任务模板。
- 在 `.env.example` 补充可选 `ZPD_ALLOW_SENDER`、`ZPD_SESSION_ID`，在 `.gitignore` 隔离 `state/zpd_mail/`。

## [v1.1.0] - 2026-12-30

### Added
- **🇨🇳 纯中国境内免代理版（`DEPLOY_MODE=cn`）**：Zilliz Cloud 中国版 Free（含第 3 张表 `system_alerts`）+ 硅基流动免费 `BAAI/bge-m3` / `SenseVoiceSmall` + 腾讯云 CNB（`.cnb.yml` + `.cnb/web_trigger.yml`）+ 本地轻量 stdio MCP（`mcp_local/server.py`）+ 一键向导（`setup_cn.py` / `setup_cn.bat`）。
- 补全 iOS 快捷指令与 Android 境内/海外收件箱完整手册。

### Fixed
- 修复未配置 Secrets 时定时任务触发 `Post Set up Python` 缓存目录缺失报错。
- 修复独立 Secret 与打包 `ACTIONS_SECRETS` 优先级倒挂、占位符误判、推送并发冲突及 UTC 跨日日期偏差；GitHub Actions 升级至原生 Node 24 版本（`checkout@v6` / `setup-python@v6` / `cache@v5`）。
- 修复 CNB `.cnb.yml` 缺少 `git`、未配密钥空跑、推仓 Token 鉴权及缺少 `.cnb/web_trigger.yml` 按钮配置。
- Cloudflare Worker `scheduled()` 保活成功后自动清除历史 `zilliz_keepalive_failed` 告警。

## [v1.0.0] - 2026-12-28

### Added
- 初始脱敏公开模板发布（海外 Serverless 版）：Cloudflare Workers Remote MCP + Workers AI `bge-m3` + Zilliz Cloud 国际版物理双表隔离（Dense + 中文 `jieba` BM25 + RRF + 单文档多样性限流 & `dsh-fish-memory` 半衰期衰减记忆）+ GitHub Actions 每日收割 + 免费 ASR + 双轨洗稿 + 无感 `[System Notice]` 系统告警。
