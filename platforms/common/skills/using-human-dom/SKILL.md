---
name: using-human-dom
description: Use when you need DOM-level precision (exact text/aria/placeholder matching → screen coordinates) while operating the host's real Chrome with human identity and zero automation traces. human_dom adds a read-only DOM locator alongside human_browser; all actions remain OS-level (tap/type_text/press_key). When the DOM locator misses (canvas, custom widgets, dynamic overlays) it falls back to vision_locate (OCR).
---

# Using human_dom

`human_dom` is a **DOM-perception companion** to `human_browser`: it extends the same zero-trace, real-profile, OS-level operating model with a **read-only DOM locator** sourced from a Chrome extension content script.

The extension **only reads** — it never clicks, never mutates the DOM, never injects synthetic events.  All input is still genuine OS-level: `tap`, `type_text`, `press_key`.  The result is DOM-accuracy coordinates delivered as screen points in the same space as `take_screenshot` and `tap`.

## 三选一路由（routing）

| 场景 | 用哪个 |
|---|---|
| 真实账号/身份 + 需要 DOM 精确定位（文字/aria/placeholder 匹配） | **human_dom**（本 skill） |
| 真实账号/身份，DOM 拿不到（canvas、自定义控件、动态悬浮层）或 human_dom_locate 返回 `suggest:"vision_locate"` | **vision_locate**（OCR 兜底），操作仍用 OS 级 tap/type_text |
| 自动化测试 / 抓取 / 隔离 profile / 无需真实身份 | **agent_browser**（Playwright，有 automation traces，独立 profile） |

**核心判断**：需要真实身份 → 选 human_dom 或 vision_locate 而非 agent_browser。需要 DOM 精度 → human_dom 优先；DOM 不可达 → OCR 兜底。

### human_browser 上元素定位的优先级顺序

在 human_browser 打开页面后，定位元素按以下优先级尝试：

1. **human_dom**（首选）：DOM 语义匹配，精确、0 token、抗动态遮罩，命中率高。
2. **vision_locate**（OCR 兜底）：DOM 拿不到时（canvas/shadow DOM/动态悬浮层），OCR 识别屏幕文字返回坐标；操作仍用 OS 级 tap/type_text。
3. **截图 + VLM 眼估**（最后手段）：take_screenshot 后让模型目测坐标，仅当 OCR 也失败时才用。

| 方法 | 精度 | token 消耗 | 适用场景 |
|---|---|---|---|
| human_dom | DOM 像素精确 | 0 | 有文字/aria/placeholder 的标准元素 |
| vision_locate (OCR) | ~1px | 极少 | canvas、自定义控件、动态覆盖层 |
| 截图 + VLM | ~5–20px | 高（图片 token） | OCR 也失败的极端情况 |

### 实战分工：表单字段用 human_dom，自定义按钮常需 vision 兜底

real-machine（小红书 / 公众号发布）经验，钉成规范：

- **标准表单字段**（标题 `<input>`、`<textarea>`、`[contenteditable]` 正文）→ **human_dom**（`human_dom_fill` / `human_dom_locate`），DOM 精确、0 token。
- **页面自定义按钮 / 控件**（底部固定栏的「发布」「暂存离开」、开关、话题下拉项、上传封面按钮等，多为 `div[role=button]`）→ 文字常**不进 human_dom 文本索引**（`human_dom_locate` 返回 `suggest:"vision_locate"`），改用 **`vision_locate` / `vision_tap`** 兜底，实测精准命中。
- 经验法则：**输入走 human_dom；点按钮先 human_dom，拿不到立刻转 vision**——不要在一个拿不到的按钮上反复 `human_dom_locate`。

### human_dom 的两层启用模型（先搞清楚再排错）

human_dom 能用 = **两层都满足**，排错时先分清缺哪一层：

