#!/usr/bin/env python3
"""WARP — личный браузер на WebKitGTK + libadwaita."""
import hashlib
import json
import os
import random
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
from collections import Counter

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("WebKit", "6.0")
gi.require_version("JavaScriptCore", "6.0")
from gi.repository import Adw, Gdk, Gio, GLib, GObject, Gtk, JavaScriptCore, WebKit  # noqa: E402

from . import abp  # noqa: E402
from . import importers  # noqa: E402
from . import translate  # noqa: E402
_voice_mod = None
_voice_error = ""


def voice_module():
    """GStreamer грузится только при первом использовании микрофона (иначе запуск медленнее на ~0,5 с)."""
    global _voice_mod, _voice_error
    if _voice_mod is None:
        try:
            from . import voice as v
            _voice_mod = v
        except Exception as e:  # noqa: BLE001 — причину покажем пользователю
            _voice_mod = False
            _voice_error = f"{type(e).__name__}: {e}"
    return _voice_mod or None


VOICE_LANGS = [("Русский", "ru-RU"), ("Українська", "uk-UA"), ("English (US)", "en-US"), ("English (UK)", "en-GB"),
               ("Deutsch", "de-DE"), ("Français", "fr-FR"), ("Español", "es-ES"), ("Italiano", "it-IT"),
               ("Polski", "pl-PL"), ("Türkçe", "tr-TR"), ("中文", "zh-CN"), ("日本語", "ja-JP")]
from .keepass import KeePass, KeePassError  # noqa: E402
from .library import Library  # noqa: E402

APP_ID = "dev.warp.Browser"
HERE = os.path.dirname(os.path.abspath(__file__))
START_BASE = GLib.filename_to_uri(os.path.join(HERE, "startpage.html"), None)
SEARCH_URL = "https://duckduckgo.com/?q="
# Поисковые системы для адресной строки и стартовой страницы (название, ключ, URL)
SEARCH_ENGINES = [
    ("DuckDuckGo", "duckduckgo", "https://duckduckgo.com/?q="),
    ("Google", "google", "https://www.google.com/search?q="),
    ("Яндекс", "yandex", "https://yandex.ru/search/?text="),
    ("Bing", "bing", "https://www.bing.com/search?q="),
    ("Brave Search", "brave", "https://search.brave.com/search?q="),
    ("Startpage", "startpage", "https://www.startpage.com/sp/search?query="),
]


def search_url(engine):
    return next((u for _n, k, u in SEARCH_ENGINES if k == engine), SEARCH_URL)

CONFIG_DIR = os.path.join(GLib.get_user_config_dir(), "warp")
DATA_DIR = os.path.join(GLib.get_user_data_dir(), "warp")
CACHE_DIR = os.path.join(GLib.get_user_cache_dir(), "warp")
SLEEP_AFTER = 45  # секунд в фоне, после чего вкладка «засыпает» и освобождает память
AUDIO_GRACE = 300  # секунд, после которых фоновую вкладку со звуком выгружаем принудительно
CONFIG_PATH = os.path.join(CONFIG_DIR, "config.json")
BG_DIR = os.path.join(DATA_DIR, "backgrounds")

DEFAULT_CONFIG = {
    "proxy": "socks5://127.0.0.1:1080",  # для кнопки VPN
    "adblock": True,
    "youtube_h264": True,  # YouTube отдаёт H.264 вместо VP9/AV1 (для старых видеокарт)
    "youtube": True,       # SponsorBlock + пропуск рекламы на YouTube
    "theme": "dark",       # system | dark | light
    "search": "duckduckgo",  # поисковик для адресной строки (см. SEARCH_ENGINES)
    "accent": "#5b6bdc",
    "glow": 0.5,           # 0..1
    "opacity": 0.72,       # прозрачность окна 0.3..1 (блюр даёт Hyprland)
    # часы на стартовой странице
    "clock": True, "clock_style": "digital", "clock_pos": "center", "clock_24h": True,
    "clock_seconds": False, "clock_date": True, "clock_size": 1.0, "clock_tz": "",
    "vpn_mode": "tor",          # tor — встроенный запуск Tor; proxy — свой прокси/VPN-сервис
    "kp_offer_save": True,      # предлагать сохранить пароль в KeePassXC после входа
    "tr_lang": "ru",            # язык перевода страниц
    "tr_lang2": "en",           # второй язык — быстрый выбор в контекстном меню
    "download_dir": "",         # пусто = стандартная папка «Загрузки»
    "download_ask": False,      # спрашивать, куда сохранять каждый файл
    "perf_opaque": False,       # непрозрачное окно на сайтах (меньше нагрузка на композитор/видеокарту)
    "sleep_audio": True,        # выгружать фоновые вкладки со звуком/застрявшим флагом аудио после ~5 минут
    "render_compat": False,     # совместимый режим отрисовки WebKit (нужен перезапуск)
    "voice_lang": "ru-RU",      # язык распознавания речи
    "voice_perms": {},          # сайты, которым разрешён/запрещён голосовой ввод: {origin: bool}
    "media_perms": {},          # сайты, которым разрешён/запрещён микрофон/камера (звонки и т. п.)
    # фон стартовой страницы
    "bg_images": [], "bg_active": "", "bg_random": False, "bg_dim": 0.45, "bg_blur": 0.0,
}

# (название, акцент, свечение, прозрачность)
PRESETS = [
    ("Warp", "#5b6bdc", 0.50, 0.72),
    ("Аврора", "#2fd4c8", 0.55, 0.72),
    ("Закат", "#ff6b9d", 0.55, 0.72),
    ("Изумруд", "#3ddc84", 0.45, 0.75),
    ("Янтарь", "#ffb454", 0.50, 0.75),
    ("Фиолет", "#b66cff", 0.60, 0.70),
    ("Лёд", "#6ec6ff", 0.50, 0.72),
    ("Графит", "#9aa0b4", 0.25, 0.85),
]
START_KEYS = {"bg_images", "bg_active", "bg_random", "bg_dim", "bg_blur", "theme", "accent", "glow", "clock", "clock_style", "clock_pos", "clock_24h",
              "clock_seconds", "clock_date", "clock_size", "clock_tz"}

# Запасной набор, пока не скачались настоящие списки.
BASE_DOMAINS = [
    "doubleclick.net", "googlesyndication.com", "googleadservices.com",
    "adservice.google.com", "google-analytics.com", "scorecardresearch.com",
    "adnxs.com", "taboola.com", "outbrain.com", "criteo.com",
]
SB_CATEGORIES = ["sponsor", "selfpromo", "interaction", "intro", "outro"]


# ---------------------------------------------------------------- конфиг
def load_config():
    cfg = dict(DEFAULT_CONFIG)
    try:
        with open(CONFIG_PATH, encoding="utf-8") as f:
            cfg.update(json.load(f))
    except (OSError, ValueError):
        pass
    return cfg


def save_config(cfg):
    os.makedirs(CONFIG_DIR, exist_ok=True)
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)


def normalize(text, engine=None):
    t = text.strip()
    if not t:
        return None
    if "://" in t or t.startswith(("about:", "file:")):
        return t
    if " " not in t and ("." in t or t.startswith("localhost")):
        return "https://" + t
    return search_url(engine) + GLib.Uri.escape_string(t, None, False)


def rgba_to_hex(c):
    return "#%02x%02x%02x" % (round(c.red * 255), round(c.green * 255), round(c.blue * 255))


def hex_to_rgb(h):
    h = h.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def build_css(cfg, dark):
    r, g, b = hex_to_rgb(cfg["accent"])
    op, glow = cfg["opacity"], cfg["glow"]
    bg = f"rgba(10, 10, 26, {op})" if dark else f"rgba(245, 246, 255, {op})"
    field = "rgba(255,255,255,0.07)" if dark else "rgba(0,0,0,0.06)"
    hover = "rgba(255,255,255,0.08)" if dark else "rgba(0,0,0,0.08)"
    return f"""
@define-color accent_bg_color {cfg['accent']};
@define-color accent_color {cfg['accent']};
window.warp, window.warp.background {{ background-color: {bg}; border-radius: 16px; }}
window.warp.opaque, window.warp.opaque.background {{ background-color: {"rgb(10, 10, 26)" if dark else "rgb(245, 246, 255)"}; }}
window.warp headerbar {{ background: transparent; box-shadow: none; }}
window.warp tabbar > revealer > box {{ background: transparent; }}
window.warp entry.url {{ background-color: {field}; border-radius: 16px; min-height: 34px; padding: 0 14px; }}
window.warp entry.url:focus-within {{ box-shadow: 0 0 {int(10 + glow * 20)}px rgba({r},{g},{b},{glow:.2f}); }}
window.warp button {{ border-radius: 16px; }}
window.warp togglebutton:checked {{ background-color: rgba({r},{g},{b},0.45); }}
window.warp button.hb, window.warp menubutton.hb > button {{ border: 2px solid rgba({r},{g},{b},0.45); border-radius: 14px; }}
window.warp button.hb:hover, window.warp menubutton.hb > button:hover {{ border-color: rgba({r},{g},{b},0.85); }}
window.warp button.hb:checked {{ border-color: {cfg['accent']}; }}
window.warp button.hb-sm, window.warp menubutton.hb-sm > button {{ min-width: 30px; min-height: 30px; padding: 2px 5px; border-radius: 12px; }}
window.warp button.split-on {{ color: {cfg['accent']}; background-color: rgba({r},{g},{b},0.22); border-color: {cfg['accent']}; }}
window.warp paned > separator {{ background-color: rgba({r},{g},{b},0.35); min-width: 3px; }}
window.warp entry.url.listening {{ box-shadow: 0 0 16px rgba(255,90,100,0.65); }}
window.warp entry.url.listening image.right {{ color: #ff5a64; }}
window.warp button.bookmarked {{ color: {cfg['accent']}; }}
window.warp menubutton.bm-btn > button {{ padding: 3px; min-width: 34px; min-height: 34px; border-radius: 999px; color: {cfg['accent']};
  border: 2px solid rgba({r},{g},{b},0.85); box-shadow: 0 0 {int(4 + glow * 10)}px rgba({r},{g},{b},{glow * 0.5:.2f}); transition: box-shadow 150ms; }}
window.warp menubutton.bm-btn > button:hover {{ box-shadow: 0 0 {int(10 + glow * 18)}px rgba({r},{g},{b},{min(glow + 0.3, 1.0):.2f}); }}
window.warp menubutton.kp-btn > button {{ min-width: 38px; min-height: 38px; border-radius: 14px; border: 2px solid rgba({r},{g},{b},0.45); transition: box-shadow 200ms, color 200ms; }}
window.warp menubutton.kp-on > button {{ color: {cfg['accent']}; background-color: rgba({r},{g},{b},0.18);
  box-shadow: inset 0 0 0 1px rgba({r},{g},{b},0.7), 0 0 {int(6 + glow * 14)}px rgba({r},{g},{b},{glow * 0.7:.2f}); }}
window.warp menubutton.kp-warn > button {{ color: #ffb454; border-color: rgba(255,180,84,0.85); }}
window.warp button.home {{ padding: 3px; min-width: 34px; min-height: 34px; border-radius: 999px;
  border: 2px solid rgba({r},{g},{b},0.85); box-shadow: 0 0 {int(4 + glow * 10)}px rgba({r},{g},{b},{glow * 0.5:.2f});
  transition: box-shadow 150ms; }}
window.warp button.home:hover {{ box-shadow: 0 0 {int(10 + glow * 18)}px rgba({r},{g},{b},{min(glow + 0.3, 1.0):.2f}); }}
window.warp .shield-count {{ font-weight: 600; font-size: 0.9em; }}
window.warp tabbar tab {{ border-radius: 12px; margin: 4px 3px; min-height: 30px; transition: background-color 150ms, box-shadow 150ms; }}
window.warp tabbar tab:hover {{ background-color: {hover}; }}
window.warp tabbar tab:selected {{ background-color: rgba({r},{g},{b},0.34);
  box-shadow: inset 0 0 0 1px rgba({r},{g},{b},0.9), 0 0 {int(6 + glow * 14)}px rgba({r},{g},{b},{glow * 0.7:.2f}); }}
window.warp tabbar tab:selected label {{ font-weight: 700; }}
window.warp tabbar tab:not(:selected) label {{ opacity: 0.6; }}
window.warp.incognito headerbar {{ background-color: rgba(120, 60, 170, 0.28); }}
window.warp.incognito entry.url:focus-within {{ box-shadow: 0 0 20px rgba(190,100,230,0.6); }}
/* компактная верхняя панель */
window.warp headerbar {{ min-height: 34px; padding-top: 2px; padding-bottom: 2px; }}
window.warp headerbar button {{ min-height: 26px; min-width: 26px; padding: 1px 5px; }}
window.warp headerbar menubutton > button {{ min-height: 26px; min-width: 26px; padding: 1px 5px; }}
window.warp entry.url {{ min-height: 28px; border-radius: 14px; padding: 0 12px; }}
window.warp tabbar {{ min-height: 0; }}
window.warp tabbar > revealer > box {{ min-height: 0; padding-top: 0; padding-bottom: 1px; }}
window.warp tabbar tab {{ min-height: 24px; margin: 2px 3px; padding: 0 8px; border-radius: 10px; }}
"""


# ---------------------------------------------------------------- Tor как встроенный VPN
class TorVPN:
    """Запускает локальный Tor (SOCKS на 127.0.0.1:19050) и следит за прогрессом подключения."""

    PORT = 19050
    CONTROL_PORT = 19051

    def __init__(self):
        self.proc = None
        self._gen = 0
        self.on_died = None  # вызывается, если Tor неожиданно завершился уже после подключения

    @staticmethod
    def exe():
        return shutil.which("tor")

    def running(self):
        return self.proc is not None and self.proc.poll() is None

    def start(self, on_progress, on_ready, on_fail):
        exe = self.exe()
        if not exe:
            on_fail("Tor не найден. NixOS: добавьте pkgs.tor в shell.nix (или установите пакет tor).")
            return
        self.stop()
        self._gen += 1
        gen = self._gen
        datadir = os.path.join(CACHE_DIR, "tor")
        os.makedirs(datadir, mode=0o700, exist_ok=True)
        cmd = [exe, "--SocksPort", f"127.0.0.1:{self.PORT}", "--DataDirectory", datadir, "--ClientOnly", "1",
               "--Log", "notice stdout", "--__OwningControllerProcess", str(os.getpid()),
               "--ControlPort", f"127.0.0.1:{self.CONTROL_PORT}", "--CookieAuthentication", "1",
               # зависший поток не ждём минуту: через 20 с берём другую цепочку
               "--CircuitStreamTimeout", "20", "--AvoidDiskWrites", "1"]
        self._datadir = datadir
        try:
            proc = self.proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        except OSError as e:
            on_fail(f"Не удалось запустить Tor: {e}")
            return
        state = {"done": False}

        def alive():
            return gen == self._gen

        def reader():
            tail = []
            for line in proc.stdout:
                tail = (tail + [line.strip()])[-4:]
                m = re.search(r"Bootstrapped (\d+)%", line)
                if m and alive():
                    n = int(m.group(1))
                    GLib.idle_add(lambda n=n: (alive() and on_progress(n), False)[1])
                    if n >= 100 and not state["done"]:
                        state["done"] = True
                        GLib.idle_add(lambda: (alive() and on_ready(), False)[1])
            if not state["done"] and alive():
                GLib.idle_add(lambda: (alive() and on_fail("Tor завершился: " + " | ".join(tail)), False)[1])
            elif state["done"] and alive() and self.on_died:
                GLib.idle_add(lambda: (alive() and self.on_died(), False)[1])

        threading.Thread(target=reader, daemon=True).start()

        def timeout():
            if alive() and not state["done"]:
                self.stop()
                on_fail("Tor не подключился за 2 минуты. Возможно, провайдер блокирует Tor (нужны мосты).")
            return False
        GLib.timeout_add_seconds(120, timeout)

    # --- управление через контрольный порт
    def _control(self, *commands, timeout=4):
        """Отправляет команды Tor по контрольному порту. -> список строк ответа или None, если не вышло."""
        try:
            with open(os.path.join(os.path.join(CACHE_DIR, "tor"), "control_auth_cookie"), "rb") as f:
                cookie = f.read().hex()
            sock = socket.create_connection(("127.0.0.1", self.CONTROL_PORT), timeout=timeout)
        except OSError:
            return None
        lines = []
        try:
            sock.settimeout(timeout)
            reader = sock.makefile("r", encoding="utf-8", newline="\r\n")
            for cmd in (f"AUTHENTICATE {cookie}",) + commands:
                sock.sendall((cmd + "\r\n").encode())
                while True:
                    line = reader.readline()
                    if not line:
                        return None
                    line = line.rstrip("\r\n")
                    lines.append(line)
                    if re.match(r"^\d{3} ", line):  # последняя строка ответа
                        if not line.startswith("250"):
                            return None
                        break
            return lines
        except (OSError, ValueError):
            return None
        finally:
            sock.close()

    def new_circuit(self):
        """Просит Tor строить новые цепочки (как «Новая личность»). -> True, если Tor согласился."""
        return self._control("SIGNAL NEWNYM") is not None

    def circuit_established(self):
        res = self._control("GETINFO status/circuit-established")
        return bool(res) and any(l.endswith("=1") for l in res)

    def stop(self):
        self._gen += 1
        proc, self.proc = self.proc, None
        if proc and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(3)
            except subprocess.TimeoutExpired:
                proc.kill()


