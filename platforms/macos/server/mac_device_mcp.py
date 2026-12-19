"""macOS MCP Server (mac-device).

Single FastMCP server exposing macOS control: GUI (screenshot / mouse /
keyboard) + shell (zsh / processes / AppleScript) + filesystem (read /
write / list / search) for agent-driven testing and remote operation.

Mirrors the architecture of the Windows win-device server. Same tool
contract for cross-platform Universal Tool Set compliance, with macOS-
specific extensions (run_applescript).

Transport: streamable-http on 0.0.0.0:8767/mcp. macOS Application Firewall (or pf, if
enabled) + Tailscale ACL gate who can reach it.

In-use state model: advisory single-holder. acquire / release
let agents coordinate explicitly; get_status reports current state.
Idle timeout (10 min) auto-clears stale holders.

GUI permissions (one-time manual grant in System Settings):
  - Privacy & Security > Accessibility       -> Python.framework's Python.app
  - Privacy & Security > Screen Recording    -> Python.framework's Python.app
  - Privacy & Security > Automation          -> python3 controlling
                                                System Events / Finder
  Use the .app bundle inside the brew Python framework (NOT the venv's
  bin/python3 symlink -- macOS rejects symlinks and CLI binaries in
  these panes). setup-macos.sh prints the exact path on the host.
  Without these, click / type / take_screenshot / list_windows fail
  silently or with PermissionError.
"""

from __future__ import annotations

import functools
import io
import os
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import Annotated, Optional

import psutil
import pyautogui
import pyperclip
from PIL import ImageGrab
from pydantic import Field

from fastmcp import Context, FastMCP
from fastmcp.utilities.types import Image

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / "common"))
import _batch, _fsops, _proc, _search, _wait
from _marker import draw_crosshair  # R5 hover_preview: PNG 上画确定性十字@tap点
from _uia_bounds import UiaTimeout, run_with_timeout  # 与 Windows 同一套遍历预算原语
import _server_runtime
from _capture_geom import resize_to_tap_space  # 截图→tap 空间归一(单一实现, spec §4.2)
from mac_dpi import read_scale_factor          # 主屏 backingScaleFactor(仅自检/上报)
from _device_state import DeviceStateRegistry
from _lease_gate import LeaseGate, ctx_session_id
from _tool_audit import ToolAuditLog
from _manifest import load_manifest
from capabilities import (
    AgentBrowserCapability,
    CapabilityRegistry,
    CoreCapability,
    DevtoolsCapability,
    HumanBrowserCapability,
    HumanDomCapability,
    VisionCapability,
    current_host_os,
    resolve_enabled_capabilities,
)
from capabilities.human_dom._bridge import DomBridge, run_bridge_loopback
from capabilities.human_dom._portfile import resolve_bridge_port
from _server_runtime import parse_server_args

# Disable pyautogui's "mouse-to-corner = abort" failsafe (remote agents trip it accidentally).
pyautogui.FAILSAFE = False
pyautogui.PAUSE = 0.05


mcp = FastMCP(
    "mac-device",
    instructions=(
        "agent-fleet device server. Before the first device operation, call "
        "list_capabilities() for the live capability list, then load the "
        "`using-agent-fleet` skill (entry router) and the platform/capability skills "
        "it names (using-mac, using-human-browser, using-human-dom, using-vision, "
        "using-fleet-browser). If the skill is missing, install it with "
        "`python3 scripts/install_skills.py --platform mac-device` from the "
        "agent-fleet repo and restart the session (docs/install-for-agents.md S3). "
        "Key rules: real accounts use human_browser + human_dom (never "
        "agent_browser); prefer accessibility/DOM before OCR before screenshots; "
        "confirm the foreground window and the device lease before acting."
    ),
)

_state_registry = DeviceStateRegistry()  # name matches android/ios servers
_SERIAL = "host"
_SHELL = _proc.ShellSpec(
    shells={
        "zsh": ["/bin/zsh", "-c"],
        "bash": ["/bin/bash", "-c"],
        "sh": ["/bin/sh", "-c"],
    },
    default_shell="zsh",
    shlex_posix=True,
)


# ============================================================
#                     IN-USE STATE TRACKING
# ============================================================

def with_touch(fn):
    """Decorator: every non-state tool calls _state_registry.touch() before its body so the
    holder's idle timer resets on real usage."""

    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        _state_registry.touch(_SERIAL)
        return fn(*args, **kwargs)

    return wrapper


@mcp.tool
def acquire(
    holder_name: Annotated[
        str,
        Field(description="Human-readable identifier (e.g. 'agent-A', 'qjl-laptop')"),
    ] = "anonymous",
    ttl_s: Annotated[
        int,
        Field(description="Optional short lease: expire this many seconds after acquire, "
                          "regardless of activity (0 = idle-only). Use 60-120 for a "
                          "multi-step sequence you do not want to be interrupted."),
    ] = 0,
    lease_token: Annotated[
        str,
        Field(description="Only needed to re-acquire a lease you already hold: pass the "
                          "lease_token returned by the original acquire(). Never another "
                          "agent's token; knowing holder_name is not enough."),
    ] = "",
    ctx: Context = None,
) -> dict:
    """Claim exclusive use of this Mac test machine.

    Enforced by a **lease token**: this call returns ``lease_token`` and every
    subsequent device-touching tool call must pass ``lease_token=<token>`` while
    the lease is held (including browser / vision / human_dom / release). The
    token — not the MCP session — is the caller identity, so agents sharing one
    MCP connection are still isolated. A missing/wrong token is refused with
    ``device_leased``; your token stays valid across MCP reconnects. Keep the
    token private and release with ``release(holder_name=..., lease_token=...)``.
    """
    return _state_registry.acquire(
        _SERIAL, holder_name, ctx_session_id(ctx), ttl_s=int(ttl_s), lease_token=lease_token
    )


@mcp.tool
def release(
    holder_name: Annotated[
        str,
        Field(description="Must match the holder_name used in acquire"),
    ] = "anonymous",
    lease_token: Annotated[
        str,
        Field(description="The lease_token returned by acquire()"),
    ] = "",
    ctx: Context = None,
) -> dict:
    """Release the exclusive-use claim. Requires the lease_token returned by acquire()."""
    return _state_registry.release(
        _SERIAL, holder_name, ctx_session_id(ctx), lease_token=lease_token
    )


@mcp.tool
def get_status() -> dict:
    """Show whether the Mac test machine is currently claimed and by whom."""
    return _state_registry.status(_SERIAL)


# ============================================================
#                      GUI / SCREEN
# ============================================================
# Note: Requires Screen Recording permission for the venv's python3
# (System Settings > Privacy & Security > Screen Recording).

@mcp.tool
@with_touch
def get_screen_size() -> dict:
    """Return the primary screen resolution (logical/tap pixels).
    `scale_factor` = 主屏 backingScaleFactor(Retina 2.0), 仅供自检/上报, 不进坐标运算。"""
    w, h = pyautogui.size()
    return {"width": w, "height": h, "scale_factor": read_scale_factor()}


