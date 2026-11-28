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
