// WARP: мост между страницей и Python для голосового ввода (изолированный мир) + вставка надиктованного текста.
(() => {
  if (window.__warpSP) return;
  window.__warpSP = true;
  const post = (o) => { try { window.webkit.messageHandlers.warp.postMessage(JSON.stringify(o)); } catch (e) {} };
  document.addEventListener("warp-speech", (e) => {
    let d; try { d = JSON.parse(e.detail); } catch (x) { return; }
    post(Object.assign({ t: "speech" }, d));
  });
  window.__warpSpeechEv = (json) => {
    document.dispatchEvent(new CustomEvent("warp-speech-ev", { detail: json }));
  };
  const NON_TEXT = ["checkbox", "radio", "button", "submit", "file", "image", "range", "color", "reset"];
  window.__warpInsertText = (text) => {
    const el = document.activeElement;
    if (!el) return false;
    const editable = el.isContentEditable || el.tagName === "TEXTAREA" ||
      (el.tagName === "INPUT" && !NON_TEXT.includes((el.getAttribute("type") || "text").toLowerCase()));
    if (!editable) return false;
    el.focus();
    if (document.execCommand && document.execCommand("insertText", false, text)) return true;
    if ("value" in el) {
      const s = el.selectionStart ?? el.value.length, e = el.selectionEnd ?? s;
      el.setRangeText(text, s, e, "end");
      el.dispatchEvent(new Event("input", { bubbles: true }));
      return true;
    }
    return false;
  };
})();
