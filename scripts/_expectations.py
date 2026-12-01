"""设备验证的**期望值唯一来源**（改能力后就改这里，别散落在脚本里）。

为什么单独放：工具数会随能力增减变化（今天 91 = core 49 + agent_browser 29 +
human_browser 1 + vision 3 + human_dom 5 + devtools 4）。把它硬编码在验证脚本里，
下次加/关一个能力就会变成**假红**；更糟的是有人为了让检查变绿去改数字。

用法：`verify_restart.py` 不传 `--expect-tools` 时按 URL 主机名查这张表；
查不到就打印"期望（未指定）"，不做判定——**宁可不说，也不猜**。
"""

#: 每台设备的期望工具面（运行时 `list_capabilities()` 的口径）。
EXPECTED_TOOLS: dict[str, int] = {
    # **口径 = `tools/list` 实测条数**，不是 list_capabilities 各桶求和（两桶会有重叠）。
    # 2026-11-28：build 6077889 实测 93；本轮新增 human_dom_scroll_into_view / human_dom_read_images ⇒ 95；再加 native_file_dialog_set_path ⇒ 96；再加 blocks/caret/select_block ⇒ 99；再加 activate_tab ⇒ 100；再加 overlays/dismiss_overlay ⇒ 102；再加 hover ⇒ 103（部署后核对）。
    "test-win11": 103,
}

#: 期望的 holder 字段是否已落地（审计升级后应为 True）
EXPECT_HOLDER: dict[str, bool] = {
    "test-win11": True,
}


def expected_tools_for(url: str) -> int | None:
    """按 URL 里的主机名查期望工具数；查不到返回 None（调用方不应据此判红）。"""
    for host, count in EXPECTED_TOOLS.items():
        if host in (url or ""):
            return count
    return None


def expect_holder_for(url: str) -> bool:
    for host, flag in EXPECT_HOLDER.items():
        if host in (url or ""):
            return flag
    return False
