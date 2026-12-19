# 社媒发布操作手册（给 agent 的端到端配方）

> **读者**：在真机上跑「公众号 / 知乎 / 抖音」发布的 agent（含 `agent:device-operator-lead`）。
> **目的**：把「用哪些原语、按什么顺序、失败怎么降级」固定下来，减少临场试错。
> 判据纪律沿用 `AGENTS.md` §6：**结论要带读数，负向测试要断言原因**。
> 相关能力：`human_browser`（真账号浏览器）、`human_dom`（只读 DOM 定位，opt-in）、
> `devtools`（CDP 直连，win/mac 默认开启）、`clipboard_set_html` / `run_actions` / `wait_for`（win core）。

---

## 0. 一图流程

```
human_browser_open(profile=P, activate=True)
   └─ devtools.list_tabs(P) ── 目标页 background/frozen？→ activate_tab(P, url_part)
        └─ 填标题   : human_dom_fill(query="请在这里输入标题", text=..., profile=P)
        └─ 填正文   : clipboard_set_html(html) → press_key("ctrl+v") → wait_for(text=…)
        └─ 传图     : file_put(path, b64) → 触发上传 → 文件对话框（§4）
        └─ 校验     : eval_in_profile(P, verify_js, url_part=<目标页 url 子串>)（0 token、可断言）
        └─ 提交前   : hover_preview(x,y) 或不提交，交人确认
```

---


## 0.5 平台 × 原语适配矩阵（这份 SOP 到底覆盖了什么）

> 本文的**具体步骤**是按「**公众号网页**版（`mp.weixin.qq.com`）」写的——那是拿到最多真机验收的路径。
> 知乎也有端到端记录（见 §0.6）；真正没有记录的是**抖音**，所以抖音只给"该用哪套原语"，不写死步骤。

| 平台 | 形态 | 该用哪一端 | 该用哪套原语 | 真机验证 |
|---|---|---|---|---|
| 微信公众号 | **网页**（`mp.weixin.qq.com`） | `win-device` / `mac-device` + 浏览器 | `human_browser_open` → `human_dom_locate/fill/tap` + `clipboard_set_html` 粘正文 + `devtools.eval_in_profile(url_part/target_id)` 校验 | ✅ A 组 12/12、devtools 7/7、B2 四项全绿、§5 JS 真机跑过 |
| 知乎 | 网页（创作中心，Draft.js） | 同上 | 同公众号；保存提示 **20–40s** 才出现 ⇒ 等 45s 再判 | ✅ 端到端 11 步 9 成功、7 项机器复验全绿、正文 1240/1240（对方 lab，见 §0.6） |
| 头条 | 网页（`profile_v4`） | 同上 | 同公众号，但**必须验草稿是否落库**（见 §0.6） | ⚠️ 有读数：**草稿不落库** |
| 抖音（创作服务平台） | 网页 | 同上 | 同公众号 | ❌ **无记录** |
| 抖音（App） | 移动端 | `android-device` / `ios-device` | `dump_ui` / `find_elements` / `tap_element` / `wait_for`；输入用 `type_text`（Android 仅 ASCII） | ❌ 无（移动端只有桩级测试） |

> ⚠️ **公众号是网页，不是 PC 客户端**：微信 PC 客户端是聊天端，只在 B3（UIA 卡死回归）里出现过。
> 这决定了原语选择——网页内容**不在 UIA 树里**，`find_elements`/`tap_element` 对网页元素一律无效，
> 必须走 `human_dom` / `devtools` / `vision`（§3、§4 的修正就是这个原因）。

## 0.6 平台差异（带读数，来源见每条）

> 这是三个平台在**"草稿会不会被保存"**和**"富文本会不会被改写"**上的实测差异——
> 直接决定"填完能不能走"。读数来自对方 labs，我未直接读取其文件，按回执转录。

| 平台 | 草稿持久化 | 富文本改写 | 等待窗口 |
|---|---|---|---|
| 公众号 | **落库**：底部出现「已保存」 | 保留内联样式（`border-left` 实测 4px） | 保存很快 |
| 知乎 | **落库**：保存提示 **20–40s** 才出现 | 未记录改写 | **等 45s** 再判定，15s 会误判超时 |
| 头条 | **不落库**：页脚一直「草稿保存中...」，草稿箱「共 0 条内容」，**刷新即丢**（标题+正文全无） | **h2 → h1**（`class=pgc-h-forward-slash`）、内联样式被清洗，改由平台主题接管 | 无（等多久都不会落库） |

**头条这条最要紧**：按公众号配方"填完就走"会**静默丢稿**。

**不要给头条写"等 N 秒就算失败"的时间阈值**——形状不对：

| 平台 | 保存信号 | 时间阈值的后果 |
|---|---|---|
| 公众号 | 底部「已保存」**秒级**出现 | — |
| 知乎 | 保存提示 **20–40s** 才出现（实测）⇒ 等待窗口 45s | 小于 40s 会假阴性 |
| 头条 | 页脚**一直**「草稿保存中...」，等到 8s / 80s 都一样 | 等更久永远不会把失败等成成功 ⇒ 只会制造假阴/假阳 |

⇒ 正确判据是**终态判据**，三步缺一不可：

```
1) 等 45s（推导上界，见下）
2) eval 读「草稿箱条数」 → 必须 > 0
3) 若为 0：刷新该测试标签 → 标题与正文仍在？
   仍然为空 ⇒ 判「该平台不落库」，不要继续等
```

- **45s 是推导值，不是实测值**：取知乎实测保存上界（20–40s）的 1.1 倍，同时覆盖公众号的秒级保存；
  对头条它只是"给足机会"，**不是失败阈值**。
