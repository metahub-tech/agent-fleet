#!/usr/bin/env python3
"""MCP 设备服务监测面板（Windows 设备侧，独立进程/独立计划任务）。

为什么是独立进程：面板要能"重启 MCP 服务"，如果它住在 MCP 进程里，重启时页面自己先死了
（返回还没发出去）；而且服务挂了面板也跟着不可用，正好在最需要它的时候失联。

提供：
  GET  /                              看板（自动刷新）
  GET  /api/status?token=…            只读状态 JSON
  POST /api/action?token=…&name=…     start | stop | restart（detached 执行，立即返回）

鉴权：token 从 `--token-file`（默认 ~/.fleet/dashboard-token.txt）读，不存在就自动生成。
      局域网访问必须带 token（重启/停止等于远程改这台机器的服务状态）。

安全边界：
  · 只执行固定命令（scheduled task 的 start/stop），不接受任意命令行；
  · action 名白名单校验，其它一律 400；
  · `stop` 需要 `&confirm=yes`（防误点）。
"""
from __future__ import annotations

import argparse
import json
import os
import secrets
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

TASK_NAME = os.environ.get("FLEET_SERVICE_TASK", "MCP-WinDevice")

#: Windows：从无控制台进程（pythonw）spawn 子进程时不要弹控制台窗口。
#: 真机事故（2026-12-01：屏幕上"一直不停弹 cmd 黑窗口"）：面板每 3–9 秒调一次
#: powershell/git，每次都新建控制台 ⇒ 用户看到持续闪窗。
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
MCP_PORT = int(os.environ.get("FLEET_SERVICE_PORT", "8766"))
AUDIT = Path(os.path.expanduser(os.environ.get("FLEET_TOOL_AUDIT_PATH",
                                               "~/.agent-fleet/tool-audit.jsonl")))
ACTIONS = ("start", "stop", "restart")
START_TS = time.time()


# ── 纯逻辑（可单测）───────────────────────────────────────────────────────
def load_or_create_token(path: Path) -> str:
    """读 token；不存在则生成 32 hex 并写入（仅本机用户可读）。"""
    try:
        t = path.read_text(encoding="utf-8").strip()
        if t:
            return t
    except Exception:
        pass
    t = secrets.token_hex(16)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(t + "\n", encoding="utf-8")
    try:
        os.chmod(path, 0o600)
    except Exception:
        pass
    return t


def check_token(given: str, expected: str) -> bool:
    """常量时间比较，避免长度/前缀侧信道。"""
    return bool(given) and bool(expected) and secrets.compare_digest(given, expected)


def valid_action(name: str) -> bool:
    return (name or "").strip().lower() in ACTIONS


def needs_confirm(name: str) -> bool:
    return (name or "").strip().lower() == "stop"


def tail_audit(n: int = 5) -> list[dict]:
    """读审计文件最后 n 行（坏行跳过）。文件不存在 → 空列表，不抛。"""
    try:
        lines = AUDIT.read_text(encoding="utf-8", errors="replace").splitlines()[-n:]
    except Exception:
        return []
    out = []
    for line in lines:
        try:
            out.append(json.loads(line))
        except Exception:
            continue
    return out


def _ps(cmd: str, timeout: float = 6.0) -> str:
    """跑一条 PowerShell 并返回 stdout（失败返回空串，绝不抛）。"""
    try:
        p = subprocess.run(["powershell", "-NoProfile", "-Command", cmd],
                           capture_output=True, text=True, timeout=timeout,
                           creationflags=_NO_WINDOW)
        return (p.stdout or "").strip()
    except Exception:
        return ""


def task_state(task: str = TASK_NAME) -> dict:
    """计划任务状态：{'state': 'Running'|'Ready'|…, 'available': bool}。"""
    out = _ps(f'(Get-ScheduledTask -TaskName "{task}" -ErrorAction SilentlyContinue).State')
    state = out.strip() if out else ""
    return {"state": state or "unknown", "available": bool(state)}


def listening_pid(port: int = MCP_PORT) -> int | None:
    """谁在监听该端口（先 psutil，退回 netstat 解析）。"""
    try:
        import psutil
        for c in psutil.net_connections(kind="tcp"):
            if c.status == psutil.CONN_LISTEN and c.laddr and c.laddr.port == port:
                return c.pid
    except Exception:
        pass
    out = _ps(f'(Get-NetTCPConnection -LocalPort {port} -State Listen '
              f'-ErrorAction SilentlyContinue).OwningProcess')
    for token in (out or "").split():
        if token.isdigit():
            return int(token)
    return None