| 层 | 是什么 | 缺了会怎样 | 怎么补 |
|---|---|---|---|
| ① host 级 provisioning | 标记文件 `~/.fleet/human-dom-ready` 存在（server **启动时静态判定**，决定 human_dom 工具**注册不注册**） | `list_capabilities` 里 human_dom = `unavailable`，**根本没有 human_dom_* 工具** | 建 marker：`run_shell` 建 `~/.fleet/human-dom-ready`（见 per-profile 节末尾）或跑安装脚本自动写。**写完 marker 必须重连 / 重启 server** 才注册（框架不动态增删工具）。这是 host 级一次性 provisioning、非操作员运行期步骤 |
| ② profile 级 扩展 | human_dom 扩展**已加载进你当前浏览的那个 Chrome profile**（扩展是 per-profile 副本，每份烤入了该 profile 的桥端口 + profile_id） | 工具在，但 `human_dom_locate` 对该 profile 的页面拿不到元素，或路由到别的 profile | **`human_browser_open(profile=X)` 一步自动装**（auto-bake 副本 + server 侧 CDP `Extensions.loadUnpacked` 装进该 profile + 关 LNA 检查直连桥）——操作员零手动，见下节 |

先 `list_capabilities`：
- **human_dom = unavailable**（无 marker）：缺第①层。补 marker + 重连 server 即注册（mac 跑 `install-human-dom-extension.sh` / win 跑 `install-human-dom-extension.ps1`，脚本会自动写 marker；或手动建 marker，见下）。补好前先用 `vision_locate` 顶着。
- **human_dom = enabled 但 locate 拿不到 / 路由错**：缺第②层——你浏览的 profile 还没经 `human_browser_open(profile=X)` 装扩展（或没导航到目标页）。`human_dom_status()` 可一眼看出每个 profile 装没装（installed）/ 连没连（connected）；重开 `human_browser_open(profile=X)` 即幂等自动装+连。

## 为一个【新 profile】启用 human_dom（per-profile 启用）

**关键事实：human_dom 扩展是 per-Chrome-profile 副本，桥按 profile 路由。** 真账号 operator 常固定一个**专用持久 profile**（`human_browser_open(profile="~/.fleet/<account-id>")`，见 using-human-browser）；这个新建 profile **默认没装 human_dom 扩展**——即使 host 级 marker 在、human_dom 工具可用，对它的页面也定位不到。

> ★ **三处同一 profile 串铁律（最重要）：** `human_browser_open(profile=X)`、装扩展时传的 `PROFILE`、`human_dom_locate/tap/fill(profile=X)` —— 这**三处必须用同一个 profile 串**。桥**按 profile 路由**（不再全局猜 active tab）：调用方必须传「操作哪个 profile」，桥才把请求路由到该 profile 那张 tab。**不传 `profile` = 操作默认日常 Chrome**（`profile_id="default"`）；操作专用 profile 必须**显式传**，否则路由到 default 上找不到 / 找错。
>
> 每个 profile 各自装一份扩展副本（副本里烤入了该 profile 的桥端口 + profile_id）。多 profile 各传各的 `profile`，桥按 profile 隔离，**不会串线**（不再依赖「最小化别的窗口」那类规避 active-tab 串扰的 hack）。

> ⚠️ **`--load-extension` 命令行加载在 Chrome 137+ 已被 Google 禁用**（防恶意软件；实测旧逃生开关 `--disable-features=DisableLoadExtensionCommandLineSwitch` 也失效）。**v0.8.6 起改由 server 侧 CDP `Extensions.loadUnpacked` 确定性装**（真机端到端验证过）——操作员**不再需要**开 chrome://extensions 手动 Load-unpacked，`human_browser_open(profile=..)` 一步自动装好（见下节）。

### 起 profile 即自动装（v0.8.6+ 确定性 CDP 安装，操作员零手动）

**为专用 profile 装 human_dom：一步到位，server 侧自动完成，操作员什么都不用做。** 全程认准同一个 PROFILE 串（= 后面 `human_dom_locate(profile=...)` 要传的那个）：

