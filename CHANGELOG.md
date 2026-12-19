# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### 变更

- **设备租约改为 `lease_token` 绑定，修复 DSH 多 agent 共享一条 MCP session 时租约失效（2026-12-19 报告）**：原 `_device_state.guard` 只比对 MCP session id，且 `session_id is None` 直接 fail-open、同名 `holder_name` 可重新绑定。DSH 的 MCP client 是全局单连接，多个 agent 共享同一个 `Mcp-Session-Id`（报告中的 `482c1011`），于是未 `acquire` 的 agent 也能调用设备工具、续租并与其他 agent 争抢前台窗口（坐标/Ctrl+A 落入错误窗口）。现在：
  1. `acquire(holder_name=...)` 返回秘密 **`lease_token`**；租约存续期间每个设备工具调用（含 browser / vision / human_dom 与 `release`）都必须传 `lease_token`，缺/错 token、仅同名 `holder_name`、共享 MCP session、无 session 的调用一律拒绝 `{ok:false, reason:"device_leased", lease_token_required:true, ...}`，不再 fail-open；token 不随 MCP 重连失效，知道 `holder_name` 不能重绑/释放。
  2. `LeaseGate` 在 `on_list_tools` 给每个受门禁工具 schema 补可选 `lease_token` 参数，并在 `on_call_tool` 校验后从参数里剥离再调用工具函数（`acquire`/`release` 直接声明该参数）；`get_status` / `list_*` 不暴露 token，新增 `lease_binding:"lease_token"` 与脱敏 `holder_session_hash`（sha256 前 8 位）供排障。
  3. 更新 `scripts/smoke_lease.py`（13 项，含同名 holder_name 无 token 抢租约断言）、`platforms/tests/test_lease_integration.py`（新增同 MCP session 仍需 token 的端到端用例）、`test_lease_enforcement.py` / `test_device_state.py`；四平台 skill 与 `docs/install-for-agents.md`、`docs/platforms/*`、`AGENTS.md`、`using-agent-fleet` 全部改为「先 acquire 拿 token，之后每次调用带 lease_token」。
  > ⚠️ 破坏性变更（alpha 期允许）：`acquire` 之后的设备调用必须带 `lease_token`（否则 `device_leased`）；无主设备上的单次调用不受影响。

- **`human_browser_open` 默认不带调试端口（D 模式）+ 三处配套修正**（2026-11-28 真机实测）：Chrome 158 上只要 `--remote-debugging-port` 真绑上，`navigator.webdriver` 就是 `true`（与扩展无关，.36/.88 双版本一致）。因此 `human_browser_open(..., debug_port=False)` **默认不带该端口**，返回值新增 `debug_port` / `webdriver_expected` 供留痕；`debug_port=True` 只用于 setup/排障。配套：
  1. **LNA flag 与调试端口解耦**：`--disable-features=LocalNetworkAccessChecks` 以前只在 `remote_debug` 时加，导致无端口启动时 content script 连不上 `ws://127.0.0.1:<bridge>`（现场表现 `human_dom_locate` 返回 `no_tab_for_profile`）。现在按"是否启用 human_dom"决定，与端口无关。
  2. **无 CDP 复用检测**：`_detect_reuse` 增加第三条路——按 `--user-data-dir` 匹配**主 Chrome 进程**（psutil）。此前只认 `DevToolsActivePort`，会把手工起的无端口实例判成"没在跑"而再拉一个。
  3. **`human_dom_status` 三态**：每个 profile 新增 `state ∈ {not_installed, installed_but_not_loaded, connected}`，终结 `installed=true, connected=false` 的三义误读（装过没加载 / 被禁用 / 页面没连桥）。
  4. **`human_dom_locate(query="")`**：允许只给 `css`（返回该选择器候选，含 text），`query` 与 `css` 都空 → `bad_request`。这是无 CDP 时"读任意选择器文本"最便宜的路径。

> ⚠️ 破坏性变更（alpha 期允许）：默认不再自动经 CDP 装扩展——无端口模式装不了扩展，需该 profile 事先手工 `load unpacked` 一次；扩展未加载时 `human_dom_*` 报未连接而非偷偷补端口。

### 新增

- **入口路由 skill `using-agent-fleet`，随 MCP 一并挂载**：`platforms/common/skills/using-agent-fleet/SKILL.md` 是给已接设备 MCP 的 agent 的第一步规范——先 `list_capabilities()` 再按能力加载对应 skill；给出 UIA → `human_dom`（DOM）→ OCR → 截图的成本递增路由、`human_browser`（真实账号，配 human_dom 扩展）vs `agent_browser`（隔离 profile / 自动化痕迹）的硬规则、profile 同一串与租约规则、`wait_for` / `run_actions` / `start_process` 等省调用习惯，以及常见失败（`device_leased`、`no_tab_for_profile`、`installed=true/connected=false` 等）的分诊。`scripts/install_skills.py` 与 `scripts/install-agent-side.py` 对所有平台角色默认安装它（win/mac 默认 5 个 skill，android/ios 2 个），`agent-fleet setup` 的 skills 交接物也自动包含；四个 server 的 `FastMCP(instructions=...)` 在握手时增加指向 `using-agent-fleet` 的指针（skill 未装时给出 `install_skills.py --platform <role>` 指引）；`docs/install-for-agents.md` S3 明确「装 MCP 必须同一轮装 skill」的强制规范与验证判据，`docs/install-pattern.md`、README 同步。

- **`human_dom_read(mode="rect")` 直接给屏幕坐标**：返回 `{viewport, screen:{center,box}, space:"screen"}`（与 `tap`/截图同空间）；换算失败时把 `space` 标成 `viewport`，**不假装成功**。用途：某些控件（如头条封面「单图/三图」的 label）不在 `locate` 的交互元素索引里、`locate` 命中 0，但有 CSS 选择器可定位——此时用 `read(mode="rect", selector=…)` 拿到可点坐标，比让每个调用方自己复算 `screenY + (outerH-innerH)` 可靠。

- **扩展协议版本可观测 + `ext_outdated` 明确报错**：真机上服务端已有 95 个工具、但 Chrome 里烤好的 `content.js` 还是旧模板 ⇒ 请求无人处理、表现为 `TimeoutError`，看起来像"桥挂了"。现在扩展在 auth/心跳里上报 `EXT_VERSION`，服务端 `human_dom_status` 每个 profile 回报 `ext_version` / `ext_ok`，新 op 超时且版本过旧时返回 `{reason:"ext_outdated", required_ext_version, ext_version, hint}`（提示重烤 + 在 `chrome://extensions` 点刷新）。**工具存在 ≠ 能力可用。**

- **修 `ext_version` 永远为 null 的接线 bug**：上一提交给 `register`/`set_active` 加了 `ext_version` 参数，但**调用处没传** ⇒ 扩展上报了、磁盘副本也正确，服务端仍读不到。补两条调用 + 回归用例（register 与心跳更新两条路径都钉住）。

- **`human_dom_fill` 失败原因细分 + 能力边界写清**：`fill` 依赖"按文案/角色定位可编辑元素"，CodeMirror 等无 placeholder 的编辑器定位不到。现在失败区分 `target_not_found`（找不到，带 `locate_reason`）与 `target_not_editable`（找到但不可编辑，带候选数），并在 `suggest` 里直接给替代路径（`scroll_into_view → tap → clipboard_set_html → ctrl+v → read 回读`）。同时只在**可编辑候选**里选目标，避免把文字节点当输入框点。文档新增「各平台正文输入差异」与掘金配置红线说明；`human_dom_read_images` 明确 **`natural` 是判"是不是我们的图"的关键元数据**（真机靠它纠正了一次"封面没设"的误判）。

- **封面判据矩阵：`natural` 不是万能判据，且 `read_images` 只反映已渲染 DOM**：真机纠正两条——① 公众号封面是 CSS `background-image`，`natural` 恒为 **null**，可靠组合是 `kind="background"` + `src` 域名 + `box.width`；② CSDN 封面在懒加载区，未 `scroll_into_view` 前该区域未渲染 ⇒ `read_images` 返回 0 张，不能直接判"没设"。playbook 新增 §5.2.1 判据矩阵（公众号/知乎/头条/CSDN 各不相同）与两条元规则：判据锚在"人能看到的那件事"、**同一判据不能跨平台复用**。

- **补「封面必须显式保存草稿」规律与文件对话框实现要点**：CSDN 实测与公众号同规律——**自动保存不覆盖封面**，不点「保存草稿」刷新后 `read_images` 归零；判据顺序固定为 `scroll_into_view → read_images → 看 kind/src/box(natural)`。另记录 `native_file_dialog_set_path`（P2）的真机要点：**先 Ctrl+A 清空**（否则 `a.pnga.png`）、**先设目录再设文件名**（全路径会报「文件名无效」）、回车后须等窗口消失。判据矩阵三行（公众号 background / 知乎 natural / CSDN 先滚后读）均已实测命中。

- **`read_images` 的 `region` 修正为屏幕坐标 + 三级查找策略**：真机发现文档写"屏幕像素"而实现直接与 `getBoundingClientRect()`（视口）比较——页面滚动过就对不上，而滚动恰是该工具最常见用法（头条 `[class*=cover]` 恒为 0 张）。现在扩展先按 `screenX/screenY/chrome` 把 region 换算成视口再判。文档补三级策略：① `scroll_into_view` 取 `value.screen.box` 当 region（首选，不依赖 class 且解决懒加载）② selector（**别用 class 子串**）③ 整页 + 平台图床域名 + `box.width≥100` 兜底。

- **扩展协议版本升到 4**：`read_images` 的 `region` 从"误按视口比较"改为"按屏幕坐标换算"属于**语义变更**，按自定规则（改动 op 语义即 +1）把 `EXTENSION_VERSION` 提升。`OP_MIN_EXT` 改为直接引用常量，避免两处数字漂移。**后果**：未刷新扩展的客户端调 `scroll_into_view` / `read_images` / `read(mode=html|attrs)` 会得到 `ext_outdated`（而不是超时）——这正好是给 operator 的自然验证场景。

- **状态层区分「扩展连着」与「有可用标签页」**：真机发现服务重启后已打开页面的 content script 不会重连 ⇒ `connected=true` 但调用报 `no_tab_for_profile`（按 F5 即恢复）。`human_dom_status` 现每 profile 回报 **`tabs_connected`** 与 `tabs[]`（url/active/focused），并在"连了但 0 tab"时附 `desync_hint`；4 处 `no_tab_for_profile` 分支统一加 `hint:"先 F5 刷新目标任务页"`。playbook 与 skill 补纪律：**重启后先刷新目标页再操作**。

- **写清 `ext_outdated` 的适用边界与"四步生效顺序"**（真机纠正）：`ext_ok == false` 才是"版本落后"的**通用**判据；`ext_outdated` 只在该 op 是**新版独有**时出现——老版本已实现该 op 时调用照常成功，**不会**报它（别把"没报"当"版本没问题"）。另记录生效顺序：**重烤 → `chrome://extensions` 重载 → 目标页 F5 → 再验证**（扩展重载不会让已打开页面重建 content script，与服务重启需 F5 同根因）。

- **文档补「`locate` 找不到 ≠ 页面没有」与公众号配置项速查**：`locate`/`tap`/`fill` 只搜**交互元素**（`a/button/input/[role]/[onclick]/…`），而 `scroll_into_view(query=…)` 搜**所有元素**（按可见文本、取面积最小）⇒ 相当于"文本节点查找器"。真机案例：公众号「未添加」是 `<span>`，`locate` 0 条但 `scroll_into_view(query)` 能给出 `box=[868,792,42,22]` 并点开弹层。另记录公众号合集（每篇最多 1 个）/留言（三选项）/原创声明（**法律协定，必须人确认**）的实测形态。

- **`fill` 回读加固：归一化 + 双端匹配，并把"假红"独立成 `verify_inconclusive`（不重试）**：真机发现 Draft.js/ProseMirror 把文字拆成多个 block ⇒ `innerText` 带换行/零宽字符 ⇒ 子串匹配失败 ⇒ `fill` **报失败但其实写成功了**，调用方若重试会**覆盖内容**。现在：① 匹配三级（`exact` → 去空白/零宽的 `normalized` → 首尾各 8 字符的 `dual_edge`）；② 失败分三种语义——`target_not_found`/`target_not_editable`（没写）、`write_failed`（很可能没写，可重试）、**`verify_inconclusive`（元素里有文字但匹配不到，写入可能已成功，不重试，hint 要求先 `read` 确认）**。

- **掘金发布语义用只读证据解开；补两条判据教训**：`read(body, mode="html")` 显示「发布」按钮只是把 `display:none` 的面板打开，真正的发布键是面板底部的**「确定并发布」** ⇒ agent 可做完配置并停在它之前（红线转移到「确定并发布」）。另记：**图床域名白名单不能只看主域**（`juejin.cn` 会命中 `lf-web-assets.juejin.cn` 的 178×16 CSS 图标；真实封面在 `*-juejin.byteimg.com`），对策是"具体子域 + 尺寸下限"；`fill` 的 **`css` 可单独使用（`query=""`）**，目标无可定位文案时更可靠。

- **修 `human_browser_open` 的假绿：`ok:true` 但页面没跳**：复用分支在**无 debug 端口**时只做"确保窗口存在"、`_warm_navigate` 返回 `no-port` 就结束了，但返回体仍回显 `opened:<入参 url>`。真机：掘金+头条两个 tab 开着，调 `open(知乎编辑页)` 返回 `ok:true, opened:知乎url, reused:true`，7 秒后 tabs 里根本没有知乎。现在：① 有 human_dom 桥时用 **Chrome 单例转发**（同一 `--user-data-dir` 路由到已运行实例）真正发起导航；② 导航后**轮询桥上的 clients**（`wait_for_tab`，host+path 前缀匹配）拿到**实测 url** 才报 `navigated:true`；③ `opened` 只回实测值、新增 `requested_url` 与 `navigated`（True/False/None），不再把入参当结果；冷启动同样实测。无桥时不盲转发（保持旧行为并说明）。

- **新增 `native_file_dialog_set_path`（Windows core）**：网页上传按钮弹出的系统「打开」对话框不在 DOM 里，`human_dom_set_file` 碰不到。新工具按真机要点实现：**先 `Ctrl+A` 清空再输入**（否则 `a.png` → `a.pnga.png`）、**先目录后文件名**（文件名框塞全路径会报「文件名无效」）、回车后**轮询窗口消失**；只用 Enter（等价默认按钮），不点任何"打开/确定"。失败原因：`dialog_not_found` / `bad_request` / `still_open`。工具数 58（core 50）。

- **补两条 OS 输入纪律**（真机）：① **任何 `tap`/`type_text`/`paste_text`/`press_key` 之前先 `current_app()` 确认前台是 Chrome**，不是就 `focus_window("Chrome")` 再重试——`human_dom_focused` 只判断"Chrome 内部哪个标签有焦点"，管不了"别的程序盖在最上面"（真机被文件资源管理器抢走前台，输入全进了资源管理器，页面没跳）；② **坐标不可照抄**：弹层按钮位置随内容高度变化，每次 `vision_locate` 现取（照抄上次坐标点空两次）。playbook §5.5 补「原文链接」配置项与设置行坐标规律。

- **修导航假红（桥键错）+ 三态 `navigated`；对话框改为前台优先识别**：① `wait_for_tab` 曾用 `_resolve_profile()[2]`（展开后的 udd 全路径）作桥键，而扩展烤入的是 `human_dom_profile_id()`（`slug-<sha1[:8]>`）⇒ **永远匹配不上**，导致"页面其实跳了"却被报 `navigated:false`。改用 `bridge_profile_key()`，超时提到 12s；`navigated` 改为三态 **true / "pending" / false**（pending=已发起未实测到，**不要重复导航**），只有"未发起/发起失败"才 false。② `native_file_dialog_set_path` 的窗口发现改为**前台窗口优先**（`GetForegroundWindow` 能拿到 Chrome 的模态子窗口，而 `EnumWindows` 只列顶层）→ 再退回顶层枚举/ UIA 后代；已是前台就不再 `set_focus`（模态子窗口会失败并抢走文件名选中态）。

- **掘金封面不需要原生对话框（`set_file(index=1)` 直接成功）；图床白名单教训升级**：正文图 input 是 `index=0`（hidden），封面是 `index=1`，`set_file` 直接成功 ⇒ `native_file_dialog_set_path` 对掘金降为 P2（但它的 `dialog_not_found` 枚举修复对其他平台仍有用）。另：**图床白名单必须按实测到的 src 具体域名写**——按主域猜会误命中（`lf-web-assets.juejin.cn` 178×16 图标）、凭印象裁剪子域会漏（`p0-xtjj-private.juejin.cn`）；掘金封面判据还必须在**面板打开时**取（面板关闭后 DOM 里没有封面图）。

- **记为里程碑：五平台就绪检查（操作员侧 `check-publish-ready.py`）全部可达 8/8 或 6/6**，其中头条需**同一会话一次做完**（草稿 F5 即丢）、掘金封面判据须在**面板打开时**取。playbook 新增 §5.6 状态表与头条一次性流程，并记录 `verify_inconclusive` 的真机验证：标题 fill 报 inconclusive 但 `read` 一致（**不谎报成功、也不诱导重试**）。

- **新增 `docs/agent-fleet-tool-semantics.md`（可直接嵌入交付文档的附录）**：汇总工具语义（`fill` 三态失败、`read` 各 mode、`read_images` 的 `natural` vs `background`、`scroll_into_view` 返回新坐标、`set_file` 的"ok≠生效"、`browser_open` 的 `navigated` 三态、`ok/connected/ext_ok/natural/ms` 各自不回答什么）与**八条判据纪律**（含"假绿假红同样危险，不确定时输出第三态"、"重启后先 F5"），以及红线清单。另补掘金两条新坑：`fill(css="textarea")` 会命中 CodeMirror 隐藏 textarea（应用 `div[class*=panel] textarea`）、封面 `set_file` 必须在面板打开后调。

- **判据纪律两条补强（真机）**：① 第三态（`verify_inconclusive` / `navigated:"pending"` / `SKIP`）**必须自带下一步动作建议**，否则调用方仍不知道要不要重试；② **"找动作块，不是标签"** —— 标签文本常不可点（知乎「文章话题」标签宽 110 点它不弹层，真正的「添加话题」按钮在 `[665.5,711,180,38]`；公众号设置行标签 x≈708 而可点区 x≈866~890）。

- **playbook 补知乎发布设置面板与话题流程**（真机）：文章话题 `fill(css="input[placeholder*='搜索话题']")` → 下拉点选 → 行内 chip；面板项（封面/投稿至问题/创作声明/话题/定时/送礼物/内容来源）各自的形态与判据。再次印证「找动作块，不是标签」：`scroll_into_view(query="文章话题")` 给的是标签 box（宽 110，不可点）。

- **判据纪律第 9 条：下拉/开关类配置先展开只读选项再改；知乎两项语义陷阱记档**：①「创作声明」实际是**「包含 AI 辅助创作 作者对内容负责」/「无声明」**（不是"原创/转载"）——点前者等于替账号对外声明用了 AI；②「投稿至问题」点开是**问题列表**，选中即等于**把文章作为该问题的回答投稿**（近红线，需人确认）。appendix 与 playbook §5.7 同步。

- **头条发布项全量记档 + 三个 human-confirm；引入「平台侧额度读数」概念**：头条实测——**声明首发**（勾选=承诺 72 小时内仅头条发布）、**作品声明**（七选项合规声明）、**允许赞赏**（变现 + "今日还有 N 次机会"）三项均为 human-confirm，与「原创声明」「发布键」同级；另记录 **投放广告默认是"投放"**（改动前须读当前态）。概念：页面自曝的配额（头条赞赏次数、CSDN 发文额度）比自记台账权威 ⇒ **额度类判断优先读页面**。

- **human-confirm 改为「四档 × 平台」体系（新增第 4 档：第三方协议）；CSDN 发布项全量记档**：① 对外承诺（头条声明首发、公众号原创声明）② 合规声明（头条作品声明、CSDN 创作声明/文章类型、知乎创作声明=包含 AI 辅助创作）③ 变现/额度（允许赞赏、投放广告默认开启、CSDN 发文额度）④ **第三方协议**（CSDN「同时备份到 GitCode」= 同意 GitCode 协议 + 自动建号，看似"保存选项"）。另列不可逆发布键清单与"允许点的前置按钮"。playbook §5.9 补 CSDN 全量表。

- **修正我们自己的同类错误：把「保存草稿」写成通用纪律**（文档层面的"跨平台套用"）：原 §5.2.2 标题写"公众号 / CSDN 同一条规律"并把"设封面 → 显式保存 → 刷新"当通用步骤，但知乎/掘金是自动保存、**头条根本没有保存按钮**（自动保存但 F5 即丢）。改为逐平台表（公众号/CSDN 必须显式保存；知乎/掘金自动保存；头条无按钮且不可刷新），并把 §5.5 的"必须显式保存草稿"改成指向该表。

- **第 11 条纪律："看起来不持久"先怀疑"打开方式"；并更正掘金草稿口径**：真机发现 `/editor/drafts/new` 每次是空白新稿（曾被判成"不持久"），而用 `/editor/drafts/<id>` 打开标题/正文原样都在 ⇒ **掘金草稿是持久的**。判据应是"用内容自身 id 重新打开还看不看得到"，不是"刷新当前 URL"。另记 `navigated:"pending"` 的真机验证：公众号一次 pending，调用方未重复导航、等 9s 读到正确 URL（三态确实阻止了二次导航打断加载）。

- **新增编辑器内定位三件套：`human_dom_blocks` / `human_dom_caret` / `human_dom_select_block`**（真机缺口）：公众号 `.ProseMirror` 里的段落用 `query` 命中后 `rect=[0,0,0,0]`（克隆/虚拟节点）⇒ 点击无落点、图片总落到粘贴末尾；ProseMirror 里点图片选不中、`Delete/Backspace` 无效。现在可按**块索引**枚举（`{index,tag,text,box,screen,isImage}`）、把光标放到第 N 块的开头/结尾（`mode=start|end`）、以及选中第 N 块（随后发一次真实 `press_key('delete')` 删除）。另 `scroll_into_view` 对 **0×0 目标显式报 `zero_box`** 并指向 blocks/caret，不再给"点不到的成功"。扩展协议版本 **4 → 5**（新增 blocks/caret/select_block 三个 op，按自定规则改动 op 即 +1）；`OP_MIN_EXT` 同步登记，旧客户端调这三个会得到 `ext_outdated` 而不是超时。

- **多标签与遮挡弹层两个硬缺口：`human_dom_activate_tab` + `human_dom_overlays` / `human_dom_dismiss_overlay`**：① 无 CDP 时无法把指定标签页切到前台（真机 `Ctrl+Tab` 8 次未命中）⇒ 新增扩展后台 `background.js`（`chrome.tabs.update` + `chrome.windows.update`，只用扩展 API）+ `human_dom_activate_tab(url_substring)`（唯一命中才切，多命中报 `ambiguous`）；读类工具（`read`/`read_images`/`blocks`）新增 **`tab` 参数**，把请求路由到 url 含该子串的标签页（桥 `client_for_tab`），不再依赖"当前页"。② 功能引导蒙层遮挡导致点击落空（公众号封面「替换」）⇒ `human_dom_overlays()` 只读检测（fixed/absolute + ≥25% 视口 + z-index）、`human_dom_dismiss_overlay()` **只点明确的关闭类文案**（我知道了/关闭/跳过/不再提示/×），无按钮时返回蒙层文本。扩展版本 6→7。

- **`human_dom_activate_tab` 支持 `pick` / `tab_id`（同一 URL 多标签）；新 op 全部映射 `ext_outdated`**：真机遇到同一草稿开了 3 个标签、URL 只差 `timestamp` ⇒ `ambiguous` 时可直接 `pick=<候选索引>` 或 `tab_id=<候选 id>`（后台 `chrome.tabs.update` 直选）。另修"新 op 超时看不出是扩展过旧"：`blocks`/`caret`/`select_block`/`activate_url`/`overlays`/`dismiss_overlay` 以及 `read(mode=html|attrs)` 的失败路径全部先判 `ext_outdated`，版本不足时报 `{reason:"ext_outdated", required_ext_version, ext_version, hint}` 而不是 `TimeoutError`。

