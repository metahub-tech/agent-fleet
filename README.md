# agent-fleet

**Give your AI agent hands and eyes on real devices — Windows, macOS, Android and iOS — over MCP.**

[![License](https://img.shields.io/badge/license-Apache%202.0-blue.svg)](LICENSE)
[![Status](https://img.shields.io/badge/status-v0.8.14--alpha-blue.svg)](https://github.com/metahub-tech/agent-fleet/releases/tag/v0.8.14-alpha)
[![MCP](https://img.shields.io/badge/protocol-MCP-6f42c1.svg)](https://modelcontextprotocol.io)
[![Platforms](https://img.shields.io/badge/devices-Windows%20%7C%20macOS%20%7C%20Android%20%7C%20iOS-16a34a.svg)](#supported-platforms)

**English** · [简体中文](README.zh-CN.md) · [日本語](README.ja.md) · [한국어](README.ko.md) · [Español](README.es.md) · [Français](README.fr.md) · [Deutsch](README.de.md) · [Português (BR)](README.pt-BR.md) · [Русский](README.ru.md)

<p align="center">
  <img src="docs/assets/agent-fleet-demo.gif" alt="agent-fleet demo — an LLM agent driving a real iPad over MCP" width="320">
  <br><sub><em>An LLM agent driving a real iPad over MCP — no human hands.</em></sub>
</p>

> **Give your LLM agent its own fleet of physical devices.**
> agent-fleet connects **Claude Code, Cursor, Cline** and any **MCP** client to real **Windows, macOS, Android and iOS** hardware. Your agent can take screenshots, tap and type, read native UI trees, install and launch apps, move files, run shell commands and drive a browser — on machines you already own.
>
> No cloud device farm. No per-minute billing. Your devices, reachable over a private Tailscale mesh.
>
> One command to install:
>
> ```bash
> uvx --from "git+https://github.com/metahub-tech/agent-fleet@v0.8.14-alpha#subdirectory=cli" agent-fleet setup
> ```
>
> **Handing this to an agent instead of doing it yourself?** Give it [`docs/install-for-agents.md`](docs/install-for-agents.md) — a deterministic playbook that installs the MCP server, links the skills (`using-win` / `using-human-dom` / …) into the agent's own skill directory, provisions the human-browser DOM extension, and hands back only the four steps a human must do (OS permissions, ADB authorization, iOS signing, Tailscale login).

| At a glance | |
|---|---|
| **Devices** | Windows 10/11 PC · macOS 12+ · Android phone/tablet · iPhone/iPad |
| **Interface** | MCP over streamable HTTP — one URL per device, same tools everywhere |
| **Agent clients** | Claude Code · Cursor · Cline · OpenClaw · Antigravity · Hermes · any MCP client |
| **Tool surface** | Per-platform tool sets — call `list_capabilities()` for the exact runtime surface; optional browser and vision capabilities |
| **License** | Apache-2.0 — self-hosted, auditable, extensible |
| **Status** | `v0.8.14-alpha` — interfaces may still change |

## Why agent-fleet

- **One tool vocabulary, four operating systems.** `take_screenshot`, `tap`, `dump_ui`, `launch_app`, `run_shell` … mean the same thing on every platform. Switching devices is swapping a URL, not rewriting your agent.
- **Real hardware, not a rented farm.** Your PCs, your phones, your logged-in profiles. Reach them from anywhere over Tailscale; nothing is uploaded to a vendor.
- **Accessibility-first, vision as fallback.** Read the native UI tree (`dump_ui`, `find_elements`) and click by element instead of guessing pixels. Screenshots and OCR are there for canvases, games and web views that expose no tree.
- **A browser with your real identity.** `human_browser` drives your own Chrome profile and `human_dom` gives DOM-level precision without automation flags. `agent_browser` adds Playwright-grade browser control when you want it.
- **Built for multiple agents.** Per-device leases stop two agents from fighting over one phone or one desktop.
- **Open source, Apache-2.0.** Read every line, add a platform, or run it entirely inside your own network.

## What you can do with it

| Scenario | What the agent does | Runs on |
|---|---|---|
| **Desktop GUI testing** | Launch the app, dump the UI tree, click by label, assert windows, screenshot on failure | Windows, macOS |
| **Mobile E2E on real phones** | Install the build, launch it, tap by text, type, swipe, read the accessibility tree, uninstall | Android, iOS |
| **Cross-platform smoke tests** | Run one test flow across desktop and mobile with the same tool names | All four |
| **Agent-driven RPA** | Read and write files, run shell commands, drive legacy desktop apps that have no API | Windows, macOS |
| **Browser work with your session** | Open your real Chrome profile, fill forms, read the DOM, upload/download files | Windows, macOS |
| **Remote device access** | Operate a phone or PC in another office over a private Tailscale mesh | All four |
| **Debug a running app** | List processes, read logs, inspect windows, capture the screen at the moment of failure | Windows, macOS |
| **Release verification** | Install the artifact on a real device and walk the critical path before shipping | Android, iOS |

See [`docs/use-cases.md`](docs/use-cases.md) for step-by-step recipes and copy-paste prompts.

## Works with your agent

The setup wizard emits ready-to-paste MCP config for **Claude Code, Cursor, Cline, OpenClaw, Antigravity and Hermes**. Any other MCP client works too — point it at `http://<device-host>:<port>/mcp` and call `list_capabilities()` to see what that device can do.

```text
Claude Code / Cursor / Cline / …  ──MCP──▶  win-device    :8766
                                            mac-device    :8767
                                            android-device :8768
                                            ios-device     :8769
```

## How it works

The agent connects to a **computer** (Windows or macOS) — its "hands" — and uses it both to drive the computer directly and as a **jump host** to devices attached to it: Android over ADB, iOS over WebDriverAgent. The iOS host must be a Mac.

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

In principle, any device a human can manage through a computer, the agent can too. The tool interface stays semantically consistent across platforms; switching devices is just swapping a URL in `~/.claude.json`.

See [`docs/architecture.md`](docs/architecture.md).

## Quick Start

**Newcomers / one-shot flow** — on the device to be controlled (a PC, or a PC with phones attached):

```bash
# macOS / Linux  —  NOT `curl ... | bash`!  The wizard is interactive and bash
# piped from curl uses stdin for the script itself, so questionary's prompts
# die with EOFError.  The `bash -c "$(...)"` form puts the script in argv and
# leaves stdin = terminal.
bash -c "$(curl -fsSL https://raw.githubusercontent.com/metahub-tech/agent-fleet/main/install.sh)"

# Windows  —  `irm | iex` is fine on PowerShell because iex runs the script in
# the current session and Read-Host reads from the console host, not stdin.
powershell -ExecutionPolicy Bypass -c "irm https://raw.githubusercontent.com/metahub-tech/agent-fleet/main/install.ps1 | iex"
```

Or, if you already have uv (during the v0.8.14-alpha phase it is pulled from git, not yet on PyPI):

```bash
uvx --from "git+https://github.com/metahub-tech/agent-fleet@v0.8.14-alpha#subdirectory=cli" agent-fleet setup
```

> macOS 12 users must run `brew install coreutils` first (uv's wrapper uses `realpath`, which macOS 12 lacks by default; see [#2](https://github.com/metahub-tech/agent-fleet/issues/2)).

The wizard walks you through: pick a role → install the MCP server → configure Tailscale → interactively guide GUI permissions / ADB authorization → run a health check → emit config snippets for 6 agent frameworks.

**Power users** can still call the underlying scripts directly — `docs/install-pattern.md` remains valid (the "advanced manual").

| You are | Read |
|---|---|
| **A newcomer** (let the wizard drive) | run the command above and follow the prompts |
| **A device admin scripting your own deployment** | [`docs/install-pattern.md`](docs/install-pattern.md) (low-level script contract) |
| **An agent operator** | paste the wizard's snippet into your agent config; see also [`docs/agent-host-setup.md`](docs/agent-host-setup.md) |
| **An agent installing this for a human** | [`docs/install-for-agents.md`](docs/install-for-agents.md) (agent-readable playbook) |
| **A contributor** (design docs) | [`docs/internal/design/2026-05-11-agent-fleet-cli.md`](docs/internal/design/2026-05-11-agent-fleet-cli.md) |

## Supported platforms

| Component | Version | Status |
|---|---|---|
| Windows 10/11 bridge | `0.2.0` | ✅ Released (win-device, 75 tools — 44 core+discovery, +27 agent_browser, +1 human_browser, +3 vision (browser caps need Chrome/node); streamable-http) |
| macOS 12+ bridge | `0.3.0` | ✅ Released (mac-device, launchd, 74 tools — 43 core+discovery, +27 agent_browser, +1 human_browser, +3 vision (browser caps need Chrome/node); GUI-permission flow) |
| Android bridge | `0.7.0-alpha` | ✅ Released (android-device, **31 tools**, multi-device + USB + Wireless + Hybrid ADB) |
| agent-fleet CLI wizard | `0.5.0-alpha` | ✅ Released (`uvx agent-fleet setup` one-shot install; configs for 6 frameworks) |
| role rename → `<os>-device` + macOS permission primer | `0.6.0-alpha` | ✅ Released |
| v0.6.x patches (UI introspection, smoke tests, bugfixes, installer hardening…) | `0.6.1–0.6.15` | ✅ Released — see [CHANGELOG.md](CHANGELOG.md) |
| iOS / iPadOS bridge | `0.8.0-alpha` | ✅ Released (ios-device, 30 tools, WebDriverAgent + pymobiledevice3, iPad verified) |
| iOS WDA daemon (boot-survival + keep-alive) | `0.8.2-alpha` | ✅ Released (go-ios runwda + tunneld launchd; free/paid signing modes) |
| Cross-device coordination | `0.10.0` | 🔭 Future |
| Public stable release | `1.0.0` | 🔭 Future (after community feedback on the alpha) |

See [`docs/roadmap.md`](docs/roadmap.md).

## Tool surface

Every device exposes the same families of tools. Counts in the status table describe a **full install** with Chrome/Node present: the `agent_browser` proxy follows the installed `@playwright/mcp`, and `human_dom` is opt-in (+5 tools). The only authority at runtime is `list_capabilities()`.

| Family | Examples | What it gives the agent |
|---|---|---|
| Screen & input | `take_screenshot`, `tap`, `swipe`, `long_press`, `type_text`, `press_key`, `move_mouse`, `paste_text` | See the screen and act like a user |
| UI understanding | `dump_ui`, `find_elements`, `tap_element`, `list_ui_elements`, `inspect_window`, `hover_preview` | Element-level targeting instead of pixel guessing |
| Apps & devices | `launch_app`, `terminate_app`, `install_app`, `list_devices`, `current_app`, `device_info` | Manage the device and the app under test |
| Files & shell | `read_file`, `write_file`, `create_directory`, `push_file`, `pull_file`, `run_shell`, `start_process`, `read_process_output` | Stage fixtures, read logs, run commands |
| Browser | `agent_browser`, `human_browser`, `human_dom` | Playwright control, your real Chrome profile, DOM-level precision |
| Vision | `vision_locate`, `vision_tap`, `vision_locate_image` | Fallback for canvases and web views with no accessibility tree |
| Coordination | `acquire`, `release`, `get_status` | Safe multi-agent use of one device |

## How it compares

| | agent-fleet | Appium | Playwright MCP | Single-platform MCP servers | Cloud device farms |
|---|---|---|---|---|---|
| Platforms | Windows, macOS, Android, iOS | Android, iOS | Browsers | One platform each | Android, iOS |
| Interface | MCP tools | WebDriver client libraries | MCP | MCP | Web/API dashboards |
| Runs on your hardware | ✅ | ✅ | ✅ | ✅ | ❌ vendor hardware |
| Desktop GUI control | ✅ Windows, macOS | ❌ | ❌ | Windows-only or macOS-only | ❌ |
| Real mobile devices | ✅ | ✅ (mature ecosystem) | ❌ | Mobile-only servers | ✅ |
| Browser with your logged-in profile | ✅ `human_browser` | ❌ | Browser-only | ❌ | ⚠️ vendor profiles |
| Multi-agent device leases | ✅ | ❌ | ❌ | ❌ | N/A |
| Maturity | alpha | mature | young | varies | mature |

This is not a claim of feature parity with mature frameworks. Appium is a deep mobile automation ecosystem; agent-fleet is the **MCP layer that exposes devices you already own to an agent**, with one tool vocabulary across desktop and mobile. They can coexist: use Appium inside your test suite, and agent-fleet to let an agent drive the same device.

See [`docs/comparison.md`](docs/comparison.md) for the longer version and "when to choose what".

## FAQ

**Which agents does it work with?**
Claude Code, Cursor, Cline, OpenClaw, Antigravity and Hermes have generated configs. Any MCP client can connect to the streamable-HTTP endpoint.

**Do I need a cloud device farm or a vendor account?**
No. You run the bridge on your own Windows/macOS machine. Devices can be local (USB/ADB) or remote over Tailscale.

**Can it control a real iPhone?**
Yes — the iOS bridge uses WebDriverAgent on a real device, hosted by a Mac. Free and paid signing modes are both supported.

**Does my agent host have to be Windows or macOS?**
No. The agent can run anywhere; only the **device bridge** needs Windows or macOS (and iOS needs a Mac host).

**Is it production-ready?**
It is alpha: interfaces can change between minor versions. The Windows, macOS, Android and iOS bridges are used daily for real-device work, and every release ships with a changelog.

**Is it safe to expose a device?**
The bridge binds to your network and supports a bearer token (`--token`); Tailscale keeps it private. Device leases prevent concurrent agents from colliding. See [`SECURITY.md`](SECURITY.md).

More questions: [`docs/faq.md`](docs/faq.md).

## Repository layout

```
agent-fleet/
├── docs/                          # shared docs
│   ├── install-pattern.md         # developer baseline: two roles / two install paths / directory contract
│   ├── architecture.md            # common bridge architecture
│   ├── agent-host-setup.md        # agent-side config (~/.claude.json + skill symlinks)
│   ├── install-for-agents.md      # agent-readable install playbook
│   ├── use-cases.md               # scenario recipes
│   ├── comparison.md              # agent-fleet vs Appium / Playwright MCP / device farms
│   ├── faq.md                     # long-form FAQ
│   └── platforms/<name>.md        # per-platform manual (device side)
├── platforms/                     # one self-contained bay per platform
│   ├── windows/
│   │   ├── platform.toml          # manifest: id / port / host_os / enabled capabilities
│   │   ├── README.md              # at-a-glance
│   │   ├── server/                # MCP server source + deps
│   │   ├── scripts/               # install / launch / troubleshoot scripts
│   │   ├── skills/using-win/      # skill docs for the agent to use
│   │   └── examples/              # claude-settings.json snippets
│   ├── macos/                     # same sub-structure
│   ├── android/                   # same sub-structure
│   └── ios/                       # same sub-structure
├── scripts/                       # repo-level scripts
│   └── install-agent-side.py      # one command to install MCP + skill into ~/.claude.json
├── examples/                      # cross-platform examples
│   └── multi-platform-claude-settings.json
└── CHANGELOG.md
```

To add a platform → drop the same sub-structure under `platforms/<name>/`. See [`docs/install-pattern.md` § Adding a new platform](docs/install-pattern.md).

## Contributing

Contributions welcome! **agent-fleet is publicly released under the Apache 2.0 license and accepts community contributions.**

Good first issues: adding a new platform (HarmonyOS, Linux desktop), new tool wrappers, docs translations, and real-device test reports. If agent-fleet saves you a manual test run, **a star helps other agent builders find it** — that is how this project gets discovered.

See [`CONTRIBUTING.md`](CONTRIBUTING.md) for the contribution flow and coding conventions, and [`CODE_OF_CONDUCT.md`](CODE_OF_CONDUCT.md) for the code of conduct. Report security vulnerabilities privately via the GitHub Security tab → "Report a vulnerability".

## License

[Apache 2.0](LICENSE)
