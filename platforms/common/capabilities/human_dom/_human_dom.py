"""human_dom 能力: 注册 human_dom_locate/tap/fill。靠 server 注入 tap_fn/fill_fn + bridge。"""
from __future__ import annotations
import asyncio
from .._base import CapabilityModule, ORIGIN_SELF_BUILT
from ._locate import resolve_locate
from ._ident import resolve_profile_id


#: 归一化时丢掉的字符：所有空白 + 零宽/不可见（富文本编辑器会插这些，人眼看不见但会让子串匹配失败）
_IGNORABLE = ("\u200b", "\u200c", "\u200d", "\ufeff", "\u00a0", "\u3000")


def _normalize_text(s: str) -> str:
    """去掉空白与零宽字符并转小写，用于"人眼一样"的比对。

    Draft.js / ProseMirror 会把一段文字拆成多个 block（段落/软换行），
    DOM 里 `innerText` 因此带换行与零宽字符 ⇒ 直接子串匹配会**假失败**。
    """
    if not s:
        return ""
    out = []
    for ch in s:
        if ch in _IGNORABLE or ch.isspace():
            continue
        out.append(ch.lower())
    return "".join(out)


def _fill_snippet(text, n: int = 16) -> str:
    """取填入文本的前 n 个非空白字符作回读匹配片段(够独特, 又不至于把整段拿来匹配)。纯函数、可测。"""
    return (text or "").strip()[:n]


def _match_written(own_text: str, snippet: str, edge: int = 8) -> str:
    """判断"填入的片段是否写进了这个元素"，返回匹配方式（""=未匹配）。

    三级，从严格到宽容：
      1. `exact`      原文子串（小写后）
      2. `normalized` 去空白/零宽后子串 —— 解决 RichText 把文字拆块导致的假失败
      3. `dual_edge`  归一化后同时含**前 edge 字符**与**后 edge 字符**（顺序无关）
                      —— 解决"片段跨了多个 block"且中间被插入内容的情况
    """
    if not snippet:
        return ""
    low_snip, low_own = snippet.lower(), (own_text or "").lower()
    if low_snip in low_own:
        return "exact"
    norm_snip, norm_own = _normalize_text(snippet), _normalize_text(own_text)
    if norm_snip and norm_snip in norm_own:
        return "normalized"
    if len(norm_snip) >= edge * 2:
        head, tail = norm_snip[:edge], norm_snip[-edge:]
        if head in norm_own and tail in norm_own:
            return "dual_edge"
    return ""


async def _verify_fill(bridge, text, center, profile_id):
    """回读校验：**必须锚定"被点到的那个元素"**，而不是"页面上某处出现了这段文字"。

    2026-11-28 真机假绿：`fill` 把标题写进了正文（点错坐标），旧实现用"全页重新 locate 该片段"
    做校验 ⇒ 在正文里找到片段 ⇒ `verified:true`。**回读对象错了，回读就成了"只要能找到就算对"**。
    现在改为向 content script 发 `probe_at(screen_x, screen_y)`：它用 `elementFromPoint` 取出
    **刚才点击位置上的元素**，返回该元素的 value/text/selector；只有它自己含片段才算落字。
    永不抛（回读出错→视为未通过，保守降级 vision）。"""
    snip = _fill_snippet(text)
    if not snip:
        return True, {}  # 填空串无意义, 不拦
    try:
        await asyncio.sleep(0.4)  # 让编辑器处理完 paste 事件、DOM 落定再回读
        probe = await bridge.request("probe_at", {"screen_x": center[0], "screen_y": center[1]},
                                     profile_id=profile_id, timeout=3.0)
    except Exception:
        return False, {}
    if not probe.get("ok"):
        return False, probe
    own = f"{probe.get('value') or ''}\n{probe.get('text') or ''}"
    mode = _match_written(own, snip)
    if mode:
        probe = dict(probe, _match=mode)
    return bool(mode), probe


async def _do_fill(bridge, tap, fill, query, text, css, pid) -> dict:
    """定位 → tap 聚焦 → OS fill → 回读校验; 失败重试一次(re-tap 复用首次 center、不 re-locate)再降级。
    模块级(非闭包)便于单测。resolved_profile 一路带回可观测。retry 只一次防死循环;
    _os_fill 全选+粘贴覆盖式, re-fill 不追加、无副作用(取证文档实证落字机制本身 work)。"""
    r = await resolve_locate(bridge, query, css=css, profile_id=pid)
    if not r.get("ok") or not r["candidates"]:
        # 区分"找不到"与"找到了但不可编辑"：后者 fill 永远无解（CodeMirror 之类没有 placeholder 的
        # 编辑器，locate 只认文案/角色 ⇒ 直接 not_found）。给的原因不同，下一步动作也不同。
        return {"ok": False, "reason": "target_not_found",
                "locate_reason": r.get("reason", "not_found"),
                "resolved_profile": pid,
                "suggest": "点选目标区域后安全粘贴（scroll_into_view → tap → clipboard_set_html → Ctrl+V）；"
                           "或 vision_locate"}
    editable = [c for c in r["candidates"] if c.get("editable")]
    if not editable:
        return {"ok": False, "reason": "target_not_editable",
                "candidates": len(r["candidates"]),
                "resolved_profile": pid,
                "suggest": "该元素不可编辑（如 CodeMirror/富文本容器没有 placeholder）："
                           "改用 scroll_into_view → tap 中心 → clipboard_set_html → press_key ctrl+v，"
                           "再用 human_dom_read 回读长度"}
    r = {"ok": True, "candidates": editable}      # 只在可编辑候选里选，避免把文字当输入框点
    x, y = r["candidates"][0]["center"]
    ix, iy = int(round(x)), int(round(y))
    last_probe = {}
    for attempt in range(2):                 # 首次 + 至多重试一次（仅在"确实没写进去"时重试）
        tap(ix, iy)                          # 重试复用首次 center(不 re-locate, 避 R3 重排漂移)
        fill(text)
        ok, probe = await _verify_fill(bridge, text, (x, y), profile_id=pid)
        last_probe = probe or {}
        if not ok and probe and probe.get("ok"):
            # 探测成功、但元素里**有文字却匹配不到片段**：可能是富文本把文字拆块/插了标记
            # ⇒ 判"回读不可判定"，**不再重试**（重试会覆盖用户/编辑器已有内容）。
            own_len = len((probe.get("value") or "")) + len((probe.get("text") or ""))
            if own_len > 0:
                return {"ok": False, "reason": "verify_inconclusive",
                        "verified": None, "filled_at": [ix, iy],
                        "own_text_length": own_len, "filled_length": len(text or ""),
                        "target": {k: probe.get(k) for k in ("tag", "selector", "vp", "chrome_px")},
                        "resolved_profile": pid,
                        "hint": "写入可能已成功但回读匹配不到（富文本拆块/插入标记）。"
                                "**先用 human_dom_read 独立确认再决定是否重试**——重试会覆盖内容"
                        }
        if ok:
            return {"ok": True, "filled_at": [ix, iy], "verified": True,
                    # 把"实际点到的元素"带回：selector/tag 证明写进了哪个元素，
                    # vp/chrome_px/geom 用于核对坐标空间（viewpoint↔screen 的换算是否对）。
                    "target": {k: last_probe.get(k) for k in
                               ("tag", "selector", "vp", "chrome_px", "editable", "geom")},
                    "resolved_profile": pid, "retried": attempt > 0}
    return {"ok": False, "reason": "write_failed", "suggest": "vision_locate",
            "filled_at": [ix, iy],
            "target": {k: last_probe.get(k) for k in ("tag", "selector", "vp", "chrome_px")},
            "resolved_profile": pid}


