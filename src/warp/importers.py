"""Импорт и экспорт закладок и вкладок: Firefox/LibreWolf/Zen, Chrome/Chromium/Brave/Vivaldi/Edge/Opera, HTML."""
import glob
import html
import json
import os
import shutil
import sqlite3
import struct
import tempfile
from html.parser import HTMLParser

IN_FLATPAK = os.path.exists("/.flatpak-info")


def _p(path):
    return os.path.expanduser(path)


# ------------------------------------------------------------ поиск профилей
FIREFOX_ROOTS = {
    "Firefox": "~/.mozilla/firefox",
    "Firefox (Flatpak)": "~/.var/app/org.mozilla.firefox/.mozilla/firefox",
    "LibreWolf": "~/.librewolf",
    "Zen": "~/.zen",
}
CHROMIUM_ROOTS = {
    "Google Chrome": "~/.config/google-chrome",
    "Chromium": "~/.config/chromium",
    "Brave": "~/.config/BraveSoftware/Brave-Browser",
    "Vivaldi": "~/.config/vivaldi",
    "Microsoft Edge": "~/.config/microsoft-edge",
    "Opera": "~/.config/opera",
}


def detect_bookmark_sources():
    """-> [(метка, путь к файлу)]. Внутри Flatpak профили других браузеров недоступны — только «Из файла»."""
    if IN_FLATPAK:
        return []
    out = []
    for name, root in FIREFOX_ROOTS.items():
        for f in sorted(glob.glob(os.path.join(_p(root), "*", "places.sqlite"))):
            out.append((f"{name} · {os.path.basename(os.path.dirname(f))}", f))
    for name, root in CHROMIUM_ROOTS.items():
        files = glob.glob(os.path.join(_p(root), "*", "Bookmarks")) + glob.glob(os.path.join(_p(root), "Bookmarks"))
        for f in sorted(files):
            profile = os.path.basename(os.path.dirname(f))
            out.append((f"{name} · {profile}", f))
    return out


def detect_tab_sources():
    if IN_FLATPAK:
        return []
    out = []
    for name, root in FIREFOX_ROOTS.items():
        for f in sorted(glob.glob(os.path.join(_p(root), "*", "sessionstore-backups", "recovery.jsonlz4"))):
            out.append((f"{name} · {os.path.basename(os.path.dirname(os.path.dirname(f)))}", f))
    return out


# ------------------------------------------------------------ чтение закладок
def _web(url):
    return isinstance(url, str) and url.startswith(("http://", "https://"))


def _firefox_bookmarks(path):
    tmp = tempfile.mkdtemp()
    try:
        for suffix in ("", "-wal", "-shm"):  # копия: файл заблокирован, пока Firefox запущен
            if os.path.exists(path + suffix):
                shutil.copy(path + suffix, os.path.join(tmp, "places.sqlite" + suffix))
        con = sqlite3.connect(os.path.join(tmp, "places.sqlite"))
        rows = con.execute(
            "SELECT p.url, COALESCE(NULLIF(b.title, ''), p.title, p.url) FROM moz_bookmarks b "
            "JOIN moz_places p ON b.fk = p.id WHERE b.type = 1 AND p.url LIKE 'http%'").fetchall()
        con.close()
        return [(u, t) for u, t in rows]
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _chromium_bookmarks(path):
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    out = []

    def walk(node):
        if node.get("type") == "url" and _web(node.get("url")):
            out.append((node["url"], node.get("name") or node["url"]))
        for child in node.get("children", []):
            walk(child)
    for root in data.get("roots", {}).values():
        if isinstance(root, dict):
            walk(root)
    return out


class _NetscapeParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.items, self._href, self._text = [], None, []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self._href = dict(attrs).get("href")
            self._text = []

    def handle_data(self, data):
        if self._href is not None:
            self._text.append(data)

    def handle_endtag(self, tag):
        if tag == "a" and self._href is not None:
            if _web(self._href):
                self.items.append((self._href, "".join(self._text).strip() or self._href))
            self._href = None


def _html_bookmarks(path):
    parser = _NetscapeParser()
    with open(path, encoding="utf-8", errors="ignore") as f:
        parser.feed(f.read())
    return parser.items


