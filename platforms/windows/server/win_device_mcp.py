"""Windows MCP Server (win-device).

Single FastMCP server exposing all Windows control: GUI (screenshot / mouse /
keyboard / windows) + shell (PowerShell / processes) + filesystem (read /
write / list / search) for agent-driven testing and remote operation.

This file used to be the GUI-only half; the shell side was a separate
mcp-proxy + desktop-commander chain on port 8765. That stack hit several
single-client / npm / IPv6 issues, so we consolidated into one FastMCP
server (multi-client native, all-in-one venv).

Transport: streamable-http on 0.0.0.0:8766/mcp. Windows Firewall + Tailscale ACL gate
who can reach it.

In-use state model: advisory single-holder. acquire / release
let agents coordinate explicitly; get_status reports current state.
Idle timeout (10 min) auto-clears stale holders. Foundation for future
multi-agent enforcement.
"""

from __future__ import annotations

import contextlib
import functools
import io
import os
import re
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Annotated, Optional

# per-monitor DPI awareness 必须在 pyautogui / PIL / pywinauto 之前置位: 这些库 import 时会
# 锁定进程 DPI 模式, 之后再置可能【静默失败】→ 缩放屏视觉点击漂移(AgentHub #100 轮3
# (1347,82) vs (1893,115))。这里接返回值并可观测, 不再裸调丢弃。win_input 无重依赖、可在此点安全 import。
from win_input import _ensure_dpi_awareness as _boot_dpi_awareness, dpi_awareness_report
_DPI_AWARE = _boot_dpi_awareness()
_dpi_warn = dpi_awareness_report(_DPI_AWARE)
if _dpi_warn:
    print(_dpi_warn, file=sys.stderr)

import psutil
import pyautogui
import pyperclip
from PIL import ImageGrab
from pydantic import Field

from fastmcp import Context, FastMCP
from fastmcp.utilities.types import Image

from pywinauto import Desktop

from win_input import _send_unicode, foreground_chrome_window_for_udd, read_scale_factor

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / "common"))
import _batch, _fsops, _proc, _search, _wait
import _cf_html, _clipboard
from _marker import draw_crosshair  # R5 hover_preview: PNG 上画确定性十字@tap点
# UIA 不卡死 + Electron「一字一节点」合并 + 窗口歧义识别（纯逻辑，跨平台可测）
from _uia_bounds import (
    ambiguous_window_payload,
    is_ambiguous_error,
    UiaTimeout,
    find_span,
    is_text_like,
    merge_text_runs,
    rank_key,
    run_with_timeout,
    text_run_span_rect,
)
import _server_runtime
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

# ---------------------------------------------------------------------------
# UIA 预算与「一字一节点」合并（2026-11-27，device-operator 反馈）
#   FLEET_UIA_TIMEOUT      一次 UIA 遍历/树导出的硬预算（秒），超时立即返回结构化错误，
#                          不再让卡住的 UIA 调用把 MCP 请求线程拖死。
#   FLEET_UIA_GLYPH_MERGE  1/0：是否在找不到元素时把 Electron 的逐字文本叶子合并成词。
#   FLEET_UIA_GLYPH_MAX_CHARS 允许合并的单个节点最大字数（默认 1 = 只拼真正的逐字节点）。
#   FLEET_UIA_GLYPH_MAX_NODES 单次合并最多读取多少个文本叶子的矩形（保护慢 UIA）。
# ---------------------------------------------------------------------------
UIA_TIMEOUT_S = float(os.environ.get("FLEET_UIA_TIMEOUT", "8") or 8)
#: 慢调用告警阈值（秒）。超过它即使正常返回也打一行日志——真机出现过一次
#: `list_windows` 客户端观测 11.98s、但预算 8s 且没有超时/异常记录，
#: 有这行才能分辨"服务端真的慢"还是"慢在客户端/会话开销"。
UIA_SLOW_LOG_S = float(os.environ.get("FLEET_UIA_SLOW_LOG", "5") or 5)
#: `wait_for(kind="text")` 单次探测的预算：等待应当"多次采样"，而不是一次探测吃掉
#: 整个等待预算。默认取 **4s** 而不是 2s —— 真机实测 `find_elements` 1.5s、`dump_ui`
#: （depth=4）3.6s，2s 会让重窗口的探测**每次**都超时，`wait_for` 于是永远报 timeout
#: （假阴性）；4s 在"多采一次"与"别把重窗口判死"之间取平衡。可用
#: `FLEET_WAIT_PROBE_BUDGET` 覆盖。
WAIT_PROBE_BUDGET_S = float(os.environ.get("FLEET_WAIT_PROBE_BUDGET", "4") or 4)
UIA_GLYPH_MERGE = os.environ.get("FLEET_UIA_GLYPH_MERGE", "1") != "0"
UIA_GLYPH_MAX_CHARS = int(os.environ.get("FLEET_UIA_GLYPH_MAX_CHARS", "1") or 1)
UIA_GLYPH_MAX_NODES = int(os.environ.get("FLEET_UIA_GLYPH_MAX_NODES", "1500") or 1500)


