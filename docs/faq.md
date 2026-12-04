# FAQ

## Basics

### What is agent-fleet in one sentence?

agent-fleet is a set of MCP servers that let an LLM agent operate real Windows, macOS, Android and iOS
devices — screenshots, taps, UI trees, app install/launch, files, shell and browser — using one tool
vocabulary.

### What is MCP?

The [Model Context Protocol](https://modelcontextprotocol.io) is an open protocol for exposing tools to LLM
applications. agent-fleet speaks MCP over streamable HTTP: each device is one endpoint
(`http://<host>:<port>/mcp`), and your agent discovers its tools like any other MCP server.

### Which devices are supported?

| Platform | Host | Notes |
|---|---|---|
| Windows 10/11 | Windows | UIA-first; pywinauto under the hood |
| macOS 12+ | macOS | Accessibility API + AppleScript; GUI permissions required |
| Android | Windows or macOS | ADB; USB, wireless or hybrid; multi-device |
| iOS / iPadOS | **macOS only** | WebDriverAgent on a real device; free or paid signing |

A Linux machine can be the **agent host** (it only needs an MCP client), but the device bridge runs on
Windows or macOS.

### Do I need to modify or instrument the app under test?

No. agent-fleet is black-box: it uses the platform's accessibility/UI layer (UIA, macOS AX, Android
UIAutomator, iOS accessibility via WDA). No SDK, no test build, no code changes.

### Does it require root or jailbreak?

No. Android uses ADB (developer options + USB debugging). iOS uses WebDriverAgent signed with your
development certificate — no jailbreak.

### What do I need on the device host?

Python 3.10+, `uv`, and the platform's prerequisites: Windows has no extra runtime requirement beyond
Python; macOS needs GUI permissions; Android needs `adb`; iOS needs Xcode command-line tools and a Mac.
Chrome is optional (browser capabilities), Node is optional (`agent_browser`).

### Is it free?

Yes. Apache-2.0. There is no hosted service, no per-minute billing and no account.

## Using it

### Which agents work with it?

Claude Code, Cursor, Cline, OpenClaw, Antigravity and Hermes have generated configs in the setup wizard.
Any MCP client that supports streamable HTTP can connect; call `list_capabilities()` first.

### Why do I see fewer tools than the README says?

The README counts the **fixed** surface of a default install. Two things change the runtime list:

- `agent_browser` proxies the installed `@playwright/mcp`, so its tool count depends on that version.
- `human_dom` is opt-in (+5 tools) and only appears after the host marker exists.

`list_capabilities()` is the only authority. Optional capabilities can also be disabled in
`platforms/<name>/platform.toml`.

### Can the agent see the screen without vision?

Yes. `dump_ui` / `find_elements` read the native accessibility tree, which is text and costs far fewer
tokens than a screenshot. Vision (`vision_locate`, `vision_tap`) is a fallback for canvases, games and web
views that expose no tree.

### Does it work with emulators and simulators?

Android emulators appear through ADB and work like physical devices. The iOS bridge targets **real devices**
via WebDriverAgent; iOS Simulator support is not the supported path.

### Can two agents use the same device?

They can share it over time, not at the same time. Call `acquire(holder_name=...)`; the second agent gets
`{ok:false, reason:"device_leased"}` with the current holder and an auto-release countdown. Any device call
renews the lease; ten idle minutes releases it.

### Can I run it over the internet?

Yes, but do not expose the port publicly. Join the device host and the agent host to the same Tailscale
tailnet and use the tailnet name. For defense in depth, start the bridge with `--token` and put the bearer
token in the MCP client config.

### What happens when the MCP server restarts?

MCP sessions live in the server process, so clients receive "invalid or expired session ID" and reconnect.
Device leases are re-bound by calling `acquire` again with the same `holder_name`. The `~/.agent-fleet/session-audit.log`
records created/reused/expired sessions.

## Troubleshooting

### `device_leased`

Another session holds the device. Read `current_holder` and `auto_release_in_seconds` from the response;
wait, or ask the holder to `release`. Do not retry in a tight loop.

### Tools are missing after enabling a capability

Three common causes:

1. the capability is not registered for that platform (Android/iOS add fewer optional modules);
2. `.fleet/config.toml` overrides `platform.toml` and disables it;
3. the server was not restarted — capabilities are registered at import time.

Restart the server, then call `list_capabilities()` again.

### `human_dom` says `installed=true, connected=false`

That is not "not installed". The extension is on disk but the browser is not connected to the bridge.
Reopen the browser profile (`human_browser_open(profile=...)`) or navigate to the target page, then check
`human_dom_status()`.

### The UI tree is empty or incomplete

Some apps disable accessibility, or render into a canvas/WebView. Take a screenshot and use the vision
fallback; for Electron apps with accessibility off, enable the app's accessibility flag if it has one.
`dump_ui` also accepts a depth limit — increase it if the tree is truncated.

### macOS says the app is not allowed to control the computer

Grant Accessibility and Screen Recording to the terminal/agent process in System Settings → Privacy &
Security. The setup wizard opens the right panes and explains each prompt.

### Where do I report a bug?

Open a GitHub issue with: platform, bridge version (`get_status()`), the exact tool call, the response, and
a screenshot if visual. Security issues go through the Security tab, not public issues.

## Project

### Why the name "agent-fleet"?

Because one agent can reach a fleet of devices — a PC, a Mac, a phone, a tablet — through the same
interface, instead of one bespoke automation stack per platform.

### How can I contribute?

See [CONTRIBUTING.md](../CONTRIBUTING.md). Good first contributions: a new platform bay (HarmonyOS, Linux
desktop), tool wrappers, documentation translations, and real-device test reports. If the project saves you
time, a star helps other agent builders find it.

### Is there a roadmap?

Yes: [docs/roadmap.md](roadmap.md). Near-term work includes cross-device coordination, a stable `1.0`, and
more platform coverage.