# ---------------------------------------------------------------- блокировка и скрипты
class Features:
    """Блокировка рекламы (списки фильтров), YouTube-скрипт и SponsorBlock."""

    IDENT = "warp-lists-v1"

    def __init__(self, app):
        self.app = app
        self.filters = {}
        self._sb_cache = {}
        self._refreshing = False
        def read(name):
            with open(os.path.join(HERE, name), encoding="utf-8") as f:
                return f.read()
        self._yt_source = read("youtube.js")
        self._h264_source = read("h264.js")
        self._cnt_source = read("counter.js")
        self._cnt_page_source = read("counter_page.js")
        self._kp_source = read("keepass.js")
        self._tr_source = read("translate.js")
        self._sp_page_source = read("speech_page.js")
        self._sp_source = read("speech.js")
        try:
            self._swfix_source = read("swfix.js")
        except OSError:
            self._swfix_source = ""
        self.store = WebKit.UserContentFilterStore.new(os.path.join(CACHE_DIR, "filters"))
        base = [{"trigger": {"url-filter": ".*" + d.replace(".", "\\."), "load-type": ["third-party"]},
                 "action": {"type": "block"}} for d in BASE_DOMAINS]
        self._compile("warp-base", base)
        self._load_cached()

    # --- фильтры
    def _manifest_path(self):
        return os.path.join(CACHE_DIR, "filters", "manifest.json")

    def _compile(self, name, rules):
        data = GLib.Bytes.new(json.dumps(rules).encode())
        self.store.save(name, data, None, lambda s, r: self._compiled(name, s, r))

    def _compiled(self, name, store, result):
        try:
            self.filters[name] = store.save_finish(result)
        except GLib.Error as e:
            print(f"фильтры: {name}: {e.message}", file=sys.stderr)
            return
        self.changed()

    def _load_cached(self):
        """Поднять ранее скомпилированные куски списков (быстро), затем при необходимости обновить."""
        try:
            with open(self._manifest_path(), encoding="utf-8") as f:
                n = int(json.load(f)["chunks"])
        except (OSError, ValueError, KeyError):
            n = 0
        if n == 0:
            self.refresh()
            return
        state = {"left": n, "broken": False}

        def make_cb(i):
            def cb(store, result):
                try:
                    self.filters[f"{self.IDENT}-{i}"] = store.load_finish(result)
                except GLib.Error:
                    state["broken"] = True
                state["left"] -= 1
                if state["left"] == 0:
                    self.changed()
                    if state["broken"] or abp.lists_stale(CACHE_DIR):
                        self.refresh(rebuild=state["broken"])
            return cb

        for i in range(n):
            self.store.load(f"{self.IDENT}-{i}", None, make_cb(i))

    def refresh(self, rebuild=False):
        """Скачать списки (если устарели), сконвертировать и скомпилировать — всё в фоне."""
        if self._refreshing:
            return
        self._refreshing = True

        def work():
            downloaded = abp.download_lists(CACHE_DIR) if abp.lists_stale(CACHE_DIR) else 0
            blobs = []
            if downloaded or rebuild or not any(k.startswith(self.IDENT) for k in self.filters):
                blobs = self._build_in_subprocess()
            GLib.idle_add(lambda: (self._compile_chain(blobs), False)[1])

        threading.Thread(target=work, daemon=True).start()

    @staticmethod
    def _build_in_subprocess():
        """Конвертация списков — в отдельном процессе с низким приоритетом, чтобы не дёргать интерфейс."""
        out_dir = os.path.join(CACHE_DIR, "filters-build")
        shutil.rmtree(out_dir, ignore_errors=True)
        try:
            r = subprocess.run([sys.executable, "-m", "warp.abp_build", CACHE_DIR, out_dir],
                               capture_output=True, text=True, timeout=300,
                               env={**os.environ, "PYTHONPATH": os.pathsep.join(
                                   [os.path.dirname(HERE)] + [p for p in [os.environ.get("PYTHONPATH")] if p])})
            if r.returncode != 0:
                print("сборка фильтров:", r.stderr[-300:], file=sys.stderr)
                return []
            blobs = []
            for i in range(int(r.stdout.strip() or 0)):
                with open(os.path.join(out_dir, f"chunk-{i}.json"), "rb") as f:
                    blobs.append(f.read())
            return blobs
        except (OSError, ValueError, subprocess.SubprocessError) as e:
            print("сборка фильтров не удалась:", e, file=sys.stderr)
            return []
        finally:
            shutil.rmtree(out_dir, ignore_errors=True)

    def _compile_chain(self, blobs, i=0, new=None):
        new = {} if new is None else new
        if i >= len(blobs):
            if new:
                for k in [k for k in self.filters if k.startswith(self.IDENT)]:
                    del self.filters[k]
                self.filters.update(new)
                os.makedirs(os.path.dirname(self._manifest_path()), exist_ok=True)
                with open(self._manifest_path(), "w", encoding="utf-8") as f:
                    json.dump({"chunks": len(new)}, f)
                self.changed()
            self._refreshing = False
            return

        name = f"{self.IDENT}-{i}"

        def cb(store, result):
            try:
                new[name] = store.save_finish(result)
            except GLib.Error as e:
                print(f"фильтры: {name}: {e.message}", file=sys.stderr)
            self._compile_chain(blobs, i + 1, new)

        self.store.save(name, GLib.Bytes.new(blobs[i]), None, cb)

    def changed(self):
        for win in self.app.get_windows():
            if isinstance(win, BrowserWindow):
                for view in win.views():
                    self.apply(view)

    # --- применение к веб-вью
    def setup(self, view):
        ucm = view.get_user_content_manager()
        if not getattr(ucm, "_warp_ready", False):
            ucm._warp_ready = True
            ucm.register_script_message_handler_with_reply("warp", "warp")
            ucm.connect("script-message-with-reply-received::warp",
                        lambda u, val, rep, v=view: self._on_message(v, val, rep))
            # кнопка ⚙ на стартовой странице (обработчик в мире страницы, принимаем только со стартовой)
            ucm.register_script_message_handler("warpui", None)
            ucm.connect("script-message-received::warpui",
                        lambda u, val, v=view: self.app.on_ui_message(v, val))
        self.apply(view)

    def apply(self, view):
        cfg = self.app.cfg
        ucm = view.get_user_content_manager()
        ucm.remove_all_filters()
        ucm.remove_all_scripts()
        # 02.01.2027: обход краша WebKitGTK 2.54.3 (View Transitions -> abort
        # в FrameRenderer::graphicsLayerFactory): отключаем startViewTransition
        ucm.add_script(WebKit.UserScript.new(
            "Object.defineProperty(Document.prototype,'startViewTransition',"
            "{value:undefined,writable:false,configurable:false});",
            WebKit.UserContentInjectedFrames.ALL_FRAMES,
            WebKit.UserScriptInjectionTime.START, None, None))
        if cfg["adblock"]:
            for f in self.filters.values():
                ucm.add_filter(f)
            ucm.add_script(WebKit.UserScript.new(
                self._cnt_page_source, WebKit.UserContentInjectedFrames.TOP_FRAME,
                WebKit.UserScriptInjectionTime.START, None, None))
            ucm.add_script(WebKit.UserScript.new_for_world(
                self._cnt_source, WebKit.UserContentInjectedFrames.TOP_FRAME,
                WebKit.UserScriptInjectionTime.START, "warp", None, None))
        ucm.add_script(WebKit.UserScript.new(
            self._sp_page_source, WebKit.UserContentInjectedFrames.TOP_FRAME,
            WebKit.UserScriptInjectionTime.START, None, None))
        if self._swfix_source:
            ucm.add_script(WebKit.UserScript.new(
                self._swfix_source, WebKit.UserContentInjectedFrames.ALL_FRAMES,
                WebKit.UserScriptInjectionTime.START, None, None))
        ucm.add_script(WebKit.UserScript.new_for_world(
            self._sp_source, WebKit.UserContentInjectedFrames.TOP_FRAME,
            WebKit.UserScriptInjectionTime.START, "warp", None, None))
        ucm.add_script(WebKit.UserScript.new_for_world(
            self._tr_source, WebKit.UserContentInjectedFrames.TOP_FRAME,
            WebKit.UserScriptInjectionTime.START, "warp", None, None))
        ucm.add_script(WebKit.UserScript.new_for_world(
            self._kp_source, WebKit.UserContentInjectedFrames.TOP_FRAME,
            WebKit.UserScriptInjectionTime.START, "warp", None, None))
        if cfg["youtube_h264"]:
            ucm.add_script(WebKit.UserScript.new(
                self._h264_source, WebKit.UserContentInjectedFrames.ALL_FRAMES,
                WebKit.UserScriptInjectionTime.START,
                ["https://*.youtube.com/*", "https://*.youtube-nocookie.com/*"], None))
        if cfg["youtube"]:
            ucm.add_script(WebKit.UserScript.new_for_world(
                self._yt_source, WebKit.UserContentInjectedFrames.TOP_FRAME,
                WebKit.UserScriptInjectionTime.END, "warp",
                ["https://www.youtube.com/*", "https://m.youtube.com/*"], None))

    # --- SponsorBlock (запрос из Python: обходит CSP страницы)
    def note_blocked(self, view, urls):
        counter = getattr(view, "_warp_blocked", None)
        if counter is None:
            counter = view._warp_blocked = Counter()
        for u in urls[:50]:
            try:
                host = urllib.parse.urlparse(u).hostname or "?"
            except ValueError:
                host = "?"
            counter[host] += 1
            self.app.total_blocked += 1
        self.app.shield_changed(view)

    def _on_message(self, view, value, reply):
        try:
            msg = json.loads(value.to_string())
        except ValueError:
            msg = {}
        vid = msg.get("id", "")
        ctx = value.get_context()

        def send(text):
            reply.return_value(JavaScriptCore.Value.new_string(ctx, text))

        if msg.get("t") == "blocked":
            urls = msg.get("urls") or []
            self.note_blocked(view, [str(u) for u in urls])
            send("ok")
            return True
        if msg.get("t") == "speech":
            self.app.voice_request(view, msg)
            send("ok")
            return True
        if msg.get("t") == "tr":
            texts = [str(t)[:2000] for t in (msg.get("texts") or [])][:80]
            target = str(msg.get("target") or "ru")

            def work():
                try:
                    out = json.dumps(translate.translate_many(texts, target), ensure_ascii=False)
                    err = None
                except translate.TranslateError as e:
                    out, err = "[]", str(e)

                def done():
                    send(out)
                    if err and not getattr(view, "_warp_tr_err", False):
                        view._warp_tr_err = True
                        win = self.app.window_for(view)
                        if win:
                            win._toast(f"Сервис перевода недоступен: {err}", 6)
                    return False
                GLib.idle_add(done)
            threading.Thread(target=work, daemon=True).start()
            return True
        if msg.get("t") == "tr-done":
            view._warp_translated = bool(msg.get("n"))
            win = self.app.window_for(view)
            if win:
                failed = msg.get("failed") or 0
                win._toast("Страница переведена" if not failed else "Страница переведена не полностью — часть запросов не прошла", 4)
            send("ok")
            return True
        if msg.get("t") == "kp-submit":
            self.app.on_form_submit(view, msg)
            send("ok")
            return True
        if msg.get("t") in ("sbskip", "adskip"):
            st = getattr(view, "_warp_yt", None)
            if st is None:
                st = view._warp_yt = {"skips": 0, "sec": 0.0, "ads": 0}
            if msg["t"] == "sbskip":
                st["skips"] += 1
                try:
                    st["sec"] += float(msg.get("sec", 0) or 0)
                except (TypeError, ValueError):
                    pass
            else:
                st["ads"] += 1
            self.app.total_sb += 1
            self.app.sb_changed(view)
            send("ok")
            return True
        if msg.get("t") != "sb" or not re.fullmatch(r"[\w-]{11}", vid or ""):
            send("[]")
            return True
        if vid in self._sb_cache:
            send(self._sb_cache[vid])
            return True

        def work():
            segs = []
            try:
                prefix = hashlib.sha256(vid.encode()).hexdigest()[:4]
                cats = urllib.parse.quote(json.dumps(SB_CATEGORIES))
                url = f"https://sponsor.ajay.app/api/skipSegments/{prefix}?categories={cats}&actionTypes=%5B%22skip%22%5D"
                req = urllib.request.Request(url, headers={"User-Agent": "WARP-browser"})
                with urllib.request.urlopen(req, timeout=10) as r:
                    for entry in json.load(r):
                        if entry.get("videoID") == vid:
                            segs = [s["segment"] for s in entry["segments"]
                                    if s.get("actionType", "skip") == "skip"]
            except Exception:  # noqa: BLE001 — нет сегментов / нет сети
                pass
            text = json.dumps(segs)

            def done():
                if len(self._sb_cache) > 300:
                    self._sb_cache.pop(next(iter(self._sb_cache)))
                self._sb_cache[vid] = text
                send(text)
                return False
            GLib.idle_add(done)

        threading.Thread(target=work, daemon=True).start()
        return True


class Sessions:
    """Две сети: обычная (профиль на диске) и приватная (только память)."""

    def __init__(self, on_download=None):
        os.makedirs(DATA_DIR, exist_ok=True)
        os.makedirs(CACHE_DIR, exist_ok=True)
        self.normal = WebKit.NetworkSession.new(DATA_DIR, CACHE_DIR)
        self.normal.get_website_data_manager().set_favicons_enabled(True)
        # Без этого куки (а значит и вход в аккаунты) живут только до закрытия браузера.
        self.normal.get_cookie_manager().set_persistent_storage(
            os.path.join(DATA_DIR, "cookies.sqlite"), WebKit.CookiePersistentStorage.SQLITE)
        # WebKitGTK 2.54: страница под управлением service worker шлёт POST без кук
        # (не работает вход в Nextcloud). Сносим регистрации при старте, см. swfix.js.
        self.normal.get_website_data_manager().clear(
            WebKit.WebsiteDataTypes.SERVICE_WORKER_REGISTRATIONS, 0, None, None)
        self.private = WebKit.NetworkSession.new_ephemeral()
        if on_download:
            self.normal.connect("download-started", lambda _s, d: on_download(d, False))
            self.private.connect("download-started", lambda _s, d: on_download(d, True))
        self.vpn = False

    def set_vpn(self, on, uri):
        self.vpn = on
        for s in (self.normal, self.private):
            if on:
                s.set_proxy_settings(WebKit.NetworkProxyMode.CUSTOM, WebKit.NetworkProxySettings.new(uri, None))
            else:
                s.set_proxy_settings(WebKit.NetworkProxyMode.DEFAULT, None)


# ---------------------------------------------------------------- загрузки
def fmt_size(n):
    n = float(n or 0)
    for unit in ("Б", "КБ", "МБ", "ГБ"):
        if n < 1024 or unit == "ГБ":
            return f"{int(n)} {unit}" if unit == "Б" else f"{n:.1f} {unit}"
        n /= 1024


def unique_path(folder, name):
    """Свободное имя файла: если «file.zip» занят — «file (1).zip»."""
    name = re.sub(r"[\\/\x00]", "_", name).strip(". ") or "download"
    base, ext = os.path.splitext(name)
    path, n = os.path.join(folder, name), 1
    while os.path.exists(path):
        path = os.path.join(folder, f"{base} ({n}){ext}")
        n += 1
    return path


class DownloadItem:
    def __init__(self, dl, private):
        self.dl, self.private = dl, private
        self.name, self.dest = "загрузка", None
        self.state = "active"  # active | done | failed | cancelled
        self.received, self.total, self.progress, self.error = 0, 0, 0.0, ""


class Downloads:
    def __init__(self, app):
        self.app = app
        self.items = []
        self._dirty = False

    def folder(self):
        d = self.app.cfg["download_dir"]
        if d and os.path.isdir(d) and os.access(d, os.W_OK):
            return d
        return GLib.get_user_special_dir(GLib.UserDirectory.DIRECTORY_DOWNLOAD) or GLib.get_home_dir()

    def start(self, dl, private):
        item = DownloadItem(dl, private)
        self.items.insert(0, item)
        del self.items[60:]
        dl.connect("decide-destination", lambda d, name: self._decide(item, d, name))
        dl.connect("created-destination", lambda d, dest: setattr(item, "dest", dest) or True)
        dl.connect("received-data", lambda d, n: self._progress(item))
        dl.connect("finished", lambda d: self._finish(item))
        dl.connect("failed", lambda d, err: self._fail(item, err))
        view = dl.get_web_view()
        if view is not None and getattr(view, "_warp_popup", False) and not view.get_title():
            win = self.app.window_for(view)  # окно target=_blank оказалось загрузкой — пустая вкладка не нужна
            if win:
                GLib.timeout_add(400, lambda: (win._on_view_close(view), False)[1])
        self.app.downloads_changed(announce=True)

    def _assign(self, item, dl, path):
        dl.set_allow_overwrite(True)  # имя подобрано свободное или выбрано пользователем
        dl.set_destination(path)
        item.dest, item.name = path, os.path.basename(path)
        self.app.downloads_changed()

    def _decide(self, item, dl, suggested):
        name = suggested or "download"
        item.name = name
        if not self.app.cfg["download_ask"]:
            self._assign(item, dl, unique_path(self.folder(), name))
            return True
        win = self.app.window_for(dl.get_web_view()) or self.app.props.active_window
        fd = Gtk.FileDialog(title="Сохранить файл")
        fd.set_initial_name(name)
        fd.set_initial_folder(Gio.File.new_for_path(self.folder()))

        def done(d, res):
            try:
                f = d.save_finish(res)
            except GLib.Error:  # окно закрыто — загрузка не нужна
                item.state = "cancelled"
                dl.cancel()
                self.app.downloads_changed()
                return
            self._assign(item, dl, f.get_path())
        fd.save(win, None, done)
        return True  # адрес сохранения назначим позже, когда пользователь выберет

    def _progress(self, item):
        dl = item.dl
        item.received = dl.get_received_data_length()
        resp = dl.get_response()
        item.total = resp.get_content_length() if resp else 0
        item.progress = dl.get_estimated_progress()
        if not self._dirty:  # не чаще четырёх раз в секунду
            self._dirty = True
            GLib.timeout_add(250, self._flush)

    def _flush(self):
        self._dirty = False
        self.app.downloads_changed()
        return False

    def _finish(self, item):
        if item.state == "cancelled":  # WebKit после отмены тоже шлёт «finished»
            return
        item.state, item.progress = "done", 1.0
        self.app.downloads_changed()
        self.app.notify_download(item)

    def _fail(self, item, err):
        if item.state == "cancelled" or err.matches(WebKit.DownloadError.quark(), WebKit.DownloadError.CANCELLED_BY_USER):
            item.state = "cancelled"
        else:
            item.state, item.error = "failed", err.message or "ошибка"
        self.app.downloads_changed()
        self.app.notify_download(item)

    def cancel(self, item):
        item.state = "cancelled"
        item.dl.cancel()
        self.app.downloads_changed()

    def clear_finished(self):
        self.items = [i for i in self.items if i.state == "active"]
        self.app.downloads_changed()


def choose_download_dir(app, parent, after=None):
    fd = Gtk.FileDialog(title="Папка для загрузок")
    fd.set_initial_folder(Gio.File.new_for_path(app.downloads.folder()))

    def done(d, res):
        try:
            path = d.select_folder_finish(res).get_path()
        except GLib.Error:
            return
        app.set_option("download_dir", path)
        if after:
            after()
    fd.select_folder(parent, None, done)