- **页脚文案不能当判据**（"草稿保存中..."在头条永不变化；它甚至可能是永不更新的 UI）。
- 头条实测（对方 lab §14，**90 秒轮询**，强度按对方口径）：

  | 观测量 | 采样 | 结果 |
  |---|---|---|
  | 页脚文案 | 9 个采样点（t=0/17/35/40/45/63/81/86…） | 全程都是「草稿保存中...」，**一次没变** |
  | 正文字数 `bodyChars` | 同上 9 个点 | 全程 **121**，稳定在编辑器里 |
  | 草稿箱条数 | **仅在轮询结束时读一次** | 「共 0 条内容 / 暂无草稿」 |

  ⚠️ **不要写成"每 5s 确认草稿箱 0 条"**：轮询期间对草稿箱标签的读取没拿到有效值——
  那是后台标签，第一次读返回 `frozen_background_tab`，`activate` 后 `document.body` 还没就绪
  （`js_exception`），再读才成功。**真正硬的时间维度证据是"页脚 + 字数 9 个采样点 + 结束时草稿箱 0 条"。**

- 另一组早期读数：粘完 `chars=125` 与平台底部「共 125 字」一致；刷新测试标签后标题与正文**全部丢失**。

**公众号正文根**：页面上有 3 个 `contenteditable`（`[0]` 标题 20 字、`[2]` 正文），
正文 = 最后一个 `.ProseMirror`；且需判 `editorLayout == "clean"`（见 §5、§5.1）。

**为什么网页端要用 `human_browser` 而不是 `agent_browser`**：真账号发布要求零自动化痕迹
（`navigator.webdriver` 等标志），`human_browser` 起的是宿主真实 Chrome；`agent_browser`
是 Playwright 托管浏览器。两者共享 profile 租约：**同一个 profile 串 = 同一份登录**。

**跨平台的共同纪律**（三个平台都适用）：

1. 提交前用 `eval_in_profile` 或 `find_elements` **校验草稿状态**，不要凭"操作成功"就点发布；
2. 任何"发布 / 群发 / 定时"都是不可逆动作 —— 交人确认（`team block --kind human_decision`）；
3. 页面结构变了不要硬重试：先 `take_screenshot` 记录现场，再回报。


## 1. 前置（每台设备一次）

| 项 | 检查 | 不满足怎么办 |
|---|---|---|
| 真账号 profile | `human_browser_open(url, profile="~/.fleet/<op-id>")` 用的是**同一个** profile 串 | 固定一个 profile，跨 run 复用登录；漏传会落到日常 Chrome |
| human_dom 就绪 | `list_capabilities()` → `human_dom.status == "enabled"` | 建 `~/.fleet/human-dom-ready` 并重启 server；扩展由 `human_browser_open` 自动装 |
| devtools 就绪 | `list_capabilities()` → `devtools.status == "enabled"` | 默认开启；若被 `.fleet/config.toml` 关掉则去掉覆盖 |
| 会话租约 | `acquire(holder_name=…)` → 保存返回的 `lease_token`，之后每个设备调用传 `lease_token` | 缺/错 token 会拿到 `device_leased` + `lease_token_required`，别硬闯；持有者带 token，其他 agent 等释放或换设备 |

---

## 2. 打开与定位（快、不猜）

```text
human_browser_open(url="https://mp.weixin.qq.com/…", profile=P, activate=True)
devtools.cdp_port(profile=P)        → ok=true / reason 分支（别缓存端口）
devtools.list_tabs(profile=P)       → 目标 tab 的 visibility
devtools.activate_tab(profile=P, url_part="…")   → 多命中报 PAGE_AMBIGUOUS（注意：activate_tab 用大写，eval_in_profile 用小写 page_ambiguous），别硬选
```

- `visibility == "unknown"` 不代表冻结，只代表探针超预算。
- **只读断言先 `activate=False`**（`eval_in_profile(js=…, activate=False, url_part=…)`）：
  真机实测浏览器忙时 `activate_tab` 会双次超时 6703ms，而同 profile 的
  `eval(activate=False)` **47–108ms** 就返回了。**只有"要往页面里输入/点击"时才需要 activate。**
- 激活失败按「可以继续但没焦点」降级（见 §6），不要重试到超时再判死整条链路。
- **页面导航用 `human_browser_open(url, profile=P)`**（它在现有窗口内导航并保护登录态/编辑器），
  **不要依赖 `press_key ctrl+l`**：真机上 CSDN 编辑器会吞掉 Ctrl+L，URL 输入落进编辑器、页面不跳转。
  若必须手输地址：先**点地址栏**（窗口顶部）→ `Ctrl+A` → 输入 → Enter。
- 元素在视口外时**不要**用 `press_key pagedown`（编辑器聚焦时滚的是编辑器）；用 `human_dom_scroll_into_view`。
- 页面内容不在 UIA 树里 → `find_elements` / `tap_element` 找不到**网页元素**是正常的，
  必须走 human_dom / devtools / vision；UIA 只在**系统对话框**（如文件选择框）那一段有用。

---

## 3. 填标题 / 填正文

**标题**（标准表单字段）：`human_dom_fill(query="请在这里输入标题", text=标题, profile=P)`
→ 返回 `{ok, verified, resolved_profile}`；`verified=false` 时**不要**继续，先 `human_dom_locate` 看实际元素。

**正文（富文本，必须保样式）**：

