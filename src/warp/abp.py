"""Конвертер списков фильтров Adblock Plus / uBlock / AdGuard -> правила WebKit content blocker.

Поддерживается основное: сетевые правила (||domain^, подстроки, типы ресурсов,
third-party, domain=), исключения (@@) и простые косметические правила (##selector).
Всё, что WebKit выразить не может (scriptlets, removeparam, redirect, csp ...), пропускается.
"""
import os
import re
import time
import urllib.request

MAX_RULES = 140000  # лимит WebKit — 150000 на один список
STALE_SECONDS = 3 * 24 * 3600

LISTS = {
    "easylist": "https://easylist.to/easylist/easylist.txt",
    "easyprivacy": "https://easylist.to/easylist/easyprivacy.txt",
    "ublock-filters": "https://ublockorigin.github.io/uAssets/filters/filters.txt",
    "adguard-base": "https://filters.adtidy.org/extension/ublock/filters/2.txt",
    "adguard-russian": "https://filters.adtidy.org/extension/ublock/filters/1.txt",
    "adguard-ukrainian": "https://filters.adtidy.org/extension/ublock/filters/23.txt",
}

TYPE_MAP = {
    "script": "script", "image": "image", "stylesheet": "style-sheet", "css": "style-sheet",
    "xmlhttprequest": "raw", "xhr": "raw", "subdocument": "document", "document": None,
    "font": "font", "media": "media", "popup": "popup", "websocket": "raw",
}
SKIP_OPTS = {
    "removeparam", "redirect", "redirect-rule", "csp", "replace", "rewrite", "header",
    "denyallow", "to", "from", "cname", "empty", "mp4", "badfilter", "inline-script",
    "inline-font", "genericblock", "elemhide", "generichide", "specifichide", "all",
    "object", "other", "ping", "permissions", "uritransform", "urlskip", "method",
}
BAD_COSMETIC = re.compile(
    r":(has-text|-abp-|xpath|matches-|upward|remove|style|contains|if|watch|min-text|others|nth-ancestor|-js)|\+js\(|\{|\\")
OPT_TAIL = re.compile(r"^[\w~,=|.*:/\-]+$")
ASCII = re.compile(r"^[\x20-\x7e]+$")


def _dom(d):
    """Домен для WebKit: нижний регистр, punycode, с '*' для поддоменов. None — если нельзя."""
    d = d.strip().lower().lstrip("*.")
    if not d or "/" in d or " " in d:
        return None
    try:
        d = d.encode("idna").decode("ascii")
    except UnicodeError:
        return None
    return "*" + d


def _doms(items):
    out = [_dom(x) for x in items]
    return None if any(x is None for x in out) else out


def _esc(s):
    return re.sub(r"([.+?^${}()|\[\]\\])", r"\\\1", s)


def _pattern_to_regex(p):
    """Образец ABP -> url-filter WebKit или None, если выразить нельзя."""
    if p.startswith("/") and p.endswith("/") and len(p) > 2:
        return None  # regex-правила пропускаем
    prefix = ""
    if p.startswith("||"):
        prefix = r"^[^:/?#]+://+([^:/?#]+\.)?"
        p = p[2:]
    elif p.startswith("|"):
        prefix = "^"
        p = p[1:]
    suffix = ""
    if p.endswith("|"):
        suffix = "$"
        p = p[:-1]
    if len(p.replace("*", "").replace("^", "")) < 3:
        return None
    out = []
    for i, ch in enumerate(p):
        if ch == "*":
            out.append(".*")
        elif ch == "^":
            out.append(r"[/:?=&]?" if i == len(p) - 1 else r"[/:?=&]")
        else:
            out.append(_esc(ch))
    rx = prefix + "".join(out) + suffix
    rx = rx.replace(".*.*", ".*")
    if not ASCII.match(rx) or len(rx) > 300:
        return None
    return rx


def _parse_options(opts):
    """-> (resource_types, load_type, if_domain, unless_domain, case_sensitive) или None."""
    types, load_type, ifd, unl, case = [], None, [], [], False
    for o in opts.split(","):
        o = o.strip()
        if not o:
            continue
        neg = o.startswith("~")
        name = o[1:] if neg else o
        key, _, val = name.partition("=")
        key = key.lower()
        if key in ("third-party", "3p"):
            load_type = "first-party" if neg else "third-party"
        elif key in ("first-party", "1p"):
            load_type = "third-party" if neg else "first-party"
        elif key == "domain":
            for d in val.split("|"):
                if not d:
                    continue
                x = _dom(d[1:] if d.startswith("~") else d)
                if x is None:
                    return None
                (unl if d.startswith("~") else ifd).append(x)
        elif key == "match-case":
            case = True
        elif key == "important":
            pass
        elif key in TYPE_MAP:
            if neg or TYPE_MAP[key] is None:
                return None
            types.append(TYPE_MAP[key])
        elif key in SKIP_OPTS:
            return None
        else:
            return None
    if ifd and unl:
        return None
    return types, load_type, ifd, unl, case