# ---------------------------------------------------------------- подсказки адресной строки
class Suggest:
    """Выпадающие подсказки из закладок и истории под адресной строкой."""

    def __init__(self, win):
        self.win = win
        self.entry = win.url
        self.silent = False
        self.pop = Gtk.Popover(autohide=False, has_arrow=False, can_focus=False, position=Gtk.PositionType.BOTTOM)
        self.pop.set_parent(self.entry)
        self.list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE)
        self.list.add_css_class("navigation-sidebar")
        self.list.connect("row-activated", lambda _l, row: self.choose(row))
        self.pop.set_child(self.list)
        self.entry.connect("changed", self.on_changed)
        keys = Gtk.EventControllerKey()
        keys.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        keys.connect("key-pressed", self.on_key)
        self.entry.add_controller(keys)
        focus = Gtk.EventControllerFocus()
        focus.connect("leave", lambda *_: self.pop.popdown())
        self.entry.add_controller(focus)

    def _rows(self):
        out, child = [], self.list.get_first_child()
        while child:
            out.append(child)
            child = child.get_next_sibling()
        return out

    def on_changed(self, _entry):
        if self.silent:
            return
        text = self.entry.get_text().strip()
        if len(text) < 2:
            self.pop.popdown()
            return
        results = self.win.app.library.search(text)
        for row in self._rows():
            self.list.remove(row)
        if not results:
            self.pop.popdown()
            return
        for url, title in results:
            row = Gtk.ListBoxRow()
            row.url = url
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, margin_top=6, margin_bottom=6,
                          margin_start=10, margin_end=10)
            t = Gtk.Label(label=(title or url)[:80], xalign=0, ellipsize=3)
            u = Gtk.Label(label=url[:100], xalign=0, ellipsize=3)
            u.add_css_class("dim-label")
            u.add_css_class("caption")
            box.append(t)
            box.append(u)
            row.set_child(box)
            self.list.append(row)
        self.pop.set_size_request(max(self.entry.get_width(), 320), -1)
        self.pop.popup()

    def on_key(self, _ctrl, keyval, _code, _state):
        if not self.pop.is_visible():
            return False
        rows = self._rows()
        if keyval in (Gdk.KEY_Down, Gdk.KEY_Up) and rows:
            sel = self.list.get_selected_row()
            idx = (sel.get_index() if sel else -1) + (1 if keyval == Gdk.KEY_Down else -1)
            self.list.select_row(rows[max(0, min(len(rows) - 1, idx))])
            return True
        if keyval == Gdk.KEY_Escape:
            self.pop.popdown()
            return True
        if keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
            sel = self.list.get_selected_row()
            if sel:
                self.choose(sel)
                return True
            self.pop.popdown()
        return False

    def choose(self, row):
        self.pop.popdown()
        self.win._current().load_uri(row.url)