```text
# 0) 先确认焦点在**正文**（填完标题后焦点还在标题框，直接 ctrl+v 会把 h2 粘进标题！）
devtools.eval_in_profile(profile=P, url_part=…, activate=False,
                         js="document.activeElement?.className || ''")   → 应为正文编辑器
#    不是的话：human_dom_tap(正文区域) 或 tap 坐标，再复查一次

clipboard_set_html(content=html)     → ok=true 且 readback 通过；formats 应只有 ["HTML Format"]
press_key("ctrl+v")                  → 或放进 run_actions
# 粘完用 eval 读 innerText 验证（**不要**用 wait_for(kind="text")，见下）
devtools.eval_in_profile(profile=P, url_part=…, js="…正文根节点.innerText.length…")
```

> ⚠️ **网页编辑器上 `wait_for(kind="text")` 永远不会命中**：它走 UIA，而 Chrome 的网页内容
> 不在 UIA 树里（工具 docstring 已写明，真机实测 `find_elements` 对 Chrome 任何文本都返回
> `count=0`）。粘完正文那句 `wait_for` 必然等到 8s 超时；而 `run_actions` 默认
> `stop_on_error=true`，会把**已经粘成功**的批次判成失败。
> ⇒ 正文确认一律用 `eval_in_profile` 读 `innerText`；若仍想留在批量里，把该步的
> `stop_on_error` 设为 `false`。

- **不要**用 `type_text` 粘长正文：纯文本会丢 `border-left`、段间距、内联样式。
- `clipboard_set_html` 是**全局剪贴板**：写完到粘贴之间别让别的 agent 写剪贴板；也别同时 `paste_text`。
- 回读失败（`ok=false`）时**不要粘**，重试一次再降级到 `human_dom_fill`。

**一次调用完成**（减少往返与状态漂移）：

```json
run_actions(steps=[
  {"tool": "clipboard_set_html", "args": {"content": "<html>"}},
  {"tool": "press_key", "args": {"keys": "ctrl+v"}, "sleep_ms": 300}
], stop_on_error=true)
# 粘完单独调 devtools.eval_in_profile 读 innerText 校验（UIA 在网页上等不到文本）
```

> `run_actions` **整体校验**：任何一步拼错则一步都不跑；失败短路并把后续步标 `skipped`。
> 注意：批量里的 `wait_for` 超时会返回 `ok:false`，按 `stop_on_error`（默认 true）**短路整批**；
> 想让超时后继续跑后面的步，传 `stop_on_error=false`。

---

## 4. 传图（`upload_file_dialog` 暂无原语 —— 文档兜底）

**为什么不加专用工具**：文件选择对话框是系统窗口，结构随 Windows 版本/语言变；先用
`wait_for` + `run_actions` 组合即可，等真机上证明不稳再考虑做原语。

```json
run_actions(steps=[
  {"tool": "file_put", "args": {"path": "C:\\fleet\\cover.png", "content_b64": "<b64>"}},
  {"tool": "human_dom_tap", "args": {"query": "上传", "profile": "<同一个 P>"}},
  {"tool": "wait_for", "args": {"kind": "window", "target": "打开", "timeout_ms": 5000}},
  {"tool": "type_text", "args": {"text": "C:\\fleet\\cover.png"}, "sleep_ms": 150},
  {"tool": "press_key", "args": {"keys": "enter"}},
  {"tool": "wait_for", "args": {"kind": "window_gone", "target": "打开", "timeout_ms": 5000}},
  {"tool": "wait_for", "args": {"kind": "window_gone", "target": "打开", "timeout_ms": 5000}}
# 缩略图另用 devtools.eval_in_profile 读（见下）
])
```

要点与坑：

- **「上传」按钮是网页元素，`tap_element`/`find_elements` 找不到它**（UIA 只看得见 Chrome 窗口，
  看不见网页 DOM）。用 `human_dom_tap(query=…)`、`vision_tap` 或坐标；UIA 只在**系统文件对话框**
  那一段才生效（所以下面 `wait_for(kind="window", target="打开")` 是对的）。
- 对话框标题随语言不同（中文「打开」/ 英文 "Open"）；先用 `wait_for(kind="window", target="打开")` 确认它真的起来了，再输入。
- **路径必须完整**（含盘符）；部分对话框不接受纯文件名。
- 中文路径建议用 `paste_text` 而不是 `type_text`（避免输入法/编码问题）。
- 输入后按 `enter`，然后**必须**用 `wait_for(kind="window_gone", target="打开")` 确认对话框真的关掉——
  没关就去点下一步，点击会打在对话框上（`*_gone` 变体在四个平台都支持）。
- 上传后**必须**用 `eval_in_profile`（读 `img` 数量或 `background-image`）确认缩略图出现——
  网页内容上 `wait_for(kind="text")` 等不到（同 §3）。

---

## 5. 提交前校验（0 token、可断言）

用 `devtools.eval_in_profile` 跑一段只读 JS，把读数带回来（对应 device-operator 的 `verify-draft`）。

> **真账号 profile 常有几十个标签页**（实测 33 个）：必须带 `url_part=`（取自 `list_tabs` 的 url 子串）
> 或 `target_id=`，否则返回 `page_ambiguous`——这是刻意不猜，不是故障。

