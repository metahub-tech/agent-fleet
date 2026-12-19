---
name: using-agent-fleet
description: "Use FIRST whenever any agent-fleet device MCP server is connected (win-device, mac-device, android-device, ios-device; tools such as take_screenshot, tap, find_elements, list_capabilities, human_browser_open, human_dom_locate, vision_locate, browser_navigate) or before the first device operation in a session. Entry-point guide: discover live capabilities, choose the cheapest reliable lane (accessibility → DOM → OCR → screenshot), pick human_browser vs agent_browser correctly, enable the human_dom extension for real-browser work, and use profiles/leases without collisions. Load the named per-platform/capability skill before diving in."
---

# Using agent-fleet devices

This is the **entry-point / routing skill** for every agent-fleet device server. The platform-specific skills (`using-win`, `using-mac`, `using-android`, `using-ios`) and capability skills (`using-human-browser`, `using-human-dom`, `using-vision`, `using-fleet-browser`) hold the detailed recipes and failure tables. **This file tells you which one to load, and the rules that prevent the expensive mistakes.**

## 0. Thirty-second start (do this every session)

1. **Call `list_capabilities()` first.** It is the only authoritative live view of this device: each entry has `id`, `status` (`enabled` / `disabled` / `unavailable`), `tools`, `skill`, `usage_hint`, and a `reason` when unavailable. Do not guess tool names or availability from memory/docs. Tools that are enabled are already registered (your client may hide them behind tool search).
2. **Load the `skill` it names for the capability you are about to use**, plus the platform skill for this device. If a capability says `skill: "using-human-dom"`, load `using-human-dom` before calling its tools.
3. **Check the lease if this device may be shared.** `get_status()` shows the current holder (plus a diagnostic `holder_session_hash`; the lease token is never exposed). Before a multi-step flow, call `acquire(holder_name="<your-agent-name>")` — the response includes a secret **`lease_token`**. Pass `lease_token=<token>` on **every** device-touching call while you hold the lease (including browser / vision / human_dom tools and `release`). The token — not the holder name and not the MCP session — is the caller identity: another agent sharing the same MCP session is denied, and the token keeps working across MCP reconnects. Every allowed device call renews the lease; the idle timeout is **10 minutes**. `{ok:false, reason:"device_leased"}` with `lease_token_required:true` means the lease is held: if you are the holder, pass your token; otherwise wait for expiry, ask the holder to release (with its token), or use another device — do **not** loop. If you lose the token, wait for idle expiry instead of guessing; knowing `holder_name` never re-acquires or releases someone else's lease.

## 1. Pick the right lane (the biggest efficiency lever)

| Task | Lane | Why / first tool |
|---|---|---|
| Native app UI, dialogs, menus, forms (Win/macOS) | **Accessibility / UIA** | `find_elements` / `tap_element` / `dump_ui` / `inspect_window` — live semantic match, survives layout/scroll/resolution drift. Fall back to `take_screenshot` + `tap(x,y)` only if it misses. |
| Web page on a **real account / real identity** (must look like a human, zero automation traces) | **`human_browser` + `human_dom`** | `human_browser_open(profile=P)` opens the host's real Chrome; `human_dom_*` gives DOM-accurate coordinates from a read-only extension. **Never use `agent_browser` for a real account**, not even to “just check”. |
| Web page for testing, scraping, browsing to learn, throwaway identity | **`agent_browser`** | Playwright: `browser_navigate` → `browser_snapshot` (a11y tree + refs) → click/type by ref. Fast and semantic, but has automation traces and an **isolated profile** (no real login). Load `using-fleet-browser` if installed. |
| Element is canvas / custom widget / shadow DOM / dynamic overlay, or `human_dom_*` says `suggest: "vision_locate"` | **OCR fallback** | `vision_locate` / `vision_tap`; actions remain OS-level `tap` / `type_text`. Load `using-vision`. |
| OCR also fails, or you just need to confirm what is on screen | **Screenshot + visual estimate** | `take_screenshot` + `tap(x,y)` — the **last** resort (image tokens, lowest precision). |
| Files, shell, processes, app lifecycle | **Core platform tools** | See the platform skill for read/write/search, `start_process`, `run_shell`, `launch_app`, `terminate_app`. |