def _installed_on_disk(ext_subdir):
    """查该 profile 的 human_dom 是否已装入 Chrome —— 读我方在 CDP loadUnpacked 成功那刻写的
    <ext_dir>/loaded.json 标记。**不用 Chrome 的 Secure Preferences**: 它 flush 惰性(真机实证
    open 后数秒仍空), 即时查盘不可靠; loaded.json 由 _loader 装成功即写, 端口一致性由外层 meta 保证。"""
    import json, os
    try:
        with open(os.path.join(ext_subdir, "loaded.json"), encoding="utf-8") as fh:
            m = json.load(fh)
        return bool(m.get("loaded"))
    except Exception:
        return False


def compute_status(ext_root, self_bridge_port=None, connected_ids=frozenset()):
    """扫 ~/.fleet/human-dom-ext 的每个 bake 目录报 {profile_id, installed, bridge_port, connected}。
    installed = 纯盘扫描(loaded.json 标记), **不按 bridge_port 过滤** —— 换 server/换桥端口后
    旧 profile 的 installed 信息不丢(AgentHub #100: profiles=[] 把 installed 也丢了)。
    connected = 该 profile_id 是否连在【本 server 的桥】(connected_ids), 才是活跃 WS 维度。
    self_bridge_port 已不用于过滤(保留形参兼容)。"""
    import json, os
    out = []
    root = os.path.expanduser(ext_root)
    if not os.path.isdir(root):
        return out
    for name in sorted(os.listdir(root)):
        subdir = os.path.join(root, name)
        try:
            # 必须用 with：每次调用都会遍历所有 bake 目录（本机 34 个），
            # `json.load(open(...))` 把关闭交给 GC，句柄数会随调用次数上涨。
            with open(os.path.join(subdir, "meta.json"), encoding="utf-8") as fh:
                meta = json.load(fh)
        except Exception:
            continue
        pid = meta.get("profile_id")
        connected = pid in connected_ids
        # 盘上标记 or 当前连桥 —— 后者是更强的证据（扩展真的在浏览器里跑着）
        out.append({"profile_id": pid, "installed": _installed_on_disk(subdir) or connected,
                    "bridge_port": meta.get("bridge_port"), "connected": connected})
    return out


def _status_hint(profiles):
    """讲清 installed/connected 语义, 终结「未连接=未安装」误判(#100)。"""
    if not profiles:
        return ("本 server 暂无已装 human_dom 的 profile。传专用 profile 调 "
                "human_browser_open(profile=..) 会自动烤+经 CDP 装扩展(零 GUI)。")
    parts = []
    if any(p["installed"] and p["connected"] for p in profiles):
        parts.append("有 profile human_dom 就绪(installed+connected)。")
    inst_not_conn = [p for p in profiles if p["installed"] and not p["connected"]]
    if inst_not_conn:
        parts.append(f"{len(inst_not_conn)} 个 profile 已装扩展但当前未连桥——多半是没开页/没导航到 http 页/"
                     "桥没起, 重新 human_browser_open(会幂等自动重装+重连)或导航到目标页即可, 【不要重复装】。")
    not_inst = [p for p in profiles if not p["installed"]]
    if not_inst:
        parts.append(f"{len(not_inst)} 个 profile 尚未装扩展;human_browser_open(profile=..) 会自动装。")
    return " ".join(parts)


def profile_state(installed: bool, connected: bool) -> str:
    """三态（2026-11-28 新增）：把 installed/connected 两个布尔合成**可分支的**状态。

    `installed=True, connected=False` 此前是最容易误读的一格——它同时可能是
    "目录烤好了但从没 load unpacked"、"load 过但 Chrome 里被禁用"、"装了但当前页没连桥"。
    调用方（尤其无端口 D 模式）需要"该重装 / 该重连 / 该打开页面"三种不同动作，
    所以给一个稳定枚举，而不是让它自己解释两个布尔。
    """
    # connected 蕴含 installed：能连桥就说明扩展确实被 Chrome 加载并在跑。
    # 反过来 installed 只是盘上的历史标记，重烤/换机可能缺失 —— 所以 connected 优先。
    if connected:
        return "connected"
    if not installed:
        return "not_installed"
    return "installed_but_not_loaded"


#: 当前扩展协议版本；新增/改动 op 时 +1（与 extension/content.js 的 EXT_VERSION 同步）。
EXT_VERSION = 9

#: 各 op 要求的最低扩展版本：服务端工具存在 ≠ 客户端支持该 op。
#: op → 引入该 op 时的扩展版本。**必须写"引入时的版本"字面量，不能跟 `EXT_VERSION`**：
#: 否则每次升 EXT_VERSION，所有旧客户端调**已有** op 都会被误报 ext_outdated（真机 2026-12-01 修）。
OP_MIN_EXT = {
    "scroll_into_view": 3,
    "read_images": 3,
    "read:html": 3,
    "read:attrs": 3,
    "blocks": 5,
    "caret": 5,
    "select_block": 5,
    "activate_url": 6,
    "overlays": 7,
    "dismiss_overlay": 7,
}


def timeout_reason(bridge, pid, tab=""):
    """区分"profile 没连"与"连了但这次请求超时"（后者等 1–2 秒重试即可）。

    真机（2026-12-01）：`read` 偶发 `ok:false / reason` 空（页面正在导航、content script 尚未应答）。
    调用方无法判断该"重试"还是"F5"，只能猜。这里用"桥上是否还有该 profile 的 client"做判据：
    - 有 client ⇒ `tab_busy`（页面在导航/忙），建议 1–2s 后重试；
    - 无 client ⇒ `no_tab_for_profile`（该标签页没连上），建议 F5。
    """
    alive = False
    try:
        alive = bridge.client_for_tab(pid, (tab or "").strip() or None) is not None
    except Exception:
        alive = False
    if alive:
        return {"ok": False, "reason": "tab_busy", "resolved_profile": pid,
                "hint": "该标签页仍连接但本次请求超时（页面可能在导航/重排）；等 1–2 秒重试，"
                        "连续 3 次仍失败再 F5"}
    return {"ok": False, "reason": "no_tab_for_profile", "resolved_profile": pid,
            "hint": "该 profile 没有可用标签页：服务重启后旧页面不会自动重连，先 F5 刷新目标任务页"}