- **`human_dom_locate(hover_first=true)`：只在未命中时用真实鼠标触发 hover 再重试**：公众号封面「替换」只在 hover 后渲染进交互池，普通 `locate` 永远返回空。现在 `hover_first=true` 会用 `scroll_into_view` 的**全元素文本匹配**拿到坐标（不是合成事件——CSS `:hover` 只认真实指针），`moveTo` 后等 450ms 重跑 locate；结果里 `hover_first_used` 标明是否走了这条路径。OS 移动能力通过 `move_fn` 注入（win/mac 均接）。

- **新增设备服务监测面板 `scripts/service_dashboard.py`（独立进程 + 独立计划任务）**：`GET /` 看板（3s 自刷）、`GET /api/status` 只读状态（计划任务状态 / 监听 pid / `/health` / git 短 HEAD / 审计尾行 / 面板自身 uptime）、`POST /api/action` 执行 **start / stop / restart**（detached，立即返回，避免"面板自杀式重启"）。局域网访问需 `token`（自动生成于 `~/.fleet/dashboard-token.txt`，常量时间比较）；`stop` 需 `&confirm=yes`；只执行固定任务命令、动作名白名单。探活失败一律降级不崩。测试 8 条（token/白名单/confirm/审计尾行/探活降级）。

- **修监测面板 `restart` 的假绿：`Start-Process -ArgumentList` 拼数组会吞引号**：第一版用 detached 方式执行动作，接口返回 `{"ok":true,"detached":true}` 但**服务根本没重启**（pid 不变）。改为**同步** `subprocess.run(powershell -Command …)`（面板与 MCP 是不同进程/不同任务，不会"自杀"），返回 `returncode/stdout/stderr` 供核对。真机验证：restart 后 `listen_pid` 14576 → 16992、面板自身存活、`/health` 恢复（本次启动耗时约 150s，属已知区间）。

- **监测面板：状态查询改为后台快照刷新**：轮询页每 3s 拉一次，而 task/pid/health/build 串行查询要 3–8s（轮询端 5s 超时会误报"面板挂了"）。改为后台线程每 3s 刷新快照（计划任务每 ~9s 查一次），接口只读内存快照 ⇒ 实测稳定 **~0.5s**（原首包 5.5s、后续偶发 3.1s）。另在 `docs/device-restart-sop.md` 记录面板用法与四条判据（Running≠在跑、冷启动 45–195s、`Start-Process` 吞引号、快照刷新）。

- **监测面板改用 `pythonw.exe` 无控制台运行 + `--log-file`**：真机发现任务 `LastTaskResult=0xC000013A`（STATUS_CONTROL_C_EXIT）——交互式会话里控制台被关闭/给到 CTRL_CLOSE 事件时，`python.exe` 会直接退出，面板随后"自己消失"。改用 `pythonw.exe`（无控制台）+ stderr 重定向到 `~/.fleet/dashboard.log`，任务仍 `Running`、端口正常监听。

- **设备 git 恢复后：仓库对齐 `8726a6c`，面板改回跑 repo 内脚本**（不再用 `~/.fleet/` 副本）。代理 `127.0.0.1:7897` 已恢复，`git pull` 正常、`git status` 干净；MCP 重启后 `build=8726a6c`、102 工具、六件验证全绿；面板 `MCP-ServiceDashboard` 以 `pythonw` 运行、`/api/status` 正常返回（`task Running / pid 16280 / health true / build 8726a6c`）。

- **`read` 未命中区分 `page_navigating`；超时区分 `tab_busy`；并修正 `OP_MIN_EXT` 跟错版本的设计缺陷**：① 元素找不到时，若 `readyState≠complete` 或 body 为空 ⇒ `page_navigating`（附 readyState/page_url/body_len，动作=等 1–2s 重试），否则 `not_found`（动作=改选择器）；② 请求超时且桥上仍有该 profile 的 client ⇒ `tab_busy`（重试），无 client ⇒ `no_tab_for_profile`（F5）；③ `OP_MIN_EXT` 改为**引入时的版本字面量**（3/5/6/7），不再跟随 `EXT_VERSION` —— 否则每次升版本，旧客户端调用早已存在的 op 会被误报 `ext_outdated`。扩展版本 7→8。

- **新增 `human_dom_hover(query|selector)`（hover 单独成 tool）+ 记录两条产品事实**：① `locate` 只含交互元素且过滤 0×0 ⇒ "hover 后渲染"的下拉菜单项命中不到（真机：公众号「内容管理」→「原创」）；`locate(hover_first=true)` 只对"hover 同名文本"有效，故新增 `human_dom_hover`，用法 `hover("内容管理")` → 等 0.3–0.5s → `locate("原创")`。② 公众号**发表后无法补原创声明**（原创列表只含发表前声明的文章，无补声明入口）⇒ 顺序纪律"先声明原创 → 再发表"，否则只能删除重发（重置阅读数据）。工具数 103。

- **`hover`/`scroll_into_view` 未命中时返回 `near_misses` 近邻候选**：真机 `hover("内容管理")` 返回 `not_found`，实际侧栏文案是「内容与互动」——只报 not_found 会让人误判成"元素不在池里"。现在按 query 前 2 字做包含匹配，返回可见元素 `{text,tag,box}`（面积小的优先），配合 `page_navigating`/`not_found` 可区分"文案不一致 / 页面未就绪 / 元素真不存在"三种情况。扩展版本 8→9。

- **修 `human_dom_hover` 恒报 not_found（同一 query 下 scroll_into_view 却命中）**：扩展返回的是**视口**矩形，换算到屏幕坐标在工具层做；而 `_hover_at` 直接读 `value.screen`（扩展不产该字段）⇒ center 恒空 ⇒ 任何元素都 not_found，且 `readyState/body_len/near_misses` 全为 null（走的不是失败分支）。改为与 `scroll_into_view` 相同的 `viewport_to_screen` 换算，并在"命中但 0×0"时返回 `zero_box` + 诊断。**这类"两个工具同 query 不一致"的 bug，用一条对照用例钉住了**。

- **`human_dom_hover` 增加 `settle_s`（默认 1.5s）：把"hover 后必须等浮层渲染"编码进工具**。真机实测：公众号「内容管理」hover 后等 1s，`locate("原创")` 仍只有正文标题命中；等 2s 才稳定。若只写文档，使用者仍会误判"hover 没用"。返回带 `settled_s`；附录新增 B.1 排查模板（第一条：同一输入两工具不一致 ⇒ 先怀疑实现分叉）。

- **新增「不可逆删除前三步存档」硬纪律**（appendix B.2 + playbook §5.10）：删除/重发前必须 ① `read(正文容器, mode="html")` 存原文 HTML（保图位/H2/行内样式）② `read_images()` 存图床 URL + `natural/box`（封面证据）③ `read(body, "text")` 存全文（重发后 diff）；存 `tasks/<id>/build/archive-<ts>/` 并在 REPORT 登记"删了什么/何时/存档在哪"。理由：删除恰恰发生在发现不对时——最需要对照物；而源料恢复不出编辑器里手工调过的排版。

### 修复

- **全新 Windows 10 安装卡在 `[2/5] Python`：`python` 是 Microsoft Store 占位别名时检测直接中止，且缺 `winget` 时没有兜底**（2026-12-17 真机 test-win10 实测）：旧 `Test-PythonOk` 直接跑 `python --version 2>&1`，Store 别名输出错误到 stderr，在 `$ErrorActionPreference = "Stop"` 下抛 `NativeCommandError` 终止脚本，走不到自己的 Python 安装分支；而安装分支只认 `winget`，Win10 未装 App Installer 时 `winget` 本身不存在。现在 `Test-PythonOk` 容错探测（Store 桩/非零退出均判未安装），缺 Python 时依次尝试 `winget` → `uv python install 3.12` → python.org 官方 3.12.10 安装包（`InstallAllUsers=0 PrependPath=1`），并刷新/补全 PATH（含常见 per-user 路径）；全部失败才给出明确手动安装指引。`docs/platforms/windows.md`、`platforms/windows/README.md`、`docs/install-for-agents.md` 同步。

- **`human_dom_fill` 的假绿**（2026-11-28 真机）：旧实现回读时用"整页重新 locate 该片段"——只要页面上任何地方出现这段文字就判 `verified:true`，于是"标题被写进正文"也会通过。现在回读锚定**被点击的元素**：新增 content script `probe_at(screen_x, screen_y)`（`elementFromPoint` 取该点元素，返回 `tag/selector/value/text/vp/chrome_px/geom`），只有**它自己**含片段才算落字；`fill` 的结果新增 `target` 字段（证明写进了哪个元素），失败时也带。**回读对象错了，回读就等于"只要能找到就算对"。**

- **`run_actions` 白名单去掉 `file_get`**：它会把最多 4 MiB 的 base64 塞进**一个**批量响应，既撑爆上下文，也让其它步的结果被淹没。取字节应当是一次单独、有意识的调用；其余工具不受影响。
- **macOS：AX 遍历加硬预算（与 Windows 的 UIA 预算对齐）**：`dump_ui` / `list_ui_elements` / `find_elements` / `tap_element` 的 AX 遍历此前**没有任何超时**——目标应用卡住（Electron a11y 阻塞、主线程死锁、超大树）时会把 MCP 请求线程拖住，工具调用永不返回。现在复用 `platforms/common/_uia_bounds.py` 的 `run_with_timeout`（与 Windows 同一套原语），超时返回 `{ok:false, reason:"uia_timeout", hint:…}` 并附 `ax_budget_s`，调用方直接降级到截图+坐标。`FLEET_AX_TIMEOUT`（默认 8s）可调。
- **`eval_in_profile` 增加目标页选择（真机验收反馈）**：真账号 profile 有 33 个标签页时，`eval_in_profile` 没有指定目标页的参数、只能报 `page_ambiguous`，等于不可用。新增**可选** `url_part` / `target_id`（来自 `list_tabs`）：给了就精确命中，都不给时行为不变（唯一页自动选、多页报 ambiguous）。选页逻辑抽成 `pick_page()` 并有 5 条单测。
- **验收脚本两处判据修正（同一次真机验收）**：① `smoke_ops` 的 UIA 延迟检查不认 FastMCP 对 `-> list[dict]` 的包装 `{"result": [...]}`，把 562ms 正常返回误判成失败；② `smoke_devtools` 现在**剥掉 `--profile` 两端的引号**（PowerShell 里 `--profile "..."` 会连引号一起传进去，导致 `port_file_missing`），并自动用 `list_tabs` 里第一个 http 页的 URL 作为 `url_part`。


- **设备端「用一会就掉线」的根因修复（test-win11 实测）**：MCP session 只活在进程内存，任何重启都会让所有客户端 404。定位到两条叠加原因并修掉：
  - 任务计划带 **每 5 分钟重复触发器**，而 launcher 启动即 `kill-stale` → 新实例杀旧 python、旧 launcher 再拉起、抢 8766 连崩退出、任务计划再拉（实测 70 秒 3 个 launcher）。触发器改为 **6 小时兜底**，launcher 增加 **单实例命名互斥体**（重复实例直接退出，不碰运行中的 python）。
  - `ExecutionTimeLimit=PT72H` 会让健康服务每 72 小时被强杀一次 → 改为 **`PT0S`（不限时）**。
- **新增会话审计日志** `platforms/common/_session_audit.py`（win/mac 默认开启）：每条 `/mcp` 请求写一行 JSONL 到 `~/.agent-fleet/session-audit.log`（时间 / 方法 / 客户端 IP / session 前 8 位 / 状态码 / 事件），事件分类为 `created` / `reused` / `expired_or_unknown` / `init_failed` / `bad_request` / `stream_*` / `terminated`。有了它，「某 agent 是重连了还是沿用了旧 session」可以直接从日志回答，不必再打断业务。5MB 轮转一份备份，写失败静默（审计不影响工具调用）。


- **`human_dom_read` / `human_dom_set_file`：无 CDP 的读数与文件注入（D 模式关键拼图）**：切到"无端口 + 扩展"后，`eval_in_profile`（CDP）不可用，7 项复验与插图会全断。两个新工具补上：
  - `human_dom_read(selector, mode, ...)`：`text`（原始文本，返回 `length`/`total_length`/`truncated`，**截断有标记不静默**）/ `count`（含 `matched`、`matched_total`）/ `value` / `attr` / `rect` / `exists`；支持 `filter_visible`（排除 0×0 占位图）与 `filter_attr`；**支持同源 iframe**（`frame` 选择器或 `frame_index`，跨域明确 `cross_origin_frame`，返回 `frame_url`）。**不执行任意代码**——这是刻意选择：读文本/数节点不需要 eval，少一个原语少一分暴露面。
  - `human_dom_set_file(selector, content_b64, index, ...)`：`DataTransfer` 构造 `File` 写入 `input.files` 并派发 `input`/`change`；返回的 `files` 是**塞完后从 input 读回**的数量（`files===1` 才算成功），固定带 `upload_path:"synthetic_change"` 让"合成事件"可审计。**发布类优先 OS 对话框**（`change` 的 `isTrusted=false`）。
  - 桥新增通用 `DomBridge.request()`（与 `locate` 共用 pending/future 与跨线程投递），避免为每个 op 复制一份 40 行跨线程代码。`human_dom` 工具数 5 → 7（仍为 opt-in）。
  - **`human_dom_status` 回实测 `navigator.webdriver`**（扩展在 auth/active 帧上报）：`None` 表示旧扩展未上报（**不是 false**），调用方据此判断能不能当"干净度"判据用。
  - 两处状态修正：`prepare_extension` 重烤时**保留 `loaded.json`**（否则无端口模式没有 CDP 安装步骤去重写它，状态会从 `connected` 翻成 `not_installed`）；`installed` 改为"盘上标记 **或** 当前连桥"，`profile_state` 以 `connected` 优先 —— **能连桥就说明扩展真的被加载并在跑**。


- **`devtools` 能力（可选）：CDP 直连四原语**（device-operator 社媒场景 P0 的前置底座）：`cdp_port`（端口/存活/失败原因，绝不自动重启浏览器）、`list_tabs`（标签清单；后台冻结标签记 `visibility:"unknown"` 且不挂死）、`activate_tab`（url 子串激活，多命中报 `PAGE_AMBIGUOUS` 不猜）、`eval_in_profile`（默认先激活；结果超限/不可序列化报错不截断）。底层把 `human_dom/_loader.py` 的 DevToolsActivePort 探测与最小 ws 客户端抽到共享的 `platforms/common/_cdp.py`（纯 stdlib，不加依赖），`human_dom` 行为不变。**默认关闭**：在 `platform.toml` 或本机 `.fleet/config.toml` 的 `[capabilities].enabled` 加 `"devtools"` 并重启 server 即启用（win/mac 各 +4 工具）。21 条单测覆盖 reason 枚举、不截断、后台标签语义与假 CDP 传输。配套 `scripts/smoke_devtools.py`（22 条纯判据单测）把上述契约变成**只读真机验收**：能力已启用 / 端口存活 / 标签形状与 1s 延迟 / eval 可读 / 超限不截断 / 激活后可见。
- **Windows UIA 稳定性 + 中文「一字一节点」合并（device-operator 社媒场景反馈）**：`dump_ui` / `inspect_window` / `find_elements` / `tap_element` / `list_windows` 的 UIA 遍历现在统一受**硬预算**约束（`FLEET_UIA_TIMEOUT`，默认 8s），超时返回结构化 `reason:"uia_timeout"` 而不是把 MCP 请求线程永久挂住；`list_windows` 超时返回已收集的部分窗口并在服务端日志告警。同时 `find_elements` / `tap_element` 在**原始匹配零命中**时自动回退：把 Electron/Chromium 报成的「每个汉字一个 `Text` 叶子」按同一行/相邻/同容器合并成文本 run（`merged` / `merged_from` / `glyph_merge` 元信息），并按**查询词自身那一截**的几何点击（`clicked_text_span`），避免点到整句中点。开关：`FLEET_UIA_GLYPH_MERGE`（默认开）、`FLEET_UIA_GLYPH_MAX_CHARS`（默认 1）、`FLEET_UIA_GLYPH_MAX_NODES`（默认 1500）。纯逻辑落在 `platforms/common/_uia_bounds.py`（21 条跨平台单测），Windows 侧只做接线。
- **Windows core 工具 `file_put` / `file_get`：二进制收发（device-operator P1）**：此前只有按行读写的文本工具（`read_file` / `write_file`），推图片/HTML 这类字节只能外挂 `http.server` + `curl`。新工具走 `platforms/common/_fsops.py` 的字节原语：`file_put(path, content_b64)` **原子写**（临时文件 + `os.replace`）并回 `sha256`/`bytes` 供对账；`file_get(path)` 回 base64 + `sha256` + `mtime`。单文件上限 **4 MiB 原始字节**，超限报 `file_too_large` **绝不截断**；symlink / Windows junction 逐段检测并默认拒绝（`symlink_not_allowed` + `real_path`），不依赖 `realpath==abspath` 的字符串比较（8.3 短路径/大小写会假红）。10 条跨平台单测覆盖原子替换、sha 对账、超限、符号链接与目录/不存在。
- **Windows core 工具 `clipboard_set_html`：富文本（HTML Format）剪贴板写入（device-operator P1）**：把 HTML 以**唯一** `HTML Format` 条目写进剪贴板，再 `ctrl+v` 粘进公众号等富文本编辑器——纯文本粘贴会丢掉标题 `border-left`、段间距与内联样式。实现要点：`platforms/common/_cf_html.py` 负责 CF_HTML 载荷（四个偏移全为 **UTF-8 字节**偏移、固定宽度补零头 105 字节、StartFragment 指向标记本身，13 条单测）；`platforms/common/_clipboard.py` 负责 Win32 生命周期（`SetClipboardData` 成功后**绝不** `GlobalFree`、失败路径必须 free、只在 `OpenClipboard` 成功后 `CloseClipboard`、重试是整轮重来，11 条注入式单测）；工具默认**回读校验**（字节相等 → 片段相等 → 不变量兜底），失败即 `ok=false` 并回传 `formats`/`readback`。两次新增合计：win 固定工具数 **48 → 51**（core 43 → 46）。

- **Windows core 工具 `run_actions`：批量动作（借鉴 mobile-mcp `batch_commands` / Windows-MCP `MultiEdit`）**：把「填标题 → 粘正文 → 按键 → 点发布」这类固定串放进**一次 MCP 调用**，turn 数按步数下降、且步与步之间不会因推理延迟让页面状态漂移。安全边界：**显式白名单**（15 个安全工具，shell/进程/终止类不可批处理）、**不递归**、最多 25 步、**整体校验后才执行**（第 6 步写错就一步都不跑，绝不半截执行）、失败短路并把后续步标记 `skipped`、单步异常记为 `status:"error"` 不炸整批、二进制返回摘要化不塞结果体。纯逻辑在 `platforms/common/_batch.py`（9 条单测覆盖校验/短路/继续模式/延迟/二进制）。win 固定工具数 **55 → 56**（core 46 → 47）。

- **Windows core 工具 `wait_for`：设备侧条件等待（借鉴 Windows-MCP `WaitFor`）**：把「睡一会儿再看」从调用方挪到设备侧——`kind` 支持 `window`（标题子串，走 Win32 EnumWindows，不走 UIA，开销小）/ `foreground`（确认刚抢到前台）/ `text`（UIA 元素出现，可 `window_title` 限定范围）。命中返回 `{ok:true, elapsed_ms, attempts, detail}`；**超时是正常答案** `{ok:false, reason:"timeout", timeout_ms}`，调用方直接分支降级，而不是盲目重试。探测抛异常（窗口正在重建）不算失败、继续轮询，最后一次错误进 `last_error`；预算封顶 60s、间隔下限 20ms，并可与 `run_actions` 组合。纯逻辑在 `platforms/common/_wait.py`（7 条单测）。**单测抓到一个真实缺陷**：`budget=0.3` 与 `3×0.1` 的浮点累加差 1e-14 会让循环在最后一步 `sleep(~1e-14)`、永远跨不过预算 → 变成忙等死循环；已加 `_EPSILON` 护栏。win 固定工具数 **56 → 57**（core 47 → 48）。


- **`scripts/smoke_ops.py`：新原语的重复性真机验收**：一条命令覆盖工具注册、二进制往返 sha（含 base64 解回再校验）、超限不落盘、富文本剪贴板（`formats == ["HTML Format"]` + 回读通过）、`wait_for` **预算是否真的被执行**（防"假超时"）、`run_actions` 顺序执行与**整批预校验**（拒绝时不得有任何步执行）。20 条纯判据单测，含四个假绿陷阱：sha 漂移、只用字段不看内容、"超时"但 3ms 就返回、拒绝批次却跑过步。副作用已在 docstring 与验收清单里写明（覆盖剪贴板、写一个临时文件）。


- **macOS 对齐：`run_actions` / `wait_for`（与 Windows 同名同语义）**：mac 之前没有批量与条件等待，调用方只能一步一步来、用 `sleep` 猜时机。现在两个原语在 mac 上也可用——`run_actions` 走显式白名单（13 个安全工具；`run_shell` / AppleScript / 进程类不可批处理）+ 整体校验 + 失败短路；`wait_for` 支持 `app`（NSWorkspace 运行中应用，便宜）/ `foreground`（前台应用）/ `text`（AX 元素出现，受 AX 预算保护）。共享逻辑（`_batch` / `_wait`）与 Windows 完全同一份，单测已覆盖。mac 固定工具数 **51 → 53**（core 42 → 44）。

- **Android / iOS 对齐：`run_actions` / `wait_for`（四平台同名同语义）**：移动端此前只能用 `sleep` 猜时机、一步一步调用。现在两个原语在所有平台一致——`run_actions` 走各自平台的显式白名单（Android 11 个、iOS 12 个；`run_shell` / 安装 / 上传类刻意不可批处理）+ 整体校验 + 失败短路；`wait_for` 支持 `text`（UI 元素出现）与 `app`（前台包名/bundleId 匹配），超时是正常答案。共享逻辑 `_batch` / `_wait` 与桌面端完全同一份。工具数：android **31 → 33**、ios **30 → 32**。

- **`list_tabs` 改并发探测 visibility（真机反馈：33 个标签页）**：串行探测在 300ms 预算内只能轮到 1–2 个页，其余全 `unknown`——而 unknown 正是"不知道该先 activate 哪个"的来源。改为**有界并发（8）**、**总预算不变**（默认 300ms），没赶上的仍记 `unknown` 且不重试；异常与非法值一律 unknown。5 条单测覆盖覆盖全量 / 预算极小 / 抛异常 / 空表 / 非法值。

- **`wait_for` 支持 `*_gone` 变体：等条件**消失**（四平台）**：文件选择对话框用完后必须确认它真的关了，否则下一步点击会打在对话框上——此前只能用固定 `sleep` 赌。现在 `window_gone` / `foreground_gone` / `text_gone`（mac: `app_gone` 等）把"等它消失"变成一次有预算的调用。实现只新增 `_wait.negate_probe()`（翻转 matched、保留 detail），**不新增工具**、工具数不变。


- **两个验收脚本加整体超时（默认 180s，下限 5s）**：设备或某个工具调用卡住时，脚本不再把对方的 shell 挂住，而是打印明确的超时原因并以 `exit 2` 退出。已用"只接受不回包"的黑洞服务端到端验证：预算 4s（被抬到 5s）→ 5.8s 内返回 `run exceeded the overall budget (5s)` + exit 2。