**Critical boundary:** browser **page content is not in the OS accessibility tree**. `find_elements` / `tap_element` on a Windows/macOS host only see Chrome's own window chrome (tabs, address bar), never the web page. For page content use `human_dom_*` (real-browser profile) or `vision_locate` / screenshot fallback. And `agent_browser` is a different browser/profile — its logins and cookies are not the human's.

## 2. The human_browser + human_dom path (the one most agents miss)

`human_dom` is a **read-only Chrome extension companion** to `human_browser`. It matches visible text / `aria-label` / `placeholder` / CSS selectors and returns exact screen coordinates in the same coordinate space as `tap` / `take_screenshot`. It never clicks, never mutates the DOM, never injects synthetic events — all actions remain genuine OS-level `tap` / `type_text` / `press_key`. It is the cheapest, most reliable way to operate a real browser; do not default to screenshot-guessing.

**Two enablement layers — check which one is missing instead of reinstalling:**

1. **Host layer:** marker file `~/.fleet/human-dom-ready` exists and the device server was restarted after it was created. Without it, `list_capabilities()` reports `human_dom` as `unavailable` and the `human_dom_*` tools are not registered at all. Follow `using-human-dom` for provisioning; the repo's install scripts create the marker, or create it with `run_shell` and restart the server.
2. **Profile layer:** the extension is a **per-profile copy** baked with that profile's bridge port + profile id (`~/.fleet/human-dom-ext/<profile_id>/`). A fresh dedicated profile has not loaded it yet. `human_dom_status(profile=...)` is the truth: `installed=true, connected=false` does **not** mean “not installed” — it usually means the target page is not open/navigated yet, or the content script needs a page refresh.

**How to load it on a dedicated profile:** `human_browser_open(profile=P)` auto-bakes the profile's extension copy. Installing it into Chrome requires a one-time bootstrap through a temporary debug port (`human_browser_open(..., profile=P, debug_port=True)`) or the repo's setup script / manual Load-unpacked. The default `debug_port=False` mode is the **zero-trace** operating mode and intentionally does **not** auto-install: a bound debug port makes `navigator.webdriver` true. Bootstrap once, then reopen/operate with `debug_port=False`. If `human_dom_*` reports not connected after a cold start, read the profile's `note` / `human_dom_status` and follow `using-human-dom`.

**Same `profile` string in every call:** `human_browser_open(profile=P)`, `human_dom_locate/tap/fill/read(profile=P)`, and any browser/lease tool. Omitted `profile` means the host's **default daily Chrome**, not your dedicated profile. For any recurring operator or real account, pin one dedicated persistent profile (e.g. `~/.fleet/<account-id>`) so login persists across runs and is isolated from the user's personal browsing.

**Locate / read decision order (do not repeat a failed call):**

1. `human_dom_locate(query=...)` or `human_dom_locate(css=...)` — interactive elements with matching text/aria/placeholder/CSS → `center` / `box`. For contenteditable editors, pass `css="[contenteditable]"`; for unknown containers use CSS alone.
2. If `locate` returns 0 or `suggest: "vision_locate"`: `human_dom_scroll_into_view(query=...)` searches **all** elements (including non-interactive text) and returns fresh screen coordinates; `human_dom_read(selector, mode=...)` reads text/count/html/attrs/rect; `human_dom_hover(query=...)` triggers hover-only menus (wait for the settle time); `human_dom_activate_tab(tab=<url-substring>)` switches multi-tab targets; `human_dom_read_images(...)` finds real images (check `src` / `kind` / `box` / `natural`).
3. Still nothing → `vision_locate` OCR → screenshot + visual estimate. **Never** retry the same `locate` in a loop or click a coordinate computed before scrolling/layout changes — re-locate after any scroll, navigation or DOM change.

**Before any OS-level input** (`tap`, `type_text`, `paste_text`, `press_key`, `swipe`): confirm the target window is actually in front — `human_dom_focused(profile=P)` answers “does Chrome's focused tab have focus inside Chrome?”; `current_app()` answers “is Chrome the foreground OS app?”. OS input lands on whatever window is physically in front. Verify once at the start of an uninterrupted action group, and **re-check after any wait / load / navigation / retry**; if not front, `human_browser_open(profile=P, activate=True)` then re-check once. If the check tool is unavailable/errors, fall back to `take_screenshot`; don't get stuck.

