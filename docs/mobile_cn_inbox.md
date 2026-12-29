# 纯中国境内版：手机端免代理收件箱配置指南（Android + 飞书多维表格说明）

纯中国境内版（`DEPLOY_MODE=cn`）完全不需要梯子或域名备案。支持两条境内直连收件箱通道：
* **通道一（主推，最省心）**：**腾讯云 CNB 私有仓库 Issue OpenAPI** —— 复用已有的 CNB 账号、支持细粒度单仓 Token、无 200 次/月上限。
* **通道二（高阶可选）**：**飞书多维表格（Webhook 写 + 自建应用 OpenAPI 读）** —— 可在飞书 App 里看可视化表格，但配置繁琐且免费版限 200 次/月。

> iPhone / iPad 用户请直接看 👉 **[docs/mobile_ios_shortcuts.md](./mobile_ios_shortcuts.md)**（无需第三方 App，系统自带「快捷指令」1 分钟搞定）。

---

## 通道一（主推）：Android `HTTP Request Shortcuts` → CNB 私有 Issue（0 代理）

### 第一步：生成 CNB 单仓访问令牌
1. 登录 [cnb.cool](https://cnb.cool/) → **个人设置 → 访问令牌（Access Token）→ 添加访问令牌**。
2. 仅勾选你私有知识库仓库的 **Issue 读写权限**，复制保存 Token。
3. *(推荐)* 在 CNB 个人设置中关闭 Issue 邮件通知，做到 0 封邮件打扰。

### 第二步：在 `HTTP Request Shortcuts` 新建全局变量 `shared_url`
打开 **HTTP Request Shortcuts（作者 Waboodoo）** → 右上角 `⋮` → **变量（Variables）** → 新建 `shared_url`：
* 类型：**文本输入（Text Input）**
* ✅ 勾选 **允许从共享对话框接收值（Allow Receiving Value from Share Dialog）** → 选 **文本（Text）**
* ✅ **务必勾选 `JSON 编码（JSON Encode）`**（**关键！** 勾选后 App 会自动转义微信分享文本里的引号和换行，彻底杜绝 400 报错，无需写任何 JS 代码！）
* 保存。

### 第三步：用 cURL 一键导入并绑定变量
1. 主界面点 **`+` → `Import from cURL`**，粘贴（替换 `<你的仓库路径>` 和 `<你的 CNB Token>`）：

```bash
curl -X POST "https://api.cnb.cool/<你的仓库路径>/-/issues" \
  -H "Authorization: Bearer <你的 CNB Token>" \
  -H "Content-Type: application/json" \
  -H "Accept: application/json" \
  -d '{"title":"inbox","body":"REPLACE_ME"}'
```

2. 编辑刚导入的快捷指令：
   * 名称改为 `存知识库`
   * **请求正文（Request Body）**：把 `REPLACE_ME` 删掉（保留两侧双引号），点旁边 **`{ }` 按钮** 插入紫色全局变量 `{shared_url}`，最终形如 `{"title":"inbox","body":"{shared_url}"}`
   * **响应处理（Response Handling）** → Display Type 选 **Toast**，Success Message 填 `✅ 已加入知识库收件箱`
   * 保存。

日常使用：微信打开公众号文章 → 右上角 `...` → **用其他应用打开 / 分享** → 选 `HTTP Request Shortcuts` → `存知识库`，1 秒直通国内 CNB，**无需开代理**。

---

## 通道二（高阶可选）：飞书多维表格（Webhook 写 + OpenAPI 读）

> [!WARNING]
> **先看劝退提醒（非常重要）**：
> 1. **配置链路长**：飞书自动化 Webhook 只能「写入」，不能「读取和改状态」；因此除了建多维表格和配 Webhook，你还必须去**飞书开放平台**创建自建应用、申请 `bitable:app` 权限、发布应用版本、并把应用机器人拉进该多维表格授予「可编辑」协作者权限，步骤比 CNB 多出 3 倍以上。
> 2. **免费版次数天花板**：飞书免费版多维表格自动化（含 Webhook 触发）每月上限仅 **200 次运行**，超额会暂停至次月 1 日。
>
> **结论**：除非你本来就是重度飞书用户、非常在意在飞书里看可视化收件箱表格，否则**强烈建议直接用上方通道一（CNB 私有 Issue）**。

如果你确认要启用飞书多维表格通道，按以下 4 步配置：

### 1. 建表与自动化 Webhook（供手机端写入）
1. 在飞书新建一个多维表格，数据表至少包含两列（文本类型即可）：
   * `raw_text`（存放手机推送过来的标题与链接）
   * `status`（存放抓取状态，默认留空或填 `pending`，脚本抓完后自动回写 `done` / `need_local` / `queued_bili`）
2. 从浏览器打开该多维表格，从地址栏记下两个 ID：
   * `https://xxx.feishu.cn/base/<FEISHU_BITABLE_APP_TOKEN>?table=<FEISHU_BITABLE_TABLE_ID>`
3. 点多维表格的 **自动化 → 创建自动化流程**：
   * 触发器：**接收到 Webhook 时**（建议开启 **Bearer Token 校验**，复制 Webhook URL 与 Token）
   * 发送一次测试 JSON `{"raw_text": "https://mp.weixin.qq.com/s/test"}` 让飞书识别出字段 `raw_text`
   * 执行操作：**新增记录** → `raw_text` 列绑定 Webhook 传入的 `raw_text`，`status` 列填 `pending` → 启用流程。

### 2. 配置手机端（Android / iOS）
* **Android（HTTP Request Shortcuts）**：同样确保全局变量 `shared_url` **已勾选 `JSON 编码`**，点 **`+` → `Import from cURL`** 导入后将 `REPLACE_ME` 替换为紫色 `{shared_url}`：

```bash
curl -X POST "<你的飞书多维表格 Webhook URL>" \
  -H "Authorization: Bearer <你的飞书 Webhook Token>" \
  -H "Content-Type: application/json" \
  -d '{"raw_text":"REPLACE_ME"}'
```

* **iOS**：见 [docs/mobile_ios_shortcuts.md](./mobile_ios_shortcuts.md) 中的「目标三」。

### 3. 建飞书自建应用（供 CNB 每日采集脚本读取并标 `done`）
1. 登录 [open.feishu.cn](https://open.feishu.cn/)（个人可免费建 1 人组织），创建一个**企业自建应用**。
2. 在 **凭证与基础信息** 复制 `App ID` 和 `App Secret`。
3. 在 **权限管理** 开通 `bitable:app`（查看、评论、编辑和管理多维表格），开启应用能力中的「机器人」，然后点击 **版本管理与发布** 发布一个正式版本。
4. 回到你的飞书多维表格 → 右上角 **`...` → 添加文档应用**（或在「分享」里添加该应用机器人）并授予 **可编辑** 权限。

### 4. 写入凭证
将以下 4 项填入本地 `.env` 与 CNB 私有密钥仓库的 `second-brain-env.yml`，`scripts/collect_inbox_cn.py` 会自动同时消费飞书多维表格记录：

```env
FEISHU_APP_ID=cli_xxxxxxxxxxxx
FEISHU_APP_SECRET=xxxxxxxxxxxxxxxx
FEISHU_BITABLE_APP_TOKEN=bascnxxxxxxxxxxxx
FEISHU_BITABLE_TABLE_ID=tblxxxxxxxxxxxx
```
