// WARP: изолированный мир. Считает заблокированные ресурсы страницы и шлёт в Python.
// Признак блокировки: у элемента сработал error, а записи о загрузке (Performance) нет.
// Для 404 запись есть, поэтому обычные ошибки не считаются.
(() => {
  if (window.__warpCnt) return;
  window.__warpCnt = true;
  let queue = [], timer = null;
  const flush = () => {
    const urls = queue; queue = []; timer = null;
    try { window.webkit.messageHandlers.warp.postMessage(JSON.stringify({ t: "blocked", urls })); } catch (e) {}
  };
  const push = (u) => {
    queue.push(String(u).slice(0, 300));
    if (!timer) timer = setTimeout(flush, 300);
  };
  window.addEventListener("error", (e) => {
    const t = e.target;
    if (!t || !t.tagName) return;
    const url = t.currentSrc || t.src || t.href;
    if (!url || !/^https?:/.test(url)) return;
    setTimeout(() => {
      if (navigator.onLine && performance.getEntriesByName(url).length === 0) push(url);
    }, 100);
  }, true);
  document.addEventListener("warp-blocked", (e) => push(e.detail));
})();