# ---------------------------------------------------------------- окно
class BrowserWindow(Adw.ApplicationWindow):
    def __init__(self, app, private=False):
        super().__init__(application=app, default_width=1280, default_height=800)
        self.app = app
        self.private = private
        self.add_css_class("warp")
        if private:
            self.add_css_class("incognito")
        self.set_title("WARP — приватное окно" if private else "WARP")

        self.tab_view = Adw.TabView()
        self.tab_view.connect("notify::selected-page", self._on_page_changed)
        self.tab_view.connect("close-page", self._on_close_page)
        self.tab_bar = Adw.TabBar(view=self.tab_view, autohide=False)
        tab_bar = self.tab_bar

        header = Adw.HeaderBar()
        self.header = header
        self.back = self._button("go-previous-symbolic", "Назад", lambda *_: self._current().go_back())
        self.fwd = self._button("go-next-symbolic", "Вперёд", lambda *_: self._current().go_forward())
        header.pack_start(self.back)
        header.pack_start(self.fwd)
        header.pack_start(self._button("view-refresh-symbolic", "Обновить", lambda *_: self._current().reload()))
        header.pack_start(self._home_button())
        header.pack_start(self._bookmarks_button())
        header.pack_start(self._split_button())

        self.url = Gtk.Entry(hexpand=True, placeholder_text="Поиск или адрес")
        self.url.add_css_class("url")
        self.url.connect("activate", self._on_url_activate)
        header.set_title_widget(self.url)
        self.url.set_icon_from_icon_name(Gtk.EntryIconPosition.SECONDARY, "warp-mic-symbolic")
        self.url.set_icon_activatable(Gtk.EntryIconPosition.SECONDARY, True)
        self.url.set_icon_tooltip_text(Gtk.EntryIconPosition.SECONDARY, "Голосовой ввод (Ctrl+Shift+M)")
        self.url.connect("icon-press", lambda _e, pos: self.voice_toggle("entry") if pos == Gtk.EntryIconPosition.SECONDARY else None)
        self.suggest = Suggest(self)

        header.pack_end(self._menu_button())
        header.pack_end(self._downloads_button())
        self._vpn_busy = False
        self.vpn_btn = Gtk.ToggleButton(icon_name="network-vpn-symbolic", tooltip_text="VPN: Tor или свой прокси")
        self.vpn_btn.add_css_class("hb")
        self.vpn_btn.set_active(app.sessions.vpn)
        self.vpn_btn.connect("toggled", self._on_vpn_toggled)
        header.pack_end(self.vpn_btn)
        header.pack_end(self._shield_button())
        header.pack_end(self._sb_button())
        self.star = self._button("warp-star-symbolic", "В закладки (Ctrl+D)", lambda *_: self._toggle_bookmark())
        header.pack_end(self.star)
        header.pack_end(self._kp_button())
        header.pack_end(self._button("tab-new-symbolic", "Новая вкладка (Ctrl+T)", lambda *_: self.new_tab()))

        box = Adw.ToolbarView()
        box.add_top_bar(header)
        box.add_top_bar(tab_bar)
        box.set_content(self.tab_view)
        self.toasts = Adw.ToastOverlay(child=box)
        self.set_content(self.toasts)

        self._actions()
        self.new_tab()

    @staticmethod
    def _button(icon, tip, cb):
        b = Gtk.Button(icon_name=icon, tooltip_text=tip)
        b.add_css_class("hb")
        b.connect("clicked", cb)
        return b

    # --- голосовой ввод
    def voice_toggle(self, kind):
        """Нажатие на микрофон: если слушаем — закончить фразу и распознать; если нет — начать слушать."""
        if self.app.voice_busy():
            self.app.voice_stop()
        else:
            self.app.voice_listen(kind, self, view=self._current())

    def dictate(self):
        focus = self.get_focus()
        in_entry = focus is not None and (focus is self.url or focus.is_ancestor(self.url))
        self.voice_toggle("entry" if in_entry else "dictate")

    def update_voice(self):
        listening = self.app.listening
        if listening:
            self.url.add_css_class("listening")
        else:
            self.url.remove_css_class("listening")
        self.url.set_icon_tooltip_text(
            Gtk.EntryIconPosition.SECONDARY,
            "Слушаю… нажмите, чтобы закончить" if listening else "Голосовой ввод (Ctrl+Shift+M)")

    def ask_voice_permission(self, origin, callback):
        host = urllib.parse.urlparse(origin).hostname or origin
        d = Adw.AlertDialog(heading="Голосовой ввод для сайта",
                            body=f"Сайт {host} просит включить микрофон для распознавания речи. "
                                 "Записанная фраза будет отправлена в службу распознавания Google.")
        d.add_response("deny", "Запретить")
        d.add_response("once", "Один раз")
        d.add_response("always", "Всегда для этого сайта")
        d.set_response_appearance("always", Adw.ResponseAppearance.SUGGESTED)
        d.set_default_response("once")
        d.set_close_response("deny")
        d.choose(self, None, lambda dlg, res: callback(dlg.choose_finish(res)))

    def _on_permission(self, view, request):
        """Доступ сайтов к микрофону/камере (звонки, голосовой поиск): спрашиваем один раз и запоминаем."""
        if not isinstance(request, WebKit.UserMediaPermissionRequest):
            return False
        origin = urllib.parse.urlsplit(view.get_uri() or "")
        key = f"{origin.scheme}://{origin.netloc}"
        try:
            audio = bool(request.get_property("is-for-audio-device"))
            video = bool(request.get_property("is-for-video-device"))
        except Exception as e:  # noqa: BLE001
            self.app._voice_log(f"доступ {key}: не удалось прочитать тип запроса: {e}")
            request.deny()
            return True
        kinds = (["audio"] if audio else []) + (["video"] if video else [])
        if not kinds:
            request.deny()
            return True
        perms = dict(self.app.cfg["media_perms"])
        if key in perms:
            saved = perms[key]
            ok = saved is True or (isinstance(saved, (list, tuple)) and all(k in saved for k in kinds))
            (request.allow if ok else request.deny)()
            self.app._voice_log(f"доступ {key} {kinds}: запомнено {'разрешить' if ok else 'запретить'}")
            return True
        what = [{"audio": "микрофон", "video": "камеру"}[k] for k in kinds]
        try:
            d = Adw.AlertDialog(heading="Доступ к устройствам",
                                body=f"Сайт {origin.hostname or key} просит доступ: {' и '.join(what)}.")
            d.add_response("deny", "Запретить")
            d.add_response("once", "Один раз")
            d.add_response("always", "Всегда для этого сайта")
            d.set_response_appearance("always", Adw.ResponseAppearance.SUGGESTED)
            d.set_default_response("once")
            d.set_close_response("deny")
        except Exception as e:  # noqa: BLE001
            self.app._voice_log(f"доступ {key}: окно не создалось: {e}")
            request.deny()
            return True

        def done(dlg, res):
            try:
                choice = dlg.choose_finish(res)
            except Exception as e:  # noqa: BLE001
                self.app._voice_log(f"доступ {key}: окно закрылось с ошибкой: {e}")
                choice = "deny"
            if choice == "deny":
                request.deny()
            else:
                request.allow()
            self.app._voice_log(f"доступ {key} {kinds}: {choice}")
            if choice == "always":
                self.app.set_option("media_perms", {**self.app.cfg["media_perms"], key: kinds})

        d.choose(self, None, done)
        return True

    # --- загрузки
    def _downloads_button(self):
        box = Gtk.Box(spacing=4)
        box.append(Gtk.Image(icon_name="warp-download-symbolic", pixel_size=16))
        self.dl_label = Gtk.Label(label="")
        self.dl_label.add_css_class("shield-count")
        self.dl_label.set_visible(False)
        box.append(self.dl_label)
        self.dl_pop = Gtk.Popover()
        self.dl_pop.connect("show", lambda p: self._fill_dl_popover(p))
        btn = Gtk.MenuButton(child=box, popover=self.dl_pop, tooltip_text="Загрузки (Ctrl+J)")
        btn.add_css_class("hb")
        btn.add_css_class("hb-sm")
        self.dl_btn = btn
        return btn

    def update_downloads(self, announce=False):
        items = self.app.downloads.items
        active = [i for i in items if i.state == "active"]
        if active:
            pct = sum(i.progress for i in active) / len(active)
            self.dl_label.set_text(f"{int(pct * 100)}%" if pct > 0 else "…")
            self.dl_label.set_visible(True)
        else:
            self.dl_label.set_visible(False)
        if announce and self.app.get_active_window() is self:
            self.dl_btn.popup()
        elif self.dl_pop.is_visible():
            self._fill_dl_popover(self.dl_pop)

    def _launch(self, path, folder=False):
        launcher = Gtk.FileLauncher.new(Gio.File.new_for_path(path))

        def done(l, res):
            try:
                (l.open_containing_folder_finish if folder else l.launch_finish)(res)
            except GLib.Error:
                self._toast("Не удалось открыть: файл перемещён или удалён?", 4)
        (launcher.open_containing_folder if folder else launcher.launch)(self, None, done)

    def _fill_dl_popover(self, pop):
        dm = self.app.downloads
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin_top=12, margin_bottom=12,
                      margin_start=14, margin_end=14, width_request=400)
        head = Gtk.Box(spacing=8)
        title = Gtk.Label(label="Загрузки", xalign=0, hexpand=True)
        title.add_css_class("heading")
        head.append(title)
        clear = Gtk.Button(label="Очистить")
        clear.add_css_class("flat")
        clear.connect("clicked", lambda *_: dm.clear_finished())
        head.append(clear)
        box.append(head)

        lst = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        for item in dm.items[:30]:
            row = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            top = Gtk.Box(spacing=8)
            ctype = Gio.content_type_guess(item.name, None)[0]
            icon = Gtk.Image.new_from_gicon(Gio.content_type_get_icon(ctype))
            icon.set_pixel_size(24)
            top.append(icon)
            col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True)
            col.append(Gtk.Label(label=item.name, xalign=0, ellipsize=3))
            if item.state == "active":
                text = f"{fmt_size(item.received)}" + (f" из {fmt_size(item.total)}" if item.total > 0 else "") + \
                       (f" · {int(item.progress * 100)}%" if item.progress > 0 else "")
            elif item.state == "done":
                text = f"{fmt_size(item.total or item.received)} · {os.path.dirname(item.dest or '')}"
            elif item.state == "cancelled":
                text = "Отменено"
            else:
                text = f"Ошибка: {item.error}"
            st = Gtk.Label(label=text, xalign=0, ellipsize=3)
            st.add_css_class("caption")
            st.add_css_class("dim-label")
            col.append(st)
            top.append(col)
            if item.state == "active":
                b = Gtk.Button(label="Отмена")
                b.add_css_class("flat")
                b.connect("clicked", lambda _b, i=item: dm.cancel(i))
                top.append(b)
            elif item.state == "done" and item.dest:
                b1 = Gtk.Button(label="Открыть")
                b1.connect("clicked", lambda _b, i=item: self._launch(i.dest))
                b2 = Gtk.Button(label="Папка")
                b2.connect("clicked", lambda _b, i=item: self._launch(i.dest, True))
                top.append(b1)
                top.append(b2)
            row.append(top)
            if item.state == "active":
                bar = Gtk.ProgressBar(fraction=item.progress if item.progress > 0 else 0.0)
                if item.progress <= 0:
                    bar.pulse()
                row.append(bar)
            lst.append(row)
        if dm.items:
            box.append(Gtk.ScrolledWindow(child=lst, propagate_natural_height=True, max_content_height=340,
                                          hscrollbar_policy=Gtk.PolicyType.NEVER))
        else:
            empty = Gtk.Label(label="Пока ничего не скачано.", margin_top=12, margin_bottom=12)
            empty.add_css_class("dim-label")
            box.append(empty)

        box.append(Gtk.Separator())
        where = Gtk.Box(spacing=8)
        lbl = Gtk.Label(label=f"Папка: {dm.folder()}", xalign=0, hexpand=True, ellipsize=2)
        where.append(lbl)
        change = Gtk.Button(label="Изменить…")
        change.connect("clicked", lambda *_: (pop.popdown(), choose_download_dir(self.app, self)))
        where.append(change)
        box.append(where)
        ask = Gtk.Box(spacing=8)
        ask.append(Gtk.Label(label="Спрашивать, куда сохранять", xalign=0, hexpand=True))
        sw = Gtk.Switch(active=self.app.cfg["download_ask"], valign=Gtk.Align.CENTER)
        sw.connect("notify::active", lambda w, _p: self.app.set_option("download_ask", w.get_active()))
        ask.append(sw)
        box.append(ask)
        pop.set_child(box)

    # --- перевод
    def _lang_name(self, code=None):
        code = code or self.app.cfg["tr_lang"]
        return next((n for n, c in translate.LANGS if c == code), code)

    def _targets(self):
        """Основной язык и второй (по умолчанию английский) — оба доступны в меню по правому клику."""
        cfg = self.app.cfg
        out = [cfg["tr_lang"]]
        if cfg["tr_lang2"] and cfg["tr_lang2"] != cfg["tr_lang"]:
            out.append(cfg["tr_lang2"])
        return out

    def _on_context_menu(self, view, menu, hit):
        acts, items = [], []

        def add(label, cb):
            act = Gio.SimpleAction.new(f"warp-tr-{len(acts)}", None)
            act.connect("activate", lambda *_: cb())
            acts.append(act)
            items.append(WebKit.ContextMenuItem.new_from_gaction(act, label, None))
        translated = getattr(view, "_warp_translated", False)
        if hit.context_is_editable():
            add("Надиктовать голосом", lambda: self.app.voice_listen("dictate", self, view=view))
        if hit.context_is_selection():
            for t in self._targets():
                add(f"Перевести выделенное → {self._lang_name(t)}", lambda t=t: self.translate_selection(view, t))
        if translated:
            add("Показать оригинал страницы", lambda: self.restore_page(view))
        for t in self._targets():
            if translated and t == getattr(view, "_warp_tr_target", None):
                continue
            add(f"Перевести страницу → {self._lang_name(t)}", lambda t=t: self.translate_page(view, t))
        view._warp_ctx_actions = acts  # держим ссылки, пока меню открыто
        for i, item in enumerate(items):
            menu.insert(item, i)
        menu.insert(WebKit.ContextMenuItem.new_separator(), len(items))
        return False

    def translate_page(self, view=None, target=None):
        view = view or self._current()
        translated = getattr(view, "_warp_translated", False)
        if translated and target in (None, getattr(view, "_warp_tr_target", None)):
            self.restore_page(view)  # повторный вызов (Ctrl+Shift+Y) возвращает оригинал
            return
        target = target or self.app.cfg["tr_lang"]
        view._warp_tr_err = False
        view._warp_tr_target = target
        self._toast(f"Перевожу страницу → {self._lang_name(target)}…", 4)
        restore = "window.__warpRestore(), " if translated else ""
        view.evaluate_javascript(f"({restore}window.__warpTranslatePage({json.dumps(target)}))",
                                 -1, "warp", None, None, None)

    def restore_page(self, view):
        view.evaluate_javascript("window.__warpRestore()", -1, "warp", None, None, None)
        view._warp_translated = False
        self._toast("Показан оригинал", 2)

    def translate_selection(self, view, target=None):
        target = target or self.app.cfg["tr_lang"]

        def got(v, res):
            try:
                text = (v.evaluate_javascript_finish(res).to_string() or "").strip()
            except GLib.Error:
                text = ""
            if not text:
                self._toast("Ничего не выделено")
                return
            self._translate_and_show(text[:4500], target)
        view.evaluate_javascript("window.getSelection().toString()", -1, "warp", None, None, got)

    def _translate_and_show(self, text, target):
        def work():
            try:
                out, err = translate.translate_text(text, target), None
            except translate.TranslateError as e:
                out, err = "", str(e)
            GLib.idle_add(lambda: (self._show_translation(text, out, err, target), False)[1])
        self._toast("Перевожу…", 2)
        threading.Thread(target=work, daemon=True).start()

    def _show_translation(self, original, result, err, target):
        dlg = Adw.Dialog(title="Перевод", content_width=540)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10, margin_top=14, margin_bottom=14,
                      margin_start=18, margin_end=18)
        cap = Gtk.Label(label="Оригинал", xalign=0)
        cap.add_css_class("caption")
        cap.add_css_class("dim-label")
        box.append(cap)
        box.append(Gtk.Label(label=original, wrap=True, xalign=0, selectable=True, max_width_chars=60))
        row = Gtk.Box(spacing=8, margin_top=6)
        row.append(Gtk.Label(label="Перевести на:", xalign=0))
        codes = [c for _n, c in translate.LANGS]
        dd = Gtk.DropDown.new_from_strings([n for n, _c in translate.LANGS])
        dd.set_selected(codes.index(target) if target in codes else 0)
        row.append(dd)
        box.append(row)
        out = Gtk.Label(label=result if not err else f"Не удалось перевести: {err}", wrap=True, xalign=0,
                        selectable=True, max_width_chars=60)
        out.add_css_class("title-4")
        box.append(out)
        copy = Gtk.Button(label="Копировать перевод", halign=Gtk.Align.END, margin_top=6)
        copy.add_css_class("suggested-action")
        state = {"text": result}
        copy.connect("clicked", lambda *_: (Gdk.Display.get_default().get_clipboard().set(state["text"]),
                                            self._toast("Перевод скопирован", 2), dlg.close()))
        box.append(copy)

        def retarget(d, _p):  # смена языка прямо в окне — сразу новый перевод
            code = codes[d.get_selected()]
            out.set_text("Перевожу…")

            def work():
                try:
                    res, e = translate.translate_text(original, code), None
                except translate.TranslateError as ex:
                    res, e = "", str(ex)

                def done():
                    state["text"] = res
                    out.set_text(res if not e else f"Не удалось перевести: {e}")
                    return False
                GLib.idle_add(done)
            threading.Thread(target=work, daemon=True).start()
        dd.connect("notify::selected", retarget)
        tv = Adw.ToolbarView()
        tv.add_top_bar(Adw.HeaderBar())
        tv.set_content(box)
        dlg.set_child(tv)
        dlg.present(self)

    # --- закладки: лента с искрой, список выпадает под кнопкой
    def _bookmarks_button(self):
        self.bm_pop = Gtk.Popover()
        self.bm_pop.connect("show", self._fill_bm_popover)
        btn = Gtk.MenuButton(child=Gtk.Image(icon_name="warp-bookmarks-symbolic", pixel_size=19), popover=self.bm_pop,
                             tooltip_text="Закладки (Ctrl+Shift+B)")
        btn.add_css_class("bm-btn")
        self.bm_btn = btn
        return btn

    def _fill_bm_popover(self, pop):
        lib = self.app.library
        data = lib.bookmarks(500)
        folders = lib.folders()
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin_top=10, margin_bottom=10,
                      margin_start=10, margin_end=10, width_request=400)
        search = Gtk.SearchEntry(placeholder_text="Поиск по закладкам")
        box.append(search)
        query = {"q": ""}
        groups = []  # (expander | None, listbox, [hay, ...])

        def open_url(url, new_tab=False):
            pop.popdown()
            if new_tab:
                self.new_tab(url)
            else:
                self._current().load_uri(url)

        def make_row(url, title):
            row = Gtk.ListBoxRow()
            row.url = url
            row.hay = f"{title or ''} {url}".lower()
            line = Gtk.Box(spacing=10, margin_top=5, margin_bottom=5, margin_start=6, margin_end=6)
            fav = self.app.favicon_path(url)
            icon = Gtk.Image.new_from_file(fav) if os.path.exists(fav) else Gtk.Image(icon_name="warp-star-filled-symbolic")
            icon.set_pixel_size(22)
            line.append(icon)
            text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True)
            t = Gtk.Label(label=(title or url)[:90], xalign=0, ellipsize=3)
            host = Gtk.Label(label=urllib.parse.urlparse(url).hostname or url, xalign=0, ellipsize=3)
            host.add_css_class("dim-label")
            host.add_css_class("caption")
            text.append(t)
            text.append(host)
            line.append(text)
            row.set_child(line)
            mid = Gtk.GestureClick(button=2)  # средняя кнопка — в новой вкладке
            mid.connect("pressed", lambda *_a, u=url: open_url(u, True))
            row.add_controller(mid)
            return row

        def make_list(items):
            lst = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
            lst.add_css_class("navigation-sidebar")
            haystack = []
            for url, title in items:
                r = make_row(url, title)
                haystack.append(r.hay)
                lst.append(r)
            lst.connect("row-activated", lambda _l, row: open_url(row.url))
            lst.set_filter_func(lambda row: query["q"] in row.hay)
            return lst, haystack

        by_folder = {}
        for url, title, fid in data:
            by_folder.setdefault(fid, []).append((url, title))
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        for fid, name in folders:
            items = by_folder.get(fid)
            if not items:
                continue
            head = Gtk.Box(spacing=8)
            head.append(Gtk.Image(icon_name="warp-folder-symbolic"))
            head.append(Gtk.Label(label=f"{name}  ({len(items)})", xalign=0))
            exp = Gtk.Expander()
            exp.set_label_widget(head)
            lst, hay = make_list(items)
            exp.set_child(lst)
            content.append(exp)
            groups.append((exp, lst, hay))
        if by_folder.get(None):
            lst, hay = make_list(by_folder[None])
            content.append(lst)
            groups.append((None, lst, hay))

        def changed(entry):
            query["q"] = entry.get_text().strip().lower()
            for exp, lst, hay in groups:
                lst.invalidate_filter()
                if exp is not None:
                    match = any(query["q"] in h for h in hay)
                    exp.set_visible(not query["q"] or match)
                    exp.set_expanded(bool(query["q"]) and match)
        search.connect("search-changed", changed)

        if data:
            box.append(Gtk.ScrolledWindow(child=content, propagate_natural_height=True, max_content_height=400,
                                          hscrollbar_policy=Gtk.PolicyType.NEVER))
        else:
            empty = Gtk.Label(label="Закладок пока нет.\nНажмите звёздочку, чтобы добавить страницу.", margin_top=14,
                              margin_bottom=14, justify=Gtk.Justification.CENTER)
            empty.add_css_class("dim-label")
            box.append(empty)
        more = Gtk.Button(label="Папки и все закладки…")
        more.add_css_class("flat")
        more.connect("clicked", lambda *_: (pop.popdown(), show_library(self.app, self)))
        box.append(more)
        pop.set_child(box)
        search.grab_focus()

    # --- KeePassXC
    def _kp_button(self):
        self.kp_pop = Gtk.Popover()
        self.kp_pop.connect("show", self._fill_kp_popover)
        icon = Gtk.Image(icon_name="warp-key-symbolic", pixel_size=24)
        self.kp_btn = Gtk.MenuButton(child=icon, popover=self.kp_pop,
                                     tooltip_text="Пароли KeePassXC (Ctrl+Shift+L — заполнить)")
        self.kp_btn.add_css_class("kp-btn")
        self.update_kp()
        return self.kp_btn

    def update_kp(self):
        state = getattr(self.app, "kp_state", "off")
        for cls in ("kp-on", "kp-warn"):
            self.kp_btn.remove_css_class(cls)
        tips = {"ready": ("kp-on", "KeePassXC подключён — Ctrl+Shift+L заполнит форму"),
                "locked": ("kp-warn", "База KeePassXC закрыта — нажмите, чтобы разблокировать"),
                "unassociated": ("kp-warn", "Нужно один раз подключить WARP к KeePassXC — нажмите"),
                "off": (None, "KeePassXC не запущен или интеграция выключена")}
        cls, tip = tips.get(state, tips["off"])
        if cls:
            self.kp_btn.add_css_class(cls)
        self.kp_btn.set_tooltip_text(tip)

    def _fill_kp_popover(self, pop):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin_top=12, margin_bottom=12,
                      margin_start=14, margin_end=14, width_request=320)
        head = Gtk.Label(label="KeePassXC", xalign=0)
        head.add_css_class("heading")
        box.append(head)
        status = Gtk.Label(label="Проверяю KeePassXC…", xalign=0, wrap=True)
        box.append(status)
        pop.set_child(box)
        view = self._current()
        uri = view.get_uri() if view else None
        kp = self.app.keepass

        def clear_tail():
            child = status.get_next_sibling()
            while child:
                nxt = child.get_next_sibling()
                box.remove(child)
                child = nxt

        def note(text):
            lbl = Gtk.Label(label=text, wrap=True, xalign=0)
            lbl.add_css_class("caption")
            lbl.add_css_class("dim-label")
            box.append(lbl)

        def action_button(label, fn):
            b = Gtk.Button(label=label)
            b.add_css_class("suggested-action")
            b.connect("clicked", lambda *_: fn())
            box.append(b)

        def run(fn, ok_text, wait_text):
            self._toast(wait_text, 6)

            def work():
                try:
                    res = fn()
                    msg = ok_text.format(res) if ok_text else None
                except KeePassError as e:
                    msg = str(e)
                GLib.idle_add(lambda: (msg and self._toast(msg, 5), self._fill_kp_popover(pop), False)[2])
            threading.Thread(target=work, daemon=True).start()

        def render(st, entries, err):
            clear_tail()
            if err:
                status.set_text(err)
            elif st == "off":
                status.set_text("KeePassXC не запущен или интеграция с браузерами выключена.")
                note("В KeePassXC: Настройки → Интеграция с браузером → включить интеграцию.")
            elif st == "locked":
                status.set_text("База KeePassXC закрыта.")
                action_button("Разблокировать", lambda: run(kp.unlock, None, "Введите мастер-пароль в окне KeePassXC"))
            elif st == "unassociated":
                status.set_text("WARP ещё не подключён к вашей базе паролей.")
                action_button("Подключить к KeePassXC",
                              lambda: run(kp.associate, "Подключено: {}", "Подтвердите подключение в окне KeePassXC"))
                note("Один раз: KeePassXC спросит имя подключения — например, warp.")
            elif not self._is_web(uri):
                status.set_text("Подключено. Откройте сайт, чтобы увидеть его пароли.")
            elif not entries:
                status.set_text("Для этого сайта в KeePassXC записей нет.")
                note("Если войдёте на сайте, WARP предложит сохранить пароль.")
            else:
                status.set_text("Выберите запись для заполнения:")
                for e in entries:
                    b = Gtk.Button(label=f"{e['login'] or '(без логина)'} — {e['name']}")
                    b.get_child().set_ellipsize(3)
                    b.connect("clicked", lambda _b, entry=e: (self.kp_fill(entry), pop.popdown()))
                    box.append(b)

        def work():
            st, entries, err = "off", [], ""
            try:
                st = kp.status()
                if st == "ready" and self._is_web(uri):
                    status_hint = "Жду ответа KeePassXC (он может спросить разрешение)…"
                    GLib.idle_add(lambda: (status.set_text(status_hint), False)[1])
                    entries = kp.get_logins(uri)
            except KeePassError as e:
                err = str(e)
            GLib.idle_add(lambda: (render(st, entries, err), False)[1])
        threading.Thread(target=work, daemon=True).start()

    def kp_fill(self, entry):
        view = self._current()
        js = f"window.__warpFill({json.dumps(entry['login'])}, {json.dumps(entry['password'])})"

        def done(v, result):
            try:
                ok = v.evaluate_javascript_finish(result).to_boolean()
            except GLib.Error:
                ok = False
            self._toast("Логин и пароль подставлены" if ok else "На странице не нашлось полей для входа")
        view.evaluate_javascript(js, -1, "warp", None, None, done)

    def kp_autofill(self):
        view = self._current()
        uri = view.get_uri()
        if not self._is_web(uri):
            self._toast("Откройте страницу входа на сайте")
            return
        kp = self.app.keepass

        def work():
            try:
                entries = kp.get_logins(uri)
                err = None
            except KeePassError as e:
                entries, err = [], str(e)

            def done():
                if err:
                    self.kp_btn.popup()  # покажет, что именно нужно сделать
                elif len(entries) == 1:
                    self.kp_fill(entries[0])
                elif entries:
                    self.kp_btn.popup()
                else:
                    self._toast("Для этого сайта в KeePassXC записей нет")
                return False
            GLib.idle_add(done)
        self._toast("Запрашиваю KeePassXC…", 3)
        threading.Thread(target=work, daemon=True).start()

    def offer_save(self, url, login, password, uuid):
        host = urllib.parse.urlparse(url).hostname or url
        update = bool(uuid)
        toast = Adw.Toast.new(f"{'Обновить' if update else 'Сохранить'} пароль для {login or host} в KeePassXC?")
        toast.set_button_label("Обновить" if update else "Сохранить")
        toast.set_timeout(15)

        def save(_t):
            self._toast("Подтвердите в окне KeePassXC, если оно появится", 6)

            def work():
                try:
                    self.app.keepass.set_login(url, login, password, uuid)
                    msg = "Пароль сохранён в KeePassXC"
                except KeePassError as e:
                    msg = f"Не удалось сохранить: {e}"
                GLib.idle_add(lambda: (self._toast(msg, 4), False)[1])
            threading.Thread(target=work, daemon=True).start()
        toast.connect("button-clicked", save)
        self.toasts.add_toast(toast)

    # --- «домой»: эмблема WARP в круге со свечением
    def _home_button(self):
        img = Gtk.Image.new_from_file(os.path.join(HERE, "home.png"))
        img.set_pixel_size(26)
        btn = Gtk.Button(child=img, tooltip_text="Домашняя страница (Alt+Home)")
        btn.add_css_class("home")
        btn.connect("clicked", lambda *_: self.go_home())
        return btn

    def go_home(self):
        self._current().load_uri(self.app.start_uri())

    # --- SponsorBlock: счётчик пропусков
    def _sb_button(self):
        box = Gtk.Box(spacing=5)
        box.append(Gtk.Image(icon_name="media-seek-forward-symbolic"))
        self.sb_label = Gtk.Label(label="0")
        self.sb_label.add_css_class("shield-count")
        box.append(self.sb_label)
        self.sb_pop = Gtk.Popover()
        self.sb_pop.connect("show", self._fill_sb_popover)
        self.sb_btn = Gtk.MenuButton(child=box, popover=self.sb_pop,
                                     tooltip_text="SponsorBlock и реклама YouTube: пропущено на этой вкладке")
        self.sb_btn.set_visible(self.app.cfg["youtube"])
        self.sb_btn.add_css_class("hb")
        return self.sb_btn

    def _yt_stats(self, view=None):
        view = view or self._current()
        return getattr(view, "_warp_yt", None) or {"skips": 0, "sec": 0.0, "ads": 0}

    def update_sb(self):
        self.sb_btn.set_visible(self.app.cfg["youtube"])
        st = self._yt_stats()
        self.sb_label.set_text(str(st["skips"] + st["ads"]))

    @staticmethod
    def _fmt_secs(sec):
        sec = int(sec)
        return f"{sec} с" if sec < 60 else f"{sec // 60} мин {sec % 60} с"

    def _fill_sb_popover(self, pop):
        st = self._yt_stats()
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin_top=12, margin_bottom=12,
                      margin_start=14, margin_end=14, width_request=280)
        head = Gtk.Label(label="SponsorBlock и реклама YouTube", xalign=0)
        head.add_css_class("heading")
        box.append(head)
        for text in (f"Вставок пропущено: {st['skips']}", f"Сэкономлено времени: {self._fmt_secs(st['sec'])}",
                     f"Рекламных роликов пропущено: {st['ads']}", f"Всего за сеанс: {self.app.total_sb}"):
            box.append(Gtk.Label(label=text, xalign=0))
        box.append(Gtk.Separator())
        sw_row = Gtk.Box(spacing=8)
        sw_row.append(Gtk.Label(label="Включено", xalign=0, hexpand=True))
        sw = Gtk.Switch(active=self.app.cfg["youtube"], valign=Gtk.Align.CENTER)

        def toggled(sw_, _p):
            self.app.set_option("youtube", sw_.get_active())
            self._current().reload()
        sw.connect("notify::active", toggled)
        sw_row.append(sw)
        box.append(sw_row)
        note = Gtk.Label(label="Работает на YouTube. Счётчик сбрасывается при полной загрузке страницы.",
                         wrap=True, xalign=0)
        note.add_css_class("caption")
        note.add_css_class("dim-label")
        box.append(note)
        pop.set_child(box)

    # --- щит: счётчик блокировок
    def _shield_button(self):
        box = Gtk.Box(spacing=5)
        box.append(Gtk.Image(icon_name="security-high-symbolic"))
        self.shield_label = Gtk.Label(label="0")
        self.shield_label.add_css_class("shield-count")
        box.append(self.shield_label)
        self.shield_pop = Gtk.Popover()
        self.shield_pop.connect("show", self._fill_shield_popover)
        btn = Gtk.MenuButton(child=box, popover=self.shield_pop, tooltip_text="Заблокировано на этой странице")
        btn.add_css_class("hb")
        return btn

    def _blocked(self, view=None):
        view = view or self._current()
        return getattr(view, "_warp_blocked", None) or Counter()

    def update_shield(self):
        self.shield_label.set_text(str(sum(self._blocked().values())))

    def _fill_shield_popover(self, pop):
        counter = self._blocked()
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin_top=12, margin_bottom=12,
                      margin_start=14, margin_end=14, width_request=280)
        head = Gtk.Label(label=f"Заблокировано на странице: {sum(counter.values())}", xalign=0)
        head.add_css_class("heading")
        box.append(head)
        total = Gtk.Label(label=f"За этот сеанс: {self.app.total_blocked}", xalign=0)
        total.add_css_class("dim-label")
        box.append(total)
        for host, n in counter.most_common(8):
            row = Gtk.Box(spacing=8)
            name = Gtk.Label(label=host, xalign=0, hexpand=True, ellipsize=3)
            row.append(name)
            row.append(Gtk.Label(label=str(n)))
            box.append(row)
        if not counter:
            box.append(Gtk.Label(label="Пока ничего не заблокировано", xalign=0))
        box.append(Gtk.Separator())
        sw_row = Gtk.Box(spacing=8)
        sw_row.append(Gtk.Label(label="Блокировка рекламы", xalign=0, hexpand=True))
        sw = Gtk.Switch(active=self.app.cfg["adblock"], valign=Gtk.Align.CENTER)

        def toggled(sw_, _p):
            self.app.set_option("adblock", sw_.get_active())
            self._current().reload()
        sw.connect("notify::active", toggled)
        sw_row.append(sw)
        box.append(sw_row)
        note = Gtk.Label(label="Счётчик приблизительный: считаются заблокированные запросы, скрытые элементы страницы — нет.",
                         wrap=True, xalign=0)
        note.add_css_class("caption")
        note.add_css_class("dim-label")
        box.append(note)
        pop.set_child(box)

    def _menu_button(self):
        menu = Gio.Menu()
        menu.append("Новая вкладка", "win.new-tab")
        menu.append("Разделить окно пополам", "win.split")
        menu.append("VPN: новая цепочка Tor", "win.tor-new")
        menu.append("Загрузки", "win.downloads")
        menu.append("Перевести страницу", "win.translate")
        menu.append("Закладки и история", "app.library")
        menu.append("Импорт и экспорт…", "app.transfer")
        menu.append("Приватное окно", "app.new-private")
        menu.append("Настройки", "app.preferences")
        menu.append("О программе", "app.about")
        btn = Gtk.MenuButton(icon_name="open-menu-symbolic", menu_model=menu)
        btn.add_css_class("hb")
        return btn

    def _actions(self):
        def add(name, cb, accel):
            act = Gio.SimpleAction.new(name, None)
            act.connect("activate", cb)
            self.add_action(act)
            self.app.set_accels_for_action("win." + name, [accel])
        add("new-tab", lambda *_: self.new_tab(), "<Ctrl>t")
        add("close-tab", lambda *_: self.tab_view.close_page(self.tab_view.get_selected_page()), "<Ctrl>w")
        add("focus-url", lambda *_: self.url.grab_focus(), "<Ctrl>l")
        add("reload", lambda *_: self._current().reload(), "<Ctrl>r")
        add("bookmark", lambda *_: self._toggle_bookmark(), "<Ctrl>d")
        add("home", lambda *_: self.go_home(), "<Alt>Home")
        add("kp-fill", lambda *_: self.kp_autofill(), "<Ctrl><Shift>l")
        add("translate", lambda *_: self.translate_page(), "<Ctrl><Shift>y")
        add("bookmarks", lambda *_: self.bm_btn.popup(), "<Ctrl><Shift>b")
        add("split", lambda *_: self.toggle_split(), "<Ctrl><Alt>s")
        add("tor-new", lambda *_: self.app.tor_new_circuit(), "<Ctrl><Shift>n")
        add("dictate", lambda *_: self.dictate(), "<Ctrl><Shift>m")
        add("downloads", lambda *_: self.dl_btn.popup(), "<Ctrl>j")

    # --- вкладки
    def views(self):
        out = []
        for i in range(self.tab_view.get_n_pages()):
            paned = self.tab_view.get_nth_page(i).get_child()
            out.append(paned.get_start_child())
            if paned.get_end_child() is not None:
                out.append(paned.get_end_child())
        return out

    def _make_view(self, related=None):
        session = self.app.sessions.private if self.private else self.app.sessions.normal
        view = WebKit.WebView(related_view=related) if related is not None else WebKit.WebView(network_session=session)
        view.set_background_color(Gdk.RGBA())
        if related is not None:  # у связанных вкладок может быть общий веб-процесс
            view._warp_shared = related._warp_shared = True
        st = view.get_settings()
        st.set_enable_developer_extras(True)
        try:
            st.set_enable_fullscreen(True)
            print("fullscreen setting:", st.get_enable_fullscreen())
        except Exception as e:
            print("fs-setting-err:", e)
        try:
            st.set_hardware_acceleration_policy(WebKit.HardwareAccelerationPolicy.ALWAYS)
        except Exception:
            pass
        try:
            feats = WebKit.Settings.get_all_features()
            for i in range(feats.get_length()):
                f = feats.get(i)
                ident = f.get_identifier() or ""
                if "ViewTransition" in ident or "view-transition" in ident:
                    try:
                        f.set_enabled(False)
                        print("feature off:", ident)
                    except Exception:
                        pass
        except Exception:
            pass
        for prop, val in (("enable-smooth-scrolling", True), ("enable-page-cache", False),
                          ("enable-back-forward-navigation-gestures", True), ("enable-webrtc", True),
                          ("enable-media-stream", True)):
            try:
                st.set_property(prop, val)
            except TypeError:  # в этой версии WebKit такого свойства нет
                pass
        self.app.features.setup(view)
        view.connect("notify::uri", self._on_uri_changed)
        view.connect("context-menu", self._on_context_menu)
        view.connect("load-failed", self._on_load_failed)
        view.connect("web-process-terminated", self._on_web_crash)
        view.connect("permission-request", self._on_permission)
        if not self.private:
            view.connect("notify::favicon", self._on_favicon)
        view.connect("load-changed", self._on_load_changed)
        view.connect("create", self._on_create)
        view.connect("decide-policy", self._on_decide_policy)
        view.connect("close", self._on_view_close)
        view.connect("enter-fullscreen", self._on_enter_fullscreen)
        view.connect("leave-fullscreen", self._on_leave_fullscreen)
        focus = Gtk.EventControllerFocus()  # какая половина окна сейчас «рабочая» — на неё действует адресная строка
        focus.connect("enter", lambda *_: self._on_view_focus(view))
        view.add_controller(focus)
        return view

    def new_tab(self, uri=None, related=None):
        view = self._make_view(related)
        paned = Gtk.Paned(orientation=Gtk.Orientation.HORIZONTAL, wide_handle=True)
        paned.set_start_child(view)
        paned.set_resize_start_child(True)
        paned.set_shrink_start_child(False)
        paned._warp_active = view
        page = self.tab_view.append(paned)
        page.set_title("Новая вкладка")
        view.bind_property("title", page, "title", GObject.BindingFlags.DEFAULT)
        self.tab_view.set_selected_page(page)
        if related is None:
            view.load_uri(uri or self.app.start_uri())
        return view

    def _current(self):
        page = self.tab_view.get_selected_page()
        if not page:
            return None
        paned = page.get_child()
        active = getattr(paned, "_warp_active", None)
        if active is not None and (active is paned.get_start_child() or active is paned.get_end_child()):
            return active
        return paned.get_start_child()

    # --- разделение окна пополам (только вертикальная перегородка)
    def _split_button(self):
        btn = Gtk.Button(child=Gtk.Image(icon_name="warp-split-symbolic", pixel_size=15),
                         tooltip_text="Разделить окно пополам (Ctrl+Alt+S)")
        btn.add_css_class("hb")
        btn.add_css_class("hb-sm")
        btn.connect("clicked", lambda *_: self.toggle_split())
        self.split_btn = btn
        return btn

    def update_split(self):
        page = self.tab_view.get_selected_page()
        on = bool(page and page.get_child().get_end_child() is not None)
        if on:
            self.split_btn.add_css_class("split-on")
        else:
            self.split_btn.remove_css_class("split-on")

    def toggle_split(self):
        page = self.tab_view.get_selected_page()
        if not page:
            return
        paned = page.get_child()
        if paned.get_end_child() is None:
            second = self._make_view()
            paned.set_end_child(second)
            paned.set_resize_end_child(True)
            paned.set_shrink_end_child(False)
            paned._warp_active = second
            width = paned.get_width() or self.get_width() or 1200
            paned.set_position(max(300, width // 2))
            second.load_uri(self.app.start_uri())
            second.grab_focus()
        else:
            self._collapse_split(paned)
        self.update_split()
        self._on_page_changed()

    def _collapse_split(self, paned):
        paned.set_end_child(None)
        paned._warp_active = paned.get_start_child()
        self.update_split()
        self._on_page_changed()

    def _on_create(self, view, nav):
        new = self.new_tab(related=view)
        new._warp_popup = True  # если это окажется скачиванием, пустую вкладку закроем сами
        return new

    def _on_decide_policy(self, view, decision, dtype):
        """Файлы, которые браузер показать не может (zip, exe, iso…), скачиваем — по умолчанию WebKit их игнорирует."""
        if dtype != WebKit.PolicyDecisionType.RESPONSE:
            return False
        resp = decision.get_response()
        if resp.get_status_code() < 400 and not decision.is_mime_type_supported():
            decision.download()
            return True
        return False

    def _update_opaque(self, view):
        uri = (view.get_uri() or "") if view else ""
        on = bool(self.app.cfg["perf_opaque"] and uri and not uri.startswith(START_BASE))
        if on:
            self.add_css_class("opaque")
        else:
            self.remove_css_class("opaque")

    def toast_download(self, item):
        if item.state == "done":
            t = Adw.Toast.new(f"Загружено: {item.name}")
            if item.dest:
                t.set_button_label("Открыть")
                t.connect("button-clicked", lambda _t: self._launch(item.dest))
            t.set_timeout(5)
            self.toasts.add_toast(t)
        elif item.state == "failed":
            hint = (" Выберите другую папку: Настройки → Загрузки." if "destination" in (item.error or "").lower()
                    or "permission" in (item.error or "").lower() else "")
            self._toast(f"Не удалось скачать {item.name}: {item.error}.{hint}", 8)

    def _on_enter_fullscreen(self, view):
        """Видео на весь экран: убираем верхнюю панель и разворачиваем окно."""
        try:
            open(os.path.expanduser("~/.cache/warp/fs.log"), "a").write("enter-fullscreen " + str(view.get_uri())[:80] + chr(10))
        except Exception:
            pass
        self.header.set_visible(False)
        self.tab_bar.set_visible(False)
        self.add_css_class("opaque")
        if not self.is_fullscreen():
            self.fullscreen()

    def _on_leave_fullscreen(self, view):
        self.header.set_visible(True)
        self.tab_bar.set_visible(True)
        self._update_opaque(view)
        if self.is_fullscreen():
            self.unfullscreen()

    def _on_view_close(self, view):
        tid = getattr(view, "_warp_sleep_timer", 0)
        if tid:
            GLib.source_remove(tid)
            view._warp_sleep_timer = 0
        paned = view.get_ancestor(Gtk.Paned)
        if paned is not None and paned.get_end_child() is view:
            self._collapse_split(paned)
        elif paned is not None:
            self.tab_view.close_page(self.tab_view.get_page(paned))

    def _on_view_focus(self, view):
        paned = view.get_ancestor(Gtk.Paned)
        if paned is None or getattr(paned, "_warp_active", None) is view:
            return
        paned._warp_active = view
        if view is self._current():
            self._show_uri(view)
            self._sync_nav()
            self.update_shield()
            self.update_sb()

    def _on_close_page(self, tab_view, page):
        tab_view.close_page_finish(page, True)
        if tab_view.get_n_pages() == 0:
            # последняя вкладка — показываем стартовую, окно не закрываем
            GLib.idle_add(self._reopen_start)
        return True

    def _reopen_start(self):
        if self.get_root() is None or self.tab_view.get_n_pages() > 0:
            return False
        self.new_tab()
        return False

    # --- спящие фоновые вкладки: освобождают память
    def _iter_pages_views(self):
        for i in range(self.tab_view.get_n_pages()):
            page = self.tab_view.get_nth_page(i)
            paned = page.get_child()
            for v in (paned.get_start_child(), paned.get_end_child()):
                if v is not None:
                    yield page, v

    def _update_sleep(self):
        sel = self.tab_view.get_selected_page()
        for page, view in self._iter_pages_views():
            active = page is sel
            tid = getattr(view, "_warp_sleep_timer", 0)
            if active:
                if tid:
                    GLib.source_remove(tid)
                    view._warp_sleep_timer = 0
                view._warp_audio_tries = 0
                if getattr(view, "_warp_sleeping", False):
                    view._warp_sleeping = False
                    uri = getattr(view, "_warp_sleep_uri", None)
                    if uri and self._is_web(uri):
                        view.load_uri(uri)
            elif not tid and not getattr(view, "_warp_sleeping", False):
                view._warp_sleep_timer = GLib.timeout_add_seconds(SLEEP_AFTER, self._sleep_view, view)

    def _sleep_log(self, view, why):
        try:
            with open(os.path.join(CACHE_DIR, "sleep.log"), "a", encoding="utf-8") as f:
                f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} | {os.path.basename(view.get_uri() or '?')[:40]} | {why}\n")
        except Exception:  # noqa: BLE001
            pass

    def _sleep_view(self, view):
        view._warp_sleep_timer = 0
        try:
            if self.get_root() is None:
                return False
            uri = view.get_uri() or ""
            if getattr(view, "_warp_sleeping", False) or not self._is_web(uri):
                return False
            if view is self._current() or getattr(view, "_warp_shared", False):
                return False
            if view.is_loading():
                self._sleep_log(view, "loading — ждём")
                view._warp_sleep_timer = GLib.timeout_add_seconds(SLEEP_AFTER, self._sleep_view, view)
                return False
            if view.is_playing_audio():
                # звук во вкладке: по умолчанию держим, но не вечно — WebKit часто оставляет
                # флаг аудио застрявшим после паузы, и вкладка копит память бесконечно
                tries = getattr(view, "_warp_audio_tries", 0) + 1
                view._warp_audio_tries = tries
                if not self.app.load_config().get("sleep_audio", True):
                    self._sleep_log(view, f"playing — держим (настройка выкл, попытка {tries})")
                    view._warp_sleep_timer = GLib.timeout_add_seconds(SLEEP_AFTER, self._sleep_view, view)
                    return False
                if tries * SLEEP_AFTER < AUDIO_GRACE:
                    self._sleep_log(view, f"playing — ждём {tries * SLEEP_AFTER}/{AUDIO_GRACE}с")
                    view._warp_sleep_timer = GLib.timeout_add_seconds(SLEEP_AFTER, self._sleep_view, view)
                    return False
                # прежде чем выгружать, спрашиваем страницу, играет ли что-то на самом деле
                view.evaluate_javascript(
                    "[...document.querySelectorAll('video,audio')].some(m => !m.paused && !m.ended && !m.muted)",
                    -1, None, None, None, self._on_playing_checked)
                return False
            self._suspend(view, uri)
        except Exception as e:  # noqa: BLE001
            self._sleep_log(view, f"ОШИБКА: {e}")
            view._warp_sleeping = False
        return False

    def _on_playing_checked(self, view, result):
        try:
            playing = view.evaluate_javascript_finish(result).to_boolean()
        except GLib.Error:
            playing = False
        selected = self.tab_view.get_selected_page()
        if any(v is view and p is selected for p, v in self._iter_pages_views()):
            return  # пока проверяли, вкладку открыли
        if not any(v is view for _p, v in self._iter_pages_views()) or getattr(view, "_warp_sleep_timer", 0):
            return  # вкладку закрыли или уже идёт новый отсчёт
        if playing:
            view._warp_sleep_timer = GLib.timeout_add_seconds(SLEEP_AFTER, self._sleep_view, view)
        else:
            self._suspend(view, view.get_uri() or "")

    def _suspend(self, view, uri):
        view._warp_sleep_uri = uri
        view._warp_sleeping = True
        view._warp_audio_tries = 0
        try:
            view.terminate_web_process()  # процесс вкладки завершается, память освобождается
            self._sleep_log(view, "уснула (web process завершён)")
        except Exception as e:  # noqa: BLE001
            self._sleep_log(view, f"ОШИБКА terminate: {e}")
            view._warp_sleeping = False
            view._warp_sleep_timer = GLib.timeout_add_seconds(SLEEP_AFTER, self._sleep_view, view)

    def _on_page_changed(self, *_):
        view = self._current()
        self._update_sleep()
        if view:
            self._show_uri(view)
            self._sync_nav()
            self.update_shield()
            self.update_sb()
        self.update_split()

    # --- навигация
    def _show_uri(self, view):
        uri = view.get_uri() or ""
        if uri.startswith(START_BASE):
            text = ""
        elif uri.startswith("file://"):
            text = urllib.parse.unquote(uri)
        else:
            text = uri
        self.suggest.silent = True
        self.url.set_text(text)
        self.suggest.silent = False
        self._update_star()
        self._update_opaque(view)

    def _is_web(self, uri):
        return bool(uri) and uri.startswith(("http://", "https://"))

    def _update_star(self):
        view = self._current()
        uri = view.get_uri() if view else None
        on = self._is_web(uri) and self.app.library.is_bookmarked(uri)
        self.star.set_icon_name("warp-star-filled-symbolic" if on else "warp-star-symbolic")
        if on:
            self.star.add_css_class("bookmarked")
        else:
            self.star.remove_css_class("bookmarked")

    def _icon_bytes(self, view):
        """Значок страницы (PNG) — из WebKit, а если его нет, из кэша."""
        tex = view.get_favicon()
        if tex is not None:
            try:
                return bytes(tex.save_to_png_bytes().get_data())
            except Exception:  # noqa: BLE001
                pass
        path = self.app.favicon_path(view.get_uri() or "")
        try:
            with open(path, "rb") as f:
                return f.read()
        except OSError:
            return None

    def _toggle_bookmark(self):
        view = self._current()
        uri = view.get_uri()
        if not self._is_web(uri):
            self._toast("Эту страницу в закладки не добавить")
            return
        lib = self.app.library
        added = not lib.is_bookmarked(uri)
        if added:
            lib.add_bookmark(uri, view.get_title(), self._icon_bytes(view))
            self.app.schedule_start_reload()
        self._update_star()
        self._show_bookmark_editor(uri, added)

    def _show_bookmark_editor(self, uri, added):
        lib = self.app.library
        bm = lib.get_bookmark(uri)
        if bm is None:
            return
        if not hasattr(self, "bm_edit"):
            self.bm_edit = Gtk.Popover()
            self.bm_edit.set_parent(self.star)
        pop = self.bm_edit
        folders = lib.folders()
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin_top=12, margin_bottom=12,
                      margin_start=14, margin_end=14, width_request=320)
        head = Gtk.Label(label="Закладка добавлена" if added else "Изменить закладку", xalign=0)
        head.add_css_class("heading")
        box.append(head)
        title = Gtk.Entry(text=bm["title"] or uri)
        box.append(title)
        row = Gtk.Box(spacing=8)
        row.append(Gtk.Image(icon_name="warp-folder-symbolic"))
        names = ["Без папки"] + [n for _i, n in folders]
        dd = Gtk.DropDown.new_from_strings(names)
        dd.set_hexpand(True)
        ids = [None] + [i for i, _n in folders]
        dd.set_selected(ids.index(bm["folder_id"]) if bm["folder_id"] in ids else 0)
        row.append(dd)
        box.append(row)
        new_folder = Gtk.Entry(placeholder_text="…или создать новую папку")
        box.append(new_folder)
        buttons = Gtk.Box(spacing=8, margin_top=4)
        remove = Gtk.Button(label="Удалить")
        remove.add_css_class("destructive-action")
        done = Gtk.Button(label="Готово", hexpand=True)
        done.add_css_class("suggested-action")
        buttons.append(remove)
        buttons.append(done)
        box.append(buttons)

        def save(*_):
            fid = ids[dd.get_selected()]
            name = new_folder.get_text().strip()
            if name:
                fid = lib.add_folder(name)
            lib.update_bookmark(uri, title.get_text().strip() or uri, fid)
            pop.popdown()
            self.app.schedule_start_reload()
            self._toast("Сохранено в папку «%s»" % (name or names[dd.get_selected()]) if (fid is not None) else "Закладка сохранена")

        def delete(*_):
            lib.remove_bookmark(uri)
            pop.popdown()
            self._update_star()
            self.app.schedule_start_reload()
            self._toast("Закладка удалена")
        done.connect("clicked", save)
        title.connect("activate", save)
        remove.connect("clicked", delete)
        pop.set_child(box)
        pop.popup()
        title.grab_focus()

    ERROR_PAGE = """<!doctype html><html lang="ru"><meta charset="utf-8"><title>Не удалось открыть страницу</title>
<style>
 :root{--a:%(accent)s}
 body{margin:0;min-height:100vh;display:grid;place-items:center;background:#07081a;color:#e9eaff;font:16px/1.5 system-ui,sans-serif}
 .card{max-width:520px;margin:24px;padding:34px 38px;border-radius:22px;background:rgba(255,255,255,.05);border:1px solid rgba(255,255,255,.14);
       box-shadow:0 0 40px color-mix(in srgb,var(--a) 30%%,transparent)}
 h1{margin:0 0 6px;font-weight:300;font-size:26px} .host{color:var(--a);word-break:break-all;margin-bottom:14px}
 p{margin:8px 0;color:#b9bcdc} small{color:#8286ad;word-break:break-all}
 button{margin-top:20px;padding:10px 22px;border-radius:14px;border:2px solid var(--a);background:transparent;color:#fff;font-size:15px;cursor:pointer}
 button:hover{background:color-mix(in srgb,var(--a) 30%%,transparent)}
</style><div class="card"><h1>Не удалось открыть страницу</h1><div class="host">%(host)s</div>
<p>%(reason)s</p><p><small>%(detail)s</small></p><button onclick="location.reload()">Повторить</button></div>"""

    @staticmethod
    def _error_reason(message):
        m = (message or "").lower()
        if "name or service not known" in m or "resolv" in m or "temporary failure in name" in m:
            return "Не найден адрес сайта. Проверьте, нет ли опечатки и работает ли интернет (или VPN)."
        if "refused" in m:
            return "Сайт не принимает соединение. Возможно, сервис остановлен."
        if "timed out" in m or "timeout" in m:
            return "Сайт слишком долго не отвечает. Попробуйте позже."
        if "unreachable" in m:
            return "Нет сетевого маршрута до сайта. Проверьте подключение к интернету или VPN."
        if "tls" in m or "certificate" in m or "ssl" in m:
            return "Не удалось установить защищённое соединение."
        return "Страница не загрузилась."

    def _on_load_failed(self, view, event, uri, error):
        # отмена пользователем и «скачивание вместо открытия» — не ошибки, показывать нечего
        if error.matches(WebKit.NetworkError.quark(), WebKit.NetworkError.CANCELLED) or \
                error.matches(WebKit.PolicyError.quark(), WebKit.PolicyError.FRAME_LOAD_INTERRUPTED_BY_POLICY_CHANGE):
            return False
        if not str(uri).startswith(("http://", "https://")):
            return False
        if self._tor_retry(view, uri, error):
            return True
        host = urllib.parse.urlparse(uri).hostname or uri
        page = self.ERROR_PAGE % {"accent": self.app.cfg["accent"], "host": GLib.markup_escape_text(host),
                                  "reason": self._error_reason(error.message),
                                  "detail": GLib.markup_escape_text(error.message or "")}
        view.load_alternate_html(page, uri, None)
        return True

    def _tor_retry(self, view, uri, error):
        """Сайт не ответил через Tor: меняем цепочку и пробуем ещё раз (не чаще раза в минуту на адрес)."""
        app = self.app
        if not (app.sessions.vpn and app.cfg["vpn_mode"] == "tor" and app.tor.running()):
            return False
        m_ = (error.message or "").lower()
        if not any(k in m_ for k in ("proxy", "socks", "reset", "timed out", "timeout", "unexpectedly", "tls", "handshake",
                                      "could not connect", "connection closed", "broken pipe")):
            return False
        last = getattr(view, "_warp_tor_retry", (None, 0.0))
        now = time.monotonic()
        if last[0] == uri and now - last[1] < 60:
            return False
        view._warp_tor_retry = (uri, now)
        self._toast("Tor: сайт не ответил — меняю цепочку и пробую ещё раз", 4)
        threading.Thread(target=app.tor.new_circuit, daemon=True).start()
        GLib.timeout_add(1500, lambda: (view.load_uri(uri), False)[1])
        return True

    def sync_vpn_button(self):
        self._vpn_busy = True
        self.vpn_btn.set_active(self.app.sessions.vpn)
        self._vpn_busy = False

    def _on_web_crash(self, view, reason):
        if reason == WebKit.WebProcessTerminationReason.TERMINATED_BY_API:
            return  # процесс завершили мы сами (спящая вкладка) — перезагружать не надо
        now = time.monotonic()
        if now - getattr(view, "_warp_last_crash", 0) < 5:  # не зацикливаться на постоянно падающей странице
            self._toast("Вкладка снова завершилась с ошибкой. Нажмите «Обновить», когда будете готовы.", 6)
            return
        view._warp_last_crash = now
        self._toast("Вкладка аварийно завершилась — перезагружаю", 4)
        view.reload()

    def _on_uri_changed(self, view, _pspec):
        if view is self._current():
            self._show_uri(view)

    def _on_favicon(self, view, _pspec):
        tex, uri = view.get_favicon(), view.get_uri()
        if tex is None or not self._is_web(uri) or tex.get_width() < 16:
            return
        path = self.app.favicon_path(uri)
        new = not os.path.exists(path)
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            tex.save_to_png(path)
        except (OSError, GLib.Error):
            return
        if self.app.library.is_bookmarked(uri):  # у закладки значок хранится вместе с ней
            blob = self._icon_bytes(view)
            if blob:
                self.app.library.set_icon(uri, blob)
        if new:
            self.app.schedule_start_reload()

    def _on_load_changed(self, view, event):
        if event == WebKit.LoadEvent.STARTED:
            view._warp_blocked = Counter()
            view._warp_yt = {"skips": 0, "sec": 0.0, "ads": 0}
            view._warp_translated = False
            view._warp_tr_target = None
            view._warp_tr_err = False
            if view is self._current():
                self.update_shield()
                self.update_sb()
        elif event == WebKit.LoadEvent.FINISHED:
            uri = view.get_uri()
            if not self.private and self._is_web(uri):
                self.app.library.add_visit(uri, view.get_title())
            if view is self._current():
                self._update_star()
        self._sync_nav()

    def _sync_nav(self):
        view = self._current()
        if view:
            self.back.set_sensitive(view.can_go_back())
            self.fwd.set_sensitive(view.can_go_forward())

    def _on_url_activate(self, entry):
        uri = normalize(entry.get_text(), self.app.cfg.get("search"))
        if uri:
            self._current().load_uri(uri)
            self._current().grab_focus()

    def _toast(self, text, timeout=3):
        toast = Adw.Toast.new(text)
        toast.set_timeout(timeout)
        self.toasts.add_toast(toast)

    def _vpn_off_button(self, btn):
        self._vpn_busy = True
        btn.set_active(False)
        self._vpn_busy = False

    def _on_vpn_toggled(self, btn):
        if self._vpn_busy:
            return
        app = self.app
        if not btn.get_active():
            app.tor.stop()
            app.sessions.set_vpn(False, "")
            if getattr(self, "_tor_toast", None):
                self._tor_toast.dismiss()
                self._tor_toast = None
            self._toast("VPN выключен")
            app.vpn_changed()
            return
        if app.cfg["vpn_mode"] == "tor":
            self._start_tor(btn)
        else:
            self._start_proxy(btn)

    def _start_tor(self, btn):
        app = self.app
        if not TorVPN.exe():  # встроенного Tor нет (например, Flatpak) — пробуем системный на 127.0.0.1:9050
            def probe():
                try:
                    socket.create_connection(("127.0.0.1", 9050), timeout=2).close()
                    ok = True
                except OSError:
                    ok = False

                def done():
                    if ok:
                        app.sessions.set_vpn(True, "socks5://127.0.0.1:9050")
                        self._toast("VPN включён: системный Tor (127.0.0.1:9050)", 4)
                    else:
                        self._vpn_off_button(btn)
                        self._toast("Tor не найден. NixOS: services.tor.enable = true; (или pkgs.tor в shell.nix)", 9)
                    return False
                GLib.idle_add(done)
            threading.Thread(target=probe, daemon=True).start()
            return
        toast = self._tor_toast = Adw.Toast.new("Tor: запускаю…")
        toast.set_timeout(0)
        self.toasts.add_toast(toast)

        def progress(n):
            toast.set_title(f"Tor: подключение {n}%")

        def ready():
            toast.dismiss()
            self._tor_toast = None
            app.sessions.set_vpn(True, f"socks5://127.0.0.1:{TorVPN.PORT}")
            app.tor.on_died = app.tor_died
            app._tor_restarts = []
            self._toast("VPN включён: трафик идёт через сеть Tor", 4)
            app.vpn_changed()

        def fail(msg):
            toast.dismiss()
            self._tor_toast = None
            self._vpn_off_button(btn)
            self._toast(msg, 9)
        app.tor.start(progress, ready, fail)

    def _start_proxy(self, btn):
        uri = self.app.cfg["proxy"]
        parsed = urllib.parse.urlparse(uri)
        host, port = parsed.hostname, parsed.port

        def work():
            ok = False
            try:
                if host and port:
                    socket.create_connection((host, port), timeout=2).close()
                    ok = True
            except OSError:
                pass
            GLib.idle_add(lambda: (done(ok), False)[1])

        def done(ok):
            if ok:
                self.app.sessions.set_vpn(True, uri)
                self._toast(f"VPN включён: {uri}")
            else:
                self._vpn_off_button(btn)
                self._toast(f"Прокси {host}:{port} не отвечает. Запустите VPN-сервис или выберите режим Tor "
                            "в Настройки → Приватность → VPN.", 8)
        threading.Thread(target=work, daemon=True).start()