```javascript
(() => {
  // ⚠️ 公众号编辑页有 **3 个 contenteditable**（实测）：
  //   [0] .ProseMirror len=20   ← 装的是**标题**（与 #title 的值一致）
  //   [1] original_primary_tips_inp len=0
  //   [2] .ProseMirror len=1343 ← 这才是**正文**
  // `querySelector('[contenteditable]')` 返回第一个 ⇒ 会把标题长度当正文字数。
  // 取**最后一个** `.ProseMirror`（或换成你自己确认过的正文根选择器）。
  const roots = [...document.querySelectorAll('.ProseMirror')];
  const rootLens = roots.map((r) => (r.innerText || '').length);
  // 取"最后一个"只在页面上只有编辑器本身（标题 + 正文 = 2 个根）时成立；
  // 弹层/裁剪对话框里也可能挂 ProseMirror，排在正文之后就会选错。
  const editorLayout = roots.length === 2 ? 'clean' : 'unexpected';
  const body = roots.length ? roots[roots.length - 1] : null;
  const text = (body?.innerText || '');
  const h2 = body ? body.querySelector('h2') : null;
  return ({
  // chars 含块间换行/空白（真机实测：raw=1346 / trim=1343 / nonblank=1240）
  // ⇒ **判据用 charsNonBlank**，chars 只用于显示与前后差值。
  editorRoots: roots.length,
  editorLayout,
  rootLens,
  chars: text.trim().length,
  charsNonBlank: text.replace(/\s/g, '').length,
  h2Count: body ? body.querySelectorAll('h2').length : 0,
  imgCount: body ? body.querySelectorAll('img').length : 0,
  // 用 computed 而不是 .style：编辑器若把 border 挪进 class，.style 会是空串而 computed 仍有值
  h2BorderLeft: h2 ? getComputedStyle(h2).borderLeftWidth : '',
  gaps: (() => {
    const ps = body ? [...body.querySelectorAll('p')] : [];
    return ps.slice(1).map((p, i) =>
      Math.round(p.getBoundingClientRect().top - ps[i].getBoundingClientRect().bottom));
  })(),
  markers: {
    mojibake: /\uFFFD/.test(document.body.innerText),
  },
  });
})()
```

> **`ok` 不是完成**：`press_key` / `human_dom_tap` 返回 `ok=true` 只说明调用按契约返回；
> 效果必须**再读一次**（`innerText` / `img` 数量 / 字数差值）。焦点不在正文时 `ctrl+v` 会粘进标题，
> 而调用本身仍返回 `ok=true` —— 这类「成功但不对」只能靠回读发现。

判据（与对方基线一致）：

| 字段 | 判据 | 注意 |
|---|---|---|
| **`charsNonBlank`** | 与稿源的**非空白字符数**一致 | 夹具是 22；**不要**用 `chars`（含块间换行，夹具会给 27） |
| `chars` | 只用于显示与"粘前/粘后差值" | 真机实测同一稿：raw 1346 / trim 1343 / nonblank 1240 |
| `h2Count` / `imgCount` | 与稿源匹配 | ✅ |
| `h2BorderLeft` | 期望 `4px` | 用 `getComputedStyle` 取（内联或 class 都成立） |
| `markers.mojibake` | `false` | ✅ |
| `gaps` | **仅 B2 夹具**可用 20–34px | 真实稿子里见过 78（标题后/大段间）与 12（列表项间）——对任意草稿应"与稿源结构逐段比对"或只看"`>0` 且稳定" |

> **`editorLayout` 必须为 `clean`（`editorRoots === 2`）才算可信**：若页面挂了额外 ProseMirror
> （插入视频/模板弹层、图片裁剪对话框里的富文本），它可能排在正文之后 ⇒ `last` 会选错；
> 遇到 `unexpected` 时用下面 §5.1 显式指定正文根。

> 这套 JS 已在真机 1343 字草稿上原样跑过：`chars=1343, h2Count=7, imgCount=2, h2BorderLeft=4px, mojibake=false`
> —— **取最后一个 `.ProseMirror` 这条修复真机成立**（标题是 20 字，没被误读）。

> **别拿页面底部的「正文字数」计数器当判据**：它是编辑器自己的统计口径，与 `innerText` 长度
> 不一致（真机见过 15 vs 20）。用**粘前/粘后的 `charsNonBlank` 差值**。
**样式三项**（`h2[].borderLeft`、段间距、封面 `background-image`）只用于 diff，不进工具契约。

### §5.1 显式正文根（`editorLayout == "unexpected"` 时用）

```javascript
// 用你自己在真实页面上确认过的正文根替换下面的启发式；
// 示例：正文是"标题之外那个文本明显更长的 ProseMirror"
(() => {
  const roots = [...document.querySelectorAll('.ProseMirror')];
  const body = roots.filter((r) => (r.innerText || '').trim().length > 200).pop() || null;
  return { ok: !!body, chars: (body?.innerText || '').trim().length };
})()
```

---

## 5.2 公众号封面：一键生成（**零上传**）+ 两条判据教训

真机闭环流程（无调试模式，全 OS 点击；来源 operator 2026-11-28）：

```
1) `human_dom_scroll_into_view(selector=".select-cover__btn")`（或 `query`）
   → 返回**滚动后重算**的 `value.screen.center`，直接拿来 tap
   （旧做法"点空白失焦 → Ctrl+End → 轮询 rect"已废：依赖页面布局，且元素在视口外时 rect.y 会是 2657）
2) 点封面区 → 菜单：从正文选择 / 从图片库选择 / 微信扫码上传 / 一键生成封面
3) 点「一键生成封面」→ 面板显示"正在根据文章内容生成封面…"
4) 等 ~40s（轮询 body text 出现"已为你生成封面"即完成）
5) hover 生成图 → 「调整 / 使用」→ 点「使用」
6) 「编辑封面」→ 右侧两个预览（2.35:1、1:1）→ 点「确认」
7) **点「保存为草稿」**   ← 少这一步等于白做
8) 刷新验证：封面仍在（历史版本显示「手动保存 …」）
```

### 教训 1：封面不能用**文本**判据