def ext_outdated_error(bridge, pid, op, extra=None):
    """请求超时/失败时判断「是不是扩展副本太旧」。

    真机教训（2026-11-28）：服务端 tools/list 已有 95 个工具，但 Chrome 里烤好的 content.js
    还是旧模板 ⇒ 请求发出去没人处理 ⇒ TimeoutError，看起来像"桥挂了"。调用方要能一眼看出，
    而不是花 20 分钟猜。版本未知（旧扩展不上报）时也归到 extended 提示里，但标注 unknown。
    """
    need = OP_MIN_EXT.get(op, 0)
    got = bridge.client_ext_version(pid) if bridge is not None else None
    if need and (got is None or int(got) < need):
        out = {"ok": False, "reason": "ext_outdated", "op": op,
               "required_ext_version": need, "ext_version": got,
               "hint": "扩展副本过旧：重烤 ~/.fleet/human-dom-ext/<profile> 后在 chrome://extensions "
                       "点该扩展的刷新（unpacked 会重读磁盘，ID 不变）"}
        if extra:
            out.update(extra)
        return out
    return None


def build_status(profiles):
    """把 per-profile 明细汇成 {installed, connected, profiles, hint}(#100 双维度)。
    installed/connected 为任一 profile 的聚合布尔; profiles 为逐 profile 明细。
    每条另带 `state`（三态，见 profile_state），供调用方直接分支。"""
    for p in profiles:
        p["state"] = profile_state(bool(p.get("installed")), bool(p.get("connected")))
    return {
        "installed": any(p["installed"] for p in profiles),
        "connected": any(p["connected"] for p in profiles),
        "profiles": profiles,
        "hint": _status_hint(profiles),
    }