- **`smoke_ops --probe`：零副作用的「这台设备跑的是哪一版」检查**：只连一次、读 `list_capabilities()`，打印 `platform / live tool count / devtools status / 缺哪些必需工具`，然后退出（**不写文件、不碰剪贴板**）。切 build / 回滚后第一时间用它确认，比跑全量 smoke 快且无副作用。退出码 0=这批代码已生效、3=不是这批代码、2=连不上。已在真机旧码上实测：`live tools: 82 / MISSING: wait_for, run_actions, file_put, file_get, clipboard_set_html` → exit 3。

- **`list_windows` 兜住枚举期非超时异常（真机实测）**：设备端出现过一次 `[Errno 22] Invalid argument`（pywinauto 枚举期抛的裸 `OSError`），调用方只看到 `Error calling tool`，既不是结构化 `uia_timeout` 也拿不到已收集的窗口。现在非超时异常同样捕获 → 返回已收集部分 + stderr 告警（契约仍是 list）。
- **同标题多窗口 → 结构化 `ambiguous_window`（既有 bug，真机复现）**：`find_elements(window_title="StarBeam")` 在两个同名窗口时抛出裸异常 `There are 2 elements that match the criteria`。新增共享判定 `_uia_bounds.is_ambiguous_error()` + `ambiguous_window_payload()`，返回 `{ok:false, reason:"ambiguous_window", hint, candidates}`，让调用方能直接改成更具体的标题。

- **`smoke_lease.py` 与 CLI（`fleet verify` / `fleet smoke`）同样兼容 MCP SDK 1.x/2.x**：此前只有两个验收脚本做了兼容，同一环境里 `smoke_lease` 和 CLI 仍会因为 SDK 2.x 把 `streamablehttp_client` 改名成 `streamable_http_client` 而直接报 "SDK not available"。CLI 侧抽出 `fleet._mcp_transport.load_transport()/require_transport()` 统一处理，三处调用点改为按 `streams[0]/streams[1]` 解包。

- **`eval_in_profile` 返回耗时分解（真机反馈：偶发 9.3s）**：真机实测 `activate=True` 的 eval 有一次耗时 9265ms，贴着超时线。没有分解只能猜是哪一段慢，现在成功返回带上 `elapsed_ms` 与 `timings:{connect_ms, activate_ms, eval_ms}`；`activate_tab` 也补 `elapsed_ms`。

- **`list_windows` 慢调用留痕（真机反馈：一次 11.98s 无法归因）**：那次客户端观测 11984ms，但 8s 预算既没报超时也没抛异常，因此分不清"服务端真慢"还是"慢在客户端/会话开销"。现在超过 `UIA_SLOW_LOG_S`（默认 5s，可用 `FLEET_UIA_SLOW_LOG` 覆盖）就写一行 `[uia] list_windows completed in X.Xs (... no timeout raised)`——下次同类现象可直接对照。

- **`wait_for(kind="text")` 的单次探测改用更小预算（默认 4s，`FLEET_WAIT_PROBE_BUDGET`）**：此前每次探测都吃满 8s 的 UIA 预算，导致 10s 的等待只能采样 1–2 次——与"轮询"的意图相反。现在单次探测预算独立可调，同一个总预算里能采到更多样本。

- **`wait_for` 区分 `timeout` 与 `probe_failed`**：此前探测本身一直报错（如 UIA 单次超预算）也会以 `reason:"timeout"` 收场，读起来像"条件不成立"，实际是"条件从未被评估"。现在若**每次**探测都抛异常 → `reason:"probe_failed"` + `failed_probes` + `hint`；只要有一次探成过就仍是 `timeout`。四平台共用 `_wait`，一处改动全部受益。

- **`_cdp.call()` 的超时真正落到 socket 上**：此前只在外层循环判 deadline，而 `recv` 用的是 socket 自身超时（`ws_connect` 设的 5s），于是 `call(timeout=0.2)` 实际会阻塞到 5s；若 socket 没设超时（裸 socketpair / 其他调用方）则**永久阻塞**。现在每轮接收前把 socket 超时设为剩余预算，结束后恢复原值，并有 3 条 socketpair 用例（乱序响应 / CDP 错误 / 超时且耗时 < 1s）。

- **`connect_browser` 把预算传进 probe 与握手**：此前 `connect_browser(udd, 3.0)` 内部的 `/json/version` 探测用固定 3s、ws 握手用默认 5s，实际耗时可达 8s —— 与真机"`eval_in_profile` 偶发 9265ms"的读数吻合（3s 连接 + 5s 握手 + 激活）。现在每轮都按剩余预算裁剪，端口一直探不通也会在预算内返回 `(None, None)`。

- **macOS `wait_for(text)` 的探测预算与 Windows 对齐（默认 4s，`FLEET_WAIT_PROBE_BUDGET`）**：mac 端同样是"每次探测走完整 AX 遍历、吃满 8s 预算"，导致等待退化成 1–2 次采样。`_ax_walk_budgeted` / `_mac_find_elements` 增加可选 `budget_s`，等待场景按 4s 探测；其余调用点预算不变。

- **Android `wait_for(text)` 的探测预算按等待预算推导**：一次 `uiautomator dump`（默认 15s）+ `cat`（10s）比 `wait_for` 的默认 10s 总预算还长 ⇒ 等待**必然超时**，条件成立也等不到。现在 `_probe_budgets(timeout_ms)` 取总预算的 1/3（夹在 1s–上限之间），默认 10s 等待可采 ~2 个样本、60s 可放大。
- **Android server 变成 Linux 可测**：把 `ATB_ANDROID_ADB` 指到 `/bin/true` 后 server 能在 Linux 上 import，于是 `_dump_ui_impl` / `_find_elements_impl`（新抽出、显式 serial + 可调超时）与 `wait_for` / `run_actions` 的接线可以**真跑**，不再只靠读代码。新增 6 条运行时用例（结构化错误、预算推导、ctx/设备解析、整批预校验）。

- **iOS `wait_for(text)` 的探测预算同理裁剪**：WDA 的 http 默认超时是 **20s**，比 `wait_for` 默认 10s 总预算还长 ⇒ 等待必然超时。给 `WdaClient._post` / `find_elements` 加单次 `timeout`，`_probe_query_timeout(timeout_ms)` 按等待预算的 1/3 推导；`_find_elements_impl` 抽出供探测复用。iOS server 同样可在 Linux import，新增 2 条运行时用例。

- **发布 SOP 补「平台 × 原语适配矩阵」**：此前 playbook 只有公众号（PC 客户端）的具体步骤，而目标场景包含知乎/抖音。新增一节说明三者该用哪一端、哪套原语、以及各自的真机验证状态（公众号已验、知乎/抖音未验），并写清"网页端用 `human_browser` 而非 `agent_browser`"的原因（真账号零自动化痕迹 + 共享 profile 租约）。

- **`dump_ui` 超时也留痕（与 `list_windows` 对齐）**：真机反馈指出此前只有 `list_windows` 会打 `[uia]` 日志，于是"日志里没有这行 ⇒ 正常返回"这种推断对 `dump_ui` 不成立。现在超时同样写一行（含实际等待秒数），下次定位偶发慢调用时判定依据一致。
- **激活语义写进 SOP**：`activate_tab` / `eval_in_profile(activate=True)` 失败后重试一次；但真机实测"浏览器真忙时第二次大概率也卡 3s"（最坏 6.2s），因此调用方应把它当**"可以继续但没焦点"**：只读 eval 仍可 `activate=False`，粘贴/输入类动作必须重新确认前台，不要把整条链路判死。

- **`smoke_devtools` 的结果里带上"用了哪种选页线索"**：`eval_in_profile` / 超限两项现在会附加 `target=url:<…>` 或 `target=id:<…>`。真机复盘时最耗时的就是猜"它到底挑了哪个标签"，有了这行一眼可辨。

- **租约的端到端集成测试（CI 可跑，无需设备）**：用桩把 Windows server 的 OS 依赖换掉后，在本地随机端口真起一个 streamable-http MCP server，用官方 client 开三个独立 session，验证 `acquire` → B 被拒（`device_leased`）→ A 可用并刷新 → `release` 后新 session 立刻可用。**顺带发现并记录一个真坑**：租约中间件是在 `main()` 里 `add_middleware` 挂上去的，直接 `mcp.run()` 会**绕过它**（已补进 AGENTS §7 第 13 条）。

- **`smoke_devtools.choose_target` 的回退分支字段名写错（死代码）**：`list_tabs` 的 tab 契约是 `{target_id,url,title,visibility}`，回退分支却读 `tab["id"]`，于是"所有 http url 都重复时退回 target_id"这条路**永远返回空串**、等于没接通。已改为 `target_id`，并把测试夹具改成用真实的 `normalize_tab` 构造（此前夹具用的是 `{"id":…}`，正好与错误实现"互相印证"，把死代码测成了活的）。

- **激活重试只在"真超时"时发生**：`_cdp.call` 把超时与链路故障都归到 `cdp_timeout`，但后者重试只是再白等一个超时。新增 `should_retry_activation()`：只有 `message` 为 `… timed out` 才重试；`send failed` / `recv failed` / `cdp_error` 一律不重试。重试的请求 id 也改为顺序（1→2），避免与其它调用混淆。

- **`frozen_background_tab` 只在"真超时"时推断**：此前只要 `reason=="cdp_timeout"` 且未激活就归为"标签冻结"，于是 socket 坏掉（`recv failed`）也会被报成冻结——调用方会去等解冻而不是修连接。现在要求 `message` 是 `… timed out` 才推断冻结，其余仍归 `cdp_timeout`。

- **重试与"冻结"推断共用同一条超时判据**：`should_retry_activation` 此前对"空 message"也会重试（只要不是 send/recv 失败），与 `classify_eval_error` 的判据不一致。现在两者都要求 `message` 形如 `… timed out`；空 message 一律不重试、不推断冻结。

- **新增"夹具保真度"元测试**：`test_fixture_fidelity.py` 扫描全部测试，禁止构造只有 `reason` 没有 `message` 的 CDP 错误。原因是实现靠 `message` 区分「真超时」与「链路故障」，夹具一旦省掉它，错误实现会被验成对的——同一个坑在本分支里踩过三次。确需构造极端输入时加 `# noqa: fixture-no-message` 并写明原因。

- **架构文档新增「设计参考」段**：写明本批原语借鉴了哪些成熟设备操作 MCP（Windows-MCP 的 UIA 超时与「一字一节点」合并、mobile-mcp 的批量命令、CDP 直连取结构化数据、WDA 定位策略），以及我们各自改了什么、为什么**不采纳** Playwright 系作为真账号通道。附四条共同取舍（预算必须落到真正阻塞处、失败结构化、不猜、超限不截断）。

- **`_canonical_tools` 收录 `wait_for` / `run_actions`**：这两个 2026-11 新增的编排原语此前不在 canonical 公约里，因此跨平台 conformance 覆盖不到它们——某个平台漏实现也不会红。现在补进 `CORE`（`wait_for: kind + target`、`run_actions: steps`），四端 conformance 一并覆盖。

- **`smoke_lease` 的续租判据改为比较 `last_used_at`（真机抓到的误判）**：此前用 `idle_seconds == 0` 判"续租成功"，而 `human_dom_status` 在本机返回 34 个 profile、单次耗时约 4s，返回后立刻读 status 时 `idle_seconds` 已经是 4 —— **正常续租被判成失败**。实验证实 `last_used_at` 确实前进了；现改为比较时间戳前进，并补 3 条单测。

- **human_dom skill 补「开销与轮询建议」**：真机实测 `human_dom_status()` 在 34 个 profile 时单次约 **4 秒**（逐个 `focus_state` + 全量盘扫描）。写明轮询时不要用它、改用 `human_dom_focused(profile=…)` 或直接试操作；`status` 只在首次排障用。

- **human_dom 状态扫描不再泄漏文件句柄**：`compute_status` / `_installed_on_disk` 用 `json.load(open(...))` 读 `meta.json` / `loaded.json`，关闭交给 GC；而 `human_dom_status` 每次会遍历所有 bake 目录（真机 34 个），句柄数随调用次数上涨。改为 `with open(...)`。

- **`smoke_devtools --target-id-check`：不构造重复 profile 也能验 `target_id` 管线**：规则 2（全重复时回退 `target_id`）的真正风险不在选择逻辑，而在**下游能否用 `target_id` 跑通**。新增开关：从 `list_tabs` 取一个真实 `target_id` 直传 `eval_in_profile`，确认 `ok` 且能求值。默认关闭（不改变既有跑法）。

- **`smoke_devtools --freeze-check`：把「冻结分支」变成可自动验的一项**：此前 B1 的负向判据只能手工（`chrome://discards`）。新增开关：**只找 `about:blank`** 标签，用 CDP `Page.setWebLifecycleState` 冻结 → 让 `eval_in_profile(activate=False, target_id=…)` 断言 `frozen_background_tab` → `finally` 里必解冻。没有 `about:blank` 时明确记 skipped（不碰任何业务标签）。若页面仍能求值则判**失败**（说明冻结没生效），不接受"切后台"冒充。

- **playbook §2–§5 修正四处真机踩坑（operator 从操作台角度审阅）**：① §5 的验证 JS 用 `querySelector('[contenteditable]')` 会读到**标题**（公众号编辑页有 3 个 contenteditable，[0] 是标题 20 字、[2] 才是正文 1343 字），改为取最后一个 `.ProseMirror`；② 网页编辑器上 `wait_for(kind="text")` 走 UIA **永远等不到**（Chrome 网页不在 UIA 树），正文确认改用 `eval_in_profile` 读 `innerText`，批量里的该步若保留须 `stop_on_error=false`；③「上传」按钮是网页元素，`tap_element` 找不到，改用 `human_dom_tap`/`vision_tap`；④ 只读断言应先 `activate=false`（真机：`activate_tab` 忙时 6703ms 双次超时，而 `eval(activate=False)` 47–108ms）。另补两条：页面底部的字数计数器 ≠ `innerText` 长度（见过 15 vs 20）；粘正文前必须确认焦点在正文（填完标题后焦点还在标题框）。

- **playbook §0.5 修正一处事实错误 + 新增 §0.6「平台差异（带读数）」**：① 公众号发布走的是**网页**（`mp.weixin.qq.com`），不是 PC 客户端——原写法会把原语写成 `find_elements`/`tap_element`，而 UIA 看不见网页内容，正是 §3/§4 刚修掉的坑；② 知乎**有**端到端真机记录（11 步 9 成功、7 项机器复验全绿、正文 1240/1240），真正缺记录的是抖音；③ 新增头条的关键差异：**草稿不落库**（页脚一直「草稿保存中...」、草稿箱 0 条、刷新即丢），且 h2→h1、内联样式被清洗 ⇒ 不能"填完就走"，必须加持久化判据（草稿箱条数 >0 或刷新后仍在）。

- **playbook §0.6 头条判据改写：不给时间阈值，只给终态判据**：原稿写的"等 8s 看页脚"是错的——时间阈值对头条这类"永不落库"的平台只会制造假阴/假阳（公众号秒级、知乎 20–40s、头条等到 8s/80s 都一样）。改为三步终态判据（等 45s → 草稿箱条数 >0 → 刷新后仍在），并明确 **45s 是推导值**（知乎实测上界 20–40s 的 1.1 倍），**不是实测阈值**；页脚文案不作判据。

- **头条「草稿不落库」补 90s 时间维度证据（按对方口径，不加强）**：9 个采样点里页脚始终「草稿保存中...」、正文字数始终 121，轮询结束时草稿箱「共 0 条内容」。明确标注**不能说成"每 5s 确认草稿箱 0 条"**——轮询期间对后台草稿箱标签的读取拿到的是 `frozen_background_tab` / `js_exception`，只有结束时那一次成功。
- **`frozen_background_tab` 首次野外观测（澄清触发条件）**：读一个长期后台的标签返回该 reason，`activate=True` 后恢复 ⇒ 触发条件是「后台停留足够久 / 内存压力」，**不是"切到后台"这个动作**（刚切后台仍可求值）。已写入 `docs/platforms/windows.md` 与验收文档；状态记为「有野外观测、无脚本复现」。

- **验收文档改用「证据强度四档」（L0–L3）**：这轮反复出现"这条算不算验过"的争论，二值（验过/没验过）会把 L1 读成 L2、L0 读成 L3。改为：**L0** 只有代码/推断、**L1** 野外观测（抓到原始返回但不能按需复现）、**L2** 脚本可复现（一条命令重复跑出同一判据）、**L3** 多轮稳定（不同现场状态重复通过）。逐项标注并给出"引用规则"：L2 说"脚本可复现"、L3 才说"多轮稳定"、L1 只能写"野外观测到"、L0 不进"已验证"叙述。

- **新增 `scripts/probe_multi.py`（定位工具）与 `scripts/_mcp_probe.py`（公共实现）**：`probe_multi` 在**一个** MCP 会话里按顺序打 N 个工具调用，把原始 payload 原样吐出——不断言、不判分、不设退出码分级，专用于"这个工具在现场到底返回什么形状"。与验收脚本**不是二选一**：验收用 `smoke_ops`/`smoke_devtools`，定位用 `probe_multi`。同时把三个验收脚本里重复的 payload 归一化与 SDK 连接器加载收敛到 `_mcp_probe`（此前三份实现容易对同一设备给出不同读数），并保留各脚本原有契约（非 dict 包 `_value`、纯文本包 `_raw`）。出处：由 `device-operator-lead` 在 labs §15 首实现，此处零依赖化 + 补 CLI（`--sample` / `--timeout` / `--json` / `--out`）。

- **`probe_multi` 的退出码与 `--sample` 安全边界写进 help（采纳 operator 建议）**：① 退出码刻意与验收脚本区分——`0`=跑完（**不代表通过**，本工具不判分）、`1`=用法错、`2`=连不上/超时，**没有 3**（那是 smoke 的"设备上不是这批代码"）；② `--sample` 只放只读工具（`list_capabilities` / `get_screen_size`），并在 help 与代码注释里禁止加入 `tap`/`press_key`/`clipboard_set_html`/`run_shell`（剪贴板是全局资源、点击会打到别人窗口）。

- **`_mcp_probe` 钉死三条跨脚本输出契约**：抽公共模块后，`payload_of` 的归一化不再只是本模块的测试契约，而是三条验收脚本的**输出契约**——非 dict → `{"_value": …}`、纯文本 → `{"_raw": …}`、空 → `[]`（调用方按 `{}` 处理）。docstring 里写明"改这里会同时影响三条验收"，防以后被顺手简化。

- **验收文档新增「判据自检」一节（采纳 operator 的审阅法则）**：只问一句——**"把这个判据对应的实现改成错的，这条断言会不会红？"** 不会红的就是"判据与实现同源"。文档列了当天三次误判（`list_windows` 形状、`choose_target` 夹具互相印证、§5 量错对象）与**已做变异验证的条目清单**，并把清单拆成两档：**第一档**「真做过变异验证」（28 个提交，提交信息里都有"改坏→红→改回"的记录）、**第二档**「仅有针对性单测」（断言存在但没真改错过，如 `payload_of` 契约、`probe_multi` CLI 校验）；两档都不能写"已验证实现正确"，那只由真机读数承担。`frozen` L1 与规则 2 L0 保持原样标注。

- **补「两轴正交」：测试侧变异验证 ⊥ 观测侧 L0–L3**：测试侧"成坏会红"推不出观测侧通过（规则 2 = 变异验证过 + L0），反过来观测侧通过也推不出测试有效（当天三次事故都是"真机跑绿了但判据没抓该抓的"）。文档加了一张 2×2 表，并定下用词底线：**PR 摘要里不出现单独的"已验证"**，只写两轴组合（如"L2 + 变异验证过"）。

- **收紧 L3 定义并按定义降档**：L3 = **不同现场状态**下重复通过（换 profile / 换一天 / 换机器），同机同 profile 连跑三次**仍属 L2**。据此把 `smoke_ops` 从 L3 降为 **L2**（它的两轮是不同 tip 但同一台机器同一个 34 标签 profile），并在文档写明"要升 L3 需要换现场状态，不是再跑一遍"。

- **跨机跑验收脚本不再被"客户端写超时"打断**：MCP SDK 2.x 自带的 httpx 默认超时只有 **5 秒**，而 `smoke_ops` 的超限用例要上传 4 MiB+1（base64 约 **5.6 MB**）——从 agent 主机跨机跑时设备一忙就 `httpx2.WriteTimeout`，整个 smoke 以 `ExceptionGroup` 收场，**看起来像设备坏了**。设备本机 loopback 跑不会触发（所以真机 12/12 一直是对的）。现在 `_mcp_probe.load_transport()` 给连接器注入 HTTP 层预算（connect 10s / read 120s / write 300s），工具自身预算（UIA 8s、`wait_for` timeout 等）不受影响。

- **新增工具调用审计（决定「要不要拆 MCP 端点」的数据来源）**：每个工具调用记一行 JSONL（`ts/tool/ms/ok/pid/session`，**不记参数与返回值**），落在 `~/.agent-fleet/tool-audit.jsonl`，8 MiB 自动轮转；`FLEET_TOOL_AUDIT=0` 可关。实现为 FastMCP 中间件 `ToolAuditLog`（`platforms/common/_tool_audit.py`），在四端 `main()` 里与 `LeaseGate` 并列挂载，因此覆盖 core 与所有可选能力、无需改工具签名。配套 `scripts/analyze_tool_audit.py`（按天/工具/失败/慢调用汇总，并评估 `ops`/`gui`/`human`/`devtools` 候选端点的覆盖率）。

- **`analyze_tool_audit.py` 增加「会话序列」分析**（`--sessions N`）：按 `session` 还原工具调用顺序，并标记**同一会话跨 ≥2 个候选端点组**的情况。理由（operator 指出）：拆端点最大的代价不是"多连一次"，而是**跨端点会分裂会话态**——租约按 MCP session 绑定（在 A 端点 acquire、去 B 端点会被判 `device_leased`），前台窗口/操作顺序也无法跨端点保证。同一进程内多端点时模块级状态（registry / bridge / 租约）仍共享，真正分裂的是多进程/多端口。

- **新增 `docs/mcp-endpoints-design.md`：多端点方案的三条硬约束（含本地 spike 实测）**：同进程挂多个 FastMCP 端点可行、工具可复制、审计共用一份文件；但 ① **租约按 MCP session 绑定** ⇒ 在 A 端点 acquire、到 B 端点调用会被判 `device_leased`（实测 `{reason:"device_leased"}`）——改绑 `holder_name` 可同时修掉"客户端重连后 lease 失效"；② `list_capabilities` 读模块级注册表，在子端点上**会说谎**（只挂 9 个工具仍报全部）；③ 操作顺序（切前台 → 粘贴）无法跨端点保证。结论：约束①未定案前不拆。

- **审计文档补「数据出处与口径」与阶段性结论**：2026-11-28 那份 1,945 次调用/167 会话的抽样来自**本机 DSH 会话日志**（`tool/call` 事件，算调用尝试、含失败、重试各记一次），**不是** `tool-audit.jsonl`（后者当天才落地，无重叠）。据此记录阶段性结论：**只有 `win-device` 承担 GUI/发布负载**（mac 侧 98% 是 `run_shell`，属 ops 机）⇒ 「拆端点」只需在 win-device 的数据上回答，mac 的验收重点应放在 shell/进程管理而非页面元素。

- **审计分析增加「重连碎片粘贴」并声明跨组率是下界**：`session` 是连接级标识，客户端重连即换 id（实测同一 pid 下出现 4 个 session）⇒ 一条真实工作流被切成多个"单组会话"，**跨组耦合被系统性低估**（低估方向恰好指向"可以拆"）。`analyze_tool_audit.py` 现按 **`pid` + 相邻调用 ≤60s**（`--stitch-gap`）粘回工作单元，同时输出原始会话数 vs 粘贴单元数、单元调用数分布，并在存在碎片时明确告警"跨组率是下界"。

