"""Голосовой ввод: запись с микрофона (GStreamer), определение конца фразы и распознавание.

Распознавание — публичный речевой эндпоинт Google (тот же, что использует библиотека SpeechRecognition);
звук короткой фразы уходит в Google. Адрес и ключ можно подменить переменными WARP_SPEECH_URL / WARP_SPEECH_KEY.
Источник звука для тестов подменяется WARP_AUDIO_SRC (например: 'filesrc location=x.wav ! wavparse')."""
import json
import os
import threading
import time
import urllib.parse
import urllib.request

import gi

gi.require_version("Gst", "1.0")
from gi.repository import GLib, Gst  # noqa: E402

Gst.init(None)

SPEECH_URL = os.environ.get("WARP_SPEECH_URL", "https://www.google.com/speech-api/v2/recognize")
SPEECH_KEY = os.environ.get("WARP_SPEECH_KEY", "AIzaSyBOti4mM-6x9WDnZIjIeyEU21OpBXqWBgw")

LANGS = [("Русский", "ru-RU"), ("Українська", "uk-UA"), ("English (US)", "en-US"), ("English (UK)", "en-GB"),
         ("Deutsch", "de-DE"), ("Français", "fr-FR"), ("Español", "es-ES"), ("Italiano", "it-IT"),
         ("Polski", "pl-PL"), ("Türkçe", "tr-TR"), ("中文", "zh-CN"), ("日本語", "ja-JP")]


class VoiceError(Exception):
    """code: no-speech | audio-capture | network | aborted"""

    def __init__(self, code, message=""):
        super().__init__(message or code)
        self.code = code


