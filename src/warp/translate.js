// WARP: перевод всей страницы по месту. Изолированный мир; тексты уходят в Python (ответ — JSON-список).
(() => {
  if (window.__warpTR) return;
  window.__warpTR = true;

  const SKIP = new Set(["SCRIPT", "STYLE", "NOSCRIPT", "CODE", "PRE", "TEXTAREA", "INPUT", "SELECT", "OPTION",
                        "SVG", "MATH", "KBD", "SAMP", "TEMPLATE"]);
  let items = [];
  let translated = false;
  const ask = (obj) => window.webkit.messageHandlers.warp.postMessage(JSON.stringify(obj));

  function collect() {
    const out = [];
    if (!document.body) return out;
    const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT, {
      acceptNode(n) {
        const p = n.parentElement;
        if (!p || SKIP.has(p.tagName.toUpperCase()) || p.isContentEditable) return NodeFilter.FILTER_REJECT;
        if (p.closest("[translate=no], .notranslate")) return NodeFilter.FILTER_REJECT;
        const t = n.nodeValue;
        if (!t || t.trim().length < 2 || !/\p{L}/u.test(t)) return NodeFilter.FILTER_REJECT;
        if (typeof p.checkVisibility === "function" && !p.checkVisibility()) return NodeFilter.FILTER_REJECT;
        return NodeFilter.FILTER_ACCEPT;
      },
    });
    while (walker.nextNode()) out.push(walker.currentNode);
    return out;
  }

  window.__warpTranslatePage = async (target) => {
    if (translated) return;
    items = collect().slice(0, 5000).map((node) => ({ node, orig: node.nodeValue }));
    const batches = [];
    let cur = [], len = 0;
    for (const it of items) {
      const t = it.orig.trim();
      if (cur.length >= 60 || len + t.length > 3500) { batches.push(cur); cur = []; len = 0; }
      cur.push(it); len += t.length;
    }
    if (cur.length) batches.push(cur);
    let next = 0, failed = 0;
    const worker = async () => {
      while (next < batches.length) {
        const batch = batches[next++];
        try {
          const res = JSON.parse(await ask({ t: "tr", target, texts: batch.map((i) => i.orig.trim()) }));
          batch.forEach((it, k) => {
            if (res[k]) {
              const m = it.orig.match(/^(\s*)([\s\S]*?)(\s*)$/);
              it.node.nodeValue = m[1] + res[k] + m[3];
            }
          });
        } catch (e) { failed++; }
      }
    };
    await Promise.all([worker(), worker(), worker()]);
    translated = items.length > 0;
    ask({ t: "tr-done", n: items.length, failed });
  };

  window.__warpRestore = () => {
    for (const it of items) { try { it.node.nodeValue = it.orig; } catch (e) {} }
    items = []; translated = false;
  };
})();
