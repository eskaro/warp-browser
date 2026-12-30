// WARP: обход бага WebKitGTK 2.54 — если страницей управляет service worker,
// POST-запросы уходят без кук: ломается вход в Nextcloud и другие формы логина.
// Снимаем регистрации и запрещаем регистрировать новые.
(() => {
  const sw = navigator.serviceWorker;
  if (!sw || window.__warpSwFix) return;
  window.__warpSwFix = true;
  try { sw.getRegistrations().then((rs) => rs.forEach((r) => r.unregister())).catch(() => {}); } catch (e) {}
  const nope = () => Promise.reject(new Error("service workers disabled in WARP"));
  try {
    Object.defineProperty(sw, "register", { value: nope, configurable: true, writable: true });
  } catch (e) {
    try { sw.register = nope; } catch (x) {}
  }
})();