def _frame_is_black(img) -> bool:
    """A display-asleep grab is all-black; sample a 7x7 grid and report black if
    even the brightest sampled point has R+G+B <= 18 (~each channel <= 6)."""
    rgb = img.convert("RGB")
    w, h = rgb.size
    if w < 8 or h < 8:
        return False
    return max(
        sum(rgb.getpixel((w * i // 8, h * j // 8)))
        for i in range(1, 8)
        for j in range(1, 8)
    ) <= 18


# Holds the most recent caffeinate child so the next call can reap it
# (non-blocking) and avoid leaving a zombie on this long-lived server.
_caffeinate_proc: Optional[subprocess.Popen] = None


def _screensaver_running() -> bool:
    """A running ScreenSaverEngine means the panel shows wallpaper, not the
    real desktop. Checked before waking (cheap pgrep)."""
    try:
        return subprocess.run(
            ["pgrep", "-x", "ScreenSaverEngine"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        ).returncode == 0
    except Exception:
        return False


def _wake_display() -> None:
    """Exit the screensaver and declare user activity to wake the panel.
    Idle hosts (e.g. a mac mini with an HDMI dongle and no user) sleep the
    display after a while. Caller must wait for the wake + fade-in to finish
    before grabbing."""
    global _caffeinate_proc
    try:
        if _caffeinate_proc is not None:
            _caffeinate_proc.poll()  # reap the previous caffeinate if it exited
        subprocess.run(
            ["killall", "ScreenSaverEngine"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        # -u declares user activity (wakes the display); -t lets caffeinate
        # exit shortly after so the assertion doesn't linger. Fire-and-forget;
        # reaped on the next call (poll above) and by subprocess._cleanup.
        _caffeinate_proc = subprocess.Popen(
            ["caffeinate", "-u", "-t", "2"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
    except Exception:
        pass


def _capture_in_tap_space(region=None) -> bytes:
    """截屏 → PNG bytes, 【恒在 tap 坐标空间】(逻辑点)。mac: ImageGrab 出物理(Retina 2x),
    pyautogui 点击用逻辑点 → 抓完 resize 回逻辑; idle 黑屏/屏保先唤醒 re-grab。这是本端截图的
    唯一真理, take_screenshot 与 vision 注入都调它(spec §4.2)。黑屏唤醒逻辑也只此一份。
    region=(left,top,right,bottom) 恒在 tap(逻辑)空间; grab 内部才落到物理, 绝不拿物理 region crop。"""
    # Check state BEFORE waking: a slept panel reads all-black and a screensaver
    # shows as a process -- both detect cleanly here. Don't wake-then-test the
    # grab: the wake fade-in yields non-black, half-transparent frames that slip
    # past the black test, so we'd return a half-faded frame.
    img = ImageGrab.grab(bbox=region) if region else ImageGrab.grab()
    if _frame_is_black(img) or _screensaver_running():
        _wake_display()
        time.sleep(1.5)  # wait for the panel wake + fade-in animation to finish
        img = ImageGrab.grab(bbox=region) if region else ImageGrab.grab()
    target = pyautogui.size() if region is None else (region[2] - region[0], region[3] - region[1])
    img = resize_to_tap_space(img, target)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


@mcp.tool
@with_touch
def take_screenshot(
    region: Annotated[
        Optional[tuple[int, int, int, int]],
        Field(description="(left, top, right, bottom) in logical pixels; None = full screen"),
    ] = None,
) -> Image:
    """Capture the screen and return a PNG sized to LOGICAL (tap) pixels.

    On Retina, ImageGrab returns physical pixels while clicks use logical pixels;
    the shared `_capture_in_tap_space` primitive resizes to logical so screenshot
    coordinates pass directly to click(x, y). Idle black/screensaver → wake + re-grab."""
    return Image(data=_capture_in_tap_space(region), format="png")


# ============================================================
#                     MOUSE / KEYBOARD
# ============================================================
# Requires Accessibility permission for the venv's python3.

@mcp.tool
@with_touch
def tap(
    x: Annotated[int, Field(description="Screen x coordinate")],
    y: Annotated[int, Field(description="Screen y coordinate")],
    button: Annotated[str, Field(description="left / right / middle")] = "left",
    clicks: Annotated[int, Field(ge=1, le=3, description="1=single, 2=double, 3=triple click")] = 1,
) -> dict:
    """Click the mouse at screen coordinates."""
    pyautogui.click(x=x, y=y, clicks=clicks, button=button)
    return {"ok": True, "x": x, "y": y, "button": button, "clicks": clicks}


@mcp.tool
@with_touch
def move_mouse(
    x: Annotated[int, Field(description="Absolute screen x")],
    y: Annotated[int, Field(description="Absolute screen y")],
    duration: Annotated[float, Field(description="Seconds to take; 0 = instant")] = 0.0,
) -> dict:
    """Move the mouse to a coordinate."""
    pyautogui.moveTo(x, y, duration=duration)
    return {"ok": True, "x": x, "y": y}


@mcp.tool
@with_touch
def hover_preview(
    x: Annotated[int, Field(description="Screen x to move to (no click)")],
    y: Annotated[int, Field(description="Screen y to move to (no click)")],
):
    """Move the real mouse to (x, y) WITHOUT clicking (triggers hover state, e.g. button
    highlight — zero-delay capture reflects the immediate highlight, not dwell-delayed
    tooltips), screenshot, and draw a crosshair marker at (x, y). Use to verify a locate
    result before an irreversible / low-confidence tap: does the marked point land on the
    intended target? The marker is drawn deterministically at the tap point (screenshots
    do NOT capture the hardware cursor). Success -> PNG Image; failure -> {"ok": False, "error": ...}."""
    # 无返回类型注解(全仓唯一): 成功返 Image、失败返 dict(异构), 标注解会让 fastmcp outputSchema 与实际不符
    try:
        pyautogui.moveTo(x, y)
        png = _capture_in_tap_space()  # R1 合并 reconcile: 旧名 _capture_logical_png→单一原语(mac 内部 grab→resize 回逻辑; 绝不裸 grab)
        return Image(data=draw_crosshair(png, x, y), format="png")
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


@mcp.tool
@with_touch
def type_text(
    text: Annotated[str, Field(description="ASCII text")],
    interval: Annotated[float, Field(description="Per-char delay in seconds")] = 0.02,
) -> dict:
    """Type ASCII text at the focused control. Use paste_text for non-ASCII."""
    pyautogui.typewrite(text, interval=interval)
    return {"ok": True, "len": len(text)}


@mcp.tool
@with_touch
def paste_text(
    text: Annotated[str, Field(description="Any text including CJK / Unicode")],
) -> dict:
    """Type via clipboard + Cmd+V (Unicode-safe)."""
    pyperclip.copy(text)
    # macOS uses Cmd not Ctrl for paste
    pyautogui.hotkey("command", "v")
    return {"ok": True, "len": len(text)}


@mcp.tool
@with_touch
def press_key(
    keys: Annotated[
        str,
        Field(description="Single key or combo, e.g. 'enter' / 'cmd+s' / 'cmd+space' / 'cmd+tab'"),
    ],
) -> dict:
    """Press a key or key combination. macOS modifiers: cmd, option, shift, ctrl, fn."""
    parts = [k.strip() for k in keys.split("+")]
    # Normalize cmd -> command (pyautogui)
    parts = ["command" if p == "cmd" else "option" if p == "alt" else p for p in parts]
    if len(parts) == 1:
        pyautogui.press(parts[0])
    else:
        pyautogui.hotkey(*parts)
    return {"ok": True, "keys": keys}


# ============================================================
#                  PROCESS / APP MANAGEMENT
# ============================================================

@mcp.tool
@with_touch
def launch_app(
    target: Annotated[str, Field(description="App name (e.g. 'Safari', 'Terminal') or full path")],
    args: Annotated[Optional[list[str]], Field(description="Files / URLs to open with the app")] = None,
) -> dict:
    """Launch a macOS application by name (uses 'open -a').

    Examples:
      launch_app("Safari")
      launch_app("Safari", args=["https://example.com"])
      launch_app("Terminal")
    """
    cmd = ["open", "-a", target]
    if args:
        cmd.extend(args)
    p = subprocess.Popen(cmd)
    return {"pid": p.pid, "cmd": cmd}


@mcp.tool
@with_touch
def kill_process(pid: Annotated[int, Field(description="PID to terminate")]) -> dict:
    """Kill a process by PID."""
    p = psutil.Process(pid)
    name = p.name()
    p.kill()
    return {"ok": True, "pid": pid, "name": name}


@mcp.tool
@with_touch
def list_processes(
    name_filter: Annotated[
        Optional[str],
        Field(description="Substring filter on process name; None = all"),
    ] = None,
) -> list[dict]:
    """Summary of running processes (pid / name / user / mem%)."""
    out: list[dict] = []
    for p in psutil.process_iter(["pid", "name", "username", "memory_percent"]):
        try:
            info = p.info
            if name_filter is None or (info["name"] and name_filter.lower() in info["name"].lower()):
                out.append(info)
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    return out


# ============================================================
#                          SHELL
# ============================================================

# fastmcp/mcp 在 streamable-http transport 上有 task-cancel-vs-respond race
# (jlowin/fastmcp#823, #508): 任何 tool call 超过 ~30s 会导致整个 MCP session 崩，
# 后续所有请求报 "Session not found"。在 wrapper 层 clamp 到 25s 留 5s margin。
# 长任务请改用 start_process + read_process_output 轮询。
_FASTMCP_DEADLINE_SAFE_SECONDS = 25


def _run_with_clamp(cmd: list[str], requested_timeout: int) -> dict:
    """subprocess.run 包装：timeout clamp 到 fastmcp 安全死线，TimeoutExpired 优雅返回 partial output。"""
    effective = min(requested_timeout, _FASTMCP_DEADLINE_SAFE_SECONDS)
    try:
        r = subprocess.run(
            cmd, capture_output=True, text=True,
            timeout=effective, encoding="utf-8", errors="replace",
        )
        return {"returncode": r.returncode, "stdout": r.stdout, "stderr": r.stderr}
    except subprocess.TimeoutExpired as e:
        partial_out = e.stdout if isinstance(e.stdout, str) else (e.stdout.decode("utf-8", "replace") if e.stdout else "")
        partial_err = e.stderr if isinstance(e.stderr, str) else (e.stderr.decode("utf-8", "replace") if e.stderr else "")
        return {
            "returncode": -1, "stdout": partial_out, "stderr": partial_err,
            "timed_out": True, "timeout_seconds": effective,
            "hint": f"Command exceeded {effective}s safe cap. Use start_process + read_process_output for longer jobs.",
        }


@mcp.tool
@with_touch
def run_shell(
    script: Annotated[str, Field(description="zsh script content")],
    timeout: Annotated[int, Field(ge=1, le=25, description=f"Hard-capped to {_FASTMCP_DEADLINE_SAFE_SECONDS}s — fastmcp transport dies past ~30s. Use start_process for longer jobs.")] = 25,
) -> dict:
    """Execute a shell script (zsh); return stdout / stderr / exit code. Max 25s — see start_process for longer jobs."""
    return _run_with_clamp(["/bin/zsh", "-c", script], requested_timeout=timeout)


@mcp.tool
@with_touch
def run_applescript(
    script: Annotated[str, Field(description="AppleScript content")],
    timeout: Annotated[int, Field(ge=1, le=25, description=f"Hard-capped to {_FASTMCP_DEADLINE_SAFE_SECONDS}s — fastmcp transport dies past ~30s.")] = 25,
) -> dict:
    """Execute AppleScript via 'osascript'. Max 25s.

    Powerful for controlling other apps:
      tell application "Safari" to activate
      tell application "System Events" to keystroke "a" using {command down}

    Requires Automation permission (System Settings > Privacy & Security >
    Automation > python3 -> tick the controlled app).
    """
    return _run_with_clamp(["osascript", "-e", script], requested_timeout=timeout)


# ============================================================
#                LONG-RUNNING PROCESS SESSIONS
# ============================================================

@mcp.tool
@with_touch
def start_process(
    command: Annotated[str, Field(description="Command line to execute")],
    shell: Annotated[
        str,
        Field(description="zsh / bash / sh / direct (no shell, splits args by shlex)"),
    ] = "zsh",
) -> dict:
    """Start a long-running process. Returns pid; use read_process_output to read its output, force_terminate to kill."""
    return _proc.start_process(command, shell, shell_spec=_SHELL)


@mcp.tool
@with_touch
def read_process_output(
    pid: Annotated[int, Field(description="PID returned by start_process")],
    offset: Annotated[
        int,
        Field(description="Start line (0=from start, negative=tail N)"),
    ] = -200,
    length: Annotated[int, Field(description="Max lines to return", ge=1, le=5000)] = 200,
) -> dict:
    """Read accumulated stdout/stderr from a process started via start_process."""
    return _proc.read_process_output(pid, offset, length)


@mcp.tool
@with_touch
def interact_with_process(
    pid: Annotated[int, Field(description="PID returned by start_process")],
    input_text: Annotated[str, Field(description="Text to send to the process stdin (newline added automatically)")],
) -> dict:
    """Send a line of input to a running process's stdin."""
    return _proc.interact_with_process(pid, input_text)


@mcp.tool
@with_touch
def force_terminate(
    pid: Annotated[int, Field(description="PID returned by start_process")],
) -> dict:
    """Kill a process started by start_process and remove it from the session map."""
    return _proc.force_terminate(pid)


@mcp.tool
@with_touch
def list_sessions() -> list[dict]:
    """List all processes currently tracked in the session map."""
    return _proc.list_sessions()


# ============================================================
#                       FILE SYSTEM
# ============================================================

@mcp.tool
@with_touch
def read_file(
    path: Annotated[str, Field(description="Absolute path to the file")],
    offset: Annotated[
        int,
        Field(description="Start line (0=from start, negative=tail N)"),
    ] = 0,
    length: Annotated[int, Field(description="Max lines to return", ge=1, le=10000)] = 1000,
    encoding: Annotated[str, Field(description="Text encoding")] = "utf-8",
) -> dict:
    """Read a text file. Returns metadata + selected lines slice."""
    return _fsops.read_file(path, offset, length, encoding)


@mcp.tool
@with_touch
def write_file(
    path: Annotated[str, Field(description="Absolute path to the file")],
    content: Annotated[str, Field(description="Text content to write")],
    mode: Annotated[
        str,
        Field(description="rewrite (default) or append"),
    ] = "rewrite",
    encoding: Annotated[str, Field(description="Text encoding")] = "utf-8",
) -> dict:
    """Write or append text to a file. Creates parent directories if needed."""
    return _fsops.write_file(path, content, mode, encoding)


@mcp.tool
@with_touch
def edit_block(
    path: Annotated[str, Field(description="Absolute path to the file")],
    old_string: Annotated[str, Field(description="Exact text to find")],
    new_string: Annotated[str, Field(description="Text to replace it with")],
    replace_all: Annotated[bool, Field(description="Replace all occurrences (default: only first)")] = False,
    encoding: Annotated[str, Field(description="Text encoding")] = "utf-8",
) -> dict:
    """Find-and-replace inside a text file. Fails if old_string is not unique unless replace_all."""
    return _fsops.edit_block(path, old_string, new_string, replace_all, encoding)


@mcp.tool
@with_touch
def list_directory(
    path: Annotated[str, Field(description="Absolute directory path")],
    depth: Annotated[int, Field(description="Recursion depth (1 = direct children only)", ge=1, le=10)] = 1,
    include_hidden: Annotated[bool, Field(description="Include dotfiles")] = False,
) -> dict:
    """List entries in a directory."""
    return _fsops.list_directory(path, depth, include_hidden)


@mcp.tool
@with_touch
def create_directory(
    path: Annotated[str, Field(description="Absolute directory path")],
) -> dict:
    """Create a directory (mkdir -p semantics)."""
    return _fsops.create_directory(path)


@mcp.tool
@with_touch
def move_file(
    src: Annotated[str, Field(description="Absolute source path")],
    dst: Annotated[str, Field(description="Absolute destination path")],
) -> dict:
    """Move or rename a file or directory."""
    return _fsops.move_file(src, dst)


@mcp.tool
@with_touch
def get_file_info(
    path: Annotated[str, Field(description="Absolute path to file or directory")],
) -> dict:
    """Return stat-like metadata for a path."""
    return _fsops.get_file_info(path)


# ============================================================
#                  FILE-CONTENT SEARCH
# ============================================================

@mcp.tool
@with_touch
def start_search(
    path: Annotated[str, Field(description="Root directory to search")],
    pattern: Annotated[str, Field(description="Regex pattern (Python re syntax)")],
    file_glob: Annotated[str, Field(description="Filename glob, e.g. '*.py' or '*'")] = "*",
    case_sensitive: Annotated[bool, Field(description="Case-sensitive matching")] = False,
) -> dict:
    """Start a recursive file-content search. Returns search_id; poll with get_more_search_results."""
    return _search.start_search(path, pattern, file_glob, case_sensitive)


@mcp.tool
@with_touch
def get_more_search_results(
    search_id: Annotated[str, Field(description="Returned by start_search")],
    offset: Annotated[int, Field(description="Start match index (0-based)")] = 0,
    length: Annotated[int, Field(description="Max matches to return", ge=1, le=1000)] = 100,
) -> dict:
    """Fetch matches from a running or completed search."""
    return _search.get_more_search_results(search_id, offset, length)


@mcp.tool
@with_touch
def list_searches() -> list[dict]:
    """List all in-flight or recent searches."""
    return _search.list_searches()


@mcp.tool
@with_touch
def stop_search(
    search_id: Annotated[str, Field(description="Returned by start_search")],
) -> dict:
    """Cancel a running search."""
    return _search.stop_search(search_id)


# ============================================================
#                  SINGLE-DEVICE CORE TOOLS
# ============================================================

@mcp.tool
@with_touch
def list_devices() -> list[dict]:
    """Single-device platform: always one entry, the host machine itself."""
    st = _state_registry.status(_SERIAL)
    return [{"serial": _SERIAL, "device": _SERIAL, "model": socket.gethostname(),
             "status": "in_use" if st.get("in_use") else "available", "default": True}]


@mcp.tool
def set_default_device(device: Annotated[str, Field(description="ignored on single-device platforms")] = "host") -> dict:
    """Accept and ignore a sticky default: this platform has exactly one device.

    Kept for interface parity with the multi-device platforms (Android / iOS), so
    cross-platform agent code can always call it.
    """
    return {"default": _SERIAL, "note": "single-device platform; always targets the host"}


@mcp.tool
def get_default_device() -> dict:
    """Return the (single) device this server targets."""
    return {"default": _SERIAL}


@mcp.tool
@with_touch
def current_app() -> dict:
    """Frontmost app on the macOS host.

    Uses NSWorkspace (public AppKit API — no Automation/TCC permission, unlike the
    `osascript "System Events"` approach which times out headlessly).
    """
    try:
        from AppKit import NSWorkspace
        app = NSWorkspace.sharedWorkspace().frontmostApplication()
        if app is None:
            return {"app": None, "error": "no frontmost application"}
        return {
            "app": app.localizedName(),
            "bundle_id": app.bundleIdentifier(),
            "pid": int(app.processIdentifier()),
        }
    except Exception as e:  # noqa: BLE001 — surface as a friendly dict, not a framework crash
        return {"app": None, "error": str(e)}


@mcp.tool
@with_touch
def swipe(
    x1: Annotated[int, Field(description="start x")],
    y1: Annotated[int, Field(description="start y")],
    x2: Annotated[int, Field(description="end x")],
    y2: Annotated[int, Field(description="end y")],
    duration_ms: Annotated[int, Field(description="drag duration in ms")] = 300,
) -> dict:
    """Desktop swipe = left-button click-drag from (x1,y1) to (x2,y2)."""
    pyautogui.moveTo(x1, y1)
    pyautogui.dragTo(x2, y2, duration=max(0.0, duration_ms / 1000.0), button="left")
    return {"ok": True, "from": [x1, y1], "to": [x2, y2], "duration_ms": duration_ms}


# ============================================================
#                  UI ELEMENT INTROSPECTION
# ============================================================
#
# Element-driven automation via macOS Accessibility (AX) API.  Lets agents
# find buttons / menus / text fields by role / title / label instead of
# guessing pixel coordinates from screenshots.
#
# Requires pyobjc-framework-ApplicationServices (declared in
# server/requirements.txt as of v0.6.0-alpha).

def _ax_app_for_pid(pid: int):
    """Return AXUIElementRef for the application with the given PID."""
    from ApplicationServices import AXUIElementCreateApplication  # type: ignore
    return AXUIElementCreateApplication(pid)


def _ax_pid_of_app(app_name: str) -> Optional[int]:
    """Find PID of running app by name (matches NSRunningApplication.localizedName).

    Returns None if not running.  Case-insensitive partial match.
    """
    for proc in psutil.process_iter(["pid", "name"]):
        try:
            if proc.info["name"] and app_name.lower() in proc.info["name"].lower():
                return proc.info["pid"]
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    return None


def _ax_copy_attr(elem, attr: str):
    """Safely fetch one AX attribute. Returns None if missing or error."""
    from ApplicationServices import AXUIElementCopyAttributeValue  # type: ignore
    try:
        err, value = AXUIElementCopyAttributeValue(elem, attr, None)
        if err != 0:
            return None
        return value
    except Exception:
        return None


def _ax_element_dict(elem, depth: int) -> dict:
    """Snapshot an AX element to a JSON-friendly dict.

    Includes role, title, label, value (string-only), enabled, plus the
    element's screen position+size so callers can click its center.
    """
    role = _ax_copy_attr(elem, "AXRole") or ""
    title = _ax_copy_attr(elem, "AXTitle") or ""
    label = _ax_copy_attr(elem, "AXDescription") or ""
    help_text = _ax_copy_attr(elem, "AXHelp") or ""
    enabled = _ax_copy_attr(elem, "AXEnabled")
    role_desc = _ax_copy_attr(elem, "AXRoleDescription") or ""
    raw_value = _ax_copy_attr(elem, "AXValue")
    value_str = raw_value if isinstance(raw_value, str) else None

    # Position and size are CGPoint / CGSize wrapped in AXValue.  Convert.
    pos = _ax_copy_attr(elem, "AXPosition")
    size = _ax_copy_attr(elem, "AXSize")
    pos_xy = None
    size_wh = None
    center = None
    try:
        # pyobjc's AXValueGetValue returns (ok, value_tuple) — the third arg
        # MUST be None.  We previously passed a CGPoint() instance treating it
        # as a C-style output pointer, which raised
        # `ValueError: 'valuePtr' should be None` silently inside the try block
        # and left position/size at None.
        from ApplicationServices import (  # type: ignore
            AXValueGetValue,
            kAXValueCGPointType,
            kAXValueCGSizeType,
        )
        if pos is not None:
            ok, p = AXValueGetValue(pos, kAXValueCGPointType, None)
            if ok:
                pos_xy = [int(p.x), int(p.y)]
        if size is not None:
            ok, s = AXValueGetValue(size, kAXValueCGSizeType, None)
            if ok:
                size_wh = [int(s.width), int(s.height)]
        if pos_xy and size_wh:
            center = [pos_xy[0] + size_wh[0] // 2, pos_xy[1] + size_wh[1] // 2]
    except Exception:
        pass

    return {
        "role": role,
        "role_description": role_desc,
        "title": title,
        "label": label,
        "help": help_text,
        "value": value_str,
        "enabled": bool(enabled) if enabled is not None else None,
        "position": pos_xy,
        "size": size_wh,
        "center": center,
        "depth": depth,
    }


# ---------------------------------------------------------------------------
# AX 遍历预算（与 Windows 的 UIA 预算同一思路）
#   `_ax_walk` 对每个节点都要发多次 AX 调用（title/label/role/position/size…）。
#   目标应用卡住（Electron a11y 阻塞、主线程死锁）时，整个 MCP 请求线程会被拖住，
#   工具调用永不返回。给一次遍历加硬预算：超时就返回结构化 reason，让调用方降级。
#   FLEET_AX_TIMEOUT 可调（秒），默认 8。
# ---------------------------------------------------------------------------
AX_TIMEOUT_S = float(os.environ.get("FLEET_AX_TIMEOUT", "8") or 8)
#: `wait_for(kind="text")` 单次探测的预算：等待应当"多次采样"，而不是一次
#: AX 遍历吃掉整个等待预算（默认取 4s，理由同 Windows：实测 find_elements
#: ~1.5s、树导出 ~3.6s，2s 会让重窗口每次都超时 → 假阴性）。
WAIT_PROBE_BUDGET_S = float(os.environ.get("FLEET_WAIT_PROBE_BUDGET", "4") or 4)


def _ax_timeout_hint(what: str) -> str:
    return (
        f"{what} exceeded the AX budget ({AX_TIMEOUT_S:g}s) and was abandoned. "
        "The target app's accessibility tree is probably blocked (Electron with "
        "a11y issues, a busy main thread, or a huge tree). Try a smaller "
        "max_depth, scope with app=..., or fall back to take_screenshot + tap."
    )


def _ax_walk_budgeted(elem, max_depth: int, budget_s=None) -> list:
    """在预算内走 AX 树。超时抛 :class:`UiaTimeout`，由调用方转成结构化错误。

    ``budget_s`` 让等待类调用方用更小的单次预算（见 ``WAIT_PROBE_BUDGET_S``），
    否则一次探测就吃掉整段等待预算，轮询退化成"两次赌"。
    """
    collected: list = []
    run_with_timeout(lambda: _ax_walk(elem, 0, max_depth, collected),
                     AX_TIMEOUT_S if budget_s is None else float(budget_s),
                     "ax_walk")
    return collected


def _ax_walk(elem, depth: int, max_depth: int, out: list):
    """Walk AX tree breadth-first, append element dicts to out (depth ≤ max_depth)."""
    if depth > max_depth:
        return
    out.append(_ax_element_dict(elem, depth))
    if depth == max_depth:
        return
    children = _ax_copy_attr(elem, "AXChildren") or []
    for child in children:
        _ax_walk(child, depth + 1, max_depth, out)


@mcp.tool
@with_touch
def list_ui_elements(
    app: Annotated[str, Field(description="App name (e.g. 'Safari', 'Calculator', 'Code'); case-insensitive substring match on process name")],
    max_depth: Annotated[int, Field(ge=1, le=15, description="Max tree depth from app root")] = 6,
) -> dict:
    """Walk the AX (accessibility) tree of a running app and return all elements.

    Each element carries role / title / label / position / size / center, so
    callers can find a button by title and click it without guessing pixels.

    Note: the target app must be running.  TCC permission required:
    System Settings → Privacy & Security → Accessibility → Terminal/Python
    (the wizard's permission primer registers this automatically in v0.6.0+).

    Some apps don't expose proper AX trees (Electron with a11y off, Java
    Swing without bridge, Flutter desktop). Fall back to take_screenshot +
    click for those.
    """
    pid = _ax_pid_of_app(app)
    if pid is None:
        return {"ok": False, "error": f"no running process matches {app!r}"}

    try:
        app_elem = _ax_app_for_pid(pid)
    except ImportError as e:
        return {"ok": False, "error": f"pyobjc-framework-ApplicationServices not installed: {e}"}

    try:
        elements = _ax_walk_budgeted(app_elem, max_depth)
    except UiaTimeout:
        return {"ok": False, "reason": "uia_timeout", "error": _ax_timeout_hint("list_ui_elements"),
                "hint": "smaller max_depth / take_screenshot", "ax_budget_s": AX_TIMEOUT_S}
    return {"ok": True, "app": app, "pid": pid, "count": len(elements), "elements": elements,
            "ax_budget_s": AX_TIMEOUT_S}


@mcp.tool
@with_touch
def dump_ui(
    max_depth: Annotated[
        Optional[int],
        Field(description="Max AX tree depth (1-15). Defaults to 6 if not specified.", ge=1, le=15),
    ] = None,
) -> dict:
    """Dump the AX (accessibility) tree for the current frontmost macOS application.

    Resolves the active app via NSWorkspace.sharedWorkspace().frontmostApplication()
    without requiring you to know the app name. Use list_ui_elements when you need
    to target a specific app by name substring.

    Note: max_depth is honored when provided; defaults to 6 (same as list_ui_elements default).
    """
    try:
        from AppKit import NSWorkspace  # type: ignore
        front_app = NSWorkspace.sharedWorkspace().frontmostApplication()
        if front_app is None:
            return {"ok": False, "error": "no frontmost application"}
        pid = int(front_app.processIdentifier())
        # Use localizedName, fall back to bundleIdentifier, fall back to
        # "pid:<pid>" — purely for the display field; resolution is PID-based.
        app_label = (
            front_app.localizedName()
            or front_app.bundleIdentifier()
            or f"pid:{pid}"
        )
    except ImportError as e:
        return {"ok": False, "error": f"AppKit unavailable: {e}"}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"NSWorkspace unavailable: {e}"}

    # Resolve AX tree by PID directly — avoids the name→pid round-trip that
    # would fail when localizedName() is falsy and bundleIdentifier() doesn't
    # match any psutil process *name* (e.g. "com.apple.Safari").
    depth = max_depth if max_depth is not None else 6
    try:
        app_elem = _ax_app_for_pid(pid)
    except ImportError as e:
        return {"ok": False, "error": f"pyobjc-framework-ApplicationServices not installed: {e}"}

    try:
        elements = _ax_walk_budgeted(app_elem, depth)
    except UiaTimeout:
        return {"ok": False, "reason": "uia_timeout", "error": _ax_timeout_hint("dump_ui"),
                "hint": "smaller max_depth / list_ui_elements(app=...) / take_screenshot",
                "ax_budget_s": AX_TIMEOUT_S}
    return {"ok": True, "app": app_label, "pid": pid, "count": len(elements), "elements": elements,
            "ax_budget_s": AX_TIMEOUT_S}


@mcp.tool
@with_touch
def terminate_app(
    target: Annotated[
        str,
        Field(
            description="App name or bundle identifier substring to match "
                        "(e.g. 'Safari', 'com.apple.safari'). "
                        "Short or generic substrings can over-match unintended processes; "
                        "prefer the full app name or bundle ID."
        ),
    ],
) -> dict:
    """Terminate all running processes matching the given app name or bundle identifier.

    Tries NSWorkspace bundle-ID matching first; falls back to psutil process-name
    substring match. Use kill_process(pid) for precise single-process termination by PID.
    Returns a summary of how many processes were terminated.
    """
    target_lower = target.lower()
    terminated: list[dict] = []
    errors: list[dict] = []

    # Attempt NSWorkspace bundle-ID lookup first (preferred, macOS-native).
    try:
        from AppKit import NSWorkspace  # type: ignore
        running_apps = NSWorkspace.sharedWorkspace().runningApplications()
        for app in running_apps:
            bundle_id = app.bundleIdentifier() or ""
            name = app.localizedName() or ""
            if target_lower in bundle_id.lower() or target_lower in name.lower():
                pid = int(app.processIdentifier())
                try:
                    p = psutil.Process(pid)
                    p.kill()
                    terminated.append({"pid": pid, "name": name, "bundle_id": bundle_id})
                except Exception as e:
                    errors.append({"pid": pid, "error": str(e)})
    except ImportError:
        # AppKit unavailable — fall back to psutil process-name match
        for p in psutil.process_iter(["pid", "name", "exe"]):
            try:
                info = p.info
                name = info.get("name") or ""
                exe = info.get("exe") or ""
                if target_lower in name.lower() or target_lower in exe.lower():
                    p.kill()
                    terminated.append({"pid": info["pid"], "name": name, "bundle_id": None})
            except (psutil.NoSuchProcess, psutil.AccessDenied) as e:
                errors.append({"pid": p.pid, "error": str(e)})
            except Exception as e:
                errors.append({"pid": getattr(p, "pid", None), "error": str(e)})

    return {
        "ok": True,
        "target": target,
        "terminated_count": len(terminated),
        "terminated": terminated,
        "errors": errors,
    }


# Ordered identifying AX attributes for find_elements/tap_element query matching;
# earlier = higher priority (AXTitle hit ranks above AXRole hit). Keys index into
# the dicts produced by _ax_element_dict.
_AX_MATCH_FIELDS = ("title", "label", "value", "role")


def _ax_match_query(query: str, el: dict) -> tuple:
    """Case-insensitive match of `query` against an _ax_element_dict's identifying
    fields. Returns (matched, match_field, is_exact): highest-priority field wins,
    exact (==) preferred over substring. Pure — unit-testable."""
    q = (query or "").strip().lower()
    if not q:
        return (False, "", False)
    best = None
    for i, f in enumerate(_AX_MATCH_FIELDS):
        v = el.get(f)
        v = v.lower() if isinstance(v, str) else ""
        if not v:
            continue
        if v == q:
            cand = (i, True, f)
        elif q in v:
            cand = (i, False, f)
        else:
            continue
        if best is None or (cand[1], -cand[0]) > (best[1], -best[0]):
            best = cand
    return (True, best[2], best[1]) if best else (False, "", False)


def _ax_scope(app):
    """Resolve (app_elem, pid, app_label, error). Default (app=None) = frontmost
    application; else substring match on process name."""
    if app:
        pid = _ax_pid_of_app(app)
        if pid is None:
            return None, None, None, {"ok": False, "error": f"no running process matches {app!r}"}
        app_label = app
    else:
        try:
            from AppKit import NSWorkspace  # type: ignore
            front = NSWorkspace.sharedWorkspace().frontmostApplication()
            if front is None:
                return None, None, None, {"ok": False, "error": "no frontmost application"}
            pid = int(front.processIdentifier())
            app_label = front.localizedName() or front.bundleIdentifier() or f"pid:{pid}"
        except Exception as e:  # noqa: BLE001
            return None, None, None, {"ok": False, "error": f"NSWorkspace unavailable: {e}"}
    try:
        return _ax_app_for_pid(pid), pid, app_label, None
    except ImportError as e:
        return None, None, None, {"ok": False, "error": f"pyobjc-framework-ApplicationServices not installed: {e}"}
    except Exception as e:  # noqa: BLE001 — match the frontmost path's graceful error return
        return None, None, None, {"ok": False, "error": f"AX init failed: {type(e).__name__}: {e}"}


def _mac_find_elements(query, app, include_disabled, max_results, max_depth, budget_s=None):
    """Core AX element search shared by find_elements + tap_element."""
    app_elem, pid, app_label, err = _ax_scope(app)
    if err:
        return err
    try:
        raw = _ax_walk_budgeted(app_elem, max_depth, budget_s)
    except UiaTimeout:
        return {"ok": False, "reason": "uia_timeout", "error": _ax_timeout_hint("find_elements"),
                "hint": "smaller max_depth, scope with app=..., or take_screenshot + tap",
                "ax_budget_s": AX_TIMEOUT_S}
    sw, sh = pyautogui.size()
    matched = []
    for el in raw:
        ok, field, exact = _ax_match_query(query, el)
        if not ok:
            continue
        if not include_disabled and el.get("enabled") is False:
            continue
        c = el.get("center")
        on_screen = bool(c) and 0 <= c[0] < sw and 0 <= c[1] < sh
        matched.append({**el, "match_field": field, "exact": exact, "on_screen": on_screen})
    # on-screen first (only those are clickable; avoids auto-picking off-screen
    # zero-geometry nodes like closed menu items), then exact, then field priority.
    matched.sort(key=lambda m: (0 if m["on_screen"] else 1, 0 if m["exact"] else 1, _AX_MATCH_FIELDS.index(m["match_field"])))
    total = len(matched)
    return {"ok": True, "app": app_label, "pid": pid, "count": min(total, max_results),
            "total_matched": total, "truncated": total > max_results, "elements": matched[:max_results]}


@mcp.tool
@with_touch
def find_elements(
    query: Annotated[str, Field(description="Case-insensitive substring matched against an element's AXTitle / AXDescription(label) / value / AXRole (highest-priority field wins; exact match ranks first). e.g. 'Save', '9'")],
    app: Annotated[Optional[str], Field(description="App name substring to scope the AX search; default = current frontmost app")] = None,
    include_disabled: Annotated[bool, Field(description="Include disabled (AXEnabled=false) elements (default: only enabled)")] = False,
    max_results: Annotated[int, Field(ge=1, le=100, description="Cap on returned candidates")] = 20,
    max_depth: Annotated[int, Field(ge=1, le=15, description="Max AX tree depth")] = 8,
) -> dict:
    """Locate UI elements in an app's AX tree by a single query string.

    Element-located alternative to guessing coordinates off a screenshot: finds
    LIVE elements by accessibility attributes (resilient to layout changes) and
    returns ranked candidates with center coords. Prefer this + tap_element over
    screenshot+tap for native UI. NOTE: a browser's web page content is not
    exposed via AX — for web / no-AX-tree apps (Electron a11y-off, Java Swing,
    Flutter), fall back to vision_locate / vision_tap (像素级定位, if the vision
    capability is enabled) rather than guessing coords off a screenshot.
    """
    return _mac_find_elements(query, app, include_disabled, max_results, max_depth)


@mcp.tool
@with_touch
def tap_element(
    query: Annotated[str, Field(description="Element query (see find_elements). The best-ranked match is clicked.")],
    app: Annotated[Optional[str], Field(description="App name substring to scope; default = frontmost")] = None,
    nth: Annotated[Optional[int], Field(ge=0, description="Click the nth candidate (0 = first/best-ranked). Omit for auto (single/exact → click; multiple ambiguous → returns candidates). Pass an explicit nth after find_elements to disambiguate.")] = None,
    include_disabled: Annotated[bool, Field(description="Allow clicking disabled elements")] = False,
) -> dict:
    """Find an element by query and click its current center (element-located click).

    Resilient to layout changes vs hardcoded click(x,y). On 'not_found' refine the
    query (use dump_ui / list_ui_elements to see real attributes); on 'ambiguous'
    pass a more specific query or an nth; for browser web content fall back to
    take_screenshot + tap.
    """
    res = _mac_find_elements(query, app, include_disabled, max_results=20, max_depth=10)
    if not res.get("ok"):
        return res
    els = res["elements"]
    if not els:
        return {"ok": False, "reason": "not_found", "error": f"no element matched query={query!r}", "total_matched": 0}
    if nth is not None:
        if nth >= len(els):
            return {"ok": False, "reason": "nth_out_of_range",
                    "error": f"only {len(els)} candidate(s), requested nth={nth}", "total_matched": res["total_matched"]}
        chosen = els[nth]
    elif len(els) == 1 or els[0]["exact"]:
        chosen = els[0]
    else:
        return {"ok": False, "reason": "ambiguous",
                "error": f"{len(els)} elements matched query={query!r}; refine the query or pass nth",
                "candidates": els[:10], "total_matched": res["total_matched"]}
    c = chosen.get("center")
    if not c:
        return {"ok": False, "reason": "no_bounds", "error": "matched element has no bounds — cannot click", "element": chosen}
    pyautogui.click(c[0], c[1])
    resp = {"ok": True, "action_type": "coordinate_click", "clicked_at": [c[0], c[1]],
            "element": chosen, "total_matched": res["total_matched"]}
    if not chosen["on_screen"]:
        resp["warning"] = "element_may_be_off_screen"
    return resp


# ============================================================
#                  CAPABILITY MODULE FRAMEWORK
# ============================================================
# core tools (above) stay inline — registered the normal way (zero behavior
# change). The registry adds the list_capabilities() discovery tool and will
# register optional capability modules (browser, ...) here when enabled in
# config. Static registration at import → the client defers tool schemas
# (design §1), so this costs no upfront tokens.
_PLATFORM_DIR = Path(__file__).resolve().parent.parent      # platforms/macos
_REPO_ROOT = _PLATFORM_DIR.parent.parent                    # repo root
try:
    _enabled_caps = resolve_enabled_capabilities(
        load_manifest(_PLATFORM_DIR / "platform.toml").capabilities, _REPO_ROOT
    )
except Exception as e:  # never let capability config crash server startup
    print(f"[capabilities] config load failed, defaulting to core only: "
          f"{type(e).__name__}: {e}", file=sys.stderr)
    _enabled_caps = ["core"]

# OS 原语 helpers 注入 vision(capability 不 import server, 破循环依赖)。
def _os_tap(x: int, y: int) -> None:
    pyautogui.click(x=x, y=y)


def _os_move(x: int, y: int) -> None:
    """把真实鼠标移到坐标（hover-first 用）。"""
    import pyautogui
    pyautogui.moveTo(x, y)


def _os_fill(s: str) -> None:
    """聚焦后用于填充: 全选 + 粘贴(支持中文, 覆盖原内容)。仿 paste_text 走剪贴板 + Cmd+V。"""
    pyautogui.hotkey("command", "a")
    pyperclip.copy(s)
    pyautogui.hotkey("command", "v")


# 桥端口在 server 启动时一次确定(随 --port 派生 / --dom-bridge-port 覆盖 / 持久值复用),
# 必须在 _cap_registry.setup() 之前算好——human_dom_status 工具在 register() 时就把
# bridge_port 捕获进闭包(_human_dom.py),晚于 setup 再改来不及了。所以在【模块导入期】
# 解析一次 args(取 --port/--dom-bridge-port);main() 复用同一份(serve(args=_server_args)
# + run_bridge_loopback(port=_bridge_port)),不二次 parse。
# 注:本模块也被 server 测试以 `import mac_device_mcp` 形式导入(此时 sys.argv 是 pytest 的),
# 故 parse 失败(SystemExit/未知参数)退回纯默认端口,保证导入期 floor check 不被打断。
try:
    _server_args = parse_server_args(prog="agent-fleet-mac", default_port=8767)
except SystemExit:
    _server_args = parse_server_args(prog="agent-fleet-mac", default_port=8767, argv=[])
_bridge_port = resolve_bridge_port(_server_args.port, override=_server_args.dom_bridge_port)

_dom_bridge = DomBridge(token="")   # v1: 127.0.0.1-only, 暂无 WS token
# ============================================================
#        WAIT ON DEVICE + BATCHED ACTIONS (macOS parity)
# ============================================================

@mcp.tool
@with_touch
def wait_for(
    kind: Annotated[str, Field(
        description=("What to wait for: 'app' | 'foreground' | 'text'. Any of them also "
                     "accepts a '_gone' suffix to wait until it disappears."))],
    target: Annotated[str, Field(description="App-name substring (app/foreground) or AX element query (text)")] = "",
    timeout_ms: Annotated[int, Field(ge=0, le=60000, description="Total budget in ms (max 60000)")] = 10000,
    interval_ms: Annotated[int, Field(ge=20, le=2000, description="Poll interval in ms")] = 200,
    app: Annotated[Optional[str], Field(description="For kind='text': scope the AX search to this app")] = None,
) -> dict:
    """Wait **on the device** until a condition holds — instead of sleeping blindly.

    Kinds (macOS has no generic window enumeration, so these are app/AX based):
      * ``app``        — any running app whose localized name or bundle id contains `target`
        (cheap: NSWorkspace.runningApplications, no AX walk);
      * ``foreground`` — the frontmost app's name/bundle id contains `target`;
      * ``text``       — an AX element matching `target` exists (optionally scoped by `app`);
        this walks the accessibility tree, so keep the budget sane.

    Any kind also accepts a ``_gone`` suffix (``app_gone`` / ``foreground_gone`` /
    ``text_gone``) meaning "wait until it disappears" — e.g. confirming a sheet closed.

    Returns ``{ok, matched, elapsed_ms, attempts, detail?}`` on success. On expiry the
    reason is ``"timeout"`` (probes ran fine, the condition never held) or
    ``"probe_failed"`` (every probe raised, so the condition was never actually evaluated —
    check `last_error` / raise the probe budget). A timeout is a **normal answer**:
    branch on `ok` and pick a fallback, do not retry in a loop.
"""
    kind_norm = (kind or "").strip().lower()
    want_gone = kind_norm.endswith("_gone")
    base_kind = kind_norm[:-5] if want_gone else kind_norm
    allowed = ("app", "foreground", "text")
    if base_kind not in allowed:
        return {"ok": False, "reason": "invalid_kind",
                "allowed_kinds": list(allowed) + [f"{k}_gone" for k in allowed]}
    needle = (target or "").strip()
    if not needle:
        return {"ok": False, "reason": "missing_target", "hint": "pass the name/query in `target`"}

    def _running_apps() -> list[dict]:
        from AppKit import NSWorkspace  # type: ignore
        out = []
        for app_obj in NSWorkspace.sharedWorkspace().runningApplications():
            try:
                out.append({
                    "name": str(app_obj.localizedName() or ""),
                    "bundle_id": str(app_obj.bundleIdentifier() or ""),
                    "pid": int(app_obj.processIdentifier()),
                })
            except Exception:
                continue
        return out

    def _probe_app():
        hits = [a for a in _running_apps()
                if needle.lower() in a["name"].lower() or needle.lower() in a["bundle_id"].lower()]
        return bool(hits), {"count": len(hits), "matches": hits[:5]}

    def _probe_foreground():
        from AppKit import NSWorkspace  # type: ignore
        app_obj = NSWorkspace.sharedWorkspace().frontmostApplication()
        if app_obj is None:
            return False, {"app": None}
        name = str(app_obj.localizedName() or "")
        bundle = str(app_obj.bundleIdentifier() or "")
        matched = needle.lower() in name.lower() or needle.lower() in bundle.lower()
        return matched, {"app": name, "bundle_id": bundle, "pid": int(app_obj.processIdentifier())}

    def _probe_text():
        res = _mac_find_elements(needle, app, False, 5, 8,
                                 budget_s=min(AX_TIMEOUT_S, WAIT_PROBE_BUDGET_S))
        if not res.get("ok"):
            raise RuntimeError(f"find_elements failed: {res.get('reason') or res.get('error')}")
        count = int(res.get("total_matched") or 0)
        return count > 0, {"count": count, "elements": (res.get("elements") or [])[:3]}

    probe = {"app": _probe_app, "foreground": _probe_foreground, "text": _probe_text}[base_kind]
    if want_gone:
        probe = _wait.negate_probe(probe)
    result = _wait.wait_until(probe, timeout_s=timeout_ms / 1000.0, interval_s=interval_ms / 1000.0)
    result["kind"] = kind_norm
    result["target"] = needle
    return result


#: Tools allowed inside mac `run_actions`. Explicit allowlist — no reflection, no
#: recursion, and nothing unreviewable (apple script / shell / process are excluded).
_MAC_BATCH_ALLOWLIST = (
    "tap", "tap_element", "type_text", "paste_text", "press_key", "swipe",
    "move_mouse", "launch_app", "current_app", "get_screen_size", "hover_preview",
    "find_elements", "wait_for",
)


def _batch_registry() -> dict:
    """name → callable for the allowlisted tools (unwrapping FastMCP's wrapper)."""
    registry = {}
    for name in _MAC_BATCH_ALLOWLIST:
        obj = globals().get(name)
        fn = getattr(obj, "fn", obj)
        if callable(fn):
            registry[name] = fn
    return registry


@mcp.tool
@with_touch
def run_actions(
    steps: Annotated[list[dict], Field(description="Ordered steps: [{tool, args?, sleep_ms?}, …] (max 25)")],
    stop_on_error: Annotated[bool, Field(description="Stop at the first failed step (default). false keeps going")] = True,
    delay_ms: Annotated[int, Field(ge=0, le=5000, description="Fixed pause between steps (ms)")] = 0,
) -> dict:
    """Run several device actions in **one** call (fewer round-trips, less state drift).

    Each step is `{"tool": "<name>", "args": {...}, "sleep_ms": 0}`. Only an explicit
    allowlist is accepted (`tap`, `tap_element`, `type_text`, `paste_text`, `press_key`,
    `swipe`, `move_mouse`, `launch_app`, `current_app`, `get_screen_size`,
    `hover_preview`, `find_elements`, `wait_for`) — AppleScript / shell / process tools
    are intentionally **not** batchable. `run_actions` itself is not allowed.

    Validation is all-or-nothing: a typo in step 6 rejects the whole batch before
    anything runs. `stop_on_error=True` stops at the first failed step and marks the
    rest `skipped`; a step that raises is reported as `status:"error"` without
    aborting the call. Binary results are summarised, never dumped into JSON.
    **Timeouts inside a batch**: a `wait_for` timeout returns `ok:false`, which
    `run_actions` treats as a failed step and short-circuits (per `stop_on_error`);
    pass `stop_on_error=false` if later steps should still run.
    """
    registry = _batch_registry()
    try:
        validated = _batch.validate_steps(steps, registry)
    except _batch.StepError as exc:
        return {"ok": False, "reason": "invalid_steps", "error": str(exc),
                "allowed_tools": sorted(registry)}
    return _batch.run_steps(validated, registry, stop_on_error=stop_on_error, delay_ms=delay_ms)


_cap_registry = CapabilityRegistry(host_os=current_host_os())
_cap_registry.add(CoreCapability(skill="using-mac"))
_cap_registry.add(AgentBrowserCapability())
_cap_registry.add(HumanBrowserCapability(bridge_port=_bridge_port, bridge=_dom_bridge))  # 起专用 profile 时 auto-bake human_dom 扩展副本
_cap_registry.add(VisionCapability(capture_fn=_capture_in_tap_space, tap_fn=_os_tap))
_cap_registry.add(HumanDomCapability(_dom_bridge, tap_fn=_os_tap, fill_fn=_os_fill, bridge_port=_bridge_port, move_fn=_os_move))
_cap_registry.add(DevtoolsCapability())  # CDP 直连原语（opt-in：需在 [capabilities].enabled 里加 devtools）
_cap_registry.setup(mcp, _enabled_caps)


# ============================================================

def main() -> None:
    """Console entry point.

    stdio is line-buffered by _server_runtime.serve() (so log redirection,
    `python mac_device_mcp.py > log 2>&1` from launchctl / manual launchers / a
    parent process such as AgentHub desktop, flushes in real time instead of
    waiting for server exit) — mac main() must NOT reconfigure again.

    Bind/port/auth come from --host / --port / --token (env fallbacks
    FLEET_HOST / FLEET_PORT / FLEET_AUTH_TOKEN), resolved in _server_runtime:

      - default host stays 0.0.0.0 (the macOS Application Firewall, off by default
        on most setups, + Tailscale ACL gate access); pass --host 127.0.0.1 for
        loopback-only.
      - default port 8767; a parent can pass a free port to dodge a busy one.
      - --token enables a shared-secret bearer gate on every request except
        GET /health (the liveness probe a parent uses before routing traffic).

    Transport: streamable-http (FastMCP's "http" alias). Replaced the legacy SSE
    transport in v0.3.0 — long tool calls (>60s, take_screenshot under load,
    run_shell installs) timed out the SSE keep-alive at intermediate hops and
    every subsequent call hit -32602 with a stale session_id. streamable-http is
    per-request and auto-reconnects.

    Endpoint: http://<host>:8767/mcp  (was /sse)
    """
    # DOM 桥走独立的【只绑 127.0.0.1】loopback listener（端口 8779），不挂在 0.0.0.0
    # 的 MCP app 上：扩展永远是本机 Chrome，loopback 即安全边界，避免桥（无 bearer、
    # token="")在 LAN 上裸奔。MCP server 仍按 --host 绑（默认 0.0.0.0）。
    run_bridge_loopback(_dom_bridge, host="127.0.0.1", port=_bridge_port)
    print(f"[human_dom] bridge on 127.0.0.1:{_bridge_port}", file=sys.stderr)
    # 工具审计与租约门并列挂载：只记 工具名/耗时/成败，不记参数
    mcp.add_middleware(ToolAuditLog())
    mcp.add_middleware(LeaseGate(_state_registry, serial_for=lambda _ctx, _args: _SERIAL))
    _server_runtime.serve(mcp, prog="agent-fleet-mac", default_port=8767, args=_server_args)


if __name__ == "__main__":
    main()
