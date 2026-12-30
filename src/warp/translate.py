"""Перевод текста через публичный эндпоинт Google Translate (без ключа).
Адрес можно подменить переменной окружения WARP_TRANSLATE_URL (для тестов или своего сервера)."""
import json
import os
import re
import threading
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

URL = os.environ.get("WARP_TRANSLATE_URL", "https://translate.googleapis.com/translate_a/single")
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/605.1.15 (KHTML, like Gecko) WARP"

LANGS = [("Русский", "ru"), ("Українська", "uk"), ("English", "en"), ("Deutsch", "de"), ("Français", "fr"),
         ("Español", "es"), ("Italiano", "it"), ("Polski", "pl"), ("Türkçe", "tr"), ("中文", "zh-CN"), ("日本語", "ja")]

_cache = {}
_lock = threading.Lock()


class TranslateError(Exception):
    pass


def _request(text, target, source="auto"):
    data = urllib.parse.urlencode({"client": "gtx", "sl": source, "tl": target, "dt": "t", "q": text}).encode()
    req = urllib.request.Request(URL, data=data, headers={"User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            payload = json.load(r)
    except Exception as e:  # noqa: BLE001
        raise TranslateError(str(e)) from e
    try:
        return "".join(seg[0] for seg in payload[0] if seg and seg[0])
    except (TypeError, IndexError) as e:
        raise TranslateError("Неожиданный ответ сервиса перевода") from e


def _chunks(text, size=4000):
    """Режем длинный текст на части по строкам, чтобы каждый запрос был не длиннее size."""
    out, cur = [], ""
    for line in text.split("\n"):
        while len(line) > size:
            if cur:
                out.append(cur)
                cur = ""
            out.append(line[:size])
            line = line[size:]
        if len(cur) + len(line) + 1 > size and cur:
            out.append(cur)
            cur = ""
        cur = f"{cur}\n{line}" if cur else line
    if cur:
        out.append(cur)
    return out


def _remember(key, value):
    with _lock:
        if len(_cache) > 3000:  # не растём бесконечно
            for k in list(_cache)[:500]:
                _cache.pop(k, None)
        _cache[key] = value


def translate_text(text, target):
    """Перевод одного текста (абзацы с переводами строк сохраняются)."""
    text = text.strip()
    if not text:
        return ""
    key = (target, text)
    with _lock:
        if key in _cache:
            return _cache[key]
    parts = [_request(chunk, target) for chunk in _chunks(text)]
    out = "".join(parts)
    _remember(key, out)
    return out


def translate_many(texts, target):
    """Переводит список коротких фрагментов пачкой. Если построчное соответствие нарушилось — по одному."""
    clean = [re.sub(r"\s+", " ", t).strip() for t in texts]
    todo = [i for i, t in enumerate(clean) if t and (target, t) not in _cache]
    result = {}
    if todo:
        joined = "\n".join(clean[i] for i in todo)
        try:
            lines = _request(joined, target).split("\n")
        except TranslateError:
            raise
        if len(lines) == len(todo):
            for i, line in zip(todo, lines):
                result[i] = line.strip()
        else:  # переводчик склеил или разбил строки — надёжный, но медленный путь
            with ThreadPoolExecutor(max_workers=6) as pool:
                for i, line in zip(todo, pool.map(lambda j: _request(clean[j], target), todo)):
                    result[i] = line.strip()
        for i, line in result.items():
            _remember((target, clean[i]), line)
    out = []
    for i, t in enumerate(clean):
        out.append(result.get(i) if i in result else _cache.get((target, t), "") if t else "")
    return out
