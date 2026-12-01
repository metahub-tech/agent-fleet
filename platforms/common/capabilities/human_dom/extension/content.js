// 只读铁律: 绝不 .click()/.value=/派发事件/改 DOM。端口/token 由 install 脚本注入占位常量。
const PORT = (__AF_PORT__ || 8779), TOKEN = (window.__AF_HUMAN_DOM_TOKEN__ || "");
const PROFILE_ID = ("__AF_PROFILE_ID__" || "default");
function geom(){return {screenX, screenY, innerW:innerWidth, innerH:innerHeight,
  outerW:outerWidth, outerH:outerHeight, dpr:devicePixelRatio, scrollX, scrollY};}
// R1: 补读 data-placeholder / aria-placeholder —— ProseMirror/CodeMirror 等的占位在这两个属性里
// (真编辑体 innerText 空), 不读就永远 locate 不到(AgentHub #100 公众号标题 blocker)。仍只读、不改 DOM。
// ★ 逐项先 trim 再判真假, 取第一个非空白来源: 真编辑体 innerText 常是纯空白("\n", 是 truthy 字符串),
//   若对整条 || 链最后统一 trim 会在 innerText 处短路、永远读不到 data-placeholder(标题 blocker 不修反漏)。
function visibleText(el){
  const srcs=[el.innerText, el.value, el.getAttribute("aria-label"), el.getAttribute("placeholder"),
    el.getAttribute("data-placeholder"), el.getAttribute("aria-placeholder"), el.getAttribute("title")];
  for(const s of srcs){const t=(s||"").trim(); if(t) return t;}
  return "";
}
// R4: 更完整的可及名 —— 既有 visibleText 链【完全不动】, 仅在其返回空时追加 fallback:
//   aria-labelledby → 自身 alt → 浅层后代(img[alt]/[aria-label]/svg title)。把带可及名的图标入口
//   (如 <div role=button><img alt=视频>)从 vision 兜底拉回 DOM 定位。仍只读, 绝不改 DOM。
//   顺序: 既有链非空即返回(零回归关键), 空才走新源; labelledby 优先于后代(显式名更权威)。
//   后代限浅层(1-2 层)防深层无关配图 alt; 确切层级 Phase B 取证真实 DOM 后定稿。
function accessibleName(el){
  const own = visibleText(el);
  if(own) return own;                                    // 既有非空结果原样返回
  const lb = el.getAttribute("aria-labelledby");
  if(lb){
    const t = lb.split(/\s+/).map(id=>{const r=document.getElementById(id); return r?visibleText(r):"";})
      .filter(Boolean).join(" ").trim();                 // getElementById 可能 null → 跳过
    if(t) return t;
  }
  const alt = (el.getAttribute("alt")||"").trim();       // el 本身是 <img>
  if(alt) return alt;
  const img = el.querySelector(":scope > img[alt], :scope > * > img[alt]");
  if(img){const t=(img.getAttribute("alt")||"").trim(); if(t) return t;}
  const al = el.querySelector(":scope > [aria-label], :scope > * > [aria-label]");
  if(al){const t=(al.getAttribute("aria-label")||"").trim(); if(t) return t;}
  const sv = el.querySelector(":scope svg title, :scope > title");  // 后代 svg title, 或 el 本身是 svg
  if(sv){const t=(sv.textContent||"").trim(); if(t) return t;}
  return "";
}
// R3: 真可编辑(contenteditable=true / input / textarea)判定, 排在 ce=false 占位 widget 前, 避免
// fill 打在占位壳上(ProseMirror 的占位 div 是 contenteditable=false 的 widget)。
function isEditable(el){return el.isContentEditable ||
  ["input","textarea","select"].includes(el.tagName.toLowerCase());}
