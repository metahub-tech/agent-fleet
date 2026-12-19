---
name: using-win
description: Use when invoking win-device MCP tools to drive a Windows test machine (agent-fleet project) -- screenshot-and-click UI testing, long-running shell commands, file or process operations, or coordinating exclusive device use across multiple agents.
---

# Using win-device

Drive a remote Windows test machine via the `win-device` MCP server (FastMCP, streamable-http on Tailscale). Multi-client native; advisory single-holder coordination; 42 tools spanning state / screen / window / mouse / keyboard / process / file / search / shell.

## Critical patterns

### Screenshot click coordinates are SCREEN pixels, NOT image-display pixels

`take_screenshot` returns a PNG of the **actual screen** (e.g. 1920x1080). The viewer rendering it (Read tool, image preview, etc.) MAY downscale to a smaller display size like 960x540. **Always pass click coordinates in actual screen pixels.**

```
get_screen_size                       # returns {"width": 1920, "height": 1080}
take_screenshot                        # PNG of full screen; rendered display may be smaller
tap(x=1096, y=600)                     # x,y MUST be in 1920x1080 space
```

If taps miss: the displayed image is a thumbnail, not the source of truth. Call `get_screen_size` first; reason about coordinates in that coordinate system.

### UI introspection and app lifecycle

```
dump_ui()                              # UI-Automation tree of the foreground window
find_elements(query="Save")            # locate elements by UIA attributes -> ranked candidates + center coords
tap_element(query="Save")              # find + click an element's live center
inspect_window(...)                    # richer per-window introspection (platform extension)
terminate_app(target="notepad.exe")    # terminate by process name / path substring
kill_process(pid=...)                  # kill by PID (platform extension)
```

`dump_ui`, `find_elements` / `tap_element`, and `terminate_app` are the canonical cross-platform tools. `inspect_window` (richer window introspection) and `kill_process` (PID-based kill) remain as Windows-specific extensions for finer control.

### Element-first, screenshot as fallback

Prefer **`find_elements` / `tap_element(query)`** over hardcoded `tap(x, y)`. Element location queries the live UIA tree by accessibility attributes (name / automation-id / control-type), so it survives layout / scroll / resolution drift that breaks fixed coordinates.

Decision tree:

```
tap_element(query="Submit")                 # default: locate by semantics, click center
  ├─ ok            -> done
  ├─ "not_found"   -> dump_ui() to see the REAL attribute strings -> refine query & retry
  │                   -> still nothing? take_screenshot() + tap(x, y) as last resort
  └─ "ambiguous"   -> inspect candidates[] -> use a more specific query, or pass nth=
```

- Narrow + speed up with `control_type` (e.g. `'Button'`, `'Edit'`, `'MenuItem'`, `'CheckBox'`); scope with `window_title`.
- After `find_elements`, click a specific candidate with `tap_element(query=..., nth=N)`.

**Known limits:**
- **Browser web content is NOT in the UIA tree** — page elements (links, buttons inside a web page) won't be found. For web, use `take_screenshot` + `tap(x, y)`, or a dedicated browser tool.
- **Multi-monitor:** element coords on secondary displays can be off; if a tap misses, fall back to `take_screenshot` + manual `tap(x, y)`.
- **`reason: "uia_timeout"`** — the window's accessibility provider is busy or hung (common for Electron/Chromium apps and consoles). The call returns within the UIA budget instead of hanging, so retry once after the app settles, narrow with `window_title` / `control_type`, or drop to `take_screenshot` + `tap`. Do NOT raise `FLEET_UIA_TIMEOUT` just to "make it work".
- **Electron / Chinese text ("一字一节点")** — some Electron apps report one `Text` node *per CJK character*, so a query like `订阅` would never match a single node. `find_elements` / `tap_element` now merge adjacent single-character leaves into a text run automatically (result carries `merged: true`, `merged_from`, and `glyph_merge` metadata), and `tap_element` clicks the matched characters (`clicked_text_span`), not the middle of the whole run. If the merged name looks over-joined, add `window_title` / `control_type` to narrow, or use the span info to verify before acting.

### Wait on the device, not in your head (`wait_for`)

After an action that opens a window / dialog / panel, do **not** guess with `sleep` — call
`wait_for(kind, target, timeout_ms)` and branch on the answer:

| kind | target | when |
|---|---|---|
| `window` | title substring | waiting for a dialog/menu to appear (cheap: Win32 EnumWindows, no UIA) |
| `foreground` | title substring | confirming the app actually took focus |
| `text` | UIA element query | waiting for a control to render (walks the AX tree; keep the budget sane) |

`{ok:true, elapsed_ms, attempts}` = it appeared; `{ok:false, reason:"timeout"}` = it did **not**
appear within budget — that is a normal answer, so pick a fallback (screenshot / vision) instead of
retrying blindly. `wait_for` is also allowed inside `run_actions` steps.

### Batch several actions in one call (`run_actions`)

For a fixed sequence (e.g. clipboard write → `ctrl+v` → wait → click), send it as ONE
`run_actions(steps=[{tool, args, sleep_ms?}, …])` instead of one MCP call per step — fewer
round-trips and much less state drift between steps.

- **Allowlist only**: `tap`, `tap_element`, `type_text`, `paste_text`, `press_key`, `swipe`,
  `move_mouse`, `focus_window`, `launch_app`, `clipboard_set_html`, `file_put`,
  `get_screen_size`, `hover_preview`, `find_elements`, `wait_for`. Shell/process/terminate are not
  batchable — and neither is `file_get` (up to 4 MiB of base64 would swamp the batch response).
