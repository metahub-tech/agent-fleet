"""生成某 profile 专属的 human_dom 扩展目录(烤入 port+profile_id)+ meta.json。"""
from __future__ import annotations
import hashlib, json, shutil
from pathlib import Path

_TEMPLATE = Path(__file__).resolve().parent / "extension"


def template_hash(template_dir=None) -> str:
    """content.js 模板内容 hash —— 模板改了(如 R1/R3 改 content.js)时, 让 _ensure_human_dom_ext
    识别出已烤副本过时并重烤; 否则老副本的旧 content.js 不会被更新(改了不生效)。"""
    tpl = Path(template_dir) if template_dir else _TEMPLATE
    try:
        return hashlib.sha1((tpl / "content.js").read_bytes()).hexdigest()[:12]
    except Exception:
        return ""


def prepare_extension(out_dir: str, bridge_port: int, profile_id: str, template_dir=None) -> str:
    tpl = Path(template_dir) if template_dir else _TEMPLATE
    out = Path(out_dir)
    # 重烤会 rmtree —— 必须保住 `loaded.json`：它记录"这个副本曾被装进 Chrome"，
    # 删掉会让 human_dom_status 在同一台正在跑的浏览器上显示 `installed=false`（说谎）。
    # 2026-11-28 实测踩到：无端口模式下没有 CDP 安装步骤去重写该标记，重烤一次状态就翻。
    prev_loaded = None
    try:
        marker = out / "loaded.json"
        if marker.exists():
            prev_loaded = marker.read_text(encoding="utf-8")
    except Exception:
        prev_loaded = None
    if out.exists():
        shutil.rmtree(out)
    shutil.copytree(tpl, out)
    cjs = out / "content.js"
    # 必须显式 utf-8: content.js 含中文注释, Windows 默认 GBK 编码读会 UnicodeDecodeError(真机踩过)。
    s = cjs.read_text(encoding="utf-8")
    s = s.replace("__AF_PORT__", str(int(bridge_port)))
    # 用 json.dumps 替换整个带引号的占位符 -> 合法 JS 字符串字面量,
    # 避免 profile_id 含双引号/反斜杠时破坏 content.js 语法。
    s = s.replace('"__AF_PROFILE_ID__"', json.dumps(profile_id))
    cjs.write_text(s, encoding="utf-8")
    baked = cjs.read_text(encoding="utf-8")
    assert "__AF_PORT__" not in baked and "__AF_PROFILE_ID__" not in baked, \
        "prepare_extension: 占位未完全替换(模板格式变了?)"
    (out / "meta.json").write_text(
        json.dumps({"profile_id": profile_id, "bridge_port": int(bridge_port),
                    "tpl_hash": template_hash(template_dir)}), encoding="utf-8")
    if prev_loaded:
        try:
            (out / "loaded.json").write_text(prev_loaded, encoding="utf-8")
        except Exception:
            pass
    return str(out)
