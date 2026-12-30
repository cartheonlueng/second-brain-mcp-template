---
name: grade-zpd-mail
description: >-
  当用户说“查一下每日知识邮件回信”、“我回复邮件了”、“批改我的 Daily-ZPD 邮件回答”、“检查 ZPD 回信”时触发。
  按需拉取 Gmail 中用户对每日认知盲区文章（Daily-ZPD）的未处理回信，对照原文章与 3 道原题批改纠偏、更新 second-brain 掌握度记忆，并在原邮件线程回发移动端 HTML 点评卡片。
---

# 每日知识（Daily-ZPD）邮件回信按需批改流程

仅在用户主动吩咐时执行（避免后台定时轮询频繁弹窗打扰）。

## 执行步骤

1. **拉取近 14 天 Daily-ZPD 邮件并筛选未处理回信**
   * 执行 `gmail readonly search "subject:(Daily-ZPD) newer_than:14d" --max 30 --json` 获取邮件列表；
   * 将返回的原始 JSON 数组写入 `state/zpd_mail/tmp/search.json`（UTF-8）；
   * 执行 `python -u scripts/zpd_mail.py find-pending --search-json state/zpd_mail/tmp/search.json` 筛选已登记线程中未处理的非机器人回信。
   * 若 `pending_count` 为 `0`，直接告知用户“目前没有新的未处理 Daily-ZPD 邮件回信”并结束。

2. **逐条校验白名单、剥离引用并对照原题批改**
   对 `pending` 中的每条回信（`message_id`、`thread_id`、`date`、`title`、`article_md`）：
   * 执行 `gmail readonly get <message_id>` 获取回信原文并写入 `state/zpd_mail/tmp/raw_<message_id>.txt`；
   * 执行 `python -u scripts/zpd_mail.py parse-reply --input state/zpd_mail/tmp/raw_<message_id>.txt`（自动读取 `.env` 中的 `ZPD_ALLOW_SENDER` 白名单校验发件人并剥离历史引用；退出码 `2` 或正文为空则跳过）；
   * 读取 `article_md` 原文与 3 道原题，同时调用 `second-brain` 的 `search_memory`（`scope="project:daily-zpd"`）读取历史学习记录；
   * 逐题细致批改：肯定亮点、精准纠偏、给出总结，并调用 `second-brain` 的 `update_memory` 将本轮「掌握反馈」追加到 `scope="project:daily-zpd"` 对应日期记录中。

3. **渲染移动端精美 HTML 点评卡片并同线程回邮**
   * 将批改点评 Markdown 写入 `state/zpd_mail/tmp/reply_<message_id>.md`；
   * 执行 `python -u scripts/zpd_mail.py render-reply --input state/zpd_mail/tmp/reply_<message_id>.md --date <date> --title "<title>"` 生成 HTML；
   * 执行 `gmail mutate reply --message <message_id> --html --body-file "<html_path>"` 在同一邮件线程回发点评卡片；
   * 执行 `python -u scripts/zpd_mail.py mark-processed --thread-id <thread_id> --user-msg-id <message_id> --bot-reply-id <返回的ID>` 标记已处理防重。

4. **在当前对话汇报结果**
   * 汇总本次批改的日期主题、点评要点、`second-brain` 掌握度更新与邮件回发状态。