**`human_dom_fill` failure semantics** (do not blindly retry): `target_not_found` / `target_not_editable` = nothing was written → switch method (e.g. `scroll_into_view` → tap → `clipboard_set_html` → `press_key ctrl+v` → `human_dom_read` to verify); `write_failed` = may retry; `verify_inconclusive` = content may already be written → **read first**, do not re-fill. `css` can be used without a query.

**Verify with the right signal:** `human_dom_read` / `read_images` (not just “text is still in the DOM”), `navigated` is tri-state (`true` / `"pending"` / `false` — don't re-navigate on `"pending"`), `ext_ok` / `ext_version` for extension freshness, `tabs_connected` / `tabs[]` for tabs. After a **device server restart**, already-open pages do not re-inject the content script — refresh the target page (F5 / reopen) instead of reinstalling the extension. Extension-version mismatch (`ext_outdated` / `ext_ok=false`) has its own reload sequence in `using-human-dom`.

**Do not poll expensively:** `human_dom_status()` scans **all** profiles (seconds); use it for first-time triage. In a polling loop use `human_dom_focused(profile=...)` or just attempt the operation and branch on the returned `reason`.

**Real-account rule:** if the task is acting as the person on a real logged-in account, use `human_browser + human_dom` **from the first navigation through every operation** (including the login scan). `agent_browser` runs an isolated profile: logging in there leaves the human profile logged out and causes endless re-login. Load `using-human-browser` for profile persistence, resume and zero-trace discipline.

## 3. Coordinates, waiting, batching, long jobs (core rules)

- **Coordinates are screen/tool-space, not displayed-preview pixels.** `take_screenshot` returns an image in the same space as `get_screen_size` and `tap`/`swipe` (platform details: Windows physical/DPI-aware screen pixels, macOS logical points, Android device pixels, iOS points — see the platform skill). If your viewer downscales the image, convert back to the source space before computing `tap(x,y)`.
- **Element-first, coordinate-last:** prefer semantic element tools (UIA on desktop, `human_dom` in real browser, Playwright refs in `agent_browser`); use coordinates when the element is not exposed.
- **Wait on the device, not with mental sleeps:** after an action that opens a window/dialog/panel or page, use `wait_for(kind="window" | "foreground" | "text", target=..., timeout_ms=...)`. A `{ok:false, reason:"timeout"}` is a normal answer — pick a fallback instead of retrying blindly.
- **Batch fixed action sequences** with `run_actions(steps=[...])` (allowlisted tools only; validation is all-or-nothing; failures are reported per step). Don't batch long shell commands or binary fetches.
- **Long-running commands:** use `start_process` + `read_process_output` (poll, don't block the MCP call); use `run_shell` only for one-shot short commands. Know the shell/process tool for this platform from its skill.
- **Files:** `read_file` for text (use `offset=-N` for tails), `edit_block` for exact replacement, `start_search` + `get_more_search_results` for regex across files, `write_file` for text. Binary transfer is `file_put` / `file_get` (base64, 4 MiB limit, returns sha256; never silently truncated). Don't dump large files into context.
- **UI hierarchy tools can be expensive or timeout** (`uia_timeout` etc.) — narrow with `window_title` / `control_type`, or drop to screenshot/vision fallback; do not raise the timeout and retry in a loop.

## 4. Multi-device, profiles, leases

- **Android/iOS may expose multiple devices.** Call `list_devices()`; pass `device=<alias|serial>` on every call, or call `set_default_device(device=...)` once per session for a sticky default. Use stable aliases; don't assume the first device is the target.
- **A device lease is bound to its `lease_token`.** `acquire` / `release` / `get_status` / discovery tools are always callable; once a holder exists, every device/browser/vision tool call must pass `lease_token=<token>` (the one returned by `acquire`), otherwise it is refused with `device_leased` + `lease_token_required:true` — even on the same shared MCP session. Every allowed call auto-renews; 10 minutes of no device activity releases it. The token survives MCP reconnects; knowing `holder_name` or reconnecting is never proof of ownership.
- **Browser profiles are exclusive OS resources.** One Chrome user-data-dir per profile; `human_browser` and `agent_browser` pointing at the same `profile` value share that on-disk `user-data-dir` → same login, and only one Chrome can hold it at a time. Quit the other engine first (`browser_quit(profile=...)`) before switching. `browser_status()` shows live leases. Never assume `agent_browser`'s `isolated` profile has the human's login.

## 5. Failure routing (diagnose, don't guess)

| Symptom | Meaning / action |
|---|---|
| A tool is missing, or capability status is not `enabled` | `list_capabilities()` is authoritative: `unavailable` names the missing dependency; `disabled` means not enabled in config. Set up/enable and restart the device server (capability tools are registered at startup, not dynamically). Don't invent tool names. |
| `device_leased` | Another holder owns the lease, or your call omitted/wronged `lease_token`. Use your token if you are the holder; otherwise wait/release/switch device — not a tool bug. |
| `human_dom_locate` returns 0 / `suggest: "vision_locate"` | Switch lanes: `scroll_into_view` / `read` / `hover` → `vision_locate` → screenshot. See `using-human-dom`. |
| `no_tab_for_profile` / `tab_busy` / `tab_ambiguous` | Follow `using-human-dom`: wait for page load or F5; retry 1–2s for `tab_busy`; give a more specific `tab=<url-substring>` or `human_dom_activate_tab` for ambiguity. |
| `ext_outdated` / `ext_ok=false` | Extension copy is older than the server: re-bake + reload + F5 in the order documented in `using-human-dom`; not a bridge outage. |
| MCP session invalid / 404 after server restart | Reconnect the client; the MCP session is gone and an in-memory lease was cleared too. Re-acquire if the device is shared. |
| UI tree timeout / black screenshot | Permissions or locked screen (see platform skill / `docs/install-for-agents.md` S5); use screenshot/vision fallback or hand the permission step to a human. |

## 6. Which skill to load next

| Skill | Load when |
|---|---|
| `using-win` / `using-mac` / `using-android` / `using-ios` | Always for the connected device's platform: coordinate space, tool surface, shell/wait/lease specifics, platform failure table. |
| `using-human-browser` | Real Chrome/identity operation, dedicated profile persistence, resume, zero-trace rules, foreground discipline. |
| `using-human-dom` | Enabling the DOM extension (host marker + profile copy), locate/fill/read/tabs/image behavior, extension version/reload and failure tables. |
| `using-vision` | Accessibility/DOM cannot reach the element (canvas, custom widgets, dynamic overlays): OCR localization. |
| `using-fleet-browser` | `agent_browser` Playwright work (only if installed/enabled): profile+lease model and snapshot+ref workflow. |

**Loading discipline:** this router + the platform skill + the capability skill you are about to use is cheap preparation compared to one wrong-foreground click or a logged-out real account. When `list_capabilities()` names a `skill` for a capability, load that skill before calling its tools.

## Red flags

- “I'll take a screenshot and estimate the coordinates” → try accessibility → `human_dom` → OCR first; screenshot is the last resort, and never use thumbnail pixels as screen coordinates.
- “I'll use `agent_browser` because it's easier” on a real account → it has a different isolated profile and automation traces; use `human_browser` + `human_dom` from the start.
- “`human_dom` is unavailable, I'll skip DOM precision” → check the two layers in `using-human-dom`; a one-time host marker/restart or per-profile load unlocks it.
- “`human_dom_locate` returned nothing, I'll call it again” → change the tool (`scroll_into_view` / `read` / `hover`) or lane (`vision_locate`).
- “I'll tap now” without checking the foreground → OS input goes to whichever app is in front; confirm `current_app()` / `human_dom_focused()` first.
- “I'll `sleep` 2 seconds” → use `wait_for` on the device and branch on the answer.
- “`installed=true, connected=false`, I'll reinstall the extension” → it is installed; open/navigate/refresh the page, or check `tabs_connected`.
- “We share one MCP session, so we must be the same agent / the lease will protect us” → the lease is bound to the `lease_token`, not the MCP session; without the token you are denied even on the same session, and sharing the session is not permission.
- “`debug_port=True` is fine for real-account work” → a bound debug port sets `navigator.webdriver`; use it only for one-time setup, then operate with `debug_port=False`.