function matchAll(query, css, max){
  const pool = css ? [...document.querySelectorAll(css)]
    : [...document.querySelectorAll('a,button,input,textarea,[role],[onclick],[contenteditable],[aria-label],[aria-labelledby],img[alt]')];
  const q = (query||"").toLowerCase(), raw=[];
  for(const el of pool){
    const txt = accessibleName(el); if(!txt && !css) continue;
    if(css || txt.toLowerCase().includes(q)){
      const r = el.getBoundingClientRect();
      if(r.width===0||r.height===0) continue;
      raw.push({el, text:txt, role:el.getAttribute("role")||el.tagName.toLowerCase(),
        rectViewport:{left:r.left,top:r.top,width:r.width,height:r.height},
        visible:true, clickable:!el.disabled, editable:isEditable(el),
        _exact: txt.toLowerCase()===q, _editable: isEditable(el)?1:0});
    }
  }
  // R4: DOM-包含去重 —— 同可及名且被【同名 DOM 祖先】包含的候选丢掉, 只留外层可点容器
  //     (防 <div role=button><img alt=视频> 的 div 与 img 双命中)。【绝不按中心距】: 会误并相邻不同图标。
  const out = raw.filter((c)=> !raw.some((o)=> o!==c && o.text===c.text && o.el!==c.el && o.el.contains(c.el)));
  out.forEach(c=>{ delete c.el; });                       // el 仅用于去重, 不入契约
  // R3: 先按【可编辑】排(真编辑体 > 占位 widget), 再按 exact 精确匹配排。
  out.sort((a,b)=>(b._editable-a._editable)||(b._exact-a._exact)); return out.slice(0,max);
}
function visibleSample(n){return [...document.querySelectorAll('a,button,[role],input,textarea,[aria-label],[aria-labelledby],img[alt]')]
  .slice(0,40).map(accessibleName).filter(Boolean).slice(0,n);}