class HumanDomCapability(CapabilityModule):
    id = "human_dom"
    display_name = "浏览器 human_dom(只读 DOM 定位, 配合 human_browser)"
    origin = ORIGIN_SELF_BUILT
    skill = "using-human-dom"
    platforms = None
    usage_hint = (
        "配合 human_browser 在真账号页面做 DOM 精确定位(只读扫 DOM→屏幕坐标,动作仍 OS 级、零痕迹)。"
        "human_dom_locate(query|css)→坐标;human_dom_tap=定位+点击;"
        "human_dom_fill(query,text,css)=定位+聚焦+覆盖填(全选+粘贴,支持中文大段)。"
        "★往富文本编辑器(公众号正文等 contenteditable)写大段:"
        "human_dom_fill(css='[contenteditable]', query='占位符如 从这里开始写正文', text=...),"
        "比截图+键盘可靠(实测正文字数 0→52)。"
        "扩展 per-profile,先装进该 profile(见 using-human-dom);"
        "拿不到(canvas/自定义按钮如发布)落 vision_locate。"
    )

    def __init__(self, bridge, tap_fn, fill_fn, bridge_port=8779, move_fn=None):
        self._bridge = bridge; self._tap = tap_fn; self._fill = fill_fn
        #: OS 级移动鼠标（hover-first 用：有些按钮只在真实 hover 时才渲染进交互池）
        self._move = move_fn
        self._bridge_port = bridge_port
        self.description = "只读 DOM 拿元素屏幕坐标(扩展 content script), 操作仍走 OS 级 tap/fill; 未命中落 vision_locate。"

    def availability(self):
        # 1. 探 starlette WS 库依赖（注册期静态判定）。
        try:
            import starlette.websockets  # noqa: F401
        except Exception as e:
            return False, f"starlette WS 不可用: {e}"
        # 2. 探【本 host 启用标记】——决定是否在本机注册 human_dom 工具族(host 级开关)。
        #    per-profile 扩展现由 human_browser_open 起专用 profile 时经 CDP 自动装(见 _loader),
        #    无需手动跑安装脚本; 这个 marker 只表示"本 host 要用 human_dom"。
        import os
        if not os.path.exists(os.path.expanduser("~/.fleet/human-dom-ready")):
            return False, (
                "本 host 未启用 human_dom(无 ~/.fleet/human-dom-ready 标记)。"
                "创建该标记文件(touch ~/.fleet/human-dom-ready)并重启 server 即注册 human_dom 工具;"
                "之后 human_browser_open(profile=..) 会自动把扩展装进该 profile(零 GUI)。"
            )
        return True, ""

    async def _hover_at(self, pid, query, css=""):
        """把**真实鼠标**移到文本命中处（trigger hover），返回移动结果或 None。

        为什么需要：CSS `:hover` 只对真实指针生效，`dispatchEvent(mouseover)` 不会让
        "hover 才渲染"的按钮出现（真机：公众号封面「替换」）。用 scroll_into_view 的
        **全元素文本匹配**拿坐标，再用 OS 移动鼠标，最后重跑 locate。
        """
        if self._move is None:
            return None
        try:
            r = await self._bridge.request("scroll_into_view",
                                           {"selector": css or "", "query": query or "",
                                            "block": "center"},
                                           profile_id=pid, timeout=5.0)
        except Exception:
            return None
        r.pop("id", None)
        if not r.get("ok"):
            # 把"为什么没找到"带回去：近邻候选能区分"文案不一致"与"元素真的不存在"。
            return {"failed": True, "reason": r.get("reason", "not_found"),
                    "near_misses": r.get("near_misses") or [],
                    "body_len": r.get("body_len"), "readyState": r.get("readyState")}
        # ⚠️ 扩展只回**视口**矩形的 `value`；换算到屏幕坐标系是在工具层做的。
        # 真机 bug（2026-12-01）：这里曾直接读 `value.screen`（扩展根本不产这个字段）⇒ center 恒空
        # ⇒ `hover` 对任何元素都报 not_found，而同一 query 的 `scroll_into_view` 却正常。
        from ._geom import viewport_to_screen
        value = r.get("value") if isinstance(r.get("value"), dict) else {}
        screen = value.get("screen") or {}
        if not screen.get("center"):
            try:
                screen = viewport_to_screen(value, r.get("geom") or {})
            except Exception:
                screen = {}
        center = screen.get("center") or []
        if len(center) != 2:
            return {"failed": True, "reason": "zero_box",
                    "near_misses": [], "body_len": r.get("body_len"),
                    "readyState": r.get("readyState"), "value": value,
                    "hint": "元素命中但矩形为 0×0（不可见/被折叠），无法 hover"}
        x, y = int(round(float(center[0]))), int(round(float(center[1])))
        try:
            self._move(x, y)
        except Exception:
            return None
        return {"moved_to": [x, y], "matched": (query or css), "tag": r.get("tag")}

    def register(self, mcp) -> list[str]:
        bridge, tap, fill = self._bridge, self._tap, self._fill

        @mcp.tool
        async def human_dom_locate(query: str = "", css: str = "", max_results: int = 10,
                                   hover_first: bool = False, profile: str = "") -> dict:
            """只读 DOM 定位: 按文字/aria-label/placeholder(或 css)找元素, 返回屏幕坐标候选。

            query 可省略（2026-11-28）：**只给 css 也能用** —— 返回该选择器命中的候选（含 text），
            这是"无 CDP 时读任意选择器文本"的最便宜路径。query 与 css 都为空 → `bad_request`。
            `page_navigating`：元素找不到且页面 readyState≠complete 或 body 为空 ⇒ **等一下重试**；
            `tab_busy`：该标签页仍连着但本次请求超时（页面导航/重排）⇒ 1–2 秒后重试；
            `no_tab_for_profile`：该 profile 没有可用标签页 ⇒ **F5**。（三者动作不同，别混。）
            省略 profile 时解析到当前活跃 operator profile(非硬 default); 成功带 resolved_profile。
            先 human_browser_open 并等页面 load。未命中/桥未连会建议改用 vision_locate。

            `hover_first=true`：第一次没命中时，用**真实鼠标**移到文本命中处触发 hover，再重试一次。
            用于"只在 hover 后渲染"的按钮（真机：公众号封面「替换」，普通 locate 永远返回空）。
            结果里 `hover_first_used` 会告诉你是否用了这条路径。"""
            query = (query or "").strip()
            css = (css or "").strip()
            if not query and not css:
                return {"ok": False, "reason": "bad_request",
                        "error": "query 与 css 至少给一个（两者都空会退化成'列出所有交互元素'，语义不明确）"}
            pid = resolve_profile_id(bridge, profile)
            r = await resolve_locate(bridge, query, css=css or None, max_results=max_results, profile_id=pid)
            if hover_first and not r.get("candidates") and r.get("reason") in (None, "not_found"):
                # hover-first：很多按钮（公众号封面「替换」）只在**真实 hover** 后才渲染进交互池。
                # 只有第一次没命中时才做，且局限于"用文本找到的那个容器"，避免全局 hover 副作用。
                moved = await self._hover_at(pid, query, css)
                if moved:
                    await asyncio.sleep(0.45)         # 给页面渲染 hover 态
                    r2 = await resolve_locate(bridge, query, css=css or None,
                                              max_results=max_results, profile_id=pid)
                    if r2.get("candidates"):
                        r2["hover_first_used"] = moved
                        r2["resolved_profile"] = pid
                        return r2
                    r["hover_first_used"] = moved
            r["resolved_profile"] = pid   # 成功/未命中/no_tab 都带, 与 tap/fill 统一可观测(catch 静默误解析)
            return r

        @mcp.tool
        async def human_dom_read(selector: str, mode: str = "text", attr: str = "",
                                 index: int = -1, attrs: str = "", tab: str = "",
                                 profile: str = "", frame: str = "", frame_index: int = -1,
                                 max_chars: int = 20000, filter_visible: bool = False,
                                 filter_attr: str = "", filter_nonempty: bool = False) -> dict:
            """只读读取：按选择器取**文本 / 计数 / 属性 / 矩形 / 存在性**（无 CDP 也能用）。

            这是"7 项复验"的无端口通道：读正文、数 H2、数图片、取标题，**不需要 `eval`、不执行任意代码**。
            - `mode`: `text`(默认，返回原始文本，**不做归一化、不替调用方数字数**，口径留给调用方) /
              `value` / `count`(返回 `count`+`matched`+`matched_total`) / `attr`(需 `attr`) / `rect` / `exists`；
            - `text` 返回 `{value, length, total_length, truncated}` —— **截断有标记，绝不静默截断**；
            - `filter_visible=true`：只算可见元素（`rect` 宽高 > 0，用于排除 0×0 占位图）；
            - `filter_attr` / `filter_nonempty`：按属性过滤（如只要 `src` 非空的 img）；
            - `frame`：同源 iframe 的 CSS 选择器（如 CSDN 的 `iframe.cke_wysiwyg_frame`）或 `frame_index`
              指定第 N 个 iframe；**跨域 iframe 不支持**（返回 `cross_origin_frame`），返回带 `frame_url`；
            - 省略 `profile` 解析到当前活跃 operator profile。

            - `mode="html"`：返回**第一个匹配元素的 innerHTML**（不是 innerText），同样带 `truncated`；
            - `mode="attrs"`：一次返回多个属性（`attrs="src,href,alt,class"`，缺省取 src/href/alt/title/class/id/value）；
            - `index`：取第 N 个匹配（缺省/负数=第 0 个）；越界报 `index_out_of_range`（带 `count`）。
              用于"选择器先命中装饰元素、真目标在后面"的场景（如知乎封面区的 CSS-in-JS 哈希类名）。

            失败原因（稳定枚举）：`not_found` / `index_out_of_range` / `bad_request`（**未知 mode 一律拒绝**，
            不再静默降级成 text）/ `frame_not_found` / `cross_origin_frame` / `no_tab_for_profile`。
            """
            pid = resolve_profile_id(bridge, profile)
            fr = frame if (frame or "").strip() else (int(frame_index) if int(frame_index) >= 0 else "")
            payload = {"selector": selector, "mode": mode, "attr": attr, "max_chars": int(max_chars),
                       "index": int(index),
                       "attrs": [a.strip() for a in (attrs or "").split(",") if a.strip()],
                       "frame": fr,
                       "filter": {"visible": bool(filter_visible), "attr": filter_attr or "",
                                  "nonEmpty": bool(filter_nonempty)}}
            try:
                r = await bridge.request("read", payload, profile_id=pid, timeout=5.0,
                                         tab_url_contains=(tab or "").strip() or None)
            except Exception as e:
                # `html`/`attrs` 是"新版本才有的 mode"：超时也要能指出"扩展太旧"，
                # 否则调用方只看到 TimeoutError（真机 2026-11-29 踩过）。
                outdated = ext_outdated_error(bridge, pid, f"read:{mode}" if mode in ("html", "attrs") else "read",
                                              {"resolved_profile": pid})
                if outdated:
                    return outdated
                busy = timeout_reason(bridge, pid, tab)
                busy["error"] = f"{type(e).__name__}: {e}"
                return busy
            r.pop("id", None)          # 桥内部请求号，不属于工具契约
            # mode=rect：顺手把视口坐标换成屏幕坐标（与 tap/截图同空间）。
            # 为什么在这里做：调用方拿 rect 就是为了点；让调用方自己换算，
            # 就是把 `screenY + (outerH-innerH)` 这个易错公式复制到每个脚本里。
            if r.get("ok") and mode == "rect" and isinstance(r.get("value"), dict):
                from ._geom import viewport_to_screen
                g = r.get("geom") or {}
                try:
                    conv = viewport_to_screen(r["value"], g)
                    r["value"] = {"viewport": r["value"], "screen": conv, "space": "screen"}
                except Exception:
                    r["value"]["space"] = "viewport"   # 换算失败明确标注，不假装
                r.pop("geom", None)
            r["resolved_profile"] = pid
            return r

        @mcp.tool
        async def human_dom_activate_tab(url_substring: str, pick: int = -1, tab_id: int = 0,
                                         profile: str = "") -> dict:
            """把**url 含该子串的标签页**切到前台（扩展 `chrome.tabs` API，**不需要 CDP**）。

            **为什么需要**：无调试端口时 `activate_tab`（CDP）不可用，`Ctrl+Tab` 轮转也不可靠
            （真机 8 次未命中）。多标签场景下，"把某页切到前台"必须有确定手段，否则读到的
            可能仍是别的页（`read().frame_url` 会当场暴露）。

            唯一命中才切；多个命中报 `ambiguous` 并给候选；没有命中报 `not_found`。
            **同一 URL 开了多个标签**（URL 只差 timestamp）时，用 `pick=<候选索引>` 或
            `tab_id=<候选里的 tab_id>` 直选——真机确实遇到 3 个同 URL 标签。
            返回 `{ok, tab_id, url}`（url 是**激活后**实测值）。
            """
            pid = resolve_profile_id(bridge, profile)
            needle = (url_substring or "").strip()
            if not needle:
                return {"ok": False, "reason": "bad_request", "error": "url_substring 不能为空"}
            try:
                r = await bridge.request("activate_url",
                                     {"url_substring": needle, "pick": int(pick),
                                      "tab_id": int(tab_id)},
                                     profile_id=pid, timeout=5.0)
            except Exception as e:
                outdated = ext_outdated_error(bridge, pid, "activate_url",
                                                  {"resolved_profile": pid})
                if outdated:
                    return outdated
                return {"ok": False, "reason": "no_tab_for_profile", "resolved_profile": pid,
                        "error": f"{type(e).__name__}: {e}"}
            r.pop("id", None)
            r["resolved_profile"] = pid
            return r

        @mcp.tool
        async def human_dom_scroll_into_view(selector: str = "", query: str = "",
                                             block: str = "center", profile: str = "") -> dict:
            """把元素滚到视口内（长页面配置区的刚需：封面/标签/定时都在下方）。

            **为什么需要**：`human_dom_tap` 的坐标来自 `getBoundingClientRect`；元素在视口外时
            `top` 可能是 2657，OS 点击会打偏。而 `press_key pagedown` 在编辑器聚焦时滚的是编辑器、
            不是页面 —— 这时只能先滚动再取坐标。

            用法：`selector`（CSS）或 `query`（可见文本；取**面积最小**的命中，通常是最内层元素）二选一。
            `block`: `center`(默认)/`start`/`end`/`nearest`。
            返回滚完**重新读取**的矩形与屏幕坐标（`value.viewport` / `value.screen`），
            以及 `in_viewport` 与 `scroll_delta` —— 不要用滚动前的 rect 去点。

            注意：这会改变页面滚动位置（导航动作，不改数据）。
            """
            pid = resolve_profile_id(bridge, profile)
            if not (selector or "").strip() and not (query or "").strip():
                return {"ok": False, "reason": "bad_request", "error": "需要 selector 或 query",
                        "resolved_profile": pid}
            payload = {"selector": (selector or "").strip(), "query": (query or "").strip(),
                       "block": block if block in ("center", "start", "end", "nearest") else "center"}
            try:
                r = await bridge.request("scroll_into_view", payload, profile_id=pid, timeout=5.0)
            except Exception as e:
                outdated = ext_outdated_error(bridge, pid, "scroll_into_view",
                                              {"resolved_profile": pid})
                if outdated:
                    return outdated
                return {"ok": False, "reason": "no_tab_for_profile", "resolved_profile": pid,
                        "error": f"{type(e).__name__}: {e}",
                        "hint": "该 profile 没有可用标签页：服务重启后旧页面不会自动重连，"
                                "先按 F5 刷新目标任务页（human_dom_status 里看 tabs_connected）"}
            r.pop("id", None)
            box = (r.get("value") or {}) if isinstance(r.get("value"), dict) else {}
            if r.get("ok") and (box.get("width", 0) <= 0 or box.get("height", 0) <= 0):
                # 0×0 = 没有落点：多半是编辑器里的克隆/虚拟节点。别让调用方拿它去 tap。
                return {"ok": False, "reason": "zero_box", "resolved_profile": pid,
                        "value": box, "scroll_y": r.get("scroll_y"),
                        "hint": "目标 rect 为 0×0（编辑器内的克隆/虚拟节点），点击没有落点。"
                                "改用 human_dom_blocks 取块索引，再 human_dom_caret / human_dom_select_block"}
            if r.get("ok") and isinstance(r.get("value"), dict):
                from ._geom import viewport_to_screen
                g = r.get("geom") or {}
                try:
                    r["value"] = {"viewport": r["value"], "screen": viewport_to_screen(r["value"], g),
                                  "space": "screen"}
                except Exception:
                    r["value"] = {"viewport": r["value"], "space": "viewport"}
                r.pop("geom", None)
            r["resolved_profile"] = pid
            return r

        @mcp.tool
        async def human_dom_hover(query: str = "", selector: str = "",
                                  settle_s: float = 1.5, profile: str = "") -> dict:
            """把**真实鼠标**移到文本/选择器命中处（触发 hover 态），返回落点。

            **为什么单独做一个工具**：`locate` 的搜索池只含交互元素、且过滤 0×0 元素，
            **hover 后才渲染的下拉菜单项根本不在池里**（真机：公众号「内容管理」hover 后的「原创」）。
            而 `locate(hover_first=true)` 只能 hover"同名文本"，对"先 hover A 才出现 B"无效。
            ⇒ 正确用法是两步：`human_dom_hover(query="内容管理")` → 等页面渲染 → `human_dom_locate("原创")`。

            `settle_s`：移动后**等待浮层渲染**的秒数（默认 1.5s）。真机实测（2026-12-01）：
            公众号「内容管理」hover 后，
              · 等 1s 时 `locate("原创")` 仍只有正文标题（浮层没渲染完）⇒ 会被误判成"hover 没用"；
              · 等 2s 稳定命中。
            所以这个等待**是链路的一部分**，不要省；返回里会带 `settled_s` 说明实际等了多久。

            返回 `{ok, moved_to:[x,y], matched, tag, settled_s}`；找不到 hover 目标时 `not_found`。
            """
            pid = resolve_profile_id(bridge, profile)
            q = (query or "").strip()
            sel = (selector or "").strip()
            if not q and not sel:
                return {"ok": False, "reason": "bad_request", "error": "query 与 selector 至少给一个"}
            moved = await self._hover_at(pid, q, sel)
            if isinstance(moved, dict) and moved.get("failed"):
                out = {"ok": False, "reason": moved.get("reason") or "not_found",
                       "resolved_profile": pid,
                       "near_misses": moved.get("near_misses") or [],
                       "hint": ("没找到要 hover 的元素。若 near_misses 里有近似文案，改用它；"
                                "若为空，可能是文案完全不一致/元素未渲染；也可改用 selector")}
                if moved.get("readyState"):
                    out["readyState"] = moved["readyState"]
                return out
            if not moved:
                return {"ok": False, "reason": "not_found", "resolved_profile": pid,
                        "hint": "hover 目标没找到（query 走全元素文本匹配；也可改用 selector）"}
            wait_s = max(0.0, min(5.0, float(settle_s)))
            if wait_s:
                await asyncio.sleep(wait_s)
            moved.update({"ok": True, "settled_s": round(wait_s, 2), "resolved_profile": pid,
                          "hint": ("已移动真实鼠标并等待浮层渲染；现在直接 locate 子项即可。"
                                   "若仍只有正文命中，把 settle_s 调到 2–2.5 再试")})
            return moved

        @mcp.tool
        async def human_dom_overlays(tab: str = "", profile: str = "") -> dict:
            """检测**遮挡弹层**（功能引导/蒙层），返回其文本与可关闭按钮（只读）。

            真机（2026-11-29）：公众号先弹「支持添加话题卡片」引导层，正好盖住封面「替换」按钮；
            此时 `tap` 会点到蒙层上、`locate("替换")` 也返回空（hover 才渲染）。
            ⇒ 操作前先查这个：`overlays[].dismiss_buttons[]` 里有「我知道了」这类按钮时，
            用 `human_dom_dismiss_overlay()` 关掉再继续。

            判据：`position:fixed|absolute` + 覆盖 ≥25% 视口 + 有 z-index。返回每层的
            `box / z / area_ratio / text / dismiss_buttons[{text, box}]`。
            """
            pid = resolve_profile_id(bridge, profile)
            try:
                r = await bridge.request("overlays", {}, profile_id=pid, timeout=5.0,
                                         tab_url_contains=(tab or "").strip() or None)
            except Exception as e:
                outdated = ext_outdated_error(bridge, pid, "overlays",
                                              {"resolved_profile": pid})
                if outdated:
                    return outdated
                return {"ok": False, "reason": "no_tab_for_profile", "resolved_profile": pid,
                        "error": f"{type(e).__name__}: {e}"}
            r.pop("id", None)
            r["resolved_profile"] = pid
            return r

        @mcp.tool
        async def human_dom_dismiss_overlay(index: int = 0, tab: str = "", profile: str = "") -> dict:
            """关掉第 N 个遮挡弹层：只在「我知道了/知道了/关闭/跳过/不再提示/×」上点一次。

            **只点明确的关闭类文案**，不猜坐标、不点蒙层本身（避免点到背后的业务按钮）。
            返回 `{ok, dismissed, button:{text, box}}`；没有可识别按钮时报 `no_dismiss_button`
            并带回蒙层文本，让调用方决定是否人工处理。
            """
            pid = resolve_profile_id(bridge, profile)
            try:
                r = await bridge.request("dismiss_overlay", {"index": int(index)},
                                         profile_id=pid, timeout=5.0,
                                         tab_url_contains=(tab or "").strip() or None)
            except Exception as e:
                outdated = ext_outdated_error(bridge, pid, "dismiss_overlay",
                                              {"resolved_profile": pid})
                if outdated:
                    return outdated
                return {"ok": False, "reason": "no_tab_for_profile", "resolved_profile": pid,
                        "error": f"{type(e).__name__}: {e}"}
            r.pop("id", None)
            if r.get("ok") and r.get("vp"):
                g = r.get("geom") or {}
                chrome = int(g.get("outerH", 0) - g.get("innerH", 0))
                sx = float(r["vp"][0]) + float(g.get("screenX", 0) or 0)
                sy = float(r["vp"][1]) + float(g.get("screenY", 0) or 0) + chrome
                r["screen"] = [sx, sy]
                try:
                    tap(int(round(sx)), int(round(sy)))
                    r["clicked"] = True
                except Exception as e:
                    r["clicked"] = False
                    r["click_error"] = f"{type(e).__name__}: {e}"
            r.pop("geom", None)
            r.pop("chrome_px", None)
            r.pop("vp", None)
            r["resolved_profile"] = pid
            return r

        @mcp.tool
        async def human_dom_blocks(selector: str = "", limit: int = 200, tab: str = "",
                                   profile: str = "") -> dict:
            """列出编辑器内的**块级子节点**（p/h1..h6/li/figure/img…），带索引与屏幕坐标。

            **为什么需要**：富文本编辑器（ProseMirror/Draft.js）里，段落的 `query` 命中可能返回
            `box=[0,0,0,0]`（克隆/虚拟节点）⇒ 点它没有落点、图片总落到粘贴末尾。
            按**块索引**定位不依赖文本匹配，稳定得多。

            `selector` 留空时自动挑最后一个 contenteditable/.ProseMirror/.DraftEditor-root/.CodeMirror。
            返回 `blocks[]`：`{index, tag, text(前 80 字), box(视口), visible, isImage}`，
            以及 `root_box`（编辑器容器矩形）与 `count`。
            """
            pid = resolve_profile_id(bridge, profile)
            payload = {"selector": (selector or "").strip(), "limit": int(limit)}
            try:
                r = await bridge.request("blocks", payload, profile_id=pid, timeout=5.0,
                                         tab_url_contains=(tab or "").strip() or None)
            except Exception as e:
                outdated = ext_outdated_error(bridge, pid, "blocks",
                                              {"resolved_profile": pid})
                if outdated:
                    return outdated
                return {"ok": False, "reason": "no_tab_for_profile", "resolved_profile": pid,
                        "error": f"{type(e).__name__}: {e}",
                        "hint": "先 F5 刷新目标页（服务重启后 content script 不会自动重连）"}
            r.pop("id", None)
            if r.get("ok"):
                from ._geom import viewport_to_screen
                for b in r.get("blocks") or []:
                    try:
                        b["screen"] = viewport_to_screen(b.get("box") or {}, {})
                    except Exception:
                        b["screen"] = None
            r["resolved_profile"] = pid
            return r

        @mcp.tool
        async def human_dom_caret(selector: str = "", index: int = 0, mode: str = "end",
                                  profile: str = "") -> dict:
            """把光标放到编辑器内**第 N 个块**的开头/结尾（DOM selection，无需 CDP）。

            用途：按位置插图/继续输入。典型流程：
            `human_dom_blocks()` 看 index → `human_dom_caret(index=N, mode="end")` →
            再点编辑器工具栏的插图按钮（插入位置跟随当前 selection，不再落到全文末尾）。

            `mode`: `end`(默认) / `start`。返回 `caret_box`（视口）与 `text`（该块前 80 字），
            便于调用方确认"光标落在哪个块"。
            越界报 `index_out_of_range`（带 `count`，先用 `human_dom_blocks` 查）。
            """
            pid = resolve_profile_id(bridge, profile)
            payload = {"selector": (selector or "").strip(), "index": int(index),
                       "mode": mode if mode in ("start", "end") else "end"}
            try:
                r = await bridge.request("caret", payload, profile_id=pid, timeout=5.0)
            except Exception as e:
                outdated = ext_outdated_error(bridge, pid, "caret",
                                                  {"resolved_profile": pid})
                if outdated:
                    return outdated
                return {"ok": False, "reason": "no_tab_for_profile", "resolved_profile": pid,
                        "error": f"{type(e).__name__}: {e}"}
            r.pop("id", None)
            r["resolved_profile"] = pid
            return r

        @mcp.tool
        async def human_dom_select_block(selector: str = "", index: int = 0,
                                         profile: str = "") -> dict:
            """选中编辑器内**第 N 个块**（含图片块），用于随后删除/替换。

            **为什么需要**：ProseMirror 里点图片不一定选中图片节点（不是 <img> 被聚焦），
            Delete/Backspace 都可能无效。先用本工具把 selection 精确覆盖该块，
            再发一次**真实按键**（`press_key('delete')`）即可删除。

            返回 `selected_text` / `box`，并附 `hint` 说明下一步。
            """
            pid = resolve_profile_id(bridge, profile)
            payload = {"selector": (selector or "").strip(), "index": int(index)}
            try:
                r = await bridge.request("select_block", payload, profile_id=pid, timeout=5.0)
            except Exception as e:
                outdated = ext_outdated_error(bridge, pid, "select_block",
                                                  {"resolved_profile": pid})
                if outdated:
                    return outdated
                return {"ok": False, "reason": "no_tab_for_profile", "resolved_profile": pid,
                        "error": f"{type(e).__name__}: {e}"}
            r.pop("id", None)
            r["resolved_profile"] = pid
            return r

        @mcp.tool
        async def human_dom_read_images(selector: str = "", region: str = "",
                                        limit: int = 50, tab: str = "", profile: str = "") -> dict:
            """读区域内**真图片**（img + CSS 背景图），带屏幕坐标与自然尺寸。

            **为什么需要它**：像"公众号封面设成功了没"这类判断，**文本判据会骗人** ——
            「拖拽或选择封面」这段文案一直存在于 DOM（哪怕封面已设成图），而骨架占位也可能是个 img。
            正确判据是"该区域里是否出现了真图、尺寸对不对"。

            - `selector`：限定区域（如封面容器）；留空 = 整页。
              ⚠️ **不要用 class 子串当容器判据**：头条/CSDN 的 class 是哈希或语义不同，
              `[class*=cover]` 在头条上恒为 0 张（真机实测）——会被误读成"封面没设"；
            - `region`：**屏幕像素** `"left,top,right,bottom"`，与 `tap` 同坐标空间（推荐）。
              与 `scroll_into_view` 配合最稳：拿它返回的 `value.screen.box` 直接当 `region`；
            - `limit`：最多返回多少张（默认 50，按**面积从大到小**排序，大图（封面）在前）；
            - 返回每张图的 `src` / `kind`(img|background) / `box`(屏幕坐标) / `natural`(原始像素) / `alt`。

            判断"封面是否是刚设的图"：**优先用 `natural`（图片原始像素）**，它不会骗人——
            2026-11-28 真机：知乎预览区未 hover 时用模糊占位渲染，看起来像"没设"，但
            `natural={w:1200,h:675}` 正是刚上传的 16:9 原图 ⇒ 上传一直是成功的。
            `box` 是**显示**尺寸（可能被 CSS 缩放），只用于点哪儿；判"是不是我们的图"**看组合**：

            | `kind` | 可靠判据 | 为什么 |
            |---|---|---|
            | `img` | `natural` + `src` 域名 | 原始像素不会被 CSS 缩放骗 |
            | `background` | **`box.width` + `src` 域名** | CSS 背景图**没有** natural（恒为 null）；公众号封面就是这种 |

            ⚠️ **`natural` 不是万能判据** —— 不同平台要不同组合（判据不能跨平台套用）。
            另外本工具只反映**当前 DOM 里已存在/已渲染**的图：懒加载区域在滚进视口前可能是空的，
            所以"区域里没有图"先 `scroll_into_view` 再读一次，别直接判"没设"。

            **推荐的查找策略（三级，从稳到糙）**：
            1) `scroll_into_view(元素)` 拿 `value.screen.box` → `read_images(region=…)`（最稳，不依赖 class）；
            2) `read_images(selector=…)`：选择器确定且稳定时可用（**别用 class 子串**）；
            3) 整页 `read_images()` + **平台图床域名 + `box.width ≥ 100`** 过滤（兜底，排除工具栏图标）。
            """
            pid = resolve_profile_id(bridge, profile)
            payload = {"selector": (selector or "").strip(), "limit": int(limit)}
            if region:
                try:
                    box = [int(x) for x in region.split(",")]
                    if len(box) != 4:
                        raise ValueError
                    payload["region"] = box
                except ValueError:
                    return {"ok": False, "reason": "bad_request",
                            "error": "region 需要 \"left,top,right,bottom\"", "resolved_profile": pid}
            try:
                r = await bridge.request("read_images", payload, profile_id=pid, timeout=8.0,
                                         tab_url_contains=(tab or "").strip() or None)
            except Exception as e:
                outdated = ext_outdated_error(bridge, pid, "read_images",
                                              {"resolved_profile": pid})
                if outdated:
                    return outdated
                return {"ok": False, "reason": "no_tab_for_profile", "resolved_profile": pid,
                        "error": f"{type(e).__name__}: {e}",
                        "hint": "该 profile 没有可用标签页：服务重启后旧页面不会自动重连，"
                                "先按 F5 刷新目标任务页（human_dom_status 里看 tabs_connected）"}
            r.pop("id", None)
            # 视口 → 屏幕坐标（与 tap/截图同空间），每张图都换算，失败则明确标注 space=viewport
            if r.get("ok"):
                from ._geom import viewport_to_screen
                for img in r.get("images") or []:
                    box = img.get("box") or {}
                    try:
                        img["screen"] = viewport_to_screen(box, {})
                    except Exception:
                        img["screen"] = None
            r["resolved_profile"] = pid
            return r

        @mcp.tool
        async def human_dom_set_file(selector: str, content_b64: str, index: int = 0,
                                     name: str = "upload.bin",
                                     mime: str = "application/octet-stream",
                                     profile: str = "") -> dict:
            """把本地字节塞进页面的 `<input type=file>`（无 CDP；`input.files` 用 `DataTransfer` 构造）。

            ⚠️ **保真度**：`change` 是**合成事件**（`isTrusted=false`），比"OS 点按钮 + 粘贴路径 + Enter"
            更容易被识别成自动化。所以**发布类（风控敏感）优先 OS 对话框**，本工具用于批量/内部任务或
            OS 路径不可用时兜底；结果固定带 `upload_path:"synthetic_change"` 供审计。

            - `index`：同页多个 file input 时的序号（知乎有附件/正文图/封面三个）；
            - `files` 是**塞完后从 input 读回**的数量，不是我们传进去的数量（`files===1` 才算成功）；
            - 失败原因：`file_input_not_found` / `bad_base64` / `no_tab_for_profile`。
            """
            pid = resolve_profile_id(bridge, profile)
            payload = {"selector": selector or "input[type=file]", "index": int(index),
                       "b64": content_b64 or "", "name": name, "mime": mime}
            try:
                r = await bridge.request("set_file", payload, profile_id=pid, timeout=10.0)
            except Exception as e:
                return {"ok": False, "reason": "no_tab_for_profile", "resolved_profile": pid,
                        "error": f"{type(e).__name__}: {e}",
                        "hint": "该 profile 没有可用标签页：服务重启后旧页面不会自动重连，"
                                "先按 F5 刷新目标任务页（human_dom_status 里看 tabs_connected）"}
            r.pop("id", None)          # 桥内部请求号，不属于工具契约
            r["resolved_profile"] = pid
            r.setdefault("upload_path", "synthetic_change")
            return r

        @mcp.tool
        async def human_dom_tap(query: str, nth: int = 0, css: str = "", profile: str = "") -> dict:
            """定位 + OS 级点击(locate+tap 合一缩小漂移窗)。省略 profile 解析到活跃 operator。"""
            pid = resolve_profile_id(bridge, profile)
            r = await resolve_locate(bridge, query, css=css or None, profile_id=pid)
            if not r.get("ok") or not r["candidates"]:
                return {"ok": False, "reason": r.get("reason", "not_found"),
                        "resolved_profile": pid, "suggest": "vision_locate"}
            x, y = r["candidates"][min(nth, len(r["candidates"]) - 1)]["center"]
            tap(int(round(x)), int(round(y)))
            return {"ok": True, "tapped": [int(round(x)), int(round(y))], "resolved_profile": pid}

        @mcp.tool
        async def human_dom_fill(query: str, text: str, css: str = "", profile: str = "") -> dict:
            """定位 + 点击聚焦 + OS 级填充(全选 + 剪贴板粘贴, 覆盖式, 支持中文) + 回读校验(失败重试一次)。

            **失败语义（三种，动作不同）**：
            - `target_not_found` / `target_not_editable`：定位阶段就失败，**没写**（换点+粘贴方案）；
            - `write_failed`：探测显示元素里没出现文字，**很可能没写进去**（可重试）；
            - `verify_inconclusive`：元素里有文字但匹配不到片段（富文本拆块/插标记）——
              **写入可能已成功**，请先用 `human_dom_read` 独立确认再决定是否重试，**重试会覆盖内容**。

            `query` 与 `css` 二选一即可：**`css` 可以单独使用（`query=""`）**——当目标没有可定位文案时
            （如掘金摘要 `fill(query="", css="textarea")`），这比用 label 文案更可靠（label 不是 editable）。

            **能力边界**：`fill` 依赖"能按文案/角色定位到可编辑元素"。
            CodeMirror / 无 placeholder 的富文本容器定位不到（`target_not_found`），
            或定位到的是不可编辑容器（`target_not_editable`）——这两种都要改用
            `scroll_into_view → tap 中心 → clipboard_set_html → press_key ctrl+v`，再用 `human_dom_read` 回读长度。
            省略 profile 解析到活跃 operator。R2(#100): fill 后按填入片段回读, 真落字才 ok:True/verified:True;
            两次都没落字→ ok:False/reason:fill_verify_failed/suggest vision, 不再假成功。带 resolved_profile。"""
            pid = resolve_profile_id(bridge, profile)
            return await _do_fill(bridge, tap, fill, query, text, css or None, pid)

        @mcp.tool
        async def human_dom_status() -> dict:
            """human_dom 双维度状态: {installed, connected, profiles, hint}。
            installed=扩展已装入该 profile(纯盘扫描 loaded.json 标记, 报所有已装副本、不按桥端口过滤);
            connected=该 profile 当前连在【本 server 的桥】; 每条 bridge_port 是它烤入的桥端口。
            关键: installed=true/connected=false ≠ 未安装 —— 别重装, 重开 human_browser_open 或导航到目标页即可(见 hint)。"""
            clients = list(bridge._clients)
            connected = {c["profile_id"] for c in clients}
            wd = {c["profile_id"]: c.get("webdriver") for c in clients}
            # 每个 profile 连了几个 content script（= 可操作的标签页数），以及它们的 url/focused。
            # 为什么需要：`connected`（扩展↔桥）与"有没有可用 tab"（content script）会不同步 ——
            # 服务重启后已打开的页面里旧连接不会重建，表现为 connected=true 但 `no_tab_for_profile`，
            # 直到按 F5 刷新该页。把 tabs_connected 报出来，这种"连了但没 tab"能一眼看出来。
            tabs_by_profile: dict[str, list[dict]] = {}
            for c in clients:
                tabs_by_profile.setdefault(c["profile_id"], []).append({
                    "url": c.get("url") or "", "active": bool(c.get("active")),
                    "focused": c.get("focused"),
                })
            st = build_status(compute_status("~/.fleet/human-dom-ext", connected_ids=connected))
            for p in st["profiles"]:
                # 实测值：None = 旧扩展未上报（不是 false！），调用方据此判断"能不能当判据用"
                if p["profile_id"] in wd:
                    p["webdriver"] = wd.get(p["profile_id"])
                tabs = tabs_by_profile.get(p["profile_id"], [])
                p["tabs_connected"] = len(tabs)
                p["tabs"] = tabs
                if p.get("connected") and not tabs:
                    p["desync_hint"] = ("扩展已连接但**没有可用标签页**：服务重启后旧页面的 content script "
                                        "不会自动重连，按 F5 刷新目标任务页即可")
            for p in st["profiles"]:              # 观测: 每 profile 带上 focused(带外查; 未连/旧扩展→None; 不影响 installed/connected)
                p["focused"] = bridge.focus_state(p["profile_id"])
                # 扩展协议版本：**工具存在 ≠ 能力可用**，这里把"客户端支持到哪一版"直接报出来。
                ver = bridge.client_ext_version(p["profile_id"]) if p.get("connected") else None
                p["ext_version"] = ver
                p["ext_ok"] = (ver is not None and int(ver) >= EXT_VERSION) if ver is not None else None
            return st

        @mcp.tool
        async def human_dom_focused(profile: str = "") -> dict:
            """前台检查(带外, Class C, 取代截图目测作首选): 该 profile 活跃 tab 是否真持焦点(document.hasFocus())。
            focused=True → 可直接 OS 操作; False → human_browser_open(profile, activate=True) 拉回后复查;
            None → 拿不到信号(未连桥 / chrome:// / 非 Chrome / 旧扩展未上报) → 调用方回落 take_screenshot(spec §5.2/§6.4)。
            省略 profile 走与 locate/tap/fill 相同的 resolve_profile_id(继承活跃 operator)。"""
            pid = resolve_profile_id(bridge, profile)
            f = bridge.focus_state(pid)
            reason = "focused" if f is True else ("not_focused" if f is False else "no_signal")
            return {"ok": True, "focused": f, "profile": pid, "reason": reason}

        return ["human_dom_locate", "human_dom_tap", "human_dom_fill", "human_dom_status",
                "human_dom_focused", "human_dom_read", "human_dom_set_file",
                "human_dom_scroll_into_view", "human_dom_read_images",
                "human_dom_blocks", "human_dom_caret", "human_dom_select_block",
                "human_dom_activate_tab", "human_dom_hover", "human_dom_overlays",
                "human_dom_dismiss_overlay"]