def read_bookmarks(path):
    """Формат определяется по содержимому. -> [(url, title)]"""
    with open(path, "rb") as f:
        head = f.read(16)
    if head.startswith(b"SQLite format 3"):
        return _firefox_bookmarks(path)
    if head.lstrip().startswith(b"{"):
        return _chromium_bookmarks(path)
    return _html_bookmarks(path)


# ------------------------------------------------------------ вкладки
def lz4_block(src, size=None):
    """Минимальный разборщик LZ4-блока (для сессий Firefox: recovery.jsonlz4)."""
    dst, i, n = bytearray(), 0, len(src)
    while i < n:
        token = src[i]
        i += 1
        lit = token >> 4
        if lit == 15:
            while True:
                b = src[i]
                i += 1
                lit += b
                if b != 255:
                    break
        dst += src[i:i + lit]
        i += lit
        if i >= n:
            break
        offset = src[i] | (src[i + 1] << 8)
        i += 2
        ml = token & 15
        if ml == 15:
            while True:
                b = src[i]
                i += 1
                ml += b
                if b != 255:
                    break
        ml += 4
        start = len(dst) - offset
        if offset >= ml:
            dst += dst[start:start + ml]
        else:
            for k in range(ml):
                dst.append(dst[start + k])
    return bytes(dst)


def read_firefox_tabs(path):
    with open(path, "rb") as f:
        data = f.read()
    if data[:8] != b"mozLz40\0":
        raise ValueError("Это не файл сессии Firefox")
    session = json.loads(lz4_block(data[12:], struct.unpack("<I", data[8:12])[0]))
    tabs = []
    for window in session.get("windows", []):
        for tab in window.get("tabs", []):
            entries = tab.get("entries", [])
            if not entries:
                continue
            e = entries[min(max(tab.get("index", len(entries)), 1), len(entries)) - 1]
            if _web(e.get("url")):
                tabs.append((e["url"], e.get("title") or e["url"]))
    return tabs


def read_tabs_file(path):
    """Список вкладок из нашего JSON, из текста «одна ссылка в строке» или из HTML-закладок."""
    with open(path, "rb") as f:
        head = f.read(8)
    if head.startswith(b"mozLz4"):
        return read_firefox_tabs(path)
    with open(path, encoding="utf-8", errors="ignore") as f:
        text = f.read()
    stripped = text.lstrip()
    if stripped.startswith(("{", "[")):
        data = json.loads(text)
        items = data.get("tabs", []) if isinstance(data, dict) else data
        out = []
        for it in items:
            url = it.get("url") if isinstance(it, dict) else it
            if _web(url):
                out.append((url, (it.get("title") if isinstance(it, dict) else None) or url))
        return out
    if "<a " in text.lower():
        return _html_bookmarks(path)
    return [(line.strip(), line.strip()) for line in text.splitlines() if _web(line.strip())]


# ------------------------------------------------------------ экспорт
def export_bookmarks_html(path, items):
    """items: [(url, title)] или [(url, title, имя_папки)] -> Netscape HTML, понятный любому браузеру."""
    groups = {}
    for it in items:
        groups.setdefault(it[2] if len(it) > 2 else None, []).append(it)

    def link(it, indent):
        return f'{indent}<DT><A HREF="{html.escape(it[0], quote=True)}">{html.escape(it[1] or it[0])}</A>'

    lines = ['<!DOCTYPE NETSCAPE-Bookmark-file-1>',
             '<META HTTP-EQUIV="Content-Type" CONTENT="text/html; charset=UTF-8">',
             '<TITLE>Bookmarks</TITLE>', '<H1>Bookmarks</H1>', '<DL><p>']
    for it in groups.pop(None, []):
        lines.append(link(it, "    "))
    for folder in sorted(groups, key=str.lower):
        lines += [f'    <DT><H3>{html.escape(folder)}</H3>', '    <DL><p>']
        lines += [link(it, "        ") for it in groups[folder]]
        lines.append('    </DL><p>')
    lines.append('</DL><p>')
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


def export_tabs_json(path, tabs):
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"tabs": [{"url": u, "title": t} for u, t in tabs]}, f, ensure_ascii=False, indent=2)
