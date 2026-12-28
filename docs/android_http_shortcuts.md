# 手机端一键收集配置指南（Android & iOS → Worker `/inbox` 主通道）

采用 **代理规则覆写 + Cloudflare Worker `/inbox`** 作为主通道：强随机 `INGEST_TOKEN` 鉴权、**0 封 GitHub 邮件**、支持 `text/plain` 纯文本直推永不报 JSON 400。

> 请将下文中的 `second-brain-mcp.<your-subdomain>.workers.dev` 替换为你自己部署的 Worker 域名，`<你的INGEST_TOKEN>` 替换为本地 `.env` 中的 `INGEST_TOKEN`。

---

## Android 端：代理规则覆写 + HTTP Request Shortcuts

### 第一步：代理客户端添加 `workers.dev` 覆写规则（规则模式直通）

以 FlClash / Clash Meta 系客户端为例：

1. 在底部 **代理（Proxies）** 确认顶部主策略组的准确名称（如 `节点选择` / `🚀 节点选择`）。
2. 进入 **配置（Profiles）** → 订阅右侧 `⋮` → **覆写（Overwrite）→ 规则（Rules）**：
   * 模式选 **附加 / 添加（Add）**（切勿选替换）
   * 添加前置规则：
     * `DOMAIN-SUFFIX` / `workers.dev` / `<你的主代理组>`
     * *(可选)* `DOMAIN-SUFFIX` / `zilliz.com` / `<你的主代理组>`
3. 保持 **规则（Rule）模式** 重启开关，手机浏览器打开 `https://second-brain-mcp.<your-subdomain>.workers.dev/health`，返回 `{"ok":true,...}` 即生效。

### 第二步：配置全局变量 `shared_url`

打开 **HTTP Request Shortcuts（作者 Waboodoo）** → 右上角 `⋮` → **变量（Variables）** → 新建 `shared_url`：
* 类型：**文本输入（Text Input）**
* ✅ 勾选 **允许从共享对话框接收值（Allow Receiving Value from Share Dialog）** → 选 **文本（Text）**
* ❌ **取消勾选 `JSON 编码`**（纯文本模式不需要转义斜杠）
* 保存。

### 第三步：用 cURL 一键导入快捷指令并绑定变量

1. 主界面点 **`+` → `Import from cURL`**，粘贴（替换为你自己的域名和 Token）：

```bash
curl -X POST "https://second-brain-mcp.<your-subdomain>.workers.dev/inbox" \
  -H "Authorization: Bearer <你的INGEST_TOKEN>" \
  -H "Content-Type: text/plain; charset=utf-8" \
  -H "User-Agent: second-brain-android/1.0" \
  -d "REPLACE_ME"
```

2. 编辑该快捷指令：
   * 名称改为 `存知识库`
   * **请求正文（Request Body）**：删掉 `REPLACE_ME`，点旁边 **`{ }` 按钮** 选中紫色全局变量 `{shared_url}`
   * **响应处理（Response Handling）** → Display Type 选 **Toast**，Success Message 填 `✅ 已加入知识库收件箱`
   * 保存。

日常使用：微信打开公众号文章 → 右上角 `...` → **用其他应用打开 / 分享** → 选择 `HTTP Request Shortcuts` → 点 `存知识库` 即可。

---

## iOS 端：系统自带「快捷指令（Shortcuts）」

1. 新建快捷指令，命名为 `存知识库`，点底部信息 `ⓘ` 开启 **在共享表单中显示（Show in Share Sheet）**，接收类型勾选 **URL** 和 **文本**。
2. 添加动作 **获取 URL 内容（Get Contents of URL）**：
   * URL：`https://second-brain-mcp.<your-subdomain>.workers.dev/inbox`
   * 方法：`POST`
   * 头部（Headers）：
     * `Authorization`: `Bearer <你的INGEST_TOKEN>`
     * `Content-Type`: `text/plain; charset=utf-8`
     * `User-Agent`: `second-brain-ios/1.0`
   * 请求体类型选择 **文件（File）**，传入变量选择 **快捷指令输入（Shortcut Input）**。
3. 添加动作 **显示通知（Show Notification）**：内容填 `✅ 已加入知识库收件箱`。
4. 确保代理规则中 `DOMAIN-SUFFIX,workers.dev` 走代理，即可在微信/Safari 分享菜单一键直推。

---

> **安全防呆**：Worker `/inbox` 已自动拦截自身域名提交，避免剪贴板误带 `curl` 密钥入队。  
> **备用通道说明**：GitHub Issues 收件箱通道默认关闭且仅限仓库所有者本人账号（在 Actions 手动触发时可按需勾选 `enable_gh_issues_fallback`）。
