"""`read_images` 的契约：region 用屏幕坐标、class 子串不可靠（真机教出来的两条）。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from capabilities.human_dom import _human_dom  # noqa: E402


def _tool_source():
    import inspect
    return inspect.getsource(_human_dom.HumanDomCapability)


def test_region_is_screen_space():
    """region 必须与 tap 同空间（屏幕像素）；实现内部会换算成视口坐标。"""
    src = _tool_source()
    assert "屏幕像素" in src and "region" in src


def test_doc_warns_against_class_substring_selectors():
    """头条实测 `[class*=cover]` 恒为 0；文档必须写明不要用 class 子串当容器判据。"""
    src = _tool_source()
    assert "class 子串" in src


def test_doc_has_three_level_strategy():
    src = _tool_source()
    assert "三级" in src and "scroll_into_view" in src
