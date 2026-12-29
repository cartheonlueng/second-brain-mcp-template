# iOS 手机端一键收藏教程（系统自带「快捷指令」App）

iPhone / iPad **无需安装任何第三方 App**，直接使用系统自带的 **「快捷指令（Shortcuts）」** 即可在微信、Safari、B 站等任意 App 的系统分享菜单中 **1 秒把文章/视频链接送进知识库收件箱**。

> [!TIP]
> **防 400 黄金技巧**：在 iOS 快捷指令的「获取 URL 内容」动作里，请求体统一选择 **`JSON`（键值对字典）**。苹果快捷指令原生会自动转义文章标题里的双引号、换行和特殊字符，比纯文本/文件模式稳定得多，**几乎永远不会报 JSON 400**。

请根据你部署的版本，直接看对应的那一节即可：
* **[目标一：纯中国境内版 — 腾讯云 CNB 私有 Issue（主推 · 0 代理）](#目标一纯中国境内版--腾讯云-cnb-私有-issue主推--0-代理)**
* **[目标二：海外 Serverless 版 — Cloudflare Worker `/inbox`（需代理分流）](#目标二海外-serverless-版--cloudflare-worker-inbox需代理分流)**
* **[目标三：纯中国境内高阶可选 — 飞书多维表格 Webhook（0 代理，配置偏繁琐）](#目标三纯中国境内高阶可选--飞书多维表格-webhook)**

---

## 目标一：纯中国境内版 — 腾讯云 CNB 私有 Issue（主推 · 0 代理）

### 准备工作（1 分钟）
1. 登录 [cnb.cool](https://cnb.cool/) → 右上角头像 → **个人设置 → 访问令牌（Access Token）→ 新建令牌**。
2. 权限只需勾选你私有知识库仓库的 **Issue 读写权限**（最小权限，最安全），复制生成的 Token（只显示一次）。
3. 记下你的私有仓路径，例如 `your-group/second-brain-mcp`。

### 4 步创建 iOS 快捷指令
1. 打开 iOS 自带 **「快捷指令」** App → 点右上角 **`+`** 新建，将名称改为 **`存知识库`**。
2. 点底部 **`ⓘ`（信息）** → 开启 **「在共享表单中显示（Show in Share Sheet）」** → 点「完成」；顶部灰字处点「任何内容」，仅勾选 **URL** 和 **文本**。
3. 搜索并添加动作 **「获取 URL 内容（Get Contents of URL）」**，展开详情按如下填写：
   * **URL**：`https://api.cnb.cool/<你的仓库路径>/-/issues`（例如 `https://api.cnb.cool/your-group/second-brain-mcp/-/issues`）
   * **方法（Method）**：`POST`
   * **头部（Headers）**（点「添加新标头」加 3 行）：
     * `Authorization`：`Bearer <你的 CNB Token>`
     * `Content-Type`：`application/json`
     * `Accept`：`application/json`
   * **请求体（Request Body）**：选择 **`JSON`**，添加 2 个文本字段：
     * 键：`title` ｜ 类型：文本 ｜ 值：`inbox`
     * 键：`body` ｜ 类型：文本 ｜ 值：点键盘上方变量栏选择 **`快捷指令输入（Shortcut Input）`**
4. 搜索并添加动作 **「显示通知（Show Notification）」**：内容填 `✅ 已加入知识库收件箱（CNB）`，保存退出。

> *(可选去打扰：在 CNB 个人设置 → 通知设置中关闭 Issue 邮件提醒，即可彻底做到 0 邮件。)*

---

## 目标二：海外 Serverless 版 — Cloudflare Worker `/inbox`（需代理分流）

### 第一步：给 iOS 代理工具加 1 条分流规则（规则模式直通）
如果你平时在 iPhone 上开的是 **规则模式（Rule）**，直接发 `*.workers.dev` 可能会走直连失败。在你的代理客户端添加一条前置规则即可（无需切全局）：
* **Shadowrocket（小火箭）**：配置 → 编辑当前配置文件 → 规则 → 添加规则：类型选 `DOMAIN-SUFFIX`，域名填 `workers.dev`，策略选 `PROXY`。
* **Loon / Stash / Surge / Clash Mi**：在覆写或自定义规则中添加 `DOMAIN-SUFFIX,workers.dev,PROXY`（将 `PROXY` 换成你的代理策略组名）。
* **验收**：保持规则模式，Safari 打开 `https://second-brain-mcp.<your-subdomain>.workers.dev/health`，看到 `{"ok":true,...}` 即通过。

### 第二步：4 步创建 iOS 快捷指令
1. 打开 **「快捷指令」** App → 点 **`+`** 新建，命名为 **`存知识库`**。
2. 点底部 **`ⓘ`** → 开启 **「在共享表单中显示」**，接收类型选 **URL** 和 **文本**。
3. 添加动作 **「获取 URL 内容」**，展开详情按如下填写：
   * **URL**：`https://second-brain-mcp.<your-subdomain>.workers.dev/inbox`
   * **方法**：`POST`
   * **头部（Headers）**（3 行）：
     * `Authorization`：`Bearer <你本地 .env 里的 INGEST_TOKEN>`
     * `Content-Type`：`application/json`
     * `User-Agent`：`second-brain-ios/1.0`
   * **请求体（Request Body）**：选择 **`JSON`**，添加 1 个文本字段：
     * 键：`text` ｜ 类型：文本 ｜ 值：选择 **`快捷指令输入（Shortcut Input）`**
   *(Worker `/inbox` 原生支持从 `text` 字段的任意图文混排中自动提取 `https://...` 链接并剔除追踪参数。)*
4. 添加动作 **「显示通知」**：内容填 `✅ 已加入知识库收件箱`，保存即可。

---

## 目标三：纯中国境内高阶可选 — 飞书多维表格 Webhook

> [!WARNING]
> **先看劝退提示**：飞书多维表格方案不仅需要配置多维表格自动化 Webhook，**云端定时拉取还必须在飞书开放平台新建自建应用、申请 `bitable:app` 权限、发布版本并将应用机器人加为多维表格协作者**，且飞书免费版自动化流程上限仅 **200 次/月**。如果你不是重度飞书用户，**强烈建议直接用上方「目标一（CNB 私有 Issue）」**！

如果你确实已完成 [docs/mobile_cn_inbox.md](./mobile_cn_inbox.md) 中的飞书多维表格与自动化 Webhook 配置，iOS 端只需按「目标一」同样步骤，把「获取 URL 内容」改为：
* **URL**：飞书多维表格自动化生成的 Webhook 地址
* **方法**：`POST`
* **头部**：
  * `Content-Type`：`application/json`
  * `Authorization`：`Bearer <你的飞书 Webhook Bearer Token>`（若未开启校验则省略）
* **请求体**：选择 **`JSON`**，添加 1 个文本字段：
  * 键：`raw_text` ｜ 类型：文本 ｜ 值：选择 **`快捷指令输入（Shortcut Input）`**

---

## 日常怎么 1 秒触发？（微信 / Safari / B 站实操）

* **微信公众号文章**：
  1. 在微信打开文章 → 点右上角 **`...`** → 点底部第二排的 **「在默认浏览器中打开」** 或直接点 **「复制链接」**（微信新版自带的「其他应用打开」也可直接呼出系统分享面板）；
  2. 在系统分享面板往下滑，点 **`存知识库`** → 1 秒弹出顶部通知 `✅ 已加入知识库收件箱` 即完成！
  * *(懒人小技巧：如果觉得在微信点「用 Safari 打开再分享」多了一步，可以把快捷指令开头加一步「如果『快捷指令输入』没有值 → 获取剪贴板」，这样在微信点一下「复制链接」再从桌面/控制中心/轻点背面触发 `存知识库` 也能一键入库！)*
* **B 站视频**：直接点进你的 B 站公开专用收藏夹即可，连快捷指令都不用点。