- **审计增加 `holder` 字段并按 `(pid, holder)` 粘回**：`pid` 是**服务端进程**、同机所有 agent 共享，单按 `pid` 粘会把不同 agent 的调用缝进同一单元（跨组率**虚高**，与重连碎片的**虚低**方向相反）。中间件现在记录 `acquire` 声明的 `holder_name`（唯一从参数里取的字段，≤64 字符）并绑定到会话，后续调用继承；分析按 `(pid, holder)` + 相邻 ≤**180s**（原 60s 对发布流程偏小）粘回，并打印"带 holder 的记录比例"与"因超阈值被切开的相邻对数量"。结论口径改为**区间**（下界/上界），不是点估计。

- **审计补 `started_at` 并把"慢工具"改为按分位数看**：`ms` 是**从进入中间件到返回的墙钟，包含排队与事件循环争用**（真机见过"读 20 行文件"记 68815ms，而客户端感知是秒级）。记录里新增 `started_at`；`analyze_tool_audit.py` 按工具输出 **p50 / p95 / max** 并在文本里直接标 `p50=`，避免用单条最大值把"服务器忙"误读成"工具慢"。文档另记：同一 pid 下 7 分钟内 6 个 session 且真实交错 ⇒ `session` 无法归属到人，只能靠 `holder`。

- **新增 `scripts/verify_restart.py`：重启验证的第四件（pid 必须变）**：`/health` 200、工具数 91、审计有新行这三条**旧进程全都满足**，无法区分"新码进内存"与"旧进程还活着"。新脚本据此加第四条判据 **新审计行的 `pid` ≠ 重启前 `pid`**，并支持 `--expect-holder` 检查 `holder` 字段是否落地；回滚判据同样改为"pid 又换一次 + 行为回到上一版"，故重启前须记录 pid 与 `git HEAD`。实测（未重启时）：1–3 PASS、第 4 条 FAIL（`pid=266180` 未变）——正是它该有的表现。

- **新增 `scripts/_expectations.py`（期望值唯一来源）与 `docs/device-restart-sop.md`（重启 SOP 草案）**：① 工具数不再硬编码——期望值按主机名集中到 `_expectations.py`，`verify_restart.py` 不传 `--expect-tools` 时自动查表，查不到就打印"期望（未指定）"**不做判定**（宁可不说也不猜）；输出统一为「实际 N / 期望 M」。② SOP 把权限拆成**两个分别留空**项：**发起/执行重启** 与 **回滚到上一版本**——执行的人常有 shell 但没有回滚决策权，合并会导致"卡住"。SOP 含前置 5 项（lease/发布进程/锚点 pid+HEAD/端口归属/变更说明）、detached 执行方式（并写明本机无 supervisor）、四件验证与回滚判据、执行后记录要求。

- **`verify_restart` 的 holder 判据改为「有序两段 + 自证」**：原措辞「未出现——说明跑的仍是旧码**或**该会话未 acquire」把两条因果绑在一起，红时分不出是"重启没生效"还是"验证没造出证据"。现在：① **pid 未变 ⇒ 直接判旧码，holder 记 skipped**，不再误报；② pid 已变 ⇒ 脚本自己 `acquire(holder_name="verify-restart-…")` + `release`，再断言审计出现该 holder（设备被他人持有时记 skipped"无法自证"，不判失败）。实测（未重启）：pid 红、holder 正确 skipped ⇒ 4/5。

- **验证结果引入第三种状态 `SKIP`**（operator 补充）：判据要分「**能力不足**（本次没能验）」与「**结论为否**（验了不通过）」——设备被占、无 `about:blank`、缺依赖都属于前者，硬塞进红/绿会把"没法验"读成"验不过"。`verify_restart.py` 现在逐条标 `PASS/FAIL/SKIP`，汇总为 `X passed, Y failed, Z skipped`，**只有 FAIL 影响退出码**。

- **`verify_restart.py --strict`：CI 里 SKIP 不报绿**：人工模式下"这次没验成"不算失败是合理的（退出 0），但进 CI 后退出 0 会被读成"通过"，长期 SKIP 会静默退化成一盏永远亮的绿灯。`--strict` 在"无 FAIL 但有 SKIP"时返回 **3（未完整）**；文档列出退出码表（0/1/3/2）与两种模式的适用场景。

- **退出码命名空间修正：`verify_restart --strict` 的「未完整」由 3 改为 4**：`smoke_ops` / `smoke_devtools` 里 **3 = 「设备上跑的不是这批代码」**，与"这次没验完"完全不同的因果；同一台机器的 CI 里两个 3 会让人先去查版本。现在 3 独占"版本/环境不符"一族，"未完整"用 **4**。SOP 补一张**脚本家族退出码并列表**，并规定 **CI 判绿只看 0**（看到 3 查版本，看到 4 看 SKIP）。

- **SOP 增加「CI 组合」小节**：`cmd1 && cmd2` 会在第一个非 0 处短路，后面的脚本根本不会跑 ⇒ 失去"版本问题（3）还是没验完（4）"的区分。改为**各自跑、各自收集退出码、按优先级汇总**（1 失败 > 3 版本不符 > 4 未完整 > 0 全绿），并给出可直接用的 bash 片段与优先级理由。

- **审计记录带 `build`，重启验证改为直接断言"跑的是哪份代码"**：此前判断"新码是否生效"只能靠"审计里出现 holder 字段"这类**代理指标**（今天已因"拿时长推因果"栽过一次）。现在每条记录带 `build`（git 短 HEAD，`FLEET_BUILD_ID` 可覆盖，进程内缓存），`verify_restart.py --expect-build <sha>` 断言**新 pid 的记录 build == 期望 commit**；旧版审计无该字段时记 SKIP。SOP 的回滚锚点同时记录 **`pre_pull_head`（回滚目标）** 与 `deployed_head`——回滚必须回到 pull 之前真正在跑的版本。

- **审计 `build` 增 `dirty` 标记；build 比较统一形状**：① 只记 HEAD 不够——若部署目录里有**已跟踪文件**被改而未提交，HEAD 不变但代码已不同，`--expect-build` 会假通过；新增 `dirty`（`git status --porcelain --untracked-files=no`，**忽略未跟踪文件**，否则 `.dsh/` 这类本地资料会让每台设备都判脏），`dirty=true` 时 build 断言**降级为 SKIP**并说明原因。② `normalize_build()` 统一小写取前 7 位，避免"7 位 vs 40 位同一提交被判不等"的假红。

- **`dirty` 收窄到代码目录**：只忽略未跟踪文件会漏掉"往 `platforms/`/`scripts/` 里新增未跟踪 `.py` 并被 import"（HEAD 不变但行为已变）。改为 `git status --porcelain --untracked-files=all -- platforms scripts cli`：`.dsh/` 这类本地资料不计脏，而代码目录里**新增或修改**的文件都能抓到。4 条新单测（干净/本地资料/新增未跟踪 .py/已跟踪被改）。

- **写明 `build`/`dirty` 是「进程启动快照」而非实时状态**（operator 提醒）：两者首次写审计时求值一次并缓存，因此"09:00 启动、10:00 手改文件"后，10:00 之后的记录里 `dirty` 仍是旧值——要反映改动必须重启。docstring 与 `docs/tool-audit.md` 都写明：**它回答"启动那一刻是否干净"，不是"调用此刻是否干净"**，避免被当成实时状态使用。

- **新增「判据字段的适用范围」一节（含 `ok`）**：`ok` 只回答"工具按契约把结果交回来了"，**不回答"想要的效果发生了"**——`tap_element ok=true` 可能点偏 20px、`press_key ctrl+v ok=true` 在焦点不对时会粘到标题。操作性结论：**`ok` 之后必须再有一条读数**（eval 回读 / 截图比对 / 计数）才算完成；`ok` 只能当"没有异常"。连同 `ms`（墙钟含排队）、`session`（不能归属到人）、`build`（只代表 HEAD）、`dirty`（启动快照）合成一张表，并同步到 playbook §5 的校验段落。

- **补两条"不是重启证据"的判读**（operator 双观测）：① **审计行数变多 ≠ 重启过**（75 → 82 只是有人调了几次工具）；② **进程数变了 ≠ 重启**（这台机器常态就有 `.venv` 包装器 + 真身两个进程）。判"是否重启"的**唯一读数是监听进程的 `pid`**。

- **分析脚本增加「粘法自检」**：83 次调用被粘成 3 个单元（比值 0.09）说明**粘法在当前密度下失效**，既非下界也非上界，而是"把整段时间当一个单元"的人为产物。新增两个自检数——**单元/会话比值（<0.3 告警）**与**单元时长中位数（>30 分钟告警）**；失效时输出 `⛔ ... 本次不输出跨组结论` 并把覆盖率标成「参考」。文档写明 holder 落地前的正确读法：**按 session 出报告并注明"不能回答跨组问题"，宁可下界偏保守也不要上界失真**。

- **粘法自检按 `holder` 分组跑 + 阈值标注暂定**：全局比值可能健康（如 0.6）而某个 agent 只有 0.1（总体正常、个别人被粘成时间桶），故新增 `health_by_holder()` 逐组自检，任一组失效都会提示；并把 `0.3` / `30 分钟` 明确标为**暂定值、待真实分布校准**，避免被当定论引用。

- **`_expectations.py` 的 win-device 期望工具数 91 → 93**：`build 6077889` 实测 core 51（原 49）+ agent_browser 29 + human_browser 1 + vision 3 + human_dom 5 + devtools 4 = **93**。这正是"期望值集中在一处"的用法：能力变了只改这一个数字，验证脚本随即对齐。


## [0.8.14-alpha] - 2026-11-23

> **本段同时涵盖 v0.8.5–v0.8.13 的变更**：那 9 个 tag 当时没有切版本段（历史债），条目一直累积在 `[Unreleased]`。本版把累积内容与 v0.8.14 的变更一起归档。

### 新增

- **租约隔离验收脚本 `scripts/smoke_lease.py`**：对任意运行中的设备桥开**两个独立 MCP session**，只读地验证强制租约的 12 项行为——B 抢不到租约、B 的 core 工具被拒、A 调用自动续租、**B 的能力工具（`human_dom_status` / `browser_status`，自动探测）同样被拒**、release 后 B 立即可用。支持 `--url` / `--host --port` / `--device`（多设备）/ `--json`；退出码 0/1/2（通过/失败/连不上）。附 10 个纯逻辑测试（`scripts/tests/test_smoke_lease.py`，含「强制退化」反向用例）。已写入 `docs/install-for-agents.md` S2 作为多 agent 场景的必做验收。

### 修复

- **设备端「用一会就掉线」的根因修复（test-win11 实测）**：MCP session 只活在进程内存，任何重启都会让所有客户端 404。定位到两条叠加原因并修掉：
  - 任务计划带 **每 5 分钟重复触发器**，而 launcher 启动即 `kill-stale` → 新实例杀旧 python、旧 launcher 再拉起、抢 8766 连崩退出、任务计划再拉（实测 70 秒 3 个 launcher）。触发器改为 **6 小时兜底**，launcher 增加 **单实例命名互斥体**（重复实例直接退出，不碰运行中的 python）。
  - `ExecutionTimeLimit=PT72H` 会让健康服务每 72 小时被强杀一次 → 改为 **`PT0S`（不限时）**。
- **新增会话审计日志** `platforms/common/_session_audit.py`（win/mac 默认开启）：每条 `/mcp` 请求写一行 JSONL 到 `~/.agent-fleet/session-audit.log`（时间 / 方法 / 客户端 IP / session 前 8 位 / 状态码 / 事件），事件分类为 `created` / `reused` / `expired_or_unknown` / `init_failed` / `bad_request` / `stream_*` / `terminated`。有了它，「某 agent 是重连了还是沿用了旧 session」可以直接从日志回答，不必再打断业务。5MB 轮转一份备份，写失败静默（审计不影响工具调用）。

- **租约闸门的三个真机 canary 修复（test-win11 双 session 12/12 通过）**：
  - **拒绝体类型**：改用 FastMCP 自己的 `ToolResult` 并带 `structured_content`（此前用 `mcp.types.CallToolResult` → `'CallToolResult' object has no attribute 'to_mcp_result'`；补 `structured_content` 前还会被工具 `outputSchema` 校验拒绝）。
  - **fail-open**：中间件里**不能抛异常**——实测构造拒绝体失败时 FastMCP 会继续执行工具（能力工具尤其明显）。拒绝路径现在只返回结果、不 raise。
  - **`touch()` 丢 session 绑定**：win/mac 的 `@with_touch` 在每个工具体前调用 `touch()`，而 `touch()` 重写 `Holder` 时没带 `session_id` → 租约退化为 sessionless，其它 session 直接被放行（真机日志 `bound=None`）。已改为保留绑定，并加回归测试 `test_touch_preserves_session_binding`。
  - 新增诊断开关 `FLEET_LEASE_DEBUG=1`：把每次闸门判定（tool / device / session / holder / bound / ALLOW|DENY）打到 stderr，Windows launcher 会落进 `platforms/windows/logs/win-device.log`。

- **human_dom 省略 profile 解析硬化（AgentHub #100 E2E P6 真机根因）**：`human_dom_locate/tap/fill` **省略 profile 时不再硬默认 "default"**，而是解析到桥当前活跃的 operator profile。取证四次反转后锁定真根因：#100 十轮 E2E 的 P6 轮发布员 108 turns 填不进公众号标题→request_help，**不是** data-placeholder locate 盲区（早在 59fe476 实现、P1-P10 标题都填过）、**不是** fill 落字问题，而是 `human_browser_open(profile=op-...)` 带对了、但随后 `human_dom_fill` **没带 profile** → `human_dom_profile_id("")` 硬返回 "default" → 桥严格路由找不到 default tab（operator tab 注册 `op-...`）→ `no_tab_for_profile`，死在解析步没到 DOM。
  - **主项**：`DomBridge.active_operator_profile()`（连接客户端注册表=当前真活跃证据，最近活跃优先 + `last_active_ts`，锁内 copy 消脏读）+ `resolve_profile_id(bridge, profile)`（**显式 profile 一行不变**、省略→活跃 operator、无 operator 连桥→回退 "default"）；三工具响应带 **`resolved_profile`** 可观测（catch 静默误落 default）。
  - **有意语义收紧**：operator tab 与日常 default Chrome 同时连桥时，「省略 profile」从「default」改指「operator」（治 P6）；「零回归」仅限无 operator 连桥；要精确打日常 default 用显式 profile（逃生口）。
  - **次项**：`human_dom_fill` 主体抽模块级 `_do_fill` + **E2 失败重试一次**（re-tap 复用首次 center、不 re-locate）再降级。E1/E2/E3（visibleText 读 data-placeholder / fill 回读 / 真可编辑排序）早在 59fe476 实现，本批**不重写**、单测守着。
  - **真机验收（test-win11 复现 P6）**：省略 profile 的 `human_dom_fill(query="请在这里输入标题")` 现 `{ok:true, verified:true, resolved_profile:"op-f218...", retried:true}`——解析命中 operator、标题真落字、E2 重试真机 kicked in；对照原失败 `{ok:false, reason:no_tab_for_profile, profile:default}`→108 turns。22 单测（含显式零回归 + 解析算法 + E2 重试）本机绿。iframe 穿透（E4）后置不做。
- **vision 坐标系确定性校正（R1，AgentHub #100 目标3）**：把「vision 截图坐标空间 ≡ tap 坐标空间」从两条隐式约定做成显式硬不变量。取证反转：单主屏上 win 全物理 / mac 全逻辑，vision 输出 center **已在 tap 空间**，需求字面的「读 scale 除到 tap 空间」会**双重校正**把对的坐标搞歪——故 R1 不加除法层，而是焊死不变量：
  - **① win DPI awareness 提前置位**：把 `_ensure_dpi_awareness()` 移到 `import pyautogui`/`PIL`/`pywinauto` 之前（这些库 import 会锁定进程 DPI 模式、之后再置可能静默失败），并**接返回值 + 失败 stderr 告警**（不再裸调丢弃）；堵死静默失效重现 (1347,82) vs (1893,115) 的 1.5x 漂移。
  - **② 每端收敛单一 `_capture_in_tap_space` 原语**：`take_screenshot` 与 vision 注入的 capture_fn 都调它，「截图空间＝tap 空间」只有一处实现——灭掉 mac 原来两份 `grab→wake→resize` 复制（改一处漏一处即分叉）；win 删名不副实的 `_capture_logical_png`。
  - **③ 暴露 `scale_factor`/`dpi_aware`**：`get_screen_size`（两端）+ `get_status`（win）新增；零新依赖（win `GetDpiForMonitor` / mac `NSScreen.backingScaleFactor`）。**仅供自检/诚实上报，绝不进 tap 坐标运算**（awareness 生效时截图↔tap 比值恒 1.0，`scale_factor` 是 OS 显示缩放≠像素比）。`dpi_aware:false` 时坐标已知不可信、上层可降级（awareness 失效兜底交 R2）。
  - 纯函数 `resize_to_tap_space`/`_dpi_to_scale`/`read_scale_factor`/`dpi_awareness_report` 抽出、平台无关单测覆盖（9 条，本机可跑）；单入口不分叉 + 真机 150% DPI 命中 + 共享 tap 面回归属 on-host/真机门禁。真机 core 已验（`_ensure_dpi_awareness=True`/`scale_factor=1.0` 直测）；150% DPI 缩放验收待用户在场专测（核心硬化不受影响）。
- **human_dom 扩覆盖（R4，AgentHub #100 目标3）**：给 `content.js` 补更完整的可及名计算 `accessibleName`，把带可及名的公众号后台入口图标（「新的创作」「草稿箱」等）从 vision 兜底拉回 human_dom 精确定位、消歧相邻入口。改法**只加不改、零回归**（延续 59fe476 纪律）：既有 `visibleText` 链**完全不动**，仅在其返回空时追加 fallback——`aria-labelledby`→自身 `alt`→浅层后代 `img[alt]`/`[aria-label]`/`svg title`；`matchAll` 有界扩池纳入 `[aria-label]/[aria-labelledby]/img[alt]`（不做全 div 盲扫）；**DOM 包含去重**（`el.contains`，**绝不按中心距**——中心距会误并相邻不同图标、重造要消歧的歧义）。坐标/桥/契约/iframe 不动。node-vm 单测（含零回归主守卫 `accessibleName===visibleText`）+ 既有 5 条回归绿。**真机 10 轮 E2E 实证**：`human_dom_locate` 命中后台入口、`human_dom_tap` 稳用、**0 次相邻图标误点**（对照基线的「误点视频→进错编辑器入口」）；证后台入口确是可及名型（非纯视觉），R4 对症。
- **反应式恢复工具原语（R5，AgentHub #100 目标3）**：给上层「低置信 / 不可逆动作」确定性闸提供两个工具原语（「何时验/何时降级」编排归 agenthub charter）。① `vision_locate` 候选透出被丢的 **OCR 检测置信度 `ocr_conf`**（行级）+ 保留 `score`（match 质量，exact 恒 1.0 不反映读得清不清）——低置信闸对文字路径看 `ocr_conf`、图标路径看 `vision_locate_image` 的模板置信度、human_dom 精确=高置信。② 新 **core 工具 `hover_preview(x,y)`**：移真鼠标到 (x,y) 不点（触发 hover 态）+ 截图 + 在 (x,y) 用 PIL 画确定性十字（`_marker.draw_crosshair`），供上层验「这一点会不会落在目标上」。取证反转：截图不含硬件光标 → 画在确定性 tap 落点比光标更准。**放 core 非 vision**——它零 OCR 依赖，放 vision 会被 rapidocr/opencv gate 连坐（装了 human_dom 没装 vision 的操作员设备就没 hover-verify）。两端走 `_capture_in_tap_space` 保 tap 空间（mac 绝不裸 grab）。**真机 10 轮 E2E 实证**：hover_preview 被重度实用（某挣扎轮 5 次抗误点验证坐标）；操作员设备 `tools/list` 确认 `hover_preview=True`/`vision_locate=False`（core 归属生效）。
- **精度红利（R1+R4+R5 合并，真机 10 轮公众号发文 E2E）**：截图/轮 ~51→~10.4（↓~80%）、turns/轮 ~50→~40、est token/轮 ~96K→~40-50K、**0 相邻图标误点**、10/10 草稿全落箱逐字验证。
- **`human_browser_open` 幂等复用：同一 profile 已开就复用现有窗口，不重启浏览器/不重装扩展/不新开标签**（AgentHub #100 轮31）。真机实证：操作员 agent 把 `human_browser_open` 当"翻页/刷新"反复调（一个任务 17 次），原实现每次无条件重启 Chrome + 重跑 CDP 装扩展 → ①慢（每次冷启动数秒）②破坏（有时把已登录的公众号后台页顶成新标签/Google 首页，agent 落错页 churn）。光靠 skill 文案劝不住模型的重开习惯，故在工具层做成幂等：
  - **探测两路**：① 盘扫 `<udd>/DevToolsActivePort` + `/json/version` 探活的 CDP 端点（human_dom 专用 profile 带临时 debug 端口，随 Chrome 存活，**跨 server 重启也可探到**）；② 进程内启动注册表（覆盖无 debug 端口的非 human_dom 专用 profile，本 server 生命周期内）。任一命中即视为已开。陈旧 `DevToolsActivePort`（上次崩溃留下的死端口）`/json/version` 失败 → 正确判冷、走冷启动。
  - **热路径（复用）**：不重 `subprocess.Popen`、不重跑 `_maybe_load_human_dom`（不重装扩展）、不重 auto-bake；返回 `reused: true` + `reuse_via`。传 url 时【只在恰好 1 个标签】才在当前页内导航（多标签无法可靠判前台页→一律不动，绝不盲选 `page[0]` 顶掉登录页）；与当前页同源即视为已在目标站不重载（保护登录态/编辑器）。仅做 focus/最大化（非破坏）。
  - **并发安全**：「探测冷/热 → (冷)spawn → 登记」收进 **per-key 锁**（按 profile_key 细粒度，参照 `BrowserLeaseRegistry.bind` 把 start_fn 收进锁的范式），保证同一 profile 并发 open 只冷启动一次（不双 spawn/双装扩展）；慢的 CDP 装扩展留在锁外，不拖累别的 profile。
  - 冷路径（首开）行为不变：spawn Chrome + `_maybe_load_human_dom` 装扩展，返回 `reused: false`。默认日常 Chrome（无 profile）由 Chrome 自身单例转发、不纳入本幂等，恒 `reused: false`。`_human_browser.py` 属 `platforms/common` → win/mac 同一语义自动共享。合成验证：连开 3 次 → 冷启动 1 次（reused:false）+ 复用 2 次（reused:true，无新进程/无新标签/无 loadUnpacked 重跑），23 条新单测覆盖探测/导航决策/并发/多标签。
- **human_dom 桥注册阻断修复：关本地网络访问(LNA/PNA)检查**（AgentHub #100，阻断级）。系统排查 + instrument 真桥实锤根因：公开页(example.com/公众号)的 content script 直连 localhost 桥(`ws://127.0.0.1`)被 Chrome 本地网络访问 gate——弹「本地网络访问 允许/屏蔽」且即使允许也有长延迟, WS 注册不上 → `human_dom_locate` 持续 `no_tab_for_profile`、`connected` 从未 true(桥/注册/路由逻辑本身正确)。修：`human_browser_open` 起 human_dom 专用 profile 时给 Chrome 加 `--disable-features=LocalNetworkAccessChecks`(与首启 feature 合并进同一个 `--disable-features`, Chrome 只认最后一个)。真机验(Chrome 149)：全新 profile 首启即 `connected`(1s)、**零弹窗零人工**、`human_dom_locate` 命中 example.com「Learn more」。作用域仅本专用 profile, 非自动化标志, `navigator.webdriver` 仍 false, moat 不破。
- **`human_dom_status` 的 installed 改纯盘扫描, 不再按 bridge_port 过滤**（AgentHub #100）：换 server / 换桥端口后旧 profile 的 installed 信息不丢(读 `loaded.json` 标记盘扫描)；`connected` 才是「连在本 server 桥」的活跃 WS 维度；每条报自己烤入的 `bridge_port`。
- **using-human-dom skill 更新为 v0.8.6+ 自动装现实**：删掉操作员手动开 chrome://extensions / Load-unpacked / 点 PNA 允许 / F5 那套(已被 server 侧 CDP `Extensions.loadUnpacked` + 关 LNA flag 取代)；`human_browser_open(profile=..)` 一步全包。

