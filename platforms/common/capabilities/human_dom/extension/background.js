// 扩展后台：只做"把某个标签页切到前台"这一件事（无 CDP 模式下的刚需）。
// 为什么需要它：content script 不能调用 chrome.tabs；只有扩展页/后台能。
// 权限：激活自己的标签页不需要 "tabs" 权限（"tabs" 只影响 url/title 等敏感字段的读取），
//      这里用 sender.tab / tabs.query 的 id 与 url（url 需要 "tabs" 才能读全，见 manifest）。
chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
  if (!msg || typeof msg !== "object") return;

  // 1) 让"发消息的这个标签页"自己到前台（用于 open 后校准）
  if (msg.type === "activate_me") {
    const tab = sender.tab;
    if (!tab) { sendResponse({ ok: false, reason: "no_sender_tab" }); return; }
    chrome.tabs.update(tab.id, { active: true }, () => {
      const err = chrome.runtime.lastError;
      chrome.windows.update(tab.windowId, { focused: true }, () => {
        sendResponse({ ok: !err, tab_id: tab.id, url: tab.url || "",
                       error: err && err.message });
      });
    });
    return true;                      // 异步响应
  }

  // 2) 按 url 子串找标签页并切前台
  if (msg.type === "activate_url") {
    // tab_id 直选（多标签同 URL 时唯一确定的办法）
    if (msg.tab_id) {
      chrome.tabs.update(Number(msg.tab_id), { active: true }, () => {
        const err = chrome.runtime.lastError;
        chrome.tabs.get(Number(msg.tab_id), (tab) => {
          chrome.windows.update(tab.windowId, { focused: true }, () => {
            sendResponse({ ok: !err, tab_id: Number(msg.tab_id), url: (tab && tab.url) || "",
                           error: err && err.message });
          });
        });
      });
      return true;
    }
    const needle = String(msg.url_substring || "").toLowerCase();
    if (!needle) { sendResponse({ ok: false, reason: "bad_request" }); return; }
    chrome.tabs.query({}, (tabs) => {
      const hits = (tabs || []).filter(t => String(t.url || "").toLowerCase().includes(needle));
      if (!hits.length) { sendResponse({ ok: false, reason: "not_found", count: 0 }); return; }
      if (hits.length > 1) {
        const pick = Number.isInteger(msg.pick) ? msg.pick : -1;
        if (pick < 0 || pick >= hits.length) {
          sendResponse({ ok: false, reason: "ambiguous", count: hits.length,
                         candidates: hits.slice(0, 8).map(t => ({ tab_id: t.id, url: t.url })),
                         hint: "传 pick=<索引> 或 tab_id=<候选里的 tab_id> 再调一次" });
          return;
        }
        const chosen = hits[pick];
        chrome.tabs.update(chosen.id, { active: true }, () => {
          const err = chrome.runtime.lastError;
          chrome.windows.update(chosen.windowId, { focused: true }, () => {
            sendResponse({ ok: !err, tab_id: chosen.id, url: chosen.url || "",
                           picked: pick, error: err && err.message });
          });
        });
        return;
      }
      const tab = hits[0];
      chrome.tabs.update(tab.id, { active: true }, () => {
        const err = chrome.runtime.lastError;
        chrome.windows.update(tab.windowId, { focused: true }, () => {
          sendResponse({ ok: !err, tab_id: tab.id, url: tab.url || "",
                         error: err && err.message });
        });
      });
    });
    return true;
  }
});
