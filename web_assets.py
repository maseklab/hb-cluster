# ==============================================================================
# HB CLUSTER MANAGER - SOUBORY WEBU (web_assets.py, 2.20.0-dev.18)
# ==============================================================================
"""Stránka a skripty webu tak, aby se otevřely co nejrychleji, hlavně na telefonu:
- stránka se šablonami přeloženými už při sestavení obrazu (static/vendor/hb-page.html a hb-render.js, web/build-app.js). Použije se, jen když
  vznikla ze stejných souborů index.html a app.js, jaké Manager má – jinak dostane prohlížeč index.html a přeloží si je sám jako do 2.20.0-dev.17,
- adresa každého souboru nese otisk jeho obsahu (?v=…). Takový soubor prohlížeč po prvním otevření znovu nestahuje; po aktualizaci Manageru má
  otisk jiný, takže se nikdy nepoužije starý,
- skripty má Manager v paměti už zkomprimované, nekomprimují se při každém otevření.

Soubory se čtou jen ve vlákně požadavku (page, script), nikdy ve smyčce serveru – ta se ptá jen paměti (is_current)."""
import gzip
import hashlib
import json
import os
import re
import threading

import manager_core as mc

KEEP = "private, max-age=31536000, immutable"      # soubor s otiskem v adrese se nikdy nezmění
SCRIPTS = {"/app.js": "app.js", "/locales.js": "locales.js", "/static/vendor/hb-render.js": "static/vendor/hb-render.js"}
_LINK = re.compile(r'((?:src|href)=["\'])(/(?:static/[^"\'?]+|(?:app|locales)\.js|favicon\.ico))(["\'])')

_lock = threading.Lock()
_files = {}                                        # cesta → {"fp": otisk souboru na disku, "v": otisk obsahu, "raw", "gz"}
_known = {}                                        # adresa → otisk obsahu, se kterým je v poslední stránce
_page = {"fp": None, "html": ""}


def _read(path: str, keep: bool = False) -> dict:
    """Soubor s otiskem obsahu; keep = nechat v paměti i obsah a zkomprimovanou podobu. {} = není."""
    try:
        st = os.stat(path)
        fp = (st.st_mtime_ns, st.st_size)
        with _lock:
            x = _files.get(path)
        if x is None or x["fp"] != fp or (keep and "gz" not in x):
            with open(path, "rb") as f:
                raw = f.read()
            x = {"fp": fp, "v": hashlib.sha256(raw).hexdigest()[:12]}
            if keep:
                x.update(raw=raw, gz=gzip.compress(raw, 9, mtime=0))
            with _lock:
                _files[path] = x
        return x
    except OSError:
        return {}


def _path_of(url: str) -> str:
    return os.path.join(mc.STATIC_DIR, *url.split("/")[2:]) if url.startswith("/static/") else os.path.join(mc.APP_BASE_DIR, url.lstrip("/"))


def compiled() -> str:
    """Cesta ke stránce s přeloženými šablonami, "" = není nebo nesedí na index.html a app.js."""
    try:
        d = os.path.join(mc.STATIC_DIR, "vendor")
        with open(os.path.join(d, "hb-page.json"), encoding="utf-8") as f:
            want = json.load(f).get("src")
        h = hashlib.sha256()
        for n in ("index.html", "app.js"):
            with open(os.path.join(mc.APP_BASE_DIR, n), "rb") as f:
                h.update(f.read())
        p = os.path.join(d, "hb-page.html")
        return p if want == h.hexdigest() and os.path.isfile(p) and os.path.isfile(os.path.join(d, "hb-render.js")) else ""
    except (OSError, ValueError, AttributeError):
        return ""


def page() -> str:
    """HTML webu s otisky v adresách souborů; "" = index.html chybí. Barevné téma doplní main._themed."""
    fp = []
    for p in ("index.html", "app.js", "locales.js", "static/vendor/hb-page.json", "static/vendor/hb-tailwind.css", "static/vendor/hb-themes.css"):
        try:
            st = os.stat(os.path.join(mc.APP_BASE_DIR, p))
            fp.append((p, st.st_mtime_ns, st.st_size))
        except OSError:
            fp.append((p, 0, 0))
    if _page["fp"] == fp:
        return _page["html"]
    try:
        with open(compiled() or os.path.join(mc.APP_BASE_DIR, "index.html"), encoding="utf-8-sig") as f:
            html = f.read()
    except OSError:
        return ""
    known = {}

    def link(m):
        v = _read(_path_of(m[2]), m[2] in SCRIPTS).get("v")
        if v:
            known[m[2]] = v
        return f"{m[1]}{m[2]}?v={v}{m[3]}" if v else m[0]
    html = _LINK.sub(link, html)
    for name in (os.listdir(os.path.join(mc.STATIC_DIR, "vendor", "fonts")) if os.path.isdir(os.path.join(mc.STATIC_DIR, "vendor", "fonts")) else []):
        known["/static/vendor/fonts/" + name] = _read(os.path.join(mc.STATIC_DIR, "vendor", "fonts", name)).get("v", "")      # adresy s otiskem má hb-fonts.css
    _known.clear()
    _known.update(known)
    _page.update(fp=fp, html=html)
    return html


def is_current(url: str, v) -> bool:
    """Je v adrese otisk, který soubor opravdu má? (jen z paměti – volá se ve smyčce serveru)"""
    return bool(v) and _known.get(url) == v


def script(url: str, gz: bool):
    """(obsah, jestli je zkomprimovaný) skriptu webu, None = není."""
    x = _read(_path_of(url), True)
    return (x["gz"], True) if x and gz else (x["raw"], False) if x else None