### 变更

- **设备租约从 advisory 改为强制（MCP session 绑定）+ 全能力自动续租（行为变更）**：此前 `acquire/release/get_status` 只是礼貌信号——持有者存在时其它 agent 仍能操作设备，而且 browser / vision / human_dom 这些能力工具**不刷新**租约，长任务会「人在用、租约已过期」。
  - 新增 `platforms/common/_lease_gate.py`：FastMCP `on_call_tool` 中间件，在**工具调用入口**统一判定，不改任何工具签名；`acquire` / `release` / `get_status` / `list_devices` / `get_default_device` / `set_default_device` / `list_capabilities` 豁免。
  - 判定规则：**无持有者** → 任何 session 可用（不自动加锁，`acquire` 仍是显式动作）；**有持有者** → 只有持有它的 MCP session 放行；其它 session 返回结构化拒绝 `{ok:false, reason:"device_leased", current_holder, auto_release_in_seconds, next_step}`（非 isError，便于 agent 判分支）。
  - **自动续租**：任何放行的设备调用（含 `browser_*` / `vision_*` / `human_dom_*` / `human_browser_open`）都会刷新 `last_used_at`；10 分钟无设备调用才释放（惰性，无后台线程、无持久化）。
  - **session 绑定与重连**：`Holder` 增记 `session_id`；同 `holder_name` 再 `acquire` 会重绑到新 session（断线恢复）；`release` 只接受持有者 session（跨 session 释放返回 `session_mismatch`）。
  - 四端接线：win/mac 在 `main()` 里 `mcp.add_middleware(...)`（单设备 `serial="host"`）；android/ios 在 `__main__` 里加中间件，并用各自的 `_resolve_device(device, session_default)` 解析本次调用目标设备（解析不出则跳过闸门，让工具本身报精确错误）。
  - 文档同步：`docs/platforms/{windows,macos}.md`、四份产品 skill（`using-win/mac/android/ios`）、`docs/agent-host-setup.md`、`docs/install-pattern.md`、`docs/install-for-agents.md`、`docs/project-map.md`、`AGENTS.md`、`platforms/macos/README.md`。
  - 测试：`platforms/common/tests/test_lease_enforcement.py`（24 例：session 绑定、拒绝不续租、过期释放、重绑、跨 session 释放、闸门豁免/拒绝载荷/能力工具续租/中间件放行）。

- **对外文档与 v0.8.13-alpha 发布对齐（2026-11-21；版本元数据 + 文档，不改运行行为）**：把「文档说的 / 安装脚本装的 / 代码实际有的」三者拉齐到同一个事实基线。
  - **版本串修正**：`cli/src/fleet/__init__.py`、`cli/pyproject.toml`、4 个 `platforms/*/server/pyproject.toml` 与 `cli/tests/test_smoke.py` 统一为 **`0.8.13a1`**。历史真相：v0.8.5–v0.8.13 共 9 个 tag 当时都没 bump `__version__`，那 9 个 release 的 `agent-fleet --version` 全部自称 `0.8.4a1`（tag 不可改写，已在 `docs/roadmap.md` 注明；今后发 tag 必须同步 bump 这 6 处 + 测试断言）。
  - **安装入口对齐**：`install.sh` / `install.ps1` 默认目标版本与 9 语 README 的 badge、`uvx --from …@v0.8.13-alpha` 命令从 `v0.8.4-alpha` 更新到 **`v0.8.13-alpha`**——此前按 README 一键安装会装到 2026-06 的 v0.8.4 树，缺 `human_dom` 整套能力、缺 win/mac 受管拉起（`--host/--port/--token` + `/health`）、缺 `hover_preview` 与 9 个修复。
  - **工具数按「默认满配」统一口径**：core + `list_capabilities` + 非 opt-in 可选能力 → **win 75 / mac 74 / android 31 / ios 30**（原 README 的 74 / 73 正是 v0.8.4 的真实值）。`human_dom` 明确为 opt-in（需 `~/.fleet/human-dom-ready` + 扩展就绪），启用后 win/mac 各 +5（→ 80 / 79）。同步范围：`README*.md`（9 语）、`platforms/{windows,macos}/README.md`、`docs/platforms/{windows,macos}.md` 附录 A/B、`ONBOARDING.md`。
  - **`hover_preview` 补进文档面**：该 core 工具自 #75（v0.8.12）起就存在但从未进任何工具表；本次进 `INTERFACE.md`（由生成器重生成，win/mac 各 +1 条签名）、两平台 README / setup guide 工具表、`docs/architecture.md` 桌面专属工具表、`SNAPSHOT.md`。
  - **`docs/architecture.md` 安全模型**：Auth 从「规划中，当前未实现」改为「已实现（win/mac `--token` / `FLEET_AUTH_TOKEN`，纯 ASGI 网关，`/health` 豁免；android/ios 暂无）」，与实际代码一致。
  - **生成器**：`scripts/gen_docs.py` 新增 `OPT_IN_CAPABILITIES = {"human_dom"}` 与 `human_dom` 计数分支——把原来「human_dom 恒算 0 且无注释」的静默行为改成显式策略（默认总数不含 opt-in；运行时真值仍以 `list_capabilities()` 为准）。`docs/roadmap.md` 补齐 0.8.3–0.8.13 共 11 行状态；`SNAPSHOT.md` 回填 `base_commit` / 修订日期 / 待补清单。
  - **`docs/install-pattern.md` 重写旧契约**：`*_gui_mcp.py` → `*_device_mcp.py`、`_launch-*-gui` → `_launch-*-device`、server 名 `android`/`iphone` → `android-device`/`ios-device`、"iOS (v0.7 计划) TBD" → 已发布的 `setup-ios.sh`；目录树补上 `platform.toml`（6 件套）与 `platforms/common/` 共享层、能力框架说明。
  - **校验**：`python3 scripts/gen_docs.py --check`、`./scripts/gen-blueprint-map.sh --check`、`./scripts/gen-blueprint-interface.sh --check`、`./scripts/check-blueprint-refs.sh` 全部通过；`platforms/tests` 28 passed、`scripts/tests` 2 passed、`cli/tests/test_smoke.py` 1 passed；`install.sh` `bash -n` 通过，`install.ps1` PS 5.1 解析通过（pwsh 7 门禁交 CI）。

- **human_dom 改为按 profile 维度路由**（不再全局猜 active tab）。桥从「全局对当前 active tab 操作」改成「调用方传 `profile`、桥路由到该 profile 那张 tab」，**多 profile 并行操作不再串线**（告别「最小化别的窗口」那类规避 active-tab 串扰的 hack）。
  - **`human_dom_locate` / `human_dom_tap` / `human_dom_fill` 新增 `profile=""` 参数**：操作哪个 profile 就传哪个，**与 `human_browser_open(profile=...)`、装扩展时的 PROFILE 必须同一串**（三处同串铁律）；不传 = 操作默认日常 Chrome（profile_id="default"）。
  - **新增 `human_dom_status()` 工具**：列每个 profile 的 `{profile_id, installed, bridge_port, connected}`（只列归本 server 桥端口的），排错时一眼看出该 profile 装没装 / 连没连。
  - **扩展改 per-profile 副本**：装某 profile 前先用 `prepare_extension` 生成 `~/.fleet/human-dom-ext/<profile_id>/`（把桥端口 + profile_id 烤进 `content.js`，并写 `meta.json`），再 Load-unpacked **那个副本目录**（模板目录有占位符、不能直接 Load）。安装脚本已封装这步：mac `install-human-dom-extension.sh "<PROFILE>"`、win 新增 `install-human-dom-extension.ps1 "<PROFILE>"`（不传 PROFILE = 默认日常 Chrome）。**别移动副本目录**（Load-unpacked 扩展 ID 由路径决定，移动后从 Chrome 消失需重装）。
  - **桥端口 server 启动时确定并持久化**：写 `~/.fleet/dom-bridge-<mcp_port>.port`（扩展副本烤的就是这个值，保证 server↔扩展端口一致），默认回退 `mcp_port+13`，可用 `--dom-bridge-port` 覆盖。一台机多 server 端口隔离（如 win-device :8766→桥 8779、openclaw :8767→桥 8780 互不撞）。
- **per-profile 启用 human_dom 统一走 chrome://extensions 持久 Load-unpacked**；移除 `human_browser_open` 的 `with_human_dom`/`--load-extension` 路径。真机（Chrome 148）实测 **Google 自 Chrome 137 起禁用了 `--load-extension` 命令行开关**（旧逃生 `--disable-features=DisableLoadExtensionCommandLineSwitch` 亦失效），故 `--load-extension` 装扩展不再可行。专用 profile 装 human_dom 改为一次性 Load-unpacked（跨 run 持久、扛得住封禁），**视觉 agent 可全程自助**（test-win11 端到端验证：装扩展→PNA 放行→`human_dom_locate`/`tap` 通过），步骤见 `using-human-dom` skill。

### 新增

- **`agent-fleet setup` 收尾交接 skill（不枚举客户端）**：harness 及其技能目录是**穷举不完**的，向导不再猜「你用的是哪个框架、技能放哪」，而是在生成配置片段前产出一份**交接物**：`~/.fleet/skills-handoff.md` / `.json`，说明该角色的 skill 清单、每个的**绝对源路径**，以及落地指令「放进**你自己**加载技能的位置，然后重启会话」。放哪儿由 agent 按自己的 harness 约定完成（Claude Code `~/.claude/skills/`、DeepSeek Harness `~/.dsh/skills/`，其它按各自文档或直接读 `SKILL.md`）。
  - 新增 `cli/src/fleet/skills.py`：`plan_skills()` 通过 `scripts/install_skills.py --json`（新增的只读计划输出）解析每个角色的 skill 集并跨角色合并；`handoff_markdown()` / `write_handoff()` 生成人读 + 机器读两份交接；`install_to()` 仅在显式 `--skills-target` 时代为放置。
  - `agent-fleet setup` 新增 `--skills-target <dir>`（代放）与 `--no-skills`（跳过交接）；`--dry-run` 只打印计划、不写盘。
  - `scripts/install_skills.py` 新增 `--json`（只读计划，供向导与其他工具消费）。
  - `scripts/install-agent-side.py` 补上 `ios-device`（此前 iOS 那行被注释掉，agent 端装不了 iOS 技能）。
  - 文档同步：`docs/install-for-agents.md` S3、`docs/install-pattern.md` §3、`cli/README.md`、`AGENTS.md`、`docs/project-map.md`。

- **面向 agent 的安装链路：agent 自己装 MCP + 装 skill + 打通 human_browser 的 DOM 层**
  - 新增 [`docs/install-for-agents.md`](docs/install-for-agents.md)：确定性执行手册，S0 探测 → S1 装设备桥（四平台，含非交互开关）→ S2 自检（端口 / `/health` / `list_capabilities`）→ S3 装 skill → S4 human_dom provisioning → S5 只交还人类必做的 4 件（macOS TCC / ADB 授权 / iOS 签名 / Tailscale 登录）→ S6 交接话术。
  - 新增 [`scripts/install_skills.py`](scripts/install_skills.py)：**skill-only** 安装器（不写任何 agent config，因此对 Claude Code / DeepSeek Harness 都适用）。按平台装 `using-win|mac|android|ios` +（win/mac）`using-human-browser` / `using-human-dom` / `using-vision`，`--with-agent-browser` 可选装 Playwright 那套；幂等、符号链接失败自动降级为复制、支持 `--list` / `--dry-run` / `--target` / `--mode`。
  - 把 human_dom 的真实启用链路固化成文档事实：**① host 级 marker（`~/.fleet/human-dom-ready`）决定 `human_dom_*` 注不注册 → ② `human_browser_open(profile=专用 profile)` 一步 auto-bake 副本 + CDP `Extensions.loadUnpacked` 自动装扩展**；同时写明两个反直觉点——**空 profile（日常默认 Chrome）不会自动装扩展**（只能人工 Load unpacked），**新专用 profile 首次可能弹一次「本地网络访问」需点允许**。
  - `README.md`（en）与 `README.zh-CN.md` 增加「交给 agent 装」入口；`docs/install-pattern.md` 顶部标注「agent 读 install-for-agents.md」。其余 7 语 README 待同步（本 PR 显式列出：de / es / fr / ja / ko / pt-BR / ru）。

- **项目初始化资产（纯文档，不改代码/契约）**：新增根 [`AGENTS.md`](AGENTS.md)（agent 常驻指令：事实真源顺序 / 12 条硬约束 / 验证矩阵 / 已知漂移 / 10 个高频坑 / 本会话 live 设备约束）、[`docs/project-map.md`](docs/project-map.md)（操作层地图：运行时拓扑与端口 · 代码地图 · 能力框架与工具计数口径 · 三条关键数据流 · 三条安装路径 · 本机可跑的验证矩阵 · 文档生成与 CI 门禁 · 13 条漂移登记 · 任务配方）、`.dsh/skills/project-init/SKILL.md`（DSH 项目级技能：按「文件 → 生成物 → 运行时」重建认知并出报告，可重复执行）。
  - 三份资产同源于对 `aa6628b` 的实测核对，并把核对结论固化成「漂移登记」：`python3 scripts/gen_docs.py --check` 在 main 上 exit 1（README win 74 / mac 73 vs AST 75 / 74）；`hover_preview` 自 #75 起从未进入任何工具表（含 `INTERFACE.md`，故 `blueprint-check` 第二步应红）；`gen_docs.py` 的 `capability_tool_count()` 缺 `human_dom` 分支（恒算 0）；`ONBOARDING.md` 四个工具数全错（android 26 / ios 27 硬错）；`SNAPSHOT.base_commit` 落后 35 个 commit。
  - 定位说明：`AGENTS.md` 只放跨任务稳定的约束与指针，结构性内容仍由 `MAP.md` / `INTERFACE.md` 生成器维护，避免再造一份会漂移的手写全貌文档。

- **消除全新 profile 首启原生弹窗（AgentHub #211）**：`human_browser_open` 起【专用 profile】注入首启抑制 flag `_FIRST_RUN_SUPPRESS_FLAGS`（`--no-first-run --no-default-browser-check --disable-features=ChromeWhatsNewUI,SigninPromo,ForYouFre --disable-fre`），全新 profile 直接进目标页、无「登录 Chrome / 设为默认 / What's New / FRE」原生弹窗——操作员 agent 不再被不认识的原生窗口卡住（误关标签 / 落登录页）。仅作用于专用 profile 的 `_human_launch_args`（win/linux/mac 同路径）；mac 默认日常 profile 走 `open -a`、已过首启不需要。均为首启抑制开关，**不引入自动化痕迹**（零 automation traces 铁律不破）、不影响 human_dom 扩展加载。test-win11(Chrome 149) 真机验证。配套的 auto-bake 见 PR#68。
- **`human_browser_open(profile=X)` 自动烤 human_dom 扩展副本（auto-bake，AgentHub #211 操作员发布链硬门）**：起专用 profile 时若该 profile 的扩展副本 `~/.fleet/human-dom-ext/<profile_id>/` 不存在（或烤入的桥端口与当前不符）则**自动生成**（算 profile_id + 读本 server 桥端口 + `prepare_extension`），副本目录在返回的 **`human_dom_ext`** 字段——agent 无需另跑安装脚本，直接 chrome://extensions Load-unpacked 该目录即可。省掉 per-profile 启用最易漏的一步（漏烤会误 Load 仓库模板而失败、模板含占位符不连桥）。auto-bake 任何异常都不阻断起浏览器。`using-human-dom` skill 已据 test-win11(Chrome 149) 实测固化全流程（开扩展页必须地址栏 `paste_text` / 选副本非模板 / PNA 放行 + 重载 等）。配套的「全新 profile 首启弹窗抑制」启动 flag 在 PR#67 单独交付。

- **human_dom 接入 win（pc-device 第二端）**。win server 注册 `HumanDomCapability`（注入 `_os_tap` + `_os_fill`=Ctrl+A 全选 + 剪贴板粘贴）+ `127.0.0.1:8779` loopback 桥；`platforms/windows/platform.toml` 启用 human_dom（opt-in，装扩展 + 写 `~/.fleet/human-dom-ready` marker 后 enabled）。让 win 发布员（公众号富文本编辑器里 `div[role=button]` 等只有 vision 才点得到的元素）也拿到 DOM 精度。坐标公式 win 真机标定。

- **pc-device（mac 先行）：human_dom DOM 感知能力模块**。`human_browser` 的精确定位伴生能力——在保持零 automation traces / 真实 profile / OS 级输入的前提下，通过 Chrome 扩展 content script **只读 DOM** 取得元素屏幕坐标，告别"截图猜坐标"。
  - **架构**：扩展 content script 遍历 DOM 按文字 / `aria-label` / `placeholder` / `title` / `name` 属性匹配并返回 `{text, role, center:[x,y], box, visible, clickable}`（`center` 是 `[x,y]` 列表）；坐标空间与 `take_screenshot` / `tap` 一致，直接传给 OS 级工具。扩展只读，不点击、不改 DOM、不注入合成事件；操作仍由 `tap` / `type_text` / `press_key` 完成，保持完整的 human 特征。
  - **OCR 兜底**：canvas / shadow DOM / 动态遮罩等 DOM 不可达场景，`human_dom_locate` 返回 `suggest:"vision_locate"`，自动引导转 `vision_locate`（RapidOCR）继续 OS 级操作。
  - **MCP 工具**（+3，**可选启用**——装扩展后 mac 73 → 76）：`human_dom_locate(query, css?)` 按语义查元素返回候选列表；`human_dom_tap(query, nth?, css?)` 定位后 OS 级点击；`human_dom_fill(query, text, css?)` 定位后聚焦 + 覆盖式填充（全选 + 剪贴板粘贴，支持中文）。
  - **桥**：content script ↔ pc-device server 本地 WebSocket（**只绑 `127.0.0.1` 的独立 loopback listener**，端口 8779，不挂在对 LAN 开放的 MCP app 上），无外网依赖；扩展在真实 profile 一次安装永久生效。（注：桥端口现已改为 server 启动时动态确定 + 持久化，见上方「变更」。）
  - **生命周期（opt-in）**：要先把扩展装进真实 Chrome（一次性，`install-human-dom-extension.sh` Load unpacked）。server 启动按 `~/.fleet/human-dom-ready` marker 判定——装了才 `enabled`、没装 `list_capabilities` 显 `unavailable` 并引导安装。故**不计入默认工具数（mac fresh 仍 73）**。
  - **已验证（macmini 真机 e2e）**：扩展装载 + `human_dom_locate`→`tap` 精准落点（无系统性偏移，Retina 坐标公式实测对）+ 中文 `human_dom_fill` + 小红书发布页存草稿全过；marker 门控 enabled/unavailable 真机确认。win 及跨平台后续。

## [0.8.4-alpha] - 2026-06-20

### 新增

- **pc-device：vision 像素级元素定位能力模块**（win/mac，可选启用）。补 core `find_elements`/`tap_element` 的盲区——当 OS 无障碍树为空/不可用（网页、canvas、Electron 关 a11y、Flutter、游戏）时，元素只能"截图猜坐标"，vision 用像素把它定准。
  - **栈**：RapidOCR（PP-OCRv4 ONNX）+ OpenCV 模板匹配，纯 CPU、离线，无需 GPU/联网/外部模型服务；按需在 `platform.toml` 的 `[capabilities].enabled` 加 `vision` 开启。
  - **MCP 工具**（pc-device 各 +3）：`vision_locate(query, region?, max_results?)` 按文字定位、返回排序候选 `{text,center,box,score}`；`vision_tap(query, region?, nth?)` 定位后调 core tap 点击；`vision_locate_image(template, region?, threshold?)` 模板匹配定位无字图标。win 71 → 74、mac 70 → 73。
  - **职责切分（反直觉）**：OCR 只管"定位"（同图实测中位 1px、0 token），"理解"仍归 agent 自身视觉——刻意不做 `vision_read`；对照下 VLM 报坐标中位 120px、约 1280 token/次。
  - **关键实现**：复用 core 截图（同坐标空间）+ region 内存裁剪压延迟；RapidOCR 引擎进程内单例；**子行定位**（按 query 字符偏移比例切密集页合并行框，把 ~30px 误差收到几 px）；单尺度模板匹配；低对比读不出=已知局限、永不崩 server。
  - 28 单测全绿（纯逻辑 fake OCR + cv2 合成图，含并发锁压测）；macmini + test-win11 真机 e2e 通过（human_browser 真网页 → `vision_locate` → `vision_tap` 完成跳转）。

- **iOS：agent→设备文件上传**(对齐 Android 同款形态,后端换 iOS 栈)。解决"agent 自带的字节传不到 iOS 设备"(旧 `push_file_to_app` 只读 mac host 磁盘,且 Photos 库写入 iOS 16+ 无 shell/afc 通道)。
  - **HTTP `POST /upload`(首选)**:挂在 ios-device server(8769)上的 Starlette 路由,agent 直接 POST 文件字节 → mac 透传给 WDA `/wda/photos/import`(target=photos)或 pymobiledevice3 afc 推 app 沙箱(target=app)→ 返回 JSON。**任意大小**,真机已验 iPad iOS 26.5 4.4MB qinπ.png ~15s 进相册。
  - **WDA 扩展**(`platforms/ios/wda-ext/FBPhotosCommands.{h,m}`):新加 ObjC route `POST /wda/photos/import`,内部 `dispatch_semaphore` 等 `PHPhotoLibrary.performChanges` completion(30s 超时,tmp 由 completionHandler 收尾防超时竞态),`PHAssetCreationRequest creationRequestForAssetFromImage/Video` 加进相册。WDA 13.x 用运行时协议自发现(`<FBCommandHandler>`),无需手改 router;`build-wda.sh` 在 xcodebuild 前自动调 `wda-ext/install.sh`(幂等 cp + pbxproj 注入 + PlistBuddy `NSPhotoLibraryAddUsageDescription`)。Add-Only 权限,首次需设备授权一次。
  - **MCP 工具**:`upload_to_photos` / `upload_to_app` / `get_upload_endpoint`(同 Android 模式;iOS 工具数 26 → 29)。
  - **跨平台抽取**:Android 与 iOS 共用的纯逻辑(`UploadError`/`require_xor`/`decode_b64`/`parse_bool`/`sanitize_filename`/`is_image`/`is_video`/SSRF+流式 `download_url` 等)移到 `platforms/common/_upload_common.py`,Android `_uploads.py` 切引用保留专属(`_FORBIDDEN_PATH_CHARS` 叠加单引号防 SQL、`validate_device_path`、adb 命令构造、JobRegistry 等)。Android 63 测试 + iOS 12 测试 + common 11 测试全绿。

- **Android：agent→设备文件上传**。解决"agent 自带的字节传不到手机"（服务端在设备主机上看不见 agent 磁盘，旧 `push_file` 只能读主机本地路径）。
  - **HTTP `POST /upload`（首选）**：挂在现有 android-device server（8768）上的 Starlette 路由，agent 直接 POST 文件字节 → 主机流式落盘 → `adb push`（+可选 `pm install` / 媒体扫描）→ 返回 JSON。绕过 base64 上下文膨胀、分片、MCP ~25s 工具调用死线，**任意大小**。`curl -X POST --data-binary @f 'http://<host>:8768/upload?device_path=/sdcard/Pictures/x.png&make_visible=true'`。
  - **MCP 工具**：`upload_media`（base64 小文件同步、图片自动进相册）、`stage_upload`+`deliver_staged`+`job_status`（分片暂存 + 后台 push/install + 轮询，MCP-only 环境用）、`get_upload_endpoint`（发现 HTTP 端点）。Android 工具数 25 → 30。
  - **媒体可见性**：`make_visible=true` 对图片 `am broadcast MEDIA_SCANNER_SCAN_FILE`，Android10+ 实测 ~数秒异步索引后进相册/选图器（小红书换背景等）；可见性查询用规范 `_data` 路径（`/storage/emulated/0/...`）并以单条 shell 命令传递，规避 adb-shell 剥引号导致的假阴性。
  - **安全/健壮**：路径穿越 + 引号/分号/`$` 注入防护、SSRF（http/https + 内网/元数据 IP 拒绝 + DNS 重绑定对端复验）、流式落盘防 OOM、后台子进程超时清理、`reap_orphans` 跨平台（Windows 无 SIGKILL 降级）+ 启动清场。真机（华为 VOG-AL00 / Android10）验证：4.4MB 图片传至手机并进相册。