```
human_browser_open(url="<目标页>", profile="~/.fleet/<account-id>")
```

server 起这个专用 profile 时自动：

1. **auto-bake** 该 profile 的扩展副本（算 profile_id + 读本 server 桥端口 → `~/.fleet/human-dom-ext/<profile_id>/`，烤入端口 + profile_id）；
2. 起 Chrome：加临时 debug 端口 + `--disable-features=…,LocalNetworkAccessChecks`（关本地网络访问检查）+ 首启抑制 flag；
3. 经 **CDP `Extensions.loadUnpacked`** 把副本装进该 profile —— **零 GUI / 零视觉 / 零 DPI**（Chrome 137+ 禁了 `--load-extension`，这是官方替代）；
4. 导航到目标 url —— content script 在【新导航】时注入、**直连本机桥、无「本地网络访问」弹窗**、即 connected。

返回里 **`human_dom.ok=true`（含 `id`/`navigated`）即已装好**。之后直接 `human_dom_locate/tap/fill(profile="<同一个 PROFILE 串>")`；可先 `human_dom_status()` 确认该 profile `installed:true / connected:true`。

> ★ **这些老步骤 v0.8.6 起已被 server 接管、操作员一律别做了**：开 `chrome://extensions`、点「开发者模式」、Load-unpacked 选目录、点「本地网络访问-允许」、F5 重载。`human_browser_open(profile=..)` 一步全包。若 `human_dom.ok=false`，多半是缺 host 级 marker（见文末）；仍打开了目标页，可截图 + tap 兜底、并重试 `human_browser_open`。

**注意事项：**
- **只读扩展、网页探测不到**：不注入 CDP/webdriver；临时 debug 端口仅 127.0.0.1、网页带 Origin 被 Chrome 403 够不着；关 LNA 检查是 feature flag 非自动化标志（`navigator.webdriver` 仍 false）——stealth/moat 不破。
- **多 profile 各传各的 profile**：每个 profile 首次 `human_browser_open(profile=X)` 各自装一份副本；`human_dom_locate(profile=X)/(profile=Y)` 各传各的，桥按 profile 路由互不串线。
- **仍需 host 级 marker（一次性、非操作员步骤）**：`list_capabilities` 显 human_dom unavailable（缺第①层 marker）→ 补 `~/.fleet/human-dom-ready` marker 并重启 server，工具才注册（见下）。
- **默认日常 profile**：`human_browser_open` 不传 profile = 默认日常 Chrome（profile_id=default），`human_dom_*` 也不传 profile。

**手动补 host 级 marker（脚本之外的兜底）：** 一般跑安装脚本会自动写 marker；若要手动建 —— win-device 的 `run_shell` **跑 PowerShell**（不是 cmd）——
```
run_shell:  New-Item -ItemType Directory -Force -Path "$env:USERPROFILE\.fleet" | Out-Null; New-Item -ItemType File -Force -Path "$env:USERPROFILE\.fleet\human-dom-ready" | Out-Null
```
mac 则 `run_shell: mkdir -p ~/.fleet && touch ~/.fleet/human-dom-ready`。建好后**重启对应 server** → human_dom 工具注册。

## 工作流

### 1. 打开页面（必须等 load，再调 locate）

```
human_browser_open(url, profile="<PROFILE>")
```

等待页面完成加载后再调 `human_dom_locate`。**不要在 `human_browser_open` 返回后立即 locate**：content script 的注入有时序，页面还在加载时 locate 会报"桥无该 profile 的 tab"，短等后错误自愈——但若 locate 马上失败，等几秒重试即可。**`human_browser_open` 与后续 `human_dom_*` 传同一个 `profile` 串**（不传=默认日常 Chrome）。

### 2. 定位元素

```
human_dom_locate(query, profile="<PROFILE>")
```