// ── read / set_file（W3，2026-11-28）─────────────────────────────────────────
// 定位铁律不变：这里【只读】DOM；set_file 是唯一会改页面的 op，且只在调用方显式要求时执行。
// frame：顶层 content script 可直接取同源 iframe 的 contentDocument；跨域明确报 cross_origin_frame。
function readRoot(m){
  const spec = m.frame;
  if(spec === undefined || spec === null || spec === "") return {doc:document, url:location.href, used:""};
  let fr = null;
  try{
    if(typeof spec === "number") fr = document.querySelectorAll("iframe")[spec];
    else fr = document.querySelector(String(spec.selector || spec));
  }catch(e){ return {error:"bad_frame_selector"}; }
  if(!fr) return {error:"frame_not_found"};
  const used = (typeof spec === "number") ? ("#" + spec) : String(spec.selector || spec);
  let doc = null;
  try{ doc = fr.contentDocument; }catch(e){ doc = null; }
  if(!doc) return {error:"cross_origin_frame"};
  // 注意：iframe src="" 的 document.URL 会继承顶层 URL（CKEditor 4 就是这种），
  // 所以 **frame_url 不能用来判断"是否真的进了 iframe"** —— 用 `frame_used` + 内容本身判。
  return {doc, url: doc.URL || "", used};
}
function nodesOf(root, sel){
  try{ return [...root.querySelectorAll(sel)]; }catch(e){ return []; }
}
function isVisible(el){
  try{ const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0; }catch(e){ return false; }
}
function scrollTarget(m){
  // 支持 selector（css）或 query（可见文本，取**面积最小**的命中，通常是最内层那个）
  const sel = String(m.selector || "").trim();
  if(sel){ try{ return document.querySelector(sel); }catch(e){ return null; } }
  const q = String(m.query || "").trim().toLowerCase();
  if(!q) return null;
  let best = null, bestArea = Infinity;
  for(const el of document.querySelectorAll("body *")){
    const txt = (el.innerText || el.textContent || "").trim();
    if(!txt || !txt.toLowerCase().includes(q)) continue;
    const r = el.getBoundingClientRect();
    if(r.width <= 0 || r.height <= 0) continue;
    const area = r.width * r.height;
    if(area < bestArea){ best = el; bestArea = area; }
  }
  return best;
}
// ── 编辑器内定位：块枚举 / caret / 选块（2026-11-29 真机缺口）──────────────
// 背景：公众号 .ProseMirror 里的段落用 query 命中后 rect 可能是 0×0（克隆/虚拟节点），
// 于是"点段落"没有落点、图片总落到粘贴末尾。这里提供按**块索引**定位的最小白名单。
const _BLOCK_TAGS = /^(P|DIV|H1|H2|H3|H4|H5|H6|LI|BLOCKQUOTE|PRE|FIGURE|TABLE|UL|OL|HR|IMG)$/;
function _editorRoot(sel){
  const s = String(sel || "").trim();
  if(s){ try{ return document.querySelector(s); }catch(e){ return null; } }
  const cands = document.querySelectorAll('[contenteditable="true"], .ProseMirror, .DraftEditor-root, .CodeMirror');
  return cands.length ? cands[cands.length - 1] : null;
}
function _blockChildren(root){
  const out = [];
  for(const el of (root && root.children) || []){
    if(_BLOCK_TAGS.test(el.tagName)) out.push(el);
  }
  return out;
}
function _rectPayload(r){
  return {left: r.left, top: r.top, width: r.width, height: r.height};
}
// ── 遮挡弹层：检测与关闭（2026-11-29 真机：功能引导蒙层挡住封面「替换」）──────
// 判据：`position:fixed` + 覆盖较大视口面积 + 高 z-index 的节点（常见 portal 到 body 顶层）。
// 只读模式返回候选与其中的按钮；dismiss 只点**明确的关闭类文案**（我知道了/知道了/关闭/跳过/×）。
const _DISMISS_TEXTS = ["我知道了", "知道了", "知道了，下次再说", "关闭", "跳过", "不再提示", "取消", "×", "x"];
function _overlayCandidates(){
  const out = [];
  for(const el of document.body ? document.body.querySelectorAll("div,section,aside") : []){
    let cs;
    try{ cs = getComputedStyle(el); }catch(e){ continue; }
    if(cs.position !== "fixed" && cs.position !== "absolute") continue;
    const r = el.getBoundingClientRect();
    const area = r.width * r.height;
    const vp = Math.max(1, innerWidth * innerHeight);
    if(area / vp < 0.25) continue;                      // 盖住 <25% 视口的不算遮挡层
    const zi = parseInt(cs.zIndex, 10);
    if(Number.isFinite(zi) && zi < 10) continue;         // 低层级的不像蒙层
    out.push({el, rect: r, z: Number.isFinite(zi) ? zi : 0, area});
  }
  // 面积大、z 高的排前面；同一节点被祖先覆盖时去掉祖先（保留最上层的小层）
  out.sort((a, b) => (b.z - a.z) || (b.area - a.area));
  return out.slice(0, 5);
}
function _dismissButtons(overlayEl){
  const res = [];
  const nodes = overlayEl.querySelectorAll("button,a,span,div,[role=button]");
  for(const el of nodes){
    const txt = String(el.innerText || el.textContent || "").replace(/\s+/g, " ").trim();
    if(!txt || txt.length > 12) continue;
    const hit = _DISMISS_TEXTS.find(x => txt === x || txt.includes(x));
    if(!hit) continue;
    const r = el.getBoundingClientRect();
    if(r.width <= 0 || r.height <= 0) continue;
    res.push({text: txt, matched: hit, box: _rectPayload(r), tag: el.tagName.toLowerCase()});
  }
  // 去重（同文案取面积最小 = 最可能是按钮本身）
  const seen = new Set(), uniq = [];
  for(const b of res.sort((a, b) => (a.box.width * a.box.height) - (b.box.width * b.box.height))){
    if(seen.has(b.text)) continue;
    seen.add(b.text); uniq.push(b);
  }
  return uniq.slice(0, 6);
}
function domOverlays(m){
  const cands = _overlayCandidates();
  return {ok:true, count: cands.length,
          overlays: cands.map((c, i) => ({
            index: i, box: _rectPayload(c.rect), z: c.z,
            area_ratio: +(c.area / Math.max(1, innerWidth * innerHeight)).toFixed(2),
            text: String(c.el.innerText || "").replace(/\s+/g, " ").trim().slice(0, 120),
            dismiss_buttons: _dismissButtons(c.el)
          })),
          geom: geom()};
}
function domDismissOverlay(m){
  const cands = _overlayCandidates();
  if(!cands.length) return {ok:true, dismissed: 0, note:"no overlay"};
  const idx = Number.isInteger(m.index) ? m.index : 0;
  const target = cands[Math.min(idx, cands.length - 1)];
  const buttons = _dismissButtons(target.el);
  if(!buttons.length) return {ok:false, reason:"no_dismiss_button", count: cands.length,
                              text: String(target.el.innerText || "").slice(0, 120)};
  const b = buttons[0];
  const g = geom();
  const cx = b.box.left + b.box.width / 2, cy = b.box.top + b.box.height / 2;
  return {ok:true, dismissed: 1, button: b,
          // 屏幕坐标（screenY + chrome + top），由服务端/调用方直接 tap
          vp: [cx, cy], chrome_px: (g.outerH - g.innerH), geom: g};
}

