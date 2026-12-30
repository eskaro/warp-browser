// WARP: Web Speech API для страниц (мир страницы). В WebKitGTK распознавания речи нет, поэтому кнопки микрофона
// на сайтах (YouTube, Google и др.) молчат. Этот слой даёт им SpeechRecognition; работа идёт через WARP.
(() => {
  if (window.__warpSpeech) return;
  window.__warpSpeech = true;
  // Google/YouTube сначала спрашивают navigator.permissions.query({name:"microphone"}).
  // В WebKit состояние всегда "prompt", и они показывают «перейдите в настройки браузера»,
  // не вызывая распознавание. Отдаём "granted" только вместо "prompt"; реальное разрешение
  // WARP всё равно спросит своим окном при старте записи.
  try {
    if (navigator.permissions && navigator.permissions.query) {
      const origQuery = navigator.permissions.query;
      navigator.permissions.query = function (desc) {
        let res;
        try {
          res = Reflect.apply(origQuery, navigator.permissions, [desc]);
        } catch (x) {
          return Promise.reject(x);
        }
        const n = desc && String(desc.name || "").toLowerCase();
        if (n !== "microphone") return res;
        return Promise.resolve(res).then((st) => {
          if (!st || st.state !== "prompt") return st;
          const fake = new EventTarget();
          Object.defineProperty(fake, "name", { value: "microphone", enumerable: true });
          Object.defineProperty(fake, "state", { value: "granted", enumerable: true });
          Object.defineProperty(fake, "onchange", { value: null, writable: true, enumerable: true });
          try {
            if (window.PermissionStatus) Object.setPrototypeOf(fake, PermissionStatus.prototype);
          } catch (x) {}
          return fake;
        });
      };
    }
  } catch (e) {}
  // Google/YouTube иначе считают браузер Safari и не включают голосовой поиск
  try {
    const h = location.hostname || "";
    if (/(^|\.)(youtube\.com|googleusercontent\.com)$/i.test(h)) {
      const UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/605.1.15 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/605.1.15";
      Object.defineProperty(navigator, "userAgent", { get: () => UA, configurable: true });
      // Google просит getUserMedia с флагами обработки звука (autoGainControl/noiseSuppression/echoCancellation):
      // в WebKitGTK/GStreamer они могут приводить к «тишине» в потоке — убираем их, звук сырой.
      try {
        if (navigator.mediaDevices && navigator.mediaDevices.getUserMedia) {
          const og = navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices);
          navigator.mediaDevices.getUserMedia = function (c) {
            try {
              if (c && c.audio && typeof c.audio === "object") {
                const a = Object.assign({}, c.audio);
                delete a.autoGainControl;
                delete a.noiseSuppression;
                delete a.echoCancellation;
                c = Object.assign({}, c, { audio: a });
              }
            } catch (x) {}
            return og(c);
          };
        }
      } catch (e) {}
    }
  } catch (e) {}
  // WebKitGTK MediaRecorder ошибочно считает audio/ogg;codecs=vorbis поддерживаемым,
  // но реально пишет 0 байт (а webm/opus пишет нормально). Google-поиск выбирает первый
  // «поддерживаемый» тип → vorbis → «Обработка…» и тишина. Врём только про ogg.
  try {
    const h2 = location.hostname || "";
    if (/(^|\.)(google\.[a-z.]+|youtube\.com)$/i.test(h2) && window.MediaRecorder && MediaRecorder.isTypeSupported) {
      const origITS = MediaRecorder.isTypeSupported.bind(MediaRecorder);
      MediaRecorder.isTypeSupported = function (t) {
        if (/^audio\/ogg.*vorbis/i.test(String(t))) return false;
        return origITS(t);
      };
    }
  } catch (e) {}
  let nextId = 1;
  const live = new Map();
  // Запись разрешаем, если пользователь что-то нажимал на странице за последние 30 секунд
  // (сайты вроде Google запускают распознавание не сразу после клика).
  let lastGesture = 0;
  for (const t of ["pointerdown", "mousedown", "keydown", "touchstart", "click"]) {
    window.addEventListener(t, (e) => { if (e.isTrusted) lastGesture = Date.now(); }, true);
  }
  const hasGesture = () => (navigator.userActivation && navigator.userActivation.isActive) ||
                           (Date.now() - lastGesture < 30000);
  const send = (obj) => {
    try { document.dispatchEvent(new CustomEvent("warp-speech", { detail: JSON.stringify(obj) })); } catch (e) {}
  };
  document.addEventListener("warp-speech-ev", (e) => {
    let d; try { d = JSON.parse(e.detail); } catch (x) { return; }
    const r = live.get(d.id);
    if (r) r._deliver(d);
  });

  class Alt { constructor(t, c) { this.transcript = t; this.confidence = c; } }
  function makeResult(alts) {
    const list = alts.map((a) => new Alt(a.transcript, a.confidence));
    const res = { isFinal: true, length: list.length, item: (i) => list[i] };
    list.forEach((a, i) => { res[i] = a; });
    return res;
  }

  class SpeechRecognition extends EventTarget {
    constructor() {
      super();
      this.lang = ""; this.continuous = false; this.interimResults = false; this.maxAlternatives = 1;
      this.grammars = null; this.serviceURI = "";
      this.onstart = this.onend = this.onerror = this.onresult = this.onnomatch = null;
      this.onspeechstart = this.onspeechend = this.onaudiostart = this.onaudioend = null;
      this._id = 0; this._active = false;
    }
    _fire(type, extra) {
      const ev = new Event(type);
      if (extra) Object.assign(ev, extra);
      try { const h = this["on" + type]; if (typeof h === "function") h.call(this, ev); } catch (e) {}
      this.dispatchEvent(ev);
    }
    _lang() { return this.lang || document.documentElement.lang || ""; }
    start() {
      if (this._active) throw new DOMException("recognition has already started", "InvalidStateError");
      this._active = true; this._id = nextId++; live.set(this._id, this);
      if (!hasGesture()) {  // запись только после действия пользователя
        send({ id: this._id, cmd: "blocked", host: location.origin });
        this._fire("error", { error: "not-allowed", message: "Нужен клик пользователя" });
        this._end();
        return;
      }
      this._fire("start");
      send({ id: this._id, cmd: "start", lang: this._lang(), host: location.origin });
    }
    stop() { if (this._active) send({ id: this._id, cmd: "stop" }); }
    abort() { if (this._active) send({ id: this._id, cmd: "abort" }); }
    _end() { this._active = false; live.delete(this._id); this._fire("end"); }
    _deliver(d) {
      switch (d.type) {
        case "audiostart": case "speechstart": case "speechend": case "audioend":
          this._fire(d.type); break;
        case "result": {
          const results = [makeResult(d.alternatives.slice(0, Math.max(1, this.maxAlternatives || 1)))];
          results.item = (i) => results[i];
          this._fire("result", { resultIndex: 0, results });
          if (this.continuous && this._active) {  // continuous: слушаем следующую фразу, пока не вызовут stop()
            send({ id: this._id, cmd: "start", lang: this._lang(), host: location.origin, again: true });
          } else { this._end(); }
          break;
        }
        case "error": this._fire("error", { error: d.error, message: d.message || "" }); this._end(); break;
        case "end": this._end(); break;
      }
    }
  }
  for (const name of ["SpeechRecognition", "webkitSpeechRecognition"]) {
    try { Object.defineProperty(window, name, { value: SpeechRecognition, configurable: true, writable: true }); } catch (e) {}
  }
  window.SpeechRecognitionEvent = window.webkitSpeechRecognitionEvent = class SpeechRecognitionEvent extends Event {};
})();
