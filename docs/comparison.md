# agent-fleet vs Appium, Playwright MCP and cloud device farms

Short version: **agent-fleet is not a replacement for a mature test framework.** It is the MCP layer that
turns devices you already own into tools an LLM agent can call. The comparison below is about fit, not
about "who wins".

## At a glance

| | agent-fleet | Appium | Playwright MCP | Single-platform MCP servers | Cloud device farms |
|---|---|---|---|---|---|
| Primary user | An LLM agent | A test engineer's code | An LLM agent | An LLM agent | A QA team |
| Interface | MCP tools | WebDriver client libraries | MCP | MCP | Web UI + APIs |
| Platforms | Windows, macOS, Android, iOS | Android, iOS | Browsers | One platform per server | Android, iOS (mostly) |
| Desktop GUI control | ✅ Windows, macOS | ❌ | ❌ | Windows-only or macOS-only | ❌ |
| Real mobile devices | ✅ your devices | ✅ mature ecosystem | ❌ | Mobile-only servers | ✅ vendor devices |
| Browser with your logged-in profile | ✅ `human_browser` | ❌ | Browser-only | ❌ | ⚠️ vendor profiles |
| Runs on your hardware | ✅ | ✅ | ✅ | ✅ | ❌ |
| Parallel device grid | ❌ (leases, one agent per device) | ✅ with a grid | N/A | ❌ | ✅ |
| Device model coverage | Only what you own | What you own + cloud | N/A | Only what you own | Thousands |
| Maturity | alpha | mature | young | varies | mature |
| License | Apache-2.0 | Apache-2.0 | Apache-2.0 | varies | commercial |

## What agent-fleet is

- An MCP server **per device** (`win-device`, `mac-device`, `android-device`, `ios-device`) with one
  semantically consistent tool set: screenshot, tap, UI tree, app lifecycle, files, shell, browser.
- A **jump-host model**: the agent connects to a Windows/macOS computer, which also reaches the phones
  attached to it (ADB, WebDriverAgent).
- A **multi-agent-safe** runtime: leases, session state, and per-device capability discovery.
- **Self-hosted** end to end: your network, your devices, your profiles.

## What agent-fleet is not

- Not a test runner. It has no assertions, reporting, retries or CI plugins. Your agent (or your test
  framework) owns the flow.
- Not a device grid. There is no scheduler that fans tests across 50 phones; cross-device coordination is
  on the roadmap (`0.10.0`).
- Not a device cloud. If you need 200 phone models, buy time on a farm.
- Not a computer-use model. It does not "look at pixels and decide"; it exposes deterministic tools and
  lets your agent choose. Vision is a fallback, not the core.

## vs Appium

**Appium** is a mature, code-first mobile automation framework with a huge ecosystem: language clients,
drivers, cloud integrations, recorders, parallel grids.

**Choose Appium when** you are writing a test suite in Java/Python/JS, need a grid, or need deep mobile
driver features.

**Choose agent-fleet when** you want an LLM agent to operate a device conversationally — exploratory QA,
"reproduce this bug on the phone", release verification — without writing a driver script. It also covers
desktop GUI, which Appium does not.

**They coexist.** Appium's server and agent-fleet's bridge can target the same phone; use Appium for the
regression suite and agent-fleet for agent-driven exploration.

## vs Playwright MCP

**Playwright MCP** exposes a browser to an agent: navigate, click, read the accessibility snapshot. It is
excellent when the task is web-only.

**agent-fleet's browser capabilities** (`agent_browser`, `human_browser`, `human_dom`) cover a
different need: the browser is one capability among desktop/mobile ones, and `human_browser` drives your
**real Chrome profile** with no automation flags, for sites that require a human identity.

**Choose Playwright MCP when** everything you need is a web page and you want the most direct browser tool.

**Choose agent-fleet when** the flow crosses browser → desktop app → phone, or when you need the logged-in
profile, or when you need the mobile app behind the web flow.

## vs single-platform MCP servers

Projects such as [Windows-MCP](https://github.com/CursorTouch/Windows-MCP),
[mobile-mcp](https://github.com/mobile-next/mobile-mcp) and
[macos-automator-mcp](https://github.com/steipete/macos-automator-mcp) are focused and often excellent at
one platform. They are the right tool if you only need that platform.

**Choose agent-fleet when** you need more than one platform and want the agent to keep one vocabulary:
`take_screenshot` / `tap` / `dump_ui` mean the same thing on Windows, macOS, Android and iOS. It also adds
the jump-host model (a PC that reaches attached phones), leases for multiple agents, and optional
browser/vision/human-DOM capabilities.

**Cost of the choice**: a focused server may have deeper platform-specific features (for example, finer
Windows UIA controls or Android accessibility-service modes) than agent-fleet's unified surface. Check
`list_capabilities()` and the per-platform docs before assuming parity.

## vs cloud device farms

Services like BrowserStack, Sauce Labs and LambdaTest give you **thousands of real devices** with a grid,
reporting and vendor support. That is the right answer for broad device coverage and parallel regression.

**Choose a farm when** you need model coverage, scale, or a vendor SLA.

**Choose agent-fleet when** the devices are already on your desk, the work involves your logged-in accounts
and internal networks, or you want an agent to operate a device without uploading anything to a third party.

**The trade-off is explicit**: you get privacy, zero per-minute cost and desktop control; you give up device
variety and grid scale.

## Decision table

| Your situation | Best fit |
|---|---|
| "Let Claude Code reproduce this bug on my Android phone" | agent-fleet |
| "Write a 2,000-case regression suite for iOS" | Appium (+ a grid or farm) |
| "Automate this internal web dashboard with my session" | agent-fleet `human_browser` |
| "Test a marketing page in Chromium" | Playwright MCP |
| "Test a Windows installer end to end" | agent-fleet `win-device` |
| "Validate on 150 phone models" | Cloud device farm |
| "Give an agent one vocabulary across desktop and mobile" | agent-fleet |
| "I need a supported commercial SLA" | Cloud device farm / vendor |

## Caveats we want to be explicit about

- agent-fleet is **alpha**. Tool names and behavior can change between minor versions.
- The **iOS host must be a Mac**; Android and desktop hosts can be Windows or macOS.
- Optional capabilities (`agent_browser`, `human_dom`) depend on Chrome/Node and an opt-in marker; a default
  install may not expose them. Always call `list_capabilities()`.
- Vision tools are a fallback. Element-based interaction is cheaper and more stable.

## See also

- [Use cases](use-cases.md)
- [FAQ](faq.md)
- [Architecture](architecture.md)