function domBlocks(m){
  const root = _editorRoot(m.selector);
  if(!root) return {ok:false, reason:"not_found"};
  const limit = Math.max(1, Math.min(300, Number(m.limit || 200)));
  const blocks = _blockChildren(root).map((el, i) => {
    const r = el.getBoundingClientRect();
    return {index: i, tag: el.tagName.toLowerCase(),
            text: String(el.innerText || el.textContent || "").replace(/\s+/g, " ").trim().slice(0, 80),
            box: _rectPayload(r), visible: r.width > 0 && r.height > 0,
            isImage: el.tagName === "IMG" || !!el.querySelector("img")};
  });
  return {ok:true, count: blocks.length, blocks: blocks.slice(0, limit),
          truncated: blocks.length > limit, root_tag: root.tagName.toLowerCase(),
          root_box: _rectPayload(root.getBoundingClientRect()), geom: geom()};
}
function domCaret(m){
  const root = _editorRoot(m.selector);
  if(!root) return {ok:false, reason:"not_found"};
  const blocks = _blockChildren(root);
  const idx = Number.isInteger(m.index) ? m.index : 0;
  if(idx < 0 || idx >= blocks.length){
    return {ok:false, reason:"index_out_of_range", count: blocks.length};
  }
  const el = blocks[idx];
  const mode = String(m.mode || "end");
  try{
    const range = document.createRange();
    range.selectNodeContents(el);
    range.collapse(mode === "start");
    const sel = window.getSelection();
    sel.removeAllRanges(); sel.addRange(range);
    if(root.focus) root.focus();
    const r = range.getBoundingClientRect();
    return {ok:true, index: idx, mode, tag: el.tagName.toLowerCase(),
            text: String(el.innerText || "").replace(/\s+/g, " ").trim().slice(0, 80),
            caret_box: _rectPayload(r), geom: geom()};
  }catch(e){
    return {ok:false, reason:"caret_failed", error: String(e && e.message || e)};
  }
}
function domSelectBlock(m){
  const root = _editorRoot(m.selector);
  if(!root) return {ok:false, reason:"not_found"};
  const blocks = _blockChildren(root);
  const idx = Number.isInteger(m.index) ? m.index : 0;
  if(idx < 0 || idx >= blocks.length){
    return {ok:false, reason:"index_out_of_range", count: blocks.length};
  }
  const el = blocks[idx];
  try{
    const range = document.createRange();
    range.selectNode(el);
    const sel = window.getSelection();
    sel.removeAllRanges(); sel.addRange(range);
    if(root.focus) root.focus();
    const r = el.getBoundingClientRect();
    return {ok:true, index: idx, tag: el.tagName.toLowerCase(),
            selected_text: String(el.innerText || "").slice(0, 200),
            box: _rectPayload(r), geom: geom(),
            hint: "已选中该块；要删除就紧接一次 press_key('delete')（由 OS 层发送真实按键）"};
  }catch(e){
    return {ok:false, reason:"select_failed", error: String(e && e.message || e)};
  }
}