def recognize(flac, lang):
    """FLAC (16 кГц, моно) -> [{'transcript', 'confidence'}, ...]"""
    q = urllib.parse.urlencode({"output": "json", "lang": lang, "key": SPEECH_KEY, "client": "chromium", "pFilter": 0})
    req = urllib.request.Request(f"{SPEECH_URL}?{q}", data=flac, headers={
        "Content-Type": "audio/x-flac; rate=16000", "User-Agent": "Mozilla/5.0 WARP"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            body = r.read().decode("utf-8", "ignore")
    except Exception as e:  # noqa: BLE001
        raise VoiceError("network", f"Служба распознавания недоступна: {e}") from e
    for line in body.splitlines():  # в ответе несколько JSON-строк; нужная — с непустым result
        try:
            data = json.loads(line)
        except ValueError:
            continue
        for res in data.get("result", []):
            alts = [{"transcript": a.get("transcript", ""), "confidence": a.get("confidence", 0.9)}
                    for a in res.get("alternative", []) if a.get("transcript")]
            if alts:
                return alts
    raise VoiceError("no-speech", "Речь не распознана")


class Recorder:
    """Пишет микрофон в FLAC, сам определяет начало и конец фразы по уровню громкости."""

    def __init__(self, on_event, on_done, max_seconds=20, no_speech_seconds=7, silence_ms=1200, on_level=None):
        self.on_event, self.on_done, self.on_level = on_event, on_done, on_level
        self.max_seconds, self.no_speech_seconds, self.silence_ms = max_seconds, no_speech_seconds, silence_ms
        self.chunks = []
        self.speaking = False
        self._levels, self._voice_ms, self._silence_ms = [], 0, 0
        self._finished = False
        self._eos_sent = False
        self._t0 = 0.0
        self._timer = 0
        self.pipe = None

    def start(self):
        src = os.environ.get("WARP_AUDIO_SRC") or "pulsesrc"
        desc = (f"{src} ! audioconvert ! audioresample ! audio/x-raw,format=S16LE,rate=16000,channels=1 ! tee name=t "
                "t. ! queue ! level interval=100000000 post-messages=true ! fakesink sync=false "
                "t. ! queue ! flacenc ! appsink name=sink emit-signals=true sync=false")
        try:
            self.pipe = Gst.parse_launch(desc)
        except GLib.Error as e:
            self._fail(VoiceError("audio-capture", f"Нет доступа к микрофону: {e.message}"))
            return
        sink = self.pipe.get_by_name("sink")
        sink.connect("new-sample", self._on_sample)
        bus = self.pipe.get_bus()
        bus.add_signal_watch()
        bus.connect("message", self._on_message)
        self._t0 = time.monotonic()
        if self.pipe.set_state(Gst.State.PLAYING) == Gst.StateChangeReturn.FAILURE:
            self._fail(VoiceError("audio-capture", "Не удалось открыть микрофон"))
            return
        self._timer = GLib.timeout_add(int(self.max_seconds * 1000), self._on_timeout)
        self.on_event("audiostart")

    # --- GStreamer
    def _on_sample(self, sink):
        sample = sink.emit("pull-sample")
        buf = sample.get_buffer()
        ok, info = buf.map(Gst.MapFlags.READ)
        if ok:
            self.chunks.append(bytes(info.data))
            buf.unmap(info)
        return Gst.FlowReturn.OK

    def _on_message(self, _bus, msg):
        t = msg.type
        if t == Gst.MessageType.ELEMENT:
            s = msg.get_structure()
            if s is not None and s.get_name() == "level":
                rms = s.get_value("rms")
                db = max(rms) if rms else -100.0
                if self.on_level:
                    self.on_level(db)
                self._vad(db)
        elif t == Gst.MessageType.EOS:
            self._complete()
        elif t == Gst.MessageType.ERROR:
            err, _dbg = msg.parse_error()
            self._fail(VoiceError("audio-capture", f"Ошибка микрофона: {err.message}"))

    # --- определение речи
    def _vad(self, db):
        if self._finished or self._eos_sent:
            return
        if len(self._levels) < 4:  # первые 0,4 с — оцениваем шум
            self._levels.append(db)
            return
        floor = min(sum(self._levels) / len(self._levels), -35.0)
        threshold = max(floor + 12.0, -48.0)
        if db > threshold:
            self._voice_ms += 100
            self._silence_ms = 0
            if not self.speaking and self._voice_ms >= 200:
                self.speaking = True
                self.on_event("speechstart")
        elif self.speaking:
            self._silence_ms += 100
            if self._silence_ms >= self.silence_ms:
                self.on_event("speechend")
                self.finish()
        else:
            self._voice_ms = 0
            if time.monotonic() - self._t0 > self.no_speech_seconds:
                self.finish()

    def _on_timeout(self):
        self._timer = 0
        self.finish()
        return False

    # --- завершение
    def finish(self):
        """Закончить запись и отдать то, что записано."""
        if self.pipe is None or self._eos_sent or self._finished:
            return
        self._eos_sent = True
        self.pipe.send_event(Gst.Event.new_eos())
        GLib.timeout_add(2000, self._complete)  # на случай, если EOS не придёт

    def _cleanup(self):
        if self._timer:
            GLib.source_remove(self._timer)
            self._timer = 0
        if self.pipe is not None:
            self.pipe.get_bus().remove_signal_watch()
            self.pipe.set_state(Gst.State.NULL)
            self.pipe = None

    def _complete(self):
        if self._finished:
            return False
        self._finished = True
        self._cleanup()
        self.on_event("audioend")
        data = b"".join(self.chunks)
        if not self.speaking or len(data) < 2000:
            self.on_done(None, VoiceError("no-speech", "Речи не слышно"))
        else:
            self.on_done(data, None)
        return False

    def _fail(self, err):
        if self._finished:
            return
        self._finished = True
        self._cleanup()
        self.on_done(None, err)

    def abort(self):
        if self._finished:
            return
        self._finished = True
        self._cleanup()
        self.on_done(None, VoiceError("aborted", "Отменено"))


class VoiceInput:
    """Один сеанс прослушивания за раз. on_event(kind) и on_final(alternatives | None, error | None) — в главном потоке."""

    def __init__(self):
        self.rec = None

    def active(self):
        return self.rec is not None

    def start(self, lang, on_event, on_final):
        if self.rec is not None:
            return False

        def done(flac, err):
            self.rec = None
            if err is not None:
                on_final(None, err)
                return

            def work():
                try:
                    alts, e = recognize(flac, lang), None
                except VoiceError as ex:
                    alts, e = None, ex
                GLib.idle_add(lambda: (on_final(alts, e), False)[1])
            threading.Thread(target=work, daemon=True).start()
        self.rec = Recorder(on_event, done)
        self.rec.start()
        return True

    def stop(self):
        """Закончить говорить: распознать записанное."""
        if self.rec is not None:
            self.rec.finish()

    def cancel(self):
        if self.rec is not None:
            self.rec.abort()


# ---------------------------------------------------------------- диагностика
def audio_sources():
    """Названия микрофонов, которые видит система."""
    try:
        mon = Gst.DeviceMonitor.new()
        mon.add_filter("Audio/Source", None)
        mon.start()
        names = [d.get_display_name() for d in mon.get_devices()]
        mon.stop()
        return names
    except Exception:  # noqa: BLE001
        return []


def diagnose(lang, on_line, on_level, on_done):
    """Проверка по шагам: модули GStreamer, микрофоны, уровень сигнала, служба распознавания."""
    on_line(Gst.version_string())
    plugins = {n: bool(Gst.ElementFactory.find(n)) for n in ("pulsesrc", "level", "flacenc", "appsink")}
    missing = [n for n, ok in plugins.items() if not ok]
    on_line("Модули записи: " + ("все на месте" if not missing else "НЕ НАЙДЕНЫ: " + ", ".join(missing)))
    srcs = audio_sources()
    on_line("Микрофоны: " + (", ".join(srcs) if srcs else "система не показала ни одного"))
    peak = {"db": -120.0}

    def level(db):
        peak["db"] = max(peak["db"], db)
        on_level(db)

    def done(flac, err):
        db = peak["db"]
        if err is not None and err.code == "aborted":
            return
        if err is not None and err.code == "audio-capture":
            on_line(f"Ошибка: {err}")
            on_done()
            return
        verdict = ("сигнал хороший" if db > -45 else "тихо — проверьте громкость и выбор микрофона"
                   if db > -65 else "сигнала нет — микрофон выключен или выбран не тот")
        on_line(f"Уровень звука: пик {db:.0f} dB — {verdict}")
        if flac is None:
            on_line("Речь не обнаружена." if db > -65 else "Запись пустая.")
            on_done()
            return
        on_line("Отправляю запись на распознавание…")

        def work():
            try:
                alts, e = recognize(flac, lang), None
            except VoiceError as ex:
                alts, e = None, ex
            msg = f"Распознано: «{alts[0]['transcript']}»" if alts else f"Служба распознавания: {e}"
            GLib.idle_add(lambda: (on_line(msg), on_done(), False)[2])
        threading.Thread(target=work, daemon=True).start()

    on_line("Скажите что-нибудь — идёт запись (3 секунды)…")
    rec = Recorder(lambda k: None, done, max_seconds=3, no_speech_seconds=99, silence_ms=900, on_level=level)
    rec.start()
    return rec