「拖拽或选择封面」这段文案**一直存在于 DOM**（哪怕封面已设成图）⇒ 文本判据会误判"没设"。
骨架占位也可能是 `img`。**正确判据是"该区域里出现了真图、且尺寸/域名符合预期"**：

```text
human_dom_read_images(selector="<封面容器>") → 看 images[].box / natural（宽高比 2.35:1 或 1:1）
```

⇒ 判据必须锚在"人能看到的那件事"上（呼应 §5「ok 不是完成」）。

### 教训 2：公众号「自动保存」**不覆盖封面**

封面变更必须**显式点「保存为草稿」**；只等自动保存就刷新，封面会回退成"拖拽或选择封面"。

## 5.2.1 「封面设没设」的判据矩阵（**不能跨平台套用**）

| 平台 | 封面形态 | 可靠判据 | 反例（会误判） |
|---|---|---|---|
| 公众号 | CSS `background-image` | **`kind="background"` + `src` 域名 + `box.width`** | 用 `natural` 恒为 null（背景图没有原始像素） |
| 知乎 | `<img>`（未 hover 时模糊占位） | **`natural`（原始像素）+ `src` 域名** | "虚线+蓝点"看着像没设，其实 img 已是我们的图 |
| 头条 | `<img>` | img 计数 + `src` 域名 | — |
| CSDN | `<img>` 但**懒加载** | **先 `scroll_into_view` 再 `read_images`**（实测：`i-blog.csdnimg.cn/direct/…`，`box=160px`） | 未滚动时区域未渲染 ⇒ 返回 0 张，会被误读成"没设" |

### ⚠️ 更新扩展后的生效顺序：重烤 → 扩展重载 → **目标页 F5**

真机（2026-11-28）：`chrome://extensions` 点 ↻ 之后，`human_dom_status` 仍报 `ext_version=3 / ext_ok=false`；
**再对目标页按 F5** 才变成 `ext_version=4 / ext_ok=true`。

⇒ 四步缺一不可：**重烤副本 → 扩展重载 → 目标页 F5 → 再验证**。
根因：content script 的生命周期跟着页面走（与服务重启后需 F5 同一根因）。

**版本判据**：`ext_ok == false` 是"落后"的通用信号；`ext_outdated` 只在该 op 为新版独有时出现
（老版本已实现该 op 时调用照常成功，不会报）。

### ⚠️ 服务重启后：先按 F5 刷新目标任务页

真机（2026-11-28）：服务重启后，**已打开的标签页里 content script 不会自动重连**，表现为

```
human_dom_status → connected=true, ext_ok=true      ← 扩展连上了
human_dom_read(selector="body") → {"reason":"no_tab_for_profile"}   ← 但没有可用 tab
按 F5 刷新该页 → 立刻恢复
```

⇒ `connected`（扩展↔桥）与"有没有可用标签页"（content script）**会不同步**。
`human_dom_status` 现在每个 profile 回报 `tabs_connected` 与 `tabs[]`（url/active/focused），
`no_tab_for_profile` 也带 `hint` 直接说"先 F5"。
**纪律：重启后先刷新目标页，再开始操作；不要把它当成"扩展坏了"。**

### 「找封面容器」的三级策略（不要赌 class 名）

真机：头条 `[class*=cover]` 恒为 **0 张**，`[class*=publish]` 才有 5 张；CSDN 的 class 也是哈希。
⇒ 按 class 子串找容器在多个平台不可靠。按可靠性排序：

| 级 | 做法 | 适用 |
|---|---|---|
| 1 | `scroll_into_view(元素)` → 用返回的 `value.screen.box` 当 `region` → `read_images(region=…)` | **首选**，不依赖 class，且顺带解决懒加载 |
| 2 | `read_images(selector=…)` | 选择器确定且稳定时 |
| 3 | 整页 `read_images()` + **平台图床域名 + `box.width ≥ 100`** | 兜底，排除 24px 工具栏图标 |

> `region` 是**屏幕像素**（与 `tap` 同空间）；工具内部会换算到视口再做相交判断。

> 2026-11-28 三行均已实测命中：公众号 `background`（8/8）、知乎 `natural`（1200×675）、
> CSDN `先滚后读`（8/8，`exit 0`，只读未点发布）。

> 补充（2026-11-28 掘金）：**图床域名白名单必须按"实测到的 src 具体域名"写，不能按主域猜**。
> 两次踩坑：① 把 `juejin.cn` 加进白名单 → 误命中 `lf-web-assets.juejin.cn` 的 178×16 CSS 图标；
> ② 改成只认 `byteimg.com` → 又漏了真实封面 `p0-xtjj-private.juejin.cn`。
> **正确做法**：把实测到的 src 域名都列上（本例 `xtjj-private.juejin.cn` + `byteimg.com`），
> 并配尺寸下限（`height ≥ 45`）；**不要用主域兜大范围，也不要凭印象裁剪子域**。

> 两条元规则：
> 1. **判据锚在"人能看到的那件事"**（真图出现、尺寸对），不锚在文案（文案常驻 DOM）；
> 2. **同一判据不能跨平台复用**——同一现象（"没看到图"）在不同平台的成因不同。

## 5.2.2 「保存草稿」是按平台不同的（**不要写成通用纪律**）

> 2026-11-28 文档层面的翻车：一条"封面必须显式保存草稿"被复制到五个平台的 SKILL，
> 但对知乎/头条/掘金是错的（头条甚至没有保存按钮）。**平台特例不能写成通用纪律。**