- `profile`：**操作哪个 profile 就传哪个**（与 `human_browser_open(profile=...)` / 装扩展时的 PROFILE 同一串）；桥按 profile 路由到该 profile 的 tab。**不传 = 默认日常 Chrome**（profile_id="default"）。三处同串是铁律（见 per-profile 节）。
- `query`：自由文本，按以下顺序匹配：可见文字、`aria-label`、`placeholder`、`title`、`name` 属性。
- `css`（独立参数，如 `human_dom_locate("正文", css="[contenteditable]")`）：精确 CSS selector，绕过文字匹配。**富文本 / contenteditable 编辑器**（小红书正文、各类所见即所得编辑器）的 placeholder 常是 CSS 伪元素、按文字 locate 不到 → 直接用 `css="[contenteditable]"` 之类定位；再不行落 `vision_locate`。
- 返回候选列表，每项含 `{text, role, center:[x,y], box:[left,top,width,height], visible, clickable}`（`center` / `box` 都是列表，无 `score` 字段）。
- **坐标空间**：屏幕逻辑点（与 `take_screenshot` 像素空间一致），可直接传给 `tap`。

### 3. 操作

> **动手前先查前台（查→不对才拉）**：`human_dom_tap`/`human_dom_fill` 底层是**绝对屏幕坐标的 OS 级 tap + 全选粘贴**，打在**当时的前台窗口**——前台不是目标浏览器就会误点、或把内容全选粘贴进别的应用（数据错发，比抢焦点更糟）。按【组】非逐帧：一组无中断连续动作组首查一次；任何等待/加载/跳页/重试后必重查（用户可能在你等的那几秒切走应用）：
> - `human_dom_focused(profile="<PROFILE>")` → `focused=true` 直接操作；
> - `focused=false` → `human_browser_open(profile="<PROFILE>", activate=True)` 拉回 → 复查 → 操作；
> - `focused=None` / 工具不存在 / 调用报错（旧 server 未升级）→ 回落 `take_screenshot` 目测前台，别卡住别重试。
> `human_dom_focused` 省略 profile 时与 locate/tap/fill 走同一 `resolve_profile_id`（继承活跃 operator）。

```
human_dom_tap(query, nth=0, css="", profile="<PROFILE>")   # 定位 + OS 级点击，一步完成
human_dom_fill(query, text, css="", profile="<PROFILE>")   # 定位 + 聚焦 + 覆盖式填充
```

`tap` / `fill` 的 `profile` 同 `locate`：操作哪个 profile 就传哪个，不传=默认日常 Chrome。

`human_dom_fill` 是**覆盖式**填充，内部：定位 → `tap` 聚焦 → 全选（mac `Cmd+A` / win `Ctrl+A`）→ 剪贴板粘贴（**支持中文**，全选+粘贴的逻辑已内置在 fill 里，覆盖原有内容）。

### 4. OCR 兜底

若 `human_dom_locate` 返回 `suggest: "vision_locate"`（元素在 canvas、shadow DOM 深层、动态遮罩等位置），改用：

```
vision_locate(query)           # OCR 返回屏幕坐标候选
tap(x, y)                      # OS 级点击
```

### 5. 查每个 profile 的安装/连接状态

```
human_dom_status()
```

返回 `{installed, connected, profiles:[{profile_id, installed, bridge_port, connected}, ...], hint}`。`installed` = **纯盘扫描**：该 profile 已装入（`~/.fleet/human-dom-ext/<id>/loaded.json` 标记，装成功即写；**不按桥端口过滤**，换 server/端口后不丢）；`connected` = 该 profile 的 content script 当前连在【本 server 的桥】。`hint` 讲清语义。排错先看这里：**installed=true / connected=false ≠ 未安装**——多半是没开页/没导航到目标页，重开 `human_browser_open(profile=..)`（幂等自动重装+重连）或导航到目标页即可，**别重复装**。

