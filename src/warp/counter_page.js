// WARP: страничный мир. Ловит запросы fetch/XHR/sendBeacon, которые WebKit
// отклонил мгновенно (признак блокировки фильтром), и сообщает изолированному скрипту.
(() => {
  if (window.__warpPage) return;
  window.__warpPage = true;
  const FAST = 40; // мс: блокировка срабатывает до обращения к сети
  const emit = (url) => {
    try { document.dispatchEvent(new CustomEvent("warp-blocked", { detail: String(url) })); } catch (e) {}
  };
  const origFetch = window.fetch;
  if (origFetch) {
    window.fetch = function (input) {
      const t0 = performance.now();
      return origFetch.apply(this, arguments).catch((err) => {
        if (err && err.name !== "AbortError" && navigator.onLine && performance.now() - t0 < FAST) {
          emit(typeof input === "string" ? input : (input && input.url) || "");
        }
        throw err;
      });
    };
  }
  const open = XMLHttpRequest.prototype.open, send = XMLHttpRequest.prototype.send;
  XMLHttpRequest.prototype.open = function (m, u) { this.__warpUrl = u; return open.apply(this, arguments); };
  XMLHttpRequest.prototype.send = function () {
    const t0 = performance.now();
    this.addEventListener("error", () => {
      if (navigator.onLine && performance.now() - t0 < FAST) emit(this.__warpUrl);
    });
    return send.apply(this, arguments);
  };
  if (navigator.sendBeacon) {
    const beacon = navigator.sendBeacon;
    navigator.sendBeacon = function (u) {
      const ok = beacon.apply(this, arguments);
      if (ok === false) emit(u);
      return ok;
    };
  }
})();
