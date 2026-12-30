// WARP: страница ⇄ KeePassXC. Изолированный мир.
// 1) window.__warpFill(login, password) — подставляет логин/пароль в форму входа;
// 2) перехват отправки формы с паролем -> предложить сохранить в KeePassXC.
(() => {
  if (window.__warpKP) return;
  window.__warpKP = true;

  const TEXT = ["text", "email", "tel", ""];
  const visible = (el) => {
    const r = el.getBoundingClientRect(), s = getComputedStyle(el);
    return r.width > 0 && r.height > 0 && s.visibility !== "hidden" && s.display !== "none";
  };
  const typeOf = (el) => (el.getAttribute("type") || "text").toLowerCase();
  const setVal = (el, v) => {
    const desc = Object.getOwnPropertyDescriptor(Object.getPrototypeOf(el), "value");
    if (desc && desc.set) desc.set.call(el, v); else el.value = v;
    el.dispatchEvent(new Event("input", { bubbles: true }));
    el.dispatchEvent(new Event("change", { bubbles: true }));
  };
  const userFieldFor = (root, pw) => {
    const inputs = [...root.querySelectorAll("input")].filter((i) => visible(i) && TEXT.includes(typeOf(i)));
    if (pw) {
      const before = inputs.filter((i) => pw.compareDocumentPosition(i) & Node.DOCUMENT_POSITION_PRECEDING);
      return before[before.length - 1] || null;
    }
    return inputs.find((i) => /user|login|email|mail|name/i.test(i.name + i.id + (i.autocomplete || ""))) || inputs[0] || null;
  };

  window.__warpFill = (login, password) => {
    const pw = [...document.querySelectorAll("input[type=password]")].find(visible) || null;
    const user = userFieldFor(pw ? (pw.form || document) : document, pw);
    if (user && login) setVal(user, login);
    if (pw && password) setVal(pw, password);
    return !!(user || pw);
  };

  document.addEventListener("submit", (e) => {
    const f = e.target;
    if (!f || !f.querySelectorAll) return;
    const pw = [...f.querySelectorAll("input[type=password]")].find((i) => i.value);
    if (!pw) return;
    const user = userFieldFor(f, pw);
    try {
      window.webkit.messageHandlers.warp.postMessage(JSON.stringify({
        t: "kp-submit", url: location.href, login: user ? user.value : "", password: pw.value }));
    } catch (err) {}
  }, true);
})();
