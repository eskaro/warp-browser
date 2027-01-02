// WARP: пропуск рекламы на YouTube + SponsorBlock.
// Выполняется в изолированном мире WebKit; сегменты SponsorBlock приходят из Python
// (запрос идёт по хеш-префиксу, сам id видео на сервер не уходит).
(() => {
  if (window.__warpYT) return;
  window.__warpYT = true;

  // --- скрываем рекламные блоки в интерфейсе ---
  const style = document.createElement("style");
  style.textContent = [
    ".ytp-ad-overlay-container", ".ytp-ad-message-container", "#masthead-ad", "#player-ads",
    "ytd-ad-slot-renderer", "ytd-in-feed-ad-layout-renderer", "ytd-banner-promo-renderer",
    "ytd-promoted-sparkles-web-renderer", "ytd-display-ad-renderer", "ytd-statement-banner-renderer",
    "ytd-companion-slot-renderer", "tp-yt-paper-dialog:has(ytd-enforcement-message-view-model)"
  ].join(",") + "{display:none !important}";
  (document.head || document.documentElement).appendChild(style);

  const ask = (obj) => window.webkit.messageHandlers.warp.postMessage(JSON.stringify(obj));
  let segs = [], vid = null, mutedByUs = false, inAd = false, lastSkip = "";

  function videoId() {
    const u = new URL(location.href);
    if (u.pathname === "/watch") return u.searchParams.get("v");
    const m = u.pathname.match(/^\/(shorts|live|embed)\/([\w-]{11})/);
    return m ? m[2] : null;
  }

  async function loadSegments() {
    const id = videoId();
    if (id === vid) return;
    vid = id; segs = [];
    if (!id) return;
    try {
      const reply = await ask({ t: "sb", id });
      const arr = JSON.parse(reply);
      if (vid === id) segs = arr;
    } catch (e) { /* нет сегментов */ }
  }

  function tick() {
    const player = document.querySelector("#movie_player, .html5-video-player");
    const v = document.querySelector("video.html5-main-video") || document.querySelector("video");
    if (!v) return;

    if (player && player.classList.contains("ad-showing")) {
      if (!inAd) { inAd = true; ask({ t: "adskip", url: "https://ads.youtube.com/video-ad" }); }
      const skip = document.querySelector(
        ".ytp-skip-ad-button, .ytp-ad-skip-button, .ytp-ad-skip-button-modern");
      if (skip) skip.click();
      if (isFinite(v.duration) && v.duration > 0 && !v.seeking && v.currentTime < v.duration - 0.5) {
        if (!v.muted) { v.muted = true; mutedByUs = true; }
        v.currentTime = v.duration;
      }
      return;
    }
    inAd = false;
    if (mutedByUs) { v.muted = false; mutedByUs = false; }

    const t = v.currentTime;
    for (const s of segs) {
      if (t >= s[0] && t < s[1] - 0.3) {
        const key = vid + ":" + s[0];
        if (key !== lastSkip) { lastSkip = key; ask({ t: "sbskip", sec: Math.round(s[1] - t) }); }
        v.currentTime = s[1];
        break;
      }
    }
  }

  setInterval(tick, 250);
  setInterval(loadSegments, 1000);
})();