def mcp_health(port: int = MCP_PORT, timeout: float = 2.0) -> dict:
    """MCP 的 /health（只读、短超时）。"""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/health",
                                    timeout=timeout) as r:
            return {"ok": r.status == 200, "status": r.status,
                    "body": (r.read(200) or b"").decode("utf-8", "replace")}
    except urllib.error.URLError as e:
        return {"ok": False, "error": f"URLError: {e.reason}"}
    except Exception as e:  # noqa: BLE001 - 面板永远不因为探活失败而崩
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


def _descendant_pids(root_pid: int) -> set[int]:
    """root_pid 的全部子孙进程（psutil 不可用则只含自身）。"""
    try:
        import psutil
        root = psutil.Process(root_pid)
        return {p.pid for p in root.children(recursive=True)} | {root_pid}
    except Exception:
        return {root_pid}


def console_windows(own_pid: int | None = None) -> dict:
    """统计**可见的控制台窗口**数量（弹窗回归探针）。

    为什么需要：面板曾在 pythonw 里每 3–9 秒 spawn powershell/git，子进程各建一个控制台，
    用户看到"一直不停弹 cmd 黑窗"。加 `CREATE_NO_WINDOW` 后消失，但**靠人眼盯屏幕不可靠**。

    口径：默认只算**本面板进程树内**的控制台窗口（`count`）——用户自己的终端、别的 agent 的
    控制台都不该让这里报警；`machine_count` 另给全机数量供参考。
    非 Windows / 权限不足 → `count=None`（不误报）。
    """
    if os.name != "nt":
        return {"count": None, "reason": "not_windows"}
    try:
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.windll.user32
        classes = ("ConsoleWindowClass", "CASCADIA_HOSTING_WINDOW_CLASS",
                   "conhost", "PseudoConsoleWindow")
        mine = _descendant_pids(own_pid or os.getpid())
        all_hits, my_hits = [], []

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def _cb(hwnd, _lparam):
            try:
                if not user32.IsWindowVisible(hwnd):
                    return True
                buf = ctypes.create_unicode_buffer(256)
                user32.GetClassNameW(hwnd, buf, 256)
                name = buf.value or ""
                if not any(c.lower() in name.lower() for c in classes):
                    return True
                tb = ctypes.create_unicode_buffer(256)
                user32.GetWindowTextW(hwnd, tb, 256)
                pid = wintypes.DWORD(0)
                user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                item = {"class": name, "title": tb.value or "", "pid": int(pid.value)}
                all_hits.append(item)
                if int(pid.value) in mine:
                    my_hits.append(item)
            except Exception:
                pass
            return True

        user32.EnumWindows(_cb, 0)
        return {"count": len(my_hits), "windows": my_hits[:5],
                "machine_count": len(all_hits)}
    except Exception as e:  # noqa: BLE001
        return {"count": None, "reason": f"{type(e).__name__}: {e}"}


def build_info(repo: str | None = None) -> dict:
    """git 短 HEAD + dirty（失败返回 unknown，不影响面板）。"""
    repo = repo or os.environ.get("FLEET_REPO", r"C:\Users\qjl\agent-fleet")
    try:
        p = subprocess.run(["git", "-C", repo, "rev-parse", "--short", "HEAD"],
                           capture_output=True, text=True, timeout=5,
                           creationflags=_NO_WINDOW)
        head = (p.stdout or "").strip() or "unknown"
    except Exception:
        head = "unknown"
    return {"head": head}


