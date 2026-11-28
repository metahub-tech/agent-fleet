"""R2(AgentHub #100): human_dom_fill 回读校验杀假成功。"""
import asyncio, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from capabilities.human_dom import _human_dom


def test_fill_snippet_strips_and_caps():
    assert _human_dom._fill_snippet("  标题ABC  ") == "标题ABC"
    assert _human_dom._fill_snippet("x" * 50, n=16) == "x" * 16
    assert _human_dom._fill_snippet("") == "" and _human_dom._fill_snippet("   ") == ""


def _patch_locate(monkeypatch, reply):
    async def fake(bridge, q, css=None, profile_id="default", timeout=3.0):
        fake.q = q
        return reply
    monkeypatch.setattr(_human_dom, "resolve_locate", fake)
    return fake


class _ProbeBridge:
    """伪造桥：`_verify_fill` 现在只发 `probe_at`，不再全页 locate。"""

    def __init__(self, reply):
        self.reply = reply

    async def request(self, op, payload, profile_id="default", timeout=3.0):
        assert op == "probe_at"
        return self.reply


def test_verify_fill_true_when_clicked_element_contains_snippet():
    # 被点元素自身的 value/text 含【填入片段】→ 真落字
    bridge = _ProbeBridge({"ok": True, "value": "", "text": "前缀 填入内容ABC 后缀"})
    assert asyncio.run(_human_dom._verify_fill(bridge, "填入内容ABC", (10, 20), "p"))[0] is True


def test_verify_fill_false_when_clicked_element_lacks_snippet():
    # 被点元素里没有这段文字（如点到了别的元素）→ 判假成功
    bridge = _ProbeBridge({"ok": True, "value": "", "text": "从这里开始写正文"})
    assert asyncio.run(_human_dom._verify_fill(bridge, "填入内容ABC", (10, 20), "p"))[0] is False


def test_verify_fill_false_when_probe_not_ok():
    bridge = _ProbeBridge({"ok": False, "reason": "not_found"})
    assert asyncio.run(_human_dom._verify_fill(bridge, "填入内容ABC", (10, 20), "p"))[0] is False


def test_verify_fill_empty_text_passes_without_probe():
    class _NoCall:
        async def request(self, *a, **k):
            raise AssertionError("空串不应发 probe")

    assert asyncio.run(_human_dom._verify_fill(_NoCall(), "   ", (1, 2), "p"))[0] is True


# --- 回读匹配：富文本拆块会导致"假红"，必须归一化 + 双端 ---

def test_match_written_exact():
    assert _human_dom._match_written("前缀 填入内容ABC 后缀", "填入内容ABC") == "exact"


def test_match_written_normalized_handles_block_split_and_zero_width():
    """Draft.js 把文字拆成多个 block：innerText 里会带换行/零宽字符 ⇒ 子串匹配会假失败。"""
    own = "填入\u200b内容\nABC"
    assert _human_dom._match_written(own, "填入内容ABC") == "normalized"


def test_match_written_dual_edge_when_middle_inserted():
    """片段跨块且中间被插入内容时，仍能靠"首尾各 8 字符"确认写入。"""
    snip = "12345678" + "MIDDLE" + "87654321"
    own = "xx12345678 yy zz 87654321xx"
    assert _human_dom._match_written(own, snip) == "dual_edge"


def test_match_written_returns_empty_when_absent():
    assert _human_dom._match_written("完全不同的文字", "填入内容ABC") == ""


def test_do_fill_inconclusive_when_probe_has_text_but_no_match(monkeypatch):
    """回读探测成功、元素里有文字但不匹配 ⇒ `verify_inconclusive`，且**不重试**（防覆盖）。"""
    async def fake_resolve(bridge, q, css=None, profile_id="default", timeout=3.0):
        return {"ok": True, "candidates": [{"center": [5, 6], "editable": True}]}
    monkeypatch.setattr(_human_dom, "resolve_locate", fake_resolve)

    probes = iter([{"ok": True, "value": "", "text": "别的文字"}])
    async def fake_verify(bridge, text, center, profile_id):
        return False, next(probes)
    monkeypatch.setattr(_human_dom, "_verify_fill", fake_verify)

    taps = []
    r = asyncio.run(_human_dom._do_fill(object(), lambda x, y: taps.append((x, y)),
                                        lambda s: None, "q", "目标文本", None, "p"))
    assert r["reason"] == "verify_inconclusive" and r["verified"] is None
    assert len(taps) == 1                      # 不重试
    assert "human_dom_read" in r["hint"]
