# Use cases: what people actually do with agent-fleet

Each recipe below is a **prompt you can give your agent** plus the tools it will land on. They assume:
the MCP server is connected, `acquire(holder_name=...)` holds the device lease, and you have called
`list_capabilities()` to confirm what that device exposes.

> The prompts are written for Claude Code / Cursor / any MCP client. Replace `<device>` with the
> server name from your MCP config (`win-device`, `mac-device`, `android-device`, `ios-device`).

---

## 1. QA a Windows desktop app without writing a test harness

**Use when** the app has no API and you want an agent to walk a flow, not maintain a Selenium/pywinauto suite.

```text
Using win-device: launch C:\builds\Acme\Acme.exe, wait for the main window,
open Settings → Network, toggle "Use proxy", click Save, and verify the
status bar says "Settings saved". Screenshot each step. If anything fails,
dump the UI tree and tell me which element you could not find.
```

**What happens**

1. `launch_app` starts the executable and returns the process id.
2. Poll `find_elements` until the window's controls appear — no fixed `sleep`.
3. `find_elements(query="Settings")` locates by UIA name, not pixels; `tap_element` clicks it.
4. `dump_ui` gives the agent the control tree when a label is missing.
5. `take_screenshot` captures evidence; `read_process_output` / `run_shell` can grab logs.

**Why it is reliable**: UIA names survive DPI changes, window moves and theme changes. Coordinates do not.

---

## 2. Test an Android build on a real phone

**Use when** you want a smoke test on hardware, including OEM skins and real network conditions.

```text
Using android-device: install app/build/outputs/apk/debug/app-debug.apk on the
default phone, launch com.acme.app, tap "Sign in", type the test account,
tap "Continue", and confirm the home screen shows "Welcome". Then pull the
last 200 logcat lines and report any FATAL EXCEPTION.
```

**What happens**

| Step | Tool |
|---|---|
| Install the APK from the host | `install_app(path=..., replace=true)` |
| Launch by package id | `launch_app(package="com.acme.app")` |
| Tap by visible text | `find_elements(text="Sign in")` → `tap_element(text="Sign in")` |
| Type into the focused field | `type_text` (ASCII; Unicode depends on the device IME) |
| Assert the result | `find_elements(text="Welcome")` or `dump_ui` |
| Read logs | `run_shell("logcat -d -t 200")` — runs **on the device** |

Multiple phones attached? `list_devices` shows serials, `set_default_device` pins one, or pass `device=` per call.

---

## 3. Verify an iOS release on a real iPhone

**Use when** simulator coverage is not enough and you need the real device before shipping.

```text
Using ios-device: install the build on the connected iPhone, launch the app,
complete onboarding, take a screenshot of the paywall, and confirm the price
string matches the locale. Report the device model and iOS version.
```

**What happens**: `install_app` / `launch_app` / `dump_ui` / `find_elements` / `take_screenshot` — the same
tool names as Android and desktop. `device_info` returns model, OS version and UDID.

**Host requirement**: the iOS bridge runs on a **Mac** with Xcode command-line tools; the phone is connected
by USB. Free and paid signing modes are supported; the WDA daemon survives reboots.

---

## 4. One smoke test, four platforms

**Use when** you want the same critical path checked on Windows, macOS, Android and iOS before a release.

```text
Run this flow on each device in order — win-device, mac-device, android-device,
ios-device: launch the app, open the login screen, submit an empty form, and
confirm a validation error appears. Record pass/fail and a screenshot per device.
Stop and report on the first failure instead of continuing.
```

Because the tool vocabulary is identical, the agent does not need four scripts. The only difference is the
URL in its MCP config. Keep each platform's flow short and assert the same checkpoints.

---

## 5. Browser automation with your logged-in profile

**Use when** the task needs your real session — an internal dashboard, a vendor portal, a site that blocks
fresh browsers — and you do not want to export cookies.

```text
Using human_browser with profile "~/.fleet/work": open the admin console,
go to Billing → Invoices, download the latest PDF to ~/Downloads, and tell me
the invoice number. Do not submit any form.
```

**What happens**

1. `human_browser_open(profile="~/.fleet/work", url=..., activate=True)` starts your own Chrome profile.
2. `human_dom_locate(query="Invoices")` returns screen coordinates from the live DOM (read-only, no automation flags).
3. `human_dom_tap` / `human_dom_fill` act; `take_screenshot` or `human_dom_status()` verifies the state.
4. `human_dom_focused()` confirms the tab really has focus before OS-level input.

For Playwright-grade control (multi-tab scripting, network interception), use `agent_browser` instead —
but keep one profile string per identity: the same profile string means the same Chrome user-data-dir.

---

## 6. Reach a device in another office over Tailscale

**Use when** the phone or PC you need is not on your desk.

1. On the device host: install the bridge and join it to your tailnet (`agent-fleet setup` does both).
2. On the agent host: add the MCP server with the tailnet name, e.g. `http://lab-win11:8766/mcp`.
3. Call `get_status()` and `list_capabilities()` to confirm you are talking to the right machine.

No port forwarding, no public endpoint, no vendor relay. If you enable `--token`, put the bearer token in the
MCP client config.

---

## 7. Recover when the UI tree is empty

**Use when** the target is a game, a canvas, a Flutter/Electron surface with accessibility off, or a remote
desktop window.

```text
take_screenshot, then locate the "Export" button visually and click it.
If confidence is below 0.85, show me the candidates before clicking.
```

`vision_locate` returns ranked candidates with `score` and `ocr_conf`; `vision_tap` clicks the best match.
`hover_preview(x, y)` moves the mouse without clicking and returns a marked screenshot — use it before any
irreversible action.

This is the fallback, not the default: a vision click costs tokens and is less stable than an element click.

---

## Anti-patterns

| Don't | Do instead |
|---|---|
| Click raw coordinates first | `find_elements` → `tap_element`; coordinates only when no tree exists |
| `sleep(5)` between steps | Poll `find_elements` until the expected element appears |
| Two agents on one phone | `acquire(holder_name=...)`; the second gets `device_leased`, not a corrupted session |
| Submit / publish / delete without a check | verify state first; treat irreversible actions as human-confirmed |
| Assume a tool exists | `list_capabilities()` — optional capabilities can be off |

---

## Where to go next

- [README](../README.md) — install and architecture
- [FAQ](faq.md) — common objections and setup questions
- [Comparison](comparison.md) — agent-fleet vs Appium / Playwright MCP / device farms
- [Install for agents](install-for-agents.md) — hand the install to an agent