def run_action(name: str, task: str = TASK_NAME, timeout: float = 20.0) -> dict:
    """同步执行 start/stop/restart，返回命令结果（面板与 MCP 是**不同进程/不同任务**）。

    为什么不用 `Start-Process` 再 detach：真机验证过——`-ArgumentList` 拼数组时引号会被吞，
    命令根本没执行，但接口仍返回 ok（假绿）。面板是独立计划任务，直接同步执行不会伤到自己；
    restart 的 "停 2 秒再启" 最多让这次 HTTP 请求慢几秒。
    """
    name = (name or "").lower()
    if name == "start":
        body = f'Start-ScheduledTask -TaskName "{task}"'
    elif name == "stop":
        body = f'Stop-ScheduledTask -TaskName "{task}"'
    else:  # restart
        body = (f'Stop-ScheduledTask -TaskName "{task}"; Start-Sleep 2; '
                f'Start-ScheduledTask -TaskName "{task}"')
    try:
        p = subprocess.run(["powershell", "-NoProfile", "-Command", body],
                           capture_output=True, text=True, timeout=timeout,
                           creationflags=_NO_WINDOW)
        ok = p.returncode == 0
        return {"ok": ok, "requested": name, "returncode": p.returncode,
                "stdout": (p.stdout or "").strip()[:500],
                "stderr": (p.stderr or "").strip()[:500]}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "reason": "exec_failed", "error": f"{type(e).__name__}: {e}"}


_CACHE: dict[str, tuple[float, object]] = {}


def cached(key: str, ttl: float, fn):
    """TTL 缓存：轮询页每 3s 拉一次，而 PowerShell/psutil/git 单次要 1–3s。

    不缓存的话每次刷新都要串行跑 3–4 个子进程，接口能到 5–8s，页面看起来"时好时坏"
    （轮询端 5s 超时就以为面板挂了）。缓存后状态最多滞后 ttl 秒，但页面稳定。
    """
    ts, val = _CACHE.get(key, (0.0, None))
    if val is not None and (time.time() - ts) < ttl:
        return val
    val = fn()
    _CACHE[key] = (time.time(), val)
    return val


_SNAPSHOT: dict = {}
_SNAPSHOT_LOCK = threading.Lock()


def refresh_snapshot(full: bool = True) -> dict:
    """刷新状态快照（后台线程用）。`full=False` 时跳过最慢的计划任务查询。"""
    snap = {
        "ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "dashboard": {"pid": os.getpid(), "uptime_s": round(time.time() - START_TS, 1)},
        "listen_pid": listening_pid(),
        "health": mcp_health(),
        "build": cached("build", 30.0, build_info),
        "audit_tail": tail_audit(5),
        # 弹窗回归探针：>0 说明又从无控制台宿主 spawn 了控制台程序（详见 console_windows 注释）
        "console_windows": cached("console", 5.0, lambda: console_windows(os.getpid())),
    }
    if full:
        snap["task"] = task_state()
    else:
        with _SNAPSHOT_LOCK:
            snap["task"] = _SNAPSHOT.get("task") or task_state()
    with _SNAPSHOT_LOCK:
        _SNAPSHOT.clear()
        _SNAPSHOT.update(snap)
    return snap


def _refresh_loop(interval: float = 3.0) -> None:
    """后台持续刷新：接口只读快照，避免"每次刷新串行跑 4 个子进程"造成 3–8s 毛刺。"""
    n = 0
    while True:
        try:
            refresh_snapshot(full=(n % 3 == 0))   # 计划任务每 ~9s 查一次（最慢）
        except Exception:
            pass
        n += 1
        time.sleep(interval)