- **All-or-nothing validation**: a typo in step 6 rejects the whole batch before anything runs.
- `stop_on_error=True` (default) stops at the first failed/`ok:false` step and marks the rest
  `skipped`; a step that raises is reported as `status:"error"` without aborting the call.
- A `wait_for` **timeout** is `ok:false`, so inside a batch it short-circuits like any other
  failure; pass `stop_on_error=false` when you want later steps to run anyway.
- Max 25 steps; `sleep_ms` per step and `delay_ms` between steps (both capped at 5s).
- Screenshot/binary results come back summarised — do not expect image bytes in the batch result.

### Long-running tasks: `start_process`, NOT `run_shell`

`run_shell` caps at 60s default (max 600s). For anything that may exceed -- installs, builds, slow networks, downloads:

```
{pid} = start_process(command="...", shell="powershell")
read_process_output(pid=..., offset=-200, length=200)   # tail; poll periodically
# read_process_output's "done" field flips True when process exits, with exit_code
force_terminate(pid)                                     # if abandoned
list_sessions()                                          # see all started_process slots
```

`run_shell` is fine for one-shot < 60s commands like `Get-Date`, port checks, simple file moves.

### File operation decision tree

| Need | Tool | Note |
|---|---|---|
| Read text file content | `read_file(path, offset, length)` | `offset=-N` returns tail N lines |
| Find string across many files | `start_search(path, pattern)` then `get_more_search_results(search_id)` | regex; returns matches as `{file, line, text}` |
| Tree of directory | `list_directory(path, depth)` | depth=1 for immediate children |
| Find-and-replace inside file | `edit_block(path, old, new, replace_all)` | fails if `old` not unique unless `replace_all=True` |
| Write or append text | `write_file(path, content, mode)` | `mode="append"` for log-like usage |
| Paste **rich HTML** into an editor (headings, spacing, styles) | `clipboard_set_html(content)` then `press_key("ctrl+v")` | writes only the `HTML Format` entry; default read-back must pass or it returns `ok=false` (do not paste a failed write); clipboard is global — do not run it concurrently with `paste_text` |
| Push/pull **binary** bytes (image, HTML, zip) | `file_put(path, content_b64)` / `file_get(path)` | base64 in/out; **4 MiB** raw limit, over = `file_too_large` (never truncated); returns `sha256` so you can reconcile instead of re-downloading; refuses symlink/junction parents (`symlink_not_allowed`) unless `follow_symlinks=True` |

Don't use `start_search` to look up content of a single known file -- use `read_file` directly.

### Multi-agent coordination (enforced, lease-token-bound)

The lease is **enforced and bound to the `lease_token` returned by `acquire`** (not to the MCP session): once a holder exists, device calls without the matching token are refused with `{ok: false, reason: "device_leased", current_holder, lease_token_required: true, auto_release_in_seconds}` — this holds even when multiple agents share one MCP connection (e.g. DSH multiplexes agents onto one session). `acquire` / `release` / `get_status` / discovery tools stay callable by anyone. In shared setups, follow this etiquette:

```
get_status                                                       # see who has it
acquire(holder_name="agent-A")                                   # claim -> returns lease_token
... do work; pass lease_token=<token> on EVERY device tool call ...
release(holder_name="agent-A", lease_token=<token>)              # explicit release
```

Holder auto-clears after **10 minutes** of no device activity; every allowed device call (including browser / vision / human_dom) renews it. The token is your identity, so it survives MCP reconnects — keep using it; to re-acquire yourself call `acquire(holder_name="agent-A", lease_token=<token>)`. Knowing `holder_name` or sharing the MCP session is never accepted as proof; a missing/wrong token is refused. When nobody holds the device you can call tools without acquiring; acquire before a multi-step session so others back off.

## Common failures and recovery

| Symptom | Cause / fix |
|---|---|
| `MCP error -32602: Invalid request parameters` on every tool | **Should not happen on v0.2.x post-patch** -- the SSE→streamable-http migration eliminated this. If you still see it, your client config is on `"type": "sse"` / `/sse` URL. Re-run `python3 scripts/install-agent-side.py --platform win-device --hostname <HOST>` to rewrite to `"type": "http"` / `/mcp`, then `/exit` + reopen. |
| `edit_block` returns `old_string not unique` | Pass `replace_all=True`, or extend `old_string` with surrounding context to make it unique |
| Click landed wrong place | Coordinate system confusion -- call `get_screen_size`; treat displayed image as thumbnail; don't compute coords from rendered dimensions |
| Service not listening on 8766 | Restart task: `run_shell` calling `Stop-ScheduledTask MCP-WinDevice; Start-ScheduledTask MCP-WinDevice` |
| `mcp__win-device__*` not in available tools | Schema not loaded -- ToolSearch with `select:mcp__win-device__<name>` first |

## Reference

- End-to-end social publishing recipe (open → fill → paste HTML → upload → verify): `docs/social-publishing-playbook.md`

- Setup: `docs/platforms/windows.md` in agent-fleet repo
- Diagnostic: run `platforms/windows/scripts/diagnose.ps1` on the Windows host
- Tool surface: 42 tools in 9 categories
- Source code: `platforms/windows/server/win_device_mcp.py`

## Red flags

- "I'll just use the displayed image's pixel position" → wrong, use `get_screen_size`
- "I'll bump `run_shell` timeout to 600 for this big install" → fragile, use `start_process` + poll
- "I'll skip acquire/release, this is just one tool call" → fine for single calls; required for multi-step flows
- "MCP errors are intermittent, I'll retry" → on streamable-http transport this is rare; if persists, client config is still on legacy SSE -- re-run install-agent-side.py + restart