# ---------------------------------------------------------------- настройки
def show_preferences(app, parent, page="look"):
    cfg = app.cfg
    dialog = Adw.PreferencesDialog(title="Настройки")
    w = {}

    def switch(group, key, title, subtitle=None):
        row = Adw.SwitchRow(title=title)
        if subtitle:
            row.set_subtitle(subtitle)
        row.set_active(cfg[key])
        row.connect("notify::active", lambda r, _p: app.set_option(key, r.get_active()))
        group.add(row)

    def choice(group, key, title, items):
        row = Adw.ComboRow(title=title, model=Gtk.StringList.new([i[0] for i in items]))
        row.set_selected(next((i for i, it in enumerate(items) if it[1] == cfg[key]), 0))
        row.connect("notify::selected", lambda r, _p: app.set_option(key, items[r.get_selected()][1]))
        group.add(row)


    # ===== Внешний вид =====
    look = Adw.PreferencesPage(title="Внешний вид", icon_name="applications-graphics-symbolic", name="look")

    gp = Adw.PreferencesGroup(title="Готовые темы", description="Нажмите, чтобы применить цвет, свечение и прозрачность.")
    flow = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, max_children_per_line=4, homogeneous=True,
                       row_spacing=8, column_spacing=8)

    def apply_preset(accent, glow, opacity):
        app.set_options(accent=accent, glow=glow, opacity=opacity)
        rgba = Gdk.RGBA()
        rgba.parse(accent)
        w["color"].set_rgba(rgba)
        w["glow"].set_value(glow)
        w["opacity"].set_value(opacity)

    for name, accent, glow, opacity in PRESETS:
        b = Gtk.Button()
        lbl = Gtk.Label(use_markup=True)
        lbl.set_markup(f'<span foreground="{accent}">●</span> {GLib.markup_escape_text(name)}')
        b.set_child(lbl)
        b.connect("clicked", lambda _b, a=accent, g=glow, o=opacity: apply_preset(a, g, o))
        flow.append(b)
    gp.add(flow)
    look.add(gp)

    g = Adw.PreferencesGroup(title="Настройка")
    look.add(g)
    modes = ["system", "dark", "light"]
    combo = Adw.ComboRow(title="Режим", model=Gtk.StringList.new(["Системный", "Тёмный", "Светлый"]))
    combo.set_selected(modes.index(cfg["theme"]) if cfg["theme"] in modes else 1)
    combo.connect("notify::selected", lambda r, _p: app.set_option("theme", modes[r.get_selected()]))
    g.add(combo)

    color_row = Adw.ActionRow(title="Акцентный цвет", subtitle="Цвет свечения, выделения вкладки и стартовой страницы")
    rgba = Gdk.RGBA()
    rgba.parse(cfg["accent"])
    w["color"] = Gtk.ColorDialogButton(dialog=Gtk.ColorDialog(), rgba=rgba, valign=Gtk.Align.CENTER)
    w["color"].connect("notify::rgba", lambda b, _p: app.set_option("accent", rgba_to_hex(b.get_rgba())))
    color_row.add_suffix(w["color"])
    g.add(color_row)

    def scale_row(group, key, title, lo, hi, step):
        row = Adw.ActionRow(title=title)
        scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, lo, hi, step)
        scale.set_value(cfg[key])
        scale.set_draw_value(False)
        scale.set_size_request(220, -1)
        scale.set_valign(Gtk.Align.CENTER)
        scale.connect("value-changed", lambda s: app.set_option(key, round(s.get_value(), 2)))
        row.add_suffix(scale)
        group.add(row)
        w[key] = scale

    scale_row(g, "glow", "Сила свечения", 0.0, 1.0, 0.05)
    scale_row(g, "opacity", "Прозрачность окна", 0.3, 1.0, 0.05)

    # --- производительность
    gp2 = Adw.PreferencesGroup(title="Производительность",
                               description="Если окно иногда подлагивает при прокрутке или видео — включите первый пункт.")
    look.add(gp2)
    switch(gp2, "perf_opaque", "Непрозрачное окно на сайтах",
           "Стекло остаётся на стартовой странице; на сайтах окно сплошное — композитору (Hyprland blur) не нужно размывать фон на каждом кадре")
    switch(gp2, "render_compat", "Совместимый режим отрисовки",
           "Включайте, если картинка рвётся или лагает (бывает на NVIDIA). Нужен перезапуск браузера")
    switch(gp2, "sleep_audio", "Выгружать фоновые вкладки со звуком",
           "Вкладка в фоне выгружается из памяти даже если WebKit считает, что там играет звук (после ~5 минут). Выключите, если слушаете музыку в фоновой вкладке")

    # --- фон стартовой страницы
    gb = Adw.PreferencesGroup(title="Фон стартовой страницы",
                              description="Добавьте свои изображения и выберите одно — или включите случайный выбор.")
    look.add(gb)
    bg_combo = Adw.ComboRow(title="Фон")
    guard = {"busy": False}

    def refresh_bg():
        guard["busy"] = True
        names = ["Без фона"] + list(app.cfg["bg_images"])
        bg_combo.set_model(Gtk.StringList.new(names))
        bg_combo.set_selected(names.index(app.cfg["bg_active"]) if app.cfg["bg_active"] in names else 0)
        guard["busy"] = False

    def bg_selected(row, _p):
        if guard["busy"]:
            return
        names = ["Без фона"] + list(app.cfg["bg_images"])
        i = row.get_selected()
        app.set_option("bg_active", "" if i == 0 else names[i])
    refresh_bg()
    bg_combo.connect("notify::selected", bg_selected)
    gb.add(bg_combo)

    def pick_images(*_):
        fd = Gtk.FileDialog(title="Изображения для фона")
        flt = Gtk.FileFilter()
        flt.set_name("Изображения")
        flt.add_mime_type("image/*")
        store = Gio.ListStore.new(Gtk.FileFilter)
        store.append(flt)
        fd.set_filters(store)

        def done(d, res):
            try:
                files = d.open_multiple_finish(res)
            except GLib.Error:
                return
            os.makedirs(BG_DIR, exist_ok=True)
            names, first = list(app.cfg["bg_images"]), None
            for i in range(files.get_n_items()):
                src = files.get_item(i).get_path()
                base = re.sub(r"[^\w.\- ]", "_", os.path.basename(src))[:80] or "bg.jpg"
                dest, n = base, 1
                while dest in names or os.path.exists(os.path.join(BG_DIR, dest)):
                    stem, ext = os.path.splitext(base)
                    dest, n = f"{stem}-{n}{ext}", n + 1
                try:
                    shutil.copy2(src, os.path.join(BG_DIR, dest))
                except OSError:
                    continue
                names.append(dest)
                first = first or dest
            app.set_options(bg_images=names, bg_active=first or app.cfg["bg_active"])
            refresh_bg()
        fd.open_multiple(app.props.active_window, None, done)

    add_row = Adw.ActionRow(title="Добавить изображения…", subtitle="JPG, PNG, WebP — копии хранятся внутри WARP")
    add_btn = Gtk.Button(label="Выбрать", valign=Gtk.Align.CENTER)
    add_btn.connect("clicked", pick_images)
    add_row.add_suffix(add_btn)
    gb.add(add_row)

    def remove_image(*_):
        name = app.cfg["bg_active"]
        if not name:
            return
        try:
            os.remove(os.path.join(BG_DIR, name))
        except OSError:
            pass
        app.set_options(bg_images=[n for n in app.cfg["bg_images"] if n != name], bg_active="")
        refresh_bg()
    del_row = Adw.ActionRow(title="Удалить выбранное изображение")
    del_btn = Gtk.Button(label="Удалить", valign=Gtk.Align.CENTER)
    del_btn.add_css_class("destructive-action")
    del_btn.connect("clicked", remove_image)
    del_row.add_suffix(del_btn)
    gb.add(del_row)
    switch(gb, "bg_random", "Случайный фон при каждом открытии")
    scale_row(gb, "bg_dim", "Затемнение (чтобы виднелись надписи)", 0.0, 0.9, 0.05)
    scale_row(gb, "bg_blur", "Размытие", 0.0, 24.0, 1.0)
    look.add(Adw.PreferencesGroup(description="Размытие фона даёт композитор (в Hyprland: decoration { blur { enabled = true } })."))
    dialog.add(look)

    # ===== Поиск =====
    sp = Adw.PreferencesPage(title="Поиск", icon_name="system-search-symbolic", name="search")
    gsearch = Adw.PreferencesGroup(title="Поисковая система",
                                   description="Что открывать, когда в адресной строке или на стартовой странице вписать слова, а не адрес сайта.")
    sp.add(gsearch)
    choice(gsearch, "search", "Поисковик", [(n, k) for n, k, _u in SEARCH_ENGINES])
    dialog.add(sp)

    # ===== Стартовая страница / часы =====
    start = Adw.PreferencesPage(title="Часы", icon_name="alarm-symbolic", name="start")
    gc = Adw.PreferencesGroup(title="Часы на стартовой странице", description="Изменения видны сразу на открытой стартовой странице.")
    start.add(gc)

    switch(gc, "clock", "Показывать часы")
    choice(gc, "clock_style", "Вид", [("Цифровые", "digital"), ("Аналоговые (стрелки)", "analog")])
    choice(gc, "clock_pos", "Положение", [("По центру, над логотипом", "center"), ("В правом верхнем углу", "corner")])
    switch(gc, "clock_24h", "24-часовой формат", "Для цифровых часов")
    switch(gc, "clock_seconds", "Показывать секунды")
    switch(gc, "clock_date", "Показывать дату")
    scale_row(gc, "clock_size", "Размер", 0.6, 2.0, 0.1)
    choice(gc, "clock_tz", "Часовой пояс", [
        ("Как в системе", ""), ("Киев", "Europe/Kiev"), ("Москва", "Europe/Moscow"), ("Варшава", "Europe/Warsaw"),
        ("Лондон", "Europe/London"), ("Нью-Йорк", "America/New_York"), ("Токио", "Asia/Tokyo"), ("UTC", "UTC")])
    dialog.add(start)

    # ===== Приватность =====
    priv = Adw.PreferencesPage(title="Приватность", icon_name="security-high-symbolic", name="privacy")
    g2 = Adw.PreferencesGroup(title="Блокировка")
    priv.add(g2)
    switch(g2, "adblock", "Блокировка рекламы и трекеров", "Списки EasyList, EasyPrivacy, uBlock, AdGuard")
    switch(g2, "youtube", "YouTube: SponsorBlock и пропуск рекламы", "Обновление страницы подхватит изменение")
    upd = Adw.ActionRow(title="Обновить списки фильтров сейчас")
    btn = Gtk.Button(label="Обновить", valign=Gtk.Align.CENTER)
    btn.connect("clicked", lambda *_: app.force_refresh_lists())
    upd.add_suffix(btn)
    g2.add(upd)

    g3 = Adw.PreferencesGroup(title="VPN", description="Кнопка VPN в шапке направляет трафик браузера через Tor или через ваш прокси.")
    priv.add(g3)
    mode_row = Adw.ComboRow(title="Режим", model=Gtk.StringList.new(["Tor (встроенный, запускается кнопкой)", "Свой прокси / VPN-сервис"]))
    mode_row.set_selected(0 if cfg["vpn_mode"] == "tor" else 1)
    mode_row.connect("notify::selected", lambda r, _p: app.set_option("vpn_mode", "tor" if r.get_selected() == 0 else "proxy"))
    g3.add(mode_row)
    tor_path = TorVPN.exe()
    g3.add(Adw.ActionRow(title="Статус Tor", subtitle=(f"Найден: {tor_path}" if tor_path else
                                                         "Не найден. NixOS: добавьте pkgs.tor в shell.nix (или установите пакет tor)")))
    presets = [("Tor", "socks5://127.0.0.1:9050"), ("Cloudflare WARP (режим proxy)", "socks5://127.0.0.1:40000"),
               ("Свой адрес", None)]
    proxy = Adw.EntryRow(title="Адрес прокси")
    proxy.set_text(cfg["proxy"])
    proxy.connect("changed", lambda r: app.set_option("proxy", r.get_text().strip()))
    preset_row = Adw.ComboRow(title="Сервис", model=Gtk.StringList.new([p[0] for p in presets]))
    preset_row.set_selected(next((i for i, p in enumerate(presets) if p[1] == cfg["proxy"]), len(presets) - 1))

    def preset_changed(row, _p):
        uri = presets[row.get_selected()][1]
        if uri:
            proxy.set_text(uri)
    preset_row.connect("notify::selected", preset_changed)
    g3.add(preset_row)
    g3.add(proxy)
    g4 = Adw.PreferencesGroup(title="Пароли (KeePassXC)",
                              description="Ключ в шапке подключает WARP к KeePassXC. Ctrl+Shift+L — заполнить форму входа.")
    priv.add(g4)
    switch(g4, "kp_offer_save", "Предлагать сохранить пароль после входа", "Работает, когда KeePassXC открыт и подключён")
    g5 = Adw.PreferencesGroup(title="Перевод страниц",
                              description="Правый клик на странице → «Перевести страницу» или «Перевести выделенное». "
                                          "Текст отправляется в Google Translate, поэтому для приватных страниц не используйте.")
    priv.add(g5)
    choice(g5, "tr_lang", "Переводить на", translate.LANGS)
    choice(g5, "tr_lang2", "Второй язык в меню", translate.LANGS)
    dialog.add(priv)

    # ===== Голос =====
    vp = Adw.PreferencesPage(title="Голос", icon_name="warp-mic-symbolic", name="voice")
    gv = Adw.PreferencesGroup(
        title="Голосовой ввод",
        description="Микрофон в адресной строке и Ctrl+Shift+M — надиктовать в адрес или в поле на странице "
                    "(также правый клик → «Надиктовать»). Кнопки микрофона на сайтах (YouTube и др.) тоже работают. "
                    "Фраза отправляется в службу распознавания Google.")
    vp.add(gv)
    choice(gv, "voice_lang", "Язык распознавания", VOICE_LANGS)
    test_row = Adw.ActionRow(title="Проверить микрофон",
                             subtitle="Покажет, видит ли система микрофон, есть ли звук и отвечает ли служба распознавания")
    tb = Gtk.Button(label="Проверить", valign=Gtk.Align.CENTER)
    tb.add_css_class("suggested-action")
    tb.connect("clicked", lambda *_: show_voice_test(app, app.props.active_window))
    test_row.add_suffix(tb)
    gv.add(test_row)
    forget = Adw.ActionRow(title="Забыть разрешения сайтов", subtitle="Голосовой ввод и доступ к микрофону/камере")
    fb = Gtk.Button(label="Забыть", valign=Gtk.Align.CENTER)
    fb.connect("clicked", lambda *_: (app.set_options(voice_perms={}, media_perms={}),
                                      app.props.active_window._toast("Разрешения сайтов сброшены", 3)))
    forget.add_suffix(fb)
    gv.add(forget)
    dialog.add(vp)

    # ===== Загрузки =====
    dlp = Adw.PreferencesPage(title="Загрузки", icon_name="warp-download-symbolic", name="downloads")
    gd = Adw.PreferencesGroup(title="Куда сохранять файлы")
    dlp.add(gd)
    folder_row = Adw.ActionRow(title="Папка для загрузок", subtitle=app.downloads.folder())

    def refresh_folder():
        folder_row.set_subtitle(app.downloads.folder())
    pick_btn = Gtk.Button(label="Выбрать…", valign=Gtk.Align.CENTER)
    pick_btn.connect("clicked", lambda *_: choose_download_dir(app, app.props.active_window, refresh_folder))
    reset_btn = Gtk.Button(label="По умолчанию", valign=Gtk.Align.CENTER)
    reset_btn.connect("clicked", lambda *_: (app.set_option("download_dir", ""), refresh_folder()))
    folder_row.add_suffix(pick_btn)
    folder_row.add_suffix(reset_btn)
    gd.add(folder_row)
    switch(gd, "download_ask", "Спрашивать, куда сохранять каждый файл", "Покажется окно выбора папки и имени")
    dialog.add(dlp)

    dialog.set_visible_page_name(page)
    dialog.present(parent)


