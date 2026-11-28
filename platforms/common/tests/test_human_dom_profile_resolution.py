"""human_dom profile 解析硬化: 桥活跃 operator 解析 + resolve_profile_id + 工具接线 + _do_fill 重试。
纯 Python 本机可跑(不依赖 numpy)。运行: cd platforms/common && python3 -m pytest tests/test_human_dom_profile_resolution.py -v"""
import asyncio
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from capabilities.human_dom._bridge import DomBridge


class FakeWS:
    async def send_json(self, m): pass


def _reg(b, ws, pid, active=True, ts=0.0):
    """register 一个客户端并设显式 last_active_ts(确定性排序)。"""
    b.register(ws, profile_id=pid, tab_id="t", url="u", active=active)
    for c in b._clients:
        if c["ws"] is ws:
            c["last_active_ts"] = ts


def test_active_operator_unique():
    b = DomBridge()
    _reg(b, FakeWS(), "default", ts=5.0)
    _reg(b, FakeWS(), "op-aaa", ts=1.0)
    assert b.active_operator_profile() == "op-aaa"        # 唯一 operator, 忽略 default


def test_active_operator_most_recent():
    b = DomBridge()
    _reg(b, FakeWS(), "op-aaa", ts=1.0)
    _reg(b, FakeWS(), "op-bbb", ts=9.0)                   # 更近活跃
    assert b.active_operator_profile() == "op-bbb"


def test_active_operator_prefers_active_over_ts():
    b = DomBridge()
    _reg(b, FakeWS(), "op-old", active=True, ts=1.0)
    _reg(b, FakeWS(), "op-inactive", active=False, ts=9.0)  # ts 更近但非 active
    assert b.active_operator_profile() == "op-old"       # active 优先于 ts


def test_active_operator_none_when_only_default():
    b = DomBridge()
    _reg(b, FakeWS(), "default", ts=1.0)
    assert b.active_operator_profile() is None            # 仅 default → None → 调用方回退 default


def test_active_operator_none_when_empty():
    assert DomBridge().active_operator_profile() is None


# --- resolve_profile_id ---
from capabilities.human_dom._ident import resolve_profile_id, human_dom_profile_id


class _FakeBridge:
    def __init__(self, op): self._op = op; self._clients = []
    def active_operator_profile(self): return self._op


class _RaisingBridge:
    _clients = []
    def active_operator_profile(self):
        raise AssertionError("显式 profile 不该问桥")


def test_resolve_explicit_does_not_consult_bridge():
    # 显式 profile → 走 human_dom_profile_id, 不问桥(RaisingBridge 若被问会抛)
    assert resolve_profile_id(_RaisingBridge(), "~/.fleet/foo") == human_dom_profile_id("~/.fleet/foo")


def test_resolve_omitted_uses_operator():
    assert resolve_profile_id(_FakeBridge("op-aaa"), "") == "op-aaa"
    assert resolve_profile_id(_FakeBridge("op-aaa"), None) == "op-aaa"
    assert resolve_profile_id(_FakeBridge("op-aaa"), "   ") == "op-aaa"   # 纯空白视为省略


def test_resolve_omitted_falls_back_default():
    assert resolve_profile_id(_FakeBridge(None), "") == "default"          # 无 operator → default


# --- 工具接线: locate/tap 用 resolve_profile_id + 成功带 resolved_profile ---
from capabilities.human_dom import _human_dom
from capabilities.human_dom._human_dom import HumanDomCapability


class FakeMcp:
    def __init__(self): self.tools = {}
    def tool(self, fn): self.tools[fn.__name__] = fn; return fn   # 捕获原 async fn


def _tools(bridge, tap=None, fill=None):
    cap = HumanDomCapability(bridge, tap_fn=tap or (lambda x, y: None), fill_fn=fill or (lambda s: None))
    m = FakeMcp(); cap.register(m); return m.tools


def test_locate_omitted_resolves_operator_and_marks(monkeypatch):
    async def fake_resolve(bridge, q, css=None, max_results=10, profile_id="default", timeout=3.0):
        fake_resolve.pid = profile_id
        return {"ok": True, "candidates": [{"text": "x", "center": [10, 20], "box": [0, 0, 1, 1]}]}
    monkeypatch.setattr(_human_dom, "resolve_locate", fake_resolve)
    tools = _tools(_FakeBridge("op-aaa"))
    r = asyncio.run(tools["human_dom_locate"]("q"))              # 省略 profile
    assert r["ok"] and r["resolved_profile"] == "op-aaa"        # 解析到 operator + 可观测
    assert fake_resolve.pid == "op-aaa"                          # 真的用 operator 去 locate


