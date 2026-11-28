# 设备操作开源项目储备（2026-11-28 调研）

> 用途：device-operator 报上来一个能力缺口时，**先查这里有没有成熟做法**，再决定自己设计。
> 方法：GitHub Search API（按 stars 排序，检索词见文末）+ 抓取各项目 README。
> **所有结论都来自 README/仓库元数据，未逐个读源码**——引用前请按需核对。
> 许可证已标注：MIT/Apache-2.0 可借鉴实现；**AGPL/NOASSERTION 只可读思路，不可抄代码**。

## 1. 项目清单（按平台）

### Windows

| 项目 | ★ | 许可 | 关键点 |
|---|---|---|---|
| `CursorTouch/Windows-MCP`（我们架构文档已引用） | 12258 | MIT | UIA-first：`Snapshot` 出文本树、`Screenshot` 出图；`WaitFor`；`ControlStatus`（**不可禁用**）；`--tools` 启动白名单；`--auth-key` / IP allowlist / CORS；`WINDOWS_MCP_MAX_TREE_ELEMENTS`（默认 500）；`use_dom=True` 只取网页内容 |
| `helloHub1212/dsh-windows-mcp` | 2823 | MIT | **DSH 插件**，把上游工具接到会话里；核心是 **Lazy tools**：只暴露 1 个 `windows_desktop` 入口，调用后才揭示 18 个工具；另有 `windows_mcp_doctor` 自诊断 |
| `vercel-labs/agent-desktop` | 27211 | Apache-2.0 | "Computer use CLI for AI agents"（未细读） |
| `deploymenttheory/windows-mcp-server` | 19 | MIT | 同类小项目，可对照 UIA 封装方式 |

### macOS

| 项目 | ★ | 许可 | 关键点 |
|---|---|---|---|
| `steipete/macos-automator-mcp` | 880 | MIT | 跑 AppleScript/JXA 的 MCP（与 AX API 互补） |
| `ashwwwin/automation-mcp` | 417 | MIT | 鼠标/键盘/屏幕/窗口控制 |

### Android

| 项目 | ★ | 许可 | 关键点 |
|---|---|---|---|
| `mobile-next/mobile-mcp` | 10963 | Apache-2.0 | **accessibility-first**（不烧 vision token），`mobile_list_elements_on_screen` 出元素+坐标+ref，坐标点击可只给 ref；`mobile_batch_commands` 批量（含 delay 步）——我们的 `run_actions` 与它同构 |
| `firerpa/lamda` | 8774 | MIT | 全栈设备控制：WebRTC/H.264 远程桌面 + UI/OCR/图匹配 + 内建 Frida + 160+ API + MCP |
| `KnifeLemon/Droidline` | 568 | MIT | 真机自动化（细节未读） |
| `tanbro/uiautomator2-mcp-server` | 59 | Apache-2.0 | uiautomator2 封装（最接近我们 Android 桥的做法） |
| `stixez/droid-mcp` | 67 | Apache-2.0 | 端上 accessibility service，本地 LLM 直驱 |

### iOS

| 项目 | ★ | 许可 | 关键点 |
|---|---|---|---|
| `HyunSeob/iphone-cli` | 153 | MIT | 在**真机**上读 accessibility tree 并操作（与我们 WDA 路线互补） |
| `AlexGladkov/claude-in-mobile` | 385 | — | Android(adb) + iOS Simulator(simctl) + desktop 三合一 |

### GUI grounding / computer-use

| 项目 | ★ | 许可 | 关键点 |
|---|---|---|---|
| `xlang-ai/OSWorld-G` | 185 | Apache-2.0 | 系统性研究"坐标 grounding"，含数据与评测方法 |
| `AriaUI/Aria-UI` | 412 | — | 上下文感知的动作 grounding 模型 |

## 2. 最值得借鉴的 7 个设计（按对我们的价值排序）

### ① Lazy tool exposure（单入口 + 按需揭示）——**直接回答"91 个工具太占 token"**

