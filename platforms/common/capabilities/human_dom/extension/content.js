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
function domRead(m){
  const sel = String(m.selector || "").trim();
  if(!sel) return {ok:false, reason:"bad_request", error:"selector 必填"};
  const rootInfo = readRoot(m);
  if(rootInfo.error) return {ok:false, reason:rootInfo.error};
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
  const el = els[0];
  if(!el) return {ok:false, reason:"not_found", count:0, frame_url:rootInfo.url,
                 frame_used: rootInfo.used || "", in_frame: !!rootInfo.used};
  if(mode === "value") return {ok:true, value:String(el.value ?? ""), frame_url:rootInfo.url};
  if(mode === "attr"){
    const name = String(m.attr || (f && f.attr) || "");
    if(!name) return {ok:false, reason:"bad_request", error:"mode=attr 需要 attr"};
    return {ok:true, value:el.getAttribute(name), frame_url:rootInfo.url};
  }
  if(mode === "rect"){
    const r = el.getBoundingClientRect();
    // 同时回 geom：坐标换算（viewport→screen）在服务端做，这里只给事实。
    return {ok:true, value:{left:r.left, top:r.top, width:r.width, height:r.height},
            geom: geom(), frame_url:rootInfo.url,
            frame_used: rootInfo.used || "", in_frame: !!rootInfo.used};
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
  el.files = dt.files;
  el.dispatchEvent(new Event("input", {bubbles:true}));
  el.dispatchEvent(new Event("change", {bubbles:true}));
  // files 必须是**塞完后从 input 读回**的值，不是我们传进去的数量
  const got = el.files ? el.files.length : 0;
  const first = got ? el.files[0] : null;
  return {ok: got === 1, files: got, name: first && first.name, size: first && first.size,
          upload_path: "synthetic_change"};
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
let ws = null;
function connect(){
  ws = new WebSocket(`ws://127.0.0.1:${PORT}/dom-bridge`);
  ws.onopen = ()=> ws.send(JSON.stringify({type:"auth", token:TOKEN, profile_id:PROFILE_ID,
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
    webdriver:navigator.webdriver})); }
document.addEventListener("visibilitychange", report);
window.addEventListener("focus", report);
window.addEventListener("blur", report);
connect();