def test_locate_not_found_still_marks_resolved_profile(monkeypatch):
    # 未命中也带 resolved_profile(与 tap/fill 统一, catch 静默误解析)
    async def fake_resolve(bridge, q, css=None, max_results=10, profile_id="default", timeout=3.0):
        return {"ok": True, "count": 0, "candidates": [], "ocr_sample": ""}
    monkeypatch.setattr(_human_dom, "resolve_locate", fake_resolve)
    r = asyncio.run(_tools(_FakeBridge("op-ccc"))["human_dom_locate"]("q"))
    assert r["resolved_profile"] == "op-ccc"


def test_tap_omitted_resolves_operator_and_marks(monkeypatch):
    async def fake_resolve(bridge, q, css=None, profile_id="default", timeout=3.0):
        return {"ok": True, "candidates": [{"center": [30, 40], "editable": True}]}
    monkeypatch.setattr(_human_dom, "resolve_locate", fake_resolve)
    taps = []
    tools = _tools(_FakeBridge("op-bbb"), tap=lambda x, y: taps.append((x, y)))
    r = asyncio.run(tools["human_dom_tap"]("q"))
    assert r["ok"] and r["tapped"] == [30, 40] and r["resolved_profile"] == "op-bbb"
    assert taps == [(30, 40)]


# --- _do_fill: E2 失败重试一次(re-tap 复用首次 center) ---

def test_do_fill_retries_once_then_succeeds(monkeypatch):
    async def fake_resolve(bridge, q, css=None, profile_id="default", timeout=3.0):
        return {"ok": True, "candidates": [{"center": [30, 40], "editable": True}]}
    monkeypatch.setattr(_human_dom, "resolve_locate", fake_resolve)
    seq = iter([False, True])                       # 首次 verify 失败, 重试成功
    async def fake_verify(bridge, text, css, profile_id): return (next(seq), {})
    monkeypatch.setattr(_human_dom, "_verify_fill", fake_verify)
    taps = []
    r = asyncio.run(_human_dom._do_fill(object(), lambda x, y: taps.append((x, y)),
                                        lambda s: None, "q", "txt", None, "op-aaa"))
    assert r["ok"] and r["verified"] and r["retried"] is True
    assert r["resolved_profile"] == "op-aaa"
    assert taps == [(30, 40), (30, 40)]             # re-tap 复用首次 center, 两次相同


def test_do_fill_both_fail_returns_write_failed(monkeypatch):
    async def fake_resolve(bridge, q, css=None, profile_id="default", timeout=3.0):
        return {"ok": True, "candidates": [{"center": [30, 40], "editable": True}]}
    monkeypatch.setattr(_human_dom, "resolve_locate", fake_resolve)
    async def fake_verify(bridge, text, css, profile_id): return (False, {})
    monkeypatch.setattr(_human_dom, "_verify_fill", fake_verify)
    taps = []
    r = asyncio.run(_human_dom._do_fill(object(), lambda x, y: taps.append((x, y)),
                                        lambda s: None, "q", "txt", None, "op-aaa"))
    assert r["ok"] is False and r["reason"] == "write_failed"   # 探测为空 ⇒ 很可能没写进去，可重试
    assert r["resolved_profile"] == "op-aaa"
    assert len(taps) == 2                            # 首次 + 重试一次, 不死循环


def test_do_fill_not_found(monkeypatch):
    async def fake_resolve(bridge, q, css=None, profile_id="default", timeout=3.0):
        return {"ok": False, "reason": "no_tab_for_profile", "profile": "op-aaa"}
    monkeypatch.setattr(_human_dom, "resolve_locate", fake_resolve)
    r = asyncio.run(_human_dom._do_fill(object(), lambda x, y: None, lambda s: None,
                                        "q", "txt", None, "op-aaa"))
    assert r["ok"] is False and r["reason"] == "target_not_found"
    assert r["locate_reason"] == "no_tab_for_profile" and r["resolved_profile"] == "op-aaa"


def test_do_fill_found_but_not_editable(monkeypatch):
    """CodeMirror 之类：locate 命中了容器，但候选不可编辑 ⇒ fill 无解，必须换"点+粘贴"。"""
    async def fake_resolve(bridge, q, css=None, profile_id="default", timeout=3.0):
        return {"ok": True, "candidates": [{"center": [10, 20], "editable": False}]}
    monkeypatch.setattr(_human_dom, "resolve_locate", fake_resolve)
    taps = []
    r = asyncio.run(_human_dom._do_fill(object(), lambda x, y: taps.append((x, y)),
                                        lambda s: None, "输入正文", "txt", None, "op-aaa"))
    assert r["ok"] is False and r["reason"] == "target_not_editable"
    assert "clipboard_set_html" in r["suggest"] and taps == []   # 不点、不填，直接给替代路径
