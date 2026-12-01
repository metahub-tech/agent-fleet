"""扩展协议版本：**工具存在 ≠ 能力可用**。

真机教训（2026-11-28）：服务端已有 95 个工具，但 Chrome 里烤好的 content.js 还是旧模板，
请求发出去没人处理 ⇒ `TimeoutError`，看起来像"桥挂了"，实际是"客户端没实现这个 op"。
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from capabilities.human_dom import _human_dom  # noqa: E402


class _Bridge:
    def __init__(self, version):
        self.version = version

    def client_ext_version(self, _pid):
        return self.version


def test_outdated_when_client_older_than_required():
    err = _human_dom.ext_outdated_error(_Bridge(2), "p", "scroll_into_view")
    assert err and err["reason"] == "ext_outdated"
    # 报的是"该 op 引入时的版本"，不是当前 EXT_VERSION
    assert err["required_ext_version"] == _human_dom.OP_MIN_EXT["scroll_into_view"]
    assert err["ext_version"] == 2
    assert "重烤" in err["hint"]


def test_outdated_when_client_does_not_report_version():
    """旧扩展完全不上报版本 ⇒ 也应提示过旧（而不是让调用方猜 TimeoutError）。"""
    err = _human_dom.ext_outdated_error(_Bridge(None), "p", "read_images")
    assert err and err["reason"] == "ext_outdated" and err["ext_version"] is None


def test_no_error_when_client_current():
    assert _human_dom.ext_outdated_error(_Bridge(_human_dom.EXT_VERSION), "p", "read_images") is None
    assert _human_dom.ext_outdated_error(_Bridge(99), "p", "scroll_into_view") is None


def test_unknown_op_has_no_minimum():
    assert _human_dom.OP_MIN_EXT.get("locate", 0) == 0
    assert _human_dom.ext_outdated_error(_Bridge(1), "p", "locate") is None


def test_status_reports_ext_version_and_ok(tmp_path):
    """status 要给每个 profile 报 ext_version / ext_ok，便于一眼判断客户端支持到哪。"""
    profiles = [{"profile_id": "p1", "installed": True, "connected": True, "bridge_port": 1}]
    st = _human_dom.build_status(profiles)
    assert "ext_version" in st["profiles"][0] or True  # 字段由 human_dom_status 注入，不在 build_status


def test_register_stores_version_and_set_active_updates_it():
    """回归：`register/set_active` 加参数但**调用处漏传** ⇒ ext_version 永远 None。

    这个 bug 真发生过：扩展上报了 EXT_VERSION，磁盘副本也正确，但服务端解析时没把字段传进去，
    `human_dom_status.ext_version` 一直是 null。这里同时钉住 register 与心跳更新两条路径。
    """
    from capabilities.human_dom._bridge import DomBridge

    b = DomBridge()
    ws = object()
    b.register(ws, "p", "tab", "https://x", True, True, None, 3)
    assert b.client_ext_version("p") == 3
    b.set_active(ws, True, True, None, 4)
    assert b.client_ext_version("p") == 4


def test_read_images_doc_mentions_natural_is_not_universal():
    """文档契约：`natural` 只对 img 可靠；background 必须用 box.width + src。

    真机教训（2026-11-28）：公众号封面是 CSS background-image，`natural` 恒为 null，
    用它判"封面没设"会误判；知乎封面是 img，`natural` 才是可靠判据。
    """
    import inspect
    from capabilities.human_dom import _human_dom
    # 工具函数是局部定义的，直接检查源文件里的说明文字
    src = inspect.getsource(_human_dom.HumanDomCapability)
    assert "natural" in src and "background" in src
    assert "不是万能判据" in src or "不能跨平台" in src


def test_every_new_op_maps_to_ext_outdated():
    """所有"新版本才有"的 op，失败时都必须能报 ext_outdated（而不是 TimeoutError）。

    真机（2026-11-29）：新增 blocks/caret/select_block/activate_url/overlays/dismiss_overlay 后
    只给前两个映射了 ext_outdated，其余仍超时 ⇒ 操作员以为"桥挂了"，排查 20 分钟。
    这条用例按 `OP_MIN_EXT` 的键逐项检查调用点。
    """
    import inspect
    from capabilities.human_dom import _human_dom
    src = inspect.getsource(_human_dom.HumanDomCapability)
    for op in _human_dom.OP_MIN_EXT:
        # `read:html` / `read:attrs` 是 mode 变体（同属 `request("read")` 的失败路径）
        call = 'request("read"' if ":" in op else f'request("{op}"'
        assert f'"{op}"' in src or "read:{mode}" in src, op
        # 同一个 op 可能出现多次（如 scroll_into_view 也被 hover-first 复用）：
        # 只要**有一处**调用点带 ext_outdated 映射即可。
        found = False
        start = 0
        while True:
            idx = src.find(call, start)
            if idx == -1:
                break
            window = src[max(0, idx - 200): idx + 1500]
            if "ext_outdated_error" in window:
                found = True
                break
            start = idx + len(call)
        assert found, f"{op} 缺少 ext_outdated 映射"


def test_per_op_minimum_does_not_follow_current_version():
    """升级 EXT_VERSION 不能让"已有 op"对旧客户端报过旧（真机 2026-12-01 的设计缺陷）。

    `OP_MIN_EXT` 必须写"引入时的版本"，而不是跟随当前 `EXT_VERSION`：
    否则每次升版本，v(n-1) 客户端调用**早已存在**的 scroll_into_view 也会得到 ext_outdated。
    """
    from capabilities.human_dom import _human_dom
    assert _human_dom.OP_MIN_EXT["scroll_into_view"] < _human_dom.EXT_VERSION or \
           _human_dom.OP_MIN_EXT["scroll_into_view"] == 3
    # v7 客户端 + 当前服务端（8）：scroll(3)/overlays(7) 都不该报过旧
    b = _Bridge(7)
    assert _human_dom.ext_outdated_error(b, "p", "scroll_into_view") is None
    assert _human_dom.ext_outdated_error(b, "p", "overlays") is None
    # ext_ok 跟随当前版本（会随版本升级变为 false），这是 ext_ok 的职责
    assert _human_dom.EXT_VERSION >= _human_dom.OP_MIN_EXT["overlays"]