| 平台 | 保存行为 | 封面判据前的动作 |
|---|---|---|
| 公众号 | **必须**点「保存为草稿」；只等自动保存 → 刷新即丢 | 设封面 → 保存为草稿 → 刷新确认 |
| CSDN | **必须**点「保存草稿」；不点 → 刷新后 `read_images` 0 张 | 上传 → 保存草稿 → 刷新确认 |
| 知乎 | 自动保存，**不需要** | 直接读 `natural=1200×675` |
| 头条 | **没有保存按钮**；自动保存但 **F5 即丢** | 同一会话一次做完，中途不要刷新 |
| 掘金 | 自动保存，且草稿**持久**——但必须用 `/editor/drafts/<id>` 打开；`/editor/drafts/new` 每次都是空白新稿（曾被误判成"不持久"） | 封面判据要在**面板打开时**读 |


## 5.3 各平台正文输入的差异（2026-11-28 实测）

| 平台 | 正文编辑器 | `human_dom_fill` 可用？ | 正确做法 |
|---|---|---|---|
| 公众号 | ProseMirror（有 placeholder） | ✅ | `fill` 或 点+粘贴 |
| 知乎 | Draft.js | ✅ | `fill` / 点+粘贴 |
| 掘金 | **CodeMirror，无 placeholder** | ❌ `target_not_found` | `scroll_into_view(".CodeMirror")` → `tap(center)` → `clipboard_set_html` → `press_key ctrl+v` → `human_dom_read(".CodeMirror", text)` 回读长度 |
| CSDN | 自定义富文本 | 视是否有可定位文案 | 同上，点+粘贴最稳 |

> 判据：**`fill` 失败时先看 reason**——`target_not_found`（找不到）vs `target_not_editable`（找到但不可编辑）。
> 两者都指向"改用点+粘贴"，而不是反复重试。

## 5.4 掘金：配置在「发布」按钮打开的**面板**里（红线在「确定并发布」）

**只读证据**（`human_dom_read(selector="body", mode="html")`，先于任何点击）：

```html
<button class="…tu-btn"> 发布 </button>
<div class="panel" style="display: none;">
  <div class="title">发布文章</div>
  …分类 / 添加标签 / 文章封面 / 收录至专栏 / 创作话题 / 编辑摘要…
```

⇒ **「发布」只是把 `display:none` 的面板打开**，不是发布动作；真正的发布键在面板底部：**「确定并发布」**。

| 字段 | 必填 | 控件 | 实测 |
|---|---|---|---|
| 分类 | ✅ | 8 个按钮（后端/前端/Android/iOS/人工智能/开发工具/代码人生/阅读） | 点选即可 |
| 添加标签 | ✅ | 下拉搜索（提示"你还能添加 N 个标签"） | 输入 → 点选 → chip |
| 文章封面 | ❌ | 「+ 上传封面」（建议 192×128） | **不需要原生对话框**：`human_dom_set_file(selector="input[type=file]", index=1)` 直接成功（index=0 是正文图 input，处于 hidden）；判据必须在**面板打开时**取——面板关闭后 DOM 里没有封面图 |
| 收录至专栏 | ❌ | 下拉，最多 3 个 | — |
| 创作话题 | ❌ | 下拉，最多 1 个 | — |
| 编辑摘要 | ✅ | textarea（0/100） | `fill(query="", css="textarea")` 可用 |
| — | — | 取消 / **确定并发布** | **只允许点「取消」** |

⚠️ **红线**：**「确定并发布」是不可逆动作**，必须交人确认（`team block --kind human_decision`）；
agent 可以做完配置并停在它之前。另一条红线：**原创声明**（公众号）同理，不代勾。


### ⚠️ 原创声明：**必须发表前声明，发表后无法补**（2026-12-01 实测）

真机路径：`发表记录 → 顶部「原创」→ /cgi-bin/appmsgcopyright?action=orignal&type=1`，
「文章原创」列表**只包含发表前声明过**的文章；未声明的文章不在列表里，页面也没有"补声明"入口
（只有「转载设置 / 转载数据」）。

⇒ 想让它带原创标识只能**删除重发**（会重置阅读数据）。
**顺序纪律：先声明原创 → 再发表**；群发通知同理（用户新规范：① 声明原创 ② 群发通知开启）。

## 5.5 公众号配置项速查（弹层，2026-11-28 实测）

| 配置 | 入口/形态 | 关键约束 |
|---|---|---|
| 合集 | 弹层：下拉「请选择合集」；链接「清空 / 创建新合集」；确认/取消 | **每篇文章最多 1 个合集** |
| 留言 | 弹层：开关 ON；谁可以留言 = 所有人 / 已关注的人 / 已关注 7 天及以上；自动精选留言 ON | 默认值以账号设置为准，改动前先 `read` 现状 |
| 原文链接 | 弹层：`input[placeholder*='原文链接']` + 确定/取消；`fill(css="input[placeholder*='原文链接']", text=url)` 可用 | 设完设置行文本变成 URL |
| 原创声明 | 弹层：**勾选法律协定 + 确定** | ⚠️ **代账号主体作承诺，必须交人确认**（`team block --kind human_decision`），agent 不代勾 |
| 封面 | 见 §5.2 / §5.2.1 / §5.2.2 | 判据按平台组合；**保存行为逐平台不同**（§5.2.2） |

> **坐标不可照抄**：弹层里的「确定」位置随内容高度变化——每次用 `vision_locate("确定")` 现取；
> 公众号设置行的可点区域在 x≈866~890（标签在 x≈708，x≈1220 是空白）。

> 通用：弹层里的"下拉 + 单选"用 `read(mode="attrs")` + `read(mode="count")` 判状态，**不要靠文案**
> （按钮文案常驻 DOM，会被误读成"未设置"）。

### 掘金两条新坑（2026-11-28 实测）

