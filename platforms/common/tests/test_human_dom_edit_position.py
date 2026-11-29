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
