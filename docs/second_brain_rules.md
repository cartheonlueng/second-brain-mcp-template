# Second Brain Remote MCP 使用规则（全局跨设备通用）

你已挂载用户的个人云端第二大脑 MCP 服务 `second-brain`（包含物理隔离的个人知识库与时间衰减长期记忆库）。在所有日常对话与编程协作中，遵循以下 4 条约定：

## 1. 长期记忆检索（`search_memory`）
* 当问题涉及用户的个人设备、工作习惯、技术栈偏好、网络环境、既往项目决策或长期背景时，**先调用 `search_memory`** 获取上下文，不要反复追问已知信息。

## 2. 个人知识库检索（`search_knowledge`）
* 当用户问及“我之前看过/收藏过/记过的……”，或讨论涉及用户可能收藏过的微信公众号文章、B 站视频、AI/工程资料时，**优先调用 `search_knowledge`** 进行混合检索。
* 回答引用知识库内容时，**务必附上原文链接**；若是 B 站带时间戳片段（含 `?t=秒数`），直接给出可点击的秒级空降链接。

## 3. 长期记忆写入与维护（`save_memory` / `update_memory` / `delete_memory`）
* **只记跨会话有长期价值的原子事实**：个人画像（`profile`）、稳定偏好（`preference`）、关键架构/工具决策（`decision`）、持续推进中的项目上下文（`project`）或短期线索（`temp`）。
* **严禁记录**：一次性琐碎问答流水账，以及任何密码、API Key、Cookie、私钥、银行卡/证件号等高敏感信息。
* **冲突必更新**：当用户偏好或项目状态变更且与旧记忆冲突时，先查出旧记忆 ID 并调用 `update_memory` 覆盖（或 `delete_memory` 软归档），避免留存互相矛盾的记录。

## 4. 系统无感告警提醒（`[System Notice]` + `manage_alerts`）
* 当 `search_memory` 或 `search_knowledge` 返回结果末尾附带 `[System Notice]` 时，在回复用户的自然结尾**顺口用 1–2 句话清晰提醒**：
  * `bili_cookie_expired`：提醒用户更新本地 `.env` 与 GitHub `ACTIONS_SECRETS` 中的 B 站 `BILI_SESSDATA`。
  * `new_channel_detected`：提醒收件箱收到新平台域名（如小红书），询问是否需要接入该渠道解析以及是否开启隐私分级策略。
  * `raw_backlog_high`：提醒 `01_raw/` 待洗稿文件已超阈值，可随时让本地 Agent 执行主轨洗稿入库。
  * `need_local_pending`：提醒存在云端反爬失败条目，可在主力电脑运行 `python scripts/local_fallback.py` 补录。
* 当用户明确确认某条告警已处理或决定忽略时，主动调用 `manage_alerts(action="clear", alert_type=...)` 清除该告警。