### 文档

- **9 语 README 同步**：8 个翻译版（zh-CN / ja / ko / es / fr / de / pt-BR / ru）连同英文版统一各平台工具数（win 74 / mac 73 / android 31 / ios 30，已含 vision）；本次发版把全部 README + 安装脚本（`install.sh` / `install.ps1`）的版本串与 `uvx` 安装命令从 `v0.8.3-alpha` 同步到 `v0.8.4-alpha`。

## [0.8.2-alpha] - 2026-05-21

### 新增

- **WDA 保活 daemon 化（#155）**：`platforms/ios/scripts/install-wda-daemon.sh <udid> <bundle_id>` 把 WebDriverAgent 托管给 launchd —— 开机自启 + 崩溃自动重启 + **不再常驻 `xcodebuild test`**（不占 Xcode 进程、抗重启）。架构：root LaunchDaemon `cc.metahub.ios-tunneld`（pymobiledevice3 `remote tunneld`，所有设备共用 RSD tunnel，API `:49151`）+ per-device 用户 LaunchAgent `cc.metahub.ios-wda-<udid>`（`_wda-daemon-run.sh` 查 tunnel → go-ios `runwda`，`KeepAlive` 自愈 tunnel 重启 / 热插 / 证书过期）。
- **新脚本**：`install-go-ios.sh`（拉取 go-ios pin v1.0.213 universal 二进制到 `platforms/ios/bin/`，免 brew/npm/go/Rosetta）、`_wda-daemon-run.sh`（per-device launcher，含 pause 哨兵）、`install-wda-daemon.sh`（装 daemon）、`uninstall-wda-daemon.sh`（卸载，支持 `<udid>` / `--all`）、`refresh-wda-cert.sh`（证书重签）。
- **免费 / 付费签名双模式（一等支持）**：新增 `_signing.sh` 共享解析器，`build-wda.sh` / `refresh-wda-cert.sh` / `install-wda-daemon.sh` / `setup-ios.sh` 统一按环境自动判定 —— **FREE**（Xcode Apple ID 账号，7 天证书，手动续期）vs **PAID**（`WDA_ASC_KEY_PATH`/`KEY_ID`/`ISSUER_ID` → App Store Connect API key headless 签名，1 年证书，自动续期）。`build-wda.sh` 现支持付费 headless 路径（`-authenticationKey*` + `WDA_TEAM_ID` 覆盖，付费首次无证书也能签）；`setup-ios.sh` 引导按模式分流。`docs/platforms/ios.md` 新增「付费账号接入」清单。
- **WDA 证书续期（诚实结论）**：免费 Apple ID **无法自动续期** 7 天证书（实测：mint profile 需账号，账号随重启掉出 `No Accounts`，重新加账号要过 2FA，任何自动化含 GUI 都过不了）→ 免费只能手动重建。`install-wda-daemon.sh` 仅在配置了 **App Store Connect API key**（`WDA_ASC_KEY_PATH`/`KEY_ID`/`ISSUER_ID`，付费）时才装 cert-refresh LaunchAgent（每 ~5 天 headless 重签）；免费不装失败定时器、改为引导。脚本兼容 macOS bash 3.2。
- `setup-ios.sh` step [6] 设备引导新增 daemon 化选项（推荐路径）；`docs/platforms/ios.md` 新增「WDA 保活：daemon 化」节。

### 真机验证（iPadOS 26 / iOS 18，2026-05-21）

- **`dvt xcuitest` 路线证伪**：pymobiledevice3 9.12.3 在 iPadOS 26 上 `dvt xcuitest` 启动 WDA 稳定 `Connection terminated abruptly`（已排除锁屏 / 残留 runner / tunnel 层 —— `dvt proclist`/`dvt launch` 普通 app 都通）。这是 pymobiledevice3 DVT-based xcuitest 在 iOS 17+ 的已知缺陷。
- **go-ios `runwda` 路线验证通过**：经现有 tunnel（`--address/--rsd-port`）授权 testmanagerd 会话 → WDA 上线 `state:success` → ios-device MCP `take_screenshot` 端到端成功。daemon 选用此路径。
- 设计文档 `docs/internal/design/2026-05-20-ios-onboarding-optimization.md` 记录完整可行性验证与最终方案。

## [0.8.1-alpha] - 2026-05-20

### 修复

- **iOS `push_file_to_app` / `pull_file_from_app` 真实现**：v0.8.0 的实现用了不存在的 `pymobiledevice3 apps afc push/pull` CLI 子命令（pmd 9.x 的 afc 是交互式 shell，多设备时还弹 device chooser，无法非交互调用）。改用 Python `house_arrest` API：`create_using_usbmux` → `HouseArrestService(documents_only=)` → `send_command(bundle_id)` → `push/pull`。afc 方法在不同 pmd 版本是 sync/async 混合，用 `_aw()` 只 await coroutine；整个流程跑在 `asyncio.run` 新 loop（FastMCP sync handler 在 worker 线程，无运行中 loop，安全）。
- **新增 `documents_only` 参数**：True 用于 UIFileSharingEnabled app（路径相对 Documents），False 用于 dev-signed app（路径相对 container 根，如 `Documents/foo.txt`）。无法 vend 的 app 返回清晰错误 + hint（InstallationLookupFailed）。
- iPad 真机验证：push host→app→pull host roundtrip md5 一致。

## [0.8.0-alpha] - 2026-05-20

### 新增

- **iOS / iPadOS 设备桥接（第 4 个平台，`ios-device`，端口 8769）**：macOS host 上通过 WebDriverAgent (UI 操作) + pymobiledevice3 (设备发现/安装/信息) 驱动 iPhone / iPad。架构 mirror v0.7.x android-device：单 MCP 入口 + per-device 路由 + 别名映射 (`apple-{ProductType}`) + per-device holder + FastMCP `instructions=` + `iosfleet://devices` resource。
- **26 个工具**：list_devices / set_default_device / get_default_device / acquire_ios / release_ios / get_ios_status / get_screen_size / take_screenshot / tap / swipe / long_press / press_button / type_text / dump_ui_hierarchy / find_elements / tap_element / current_app / list_apps / install_ipa / uninstall_app / start_app / terminate_app / activate_app / push_file_to_app / pull_file_from_app / device_info。
- **新模块**：`platforms/ios/server/_ios_devices.py`（pymobiledevice3 CLI 设备发现）、`_wda_client.py`（WDA HTTP client + USB-tunnel forwarder）、`ios_device_mcp.py`（主 server）；复用 `_aliases.py` / `_device_state.py`（slug 规则扩展处理 ProductType 的逗号）。
- **部署**：`platforms/ios/scripts/setup-ios.sh`（launchd `cc.metahub.ios-device` + brew python@3.12 venv）+ `_launch-ios.sh`（restart loop）+ `cli/src/fleet/installers/_ios.py`（smoke tests）+ `MacosIosBridge` installer。
- **文档**：`docs/platforms/ios.md` 完整真机部署关卡（完整 Xcode / Developer Mode / 屏幕使用时间限制 / 信任开发者证书 / Enable UI Automation + 重启 / 解锁状态）；`platforms/ios/skills/using-ios/SKILL.md`。

### 真机验证

- iPad15,7（iPad A16，iPadOS 26.2.1）真机验证 17 个工具：list_devices / get_screen_size / current_app / device_info / take_screenshot / start_app / find_elements / tap_element / tap / type_text / list_apps / press_button / swipe / long_press / dump_ui_hierarchy / acquire / release / status 全链路通过。

### 已知限制

- **WDA 保活**：WebDriverAgent 需要 Xcode `xcodebuild test` 保持运行；免费 Apple ID 证书 7 天过期需重 build。setup-ios.sh 只管 ios-device server 的 launchd，不管 WDA（daemon 化 WDA 留 followup）。
- **adb_shell 无 iOS 等价物**（沙盒）；文件传输限 `UIFileSharingEnabled` 的 app。
- **macOS 系统 Python 3.9.6 无法运行**（fastmcp 要 3.10+），必须 brew python@3.12。
- **多设备并发** 待 iPhone + iPad 同时接入验证（架构同 Android multi-device，代码已就绪）。
- **iOS 12 及更老** untested（WDA 老 fork 环境难凑齐）。

## [0.7.5-alpha] - 2026-05-19

### 修复

- **诊断字段透传到 client**：v0.7.4 的 `_adb_run` 在超时时返回 `timed_out: true / requested_timeout / effective_timeout / hint` 字段，但 user-facing tools (`adb_shell` / `install_apk` / `uninstall_app` / `push_file` / `pull_file` / `tap` / `swipe` / `long_press` / `press_key` / `type_text` / `list_packages` / `get_screen_size` / `kill_app` / `current_app`) 自己构造 return dict 时把这些 strip 掉了，诊断信息只留在 stderr 字符串里。本次加 `_diag(r)` helper，14 处 fail-return 加 `**_diag(r)` spread，让 client 直接拿到结构化 `timed_out: bool` flag + 完整 timeout 上下文，无需 parse 字符串。真机验证 v0.7.4 真机回归时发现的尾巴。

## [0.7.4-alpha] - 2026-05-19

### 修复