## 边界与注意事项

- **只读扩展**：content script 仅遍历 DOM 拿坐标，不点击、不修改 DOM、不注入合成事件。动作全部由 OS 级工具完成（`tap` / `type_text` / `press_key`）。
- **扩展是 per-profile 副本，由 `human_browser_open(profile=X)` 自动装**（两层启用模型见上文）：起专用 profile 时 server 自动 auto-bake 副本到 `~/.fleet/human-dom-ext/<id>/` + 经 CDP `Extensions.loadUnpacked` 装进该 profile + 关 LNA 检查直连桥；操作员零手动（`--load-extension` 在 Chrome 137+ 已禁用，CDP 是替代）。DEV 手动烤仍可 `prepare_extension(out_dir, bridge_port, profile_id)`。`human_dom_status()` 查每个 profile 装没装（installed，纯盘扫描）/ 连没连（connected）。
- **桥端口在 server 启动时确定并持久化**（写 `~/.fleet/dom-bridge-<mcp_port>.port`，扩展副本烤的就是这个值）：默认回退 `mcp_port+13`（win :8766→桥 8779、mac :8767→桥 8780），可用 `--dom-bridge-port` 覆盖。content script 通过 WebSocket 连本机 device server 的独立 loopback 桥，只绑 `127.0.0.1`、不走网络。**一台机多 server 端口隔离**（如 win-device :8766→桥 8779、openclaw :8767→桥 8780 互不撞）。
- **真实身份**：human_dom 使用的是主机的日常 Chrome profile（真实 cookies / 登录态 / 扩展），操作即等同于本人操作——只在授权场景下使用。
- **无障碍树不含页面内容**：与 human_browser 一致，UIA/AX tree 只能看到 Chrome 的浏览器 chrome（地址栏、标签），不含页面元素。`find_elements` / `tap_element` 在此无效——页面内容靠 human_dom 或 vision_locate。
- **mac + win 双端已接入**（pc-device）。两端 `human_browser_open(profile=X)` 都一步自动装（server 侧 CDP loadUnpacked，见 per-profile 节）。
- **win 坐标缩放**：win server v0.8.6 起进程设为 per-monitor DPI aware（take_screenshot 与 tap/get_screen_size 统一到物理像素、坐标自洽）；100% 缩放真机验过准，缩放机器坐标一致性建议再验一次——遇偏移落 `vision_locate` 兜底。mac（Retina）公式已真机标定 `top_chrome_px = outerH − innerH`、不乘 dpr。

## 与 human_browser 的对比

| | human_browser | human_dom |
|---|---|---|
| 定位方式 | screenshot + 目测坐标 | DOM 文字/aria/placeholder 精确匹配 |
| 输入方式 | OS 级（tap/type_text） | OS 级（tap/type_text）|
| automation traces | 零 | 零（扩展只读，不注入 CDP/webdriver） |
| profile | 真实 | 真实 |
| 适用 | 截图里看得清的元素 | 需要语义匹配 / 坐标精度要求高 |
| DOM 不可达时 | 手动截图猜坐标 | 自动 suggest vision_locate (OCR) |


### `fill` 的能力边界（重要）

`fill` 依赖"按文案/角色定位到可编辑元素"。**CodeMirror / 无 placeholder 的编辑器定位不到**：

```
human_dom_fill(query="输入正文") → {"ok":false,"reason":"target_not_found"}          # 找不到
human_dom_fill(...)             → {"ok":false,"reason":"target_not_editable"}       # 找到但不可编辑
```

两种都改用：`scroll_into_view(selector)` → `tap(value.screen.center)` →
`clipboard_set_html` → `press_key ctrl+v` → `human_dom_read(selector, "text")` 回读长度验证。

## 新工具（2026-11-28，按真机缺口补的）

