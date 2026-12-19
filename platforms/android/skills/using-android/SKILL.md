---
name: using-android
description: Use when invoking android-device MCP tools to drive a real Android device or emulator over ADB (agent-fleet project) -- screen capture, tap/swipe/keyboard, app install/launch/kill, on-device shell, host<->device file transfer, multi-agent coordination.
---

# Using android-device

Drive one or more Android devices via the `android-device` MCP server (FastMCP, streamable-http on Tailscale, port 8768). The server runs on a **PC host** (Windows or macOS), and reaches the phone(s) via **ADB** (USB or Wireless). 32 tools across 11 categories (+ HTTP `POST /upload`).

## Mental model

```
[You / Agent]  -- streamable-http -->  [PC Host running android-device MCP]  -- ADB --> [Android Phone]
```

You drive the SERVER. The server drives ADB. ADB drives the PHONE. You don't touch the phone directly.

## Critical patterns

### Coordinates are device-screen pixels (no Retina-style scaling)

`get_screen_size` returns the phone's wm size (e.g. `{width: 1080, height: 2340}`). `take_screenshot` returns a PNG sized identically. `tap(x, y)` uses the same coordinate space. **No scaling math needed** — phones don't have macOS-style logical/physical pixel split.

```
get_screen_size                  # {"width": 1080, "height": 2340}
take_screenshot                   # PNG also at 1080x2340
tap(x=540, y=1170)                # center of screen
```

### tap, NOT click

