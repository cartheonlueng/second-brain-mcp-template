# second-brain-mcp 仓库开发与运维约定

1. **严禁密钥与二进制入库**：绝不向 Git 提交 `.env`、真实 Token/API Key/Cookie，或任何临时下载的音视频文件（`.m4a/.mp3/.wav/.mp4`）。
2. **主轨洗稿流程**：当用户要求清洗 `01_raw/` 新文章/B 站字幕并入库时，遵循 `.agents/skills/clean-knowledge/SKILL.md` 及 `state/prompts/` 规范，控制单批 5–10 篇，洗完写入 `02_cleaned/` 后运行 `python -u scripts/push_to_cloud.py`。
3. **备轨洗稿限制**：`scripts/clean_deepseek.py` 已硬锁定为仅使用 `deepseek-flash` 模型且默认启用北京时间谷价防呆，切勿擅自切往更高价模型。
4. **安全通道策略**：手机收集主通道为 Cloudflare Worker `/inbox`（配合 FlClash `DOMAIN-SUFFIX,workers.dev` 覆写），GitHub Issues 仅作为默认关闭且限仓库所有者本人的备用通道。
