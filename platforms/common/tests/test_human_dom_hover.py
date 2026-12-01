"""`human_dom_hover` 必须与 `scroll_into_view` 同口径命中（真机 2026-12-01）。

真机现象：同一个 query，`scroll_into_view` 命中 [79,258]，`hover` 却 not_found，
且诊断字段全 null。根因：扩展只返回**视口**矩形，换算到屏幕坐标是在工具层做的，
而 `_hover_at` 直接读 `value.screen`（扩展不产这个字段）⇒ center 恒空。
"""
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from capabilities.human_dom import _human_dom  # noqa: E402


class _Bridge:
    """只回缩放/视口矩形（与真实扩展一致：不产 screen）。"""

    def __init__(self):
        self.sent = []

    async def request(self, op, payload, profile_id="default", timeout=5.0, tab_url_contains=None):
        self.sent.append(op)
        return {"ok": True,
                "value": {"left": 10, "top": 20, "width": 100, "height": 30},
                "geom": {"screenX": 0, "screenY": 0, "outerH": 900, "innerH": 830,
                         "scrollX": 0, "scrollY": 0, "dpr": 1.0},
                "tag": "div"}


def test_hover_converts_viewport_rect_to_screen():
    b = _Bridge()
    cap = _human_dom.HumanDomCapability(b, tap_fn=lambda x, y: None,
                                        fill_fn=lambda s: None, move_fn=lambda x, y: None)
    moved = []
    cap._move = lambda x, y: moved.append((x, y))
    out = asyncio.run(cap._hover_at("p", "内容管理"))
    assert out and out.get("moved_to"), out
    # 视口 (10,20,100,30) + chrome=70 ⇒ 屏幕中心 (60, 20+70+15=105)
    assert moved == [(60, 105)], moved
    assert b.sent == ["scroll_into_view"]


def test_hover_reports_page_state_on_miss():
    class _MissBridge(_Bridge):
        async def request(self, *a, **k):
            return {"ok": False, "reason": "not_found", "near_misses": [],
                    "readyState": "loading", "body_len": 0}
    cap = _human_dom.HumanDomCapability(_MissBridge(), tap_fn=lambda x, y: None,
                                        fill_fn=lambda s: None, move_fn=lambda x, y: None)
    out = asyncio.run(cap._hover_at("p", "x"))
    assert out["failed"] and out["readyState"] == "loading" and out["body_len"] == 0


def test_hover_waits_for_overlay_to_render():
    """hover 后必须等待浮层渲染（真机：等 1s 不够、2s 才稳定命中「原创」）。"""
    calls = []

    class _B(_Bridge):
        async def request(self, op, payload, profile_id="default", timeout=5.0, tab_url_contains=None):
            return {"ok": True,
                    "value": {"left": 10, "top": 20, "width": 100, "height": 30},
                    "geom": {"screenX": 0, "screenY": 0, "outerH": 900, "innerH": 830},
                    "tag": "span"}

    cap = _human_dom.HumanDomCapability(_B(), tap_fn=lambda x, y: None,
                                       fill_fn=lambda s: None, move_fn=lambda x, y: calls.append((x, y)))
    out = asyncio.run(cap._hover_at("p", "内容管理"))
    assert out.get("moved_to") == [60, 105]