`dsh-windows-mcp` 的做法：模型只看到**一个** `windows_desktop` 工具；调用它（可带 `query`/`names` 收窄）后，
被揭示的工具从**下一步**起进入工具表，直到会话结束；未揭示却调用的会被拒绝并提示先揭示。

- 对我们：**比拆端点更轻**——不用改 URL、不分裂会话/租约，token 只在真正要用时付；
- 与我们的审计互补：审计数据决定"哪些工具该被揭示/常驻"；
- 实施面：新增 1 个 `reveal_tools` 工具 + 一个"本会话已揭示集合"（放 session 状态，与现有 `_state_registry` 同类）；
- **风险**：与 `list_capabilities` 的语义要理清（揭示集合是会话级，能力面是进程级）。

### ② 启动白名单 `--tools`（服务端过滤）

`Windows-MCP` 支持 `--tools "Screenshot,Click,Snapshot"` 只启用部分工具。
- 对我们：一行配置就能给出"瘦端点"，不必等拆分方案；适合固定用途的 agent（发布型只要 human_dom+devtools）。
- 与 ① 的区别：`--tools` 是**进程级**、重启生效；①是**会话级**、动态。

### ③ 自诊断工具（doctor）

`dsh-windows-mcp` 的 `windows_mcp_doctor` 会解释"为什么 `mcp__windows__*` 工具没出现"（依赖没装 / 桥未启用 / 会话未授权）。
- 对我们：operator 反复遇到的正是这类问题——`devtools is not registered on this device (older server build?)`、
  `human_dom` opt-in 未建 marker、能力被 `.fleet/config.toml` 关掉、端口上跑的是旧码。
- 一个 `doctor()` 工具可以把这些**一次说清**：当前 build/dirty、能力三态与原因、lease 持有者、审计是否开启、端口归属。
- 成本低（纯信息聚合），收益高（省掉 operator 与 agent 的来回诊断）。

### ④ 元素数量上限 + 结果大小策略

- `WINDOWS_MCP_MAX_TREE_ELEMENTS`（默认 500）限制文本树规模；
- 上游 README 明确：结果 >10k tokens 会告警、>25k 截断、文本 >50k 字符**落盘**而不是内联（`Snapshot` 例外允许 100k）。
- 我们：`dump_ui` 有**时间**预算（8s）但**没有元素数量上限**；`find_elements` 有 `max_results`。
  ⇒ 建议加 `max_elements`（默认 500）+ 超限时返回 `truncated: true` 与"用 region/max_depth 收窄"的提示。
  `ok` 之外必须带读数（呼应"`ok` 不是完成"）。

### ⑤ 截图缩放/编码旋钮（图像 token 的第一杠杆）

`WINDOWS_MCP_SCREENSHOT_SCALE` 默认 **0.75**（0.1–1.0），README 称其为"image token 成本的最大杠杆"。
- 我们：`take_screenshot` 原样返回 PNG，无缩放/格式选择；
- 建议：加 `scale`（0.1–1）与 `format`（png/jpeg+quality），默认保持 1.0 **以免改变现有调用方**，由调用方按需降。

### ⑥ accessibility-first + 截图兜底（我们已在做）

`mobile-mcp`：默认走原生无障碍树（不烧 vision token），必要时才截图+坐标。
- 与我们一致（`dump_ui`/`find_elements` 优先，`vision_locate` 兜底）。
- 可补的一点：它的 `mobile_list_elements_on_screen` 返回**元素 ref**，后续点击可只给 ref（不必再算坐标）——
  我们目前是 `tap_element(query=…)` 重新查，**元素可能已漂移**；若在 dump 里带稳定 ref（如 runtime id + 序号）可减少二次匹配误差。

### ⑦ 安全面：白名单与来源限制

上游支持 `--auth-key`、`--ip-allowlist`、`--cors-origins`、`--tools`。
- 我们：只有 `--token`（bearer），无 IP 白名单/CORS/工具白名单。
- 设备都在 Tailscale 内，风险可控；但"工具白名单"顺带解决瘦端点，值得优先做。

## 3. 不建议照搬的（含原因）