def status_payload() -> dict:
    with _SNAPSHOT_LOCK:
        snap = dict(_SNAPSHOT)
    if not snap:
        return refresh_snapshot()
    snap["ts"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    snap["dashboard"] = {"pid": os.getpid(),
                         "uptime_s": round(time.time() - START_TS, 1)}
    return snap


# ── HTTP ────────────────────────────────────────────────────────────────
PAGE = """<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<title>MCP 服务监测 · __HOST__</title>
<style>
:root{color-scheme:dark}
body{font:14px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif;margin:0;background:#0f1115;color:#e6e6e6}
header{padding:14px 20px;background:#151922;border-bottom:1px solid #232a36;display:flex;gap:16px;align-items:center}
h1{font-size:15px;margin:0;font-weight:600;letter-spacing:.3px}
.wrap{display:grid;grid-template-columns:repeat(auto-fit,minmax(280px,1fr));gap:14px;padding:18px}
.card{background:#151922;border:1px solid #232a36;border-radius:10px;padding:14px 16px}
.card h2{font-size:12px;margin:0 0 10px;color:#8b96a8;font-weight:600;letter-spacing:.6px;text-transform:uppercase}
.big{font-size:22px;font-weight:650}
.ok{color:#3ddc97}.bad{color:#ff6b6b}.warn{color:#ffd166}.dim{color:#8b96a8}
button{font:inherit;padding:7px 14px;border-radius:8px;border:1px solid #2c3546;background:#1d2430;color:#e6e6e6;cursor:pointer}
button:hover{background:#263041}
button.danger{border-color:#5a2a2a;color:#ffb3b3}
pre{margin:0;white-space:pre-wrap;word-break:break-all;font-size:12px;color:#c7d0dd}
table{width:100%;border-collapse:collapse;font-size:12px}
td{padding:3px 0;vertical-align:top}td:first-child{color:#8b96a8;width:38%}
#msg{margin-left:auto;font-size:12px}
</style></head><body>
<header><h1>MCP 服务监测</h1><span class="dim" id="host">__HOST__</span>
  <span id="msg"></span>
  <button onclick="act('start')">启动</button>
  <button onclick="act('restart')">重启</button>
  <button class="danger" onclick="act('stop',true)">停止</button>
</header>
<div class="wrap">
  <div class="card"><h2>计划任务</h2><div class="big" id="task">…</div><div class="dim" id="task2"></div></div>
  <div class="card"><h2>MCP /health</h2><div class="big" id="health">…</div><div class="dim" id="health2"></div></div>
  <div class="card"><h2>监听进程</h2><div class="big" id="pid">…</div><div class="dim" id="uptime"></div></div>
  <div class="card"><h2>构建版本</h2><div class="big" id="build">…</div><div class="dim">git 短 HEAD</div></div>
  <div class="card"><h2>可见控制台窗口</h2><div class="big" id="cwin">…</div><div class="dim" id="cwin2">面板进程树内应为 0；&gt;0 说明又在弹黑窗</div></div>
  <div class="card" style="grid-column:1/-1"><h2>审计尾行（最近 5 条工具调用）</h2><pre id="audit">…</pre></div>
  <div class="card" style="grid-column:1/-1"><h2>原始状态</h2><pre id="raw">…</pre></div>
</div>
<script>
const TOKEN = __TOKEN__;
const q = (o) => new URLSearchParams(o);
async function refresh(){
  try{
    const r = await fetch('/api/status?token='+encodeURIComponent(TOKEN), {cache:'no-store'});
    const d = await r.json();
    const t = d.task||{}, h = d.health||{};
    el('task', t.state||'unknown', t.state==='Running'?'ok':'bad');
    el('task2', t.available? '任务已注册':'任务不可见（权限或名称不对）');
    el('health', h.ok?'ok':'down', h.ok?'ok':'bad');
    el('health2', h.ok? ('HTTP '+(h.body||'')) : (h.error||''));
    el('pid', d.listen_pid? ('pid '+d.listen_pid) : '未监听', d.listen_pid?'ok':'bad');
    el('uptime', 'panel pid '+d.dashboard.pid+' · 运行 '+d.dashboard.uptime_s+'s');
    el('build', (d.build||{}).head||'unknown');
    const cw = d.console_windows||{};
    if(cw.count === null || cw.count === undefined){ el('cwin','n/a','dim'); el('cwin2', cw.reason||''); }
    else { el('cwin', String(cw.count), cw.count>0?'bad':'ok');
           el('cwin2', cw.count>0 ? ('窗口: '+((cw.windows||[]).map(w=>w.class).join(', ')||'?'))
                                 : ('正常（全机 '+(cw.machine_count ?? '?')+' 个，属他人/既有）')); }
    el('audit', (d.audit_tail||[]).map(x=>`${x.ts||''}  ${x.tool||''}  ${x.ms||''}ms  ok=${x.ok}  build=${x.build||''}`).join('\\n')||'（无审计行）');
    el('raw', JSON.stringify(d,null,2));
  }catch(e){ el('health','面板取状态失败','bad'); el('raw', String(e)); }
}
function el(id, text, cls){ const n=document.getElementById(id); n.textContent=text; n.className=(cls||'big'); }
async function act(name, danger){
  if(danger && !confirm('停止服务会让设备不可用，确定？')) return;
  msg('执行 '+name+' …');
  const r = await fetch('/api/action?token='+encodeURIComponent(TOKEN)+'&name='+name+(danger?'&confirm=yes':''), {method:'POST'});
  const d = await r.json().catch(()=>({ok:false}));
  msg(d.ok? ('已发起 '+name+'（detached）') : ('失败: '+(d.reason||d.error||'unknown')), d.ok?'ok':'bad');
  setTimeout(refresh, 1500);
}
function msg(t, cls){ const n=document.getElementById('msg'); n.textContent=t; n.className=cls||'dim'; }
refresh(); setInterval(refresh, 3000);
</script></body></html>"""


class Handler(BaseHTTPRequestHandler):
    server_version = "FleetDash/1.0"
    token = ""
    host_label = ""

    def _send(self, code: int, body: bytes, ctype: str = "application/json; charset=utf-8"):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(body)
        except Exception:
            pass

    def _json(self, code: int, obj: dict):
        self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"))

    def _query(self):
        return parse_qs(urlparse(self.path).query)

    def _auth_ok(self) -> bool:
        q = self._query()
        given = (q.get("token") or [""])[0] or self.headers.get("X-Dashboard-Token", "")
        return check_token(given, self.token)

    def do_GET(self):  # noqa: N802
        path = urlparse(self.path).path
        if path in ("/", "/index.html"):
            q = self._query()
            given = (q.get("token") or [""])[0]
            if not check_token(given, self.token):
                self._send(401, b"unauthorized: append ?token=<token>", "text/plain; charset=utf-8")
                return
            html = (PAGE.replace("__TOKEN__", json.dumps(given))
                        .replace("__HOST__", self.host_label or "device"))
            self._send(200, html.encode("utf-8"), "text/html; charset=utf-8")
            return
        if path == "/api/status":
            if not self._auth_ok():
                self._json(401, {"ok": False, "reason": "unauthorized"})
                return
            try:
                self._json(200, status_payload())
            except Exception as e:  # noqa: BLE001
                self._json(500, {"ok": False, "reason": "status_failed",
                                 "error": f"{type(e).__name__}: {e}"})
            return
        self._json(404, {"ok": False, "reason": "not_found"})

    def do_POST(self):  # noqa: N802
        path = urlparse(self.path).path
        if path != "/api/action":
            self._json(404, {"ok": False, "reason": "not_found"})
            return
        if not self._auth_ok():
            self._json(401, {"ok": False, "reason": "unauthorized"})
            return
        q = self._query()
        name = ((q.get("name") or [""])[0]).lower()
        if not valid_action(name):
            self._json(400, {"ok": False, "reason": "bad_action", "allowed": list(ACTIONS)})
            return
        if needs_confirm(name) and (q.get("confirm") or [""])[0] != "yes":
            self._json(400, {"ok": False, "reason": "confirm_required",
                             "hint": "stop 需要 &confirm=yes"})
            return
        self._json(200, run_action(name))

    def log_message(self, fmt, *args):
        sys.stderr.write("[dash] %s - %s\n" % (self.address_string(), fmt % args))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="MCP 设备服务监测面板")
    ap.add_argument("--host", default=os.environ.get("FLEET_DASH_HOST", "0.0.0.0"))
    ap.add_argument("--port", type=int, default=int(os.environ.get("FLEET_DASH_PORT", "8770")))
    ap.add_argument("--token-file", default=os.environ.get(
        "FLEET_DASH_TOKEN_FILE", "~/.fleet/dashboard-token.txt"))
    ap.add_argument("--print-token", action="store_true", help="打印 token 后退出")
    ap.add_argument("--log-file", default=os.environ.get("FLEET_DASH_LOG", ""),
                    help="把 stderr 重定向到该文件（用 pythonw 无控制台运行时需要）")
    args = ap.parse_args(argv)

    if args.log_file:
        try:
            lf = open(os.path.expanduser(args.log_file), "a", encoding="utf-8", buffering=1)
            sys.stderr = lf
            sys.stdout = lf
        except Exception:
            pass

    token_file = Path(os.path.expanduser(args.token_file))
    token = load_or_create_token(token_file)
    if args.print_token:
        print(token)
        return 0

    Handler.token = token
    Handler.host_label = os.environ.get("COMPUTERNAME", "device")
    threading.Thread(target=_refresh_loop, name="snapshot", daemon=True).start()
    srv = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"[dash] listening on http://{args.host}:{args.port}/  token_file={token_file}",
          file=sys.stderr)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