function domReadImages(m){
  // 读"人能看到的那件事"：页面/区域内有哪些**真图片**（img + CSS 背景图），带 box 与自然尺寸。
  // 为什么不能只靠文本判据：公众号"拖拽或选择封面"这段文案**一直存在于 DOM**（哪怕封面已设成图），
  // 用文本判断会误判"没设"；骨架占位也可能是 img。判据要锚在"区域里是否出现真图"上。
  const scope = (function(){
    const sel = String(m.selector || "").trim();
    if(!sel) return document;
    try{ return document.querySelector(sel); }catch(e){ return null; }
  })();
  if(!scope) return {ok:false, reason:"not_found"};
  // region 用**屏幕坐标**（与 tap 同空间）；内部比较用视口坐标，这里先换算。
  // 真机教训：文档说"屏幕像素"、实现却直接和 getBoundingClientRect() 比（视口），
  // 一旦页面滚动过就对不上——而滚动恰恰是这个工具最常见的用法。
  let region = null;
  if(Array.isArray(m.region) && m.region.length === 4){
    const g = geom();
    const chrome = (g.outerH - g.innerH);
    region = [Number(m.region[0]) - g.screenX,
              Number(m.region[1]) - g.screenY - chrome,
              Number(m.region[2]) - g.screenX,
              Number(m.region[3]) - g.screenY - chrome];
  }
  const limit = Math.max(1, Math.min(200, Number(m.limit || 50)));
  const out = [];
  const seen = new Set();
  function inRegion(r){ return !region || (r.right > region[0] && r.left < region[2] && r.bottom > region[1] && r.top < region[3]); }
  function push(el, src, kind){
    const r = el.getBoundingClientRect();
    if(r.width <= 0 || r.height <= 0) return;
    if(!inRegion(r)) return;
    const key = src + "@" + Math.round(r.left) + "," + Math.round(r.top);
    if(seen.has(key)) return;
    seen.add(key);
    out.push({src, kind, box:{left:r.left, top:r.top, width:r.width, height:r.height},
              natural:{w: el.naturalWidth || null, h: el.naturalHeight || null},
              alt: el.getAttribute ? (el.getAttribute("alt") || "") : "",
              visible: true});
  }
  for(const img of scope.querySelectorAll ? scope.querySelectorAll("img") : []){
    push(img, img.currentSrc || img.src || "", "img");
  }
  // CSS 背景图（封面区常用 background-image；data: 与相对路径都要保留原始值）
  for(const el of scope.querySelectorAll ? scope.querySelectorAll("*") : []){
    let bg = "";
    try{ bg = getComputedStyle(el).backgroundImage || ""; }catch(e){ bg = ""; }
    if(bg && bg !== "none"){
      const mm = bg.match(/url\(["']?(.*?)["']?\)/);
      if(mm) push(el, mm[1], "background");
    }
  }
  out.sort((a,b)=> (b.box.width*b.box.height) - (a.box.width*a.box.height));   // 大图在前
  return {ok:true, images: out.slice(0, limit), count: out.length, truncated: out.length > limit,
          frame_url: location.href};
}

function _nearMisses(query, limit){
  // "找不到"时给**近邻候选**：按 query 前 2 个字做包含匹配，返回可见元素的文本片段+box。
  // 真机（2026-12-01）：`hover("内容管理")` 返回 not_found，实际侧栏文案是"内容与互动"——
  // 只报 not_found 会让人以为是"元素不在池里"，而其实是**文案不一致**。
  const q = String(query || "").trim();
  if(q.length < 2) return [];
  const head = q.slice(0, 2).toLowerCase();
  const out = [], seen = new Set();
  for(const el of document.querySelectorAll("body *")){
    const txt = String(el.innerText || "").replace(/\s+/g, " ").trim();
    if(!txt || !txt.toLowerCase().includes(head)) continue;
    const r = el.getBoundingClientRect();
    if(r.width <= 0 || r.height <= 0) continue;
    const key = txt.slice(0, 40);
    if(seen.has(key)) continue;
    seen.add(key);
    out.push({text: txt.slice(0, 80), tag: el.tagName.toLowerCase(),
              box: {left: r.left, top: r.top, width: r.width, height: r.height},
              area: Math.round(r.width * r.height)});
  }
  out.sort((a, b) => a.area - b.area);       // 面积小的更像"那个按钮"
  return out.slice(0, limit || 8).map(x => { delete x.area; return x; });
}


function domScrollIntoView(m){
  const el = scrollTarget(m);
  if(!el) return Object.assign(_notFound(m, {near_misses: _nearMisses(m.query, 8)}), {ok:false});
  const block = String(m.block || "center");
  const before = window.scrollY;
  try{ el.scrollIntoView({block, inline:"nearest", behavior:"instant"}); }
  catch(e){ try{ el.scrollIntoView(); }catch(e2){ return {ok:false, reason:"scroll_failed"}; } }
  const r = el.getBoundingClientRect();
  return {ok:true,
          value:{left:r.left, top:r.top, width:r.width, height:r.height},
          geom: geom(),
          in_viewport: r.top >= 0 && r.left >= 0 && r.bottom <= innerHeight && r.right <= innerWidth,
          scroll_y: window.scrollY, scroll_delta: window.scrollY - before,
          tag: el.tagName.toLowerCase()};
}

function _pageState(){
  // "元素找不到"有两种完全不同的原因：页面正在导航/白屏（等一下就好） vs 真的没有（要改选择器）。
  // 只给 reason:"not_found" 会让调用方分不清"重试"还是"改选择器"（真机 2026-12-01）。
  try{
    return {readyState: String(document.readyState || ""),
            url: String(location.href || ""),
            body_len: document.body ? String(document.body.innerText || "").length : 0};
  }catch(e){ return {readyState: "", url: "", body_len: 0}; }
}
function _notFound(m, extra){
  const st = _pageState();
  const loading = st.readyState && st.readyState !== "complete";
  const blank = st.body_len === 0;
  const reason = (loading || blank) ? "page_navigating" : "not_found";
  return Object.assign({ok:false, reason, readyState: st.readyState, page_url: st.url,
                        body_len: st.body_len, selector: (m && (m.selector || m.frame)) || ""},
                       extra || {});
}
function domRead(m){
  const sel = String(m.selector || "").trim();
  if(!sel) return {ok:false, reason:"bad_request", error:"selector 必填"};
  const rootInfo = readRoot(m);
  if(rootInfo.error) return Object.assign(_notFound(m, {frame_error: rootInfo.error}), {ok:false});
  const doc = rootInfo.doc;
  let els = nodesOf(doc, sel);
  const f = m.filter || null;
  if(f){
    if(f.visible === true) els = els.filter(isVisible);
    if(f.attr){
      els = els.filter(el=>{
        const v = el.getAttribute(String(f.attr));
        if(v === null || v === undefined) return false;
        if(f.nonEmpty && !String(v).trim()) return false;
        if(f.equals !== undefined && String(v) !== String(f.equals)) return false;
        return true;
      });
    }
  }
  const mode = String(m.mode || "text");
  if(mode === "count" || mode === "exists"){
    const matched = els.slice(0, 20).map(el=>({text:(el.innerText || el.textContent || "").trim().slice(0,80),
      attr: f && f.attr ? el.getAttribute(String(f.attr)) : undefined}));
    return {ok:true, count: els.length, matched, matched_total: els.length,
            frame_url: rootInfo.url, frame_used: rootInfo.used || "", in_frame: !!rootInfo.used};
  }
  const idxWanted = Number.isInteger(m.index) ? m.index : -1;
  const el = idxWanted >= 0 ? els[idxWanted] : els[0];
  if(!el) return (Number.isInteger(m.index) && m.index >= 0)
    ? {ok:false, reason:"index_out_of_range", count: els.length, frame_url:rootInfo.url,
       frame_used: rootInfo.used || "", in_frame: !!rootInfo.used}
    : Object.assign(_notFound(m, {count: 0, frame_url: rootInfo.url,
                                  frame_used: rootInfo.used || "", in_frame: !!rootInfo.used}),
                    {ok:false});
  if(mode === "value") return {ok:true, value:String(el.value ?? ""), frame_url:rootInfo.url};
  if(mode === "attr"){
    const name = String(m.attr || (f && f.attr) || "");
    if(!name) return {ok:false, reason:"bad_request", error:"mode=attr 需要 attr"};
    return {ok:true, value:el.getAttribute(name), frame_url:rootInfo.url};
  }
  if(mode === "html"){
    const raw = String(el.innerHTML ?? "");
    const limit = Number(m.max_chars || 20000);
    return {ok:true, value: raw.slice(0, limit), length: Math.min(raw.length, limit),
            total_length: raw.length, truncated: raw.length > limit, frame_url:rootInfo.url,
            frame_used: rootInfo.used || "", in_frame: !!rootInfo.used};
  }
  if(mode === "attrs"){
    const names = (Array.isArray(m.attrs) && m.attrs.length)
      ? m.attrs.map(String) : ["src","href","alt","title","class","id","value"];
    const out = {};
    for(const n of names) out[n] = el.getAttribute(n);
    return {ok:true, value: out, tag: el.tagName.toLowerCase(), frame_url:rootInfo.url,
            frame_used: rootInfo.used || "", in_frame: !!rootInfo.used};
  }
  if(mode === "rect"){
    const r = el.getBoundingClientRect();
    // 同时回 geom：坐标换算（viewport→screen）在服务端做，这里只给事实。
    return {ok:true, value:{left:r.left, top:r.top, width:r.width, height:r.height},
            geom: geom(), frame_url:rootInfo.url,
            frame_used: rootInfo.used || "", in_frame: !!rootInfo.used};
  }
  if(mode !== "text"){
    // 未知 mode **一律拒绝**：旧实现静默掉进 text 分支，调用方以为拿到了 html/attrs。
    return {ok:false, reason:"bad_request", error:"unknown mode: " + mode,
            supported:["text","value","count","exists","attr","rect","html","attrs"]};
  }
  // text（默认）：返回**原始文本**，不做归一化、不替调用方数字数（口径是调用方的事）
  const raw = String(el.innerText ?? el.textContent ?? "");
  const limit = Number(m.max_chars || 20000);
  return {ok:true, value: raw.slice(0, limit), length: Math.min(raw.length, limit),
          total_length: raw.length, truncated: raw.length > limit, frame_url: rootInfo.url,
          frame_used: rootInfo.used || "", in_frame: !!rootInfo.used};
}
function domSetFile(m){
  const sel = String(m.selector || "input[type=file]");
  const all = nodesOf(document, sel).filter(el=>String(el.type || "").toLowerCase() === "file");
  const idx = Number(m.index || 0);
  const el = all[idx];
  if(!el) return {ok:false, reason:"file_input_not_found", inputs: all.length};
  let bytes;
  try{
    const bin = atob(String(m.b64 || ""));
    bytes = new Uint8Array(bin.length);
    for(let i=0;i<bin.length;i++) bytes[i] = bin.charCodeAt(i);
  }catch(e){ return {ok:false, reason:"bad_base64"}; }
  const name = String(m.name || "upload.bin");
  const file = new File([bytes], name, {type: String(m.mime || "application/octet-stream")});
  const dt = new DataTransfer();
  dt.items.add(file);
  // 先把"为什么可能塞不进去"的事实取下来（失败时据此给稳定 reason，而不是只说 files:0）
  const rect0 = (function(){ try{ return el.getBoundingClientRect(); }catch(e){ return {width:0,height:0,top:0,left:0}; } })();
  const style = (function(){ try{ return getComputedStyle(el); }catch(e){ return null; } })();
  const hidden = !(rect0.width > 0 && rect0.height > 0) ||
                 (el.offsetParent === null && (!style || style.position !== "fixed")) ||
                 (style && (style.display === "none" || style.visibility === "hidden"));
  const diag = {disabled: !!el.disabled, readonly: !!el.readOnly, hidden,
                rect: {left:rect0.left, top:rect0.top, width:rect0.width, height:rect0.height}};

  if(el.disabled) return Object.assign({ok:false, reason:"input_disabled"}, diag, {files:0});
  if(el.readOnly) return Object.assign({ok:false, reason:"input_readonly"}, diag, {files:0});

  el.files = dt.files;
  el.dispatchEvent(new Event("input", {bubbles:true}));
  el.dispatchEvent(new Event("change", {bubbles:true}));
  // files 必须是**塞完后从 input 读回**的值，不是我们传进去的数量
  const got = el.files ? el.files.length : 0;
  const first = got ? el.files[0] : null;
  if(got !== 1){
    // 赋值被浏览器接受与否只能看回读；hidden 是最常见的拒绝原因（如下拉菜单未展开）
    return Object.assign({ok:false, reason: hidden ? "input_hidden" : "input_rejected",
                          files: got, name: null, size: null, upload_path:"synthetic_change"}, diag);
  }
  return Object.assign({ok:true, files: got, name: first && first.name, size: first && first.size,
                        upload_path: "synthetic_change"}, diag);
}
// screen→viewport 反算（与 _geom.viewport_to_screen 同一套常量：screenY + (outerH-innerH) + top）
function screenToViewport(sx, sy){
  const g = geom();
  const chrome = (g.outerH - g.innerH);
  return {x: Number(sx) - g.screenX, y: Number(sy) - g.screenY - chrome, chrome};
}
function cssPath(el){
  try{
    if(!el || el.nodeType !== 1) return "";
    if(el.id) return "#" + el.id;
    const parts = [];
    let cur = el, depth = 0;
    while(cur && cur.nodeType === 1 && depth < 4){
      let part = cur.tagName.toLowerCase();
      const parent = cur.parentElement;
      if(parent){
        const same = [...parent.children].filter(c => c.tagName === cur.tagName);
        if(same.length > 1) part += ":nth-of-type(" + (same.indexOf(cur) + 1) + ")";
      }
      parts.unshift(part);
      cur = parent; depth++;
    }
    return parts.join(" > ");
  }catch(e){ return ""; }
}
// 锚定"被点到的那个元素"读取——fill 的回读必须用它，不能用"页面某处出现这段文字"
function probeAt(m){
  const p = screenToViewport(m.screen_x, m.screen_y);
  let el = null;
  try{ el = document.elementFromPoint(p.x, p.y); }catch(e){ el = null; }
  if(!el) return {ok:false, reason:"no_element_at_point", vp:[p.x, p.y],
                  geom:geom(), chrome_px:p.chrome};
  const isEditable = !!el.isContentEditable ||
    ["input","textarea"].includes(el.tagName.toLowerCase());
  return {ok:true, tag: el.tagName.toLowerCase(), selector: cssPath(el),
          value: (el.value === undefined ? null : String(el.value)),
          text: String(el.innerText || el.textContent || "").slice(0, 4000),
          editable: isEditable, vp: [p.x, p.y], chrome_px: p.chrome, geom: geom()};
}
// 扩展协议版本：服务端按它判断"客户端是否支持某个 op"（工具存在 ≠ 能力可用）。
// 每当新增/改动 op，**必须 +1**，并同步 human_dom 侧 REQUIRED_EXT_VERSION。
const EXT_VERSION = 9;   // 9: 找不到时回 near_misses 近邻候选（诊断文案不一致）

let ws = null;
function connect(){
  ws = new WebSocket(`ws://127.0.0.1:${PORT}/dom-bridge`);
  ws.onopen = ()=> ws.send(JSON.stringify({type:"auth", token:TOKEN, profile_id:PROFILE_ID,
    ext_version:EXT_VERSION,
    tab_id:String(Date.now()), url:location.href, active:!document.hidden, focused:document.hasFocus(),
    webdriver:navigator.webdriver}));
  ws.onmessage = (ev)=>{
    const m = JSON.parse(ev.data);
    if(m.op==="locate"){
      const cands = matchAll(m.query, m.css, m.max_results||10);
      ws.send(JSON.stringify(cands.length
        ? {id:m.id, ok:true, candidates:cands, viewport:geom()}
        : {id:m.id, ok:false, dom_candidates:visibleSample(8), viewport:geom()}));
      return;
    }
    if(m.op==="read"){ ws.send(JSON.stringify(Object.assign({id:m.id}, domRead(m)))); return; }
    if(m.op==="set_file"){ ws.send(JSON.stringify(Object.assign({id:m.id}, domSetFile(m)))); return; }
    if(m.op==="activate_url"){
      // 无 CDP 模式下唯一可靠的"切到指定标签页"路径：交给后台用 chrome.tabs 处理。
      try{
        chrome.runtime.sendMessage({type:"activate_url", url_substring:m.url_substring || "",
                                    pick: (Number.isInteger(m.pick) ? m.pick : -1),
                                    tab_id: m.tab_id || 0},
          (resp)=>{ ws.send(JSON.stringify(Object.assign({id:m.id}, resp || {ok:false, reason:"no_response"}))); });
      }catch(e){
        ws.send(JSON.stringify({id:m.id, ok:false, reason:"no_extension_context", error:String(e && e.message || e)}));
      }
      return;
    }
    if(m.op==="overlays"){ ws.send(JSON.stringify(Object.assign({id:m.id}, domOverlays(m)))); return; }
    if(m.op==="dismiss_overlay"){ ws.send(JSON.stringify(Object.assign({id:m.id}, domDismissOverlay(m)))); return; }
    if(m.op==="blocks"){ ws.send(JSON.stringify(Object.assign({id:m.id}, domBlocks(m)))); return; }
    if(m.op==="caret"){ ws.send(JSON.stringify(Object.assign({id:m.id}, domCaret(m)))); return; }
    if(m.op==="select_block"){ ws.send(JSON.stringify(Object.assign({id:m.id}, domSelectBlock(m)))); return; }
    if(m.op==="read_images"){ ws.send(JSON.stringify(Object.assign({id:m.id}, domReadImages(m)))); return; }
    if(m.op==="scroll_into_view"){ ws.send(JSON.stringify(Object.assign({id:m.id}, domScrollIntoView(m)))); return; }
    if(m.op==="probe_at"){ ws.send(JSON.stringify(Object.assign({id:m.id}, probeAt(m)))); return; }
    if(m.op==="geom"){ ws.send(JSON.stringify(Object.assign({id:m.id}, {ok:true, geom:geom()}))); return; }
  };
  ws.onclose = ()=> setTimeout(connect, 1000);
}
// 前后台/焦点切换重报 active+focused(§6.4): active=!hidden 修多 tab 下 locate 派发绑旧 tab;
// focused=document.hasFocus() 供前台检查(切【应用】时 hidden 不变、只有 hasFocus 翻, 故 window
// focus/blur 也挂——visibilitychange 不在切应用时触发, 只挂它会让 focused 陈旧)。窄帧不带
// profile_id 等(ws 连接对象已在桥端标识 client)。仍只读, 不改 DOM(守 :1 铁律)。
function report(){ if(ws && ws.readyState===1)
  ws.send(JSON.stringify({type:"active", active:!document.hidden, focused:document.hasFocus(),
    ext_version:EXT_VERSION, webdriver:navigator.webdriver})); }
document.addEventListener("visibilitychange", report);
window.addEventListener("focus", report);
window.addEventListener("blur", report);
connect();
