"""服务监测面板的纯逻辑：token、动作白名单、审计尾行、探活降级。

面板的核心风险是"误操作"与"面板自己崩"：
- 误操作 → 用白名单 + stop 需 confirm + 常量时间 token 比较；
- 自己崩 → 所有探活函数必须"失败即降级"，绝不抛。
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import service_dashboard as sd  # noqa: E402


def test_token_created_and_reused(tmp_path):
    f = tmp_path / "t.txt"
    t1 = sd.load_or_create_token(f)
    assert len(t1) == 32
    assert sd.load_or_create_token(f) == t1


def test_check_token_rejects_empty_and_accepts_exact():
    assert sd.check_token("abc", "abc")
    assert not sd.check_token("", "abc")
    assert not sd.check_token("abc", "")
    assert not sd.check_token("abd", "abc")


def test_only_whitelisted_actions():
    for ok in ("start", "stop", "restart", "RESTART"):
        assert sd.valid_action(ok), ok
    for bad in ("", "kill", "rm -rf", "restart; shutdown"):
        assert not sd.valid_action(bad), bad


def test_stop_requires_confirm():
    assert sd.needs_confirm("stop")
    assert not sd.needs_confirm("start")
    assert not sd.needs_confirm("restart")


def test_tail_audit_missing_file_returns_empty():
    sd.AUDIT = Path("/nonexistent/audit.jsonl")   # 不存在 → 空列表，不抛
    assert sd.tail_audit(3) == []


def test_tail_audit_skips_broken_lines(tmp_path):
    f = tmp_path / "a.jsonl"
    f.write_text('{"tool":"tap"}\nnot-json\n{"tool":"read"}\n', encoding="utf-8")
    sd.AUDIT = f
    rows = sd.tail_audit(5)
    assert [r["tool"] for r in rows] == ["tap", "read"]


def test_mcp_health_degrades_on_connection_error(monkeypatch):
    def boom(*a, **k):
        raise OSError("refused")
    monkeypatch.setattr(sd.urllib.request, "urlopen", boom)
    out = sd.mcp_health(port=1, timeout=0.1)
    assert out["ok"] is False and "error" in out


def test_task_state_degrades_when_powershell_missing(monkeypatch):
    monkeypatch.setattr(sd, "_ps", lambda *a, **k: "")
    out = sd.task_state("Nope")
    assert out == {"state": "unknown", "available": False}


def test_cache_reuses_within_ttl_and_refreshes_after():
    calls = []
    def fn():
        calls.append(1)
        return len(calls)
    sd._CACHE.clear()
    assert sd.cached("k", 60, fn) == 1
    assert sd.cached("k", 60, fn) == 1          # TTL 内复用
    assert len(calls) == 1
    sd._CACHE["k"] = (0.0, 1)                    # 模拟过期
    assert sd.cached("k", 60, fn) == 2


def test_console_windows_degrades_on_non_windows():
    """非 Windows 返回 count=None，不误报"弹窗"。"""
    out = sd.console_windows()
    assert "count" in out
    assert out["count"] is None or isinstance(out["count"], int)