# ---------------------------------------------------------------- закладки и история
def show_library(app, parent, page="bookmarks"):
    lib = app.library
    dlg = Adw.Dialog(title="Закладки и история", content_width=600, content_height=660)
    stack = Adw.ViewStack()
    header = Adw.HeaderBar()
    header.set_title_widget(Adw.ViewSwitcher(policy=Adw.ViewSwitcherPolicy.WIDE, stack=stack))
    tv = Adw.ToolbarView()
    tv.add_top_bar(header)
    tv.set_content(stack)
    dlg.set_child(tv)

    def open_url(url):
        win = app.props.active_window
        dlg.close()
        if win:
            win.new_tab(url)

    def vbox():
        return Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10, margin_top=12, margin_bottom=12,
                       margin_start=12, margin_end=12)

    def trash_button(tip):
        b = Gtk.Button(icon_name="user-trash-symbolic", valign=Gtk.Align.CENTER, tooltip_text=tip)
        b.add_css_class("flat")
        return b

    # ---------------- закладки по папкам
    holder = Gtk.ScrolledWindow(vexpand=True)

    def bookmark_row(url, title, on_remove):
        row = Adw.ActionRow(title=GLib.markup_escape_text((title or url)[:100]),
                            subtitle=GLib.markup_escape_text(url[:120]), activatable=True)
        row.set_title_lines(1)
        row.set_subtitle_lines(1)
        fav = app.favicon_path(url)
        icon = Gtk.Image.new_from_file(fav) if os.path.exists(fav) else Gtk.Image(icon_name="warp-star-filled-symbolic")
        icon.set_pixel_size(22)
        row.add_prefix(icon)
        trash = trash_button("Удалить закладку")
        trash.connect("clicked", lambda *_: on_remove(url))
        row.add_suffix(trash)
        row.connect("activated", lambda _r: open_url(url))
        return row

    def rebuild_bookmarks():
        box = vbox()
        create = Gtk.Box(spacing=8)
        entry = Gtk.Entry(placeholder_text="Новая папка…", hexpand=True)
        make = Gtk.Button(label="Создать папку")

        def new_folder(*_):
            name = entry.get_text().strip()
            if name:
                lib.add_folder(name)
                rebuild_bookmarks()
        make.connect("clicked", new_folder)
        entry.connect("activate", new_folder)
        create.append(entry)
        create.append(make)
        box.append(create)

        def remove_bm(url):
            lib.remove_bookmark(url)
            app.schedule_start_reload()
            rebuild_bookmarks()

        rows = lib.bookmarks(500)
        by_folder = {}
        for url, title, fid in rows:
            by_folder.setdefault(fid, []).append((url, title))
        sections = [(fid, name) for fid, name in lib.folders()] + [(None, "Без папки")]
        shown = False
        for fid, name in sections:
            items = by_folder.get(fid, [])
            if fid is None and not items:
                continue
            shown = True
            head = Gtk.Box(spacing=8, margin_top=6)
            head.append(Gtk.Image(icon_name="warp-folder-symbolic"))
            lbl = Gtk.Label(label=f"{name}  ·  {len(items)}", xalign=0, hexpand=True)
            lbl.add_css_class("heading")
            head.append(lbl)
            if fid is not None:
                del_btn = trash_button("Удалить папку (закладки останутся)")

                def drop(_b, f=fid):
                    lib.delete_folder(f)
                    app.schedule_start_reload()
                    rebuild_bookmarks()
                del_btn.connect("clicked", drop)
                head.append(del_btn)
            box.append(head)
            if items:
                lst = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
                lst.add_css_class("boxed-list")
                for url, title in items:
                    lst.append(bookmark_row(url, title, remove_bm))
                box.append(lst)
            else:
                note = Gtk.Label(label="Папка пуста. Перенести закладку сюда можно звёздочкой в шапке.", xalign=0, wrap=True)
                note.add_css_class("dim-label")
                box.append(note)
        if not shown and not lib.folders():
            empty = Gtk.Label(label="Пока пусто. Закладку добавляет звёздочка в шапке (Ctrl+D).", margin_top=30)
            empty.add_css_class("dim-label")
            box.append(empty)
        holder.set_child(box)

    rebuild_bookmarks()

    # ---------------- история
    def build_history():
        box = vbox()
        lst = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        lst.add_css_class("boxed-list")
        rows = lib.history()
        if rows:
            clear = Gtk.Button(label="Очистить историю", halign=Gtk.Align.END)
            clear.add_css_class("destructive-action")

            def do_clear(_b):
                lib.clear_history()
                child = lst.get_first_child()
                while child:
                    nxt = child.get_next_sibling()
                    lst.remove(child)
                    child = nxt
            clear.connect("clicked", do_clear)
            box.append(clear)
        for url, title in rows:
            row = Adw.ActionRow(title=GLib.markup_escape_text((title or url)[:100]),
                                subtitle=GLib.markup_escape_text(url[:120]), activatable=True)
            row.set_title_lines(1)
            row.set_subtitle_lines(1)
            trash = trash_button("Удалить")

            def remove(_b, r=row, u=url):
                lib.remove_history(u)
                lst.remove(r)
            trash.connect("clicked", remove)
            row.add_suffix(trash)
            row.connect("activated", lambda _r, u=url: open_url(u))
            lst.append(row)
        if rows:
            box.append(lst)
        else:
            empty = Gtk.Label(label="История пуста.", margin_top=40)
            empty.add_css_class("dim-label")
            box.append(empty)
        return Gtk.ScrolledWindow(vexpand=True, child=box)

    stack.add_titled_with_icon(holder, "bookmarks", "Закладки", "warp-bookmarks-symbolic")
    stack.add_titled_with_icon(build_history(), "history", "История", "document-open-recent-symbolic")
    stack.set_visible_child_name(page)
    dlg.present(parent)