Phones use touchscreens. The tool is `tap`, not `click`. Calling `click` will fail (it's a Windows / macOS thing).

### Keyboard: input text vs press_key

| What | Tool | Note |
|---|---|---|
| Type into a focused input | `type_text("hello world")` | Spaces auto-escaped to `%s`. Newlines / Chinese / emoji NOT supported by `adb input text`. For SMS specifically, use the intent-extra workaround in Recipes; for in-app search / share, look for an intent the target app accepts with a string extra. |
| System buttons | `press_key("back")`, `press_key("home")`, `press_key("recent")` | Aliases for KEYCODE_BACK / HOME / APP_SWITCH |
| Volume / power | `press_key("volume_up")`, `press_key("power")`, `press_key("wake")` | Useful for wakelock testing |

### App lifecycle

```
list_packages(filter_substring="weibo", only_user=True)   # find installed user apps
launch_app(target="com.sina.weibo")                        # launcher intent (default)
launch_app(target="com.example", activity=".MainActivity") # explicit activity
current_app()                                              # what's in front
terminate_app(target="com.sina.weibo")                     # force-stop
install_app(path="C:\\\\path\\\\to\\\\foo.apk", replace=True)
uninstall_app(target="com.example.foo")
```

`launch_app` without `activity` uses `monkey -p <pkg> -c android.intent.category.LAUNCHER 1` -- the same intent the launcher sends. With `activity` it uses `am start -n pkg/activity` for explicit deep links.

### On-device shell vs host shell

| Need | Tool | Runs on |
|---|---|---|
| `getprop`, `dumpsys`, `pm`, `am`, `settings`, `cmd` on the phone | `run_shell("getprop ro.build.version.release")` | Phone |
| `dir`, `Get-Process`, `python` on the host PC | NOT EXPOSED in this server -- use win-device's `run_shell` if the Android host is Windows; mac-device's `run_shell` if macOS | Host |

Mixing these is the #1 mistake. `run_shell` always means "on the phone".

### Multi-agent coordination (enforced, lease-token-bound)

The lease is **enforced and bound to the `lease_token` returned by `acquire`** (not to the MCP session): while a holder exists, device calls without the matching token are refused with `{ok: false, reason: "device_leased", current_holder, lease_token_required: true, auto_release_in_seconds}` — even when multiple agents share one MCP connection. `acquire` / `release` / `get_status` / discovery stay callable by anyone; every device call with the token auto-renews the lease (10 idle minutes release it).

```
get_status                                                              # see who has it
acquire(holder_name="agent-A")                                          # claim -> returns lease_token
... do work; pass lease_token=<token> on EVERY device tool call ...
release(holder_name="agent-A", lease_token=<token>)                     # explicit release
```

10 minutes of idle auto-releases. The token survives MCP reconnects and is not tied to `holder_name`; a missing/wrong token is always refused.

### File transfer between host and phone

`push_file` / `pull_file` move files between the **host's local disk** and the device — only useful when the bytes already live on the host:
```
push_file(host_path="C:\\\\reports\\\\test.txt", device_path="/sdcard/test.txt")
pull_file(device_path="/sdcard/screenshots/foo.png", host_path="/tmp/foo.png")
```
Both sides need absolute paths.

### Uploading agent-held files to the phone (你自己持有的字节 → 手机)

The agent's own files/bytes do NOT live on the host, so `push_file` can't see them. Use one of:

- **首选：HTTP `POST /upload`**（同 server，8768 端口）。直接 POST 文件字节，host 落盘后 adb push（+可选 install/媒体扫描）。绕过 base64 上下文膨胀、分片、MCP 25s 死线，**任意大小**。先 `get_upload_endpoint()` 拿用法，再：
  ```
  curl -X POST --data-binary @bg.png \
    'http://<android-host>:8768/upload?device_path=/sdcard/Pictures/bg.png&make_visible=true'
  → {"ok":true,"size":...,"scan_triggered":true,"visible_in_gallery":true}
  ```
  query：`device_path | filename`（二选一）、`install`（APK 装机）、`make_visible`（图片进相册）、`device`。
- **`upload_media(content_base64=…)`**：极小内联数据（≤6MB，且会占 agent 上下文）。图片自动触发相册扫描；返回 `scan_triggered` + `visible_in_gallery`（异步扫描，best-effort 确认，false 不代表失败）。
- **`stage_upload`(分片) + `deliver_staged`(后台 push/install) + `job_status`(轮询)**：MCP-only 环境下传大文件/APK（无法直接 HTTP 时）。

> 进相册/选图器（如小红书换背景）：`make_visible=true` 会 `am broadcast MEDIA_SCANNER_SCAN_FILE`，Android10+ 实测 ~数秒异步索引；用 `/sdcard/Pictures/` 路径。`adb shell` 查 MediaStore 时 `_data` 用规范路径 `/storage/emulated/0/...`（非 `/sdcard/...`）。

## Recipes (battle-tested on real deploys)

### Recipe: when 2+ blind taps miss, dump UI -- don't keep guessing

**The single biggest time-saver.** Visual coordinate estimation from a screenshot is ±50px at best (especially when the screenshot is rendered at thumbnail size). Modern apps' touch targets are often smaller. If your first 1-2 taps don't produce a state change, **stop tapping and dump the UI hierarchy** to get exact bounds:

```
run_shell("uiautomator dump /sdcard/ui.xml")
run_shell("cat /sdcard/ui.xml | tr '>' '\n' | grep -E 'TARGET_TEXT|TARGET_RESOURCE_ID' | head -5")
```

The XML gives `bounds="[L,T][R,B]"` for every clickable element. Compute center `((L+R)/2, (T+B)/2)`. Real example from a Kuaishou login flow:

- I tapped a checkbox at (135, 2090) — missed (was unchecked still)
- Dumped UI: `protocol_checkbox bounds=[120,2105][168,2153]` → real center (144, 2129)
- Re-tapped at (144, 2129) → checkbox became ✓

The native UI tools `dump_ui`, `find_elements`, and `tap_element` are available — use them directly instead of the manual shell workaround when you need exact element bounds.

### Recipe: read SMS verification code via dual channels

The SMS provider on EMUI / MIUI is permission-gated for `adb shell` — but the notification provider often isn't. Try BOTH; at least one usually works:

```
# Channel 1: notification dump (fast; works even when SMS provider is locked)
run_shell("dumpsys notification --noredact | grep -A 1 -E 'mms|sms|验证码|verification' | head -20")

# Channel 2: SMS provider (works on most ROMs once an SMS has actually arrived)
run_shell("content query --uri content://sms/inbox --projection address:body --sort 'date DESC' | head -3")
```

Wait ~5-10s after triggering the SMS before querying. Provider returns "No result found" if there is no message yet — not the same as denial.

### Recipe: send SMS (Unicode-clean) via SENDTO intent

`adb input text` is ASCII-only on most ROMs (Chinese / emoji silently dropped). For SMS specifically, **route around the IME entirely** by passing the body as an Intent extra — bytes go directly from adb to the SMS app via Binder IPC, no keyboard involved:

```
run_shell("am start -a android.intent.action.SENDTO -d 'smsto:13800138000' --es sms_body '你好，这是中文短信'")
```

The default SMS app opens with recipient + body pre-filled. Then tap the send button (use the UI-dump recipe to find exact bounds — on EMUI 14 / Android 10 it's `button_singlesim_model_parent` at [924,2196][1044,2236] → center (984, 2216)):

```
tap(x=984, y=2216)
```

Verify via the sent provider:

```
run_shell("content query --uri content://sms/sent --projection address:body:date --sort 'date DESC' | head -3")
```

If a fresh SENDTO arrives while the SMS app is already open on another conversation, you may see `Activity not started, intent has been delivered to currently running top-most instance` — informational, not an error; the composer's recipient + body do swap to the new intent.

**General principle**: Intent extras are a Unicode-safe data channel into Android apps. When you need non-ASCII text in an app's input field and the IME is in the way, look for an intent the app responds to with the right extra (`sms_body`, `android.intent.extra.TEXT` for share intents, `query` for search intents, etc.).

### Recipe: hardware health snapshot

One run_shell call per subsystem. Use to verify a freshly-deployed test box, or as a sanity check before / after a long test run:

```
run_shell("dumpsys battery | head -16")                                       # level/voltage/temp/health
run_shell("wm size; wm density; dumpsys display | grep mScreenBrightness")   # screen
run_shell("cat /proc/meminfo | head -4")                                      # RAM
run_shell("nproc; cat /sys/devices/system/cpu/cpu0/cpufreq/scaling_cur_freq") # CPU cores+freq
run_shell("df -h /data /sdcard 2>&1 | head -5")                               # storage
run_shell("dumpsys wifi | grep -E 'mWifiInfo|RSSI|LinkSpeed' | head -5")      # WiFi
run_shell("dumpsys telephony.registry | grep mServiceState= | head -1")       # cellular
run_shell("getprop gsm.sim.state; getprop gsm.operator.alpha")                # SIM
run_shell("dumpsys sensorservice | grep -oE 'android\\.sensor\\.[a-z_]+' | sort -u")  # sensor list
```

### Recipe: active hardware drive (vibrate as proof-of-execution)

When you need a physically-perceptible signal that the agent is actually driving the device (e.g. demo, post-deploy verify, "ping" between agent and device admin):

```
run_shell("cmd vibrator vibrate 800 atb-test")    # 800ms; the second arg is the reason logged
```

Returncode 0 + empty stdout = vibration triggered. The reason string shows up in `dumpsys vibrator` history.

For sensor liveness without raw values (EMUI redacts the values but keeps timestamps):

```
run_shell("dumpsys sensorservice | grep -A 6 'Recent Sensor events' | head -30")
```

Recent event timestamps prove the sensor is actively sampling; useful for sanity-checking that step counter / accelerometer hardware is alive even when content is `[value masked]`.

## 多设备模式

v0.7.0-alpha 起，单 MCP 入口可同时挂多台手机。默认行为：

- 只连一台手机时，所有工具**自动路由**，无需传 `device`。
- 连了多台手机时，LLM 应当：

  1. 先调 `list_devices()` 查看连接清单（返回 `alias` / `serial` / `brand` / `model` / `in_use`）。
  2. 调工具时传 `device="<别名或serial>"`，例如 `take_screenshot(device="pixel-8")`；
     或先调 `set_default_device(device="pixel-8")` 设置会话级默认，后续省略 `device`。
  3. 并行操作多机时，先 `acquire(device="...", holder_name="agent-A")` 拿排他锁并拿到 `lease_token`，
     之后每次设备调用传 `lease_token=<token>`，操作完调 `release(device="...", holder_name="agent-A", lease_token=<token>)`。

别名在 `~/.agent-fleet/android-aliases.json` 中定义，由安装向导自动推断
（格式：`{brand}-{slug(model)}`，重名按 serial 字典序加 `-1/-2`，fallback 为 `phone-N`）。

MCP 握手时 `instructions=` 中已列出当前所有连接设备的摘要；资源
`androidfleet://devices` 可随时获取实时 JSON 快照。

## Common failures and recovery

| Symptom | Cause / fix |
|---|---|
| `no authorized Android device found` | Phone unplugged / USB cable bad / USB debugging not authorized. Plug in, watch the phone for "Allow USB debugging?" prompt, click "Always allow from this computer". |
| `multiple devices attached` (MultipleDevicesError) | Multiple phones connected but no `device` param supplied. Pass `device="<alias or serial>"` or call `set_default_device()` first. |
| `take_screenshot` returns garbage / fallback path used | Some Huawei / OEM ROMs corrupt `exec-out screencap`. Fallback to `screencap -p /sdcard/...` + `adb pull` is automatic. If that also fails, ROM is locked down -- need to grant Developer Options > "Disable permission monitoring". |
| Phone locked (lock screen) | `press_key("wake")` then swipe up via `swipe(540, 1800, 540, 600, 300)` (calibrate to your screen). For PIN-locked phones, type the PIN via `type_text("1234")` after swipe-up. |
| `type_text` Chinese / emoji silently dropped | `adb input text` ASCII-only on most ROMs. v0.4 doesn't ship a Unicode workaround; for now copy text via `push_file` to clipboard or use a third-party IME. |
| `type_text` into a verify-code field gets eaten; permission dialog from IME pops up | OEM-bundled IMEs (Baidu / Sogou on Huawei / Xiaomi) intercept SMS-code fields to ask for SMS read permission. The dialog steals focus before your text reaches the field. Fix: tap "禁止" (~305, 2192 -- size depends on dialog) on the IME permission dialog, dismiss any follow-up "去设置" prompt with "取消", THEN re-issue `type_text`. We already have the code via the SMS recipe above; the IME doesn't need its own SMS access. |
| `MCP error -32602` on every tool | **Should not happen on v0.4.x post-patch** -- the SSE→streamable-http migration eliminated this. If you still see it, your client config is on `"type": "sse"` / `/sse` URL. Re-run `python3 scripts/install-agent-side.py --platform android-device --hostname <HOST>` to rewrite to `"type": "http"` / `/mcp`, then `/exit` + reopen. |
| Service not on 8768 (host = Windows) | `Stop-ScheduledTask MCP-AndroidDevice; Start-ScheduledTask MCP-AndroidDevice` |
| Service not on 8768 (host = macOS) | `launchctl kickstart -k gui/$(id -u)/cc.metahub.android-device` |

## Reference

- Setup: `docs/platforms/android.md` in agent-fleet repo
- Source code: `platforms/android/server/android_device_mcp.py`
- Service log (Win): `<repo>/platforms/android/logs/android-device.log`
- Service log (Mac): same path
- Tool surface: 32 tools across 11 categories (state 3 / session-default 2 / device-info 1 / screen 2 / touch 3 / keyboard 2 / app 6 / shell 1 / file-transfer 2 / agent-upload 5 / ui-introspection 3 / batch+wait 2) + HTTP `POST /upload` route

## Red flags

- "I'll use click" -> wrong, phones use `tap`
- "I'll just bump the timeout for this APK install" -> `install_app` already has 120s; a slow ADB connection means USB or driver issue, not timeout
- "I'll skip acquire/release for one tap" -> fine for one-off; required for multi-step automated tests where another agent might intervene
- "I'll send Chinese text via type_text" -> silently dropped on most ROMs, plan around it (clipboard paste / IME / hardcoded test data)
- "MCP errors are intermittent" -> on streamable-http transport this is rare; if it persists, your client config is still on legacy SSE -- re-run install-agent-side.py + restart Claude Code
- "I'll keep tapping at slightly different coords until something happens" -> after 2 misses, dump UI; visual estimation rarely beats ±50px and modern targets are smaller
- "I'll just type the verify code, the IME won't care" -> on Huawei/Xiaomi the OEM IME WILL pop a permission dialog and eat your input; expect it
