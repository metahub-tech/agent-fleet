# 附录：agent-fleet 侧工具语义与判据纪律

> 可直接嵌入交付文档。面向"用 agent-fleet 在真实网站上操作"的执行者。
> 版本：2026-11-28（对应 build `808efaf` 之后的语义）。

## A. 工具语义速查（与"能不能用"无关，只讲"结果怎么读"）

### A1. `fill` 的三种失败语义（**别把假红当真失败**）

| 返回 | 含义 | 动作 |
|---|---|---|
| `{ok:true, verified:true}` | 回读在被点元素里匹配到片段 | 可继续 |
| `{reason:"target_not_found"}` / `{reason:"target_not_editable"}` | 定位阶段就失败，**没写** | 换"点 + 粘贴"（`scroll_into_view` → `tap` → `clipboard_set_html` → `ctrl+v`） |
| `{reason:"write_failed"}` | 探测显示元素里没出现文字，**很可能没写** | 可重试 |
| **`{reason:"verify_inconclusive"}`** | 元素里**有文字但匹配不到**（富文本拆块/插入标记）——**写入可能已成功** | **不要重试**；先用 `human_dom_read` 独立确认 |

回读匹配已做归一化（去空白/零宽字符）与"首尾双端"比对，能消掉大部分 Draft.js/ProseMirror 的假红；
但**"回读通过"仍不等于"内容正确"**。

### A2. `human_dom_read` 的模式

| mode | 返回 | 备注 |
|---|---|---|
| `text`（默认） | 原文文本（**不做归一化**） | 带 `length/total_length/truncated` |
| `html` | 第一个匹配元素的 **innerHTML** | 带 `truncated` |
| `attrs` | 多个属性（`attrs="src,class,…"`） | 用来"先证明选择器命中的是谁" |
| `count` / `exists` | 数量 / 是否存在 | 判"有没有" |
| `rect` | 视口矩形 + **屏幕坐标** | 屏幕坐标可直接给 `tap` |

- `index=N`：取第 N 个匹配（选择器先命中装饰元素时用），越界报 `index_out_of_range`；
- **未知 mode 一律 `bad_request`**，不会静默降级成 `text`。

### A3. `human_dom_read_images`（判"图在不在"）

返回 `images[]`：`{src, kind:"img"|"background", box, screen, natural, alt}`，按面积降序。

- `kind="img"` → 判据用 **`natural`（原始像素）** + `src` 域名；
- `kind="background"` → CSS 背景图**没有** `natural`（恒 null）⇒ 用 **`box.width` + `src` 域名**；
- **只反映当前 DOM 里已渲染的图**：懒加载区域先 `scroll_into_view` 再读；
- `region` 用**屏幕坐标**（与 `tap` 同空间），内部换算到视口。

### A4. `human_dom_scroll_into_view`

滚完**重新读取** rect 并换算屏幕坐标返回（`value.screen`），并给 `in_viewport` / `scroll_delta`。
**不要用滚动前的 rect 去点。**

### A5. `human_dom_set_file`

失败原因细分：`input_disabled` / `input_readonly` / `input_hidden` / `input_rejected` / `file_input_not_found`。
注意：**input 存在且 `ok:true` 不代表效果发生** —— 例如下拉面板未展开时可能"塞进去了但界面没变"，
必须在目标 UI 打开的状态下调用，并**用 `read_images` 等独立读数确认**。

### A6. `human_browser_open` 的 `navigated` 是三态

| 值 | 含义 | 动作 |
|---|---|---|
| `true` | 实测到目标标签页 | 可继续 |
| `"pending"` | 已发起导航但未实测到（可能仍在加载） | **不要重复导航**；用 `human_dom_status` 的 `tabs[]` 确认 |
| `false` | 明确未发起 / 发起失败 | 可重试或改用手动导航 |

`opened` 只回**实测**到的 url（没实测到就是空串），`requested_url` 才是入参。

### A7. 状态字段的适用范围

| 字段 | 回答 | 不回答 |
|---|---|---|
| `ok` | 工具按契约返回了结果 | **你要的效果发生了** |
| `connected` | 扩展 ↔ 桥连通 | 有没有可用标签页（看 `tabs_connected`） |
| `ext_ok` | 扩展版本是否落后（通用判据） | 具体某个 op 是否可用（老版本已实现该 op 时调用照常成功） |
| `natural` | 图片原始像素 | CSS 背景图（恒 null） |
| `ms`（审计） | 墙钟，含排队 | 工具执行耗时 |

## B. 判据纪律（八条）