# ---------------------------------------------------------------- проверка микрофона
def show_voice_test(app, parent):
    vm = voice_module()
    dlg = Adw.Dialog(title="Проверка микрофона", content_width=540)
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, margin_top=14, margin_bottom=14,
                  margin_start=18, margin_end=18)
    bar = Gtk.LevelBar(min_value=0.0, max_value=1.0, value=0.0)
    bar.set_size_request(-1, 14)
    box.append(bar)
    log = Gtk.Label(wrap=True, xalign=0, yalign=0, selectable=True, vexpand=True, max_width_chars=70)
    log.add_css_class("monospace")
    box.append(Gtk.ScrolledWindow(child=log, min_content_height=190, vexpand=True))
    again = Gtk.Button(label="Проверить ещё раз", halign=Gtk.Align.END)
    again.add_css_class("suggested-action")
    box.append(again)
    state = {"rec": None, "lines": []}

    def add_line(text):
        state["lines"].append(text)
        log.set_text("\n".join(state["lines"]))
        app._voice_log("проверка: " + text)

    def run(*_):
        state["lines"] = []
        log.set_text("")
        bar.set_value(0.0)
        if vm is None:
            add_line(f"Голосовой модуль не загрузился: {_voice_error}")
            return
        if app.voice_busy():
            add_line("Микрофон сейчас занят другой записью — завершите её и повторите.")
            return
        again.set_sensitive(False)
        state["rec"] = vm.diagnose(app.cfg["voice_lang"], add_line,
                                   lambda db: bar.set_value(max(0.0, min(1.0, (db + 70.0) / 70.0))),
                                   lambda: again.set_sensitive(True))
    again.connect("clicked", run)
    dlg.connect("closed", lambda *_: state["rec"] and state["rec"].abort())
    tv = Adw.ToolbarView()
    tv.add_top_bar(Adw.HeaderBar())
    tv.set_content(box)
    dlg.set_child(tv)
    dlg.present(parent)
    run()


# ---------------------------------------------------------------- импорт и экспорт
def show_transfer(app, parent):
    win = app.props.active_window
    dlg = Adw.Dialog(title="Импорт и экспорт", content_width=580, content_height=660)
    toasts = Adw.ToastOverlay()
    page = Adw.PreferencesPage()
    toasts.set_child(page)
    tv = Adw.ToolbarView()
    tv.add_top_bar(Adw.HeaderBar())
    tv.set_content(toasts)
    dlg.set_child(tv)

    def toast(text):
        toasts.add_toast(Adw.Toast.new(text))

    def pick(title, callback, save_name=None):
        fd = Gtk.FileDialog(title=title)
        if save_name:
            fd.set_initial_name(save_name)

            def done(d, res):
                try:
                    f = d.save_finish(res)
                except GLib.Error:
                    return
                callback(f.get_path())
            fd.save(win, None, done)
        else:
            def done(d, res):
                try:
                    f = d.open_finish(res)
                except GLib.Error:
                    return
                callback(f.get_path())
            fd.open(win, None, done)

    def row(group, title, subtitle, label, cb):
        r = Adw.ActionRow(title=GLib.markup_escape_text(title), subtitle=GLib.markup_escape_text(subtitle))
        r.set_subtitle_lines(1)
        b = Gtk.Button(label=label, valign=Gtk.Align.CENTER)
        b.connect("clicked", lambda *_: cb())
        r.add_suffix(b)
        group.add(r)

    # --- действия
    def import_bookmarks(path):
        try:
            items = importers.read_bookmarks(path)
        except Exception as e:  # noqa: BLE001
            toast(f"Не удалось прочитать: {e}")
            return
        added = app.library.add_bookmarks(items)
        app.schedule_start_reload()
        toast(f"Закладок найдено: {len(items)}, добавлено новых: {added}")

    def open_tabs(tabs):
        tabs = tabs[:200]
        if not tabs:
            toast("Вкладок не найдено")
            return
        for url, _title in tabs:
            win.new_tab(url)
        toast(f"Открыто вкладок: {len(tabs)}")

    def import_tabs(path):
        try:
            open_tabs(importers.read_tabs_file(path))
        except Exception as e:  # noqa: BLE001
            toast(f"Не удалось прочитать: {e}")

    def current_tabs():
        out = []
        for w in app.get_windows():
            if isinstance(w, BrowserWindow) and not w.private:
                for v in w.views():
                    u = v.get_uri()
                    if u and u.startswith(("http://", "https://")):
                        out.append((u, v.get_title() or u))
        return out

    def export_bookmarks(path):
        items = app.library.export_rows()
        importers.export_bookmarks_html(path, items)
        toast(f"Закладок сохранено: {len(items)}")

    def export_tabs(path):
        tabs = current_tabs()
        importers.export_tabs_json(path, tabs)
        toast(f"Вкладок сохранено: {len(tabs)}")

    # --- закладки
    g1 = Adw.PreferencesGroup(title="Импорт закладок")
    sources = importers.detect_bookmark_sources()
    for label, path in sources:
        row(g1, label, path, "Импорт", lambda p=path: import_bookmarks(p))
    if not sources:
        g1.set_description("Профили других браузеров не найдены" +
                           (" (внутри Flatpak доступ к ним закрыт — используйте файл)." if importers.IN_FLATPAK else "."))
    row(g1, "Из файла…", "HTML-закладки, файл Bookmarks (Chrome/Brave/Edge) или places.sqlite (Firefox)", "Выбрать",
        lambda: pick("Файл закладок", import_bookmarks))
    page.add(g1)

    # --- вкладки
    g2 = Adw.PreferencesGroup(title="Импорт вкладок",
                              description="Открытые вкладки Firefox читаются из его сессии. У Chrome и Edge формат закрытый — перенесите их закладками.")
    for label, path in importers.detect_tab_sources():
        row(g2, label, "Вкладки из последней сессии", "Открыть", lambda p=path: import_tabs(p))
    row(g2, "Из файла…", "Список ссылок (.txt), JSON из WARP или HTML-закладки", "Выбрать",
        lambda: pick("Файл со вкладками", import_tabs))
    page.add(g2)

    # --- экспорт
    g3 = Adw.PreferencesGroup(title="Экспорт")
    row(g3, "Закладки в HTML", "Подходит для импорта в любой браузер", "Сохранить",
        lambda: pick("Сохранить закладки", export_bookmarks, "warp-bookmarks.html"))
    row(g3, "Открытые вкладки в файл", f"Сейчас открыто: {len(current_tabs())}", "Сохранить",
        lambda: pick("Сохранить вкладки", export_tabs, "warp-tabs.json"))
    page.add(g3)

    dlg.present(parent)