| 工具 | 用途 |
|---|---|
| `human_dom_scroll_into_view(selector\|query)` | 把元素滚进视口；**滚完返回新的屏幕坐标**（别用滚动前的 rect 去点） |
| `human_dom_read_images(selector, region?)` | 读区域内真图（img + CSS 背景图），带 `box`/`natural`/`src` —— 「封面设没设」靠它判，不靠文本 |
| `human_dom_read(mode="html"\|"attrs", index=N)` | 按选择器取 innerHTML / 多属性；`index` 用于"选择器先命中装饰元素"的场景 |

**判据纪律**（两条真机教训）：

1. **文本常驻 DOM ≠ 状态未变**：公众号「拖拽或选择封面」一直存在，哪怕封面已设成图 ⇒ 用图片判据；
2. **`read(mode="html")` 此前是静默降级**（扩展没有 html 模式，掉进 text 分支）——现在未知 mode 直接报
   `bad_request`，不再返回"看起来像结果"的东西。

### 判定"扩展是不是落后"的正确顺序（真机 2026-11-28）

| 信号 | 含义 | 使用边界 |
|---|---|---|
| `human_dom_status.ext_ok == false` | **版本落后**的通用判据（扩展上报 < 服务端 `EXT_VERSION`） | 每次都该看它 |
| `{reason:"ext_outdated"}` | **只在这个 op 是"新版本才有的"时**触发 | 老版本已实现该 op ⇒ 调用照常成功，**不会**报 ext_outdated —— 别把"没报"当成"版本没问题" |

**生效顺序（缺一步都白做）**：`重烤副本` → `chrome://extensions` 点 ↻ → **目标页 F5** → 再验证。
原因：content script 的生命周期跟着**页面**走，扩展重载不会让已打开的页面重建脚本连接
（和服务重启后需要 F5 是同一个根因）。

## 改了 content.js 之后：必须**重烤 + 重载**（否则工具会超时）

真机事故（2026-11-28）：服务端已有 95 个工具，但 Chrome 里跑的还是旧 `content.js` 副本
⇒ 新 op（scroll/read_images）发出去没人处理 ⇒ `TimeoutError`，**看起来像"桥挂了"**。

正确姿势：

```text
1) 重烤该 profile 的扩展副本（服务端代码更新后必须做；模板 hash 变了）
   prepare_extension("~/.fleet/human-dom-ext/<profile_id>", <bridge_port>, "<profile_id>")
   （重烤会保留 loaded.json，不会把 installed 翻成 false）
2) 在 chrome://extensions 里点该扩展的**刷新**（unpacked 会从磁盘重读，扩展 ID 不变；
   **不需要**重新 load unpacked）
3) 验证：curl 工具应正常返回；`human_dom_status` 的 `ext_version` 应等于 `EXT_VERSION`
```

**判据纪律**：`tools/list` 里有这个工具，**不等于**客户端实现了它。服务端现在会：
- 扩展在 auth/心跳里上报 `ext_version`；
- `human_dom_status` 每 profile 回报 `ext_version` / `ext_ok`；
- 新 op 超时且版本不足 ⇒ `{reason:"ext_outdated", required_ext_version, ext_version, hint}`。

## 任何 OS 输入之前：先确认前台是 Chrome（真机 2026-11-28）

`human_dom_focused` 只回答"**Chrome 内部**当前标签有没有焦点"，**管不了"别的程序盖在最上面"**。
真机事故：文件对话框留下的「文件资源管理器」盖在 Chrome 上，于是 `tap(地址栏)+Ctrl+A+type_text+Enter`
全进了资源管理器（屏幕弹「Windows 找不到 'https://…'」），页面当然没跳。

**纪律**：任何 `tap`/`type_text`/`paste_text`/`press_key` 之前：

```
current_app() → 确认是 chrome.exe（或目标应用）
不是 → focus_window("Chrome") → 再重试
```

并把"窗口标题/前台应用"作为失败诊断的一部分贴出来——比"点了没反应"强得多。