mcp = FastMCP(
    "win-device",
    instructions=(
        "agent-fleet device server. Before the first device operation, call "
        "list_capabilities() for the live capability list, then load the "
        "`using-agent-fleet` skill (entry router) and the platform/capability skills "
        "it names (using-win, using-human-browser, using-human-dom, using-vision, "
        "using-fleet-browser). If the skill is missing, install it with "
        "`python3 scripts/install_skills.py --platform win-device` from the "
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
        "powershell": ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command"],
        "pwsh": ["pwsh.exe", "-NoProfile", "-NonInteractive", "-Command"],
        "cmd": ["cmd.exe", "/c"],
    },
    default_shell="powershell",
    shlex_posix=False,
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
    """Claim exclusive use of this Windows test machine.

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
    """Show whether the Windows test machine is currently claimed and by whom.
    Also reports `dpi_aware` (per-monitor DPI awareness; false → 缩放屏视觉点击不可信)。"""
    st = _state_registry.status(_SERIAL)
    st["dpi_aware"] = _DPI_AWARE
    return st


# ============================================================
#                      GUI / SCREEN
# ============================================================

@mcp.tool
@with_touch
def get_screen_size() -> dict:
    """Return the primary screen resolution in PHYSICAL pixels.

    Process is per-monitor DPI-aware, so this matches take_screenshot's pixel
    space and tap(x,y) coordinates exactly — tap in the same space you read off
    the screenshot (AgentHub #100 P1-A: no more physical-vs-logical mismatch).

    `scale_factor` = OS 显示缩放(如 1.5), 仅供自检/上报, 【不等于截图↔tap 像素比】
    (awareness 生效时该比值恒 1.0), 别拿它算坐标。`dpi_aware` = 进程是否成功 per-monitor
    DPI aware; false 时缩放屏坐标不可信、应降级(改用自身视觉 / element-action)。"""
    w, h = pyautogui.size()
    return {"width": w, "height": h,
            "scale_factor": read_scale_factor(), "dpi_aware": _DPI_AWARE}


def _capture_in_tap_space(region=None) -> bytes:
    """截屏 → PNG bytes, 【恒在 tap 坐标空间】。win: 进程 per-monitor DPI aware, ImageGrab 出
    物理像素 = tap(SetCursorPos)空间, 不 resize。这是本端截图的唯一真理, take_screenshot 与
    vision 注入都调它(spec §4.2)。region=(left,top,right,bottom) 恒在 tap(物理)空间。"""
    img = ImageGrab.grab(bbox=region) if region else ImageGrab.grab()
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


@mcp.tool
@with_touch
def take_screenshot(
    region: Annotated[
        Optional[tuple[int, int, int, int]],
        Field(description="(left, top, right, bottom); None = full screen"),
    ] = None,
) -> Image:
    """Capture the screen and return a PNG (in tap coordinate space)."""
    return Image(data=_capture_in_tap_space(region), format="png")


@mcp.tool
@with_touch
def list_windows() -> list[dict]:
    """List all visible top-level windows (title, class, rect, pid).

    Bounded by the UIA budget: enumerating windows can itself block on a hung
    accessibility provider. On timeout the windows collected so far are returned
    (partial list) and a warning is written to the server log, rather than the
    call hanging forever.
    """
    out: list[dict] = []
    started = time.monotonic()

    def _collect() -> None:
        for w in Desktop(backend="uia").windows():
            try:
                if w.is_visible() and w.window_text():
                    r = w.rectangle()
                    out.append(
                        {
                            "title": w.window_text(),
                            "class_name": w.class_name(),
                            "left": r.left,
                            "top": r.top,
                            "right": r.right,
                            "bottom": r.bottom,
                            "pid": w.process_id(),
                        }
                    )
            except Exception:
                continue

    try:
        run_with_timeout(_collect, UIA_TIMEOUT_S, "list_windows")
    except UiaTimeout:
        print(f"[uia] list_windows timed out after {UIA_TIMEOUT_S:g}s; "
              f"returning {len(out)} window(s) collected so far", file=sys.stderr)
    except Exception as exc:  # noqa: BLE001
        # 真机实测出现过 [Errno 22] Invalid argument（pywinauto 枚举期抛的裸 OSError）。
        # 契约是 list，不能返回 dict；兜住后返回已收集部分并把原因打到日志。
        print(f"[uia] list_windows failed after collecting {len(out)} window(s): "
              f"{type(exc).__name__}: {exc}", file=sys.stderr)
    elapsed = time.monotonic() - started
    if elapsed >= UIA_SLOW_LOG_S:
        print(f"[uia] list_windows completed in {elapsed:.1f}s "
              f"({len(out)} window(s); budget {UIA_TIMEOUT_S:g}s, no timeout raised) -- "
              f"if a client measured much more than this, the difference is outside the tool",
              file=sys.stderr)
    return out


@mcp.tool
@with_touch
def inspect_window(
    title_substring: Annotated[str, Field(description="Window whose title contains this substring")],
    max_depth: Annotated[int, Field(description="UI tree max depth", ge=1, le=10)] = 4,
) -> str:
    """Print the UIA control tree for a window, useful for finding buttons / inputs."""
    try:
        win = Desktop(backend="uia").window(title_re=f".*{title_substring}.*")
        win.wait("visible", timeout=3)
        # A top-level class read is safe on consoles (list_windows does the same on
        # every window, consoles included); only the deep recursive walk in
        # print_control_identifiers hangs — which is exactly what we skip below.
        try:
            cls = win.class_name()
        except Exception:
            cls = ""
        if _is_console_window(cls):
            return _console_skip_message(cls, target=f"window matching '{title_substring}'")
        return _dump_tree_budgeted(win, max_depth)
    except UiaTimeout:
        return f"ERROR: {_uia_timeout_hint('inspect_window')}"
    except Exception as e:
        return f"ERROR: {type(e).__name__}: {e}"


# Console / terminal host windows whose UIA tree makes pywinauto's
# print_control_identifiers walk the (huge, often streaming) text buffer and hang.
# We refuse to dump these and point at screenshot / process-output tools instead.
_CONSOLE_WINDOW_CLASSES = frozenset(
    {
        "ConsoleWindowClass",             # classic conhost: cmd.exe, powershell.exe
        "CASCADIA_HOSTING_WINDOW_CLASS",  # Windows Terminal
        "PseudoConsoleWindow",
    }
)


def _is_console_window(class_name: str | None) -> bool:
    """True if a window class is a console/terminal host that hangs UIA dumps."""
    return (class_name or "") in _CONSOLE_WINDOW_CLASSES


def _console_skip_message(class_name: str, target: str = "foreground window") -> str:
    return (
        f"ERROR: {target} is a console/terminal ('{class_name}'); its UIA tree hangs "
        "pywinauto's control walk. Use take_screenshot to view it, or the process "
        "tools (start_process / read_process_output / run_shell) to read console text."
    )


def _dump_window_tree(win, max_depth: int | None) -> str:
    """Print the UIA control tree for a pywinauto window wrapper.

    Shared helper used by both inspect_window and dump_ui.
    max_depth is passed to print_control_identifiers if provided;
    pywinauto's depth parameter is an int (no None support), so we
    default to 4 when not specified.

    ``redirect_stdout`` is process-global, so two concurrent dumps would
    otherwise interleave into each other's buffer — serialize them.
    """
    buf = io.StringIO()
    depth = max_depth if max_depth is not None else 4
    with _DUMP_LOCK, contextlib.redirect_stdout(buf):
        win.print_control_identifiers(depth=depth)
    return buf.getvalue()


_DUMP_LOCK = threading.Lock()


def _uia_timeout_hint(what: str) -> str:
    return (
        f"{what} exceeded the UIA budget ({UIA_TIMEOUT_S:g}s) and was abandoned. "
        "The target window's accessibility provider is probably busy or hung "
        "(Electron/Chromium apps and consoles do this). Try: smaller max_depth, "
        "find_elements(query=..., window_title=...) for a targeted lookup, or "
        "take_screenshot + tap. Raise FLEET_UIA_TIMEOUT only if a single call is "
        "legitimately slower than this."
    )


def _dump_tree_budgeted(win, max_depth: int | None) -> str:
    """Run the (blocking) pywinauto tree dump under the UIA budget.

    ``print_control_identifiers`` walks every descendant and can hang on a
    pathological accessibility provider; without this budget the whole MCP
    request thread stays stuck and the agent's tool call never returns.
    """
    started = time.monotonic()
    try:
        return run_with_timeout(lambda: _dump_window_tree(win, max_depth), UIA_TIMEOUT_S, "dump_ui")
    except UiaTimeout:
        # 与 list_windows 对齐：超时**也**要留痕。真机反馈指出此前只有 list_windows 会打日志，
        # 于是"日志里没有这行 ⇒ 正常返回"这种推断对 dump_ui 不成立。
        elapsed = time.monotonic() - started
        print(f"[uia] dump_ui timed out after {UIA_TIMEOUT_S:g}s "
              f"(waited {elapsed:.1f}s; budget applies to the tree walk)", file=sys.stderr)
        raise


# Ordered identifying attributes for find_elements/tap_element query matching;
# earlier = higher priority (a Name hit ranks above a ControlType hit).
_WIN_MATCH_FIELDS = ("name", "automation_id", "control_type", "class_name")


def _match_query(query: str, fields: dict) -> tuple:
    """Case-insensitive match of `query` against the ordered identifying fields.
    Returns (matched, match_field, is_exact): the highest-priority field that
    matches wins, with an exact (==) match preferred over a substring one. Pure
    (no pywinauto) — unit-testable on any platform."""
    q = (query or "").strip().lower()
    if not q:
        return (False, "", False)
    best = None  # (priority_index, is_exact, field)
    for i, f in enumerate(_WIN_MATCH_FIELDS):
        v = (fields.get(f) or "").lower()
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


def _uia_descendants_with_timeout(win, control_type, timeout_s: float = UIA_TIMEOUT_S):
    """Run pywinauto's `descendants()` under a hard budget. UIA traversal can
    block for seconds (or hang) on complex windows and would otherwise wedge the
    whole MCP server; the budget keeps the tool responsive.

    A hung call keeps running on its daemon thread (Python cannot kill it); the
    caller returns immediately with ``UiaTimeout``.
    """
    return run_with_timeout(
        (lambda: win.descendants(control_type=control_type)) if control_type else win.descendants,
        timeout_s,
        "find_elements",
    )


def _resolve_uia_window(window_title):
    """Return (win, error_dict): the target UIA window. Default = foreground
    window; refuse console windows (their UIA tree hangs the walk — same guard
    as dump_ui)."""
    import win32gui
    if window_title:
        try:
            win = Desktop(backend="uia").window(title_re=f".*{re.escape(window_title)}.*")
            win.wait("visible", timeout=3)
        except Exception as exc:  # noqa: BLE001
            # pywinauto 在多个窗口同时匹配时会抛 ElementAmbiguousError，
            # 文案是 "There are 2 elements that match the criteria ..."；
            # 直接抛出去调用方只能看到裸异常，判定不了"该给更具体的标题"。
            message = str(exc)
            if is_ambiguous_error(exc):
                candidates = []
                try:
                    for w in Desktop(backend="uia").windows():
                        try:
                            title = w.window_text() or ""
                        except Exception:
                            continue
                        if window_title.lower() in title.lower():
                            candidates.append({"title": title, "pid": w.process_id()})
                except Exception:
                    pass
                return None, ambiguous_window_payload(window_title, candidates)
            return None, {"ok": False, "reason": "window_not_found",
                          "error": f"{type(exc).__name__}: {message}"}
        try:
            cls = win.class_name()
        except Exception:
            cls = ""
        if _is_console_window(cls):
            return None, {"ok": False, "reason": "console_window",
                          "error": _console_skip_message(cls, target=f"window matching {window_title!r}")}
        return win, None
    hwnd = win32gui.GetForegroundWindow()
    title = win32gui.GetWindowText(hwnd)
    if not title:
        return None, {"ok": False, "error": "No foreground window detected"}
    cls = win32gui.GetClassName(hwnd)
    if _is_console_window(cls):
        return None, {"ok": False, "reason": "console_window", "error": _console_skip_message(cls)}
    win = Desktop(backend="uia").window(title_re=f".*{re.escape(title)}.*")
    win.wait("visible", timeout=3)
    return win, None


def _win_find_elements(query, window_title, control_type, include_disabled, max_results,
                       budget_s=None):
    """Core UIA element search shared by find_elements + tap_element."""
    win, err = _resolve_uia_window(window_title)
    if err:
        return err
    try:
        descendants = _uia_descendants_with_timeout(
            win, control_type, UIA_TIMEOUT_S if budget_s is None else float(budget_s))
    except UiaTimeout:
        return {"ok": False, "reason": "uia_timeout",
                "error": _uia_timeout_hint("find_elements"),
                "uia_budget_s": UIA_TIMEOUT_S}
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}
    sw, sh = pyautogui.size()
    matched = _collect_matches(descendants, query, include_disabled, sw, sh)
    merge_meta = None
    if not matched and UIA_GLYPH_MERGE:
        merged_runs, merge_meta = _glyph_text_runs(descendants)
        matched = _collect_run_matches(merged_runs, query, sw, sh)
    matched.sort(key=lambda m: rank_key(m, _WIN_MATCH_FIELDS))
    total = len(matched)
    result = {"ok": True, "count": min(total, max_results), "total_matched": total,
              "truncated": total > max_results, "elements": matched[:max_results]}
    if merge_meta is not None:
        result["glyph_merge"] = merge_meta
    return result


def _collect_matches(descendants, query, include_disabled, sw, sh):
    """按查询匹配原始节点（快路径：只对命中的元素读 enabled/rect）。"""
    matched = []
    for e in descendants:
        try:
            info = e.element_info
            fields = {
                "name": info.name or "",
                "automation_id": info.automation_id or "",
                "control_type": info.control_type or "",
                "class_name": info.class_name or "",
            }
            ok, field, exact = _match_query(query, fields)
            if not ok:
                continue
            enabled = bool(e.is_enabled())
            if not include_disabled and not enabled:
                continue
            r = e.rectangle()
            cx, cy = (r.left + r.right) // 2, (r.top + r.bottom) // 2
            matched.append({
                "name": fields["name"], "automation_id": fields["automation_id"],
                "control_type": fields["control_type"], "class_name": fields["class_name"],
                "rect": [r.left, r.top, r.right, r.bottom], "center": [cx, cy],
                "enabled": enabled, "visible": bool(e.is_visible()),
                "on_screen": 0 <= cx < sw and 0 <= cy < sh,
                "match_field": field, "exact": exact,
            })
        except Exception:
            continue
    return matched


def _glyph_text_runs(descendants):
    """把 Electron/Chromium 的「一字一节点」文本叶子合并成可读的 run。

    只在**零命中**时作为回退路径调用：读每个叶子的矩形比按名过滤贵得多，
    所以既加节点上限，也受 UIA 预算约束（超出即停，返回已合并的部分）。

    返回 ``(runs, meta)``；meta 记录「读了多少节点 / 合并出多少 run / 是否被预算截断」，
    让调用方能从返回体判断这是完整结果还是部分结果。
    """
    started = time.monotonic()
    glyphs: list[dict] = []
    truncated = False
    for e in descendants:
        if len(glyphs) >= UIA_GLYPH_MAX_NODES:
            truncated = True
            break
        if time.monotonic() - started > UIA_TIMEOUT_S:
            truncated = True
            break
        try:
            info = e.element_info
            name = (info.name or "").strip()
            if not name or len(name) > UIA_GLYPH_MAX_CHARS:
                continue
            if not is_text_like(info.control_type):
                continue
            r = e.rectangle()
            glyphs.append({
                "name": name, "control_type": info.control_type,
                "class_name": info.class_name or "", "automation_id": info.automation_id or "",
                "rect": [r.left, r.top, r.right, r.bottom],
            })
        except Exception:
            continue
    runs = merge_text_runs(glyphs, max_run_chars=UIA_GLYPH_MAX_CHARS)
    runs = [run for run in runs if run.get("merged")]
    meta = {
        "applied": True,
        "glyph_nodes": len(glyphs),
        "runs": len(runs),
        "truncated": truncated,
        "elapsed_ms": int((time.monotonic() - started) * 1000),
    }
    return runs, meta


def _collect_run_matches(runs, query, sw, sh):
    """把合并出的文本 run 按查询匹配成候选。

    命中的是 run 的一部分时，``rect``/``center`` 用**那一段**的几何（不是整段），
    这样 tap_element 会点在查询词自己身上，而不是长句的中点。
    """
    matched = []
    for run in runs:
        ok, _field, exact = _match_query(query, {"name": run["name"]})
        if not ok:
            continue
        span = find_span(run, query)
        span_rect = text_run_span_rect(run, *span) if span else None
        rect = list(span_rect) if span_rect else list(run["rect"])
        cx, cy = (rect[0] + rect[2]) // 2, (rect[1] + rect[3]) // 2
        matched.append({
            "name": run["name"], "automation_id": run.get("automation_id", ""),
            "control_type": run.get("control_type", ""), "class_name": run.get("class_name", ""),
            "rect": rect, "center": [cx, cy],
            "enabled": None, "visible": None,
            "on_screen": 0 <= cx < sw and 0 <= cy < sh,
            "match_field": "name", "exact": exact,
            "merged": True, "merged_from": run.get("merged_from"),
            "full_rect": list(run["rect"]),
            "glyph_span": list(span) if span else None,
        })
    return matched


@mcp.tool
@with_touch
def dump_ui(
    max_depth: Annotated[
        Optional[int],
        Field(description="UI tree max depth (1-10). Defaults to 4 if not specified.", ge=1, le=10),
    ] = None,
) -> dict:
    """Dump the UIA control tree for the current foreground window.

    Resolves the active window via win32gui.GetForegroundWindow() without
    requiring you to know the window title. Use inspect_window when you need
    to target a specific window by title substring.
    Note: max_depth is honored via pywinauto's print_control_identifiers(depth=).

    Returns {"ok": True, "window", "max_depth", "tree"} on success; on failure
    {"ok": False, "error", ...} — same structured contract as the other
    platforms' dump_ui (mac/android/ios), so agents can branch on `ok`.
    """
    import win32gui  # pywin32 (ships with pywinauto)
    try:
        hwnd = win32gui.GetForegroundWindow()
        title = win32gui.GetWindowText(hwnd)
        if not title:
            return {"ok": False, "error": "no foreground window detected"}
        cls = win32gui.GetClassName(hwnd)
        if _is_console_window(cls):
            return {"ok": False, "reason": "console_window", "error": _console_skip_message(cls)}
        win = Desktop(backend="uia").window(title_re=f".*{re.escape(title)}.*")
        win.wait("visible", timeout=3)
        tree = _dump_tree_budgeted(win, max_depth)
        return {"ok": True, "window": title,
                "max_depth": max_depth if max_depth is not None else 4, "tree": tree,
                "uia_budget_s": UIA_TIMEOUT_S}
    except UiaTimeout:
        return {"ok": False, "reason": "uia_timeout",
                "error": _uia_timeout_hint("dump_ui"),
                "hint": "narrow max_depth / use find_elements for a targeted lookup / take_screenshot",
                "uia_budget_s": UIA_TIMEOUT_S}
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


@mcp.tool
@with_touch
def find_elements(
    query: Annotated[str, Field(description="Case-insensitive substring matched against an element's name / automation-id / control-type / class-name (highest-priority field wins; exact match ranks first). e.g. 'Save', 'Submit'")],
    window_title: Annotated[Optional[str], Field(description="Restrict to the window whose title contains this; default = current foreground window")] = None,
    control_type: Annotated[Optional[str], Field(description="Pre-filter by UIA control type (e.g. 'Button', 'Edit', 'MenuItem', 'CheckBox') to narrow + speed up the search")] = None,
    include_disabled: Annotated[bool, Field(description="Include disabled elements (default: only enabled)")] = False,
    max_results: Annotated[int, Field(ge=1, le=100, description="Cap on returned candidates")] = 20,
) -> dict:
    """Locate UI elements in a window's UIA tree by a single query string.

    Element-located alternative to guessing coordinates off a screenshot: finds
    LIVE elements by accessibility attributes (resilient to layout/scroll/size
    changes) and returns ranked candidates with center coords. Prefer this +
    tap_element over screenshot+tap for native UI. NOTE: a browser's web page
    content is NOT exposed via UIA — for web / no-UIA-tree apps, fall back to
    vision_locate / vision_tap (像素级定位, if the vision capability is enabled)
    rather than guessing coords off a screenshot.
    """
    return _win_find_elements(query, window_title, control_type, include_disabled, max_results)


@mcp.tool
@with_touch
def tap_element(
    query: Annotated[str, Field(description="Element query (see find_elements). The best-ranked match is clicked.")],
    window_title: Annotated[Optional[str], Field(description="Restrict to this window; default = foreground")] = None,
    control_type: Annotated[Optional[str], Field(description="Pre-filter by UIA control type")] = None,
    nth: Annotated[Optional[int], Field(ge=0, description="Click the nth candidate (0 = first/best-ranked). Omit for auto (single/exact → click; multiple ambiguous → returns candidates). Pass an explicit nth after find_elements to disambiguate.")] = None,
    button: Annotated[str, Field(description="left / right / middle")] = "left",
    include_disabled: Annotated[bool, Field(description="Allow clicking disabled elements")] = False,
) -> dict:
    """Find an element by query and click its current center (element-located click).

    Resilient to layout changes vs hardcoded tap(x,y) since it locates the element
    live. On 'not_found' refine the query (use dump_ui to see real attributes);
    on 'ambiguous' pass a more specific query or an nth from find_elements; for
    browser web / no-UIA-tree content fall back to vision_tap (if enabled).
    """
    res = _win_find_elements(query, window_title, control_type, include_disabled, max_results=20)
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
    cx, cy = chosen["center"]
    merged_span = None
    if chosen.get("merged"):
        # 合并 run 里只命中一部分时，center 已经是「那一段」的几何（见 _collect_run_matches）；
        # 这里再算一次是为了把 span 一并回传，方便上层核对点的是不是查询词本身。
        span = chosen.get("glyph_span") or find_span(chosen, query)
        if span:
            span_rect = text_run_span_rect(chosen, *span)
            if span_rect:
                cx, cy = (span_rect[0] + span_rect[2]) // 2, (span_rect[1] + span_rect[3]) // 2
            merged_span = {"start": span[0], "end": span[1], "text": (chosen.get("name") or "")[span[0]:span[1]]}
    pyautogui.click(x=cx, y=cy, button=button)
    resp = {"ok": True, "action_type": "coordinate_click", "clicked_at": [cx, cy],
            "element": chosen, "total_matched": res["total_matched"]}
    if merged_span:
        resp["clicked_text_span"] = merged_span
        resp["note"] = ("element came from merged per-glyph text nodes; the click targeted "
                        "the matched characters, not the whole run")
    if "glyph_merge" in res:
        resp["glyph_merge"] = res["glyph_merge"]
    if not chosen["on_screen"]:
        resp["warning"] = "element_may_be_off_screen"
    return resp


@mcp.tool
@with_touch
def focus_window(
    title_substring: Annotated[str, Field(description="Window whose title contains this substring")],
) -> dict:
    """Bring a window to the foreground."""
    try:
        win = Desktop(backend="uia").window(title_re=f".*{title_substring}.*")
        win.set_focus()
        return {"ok": True, "title": win.window_text()}
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


# ============================================================
#                     MOUSE / KEYBOARD
# ============================================================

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
        png = _capture_in_tap_space()  # R1 合并 reconcile: 旧名 _capture_logical_png→单一原语; tap 空间 PNG, 画在 (x,y) 即真落点
        return Image(data=draw_crosshair(png, x, y), format="png")
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


@mcp.tool
@with_touch
def type_text(
    text: Annotated[str, Field(description="Text to type (Unicode-safe, IME-proof)")],
    interval: Annotated[float, Field(description="Per-char delay in seconds")] = 0.0,
) -> dict:
    """Type text at the focused control via KEYEVENTF_UNICODE (injects Unicode code
    points directly, bypassing keyboard layout AND IME).

    Root-fixes the Chinese-IME hijack where the old VK-based typewrite turned `/`
    into `、` (AgentHub #100 P2). Handles any Unicode incl. CJK; for very long/rich
    text paste_text (clipboard) is still preferable."""
    _send_unicode(text, interval=interval)
    return {"ok": True, "len": len(text)}


@mcp.tool
@with_touch
def paste_text(
    text: Annotated[str, Field(description="Any text including CJK / Unicode")],
) -> dict:
    """Type via clipboard + Ctrl+V (Unicode-safe)."""
    pyperclip.copy(text)
    pyautogui.hotkey("ctrl", "v")
    return {"ok": True, "len": len(text)}


@mcp.tool
@with_touch
def native_file_dialog_set_path(
    path: Annotated[str, Field(description="File to select, e.g. C:\\fleet\\cover.png")],
    dir_hint: Annotated[str, Field(
        description="Optional directory to switch to first (defaults to the path's own directory)")] = "",
    dialog_titles: Annotated[str, Field(
        description="Comma-separated substring list identifying the dialog title")] = "打开,Open",
    timeout: Annotated[int, Field(ge=1, le=25, description="Seconds to wait for the dialog to close")] = 10,
) -> dict:
    """Accept a native Windows file dialog by typing a directory, then a file name.

    **为什么需要**：网页上传按钮常弹系统「打开」对话框，它不在页面 DOM 里，
    `human_dom_set_file` 碰不到；靠截图猜坐标点缩略图也不稳。

    真机要点（2026-11-28，两条都是踩出来的）：
    1. **先 `Ctrl+A` 清空再输入** —— 否则文件名会拼接（`a.png` → `a.pnga.png`，报"找不到文件"）；
    2. **分两步：先目录、再文件名** —— 在"文件名"框里塞全路径，有的对话框直接报「文件名无效」
       （对话框通常已停在上次目录，文件名框只接受名字）。

    流程：聚焦对话框 → `Ctrl+A` + 目录 + Enter（切目录）→ `Ctrl+A` + 文件名 + Enter →
    轮询窗口消失（`timeout` 秒）。**不点击任何"打开/确定"按钮**，只用 Enter（等价于默认按钮）。

    失败原因（稳定枚举）：`dialog_not_found`（找不到标题匹配的窗口）/ `bad_request`（path 为空）/
    `still_open`（已输入但窗口未在 timeout 内消失，可能被"文件名无效"挡住）。

    返回 `{ok, dialog_title, dir, name, used_enter, waited_s}`；成功时窗口已关闭、文件已选中。
    """
    raw = (path or "").strip()
    if not raw:
        return {"ok": False, "reason": "bad_request", "error": "path 不能为空"}
    titles = [x.strip() for x in (dialog_titles or "").split(",") if x.strip()] or ["打开", "Open"]

    def _matches(title: str) -> bool:
        low = (title or "").lower()
        return any(s.lower() in low for s in titles)

    def _find_dialog():
        """先看**前台窗口**，再退回顶层窗口枚举。

        真机（2026-11-28）：文件对话框是 Chrome 的**模态子窗口**，`EnumWindows`（只列顶层）
        看不到它，而 `GetForegroundWindow()` 能拿到 ⇒ 只枚举顶层会误报 `dialog_not_found`。
        """
        try:
            fg = current_app()
            if _matches(str(fg.get("title") or "")):
                return {"title": fg.get("title"), "owner": fg.get("app"), "via": "foreground"}
        except Exception:
            pass
        try:
            wins = list_windows()
        except Exception:
            wins = []
        for w in wins or []:
            if _matches(str(w.get("title") or "")):
                return {"title": w.get("title"), "via": "top-level"}
        # 最高层仍没有：用 UIA 在桌面后代里找 Window/Dialog 控件（覆盖子窗口/模态框）
        try:
            from pywinauto import Desktop
            for win in Desktop(backend="uia").windows():
                title = win.window_text() or ""
                if _matches(title):
                    return {"title": title, "via": "uia-descendant"}
        except Exception:
            pass
        return None

    dialog = _find_dialog()
    if dialog is None:
        return {"ok": False, "reason": "dialog_not_found",
                "hint": f"前台没有标题含 {titles} 的窗口；先让它弹出来再调用（不自动点击触发按钮）",
                "checked_titles": titles}

    import ntpath          # 用 Windows 语义解析路径：确定性, 且能在非 Windows 上单测
    import time as _time
    directory = (dir_hint or "").strip() or (ntpath.dirname(raw) or "")
    name = ntpath.basename(raw)

    # 前台已经是它就不要再 set_focus（模态子窗口 set_focus 常失败，且会抢走文件名的选中态）
    if dialog.get("via") != "foreground":
        try:
            focus_window(dialog.get("title") or titles[0])
        except Exception:
            pass

    steps = []
    def _clear_and_type(text: str) -> None:
        press_key("ctrl+a")
        paste_text(text)
        steps.append({"typed": text})

    if directory:
        _clear_and_type(directory)
        press_key("enter")
        _time.sleep(0.6)                 # 让对话框完成目录切换
    _clear_and_type(name)
    press_key("enter")
    steps.append({"enter": True})

    waited = 0.0
    while waited < float(timeout):
        _time.sleep(0.3)
        waited += 0.3
        if _find_dialog() is None:
            return {"ok": True, "dialog_title": dialog.get("title") or "", "found_via": dialog.get("via"),
                    "dir": directory, "name": name, "used_enter": True,
                    "waited_s": round(waited, 1), "steps": steps}
    return {"ok": False, "reason": "still_open",
            "dialog_title": dialog.get("title") or "", "found_via": dialog.get("via"),
            "dir": directory, "name": name, "waited_s": round(waited, 1),
            "steps": steps,
            "hint": "窗口未关闭：多半是文件名被拒（试试只给文件名，或先 dir_hint 切目录）；"
                    "若对话框已选好文件只是没关，用 press_key enter 再试一次"}


@mcp.tool
@with_touch
def press_key(
    keys: Annotated[
        str,
        Field(description="Single key or combo, e.g. 'enter' / 'ctrl+s' / 'alt+f4' / 'win+d'"),
    ],
) -> dict:
    """Press a key or key combination."""
    parts = [k.strip() for k in keys.split("+")]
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
    target: Annotated[str, Field(description="Executable path or PATH-resolvable command")],
    args: Annotated[Optional[list[str]], Field(description="Command-line arguments")] = None,
) -> dict:
    """Launch a Windows application; return its PID."""
    cmd = [target, *(args or [])]
    p = subprocess.Popen(cmd, shell=False)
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
def terminate_app(
    target: Annotated[
        str,
        Field(description="Process name (e.g. 'notepad.exe') or executable path substring to match. "
                          "Short or generic substrings can over-match unintended processes; prefer the full process name."),
    ],
) -> dict:
    """Terminate all processes matching the given name or executable path.

    Enumerates running processes via psutil and kills every match. Use
    kill_process(pid) for precise single-process termination by PID.
    Returns a summary of how many processes were terminated.
    """
    target_lower = target.lower()
    terminated: list[dict] = []
    errors: list[dict] = []
    for p in psutil.process_iter(["pid", "name", "exe"]):
        try:
            info = p.info
            name = info.get("name") or ""
            exe = info.get("exe") or ""
            if target_lower in name.lower() or target_lower in exe.lower():
                p.kill()
                terminated.append({"pid": info["pid"], "name": name, "exe": exe})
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
    script: Annotated[str, Field(description="PowerShell script content")],
    timeout: Annotated[int, Field(ge=1, le=25, description=f"Hard-capped to {_FASTMCP_DEADLINE_SAFE_SECONDS}s — fastmcp transport dies past ~30s. Use start_process for longer jobs.")] = 25,
) -> dict:
    """Execute a shell script (PowerShell); return stdout / stderr / exit code. Max 25s — see start_process for longer jobs."""
    return _run_with_clamp(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
        requested_timeout=timeout,
    )


# ============================================================
#                LONG-RUNNING PROCESS SESSIONS
# ============================================================

@mcp.tool
@with_touch
def start_process(
    command: Annotated[str, Field(description="Command line to execute")],
    shell: Annotated[
        str,
        Field(description="powershell / cmd / pwsh / direct (no shell)"),
    ] = "powershell",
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
    """Send a line of input to a running process's stdin (e.g. interactive REPL, prompt response)."""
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
def clipboard_set_html(
    content: Annotated[str, Field(description="HTML fragment to put on the clipboard (rich text, keeps headings/spacing)")],
    source_url: Annotated[str, Field(description="Optional SourceURL recorded in the CF_HTML header")] = "",
    attempts: Annotated[int, Field(ge=1, le=5, description="Retry rounds when the clipboard is held by another process")] = 1,
    verify: Annotated[bool, Field(description="Read the clipboard back and require it to match before reporting ok")] = True,
) -> dict:
    """Put **rich HTML** on the clipboard as the single `HTML Format` entry.

    Pasting HTML (not plain text) is what keeps heading `border-left`, paragraph
    spacing and inline styles alive in rich editors (e.g. the WeChat article
    editor). Only the `HTML Format` entry is written — adding CF_TEXT makes some
    editors fall back to the plain-text branch, which is the failure mode this
    tool exists to avoid.

    `verify=True` (default) reads the clipboard back and compares: byte-equal →
    fragment-equal → invariants (markers present, CJK preserved, no U+FFFD).
    **A failed read-back returns ok=false** — better to fail than to leave a bad
    clipboard behind. The response carries `formats` (what actually landed) and
    `readback` (which comparison passed).

    The clipboard is a global singleton: two agents writing at once will fight.
    Treat it as exclusive while you write and paste; do not call `paste_text`
    concurrently.
    """
    payload = _cf_html.build_cf_html(content, source_url)
    written = _clipboard.set_clipboard_html(payload, attempts=attempts)
    if not written.get("ok"):
        return {"ok": False, "reason": written.get("reason"),
                "attempts": written.get("attempts", 0),
                "attempts_detail": written.get("attempts_detail", []),
                "bytes": len(payload)}
    result = {"ok": True, "bytes": len(payload), "attempts": written.get("attempts", 1)}
    if not verify:
        result["verified"] = False
        return result
    read = _clipboard.read_clipboard_html()
    if not read.get("ok"):
        return {"ok": False, "reason": "readback_unavailable",
                "readback_reason": read.get("reason"),
                "bytes": len(payload), "formats": read.get("formats", [])}
    matched, how = _cf_html.readback_ok(payload, read.get("data") or b"")
    formats = read.get("formats", [])
    result.update({
        "verified": matched,
        "readback": how,
        "formats": formats,
        "only_html_format": formats == [_cf_html.CLIPBOARD_FORMAT],
    })
    if not matched:
        result["ok"] = False
        result["reason"] = "readback_failed"
        result["hint"] = ("clipboard content did not survive the round trip; "
                          "do not paste it — retry once, then fall back to human_dom_fill")
    return result


@mcp.tool
@with_touch
def file_put(
    path: Annotated[str, Field(description="Absolute path to write (parent dirs are created)")],
    content_b64: Annotated[str, Field(description="File bytes, base64-encoded (max 4 MiB raw)")],
    follow_symlinks: Annotated[bool, Field(description="Allow writing through a symlink/junction (default: refuse)")] = False,
) -> dict:
    """Write **binary** bytes atomically and return sha256 for reconciliation.

    Text goes through `write_file`; this is for images / HTML / any payload that
    must not be re-encoded. Limit is 4 MiB of raw bytes — over that it fails with
    `file_too_large` instead of truncating. Refuses to write through symlinks or
    Windows junctions unless `follow_symlinks=True` (reason
    `symlink_not_allowed` + the offending component in `real_path`).
    Returns {ok, path, bytes, sha256}.
    """
    import base64 as _b64
    import re as _re
    # 容忍换行/空白：标准编码器常按 76 列折行，直接 validate=True 会误判成坏输入。
    compact = _re.sub(r"\s+", "", content_b64 or "")
    try:
        data = _b64.b64decode(compact, validate=True)
    except Exception:
        return {"ok": False, "reason": "invalid_base64",
                "hint": "content_b64 must be standard base64 (padding included)"}
    return _fsops.put_bytes(path, data, follow_symlinks=follow_symlinks)


@mcp.tool
@with_touch
def file_get(
    path: Annotated[str, Field(description="Absolute path to read")],
) -> dict:
    """Read **binary** bytes back as base64, with sha256 + mtime for reconciliation.

    Returns {ok, path, bytes, sha256, mtime, content_b64}. Over 4 MiB it fails with
    `file_too_large` (never returns truncated data). A directory gives
    `is_directory`, a missing path gives `not_found` — different reasons so the
    caller can branch instead of guessing.
    """
    return _fsops.get_bytes(path)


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
    """Foreground app on the Windows host."""
    import win32gui, win32process  # pywin32 (ships with pywinauto)
    hwnd = win32gui.GetForegroundWindow()
    title = win32gui.GetWindowText(hwnd)
    _, pid = win32process.GetWindowThreadProcessId(hwnd)
    try:
        name = psutil.Process(pid).name()
    except Exception:
        name = None
    return {"app": name, "title": title, "pid": pid}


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
#                  CAPABILITY MODULE FRAMEWORK
# ============================================================
# core tools (above) stay inline — registered the normal way (zero behavior
# change). The registry adds list_capabilities() and registers optional
# capability modules (browser, ...) when enabled in config. Static registration
# at import → the client defers tool schemas (design §1), no upfront token cost.
_PLATFORM_DIR = Path(__file__).resolve().parent.parent      # platforms/windows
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
# 截图统一走 _capture_in_tap_space(上文单一原语), 保证 vision 看到的空间 == take_screenshot 空间。
def _os_tap(x: int, y: int) -> None:
    pyautogui.click(x=x, y=y)


def _os_move(x: int, y: int) -> None:
    """把真实鼠标移到坐标（hover-first 用：CSS :hover 只认真实指针）。"""
    pyautogui.moveTo(x, y)


def _os_fill(s: str) -> None:
    """聚焦后填充: 全选 + 剪贴板粘贴(支持中文, 覆盖原内容)。win 用 Ctrl(非 Cmd)。"""
    pyautogui.hotkey("ctrl", "a")
    pyperclip.copy(s)
    pyautogui.hotkey("ctrl", "v")


# 桥端口在 server 启动时一次确定(随 --port 派生 / --dom-bridge-port 覆盖 / 持久值复用),
# 必须在 _cap_registry.setup() 之前算好——human_dom_status 工具在 register() 时就把
# bridge_port 捕获进闭包(_human_dom.py),晚于 setup 再改来不及了。所以在【模块导入期】
# 解析一次 args(取 --port/--dom-bridge-port);main() 复用同一份(serve(args=_server_args)
# + run_bridge_loopback(port=_bridge_port)),不二次 parse。
# 注:本模块也被 server 测试以 `import win_device_mcp` 形式导入(此时 sys.argv 是 pytest 的),
# 故 parse 失败(SystemExit/未知参数)退回纯默认端口,保证导入期 floor check 不被打断。
try:
    _server_args = parse_server_args(prog="agent-fleet-win", default_port=8766)
except SystemExit:
    _server_args = parse_server_args(prog="agent-fleet-win", default_port=8766, argv=[])
_bridge_port = resolve_bridge_port(_server_args.port, override=_server_args.dom_bridge_port)

_dom_bridge = DomBridge(token="")   # v1: 127.0.0.1-only, 暂无 WS token
# ============================================================
#                  WAIT ON DEVICE (no blind sleeps)
# ============================================================

@mcp.tool
@with_touch
def wait_for(
    kind: Annotated[str, Field(
        description=("What to wait for: 'window' | 'text' | 'foreground'. Any of them also "
                     "accepts a '_gone' suffix to wait until it disappears."))],
    target: Annotated[str, Field(description="Window-title substring, UIA element query, or foreground-title substring")] = "",
    timeout_ms: Annotated[int, Field(ge=0, le=60000, description="Total budget in ms (max 60000)")] = 10000,
    interval_ms: Annotated[int, Field(ge=20, le=2000, description="Poll interval in ms")] = 200,
    window_title: Annotated[Optional[str], Field(description="For kind='text': scope the UIA search to this window")] = None,
) -> dict:
    """Wait **on the device** until a condition holds — instead of sleeping blindly.

    Kinds:
      * ``window``     — any visible top-level window whose title contains `target`
        (cheap: Win32 EnumWindows, no UIA);
      * ``foreground`` — the current foreground window's title contains `target`;
      * ``text``       — a UIA element matching `target` exists (optionally scoped by
        `window_title`); this walks the accessibility tree, so keep the budget sane.

    Any kind also accepts a ``_gone`` suffix (``window_gone`` / ``foreground_gone`` /
    ``text_gone``) meaning "wait until it disappears" — e.g. confirming a file dialog
    closed before the next action.

    Returns ``{ok, matched, elapsed_ms, attempts, detail?}`` on success and
    ``{ok:false, reason:"timeout", elapsed_ms, attempts, failed_probes}`` on expiry.
    `reason` is ``"timeout"`` when probes ran fine but the condition never held, and
    ``"probe_failed"`` when **every** probe raised (the condition was never actually
    evaluated — check `last_error` / raise the probe budget). A timeout is a **normal
    answer**, not an error: branch on `ok` and pick a fallback.
    Polling errors (e.g. a window being recreated) don't abort the wait; the last one
    is reported as `last_error`.
    """
    kind_norm = (kind or "").strip().lower()
    want_gone = kind_norm.endswith("_gone")
    base_kind = kind_norm[:-5] if want_gone else kind_norm
    allowed = ("window", "text", "foreground")
    if base_kind not in allowed:
        return {"ok": False, "reason": "invalid_kind",
                "allowed_kinds": list(allowed) + [f"{k}_gone" for k in allowed]}
    needle = (target or "").strip()
    if not needle:
        return {"ok": False, "reason": "missing_target", "hint": "pass the title substring / element query in `target`"}

    def _probe_window():
        import win32gui
        hits: list[dict] = []

        def _cb(hwnd, _param):
            try:
                if not win32gui.IsWindowVisible(hwnd):
                    return True
                title = win32gui.GetWindowText(hwnd)
                if title and needle.lower() in title.lower():
                    hits.append({"title": title, "hwnd": int(hwnd)})
            except Exception:
                pass
            return True

        win32gui.EnumWindows(_cb, None)
        return bool(hits), {"matches": hits[:5], "count": len(hits)}

    def _probe_foreground():
        import win32gui
        hwnd = win32gui.GetForegroundWindow()
        title = win32gui.GetWindowText(hwnd) if hwnd else ""
        return (needle.lower() in (title or "").lower()), {"title": title, "hwnd": int(hwnd or 0)}

    def _probe_text():
        # 单次探测吃满 8s 预算的话，10s 的等待只能采样 1-2 次 —— 与"轮询"的意图相反。
        # 等待场景改用更小的单次预算，让同一个总预算里能采到更多样本。
        res = _win_find_elements(needle, window_title, None, False, 5,
                                 budget_s=min(UIA_TIMEOUT_S, WAIT_PROBE_BUDGET_S))
        if not res.get("ok"):
            raise RuntimeError(f"find_elements failed: {res.get('reason') or res.get('error')}")
        count = int(res.get("total_matched") or 0)
        return count > 0, {"count": count, "elements": (res.get("elements") or [])[:3]}

    probe = {"window": _probe_window, "foreground": _probe_foreground, "text": _probe_text}[base_kind]
    if want_gone:                     # 等它消失（例如文件对话框用完要确认已关闭）
        probe = _wait.negate_probe(probe)
    result = _wait.wait_until(probe, timeout_s=timeout_ms / 1000.0, interval_s=interval_ms / 1000.0)
    result["kind"] = kind_norm
    result["target"] = needle
    return result


# ============================================================
#                  BATCHED ACTIONS (turn reduction)
# ============================================================

#: Tools allowed inside `run_actions`. Deliberately an explicit allowlist:
#: no reflection, no recursion (run_actions is not in it), and nothing that
#: would make a batch unreviewable (shell / process / terminate are excluded).
_BATCH_ALLOWLIST = (
    "tap", "swipe", "move_mouse", "type_text", "paste_text", "press_key",
    "tap_element", "find_elements", "focus_window", "launch_app",
    "clipboard_set_html", "file_put", "get_screen_size", "hover_preview",
    "wait_for",
)
# 刻意不含 `file_get`：它会把最多 4 MiB 的 base64 塞进**一个**批量响应里，
# 既撑爆上下文又掩盖其它步的结果 —— 取字节应当是一次单独、有意识的调用。


def _batch_registry() -> dict:
    """name → callable for the allowlisted tools (unwrapping FastMCP's wrapper)."""
    registry = {}
    for name in _BATCH_ALLOWLIST:
        obj = globals().get(name)
        fn = getattr(obj, "fn", obj)
        if callable(fn):
            registry[name] = fn
    return registry


@mcp.tool
@with_touch
def run_actions(
    steps: Annotated[list[dict], Field(description="Ordered steps: [{tool, args?, sleep_ms?}, …] (max 25)")],
    stop_on_error: Annotated[bool, Field(description="Stop at the first failed step (default). false keeps going and reports each")] = True,
    delay_ms: Annotated[int, Field(ge=0, le=5000, description="Fixed pause between steps (ms)")] = 0,
) -> dict:
    """Run several device actions in **one** call (fewer round-trips, less state drift).

    Each step is `{"tool": "<name>", "args": {...}, "sleep_ms": 0}`. Only an explicit
    allowlist is accepted (`tap`, `tap_element`, `type_text`, `paste_text`, `press_key`,
    `swipe`, `move_mouse`, `focus_window`, `launch_app`, `clipboard_set_html`,
    `file_put`, `get_screen_size`, `hover_preview`, `find_elements`, `wait_for`) —
    shell / process / terminate tools are intentionally **not** batchable.
    `run_actions` itself is not allowed (no recursion).

    Validation is all-or-nothing: a typo in step 6 rejects the whole batch before
    anything runs, so you never end up half-executed. With `stop_on_error=True`
    the first failure stops the batch and later steps are reported as `skipped`;
    a step that raises is recorded as `status:"error"` and does not abort the call.

    Returns `{ok, completed, total, steps:[{index, tool, status, elapsed_ms, result?}],
    failed_at?, failed_tool?}`. Binary results (screenshots) are summarised, never
    dumped into JSON.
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
_cap_registry.add(CoreCapability(skill="using-win"))
_cap_registry.add(AgentBrowserCapability())
_cap_registry.add(HumanBrowserCapability(bridge_port=_bridge_port, maximize_fn=foreground_chrome_window_for_udd, bridge=_dom_bridge))  # auto-bake human_dom 副本 + 起窗后 Win32 置前(activate 二态: 激活/非激活最大化)
_cap_registry.add(VisionCapability(capture_fn=_capture_in_tap_space, tap_fn=_os_tap))
_cap_registry.add(HumanDomCapability(_dom_bridge, tap_fn=_os_tap, fill_fn=_os_fill, bridge_port=_bridge_port, move_fn=_os_move))
_cap_registry.add(DevtoolsCapability())  # CDP 直连原语（opt-in：需在 [capabilities].enabled 里加 devtools）
_cap_registry.setup(mcp, _enabled_caps)


# ============================================================

def main() -> None:
    """Console entry point.

    Line-buffer stdio first so log redirection (`python win_device_mcp.py > log
    2>&1` from launchers / Task Scheduler / a parent process such as AgentHub
    desktop) flushes in real time instead of waiting for server exit.

    Bind/port/auth come from --host / --port / --token (env fallbacks
    FLEET_HOST / FLEET_PORT / FLEET_AUTH_TOKEN), resolved in _server_runtime:

      - default host stays 0.0.0.0 (Windows Firewall scoped to the Tailscale IP
        range gates access); pass --host 127.0.0.1 for loopback-only.
      - default port 8766; a parent can pass a free port to dodge a busy one.
      - --token enables a shared-secret bearer gate on every request except
        GET /health (the liveness probe a parent uses before routing traffic).

    Transport: streamable-http (FastMCP's "http" alias). Migrated from SSE in
    v0.2.x; SSE long-lived event channels timed out at middleboxes during long
    tool calls (>60s) and every subsequent call hit -32602 with a stale
    session_id. streamable-http is per-request and auto-reconnects.

    Endpoint: http://<host>:<port>/mcp  (was /sse)
    """
    run_bridge_loopback(_dom_bridge, host="127.0.0.1", port=_bridge_port)
    print(f"[human_dom] bridge on 127.0.0.1:{_bridge_port}", file=sys.stderr)
    # 工具审计与租约门并列挂载：只记 工具名/耗时/成败，不记参数
    mcp.add_middleware(ToolAuditLog())
    mcp.add_middleware(LeaseGate(_state_registry, serial_for=lambda _ctx, _args: _SERIAL))
    _server_runtime.serve(mcp, prog="agent-fleet-win", default_port=8766, args=_server_args)


if __name__ == "__main__":
    main()