# ---------------------------------------------------------------- приложение
class WarpApp(Adw.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.DEFAULT_FLAGS)
        self.cfg = load_config()
        self.sessions = None
        self.features = None
        self.css = Gtk.CssProvider()
        self.total_blocked = 0
        self.library = None
        self._voice = None
        self.listening = False
        self.keepass = None
        self.tor = TorVPN()
        self.total_sb = 0
        self._reload_id = 0

    # --- голосовой ввод
    LANG_FIX = {"ru": "ru-RU", "uk": "uk-UA", "en": "en-US", "de": "de-DE", "fr": "fr-FR", "es": "es-ES",
                "it": "it-IT", "pl": "pl-PL", "tr": "tr-TR", "zh": "zh-CN", "ja": "ja-JP"}

    def _voice_log(self, msg):
        """Короткий журнал голосового ввода (cache/warp/voice.log) — чтобы разбирать сбои."""
        try:
            os.makedirs(CACHE_DIR, exist_ok=True)
            path = os.path.join(CACHE_DIR, "voice.log")
            if os.path.exists(path) and os.path.getsize(path) > 100_000:
                os.remove(path)
            with open(path, "a", encoding="utf-8") as f:
                f.write(time.strftime("%H:%M:%S ") + msg + "\n")
        except OSError:
            pass

    @staticmethod
    def _voice_err_text(err):
        if err.code == "no-speech":
            return "Речь не слышна. Проверьте микрофон: Настройки → Голос → «Проверить микрофон»"
        return str(err)

    def voice_busy(self):
        return self._voice is not None and self._voice.active()

    def voice_stop(self):
        if self._voice is not None:
            self._voice.stop()

    def _voice_lang(self, lang):
        lang = (lang or "").strip().replace("_", "-")
        if not lang:
            return self.cfg["voice_lang"]
        return self.LANG_FIX.get(lang.split("-")[0].lower(), lang) if "-" not in lang else lang

    def _set_listening(self, on):
        self.listening = on
        for win in self.get_windows():
            if isinstance(win, BrowserWindow):
                win.update_voice()

    def _site_event(self, view, rid, payload):
        payload = dict(payload, id=rid)
        view.evaluate_javascript(f"window.__warpSpeechEv({json.dumps(json.dumps(payload))})", -1, "warp", None, None, None)

    def voice_request(self, view, msg):
        """Сайт вызвал SpeechRecognition.start()/stop()/abort() — спрашиваем разрешение и слушаем."""
        win, rid, cmd = self.window_for(view), msg.get("id"), msg.get("cmd")
        origin = str(msg.get("host") or "")
        self._voice_log(f"сайт {origin}: {cmd} lang={msg.get('lang')!r}")
        if cmd == "blocked":
            if win:
                win._toast("Голосовой ввод: сайт запустил запись без вашего клика — заблокировано", 5)
            return
        if win is None or voice_module() is None:
            reason = _voice_error or "нет окна браузера"
            self._voice_log(f"голосовой модуль недоступен: {reason}")
            if win:
                win._toast(f"Голосовой ввод недоступен: {reason}", 9)
            if rid is not None:
                self._site_event(view, rid, {"type": "error", "error": "service-not-allowed"})
            return
        if cmd == "stop":
            self.voice_stop()
        elif cmd == "abort":
            if self._voice is not None:
                self._voice.cancel()
        elif cmd == "start":
            perms = self.cfg["voice_perms"]

            def go():
                self.voice_listen("site", win, view=view, rid=rid, lang=msg.get("lang"))
            if msg.get("again") or perms.get(origin) is True:
                go()
            elif perms.get(origin) is False:
                win._toast("Голосовой ввод для этого сайта запрещён (Настройки → Голос → «Забыть»)", 5)
                self._site_event(view, rid, {"type": "error", "error": "not-allowed"})
            else:
                def decided(choice):
                    self._voice_log(f"ответ на запрос разрешения: {choice}")
                    if choice == "deny":
                        win._toast("Голосовой ввод для сайта запрещён", 4)
                        self._site_event(view, rid, {"type": "error", "error": "not-allowed"})
                        return
                    if choice == "always":
                        self.set_option("voice_perms", {**self.cfg["voice_perms"], origin: True})
                    go()
                win.ask_voice_permission(origin, decided)

    def voice_listen(self, kind, win, view=None, rid=None, lang=None):
        """kind: site (кнопка микрофона на сайте) | dictate (в поле на странице) | entry (в адресную строку)"""
        vm = voice_module()
        if vm is None:
            win._toast("Голосовой ввод недоступен: не найден GStreamer", 5)
            return
        if self._voice is None:
            self._voice = vm.VoiceInput()
        lang = self._voice_lang(lang)

        self._voice_log(f"слушаю: kind={kind} lang={lang}")

        def on_event(k):
            self._voice_log(f"  событие {k}")
            if k == "audiostart":
                self._set_listening(True)
                if kind != "site":
                    win._toast("Слушаю… говорите (кнопка микрофона — закончить)", 3)
            if kind == "site" and view is not None:
                self._site_event(view, rid, {"type": k})

        def on_final(alts, err):
            self._set_listening(False)
            self._voice_log("  итог: " + (f"ошибка {err.code}: {err}" if err is not None else f"«{alts[0]['transcript']}»"))
            if kind == "site":
                if err is not None and err.code != "aborted":
                    win._toast(self._voice_err_text(err), 6)
                if err is not None:
                    code = err.code if err.code in ("no-speech", "audio-capture", "network") else None
                    self._site_event(view, rid, {"type": "error", "error": code, "message": str(err)} if code
                                     else {"type": "end"})
                else:
                    self._site_event(view, rid, {"type": "result", "alternatives": alts})
                return
            if err is not None:
                if err.code != "aborted":
                    win._toast(str(err), 5)
                return
            text = alts[0]["transcript"].strip()
            if kind == "entry":
                win.url.set_text(text)
                win.url.set_position(-1)
                win._on_url_activate(win.url)
                return

            def inserted(v, res):
                try:
                    ok = v.evaluate_javascript_finish(res).to_boolean()
                except GLib.Error:
                    ok = False
                if not ok:
                    Gdk.Display.get_default().get_clipboard().set(text)
                    win._toast(f"Нет поля для ввода — текст скопирован: «{text[:60]}»", 5)
            view.evaluate_javascript(f"window.__warpInsertText({json.dumps(text)})", -1, "warp", None, None, inserted)

        if not self._voice.start(lang, on_event, on_final) and kind == "site" and view is not None:
            self._site_event(view, rid, {"type": "error", "error": "aborted"})

    def toast(self, text, timeout=4):
        win = self.get_active_window()
        if isinstance(win, BrowserWindow):
            win._toast(text, timeout)

    def vpn_changed(self):
        for win in self.get_windows():
            if isinstance(win, BrowserWindow):
                win.sync_vpn_button()

    def tor_new_circuit(self):
        if not (self.sessions.vpn and self.tor.running()):
            self.toast("VPN через Tor сейчас не включён", 3)
            return

        def work():
            ok = self.tor.new_circuit()
            GLib.idle_add(lambda: (self.toast("Tor: новые цепочки будут использованы для следующих запросов" if ok
                                              else "Tor не ответил на запрос новой цепочки", 4), False)[1])
        threading.Thread(target=work, daemon=True).start()

    def tor_died(self):
        """Tor неожиданно завершился при включённом VPN — пробуем поднять заново, но не бесконечно."""
        if not self.sessions.vpn:
            return
        now = time.monotonic()
        self._tor_restarts = [t for t in getattr(self, "_tor_restarts", []) if now - t < 600]
        if len(self._tor_restarts) >= 3:
            self.sessions.set_vpn(False, "")
            self.vpn_changed()
            self.toast("VPN выключен: Tor несколько раз подряд завершился сам. Проверьте сеть и включите снова.", 9)
            return
        self._tor_restarts.append(now)
        self.toast("Tor неожиданно завершился — перезапускаю…", 4)
        self.tor.start(lambda n: None,
                       lambda: self.toast("VPN снова работает", 3),
                       lambda msg: (self.sessions.set_vpn(False, ""), self.vpn_changed(), self.toast(msg, 8)))

    def notify_download(self, item):
        win = self.get_active_window()
        if isinstance(win, BrowserWindow):
            win.toast_download(item)

    def downloads_changed(self, announce=False):
        for win in self.get_windows():
            if isinstance(win, BrowserWindow):
                win.update_downloads(announce)

    def window_for(self, view):
        for win in self.get_windows():
            if isinstance(win, BrowserWindow) and view in win.views():
                return win
        return None

    def on_form_submit(self, view, msg):
        """Страница отправила форму с паролем: предлагаем сохранить в KeePassXC (если есть что предложить)."""
        win = self.window_for(view)
        url, login, pw = str(msg.get("url", "")), str(msg.get("login", ""))[:200], str(msg.get("password", ""))
        if not win or win.private or not self.cfg["kp_offer_save"] or not pw or len(pw) > 500 \
                or not url.startswith(("http://", "https://")):
            return

        def work():
            try:
                if self.keepass.status() != "ready":
                    return
                entries = self.keepass.get_logins(url)
            except KeePassError:
                return
            same = [e for e in entries if e["login"] == login]
            if any(e["password"] == pw for e in same):
                return
            uuid = same[0]["uuid"] if same else ""
            GLib.idle_add(lambda: (win.offer_save(url, login, pw, uuid), False)[1])
        threading.Thread(target=work, daemon=True).start()

    def do_shutdown(self):
        self.tor.stop()
        Adw.Application.do_shutdown(self)

    def sb_changed(self, view):
        for win in self.get_windows():
            if isinstance(win, BrowserWindow) and win._current() is view:
                win.update_sb()

    def shield_changed(self, view):
        for win in self.get_windows():
            if isinstance(win, BrowserWindow) and win._current() is view:
                win.update_shield()

    def favicon_path(self, url):
        host = (urllib.parse.urlparse(url).hostname or "").lower()
        path = os.path.join(CACHE_DIR, "favicons", re.sub(r"[^a-z0-9.-]", "_", host) + ".png")
        if not os.path.exists(path) and self.library:  # кэш очищен — берём значок, сохранённый вместе с закладкой
            blob = self.library.icon(url)
            if blob:
                try:
                    os.makedirs(os.path.dirname(path), exist_ok=True)
                    with open(path, "wb") as f:
                        f.write(blob)
                except OSError:
                    pass
        return path

    def start_links(self):
        out = []
        for title, url in self.library.top_links(8):
            path = self.favicon_path(url)
            out.append([title, url, GLib.filename_to_uri(path, None) if os.path.exists(path) else ""])
        return out

    def poll_keepass(self):
        if self.get_active_window() is None:  # браузер в фоне — не будим KeePassXC и процессор
            return True

        def work():
            try:
                st = self.keepass.status()
            except Exception:  # noqa: BLE001
                st = "off"

            def done():
                if st != getattr(self, "kp_state", None):
                    self.kp_state = st
                    for win in self.get_windows():
                        if isinstance(win, BrowserWindow):
                            win.update_kp()
                return False
            GLib.idle_add(done)
        threading.Thread(target=work, daemon=True).start()
        return True

    def is_dark(self):
        return Adw.StyleManager.get_default().get_dark()

    def start_uri(self):
        c = self.cfg
        q = {"accent": c["accent"], "glow": c["glow"], "theme": "dark" if self.is_dark() else "light",
             "clock": "1" if c["clock"] else "0", "cs": c["clock_style"], "cpos": c["clock_pos"],
             "c24": "1" if c["clock_24h"] else "0", "csec": "1" if c["clock_seconds"] else "0",
             "cdate": "1" if c["clock_date"] else "0", "csize": c["clock_size"], "ctz": c["clock_tz"],
             "search": search_url(c.get("search"))}
        imgs = [f for f in c["bg_images"] if os.path.exists(os.path.join(BG_DIR, f))]
        chosen = random.choice(imgs) if (c["bg_random"] and imgs) else (c["bg_active"] if c["bg_active"] in imgs else "")
        if chosen:
            q["bg"] = GLib.filename_to_uri(os.path.join(BG_DIR, chosen), None)
            q["bgdim"], q["bgblur"] = c["bg_dim"], c["bg_blur"]
        links = self.start_links() if self.library else []
        if links:
            q["links"] = json.dumps(links, ensure_ascii=False)
        return f"{START_BASE}?{urllib.parse.urlencode(q)}"

    def schedule_start_reload(self):
        """Перезагрузить открытые стартовые страницы (с задержкой, чтобы ползунки не мигали)."""
        if self._reload_id:
            GLib.source_remove(self._reload_id)

        def do():
            self._reload_id = 0
            uri = self.start_uri()
            for win in self.get_windows():
                if isinstance(win, BrowserWindow):
                    for view in win.views():
                        if (view.get_uri() or "").startswith(START_BASE):
                            view.load_uri(uri)
            return False
        self._reload_id = GLib.timeout_add(300, do)

    def on_ui_message(self, view, value):
        if value.to_string() == "clock" and (view.get_uri() or "").startswith(START_BASE):
            show_preferences(self, self.props.active_window, "start")

    def apply_theme(self):
        scheme = {"system": Adw.ColorScheme.DEFAULT, "dark": Adw.ColorScheme.FORCE_DARK,
                  "light": Adw.ColorScheme.FORCE_LIGHT}[self.cfg["theme"]]
        Adw.StyleManager.get_default().set_color_scheme(scheme)
        css = build_css(self.cfg, self.is_dark())
        if hasattr(self.css, "load_from_string"):
            self.css.load_from_string(css)
        else:
            self.css.load_from_data(css.encode())

    def set_options(self, **kw):
        self.cfg.update(kw)
        save_config(self.cfg)
        keys = set(kw)
        if keys & {"theme", "accent", "glow", "opacity"}:
            self.apply_theme()
        if keys & {"adblock", "youtube"}:
            self.features.changed()
            for win in self.get_windows():
                if isinstance(win, BrowserWindow):
                    win.update_sb()
        if "proxy" in keys and self.sessions.vpn:
            self.sessions.set_vpn(True, self.cfg["proxy"])
        if "perf_opaque" in keys:
            for win in self.get_windows():
                if isinstance(win, BrowserWindow):
                    win._update_opaque(win._current())
        if keys & START_KEYS:
            self.schedule_start_reload()

    def set_option(self, key, value):
        self.set_options(**{key: value})

    def force_refresh_lists(self):
        for name in abp.LISTS:  # сделать списки «устаревшими»
            p = os.path.join(CACHE_DIR, "lists", name + ".txt")
            if os.path.exists(p):
                os.utime(p, (0, 0))
        self.features.refresh()

    def do_startup(self):
        Adw.Application.do_startup(self)
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(), self.css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        self.apply_theme()
        Adw.StyleManager.get_default().connect("notify::dark", lambda *_: self.apply_theme())
        self.downloads = Downloads(self)
        self.sessions = Sessions(on_download=self.downloads.start)
        self.library = Library(os.path.join(DATA_DIR, "library.db"))
        self.keepass = KeePass(os.path.join(CONFIG_DIR, "keepassxc.json"))
        self.kp_state = "off"
        GLib.timeout_add_seconds(15, self.poll_keepass)
        GLib.timeout_add_seconds(2, lambda: (self.poll_keepass(), False)[1])  # первый опрос — когда окно уже нарисовано
        Gtk.IconTheme.get_for_display(Gdk.Display.get_default()).add_search_path(os.path.join(HERE, "icons"))
        self.features = Features(self)

        def action(name, cb, accel=None):
            a = Gio.SimpleAction.new(name, None)
            a.connect("activate", cb)
            self.add_action(a)
            if accel:
                self.set_accels_for_action("app." + name, [accel])

        action("new-private", lambda *_: BrowserWindow(self, private=True).present(), "<Ctrl><Shift>p")
        action("preferences", lambda *_: show_preferences(self, self.props.active_window), "<Ctrl>comma")
        action("library", lambda *_: show_library(self, self.props.active_window), "<Ctrl><Shift>o")
        action("transfer", lambda *_: show_transfer(self, self.props.active_window))
        action("about", self._about)

    def do_activate(self):
        win = self.props.active_window or BrowserWindow(self)
        win.present()

    def _about(self, *_):
        Adw.AboutDialog(application_name="WARP Browser", application_icon=APP_ID, version="0.9.34",
                        comments="Личный браузер на WebKitGTK").present(self.props.active_window)


def trim_web_cache(limit_mb=400):
    """Держим WebKitCache под лимитом: при переполнении чистим кэш целиком (cookies/данные не трогаем)."""
    cache = os.path.join(CACHE_DIR, "WebKitCache")
    try:
        total = 0
        for root, _dirs, files in os.walk(cache):
            for f in files:
                try:
                    total += os.path.getsize(os.path.join(root, f))
                except OSError:
                    pass
        if total > limit_mb * 1024 * 1024:
            if os.path.isdir(cache):
                shutil.rmtree(cache)
            os.makedirs(cache, exist_ok=True)
    except Exception:  # noqa: BLE001
        pass


def apply_render_compat():
    """Настройка «Совместимый режим отрисовки»: кадры через разделяемую память (медленнее, но надёжнее)."""
    try:
        with open(CONFIG_PATH, encoding="utf-8") as f:
            compat = bool(json.load(f).get("render_compat"))
    except Exception:  # noqa: BLE001
        compat = False
    if compat:
        os.environ["WEBKIT_DMABUF_RENDERER_FORCE_SHM"] = "1"


def main():
    os.environ.pop("WEBKIT_DISABLE_COMPOSITING_MODE", None)
    os.environ.pop("WEBKIT_DISABLE_DMABUF_RENDERER", None)
    os.environ.pop("GSK_RENDERER", None)
    os.environ.pop("LIBGL_ALWAYS_SOFTWARE", None)
    os.environ.pop("WEBKIT_SKIA_CPU_PAINTING", None)
    apply_render_compat()
    trim_web_cache()
    return WarpApp().run(sys.argv)


if __name__ == "__main__":
    sys.exit(main())