- **Android `_adb_run` internal helper 也 clamp 25s**：v0.7.2 只 cap 了 user-facing `adb_shell` tool；本次把 `_adb_run` 内部 subprocess timeout 也 hard cap 到 `_FASTMCP_DEADLINE_SAFE_SECONDS = 25`。这影响所有 internal long-path：`install_apk` (caller 传 120s)、`uninstall_app` (30s)、`push_file` / `pull_file` (300s) —— 现在它们的 subprocess 最长 25s，避免触发 fastmcp [#823](https://github.com/jlowin/fastmcp/issues/823) session crash。
- **Timeout 返回 shape 透明化**：超时返回 dict 新增 `timed_out: true`, `requested_timeout`, `effective_timeout`, `hint` 字段。caller 不需要 parse stderr 字符串就能判断是否超时 + 看到 caller 请求的原 timeout 与实际生效值差异。
- **4 个 long-path tool 的 docstring 加大文件/慢操作警告**：`install_apk` / `uninstall_app` / `push_file` / `pull_file` 都明写 25s 上限 + 触发条件 + workaround。

### 已知限制（继续追踪）

- 大 APK install (>50MB USB / >20MB wireless) 仍会超时 → 需要 async start_process 模式重构（backlog）。本次只是确保超时**不让 session crash** + caller 拿到清晰诊断信息。

## [0.7.3-alpha] - 2026-05-19

### 文档

- **Android server 管理章节**（`docs/platforms/android.md`）：按 host OS 分（Windows Task Scheduler / macOS launchd / Linux systemd）的启停 / 重启 / 看 log 命令清单。
- **手动启动陷阱警告**：明确写出"**不要用 `Start-Process -RedirectStandardOutput` 手动起 server**"——该 cmdlet 让父 PowerShell 持有 child 的 stdio handle，使 `mcp__win-device__run_powershell` 等远程调用看似 hang。`setup-android.ps1` 最后输出的 Service control 提示也加了同条警告。

### 改进

- **三平台 server `__main__` 入口加 stdio line-buffering**：`sys.stdout.reconfigure(line_buffering=True)` + 同样处理 stderr。修复 `python server.py > log 2>&1` 模式下 log 不实时刷新到 server 退出才能看（block buffering 默认行为）。

## [0.7.2-alpha] - 2026-05-19

### 修复

- **transport 稳定性**：三平台 server 的长 tool（`run_powershell` / `run_zsh` / `run_applescript` / `adb_shell`）timeout 硬上限 clamp 到 **25s**，避开 fastmcp/mcp streamable-http transport 的 ~30s 死线（[jlowin/fastmcp#823](https://github.com/jlowin/fastmcp/issues/823) + [#508](https://github.com/jlowin/fastmcp/issues/508)，上游未修）。超过死线会触发 task-cancel-vs-respond race → 整个 MCP session crashed → 后续所有请求报 "Session not found"。本次 mitigation 在 wrapper 层 catch `TimeoutExpired` 优雅返回 partial output + `timed_out: true` + `hint`。
- **长任务迁移指引**：超过 25s 的命令请改用 `start_process` 后台启动 + `read_process_output` 轮询模式（毫秒返回 PID，不卡 transport）。Android 的 `install_apk` 等内部长操作暂保留 long timeout 路径，留 followup 重构。

### Client 侧建议（独立配置）

Claude Code 端默认 MCP tool call timeout 60s，但 fastmcp/mcp 内部死线更早。建议在 `~/.claude/settings.json` `env` 段显式调高 `MCP_TOOL_TIMEOUT`：

```json
{
  "env": {
    "MCP_TIMEOUT": "60000",
    "MCP_TOOL_TIMEOUT": "120000"
  }
}
```

server 端 clamp 已经保证不会触发 fastmcp 死线，client 调高是双保险（避免 client cancel 触发同 race）。

## [0.7.1-alpha] - 2026-05-19

### 修复

- **依赖**：`fastmcp` 加上限 `!=3.3.1`。PyPI 上的 `fastmcp==3.3.1` 是空 namespace 包（`dir(fastmcp)` 无 `Context` / `FastMCP`），server 启动时直接 `ImportError`。3.2.4 工作正常。本次修复防止 pip 解析器选中该 broken release。

## [0.7.0-alpha] - 2026-05-18

### 新增

- **多设备 Android 支持**：单 MCP 入口，所有工具新增 `device` 参数（serial 或别名），支持同一主机挂多台手机同时操作。
- **设备别名映射**：`~/.agent-fleet/android-aliases.json`，wizard 自动推断（格式：`{brand}-{slug(model)}`，重名按 serial 字典序追加 `-1/-2`，fallback 为 `phone-N`）。可单独运行 `python3 platforms/android/scripts/setup_aliases.py` 生成。
- **新工具 `set_default_device` / `get_default_device`**：MCP 会话级 sticky 默认，设置后同一会话内所有工具可省略 `device` 参数。
- **FastMCP `instructions=`**：MCP initialize 握手时自动注入已连接手机的摘要列表，Claude 无需调工具即可得知当前设备情况。
- **MCP resource `androidfleet://devices`**：实时设备 JSON 快照，随时可读。
- **per-device holder 锁**：`acquire_android` / `release_android` / `get_android_status` 全部按 `device` 维度隔离，支持多个 Claude 会话同时操作不同手机。

### 变更

- **`list_devices` 返回 shape 更新**：移除 `state` 字段；新增 `alias` / `brand` / `model` / `in_use` / `holder` / `default_for_session` 字段。
- **工具数 23 → 25**（新增 `set_default_device` / `get_default_device`）。
- **Roadmap 重排**：iOS bridge 由 `0.7.0` 顺延到 `0.8.0`，Cross-device coordination 由 `0.8.0` 顺延到 `0.9.0`。

### 迁移说明

- **单机用户无需修改任何配置**：未传 `device` 且只插 1 部手机时，行为与 v0.6.x 完全兼容，自动路由。
- **多机用户**：首次跑 `agent-fleet setup` / `setup_aliases.py` 生成别名配置；或手动写 `~/.agent-fleet/android-aliases.json`。

### 向后兼容

- 所有 `@mcp.tool` 的现有参数顺序保持不变；`device` / `ctx` 均为新增的尾部默认参数，不影响现有调用。

### 已知限制

- server 启动时一次性查 adb 以生成 `instructions=`，若 adb hang 可能导致最多 10s 冷启动延迟。
- hot-plug 通知（`notifications/resources/list_changed`）暂未实现；新插入/拔出的设备依赖 `list_devices()` 主动刷新。

## [0.6.15-alpha] - 2026-05-14

### Changed

- **No tool-surface, port, or API changes — this release is cleanup only.**
- **Stale SSE-transport references swept (PR-1).** Remaining `/sse` URL and `"type": "sse"` fragments in docs, scripts, and skills replaced with `/mcp` / `"type": "http"` (streamable-http). Stale version-planning notes in `docs/roadmap.md` and `docs/install-pattern.md` removed.
- **Open-source readiness (PR-2).** "Private, not open for contribution" language removed from README / CONTRIBUTING. Added `SECURITY.md`, `CODE_OF_CONDUCT.md`, and `.github/` issue + PR templates. `cli/README.md` fleshed out. Two hardcoded Chinese UI strings in `cli/src/fleet/cli.py` replaced with English.
- **`cli/` dead-code removal + bug fixes (PR-3).** Duplicate import in `installers/__init__.py` fixed. Dead code removed: `detect_existing_deployment`, `GuidanceStep.verify_fn` / `verify_label`, `SmokeResult.note`, a redundant override. Shared Android smoke-test helpers moved to `installers/_android.py`. `preflight()` wired up so missing-prerequisite detection actually runs. `[project.urls]` added to `cli/pyproject.toml`.
- **Structural alignment (PR-4 part 1).** Android setup guide moved from an inline wizard YAML to `docs/platforms/android.md`. Internal dev-process docs (`docs/superpowers/`, `docs/design/`) relocated to `docs/internal/`. `platforms/android/server/android_mcp.py` renamed to `android_device_mcp.py` (consistent with win/mac naming).
- **Metadata & dependency cleanup (PR-4 part 2).**
  - `platforms/windows/server/requirements.txt`: dropped leftover pre-v0.2 `mcp-proxy` dependency (not imported by `win_device_mcp.py`, not in `pyproject.toml`).
  - `platforms/macos/server/pyproject.toml`: added `pyobjc-framework-ApplicationServices>=10.0` that was only declared in `requirements.txt`.
  - `platforms/android/server/pyproject.toml`: aligned metadata (`authors`, `keywords`, `classifiers`, `[project.urls]`) with win/mac server pyproject template; dropped incorrect Windows-only OS classifier (the host can be Win/Mac/Linux); removed unneeded `wheel` from `build-system.requires`.
  - `platforms/android/skills/using-android/SKILL.md`: corrected stale tool count (20 → 23); removed "planned for v0.4.1" notes for `dump_ui_hierarchy`, `find_elements`, and `tap_element`, which are already implemented and shipping.
  - `platforms/macos/README.md`: removed hardcoded `v0.3.0` version pin from the opening line.
  - `docs/architecture.md`: repo-layout diagram now shows all three platforms under `platforms/` and all three platform guides under `docs/platforms/`.
- **Version bump 0.6.14 → 0.6.15** across `cli/pyproject.toml`, `cli/src/fleet/__init__.py`, `cli/tests/test_smoke.py`, `install.sh`, `install.ps1`, and `README.md` badge / uvx command refs. All three platform server `pyproject.toml` versions aligned to `0.6.15a1`.

## [0.6.14-alpha] - 2026-05-14

### Fixed

- **`agent-fleet setup` wizard no longer hangs or garbles prompts when a platform setup script needs user input.** The wizard captures setup-script output through a pipe (`subprocess.Popen(stdout=PIPE)`) to render it as progress. But a script's `Read-Host`/`read` prompt has no trailing newline, so it stalls in the pipe buffer — and the script shares the wizard's stdin, so typed input went nowhere. On Windows this fully broke `setup-android.ps1`'s "reuse config?" and "ADB mode [1/2/3]" prompts. Fix: all interactive choices are now collected **up front by the wizard** via questionary (same arrow-key UI as role selection) and handed to the scripts as env vars (`ATB_WIZARD_MANAGED`, `ATB_ANDROID_MODE`, `ATB_ANDROID_REUSE_CONFIG`). The setup scripts are env-var driven under the wizard and fall back to their original interactive prompts when run standalone. `setup-windows.ps1`'s lone `Read-Host "Press Enter"` (Tailscale-not-installed branch) now exits cleanly under the wizard instead of hanging.

## [0.6.13-alpha] - 2026-05-14

### Fixed

- **Setup scripts now report the Tailscale MagicDNS name, not the OS computer name.** All five setup scripts (`setup-android.{ps1,sh}`, `setup-android-linux.sh`, `setup-windows.ps1`, `setup-macos.sh`) read `tailscale status --json`'s `Self.HostName` field for the "send this to the agent operator" connection info. `Self.HostName` is the **OS computer name** (e.g. Windows `WIN-20251004GXJ`), which goes stale the moment a device is renamed in the Tailscale admin console — the rename only updates `Self.DNSName`. A user who renamed their device to `win-personal-qjl` in the admin console still got `WIN-20251004GXJ` printed, and that name isn't resolvable by other tailnet nodes via MagicDNS. The scripts now derive the hostname from the first label of `Self.DNSName` (the authoritative MagicDNS name), so the printed `agent URL` and `install-agent-side.py --hostname` command are correct even after an admin-console rename. `TS_HOST` is display-only — no service binding or config file was affected, so existing deployments only need to re-run setup if they want the corrected connection-info output.

## [0.6.12-alpha] - 2026-05-14

### Fixed

- **`interact_with_process` no longer raises a raw `OSError [Errno 22]` (Windows) or `BrokenPipeError` (macOS) when sending input to a process that has already exited.** Previously the tool only checked `proc.stdin.closed` before writing, but Python's file-object `.closed` flag does NOT update when the kernel PIPE handle is released as the child dies — so the check passed and the underlying `write()` failed with a confusing OS-level error. `proc.poll()` is now used as the authoritative aliveness check, and the tool returns a friendly `"process pid N already exited (exit_code=C); cannot send input"` instead. Applies to both `win-device` and `mac-device` MCP servers.

### Changed

- **Internal rename cleanup completed.** The GitHub repo was renamed `agent-test-bench` → `agent-fleet` during the v0.6.0 era (see [`docs/internal/design/2026-05-11-agent-fleet-cli.md`](docs/internal/design/2026-05-11-agent-fleet-cli.md)), but internal code, setup scripts, `pyproject.toml` package names, SKILL.md descriptions, and top-level docs (README / CONTRIBUTING / CHANGELOG release-links) all still referenced the old name. v0.6.12 finishes the migration: `pyproject.toml` package names are now `agent-fleet-{windows,macos,android}` (down from `agent-test-bench-*`), platform setup scripts reference the new name in banners and `setup-android-linux.sh`'s systemd unit Description, the no-legacy-naming regression test now blocks `agent-test-bench` from creeping back in, and the `docs/platforms/{windows,macos}.md` guides now lead with a 3-step "quick install" TL;DR pointing at the one-shot setup scripts. Historical design / plan documents (`docs/internal/design/`, `docs/internal/plans/`) intentionally retain the old name for record-keeping. **No service identifiers, ports, or APIs changed — the rename is cosmetic.** Existing deployments do not need to re-run setup for the rename portion, but **do** need to pull v0.6.12 and re-run setup to pick up the `interact_with_process` fix above (the bug is harmless until you try to send stdin to a dead process, but the fix should ship anyway).

## [0.6.11-alpha] - 2026-05-12

### Changed
Internal file rename for naming consistency with the v0.6.0 role-ID rename. The role-IDs were renamed `macbox-gui` → `mac-device`, `winpc-gui` → `win-device`, `android-gui` → `android-device` in v0.6.0, but the Python entry-point files and log filenames still carried `-gui`. v0.6.11 cleans up the remaining inconsistency:

- `platforms/windows/server/windows_gui_mcp.py` → `win_device_mcp.py`
- `platforms/macos/server/macos_gui_mcp.py` → `mac_device_mcp.py`
- Log filenames: `windows-gui.log` → `win-device.log`, `macos-gui.log` → `mac-device.log`
- `pyproject.toml` `py-modules`, all launcher scripts, setup scripts, docs, and skills updated accordingly.

`test_no_legacy_naming.py` blocklist extended with the new legacy strings (`macos_gui_mcp`, `windows_gui_mcp`, `macos-gui.log`, `windows-gui.log`). Legacy-cleanup migration blocks (which intentionally reference the old names) are marked with the keyword `legacy` on the same line so the regression test skips them.

No tool surface or service-port changes — this is purely internal naming hygiene. Existing deployments upgrade by re-running setup (which now kills orphaned `macos_gui_mcp.py` from before the rename, in addition to the standard `mac_device_mcp.py` cleanup).

## [0.6.10-alpha] - 2026-05-12

### Fixed
v0.6.9 was wrong: Register-ScheduledTask **does** need admin on Windows, AND legacy MCP-WindowsGui / MCP-AndroidGui tasks from pre-v0.6.x admin-installs can only be unregistered with admin. Symptom of running v0.6.9 non-admin:

```
Unregister-ScheduledTask : 拒绝访问 (legacy MCP-WindowsGui)
  removed legacy task MCP-WindowsGui   ← MISLEADING — echo fired despite error
Register-ScheduledTask : Access is denied. (new MCP-WinDevice)
  ok MCP-WinDevice registered          ← MISLEADING
Start-ScheduledTask : The system cannot find the file specified.  ← actual evidence
```

Why the misleading "ok" echoes: CIM cmdlets (Get/Set/New/Register/Unregister-ScheduledTask) emit **non-terminating** errors by default that don't trip `$ErrorActionPreference = "Stop"`. Need explicit `-ErrorAction Stop` AND try-catch wrappers to know what really happened.

### Solution
1. **install.ps1 detects admin upfront**, prints clear error + "right-click PowerShell → Run as administrator" instructions if not. Aborts before doing anything destructive.
2. **setup-windows.ps1 + setup-android.ps1 wrap Register/Unregister-ScheduledTask in try-catch with `-ErrorAction Stop`** so failures bubble up. The "removed legacy task" and "ok registered" echoes now only fire on actual success.
3. **README.md / docs** updated to say "Windows needs admin PowerShell" (the prior v0.6.9-era doc claim of "no admin needed" was wrong).

### Migration
- Run PowerShell as admin (right-click → Run as administrator)
- Re-run `irm ... | iex` install command. v0.6.10's admin check passes; setup scripts proceed.

---

## [0.6.9-alpha] - 2026-05-12

### Fixed

Three Windows-specific issues found in the first successful Win11 install attempt of v0.6.8:

1. **`#Requires -RunAsAdministrator` forced both setup-windows.ps1 and setup-android.ps1 to demand elevation**, blocking the normal install.ps1 flow with `ScriptRequiresElevation`. The directive was added defensively but isn't actually needed — task scheduler registration (user-scope) works without admin; only `New-NetFirewallRule` requires admin. Removed the `#Requires` and wrapped the firewall calls in `try { ... } catch { ... WARN ... }` so non-admin runs succeed with a clear graceful-degradation message.

2. **PowerShell error messages rendered as `��� ��� ���` mojibake** in the wizard. PS 5.1 writes stdout in the system code page (GBK on Chinese Windows), but v0.6.7's UTF-8 + errors=replace decoder treated GBK bytes as UTF-8 and substituted U+FFFD. Fixed by wrapping the PS invocation: `powershell.exe -Command "[Console]::OutputEncoding=[Encoding]::UTF8; $OutputEncoding=[Encoding]::UTF8; & 'script.ps1'"` — forces PS itself to emit UTF-8 before our decoder reads it.

3. **Firewall rule error swallowed install attempt**: `New-NetFirewallRule` raised an error that propagated to `$ErrorActionPreference = "Stop"`, killing the install mid-way. Now wrapped + explicit `-ErrorAction Stop` inside the try-catch, with `-ErrorAction SilentlyContinue` removed where it was masking real failures.

### Migration
No breaking changes. Re-run `agent-fleet setup`.

---

## [0.6.8-alpha] - 2026-05-12

### Fixed
- **install.ps1 crashed with `× Failed to resolve --with requirement / Git operation failed`** on Windows after install.ps1 successfully did `git clone` + `git checkout v0.6.7-alpha` via the system `git` CLI. uv's bundled git client (libgit2-backed) failed to fetch the **same tag** that system git just succeeded with — likely a TLS/cert/proxy difference between uv's bundled libgit2 and the system git. Symptom occurred on the user's first Win11 install attempt and was deterministic.

### Solution
Switched `install.sh` and `install.ps1` from `uvx --from "git+https://...@<tag>#subdirectory=cli"` to `uvx --from "$(pwd)/cli"` (local path). Since steps 2-3 already clone + cd into the repo, the local-path approach:
1. Bypasses uv's git client entirely — no more libgit2 failures.
2. Avoids a redundant second clone (uv was re-fetching the same repo we already had on disk).
3. Faster — no network round-trip after the initial system-git clone.

### Migration
No breaking changes. Re-run `agent-fleet setup` to pick up the new install.* scripts.

---

## [0.6.7-alpha] - 2026-05-12

### Fixed
- **Wizard crashed on Chinese Windows with `AttributeError: 'NoneType' object has no attribute 'strip'`** when invoking `tailscale status --json`. Root cause: `subprocess.run(..., text=True)` without an explicit `encoding` uses `locale.getpreferredencoding()`, which is **GBK** on Chinese Windows. Tailscale always emits UTF-8 JSON, so any tailnet that has a node with a CJK name (e.g. "Yi的MacBook Pro"), TM/©/® symbols, or em-dashes blew up the subprocess reader thread with `UnicodeDecodeError`. The thread death set `r.stdout = None`, and the next line `r.stdout.strip()` raised the AttributeError.
- Same encoding bug also lurked in `installers/{macos,windows,linux}.py` — they invoke setup scripts via `subprocess.Popen(..., text=True)` to stream output into the wizard's rendering. Fixed all four sites.

### Solution
- `detect_tailscale` and all `subprocess.Popen` calls now pass `encoding="utf-8", errors="replace"` (drop the bare `text=True`). UTF-8 is the right interpretation for Tailscale JSON; `errors="replace"` keeps the reader thread alive on stray non-UTF-8 bytes from any other tool (PowerShell 5.1 in GBK code page, etc.) by inserting `�` instead of crashing.
- Defensive: short-circuit to `None` if `r.stdout` is None for any reason (was: `r.stdout.strip()` unconditionally).
- Added regression test in `test_detect.py`.

### Migration
No breaking changes. Re-run `agent-fleet setup` (it'll fetch v0.6.7 cli via uvx and proceed past the crash).

---

## [0.6.6-alpha] - 2026-05-12

### Fixed
- **macOS legacy plist (`cc.metahub.macbox-gui` / `cc.metahub.android-gui`) not cleaned up by setup script after the v0.6.0 rename.** During end-to-end testing, the legacy plist still had `KeepAlive=true` from a pre-v0.6.0 install. It kept respawning the python server and squatting port 8767 (or 8768), so the newly-installed `cc.metahub.mac-device` plist's server couldn't bind. Symptom: even after `launchctl unload + load` cycles + service-restart shenanigans, Claude Code only saw 31 mac-device tools (the running old server) instead of 34 (the new server with v0.6.1+ UI tools). Took multiple manual interventions to get clean.
- **Fix in `setup-macos.sh` + `setup-android.sh` (mac host branch)**: explicit migration block before the new plist's `launchctl bootout` — detect either the legacy plist file OR the legacy label loaded in launchd, then `bootout` + `unload` + `rm -f`. Also `pkill -f "macos_gui_mcp\.py"` / `pkill -f "android_mcp\.py"` AFTER bootout to catch orphaned manually-launched python processes that escaped launchd management.

### Bonus
- Updated the stale `launchctl list | grep macbox` hint in setup-macos.sh's final output to `launchctl list | grep mac-device`.

### Migration
- Re-run `agent-fleet setup` on macOS — it'll auto-clean the legacy plist and any orphan processes on this single run. No manual intervention needed.

---

## [0.6.5-alpha] - 2026-05-12

### Fixed
Both v0.6.1-alpha UI element tools had a silent-failure bug — they returned successfully but with degraded data, so the failure only surfaced when callers tried to use the missing fields.

- **macOS `list_ui_elements` / `find_ui_element` / `click_ui_element` returned `position`/`size`/`center` as `null`**, making them unusable for clicking. Root cause: pyobjc's `AXValueGetValue` signature is `(ok, value) = AXValueGetValue(ref, type, None)` (returns a 2-tuple), not C-style `bool AXValueGetValue(ref, type, outPtr)`. We were passing a `CGPoint()` instance as the third arg, which raised `ValueError: 'valuePtr' should be None` silently inside the try block and left coordinates at `None`. Fixed.
- **Android `dump_ui_hierarchy` failed with `XML parse failed: no element found at line 1, column 0`**, even though `uiautomator dump` wrote a valid 36KB XML on the device. Root cause: `_adb_run(capture_bytes=True)` puts the raw bytes in `r["stdout_bytes"]` and sets `r["stdout"]` to `""`. We were reading `r["stdout"]`, which was always empty. Fixed to read `r["stdout_bytes"]` and surface a clearer "empty UI dump" error if it ever is empty.

### Migration
No breaking changes. Re-run `agent-fleet setup` or `git pull` in `~/agent-fleet` then restart the launchd / Task Scheduler / systemd services.

---

## [0.6.4-alpha] - 2026-05-12

### Fixed
- **Smoke runner connected via Tailscale MagicDNS hostname (`test-macpro-12`) instead of localhost**, so every test failed with `MCP connection failed: ExceptionGroup: ...`. The wizard runs on the same host that just deployed the servers, and a Tailscale node often can't resolve its own MagicDNS name from itself (depends on DNS search-domain config). Switched to `127.0.0.1` like `verify` already does. The agent-facing Tailscale URL is still shown in the final "Endpoints" panel.
- **`ExceptionGroup` swallowed the real error**: when the underlying connection failure happened inside an `asyncio.TaskGroup`, Python 3.11+ wraps it as `ExceptionGroup("unhandled errors in a TaskGroup (1 sub-exception)")` — the actual `ConnectionRefusedError` / `gaierror` was invisible. Added `_unwrap_exception()` that walks `.exceptions` to the innermost cause.
- **N copies of the same connection error + N misleading per-test hints**: when the server is unreachable, every test was reporting its own (irrelevant) hint. Collapsed to a single "MCP server unreachable" row with a role-specific diagnostic command (`launchctl list | grep cc.metahub.mac-device`, etc.).

### Migration
No breaking changes. Re-run `agent-fleet setup` to pick up the smoke fix.

---

## [0.6.3-alpha] - 2026-05-12

### Fixed
- **Smoke runner crashed with `AttributeError: 'ServerRole' object has no attribute 'smoke_tests'`** (regression from 0.6.2-alpha). `_run_install` was only returning `ServerRole` dataclasses (snippet-rendering shape) — the smoke runner needed the original installer instances to call `installer.smoke_tests()`. Now `_run_install` returns `(server_roles, installer_instances)` so both rendering and smoke share the same source of truth. Regression test added in `test_smoke_module.py`.

### Changed
- **Android setup guidance moved out of the wizard into [`docs/platforms/android.md`](docs/platforms/android.md).** The 3 in-wizard YAMLs previously listed 7+ OEM variants for each step (华为 / 小米 / Samsung / OPPO / vivo / Pixel / OnePlus / ...) — too much inline text for a CLI flow. They now show a 3-line summary + a link to the dedicated doc, which contains the full OEM-by-OEM unlock table, USB debugging quirks per ROM, and a side-by-side comparison of USB / Wireless / Hybrid connection methods with anchor-targeted sections (#step-1, #step-2, #step-3).

### Migration
No breaking changes. Re-run `agent-fleet setup` to pick up the smoke fix and the simplified guidance prose.

---

## [0.6.2-alpha] - 2026-05-12

### Added
- **Post-install smoke tests** (`cli/src/fleet/smoke.py`): after each role installs, the wizard automatically connects to its MCP server over Tailscale and invokes 4–5 representative tools (e.g. `take_screenshot`, `run_zsh`, `list_devices`).  A pass/fail/skip table surfaces TCC permission issues, missing device hardware, or venv dependency gaps **before** the user restarts their agent host — no more "wizard finished green, then half the tools fail at first use."
  - mac-device: `get_mac_status`, `run_zsh`, `get_screen_size`, `take_screenshot` (Screen Recording TCC), `run_applescript` (Automation TCC)
  - win-device: `get_winpc_status`, `run_powershell`, `get_screen_size`, `take_screenshot`, `list_windows`
  - android-device: `get_android_status`, `list_devices`, `get_screen_size`, `take_screenshot`, `current_app`
  - Each failure includes an actionable `hint_on_failure` line pointing the user at the specific fix (e.g. which Settings pane to open, which task scheduler entry to verify).
- `BaseInstaller.smoke_tests()` API for installers to declare their own smoke set.

### Fixed
- **setup-android prompt buffering**: the wizard's line-buffered subprocess pipe was eating `read -r -p "..."` prompts that lacked a trailing newline, leaving the user staring at a blank wizard. All 4 interactive `read -p` sites in `platforms/android/scripts/setup-android.{sh,linux.sh}` now use explicit `echo \"...\"` + `read` so the prompt flushes immediately.
- **Mode-switch prompt clarity**: the `reuse it? [Y/n]` prompt didn't make clear that pressing `n` leads to the USB/Wireless/Hybrid mode selection. Reworded to: *"Press Enter to keep this config, or 'n' to switch ADB mode (USB/Wireless/Hybrid)"*.

### Migration
No breaking changes. Re-run `agent-fleet setup` to refresh the installed wizard and pick up the new smoke test step.

---

## [0.6.1-alpha] - 2026-05-12

### Added
- **Android UI element introspection** (`platforms/android/server/android_mcp.py`):
  - `dump_ui_hierarchy()` — runs `uiautomator dump`, parses XML, returns flat element list with `bounds` / `center` / `text` / `resource_id` / `content_desc` / `clickable` / etc.
  - `find_elements(text=, resource_id=, content_desc=, class_name=, clickable_only=)` — substring-match filter across all elements, AND logic.
  - `tap_element(...)` — find-and-tap convenience; taps the center of the matched element instead of hardcoded pixel coordinates.
- **macOS UI element introspection** (`platforms/macos/server/macos_gui_mcp.py`) via pyobjc-framework-ApplicationServices:
  - `list_ui_elements(app=, max_depth=)` — walks an app's accessibility tree, returns elements with `role` / `title` / `label` / `position` / `size` / `center`.
  - `find_ui_element(app=, title=, role=, label=)` — filter by AX attributes.
  - `click_ui_element(...)` — find-and-click convenience.

### Why
v0.6.0-alpha end-to-end test surfaced that visual pixel estimation from screenshots is brittle: the agent missed the camera shutter button on the first try (tapped the "拍照" mode tab instead). Element-driven automation lets the agent look up controls by semantic attributes (text / role / resource-id), insulating from layout changes and screen resolution differences.

### Migration
No breaking changes. New tools added; existing tools unchanged. To get the new tools, re-run `agent-fleet setup` on each device (re-installs the venv with refreshed `requirements.txt` for the new pyobjc dep, then restarts the MCP server).

---

## [0.6.0-alpha] - 2026-05-12

### Breaking
- Renamed MCP role IDs: `macbox-gui` → `mac-device`, `winpc-gui` → `win-device`, `android-gui` → `android-device`. Existing users must update `~/.claude.json` `mcpServers` keys, redo the `agent-fleet setup` wizard, and let the new setup scripts clean up old launchd / Task Scheduler / systemd entries.
- Renamed service identifiers: launchd label `cc.metahub.macbox-gui` → `cc.metahub.mac-device`; Windows Task Scheduler `MCP-WindowsGui` → `MCP-WinDevice`, `MCP-AndroidGui` → `MCP-AndroidDevice`; Linux systemd unit `atb-android-gui.service` → `agent-fleet-android-device.service`.
- Renamed skills: `using-macbox` → `using-mac`, `using-winpc` → `using-win`.

### Added
- macOS TCC permission primer: wizard auto-triggers Accessibility / Screen Recording / Automation dialogs so Python.app pre-appears in System Settings (just toggle the switch, no manual drag).

### Migration
Old setup scripts auto-clean their legacy services when re-run. To migrate manually:
- macOS: `launchctl unload ~/Library/LaunchAgents/cc.metahub.macbox-gui.plist 2>/dev/null; rm -f ~/Library/LaunchAgents/cc.metahub.macbox-gui.plist`
- Windows: `Unregister-ScheduledTask -TaskName MCP-WindowsGui -Confirm:$false; Unregister-ScheduledTask -TaskName MCP-AndroidGui -Confirm:$false`
- Linux: `systemctl --user stop atb-android-gui.service; systemctl --user disable atb-android-gui.service; rm -f ~/.config/systemd/user/atb-android-gui.service; systemctl --user daemon-reload`

## [0.2.0-alpha – 0.6.0-alpha]

### Changed
- **🚨 BREAKING (transport): SSE → streamable-http for all 3 platforms.** Long-task `-32602` bug rooted out. SSE was a long-lived event channel; under Tailscale DERP relay or NAT middle-boxes, idle keepalive timed out at ~60-120s. When that happened the client kept its old `session_id` (the MCP SSE protocol has no auto-reconnect at the SDK level), the server didn't know it, and every subsequent call returned `-32602` until `/exit` + reopen Claude Code. Documented as a known issue across 3 skills as "/exit + reopen" workaround. Now fixed at the root: server transports flipped from `transport="sse"` to `transport="http"` (FastMCP's `streamable-http` alias) and client URLs from `:port/sse` to `:port/mcp`. streamable-http uses per-request streams instead of a long-lived event channel, so a stale connection is just one bad request away from auto-reconnect, not a session-killer. **Migration steps for existing deploys**:
  1. Device hosts: `git pull` + restart service (Win Task Scheduler `MCP-WindowsGui` / `MCP-AndroidGui`; macOS `launchctl kickstart -k gui/$UID/cc.metahub.macbox-gui` / `cc.metahub.android-gui`). The new code binds the same port, just on `/mcp` path instead of `/sse`.
  2. Agent hosts: re-run `python3 scripts/install-agent-side.py --platform <name> --hostname <host>` for each. The installer now writes `"type": "http"` + `/mcp` URL; backs up `~/.claude.json` with timestamp before overwriting. Then `/exit` + reopen Claude Code.
- All examples (`platforms/<plat>/examples/claude-settings.json` × 3, top-level `examples/multi-platform-claude-settings.json`) and docs (`docs/agent-host-setup.md`, `docs/install-pattern.md`, the 3 skill `SKILL.md` files) updated to reflect the new transport. The 3 skills' `-32602` failure rows now point at "your client config is still on legacy SSE -- re-run install-agent-side.py" rather than the old `/exit + reopen` workaround. New anti-pattern entry in `docs/install-pattern.md` § 6: don't use SSE for long tasks.
- Diagnosed by an external agent during a live macbox-gui session that hit `-32602` after a long tool call; verified against FastMCP 3.2.4 source (`run_http_async` accepts `transport in {"http","sse","streamable-http"}`; default `streamable_http_path = "/mcp"`); confirmed Claude Code accepts `"type": "http"` (alias for `"streamable-http"`).

### Added
- **🆕 Android platform bridge (v0.4.0).** Single-device pure-ADB implementation. No uiautomator2 / scrcpy dependency in v0.4 -- avoided to keep first deploys working on locked-down OEM ROMs (Huawei HarmonyOS / MIUI etc.). Tools: 16 across 7 categories (state 3 / device 1 / screen 2 / touch 3 / keyboard 2 / app 6 / shell 1 / file 2). Works on either Windows (PowerShell setup script) or macOS (bash setup script, lands in v0.4.1) host. ADB connection mode (USB / Wireless Debugging / Hybrid) is operator's choice at install, persisted to `~/.atb-android/config.toml`; the server itself is mode-agnostic. First validation: Huawei P30 Pro VOG-AL00 (HarmonyOS 4.0 / EMUI 14, reports as Android 10 / SDK 29 -- meaning native Wireless Debugging is unavailable on this phone, USB or Hybrid only).
- `platforms/android/server/{android_mcp.py, requirements.txt, pyproject.toml}` (~600 lines server, deps: fastmcp + pillow + pydantic only).
- `platforms/android/scripts/setup-android.ps1` (Win11 host) + `_launch-android.ps1` -- 9-stage setup, idempotent, mirrors winpc-gui's Task Scheduler + restart-loop pattern. Asks ADB mode and writes `~/.atb-android/config.toml`.
- `platforms/android/scripts/setup-android.sh` (macOS host) + `_launch-android.sh` -- 8-stage symmetric setup using brew + launchd. Inherits all the macOS Tier-3 brew tolerance (ERR trap, dir-permission preflight, `|| true` on brew install) from setup-macos.sh. launchd plist invokes venv python directly (no bash hop). Per-launch `ATB_ANDROID_ADB` env var so the server doesn't have to re-resolve adb at startup. NOTE for macOS hosts: this server does NOT need Accessibility / Screen Recording / Automation grants (it doesn't capture anything on the Mac itself; only shells out to adb).
- `platforms/android/skills/using-android/SKILL.md` -- mental model (you drive server, server drives ADB, ADB drives phone), tap-not-click, app lifecycle pattern, multi-agent coord.
- `platforms/android/examples/claude-settings.json` mirrors the windows / macos pattern.
- `scripts/install-agent-side.py` PLATFORMS dict gains `android-gui`.
- `examples/multi-platform-claude-settings.json`: `_planned_android` is now real `android-gui`; legend updated.

### Added
- **🎯 Developer-facing baseline doc + one-command agent-side installer.** New repo-level entrypoints that let someone who just cloned the repo install the MCP server and skill correctly without reading 5 platform docs first:
  - `docs/install-pattern.md` (~200 lines): two roles, two install paths, directory contract, "add new platform in 8 steps" recipe, anti-patterns, recommended reading order.
  - `scripts/install-agent-side.py`: cross-platform Python script. `python3 scripts/install-agent-side.py --platform macbox-gui --hostname mac-test` does (1) timestamped backup of `~/.claude.json` (2) merges the SSE entry into `mcpServers` (3) symlinks `platforms/<dir>/skills/using-<name>` into `~/.claude/skills/`. Idempotent (re-run reports "ok already configured"). `--dry-run` previews without writing. Refuses to overwrite invalid JSON or non-symlink files at the skill destination.
  - README `快速开始` section now points new joiners at install-pattern.md FIRST.
  - `docs/agent-host-setup.md` § 3.4 documents the one-liner.
- **🆕 platforms/android/ skeleton (v0.4 placeholder).** Empty directories with `.gitkeep` files documenting what each will hold (server / scripts / skills / examples), plus a `README.md` describing the planned architecture, tool surface, and dev-loop. Mirrors windows/ and macos/ structure exactly so adding the real code is a port not a fresh design.

### Changed
- **Version-number cleanup across `README.md` and `docs/roadmap.md`.** Reality: Windows shipped v0.2 (consolidated), macOS shipped v0.3, Android moved to v0.4, iOS moved to v0.5, cross-device coord moved to v0.6. README ASCII diagram, status table, "快速开始" role table, and 目录布局 all reflect this. Roadmap gets dated v0.2/v0.3 sections describing what actually shipped (not the original guesses) and bumps Android/iOS/cross-device version numbers down by one.
- **`docs/agent-host-setup.md` § 3.3 generalized from Windows-only to multi-platform.** Now lists acquire/release/status tools for every released platform in a table, not just `acquire_winpc`.
- **`platforms/macos/examples/`** is no longer empty -- mirrors windows/examples by adding `claude-settings.json` with the macbox-gui SSE entry skeleton.

### Fixed
- **macOS docs explicitly recommend Full Disk Access + warn against granting Photos / Calendar / Reminders / Contacts.** First-deploy session triggered 5 separate per-folder prompts (照片 / 桌面 / 日历 / 提醒事项 / 文稿) the moment a probe ran `find ~ -maxdepth 3`, which surprised the operator. Two doc updates: (1) `docs/platforms/macos.md` § 4.3.8 introduces the capability-vs-user-data permission split and recommends one-shot Full Disk Access for Python.app to cover Documents / Desktop / Downloads / all of ~/Library; warns operators to refuse Photos / Calendar / Reminders / Contacts since agent-driven testing doesn't need them. (2) `using-macbox` skill gets a "Avoid scanning protected user-data directories" subsection that tells agents to scope `start_search` / `list_directory` to known workspace roots, not blanket-scan home, and to use `run_zsh "ls -d ~/*workspace* ~/code"` for discovery instead.
- **macOS Accessibility / Screen Recording: explain why brew's symlink path and Cellar resolved path produce TWO TCC entries.** First-deploy users see "Python" entry from dragging in the .app bundle (recorded under symlink path `/usr/local/opt/python@3.12/.../Python.app`), then a second prompt auto-adds "python3.12" (recorded under resolved Cellar path `/usr/local/Cellar/python@3.12/<ver>/.../Python.app/Contents/MacOS/Python`). Both must be ticked. macOS uses the canonicalized exec path as TCC key, but the Privacy panes only accept `.app` bundles when manually adding -- so the symlink-path entry never matches at runtime. Deferred grant via auto-prompt is what makes the second (correct) entry appear. Verified end-to-end: after adding python3.12 to Accessibility, cross-app AppleScript window enumeration (`tell application "System Events" to count windows of process X`) succeeds. The previously-documented "TCC -25211 limit" in this file was a misdiagnosis from incomplete grant -- removed. New section 4.3.7 in `docs/platforms/macos.md` explains the symlink/Cellar duality so future deploys know both prompts are normal and not a bug.
- **macOS docs now warn loudly about `launchctl bootout gui/$UID` without a plist path.** Real-incident from a Mac deployment: a multi-line copy-paste of `launchctl bootout "gui/$(id -u)" ~/Library/LaunchAgents/cc.metahub.macbox-gui.plist` got split at the newline and bash executed `launchctl bootout "gui/501"` as a standalone command -- which Apple defines as "remove every LaunchAgent in the user's GUI domain", causing immediate logout + black screen + return to login window. New section 7.0.5 in `docs/platforms/macos.md` documents the correct restart sequences (`kickstart -k` for code reload; `bootout`+`bootstrap` for plist changes) with explicit single-line warnings. Section 6 (Uninstall) also got the same warning prepended.
- **launchd plist now invokes the venv python directly, no `bash` wrapper.** macOS TCC walks the responsible-process chain to decide which binary needs Accessibility / Screen Recording permission. With the previous `launchd -> /bin/bash _launch-macos-gui.sh -> python` chain, TCC asked the user to grant `bash` permission *in addition* to Python.app -- a confusing second prompt that wasn't explained anywhere in the docs. Plist `ProgramArguments` is now `[$VENV_PY, $SERVER_PY]`, so the chain is just `launchd -> python` and only Python.app needs perms. `_launch-macos-gui.sh` is kept in the repo as a CLI debug entry point (`bash _launch-macos-gui.sh`) for inspecting startup behavior outside launchd; not in the launchd path anymore.
- **`take_screenshot` now returns logical-pixel images** matching `click(x, y)` and `get_screen_size`. Previously the raw `ImageGrab.grab()` returned physical pixels (2880x1800 on Retina) while `pyautogui.click` used logical (1440x900) -- so an agent reading the screenshot would compute coordinates that landed off-screen or in the wrong quadrant. The tool now resizes the capture to logical size before returning.
- **GUI-permission docs now point to the framework `Python.app`, not the venv's `bin/python3` symlink.** macOS Privacy & Security > Accessibility / Screen Recording panes refuse symlinks and CLI binaries (the entry shows up greyed out). The brew framework Python ships a `Python.app` at `<brew_prefix>/opt/python@3.12/Frameworks/Python.framework/Versions/3.12/Resources/Python.app` which IS draggable. `setup-macos.sh` now resolves and prints this path at the end of the run; `docs/platforms/macos.md` § 4 calls out the trap explicitly with both Intel and Apple-Silicon paths.
- **`docs/platforms/macos.md` validation snippets no longer hard-code `~/agent-fleet`** -- they use `<repo>/platforms/macos/server/.venv/bin/python3` so users with a non-default clone path (e.g. `~/code/agent-fleet`, `~/qjl-workspace/agent-fleet`) don't get a confusing `No such file or directory`.
- **`setup-macos.sh` no longer dies silently on brew permission glitches or Tier-3 (macOS 12) brew oddities.** Three changes: (1) An ERR trap now prints which step exploded and the failing line -- `set -e` previously killed the script with no output, leaving first-time users guessing. (2) New `[0/5]` pre-flight checks `/usr/local/share`, `/usr/local/lib`, `/usr/local/Cellar`, `/usr/local/var/homebrew` writability and prints the exact `sudo chown -R` command if any is owned by root (the most common macOS 12 trap). (3) `brew install python@3.12` is now wrapped in `|| true`; success is verified by direct binary existence check (`brew --prefix python@3.12/bin/python3.12`, with fallbacks to `/usr/local/bin/python3.12` and `/opt/homebrew/bin/python3.12`) -- brew's exit code on Tier-3 macOS is unreliable. New troubleshooting section 7.0 in `docs/platforms/macos.md` documents the root causes.

### Added
- **🆕 macOS platform bridge (v0.3.0 base).** New `macbox-gui` MCP server in `platforms/macos/`, mirroring the Windows architecture: FastMCP on SSE, port 8767, advisory acquire/release state model (`acquire_mac` / `release_mac` / `get_mac_status`), ~30 tools across state / screen / mouse / keyboard / process / file / search / shell. Mac-specific: `open_app` instead of `launch_app` (uses `open -a`); `run_zsh` + `run_applescript` instead of `run_powershell`; `press_key` accepts `cmd` / `option` aliases. Tools missing in v0.3.0 (deferred to a later minor): `list_windows` / `inspect_window` / `focus_window` -- on Windows these come from pywinauto; macOS equivalents need AppleScript or NSAccessibility, currently reachable indirectly via `run_applescript`.
- `setup-macos.sh` provisions Tailscale + brew Python + venv + a launchd plist (`~/Library/LaunchAgents/cc.metahub.macbox-gui.plist`). launchd's native `KeepAlive={Crashed=true,SuccessfulExit=false}` + `ThrottleInterval=3` gives us free crash-restart and rate-limiting -- no need for the while-loop launcher hack the Windows side has. The bash launcher (`_launch-macos-gui.sh`) is therefore much thinner: it just `exec`s python and lets launchd handle restart.
- `using-macbox` skill at `platforms/macos/skills/using-macbox/SKILL.md`. Same structure as `using-winpc` (coordinate scaling / long task pattern / multi-agent coordination / common failures), specialized for macOS gotchas (Cmd vs Ctrl, Accessibility / Screen Recording / Automation permission grants, AppleScript automation).
- `docs/platforms/macos.md` setup guide (~150 lines): 7-section walkthrough including the GUI permission grant procedure, validation snippets, common failures, and uninstall steps.
- `examples/multi-platform-claude-settings.json` updated: `macbox-gui` is now a real entry; updated comment to reflect winpc-gui (v0.2) + macbox-gui (v0.3) both being live.

### Changed
- **🚀 Consolidated `winpc-shell` into `winpc-gui` (single MCP server architecture).** Previously the Windows bridge ran two MCP services side-by-side: `winpc-gui` on 8766 (FastMCP, our own GUI tools) and `winpc-shell` on 8765 (mcp-proxy + npm `desktop-commander` providing shell / file / process tools). The `winpc-shell` chain hit several upstream issues over the past iterations (single-client lockout when one agent holds the SSE connection; npm `_npx` cache ENOTEMPTY race on Task Scheduler restart; supergateway IPv6-only bind requiring `netsh portproxy`; mcp-proxy default-mode tying stdio child lifetime to the first SSE client; puppeteer postinstall failing on restricted networks). v0.2 ports the desktop-commander tools — `read_file`, `write_file`, `edit_block`, `list_directory`, `create_directory`, `move_file`, `get_file_info`, `start_process`, `read_process_output`, `interact_with_process`, `force_terminate`, `list_sessions`, `start_search`, `get_more_search_results`, `list_searches`, `stop_search` — into Python inside `windows_gui_mcp.py`. FastMCP supports multi-client SSE natively, so multiple agents can connect simultaneously without the supergateway-style lockout. Net effect: one service instead of two, no Node.js / npm dependency, no portproxy, no mcp-proxy, no per-launch download race. setup-windows.ps1 step 0 cleans up all v0.1 leftovers (old scheduled task, firewall rule, npm globals, portproxy entry, dead launcher script).
- **In-use state model (`acquire_winpc` / `release_winpc` / `get_winpc_status`).** Foundation for multi-agent coordination on a shared Windows test machine. Module-level holder state with 10-minute idle timeout; advisory enforcement (tools work for everyone, but status reports who claimed it). Each tool call refreshes the holder's `last_used_at`. v0.5 plans hard enforcement (reject calls from non-holder when set). Three new tools at the top of the tool list.
- Replaced supergateway with mcp-proxy as the stdio→SSE bridge for desktop-commander. supergateway 3.4.3 has a fatal design bug: it tries to reuse the same MCP `Server` (`Protocol`) instance across SSE connections, so the second SSE client gets `Error: Already connected to a transport. Call close() before connecting to a new transport, or use a separate Protocol instance per connection.` and the process exits with code 1. Claude Code reconnects SSE on every session restart, so every restart killed the bridge. mcp-proxy (Python, `sparfenyuk/mcp-proxy`) is designed for repeated client connections, plus it natively binds `0.0.0.0` via `--sse-host` (no more netsh portproxy workaround) and lives in the same Python venv we already maintain for windows-gui (one fewer toolchain).
- `requirements.txt` adds `mcp-proxy>=0.4`.
- `setup-windows.ps1` step 3 no longer installs supergateway globally; only desktop-commander stays on `npm -g`. If supergateway is detected from a prior version of the script, it is uninstalled.
- `setup-windows.ps1` step 5 stops adding the netsh `v4tov6` portproxy entry (and removes any leftover one).
- `_launch-desktop-commander.ps1` now invokes `python -m mcp_proxy --sse-host 0.0.0.0 --sse-port 8765 -- desktop-commander` and uses `Tee-Object -Append` instead of `*>> $Log` redirection (the latter wrote UTF-16 LE under PowerShell 5.1, mojibake-ing the log so the supergateway crash trace was unreadable until decoded with `[System.Text.Encoding]::Unicode`).
- `diagnose.ps1` section 5b inverted: now expects "no legacy portproxy entry"; warns if one is left over.

### Fixed
- **`_launch-windows-gui.ps1` now wraps python.exe in a restart loop.** Rationale: when Windows kills our python.exe externally (session lock, modern standby, log-off; observed exit code 1067 = `ERROR_PROCESS_ABORTED`), Task Scheduler's `-RestartCount` does NOT trigger because the launcher action itself is still running its `& python` call. The `AtLogOn` trigger also doesn't re-fire on lock/unlock. Result: service stays dead until manual `Start-ScheduledTask`. Loop respawns python within 3s after any external kill, with a rapid-fail safety (3 crashes within 6s = give up, so config errors stay observable). Same pattern we used for the v0.1 mcp-proxy launcher.
- **Documentation pointed at the wrong file for Claude Code MCP config.** `docs/agent-host-setup.md`, `examples/multi-platform-claude-settings.json`, and `platforms/windows/examples/claude-settings.json` all said to merge `mcpServers` into `~/.claude/settings.json`. Claude Code actually reads MCP config from `~/.claude.json` (the top-level single-file state) and `<repo>/.mcp.json` (project-level); `mcpServers` placed in `~/.claude/settings.json` is silently ignored. Verified empirically: editing `settings.json` left `/mcp` showing only built-in plugin servers; moving the same block to `~/.claude.json` made `winpc-shell` and `winpc-gui` connect on next session start. All four files updated, with an added inline warning explaining the trap.
- **Setup script was killing svchost.exe and taking Tailscale down with it.** The user reported Tailscale stopping every time `setup-windows.ps1` reached step 5/6, with the daemon log showing `Got Windows Service event: Stop`. Root cause traced to step 6's port-cleanup loop:
  ```powershell
  Get-NetTCPConnection -LocalPort 8765,8766 -State Listen | ForEach-Object {
      Stop-Process -Id $_.OwningProcess -Force
  }
  ```
  This was supposed to kill leftover MCP service instances. After we added `netsh interface portproxy v4tov6` (the IPv4-IPv6 bridge for supergateway's IPv6-only bind), port 8765 has two listeners: `node.exe` (supergateway, on `::`) AND `svchost.exe` hosting the IP Helper service `iphlpsvc` (the portproxy kernel forwarder, on `0.0.0.0`). The blanket `Stop-Process -Force` was killing svchost. svchost hosts many shared services — including Tailscale — so the entire group went down with it. Fixed by restricting the kill list to known MCP process names (`node`, `python`, `powershell`, `cmd`) only.
- **Firewall rules go orphaned when Tailscale service stops.** Setup previously bound `New-NetFirewallRule -InterfaceAlias Tailscale`; Windows resolves the alias to the adapter's GUID at rule-creation time. When the Tailscale service stops (e.g. after Windows modern-standby), the adapter is removed and the rule's GUID becomes invalid. Even if Tailscale restarts and the adapter returns, a new GUID may not match the rule. Switched to `-RemoteAddress 100.64.0.0/10, fd7a:115c:a1e0::/48` (Tailscale CGNAT IPv4 range + Tailscale ULA IPv6 prefix). Rule now matches by source IP regardless of adapter state, survives Tailscale service restarts, and is tighter than adapter binding (only Tailscale-IP traffic accepted, not arbitrary traffic that happens to enter via the Tailscale adapter).
- diagnose.ps1 grew section 0 (Tailscale daemon health) at the very top: shows the Windows service state and a 3-line `tailscale status` head. Most failures we have hit cascade from "Tailscale daemon down on Windows", and burying that in section 7 made it the last thing read.
- **`npm install -g @wonderwhy-er/desktop-commander` failing on restricted networks.** desktop-commander has `puppeteer` as a transitive dep; puppeteer's postinstall downloads `chrome-headless-shell` from `storage.googleapis.com`, which is unreliable on networks with poor Google-CDN connectivity (China, GFW-affected regions). A half-finished download leaves a directory shell that breaks all subsequent installs with `"browser folder exists but executable is missing"`. Setup script now sets `PUPPETEER_SKIP_DOWNLOAD=true` before `npm install` and clears any stale `~/.cache/puppeteer` directory. desktop-commander's core tools (shell / file / process) work without the browser; for browser automation use the playwright MCP server instead.
- **desktop-commander silently exiting with code 1 a few seconds after launch.** Diagnosed by spawning the npm package directly with stdio capture: `npx -y` extracts the package into a per-invocation cache (`%APPDATA%\npm-cache\_npx\<hash>`). When Task Scheduler retries the launcher fast (we set `RestartCount=5 RestartInterval=1m`), two extracts race on the same path and one dies with `ENOTEMPTY: directory not empty, rename '...node_modules/<dep>' -> '...<dep>-<random>'` during npm's atomic-move step. Fix: setup-windows.ps1 now does `npm install -g supergateway @wonderwhy-er/desktop-commander`, and the launcher invokes `supergateway --stdio "desktop-commander"` — globals live in a stable `%APPDATA%\npm` location with no per-run extract step. Bonus: significantly faster startup (no re-download).
- **desktop-commander unreachable from agent over Tailscale IPv4.** supergateway 3.4.3 calls `app.listen(port)` with no host argument; on Windows, Node defaults to binding `::` (IPv6 only, not dual-stack), so connections from a Tailscale IPv4 peer hit TCP RST. Workaround: setup-windows.ps1 now adds `netsh interface portproxy v4tov6` mapping `0.0.0.0:8765 -> ::1:8765`. Built-in Windows feature, kernel-level forwarder, no external dependency. Tracked for v0.5.x: open an upstream PR at supercorp-ai/supergateway to add a `--host` flag, then drop the workaround.
- diagnose.ps1 grew section 5b which prints `netsh portproxy show v4tov6` so the workaround state is visible.
- Windows docs § 6 (uninstall) now also removes the portproxy entry.
- `setup-windows.ps1` source-parse failed on zh-CN Windows due to PowerShell 5.1 reading UTF-8 (no BOM) source as the system code page (GBK). Rewrote all user-facing strings to ASCII / English. Localized output stays in Markdown docs which are not parsed by PowerShell. Top-of-file note added for future contributors.
- `setup-windows.ps1` runtime-failed parsing `tailscale status --json` on zh-CN Windows: the JSON contains the account display name (which can be CJK), but PowerShell 5.1 reads child-process stdout using the OEM code page, mangling the bytes and breaking `ConvertFrom-Json`. Force `[Console]::OutputEncoding = UTF-8` at script start. Also improved the error path to distinguish "tailscale daemon down" vs "json parse failed" vs "not logged in".
- MCP services started by Task Scheduler showed visible console windows: `python.exe` is a console app (always opens a window), and `cmd.exe /c npx ...` shows a CMD window. Closing the window killed the service. Switched to a hidden PowerShell launcher pattern for both services: `powershell.exe -WindowStyle Hidden -File _launch-<service>.ps1`. The launcher invokes the underlying program (`python.exe` for windows-gui, `npx supergateway` for desktop-commander) which inherits the parent's hidden console — no visible window, but real std handles, and stdout / stderr are appended to a per-service log under `platforms/windows/logs/`.
- An earlier attempt at hiding the windows-gui service used `pythonw.exe`, which exits with code 1 when starting FastMCP/uvicorn (those expect real std handles, but pythonw binds them to NUL). Reverted to `python.exe` inside the hidden launcher.
- Setup script now stops existing tasks and kills any leftover process bound to 8765/8766 before re-registering, so re-running the script cleanly replaces older visible-window instances.

### Changed
- **Breaking · removed SSH from the standard flow.** All Linux↔Windows interaction now goes through MCP only (desktop-commander on 8765 + windows-gui on 8766). Existing v0.1.0 deployments can clean up: stop & uninstall OpenSSH Server, remove `C:\ProgramData\ssh\administrators_authorized_keys`, drop the SSH firewall rule.
- `setup-windows.ps1` now auto-discovers `server/` relative to itself; runs the GUI MCP directly from the cloned repo (no more `C:\mcp\gui` copy). Single source of truth.
- `setup-windows.ps1` auto-installs Python 3.12 if missing (or version < 3.10).
- `setup-windows.ps1` registers Task Scheduler tasks under `$env:USERNAME` instead of hardcoded `Administrator`.
- `setup-windows.ps1` adds 60s post-start verification with port-listen polling.

### Added
- `docs/agent-host-setup.md`: agent-side configuration guide (Tailscale + MCP client setup), audience-separated from the Windows guide.
- `README.md`: role-based entry points (device admin vs agent admin).
- `platforms/windows/scripts/diagnose.ps1`: read-only diagnostic that prints listening-address bind state, owning process, localhost / Tailscale-IP self-tests, MCP firewall rules with their interface filter, Tailscale adapter, last scheduled task result, **service log tails** (sections 9), and **recent Task Scheduler events** (section 10). Triages "agent host cannot reach the MCP services" in under a minute. Surfaced at the top of `docs/platforms/windows.md` § 7.
- Per-service log files at `platforms/windows/logs/{desktop-commander,windows-gui}.log` (gitignored). Both launchers append stdout + stderr so silent service failures (the hardest kind) are debuggable post-mortem.
- `scripts/check-ps-syntax.sh`: AST-parse all `.ps1` files in the repo via PowerShell 7's parser. Runs locally to catch syntax errors before pushing.

### Removed
- `setup-windows.ps1`: OpenSSH Server installation, default-shell registry tweak, `administrators_authorized_keys` setup, port 22 firewall rule.
- `docs/platforms/windows.md`: SSH key generation, `administrators_authorized_keys` placement, ssh-config setup, ssh test verification, file-transfer-via-http.server section. Doc is now Windows-administrator-focused (~150 lines, was ~500).

## [0.1.0] - 2026-05-06

Initial private release. Windows platform bridge.

### Added
- **Windows 11 platform bridge** (`platforms/windows/`)
  - `windows_gui_mcp.py`: FastMCP server exposing 17 tools over SSE on port 8766
    - Screen: `get_screen_size`, `take_screenshot`
    - Window: `list_windows`, `inspect_window`, `focus_window`
    - Mouse: `click`, `move_mouse`
    - Keyboard: `type_text`, `paste_text`, `press_key`
    - Process: `launch_app`, `kill_process`, `list_processes`
    - Shell: `run_powershell`
  - `setup-windows.ps1`: one-click installer covering Tailscale check, Node.js LTS, Python venv, firewall rules, and Task Scheduler auto-start for both MCP services
  - `requirements.txt` + `pyproject.toml` for installation
  - `claude-settings.json` reference config for the agent host's Claude Code
- **Tailscale-based cross-network connectivity** (works across LANs, no port-forwarding required)
- **desktop-commander** integration on port 8765 (community shell/file/process MCP via supergateway stdio→SSE bridge)
- **Architecture document** (`docs/architecture.md`) — defines the universal three-segment bridge model and the Universal Tool Set contract that all platforms must implement
- **Roadmap** (`docs/roadmap.md`) — version targets for macOS (0.2.0), Android (0.3.0), iOS (0.4.0), cross-device coordination (0.5.0), public OSS release (1.0.0)
- **Setup guide** (`docs/platforms/windows.md`) — operations manual in Chinese with troubleshooting checklist

### Security
- MCP ports (8765/8766) are restricted to the Tailscale network interface via Windows Firewall rules; not exposed to LAN or internet

[0.7.0-alpha]: https://github.com/metahub-tech/agent-fleet/releases/tag/v0.7.0-alpha
[0.6.15-alpha]: https://github.com/metahub-tech/agent-fleet/releases/tag/v0.6.15-alpha
[0.6.14-alpha]: https://github.com/metahub-tech/agent-fleet/releases/tag/v0.6.14-alpha
[0.6.13-alpha]: https://github.com/metahub-tech/agent-fleet/releases/tag/v0.6.13-alpha
[0.6.12-alpha]: https://github.com/metahub-tech/agent-fleet/releases/tag/v0.6.12-alpha
[0.6.11-alpha]: https://github.com/metahub-tech/agent-fleet/releases/tag/v0.6.11-alpha
[0.6.10-alpha]: https://github.com/metahub-tech/agent-fleet/releases/tag/v0.6.10-alpha
[0.6.9-alpha]: https://github.com/metahub-tech/agent-fleet/releases/tag/v0.6.9-alpha
[0.6.8-alpha]: https://github.com/metahub-tech/agent-fleet/releases/tag/v0.6.8-alpha
[0.6.7-alpha]: https://github.com/metahub-tech/agent-fleet/releases/tag/v0.6.7-alpha
[0.6.6-alpha]: https://github.com/metahub-tech/agent-fleet/releases/tag/v0.6.6-alpha
[0.6.5-alpha]: https://github.com/metahub-tech/agent-fleet/releases/tag/v0.6.5-alpha
[0.6.4-alpha]: https://github.com/metahub-tech/agent-fleet/releases/tag/v0.6.4-alpha
[0.6.3-alpha]: https://github.com/metahub-tech/agent-fleet/releases/tag/v0.6.3-alpha
[0.6.2-alpha]: https://github.com/metahub-tech/agent-fleet/releases/tag/v0.6.2-alpha
[0.6.1-alpha]: https://github.com/metahub-tech/agent-fleet/releases/tag/v0.6.1-alpha
[0.6.0-alpha]: https://github.com/metahub-tech/agent-fleet/releases/tag/v0.6.0-alpha
[0.1.0]: https://github.com/metahub-tech/agent-fleet/releases/tag/v0.1.0
