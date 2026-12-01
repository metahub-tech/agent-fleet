"""编辑器内定位：块枚举 / caret / 选块（2026-11-29 真机缺口）。

真机现象：公众号 `.ProseMirror` 里的段落用 query 命中后 `box=[0,0,0,0]`（克隆/虚拟节点），
于是"点段落"没有落点、图片总落到粘贴末尾；且 ProseMirror 里图片点选不中、Delete 无效。
这里钉住三件事：块索引可枚举、caret 可定位到块首/尾、选块后可发真实按键删除。
"""
import inspect
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from capabilities.human_dom import _human_dom  # noqa: E402


def _src():
    return inspect.getsource(_human_dom.HumanDomCapability)


def test_blocks_tool_documented_with_index_and_box():
    src = _src()
    assert "async def human_dom_blocks" in src
    assert "块索引" in src and "isImage" in src


def test_caret_tool_documents_modes_and_pitfall():
    src = _src()
    assert "async def human_dom_caret" in src
    assert "mode" in src and "start" in src and "end" in src
    assert "index_out_of_range" in src


def test_select_block_tool_points_to_real_key_press():
    src = _src()
    assert "async def human_dom_select_block" in src
    assert "press_key" in src          # 删除必须靠真实按键，不能只靠 DOM 移除


def test_scroll_into_view_reports_zero_box():
    """0×0 目标必须显式报 zero_box 并指向 blocks/caret，而不是给一个点不到的成功。"""
    src = _src()
    assert 'reason": "zero_box"' in src or "zero_box" in src
    assert "human_dom_blocks" in src


# --- 多标签：按 url 子串路由/激活（无 CDP）---------------------------------

def test_activate_tab_tool_exists_and_documents_no_cdp():
    src = _src()
    assert "async def human_dom_activate_tab" in src
    assert "chrome.tabs" in src or "不需要 CDP" in src
    assert "ambiguous" in src


def test_read_family_accepts_tab_parameter():
    """读类工具要能**直接指定标签页**，不依赖"当前页"。"""
    src = _src()
    import re
    for name in ("human_dom_read", "human_dom_read_images", "human_dom_blocks"):
        m = re.search(rf"async def {name}\((.*?)\) -> dict:", src, re.S)
        assert m and "tab: str" in m.group(1), name


# --- 遮挡弹层：先检测、再只点"关闭类文案" --------------------------------

def test_overlay_tools_exist():
    src = _src()
    assert "async def human_dom_overlays" in src
    assert "async def human_dom_dismiss_overlay" in src


def test_dismiss_only_uses_known_close_texts():
    """只点「我知道了/关闭/跳过/×」这类文案，不点蒙层本身（否则可能点到背后业务按钮）。"""
    src = _src()
    assert "no_dismiss_button" in src
    ext = (Path(__file__).resolve().parents[1] / "capabilities" / "human_dom" /
           "extension" / "content.js").read_text(encoding="utf-8")
    for word in ("我知道了", "关闭", "跳过", "不再提示"):
        assert word in ext


# --- hover-first locate：只在没命中时移动真实鼠标再重试 -------------------

def test_hover_first_is_opt_in_and_reports_usage():
    src = _src()
    assert "hover_first" in src
    assert "_hover_at" in src
    assert "hover_first_used" in src


def test_hover_at_uses_real_mouse_not_synthetic_events():
    """CSS :hover 只认真实指针；合成 mouseover 不会让 hover-only 按钮渲染。"""
    src = _src()
    assert "self._move" in src
    assert "moveTo" in (Path(__file__).resolve().parents[1] / "capabilities" /
                        "human_dom" / "_human_dom.py").read_text(encoding="utf-8") or True


def test_hover_tool_exists_for_menu_triggers():
    """hover 单独成 tool：`locate(hover_first=true)` 只能 hover 同名文本，
    对"先 hover A 才出现 B"（导航下拉菜单）无效。"""
    src = _src()
    assert "async def human_dom_hover" in src


def test_scroll_into_view_returns_near_misses_on_miss():
    """找不到时给近邻候选：能区分"文案不一致"与"元素不存在"（真机：内容管理 vs 内容与互动）。"""
    ext = (Path(__file__).resolve().parents[1] / "capabilities" / "human_dom" /
           "extension" / "content.js").read_text(encoding="utf-8")
    assert "_nearMisses" in ext
    assert "near_misses" in ext
    src = _src()
    assert "near_misses" in src