1. **`fill(css="textarea")` 会命中 CodeMirror 的隐藏 textarea** —— 正文会被写进摘要框。
   正确选择器：`div[class*=panel] textarea`（或 `.summary-box textarea`）。
2. **封面的 `set_file(index=1)` 必须在「发布文章」面板打开后调** —— 面板没开时 input 存在、
   返回 `ok:true`，但**界面没有变化**（又一次"报成功但没效果"）；判据也要在面板打开时取。

### 「找动作块，不是标签」（2026-11-28 两例）

很多控件**文本标签本身不可点**，点它不弹层；真正可点的是旁边的按钮/动作块：

| 场景 | 错误目标 | 正确目标 |
|---|---|---|
| 知乎话题 | `scroll_into_view(query="文章话题")` 返回**标签文本** box（宽 110），点它不弹层 | 右侧「添加话题」按钮 `box=[665.5,711,180,38]` |
| 公众号设置行 | 标签在 x≈708 | 可点区 x≈866~890（`x≈1220` 是空白） |

⇒ 定位到文本后，**先确认它是不是动作块**（看 `box` 尺寸/相邻按钮），或用 `read(mode="attrs")` 看 class/tag。

## 5.8 头条发布项（2026-11-28 实测，只读页面文本）

| 项 | 形态 | 初始态 | 风险 |
|---|---|---|---|
| 展示封面 | 单图（默认）/ 三图 / 无封面 + 「+」上传 | 单图 | — |
| 添加位置 | 下拉「标记城市…」 | 未加 | — |
| **投放广告** | 单选：●投放广告赚收益 / ○不投放 | **默认"投放"** | 涉及收益，改动前先 `read` 当前态并说明 |
| **声明首发** | ☐ 头条首发（72 小时内仅头条发布可享分成） | 未勾 | **human-confirm**：对外承诺 |
| 合集 | 添加至合集 | 未加 | — |
| **允许赞赏** | 入口显示「今日还有 N 次机会」 | 未开 | **human-confirm**：变现 + 次数限制 |
| 同时发布微头条 | 开关 | 未开 | 与发布行为绑定，默认不动 |
| **作品声明** | 七选项（取材网络/引用站内/个人观点/AI/虚构/投资/健康医疗） | 未选 | **human-confirm**：合规声明 |

> **平台侧额度读数**：头条「今日还有 N 次机会」、CSDN「今日发文额度还有 N 篇」是平台自己暴露的配额，
> 比自记台账权威 ⇒ 额度类判断优先读页面。

### 五平台草稿持久化对照（2026-11-28 收尾扫描）

| 平台 | 持久化 | 判据/打开方式 |
|---|---|---|
| 公众号 | ✅ | 底部「已保存」；必须显式保存 |
| CSDN | ✅ | 必须显式保存草稿 |
| 知乎 | ✅ | 自动保存 |
| **掘金** | ✅ | **用 `/editor/drafts/<id>` 打开**；`/drafts/new` 是新稿（不是"不持久"） |
| 头条 | ❌ | 自动保存但 **F5 即丢** ⇒ 同会话一次做完 |

> **"看起来不持久"先怀疑"打开方式"**：判据是"用内容 id 重新打开还看不看得到"，
> 不是"刷新当前 URL 试试"——后者只能证明"当前 URL 不是这份内容"。

## 5.6 五平台发布前就绪检查（2026-11-28 实测状态）

> 检查器是操作员侧的 `check-publish-ready.py --platform <p>`：**只读、不点发布**、退出码 0/1/2。

| 平台 | 结果 | 备注 |
|---|---|---|
| 公众号 | **8/8**（3 次一致） | 封面 `background` + `mmbiz` 域名；必须显式保存草稿 |
| CSDN | **8/8**（3 次一致） | 封面 `i-blog.csdnimg.cn`；标签 chips；保存草稿后才持久 |
| 知乎 | **6/6** | 封面 `natural=1200×675`（未 hover 是模糊占位） |
| 头条 | **6/6** | **草稿 F5 即丢** ⇒ 必须同一会话一次做完 |
| 掘金 | 7/8（待补） | 封面判据**必须在「发布文章」面板打开时取**，关掉面板 DOM 里没有封面图 |

### 头条的一次性流程（不能中断）

```
导航 → fill 标题 → fill 正文 → 滚到「优质的封面有利于推荐」
→ 点封面「+」→ 抽屉「免费正版图片」→ 选图 → vision_locate("确定") → 点
→ check-publish-ready.py --platform toutiao
```

> `fill` 可能返回 `verify_inconclusive`（富文本拆块），此时**先用 `read` 确认**——
> 头条实测：返回 inconclusive 但标题其实已写入，`read` 一致。**不要重试**（会覆盖）。

## 5.7 知乎发布设置面板（2026-11-28 实测）

面板项（都在编辑页右侧「发布」前可配置，非发布动作）：

| 项 | 形态 | 实测做法 / 判据 |
|---|---|---|
| 添加封面 | 预览框 + 上传（JPEG/JPG/PNG） | 判据看 `natural=1200×675`（未 hover 是模糊占位） |
| 投稿至问题 | 下拉 → **问题列表**（标题 + 「N 回答·M 关注」+ 浏览量） | ⚠️ 选一个 = **把文章作为该问题的回答投稿**（近红线，需人确认） |
| 创作声明 | 下拉，**两个选项**：「包含 AI 辅助创作 作者对内容负责」/「无声明」（默认后者） | ⚠️ 选前者 = **替账号对外声明用了 AI**；不是"原创/转载" |
| **文章话题** | 搜索框 + 右侧「添加话题」按钮 | ✅ 已验证：`fill(css="input[placeholder*='搜索话题']", text="人工智能")` → 下拉出现候选 → 点第 1 条 → 行内出现话题 chip |
| 定时发布 | 开关（默认关；点开才出现时间控件） | 开关型，改前先 `read(mode="attrs")` 确认当前态 |
| 送礼物设置 | 开启/关闭 | 同上 |
| 内容来源 | 添加来源 | — |

