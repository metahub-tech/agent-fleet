# agent-fleet

**让你的 AI agent 通过 MCP 操作真实设备 —— Windows、macOS、Android、iOS。**

[![License](https://img.shields.io/badge/license-Apache%202.0-blue.svg)](LICENSE)
[![Status](https://img.shields.io/badge/status-v0.8.14--alpha-blue.svg)](https://github.com/metahub-tech/agent-fleet/releases/tag/v0.8.14-alpha)
[![MCP](https://img.shields.io/badge/protocol-MCP-6f42c1.svg)](https://modelcontextprotocol.io)
[![Platforms](https://img.shields.io/badge/devices-Windows%20%7C%20macOS%20%7C%20Android%20%7C%20iOS-16a34a.svg)](#支持的平台)

[English](README.md) · **简体中文** · [日本語](README.ja.md) · [한국어](README.ko.md) · [Español](README.es.md) · [Français](README.fr.md) · [Deutsch](README.de.md) · [Português (BR)](README.pt-BR.md) · [Русский](README.ru.md)

<p align="center">
  <img src="docs/assets/agent-fleet-demo.gif" alt="agent-fleet demo — an LLM agent driving a real iPad over MCP" width="320">
  <br><sub><em>一个 LLM agent 通过 MCP 操作真实 iPad —— 全程无人手。</em></sub>
</p>

> **给 LLM agent 配一队真实设备。**
> agent-fleet 把 **Claude Code、Cursor、Cline** 以及任何 **MCP** 客户端接到真实的 **Windows、macOS、Android、iOS** 硬件上。agent 可以截屏、点击、输入、读取原生 UI 树、安装与启动 App、传文件、跑 shell、驱动浏览器 —— 用的都是你自己的机器。
>
> 不需要云真机平台，不按分钟计费。你的设备，通过私有 Tailscale 网络可达。
>
> 一行命令安装：
>
> ```bash
> uvx --from "git+https://github.com/metahub-tech/agent-fleet@v0.8.14-alpha#subdirectory=cli" agent-fleet setup
> ```
>
> **不想自己装、要把这件事交给 agent？** 把 [`docs/install-for-agents.md`](docs/install-for-agents.md) 给它——那是一份确定性的执行手册：装 MCP server、把 skill（`using-win` / `using-human-dom` / …）装进 agent 自己的技能目录、打通 human-browser 的 DOM 扩展，最后只把 4 件「只有人能做」的事交还给你（系统权限、ADB 授权、iOS 签名、Tailscale 登录）。

| 速览 | |
|---|---|
| **设备** | Windows 10/11 PC · macOS 12+ · Android 手机/平板 · iPhone/iPad |
| **接口** | MCP over streamable HTTP —— 每台设备一个 URL，工具语义全平台一致 |
| **Agent 客户端** | Claude Code · Cursor · Cline · OpenClaw · Antigravity · Hermes · 任何 MCP 客户端 |
| **工具面** | 每平台一套工具，具体数量以 `list_capabilities()` 的运行时结果为准；另有可选的浏览器与视觉能力 |
| **许可证** | Apache-2.0 —— 可自托管、可审计、可扩展 |
| **状态** | `v0.8.14-alpha` —— 接口仍可能变化 |

## 为什么选 agent-fleet

- **一套工具名，四个操作系统。** `take_screenshot`、`tap`、`dump_ui`、`launch_app`、`run_shell` … 在每个平台上含义相同。换设备只是换 URL，不用重写 agent。
- **真机，不是租来的农场。** 你的 PC、你的手机、你已登录的浏览器 profile。通过 Tailscale 从任何地方可达，数据不上传第三方。
- **无障碍树优先，视觉兜底。** 用 `dump_ui` / `find_elements` 读原生 UI 树、按元素点击，而不是猜像素；截图与 OCR 用于 canvas、游戏和没有无障碍树的 WebView。
- **带着真实身份的浏览器。** `human_browser` 驱动你自己的 Chrome profile，`human_dom` 提供 DOM 级精度且不留自动化标志；需要 Playwright 级控制时用 `agent_browser`。
- **为多 agent 设计。** 按设备加租约，两个 agent 不会抢同一台手机或同一台桌面。
- **开源，Apache-2.0。** 每一行都能读，能加平台，也能完全跑在自己的内网里。

## 能做什么

| 场景 | agent 会做什么 | 适用平台 |
|---|---|---|
| **桌面 GUI 测试** | 启动 App、读 UI 树、按标签点击、断言窗口、失败时截图 | Windows、macOS |
| **真机移动端 E2E** | 装包、启动、按文字点击、输入、滑动、读无障碍树、卸载 | Android、iOS |
| **跨平台冒烟测试** | 用同一套工具名，把一条测试流程跑遍桌面与移动端 | 四个平台 |
| **Agent 驱动的 RPA** | 读写文件、跑 shell、操作没有 API 的存量桌面软件 | Windows、macOS |
| **带登录态的浏览器操作** | 打开真实 Chrome profile、填表、读 DOM、上传下载文件 | Windows、macOS |
| **远程设备访问** | 通过私有 Tailscale 网络操作另一间办公室里的手机或 PC | 四个平台 |
| **调试运行中的 App** | 列进程、读日志、看窗口、在失败瞬间截屏 | Windows、macOS |
| **发布前验收** | 把构建产物装到真机上，走一遍关键路径再发版 | Android、iOS |

分步配方与可直接复制的 prompt 见 [`docs/use-cases.md`](docs/use-cases.md)。

## 支持哪些 agent

安装向导会为 **Claude Code、Cursor、Cline、OpenClaw、Antigravity、Hermes** 生成可直接粘贴的 MCP 配置。其他 MCP 客户端也可以直接连 `http://<设备主机>:<端口>/mcp`，再调 `list_capabilities()` 看这台设备当前能做什么。

```text
Claude Code / Cursor / Cline / …  ──MCP──▶  win-device    :8766
                                            mac-device    :8767
                                            android-device :8768
                                            ios-device     :8769
```

## 工作原理

agent 先连上一台**电脑**（Windows 或 macOS）——它的"双手"——既直接操作这台电脑，又把它当**跳板**去接入挂在上面的设备：Android 走 ADB，iOS 走 WebDriverAgent。iOS 的宿主必须是 Mac。

```mermaid
flowchart LR
  A["🤖 LLM agent<br/>Claude Code · Cursor · Cline · …<br/>unified MCP tools"]
  A ==>|"① connects to its own computer<br/>MCP over Tailscale (WireGuard, cross-LAN)"| HUB
  subgraph HUB["🖥️ The computer = the agent's hands · Windows / macOS"]
    direction TB
    SELF["drive the computer itself<br/>win-device :8766 · mac-device :8767<br/>pywinauto · AppleScript · shell"]
    JUMP["② a jump host to attached devices"]
  end
  JUMP -->|"USB · adb"| AND["📱 Android<br/>android-device :8768"]
  JUMP -->|"USB · WebDriverAgent"| IOS["📱 iPhone / iPad<br/>ios-device :8769"]
  JUMP -.->|"planned · hdc"| HM["📱 HarmonyOS<br/>(planned)"]
  JUMP -.->|"③ anything a human can manage via the computer"| MORE["⋯ more devices"]
  classDef agent fill:#1f6feb,stroke:#0b3d91,color:#fff
  classDef hub fill:#0e7490,stroke:#053b46,color:#fff
  classDef dev fill:#16a34a,stroke:#064e23,color:#fff
  classDef plan fill:#6b7280,stroke:#374151,color:#fff
  class A agent
  class SELF,JUMP hub
  class AND,IOS dev
  class HM,MORE plan
```

理论上，凡是人能经电脑管理的设备，agent 都能（iOS 的电脑必须是 Mac）。工具接口在所有平台保持语义一致（`take_screenshot` / `tap` / `launch_app` / ...），切换设备只需在 `~/.claude.json` 里换 URL。

详见 [`docs/architecture.md`](docs/architecture.md)。

## 快速开始

**新手 / 一键流**：在被控设备（PC / 接了手机的 PC）上：

```bash
# macOS / Linux  —  不要用 `curl ... | bash`！wizard 是交互式的，curl 管道把 bash 的
# stdin 占用给了脚本本身，questionary 的提示会以 EOFError 挂掉。`bash -c "$(...)"`
# 形式把脚本放进 argv，stdin 留给终端。
bash -c "$(curl -fsSL https://raw.githubusercontent.com/metahub-tech/agent-fleet/main/install.sh)"

# Windows  —  PowerShell 上 `irm | iex` 没问题：iex 在当前会话里跑脚本，Read-Host
# 从控制台主机而非 stdin 读取。
powershell -ExecutionPolicy Bypass -c "irm https://raw.githubusercontent.com/metahub-tech/agent-fleet/main/install.ps1 | iex"
```

或，如果已经有 uv（v0.8.14-alpha 阶段从 git 拉，未上 PyPI）：

```bash
uvx --from "git+https://github.com/metahub-tech/agent-fleet@v0.8.14-alpha#subdirectory=cli" agent-fleet setup
```

> macOS 12 用户首次跑前需 `brew install coreutils`（uv 的 wrapper 用到 `realpath`，macOS 12 默认不带；见 [#2](https://github.com/metahub-tech/agent-fleet/issues/2)）。

wizard 会带你走完：选角色 → 装 MCP server → 配 Tailscale → GUI 权限 / ADB 授权交互式引导 → 自动健康检测 → 输出 6 个 agent 框架的配置片段。

**老手**：仍可直接调底层脚本 —— `docs/install-pattern.md` 仍有效（"高级用户手册"）。

| 你是 | 看哪个 |
|---|---|
| **新手**（让 wizard 带你走） | 跑上面那行命令，跟着提示选 |
| **设备管理员，要自己写脚本编排部署** | [`docs/install-pattern.md`](docs/install-pattern.md)（底层脚本契约）|
| **Agent 操作员** | wizard 输出的 snippet 直接 paste 到对应 agent 配置；也可参考 [`docs/agent-host-setup.md`](docs/agent-host-setup.md) |
| **要交给 agent 安装** | [`docs/install-for-agents.md`](docs/install-for-agents.md)（agent 可读的执行手册）|
| **设计文档**（贡献者） | [`docs/internal/design/2026-05-11-agent-fleet-cli.md`](docs/internal/design/2026-05-11-agent-fleet-cli.md) |

## 支持的平台

| 组件 | 版本 | 状态 |
|---|---|---|
| Windows 10/11 桥 | `0.2.0` | ✅ 已发布（win-device，75 工具，streamable-http）|
| macOS 12+ 桥 | `0.3.0` | ✅ 已发布（mac-device，launchd，74 工具，GUI 权限流程）|
| Android 桥 | `0.7.0-alpha` | ✅ 已发布（android-device，**31 工具**，多设备 + USB + 无线 + 混合 ADB）|
| agent-fleet CLI wizard | `0.5.0-alpha` | ✅ 已发布（`uvx agent-fleet setup` 一键安装；6 框架配置生成）|
| 角色改名 → `<os>-device` + macOS 权限引导 | `0.6.0-alpha` | ✅ 已发布 |
| v0.6.x 补丁（UI 自省、smoke 测试、bugfix、安装器加固…）| `0.6.1–0.6.15` | ✅ 已发布 —— 见 [CHANGELOG.md](CHANGELOG.md) |
| iOS / iPadOS 桥 | `0.8.0-alpha` | ✅ 已发布（ios-device，30 工具，WebDriverAgent + pymobiledevice3，iPad 已验证）|
| iOS WDA daemon（开机自启 + 保活） | `0.8.2-alpha` | ✅ 已发布（go-ios runwda + tunneld launchd；免费/付费签名双模式）|
| 跨设备协同 | `0.10.0` | 🔭 未来 |
| 公开稳定版 | `1.0.0` | 🔭 未来（待 alpha 社区反馈后）|

详见 [`docs/roadmap.md`](docs/roadmap.md)。

## 工具面

每台设备暴露的是同一批工具族。状态表里的数字是**完整安装**（Chrome/Node 就绪）的口径：`agent_browser` 是代理型能力，数量随所装 `@playwright/mcp` 版本变化；`human_dom` 是 opt-in（+5 个工具）。运行时唯一权威是 `list_capabilities()`。

| 工具族 | 代表工具 | agent 得到什么 |
|---|---|---|
| 屏幕与输入 | `take_screenshot`、`tap`、`swipe`、`long_press`、`type_text`、`press_key`、`move_mouse`、`paste_text` | 看见屏幕，并像用户一样操作 |
| UI 理解 | `dump_ui`、`find_elements`、`tap_element`、`list_ui_elements`、`inspect_window`、`hover_preview` | 按元素定位，而不是猜像素 |
| App 与设备 | `launch_app`、`terminate_app`、`install_app`、`list_devices`、`current_app`、`device_info` | 管理设备与被测 App |
| 文件与 shell | `read_file`、`write_file`、`create_directory`、`push_file`、`pull_file`、`run_shell`、`start_process`、`read_process_output` | 铺测试数据、读日志、跑命令 |
| 浏览器 | `agent_browser`、`human_browser`、`human_dom` | Playwright 控制、真实 Chrome profile、DOM 级精度 |
| 视觉 | `vision_locate`、`vision_tap`、`vision_locate_image` | 无无障碍树时的兜底定位 |
| 协同 | `acquire`、`release`、`get_status` | 多 agent 安全共享设备 |

## 与其他方案对比

| | agent-fleet | Appium | Playwright MCP | 单平台 MCP server | 云真机平台 |
|---|---|---|---|---|---|
| 平台 | Windows、macOS、Android、iOS | Android、iOS | 浏览器 | 各自只覆盖一个平台 | Android、iOS |
| 接口 | MCP 工具 | WebDriver 客户端库 | MCP | MCP | Web/API 控制台 |
| 跑在自己的硬件上 | ✅ | ✅ | ✅ | ✅ | ❌ 厂商硬件 |
| 桌面 GUI 控制 | ✅ Windows、macOS | ❌ | ❌ | 仅 Windows 或仅 macOS | ❌ |
| 真机移动端 | ✅ | ✅（生态成熟） | ❌ | 仅移动端的 server | ✅ |
| 带登录态的浏览器 | ✅ `human_browser` | ❌ | 仅浏览器 | ❌ | ⚠️ 厂商 profile |
| 多 agent 设备租约 | ✅ | ❌ | ❌ | ❌ | N/A |
| 成熟度 | alpha | 成熟 | 较新 | 不一 | 成熟 |

这不是在宣称功能与成熟框架对等。Appium 是深的移动自动化生态；agent-fleet 是**把你自己已有的设备以 MCP 暴露给 agent** 的那一层，并且桌面与移动端共用一套工具名。两者可以共存：测试套件里用 Appium，需要 agent 操作同一台设备时用 agent-fleet。

更长的版本与「什么场景选哪个」见 [`docs/comparison.md`](docs/comparison.md)。

## 常见问题

**支持哪些 agent？**
Claude Code、Cursor、Cline、OpenClaw、Antigravity、Hermes 都有生成的配置；任何 MCP 客户端都能连 streamable-HTTP 端点。

**需要买云真机或厂商账号吗？**
不需要。桥跑在你自己的 Windows/macOS 机器上；设备可以本地接（USB/ADB），也可以经 Tailscale 远程接。

**能操作真 iPhone 吗？**
能。iOS 桥在真机上跑 WebDriverAgent，宿主是 Mac；免费与付费签名两种模式都支持。

**agent 所在机器必须是 Windows/macOS 吗？**
不用。agent 可以跑在任何地方；只有**设备桥**需要 Windows 或 macOS（iOS 需要 Mac 宿主）。

**可以直接上生产吗？**
目前是 alpha，小版本之间接口可能变化。四个平台的桥每天都在真机任务里使用，每次发布都带 changelog。

**把设备暴露出去安全吗？**
桥只绑定你的网络，支持 bearer token（`--token`），配合 Tailscale 保持私有；设备租约避免多个 agent 互相踩。见 [`SECURITY.md`](SECURITY.md)。

更多问题见 [`docs/faq.md`](docs/faq.md)。

## 目录布局

```
agent-fleet/
├── docs/                          # 通用文档
│   ├── install-pattern.md         # 开发者基准：两个角色 / 两条安装路径 / 目录契约
│   ├── architecture.md            # 通用桥架构
│   ├── agent-host-setup.md        # Agent 端配置（~/.claude.json + skill 软链）
│   ├── install-for-agents.md      # agent 可读的安装手册
│   ├── use-cases.md               # 场景配方
│   ├── comparison.md              # 与 Appium / Playwright MCP / 云真机的对比
│   ├── faq.md                     # 长文 FAQ
│   └── platforms/<name>.md        # 各平台详细手册（设备端）
├── platforms/                     # 每平台一舱，自包含
│   ├── windows/
│   │   ├── platform.toml          # 清单：id / 端口 / host_os / 启用的能力
│   │   ├── README.md              # 速览
│   │   ├── server/                # MCP server 源码 + 依赖
│   │   ├── scripts/               # 安装 / 启动 / 排错脚本
│   │   ├── skills/using-win/      # 给 agent 用的 skill 文档
│   │   └── examples/              # claude-settings.json 片段
│   ├── macos/                     # 同样子结构
│   ├── android/                   # 同样子结构
│   └── ios/                       # 同样子结构
├── scripts/                       # 仓库级脚本
│   └── install-agent-side.py      # 一行命令把 MCP + skill 装到 ~/.claude.json
├── examples/                      # 跨平台示例
│   └── multi-platform-claude-settings.json
└── CHANGELOG.md
```

新增平台 → 在 `platforms/<name>/` 下落入同样的子结构。范式见 [`docs/install-pattern.md` § 添加新平台](docs/install-pattern.md)。

## 贡献

欢迎贡献！**agent-fleet 已在 Apache 2.0 许可证下公开发布，接受社区贡献。**

适合上手的贡献：新增平台（鸿蒙、Linux 桌面）、新的工具封装、文档翻译、真机测试报告。如果 agent-fleet 帮你省下了一次手工测试，**点一个 star 能让更多做 agent 的人找到它** —— 这个项目就是靠这个被发现的。

贡献流程和编码约定见 [`CONTRIBUTING.md`](CONTRIBUTING.md)，行为准则见 [`CODE_OF_CONDUCT.md`](CODE_OF_CONDUCT.md)。安全漏洞请通过 GitHub Security tab → "Report a vulnerability" 私密上报。

## 许可证

[Apache 2.0](LICENSE)
