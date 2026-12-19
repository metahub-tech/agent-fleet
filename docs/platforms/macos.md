# macOS Platform Setup Guide

> 把一台 macOS 12+ 配置为 agent-fleet 测试主机。整个过程通常 10-20 分钟，绝大部分由 `setup-macos.sh` 自动化；**GUI 权限**是唯一需要手动点击的步骤。
>
> 本指南只面向 **macOS 主机的本地管理员**。Agent 端（你的 Linux/Windows 开发机）的配置见 [`../agent-host-setup.md`](../agent-host-setup.md)。

## 快速安装

**前置**：macOS 12+（Apple Silicon 或 Intel 均可）、管理员账户、[Homebrew](https://brew.sh)、[Tailscale](https://tailscale.com) 账户、互联网。GUI 测试需 **物理可达**（一次性手动授权要求）。

> **全新 macOS（从没装过开发工具）**：开机后既没有 `git` 也没有 `brew`。先依次装再跑安装命令：
> ```bash
> xcode-select --install   # 装 Command Line Tools（含 git / clang）
> # Homebrew —— 官方：
> /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"
> # 或国内镜像（更快）：
> /bin/zsh -c "$(curl -fsSL https://gitee.com/cunkai/HomebrewCN/raw/master/Homebrew.sh)"
> ```
> `install.sh` 会在缺 git / brew / curl 时停下打印这些命令，不会走到一半才报错。

先装 Tailscale 并登录（menubar 点 Tailscale 图标 → Login，用与 Agent 主机相同的账号）：

```bash
brew install --cask tailscale
```

然后跑一行一键安装命令——它会自动装 uv → `git clone` 本仓库到 `~/agent-fleet`（已存在则 `git fetch --tags` + `checkout` 到 `$AGENT_FLEET_VERSION`，默认本仓库最新 alpha）→ 装 Python 3.12 venv → 装 launchd plist → 自检 8767 端口 → 跑交互式 wizard 引导选 role 并输出 agent 端配置 snippet：

```bash
bash -c "$(curl -fsSL https://raw.githubusercontent.com/metahub-tech/agent-fleet/main/install.sh)"
```

> ⚠️ **`install.sh` 装完之后 GUI 工具（鼠标 / 键盘 / 截屏 / `run_applescript`）默认全部静默失败**——macOS TCC 强制要求你在系统设置里手动授权"辅助功能 / 屏幕录制 / 自动化"，脚本无法替你点。**装完一定要走 [§4 GUI 权限授权](#4-gui-权限授权必须一次性)**，否则 `take_screenshot` 全黑、`tap` 不响应。

> **不要用 `curl ... | bash`**：wizard 是交互式的，pipe 形式会把 stdin 占给 bash 自己读脚本，wizard 的 `questionary` 提示会 EOFError 退出。`bash -c "$(curl ...)"` 把脚本放进 argv，stdin 留给终端，这是唯一可靠的形式。
>
> **升级新版本**：同一行 `install.sh` 命令重跑即可（它会处理 fetch + checkout）。
>
> **没装 Homebrew 看 §1；想了解每步在干啥 / 不走 wizard 自己编排部署**：往下看 §0–§6 详细版（"老手"路径，与 `install.sh` 调的是同一组底层 script）。

---

## 0. 前置条件

- macOS 12 (Monterey) 或更新；Apple Silicon 或 Intel 都行
- 一个有管理员权限的用户账户
- 一个 [Tailscale](https://tailscale.com) 账户（与 Agent 主机同一 tailnet）
- 互联网连接
- **GUI 物理可达**（一次性手动授权 GUI 权限要求）

## 1. 安装 Tailscale 并登录

任意 Terminal：

```bash
# 没装 Homebrew 先装一下
/bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"

brew install --cask tailscale
```

打开 menubar 里的 Tailscale 图标 → **Login** → 用与 Agent 主机相同的账号登录。

确认登录成功：

```bash
tailscale status
```

应能看到本机和 Agent 主机都在列表里。

## 2. 拿到本项目代码

### 选项 A · git clone（推荐）

```bash
# 公开版本（v1.0+）
git clone https://github.com/metahub-tech/agent-fleet.git ~/agent-fleet

# 当前私有阶段：先 GitHub CLI 鉴权
brew install gh
gh auth login
gh repo clone metahub-tech/agent-fleet ~/agent-fleet
```

### 选项 B · 浏览器下载 ZIP

1. 浏览器打开 https://github.com/metahub-tech/agent-fleet
2. 点 `Code` → `Download ZIP`
3. 解压到 `~/agent-fleet`

## 3. 跑安装脚本

```bash
cd ~/agent-fleet
bash platforms/macos/scripts/setup-macos.sh
```

脚本依次做 5 件事：

| 步骤 | 内容 |
|---|---|
| 1/5 | 检查 Tailscale 已登录 |
| 2/5 | 装 Python 3.12（若未装或版本 < 3.10）；通过 brew |
| 3/5 | 在 `platforms/macos/server/.venv` 建虚拟环境，装依赖 |
| 4/5 | 装 launchd plist 到 `~/Library/LaunchAgents/cc.metahub.mac-device.plist` |
| 5/5 | 启动并验证端口 8767 监听 |

脚本结束时会打印：
- 你的 Tailscale 主机名
- mac-device 的 MCP endpoint URL
- **GUI 权限授权清单**（必须手动做）

## 4. GUI 权限授权（必须，一次性）

macOS 强制：除非用户在系统设置中显式授权，否则脚本控制鼠标、键盘、屏幕、其他 App 都会被静默拒绝。

> **关键陷阱**：辅助功能 / 屏幕录制面板**拒绝符号链接和 CLI 可执行文件**。venv 里的 `bin/python3` 是符号链接，往面板里拖会显示灰色不可选。**必须拖 `.app` 包**——brew 装的 framework Python 自带一个：
>
> ```
> Intel:  /usr/local/opt/python@3.12/Frameworks/Python.framework/Versions/3.12/Resources/Python.app
> ARM:    /opt/homebrew/opt/python@3.12/Frameworks/Python.framework/Versions/3.12/Resources/Python.app
> ```
>
> v0.3.1+ 的 `setup-macos.sh` 在结束时会直接打印你这台机器上的实际路径。
>
> 找不到时可用：
> ```bash
> find $(brew --prefix python@3.12) -name 'Python.app' -type d
> ```

打开 **苹果菜单 → 系统设置 → 隐私与安全性**，依次进入：

### 4.1 辅助功能 (Accessibility)
点 +，把上面那个 `Python.app` 拖进去，确保开关 ON。
（控制鼠标 / 键盘 / `pyautogui` 一切都需要这个）

### 4.2 屏幕录制 (Screen Recording)
同样把 `Python.app` 拖进去。
（`take_screenshot` 需要这个；macOS 13+ 新增的限制；macOS 12 上仍需要）

### 4.3 自动化 (Automation)
展开 `python3` 这一行——会列出它请求控制的所有 App（如 System Events / Finder / Safari）。**给每个想脚本控制的 App 打勾**。
（`run_applescript` 控制其他 App 时需要；首次运行 AppleScript 控制某 App 会自动弹出请求，**点允许**即生效，但你也可以提前一次性批量授权）

> ⚠️ 这些列表里的 entry 是按**完整可执行路径**记录的。如果你删了 venv 重建，新 venv 的 python3 路径相同，但 hash 可能变，macOS 通常会让你重新授权。

### 4.3.5 同一个 Python 在不同面板显示成不同的名字（不是 bug，是 macOS 设计）

授权完成后，你会发现：

| 面板 | 看到的条目名 | 图标 |
|---|---|---|
| 辅助功能 (Accessibility) | **Python** | Python.app 的火箭图标 |
| 屏幕录制 (Screen Recording) | **python3.12** | 通用二进制图标 |
| 自动化 (Automation) | **Python** | 同辅助功能 |

它们指向的是**同一个二进制**（`Python.framework/.../MacOS/Python`），只是 TCC 在屏幕录制面板用 binary basename 命名、其他面板用 `.app` 的 bundle name。**两个条目都勾上即可，不需要担心是不是漏了一项**。

这是 macOS 12+ 加严屏幕录制权限校验留下的历史包袱，所有调用 `pyautogui` / `Pillow.ImageGrab` 的非签名 Python 程序都会遇到。

### 4.3.8 用户数据类弹窗（文稿 / 桌面 / 照片 / 日历 / 提醒事项）—— 一招制敌：完全磁盘访问

除了能力权限（辅助功能 / 屏幕录制 / 自动化），macOS 还把若干"用户数据"目录单独列出权限：

| 目录类别 | 触发条件 | 测试 agent 是否需要 |
|---|---|---|
| 文稿 / 桌面 / 下载 | `~/Documents`、`~/Desktop`、`~/Downloads` 任何读写 | **通常需要**（项目代码可能放这里）|
| 网络宗卷 | 访问 SMB / AFP 共享 | 偶尔需要 |
| 照片 (Photos Library) | 访问 `~/Pictures/Photos Library.photoslibrary` | ❌ 不需要 |
| 日历 / 提醒事项 / 通讯录 | 访问 `~/Library/Calendars` 等 | ❌ 不需要 |

**统一解法：给 Python.app 一次"完全磁盘访问"授权**。

```
System Settings → Privacy & Security → Full Disk Access (完全磁盘访问)
→ 解锁 → + → 拖入 Python.framework/.../Resources/Python.app
```

完全磁盘访问覆盖：文稿 / 桌面 / 下载 / ~/Library/* 全部子目录 / Time Machine / Mail / Cookies。授权后 `find ~`、读取应用日志、读项目代码全部不再弹窗。

**永远不要授权**照片 / 日历 / 提醒事项 / 通讯录给 Python——agent 自动化测试用不到，授权徒增个人数据暴露面。这些类别的弹窗一律点"不允许"。

> 有时 Python 用 `find ~` 触发的弹窗是"想访问您的桌面 / 文稿"——授了 Full Disk Access 之后这种就不再出现。已经误授权过的可以在对应面板把那条 entry 删掉，FDA 接管之。

### 4.3.7 你会看到 `Python` 和 `python3.12` 两个条目——两个都要勾

部署完成后，辅助功能 / 屏幕录制 / 自动化 面板里会**各自出现两条 entry**：

| 条目 | TCC key（解析路径） |
|---|---|
| `Python` | `/usr/local/opt/python@3.12/Frameworks/Python.framework/Versions/3.12/Resources/Python.app` （brew 符号链接） |
| `python3.12` | `/usr/local/Cellar/python@3.12/<ver>/Frameworks/Python.framework/Versions/3.12/Resources/Python.app/Contents/MacOS/Python` （真实路径）|

它们指向**同一个二进制**，但 macOS TCC 用解析后的绝对路径做 key。第一次你从 Privacy 面板手动拖 `.app` 进去时，记的是 brew 符号链接路径；运行时内核报告 Cellar 真实路径，TCC 不匹配，**会再弹一次 prompt 让你授权"python3.12"**。点 Allow 后，第二个 entry 就会出现。

**两个 entry 都勾上才是完整授权**——只勾一个就漏了某些代码路径。

`brew upgrade python@3.12` 升级到新次要版本（如 3.12.13 → 3.12.14）后，Cellar 路径会变，但 brew opt 符号链接保持不变。届时**只有 `python3.12` 那条 entry 失效，需要重新授权**；`Python` 那条仍然有效但实际匹配不到运行时进程。

### 4.3.6 一次同意 = 永久生效（除非...）

权限第一次弹窗、点 Allow 后**永久持久**，重启 / 重 launchd / git pull / 重新连接 MCP 都不会再问。会重新触发弹窗的情况：

- macOS 大版本升级（12 → 13 → 14），TCC 数据库迁移偶尔失败
- `brew upgrade python@3.12` 把 binary 换成新的（次要版本变化）
- 升级 Python 主版本（3.12 → 3.13），路径整个变了
- 手动 reset：`tccutil reset Accessibility / ScreenCapture / AppleEvents`
- 删除 .venv 重建——bin/python3 符号链接的 inode 哈希变了

### 4.4 验证授权生效

回到 Terminal（请把 `<repo>` 换成你 clone 的实际路径，setup 脚本结束时也会打印这两条命令）：

```bash
VENV_PY=<repo>/platforms/macos/server/.venv/bin/python3

$VENV_PY -c "import pyautogui; print('mouse pos:', pyautogui.position())"
```

输出鼠标坐标 → 辅助功能 OK。报 `OSError` 或 hang → 没给权限。

```bash
$VENV_PY -c "from PIL import ImageGrab; print('screen:', ImageGrab.grab().size)"
```

输出尺寸（如 `(2880, 1800)`，物理像素）→ 屏幕录制 OK。报错或全黑 → 没给权限。

> 注意输出的尺寸是**物理像素**（Retina 上 2x），但 `take_screenshot` 工具会把图缩到**逻辑像素**（与 `tap(x,y)` 同坐标系），所以 agent 看到的截图直接 `tap(x,y)` 即可，不用再做 2x 换算。

## 5. 验证

脚本最后已经自检过端口监听。手动复查：

```bash
# 服务进程
launchctl list | grep mac-device

# 端口
lsof -nP -iTCP:8767 -sTCP:LISTEN

# 日志
tail -20 ~/agent-fleet/platforms/macos/logs/mac-device.log
```

## 6. 卸载

> ⚠️ **`launchctl bootout` 必须带 plist 路径**，单独写 `launchctl bootout "gui/$(id -u)"` 会卸载该用户域下**所有** LaunchAgent，触发立刻注销 + 黑屏 + 重新登录界面。重登录可恢复所有 agent，但当前会话的未保存工作会丢。**整条命令必须单行**，不要在 `gui/$(id -u)` 后断行。

```bash
# 卸载 launchd 服务（注意：整条命令一行）
launchctl bootout "gui/$(id -u)" ~/Library/LaunchAgents/cc.metahub.mac-device.plist
rm ~/Library/LaunchAgents/cc.metahub.mac-device.plist

# 删仓库目录（venv、所有依赖一起删干净）
rm -rf ~/agent-fleet

# 收回 GUI 授权（可选）：系统设置 → 隐私与安全性 → 辅助功能 / 屏幕录制 / 自动化
# 把列表里的 python3 entry 删掉
```

---

## 7. 排错

### 7.0 setup-macos.sh 静默退出 / 退到 brew 那一步

**症状**：脚本跑到 `[2/5] Python 3.10+` 然后输出一段 brew 警告或安装信息，回到 shell 提示符，没有 `[3/5]` 出现。

**常见根因**：

1. **brew 目录权限被 root 抢走**（最常见，macOS 12 多年使用后的副产品）
   ```
   Error: The following directories are not writable by your user:
   /usr/local/share/man/man8
   ```
   修复（**不要用 sudo 跑脚本** —— brew 拒绝以 root 运行）：
   ```bash
   sudo chown -R $(whoami) /usr/local/share /usr/local/lib /usr/local/Cellar /usr/local/var/homebrew
   bash platforms/macos/scripts/setup-macos.sh        # 重跑
   ```
   v0.3.1+ 的 setup 脚本会在 `[0/5]` 预检并打印精确的 chown 命令。

2. **brew install 在 macOS 12 (Tier 3) exit 非 0 但其实装好了**：v0.3.1+ 的脚本对此有容错，并直接验证 `python3.12` 二进制是否存在；老版本会 `set -e` 静默死亡。重跑脚本第二次通常就过 —— 因为这次 for-loop 直接探测到已装好的 `python3.12`，跳过 brew 步骤。

3. **anaconda `(base)` 抢了 PATH**：脚本对 brew 装的 python 用绝对路径，不受影响；但如果你卡在 `python3 -c '...'` 的版本探测且 anaconda 是 3.9，for-loop 不会选中它，然后会进 brew install 分支（正常行为，不是 bug）。

### 7.0.5 重启 mac-device 服务的正确姿势

```bash
# 优先方案：kickstart 重启（保持 plist 不变）
launchctl kickstart -k "gui/$(id -u)/cc.metahub.mac-device"

# 如果 plist 内容改了（重跑了 setup-macos.sh），先 bootout 再 bootstrap：
launchctl bootout "gui/$(id -u)" ~/Library/LaunchAgents/cc.metahub.mac-device.plist
launchctl bootstrap "gui/$(id -u)" ~/Library/LaunchAgents/cc.metahub.mac-device.plist
```

> ⚠️ 上面每条命令都**必须单行**，特别是 `bootout`：缺了 plist 路径会卸掉整个用户 GUI 域（注销级灾难）。复制粘贴时如果终端把行折断了，先在终端里 `Cmd+A` 全选确认是单行再回车。

### 7.1 8767 没在监听

```bash
# 看 launchd 服务状态（最后一列是 last exit code，0=ok）
launchctl print "gui/$(id -u)/cc.metahub.mac-device" | head -30

# 看 traceback
tail -50 ~/agent-fleet/platforms/macos/logs/mac-device.log

# 手动跑看实时错
~/agent-fleet/platforms/macos/server/.venv/bin/python3 \
    ~/agent-fleet/platforms/macos/server/mac_device_mcp.py
```

主要会卡在 pip 装依赖（pyautogui 在 Apple Silicon 偶尔有 wheel 问题）→ 看 venv 输出。

### 7.2 鼠标点击没反应

辅助功能权限没给。回到第 4 节。**注意**：venv 重建后路径若相同，授权多半保留；但如果路径变了（比如换了 brew prefix），需重新授权。

### 7.3 截图全黑

屏幕录制权限没给。回到第 4.2 节。

### 7.4 AppleScript 报错 "execution error: ... -1743 (errAEEventNotPermitted)"

`Automation` 权限里没勾选被控制的 App。例如要控制 Safari，需在 `python3 → Safari` 那行打勾。**首次运行 `tell application "Safari" to ...` 会自动弹出请求**，那时候点"好"即可永久生效。

### 7.5 macOS lock 屏 / sleep 后服务挂掉

你的部署形态是 "一直开着不关盖"，应该不会触发。如果真碰到：
- 系统设置 → 锁屏 → 关闭"睡眠时锁定屏幕" + "需要密码"延迟拉到 24 小时
- 系统设置 → 节能 → "防止 Mac 自动进入睡眠" 打开（USB-C 充电时该选项才出现）
- launchd KeepAlive 已经会自动重启进程，所以即使 wake 后挂了也会自动恢复

### 7.6 Tailscale ACL 加固

默认 tailnet 内全互通。如果 tailnet 还有其他人，建议在 [Tailscale Admin Console](https://login.tailscale.com/admin/acls) 加规则，限定只有 Agent 主机能访问 8767。

### 7.7 多 Agent 协作

参见 [`platforms/macos/skills/using-mac/SKILL.md`](../../platforms/macos/skills/using-mac/SKILL.md)。基本流程：

```
Agent A: get_status                                              # 看是否空闲（不暴露 token）
Agent A: acquire(holder_name="...")                              # 声明 → 返回 lease_token
Agent A: ... 干活；每次设备调用传 lease_token=<token> ...
Agent A: release(holder_name="...", lease_token=<token>)         # 显式释放
```

10 分钟无活动自动 release。租约是**强制**的，绑定 `acquire` 返回的 **`lease_token`**（不是 MCP session）：有持有者时只有携带该 token 的设备调用放行，缺失/错误 token、仅同名 `holder_name`、或共享同一 MCP session 的另一个 agent 都会收到 `device_leased`（`lease_token_required: true`）拒绝；每次带 token 的设备调用（含 browser / vision / human_dom）自动续租，token 跨 MCP 重连有效。

---

## 排错 · AX 遍历卡死（`reason:"uia_timeout"`）

`dump_ui` / `list_ui_elements` / `find_elements` 会走目标应用的 AX（accessibility）树，每个节点要发多次
AX 调用。目标应用卡住时（Electron a11y 阻塞、主线程死锁、或树特别大）整条请求会被拖住，工具调用
**永不返回**。现在一次遍历有硬预算（默认 8s）：

- 超时返回 `{ok:false, reason:"uia_timeout", hint:…}`，调用方直接降级（`take_screenshot` + `tap`）；
- 目标勾住的那个线程仍在后台（Python 无法强杀），但不会再拖住其它请求；
- `FLEET_AX_TIMEOUT`（秒，默认 `8`）可放宽——**只在确知单次遍历本来就慢时才调大**。

降级顺序：缩小 `max_depth` → 用 `app=` 限定到具体应用 → `take_screenshot` + `tap`。

---

## 附录 · 工具列表

`mac-device` MCP（监听 `0.0.0.0:8767/mcp`）暴露的工具：

### 附录 A · core 工具（44 个）

server 源码 `mac_device_mcp.py` 里以 `@mcp.tool` 声明的全部 core 工具：

| 类别 | 工具 |
|---|---|
| **使用状态** | `acquire`, `release`, `get_status` |
| 设备路由 | `list_devices`, `get_default_device`, `set_default_device` |
| 屏幕 | `get_screen_size`, `take_screenshot` |
| 鼠标 | `tap`, `move_mouse`, `swipe` |
| 指针验证 | `hover_preview`（把真鼠标移到 (x,y) 但不点 + 截图 + 在 (x,y) 画确定性十字，供上层验证「这一点会不会落在目标上」；R5 起） |
| 键盘 | `type_text`, `paste_text`, `press_key` (cmd/option/shift/ctrl) |
| UI 内省 | `current_app`（当前前台应用）, `dump_ui`（最前台应用 UI 树）, `find_elements` / `tap_element`（按 query 语义找元素 / 点中心，canonical 跨平台）, `list_ui_elements`（指定 app 的辅助功能全树，macOS 扩展） |
| 进程 / 应用（一次性） | `launch_app`（底层 `open -a`）, `terminate_app`（按应用标识终止）, `kill_process`（按 PID 终止，平台扩展）, `list_processes` |
| 长时进程 | `start_process`, `read_process_output`, `interact_with_process`, `force_terminate`, `list_sessions` |
| 文件系统 | `read_file`, `write_file`, `edit_block`, `list_directory`, `create_directory`, `move_file`, `get_file_info` |
| 批量 / 等待 | `run_actions(steps, stop_on_error, delay_ms)`（一次调用跑多步，白名单内工具，整体校验后执行）、`wait_for(kind, target, timeout_ms)`（`app`/`foreground`/`text`，超时是正常答案） |
| 文件搜索 | `start_search`, `get_more_search_results`, `list_searches`, `stop_search` |
| Shell | `run_shell`（底层 zsh）, `run_applescript`（macOS 扩展） |

> v0.3.0 暂未实现 `list_windows` / `inspect_window` / `focus_window` —— 这些在 Windows 上靠 pywinauto；macOS 等价物需用 AppleScript 或 NSAccessibility 重写，下个版本补。当前可通过 `run_applescript` 调 `tell application "System Events" to get title of every window of every process` 实现。

### 附录 B · 浏览器能力（可选）

除上面 44 个 core 工具外，能力框架还会在运行时注入 **1 个能力发现工具 + 两个可选浏览器能力模块 + vision**。依赖齐全时**固定工具数 53**（44 core + 1 `list_capabilities` + 4 devtools + 1 human_browser + 3 vision）；`agent_browser` 的工具面由实际安装的 `@playwright/mcp` 决定，**不计入固定数，以 `list_capabilities()` 为准**。`human_dom` 为 opt-in（需 `~/.fleet/human-dom-ready` 且扩展就绪），启用后另 +5，同样以运行时为准。

> **`devtools`（默认开启，属可选能力模块）**：win/mac 同款 CDP 直连原语（`cdp_port` / `list_tabs` /
> `activate_tab` / `eval_in_profile`），契约与按 host 关闭的方式见
> [windows.md §7.8](windows.md#78-devtools-能力可选cdp-直连原语)。win/mac 各贡献 4 个工具。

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