| 设计 | 为什么不用 |
|---|---|
| `ANONYMIZED_TELEMETRY` 默认开启（上游用 PostHog） | 设备上跑的是客户账号与发布流程，**默认必须关**（`dsh-windows-mcp` 也把它关了） |
| UIA watchdog 默认开启 | 上游 issue #332：UIA 事件泵会导致整个进程崩溃；`dsh-windows-mcp` 默认 **off**。我们要开也只能做成可选且隔离 |
| `App` 工具（启动/切换应用） | 上游文档称仅在**英文版 Windows** 可靠；我们 `launch_app` 已有自己的实现 |
| AGPL 项目（如 BrowserOS）的代码 | 许可传染；只可读思路 |
| WebRTC/H.264 远程桌面（lamda） | 部署重（媒体栈 + 端口），与我们"agent 操作"场景不匹配；截图按需更省 |

## 4. 与我们现状的差距清单（**讨论用**：等 operator 上报缺口时一并提出）

> 工作方式（2026-11-28 与人类确认）：**不主动联系 operator**；他上报缺口后，讨论方案时
> 我把这张表一并带上，由双方一起排优先级、再一起落地。所以本节不是"待办"，是"待议事"。

## 4. 与我们现状的差距清单（可直接变成待办）

| # | 缺口 | 借鉴来源 | 估计成本 | 验证方式 |
|---|---|---|---|---|
| 1 | 无 `doctor()` 自诊断 | dsh-windows-mcp | 半天 | 人为制造 4 种故障（旧码/能力关/marker 缺/端口被占），doctor 应各给一句原因 |
| 2 | `dump_ui` 无元素上限 | Windows-MCP | 半天 | 大页面 dump 时 `truncated=true` 且耗时有界 |
| 3 | `take_screenshot` 无缩放/格式 | Windows-MCP | 半天 | 同屏 1.0 vs 0.5 的字节数对比 + 元素仍可点中 |
| 4 | 无工具白名单 | Windows-MCP `--tools` | 1 天 | `--tools` 启动后 `list_capabilities` 只报白名单 |
| 5 | 无 lazy tool 揭示 | dsh-windows-mcp | 2–3 天 | 会话初始只见 1 个入口；揭示后工具表增加；跨会话不串 |
| 6 | 元素 ref 不稳定（需二次匹配） | mobile-mcp | 1–2 天 | 同一元素 dump→tap 命中率 |

> **注**：第 4/5 项与"拆端点"是**同一问题的三种解法**（白名单 / lazy / 多端点）。
> 建议顺序：**先 doctor + 元素上限 + 截图缩放**（低风险、立刻省 token 与排障时间），
> 再根据审计数据决定 4 还是 5。

## 4.1 原生文件对话框原语（`native_file_dialog_set_path`）实现要点（2026-11-28 真机）

优先级仍 **P2**（多数平台有"图库/生成"路径不需要对话框），但一旦实现，必须按真机教训来：

| 要点 | 为什么 |
|---|---|
| **先 `Ctrl+A` 清空**再输入 | 否则文件名会拼接：`a.png` → `a.pnga.png`，报"找不到文件" |
| **先设目录、再设文件名**，不要塞全路径 | 在"文件名"框里输 `C:\…\01-16x9.png` 会弹「文件名无效」（对话框本身已在该目录） |
| 输入后 `Enter`，再 `wait_for(window_gone, "打开")` | 没关就去点下一步会点在对话框上 |
| 失败原因细分 | `dialog_not_found` / `path_rejected`（对话框报文件名无效）/ `focus_lost` |

## 5. 检索方式（可复现）

```bash
curl -s "https://api.github.com/search/repositories?q=android+mcp+device+in:name,description&sort=stars&per_page=15"
# 其他检索词：windows mcp automation / macos automation mcp / ios automation mcp device /
#             android uiautomator mcp / computer use gui agent grounding / accessibility tree automation mcp
```

README 抓取：`https://raw.githubusercontent.com/<owner>/<repo>/main/README.md`（失败则试 `master`）。

**局限**：只看 README 与元数据，未读源码；stars 只代表关注度不代表质量；许可证以仓库元数据为准，落地前复核。
