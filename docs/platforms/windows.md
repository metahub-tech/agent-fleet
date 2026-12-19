# Windows Platform Setup Guide

> 把一台 Windows 10/11 配置为 agent-fleet 测试主机。整个过程通常 < 15 分钟，绝大部分由 `setup-windows.ps1` 自动化。
>
> 本指南只面向 **Windows 主机的本地管理员**。Agent 端（你的 Linux/Mac 开发机或 Claude Code 所在主机）的配置见 [`../agent-host-setup.md`](../agent-host-setup.md)。

## 快速安装

**前置**：Windows 10/11、本机管理员账户、[Tailscale](https://tailscale.com) 账户、[Git for Windows](https://git-scm.com/)、互联网。

先装 Tailscale 并登录（系统托盘点 Login，用与 Agent 主机相同的账号）：

```powershell
winget install --id Tailscale.Tailscale -e
```

然后**以管理员身份打开 PowerShell**，跑一行一键安装命令——它会自动装 uv → `git clone` 本仓库到 `%USERPROFILE%\agent-fleet`（已存在则 `git fetch --tags` + `checkout` 到 `$env:AGENT_FLEET_VERSION`，默认本仓库最新 alpha）→ 装 Python venv → 配防火墙 → 注册 Task Scheduler → 跑交互式 wizard 引导选 role 并输出 agent 端配置 snippet：

```powershell
powershell -ExecutionPolicy Bypass -c "irm https://raw.githubusercontent.com/metahub-tech/agent-fleet/main/install.ps1 | iex"
```

wizard 结束时会打印你的 **Tailscale 主机名** + **win-device 的 MCP endpoint URL** + agent 端配置 snippet。

> **Python 自动安装兜底**：本机缺 Python 3.10+（包括 `python` 只是 Microsoft Store 占位别名的情况）时，脚本按 `winget` → `uv python install 3.12` → [python.org 3.12.10 安装包](https://www.python.org/downloads/windows/) 的顺序自动尝试；Win10 没有 `winget` 也能继续完成安装。

> **GUI 测试还需要一步手动配置**：Windows 重启后任务能自动重启的前提是有用户登录到桌面，所以要打开自动登录 —— 见 [§5 自动登录](#5-自动登录gui-测试必需)。
>
> **升级新版本**：同一行 `install.ps1` 命令重跑即可（它会处理 fetch + checkout）。
>
> **想了解每步在干啥 / 不走 wizard 自己编排部署**：往下看 §0–§6 详细版（"老手"路径，与 `install.ps1` 调的是同一组底层 script）。

---

## 0. 前置条件

- Windows 10 或 11
- 一个具有管理员权限的 Windows 账户
- 一个 [Tailscale](https://tailscale.com) 账户（免费档够用）
- 互联网连接

## 1. 安装 Tailscale 并登录

任意 PowerShell 窗口（管理员可选）：

```powershell
winget install --id Tailscale.Tailscale -e
```

装完打开任务栏托盘的 Tailscale 图标 → **Login** → 用与 Agent 主机相同的账号登录。

```powershell
tailscale status
```

看到本机和 Agent 主机都在列表里就 OK。

## 2. 拿到本项目代码

### 选项 A · 浏览器下载 ZIP（最简单，不需要装 Git）

1. 浏览器打开 https://github.com/metahub-tech/agent-fleet
2. 点绿色 `Code` 按钮 → `Download ZIP`
3. 解压到 `C:\agent-fleet`（路径任选，避免空格）

### 选项 B · git clone

如果你已经装了 [Git for Windows](https://git-scm.com/) 或 [GitHub CLI](https://cli.github.com/)：

```powershell
# 公开版本（v1.0+）
git clone https://github.com/metahub-tech/agent-fleet.git C:\agent-fleet

# 当前私有阶段：用 GitHub CLI 鉴权
gh auth login
gh repo clone metahub-tech/agent-fleet C:\agent-fleet
```

## 3. 跑安装脚本

**以管理员身份打开 PowerShell**，进入仓库目录：

```powershell
cd C:\agent-fleet
powershell -ExecutionPolicy Bypass -File .\platforms\windows\scripts\setup-windows.ps1
```

脚本依次做 5 件事（外加 0/5 自动清理 v0.1 旧版残留），每步打印进度：

| 步骤 | 内容 |
|---|---|
| 0/5 | 自动清理 v0.1 残留（旧 task `MCP-DesktopCommander` / 旧防火墙规则 / npm 全局 `desktop-commander` / portproxy 项） |
| 1/5 | 检查 Tailscale 已登录 |
| 2/5 | 检查并安装 Python 3.12（若未装或版本 < 3.10；依次 winget → uv → python.org，无 winget 也可） |
| 3/5 | 在 `platforms\windows\server\.venv` 建虚拟环境，装依赖 |
| 4/5 | 防火墙：8766 仅 Tailscale IP 段（100.64.0.0/10 + fd7a:115c:a1e0::/48）入站允许 |
| 5/5 | 注册 Task Scheduler 任务 `MCP-WinDevice`（登录时自启），立刻启动并自检端口 |

脚本结束时会打印你的 **Tailscale 主机名** 和 **win-device 的 MCP endpoint URL**，把这两条信息发给 Agent 操作员（或自己留着）。

> v0.1 还有第二个服务 `MCP-DesktopCommander`（端口 8765，npm + mcp-proxy 栈），v0.2 起合并进 win-device。setup 脚本会把老版本残留全部清理掉。

> **脚本可重复运行**：如果第一次有问题（比如 Tailscale 没登录），修复后直接再跑一次即可，不会破坏已有配置。

## 4. 验证

脚本最后已经自检过端口监听。手动复查：

```powershell
# 任务运行状态
Get-ScheduledTaskInfo -TaskName MCP-WinDevice

# 端口监听
Get-NetTCPConnection -LocalPort 8766 -State Listen
```

## 5. 自动登录（GUI 测试必需）

GUI MCP 服务靠 Task Scheduler 在 **用户登录时** 启动。Windows 重启后必须有用户处于登录状态，否则 GUI 服务不会运行。

```powershell
netplwiz
```

弹窗里：

1. 取消勾选 **"要使用本计算机，用户必须输入用户名和密码"**
2. 确定
3. 输入两次当前用户的密码

> 仅推荐用于专用测试机；不要在共用电脑上启用。

## 6. 卸载

```powershell
# 取消任务
Unregister-ScheduledTask -TaskName MCP-WinDevice -Confirm:$false
# 如果是 v0.1 升级来的，可能还有：
Unregister-ScheduledTask -TaskName MCP-DesktopCommander -Confirm:$false -ErrorAction SilentlyContinue

# 删防火墙规则
Get-NetFirewallRule -DisplayName "MCP *" | Remove-NetFirewallRule

# 删 v0.1 portproxy 残留（如果还在）
netsh interface portproxy delete v4tov6 listenport=8765 listenaddress=0.0.0.0 2>$null

# 删仓库目录（venv、所有依赖一起删干净）
Remove-Item -Recurse -Force C:\agent-fleet
```

---

## 7. 排错

### 7.0 一键诊断（先跑这个）

```powershell
powershell -ExecutionPolicy Bypass -File .\platforms\windows\scripts\diagnose.ps1
```

打印 8 段（监听地址 / 进程 / localhost 自测 / Tailscale IP 自测 / 防火墙规则 / 网卡 / Tailscale 状态 / 任务最后一次运行结果）。把结果发给 Agent 操作员通常 1 分钟就能定位问题。

下面按问题类型对照修。

### 7.1 8766 没在监听

```powershell
# 看任务最近一次执行结果
Get-ScheduledTaskInfo -TaskName MCP-WinDevice | Format-List

# 手动跑 win-device 看实际错
$ServerDir = "C:\agent-fleet\platforms\windows\server"
& "$ServerDir\.venv\Scripts\python.exe" "$ServerDir\win_device_mcp.py"
```

主要会卡在 pip 装依赖（`pyautogui` / `pywinauto` / `fastmcp`）失败 → 看 venv 输出。

### 7.2 高 DPI 屏点击坐标错位

如果 Agent 那边发现 `tap(x, y)` 点的位置和 `take_screenshot` 看到的不一致，要么把 Windows 显示缩放设回 100%（设置 → 系统 → 显示），要么在 `win_device_mcp.py` 顶部 import 后加：

```python
import ctypes
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)  # PROCESS_PER_MONITOR_DPI_AWARE
except Exception:
    pass
```

改完重启 Task：

```powershell
Stop-ScheduledTask  -TaskName MCP-WinDevice
Start-ScheduledTask -TaskName MCP-WinDevice
```

### 7.3 Windows 重启后 GUI 服务不启

`Get-ScheduledTaskInfo MCP-WinDevice` 显示从未运行 → 没人登录到桌面。Task Scheduler 的 `AtLogOn` 触发器需要实际用户会话。配置自动登录见 § 5。

### 7.4 Tailscale ACL 加固

默认 tailnet 内全互通。如果你的 tailnet 还有其他人，建议在 [Tailscale Admin Console](https://login.tailscale.com/admin/acls) 加规则，限定只有 Agent 主机能访问 8766。

### 7.5 多 Agent 协作下的"使用状态"管理

win-device 是 FastMCP streamable-http，**支持多客户端并发连接**——所以多个 agent 同时连不会互相挤掉（这是相比 v0.1 的 winpc-shell 大的改进）。

但 GUI 操作（鼠标、键盘、截屏）有共享物理资源的风险——agent A 在打字时 agent B 抢着点鼠标会互相干扰。所以 win-device 引入了**强制单持有者（绑定 `lease_token`，不是 MCP session）**：

```
Agent A: acquire(holder_name="agent-A")           # 声明独占 → 返回 lease_token
Agent A: take_screenshot(lease_token=...)         # 干活（每次带 token 调用自动续租）
Agent A: type_text(..., lease_token=...)
Agent A: release(holder_name="agent-A", lease_token=...)   # 显式释放

Agent B: get_status()                              # 查谁在用（不受限，不暴露 token）
  → {"in_use": true, "holder": "agent-A", "lease_token_required": true,
     "holder_session_hash": "…", "idle_seconds": 3, ...}
Agent B: tap(...)                                  # 缺 token 被拒（即使共享同一个 MCP session）
  → {"ok": false, "reason": "device_leased", "current_holder": "agent-A",
     "lease_token_required": true, "auto_release_in_seconds": 597, "next_step": "..."}
```

- **强制**：设备有持有者时，只有**携带 acquire 返回的 `lease_token`** 的调用能使用设备工具；缺失/错误 token（包括共享同一 MCP session 的另一个 agent、或仅知道同名 `holder_name`）都会拿到结构化拒绝，不会静默抢鼠标
- **无主时谁都能用**：没人持有时不自动加锁、无需 token（`acquire` 仍是显式动作）
- **自动续租**：持有者每次带 token 的设备调用都会刷新 `last_used_at`，**包括 browser / vision / human_dom 这些能力工具**
- **10 分钟无任何设备调用**才释放（惰性清理，无后台线程）
- **重连续租**：token 不随 MCP 重连失效（继续用同一 token；重新 `acquire(holder_name=..., lease_token=...)` 也只续自己的租约）。token 丢失就等 idle 过期，同名 `holder_name` 不能重绑

---

### 7.6 服务稳定性：任务计划 / launcher / 会话审计

MCP 的 session 只活在**服务进程内存**里：进程一换，所有客户端的 `Mcp-Session-Id` 立即失效（再请求就是 404）。所以「用一会就掉线」通常不是租约，而是**进程被换掉**。2026-11-25 在 test-win11 上定位到两条互相叠加的原因：

| 原因 | 现象 | 修复 |
|---|---|---|
| 任务计划带 **每 5 分钟重复触发器**，且 launcher 每次启动都 `kill-stale` | 第二个 launcher 杀掉在跑的 python → 起新的；旧 launcher 又拉起 python → 抢 8766 → 连崩退出 → 任务计划再拉（实测 70 秒内 3 个 launcher） | 触发器改为 **6 小时**兜底；launcher 加**单实例命名互斥体**（`Local\agent-fleet-win-device-launcher`），重复实例直接退出、不碰 python |
| `ExecutionTimeLimit=PT72H` | 健康服务每 72 小时被任务计划强杀一次，随后被触发器拉起 | 设为 **`PT0S`（不限时）** |

**会话审计日志**（`platforms/common/_session_audit.py`，win/mac 默认开启）：

```
%USERPROFILE%\.agent-fleet\session-audit.log     # 每行一条 JSON，对应一次 /mcp 请求
{"ts":"…","method":"POST","client":"100.79.163.65","session":"a1b2c3d4","status":404,"event":"expired_or_unknown"}
```

`event` 取值：`created` / `reused` / `expired_or_unknown` / `init_failed` / `bad_request` / `stream_open` / `stream_fail` / `terminated`。

日志路径可用 `FLEET_SESSION_AUDIT=<path>` 覆盖（默认 `%USERPROFILE%\.agent-fleet\session-audit.log`）。

判读：

```powershell
Get-Content "$env:USERPROFILE\.agent-fleet\session-audit.log" -Tail 20
# created × N        = 客户端每个任务都重新 initialize（能连，但可复用）
# expired_or_unknown = 客户端拿旧 session 打过来（需要客户端 404 重连）
# bad_request       = 带了 session 但请求被拒（400），或没带 session 却发非 initialize
```

---

### 7.7 UIA 卡死与「中文一字一节点」

两个和 `dump_ui` / `find_elements` / `tap_element` 有关的真机问题，均已内建兜底，不需要调用方额外处理：

**① UIA 遍历卡死**：某些窗口（Electron/Chromium 应用、控制台、UI 线程繁忙的程序）的
accessibility provider 会让一次遍历阻塞几十秒甚至永久挂住。旧实现没有预算，卡住的是
MCP 的请求线程 ⇒ 工具调用**永不返回**。现在每次 UIA 遍历/树导出都有硬预算（默认 8s）：

- `dump_ui` 超时 → `{ok:false, reason:"uia_timeout", hint:…}`（不会再挂住）；
- `inspect_window` 超时 → `ERROR: …exceeded the UIA budget…`；
- `find_elements` / `tap_element` 超时 → `{ok:false, reason:"uia_timeout"}`；
- `list_windows` 超时 → 返回**已收集到的部分窗口**，并在服务端日志写一行警告；枚举期抛的非超时异常（真机见过 `[Errno 22]`）同样兜住，返回已收集部分而不是让调用方收到裸 `Error calling tool`。
- 同一个 `window_title` 命中多个窗口时，`find_elements` / `dump_ui` 等返回 `{ok:false, reason:"ambiguous_window", hint, candidates}`（而不是抛 `There are N elements that match the criteria`）。

超时后那个卡住的线程仍在后台（Python 无法强杀），但不会再拖住其它请求。
调 `FLEET_UIA_TIMEOUT`（秒，默认 `8`）可放宽；**只在确有单次调用本来就慢时才调大**。

**② Electron 把中文拆成「一字一节点」**：Chromium/Electron 的 accessibility 树常把一个
文本块报成**每个汉字一个** `Text`/`Word` 叶子。于是 `find_elements(query="订阅")` 永远
`not_found`（单个节点里只有「订」或「阅」），`dump_ui` 的树也被碎片撑爆。现在
`find_elements` / `tap_element` 在**原始匹配零命中**时自动回退：把同一行、相邻、同容器的
单字叶子合并成文本 run 再匹配（返回体带 `merged:true` / `merged_from` / `glyph_merge` 元信息）。
点命中「run 的一部分」时，`tap_element` 会点在**查询词自己那一截**的中心（`clicked_text_span`
回传具体区间），不会点到整句的中点。

- `FLEET_UIA_GLYPH_MERGE=0` 关闭该回退（默认开）；
- `FLEET_UIA_GLYPH_MAX_CHARS`（默认 `1`）控制「多短的节点才参与合并」——默认只拼真正的逐字节点，
  不会误伤正常的两三字标签；
- `FLEET_UIA_GLYPH_MAX_NODES`（默认 `1500`）限制单次读取矩形的叶子数。

> 合并只在**零命中**时发生，所以命中路径的延迟不变；回退结果里 `enabled`/`visible` 为
> `null`（逐字节点上取这两个字段代价高、意义也不大），`on_screen` 仍然照常给出。

### 7.8 devtools 能力（可选）：CDP 直连原语

社媒运营（公众号等）跑在真实 Chrome 里。`human_browser` 负责"以人的身份把浏览器开起来"，
但「这个 profile 的调试端口是多少 / 现在有哪些标签 / 在页面里取个数」如果只能靠截图和坐标，
既慢又会误判。`devtools` 能力把这四件事做成稳定的 MCP 原语（纯 stdlib，不加依赖）：

| 工具 | 返回 | 关键语义 |
|---|---|---|
| `cdp_port(profile)` | `{ok, alive, port, ws_url, browser, reason, probe_ms}` | **端口每次重启都会变，调用方不许缓存**；`alive` 必须真打 `/json/version`（1s 超时）；**绝不自动重启浏览器** |
| `list_tabs(profile, probe_budget_ms=300)` | `{ok, tabs:[{target_id,url,title,visibility}], probe_ms, duration_ms}` | `visibility ∈ visible\|hidden\|unknown`；探测超预算记 `unknown` 且不重试；`url` 完整不截断 |
| `activate_tab(profile, url_part?, target_id?)` | `{ok, target_id, url, elapsed_ms}` | 按 url 子串或 `target_id` 选页；多命中报 `PAGE_AMBIGUOUS` 并列候选，**不猜**。⚠️ `activate_tab` 用**大写** `PAGE_AMBIGUOUS`（历史契约），而 `eval_in_profile` 用小写 `page_ambiguous`——两者刻意保留各自口径，**按工具分别处理**，别写成通用判断 |
| `eval_in_profile(profile, js, frame?, activate=True, max_result_bytes=1MiB, url_part?, target_id?)` | `{ok, value, activated, size_bytes, elapsed_ms, timings:{connect_ms, activate_ms, eval_ms}}` | 默认先激活目标页；**多标签时必须给 `url_part` 或 `target_id`**（来自 `list_tabs`），否则 `page_ambiguous`（真账号 profile 常几十个标签页）；结果 `returnByValue`，超限报 `result_too_large`（**不截断**） |

`reason` 是稳定契约，调用方按它分支：

- `port_file_missing` —— 该 profile 没开浏览器（先 `human_browser_open`）；
- `version_probe_failed` —— 端口文件在但探活失败（可能陈旧/正在启动）；此时才会额外给
  `port_file_age_ms`（设备侧算，`<5s` 多半在启动、`>60s` 多半是陈旧文件；这是**代理指标**，
  带 `note:"clock_skew"` 时表示 mtime 不可信）；
- `handshake_timeout` —— 端点活着但拿不到可连的 ws 地址；
- `frozen_background_tab` —— `activate=False` 时目标没响应。**真实触发条件是「后台停留足够久 / 内存压力」，不是「切到后台」这个动作**：真机实测刚切后台仍可求值（返回 value），而在后台待久了的标签会返回该 reason（2026-11-27 野外观测：读一个长期后台的草稿箱标签 → `{ok:false, activated:false, reason:"frozen_background_tab", error:"Runtime.evaluate timed out"}`，`activate=True` 后恢复）。处置：`activate_tab` 后重试；
- `result_too_large` / `not_serializable` / `js_exception` / `frame_not_found` / `page_ambiguous` / `no_target`。

**默认开启**：`devtools` 已写进 win/mac 的 `platform.toml` `[capabilities].enabled`，
装好即生效（`list_capabilities()` 里应为 `enabled`）。它仍属**可选能力模块**（非 core），
所以可用本机 `.fleet/config.toml` 关掉或按 host 覆盖；改完**必须重启 server**
（能力是导入期静态注册的）。win/mac 各贡献 4 个工具。

**验收（只读，不点不输）**：在**已启用 devtools 且浏览器已开着**的设备上跑

```bash
python3 scripts/smoke_devtools.py --url http://<host>:8766/mcp --profile ~/.fleet/<op-id>
# Windows PowerShell 里别给 --profile 加引号（脚本会剥掉，但加了容易把引号带进路径）
```

它会依次断言：能力 `enabled`、`cdp_port` 存活（或给出可操作的 `reason`）、`list_tabs`
形状合法且 **1s 内返回**（防挂死）、`eval_in_profile` 能读 `document.visibilityState`、
**超限结果报 `result_too_large` 且不带被截断的 `value`**、`activate_tab` 后目标页为
`visible`（探测超预算记 `unknown` 也算过）。退出码 `0/1/2/3` = 通过/失败/连不上/能力未启用。

> 与 `human_browser` 共用同一套 profile 字符串 ⇒ 同一个 Chrome user-data-dir。
> 读页面优先用这里（0 token、可脚本化），需要"人肉点击"时再回到 `tap` / `human_dom`。

---

## 附录 · 工具列表

`win-device` MCP（FastMCP streamable-http，监听 `0.0.0.0:8766/mcp`）暴露的全部工具：

### 附录 A · core 工具（49 个）

server 源码 `win_device_mcp.py` 里以 `@mcp.tool` 声明的全部 core 工具：

| 类别 | 工具 |
|---|---|
| **使用状态** | `acquire`, `release`, `get_status` |
| 设备路由 | `list_devices`, `get_default_device`, `set_default_device` |
| 屏幕 | `get_screen_size`, `take_screenshot` |
| 窗口 / UI 内省 | `list_windows`, `focus_window`, `current_app`（当前前台应用）, `dump_ui`（前台窗口 UI 树）, `inspect_window`（更丰富的窗口内省，平台扩展） |
| 鼠标 | `tap`, `move_mouse`, `swipe` |
| 指针验证 | `hover_preview`（把真鼠标移到 (x,y) 但不点 + 截图 + 在 (x,y) 画确定性十字，供上层验证「这一点会不会落在目标上」；R5 起） |
| 键盘 | `type_text`, `paste_text`, `press_key` |
| 批量动作 | `run_actions(steps, stop_on_error, delay_ms)`（一次调用跑多步，白名单内工具，整体校验后执行；失败短路并标记 `skipped`） |
| 等待 | `wait_for(kind, target, timeout_ms)`（`text` 的**单次探测**预算独立，默认 2s，见 `FLEET_WAIT_PROBE_BUDGET`）（设备侧轮询：`window`/`foreground`/`text` **及各自的 `*_gone` 变体**，超时是正常答案 `{ok:false,reason:"timeout"}`） |
| 剪贴板（富文本） | `clipboard_set_html`（把 HTML 以**唯一** `HTML Format` 条目写进剪贴板，供公众号编辑器等富文本粘贴；默认回读校验，失败即 `ok=false`） |
| 元素操作 | `find_elements` / `tap_element`（按 query 语义找元素 / 点中心，canonical 跨平台） |
| 进程 / 应用（一次性） | `launch_app`, `terminate_app`（按应用标识终止）, `kill_process`（按 PID 终止，平台扩展）, `list_processes` |
| 长时进程 | `start_process`, `read_process_output`, `interact_with_process`, `force_terminate`, `list_sessions` |
| 文件系统（文本） | `read_file`, `write_file`, `edit_block`, `list_directory`, `create_directory`, `move_file`, `get_file_info` |
| 文件系统（字节） | `file_put`（base64 原子写，回 sha256，4 MiB 上限，拒绝 symlink/junction）, `file_get`（读回 base64 + sha256 + mtime，超限不截断） |
| 文件搜索 | `start_search`, `get_more_search_results`, `list_searches`, `stop_search` |
| Shell | `run_shell`（底层 PowerShell） |

> v0.1 还有一个独立的 `winpc-shell` MCP（端口 8765，npm `desktop-commander` + Python `mcp-proxy`），由于 single-client 限制 + npm 缓存竞争 + IPv6-only 绑定 + Windows ENOTEMPTY 等等多个上游问题，v0.2 整层并入 win-device。原来 desktop-commander 的工具按等价语义重写为 Python，FastMCP streamable-http 原生支持多客户端，且不再依赖 Node.js / npm。

### 附录 B · 浏览器能力（可选）

除上面 49 个 core 工具外，能力框架还会在运行时注入 **1 个能力发现工具 + 两个可选浏览器能力模块 + vision**。依赖齐全时**固定工具数 58**（49 core + 1 `list_capabilities` + 4 devtools + 1 human_browser + 3 vision）；`agent_browser` 的工具面由实际安装的 `@playwright/mcp` 决定，**不计入固定数，以 `list_capabilities()` 为准**。`human_dom` 为 opt-in（需 `~/.fleet/human-dom-ready` 且扩展就绪），启用后另 +9（新增 read/set_file/scroll_into_view/read_images），同样以运行时为准。

可选能力按"渐进披露"设计：依赖齐全才 `status=available` 并把工具挂载出来；缺依赖时 `status=unavailable`、**不暴露**对应工具，core 工具不受影响。要查本机当前到底有哪些能力、哪些工具，调框架始终在线的发现工具：

| 工具 | 说明 |
|---|---|
| `list_capabilities` | 能力发现入口（所有平台 always-on）。返回每个能力模块的 `id` / `display_name` / `origin` / `status` / `tools` / `skill` / `usage_hint`，是判断"本机有哪些能力、缺什么依赖"的唯一权威途径。 |

#### agent_browser（origin = proxied）

嫁接 Playwright MCP，驱动一个**真实有头 Chrome**、通过 CDP 操作。因走 CDP / `navigator.webdriver`，**带自动化痕迹**——适合端到端测试、抓取、浏览学习这类不绑定真实个人身份的场景。

- **工具数不固定** = 4 个租约管理工具 + 实际安装的 `@playwright/mcp` 暴露的 `browser_*` 操作工具（下列为静态基线，上游增删会变；以 `list_capabilities()` 为准）：
  - 操作：`browser_navigate`, `browser_navigate_back`, `browser_snapshot`, `browser_click`, `browser_type`, `browser_fill_form`, `browser_press_key`, `browser_hover`, `browser_drag`, `browser_drop`, `browser_select_option`, `browser_file_upload`, `browser_take_screenshot`, `browser_evaluate`, `browser_run_code_unsafe`, `browser_console_messages`, `browser_network_requests`, `browser_network_request`, `browser_handle_dialog`, `browser_wait_for`, `browser_tabs`, `browser_resize`, `browser_close`
  - 租约管理：`browser_bind`, `browser_release`, `browser_quit`, `browser_status`
- **多 profile 真并行**：每个 `browser_*` 工具带 `profile`（默认 `isolated`）+ `holder`（默认 `agent`）两个参数；首次调用自动 bind 起该 profile 的 Chrome。租约机制：被他人占用 → 返回 busy 拒绝 + `auto_release_in_seconds`；idle 10 分钟自动回收；`browser_release` 解绑但保留进程供秒级复用；`browser_quit` 关进程。
- **典型工作流**：`browser_navigate` 开页 → `browser_snapshot` 取无障碍树 + `ref` → `browser_click(ref=...)` / `browser_type` 按 `ref` 操作。
- **依赖**：Google Chrome + Node.js/npx（`@playwright/mcp`）。缺任一项该能力 `status=unavailable`、不暴露 `agent_browser` 工具。
- **对应 skill**：`using-fleet-browser`。

#### human_browser（origin = self-built）

驱动宿主上的**真人日常 Chrome**（真实登录身份、历史、扩展），通过 OS 级输入 + 截图操作，**零自动化痕迹**。适合需要操作真实个人账号 / 身份的场景。

- **1 个工具**：`human_browser_open(url)`。它只负责把日常 Chrome 打开到指定页面；之后页面内容**不在无障碍树里**，需用 core 工具操作——`take_screenshot` 看页面、`tap(x, y)` / `type_text` 按坐标操作。
- **依赖**：Google Chrome。
- **使用约束**：**仅限自有设备 / 已授权账号 / 正当用途**。
- **对应 skill**：`using-human-browser`。

#### 路由原则

- 操作**真实个人账号 / 身份** → `human_browser`。
- **端到端测试 / 抓取 / 浏览学习**（无需绑定真实身份） → `agent_browser`。