## `locate` 找不到 ≠ 页面上没有（真机 2026-11-28）

两个工具的**搜索池不同**，遇到"明明看得见却 locate 0 条"时按这张表换工具：

| 工具 | 搜索池 | 命中返回 |
|---|---|---|
| `human_dom_locate(query)` | **只看交互元素**：`a/button/input/textarea/[role]/[onclick]/[contenteditable]/[aria-label]/img[alt]` | 候选 `center` |
| `human_dom_tap(query)` / `fill` | 同上（复用 locate） | — |
| **`human_dom_scroll_into_view(query=…)`** | **所有元素**（按可见文本匹配，取**面积最小**的命中） | `value.screen.box/center` —— 相当于"文本节点查找器" |
| `human_dom_read(selector, mode="text"/"count")` | 任意 CSS 选择器 | 文本/计数 |

真机案例：公众号「未添加」（合集入口）是个 `<span>`，`locate` 返回 0；
用 `scroll_into_view(query="未添加")` 拿到 `box=[868,792,42,22]`，点 center 即弹出合集对话框。

⇒ **找不到交互元素时先用 `scroll_into_view(query=…)` 定位文本节点**，拿到坐标再 tap；
若它也没命中，再退到 `vision_locate`。

### 下拉/浮层：先 hover 触发，再 locate（2026-12-01 真机）

`locate` 的池只含交互元素、且**过滤 0×0**；"hover 后才渲染"的菜单项既不在池里、也可能尺寸为 0
（真机：公众号「内容管理」hover 后出现的「原创」）。

```
human_dom_hover(query="内容管理")     # 真实鼠标移过去；工具内已 sleep settle_s（默认 1.5s）
human_dom_locate("原创")              # 此时才在池里
```

⚠️ **等待是链路的一部分**（真机 2026-12-01）：hover 后等 1s 时 `locate` 仍只有正文标题命中，
等 **2s** 才稳定命中「原创」。默认 `settle_s=1.5`，若还不行就传 `settle_s=2.5`——
不要以为"hover 没生效"（第一次就是这样误判的）。

`locate(hover_first=true)` 只对"hover **同名**文本才出现"有效；"先 hover A 才出现 B"必须用 `human_dom_hover`。

## 服务重启后的第一件事：刷新目标页（真机）

`connected=true` 只代表**扩展↔桥**通了；已打开的标签页里 content script **不会自动重连**，
于是调用会报 `no_tab_for_profile`。按 **F5** 刷新该页即恢复。

`human_dom_status` 现在每 profile 回报 `tabs_connected` 与 `tabs[]`（url/active/focused）；
`connected=true` 但 `tabs_connected=0` 时还会附 `desync_hint`。

## 开销与轮询建议（真机实测）

`human_dom_status()` 会扫描 `~/.fleet/human-dom-ext` 下**所有** profile 并逐个报
`installed/connected/focused`。本机实测（34 个 profile，其中 29 个"已装扩展但未连桥"）：
**单次约 4 秒**。所以：

| 用途 | 用哪个 | 为什么 |
|---|---|---|
| **首次排障**、确认某 profile 装没装 | `human_dom_status()` | 信息全，值得花一次 4s |
| **轮询/循环里**判断"连上了没" | 不要用它 | 34 profile 的扫描 + 逐个 `focus_state` 会拖慢主流程 |
| 判断**单个** profile 是否有焦点 | `human_dom_focused(profile=…)` | 只查一个 profile，返回 `focused/reason`，适合轮询 |
| 判断能不能操作 | 直接试 `human_dom_locate/tap/fill` | 失败时 reason 已经足够定位（`no_bridge`/`not_connected` 等） |

> 这条来自 2026-11-27 的真机读数：`smoke_lease` 的"能力调用应即时续租"判据一度
> 因为它 4s 的耗时被误判成失败（改用 `last_used_at` 比较后才正确）。
