// WARP: Intel HD 530 (Skylake) не декодирует VP9 и AV1 аппаратно, а YouTube присылает именно их,
// и два ядра не успевают. Сообщаем сайту, что эти форматы не поддерживаются: он отдаст H.264.
(() => {
  const heavy = /vp0?9|vp8|av01/i;
  for (const name of ["MediaSource", "ManagedMediaSource"]) {
    const MS = window[name];
    if (!MS || !MS.isTypeSupported) continue;
    const orig = MS.isTypeSupported.bind(MS);
    MS.isTypeSupported = (type) => !heavy.test(String(type)) && orig(type);
  }
  const proto = window.HTMLMediaElement && HTMLMediaElement.prototype;
  if (proto) {
    const can = proto.canPlayType;
    proto.canPlayType = function (type) { return heavy.test(String(type)) ? "" : can.call(this, type); };
  }
  const mc = navigator.mediaCapabilities;
  if (mc && mc.decodingInfo) {
    const info = mc.decodingInfo.bind(mc);
    mc.decodingInfo = (cfg) => heavy.test((cfg && cfg.video && cfg.video.contentType) || "")
      ? Promise.resolve({ supported: false, smooth: false, powerEfficient: false })
      : info(cfg);
  }
})();