def convert_line(line):
    """-> (kind, rule) где kind in {'block','hide','allow'} или None."""
    line = line.strip()
    if not line or line.startswith(("!", "[", "# ")) or line.startswith("%"):
        return None
    # правила, которые WebKit выразить не может: скриптлеты, HTML-фильтры, расширенный CSS
    if re.search(r"#[@$%?]{1,2}#|\$@?\$|#\?#", line):
        return None
    # косметика
    if "##" in line:
        domains, _, sel = line.partition("##")
        if not sel or BAD_COSMETIC.search(sel) or sel.startswith(("+js", "^")):
            return None
        trig = {"url-filter": ".*"}
        if domains:
            ds = domains.split(",")
            neg = [d for d in ds if d.startswith("~")]
            pos = [d for d in ds if not d.startswith("~")]
            if neg and pos:
                return None
            doms = _doms(pos) if pos else _doms([d[1:] for d in neg])
            if doms is None:
                return None
            trig["if-domain" if pos else "unless-domain"] = doms
        if not ASCII.match(sel):
            return None
        return "hide", {"trigger": trig, "action": {"type": "css-display-none", "selector": sel}}

    exception = line.startswith("@@")
    if exception:
        line = line[2:]
    opts = ""
    if "$" in line:
        head, _, tail = line.rpartition("$")
        if OPT_TAIL.match(tail):
            line, opts = head, tail
    if re.match(r"^[\w.*~-]+(,[\w.*~-]+)+$", line):
        return None
    rx = _pattern_to_regex(line)
    if rx is None:
        return None
    types, load_type, ifd, unl, case = ("", None, [], [], False)
    parsed = _parse_options(opts) if opts else ([], None, [], [], False)
    if parsed is None:
        return None
    types, load_type, ifd, unl, case = parsed
    trig = {"url-filter": rx}
    if case:
        trig["url-filter-is-case-sensitive"] = True
    if types:
        trig["resource-type"] = types
    if load_type:
        trig["load-type"] = [load_type]
    if ifd:
        trig["if-domain"] = ifd
    if unl:
        trig["unless-domain"] = unl
    action = {"type": "ignore-previous-rules"} if exception else {"type": "block"}
    return ("allow" if exception else "block"), {"trigger": trig, "action": action}


def convert(texts):
    """texts: список текстов списков -> список правил WebKit (с учётом лимита)."""
    block, hide, allow = [], [], []
    seen = set()
    for text in texts:
        for line in text.splitlines():
            r = convert_line(line)
            if not r:
                continue
            kind, rule = r
            key = repr(rule)
            if key in seen:
                continue
            seen.add(key)
            {"block": block, "hide": hide, "allow": allow}[kind].append(rule)
    # Общие правила «скрыть элемент» (без привязки к сайту) применяются на КАЖДОЙ странице и сильно тормозят
    # пересчёт стилей (в замерах: 3-кратное замедление). Оставляем только самые полезные; правила для конкретных
    # сайтов дёшевы и сохраняются полностью.
    scoped = [r for r in hide if "if-domain" in r["trigger"]]
    generic = [r for r in hide if "if-domain" not in r["trigger"]]
    generic = _pick_generic(generic)
    # сначала блокировки, потом косметика, исключения — в самом конце
    budget = MAX_RULES - len(allow)
    rules = (block + scoped + generic)[:max(budget, 0)] + allow
    return rules


GENERIC_COSMETIC_LIMIT = 600
_AD_WORDS = re.compile(r"ad|banner|sponsor|promo|popup|cookie|advert|sticky|outbrain|taboola|widget", re.I)
_SIMPLE = re.compile(r"^[.#][\w-]+$")


def _pick_generic(rules):
    """Простые селекторы вида .class/#id, где есть «рекламные» слова; не больше GENERIC_COSMETIC_LIMIT."""
    simple = [r for r in rules if _SIMPLE.match(r["action"]["selector"])]
    ads = [r for r in simple if _AD_WORDS.search(r["action"]["selector"])]
    return ads[:GENERIC_COSMETIC_LIMIT]


def chunk(rules, size=15000):
    """Режем на куски: время компиляции в WebKit растёт быстрее, чем линейно.
    Исключения (@@) добавляются в каждый кусок — они действуют только внутри своего списка."""
    allow = [r for r in rules if r["action"]["type"] == "ignore-previous-rules"]
    rest = [r for r in rules if r["action"]["type"] != "ignore-previous-rules"]
    return [rest[i:i + size] + allow for i in range(0, len(rest), size)] or []


# ---------- загрузка ----------
def _path(cache_dir, name):
    return os.path.join(cache_dir, "lists", name + ".txt")


def lists_stale(cache_dir):
    for name in LISTS:
        p = _path(cache_dir, name)
        if not os.path.exists(p) or time.time() - os.path.getmtime(p) > STALE_SECONDS:
            return True
    return False


def download_lists(cache_dir, urls=None):
    """Скачивает списки (по одному: сбой одного не мешает остальным). -> сколько скачано."""
    os.makedirs(os.path.join(cache_dir, "lists"), exist_ok=True)
    ok = 0
    for name, url in (urls or LISTS).items():
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "WARP-browser"})
            with urllib.request.urlopen(req, timeout=30) as r:
                data = r.read()
            if len(data) > 1000:
                with open(_path(cache_dir, name), "wb") as f:
                    f.write(data)
                ok += 1
        except Exception as e:  # noqa: BLE001
            print(f"списки: {name}: {e}")
    return ok


def build_from_cache(cache_dir):
    texts = []
    for name in LISTS:
        p = _path(cache_dir, name)
        if os.path.exists(p):
            with open(p, encoding="utf-8", errors="ignore") as f:
                texts.append(f.read())
    return convert(texts) if texts else []