1. **判据锚在"人能看到的那件事"上**：`fill` 的 `ok/verified` 都不算，独立 `read` 读回才算。
2. **同一判据不能跨平台复用**：公众号/知乎/头条/CSDN/掘金的封面判据各不相同。
3. **判据依赖页面状态**：掘金封面要在面板打开时判；CSDN 懒加载区要先滚动。
4. **图床白名单按实测 src 写**，不按主域猜（会误命中 CSS 图标）、也别凭印象裁剪子域（会漏真实图）。
5. **坐标别照抄，且要"找动作块，不是标签"**：弹层按钮位置随内容高度变化，每次 `vision_locate` 现取；
   另外文本标签本身常常不可点（点它不弹层），真正的可点区是它旁边的按钮/动作块。
   真机两例：知乎话题——`scroll_into_view(query="文章话题")` 返回的是**标签文本**的 box（宽 110，点它不弹层），
   真正的「添加话题」按钮在 `[665.5,711,180,38]`；公众号设置行——标签在 x≈708，
   可点区在 x≈866~890，x≈1220 是空白。
6. **OS 输入前确认前台是 Chrome**：`current_app()` 不是 `chrome.exe` 就先 `focus_window("Chrome")`。
7. **假绿与假红同样危险**：假绿（报成功但没做）会让人继续走错；假红（报失败但其实做了）会诱导重试、覆盖内容。
   ⇒ 两侧都要用同一套"人眼口径"，且**不确定时要输出第三态**（`verify_inconclusive` / `navigated:"pending"` / `get_status` 的 `SKIP`）。
   **第三态必须自带"下一步动作建议"**，否则调用方拿到 inconclusive 仍不知道要不要重试。
   范式：`verify_inconclusive` 带 `own_text_length` / `filled_length` + `hint:"先 read 独立确认，重试会覆盖内容"`；
   `navigated:"pending"` 带 `hint:"不要重复导航，用 tabs[] 确认"`。
8. **服务/扩展重启后，先刷新目标页（F5）再操作**：已打开页面的 content script 不会自动重连；
   `connected=true` 但 `tabs_connected=0` 就是这种不同步。
   更新扩展的顺序是：**重烤副本 → `chrome://extensions` 重载 → 目标页 F5 → 再验证**。

9. **下拉/开关类配置：先展开只读选项，再决定是否改**。选项语义常与常识不符，误点可能等于对外表态或触发投稿：
   - 知乎「创作声明」两个选项是**「包含 AI 辅助创作 作者对内容负责」/「无声明」**（不是"原创/转载"）——
     点前者等于替账号对外声明用了 AI；
   - 知乎「投稿至问题」点开是**问题列表**（标题 + "N 回答·M 关注"），选一个就等于**把文章作为该问题的回答投稿**，
     比"填个字段"重得多（近红线，需人确认）。
   ⇒ 展开后先用 `read(mode="count"/"attrs")` 读选项文本，确认语义后再点；开关类先记当前态再改。

## C. 红线与 human-confirm（按**后果类型**分四档）

处理动作统一是"交人确认"（`team block --kind human_decision`）；分档是为了让执行者知道**为什么不能点**。

| 档 | 含义 | 已知项（2026-11-28） |
|---|---|---|
| **1. 对外承诺** | 点了就是向平台/公众作出承诺 | 头条「声明首发」（72h 内仅头条发布）、公众号「原创声明」（法律承诺） |
| **2. 合规声明** | 涉及内容属性/合规，答错有风险 | 头条「作品声明」（7 选项）、CSDN「创作声明」「文章类型(原创/转载/翻译)」、知乎「创作声明」= **包含 AI 辅助创作 作者对内容负责** |
| **3. 变现 / 额度** | 涉及收益或平台配额 | 头条「允许赞赏」（附"今日还有 N 次机会"）、头条「投放广告」（**默认就是投放**）、CSDN「今日发文额度还有 N 篇」 |
| **4. 第三方协议** | **看起来像保存选项，实则同意第三方协议/开通账号** | CSDN「同时备份到 GitCode」= 同意 GitCode 用户协议 + 隐私政策并自动建号 |

### 不可逆动作（不属于配置，是"发布"本身）

- 各平台发布键：公众号「群发/发表」、CSDN「发布博客」、知乎「发布」、头条「预览并发布」、**掘金「确定并发布」**；
- 任何定时发布都等同发布，同样交人确认。

### 允许点的前置按钮（运营最容易卡在这）

打开面板/弹层的入口按钮、取消、选择/上传类控件 —— 这些**安全**，不必犹豫。

## D. 一键检查（操作员侧脚本）

```bash
python3 scripts/check-publish-ready.py --platform <wechat|csdn|zhihu|toutiao|juejin>
```

只读、不点发布；退出码 `0`=全就绪 / `1`=有项未就绪 / `2`=页面不对（wrong_page）。