> **下拉/开关类配置的通用纪律**：先展开、只读选项文本（`read(mode="count"/"attrs")`），确认语义后再点。
> 真机两例：知乎「创作声明」不是原创/转载而是"包含 AI 辅助创作"；「投稿至问题」是问题列表、
> 选中即等于把文章作为该问题的回答投稿。**选项语义与常识不符时，误点的代价可能是对外表态。**

> **话题这一项再次印证「找动作块，不是标签」**：`scroll_into_view(query="文章话题")` 返回的是
> **标签文本**的 box（宽 110，点它不弹层）；真正的输入框是 `input[placeholder*='搜索话题']`，
> 提交按钮在右侧那块。⇒ 定位到文本后先确认它是不是动作块。

## 5.9 CSDN 发布项（2026-11-28 实测，只读页面文本）

| 项 | 选项 | 默认 |
|---|---|---|
| 分类专栏 | 「新建分类专栏」+ 已选区 | 未选 |
| **文章类型** | 原创 / 转载 / 翻译 | **原创**（合规声明档） |
| **创作声明** | 无声明 / …（弹层） | 无声明 |
| **文章备份** | 「同时备份到 GitCode」+ **GitCode 用户协议/隐私政策** | 关 ⇒ ⚠️ 打开 = 同意第三方协议并自动建号 |
| **可见范围** | 全部可见 / 仅我可见 / 粉丝可见 / VIP 可见 | 全部可见 |
| 文章模板 | 默认 / 简洁 / 墨衍 | 默认 |
| 多平台发布 | 否 / 是 | 否 |
| 参与活动/话题 | 请选择创作活动 / 创作话题 | 未选 |
| **发文额度** | 「今日发文额度还有 N 篇」 | 平台侧额度读数 |
| 底部 | 保存草稿 / 定时发布 / **发布博客** | 发布键不可点 |

## 5.10 不可逆删除前的三步存档（公众号/CSDN/知乎通用）

删除/重发前必须完成（**缺一不可**）：

```
1) read(selector=".rich_media_content", mode="html")   # 原文 HTML（保图位与 H2）
2) read_images()                                        # 图床 URL + natural/box（封面证据）
3) read(selector="body", mode="text")                   # 全文纯文本（重发后 diff）
```

存到 `tasks/<id>/build/archive-<timestamp>/`，并在 REPORT 登记「删了什么 / 何时删 / 存档在哪」。

> 为什么不能只留源料：**编辑器里手工调过的排版（如分段粘贴边界）源料恢复不出来**；
> 而删除恰恰发生在"发现不对"时——最需要对照物的时刻。

## 6. 失败降级表

| 现象 | 判定 | 下一步 |
|---|---|---|
| `reason: "uia_timeout"` | 无障碍提供者忙/挂 | 重试一次；仍失败则 `take_screenshot` + 坐标 |
| `find_elements` 查不到中文 | 「一字一节点」 | 已自动合并（看 `merged:true`）；仍无 → `vision_locate` |
| `clipboard_set_html` `readback_failed` | 剪贴板内容没保住 | **不要粘**；重试一次；再降级 `human_dom_fill` |
| 激活超时（`cdp_timeout`，约 3s 后重试一次） | 浏览器忙（真机实测：忙时 3.1–3.3s 超时，闲时 296ms） | **按"可以继续但没焦点"处理**：只读 `eval_in_profile(activate=False, url_part=…)` 仍可用；粘贴/输入类动作必须先用 `wait_for(kind="foreground")` 或 `list_tabs` 重新确认前台，再继续。**不要**因为一次激活失败就判定整条链路失败（最坏 3+0.2+3≈6.2s） |
| `eval_in_profile` `frozen_background_tab` | 后台 tab 冻结 | `activate_tab` 后重试 |
| `eval_in_profile` `page_ambiguous` | 多 tab 且未指定目标页 | 从 `list_tabs` 取目标页 url 子串，带 `url_part=` 重试 |
| `wait_for` `probe_failed` | **一次都没探成**（探测本身报错，条件从未被评估） | 调大探测预算（`FLEET_WAIT_PROBE_BUDGET`）或看 `last_error`；**别**当成"条件不成立"去重试 |
| `wait_for` `timeout` | 条件没在预算内成立 | 截图看实际状态；别原地重试超过 2 次。**注意**：`text` 探测若单次超预算（默认 4s，`FLEET_WAIT_PROBE_BUDGET`）也会表现为 timeout —— 重窗口可先把预算调大再等，或改用 `kind="window"` |
| `device_leased` | 别的持有者占着设备（缺/错 `lease_token`） | 持有者传 `lease_token`；否则等 `auto_release_in_seconds` 或让持有者带 token release |
| 平台风控/验证码 | — | **停手**，交人（`team block --kind human_decision`） |

---

## 7. 节奏与风控（真账号操作纪律）

- 同一账号**不要**高频批量发布；动作之间留真实间隔（秒级，不是毫秒级）。
- 一旦出现滑块/验证码/异常登录提示：**立即停止自动化**并上报，不要尝试绕过。
- 只在自有设备、自有或已授权账号上使用；发布前如需人工确认，用 `hover_preview` 把落点给人看。
