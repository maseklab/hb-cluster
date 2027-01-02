# ==============================================================================
# HB CLUSTER WORKER - SHARED CORE ENGINE (worker_core.py)
# ==============================================================================

import os
import re
import ast
import array
import time
import errno
import zlib
import json
import copy
import math
import itertools
import operator
import datetime
import base64
import bisect
import socket
import struct
import shutil
import signal
import ctypes
from ctypes import wintypes
import functools
import glob
import hashlib
import importlib
import ipaddress
import threading
import subprocess
import sys
import statistics
import tempfile
import urllib.parse
try:
    import requests
except Exception:
    requests = None
from collections import deque, namedtuple

tool_procs = None
if os.name != "nt":
    try:
        import tool_procs            # ukončování nástrojů zabalených přes staticx (2.18.0-dev.4) – jen Linux
    except ImportError:
        tool_procs = None

def _load_app_version(fallback: str = "0.0.0") -> str:
    """Verze se čte jen ze souboru VERSION (Windows app/VERSION, Linux obraz). Bez něj 0.0.0 – Manager pak
    nabídne aktualizaci, která VERSION obnoví."""
    this_dir = os.path.dirname(os.path.abspath(__file__))
    candidates = [
        os.path.join(this_dir, "VERSION"),
        os.path.join(os.path.dirname(this_dir), "VERSION"),
        os.path.join(os.getcwd(), "VERSION"),
        os.path.join(this_dir, "app", "VERSION"),
    ]
    for c in candidates:
        if os.path.isfile(c):
            try:
                with open(c, "r", encoding="utf-8") as f:
                    v = f.read().strip()
                    if v:
                        return v
            except Exception:
                pass
    return fallback


CURRENT_VERSION = _load_app_version()
VERSION = CURRENT_VERSION
UDP_DISCOVERY_PORT = 8383

VALID_POWER_MODES = ("AUTO", "FULL", "ECO", "NIGHT", "HYBRID_ECO", "CUSTOM")

# Režim NIGHT: od–do v minutách od půlnoci, místní čas workeru. Hodiny nastavuje Manager (klíč night_hours, 2.19.0-dev.4).
_night = [22 * 60, 6 * 60]


def set_night_hours(v) -> bool:
    """„22:00-06:00“ z Manageru. True = změnily se; nesmysl nebo starší Manager bez klíče nic nemění."""
    m = re.fullmatch(r"(\d{1,2}):(\d{2})-(\d{1,2}):(\d{2})", str(v or ""))
    if not m:
        return False
    a, b, c, d = (int(x) for x in m.groups())
    new = [a * 60 + b, c * 60 + d]
    if new == _night or new[0] == new[1] or max(a, c) > 23 or max(b, d) > 59:
        return False
    _night[:] = new
    return True


def night_hours_text() -> tuple:
    """(od, do) pro texty: ("22:00", "6:00")."""
    return tuple(f"{x // 60}:{x % 60:02d}" for x in _night)


def is_night(now=None) -> bool:
    t = now or datetime.datetime.now()
    a, b, x = *_night, t.hour * 60 + t.minute
    return a <= x < b if a < b else (x >= a or x < b)


_INVISIBLE_WS_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\ufeff\u00a0]+")


def sanitize_path(val) -> str:
    """Odstraní neviditelné znaky, okrajové mezery a okolní uvozovky z cesty nebo složky."""
    s = _INVISIBLE_WS_RE.sub("", str(val or "")).replace("\r", "").replace("\n", "").strip()
    while len(s) >= 2 and s[0] == s[-1] and s[0] in ('"', "'"):
        s = s[1:-1].strip()
    return s


_WIN_SHARE_HOST_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


def normalize_win_share_path(val) -> str:
    """Windows cesta k NASu do tvaru, se kterým se SMB opravdu připojí.
    `NAS\\Video` / `192.168.1.10\\Video` / `//NAS/Video` / `smb://NAS/Video` / `\\NAS\\Video` -> `\\\\NAS\\Video`;
    písmeno disku (`Z:\\Video`, `C:\\Temp`) a už správná UNC cesta zůstanou. Bez úvodních `\\\\` se SMB nepřipojí vůbec."""
    s = sanitize_path(val)
    if not s:
        return ""
    s = re.sub(r"^(?:smb|file):", "", s, flags=re.IGNORECASE).replace("/", "\\")
    if re.match(r"^[A-Za-z]:(\\|$)", s):
        return s
    if s.startswith("\\\\"):
        return "\\\\" + s.lstrip("\\")
    rest = s.lstrip("\\")
    parts = [x for x in rest.split("\\") if x]
    if len(parts) >= 2 and _WIN_SHARE_HOST_RE.match(parts[0]):
        return "\\\\" + rest
    return s


def sanitize_manager_url(val) -> str:
    """Očistí URL Managera, odebere koncové lomítko a doplní http:// pokud chybí schéma."""
    s = sanitize_path(val)
    if not s or s.lower() in ("auto", "http://auto", "https://auto", "none", "null"):
        return ""
    if not re.match(r"^https?://", s, re.IGNORECASE):
        s = "http://" + s.lstrip("/")
    return s.rstrip("/")


def sanitize_display_name(val, default: str = "") -> str:
    s = _INVISIBLE_WS_RE.sub("", str(val or "")).replace("\r", "").replace("\n", "").strip()
    return s if s else default


_WORKER_NAME_EXTRA = {"ß": "ss", "ø": "o", "Ø": "O", "ł": "l", "Ł": "L", "đ": "d", "Đ": "D", "æ": "ae", "Æ": "AE",
                      "œ": "oe", "Œ": "OE", "þ": "th", "Þ": "Th"}


def normalize_worker_name(val) -> str:
    """Název workeru jen z A–Z, a–z, 0–9 a - _ . (max 48): diakritika -> bez ní (é->e, ř->r), mezery -> '-',
    ostatní znaky pryč. Stejné pravidlo jako normalizeWorkerName() v app.js. Prázdný výsledek = neplatný název."""
    import unicodedata
    s = unicodedata.normalize("NFKD", sanitize_display_name(val, ""))
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    s = "".join(_WORKER_NAME_EXTRA.get(ch, ch) for ch in s)
    s = re.sub(r"\s+", "-", s)
    s = re.sub(r"[^A-Za-z0-9._-]", "", s)
    return s[:48]


def slugify_worker_name(val, default: str = "worker") -> str:
    s = sanitize_display_name(val, default)
    slug = re.sub(r"[^a-zA-Z0-9_-]+", "-", s).strip("-")
    return slug or default


def clamp_num(val, min_v, max_v, default=0, as_int: bool = False):
    try:
        if val is None or isinstance(val, bool) or (isinstance(val, str) and not val.strip()):
            num = float(default)
        else:
            num = float(val)
        if not math.isfinite(num):
            num = float(default)
    except (TypeError, ValueError):
        num = float(default)
    num = max(float(min_v), min(float(max_v), num))
    return int(round(num)) if as_int else num


def safe_json_loads(raw, default=None):
    if raw is None:
        return default
    try:
        txt = raw.decode("utf-8-sig", errors="replace") if isinstance(raw, (bytes, bytearray)) else str(raw)
        txt = txt.lstrip("\ufeff").strip()
        if not txt:
            return default
        return json.loads(txt)
    except (ValueError, TypeError, OverflowError):
        return default


def format_sys_ram_value(ram_used_gb: float, ram_total_gb: float, ram_format: str = "gb_ratio") -> str:
    """Naformátuje systémovou RAM podle nastavení z Managera (gb_ratio, gb_pct, pct_gb, pct_only)."""
    ru = clamp_num(ram_used_gb, 0.0, 1e6, 0.0)
    rt = clamp_num(ram_total_gb, 0.0, 1e6, 0.0)
    pct = int(round((ru / rt) * 100.0)) if rt > 0 else 0
    fmt = ram_format if ram_format in ("gb_ratio", "gb_pct", "pct_gb", "pct_only") else "gb_ratio"
    ratio_s = f"{ru:.1f}/{rt:.1f} GB"
    if fmt == "gb_pct":
        return f"{ratio_s} ({pct}%)"
    if fmt == "pct_gb":
        return f"{pct}% ({ratio_s})"
    if fmt == "pct_only":
        return f"{pct}%"
    return ratio_s


def format_telemetry_labels(cpu_tot: float, cpu_hb: float, ram_used_gb: float, ram_total_gb: float, ram_hb_gb: float,
                            telemetry_source: str = "both", ram_format: str = "gb_ratio"):
    """Vrátí dvojici textů `(cpu_text, ram_text)` synchronizovanou s Managerem."""
    src = telemetry_source if telemetry_source in ("system", "hb", "both") else "both"
    sys_ram = format_sys_ram_value(ram_used_gb, ram_total_gb, ram_format)
    hb_ram = f"{clamp_num(ram_hb_gb, 0.0, 1e6, 0.0):.2f} GB"
    ct = clamp_num(cpu_tot, 0.0, 100.0, 0.0)
    ch = clamp_num(cpu_hb, 0.0, 100.0, 0.0)
    if src == "hb":
        return f"HB: {ch:.1f}%", f"HB: {hb_ram}"
    if src == "system":
        return f"Sys: {ct:.1f}%", f"Sys: {sys_ram}"
    return f"HB: {ch:.1f}% | Sys: {ct:.1f}%", f"HB: {hb_ram} | {sys_ram}"
CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0
BELOW_NORMAL_PRIORITY_CLASS = 0x00004000 if os.name == "nt" else 0
IDLE_PRIORITY_CLASS = 0x00000040 if os.name == "nt" else 0
HELD_META_FILENAME = "held_job_meta.json"
PREMUX_MPLS_META_FILENAME = "premux_mpls_streams.json"

WORKER_LANG = "cs"
WORKER_AVAILABLE_LANGS = [
    {"code": "cs", "label": "Čeština (CZ)"},
    {"code": "en", "label": "English (EN)"}
]
WORKER_LOCALES = {"en": {}, "cs": {}}


def resolve_locales_js_path() -> str:
    global LOCALES_JS_PATH
    this_d = os.path.dirname(os.path.abspath(__file__))
    cands = [
        os.path.join(this_d, "locales.js"),
        os.path.join(this_d, "app", "locales.js"),
        os.path.join(os.path.dirname(this_d), "locales.js"),
        os.path.join(os.getcwd(), "locales.js"),
        os.path.join(os.getcwd(), "app", "locales.js"),
    ]
    for p in cands:
        if p and os.path.isfile(p):
            LOCALES_JS_PATH = p
            return p
    return os.path.join(this_d, "locales.js")


LOCALES_JS_PATH = resolve_locales_js_path()
_worker_locales_mtime = 0.0
_worker_locales_checked_at = 0.0
_worker_locales_lock = threading.RLock()
local_md5_cache = {}
_pending_audio_titles = {}
_pending_audio_titles_lock = threading.Lock()
_pending_sub_forced = {}           # vynucené titulky výstupu HandBrake (mark_forced_subtitles), stejný zámek jako názvy zvuku
_pending_audio_flags = {}          # příznaky zvukových stop ze zdroje podle pořadí ve výstupu (sync_mkv_audio_titles), stejný zámek
_x265_ver_cache = {}


def clear_pending_audio_titles(working_dest: str):
    if not working_dest:
        return
    with _pending_audio_titles_lock:
        _pending_audio_titles.pop(os.path.abspath(working_dest), None)
        _pending_sub_forced.pop(os.path.abspath(working_dest), None)
        _pending_audio_flags.pop(os.path.abspath(working_dest), None)
    _mkv_edit_stuck.discard(os.path.abspath(working_dest))


def rekey_pending_audio_titles(old_dest: str, new_dest: str):
    if not old_dest or not new_dest:
        return
    with _pending_audio_titles_lock:
        val = _pending_audio_titles.pop(os.path.abspath(old_dest), None)
        if val is not None:
            _pending_audio_titles[os.path.abspath(new_dest)] = val
        fl = _pending_audio_flags.pop(os.path.abspath(old_dest), None)
        if fl is not None:
            _pending_audio_flags[os.path.abspath(new_dest)] = fl


# x265 ve vydaných HandBrake (ověřeno převodem: „x265 [info]: HEVC encoder version …“). V binárce je verze x265 jen jako
# samostatný řetězec, ve zkomprimovaném HandBrakeCLI pro Linux (staticx) vůbec – podle textu ji nejde najít (do
# 2.17.0-dev.2 ukazoval worker vždy „4.1“, HandBrake 1.12.0 má x265 4.4).
X265_BY_HB = {"1.12": "4.4", "1.11": "4.1", "1.10": "4.1", "1.9": "4.1", "1.8": "4.0"}


def x265_for_hb(hb_ver: str) -> str:
    """Verze x265 podle verze HandBrake („1.12.0“ → „4.4“); novější HandBrake, který tabulka nezná → „?“, neznámá → ""."""
    m = re.match(r"^(\d+)\.(\d+)", str(hb_ver or ""))
    if not m:
        return ""
    mm = f"{int(m.group(1))}.{int(m.group(2))}"
    if mm in X265_BY_HB:
        return X265_BY_HB[mm]
    return "?" if (int(m.group(1)), int(m.group(2))) > (1, 12) else ""


def extract_x265_version(hb_bin: str) -> str:
    """Verze vestavěného x265 v HandBrakeCLI (s keší podle velikosti a času změny): z textu binárky, jinak podle verze
    HandBrake (2.17.0-dev.3)."""
    if not hb_bin or not os.path.isfile(hb_bin):
        return ""
    try:
        st = os.stat(hb_bin)
        ck = (os.path.abspath(hb_bin), st.st_mtime_ns, st.st_size)
        if ck in _x265_ver_cache:
            return _x265_ver_cache[ck]
        with open(hb_bin, "rb") as f:
            raw = f.read()
        m = re.search(rb"HEVC encoder version (\d+\.\d+(?:\+\d+)?)", raw)
        ver = m.group(1).decode("ascii", errors="ignore").split("+")[0] if m else ""
        del raw
        if not ver:
            ver = x265_for_hb(hb_cli_version(hb_bin))
        if len(_x265_ver_cache) > 16:
            _x265_ver_cache.clear()
        _x265_ver_cache[ck] = ver
        return ver
    except Exception:
        return ""

# ------------------------------------------------------------------------------
# SDÍLENÁ HTTP SESSION (Worker <-> Manager)
# ------------------------------------------------------------------------------
# Jedna requests.Session s omezeným poolem a VÝCHOZÍM timeoutem pro všechna volání
# Manageru: žádné zamrznutí vlákna při výpadku sítě a žádné vyčerpání socketů.
# Hlavička "Connection: close" zůstává (Manager ji vynucuje) – po restartu Managera
# tak nikdy nezůstanou viset mrtvá keep-alive spojení.
DEFAULT_HTTP_TIMEOUT = (6, 30)
_http_session = None
_http_session_lock = threading.Lock()
_auth_hdr_lock = threading.Lock()


def get_http_session() -> requests.Session:
    global _http_session
    if _http_session is None:
        with _http_session_lock:
            if _http_session is None:
                s = requests.Session()
                adapter = requests.adapters.HTTPAdapter(pool_connections=4, pool_maxsize=16, max_retries=0)
                s.mount("http://", adapter)
                s.mount("https://", adapter)
                s.headers.update({"User-Agent": f"HB-Cluster-Worker/{CURRENT_VERSION}"})
                _http_session = s
    return _http_session


# ------------------------------------------------------------------------------
# IDENTITA WORKERU (Zabezpečení, krok 2): vlastní náhodný klíč workeru.
# Worker si ho vytvoří sám při prvním startu a uloží do své složky (Linux /data, Windows app/).
# Posílá ho s každým požadavkem na Manager (hlavička X-HB-Worker-Key); Manager si drží jen jeho otisk.
# Nic se ručně nekopíruje. Když Manager schvalování nepoužívá, hlavičku prostě ignoruje.
# ------------------------------------------------------------------------------
WORKER_IDENTITY_FILE = "worker_identity.json"
approval_state = ""          # "" | worker_pending | worker_rejected | worker_ignored | worker_no_key
approval_log_fn = None       # worker nastaví svou funkci pro log (jednou při změně stavu)


def _note_approval_state(resp):
    """Manager se zapnutým schvalováním vrací 403 {"detail": "worker_pending"} apod. Zapsat do logu jen při změně."""
    global approval_state
    try:
        new_st = ""
        if resp is not None and resp.status_code == 403:
            det = str((resp.json() or {}).get("detail") or "")
            if det.startswith("worker_"):
                new_st = det
            else:
                return
        elif resp is None or resp.status_code != 200:
            return
        elif not any(p in str(getattr(resp, "url", "") or "") for p in ("/api/workers/ping", "/api/jobs/next")):
            return      # 200 z volné cesty (aktualizace, texty) o schválení nic neříká
        if new_st == approval_state:
            return
        prev, approval_state = approval_state, new_st
        fn = approval_log_fn
        if fn:
            if new_st:
                fn(T("w_approval_" + new_st[len("worker_"):]))
            elif prev:
                fn(T("w_approval_ok"))
    except Exception:
        pass
_worker_identity = {"key": "", "name": "", "join": ""}

# ------------------------------------------------------------------------------
# NAVÁZÁNÍ NA MANAGER: Manager posílá v každé odpovědi své náhodné ID (hlavička X-HB-Manager-Id).
# Worker si ho při prvním spojení uloží (manager_binding.json vedle worker_identity.json) a od Manageru
# s jiným ID nic nepřijme – ochrana proti falešnému Manageru (např. podvržená odpověď na „Najít“)
# i proti omylem zadané adrese jiného Manageru. Znovu navázat: Windows – Možnosti → „Navázat na tento
# Manager“; Linux – smazat /data/manager_binding.json nebo spustit s HB_MANAGER_REBIND=1.
# ------------------------------------------------------------------------------
MANAGER_BINDING_FILE = "manager_binding.json"
_MGR_ID_RE = re.compile(r"^[A-Za-z0-9_-]{16,64}$")
_mgr_bind = {"path": "", "id": "", "foreign": "", "seen": ""}
_mgr_bind_lock = threading.Lock()
manager_bind_log_fn = None    # worker nastaví svou funkci pro log (zapisuje se jen při změně stavu)


class ManagerMismatchError(RuntimeError):
    """Odpověď nepřišla od Manageru, na který je worker navázaný → nic z ní nepřijmout."""


def worker_auth_headers() -> dict:
    with _auth_hdr_lock:
        h = {}
        if _mgr_bind.get("id"):
            h["X-HB-Bound-Manager"] = _mgr_bind["id"]          # Manager pozná worker navázaný na jiný Manager
        if _worker_identity.get("key"):
            h["X-HB-Worker-Key"] = _worker_identity["key"]
        if _worker_identity.get("name"):
            h["X-HB-Worker-Name"] = urllib.parse.quote(str(_worker_identity["name"]), safe="")
        if _worker_identity.get("join"):
            h["X-HB-Join-Token"] = _worker_identity["join"]   # předschválení z průvodce (platí 1 h)
        return h


def set_worker_identity(name: str = None, key: str = None, join: str = None):
    with _auth_hdr_lock:
        if join is not None:
            _worker_identity["join"] = str(join or "")[:100]
        if name is not None:
            _worker_identity["name"] = str(name or "")
        if key is not None:
            _worker_identity["key"] = str(key or "")


def _refresh_session_auth_headers():
    # Hlavičky se dnes skládají per-request v http_request() ze zamčeného snímku (bez souběžné mutace s.headers).
    return


def init_worker_identity(store_dir: str, name: str = "", join: str = "") -> str:
    """Načte (nebo poprvé vytvoří) klíč workeru. Při chybě zápisu klíč platí aspoň do restartu."""
    import secrets as _secrets
    path = os.path.join(store_dir or ".", WORKER_IDENTITY_FILE)
    key = ""
    try:
        if os.path.isfile(path):
            with open(path, "r", encoding="utf-8") as f:
                d = json.load(f)
            k = str((d or {}).get("key") or "")
            if len(k) >= 32:
                key = k
    except Exception:
        key = ""
    if not key:
        key = _secrets.token_urlsafe(32)
        try:
            os.makedirs(store_dir or ".", exist_ok=True)
            tmp = path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"key": key, "created": int(time.time())}, f)
            try:
                os.chmod(tmp, 0o600)
            except Exception:
                pass
            os.replace(tmp, path)
        except Exception:
            pass
    set_worker_identity(name=name, key=key, join=join)
    return key


def init_manager_binding(store_dir: str, rebind: bool = False) -> str:
    """Načte uložené ID Manageru. rebind=True (HB_MANAGER_REBIND=1) vazbu zapomene – další odpověď se zapamatuje."""
    path = os.path.join(store_dir or ".", MANAGER_BINDING_FILE)
    with _mgr_bind_lock:
        _mgr_bind.update({"path": path, "id": "", "foreign": ""})
        if rebind:
            try:
                os.remove(path)
            except Exception:
                pass
        else:
            try:
                with open(path, "r", encoding="utf-8") as f:
                    mid = str((json.load(f) or {}).get("manager_id") or "")
                if _MGR_ID_RE.match(mid):
                    _mgr_bind["id"] = mid
            except Exception:
                pass
    _refresh_session_auth_headers()
    return _mgr_bind["id"]


def bound_manager_id() -> str:
    return _mgr_bind.get("id") or ""


def foreign_manager_id() -> str:
    """ID Manageru, který odpovídá, ale není ten navázaný ("" = vše v pořádku)."""
    return _mgr_bind.get("foreign") or ""


def last_seen_manager_id() -> str:
    return _mgr_bind.get("seen") or ""


def _bind_log(msg: str):
    fn = manager_bind_log_fn
    if fn:
        try:
            fn(msg)
        except Exception:
            pass


def rebind_to_manager(manager_id: str = "") -> bool:
    """„Navázat na tento Manager“: uloží zadané ID (nebo vazbu zapomene, když je prázdné – pak se
    zapamatuje ID z příští odpovědi). Volá jen uživatel ve workeru, nikdy Manager."""
    mid = str(manager_id or "").strip()
    if mid and not _MGR_ID_RE.match(mid):
        return False
    with _mgr_bind_lock:
        path = _mgr_bind.get("path") or ""
        try:
            if mid:
                tmp = path + ".tmp"
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump({"manager_id": mid, "bound_at": int(time.time())}, f)
                os.replace(tmp, path)
            elif path:
                try:
                    os.remove(path)
                except FileNotFoundError:
                    pass
        except Exception:
            return False
        _mgr_bind["id"] = mid
        _mgr_bind["foreign"] = ""
    _refresh_session_auth_headers()
    _bind_log(T('w_mgr_bind_rebound', mid) if mid else T('w_mgr_bind_forgot'))
    return True


def _is_gateway_html_response(resp) -> bool:
    """True = odpověď bez X-HB-Manager-Id je HTML stránka přihlašovací brány (Cloudflare Access/Zero Trust, captive portál, proxy)."""
    try:
        ctype = str(resp.headers.get("Content-Type") or "").lower()
        final_url = str(getattr(resp, "url", "") or "").lower()
    except Exception:
        return False
    if "text/html" in ctype or "application/xhtml" in ctype:
        return True
    if "cloudflareaccess.com" in final_url or "/cdn-cgi/access/" in final_url:
        return True
    return False


# --- Windows: one installation per PC -----------------------------------------------------------------------------
# Autostart (Run key, scheduled task) and shortcuts have fixed names, so a second copy of the worker in another folder
# takes them over. Uninstalling the OLD copy must then leave them alone: it removes only what points into its own
# folder, or what points to a worker that no longer exists. Pure path logic (ntpath) – testable on Linux too.
WIN_WORKER_TARGETS = ("hbworker.exe", "worker.pyw", "start_worker.bat")
_WIN_CMD_PATH_RE = re.compile(r'"([^"]+)"|(\S+)')


def win_install_root(app_dir: str) -> str:
    """Folder of the installation (with HBWorker.exe) from the folder of worker.pyw (…\\app)."""
    import ntpath
    d = ntpath.normpath(str(app_dir or "")).rstrip("\\")
    return ntpath.dirname(d) if ntpath.basename(d).lower() == "app" else d


def win_cmd_worker_target(cmd: str) -> str:
    """Path of HBWorker.exe / worker.pyw / Start_Worker.bat in an autostart command or shortcut target ('' = none)."""
    import ntpath
    for m in _WIN_CMD_PATH_RE.finditer(str(cmd or "")):
        p = (m.group(1) or m.group(2) or "").strip()
        if p and ntpath.basename(p).lower() in WIN_WORKER_TARGETS:
            return p
    return ""


def win_path_inside(path: str, root: str) -> bool:
    import ntpath
    if not path or not root:
        return False
    p = ntpath.normcase(ntpath.normpath(str(path)))
    r = ntpath.normcase(ntpath.normpath(str(root))).rstrip("\\")
    return p == r or p.startswith(r + "\\")


def win_same_dir(a: str, b: str) -> bool:
    import ntpath
    if not a or not b:
        return False
    return ntpath.normcase(ntpath.normpath(str(a))).rstrip("\\") == ntpath.normcase(ntpath.normpath(str(b))).rstrip("\\")


def win_path_inside_garbled(path: str, root: str) -> bool:
    """win_path_inside for a path read through the console code page: '?' / U+FFFD stand for a character
    the code page could not show (e.g. "Ma?ek" for "Mašek") and match any single character of `root`."""
    import ntpath
    if not path or not root:
        return False
    p = ntpath.normcase(ntpath.normpath(str(path)))
    r = ntpath.normcase(ntpath.normpath(str(root))).rstrip("\\")
    if len(p) < len(r) or (len(p) > len(r) and p[len(r)] != "\\"):
        return False
    return all(pc == rc or pc in "?\ufffd" for pc, rc in zip(p[:len(r)], r))


def win_ref_is_ours_or_stale(cmd: str, root: str, exists_fn=os.path.exists) -> bool:
    """May the uninstaller of the worker in `root` remove this autostart entry / shortcut?
    Yes when it points into `root`, or to a worker that no longer exists, or when no worker path can be read from it
    (behaviour before 2.12.0). No when it points to another, still existing installation."""
    t = win_cmd_worker_target(cmd)
    if not t:
        return True
    if win_path_inside(t, root):
        return True
    if "?" in t or "\ufffd" in t:
        # garbled path (read through the console code page): ours only when it matches this folder – a path that
        # cannot be checked must not make another installation's autostart look deleted
        return win_path_inside_garbled(t, root)
    try:
        return not exists_fn(t)
    except Exception:
        return False


def decode_console_output(raw: bytes) -> str:
    """Text printed by a Windows console tool (schtasks, …) into a pipe: UTF-16, UTF-8, or the console / OEM /
    ANSI code page – non-ASCII folder names (e.g. a user name with diacritics) must not come out garbled."""
    if not raw:
        return ""
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff") or raw.count(b"\x00") > len(raw) // 4:
        try:
            return raw.decode("utf-16" if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-16-le")
        except Exception:
            pass
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        pass
    cps = []
    if os.name == "nt":
        try:
            k32 = ctypes.windll.kernel32
            cps = [int(k32.GetConsoleOutputCP() or 0), int(k32.GetOEMCP() or 0), int(k32.GetACP() or 0)]
        except Exception:
            cps = []
    for cp in [c for c in cps if c and c != 65001]:
        try:
            return raw.decode(f"cp{cp}")
        except Exception:
            continue
    return raw.decode("utf-8", errors="replace")


def win_root_from_worker_target(target: str) -> str:
    """Installation folder from the path of HBWorker.exe / worker.pyw / Start_Worker.bat."""
    import ntpath
    return win_install_root(ntpath.dirname(ntpath.normpath(str(target or ""))))


def is_own_manager_refusal(resp, codes=(404, 409, 410)) -> bool:
    """True = odpověď s kódem z `codes` opravdu poslal náš (navázaný) Manager – ne proxy, Cloudflare ani výpadek.
    Jen podle takové odpovědi smí worker něco definitivně vzdát (např. přestat hlásit dokončení úlohy)."""
    try:
        if int(getattr(resp, "status_code", 0) or 0) not in codes:
            return False
        mid = str(resp.headers.get("X-HB-Manager-Id") or "").strip()
    except Exception:
        return False
    if not mid or not _MGR_ID_RE.match(mid):
        return False
    bound = bound_manager_id()
    return (not bound) or mid == bound


def check_manager_identity(resp) -> bool:
    """True = odpověď je od navázaného Manageru (nebo se worker právě navázal). Bez vazby a od staršího
    Manageru bez ID se nic nevynucuje. Chybová odpověď bez ID (např. 502 z proxy nebo HTML přihlašovací
    stránka Cloudflare Access bez VPN/WARP) projde jako nedostupný Manager, ne jako jiný Manager."""
    if resp is None:
        return True
    try:
        mid = str(resp.headers.get("X-HB-Manager-Id") or "").strip()
        code = int(getattr(resp, "status_code", 0) or 0)
    except Exception:
        return True
    if mid and not _MGR_ID_RE.match(mid):
        mid = ""
    if not mid and _is_gateway_html_response(resp):
        return True
    new_bind = False
    msg = ""
    with _mgr_bind_lock:
        if mid:
            _mgr_bind["seen"] = mid
        bound = _mgr_bind["id"]
        if not bound:
            if not mid:
                return True
            _mgr_bind["id"] = mid
            new_bind = True
            path = _mgr_bind.get("path") or ""
            if path:
                try:
                    tmp = path + ".tmp"
                    with open(tmp, "w", encoding="utf-8") as f:
                        json.dump({"manager_id": mid, "bound_at": int(time.time())}, f)
                    os.replace(tmp, path)
                except Exception:
                    pass
        elif mid == bound:
            if _mgr_bind["foreign"]:
                _mgr_bind["foreign"] = ""
                msg = T('w_mgr_bind_ok_again', bound)
        elif mid or 200 <= code < 300:
            f_id = mid or "-"
            if _mgr_bind["foreign"] != f_id:
                _mgr_bind["foreign"] = f_id
                msg = T('w_mgr_bind_mismatch', f_id, bound) if mid else T('w_mgr_bind_mismatch_noid', bound)
        else:
            return True                       # chybová odpověď bez ID (proxy, výpadek) – volající ji vyhodnotí jako chybu
    if new_bind:
        _refresh_session_auth_headers()
        _bind_log(T('w_mgr_bind_new', mid))
        return True
    if msg:
        _bind_log(msg)
    return not (bound and mid != bound)


# ------------------------------------------------------------------------------
# AKTUALIZACE MANAGERU (2.16.0-dev.26): Manager ji workerům ohlásí v odpovědích, ještě když novou verzi stahuje (hlavička
# X-HB-Manager-Update). Když se pak na chvíli odmlčí, worker ví proč – žádný vykřičník ani „Manager neodpovídá“ – a po
# návratu podle verze v odpovědi (X-HB-Manager-Version) napíše, jestli se aktualizace povedla.
# ------------------------------------------------------------------------------
MGR_UPDATE_GRACE_S = 300.0     # od posledního ohlášení; výměna trvá desítky sekund, s vrácením staré verze asi 2 minuty


class ManagerUpdate:
    def __init__(self):
        self.lock = threading.Lock()
        self.log_fn = None             # worker nastaví svou funkci pro log
        self.reset()

    def reset(self):
        self.to = self.old = ""        # ohlášená verze a verze, ze které se aktualizuje
        self.ts = 0.0                  # kdy ji Manager ohlásil naposled
        self.lost = False              # Manager se od ohlášení odmlčel

    def active(self) -> bool:
        """Manager se aktualizuje a má ještě čas naběhnout."""
        return bool(self.to) and time.time() - self.ts < MGR_UPDATE_GRACE_S

    def note(self, resp):
        """Volá http_request u každé odpovědi Manageru."""
        ver = str(resp.headers.get("X-HB-Manager-Version") or "").strip()[:40]
        to = str(resp.headers.get("X-HB-Manager-Update") or "").strip()[:40]
        if not ver:
            return                                   # starší Manager, nebo odpověď od proxy
        with self.lock:
            if to:
                self.to, self.old, self.ts = to, ver, time.time()
                return
            if not self.to:
                return
            msg = ""                                 # nic nevypadlo (stažení se nepovedlo), nebo nové sestavení téže verze
            if ver != self.old:
                msg = T("w_mgr_upd_done", ver)
            elif self.lost and self.to != self.old:
                msg = T("w_mgr_upd_failed", self.to, ver)
            self.reset()
        if msg and self.log_fn:
            self.log_fn(msg)

    def lost_text(self, url: str, first: bool) -> str:
        """Řádek do logu, když se Manager neozval: poprvé (first), nebo když už na aktualizaci trvá moc dlouho. '' = nic."""
        with self.lock:
            upd = self.active()
            if first:
                self.lost = upd
                return T("w_mgr_upd_lost", self.to) if upd else T("w_hb_cluster_manager_temporarily", url)
            if self.lost and not upd:
                self.lost = False
                return T("w_hb_cluster_manager_temporarily", url)
        return ""


MGR_UPDATE = ManagerUpdate()


# ------------------------------------------------------------------------------
# ADRESA MANAGERU ZA REVERSE PROXY (2.16.0-dev.20): http:// proxy často jen přesměruje na https://. Knihovna requests při
# přesměrování udělá z POST dotaz GET – worker se pak uměl dál ptát (vypadal připojený), ale nic neodeslal: průběh, log ani
# hotovou úlohu (hlášení autora 15. 12. 2026). Přesměrování proto nesleduje knihovna, ale worker: ověří, že na nové adrese
# je tentýž Manager, a od té chvíle mluví rovnou s ní.
# ------------------------------------------------------------------------------
REDIRECT_CODES = (301, 302, 303, 307, 308)
_mgr_moved = {}               # adresa (schéma://jméno:port) → adresa, na kterou z ní proxy přesměrovává
_mgr_moved_told = set()
_mgr_moved_lock = threading.Lock()
manager_moved_fn = None       # worker nastaví svou funkci (původní, nová adresa): log a uložení do nastavení


def url_base(url: str) -> str:
    """schéma://jméno:port malými písmeny, '' u neúplné adresy."""
    try:
        p = urllib.parse.urlsplit(str(url or ""))
        return f"{p.scheme}://{p.netloc}".lower() if p.scheme and p.netloc else ""
    except ValueError:
        return ""


def manager_url_now(url: str) -> str:
    """Tatáž adresa na Manageru po přesměrování, o kterém už worker ví."""
    url = str(url or "")
    for _ in range(4):
        b = url_base(url)
        new = _mgr_moved.get(b)
        if not new:
            break
        url = new + url[len(b):]
    return url


def note_manager_url_change(old: str, new: str):
    """Worker přešel na jinou adresu Manageru (změna v okně, nalezený Manager): rozdělaný přenos, který má ještě tu
    původní, pokračuje na nové; na novou se od teď chodí přímo."""
    a, b = url_base(old), url_base(new)
    if b:
        with _mgr_moved_lock:
            _mgr_moved.pop(b, None)
            if a and a != b:
                _mgr_moved[a] = b


def _redirect_base(url: str, resp) -> str:
    """Kam proxy přesměrovala tentýž dotaz: nová adresa Manageru. '' = jiná cesta (přihlašovací stránka apod.),
    táž adresa, nebo z https zpátky na nešifrované http."""
    try:
        loc = urllib.parse.urljoin(url, str(resp.headers.get("Location") or ""))
        a, b = urllib.parse.urlsplit(url), urllib.parse.urlsplit(loc)
    except ValueError:
        return ""
    if b.scheme not in ("http", "https") or not b.netloc or b.path.rstrip("/") != a.path.rstrip("/") or (a.scheme == "https" and b.scheme == "http"):
        return ""
    new = url_base(loc)
    return "" if new == url_base(url) else new


def probe_manager_url(url: str, timeout: float = 3.0) -> str:
    """Je na téhle adrese náš Manager (u nenavázaného workeru jakýkoli)? Vrátí adresu, na které opravdu odpovídá (i po
    přesměrování), jinak ''. Klíč workeru se neposílá – na neověřenou adresu nepatří."""
    cur = sanitize_manager_url(url)
    for _ in range(4):
        if not cur:
            return ""
        q = f"{cur}/api/update/version"
        try:
            with get_http_session().get(q, headers={"Connection": "close"}, timeout=timeout, allow_redirects=False) as r:
                if r.status_code in REDIRECT_CODES:
                    cur = _redirect_base(q, r)
                    continue
                mid = str(r.headers.get("X-HB-Manager-Id") or "").strip()
                ok = r.status_code == 200 and bool(_MGR_ID_RE.match(mid)) and bound_manager_id() in ("", mid)
                return cur if ok else ""
        except Exception:
            return ""
    return ""


def manager_url_variants(url: str) -> list:
    """Kde jinde může být Manager téhož jména, když na zadané adrese neodpovídá: za reverse proxy (https nebo http bez
    portu), nebo naopak přímo na svém portu. U IP adresy jen ten port – https k ní proxy nemívá."""
    cur = sanitize_manager_url(url)
    try:
        host = urllib.parse.urlsplit(cur).hostname or ""
    except ValueError:
        return []
    if not host or ":" in host:
        return []
    direct = f"http://{host}:{UDP_DISCOVERY_PORT}"
    out = [direct] if re.match(r"^[0-9.]+$", host) else [f"https://{host}", direct, f"http://{host}"]
    return [u for u in out if u != url_base(cur)]


def find_manager_url(url: str, known=(), timeout: float = 3.0) -> str:
    """První adresa, na které náš Manager opravdu odpovídá – zadaná, její obdoba, nebo jiná, přes kterou už dřív
    odpovídal (notebook doma a v práci). '' = žádná."""
    tried = set()
    for u in [url] + manager_url_variants(url) + list(known or ()):
        u = sanitize_manager_url(u)
        if u and u not in tried:
            tried.add(u)
            real = probe_manager_url(u, timeout)
            if real:
                return real
    return ""


def other_manager_answers() -> bool:
    """Na zadané adrese odpovídá jiný HB Manager – o tom rozhoduje uživatel („Navázat na tento Manager“), worker před ním
    neuteče na adresu toho původního."""
    return foreign_manager_id() not in ("", "-")


def remember_manager_url(known, url: str, limit: int = 4) -> list:
    """Adresy, přes které už Manager odpověděl, nejnovější první – worker je zkusí, když ta současná přestane fungovat."""
    u = sanitize_manager_url(url)
    old = [x for x in (sanitize_manager_url(k) for k in (known if isinstance(known, (list, tuple)) else ())) if x and x != u]
    return ([u] if u else []) + old[:limit - 1]


def _learn_manager_redirect(url: str, resp) -> bool:
    """Proxy přesměrovala dotaz na Manager jinam: ověří novou adresu a zapamatuje si ji. False = není to náš Manager."""
    new = _redirect_base(url, resp)
    new = probe_manager_url(new) if new else ""
    old = url_base(url)
    if not new or new == old:
        return False
    with _mgr_moved_lock:
        _mgr_moved.pop(new, None)
        _mgr_moved[old] = new
        tell = (old, new) not in _mgr_moved_told
        _mgr_moved_told.add((old, new))
    if tell and manager_moved_fn:
        try:
            manager_moved_fn(old, new)
        except Exception:
            pass
    return True


def http_request(method: str, url: str, retries: int = 2, **kwargs):
    extra_hdrs = dict(kwargs.pop("headers", None) or {})
    if kwargs.get("timeout") is None:
        kwargs["timeout"] = DEFAULT_HTTP_TIMEOUT
    kwargs["allow_redirects"] = False
    last_exc = None
    hops = 0
    attempt = -1
    while attempt < max(1, int(retries)) - 1:
        attempt += 1
        hdrs = worker_auth_headers()
        hdrs.update(extra_hdrs)
        hdrs.setdefault("Connection", "close")
        real_url = manager_url_now(url)
        try:
            resp = get_http_session().request(method, real_url, headers=hdrs, **kwargs)
        except Exception as e:
            last_exc = e
            _mgr_moved.pop(url_base(url), None)      # příště zase původní adresa – proxy se mohla změnit
            if attempt < retries - 1:
                time.sleep(0.5)
            continue
        if resp.status_code in REDIRECT_CODES and resp.headers.get("Location"):
            resp.close()
            if hops < 3 and _learn_manager_redirect(real_url, resp):
                hops += 1
                attempt -= 1                         # týž dotaz (i POST s obsahem) znovu, rovnou na správnou adresu
                continue
            # přihlašovací brána (Cloudflare Access), jiný server… → brát jako nedostupný Manager
            raise requests.exceptions.ConnectionError("Redirected away from the HB Manager: " + str(resp.headers.get("Location")).split("?")[0][:120])
        if not check_manager_identity(resp):
            # cizí Manager: odpověď zahodit a neopakovat (volající to bere jako nedostupný Manager)
            raise ManagerMismatchError(T('w_mgr_bind_refused', foreign_manager_id() or "-"))
        if not str(resp.headers.get("X-HB-Manager-Id") or "").strip() and "/api/" in str(url or "") and _is_gateway_html_response(resp):
            # Cloudflare Access / Zero Trust login nebo captive portál místo API Manageru → brát jako nedostupný Manager
            raise requests.exceptions.ConnectionError("Gateway/login HTML response instead of HB Manager API")
        _note_approval_state(resp)
        MGR_UPDATE.note(resp)
        return resp
    raise last_exc

ISO_LANG_GROUPS = {
    "ces": {"ces", "cze", "cs", "czech", "čeština", "cestina"},
    "slk": {"slk", "slo", "sk", "slovak", "slovenština"},
    "eng": {"eng", "en", "english", "angličtina"},
    "deu": {"deu", "ger", "de", "german", "deutsch", "němčina"},
    "fra": {"fra", "fre", "fr", "french", "francouzština", "français", "francais"},
    "ita": {"ita", "it", "italian", "italiano", "italština"},
    "spa": {"spa", "es", "spanish", "español", "espanol", "španělština"},
    "rus": {"rus", "ru", "russian", "ruština"},
    "jpn": {"jpn", "ja", "japanese", "japonština"},
    "pol": {"pol", "pl", "polish", "polština"},
    "hun": {"hun", "hu", "hungarian", "maďarština"},
    "nld": {"nld", "dut", "nl", "dutch", "ned", "nizozemština", "holandština"},
    "nor": {"nor", "nob", "nno", "no", "norwegian"},
    "swe": {"swe", "sv", "swedish"},
    "dan": {"dan", "da", "danish"},
    "fin": {"fin", "fi", "finnish"},
    "por": {"por", "pt", "portuguese"},
    "zho": {"zho", "chi", "zh", "chinese"},
    "kor": {"ko", "kor", "korean"},
    "ron": {"ron", "rum", "ro", "romanian"},
    "ell": {"ell", "gre", "el", "greek"},
}
ISO_LANG_GROUPS["ron"] |= {"mo", "mol"}
ISO_LANG_GROUPS["zho"] |= {"cmn", "yue"}
# Ostatní jazyky ISO 639 (2.17.0-dev.17): dvoupísmenný kód / kód HandBrake / starší nebo knihovnický kód (ten píše MKV).
# Bez nich byla třeba arabština „neznámý jazyk“, dostala po Pre-Muxu jazyk podle pořadí na disku a film měl místo druhých
# českých titulků arabské – a kontrola po převodu neznámý jazyk přeskočila.
_ISO_LANG_OTHER = (
    "aa/aar ab/abk af/afr ak/aka am/amh ar/ara an/arg as/asm av/ava ae/ave ay/aym az/aze ba/bak bm/bam be/bel "
    "bn/ben bi/bis bo/bod/tib bs/bos br/bre bg/bul ca/cat ch/cha ce/che cu/chu cv/chv kw/cor co/cos cr/cre "
    "cy/cym/wel dv/div dz/dzo eo/epo et/est eu/eus/baq ee/ewe fo/fao fa/fas/per fj/fij fy/fry ff/ful gd/gla "
    "ga/gle gl/glg gv/glv gn/grn gu/guj ht/hat ha/hau sh/hbs he/heb hz/her hi/hin ho/hmo hr/hrv hy/hye/arm ig/ibo "
    "io/ido ii/iii iu/iku ie/ile ia/ina id/ind ik/ipk is/isl/ice jv/jav kl/kal kn/kan ks/kas ka/kat/geo kr/kau "
    "kk/kaz km/khm ki/kik rw/kin ky/kir kv/kom kg/kon kj/kua ku/kur lo/lao la/lat lv/lav li/lim ln/lin lt/lit "
    "lb/ltz lu/lub lg/lug mh/mah ml/mal mr/mar mk/mkd/mac mg/mlg mt/mlt mn/mon mi/mri/mao ms/msa/may my/mya/bur "
    "na/nau nv/nav nr/nbl nd/nde ng/ndo ne/nep ny/nya oc/oci oj/oji or/ori om/orm os/oss pa/pan pi/pli ps/pus "
    "qu/que rm/roh rn/run sg/sag sa/san si/sin sl/slv se/sme sm/smo sn/sna sd/snd so/som st/sot sq/sqi/alb sc/srd "
    "sr/srp ss/ssw su/sun sw/swa ty/tah ta/tam tt/tat te/tel tg/tgk tl/tgl th/tha ti/tir to/ton tn/tsn ts/tso "
    "tk/tuk tr/tur tw/twi ug/uig uk/ukr ur/urd uz/uzb ve/ven vi/vie vo/vol wa/wln wo/wol xh/xho yi/yid yo/yor "
    "za/zha zu/zul iw/heb in/ind ji/yid jw/jav fil/tgl scr/hrv scc/srp "
)
_LANG_BY_CODE = {c: x.split("/")[1] for x in _ISO_LANG_OTHER.split() for c in x.split("/")}


def set_worker_lang(lang_code: str) -> str:
    global WORKER_LANG
    cl = str(lang_code or "").lower().strip()
    if cl in ("cs", "cz"):
        WORKER_LANG = "cs"
    elif cl == "en":
        WORKER_LANG = "en"
    return WORKER_LANG


def get_worker_lang() -> str:
    return WORKER_LANG


def default_ui_lang() -> str:
    """Language of a worker whose config.json has none yet (e.g. the package from GitHub Releases):
    Czech or Slovak Windows → cs, anything else → en. The worker then follows the language of its Manager."""
    try:
        if os.name == "nt":
            lid = int(ctypes.windll.kernel32.GetUserDefaultUILanguage())
            return "cs" if (lid & 0x3FF) in (0x05, 0x1B) else "en"
    except Exception:
        pass
    try:
        import locale
        loc = str(locale.getlocale()[0] or os.environ.get("LANG") or "").lower()
        return "cs" if loc.startswith(("cs", "sk", "czech", "slovak")) else "en"
    except Exception:
        return "en"


def L(cs_txt: str, en_txt: str) -> str:
    return cs_txt if WORKER_LANG == "cs" else en_txt


def parse_locales_js_text(txt: str) -> dict:
    if not txt:
        return {}
    try:
        idx = txt.find("window.HB_LOCALES")
        if idx != -1:
            b_start = txt.find("{", idx)
            b_end = txt.rfind("}")
            if b_start != -1 and b_end != -1:
                raw_block = re.sub(r'(?m)^\s*//.*$', '', txt[b_start:b_end + 1])
                py_obj = re.sub(r'(?m)^(\s*)([a-zA-Z0-9_]+)\s*:', r'\1"\2":', raw_block)
                parsed = ast.literal_eval(py_obj)
                if isinstance(parsed, dict) and ("en" in parsed or "cs" in parsed):
                    return parsed
    except Exception:
        pass
    return {}


def load_local_locales_file(force: bool = False) -> dict:
    global _worker_locales_mtime, _worker_locales_checked_at, LOCALES_JS_PATH
    now_t = time.time()
    if not force and WORKER_LOCALES.get("en") and WORKER_LOCALES.get("cs") and (now_t - _worker_locales_checked_at) < 30.0:
        return WORKER_LOCALES
    with _worker_locales_lock:
        if not force and WORKER_LOCALES.get("en") and WORKER_LOCALES.get("cs") and (now_t - _worker_locales_checked_at) < 30.0:
            return WORKER_LOCALES
        _worker_locales_checked_at = now_t
        loc_path = LOCALES_JS_PATH if (LOCALES_JS_PATH and os.path.isfile(LOCALES_JS_PATH)) else resolve_locales_js_path()
        if not os.path.isfile(loc_path):
            return WORKER_LOCALES
        try:
            mt = os.path.getmtime(loc_path)
            if not force and mt == _worker_locales_mtime and WORKER_LOCALES.get("en") and WORKER_LOCALES.get("cs"):
                return WORKER_LOCALES
            with open(loc_path, "r", encoding="utf-8-sig") as f:
                txt = f.read()
            parsed = parse_locales_js_text(txt)
            if parsed:
                WORKER_LOCALES.update(parsed)
                _worker_locales_mtime = mt
            idx_l = txt.find("window.HB_AVAILABLE_LANGS")
            if idx_l != -1:
                l_start = txt.find("[", idx_l)
                l_end = txt.find("]", l_start)
                if l_start != -1 and l_end != -1:
                    py_arr = re.sub(r'([a-zA-Z0-9_]+)\s*:', r'"\1":', txt[l_start:l_end + 1])
                    arr = ast.literal_eval(py_arr)
                    if isinstance(arr, list) and arr:
                        WORKER_AVAILABLE_LANGS[:] = arr
        except Exception:
            pass
        return WORKER_LOCALES


load_local_locales_file()


def get_available_langs() -> list:
    """Vrátí dynamicky načtený seznam dostupných jazyků z locales.js."""
    load_local_locales_file()
    if WORKER_AVAILABLE_LANGS:
        return list(WORKER_AVAILABLE_LANGS)
    return [
        {"code": "cs", "label": "Čeština (CZ)"},
        {"code": "en", "label": "English (EN)"}
    ]


STORAGE_PROBE_PREFIX = ".hb_storage_test_"
STORAGE_PROBE_SWEEP_EVERY_S = 6 * 3600
STORAGE_PROBE_MAX_AGE_S = 3600
_storage_probe_last_sweep = {}


def storage_probe_name() -> str:
    """Name of the write test file in Outputs – the same on every check of this computer / container."""
    host = re.sub(r"[^A-Za-z0-9_-]+", "-", socket.gethostname() or "worker").strip("-")[:40] or "worker"
    return f"{STORAGE_PROBE_PREFIX}{host}.tmp"


def remove_file_with_retry(path: str, attempts: int = 3, delay_s: float = 0.3) -> bool:
    for i in range(max(1, attempts)):
        try:
            os.remove(path)
            return True
        except FileNotFoundError:
            return True
        except Exception:
            if i + 1 < attempts:
                time.sleep(delay_s * (i + 1))
    return False


# S11 (2.16.0-dev.16): zkušební soubor Manageru se v Outputs hledá až 12 s. Klient SMB ve Windows si pamatuje obsah
# síťové složky 10 s (DirectoryCacheLifetime) – když se složka těsně předtím vypisovala (úklid zkušebních souborů
# jednou za 6 h), soubor, který Manager vytvořil o chvilku později, worker „neviděl“ a kontrola čekala jen ~1 s →
# Windows worker každých 6 h na 5 min „Outputs = HTTP RELAY“. NFS na Linuxu si podobně drží obsah složky (acdirmin).
STORAGE_PROBE_WAIT_S = 12.0
STORAGE_PROBE_SHORT_WAIT_S = 2.0


def storage_probe_wait_s(prev_state) -> float:
    """S11 (2.16.0-dev.16): jak dlouho čekat na zkušební soubor Manageru v Outputs. Dlouho (12 s) jen při prvním ověření
    a když Outputs naposledy fungovalo – chyba je pak nejspíš paměť síťové složky (Windows 10 s). Worker bez sdíleného
    Outputs (HTTP RELAY) čeká krátce, jinak by každé ověření trvalo 12 s (Linux ho při relay opakuje po 20 s)."""
    st = prev_state if isinstance(prev_state, dict) else {}
    return STORAGE_PROBE_WAIT_S if (not st.get("verified") or st.get("outputs_ok")) else STORAGE_PROBE_SHORT_WAIT_S


def wait_probe_token(path: str, token: str, timeout_s: float = STORAGE_PROBE_WAIT_S, step_s: float = 0.5) -> bool:
    """Počká, až je zkušební soubor Manageru vidět a obsahuje token. Soubor se otevírá přímo (ne přes výpis složky)."""
    if not path or not token:
        return False
    deadline = time.time() + max(0.0, float(timeout_s))
    while True:
        try:
            with open(path, "r", encoding="utf-8") as f:
                if f.read().strip() == token:
                    return True
        except Exception:
            pass
        if time.time() >= deadline:
            return False
        time.sleep(step_s)


def sweep_old_storage_probes(out_d: str, now: float | None = None) -> int:
    """Removes forgotten write test files (also those of older versions: .hb_storage_test_<pid>_<time>.tmp) older
    than an hour. At most once every 6 hours per folder – Outputs on a NAS can hold many files."""
    now = time.time() if now is None else now
    if now - _storage_probe_last_sweep.get(out_d, 0.0) < STORAGE_PROBE_SWEEP_EVERY_S:
        return 0
    _storage_probe_last_sweep[out_d] = now
    removed = 0
    try:
        with os.scandir(out_d) as it:
            for e in it:
                if not (e.name.startswith(STORAGE_PROBE_PREFIX) and e.name.endswith(".tmp")):
                    continue
                try:
                    if e.is_file(follow_symlinks=False) and now - e.stat(follow_symlinks=False).st_mtime > STORAGE_PROBE_MAX_AGE_S:
                        if remove_file_with_retry(e.path, attempts=1):
                            removed += 1
                except Exception:
                    pass
    except Exception:
        pass
    return removed


# WORKER BEZ SDÍLENÝCH SLOŽEK (2.16.0-dev.20): složka, kterou uživatel nezadal, jde sama přes Manager (HTTP relay) – dřív
# takový worker nedostal žádnou úlohu, dokud se relay nezapnul ručně v konfiguraci.
# ZADANÁ SLOŽKA, KTEROU WORKER NEVIDÍ (2.16.0-dev.21, přání autora): po SHARE_RELAY_AFTER_S jde sama přes Manager taky
# a po návratu zase přímo. Kratší výpadek (restart NASu, probuzení počítače) worker jen přečká, ať kvůli němu nestahuje
# celý film přes Manager. Když složku nevidí ani Manager, přenést ji nemá kdo a worker čeká.
SHARE_RELAY_AFTER_S = 60
SHARE_RECHECK_S = 30            # úloha, která by šla přes Manager, složku nejdřív znovu ověří, když je poslední pokus starší


class ShareWatch:
    """Od kdy worker nevidí zadanou složku; strana 0 = Inputs, 1 = Outputs. Plní ji ověření úložiště, čtou ji převody."""

    def __init__(self):
        self.lost = [0.0, 0.0]             # 0 = složku vidí, nebo není zadaná
        self.mgr_ok = [True, True]         # vidí složku aspoň Manager?
        self.checked = 0.0
        self._told = (False, False)

    def note(self, oks, is_set, mgr_ok=(True, True), now: float = None):
        """Výsledek ověření složek, které opravdu proběhlo (výpadek spojení s Managerem o složkách nic neříká)."""
        now = time.time() if now is None else now
        self.checked = now
        for i in (0, 1):
            self.mgr_ok[i] = bool(mgr_ok[i])
            if oks[i] or not is_set[i]:
                self.lost[i] = 0.0
            elif not self.lost[i]:
                self.lost[i] = now

    def reset(self):
        """Probuzení počítače nebo nové nastavení: složky dostanou znovu čas na připojení."""
        self.lost, self.mgr_ok, self._told = [0.0, 0.0], [True, True], (False, False)

    def relay(self, side: int, now: float = None) -> bool:
        """Jde tahle zadaná složka teď přes Manager?"""
        t = self.lost[side]
        return bool(t and self.mgr_ok[side] and (time.time() if now is None else now) - t >= SHARE_RELAY_AFTER_S)

    def sides(self) -> str:
        """Které zadané složky jdou přes Manager: '' | in | out | both (pro kartu workeru a okno)."""
        return {(True, True): "both", (True, False): "in", (False, True): "out"}.get((self.relay(0), self.relay(1)), "")

    def recheck_due(self, now: float = None) -> bool:
        """Má se složka před úlohou ověřit znovu? (Mohla se mezitím vrátit a stahování přes Manager by bylo zbytečné.)"""
        return any(self.lost) and (time.time() if now is None else now) - self.checked > SHARE_RECHECK_S

    def switched(self):
        """Změna od posledního volání: None, nebo které strany teď jdou přes Manager (Inputs, Outputs)."""
        cur = (self.relay(0), self.relay(1))
        if cur == self._told:
            return None
        self._told = cur
        return cur


def storage_ready(hs, in_set: bool, out_set: bool, watch: ShareWatch = None) -> bool:
    """Může worker dostávat úlohy? Každá ze složek Inputs a Outputs je ověřená, nebo ji zastoupí Manager."""
    h = hs if isinstance(hs, dict) else {}
    return all(bool(h.get(k)) or not is_set or bool(watch is not None and watch.relay(i))
               for i, (k, is_set) in enumerate((("inputs_ok", in_set), ("outputs_ok", out_set))))


def shares_gone(hs, in_dir: str, out_dir: str) -> bool:
    """Zmizela složka, která při posledním ověření fungovala? Zjišťuje se před úlohou a před uložením filmu – pravidelné
    čtení by jen budilo disky NASu."""
    h = hs if isinstance(hs, dict) else {}
    return any(h.get(k) and d and not os.path.isdir(d) for k, d in (("inputs_ok", in_dir), ("outputs_ok", out_dir)))


def share_switch_text(sw, in_dir: str, out_dir: str) -> str:
    """Řádek logu, když worker přejde na přenos přes Manager kvůli nedostupné složce, nebo zpátky na přímý přístup."""
    names = [f"{n} ({d})" for n, d, on in (("Inputs", in_dir, sw[0]), ("Outputs", out_dir, sw[1])) if on]
    return T('w_sto_lost_relay', ", ".join(names)) if names else T('w_sto_direct_again')


def storage_side_text(ok: bool, is_set: bool, relay: bool, ok_text: str = "OK") -> str:
    """Stav jedné složky do řádku logu o ověření úložiště."""
    return ok_text if ok else ("HTTP RELAY" if relay or not is_set else T('w_sto_unreachable'))


def _mount_point_of(path: str, mountinfo: str = None) -> str:
    """Připojený svazek, na kterém cesta leží („/“ = kořen kontejneru). Jen podle textu /proc/self/mountinfo – nesahá na
    složku samotnou, takže nezamrzne na odpojeném NFS. '' = nejde zjistit."""
    try:
        if mountinfo is None:
            with open("/proc/self/mountinfo", "r", encoding="utf-8", errors="replace") as f:
                mountinfo = f.read()
    except OSError:
        return ""
    p, best = os.path.normpath(path), ""
    for ln in mountinfo.splitlines():
        f = ln.split(" ")
        if len(f) < 5:
            continue
        mp = re.sub(r"\\([0-7]{3})", lambda m: chr(int(m.group(1), 8)), f[4])
        if (p == mp or p.startswith(mp.rstrip("/") + "/")) and len(mp) > len(best):
            best = mp
    return best


def linux_share_set(path: str, explicit: str = "", mountinfo: str = None) -> bool:
    """Zadal uživatel Linux workeru tuhle složku? Ano = vlastní cesta v proměnné, připojený svazek, odkaz jinam nebo složka
    s obsahem. Obraz workeru má /inputs a /outputs prázdné – bez připojeného svazku tam nic není a přenáší Manager.
    Připojená, ale prázdná složka se bere jako zadaná: NAS na hostiteli nejspíš jen není připojený (viz ShareWatch)."""
    if str(explicit or "").strip() or os.path.islink(path):
        return True
    mp = _mount_point_of(path, mountinfo)
    if mp and mp != "/":
        return True
    if not mp and os.path.ismount(path):
        return True
    try:
        with os.scandir(path) as it:
            return any(not e.name.startswith(".") for e in it)
    except FileNotFoundError:
        return False
    except OSError:
        return True


def check_worker_storage_accessible(inputs_dir: str, outputs_dir: str) -> dict:
    """
    Ověří lokální / SMB dostupnost složek Inputs a Outputs na straně workera. Nezadaná složka není chyba (viz storage_ready).
    Vrací dict: {'inputs_ok': bool, 'outputs_ok': bool, 'reason': str}
    """
    res = {
        "inputs_ok": False,
        "outputs_ok": False,
        "reason": ""
    }
    in_d = sanitize_path(inputs_dir)
    out_d = sanitize_path(outputs_dir)

    # 1. Kontrola Inputs
    if in_d:
        try:
            if os.path.isdir(in_d):
                res["inputs_ok"] = True
            else:
                res["reason"] = f"Inputs path is not an accessible directory: {in_d}"
        except Exception as e:
            res["reason"] = f"Inputs path error: {e}"

    # 2. Kontrola Outputs (čtení i zápis)
    if out_d:
        try:
            if os.path.isdir(out_d):
                # Fixed name per computer: if deleting the probe ever fails (file briefly held by an antivirus or
                # the NAS indexer, connection lost), the next check overwrites the same file instead of adding one.
                probe_p = os.path.join(out_d, storage_probe_name())
                try:
                    with open(probe_p, "w", encoding="utf-8") as f:
                        f.write("HB_STORAGE_OK")
                    if os.path.isfile(probe_p):
                        remove_file_with_retry(probe_p)
                        res["outputs_ok"] = True
                    else:
                        res["reason"] = (res["reason"] + "; " if res["reason"] else "") + f"Outputs probe file was not created: {out_d}"
                except Exception as we:
                    res["reason"] = (res["reason"] + "; " if res["reason"] else "") + f"Outputs write error: {we}"
                    remove_file_with_retry(probe_p, attempts=1)
                # úklid starých zkušebních souborů (výpis Outputs) volá worker až po ověření s Managerem (S11)
            else:
                res["reason"] = (res["reason"] + "; " if res["reason"] else "") + f"Outputs path is not an accessible directory: {out_d}"
        except Exception as e:
            res["reason"] = (res["reason"] + "; " if res["reason"] else "") + f"Outputs path error: {e}"

    return res


_locales_in_memory = ""      # proč texty nejde uložit vedle workeru (drží je jen v paměti); "" = jsou v souboru
_locales_memory_noted = False


def use_locales_text(txt: str) -> bool:
    """Texty z Manageru použije hned a uloží je vedle workeru. Když soubor nejde přepsat (patří jinému uživateli, složka
    jen pro čtení), zůstanou v paměti do konce běhu – dřív se zahodily a v logu byly jen názvy klíčů (2.16.0-dev.24)."""
    global _locales_in_memory
    parsed = parse_locales_js_text(txt)
    if not parsed:
        return False
    WORKER_LOCALES.update(parsed)
    tmp_l = LOCALES_JS_PATH + ".tmp"
    try:
        with open(tmp_l, "w", encoding="utf-8", newline="\n") as wf:
            wf.write(txt)
        os.chmod(tmp_l, 0o644)       # číst je smí každý – worker může příště běžet pod jiným uživatelem
        os.replace(tmp_l, LOCALES_JS_PATH)
        _locales_in_memory = ""
        load_local_locales_file(force=True)
    except OSError as e:
        _locales_in_memory = str(e.strerror or e)
        try:
            os.remove(tmp_l)
        except OSError:
            pass
    return True


def sync_locales_from_manager(manager_url: str, log_fn=None):
    """Texty workeru (locales.js) patří k jeho verzi a přicházejí s ní – v balíčku, v obrazu nebo s aktualizací. Z Manageru
    se berou, jen když soubor chybí, je poškozený nebo ho worker nemůže přečíst (2.16.0-dev.24). Dřív se stahovaly při každém
    startu (hledalo se číslo verze v hlavičce souboru, kde už není) a worker novější než Manager si tím svoje texty přepsal
    staršími."""
    global _locales_memory_noted
    load_local_locales_file()
    if manager_url and not WORKER_LOCALES.get("en"):
        base_u = manager_url.rstrip("/")
        try:
            rl = http_request("GET", f"{base_u}/locales.js", timeout=8, retries=1)
            ok = rl.status_code == 200 and use_locales_text(rl.content.decode("utf-8-sig").lstrip("\ufeff").replace("\r\n", "\n"))
            if not ok:
                r = http_request("GET", f"{base_u}/api/locales", timeout=5, retries=1)
                d = r.json() if r.status_code == 200 else None
                if isinstance(d, dict) and ("en" in d or "cs" in d):
                    WORKER_LOCALES.update(d)
        except Exception:
            pass
    if _locales_in_memory and not _locales_memory_noted and log_fn:
        _locales_memory_noted = True
        log_fn(T('w_locales_in_memory', LOCALES_JS_PATH, _locales_in_memory))


def T(key: str, *args, **kwargs) -> str:
    load_local_locales_file()
    d = WORKER_LOCALES.get(WORKER_LANG) or {}
    en_d = WORKER_LOCALES.get("en") or {}
    tmpl = d.get(key) or en_d.get(key) or kwargs.get("default") or key
    if args or kwargs:
        try:
            return str(tmpl).format(*args, **kwargs)
        except Exception:
            return str(tmpl)
    return str(tmpl)


def SubprocFlags(low_prio: bool = False) -> int:
    if os.name != "nt":
        return 0
    return CREATE_NO_WINDOW | (BELOW_NORMAL_PRIORITY_CLASS if low_prio else 0)


def _norm_lang_group(lang_code: str, text_hint: str = "") -> str:
    raw_c = str(lang_code or "").strip().lower()
    clean_c = re.sub(r"[^a-z]", "", raw_c)
    for canon, grp in ISO_LANG_GROUPS.items():
        if clean_c in grp:
            return canon
    base_c = re.split(r"[^a-z]", raw_c, maxsplit=1)[0]        # „ar-EG“ = arabština
    if base_c in _LANG_BY_CODE:
        return _LANG_BY_CODE[base_c]
    combined = f"{lang_code or ''} {text_hint or ''}".lower()
    for canon, grp in ISO_LANG_GROUPS.items():
        for w in grp:
            if len(w) > 2 and re.search(rf"\b{re.escape(w)}\b", combined):
                return canon
    return clean_c if (clean_c in ISO_LANG_GROUPS) else "und"


# Číslo zvukového kodeku HandBrake (libhb/handbrake/common.h HB_ACODEC_*) → rodina kodeku (2.15.0-dev.19). Fronta Windows GUI
# i libhb JSON ho mají u zdrojové stopy jako „Codec“; text popisu („E-AC3“, „MPEG“) je jen záloha. DTS-HD dřív než DTS.
HB_ACODEC_FAMILIES = ((0x40000, "dtshd"), (0x2000000, "truehd"), (0x1000000, "eac3"), (0x800, "ac3"), (0x2000, "dts"),
                      (0x1000 | 0x10000000 | 0x2 | 0x4, "pcm"), (0x100000 | 0x200000, "flac"),
                      (0x4000 | 0x8000 | 0x10000 | 0x400000 | 0x800000, "aac"), (0x80000 | 0x200, "mp3"), (0x8000000, "mp2"),
                      (0x4000000, "opus"), (0x400, "vorbis"), (0x80 | 0x100, "alac"))


def _hb_acodec_family(v) -> str:
    if isinstance(v, bool):
        return ""
    if isinstance(v, str) and v.strip().isdigit():
        v = int(v.strip())
    if not isinstance(v, int) or v <= 0:
        return ""
    v &= ~0x40000000                    # HB_ACODEC_PASS_FLAG
    for bits, fam in HB_ACODEC_FAMILIES:
        if v & bits:
            return fam
    return ""


def _norm_codec_family(codec_s: str, profile_s: str = "") -> str:
    fam = _hb_acodec_family(codec_s)
    if fam:
        return fam
    if isinstance(codec_s, int) or (isinstance(codec_s, str) and codec_s.strip().isdigit()):
        codec_s = ""                    # neznámé číslo kodeku (např. obecné FFmpeg) – rozhodne popis
    s = f"{codec_s or ''} {profile_s or ''}".lower()
    if "truehd" in s or "mlp" in s:
        return "truehd"
    if "dts-hd ma" in s or "dts-hd master" in s or "dtshd" in s or "dts-x" in s or "dts:x" in s or "dts-hd hra" in s:
        return "dtshd"
    if "dts" in s:
        return "dts"
    if "eac3" in s or "e-ac-3" in s or "e-ac3" in s or "dd+" in s or "ec-3" in s:
        return "eac3"
    if "ac3" in s or "ac-3" in s or "dolby digital" in s:
        return "ac3"
    if "pcm" in s or "lpcm" in s:
        return "pcm"
    if "flac" in s:
        return "flac"
    if "alac" in s:
        return "alac"
    if "aac" in s:
        return "aac"
    if "mp3" in s:
        return "mp3"
    if "mp2" in s or re.search(r"\bmpeg\b", s):
        return "mp2"
    if "opus" in s:
        return "opus"
    if "vorbis" in s:
        return "vorbis"
    if "pgs" in s or "hdmv_pgs" in s:
        return "pgs"
    if "vobsub" in s or "dvd_subtitle" in s:
        return "vobsub"
    if "ass" in s or "ssa" in s:
        return "ass"
    if "subrip" in s or "srt" in s or "text" in s:
        return "srt"
    return s.strip()


# Názvy, které HandBrake 1.11 dává zvukovým stopám sám (libhb hb_audio_name_get_default, volba Autonaming v GUI).
# Do výsledku je HB Cluster nepíše (2.15.0-dev.20).
HB_GENERATED_AUDIO_NAMES = ("Mono", "Stereo", "Surround")


def job_audio_track_name(t: dict) -> str:
    """Název zvukové stopy přesně podle fronty HandBrake, jako by úlohu převáděl HandBrake GUI (2.15.0-dev.20):
    Windows GUI „TrackName“, JSON libhb „Name“. Prázdný = stopa bez názvu (název ze zdroje se nedoplňuje – ten do fronty
    dává HandBrake sám, když je zapnuté „Passthru Track Names“). Vynechají se jen automatické názvy HandBrake."""
    if not isinstance(t, dict):
        return ""
    raw = t.get("TrackName") if t.get("TrackName") is not None else t.get("Name")
    s = str(raw or "").strip()
    return "" if s in HB_GENERATED_AUDIO_NAMES else s


def job_subtitle_track_name(t: dict) -> str:
    """Název titulků přesně podle fronty HandBrake (2.15.0-dev.20); prázdný = bez názvu, bez náhrady názvem ze zdroje."""
    if not isinstance(t, dict):
        return ""
    raw = t.get("Name") if t.get("Name") is not None else t.get("TrackName")
    return str(raw or "").strip()


def hb_cli_path_item(path: str, tmp_dir=None, n: int = 0) -> str:
    """Cesta v seznamu souborů HandBrakeCLI (--srt-file, --ssa-file, 2.16.0-dev.30): HandBrake seznam dělí podle čárek
    a čárku uvnitř cesty chrání uvozovky (libhb hb_str_vsplit) – bez nich se z „Lock, Stock (1998)/film.srt“ stane soubor
    „Lock“ a převod skončí chybou 3 (ověřeno s HandBrakeCLI 1.11.2). Cestu s čárkou i uvozovkou (jen Linux) nejde zapsat
    – soubor se zkopíruje do složky úlohy (tmp_dir), v náhledu příkazu (bez složky) zůstane v uvozovkách."""
    s = str(path or "")
    if "," not in s:
        return s
    if '"' in s and tmp_dir:
        try:
            os.makedirs(tmp_dir, exist_ok=True)
            dst = os.path.join(tmp_dir, f"ext_sub_{n}{os.path.splitext(s)[1].replace(',', '').replace(chr(34), '')}")
            shutil.copyfile(s, dst)
            return dst if "," not in dst else '"' + dst + '"'
        except OSError:
            pass
    return '"' + s.replace('"', "") + '"'


def hb_cli_list_item(name: str) -> str:
    """Položka seznamu HandBrakeCLI (-A, --subname). HandBrake dělí seznam podle čárek a čárku uvnitř názvu chrání
    uvozovky (libhb hb_str_vsplit); uvozovky samotné zapsat nejde a koncové zpětné lomítko by schovalo oddělovač.
    U zvuku v MKV pak přesný název (i s uvozovkami) zapíše ještě mkvpropedit (sync_mkv_audio_titles)."""
    s = str(name or "").replace('"', "").strip().rstrip("\\").strip()
    return f'"{s}"' if "," in s else s


# ==============================================================================
# 1. BINÁRNÍ PARSER BLU-RAY .MPLS (STN_table) A VÝBĚR PLAYLISTU
# ==============================================================================
def parse_mpls_stn_table_streams(mpls_bytes: bytes, item: int = 0) -> dict:
    """Stopy z tabulky STN klipu „item“ v playlistu (0 = první)."""
    res = {"video": [], "audio": [], "pg": [], "pid_lang": {}}
    if not mpls_bytes or len(mpls_bytes) < 64 or b"MPLS" not in mpls_bytes[:8]:
        return res
    try:
        pl_offset = struct.unpack_from(">I", mpls_bytes, 8)[0]
        if pl_offset + 10 > len(mpls_bytes):
            return res
        num_items = struct.unpack_from(">H", mpls_bytes, pl_offset + 6)[0]
        if num_items <= 0:
            return res

        pos = pl_offset + 10
        for _ in range(item if 0 <= item < num_items else 0):
            pos += 2 + struct.unpack_from(">H", mpls_bytes, pos)[0]
        item_len = struct.unpack_from(">H", mpls_bytes, pos)[0]
        item_end = pos + 2 + item_len
        if item_len < 34 or item_end > len(mpls_bytes):
            return res

        flags = struct.unpack_from(">H", mpls_bytes, pos + 11)[0]
        is_multi_angle = bool((flags >> 4) & 1)
        cur = pos + 34
        if is_multi_angle and cur + 2 <= item_end:
            num_angles = mpls_bytes[cur]
            cur += 2 + max(0, num_angles - 1) * 10

        if cur + 16 > item_end:
            return res
        stn_len = struct.unpack_from(">H", mpls_bytes, cur)[0]
        stn_end = min(item_end, cur + 2 + stn_len)
        num_v = mpls_bytes[cur + 4]
        num_a = mpls_bytes[cur + 5]
        num_pg = mpls_bytes[cur + 6]
        num_ig = mpls_bytes[cur + 7]
        num_sec_a = mpls_bytes[cur + 8]
        num_sec_v = mpls_bytes[cur + 9]
        num_pip = mpls_bytes[cur + 10]

        p = cur + 16

        def _read_one_stn_entry(ptr):
            if ptr >= stn_end:
                return ptr, None
            se_len = mpls_bytes[ptr]
            se_start = ptr + 1
            se_next = se_start + se_len
            if se_next >= stn_end:
                return stn_end, None
            s_type = mpls_bytes[se_start] if se_len >= 1 else 0
            pid = 0
            if s_type == 1 and se_len >= 3:
                pid = struct.unpack_from(">H", mpls_bytes, se_start + 1)[0]
            elif s_type in (2, 4) and se_len >= 5:
                pid = struct.unpack_from(">H", mpls_bytes, se_start + 3)[0]
            elif s_type == 3 and se_len >= 4:
                pid = struct.unpack_from(">H", mpls_bytes, se_start + 2)[0]

            sa_len = mpls_bytes[se_next]
            sa_start = se_next + 1
            sa_next = sa_start + sa_len
            if sa_next > stn_end:
                return stn_end, None

            coding = mpls_bytes[sa_start] if sa_len >= 1 else 0
            lang_raw = ""
            ch_hint = 0
            if coding in (0x80, 0x81, 0x82, 0x83, 0x84, 0x85, 0x86, 0xA1, 0xA2) and sa_len >= 5:
                fmt_byte = mpls_bytes[sa_start + 1]
                ch_nibble = (fmt_byte >> 4) & 0x0F
                ch_hint = 2 if ch_nibble in (1, 3) else (6 if ch_nibble == 6 else (8 if ch_nibble == 12 else 0))
                lang_raw = mpls_bytes[sa_start + 2:sa_start + 5].decode("ascii", errors="ignore")
            elif coding in (0x90, 0x91) and sa_len >= 4:
                lang_raw = mpls_bytes[sa_start + 1:sa_start + 4].decode("ascii", errors="ignore")
            elif coding == 0x92 and sa_len >= 5:
                lang_raw = mpls_bytes[sa_start + 2:sa_start + 5].decode("ascii", errors="ignore")

            codec_fam = {
                0x80: "pcm", 0x81: "ac3", 0x82: "dts", 0x83: "truehd",
                0x84: "eac3", 0x85: "dtshd", 0x86: "dtshd", 0xA1: "eac3", 0xA2: "dtshd",
                0x90: "pgs", 0x92: "srt"
            }.get(coding, "")
            norm_l = _norm_lang_group(lang_raw)
            info = {
                "pid": pid,
                "coding": coding,
                "fmt": mpls_bytes[sa_start + 1] if sa_len >= 2 else 0,      # obraz: rozlišení a snímky, zvuk: kanály a vzorkování
                "family": codec_fam,
                "channels": ch_hint,
                "raw_lang": lang_raw.lower() if lang_raw else "und",
                "lang_grp": norm_l,
            }
            if pid > 0 and norm_l != "und":
                res["pid_lang"][pid] = norm_l
            return sa_next, info

        for _ in range(num_v):
            p, inf = _read_one_stn_entry(p)
            if inf:
                res["video"].append(inf)
        for _ in range(num_a):
            p, inf = _read_one_stn_entry(p)
            if inf:
                res["audio"].append(inf)
        for _ in range(num_pg):
            p, inf = _read_one_stn_entry(p)
            if inf:
                res["pg"].append(inf)
        for _ in range(num_ig + num_sec_a + num_sec_v + num_pip):
            p, _ = _read_one_stn_entry(p)
    except Exception:
        pass
    return res


def save_premux_mpls_metadata(job_temp_dir: str, mpls_bytes: bytes, mpls_name: str = ""):
    if not job_temp_dir or not mpls_bytes:
        return
    try:
        os.makedirs(job_temp_dir, exist_ok=True)
        # stopy podle nejdelšího klipu: první bývá logo studia, které zvuk mít nemusí (V.H.S. 2)
        stn_info = parse_mpls_stn_table_streams(mpls_bytes, mpls_main_item(mpls_bytes))
        clips, dur_s = parse_mpls_header_info(mpls_bytes)
        stn_info["mpls_name"] = mpls_name or ""
        stn_info["clips"] = clips
        stn_info["duration_sec"] = dur_s
        meta_p = os.path.join(job_temp_dir, PREMUX_MPLS_META_FILENAME)
        with open(meta_p, "w", encoding="utf-8") as wf:
            json.dump(stn_info, wf, indent=2)
    except Exception:
        pass


def load_premux_mpls_metadata(premux_mkv_path: str) -> dict:
    if not premux_mkv_path:
        return {}
    try:
        j_dir = os.path.dirname(os.path.abspath(premux_mkv_path))
        meta_p = os.path.join(j_dir, PREMUX_MPLS_META_FILENAME)
        if os.path.isfile(meta_p):
            with open(meta_p, "r", encoding="utf-8-sig") as rf:
                return json.load(rf)
    except Exception:
        pass
    return {}


def resolve_bdmv_mpls_path(root_dir: str, mpls_name: str, require_stream_dir: bool = False) -> str:
    """Najde soubor .MPLS v rozbaleném ISO nebo BDMV složce a vyhne se záložní složce BDMV/BACKUP/PLAYLIST."""
    if not root_dir or not os.path.isdir(root_dir) or not mpls_name:
        return ""
    m_clean = str(mpls_name).strip().upper()
    if not m_clean.endswith(".MPLS"):
        m_clean = f"{int(m_clean):05d}.MPLS" if m_clean.isdigit() else ""
    if not m_clean:
        return ""

    best_path = ""
    best_rank = -1
    root_abs = os.path.abspath(root_dir)
    for rd, _, fns in os.walk(root_dir):
        for f in fns:
            if f.upper() != m_clean:
                continue
            cand = os.path.join(rd, f)
            rel_parts = [p.upper() for p in os.path.relpath(rd, root_abs).replace("\\", "/").split("/") if p and p != "."]
            in_backup = "BACKUP" in rel_parts
            in_playlist = bool(os.path.basename(rd).upper() == "PLAYLIST")
            has_stream = os.path.isdir(os.path.join(os.path.dirname(rd), "STREAM"))

            if require_stream_dir and (in_backup or not has_stream):
                continue

            if not in_backup and in_playlist and has_stream:
                rank = 4
            elif not in_backup and in_playlist:
                rank = 3
            elif not in_backup and has_stream:
                rank = 2
            elif not in_backup:
                rank = 1
            else:
                rank = 0

            if rank > best_rank:
                best_rank = rank
                best_path = cand
    return best_path


def find_matching_mpls_in_bdmv(bdmv_dir: str, target_duration_sec: float = 0.0):
    if not bdmv_dir or not os.path.isdir(bdmv_dir):
        return "", "", [], 0
    best_cand = None
    best_score = -1.0

    for rd, _, fns in os.walk(bdmv_dir):
        if os.path.basename(rd).upper() != "PLAYLIST":
            continue
        stream_d = os.path.join(os.path.dirname(rd), "STREAM")
        if not os.path.isdir(stream_d):
            continue
        for f in sorted(fns):
            if not f.upper().endswith(".MPLS"):
                continue
            mp_full = os.path.join(rd, f)
            try:
                with open(mp_full, "rb") as mf:
                    mb = mf.read()
                clips, dur_s = parse_mpls_header_info(mb)
                if not clips or len(clips) > 120:
                    continue
                if len(set(clips)) == 1 and len(clips) > 3:
                    continue
                pl_bytes = 0
                valid_clips = []
                for cid in clips:
                    for ec in (".m2ts", ".M2TS"):
                        cfp = os.path.join(stream_d, cid + ec)
                        if os.path.isfile(cfp):
                            pl_bytes += os.path.getsize(cfp)
                            valid_clips.append(cfp)
                            break
                if not valid_clips or pl_bytes < 50 * 1024 * 1024:
                    continue

                if target_duration_sec > 60.0 and dur_s > 60.0:
                    diff_s = abs(dur_s - target_duration_sec)
                    if diff_s <= 5.0:
                        score = 1e15 - diff_s * 1e9 + pl_bytes
                    elif diff_s <= 60.0:
                        score = 1e13 - diff_s * 1e8 + pl_bytes
                    else:
                        score = pl_bytes * 0.1
                else:
                    score = float(pl_bytes)

                if score > best_score:
                    best_score = score
                    best_cand = (f.upper(), mp_full, valid_clips, pl_bytes)
            except Exception:
                pass

    return best_cand if best_cand else ("", "", [], 0)


def _resolve_sibling_tool(ref_bin: str, tool_names: tuple) -> str:
    """Najde doplňkový nástroj (ffprobe / mkvpropedit) nejdřív vedle ref_bin (např. HandBrakeCLI), až pak v PATH."""
    if ref_bin:
        ref_dir = os.path.dirname(os.path.abspath(str(ref_bin)))
        if ref_dir and os.path.isdir(ref_dir):
            for tn in tool_names:
                cand = os.path.join(ref_dir, tn)
                if os.path.isfile(cand):
                    return cand
    for tn in tool_names:
        hit = shutil.which(tn)
        if hit:
            return hit
    return ""


def _passthru_target_family(encoder_short: str, src_fam: str) -> str:
    """Pro obecné Auto Passthru ('copy' / 'copy:auto' / 'passthru') vrátí kodek zdrojové stopy."""
    s = str(encoder_short or "").lower().strip()
    if s.startswith("copy:"):
        s = s[5:].strip()
    elif s == "copy":
        s = ""
    s = s.replace("passthru", "").strip(": ").strip()
    if not s or s in ("copy", "auto", "none"):
        return src_fam
    return _norm_codec_family(s, "") or src_fam


def is_job_nonzero_start(job_node: dict, root_item: dict = None) -> bool:
    """True, pokud úloha nezačíná od začátku souboru (kapitola > 1, čas > 0 s, snímek > 0)."""
    if not isinstance(job_node, dict):
        return False
    r_it = root_item if isinstance(root_item, dict) else {}
    ui_cfg = r_it.get("uiSettings") if isinstance(r_it.get("uiSettings"), dict) else {}
    src_d = job_node.get("Source") if isinstance(job_node.get("Source"), dict) else {}
    rng = src_d.get("Range") if isinstance(src_d.get("Range"), dict) else {}

    pt_m = job_node.get("PointToPointMode")
    if pt_m is None:
        rt = str(rng.get("Type") or ui_cfg.get("PtoPType") or "chapter").lower()
        pt_m = 0 if "chap" in rt else (1 if ("time" in rt or "sec" in rt) else (2 if "frame" in rt else 0))

    p_start = job_node.get("StartPoint") if job_node.get("StartPoint") is not None else (
        job_node.get("ChapterStart") if job_node.get("ChapterStart") is not None else rng.get("Start")
    )
    if p_start is None:
        return False
    try:
        si = int(float(p_start))
    except Exception:
        return False
    if pt_m == 0:
        return si > 1
    return si > 0


def hms_to_seconds(v) -> float:
    """„01:35:00“ / „00:04:45.500“ / „04:45“ → sekundy (0 = nejde přečíst)."""
    try:
        parts = [float(x) for x in str(v or "").strip().split(":")]
    except ValueError:
        return 0.0
    if len(parts) == 3:
        return parts[0] * 3600 + parts[1] * 60 + parts[2]
    if len(parts) == 2:
        return parts[0] * 60 + parts[1]
    return 0.0


def job_range_from_manager(root_item: dict):
    """(délka části v s, přesná?) z HBClusterRange, který do úlohy vkládá Manager (2.14). (0.0, False) = celý film
    nebo údaj chybí (starší Manager). „Přesná“ = kapitoly nebo sekundy; u snímků Manager počítá s 24 fps."""
    d = root_item.get("HBClusterRange") if isinstance(root_item, dict) else None
    if not isinstance(d, dict):
        return 0.0, False
    try:
        v = float(d.get("range_sec") or 0.0)
    except (TypeError, ValueError):
        return 0.0, False
    return (v, bool(d.get("exact"))) if v > 0 else (0.0, False)


def is_job_partial_range(job_node: dict, root_item: dict = None):
    """Vrátí (is_partial, is_chapter_range): True jen tehdy, když úloha skutečně kóduje výřez (ne celý film 1..N)."""
    if not isinstance(job_node, dict):
        return False, False
    r_it = root_item if isinstance(root_item, dict) else {}
    ui_cfg = r_it.get("uiSettings") if isinstance(r_it.get("uiSettings"), dict) else {}
    t_meta = r_it.get("Title") if isinstance(r_it.get("Title"), dict) else {}
    s_info = r_it.get("SourceTitleInfo") if isinstance(r_it.get("SourceTitleInfo"), dict) else {}
    src_d = job_node.get("Source") if isinstance(job_node.get("Source"), dict) else {}
    rng = src_d.get("Range") if isinstance(src_d.get("Range"), dict) else {}

    pt_m = job_node.get("PointToPointMode")
    if pt_m is None:
        rt = str(rng.get("Type") or ui_cfg.get("PtoPType") or "chapter").lower()
        pt_m = 0 if "chap" in rt else (1 if ("time" in rt or "sec" in rt) else (2 if "frame" in rt else 0))

    # Délka části spočítaná Managerem (2.14, HBClusterRange v úloze): fronta z HandBrake GUI má údaje o titulu
    # (SourceTitleInfo) jen u některých úloh – bez nich by úloha na kapitoly 1–N vypadala jako celý film
    # (kopírování celého zdroje, neprávem neprošlá kontrola výstupu). Starší Manager klíč neposílá.
    if job_range_from_manager(r_it)[0] > 0:
        return True, pt_m == 0

    p_start = job_node.get("StartPoint") if job_node.get("StartPoint") is not None else (
        job_node.get("ChapterStart") if job_node.get("ChapterStart") is not None else rng.get("Start")
    )
    p_end = job_node.get("EndPoint") if job_node.get("EndPoint") is not None else (
        job_node.get("ChapterEnd") if job_node.get("ChapterEnd") is not None else rng.get("End")
    )
    if p_start is None and p_end is None:
        return False, False

    try:
        si = int(float(p_start)) if p_start is not None else 1
    except Exception:
        si = 1
    try:
        ei = int(float(p_end)) if p_end is not None else 0
    except Exception:
        ei = 0

    if pt_m == 0:
        ch_list = t_meta.get("ChapterList") or s_info.get("Chapters") or []
        total_ch = len(ch_list) if isinstance(ch_list, list) else 0
        partial_ch = (si > 1) or (total_ch > 0 and ei > 0 and ei < total_ch)
        if not partial_ch and total_ch == 0 and ei > 0:
            # Bez údajů o titulu (2.14): součet délek vybraných kapitol (Task.ChapterNames) proti délce celého filmu
            names = job_node.get("ChapterNames") if isinstance(job_node.get("ChapterNames"), list) else []
            durs = [hms_to_seconds(c.get("Duration")) for c in names if isinstance(c, dict)]
            a = max(1, si)
            sel = durs[a - 1:ei] if len(durs) >= ei else (durs if len(durs) == (ei - a + 1) else [])
            full = extract_job_duration_seconds(job_node, r_it)
            if sel and all(d > 0 for d in sel) and full > 0 and sum(sel) < full - 5.0:
                partial_ch = True
        return partial_ch, partial_ch
    if pt_m == 1:
        rt_low = str((src_d.get("Range") or {}).get("Type") or "").lower()
        if rt_low == "time" or ei > 500000:
            si = int(round(si / 90000.0))
            ei = int(round(ei / 90000.0))
        exp_dur = extract_job_duration_seconds(job_node, r_it)
        partial_t = (si > 0) or (exp_dur > 0 and ei > 0 and ei < exp_dur - 5.0)
        return partial_t, False
    if pt_m == 2:
        return True, False
    return False, False


def _extract_job_audio_spec(t: dict, idx: int, is_libhb_a: bool, t_alist: list, libhb_ver: str = "1.11") -> dict:
    sc = t.get("ScannedTrack") or t.get("SourceTrack") or {}
    tr = t.get("Track")
    if tr is not None and is_libhb_a and "ScannedTrack" not in t and "SourceTrack" not in t:
        s_tr = int(tr) + 1
        if 0 <= int(tr) < len(t_alist) and isinstance(t_alist[int(tr)], dict):
            sc = t_alist[int(tr)]
    else:
        s_tr = int(tr or sc.get("TrackNumber") or (idx + 1))

    desc = str(sc.get("Description") or sc.get("Name") or t.get("Name") or "")
    lg_code = str(sc.get("LanguageCode") or sc.get("Language") or "")
    lg_grp = _norm_lang_group(lg_code, desc)
    src_fam = _norm_codec_family(sc.get("Codec") or sc.get("Format") or "", desc)

    eo = t.get("Encoder")
    es_raw = str(eo.get("ShortName") if isinstance(eo, dict) else (eo or "copy")).strip()
    es_low = es_raw.lower()
    is_p = ("copy" in es_low or "pass" in es_low)
    out_fam = _passthru_target_family(es_low, src_fam) if is_p else _norm_codec_family(es_low, "")

    mx = t.get("MixDown") or t.get("Mixdown")
    mx_n = hb_mixdown_name(mx, libhb_ver if is_libhb_a else "1.11")
    ch = 6 if ("5.1" in desc or (not is_p and mx_n == "5point1")) else (
        8 if ("7.1" in desc or (not is_p and mx_n in ("7point1", "7point1_sdds"))) else (
            2 if ("2.0" in desc or "stereo" in desc.lower() or (not is_p and mx_n == "stereo")) else (
                5 if "5.0" in desc else 0
            )
        )
    )
    m_kb = re.search(r"(\d+)\s*kbps", desc, re.IGNORECASE)
    kbps = int(m_kb.group(1)) if m_kb else 0
    return {
        "sc": sc,
        "s_tr": s_tr,
        "desc": desc,
        "lang_grp": lg_grp,
        "src_fam": src_fam,
        "out_fam": out_fam,
        "es_raw": es_raw,
        "is_passthru": is_p,
        "channels": ch,
        "kbps": kbps,
    }


def find_redundant_dts_core_indices(job_node: dict, root_item: dict = None) -> set:
    """V režimu dts_hd_mode='merge' najde indexy nadbytečných stop copy:dts (jádro), pro které úloha zároveň žádá copy:dtshd stejného jazyka."""
    if not isinstance(job_node, dict):
        return set()
    r_it = root_item if isinstance(root_item, dict) else {}
    t_meta = r_it.get("Title") if isinstance(r_it.get("Title"), dict) else {}
    s_info = r_it.get("SourceTitleInfo") if isinstance(r_it.get("SourceTitleInfo"), dict) else {}
    t_alist = t_meta.get("AudioList") or s_info.get("AudioTracks") or []

    raw_a = job_node.get("AudioTracks")
    is_libhb_a = not isinstance(raw_a, list)
    if is_libhb_a:
        raw_a = (job_node.get("Audio") or {}).get("AudioList") if isinstance(job_node.get("Audio"), dict) else []

    lv = libhb_json_version(job_node, r_it) if is_libhb_a else "1.11"
    specs = []
    for idx, t in enumerate(raw_a or []):
        if isinstance(t, dict):
            sp = _extract_job_audio_spec(t, idx, is_libhb_a, t_alist, lv)
            sp["idx"] = idx
            specs.append(sp)

    # Spárujeme každý požadovaný copy:dtshd nejvýše s jedním kompatibilním copy:dts jádrem stejného jazyka. DTS-HD MA ale
    # opravdu vznikne jen ze zdroje DTS-HD (2.15.0-dev.19) – u zdroje s DTS jádrem by copy:dtshd skončil záložním enkodérem
    # a sloučení by smazalo jedinou stopu DTS.
    avail_hd = {}
    for sp in specs:
        if sp["is_passthru"] and sp["out_fam"] == "dtshd" and sp["src_fam"] == "dtshd":
            avail_hd.setdefault(sp["lang_grp"], []).append(sp["channels"])

    redundant = set()
    for sp in specs:
        if not (sp["is_passthru"] and sp["out_fam"] == "dts"):
            continue
        hd_chs = avail_hd.get(sp["lang_grp"])
        if not hd_chs:
            continue
        c_dts = sp["channels"]
        match_pos = -1
        for hi, c_hd in enumerate(hd_chs):
            # 5.1 DTS jádro je kompatibilní s 5.1 i 7.1 DTS-HD MA; 2.0 DTS komentář ale neslučujeme do 5.1/7.1 DTS-HD MA
            if c_dts == 0 or c_hd == 0 or c_dts == c_hd or (c_dts >= 5 and c_hd >= 5):
                match_pos = hi
                break
        if match_pos >= 0:
            hd_chs.pop(match_pos)
            redundant.add(sp["idx"])
    return redundant


def job_needs_premux_audio_postproc(job_node: dict, root_item: dict = None, lpcm_passthru: bool = True, dts_hd_mode: str = "keep_both") -> bool:
    """Zjistí předem, zda by Pre-Mux vyžadoval FFmpeg injekci audia (LPCM nebo dca_core), která není vhodná pro ořezaný výřez."""
    if not isinstance(job_node, dict):
        return False
    r_it = root_item if isinstance(root_item, dict) else {}
    t_meta = r_it.get("Title") if isinstance(r_it.get("Title"), dict) else {}
    s_info = r_it.get("SourceTitleInfo") if isinstance(r_it.get("SourceTitleInfo"), dict) else {}
    t_alist = t_meta.get("AudioList") or s_info.get("AudioTracks") or []

    raw_a = job_node.get("AudioTracks")
    is_libhb_a = not isinstance(raw_a, list)
    if is_libhb_a:
        raw_a = (job_node.get("Audio") or {}).get("AudioList") if isinstance(job_node.get("Audio"), dict) else []

    merge_dts = str(dts_hd_mode or "keep_both").strip().lower() == "merge"
    redundant_dts = find_redundant_dts_core_indices(job_node, r_it) if merge_dts else set()

    # Zjistíme, pro které jazyky má zdrojový disk DTS-HD MA (zda copy:dts bude potřebovat dca_core)
    src_dtshd_langs = set()
    for ta in (t_alist or []):
        if isinstance(ta, dict):
            d_s = str(ta.get("Description") or ta.get("Name") or "")
            f_s = _norm_codec_family(ta.get("Codec") or ta.get("Format") or "", d_s)
            if f_s == "dtshd":
                src_dtshd_langs.add(_norm_lang_group(str(ta.get("LanguageCode") or ta.get("Language") or ""), d_s))

    for idx, t in enumerate(raw_a or []):
        if not isinstance(t, dict) or idx in redundant_dts:
            continue
        sp = _extract_job_audio_spec(t, idx, is_libhb_a, t_alist, libhb_json_version(job_node, r_it) if is_libhb_a else "1.11")
        if not sp["is_passthru"]:
            continue
        # LPCM 1:1 u úlohy od půlky filmu dělá od 2.16.0-dev.14 HandBrake (PCM 24 bit, lpcm_tracks_to_hb_pcm24) –
        # Pre-Mux kvůli němu blokovat netřeba; zůstává jen jádro DTS (FFmpeg dca_core ze souboru Pre-Mux)
        if sp["out_fam"] == "dts" and (sp["lang_grp"] in src_dtshd_langs or not src_dtshd_langs):
            return True
    return False


def _assign_stn_audio_languages(a_list: list, stn_a_list: list):
    """Doplní jazyky z MPLS STN tabulky u stop bez jazyka ('und') s ohledem na rozdělení TrueHD+AC3 / E-AC3+AC3 v surovém .m2ts."""
    if not a_list or not stn_a_list:
        return
    if not any(st.get("lang_grp") == "und" for st in a_list):
        return

    si = 0
    i = 0
    n_a = len(a_list)
    n_s = len(stn_a_list)
    while i < n_a and si < n_s:
        stn_item = stn_a_list[si]
        stn_fam = str(stn_item.get("family") or "")
        stn_lg = stn_item.get("lang_grp") or "und"
        stn_raw = stn_item.get("raw_lang") or stn_lg

        # V surovém .m2ts mkvmerge rozbalí jednu Blu-ray stopu TrueHD+AC3 (0x83) nebo E-AC3+AC3 na dvě po sobě jdoucí MKV stopy
        is_split_pair = False
        if (n_a - i) > (n_s - si) and (i + 1) < n_a:
            f0 = a_list[i].get("family", "")
            f1 = a_list[i + 1].get("family", "")
            if stn_fam == "truehd" and {f0, f1} == {"truehd", "ac3"}:
                is_split_pair = True
            elif stn_fam == "eac3" and {f0, f1} == {"eac3", "ac3"}:
                is_split_pair = True

        if is_split_pair:
            for k in (i, i + 1):
                if a_list[k].get("lang_grp") == "und" and stn_lg != "und":
                    a_list[k]["lang_grp"] = stn_lg
                    a_list[k]["raw_lang"] = stn_raw
            i += 2
            si += 1
        else:
            if a_list[i].get("lang_grp") == "und" and stn_lg != "und":
                a_list[i]["lang_grp"] = stn_lg
                a_list[i]["raw_lang"] = stn_raw
            i += 1
            si += 1


def ffprobe_streams_json(cmd: list, timeout: int = 15) -> tuple:
    """Spustí ffprobe (cmd s výstupem JSON, soubor poslední) → (kód, data). ffprobe sám čte jen začátek souboru (asi 5 MB nebo
    5 s); začíná-li stopa DTS později, vrátí jen „dts“ bez druhu a z DTS-HD MA by se stalo obyčejné DTS (2.17.0-dev.14:
    The Little Things – zvuk až za 6,5 MB dat 4K obrazu → po Pre-Muxu „copy:dts“, HandBrake stopu vynechal a film se
    převáděl znovu z disku; V.H.S. 2 – prvních 8 s bez zvuku → planý štítek „Liší se od plánu“). U takové stopy
    (DTS bez druhu, zvuk bez počtu kanálů) se soubor přečte ještě jednou a dál."""
    kw = dict(capture_output=True, text=True, encoding="utf-8", errors="replace", creationflags=SubprocFlags())
    res = subprocess.run(cmd, timeout=timeout, **kw)
    d = json.loads(res.stdout or "{}") if res.returncode == 0 else {}

    def vague(x):
        return any(s.get("codec_name") and (s.get("codec_type") or "audio") == "audio"
                   and ((s.get("codec_name") == "dts" and str(s.get("profile") or "unknown").lower() == "unknown") or not int(s.get("channels") or 0))
                   for s in x.get("streams") or [])
    if vague(d):
        try:
            r2 = subprocess.run([cmd[0], *FFPROBE_FAR, *cmd[1:]], timeout=timeout + 45, **kw)
            d2 = json.loads(r2.stdout or "{}") if r2.returncode == 0 else {}
            if len(d2.get("streams") or []) >= len(d.get("streams") or []):
                d = d2
        except Exception:
            pass                             # druhé čtení se nepovedlo – platí první
    return res.returncode, d


FFPROBE_FAR = ("-probesize", "256M", "-analyzeduration", "90M")


def _track_source_pid(tags: dict) -> int:
    """Číslo stopy na disku (PID), které mkvmerge zapisuje do MKV jako SOURCE_ID („001203“, šestnáctkově); 0 = není."""
    for k, v in (tags or {}).items():
        if str(k).upper().split("-")[0] == "SOURCE_ID":
            try:
                return int(str(v).strip(), 16) & 0xFFFF
            except ValueError:
                return 0
    return 0


def _match_stn_by_pid(tracks: list, stn_list: list) -> bool:
    """Přiřadí stopám po Pre-Muxu řádek tabulky stop playlistu podle čísla stopy na disku (2.17.0-dev.17). Stopa, kterou
    playlist neuvádí, je skrytá („hidden“): mkvmerge ji zkopíruje, ale HandBrake ji ve skenu disku nemá a úloha ji chtít
    nemůže. False = čísla nejsou nebo nesedí a platí pořadí jako dřív."""
    by_pid = {int(x.get("pid") or 0): i for i, x in enumerate(stn_list or []) if x.get("pid")}
    if not tracks or not by_pid or not all(t.get("pid") for t in tracks) or not any(t["pid"] in by_pid for t in tracks):
        return False
    for t in tracks:
        i = by_pid.get(t["pid"])
        t["hidden"] = i is None
        if i is None:
            continue
        t["stn_idx"] = i
        lg = stn_list[i].get("lang_grp") or "und"
        if lg != "und":
            t["lang_grp"], t["raw_lang"] = lg, stn_list[i].get("raw_lang") or lg
    return True


def _stn_order(tracks: list) -> list:
    """Stopy v pořadí playlistu (tak je čísluje HandBrake), skryté až za nimi – pro pořadí v rámci jazyka."""
    return sorted(tracks, key=lambda t: (bool(t.get("hidden")), t.get("stn_idx", 0)))


def probe_premux_streams_info(mkv_path: str, ffprobe_bin: str = None):
    fp_b = ffprobe_bin or shutil.which("ffprobe") or shutil.which("ffprobe.exe")
    if not fp_b or not mkv_path or not os.path.isfile(mkv_path) or mkv_path.lower().endswith(".iso"):
        return [], []
    mpls_meta = load_premux_mpls_metadata(mkv_path)
    stn_a_list = mpls_meta.get("audio") or []
    stn_s_list = mpls_meta.get("pg") or []
    try:
        cmd = [
            fp_b, "-v", "error",
            "-show_entries", "stream=index,codec_type,codec_name,profile,channels,bit_rate:stream_disposition=default,forced:stream_tags=language,title,BPS,BPS-eng,SOURCE_ID,SOURCE_ID-eng",
            "-of", "json", mkv_path
        ]
        rc, d = ffprobe_streams_json(cmd, 15)
        if rc != 0:
            return [], []
        streams = d.get("streams") or []
        a_list, s_list = [], []
        a_pos, s_pos = 1, 1
        for st in streams:
            ct = st.get("codec_type")
            tgs = st.get("tags") or {}
            disp = st.get("disposition") or {}
            lg = str(tgs.get("language") or "und")
            title = str(tgs.get("title") or "")
            cn = str(st.get("codec_name") or "")
            prof = str(st.get("profile") or "")
            fam = _norm_codec_family(cn, prof)
            ch = int(st.get("channels") or 0)
            bps = st.get("bit_rate") or tgs.get("BPS") or tgs.get("BPS-eng") or 0
            try:
                kbps = int(round(int(bps) / 1000.0))
            except Exception:
                kbps = 0

            if ct == "audio":
                lang_g = _norm_lang_group(lg, title)
                a_list.append({
                    "hb_track": a_pos,
                    "zero_idx": a_pos - 1,
                    "lang_grp": lang_g,
                    "raw_lang": lg,
                    "family": fam,
                    "codec_name": cn,
                    "channels": ch,
                    "kbps": kbps,
                    "title": title,
                    "pid": _track_source_pid(tgs),
                })
                a_pos += 1
            elif ct == "subtitle":
                lang_g = _norm_lang_group(lg, title)
                s_list.append({
                    "hb_track": s_pos,
                    "zero_idx": s_pos - 1,
                    "lang_grp": lang_g,
                    "raw_lang": lg,
                    "family": fam,
                    "codec_name": cn,
                    "title": title,
                    "forced": bool(disp.get("forced")) or ("forced" in title.lower()),
                    "default": bool(disp.get("default")),
                    "pid": _track_source_pid(tgs),
                })
                s_pos += 1

        # Podle čísla stopy na disku (PID) přesně, jinak jako dřív podle pořadí (2.17.0-dev.17)
        if not _match_stn_by_pid(a_list, stn_a_list):
            _assign_stn_audio_languages(a_list, stn_a_list)
        if not _match_stn_by_pid(s_list, stn_s_list) and len(s_list) <= len(stn_s_list):
            for st, stn_item in zip(s_list, stn_s_list):
                if st["lang_grp"] == "und" and (stn_item.get("lang_grp") or "und") != "und":
                    st["lang_grp"] = stn_item["lang_grp"]
                    st["raw_lang"] = stn_item.get("raw_lang") or st["lang_grp"]

        # Doplníme pořadí v rámci jazyka/kodeku pro spolehlivé párování při více stejnojazyčných stopách
        a_ord_map = {}
        for st in _stn_order(a_list):
            ak = (st["lang_grp"], st["family"])
            st["spec_ord"] = a_ord_map.get(ak, 0)
            a_ord_map[ak] = st["spec_ord"] + 1

        s_ord_map = {}
        for st in _stn_order(s_list):
            sk = st["lang_grp"]
            st["lang_ord"] = s_ord_map.get(sk, 0)
            s_ord_map[sk] = st["lang_ord"] + 1

        return a_list, s_list
    except Exception:
        return [], []


def match_premux_audio_stream(
    exp_lang: str, exp_src_fam: str, exp_out_fam: str, is_passthru: bool,
    exp_ch: int, exp_kbps: int, orig_1based: int, premux_audio: list,
    used_audio_modes: set = None, exp_spec_ord: int = -1
):
    if not premux_audio:
        return None, False
    best_st = None
    best_score = -9999.0
    mode_key = (exp_out_fam or exp_src_fam or ("passthru" if is_passthru else "encode"))

    for st in premux_audio:
        score = 0.0
        if exp_lang != "und" and st["lang_grp"] == exp_lang:
            score += 60
        elif exp_lang != "und" and st["lang_grp"] != "und":
            score -= 60

        if exp_ch >= 5:
            if st["channels"] >= 5:
                score += 45
                if st["channels"] == exp_ch:
                    score += 8
            elif 0 < st["channels"] <= 2:
                score -= 65
        elif exp_ch == 2:
            if st["channels"] == 2:
                score += 40
            elif st["channels"] >= 5:
                score -= 30

        if exp_src_fam and st["family"] == exp_src_fam:
            score += 40
        elif exp_src_fam in ("dtshd", "dts") and st["family"] in ("dtshd", "dts"):
            score += 25
        elif exp_src_fam == "ac3" and st["family"] in ("truehd", "dtshd", "pcm"):
            score += 15
        elif is_passthru and exp_out_fam and st["family"] == exp_out_fam:
            score += 30

        if exp_kbps > 0 and st["kbps"] > 0 and abs(exp_kbps - st["kbps"]) <= 64:
            score += 15

        if exp_spec_ord >= 0 and "spec_ord" in st:
            if st["spec_ord"] == exp_spec_ord:
                score += 25
            elif abs(st["spec_ord"] - exp_spec_ord) == 1:
                score += 6

        if orig_1based and orig_1based > 0:
            score += max(0, 10 - abs(int(st["hb_track"]) - int(orig_1based)))
        score += max(0, 4 - int(st.get("zero_idx", st["hb_track"] - 1))) * 0.1

        if used_audio_modes and (st["hb_track"], mode_key) in used_audio_modes:
            score -= 120
        if st.get("hidden"):
            score -= 200

        if score > best_score:
            best_score = score
            best_st = st

    if not best_st:
        return None, False

    needs_ac3_encode = bool(
        is_passthru
        and exp_out_fam in ("ac3", "eac3")
        and best_st["family"] != exp_out_fam
    )
    return best_st, needs_ac3_encode


def match_premux_sub_stream(
    exp_lang: str, exp_fam: str, orig_1based: int, premux_subs: list, used_tracks: set,
    exp_lang_ord: int = -1, exp_forced: bool = False
):
    if not premux_subs:
        return None
    best_st = None
    best_score = -9999.0

    for st in premux_subs:
        score = 0.0
        if exp_lang != "und" and st["lang_grp"] == exp_lang:
            score += 60
        elif exp_lang != "und" and st["lang_grp"] != "und":
            score -= 50
        if exp_fam and st["family"] == exp_fam:
            score += 15

        if exp_lang_ord >= 0 and "lang_ord" in st:
            if st["lang_ord"] == exp_lang_ord:
                score += 35
            elif abs(st["lang_ord"] - exp_lang_ord) == 1:
                score += 10

        if exp_forced and st.get("forced"):
            score += 12
        elif (not exp_forced) and (not st.get("forced")):
            score += 4

        if orig_1based and orig_1based > 0:
            score += max(0, 10 - abs(int(st["hb_track"]) - int(orig_1based)))

        if st["hb_track"] in used_tracks:
            score -= 120
        if st.get("hidden"):
            score -= 200

        if score > best_score:
            best_score = score
            best_st = st
    return best_st


# ==============================================================================
# 2. VÝSTUPNÍ KONTROLNÍ BRÁNA STOP (verify_output_stream_contract)
# ==============================================================================
STREAM_AUDIT_SKIPPED = "SKIPPED"     # kontrola stop neproběhla (chybí ffprobe / soubor) – v logu „přeskočeno“, ne „OK“


def output_media_ext(path: str) -> str:
    """Koncovka výstupu bez dočasného „.tmp“ (2.15.0-dev.19): při přímém zápisu do Outputs (málo místa v Temp, „Přímé
    síťové I/O“) vzniká „film.mkv.tmp“ a dřív se kvůli tomu potichu přeskočil celý postprocesing MKV."""
    p = str(path or "").lower()
    if p.endswith(".tmp"):
        p = p[:-4]
    return os.path.splitext(p)[1]


def output_is_mkv(path: str) -> bool:
    return output_media_ext(path) == ".mkv"


# Kanály převáděné zvukové stopy přesně podle HandBrake (2.15.0-dev.18; HandBrake 1.12 od 2.17.0-dev.1). libhb/work.c:
# zadaný mixdown upraví na hb_mixdown_get_best(enkodér, rozložení zdroje, mixdown) = nejvyšší, který enkodér umí a jde
# ze zdroje vyrobit (nejvýš zadaný); automatický (žádný) nahradí hb_mixdown_get_default = totéž se stropem podle
# enkodéru. Tabulky z libhb/common.c obou verzí. HandBrake 1.12 přidal mixdowny 3.0, 4.0 a quad a přečísloval je
# (5.1 je 10 místo 7) – v libhb JSON jsou čísla, proto pořadí podle verze. „7.1 (5F/2R/LFE)“ se v 1.12 jmenuje
# „7.1 (SDDS)“ (7point1_sdds); starý název 5_2_lfe přijme HandBrakeCLI obou verzí, proto ho překladač posílá vždy.
HB_112 = (1, 12)
HB_MIX_ORDER = {
    "1.11": ("mono", "left_only", "right_only", "stereo", "dpl1", "dpl2", "5point1", "6point1", "7point1", "7point1_sdds"),
    "1.12": ("mono", "left_only", "right_only", "stereo", "dpl1", "dpl2", "3point0", "4point0", "quad", "5point1",
             "6point1", "7point1", "7point1_sdds"),
}
HB_MIX_CHANNELS = {"mono": 1, "left_only": 1, "right_only": 1, "stereo": 2, "dpl1": 2, "dpl2": 2, "3point0": 3,
                   "4point0": 4, "quad": 4, "5point1": 6, "6point1": 7, "7point1": 8, "7point1_sdds": 8}
HB_MIX_ALIASES = {"6ch": "5point1", "5_2_lfe": "7point1_sdds"}
HB_MIX_NEW_112 = ("3point0", "4point0", "quad")            # mixdowny, které HandBrake do 1.11 vůbec nezná
HB_MIX_CLI_NAME = {"7point1_sdds": "5_2_lfe"}               # tak je přijme HandBrakeCLI 1.11 i 1.12
_HB_DPL2_AND_BELOW = ("mono", "left_only", "right_only", "stereo", "dpl1", "dpl2")
# hb_mixdown_has_codec_support: mixdowny nad Dolby Pro Logic II, které enkodér umí (do Dolby Pro Logic II umí všechny)
HB_ENC_MIXDOWNS_ABOVE_DPL2 = {
    "1.11": {
        "av_aac": ("5point1",), "ac3": ("5point1",), "eac3": ("5point1",), "truehd": ("5point1",), "mp3": (),
        "ca_aac": ("5point1", "6point1", "7point1", "7point1_sdds"), "ca_haac": ("5point1", "7point1", "7point1_sdds"),
        "fdk_aac": ("5point1", "7point1"), "fdk_haac": ("5point1", "7point1"),
        "alac16": ("5point1", "6point1", "7point1_sdds"), "alac24": ("5point1", "6point1", "7point1_sdds"),
        "flac16": ("5point1", "6point1", "7point1", "7point1_sdds"), "flac24": ("5point1", "6point1", "7point1", "7point1_sdds"),
        "pcm16": ("5point1", "6point1", "7point1", "7point1_sdds"), "pcm24": ("5point1", "6point1", "7point1", "7point1_sdds"),
        "opus": ("5point1", "6point1", "7point1"), "vorbis": ("5point1", "6point1", "7point1")},
    "1.12": {
        "ac3": ("3point0", "4point0", "quad", "5point1"), "eac3": ("3point0", "4point0", "quad", "5point1"),
        "ca_aac": ("3point0", "4point0", "quad", "5point1", "6point1", "7point1", "7point1_sdds"),
        "ca_haac": ("quad", "5point1", "7point1", "7point1_sdds"),
        "fdk_aac": ("3point0", "4point0", "5point1", "6point1", "7point1"),
        "fdk_haac": ("3point0", "4point0", "5point1", "6point1", "7point1"),
        "av_aac": ("3point0", "4point0", "quad", "5point1", "6point1", "7point1"),
        "alac16": ("3point0", "4point0", "5point1", "6point1", "7point1_sdds"),
        "alac24": ("3point0", "4point0", "5point1", "6point1", "7point1_sdds"),
        "flac16": ("3point0", "4point0", "quad", "5point1", "6point1", "7point1", "7point1_sdds"),
        "flac24": ("3point0", "4point0", "quad", "5point1", "6point1", "7point1", "7point1_sdds"),
        "pcm16": ("3point0", "4point0", "quad", "5point1", "6point1", "7point1", "7point1_sdds"),
        "pcm24": ("3point0", "4point0", "quad", "5point1", "6point1", "7point1", "7point1_sdds"),
        "truehd": ("3point0", "4point0", "5point1"), "mp3": (),
        "opus": ("3point0", "quad", "5point1", "6point1", "7point1"),
        "vorbis": ("3point0", "quad", "5point1", "6point1", "7point1")},
}
HB_ENC_ALIASES = {"ffaac": "av_aac", "ffac3": "ac3", "lame": "mp3", "libvorbis": "vorbis", "ffflac": "flac16", "ffflac24": "flac24"}
# hb_mixdown_get_default: strop automatického mixdownu – (E-)AC-3 a TrueHD 5.1, MP3 a Vorbis Dolby Pro Logic II, ostatní 7.1
HB_ENC_DEFAULT_MIXDOWN = {"ac3": "5point1", "eac3": "5point1", "truehd": "5point1", "mp3": "dpl2", "vorbis": "dpl2"}
# Rozložení zdroje jako maska kanálů FFmpeg (FL 1, FR 2, FC 4, LFE 8, BL 0x10, BR 0x20, FLC 0x40, FRC 0x80, BC 0x100,
# SL 0x200, SR 0x400): název z prohlídky HandBrake („ChannelLayout“ ve frontě GUI i v libhb JSON), jinak „5.1 ch“ z popisu.
HB_LAYOUT_MASKS = {
    "mono": 0x4, "stereo": 0x3, "2.1": 0xB, "3.0": 0x7, "3.0(back)": 0x103, "4.0": 0x107, "quad": 0x33, "quad(side)": 0x603,
    "3.1": 0xF, "5.0": 0x37, "5.0(side)": 0x607, "4.1": 0x10F, "5.1": 0x3F, "5.1(side)": 0x60F, "6.0": 0x707, "6.0(front)": 0x6C3,
    "hexagonal": 0x137, "6.1": 0x70F, "6.1(back)": 0x13F, "6.1(front)": 0x6CB, "7.0": 0x637, "7.0(front)": 0x6C7, "7.1": 0x63F,
    "7.1(wide)": 0xFF, "7.1(wide-side)": 0x6CF, "octagonal": 0x737, "downmix": 0x60000000}
HB_DESC_LAYOUTS = {"1.0": "mono", "2.0": "stereo", "2.1": "2.1", "3.0": "3.0", "3.1": "3.1", "4.0": "4.0", "4.1": "4.1",
                   "5.0": "5.0", "5.1": "5.1", "6.0": "6.0", "6.1": "6.1", "7.0": "7.0", "7.1": "7.1"}
# Rozložení s jiným pořadím kanálů hlásí HandBrake jako „7 channels (FL+FR+FC+LFE+SL+SR+BC)“ (2.17.0-dev.1) – maska z názvů
HB_CHANNEL_BITS = {"FL": 0x1, "FR": 0x2, "FC": 0x4, "LFE": 0x8, "BL": 0x10, "BR": 0x20, "FLC": 0x40, "FRC": 0x80, "BC": 0x100,
                   "SL": 0x200, "SR": 0x400}
# Spuštěná verze HandBrakeCLI (2.17.0-dev.1): nastaví ji překladač podle binárky úlohy (i do root_item jako
# „_hbc_hb“), kontrola výsledku pak počítá kanály podle stejné verze. Neznámá = pravidla HandBrake 1.11.
_HB_RUN_VER = {"v": ""}


def hb_rules_ver(hb_version=None) -> str:
    """„1.12“ pro HandBrake 1.12 a novější, jinak „1.11“ (i neznámá verze – sada nástrojů do 2.16)."""
    vt = hb_version_tuple(hb_version if hb_version is not None else _HB_RUN_VER["v"])
    return "1.12" if (vt is not None and vt[:2] >= HB_112) else "1.11"


def hb_mixdown_name(mx, libhb_ver: str = "1.11") -> str:
    """Kanonický název mixdownu (mono … 5point1 … 7point1_sdds) z fronty GUI ({"ShortName"}, text) i z libhb JSON
    (číslo – podle verze, která JSON vytvořila); "" = automatický / žádný / neznámý."""
    if isinstance(mx, dict):
        mx = mx.get("ShortName") or mx.get("Id") or mx.get("Name")
    if isinstance(mx, bool) or mx is None:
        return ""
    s = str(mx).strip().lower()
    if re.fullmatch(r"-?\d+", s):
        order = HB_MIX_ORDER.get(libhb_ver) or HB_MIX_ORDER["1.11"]
        n = int(s)
        return order[n - 1] if 1 <= n <= len(order) else ""
    s = HB_MIX_ALIASES.get(s, s)
    return s if s in HB_MIX_CHANNELS else ""


def hb_mixdown_channels(mx, libhb_ver: str = "1.11") -> int:
    """Počet kanálů zadaného mixdownu HandBrake; 0 = automatický / žádný / neznámý."""
    return HB_MIX_CHANNELS.get(hb_mixdown_name(mx, libhb_ver), 0)


def hb_mixdown_cli(mx, libhb_ver: str = "1.11") -> str:
    """Mixdown pro HandBrakeCLI (--mixdown); "" = automatický / neznámý."""
    n = hb_mixdown_name(mx, libhb_ver)
    return HB_MIX_CLI_NAME.get(n, n)


def hb_source_layout_mask(scanned: dict, desc: str = "") -> int:
    """Rozložení kanálů zdrojové stopy (maska FFmpeg) z prohlídky HandBrake; 0 = neznámé."""
    sc = scanned if isinstance(scanned, dict) else {}
    for k in ("ChannelLayout", "ChannelLayoutName"):
        v = sc.get(k)
        if isinstance(v, int) and not isinstance(v, bool) and v > 0:
            return v
        if isinstance(v, str) and v.strip().lower() in HB_LAYOUT_MASKS:
            return HB_LAYOUT_MASKS[v.strip().lower()]
        mc_ = re.search(r"\(([A-Z]+(?:\+[A-Z]+)+)\)", v) if isinstance(v, str) else None
        if mc_ and all(x in HB_CHANNEL_BITS for x in mc_.group(1).split("+")):
            mask = 0
            for x in mc_.group(1).split("+"):
                mask |= HB_CHANNEL_BITS[x]
            return mask
    m = re.search(r"\b(\d\.\d) ch\b", str(desc or ""))
    return HB_LAYOUT_MASKS.get(HB_DESC_LAYOUTS.get(m.group(1), ""), 0) if m else 0


def _hb_mixdown_from_layout_ok(mix: str, lay: int) -> bool:
    """hb_mixdown_has_remix_support: jde mixdown ze zdroje s tímto rozložením vyrobit? (neznámé rozložení = ano)"""
    if not lay:
        return True
    has = lambda m: (lay & m) == m
    if mix == "7point1_sdds":
        return has(0x40) and has(0x80) and has(0x3)
    if mix == "7point1":
        return has(0x637)
    if mix == "6point1":
        return has(0x637) or has(0x707) or has(0x137)
    if mix == "5point1":
        return has(0x103) or has(0x603) or has(0x33) or has(0x7)
    if mix == "4point0":
        return has(0x107)
    if mix == "quad":
        return has(0x603) or has(0x33)
    if mix == "3point0":
        return has(0x7)
    if mix in ("dpl1", "dpl2"):
        return has(0x103) or has(0x603) or has(0x33) or (mix == "dpl1" and lay == 0x60000000)
    if mix == "stereo":
        return bin(lay).count("1") > 1
    if mix in ("left_only", "right_only"):
        return lay == 0x3
    return mix == "mono"


def hb_encoded_audio_channels(encoder, mixdown, scanned: dict = None, desc: str = "", hb_version=None,
                              libhb_ver: str = "1.11") -> int:
    """Kanály převáděné stopy, jak je HandBrake skutečně vyrobí (pravidla verze hb_version – jinak spuštěné, viz
    _HB_RUN_VER); 0 = nelze určit (automatický mixdown u neznámého enkodéru nebo zdroje). libhb_ver = číslování
    mixdownu, když je v úloze číslo (libhb JSON)."""
    rv = hb_rules_ver(hb_version)
    order = HB_MIX_ORDER[rv]
    enc = str((encoder.get("ShortName") if isinstance(encoder, dict) else encoder) or "").strip().lower()
    enc = HB_ENC_ALIASES.get(enc, enc)
    above = HB_ENC_MIXDOWNS_ABOVE_DPL2[rv].get(enc)
    lay = hb_source_layout_mask(scanned, desc)
    req = hb_mixdown_name(mixdown, libhb_ver)
    if req and req not in order:
        return 0                              # mixdown, který tahle verze HandBrake nezná (3.0 / 4.0 / quad v 1.11)
    if not req:
        if above is None or not lay:
            return 0
        req = HB_ENC_DEFAULT_MIXDOWN.get(enc, "7point1")
    best = ""
    for mix in order[:order.index(req) + 1]:  # hb_mixdown_get_best: vzestupně, poslední vyhovující
        if (above is None or mix in _HB_DPL2_AND_BELOW or mix in above) and _hb_mixdown_from_layout_ok(mix, lay):
            best = mix
    return HB_MIX_CHANNELS.get(best, 0)


# ------------------------------------------------------------------------------
# Fronty a úlohy z HandBrake 1.12 (2.17.0-dev.1)
# ------------------------------------------------------------------------------
# libhb JSON (export fronty pro CLI z GUI, fronta Linux GUI) má filtry jako čísla HB_FILTER_* (libhb/handbrake/common.h).
# HandBrake 1.12 přidal ADAPTER, DEBAND a BM3D a další čísla posunul (ořez a změna velikosti 20 → 23, VFR 11 → 12…).
# Verzi JSON nenese: pozná se podle filtru ořezu (je v každé úloze z GUI), zvukových filtrů a čísel mixdownu nad 10.
LIBHB_FILTER_NAMES = {
    "1.11": (None, "first", "adapter_vt", "detelecine", "comb_detect", "comb_detect_vt", "decomb", "yadif", "yadif_vt",
             "bwdif", "bwdif_vt", "vfr", "deblock", "hqdn3d", "nlmeans", "chroma_smooth", "chroma_smooth_vt", "rotate",
             "rotate_vt", "render_sub", "crop_scale", "crop_scale_vt", "lapsharp", "lapsharp_vt", "unsharp", "unsharp_vt",
             "grayscale", "grayscale_vt", "pad", "pad_vt", "colorspace", "format", "rpu", "avfilter"),
    "1.12": (None, "first", "adapter", "adapter_vt", "detelecine", "comb_detect", "comb_detect_vt", "decomb", "yadif",
             "yadif_vt", "bwdif", "bwdif_vt", "vfr", "deblock", "deband", "hqdn3d", "bm3d", "nlmeans", "chroma_smooth",
             "chroma_smooth_vt", "rotate", "rotate_vt", "render_sub", "crop_scale", "crop_scale_vt", "lapsharp",
             "lapsharp_vt", "unsharp", "unsharp_vt", "grayscale", "grayscale_vt", "pad", "pad_vt", "colorspace", "format",
             "rpu", "avfilter"),
}
# Zvukové filtry HandBrake 1.12 (HB_AUDIO_FILTER_*, od 10002): název ve frontě / v presetu → volba HandBrakeCLI
LIBHB_AUDIO_FILTER_IDS = {10002: "adeclick", 10003: "adeclip", 10004: "afftdn", 10005: "anlmdn", 10006: "agate",
                          10007: "acompressor", 10008: "alimiter", 10009: "dialoguenhance", 10010: "crossfeed",
                          10011: "stereowiden", 10012: "loudnorm"}
AUDIO_FILTER_CLI = {"adeclick": "--adeclick", "adeclip": "--adeclip", "afftdn": "--afftdn", "anlmdn": "--anlmeans",
                    "agate": "--agate", "acompressor": "--acompressor", "alimiter": "--alimiter",
                    "dialoguenhance": "--dialoguenhance", "crossfeed": "--crossfeed", "stereowiden": "--stereowiden",
                    "loudnorm": "--loudnorm"}
AUDIO_FILTER_TUNED = ("acompressor",)            # jen kompresor má i ladění (--acompressor-tune)
# Filtr libhb → volba HandBrakeCLI s vlastním nastavením „klíč=hodnota:…“ (libhb JSON bez nastavení GUI)
LIBHB_FILTER_CLI = {"detelecine": "--detelecine", "comb_detect": "--comb-detect", "decomb": "--decomb",
                    "yadif": "--deinterlace", "bwdif": "--bwdif", "deblock": "--deblock", "deband": "--deband",
                    "hqdn3d": "--hqdn3d", "bm3d": "--bm3d", "nlmeans": "--nlmeans", "chroma_smooth": "--chroma-smooth",
                    "lapsharp": "--lapsharp", "unsharp": "--unsharp", "colorspace": "--colorspace"}
HB_ONLY_112_FILTERS = ("deband", "bm3d")
HB_ENC_112 = ("nvenc_h264_10bit", "qsv_vp9", "qsv_vp9_10bit")   # video kodéry, které HandBrake do 1.11 nezná
# Kompresor zvuku: HandBrakeCLI 1.12 vlastní nastavení kompresoru nepřijme (test.c předá libhb předvolbu NULL místo
# „custom“ → „Invalid audio filter settings“ a stopu převede bez kompresoru s návratovým kódem 0). Nastavení, které je
# rozepsanou předvolbou (libhb JSON, „Custom“ se stejnými hodnotami), se proto pošle jako předvolba a ladění –
# libhb/param.c generate_acompressor_settings. Jiné vlastní nastavení → chyba úlohy (AcompCustomUnsupported).
ACOMPRESSOR_PRESETS = {
    ("nightmode", "none"): "level_in=1:mode=0:threshold=0.063:ratio=4:attack=10:release=200:makeup=2.2:knee=2.82843:link=0:detection=1:level_sc=1:mix=1",
    ("light", "none"): "level_in=1:mode=0:threshold=0.177:ratio=1.5:attack=20:release=250:makeup=1:knee=2.82843:link=0:detection=1:level_sc=1:mix=1",
    ("moderate", "none"): "level_in=1:mode=0:threshold=0.125:ratio=3:attack=20:release=250:makeup=1.41:knee=2.82843:link=0:detection=1:level_sc=1:mix=1",
    ("strong", "none"): "level_in=1:mode=0:threshold=0.063:ratio=4:attack=10:release=250:makeup=1:knee=2.82843:link=0:detection=1:level_sc=1:mix=1",
    ("default", "none"): "level_in=1:mode=0:threshold=0.125:ratio=2:attack=20:release=250:makeup=1:knee=2.82843:link=0:detection=1:level_sc=1:mix=1",
    ("light", "voice"): "level_in=1:mode=0:threshold=0.125:ratio=2:attack=10:release=200:makeup=1.41:knee=2:link=0:detection=1:level_sc=1:mix=1",
    ("moderate", "voice"): "level_in=1:mode=0:threshold=0.089:ratio=3:attack=7:release=180:makeup=2:knee=2:link=0:detection=1:level_sc=1:mix=1",
    ("strong", "voice"): "level_in=1:mode=0:threshold=0.063:ratio=4:attack=5:release=150:makeup=1.41:knee=1.5:link=0:detection=1:level_sc=1:mix=1",
    ("default", "voice"): "level_in=1:mode=0:threshold=0.1:ratio=2.5:attack=8:release=180:makeup=1.7:knee=2:link=0:detection=1:level_sc=1:mix=1",
    ("light", "music"): "level_in=1:mode=0:threshold=0.25:ratio=1.5:attack=30:release=300:makeup=1:knee=4:link=0:detection=1:level_sc=1:mix=1",
    ("moderate", "music"): "level_in=1:mode=0:threshold=0.177:ratio=2:attack=25:release=300:makeup=1.2:knee=4:link=0:detection=1:level_sc=1:mix=1",
    ("strong", "music"): "level_in=1:mode=0:threshold=0.125:ratio=2.5:attack=20:release=250:makeup=1:knee=4:link=0:detection=1:level_sc=1:mix=1",
    ("default", "music"): "level_in=1:mode=0:threshold=0.177:ratio=1.75:attack=27:release=300:makeup=1.1:knee=4:link=0:detection=1:level_sc=1:mix=1",
}


class AcompCustomUnsupported(ValueError):
    """Vlastní nastavení kompresoru zvuku, které HandBrakeCLI 1.12 neumí předat (viz ACOMPRESSOR_PRESETS)."""

    def __str__(self):
        try:
            return T("w_acomp_custom")
        except Exception:                      # noqa: BLE001
            return "HandBrakeCLI cannot take custom audio compressor settings"


def _settings_floats(txt: str) -> dict:
    out = {}
    for part in str(txt or "").split(":"):
        k, _, v = part.partition("=")
        try:
            out[k.strip()] = float(v)
        except ValueError:
            out[k.strip()] = v.strip()
    return out


def acompressor_preset_of(custom: str):
    """(předvolba, ladění) kompresoru, jehož rozepsané nastavení je custom; None = jiné nastavení."""
    want = _settings_floats(custom)
    for key, txt in ACOMPRESSOR_PRESETS.items():
        if _settings_floats(txt) == want:
            return key
    return None
# Filtry v novém tvaru fronty Windows GUI 1.12 (Task.VideoFilters: HandBrakeFilterChoice.ShortName jako
# HandBrakeFilterHelpers.GetHandBrakeFilters) – číslo FilterId je už podle HandBrake 1.12
GUI_FILTER_NAMES = {"combdetect": "comb_detect", "chromasmooth": "chroma_smooth", "colourspace": "colorspace"}
DN_BM3D = 3                                       # Denoise = 3: BM3D (GUI do 1.11 znalo jen 0 / 1 hqdn3d / 2 nlmeans)


class HbTooOld(ValueError):
    """Úloha potřebuje novější HandBrake, než má worker (filtr nebo mixdown z HandBrake 1.12). need = seznam
    z job_needs_hb112, do Manageru jde jako error_detail (kód ERR_HB_OLD); text výjimky je věta do logu workeru."""

    def __init__(self, need, hb_version: str = ""):
        self.need = [str(x) for x in (need or [])]
        self.hb_version = str(hb_version or "")
        super().__init__(", ".join(self.need))

    def __str__(self):
        names = {"bm3d": "BM3D", "deband": "Deband", "audio_filters": "audio filters"}
        what = ", ".join(names.get(x, x.replace("mixdown:", "mixdown ").replace("encoder:", "")) for x in self.need)
        try:
            return T("w_hb_old_detail", self.hb_version or "?", what)
        except Exception:                      # noqa: BLE001 – text výjimky nesmí spadnout
            return f"HandBrake {self.hb_version or '?'}: {what} needs HandBrake 1.12"


def _flt_list(node) -> list:
    f = node.get("Filters") if isinstance(node, dict) and isinstance(node.get("Filters"), dict) else {}
    return [x for x in (f.get("FilterList") or []) if isinstance(x, dict)]


def libhb_json_version(job_node: dict, root_item: dict = None, hb_version=None) -> str:
    """Číslování libhb JSON: „1.11“ nebo „1.12“. Manager ho při importu zapíše do HBCluster.libhb; jinak podle filtru
    ořezu (CROP_SCALE 20/21 = 1.11, 23/24 = 1.12), zvukových filtrů a mixdownu; nakonec podle spuštěného HandBrake."""
    r = root_item if isinstance(root_item, dict) else {}
    hbc = r.get("HBCluster") if isinstance(r.get("HBCluster"), dict) else {}
    v = str(hbc.get("libhb") or "")
    if v in HB_MIX_ORDER:
        return v
    jn = job_node if isinstance(job_node, dict) else {}
    for f in _flt_list(jn):
        st = f.get("Settings") if isinstance(f.get("Settings"), dict) else {}
        if any(str(k).startswith("crop-") for k in st):
            try:
                fid = int(f.get("ID"))
            except (TypeError, ValueError):
                continue
            if fid in (20, 21):
                return "1.11"
            if fid in (23, 24):
                return "1.12"
    aud = jn.get("Audio") if isinstance(jn.get("Audio"), dict) else {}
    for a in (aud.get("AudioList") or []):
        if not isinstance(a, dict):
            continue
        if a.get("FilterList"):
            return "1.12"
        try:
            if int(a.get("Mixdown")) > 10:
                return "1.12"
        except (TypeError, ValueError):
            pass
    return hb_rules_ver(hb_version)


def libhb_filter_name(fid, ver: str = "1.11") -> str:
    try:
        i = int(fid)
    except (TypeError, ValueError):
        return ""
    names = LIBHB_FILTER_NAMES.get(ver) or LIBHB_FILTER_NAMES["1.11"]
    return (names[i] or "") if 0 <= i < len(names) else ""


def libhb_filters_by_name(job_node: dict, ver: str) -> dict:
    """Filtry libhb JSON podle názvu: {"crop_scale": {nastavení}, "vfr": {…}, …} (první výskyt)."""
    out = {}
    for f in _flt_list(job_node):
        n = libhb_filter_name(f.get("ID"), ver)
        if n and n not in out:
            out[n] = f.get("Settings") if isinstance(f.get("Settings"), dict) else {}
    return out


def filter_settings_text(st) -> str:
    """Nastavení filtru libhb ({"mode": 7, …}) jako vlastní nastavení HandBrakeCLI „mode=7:…“."""
    if isinstance(st, str):
        return st.strip()
    if not isinstance(st, dict):
        return ""
    parts = []
    for k, v in st.items():
        if isinstance(v, bool):
            v = 1 if v else 0
        parts.append(f"{k}={v}")
    return ":".join(parts)


def _gui_key(v, field="Key") -> str:
    if isinstance(v, dict):
        v = v.get(field) or v.get("Key") or v.get("ShortName") or ""
    return str(v or "").strip().lower()


def _gui_obj(v, field: str = "Key") -> dict:
    k = _gui_key(v)
    disp = (v.get("DisplayName") if isinstance(v, dict) else "") or k.capitalize()
    return {"DisplayName": disp, field: k}


def gui_filter_short_name(f: dict) -> str:
    """Název filtru z položky Task.VideoFilters / AudioFilters fronty Windows GUI 1.12 (nebo kompaktní položky HB Clusteru)."""
    if not isinstance(f, dict):
        return ""
    ch = f.get("HandBrakeFilterChoice") if isinstance(f.get("HandBrakeFilterChoice"), dict) else {}
    n = str(ch.get("ShortName") or f.get("ShortName") or f.get("Name") or "").strip().lower()
    if not n:
        try:
            fid = int(f.get("FilterId") if f.get("FilterId") is not None else ch.get("FilterId"))
        except (TypeError, ValueError):
            fid = 0
        n = LIBHB_AUDIO_FILTER_IDS.get(fid) or libhb_filter_name(fid, "1.12")
    return GUI_FILTER_NAMES.get(n, n)


def gui_task_video_filters_to_fields(task: dict) -> dict:
    """Fronta Windows GUI 1.12: filtry jsou seznam Task.VideoFilters (jeden filtr z každé skupiny). Převede je na pole
    úlohy, jak je zná zbytek HB Clusteru (formát GUI do 1.11): DeinterlaceFilter, Denoise (3 = BM3D), DeblockPreset…
    a nové DebandPreset / CustomDeband. Seznam z úlohy zmizí. Úlohu bez VideoFilters vrátí beze změny."""
    t = task if isinstance(task, dict) else {}
    vf = t.get("VideoFilters")
    if not isinstance(vf, list):
        return t
    off = lambda: {"DisplayName": "Off", "Key": "off"}
    t.update({"DeinterlaceFilter": 0, "CombDetect": 0, "Detelecine": 0, "Denoise": 0, "Sharpen": 0, "Grayscale": False,
              "DeblockPreset": off(), "ChromaSmooth": off(), "Colourspace": off(), "DebandPreset": off()})
    for k in ("DeinterlacePreset", "DenoisePreset", "DenoiseTune", "SharpenPreset", "SharpenTune", "DeblockTune",
              "ChromaSmoothTune"):
        t.pop(k, None)
    for k in ("CustomDeinterlaceSettings", "CustomCombDetect", "CustomDetelecine", "CustomDenoise", "SharpenCustom",
              "CustomDeblock", "CustomColourspace", "CustomChromaSmooth", "CustomDeband"):
        t[k] = ""
    for f in vf:
        n = gui_filter_short_name(f)
        pk, tk = _gui_key(f.get("Preset")), _gui_key(f.get("Tune"))
        cust = str(f.get("CustomOptions") or "").strip()
        if not n or pk == "off":
            continue
        if n in ("decomb", "yadif", "bwdif"):
            t["DeinterlaceFilter"] = {"yadif": 1, "decomb": 2, "bwdif": 3}[n]
            t["DeinterlacePreset"] = {"DisplayName": _gui_obj(f.get("Preset"))["DisplayName"], "ShortName": pk or "default"}
            t["CustomDeinterlaceSettings"] = cust
        elif n == "comb_detect":
            t["CombDetect"] = {"custom": 1, "default": 2, "permissive": 3, "fast": 4}.get(pk, 2)
            t["CustomCombDetect"] = cust
        elif n == "detelecine":
            t["Detelecine"] = 1 if pk == "custom" else 2
            t["CustomDetelecine"] = cust
        elif n in ("hqdn3d", "nlmeans", "bm3d"):
            t["Denoise"] = {"hqdn3d": 1, "nlmeans": 2, "bm3d": DN_BM3D}[n]
            t["DenoisePreset"] = {"DisplayName": _gui_obj(f.get("Preset"))["DisplayName"], "ShortName": pk or "medium"}
            if n == "nlmeans":
                t["DenoiseTune"] = {"DisplayName": _gui_obj(f.get("Tune"))["DisplayName"], "ShortName": tk or "none"}
            t["CustomDenoise"] = cust
        elif n in ("unsharp", "lapsharp"):
            t["Sharpen"] = 1 if n == "unsharp" else 2
            t["SharpenPreset"] = _gui_obj(f.get("Preset"))
            t["SharpenTune"] = _gui_obj(f.get("Tune")) if tk else {"DisplayName": "None", "Key": "none"}
            t["SharpenCustom"] = cust
        elif n == "deblock":
            t["DeblockPreset"] = _gui_obj(f.get("Preset"))
            if tk:
                t["DeblockTune"] = _gui_obj(f.get("Tune"))
            t["CustomDeblock"] = cust
        elif n == "deband":
            t["DebandPreset"] = _gui_obj(f.get("Preset"))
            t["CustomDeband"] = cust
        elif n == "chroma_smooth":
            t["ChromaSmooth"] = _gui_obj(f.get("Preset"))
            t["ChromaSmoothTune"] = _gui_obj(f.get("Tune")) if tk else {"DisplayName": "None", "Key": "none"}
            t["CustomChromaSmooth"] = cust
        elif n == "colorspace":
            t["Colourspace"] = _gui_obj(f.get("Preset"))
            t["CustomColourspace"] = cust
        elif n == "grayscale":
            t["Grayscale"] = True
    t.pop("VideoFilters", None)
    return t


def compact_audio_filters(lst) -> list:
    """Zvukové filtry stopy jako krátký seznam [{"Name", "Preset", "Tune", "Custom"}] – z fronty Windows GUI 1.12
    (AudioTrack.AudioFilters), z presetu (AudioFilterList) i z vlastního tvaru HB Clusteru. Neznámé filtry vynechá."""
    out = []
    for f in (lst if isinstance(lst, list) else []):
        if not isinstance(f, dict):
            continue
        if "AudioFilterName" in f:
            n = str(f.get("AudioFilterName") or "").strip().lower()
            pk, tk, cust = (str(f.get("AudioFilterPreset") or "").strip().lower(),
                            str(f.get("AudioFilterTune") or "").strip().lower(), str(f.get("AudioFilterCustom") or "").strip())
        else:
            n = gui_filter_short_name(f)
            pk = _gui_key(f.get("Preset")) if not isinstance(f.get("Preset"), str) else f["Preset"].strip().lower()
            tk = _gui_key(f.get("Tune")) if not isinstance(f.get("Tune"), str) else f["Tune"].strip().lower()
            cust = str(f.get("Custom") if f.get("Custom") is not None else (f.get("CustomOptions") or "")).strip()
        if n not in AUDIO_FILTER_CLI or not pk or pk == "off" or (pk == "custom" and not cust):
            continue
        if any(x["Name"] == n for x in out):
            continue
        out.append({"Name": n, "Preset": pk, "Tune": tk if (n in AUDIO_FILTER_TUNED and tk not in ("", "none")) else "",
                    "Custom": cust if pk == "custom" else ""})
    return out


def libhb_audio_filters(track: dict) -> list:
    """Zvukové filtry stopy libhb JSON (FilterList [{ID 1000x, Settings}]) jako krátký seznam s vlastním nastavením."""
    out = []
    for f in (track.get("FilterList") if isinstance(track, dict) and isinstance(track.get("FilterList"), list) else []):
        if not isinstance(f, dict):
            continue
        try:
            n = LIBHB_AUDIO_FILTER_IDS.get(int(f.get("ID")), "")
        except (TypeError, ValueError):
            n = ""
        txt = filter_settings_text(f.get("Settings"))
        if n and txt and not any(x["Name"] == n for x in out):
            out.append({"Name": n, "Preset": "custom", "Tune": "", "Custom": txt})
    return out


def audio_filters_cli(per_track: list) -> list:
    """Volby HandBrakeCLI pro zvukové filtry: --loudnorm=default,,custom… – jedna hodnota na výstupní stopu (prázdná =
    stopa bez filtru), u kompresoru i ladění. HandBrakeCLI jedinou hodnotu použije pro všechny stopy, proto se u víc
    stop vždy vypíšou všechny (i prázdné)."""
    n = len(per_track or [])
    names = []
    for lst in (per_track or []):
        for f in (lst or []):
            if f["Name"] not in names:
                names.append(f["Name"])
    out = []
    for name in [k for k in AUDIO_FILTER_CLI if k in names]:
        vals, tunes = [], []
        for lst in per_track:
            f = next((x for x in (lst or []) if x["Name"] == name), None)
            if f and name == "acompressor" and f["Preset"] == "custom":
                pt = acompressor_preset_of(f["Custom"])
                if pt is None:
                    raise AcompCustomUnsupported(f["Custom"])
                f = dict(f, Preset=pt[0], Tune="" if pt[1] == "none" else pt[1], Custom="")
            vals.append("" if not f else hb_cli_list_item(f["Custom"] if f["Preset"] == "custom" else f["Preset"]))
            tunes.append("" if not f else f.get("Tune") or "")
        if n < 1:
            continue
        out.append(f"{AUDIO_FILTER_CLI[name]}={','.join(vals)}")
        if name in AUDIO_FILTER_TUNED and any(tunes):
            out.append(f"{AUDIO_FILTER_CLI[name]}-tune={','.join(tunes)}")
    return out


def job_needs_hb112(job_node: dict, root_item: dict = None) -> list:
    """Co z úlohy umí jen HandBrake 1.12 a novější: ["bm3d", "deband", "audio_filters", "mixdown:quad"…]; [] = nic."""
    jn = job_node if isinstance(job_node, dict) else {}
    need = []
    vf = jn.get("VideoFilters")
    if isinstance(vf, list):
        for f in vf:
            n = gui_filter_short_name(f)
            if n in HB_ONLY_112_FILTERS and _gui_key(f.get("Preset")) != "off" and n not in need:
                need.append(n)
    if _int_or(jn.get("Denoise"), 0) == DN_BM3D and "bm3d" not in need:
        need.append("bm3d")
    if _gui_key(jn.get("DebandPreset")) not in ("", "off") and "deband" not in need:
        need.append("deband")
    ver = None
    for f in _flt_list(jn):
        if ver is None:
            ver = libhb_json_version(jn, root_item)
        n = libhb_filter_name(f.get("ID"), ver)
        if n in HB_ONLY_112_FILTERS and n not in need:
            need.append(n)
    venc = jn.get("VideoEncoder")
    if venc is None and isinstance(jn.get("Video"), dict):
        venc = jn["Video"].get("Encoder")             # libhb JSON
    venc = _gui_key(venc, "ShortName")
    if venc in HB_ENC_112:
        need.append("encoder:" + venc)
    tracks = jn.get("AudioTracks")
    lv = "1.11"
    if not isinstance(tracks, list):
        tracks = (jn.get("Audio") or {}).get("AudioList") if isinstance(jn.get("Audio"), dict) else []
        lv = ver or libhb_json_version(jn, root_item)
    for t in (tracks or []):
        if not isinstance(t, dict):
            continue
        if (compact_audio_filters(t.get("AudioFilters")) or libhb_audio_filters(t)) and "audio_filters" not in need:
            need.append("audio_filters")
        m = hb_mixdown_name(t.get("MixDown") if t.get("MixDown") is not None else t.get("Mixdown"), lv)
        if m in HB_MIX_NEW_112 and ("mixdown:" + m) not in need:
            need.append("mixdown:" + m)
    return need


def _int_or(v, d=0) -> int:
    try:
        return int(v)
    except (TypeError, ValueError):
        return d


# Auto Passthru (2.15.0-dev.19) jako HandBrake 1.11 (libhb/common.c hb_autopassthru_get_encoder): stopa se zkopíruje jen tehdy,
# když je její kodek v seznamu povolených (GUI „Passthru Behaviour“ = AudioPassthruOptions / libhb Audio.CopyMask) a kontejner
# ho unese; jinak ji převede záložní enkodér. Bity HB_ACODEC_*; LPCM z Blu-ray (0x1000) HandBrake zkopírovat neumí.
HB_COPY_MASK_BITS = {"aac": 0x10000, "ac3": 0x800, "eac3": 0x1000000, "truehd": 0x2000000, "dts": 0x2000, "dtshd": 0x40000,
                     "mp2": 0x8000000, "mp3": 0x80000, "flac": 0x100000, "opus": 0x4000000, "vorbis": 0x400, "alac": 0x80,
                     "pcm": 0x10000000}
HB_PASSTHRU_NOT_IN_MP4 = ("mp2", "vorbis")


def hb_autopassthru_family(scanned: dict, src_fam: str, copy_fams, mp4: bool = False) -> str:
    """Rodina kodeku, kterou Auto Passthru zkopíruje; '' = kopie nejde a stopu převede záložní enkodér."""
    fams = {str(x).strip().lower() for x in (copy_fams or ()) if str(x).strip()}
    v = scanned.get("Codec") if isinstance(scanned, dict) else None
    if isinstance(v, str) and v.strip().isdigit():
        v = int(v.strip())
    if isinstance(v, int) and not isinstance(v, bool) and v > 0:
        mask = 0
        for f in fams:
            mask |= HB_COPY_MASK_BITS.get(f, 0)
        hit = v & mask & ~0x40000000
        fam = _hb_acodec_family(hit) if hit else ""
    else:
        fam = src_fam if src_fam in fams else ""
    if fam and mp4 and fam in HB_PASSTHRU_NOT_IN_MP4:
        return ""
    return fam


def _job_audio_fallback_raw(job_node: dict) -> str:
    """Záložní enkodér úlohy tak, jak ho dostane HandBrake: GUI Task.AudioFallbackEncoder, libhb Audio.FallbackEncoder.
    '' = úloha ho neuvádí (HandBrakeCLI použije svůj výchozí), 'none' = žádný (stopu, kterou nejde zkopírovat, HandBrake zahodí)."""
    if not isinstance(job_node, dict):
        return ""
    fb = job_node.get("AudioFallbackEncoder")
    if fb is None and isinstance(job_node.get("Audio"), dict):
        fb = job_node["Audio"].get("FallbackEncoder")
    s = str((fb.get("ShortName") if isinstance(fb, dict) else fb) or "").strip().lower()
    return "none" if s in ("none", "null") else s


def verify_output_stream_contract(mkv_path: str, job_node: dict, root_item: dict = None, ffprobe_bin: str = None, auto_clean_empty_subs: bool = True,
                                  burn_in_respected: bool = False, dts_hd_mode: str = "keep_both", premux_used: bool = False,
                                  lpcm_tracks: list = None, hb_version: str = None, predicted: tuple = None):
    """predicted = (zvuk, titulky), které teprve vzniknou (premux_tracks_problem) – soubor se nečte.
    burn_in_respected (R1): vypálené titulky ve výstupu jako stopa nejsou – nepočítají se do očekávaných.
    dts_hd_mode: 'merge' vynechává nadbytečné DTS jádro, pokud úloha současně obsahuje DTS-HD MA téhož jazyka.
    premux_used: výstup vznikl z Pre-Mux zdroje – nepodporovaný passthru tam řeší Pre-Mux (např. DTS jádro), ne záložní enkodér.
    lpcm_tracks: stopy, které přimuxoval postprocesing ze zdroje (detect_lpcm_audio_tracks_in_source) – čeká se jejich kodek, ne HandBrake."""
    fp_b = ffprobe_bin or shutil.which("ffprobe") or shutil.which("ffprobe.exe")
    if predicted is None and (not fp_b or not mkv_path or not os.path.isfile(mkv_path)):
        return True, STREAM_AUDIT_SKIPPED

    r_it = root_item if isinstance(root_item, dict) else {}
    t_meta = r_it.get("Title") if isinstance(r_it.get("Title"), dict) else {}
    s_info = r_it.get("SourceTitleInfo") if isinstance(r_it.get("SourceTitleInfo"), dict) else {}
    t_alist = t_meta.get("AudioList") or s_info.get("AudioTracks") or []
    t_slist = t_meta.get("SubtitleList") or s_info.get("Subtitles") or []

    raw_a = job_node.get("AudioTracks")
    is_libhb_a = not isinstance(raw_a, list)
    if is_libhb_a:
        raw_a = (job_node.get("Audio") or {}).get("AudioList") if isinstance(job_node.get("Audio"), dict) else []

    merge_dts = str(dts_hd_mode or "keep_both").strip().lower() == "merge"
    redundant_dts_idxs = find_redundant_dts_core_indices(job_node, r_it) if merge_dts else set()
    gui_fb_enc = gui_audio_fallback_encoder(job_node)
    fb_raw = _job_audio_fallback_raw(job_node)
    # verze HandBrake, která převáděla (zapsal ji překladač do root_item), jinak naposledy spuštěná (2.17.0-dev.1)
    run_hb = hb_version if hb_version is not None else (str(r_it.get("_hbc_hb") or "") or None)
    lv_a = libhb_json_version(job_node, r_it, run_hb) if is_libhb_a else "1.11"
    out_mp4 = output_media_ext(mkv_path) in (".mp4", ".m4v")
    copy_fams = [x for x in audio_copy_mask_from_job(job_node).split(",") if x]
    lpcm_fam = {}
    for lp in (lpcm_tracks or []):
        if isinstance(lp, dict) and lp.get("hb_audio_idx") is not None and not lp.get("hole"):    # „hole“ = kopie jako z HandBrake
            lpcm_fam[int(lp["hb_audio_idx"])] = "dts" if str(lp.get("bsf") or "") == "dca_core" else "pcm"

    exp_audio = []
    first_audio_lang = ""
    for idx, t in enumerate(raw_a or []):
        if not isinstance(t, dict):
            continue
        sc = t.get("ScannedTrack") or t.get("SourceTrack") or {}
        tr = t.get("Track")
        if tr is not None and is_libhb_a and "ScannedTrack" not in t and "SourceTrack" not in t:
            if 0 <= int(tr) < len(t_alist) and isinstance(t_alist[int(tr)], dict):
                sc = t_alist[int(tr)]

        desc = str(sc.get("Description") or sc.get("Name") or t.get("Name") or "")
        lg_code = str(sc.get("LanguageCode") or sc.get("Language") or "")
        lg_grp = _norm_lang_group(lg_code, desc)
        if not first_audio_lang:
            first_audio_lang = lg_grp        # Foreign Audio Scan hledá titulky v jazyce první zvukové stopy (libhb/hb.c)
        if idx in redundant_dts_idxs:
            continue
        src_fam = _norm_codec_family(sc.get("Codec") or sc.get("Format") or "", desc)

        eo = t.get("Encoder")
        es = str(eo.get("ShortName") if isinstance(eo, dict) else (eo or "copy")).lower().strip()
        is_p = ("copy" in es or "pass" in es)
        if idx in lpcm_fam:
            # stopu přimuxoval postprocesing ze zdroje (LPCM 1:1, u Pre-Mux jádro DTS), ne HandBrake (2.15.0-dev.19)
            exp_audio.append({"lang_grp": lg_grp, "out_family": lpcm_fam[idx],
                              "channels": 0 if lpcm_fam[idx] == "dts" else (6 if "5.1" in desc else (8 if "7.1" in desc else (2 if "2.0" in desc else 0))),
                              "desc": desc, "is_passthru": True})
            continue
        if is_p and not is_libhb_a and not premux_used and _gui_passthru_needs_fallback(t, sc):
            if not gui_fb_enc:
                continue                     # Windows GUI dá stopě enkodér „None“ → HandBrake ji zahodí
            es = gui_fb_enc.lower()          # stejně jako překladač (build_hb_cmd_from_windows_json) a Windows GUI
            is_p = ("copy" in es or "pass" in es)
        if is_p and not premux_used and _passthru_target_family(es, "") == "":
            # Auto Passthru (2.15.0-dev.19): zkopíruje se jen povolený kodek, který kontejner unese – jinak záložní enkodér
            if not hb_autopassthru_family(sc, src_fam, copy_fams, out_mp4):
                if fb_raw == "none":
                    continue                 # bez záložního enkodéru HandBrake stopu zahodí
                if not fb_raw:
                    exp_audio.append({"lang_grp": lg_grp, "out_family": "", "channels": 0, "desc": desc, "is_passthru": False})
                    continue                 # záložní enkodér neznámý (výchozí HandBrakeCLI) – jen jazyk a počet stop
                es = "av_aac" if (out_mp4 and _norm_codec_family(fb_raw, "") == "vorbis") else fb_raw
                is_p = ("copy" in es or "pass" in es)
        if is_p:
            out_fam = _passthru_target_family(es, src_fam)
        else:
            out_fam = _norm_codec_family(es, "")

        mx = t.get("MixDown") or t.get("Mixdown")
        mx_n = hb_mixdown_name(mx, lv_a)
        # Převáděná stopa (2.15.0-dev.18): kanály jako v HandBrake – zvolený mixdown (u automatického výchozí podle enkodéru),
        # jen co enkodér umí a co jde ze zdroje vyrobit; 7.1 převedené na AAC stereo má 2 kanály. Popis zdroje u passthru.
        # Pravidla podle verze HandBrake, která převáděla (2.17.0-dev.1: AAC v 1.12 umí 6.1 a 7.1, nové mixdowny).
        ch_exp = 0 if is_p else hb_encoded_audio_channels(es, mx, sc, desc, hb_version=run_hb, libhb_ver=lv_a)
        if not ch_exp:
            ch_exp = 6 if ("5.1" in desc or mx_n == "5point1") else (8 if ("7.1" in desc or mx_n in ("7point1", "7point1_sdds")) else (2 if ("2.0" in desc or mx_n == "stereo") else 0))

        exp_audio.append({
            "lang_grp": lg_grp,
            "out_family": out_fam,
            "channels": ch_exp,
            "desc": desc,
            "is_passthru": is_p,
            # DTS-HD MA ve streamu bez značení Blu-ray (např. .m2ts z FFmpeg) hlásí HandBrake jako DTS a „DTS Passthru“ pak
            # zkopíruje celý DTS-HD MA. U Blu-ray je jádro samostatná stopa s popisem „DTS“ (2.15.0-dev.19).
            "hd_ok": bool(is_p and out_fam == "dts" and src_fam == "dts" and "dts-hd" in desc.lower())
        })

    keep_one_burned_subtitle(job_node)
    raw_s = job_node.get("SubtitleTracks")
    is_libhb_s = not isinstance(raw_s, list)
    if is_libhb_s:
        raw_s = (job_node.get("Subtitle") or {}).get("SubtitleList") if isinstance(job_node.get("Subtitle"), dict) else []

    exp_subs = []
    srch = (job_node.get("Subtitle") or {}).get("Search") if isinstance(job_node.get("Subtitle"), dict) else None
    fas_lang_ok = bool(isinstance(srch, dict) and srch.get("Enable") and not (burn_in_respected and srch.get("Burn")))
    for t in (raw_s or []):
        if not isinstance(t, dict) or (burn_in_respected and subtitle_is_burned(t)):
            continue
        sc = t.get("SourceTrack") or t.get("ScannedTrack") or {}
        tr = t.get("Track")
        # Externí SRT/SSA (2.15.0-dev.19: dřív než Foreign Audio Scan a s jazykem jako v překladači – SrtLangCode);
        # chybějící soubor nelze přibalit
        imp = t.get("Import") if isinstance(t.get("Import"), dict) else None
        if t.get("SubtitleType") in (7, 8) or t.get("SrtPath") or imp:
            ext_p = str(t.get("SrtPath") or (imp.get("Filename") if imp else "") or "").strip()
            if not (ext_p and os.path.isfile(ext_p)):
                continue
            ext_lg = str(t.get("SrtLangCode") or t.get("LanguageCode") or (imp.get("Language") if imp else "") or "und")
            exp_subs.append({"lang_grp": _norm_lang_group(ext_lg, ""), "forced": bool(t.get("Forced"))})
            continue
        # Foreign Audio Scan nemusí najít žádnou cizojazyčnou stopu; když najde, je v jazyce první zvukové stopy (2.15.0-dev.19)
        if sc.get("IsFakeForeignAudioScanTrack") or (not is_libhb_s and (tr == 0 or (tr is None and sc.get("TrackNumber") == 0))):
            fas_lang_ok = True
            continue
        if tr is not None and is_libhb_s and "SourceTrack" not in t and "ScannedTrack" not in t:
            if 0 <= int(tr) < len(t_slist) and isinstance(t_slist[int(tr)], dict):
                sc = t_slist[int(tr)]
        desc = str(sc.get("Name") or sc.get("Language") or t.get("Name") or "")
        lg_code = str(sc.get("LanguageCode") or sc.get("Language") or "")
        exp_subs.append({
            "lang_grp": _norm_lang_group(lg_code, desc),
            "forced": bool(t.get("Forced"))
        })

    try:
        rc, d = 0, {}
        if predicted is None:
            cmd = [
                fp_b, "-v", "error",
                "-show_entries", "format=duration:stream=index,codec_type,codec_name,profile,channels:stream_tags=language,title",
                "-of", "json", mkv_path
            ]
            rc, d = ffprobe_streams_json(cmd, 25)
        if rc != 0:
            return False, f"ffprobe failed on output (rc={rc})"
        streams = d.get("streams") or []
        out_dur = float((d.get("format") or {}).get("duration") or 0.0)
        exp_dur = extract_job_duration_seconds(job_node, r_it)

        is_partial_range, _ = is_job_partial_range(job_node, r_it)
        rng_sec, rng_exact = job_range_from_manager(r_it)
        if is_partial_range and rng_exact and rng_sec > 0:
            # Úloha jen na část filmu (2.14): délku výstupu porovnat s délkou té části (dřív se u částí nekontrolovala)
            exp_dur, is_partial_range = rng_sec, False

        if not is_partial_range and exp_dur > 600.0 and out_dur > 0.0 and out_dur < exp_dur * 0.85:
            return False, f"Output duration ({out_dur:.0f}s) is much shorter than expected ({exp_dur:.0f}s)!"

        act_audio, act_subs = predicted or ([], [])
        for st in streams:
            ct = st.get("codec_type")
            tgs = st.get("tags") or {}
            lg = str(tgs.get("language") or "und")
            title = str(tgs.get("title") or "")
            cn = str(st.get("codec_name") or "")
            prof = str(st.get("profile") or "")
            fam = _norm_codec_family(cn, prof)
            ch = int(st.get("channels") or 0)
            if ct == "audio":
                act_audio.append({"lang_grp": _norm_lang_group(lg, title), "raw_lang": lg, "family": fam, "channels": ch})
            elif ct == "subtitle":
                act_subs.append({"lang_grp": _norm_lang_group(lg, title), "raw_lang": lg, "family": fam})

        if len(act_audio) < len(exp_audio):
            rem_dtshd = {}
            rem_truehd = {}
            for x in exp_audio:
                if x["out_family"] == "dtshd":
                    rem_dtshd[x["lang_grp"]] = rem_dtshd.get(x["lang_grp"], 0) + 1
                elif x["out_family"] == "truehd":
                    rem_truehd[x["lang_grp"]] = rem_truehd.get(x["lang_grp"], 0) + 1
            max_skips = len(exp_audio) - len(act_audio)
            skipped = 0
            dedup_exp = []
            for ea in exp_audio:
                lg_e = ea["lang_grp"]
                cur_pos = len(dedup_exp)
                cur_act = act_audio[cur_pos] if cur_pos < len(act_audio) else None
                same_core_present = bool(
                    cur_act
                    and cur_act["family"] == ea["out_family"]
                    and (lg_e == "und" or cur_act["lang_grp"] == "und" or cur_act["lang_grp"] == lg_e)
                    and (ea["channels"] == 0 or cur_act["channels"] == 0 or cur_act["channels"] == ea["channels"])
                )
                if (
                    skipped < max_skips
                    and not same_core_present
                    and ea["out_family"] == "dts"
                    and ea.get("is_passthru")
                    and rem_dtshd.get(lg_e, 0) > 0
                ):
                    rem_dtshd[lg_e] -= 1
                    skipped += 1
                    continue
                if (
                    skipped < max_skips
                    and not same_core_present
                    and ea["out_family"] == "ac3"
                    and ea.get("is_passthru")
                    and rem_truehd.get(lg_e, 0) > 0
                    and ("448 kbps" not in str(ea.get("desc") or "").lower())
                ):
                    rem_truehd[lg_e] -= 1
                    skipped += 1
                    continue
                dedup_exp.append(ea)
            if len(dedup_exp) == len(act_audio):
                exp_audio = dedup_exp

        errors = []
        if len(act_audio) != len(exp_audio):
            errors.append(f"Audio track count {len(act_audio)} != expected {len(exp_audio)}")
        else:
            dtshd_exp = sum(1 for x in exp_audio if x["out_family"] == "dtshd" or x.get("hd_ok"))
            dtshd_act = sum(1 for x in act_audio if x["family"] == "dtshd")
            if dtshd_act > dtshd_exp:
                errors.append(f"Duplicate DTS-HD MA tracks ({dtshd_act} != expected {dtshd_exp})")

            for i, (ea, aa) in enumerate(zip(exp_audio, act_audio), start=1):
                if ea["lang_grp"] != "und" and aa["lang_grp"] != "und" and ea["lang_grp"] != aa["lang_grp"]:
                    errors.append(f"Audio #{i} lang '{aa['lang_grp']}' != expected '{ea['lang_grp']}'")
                if ea["out_family"] and aa["family"] and ea["out_family"] != aa["family"]:
                    if not (ea["out_family"] in ("dtshd", "dts") and aa["family"] in ("dtshd", "dts")):
                        errors.append(f"Audio #{i} codec '{aa['family']}' != expected '{ea['out_family']}'")
                if ea["channels"] >= 5 and 0 < aa["channels"] < 5:
                    errors.append(f"Audio #{i} channels {aa['channels']}ch != expected {ea['channels']}ch")

        non_forced_subs = [s for s in exp_subs if not s["forced"]]
        if len(non_forced_subs) > 0 and len(act_subs) == 0 and not auto_clean_empty_subs and predicted is None:
            errors.append(f"All subtitles missing (0 != expected {len(exp_subs)})")
        elif act_subs and exp_subs:
            exp_s_langs = {s["lang_grp"] for s in exp_subs if s["lang_grp"] != "und"}
            if fas_lang_ok and first_audio_lang and first_audio_lang != "und":
                exp_s_langs.add(first_audio_lang)
            act_s_langs = {s["lang_grp"] for s in act_subs if s["lang_grp"] != "und"}
            # Stopy úlohy bez známého jazyka mohou mít v souboru jazyk, který zná až mkvmerge
            n_und = sum(1 for s in exp_subs if s["lang_grp"] == "und")
            if exp_s_langs and act_s_langs and len(act_s_langs - exp_s_langs) > n_und:
                errors.append(f"Subtitle languages {act_s_langs} != expected {exp_s_langs}")

        if errors:
            return False, "; ".join(errors)
        return True, f"Audio:{len(act_audio)}/{len(exp_audio)} OK, Sub:{len(act_subs)} OK"
    except Exception:
        return True, STREAM_AUDIT_SKIPPED


def premux_tracks_problem(cmd: list, mkv_path: str, job_node: dict, root_item: dict = None, ffprobe_bin: str = None, lpcm_tracks: list = None,
                          dts_hd_mode: str = "keep_both", burn_in_respected: bool = False) -> str:
    """Stopy složeného filmu (Pre-Mux) ještě před převodem (2.19.0-dev.1): co si z něj HandBrake podle příkazu vezme, se porovná
    s úlohou stejně jako hotový film (verify_output_stream_contract). Dřív se to zjistilo až po hodinách převodu (The Little
    Things, 24. 12. 2026). "" = sedí, nebo to předem poznat nejde."""
    try:
        a_src, s_src = probe_premux_streams_info(mkv_path, ffprobe_bin=ffprobe_bin)
        opt = {k: cmd[cmd.index(k) + 1].split(",") for k in ("-a", "-E", "-s") if k in cmd}
        nums = opt.get("-a") or []
        if not a_src or not nums or (nums != ["none"] and len(nums) != len(opt.get("-E") or [])):
            return ""

        def one(st, fam, ch):
            return {"lang_grp": st["lang_grp"], "raw_lang": st["raw_lang"], "family": fam, "channels": ch}
        audio = []
        for n, enc in zip(nums, opt.get("-E") or []):
            st = a_src[int(n) - 1]
            copy = "copy" in enc
            fam = _passthru_target_family(enc, st["family"]) if copy else _norm_codec_family(enc, "")
            audio.append(one(st, st["family"] if (copy and fam != "dts") else fam, st["channels"] if copy else 0))
        for lp in sorted(lpcm_tracks or [], key=lambda x: int(x.get("out_audio_idx") or 0)):
            st = a_src[int(lp["src_audio_zero_idx"])]
            fam = st["family"] if lp.get("hole") else ("dts" if lp.get("bsf") == "dca_core" else "pcm")
            audio.insert(int(lp.get("out_audio_idx") or 0), one(st, fam, 0 if lp.get("bsf") else st["channels"]))
        subs = [one(s_src[int(n) - 1], s_src[int(n) - 1]["family"], 0) for n in opt.get("-s") or [] if n.isdigit()]
        ok, detail = verify_output_stream_contract(mkv_path, job_node, root_item=root_item, ffprobe_bin=ffprobe_bin, burn_in_respected=burn_in_respected,
                                                   dts_hd_mode=dts_hd_mode, premux_used=True, lpcm_tracks=lpcm_tracks, predicted=(audio, subs))
        return "" if ok else detail
    except Exception:
        return ""


# Vynucené titulky podle názvu stopy („Czech Forced“, „vynucené“, „Forcés“…), ne „non-forced“
SUB_FORCED_NAME_RE = re.compile(r"(?<!non-)(?<!non )(?<!not )\bforced\b|vynucen|nur.?erzwungen|\bforcés?\b", re.I)
# Titulky ze souboru: „forced“ až na konci názvu („Film.cs.forced.srt“) – ne film, který se tak jmenuje. Stejné jako
# prep_rules.SUB_FILE_FORCED_RE (plán úlohy).
SUB_FILE_FORCED_RE = re.compile(r".[^a-z]forced(?:[^a-z0-9]{1,3}[a-z0-9-]{2,5}){0,2}[^a-z0-9]*$", re.I)


# Příznaky stop, které HandBrake do MKV nepřenáší (2.17.0-dev.7): pro neslyšící (SDH), původní jazyk, komentář a popis pro
# nevidomé. Klíč = název u FFmpeg (ffprobe i -disposition), hodnota = mkvpropedit. Vynucené řeší mark_forced_subtitles.
TRACK_FLAGS = {"hearing_impaired": "flag-hearing-impaired", "original": "flag-original", "comment": "flag-commentary",
               "visual_impaired": "flag-visual-impaired"}
# Podle názvu stopy jen to, co je v něm jednoznačné („HI“ ne – může jít o hindštinu)
SUB_SDH_NAME_RE = re.compile(r"(?<![a-z])(?:sdh|cc|hoh)(?![a-z])|hearing.?impaired|neslyš|hörgeschädigt", re.I)
SUB_FILE_SDH_RE = re.compile(r".[^a-z](?:sdh|cc)(?:[^a-z0-9]{1,3}[a-z0-9-]{2,5}){0,2}[^a-z0-9]*$", re.I)


def _disp_flags(disp) -> list:
    return [k for k in TRACK_FLAGS if (disp or {}).get(k)] if isinstance(disp, dict) else []


def _ffprobe_track_flags(path: str, ffprobe_bin: str):
    """Zvukové a titulkové stopy souboru v pořadí: {"audio" / "subtitle": [{"lang", "title", "flags"}]}; None = nejde přečíst."""
    try:
        res = subprocess.run([ffprobe_bin, "-v", "error", "-show_entries", "stream=index,codec_type:stream_disposition="
                              + ",".join(TRACK_FLAGS) + ":stream_tags=language,title", "-of", "json", path],
                             capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30,
                             creationflags=SubprocFlags())
        if res.returncode != 0:
            return None
        out = {"audio": [], "subtitle": []}
        for x in json.loads(res.stdout or "{}").get("streams") or []:
            if x.get("codec_type") in out:
                tg = x.get("tags") or {}
                out[x["codec_type"]].append({"lang": str(tg.get("language") or "und"), "title": str(tg.get("title") or ""),
                                             "flags": _disp_flags(x.get("disposition"))})
        return out
    except Exception:
        return None


def source_track_flags(s_info: dict, t_alist: list, t_slist: list, src_path: str, ffprobe_bin: str) -> tuple:
    """Příznaky stop zdroje podle čísla stopy HandBrake: ({číslo: [příznaky]} zvuk, totéž titulky). Jen soubor – disky
    takové příznaky nemají. Když počet nebo jazyky stop v souboru nesedí se skenem, nic (nikdy nehádat)."""
    if not ffprobe_bin or not os.path.isfile(src_path or "") or str(src_path).lower().endswith(".iso"):
        return {}, {}
    act = _ffprobe_track_flags(src_path, ffprobe_bin)
    if not act:
        return {}, {}

    def pair(items, sts):
        rows = []
        for i, x in enumerate(items if isinstance(items, list) else [], start=1):
            # Foreign Audio Scan a skryté titulky z obrazu (CC608, CC708) v souboru jako stopa nejsou
            if not isinstance(x, dict) or x.get("IsFakeForeignAudioScanTrack") or x.get("TrackNumber") == 0 or x.get("SubtitleType") in (1, 2):
                continue
            rows.append((int(x.get("TrackNumber") or i), _norm_lang_group(str(x.get("LanguageCode") or x.get("Language") or ""), "")))
        if len(rows) != len(sts):
            return {}
        for (_n, lg), a in zip(rows, sts):
            al = _norm_lang_group(a["lang"], "")
            if "und" not in (lg, al) and lg != al:
                return {}
        return {n: a["flags"] for (n, _lg), a in zip(rows, sts) if a["flags"]}

    return pair(t_alist, act["audio"]), pair(t_slist, act["subtitle"])


def source_forced_subtitles(s_info: dict, src_path: str = "", ffprobe_bin: str = "") -> set:
    """Čísla titulků zdroje (TrackNumber HandBrake), které mají ve zdroji příznak „vynucené“. Úloha z Přípravy je nese
    v SourceTitleInfo.HBC.SubForced; u fronty z HandBrake GUI se přečtou ze souboru (src_path), když počet titulků sedí."""
    hbc = s_info.get("HBC") if isinstance(s_info, dict) and isinstance(s_info.get("HBC"), dict) else {}
    if isinstance(hbc.get("SubForced"), list):
        return {int(x) for x in hbc["SubForced"] if str(x).isdigit()}
    # bez Foreign Audio Scan a skrytých titulků z obrazu (CC608, CC708) – ty v souboru jako stopa nejsou
    subs = s_info.get("Subtitles") if isinstance(s_info, dict) else None
    nums = [x["TrackNumber"] for x in (subs if isinstance(subs, list) else []) if isinstance(x, dict) and isinstance(x.get("TrackNumber"), int)
            and not x.get("IsFakeForeignAudioScanTrack") and x["TrackNumber"] != 0 and x.get("SubtitleType") not in (1, 2)]
    if not nums or not ffprobe_bin or not os.path.isfile(src_path or "") or str(src_path).lower().endswith(".iso"):
        return set()
    sts = _ffprobe_subtitles(src_path, ffprobe_bin)
    return {n for n, x in zip(nums, sts) if x["forced"]} if len(sts) == len(nums) else set()


def subtitle_forced_in_source(t: dict, forced_nums: set) -> bool:
    """Je titulek úlohy ve zdroji celý vynucený? Příznak zdroje (forced_nums, libhb „Attributes“), jinak název stopy."""
    so = t.get("SourceTrack") or t.get("ScannedTrack") or {}
    at = so.get("Attributes") if isinstance(so.get("Attributes"), dict) else {}
    if at.get("Forced") or (so.get("TrackNumber") or t.get("Track")) in (forced_nums or ()):
        return True
    return any(SUB_FORCED_NAME_RE.search(str(x)) for x in (so.get("Name"), job_subtitle_track_name(t)) if x)


def _ffprobe_subtitles(path: str, ffprobe_bin: str) -> list:
    """Titulkové stopy souboru v pořadí: [{"lang", "title", "forced", "flags"}] ([] i při chybě)."""
    try:
        res = subprocess.run([ffprobe_bin, "-v", "error", "-select_streams", "s", "-show_entries",
                              "stream=index:stream_disposition=forced," + ",".join(TRACK_FLAGS) + ":stream_tags=language,title", "-of", "json", path],
                             capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30,
                             creationflags=SubprocFlags())
        sts = json.loads(res.stdout or "{}").get("streams") or [] if res.returncode == 0 else []
    except Exception:
        return []
    return [{"lang": str((x.get("tags") or {}).get("language") or "und"), "title": str((x.get("tags") or {}).get("title") or ""),
             "forced": bool((x.get("disposition") or {}).get("forced")), "flags": _disp_flags(x.get("disposition"))} for x in sts]


def mark_forced_subtitles(mkv_path: str, ffprobe_bin: str = None, mkvpropedit_bin: str = None) -> tuple:
    """Vynucené titulky dostanou v MKV příznak „vynucené“ (2.16.0-dev.25). HandBrake ho ze zdroje nepřenáší, zůstane jen
    název a pořadí stopy, a přehrávač (Plex, Kodi…) je pak sám nezapne. Volá se hned po HandBrake – post-processing už
    příznaky jen opíše. → (druh každé titulkové stopy výstupu: "" běžná / "src" vynucená už ve zdroji / "only" jen vynucené
    podle úlohy / "copy" přidaná kopie jen vynucených / "fas" Foreign Audio Scan, pořadí stop, kterým se příznak doplnil);
    ([], prázdné) = stopy výstupu nejde s jistotou přiřadit, nic se nemění.
    Ve stejném běhu mkvpropedit doplní i příznaky ze zdroje (pro neslyšící, původní, komentář – 2.17.0-dev.7)."""
    if not mkv_path:
        return [], set()
    with _pending_audio_titles_lock:
        exp = _pending_sub_forced.pop(os.path.abspath(mkv_path), None)
    if not exp or not ffprobe_bin or not os.path.isfile(mkv_path) or not output_is_mkv(mkv_path):
        return [], set()
    act = _ffprobe_subtitles(mkv_path, ffprobe_bin)
    if len(exp) != len(act):                       # Foreign Audio Scan nemusí nic najít
        exp = [x for x in exp if x["k"] != "fas"]
    if len(exp) != len(act):
        return [], set()
    for x, a in zip(exp, act):
        lg = _norm_lang_group(a["lang"], a["title"])
        if x["k"] != "fas" and "und" not in (x["lang"], lg) and x["lang"] != lg:
            return [], set()
    kinds = [x["k"] for x in exp]
    todo = [i for i, (k, a) in enumerate(zip(kinds, act)) if k and not a["forced"]]
    more = {i: fl for i, (x, a) in enumerate(zip(exp, act)) if (fl := [f for f in x.get("f") or [] if f not in a["flags"]])}
    mp_b = mkvpropedit_bin or shutil.which("mkvpropedit") or shutil.which("mkvpropedit.exe")
    if not (todo or more) or not mp_b:
        return kinds, set()
    cmd = [mp_b, mkv_path]
    for i in sorted({*todo, *more}):
        cmd += ["--edit", f"track:s{i + 1}"]
        for f in (["flag-forced"] if i in todo else []) + [TRACK_FLAGS[f] for f in more.get(i, ())]:
            cmd += ["--set", f + "=1"]
    try:
        res = run_mkvpropedit(cmd, mkv_path)
        return kinds, set(todo) if res.returncode in (0, 1) else set()      # 1 = jen varování mkvpropedit
    except Exception:
        return kinds, set()


def mark_audio_flags(mkv_path: str, mkvpropedit_bin: str):
    """Příznaky zvukových stop ze zdroje (původní, komentář, popis pro nevidomé, pro neslyšící) do hotového MKV
    (2.17.0-dev.7) – až po post-processingu, kdy je pořadí stop konečné. Když počet nebo jazyky stop nesedí, nic."""
    abs_p = os.path.abspath(mkv_path)
    with _pending_audio_titles_lock:
        exp = _pending_audio_flags.pop(abs_p, None)
    if not exp or not any(x["f"] for x in exp):
        return
    fp_b = (_resolve_sibling_tool(mkvpropedit_bin, ("ffprobe.exe", "ffprobe") if os.name == "nt" else ("ffprobe", "ffprobe.exe"))
            or shutil.which("ffprobe") or shutil.which("ffprobe.exe"))
    act = ((_ffprobe_track_flags(mkv_path, fp_b) if fp_b else None) or {}).get("audio") or []
    if len(act) != len(exp):
        return
    cmd = [mkvpropedit_bin, mkv_path]
    for i, (x, a) in enumerate(zip(exp, act), start=1):
        lg = _norm_lang_group(a["lang"], "")
        if "und" not in (x["lang"], lg) and x["lang"] != lg:
            return
        add = [TRACK_FLAGS[f] for f in x["f"] if f not in a["flags"]]
        if add:
            cmd += ["--edit", f"track:a{i}"] + [y for f in add for y in ("--set", f + "=1")]
    if len(cmd) > 2:
        try:
            run_mkvpropedit(cmd, mkv_path)
        except Exception:
            pass


def sync_mkv_audio_titles(mkv_path: str, mkvpropedit_bin: str = None):
    if not mkv_path or not os.path.isfile(mkv_path) or not output_is_mkv(mkv_path):
        return
    abs_p = os.path.abspath(mkv_path)
    with _pending_audio_titles_lock:
        desired_list = _pending_audio_titles.get(abs_p)
    if desired_list is None:
        return
    mp_b = mkvpropedit_bin or shutil.which("mkvpropedit") or shutil.which("mkvpropedit.exe")
    if not mp_b:
        return
    mark_audio_flags(mkv_path, mp_b)
    try:
        cmd = [mp_b, mkv_path]
        for idx, title_val in enumerate(desired_list, start=1):
            clean_t = str(title_val or "").strip()
            if clean_t:
                cmd.extend(["--edit", f"track:a{idx}", "--set", f"name={clean_t}"])
            else:
                # stopa bez názvu: prvek Name smazat – „--set name=“ by zapsal prázdný název (2.15.0-dev.20)
                cmd.extend(["--edit", f"track:a{idx}", "--delete", "name"])
        run_mkvpropedit(cmd, mkv_path)
        with _pending_audio_titles_lock:
            _pending_audio_titles.pop(abs_p, None)
    except Exception:
        pass


# ==============================================================================
# 3. NEBLOKUJÍCÍ PRŮBĚH PRE-MUXU A STRATEGIE DISKOVÉHO PROSTORU
# ==============================================================================
def _measure_extracted_clips_bytes(extract_dir: str, clips_set: set) -> int:
    tot = 0
    if not extract_dir or not os.path.isdir(extract_dir):
        return 0
    try:
        for rd, _, fns in os.walk(extract_dir):
            for f in fns:
                fu = f.upper()
                if fu.endswith(".M2TS") and (not clips_set or fu[:5] in clips_set):
                    try:
                        tot += os.path.getsize(os.path.join(rd, f))
                    except Exception:
                        pass
    except Exception:
        pass
    return tot


def run_7z_extract_with_disk_progress(proc, extract_dir: str, clips: list, expected_bytes: int, is_cancelled_fn, on_progress_fn):
    """Vybalení klipů z ISO 7-Zipem. Průběh podle hlášení 7-Zipu (-bsp1, procenta), když ho 7-Zip posílá – 7-Zip si
    soubor předem založí v plné velikosti, takže velikost na disku skočí na 99,5 % hned na začátku (2.16.0-dev.14, V6);
    jinak podle velikosti souborů. Vrátí návratový kód 7-Zipu."""
    clips_set = set(clips or [])
    t0 = time.time()
    last_prog_ts = 0.0
    sz_pct = [-1.0]
    pct_re = re.compile(r"(\d{1,3})%")

    def _drain_stdout():
        try:
            if proc.stdout:
                fd = proc.stdout.fileno()
                while True:
                    chunk = os.read(fd, 512)          # hned, co 7-Zip pošle (procenta nekončí novým řádkem)
                    if not chunk:
                        break
                    found = pct_re.findall(chunk.decode("ascii", errors="ignore"))
                    if found:
                        try:
                            sz_pct[0] = min(100.0, float(found[-1]))
                        except ValueError:
                            pass
        except Exception:
            pass

    threading.Thread(target=_drain_stdout, daemon=True).start()

    last_remote_chk = t0
    while proc.poll() is None:
        now_t = time.time()
        chk_remote = (now_t - last_remote_chk) >= 12.0
        if chk_remote:
            last_remote_chk = now_t
        if is_cancelled_fn(chk_remote):
            kill_process_tree(proc)
            raise InterruptedError("Cancelled")

        if now_t - last_prog_ts >= 1.0:
            elap = max(0.001, now_t - t0)
            if sz_pct[0] >= 0 and expected_bytes > 0:
                pct = min(99.5, sz_pct[0])
                cur_b = int(expected_bytes * pct / 100.0)
            else:
                cur_b = _measure_extracted_clips_bytes(extract_dir, clips_set)
                pct = min(99.5, (cur_b / float(expected_bytes)) * 100.0) if expected_bytes > 0 else 0.0
            spd = (cur_b / elap) / (1024 * 1024)
            on_progress_fn(pct, spd, cur_b, expected_bytes, int(elap), now_t)
            last_prog_ts = now_t

        time.sleep(0.4)

    return proc.returncode


def iso_clip_sizes(sevenzip_bin: str, iso_path: str, clip_ids) -> dict:
    """Velikosti klipů BDMV/STREAM/<číslo>.m2ts v obrazu disku podle výpisu 7-Zipu ({"00002": bajtů}). Prázdné, když
    výpis nejde (pak kontrola po vybalení bere jen existenci klipu)."""
    want = {str(c).upper()[:5] for c in (clip_ids or [])}
    if not sevenzip_bin or not iso_path or not want:
        return {}
    try:
        r = subprocess.run([sevenzip_bin, "l", "-slt", "-ba", iso_path, "-ir!*STREAM/*.m2ts", "-ir!*STREAM/*.M2TS"],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120,
                           creationflags=SubprocFlags())
    except Exception:
        return {}
    out, cur = {}, None
    for ln in (r.stdout or "").splitlines():
        k, _, v = ln.partition(" = ")
        k = k.strip()
        if k == "Path":
            b = os.path.basename(v.strip().replace("\\", "/")).upper()
            cur = b[:5] if b.endswith(".M2TS") and b[:5] in want else None
        elif k == "Size" and cur:
            try:
                out[cur] = int(v.strip())
            except ValueError:
                pass
            cur = None
    return out


def premux_skip_params(pm_try: int, blocked_partial: bool, tried: bool, local_write: bool, sp_plan: dict,
                       why_info: dict = None) -> dict:
    """Proč se Pre-Mux neprovedl – parametry odchylky „premux_skip“ pro kartu úlohy (2.16.0-dev.14, R5):
    failed (převod se souborem Pre-Mux selhal, druhý pokus bez něj / nečekaná chyba), tracks (složený film nemá stopy, které
    úloha chce – 2.19.0-dev.1), partial (úloha od půlky filmu), space (málo místa v Temp: free_gb, need_gb), iso_check (klipy
    po vybalení z ISO: n z m), mkvmerge (rc), clips (klipy titulu mají různé formáty a spojit je nejde – 2.16.0-dev.18)."""
    w = why_info if isinstance(why_info, dict) else {}
    if pm_try >= 1:
        return {"why": "tracks" if w.get("why") == "tracks" else "failed"}
    if blocked_partial:
        return {"why": "partial"}
    sp = sp_plan if isinstance(sp_plan, dict) else {}
    if not local_write or (tried and not sp.get("allow_premux")):
        return {"why": "space", "free_gb": sp.get("free_temp_gb", 0), "need_gb": sp.get("premux_need_gb", 0)}
    if w.get("why") in ("iso_check", "mkvmerge", "clips"):
        return {k: v for k, v in w.items() if k in ("why", "n", "m", "rc", "keep")}
    return {"why": "failed"}


# ------------------------------------------------------------------------------ Pre-Mux, když mkvmerge playlist nespojí
# (2.16.0-dev.18, hlášení autora 15. 12. – Blackadder the Third): díl = klip se zvukem DTS-HD MA + 1 s dlouhý konec se zvukem
# PCM; „The formats do not match“, kód 2 a převod přímo z disku (kopie celých 41 GB). Klipy se pak spojí přímo: krátký klip
# na konci dá jen stopy, které k filmu pasují (obraz), jiný krátký klip se vynechá; kapitoly podle playlistu.
PREMUX_SHORT_CLIP_S = 3.0          # delší klip s jiným formátem se nevynechá nikdy (chyběl by obsah)


def mpls_items_marks(mpls_bytes: bytes) -> tuple:
    """([(číslo klipu, začátek, konec)], [(pořadí klipu, čas)]) z playlistu Blu-ray; časy v tikách 45 kHz, značky jen kapitol."""
    b = mpls_bytes or b""
    items, marks = [], []
    try:
        pl, mk = struct.unpack_from(">II", b, 8)
        n = struct.unpack_from(">H", b, pl + 6)[0]
        pos = pl + 10
        for _ in range(n):
            ln = struct.unpack_from(">H", b, pos)[0]
            t_in, t_out = struct.unpack_from(">II", b, pos + 14)
            items.append((b[pos + 2:pos + 7].decode("ascii", "ignore"), t_in, t_out))
            pos += 2 + ln
        for i in range(struct.unpack_from(">H", b, mk + 4)[0]):
            _, typ, ref, tm = struct.unpack_from(">BBHI", b, mk + 6 + 14 * i)
            if typ == 1 and ref < len(items):
                marks.append((ref, tm))
    except (struct.error, IndexError):
        pass
    return items, marks


def mpls_main_item(mpls_bytes: bytes) -> int:
    """Pořadí nejdelšího klipu playlistu (film)."""
    items, _ = mpls_items_marks(mpls_bytes)
    return max(range(len(items)), key=lambda i: items[i][2] - items[i][1]) if items else 0


_PM_HEIGHT = {1: 480, 3: 480, 2: 576, 7: 576, 4: 1080, 6: 1080, 5: 720, 8: 2160}      # formát obrazu v playlistu → výška
_PM_FAMILY = {0x81: "ac3", 0x83: "ac3", 0x84: "ac3", 0xA1: "ac3", 0x82: "dts", 0x85: "dts", 0x86: "dts", 0xA2: "dts"}
_PM_SOUND = {12: 6}, {12: 5, 14: 4}      # kanály „stereo i vícekanálový“ a dvojí vzorkování – o rozdílu nic jistého neříkají


def premux_clips_kind(mpls_bytes: bytes) -> str:
    """Jak jde titul Blu-ray složit do jednoho souboru (Smart Pre-Mux) – jen podle playlistu, ještě před vybalením klipů
    (2.19.0-dev.1): "" = klipy na sebe navazují, "film" = některému klipu před filmem chybí zvuk (premux_join_clips ho vezme jen
    z klipů, které ho mají), "no" = delší klip má jiný obraz nebo zvuk v jiném formátu a spojit nejde. Co jisté není, je "".
    Stejné pravidlo má Manager (disc_structure.premux_kind), shodu hlídá test t97."""
    items, _ = mpls_items_marks(mpls_bytes)
    clips = []
    for i, (_, t_in, t_out) in enumerate(items[:61]):
        stn = parse_mpls_stn_table_streams(mpls_bytes, i)
        clips.append(((t_out - t_in) / 45000.0, {x["pid"]: (x["coding"], _PM_HEIGHT.get(x["fmt"] >> 4, 0)) for x in stn["video"]},
                      {x["pid"]: (_PM_FAMILY.get(x["coding"], x["coding"]), *(m.get(v, v) for m, v in zip(_PM_SOUND, (x["fmt"] >> 4, x["fmt"] & 15)))) for x in stn["audio"]}))
    return premux_clips_rule(clips)


def premux_file_kind(mpls_path: str) -> str:
    try:
        with open(mpls_path, "rb") as f:
            return premux_clips_kind(f.read())
    except OSError:
        return ""


def premux_clips_rule(clips) -> str:
    """clips = [(délka v s, {PID obrazu: formát}, {PID zvuku: formát})] v pořadí playlistu – viz premux_clips_kind. Stejně jako
    premux_join_clips: stopy navíc nevadí, krátký klip s jiným formátem se vynechá."""
    if not 2 <= len(clips) <= 60 or not all(c[1] for c in clips):
        return ""
    main = max(range(len(clips)), key=lambda i: clips[i][0])
    _, video, audio = clips[main]
    pic = [any(v.get(p) != f for p, f in video.items()) for _, v, _ in clips]                    # jiný obraz
    snd = [any(a.get(p) != f for p, f in audio.items()) for _, _, a in clips]                    # zvuk filmu chybí nebo je jiný
    if not any((x or y) and (dur > PREMUX_SHORT_CLIP_S or not a) for (dur, _, a), x, y in zip(clips, pic, snd)):
        return ""
    has = [set() for _ in clips]                              # stopy filmu, které jdou v klipu plynule od hlavního klipu
    for pid, f in audio.items():
        for rng in (range(main, -1, -1), range(main, len(clips))):
            for i in rng:
                if clips[i][2].get(pid) != f:
                    break
                has[i].add(pid)
    lost = any(dur > PREMUX_SHORT_CLIP_S and set(a) - h and (set(a) & set(audio) - h or set(audio) - h) for (dur, _, a), h in zip(clips, has))
    if any(pic) or lost:                                      # zvuk vzatý jen z filmu nepomůže; delší klip se vynechat nesmí
        return "no" if any((x or y) and dur > PREMUX_SHORT_CLIP_S for (dur, _, _), x, y in zip(clips, pic, snd)) else ""
    return "film" if any(set(audio) - has[i] for i in range(main)) else ""      # klip bez zvuku až za filmem spojí mkvmerge sám


def _mkvmerge_tracks(mm_bin: str, path: str) -> dict:
    """Stopy klipu podle mkvmerge -J: {(PID, pořadí v PID): {"id", "type", "codec", "ch", "rate", "dim"}} – TrueHD a jeho
    jádro AC-3 mají stejný PID; {} = nejde přečíst."""
    try:
        r = run_tool([mm_bin, "-J", path], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=90,
                     creationflags=SubprocFlags())
        out = {}
        for t in (json.loads(r.stdout or "{}")).get("tracks") or []:
            q = t.get("properties") or {}
            pid = int(q.get("number") or 0) or -1 - int(t.get("id") or 0)
            out[(pid, sum(1 for k in out if k[0] == pid))] = {
                "id": int(t.get("id") or 0), "type": str(t.get("type") or ""), "codec": str(t.get("codec") or ""),
                "ch": q.get("audio_channels"), "rate": q.get("audio_sampling_frequency"), "dim": q.get("pixel_dimensions")}
        return out
    except Exception:
        return {}


def _tracks_fit(a: dict, b: dict) -> bool:
    """Stopu b jde připojit za stopu a (stejný druh, formát, u zvuku kanály a vzorkování, u obrazu rozměr)."""
    if not a or not b or a["type"] != b["type"] or a["codec"] != b["codec"]:
        return False
    return (a["ch"], a["rate"]) == (b["ch"], b["rate"]) if a["type"] == "audio" else (a["dim"] == b["dim"] if a["type"] == "video" else True)


def _clip_duration_s(ffprobe_bin: str, path: str) -> float:
    try:
        r = subprocess.run([ffprobe_bin, "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path],
                           capture_output=True, text=True, timeout=60, creationflags=SubprocFlags())
        return float((r.stdout or "0").strip().splitlines()[0])
    except Exception:
        return 0.0


def mkvmerge_error_text(errors) -> str:
    """První chybový řádek mkvmerge pro log – jen názvy souborů místo celých cest."""
    t = str((errors or [""])[0])
    return re.sub(r"'[^']*[\\/]([^'\\/]+)'", r"'\1'", t)[:400]


def _clip_times(ffprobe_bin: str, path: str) -> dict:
    """Časy klipu .m2ts v s od jeho začátku: {"v": délka obrazu, PID zvuku: (začátek, konec)}; {} = nejde zjistit."""
    try:
        r = subprocess.run([ffprobe_bin, "-v", "error", "-show_entries", "stream=codec_type,id,start_time,duration:format=start_time", "-of", "json", path],
                           capture_output=True, text=True, timeout=60, creationflags=SubprocFlags())
        d = json.loads(r.stdout or "{}")
        t0, out = float((d.get("format") or {}).get("start_time") or 0), {}
        for s in d.get("streams") or []:
            if s.get("codec_type") in ("video", "audio") and s.get("duration"):
                a = float(s.get("start_time") or t0) - t0
                b = a + float(s["duration"])
                out.setdefault(*(("v", b) if s["codec_type"] == "video" else (int(str(s.get("id") or "0"), 0), (a, b))))
        return out
    except Exception:
        return {}


def _last_sub_s(ffprobe_bin: str, path: str, pick, length: float):
    """Čas posledního titulku od začátku souboru v s, nejpozdější ze stop pick (PID v klipu .m2ts, v MKV pořadí mezi titulky). Hledá se od
    konce. None = žádný tu není nebo to nejde přečíst (2.19.0-dev.7)."""
    try:
        r = subprocess.run([ffprobe_bin, "-v", "error", "-show_entries", "stream=index,codec_type,id:format=start_time", "-of", "json", path],
                           capture_output=True, text=True, timeout=60, creationflags=SubprocFlags())
        d = json.loads(r.stdout or "{}")
        t0 = float((d.get("format") or {}).get("start_time") or 0)
        subs = [s for s in d.get("streams") or [] if s.get("codec_type") == "subtitle"]
        idx = {str(s["index"]) for n, s in enumerate(subs) if (int(str(s["id"]), 0) if s.get("id") else n) in pick}
        for back in (60.0, 600.0, length) if idx else ():
            at = f"{t0 + length - back:.2f}%" if back < length else "%"
            r = subprocess.run([ffprobe_bin, "-v", "error", "-select_streams", "s", "-read_intervals", at, "-show_entries", "packet=stream_index,pts_time",
                                "-of", "csv=p=0", path], capture_output=True, text=True, timeout=1800, creationflags=SubprocFlags())
            t = [float(x[1]) for x in (ln.strip().split(",") for ln in (r.stdout or "").splitlines()) if len(x) > 1 and x[0] in idx and x[1] not in ("", "N/A")]
            if t:
                return max(t) - t0
    except Exception:
        pass
    return None


def _premux_sound_from_film(mpls_bytes: bytes, paths, dur, trk, main: int, ffprobe_bin: str) -> dict:
    """Klip, kterému před filmem nebo za ním chybí zvuk (logo studia – V.H.S. 2, The Physician), mkvmerge s filmem nespojí.
    Obraz se vezme ze všech klipů, každá stopa zvuku a titulků jen z klipů, které ji mají, posunutá o délku klipů před nimi –
    stejně to skládá MakeMKV. Vrátí {} (jiný obraz, nebo zvuk v jiném formátu, který by se ztratil) nebo {"args": argumenty
    mkvmerge za -o, "off": posun zvuku v s, "less": [klipy bez některého zvuku], "check": [(pořadí zvuku, délka v s)], "subs": [([pořadí
    titulků], čas posledního v s)]}."""
    ref = trk[paths[main]]
    vids = [k for k, t in ref.items() if t["type"] == "video"]
    if not vids or not all(_tracks_fit(ref[v], trk[p].get(v)) for p in paths for v in vids):
        return {}
    listed = []                                   # {PID: jazyk} stop, které playlist u klipu uvádí – disk mívá i skryté
    for i in range(len(paths)):
        stn = parse_mpls_stn_table_streams(mpls_bytes, i)
        listed.append({x["pid"]: x["raw_lang"] for x in stn["audio"] + stn["pg"]})
    rank = {pid: n for n, pid in enumerate(listed[main])}
    use = sorted((k for k, t in ref.items() if t["type"] in ("audio", "subtitles") and (not rank or k[0] in rank)),
                 key=lambda k: rank.get(k[0], 0))
    sound = [k for k in use if ref[k]["type"] == "audio"]
    chains = {}                                   # (první, poslední klip) → stopy filmu, které tyhle klipy mají ve stejném formátu
    for k in use:
        lo = hi = main
        while lo > 0 and _tracks_fit(ref[k], trk[paths[lo - 1]].get(k)):
            lo -= 1
        while hi < len(paths) - 1 and _tracks_fit(ref[k], trk[paths[hi + 1]].get(k)):
            hi += 1
        chains.setdefault((lo, hi), []).append(k)
    has = [{k for (lo, hi), ks in chains.items() if lo <= i <= hi for k in ks} for i in range(len(paths))]
    for i, p in enumerate(paths):                               # zvuk delšího klipu, který by se ztratil (stopa navíc vedle zvuku filmu nevadí)
        own = {k for k, t in trk[p].items() if t["type"] == "audio" and k not in has[i] and (not listed[i] or k[0] in listed[i])}
        if dur[i] > PREMUX_SHORT_CLIP_S and own and (own & set(sound) or set(sound) - has[i]):
            return {}
    tm = {p: _clip_times(ffprobe_bin, p) if ffprobe_bin else {} for p in dict.fromkeys(paths)}
    length = [tm[p].get("v") or d for p, d in zip(paths, dur)]                   # klip se bere celý, i když playlist kousek vynechá
    if any(k[0] not in tm[paths[i]] for (lo, hi), ks in chains.items() if hi > lo for i in range(lo, hi + 1) for k in ks if k in sound):
        return {}                                                               # bez přesných časů by se zvuk mohl rozejít s obrazem
    args, maps, first, check, late, prev, n = [], [], {}, [], [], None, 0
    text = [k for k in use if ref[k]["type"] == "subtitles"]
    for p in paths:                                                             # 1. obraz všech klipů za sebou
        cur = [trk[p][v]["id"] for v in vids]
        args += (["+"] if prev else []) + ["-d", ",".join(map(str, cur)), "-A", "-S", p]
        maps += [f"{n}:{x}:{n - 1}:{y}" for x, y in zip(cur, prev or [])]
        first.update(zip(vids, (f"{n}:{x}" for x in cur)) if not prev else ())
        prev, n = cur, n + 1
    for (lo, hi), ks in chains.items():                                         # 2. zvuk a titulky z klipů, které je mají
        prev, shift, silent = None, sum(length[:lo]), hi > lo and not any(k in sound for k in ks)
        for i in range(lo, hi + 1):
            t = trk[paths[i]]
            cur = [t[k]["id"] for k in ks]
            args += (["+"] if prev else []) + ["-D"]
            for kind, opt, no in (("audio", "-a", "-A"), ("subtitles", "-s", "-S")):
                v = [str(t[k]["id"]) for k in ks if t[k]["type"] == kind]
                args += [opt, ",".join(v)] if v else [no]
            for k in ks:
                args += ["--sync", f"{t[k]['id']}:{round(shift * 1000)}"]
                lang = listed[main].get(k[0], "")
                if not prev and len(lang) == 3 and lang != "und":
                    args += ["--language", f"{t[k]['id']}:{lang}"]
            args.append(paths[i])
            maps += [f"{n}:{x}:{n - 1}:{y}" for x, y in zip(cur, prev or [])]
            first.update(zip(ks, (f"{n}:{x}" for x in cur)) if not prev else ())
            # mkvmerge naváže další klip za konec zvuku, má ale začít s koncem obrazu
            ends = [tm[paths[i]][k[0]][1] for k in ks if k in sound and k[0] in tm[paths[i]]]
            if silent:                                          # titulky bez zvuku naváže hned za poslední titulek – o minuty dřív (2.19.0-dev.7)
                t_sub = _last_sub_s(ffprobe_bin, paths[i], {k[0] for k in ks}, length[i])
                if t_sub is None:
                    return {}
                ends, tail = [t_sub], sum(length[:i]) + t_sub
            shift = length[i] - max(ends) if ends else 0.0
            prev, n = cur, n + 1
        if silent:
            late.append(([text.index(k) for k in ks], tail))
        lead = next((k for k in ks if k in sound), None)
        if hi > lo and lead:
            check.append((sound.index(lead), sum(length[lo:hi]) + tm[paths[hi]][lead[0]][1] - tm[paths[lo]][lead[0]][0]))
    out = ["--append-to", ",".join(maps), "--track-order", ",".join(first[k] for k in vids + use)]
    off = next((sum(length[:lo]) for (lo, _), ks in chains.items() if sound and sound[0] in ks), 0.0)
    return {"args": out + args, "off": off, "less": [i for i in range(len(paths)) if set(sound) - has[i]], "check": check, "subs": late}


def premux_join_in_sync(join: dict, mkv_path: str, ffprobe_bin: str) -> bool:
    """Spojený film: zvuk složený z víc klipů má takovou délku, jakou má mít (víc než 60 ms = rozešel by se s obrazem), a titulky, které se
    skládaly bez zvuku, končí tam, kde mají."""
    for pick, want in (join or {}).get("subs") or []:
        t = _last_sub_s(ffprobe_bin, mkv_path, set(pick), _clip_duration_s(ffprobe_bin, mkv_path))
        if t is None or abs(t - want) > 0.06:
            return False
    if not (join or {}).get("check"):
        return True
    try:
        r = subprocess.run([ffprobe_bin, "-v", "error", "-select_streams", "a", "-show_entries", "stream_tags=DURATION", "-of", "json", mkv_path],
                           capture_output=True, text=True, timeout=60, creationflags=SubprocFlags())
        got = []
        for s in json.loads(r.stdout or "{}").get("streams") or []:
            h, m, x = str((s.get("tags") or {}).get("DURATION") or "0:0:0").split(":")
            got.append(int(h) * 3600 + int(m) * 60 + float(x))
        return all(n < len(got) and abs(got[n] - want) <= 0.06 for n, want in join["check"])
    except Exception:
        return False


def mkvmerge_error_is_lasting(errors) -> bool:
    """Chyba, která se u stejného disku zopakuje (klipy k sobě nejdou) – ne plný disk nebo výpadek sítě (2.19.0-dev.1)."""
    return bool(re.search(r"append|do not match|does not contain a track|recogni", " ".join(map(str, errors or [])), re.I))


def premux_join_clips(mm_bin: str, mpls_path: str, clip_paths, out_mkv: str, work_dir: str, ffprobe_bin: str = None) -> dict:
    """Příkaz mkvmerge, který spojí klipy playlistu přímo, když mkvmerge samotný playlist odmítl. Vrátí {"cmd": [...],
    "notes": [(klíč textu, parametry)…], "why": ""}; cmd [] = spojit nejde („clips“ = klipy s různými formáty, „part“ =
    playlist používá jen část klipu). clip_paths = cesty klipů v pořadí playlistu (jako dosud)."""
    res, raw = {"cmd": [], "notes": [], "why": ""}, b""
    try:
        with open(mpls_path, "rb") as f:
            raw = f.read()
    except OSError:
        pass
    items, marks = mpls_items_marks(raw)
    by_id = {os.path.basename(p).upper()[:5]: p for p in clip_paths or []}
    plain = [mm_bin, "--gui-mode", "-o", out_mkv, "--chapters", mpls_path] + [x for i, p in enumerate(clip_paths or []) for x in (["+", p] if i else [p])]
    if not items or len(items) > 60 or any(c not in by_id for c, _, _ in items):
        res["cmd"] = plain                        # playlist nejde rozebrat – klipy za sebou jako dřív (navíc s kapitolami)
        return res
    dur = [max(0.0, (o - i) / 45000.0) for _, i, o in items]
    paths = [by_id[c] for c, _, _ in items]
    trk = {p: _mkvmerge_tracks(mm_bin, p) for p in dict.fromkeys(paths)}
    if not all(trk.values()):
        res["cmd"] = plain
        return res
    if ffprobe_bin:
        for p, d in {p: d for p, d in zip(paths, dur)}.items():
            real = _clip_duration_s(ffprobe_bin, p)
            if real > d + 2.0 and paths.count(p) == 1:      # playlist hraje jen část klipu – celý klip by přidal cizí záběry
                return dict(res, why="part", notes=[("w_pm_clip_part", (os.path.basename(p), f"{d:.0f}", f"{real:.0f}"))])
    main = max(range(len(items)), key=lambda i: dur[i])
    ref = trk[paths[main]]
    fits = [all(_tracks_fit(t, trk[p].get(pid)) for pid, t in ref.items()) for p in paths]
    if any(not f and (d > PREMUX_SHORT_CLIP_S or not any(t["type"] == "audio" for t in trk[p].values())) for f, d, p in zip(fits, dur, paths)):
        film = _premux_sound_from_film(raw, paths, dur, trk, main, ffprobe_bin)
        if film:
            names = ", ".join(f"{os.path.basename(paths[i])} ({dur[i]:.1f} s)" for i in film["less"])
            return dict(res, cmd=[mm_bin, "--gui-mode", "-o", out_mkv, "--chapters", mpls_path] + film["args"], check=film["check"],
                        notes=[("w_pm_sound_from_film", (names, f"{film['off']:.1f}"))])
    keep, tail = [], None
    for i, p in enumerate(paths):
        if fits[i]:
            keep.append(i)
            continue
        diff = ", ".join(dict.fromkeys(T("w_pm_diff_other", trk[p][pid]["codec"], t["codec"]) if pid in trk[p] else T("w_pm_diff_none", t["codec"])
                                       for pid, t in ref.items() if not _tracks_fit(t, trk[p].get(pid))))
        if dur[i] > PREMUX_SHORT_CLIP_S:
            return dict(res, why="clips", notes=[("w_pm_clips_differ", (os.path.basename(p), f"{dur[i]:.0f}", diff))])
        vids = [pid for pid, t in ref.items() if t["type"] == "video"]
        if i == len(paths) - 1 and i > main and vids and all(_tracks_fit(ref[v], trk[p].get(v)) for v in vids):
            tail = i                             # poslední klip: obraz (a co pasuje) zůstane, jiný zvuk ne
            keep.append(i)
            res["notes"].append(("w_pm_tail_partial", (os.path.basename(p), f"{dur[i]:.1f}", diff)))
        else:
            res["notes"].append(("w_pm_clip_skipped", (os.path.basename(p), f"{dur[i]:.1f}", diff)))
    cmd = [mm_bin, "--gui-mode", "-o", out_mkv]
    if len(keep) == len(paths):
        cmd += ["--chapters", mpls_path]
    else:                                        # vynechaný klip posune časy kapitol – vlastní seznam
        start, off = {}, 0.0
        for i in keep:
            start[i] = off
            off += dur[i]
        tm = sorted({round(start[r] + max(0, t - items[r][1]) / 45000.0, 3) for r, t in marks if r in start})
        if tm:
            ch = os.path.join(work_dir, "premux_chapters.txt")
            with open(ch, "w", encoding="utf-8") as f:
                for n, x in enumerate(tm, 1):
                    f.write(f"CHAPTER{n:02d}={int(x // 3600):02d}:{int(x % 3600 // 60):02d}:{x % 60:06.3f}\nCHAPTER{n:02d}NAME=Chapter {n:02d}\n")
            cmd += ["--chapters", ch]
    maps, files, prev = [], [], None
    for n, i in enumerate(keep):
        t = trk[paths[i]]
        use = [pid for pid in ref if pid in t and (i != tail or _tracks_fit(ref[pid], t[pid]))]
        for k, opt, no in (("video", "-d", "-D"), ("audio", "-a", "-A"), ("subtitles", "-s", "-S")):
            ids = [str(t[pid]["id"]) for pid in use if t[pid]["type"] == k]
            if len(ids) < sum(1 for x in t.values() if x["type"] == k):      # stopy navíc / s jiným formátem vynechat
                files += [opt, ",".join(ids)] if ids else [no]
        if prev is not None:
            maps += [f"{n}:{t[pid]['id']}:{n - 1}:{trk[paths[prev]][pid]['id']}" for pid in use]
            files.append("+")
        files.append(paths[i])
        prev = i
    res["cmd"] = cmd + (["--append-to", ",".join(maps)] if maps else []) + files
    return res


def check_extracted_clips(extract_dir: str, clip_ids, expected_sizes: dict = None) -> tuple:
    """Klipy vybalené z ISO: ({číslo: cesta} v pořádku, [čísla chybějících nebo s jinou velikostí]). Kontrola podle přesné
    velikosti z obrazu disku – bez dolní meze (2.16.0-dev.14, V6: hlavní playlist Desperada má vedle filmu jednosekundový
    klip 30 kB a dřívější podmínka „větší než 64 kB“ celý Pre-Mux zahodila)."""
    want = [str(c).upper()[:5] for c in (clip_ids or [])]
    exp = {str(k).upper()[:5]: int(v) for k, v in (expected_sizes or {}).items()}
    found = {}
    for rd, _, fns in os.walk(extract_dir or ""):
        for f in fns:
            fu = f.upper()
            if fu.endswith(".M2TS") and fu[:5] in want:
                fp = os.path.join(rd, f)
                try:
                    sz = os.path.getsize(fp)
                except OSError:
                    continue
                if (exp.get(fu[:5]) is not None and sz == exp[fu[:5]]) or (exp.get(fu[:5]) is None and sz > 0):
                    found[fu[:5]] = fp
    bad = [c for c in dict.fromkeys(want) if c not in found]
    return found, bad


def run_mkvmerge_with_disk_progress(proc, out_mkv_path: str, expected_bytes: int, is_cancelled_fn, on_progress_fn, errors: list = None) -> int:
    """errors (2.16.0-dev.18) = seznam, do kterého se přidají chybové řádky mkvmerge (důvod do logu workeru)."""
    t0 = time.time()
    last_prog_ts = 0.0
    stdout_pct = [0.0]
    p_re = re.compile(r"#GUI#progress\s+(\d+)%|Progress:\s*(\d+)%", re.IGNORECASE)

    def _read_stdout():
        try:
            if proc.stdout:
                for ln in proc.stdout:
                    mp = p_re.search(ln)
                    if mp:
                        val = float(mp.group(1) or mp.group(2) or 0.0)
                        if val > stdout_pct[0]:
                            stdout_pct[0] = val
                    elif errors is not None and len(errors) < 5 and re.match(r"\s*(?:#GUI#error\s|Error:)", ln):
                        errors.append(re.sub(r"^\s*(?:#GUI#error\s+|Error:\s*)", "", ln).strip())
        except Exception:
            pass

    rd = threading.Thread(target=_read_stdout, daemon=True)
    rd.start()

    last_remote_chk = t0
    while proc.poll() is None:
        now_t = time.time()
        chk_remote = (now_t - last_remote_chk) >= 12.0
        if chk_remote:
            last_remote_chk = now_t
        if is_cancelled_fn(chk_remote):
            kill_process_tree(proc)
            raise InterruptedError("Cancelled")

        if now_t - last_prog_ts >= 1.0:
            cur_b = 0
            try:
                if out_mkv_path and os.path.isfile(out_mkv_path):
                    cur_b = os.path.getsize(out_mkv_path)
            except Exception:
                cur_b = 0
            elap = max(0.001, now_t - t0)
            spd = (cur_b / elap) / (1024 * 1024)
            disk_pct = min(99.5, (cur_b / float(expected_bytes)) * 100.0) if expected_bytes > 0 else 0.0
            # Se známou velikostí platí jen zapsaná data: mkvmerge u playlistu (.MPLS) hlásí průběh podle
            # malého souboru playlistu a ukáže 100 % hned na začátku. Jeho vlastní % jen když velikost neznáme.
            eff_pct = disk_pct if expected_bytes > 0 else min(99.5, stdout_pct[0])
            on_progress_fn(eff_pct, spd, cur_b, expected_bytes, int(elap), now_t)
            last_prog_ts = now_t

        time.sleep(0.4)

    proc.wait()
    rd.join(3.0)            # poslední řádky (text chyby)
    return proc.returncode


def extract_job_duration_seconds(job_node: dict, root_item: dict = None) -> float:
    r_it = root_item if isinstance(root_item, dict) else {}
    t_meta = r_it.get("Title") if isinstance(r_it.get("Title"), dict) else {}
    s_info = r_it.get("SourceTitleInfo") if isinstance(r_it.get("SourceTitleInfo"), dict) else (job_node.get("SourceTitleInfo") if isinstance(job_node, dict) and isinstance(job_node.get("SourceTitleInfo"), dict) else {})
    st_node = r_it.get("Statistics") if isinstance(r_it.get("Statistics"), dict) else {}

    d_obj = t_meta.get("Duration") or s_info.get("Duration")
    if isinstance(d_obj, dict) and (d_obj.get("Hours") is not None or d_obj.get("Minutes") is not None):
        try:
            return int(d_obj.get("Hours", 0)) * 3600 + int(d_obj.get("Minutes", 0)) * 60 + float(d_obj.get("Seconds", 0))
        except Exception:
            pass

    d_str = (d_obj if isinstance(d_obj, str) else "") or st_node.get("SourceLength") or st_node.get("ContentLength") or ""
    if d_str and isinstance(d_str, str) and ":" in d_str:
        pts = d_str.split(":")
        if len(pts) >= 3:
            try:
                return int(pts[0]) * 3600 + int(pts[1]) * 60 + float(pts[2])
            except Exception:
                pass
    return 0.0


def is_job_4k_target(job_node: dict, root_item: dict = None, source_path: str = "") -> bool:
    if not isinstance(job_node, dict):
        return False
    pic_d = job_node.get("Picture") if isinstance(job_node.get("Picture"), dict) else {}
    ui_s = (root_item.get("uiSettings") if isinstance(root_item, dict) and isinstance(root_item.get("uiSettings"), dict) else {})
    mw = int(float(job_node.get("MaxWidth") or pic_d.get("MaxWidth") or ui_s.get("PictureWidth") or job_node.get("Width") or pic_d.get("Width") or 0))
    mh = int(float(job_node.get("MaxHeight") or pic_d.get("MaxHeight") or ui_s.get("PictureHeight") or job_node.get("Height") or pic_d.get("Height") or 0))
    if mw >= 2500 or mh >= 1400:
        return True
    if mw == 0 and mh == 0 and re.search(r'(?:2160p|\buhd\b|\b4k\b)', str(source_path or ""), re.IGNORECASE):
        return True
    return False


def reconcile_disc_video_bitrate(src_size_bytes: int, duration_sec: float, current_v_kbps: int, current_a_kbps: int) -> int:
    v_cur = int(current_v_kbps or 0)
    if v_cur == 2500:
        v_cur = 0
    if not src_size_bytes or src_size_bytes < 100 * 1024 * 1024 or not duration_sec or duration_sec <= 60.0:
        return v_cur

    a_cur = int(current_a_kbps or 0)
    if a_cur <= 0:
        a_cur = 2500

    stream_payload_b = int(src_size_bytes * 0.94)
    expected_total_kbps = int(round((stream_payload_b * 8.0) / (float(duration_sec) * 1000.0)))
    eff_a = min(a_cur, int(expected_total_kbps * 0.35))
    expected_v_kbps = max(0, expected_total_kbps - eff_a) if expected_total_kbps > eff_a + 1000 else 0

    if expected_v_kbps <= 0:
        return v_cur
    if v_cur <= 0 or (expected_v_kbps >= 8000 and v_cur < expected_v_kbps * 0.55) or (v_cur > expected_v_kbps * 1.65):
        return expected_v_kbps
    return v_cur


def estimate_output_bytes(job_node: dict, stream_bytes: int, dur_s: float = 0.0) -> int:
    """Odhad velikosti výsledku pro rezervu místa (2.16.0-dev.14, R5): u průměrného datového toku tok × délka, u RF
    podíl z proudu zdroje (RF 18 ≈ 0,6×, každých 6 RF víc polovina), vždy nejvýš 0,6× proudu. 0 = nejde odhadnout."""
    jn = job_node if isinstance(job_node, dict) else {}
    sb = max(0, int(stream_bytes or 0))
    try:
        vbr = int(jn.get("VideoBitrate") or 0)
    except (TypeError, ValueError):
        vbr = 0
    est = 0
    if jn.get("VideoEncodeRateType", 2) != 2 and vbr > 0 and dur_s and dur_s > 0:
        est = int(vbr * 1000 / 8 * float(dur_s) * 1.1)
    elif sb > 0:
        try:
            rf = float(jn.get("Quality") if jn.get("Quality") is not None else 20.0)
        except (TypeError, ValueError):
            rf = 20.0
        ve = jn.get("VideoEncoder")
        if "av1" in str(ve.get("ShortName") if isinstance(ve, dict) else ve or "").lower():
            rf -= 5.0             # CRF AV1 má jinou stupnici (4K: CRF 25 je proti RF 20 u x265 menší jen o pětinu) – raději víc místa
        est = int(sb * max(0.1, min(0.6, 0.6 * (2.0 ** ((18.0 - rf) / 6.0)))))
    if sb > 0 and est > 0:
        est = min(est, int(sb * 0.6))
    return est


def evaluate_disk_space_strategy(
    local_temp_dir: str,
    outputs_dir: str,
    phys_src_bytes: int,
    est_stream_bytes: int,
    is_4k: bool,
    use_local_write: bool,
    do_staging: bool,
    smart_premux: bool,
    is_disc: bool,
    is_iso: bool,
    use_relay_mode: bool = False,
    staging_shared: bool = False,
    est_out_bytes: int = 0
) -> dict:
    """staging_shared = zdroj už kopíruje (nebo zkopírovala) jiná úloha na tomto workeru (2.15, D-1) →
    na kopii zdroje není potřeba další místo, jen rezerva na převod.
    2.16.0-dev.14 (R5): rezerva na převod = odhad velikosti výsledku (est_out_bytes, nejvýš 0,6× proudu) + 10 GB místo
    pevných 85 GB (4K) / 30 GB; Pre-Mux navíc místo na mezisoubory (složka 1× proud, ISO 2× – vybalené klipy + MKV).
    Bez odhadu (neznámá velikost proudu) zůstává dřívější pevná rezerva."""
    free_temp_b = 0
    try:
        os.makedirs(local_temp_dir, exist_ok=True)
        _, _, free_temp_b = shutil.disk_usage(local_temp_dir)
    except Exception:
        free_temp_b = 0

    ref_stream_b = est_stream_bytes if est_stream_bytes > 0 else phys_src_bytes
    if est_out_bytes > 0 and ref_stream_b > 0:
        min_encode_reserve_b = min(int(est_out_bytes), int(ref_stream_b * 0.6)) + 10 * (1024**3)
    else:
        min_encode_reserve_b = max(
            (85 if is_4k else 30) * (1024**3),
            int(ref_stream_b * (0.85 if is_4k else 0.50))
        )

    res = {
        "free_temp_gb": round(free_temp_b / (1024**3), 1),
        "allow_premux": False,
        "premux_skip_reason": "",
        "allow_staging": bool(do_staging and not use_relay_mode),
        "staging_skip_reason": "",
        "allow_local_write": bool(use_local_write),
        "direct_to_outputs": False,
        "direct_outputs_reason": "",
        "is_net_fallback": False,
        "net_fallback_reason": "",
    }

    if is_disc and smart_premux and use_local_write:
        if est_out_bytes > 0 and ref_stream_b > 0:
            req_premux_b = int(ref_stream_b * (2.0 if is_iso else 1.0)) + int(min_encode_reserve_b)
        else:
            req_premux_b = int(ref_stream_b * (2.2 if is_iso else 1.4)) + int(min_encode_reserve_b * 0.5)
        res["premux_need_gb"] = round(req_premux_b / (1024**3), 1)
        if free_temp_b >= req_premux_b:
            res["allow_premux"] = True
        else:
            res["allow_premux"] = False
            res["premux_skip_reason"] = T("wc_pre_mux_skipped_direct", f'{free_temp_b / 1024 ** 3:.1f}', f'{req_premux_b / 1024 ** 3:.1f}')

    if res["allow_staging"] and not use_relay_mode:
        req_staging_b = (0 if staging_shared else int(phys_src_bytes)) + int(min_encode_reserve_b)
        if free_temp_b < req_staging_b:
            res["allow_staging"] = False
            res["is_net_fallback"] = True
            res["staging_skip_reason"] = T("wc_local_source_staging_gb", f'{phys_src_bytes / 1024 ** 3:.1f}', f'{free_temp_b / 1024 ** 3:.1f}', f'{min_encode_reserve_b / 1024 ** 3:.1f}')
            res["net_fallback_reason"] = json.dumps({
                "kind": "staging_space",
                "free_gb": round(free_temp_b / (1024**3), 1),
                "src_gb": round(phys_src_bytes / (1024**3), 1),
                "req_gb": round(req_staging_b / (1024**3), 1),
            })

    if res["allow_local_write"] and not use_relay_mode:
        outputs_writable = bool(outputs_dir and os.path.isdir(outputs_dir))
        if free_temp_b < min_encode_reserve_b and outputs_writable:
            res["allow_local_write"] = False
            res["allow_staging"] = False
            res["allow_premux"] = False
            res["direct_to_outputs"] = True
            res["is_net_fallback"] = True
            res["direct_outputs_reason"] = T("wc_low_space_hb_temp", f'{free_temp_b / 1024 ** 3:.1f}', f'{min_encode_reserve_b / 1024 ** 3:.1f}')
            res["premux_need_gb"] = res.get("premux_need_gb") or round(min_encode_reserve_b / (1024**3), 1)
            res["net_fallback_reason"] = json.dumps({
                "kind": "direct_outputs_space",
                "free_gb": round(free_temp_b / (1024**3), 1),
                "src_gb": round(phys_src_bytes / (1024**3), 1),
                "req_gb": round(min_encode_reserve_b / (1024**3), 1),
            })

    return res


def choose_safe_postproc_temp_mkv(w_dest: str, orig_d: str) -> str:
    try:
        f_sz = os.path.getsize(w_dest) if os.path.isfile(w_dest) else 0
        w_dir = os.path.dirname(os.path.abspath(w_dest))
        _, _, free_w = shutil.disk_usage(w_dir)
        if free_w < int(f_sz * 1.15) + (2 * 1024**3) and orig_d:
            out_dir = os.path.dirname(os.path.abspath(orig_d))
            if os.path.isdir(out_dir):
                _, _, free_o = shutil.disk_usage(out_dir)
                if free_o > free_w:
                    return orig_d + ".clean.tmp.mkv"
    except Exception:
        pass
    return w_dest + ".clean.mkv"


# ==============================================================================
# 4. UDP DISCOVERY, HTTP RELAY, PROCESY A STRIKTNÍ MULTI-THREAD ECO AFINITA
# ==============================================================================
_net_info_cache = {"ts": 0.0, "url": "", "data": {}}


def get_worker_network_info(server_url: str) -> dict:
    """Skutečné IPv4 adresy tohoto stroje pro zobrazení v Manageru.
    route_ip = adresa rozhraní, přes které vede cesta k Manageru (kabel / Wi-Fi / VPN);
    ips = ostatní adresy (bez 127.x a 169.254.x), max 8; macs = adresy síťových karet pro Probudit (iface_macs). Cache 60 s. V Dockeru (bridge) to bývá 172.x –
    takovou adresu web nezobrazí a použije adresu, kterou vidí Manager."""
    now = time.time()
    if _net_info_cache["data"] and _net_info_cache["url"] == server_url and now - _net_info_cache["ts"] < 60:
        return _net_info_cache["data"]
    route_ip = ""
    try:
        pu = urllib.parse.urlparse(server_url or "")
        host = pu.hostname or ""
        port = pu.port or (443 if pu.scheme == "https" else 80)
        if host:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            try:
                s.settimeout(2.0)
                s.connect((socket.gethostbyname(host), int(port)))  # UDP connect nic neposílá, jen vybere trasu
                route_ip = s.getsockname()[0]
            finally:
                s.close()
    except Exception:
        route_ip = ""
    ips = []
    try:
        import psutil  # noqa: WPS433 – volitelné, ve workerech je
        for _nic, addrs in (psutil.net_if_addrs() or {}).items():
            for a in addrs:
                if getattr(a, "family", None) == socket.AF_INET:
                    ip = str(a.address or "")
                    if ip and not ip.startswith(("127.", "169.254.")) and ip not in ips:
                        ips.append(ip)
    except Exception:
        try:
            for inf in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
                ip = inf[4][0]
                if ip and not ip.startswith(("127.", "169.254.")) and ip not in ips:
                    ips.append(ip)
        except Exception:
            pass
    if route_ip.startswith("127."):
        route_ip = ""
    data = {"route_ip": route_ip, "ips": ips[:8], "macs": iface_macs(route_ip)}
    _net_info_cache.update(ts=now, url=server_url, data=data)
    return data


# Síťové karty Dockeru a virtuálních strojů (stejný seznam má Manager, manager_core.VIRTUAL_MACS)
VIRTUAL_MACS = ("0242", "00155d", "005056", "000c29", "000569", "0a0027", "080027", "525400")


def iface_macs(route_ip: str = "") -> list:
    """Adresy (MAC) síťových karet, přes které jde počítač probudit – běží a mají adresu IPv4; karta s cestou k Manageru první
    (2.19.0-dev.4). V kontejneru se sítí Dockeru žádná: jeho adresu přidělil Docker, kartu počítače nevidí."""
    rows = []
    try:
        import psutil
        st = psutil.net_if_stats() or {}
        for nic, addrs in (psutil.net_if_addrs() or {}).items():
            ips = [str(a.address) for a in addrs if getattr(a, "family", None) == socket.AF_INET and a.address]
            if (nic in st and not st[nic].isup) or not [x for x in ips if not x.startswith(("127.", "169.254."))]:
                continue
            for a in addrs:
                h = re.sub(r"[^0-9a-f]", "", str(a.address).lower()) if a.family == psutil.AF_LINK else ""
                if len(h) != 12 or not int(h, 16) or int(h[1], 16) & 1 or h.startswith(VIRTUAL_MACS) or (os.name != "nt" and int(h[1], 16) & 2):
                    continue
                rows.append((route_ip not in ips, ":".join(h[i:i + 2] for i in range(0, 12, 2))))
    except Exception:
        pass
    return list(dict.fromkeys(m for _, m in sorted(rows, key=lambda x: x[0])))[:4]


def send_wake(macs):
    """Magický paket (Wake-on-LAN, 2.19.0-dev.4): Manager budí jiný počítač a žádá o pomoc i připojené workery – v síti Dockeru by
    se k němu sám nedostal."""
    try:
        data = [b"\xff" * 6 + bytes.fromhex(re.sub(r"[^0-9A-Fa-f]", "", str(m))) * 16 for m in list(macs)[:8]]
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            for ip in discovery_targets():
                for d in data:
                    if len(d) == 102:
                        s.sendto(d, (ip, 9))
    except (OSError, ValueError, TypeError):
        pass


def _iface_ipv4() -> list:
    """[(adresa, maska)] síťových rozhraní počítače, která právě běží (bez 127.x a 169.254.x)."""
    out = []
    try:
        import psutil
        st = psutil.net_if_stats() or {}
        for nic, addrs in (psutil.net_if_addrs() or {}).items():
            if nic in st and not st[nic].isup:
                continue
            out += [(str(a.address), str(a.netmask or "255.255.255.0")) for a in addrs
                    if getattr(a, "family", None) == socket.AF_INET and a.address and not str(a.address).startswith(("127.", "169.254."))]
    except Exception:
        pass
    return out


def discovery_targets(known=()) -> list:
    """Kam poslat dotaz na Manager (2.17.0-dev.7): všesměrově do sítě každého rozhraní a přímo na stroje, na kterých Manager
    už odpovídal. Samotné 255.255.255.255 odešle Windows jen jedním rozhraním – se zapnutou VPN (WARP) nebo virtuální sítí
    (Hyper-V, WSL) to nemusí být domácí síť a hledání pak nic nenajde, i když Manager běží."""
    out = ["255.255.255.255"]
    for ip, mask in _iface_ipv4():
        try:
            net = ipaddress.ip_interface(f"{ip}/{mask}").network
            if net.prefixlen < 31:
                out.append(str(net.broadcast_address))
        except ValueError:
            continue
    for u in list(known or ())[:5]:
        try:
            host = urllib.parse.urlsplit(sanitize_manager_url(u)).hostname or ""
            if host:
                out.append(socket.gethostbyname(host))
        except (OSError, ValueError):
            continue
    return list(dict.fromkeys(out))


def discover_manager_udp(port: int = UDP_DISCOVERY_PORT, timeout: float = 2.5, prefer_bound: bool = True, known=()):
    sock = None
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)

        pkt = b"HB_DISCOVER_MANAGER_V1"
        targets = set(discovery_targets(known))
        try:
            s_probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s_probe.connect(("8.8.8.8", 80))
            local_ip = s_probe.getsockname()[0]
            s_probe.close()
            pts = local_ip.split(".")
            if len(pts) == 4:
                targets.add(f"{pts[0]}.{pts[1]}.{pts[2]}.255")
        except Exception:
            pass

        def _ask():
            for t_ip in targets:
                try:
                    sock.sendto(pkt, (t_ip, int(port)))
                except Exception:
                    pass

        _ask()
        again = time.time() + 1.1                       # ztracený dotaz (Wi-Fi) – jednou zopakovat; Manager odpovídá nejvýš 1× za sekundu
        bound_id = bound_manager_id() if prefer_bound else ""
        found = {}   # url -> resp
        deadline = time.time() + max(0.3, float(timeout))
        first_seen_ts = 0.0
        while True:
            rem = deadline - time.time()
            if first_seen_ts > 0.0:
                # Po první odpovědi krátce počkat (~0.6s) na případný druhý Manager v síti
                rem = min(rem, (first_seen_ts + 0.6) - time.time())
            if rem <= 0.0:
                break
            if again and not found:
                rem = min(rem, max(0.05, again - time.time()))
            sock.settimeout(max(0.05, rem))
            try:
                data, addr = sock.recvfrom(1024)
            except socket.timeout:
                if again and not found:
                    again = 0.0
                    _ask()
                    continue
                break
            except ConnectionResetError:                 # Windows: na jedné z přímo dotázaných adres nikdo neposlouchá
                continue
            try:
                resp = json.loads((data or b"{}").decode("utf-8", errors="ignore"))
            except Exception:
                continue
            if isinstance(resp, dict) and resp.get("magic") == "HB_MANAGER_HERE":
                m_port = int(resp.get("port") or port)
                m_url = f"http://{addr[0]}:{m_port}"
                if m_url not in found:
                    found[m_url] = resp
                    if first_seen_ts == 0.0:
                        first_seen_ts = time.time()
                # Pokud odpověděl přesně náš navázaný Manager, můžeme skončit hned
                if bound_id and str(resp.get("manager_id") or "").strip() == bound_id:
                    break

        if found:
            chosen_url = None
            chosen_resp = None
            if bound_id:
                for u, r in found.items():
                    if str(r.get("manager_id") or "").strip() == bound_id:
                        chosen_url, chosen_resp = u, r
                        break
                if chosen_url is None:
                    # Pokud známe manager_id všech odpovídajících a žádný není náš navázaný, cizí Manager nevnucovat
                    all_have_id = all(bool(str(r.get("manager_id") or "").strip()) for r in found.values())
                    if all_have_id:
                        return None, {"_foreign_managers": list(found.keys())}
            if chosen_url is None:
                chosen_url = sorted(found.keys())[0]
                chosen_resp = found[chosen_url]
            out_resp = dict(chosen_resp)
            if len(found) > 1:
                out_resp["_all_managers"] = sorted(found.keys())
            if out_resp.get("ui_lang") in ("en", "cs"):
                set_worker_lang(out_resp["ui_lang"])
            return chosen_url, out_resp
    except Exception:
        pass
    finally:
        if sock:
            try:
                sock.close()
            except Exception:
                pass
    return None, None


# PŘENOS PŘES MANAGER (HTTP relay). Od 2.16.0-dev.20 se zapíná sám u workeru bez sdílených složek, proto musí přežít výpadek
# sítě i restart Manageru: stahování naváže tam, kde skončilo (Range), a hotový film se nahrává po částech. Část má i druhý
# důvod – proxy před Managerem omezuje velikost jednoho požadavku (Cloudflare 100 MB, nginx ve výchozím nastavení 1 MB)
# a celý film by nikdy nepustila. Když část neprojde, zkusí se menší.
RELAY_PART_SIZES = (64 * 1024 ** 2, 16 * 1024 ** 2, 4 * 1024 ** 2, 1024 ** 2)
RELAY_CHUNK = 1024 ** 2
RELAY_STALL_S = 300               # tak dlouho bez jediného přeneseného bajtu se přenos zkouší znovu (Manager na worker čeká stejně)
RELAY_TIMEOUT = (15, 90)          # navázání spojení, čekání na další data
RELAY_REMOTE_CHECK_S = 12         # jak často se ptát Manageru, jestli úlohu mezitím nikdo nezrušil
_RELAY_TODO = {}                  # id úlohy → kolik zdroje se ještě stáhne; s tímhle místem v Temp už další úloha počítat nesmí
_relay_todo_lock = threading.Lock()


class RelayRefused(RuntimeError):
    """Náš Manager přenos odmítl (úloha patří jinému workeru, zdroj zmizel) – opakovat nemá smysl."""


def _relay_error_text(e) -> str:
    """Důvod přerušeného přenosu do logu – výjimky knihovny requests jsou dlouhé a pro uživatele nesrozumitelné."""
    if isinstance(e, requests.exceptions.Timeout):
        return T('w_relay_err_timeout')
    t = str(e)
    if t.startswith("HTTP "):                         # odpověď proxy nebo startujícího Manageru
        return t[:40]
    return T('w_relay_err_conn') if isinstance(e, requests.exceptions.RequestException) else t[:160]


RELAY_RESTARTS_MAX = 5                         # pokusy po sobě bez nových bajtů, pak chyba přenosu (2.16.0-dev.30)


class _RelayRetry:
    """Opakování přenosu po výpadku s rostoucí pauzou; po RELAY_STALL_S bez pokroku pustí poslední chybu dál."""

    def __init__(self, job_id, is_cancelled_fn, log_fn=None):
        self.job_id, self.cancelled, self.log = job_id, is_cancelled_fn, log_fn
        self.progress()

    def progress(self):
        self.last, self.n = time.time(), 0

    def again(self, err):
        if time.time() - self.last > RELAY_STALL_S:
            raise err
        if self.n == 0 and self.log:
            self.log(T('w_relay_retry', self.job_id, _relay_error_text(err)))
        self.n += 1
        t_end = time.time() + min(15.0, 2.0 ** self.n)
        while time.time() < t_end:
            if self.cancelled(False):
                raise InterruptedError("Cancelled")
            time.sleep(0.25)


def _relay_check(resp, is_cancelled_fn, ok=(200, 206)):
    """Odpověď Manageru na přenos: v pořádku → nic; odmítnutí od našeho Manageru → RelayRefused (zrušená úloha →
    InterruptedError); cokoli jiného (chyba proxy, restart Manageru) → chyba, po které se přenos zkusí znovu."""
    if resp.status_code in REDIRECT_CODES:
        _learn_manager_redirect(str(resp.url).split("?")[0], resp)       # příští pokus půjde rovnou na novou adresu
        raise requests.exceptions.ConnectionError(f"HTTP {resp.status_code}")
    if not check_manager_identity(resp):
        raise ManagerMismatchError(T('w_mgr_bind_refused', foreign_manager_id() or "-"))
    if resp.status_code in ok:
        if not str(resp.headers.get("X-HB-Manager-Id") or "").strip() and _is_gateway_html_response(resp):
            raise requests.exceptions.ConnectionError("Gateway/login HTML response instead of HB Manager API")
        return
    if is_own_manager_refusal(resp, (400, 403, 404, 409, 410, 416)):
        if is_cancelled_fn(True):
            raise InterruptedError("Cancelled")
        raise RelayRefused(f"HTTP Relay refused by the Manager ({resp.status_code}): {resp.text[:160]}")
    raise requests.exceptions.ConnectionError(f"HTTP {resp.status_code}")


def _is_disk_full(e) -> bool:
    return isinstance(e, OSError) and (getattr(e, "errno", None) == errno.ENOSPC or getattr(e, "winerror", None) == 112)


def relay_download_source_to_temp(manager_url: str, job_id: int, worker_name: str, dst_dir: str, is_cancelled_fn, on_progress_fn, log_fn=None) -> str:
    """Stáhne zdroj úlohy od Manageru (soubor, nebo celou složku disku) do dst_dir a vrátí jeho cestu."""
    sess = requests.Session()
    sess.headers.update(worker_auth_headers())
    retry = _RelayRetry(job_id, is_cancelled_fn, log_fn)
    base = f"{manager_url}/api/jobs/{job_id}"
    try:
        while True:
            try:
                r_info = sess.get(manager_url_now(f"{base}/relay_source_info"), params={"worker_name": worker_name}, timeout=RELAY_TIMEOUT, allow_redirects=False)
                _relay_check(r_info, is_cancelled_fn)
                info = r_info.json()
                break
            except (InterruptedError, ManagerMismatchError, RelayRefused):
                raise
            except Exception as e:
                retry.again(e)
        retry.progress()

        is_dir = bool(info.get("is_dir"))
        # jména z odpovědi nikdy nesmí vést mimo dočasnou složku úlohy
        base_name = os.path.basename(str(info.get("base_name") or "").replace("\\", "/")).strip(" .") or f"job_{job_id}_src"
        tot_bytes = int(info.get("total_bytes") or 0)
        files_list = info.get("files") or []
        if not files_list:
            raise RuntimeError("HTTP Relay: empty source file list")

        os.makedirs(dst_dir, exist_ok=True)
        if tot_bytes > 0:
            gb = 1024 ** 3
            need_b = tot_bytes + min(10 * gb, tot_bytes // 4) + gb // 2     # zdroj a místo na převod
            with _relay_todo_lock:
                try:
                    free_b = shutil.disk_usage(dst_dir).free - sum(v for k, v in _RELAY_TODO.items() if k != job_id)
                except OSError:
                    free_b = need_b
                if free_b < need_b:
                    raise OSError(errno.ENOSPC, T('w_relay_no_space', f'{max(0, free_b) / gb:.1f}', f'{need_b / gb:.1f}', f'{tot_bytes / gb:.1f}'))
                _RELAY_TODO[job_id] = tot_bytes
        done_b = 0                                    # bajty hotových souborů
        t0 = last_remote = time.time()

        def _inside(root: str, rel) -> str:
            rp = str(rel or "").lstrip("\\/")
            p = os.path.normpath(os.path.join(root, rp))
            if not rp or not path_is_within(root, p):
                raise RuntimeError(f"HTTP Relay: invalid file path in source list: {rp[:120]}")
            return p

        def _dl_one(rel_p: str, local_dst: str, size: int):
            nonlocal done_b, last_remote
            os.makedirs(os.path.dirname(local_dst), exist_ok=True)
            prms = {"worker_name": worker_name}
            if rel_p:
                prms["rel_path"] = rel_p
            got, etag, best, stuck = 0, "", 0, 0
            while True:
                recv = 0
                try:
                    with sess.get(manager_url_now(f"{base}/relay_download"), params=prms, stream=True, timeout=RELAY_TIMEOUT, allow_redirects=False,
                                  headers={"Range": f"bytes={got}-", "If-Range": etag} if got and etag else None) as resp:
                        _relay_check(resp, is_cancelled_fn)
                        if resp.status_code != 206:
                            got = 0                   # zdroj se mezitím vyměnil, nebo starší Manager navázat neumí – znovu od začátku
                            # celý soubor jiné velikosti = zdroj se změnil (třeba se teprve kopíruje): chyba hned, jako když
                            # Manager navázání odmítne (416). Za proxy bez ETag by se jinak stahoval pořád dokola (2.16.0-dev.30)
                            cl = str(resp.headers.get("Content-Length") or "").strip()
                            if cl.isdigit() and size > 0 and int(cl) != size and \
                                    str(resp.headers.get("Content-Encoding") or "identity").strip().lower() == "identity":
                                raise RelayRefused(f"HTTP Relay: source changed size ({size} -> {cl} bytes)")
                        etag = str(resp.headers.get("ETag") or "")
                        with open(local_dst, "r+b" if got else "wb", buffering=16 * 1024 * 1024) as wf:
                            wf.seek(got)
                            for chunk in resp.iter_content(chunk_size=RELAY_CHUNK * 4):
                                now_t = time.time()
                                chk_r = (now_t - last_remote) >= RELAY_REMOTE_CHECK_S
                                if chk_r:
                                    last_remote = now_t
                                if is_cancelled_fn(chk_r):
                                    raise InterruptedError("Cancelled")
                                if not chunk:
                                    continue
                                wf.write(chunk)
                                got += len(chunk)
                                recv += len(chunk)
                                retry.progress()
                                elap = max(0.001, now_t - t0)
                                copied = done_b + got
                                _RELAY_TODO[job_id] = max(0, tot_bytes - copied)
                                on_progress_fn((copied / tot_bytes) * 100.0 if tot_bytes > 0 else 0.0,
                                               (copied / elap) / (1024 * 1024), copied, int(elap), now_t)
                    if got >= size:
                        done_b += got
                        return
                    raise requests.exceptions.ConnectionError(f"incomplete download ({got} of {size} bytes)")
                except (InterruptedError, ManagerMismatchError, RelayRefused):
                    raise
                except Exception as e:
                    if _is_disk_full(e):
                        raise
                    # pokus, který data dostal, ale nedošel dál než ty předchozí (stále znovu od začátku), se počítá – jinak
                    # by stahování stejných bajtů pořád dokola nikdy neskončilo; výpadek bez dat hlídá RELAY_STALL_S (2.16.0-dev.30)
                    if got > best:
                        best, stuck = got, 0
                    elif recv:
                        stuck += 1
                        if stuck >= RELAY_RESTARTS_MAX:
                            raise
                    retry.again(e)

        if not is_dir:
            target_f = os.path.join(dst_dir, base_name)
            _dl_one("", target_f, int(files_list[0].get("size") or 0))
            for f_entry in info.get("subtitles") or []:   # titulky ze souboru z editoru – najde je remap_external_subtitles
                _dl_one(str(f_entry.get("rel_path") or ""), _inside(dst_dir, f_entry.get("rel_path")), int(f_entry.get("size") or 0))
            return target_f

        target_root = os.path.join(dst_dir, base_name)
        os.makedirs(target_root, exist_ok=True)
        for f_entry in files_list:
            _dl_one(str(f_entry.get("rel_path") or ""), _inside(target_root, f_entry.get("rel_path")), int(f_entry.get("size") or 0))
        return target_root
    finally:
        with _relay_todo_lock:
            _RELAY_TODO.pop(job_id, None)
        sess.close()


class _RelayPart:
    """Část souboru jako tělo požadavku. Délka jde v hlavičce předem (proxy část hned přijme, nebo odmítne), data po 1 MB."""

    def __init__(self, path: str, offset: int, length: int, is_cancelled_fn, on_bytes_fn):
        self.path, self.offset, self.length = path, offset, length
        self._cancelled_fn, self._on_bytes = is_cancelled_fn, on_bytes_fn
        self.cancelled = False

    def __len__(self):
        return self.length

    def __iter__(self):
        left = self.length
        with open(self.path, "rb") as f:
            f.seek(self.offset)
            while left > 0:
                if self._cancelled_fn(False):
                    self.cancelled = True          # requests by z výjimky udělaly chybu spojení
                    raise InterruptedError("Cancelled")
                buf = f.read(min(RELAY_CHUNK, left))
                if not buf:
                    raise EOFError(f"file is shorter than expected: {self.path}")
                left -= len(buf)
                yield buf
                self._on_bytes(len(buf))


def relay_upload_output_to_manager(manager_url: str, job_id: int, worker_name: str, local_file: str, dest_filename: str, subfolder: str, is_cancelled_fn, on_progress_fn, log_fn=None) -> dict:
    """Nahraje hotový film do Outputs Manageru po částech. Po výpadku (i po restartu workeru nebo Manageru) pokračuje od
    místa, které Manager opravdu má uložené. Vrací {"final_dest_path": …}."""
    size = os.path.getsize(local_file) if local_file and os.path.isfile(local_file) else 0
    if size <= 0:
        raise RuntimeError(f"Relay upload source missing: {local_file}")
    st = os.stat(local_file)
    # stejný soubor = stejné označení, takže se dá navázat; znovu převedený film dostane jiné a začne od nuly
    uid = hashlib.sha256(f"{worker_name}|{job_id}|{size}|{st.st_mtime_ns}".encode("utf-8")).hexdigest()[:8]
    url = f"{manager_url}/api/jobs/{job_id}/relay_upload"
    prms = {"worker_name": worker_name, "dest_filename": dest_filename, "subfolder": subfolder or "", "expected_size": size,
            "upload_id": uid}
    sess = requests.Session()
    sess.headers.update(worker_auth_headers())
    retry = _RelayRetry(job_id, is_cancelled_fn, log_fn)
    got = None                                        # kolik bajtů Manager má; None = zeptat se
    best = -1                                         # nejvíc, co kdy měl (pokrok)
    first = None                                      # odkud se začínalo (rychlost jen z toho, co se opravdu poslalo)
    sent = 0                                          # poslané bajty rozdělané části
    lvl = 0
    t0 = last_remote = time.time()

    def _on_bytes(n: int):
        nonlocal sent
        sent += n
        now_t = time.time()
        elap = max(0.001, now_t - t0)
        pos = min(size, got + sent)
        on_progress_fn(pos * 100.0 / size, ((pos - first) / elap) / (1024 * 1024), pos, int(elap), now_t)

    try:
        while True:
            now_t = time.time()
            chk_r = now_t - last_remote >= RELAY_REMOTE_CHECK_S
            if chk_r:
                last_remote = now_t
            if is_cancelled_fn(chk_r):
                raise InterruptedError("Cancelled")
            body = None
            try:
                if got is None:
                    r = sess.get(manager_url_now(url), params=prms, timeout=RELAY_TIMEOUT, allow_redirects=False)
                    if r.status_code == 405 and check_manager_identity(r):
                        return _relay_upload_whole(sess, manager_url_now(url), prms, local_file, size, is_cancelled_fn, on_progress_fn)
                    _relay_check(r, is_cancelled_fn)
                    d = r.json()
                    if d.get("done"):
                        return d                      # minule se ztratila jen odpověď, film už v Outputs je
                    got = int(d.get("received") or 0)
                    if got > best:                    # část se sice přerušila, ale kus z ní Manager uložil
                        best = got
                        retry.progress()
                    first = got if first is None else min(first, got)
                sent = 0
                # všechno už Manager má (přerušilo se až dokončení) → prázdný požadavek, jen ať soubor pojmenuje
                body = _RelayPart(local_file, got, min(RELAY_PART_SIZES[lvl], size - got), is_cancelled_fn, _on_bytes)
                r = sess.put(manager_url_now(url), params=dict(prms, offset=got), data=body if body.length else b"", timeout=(RELAY_TIMEOUT[0], 300), allow_redirects=False,
                             headers={"Content-Type": "application/octet-stream"})
                if r.status_code == 413 and lvl < len(RELAY_PART_SIZES) - 1:
                    lvl += 1                          # proxy takhle velký požadavek nepustí
                    continue
                if r.status_code == 507:
                    raise OSError(errno.ENOSPC, "No space left in Outputs of the Manager")
                _relay_check(r, is_cancelled_fn)
                d = r.json()
                if d.get("done") or d.get("final_dest_path"):
                    return d
                got = best = int(d["received"])
                retry.progress()
            except (InterruptedError, ManagerMismatchError, RelayRefused):
                raise
            except Exception as e:
                if body is not None and body.cancelled:
                    raise InterruptedError("Cancelled") from None
                if _is_disk_full(e) or isinstance(e, EOFError):
                    raise
                # Některé proxy velký požadavek neodmítnou slovy, ale rovnou zavřou spojení – podruhé proto menší část.
                if body is not None and retry.n >= 1 and lvl < len(RELAY_PART_SIZES) - 1:
                    lvl += 1
                got = None
                retry.again(e)
    finally:
        sess.close()


def _relay_upload_whole(sess, url: str, prms: dict, local_file: str, size: int, is_cancelled_fn, on_progress_fn) -> dict:
    """Manager starší než 2.16.0-dev.20 (po návratu na předchozí verzi): celý film jedním požadavkem jako dřív."""
    t0, sent = time.time(), 0

    def _on_bytes(n: int):
        nonlocal sent
        sent += n
        now_t = time.time()
        elap = max(0.001, now_t - t0)
        on_progress_fn(sent * 100.0 / size, (sent / elap) / (1024 * 1024), sent, int(elap), now_t)

    body = _RelayPart(local_file, 0, size, is_cancelled_fn, _on_bytes)
    try:
        r = sess.put(url, params={k: v for k, v in prms.items() if k != "upload_id"}, data=body, timeout=(15, 600), allow_redirects=False,
                     headers={"Content-Type": "application/octet-stream"})
    except Exception:
        if body.cancelled:
            raise InterruptedError("Cancelled") from None
        raise
    _relay_check(r, is_cancelled_fn)
    return r.json()


def inputs_match_manager(in_dir: str, init_data: dict) -> bool:
    """Handshake: vidí worker ve své složce Inputs totéž co Manager? Manager do Inputs nic nezapisuje –
    pošle vzorek souborů (cesta + velikost) a worker spočítá shody (aspoň 3, nebo všechny při menším vzorku).
    Prázdné Inputs Manageru = shoda jen s prázdnými Inputs workeru. Bez vzorku = nic k porovnání (shoda)."""
    if not in_dir or not os.path.isdir(in_dir):
        return False
    d = init_data if isinstance(init_data, dict) else {}
    files = d.get("sample_inputs_files")
    if isinstance(files, list):
        if not files:
            try:
                return not any(not n.startswith(".") for n in os.listdir(in_dir))
            except Exception:
                return False
        tested = hits = 0
        for it in files[:24]:
            if not isinstance(it, dict):
                continue
            parts = [x for x in str(it.get("path") or "").replace("\\", "/").split("/") if x]
            if not parts or any(x in (".", "..") for x in parts):
                continue
            tested += 1
            try:
                fp = os.path.join(in_dir, *parts)
                if os.path.isfile(fp) and os.path.getsize(fp) == int(it.get("size", -1)):
                    hits += 1
            except Exception:
                pass
        return tested > 0 and hits >= min(3, tested)
    return True


# ------------------------------------------------------------------------------
# VÝSTUP: NIKDY NEPŘEPSAT EXISTUJÍCÍ SOUBOR V OUTPUTS A NIKDY NEZAPSAT DO INPUTS
# Existuje-li cílový soubor, nový dostane jméno „Název [ID 1234].mkv“ (pak „[ID 1234-2]“ …).
# Skutečné jméno jde do logu a jako final_dest_path do Manageru. Stejná pravidla má relay v Manageru.
# ------------------------------------------------------------------------------
_ID_SUFFIX_RE = re.compile(r" \[ID \d+(?:-\d+)?\]$")


def get_disk_free_gb(path: str) -> float:
    """Volné místo ve složce v GB; -1.0, když ho nejde zjistit (volající pak místo nehlídá)."""
    try:
        return shutil.disk_usage(path).free / (1024 ** 3)
    except Exception:
        return -1.0


def free_output_path(dest_path: str, job_id) -> str:
    """Cesta, která nic nepřepíše: dest_path, nebo (když už existuje) varianta s „[ID <úloha>]“."""
    if not dest_path or not os.path.lexists(dest_path):
        return dest_path
    stem, ext = os.path.splitext(dest_path)
    stem = _ID_SUFFIX_RE.sub("", stem)
    for n in range(1, 1000):
        cand = f"{stem} [ID {job_id}]{ext}" if n == 1 else f"{stem} [ID {job_id}-{n}]{ext}"
        if not os.path.lexists(cand):
            return cand
    raise RuntimeError(f"No free output file name for {dest_path}")


# Vlastník a práva filmů v Outputs (2.20.0-dev.14). Linux worker běží v kontejneru jako root. Když Outputs leží na tomtéž stroji (Unraid,
# TrueNAS), film by patřil rootovi a přes síť by ho uživatel nepřejmenoval ani nesmazal. PUID, PGID a UMASK znamenají totéž co u jiných
# kontejnerů; bez nich se nemění nic. Platí jen pro hotový film a pro složky, které v Outputs založil worker sám.
def share_env(env=None) -> tuple:
    """(uid, gid, umask, [co nejde použít]) podle PUID, PGID a UMASK; nezadané = -1, -1, None."""
    env, out, bad = os.environ if env is None else env, [], []
    for k, base, top in (("PUID", 10, 2 ** 31 - 1), ("PGID", 10, 2 ** 31 - 1), ("UMASK", 8, 0o777)):
        raw, v = str(env.get(k) or "").strip(), None
        try:
            v = int(raw, base) if raw else None
        except ValueError:
            v = -1
        if v is not None and not 0 <= v <= top:
            v = None
            bad.append(f"{k}={raw[:20]}")
        out.append(v)
    return -1 if out[0] is None else out[0], -1 if out[1] is None else out[1], out[2], bad


def share_output(path: str, mode: int = 0o666) -> None:
    """Hotový film nebo nová složka v Outputs dostane vlastníka a práva podle PUID, PGID a UMASK. Síťová složka to smí odmítnout, film je
    i tak uložený."""
    uid, gid, mask, _bad = share_env()
    if os.name == "nt" or (uid < 0 and gid < 0 and mask is None):
        return
    try:
        if uid >= 0 or gid >= 0:
            os.chown(path, uid, gid)
    except OSError:
        pass
    try:
        if mask is not None:
            os.chmod(path, mode & ~mask)
    except OSError:
        pass


def make_output_dir(folder: str) -> None:
    """Složka pro film v Outputs i s chybějícími složkami nad ní. Vlastníka a práva dostanou jen ty, které teď vznikly."""
    new, d = [], folder
    while d and not os.path.isdir(d) and os.path.dirname(d) != d:
        new.append(d)
        d = os.path.dirname(d)
    os.makedirs(folder, exist_ok=True)
    for d in reversed(new):
        share_output(d, 0o777)


def place_output_file(tmp_path: str, dest_path: str, job_id, own: bool = False) -> str:
    """Přesune hotový dočasný soubor na místo bez přepsání cizího souboru, dá mu vlastníka a práva (share_output) a vrátí skutečnou cestu.
    own=True: dest_path si tato úloha vybrala už při předchozím pokusu → svůj soubor smí atomicky nahradit."""
    final_p = _place_output_file(tmp_path, dest_path, job_id, own)
    share_output(final_p)
    return final_p


def _place_output_file(tmp_path: str, dest_path: str, job_id, own: bool) -> str:
    if own:
        os.replace(tmp_path, dest_path)
        return dest_path
    final_p = dest_path
    for _ in range(25):
        if os.path.lexists(final_p):
            final_p = free_output_path(final_p, job_id)
        if os.name == "nt":
            try:
                os.rename(tmp_path, final_p)
                return final_p
            except FileExistsError:
                final_p = free_output_path(final_p, job_id)
                continue
        else:
            # POSIX: os.link + os.unlink atomicky odmítne přepis existujícího cíle (FileExistsError)
            try:
                os.link(tmp_path, final_p)
                try:
                    os.unlink(tmp_path)
                except Exception:
                    pass
                return final_p
            except FileExistsError:
                final_p = free_output_path(final_p, job_id)
                continue
            except OSError:
                # SMB/CIFS/FAT bez podpory hardlinků → pád na rename po nové kontrole
                if os.path.lexists(final_p):
                    final_p = free_output_path(final_p, job_id)
                os.rename(tmp_path, final_p)
                return final_p
    raise RuntimeError(f"Could not atomically place output file without overwrite: {dest_path}")


# ------------------------------------------------------------------------------
# SLOŽKA VÝSTUPU Z NOVÝCH ÚLOH (2.16.0-dev.5): film s bonusy se zapisuje do své složky, bonusy do podsložek podle
# cílové knihovny („Název (Rok)/Featurettes“). Manager posílá relativní cestu (out_dir, nejvýš 2 úrovně); worker ji
# znovu zkontroluje – nic mimo Outputs, názvy bezpečné i pro Windows. Úloha bez out_dir = výstup do Outputs jako dřív.
# ------------------------------------------------------------------------------
OUT_DIR_MAX_DEPTH = 2
_WIN_RESERVED_NAMES = ({"CON", "PRN", "AUX", "NUL"} | {f"COM{i}" for i in range(1, 10)} | {f"LPT{i}" for i in range(1, 10)}
                       | {"COM¹", "COM²", "COM³", "LPT¹", "LPT²", "LPT³"})


def safe_out_dir_part(s: str) -> str:
    """Jedna část složky výstupu: zakázané znaky pryč, bez teček a mezer na konci (Windows), rezervované názvy
    (CON, NUL, COM1 …) s podtržítkem, nejvýš 120 znaků. Prázdný výsledek = neplatná část."""
    s = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", str(s or "")).strip()
    s = s[:120].rstrip(". ").strip()
    if not s or s in (".", ".."):
        return ""
    # S7 (2.16.0-dev.16, AUD-2.2): Windows bere za název část před první tečkou bez mezer na konci („CON.2024“,
    # „CON .2024“) – podtržítko hned za ni; dřív „CON.2024_“ a vytvoření složky na Windows / SMB selhalo
    stem = s.split(".", 1)[0].rstrip(" ")
    if stem.upper() in _WIN_RESERVED_NAMES:
        s = s[:len(stem)] + "_" + s[len(stem):]
    return s


def job_output_subdir(raw) -> list:
    """Relativní složka výstupu úlohy → části cesty. Prázdná, neplatná (absolutní cesta, „..“, víc než 2 úrovně)
    = [] → výstup do Outputs jako u úloh bez složky."""
    if not raw or not isinstance(raw, str):
        return []
    txt = raw.replace("\\", "/")
    if txt.startswith("/") or re.match(r"^[A-Za-z]:", txt):
        return []
    parts = []
    for x in txt.split("/"):
        if x.strip() in ("", "."):
            continue
        if x.strip() == "..":
            return []
        p = safe_out_dir_part(x)
        if not p:
            return []
        parts.append(p)
    return parts if len(parts) <= OUT_DIR_MAX_DEPTH else []


def job_out_dir(job_resp, payload) -> list:
    """Složka výstupu úlohy: z odpovědi Manageru (out_dir), jinak z úlohy (HBCluster.out_dir)."""
    raw = job_resp.get("out_dir") if isinstance(job_resp, dict) else None
    if raw is None:
        it = payload[0] if isinstance(payload, list) and payload and isinstance(payload[0], dict) else payload
        hbo = it.get("HBCluster") if isinstance(it, dict) else None
        raw = hbo.get("out_dir") if isinstance(hbo, dict) else None
    return job_output_subdir(raw)


def _norm_real(p: str) -> str:
    return os.path.normcase(os.path.realpath(os.path.abspath(p)))


def path_is_within(root: str, path: str) -> bool:
    if not root or not path:
        return False
    try:
        r, q = _norm_real(root), _norm_real(path)
        return os.path.commonpath([r, q]) == r
    except Exception:
        return False


def output_target_refusal(dest_path: str, source_path: str, inputs_dir: str) -> str:
    """Pojistka před zápisem výstupu: cíl nesmí být zdroj úlohy ani ležet v Inputs (zdroje jsou jen pro čtení).
    Vrací přeloženou zprávu o odmítnutí, nebo "" = v pořádku."""
    if not dest_path:
        return ""
    try:
        if source_path and _norm_real(dest_path) == _norm_real(source_path):
            return T('w_out_target_is_source', dest_path)
    except Exception:
        pass
    if inputs_dir and path_is_within(inputs_dir, dest_path):
        return T('w_out_target_in_inputs', dest_path, inputs_dir)
    return ""


class WorkerLogBuffer:
    def __init__(self, maxlen: int = 200):
        self._lock = threading.Lock()
        self._pending = deque(maxlen=maxlen)

    def append(self, formatted_line: str):
        if not formatted_line:
            return
        with self._lock:
            self._pending.append(str(formatted_line).rstrip("\r\n"))

    def drain(self, max_items: int = 50) -> list:
        out = []
        with self._lock:
            while self._pending and len(out) < max_items:
                out.append(self._pending.popleft())
        return out

    def requeue(self, lines):
        """Řádky, které se nepodařilo odeslat, vrátí na začátek fronty (audit 2.14.0, nález 8). Když je fronta plná,
        zahodí se nejstarší řádky, ne ty nejnovější."""
        lines = [str(x) for x in (lines or []) if x]
        if not lines:
            return
        with self._lock:
            mx = self._pending.maxlen
            merged = lines + list(self._pending)
            self._pending = deque(merged[-mx:] if mx else merged, maxlen=mx)


def logs_delivered(resp) -> bool:
    """Dostal řádky logu z tohoto požadavku Manager? Odpověď od proxy (502, stránka s chybou) ani odmítnutí workeru, který
    čeká na schválení, se nepočítá – řádky se pošlou znovu. Jiná odpověď Manageru ano, i chybová: kdyby ji způsobil
    sám některý řádek, posílal by se pořád dokola a worker by se Manageru už nikdy neohlásil."""
    if resp.status_code == 200:
        return True
    return bool(str(resp.headers.get("X-HB-Manager-Id") or "").strip()) and resp.status_code != 403


def request_not_delivered(exc) -> bool:
    """Požadavek se k Manageru vůbec nedostal (spojení se nenavázalo nebo spadlo) – řádky logu z něj se pošlou znovu.
    Vypršení čekání na odpověď se nepočítá: Manager je mohl přijmout a v logu by byly dvakrát."""
    try:
        import requests as _rq
        if isinstance(exc, _rq.exceptions.ReadTimeout):
            return False
        return isinstance(exc, _rq.exceptions.ConnectionError)
    except Exception:
        return False


if os.name == "nt":
    class _PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD),
            ("th32DefaultHeapID", ctypes.c_size_t),
            ("th32ModuleID", wintypes.DWORD),
            ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD),
            ("pcPriClassBase", ctypes.c_long),
            ("dwFlags", wintypes.DWORD),
            ("szExeFile", wintypes.WCHAR * 260),
        ]

    class _THREADENTRY32(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("cntUsage", wintypes.DWORD),
            ("th32ThreadID", wintypes.DWORD),
            ("th32OwnerProcessID", wintypes.DWORD),
            ("tpBasePri", ctypes.c_long),
            ("tpDeltaPri", ctypes.c_long),
            ("dwFlags", wintypes.DWORD),
        ]


def get_process_tree_pids(root_pid: int) -> list:
    if not root_pid or root_pid <= 0:
        return []
    if os.name == "nt":
        visited = [int(root_pid)]
        seen = {int(root_pid)}
        try:
            k32 = ctypes.windll.kernel32
            k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
            h_snap = k32.CreateToolhelp32Snapshot(0x00000002, 0)  # TH32CS_SNAPPROCESS
            if h_snap and h_snap != wintypes.HANDLE(-1).value:
                pe = _PROCESSENTRY32W()
                pe.dwSize = ctypes.sizeof(_PROCESSENTRY32W)
                parent_map = {}
                if k32.Process32FirstW(h_snap, ctypes.byref(pe)):
                    while True:
                        parent_map.setdefault(int(pe.th32ParentProcessID), []).append(int(pe.th32ProcessID))
                        if not k32.Process32NextW(h_snap, ctypes.byref(pe)):
                            break
                k32.CloseHandle(h_snap)
                q = [int(root_pid)]
                while q:
                    curr = q.pop(0)
                    for ch in parent_map.get(curr, []):
                        if ch not in seen:
                            seen.add(ch)
                            visited.append(ch)
                            q.append(ch)
        except Exception:
            pass
        return visited

    if not os.path.isdir("/proc"):
        return [int(root_pid)]

    visited = []
    queue_pids = [int(root_pid)]
    seen = {int(root_pid)}

    while queue_pids:
        curr = queue_pids.pop(0)
        visited.append(curr)
        task_dir = f"/proc/{curr}/task"
        if os.path.isdir(task_dir):
            try:
                for tid in os.listdir(task_dir):
                    ch_file = os.path.join(task_dir, tid, "children")
                    if os.path.isfile(ch_file):
                        with open(ch_file, "r", encoding="utf-8", errors="ignore") as f:
                            for tok in f.read().split():
                                if tok.isdigit():
                                    cpid = int(tok)
                                    if cpid not in seen:
                                        seen.add(cpid)
                                        queue_pids.append(cpid)
            except Exception:
                pass

    if len(visited) == 1:
        try:
            parent_map = {}
            for entry in os.listdir("/proc"):
                if entry.isdigit():
                    pid_i = int(entry)
                    try:
                        with open(f"/proc/{pid_i}/stat", "r", encoding="utf-8", errors="ignore") as sf:
                            st = sf.read()
                        rpar = st.rfind(")")
                        if rpar != -1:
                            flds = st[rpar + 2:].split()
                            if len(flds) >= 2 and flds[1].isdigit():
                                ppid_i = int(flds[1])
                                parent_map.setdefault(ppid_i, []).append(pid_i)
                    except Exception:
                        pass
            q2 = [int(root_pid)]
            while q2:
                curr = q2.pop(0)
                for ch_pid in parent_map.get(curr, []):
                    if ch_pid not in seen:
                        seen.add(ch_pid)
                        visited.append(ch_pid)
                        q2.append(ch_pid)
        except Exception:
            pass

    return visited


_HYBRID_CPU_CACHE = None


def _parse_linux_cpulist(spec: str) -> list:
    out = []
    for part in str(spec or "").split(","):
        p = part.strip()
        if not p:
            continue
        if "-" in p:
            a, _, b = p.partition("-")
            if a.strip().isdigit() and b.strip().isdigit():
                s_i, e_i = int(a.strip()), int(b.strip())
                if e_i >= s_i and (e_i - s_i) <= 1024:
                    out.extend(range(s_i, e_i + 1))
        elif p.isdigit():
            out.append(int(p))
    return sorted(set(out))


def normalize_custom_cores(raw_cores, total_threads: int = 0) -> list:
    max_t = int(total_threads) if (total_threads and int(total_threads) > 0) else max(1, int(os.cpu_count() or 1))
    if raw_cores is None:
        return []
    if isinstance(raw_cores, str):
        s = raw_cores.strip()
        if not s:
            return []
        if s.startswith("[") and s.endswith("]"):
            try:
                raw_cores = json.loads(s)
            except Exception:
                raw_cores = _parse_linux_cpulist(s.strip("[]"))
        else:
            raw_cores = _parse_linux_cpulist(s)
    if not isinstance(raw_cores, (list, tuple, set)):
        return []
    out = []
    for item in raw_cores:
        try:
            idx = int(item)
            if 0 <= idx < max_t:
                out.append(idx)
        except (TypeError, ValueError):
            continue
    return sorted(set(out))


def normalize_cpu_arch(raw=None) -> str:
    """Architektura procesoru tak, jak ji worker hlásí Manageru (diag["arch"]).

    'amd64' = x86-64 (Intel / AMD), 'arm64' = 64bitový ARM (aarch64), 'arm' = 32bitový ARM,
    '386' = 32bitové x86, jinak zjednodušený název z platform.machine().
    Podpora ARM (2.13.0, krok 1): Manager podle toho pozná, které centrální nástroje worker
    umí spustit. Starší workery architekturu neposílají – Manager je bere jako 'amd64'.
    """
    local = raw is None
    if local:
        try:
            import platform as _pf
            raw = _pf.machine()
        except Exception:
            raw = ""
    s = str(raw or "").strip().lower()
    import sys as _sys
    if local and _sys.maxsize <= 2**32:
        # 32bitový Python na 64bitovém jádře (machine() hlásí jádro) – 64bitové nástroje by tu nešly spustit
        if s in ("aarch64", "arm64"):
            return "arm"
        if s in ("x86_64", "amd64", "x64", "em64t", "intel64"):
            return "386"
    if s in ("x86_64", "amd64", "x64", "em64t", "intel64"):
        return "amd64"
    # Jen 64bitový ARM little-endian (aarch64) umí spustit sadu linux_arm64. armv8l = 32bitové prostředí na
    # 64bitovém jádře, aarch64_be = big-endian → "arm" (centrální sadu nemají; audit 2.13.0).
    if s in ("aarch64", "arm64"):
        return "arm64"
    if s == "arm" or s.startswith("armv") or s in ("aarch64_be", "arm64be"):
        return "arm"
    if s in ("i386", "i486", "i586", "i686", "x86"):
        return "386"
    return s or "unknown"


def detect_cpu_topology(force_refresh: bool = False) -> dict:
    """
    Detekuje kompletní topologii CPU (fyzická jádra, HT/SMT vlákna, P-Cores a E-Cores).
    Na homogenním CPU (např. klasický Ryzen / Xeon) vrací is_hybrid=False, ale přesně
    rozliší fyzická jádra (no_smt_indices) a SMT vlákna (smt_sibling_indices).
    """
    global _HYBRID_CPU_CACHE
    if _HYBRID_CPU_CACHE is not None and not force_refresh:
        return dict(_HYBRID_CPU_CACHE)

    total = max(1, int(os.cpu_count() or 1))
    e_indices = []
    p_indices = []
    no_smt_indices = []
    smt_sibling_indices = []
    physical_cores = total
    p_physical_cores = 0
    e_physical_cores = 0
    is_hybrid = False

    if os.name == "nt":
        try:
            k32 = ctypes.windll.kernel32
            buf_len = wintypes.DWORD(0)
            k32.GetLogicalProcessorInformationEx(0, None, ctypes.byref(buf_len))
            if buf_len.value > 0:
                buf = (ctypes.c_ubyte * buf_len.value)()
                if k32.GetLogicalProcessorInformationEx(0, ctypes.byref(buf), ctypes.byref(buf_len)):
                    raw = bytes(buf[:buf_len.value])
                    off = 0
                    ptr_sz = ctypes.sizeof(ctypes.c_size_t)
                    rec_sz = ptr_sz + 8
                    entries = []
                    while off + 8 <= len(raw):
                        rel = int.from_bytes(raw[off:off + 4], "little")
                        sz = int.from_bytes(raw[off + 4:off + 8], "little")
                        if sz <= 0 or off + sz > len(raw):
                            break
                        if rel == 0 and off + 32 <= off + sz:
                            eff_cls = raw[off + 9]
                            grp_cnt = int.from_bytes(raw[off + 30:off + 32], "little")
                            g_off = off + 32
                            cpus_here = []
                            for _ in range(grp_cnt):
                                if g_off + rec_sz <= off + sz:
                                    mask_v = int.from_bytes(raw[g_off:g_off + ptr_sz], "little")
                                    grp = int.from_bytes(raw[g_off + ptr_sz:g_off + ptr_sz + 2], "little")
                                    if grp == 0:
                                        for bit in range(64):
                                            if mask_v & (1 << bit):
                                                cpus_here.append(bit)
                                g_off += rec_sz
                            if cpus_here:
                                cpus_sorted = sorted(set(cpus_here))
                                entries.append((eff_cls, cpus_sorted))
                                no_smt_indices.append(cpus_sorted[0])
                                if len(cpus_sorted) > 1:
                                    smt_sibling_indices.extend(cpus_sorted[1:])
                        off += sz
                    if entries:
                        physical_cores = len(entries)
                    classes = sorted({e[0] for e in entries})
                    if len(classes) >= 2:
                        min_cls = classes[0]
                        for eff_cls, cpus_here in entries:
                            if eff_cls == min_cls:
                                e_indices.extend(cpus_here)
                                e_physical_cores += 1
                            else:
                                p_indices.extend(cpus_here)
                                p_physical_cores += 1
                        e_indices = sorted(set(e_indices))
                        p_indices = sorted(set(p_indices))
                        is_hybrid = bool(e_indices and p_indices)
                    else:
                        p_physical_cores = physical_cores
        except Exception:
            is_hybrid = False
    else:
        base_sys = "/sys/devices/system/cpu"
        try:
            if os.path.isdir(base_sys):
                core_groups = {}
                for dn in sorted(os.listdir(base_sys)):
                    if dn.startswith("cpu") and dn[3:].isdigit():
                        cid = int(dn[3:])
                        sib_p = os.path.join(base_sys, dn, "topology", "thread_siblings_list")
                        if not os.path.isfile(sib_p):
                            sib_p = os.path.join(base_sys, dn, "topology", "core_cpus_list")
                        if os.path.isfile(sib_p):
                            with open(sib_p, "r", encoding="utf-8", errors="ignore") as f:
                                sibs = tuple(_parse_linux_cpulist(f.read()))
                            if sibs:
                                core_groups[sibs] = sibs
                            else:
                                core_groups[(cid,)] = (cid,)
                        else:
                            core_groups[(cid,)] = (cid,)
                if core_groups:
                    physical_cores = len(core_groups)
                    for grp in sorted(core_groups.keys()):
                        no_smt_indices.append(grp[0])
                        if len(grp) > 1:
                            smt_sibling_indices.extend(grp[1:])
        except Exception:
            pass

        try:
            atom_p = "/sys/devices/cpu_atom/cpus"
            if os.path.isfile(atom_p):
                with open(atom_p, "r", encoding="utf-8", errors="ignore") as f:
                    e_indices = _parse_linux_cpulist(f.read())
                if e_indices and len(e_indices) < total:
                    p_indices = [i for i in range(total) if i not in set(e_indices)]
                    is_hybrid = bool(p_indices)
        except Exception:
            pass
        if not is_hybrid:
            try:
                caps = {}
                if os.path.isdir(base_sys):
                    for dn in os.listdir(base_sys):
                        if dn.startswith("cpu") and dn[3:].isdigit():
                            cap_f = os.path.join(base_sys, dn, "cpu_capacity")
                            if os.path.isfile(cap_f):
                                with open(cap_f, "r", encoding="utf-8", errors="ignore") as f:
                                    v = f.read().strip()
                                if v.isdigit():
                                    caps[int(dn[3:])] = int(v)
                    if caps:
                        vals = sorted(set(caps.values()))
                        if len(vals) >= 2:
                            min_v = vals[0]
                            e_indices = sorted(i for i, c in caps.items() if c == min_v)
                            p_indices = sorted(i for i, c in caps.items() if c > min_v)
                            is_hybrid = bool(e_indices and p_indices)
            except Exception:
                pass
        if is_hybrid:
            e_set = set(e_indices)
            e_physical_cores = sum(1 for c in no_smt_indices if c in e_set) or len(e_indices)
            p_physical_cores = max(1, physical_cores - e_physical_cores)
        else:
            p_physical_cores = physical_cores

    no_smt_indices = sorted(set(no_smt_indices)) if no_smt_indices else list(range(total))
    smt_sibling_indices = sorted(set(smt_sibling_indices))
    has_smt = bool(len(smt_sibling_indices) > 0 or physical_cores < total)

    res = {
        "is_hybrid": bool(is_hybrid),
        "total_threads": total,
        "physical_cores": int(physical_cores),
        "has_smt": bool(has_smt),
        "e_core_indices": e_indices if is_hybrid else [],
        "p_core_indices": p_indices if is_hybrid else list(range(total)),
        "no_smt_indices": no_smt_indices,
        "smt_sibling_indices": smt_sibling_indices,
        "p_core_count": len(p_indices) if is_hybrid else total,
        "e_core_count": len(e_indices) if is_hybrid else 0,
        "p_physical_cores": int(p_physical_cores or physical_cores),
        "e_physical_cores": int(e_physical_cores if is_hybrid else 0),
    }
    _HYBRID_CPU_CACHE = dict(res)
    return res


def apply_eco_affinity_to_process_tree(root_pid: int, enable_eco=False, initial_allowed_cpus: list = None, hybrid_info: dict = None, custom_cores: list = None):
    """
    Nastaví CPU afinitu a prioritu stromu procesů podle režimu:
      - FULL (enable_eco=False nebo 'FULL'): 100% vláken, PRIORITA BELOW_NORMAL / nice 1 (od 2.16.0-dev.6, dřív 0).
      - ECO (enable_eco=True nebo 'ECO'): cores - 2 vláken, PRIORITA BELOW_NORMAL / nice 10 (BEZ Windows EcoQoS!).
      - NIGHT / HYBRID_ECO: pouze E-cores (pokud jsou dostupná, jinak polovina / cores-2 jader), priorita IDLE / nice 15.
      - CUSTOM: přesně vybraná vlákna z custom_cores, PRIORITA BELOW_NORMAL / nice 5.
    """
    if not root_pid or root_pid <= 0:
        return
    if isinstance(enable_eco, str):
        mode = enable_eco.strip().upper()
        if mode not in ("FULL", "ECO", "NIGHT", "HYBRID_ECO", "CUSTOM"):
            mode = "ECO" if mode else "FULL"
    else:
        mode = "ECO" if enable_eco else "FULL"

    hyb = hybrid_info if isinstance(hybrid_info, dict) else (detect_cpu_topology() if mode in ("HYBRID_ECO", "NIGHT", "CUSTOM") else {})
    e_cpus = list(hyb.get("e_core_indices") or []) if hyb.get("is_hybrid") else []
    tot_t = int(hyb.get("total_threads") or os.cpu_count() or 1)
    cust_list = normalize_custom_cores(custom_cores, tot_t) if mode == "CUSTOM" else []
    if mode == "CUSTOM" and not cust_list:
        mode = "FULL"
    if mode == "HYBRID_ECO" and not e_cpus:
        mode = "ECO"

    all_pids = get_process_tree_pids(root_pid)

    if os.name == "nt":
        try:
            k32 = ctypes.windll.kernel32
            k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
            k32.OpenProcess.restype = wintypes.HANDLE
            k32.SetProcessAffinityMask.argtypes = [wintypes.HANDLE, ctypes.c_size_t]
            k32.SetProcessAffinityMask.restype = wintypes.BOOL
            k32.SetPriorityClass.argtypes = [wintypes.HANDLE, wintypes.DWORD]
            k32.SetPriorityClass.restype = wintypes.BOOL
            k32.OpenThread.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
            k32.OpenThread.restype = wintypes.HANDLE
            k32.SetThreadAffinityMask.argtypes = [wintypes.HANDLE, ctypes.c_size_t]
            k32.SetThreadAffinityMask.restype = ctypes.c_size_t
            k32.CloseHandle.argtypes = [wintypes.HANDLE]

            cores = min(os.cpu_count() or 1, 64)
            f_mask = (1 << cores) - 1
            if mode == "CUSTOM" and cust_list:
                mask_int = 0
                for ci in cust_list:
                    if 0 <= ci < 64:
                        mask_int |= (1 << ci)
                if mask_int <= 0:
                    mask_int = f_mask
                prio_cls = BELOW_NORMAL_PRIORITY_CLASS
            elif mode in ("HYBRID_ECO", "NIGHT") and e_cpus:
                mask_int = 0
                for ci in e_cpus:
                    if 0 <= ci < 64:
                        mask_int |= (1 << ci)
                if mask_int <= 0:
                    mask_int = ((1 << max(1, cores - 2)) - 1) if cores >= 4 else f_mask
                prio_cls = IDLE_PRIORITY_CLASS
            elif mode == "NIGHT":
                night_c = max(1, cores // 2) if cores >= 4 else max(1, cores - 1)
                mask_int = (1 << night_c) - 1
                prio_cls = IDLE_PRIORITY_CLASS
            elif mode == "ECO":
                mask_int = ((1 << max(1, cores - 2)) - 1) if cores >= 4 else f_mask
                prio_cls = BELOW_NORMAL_PRIORITY_CLASS
            else:
                mask_int = f_mask
                prio_cls = BELOW_NORMAL_PRIORITY_CLASS
            target_mask = ctypes.c_size_t(mask_int)

            for cpid in all_pids:
                hp = k32.OpenProcess(0x0200 | 0x1000, False, int(cpid))
                if hp:
                    k32.SetProcessAffinityMask(hp, target_mask)
                    k32.SetPriorityClass(hp, prio_cls)
                    k32.CloseHandle(hp)

            pid_set = set(all_pids)
            k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
            h_snap = k32.CreateToolhelp32Snapshot(0x00000004, 0)
            if h_snap and h_snap != wintypes.HANDLE(-1).value:
                te = _THREADENTRY32()
                te.dwSize = ctypes.sizeof(_THREADENTRY32)
                if k32.Thread32First(h_snap, ctypes.byref(te)):
                    while True:
                        if int(te.th32OwnerProcessID) in pid_set:
                            ht = k32.OpenThread(0x0060, False, int(te.th32ThreadID))
                            if ht:
                                k32.SetThreadAffinityMask(ht, target_mask)
                                k32.CloseHandle(ht)
                        if not k32.Thread32Next(h_snap, ctypes.byref(te)):
                            break
                k32.CloseHandle(h_snap)
        except Exception:
            pass
    else:
        base_cpus = sorted(initial_allowed_cpus) if initial_allowed_cpus else list(range(os.cpu_count() or 1))
        base_set = set(base_cpus)
        if mode == "CUSTOM" and cust_list:
            target_cpus = {c for c in cust_list if c in base_set} or base_set
            prio_val = 5
        elif mode in ("HYBRID_ECO", "NIGHT") and e_cpus:
            target_cpus = {c for c in e_cpus if c in base_set} or base_set
            prio_val = 15
        elif mode == "NIGHT":
            night_cnt = max(1, len(base_cpus) // 2) if len(base_cpus) >= 4 else max(1, len(base_cpus) - 1)
            target_cpus = set(base_cpus[:night_cnt])
            prio_val = 15
        elif mode == "ECO":
            target_cpus = set(base_cpus[:-2] if len(base_cpus) >= 4 else base_cpus)
            prio_val = 10
        else:
            # FULL: nice 1 (2.16.0-dev.6) – servisní úloha (sken Nových úloh, nice 0) tak dostane krátce přednost; když
            # na stroji nic jiného neběží, rychlost převodu se nezmění. Snížit převodu prioritu jen na dobu skenu nejde:
            # kontejner Dockeru ji bez CAP_SYS_NICE nesmí vrátit zpět.
            target_cpus = set(base_cpus)
            prio_val = 1
        for cpid in all_pids:
            try:
                os.setpriority(os.PRIO_PROCESS, int(cpid), prio_val)
            except Exception:
                pass
            try:
                os.sched_setaffinity(int(cpid), target_cpus)
            except Exception:
                pass
            task_dir = f"/proc/{cpid}/task"
            if os.path.isdir(task_dir):
                try:
                    for tid_s in os.listdir(task_dir):
                        if tid_s.isdigit():
                            tid_i = int(tid_s)
                            try:
                                os.sched_setaffinity(tid_i, target_cpus)
                            except Exception:
                                pass
                            try:
                                os.setpriority(os.PRIO_PROCESS, tid_i, prio_val)
                            except Exception:
                                pass
                except Exception:
                    pass


def kill_process_tree(proc, wait_s: float = 5.0):
    """
    Ukončí celý strom procesů (HandBrakeCLI, ffmpeg, mkvmerge, 7zz vč. staticx potomků)
    a proces sklidí (wait), takže nevzniknou zombie procesy držící soubory v /temp.
    Na Linuxu smí spouštěč staticx nejdřív smazat rozbalenou složku v /tmp (tool_procs, 2.18.0-dev.4).
    """
    if not proc:
        return
    if tool_procs is not None:
        try:
            tool_procs.kill_tree(proc, wait_s)
            return
        except Exception:
            pass
    try:
        pid = proc.pid
        if pid:
            all_pids = get_process_tree_pids(pid)
            if os.name == "nt":
                try:
                    k32 = ctypes.windll.kernel32
                    k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
                    k32.OpenProcess.restype = wintypes.HANDLE
                    k32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
                    k32.CloseHandle.argtypes = [wintypes.HANDLE]
                    for cpid in reversed(all_pids):
                        hp = k32.OpenProcess(0x0001, False, int(cpid))  # PROCESS_TERMINATE
                        if hp:
                            k32.TerminateProcess(hp, 1)
                            k32.CloseHandle(hp)
                except Exception:
                    pass
            else:
                for cpid in reversed(all_pids):
                    try:
                        os.kill(cpid, signal.SIGKILL)
                    except Exception:
                        pass
        try:
            proc.kill()
        except Exception:
            pass
        try:
            proc.wait(timeout=wait_s)
        except Exception:
            pass
    except Exception:
        pass


def kill_process_trees(procs, wait_s: float = 5.0):
    """Víc stromů najednou se společným limitem (vypnutí workeru – docker stop čeká jen 10 s)."""
    procs = [p for p in procs if p]
    if tool_procs is not None:
        try:
            tool_procs.kill_trees(procs, wait_s)
            return
        except Exception:
            pass
    for p in procs:
        kill_process_tree(p, wait_s=min(2.0, wait_s))


def run_tool(cmd: list, **kw):
    """subprocess.run pro nástroje ze sady: po vypršení času na Linuxu skončí i program pod spouštěčem staticx (dřív běžel
    dál na pozadí a jeho složka zůstala v /tmp). Na Windows zabalené nejsou, tam stačí subprocess.run."""
    return (tool_procs.run if tool_procs is not None else subprocess.run)(cmd, **kw)


# mkvpropedit zapisuje přímo do hotového filmu. Vypršený limit proto znamená, že soubor může být rozepsaný: takový film se
# nesmí uložit jako hotový (2.18.0-dev.4; dřív limit 60–120 s, po něm na Linuxu zapisoval dál, zatímco se film už kopíroval).
MKV_EDIT_TIMEOUT_S = 600
_mkv_edit_stuck = set()


def run_mkvpropedit(cmd: list, mkv_path: str):
    abs_p = os.path.abspath(mkv_path)
    if abs_p in _mkv_edit_stuck:
        raise RuntimeError("mkvpropedit timed out earlier")
    try:
        res = run_tool(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=MKV_EDIT_TIMEOUT_S,
                       creationflags=SubprocFlags(), **({"writes": True} if tool_procs is not None else {}))
    except subprocess.TimeoutExpired:
        _mkv_edit_stuck.add(abs_p)
        raise
    if os.name != "nt" and res.returncode < 0:           # ukončený zvenku (nedostatek paměti, ruční kill) – soubor může být rozepsaný
        _mkv_edit_stuck.add(abs_p)
    return res


def check_mkv_edits(mkv_path: str):
    """Skončil některý zápis do filmu vypršením času → OutputCheckFailure (úloha se převede znovu)."""
    if mkv_path and os.path.abspath(mkv_path) in _mkv_edit_stuck:
        raise OutputCheckFailure(T('w_mkv_edit_stuck', int(MKV_EDIT_TIMEOUT_S // 60)))


# ------------------------------------------------------------------------------
# ZAČÁTEK ZVUKU BEZ DÍRY – jádro TrackForge (2.18.0-dev.5, bod 8.65)
# ------------------------------------------------------------------------------
# Zvuk, který ve zdroji začíná až po několika sekundách, začíná stejně pozdě i v hotovém filmu (HandBrake ticho nedoplní ani
# při převodu). Přímé přehrávání to nevadí, Plex takový film ale nepřekóduje. Opravu dělá pevná kopie jádra TrackForge v jednom
# souboru (Python ho načte přímo ze zipu). Upravuje se jen v TrackForge – novou verzi převezme scripts/update_trackforge_core.py.
TF_CORE_FILE = "trackforge_core.zip"
TF_CORE_VERSION = "0.36.0-dev.1"
TF_CORE_SHA256 = "3f055ad424f75f0c8b76a1e9b92f58b1f316b4b5d4941e3c7a1fb80e564f1b95"
GAP_TRACK_NAME = "Compatibility Track"          # = prep_rules.AC3_TRACK_NAME (záložní AC3)
_tf_core = None
_tf_core_lock = threading.Lock()


def tf_core_path() -> str:
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), TF_CORE_FILE)


def tf_core(fetch_fn=None):
    """Modul gap z jádra TrackForge, nebo None. Načte se jen soubor s přesně tím otiskem, se kterým je tahle verze zkoušená;
    fetch_fn ho na Windows dotáhne z Manageru (po aktualizaci programu dorazí ostatní soubory balíčku až o chvíli později)."""
    global _tf_core
    with _tf_core_lock:
        if _tf_core is not None:
            return _tf_core
        p = tf_core_path()
        if file_sha256(p) != TF_CORE_SHA256 and fetch_fn:
            try:
                fetch_fn()
            except Exception:
                pass
        if file_sha256(p) != TF_CORE_SHA256:
            return None
        sys.path.insert(0, p)
        try:
            # všechno hned: soubor se může při aktualizaci vyměnit a pozdější čtení ze zipu by už nesedělo
            for m in ("dts.merge", "dts.proof", "gap"):
                _tf_core = importlib.import_module("trackforge_core." + m)
        except Exception:
            _tf_core = None
        finally:
            try:
                sys.path.remove(p)
            except ValueError:
                pass
        return _tf_core


def _gap_codec(s) -> str:
    c, p = str(s.codec or "").lower(), str(s.profile or "").upper()
    if c == "dts":
        return "DTS-HD MA" if "HD MA" in p else ("DTS-HD" if "HD" in p else "DTS")
    lab = "PCM" if c.startswith("pcm_") else {"ac3": "AC3", "eac3": "E-AC3", "truehd": "TrueHD"}.get(c, c.upper())
    return lab + (" Atmos" if "ATMOS" in p else "")


# jádro vrací u některých jazyků starší kód (cze), Manager a web pracují s novým (ces)
_LANG_B_TO_T = {"alb": "sqi", "arm": "hye", "baq": "eus", "bur": "mya", "chi": "zho", "cze": "ces", "dut": "nld", "fre": "fra", "geo": "kat",
                "ger": "deu", "gre": "ell", "ice": "isl", "mac": "mkd", "mao": "mri", "may": "msa", "per": "fas", "rum": "ron", "slo": "slk",
                "tib": "bod", "wel": "cym"}


def _gap_list(tracks) -> str:
    """„eng:AC3,ces:DTS“ pro štítek a detail úlohy (Manager přijme nejvýš 60 znaků)."""
    out = ""
    for x in dict.fromkeys(f"{_LANG_B_TO_T.get(s.lang, s.lang)}:{_gap_codec(s)}" for s in tracks):
        if len(out) + len(x) + 1 > 60:
            break
        out += ("," if out else "") + x
    return out


def fill_audio_gap(mkv_path: str, tools: dict, tmp_dir: str, cancel_fn=None, step_fn=None, log_fn=None, fetch_fn=None) -> dict:
    """Doplní ticho na začátek zvuku, který v hotovém MKV začíná pozdě. Vrací {"devs": [...], "added": [pořadí přidaných
    zvukových stop]}. Film bez díry se jen přečte (začátek každé stopy). Chyba převod nikdy nezastaví: film zůstane, jak byl."""
    res = {"devs": [], "added": []}
    if not output_is_mkv(mkv_path) or not os.path.isfile(mkv_path):
        return res
    say = log_fn or (lambda _m: None)
    g = tf_core(fetch_fn)
    if g is None:
        say(T('w_gap_no_core', TF_CORE_VERSION))
        return res
    try:
        from trackforge_core.context import Cancelled, Ctx, Tools
        pct = [-1]

        def _progress(f):
            n = int(max(0.0, min(1.0, float(f or 0))) * 100)
            if step_fn and n != pct[0]:
                pct[0] = n
                step_fn(T('w_gap_step', n))
        ctx = Ctx(Tools(ffmpeg=tools.get("ffmpeg") or "ffmpeg", ffprobe=tools.get("ffprobe") or "ffprobe", mkvmerge=tools.get("mkvmerge") or "mkvmerge"),
                  cancel=cancel_fn, progress=_progress, temp_dir=tmp_dir)
        before = g.starts(ctx, mkv_path)
        late = [s for s in before if g.needs(s, 0)]
        if not late:
            return res
        t = int(max(s.first_ms for s in late) / 1000)
        at = f"{t // 3600}:{t // 60 % 60:02d}:{t % 60:02d}" if t >= 3600 else f"{t // 60}:{t % 60:02d}"
        say(T('w_gap_found', at, _gap_list(late)))
        try:
            r = g.fix_file(ctx, mkv_path, in_place=True, check_lost=False, extra_name=GAP_TRACK_NAME)
            status, why, detail = r.status, r.reason, r.detail
        except Cancelled:
            r, status, why, detail = None, "cancelled", "cancelled", ""
        if status == "nothing":                       # zůstala jen stopa, která se nemění, a jazyk už AC3 od začátku má
            say(T('w_gap_nothing'))
            return res
        if status != "fixed":
            say(T('w_gap_failed', why, str(detail or "")[-200:]))
            res["devs"].append({"k": "gap", "p": {"why": "fail", "t": at, "c": why if why in ("no_space", "cancelled") else ("busy" if why == "replace_failed" else "check"), "k": _gap_list(late)}})
            return res
        by = {s.idx: s for s in before}
        p = {"why": "fill", "t": at}
        for key, lst in (("f", [by[x["idx"]] for x in r.fixed if x["method"] == "join" or by[x["idx"]].codec == "flac" or by[x["idx"]].codec.startswith("pcm_")]),
                         ("e", [by[x["idx"]] for x in r.fixed if x["method"] == "encode" and by[x["idx"]].codec != "flac" and not by[x["idx"]].codec.startswith("pcm_")]),
                         ("a", [by[x["idx"]] for x in r.kept if x["ac3_added"]]),
                         ("k", [by[x["idx"]] for x in r.kept if not x["ac3_added"]])):
            if lst:
                p[key] = _gap_list(lst)
        res["devs"].append({"k": "gap", "info": True, "p": p})
        say(T('w_gap_done', at, len(r.fixed), r.added))
        if r.added:                                    # přidané AC3 jsou hned za svou stopou
            n = 0
            kept = {x["idx"] for x in r.kept if x["ac3_added"]}
            for s in before:
                n += 1
                if s.idx in kept:
                    res["added"].append(n)             # pořadí v souboru od nuly: n stop už je před ní
                    n += 1
    except Exception as e:
        say(T('w_gap_failed', type(e).__name__, str(e)[-200:]))
    finally:
        if step_fn:
            step_fn("")
    return res


# ------------------------------------------------------------------------------
# WINDOWS JOB OBJECT (KILL_ON_JOB_CLOSE)
# ------------------------------------------------------------------------------
# Všechny dceřiné procesy Windows Workeru (HandBrakeCLI.exe, ffmpeg.exe, mkvmerge.exe,
# 7z.exe) se automaticky ukončí i při pádu / zabití worker.pyw – žádné osiřelé procesy.
_win_job_handle = None


class _IO_COUNTERS(ctypes.Structure):
    _fields_ = [(n, ctypes.c_ulonglong) for n in (
        "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
        "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]


class _JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("PerProcessUserTimeLimit", ctypes.c_longlong), ("PerJobUserTimeLimit", ctypes.c_longlong),
        ("LimitFlags", ctypes.c_uint32), ("MinimumWorkingSetSize", ctypes.c_size_t),
        ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", ctypes.c_uint32),
        ("Affinity", ctypes.c_size_t), ("PriorityClass", ctypes.c_uint32), ("SchedulingClass", ctypes.c_uint32),
    ]


class _JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("BasicLimitInformation", _JOBOBJECT_BASIC_LIMIT_INFORMATION), ("IoInfo", _IO_COUNTERS),
        ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
        ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t),
    ]


def _set_win_job_kill_on_close(enable: bool) -> bool:
    if os.name != "nt" or not _win_job_handle:
        return False
    try:
        info = _JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
        # 0x2000 = KILL_ON_JOB_CLOSE, 0x800 = BREAKAWAY_OK (umožní odpojit OTA restart skript)
        info.BasicLimitInformation.LimitFlags = (0x2000 | 0x800) if enable else 0x800
        k32 = ctypes.windll.kernel32
        k32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
        return bool(k32.SetInformationJobObject(_win_job_handle, 9, ctypes.byref(info), ctypes.sizeof(info)))
    except Exception:
        return False


def install_windows_kill_on_close_job() -> bool:
    global _win_job_handle
    if os.name != "nt" or _win_job_handle:
        return bool(_win_job_handle)
    h_job = None
    try:
        k32 = ctypes.windll.kernel32
        k32.CreateJobObjectW.restype = wintypes.HANDLE
        k32.GetCurrentProcess.restype = wintypes.HANDLE
        k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        h_job = k32.CreateJobObjectW(None, None)
        if not h_job:
            return False
        _win_job_handle = h_job
        if not _set_win_job_kill_on_close(True) or not k32.AssignProcessToJobObject(h_job, k32.GetCurrentProcess()):
            _win_job_handle = None
            k32.CloseHandle(h_job)
            return False
        return True
    except Exception:
        if h_job:
            try:
                ctypes.windll.kernel32.CloseHandle(h_job)
            except Exception:
                pass
        _win_job_handle = None
        return False


def release_windows_kill_on_close_job():
    """Před OTA restartem: vypne KILL_ON_JOB_CLOSE, aby update skript přežil ukončení workeru."""
    _set_win_job_kill_on_close(False)


def run_tracked_subprocess(cmd: list, register_fn=None, creationflags: int = 0, log_path: str = "") -> int:
    """
    Spustí dlouhý podproces (post-processing ffmpeg) jako Popen, zaregistruje ho do
    active_jobs (register_fn), aby šel při Cancel/Stop korektně ukončit celý strom,
    a výstup zahazuje (žádné hromadění MB logu v RAM jako u subprocess.run(PIPE)); log_path = místo toho do souboru.
    """
    out = open(log_path, "wb") if log_path else subprocess.DEVNULL
    proc = None
    try:
        proc = subprocess.Popen(cmd, stdout=out, stderr=subprocess.STDOUT, creationflags=creationflags)
        if register_fn:
            try:
                register_fn(proc)
            except Exception:
                pass
        return proc.wait()
    finally:
        if proc is not None and proc.poll() is None:
            kill_process_tree(proc)
        if log_path:
            out.close()


def run_logged(cmd: list, log_path: str, register_fn=None, creationflags: int = 0) -> tuple:
    """run_tracked_subprocess s výpisem: (kód, konec výpisu nástroje)."""
    try:
        rc = run_tracked_subprocess(cmd, register_fn, creationflags, log_path)
        with open(log_path, encoding="utf-8", errors="replace") as f:
            return rc, " ".join(f.read()[-600:].split())
    except OSError as e:
        return -1, str(e)


def replace_output(w_dest: str, new_path: str) -> tuple:
    """Nový soubor (FFmpeg, mkvmerge) místo dosavadního výsledku → (cesta výsledku, leží teď v jiné složce?)."""
    if os.path.dirname(os.path.abspath(new_path)) == os.path.dirname(os.path.abspath(w_dest)):
        os.replace(new_path, w_dest)                           # najednou – při chybě zůstane dosavadní výsledek
        return w_dest, False
    try:
        os.remove(w_dest)
    except OSError:
        pass
    rekey_pending_audio_titles(w_dest, new_path)
    return new_path, True


def suspend_or_resume_process_tree(proc, suspend: bool = True):
    if not proc or proc.poll() is not None:
        return
    try:
        pid = proc.pid
        if os.name == "nt":
            ntdll = ctypes.windll.ntdll
            ntdll.NtSuspendProcess.argtypes = [wintypes.HANDLE]
            ntdll.NtSuspendProcess.restype = ctypes.c_long
            ntdll.NtResumeProcess.argtypes = [wintypes.HANDLE]
            ntdll.NtResumeProcess.restype = ctypes.c_long
            k32 = ctypes.windll.kernel32
            k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
            k32.OpenProcess.restype = wintypes.HANDLE
            k32.CloseHandle.argtypes = [wintypes.HANDLE]
            for cpid in get_process_tree_pids(pid):
                h_proc = k32.OpenProcess(0x0800, False, int(cpid))  # PROCESS_SUSPEND_RESUME
                if h_proc:
                    if suspend:
                        ntdll.NtSuspendProcess(h_proc)
                    else:
                        ntdll.NtResumeProcess(h_proc)
                    k32.CloseHandle(h_proc)
        else:
            sig = signal.SIGSTOP if suspend else signal.SIGCONT
            all_pids = get_process_tree_pids(pid)
            for cpid in (all_pids if suspend else reversed(all_pids)):
                try:
                    os.kill(cpid, sig)
                except Exception:
                    pass
    except Exception:
        pass


def check_live_pause_and_disk_guard(
    proc,
    target_write_dir: str,
    state_ref: dict,
    is_cancelled_fn,
    is_user_paused_fn,
    log_fn=None,
    status_cb=None
):
    if not proc or proc.poll() is not None:
        return

    def _get_free_gb():
        if not target_write_dir:
            return 999.0
        try:
            _, _, fb = shutil.disk_usage(target_write_dir)
            return fb / (1024**3)
        except Exception:
            return 999.0

    user_paused = bool(is_user_paused_fn())
    free_gb = _get_free_gb()
    disk_low = (free_gb < 3.5)

    if not user_paused and not disk_low:
        return

    st_lock = state_ref.get("lock")

    def _enter_suspend(r_kind: str) -> bool:
        if st_lock is not None:
            st_lock.acquire()
        try:
            if state_ref.get("suspended"):
                return False
            suspend_or_resume_process_tree(proc, suspend=True)
            state_ref["suspended"] = True
            state_ref["reason"] = r_kind
            return True
        finally:
            if st_lock is not None:
                st_lock.release()

    def _exit_suspend():
        if st_lock is not None:
            st_lock.acquire()
        try:
            if not state_ref.get("suspended"):
                return None
            suspend_or_resume_process_tree(proc, suspend=False)
            prev_r = state_ref.get("reason")
            state_ref["suspended"] = False
            state_ref["reason"] = ""
            return prev_r
        finally:
            if st_lock is not None:
                st_lock.release()

    reason_kind = "USER" if user_paused else "DISK"
    if _enter_suspend(reason_kind):
        if reason_kind == "DISK":
            msg = T("wc_disk_guard_critically_low", f'{free_gb:.2f}', target_write_dir)
            if log_fn:
                log_fn(msg)
            if status_cb:
                status_cb(T("wc_paused_disk_full_gb", f'{free_gb:.1f}'))
        else:
            msg = T("wc_paused_job_paused_frozen")
            if log_fn:
                log_fn(msg)
            if status_cb:
                status_cb(T("wc_paused_frozen"))

    while state_ref.get("suspended") and proc.poll() is None:
        if is_cancelled_fn(True):
            _exit_suspend()
            return
        time.sleep(1.5)
        user_paused = bool(is_user_paused_fn())
        free_gb = _get_free_gb()
        disk_ok = (free_gb >= 5.0) if state_ref.get("reason") == "DISK" else (free_gb >= 3.5)
        if not user_paused and disk_ok:
            prev_r = _exit_suspend()
            if prev_r is not None:
                if log_fn:
                    if prev_r == "DISK":
                        log_fn(T("wc_disk_guard_disk_space", f'{free_gb:.1f}'))
                    else:
                        log_fn(T("wc_resumed_job_unfrozen_resuming"))
                if status_cb:
                    status_cb("")
            break


def save_held_job_meta(job_temp_dir: str, meta_dict: dict) -> bool:
    tmp_p = ""
    try:
        os.makedirs(job_temp_dir, exist_ok=True)
        meta_p = os.path.join(job_temp_dir, HELD_META_FILENAME)
        tmp_p = meta_p + ".tmp"
        with open(tmp_p, "w", encoding="utf-8") as f:
            json.dump(meta_dict, f, indent=2)
            f.flush()
            try:
                os.fsync(f.fileno())
            except Exception:
                pass
        os.replace(tmp_p, meta_p)
        return True
    except Exception:
        if tmp_p and os.path.exists(tmp_p):
            try:
                os.remove(tmp_p)
            except Exception:
                pass
        return False


def remove_held_job_meta(job_temp_dir: str):
    try:
        meta_p = os.path.join(job_temp_dir, HELD_META_FILENAME)
        if os.path.isfile(meta_p):
            os.remove(meta_p)
    except Exception:
        pass


def held_in_place(w_dest: str, job_temp_dir: str) -> bool:
    """Hotový film podržené úlohy neleží v Temp, ale pod dočasným názvem rovnou v Outputs (převod bez Lokálního disku, nebo se na úpravy
    nevešel do Temp). Uložit ho = přejmenovat; kopie sama na sebe by ho zkrátila na nulu (2.19.0-dev.7)."""
    a, t = (os.path.normcase(os.path.abspath(x)) if x else "" for x in (w_dest, job_temp_dir))
    return bool(a and t) and not a.startswith(t + os.sep)


def drop_held_output(meta: dict):
    """Dočasný soubor podržené úlohy v Outputs, který už nikdo nepotřebuje (úloha zrušená, film odnesl Manager). Uložený film nechá být."""
    p = str((meta or {}).get("w_dest") or "")
    if held_in_place(p, str((meta or {}).get("job_temp_dir") or "")) and re.search(r"\.tmp(\.mkv)?$", p):
        try:
            os.remove(p)
        except OSError:
            pass


def load_persisted_held_jobs(local_temp_dir: str) -> dict:
    held = {}
    if not local_temp_dir or not os.path.isdir(local_temp_dir):
        return held
    try:
        for item in os.listdir(local_temp_dir):
            if not item.startswith("job_"):
                continue
            j_dir = os.path.join(local_temp_dir, item)
            meta_p = os.path.join(j_dir, HELD_META_FILENAME)
            if os.path.isfile(meta_p):
                try:
                    with open(meta_p, "r", encoding="utf-8-sig") as f:
                        data = json.load(f)
                    jid = int(data.get("job_id") or item.split("_")[1])
                    w_dest = data.get("w_dest") or ""
                    if w_dest and (os.path.isfile(w_dest) or held_in_place(w_dest, j_dir)):      # složka Outputs po startu ještě nemusí být vidět
                        data["job_id"] = jid
                        data["job_temp_dir"] = j_dir
                        held[jid] = data
                    else:
                        shutil.rmtree(j_dir, ignore_errors=True)
                except Exception:
                    pass
    except Exception:
        pass
    return held


def finished_output_ids(local_temp_dir: str) -> list:
    """Úlohy, jejichž hotový film leží v Temp workeru a zbývá ho jen uložit do Outputs (záznam held_job_meta.json
    a soubor). Jen čte – na rozdíl od load_persisted_held_jobs nic nemaže."""
    out = []
    try:
        names = os.listdir(local_temp_dir) if local_temp_dir else []
    except OSError:
        return out
    for item in names:
        if not item.startswith("job_"):
            continue
        try:
            with open(os.path.join(local_temp_dir, item, HELD_META_FILENAME), "r", encoding="utf-8-sig") as f:
                data = json.load(f)
            if data.get("w_dest") and os.path.isfile(data["w_dest"]):
                out.append(int(data.get("job_id") or item.split("_")[1]))
        except Exception:
            continue
    return sorted(out)


# ------------------------------------------------------------------------------
# Odhlášení workeru od Manageru (2.16.0-dev.19)
# ------------------------------------------------------------------------------
LEAVE_REASONS = ("quit", "shutdown", "logoff", "sleep", "stop", "uninstall")


def report_leaving(manager_url: str, worker_name: str, reason: str, local_temp_dir: str = "", log_lines=None,
                   budget_s: float = 3.0) -> bool:
    """Řekne Manageru, že worker končí nebo počítač usíná (reason z LEAVE_REASONS). Manager rozdělané převody hned vrátí
    do fronty a pokus se nepočítá; hotové filmy, které se jen nestihly uložit, zůstanou tomuto workeru. Vypínání Windows
    i zastavení kontejneru čeká jen pár vteřin, proto má požadavek pevný limit; když neprojde, platí vypršení na
    Manageru jako dřív. True = Manager odhlášení přijal."""
    if not manager_url or not worker_name:
        return False
    t_end = time.time() + max(0.5, float(budget_s))
    body = {"worker_name": worker_name, "reason": reason if reason in LEAVE_REASONS else "quit", "version": CURRENT_VERSION,
            "held": finished_output_ids(local_temp_dir), "log_lines": list(log_lines or [])}
    while True:
        left = t_end - time.time()
        if left < 0.3:
            return False
        try:
            r = http_request("POST", f"{str(manager_url).rstrip('/')}/api/workers/leaving", retries=1, json=body,
                             timeout=(min(2.0, left), left))
            if r.status_code != 503:             # 503 = Manager měl zrovna obsazenou databázi → v limitu ještě jednou
                return r.status_code == 200
        except Exception:
            return False
        time.sleep(0.2)


SM_SHUTTINGDOWN = 0x2000


def windows_session_ending() -> bool:
    """Windows se právě vypíná nebo odhlašuje uživatele – převod ukončil systém, není to chyba úlohy."""
    if os.name != "nt":
        return False
    try:
        return bool(ctypes.windll.user32.GetSystemMetrics(SM_SHUTTINGDOWN))
    except Exception:
        return False


def flush_held_jobs_metadata(held_jobs: dict, held_lock, local_temp_dir: str):
    """Zajistí okamžité zapsání held_job_meta.json pro všechny aktuálně podržené úlohy před restartem/aktualizací."""
    try:
        with held_lock:
            snap = [(jid, dict(meta)) for jid, meta in held_jobs.items()]
        for jid, meta in snap:
            j_tmp = meta.get("job_temp_dir") or os.path.join(local_temp_dir, f"job_{jid}")
            if j_tmp and os.path.isdir(j_tmp):
                save_held_job_meta(j_tmp, meta)
    except Exception:
        pass


# ------------------------------------------------------------------------------
# SLOŽKA TEMP: důkladně se uklízí JEN složka se značkou HB (skrytý soubor .hb_cluster_temp).
# Výchozí Temp workeru (Windows app/temp, Linux /data/temp) značku dostane hned. Vlastní složka Temp:
# prázdná nebo se značkou → použít přímo; s cizími soubory → worker pracuje v podsložce HB_Temp
# (se značkou), cizí soubory nechá být a rozpracované úlohy job_* do ní přesune.
# ------------------------------------------------------------------------------
HB_TEMP_MARKER = ".hb_cluster_temp"
HB_TEMP_SUBDIR = "HB_Temp"
_JOB_DIR_RE = re.compile(r"^job_(\d+)(?:_sysbuild)?$")
_SVC_DIR_RE = re.compile(r"^svc_\d+$")        # složka servisní úlohy (2.16.0-dev.6) – S10 (2.16.0-dev.16, AUD-2.5h)


def is_marked_temp_dir(d: str) -> bool:
    return bool(d) and os.path.isfile(os.path.join(d, HB_TEMP_MARKER))


def _mark_temp_dir(d: str) -> bool:
    try:
        os.makedirs(d, exist_ok=True)
        mp = os.path.join(d, HB_TEMP_MARKER)
        if not os.path.isfile(mp):
            with open(mp, "w", encoding="utf-8") as f:
                f.write("HB Cluster worker temp folder - its contents are deleted automatically.\n")
            if os.name == "nt":
                try:
                    ctypes.windll.kernel32.SetFileAttributesW(mp, 0x02)   # FILE_ATTRIBUTE_HIDDEN
                except Exception:
                    pass
        return True
    except Exception:
        return False


def _has_foreign_entries(d: str) -> bool:
    """Je ve složce něco jiného než značka, podsložka HB_Temp a složky úloh job_*?"""
    try:
        for item in os.listdir(d):
            if item in (HB_TEMP_MARKER, HB_TEMP_SUBDIR, SHARED_SOURCE_DIRNAME):
                continue
            if (_JOB_DIR_RE.match(item) or _SVC_DIR_RE.match(item)) and os.path.isdir(os.path.join(d, item)):
                continue
            return True
    except Exception:
        return True          # nejde přečíst → raději považovat za cizí
    return False


def _same_dir(a: str, b: str) -> bool:
    try:
        return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))
    except Exception:
        return False


def relocate_job_dirs(src_dir: str, dst_dir: str) -> int:
    """Přesune složky job_* ze src_dir do dst_dir a opraví cesty v held_job_meta.json (podržené hotové převody)."""
    moved = 0
    try:
        items = os.listdir(src_dir)
    except Exception:
        return 0
    for item in items:
        sp = os.path.join(src_dir, item)
        if not (_JOB_DIR_RE.match(item) and os.path.isdir(sp) and not os.path.islink(sp)):
            continue
        dp = os.path.join(dst_dir, item)
        if os.path.exists(dp):
            continue
        try:
            shutil.move(sp, dp)
            moved += 1
        except Exception:
            continue
        meta_p = os.path.join(dp, HELD_META_FILENAME)
        if os.path.isfile(meta_p):
            try:
                with open(meta_p, "r", encoding="utf-8-sig") as f:
                    m = json.load(f)
                sp_abs = os.path.normcase(os.path.abspath(sp))
                w_dest = str(m.get("w_dest") or "")
                if w_dest:
                    wd_abs = os.path.abspath(w_dest)
                    try:
                        inside = os.path.commonpath([sp_abs, os.path.normcase(wd_abs)]) == sp_abs
                    except Exception:
                        inside = False
                    if inside:
                        m["w_dest"] = os.path.join(dp, os.path.relpath(wd_abs, os.path.abspath(sp)))
                m["job_temp_dir"] = dp
                save_held_job_meta(dp, m)
            except Exception:
                pass
    return moved


def prepare_worker_temp_dir(chosen_dir: str, default_dirs=(), log_fn=None) -> str:
    """Vrátí složku, ve které worker pracuje a smí uklízet (vždy se značkou HB). Viz popis nad HB_TEMP_MARKER."""
    d = os.path.normpath(chosen_dir) if chosen_dir else ""
    if not d:
        return d
    try:
        os.makedirs(d, exist_ok=True)
    except Exception:
        return d
    sub = os.path.join(d, HB_TEMP_SUBDIR)
    if any(x and _same_dir(d, x) for x in (default_dirs or ())) or is_marked_temp_dir(d):
        _mark_temp_dir(d)
        return d
    if is_marked_temp_dir(sub):
        relocate_job_dirs(d, sub)
        return sub
    if not _has_foreign_entries(d):
        _mark_temp_dir(d)
        return d
    if not _mark_temp_dir(sub):
        return d             # podsložku nejde vytvořit → úklid v d smaže jen osiřelé job_* (bez značky)
    n = relocate_job_dirs(d, sub)
    if log_fn:
        try:
            log_fn(T('w_temp_foreign_subdir', d, sub, n))
        except Exception:
            pass
    return sub


def _cleanup_shared_source_dir(d: str, now_t: float, min_age_sec: float):
    """Sdílené kopie zdroje (D-1): smazat jen ty, které žádná úloha nepoužívá (po pádu workeru, starší běh)."""
    live = SHARED_SOURCES.live_folder_names()
    try:
        items = os.listdir(d)
    except Exception:
        return
    for item in items:
        if item == HB_TEMP_MARKER or item in live:
            continue
        ip = os.path.join(d, item)
        if min_age_sec > 0.0:
            try:
                if (now_t - os.path.getmtime(ip)) < min_age_sec:
                    continue
            except Exception:
                continue
        try:
            if os.path.isdir(ip) and not os.path.islink(ip):
                shutil.rmtree(ip, ignore_errors=True)
            else:
                os.remove(ip)
        except Exception:
            pass


def cleanup_orphaned_job_temp_dirs(local_temp_dir: str, active_ids, held_ids, uploading_id=None, live_check_fn=None, min_age_sec: float = 0.0):
    """Uklidí složku Temp workeru: osiřelé složky úloh job_* vždy, ostatní zbytky (spadlé převody, starší verze)
    jen ve složce se značkou HB – cizí soubory ve složce bez značky zůstanou netknuté.
    live_check_fn(jid, is_sysbuild) -> bool (True = úloha je právě aktivní/držená, nemazat!) předchází TOCTOU závodu."""
    try:
        if not os.path.exists(local_temp_dir):
            return
        act_set = set(active_ids or ())
        held_set = set(held_ids or ())
        keep_ids = act_set | held_set
        if uploading_id is not None:
            keep_ids.add(uploading_id)
        marked = is_marked_temp_dir(local_temp_dir)
        now_t = time.time()

        for item in os.listdir(local_temp_dir):
            if item == HB_TEMP_MARKER or svc_dir_is_live(item):     # složka běžící servisní úlohy (2.16.0-dev.6)
                continue
            ip = os.path.join(local_temp_dir, item)
            if item == SHARED_SOURCE_DIRNAME and os.path.isdir(ip) and not os.path.islink(ip):
                _cleanup_shared_source_dir(ip, now_t, min_age_sec)
                continue
            mj = _JOB_DIR_RE.match(item)
            if mj and os.path.isdir(ip):
                jid = int(mj.group(1))
                is_sb = item.endswith("_sysbuild")
                keep = (jid in act_set) if is_sb else (jid in keep_ids)
                if not keep and live_check_fn is not None:
                    try:
                        if live_check_fn(jid, is_sb):
                            keep = True
                    except Exception:
                        keep = True
                if not keep and min_age_sec > 0.0:
                    try:
                        if (now_t - os.path.getmtime(ip)) < min_age_sec:
                            keep = True
                    except Exception:
                        pass
                should_delete = not keep
            else:
                # S10 (AUD-2.5h): osiřelou složku servisní úlohy (svc_<číslo>, ne běžící) uklidit i ve složce bez značky –
                # je naše podle názvu jako job_*; dřív po pádu workeru zůstala navždy
                should_delete = marked or bool(_SVC_DIR_RE.match(item) and os.path.isdir(ip) and not os.path.islink(ip))
                if should_delete and min_age_sec > 0.0:
                    try:
                        if (now_t - os.path.getmtime(ip)) < min_age_sec:
                            should_delete = False
                    except Exception:
                        pass
            if should_delete:
                try:
                    if os.path.isdir(ip) and not os.path.islink(ip):
                        shutil.rmtree(ip, ignore_errors=True)
                    else:
                        os.remove(ip)
                except Exception:
                    pass
    except Exception:
        pass


# ==============================================================================
# 5. GENERÁTOR 32-BITOVÝCH RGBA IKON A TRANSAKČNÍ AUTO-UPDATER
# ==============================================================================
def _hex_to_rgb(h: str):
    h = h.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def _point_in_poly(x: float, y: float, poly):
    inside = False
    n = len(poly)
    px1, py1 = poly[0]
    for i in range(1, n + 1):
        px2, py2 = poly[i % n]
        if ((py1 > y) != (py2 > y)) and (x < (px2 - px1) * (y - py1) / (py2 - py1 + 1e-9) + px1):
            inside = not inside
        px1, py1 = px2, py2
    return inside


def _icon_shape_hit(kind: str, u: float, v: float) -> bool:
    au, av = abs(u), abs(v)
    if kind == "cog":
        r = math.hypot(u, v)
        if r < 0.30 or r > 0.88:
            return False
        ang = math.atan2(v, u)
        outer = 0.68 + 0.17 * math.cos(8.0 * ang)
        return r <= outer
    elif kind == "stop":
        if max(au, av, (au + av) * 0.7071) > 0.84:
            return False
        if au < 0.44 and av < 0.44 and abs(au - av) < 0.15:
            return False
        return True
    elif kind == "play":
        if u < -0.52 or u > 0.68:
            return False
        half_h = 0.68 * (0.68 - u) / 1.20
        return av <= half_h
    elif kind == "pause":
        return (0.18 <= au <= 0.54) and (av <= 0.66)
    elif kind == "bolt":
        bolt_poly = [(0.15, -0.85), (-0.55, 0.08), (-0.02, 0.08), (-0.22, 0.85), (0.55, -0.08), (0.04, -0.08)]
        return _point_in_poly(u, v, bolt_poly)
    elif kind == "save":
        if au > 0.74 or av > 0.74 or (u - v) > 1.08:
            return False
        if -0.38 <= u <= 0.28 and -0.74 <= v <= -0.22:
            if not (0.04 <= u <= 0.18 and -0.64 <= v <= -0.30):
                return False
        if au <= 0.46 and 0.14 <= v <= 0.62:
            return False
        return True
    elif kind == "search":
        r_ring = math.hypot(u + 0.14, v + 0.14)
        if 0.34 <= r_ring <= 0.56:
            return True
        if u > 0.12 and v > 0.12 and abs(u - v) < 0.16 and math.hypot(u, v) <= 0.86:
            return True
        return False
    return False


def _png_chunk(chunk_type: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(chunk_type + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + chunk_type + data + struct.pack(">I", crc)


def _find_tray_bold_font_path() -> str:
    win_dir = os.environ.get("WINDIR", r"C:\Windows")
    for fp in (
        os.path.join(win_dir, "Fonts", "arialbd.ttf"),
        os.path.join(win_dir, "Fonts", "segoeuib.ttf"),
        os.path.join(win_dir, "Fonts", "calibrib.ttf"),
        os.path.join(win_dir, "Fonts", "verdanab.ttf"),
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    ):
        if os.path.isfile(fp):
            return fp
    return ""


def _find_chip_black_font_path() -> str:
    """Najde nejostřejší Black/Bold TrueType font (Segoe UI Black / Arial Black) pro 1:1 rasterizaci loga."""
    win_dir = os.environ.get("WINDIR", r"C:\Windows")
    for fp in (
        os.path.join(win_dir, "Fonts", "seguibl.ttf"),
        os.path.join(win_dir, "Fonts", "ariblk.ttf"),
    ):
        if os.path.isfile(fp):
            return fp
    return _find_tray_bold_font_path()


# ------------------------------------------------------------------------------
# IKONY WINDOWS WORKERU (v2.11.4H)
#  A) Tray / Taskbar 32–256 px: tmavý čtverec #091322 s tyrkysovým rámečkem #22d3ee + "HBW",
#     při práci plný stavový čtverec s vystředěným číslem (1–9 velké, 10–99 střední, >99 "∞").
#  B) Titulek okna 16–24 px: čtvereček s tyrkysovým rámečkem a stavovou diodou (BEZ textu).
#  C) Logo 12-pinového čipu HBW v hlavičce okna (42×42 px): celočíselná geometrie + ostrý font až po zmenšení.
# ------------------------------------------------------------------------------
TRAY_IDLE_BODY_HEX = "#091322"
TRAY_IDLE_RIM_HEX = "#22d3ee"
TRAY_IDLE_TEXT_HEX = "#38f29b"
_BRAND_BG_HEXES = ("#0b1626", "#0e223d", "#0f213a", "#091322")


def tray_symbol_for_count(count: int) -> str:
    """Počet úloh -> symbol ikony: 1–99 číslo, > 99 symbol nekonečna ∞."""
    try:
        n = int(count)
    except Exception:
        n = 0
    if n <= 0:
        return ""
    return str(n) if n <= 99 else "∞"


def lemniscate_points(cx: float, cy: float, half_w: float, half_h: float, n: int = 120) -> list:
    """Symetrická ležatá osmička (Bernoulliho lemniskáta) vystředěná přesně v (cx, cy)."""
    pts = []
    for i in range(n + 1):
        t = 2.0 * math.pi * i / n
        s, c = math.sin(t), math.cos(t)
        den = 1.0 + s * s
        x = c / den                    # <-1, 1>
        y = (s * c / den) / 0.353553   # <-1, 1>
        pts.append((cx + x * half_w, cy + y * half_h))
    return pts


def _draw_vector_tray_symbol_pil(draw, sym: str, w: int, color_hex: str) -> bool:
    """Draws special status glyphs (pause bars, checkmark, arrow, exclamation, infinity) crisply at 4x."""
    if sym == "∞":
        sw = max(4, int(round(w * 0.105)))
        pts = lemniscate_points(w * 0.5, w * 0.5, w * 0.30, w * 0.155)
        # Uzavřená křivka: přesah o pár bodů + kulaté zakončení, aby v místě švu nevznikl zářez.
        draw.line(pts + pts[1:4], fill=color_hex, width=sw, joint="curve")
        r = sw * 0.5
        for px, py in (pts[0], pts[len(pts) // 2]):
            draw.ellipse([px - r, py - r, px + r, py + r], fill=color_hex)
        return True
    if sym == "I":  # Pause bars (||)
        bw = w * 0.14
        bh = w * 0.48
        gap = w * 0.13
        cy = w * 0.5
        cx = w * 0.5
        rx = max(2, int(round(w * 0.03)))
        draw.rounded_rectangle([cx - gap * 0.5 - bw, cy - bh * 0.5, cx - gap * 0.5, cy + bh * 0.5], radius=rx, fill=color_hex)
        draw.rounded_rectangle([cx + gap * 0.5, cy - bh * 0.5, cx + gap * 0.5 + bw, cy + bh * 0.5], radius=rx, fill=color_hex)
        return True
    if sym == "!":
        bw = w * 0.15
        cx = w * 0.5
        draw.rounded_rectangle([cx - bw * 0.5, w * 0.21, cx + bw * 0.5, w * 0.58], radius=max(2, int(bw * 0.45)), fill=color_hex)
        dr = w * 0.088
        draw.ellipse([cx - dr, w * 0.66, cx + dr, w * 0.66 + 2 * dr], fill=color_hex)
        return True
    if sym == "✓":
        sw = max(4, int(round(w * 0.115)))
        pts = [(w * 0.24, w * 0.53), (w * 0.43, w * 0.71), (w * 0.76, w * 0.30)]
        draw.line(pts, fill=color_hex, width=sw, joint="curve")
        r = sw * 0.5
        for px, py in pts:
            draw.ellipse([px - r, py - r, px + r, py + r], fill=color_hex)
        return True
    if sym in ("↓", "↑"):
        sw = max(4, int(round(w * 0.11)))
        cx = w * 0.5
        y_top, y_bot = w * 0.22, w * 0.76
        draw.line([(cx, y_top), (cx, y_bot)], fill=color_hex, width=sw)
        if sym == "↓":
            head = [(w * 0.26, w * 0.53), (cx, y_bot), (w * 0.74, w * 0.53)]
        else:
            head = [(w * 0.26, w * 0.45), (cx, y_top), (w * 0.74, w * 0.45)]
        draw.line(head, fill=color_hex, width=sw, joint="curve")
        r = sw * 0.48
        for px, py in (head[0], head[1], head[2], (cx, y_top if sym == "↓" else y_bot)):
            draw.ellipse([px - r, py - r, px + r, py + r], fill=color_hex)
        return True
    return False


def _is_idle_brand_icon(bg_hex: str, border_hex: str, sym_u: str):
    is_brand = (bg_hex.strip().lower() in _BRAND_BG_HEXES and sym_u in ("HBW", "HBM"))
    is_idle = is_brand and border_hex.strip().lower() in ("#22d3ee", "#19e0c8", "#0b1626", "#0f213a", "#091322")
    return is_brand, is_idle


def _rgba_to_bgra(rgba: bytes) -> bytes:
    bgra = bytearray(len(rgba))
    bgra[0::4] = rgba[2::4]
    bgra[1::4] = rgba[1::4]
    bgra[2::4] = rgba[0::4]
    bgra[3::4] = rgba[3::4]
    return bytes(bgra)


def _render_tray_icon_pil(bg_hex: str, border_hex: str, sym_clean: str, size: int):
    import io
    from PIL import Image, ImageDraw, ImageFont

    font_path = _find_tray_bold_font_path()
    scale = 4
    w = size * scale
    radius = max(4, int(round(w * 0.20)))
    sym_u = sym_clean.upper()
    is_brand, is_idle_brand = _is_idle_brand_icon(bg_hex, border_hex, sym_u)

    canvas = Image.new("RGBA", (w, w), (0, 0, 0, 0))
    d = ImageDraw.Draw(canvas)
    if is_idle_brand:
        # Jasný tyrkysový obvodový rámeček (~8 % šířky), aby ikona nezanikala na tmavé liště Windows.
        stroke = max(3, int(round(w * 0.08)))
        d.rounded_rectangle([0, 0, w - 1, w - 1], radius=radius, fill=TRAY_IDLE_BODY_HEX,
                            outline=TRAY_IDLE_RIM_HEX, width=stroke)
        text_color = TRAY_IDLE_TEXT_HEX
    else:
        stroke = max(3, int(round(w * 0.085)))
        d.rounded_rectangle([0, 0, w - 1, w - 1], radius=radius, fill=bg_hex, outline=border_hex, width=stroke)
        text_color = "#ffffff"

    if not _draw_vector_tray_symbol_pil(d, sym_clean, w, text_color):
        if not font_path:
            return None
        label = sym_u[:3] if is_brand else sym_clean[:3]
        if is_brand:
            tw_f, th_f = 0.70, 0.46
        elif len(label) == 1:
            tw_f, th_f = 0.60, 0.62
        elif len(label) == 2:
            tw_f, th_f = 0.70, 0.54
        else:
            tw_f, th_f = 0.72, 0.42
        target_w = int(round(w * tw_f))
        target_h = int(round(w * th_f))
        lo, hi = 10, int(w * 0.95)
        best_font = ImageFont.truetype(font_path, lo)
        while lo <= hi:
            mid = (lo + hi) // 2
            tf = ImageFont.truetype(font_path, mid)
            bb = d.textbbox((0, 0), label, font=tf)
            if (bb[2] - bb[0]) <= target_w and (bb[3] - bb[1]) <= target_h:
                best_font = tf
                lo = mid + 1
            else:
                hi = mid - 1
        # Přesné geometrické vystředění podle skutečného bboxu glyfů (stejná mezera nahoře i dole).
        bbox = d.textbbox((0, 0), label, font=best_font)
        tx = (w - (bbox[2] - bbox[0])) / 2.0 - bbox[0]
        ty = (w - (bbox[3] - bbox[1])) / 2.0 - bbox[1]
        d.text((tx, ty), label, font=best_font, fill=text_color)

    out = canvas.resize((size, size), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    out.save(buf, format="PNG", optimize=True)
    return _rgba_to_bgra(out.tobytes("raw", "RGBA")), base64.b64encode(buf.getvalue()).decode("ascii")


def _dist_point_to_seg(px: float, py: float, ax: float, ay: float, bx: float, by: float) -> float:
    vx, vy = bx - ax, by - ay
    denom = vx * vx + vy * vy
    if denom <= 1e-9:
        return math.hypot(px - ax, py - ay)
    t = max(0.0, min(1.0, ((px - ax) * vx + (py - ay) * vy) / denom))
    return math.hypot(px - (ax + t * vx), py - (ay + t * vy))


def _lemniscate_glyph_segments(n: int = 40) -> list:
    pts = lemniscate_points(0.5, 0.5, 0.46, 0.30, n)
    return [(pts[i], pts[i + 1]) for i in range(len(pts) - 1)]


_VECTOR_STROKE_GLYPHS = {
    "H": [((0.15, 0.15), (0.15, 0.85)), ((0.85, 0.15), (0.85, 0.85)), ((0.15, 0.50), (0.85, 0.50))],
    "B": [((0.15, 0.15), (0.15, 0.85)), ((0.15, 0.15), (0.70, 0.15)), ((0.70, 0.15), (0.82, 0.32)),
          ((0.82, 0.32), (0.68, 0.49)), ((0.15, 0.50), (0.72, 0.50)), ((0.72, 0.50), (0.86, 0.68)),
          ((0.86, 0.68), (0.72, 0.85)), ((0.15, 0.85), (0.72, 0.85))],
    "W": [((0.08, 0.15), (0.28, 0.85)), ((0.28, 0.85), (0.50, 0.35)), ((0.50, 0.35), (0.72, 0.85)), ((0.72, 0.85), (0.92, 0.15))],
    "M": [((0.12, 0.85), (0.12, 0.15)), ((0.12, 0.15), (0.50, 0.62)), ((0.50, 0.62), (0.88, 0.15)), ((0.88, 0.15), (0.88, 0.85))],
    "0": [((0.22, 0.15), (0.78, 0.15)), ((0.78, 0.15), (0.78, 0.85)), ((0.78, 0.85), (0.22, 0.85)), ((0.22, 0.85), (0.22, 0.15))],
    "1": [((0.30, 0.28), (0.55, 0.15)), ((0.55, 0.15), (0.55, 0.85)), ((0.28, 0.85), (0.80, 0.85))],
    "2": [((0.20, 0.28), (0.48, 0.15)), ((0.48, 0.15), (0.78, 0.28)), ((0.78, 0.28), (0.20, 0.85)), ((0.20, 0.85), (0.82, 0.85))],
    "3": [((0.22, 0.15), (0.76, 0.15)), ((0.76, 0.15), (0.76, 0.85)), ((0.40, 0.50), (0.76, 0.50)), ((0.76, 0.85), (0.22, 0.85))],
    "4": [((0.68, 0.85), (0.68, 0.15)), ((0.68, 0.15), (0.18, 0.60)), ((0.18, 0.60), (0.84, 0.60))],
    "5": [((0.78, 0.15), (0.22, 0.15)), ((0.22, 0.15), (0.22, 0.48)), ((0.22, 0.48), (0.78, 0.56)), ((0.78, 0.56), (0.78, 0.82)), ((0.78, 0.82), (0.20, 0.85))],
    "6": [((0.72, 0.15), (0.24, 0.45)), ((0.24, 0.45), (0.24, 0.84)), ((0.24, 0.84), (0.78, 0.84)), ((0.78, 0.84), (0.78, 0.52)), ((0.78, 0.52), (0.24, 0.52))],
    "7": [((0.18, 0.15), (0.82, 0.15)), ((0.82, 0.15), (0.38, 0.85))],
    "8": [((0.24, 0.15), (0.76, 0.15)), ((0.76, 0.15), (0.24, 0.50)), ((0.24, 0.50), (0.76, 0.85)), ((0.76, 0.85), (0.24, 0.85)), ((0.24, 0.85), (0.76, 0.50)), ((0.76, 0.50), (0.24, 0.15))],
    "9": [((0.76, 0.48), (0.24, 0.48)), ((0.24, 0.48), (0.24, 0.15)), ((0.24, 0.15), (0.76, 0.15)), ((0.76, 0.15), (0.76, 0.62)), ((0.76, 0.62), (0.30, 0.85))],
    "✓": [((0.20, 0.55), (0.42, 0.78)), ((0.42, 0.78), (0.82, 0.22))],
    "!": [((0.50, 0.16), (0.50, 0.56)), ((0.50, 0.78), (0.50, 0.80))],
    "I": [((0.32, 0.22), (0.32, 0.78)), ((0.68, 0.22), (0.68, 0.78))],
    "↓": [((0.50, 0.18), (0.50, 0.80)), ((0.24, 0.55), (0.50, 0.80)), ((0.76, 0.55), (0.50, 0.80))],
    "↑": [((0.50, 0.20), (0.50, 0.82)), ((0.24, 0.45), (0.50, 0.20)), ((0.76, 0.45), (0.50, 0.20))],
    "+": [((0.50, 0.20), (0.50, 0.80)), ((0.20, 0.50), (0.80, 0.50))],
    "∞": _lemniscate_glyph_segments(),
}


def _encode_rgba_rows_png(size: int, png_rows: bytes) -> str:
    ihdr = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    png_bin = (b"\x89PNG\r\n\x1a\n" + _png_chunk(b"IHDR", ihdr)
               + _png_chunk(b"IDAT", zlib.compress(bytes(png_rows), 9)) + _png_chunk(b"IEND", b""))
    return base64.b64encode(png_bin).decode("ascii")


def render_tray_status_icon(bg_hex: str, border_hex: str, symbol_str: str, size: int = 32):
    """
    Ikona tray / taskbaru: v klidu tmavý čtverec s jasným tyrkysovým rámečkem a vystředěným "HBW",
    při práci plný stavový čtverec s vystředěným číslem (1–99) nebo symbolem "∞" (> 99).
    Vrací (BGRA bytes pro Win32 HICON, PNG base64 pro Tk iconphoto). Funguje i bez Pillow.
    """
    sym_clean = str(symbol_str or "HBW").strip() or "HBW"
    if sym_clean.isdigit() and int(sym_clean) > 99:
        sym_clean = "∞"
    if sym_clean == "HBW":
        # klid / start: místo čtverce „HBW“ logo E1 (Worker); stavové ikony s číslem zůstávají beze změny
        try:
            img = _render_e1_logo_image("W", size)
            if img is not None:
                import io
                buf = io.BytesIO()
                img.save(buf, format="PNG", optimize=True)
                return _rgba_to_bgra(img.tobytes("raw", "RGBA")), base64.b64encode(buf.getvalue()).decode("ascii")
        except Exception:
            pass
    try:
        pil_res = _render_tray_icon_pil(bg_hex, border_hex, sym_clean, size)
        if pil_res is not None:
            return pil_res
    except Exception:
        pass

    sym_u = sym_clean.upper()
    is_brand, is_idle_brand = _is_idle_brand_icon(bg_hex, border_hex, sym_u)
    if is_idle_brand:
        br, bg, bb = _hex_to_rgb(TRAY_IDLE_BODY_HEX)
        er, eg, eb = _hex_to_rgb(TRAY_IDLE_RIM_HEX)
        tr, tg, tb = _hex_to_rgb(TRAY_IDLE_TEXT_HEX)
        rim_w = max(1.0, size * 0.08)
    else:
        br, bg, bb = _hex_to_rgb(bg_hex)
        er, eg, eb = _hex_to_rgb(border_hex)
        tr, tg, tb = (56, 242, 155) if is_brand else (255, 255, 255)
        rim_w = max(1.2, size * 0.085)
    rad = max(3.0, size * 0.20)

    chars = list(sym_u[:3] if is_brand else sym_clean[:3])
    n_ch = max(1, len(chars))
    tot_w = size * (0.70 if n_ch >= 3 else (0.66 if n_ch == 2 else 0.56))
    cell_w = tot_w / n_ch
    gap = cell_w * 0.14 if n_ch > 1 else 0.0
    gw = cell_w - gap
    gh = size * (0.42 if n_ch >= 3 else (0.50 if n_ch == 2 else 0.58))
    if chars == ["∞"]:
        tot_w, gw, gh = size * 0.66, size * 0.66, size * 0.40
        cell_w = gw
    ox0 = (size - tot_w + gap) * 0.5
    oy0 = (size - gh) * 0.5
    stroke_r = max(0.85, min(gw, gh) * 0.12)

    segs_abs = []
    for idx, ch in enumerate(chars):
        gx = ox0 + idx * cell_w
        for (ax, ay), (bx, by) in _VECTOR_STROKE_GLYPHS.get(ch, _VECTOR_STROKE_GLYPHS["!"]):
            segs_abs.append((gx + ax * gw, oy0 + ay * gh, gx + bx * gw, oy0 + by * gh))

    def _in_text(fx: float, fy: float) -> bool:
        for ax, ay, bx, by in segs_abs:
            if _dist_point_to_seg(fx, fy, ax, ay, bx, by) <= stroke_r:
                return True
        return False

    sub = 4
    inv_n = 1.0 / float(sub * sub)
    inner_box = size * 0.5 - rad
    bgra_bytes = bytearray()
    png_rows = bytearray()
    for y in range(size):
        png_rows.append(0)
        for x in range(size):
            acc_r = acc_g = acc_b = acc_a = 0.0
            for sy in range(sub):
                fy = y + (sy + 0.5) / sub
                dy = max(0.0, abs(fy - size * 0.5) - inner_box)
                for sx in range(sub):
                    fx = x + (sx + 0.5) / sub
                    dx = max(0.0, abs(fx - size * 0.5) - inner_box)
                    dist = (dx * dx + dy * dy) ** 0.5
                    if dist > rad:
                        continue
                    acc_a += 1.0
                    if _in_text(fx, fy):
                        acc_r += tr; acc_g += tg; acc_b += tb
                    elif rim_w > 0.0 and dist >= rad - rim_w:
                        acc_r += er; acc_g += eg; acc_b += eb
                    else:
                        acc_r += br; acc_g += bg; acc_b += bb
            cov = acc_a * inv_n
            if cov <= 0.0:
                bgra_bytes.extend((0, 0, 0, 0))
                png_rows.extend((0, 0, 0, 0))
            else:
                r = max(0, min(255, int(round(acc_r / acc_a))))
                g = max(0, min(255, int(round(acc_g / acc_a))))
                b = max(0, min(255, int(round(acc_b / acc_a))))
                a = max(0, min(255, int(round(cov * 255.0))))
                bgra_bytes.extend((b, g, r, a))
                png_rows.extend((r, g, b, a))
    return bytes(bgra_bytes), _encode_rgba_rows_png(size, png_rows)


TITLE_DOT_COLORS = {"ok": "#10b981", "paused": "#f59e0b", "offline": "#ef4444"}


@functools.lru_cache(maxsize=32)                   # tečka je v několika barvách pořád stejná a kreslí se při každém otevření okna
def render_title_dot_icon(dot_hex: str = "#10b981", size: int = 16):
    """
    Malá ikona titulku okna (16–24 px): tmavý zaoblený čtvereček s tyrkysovým rámečkem #22d3ee
    a jasnou stavovou diodou přesně uprostřed (s jemným prstencem) – BEZ textu, aby byla čitelná.
    Vrací (BGRA bytes, PNG base64). Čistý Python (bez Pillow), 4×4 supersampling.
    """
    size = max(8, int(size))
    body = _hex_to_rgb(TRAY_IDLE_BODY_HEX)
    rim = _hex_to_rgb(TRAY_IDLE_RIM_HEX)
    dot = _hex_to_rgb(dot_hex or "#10b981")
    glow = tuple(int(round(dot[i] * 0.42 + body[i] * 0.58)) for i in range(3))
    hl = tuple(min(255, int(round(dot[i] * 0.55 + 255 * 0.45))) for i in range(3))
    rad = size * 0.24
    rim_w = max(1.0, size * 0.115)
    dot_r = size * 0.205
    ring_r = size * 0.305
    c = size * 0.5
    inner_box = c - rad
    sub = 4
    inv_n = 1.0 / float(sub * sub)
    bgra = bytearray()
    rows = bytearray()
    for y in range(size):
        rows.append(0)
        for x in range(size):
            ar = ag = ab = aa = 0.0
            for sy in range(sub):
                fy = y + (sy + 0.5) / sub
                dy = max(0.0, abs(fy - c) - inner_box)
                for sx in range(sub):
                    fx = x + (sx + 0.5) / sub
                    dx = max(0.0, abs(fx - c) - inner_box)
                    dist = math.hypot(dx, dy)
                    if dist > rad:
                        continue
                    aa += 1.0
                    dc = math.hypot(fx - c, fy - c)
                    hc = math.hypot(fx - (c - dot_r * 0.35), fy - (c - dot_r * 0.35))
                    if dist >= rad - rim_w:
                        col = rim
                    elif dc <= dot_r:
                        col = hl if hc <= dot_r * 0.38 else dot
                    elif dc <= ring_r:
                        col = glow
                    else:
                        col = body
                    ar += col[0]; ag += col[1]; ab += col[2]
            cov = aa * inv_n
            if cov <= 0.0:
                bgra.extend((0, 0, 0, 0))
                rows.extend((0, 0, 0, 0))
            else:
                r = int(round(ar / aa)); g = int(round(ag / aa)); b = int(round(ab / aa))
                a = max(0, min(255, int(round(cov * 255.0))))
                bgra.extend((b, g, r, a))
                rows.extend((r, g, b, a))
    return bytes(bgra), _encode_rgba_rows_png(size, rows)


def parse_mlz_svg_document(svg_text: str) -> dict:
    """Parsuje jednoduché logo SVG (viewBox, lineární gradienty, <rect>, <path> jen s M/L/Z)."""
    vb = re.search(r'viewBox="([\d.\-\s]+)"', svg_text or "")
    vbox = tuple(float(v) for v in vb.group(1).split()) if vb else (0.0, 0.0, 1024.0, 1024.0)
    grads = {}
    for gm in re.finditer(r'<linearGradient\s+id="([^"]+)"[^>]*>(.*?)</linearGradient>', svg_text or "", re.S):
        stops = []
        for sm in re.finditer(r'<stop\s+offset="([\d.]+)%?"\s+stop-color="(#[0-9a-fA-F]{6})"', gm.group(2)):
            off = float(sm.group(1))
            stops.append((off / 100.0 if off > 1.0 else off, sm.group(2)))
        if stops:
            grads[gm.group(1)] = stops
    elems = []
    for em in re.finditer(r'<(rect|path)\b([^>]*)/?>', svg_text or ""):
        tag, attrs = em.group(1), em.group(2)
        fill_m = re.search(r'fill="([^"]+)"', attrs)
        fill = fill_m.group(1) if fill_m else "#000000"
        if tag == "rect":
            g = {k: float(v) for k, v in re.findall(r'\b(x|y|width|height|rx)="([\d.\-]+)"', attrs)}
            elems.append({"type": "rect", "fill": fill, **g})
        else:
            d_m = re.search(r'\bd="([^"]+)"', attrs)
            if not d_m:
                continue
            subpaths, cur = [], []
            for cmd, xs, ys in re.findall(r'([MLZ])\s*(?:([\d.\-]+)[\s,]+([\d.\-]+))?', d_m.group(1)):
                if cmd == "M":
                    if len(cur) >= 3:
                        subpaths.append(cur)
                    cur = [(float(xs), float(ys))]
                elif cmd == "L":
                    cur.append((float(xs), float(ys)))
                elif cmd == "Z":
                    if len(cur) >= 3:
                        subpaths.append(cur)
                    cur = []
            if len(cur) >= 3:
                subpaths.append(cur)
            elems.append({"type": "path", "fill": fill, "subpaths": subpaths})
    return {"viewbox": vbox, "gradients": grads, "elements": elems}


def _gradient_rgba_image(stops: list, px: int):
    from PIL import Image
    small = 64
    img = Image.new("RGBA", (small, small))
    cols = [(o, _hex_to_rgb(h)) for o, h in sorted(stops)]
    data = []
    for yy in range(small):
        for xx in range(small):
            t = ((xx + yy) / (2.0 * (small - 1)) - 0.15) / 0.70   # x1/y1 = 15 %, x2/y2 = 85 %
            t = max(0.0, min(1.0, t))
            col = cols[-1][1]
            for i in range(len(cols) - 1):
                o0, c0 = cols[i]
                o1, c1 = cols[i + 1]
                if t <= o1:
                    k = 0.0 if o1 <= o0 else (t - o0) / (o1 - o0)
                    k = max(0.0, min(1.0, k))
                    col = tuple(int(round(c0[j] + (c1[j] - c0[j]) * k)) for j in range(3))
                    break
            data.append((col[0], col[1], col[2], 255))
    img.putdata(data)
    return img.resize((px, px), Image.Resampling.BILINEAR)


def render_procedural_chip_logo_png_b64(label: str = "HBW", size: int = 42):
    """
    Ostrý 12-pinový čip HBW (3 ostré piny na každé straně = 12 pinů) v přesných celočíselných
    souřadnicích bez půlpixelového rozmazání. Text se renderuje až PO zmenšení na cílové 42×42 px
    pomocí ostrého TrueType systémového fontu (Segoe UI Black / Arial Black).
    """
    try:
        import io
        from PIL import Image, ImageDraw, ImageFont

        s = max(24, int(size))
        scale = 4
        big = s * scale

        # Celočíselná geometrie pro cílovou velikost s×s (při 42×42: tělo 6..35 = 30×30, jádro 8..33 = 26×26)
        pad = max(3, int(round(s * 0.143)))
        bx0, by0, bx1, by1 = pad, pad, s - 1 - pad, s - 1 - pad
        rim = max(2, int(round(s * 0.05)))
        cx0, cy0, cx1, cy1 = bx0 + rim, by0 + rim, bx1 - rim, by1 - rim

        # 1) Zaoblené tělo čipu + tmavé jádro na přesných 4× hranicích -> rovné hrany bez rozmazání
        body_big = Image.new("RGBA", (big, big), (0, 0, 0, 0))
        grad_big = _gradient_rgba_image([(0.0, "#38F29B"), (0.5, "#19E0C8"), (1.0, "#16A8E8")], big)
        mask_big = Image.new("L", (big, big), 0)
        ImageDraw.Draw(mask_big).rounded_rectangle(
            [bx0 * scale, by0 * scale, (bx1 + 1) * scale - 1, (by1 + 1) * scale - 1],
            radius=int(round(3.5 * scale)),
            fill=255,
        )
        body_big.paste(grad_big, (0, 0), mask_big)
        ImageDraw.Draw(body_big).rounded_rectangle(
            [cx0 * scale, cy0 * scale, (cx1 + 1) * scale - 1, (cy1 + 1) * scale - 1],
            radius=int(round(2.0 * scale)),
            fill="#0b1626",
        )
        out = body_big.resize((s, s), Image.Resampling.LANCZOS)

        # 2) Ostré celočíselné 12 piny (3 na každé ze 4 stran) přímo v cílovém rozlišení 1×
        grad_1x = _gradient_rgba_image([(0.0, "#38F29B"), (0.5, "#19E0C8"), (1.0, "#16A8E8")], s)
        pw = 4 if s >= 38 else max(2, int(round(s * 0.09)))
        center_p = (s - pw) // 2
        span = (bx1 - bx0 + 1) - 3 * pw
        margin = max(2, span // 4)
        gap = max(2, (span - 2 * margin) // 2)
        p_starts = [center_p - pw - gap, center_p, center_p + pw + gap]

        pins_mask = Image.new("L", (s, s), 0)
        pd = ImageDraw.Draw(pins_mask)
        for p0 in p_starts:
            p1 = p0 + pw - 1
            pd.rectangle([p0, 1, p1, bx0 - 1], fill=255)          # 3 piny nahoře
            pd.rectangle([p0, bx1 + 1, p1, s - 2], fill=255)      # 3 piny dole
            pd.rectangle([1, p0, bx0 - 1, p1], fill=255)          # 3 piny vlevo
            pd.rectangle([bx1 + 1, p0, s - 2, p1], fill=255)      # 3 piny vpravo
        out.paste(grad_1x, (0, 0), pins_mask)

        # 3) Text HBW vyrenderovaný až PO zmenšení přímo v nativních s×s (42×42) pomocí Black/Bold fontu
        fp = _find_chip_black_font_path()
        lbl = str(label or "HBW").strip().upper()[:3]
        core_w = cx1 - cx0 + 1
        core_h = cy1 - cy0 + 1
        if fp and lbl:
            txt_mask = Image.new("L", (s, s), 0)
            td = ImageDraw.Draw(txt_mask)
            lo, hi, best = 6, max(12, s), ImageFont.truetype(fp, 8)
            max_tw = core_w - 3
            max_th = core_h - 6
            while lo <= hi:
                mid = (lo + hi) // 2
                tf = ImageFont.truetype(fp, mid)
                bb = td.textbbox((0, 0), lbl, font=tf)
                if (bb[2] - bb[0]) <= max_tw and (bb[3] - bb[1]) <= max_th:
                    best, lo = tf, mid + 1
                else:
                    hi = mid - 1
            bb = td.textbbox((0, 0), lbl, font=best)
            tx = int(round((s - (bb[2] - bb[0])) * 0.5)) - bb[0]
            ty = int(round((s - (bb[3] - bb[1])) * 0.5)) - bb[1]
            td.text((tx, ty), lbl, font=best, fill=255)
            txt_grad = _gradient_rgba_image([(0.0, "#5efce0"), (0.5, "#22e3d0"), (1.0, "#38bdf8")], s)
            txt_layer = Image.new("RGBA", (s, s), (0, 0, 0, 0))
            txt_layer.paste(txt_grad, (0, 0), txt_mask)
            out = Image.alpha_composite(out, txt_layer)

        buf = io.BytesIO()
        out.save(buf, format="PNG", optimize=True)
        return base64.b64encode(buf.getvalue()).decode("ascii")
    except Exception:
        return None


def render_e1_logo_png_b64(role: str = "W", size: int = 42):
    """Logo E1 jako PNG base64 (Tk PhotoImage). Viz _render_e1_logo_image."""
    try:
        import io
        img = _render_e1_logo_image(role, size)
        if img is None:
            return None
        buf = io.BytesIO()
        img.save(buf, format="PNG", optimize=True)
        return base64.b64encode(buf.getvalue()).decode("ascii")
    except Exception:
        return None


def _render_e1_logo_image(role: str = "W", size: int = 42):
    """
    Logo E1 (uzly s čipem) vykreslené přes PIL – stejná kresba jako static/hbw-gradient.svg (viewBox 64×64).
    role: "W" = Worker (tmavý střed, svítí pravý dolní uzel), "M" = Manager (svítí střed), "C" = Cluster (svítí vše).
    Kreslí se 8× větší a pak zmenší (hladké hrany); pod 28 px bez nožiček čipu (čitelnost).
    """
    try:
        from PIL import Image, ImageDraw

        s = max(16, int(size))
        k = 8
        big = s * k
        u = big / 64.0
        role = (role or "W").upper()
        mask = Image.new("L", (big, big), 0)
        d = ImageDraw.Draw(mask)

        def P(v):
            return v * u

        def line(x1, y1, x2, y2, w):
            ww = max(1, int(round(w * u)))
            d.line([(P(x1), P(y1)), (P(x2), P(y2))], fill=255, width=ww)
            r = w * u / 2.0
            for x, y in ((x1, y1), (x2, y2)):
                d.ellipse([P(x) - r, P(y) - r, P(x) + r, P(y) + r], fill=255)

        def circle(cx, cy, r, w, filled):
            rr = r + w / 2.0
            d.ellipse([P(cx - rr), P(cy - rr), P(cx + rr), P(cy + rr)], fill=255)
            if not filled:
                ri = r - w / 2.0
                d.ellipse([P(cx - ri), P(cy - ri), P(cx + ri), P(cy + ri)], fill=0)

        corners = [(11, 11), (53, 11), (11, 53), (53, 53)]
        for x, y in corners:
            line(22 if x < 32 else 42, 22 if y < 32 else 42, x + (5 if x < 32 else -5), y + (5 if y < 32 else -5), 3.4)
        for i, (x, y) in enumerate(corners):
            hot = role == "C" or (role == "W" and i == 3)
            circle(x, y, 7 if (role == "W" and i == 3) else 6, 3.4, hot)
        if s >= 28:
            for p in (28, 36):
                line(p, 15, p, 19, 3)
                line(p, 45, p, 49, 3)
                line(15, p, 19, p, 3)
                line(45, p, 49, p, 3)
        half = 3.4 / 2.0
        if role == "W":
            d.rounded_rectangle([P(19 - half), P(19 - half), P(45 + half), P(45 + half)], radius=P(6 + half), fill=255)
            d.rounded_rectangle([P(19 + half), P(19 + half), P(45 - half), P(45 - half)], radius=P(max(0.5, 6 - half)), fill=0)
            d.rounded_rectangle([P(26), P(26), P(38), P(38)], radius=P(2.6), fill=255)
        else:
            d.rounded_rectangle([P(19 - half), P(19 - half), P(45 + half), P(45 + half)], radius=P(6 + half), fill=255)
            d.rounded_rectangle([P(26), P(26), P(38), P(38)], radius=P(2.6), fill=0)

        grad = _gradient_rgba_image([(0.0, "#38F29B"), (0.5, "#19E0C8"), (1.0, "#16A8E8")], big)
        out = Image.new("RGBA", (big, big), (0, 0, 0, 0))
        out.paste(grad, (0, 0), mask)
        return out.resize((s, s), Image.Resampling.LANCZOS)
    except Exception:
        return None


def render_rgba_png_bytes(kind: str, fg_hex: str = "#ffffff", size: int = 18) -> str:
    fr, fg, fb = _hex_to_rgb(fg_hex)
    sub = 4
    inv_sub2 = 1.0 / float(sub * sub)
    half = size / 2.0

    raw_rows = bytearray()
    for y in range(size):
        raw_rows.append(0)
        for x in range(size):
            hits = 0
            for sy in range(sub):
                v = ((y + (sy + 0.5) / sub) - half) / half
                for sx in range(sub):
                    u = ((x + (sx + 0.5) / sub) - half) / half
                    if _icon_shape_hit(kind, u, v):
                        hits += 1
            if hits == 0:
                raw_rows.extend((0, 0, 0, 0))
            else:
                alpha = int(round((hits * inv_sub2) * 255.0))
                raw_rows.extend((fr, fg, fb, alpha))

    ihdr = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    idat = zlib.compress(bytes(raw_rows), 9)
    png_bin = (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", ihdr)
        + _png_chunk(b"IDAT", idat)
        + _png_chunk(b"IEND", b"")
    )
    return base64.b64encode(png_bin).decode("ascii")


# v2.11.3: Docker self-recreate logika byla přesunuta do sdíleného modulu docker_selfupdate.py
# (používá ho Manager i Linux Worker). Windows Worker se aktualizuje přes API Managera.


# ------------------------------------------------------------------------------
# O4: ČEKÁNÍ PO NEÚSPĚŠNÉ AKTUALIZACI (Windows i Linux worker)
# ------------------------------------------------------------------------------
# 1. neúspěch → krátká pauza (podle druhu chyby), 2. neúspěch stejné cílové verze → 6 h,
# vrácení nové verze, která nenaběhla (O1) → hned 6 h. „Aktualizovat teď“ z Manageru čekání zruší.
UPDATE_RETRY_LONG_S = 6 * 3600


def update_retry_note(state: dict, target: str, reason: str, short_s: float, rollback: bool = False,
                      detail: str = "", now: float = None) -> float:
    """Zapíše neúspěch do state a vrátí čas (epoch), do kdy se další pokus odkládá."""
    now = time.time() if now is None else float(now)
    tgt = str(target or "")
    if state.get("target") == tgt:
        state["fails"] = int(state.get("fails") or 0) + 1
    else:
        state["target"], state["fails"] = tgt, 1
    if rollback:
        state["fails"] = max(2, int(state["fails"]))
    state["reason"] = str(reason or "")
    state["detail"] = str(detail or "")[:300]
    state["until"] = now + (UPDATE_RETRY_LONG_S if (rollback or state["fails"] >= 2) else float(short_s))
    return state["until"]


def update_retry_reset(state: dict):
    state.clear()


# Průběh vlastní aktualizace (2.16.0-dev.18) – jde Manageru v telemetrii diag.ota, aby ho Fronta ukázala jako systémovou
# úlohu: check = zjišťuje novou verzi, download = stahuje (pct), selftest = zkouší ji spustit, restart = přechází na ni
OTA_PROGRESS = {"phase": "", "pct": 0}


def set_ota_progress(phase: str = "", pct: float = 0.0):
    OTA_PROGRESS["phase"] = str(phase or "")
    OTA_PROGRESS["pct"] = int(max(0.0, min(100.0, float(pct or 0.0))))


def ota_progress_from_docker(step: int, pct: float, info: dict = None):
    """progress_fn pro docker_selfupdate.trigger_self_recreate (Linux): krok 1 zjištění, 2 stahování obrazu (5–80 %),
    3 zkouška a příprava, 4 výměna kontejneru."""
    if int(step) == 2:
        set_ota_progress("download", (float(pct) - 5.0) / 75.0 * 100.0)
    else:
        set_ota_progress({1: "check", 3: "selftest", 4: "restart"}.get(int(step), ""))


def update_retry_view(state: dict, channel: str = "", now: float = None) -> dict:
    """Pro Manager (telemetrie diag.ota): proč a do kdy worker s aktualizací čeká, z jakého kanálu běží."""
    now = time.time() if now is None else float(now)
    until = float(state.get("until") or 0)
    out = {"channel": str(channel or "")}
    if until > now:
        out.update({"blocked_until": int(until), "reason": str(state.get("reason") or ""),
                    "detail": str(state.get("detail") or ""), "fails": int(state.get("fails") or 0),
                    "target": str(state.get("target") or "")})
    if OTA_PROGRESS["phase"]:
        out.update({"phase": OTA_PROGRESS["phase"], "pct": OTA_PROGRESS["pct"]})
    return out


def fmt_retry_time(ts: float) -> str:
    return time.strftime("%d.%m. %H:%M", time.localtime(float(ts or 0)))


# ------------------------------------------------------------------------------
# O1: WINDOWS OTA S ZÁLOHOU A NÁVRATEM
# ------------------------------------------------------------------------------
# 1. Soubory nové verze se stáhnou podle SHA-256 manifestu (/api/update/manifest?target=windows),
#    ověří se VERSION a překlad a uloží do app/ota_stage/.
# 2. Nová verze se tam zkusmo načte v samostatném procesu (worker.pyw --selftest) – ne jen přeloží.
# 3. Teprve pak vzniknou *.tmp (nové) a *.prev (záloha současných) a záznam update_attempt.json
#    (z verze → na verzi + otisky obou sad souborů). update_worker.bat soubory prohodí, spustí novou
#    verzi a 2 min čeká na ota_ok.txt („naběhl jsem“); jinak vrátí *.prev a spustí starou verzi.
# 4. Výpadek proudu uprostřed prohazování pozná start podle otisků v záznamu a vrátí zálohy.
OTA_FILES_WINDOWS = ("worker_core.py", "worker.pyw", "locales.js", "VERSION")
OTA_STAGE_DIR = "ota_stage"
OTA_ATTEMPT_FILE = "update_attempt.json"
OTA_OK_FILE = "ota_ok.txt"
OTA_PID_FILE = "ota_pid.txt"
OTA_ATTEMPT_KEEP_S = 300


def file_sha256(path: str) -> str:
    try:
        h = hashlib.sha256()
        with open(path, "rb") as f:
            for blk in iter(lambda: f.read(1024 * 1024), b""):
                h.update(blk)
        return h.hexdigest()
    except OSError:
        return ""


def read_ota_attempt(app_dir: str) -> dict:
    try:
        with open(os.path.join(app_dir, OTA_ATTEMPT_FILE), "r", encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def mark_ota_attempt_settled(app_dir: str, rec: dict):
    """Po prvním normálním startu (nové i vrácené verze) už záznam neslouží k obnově po přerušení."""
    try:
        d = dict(rec or {})
        d["settled"] = True
        p = os.path.join(app_dir, OTA_ATTEMPT_FILE)
        with open(p + ".tmp", "w", encoding="utf-8") as f:
            json.dump(d, f, indent=2)
        os.replace(p + ".tmp", p)
    except Exception:
        pass


def clear_ota_attempt(app_dir: str):
    for fn in (OTA_ATTEMPT_FILE, OTA_OK_FILE, OTA_PID_FILE):
        try:
            os.remove(os.path.join(app_dir, fn))
        except OSError:
            pass


def evaluate_ota_attempt(app_dir: str, current_version: str):
    """Po startu Windows workeru: (stav, záznam); stav = none | updated | failed | stale."""
    rec = read_ota_attempt(app_dir)
    if not rec:
        return "none", {}
    norm = lambda v: str(v or "").strip().lstrip("vV")
    cur, frm, to = norm(current_version), norm(rec.get("from")), norm(rec.get("to"))
    if to and to == cur and frm != cur:
        return "updated", rec
    if frm and frm == cur and to != cur:
        return "failed", rec
    return "stale", rec


def build_windows_update_bat(app_dir: str, script_path: str, python_exe: str, restore_state: str,
                             wait_s: int = 120) -> str:
    """Text update_worker.bat (O1). Prohodí *.tmp, spustí novou verzi a čeká až wait_s na ota_ok.txt.
    Když nová verze nenaběhne: ukončí ji (PID a název procesu z ota_pid.txt), vrátí *.prev a spustí starou.
    Bez ! a bez závorek v cestách uvnitř bloků (cmd); cesty se čtou z proměnných."""
    sd = os.path.abspath(app_dir)
    is_app = os.path.basename(sd).lower() == "app"
    script_name = os.path.basename(script_path)
    rs = re.sub(r"[^a-z]", "", str(restore_state or "").lower()) or "normal"
    loops = max(1, int(wait_s) // 2)
    names = ["worker_core.py", script_name, "locales.js", "VERSION"]
    L = ["@echo off",
         "chcp 65001 > nul",
         "setlocal DisableDelayedExpansion",
         f'set "HBW_APP={sd}"',
         f'set "HBW_PY={python_exe}"',
         f'set "HBW_SCRIPT={os.path.abspath(script_path)}"',
         'cd /d "%HBW_APP%"',
         'ping 127.0.0.1 -n 3 > nul || powershell -NoProfile -Command "Start-Sleep -Seconds 2" > nul 2>&1',
         f'if exist "%HBW_APP%\\{OTA_OK_FILE}" del /f /q "%HBW_APP%\\{OTA_OK_FILE}" > nul 2>&1',
         f'if exist "%HBW_APP%\\{OTA_PID_FILE}" del /f /q "%HBW_APP%\\{OTA_PID_FILE}" > nul 2>&1',
         "REM --- nove soubory (*.tmp) na misto; zalohy *.prev pripravil worker ---"]
    for n in names:
        L.append(f'for /l %%r in (1,1,5) do if exist "%HBW_APP%\\{n}.tmp" (move /y "%HBW_APP%\\{n}.tmp" "%HBW_APP%\\{n}" > nul 2>&1 || ping 127.0.0.1 -n 2 > nul)')
    if is_app:
        L.append('copy /y "%HBW_APP%\\VERSION" "%HBW_APP%\\..\\VERSION" > nul 2>&1')
    L += ["call :launch",
          f"REM --- O1: nova verze ma {int(wait_s)} s na zapis {OTA_OK_FILE} (nabehl jsem) ---",
          "set /a HBW_WAIT=0",
          ":wait_ok",
          f'if exist "%HBW_APP%\\{OTA_OK_FILE}" goto ok',
          f"if %HBW_WAIT% GEQ {loops} goto rollback",
          'ping 127.0.0.1 -n 3 > nul || powershell -NoProfile -Command "Start-Sleep -Seconds 2" > nul 2>&1',
          "set /a HBW_WAIT+=1",
          "goto wait_ok",
          ":ok",
          f'del /f /q "%HBW_APP%\\{OTA_OK_FILE}" > nul 2>&1',
          f'del /f /q "%HBW_APP%\\{OTA_PID_FILE}" > nul 2>&1',
          "goto done",
          ":rollback",
          f'if exist "%HBW_APP%\\{OTA_PID_FILE}" for /f "usebackq tokens=1,2" %%a in ("%HBW_APP%\\{OTA_PID_FILE}") do taskkill /f /t /fi "PID eq %%a" /fi "IMAGENAME eq %%b" > nul 2>&1',
          'ping 127.0.0.1 -n 3 > nul || powershell -NoProfile -Command "Start-Sleep -Seconds 2" > nul 2>&1']
    for n in names:
        L.append(f'if exist "%HBW_APP%\\{n}.tmp" del /f /q "%HBW_APP%\\{n}.tmp" > nul 2>&1')
        L.append(f'if exist "%HBW_APP%\\{n}.prev" copy /y "%HBW_APP%\\{n}.prev" "%HBW_APP%\\{n}" > nul')
    if is_app:
        L.append('copy /y "%HBW_APP%\\VERSION" "%HBW_APP%\\..\\VERSION" > nul 2>&1')
    L += [f'del /f /q "%HBW_APP%\\{OTA_PID_FILE}" > nul 2>&1',
          "call :launch",
          ":done",
          "endlocal",
          '(goto) 2>nul & del "%~f0"',
          ":launch",
          'if exist "%HBW_APP%\\..\\HBWorker.exe" (',
          '    cd /d "%HBW_APP%\\.."',
          f'    start "" "HBWorker.exe" --restore-state={rs}',
          ") else (",
          '    cd /d "%HBW_APP%"',
          f'    start "" "%HBW_PY%" "%HBW_SCRIPT%" --restore-state={rs}',
          ")",
          'cd /d "%HBW_APP%"',
          "exit /b 0"]
    return "\r\n".join(L) + "\r\n"


def stage_windows_update(manager_url: str, app_dir: str, script_path: str, api_request_fn,
                         current_version: str, selftest_fn=None, log_fn=None) -> dict:
    """Připraví Windows aktualizaci (viz výše). Vrací {"ok": bool, "reason", "detail", "target"};
    reason: same | download | integrity | selftest_failed | error. Při neúspěchu se nic nepřepíše."""
    app_dir = os.path.abspath(app_dir)
    stage = os.path.join(app_dir, OTA_STAGE_DIR)
    script_name = os.path.basename(script_path)
    names = ("worker_core.py", script_name, "locales.js", "VERSION")
    tmp_paths = [os.path.join(app_dir, n + ".tmp") for n in names]
    target_ver = ""

    def _cleanup(stage_only: bool = False):
        shutil.rmtree(stage, ignore_errors=True)
        if not stage_only:
            for p in tmp_paths:
                try:
                    if os.path.exists(p):
                        os.remove(p)
                except OSError:
                    pass

    try:
        set_ota_progress("check")
        rm = api_request_fn("GET", f"{manager_url}/api/update/manifest?target=windows", timeout=10)
        if rm.status_code != 200:
            if log_fn:
                log_fn(T("wc_deferring_auto_update_server", rm.status_code, "-"))
            return {"ok": False, "reason": "download", "detail": f"manifest HTTP {rm.status_code}"}
        mf = rm.json() or {}
        target_ver = str(mf.get("version") or "").strip()
        if not target_ver or target_ver == str(current_version or "").strip():
            return {"ok": False, "reason": "same", "detail": "", "target": target_ver}
        entries = {str(e.get("name")): e for e in (mf.get("files") or []) if isinstance(e, dict)}
        for req_name in ("worker_core.py", "worker.pyw", "VERSION"):
            if req_name not in entries:
                if log_fn:
                    log_fn(T("wc_ota_integrity_failed", req_name))
                return {"ok": False, "reason": "integrity", "detail": req_name, "target": target_ver}

        blobs = {}
        for n_done, name in enumerate(("worker_core.py", "worker.pyw", "VERSION", "locales.js")):
            set_ota_progress("download", n_done * 25)
            ent = entries.get(name)
            if not ent:
                continue
            url = str(ent.get("url") or "")
            if not url.startswith("/api/update/file/"):
                raise ValueError(f"unexpected OTA url for {name}")
            r = api_request_fn("GET", f"{manager_url}{url}", timeout=30)
            if r.status_code != 200:
                if log_fn:
                    log_fn(T("wc_deferring_auto_update_server", r.status_code, name))
                return {"ok": False, "reason": "download", "detail": f"{name} HTTP {r.status_code}", "target": target_ver}
            data = r.content or b""
            if hashlib.sha256(data).hexdigest() != str(ent.get("sha256") or "").strip().lower():
                if log_fn:
                    log_fn(T("wc_ota_integrity_failed", name))
                return {"ok": False, "reason": "integrity", "detail": name, "target": target_ver}
            blobs[name] = data

        def _txt(b: bytes) -> str:
            return b.decode("utf-8-sig").lstrip("\ufeff").replace("\r\n", "\n")

        texts = {"VERSION": f"{target_ver}\n"}
        if _txt(blobs["VERSION"]).strip() != target_ver:
            if log_fn:
                log_fn(T("wc_ota_integrity_failed", "VERSION"))
            return {"ok": False, "reason": "integrity", "detail": "VERSION", "target": target_ver}
        texts["worker_core.py"] = _txt(blobs["worker_core.py"])
        texts[script_name] = _txt(blobs["worker.pyw"])
        compile(texts["worker_core.py"], "worker_core.py", "exec")
        compile(texts[script_name], script_name, "exec")
        if "locales.js" in blobs:
            l_text = _txt(blobs["locales.js"])
            if parse_locales_js_text(l_text):
                texts["locales.js"] = l_text

        # 1) nová verze do app/ota_stage a zkušební načtení v samostatném procesu
        _cleanup(stage_only=True)
        os.makedirs(stage, exist_ok=True)
        for n, t in texts.items():
            with open(os.path.join(stage, n), "w", encoding="utf-8", newline="\n") as f:
                f.write(t)
        if selftest_fn:
            set_ota_progress("selftest")
            st_ok, st_detail = selftest_fn(stage, target_ver)
            if not st_ok:
                _cleanup()
                return {"ok": False, "reason": "selftest_failed", "detail": str(st_detail or "")[:400], "target": target_ver}

        # 2) *.tmp (nové) + *.prev (záloha současných) + záznam o pokusu s otisky obou sad
        files = {}
        for n in texts:
            dst = os.path.join(app_dir, n)
            with open(dst + ".tmp", "w", encoding="utf-8", newline="\n") as f:
                f.write(texts[n])
            prev_sha = ""
            if os.path.isfile(dst):
                shutil.copy2(dst, dst + ".prev")
                prev_sha = file_sha256(dst + ".prev")
            files[n] = {"new": file_sha256(dst + ".tmp"), "prev": prev_sha}
        rec = {"from": str(current_version or ""), "to": target_ver, "ts": int(time.time()), "files": files}
        rp = os.path.join(app_dir, OTA_ATTEMPT_FILE)
        with open(rp + ".tmp", "w", encoding="utf-8") as f:
            json.dump(rec, f, indent=2)
        os.replace(rp + ".tmp", rp)
        for fn in (OTA_OK_FILE, OTA_PID_FILE):
            try:
                os.remove(os.path.join(app_dir, fn))
            except OSError:
                pass
        _cleanup(stage_only=True)
        set_ota_progress("restart")
        return {"ok": True, "reason": "", "detail": "", "target": target_ver, "files": list(texts)}
    except Exception as e:
        if log_fn:
            log_fn(T("wc_auto_update_safety_guard", e))
        _cleanup()
        return {"ok": False, "reason": "error", "detail": str(e)[:300], "target": target_ver}


def sync_windows_package_files(manager_url: str, app_dir: str, api_request_fn, log_fn=None) -> int:
    """
    Aktualizace ostatních souborů Windows balíčku (ikona, .bat skripty, README, certifikát…) podle
    manifestu Manageru. Porovná SHA-256 místních souborů, stáhne jen rozdílné, ověří otisk a vymění.
    Běží nezávisle na verzi programu; config.json a program samotný nikdy nemění.
    Jen v instalaci z balíčku (program v app\\, kořen instalace o úroveň výš) – při spuštění přímo
    z repozitáře (workers\\) se nic nestahuje ani nemaže. Vrací počet změněných souborů.
    """
    app_dir = os.path.abspath(app_dir)
    if os.path.basename(app_dir).lower() != "app":
        return 0
    install_root = os.path.dirname(app_dir)
    try:
        rm = api_request_fn("GET", f"{manager_url}/api/update/manifest?target=windows", timeout=10)
        if rm.status_code != 200:
            return 0
        mf = rm.json() or {}
    except Exception:
        return 0

    def _dest(rel: str):
        rel = str(rel or "")
        if not rel or rel.startswith("/") or "\\" in rel or ":" in rel or any(p in ("", ".", "..") for p in rel.split("/")):
            return None
        parts = rel.split("/")
        if parts[-1].lower() == "config.json":
            return None
        dst = os.path.abspath(os.path.join(install_root, *parts))
        if os.path.commonpath([install_root, dst]) != install_root:
            return None
        return dst

    def _sha(path: str):
        try:
            h = hashlib.sha256()
            with open(path, "rb") as f:
                for blk in iter(lambda: f.read(1024 * 1024), b""):
                    h.update(blk)
            return h.hexdigest()
        except Exception:
            return None

    changed = 0
    for ent in (mf.get("package") or []):
        try:
            dst = _dest(ent.get("path"))
            want = str(ent.get("sha256") or "").lower()
            url = str(ent.get("url") or "")
            if not dst or not want or not url.startswith("/api/update/pkg"):
                continue
            if os.path.isfile(dst) and _sha(dst) == want:
                continue
            r = api_request_fn("GET", f"{manager_url}{url}", timeout=30)
            data = (r.content or b"") if r.status_code == 200 else None
            if data is None or hashlib.sha256(data).hexdigest() != want:
                if log_fn:
                    log_fn(T("wc_ota_integrity_failed", ent.get("path")))
                continue
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            tmp = dst + ".pkgtmp"
            with open(tmp, "wb") as f:
                f.write(data)
            os.replace(tmp, dst)
            changed += 1
            if log_fn:
                log_fn(T("wc_pkg_file_updated", ent.get("path")))
        except Exception as e:
            if log_fn:
                log_fn(T("wc_pkg_file_failed", ent.get("path"), e))
    for rel in (mf.get("remove") or []):
        try:
            dst = _dest(rel)
            if dst and os.path.isfile(dst):
                os.remove(dst)
                changed += 1
                if log_fn:
                    log_fn(T("wc_pkg_file_removed", rel))
        except Exception:
            pass
    return changed


def parse_hb_eta_to_seconds(eta_raw: str) -> int:
    if not eta_raw:
        return 0
    tot = 0
    mh = re.search(r"(\d+)h", eta_raw)
    mm = re.search(r"(\d+)m", eta_raw)
    ms = re.search(r"(\d+)s", eta_raw)
    if mh:
        tot += int(mh.group(1)) * 3600
    if mm:
        tot += int(mm.group(1)) * 60
    if ms:
        tot += int(ms.group(1))
    return tot


def compute_file_md5(filepath: str):
    if not filepath or not os.path.isfile(filepath):
        return None
    try:
        st = os.stat(filepath)
        ck = (filepath, st.st_mtime, st.st_size)
        if local_md5_cache.get("k_" + filepath) == ck:
            return local_md5_cache.get("v_" + filepath)
        h = hashlib.md5()
        with open(filepath, "rb") as f:
            while True:
                blk = f.read(1024 * 1024 * 4)
                if not blk:
                    break
                h.update(blk)
        dg = h.hexdigest()
        local_md5_cache["k_" + filepath] = ck
        local_md5_cache["v_" + filepath] = dg
        return dg
    except Exception:
        return None


# ==============================================================================
# 5b. SADY NÁSTROJŮ NA WORKERU – KAŽDÁ VE VLASTNÍ SLOŽCE (2.15.0-dev.7)
# ==============================================================================
TOOLSET_META_NAME = ".hbc-toolset.json"
TOOLSET_CURRENT_NAME = "current.json"


class ToolStore:
    """Nástroje ze sady od Manageru na workeru – každá sada (a každá generace po „Stáhnout znovu“) ve vlastní složce.

    Novou sadu si worker stáhne hned, i když převádí: stahuje se do nové složky a nic se nepřepisuje – proto to jde
    i na Windows, kde spuštěný .exe přepsat nejde. Každý převod si při startu zamkne nástroje, se kterými začal
    (acquire), a všechny jeho kroky (HandBrakeCLI, mkvmerge, mkvpropedit, ffprobe, 7-Zip) poběží z téže složky –
    jeden film nikdy napůl starými a napůl novými nástroji. Nové převody berou nejnovější složku (worker hlásí
    Manageru její otisky, brána „Čeká na nástroje“ ho tedy pustí hned po stažení). Starou složku worker smaže,
    až ji žádný převod nepoužívá (release / cleanup).

    Složka: <sada>_<otisk>_g<generace>[-N]; otisk = prvních 10 znaků SHA-1 z MD5 všech nástrojů. Uvnitř je popis
    .hbc-toolset.json – jen takové složky worker kdy maže. Aktuální složka je zapsaná v current.json (worker ji
    po restartu použije i bez spojení s Managerem)."""

    def __init__(self, root, files, download_fn, log_fn=None, gen_marker=None, legacy_markers=()):
        self.root = root
        self.files = dict(files)              # klíč nástroje (jako v manifestu Manageru) -> jméno souboru ve složce
        self.download_fn = download_fn        # (klíč, cílová cesta) -> stáhne soubor od Manageru; chyba = výjimka
        self.log = log_fn or (lambda _m: None)
        self.gen_marker = gen_marker          # generace ze starší verze (ploché nástroje v root) – jen pro převzetí
        self.legacy_markers = tuple(legacy_markers)
        self._lock = threading.RLock()
        self._sync_lock = threading.Lock()
        self._loaded = False
        self._current = None                  # jméno aktuální složky (nové převody)
        self._published = None               # ověřené cesty k nástrojům aktuální složky (zveřejní worker)
        self._users = {}                      # id převodu -> jméno složky, kterou používá
        self._snapshots = {}                  # id převodu -> cesty k nástrojům, se kterými začal
        self._failed = ""                     # naposledy nahlášená chyba stažení (stejnou nehlásit dokola)
        self._want = None                     # (otisk, generace) sady, kterou naposledy chtěl Manager

    # ---------------------------------------------------------------- pomocné
    @staticmethod
    def fingerprint(md5s) -> str:
        raw = "|".join(f"{k}={str(md5s[k]).lower()}" for k in sorted(md5s))
        return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:10]

    def _dir(self, name):
        return os.path.join(self.root, name)

    def _read_meta(self, path):
        try:
            with open(os.path.join(path, TOOLSET_META_NAME), "r", encoding="utf-8") as f:
                m = json.load(f)
            return m if isinstance(m, dict) and isinstance(m.get("files"), dict) else None
        except (OSError, ValueError):
            return None

    @staticmethod
    def _write_json(path, data):
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
        os.replace(tmp, path)

    def _folder_ok(self, name, meta=None) -> bool:
        """Všechny nástroje složky jsou na disku a mají MD5 z popisu (MD5 se počítá jen po změně souboru)."""
        d = self._dir(name)
        meta = meta or self._read_meta(d)
        if not meta or not meta.get("files"):
            return False
        for fi in meta["files"].values():
            if compute_file_md5(os.path.join(d, str(fi.get("name") or ""))) != str(fi.get("md5") or "").lower():
                return False
        return True

    def _sets(self):
        """Hotové složky sad (s popisem), nejnovější první."""
        out = []
        try:
            names = os.listdir(self.root)
        except OSError:
            return out
        for name in names:
            d = self._dir(name)
            if name.endswith(".part") or not os.path.isdir(d):
                continue
            m = self._read_meta(d)
            if m:
                out.append((name, m))
        out.sort(key=lambda nm: float(nm[1].get("created") or 0), reverse=True)
        return out

    def _label(self, name, meta=None):
        meta = meta or self._read_meta(self._dir(name)) or {}
        return str(meta.get("set") or name)

    def _save_current(self):
        try:
            self._write_json(os.path.join(self.root, TOOLSET_CURRENT_NAME), {"name": self._current or "", "updated": int(time.time())})
        except OSError:
            pass

    # ---------------------------------------------------------------- start workeru
    def load(self):
        """Start workeru: převzít ploché nástroje ze starší verze, načíst aktuální složku, uklidit staré.
        Konstruktor na disk nesahá (python worker_linux.py --selftest nic nezapisuje)."""
        with self._lock:
            if self._loaded:
                return
            self._loaded = True
        try:
            os.makedirs(self.root, exist_ok=True)
        except OSError:
            return
        self._migrate_flat()
        cur = ""
        try:
            with open(os.path.join(self.root, TOOLSET_CURRENT_NAME), "r", encoding="utf-8") as f:
                cur = str((json.load(f) or {}).get("name") or "")
        except (OSError, ValueError, AttributeError):
            cur = ""
        sets = self._sets()
        pick = None
        for name, m in sets:
            if name == cur and self._folder_ok(name, m):
                pick = name
                break
        if pick is None:
            pick = next((name for name, m in sets if self._folder_ok(name, m)), None)
        with self._lock:
            if self._current is None:
                self._current = pick
        self._save_current()
        self.cleanup()

    def _migrate_flat(self):
        """Nástroje ze starší verze (přímo ve složce bin) nebo z balíčku Windows workeru (app/bin) se přesunou do
        vlastní složky sady – worker je dál používá a nestahuje je znovu, když jsou stejné jako u Manageru."""
        flat = {k: os.path.join(self.root, fn) for k, fn in self.files.items() if os.path.isfile(os.path.join(self.root, fn))}
        if not flat:
            return
        md5s = {k: compute_file_md5(p) for k, p in flat.items()}
        if not all(md5s.values()):
            return
        gen = None
        if self.gen_marker and os.path.isfile(self.gen_marker):
            try:
                with open(self.gen_marker, "r", encoding="utf-8") as f:
                    gen = int(f.read().strip() or 0) or None
            except (OSError, ValueError):
                gen = None
        fp = self.fingerprint(md5s)
        name = self._new_name("legacy", fp, gen or 0)
        tmp = self._dir(name + ".part")
        shutil.rmtree(tmp, ignore_errors=True)
        moved = []
        try:
            os.makedirs(tmp)
            for k, p in flat.items():
                os.replace(p, os.path.join(tmp, self.files[k]))
                moved.append(k)
            self._write_json(os.path.join(tmp, TOOLSET_META_NAME), {
                "set": "", "fp": fp, "gen": gen, "legacy": True, "created": time.time(),
                "files": {k: {"name": self.files[k], "md5": md5s[k]} for k in flat}})
            os.replace(tmp, self._dir(name))
        except OSError:
            # nástroj právě běží (Windows) – vrátit zpět; nástroje pak worker stáhne od Manageru do nové složky
            for k in moved:
                try:
                    os.replace(os.path.join(tmp, self.files[k]), flat[k])
                except OSError:
                    pass
            shutil.rmtree(tmp, ignore_errors=True)
            return
        for mk in self.legacy_markers + ((self.gen_marker,) if self.gen_marker else ()):
            try:
                os.remove(mk)
            except OSError:
                pass
        self.log(T('w_tools_migrated', name))

    def _new_name(self, set_tag, fp, gen):
        base = f"{re.sub(r'[^A-Za-z0-9._-]', '', str(set_tag or ''))[:40] or 'manager'}_{fp}_g{int(gen or 0)}"
        name, n = base, 1
        while os.path.exists(self._dir(name)) or os.path.exists(self._dir(name + ".part")):
            n += 1
            name = f"{base}-{n}"
        return name

    # ---------------------------------------------------------------- synchronizace s Managerem
    def sync(self, manifest, gen) -> bool:
        """Manifest Manageru pro platformu workeru ({klíč: {available, md5, size, set}}) → zajistí hotovou složku
        s těmito nástroji a udělá ji aktuální. Stahuje mimo zámek – převody běží dál se svými nástroji.
        Vrací True, když se aktuální složka změnila."""
        self.load()
        want, sizes, set_tag = {}, {}, ""
        for k, ti in (manifest or {}).items():
            if k in self.files and isinstance(ti, dict) and ti.get("available") and ti.get("md5"):
                want[k] = str(ti["md5"]).strip().lower()
                sizes[k] = int(ti.get("size") or 0)
                set_tag = set_tag or str(ti.get("set") or "")
        if not want:
            return False
        gen = int(gen or 0)
        fp = self.fingerprint(want)
        self._want = (fp, gen)
        with self._sync_lock:
            # 1) Taková složka už je (aktuální, převzatá ze starší verze, nebo z dřívějška)
            with self._lock:
                cur = self._current
            cands = sorted(self._sets(), key=lambda nm: nm[0] != cur)
            for name, m in cands:
                if m.get("fp") == fp and (m.get("gen") in (gen, None)) and self._folder_ok(name, m):
                    if m.get("gen") is None:   # převzaté ploché nástroje: generaci od teď známe
                        m["gen"] = gen
                        if set_tag and not m.get("set"):
                            m["set"] = set_tag
                        try:
                            self._write_json(os.path.join(self._dir(name), TOOLSET_META_NAME), m)
                        except OSError:
                            pass
                    return self._switch(name)
            # 2) Stáhnout do nové složky (rozpracovaná .part se stejným otiskem se dokončí)
            tmp, name = None, None
            try:
                for nm in os.listdir(self.root):
                    if nm.endswith(".part") and nm.startswith(f"{re.sub(r'[^A-Za-z0-9._-]', '', set_tag)[:40] or 'manager'}_{fp}_g{gen}"):
                        pm = self._read_meta(self._dir(nm)) or {}
                        if pm.get("fp") == fp and pm.get("gen") == gen:
                            tmp, name = self._dir(nm), nm[:-5]
                            break
            except OSError:
                pass
            if tmp is None:
                name = self._new_name(set_tag, fp, gen)
                tmp = self._dir(name + ".part")
                try:
                    os.makedirs(tmp, exist_ok=True)
                    self._write_json(os.path.join(tmp, TOOLSET_META_NAME), {
                        "set": set_tag, "fp": fp, "gen": gen, "partial": True, "created": time.time(),
                        "files": {k: {"name": self.files[k], "md5": md5} for k, md5 in want.items()}})
                except OSError as e:
                    self._note_failure(set_tag or name, e)
                    return False
            # nástroj, který se nezměnil, se zkopíruje z jiné složky (stahuje se jen to, co je v sadě nové)
            plan = []
            for k, md5 in want.items():
                dst = os.path.join(tmp, self.files[k])
                if compute_file_md5(dst) != md5:
                    plan.append((k, md5, dst, self._local_source(k, md5)))
            dl_size = sum(sizes.get(k, 0) for k, _m, _d, srcp in plan if not srcp)
            if dl_size and not self._failed:
                self.log(T('w_tools_set_downloading', set_tag or name, f"{dl_size / (1024 * 1024):.0f}"))
            for k, md5, dst, srcp in plan:
                part = dst + ".dl"
                try:
                    got = None
                    if srcp:
                        try:
                            shutil.copyfile(srcp, part)
                            got = compute_file_md5(part)
                        except OSError:
                            got = None
                    if got != md5:
                        self.download_fn(k, part)
                        got = compute_file_md5(part)
                    if got != md5:
                        raise ValueError(f"MD5 {self.files[k]}: {str(got)[:8]} != {md5[:8]}")
                    if os.name != "nt":
                        os.chmod(part, 0o755)
                    os.replace(part, dst)
                except Exception as e:
                    try:
                        os.remove(part)
                    except OSError:
                        pass
                    self._note_failure(set_tag or name, e)
                    return False
            try:
                meta = self._read_meta(tmp) or {}
                meta.pop("partial", None)
                meta["created"] = time.time()
                self._write_json(os.path.join(tmp, TOOLSET_META_NAME), meta)
                for attempt in range(5):   # Windows: antivir může soubor chvíli držet
                    try:
                        os.replace(tmp, self._dir(name))
                        break
                    except OSError:
                        if attempt == 4:
                            raise
                        time.sleep(0.5)
            except OSError as e:
                self._note_failure(set_tag or name, e)
                return False
            self._failed = ""
            return self._switch(name)

    def _local_source(self, key, md5):
        """Stejný nástroj (MD5) v jiné hotové složce sady – zkopíruje se místo stažení."""
        for name, m in self._sets():
            fi = (m.get("files") or {}).get(key) or {}
            if str(fi.get("md5") or "").lower() == md5:
                p = os.path.join(self._dir(name), str(fi.get("name") or ""))
                if compute_file_md5(p) == md5:
                    return p
        return None

    def _note_failure(self, label, err):
        msg = f"{label}: {err}"
        if msg != self._failed:
            self._failed = msg
            self.log(T('w_tools_set_failed', label, err))

    def _switch(self, name) -> bool:
        with self._lock:
            if self._current == name:
                return False
            self._current = name
            self._published = None   # worker cesty nové složky znovu ověří a zveřejní (publish)
        self._save_current()
        self.log(T('w_tools_set_switched', self._label(name)))
        self.cleanup()
        return True

    # ---------------------------------------------------------------- cesty pro nové převody a pro běžící převody
    def current_name(self):
        with self._lock:
            return self._current

    def current_label(self) -> str:
        """Název sady v aktuální složce („tools-2026.12.03“), "" = žádná."""
        n = self.current_name()
        return self._label(n) if n else ""

    def current_gen(self):
        """Generace nástrojů aktuální složky (None = neznámá / žádná složka)."""
        with self._lock:
            cur = self._current
        if not cur:
            return None
        g = (self._read_meta(self._dir(cur)) or {}).get("gen")
        return int(g) if isinstance(g, int) else None

    def current_paths(self) -> dict:
        """Nástroje aktuální složky, které jsou na disku (ještě neověřené spuštěním)."""
        with self._lock:
            cur = self._current
        if not cur:
            return {}
        d = self._dir(cur)
        return {k: os.path.join(d, fn) for k, fn in self.files.items() if os.path.isfile(os.path.join(d, fn))}

    def publish(self, paths):
        """Ověřené cesty k nástrojům aktuální složky – s nimi začnou nové převody."""
        with self._lock:
            self._published = dict(paths or {})

    def acquire(self, job_id, fallback=None) -> dict:
        """Převod začíná: zamkne si aktuální nástroje (a jejich složku) až do release."""
        with self._lock:
            snap = dict(self._published) if self._published is not None else dict((fallback() if fallback else None) or {})
            self._snapshots[job_id] = snap
            if self._current:
                self._users[job_id] = self._current
            return dict(snap)

    def job_paths(self, job_id, fallback=None) -> dict:
        """Nástroje, se kterými převod začal (všechny jeho kroky z jedné složky)."""
        with self._lock:
            snap = self._snapshots.get(job_id)
            if snap is None:
                snap = self._published if self._published is not None else ((fallback() if fallback else None) or {})
            return dict(snap)

    def release(self, job_id):
        with self._lock:
            self._snapshots.pop(job_id, None)
            self._users.pop(job_id, None)
        self.cleanup()

    def in_use(self) -> dict:
        with self._lock:
            return dict(self._users)

    # ---------------------------------------------------------------- úklid
    def cleanup(self):
        """Smaže složky sad, které nejsou aktuální a žádný převod je nepoužívá (jen složky s popisem
        .hbc-toolset.json – nic jiného ve složce bin worker nemaže). Rozpracovanou .part sady, kterou Manager
        pořád chce, nechá (další pokus naváže), jinou jen když se zrovna nestahuje."""
        with self._lock:
            if not self._loaded:
                return
            keep = set(self._users.values())
            if self._current:
                keep.add(self._current)
        downloading = self._sync_lock.locked()
        try:
            names = os.listdir(self.root)
        except OSError:
            return
        for name in names:
            d = self._dir(name)
            if not os.path.isdir(d) or name in keep:
                continue
            m = self._read_meta(d)
            if not m:
                continue
            if name.endswith(".part"):
                if downloading or (m.get("fp"), m.get("gen")) == self._want:
                    continue
            shutil.rmtree(d, ignore_errors=True)
            if not os.path.exists(d):
                for k in [k for k in list(local_md5_cache) if k[2:].startswith(d + os.sep)]:
                    local_md5_cache.pop(k, None)
                if not name.endswith(".part"):
                    self.log(T('w_tools_set_removed', str(m.get("set") or name)))


# ==============================================================================
# 6. ANALÝZA ZDROJE, .ISO / .MPLS HLAVIČEK, BITRATU A TITULKŮ
# ==============================================================================
def get_file_size(path: str) -> int:
    try:
        if os.path.isfile(path):
            return os.path.getsize(path)
        if os.path.isdir(path):
            tot = 0
            for dp, _, fns in os.walk(path):
                for f in fns:
                    fp = os.path.join(dp, f)
                    if not os.path.islink(fp):
                        tot += os.path.getsize(fp)
            return tot
    except Exception:
        pass
    return 0


def find_largest_media_file_in_dir(dir_path: str):
    best_f = None
    best_s = -1
    exts = ('.m2ts', '.mkv', '.mp4', '.m4v', '.ts', '.vob', '.avi', '.mov')
    try:
        for rd, _, fns in os.walk(dir_path):
            for f in fns:
                fl = f.lower()
                if fl == "video_ts.vob" or fl.startswith("vts_01_0."):
                    continue
                if fl.endswith(exts):
                    fp = os.path.join(rd, f)
                    try:
                        sz = os.path.getsize(fp)
                        if sz > best_s:
                            best_s = sz
                            best_f = fp
                    except Exception:
                        pass
    except Exception:
        pass
    return best_f


def parse_mpls_header_info(mpls_bytes: bytes):
    if not mpls_bytes or len(mpls_bytes) < 64 or b"MPLS" not in mpls_bytes[:8]:
        return [], 0.0
    clips = []
    total_dur_sec = 0.0
    try:
        pl_offset = struct.unpack_from(">I", mpls_bytes, 8)[0]
        if 0 < pl_offset + 10 <= len(mpls_bytes):
            num_items = struct.unpack_from(">H", mpls_bytes, pl_offset + 6)[0]
            pos = pl_offset + 10
            for _ in range(num_items):
                if pos + 22 > len(mpls_bytes):
                    break
                item_len = struct.unpack_from(">H", mpls_bytes, pos)[0]
                if item_len < 20 or pos + 2 + item_len > len(mpls_bytes):
                    break
                clip_id = mpls_bytes[pos + 2:pos + 7].decode("ascii", errors="ignore")
                codec_id = mpls_bytes[pos + 7:pos + 11]
                if clip_id.isdigit() and codec_id == b"M2TS":
                    clips.append(clip_id)
                    in_t = struct.unpack_from(">I", mpls_bytes, pos + 14)[0]
                    out_t = struct.unpack_from(">I", mpls_bytes, pos + 18)[0]
                    if out_t > in_t:
                        seg_s = (out_t - in_t) / 45000.0
                        if 0.0 < seg_s < 43200.0:
                            total_dur_sec += seg_s
                pos += 2 + item_len
    except Exception:
        pass

    if not clips:
        for c in re.findall(rb"(\d{5})M2TS", mpls_bytes):
            cs = c.decode("ascii")
            clips.append(cs)
    return clips, round(total_dur_sec, 2)


def inspect_iso_mpls_via_7z(iso_path: str, mpls_upper: str, sevenzip_bin: str = None):
    sz_b = sevenzip_bin or shutil.which("7zz") or shutil.which("7z") or shutil.which("7za")
    if not sz_b or not os.path.isfile(iso_path):
        return 0, [], b""
    try:
        clips = []
        mb = b""
        if mpls_upper:
            rm = subprocess.run(
                [sz_b, "e", "-so", iso_path, f"-ir!*{mpls_upper}", f"-ir!*{mpls_upper.lower()}", "-xr!*BACKUP*", "-xr!*backup*"],
                capture_output=True, timeout=25, creationflags=SubprocFlags()
            )
            mb = rm.stdout or b""
            if b"MPLS" not in mb[:8]:
                rm = subprocess.run(
                    [sz_b, "e", "-so", iso_path, f"-ir!*{mpls_upper}", f"-ir!*{mpls_upper.lower()}"],
                    capture_output=True, timeout=25, creationflags=SubprocFlags()
                )
                mb = rm.stdout or b""
            if b"MPLS" in mb[:8]:
                clips, _ = parse_mpls_header_info(mb)

        rl = subprocess.run(
            [sz_b, "l", "-slt", "-sccUTF-8", iso_path],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=25, creationflags=SubprocFlags()
        )
        c_sz = {}
        cp = ""
        for ln in (rl.stdout or "").splitlines():
            ls = ln.strip()
            if ls.startswith("Path = "):
                cp = os.path.basename(ls[7:].strip().replace("\\", "/")).upper()
            elif ls.startswith("Size = ") and cp.endswith(".M2TS"):
                cid = cp[:5]
                try:
                    sv = int(ls[7:].strip())
                    if sv > 0:
                        c_sz[cid] = max(c_sz.get(cid, 0), sv)
                except Exception:
                    pass

        if clips:
            matched_sz = sum(c_sz.get(cid, 0) for cid in clips if cid in c_sz)
            if matched_sz > 0:
                return matched_sz, clips, mb
        if c_sz:
            best_cid = max(c_sz, key=lambda k: c_sz[k])
            return c_sz[best_cid], (clips if clips else [best_cid]), mb
        return 0, clips, mb
    except Exception:
        return 0, [], b""


def parse_bluray_iso_mpls_details(iso_path: str, mpls_name: str, min_valid_bytes: int = 100 * 1024 * 1024, sevenzip_bin: str = None):
    if not iso_path or not os.path.isfile(iso_path) or not iso_path.lower().endswith(".iso"):
        return 0, [], b""
    m_up = (mpls_name or "").strip().upper()
    if m_up and not m_up.endswith(".MPLS"):
        m_up = f"{int(m_up):05d}.MPLS" if m_up.isdigit() else ""

    iso_sz = os.path.getsize(iso_path)
    eff_min = max(5 * 1024 * 1024, min_valid_bytes) if m_up else (max(min_valid_bytes, 500 * 1024 * 1024) if iso_sz > 2 * (1024**3) else min_valid_bytes)

    try:
        with open(iso_path, "rb") as f:
            buf = f.read(64 * 1024 * 1024)
        if len(buf) >= 65536:
            efe_s, efe_p = {}, {}
            bl = len(buf)
            for pos in range(0, bl - 2048, 2048):
                tid = struct.unpack_from("<H", buf, pos)[0]
                if tid in (261, 266):
                    tloc = struct.unpack_from("<I", buf, pos + 12)[0]
                    ilen = struct.unpack_from("<Q", buf, pos + 56)[0]
                    if tloc > 0 and ilen > 0:
                        efe_s[tloc] = ilen
                        efe_p[tloc] = pos

            if efe_s:
                m2ts_m = {}
                m_lbn = None
                for m in re.finditer(rb"(?:\x08([0-9]{5}\.(?:M2TS|MPLS|m2ts|mpls))|\x10((?:\x00[0-9A-Za-z\.]){10}))", buf):
                    mp = m.start()
                    fn = m.group(1).decode("ascii", errors="ignore").upper() if m.group(1) else m.group(2)[1::2].decode("ascii", errors="ignore").upper()
                    fs = mp - 38
                    if fs >= 0 and buf[fs:fs + 2] == b"\x01\x01":
                        lbn = struct.unpack_from("<I", buf, fs + 24)[0]
                        if fn.endswith(".M2TS") and lbn in efe_s:
                            cid = fn[:5]
                            m2ts_m[cid] = max(m2ts_m.get(cid, 0), efe_s[lbn])
                        elif m_up and fn == m_up:
                            m_lbn = lbn

                if m2ts_m and m_lbn and m_lbn in efe_p:
                    ep = efe_p[m_lbn]
                    tid = struct.unpack_from("<H", buf, ep)[0]
                    iflg = struct.unpack_from("<H", buf, ep + 30)[0] & 0x07
                    lea = struct.unpack_from("<I", buf, ep + (208 if tid == 266 else 168))[0]
                    ado = ep + (216 if tid == 266 else 176) + lea
                    mb = b""
                    if iflg == 3 and ado + 64 < bl:
                        mb = buf[ado:ado + min(efe_s[m_lbn], 16384)]
                    elif iflg in (0, 1) and ado + 8 <= bl:
                        albn = struct.unpack_from("<I", buf, ado + 4)[0]
                        tp = ep + ((albn - m_lbn) * 2048)
                        if 0 <= tp < bl - 2048 and buf[tp:tp + 4] == b"MPLS":
                            mb = buf[tp:tp + min(efe_s[m_lbn], 65536)]

                    if mb and b"MPLS" in mb[:8]:
                        clips, _ = parse_mpls_header_info(mb)
                        if clips and all(cid in m2ts_m for cid in clips):
                            tot_s = sum(m2ts_m.get(cid, 0) for cid in clips)
                            if tot_s >= eff_min:
                                return tot_s, clips, mb

                if not m_up and m2ts_m:
                    best_cid = max(m2ts_m, key=lambda k: m2ts_m[k])
                    if m2ts_m[best_cid] >= eff_min:
                        return m2ts_m[best_cid], [best_cid], b""
    except Exception:
        pass

    s7, c7, b7 = inspect_iso_mpls_via_7z(iso_path, m_up, sevenzip_bin=sevenzip_bin)
    if s7 >= eff_min:
        return s7, c7, b7
    return 0, c7, b7


def inspect_bluray_iso_playlist_bytes(iso_path: str, mpls_name: str, min_valid_bytes: int = 100 * 1024 * 1024, sevenzip_bin: str = None) -> int:
    sz, _, _ = parse_bluray_iso_mpls_details(iso_path, mpls_name, min_valid_bytes=min_valid_bytes, sevenzip_bin=sevenzip_bin)
    return sz


def _parse_tag_duration_sec(dur_val) -> float:
    if not dur_val:
        return 0.0
    s = str(dur_val).strip()
    m = re.match(r"^(\d+):(\d+):(\d+(?:\.\d+)?)", s)
    if m:
        try:
            return int(m.group(1)) * 3600.0 + int(m.group(2)) * 60.0 + float(m.group(3))
        except Exception:
            pass
    try:
        return float(s)
    except Exception:
        return 0.0


_OUT_SUB_LABEL = {"hdmv_pgs_subtitle": "PGS", "dvd_subtitle": "VobSub", "subrip": "SRT", "ass": "ASS", "ssa": "SSA",
                  "mov_text": "TX3G", "webvtt": "VTT", "dvb_subtitle": "DVB"}
_OUT_AUDIO_LABEL = {"truehd": "TrueHD", "eac3": "E-AC3", "ac3": "AC3", "aac": "AAC", "flac": "FLAC", "opus": "Opus", "mp3": "MP3",
                    "mp2": "MP2", "vorbis": "Vorbis", "alac": "ALAC", "mlp": "MLP"}


def output_tracks(file_path: str, ffprobe_bin: str = None, gap_added=()):
    """Skutečné stopy hotového souboru (2.16.0-dev.18) – pošlou se Manageru s dokončením úlohy, aby detail úlohy
    a Dokončené ukázaly, co v souboru opravdu je, vedle toho, co se plánovalo. Chyba ani chybějící ffprobe převod
    neovlivní (None = Manager ukáže jen plán). gap_added = pořadí AC3 přidaných kvůli začátku zvuku (fill_audio_gap) – do
    porovnání s plánem nepatří."""
    fp_b = ffprobe_bin or shutil.which("ffprobe") or shutil.which("ffprobe.exe")
    if not fp_b or not file_path or not os.path.isfile(file_path):
        return None
    try:
        cmd = [fp_b, "-v", "error", "-show_entries",
               "stream=index,codec_type,codec_name,profile,channels,bit_rate:stream_tags=language,title,BPS,BPS-eng:"
               "stream_disposition=default,forced," + ",".join(TRACK_FLAGS), "-of", "json", file_path]
        _, d = ffprobe_streams_json(cmd, 25)
        out = {"audio": [], "subs": []}
        for st in d.get("streams") or []:
            tags, dsp = st.get("tags") or {}, st.get("disposition") or {}
            cn, prof = str(st.get("codec_name") or "").lower(), str(st.get("profile") or "")
            row = {"lang": str(tags.get("language") or "und"), "title": str(tags.get("title") or "")[:80], "def": bool(dsp.get("default"))}
            fl = _disp_flags(dsp)
            if fl:
                row["fl"] = fl                         # příznaky ze zdroje (2.17.0-dev.7)
            if st.get("codec_type") == "audio":
                if cn == "dts":
                    up = prof.upper()
                    lab = "DTS" if "HD" not in up else ("DTS-HD HRA" if "HRA" in up else ("DTS-HD MA DTS:X" if "DTS:X" in up else "DTS-HD MA"))
                elif cn.startswith("pcm_"):
                    lab = "LPCM"
                else:
                    lab = _OUT_AUDIO_LABEL.get(cn, cn.upper()) + (" Atmos" if "atmos" in prof.lower() else "")
                try:
                    br = int(float(st.get("bit_rate") or tags.get("BPS") or tags.get("BPS-eng") or 0) / 1000)
                except (TypeError, ValueError):
                    br = 0
                if len(out["audio"]) in gap_added:
                    row["gap"] = 1
                out["audio"].append(dict(row, codec=lab, ch=int(st.get("channels") or 0), br=br))
            elif st.get("codec_type") == "subtitle":
                out["subs"].append(dict(row, codec=_OUT_SUB_LABEL.get(cn, cn.upper()), forced=bool(dsp.get("forced"))))
        return out if (out["audio"] or out["subs"]) else None
    except Exception:
        return None


def probe_media_bitrates(file_path: str, ffprobe_bin: str = None):
    if file_path and os.path.isfile(file_path) and os.path.abspath(file_path) in _pending_audio_titles:
        mp_hint = _resolve_sibling_tool(ffprobe_bin, ("mkvpropedit.exe", "mkvpropedit") if os.name == "nt" else ("mkvpropedit", "mkvpropedit.exe"))
        sync_mkv_audio_titles(file_path, mkvpropedit_bin=mp_hint or None)

    fp_b = ffprobe_bin or shutil.which("ffprobe") or shutil.which("ffprobe.exe")
    if not fp_b or not file_path or not os.path.exists(file_path):
        return 0, 0
    tgt = find_largest_media_file_in_dir(file_path) if os.path.isdir(file_path) else file_path
    if not tgt or not os.path.isfile(tgt) or tgt.lower().endswith(".iso"):
        return 0, 0

    try:
        cmd = [
            fp_b, "-v", "error",
            "-show_entries", "format=bit_rate,duration,size:stream=index,codec_type,codec_name,profile,bit_rate,channels,sample_rate,bits_per_raw_sample,bits_per_sample:stream_tags=BPS,BPS-eng,NUMBER_OF_BYTES,NUMBER_OF_BYTES-eng,DURATION,DURATION-eng",
            "-of", "json", tgt
        ]
        _, d = ffprobe_streams_json(cmd, 15)
        sts = d.get("streams") or []
        fmt = d.get("format") or {}

        fmt_dur = _parse_tag_duration_sec(fmt.get("duration"))
        v_bps = 0
        a_bps = 0
        a_est_bps = 0

        for s in sts:
            ct = s.get("codec_type")
            tgs = s.get("tags") or {}
            bv = s.get("bit_rate") or tgs.get("BPS") or tgs.get("BPS-eng")
            try:
                bi = int(float(bv)) if bv else 0
            except Exception:
                bi = 0

            if bi <= 0:
                nb_raw = tgs.get("NUMBER_OF_BYTES") or tgs.get("NUMBER_OF_BYTES-eng")
                st_dur = _parse_tag_duration_sec(tgs.get("DURATION") or tgs.get("DURATION-eng")) or fmt_dur
                if nb_raw and st_dur > 1.0:
                    try:
                        nb_i = int(str(nb_raw).strip())
                        if nb_i > 0:
                            bi = int(round((nb_i * 8.0) / st_dur))
                    except Exception:
                        pass

            if ct == "video" and v_bps == 0 and bi > 0:
                v_bps = bi
            elif ct == "audio":
                cn = str(s.get("codec_name") or "").lower()
                prof = str(s.get("profile") or "").lower()
                ch = int(s.get("channels") or 2)
                if bi == 0 and cn.startswith("pcm_"):
                    bits = int(s.get("bits_per_raw_sample") or s.get("bits_per_sample") or 16)
                    bi = int(s.get("sample_rate") or 48000) * ch * max(16, bits)
                if 0 < bi < 25000000:
                    a_bps += bi
                else:
                    fam = _norm_codec_family(cn, prof)
                    if fam in ("truehd", "dtshd"):
                        a_est_bps += 3200000 if ch >= 6 else 1800000
                    elif fam == "dts":
                        a_est_bps += 1509000 if ch >= 5 else 768000
                    elif fam == "eac3":
                        a_est_bps += 640000 if ch >= 5 else 256000
                    elif fam == "ac3":
                        a_est_bps += 640000 if ch >= 5 else 192000
                    elif fam == "flac":
                        a_est_bps += 1500000 if ch >= 5 else 850000
                    elif fam in ("aac", "opus", "mp3"):
                        a_est_bps += 384000 if ch >= 5 else 160000

        eff_a_bps = a_bps if a_bps > 0 else min(a_est_bps, 12000000)
        f_bps = int(float(fmt.get("bit_rate") or 0)) if fmt.get("bit_rate") else 0
        if f_bps <= 0 and fmt_dur > 5.0:
            try:
                f_sz = int(fmt.get("size") or os.path.getsize(tgt))
                if f_sz > 0:
                    f_bps = int(round((f_sz * 8.0) / fmt_dur))
            except Exception:
                pass

        if v_bps == 0 and f_bps > eff_a_bps:
            v_bps = max(0, f_bps - (a_bps + a_est_bps))

        return int(round(v_bps / 1000.0)), int(round(eff_a_bps / 1000.0))
    except Exception:
        return 0, 0


# ==============================================================================
# OVĚŘENÍ PLAYLISTU PŘED PŘEVODEM BLU-RAY (2.16.0-dev.3)
# ==============================================================================
# Číslo titulu Blu-ray závisí na verzi HandBrake (libbluray). Úloha nese číslo titulu i playlist ze skenu, ze kterého
# vznikla (GUI, Manager); worker si před převodem ověří, že jeho HandBrake má pod tímto číslem stejný playlist. Když ne,
# najde titul se stejným playlistem, jinak úlohu zastaví se srozumitelnou chybou. Pre-Mux se netýká (převádí z MKV).
_SCAN_TITLE_RE = re.compile(r"^\s*\+ title (\d+):", re.M)
_SCAN_PLAYLIST_RE = re.compile(r"^\s*\+ playlist:\s*(\d{1,5})\.mpls", re.I | re.M)


def expected_bd_playlist(job_node: dict, root_item: dict = None) -> str:
    """Playlist úlohy („00800“) ze SourceTitleInfo / Title, jinak ""."""
    ri = root_item if isinstance(root_item, dict) else {}
    t_meta = ri.get("Title") if isinstance(ri.get("Title"), dict) else {}
    s_info = ri.get("SourceTitleInfo") if isinstance(ri.get("SourceTitleInfo"), dict) else {}
    pl = t_meta.get("Playlist") if t_meta.get("Playlist") is not None else s_info.get("Playlist")
    if isinstance(pl, bool):
        return ""
    if isinstance(pl, int):
        return f"{pl:05d}" if pl >= 0 else ""
    m = re.search(r"(\d{1,5})\.mpls", str(pl or ""), re.I)
    return f"{int(m.group(1)):05d}" if m else ""


def job_title_number(job_node: dict) -> int:
    src = job_node.get("Source") if isinstance(job_node.get("Source"), dict) else {}
    for v in (job_node.get("Title"), src.get("Title")):
        try:
            if v is not None and int(v) > 0:
                return int(v)
        except (TypeError, ValueError):
            pass
    return 1


_SCAN_DURATION_RE = re.compile(r"^\s*\+ duration:\s*(\d+):(\d\d):(\d\d)")
_SCAN_SECTION_RE = re.compile(r"^\s*\+ (chapters|audio tracks|subtitle tracks):\s*$")
_SCAN_CHAPTER_RE = re.compile(r"^\s*\+ (\d+): duration (\d+):(\d\d):(\d\d)")
_SCAN_TRACK_RE = re.compile(r"^\s{4,}\+ (\d+), (.*)$")
_SCAN_ISO639_RE = re.compile(r"\(iso639-2: ([a-z]{3})\)")


def scan_titles_info(hb_bin: str, source: str, title: int = 0, timeout: int = 300) -> dict:
    """{číslo titulu: {"playlist": „00800“, "duration": s, "chapters": [s, …], "audio": [jazyk, …], "subs": počet}}
    ze skenu HandBrakeCLI (title 0 = všechny tituly). Krátké tituly se nevynechají."""
    try:
        res = run_tool([hb_bin, "-i", source, "-t", str(int(title)), "--previews", "2:0", "--min-duration", "0", "--scan"],
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout,
                       creationflags=SubprocFlags(), env=hb_subprocess_env())
    except Exception:
        return {}
    out = (res.stdout or "") + "\n" + (res.stderr or "")
    found, cur, sec = {}, None, ""
    for ln in out.splitlines():
        mt = _SCAN_TITLE_RE.match(ln)
        if mt:
            cur, sec = int(mt.group(1)), ""
            found.setdefault(cur, {"playlist": "", "duration": None, "chapters": [], "audio": [], "subs": 0})
            continue
        if cur is None:
            continue
        ti = found[cur]
        mp = _SCAN_PLAYLIST_RE.match(ln)
        if mp:
            ti["playlist"] = ti["playlist"] or f"{int(mp.group(1)):05d}"
            continue
        md = _SCAN_DURATION_RE.match(ln)
        if md and ti["duration"] is None:
            ti["duration"] = int(md.group(1)) * 3600 + int(md.group(2)) * 60 + int(md.group(3))
            continue
        ms = _SCAN_SECTION_RE.match(ln)
        if ms:
            sec = ms.group(1)
            continue
        if sec == "chapters":
            mc_ = _SCAN_CHAPTER_RE.match(ln)
            if mc_:
                ti["chapters"].append(int(mc_.group(2)) * 3600 + int(mc_.group(3)) * 60 + int(mc_.group(4)))
                continue
        mtr = _SCAN_TRACK_RE.match(ln)
        if mtr and sec == "audio tracks":
            ml = _SCAN_ISO639_RE.search(mtr.group(2))
            ti["audio"].append(ml.group(1) if ml else "und")
        elif mtr and sec == "subtitle tracks":
            ti["subs"] += 1
        elif not ln.startswith("    "):
            sec = ""
    return found


def scan_title_playlists(hb_bin: str, source: str, title: int = 0, timeout: int = 300) -> dict:
    """{číslo titulu: „00800“} ze skenu HandBrakeCLI (title 0 = všechny tituly)."""
    return {t: x["playlist"] for t, x in scan_titles_info(hb_bin, source, title, timeout).items() if x.get("playlist")}


def _hms_s(v):
    """Délka z úlohy: „01:56:53“ (GUI) nebo {Hours, Minutes, Seconds} (libhb) → sekundy, jinak None."""
    if isinstance(v, dict):
        try:
            return int(v.get("Hours") or 0) * 3600 + int(v.get("Minutes") or 0) * 60 + int(v.get("Seconds") or 0)
        except (TypeError, ValueError):
            return None
    m = re.match(r"^\s*(\d+):(\d\d):(\d\d)", str(v or ""))
    return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + int(m.group(3)) if m else None


def job_title_fingerprint(root_item: dict) -> dict:
    """Délka, kapitoly, jazyky zvuku a počet titulků titulu z úlohy (SourceTitleInfo z GUI / Manageru, nebo Title
    z formátu libhb) – k nalezení shodného playlistu, když HandBrake na tomto workeru playlist úlohy vynechal jako kopii."""
    ri = root_item if isinstance(root_item, dict) else {}
    sti = ri.get("SourceTitleInfo") if isinstance(ri.get("SourceTitleInfo"), dict) else None
    tm = ri.get("Title") if isinstance(ri.get("Title"), dict) else None
    src = sti if sti is not None else (tm or {})
    chs = src.get("Chapters") if sti is not None else src.get("ChapterList")
    aud = src.get("AudioTracks") if sti is not None else src.get("AudioList")
    subs = src.get("Subtitles") if sti is not None else src.get("SubtitleList")
    fp = {"duration": _hms_s(src.get("Duration")),
          "chapters": [_hms_s(c.get("Duration")) for c in (chs or []) if isinstance(c, dict)],
          "audio": [str(a.get("LanguageCode") or "und").lower()[:3] for a in (aud or []) if isinstance(a, dict)] if isinstance(aud, list) else None,
          "subs": len(subs) if isinstance(subs, list) else None}
    if fp["duration"] is None or any(c is None for c in fp["chapters"]):
        return {}
    return fp


def _fingerprint_match(fp: dict, ti: dict) -> bool:
    """Shodný obsah titulu (playlisty, které libbluray považuje za kopie, mají stejné úseky, kapitoly i stopy):
    délka a kapitoly ±1 s (zaokrouhlení na sekundy), stejné jazyky zvukových stop, stejný počet titulků."""
    if not fp or ti.get("duration") is None or abs(int(ti["duration"]) - fp["duration"]) > 1:
        return False
    if len(ti.get("chapters") or []) != len(fp["chapters"]) or \
            any(abs(a - b) > 1 for a, b in zip(ti.get("chapters") or [], fp["chapters"])):
        return False
    if fp.get("audio") is not None and list(ti.get("audio") or []) != fp["audio"]:
        return False
    if fp.get("subs") is not None and int(ti.get("subs") or 0) != fp["subs"]:
        return False
    return True


def verify_bd_playlist_title(hb_bin: str, source: str, job_node: dict, root_item: dict = None) -> tuple:
    """(stav, popis): "ok" = titul má playlist úlohy, "renumbered" = číslo titulu v úloze opraveno (job_node),
    "duplicate" = playlist úlohy HandBrake tohoto workeru vynechal jako kopii jiného playlistu (pořadí souborů ve
    složce disku – např. místní kopie zdroje) → použije se titul se stejným obsahem (číslo opraveno),
    "missing" = titul s playlistem úlohy ani se stejným obsahem na disku není (převod nesmí pokračovat),
    "skipped" = netýká se (ne Blu-ray, úloha bez playlistu, HandBrake titul nenačetl)."""
    if not hb_bin or not source or not isinstance(job_node, dict):
        return "skipped", ""
    s_low = source.lower()
    if not (s_low.endswith(".iso") or os.path.isdir(source)):
        return "skipped", ""
    want = expected_bd_playlist(job_node, root_item)
    if not want:
        return "skipped", ""
    title = job_title_number(job_node)
    one = scan_title_playlists(hb_bin, source, title)
    if one.get(title) == want:
        return "ok", f"{title} = {want}.MPLS"
    alli = scan_titles_info(hb_bin, source, 0, timeout=1800)
    if not alli:
        return "skipped", ""
    hit = sorted(t for t, x in alli.items() if x.get("playlist") == want)
    if hit:
        new = hit[0]
        set_job_title_number(job_node, new)
        return "renumbered", f"{title} → {new} ({want}.MPLS)"
    fp = job_title_fingerprint(root_item)
    twins = sorted(t for t, x in alli.items() if _fingerprint_match(fp, x))
    if len(twins) == 1:
        new = twins[0]
        set_job_title_number(job_node, new)
        return "duplicate", f"{title} → {new} ({want}.MPLS = {alli[new].get('playlist')}.MPLS)"
    return "missing", f"{want}.MPLS ({title})"


def set_job_title_number(job_node: dict, title: int):
    job_node["Title"] = int(title)
    if isinstance(job_node.get("Source"), dict) and job_node["Source"].get("Title") is not None:
        job_node["Source"]["Title"] = int(title)


def probe_source_size_and_bitrates(orig_source: str, job_node: dict, hb_bin: str, root_item: dict = None, ffprobe_bin: str = None, sevenzip_bin: str = None):
    if not isinstance(job_node, dict):
        job_node = {}
    tot_disk_sz = get_file_size(orig_source)
    v_br, a_br = probe_media_bitrates(orig_source, ffprobe_bin=ffprobe_bin)
    s_low = orig_source.lower()
    is_disc = s_low.endswith(".iso") or os.path.isdir(orig_source) or "bdmv" in s_low or "video_ts" in s_low

    if not is_disc and v_br > 0:
        return tot_disk_sz, v_br, a_br, ""

    root_item = root_item if isinstance(root_item, dict) else {}
    t_meta = root_item.get("Title") if isinstance(root_item.get("Title"), dict) else {}
    s_info = root_item.get("SourceTitleInfo") if isinstance(root_item.get("SourceTitleInfo"), dict) else {}
    src_d = job_node.get("Source") if isinstance(job_node.get("Source"), dict) else {}
    t_num = job_node.get("Title") if job_node.get("Title") is not None else src_d.get("Title", t_meta.get("Index", 1))

    dur_s = extract_job_duration_seconds(job_node, root_item)

    if a_br == 0:
        ja_list = t_meta.get("AudioList") or s_info.get("AudioTracks") or []
        ja_kbps = 0
        for at in ja_list:
            if isinstance(at, dict):
                br_r = int(at.get("BitRate") or at.get("Bitrate") or 0)
                dl = str(at.get("Description") or "").lower()
                if 1000 < br_r <= 8000000:
                    ja_kbps += int(round(br_r / 1000.0))
                elif "dts-hd" in dl or "truehd" in dl:
                    ja_kbps += 3200
                elif "pcm" in dl:
                    ja_kbps += 1536
                elif "ac3" in dl or "dts" in dl:
                    ja_kbps += 640
        if ja_kbps > 0:
            a_br = min(ja_kbps, 12000)

    mpls_n = ""
    pl_r = t_meta.get("Playlist") if t_meta.get("Playlist") is not None else s_info.get("Playlist")
    if isinstance(pl_r, int) and pl_r >= 0:
        mpls_n = f"{pl_r:05d}.MPLS"
    elif isinstance(pl_r, str) and ".mpls" in pl_r.lower():
        mpls_n = pl_r.strip().upper()

    if hb_bin and is_disc:
        try:
            if dur_s <= 0 or not mpls_n:
                s_res = run_tool(
                    [hb_bin, "-i", orig_source, "-t", str(t_num), "--previews", "2:0", "--scan"],
                    capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=90, creationflags=SubprocFlags(),
                    env=hb_subprocess_env()
                )
                out = (s_res.stdout or "") + "\n" + (s_res.stderr or "")

                if dur_s <= 0:
                    md = re.search(r"\+\s*duration:\s*(\d+):(\d+):(\d+)", out)
                    if md:
                        dur_s = int(md.group(1)) * 3600 + int(md.group(2)) * 60 + float(md.group(3))

                if a_br == 0:
                    sa_kbps = 0
                    in_ab = False
                    for ln in out.splitlines():
                        if "+ audio tracks:" in ln:
                            in_ab = True
                            continue
                        if in_ab:
                            if ln.strip().startswith("+ subtitle") or (ln.strip().startswith("+ ") and not re.match(r"^\+\s*\d+,", ln.strip())):
                                break
                            mab = re.search(r"(\d+)\s*bps", ln)
                            if mab:
                                bv = int(mab.group(1))
                                if 1000 < bv <= 8000000:
                                    sa_kbps += int(round(bv / 1000.0))
                            elif "dts-hd" in ln.lower() or "truehd" in ln.lower():
                                sa_kbps += 3200
                            elif "lpcm" in ln.lower() or "pcm" in ln.lower():
                                sa_kbps += 1536
                            elif "ac3" in ln.lower() or "dts" in ln.lower():
                                sa_kbps += 640
                    if sa_kbps > 0:
                        a_br = min(sa_kbps, 12000)

                if not mpls_n:
                    mm = re.search(r"\+\s*playlist:\s*(\d+\.MPLS)", out, re.IGNORECASE)
                    if mm:
                        mpls_n = mm.group(1).upper()

            if not mpls_n and os.path.isdir(orig_source):
                det_m, _, _, det_b = find_matching_mpls_in_bdmv(orig_source, target_duration_sec=dur_s)
                if det_m:
                    mpls_n = det_m
                    if det_b >= 50 * 1024 * 1024:
                        tot_disk_sz = det_b

            min_pl = 5 * 1024 * 1024 if mpls_n else (500 * 1024 * 1024 if dur_s >= 1200 else 10 * 1024 * 1024)
            exact_pl_b = 0
            mpls_dur = 0.0
            if mpls_n and os.path.isdir(orig_source):
                for rd, _, fns in os.walk(orig_source):
                    for f in fns:
                        if f.upper() == mpls_n:
                            try:
                                with open(os.path.join(rd, f), "rb") as mf:
                                    mb = mf.read()
                                clips, mpls_dur = parse_mpls_header_info(mb)
                                if clips:
                                    sd = os.path.join(os.path.dirname(rd), "STREAM")
                                    if os.path.isdir(sd):
                                        pl_b = 0
                                        fc_fp = None
                                        for cid in clips:
                                            for ec in (".m2ts", ".M2TS"):
                                                cfp = os.path.join(sd, cid + ec)
                                                if os.path.isfile(cfp):
                                                    pl_b += os.path.getsize(cfp)
                                                    if not fc_fp:
                                                        fc_fp = cfp
                                                    break
                                        if pl_b >= min_pl:
                                            exact_pl_b = pl_b
                                            tot_disk_sz = pl_b
                                            if fc_fp and v_br == 0 and len(clips) == 1:
                                                v_br, _ = probe_media_bitrates(fc_fp, ffprobe_bin=ffprobe_bin)
                            except Exception:
                                pass
            elif s_low.endswith(".iso"):
                iso_b, _, mb_iso = parse_bluray_iso_mpls_details(orig_source, mpls_n, min_valid_bytes=min_pl, sevenzip_bin=sevenzip_bin)
                if mb_iso:
                    _, mpls_dur = parse_mpls_header_info(mb_iso)
                if iso_b >= min_pl:
                    if not mpls_n and tot_disk_sz > 20 * (1024**3) and iso_b < tot_disk_sz * 0.35:
                        exact_pl_b = tot_disk_sz
                    else:
                        exact_pl_b = iso_b
                        tot_disk_sz = iso_b

            if dur_s > 60.0 and (mpls_dur <= 60.0 or abs(mpls_dur - dur_s) > dur_s * 0.20):
                eff_dur = dur_s
            else:
                eff_dur = mpls_dur if mpls_dur > 60.0 else dur_s

            ref_sz_b = exact_pl_b if exact_pl_b >= min_pl else tot_disk_sz
            if eff_dur > 60.0 and ref_sz_b >= min_pl:
                v_br = reconcile_disc_video_bitrate(ref_sz_b, eff_dur, v_br, a_br)
            elif exact_pl_b < min_pl and s_low.endswith(".iso") and tot_disk_sz < min_pl:
                tot_disk_sz = 0
                v_br = 0
        except Exception:
            pass

    if v_br == 2500:
        v_br = 0
    return tot_disk_sz, v_br, a_br, mpls_n


def write_mkv_statistics_tags(mkv_path: str, mkvpropedit_bin: str = None) -> bool:
    sync_mkv_audio_titles(mkv_path, mkvpropedit_bin=mkvpropedit_bin)
    mp_b = mkvpropedit_bin or shutil.which("mkvpropedit")
    if not mp_b or not os.path.isfile(mkv_path) or not output_is_mkv(mkv_path):
        return False
    try:
        res = run_mkvpropedit([mp_b, mkv_path, "--add-track-statistics-tags"], mkv_path)
        return res.returncode == 0
    except Exception:
        return False


# ==============================================================================
# TECHNICKÉ ÚDAJE O PŘEVODU V GLOBÁLNÍCH TAZÍCH MKV (2.16.0-dev.3)
# ==============================================================================
# Jedna funkce pro Windows i Linux, převod na procesoru i na grafice: preset (od Manageru), parametry ze skutečně
# spuštěného příkazu HandBrakeCLI (jen povolené volby), rozlišení a poměr bodu z hotového souboru, verze HandBrake
# a datum. Nikdy cesty, názvy souborů a stop, jméno workeru ani počítače. Tag ENCODING_TOOL by FFmpeg při remuxu
# zahodil, ENCODING_SOFTWARE zůstane (ověřeno i pro mkvmerge).
ENC_TAG_NAMES = ("ENCODING_PRESET", "ENCODING_PRESET_VER", "ENCODING_PARAMS", "ENCODING_SOFTWARE", "ENCODING_DATE")
_ENC_OPTS = {"-e": "encoder", "--encoder": "encoder", "-q": "rf", "--quality": "rf", "-b": "vb", "--vb": "vb",
             "--encoder-preset": "preset", "--encoder-tune": "tune", "--encoder-profile": "profile",
             "--encoder-level": "level", "-x": "encopts", "--encopts": "encopts", "--crop": "crop",
             "-r": "rate", "--rate": "rate"}
_ENC_FLAGS = {"--cfr": "cfr", "--pfr": "pfr", "--vfr": "vfr", "-2": "multipass", "--multi-pass": "multipass",
              "-T": "turbo", "--turbo": "turbo"}
# volby kodérů (x264, x265, SVT-AV1, NVENC…), jejichž hodnota je soubor – do tagu nikdy
_ENC_FILE_KEYS = {"csv", "stats", "qpfile", "zonefile", "zones-file", "analysis-save", "analysis-load", "analysis-reuse-file",
                  "dolby-vision-rpu", "dhdr10-info", "log-file", "lambda-file", "scaling-list", "fgs-table", "input",
                  "output", "recon", "dump-yuv", "pass-stats", "film-grain-table", "roi-map-file", "fast-decode-file",
                  "hdr10-plus-json", "master-display-file", "cudnn", "aq-file", "vbv-file"}
_ENC_FILE_EXT = re.compile(r"\.(log|csv|txt|json|bin|rpu|dat|cfg|y4m|yuv|mbtree|stats|tbl)$", re.I)
_ENC_TAG_TEXT_MAX = 1000
_hb_cli_ver_cache = {}
# Filtry HandBrakeCLI do ENCODING_PARAMS (2.16.0-dev.14, V7): volba → (název v tagu, výchozí předvolba bez „=“)
_ENC_FILTERS = (("--bwdif", "deint", "bwdif:default"), ("--decomb", "deint", "decomb:default"),
                ("--deinterlace", "deint", "yadif:default"), ("--comb-detect", "comb", "default"),
                ("--detelecine", "detelecine", "default"), ("--nlmeans", "denoise", "nlmeans:medium"),
                ("--hqdn3d", "denoise", "hqdn3d:medium"), ("--bm3d", "denoise", "bm3d:default"),
                ("--deblock", "deblock", "default"), ("--deband", "deband", "default"),
                ("--unsharp", "sharpen", "unsharp:medium"), ("--lapsharp", "sharpen", "lapsharp:medium"),
                ("--chroma-smooth", "chroma_smooth", "medium"), ("--grayscale", "grayscale", "on"),
                ("--colorspace", "colorspace", "default"))
_ENC_FILTER_TUNES = {"--nlmeans-tune": "denoise", "--deblock-tune": "deblock", "--unsharp-tune": "sharpen",
                     "--lapsharp-tune": "sharpen", "--chroma-smooth-tune": "chroma_smooth"}


def hb_cli_version(hb_bin: str) -> str:
    """Verze HandBrakeCLI („1.11.2“) – z mezipaměti podle cesty, velikosti a času souboru."""
    if not hb_bin or not os.path.isfile(hb_bin):
        return ""
    try:
        st = os.stat(hb_bin)
        ck = (os.path.abspath(hb_bin), st.st_size, int(st.st_mtime))
    except OSError:
        return ""
    if ck in _hb_cli_ver_cache:
        return _hb_cli_ver_cache[ck]
    ver = ""
    try:
        res = run_tool([hb_bin, "--version"], capture_output=True, text=True, encoding="utf-8", errors="replace",
                       timeout=30, creationflags=SubprocFlags())
        m = re.search(r"HandBrake\s+(\d+\.[\d.]+)", (res.stdout or "") + "\n" + (res.stderr or ""))
        ver = m.group(1).rstrip(".") if m else ""
    except Exception:
        ver = ""
    if ver:
        _hb_cli_ver_cache[ck] = ver
    return ver


def _enc_safe(v) -> str:
    return re.sub(r"[\x00-\x1f\x7f]", " ", str(v if v is not None else "")).strip()


def _enc_safe_encopts(v: str) -> str:
    """Parametry kodéru bez voleb se souborem (cesta nesmí do tagu)."""
    out = []
    for tok in str(v or "").split(":"):
        tok = tok.strip()
        if not tok:
            continue
        k, _, val = tok.partition("=")
        if k.strip().lower() in _ENC_FILE_KEYS or "/" in tok or "\\" in tok or _ENC_FILE_EXT.search(val.strip()):
            continue
        out.append(tok)
    return ":".join(out)


def encoding_params_text(hb_cmd, width: int = 0, height: int = 0, par: str = "", addons: dict = None) -> str:
    """Stručný souhrn parametrů převodu z příkazu HandBrakeCLI: kodér, RF / datový tok, preset, tune, profil, level,
    parametry kodéru, rozlišení a poměr bodu výsledku, ořez, snímková frekvence; od 2.16.0-dev.14 (V7) i zapnuté filtry
    a doplňky HB Clusteru úlohy (hbc=…). Jen povolené volby (seznam výše)."""
    vals, flags = {}, set()
    args = [str(a) for a in (hb_cmd or [])]
    i = 1
    while i < len(args):
        a = args[i]
        key, val = a, None
        if a.startswith("--") and "=" in a:
            key, val = a.split("=", 1)
        if key in _ENC_FLAGS:
            flags.add(_ENC_FLAGS[key])
        elif key in _ENC_OPTS:
            if val is None and i + 1 < len(args):
                val = args[i + 1]
                i += 1
            if val is not None:
                vals[_ENC_OPTS[key]] = _enc_safe(val)
        i += 1
    parts = []
    if vals.get("encoder"):
        parts.append("encoder=" + vals["encoder"])
    if vals.get("rf"):
        parts.append("rf=" + vals["rf"])
    elif vals.get("vb"):
        parts.append("vb=" + vals["vb"] + "k" + (" multipass" if "multipass" in flags else "") + (" turbo" if "turbo" in flags else ""))
    for k in ("preset", "tune", "profile", "level"):
        if vals.get(k):
            parts.append(f"{k}={vals[k]}")
    eo = _enc_safe_encopts(vals.get("encopts", ""))
    if eo:
        parts.append("encopts=" + eo)
    if width and height:
        parts.append(f"res={int(width)}x{int(height)}")
    if par:
        parts.append("par=" + par)
    if vals.get("crop") and re.match(r"^\d+:\d+:\d+:\d+$", vals["crop"]):
        parts.append("crop=" + vals["crop"].replace(":", "/"))
    mode = next((m for m in ("vfr", "pfr", "cfr") if m in flags), "")
    rate = vals.get("rate", "") if re.match(r"^[\d.]+$", vals.get("rate", "")) else ""
    if rate or mode:
        parts.append("fps=" + " ".join(x for x in (rate, mode) if x))
    parts += _enc_filter_parts(args)
    if isinstance(addons, dict) and addons:
        ad_p = []
        if "lpcm" in addons:
            ad_p.append("lpcm1:1=" + ("on" if addons.get("lpcm") else "off"))
        if addons.get("dts") in ("merge", "keep_both"):
            ad_p.append("dts=" + ("merge" if addons["dts"] == "merge" else "separate"))
        if "forced" in addons:
            ad_p.append("forced_subs=" + ("on" if addons.get("forced") else "off"))
        if "clean" in addons:
            ad_p.append("clean_subs=" + ("on" if addons.get("clean") else "off"))
        if ad_p:
            parts.append("hbc=" + " ".join(ad_p))
    return "; ".join(parts)[:_ENC_TAG_TEXT_MAX]


def _enc_filter_parts(args) -> list:
    """Zapnuté filtry z příkazu HandBrakeCLI: „deint=bwdif:default“, „comb=default“, „denoise=nlmeans:medium/film“…
    (volba bez hodnoty = výchozí předvolba HandBrake). Vlastní řetězce filtrů jen bez cest."""
    found, tunes = {}, {}
    for a in [str(x) for x in (args or [])]:
        key, _, val = a.partition("=")
        if key in _ENC_FILTER_TUNES and val:
            tunes[_ENC_FILTER_TUNES[key]] = _enc_safe(val)
            continue
        for opt, name, dflt in _ENC_FILTERS:
            if key == opt:
                kind = opt[2:] if name in ("deint", "denoise", "sharpen") else ""
                v = _enc_safe(val) if val else ""
                if "/" in v or "\\" in v:
                    v = "custom"
                if name == "deint":
                    kind = {"--deinterlace": "yadif"}.get(opt, kind)
                found[name] = (kind + ":" + v) if (kind and v) else (v or dflt)
    out = []
    for name in ("deint", "comb", "detelecine", "denoise", "deblock", "deband", "sharpen", "chroma_smooth", "grayscale",
                 "colorspace"):
        if name in found:
            out.append(f"{name}={found[name]}" + (f"/{tunes[name]}" if name in tunes else ""))
    return out


def _ffprobe_json(ffprobe_bin: str, args: list, timeout: int = 30) -> dict:
    try:
        res = subprocess.run([ffprobe_bin, "-v", "error"] + args + ["-of", "json"], capture_output=True, text=True,
                             encoding="utf-8", errors="replace", timeout=timeout, creationflags=SubprocFlags())
        return json.loads(res.stdout or "{}") if res.returncode == 0 else {}
    except Exception:
        return {}


def _xml_text(s: str) -> str:
    return (str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;"))


def write_encoding_tags(mkv_path: str, info: dict, hb_cmd, hb_version: str = "", ffprobe_bin: str = None,
                        mkvpropedit_bin: str = None, hb_bin: str = None, now_utc=None) -> tuple:
    """Zapíše do globálních tagů hotového MKV technické údaje o převodu. Stávající globální tagy (např. ENCODER,
    metadata převzatá ze zdroje) zůstanou: mkvpropedit umí globální tagy jen nahradit celé, proto se nejdřív
    přečtou přes ffprobe a zapíšou zpátky spolu s novými. Vrací (ok, popis) – chyba převod nezastaví."""
    if not isinstance(info, dict):
        return False, "off"
    if not mkv_path or not os.path.isfile(mkv_path) or not output_is_mkv(mkv_path):
        return False, "not mkv"
    mp_b = mkvpropedit_bin or shutil.which("mkvpropedit")
    fp_b = ffprobe_bin or shutil.which("ffprobe")
    if not mp_b or not fp_b:
        return False, "mkvpropedit / ffprobe missing"
    fmt = (_ffprobe_json(fp_b, ["-show_entries", "format_tags", mkv_path]).get("format") or {}).get("tags") or {}
    keep = [(k, _enc_safe(v)) for k, v in fmt.items()
            if re.match(r"^[A-Z][A-Z0-9_]*$", str(k)) and k not in ENC_TAG_NAMES and _enc_safe(v)]
    vs = (_ffprobe_json(fp_b, ["-select_streams", "v:0", "-show_entries", "stream=width,height,sample_aspect_ratio",
                               mkv_path]).get("streams") or [{}])[0]
    sar = str(vs.get("sample_aspect_ratio") or "")
    par = sar if re.match(r"^[1-9]\d*:[1-9]\d*$", sar) else "1:1"
    ver = hb_version if re.match(r"^\d+\.[\d.]+$", str(hb_version or "")) else hb_cli_version(hb_bin or "")
    when = (now_utc or datetime.datetime.now(datetime.timezone.utc)).strftime("%Y-%m-%dT%H:%M:%SZ")
    new = []
    preset = _enc_safe(info.get("preset"))[:200]
    if preset:
        new.append(("ENCODING_PRESET", preset))
    try:
        pv = int(info.get("preset_ver") or 0)
    except (TypeError, ValueError):
        pv = 0
    if pv > 0:
        new.append(("ENCODING_PRESET_VER", str(pv)))
    params = encoding_params_text(hb_cmd, int(vs.get("width") or 0), int(vs.get("height") or 0), par,
                                  info.get("addons") if isinstance(info.get("addons"), dict) else None)
    if params:
        new.append(("ENCODING_PARAMS", params))
    new.append(("ENCODING_SOFTWARE", "HandBrake " + ver if ver else "HandBrake"))
    new.append(("ENCODING_DATE", when))
    xml = ['<?xml version="1.0" encoding="UTF-8"?>', '<!DOCTYPE Tags SYSTEM "matroskatags.dtd">', "<Tags>", "  <Tag>",
           "    <Targets/>"]
    for k, v in keep + new:
        xml.append(f"    <Simple><Name>{_xml_text(k)}</Name><String>{_xml_text(v)}</String></Simple>")
    xml += ["  </Tag>", "</Tags>", ""]
    fd, xml_p = tempfile.mkstemp(prefix="hbc-tags-", suffix=".xml")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write("\n".join(xml))
        res = run_mkvpropedit([mp_b, mkv_path, "--tags", "global:" + xml_p], mkv_path)
        if res.returncode not in (0, 1):                 # 1 = jen varování mkvpropedit
            return False, ((res.stdout or "") + (res.stderr or "")).strip()[-300:] or f"rc={res.returncode}"
    except Exception as e:
        return False, str(e)[:300]
    finally:
        try:
            os.remove(xml_p)
        except OSError:
            pass
    back = (_ffprobe_json(fp_b, ["-show_entries", "format_tags", mkv_path]).get("format") or {}).get("tags") or {}
    if back.get("ENCODING_DATE") != when:
        return False, "tags not readable after write"
    return True, ", ".join(k for k, _ in new)


def _build_source_audio_ord_map(t_alist: list) -> dict:
    """Namapuje 1-based TrackNumber ze zdroje (SourceTitleInfo/Title.AudioList) na pořadí v rámci (lang_grp, family)."""
    ord_by_tn = {}
    counts = {}
    for pos, item in enumerate(t_alist or [], start=1):
        if not isinstance(item, dict):
            continue
        tn = int(item.get("TrackNumber") or pos)
        desc = str(item.get("Description") or item.get("Name") or "")
        lg = _norm_lang_group(str(item.get("LanguageCode") or item.get("Language") or ""), desc)
        fam = _norm_codec_family(item.get("Codec") or item.get("Format") or "", desc)
        k = (lg, fam)
        ord_by_tn[tn] = counts.get(k, 0)
        counts[k] = ord_by_tn[tn] + 1
    return ord_by_tn


def _build_source_sub_ord_map(t_slist: list) -> dict:
    """Namapuje 1-based TrackNumber ze zdroje (SourceTitleInfo/Title.SubtitleList) na pořadí v rámci jazyka."""
    ord_by_tn = {}
    counts = {}
    for pos, item in enumerate(t_slist or [], start=1):
        if not isinstance(item, dict):
            continue
        tn = int(item.get("TrackNumber") or pos)
        desc = str(item.get("Name") or item.get("Language") or "")
        lg = _norm_lang_group(str(item.get("LanguageCode") or item.get("Language") or ""), desc)
        ord_by_tn[tn] = counts.get(lg, 0)
        counts[lg] = ord_by_tn[tn] + 1
    return ord_by_tn


# ------------------------------------------------------------------------------ LPCM 1:1 (2.16.0-dev.14, V1 + V9)
# Stopa LPCM / PCM v úloze: „copy“ (Auto Passthru – řídí se doplňkem LPCM 1:1 úlohy: ruční volba → preset → Nastavení),
# „copy:pcm“ (LPCM 1:1 zvolené u stopy – vždy). HandBrake LPCM z Blu-ray zkopírovat neumí (kodek FFmpeg 0x20000; copy:pcm
# stopu zahodí), proto: 1) ze souboru (Pre-Mux MKV, MKV) vloží FFmpeg originál beze změny (detect_lpcm_audio_tracks_in_source,
# původní bitová hloubka); 2) jinak (obraz disku bez Pre-Muxu, úloha od půlky filmu) HandBrake kodérem PCM 24 bit
# (lpcm_tracks_to_hb_pcm24) – ověřeno bit po bitu u 16bit i 24bit LPCM 2.0 až 7.1, 48 i 96 kHz (16 bit se doplní na 24).
# Vypnuté LPCM 1:1: stopa „copy“, ze které tentýž zdroj už převádí jiná stopa úlohy (záložní AC3), se vynechá
# (apply_lpcm_addon) – jinak by HandBrake udělal druhou stejnou stopu záložním kodérem.
_PCM_AC_BITS = 0x1000 | 0x10000000          # HB_ACODEC_LPCM | HB_ACODEC_PCM (MKV)


def _a_enc_short(t: dict) -> str:
    eo = (t or {}).get("Encoder")
    return str(eo.get("ShortName") if isinstance(eo, dict) else (eo or "")).strip().lower()


def is_pcm_scanned_track(sc: dict) -> bool:
    """Stopa zdroje je LPCM / PCM (DVD LPCM, PCM v MKV, Blu-ray LPCM – HandBrake 1.11 ji hlásí jako kodek FFmpeg „BD LPCM“)."""
    sc = sc if isinstance(sc, dict) else {}
    c = sc.get("Codec")
    try:
        if int(c) & _PCM_AC_BITS:
            return True
    except (TypeError, ValueError):
        pass
    desc = str(sc.get("Description") or sc.get("Format") or "")
    return bool(re.search(r"(?<![a-z])l?pcm(?![a-z])", desc, re.IGNORECASE))


def _pcm_mixdown(sc: dict) -> str:
    lay = str((sc or {}).get("ChannelLayout") or "").lower()
    ch = {"mono": 1, "stereo": 2, "2.1": 3, "3.0": 3, "quad": 4, "4.0": 4, "5.0": 5, "5.1": 6, "6.1": 7, "7.1": 8}.get(lay, 0)
    if not ch:
        m = re.search(r"(\d+(?:\.\d)?)\s*ch", str((sc or {}).get("Description") or ""), re.IGNORECASE)
        try:
            a, _, b = (m.group(1) if m else "2.0").partition(".")
            ch = int(a) + int(b or 0)
        except ValueError:
            ch = 2
    if ch <= 1:
        return "mono"
    if ch == 2:
        return "stereo"
    if ch >= 8:
        return "7point1"
    return "6point1" if ch == 7 else "5point1"


def job_output_is_mkv(job_node: dict) -> bool:
    """Kontejner výstupu podle úlohy (Destination.Mux / OutputFormat) – stejné pravidlo jako build_hb_cmd_from_windows_json."""
    jn = job_node if isinstance(job_node, dict) else {}
    dst_d = jn.get("Destination") if isinstance(jn.get("Destination"), dict) else {}
    mux_v = dst_d.get("Mux") if dst_d.get("Mux") is not None else jn.get("OutputFormat")
    mux_low = str(mux_v or "").strip().lower()
    return not (mux_v in (0, 1, 3) or mux_low in ("mp4", "av_mp4", "m4v", "mov", "av_mov") or "webm" in mux_low)


def apply_lpcm_addon(job_node: dict, lpcm_on: bool, out_mkv: bool = True) -> int:
    """Vypnuté LPCM 1:1 (nebo výstup MP4): stopu LPCM s Auto Passthru, ze které tentýž zdroj převádí jiná stopa úlohy
    (záložní AC3 z pravidel stop), vynechá. Vrátí počet vynechaných stop. Mění job_node (kopii úlohy) na místě."""
    tracks = (job_node or {}).get("AudioTracks")
    if not isinstance(tracks, list) or (lpcm_on and out_mkv):
        return 0
    drop = []
    for i, t in enumerate(tracks):
        if not isinstance(t, dict) or _a_enc_short(t) != "copy":
            continue
        sc = t.get("ScannedTrack") or {}
        if not is_pcm_scanned_track(sc):
            continue
        tn = sc.get("TrackNumber")
        for j, u in enumerate(tracks):
            if j == i or not isinstance(u, dict) or (u.get("ScannedTrack") or {}).get("TrackNumber") != tn:
                continue
            es = _a_enc_short(u)
            if "copy" not in es and "pass" not in es:
                drop.append(i)
                break
    for i in reversed(drop):
        tracks.pop(i)
    return len(drop)


def lpcm_tracks_to_hb_pcm24(job_node: dict, handled_idx, lpcm_on: bool, out_mkv: bool = True) -> int:
    """Stopy LPCM, které mají zůstat 1:1, ale FFmpeg je ze zdroje vložit nemůže (obraz disku bez Pre-Muxu, úloha od
    půlky filmu), převede HandBrake kodérem PCM 24 bit – vzorky zůstanou stejné (bez mixu, zesílení a DRC).
    Vrátí počet takových stop. Mění job_node na místě."""
    tracks = (job_node or {}).get("AudioTracks")
    if not isinstance(tracks, list):
        return 0
    done = set(int(x) for x in (handled_idx or []))
    n = 0
    for i, t in enumerate(tracks):
        if i in done or not isinstance(t, dict):
            continue
        es = _a_enc_short(t)
        sc = t.get("ScannedTrack") or {}
        if not is_pcm_scanned_track(sc):
            continue
        if not out_mkv or not (es == "copy:pcm" or (es == "copy" and lpcm_on)):
            continue                     # MP4 / MOV / WebM PCM neunese – stopu řeší záložní kodér HandBrake jako dřív
        t["Encoder"] = {"ShortName": "pcm24"}
        t["MixDown"] = _pcm_mixdown(sc)
        t["Bitrate"] = 0
        t["SampleRate"] = 0
        t["EncoderRateType"] = 0
        t["Quality"] = -1
        t["Gain"] = 0
        t["DRC"] = 0
        n += 1
    return n


def detect_lpcm_audio_tracks_in_source(
    source_path: str, job_node: dict, ffprobe_bin: str = None, root_item: dict = None,
    lpcm_passthru: bool = True, dts_hd_mode: str = "keep_both", is_partial_range: bool = None
):
    fp_b = ffprobe_bin or shutil.which("ffprobe") or shutil.which("ffprobe.exe")
    if not fp_b or not os.path.isfile(source_path) or source_path.lower().endswith(".iso"):
        return []
    if not isinstance(job_node, dict):
        return []
    r_it = root_item if isinstance(root_item, dict) else {}
    # Pokud úloha začíná až uprostřed filmu (kapitola > 1 / čas > 0), nelze bez posunu přimuxovat zvuk od 00:00:00
    nonzero_start = bool(is_partial_range) if is_partial_range is not None else is_job_nonzero_start(job_node, r_it)
    if nonzero_start:
        return []
    try:
        cmd = [
            fp_b, "-v", "error", "-select_streams", "a",
            "-show_entries", "stream=index,codec_name,profile,channels,bits_per_raw_sample,bits_per_sample:stream_tags=language,title",
            "-of", "json", source_path
        ]
        a_sts = ffprobe_streams_json(cmd, 10)[1].get("streams") or []
        if not a_sts:
            return []

        t_meta = r_it.get("Title") if isinstance(r_it.get("Title"), dict) else {}
        s_info = r_it.get("SourceTitleInfo") if isinstance(r_it.get("SourceTitleInfo"), dict) else {}
        t_alist = t_meta.get("AudioList") or s_info.get("AudioTracks") or []
        src_audio_ord_map = _build_source_audio_ord_map(t_alist)

        is_premux_src = os.path.basename(str(source_path or "")).lower().startswith("premux_source")
        premux_audio, _ = probe_premux_streams_info(source_path, ffprobe_bin=fp_b) if is_premux_src else ([], [])
        used_lpcm_modes = set()

        lpcm_out = []
        a_tr = job_node.get("AudioTracks")
        is_libhb_a = not isinstance(a_tr, list)
        if is_libhb_a:
            a_tr = (job_node.get("Audio") or {}).get("AudioList") if isinstance(job_node.get("Audio"), dict) else []

        merge_dts = str(dts_hd_mode or "keep_both").strip().lower() == "merge"
        redundant_dts_idxs = find_redundant_dts_core_indices(job_node, r_it) if merge_dts else set()

        out_slot = 0
        for idx, t in enumerate(a_tr or []):
            if not isinstance(t, dict) or idx in redundant_dts_idxs:
                continue
            cur_out_slot = out_slot
            out_slot += 1

            eo = t.get("Encoder")
            es = str(eo.get("ShortName") if isinstance(eo, dict) else (eo or "copy")).lower().strip()
            if "copy" not in es and "pass" not in es:
                continue

            sc = t.get("ScannedTrack") or t.get("SourceTrack") or {}
            tr = t.get("Track")
            if tr is not None and is_libhb_a and "ScannedTrack" not in t and "SourceTrack" not in t:
                if 0 <= int(tr) < len(t_alist) and isinstance(t_alist[int(tr)], dict):
                    sc = t_alist[int(tr)]

            sc_desc_raw = str(sc.get("Description") or sc.get("Name") or t.get("Name") or "")
            sc_desc = str(sc.get("Description") or sc.get("Codec") or sc.get("Format") or "").lower()
            exp_src_fam = _norm_codec_family(sc.get("Codec") or sc.get("Format") or "", sc_desc_raw)
            exp_out_fam = _passthru_target_family(es, exp_src_fam)

            if is_premux_src and premux_audio and exp_out_fam == "dts":
                s_tr_orig = int(tr) + 1 if (tr is not None and is_libhb_a and "ScannedTrack" not in t and "SourceTrack" not in t) else int(tr or sc.get("TrackNumber") or (idx + 1))
                sc_lang = str(sc.get("LanguageCode") or sc.get("Language") or "")
                exp_lang = _norm_lang_group(sc_lang, sc_desc_raw)
                m_kb = re.search(r"(\d+)\s*kbps", sc_desc_raw, re.IGNORECASE)
                exp_kbps = int(m_kb.group(1)) if m_kb else 0
                exp_ch = 6 if "5.1" in sc_desc_raw else (8 if "7.1" in sc_desc_raw else (2 if ("2.0" in sc_desc_raw or "stereo" in sc_desc_raw.lower()) else (5 if "5.0" in sc_desc_raw else 0)))
                exp_ord = src_audio_ord_map.get(s_tr_orig, -1)
                matched_dts, _ = match_premux_audio_stream(
                    exp_lang, exp_src_fam, exp_out_fam, True, exp_ch, exp_kbps, s_tr_orig, premux_audio, used_lpcm_modes, exp_spec_ord=exp_ord
                )
                # V Pre-Mux MKV je DTS-HD MA v jedné stopě -> pokud úloha žádá copy:dts (s DTS-HD MA i bez něj),
                # vyextrahujeme čisté DTS jádro přes FFmpeg -bsf:a dca_core do přesného slotu
                if matched_dts and matched_dts["family"] == "dtshd":
                    used_lpcm_modes.add((matched_dts["hb_track"], "dts"))
                    z_idx = matched_dts["zero_idx"]
                    st_i = a_sts[z_idx] if 0 <= z_idx < len(a_sts) else {}
                    tgs = st_i.get("tags") or {}
                    # název přesně podle fronty HandBrake jako u ostatních stop (2.15.0-dev.20), ne název ze zdroje
                    src_title = job_audio_track_name(t)
                    src_lang = ""
                    for tk_n, tv_n in tgs.items():
                        if str(tk_n).lower() == "language" and tv_n is not None:
                            src_lang = str(tv_n).strip()
                    if not src_lang or src_lang.lower() == "und":
                        src_lang = exp_lang if exp_lang != "und" else ""
                    lpcm_out.append({
                        "hb_audio_idx": idx,
                        "out_audio_idx": cur_out_slot,
                        "src_audio_zero_idx": z_idx,
                        "name": src_title,
                        "lang": src_lang,
                        "target_codec": "copy",
                        "bsf": "dca_core"
                    })
                    continue

            if not lpcm_passthru and not (es == "copy:pcm" and job_output_is_mkv(job_node)):
                continue                 # ruční LPCM 1:1 u stopy platí vždy (2.16.0-dev.14) – jen do MKV

            if sc_desc and ("pcm" not in sc_desc and "lpcm" not in sc_desc):
                continue

            z_idx = int(tr) if (tr is not None and is_libhb_a and "ScannedTrack" not in t and "SourceTrack" not in t) else (int(tr or sc.get("TrackNumber") or (idx + 1)) - 1)
            if is_premux_src and premux_audio and isinstance(sc, dict):
                sc_lang = str(sc.get("LanguageCode") or sc.get("Language") or "")
                exp_lang = _norm_lang_group(sc_lang, sc_desc)
                exp_ch = 6 if "5.1" in sc_desc else (8 if "7.1" in sc_desc else (2 if ("2.0" in sc_desc or "stereo" in sc_desc) else 0))
                exp_ord = src_audio_ord_map.get(z_idx + 1, -1)
                matched_a, _ = match_premux_audio_stream(
                    exp_lang, "pcm", "pcm", True, exp_ch, 0, z_idx + 1, premux_audio, used_lpcm_modes, exp_spec_ord=exp_ord
                )
                if matched_a:
                    used_lpcm_modes.add((matched_a["hb_track"], "pcm"))
                    z_idx = matched_a["zero_idx"]

            if 0 <= z_idx < len(a_sts):
                st_i = a_sts[z_idx]
                cn = str(st_i.get("codec_name") or "").lower()
                if cn.startswith("pcm_"):
                    bits = int(st_i.get("bits_per_raw_sample") or st_i.get("bits_per_sample") or 16)
                    t_c = "pcm_s24le" if bits >= 24 else "pcm_s16le"
                    tgs = st_i.get("tags") or {}
                    # název přesně podle fronty HandBrake jako u ostatních stop (2.15.0-dev.20), ne název ze zdroje
                    src_title = job_audio_track_name(t)
                    src_lang = ""
                    for tk_n, tv_n in tgs.items():
                        if str(tk_n).lower() == "language" and tv_n is not None:
                            src_lang = str(tv_n).strip()
                    if not src_lang or src_lang.lower() == "und":
                        raw_l = str(sc.get("LanguageCode") or sc.get("Language") or "")
                        norm_l = _norm_lang_group(raw_l, sc_desc)
                        if norm_l != "und":
                            src_lang = norm_l
                    lpcm_out.append({
                        "hb_audio_idx": idx,
                        "out_audio_idx": cur_out_slot,
                        "src_audio_zero_idx": z_idx,
                        "name": src_title,
                        "lang": src_lang,
                        "target_codec": t_c
                    })
        return lpcm_out
    except Exception:
        return []


def ffmpeg_audio_track_counts(lpcm_tracks) -> tuple:
    """Zvukové stopy, které se po převodu vloží ze zdroje 1:1: (LPCM/PCM, jádro DTS).
    Jádro DTS (bsf dca_core) je běžná stopa jako z HandBrake – do logu i do štítku „LPCM 1:1“ se počítá zvlášť (2.15.0-dev.22)."""
    tr = [x for x in (lpcm_tracks or []) if isinstance(x, dict) and not x.get("hole")]      # kvůli mezeře: SourceAudio píše svoje
    n_dts = sum(1 for x in tr if str(x.get("bsf") or "") == "dca_core")
    return len(tr) - n_dts, n_dts


def build_postproc_ffmpeg_cmd(ff_p: str, w_dest: str, t_mkv: str, m_list: list, to_rem: set, convert_ass) -> list:
    """Vyčištění a převod titulků (FFmpeg). Zvuk ze zdroje vkládá potom mkvmerge (SourceAudio.insert): FFmpeg ze dvou vstupů
    řadí stopy podle nejřidších titulků a vložený zvuk uložil až na konec souboru (do 2.19.0-dev.4)."""
    f_cmd = [ff_p, "-y", "-i", w_dest, "-map_chapters", "0", "-map", "0:v", "-c:v", "copy", "-map", "0:a?", "-c:a", "copy"]

    # convert_ass: False = beze změny, True = ASS/SSA převést na SRT a původní nahradit,
    # "keep_both" = původní ASS/SSA ponechat a hned za něj přidat SRT kopii (viz resolve_ass_srt_mode)
    keep_both = (convert_ass == "keep_both")
    os_i = 0
    for m in (m_list or []):
        idx = m["s_idx"]
        if idx in to_rem:
            continue
        is_ass = m["codec"] in ("ass", "ssa")
        sub_flags = [f for f, on in (("default", m.get("disp_default")), ("forced", m.get("disp_forced"))) if on] + list(m.get("disp_more") or [])
        sub_disp = "+".join(sub_flags) if sub_flags else "0"
        if convert_ass and is_ass and keep_both:
            # SRT kopie PŘED původní ASS: stejný jazyk, název s „(SRT)“, příznaky výchozí / vynucené
            # přesně podle originálu (byl-li ASS výchozí, je výchozí i SRT; jinak ne). ASS zůstává beze změny za ní.
            o_title = str(m.get("title") or "").strip()
            f_cmd.extend(["-map", f"0:s:{idx}", f"-c:s:{os_i}", "srt"])
            f_cmd.extend([f"-metadata:s:s:{os_i}", f"title={(o_title + ' (SRT)') if o_title else 'SRT'}"])
            f_cmd.extend([f"-disposition:s:{os_i}", sub_disp])
            os_i += 1
        f_cmd.extend(["-map", f"0:s:{idx}"])
        f_cmd.extend([f"-c:s:{os_i}", "srt" if (convert_ass and is_ass and not keep_both) else "copy"])
        # Příznaky titulků vždy výslovně podle výstupu HandBrake (2.15.0-dev.19): bez nich FFmpeg u dvou a více titulků bez
        # výchozího sám označí první jako výchozí a přehrávače (VLC, mpv, Kodi) je pak zapnou samy.
        f_cmd.extend([f"-disposition:s:{os_i}", sub_disp])
        os_i += 1

    # Matroska muxer v režimu „infer“ (výchozí ve starších FFmpeg) nechá výchozí jen první stopu daného typu;
    # „passthrough“ zapíše příznaky přesně tak, jak jsou nastavené výše
    f_cmd.extend(["-default_mode", "passthrough"])

    f_cmd.append(t_mkv)
    return f_cmd


# ==============================================================================
# ZVUK VLOŽENÝ ZE ZDROJE A MEZERA UPROSTŘED ZVUKU (2.19.0-dev.5, bod 8.69)
# ==============================================================================
# LPCM 1:1 a jádro DTS HandBrake zkopírovat neumí, worker je vkládá ze zdroje po převodu. Stejně nově i kopírovanou stopu
# s mezerou uvnitř: HandBrake ji neumí doplnit tichem, takže (20 ms až minuta) o ni posune všechny stopy a z filmu zmizí stejně
# dlouhý kus obrazu; u mezery přes minutu zůstane posunutá jen ta stopa, a to do konce filmu. Skončí bez chyby.
# FFmpeg stopy ze zdroje jednou vytáhne do Temp (extract) a mkvmerge je složí s filmem přesně tam, kam by je dal HandBrake
# (source_shift, insert). Ostatní filmy běží jako dřív. Jak se mezera pozná:
#   1. předem z údajů mkvmerge v MKV (i ve filmu z Pre-Muxu): o kolik je DURATION delší než NUMBER_OF_FRAMES × délka bloku;
#   2. soubor bez těch údajů: HandBrake při převodu ohlásí vynechané snímky, worker v tom místě najde mezeru a začne znovu;
#   3. mezeru přes minutu HandBrake nehlásí – po převodu stopa končí dřív než ve zdroji.
# Převáděné stopy: mezeru do minuty vyplní HandBrake tichem, delší zahodí a zvuk za ní předbíhá obraz – zbývá jen upozornění.
HOLE_MIN_MS = 100              # menší součet mezer = nejvýš dva snímky za film
HOLE_STEP_S = 0.006            # mezera: další blok začíná o víc než 5 ms později, než má (časy v MKV jsou na milisekundy)
HOLE_LOST_MS = 500             # upozornění na vynechané snímky až od půl vteřiny na jednom místě
# Vzorků v jednom bloku podle kodeku, běžná hodnota první; další se poznají z prvních bloků (_audio_block_s). Stejně počítá
# mkvmerge. Kopie pro Přípravu je v prep.py, shodu hlídá test t101.
AUDIO_BLOCK = {"ac3": (1536,), "eac3": (1536, 768, 512, 256), "dts": (512, 1024, 2048, 256), "truehd": (40,), "aac": (1024, 2048, 960, 1920),
               "mp3": (1152, 576), "mp2": (1152,), "flac": (4096, 4608, 1152, 2304, 8192, 16384, 2048, 1024, 576), "opus": (960, 480, 1920, 2880, 240, 120),
               "alac": (4096,)}


def _mkv_tag(tags, name) -> str:
    """Údaj mkvmerge ke stopě: „NUMBER_OF_FRAMES“, ve starších souborech s jazykem „NUMBER_OF_FRAMES-eng“."""
    for k, v in (tags or {}).items():
        u = str(k).upper()
        if u == name or u.startswith(name + "-"):
            return str(v)
    return ""


def audio_missing_ms(st: dict, first_pts=None):
    """Kolik milisekund ve zvukové stopě MKV uprostřed chybí (st = stopa z ffprobe i s tagy). 0 = nic, None = z údajů to nejde
    poznat (nejsou, nebo je psal neznámý program; MakeMKV počítá stejně jako mkvmerge). first_pts() = časy prvních bloků stopy,
    čtou se jen při podezření."""
    tags = st.get("tags") or {}
    sizes = AUDIO_BLOCK.get(str(st.get("codec_name") or "").lower())
    n, sr = _int_or(_mkv_tag(tags, "NUMBER_OF_FRAMES")), _int_or(st.get("sample_rate"))
    dur = _parse_tag_duration_sec(_mkv_tag(tags, "DURATION"))
    if not sizes or n < 2 or dur <= 0 or sr <= 0 or not re.match(r"(mkvmerge|mkvpropedit|makemkv)\b", _mkv_tag(tags, "_STATISTICS_WRITING_APP"), re.I):
        return None
    if st.get("codec_name") in ("truehd", "dts"):                  # 96 a 192 kHz: blok trvá stejně dlouho jako u 48 kHz
        sr = 48000 if sr % 48000 == 0 else (44100 if sr % 44100 == 0 else sr)
    size = sizes[0]
    if abs(dur - n * size / sr) * 1000 < HOLE_MIN_MS:
        return 0
    if len(sizes) > 1:
        real = _audio_block_s(first_pts() if first_pts else [])
        size = min(sizes, key=lambda x: abs(x / sr - real))
        if abs(size / sr - real) > 0.03 * real:
            return None                                            # proměnlivá nebo neznámá délka bloku
    miss = int(round((dur - n * size / sr) * 1000))
    return miss if miss >= HOLE_MIN_MS else 0


def _audio_block_s(pts) -> float:
    """Délka bloku z časů po sobě jdoucích bloků (s); mezery se nepočítají. 0 = málo bloků."""
    d = sorted(b - a for a, b in zip(pts, pts[1:]))
    if len(d) < 8:
        return 0.0
    d = [x for x in d if x <= d[len(d) // 2] * 1.5]
    return sum(d) / len(d)


def _packet_times(ffprobe_bin: str, path: str, sel: str, interval: str, key: str = "packet=pts_time", timeout: int = 120) -> list:
    """Časy bloků (nebo dekódovaných snímků) jedné stopy v daném úseku; [] = nejde přečíst."""
    try:
        r = subprocess.run([ffprobe_bin, "-v", "error", "-select_streams", sel, "-read_intervals", interval, "-show_entries", key,
                            "-of", "csv=p=0", path], capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=timeout, creationflags=SubprocFlags())
    except Exception:
        return []
    out = []
    for ln in (r.stdout or "").splitlines():
        try:
            out.append(float(ln.strip().split(",")[0]))
        except ValueError:
            pass
    return out


def _first_frame_s(ffprobe_bin: str, path: str):
    """Čas prvního snímku, který jde ze zdroje dekódovat (tím začíná výsledek HandBrake)."""
    for iv, key in (("%+#12", "frame=best_effort_timestamp_time"), ("%+#400", "frame=best_effort_timestamp_time"), ("%+#40", "packet=pts_time")):
        t = _packet_times(ffprobe_bin, path, "v:0", iv, key)
        if t:
            return min(t)
    return None


def source_shift(hbo, src: str, out_path: str, ffprobe_bin: str, audio_ids=()):
    """O kolik sekund je čas ve výsledku HandBrake jiný než ve zdroji. Vložený zvuk se o to posune a sedí k obrazu přesně jako
    stopa zkopírovaná HandBrake. audio_ids = stopy (index v MKV), které kopíroval on: podle nich je posun známý přímo; jinak
    podle prvního snímku obrazu (ověřeno i s filtry, které mění počet snímků). None = nejde zjistit."""
    for i in audio_ids:
        if i in getattr(hbo, "first_a", {}):
            t = _packet_times(ffprobe_bin, src, str(i), "%+#1")
            if t:
                return hbo.first_a[i] - t[0]
    a = _first_frame_s(ffprobe_bin, src)
    b = getattr(hbo, "first_v", None)
    if b is None:
        b = min(_packet_times(ffprobe_bin, out_path, "v:0", "%+#40") or [-1.0])
    return None if (a is None or b < 0) else b - a


def _hole_time(t: float) -> str:
    t = int(max(0, t))
    return f"{t // 3600}:{t // 60 % 60:02d}:{t % 60:02d}"


_HoleTrack = namedtuple("_HoleTrack", "lang codec profile")


class SourceAudio:
    """Zvuk jednoho převodu, který se vkládá ze zdroje (viz začátek oddílu). Worker vytvoří objekt hned po sestavení příkazu
    HandBrake a volá: before (před převodem), hit a again (během něj), after a extract (po něm, zdroj pak už není potřeba), insert
    (do hotového filmu) a finish (kontrola). Vkládané stopy mají stejný tvar jako z detect_lpcm_audio_tracks_in_source, u mezery
    navíc „hole“."""

    def __init__(self, src, job_node, root_item, tools, out_mkv=True, nonzero_start=False, log_fn=None, dur_s=0.0):
        self.src, self.fp, self.say = src, tools.get("ffprobe"), log_fn or (lambda _m: None)
        self.want_s, self.less, self.fail = float(dur_s or 0), None, ""          # délka titulu, o kolik je výsledek kratší, proč se zvuk nevložil
        self.ff, self.mm, self.files, self.shift_ms = tools.get("ffmpeg"), tools.get("mkvmerge"), [], 0
        self.aout = list((root_item or {}).get("_hbc_aout") or [])
        self.mask = [x for x in audio_copy_mask_from_job(job_node).split(",") if x]
        self.partial = bool(is_job_partial_range(job_node, root_item)[0])
        self.copies = any("copy" in e or "pass" in e for e in (str(a["e"]).lower() for a in self.aout))
        self.can = bool(self.aout and self.fp and self.ff and self.mm and out_mkv and not nonzero_start
                        and os.path.isfile(src or "") and not str(src).lower().endswith(".iso"))
        self.sts, self.miss, self.gaps, self.moved, self.again_n, self._first_src = [], {}, {}, {}, 0, None
        if self.can:
            try:
                self.sts = ffprobe_streams_json([self.fp, "-v", "error", "-select_streams", "a", "-show_entries",
                                                 "stream=index,codec_name,profile,sample_rate,channels,bit_rate:stream_tags", "-of", "json", src], 30)[1].get("streams") or []
            except Exception:
                self.sts = []

    # --- stopy
    def _st(self, k) -> dict:
        """Údaje o zdrojové stopě k-té zvukové stopy výstupu"""
        n = self.aout[k]["n"]
        return self.sts[n - 1] if 0 < n <= len(self.sts) else {}

    def _copied(self, inserted) -> list:
        """Pořadí stop výstupu, které kopíruje HandBrake (převáděné si tichem doplní sám)."""
        done = {x["hb_audio_idx"] for x in inserted or []}
        out = []
        for k, a in enumerate(self.aout):
            e = str(a["e"]).lower()
            if a["i"] in done or not ("copy" in e or "pass" in e) or not 0 < a["n"] <= len(self.sts):
                continue
            st = self._st(k)
            fam = _norm_codec_family(str(st.get("codec_name") or ""), str(st.get("profile") or ""))
            langs = {_norm_lang_group(self._lang(k), ""), _norm_lang_group(str(a["sc"].get("LanguageCode") or a["sc"].get("Language") or ""), "")} - {"und", ""}
            if fam and len(langs) < 2 and fam == (_passthru_target_family(e, "") or hb_autopassthru_family(a["sc"], fam, self.mask)):
                out.append(k)
        return out

    def _lang(self, k) -> str:
        return str(next((v for t, v in (self._st(k).get("tags") or {}).items() if str(t).lower() == "language"), "") or "").strip()

    def _merge(self, inserted, slots, replace=False) -> list:
        at = {a["i"]: k for k, a in enumerate(self.aout)}
        out = [dict(x, out_audio_idx=at.get(x["hb_audio_idx"], x["out_audio_idx"])) for x in inserted or []]
        for k in slots:
            a = self.aout[k]
            lang = self._lang(k)
            if lang.lower() in ("", "und"):
                lang = _norm_lang_group(str(a["sc"].get("LanguageCode") or a["sc"].get("Language") or ""), "")
            out.append({"hb_audio_idx": a["i"], "out_audio_idx": k, "src_audio_zero_idx": a["n"] - 1, "name": a["name"], "lang": lang,
                        "target_codec": "copy", "hole": True, **({"replace": True} if replace else {})})
        return sorted(out, key=lambda x: x["out_audio_idx"])

    def _names(self, slots) -> str:
        return _gap_list([_HoleTrack(self._lang(k) or "und", self._st(k).get("codec_name"), self._st(k).get("profile")) for k in slots])

    def _src_first(self):
        if self._first_src is None:
            self._first_src = _first_frame_s(self.fp, self.src) or 0.0
        return self._first_src

    def _missing(self, k):
        return audio_missing_ms(self._st(k), lambda: _packet_times(self.fp, self.src, f"a:{self.aout[k]['n'] - 1}", "%+#80"))

    # --- 1. předem z údajů mkvmerge
    def before(self, inserted) -> list:
        if not self.can:
            return inserted
        self.miss = {k: ms for k in self._copied(inserted) if (ms := self._missing(k))}
        slots = list(self.miss)
        if not slots:
            return self._merge(inserted, [])
        self.say(T('w_hole_before', self._names(slots), f"{max(self.miss.values()) / 1000:.1f}"))
        return self._merge(inserted, slots)

    # --- 2. během převodu
    def hit(self, hbo, inserted) -> bool:
        """Volá se po každém řádku HandBrake: vynechal snímky kvůli mezeře v některé kopírované stopě? Ověří se ve zdroji – snímky
        můžou chybět i z jiného důvodu a kvůli tomu se znovu začínat nemá."""
        seen, checks = getattr(hbo, "holes_seen", (0, 0))
        if not self.can or self.again_n or len(hbo.drops) <= seen:
            return False
        ms = hbo.drops[-1][0]
        if sum(d[0] for d in hbo.drops[seen:]) < HOLE_MIN_MS or checks >= (40 if ms >= 1000 else 15):
            return False
        hbo.holes_seen = (len(hbo.drops), checks + 1)
        all_s = sum(d[0] for d in hbo.drops) / 1000.0             # o tolik už HandBrake čas posunul
        t = hbo.drops[-1][2] + self._src_first() - (hbo.first_v or 0.0)
        for k in self._copied(inserted):
            pts = _packet_times(self.fp, self.src, f"a:{self.aout[k]['n'] - 1}", f"{max(0.0, t - 10):.2f}%+{20 + all_s:.2f}")
            b = _audio_block_s(pts)
            if b and any(y - x > b + HOLE_STEP_S for x, y in zip(pts, pts[1:])):
                self.gaps[k] = []
        return bool(self.gaps)

    def again(self, hbo, inserted) -> list:
        """Druhý pokus: všechny kopírované stopy až po převodu – další mezery už nic nezastaví."""
        self.again_n += 1
        self.say(T('w_hole_again', _hole_time(hbo.drops[-1][2]), sum(d[1] for d in hbo.drops), self._names(sorted(self.gaps))))
        return self._merge(inserted, self._copied(inserted))

    # --- 3. po převodu
    def after(self, hbo, out_path, inserted) -> list:
        """Mezeru přes minutu HandBrake zahodí bez hlášení a zbytek stopy je posunutý – pozná se tak, že stopa ve výsledku končí
        dřív než ve zdroji. Kopírovaná se vymění za původní, u převáděné zbývá upozornění. Stopy s údaji mkvmerge se nečtou:
        kopírované s mezerou už vkládá FFmpeg a kratší mezeru v převáděné vyplnil HandBrake tichem."""
        self.less = self._shorter(hbo, out_path)
        done = {x["hb_audio_idx"] for x in inserted or []}
        order = [k for k, a in enumerate(self.aout) if a["i"] not in done]
        if not self.can or self.partial:
            return inserted
        copied, first_o, bad = self._copied(inserted), hbo.first_v or 0.0, []
        for k in order:
            if not 0 < self.aout[k]["n"] <= len(self.sts):
                continue
            ms = self._missing(k)
            if ms is not None and (k in copied or ms < 60000):
                continue
            a, b = self._end(self.src, f"a:{self.aout[k]['n'] - 1}"), self._end(out_path, f"a:{order.index(k)}")
            lost = (a - self._src_first()) - (b - first_o) if a and b else 0.0
            if lost > 1.0 and k in copied:
                bad.append(k)
                self.gaps[k] = []
            elif lost > 1.0:
                self.moved[k] = lost
        if self.moved:
            self.say(T('w_hole_moved', self._names(sorted(self.moved)), f"{max(self.moved.values()):.0f}"))
        if not bad:
            return inserted
        self.say(T('w_hole_long', self._names(bad)))
        return self._merge(inserted, bad, replace=True)

    def _shorter(self, hbo, out_path):
        """Končí film dřív, než má titul ve zdroji podle údajů? (2.19.0-dev.7) Nedokončené stahování HandBrake nepozná – skončí bez chyby tam,
        kde skončí soubor – a kontrola délky propustí až 15 %. None = ne; jinak {"why": src (zdroj sám končí dřív) / lost (obraz ve zdroji
        je) / disc (přímo z disku, nejde ověřit), "s": o kolik s, "a": délka výsledku, "b": délka titulu}."""
        got, exp = getattr(hbo, "frames_got", None), getattr(hbo, "frames_exp", None) or 0
        if self.partial or self.want_s < 60 or not self.fp or got is None or got >= exp * 0.99:
            return None
        out = self._end(out_path, "v:0")
        less = self.want_s - (out - (hbo.first_v or 0.0)) if out else 0.0
        if less <= max(5.0, self.want_s * 0.01):
            return None
        why = "disc"
        if os.path.isfile(self.src or "") and not str(self.src).lower().endswith(".iso"):
            full = self._src_first() + self.want_s - 3.0
            v, a = self._end(self.src, "v:0") or 0.0, self._end(self.src, "a") or 0.0
            if v < full <= a:
                return None                                        # obraz končí dřív i ve zdroji, zvuk běží dál
            why = "lost" if v >= full else "src"
        res = {"why": why, "s": round(less), "a": _hole_time(self.want_s - less), "b": _hole_time(self.want_s)}
        self.say(T('w_short_' + why, res["a"], res["b"]))
        return res

    def _end(self, path, sel):
        """Čas posledního bloku stopy (čte se jen konec souboru)."""
        start, dur = self._span(path)
        for back in (15, 240):
            t = _packet_times(self.fp, path, sel, f"{max(0.0, start + dur - back):.2f}%", timeout=300) if dur > 0 else []
            if t:
                return max(t)
        return None

    def _span(self, path) -> tuple:
        """(začátek, délka) souboru v sekundách"""
        try:
            r = subprocess.run([self.fp, "-v", "error", "-show_entries", "format=start_time,duration", "-of", "json", path], capture_output=True,
                               text=True, encoding="utf-8", errors="replace", timeout=60, creationflags=SubprocFlags())
            f = json.loads(r.stdout or "{}").get("format") or {}
            return float(f.get("start_time") or 0), float(f.get("duration") or 0)
        except Exception:
            return 0.0, 0.0

    def extract(self, hbo, out_path, inserted, tmp_dir, run_fn) -> str:
        """Vkládané stopy ze zdroje do samostatných souborů (jedno čtení zdroje, FFmpeg). Zvuk delší než obraz HandBrake nechává
        celý, ustřihne se jen u převodu části filmu (kapitoly 1 až předposlední). Vrátí chybu, jinak "". run_fn(příkaz) → kód."""
        self.files, self.fail = [], ""
        if not inserted:
            return ""
        ids = [self._st(k).get("index") for k in self._copied(inserted)]
        shift = source_shift(hbo, self.src, out_path, self.fp, ids) or 0.0
        a, b = self._end(self.src, "v:0"), self._end(out_path, "v:0")
        end, less = None, (a - self._src_first()) - (b - (hbo.first_v or 0.0)) if a and b else 0.0
        lost = sum(d[0] for d in getattr(hbo, "drops", [])) / 1000.0
        if less > 2.0 and not self.partial and lost > less / 2:     # chybí obraz a zbytek filmu je posunutý: zvuk by k němu neseděl (2.19.0-dev.7)
            return T('w_ins_lost', f"{less:.0f}", _hole_time(max(hbo.drops, key=lambda d: d[0])[2]))
        if less > 2.0:
            self.partial, end = True, b - shift + 0.05             # čas ve zdroji, kde výsledek končí (za posledním snímkem)
        else:
            self.partial = False
        self.shift_ms = int(round(shift * 1000))
        self.say(T('w_ins_read', self._names([x["out_audio_idx"] for x in inserted]), self.shift_ms))
        cmd = [self.ff, "-y", "-v", "error", "-copyts"]
        if end:
            cmd += ["-t", f"{end - self._span(self.src)[0]:.3f}"]   # s -copyts počítá FFmpeg délku od začátku zdroje, ne od nuly
        cmd += ["-i", self.src]
        where = os.path.join(tmp_dir, "")
        try:
            if shutil.disk_usage(tmp_dir).free < self._bytes(inserted) + 1024 ** 3:
                where = out_path + "."                             # v Temp není místo: vedle výsledku
        except OSError:
            pass
        for i, x in enumerate(inserted):
            f = f"{where}audio_{i}.mka"
            lang = str(x.get("lang") or "")
            cmd += ["-map", f"0:a:{x['src_audio_zero_idx']}", "-c:a", x["target_codec"], *(["-bsf:a", str(x["bsf"])] if x.get("bsf") else []),
                    "-map_metadata", "-1", "-map_chapters", "-1", *(["-metadata:s:a:0", f"language={lang}"] if lang else []), "-f", "matroska", f]
            self.files.append(f)
        rc, why = run_fn(cmd)
        for f, x in zip(self.files, inserted):
            if rc == 0 and os.path.isfile(f) and not end:
                sel = f"a:{x['src_audio_zero_idx']}"
                a, b = self._end(self.src, sel), self._end(f, "a:0")
                if a is None:                                       # stopa končí dlouho před koncem souboru, nebo zdroj nejde číst (2.19.0-dev.7)
                    a = max(_packet_times(self.fp, self.src, sel, f"{(b or 0.0) + 1:.2f}%+60") or [0.0])
                    if not a and source_gone(self.src):
                        a = (b or 0.0) + 2
                if a and (not b or a - b > 1.0):                    # čtení zdroje skončilo dřív (síť, disk)
                    rc, why, self.fail = -1, T('w_ins_short', os.path.basename(f), int(b or 0), int(a)), "read"
        if rc != 0:
            self._why_failed(why, where)
            self._drop_files()
        return "" if rc == 0 else T('w_ins_failed', rc, str(why)[-300:])

    def _bytes(self, inserted) -> int:
        """Odhad velikosti vkládaných stop (velikost nebo datový tok z údajů o stopě, jinak 5 Mb/s)."""
        dur, n = self._span(self.src)[1], 0
        for x in inserted:
            z = x["src_audio_zero_idx"]
            st = self.sts[z] if z < len(self.sts) else {}
            n += _int_or(_mkv_tag(st.get("tags"), "NUMBER_OF_BYTES")) or int((_int_or(st.get("bit_rate")) or 5000000) * dur / 8)
        return n

    def _why_failed(self, why, where):
        """Plný disk a výpadek čtení nejsou vada výsledku – úloha se má zkusit znovu, ne workeru zakázat (2.19.0-dev.7)."""
        try:
            low = shutil.disk_usage(os.path.dirname(where) or ".").free < 64 * 1024 ** 2
        except OSError:
            low = False
        if low or re.search(r"no space left|disk full|not enough space", str(why), re.I):
            self.fail = "full"
        elif re.search(r"input/output error|i/o error|network", str(why), re.I):
            self.fail = "read"

    def failure(self, err) -> Exception:
        """Výjimka pro chybu z extract nebo insert: plný disk (jiný worker místo mít může), nepřečtený zdroj, jinak vadný výsledek."""
        return OSError(errno.ENOSPC, err) if self.fail == "full" else (RuntimeError if self.fail == "read" else OutputCheckFailure)(err)

    def _drop_files(self, *more):
        for f in (*self.files, *more):
            try:
                os.remove(f)
            except OSError:
                pass

    def insert(self, out_path, new_path, inserted, run_fn) -> str:
        """Složí hotový film s vytaženými stopami do new_path (mkvmerge). Pořadí zvuku podle úlohy, výchozí je jen první stopa jako
        z HandBrake, obraz, titulky, kapitoly i příznaky beze změny. Vrátí chybu, jinak ""."""
        try:
            r = run_tool([self.mm, "-J", out_path], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300, creationflags=SubprocFlags())
            tracks = json.loads(r.stdout or "{}").get("tracks") or []
            film = {t: [x["id"] for x in tracks if x.get("type") == t] for t in ("video", "audio", "subtitles")}
            first_def = next(((x.get("properties") or {}).get("default_track") for x in tracks if x.get("type") == "audio"), True)
            starts = [(_packet_times(self.fp, f, "a:0", "%+#1") or [0.0])[0] for f in self.files]
        except Exception as e:
            return T('w_ins_failed', type(e).__name__, str(e)[-300:])
        if not film["video"]:
            return T('w_ins_failed', r.returncode, str(r.stdout or r.stderr)[-300:])
        order, own, drop = [], list(film["audio"]), []
        by_slot = {}
        for i, x in enumerate(inserted):
            k = x["out_audio_idx"]
            while k in by_slot:
                k += 1
            by_slot[k] = i
        for k in range(len(own) + len(inserted)):                  # sloty výstupu: vložené na svém místě, ostatní z filmu
            if k in by_slot:
                order.append((by_slot[k] + 1, 0))
                if inserted[by_slot[k]].get("replace") and own:
                    drop.append(own.pop(0))                        # místo stopy, kterou HandBrake posunul
            elif own:
                order.append((0, own.pop(0)))
        order += [(i + 1, 0) for k, i in sorted(by_slot.items()) if (i + 1, 0) not in order]
        # zvuk, který ve zdroji začíná dřív než obraz: posune se celý film, ne že by se jeho začátek zahodil (jako HandBrake)
        late = max([0] + [-int(round(t * 1000)) - self.shift_ms for t in starts])

        def default(fid, tid):
            return ["--default-track-flag", f"{tid}:{1 if (order[0] == (fid, tid) and first_def) else 0}"]
        cmd = [self.mm, "-q", "-o", new_path, "--track-order", ",".join(f"{a}:{b}" for a, b in [(0, x) for x in film["video"]] + order + [(0, x) for x in film["subtitles"]])]
        cmd += ["--compression", "-1:none"] + (["--sync", f"-1:{late}", "--chapter-sync", str(late)] if late else [])
        if drop:
            keep = [x for x in film["audio"] if x not in drop]
            cmd += ["--audio-tracks", ",".join(map(str, keep))] if keep else ["--no-audio"]
        for x in film["audio"]:
            if x not in drop:
                cmd += default(0, x)
        cmd.append(out_path)
        for i, x in enumerate(inserted):                           # jazyk je v souboru; neznámý kód mkvmerge jen nahradí „und“
            cmd += ["--compression", "-1:none", "--sync", f"0:{self.shift_ms + late}", "--track-name", f"0:{x.get('name') or ''}", *default(i + 1, 0),
                    "--no-global-tags", "--no-track-tags", self.files[i]]
        rc, why = run_fn(cmd)
        ok = rc in (0, 1) and os.path.isfile(new_path)             # 1 = jen varování
        if not ok:
            self._why_failed(why, new_path)
        self._drop_files(*([] if ok else [new_path]))
        return "" if ok else T('w_ins_failed', rc, str(why)[-300:])

    # --- hotový soubor
    def finish(self, out_path, inserted, cancel_fn=None, step_fn=None) -> str:
        """Vložené stopy v hotovém souboru: jsou celé a kde mezery mají? Přečte zvuk výsledku (je na disku workeru, desítky
        sekund). Vrátí chybu, když stopa celá není, jinak ""."""
        slots = [x["out_audio_idx"] for x in inserted or [] if x.get("hole")]
        if not slots:
            return ""
        if step_fn:
            step_fn(T('w_ins_step_check'))
        cnt, gaps = self._scan(out_path, cancel_fn)
        if step_fn:
            step_fn("")
        for k in slots:
            if k not in cnt:
                continue
            want = _mkv_tag(self._st(k).get("tags"), "NUMBER_OF_FRAMES")
            if not self.partial and k in self.miss and cnt[k] < _int_or(want) * 0.999 - 2:
                return T('w_hole_short', self._names([k]), cnt[k], want)
            self.gaps[k] = gaps.get(k) or []
        real = [k for k in slots if sum(g[1] for g in self.gaps.get(k) or []) * 1000 >= HOLE_MIN_MS]
        if cnt:
            self.gaps = {k: self.gaps[k] for k in real}
            self.miss = {k: v for k, v in self.miss.items() if k in real}
        for k in real:
            g = self.gaps[k]
            top = max(g, key=lambda x: x[1])
            self.say(T('w_hole_done', self._names([k]), len(g), f"{sum(x[1] for x in g):.2f}", _hole_time(top[0]), f"{top[1]:.2f}"))
        return ""

    def _scan(self, path, cancel_fn=None) -> tuple:
        """({pořadí zvukové stopy: počet bloků}, {pořadí: [(čas, délka mezery)]}) – jedno čtení souboru."""
        try:
            idx = [s.get("index") for s in ffprobe_streams_json([self.fp, "-v", "error", "-select_streams", "a", "-show_entries", "stream=index,codec_name,channels",
                                                                 "-of", "json", path], 30)[1].get("streams") or []]
            p = subprocess.Popen([self.fp, "-v", "error", "-select_streams", "a", "-show_entries", "packet=stream_index,pts_time", "-of", "csv=p=0", path],
                                 stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, encoding="utf-8", errors="replace", creationflags=SubprocFlags())
        except Exception:
            return {}, {}
        cnt, gaps, last, head, thr, n = {}, {}, {}, {}, {}, 0
        try:
            for ln in p.stdout:
                n += 1
                if n % 200000 == 0 and cancel_fn and cancel_fn():
                    kill_process_tree(p)
                    return {}, {}
                a, _, b = ln.partition(",")
                try:
                    t = float(b)
                except ValueError:
                    continue
                cnt[a] = cnt.get(a, 0) + 1
                lim = thr.get(a)
                if lim is None:                                    # délka bloku z prvních časů stopy
                    h = head.setdefault(a, [])
                    h.append(t)
                    if len(h) == 80:
                        lim = thr[a] = (_audio_block_s(h) or 1.0) + HOLE_STEP_S
                        gaps[a] = [(x + lim - HOLE_STEP_S, y - x - lim + HOLE_STEP_S) for x, y in zip(h, h[1:]) if y - x > lim]
                elif t - last[a] > lim:
                    gaps[a].append((last[a] + lim - HOLE_STEP_S, t - last[a] - lim + HOLE_STEP_S))
                last[a] = t
            p.wait()
        finally:
            if p.poll() is None:
                kill_process_tree(p)
        at = {str(x): k for k, x in enumerate(idx)}
        return ({at[a]: c for a, c in cnt.items() if a in at} if p.returncode == 0 else {}), {at[a]: g for a, g in gaps.items() if a in at}

    # --- štítek na kartě a v detailu úlohy
    def devs(self, hbo=None) -> list:
        """Stopy s mezerou (film zůstal celý), nebo upozornění: vynechané snímky tam, kde stopu vložit nejde, a převáděná stopa
        posunutá za mezerou přes minutu."""
        out = [{"k": "hole", "p": {"why": "moved", "k": self._names(sorted(self.moved)), "s": round(max(self.moved.values()))}}] if self.moved else []
        slots = sorted({*self.miss, *self.gaps})
        if slots:
            out += [{"k": "short", "p": self.less}] if self.less else []
            p = {"why": "kept", "k": self._names(slots)}
            g = max((self.gaps.get(k) or [] for k in slots), key=lambda x: sum(y[1] for y in x))
            if g:
                p.update(n=len(g), s=round(sum(x[1] for x in g), 2), t=_hole_time(max(g, key=lambda x: x[1])[0]))
            elif self.miss:
                p["s"] = round(max(self.miss.values()) / 1000, 2)
            if self.again_n:
                p["r"] = 1
            return out + [{"k": "hole", "info": True, "p": p}]
        top = max(getattr(hbo, "drops", []), key=lambda d: d[0], default=None)
        if top and top[0] >= HOLE_LOST_MS:
            n = sum(d[1] for d in hbo.drops)
            self.say(T('w_hole_lost', n, _hole_time(top[2])))
            # skip = mezera v kopírovaném zvuku to není (ta by se našla a vyřešila), snímky ale chybí (2.19.0-dev.7)
            out.append({"k": "hole", "p": {"why": "lost" if self.copies and not self.can else "skip", "n": n, "t": _hole_time(top[2])}})
        return out + ([{"k": "short", "p": self.less}] if self.less else [])


def insert_leftovers(out_path: str) -> list:
    """Vytažený zvuk vedle výsledku v Outputs, který tu zbyl po převodu ukončeném uprostřed (2.19.0-dev.7). Výsledek se do té doby jmenuje .tmp."""
    try:
        return [f for x in ("", ".tmp") for f in glob.glob(glob.escape(out_path + x) + ".audio_*.mka")] if out_path else []
    except OSError:
        return []


def is_text_sub_empty(ffmpeg_path: str, file_path: str, sub_zero_idx: int) -> bool:
    cmd = [ffmpeg_path, '-v', 'quiet', '-i', file_path, '-map', f'0:s:{sub_zero_idx}', '-f', 'srt', '-']
    res = subprocess.run(cmd, capture_output=True, text=True, encoding='utf-8', errors='ignore', timeout=120, creationflags=SubprocFlags())
    if res.returncode != 0:
        # Při chybě FFmpeg NIKDY neoznačit platné titulky jako prázdné
        return False
    for ln in (res.stdout or "").splitlines():
        s = ln.strip()
        if not s or re.match(r'^\d+$', s) or re.match(r'^\d{2}:\d{2}:\d{2},\d{3}.*-->', s):
            continue
        s = re.sub(r'<[^>]+>', '', s)
        s = re.sub(r'\{\\[^}]+\}', '', s)
        s = s.replace('\u200B', '').replace('\uFEFF', '').strip()
        if s:
            return False
    return True


def subtitle_is_burned(t: dict) -> bool:
    """R1: titulek má v HandBrake GUI zapnuté vypálení do obrazu (GUI export „Burned“, libhb JSON „Burn“)."""
    return isinstance(t, dict) and bool(t.get("Burned") or t.get("Burn"))


def keep_one_burned_subtitle(job_node: dict) -> bool:
    """HandBrake vypálí do obrazu jen jednu titulkovou stopu (2.16.0-dev.30). Když jich má úloha víc (ruční fronta, editor),
    platí první – Foreign Audio Scan (Subtitle.Search), pak pořadí stop v úloze – a ostatní zůstanou jako běžná stopa.
    Mění úlohu na místě, ať překladač, kontrola výstupu i počet vynucených vidí totéž. True = něco se změnilo."""
    if not isinstance(job_node, dict):
        return False
    sub = job_node.get("Subtitle") if isinstance(job_node.get("Subtitle"), dict) else None
    srch = sub.get("Search") if sub else None
    seen = bool(isinstance(srch, dict) and srch.get("Enable") and srch.get("Burn"))
    lst = job_node.get("SubtitleTracks")
    if not isinstance(lst, list):
        lst = (sub or {}).get("SubtitleList") if sub else []
    changed = False
    for t in lst or []:
        if not subtitle_is_burned(t):
            continue
        if not seen:
            seen = True
            continue
        for k in ("Burned", "Burn"):
            if k in t:
                t[k] = False
        changed = True
    return changed


def count_user_forced_subtitles_in_job(job_node: dict, exclude_burned: bool = False) -> int:
    if not isinstance(job_node, dict):
        return 0
    keep_one_burned_subtitle(job_node)
    r_ssrc = job_node.get("SubtitleTracks")
    if not isinstance(r_ssrc, list):
        r_ssrc = (job_node.get("Subtitle") or {}).get("SubtitleList") if isinstance(job_node.get("Subtitle"), dict) else []
    return sum(1 for t in (r_ssrc or []) if isinstance(t, dict) and bool(t.get("Forced", False))
               and not (exclude_burned and subtitle_is_burned(t)))


def compute_subtitle_postproc_status(m_list: list, to_rem: set, job_node: dict = None, auto_extract_forced_subs: bool = False,
                                     burn_in_respected: bool = False, kinds: list = None):
    """kinds = druh každé titulkové stopy výstupu HandBrake z mark_forced_subtitles (2.16.0-dev.25): „extrahováno“ se pak počítá
    jen u přidaných kopií – titulky vynucené už ve zdroji se dřív počítaly taky."""
    orig_forced_cnt = count_user_forced_subtitles_in_job(job_node, exclude_burned=burn_in_respected)
    removed_regular = sum(1 for m in (m_list or []) if m["s_idx"] in to_rem and not m.get("is_forced"))
    removed_forced = sum(1 for m in (m_list or []) if m["s_idx"] in to_rem and m.get("is_forced"))
    kept_forced = sum(1 for m in (m_list or []) if m["s_idx"] not in to_rem and m.get("is_forced") and not m.get("is_empty"))

    if auto_extract_forced_subs:
        newly_extracted_forced = max(0, kept_forced - orig_forced_cnt)
        if kinds and len(kinds) == len(m_list or []):
            newly_extracted_forced = sum(1 for m in m_list if kinds[m["s_idx"]] == "copy" and m["s_idx"] not in to_rem
                                         and not m.get("is_empty"))
        if newly_extracted_forced > 0:
            return newly_extracted_forced, "FORCED_OK"
        if removed_regular > 0:
            return removed_regular, "CLEANED"
        return 0, "OK"

    total_removed = removed_regular + removed_forced
    return total_removed, ("CLEANED" if total_removed > 0 else "OK")


def resolve_ass_srt_mode(job_data: dict):
    """Z dat úlohy od Manageru určí, co dělat s titulky ASS/SSA.
    False = nechat beze změny; True = převést na SRT a ASS nahradit (chování starších verzí);
    "keep_both" = ponechat ASS a přidat SRT kopii.
    Starší Manager pole ass_srt_mode neposílá -> True (stejné chování jako dřív)."""
    if not isinstance(job_data, dict) or not job_data.get("convert_ass_to_srt", False):
        return False
    return "keep_both" if str(job_data.get("ass_srt_mode") or "").strip().lower() == "keep_both" else True


def _pgs_signatures(ffmpeg_path: str, file_path: str, s_idxs) -> dict:
    """Otisk obrázkových titulků PGS bez čísel, která na obraz nemají vliv: pořadí obrázku (composition_number) a verze palety
    a objektu. Titulky vytažené z plných si nechají čísla z celého filmu, samostatná stopa má vlastní – bajt po bajtu se proto
    lišily, i když jde o tytéž obrázky ve stejných časech (2.16.0-dev.28). → {pořadí titulkové stopy: otisk}, {} při chybě."""
    tmp_d = tempfile.mkdtemp(prefix="hbw_pgs_")
    try:
        cmd = [ffmpeg_path, "-v", "error", "-y", "-i", file_path]
        for i in s_idxs:
            cmd += ["-map", f"0:s:{i}", "-c", "copy", "-f", "sup", os.path.join(tmp_d, f"{i}.sup")]
        res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600, creationflags=SubprocFlags())
        if res.returncode != 0:
            return {}
        out = {}
        for i in s_idxs:
            with open(os.path.join(tmp_d, f"{i}.sup"), "rb") as f:
                d = f.read()
            h, o = hashlib.md5(), 0
            while o + 13 <= len(d) and d[o:o + 2] == b"PG":            # PG, PTS (4), DTS (4), druh (1), délka (2)
                kind, ln = d[o + 10], int.from_bytes(d[o + 11:o + 13], "big")
                seg = bytearray(d[o + 13:o + 13 + ln])
                for a, b in {0x16: ((5, 7),), 0x14: ((1, 2),), 0x15: ((2, 3),)}.get(kind, ()):
                    seg[a:b] = bytes(len(seg[a:b]))
                h.update(d[o + 2:o + 6] + bytes((kind,)) + len(seg).to_bytes(2, "big") + seg)
                o += 13 + ln
            if not d or o != len(d):
                return {}
            out[i] = h.hexdigest()
        return out
    except Exception:
        return {}
    finally:
        shutil.rmtree(tmp_d, ignore_errors=True)


def analyze_subtitle_tracks_packets(ffmpeg_path: str, ffprobe_path: str, file_path: str, do_clean: bool = True, convert_ass: bool = False,
                                    kinds: list = None):
    """Prázdné a duplicitní titulky hotového souboru. kinds = druh každé stopy z mark_forced_subtitles: přidaná kopie jen
    s vynucenými titulky („copy“) zmizí i tehdy, když má zdroj vynucené obrázkové titulky téhož jazyka ve stejných časech
    jako samostatnou stopu, třeba jinak uložené (2.16.0-dev.28)."""
    p_cmd = [
        ffprobe_path, "-v", "error", "-select_streams", "s",
        "-show_entries", "stream=index,codec_name:stream_disposition=default,forced," + ",".join(TRACK_FLAGS) + ":stream_tags=language,title,NUMBER_OF_BYTES,NUMBER_OF_BYTES-eng,NUMBER_OF_FRAMES",
        "-of", "json", file_path
    ]
    res = subprocess.run(p_cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30, creationflags=SubprocFlags())
    if res.returncode != 0:
        return [], set(), False
    sts = (json.loads(res.stdout or "{}")).get("streams") or []
    if not sts:
        return [], set(), False

    # Jednoprůchodový framemd5 sken všech titulkových stop najednou (místo N× čtení celého víceGB MKV!)
    scan_indices = []
    if do_clean:
        for s_idx, st in enumerate(sts):
            tgs = st.get("tags") or {}
            t_bytes = tgs.get("NUMBER_OF_BYTES") or tgs.get("NUMBER_OF_BYTES-eng")
            if not (t_bytes is not None and str(t_bytes).strip() == "0"):
                scan_indices.append(s_idx)

    pkt_lines_by_sub = {i: [] for i in range(len(sts))}
    tot_b_by_sub = {i: 0 for i in range(len(sts))}
    scan_failed_subs = set()

    if do_clean and scan_indices:
        single_cmd = [ffmpeg_path, "-v", "error", "-i", file_path]
        for s_idx in scan_indices:
            single_cmd.extend(["-map", f"0:s:{s_idx}"])
        single_cmd.extend(["-c", "copy", "-f", "framemd5", "-"])
        f_res = subprocess.run(
            single_cmd,
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=600, creationflags=SubprocFlags()
        )
        if f_res.returncode == 0:
            for ln in (f_res.stdout or "").splitlines():
                ls = ln.strip()
                if not ls or ls.startswith("#"):
                    continue
                pts = [x.strip() for x in ls.split(",")]
                if len(pts) >= 6:
                    try:
                        out_s = int(pts[0])
                        sz = int(pts[4])
                    except Exception:
                        continue
                    if 0 <= out_s < len(scan_indices) and sz > 0:
                        orig_sub_idx = scan_indices[out_s]
                        tot_b_by_sub[orig_sub_idx] += sz
                        pkt_lines_by_sub[orig_sub_idx].append(",".join(pts[1:6]))
        else:
            # Záloha po jedné stopě (např. jediný problematický kodek) – při chybě stopu NIKDY nesmazat!
            for s_idx in scan_indices:
                r1 = subprocess.run(
                    [ffmpeg_path, "-v", "error", "-i", file_path, "-map", f"0:s:{s_idx}", "-c", "copy", "-f", "framemd5", "-"],
                    capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300, creationflags=SubprocFlags()
                )
                if r1.returncode != 0:
                    scan_failed_subs.add(s_idx)
                    continue
                for ln in (r1.stdout or "").splitlines():
                    ls = ln.strip()
                    if not ls or ls.startswith("#"):
                        continue
                    pts = [x.strip() for x in ls.split(",")]
                    if len(pts) >= 6:
                        try:
                            sz = int(pts[4])
                        except Exception:
                            sz = 0
                        if sz > 0:
                            tot_b_by_sub[s_idx] += sz
                            pkt_lines_by_sub[s_idx].append(",".join(pts[1:6]))

    m_list = []
    for s_idx, st in enumerate(sts):
        codec = str(st.get("codec_name") or "").lower()
        disp = st.get("disposition") or {}
        tgs = st.get("tags") or {}
        lang = str(tgs.get("language") or "und").lower()
        title = str(tgs.get("title") or "")
        is_f = bool(disp.get("forced")) or ("forced" in title.lower())
        p_lines = pkt_lines_by_sub[s_idx]
        tot_b = tot_b_by_sub[s_idx]

        if s_idx in scan_failed_subs:
            # Při selhání sondy stopu konzervativně ponechat a dát jí unikátní podpis (aby nebyla sloučena jako duplicita)
            c_sig = f"SCAN_ERR_{s_idx}"
            is_emp = False
        else:
            c_sig = hashlib.md5("\n".join(p_lines).encode("utf-8")).hexdigest() if p_lines else "EMPTY"
            is_bmp = any(k in codec for k in ("pgs", "dvd", "vobsub"))
            is_emp = (tot_b == 0 or len(p_lines) == 0 or (is_bmp and tot_b < 64)) if do_clean else False

        pics = [(int(x[1]), int(x[3])) for x in (ln_.split(",") for ln_ in p_lines) if x[1].lstrip("-").isdigit()]
        if do_clean and not is_emp and s_idx not in scan_failed_subs and codec in ("srt", "ass", "ssa", "subrip", "text"):
            if is_text_sub_empty(ffmpeg_path, file_path, s_idx):
                is_emp = True
                tot_b = 0
                c_sig = "EMPTY"

        m_list.append({
            "s_idx": s_idx, "codec": codec, "lang": lang, "title": title,
            "is_forced": is_f, "total_bytes": tot_b, "content_sig": c_sig, "is_empty": is_emp,
            "disp_default": bool(disp.get("default")), "disp_forced": bool(disp.get("forced")),
            "disp_more": _disp_flags(disp),                              # pro neslyšící, původní, komentář (2.17.0-dev.7)
            "pics": [] if s_idx in scan_failed_subs else pics,          # (čas v ms, velikost) každého paketu
        })

    to_rem = set()
    if do_clean:
        for m in m_list:
            if m["is_empty"]:
                to_rem.add(m["s_idx"])

        # stejný jazyk, časy i velikosti všech obrázků, ale jiný otisk → porovnat bez čísel, která na obraz nemají vliv
        like = {}
        for m in m_list:
            if m["s_idx"] not in to_rem and "pgs" in m["codec"] and m["pics"]:
                like.setdefault((m["lang"], tuple(m["pics"])), []).append(m)
        like = [g for g in like.values() if len({m["content_sig"] for m in g}) > 1]
        if like:
            sigs = _pgs_signatures(ffmpeg_path, file_path, [m["s_idx"] for g in like for m in g])
            for g in like:
                for m in g:
                    m["content_sig"] = sigs.get(m["s_idx"], m["content_sig"])

        kd = kinds if kinds and len(kinds) == len(m_list) else [""] * len(m_list)
        shown = lambda m: [t for t, sz in m["pics"] if sz >= 64]        # 64 B = jen vymazání obrázku  # noqa: E731
        is_bm = lambda m: any(k in m["codec"] for k in ("pgs", "dvd", "vobsub"))  # noqa: E731
        for m in m_list:
            if kd[m["s_idx"]] != "copy" or m["s_idx"] in to_rem or not is_bm(m) or not shown(m):
                continue
            for x in m_list:
                if x["s_idx"] not in to_rem and kd[x["s_idx"]] in ("src", "only") and x["lang"] == m["lang"] and is_bm(x) \
                        and all(any(abs(a - b) <= 100 for b in shown(x)) for a in shown(m)):
                    to_rem.add(m["s_idx"])
                    break

        max_b_lang = {}
        for m in m_list:
            if m["s_idx"] not in to_rem:
                lg = m["lang"]
                max_b_lang[lg] = max(max_b_lang.get(lg, 0), m["total_bytes"])

        s_grps = {}
        for m in m_list:
            if m["s_idx"] not in to_rem:
                s_grps.setdefault((m["lang"], m["content_sig"]), []).append(m)

        for (lg, _), grp in s_grps.items():
            if len(grp) < 2:
                continue
            is_sm_f = (max_b_lang.get(lg, 0) > grp[0]["total_bytes"] * 1.5)
            cands = [x for x in grp if x["is_forced"]] if is_sm_f else [x for x in grp if not x["is_forced"]]
            keeper = next((x for x in cands if kd[x["s_idx"]] != "copy"), cands[0]) if cands else grp[0]
            for x in grp:
                if x["s_idx"] != keeper["s_idx"]:
                    to_rem.add(x["s_idx"])

    needs_ass = any((m["s_idx"] not in to_rem and convert_ass and m["codec"] in ("ass", "ssa")) for m in m_list)
    return m_list, to_rem, needs_ass


# ==============================================================================
# 7. NATIVNÍ WIN32 CopyFileExW KOPÍROVACÍ ENGINE & HANDBRAKE CLI PŘEKLADAČ
# ==============================================================================
if os.name == "nt":
    _LPPROGRESS_ROUTINE = ctypes.WINFUNCTYPE(
        ctypes.c_uint32,
        ctypes.c_int64, ctypes.c_int64, ctypes.c_int64, ctypes.c_int64,
        ctypes.c_uint32, ctypes.c_uint32,
        ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p
    )
    try:
        _k32_copy = ctypes.WinDLL("kernel32", use_last_error=True)
        _k32_copy.CopyFileExW.argtypes = [
            ctypes.c_wchar_p, ctypes.c_wchar_p, _LPPROGRESS_ROUTINE,
            ctypes.c_void_p, ctypes.POINTER(ctypes.c_int), ctypes.c_uint32
        ]
        _k32_copy.CopyFileExW.restype = ctypes.c_int
    except Exception:
        _k32_copy = None
else:
    _k32_copy = None


def copy_path_with_progress(src_path: str, dst_path: str, total_bytes: int, is_cancelled_fn, on_progress_fn):
    copied_prior_files = 0
    t0 = time.time()
    last_cb_ts = [0.0]
    last_remote_chk = [t0]

    def _check_cancel():
        now_c = time.time()
        chk_r = (now_c - last_remote_chk[0]) >= 12.0
        if chk_r:
            last_remote_chk[0] = now_c
        return bool(is_cancelled_fn(chk_r))

    def _copy_single(sf, df):
        nonlocal copied_prior_files
        if _check_cancel():
            raise InterruptedError("Cancelled")

        if os.name == "nt" and _k32_copy is not None:
            cancel_int = ctypes.c_int(0)
            file_sz = 0
            try:
                file_sz = os.path.getsize(sf)
            except Exception:
                file_sz = 0

            def _win32_prog_cb(tot_f_sz, tot_trans, strm_sz, strm_trans, strm_num, cb_reason, h_src, h_dst, p_data):
                try:
                    if _check_cancel():
                        cancel_int.value = 1
                        return 1
                    now_t = time.time()
                    if now_t - last_cb_ts[0] >= 0.35 or tot_trans >= tot_f_sz:
                        cur_total = copied_prior_files + int(tot_trans)
                        elap = max(0.001, now_t - t0)
                        spd = (cur_total / elap) / (1024 * 1024)
                        prog = (cur_total / total_bytes) * 100.0 if total_bytes > 0 else 0.0
                        on_progress_fn(min(100.0, prog), spd, cur_total, int(elap), now_t)
                        last_cb_ts[0] = now_t
                except Exception:
                    pass
                return 0

            cb_ref = _LPPROGRESS_ROUTINE(_win32_prog_cb)
            ctypes.set_last_error(0)
            ok = _k32_copy.CopyFileExW(sf, df, cb_ref, None, ctypes.byref(cancel_int), 0)
            win_err = ctypes.get_last_error()
            if cancel_int.value or win_err == 1235 or is_cancelled_fn(False):
                raise InterruptedError("Cancelled")
            if ok:
                copied_prior_files += file_sz
                now_t = time.time()
                elap = max(0.001, now_t - t0)
                spd = (copied_prior_files / elap) / (1024 * 1024)
                prog = (copied_prior_files / total_bytes) * 100.0 if total_bytes > 0 else 100.0
                on_progress_fn(min(100.0, prog), spd, copied_prior_files, int(elap), now_t)
                return
            # Skutečné chyby disku/sítě (disk full 112, network 53/59/64, access denied 5, not found 2/3) neopakovat od nuly
            if win_err in (2, 3, 5, 39, 53, 59, 64, 67, 112, 1231, 1232):
                raise OSError(None, f"CopyFileExW failed (WinError {win_err})", sf, win_err)

        with open(sf, "rb", buffering=32 * 1024 * 1024) as fsrc, open(df, "wb", buffering=32 * 1024 * 1024) as fdst:
            while True:
                if _check_cancel():
                    raise InterruptedError("Cancelled")
                buf = fsrc.read(32 * 1024 * 1024)
                if not buf:
                    break
                fdst.write(buf)
                copied_prior_files += len(buf)
                now_t = time.time()
                if now_t - last_cb_ts[0] >= 0.35:
                    elap = max(0.001, now_t - t0)
                    spd = (copied_prior_files / elap) / (1024 * 1024)
                    prog = (copied_prior_files / total_bytes) * 100.0 if total_bytes > 0 else 0.0
                    on_progress_fn(min(100.0, prog), spd, copied_prior_files, int(elap), now_t)
                    last_cb_ts[0] = now_t

    if os.path.isfile(src_path):
        os.makedirs(os.path.dirname(dst_path), exist_ok=True)
        _copy_single(src_path, dst_path)
        if total_bytes > 0 and copied_prior_files < total_bytes * 0.98:
            raise RuntimeError("File copy incomplete.")
    elif os.path.isdir(src_path):
        os.makedirs(dst_path, exist_ok=True)
        for dp, _, fns in os.walk(src_path):
            rp = os.path.relpath(dp, src_path)
            dd = os.path.join(dst_path, rp) if rp != "." else dst_path
            os.makedirs(dd, exist_ok=True)
            for f in fns:
                sf = os.path.join(dp, f)
                if not os.path.islink(sf):
                    _copy_single(sf, os.path.join(dd, f))
        if total_bytes > 0 and copied_prior_files < total_bytes * 0.98:
            raise RuntimeError("Directory copy incomplete.")


# ==============================================================================
# SDÍLENÁ KOPIE ZDROJE NA LOKÁLNÍM DISKU (2.15, D-1)
# ==============================================================================
# Dřív si každá úloha kopírovala zdroj do své složky job_<id>/SOURCE. Dvě souběžné úlohy ze stejného filmu
# (např. převod na procesoru i na grafice) tak kopírovaly dvě kopie najednou a obě pomaleji (test 2. 12.:
# 2× 1,3 GB, 9,8 + 6,1 MB/s). Teď zdroj kopíruje jen první úloha („vlastník“), další úlohy se stejným zdrojem
# počkají a použijí stejnou kopii; smaže ji až poslední úloha, která ji používá. Stejný zdroj = stejná cesta,
# velikost a čas změny. Když vlastník kopírování nedokončí (zrušení, chyba), převezme ho čekající úloha
# (po kontrole místa na disku). Kopie leží v Temp workeru ve složce SHARED_SOURCE_DIRNAME – úklid Tempu
# maže jen kopie, které žádná úloha nepoužívá. Platí jen pro jeden worker (jeden proces), ne mezi workery.
SHARED_SOURCE_DIRNAME = "hb_shared_sources"


def shared_source_key(src_path: str, phys_bytes: int) -> str:
    """Klíč sdílené kopie: cesta + velikost + čas změny zdroje (změněný soubor = nová kopie)."""
    p = str(src_path or "").rstrip("\\/")
    try:
        mt = int(os.stat(p).st_mtime)
    except Exception:
        mt = 0
    try:
        norm = os.path.normcase(os.path.abspath(p))
    except Exception:
        norm = p
    return f"{norm}|{int(phys_bytes or 0)}|{mt}"


class SharedSourceCopy:
    """Jedna sdílená kopie zdroje (stav: copying → ready / failed)."""

    def __init__(self, key: str, folder: str, path: str, owner):
        self.key = key
        self.folder = folder
        self.path = path
        self.owner = owner
        self.users = {owner}
        self.state = "copying"
        self.prog = 0.0
        self.spd = 0.0
        self.copied = 0
        self.elap = 0


class SharedSourceRegistry:
    def __init__(self):
        self._cv = threading.Condition()
        self._items = {}
        self._seq = 0

    def has_live(self, key: str) -> bool:
        """Existuje kopie, která se kopíruje nebo je hotová? (Úloha pak na disku nepotřebuje místo na další kopii.)"""
        with self._cv:
            e = self._items.get(key)
            return e is not None and e.state in ("copying", "ready")

    def acquire(self, key: str, job_id, base_dir: str, name: str):
        """(záznam, je_vlastník). Vlastník kopíruje, ostatní na záznam čekají (wait)."""
        with self._cv:
            e = self._items.get(key)
            if e is not None and e.state in ("copying", "ready"):
                e.users.add(job_id)
                return e, False
            self._seq += 1
            h = hashlib.sha1(key.encode("utf-8", "surrogatepass")).hexdigest()[:12]
            root = os.path.join(base_dir, SHARED_SOURCE_DIRNAME)
            folder = os.path.join(root, f"{h}_{os.getpid()}_{self._seq}")
            e = SharedSourceCopy(key, folder, os.path.join(folder, name or "SOURCE"), job_id)
            self._items[key] = e
        _mark_temp_dir(root)
        try:
            os.makedirs(folder, exist_ok=True)
        except Exception:
            pass
        return e, True

    def note_progress(self, e, prog, spd, copied_b, elap_s):
        with self._cv:
            e.prog, e.spd, e.copied, e.elap = float(prog or 0.0), float(spd or 0.0), int(copied_b or 0), int(elap_s or 0)
            self._cv.notify_all()

    def mark_ready(self, e):
        with self._cv:
            e.state = "ready"
            e.prog = 100.0
            self._cv.notify_all()

    def mark_failed(self, e):
        """Kopírování nedoběhlo: nedokončenou kopii smazat (nikdo ji nečte), čekající úlohy to poznají a jedna převezme."""
        with self._cv:
            e.state = "failed"
            if self._items.get(e.key) is e:
                self._items.pop(e.key, None)
            self._cv.notify_all()
        shutil.rmtree(e.folder, ignore_errors=True)

    def wait(self, e, cancel_fn, on_wait=None, poll_s: float = 0.5) -> bool:
        """Počká na kopii vlastníka: True = hotová, False = nedoběhla. Zrušení úlohy → InterruptedError.
        on_wait(prog, spd, copied_b, now_t, owner) – průběh kopírování vlastníka pro kartu úlohy."""
        last_remote = time.time()
        while True:
            with self._cv:
                st = e.state
                snap = (e.prog, e.spd, e.copied, e.owner)
            if st == "ready":
                return True
            if st == "failed":
                return False
            now_t = time.time()
            rc = (now_t - last_remote) >= 12.0
            if rc:
                last_remote = now_t
            if cancel_fn(rc):
                raise InterruptedError("Cancelled")
            if on_wait is not None:
                try:
                    on_wait(snap[0], snap[1], snap[2], now_t, snap[3])
                except Exception:
                    pass
            with self._cv:
                if e.state == "copying":
                    self._cv.wait(poll_s)

    def release(self, e, job_id):
        """Úloha kopii už nepotřebuje. Poslední úloha hotovou kopii smaže. Opakované volání nevadí."""
        if e is None:
            return
        rm = False
        with self._cv:
            e.users.discard(job_id)
            if not e.users and e.state != "copying":
                if self._items.get(e.key) is e:
                    self._items.pop(e.key, None)
                rm = (e.state == "ready")
        if rm:
            shutil.rmtree(e.folder, ignore_errors=True)

    def live_folder_names(self) -> set:
        with self._cv:
            return {os.path.basename(e.folder) for e in self._items.values()}


SHARED_SOURCES = SharedSourceRegistry()


# ---- úloha připravená dopředu (2.20.0-dev.21) -----------------------------------------------------------------------------------------
# S chytrou frontou pošle Manager další úlohu už ke konci převodu, který tu běží, a přidá start_after = {"jobs": {úloha: sloty}, "slots": kolik
# jich worker má, "need": kolik potřebuje ona}. Zdroj se zkopíruje nebo složí hned, s převodem ale worker počká, dokud se místo opravdu
# neuvolní – hlídá to sám podle toho, co u něj běží, takže se dva převody nepotkají, ani když se odhad splete. enc_done = převod úlohy skončil
# a opakovat se nebude (ukládání hotového filmu už procesor nebrzdí).
def job_turn(jobs: dict, job_id) -> int:
    """Na převod které úlohy se ještě čeká; 0 = tahle je na řadě."""
    sp = (jobs.get(job_id) or {}).get("start_after")
    try:
        run = {int(k): int(v) for k, v in sp["jobs"].items()} if sp else {}
        room = int(sp["slots"]) - int(sp["need"]) if sp else 0
    except (AttributeError, KeyError, TypeError, ValueError):
        return 0
    run = {i: s for i, s in run.items() if i != job_id and i in jobs and not jobs[i].get("enc_done")}
    return min(run, key=lambda i: (jobs[i].get("eta_sec") or 1e9, i)) if run and sum(run.values()) > max(0, room) else 0


def wait_turn(jobs: dict, lock, job_id, cancelled, on_wait=None) -> float:
    """Drží připravenou úlohu, dokud na ni nepřijde řada. on_wait(úloha, na kterou se čeká) při každé změně. → kolik s čekala."""
    t0, told = time.time(), 0
    while True:
        with lock:
            me, after = jobs.get(job_id), job_turn(jobs, job_id)
            if me is not None:
                me["turn"] = after
                me.update({"progress": 100.0, "fps_current": 0.0, "fps_avg": 0.0, "speed_mbps": 0.0, "eta_sec": 0, "transferred_bytes": 0} if after else {"progress": 0.0, "start_after": None})
        if me is None or not after or cancelled():
            return time.time() - t0
        if after != told and on_wait:
            told = after
            on_wait(after)
        time.sleep(1.0)


def mark_encoded(jobs: dict, lock, job_id):
    """Převod úlohy je hotový a opakovat se nebude: připravená úloha může začít."""
    with lock:
        if job_id in jobs:
            jobs[job_id]["enc_done"] = True


def stage_source_shared(orig_s: str, phys_sz: int, job_id, local_temp_dir: str, cancel_fn, on_copy, on_wait=None,
                        space_ok_fn=None, log_fn=None, space_checked: bool = True, copy_fn=None, registry=None):
    """Zkopíruje zdroj na lokální disk – jednou pro všechny souběžné úlohy se stejným zdrojem (D-1).
    Vrátí (cesta ke kopii, záznam); úloha záznam na konci pustí: SHARED_SOURCES.release(záznam, job_id).
    (None, None) = kopírování převzala úloha, pro kterou na disku není místo → čte zdroj ze sdílené složky.
    log_fn(událost, id_vlastníka): "copy" (kopíruje tato úloha), "wait" (čeká na kopii jiné úlohy),
    "ready" (kopie už je hotová), "takeover" (vlastník kopírování nedokončil, kopíruje tato úloha)."""
    reg = registry or SHARED_SOURCES
    cp = copy_fn or copy_path_with_progress
    key = shared_source_key(orig_s, phys_sz)
    name = os.path.basename(str(orig_s).rstrip("\\/")) or "SOURCE"
    told = False
    while True:
        e, owner = reg.acquire(key, job_id, local_temp_dir, name)
        if owner:
            if not space_checked and space_ok_fn is not None and not space_ok_fn():
                reg.mark_failed(e)
                reg.release(e, job_id)
                return None, None
            if log_fn is not None:
                log_fn("copy", job_id)

            def _prog(prog, spd, copied_b, elap_s, now_t, _e=e):
                reg.note_progress(_e, prog, spd, copied_b, elap_s)
                on_copy(prog, spd, copied_b, elap_s, now_t)

            try:
                cp(orig_s, e.path, phys_sz, cancel_fn, _prog)
            except BaseException:
                reg.mark_failed(e)
                reg.release(e, job_id)
                raise
            reg.mark_ready(e)
            return e.path, e
        if e.owner != job_id and not told and log_fn is not None:
            log_fn("ready" if e.state == "ready" else "wait", e.owner)
            told = True
        try:
            done = reg.wait(e, cancel_fn, on_wait)
        except BaseException:
            reg.release(e, job_id)
            raise
        if done:
            return e.path, e
        reg.release(e, job_id)
        space_checked = False
        if log_fn is not None:
            log_fn("takeover", e.owner)


# Kodeky, které HandBrakeCLI zná v --audio-copy-mask (libhb common.c: "copy:<kodek>"). Neznámý název by CLI
# odmítlo („Invalid audio codec in autopassthru copy mask“), proto se vždy filtruje přes tento seznam.
HB_AUDIO_COPY_CODECS = ("truehd", "dtshd", "dts", "eac3", "ac3", "aac", "mp2", "mp3", "flac", "opus", "vorbis", "alac", "pcm")
HB_AUDIO_COPY_MASK_DEFAULT = "truehd,dtshd,dts,eac3,ac3,aac,mp3,flac,opus"   # beze změny od 2.11 (když úloha nic neuvádí)


def audio_copy_mask_from_job(job_node: dict) -> str:
    """Seznam kodeků pro „Auto Passthru“ (--audio-copy-mask) přesně podle úlohy HandBrake.
    Windows GUI: Task.AudioPassthruOptions[].ShortName (zaškrtnuté kodeky v záložce Audio – EncodeTaskFactory z nich
    skládá Audio.CopyMask); libhb JSON: Job.Audio.CopyMask ["copy:ac3", …]. Bez údaje dosavadní výchozí seznam."""
    raw = None
    if isinstance(job_node, dict):
        apo = job_node.get("AudioPassthruOptions")
        if isinstance(apo, list) and apo:
            raw = [(o.get("ShortName") if isinstance(o, dict) else o) for o in apo]
        else:
            a_d = job_node.get("Audio")
            cm = a_d.get("CopyMask") if isinstance(a_d, dict) else None
            if isinstance(cm, list) and cm:
                raw = cm
    out = []
    for c in raw or []:
        if not isinstance(c, str):
            continue
        n = c.strip().lower()
        if n.startswith("copy:"):
            n = n[5:]
        if n in HB_AUDIO_COPY_CODECS and n not in out:
            out.append(n)
    return ",".join(out) if out else HB_AUDIO_COPY_MASK_DEFAULT


def gui_audio_fallback_encoder(job_node: dict) -> str:
    """Záložní zvukový enkodér z Windows GUI úlohy (Task.AudioFallbackEncoder.ShortName); '' když není / je „none“."""
    fb = job_node.get("AudioFallbackEncoder") if isinstance(job_node, dict) else None
    s = str((fb.get("ShortName") if isinstance(fb, dict) else fb) or "").strip()
    return "" if s.lower() in ("none", "null") else s


def _gui_passthru_needs_fallback(track: dict, scanned: dict) -> bool:
    """Windows GUI (EncodeTaskFactory.CreateAudio): pokud zvolený passthru enkodér neumí zdrojový kodek stopy
    ((ScannedTrack.Codec & Encoder.Id) == 0), GUI stopu převede záložním enkodérem. HandBrakeCLI by takovou stopu
    zahodil („Passthru requested and input codec is not the same as output codec … dropping track“)."""
    eo = track.get("Encoder") if isinstance(track, dict) else None
    enc_id = eo.get("Id") if isinstance(eo, dict) else None
    sc_codec = scanned.get("Codec") if isinstance(scanned, dict) else None
    if isinstance(enc_id, bool) or isinstance(sc_codec, bool):
        return False
    if not isinstance(enc_id, int) or not isinstance(sc_codec, int) or enc_id <= 0 or sc_codec <= 0:
        return False
    return (sc_codec & enc_id) == 0


def remap_external_subtitles(job_node: dict, source_path: str) -> list:
    """Titulky ze souboru přidané v editoru Manageru (2.16.0-dev.3): SrtPath je cesta na Manageru, SrtRel cesta vůči
    složce zdroje. Když soubor na SrtPath tento worker nevidí, najde ho podle SrtRel vedle zdroje (síťová cesta zdroje,
    ne místní kopie) a SrtPath přepíše – převodník i kontrola výstupu pak pracují se stejnou cestou.
    Vrací cesty (SrtRel), které se nenašly."""
    subs = job_node.get("SubtitleTracks") if isinstance(job_node, dict) else None
    if not isinstance(subs, list) or not source_path:
        return []
    base = source_path if os.path.isdir(source_path) else os.path.dirname(source_path)
    missing = []
    for t in subs:
        if not isinstance(t, dict):
            continue
        rel = str(t.get("SrtRel") or "").replace("\\", "/").strip()
        if not rel:
            continue
        cur = str(t.get("SrtPath") or "")
        if cur and os.path.isfile(cur):
            continue
        parts = [x for x in rel.split("/") if x not in ("", ".")]
        # „C:…“ uprostřed cesty by na Windows os.path.join přeskočil na jiný disk – dvojtečka v části nikdy (2.16.0-dev.30)
        if not parts or ".." in parts or any(":" in x for x in parts) or rel.startswith("/"):
            missing.append(rel)
            continue
        cand = os.path.normpath(os.path.join(base, *parts))
        if os.path.isfile(cand) and path_is_within(base, cand):
            t["SrtPath"] = cand
        else:
            missing.append(rel)
    return missing


def chapter_names_csv(job_node: dict, sti: dict):
    """Text souboru s názvy kapitol pro HandBrakeCLI (--markers=soubor: řádek = kapitola, „číslo,název“, čárka
    a zpětné lomítko se uvozují zpětným lomítkem), nebo None, když se názvy neliší od zdroje."""
    names = job_node.get("ChapterNames") if isinstance(job_node.get("ChapterNames"), list) else []
    if not names:
        return None
    src = {}
    for c in ((sti or {}).get("Chapters") or []):
        if isinstance(c, dict):
            try:
                src[int(c.get("ChapterNumber") or 0)] = str(c.get("ChapterName") or "")
            except (TypeError, ValueError):
                pass
    rows, differs = [], False
    for c in names:
        if not isinstance(c, dict):
            return None
        try:
            n = int(c.get("ChapterNumber") or 0)
        except (TypeError, ValueError):
            return None
        nm = re.sub(r"[\x00-\x1f\x7f]", " ", str(c.get("ChapterName") or "")).strip()[:200]
        dflt = src.get(n) or f"Chapter {n}"
        if nm and nm != dflt:
            differs = True
        rows.append((n, nm or dflt))
    if not differs:
        return None
    rows.sort()
    return "".join(f"{n},{nm.replace(chr(92), chr(92) * 2).replace(',', chr(92) + ',')}\n" for n, nm in rows)


def manual_size_side(job_node: dict, sti: dict, exp_w, exp_h) -> str:
    """Úloha s vypnutou optimální velikostí (OptimalSize false): "w" = předat šířku, "h" = výšku, "" = nic (rozměr
    dopočítá HandBrake z limitu jako dřív). HandBrakeCLI s -w / -l zachová poměr stran a druhou stranu zaokrouhlí na
    násobek 2 – u anamorfního Žádné se proto zkusí, která strana dá přesně rozměr z úlohy (GUI dopočítá tu, kterou
    uživatel neměnil); u ostatních režimů šířka (libhb odvodí výšku a poměr bodu stejně jako GUI)."""
    if not isinstance(job_node, dict) or job_node.get("OptimalSize") is not False:
        return ""
    try:
        w, h = int(float(exp_w or 0)), int(float(exp_h or 0))
    except (TypeError, ValueError):
        return ""
    if w <= 0 or h <= 0:
        return ""
    if int(job_node.get("Anamorphic") or 0) != 0:
        return "w"
    res = (sti or {}).get("Resolution") or {}
    pv = (sti or {}).get("ParVal") or {}
    c = job_node.get("Cropping") or {}
    try:
        sw, sh = int(res.get("Width") or 0), int(res.get("Height") or 0)
        if int(job_node.get("Rotation") or 0) in (90, 270):
            sw, sh = sh, sw
        cw = sw - int(c.get("Left") or 0) - int(c.get("Right") or 0)
        ch = sh - int(c.get("Top") or 0) - int(c.get("Bottom") or 0)
        par = float(pv.get("Width") or 1) / float(pv.get("Height") or 1)
    except (TypeError, ValueError, ZeroDivisionError):
        return "w"
    if cw <= 0 or ch <= 0 or par <= 0:
        return "w"
    dar = cw * par / ch

    def mod2(v):
        return int(math.floor(v / 2.0 + 0.5) * 2)
    if mod2(w / dar) == h:
        return "w"
    if mod2(h * dar) == w:
        return "h"
    return "w"


def build_hb_cmd_from_windows_json(
    hb_bin,
    job_node,
    orig_source,
    working_dest,
    auto_extract_forced_subs=False,
    skip_audio_indices=None,
    root_item=None,
    eco_mode: bool = False,
    eco_threads: int = 0,
    burn_in_mode: str = "separate",
    dts_hd_mode: str = "keep_both",
    marker_dir=None,
    hb_version=None
):
    """marker_dir (2.16.0-dev.3): složka úlohy pro soubor s názvy kapitol (zapíše se jen, když se názvy liší od zdroje);
    "" = náhled v editoru Manageru (bez zápisu), None = názvy kapitol se nepředávají (chování do 2.16.0-dev.2).
    burn_in_mode (R1, Nastavení → Video): "respect" = titulky s Burn In z HandBrake GUI se vypálí do obrazu,
    "separate" = uloží se jako samostatná stopa (chování do dev.43; i když Manager volbu neposílá).
    dts_hd_mode: "keep_both" = podle HandBrake GUI, "merge" = vynechá nadbytečné DTS jádro, pokud je současně DTS-HD MA.
    hb_version (2.17.0-dev.1): verze HandBrakeCLI, pro kterou se příkaz skládá (náhled v Manageru); jinak se zjistí
    z hb_bin. Úloha s filtrem nebo mixdownem z HandBrake 1.12 a starší HandBrake → HbTooOld."""
    if not isinstance(job_node, dict):
        job_node = {}
    skip_a = set(skip_audio_indices or [])
    r_item = root_item if isinstance(root_item, dict) else {}
    ui_cfg = r_item.get("uiSettings") if isinstance(r_item.get("uiSettings"), dict) else {}
    # HandBrake 1.12 (2.17.0-dev.1): verze spuštěného HandBrake (kontrola výsledku podle ní počítá kanály zvuku),
    # fronta Windows GUI 1.12 (Task.VideoFilters) na pole úlohy, jak je zná zbytek převodníku
    hb_ver = str(hb_version if hb_version is not None else (hb_cli_version(hb_bin) if hb_bin else "") or "")
    if hb_ver:
        _HB_RUN_VER["v"] = hb_ver
        if isinstance(root_item, dict):
            root_item["_hbc_hb"] = hb_ver
    gui_task_video_filters_to_fields(job_node)
    need_112 = job_needs_hb112(job_node, r_item)
    if need_112 and hb_ver and hb_rules_ver(hb_ver) != "1.12":
        raise HbTooOld(need_112, hb_ver)
    lv_json = libhb_json_version(job_node, r_item, hb_ver or None)
    t_meta = r_item.get("Title") if isinstance(r_item.get("Title"), dict) else {}
    s_info = r_item.get("SourceTitleInfo") if isinstance(r_item.get("SourceTitleInfo"), dict) else {}

    src_d = job_node.get("Source") if isinstance(job_node.get("Source"), dict) else {}
    dst_d = job_node.get("Destination") if isinstance(job_node.get("Destination"), dict) else {}
    vid_d = job_node.get("Video") if isinstance(job_node.get("Video"), dict) else {}
    pic_d = job_node.get("Picture") if isinstance(job_node.get("Picture"), dict) else {}
    f_arr = (job_node.get("Filters") or {}).get("FilterList") if isinstance(job_node.get("Filters"), dict) else []

    mux_v = dst_d.get("Mux") if dst_d.get("Mux") is not None else job_node.get("OutputFormat")
    mux_low = str(mux_v or "").strip().lower()
    if mux_v == 0 or mux_low in ("mp4", "av_mp4", "m4v"):
        o_fmt = "av_mp4"
    elif mux_v == 1 or mux_low in ("mov", "av_mov"):
        o_fmt = "av_mov"
    elif mux_v == 3 or "webm" in mux_low:
        o_fmt = "av_webm"
    else:
        o_fmt = "av_mkv"
    cli = [hb_bin, "-v", "--format", o_fmt, "-i", orig_source, "-o", working_dest]

    t_num = job_node.get("Title") if job_node.get("Title") is not None else src_d.get("Title", t_meta.get("Index", 1))
    cli.extend(["-t", str(t_num)])

    ang = job_node.get("Angle") or src_d.get("Angle", 1)
    if int(ang or 1) > 1:
        cli.extend(["--angle", str(ang)])

    is_premux_src = os.path.basename(str(orig_source or "")).lower().startswith("premux_source")
    is_partial_rng, _ = is_job_partial_range(job_node, r_item)

    rng = src_d.get("Range") if isinstance(src_d.get("Range"), dict) else {}
    rt_raw = str(rng.get("Type") or ui_cfg.get("PtoPType") or "chapter").lower()
    pt_m = job_node.get("PointToPointMode")
    if pt_m is None:
        pt_m = 0 if "chap" in rt_raw else (1 if "time" in rt_raw or "sec" in rt_raw else (2 if "frame" in rt_raw else 0))

    p_start = job_node.get("StartPoint") if job_node.get("StartPoint") is not None else (job_node.get("ChapterStart") if job_node.get("ChapterStart") is not None else rng.get("Start"))
    p_end = job_node.get("EndPoint") if job_node.get("EndPoint") is not None else (job_node.get("ChapterEnd") if job_node.get("ChapterEnd") is not None else rng.get("End"))
    if p_start is not None or p_end is not None:
        si = int(float(p_start)) if p_start is not None else None
        ei = int(float(p_end)) if p_end is not None else None
        if pt_m == 0:
            # U celého filmu z Pre-Muxu (1..N) nepředáváme -c, aby rozdíl v počtu kapitol mezi libbluray a mkvmerge neořízl závěr filmu
            if not (is_premux_src and not is_partial_rng):
                if si is not None and ei is not None:
                    cli.extend(["-c", f"{si}-{ei}"])
                elif si is not None:
                    cli.extend(["-c", f"{si}-"])
                elif ei is not None:
                    cli.extend(["-c", f"1-{ei}"])
        elif pt_m == 1:
            is_pts_ticks = (rt_raw == "time") or (ei is not None and ei > 500000) or (si is not None and si > 500000)
            if is_pts_ticks:
                if si is not None:
                    si = int(round(si / 90000.0))
                if ei is not None:
                    ei = int(round(ei / 90000.0))
            if si is not None:
                cli.extend(["--start-at", f"seconds:{max(0, si)}"])
            if ei is not None:
                dur_s = max(1, ei - (si or 0))
                cli.extend(["--stop-at", f"seconds:{dur_s}"])
        elif pt_m == 2:
            if si is not None:
                cli.extend(["--start-at", f"frames:{max(0, si)}"])
            if ei is not None:
                dur_f = max(1, ei - (si or 0))
                cli.extend(["--stop-at", f"frames:{dur_f}"])

    # Filtry libhb JSON podle názvu: čísla HB_FILTER_* se liší podle verze HandBrake, která JSON vytvořila (2.17.0-dev.1;
    # do 2.16 napevno 1.11: 20/21 = ořez a změna velikosti, 11 = VFR, 17/18 = otočení, 26/27 = odstíny šedi, 28/29 = okraje)
    flt_named = libhb_filters_by_name(job_node, lv_json) if isinstance(f_arr, list) else {}
    flt_crop_scale = flt_named.get("crop_scale") or flt_named.get("crop_scale_vt") or {}

    mw = job_node.get("MaxWidth") or pic_d.get("MaxWidth") or ui_cfg.get("PictureWidth") or pic_d.get("Width")
    mh = job_node.get("MaxHeight") or pic_d.get("MaxHeight") or ui_cfg.get("PictureHeight") or pic_d.get("Height")
    exp_w = job_node.get("Width") or flt_crop_scale.get("width")
    exp_h = job_node.get("Height") or flt_crop_scale.get("height")
    # Ruční rozměr (2.16.0-dev.3): optimální velikost vypnutá → HandBrake musí dostat rozměr, jinak by převedl do limitu.
    # Jedna strana stačí (druhou dopočítá podle poměru stran) – vybere se ta, která dá přesně rozměr z úlohy.
    man_side = manual_size_side(job_node, s_info or t_meta, exp_w, exp_h)
    if mw:
        cli.extend(["--maxWidth", str(int(float(mw)))])
    if (man_side == "w") or (not mw and not man_side and exp_w and int(float(exp_w)) > 0):
        cli.extend(["-w", str(int(float(exp_w)))])
    if mh:
        cli.extend(["--maxHeight", str(int(float(mh)))])
    if (man_side == "h") or (not mh and not man_side and exp_h and int(float(exp_h)) > 0):
        cli.extend(["-l", str(int(float(exp_h)))])
    if job_node.get("AllowUpscaling") or ui_cfg.get("PictureAllowUpscaling"):
        cli.append("--allow-upscaling")

    c_val = None
    crp = job_node.get("Cropping") or job_node.get("Crop") or pic_d.get("Crop")
    if isinstance(crp, dict):
        c_val = f"{int(crp.get('Top', 0))}:{int(crp.get('Bottom', 0))}:{int(crp.get('Left', 0))}:{int(crp.get('Right', 0))}"
    elif isinstance(crp, list) and len(crp) >= 4:
        c_val = f"{int(crp[0])}:{int(crp[1])}:{int(crp[2])}:{int(crp[3])}"
    elif flt_crop_scale and any(k in flt_crop_scale for k in ("crop-top", "crop-bottom", "crop-left", "crop-right", "top", "bottom", "left", "right")):
        ct = int(flt_crop_scale.get("crop-top") if "crop-top" in flt_crop_scale else flt_crop_scale.get("top", 0))
        cb = int(flt_crop_scale.get("crop-bottom") if "crop-bottom" in flt_crop_scale else flt_crop_scale.get("bottom", 0))
        cl = int(flt_crop_scale.get("crop-left") if "crop-left" in flt_crop_scale else flt_crop_scale.get("left", 0))
        cr = int(flt_crop_scale.get("crop-right") if "crop-right" in flt_crop_scale else flt_crop_scale.get("right", 0))
        c_val = f"{ct}:{cb}:{cl}:{cr}"
    elif isinstance(f_arr, list):
        for flt in f_arr:
            if isinstance(flt, dict) and isinstance(flt.get("Settings"), dict) and flt.get("ID") is None:
                st = flt["Settings"]
                if any(k in st for k in ("crop-top", "crop-bottom", "crop-left", "crop-right")):
                    c_val = f"{int(st.get('crop-top', 0))}:{int(st.get('crop-bottom', 0))}:{int(st.get('crop-left', 0))}:{int(st.get('crop-right', 0))}"
                    break
    if not c_val and ui_cfg and any(k in ui_cfg for k in ("PictureTopCrop", "PictureBottomCrop", "PictureLeftCrop", "PictureRightCrop")):
        c_val = f"{int(float(ui_cfg.get('PictureTopCrop', 0)))}:{int(float(ui_cfg.get('PictureBottomCrop', 0)))}:{int(float(ui_cfg.get('PictureLeftCrop', 0)))}:{int(float(ui_cfg.get('PictureRightCrop', 0)))}"
    if not c_val and isinstance(t_meta.get("Crop"), list) and len(t_meta["Crop"]) >= 4:
        tc = t_meta["Crop"]
        c_val = f"{int(tc[0])}:{int(tc[1])}:{int(tc[2])}:{int(tc[3])}"
    if c_val:
        cli.extend(["--crop", c_val])

    anam = job_node.get("Anamorphic", pic_d.get("AnamorphicMode", ui_cfg.get("PicturePAR", 4)))
    if anam == 0 or str(anam).lower() in ("none", "off"):
        cli.append("--non-anamorphic")
    elif anam == 2 or str(anam).lower() == "loose":
        cli.append("--loose-anamorphic")
    elif anam == 3 or str(anam).lower() == "custom":
        cli.append("--custom-anamorphic")
        disp_w = job_node.get("DisplayWidth") or ui_cfg.get("PictureForceWidth")
        if disp_w and int(float(disp_w)) > 0:
            cli.extend(["--display-width", str(int(float(disp_w)))])
        pax, pay = job_node.get("PixelAspectX"), job_node.get("PixelAspectY")
        if pax and pay and int(pax) > 0 and int(pay) > 0:
            cli.extend(["--pixel-aspect", f"{int(pax)}:{int(pay)}"])
        if job_node.get("KeepDisplayAspect"):
            cli.append("--keep-display-aspect")
    else:
        cli.append("--auto-anamorphic")

    flt_rot = flt_named.get("rotate") or flt_named.get("rotate_vt") or {}
    rot_a = int(job_node.get("Rotation") or ui_cfg.get("rotate") or flt_rot.get("angle") or 0)
    hf_v = 1 if (job_node.get("FlipVideo") or ui_cfg.get("hflip") or flt_rot.get("hflip")) else 0
    if rot_a != 0 or hf_v != 0:
        cli.append(f"--rotate=angle={rot_a}:hflip={hf_v}")

    pad_o = job_node.get("Padding")
    flt_pad = flt_named.get("pad") or flt_named.get("pad_vt") or {}
    if isinstance(pad_o, dict) and pad_o.get("Mode", 0) != 0:
        pt, pb, pl, pr = int(pad_o.get("Y", 0)), int(pad_o.get("Bottom", 0)), int(pad_o.get("X", 0)), int(pad_o.get("Right", 0))
        pc = str(pad_o.get("Color") or "black")
        if pt or pb or pl or pr:
            cli.append(f"--pad=top={pt}:bottom={pb}:left={pl}:right={pr}:color={pc}")
    elif ui_cfg and str(ui_cfg.get("PicturePadMode") or "none").lower() != "none":
        pt, pb = int(float(ui_cfg.get("PicturePadTop", 0))), int(float(ui_cfg.get("PicturePadBottom", 0)))
        pl, pr = int(float(ui_cfg.get("PicturePadLeft", 0))), int(float(ui_cfg.get("PicturePadRight", 0)))
        pc = str(ui_cfg.get("PicturePadColor") or "black")
        if pt or pb or pl or pr:
            cli.append(f"--pad=top={pt}:bottom={pb}:left={pl}:right={pr}:color={pc}")
    elif flt_pad:
        pt, pb = int(flt_pad.get("top", 0)), int(flt_pad.get("bottom", 0))
        pl, pr = int(flt_pad.get("left", 0)), int(flt_pad.get("right", 0))
        pc = str(flt_pad.get("color") or "black")
        if pt or pb or pl or pr:
            cli.append(f"--pad=top={pt}:bottom={pb}:left={pl}:right={pr}:color={pc}")

    dst_opts = dst_d.get("Options") if isinstance(dst_d.get("Options"), dict) else {}
    if job_node.get("Optimize") or dst_opts.get("Optimize") or (dst_d.get("Mp4Options") or {}).get("Mp4Optimize"):
        cli.append("-O")
    if job_node.get("IPod5GSupport") or dst_opts.get("IpodAtom"):
        cli.append("--ipod-atom")
    if job_node.get("AlignAVStart") or dst_d.get("AlignAVStart") or dst_opts.get("AlignAVStart") or ui_cfg.get("AlignAVStart"):
        cli.append("--align-av")
    if job_node.get("InlineParameterSets") or dst_d.get("InlineParameterSets"):
        cli.append("--inline-parameter-sets")
    if job_node.get("PassthruMetadataEnabled") is False or ui_cfg.get("MetadataPassthru") is False:
        cli.append("--no-metadata")

    ve_o = job_node.get("VideoEncoder") or vid_d.get("Encoder") or ui_cfg.get("VideoEncoder")
    # Windows GUI má {ShortName, DisplayName}; bez ShortName se použije zobrazovaný název – HandBrakeCLI přijme oba
    # (hb_video_encoder_get_from_name). Dřív by chybějící ShortName znamenal výchozí kodér HandBrake (tichá záměna).
    ve_s = (ve_o.get("ShortName") or ve_o.get("DisplayName") or ve_o.get("Name")) if isinstance(ve_o, dict) else ve_o
    if ve_s:
        cli.extend(["-e", str(ve_s)])

    vp_o = job_node.get("VideoPreset") or vid_d.get("Preset") or ui_cfg.get("VideoPreset")
    vp_s = vp_o.get("ShortName") if isinstance(vp_o, dict) else vp_o
    if not vp_s and ve_s:
        # Kodér AMD bez předvolby (2.15.0-dev.16): HandBrake 1.11.x by při startu kodéru spadl (0xC0000005) –
        # doplní se předvolba, kterou použije HandBrake s opravou (VCE_DEFAULT_PRESET). Ostatní kodéry beze změny.
        vp_s = vce_default_preset(ve_s)
    if vp_s:
        cli.extend(["--encoder-preset", str(vp_s)])

    vpr_o = job_node.get("VideoProfile") or vid_d.get("Profile") or ui_cfg.get("VideoProfile")
    vpr_s = vpr_o.get("ShortName") if isinstance(vpr_o, dict) else vpr_o
    if vpr_s and str(vpr_s).lower() != "auto":
        cli.extend(["--encoder-profile", str(vpr_s)])

    vl_o = job_node.get("VideoLevel") or vid_d.get("Level") or ui_cfg.get("VideoLevel")
    vl_s = vl_o.get("ShortName") if isinstance(vl_o, dict) else vl_o
    if vl_s and str(vl_s).lower() != "auto":
        cli.extend(["--encoder-level", str(vl_s)])

    vt_arr = job_node.get("VideoTunes") or ([vid_d.get("Tune")] if vid_d.get("Tune") else [])
    if vt_arr:
        t_ns = [t.get("ShortName") if isinstance(t, dict) else str(t) for t in vt_arr if t]
        t_ns = [t for t in t_ns if t and t.lower() != "none"]
        if t_ns:
            cli.extend(["--encoder-tune", ",".join(t_ns)])

    qv = job_node.get("Quality") if job_node.get("Quality") is not None else vid_d.get("Quality")
    if qv is not None and job_node.get("VideoEncodeRateType", 2) == 2 and not vid_d.get("Bitrate"):
        qf = float(qv)
        cli.extend(["-q", str(int(qf) if qf.is_integer() else qf)])
    else:
        vbr = job_node.get("VideoBitrate") or vid_d.get("Bitrate")
        if vbr:
            cli.extend(["-b", str(vbr)])
        if job_node.get("MultiPass") or vid_d.get("MultiPass") or job_node.get("TwoPass") or vid_d.get("TwoPass"):
            cli.append("--multi-pass")
        if job_node.get("TurboAnalysisPass") or vid_d.get("Turbo"):
            cli.append("--turbo")

    flt_vfr = flt_named.get("vfr") or {}
    fm = job_node.get("FramerateMode")
    if fm is None:
        if "mode" in flt_vfr:
            # libhb VFR filter: mode 1 = CFR, mode 2 = PFR, mode 0 = VFR
            _m = int(flt_vfr.get("mode", 0))
            fm = 0 if _m == 1 else (1 if _m == 2 else 2)
        else:
            uf = str(ui_cfg.get("VideoFramerateMode") or "vfr").lower()
            fm = 0 if uf == "cfr" else (1 if uf == "pfr" else 2)
    if fm == 0 or vid_d.get("CFR"):
        cli.append("--cfr")
    elif fm == 1:
        cli.append("--pfr")
    elif fm == 2:
        cli.append("--vfr")

    fr = job_node.get("Framerate")
    if not fr and flt_vfr.get("rate"):
        try:
            _rate = float(flt_vfr["rate"])
            # libhb VFR filter ukládá rate = 27000000 / fps
            if _rate > 1000:
                fr = round(27000000.0 / _rate, 3)
            elif _rate > 0:
                fr = _rate
        except Exception:
            pass
    if not fr and ui_cfg.get("VideoFramerate") and str(ui_cfg.get("VideoFramerate")).lower() not in ("auto", "same as source", ""):
        fr = ui_cfg.get("VideoFramerate")
    if fr:
        try:
            fr_f = float(fr)
            if fr_f > 0:
                cli.extend(["-r", str(int(fr_f) if fr_f.is_integer() else fr_f)])
        except Exception:
            pass

    crng = job_node.get("VideoColourRange") or vid_d.get("ColorRange")
    if crng == 1 or str(ui_cfg.get("VideoColorRange") or "").lower() == "limited":
        cli.append("--color-range=limited")
    elif crng == 2 or str(ui_cfg.get("VideoColorRange") or "").lower() == "full":
        cli.append("--color-range=full")

    # HDR dynamická metadata (HDR10+ / Dolby Vision) – stejně jako desktopový HandBrake 1.11:
    # • Windows GUI (Task.PasshtruHDRDynamicMetadata): hodnotu z fronty do enkodéru vůbec nepředává
    #   (EncodeTaskFactory.CreateVideo ji nepoužije) -> GUI vždy zachová vše, co zdroj má. Stejně se chová CLI
    #   bez přepínače, proto nic nepřidáváme ("none" CLI nezná a bere jako "all"; 0 by naopak HDR10+/DV zahodila).
    # • libhb JSON (Job.Video.PasshtruHDRDynamicMetadata, bitová maska 0/2/4/6, -1 = výchozí) libhb respektuje -> přeložit.
    # • úloha z Přípravy a editoru HB Clusteru (2.16.0-dev.29): volbu z editoru nese blok HBCluster ("hdr", stejná maska) –
    #   úloha z GUI ho má, jen když volbu někdo změnil v editoru HB Clusteru (job_editor.hdr_mark)
    hdr_dyn = vid_d.get("PasshtruHDRDynamicMetadata")
    if hdr_dyn is None and isinstance(r_item.get("HBCluster"), dict):
        hdr_dyn = r_item["HBCluster"].get("hdr")
    if isinstance(hdr_dyn, (int, float)) and not isinstance(hdr_dyn, bool) and int(hdr_dyn) >= 0:
        hdr_i = int(hdr_dyn)
        if hdr_i == 0:
            cli.append("--no-hdr-dynamic-metadata")
        elif hdr_i == 2:
            cli.append("--hdr-dynamic-metadata=hdr10plus")
        elif hdr_i == 4:
            cli.append("--hdr-dynamic-metadata=dolbyvision")
        # 6 (vše) = výchozí chování CLI

    if job_node.get("Grayscale") or vid_d.get("Grayscale") or ui_cfg.get("VideoGrayScale") or ("grayscale" in flt_named) or ("grayscale_vt" in flt_named):
        cli.append("--grayscale")

    ex_a = job_node.get("ExtraAdvancedArguments") or job_node.get("AdvancedEncoderOptions") or vid_d.get("Options") or ui_cfg.get("VideoOptionExtra") or ""
    ex_a_str = str(ex_a).strip()
    if eco_mode and ve_s and ("x265" in str(ve_s).lower() or "hevc" in str(ve_s).lower()):
        if "pools=" not in ex_a_str.lower():
            t_cnt = int(eco_threads) if (eco_threads and int(eco_threads) > 0) else max(1, (os.cpu_count() or 4) - 2)
            ex_a_str = f"{ex_a_str}:pools={t_cnt}" if ex_a_str else f"pools={t_cnt}"
    # Kodéry grafiky (2.14) – stejně jako Windows HandBrake GUI při převodu (EncodeTaskFactory.CreateVideo, HandBrake 1.11.2).
    # GUI přidává podle svých předvoleb (Preferences → Video) věci, které do exportované fronty NEUKLÁDÁ:
    #  • Intel QSV: „lowpower=1“ (Enable Low Power QuickSync, výchozí zapnuto; vypnuto = „lowpower=0“), jen když si
    #    úloha lowpower nenastavuje sama. Nepodporovanou volbu libhb jen zaloguje (qsv_common.c), takže je to bezpečné.
    #  • dekódování na grafice: QSV úloha -> QSV dekodér (QSV | FORCE_HW), NVENC úloha -> NVDEC. CLI --enable-hw-decoding
    #    přidá i FORCE_HW: když nejde celá cesta na grafice, GUI dekóduje procesorem a CLI grafikou – výsledek dekódování
    #    je stejný, liší se jen zátěž. Když dekodér nejde spustit, libhb pokračuje dekódováním na procesoru (work.c).
    #    Pro úlohy na procesoru se nic nepřidává (výchozí GUI: „Also use QuickSync decoding when not using…“ vypnuto).
    # Volby posílá Manager v úloze (HBClusterHW: hw_decode, qsv_low_power; Nastavení → Zpracování videa). Fronta ve
    # formátu libhb (Job.Video – export pro CLI) už obsahuje přesně to, co GUI předalo libhb -> bere se z ní.
    hw_opts = r_item.get("HBClusterHW") if isinstance(r_item.get("HBClusterHW"), dict) else {}
    ve_low = str(ve_s or "").lower()
    # AVX-512 (2.20.0-dev.9): x265 ho sám nezapne. Manager ho posílá workeru, kterému podle testu rychlosti pomáhá; obraz je stejný.
    if hw_opts.get("x265_asm") == "avx512" and "x265" in ve_low and not re.search(r"(^|:)\s*(no-)?asm\b", ex_a_str.lower()):
        ex_a_str = f"{ex_a_str}:{BENCH_ASM}" if ex_a_str else BENCH_ASM
    is_qsv_enc = "qsv" in ve_low
    is_nvenc_enc = "nvenc" in ve_low
    gui_task = "VideoEncoder" in job_node
    if gui_task and is_qsv_enc and "lowpower" not in ex_a_str:
        lp_val = "1" if hw_opts.get("qsv_low_power", True) else "0"
        ex_a_str = f"{ex_a_str}:lowpower={lp_val}" if ex_a_str else f"lowpower={lp_val}"
    hw_dec = ""
    if gui_task:
        if hw_opts.get("hw_decode", True):
            hw_dec = "qsv" if is_qsv_enc else ("nvdec" if is_nvenc_enc else "")
    elif is_qsv_enc or is_nvenc_enc:
        try:
            hd_i = int(vid_d.get("HardwareDecode") or 0)
        except (TypeError, ValueError):
            hd_i = 0
        hw_dec = "qsv" if (hd_i & 0x02) else ("nvdec" if (hd_i & 0x04) else "")
    if hw_dec:
        cli.extend(["--enable-hw-decoding", hw_dec])

    if ex_a_str:
        cli.extend(["--encopts", ex_a_str])

    cdet = job_node.get("CombDetect", 0)
    ucmb = str(ui_cfg.get("PictureCombDetectPreset") or "off").lower()
    if cdet != 0 or ucmb not in ("off", "none", "0", ""):
        ccmb = str(job_node.get("CustomCombDetect") or ui_cfg.get("PictureCombDetectCustom") or "").strip()
        if (cdet == 1 or ucmb == "custom") and ccmb:
            cli.append(f"--comb-detect={ccmb}")
        elif cdet == 3:
            cli.append("--comb-detect=permissive")
        elif cdet == 4:
            cli.append("--comb-detect=fast")
        elif ucmb not in ("off", "none", "0", "", "default", "custom"):
            cli.append(f"--comb-detect={ucmb}")
        else:
            cli.append("--comb-detect")

    dint = job_node.get("DeinterlaceFilter", 0)
    udint = str(ui_cfg.get("PictureDeinterlaceFilter") or "off").lower()
    dint_p = job_node.get("DeinterlacePreset", {}).get("ShortName", "") if isinstance(job_node.get("DeinterlacePreset"), dict) else str(ui_cfg.get("PictureDeinterlacePreset") or "")
    dint_c = str(job_node.get("CustomDeinterlaceSettings") or ui_cfg.get("PictureDeinterlaceCustom") or "").strip()
    dint_arg = dint_c if (str(dint_p).lower() == "custom" and dint_c) else (str(dint_p).strip() if str(dint_p).strip().lower() not in ("", "default", "off", "custom") else "")
    if dint == 2 or udint == "decomb":
        cli.append(f"--decomb={dint_arg}" if dint_arg else "--decomb")
    elif dint == 3 or udint == "bwdif":
        cli.append(f"--bwdif={dint_arg}" if dint_arg else "--bwdif")
    elif dint == 1 or udint in ("yadif", "deinterlace"):
        cli.append(f"--deinterlace={dint_arg}" if dint_arg else "--deinterlace")

    dtel = job_node.get("Detelecine", 0)
    udtel = str(ui_cfg.get("PictureDetelecine") or "off").lower()
    if dtel != 0 or udtel not in ("off", "none", "0", ""):
        cdtel = str(job_node.get("CustomDetelecine") or ui_cfg.get("PictureDetelecineCustom") or "").strip()
        if (dtel == 1 or udtel == "custom") and cdtel:
            cli.append(f"--detelecine={cdtel}")
        else:
            cli.append("--detelecine")

    dns = job_node.get("Denoise", 0)
    udns = str(ui_cfg.get("PictureDenoiseFilter") or "off").lower()
    dn_p = job_node.get("DenoisePreset", {}).get("ShortName", "") if isinstance(job_node.get("DenoisePreset"), dict) else str(ui_cfg.get("PictureDenoisePreset") or "")
    dn_t = job_node.get("DenoiseTune", {}).get("ShortName", "") if isinstance(job_node.get("DenoiseTune"), dict) else str(ui_cfg.get("PictureDenoiseTune") or "")
    dn_c = str(job_node.get("CustomDenoise") or ui_cfg.get("PictureDenoiseCustom") or "").strip()
    is_dn_c = bool(str(dn_p).lower() == "custom" and dn_c)
    dn_val = dn_c if is_dn_c else ("" if str(dn_p).lower() == "custom" else str(dn_p).strip())
    if dns == 1 or udns == "hqdn3d":
        cli.append(f"--hqdn3d={dn_val}" if dn_val else "--hqdn3d")
    elif dns == 2 or udns == "nlmeans":
        cli.append(f"--nlmeans={dn_val}" if dn_val else "--nlmeans")
        if not is_dn_c and dn_t and dn_t.lower() != "none":
            cli.extend(["--nlmeans-tune", dn_t])
    elif dns == DN_BM3D or udns == "bm3d":
        # BM3D (HandBrake 1.12, 2.17.0-dev.1): fronta Windows GUI 1.12 (Denoise = 3 z Task.VideoFilters), preset 1.12
        cli.append(f"--bm3d={dn_val}" if dn_val else "--bm3d")
    ubm = str(ui_cfg.get("PictureBM3DPreset") or "").strip().lower()
    if ubm and ubm != "off" and not (dns == DN_BM3D or udns == "bm3d"):
        # preset HandBrake 1.12 může mít BM3D i samostatně (libhb preset.c: PictureBM3DPreset vedle PictureDenoiseFilter)
        ubc = str(ui_cfg.get("PictureBM3DCustom") or "").strip()
        cli.append(f"--bm3d={ubc}" if (ubm == "custom" and ubc) else (f"--bm3d={ubm}" if ubm not in ("default", "custom") else "--bm3d"))

    # Deband (HandBrake 1.12, 2.17.0-dev.1): DebandPreset / CustomDeband (z fronty GUI 1.12 nebo presetu), uiSettings
    dbd = _gui_key(job_node.get("DebandPreset")) if job_node.get("DebandPreset") is not None else str(ui_cfg.get("PictureDebandPreset") or "off").strip().lower()
    if dbd and dbd not in ("off", "none", "0"):
        cdbd = str(job_node.get("CustomDeband") or ui_cfg.get("PictureDebandCustom") or "").strip()
        cli.append(f"--deband={cdbd}" if (dbd == "custom" and cdbd) else (f"--deband={dbd}" if dbd not in ("default", "custom") else "--deband"))

    csm = job_node.get("ChromaSmooth", {}).get("Key", "off") if isinstance(job_node.get("ChromaSmooth"), dict) else str(ui_cfg.get("PictureChromaSmoothPreset") or "off")
    if csm and csm.lower() not in ("off", "none", "0"):
        ccsm = str(job_node.get("CustomChromaSmooth") or ui_cfg.get("PictureChromaSmoothCustom") or "").strip()
        is_csm_c = bool(csm.lower() == "custom" and ccsm)
        csm_val = ccsm if is_csm_c else ("" if csm.lower() == "custom" else csm)
        if csm_val:
            cli.append(f"--chroma-smooth={csm_val}")
            if not is_csm_c:
                cst = job_node.get("ChromaSmoothTune", {}).get("Key", "") if isinstance(job_node.get("ChromaSmoothTune"), dict) else str(ui_cfg.get("PictureChromaSmoothTune") or "")
                if cst and cst.lower() not in ("none", ""):
                    cli.extend(["--chroma-smooth-tune", cst])

    shp = job_node.get("Sharpen", 0)
    ushp = str(ui_cfg.get("PictureSharpenFilter") or "off").lower()
    sh_p = job_node.get("SharpenPreset", {}).get("Key", "") if isinstance(job_node.get("SharpenPreset"), dict) else str(ui_cfg.get("PictureSharpenPreset") or "")
    sh_t = job_node.get("SharpenTune", {}).get("Key", "") if isinstance(job_node.get("SharpenTune"), dict) else str(ui_cfg.get("PictureSharpenTune") or "")
    sh_c = str(job_node.get("SharpenCustom") or ui_cfg.get("PictureSharpenCustom") or "").strip()
    is_sh_c = bool(str(sh_p).lower() == "custom" and sh_c)
    sh_val = sh_c if is_sh_c else ("" if str(sh_p).lower() == "custom" else str(sh_p).strip())
    if shp == 1 or ushp == "unsharp":
        cli.append(f"--unsharp={sh_val}" if sh_val else "--unsharp")
        if not is_sh_c and sh_t and sh_t.lower() != "none":
            cli.extend(["--unsharp-tune", sh_t])
    elif shp == 2 or ushp == "lapsharp":
        cli.append(f"--lapsharp={sh_val}" if sh_val else "--lapsharp")
        if not is_sh_c and sh_t and sh_t.lower() != "none":
            cli.extend(["--lapsharp-tune", sh_t])

    dbl = job_node.get("DeblockPreset", {}).get("Key", "off") if isinstance(job_node.get("DeblockPreset"), dict) else str(ui_cfg.get("PictureDeblockPreset") or "off")
    if dbl and dbl.lower() not in ("off", "none", "0"):
        cdbl = job_node.get("CustomDeblock") or ui_cfg.get("PictureDeblockCustom") or ""
        is_cdbl = bool(dbl.lower() == "custom" and cdbl)
        cli.append(f"--deblock={cdbl if is_cdbl else dbl}")
        if not is_cdbl:
            # R2: velikost bloku z GUI (Small 4x4 / Medium 8x8 / Large 16x16); u vlastního řetězce je v něm
            dbt = job_node.get("DeblockTune", {}).get("Key", "") if isinstance(job_node.get("DeblockTune"), dict) else str(ui_cfg.get("PictureDeblockTune") or "")
            if str(dbt).strip().lower() in ("small", "medium", "large"):
                cli.append(f"--deblock-tune={str(dbt).strip().lower()}")

    csp = job_node.get("Colourspace", {}).get("Key", "off") if isinstance(job_node.get("Colourspace"), dict) else str(ui_cfg.get("PictureColorspacePreset") or "off")
    if csp and csp.lower() not in ("off", "none", "0"):
        ccsp = job_node.get("CustomColourspace") or ui_cfg.get("PictureColorspaceCustom") or ""
        cli.append(f"--colorspace={ccsp if (csp.lower() == 'custom' and ccsp) else csp}")

    if not gui_task and not ui_cfg and flt_named:
        # libhb JSON bez nastavení GUI (export fronty pro CLI, 2.17.0-dev.1): filtry přesně podle FilterList – vlastní
        # nastavení „klíč=hodnota:…“ je totéž, co z nich libhb udělá. Do 2.16 se z tohoto tvaru bral jen ořez, změna
        # velikosti, otočení, okraje, VFR a odstíny šedi – ostatní filtry se ztratily.
        for name, opt in LIBHB_FILTER_CLI.items():
            if name in flt_named:
                txt = filter_settings_text(flt_named[name])
                cli.append(f"{opt}={txt}" if txt else opt)

    sibling_fp = _resolve_sibling_tool(hb_bin, ("ffprobe.exe", "ffprobe") if os.name == "nt" else ("ffprobe", "ffprobe.exe"))
    premux_audio, premux_subs = probe_premux_streams_info(orig_source, ffprobe_bin=sibling_fp or None) if is_premux_src else ([], [])

    a_tr, a_en, a_mx, a_br, a_aq, a_nm, a_sr, a_gn, a_dr = [], [], [], [], [], [], [], [], []
    out_a_src = []                 # číslo zdrojové stopy každé stopy výstupu – příznaky (mark_audio_flags)
    a_out = []                     # zvuk výstupu v pořadí: řádek úlohy, stopa zdroje, enkodér, název (SourceAudio, 2.19.0-dev.5)
    a_fl = []                      # zvukové filtry výstupních stop (HandBrake 1.12, 2.17.0-dev.1)
    ordered_audio_titles = []
    seen_premux_passthru = set()
    used_premux_audio_modes = set()
    # Mixdown z libhb JSON je číslo HB_AMIXDOWN_* – podle verze HandBrake, která JSON vytvořila (hb_mixdown_cli)
    t_alist = t_meta.get("AudioList") or s_info.get("AudioTracks") or []
    src_audio_ord_map = _build_source_audio_ord_map(t_alist)

    r_alist = job_node.get("AudioTracks")
    is_libhb_a = not isinstance(r_alist, list)
    if is_libhb_a:
        r_alist = (job_node.get("Audio") or {}).get("AudioList") if isinstance(job_node.get("Audio"), dict) else []

    merge_dts = str(dts_hd_mode or "keep_both").strip().lower() == "merge"
    redundant_dts_idxs = find_redundant_dts_core_indices(job_node, r_item) if merge_dts else set()
    gui_fb_enc = gui_audio_fallback_encoder(job_node)

    for idx, t in enumerate(r_alist or []):
        if not isinstance(t, dict) or idx in redundant_dts_idxs:
            continue
        # komentář a zvukový popis, které Příprava poznala podle zvuku (2.20.0-dev.3) – zdroj na to příznak nemá
        rl_flag = {"commentary": "comment", "ad": "visual_impaired"}.get(str((t["HBC"] if isinstance(t.get("HBC"), dict) else {}).get("rl") or ""), "")
        sc = t.get("ScannedTrack") or t.get("SourceTrack") or {}
        tr = t.get("Track")
        if tr is not None and is_libhb_a and "ScannedTrack" not in t and "SourceTrack" not in t:
            s_tr = int(tr) + 1
            if 0 <= int(tr) < len(t_alist) and isinstance(t_alist[int(tr)], dict):
                sc = t_alist[int(tr)]
        else:
            s_tr = int(tr or sc.get("TrackNumber") or 1)

        eo = t.get("Encoder")
        es = str(eo.get("ShortName", "copy") if isinstance(eo, dict) else (eo if eo else "copy")).strip()
        is_p = ("pass" in es.lower() or "copy" in es.lower())
        forced_ac3_from_premux = False
        exp_kbps_hint = 0
        exp_ch_hint = 0

        if is_premux_src and premux_audio and isinstance(sc, dict):
            sc_desc = str(sc.get("Description") or sc.get("Name") or t.get("Name") or "")
            sc_lang = str(sc.get("LanguageCode") or sc.get("Language") or "")
            exp_lang = _norm_lang_group(sc_lang, sc_desc)
            exp_src_fam = _norm_codec_family(sc.get("Codec") or sc.get("Format") or "", sc_desc)
            exp_out_fam = _passthru_target_family(es, exp_src_fam) if is_p else _norm_codec_family(es, "")
            m_kb = re.search(r"(\d+)\s*kbps", sc_desc, re.IGNORECASE)
            exp_kbps_hint = int(m_kb.group(1)) if m_kb else 0
            exp_ch_hint = 6 if "5.1" in sc_desc else (8 if "7.1" in sc_desc else (2 if ("2.0" in sc_desc or "stereo" in sc_desc.lower()) else (5 if "5.0" in sc_desc else 0)))
            exp_spec_ord = src_audio_ord_map.get(int(s_tr), -1)

            matched_a, force_ac3 = match_premux_audio_stream(
                exp_lang, exp_src_fam, exp_out_fam, is_p, exp_ch_hint, exp_kbps_hint, int(s_tr), premux_audio, used_premux_audio_modes,
                exp_spec_ord=exp_spec_ord
            )
            if matched_a:
                s_tr = matched_a["hb_track"]
                if force_ac3:
                    es = "ac3"
                    is_p = False
                    forced_ac3_from_premux = True
                elif is_p:
                    mfam = matched_a["family"]
                    if exp_out_fam == "dts" and mfam == "dtshd":
                        es = "copy:dts"
                    elif mfam in ("truehd", "dtshd", "dts", "ac3", "eac3", "flac", "aac", "mp3", "opus"):
                        es = f"copy:{mfam}"
                    else:
                        es = "copy"
                used_premux_audio_modes.add((s_tr, exp_out_fam or exp_src_fam or ("passthru" if is_p else "encode")))

        if is_p and not is_libhb_a and not is_premux_src and gui_fb_enc and _gui_passthru_needs_fallback(t, sc):
            # stejně jako Windows GUI: nepodporovaný passthru -> záložní enkodér (CLI by stopu zahodil a posunul pořadí stop)
            es = gui_fb_enc
            is_p = ("pass" in es.lower() or "copy" in es.lower())

        # Název stopy přesně podle fronty HandBrake, jako by převáděl HandBrake GUI (2.15.0-dev.20). Od 2.10.1 se bral vždy
        # název stopy ze zdroje a název zadaný v GUI se ztratil. Seznam ordered_audio_titles drží přesné názvy pro mkvpropedit.
        tn = job_audio_track_name(t)

        pm_key = (int(s_tr), es.lower()) if (is_premux_src and is_p) else None
        if idx in skip_a:
            ordered_audio_titles.append(tn)
            out_a_src.append((int(s_tr), sc, rl_flag))
            a_out.append({"i": idx, "n": int(s_tr), "e": es, "name": tn, "sc": sc})
            seen_premux_passthru.add(pm_key)
            continue

        if pm_key:
            if pm_key in seen_premux_passthru:
                continue
            seen_premux_passthru.add(pm_key)

        a_tr.append(str(s_tr))
        a_en.append(str(es))

        mx = t.get("MixDown") or t.get("Mixdown")
        if is_p:
            mxs = "auto"
        elif forced_ac3_from_premux:
            mxs = "stereo" if exp_ch_hint == 2 else "5point1"
        else:
            mxs = hb_mixdown_cli(mx, lv_json if is_libhb_a else "1.11")
            if not mxs:
                raw_mx = mx.get("ShortName") if isinstance(mx, dict) else mx
                raw_s = str(raw_mx or "").strip()
                # neznámý název nechat HandBrake (odmítne ho s chybou); automatický / „none“ = výchozí
                mxs = raw_s if (raw_s and raw_s.lower() not in ("none", "auto") and not raw_s.lstrip("-").isdigit()) else "auto"
        a_mx.append(mxs)
        a_fl.append([] if (is_p or forced_ac3_from_premux) else
                    (compact_audio_filters(t.get("AudioFilters")) or (libhb_audio_filters(t) if is_libhb_a else [])))

        br = t.get("Bitrate")
        aq_v = t.get("Quality")
        ert = t.get("EncoderRateType")
        if isinstance(ert, int) and not isinstance(ert, bool):
            # Windows GUI (EncodeTaskFactory): 0 = Bitrate -> jen bitrate, 1 = Quality -> jen kvalita
            use_aq = (not is_p) and (not forced_ac3_from_premux) and ert == 1
        else:
            use_aq = (not is_p) and (not forced_ac3_from_premux) and (aq_v is not None and float(aq_v) >= 0 and (br is None or int(br) <= 0))
        if is_p:
            a_br.append("auto")
            a_aq.append("")
        elif forced_ac3_from_premux:
            a_br.append(str(exp_kbps_hint if exp_kbps_hint > 0 else 640))
            a_aq.append("")
        elif use_aq and aq_v is not None:
            aq_f = float(aq_v)
            a_br.append("auto")
            a_aq.append(str(int(aq_f) if aq_f.is_integer() else aq_f))
        else:
            a_br.append("auto" if (br is not None and int(br) <= 0) else (str(br) if br else "auto"))
            a_aq.append("")

        srv = t.get("SampleRate") or t.get("Samplerate") or 0
        if is_p or not srv or str(srv) == "0":
            a_sr.append("auto")
        else:
            try:
                sr_f = float(srv)
                # hb_audio_samplerate_get_from_name odmítá "48.0" (-1), ale bere "48" i "48000"
                a_sr.append("auto" if sr_f <= 0 else str(int(sr_f) if sr_f.is_integer() else sr_f))
            except Exception:
                a_sr.append(str(srv))
        gv = float(t.get("Gain") or 0.0)
        a_gn.append("0" if (is_p or gv == 0.0) else str(gv))
        dv = float(t.get("DRC") or 0.0)
        a_dr.append("0" if (is_p or dv == 0.0) else str(dv))

        a_nm.append(hb_cli_list_item(tn))
        ordered_audio_titles.append(tn)
        out_a_src.append((int(s_tr), sc, rl_flag))
        a_out.append({"i": idx, "n": int(s_tr), "e": es, "name": tn, "sc": sc})

    if isinstance(root_item, dict):
        root_item["_hbc_aout"] = a_out

    # Příznaky stop ze zdroje (2.17.0-dev.7): soubor se čte jen při převodu, ne pro náhled příkazu v editoru (marker_dir "")
    src_a_flags, src_s_flags = ({}, {}) if (is_premux_src or not working_dest or marker_dir == "") else source_track_flags(
        s_info, t_alist, t_meta.get("SubtitleList") or s_info.get("Subtitles") or [], str(orig_source or ""), sibling_fp)

    if working_dest:
        with _pending_audio_titles_lock:
            _pending_audio_titles[os.path.abspath(working_dest)] = list(ordered_audio_titles)
            _pending_audio_flags[os.path.abspath(working_dest)] = [
                {"f": src_a_flags.get(n, []) + [rf] * (rf != "" and rf not in src_a_flags.get(n, [])), "lang": _norm_lang_group(str(x.get("LanguageCode") or x.get("Language") or ""), "")}
                for n, x, rf in out_a_src]

    if a_tr:
        cli.extend(["-a", ",".join(a_tr), "-E", ",".join(a_en)])
        if any("copy" in e.lower() or "pass" in e.lower() for e in a_en):
            cli.extend(["--audio-copy-mask", audio_copy_mask_from_job(job_node)])
        if any(m != "auto" for m in a_mx):
            cli.extend(["--mixdown", ",".join([m if m != "auto" else "" for m in a_mx])])
        if any(b != "auto" for b in a_br):
            cli.extend(["-B", ",".join([b if b != "auto" else "" for b in a_br])])
        if any(q != "" for q in a_aq):
            cli.extend(["--aq", ",".join(a_aq)])
        if any(sr != "auto" for sr in a_sr):
            cli.extend(["--arate", ",".join([sr if sr != "auto" else "auto" for sr in a_sr])])
        if any(g != "0" for g in a_gn):
            cli.extend(["--gain", ",".join(a_gn)])
        if any(d != "0" for d in a_dr):
            cli.extend(["--drc", ",".join(a_dr)])
        if any(a_fl):
            cli.extend(audio_filters_cli(a_fl))
        cli.extend(["-A", ",".join(a_nm)])
        # HandBrakeCLI by stopám bez názvu doplnil název ze zdroje nebo „Stereo“ / „Surround“ (výchozí preset CLI) –
        # názvy ale už rozhodla fronta HandBrake (2.15.0-dev.20)
        cli.extend(["--no-keep-aname", "--automatic-naming-behaviour", "off"])
    else:
        cli.extend(["-a", "none"])

    fb_o = job_node.get("AudioFallbackEncoder") or (job_node.get("Audio") or {}).get("FallbackEncoder")
    fb_s = fb_o.get("ShortName") if isinstance(fb_o, dict) else fb_o
    if fb_s:
        cli.extend(["--audio-fallback", str(fb_s)])

    t_slist = t_meta.get("SubtitleList") or s_info.get("Subtitles") or []
    src_sub_ord_map = _build_source_sub_ord_map(t_slist)
    keep_one_burned_subtitle(job_node)
    r_ssrc = job_node.get("SubtitleTracks")
    is_libhb_s = not isinstance(r_ssrc, list)
    if is_libhb_s:
        r_ssrc = (job_node.get("Subtitle") or {}).get("SubtitleList") if isinstance(job_node.get("Subtitle"), dict) else []

    r_subs_raw = [copy.deepcopy(t) for t in (r_ssrc or []) if isinstance(t, dict)]
    # Oddělit Foreign Audio Scan (TrackNumber==0 / IsFakeForeignAudioScanTrack / libhb Subtitle.Search)
    # a externí SRT/SSA soubory (SubtitleType 7/8, SrtPath, Import) – nikdy se nesmí přeložit jako vložená stopa -s 1!
    respect_burn = str(burn_in_mode or "").strip().lower() == "respect"
    r_subs = []
    ext_srt_tracks = []
    ext_ssa_tracks = []
    fas_entry = None
    sub_search = (job_node.get("Subtitle") or {}).get("Search") if isinstance(job_node.get("Subtitle"), dict) else None
    if isinstance(sub_search, dict) and sub_search.get("Enable"):
        fas_entry = {
            "_is_fas": True,
            "Track": "scan",
            "Forced": bool(sub_search.get("Forced")),
            "Burned": bool(respect_burn and sub_search.get("Burn")),
            "Default": bool(sub_search.get("Default")),
            "Name": "",
        }
    for t in r_subs_raw:
        so_chk = t.get("SourceTrack") or t.get("ScannedTrack") or {}
        imp = t.get("Import") if isinstance(t.get("Import"), dict) else None
        st_type = t.get("SubtitleType")
        if st_type in (7, 8) or t.get("SrtPath") or imp:
            ext_p = str(t.get("SrtPath") or (imp.get("Filename") if imp else "") or "").strip()
            ext_fmt = "ssa" if (st_type == 8 or (imp and str(imp.get("Format") or "").upper() == "SSA") or ext_p.lower().endswith((".ssa", ".ass"))) else "srt"
            if ext_p and os.path.isfile(ext_p):
                ext_rec = {
                    "path": ext_p,
                    "codeset": str(t.get("SrtCharCode") or (imp.get("Codeset") if imp else "") or "UTF-8"),
                    "lang": str(t.get("SrtLangCode") or t.get("LanguageCode") or (imp.get("Language") if imp else "") or "und"),
                    "offset": int(t.get("SrtOffset") or t.get("Offset") or 0),
                    "burn": bool(respect_burn and subtitle_is_burned(t)),
                    "default": bool(t.get("Default")),
                    "name": job_subtitle_track_name(t),
                }
                (ext_ssa_tracks if ext_fmt == "ssa" else ext_srt_tracks).append(ext_rec)
            continue
        is_fas = bool(so_chk.get("IsFakeForeignAudioScanTrack")) or (
            not is_libhb_s and (t.get("Track") == 0 or (t.get("Track") is None and so_chk.get("TrackNumber") == 0))
        )
        if is_fas:
            if fas_entry is None:
                fas_entry = {
                    "_is_fas": True,
                    "Track": "scan",
                    "Forced": bool(t.get("Forced")),
                    "Burned": bool(respect_burn and subtitle_is_burned(t)),
                    "Default": bool(t.get("Default")),
                    "Name": "",
                }
            continue
        r_subs.append(t)

    # Titulky vynucené už ve zdroji (2.16.0-dev.25); v náhledu příkazu v editoru (marker_dir "") se soubor nečte
    src_forced = source_forced_subtitles(s_info, "" if (is_premux_src or marker_dir == "") else str(orig_source or ""),
                                         sibling_fp) if r_subs else set()
    used_premux_subs = set()
    orig_to_premux_sub = {}
    fallback_sub_lang_ord = {}
    for t in r_subs:
        if is_libhb_s and t.get("Track") is not None and "SourceTrack" not in t and "ScannedTrack" not in t:
            zi = int(t["Track"])
            t["Track"] = zi + 1
            if 0 <= zi < len(t_slist) and isinstance(t_slist[zi], dict):
                t["SourceTrack"] = copy.deepcopy(t_slist[zi])
                sf = str(t["SourceTrack"].get("Format") or t["SourceTrack"].get("SourceName") or "").lower()
                # Vynucené titulky umí HandBrake jen u bitmapových (hb_subtitle_can_force: VOBSUB, PGS). U textových by kopie
                # „jen vynucené“ znamenala druhé použití téže stopy – HandBrake 1.11 pak textové titulky náhodně ztrácí (2.15.0-dev.19).
                t["CanBeForced"] = ("bitmap" in sf or "pgs" in sf or "vobsub" in sf or bool(t["SourceTrack"].get("CanForce", False)))
            elif "CanBeForced" not in t:
                t["CanBeForced"] = True
        t["_src_forced"] = subtitle_forced_in_source(t, src_forced)

        if is_premux_src and premux_subs:
            so = t.get("SourceTrack") or t.get("ScannedTrack") or {}
            orig_st_n = int(t.get("Track") or so.get("TrackNumber") or 1)
            # Pokud uživatel v GUI přidal stejnou zdrojovou stopu dvakrát (např. Forced + Full ze stopy 3), použijeme stejnou Pre-Mux stopu
            if orig_st_n in orig_to_premux_sub:
                mapped_n = orig_to_premux_sub[orig_st_n]
                t["Track"] = mapped_n
                if isinstance(so, dict):
                    so["TrackNumber"] = mapped_n
                continue
            s_desc = str(so.get("Name") or so.get("Language") or t.get("Name") or "")
            s_lang = _norm_lang_group(str(so.get("LanguageCode") or so.get("Language") or ""), s_desc)
            s_fam = _norm_codec_family(str(so.get("Format") or so.get("SourceName") or ""), "")
            if orig_st_n in src_sub_ord_map:
                exp_s_ord = src_sub_ord_map[orig_st_n]
            else:
                exp_s_ord = fallback_sub_lang_ord.get(s_lang, 0)
                fallback_sub_lang_ord[s_lang] = exp_s_ord + 1
            so_title = str(so.get("Name") or "")
            exp_s_forced = bool(so.get("Forced")) or ("forced" in so_title.lower())
            matched_s = match_premux_sub_stream(
                s_lang, s_fam, orig_st_n, premux_subs, used_premux_subs,
                exp_lang_ord=exp_s_ord, exp_forced=exp_s_forced
            )
            if matched_s:
                used_premux_subs.add(matched_s["hb_track"])
                orig_to_premux_sub[orig_st_n] = matched_s["hb_track"]
                t["Track"] = matched_s["hb_track"]
                if isinstance(so, dict):
                    so["TrackNumber"] = matched_s["hb_track"]

    ex_f_nums = set()
    for t in r_subs:
        if t.get("Forced", False):
            st_n = t.get("Track") or (t.get("SourceTrack") or {}).get("TrackNumber") or (t.get("ScannedTrack") or {}).get("TrackNumber") or 1
            ex_f_nums.add(st_n)

    exp_subs = []
    if fas_entry is not None:
        exp_subs.append(fas_entry)
    for t in r_subs:
        t["Burned"] = bool(respect_burn and subtitle_is_burned(t))   # R1: Burn In z GUI jen v režimu „respect“
        so = t.get("SourceTrack") or t.get("ScannedTrack") or {}
        st_n = t.get("Track") or so.get("TrackNumber") or 1
        cf = t.get("CanBeForced") or so.get("CanForce", False)

        # Kopie jen s vynucenými titulky; stopa vynucená už ve zdroji ji nepotřebuje (2.16.0-dev.25)
        if auto_extract_forced_subs and cf and not t.get("Forced", False) and st_n not in ex_f_nums and not t["_src_forced"]:
            tf = copy.deepcopy(t)
            tf["Forced"] = tf["_auto_forced"] = True
            tf["Default"] = False
            tf["Burned"] = False        # přidaná kopie jen-forced se nikdy nevypaluje
            on = job_subtitle_track_name(t)
            tf["Name"] = f"{on} (Forced)".strip() if on else "Forced"
            exp_subs.append(tf)
            ex_f_nums.add(st_n)

        exp_subs.append(t)

    srt_subs = []
    for t in exp_subs:
        if t.get("_is_fas"):
            srt_subs.insert(0, t)
            continue
        st_n = t.get("Track") or (t.get("SourceTrack") or {}).get("TrackNumber") or (t.get("ScannedTrack") or {}).get("TrackNumber") or 1
        isf = t.get("Forced", False)
        ins = False
        if isf:
            for i, ex in enumerate(srt_subs):
                if ex.get("_is_fas"):
                    continue
                ex_s = ex.get("Track") or (ex.get("SourceTrack") or {}).get("TrackNumber") or (ex.get("ScannedTrack") or {}).get("TrackNumber") or 1
                if ex_s == st_n and not ex.get("Forced", False):
                    srt_subs.insert(i, t)
                    ins = True
                    break
        if not ins:
            srt_subs.append(t)

    s_tr, s_bn, s_fc, s_nm = [], [], [], []
    def_i = None
    for i, t in enumerate(srt_subs):
        if t.get("_is_fas"):
            s_tr.append("scan")
            if t.get("Burned"):
                s_bn.append(str(i + 1))
            if t.get("Forced"):
                s_fc.append(str(i + 1))
            if t.get("Default") and def_i is None:
                def_i = i + 1
            # Foreign Audio Scan nemá v seznamu názvů HandBrakeCLI místo (test.c: --subname platí pro stopy bez „scan“),
            # jinak by se názvy posunuly – „Forced“ by dostala celá stopa (2.15.0-dev.19)
            continue
        so = t.get("SourceTrack") or t.get("ScannedTrack") or {}
        st_n = t.get("Track") or so.get("TrackNumber") or 1
        s_tr.append(str(st_n))
        if t.get("Burned"):
            s_bn.append(str(i + 1))
        if t.get("Forced"):
            s_fc.append(str(i + 1))
        if t.get("Default") and def_i is None:
            def_i = i + 1
        # název přesně podle fronty HandBrake, prázdný = bez názvu (2.15.0-dev.20; dřív se doplnil název ze zdroje)
        s_nm.append(hb_cli_list_item(job_subtitle_track_name(t)))

    if s_tr:
        cli.extend(["-s", ",".join(s_tr)])
        if s_bn:
            cli.append(f"--subtitle-burned={s_bn[0]}")
        if s_fc:
            cli.append(f"--subtitle-forced={','.join(s_fc)}")
        cli.append(f"--subtitle-default={def_i}" if def_i is not None else "--subtitle-default=none")
    elif not ext_srt_tracks and not ext_ssa_tracks:
        cli.extend(["-s", "none"])

    if s_tr or ext_srt_tracks or ext_ssa_tracks:
        # Názvy titulků přesně podle fronty HandBrake (2.15.0-dev.20). HandBrakeCLI je přiřazuje v pořadí vložené titulky
        # (bez „scan“), pak SRT, pak SSA (test.c); bez --no-keep-subname by stopám bez názvu doplnil název ze zdroje.
        all_s_nm = s_nm + [hb_cli_list_item(x["name"]) for x in ext_srt_tracks] + [hb_cli_list_item(x["name"]) for x in ext_ssa_tracks]
        if any(n != "" for n in all_s_nm):
            cli.extend(["--subname", ",".join(all_s_nm)])
        cli.append("--no-keep-subname")

    if working_dest:
        # Druh titulků ve výstupu v pořadí HandBrake: vložené, pak SRT, pak SSA; vypálené jako stopa nevzniknou
        sub_kinds = []
        for t in srt_subs:
            if t.get("Burned"):
                continue
            so = t.get("SourceTrack") or t.get("ScannedTrack") or {}
            k = ("fas" if t.get("_is_fas") else "copy" if t.get("_auto_forced") else "only" if t.get("Forced")
                 else "src" if t.get("_src_forced") else "")
            try:
                fl = list(src_s_flags.get(int(so.get("TrackNumber") or t.get("Track") or 0), []))
            except (TypeError, ValueError):
                fl = []
            if "hearing_impaired" not in fl and any(SUB_SDH_NAME_RE.search(str(x)) for x in (so.get("Name"), job_subtitle_track_name(t)) if x):
                fl.append("hearing_impaired")
            if k in ("fas", "copy", "only"):          # jen vynucené z titulků pro neslyšící už pro neslyšící nejsou
                fl = [x for x in fl if x != "hearing_impaired"]
            sub_kinds.append({"k": k, "f": fl, "lang": _norm_lang_group(str(so.get("LanguageCode") or so.get("Language") or ""),
                                                                        str(so.get("Name") or so.get("Language") or ""))})
        for x in ext_srt_tracks + ext_ssa_tracks:
            if not x["burn"]:
                k = "src" if (SUB_FORCED_NAME_RE.search(x["name"] or "") or SUB_FILE_FORCED_RE.search(
                    os.path.splitext(os.path.basename(x["path"]))[0])) else ""
                sdh = SUB_SDH_NAME_RE.search(x["name"] or "") or SUB_FILE_SDH_RE.search(os.path.splitext(os.path.basename(x["path"]))[0])
                sub_kinds.append({"k": k, "f": ["hearing_impaired"] if sdh else [], "lang": _norm_lang_group(x["lang"], "")})
        with _pending_audio_titles_lock:
            _pending_sub_forced[os.path.abspath(working_dest)] = sub_kinds

    if ext_srt_tracks:
        cli.extend(["--srt-file", ",".join(hb_cli_path_item(x["path"], marker_dir, i) for i, x in enumerate(ext_srt_tracks, 1))])
        cli.extend(["--srt-codeset", ",".join(x["codeset"] for x in ext_srt_tracks)])
        cli.extend(["--srt-lang", ",".join(x["lang"] for x in ext_srt_tracks)])
        if any(x["offset"] != 0 for x in ext_srt_tracks):
            cli.extend(["--srt-offset", ",".join(str(x["offset"]) for x in ext_srt_tracks)])
        for idx_e, x in enumerate(ext_srt_tracks, 1):
            if x["burn"]:
                cli.append(f"--srt-burn={idx_e}")
                break
        for idx_e, x in enumerate(ext_srt_tracks, 1):
            if x["default"]:
                cli.append(f"--srt-default={idx_e}")
                break

    if ext_ssa_tracks:
        cli.extend(["--ssa-file", ",".join(hb_cli_path_item(x["path"], marker_dir, 100 + i) for i, x in enumerate(ext_ssa_tracks, 1))])
        cli.extend(["--ssa-lang", ",".join(x["lang"] for x in ext_ssa_tracks)])
        if any(x["offset"] != 0 for x in ext_ssa_tracks):
            cli.extend(["--ssa-offset", ",".join(str(x["offset"]) for x in ext_ssa_tracks)])
        for idx_e, x in enumerate(ext_ssa_tracks, 1):
            if x["burn"]:
                cli.append(f"--ssa-burn={idx_e}")
                break
        for idx_e, x in enumerate(ext_ssa_tracks, 1):
            if x["default"]:
                cli.append(f"--ssa-default={idx_e}")
                break

    inc_m = job_node.get("IncludeChapterMarkers")
    if inc_m is None and isinstance(dst_d.get("ChapterMarkers"), bool):
        inc_m = dst_d.get("ChapterMarkers")
    if inc_m is None or inc_m:
        # Názvy kapitol (2.16.0-dev.3): jen když se liší od zdroje (úprava v editoru, vlastní názvy z GUI) – jinak
        # HandBrake vezme názvy ze zdroje stejně jako dřív
        csv_txt = chapter_names_csv(job_node, s_info) if marker_dir is not None else None
        if csv_txt is not None and marker_dir:
            try:
                os.makedirs(marker_dir, exist_ok=True)
                mk_p = os.path.join(marker_dir, "chapters.csv")
                with open(mk_p, "w", encoding="utf-8", newline="\n") as f:
                    f.write(csv_txt)
                cli.append("--markers=" + mk_p)
            except OSError:
                cli.append("--markers")
        elif csv_txt is not None:
            cli.append("--markers=chapters.csv")          # náhled příkazu v editoru Manageru
        else:
            cli.append("--markers")
    else:
        cli.append("--no-markers")

    return cli

# ==============================================================================
# TEST KODÉRŮ GRAFIKY (2.14): které kodéry grafiky worker opravdu převede
# ==============================================================================
# Worker zjistí grafiky v počítači, zeptá se HandBrakeCLI, které kodéry grafiky nabízí, a každý krátce
# vyzkouší (2s zkušební video). Výsledek (diag.gpu v telemetrii) rozhoduje, které úlohy pro grafiku mu Manager dá.
# Opakuje se jen při změně HandBrakeCLI, grafiky nebo ovladače, nebo na tlačítko „Otestovat znovu“.
GPU_PROBE_VERSION = 1
GPU_PROBE_FILE = "gpu_probe.json"
GPU_ENCODER_PREFIX_VENDOR = (("nvenc_", "nvidia"), ("qsv_", "intel"), ("vce_", "amd"))
GPU_VENDOR_LOG_TOKEN = {"nvidia": "(nvenc)", "intel": "(intel qsv)", "amd": "(amd vce)"}
GPU_PCI_VENDORS = {"10de": "nvidia", "8086": "intel", "1002": "amd", "1022": "amd"}
GPU_VENDOR_NAMES = {"nvidia": "NVIDIA", "intel": "Intel", "amd": "AMD"}
GPU_PROBE_TIMEOUT_S = 120
GPU_PROBE_SAMPLE_S = 2
GPU_PROBE_BITRATE_KBPS = 2500
GPU_DEVICES_RECHECK_S = 1800
GPU_PROBE_ERROR_RETRY_S = 600   # test, který neproběhl (chybí FFmpeg, HandBrakeCLI nejde spustit…), se zkusí znovu
GPU_LIST_RECHECK_S = 600        # bez fungujícího kodéru: jak často se HandBrakeCLI znovu zeptat, jestli už kodéry nabízí
GPU_WHY_MAX = 110
_GPU_FAIL_RE = re.compile(r"(error|fail|unsupported|not supported|cannot|can't|could not|unable|invalid|no device|"
                          r"not available|not found|denied|incompatible)", re.I)
_HB_LOG_TS_RE = re.compile(r"^\[\d{1,2}:\d{2}:\d{2}\]\s*")
# Řádky logu HandBrake o grafice jednotlivých výrobců (2.15.0-dev.16). HandBrake při startu zkouší všechny grafiky,
# takže u kodéru AMD vypíše i „qsv: not available on this system“ – důvod selhání testu se bere jen z řádků k
# testovanému výrobci (a z obecných řádků).
_GPU_VENDOR_TOPIC_RE = {
    "nvidia": re.compile(r"nvenc|nvdec|cuda|cuvid|nvencodeapi|libnvidia", re.I),
    "intel": re.compile(r"\bqsv\b|quick ?sync|libmfx|\bmfx|onevpl|libvpl|vaapi|\blibva\b|\bva display", re.I),
    "amd": re.compile(r"\bvce\b|\bvcn\b|\bamf\b|amfrt", re.I),
}
# Předvolba kodéru pro test grafiky (2.15.0-dev.16). AMD: HandBrake 1.11.x spadne (0xC0000005) při startu kodéru AMD,
# když nedostane předvolbu kodéru – hb_map_vce_preset_name() (libhb/vce_common.c) porovná chybějící text (NULL)
# funkcí strcmp. Opraveno v HandBrake master (commit 99aeb9139c, 5. 6. 2026: kontrola „if (preset)“), vydaná řada
# 1.11.x opravu nemá. Ověřeno 6. 12. 2026 s HandBrake 1.11.2 na integrované grafice AMD: bez předvolby spadne každý
# kodér AMD u každého zkušebního videa, se zadanou předvolbou projde. Test proto u AMD zadá „balanced“ – výchozí
# v HandBrake GUI i ve vestavěných předvolbách HandBrake pro VCN. NVIDIA a Intel beze změny (chybějící předvolbu snesou).
GPU_PROBE_ENCODER_PRESET = {"amd": "balanced"}
# Revize testu podle výrobce: je v podpisu testu jen na počítači s grafikou daného výrobce, takže po aktualizaci se
# znovu otestují jen ty (2.15.0-dev.16: AMD kvůli předvolbě kodéru). Zvýšit při změně testu jednoho výrobce.
GPU_PROBE_VENDOR_REV = {"amd": 2}
# Kodér AMD v úloze bez předvolby kodéru (2.15.0-dev.16): HandBrake 1.11.x by spadl (viz výše). Worker doplní tu
# předvolbu, kterou HandBrake s opravou použije sám – hodnotu 0 ovladače AMD (AMF SDK: VideoEncoderVCE.h,
# VideoEncoderHEVC.h, VideoEncoderAV1.h): H.264 = balanced, H.265 = quality, AV1 = high quality. Výsledek je stejný
# jako s opraveným HandBrake a s ním se nic nemění – není co odstraňovat. Pořadí: delší předpona dřív.
VCE_DEFAULT_PRESET = (("vce_av1", "high quality"), ("vce_h265", "quality"), ("vce_h264", "balanced"))
_VCE_DISPLAY_CODEC_RE = re.compile(r"\b(av1|h\.?265|hevc|h\.?264)\b", re.I)


def utc_offset_minutes() -> int:
    """Posun místního času workeru proti UTC v minutách (časy v jeho logu) – web podle něj sjednotí časovou osu logů."""
    try:
        return int(round(float(time.localtime().tm_gmtoff or 0) / 60.0))
    except Exception:
        return 0


class HandBrakeFailure(RuntimeError):
    """HandBrakeCLI skončil chybou nebo nevytvořil výstup (2.14). Jen po takové chybě Manager pozastaví kodér grafiky."""


class OutputCheckFailure(RuntimeError):
    """Hotový výstup neprošel kontrolou stop / délky (2.14) – není to chyba kodéru, Manager úlohu zkusí jinde."""


class DolbyVisionLost(RuntimeError):
    """HandBrake by ze zdroje s Dolby Vision udělal film bez něj (2.16.0-dev.28). why: "lib" = HandBrakeCLI na tomto workeru
    Dolby Vision neumí (úlohu převede jiný), "enc" = neumí to kodér úlohy a zdroj nemá základ HDR10 (špatné barvy všude)."""

    def __init__(self, profile: str, why: str):
        super().__init__(f"{profile}|{why}")
        self.profile, self.why = profile, why


def job_error_code(exc) -> str:
    if isinstance(exc, HbTooOld):
        return "ERR_HB_OLD"                 # úloha potřebuje HandBrake 1.12 (2.17.0-dev.1) – Manager ji vrátí do fronty
    return "ERR_NO_DV" if isinstance(exc, DolbyVisionLost) else "ERR_HB_FAILED"


def source_gone(path: str, wait_s: float = 20.0) -> bool:
    """Nejde teď číst zdroj ve sdílené složce (výpadek sítě nebo NAS)? Čeká nejvýš wait_s – nedostupná složka umí viset minuty."""
    ok = []

    def look():
        try:
            if os.path.isdir(path):
                ok.append(bool(os.listdir(path)))
                return
            with open(path, "rb") as f:
                f.seek(-1, os.SEEK_END)
                ok.append(len(f.read(1)) == 1)
        except OSError:
            pass
    t = threading.Thread(target=look, daemon=True)
    t.start()
    t.join(wait_s)
    return not (ok and ok[0])


def job_error_body(exc, src: str, version: str) -> dict:
    """Hlášení chyby úlohy Manageru. src = zdroj ve sdílené složce ("" = přišel přes Manager). Když teď nejde číst, nemůže za chybu úloha ani
    kodér – Manager ji vrátí do fronty a pokus nepočítá, jako když zdroj chybí hned na začátku (2.19.0-dev.7)."""
    if src and not isinstance(exc, (HbTooOld, DolbyVisionLost)) and source_gone(src):
        return {"error_type": "FILE", "error_code": "ERR_SOURCE_MISSING", "error_detail": src, "version": version}
    return {"error_type": "GENERIC", "error_code": "ERR_WORKER_DISK_FULL" if _is_disk_full(exc) else job_error_code(exc),
            "error_detail": job_error_detail(exc), "error_phase": job_error_phase(exc), "version": version}


def job_error_phase(exc) -> str:
    """Fáze, ve které úloha selhala, pro hlášení Manageru (pole error_phase): encode / audit / other."""
    if isinstance(exc, HandBrakeFailure):
        return "encode"
    if isinstance(exc, OutputCheckFailure):
        return "audit"
    return "other"


# ==============================================================================
# VÝSTUP HANDBRAKE A DEKÓDOVÁNÍ NA GRAFICE (2.15.0-dev.13)
# ==============================================================================
# Chybové řádky (D): HandBrake vypíše příčinu („ERROR: hwaccel: failed to create hwdevice“, „Failure to initialise
# thread …“) dřív než posledních pár řádků, které se posílaly Manageru – v hlášení chyběla. Rutinní hlášky z pokusu
# číst zdroj jako DVD / Blu-ray (udfread, libdvdnav, BDMV …) a z vykreslování titulků (libass) se nesbírají.
HB_TAIL_LINES = 15
HB_ERR_LINES_MAX = 6
HB_ERROR_DETAIL_MAX = 250
_HB_ERR_RE = re.compile(r"\bERROR\b|\bFailure\b|\bfailed\b|\berror\b(?!s)|No VA display", re.I)
_HB_ERR_NOISE_RE = re.compile(r"udfread|disc\.c|bluray|BDMV|libdvd|dvdnav|dvdread|VIDEO_TS|\bdvd:|fontselect|\[ass\]|libass", re.I)
_HB_TS_RE = re.compile(r"^\[\d{1,2}:\d{2}:\d{2}\]\s*")
_HB_ERR_PREFIX_RE = re.compile(r"^ERROR:\s*")
_HB_PROGRESS_RE = re.compile(r"Encoding: task \d+ of \d+, (\d+(?:\.\d+)?) %")
_HB_ZERO_FRAMES_RE = re.compile(r"decoder done: 0 frames|sync: got 0 frames")
_HB_WORK_RESULT_RE = re.compile(r"work result = (\d+)")
# Ztracené snímky (2.17.0-dev.9): čím HandBrake zdroj dekóduje („+ decoder: qsv hevc 10-bit (p010le, sw)“, bez grafiky
# „+ decoder: hevc 10-bit (yuv420p10le)“), chyby dekodéru obrazu a kolik snímků vyšlo
_HB_DECODER_RE = re.compile(r"\+ decoder: (?:(\w+) (?:hwaccel )?)?(\w+) (\d+)-bit \(")
_HB_DECODER_DONE_RE = re.compile(r"(\w+?)(?:_(?:qsv|cuvid|amf|mf|v4l2m2m|rkmpp))?-decoder done: (\d+) frames, (\d+) decoder errors")
_HB_FRAMES_RE = re.compile(r"sync: got (\d+) frames, (-?\d+) expected")
_HB_FPS_MIN_RE = re.compile(r"sync: framerate min (\d+(?:\.\d+)?) fps")
# Mezera v kopírovaném zvuku (2.19.0-dev.5, SourceAudio): kde ve výsledku začíná obraz a zvuk a které snímky HandBrake vynechal
_HB_FIRST_PTS_RE = re.compile(r"sync: first pts (?:(video)|audio 0x([0-9a-f]+)) is (\d+)")
_HB_DROP_RE = re.compile(r"sync: video time went backwards (\d+) ms, dropped (\d+) frames\. PTS (-?\d+)")
HB_VIDEO_DECODERS = {"h264": "H.264", "hevc": "H.265", "av1": "AV1", "libdav1d": "AV1", "libaom": "AV1", "vp9": "VP9", "vp8": "VP8",
                     "vvc": "H.266", "mpeg2video": "MPEG-2", "mpeg2": "MPEG-2", "mpeg1video": "MPEG-1", "mpeg4": "MPEG-4", "vc1": "VC-1",
                     "wmv3": "VC-1", "h263": "H.263", "prores": "ProRes"}
HB_LOST_ERRORS_MIN = 10            # méně chyb dekodéru = nejvýš pár snímků, kvůli kterým se film znovu nepřevádí
HB_LOST_HOLE_FPS = 1.0             # díra v obraze: jeden snímek delší než sekunda …
HB_LOST_HOLE_SHARE = 0.95          # … a chybí přes 5 % snímků
_HB_DV_RE = re.compile(r"(scan: |\+ )dolby vision configuration record: .*?profile: (\d+).*?compatibility id: (\d+)")
_HB_LAST_TASK_RE = re.compile(r"Encoding: task (\d+) of \1, (\d+\.\d+) %")
HB_DV_ENCODERS = ("x265_10bit", "svt_av1_10bit", "vt_h265_10bit")    # jen tyhle kodéry HandBrake Dolby Vision zapíšou
_HB_COLOR_RE = re.compile(r"color profile: (\d+)-(\d+)-(\d+)")
_HB_HWDEV_ERR_RE = re.compile(r"hwdevice|hwaccel|No VA display|MFX|qsv|nvdec|cuvid", re.I)

# Pád HandBrake (2.15.0-dev.16): na Windows vrátí proces kód výjimky (NTSTATUS; Python ho hlásí jako kladné číslo,
# 3221225477 = 0xC0000005), na Linuxu zápornou hodnotu signálu (-11 = SIGSEGV). Text chyby úlohy i test grafiky
# řeknou, že HandBrake spadl, místo samotného čísla nebo zavádějícího řádku z logu.
HB_NTSTATUS_TEXT = {
    0xC0000005: "access violation",
    0xC000001D: "illegal instruction",
    0xC0000017: "out of memory",
    0xC000007B: "bad executable format",
    0xC0000094: "integer divide by zero",
    0xC00000FD: "stack overflow",
    0xC0000135: "DLL not found",
    0xC0000139: "DLL entry point not found",
    0xC0000142: "DLL initialization failed",
    0xC0000374: "heap corruption",
    0xC0000409: "stack buffer overrun",
    0xC0000420: "assertion failure",
    0x80000003: "breakpoint",
}
HB_NT_TERMINATED = {0xC000013A: "Ctrl+C or console closed"}      # ukončení zvenku, ne pád
HB_SIGNAL_TEXT = {"SIGSEGV": "segmentation fault", "SIGABRT": "abort", "SIGBUS": "bus error",
                  "SIGILL": "illegal instruction", "SIGFPE": "arithmetic error", "SIGKILL": "e.g. out of memory"}
HB_KILL_SIGNALS = ("SIGKILL", "SIGTERM", "SIGINT", "SIGHUP", "SIGQUIT")


def hb_exit_info(returncode) -> dict:
    """Neobvyklé ukončení HandBrake (2.15.0-dev.16): {"kind": "crash" | "killed", "code": "0xC0000005" | "SIGSEGV",
    "short": "0xC0000005 access violation", "text": "crash 0xC0000005 access violation"}. {} = běžný návratový kód
    (0, 1, 2, 3 …). Kód z Windows může přijít kladný (Python) i záporný (PowerShell): -1073741819 = 0xC0000005."""
    try:
        rc = int(returncode)
    except (TypeError, ValueError):
        return {}
    if rc >= 0x80000000 or rc < -64:
        code = rc & 0xFFFFFFFF
        hx = f"0x{code:08X}"
        if code in HB_NT_TERMINATED:
            short = f"{hx} {HB_NT_TERMINATED[code]}"
            return {"kind": "killed", "code": hx, "short": short, "text": "terminated " + short}
        short = f"{hx} {HB_NTSTATUS_TEXT.get(code, '')}".rstrip()
        return {"kind": "crash", "code": hx, "short": short, "text": "crash " + short}
    if rc < 0:
        try:
            sname = signal.Signals(-rc).name
        except (ValueError, AttributeError):
            sname = f"signal {-rc}"
        desc = HB_SIGNAL_TEXT.get(sname, "")
        short = f"{sname}, {desc}" if (desc and sname in HB_KILL_SIGNALS) else f"{sname} {desc}".rstrip()
        if sname in HB_KILL_SIGNALS:
            return {"kind": "killed", "code": sname, "short": short, "text": "killed by " + short}
        return {"kind": "crash", "code": sname, "short": short, "text": "crash " + short}
    return {}


def hb_exit_text(returncode) -> str:
    """„crash 0xC0000005 access violation“, „killed by SIGKILL, e.g. out of memory“…; "" = běžný návratový kód."""
    return hb_exit_info(returncode).get("text", "")


class HbOutput:
    """Výstup HandBrakeCLI během převodu: posledních HB_TAIL_LINES řádků, chybové řádky z celého běhu (D), nejvyšší
    hlášený postup a znaky, že převod skončil dřív, než zpracoval první snímek (C)."""

    def __init__(self):
        self.tail = []
        self.errors = []
        self._err_keys = set()
        self._started = False
        self.max_pct = 0.0
        self.zero_frames = False
        self.work_result = None
        self.dv_src = None          # Dolby Vision ve zdroji: (profil, kompatibilita) podle skenu HandBrake
        self._dv_out = self._dv_off = self._dv_checked = self._dv_info = False
        # Obraz (2.16.0-dev.29): co HandBrake ve zdroji našel (řádky „scan: …“) a co do výsledku zapíše („+ …“)
        self.pic_src, self.pic_exp, self.pic_enc = {}, {}, ""
        self.dv_nolib = False
        # Dekódování a snímky (2.17.0-dev.9): dec_hw „qsv“ / „nvdec“ / "" = procesor, dec_fmt „hevc 10-bit“
        self.dec_hw, self.dec_fmt = "", ""
        self.dec_errors = 0
        self.frames_got = self.frames_exp = None
        self.fps_min = None
        # Mezera v kopírovaném zvuku (2.19.0-dev.5): čas prvního snímku a prvního bloku zvuku (podle ID stopy) ve výsledku,
        # vynechané snímky [(ms, počet, čas)]
        self.first_v, self.first_a, self.drops = None, {}, []

    def _feed_sync(self, cln):
        m = _HB_FIRST_PTS_RE.search(cln)
        if m and m.group(1):                        # druhý průchod začíná znovu
            self.first_v, self.drops, self.holes_seen = int(m.group(3)) / 90000.0, [], (0, 0)
            return
        if m:
            self.first_a[int(m.group(2), 16)] = int(m.group(3)) / 90000.0
            return
        m = _HB_DROP_RE.search(cln)
        if m:
            self.drops.append((int(m.group(1)), int(m.group(2)), int(m.group(3)) / 90000.0))

    def _feed_decoder(self, cln):
        if "+ decoder: " in cln:
            m = _HB_DECODER_RE.search(cln)
            if m and m.group(2) in HB_VIDEO_DECODERS:
                self.dec_hw, self.dec_fmt = (m.group(1) or "").lower(), f"{m.group(2)} {m.group(3)}-bit"
            return
        m = _HB_DECODER_DONE_RE.search(cln)
        if m:
            if m.group(1) in HB_VIDEO_DECODERS:             # dekodéry zvuku hlásí totéž
                self.dec_errors = max(self.dec_errors, int(m.group(3)))
            return
        m = _HB_FRAMES_RE.search(cln)
        if m:
            self.frames_got, self.frames_exp = int(m.group(1)), int(m.group(2))
            return
        m = _HB_FPS_MIN_RE.search(cln)
        if m:
            self.fps_min = float(m.group(1))

    def frames_lost(self):
        """Vynechal dekodér grafiky snímky? (2.17.0-dev.9) HandBrake při tom skončí s kódem 0 a film se zasekává: Quick Sync
        udělal u 4K H.265 906 chyb a ze 1440 snímků zbylo 822. Pozná se to z chyb dekodéru, nebo když je v obraze díra přes
        sekundu a chybí víc než 5 % snímků (samotný menší počet nic neznamená – odhad HandBrake je u proměnné snímkové
        frekvence a u částí filmu vyšší). None = v pořádku nebo zdroj četl procesor."""
        if self.dec_fmt and not self.dec_hw:
            return None
        got, exp = self.frames_got, self.frames_exp or 0
        hole = (got is not None and exp > 0 and got < exp * HB_LOST_HOLE_SHARE
                and self.fps_min is not None and self.fps_min < HB_LOST_HOLE_FPS)
        if self.dec_errors < HB_LOST_ERRORS_MIN and not hole:
            return None
        return {"fmt": self.dec_fmt, "errors": self.dec_errors, "got": got, "exp": exp}

    def dv_lost(self, cmd):
        """Přijde převod o Dolby Vision? (2.16.0-dev.28) Ptá se po každém řádku; odpoví jednou, když začne samotný převod –
        HandBrake do té doby vypíše, co je ve zdroji a co zapíše. Sestavení bez knihovny libdovi ho vynechá bez jediného
        slova. → None, nebo výjimka DolbyVisionLost. Zdroj bez základu HDR10 (profil 5) by bez něj měl špatné barvy,
        proto se zastaví i u kodéru, který Dolby Vision neumí; jinak u něj zůstane HDR10 jako dřív."""
        if self._dv_checked or not self.dv_src or not self._started:
            return None
        self._dv_checked = True
        prof, compat = self.dv_src
        if self._dv_out or prof not in (5, 7, 8, 10):
            return None
        enc = next((str(cmd[i + 1]) for i, a in enumerate(cmd[:-1]) if a in ("-e", "--encoder")), "")
        name = f"{prof}.{compat}" if prof in (8, 10) else str(prof)
        if enc in HB_DV_ENCODERS and not self._dv_off and not any(str(a) in ("--no-hdr-dynamic-metadata", "--hdr-dynamic-metadata=hdr10plus") for a in cmd):
            return DolbyVisionLost(name, "lib")
        return DolbyVisionLost(name, "enc") if prof == 5 or (prof == 10 and compat == 0) else None

    def _feed_picture(self, cln):
        """Údaje o obraze z výpisu HandBrake (2.16.0-dev.29, kontrola obrazu po převodu – picture_check)."""
        if "+ encoder: " in cln:
            self.pic_enc = cln.split("+ encoder: ", 1)[1].strip()
            return
        out = "+ " in cln and "scan: " not in cln
        if not out and "scan: " not in cln:
            return
        m = _HB_COLOR_RE.search(cln)
        if m:
            if out:
                self.pic_exp = {}                   # popis výstupu začíná barvami; další průchod ho vypíše znovu
            (self.pic_exp if out else self.pic_src)["cp"] = [int(m.group(1)), int(m.group(2)), int(m.group(3))]
            return
        d = self.pic_exp if out else self.pic_src
        if "mastering display metadata" in cln:
            d["md"] = 1
        elif "content light level:" in cln:
            m = re.search(r"max_cll=(\d+)", cln)
            if m and int(m.group(1)) > 0:
                d["cll"] = 1
        elif "hdr10+ dynamic metadata" in cln:
            d["h10p"] = 1
        else:
            m = _HB_DV_RE.search(cln)
            if m:
                d["dv"] = [int(m.group(2)), int(m.group(3))]

    def feed(self, line):
        cln = str(line or "").strip()
        if not cln:
            return
        if "+ " in cln or "scan: " in cln:
            self._feed_picture(cln)
        m = _HB_DV_RE.search(cln)
        if m and m.group(1) == "+ ":
            self._dv_out = True
        elif m and self.dv_src is None:
            self.dv_src = (int(m.group(2)), int(m.group(3)))
        elif "+ color profile:" in cln:
            self._dv_info, self._dv_out = True, False         # popis výstupu; u dalšího kroku (druhý průchod) znovu
        elif "disabling Dolby Vision" in cln and "libdovi" not in cln:
            self._dv_off = True                     # vypnul ho sám HandBrake (zdroj nemá údaje o mastering displeji)
        elif "libdovi not available" in cln:
            self.dv_nolib = True                    # HandBrakeCLI bez knihovny libdovi (kontrola obrazu: důvod „lib“)
        else:
            m = _HB_LAST_TASK_RE.search(cln)
            if m and self._dv_info and float(m.group(2)) > 0:
                self._started = True                # první snímky jsou hotové → popis výstupu je už celý vypsaný
        self.tail.append(cln)
        if len(self.tail) > HB_TAIL_LINES:
            self.tail.pop(0)
        m = _HB_PROGRESS_RE.search(cln)
        if m:
            try:
                self.max_pct = max(self.max_pct, float(m.group(1)))
            except ValueError:
                pass
        if _HB_ZERO_FRAMES_RE.search(cln):
            self.zero_frames = True
        if "decoder" in cln or "sync: " in cln:
            self._feed_decoder(cln)
            self._feed_sync(cln)
        m = _HB_WORK_RESULT_RE.search(cln)
        if m:
            self.work_result = int(m.group(1))
        if len(self.errors) < HB_ERR_LINES_MAX and _HB_ERR_RE.search(cln) and not _HB_ERR_NOISE_RE.search(cln):
            key = _HB_ERR_PREFIX_RE.sub("", _HB_TS_RE.sub("", cln))[:200]
            if key and key not in self._err_keys:
                self._err_keys.add(key)
                self.errors.append(key)

    def failure_message(self, returncode) -> str:
        """Text chyby: „HandBrake failed (code N).“ (podle začátku Manager pozná selhání HandBrake), chybové řádky,
        které nejsou mezi posledními šesti, a posledních šest řádků jako dřív. Pád HandBrake (2.15.0-dev.16) je
        pojmenovaný: „HandBrake failed (code 3221225477: crash 0xC0000005 access violation).“"""
        last = self.tail[-6:]
        errs = [e for e in self.errors if not any(e in t for t in last)]
        how = hb_exit_text(returncode)
        msg = f"HandBrake failed (code {returncode}: {how})." if how else f"HandBrake failed (code {returncode})."
        if errs:
            msg += " Errors: " + " | ".join(errs)
        return msg + " Log: " + " | ".join(last)

    def hw_decode_start_failure(self) -> bool:
        """C: převod skončil dřív, než zpracoval první snímek, a HandBrake nehlásí nic, co by ukazovalo jinam než na
        start dekodéru nebo kodéru (0 snímků, chyba 3 = nepodařilo se spustit, chyba připojení ke grafice)."""
        if self.max_pct > 0.0:
            return False
        return bool(self.zero_frames or self.work_result == 3 or any(_HB_HWDEV_ERR_RE.search(e) for e in self.errors))


def video_format_label(fmt: str) -> str:
    """„hevc 10-bit“ → „H.265 10-bit“, „h264 8-bit“ → „H.264“ (8 bitů se nepíše)."""
    name, _, bits = str(fmt or "").partition(" ")
    lab = HB_VIDEO_DECODERS.get(name, name.upper())
    return lab if bits in ("", "8-bit") else f"{lab} {bits}"


def hw_decode_known_lossy(hwd, hbo, probe) -> bool:
    """Za běhu, jakmile HandBrake vypíše dekodér: formát, u kterého grafika tohoto počítače vynechává snímky?"""
    return bool(hwd.get("used") and hbo.dec_hw and probe is not None and probe.hwdec_lossy(hwd.get("vendor"), hbo.dec_fmt))


def hw_decode_retry_reason(hwd, hbo, returncode, known=False) -> str:
    """Má se právě skončený převod zopakovat s dekódováním na procesoru? (volají oba workery po prvním pokusu)
    "known" = tenhle formát grafika na tomto počítači čte špatně (převod se zastavil hned po rozpoznání zdroje),
    "start" = dekódování se vůbec nerozběhlo (C, 2.15.0-dev.13), "lost" = grafika vynechala snímky (2.17.0-dev.9),
    "" = ne."""
    if not (hwd or {}).get("used"):
        return ""
    if known:
        return "known"
    if returncode != 0 and hbo.hw_decode_start_failure():
        return "start"
    return "lost" if hbo.frames_lost() else ""


def hw_decode_lost_result(first, hbo) -> dict:
    """Po zopakování s procesorem: čí to byla chyba? first = frames_lost() z pokusu s grafikou, hbo = výpis druhého pokusu.
    who: "source" = zdroj je poškozený, chyby dekodéru hlásí i procesor (n = chyb), "gpu" = procesor je bez chyb a snímků je
    s ním víc (n = kolik jich grafika vynechala z m), "same" = vyšlo totéž, film je v pořádku.
    remember = chybovala jen grafika → formát si zapamatovat, aby se další film nemusel převádět dvakrát."""
    got1, got2 = first.get("got"), hbo.frames_got
    if hbo.dec_errors >= HB_LOST_ERRORS_MIN:
        return {"who": "source", "n": hbo.dec_errors, "m": got2 or 0, "remember": False}
    lost = max(0, got2 - got1) if got1 is not None and got2 is not None else 0
    if lost >= HB_LOST_ERRORS_MIN:
        return {"who": "gpu", "n": lost, "m": got2, "remember": bool(first.get("fmt"))}
    return {"who": "same", "n": 0, "m": got2 or 0, "remember": bool(first.get("fmt")) and (first.get("errors") or 0) >= HB_LOST_ERRORS_MIN}


def hw_decode_lost_estimate(first) -> tuple:
    """(kolik snímků grafika vynechala, z kolika) – odhad po prvním pokusu, než je hotový ten druhý."""
    got, exp = first.get("got"), first.get("exp") or 0
    miss = max(0, exp - got) if got is not None else 0
    return (miss or first.get("errors") or 0), exp


# ==============================================================================
# KONTROLA OBRAZU PO PŘEVODU (2.16.0-dev.29)
# ==============================================================================
# Do 2.16.0-dev.28 kontrola výstupu hlídala jen stopy – Linux workery tak měsíc potichu zahazovaly Dolby Vision. Teď se po
# každém převodu porovná: zdroj (sken HandBrake, řádky „scan: …“) → co HandBrake slíbil zapsat (popis výstupu „+ …“)
# → co v hotovém souboru opravdu je (ffprobe, i RPU a HDR10+ v několika snímcích).
#   Chyba (film se neuloží, úlohu zkusí jiný worker): zmizelo HDR, jiná přenosová křivka nebo barevný prostor, méně bitů,
#     než kodér zapisuje, Dolby Vision bez základu HDR10 (profil 5) bez RPU – špatné barvy na každém zařízení.
#   Upozornění (film se uloží, štítek na kartě a v detailu): chybí Dolby Vision nebo HDR10+ a základ HDR10 je v pořádku,
#     chybí údaje o mastering displeji nebo MaxCLL, HDR v 8 bitech.
# Výsledek jde Manageru v out_tracks["video"] (detail úlohy: Obraz) a upozornění jako odchylky za běhu „pic“.
PIC_SPOTS = (0.05, 0.5, 0.9)        # kde se hledají RPU a HDR10+ ve snímcích (podíl délky filmu), u každého místa 3 snímky
PIC_FRAMES_EACH = 3
_FF_TRC = {"smpte2084": 16, "arib-std-b67": 18, "bt709": 1, "smpte170m": 6, "bt2020-10": 14, "bt2020-12": 15,
           "bt470bg": 5, "bt470m": 4, "smpte240m": 7, "linear": 8, "iec61966-2-1": 13}
_FF_PRIM = {"bt709": 1, "bt470m": 4, "bt470bg": 5, "smpte170m": 6, "smpte240m": 7, "bt2020": 9, "smpte431": 11, "smpte432": 12}
_FF_MAT = {"bt709": 1, "bt470bg": 5, "smpte170m": 6, "bt2020nc": 9, "bt2020c": 10, "ictcp": 14, "ipt-c2": 15}


def pic_trc_class(cp) -> str:
    """Přenosová křivka z barevného profilu [primaries, transfer, matrix] (čísla podle H.273): pq / hlg / sdr, "" = neuvedeno."""
    if not cp or len(cp) < 2 or cp[1] in (0, 2):
        return ""
    return {16: "pq", 18: "hlg"}.get(int(cp[1]), "sdr")


def pic_prim_class(cp) -> str:
    """Barevný prostor: 2020 (HDR a UHD) / 709 (ostatní, i SD – HandBrake je převádí jako HD), "" = neuvedeno."""
    if not cp or cp[0] in (0, 2):
        return ""
    return "2020" if int(cp[0]) == 9 else "709"


def encoder_bit_depth(encoder: str, label: str = "") -> int:
    """Kolik bitů kodér zapisuje: z jména kodéru HandBrakeCLI (x265_10bit, svt_av1_10bit, nvenc_h265_10bit…), jinak z popisu
    výstupu HandBrake („H.265 10-bit (x265)“); ostatní 8."""
    for t in (str(encoder or ""), str(label or "")):
        m = re.search(r"(\d{2})-?bit", t)
        if m:
            return int(m.group(1))
    return 8


def picture_facts(path: str, ffprobe_bin: str = None, spots=PIC_SPOTS) -> dict:
    """Obraz hotového souboru: kodek, bity, barevný profil, HDR10 (mastering display, MaxCLL) a Dolby Vision v kontejneru
    a ve vybraných snímcích počet snímků s RPU Dolby Vision a s HDR10+. {} = soubor nejde přečíst. frames = 0: snímky
    nejde dekódovat (např. AV1 s FFmpeg bez dav1d) – RPU a HDR10+ pak nejde ověřit."""
    fp_b = ffprobe_bin or shutil.which("ffprobe") or shutil.which("ffprobe.exe")
    if not fp_b or not path or not os.path.isfile(path):
        return {}
    try:
        r = subprocess.run([fp_b, "-v", "error", "-select_streams", "v:0", "-show_entries",
                            "stream=codec_name,pix_fmt,color_primaries,color_transfer,color_space:stream_side_data:format=duration",
                            "-of", "json", path], capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=60, creationflags=SubprocFlags())
        d = json.loads(r.stdout or "{}") if r.returncode == 0 else {}
    except Exception:
        return {}
    v = (d.get("streams") or [None])[0]
    if not isinstance(v, dict):
        return {}
    pf = str(v.get("pix_fmt") or "")
    m = re.search(r"p(\d{2})(?:le|be)?$", pf) or re.search(r"^p0(\d{2})", pf)      # yuv420p10le, p010le; yuv420p = 8
    out = {"codec": str(v.get("codec_name") or ""), "bits": int(m.group(1)) if m else 8,
           "cp": [_FF_PRIM.get(str(v.get("color_primaries") or ""), 2), _FF_TRC.get(str(v.get("color_transfer") or ""), 2),
                  _FF_MAT.get(str(v.get("color_space") or ""), 2)],
           "frames": 0, "rpu": 0, "h10p": 0}
    for sd in v.get("side_data_list") or []:
        t = str(sd.get("side_data_type") or "")
        if "Mastering display" in t:
            out["md"] = 1
        elif "Content light level" in t and int(float(sd.get("max_content") or 0)) > 0:
            out["cll"] = 1
        elif "DOVI" in t or "Dolby Vision configuration" in t:
            try:
                out["dv"] = [int(sd.get("dv_profile") or 0), int(sd.get("dv_bl_signal_compatibility_id") or 0)]
            except (TypeError, ValueError):
                out["dv"] = [0, 0]
    try:
        dur = float((d.get("format") or {}).get("duration") or 0)
    except (TypeError, ValueError):
        dur = 0.0
    iv = ",".join(f"{max(0.0, dur * f):.2f}%+#{PIC_FRAMES_EACH}" for f in spots) if dur > 0 else f"%+#{PIC_FRAMES_EACH}"
    try:
        r = subprocess.run([fp_b, "-v", "error", "-select_streams", "v:0", "-read_intervals", iv,
                            "-show_entries", "frame=pts:frame_side_data=side_data_type", "-of", "json", path],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180,
                           creationflags=SubprocFlags())
        frames = json.loads(r.stdout or "{}").get("frames") or [] if r.returncode == 0 else []
    except Exception:
        frames = []
    for f in frames:
        types = [str(x.get("side_data_type") or "") for x in f.get("side_data_list") or [] if isinstance(x, dict)]
        out["frames"] += 1
        out["rpu"] += any("Dolby Vision" in t for t in types)
        out["h10p"] += any("2094-40" in t or "HDR10+" in t for t in types)
    return out


def _pic_short(d: dict, bits: int = 0) -> dict:
    """Krátký popis obrazu pro Managera a web: t = pq / hlg / sdr, p = 2020 / 709, b = bity, md, cll, dv = „8.1“, h10p."""
    if not d:
        return {}
    o = {"t": pic_trc_class(d.get("cp")), "p": pic_prim_class(d.get("cp"))}
    if bits or d.get("bits"):
        o["b"] = int(bits or d.get("bits"))
    for k in ("md", "cll", "h10p"):
        if d.get(k):
            o[k] = 1
    if d.get("dv"):                              # profil 7 (UHD Blu-ray, dvě obrazové stopy) se jmenuje jen číslem
        o["dv"] = "7" if int(d["dv"][0]) == 7 else f"{d['dv'][0]}.{d['dv'][1]}"
    return {k: v for k, v in o.items() if v not in ("", None)}


def picture_label(sh: dict) -> str:
    """„Dolby Vision 8.1 · HDR10 · HDR10+ · 10 bit“, „HLG · 10 bit“, „SDR · 8 bit“ – stejný text ukazuje web."""
    if not sh:
        return ""
    parts = []
    dv = str(sh.get("dv") or "")
    if dv:
        parts.append("Dolby Vision " + (dv[:-2] if dv.endswith(".0") else dv))
    if sh.get("t") == "pq" and not (dv.split(".")[0] in ("5", "10") and dv.endswith(".0")):
        parts.append("HDR10" if sh.get("md") or not dv else "PQ")
    elif sh.get("t") == "hlg":
        parts.append("HLG")
    elif sh.get("t") == "sdr":
        parts.append("SDR")
    if sh.get("h10p"):
        parts.append("HDR10+")
    if sh.get("b"):
        parts.append(f"{sh['b']} bit")
    return " · ".join(parts)


def job_disc_dv(root_item) -> int:
    """Profil Dolby Vision titulu disku ze struktury (Manager, Příprava – HBCluster.disc_dv), jinak 0 (2.16.0-dev.29)."""
    h = (root_item or {}).get("HBCluster") if isinstance(root_item, dict) else None
    try:
        return max(0, int((h or {}).get("disc_dv") or 0))
    except (TypeError, ValueError):
        return 0


def picture_check(hbo, cmd, out_path: str, ffprobe_bin: str = None, disc_dv: int = 0) -> dict:
    """Porovná zdroj, slib HandBrake a hotový soubor (viz začátek oddílu). Vrátí {"level": ok / warn / error / skip,
    "err": [...], "warn": [...], "why": {"dv": off / enc / meta, "h10p": off / enc}, "src", "exp", "out" (krátké popisy),
    "frames"}. skip = HandBrake o obrazu nic nevypsal nebo soubor nejde přečíst – nic se nehlásí.
    disc_dv = převod přímo z disku, který má Dolby Vision ve druhé obrazové stopě (UHD Blu-ray, profil 7): HandBrake ji
    nevidí, ve zdroji je jen HDR10 – zachová ji Pre-Mux (2.16.0-dev.29)."""
    src, exp = dict(getattr(hbo, "pic_src", {}) or {}), dict(getattr(hbo, "pic_exp", {}) or {})
    from_disc = bool(disc_dv) and not src.get("dv") and pic_trc_class(src.get("cp") or exp.get("cp")) == "pq"
    if from_disc:
        src["dv"] = (int(disc_dv), 6)
    if not exp.get("cp"):
        return {"level": "skip"}
    args = [str(a) for a in (cmd or [])]
    enc = next((args[i + 1] for i, a in enumerate(args[:-1]) if a in ("-e", "--encoder")), "")
    depth = encoder_bit_depth(enc, getattr(hbo, "pic_enc", ""))
    out = picture_facts(out_path, ffprobe_bin)
    if not out:
        return {"level": "skip"}
    dyn_off = {"dv": "--no-hdr-dynamic-metadata" in args or "--hdr-dynamic-metadata=hdr10plus" in args,
               "h10p": "--no-hdr-dynamic-metadata" in args or "--hdr-dynamic-metadata=dolbyvision" in args}
    recolor = any(a.startswith("--colorspace") for a in args)
    err, warn, why = [], [], {}
    # 1) HDR a barvy: přesně podle slibu HandBrake (ten už zahrnuje i převod barev filtrem v úloze)
    et, ot = pic_trc_class(exp["cp"]), pic_trc_class(out.get("cp"))
    ep, op = pic_prim_class(exp["cp"]), pic_prim_class(out.get("cp"))
    if et in ("pq", "hlg") and ot != et:
        err.append("hdr")
    elif et == "sdr" and ot in ("pq", "hlg"):
        err.append("trc")
    if ep and op != ep and (ep == "2020" or op == "2020"):
        err.append("prim")
    # 2) bity
    if int(out.get("bits") or 8) < depth:
        err.append("bits")
    elif depth < 10 and pic_trc_class(src.get("cp") or exp["cp"]) in ("pq", "hlg"):
        warn.append("8bit")
    # 3) HDR10: údaje o mastering displeji a MaxCLL (zapíše je každý kodér, píše je do MKV HandBrake sám)
    if (exp.get("md") and not out.get("md")) or (exp.get("cll") and not out.get("cll")):
        warn.append("meta")
    # 4) Dolby Vision. Zdroj bez základu HDR10 (profil 5, AV1 10.0) má bez RPU špatné barvy na každém zařízení → chyba,
    #    i když ho HandBrake zapsat ani neslíbil (pojistka před převodem z dev.28 takový převod zastaví už na začátku)
    sdv, edv = src.get("dv"), exp.get("dv")
    dv_ok = bool(out.get("dv")) and (out["frames"] == 0 or out["rpu"] == out["frames"])
    if sdv and not dv_ok and (sdv[0] == 5 or (sdv[0] == 10 and sdv[1] == 0)) and not recolor:
        err.append("dv5")
    elif sdv and edv and not dv_ok:
        warn.append("dv_lost")
    elif sdv and not edv:
        if dyn_off["dv"] or recolor:
            why["dv"] = "off"
        elif from_disc and enc in HB_DV_ENCODERS:
            why["dv"] = "disc"
            warn.append("dv_disc")
        else:
            why["dv"] = ("lib" if getattr(hbo, "dv_nolib", False) else "enc" if enc not in HB_DV_ENCODERS
                         else "meta" if getattr(hbo, "_dv_off", False) else "lost")
            warn.append("dv_" + why["dv"])
    # 5) HDR10+
    if src.get("h10p"):
        if exp.get("h10p"):
            if out["frames"] and not out["h10p"]:
                warn.append("h10p_lost")
        elif dyn_off["h10p"] or recolor:
            why["h10p"] = "off"
        else:
            why["h10p"] = "enc"
            warn.append("h10p_enc")
    return {"level": "error" if err else ("warn" if warn else "ok"), "err": err, "warn": warn, "why": why,
            "src": _pic_short(src), "exp": _pic_short(exp, depth), "out": _pic_short(out), "frames": out["frames"],
            "rpu": out["rpu"]}


def picture_problem_text(res: dict) -> str:
    """Věty pro log a hlášení chyby: co s obrazem nesedí."""
    exp, out = res.get("exp") or {}, res.get("out") or {}
    words = []
    for c in (res.get("err") or []) + (res.get("warn") or []):
        if c == "prim":
            a, b = (f"BT.{x['p']}" if x.get("p") else "?" for x in (exp, out))
        elif c == "bits":
            a, b = (f"{x.get('b') or '?'} bit" for x in (exp, out))
        else:
            a, b = picture_label(exp) or "?", picture_label(out) or "?"
        words.append(T("pic_issue_" + c, a, b))
    return "; ".join(words)


def with_picture(tracks, res: dict):
    """Skutečné stopy hotového souboru (output_tracks) + výsledek kontroly obrazu pro detail úlohy (out_tracks["video"])."""
    if not isinstance(res, dict) or res.get("level") in (None, "skip"):
        return tracks
    d = dict(tracks) if isinstance(tracks, dict) else {"audio": [], "subs": []}
    d["video"] = {k: res[k] for k in ("src", "exp", "out", "why", "warn", "frames") if res.get(k) not in (None, {}, [])}
    return d


def picture_devs(res: dict) -> list:
    """Upozornění z kontroly obrazu jako odchylky za běhu (štítek na kartě úlohy a v detailu)."""
    return [{"k": "pic", "p": {"why": c}} for c in (res.get("warn") or [])]


def job_error_detail(exc, limit: int = HB_ERROR_DETAIL_MAX) -> str:
    """Text chyby pro Manager (pole error_detail, nejvýš limit znaků). Dlouhé hlášení HandBrake se zkrátí uprostřed –
    začátek (kód, od 2.15.0-dev.16 i pojmenovaný pád, chybové řádky) zůstane, z konce výstupu jen poslední znaky.
    Jinak jako dřív (posledních limit)."""
    if isinstance(exc, HbTooOld):
        return ",".join(exc.need)[:limit]       # co úloha z HandBrake 1.12 potřebuje (2.17.0-dev.1) – Manager to rozepíše
    s = str(exc or "")
    if len(s) <= limit:
        return s
    if isinstance(exc, HandBrakeFailure) and s.startswith("HandBrake failed (code") and " Log: " in s:
        head, tail = s.rsplit(" Log: ", 1)
        sep = " Log: …"
        head_max = max(60, (limit - len(sep)) * 2 // 3)
        if len(head) > head_max:
            head = head[:head_max - 1] + "…"
        keep = limit - len(head) - len(sep)
        return f"{head}{sep}{tail[-keep:]}" if keep > 0 else head[:limit]
    return s[-limit:]


# ==============================================================================
# KROKY HANDBRAKE (2.15.0-dev.17)
# ==============================================================================
# Úloha s hledáním cizojazyčných titulků (Foreign Audio Search) nebo s dvouprůchodovým převodem běží v HandBrake ve víc
# krocích („Encoding: task 1 of 2“, pak „task 2 of 2“) a procenta i ETA HandBrake platí jen pro právě běžící krok – bez
# označení to vypadá, jako by převod začal znovu od nuly. Druh kroku HandBrake zapíše do logu („Starting Task: Subtitle
# Scan“ / „Analysis Pass“ / „Encoding Pass“, libhb/work.c). U části filmu může navíc hledat začátek úseku („Encoding:
# task 1 of 1, Searching for start time, 12.50 %“, test/test.c). Worker krok posílá Manageru (hb_task) a píše do logu;
# web i okno Windows workeru ho ukážou u procent.
_HB_TASK_RE = re.compile(r"Encoding: task (\d+) of (\d+), (Searching for start time, )?(\d+(?:\.\d+)?) %")
_HB_TASK_START_RE = re.compile(r"Starting Task: (Subtitle Scan|Analysis Pass|Encoding Pass)", re.I)
_HB_TASK_ETA_RE = re.compile(r"ETA (\d+h\d+m\d+s)")
HB_TASK_KINDS = {"subtitle scan": "scan", "analysis pass": "analysis", "encoding pass": "encode"}
HB_TASK_LABEL_KEYS = {"scan": "job_step_scan", "analysis": "job_step_analysis", "encode": "job_step_encode",
                      "seek": "job_step_seek"}


class HbTasks:
    """Který krok HandBrake právě běží (2.15.0-dev.17). feed(řádek výstupu) → True, když začal jiný krok."""

    def __init__(self):
        self.kinds = []          # druhy kroků v pořadí řádků „Starting Task“ (krok N = kinds[N-1])
        self.n = 0
        self.total = 0
        self.seek = False        # hledá začátek úseku (část filmu)
        self.pct = 0.0
        self.eta = ""

    def feed(self, line) -> bool:
        s = str(line or "")
        m = _HB_TASK_START_RE.search(s)
        if m:
            self.kinds.append(HB_TASK_KINDS.get(m.group(1).lower(), ""))
            # druh právě běžícího kroku přišel až po jeho prvním řádku postupu → ohlásit znovu, už s druhem
            return self.n > 0 and len(self.kinds) == self.n and self.total > 1
        m = _HB_TASK_RE.search(s)
        if not m:
            return False
        before = (self.n, self.total, self.seek)
        self.n, self.total, self.seek = int(m.group(1)), int(m.group(2)), bool(m.group(3))
        try:
            self.pct = max(0.0, min(100.0, float(m.group(4))))
        except ValueError:
            pass
        me = _HB_TASK_ETA_RE.search(s)
        self.eta = me.group(1) if me else ""
        return (self.n, self.total, self.seek) != before

    def kind(self) -> str:
        if self.seek:
            return "seek"
        if 0 < self.n <= len(self.kinds) and self.kinds[self.n - 1]:
            return self.kinds[self.n - 1]
        return "encode" if self.n and self.n == self.total else ""

    def info(self) -> dict:
        """Pro Manager (pole hb_task): {"n", "of", "kind"}; {} = jediný krok bez hledání začátku (běžný převod)."""
        if self.total > 1 or self.seek:
            return {"n": self.n, "of": self.total, "kind": self.kind()}
        return {}


def hb_task_label(info) -> str:
    """„Hledání titulků 1/2“, „Převod 2/2“, „Hledání začátku úseku“ v jazyce workeru; "" = jediný krok."""
    if not isinstance(info, dict) or not info:
        return ""
    name = T(HB_TASK_LABEL_KEYS.get(str(info.get("kind") or ""), "job_step_other"))
    try:
        n, of = int(info.get("n") or 0), int(info.get("of") or 0)
    except (TypeError, ValueError):
        n = of = 0
    return f"{name} {n}/{of}" if of > 1 else name


HW_DECODE_VENDOR = {"qsv": "intel", "nvdec": "nvidia"}


def hb_version_tuple(ver):
    """„1.11.2“ → (1, 11, 2); noční build, vlastní sestavení nebo „OK“ → None."""
    m = re.match(r"\s*(\d+)\.(\d+)(?:\.(\d+))?", str(ver or ""))
    if not m:
        return None
    return int(m.group(1)), int(m.group(2)), int(m.group(3) or 0)


def hb_cmd_hw_decode(cmd) -> str:
    """qsv / nvdec podle --enable-hw-decoding v příkazu HandBrakeCLI, jinak ""."""
    c = [str(a) for a in (cmd or [])]
    for i, a in enumerate(c):
        if a == "--enable-hw-decoding" and i + 1 < len(c):
            return c[i + 1].strip().lower()
        if a.startswith("--enable-hw-decoding="):
            return a.split("=", 1)[1].strip().lower()
    return ""


def hb_cmd_without_hw_decode(cmd) -> list:
    """Příkaz HandBrakeCLI bez dekódování na grafice (dekóduje procesor, kodér grafiky zůstává)."""
    out, skip = [], False
    for a in (cmd or []):
        if skip:
            skip = False
            continue
        s = str(a)
        if s == "--enable-hw-decoding":
            skip = True
            continue
        if s.startswith("--enable-hw-decoding="):
            continue
        out.append(a)
    return out


def plan_hw_decode(cmd, probe=None):
    """Před spuštěním převodu: (příkaz, info). Dekódování na grafice se vynechá, když na tomto workeru dřív selhalo hned na
    začátku (skipped="failed"). info: dec, vendor, used (převod dekóduje na grafice), skipped."""
    dec = hb_cmd_hw_decode(cmd)
    info = {"dec": dec, "vendor": HW_DECODE_VENDOR.get(dec, ""), "used": bool(dec), "skipped": ""}
    if dec and probe is not None and info["vendor"] and probe.hwdec_failed(info["vendor"]):
        info.update(used=False, skipped="failed")
        return hb_cmd_without_hw_decode(cmd), info
    return list(cmd or []), info


def gpu_vendor_of_encoder(enc) -> str:
    """nvidia / intel / amd podle krátkého názvu kodéru HandBrake (nvenc_*, qsv_*, vce_*), jinak ""."""
    e = str(enc or "").strip().lower()
    for pfx, v in GPU_ENCODER_PREFIX_VENDOR:
        if e.startswith(pfx):
            return v
    return ""


def vce_default_preset(enc) -> str:
    """Předvolba kodéru AMD pro úlohu, která žádnou nemá (2.15.0-dev.16, VCE_DEFAULT_PRESET): ta, kterou HandBrake
    s opravou použije sám. Přijme krátký název (vce_h265_10bit) i zobrazovaný („H.265 10-bit (AMD VCE)“) – HandBrakeCLI
    bere oba. "" = není kodér AMD."""
    e = str(enc or "").strip().lower()
    if not e.startswith("vce_"):
        if "amd vce" not in e:
            return ""
        m = _VCE_DISPLAY_CODEC_RE.search(e)
        if not m:
            return ""
        e = {"av1": "vce_av1", "h265": "vce_h265", "hevc": "vce_h265", "h264": "vce_h264"}[m.group(1).replace(".", "")]
    for pfx, preset in VCE_DEFAULT_PRESET:
        if e.startswith(pfx):
            return preset
    return ""


def job_hw_encoder_name(payload) -> str:
    """Kodér grafiky úlohy (malými písmeny, i zobrazovaný název z GUI), nebo "" pro úlohu na CPU."""
    try:
        it = payload[0] if isinstance(payload, list) and payload else payload
        if not isinstance(it, dict):
            return ""
        jn = it.get("Task") if isinstance(it.get("Task"), dict) else (it.get("Job") if isinstance(it.get("Job"), dict) else it)
        vid = jn.get("Video") if isinstance(jn.get("Video"), dict) else {}
        ui = it.get("uiSettings") if isinstance(it.get("uiSettings"), dict) else {}
        ve = jn.get("VideoEncoder") or vid.get("Encoder") or ui.get("VideoEncoder")
        if isinstance(ve, dict):
            ve = ve.get("ShortName") or ve.get("DisplayName") or ve.get("Name")
        s = str(ve or "").strip().lower()
        return s if any(k in s for k in ("nvenc", "qsv", "vce")) else ""
    except Exception:
        return ""


_ENC_SHORT = (("265", "H.265"), ("hevc", "H.265"), ("264", "H.264"), ("av1", "AV1"), ("vp9", "VP9"), ("vp8", "VP8"), ("ffv1", "FFV1"),
              ("mpeg4", "MPEG-4"), ("mpeg2", "MPEG-2"), ("theora", "Theora"))


def encoder_short_label(enc) -> str:
    """Kodér pro kartu převodu v okně Windows workeru: „x265_10bit“ i „H.265 10-bit (x265)“ → „H.265 10-bit“ (2.16.0-dev.19)."""
    s = re.sub(r"[.\-\s]", "", str(enc or "").lower())
    fam = next((v for k, v in _ENC_SHORT if k in s), "")
    if not fam:
        return str(enc or "").strip()[:24]
    bits = next((b for b in ("12", "10") if b + "bit" in s), "")
    return f"{fam} {bits}-bit" if bits else fam


_CARD_VIDEO_EXTS = frozenset(".mkv .mp4 .m4v .mov .avi .wmv .ts .m2ts .mts .mpg .mpeg .m2v .vob .webm .flv .divx .ogm .ogv .3gp .hevc .264 .265".split())


def job_card_info(payload, rel_source: str = "") -> dict:
    """Údaje úlohy pro kartu v okně Windows workeru (2.16.0-dev.19): název výstupu, zdroj, titul disku (0 = soubor) a kodér.
    rel_source = cesta zdroje v Inputs podle Manageru; u disku se ukáže jeho složka nebo obraz, ne BDMV / STREAM."""
    it = payload[0] if isinstance(payload, list) and payload else payload
    it = it if isinstance(it, dict) else {}
    jn = it.get("Task") if isinstance(it.get("Task"), dict) else (it.get("Job") if isinstance(it.get("Job"), dict) else it)
    ui = it.get("uiSettings") if isinstance(it.get("uiSettings"), dict) else {}
    sv, dv = jn.get("Source"), jn.get("Destination")
    src = str(rel_source or "") or str((sv.get("Path") if isinstance(sv, dict) else sv) or "") or str(ui.get("source") or "")
    dest = str((dv.get("File") if isinstance(dv, dict) else dv) or "") or str(ui.get("destination") or "")
    parts = [x for x in src.replace("\\", "/").split("/") if x]
    disc = False
    for i, x in enumerate(parts):
        if x.lower() in ("bdmv", "video_ts"):
            parts, disc = parts[:i], True
            break
    name = parts[-1] if parts else ""
    ext = os.path.splitext(name)[1].lower()
    disc = disc or ext not in _CARD_VIDEO_EXTS          # složka disku nebo .iso; tečka v názvu složky („Sliver.1993“) nevadí
    stem = os.path.splitext(os.path.basename(dest.replace("\\", "/")))[0] or (name if disc and ext != ".iso" else os.path.splitext(name)[0])
    vid = jn.get("Video") if isinstance(jn.get("Video"), dict) else {}
    enc = jn.get("VideoEncoder") or vid.get("Encoder") or ui.get("VideoEncoder")
    if isinstance(enc, dict):
        enc = enc.get("ShortName") or enc.get("DisplayName") or enc.get("Name")
    return {"title": stem, "src": name, "titul": job_title_number(jn) if disc and name else 0,
            "enc": encoder_short_label(enc) if enc else "", "enc_id": job_hw_encoder_name(payload) or str(enc or "").lower()}


# Knihovny ovladače NVIDIA pro HandBrakeCLI na Linuxu (2.15.0-dev.11). NVIDIA Container Toolkit je dává do kontejneru
# tam, kde je má počítač: na Debianu a Ubuntu do standardní složky, ve WSL 2 do /usr/lib/wsl/drivers/…, jinde třeba do
# /usr/lib64. HandBrakeCLI ze sady nástrojů (staticx) je mimo standardní složky nenačte, i když je zná ldconfig
# (zkouška ve WSL 4. 12. 2026: „Cannot load libnvidia-encode.so.1“, se složkou v LD_LIBRARY_PATH 5 z 5 kodérů NVENC).
# Složky mimo standardní místa proto dostane jen HandBrakeCLI (ne celý worker, ne ostatní nástroje).
NV_DRIVER_LIBS = ("libnvidia-encode.so.1", "libcuda.so.1", "libnvcuvid.so.1")
_STD_LIB_DIRS = frozenset({"/lib", "/usr/lib", "/lib/x86_64-linux-gnu", "/usr/lib/x86_64-linux-gnu",
                           "/lib/aarch64-linux-gnu", "/usr/lib/aarch64-linux-gnu"})
HB_ENV_TTL_S = 300
_HB_ENV_CACHE = {"t": None, "dirs": []}
_HB_LIST_HINT = {}


def _ldconfig_p() -> str:
    lc = shutil.which("ldconfig") or next((c for c in ("/sbin/ldconfig", "/usr/sbin/ldconfig") if os.path.exists(c)), "")
    if not lc:
        return ""
    try:
        return subprocess.run([lc, "-p"], stdin=subprocess.DEVNULL, capture_output=True, text=True, errors="replace",
                              timeout=10).stdout or ""
    except Exception:
        return ""


def nvidia_driver_lib_dirs(ldconfig_out: str = None, wsl_root: str = "/usr/lib/wsl") -> list:
    """Složky s knihovnami ovladače NVIDIA mimo standardní místa systému: nejdřív podle ldconfig, pak WSL 2
    (/usr/lib/wsl/lib a /usr/lib/wsl/drivers/*/ s libnvidia-encode.so.1). [] = není co přidat (i na Windows)."""
    if os.name == "nt":
        return []
    if ldconfig_out is None:
        ldconfig_out = _ldconfig_p()
    dirs = []

    def _add(d):
        d = os.path.normpath(str(d or ""))
        if d and d not in _STD_LIB_DIRS and d not in dirs and os.path.isdir(d):
            dirs.append(d)
    for ln in str(ldconfig_out or "").splitlines():
        m = re.match(r"^\s*(\S+)\s+\(([^)]*)\)\s+=>\s+(\S+)\s*$", ln)
        # jen 64bitové záznamy (x86-64 / AArch64) – 32bitové knihovny by 64bitový HandBrakeCLI stejně nenačetl
        if m and m.group(1) in NV_DRIVER_LIBS and ("x86-64" in m.group(2) or "AArch64" in m.group(2)):
            _add(os.path.dirname(m.group(3)))
    if os.path.isdir(wsl_root):
        _add(os.path.join(wsl_root, "lib"))
        for f in sorted(glob.glob(os.path.join(wsl_root, "drivers", "*", "libnvidia-encode.so.1"))):
            _add(os.path.dirname(f))
    return dirs


def hb_subprocess_env():
    """Prostředí pro spuštění HandBrakeCLI: None = zdědit beze změny (Windows, nebo knihovny NVIDIA jsou na standardním
    místě). Jinak kopie prostředí, kde LD_LIBRARY_PATH začíná složkami z nvidia_driver_lib_dirs() (vlastní hodnota
    z compose zůstane za nimi). Výsledek hledání se drží HB_ENV_TTL_S."""
    if os.name == "nt":
        return None
    now = time.monotonic()
    if _HB_ENV_CACHE["t"] is None or now - _HB_ENV_CACHE["t"] >= HB_ENV_TTL_S:
        try:
            _HB_ENV_CACHE["dirs"] = nvidia_driver_lib_dirs()
        except Exception:
            _HB_ENV_CACHE["dirs"] = []
        _HB_ENV_CACHE["t"] = now
    dirs = list(_HB_ENV_CACHE["dirs"] or [])
    if not dirs:
        return None
    env = dict(os.environ)
    cur = [p for p in str(env.get("LD_LIBRARY_PATH") or "").split(":") if p]
    env["LD_LIBRARY_PATH"] = ":".join(dirs + [p for p in cur if p not in dirs])
    return env


def hb_extra_lib_dirs() -> list:
    """Složky, které hb_subprocess_env() přidává HandBrakeCLI (pro log testu grafiky)."""
    env = hb_subprocess_env()
    if not env:
        return []
    return [d for d in env["LD_LIBRARY_PATH"].split(":") if d in (_HB_ENV_CACHE["dirs"] or [])]


_HB_GPU_TOPIC_RE = re.compile(r"(nvenc|nvdec|cuda|libnvidia|libnvcuvid|qsv|libmfx|onevpl|libvpl|libva|vaapi|\bvce\b|\bamf\b)", re.I)


def hb_gpu_unavailable_hint(text: str) -> str:
    """Řádky z výstupu HandBrakeCLI, proč nenabízí kodéry grafiky („Cannot load libnvidia-encode.so.1“,
    „nvenc: not available“…). "" = žádný takový řádek. Nejvýš dva různé, zkrácené na GPU_WHY_MAX."""
    out = []
    for ln in str(text or "").splitlines():
        t = _HB_LOG_TS_RE.sub("", ln.strip())
        if not t or len(t) > 300 or not _HB_GPU_TOPIC_RE.search(t) or not _GPU_FAIL_RE.search(t):
            continue
        if t not in out:
            out.append(t)
        if len(out) >= 2:
            break
    return "; ".join(out)[:GPU_WHY_MAX]


def hb_list_last_hint(hb_bin: str) -> str:
    """Důvod z posledního hb_list_video_encoders() pro tento HandBrakeCLI (viz hb_gpu_unavailable_hint)."""
    return _HB_LIST_HINT.get(str(hb_bin or ""), "")


def hb_list_video_encoders(hb_bin: str, timeout: float = 45.0):
    """Video kodéry, které HandBrakeCLI na tomto počítači nabízí (`--help` vypíše jen dostupné).
    None = HandBrakeCLI nejde spustit nebo výpis nemá očekávaný tvar. Proč grafiku nenabízí (chybová hláška
    HandBrake o knihovnách grafiky), uloží pro hb_list_last_hint()."""
    if not hb_bin:
        return None
    try:
        p = run_tool([hb_bin, "--help"], stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout,
                     creationflags=SubprocFlags(True), env=hb_subprocess_env())
    except Exception:
        return None
    _HB_LIST_HINT[str(hb_bin)] = hb_gpu_unavailable_hint(decode_console_output(p.stderr or b"") + "\n"
                                                          + decode_console_output(p.stdout or b""))
    txt = decode_console_output(p.stdout or b"")
    out, grab = [], False
    for ln in txt.splitlines():
        if not grab:
            if "--encoder <string>" in ln and "video encoder" in ln.lower():
                grab = True
            continue
        m = re.match(r"^\s{8,}([A-Za-z0-9_]+)\s*$", ln)
        if not m:
            break
        out.append(m.group(1))
    return out if grab else None


def _read_small(path: str) -> str:
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            return f.read(4096).strip()
    except Exception:
        return ""


def _detect_gpu_devices_windows():
    ps = ("$ErrorActionPreference='SilentlyContinue';"
          "@(Get-CimInstance Win32_VideoController | ForEach-Object { [pscustomobject]@{n=[string]$_.Name;"
          "p=[string]$_.PNPDeviceID;d=[string]$_.DriverVersion} }) | ConvertTo-Json -Compress")
    try:
        r = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", ps],
                           stdin=subprocess.DEVNULL, capture_output=True, timeout=30, creationflags=SubprocFlags(True))
        raw = decode_console_output(r.stdout or b"").strip()
        data = json.loads(raw) if raw else []
    except Exception:
        return None
    if isinstance(data, dict):
        data = [data]
    devs = []
    for it in data if isinstance(data, list) else []:
        if not isinstance(it, dict):
            continue
        pnp = str(it.get("p") or "")
        mv = re.search(r"VEN_([0-9A-Fa-f]{4})", pnp)
        md = re.search(r"DEV_([0-9A-Fa-f]{4})", pnp)
        vend = GPU_PCI_VENDORS.get(mv.group(1).lower()) if mv else ""
        if not vend:
            continue
        devs.append({
            "vendor": vend,
            "name": sanitize_display_name(it.get("n"), GPU_VENDOR_NAMES[vend])[:80],
            "driver": str(it.get("d") or "")[:40],
            "id": f"{mv.group(1).lower()}:{md.group(1).lower() if md else ''}",
            "access": True,
        })
    return devs


_GPU_NAMES = None


def gpu_marketing_name(vendor, dev_id, names_path: str = None) -> str:
    """Obchodní název grafiky podle čísla zařízení („3e92“ → „Intel UHD Graphics 630“), "" = neznámé. Linux v kontejneru
    zná u Intelu a AMD jen číslo (Windows dostane název od ovladače, NVIDIA z nvidia-smi). Seznam workers/gpu_names.json
    vzniká z databáze pci.ids skriptem scripts/gpu_names.py (2.15.0-dev.13)."""
    global _GPU_NAMES
    if names_path is not None or _GPU_NAMES is None:
        data = {}
        try:
            with open(names_path or os.path.join(os.path.dirname(os.path.abspath(__file__)), "gpu_names.json"), "r", encoding="utf-8") as f:
                data = json.load(f)
        except Exception:
            data = {}
        table = {v: d for v, d in data.items() if isinstance(d, dict)} if isinstance(data, dict) else {}
        if names_path is not None:
            return str((table.get(str(vendor or "")) or {}).get(str(dev_id or "").lower().replace("0x", "")[-4:], "") or "")
        _GPU_NAMES = table
    return str((_GPU_NAMES.get(str(vendor or "")) or {}).get(str(dev_id or "").lower().replace("0x", "")[-4:], "") or "")


def _detect_gpu_devices_linux(sys_drm: str = "/sys/class/drm", dev_dri: str = "/dev/dri"):
    """Grafiky z /sys (vidí i ty, které kontejner nemá předané) + přístup: /dev/dri/renderD* nebo /dev/nvidia*.
    NVIDIA navíc z nvidia-smi (WSL 2: grafika v /sys není, nvidia-smi do kontejneru dodá NVIDIA Container Toolkit)."""
    devs, seen = [], set()
    have_sys = os.path.isdir(sys_drm)
    cards = []
    if have_sys:
        try:
            cards = sorted(n for n in os.listdir(sys_drm) if re.match(r"^card\d+$", n))
        except Exception:
            have_sys = False
    for card in cards:
        dpath = os.path.join(sys_drm, card, "device")
        ven = _read_small(os.path.join(dpath, "vendor")).lower().replace("0x", "")
        vend = GPU_PCI_VENDORS.get(ven)
        if not vend:
            continue
        pci = os.path.basename(os.path.realpath(dpath))
        if pci in seen:
            continue
        seen.add(pci)
        did = _read_small(os.path.join(dpath, "device")).lower().replace("0x", "")
        drv = os.path.basename(os.path.realpath(os.path.join(dpath, "driver"))) if os.path.exists(os.path.join(dpath, "driver")) else ""
        render = ""
        try:
            render = next((n for n in sorted(os.listdir(os.path.join(dpath, "drm"))) if n.startswith("renderD")), "")
        except Exception:
            pass
        if vend == "nvidia":
            access = os.path.exists("/dev/nvidiactl") or os.path.exists("/dev/nvidia0")
        else:
            access = bool(render) and os.path.exists(os.path.join(dev_dri, render))
        name = (_read_small(os.path.join(dpath, "product_name")) or gpu_marketing_name(vend, did)
                or f"{GPU_VENDOR_NAMES[vend]} GPU [{did}]")
        devs.append({"vendor": vend, "name": sanitize_display_name(name, GPU_VENDOR_NAMES[vend])[:80], "driver": drv[:40],
                     "id": f"{ven}:{did}", "access": bool(access), "pci": pci})
    smi = shutil.which("nvidia-smi")
    if smi:
        try:
            r = subprocess.run([smi, "--query-gpu=name,driver_version,pci.bus_id", "--format=csv,noheader"],
                               stdin=subprocess.DEVNULL, capture_output=True, timeout=15)
            for ln in decode_console_output(r.stdout or b"").splitlines():
                parts = [x.strip() for x in ln.split(",")]
                if len(parts) < 3 or not parts[0]:
                    continue
                bus = parts[2].lower()[-12:]   # 00000000:01:00.0 → 0000:01:00.0
                hit = next((d for d in devs if d["vendor"] == "nvidia" and d.get("pci", "").lower().endswith(bus[-7:])), None)
                if hit:
                    hit.update(name=parts[0][:80], driver=parts[1][:40], access=True)
                else:
                    devs.append({"vendor": "nvidia", "name": parts[0][:80], "driver": parts[1][:40], "id": "10de:",
                                 "access": True, "pci": bus})
        except Exception:
            pass
    if not have_sys and not devs:
        return None     # bez /sys a bez nvidia-smi nejde poznat, jestli grafika je
    return devs


def detect_gpu_devices():
    """Grafiky NVIDIA / Intel / AMD: [{vendor, name, driver, id, access}], None = nepodařilo se zjistit."""
    try:
        return _detect_gpu_devices_windows() if os.name == "nt" else _detect_gpu_devices_linux()
    except Exception:
        return None


def make_gpu_probe_sample(ffmpeg_bin: str, out_path: str, seconds: int = GPU_PROBE_SAMPLE_S) -> bool:
    """Krátké zkušební video (720p, MPEG-4 – dekóduje ho každý HandBrake) vyrobené FFmpegem."""
    if not ffmpeg_bin:
        return False
    cmd = [ffmpeg_bin, "-hide_banner", "-nostdin", "-loglevel", "error", "-f", "lavfi",
           "-i", f"testsrc2=size=1280x720:rate=24:duration={int(seconds)}", "-c:v", "mpeg4", "-q:v", "4",
           "-pix_fmt", "yuv420p", "-an", "-y", out_path]
    try:
        subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, timeout=60, creationflags=SubprocFlags(True))
    except Exception:
        return False
    try:
        return os.path.getsize(out_path) > 1024
    except OSError:
        return False


def _gpu_probe_fail_reason(log_txt: str, rc, vendor: str = "") -> str:
    """Nejkonkrétnější chybový řádek z logu HandBrake (obecné „Encode failed (error N)“ jen když nic jiného není).
    S výrobcem (2.15.0-dev.16) se přeskočí řádky o grafice jiných výrobců („qsv: not available on this system“ u AMD).
    Pád HandBrake: „HandBrake crashed (0xC0000005 access violation) – last line: …“ (poslední řádek logu ukazuje kde)."""
    lines = [_HB_LOG_TS_RE.sub("", ln.strip()) for ln in str(log_txt or "").splitlines() if ln.strip()]
    ex = hb_exit_info(rc)
    if ex:
        what = "crashed" if ex["kind"] == "crash" else "was terminated"
        why = f"HandBrake {what} ({ex['short']})"
        return (f"{why} – last line: {lines[-1]}" if lines else why)[:GPU_WHY_MAX]
    own = _GPU_VENDOR_TOPIC_RE.get(vendor)
    others = [rx for v, rx in _GPU_VENDOR_TOPIC_RE.items() if own is not None and v != vendor]
    generic = ""
    for ln in reversed(lines):
        low = ln.lower()
        if not _GPU_FAIL_RE.search(ln) or "encode done" in low:
            continue
        if others and not own.search(ln) and any(rx.search(ln) for rx in others):
            continue
        if re.match(r"^encode failed\b|^work: ", low):
            generic = generic or ln
            continue
        return ln[:GPU_WHY_MAX]
    return (generic or f"exit code {rc}")[:GPU_WHY_MAX]


def _expected_codec_of_encoder(enc: str) -> str:
    e = str(enc or "").lower()
    if "av1" in e:
        return "av1"
    if "h265" in e or "hevc" in e:
        return "hevc"
    if "h264" in e:
        return "h264"
    return ""


def probe_gpu_encoder(hb_bin: str, enc: str, sample: str, work_dir: str, ffprobe_bin: str = "",
                      qsv_low_power: bool = True, timeout: float = GPU_PROBE_TIMEOUT_S) -> dict:
    """Jeden kodér grafiky: krátký převod zkušebního videa. {"ok": True} nebo {"ok": False, "why": …} (+ "s" = sekundy).
    Projde jen nulový návratový kód + výstup + řádek „+ encoder:“ s grafikou daného výrobce + správný kodek (ffprobe).
    Rychlost se nehlásí: dvousekundové video o skutečné rychlosti nic neřekne (start HandBrake, takty grafiky).
    Pád HandBrake (2.15.0-dev.16): navíc "crash" = kód a popis („0xC0000005 access violation“) – GpuProbe zkusí znovu."""
    vend = gpu_vendor_of_encoder(enc)
    out = os.path.join(work_dir, f"out_{re.sub(r'[^A-Za-z0-9_]', '_', enc)}.mkv")
    try:
        if os.path.exists(out):
            os.remove(out)
    except Exception:
        pass
    cmd = [hb_bin, "-i", sample, "-o", out, "-e", enc, "-b", str(GPU_PROBE_BITRATE_KBPS), "--no-markers"]
    if GPU_PROBE_ENCODER_PRESET.get(vend):
        # AMD (2.15.0-dev.16): HandBrake 1.11.x bez předvolby kodéru spadne – viz GPU_PROBE_ENCODER_PRESET
        cmd += ["--encoder-preset", GPU_PROBE_ENCODER_PRESET[vend]]
    if vend == "intel":
        # stejně jako úlohy z fronty (výchozí předvolba HandBrake „QSV Low Power“, viz HBClusterHW)
        cmd += ["-x", "lowpower=1" if qsv_low_power else "lowpower=0"]
    t0 = time.time()
    try:
        pp = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              creationflags=SubprocFlags(True), env=hb_subprocess_env())
        try:
            out_b, err_b = pp.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            # S10 (2.16.0-dev.16, AUD-2.5g): ukončit celý strom – HandBrakeCLI zabalený staticx běží jako potomek
            # spouštěče a po zabití jen spouštěče (subprocess.run) zůstal běžet na pozadí
            kill_process_tree(pp, wait_s=3.0)
            try:
                pp.communicate(timeout=5)
            except Exception:
                pass
            return {"ok": False, "why": f"timeout {int(timeout)} s"}
        p = subprocess.CompletedProcess(cmd, pp.returncode, out_b, err_b)
    except Exception as e:
        return {"ok": False, "why": str(e)[:GPU_WHY_MAX]}
    log_txt = decode_console_output(p.stderr or b"") + "\n" + decode_console_output(p.stdout or b"")
    secs = round(time.time() - t0, 1)
    m_enc = re.search(r"^\s*(?:\[[\d:]+\]\s*)?\+ encoder:\s*(.+?)\s*$", log_txt, re.M)
    used = (m_enc.group(1) if m_enc else "").strip()
    size = os.path.getsize(out) if os.path.isfile(out) else 0
    if p.returncode != 0 or size < 1024:
        r = {"ok": False, "why": _gpu_probe_fail_reason(log_txt, p.returncode, vend), "s": secs}
        ex = hb_exit_info(p.returncode)
        if ex.get("kind") == "crash":
            r["crash"] = ex["short"]
        elif p.returncode == 0 and r["why"] == "exit code 0":
            r["why"] = "HandBrake finished without an output file"
        return r
    tok = GPU_VENDOR_LOG_TOKEN.get(vend, "")
    if not used or (tok and tok not in used.lower()):
        return {"ok": False, "why": f"encoder used: {used or '?'}"[:GPU_WHY_MAX], "s": secs}
    exp = _expected_codec_of_encoder(enc)
    if ffprobe_bin and exp:
        try:
            r = subprocess.run([ffprobe_bin, "-v", "error", "-select_streams", "v:0", "-show_entries",
                                "stream=codec_name,pix_fmt", "-of", "json", out],
                               stdin=subprocess.DEVNULL, capture_output=True, timeout=30, creationflags=SubprocFlags(True))
            st = ((json.loads(decode_console_output(r.stdout or b"") or "{}").get("streams") or [{}])[0]) if r.returncode == 0 else None
        except Exception:
            st = None
        if isinstance(st, dict) and st.get("codec_name"):
            if st.get("codec_name") != exp:
                return {"ok": False, "why": f"output codec {st.get('codec_name')} (expected {exp})", "s": secs}
            if "10bit" in enc.lower() and "10" not in str(st.get("pix_fmt") or ""):
                return {"ok": False, "why": f"output is not 10-bit ({st.get('pix_fmt')})", "s": secs}
    return {"ok": True, "s": secs}


def _gpu_file_sig(path: str) -> str:
    try:
        st = os.stat(path)
        return f"{int(st.st_size)}:{int(st.st_mtime)}"
    except OSError:
        return ""


def gpu_devices_sig(devs) -> str:
    return "|".join(sorted(f"{d.get('vendor')}:{d.get('id')}:{d.get('driver')}:{int(bool(d.get('access')))}"
                           for d in (devs or []) if isinstance(d, dict)))


def gpu_vendor_rev_sig_part(devs) -> str:
    """Část podpisu testu s revizí testu výrobce (GPU_PROBE_VENDOR_REV) – jen pro výrobce, jehož grafika v počítači je,
    takže po aktualizaci se znovu testují jen počítače s touto grafikou („|amd=2“). Bez takové grafiky ""."""
    have = {d.get("vendor") for d in (devs or []) if isinstance(d, dict)}
    return "".join(f"|{v}={GPU_PROBE_VENDOR_REV[v]}" for v in sorted(GPU_PROBE_VENDOR_REV) if v in have)


class GpuProbe:
    """Test grafiky na pozadí. tools_fn() → (HandBrakeCLI, ffmpeg, ffprobe); busy_fn() → True, když běží úloha
    na grafice (test počká, nepřekáží jí). snapshot() jde do telemetrie jako diag["gpu"]."""

    def __init__(self, store_dir: str, tools_fn, busy_fn=None, log_fn=None, start_delay_s: float = 20.0,
                 detect_fn=None, list_fn=None, probe_fn=None, sample_fn=None, hint_fn=None, libdirs_fn=None):
        self.path = os.path.join(store_dir or ".", GPU_PROBE_FILE)
        self.tools_fn = tools_fn
        self.busy_fn = busy_fn or (lambda: False)
        self.log_fn = log_fn or (lambda m: None)
        self.start_delay_s = float(start_delay_s)
        self.detect_fn = detect_fn or detect_gpu_devices
        self.list_fn = list_fn or hb_list_video_encoders
        self.probe_fn = probe_fn or probe_gpu_encoder
        self.sample_fn = sample_fn or make_gpu_probe_sample
        self.hint_fn = hint_fn or hb_list_last_hint
        self.libdirs_fn = libdirs_fn or hb_extra_lib_dirs
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._stop = False
        self._force = False
        self._thread = None
        self._devices = None
        self._devices_ts = 0.0
        self._state = "pending"
        self._prog = None
        self._waiting_logged = False
        self._listed_ts = None          # poslední dotaz HandBrakeCLI na kodéry mimo test (None = od startu ještě ne)
        self._result = self._load()
        # Low Power pro Quick Sync: výchozí jako HandBrake; Manager posílá své nastavení v ping / jobs/next (2.15).
        # Po restartu workeru platí hodnota z posledního testu, než přijde první odpověď Manageru.
        self._qsv_low_power = bool(self._result.get("qsv_lp", True))

    def _load(self) -> dict:
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                d = json.load(f)
            return d if isinstance(d, dict) and d.get("v") == GPU_PROBE_VERSION else {}
        except Exception:
            return {}

    def _save(self, res: dict):
        try:
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(res, f, ensure_ascii=False)
            os.replace(tmp, self.path)
        except Exception:
            pass

    def start(self):
        if self._thread and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._loop, name="hb-gpu-probe", daemon=True)
        self._thread.start()

    def stop(self):
        self._stop = True
        self._wake.set()

    def set_qsv_low_power(self, value) -> bool:
        """Nastavení „Intel QSV Low Power“ z Manageru (audit 2.14.0, nález 6): test zkouší Quick Sync stejně, jako
        poběží úlohy. Je v podpisu testu (jen u počítače s grafikou Intel), takže změna = nový test. True = změna."""
        if value is None:
            return False
        v = bool(value)
        with self._lock:
            if v == self._qsv_low_power:
                return False
            self._qsv_low_power = v
        self._wake.set()
        return True

    def request_retest(self, local: bool = False):
        """„Otestovat znovu“ z Manageru (local = z okna workeru): test proběhne hned (po dokončení úloh na grafice), i když
        se nic nezměnilo."""
        with self._lock:
            self._force = True
        self.log_fn(T('w_gpu_probe_retest_window' if local else 'w_gpu_probe_retest_requested'))
        self._wake.set()

    def _loop(self):
        if self._wake.wait(self.start_delay_s):
            self._wake.clear()
        while not self._stop:
            try:
                self.tick()
            except Exception as e:
                self.log_fn(T('w_gpu_probe_error', str(e)[:200]))
            if self._wake.wait(60):
                self._wake.clear()

    def _tools(self):
        try:
            hb, ff, fp = self.tools_fn()
        except Exception:
            return "", "", ""

        def _res(b):
            if not b:
                return ""
            if os.path.isfile(str(b)):
                return str(b)
            return shutil.which(str(b)) or ""
        return _res(hb), _res(ff), _res(fp)

    def tick(self, now: float = None) -> bool:
        """Jedno kolo: zjistí změny a případně spustí test. True = test proběhl."""
        now = time.time() if now is None else now
        hb, ff, fp = self._tools()
        with self._lock:
            force = self._force
        if not hb:
            self._set_state("no_hb")
            return False
        if force or self._devices is None or (now - self._devices_ts) >= GPU_DEVICES_RECHECK_S:
            devs = self.detect_fn()
            with self._lock:
                # Jedno selhání zjišťování (None – např. PowerShell pod plnou zátěží nestihl odpovědět) nesmaže
                # předchozí seznam: jinak se podpis změní na „?“ a zpět a test všech kodérů proběhne dvakrát
                # (audit 2.14.0, nález 9). Bez předchozího seznamu zůstává None jako dřív.
                if devs is not None or self._devices is None:
                    self._devices = devs
                self._devices_ts = now
        with self._lock:
            devs = self._devices
            qsv_lp = self._qsv_lp_sig_part(devs)
            lp_now = self._qsv_low_power
        sig = (f"{GPU_PROBE_VERSION}|{os.path.basename(hb)}:{_gpu_file_sig(hb)}|"
               f"{gpu_devices_sig(devs) if devs is not None else '?'}{qsv_lp}{gpu_vendor_rev_sig_part(devs)}")
        failed_before = self._result.get("state") == "error" and (now - float(self._result.get("ts") or 0)) >= GPU_PROBE_ERROR_RETRY_S
        listing_changed = False
        if not force and self._result.get("sig") == sig and not failed_before:
            listing_changed = self._listing_changed(hb, now)
            if not listing_changed:
                self._set_state(self._result.get("state") or "ok")
                return False
        if self.busy_fn():
            self._set_state("waiting")
            if not self._waiting_logged:
                self._waiting_logged = True
                self.log_fn(T('w_gpu_probe_waiting_job'))
            return False
        self._waiting_logged = False
        with self._lock:
            self._force = False
        res = self.run_probe(hb, ff, fp, devs)
        res["sig"] = sig
        res["qsv_lp"] = lp_now
        self._listed_ts = now           # test se HandBrakeCLI právě ptal – další dotaz až za GPU_LIST_RECHECK_S
        with self._lock:
            self._result = res
            self._prog = None
        self._save(res)
        self._set_state(res.get("state") or "ok")
        return True

    def _set_state(self, st: str):
        with self._lock:
            self._state = st

    def _listing_changed(self, hb: str, now: float) -> bool:
        """Nabízí HandBrakeCLI jiné kodéry grafiky než při posledním testu? (2.15.0-dev.11) Ptá se jednou po startu
        workeru (nový kontejner, třeba s předanou grafikou) a pak každých GPU_LIST_RECHECK_S, dokud žádný kodér grafiky
        nefunguje. Při úloze na grafice se neptá. True = výpis se změnil → test znovu, bez klikání v Manageru."""
        res = self._result or {}
        ok_any = any(isinstance(r, dict) and r.get("ok") for r in (res.get("encoders") or {}).values())
        due = self._listed_ts is None or (not ok_any and (now - self._listed_ts) >= GPU_LIST_RECHECK_S)
        if not due or self.busy_fn():
            return False
        self._listed_ts = now
        listed = self.list_fn(hb)
        if listed is None:
            return False
        cands = sorted(e for e in listed if gpu_vendor_of_encoder(e))
        if cands == sorted(res.get("listed") or []):
            return False
        self.log_fn(T('w_gpu_probe_listing_changed', ", ".join(cands) or "—"))
        return True

    def _qsv_lp_sig_part(self, devs) -> str:
        """Část podpisu testu s nastavením Low Power – jen když počítač má grafiku Intel (ostatním se podpis nemění,
        takže kvůli aktualizaci nemusí nic znovu testovat). Volá se pod zámkem."""
        if any(isinstance(d, dict) and d.get("vendor") == "intel" for d in (devs or [])):
            return "|qsvlp=" + ("1" if self._qsv_low_power else "0")
        return ""

    def run_probe(self, hb: str, ff: str, fp: str, devs) -> dict:
        res = {"v": GPU_PROBE_VERSION, "ts": int(time.time()), "devices": list(devs or []), "encoders": {},
               "listed": [], "state": "ok", "why": ""}
        if devs is not None and not devs:
            res["state"] = "no_gpu"
            return res
        libdirs = self.libdirs_fn()
        if libdirs:
            self.log_fn(T('w_gpu_probe_libdirs', ", ".join(libdirs)))
        listed = self.list_fn(hb)
        if listed is None:
            res.update(state="error", why="HandBrakeCLI --help")
            self.log_fn(T('w_gpu_probe_hb_failed'))
            return res
        cands = [e for e in listed if gpu_vendor_of_encoder(e)]
        res["listed"] = cands
        if not cands:
            res["state"] = "no_encoders"
            res["why"] = self.hint_fn(hb)
            if devs:
                self.log_fn(T('w_gpu_probe_no_encoders', ", ".join(d.get("name", "?") for d in devs)))
                if res["why"]:
                    self.log_fn(T('w_gpu_probe_hb_says', res["why"]))
            return res
        if not ff:
            res.update(state="error", why="ffmpeg")
            self.log_fn(T('w_gpu_probe_no_ffmpeg'))
            return res
        self._set_state("running")
        self.log_fn(T('w_gpu_probe_start', len(cands), ", ".join(cands)))
        work = tempfile.mkdtemp(prefix="hb_gpu_probe_")
        try:
            sample = os.path.join(work, "sample.mkv")
            if not self.sample_fn(ff, sample):
                res.update(state="error", why="sample")
                self.log_fn(T('w_gpu_probe_no_sample'))
                return res
            with self._lock:
                qsv_lp = self._qsv_low_power
            for i, enc in enumerate(cands):
                with self._lock:
                    self._prog = [i, len(cands)]
                r = self.probe_fn(hb, enc, sample, work, fp, qsv_low_power=qsv_lp)
                first_crash = ""
                if not r.get("ok") and r.get("crash"):
                    # Pád HandBrake (2.15.0-dev.16): jednou znovu se stejným nastavením – ojedinělý pád ovladače nemá
                    # kodér vyřadit až do dalšího testu. Spadne-li i podruhé, kodér neprošel.
                    first_crash = str(r.get("crash"))
                    self.log_fn(T('w_gpu_probe_item_crash_retry', enc, first_crash))
                    r = self.probe_fn(hb, enc, sample, work, fp, qsv_low_power=qsv_lp)
                    if r.get("ok"):
                        r = dict(r, first_crash=first_crash)
                res["encoders"][enc] = r
                if r.get("ok") and first_crash:
                    self.log_fn(T('w_gpu_probe_item_ok_after_crash', enc, first_crash))
                elif r.get("ok"):
                    self.log_fn(T('w_gpu_probe_item_ok', enc))
                elif r.get("crash") and first_crash:
                    self.log_fn(T('w_gpu_probe_item_crash', enc, r.get("why", "?")))
                else:
                    self.log_fn(T('w_gpu_probe_item_fail', enc, r.get("why", "?")))
        finally:
            shutil.rmtree(work, ignore_errors=True)
        ok_l = [e for e, r in res["encoders"].items() if r.get("ok")]
        self.log_fn(T('w_gpu_probe_done', len(ok_l), len(cands), ", ".join(ok_l) or "—"))
        res["ts"] = int(time.time())
        return res

    # Dekódování na grafice (C, 2.15.0-dev.13): selhalo-li převodu hned na začátku a s procesorem prošel, worker si
    # to pamatuje u výrobce grafiky ve výsledku testu – nový test (jiný HandBrake nebo ovladač, Otestovat znovu)
    # paměť zahodí a dekódování na grafice se zkusí znovu. Uloženo i přes restart workeru.
    def hwdec_failed(self, vendor) -> bool:
        with self._lock:
            return bool(vendor) and vendor in (self._result.get("hwdec_off") or {})

    def note_hwdec_failure(self, vendor, why: str = ""):
        if not vendor:
            return
        with self._lock:
            res = dict(self._result or {})
            off = dict(res.get("hwdec_off") or {})
            off[vendor] = {"ts": int(time.time()), "why": str(why or "")[:GPU_WHY_MAX]}
            res["hwdec_off"] = off
            self._result = res
        self._save(res)

    def clear_hwdec_failure(self, vendor):
        with self._lock:
            res = dict(self._result or {})
            off = dict(res.get("hwdec_off") or {})
            if off.pop(vendor, None) is None:
                return
            res["hwdec_off"] = off
            self._result = res
        self._save(res)

    # Vynechané snímky (2.17.0-dev.9): paměť po formátech („hevc 10-bit“) – jiné formáty grafika čte dál. Zapisuje se, až
    # když převod s procesorem potvrdí, že chyba byla v grafice; platí stejně dlouho jako hwdec_off.
    # Platí pro každý převod toho formátu, i když to u dalšího může projít: je to náhodné. Měření 23. 12. 2026 (Quick Sync,
    # 4K H.265, tentýž film): ze sedmi převodů ztratilo snímky pět, od začátku filmu i od prostředka, HandBrake 1.11.2 i 1.12.
    def hwdec_lossy(self, vendor, fmt) -> bool:
        with self._lock:
            return bool(vendor and fmt) and fmt in ((self._result.get("hwdec_fmt") or {}).get(vendor) or {})

    def note_hwdec_lossy(self, vendor, fmt, lost: int = 0, total: int = 0):
        if not vendor or not fmt:
            return
        with self._lock:
            res = dict(self._result or {})
            allf = {v: dict(f) for v, f in (res.get("hwdec_fmt") or {}).items() if isinstance(f, dict)}
            allf.setdefault(vendor, {})[str(fmt)[:40]] = {"ts": int(time.time()), "lost": int(lost), "total": int(total)}
            res["hwdec_fmt"] = allf
            self._result = res
        self._save(res)

    def devices(self):
        """Poslední zjištěné grafiky (kopie), None = ještě nezjištěno / nejde zjistit."""
        with self._lock:
            return None if self._devices is None else [dict(d) for d in self._devices]

    def verified_encoders(self) -> list:
        with self._lock:
            encs = dict(self._result.get("encoders") or {})
        return sorted(e for e, r in encs.items() if isinstance(r, dict) and r.get("ok"))

    def snapshot(self) -> dict:
        """Stručný stav pro Manager (diag["gpu"]): grafiky, ověřené / neúspěšné kodéry, stav testu."""
        with self._lock:
            res = self._result or {}
            devs = self._devices if self._devices is not None else res.get("devices")
            out = {
                "v": GPU_PROBE_VERSION,
                "state": self._state,
                "ts": int(res.get("ts") or 0),
                "devices": [{k: d.get(k) for k in ("vendor", "name", "driver", "access")} for d in (devs or []) if isinstance(d, dict)],
                "encoders": {},
            }
            for e, r in (res.get("encoders") or {}).items():
                if not isinstance(r, dict):
                    continue
                if r.get("ok"):
                    out["encoders"][e] = {"ok": True}
                else:
                    out["encoders"][e] = {"ok": False, "why": str(r.get("why") or "")[:GPU_WHY_MAX]}
            if res.get("why"):
                out["why"] = str(res.get("why"))[:GPU_WHY_MAX]
            if self._prog:
                out["prog"] = list(self._prog)
            # Dekóduje procesor místo grafiky (2.15.0-dev.13): „failed“ = dekódování na grafice tu selhalo. Karta to ukáže,
            # když je dekódování zapnuté. „lost“ (2.17.0-dev.9) = jen vyjmenované formáty, u kterých grafika vynechávala snímky.
            hwdec = {}
            for v, f in (res.get("hwdec_fmt") or {}).items():
                if v in GPU_VENDOR_NAMES and isinstance(f, dict) and f:
                    hwdec[v] = {"off": True, "why": "lost", "fmt": sorted({video_format_label(x) for x in f})[:6]}
            for v in (res.get("hwdec_off") or {}):
                if v in GPU_VENDOR_NAMES:
                    hwdec[v] = {"off": True, "why": "failed"}
            if hwdec:
                out["hwdec"] = hwdec
        return out


# ==============================================================================
# VYTÍŽENÍ GRAFIKY (2.14): jako CPU a RAM – celé grafiky („systém“) a převodů HB Clusteru („HB“)
# ==============================================================================
# Windows: čítače výkonu „GPU Engine“ (stejné jako Správce úloh: vytížení = nejvytíženější část grafiky,
# např. 3D nebo kodér videa), názvy grafik přes DXGI v samostatném procesu (chyba ho nesloží celý worker).
# Linux: NVIDIA nvidia-smi, AMD /sys …/gpu_busy_percent; podíl převodů HB z /proc/<pid>/fdinfo (Intel, AMD).
# Intel na Linuxu: celkové vytížení z čítačů i915 (perf) jen s oprávněním PERFMON (cap_add, 2.15) – jinak jen podíl HB.
GPU_LOAD_INTERVAL_S = 4.0
GPU_LOAD_STALE_S = 30.0
GPU_WIN_ADAPTERS_REFRESH_S = 1800
_PDH_ENG_RE = re.compile(r"pid_(\d+)_luid_(0x[0-9a-f]+_0x[0-9a-f]+)_phys_(\d+)_eng_(\d+)_engtype_(.*)$", re.I)
_PDH_MEM_RE = re.compile(r"luid_(0x[0-9a-f]+_0x[0-9a-f]+)_phys_(\d+)$", re.I)
_PDH_MORE_DATA = 0x800007D2
_PDH_FMT_DOUBLE = 0x00000200
_PDH_FMT_NOCAP100 = 0x00008000

_DXGI_ADAPTERS_CODE = r'''
import ctypes, json
from ctypes import wintypes as W
class LUID(ctypes.Structure): _fields_ = [("Low", W.DWORD), ("High", W.LONG)]
class DESC1(ctypes.Structure): _fields_ = [("Description", W.WCHAR * 128), ("VendorId", W.UINT), ("DeviceId", W.UINT),
    ("SubSysId", W.UINT), ("Revision", W.UINT), ("DedicatedVideoMemory", ctypes.c_size_t), ("DedicatedSystemMemory", ctypes.c_size_t),
    ("SharedSystemMemory", ctypes.c_size_t), ("AdapterLuid", LUID), ("Flags", W.UINT)]
class GUID(ctypes.Structure): _fields_ = [("a", W.DWORD), ("b", W.WORD), ("c", W.WORD), ("d", ctypes.c_ubyte * 8)]
iid = GUID(0x770AAE78, 0xF26F, 0x4DBA, (ctypes.c_ubyte * 8)(0xA8, 0x29, 0x25, 0x3C, 0x83, 0xD1, 0xB3, 0x87))
dxgi = ctypes.WinDLL("dxgi.dll")
dxgi.CreateDXGIFactory1.restype = ctypes.c_long
fac = ctypes.c_void_p()
out = []
if dxgi.CreateDXGIFactory1(ctypes.byref(iid), ctypes.byref(fac)) == 0 and fac.value:
    vt = ctypes.cast(ctypes.cast(fac, ctypes.POINTER(ctypes.c_void_p))[0], ctypes.POINTER(ctypes.c_void_p))
    enum1 = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, W.UINT, ctypes.POINTER(ctypes.c_void_p))(vt[12])
    for i in range(16):
        ad = ctypes.c_void_p()
        if enum1(fac, i, ctypes.byref(ad)) != 0 or not ad.value:
            break
        avt = ctypes.cast(ctypes.cast(ad, ctypes.POINTER(ctypes.c_void_p))[0], ctypes.POINTER(ctypes.c_void_p))
        d = DESC1()
        if ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(DESC1))(avt[10])(ad, ctypes.byref(d)) == 0:
            out.append({"name": d.Description, "ven": "%04x" % d.VendorId, "luid": "0x%08x_0x%08x" % (d.AdapterLuid.High & 0xFFFFFFFF, d.AdapterLuid.Low),
                        "vram": int(d.DedicatedVideoMemory), "sw": bool(d.Flags & 2)})
        ctypes.WINFUNCTYPE(W.ULONG, ctypes.c_void_p)(avt[2])(ad)
    ctypes.WINFUNCTYPE(W.ULONG, ctypes.c_void_p)(vt[2])(fac)
# Typ adaptéru z jádra Windows (D3DKMT): Vzdálená plocha (a jiné virtuální displeje) má vlastní adaptér, který DXGI hlásí
# pod jménem karty, jež za něj kreslí – sám nekreslí (bez Render) a je to nepřímý displej (IndirectDisplay).
class KAI(ctypes.Structure): _fields_ = [("hAdapter", W.UINT), ("AdapterLuid", LUID), ("NumOfSources", W.ULONG), ("bPrecise", W.BOOL)]
class KEA2(ctypes.Structure): _fields_ = [("NumAdapters", W.ULONG), ("pAdapters", ctypes.POINTER(KAI))]
class KQAI(ctypes.Structure): _fields_ = [("hAdapter", W.UINT), ("Type", ctypes.c_int), ("pData", ctypes.c_void_p), ("Size", W.UINT)]
class KCA(ctypes.Structure): _fields_ = [("hAdapter", W.UINT)]
kt = {}
try:
    gdi = ctypes.WinDLL("gdi32.dll")
    e = KEA2()
    if (gdi.D3DKMTEnumAdapters2(ctypes.byref(e)) & 0xFFFFFFFF) in (0, 0xC0000023) and 0 < e.NumAdapters <= 64:
        arr = (KAI * e.NumAdapters)()
        e.pAdapters = arr
        if (gdi.D3DKMTEnumAdapters2(ctypes.byref(e)) & 0xFFFFFFFF) == 0:
            for k in range(min(e.NumAdapters, 64)):
                ka = arr[k]
                tv = W.UINT(0)
                q = KQAI(ka.hAdapter, 15, ctypes.cast(ctypes.byref(tv), ctypes.c_void_p), ctypes.sizeof(tv))   # KMTQAITYPE_ADAPTERTYPE
                if (gdi.D3DKMTQueryAdapterInfo(ctypes.byref(q)) & 0xFFFFFFFF) == 0:
                    kt["0x%08x_0x%08x" % (ka.AdapterLuid.High & 0xFFFFFFFF, ka.AdapterLuid.Low)] = int(tv.value)
                gdi.D3DKMTCloseAdapter(ctypes.byref(KCA(ka.hAdapter)))
except Exception:
    kt = {}
for a in out:
    t = kt.get(a["luid"])
    if t is not None:
        a["render"], a["indirect"] = bool(t & 1), bool(t & 64)
print(json.dumps(out))
'''


def windows_gpu_adapters():
    """Grafické adaptéry z DXGI: [{name, ven, luid, vram, sw, render?, indirect?}] (luid ve tvaru čítačů výkonu), None = nejde zjistit.
    render / indirect jsou z jádra Windows (D3DKMT) – chybí, když se ho nejde zeptat."""
    if os.name != "nt":
        return None
    exe_dir = os.path.dirname(sys.executable or "")
    py = os.path.join(exe_dir, "python.exe")
    if not os.path.isfile(py):
        py = sys.executable
    try:
        r = subprocess.run([py, "-I", "-c", _DXGI_ADAPTERS_CODE], stdin=subprocess.DEVNULL, capture_output=True, timeout=30,
                           creationflags=SubprocFlags(True))
        data = json.loads(decode_console_output(r.stdout or b"").strip() or "null")
    except Exception:
        return None
    return [a for a in data if isinstance(a, dict)] if isinstance(data, list) else None


class _PdhValueU(ctypes.Union):
    _fields_ = [("longValue", ctypes.c_long), ("doubleValue", ctypes.c_double), ("largeValue", ctypes.c_longlong),
                ("strValue", ctypes.c_void_p)]


class _PdhValue(ctypes.Structure):
    _fields_ = [("CStatus", ctypes.c_ulong), ("u", _PdhValueU)]


class _PdhItem(ctypes.Structure):
    _fields_ = [("szName", ctypes.c_wchar_p), ("FmtValue", _PdhValue)]


_pdh_dll = None


def _pdh():
    global _pdh_dll
    if _pdh_dll is None:
        d = ctypes.WinDLL("pdh.dll")
        H = ctypes.c_void_p
        d.PdhOpenQueryW.argtypes = [ctypes.c_wchar_p, ctypes.c_size_t, ctypes.POINTER(H)]
        d.PdhAddEnglishCounterW.argtypes = [H, ctypes.c_wchar_p, ctypes.c_size_t, ctypes.POINTER(H)]
        d.PdhCollectQueryData.argtypes = [H]
        d.PdhGetFormattedCounterArrayW.argtypes = [H, ctypes.c_ulong, ctypes.POINTER(ctypes.c_ulong),
                                                   ctypes.POINTER(ctypes.c_ulong), ctypes.c_void_p]
        d.PdhCloseQuery.argtypes = [H]
        for fn in ("PdhOpenQueryW", "PdhAddEnglishCounterW", "PdhCollectQueryData", "PdhGetFormattedCounterArrayW", "PdhCloseQuery"):
            getattr(d, fn).restype = ctypes.c_long
        _pdh_dll = d
    return _pdh_dll


def _pdh_array(d, hc) -> list:
    size, count = ctypes.c_ulong(0), ctypes.c_ulong(0)
    fmt = _PDH_FMT_DOUBLE | _PDH_FMT_NOCAP100
    st = d.PdhGetFormattedCounterArrayW(hc, fmt, ctypes.byref(size), ctypes.byref(count), None) & 0xFFFFFFFF
    if st != _PDH_MORE_DATA or not size.value:
        return []
    buf = (ctypes.c_byte * size.value)()
    if d.PdhGetFormattedCounterArrayW(hc, fmt, ctypes.byref(size), ctypes.byref(count), buf) != 0:
        return []
    items = ctypes.cast(buf, ctypes.POINTER(_PdhItem))
    out = []
    for i in range(count.value):
        it = items[i]
        if it.FmtValue.CStatus in (0, 1) and it.szName:
            out.append((it.szName, float(it.FmtValue.u.doubleValue)))
    return out


def pdh_sample_gpu(wait_s: float = 1.0):
    """Jeden vzorek čítačů „GPU Engine“ (vytížení) a „GPU Adapter Memory“ (vyhrazená paměť) – dvě měření s odstupem.
    (engines [(instance, %)], memory [(instance, bajty)]) nebo None."""
    if os.name != "nt":
        return None
    d = _pdh()
    hq, he, hm = ctypes.c_void_p(), ctypes.c_void_p(), ctypes.c_void_p()
    if d.PdhOpenQueryW(None, 0, ctypes.byref(hq)) != 0:
        return None
    try:
        if d.PdhAddEnglishCounterW(hq, "\\GPU Engine(*)\\Utilization Percentage", 0, ctypes.byref(he)) != 0:
            return None
        mem_ok = d.PdhAddEnglishCounterW(hq, "\\GPU Adapter Memory(*)\\Dedicated Usage", 0, ctypes.byref(hm)) == 0
        d.PdhCollectQueryData(hq)
        time.sleep(max(0.2, float(wait_s)))
        if d.PdhCollectQueryData(hq) != 0:
            return None
        return _pdh_array(d, he), (_pdh_array(d, hm) if mem_ok else [])
    finally:
        d.PdhCloseQuery(hq)


def gpu_load_from_pdh(engines, memory, adapters, hb_pids) -> list:
    """Z čítačů výkonu vytížení každé grafiky (jako Správce úloh: nejvytíženější část grafiky; každá část = součet procesů),
    podíl procesů HB (hb_pids) a kodéru videa. adapters = windows_gpu_adapters() nebo None."""
    per = {}
    for name, val in engines or []:
        m = _PDH_ENG_RE.search(str(name))
        if not m:
            continue
        pid, luid, key, etype = int(m.group(1)), m.group(2).lower(), (m.group(3), m.group(4)), m.group(5)
        eng = per.setdefault(luid, {}).setdefault(key, [0.0, 0.0, etype.lower()])
        v = max(0.0, float(val))
        eng[0] += v
        if pid in hb_pids:
            eng[1] += v
    mem = {}
    for name, val in memory or []:
        m = _PDH_MEM_RE.search(str(name))
        if m:
            mem[m.group(1).lower()] = mem.get(m.group(1).lower(), 0.0) + max(0.0, float(val))
    if adapters:
        # Bez softwarového adaptéru a bez virtuálních displejů (Vzdálená plocha: DXGI ho hlásí jménem skutečné karty → karta 2×)
        cand = [a for a in adapters if not a.get("sw") and GPU_PCI_VENDORS.get(str(a.get("ven") or "").lower())
                and not a.get("indirect") and a.get("render") is not False]
    else:
        cand = [{"name": f"GPU {i + 1}", "ven": "", "luid": luid, "vram": 0} for i, luid in enumerate(sorted(per))]
    out, seen = [], set()
    for a in cand:
        luid = str(a.get("luid") or "").lower()
        if not luid or luid in seen:
            continue
        seen.add(luid)
        engs = per.get(luid, {})
        vend = GPU_PCI_VENDORS.get(str(a.get("ven") or "").lower(), "")
        ent = {"vendor": vend, "name": sanitize_display_name(a.get("name"), GPU_VENDOR_NAMES.get(vend, "GPU"))[:80],
               "util": round(min(100.0, max([e[0] for e in engs.values()], default=0.0)), 1),
               "hb": round(min(100.0, max([e[1] for e in engs.values()], default=0.0)), 1)}
        encs = [e[0] for e in engs.values() if "encode" in e[2] or "codec" in e[2]]
        if encs:
            ent["enc"] = round(min(100.0, max(encs)), 1)
        vram = int(a.get("vram") or 0)
        if vram >= 512 * 1024 * 1024:
            ent["mem_total_gb"] = round(vram / 1024 ** 3, 1)
            if luid in mem:
                ent["mem_used_gb"] = round(mem[luid] / 1024 ** 3, 2)
        out.append(ent)
    return out


# Intel na Linuxu – celkové vytížení grafiky z čítačů i915 (PMU v jádře, stejné jako intel_gpu_top): čas, kdy byla
# zaneprázdněná každá část grafiky (3D, video, video enhance…). Systémové čítače smí kontejner číst jen s oprávněním
# PERFMON (compose: cap_add: [PERFMON], jádro 5.8+); bez něj perf_event_open selže a karta ukáže jen podíl převodů HB.
I915_PMU_RETRY_S = 600
I915_PMU_PARANOID_CHECK_S = 5     # 2.15.0-dev.15: blokuje-li čítače počítač (perf_event_paranoid ≥ 3), hodnotu hlídat často
CAP_SYS_ADMIN_BIT = 21
CAP_PERFMON_BIT = 38


def proc_cap_eff(proc_root: str = "/proc"):
    """Efektivní oprávnění (capabilities) tohoto procesu z /proc/self/status (CapEff, šestnáctkově) → int; None = nejde zjistit."""
    try:
        with open(os.path.join(proc_root, "self", "status"), "r", encoding="utf-8", errors="replace") as f:
            for ln in f:
                if ln.startswith("CapEff:"):
                    return int(ln.split(":", 1)[1].strip(), 16)
    except Exception:
        pass
    return None


def perf_event_paranoid(proc_root: str = "/proc"):
    """kernel.perf_event_paranoid počítače (kontejner ho vidí v /proc/sys) → int; None = nejde zjistit.
    Jádro Linux má výchozí 2; Debian 3 – pak čítače dostane jen proces s CAP_SYS_ADMIN, samotné PERFMON nestačí."""
    try:
        return int(_read_small(os.path.join(proc_root, "sys", "kernel", "perf_event_paranoid")).strip())
    except Exception:
        return None
_PERF_EVENT_OPEN_NR = {"x86_64": 298, "aarch64": 241}


class _PerfEventAttr(ctypes.Structure):
    _fields_ = [("type", ctypes.c_uint32), ("size", ctypes.c_uint32), ("config", ctypes.c_uint64),
                ("sample_period", ctypes.c_uint64), ("sample_type", ctypes.c_uint64), ("read_format", ctypes.c_uint64),
                ("flags", ctypes.c_uint64), ("wakeup_events", ctypes.c_uint32), ("bp_type", ctypes.c_uint32),
                ("config1", ctypes.c_uint64), ("config2", ctypes.c_uint64)]


def perf_open_counter(pmu_type: int, config: int, cpu: int) -> int:
    """Otevře systémový čítač (pid -1, daný procesor) – vrátí fd, jinak OSError (bez oprávnění EACCES / EPERM)."""
    nr = _PERF_EVENT_OPEN_NR.get(os.uname().machine)
    if nr is None:
        raise OSError(errno.ENOSYS, "perf_event_open: unsupported architecture")
    libc = ctypes.CDLL(None, use_errno=True)
    attr = _PerfEventAttr()
    attr.type, attr.size, attr.config = int(pmu_type), ctypes.sizeof(_PerfEventAttr), int(config)
    fd = libc.syscall(nr, ctypes.byref(attr), ctypes.c_int(-1), ctypes.c_int(int(cpu)), ctypes.c_int(-1), ctypes.c_ulong(0))
    if fd < 0:
        e = ctypes.get_errno()
        raise OSError(e, os.strerror(e))
    return fd


def perf_read_counter(fd: int) -> int:
    data = os.read(fd, 8)
    if len(data) != 8:
        raise OSError(errno.EIO, "short read")
    return struct.unpack("=Q", data)[0]


class IntelPmuLoad:
    """Celkové vytížení grafiky Intel (i915) z čítačů perf: util(pci) → % (nejvytíženější část grafiky), None = nejde
    (bez oprávnění PERFMON, jiný ovladač než i915, první vzorek). Nepovedené otevření se zkusí znovu za 10 minut."""

    def __init__(self, sys_root: str = "/sys", open_fn=None, read_fn=None, close_fn=None, clock=None,
                 caps_fn=None, paranoid_fn=None):
        self.sys_root = sys_root
        self.open_fn = open_fn or perf_open_counter
        self.read_fn = read_fn or perf_read_counter
        self.close_fn = close_fn or os.close
        self.clock = clock or time.monotonic_ns
        self.caps_fn = caps_fn or proc_cap_eff
        self.paranoid_fn = paranoid_fn or perf_event_paranoid
        self._fds = {}       # pci → [(část grafiky, fd)]
        self._failed = {}    # pci → kdy selhalo otevření (ns)
        self._prev = {}      # (pci, část) → (ns zaneprázdnění, čas)
        self._par_checked = {}   # pci → kdy naposledy kontrolována hodnota perf_event_paranoid (ns)
        self.last_error = {}
        # pci → proč nejde celkové vytížení (2.15.0-dev.15 – karta workeru ukáže jen chybějící krok):
        #   "perfmon"  kontejneru chybí oprávnění PERFMON (compose cap_add; s paranoid ≥ 3 navíc krok na počítači)
        #   "paranoid" PERFMON má, ale počítač čítače blokuje (perf_event_paranoid ≥ 3 – Debian)
        #   "other"    PERFMON má, počítač je povoluje, přesto odmítnuto (AppArmor, SELinux, přemapování uživatelů…)
        #   "unsupported" čítače nejsou (ovladač xe, starší jádro) – žádný návod
        self.reason = {}
        self.paranoid = {}   # pci → hodnota perf_event_paranoid při posledním odmítnutí (None = nejde zjistit)

    def _why_refused(self, pci: str) -> str:
        """Odmítnuté čítače (EACCES / EPERM): chybí PERFMON v kontejneru, nebo je blokuje počítač?"""
        caps = None
        par = None
        try:
            caps = self.caps_fn()
        except Exception:
            pass
        try:
            par = self.paranoid_fn()
        except Exception:
            pass
        self.paranoid[pci] = par if isinstance(par, int) else None
        if caps is None:
            return "perfmon"                      # oprávnění nejde přečíst → jako dřív: nabídnout PERFMON
        if not caps & ((1 << CAP_PERFMON_BIT) | (1 << CAP_SYS_ADMIN_BIT)):
            return "perfmon"
        if isinstance(par, int) and par >= 3 and not caps & (1 << CAP_SYS_ADMIN_BIT):
            return "paranoid"
        return "other"

    def _pmu_dir(self, pci: str) -> str:
        # Integrovaná grafika (přesně 0000:00:02.0) má PMU „i915“, ostatní „i915_0000_03_00.0“ (jádro nahradí dvojtečky)
        name = "i915" if pci == "0000:00:02.0" else "i915_" + pci.replace(":", "_")
        return os.path.join(self.sys_root, "bus", "event_source", "devices", name)

    def _open(self, pci: str) -> list:
        d = self._pmu_dir(pci)
        typ = int(_read_small(os.path.join(d, "type")))
        cpu = int(re.split(r"[,-]", _read_small(os.path.join(d, "cpumask")) or "0")[0] or 0)
        fds = []
        try:
            for f in sorted(os.listdir(os.path.join(d, "events"))):
                if not f.endswith("-busy"):          # rcs0-busy, vcs0-busy, vecs0-busy… (ne .unit / .scale)
                    continue
                m = re.search(r"config=(0x[0-9a-fA-F]+|\d+)", _read_small(os.path.join(d, "events", f)))
                if m:
                    fds.append((f[:-5], self.open_fn(typ, int(m.group(1), 0), cpu)))
        except Exception:
            for _, fd in fds:
                try:
                    self.close_fn(fd)
                except Exception:
                    pass
            raise
        if not fds:
            raise OSError(errno.ENOENT, "no i915 busy counters")
        return fds

    def util(self, pci: str):
        pci = str(pci or "").lower()
        if not pci:
            return None
        now = self.clock()
        if pci not in self._fds:
            t = self._failed.get(pci)
            if t is not None and now - t < I915_PMU_RETRY_S * 1_000_000_000:
                # Blokuje-li čítače jen počítač (paranoid ≥ 3), stačí na něm hodnotu snížit – zkusit hned, jak klesne,
                # ne až za 10 minut (karta pak do minuty ukáže celkové vytížení bez restartu workeru).
                if self.reason.get(pci) != "paranoid":
                    return None
                last = self._par_checked.get(pci, t)
                if now - last < I915_PMU_PARANOID_CHECK_S * 1_000_000_000:
                    return None
                self._par_checked[pci] = now
                try:
                    par = self.paranoid_fn()
                except Exception:
                    par = None
                if not isinstance(par, int) or par >= 3:
                    return None
            try:
                self._fds[pci] = self._open(pci)
                self._failed.pop(pci, None)
                self.reason.pop(pci, None)
                self.paranoid.pop(pci, None)
                self._par_checked.pop(pci, None)
            except Exception as e:
                self._failed[pci] = now
                self._par_checked[pci] = now
                self.last_error[pci] = str(e)[:120]
                # Bez oprávnění vrátí perf_event_open EACCES / EPERM (2.15.0-dev.13: karta nabídne „Jak zapnout“;
                # 2.15.0-dev.15: rozliší, jestli chybí PERFMON v kontejneru, nebo čítače blokuje počítač).
                # Chybějící PMU (ovladač xe, starší jádro) PERFMON nespraví → „unsupported“, žádný návod.
                if getattr(e, "errno", None) in (errno.EACCES, errno.EPERM):
                    self.reason[pci] = self._why_refused(pci)
                else:
                    self.reason[pci] = "unsupported"
                    self.paranoid.pop(pci, None)
                return None
        best = None
        for eng, fd in list(self._fds[pci]):
            try:
                ns = self.read_fn(fd)
            except Exception as e:
                self.close(pci)
                self._failed[pci] = now
                self.last_error[pci] = str(e)[:120]
                return None
            prev = self._prev.get((pci, eng))
            self._prev[(pci, eng)] = (ns, now)
            if prev and now > prev[1] and ns >= prev[0]:
                pct = (ns - prev[0]) / (now - prev[1]) * 100.0
                best = pct if best is None else max(best, pct)
        return None if best is None else round(min(100.0, max(0.0, best)), 1)

    def close(self, pci: str = None):
        for k in ([pci] if pci else list(self._fds)):
            for _, fd in self._fds.pop(k, []) or []:
                try:
                    self.close_fn(fd)
                except Exception:
                    pass
            for key in [x for x in self._prev if x[0] == k]:
                self._prev.pop(key, None)


def read_drm_fdinfo(pids, proc_root: str = "/proc") -> dict:
    """Čítače práce grafiky od procesů (Linux DRM fdinfo): {(pdev, client): {"ns": {část: ns}, "cap": {…}, "cyc": {…}, "tot": {…}}}.
    i915 / amdgpu hlásí ns na část grafiky (render, video, enc…), xe počítá cykly."""
    clients = {}
    for pid in pids or ():
        base = os.path.join(proc_root, str(pid), "fdinfo")
        try:
            fds = os.listdir(base)
        except Exception:
            continue
        for fd in fds:
            try:
                with open(os.path.join(base, fd), "r", encoding="utf-8", errors="replace") as f:
                    txt = f.read(8192)
            except Exception:
                continue
            if "drm-client-id" not in txt:
                continue
            kv = {}
            for ln in txt.splitlines():
                if ":" in ln:
                    k, v = ln.split(":", 1)
                    kv[k.strip()] = v.strip()
            key = (kv.get("drm-pdev", ""), kv.get("drm-client-id", ""))
            if key in clients:
                continue
            c = {"ns": {}, "cap": {}, "cyc": {}, "tot": {}}
            for k, v in kv.items():
                try:
                    num = int(v.split()[0])
                except (ValueError, IndexError):
                    continue
                if k.startswith("drm-engine-capacity-"):
                    c["cap"][k[20:]] = max(1, num)
                elif k.startswith("drm-engine-"):
                    c["ns"][k[11:]] = num
                elif k.startswith("drm-total-cycles-"):
                    c["tot"][k[17:]] = num
                elif k.startswith("drm-cycles-"):
                    c["cyc"][k[11:]] = num
            clients[key] = c
    return clients


class GpuLoadMonitor:
    """Vytížení grafiky na pozadí (vlákno hb-gpu-load, každé ~5 s). snapshot() → telemetrie "gpu":
    [{vendor, name, util (celá grafika, None = nejde změřit), hb (převody HB, None = nejde), enc?, mem_used_gb?, mem_total_gb?}]."""

    def __init__(self, devices_fn=None, pids_fn=None, interval_s: float = GPU_LOAD_INTERVAL_S, sys_root: str = "/sys", proc_root: str = "/proc"):
        self.devices_fn = devices_fn or (lambda: None)
        self.pids_fn = pids_fn or hb_child_pids
        self.interval_s = float(interval_s)
        self.sys_root = sys_root
        self.proc_root = proc_root
        self._lock = threading.Lock()
        self._last, self._last_ts = [], 0.0
        self._stop = False
        self._thread = None
        self._win_adapters, self._win_adapters_ts = None, 0.0
        self._fd_prev = {}
        self._smi_fields = None
        self._intel_pmu = IntelPmuLoad(sys_root=sys_root, caps_fn=lambda: proc_cap_eff(proc_root),
                                       paranoid_fn=lambda: perf_event_paranoid(proc_root)) if os.name != "nt" else None

    def start(self):
        if self._thread and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._loop, name="hb-gpu-load", daemon=True)
        self._thread.start()

    def stop(self):
        self._stop = True

    def _loop(self):
        while not self._stop:
            t0 = time.time()
            try:
                res = self.sample()
                with self._lock:
                    self._last, self._last_ts = res, time.time()
            except Exception:
                pass
            time.sleep(max(1.0, self.interval_s - (time.time() - t0)))

    def snapshot(self) -> list:
        with self._lock:
            if not self._last or (time.time() - self._last_ts) > GPU_LOAD_STALE_S:
                return []
            return [dict(x) for x in self._last]

    def sample(self) -> list:
        devs = self.devices_fn()
        if devs is not None and not devs:
            return []
        try:
            pids = set(self.pids_fn() or ())
        except Exception:
            pids = set()
        if os.name == "nt":
            return self._sample_windows(pids)
        return self._sample_linux(devs or [], pids)

    def _sample_windows(self, pids) -> list:
        now = time.time()
        if self._win_adapters is None or (now - self._win_adapters_ts) >= GPU_WIN_ADAPTERS_REFRESH_S:
            self._win_adapters, self._win_adapters_ts = windows_gpu_adapters(), now
        smp = pdh_sample_gpu()
        if not smp:
            return []
        engines, memory = smp
        if self._win_adapters:
            known = {str(a.get("luid") or "").lower() for a in self._win_adapters}
            busy = {m.group(2).lower() for n, v in engines if v > 0.5 for m in [_PDH_ENG_RE.search(str(n))] if m}
            if busy - known and (now - self._win_adapters_ts) >= 300:   # nová LUID (po restartu ovladače)
                self._win_adapters, self._win_adapters_ts = windows_gpu_adapters(), now
        return gpu_load_from_pdh(engines, memory, self._win_adapters, pids)

    def _nvidia_smi(self) -> dict:
        smi = shutil.which("nvidia-smi")
        if not smi:
            return {}
        fields = self._smi_fields or "pci.bus_id,utilization.gpu,utilization.encoder,memory.used,memory.total"
        try:
            r = subprocess.run([smi, f"--query-gpu={fields}", "--format=csv,noheader,nounits"], stdin=subprocess.DEVNULL,
                               capture_output=True, timeout=10)
        except Exception:
            return {}
        if r.returncode != 0 and "utilization.encoder" in fields:
            self._smi_fields = "pci.bus_id,utilization.gpu,memory.used,memory.total"   # starší ovladač
            return self._nvidia_smi()
        out = {}
        has_enc = "utilization.encoder" in fields
        for ln in decode_console_output(r.stdout or b"").splitlines():
            p = [x.strip() for x in ln.split(",")]
            if len(p) < (5 if has_enc else 4):
                continue

            def num(x):
                try:
                    return float(x)
                except ValueError:
                    return None
            ent = {"util": num(p[1])}
            if has_enc:
                ent["enc"] = num(p[2])
            mu, mt = num(p[-2]), num(p[-1])
            if mt:
                ent["mem_total_gb"] = round(mt / 1024, 1)
                if mu is not None:
                    ent["mem_used_gb"] = round(mu / 1024, 2)
            out[p[0].lower()[-7:]] = ent   # „01:00.0“
        return out

    def _fdinfo_hb(self, pids) -> dict:
        """Podíl převodů HB na grafice z fdinfo: {pdev: %} (nejvytíženější část grafiky; jen klienti HB)."""
        now = time.monotonic_ns()
        cur = read_drm_fdinfo(pids, self.proc_root)
        prev, nxt, per = self._fd_prev, {}, {}
        for key, c in cur.items():
            pdev = key[0]
            for eng, ns in c["ns"].items():
                nxt[(key, "ns", eng)] = (ns, now)
                p = prev.get((key, "ns", eng))
                if p and now > p[1] and ns >= p[0]:
                    pct = (ns - p[0]) / (now - p[1]) * 100.0 / c["cap"].get(eng, 1)
                    per.setdefault(pdev, {}).setdefault(eng, 0.0)
                    per[pdev][eng] += pct
            for eng, cyc in c["cyc"].items():
                tot = c["tot"].get(eng)
                if tot is None:
                    continue
                nxt[(key, "cyc", eng)] = (cyc, tot)
                p = prev.get((key, "cyc", eng))
                if p and tot > p[1] and cyc >= p[0]:
                    pct = (cyc - p[0]) / (tot - p[1]) * 100.0
                    per.setdefault(pdev, {}).setdefault(eng, 0.0)
                    per[pdev][eng] += pct
        self._fd_prev = nxt
        return {pdev: round(min(100.0, max(engs.values(), default=0.0)), 1) for pdev, engs in per.items()}

    def _sample_linux(self, devs, pids) -> list:
        smi = self._nvidia_smi() if any(d.get("vendor") == "nvidia" for d in devs) else {}
        hb_fd = self._fdinfo_hb(pids)
        out, used_smi = [], set()
        for d in devs:
            vend, pci = d.get("vendor"), str(d.get("pci") or "").lower()
            ent = {"vendor": vend, "name": str(d.get("name") or GPU_VENDOR_NAMES.get(vend, "GPU"))[:80], "util": None, "hb": None}
            if vend == "nvidia":
                s = smi.get(pci[-7:]) if pci else None
                if s:
                    used_smi.add(pci[-7:])
                    ent.update(s)
            elif vend == "amd" and pci:
                dev_dir = os.path.join(self.sys_root, "bus", "pci", "devices", pci)
                busy = _read_small(os.path.join(dev_dir, "gpu_busy_percent"))
                if busy.isdigit():
                    ent["util"] = float(min(100, int(busy)))
                vu, vt = _read_small(os.path.join(dev_dir, "mem_info_vram_used")), _read_small(os.path.join(dev_dir, "mem_info_vram_total"))
                if vt.isdigit() and int(vt) >= 512 * 1024 * 1024:
                    ent["mem_total_gb"] = round(int(vt) / 1024 ** 3, 1)
                    if vu.isdigit():
                        ent["mem_used_gb"] = round(int(vu) / 1024 ** 3, 2)
            elif vend == "intel" and pci and d.get("access") and self._intel_pmu is not None:
                u = self._intel_pmu.util(pci)   # jen s oprávněním PERFMON, jinak None
                if u is not None:
                    ent["util"] = u
                elif self._intel_pmu.reason.get(pci) in ("perfmon", "paranoid", "other"):
                    # karta workeru nabídne „Jak zapnout“ (2.15.0-dev.13) jen s chybějícím krokem (2.15.0-dev.15):
                    # compose (perfmon), příkazy pro počítač (paranoid ≥ 3) nebo odkaz na dokumentaci (other)
                    ent["util_na"] = self._intel_pmu.reason[pci]
                    par = (getattr(self._intel_pmu, "paranoid", None) or {}).get(pci)
                    if isinstance(par, int):
                        ent["paranoid"] = par
            if vend in ("intel", "amd") and pci:
                if pci in hb_fd:
                    ent["hb"] = hb_fd[pci]
                elif d.get("access"):
                    ent["hb"] = 0.0
            if ent["util"] is None and ent["hb"] is None:
                continue
            out.append(ent)
        for bus, s in smi.items():
            if bus not in used_smi:
                out.append(dict({"vendor": "nvidia", "name": "NVIDIA", "util": None, "hb": None}, **s))
        return out


def hb_child_pids() -> set:
    """PID všech procesů spuštěných workerem (HandBrakeCLI, FFmpeg, mkvmerge…) – jejich podíl na vytížení grafiky = „HB“."""
    try:
        import psutil  # noqa: WPS433
        return {p.pid for p in psutil.Process(os.getpid()).children(recursive=True)}
    except Exception:
        return set()


# ==============================================================================
# SERVISNÍ ÚLOHY (2.16.0-dev.6) – sken HandBrake pro záložku Nové úlohy místo Manageru, od 2.16.0-dev.7 i náhledy
# ==============================================================================
# Worker se na úlohy ptá sám (GET /api/jobs/svc/next) zvláštním vláknem – starší worker tenhle dotaz nezná, takže
# servisní úlohu nikdy nedostane. Manager rozhoduje, kdo úlohu dostane (volby workeru, volný / převádějící worker,
# verze HandBrake), worker hlásí průběh nejvýš po 5 s (jinak úlohu Manager po 20 s vrátí) a pošle výsledek.
# Sken běží s vyšší prioritou než převody (Windows: normální proti „pod normálem“ / „nečinné“; Linux: nice 0 proti
# 1–15) na stejných jádrech jako převody v aktuálním režimu výkonu. Převody se nikdy nepřeruší ani nepozastaví.
# Kód je celý tady a ve worker.pyw / worker_linux.py: starší Windows worker si při aktualizaci stáhne jen pevné
# soubory programu (OTA_FILES_WINDOWS) – nový modul by nová verze neměla.
SVC_PROTO = 1
SVC_KINDS = ("scan", "bd_title", "frames", "bench", "grain", "roles", "try", "clip")   # 2.16.0-dev.7: + náhledy, 2.19.0-dev.6: + krátký test rychlosti, 2.20.0-dev.1: + měření zrna, dev.3: + komentáře podle zvuku, dev.10: + skutečný převod v náhledu
SVC_DIR_PREFIX = "svc_"
SVC_SCAN_TIMEOUT_S = 1800
SVC_PROGRESS_S = 5.0
SVC_MAX_ARGS_TITLE = 100000
_svc_live_dirs = set()
_svc_live_lock = threading.Lock()


def svc_dir_is_live(name: str) -> bool:
    """Složka běžící servisní úlohy v Temp – úklid Temp ji nesmí smazat."""
    with _svc_live_lock:
        return str(name or "") in _svc_live_dirs


def svc_safe_rel(rel) -> str:
    """Cesta zdroje vůči Inputs od Manageru: jen relativní, bez „..“, disků a řídicích znaků → části spojené „/“, jinak ""."""
    s = str(rel or "").replace("\\", "/")
    if not s or len(s) > 4000 or "\x00" in s or s.startswith("/") or re.match(r"^[A-Za-z]:", s):
        return ""
    parts = [p for p in s.split("/") if p not in ("", ".")]
    if not parts or any(p == ".." or any(ord(c) < 32 for c in p) for p in parts):
        return ""
    return "/".join(parts)


def path_inside(root: str, p: str, pm=None) -> bool:
    """Leží cesta p v kořeni root (nebo je to on)? Zvládne kořen sdílené složky Windows (\\\\server\\share bez podsložky),
    písmeno disku i linuxové cesty. os.path.commonpath na kořeni sdílené složky vyhodí „Can't mix absolute and relative
    paths“ (2.16.0-dev.14, P31). pm = modul cest (ntpath / posixpath pro testy), výchozí os.path."""
    pm = pm or os.path
    try:
        r = pm.normcase(pm.normpath(str(root or "")))
        q = pm.normcase(pm.normpath(str(p or "")))
    except Exception:
        return False
    if not r or not q:
        return False
    if q == r:
        return True
    seps = tuple(x for x in (pm.sep, pm.altsep) if x)
    return q.startswith(r if r.endswith(seps) else r + pm.sep)


def svc_resolve_source(inputs_root: str, rel: str) -> str:
    """Zdroj servisní úlohy na tomto workeru (Inputs + relativní cesta). Neexistuje / vede ven → ""."""
    r = svc_safe_rel(rel)
    if not r or not inputs_root or not os.path.isdir(inputs_root):
        return ""
    root = os.path.normpath(inputs_root)
    p = os.path.normpath(os.path.join(root, *r.split("/")))
    if not path_inside(root, p):
        return ""
    return p if os.path.exists(p) else ""


def power_mode_cpus(mode: str, base_cpus=None, hybrid_info: dict = None, custom_cores=None) -> list:
    """Jádra, na kterých v daném režimu výkonu běží převody (apply_eco_affinity_to_process_tree) – servisní úloha
    používá stejná, takže v ECO / NIGHT / vlastním výběru nechá uživateli stejná jádra volná jako převody."""
    base = sorted(int(c) for c in (base_cpus or range(os.cpu_count() or 1)))
    if not base:
        return []
    m = str(mode or "FULL").strip().upper()
    hyb = hybrid_info if isinstance(hybrid_info, dict) else {}
    e_cpus = [int(c) for c in (hyb.get("e_core_indices") or [])] if hyb.get("is_hybrid") else []
    if m == "CUSTOM":
        cust = [c for c in normalize_custom_cores(custom_cores, len(base) if base else (os.cpu_count() or 1)) if c in base]
        return cust or base
    if m in ("HYBRID_ECO", "NIGHT") and e_cpus:
        return [c for c in e_cpus if c in base] or base
    if m == "NIGHT":
        n = max(1, len(base) // 2) if len(base) >= 4 else max(1, len(base) - 1)
        return base[:n]
    if m == "ECO":
        return base[:-2] if len(base) >= 4 else base
    return base


def svc_popen_kwargs() -> dict:
    """Spuštění skenu: vlastní skupina procesů (ukončí se celý strom), na Windows bez okna a s normální prioritou
    (převody běží pod normálem / nečinně), na Linuxu nice 0 (převody 1–15). Jádra nastaví svc_apply_affinity."""
    kw = {"stdin": subprocess.DEVNULL}
    if os.name == "nt":
        kw["creationflags"] = 0x08000000 | 0x00000020 | 0x00000200   # NO_WINDOW | NORMAL_PRIORITY | NEW_PROCESS_GROUP
    else:
        kw["start_new_session"] = True
    return kw


def svc_apply_affinity(pid: int, cpus=None):
    """Jádra pro sken a jeho potomky (HandBrakeCLI zabalený staticx běží jako potomek spouštěče). Priorita se nemění."""
    cs = sorted({int(c) for c in (cpus or [])})
    if not pid or not cs:
        return
    if os.name == "nt":
        try:
            import psutil  # noqa: WPS433
            psutil.Process(int(pid)).cpu_affinity(cs)
        except Exception:
            pass
        return
    if not hasattr(os, "sched_setaffinity"):
        return
    for cpid in get_process_tree_pids(int(pid)) or [int(pid)]:
        try:
            os.sched_setaffinity(int(cpid), set(cs))
        except Exception:
            pass
        task_dir = f"/proc/{cpid}/task"
        try:
            for tid_s in os.listdir(task_dir):
                if tid_s.isdigit():
                    try:
                        os.sched_setaffinity(int(tid_s), set(cs))
                    except Exception:
                        pass
        except Exception:
            pass


def _svc_error_line(tail: str) -> str:
    lines = [ln.strip() for ln in (tail or "").splitlines() if ln.strip()]
    for ln in reversed(lines):
        if re.search(r"error|invalid|no title|not found|failed|unrecognized", ln, re.I):
            return re.sub(r"^\[\d\d:\d\d:\d\d\]\s*", "", ln)[:300]
    return (re.sub(r"^\[\d\d:\d\d:\d\d\]\s*", "", lines[-1])[:300]) if lines else ""


def _svc_json_after(text: str, marker: str):
    i = text.rfind(marker)
    if i < 0:
        return None
    try:
        obj, _ = json.JSONDecoder().raw_decode(text[i + len(marker):].lstrip())
        return obj
    except ValueError:
        return None


def svc_hb_scan(hb_bin: str, src: str, title: int, previews: int, min_duration: int, work_dir: str,
                should_stop=None, on_frac=None, cpus=None, timeout: float = SVC_SCAN_TIMEOUT_S) -> dict:
    """HandBrakeCLI --scan --json (stejný příkaz jako sken na Manageru, prep.run_hb_scan).
    Vrátí {"ok", "titles", "main_feature", "rc", "err", "ms", "cancelled"}."""
    res = {"ok": False, "titles": [], "main_feature": 0, "rc": -1, "err": "", "ms": 0, "cancelled": False}
    if not hb_bin or not os.path.isfile(hb_bin):
        res["err"] = "hb_missing"
        return res
    os.makedirs(work_dir, exist_ok=True)
    cmd = [hb_bin, "-i", src, "--scan", "--json", "-t", str(int(title)), "--previews", f"{int(previews)}:0",
           "--min-duration", str(int(min_duration))]
    log_path = os.path.join(work_dir, f"scan-{int(time.time() * 1000)}.log")
    t0 = time.monotonic()
    out_chunks = []
    stop_flag = [False]
    timed_out = [False]
    with open(log_path, "wb") as lf:
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=lf, **svc_popen_kwargs())
    svc_apply_affinity(p.pid, cpus)
    done = threading.Event()

    def _watch():
        n = 0
        while not done.wait(0.5):
            n += 1
            if n in (1, 4):                                   # potomek spouštěče staticx vzniká až po startu
                svc_apply_affinity(p.pid, cpus)
            if (should_stop is not None and should_stop()) or time.monotonic() - t0 > timeout:
                stop_flag[0] = True
                # S10 (2.16.0-dev.16, AUD-2.5i): vypršený čas je chyba skenu, ne zrušení uživatelem
                timed_out[0] = not (should_stop is not None and should_stop())
                kill_process_tree(p, wait_s=3.0)
                return
    threading.Thread(target=_watch, name="svc-scan-watch", daemon=True).start()
    buf, depth = None, 0
    try:
        for raw in p.stdout:
            line = raw.decode("utf-8", "replace")
            out_chunks.append(line)
            if buf is None and line.startswith("Progress:"):
                buf = [line[len("Progress:"):]]
                depth = line.count("{") - line.count("}")
            elif buf is not None:
                buf.append(line)
                depth += line.count("{") - line.count("}")
            else:
                continue
            if depth <= 0 and buf is not None:
                txt = "".join(buf)
                buf = None
                if on_frac is not None:
                    try:
                        sc = (json.loads(txt) or {}).get("Scanning") or {}
                        on_frac(float(sc.get("Progress") or 0.0))
                    except (ValueError, TypeError, AttributeError):
                        pass
        p.wait(timeout=30)
    except Exception:
        kill_process_tree(p, wait_s=2.0)
    finally:
        done.set()
        try:
            p.stdout.close()
        except Exception:
            pass
    res["rc"] = p.returncode if p.returncode is not None else -1
    res["ms"] = int((time.monotonic() - t0) * 1000)
    tail = ""
    try:
        with open(log_path, "rb") as f:
            f.seek(0, 2)
            sz = f.tell()
            f.seek(max(0, sz - 4000))
            tail = f.read().decode("utf-8", "replace")
        os.remove(log_path)
    except OSError:
        pass
    ts = _svc_json_after("".join(out_chunks), "JSON Title Set:")
    res["titles"] = (ts or {}).get("TitleList") or []
    res["main_feature"] = int((ts or {}).get("MainFeature") or 0)
    res["cancelled"] = bool(stop_flag[0]) and not timed_out[0]
    res["ok"] = ts is not None and not stop_flag[0]
    res["err"] = "timeout" if timed_out[0] else _svc_error_line(tail)
    return res


def svc_scan_bd_title(hb_bin: str, src: str, title: int, playlist: int, previews: int, list_previews: int,
                      work_dir: str, should_stop=None, on_frac=None, cpus=None) -> dict:
    """Titul Blu-ray s ověřením playlistu – stejné kroky jako prep._scan_bd_title na Manageru: sken titulu; když
    HandBrake pod tím číslem vypíše jiný playlist, jednou přečísluje rychlým skenem celého disku a naskenuje titul
    pod správným číslem. → {"title": JSON titulu nebo None, "hb": číslo, "numbering": {playlist: číslo} nebo None,
    "runs": [...], "cancelled"}."""
    runs = []
    numbering = None
    n = int(title or 0)
    pl = int(playlist)
    stopped = lambda: bool(should_stop is not None and should_stop())  # noqa: E731
    for attempt in range(2):
        if not n or stopped():
            break
        r = svc_hb_scan(hb_bin, src, n, previews, 0, work_dir, should_stop, on_frac, cpus)
        runs.append({"t": n, "ms": r["ms"], "rc": r["rc"]})
        tj = r["titles"][0] if r["titles"] else None
        if tj is not None and int(tj.get("Playlist", -1)) == pl:
            return {"title": tj, "hb": n, "numbering": numbering, "runs": runs, "cancelled": False}
        if attempt or stopped() or r.get("cancelled"):
            break
        rl = svc_hb_scan(hb_bin, src, 0, list_previews, 0, work_dir, should_stop, on_frac, cpus)
        runs.append({"t": 0, "ms": rl["ms"], "rc": rl["rc"], "list": True})
        if not rl["titles"]:
            break
        numbering = {str(int(x.get("Playlist", -1))): int(x.get("Index") or 0) for x in rl["titles"]}
        n = int(numbering.get(str(pl)) or 0)
    return {"title": None, "hb": n, "numbering": numbering, "runs": runs, "cancelled": stopped()}


def svc_task_args_ok(task: dict) -> bool:
    try:
        a = task.get("args") or {}
        if task.get("kind") == "bench":                       # nemá zdroj
            return bench_args_ok(a)
        if task.get("kind") not in SVC_KINDS or not svc_safe_rel(task.get("rel")):
            return False
        if task.get("kind") == "frames":
            return frames_args_ok(a)
        if task.get("kind") == "grain":
            return grain_args_ok(a)
        if task.get("kind") == "roles":
            return roles_args_ok(a)
        if task.get("kind") == "try":
            return try_args_ok(a)
        if task.get("kind") == "clip":
            return clip_args_ok(a)
        if not (0 <= int(a.get("title", 0)) <= SVC_MAX_ARGS_TITLE and 0 <= int(a.get("previews", 10)) <= 60):
            return False
        if task.get("kind") == "bd_title" and not (0 <= int(a.get("playlist", -1)) <= 99999):
            return False
        return True
    except (TypeError, ValueError, AttributeError):
        return False


def svc_execute(task: dict, hb_bin: str, src: str, work_dir: str, should_stop=None, on_frac=None, cpus=None,
                tools: dict = None, orig_src: str = "") -> dict:
    """Provede servisní úlohu (bez komunikace s Managerem). Výsledek jde Manageru beze změny.
    src = cesta pro HandBrakeCLI (na Linuxu případně zrcadlo Blu-ray), orig_src = zdroj sám (náhledy ho čtou přímo)."""
    a = task.get("args") or {}
    if task.get("kind") == "bench":
        return svc_bench(a, dict(tools or {}, hbcli=hb_bin), work_dir, should_stop, on_frac, cpus)
    if task.get("kind") == "frames":
        return svc_frames(a, dict(tools or {}, hbcli=hb_bin), orig_src or src, work_dir, should_stop, on_frac, cpus,
                          hb_src=src)
    if task.get("kind") == "grain":
        return svc_grain(a, tools or {}, orig_src or src, work_dir, should_stop, on_frac, cpus)
    if task.get("kind") == "roles":
        return svc_roles(a, tools or {}, orig_src or src, work_dir, should_stop, on_frac, cpus)
    if task.get("kind") == "try":
        return svc_try(a, dict(tools or {}, hbcli=hb_bin), orig_src or src, work_dir, should_stop, on_frac, cpus, hb_src=src)
    if task.get("kind") == "clip":
        return svc_clip(a, {"hbcli": hb_bin}, src, work_dir, should_stop, on_frac, cpus)
    if task.get("kind") == "bd_title":
        return svc_scan_bd_title(hb_bin, src, int(a.get("title") or 0), int(a.get("playlist", -1)),
                                 int(a.get("previews", 10)), int(a.get("list_previews", 2)), work_dir,
                                 should_stop, on_frac, cpus)
    return svc_hb_scan(hb_bin, src, int(a.get("title", 0)), int(a.get("previews", 10)), int(a.get("min_duration", 0)),
                       work_dir, should_stop, on_frac, cpus)


# ==============================================================================
# NÁHLEDY (2.16.0-dev.7) – snímky pro záložku Nové úlohy (seznam titulů disku a editor úlohy)
# ==============================================================================
# FFmpeg ze sady nástrojů nemá libbluray ani dvdnav, proto si polohu snímku najdeme sami: poloha v titulu → úsek
# (playlist Blu-ray / buňky titulu DVD) → klip → klíčový snímek (mapa EP_map v popisu klipu .clpi, u DVD tabulka VOBU)
# → bajty v souboru; u obrazu ISO navíc souborový systém UDF (1.02 až 2.60 vč. metadatového oddílu skutečných ISO
# Blu-ray). Přečte se jen malý úsek se snímkem I (Blu-ray nejvýš 8 MB, DVD 2 MB) do dočasné složky a FFmpeg z úseků
# udělá JPEG jedním během – převod HDR do běžných barev (filtr scale) se tak připravuje jen jednou za titul (FFmpeg 9.1
# ho připravuje 1–2 s). Soubory (MKV, MP4…) čte FFmpeg přímo se skokem na polohu. Když vlastní čtení selže (neobvyklý
# obraz, poškozený disk), snímky udělá HandBrakeCLI (pomaleji). Zdroj se jen čte – nic se do něj nezapisuje.
# Formáty podle veřejných popisů (ECMA-167 / OSTA UDF, BD-ROM, DVD-Video) – žádný převzatý kód.
# Celé je to tady (Windows worker si při aktualizaci stahuje jen pevné soubory – OTA_FILES_WINDOWS); Manager stejný
# kód spouští v samostatném procesu (frames_local.py), když worker není.
FRAMES_SECTOR = 2048
FRAMES_T45 = 45000                    # časy v playlistech a popisech klipů Blu-ray (45 kHz)
FRAMES_SETS = ("list", "editor", "full")
FRAMES_MAX_N = 12                     # nejvýš snímků v jedné úloze
FRAMES_MAX_W = 7680
FRAMES_BD_CHUNK_MAX = 8 << 20         # úsek se snímkem I u Blu-ray (do dalšího klíčového snímku, nejvýš 8 MB)
FRAMES_BD_CHUNK_MIN = 1 << 20
FRAMES_BD_CHUNK_TAIL = 192 << 10
FRAMES_DVD_CHUNK = 2 << 20
FRAMES_SMALL_MAX = 8 << 20            # playlist, popis klipu, IFO, složka UDF – víc se nečte
FRAMES_TIMEOUT_S = 240
FRAMES_TOTAL_S = 420            # S10 (2.16.0-dev.16): celá úloha náhledů včetně zálohy přes HandBrakeCLI
FRAMES_JPEG_MAX = 12 << 20
FRAMES_QUALITY = {"list": 5, "editor": 4, "full": 2}


class FramesError(Exception):
    """Chyba náhledu s krátkým kódem pro Manager a web (frames_err_<kód>)."""

    def __init__(self, code: str, detail: str = ""):
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code
        self.detail = detail


# ------------------------------------------------------------------------------ UDF (obraz ISO)
def _udf_tag(b: bytes, off: int = 0):
    """Značka popisovače UDF → (id, umístění) nebo None (krátké data nebo nesedí kontrolní součet)."""
    if len(b) < off + 16:
        return None
    if (sum(b[off:off + 4]) + sum(b[off + 5:off + 16])) & 0xFF != b[off + 4]:
        return None
    return struct.unpack_from("<H", b, off)[0], struct.unpack_from("<I", b, off + 12)[0]


def _udf_name(b: bytes) -> str:
    """Název souboru v kódování OSTA CS0: 8 bitů (latin-1) nebo 16 bitů (UTF-16BE)."""
    if not b:
        return ""
    if b[0] in (8, 254):
        return b[1:].decode("latin-1", "replace")
    if b[0] in (16, 255):
        return b[1:len(b) - ((len(b) - 1) % 2)].decode("utf-16-be", "replace")
    return ""


class UdfImage:
    """Souborový systém UDF v obrazu ISO – jen čtení. Oddíly: fyzický, „sparable“ (obraz bez přemapovaných sektorů)
    a metadatový (UDF 2.50+, skutečná ISO Blu-ray). Virtuální oddíl (VAT, zapisovatelné disky) se nečte → FramesError."""

    MAX_DIR = 4 << 20
    MAX_EXTENTS = 200000

    def __init__(self, path: str):
        self.path = path
        self.f = open(path, "rb")
        try:
            self._open()
        except FramesError:
            self.close()
            raise
        except (struct.error, IndexError, ValueError, OSError) as e:
            self.close()
            raise FramesError("udf", str(e)[:200])

    def close(self):
        try:
            self.f.close()
        except Exception:
            pass

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()

    # ---------------------------------------------------------------- otevření
    def _open(self):
        self.size = os.fstat(self.f.fileno()).st_size
        self.nsec = self.size // FRAMES_SECTOR
        self.parts = {}
        self.maps = []
        avdp = None
        for sec in (256, self.nsec - 1, self.nsec - 257):
            if 0 < sec < self.nsec:
                b = self._sect(sec)
                t = _udf_tag(b)
                if t and t[0] == 2:
                    avdp = b
                    break
        if avdp is None:
            raise FramesError("udf", "no anchor")
        vds_len, vds_loc = struct.unpack_from("<II", avdp, 16)
        lvd = None
        for i in range(max(1, min(vds_len // FRAMES_SECTOR, 256))):
            b = self._sect(vds_loc + i)
            t = _udf_tag(b)
            if not t:
                continue
            if t[0] == 5:                                          # Partition Descriptor
                pnum = struct.unpack_from("<H", b, 22)[0]
                start, length = struct.unpack_from("<II", b, 188)
                self.parts[pnum] = (start, length)
            elif t[0] == 6 and lvd is None:                        # Logical Volume Descriptor
                lvd = b
            elif t[0] == 8:                                        # Terminating Descriptor
                break
        if lvd is None or not self.parts:
            raise FramesError("udf", "no volume")
        if struct.unpack_from("<I", lvd, 212)[0] != FRAMES_SECTOR:
            raise FramesError("udf", "block size")
        self.label = _udf_name(lvd[84:84 + min(lvd[211], 127)]).strip()[:100]      # název disku (jako ho ukazuje HandBrake)
        p = 440
        for _ in range(min(struct.unpack_from("<I", lvd, 268)[0], 16)):
            mtype, mlen = lvd[p], lvd[p + 1]
            if mlen < 6:
                raise FramesError("udf", "partition map")
            if mtype == 1:
                self.maps.append({"kind": "phys", "pnum": struct.unpack_from("<H", lvd, p + 4)[0]})
            elif mtype == 2:
                ident = lvd[p + 5:p + 28].rstrip(b"\0").decode("latin-1", "replace")
                pnum = struct.unpack_from("<H", lvd, p + 38)[0]
                if ident == "*UDF Metadata Partition":
                    loc, mirror = struct.unpack_from("<II", lvd, p + 40)
                    self.maps.append({"kind": "meta", "pnum": pnum, "loc": loc, "mirror": mirror})
                elif ident == "*UDF Sparable Partition":
                    self.maps.append({"kind": "phys", "pnum": pnum})
                else:
                    self.maps.append({"kind": "unsupported", "ident": ident})
            else:
                self.maps.append({"kind": "unsupported", "ident": f"type {mtype}"})
            p += mlen
        for m in self.maps:
            if m["kind"] == "meta":
                m["ext"] = self._meta_extents(m)
        _ln, fsd_lbn, fsd_ref = struct.unpack_from("<IIH", lvd, 248)
        b = self._sect(self._sector_of(fsd_ref, fsd_lbn))
        t = _udf_tag(b)
        if not t or t[0] != 256:
            raise FramesError("udf", "no file set")
        _rl, rlbn, rref = struct.unpack_from("<IIH", b, 400)
        self.root = (rref, rlbn)

    def _sect(self, sec: int, n: int = 1) -> bytes:
        self.f.seek(int(sec) * FRAMES_SECTOR)
        return self.f.read(n * FRAMES_SECTOR)

    def _phys(self, pnum: int, lbn: int) -> int:
        part = self.parts.get(pnum)
        if part is None:
            raise FramesError("udf", "no partition")
        return part[0] + int(lbn)

    def _sector_of(self, ref: int, lbn: int) -> int:
        if ref >= len(self.maps):
            raise FramesError("udf", "partition reference")
        m = self.maps[ref]
        if m["kind"] == "phys":
            return self._phys(m["pnum"], lbn)
        if m["kind"] == "meta":
            off = int(lbn)
            for sec, nsec in m["ext"]:
                if off < nsec:
                    return sec + off
                off -= nsec
            raise FramesError("udf", "metadata range")
        raise FramesError("udf_unsupported", m.get("ident", ""))

    def _ad_sector(self, icb, ref, lbn, data: bool = False) -> int:
        """Sektor obrazu pro popisovač extentu; krátký popisovač (bez odkazu oddílu) = oddíl záznamu souboru.
        Data souboru (data=True) leží vždy ve fyzickém oddílu – i když popisovač ukazuje na metadatový oddíl (záznam
        souboru v metadatovém oddílu s krátkým popisovačem); stejně to čte libudfread v HandBrake / libbluray."""
        if ref is None:
            if icb[0] == "phys":
                return self._phys(icb[1], lbn)
            ref = icb[1]
        if data and 0 <= ref < len(self.maps) and self.maps[ref]["kind"] == "meta":
            return self._phys(self.maps[ref]["pnum"], lbn)
        return self._sector_of(ref, lbn)

    def _meta_extents(self, m) -> list:
        """Metadatový oddíl: jeho bloky popisuje metadatový soubor ve fyzickém oddílu (poškozený → zrcadlo)."""
        for i, loc in enumerate((m["loc"], m["mirror"])):
            try:
                b = self._sect(self._phys(m["pnum"], loc))
                t = _udf_tag(b)
                if i == 0 and t:
                    m["tag"] = t[0]                                  # 266 podle normy; 261 viz iso_needs_own_reader
                if not t or t[0] not in (261, 266):
                    continue
                _size, exts = self._fe_extents(b, ("phys", m["pnum"]))
                out = [(sec, (ln + FRAMES_SECTOR - 1) // FRAMES_SECTOR) for kind, sec, ln in exts if kind == 0]
                if out:
                    return out
            except FramesError:
                continue
        raise FramesError("udf", "no metadata file")

    def _fe_extents(self, b: bytes, icb, data: bool = False) -> tuple:
        """File Entry / Extended File Entry → (velikost, [(druh, sektor obrazu, délka)]) nebo (velikost, [("embedded", data)]).
        data=True: extenty dat souboru (ne složky) – viz _ad_sector."""
        tid = struct.unpack_from("<H", b, 0)[0]
        flags = struct.unpack_from("<H", b, 34)[0]
        size = struct.unpack_from("<Q", b, 56)[0]
        if tid == 261:
            l_ea, l_ad = struct.unpack_from("<II", b, 168)
            ad0 = 176 + l_ea
        elif tid == 266:
            l_ea, l_ad = struct.unpack_from("<II", b, 208)
            ad0 = 216 + l_ea
        else:
            raise FramesError("udf", "file entry")
        adt = flags & 7
        if adt == 3:
            return size, [("embedded", bytes(b[ad0:ad0 + l_ad]))]
        if adt not in (0, 1, 2):
            raise FramesError("udf", "allocation type")
        step = (8, 16, 20)[adt]
        out = []
        hops = 0
        while True:
            p, end, nxt = ad0, min(ad0 + l_ad, len(b)), None
            while p + step <= end:
                raw = struct.unpack_from("<I", b, p)[0]
                kind, ln = raw >> 30, raw & 0x3FFFFFFF
                if adt == 0:
                    lbn, ref = struct.unpack_from("<I", b, p + 4)[0], None
                elif adt == 1:
                    lbn, ref = struct.unpack_from("<IH", b, p + 4)
                else:
                    lbn, ref = struct.unpack_from("<IH", b, p + 12)
                p += step
                if ln == 0:
                    break
                if kind == 3:                                      # pokračování seznamu (Allocation Extent Descriptor)
                    nxt = (ref, lbn)
                    break
                out.append((kind, self._ad_sector(icb, ref, lbn, data) if kind == 0 else 0, ln))
                if len(out) > self.MAX_EXTENTS:
                    raise FramesError("udf", "too many extents")
            if nxt is None:
                break
            hops += 1
            if hops > 4096:
                raise FramesError("udf", "extent chain")
            b = self._sect(self._ad_sector(icb, nxt[0], nxt[1]))
            t = _udf_tag(b)
            if not t or t[0] != 258:
                raise FramesError("udf", "extent descriptor")
            l_ad, ad0 = struct.unpack_from("<I", b, 20)[0], 24
        return size, out

    def _entry(self, ref: int, lbn: int, data: bool = False) -> tuple:
        # S10 (2.16.0-dev.16, AUD-2.3): zkrácený / poškozený záznam souboru (struct.error) = chyba obrazu (FramesError),
        # aby náhledy přešly na zálohu přes HandBrakeCLI – dřív výjimka shodila celou servisní úlohu
        try:
            b = self._sect(self._sector_of(ref, lbn))
            t = _udf_tag(b)
            if not t or t[0] not in (261, 266):
                raise FramesError("udf", "file entry")
            return self._fe_extents(b, ("ref", ref), data)
        except (struct.error, IndexError, ValueError, OverflowError) as e:
            raise FramesError("udf", str(e)[:200])

    def _read_ext(self, size: int, exts: list, limit: int) -> bytes:
        if exts and exts[0][0] == "embedded":
            return exts[0][1][:size]
        out = bytearray()
        want = min(size, limit)
        for kind, sec, ln in exts:
            if len(out) >= want:
                break
            take = min(ln, want - len(out))
            if kind == 0:
                self.f.seek(sec * FRAMES_SECTOR)
                out += self.f.read(take)
            else:
                out += bytes(take)
        return bytes(out[:want])

    def listdir(self, ref_lbn) -> dict:
        """Obsah složky: {název malými písmeny: (název, je složka, (odkaz oddílu, blok))}."""
        size, exts = self._entry(*ref_lbn)
        if size > self.MAX_DIR:
            raise FramesError("udf", "directory too large")
        data = self._read_ext(size, exts, self.MAX_DIR)
        out = {}
        p = 0
        try:
            while p + 38 <= len(data):
                t = _udf_tag(data, p)
                if not t or t[0] != 257:
                    break
                chars, l_fi = data[p + 18], data[p + 19]
                lbn, ref = struct.unpack_from("<IH", data, p + 24)
                l_iu = struct.unpack_from("<H", data, p + 36)[0]
                name = _udf_name(data[p + 38 + l_iu:p + 38 + l_iu + l_fi])
                if name and not chars & 0x0C:                         # bez „..“ a smazaných položek
                    out.setdefault(name.lower(), (name, bool(chars & 0x02), (ref, lbn)))
                p += 4 * ((38 + l_iu + l_fi + 3) // 4)
        except (struct.error, IndexError, ValueError) as e:      # S10 (AUD-2.3)
            raise FramesError("udf", str(e)[:200])
        return out

    def _lookup(self, rel: str):
        cur, is_dir = self.root, True
        parts = [x for x in str(rel).replace("\\", "/").split("/") if x]
        if len(parts) > 16:
            return None
        for part in parts:
            if not is_dir:
                return None
            ent = self.listdir(cur).get(part.lower())
            if ent is None:
                return None
            _name, is_dir, cur = ent
        return cur, is_dir

    def names(self, rel: str) -> list:
        """Názvy v podsložce (pro hledání souborů s jiným zápisem písmen)."""
        hit = self._lookup(rel)
        if not hit or not hit[1]:
            return []
        return [v[0] for v in self.listdir(hit[0]).values()]

    def find(self, rel: str):
        """Soubor → (velikost, [(bajt v obrazu, délka)]) – navazující extenty spojené; nenalezen nebo s „dírou“ → None."""
        hit = self._lookup(rel)
        if not hit or hit[1]:
            return None
        size, exts = self._entry(*hit[0], data=True)
        if exts and exts[0][0] == "embedded":
            return size, [("embedded", exts[0][1])]
        out = []
        for kind, sec, ln in exts:
            if kind != 0:
                return None
            if out and out[-1][0] + out[-1][1] == sec * FRAMES_SECTOR:
                out[-1] = (out[-1][0], out[-1][1] + ln)
            else:
                out.append((sec * FRAMES_SECTOR, ln))
        return size, out


# ------------------------------------------------------------------------------ čtení disku: složka nebo ISO
class _FramesFolder:
    """Disk ve složce (velikost písmen v názvech nerozhoduje – „Picture of Beauty“ má .MPLS / .M2TS velkými)."""

    def __init__(self, root: str):
        self.root = root
        self.read_bytes = 0

    def _path(self, rel: str) -> str:
        cur = self.root
        for part in [x for x in str(rel).replace("\\", "/").split("/") if x]:
            hit = os.path.join(cur, part)
            if not os.path.exists(hit):
                hit = ""
                try:
                    for e in os.scandir(cur):
                        if e.name.lower() == part.lower():
                            hit = e.path
                            break
                except OSError:
                    return ""
                if not hit:
                    return ""
            cur = hit
        return cur

    def size(self, rel: str) -> int:
        p = self._path(rel)
        try:
            return os.path.getsize(p) if p and os.path.isfile(p) else -1
        except OSError:
            return -1

    def names(self, rel: str) -> list:
        p = self._path(rel)
        try:
            return [e.name for e in os.scandir(p)] if p and os.path.isdir(p) else []
        except OSError:
            return []

    def read(self, rel: str, off: int = 0, length: int = FRAMES_SMALL_MAX) -> bytes:
        p = self._path(rel)
        if not p or not os.path.isfile(p):
            return b""
        with open(p, "rb") as f:
            f.seek(int(off))
            d = f.read(int(length))
        self.read_bytes += len(d)
        return d

    def close(self):
        pass


class _FramesIso:
    def __init__(self, iso: str):
        self.u = UdfImage(iso)
        self.read_bytes = 0
        self._cache = {}

    def _find(self, rel: str):
        k = str(rel).lower()
        if k not in self._cache:
            self._cache[k] = self.u.find(rel)
        return self._cache[k]

    def size(self, rel: str) -> int:
        hit = self._find(rel)
        return int(hit[0]) if hit else -1

    def names(self, rel: str) -> list:
        return self.u.names(rel)

    def read(self, rel: str, off: int = 0, length: int = FRAMES_SMALL_MAX) -> bytes:
        hit = self._find(rel)
        if not hit:
            return b""
        size, exts = hit
        if exts and exts[0][0] == "embedded":
            return exts[0][1][int(off):int(off) + int(length)]
        out = bytearray()
        want = max(0, min(int(length), size - int(off)))
        pos = 0
        for start, ln in exts:
            if len(out) >= want:
                break
            a = int(off) + len(out)
            if a < pos + ln:
                take = min(want - len(out), pos + ln - a)
                self.u.f.seek(start + (a - pos))
                out += self.u.f.read(take)
            pos += ln
        self.read_bytes += len(out)
        return bytes(out)

    def close(self):
        self.u.close()


def frames_open_disc(path: str):
    """Disk ve složce nebo v ISO → (čtečka, druh „bd“ / „dvd“). Kořen složky = složka s BDMV / VIDEO_TS i ty samy."""
    if os.path.isfile(path):
        r = _FramesIso(path)
    else:
        root = path
        base = os.path.basename(os.path.normpath(path)).upper()
        if base in ("BDMV", "VIDEO_TS"):
            root = os.path.dirname(os.path.normpath(path))
        r = _FramesFolder(root)
    try:
        if r.size("BDMV/index.bdmv") >= 0:
            return r, "bd"
        if r.size("VIDEO_TS/VIDEO_TS.IFO") >= 0:
            return r, "dvd"
    except Exception:
        r.close()                     # S10 (2.16.0-dev.16, AUD-2.3): obraz ISO nezůstane otevřený při chybě čtení
        raise
    r.close()
    raise FramesError("no_disc")


# ------------------------------------------------------------------------------ Blu-ray: playlist, mapa klíčových snímků
def frames_mpls_items(data: bytes) -> list:
    """Úseky playlistu (MPLS): [(klip, začátek, konec)] v 45 kHz; u víc úhlů první úhel (jako HandBrake bez --angle)."""
    if not data or len(data) < 40 or data[:4] != b"MPLS":
        return []
    out = []
    try:
        pl = struct.unpack_from(">I", data, 8)[0]
        n = struct.unpack_from(">H", data, pl + 6)[0]
        p = pl + 10
        for _ in range(min(n, 2000)):
            ln = struct.unpack_from(">H", data, p)[0]
            if ln < 18 or p + 2 + ln > len(data):
                break
            clip = data[p + 2:p + 7].decode("ascii", "replace")
            t_in, t_out = struct.unpack_from(">II", data, p + 14)
            if clip.isdigit() and t_out > t_in:
                out.append((clip, t_in, t_out))
            p += 2 + ln
    except (struct.error, IndexError):
        return out
    return out


def frames_clpi_ep_map(data: bytes) -> list:
    """Klíčové snímky obrazové stopy klipu z mapy EP_map: [(čas 45 kHz, číslo zdrojového paketu)] podle času."""
    if not data or len(data) < 28 or data[:4] != b"HDMV":
        return []
    try:
        cpi = struct.unpack_from(">I", data, 16)[0]
        if not cpi or cpi + 8 > len(data) or struct.unpack_from(">I", data, cpi)[0] == 0:
            return []
        ep = cpi + 6
        best = None
        for i in range(data[ep + 1]):
            q = ep + 2 + 12 * i
            pid = struct.unpack_from(">H", data, q)[0]
            x = int.from_bytes(data[q + 2:q + 8], "big")
            st_type, n_c, n_f = (x >> 34) & 0xF, (x >> 18) & 0xFFFF, x & 0x3FFFF
            addr = struct.unpack_from(">I", data, q + 8)[0]
            if st_type == 1 and best is None:                      # první obrazová stopa (hlavní obraz)
                best = (pid, n_c, n_f, ep + addr)
        if best is None:
            return []
        _pid, n_c, n_f, base = best
        fine0 = base + struct.unpack_from(">I", data, base)[0]
        # S10 (2.16.0-dev.16, AUD-2.5d): tabulky musí ležet v souboru a odkazy hrubé tabulky růst – poškozený klip
        # s přeskakujícími odkazy jinak znamenal miliardy kroků (vyčerpání CPU a paměti workeru)
        if base + 4 + 8 * n_c > len(data) or fine0 + 4 * n_f > len(data):
            return []
        coarse = []
        for i in range(n_c):
            a = struct.unpack_from(">I", data, base + 4 + 8 * i)[0]
            coarse.append((a >> 14, a & 0x3FFF, struct.unpack_from(">I", data, base + 8 + 8 * i)[0]))
            if len(coarse) > 1 and coarse[-1][0] < coarse[-2][0]:
                return []
        out = []
        for ci, (ref, cpts, cspn) in enumerate(coarse):
            last = coarse[ci + 1][0] if ci + 1 < len(coarse) else n_f
            for j in range(ref, min(last, n_f)):
                v = struct.unpack_from(">I", data, fine0 + 4 * j)[0]
                out.append((((cpts & ~1) << 18) + (((v >> 17) & 0x7FF) << 8), (cspn & ~0x1FFFF) + (v & 0x1FFFF)))
        out.sort()
        return out
    except (struct.error, IndexError):
        return []


def frames_clpi_packets(data: bytes) -> tuple:
    """(počet paketů, začátek a délka klipu v 45 kHz) – pro odhad polohy, když klip nemá mapu klíčových snímků."""
    try:
        seq = struct.unpack_from(">I", data, 8)[0]
        packets = struct.unpack_from(">I", data, 56)[0]
        start = end = 0
        if seq and seq + 6 <= len(data) and data[seq + 5]:
            p = seq + 6
            if p + 6 <= len(data) and data[p + 4]:
                p += 6
                start, end = struct.unpack_from(">II", data, p + 6)
        return packets, start, max(0, end - start)
    except (struct.error, IndexError):
        return 0, 0, 0


def _frames_ci(names, want: str) -> str:
    for n in names or []:
        if n.lower() == want.lower():
            return n
    return want


def frames_bd_spots(reader, playlist: int, positions, secs: float = 0.0) -> tuple:
    """Polohy v titulu Blu-ray (sekundy) → ([(soubor .m2ts, bajt, délka) nebo None], délka titulu v s). secs = úsek dlouhý tolik sekund
    (zvuk, svc_roles; nejvýš do konce klipu), jinak jen snímek."""
    pl_name = _frames_ci(reader.names("BDMV/PLAYLIST"), f"{int(playlist):05d}.mpls")
    items = frames_mpls_items(reader.read(f"BDMV/PLAYLIST/{pl_name}"))
    if not items:
        raise FramesError("no_playlist", f"{int(playlist):05d}.mpls")
    ci_names, st_names = reader.names("BDMV/CLIPINF"), reader.names("BDMV/STREAM")
    cum, t = [], 0.0
    for clip, t_in, t_out in items:
        cum.append((t, clip, t_in, t_out))
        t += (t_out - t_in) / FRAMES_T45
    eps = {}
    out = []
    for pos in positions:
        seg = cum[0]
        for c in cum:
            if c[0] <= float(pos):
                seg = c
        t0, clip, t_in, t_out = seg
        ts = max(t_in, min(t_out - 1, int(t_in + (float(pos) - t0) * FRAMES_T45)))
        if clip not in eps:
            cdata = reader.read("BDMV/CLIPINF/" + _frames_ci(ci_names, f"{clip}.clpi"))
            eps[clip] = (frames_clpi_ep_map(cdata), frames_clpi_packets(cdata))
        ep, (packets, c_start, c_len) = eps[clip]
        m2ts = "BDMV/STREAM/" + _frames_ci(st_names, f"{clip}.m2ts")
        if ep:
            k = 0
            for i, (pts, _spn) in enumerate(ep):
                if pts <= ts:
                    k = i
                else:
                    break
            a = ep[k][1] * 192
            nxt = ep[k + 1][1] * 192 if k + 1 < len(ep) else a + FRAMES_BD_CHUNK_MAX
            ln = max(FRAMES_BD_CHUNK_MIN, min(FRAMES_BD_CHUNK_MAX, nxt - a + FRAMES_BD_CHUNK_TAIL))
            if secs:
                end = min(t_out, ts + int(secs * FRAMES_T45))
                b = next((spn * 192 for pts, spn in ep[k + 1:] if pts >= end), reader.size(m2ts))
                ln = max(FRAMES_BD_CHUNK_MIN, min(ROLES_CHUNK_MAX, b - a))
        elif packets and c_len:                                    # bez mapy: odhad podle času, úsek 8 MB
            frac = max(0.0, min(1.0, (ts - c_start) / c_len))
            a = int(packets * frac) * 192
            ln = FRAMES_BD_CHUNK_MAX
        else:
            out.append(None)
            continue
        out.append((m2ts, a, ln))
    return out, t


# ------------------------------------------------------------------------------ ISO, které HandBrake ani 7-Zip neotevřou
# (2.17.0-dev.8) Některá vydání Blu-ray mají popis metadatového souboru UDF zapsaný starším způsobem (File Entry, značka 261,
# místo Extended File Entry, 266). Obraz je v pořádku a Windows i UdfImage ho přečtou, ale knihovna Blu-ray v HandBrake
# (libudfread) i 7-Zip ho odmítnou. Potřebné soubory disku se proto přečtou odtud do složky BDMV a HandBrake i mkvmerge dostanou ji:
#   sken v Přípravě (Manager, iso_local.py) – klipy jen v místech náhledů, zbytek souboru je „díra“, která nezabírá místo;
#   převod (oba workery, iso_unpack_for_job) – celé klipy titulu do Temp, dál stejně jako Blu-ray ve složce.
ISO_COPY_CHUNK = 8 << 20
ISO_SMALL_MAX = 32 << 20               # playlisty, popisy klipů, index, názvy disku
ISO_TREE_MAX = 20000
ISO_MIN_PREVIEWS = 3                   # HandBrake 1.12 dělá nejméně 3 náhledy, i když se mu řekne míň


def iso_needs_own_reader(path: str) -> bool:
    """Blu-ray v ISO, které HandBrake ani 7-Zip neotevřou, ale UdfImage ano. Čte jen pár sektorů."""
    if not str(path or "").lower().endswith(".iso") or not os.path.isfile(path):
        return False
    try:
        with UdfImage(path) as u:
            return any(m["kind"] == "meta" and m.get("tag") != 266 for m in u.maps) and u.find("BDMV/index.bdmv") is not None
    except (FramesError, OSError):
        return False


def iso_tree(u, skip=("JAR", "BDJO", "AUXDATA")) -> list:
    """Obsah složky BDMV v obrazu: [{"path", "size", "dir"}] v pořadí na disku (stejný tvar jako výpis 7-Zipu)."""
    out = []

    def walk(ref, pre, depth):
        for name, is_dir, icb in u.listdir(ref).values():
            if len(out) >= ISO_TREE_MAX:
                return
            if name in (".", "..") or "/" in name or "\\" in name:
                continue
            rel = f"{pre}/{name}"
            if is_dir:
                out.append({"path": rel, "size": 0, "dir": True})
                if depth < 3 and name.upper() not in skip:
                    walk(icb, rel, depth + 1)
            else:
                out.append({"path": rel, "size": int(u._entry(*icb, data=True)[0]), "dir": False})

    for name, is_dir, icb in u.listdir(u.root).values():
        if is_dir and name.upper() == "BDMV":
            out.append({"path": name, "size": 0, "dir": True})
            walk(icb, name, 1)
    return out


def iso_copy_file(u, rel: str, dst: str, ranges: list = None, on_bytes=None) -> int:
    """Soubor z obrazu do dst. ranges = [(od, do)] jen tyhle úseky – zbytek zůstane jako díra (soubor má plnou velikost).
    on_bytes(počet) po každém kusu (smí vyvolat výjimku = konec). Vrací zapsané bajty; zkrácený obraz → OSError."""
    hit = u.find(rel)
    if not hit:
        raise FramesError("udf", rel)
    size, exts = hit
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    done = 0
    with open(dst, "wb") as f:
        if exts and exts[0][0] == "embedded":
            f.write(exts[0][1][:size])
            return size
        if ranges is not None:
            f.truncate(size)
        pos = 0
        for start, ln in exts:
            ln = min(ln, size - pos)
            for a, b in ([(0, size)] if ranges is None else ranges):
                a, b = max(a, pos), min(b, pos + ln)
                if a >= b:
                    continue
                u.f.seek(start + (a - pos))
                f.seek(a)
                while a < b:
                    d = u.f.read(min(ISO_COPY_CHUNK, b - a))
                    if not d:
                        raise OSError(errno.EIO, f"{os.path.basename(rel)}: {a} / {size}")
                    f.write(d)
                    a += len(d)
                    done += len(d)
                    if on_bytes is not None:
                        on_bytes(len(d))
            pos += ln
        if pos < size:
            raise OSError(errno.EIO, f"{os.path.basename(rel)}: {pos} / {size}")
    return done


def iso_copy_small(u, out_dir: str, tree: list, backup: bool = False) -> dict:
    """Playlisty, popisy klipů, index a názvy disku do složky out_dir (backup: i záložní playlisty). → {"00800": obsah playlistu}."""
    pls = {}
    for it in tree:
        up = it["path"].upper().split("/")
        if it["dir"] or it["size"] > ISO_SMALL_MAX:
            continue
        if len(up) == 2 or (len(up) == 3 and up[1] in ("PLAYLIST", "CLIPINF")) or (len(up) == 4 and up[1:3] == ["META", "DL"] and up[3].endswith(".XML")) or \
                (backup and len(up) == 4 and up[1:3] == ["BACKUP", "PLAYLIST"]):
            dst = os.path.join(out_dir, *it["path"].split("/"))
            iso_copy_file(u, it["path"], dst)
            if up[1] == "PLAYLIST" and up[-1].endswith(".MPLS"):
                with open(dst, "rb") as f:
                    pls[up[-1][:-5]] = f.read()
    return pls


def iso_scan_view(iso: str, out_dir: str, items: list, scale: float = 1.0) -> dict:
    """Složka BDMV pro sken HandBrake: items = [(playlist, počet náhledů)]. Klipy mají plnou velikost, ale data jen v místech,
    kam HandBrake při skenu skočí (náhled i z n = i / (n + 1) délky titulu, od nejbližšího klíčového snímku), asi 6 sekund filmu –
    na obraz i všechny zvukové stopy. → {"bytes"}; disk bez podpory děr → OSError."""
    reader = _FramesIso(iso)
    try:
        u = reader.u
        tree = iso_tree(u)
        pls = iso_copy_small(u, out_dir, tree)
        streams = {it["path"].split("/")[-1][:5]: it for it in tree if not it["dir"] and it["path"].upper().startswith("BDMV/STREAM/")
                   and it["path"].upper().endswith(".M2TS")}
        want = {}
        for playlist, n in items:
            its = frames_mpls_items(pls.get(f"{int(playlist):05d}") or b"")
            dur = sum(b - a for _c, a, b in its) / FRAMES_T45
            if not its or dur <= 0:
                continue
            size = sum(streams[c]["size"] for c in {c for c, _a, _b in its} if c in streams)
            rate = size / dur
            fwd, back = (int(max(lo, min(hi, rate * sec)) * scale) for lo, hi, sec in ((16 << 20, 96 << 20, 4.5), (4 << 20, 24 << 20, 1.5)))
            n = max(ISO_MIN_PREVIEWS, int(n))
            for sp in frames_bd_spots(reader, int(playlist), [dur * (i + 1) / (n + 1.0) for i in range(n)])[0]:
                if sp is not None:
                    want.setdefault(sp[0].split("/")[-1][:5], []).append((max(0, sp[1] - back) // 6144 * 6144, sp[1] + fwd))
        total, checked = 0, False
        for clip, rng in want.items():
            it = streams.get(clip)
            if it is None:
                continue
            merged = []
            for a, b in sorted((a, min(b, it["size"])) for a, b in rng):
                if merged and a <= merged[-1][1]:
                    merged[-1] = (merged[-1][0], max(b, merged[-1][1]))
                else:
                    merged.append((a, b))
            dst = os.path.join(out_dir, *it["path"].split("/"))
            if not checked and it["size"] > (256 << 20):
                checked = True                                       # disk bez děr by zabral celou velikost klipu
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                with open(dst, "wb") as f:
                    f.truncate(it["size"])
                if getattr(os.stat(dst), "st_blocks", 1 << 40) * 512 > (64 << 20):
                    os.remove(dst)
                    raise OSError(errno.ENOTSUP, "the folder does not support sparse files")
            total += iso_copy_file(u, it["path"], dst, merged)
        return {"bytes": total}
    finally:
        reader.close()


def iso_unpack_for_job(iso: str, dst_dir: str, job_id: int, playlist: str, is_cancelled_fn, on_progress_fn) -> str:
    """Titul Blu-ray (playlist „00800“) z obrazu, který HandBrake neotevře, do složky dst_dir – klipy celé. Vrací kořen disku.
    Málo místa v Temp → OSError ENOSPC (jako stažení zdroje přes Manager), zrušená úloha → InterruptedError."""
    # délka cesty: pod Windows nejvýš 260 znaků i s „BDMV\\STREAM\\00000.m2ts“
    root = os.path.join(dst_dir, os.path.splitext(os.path.basename(iso))[0][:60].strip(" .") or "disc")
    shutil.rmtree(dst_dir, ignore_errors=True)
    os.makedirs(root, exist_ok=True)
    try:
        with UdfImage(iso) as u:
            tree = iso_tree(u)
            clips = {c for c, _a, _b in frames_mpls_items(iso_copy_small(u, root, tree).get(playlist) or b"")}
            files = [it for it in tree if not it["dir"] and it["path"].upper().startswith("BDMV/STREAM/") and
                     it["path"].upper().endswith(".M2TS") and it["path"].split("/")[-1][:5] in clips]
            if not clips or len(files) < len(clips):
                raise FramesError("no_playlist", f"{playlist}.mpls")
            total, gb = sum(it["size"] for it in files), 1024 ** 3
            need_b = total + min(10 * gb, total // 4) + gb // 2      # klipy a místo na převod
            with _relay_todo_lock:
                free_b = shutil.disk_usage(root).free - sum(v for k, v in _RELAY_TODO.items() if k != job_id)
                if free_b < need_b:
                    raise OSError(errno.ENOSPC, T('w_relay_no_space', f'{max(0, free_b) / gb:.1f}', f'{need_b / gb:.1f}', f'{total / gb:.1f}'))
                _RELAY_TODO[job_id] = total
            done, t0, last = [0], time.time(), [0.0, time.time()]

            def _on_bytes(n):
                now_t = time.time()
                done[0] += n
                _RELAY_TODO[job_id] = max(0, total - done[0])
                remote = now_t - last[1] >= RELAY_REMOTE_CHECK_S
                if remote:
                    last[1] = now_t
                if is_cancelled_fn(remote):
                    raise InterruptedError("Cancelled")
                if now_t - last[0] >= 0.5 or done[0] >= total:
                    last[0] = now_t
                    elap = max(0.001, now_t - t0)
                    on_progress_fn(done[0] * 100.0 / max(1, total), done[0] / elap / (1024 * 1024), done[0], int(elap), now_t)

            for it in files:
                iso_copy_file(u, it["path"], os.path.join(root, *it["path"].split("/")), on_bytes=_on_bytes)
        return root
    except BaseException:
        shutil.rmtree(dst_dir, ignore_errors=True)
        raise
    finally:
        with _relay_todo_lock:
            _RELAY_TODO.pop(job_id, None)


# ------------------------------------------------------------------------------ DVD: IFO, buňky, VOBU
def _frames_bcd(x: int) -> int:
    return (x >> 4) * 10 + (x & 0xF)


def _frames_dvd_time(b: bytes, p: int) -> float:
    fr = b[p + 3]
    fps = 30000 / 1001 if (fr >> 6) == 3 else 25.0
    return _frames_bcd(b[p]) * 3600 + _frames_bcd(b[p + 1]) * 60 + _frames_bcd(b[p + 2]) + _frames_bcd(fr & 0x3F) / fps


def _frames_dvd_pgc(vmg: bytes, read_vts_ifo, title: int) -> tuple:
    """Titul DVD (číslo jako v HandBrake = pořadí v tabulce titulů VIDEO_TS.IFO) → (VTS, IFO titulové sady, kde v něm začíná program titulu)."""
    if not vmg or vmg[:12] != b"DVDVIDEO-VMG":
        raise FramesError("no_title", "VIDEO_TS.IFO")
    try:
        tt = struct.unpack_from(">I", vmg, 0xC4)[0] * FRAMES_SECTOR
        n = struct.unpack_from(">H", vmg, tt)[0]
        if not 1 <= int(title) <= n:
            raise FramesError("no_title", str(title))
        e = tt + 8 + 12 * (int(title) - 1)
        vts, ttn = vmg[e + 6], vmg[e + 7]
        ifo = read_vts_ifo(vts)
        if not ifo or ifo[:12] != b"DVDVIDEO-VTS":
            raise FramesError("no_title", f"VTS_{vts:02d}_0.IFO")
        ptt = struct.unpack_from(">I", ifo, 0xC8)[0] * FRAMES_SECTOR
        pgci = struct.unpack_from(">I", ifo, 0xCC)[0] * FRAMES_SECTOR
        if not 1 <= ttn <= struct.unpack_from(">H", ifo, ptt)[0]:
            raise FramesError("no_title", f"TTN {ttn}")
        off = struct.unpack_from(">I", ifo, ptt + 8 + 4 * (ttn - 1))[0]
        pgcn = struct.unpack_from(">H", ifo, ptt + off)[0]
        return vts, ifo, pgci + struct.unpack_from(">I", ifo, pgci + 8 + 8 * (pgcn - 1) + 4)[0]
    except (struct.error, IndexError):
        raise FramesError("no_title", f"IFO {title}")


def frames_dvd_audio(vmg: bytes, read_vts_ifo, title: int) -> list:
    """Zvukové stopy titulu v pořadí, jaké má HandBrake (libhb dvdnav: vlastnosti stop v IFO a které z nich titul používá) → [číslo podproudu
    ve VOB, jak ho hlásí FFmpeg: AC3 0x80, DTS 0x88, LPCM 0xA0, MPEG 0x1C0, vždy plus pozice stopy] (2.20.0-dev.16)."""
    _vts, ifo, pgc = _frames_dvd_pgc(vmg, read_vts_ifo, title)
    out = []
    try:
        for i in range(min(8, ifo[0x203])):
            fmt, ctl = ifo[0x204 + 8 * i] >> 5, struct.unpack_from(">H", ifo, pgc + 0x0C + 2 * i)[0]
            base = {0: 0x80, 2: 0x1C0, 3: 0x1C0, 4: 0xA0, 6: 0x88}.get(fmt)
            if ctl & 0x8000 and base is not None:
                out.append(base + (ctl >> 8 & 0x7F))
    except (struct.error, IndexError):
        raise FramesError("no_title", f"IFO {title}")
    return list(dict.fromkeys(out))


def frames_dvd_title_cells(vmg: bytes, read_vts_ifo, title: int):
    """Titul DVD → (VTS, [(první sektor, poslední sektor, délka s)], IFO titulové sady). Sektory od začátku VTS_xx_1.VOB; u bloku úhlů jen
    první úhel."""
    vts, ifo, pgc = _frames_dvd_pgc(vmg, read_vts_ifo, title)
    try:
        n_cells = ifo[pgc + 3]
        cpi = pgc + struct.unpack_from(">H", ifo, pgc + 0xE8)[0]
        cells = []
        for i in range(n_cells):
            c = cpi + 24 * i
            mode, btype = (ifo[c] >> 6) & 3, (ifo[c] >> 4) & 3
            if btype == 1 and mode not in (0, 1):                  # blok úhlů: jen první úhel
                continue
            first, last = struct.unpack_from(">I", ifo, c + 8)[0], struct.unpack_from(">I", ifo, c + 0x14)[0]
            if last >= first:
                cells.append((first, last, _frames_dvd_time(ifo, c + 4)))
    except (struct.error, IndexError):
        raise FramesError("no_title", f"IFO {title}")
    if not cells:
        raise FramesError("no_title", f"{title}: no cells")
    return vts, cells, ifo


def frames_dvd_vobu_starts(ifo: bytes) -> list:
    """Začátky VOBU (sektory od začátku VTS_xx_1.VOB) z tabulky VTS_VOBU_ADMAP – snímek pak začne skupinou snímků."""
    try:
        p = struct.unpack_from(">I", ifo, 0xE4)[0] * FRAMES_SECTOR
        end = struct.unpack_from(">I", ifo, p)[0]
        n = max(0, min((end + 1 - 4) // 4, (len(ifo) - p - 4) // 4, 2000000))
        return list(struct.unpack_from(">%dI" % n, ifo, p + 4)) if n else []
    except (struct.error, IndexError):
        return []


def frames_dvd_spots(reader, title: int, positions, size: int = 0) -> tuple:
    """Polohy v titulu DVD → ([(seznam částí [(VOB, bajt, délka)]) nebo None], délka titulu v s). size = kolik bajtů (jinak jen snímek)."""
    vt_names = reader.names("VIDEO_TS")
    vmg = reader.read("VIDEO_TS/" + _frames_ci(vt_names, "VIDEO_TS.IFO"))
    vts, cells, ifo = frames_dvd_title_cells(
        vmg, lambda v: reader.read("VIDEO_TS/" + _frames_ci(vt_names, f"VTS_{v:02d}_0.IFO")), title)
    vobu = frames_dvd_vobu_starts(ifo)
    vobs = []
    for k in range(1, 10):
        nm = "VIDEO_TS/" + _frames_ci(vt_names, f"VTS_{vts:02d}_{k}.VOB")
        sz = reader.size(nm)
        if sz < 0:
            break
        vobs.append((nm, sz))
    if not vobs:
        raise FramesError("no_title", f"VTS_{vts:02d}_1.VOB")
    dur = sum(c[2] for c in cells)
    out = []
    for pos in positions:
        acc, sec = 0.0, cells[-1][0]
        for first, last, d in cells:
            if float(pos) < acc + d:
                frac = max(0.0, min(1.0, (float(pos) - acc) / d)) if d > 0 else 0.0
                sec = first + int(frac * (last - first))
                break
            acc += d
        if vobu:
            i = bisect.bisect_right(vobu, sec) - 1
            if i >= 0:
                sec = vobu[i]
        off, left, parts = sec * FRAMES_SECTOR, size or FRAMES_DVD_CHUNK, []
        for nm, sz in vobs:
            if off >= sz:
                off -= sz
                continue
            take = min(left, sz - off)
            parts.append((nm, off, take))
            left -= take
            off = 0
            if left <= 0:
                break
        out.append(parts or None)
    return out, dur


# ------------------------------------------------------------------------------ FFmpeg: snímky jedním během
def frames_vf(fset: str, width: int, hdr: bool) -> str:
    """Řetězec filtrů pro jeden snímek: čtvercové body (u „full“ ne – rozměr jako zdroj kvůli ořezu), zmenšení (nikdy
    nezvětšit), HDR → běžné barvy filtrem scale (bez zscale), plný rozsah pro JPEG."""
    v = []
    if fset != "full":
        v.append("scale=w='trunc(iw*sar/2)*2':h=ih,setsar=1")
        if width:
            v.append(f"scale=w='min({int(width)},iw)':h=-2:flags=bicubic")
    if hdr:
        v.append("scale=out_transfer=bt709:out_primaries=bt709:out_color_matrix=bt709:out_range=pc")
    else:
        v.append("scale=out_color_matrix=bt709:out_range=pc")
    v.append("format=yuvj420p")
    return ",".join(v)


# Prokládaný zdroj (2.16.0-dev.25): Bwdif pozná pohyb jen ze sousedních snímků – nad jedním samostatným snímkem nechal
# řádky, jak byly. Proto tři snímky po sobě a z nich prostřední (kratší úsek se doplní posledním snímkem).
FRAMES_DEINT = ("trim=end_frame=3,setpts=N/(25*TB),tpad=stop=2:stop_mode=clone,bwdif=mode=send_frame:deint=all,"
                "select=eq(n\\,1),setpts=PTS-STARTPTS")


def frames_ffmpeg_cmd(ffmpeg: str, inputs: list, out_pattern: str, vf: str, quality: int = 4,
                      interlaced: bool = False) -> list:
    """inputs = [{"path", "fmt" ("mpegts" / "mpeg" / None), "ss" (sekundy – soubor se skokem) nebo None}].
    Všechny vstupy → první snímek každého (prokládaný bez prokládání) → jeden řetězec filtrů (concat) → out_pattern
    (%02d = 01, 02 …)."""
    cmd = [ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-filter_threads", "2"]
    for inp in inputs:
        if inp.get("ss") is not None:                             # soubor: skok na klíčový snímek před polohou
            cmd += ["-ss", f"{float(inp['ss']):.3f}", "-noaccurate_seek", "-probesize", "1000000",
                    "-analyzeduration", "0", "-threads", "1"]
        else:                                                      # úsek disku: jen snímky I (prokládaný všechny)
            cmd += ["-skip_frame", "default" if interlaced else "nointra", "-threads", "2", "-probesize", "1000000",
                    "-analyzeduration", "0"]
        if inp.get("fmt"):
            cmd += ["-f", inp["fmt"]]
        cmd += ["-i", inp["path"]]
    n = len(inputs)
    pick = FRAMES_DEINT if interlaced else "trim=end_frame=1,setpts=PTS-STARTPTS"
    parts = [f"[{i}:v:0]{pick}[s{i}]" for i in range(n)]
    chain = "".join(f"[s{i}]" for i in range(n)) + f"concat=n={n}:v=1:a=0,setpts=N/(25*TB),{vf}[out]"
    return cmd + ["-filter_complex", ";".join(parts + [chain]), "-map", "[out]", "-fps_mode", "passthrough",
                  "-frames:v", str(n), "-q:v", str(int(quality)), "-y", out_pattern]


def frames_run(cmd: list, should_stop=None, timeout: float = FRAMES_TIMEOUT_S, cpus=None, popen_kw=None, feed=None, tail: int = 600) -> tuple:
    """Spustí nástroj (vlastní skupina procesů, jádra jako převody) a čeká; zastavení / limit času ukončí celý strom. feed = kousky dat
    na jeho standardní vstup (úsek disku bez dočasného souboru). → (rc, posledních pár řádků chyb), chyba „read“ = zdroj přestal odpovídat"""
    kw = dict(popen_kw if popen_kw is not None else svc_popen_kwargs())
    if feed is not None:
        kw["stdin"] = subprocess.PIPE
    t0 = time.monotonic()
    p = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, **kw)
    svc_apply_affinity(p.pid, cpus)
    stopped = [False]
    done = threading.Event()

    def _watch():
        n = 0
        while not done.wait(0.3):
            n += 1
            if n in (2, 6):
                svc_apply_affinity(p.pid, cpus)
            if (should_stop is not None and should_stop()) or time.monotonic() - t0 > timeout:
                stopped[0] = True
                kill_process_tree(p, wait_s=2.0)
                return
    threading.Thread(target=_watch, name="frames-watch", daemon=True).start()

    lost = [False]

    def _feed():
        it = iter(feed)
        try:
            while True:
                try:
                    x = next(it)
                except StopIteration:
                    break
                except (OSError, ValueError, FramesError):         # zdroj přestal odpovídat
                    lost[0] = True
                    break
                p.stdin.write(x)
        except (OSError, ValueError):                              # nástroj už má dost a vstup zavřel
            pass
        finally:
            try:
                p.stdin.close()
            except OSError:
                pass
    fd = threading.Thread(target=_feed, name="frames-feed", daemon=True) if feed is not None else None
    try:
        if fd is not None:
            fd.start()
            err = p.stderr.read() or b""
            p.wait()
        else:
            err = p.communicate()[1] or b""
    except Exception:
        kill_process_tree(p, wait_s=2.0)
        err = b""
    finally:
        done.set()
    if fd is not None:
        fd.join(30.0)                                              # další místo čte tentýž otevřený obraz disku – dvě čtení naráz by se popletla (2.20.0-dev.16)
        if not stopped[0] and (lost[0] or fd.is_alive()):
            return -9, "read"
    if stopped[0]:
        return -9, "cancelled" if (should_stop is not None and should_stop()) else "timeout"
    return p.returncode, err.decode("utf-8", "replace")[-tail:]


def _frames_jpeg_size(b: bytes) -> tuple:
    """(šířka, výška) z hlavičky JPEG (značka SOF), jinak (0, 0)."""
    i = 2
    while i + 9 < len(b) and b[i] == 0xFF:
        mk = b[i + 1]
        if mk in (0xC0, 0xC1, 0xC2, 0xC3):
            h, w = struct.unpack_from(">HH", b, i + 5)
            return w, h
        if mk in (0xD8, 0x01) or 0xD0 <= mk <= 0xD7:
            i += 2
            continue
        i += 2 + struct.unpack_from(">H", b, i + 2)[0]
    return 0, 0


def _frames_collect(work_dir: str, prefix: str, n: int) -> list:
    out = []
    for i in range(n):
        p = os.path.join(work_dir, f"{prefix}{i + 1:02d}.jpg")
        try:
            d = open(p, "rb").read() if os.path.isfile(p) else b""
        except OSError:
            d = b""
        out.append(d if d[:2] == b"\xff\xd8" and len(d) <= FRAMES_JPEG_MAX else b"")
    return out


def frames_extract(ffmpeg: str, inputs: list, work_dir: str, fset: str, width: int, hdr: bool, interlaced: bool,
                   should_stop=None, cpus=None, popen_kw=None, tag: str = "f") -> tuple:
    """Snímky z vstupů jedním během FFmpeg; když jich vyjde méně (některý úsek se nepovedl), každý vstup zvlášť,
    aby bylo jasné, který snímek chybí. → ([JPEG nebo b""], poslední chyba)"""
    vf = frames_vf(fset, width, hdr)
    q = FRAMES_QUALITY.get(fset, 4)
    live = [i for i, x in enumerate(inputs) if x]
    res = [b""] * len(inputs)
    if not live:
        return res, "no_input"
    rc, err = frames_run(frames_ffmpeg_cmd(ffmpeg, [inputs[i] for i in live], os.path.join(work_dir, f"{tag}_%02d.jpg"),
                                           vf, q, interlaced), should_stop, cpus=cpus, popen_kw=popen_kw)
    if rc != 0 and hdr and ("out_transfer" in err or "out_primaries" in err):
        # starší FFmpeg (záloha Manageru bez sady nástrojů) filtr scale bez převodu HDR nezná → snímky bez převodu
        vf = frames_vf(fset, width, False)
        rc, err = frames_run(frames_ffmpeg_cmd(ffmpeg, [inputs[i] for i in live], os.path.join(work_dir, f"{tag}_%02d.jpg"),
                                               vf, q, interlaced), should_stop, cpus=cpus, popen_kw=popen_kw)
    got = _frames_collect(work_dir, f"{tag}_", len(live))
    if rc == 0 and all(got):
        for i, d in zip(live, got):
            res[i] = d
        return res, ""
    if err in ("cancelled", "timeout"):
        return res, err
    last = err
    for i in live:                                                 # záloha: po jednom (převod HDR pak u každého)
        if should_stop is not None and should_stop():
            return res, "cancelled"
        rc1, err1 = frames_run(frames_ffmpeg_cmd(ffmpeg, [inputs[i]], os.path.join(work_dir, f"{tag}{i}_%02d.jpg"), vf, q,
                                                 interlaced), should_stop, cpus=cpus, popen_kw=popen_kw)
        d = _frames_collect(work_dir, f"{tag}{i}_", 1)[0]
        res[i] = d
        if not d:
            last = err1 or last
    return res, last


def frames_hb_clip(hb: str, src: str, title: int, pos: float, out_mkv: str, should_stop=None, cpus=None,
                   popen_kw=None) -> bool:
    """Záloha: HandBrakeCLI převede ~0,2 s od polohy (x264, bez zvuku a ořezu, rozměr jako zdroj) do malého MKV.
    Náhledy skenu aspoň 2 jako u ostatních skenů HandBrake ve workeru (2.16.0-dev.3)."""
    cmd = [hb, "-i", src, "-t", str(int(title)), "--previews", "2:0", "--start-at", f"seconds:{max(0.0, float(pos)):.3f}",
           "--stop-at", "seconds:0.2", "-e", "x264", "--encoder-preset", "ultrafast", "-q", "16", "-a", "none",
           "-s", "none", "--crop", "0:0:0:0", "--auto-anamorphic", "-o", out_mkv]
    rc, _err = frames_run(cmd, should_stop, timeout=FRAMES_TIMEOUT_S, cpus=cpus, popen_kw=popen_kw)
    return rc == 0 and os.path.isfile(out_mkv) and os.path.getsize(out_mkv) > 0


def frames_args_ok(a: dict) -> bool:
    """Kontrola úlohy náhledů od Manageru (rozsahy, druh zdroje, počet a polohy snímků)."""
    try:
        if a.get("set") not in FRAMES_SETS or a.get("src_kind") not in ("file", "bd", "dvd", "iso", "iso_bd", "iso_dvd"):
            return False
        pos = a.get("positions")
        if not isinstance(pos, list) or not 1 <= len(pos) <= FRAMES_MAX_N:
            return False
        if any(not (0 <= float(x) < 360000) for x in pos):
            return False
        if not 0 <= int(a.get("width", 0)) <= FRAMES_MAX_W:
            return False
        if not 0 <= int(a.get("title", 0)) <= 100000 or not -1 <= int(a.get("playlist", -1)) <= 99999:
            return False
        return True
    except (TypeError, ValueError, AttributeError):
        return False


def frames_inputs(kind: str, src: str, a: dict, positions: list, work_dir: str) -> tuple:
    """Místa zdroje pro FFmpeg: soubor se skokem, u disku a obrazu malý úsek od klíčového snímku v dočasné složce (náhledy i měření zrna).
    → ([{"path", "ss" / "fmt"} nebo None], přečteno bajtů, chyba, podrobnosti)"""
    inputs, reader, read, err, detail = [None] * len(positions), None, 0, "", ""
    try:
        if kind == "file":
            if not os.path.isfile(src):
                raise FramesError("no_source")
            return [{"path": src, "ss": p} for p in positions], 0, "", ""
        reader, disc = frames_open_disc(src)
        if disc == "bd":
            spots, _dur = frames_bd_spots(reader, int(a.get("playlist", -1)), positions)
            for i, sp in enumerate(spots):
                if sp is None:
                    continue
                data = reader.read(sp[0], sp[1], sp[2])
                if len(data) < 188 * 16:
                    continue
                p = os.path.join(work_dir, f"c{i:02d}.m2ts")
                with open(p, "wb") as f:
                    f.write(data[:len(data) - len(data) % 192])
                inputs[i] = {"path": p, "fmt": "mpegts"}
        else:
            spots, _dur = frames_dvd_spots(reader, int(a.get("title") or 1), positions)
            for i, parts in enumerate(spots):
                if not parts:
                    continue
                p = os.path.join(work_dir, f"c{i:02d}.vob")
                with open(p, "wb") as f:
                    for nm, off, ln in parts:
                        f.write(reader.read(nm, off, ln))
                if os.path.getsize(p) >= 2048 * 4:
                    inputs[i] = {"path": p, "fmt": "mpeg"}
        read = int(reader.read_bytes)
    except FramesError as e:
        err, detail = e.code, e.detail
    except OSError as e:
        err, detail = "read", str(e)[:200]
    finally:
        if reader is not None:
            reader.close()
    return inputs, read, err, detail


def svc_frames(a: dict, tools: dict, src: str, work_dir: str, should_stop=None, on_frac=None, cpus=None,
               popen_kw=None, hb_src: str = "") -> dict:
    """Náhledy (servisní úloha „frames“): a = {"set", "src_kind", "positions" [s], "width", "hdr", "interlaced",
    "title" (číslo titulu HandBrake), "playlist" (Blu-ray)}. → {"ok", "frames": [{"i", "pos", "jpg" (base64), "w",
    "h"}], "method" ("read" / "hb" / "mixed"), "err", "detail", "ms", "read"}"""
    t0 = time.monotonic()
    res = {"ok": False, "frames": [], "method": "read", "err": "", "detail": "", "ms": 0, "read": 0}
    os.makedirs(work_dir, exist_ok=True)
    ffmpeg = str((tools or {}).get("ffmpeg") or "")
    hb = str((tools or {}).get("hbcli") or "")
    if not ffmpeg or not os.path.isfile(ffmpeg):
        res["err"] = "ffmpeg_missing"
        return res
    fset = a.get("set") or "editor"
    positions = [float(x) for x in (a.get("positions") or [])][:FRAMES_MAX_N]
    width = 0 if fset == "full" else int(a.get("width") or 0)
    hdr, inter = bool(a.get("hdr")), bool(a.get("interlaced"))
    kind = str(a.get("src_kind") or "file")
    inputs, res["read"], err, detail = frames_inputs(kind, src, a, positions, work_dir)
    if should_stop is not None and should_stop():
        res.update(err="cancelled", ms=int((time.monotonic() - t0) * 1000))
        return res
    jpgs = [b""] * len(positions)
    if any(inputs):
        if on_frac:
            on_frac(0.3)
        jpgs, ferr = frames_extract(ffmpeg, inputs, work_dir, fset, width, hdr, inter, should_stop, cpus, popen_kw)
        if ferr and not err:
            err, detail = (ferr, "") if ferr in ("cancelled", "timeout") else ("ffmpeg", ferr[-300:])
    missing = [i for i, d in enumerate(jpgs) if not d]
    title = int(a.get("title") or 0)
    # S10 (2.16.0-dev.16, AUD-2.5c): po vypršení času FFmpeg (pomalý / poškozený zdroj) už žádná záloha přes HandBrakeCLI
    # a záloha jen do celkového limitu – dřív až 12 klipů po 240 s (servisní úloha blokovaná až ~50 min)
    deadline = t0 + FRAMES_TOTAL_S

    def _stop_or_late():
        return (should_stop is not None and should_stop()) or time.monotonic() > deadline
    if missing and err not in ("cancelled", "timeout") and hb and os.path.isfile(hb) and (kind == "file" or title > 0):
        hb_in = [None] * len(positions)                            # záloha HandBrakeCLI jen pro chybějící snímky
        for i in missing:
            if _stop_or_late():
                break
            mkv = os.path.join(work_dir, f"hb{i:02d}.mkv")
            if frames_hb_clip(hb, hb_src or src, title or 1, positions[i], mkv, _stop_or_late, cpus, popen_kw):
                hb_in[i] = {"path": mkv}
        if any(hb_in):
            got, herr = frames_extract(ffmpeg, hb_in, work_dir, fset, width, hdr, inter, should_stop, cpus, popen_kw, tag="h")
            for i in missing:
                if got[i]:
                    jpgs[i] = got[i]
            res["method"] = "hb" if len(missing) == len(positions) else "mixed"
            if herr and not detail:
                detail = herr[-300:]
    if not all(jpgs) and should_stop is not None and should_stop():
        err, detail = "cancelled", ""                              # zastaveno (i během zálohy HandBrakeCLI)
    frames = []
    for i, d in enumerate(jpgs):
        w, h = _frames_jpeg_size(d) if d else (0, 0)
        frames.append({"i": i, "pos": round(positions[i], 3), "jpg": base64.b64encode(d).decode("ascii") if d else "",
                       "w": w, "h": h})
    res["frames"] = frames
    res["ok"] = any(f["jpg"] for f in frames)
    res["err"] = "" if all(f["jpg"] for f in frames) else (err or "no_frames")
    res["detail"] = detail
    res["ms"] = int((time.monotonic() - t0) * 1000)
    if on_frac:
        on_frac(1.0)
    return res


# ==============================================================================
# SKUTEČNÝ PŘEVOD V NÁHLEDU (2.20.0-dev.10) – servisní úloha „try“
# ==============================================================================
# Náhled Po převodu v editoru skládá Manager jen ze snímku zdroje (ořez a rozměr). Tahle úloha pár vteřin filmu kolem téhož místa opravdu
# převede se současným nastavením úlohy a vrátí tentýž snímek z výsledku: je vidět, kolik zůstane zrna a detailů a jaký je tu datový tok.
# Náhled ukazuje klíčový snímek před polohou (až o několik vteřin dřív) – stejný snímek se ve výsledku najde podle obrazu.
# Od 2.20.0-dev.16 i bez obrázku („pic“ = 0, jen datový tok – měření velikosti souboru) a s datovým tokem zvuku ve zdroji („au“).
TRY_VER = 2
TRY_LEAD, TRY_SECS = 3, 5              # převádí se od 3 s před snímkem (kodér se rozjede), celkem 5 s
TRY_TIMEOUT_S = 900
TRY_W, TRY_H = 96, 54                  # malý černobílý obrázek, podle kterého se snímek hledá


def try_args_ok(a: dict) -> bool:
    """Kontrola úlohy od Manageru: druh zdroje, místo, úloha (Task) a úprava obrazu v číslech (bez obrázku není potřeba)."""
    try:
        g = (a.get("geo") or {}) if a.get("pic", 1) or a.get("q") else {"crop": [0] * 4, "pad": [0] * 4}
        return int(a.get("v") or 0) == TRY_VER and a.get("src_kind") in ("file", "bd", "dvd", "iso", "iso_bd", "iso_dvd") \
            and 0 <= float(a.get("pos", -1)) < 360000 and isinstance((a.get("item") or {}).get("Task"), dict) and len(json.dumps(a["item"])) <= 400000 \
            and all(len(g.get(k) or ()) == 4 and all(0 <= int(x) <= 8192 for x in g[k]) for k in ("crop", "pad")) and int(g.get("rot") or 0) in (0, 90, 180, 270) \
            and 0 <= int(a.get("title", 0)) <= 100000 and -1 <= int(a.get("playlist", -1)) <= 99999 \
            and len(a.get("au") or ()) <= 64 and all(0 <= int(x) <= 0x1FFF for x in a.get("au") or ())
    except (TypeError, ValueError, AttributeError):
        return False


_STAT_RE = re.compile(r"^\s+(BPS|NUMBER_OF_BYTES)(?:-\w+)?\s*:\s*(\d+)\s*$")


def src_stream_stats(txt: str) -> tuple:
    """Výpis FFmpeg o souboru → ([kb/s zvukových stop podle údajů mkvmerge, None = soubor je nemá], [bajty titulků nebo None]) v pořadí stop."""
    au, su, cur = [], [], None
    for ln in txt.splitlines():
        m = re.match(r"^\s*Stream #0:\d+.*?: (Audio|Subtitle|Video|Data|Attachment)", ln)
        if m:
            cur = {"Audio": au, "Subtitle": su}.get(m.group(1))
            if cur is not None:
                cur.append(None)
            continue
        m = _STAT_RE.match(ln)
        if m and cur:
            k, v = m.group(1), int(m.group(2))
            if cur is au and k == "BPS" and v > 0:
                au[-1] = round(v / 1000.0, 1)
            if cur is su and k == "NUMBER_OF_BYTES":
                su[-1] = v
    return au, su


def _try_audio(ffmpeg: str, inp: dict, kind: str, want: list, secs: float, work_dir: str, should_stop=None, cpus=None, popen_kw=None) -> dict:
    """Datový tok zvuku zdroje pro odhad velikosti souboru: {"a": {stopa: kb/s}, "x": [stopy přesně, podle údajů v MKV], "s": {titulky: bajty}}.
    Stopa = pořadí zvukové stopy od nuly, u úseku Blu-ray PID. Co v údajích není, se změří z paketů v tomhle místě."""
    out, maps = {"a": {}, "x": [], "s": {}}, {}
    kw = dict(popen_kw if popen_kw is not None else svc_popen_kwargs(), stdin=subprocess.DEVNULL)
    if kind == "file":
        try:
            r = subprocess.run([ffmpeg, "-hide_banner", "-i", inp["path"]], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=60, **kw)
            au, su = src_stream_stats((r.stderr or b"").decode("utf-8", "replace"))
        except (OSError, subprocess.SubprocessError):
            au, su = [], []
        out["s"] = {str(i): b for i, b in enumerate(su) if b is not None}
        for k in want:
            if k < len(au) and au[k] is not None:
                out["a"][str(k)] = au[k]
                out["x"].append(k)
            else:
                maps[k] = f"0:a:{k}"
    elif inp.get("fmt") == "mpegts":
        idx = {}
        for i, pid in _roles_streams(ffmpeg, inp["path"], "mpegts", cpus, popen_kw):
            idx.setdefault(pid, i)                                 # TrueHD a jeho jádro AC3 mají stejné PID – první je TrueHD
        maps = {k: f"0:{idx[k]}" for k in want if k in idx}
    if not maps:
        return out
    pk = os.path.join(work_dir, "au.txt")
    cmd = [ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-y"] + (["-ss", f"{float(inp['ss']):.3f}", "-t", f"{secs:g}"] if inp.get("ss") is not None else []) \
        + (["-f", inp["fmt"]] if inp.get("fmt") else []) + ["-i", inp["path"]]
    for m in maps.values():
        cmd += ["-map", m]
    frames_run([*cmd, "-c", "copy", "-f", "framecrc", pk], should_stop, timeout=60, cpus=cpus, popen_kw=popen_kw)
    try:
        with open(pk, "r", encoding="utf-8", errors="replace") as f:
            txt = f.read()
    except OSError:
        return out
    tb = {int(m.group(1)): int(m.group(2)) / max(1, int(m.group(3))) for m in re.finditer(r"^#tb (\d+): (\d+)/(\d+)", txt, re.M)}
    rows = {}
    for m in re.finditer(r"^(\d+),\s*-?\d+,\s*(-?\d+),\s*\d+,\s*(\d+),", txt, re.M):
        rows.setdefault(int(m.group(1)), []).append((int(m.group(2)), int(m.group(3))))
    for n, k in enumerate(maps):
        v = sorted(rows.get(n) or [])
        if len(v) >= 8:                                            # poslední paket jen ohraničuje čas
            sec = (v[-1][0] - v[0][0]) * tb.get(n, 0.0)
            if sec > 0.2:
                out["a"][str(k)] = round(sum(b for _t, b in v[:-1]) * 8 / 1000.0 / sec, 1)
    return out


def _try_source(ffmpeg: str, inp: dict, g: dict, interlaced: bool, out: str, cpus=None) -> tuple:
    """Snímek zdroje, který ukazuje náhled, po ořezu a otočení zmenšený na TRY_W × TRY_H → (obrázek, jeho čas ve filmu nebo None u úseku disku)."""
    t, b, left, rt = (int(x) for x in g["crop"])
    vf = ["trim=end_frame=1", "showinfo"] + (["hflip"] if g.get("hflip") else []) + {90: ["transpose=1"], 180: ["hflip", "vflip"], 270: ["transpose=2"]}.get(int(g.get("rot") or 0), []) \
        + [f"crop=iw-{left}-{rt}:ih-{t}-{b}:{left}:{t}", f"scale={TRY_W}:{TRY_H}:flags=area", "format=gray"]
    cmd = [ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "info", "-probesize", "1000000", "-analyzeduration", "0"]
    if inp.get("ss") is not None:
        cmd += ["-ss", f"{float(inp['ss']):.3f}", "-noaccurate_seek", "-copyts"]
    else:
        cmd += ["-skip_frame", "default" if interlaced else "nointra"]
    cmd += (["-f", inp["fmt"]] if inp.get("fmt") else []) + ["-i", inp["path"], "-an", "-sn", "-dn", "-vf", ",".join(vf), "-frames:v", "1", "-f", "rawvideo", "-y", out]
    r = run_tool(cmd, stdin=subprocess.DEVNULL, capture_output=True, timeout=FRAMES_TIMEOUT_S, creationflags=SubprocFlags())
    err = (r.stderr or b"").decode("utf-8", "replace")
    try:
        with open(out, "rb") as f:
            img = f.read()
    except OSError:
        img = b""
    at, first = re.search(r"pts_time:\s*(-?[0-9.]+)", err), re.search(r"Duration:[^\n]*?start:\s*(-?[0-9.]+)", err)
    sec = max(0.0, float(at.group(1)) - (float(first.group(1)) if first else 0.0)) if at and inp.get("ss") is not None else None
    return img if len(img) == TRY_W * TRY_H else b"", sec


def _try_encode(cmd: list, should_stop, on_frac, cpus, popen_kw) -> tuple:
    """HandBrakeCLI s průběhem → (kód, chybový řádek, rychlost ve snímcích za sekundu)."""
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, **{"env": hb_subprocess_env(), **(popen_kw if popen_kw is not None else svc_popen_kwargs())})
    tail, fps, t0, last_aff = [b""], [0.0], time.monotonic(), 0.0

    def _out():
        buf = b""
        for d in iter(lambda: os.read(p.stdout.fileno(), 4096), b""):
            buf = (buf + d)[-400:]
            m = list(_HB_PROGRESS_RE.finditer(buf.decode("latin-1")))
            if m:
                on_frac(float(m[-1].group(1)) / 100.0)

    def _err():
        for d in iter(lambda: p.stderr.read(4096), b""):
            tail[0] = (tail[0] + d)[-6000:]
    ths = [threading.Thread(target=f, name="try-read", daemon=True) for f in (_out, _err)]
    for t in ths:
        t.start()
    err = ""
    try:
        while p.poll() is None:
            time.sleep(0.1)
            now = time.monotonic()
            if now - last_aff > 1.5:                               # potomek spouštěče staticx vzniká až po startu
                last_aff = now
                svc_apply_affinity(p.pid, cpus)
            if should_stop is not None and should_stop():
                err = "cancelled"
                break
            if now - t0 > TRY_TIMEOUT_S:
                err = "timeout"
                break
    finally:
        kill_process_tree(p, wait_s=3.0)
        for t in ths:
            t.join(2.0)
        for f in (p.stdout, p.stderr):
            try:
                f.close()
            except Exception:
                pass
    txt = tail[0].decode("utf-8", "replace")
    m = re.search(r"average encoding speed for job is ([0-9.]+) fps", txt)
    if m:
        fps[0] = float(m.group(1))
    return (-9 if err else p.returncode), err or _svc_error_line(txt), fps[0]


# ------------------------------------------------------------------------------ věrnost ukázky (2.20.0-dev.22)
# Kolik toho ze zdroje v převodu zůstalo. Tytéž snímky zdroje a ukázky porovná FFmpeg: XPSNR (odchylka vážená tím, jak moc ji oko v tom místě
# vidí) a malé mapy bloků 16 × 16 jako u měření zrna. V bloku se bere rozdíl bodů proti okolí – zrno do 2 bodů, kresba 2 až 6 bodů – a podíl,
# který je v převodu na stejném místě (1 = všechno, 0 = vyhlazené nebo nahrazené něčím jiným). Počítá se jen slabá kresba: výraznou převod
# zachová vždycky. Čísla ze čtyř set ukázek souhlasí s výpočtem v plné přesnosti.
QUAL_BLOCK, QUAL_K, QUAL_U = 16, 512.0, 257.0                      # viz GRAIN_*
QUAL_EVERY, QUAL_N, QUAL_MIN = 11, 8, 12                           # mapy z každého 11. snímku, nejvýš z osmi; kratší společný úsek se neporovnává
QUAL_SLACK, QUAL_SAD = 6, 3.0                                      # o kolik snímků může ukázka začínat jinde, než říká čas; nejvyšší rozdíl malých obrázků
QUAL_GRAIN, QUAL_TEX, QUAL_DARK = (0.35, 3.0), (0.35, 1.4), 50.0   # jak výrazné zrno a kresba se počítají (stupně jasu), co je tmavé místo
QUAL_FLAT = (0.1, 1.0, 0.25)           # vyhlazené místo: jemný šum aspoň takový, kresba se šumem nejvýš taková a v převodu z něj zbyla méně než čtvrtina


def _qual_small(ffmpeg: str, inp: list, vf: list, name: str, work_dir: str, should_stop, cpus, popen_kw) -> tuple:
    """Malé obrázky všech snímků, jejich časy a rozměr obrazu → ([bajty, …], [s, …], (šířka, výška), začátek časů v souboru)."""
    raw, crc = os.path.join(work_dir, name + ".raw"), os.path.join(work_dir, name + ".crc")
    rc, e = frames_run([ffmpeg, "-nostdin", "-hide_banner", "-nostats", "-loglevel", "info", *inp, "-filter_complex",
                        "[0:v:0]" + ",".join([*vf, f"scale={TRY_W}:{TRY_H}:flags=area", "format=gray", "split"]) + "[a][b]", "-map", "[a]", "-fps_mode", "passthrough", "-f", "rawvideo", "-y", raw,
                        "-map", "[b]", "-fps_mode", "passthrough", "-f", "framecrc", "-y", crc], should_stop, cpus=cpus, popen_kw=popen_kw, tail=12000)
    if rc != 0:
        return [], [], (0, 0), 0.0
    with open(raw, "rb") as f:
        b = f.read()
    with open(crc, "r", encoding="ascii", errors="replace") as f:
        txt = f.read()
    n, tb = TRY_W * TRY_H, re.search(r"^#tb 0: (\d+)/(\d+)", txt, re.M)
    k = int(tb.group(1)) / max(1, int(tb.group(2))) if tb else 0.0
    ts = [int(x.group(1)) * k for x in re.finditer(r"^0,\s*-?\d+,\s*(-?\d+),", txt, re.M)]
    size, first = re.search(r"Stream #0:\d+.*?: Video: .*?, (\d{2,5})x(\d{2,5})", e), re.search(r"Duration:[^\n]*?start:\s*(-?[0-9.]+)", e)
    return [b[i * n:(i + 1) * n] for i in range(len(b) // n)], ts, (int(size.group(1)), int(size.group(2))) if size else (0, 0), float(first.group(1)) if first else 0.0


def _qual_offset(src: list, out: list, guess):
    """Kterým snímkem zdroje ukázka začíná (guess = podle času, None = hledat všude) → (pořadí, rozdíl obrázků); None = nesedí, třeba jiný počet
    snímků za sekundu. Kde se obraz nehýbe, rozhoduje čas. Rozdíl se poměřuje s tím, jak je obraz sám členitý: u nevýrazné scény je malý i proti
    úplně jiné."""
    sad = lambda a, b: sum(map(abs, map(operator.sub, a, b))) / len(a)  # noqa: E731
    own = lambda a: sad(a, itertools.repeat(sum(a) // len(a)))  # noqa: E731

    def frames(j, lo, hi):
        ks = [i for i in range(lo, hi) if 0 <= i + j < len(src)]
        return ks[::max(1, len(ks) // 8)][:9]

    def score(j, lo, hi):
        ks = frames(j, lo, hi)
        return sum(sad(src[i + j], out[i]) for i in ks) / len(ks) if len(ks) >= 4 else 1e9

    def same(j, lo, hi):
        ks = frames(j, lo, hi)
        v_ = score(j, lo, hi)
        return v_ <= QUAL_SAD and v_ <= 0.6 * (sum(own(src[i + j]) for i in ks) / max(1, len(ks)) + 0.3)
    js = range(-len(out) + QUAL_MIN, len(src) - QUAL_MIN + 1) if guess is None else range(guess - QUAL_SLACK, guess + QUAL_SLACK + 1)
    v = {j: score(j, 0, len(out)) for j in js}
    if not v:
        return None
    best = min(v, key=lambda j: (v[j], abs(j - (guess or 0))))
    if guess is not None and v.get(guess, 1e9) <= v[best] * 1.03 + 0.02:
        best = guess
    if not same(best, 0, len(out)):
        return None
    # stejný posun musí platit na začátku i na konci společného úseku
    lo, hi = max(0, -best), min(len(out), len(src) - best)
    mid = (lo + hi) // 2
    for a, b in ((lo, mid), (mid, hi)):
        w = {j: score(j, a, b) for j in range(best - 2, best + 3)}
        if w[best] > min(w.values()) * 1.25 + 0.05 or not same(best, a, b):
            return None
    return best, round(v[best], 2)


def _qual_graph(w: int, h: int, va: str, vb: str) -> tuple:
    """Filtry pro dva vstupy (zdroj, ukázka) → výstup [x] s XPSNR a [m] se sedmi mapami bloků pod sebou: jas zdroje a pro zrno i kresbu její síla ve
    zdroji, v převodu a v jejich rozdílu. → (filtry, sloupce, řádky)"""
    bw, bh = w // QUAL_BLOCK, h // QUAL_BLOCK
    W, H, k = bw * QUAL_BLOCK, bh * QUAL_BLOCK, f"{QUAL_K:g}"
    # XPSNR ve FFmpeg 9.1 u desetibitového obrazu předpokládá, že řádky v paměti jdou hned za sebou: šířka proto musí být násobek 64 a snímek čerstvě
    # zkopírovaný, jinak vychází nesmysl (kolem 10 dB)
    even = "crop=trunc(iw/64)*64:ih,copy"
    sq = lambda i, o: f"[{i}]lut=y='min(65535,(val-32768)*(val-32768)/{k}+0.5)',scale={bw}:{bh}:flags=area[{o}]"  # noqa: E731
    dq = lambda i, j, o: f"[{i}][{j}]blend=all_mode=difference,lut=y='min(65535,val*val/{k}+0.5)',scale={bw}:{bh}:flags=area[{o}]"  # noqa: E731
    f = [f"[0:v:0]{va},setparams=range=tv,format=yuv420p10le,split[sx][s0]", f"[1:v:0]{vb},setparams=range=tv,format=yuv420p10le,split[ox][o0]", f"[sx]{even}[sy];[ox]{even}[oy];[sy][oy]xpsnr[x]"]
    for t in "so":
        f += [f"[{t}0]select='not(mod(n,{QUAL_EVERY}))*lt(n,{QUAL_EVERY * QUAL_N})',extractplanes=y,format=gray16le,crop={W}:{H}:{(w - W) // 4 * 2}:{(h - H) // 4 * 2},"
              + ("split=3[s1][s2][sm]" if t == "s" else "split[o1][o2]"),
              f"[{t}2]avgblur=sizeX=2:sizeY=2,split=3[{t}a][{t}b][{t}c]", f"[{t}1][{t}a]blend=all_mode=grainextract,split[{t}g][{t}h]",
              f"[{t}b]avgblur=sizeX=6:sizeY=6[{t}d]", f"[{t}c][{t}d]blend=all_mode=grainextract,split[{t}k][{t}l]"]
    f += [f"[sm]scale={bw}:{bh}:flags=area[m0]", sq("sg", "m1"), sq("og", "m2"), dq("sh", "oh", "m3"), sq("sk", "m4"), sq("ok", "m5"), dq("sl", "ol", "m6"),
          "[m0][m1][m2][m3][m4][m5][m6]vstack=inputs=7[m]"]
    return ";".join(f), bw, bh


def _qual_maps(raw: bytes, n: int) -> dict:
    """Mapy bloků → {"g" zrno, "k" slabá kresba, "d" slabá kresba v tmavých místech: [podíl, který v převodu zůstal, bloků], "f" vyhlazená místa:
    [podíl obrazu, bloků]}. Vyhlazené místo přišlo i o jemný šum, který drží pohromadě plynulé přechody: na ukázkách z HDR filmů ukazuje, jak moc
    hrozí pruhování (index CAMBI se zhorší asi o osminásobek podílu, korelace 0,96), u filmů bez HDR spolu nesouvisí."""
    a = array.array("H")
    a.frombytes(raw[:len(raw) // (14 * n) * 14 * n])
    if sys.byteorder == "big":
        a.byteswap()
    sums = {"g": [0.0, 0], "k": [0.0, 0], "d": [0.0, 0], "f": [0.0, 0]}
    flo, fhi, keep = (QUAL_FLAT[0] * QUAL_U) ** 2 / QUAL_K, (QUAL_FLAT[1] * QUAL_U) ** 2 / QUAL_K, QUAL_FLAT[2] ** 2
    for f in range(0, len(a), 7 * n):
        m = a[f:f + n]
        pic = [b for b, v in enumerate(m) if 17 * QUAL_U <= v < 236 * QUAL_U]
        gs, go, ks = a[f + n:f + 2 * n], a[f + 2 * n:f + 3 * n], a[f + 4 * n:f + 5 * n]
        sums["f"][0] += sum(1 for b in pic if gs[b] >= flo and gs[b] + ks[b] < fhi and go[b] < keep * gs[b])
        sums["f"][1] += len(pic)
        for key, i, (lo, hi) in (("g", 1, QUAL_GRAIN), ("k", 4, QUAL_TEX)):
            x, y, d = (a[f + (i + j) * n:f + (i + j + 1) * n] for j in range(3))
            lo, hi, t, u = (lo * QUAL_U) ** 2 / QUAL_K, (hi * QUAL_U) ** 2 / QUAL_K, 0.0, 0
            for b, v in enumerate(x):
                if lo <= v < hi and 16 * QUAL_U <= m[b] < 236 * QUAL_U:
                    r = (v + y[b] - d[b]) / (2.0 * v)
                    r = 0.0 if r < 0.0 else 1.0 if r > 1.0 else r
                    t += r
                    u += 1
                    if i == 4 and m[b] < QUAL_DARK * QUAL_U:
                        sums["d"][0] += r
                        sums["d"][1] += 1
            sums[key][0] += t
            sums[key][1] += u
    return {k: [round(t / u, 4) if u else 0.0, u] for k, (t, u) in sums.items()}


def _try_quality(ffmpeg: str, inp: dict, g: dict, start: float, out: str, work_dir: str, should_stop=None, cpus=None, popen_kw=None) -> dict:
    """Porovná ukázku se zdrojem: {"x": XPSNR v dB (jas šestkrát víc než barvy), "g", "k", "d" viz _qual_maps, "n": snímků}. {} = porovnat nejde (snímky
    k sobě nesedí, úsek disku je krátký)."""
    t, b, left, r = (int(x) for x in g["crop"])
    pt, pb, pl, pr = (int(x) for x in g["pad"])
    vs = (["hflip"] if g.get("hflip") else []) + {90: ["transpose=1"], 180: ["hflip", "vflip"], 270: ["transpose=2"]}.get(int(g.get("rot") or 0), []) + [f"crop=iw-{left}-{r}:ih-{t}-{b}:{left}:{t}"]
    vo, is_file = [f"crop=iw-{pl}-{pr}:ih-{pt}-{pb}:{pl}:{pt}"], inp.get("ss") is not None
    src_in = (["-ss", f"{start:.3f}", "-noaccurate_seek", "-copyts", "-t", f"{TRY_SECS + 0.3:g}"] if is_file else []) + (["-f", inp["fmt"]] if inp.get("fmt") else []) + ["-i", inp["path"]]
    a, ta, _sz, t0 = _qual_small(ffmpeg, src_in, vs, "qs", work_dir, should_stop, cpus, popen_kw)
    o, _to, size, _t = _qual_small(ffmpeg, ["-i", out], vo, "qo", work_dir, should_stop, cpus, popen_kw)
    if len(a) < QUAL_MIN or len(o) < QUAL_MIN or not size[0]:
        return {}
    guess = next((i for i, x in enumerate(ta) if x - t0 >= start - 0.002), None) if is_file and len(ta) == len(a) else None
    if is_file and guess is None:
        return {}
    at = _qual_offset(a, o, guess)
    if at is None:
        return {}
    j = at[0]
    n = min(len(a) - max(0, j), len(o) - max(0, -j))
    w, h = size[0] - pl - pr, size[1] - pt - pb
    if n < QUAL_MIN or w < 64 or h < 64:
        return {}
    cut = lambda k: f"select='between(n,{k},{k + n - 1})',setpts=N/(25*TB)"  # noqa: E731
    fc, bw, bh = _qual_graph(w, h, ",".join([cut(max(0, j)), *vs, f"scale={w}:{h}:flags=lanczos"]), ",".join([cut(max(0, -j)), *vo]))
    raw = os.path.join(work_dir, "q.raw")
    rc, e = frames_run([ffmpeg, "-nostdin", "-hide_banner", "-nostats", "-loglevel", "info", *src_in, "-i", out, "-filter_complex", fc, "-map", "[x]", "-f", "null", "-",
                        "-map", "[m]", "-fps_mode", "passthrough", "-pix_fmt", "gray16le", "-f", "rawvideo", "-y", raw], should_stop, cpus=cpus, popen_kw=popen_kw, tail=12000)
    m = re.search(r"XPSNR[^\n]*?y:\s*(\d[\d.]*|inf)\s+u:\s*(\d[\d.]*|inf)\s+v:\s*(\d[\d.]*|inf)", e)
    if rc != 0 or not m:
        return {}
    y, u, v = (min(99.0, float(x)) for x in m.groups())
    with open(raw, "rb") as f:
        q = _qual_maps(f.read(), bw * bh)
    return {"x": round((6 * y + u + v) / 8, 3), "n": n, **q}


def svc_try(a: dict, tools: dict, src: str, work_dir: str, should_stop=None, on_frac=None, cpus=None, popen_kw=None, hb_src: str = "") -> dict:
    """Skutečný převod kolem jednoho místa: a = {"v", "src_kind", "pos", "item" (úloha), "geo" {"crop", "pad", "rot", "hflip"}, "par" [x, y], "hdr",
    "interlaced", "title", "playlist", "pic" 0 = bez obrázku, "q" 1 = porovnat ukázku se zdrojem (2.20.0-dev.22), "au" [zvukové stopy zdroje, u kterých se
    má zjistit datový tok, u souboru i velikost titulků; chybí = nezjišťovat]} → {"ok", "jpg" (base64), "q" viz _try_quality,
    "w", "h", "kbps" datový tok obrazu, "fps" rychlost převodu, "diff" jak moc se nalezený snímek liší od zdroje (stupně jasu), "au" viz _try_audio,
    "err", "detail", "ms"}."""
    t0 = time.monotonic()
    res = {"ok": False, "v": TRY_VER, "jpg": "", "w": 0, "h": 0, "kbps": 0, "fps": 0.0, "diff": 0.0, "err": "", "detail": "", "ms": 0}

    def _end(err="", detail=""):
        res.update(err=err, detail=str(detail)[-300:], ms=int((time.monotonic() - t0) * 1000))
        return res
    ffmpeg, hb = str((tools or {}).get("ffmpeg") or ""), str((tools or {}).get("hbcli") or "")
    if not (ffmpeg and os.path.isfile(ffmpeg)):
        return _end("ffmpeg_missing")
    if not (hb and os.path.isfile(hb)):
        return _end("try_failed", "HandBrakeCLI")
    os.makedirs(work_dir, exist_ok=True)
    g, kind, pos, pic = a.get("geo") or {}, str(a.get("src_kind") or "file"), float(a["pos"]), bool(a.get("pic", 1))
    frac = on_frac or (lambda x: None)
    want, at, au, qual = b"", None, None if a.get("au") is None else [int(x) for x in a["au"]], bool(a.get("q")) and not pic and not a.get("interlaced")
    if pic or au is not None or qual:
        inp, _read, err, detail = frames_inputs(kind, src, a, [pos], work_dir)
        if not inp[0] and pic:
            return _end(err or "no_frames", detail)
        if inp[0] and au is not None:
            res["au"] = _try_audio(ffmpeg, inp[0], kind, au, TRY_SECS, work_dir, should_stop, cpus, popen_kw)
    if pic:
        want, at = _try_source(ffmpeg, inp[0], g, bool(a.get("interlaced")), os.path.join(work_dir, "src.raw"), cpus)
        if not want:
            return _end("no_frames")
    frac(0.05)
    start = max(0, int(at if at is not None else pos) - TRY_LEAD)
    item = copy.deepcopy(a["item"])
    task = item["Task"]
    task.update(PointToPointMode=1, StartPoint=start, EndPoint=start + TRY_SECS, AudioTracks=[], SubtitleTracks=[], OutputFormat=2)
    for k in ("Range", "Destination"):                            # fronta v jiném zápisu: platí jen úsek výš
        if isinstance(task.get(k), dict):
            task[k] = {}
    out = os.path.join(work_dir, "try.mkv")
    try:
        cmd = build_hb_cmd_from_windows_json(hb, task, hb_src or src, out, False, set(), root_item=item, marker_dir="")
    except HbTooOld as e:
        return _end("try_old", e)
    rc, err, res["fps"] = _try_encode([*[str(x) for x in cmd], "--previews", "2:0"], should_stop, lambda x: frac(0.05 + 0.8 * x), cpus, popen_kw)
    if err in ("cancelled", "timeout"):
        return _end(err)
    if rc != 0 or not os.path.isfile(out) or os.path.getsize(out) < 200:
        return _end("try_failed", err or f"rc {rc}")
    # velikosti snímků → datový tok (první klíčový snímek se počítá napůl: ve filmu připadá jeden asi na 10 s, v ukázce na 5 s)
    r = run_tool([ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-i", out, "-map", "0:v:0", "-c", "copy", "-f", "framecrc", "-"],
                 stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=FRAMES_TIMEOUT_S, creationflags=SubprocFlags())
    tb = re.search(r"^#tb 0: (\d+)/(\d+)", r.stdout, re.M)
    pk = [[int(y) for y in x.split(",")[1:5]] for x in r.stdout.splitlines() if re.match(r"^0,\s*-?\d+,\s*-?\d+,\s*\d+,\s*\d+,", x)]
    if len(pk) > 2 and tb:
        span = (max(x[1] for x in pk) - min(x[1] for x in pk)) * int(tb.group(1)) / max(1, int(tb.group(2))) * len(pk) / (len(pk) - 1)
        res["kbps"] = int(round((sum(x[3] for x in pk) - pk[0][3] / 2) * 8 / 1000 / max(0.1, span)))
    if not pic:
        if not res["kbps"]:
            return _end("try_failed")
        if qual and inp[0]:
            try:
                res["q"] = _try_quality(ffmpeg, inp[0], g, float(start), out, work_dir, should_stop, cpus, popen_kw)
            except Exception as e:                                 # velikost platí i bez něj
                res["detail"] = f"quality: {e}"[:300]
        res["ok"] = True
        frac(1.0)
        return _end()
    # tentýž snímek ve výsledku: nejmenší rozdíl malých obrázků
    pt, pb, pl, pr = (int(x) for x in g["pad"])
    raw = os.path.join(work_dir, "out.raw")
    rc, e = frames_run([ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-i", out, "-vf", f"crop=iw-{pl}-{pr}:ih-{pt}-{pb}:{pl}:{pt},scale={TRY_W}:{TRY_H}:flags=area,format=gray",
                        "-fps_mode", "passthrough", "-f", "rawvideo", "-y", raw], should_stop, cpus=cpus, popen_kw=popen_kw)
    try:
        with open(raw, "rb") as f:
            small = f.read()
    except OSError:
        small = b""
    n = TRY_W * TRY_H
    if rc != 0 or len(small) < n:
        return _end("cancelled" if e == "cancelled" else "try_failed", e)
    diffs = [sum(map(abs, map(operator.sub, small[i * n:i * n + n], want))) for i in range(len(small) // n)]
    k = diffs.index(min(diffs))
    res["diff"] = round(diffs[k] / n, 1)
    px, py = (max(1, int(x)) for x in (a.get("par") or (1, 1)))
    vf = f"select=eq(n\\,{k})," + (f"scale=w='trunc(iw*{px}/{py}/2)*2':h=ih:flags=lanczos,setsar=1," if px != py else "") + frames_vf("full", 0, bool(a.get("hdr")))
    frames_run([ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-i", out, "-vf", vf, "-frames:v", "1", "-q:v", "2", "-y", os.path.join(work_dir, "e_01.jpg")],
               should_stop, cpus=cpus, popen_kw=popen_kw)
    jpg = _frames_collect(work_dir, "e_", 1)[0]
    if not jpg:
        return _end("try_failed")
    res["w"], res["h"] = _frames_jpeg_size(jpg)
    res.update(ok=True, jpg=base64.b64encode(jpg).decode("ascii"))
    frac(1.0)
    return _end()


# ==============================================================================
# UKÁZKA SE ZVUKEM (2.20.0-dev.12) – servisní úloha „clip“
# ==============================================================================
# Krátký kousek filmu pro prohlížeč: MP4 s H.264 a AAC, který přehraje každý, s vybranou zvukovou stopou a s titulky přímo v obraze. Je z ní
# poznat bonus, jazyk, komentář, vynucené titulky i ořez. HandBrakeCLI ji převede rychlou předvolbou, nejvýš 1280 × 720 bodů, HDR v běžných
# barvách. Do výsledného filmu nepatří – jak bude vypadat ten, ukazuje skutečný převod výš.
CLIP_VER = 1
CLIP_MAX_S = 60
CLIP_MAX = 20 << 20


def clip_args_ok(a: dict) -> bool:
    """Kontrola úlohy od Manageru: druh zdroje, místo a délka, číslo stopy a titulků (0 = bez), ořez a otočení."""
    try:
        return int(a.get("v") or 0) == CLIP_VER and a.get("src_kind") in ("file", "bd", "dvd", "iso", "iso_bd", "iso_dvd") and 0 <= float(a.get("pos", -1)) < 360000 \
            and 1 <= int(a.get("secs", 0)) <= CLIP_MAX_S and all(0 <= int(a.get(k, 0)) <= 999 for k in ("audio", "sub")) and len(a.get("crop") or ()) == 4 \
            and all(0 <= int(x) <= 8192 for x in a["crop"]) and int(a.get("rot") or 0) in (0, 90, 180, 270) and 1 <= int(a.get("title", 0)) <= 100000
    except (TypeError, ValueError, AttributeError):
        return False


def clip_cmd(hb: str, src: str, a: dict, out: str) -> list:
    t, b, left, r = (int(x) for x in a["crop"])
    rot = [x for x in (f"angle={int(a.get('rot') or 0)}" if a.get("rot") else "", "hflip=1" if a.get("hflip") else "") if x]
    return [hb, "-i", src, "-t", str(int(a["title"])), "--start-at", f"seconds:{int(float(a['pos']))}", "--stop-at", f"seconds:{int(a['secs'])}", "--previews", "2:0",
            "-f", "av_mp4", "-O", "--no-markers", "-e", "x264", "--encoder-preset", "veryfast", "-q", "22", "-x", "vbv-maxrate=3000:vbv-bufsize=6000",
            "--crop", f"{t}:{b}:{left}:{r}", "--non-anamorphic", "--keep-display-aspect", "-X", "1280", "-Y", "720", *(["--rotate=" + ":".join(rot)] if rot else []),
            *(["--comb-detect", "--decomb"] if a.get("interlaced") else []), *(["--colorspace", "bt709"] if a.get("hdr") else []),
            *(["-a", str(int(a["audio"])), "-E", "av_aac", "-B", "160", "-6", "stereo"] if a.get("audio") else ["-a", "none"]),
            *(["-s", str(int(a["sub"])), "--subtitle-burned=1"] + (["--subtitle-forced=1"] if a.get("forced") else []) if a.get("sub") else ["-s", "none"]), "-o", out]


def svc_clip(a: dict, tools: dict, src: str, work_dir: str, should_stop=None, on_frac=None, cpus=None, popen_kw=None) -> dict:
    """Ukázka se zvukem: a = {"v", "src_kind", "title", "pos" [s], "secs", "audio" (číslo stopy HandBrake, 0 = bez zvuku), "sub" (titulky do obrazu),
    "forced", "crop" [nahoře, dole, vlevo, vpravo], "rot", "hflip", "hdr", "interlaced"} → {"ok", "mp4" (base64), "err", "detail", "ms"}."""
    t0 = time.monotonic()
    res = {"ok": False, "v": CLIP_VER, "mp4": "", "err": "", "detail": "", "ms": 0}
    hb = str((tools or {}).get("hbcli") or "")
    out = os.path.join(work_dir, "clip.mp4")
    if hb and os.path.isfile(hb):
        os.makedirs(work_dir, exist_ok=True)
        rc, err, _fps = _try_encode(clip_cmd(hb, src, a, out), should_stop, on_frac or (lambda x: None), cpus, popen_kw)
        if err not in ("cancelled", "timeout") and rc == 0 and os.path.isfile(out) and 1000 < os.path.getsize(out) <= CLIP_MAX:
            with open(out, "rb") as f:
                res.update(ok=True, mp4=base64.b64encode(f.read()).decode("ascii"))
        else:
            res.update(err=err if err in ("cancelled", "timeout") else "clip_failed", detail=(err or f"rc {rc}")[-300:])
    else:
        res.update(err="clip_failed", detail="HandBrakeCLI")
    res["ms"] = int((time.monotonic() - t0) * 1000)
    return res


# ==============================================================================
# MĚŘENÍ ZRNA (2.20.0-dev.1, bod 8.68) – servisní úloha „grain“
# ==============================================================================
# Kolik zrna (šumu) má obraz filmu: na několika místech se přečte pět snímků po sobě a v blocích 16 × 16 bodů se porovná, o kolik se
# body liší od svého okolí (jemné detaily i zrno) a o kolik se ten rozdíl změní do dalšího snímku (zrno je v každém jiné, detail zůstává).
# Zrno je to menší z obojího; za film platí pětina nejklidnějších bloků, aby výsledek nezvedal pohyb a ostrý detail. Jednotka = stupně
# osmibitového jasu (směrodatná odchylka zrna). Počítají filtry FFmpeg, Python dostane jen malé mapy bloků. Zdroj se jen čte.
GRAIN_VER = 1                          # zvýšit, když se změní výpočet – výsledky různých verzí se neporovnávají
GRAIN_BLOCK, GRAIN_FRAMES = 16, 5
GRAIN_K, GRAIN_U = 512.0, 257.0        # druhá mocnina rozdílu / K se vejde do 16 bitů; jeden stupeň osmibitového jasu v 16 bitech
GRAIN_LO, GRAIN_HI = 24.0, 220.0       # bloky mimo tenhle jas (černé pruhy, přepaly) se nepočítají
GRAIN_FLAT = 0.0008                    # úplně hladký blok (titulky, umělé pozadí) o zrnu nic neříká
GRAIN_Q = 0.20
GRAIN_DARK = 50.0                      # blok tmavší než tohle je tmavý
GRAIN_MAX_N = 24
GRAIN_PLACE_S = 90


def grain_args_ok(a: dict) -> bool:
    """Kontrola úlohy od Manageru: verze výpočtu, druh zdroje, rozměry, polohy."""
    try:
        pos = a.get("positions")
        if int(a.get("v") or 0) != GRAIN_VER or a.get("src_kind") not in ("file", "bd", "dvd", "iso", "iso_bd", "iso_dvd"):
            return False
        if not isinstance(pos, list) or not 1 <= len(pos) <= GRAIN_MAX_N or any(not (0 <= float(x) < 360000) for x in pos):
            return False
        return 64 <= int(a.get("w") or 0) <= 8192 and 64 <= int(a.get("h") or 0) <= 8192 and \
            0 <= int(a.get("title", 0)) <= 100000 and -1 <= int(a.get("playlist", -1)) <= 99999
    except (TypeError, ValueError, AttributeError):
        return False


def _grain_maps(w: int, h: int, tag: str) -> tuple:
    """Filtry za převodem na jas → tři mapy bloků pod sebou (jas, rozdíl proti okolí, jeho změna do dalšího snímku), sloupce, řádky."""
    bw, bh = w // GRAIN_BLOCK, h // GRAIN_BLOCK
    W, H, k = bw * GRAIN_BLOCK, bh * GRAIN_BLOCK, f"{GRAIN_K:g}"
    return (f"crop={W}:{H}:{(w - W) // 4 * 2}:{(h - H) // 4 * 2},split=3[{tag}a][{tag}b][{tag}c];"
            f"[{tag}b]avgblur=sizeX=2:sizeY=2[{tag}l];[{tag}a][{tag}l]blend=all_mode=grainextract,split[{tag}h][{tag}i];"
            f"[{tag}h]lut=y='min(65535,(val-32768)*(val-32768)/{k})',scale={bw}:{bh}:flags=area[{tag}v];"
            f"[{tag}i]tblend=all_mode=difference,lut=y='min(65535,val*val/{k})',scale={bw}:{bh}:flags=area[{tag}t];"
            f"[{tag}c]scale={bw}:{bh}:flags=area[{tag}m];[{tag}m][{tag}v][{tag}t]vstack=inputs=3"), bw, bh


def grain_ffmpeg_cmd(ffmpeg: str, inp: dict, w: int, h: int, interlaced: bool, outs: list) -> tuple:
    """Jedno místo → mapy bloků do souborů outs[0] (rozlišení zdroje) a u 4K i outs[1] (zmenšeno na 1080p). → (příkaz, [(sloupce, řádky)])"""
    cmd = [ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-filter_threads", "2", "-y"]
    if inp.get("ss") is not None:                                 # soubor: od klíčového snímku před polohou
        cmd += ["-ss", f"{float(inp['ss']):.3f}", "-noaccurate_seek"]
    if inp.get("fmt"):
        cmd += ["-f", inp["fmt"]]
    h1 = h // 2 if interlaced else h                              # prokládaný obraz: jen liché řádky (jedno pole) – nic se nedopočítává
    pre = f"[0:v:0]trim=end_frame={GRAIN_FRAMES},setpts=N/(25*TB)," + ("field=type=top," if interlaced else "") + "format=gray16le"
    a, bw, bh = _grain_maps(w, h1, "n")
    if w > 1920 and len(outs) > 1:
        h2 = int(round(h1 * 1920.0 / w / 2)) * 2
        b, bw2, bh2 = _grain_maps(1920, h2, "d")
        g = f"{pre},split[n0][d0];[n0]{a}[n];[d0]scale=1920:{h2}:flags=bicubic,{b}[d]"
        dims, maps = [(bw, bh), (bw2, bh2)], ["[n]", "[d]"]
    else:
        g, dims, maps = f"{pre},{a}[n]", [(bw, bh)], ["[n]"]
    cmd += ["-noautorotate", "-i", inp["path"], "-an", "-sn", "-dn", "-filter_complex", g]      # video z telefonu: rozměry jsou před otočením
    for m, o in zip(maps, outs):
        cmd += ["-map", m, "-fps_mode", "passthrough", "-pix_fmt", "gray16le", "-f", "rawvideo", o]
    return cmd, dims


def grain_from_maps(data: bytes, bw: int, bh: int) -> dict:
    """Mapy bloků jednoho místa → {"s": síla zrna (chybí, když nejde určit), "y": střední jas, "k": podíl tmavých bloků}; {} = žádný obraz."""
    n, vals, light = bw * bh, [], None
    if n <= 0:
        return {}
    a = array.array("H")
    a.frombytes(data[:len(data) // (6 * n) * (6 * n)])            # tři mapy po dvou bajtech
    if sys.byteorder != "little":
        a.byteswap()
    lo, hi, flat = GRAIN_LO * GRAIN_U, GRAIN_HI * GRAIN_U, GRAIN_FLAT * GRAIN_U * GRAIN_U / GRAIN_K
    for f in range(len(a) // (3 * n)):
        o = f * 3 * n
        m, v, t = a[o:o + n], a[o + n:o + 2 * n], a[o + 2 * n:o + 3 * n]
        if light is None:
            vis = [x / GRAIN_U for x in m if x > 20 * GRAIN_U]     # bez černých pruhů
            light = {"y": round(sum(vis) / len(vis), 1), "k": round(sum(1 for x in vis if x < GRAIN_DARK) / len(vis), 2)} if vis else {"y": 0.0, "k": 1.0}
        ok = [i for i in range(n) if lo < m[i] < hi and v[i] > flat]
        if len(ok) < max(60, n // 50):
            continue
        half = len(ok) // 2
        if sorted(t[i] for i in ok)[half] < 0.03 * sorted(v[i] for i in ok)[half]:      # stejný snímek dvakrát (animace) o zrnu nic neříká
            continue
        s = sorted(min(v[i], t[i] / 2.0) for i in ok)
        vals.append(math.sqrt(s[int(GRAIN_Q * len(s))] * GRAIN_K) / GRAIN_U)
    if light is None:
        return {}
    return dict(light, s=round(statistics.median(vals), 3)) if vals else light


def svc_grain(a: dict, tools: dict, src: str, work_dir: str, should_stop=None, on_frac=None, cpus=None, popen_kw=None) -> dict:
    """Měření zrna: a = {"v", "src_kind", "positions" [s], "w", "h", "interlaced", "title", "playlist"}. → {"ok", "v", "p": [{"t": poloha, "s": síla
    v rozlišení zdroje, "d": u 4K síla po zmenšení na 1080p, "y": jas, "k": podíl tmavých bloků}], "err", "detail", "ms", "read"}"""
    t0 = time.monotonic()
    res = {"ok": False, "v": GRAIN_VER, "p": [], "err": "", "detail": "", "ms": 0, "read": 0}
    ffmpeg = str((tools or {}).get("ffmpeg") or "")
    if not ffmpeg or not os.path.isfile(ffmpeg):
        res["err"] = "ffmpeg_missing"
        return res
    os.makedirs(work_dir, exist_ok=True)
    pos, w, h = [float(x) for x in a["positions"]][:GRAIN_MAX_N], int(a["w"]), int(a["h"])
    kind, last, bad = str(a.get("src_kind") or "file"), "", 0
    outs = [os.path.join(work_dir, "g_n.raw")] + ([os.path.join(work_dir, "g_d.raw")] if w > 1920 else [])
    for i, p in enumerate(pos):                                    # po jednom místě: v dočasné složce je vždycky nejvýš jeden úsek disku
        if should_stop is not None and should_stop():
            res["err"] = "cancelled"
            break
        inp, read, err, detail = frames_inputs(kind, src, a, [p], work_dir)
        res["read"] += read
        if inp[0] is None:
            bad, last = bad + 1, detail or err
            res["err"] = res["err"] or err
            if bad >= 3 and not res["p"]:                          # zdroj se nedá číst – další místa nezkoušet
                break
            continue
        for o in outs:
            if os.path.exists(o):
                os.remove(o)
        cmd, dims = grain_ffmpeg_cmd(ffmpeg, inp[0], w, h, bool(a.get("interlaced")), outs)
        rc, e = frames_run(cmd, should_stop, timeout=GRAIN_PLACE_S, cpus=cpus, popen_kw=popen_kw)
        if e == "cancelled":
            res["err"] = "cancelled"
            break
        got = []
        for o, (bw, bh) in zip(outs, dims):
            try:
                with open(o, "rb") as f:
                    got.append(grain_from_maps(f.read(), bw, bh))
            except OSError:
                got.append({})
        if got and got[0]:
            r = dict(got[0], t=round(p, 1))
            if len(got) > 1 and got[1].get("s") is not None:
                r["d"] = got[1]["s"]
            res["p"].append(r)
        else:
            bad, last = bad + 1, e[-300:] or f"rc {rc}"
        if inp[0].get("fmt"):
            try:
                os.remove(inp[0]["path"])
            except OSError:
                pass
        if on_frac:
            on_frac((i + 1) / len(pos))
    good = [x for x in res["p"] if x.get("s") is not None]
    if res["err"] != "cancelled":
        res["ok"] = bool(good)
        res["err"] = "" if good else (res["err"] or "no_picture")
        res["detail"] = "" if good else last
    res["ms"] = int((time.monotonic() - t0) * 1000)
    return res


# ==============================================================================
# KOMENTÁŘ A ZVUKOVÝ POPIS PODLE ZVUKU (2.20.0-dev.3, body 8.34 a 8.35) – servisní úloha „roles“
# ==============================================================================
# Stopy z Blu-ray nemají názvy, takže komentář režiséra ani popis pro nevidomé se podle popisku nepozná. Každá další stopa jazyka se proto
# porovná s hlavní stopou téhož jazyka: stejný mix v jiném formátu zní skoro stejně, zvukový popis je tentýž film s hlasem navíc v tichých
# místech, u komentáře je film ztlumený a mluví přes něj někdo jiný. Výpočet a hranice jsou z jádra TrackForge (roles.py, 0.35.0), jen bez
# knihovny numpy, kterou worker nemá; pásmo řeči vyřízne FFmpeg. Worker vrací čísla, rozhoduje Manager (prep_roles.py).
ROLES_VER = 2                                                     # 2 = stopy DVD v pořadí HandBrake (2.20.0-dev.16)
ROLES_STEP = 80                        # blok 10 ms při 8 kHz; porovnávají se úseky 100 ms = 10 bloků
ROLES_MAX_N, ROLES_MAX_T = 8, 16       # nejvýš míst a stop v jedné úloze
ROLES_LAG = 200                        # o kolik bloků (10 ms) může být stopa posunutá
ROLES_CHUNK_MAX = 900 << 20            # pojistka: nejdelší úsek disku
ROLES_DVD_BPS = 1_250_000              # datový tok DVD i s obrazem (nejvýš 10 Mb/s)
ROLES_PLACE_S = 240
# sloučení do mono a převzorkování jedním krokem a pro oba výstupy stejně (s desetinnými vzorky FFmpeg mísí stereo o 3 dB hlasitěji)
ROLES_FULL = "aformat=sample_fmts=s16:sample_rates=8000:channel_layouts=mono"
ROLES_BAND = ROLES_FULL + ",highpass=f=300:p=2,highpass=f=300:p=2,lowpass=f=3400:p=2"


def roles_args_ok(a: dict) -> bool:
    """Kontrola úlohy od Manageru: verze výpočtu, druh zdroje, polohy a skupiny stop [[hlavní, další…], …]."""
    try:
        pos, grp = a.get("positions"), a.get("groups")
        if int(a.get("v") or 0) != ROLES_VER or a.get("src_kind") not in ("file", "bd", "dvd", "iso", "iso_bd", "iso_dvd"):
            return False
        if not isinstance(pos, list) or not 1 <= len(pos) <= ROLES_MAX_N or any(not (0 <= float(x) < 360000) for x in pos):
            return False
        if not isinstance(grp, list) or not grp or any(not isinstance(g, list) or len(g) < 2 for g in grp) or \
                sum(len(g) for g in grp) > ROLES_MAX_T or any(not (0 <= int(x) <= 0x1FFFF) for g in grp for x in g):
            return False
        return 5 <= float(a.get("secs") or 0) <= 60 and 0 <= int(a.get("title", 0)) <= 100000 and -1 <= int(a.get("playlist", -1)) <= 99999
    except (TypeError, ValueError, AttributeError):
        return False


def role_blocks(data: bytes) -> list:
    """Zvuk (16 bitů, 8 kHz, mono) → střední energie po 10 ms."""
    a = array.array("h")
    a.frombytes(data[:len(data) // 2 * 2])
    if sys.byteorder != "little":
        a.byteswap()
    n = ROLES_STEP
    return [sum(x * x for x in a[i:i + n]) / n for i in range(0, len(a) - n + 1, n)]


def _role_onset(e: list) -> list:
    """Náběhy hlasitosti – podle nich se pozná, o kolik je stopa posunutá."""
    r = [math.sqrt(x) for x in e]
    s = [max(0.0, b - a) for a, b in zip(r[:1] + r, r)]
    m = sum(s) / max(1, len(s))
    return [x - m for x in s]


def role_lag(main: list, other: list) -> int:
    """O kolik bloků (10 ms) je other proti main pozdě (záporné = dřív)."""
    a, b = _role_onset(main), _role_onset(other)
    best, at = None, 0
    for k in list(range(ROLES_LAG + 1)) + list(range(-ROLES_LAG, 0)):
        v = sum(map(operator.mul, b[k:], a)) if k >= 0 else sum(map(operator.mul, b, a[-k:]))
        if best is None or v > best:
            best, at = v, k
    return at


def _role_db(e: list, n: int) -> list:
    return [10.0 * math.log10(sum(e[i * 10:i * 10 + 10]) / 10.0 + 1e-3) for i in range(n)]


def _role_pct(v: list, q: float) -> float:
    s = sorted(v)
    x = q * (len(s) - 1)
    i = int(x)
    return s[i] + (s[min(i + 1, len(s) - 1)] - s[i]) * (x - i)


def role_compare(main: tuple, other: tuple):
    """Stejné místo dvou stop, každá = (energie celého zvuku, energie pásma řeči) po 10 ms → {"m": podíl úseků, kde zní stejně, "x": podíl
    úseků, kde je řeč aspoň o 8 dB hlasitější, "l": posun v ms}; None = ticho nebo málo zvuku."""
    if not main or not other or min(len(main[0]), len(main[1]), len(other[0]), len(other[1])) < 500:
        return None
    lag = role_lag(main[0], other[0])
    a, b = [x[max(0, -lag):] for x in main], [x[max(0, lag):] for x in other]
    n = min(len(x) for x in a + b) // 10
    if n < 20:
        return None
    (mf, ms), (of, os_) = [_role_db(x, n) for x in a], [_role_db(x, n) for x in b]
    fm, fo = _role_pct(mf, .2) + 6, _role_pct(of, .2) + 6
    act = [i for i in range(n) if mf[i] > fm or of[i] > fo]
    if len(act) < 20:
        return None
    both = [mf[i] - of[i] for i in range(n) if mf[i] > fm and of[i] > fo]
    gain = statistics.median(both) if len(both) > 10 else 0.0
    same = sum(1 for i in act if abs(of[i] + gain - mf[i]) <= 3 and abs(os_[i] + gain - ms[i]) <= 3)
    more = sum(1 for i in act if os_[i] + gain - ms[i] >= 8)
    return {"m": round(same / len(act), 3), "x": round(more / len(act), 3), "l": lag * 10}


def _roles_streams(ffmpeg: str, path: str, fmt: str, cpus=None, popen_kw=None) -> list:
    """Zvukové stopy úseku disku podle FFmpeg: [(pořadí ve vstupu, číslo PID nebo podproudu)]."""
    kw = dict(popen_kw if popen_kw is not None else svc_popen_kwargs(), stdin=subprocess.DEVNULL)
    try:
        r = subprocess.run([ffmpeg, "-hide_banner", "-probesize", "50M", "-analyzeduration", "50M", "-f", fmt, "-i", path], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=60, **kw)
    except (OSError, subprocess.SubprocessError):
        return []
    rx = re.compile(r"Stream #0:(\d+)\[0x([0-9a-fA-F]+)\][^:]*: Audio:")
    return [(int(m.group(1)), int(m.group(2), 16)) for m in rx.finditer((r.stderr or b"").decode("utf-8", "replace"))]


def _roles_read(reader, parts):
    """Úsek disku po kouscích (části [(soubor, bajt, délka)])."""
    for nm, off, ln in parts:
        while ln > 0:
            d = reader.read(nm, off, min(ln, 4 << 20))
            if not d:
                return
            yield d
            off, ln = off + len(d), ln - len(d)


def svc_roles(a: dict, tools: dict, src: str, work_dir: str, should_stop=None, on_frac=None, cpus=None, popen_kw=None) -> dict:
    """Porovná stopy téhož jazyka. a = {"v", "src_kind", "positions" [s], "secs", "title", "playlist", "groups": [[hlavní, další…], …], "n": kolik
    zvukových stop má titul ve skenu HandBrake}; stopa = PID u Blu-ray, jinak pořadí zvukové stopy (od 0). → {"ok", "v", "p": [{"t": poloha,
    "r": {stopa: {"m", "x", "l"} nebo None}}], "err", "detail", "ms", "read"}"""
    t0 = time.monotonic()
    res = {"ok": False, "v": ROLES_VER, "p": [], "err": "", "detail": "", "ms": 0, "read": 0}
    ffmpeg = str((tools or {}).get("ffmpeg") or "")
    if not ffmpeg or not os.path.isfile(ffmpeg):
        res["err"] = "ffmpeg_missing"
        return res
    os.makedirs(work_dir, exist_ok=True)
    kind, secs = str(a.get("src_kind") or "file"), float(a["secs"])
    pos, groups = [float(x) for x in a["positions"]][:ROLES_MAX_N], [[int(x) for x in g] for g in a["groups"]]
    want = list(dict.fromkeys(x for g in groups for x in g))
    reader, disc, spots, fmt, bad, by_clip = None, "", [], "", 0, {}

    def _maps(parts, mb=24):
        """Která stopa úseku je která: {stopa úlohy: výběr pro FFmpeg}. Pozná se ze začátku úseku, u každého klipu Blu-ray zvlášť."""
        hp = os.path.join(work_dir, "r_head")
        with open(hp, "wb") as f:
            left = mb << 20
            for d in _roles_read(reader, parts):
                f.write(d[:left])
                left -= len(d)
                if left <= 0:
                    break
        found = _roles_streams(ffmpeg, hp, fmt, cpus, popen_kw)
        os.remove(hp)
        if disc == "bd":
            idx = {}
            for i, pid in found:
                idx.setdefault(pid, i)                             # TrueHD a jeho jádro AC3 mají stejné PID – stačí první z nich
            return {x: f"0:{idx[x]}" for x in want if x in idx}, len(found)
        # DVD: pořadí stop jako HandBrake je v IFO, ve VOB jsou podle čísla podproudu (DTS až za AC3) a FFmpeg je čísluje, jak na ně narazí
        nm = reader.names("VIDEO_TS")
        ids = frames_dvd_audio(reader.read("VIDEO_TS/" + _frames_ci(nm, "VIDEO_TS.IFO")), lambda v: reader.read("VIDEO_TS/" + _frames_ci(nm, f"VTS_{v:02d}_0.IFO")), int(a.get("title") or 1))
        have = {sid for _i, sid in found}
        ids = [s for s in ids if s in have]
        n = int(a.get("n") or 0)
        return {x: f"0:i:{ids[x]:#x}" for x in want if x < len(ids)} if len(ids) == n or not n else {}, len(found)
    try:
        if kind == "file":
            if not os.path.isfile(src):
                raise FramesError("no_source")
            maps = {x: f"0:a:{x}" for x in want}
        else:
            reader, disc = frames_open_disc(src)
            fmt = "mpegts" if disc == "bd" else "mpeg"
            if disc == "bd":
                spots = [[x] if x else None for x in frames_bd_spots(reader, int(a.get("playlist", -1)), pos, secs)[0]]
            else:
                spots = frames_dvd_spots(reader, int(a.get("title") or 1), pos, int(secs * ROLES_DVD_BPS))[0]
            head = next((x for x in spots if x), None)
            if head is None:
                raise FramesError("no_playlist")
            maps, n_found = _maps(head)
            if len(maps) < 2:
                raise FramesError("no_audio", f"{n_found} / {len(want)}")
            by_clip[head[0][0]] = maps
        for i, p in enumerate(pos):
            if should_stop is not None and should_stop():
                res["err"] = "cancelled"
                break
            if reader is not None and not spots[i]:
                continue
            if disc == "bd":                                       # film z víc klipů: v jiném klipu může mít FFmpeg stopy jinak očíslované
                clip = spots[i][0][0]
                if clip not in by_clip:
                    by_clip[clip] = _maps(spots[i], 8)[0]
                maps = by_clip[clip]
                if len(maps) < 2:
                    continue
            cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", "-y"]
            cmd += ["-nostdin", "-ss", f"{p:.3f}", "-t", f"{secs:g}", "-i", src] if reader is None else ["-probesize", "50M", "-analyzeduration", "50M", "-f", fmt, "-i", "pipe:0"]
            out = {}
            for x, m in maps.items():
                out[x] = [os.path.join(work_dir, f"r{x}_{c}.raw") for c in "fb"]
                for o, flt in zip(out[x], (ROLES_FULL, ROLES_BAND)):
                    if os.path.exists(o):
                        os.remove(o)
                    cmd += ["-map", m, "-vn", "-sn", "-dn", "-t", f"{secs:g}", "-af", flt, "-f", "s16le", o]
            rc, e = frames_run(cmd, should_stop, timeout=ROLES_PLACE_S, cpus=cpus, popen_kw=popen_kw, feed=None if reader is None else _roles_read(reader, spots[i]))
            if e == "cancelled":
                res["err"] = "cancelled"
                break
            tr = {}
            for x, files in out.items():
                try:
                    b = []
                    for o in files:
                        with open(o, "rb") as f:
                            b.append(role_blocks(f.read()))
                        os.remove(o)
                    tr[x] = tuple(b)
                except OSError:
                    pass
            r = {str(x): role_compare(tr.get(g[0]), tr.get(x)) for g in groups for x in g[1:]}
            if tr and e != "read":                                 # z neúplného čtení se nic neusuzuje
                res["p"].append({"t": round(p, 1), "r": r})
            else:
                bad += 1
                res["err"], res["detail"] = res["err"] or (e if e in ("read", "timeout") else "ffmpeg"), e[-300:] or f"rc {rc}"
                if bad >= 3 and not res["p"]:
                    break
            if on_frac:
                on_frac((i + 1) / len(pos))
        if reader is not None:
            res["read"] = int(reader.read_bytes)
    except FramesError as e:
        res["err"], res["detail"] = e.code, e.detail
    except OSError as e:
        res["err"], res["detail"] = "read", str(e)[:200]
    finally:
        if reader is not None:
            reader.close()
    if res["err"] != "cancelled":
        res["ok"] = any(v for x in res["p"] for v in x["r"].values())
        if res["ok"]:
            res["err"] = res["detail"] = ""
        elif not res["err"]:
            res["err"] = "silent"
    res["ms"] = int((time.monotonic() - t0) * 1000)
    return res



# ==============================================================================
# KRÁTKÝ TEST RYCHLOSTI (2.19.0-dev.6, bod 8.25) – servisní úloha „bench“
# ==============================================================================
# Kolik snímků za sekundu worker převede sám a kolik dva (na velkém procesoru i čtyři) převody naráz. Manager z toho doporučí sloty
# a rozlišení a odhady času i chytrá fronta vědí, jak je worker rychlý, ještě než něco převede. Ukázku si worker vyrobí sám z FFmpeg
# (na všech strojích stejná), převádí se jako preset 1080p Digital (jeho dnešní podobu pošle Manager) a výsledek se zahodí. Zdroje ani
# Outputs se nedotkne. Od 2.20.0-dev.9 navíc: jestli převodu pomůže AVX-512 (x265 ho sám nezapne, obraz je stejný; na Zen 5 asi o 6 % rychlejší, na starších
# procesorech Intel pomalejší) a kolik převodů naráz se vyplatí na každé grafice.
BENCH_VER = 1                          # zvýšit při změně ukázky nebo převodu – výsledky různých verzí se nedají porovnat
BENCH_CLIP_FRAMES, BENCH_FRAMES = 96, 2400     # délka ukázky a souboru, ve kterém se opakuje (stačí i na 60 snímků/s)
BENCH_WARM, BENCH_WARM_S = 62, 4.0     # HandBrake si napřed rychle načte asi 60 snímků dopředu, měří se až potom
BENCH_SECS, BENCH_PASS_MAX_S = 25.0, 180.0
BENCH_SPACE_GB, BENCH_GPU_SPACE_GB = 2.0, 2.0              # pro grafiku navíc
BENCH_GPU_FRAMES, BENCH_GPU_SHORT, BENCH_GPU_MAX = 9600, 2.5, 3     # delší soubor (grafika je rychlejší), kratší měření, nejvýš převodů naráz
BENCH_ASM = "asm=avx512"
BENCH_X265 = "no-sao=1:aq-mode=3:psy-rd=1.0:deblock=-1,-1:b-pyramid=1:bframes=4"
BENCH_GRAPH = ("[0:v]trim=end_frame=1,format=yuv420p,loop=loop=-1:size=1:start=0,setpts=N/(24*TB),split[a][b];"
               "[a]crop=1920:1080:x='320+300*sin(n/37)':y='180+160*sin(n/53)'[bg];"
               "[b]crop=900:700:x='500+400*sin(n/23)':y='300+250*cos(n/31)',hflip,lutyuv=y='clip(val*0.7+60,16,235)'[fg];"
               "[bg][fg]overlay=x='500+450*sin(n/29)':y='190+150*cos(n/41)',noise=c0s=9:c0f=t+u:c0_seed=11[v]")


def bench_args_ok(a: dict) -> bool:
    try:
        gpu, cpu = a.get("gpu") or [], a.get("enc") or ["slow", 20, ""]
        return int(a.get("v") or 0) == BENCH_VER and 1.0 <= float(a.get("secs", BENCH_SECS)) <= 60.0 and isinstance(gpu, list) and len(gpu) <= 4 \
            and all(re.fullmatch(r"[a-z0-9_]{4,32}", str(e)) and gpu_vendor_of_encoder(e) for e in gpu) \
            and len(cpu) == 3 and re.fullmatch(r"[a-z]{4,12}", str(cpu[0])) and 10 <= float(cpu[1]) <= 40 and bool(re.fullmatch(r"[a-z0-9=:.,-]{0,400}", str(cpu[2])))
    except (TypeError, ValueError, AttributeError):
        return False


def cpu_has_avx512() -> bool:
    """Má procesor (a systém) AVX-512, jak ho potřebuje x265 (F, DQ, CD, BW, VL)?"""
    try:
        if os.name == "nt":
            return bool(ctypes.windll.kernel32.IsProcessorFeaturePresent(41))      # PF_AVX512F_INSTRUCTIONS_AVAILABLE; zbytek si ověří x265
        with open("/proc/cpuinfo", "r", encoding="utf-8", errors="ignore") as f:
            flags = next((ln for ln in f if ln.startswith("flags")), "").split()
        return {"avx512f", "avx512dq", "avx512cd", "avx512bw", "avx512vl"} <= set(flags)
    except Exception:
        return False


def _bench_enc(enc: str = "", asm: bool = False, low_power: bool = True, cpu=None) -> list:
    """Přepínače kodéru pro test: bez enc procesor – cpu = [předvolba, RF, možnosti x265] presetu 1080p Digital, jinak grafika."""
    if not enc:
        pre, rf, x = cpu or ("slow", 20, BENCH_X265)
        return ["-e", "x265_10bit", "--encoder-preset", str(pre), "-q", f"{float(rf):g}", "-x", ":".join(y for y in (str(x), BENCH_ASM if asm else "") if y)]
    v = gpu_vendor_of_encoder(enc)
    return ["-e", enc, "-q", "28", *(["--encoder-preset", GPU_PROBE_ENCODER_PRESET[v]] if GPU_PROBE_ENCODER_PRESET.get(v) else []),
            *(["-x", f"lowpower={int(low_power)}"] if v == "intel" else [])]


def _bench_cpu_s(pids) -> float:
    """Kolik sekund procesoru procesy a jejich potomci spotřebovali (0 = nejde zjistit)."""
    total = 0.0
    for pid in pids:
        try:
            if os.name == "nt":
                import psutil  # noqa: WPS433
                pr = psutil.Process(int(pid))
                total += sum(sum(x.cpu_times()[:2]) for x in [pr, *pr.children(recursive=True)])
                continue
            for c in get_process_tree_pids(int(pid)) or [int(pid)]:
                with open(f"/proc/{c}/stat", "r", encoding="utf-8", errors="ignore") as f:
                    v = f.read().rsplit(")", 1)[1].split()
                total += (int(v[11]) + int(v[12])) / os.sysconf("SC_CLK_TCK")
        except Exception:
            continue
    return total


def _bench_at(pts: list, t: float) -> float:
    """Kolik snímků bylo hotových v čase t (přímka mezi hlášeními HandBrake)."""
    for (a, x), (b, y) in zip(pts, pts[1:]):
        if a <= t <= b:
            return x + (y - x) * (t - a) / (b - a) if b > a else y
    return pts[-1][1] if t > pts[-1][0] else pts[0][1]


def _bench_pass(hb: str, clip: str, frames: int, n: int, secs: float, work_dir: str, should_stop, on_part, cpus, popen_kw, enc: list = None) -> dict:
    """n převodů naráz → {"fps": snímků za sekundu dohromady, "use": kolik jader vytížily}, jinak {"err", "detail"}. enc = _bench_enc()."""
    procs, pts, tails, readers = [], [[] for _ in range(n)], [b""] * n, []

    def _read(i, p):
        buf = b""
        while True:
            d = os.read(p.stdout.fileno(), 4096)
            if not d:
                return
            buf = (buf + d)[-400:]
            m = None
            for m in _HB_PROGRESS_RE.finditer(buf.decode("latin-1")):      # znak = bajt, ať sedí m.end()
                pass
            if m:
                pts[i].append((time.monotonic(), float(m.group(1)) / 100.0 * frames))
                buf = buf[m.end():]                                # přečtené procento se s dalším kusem nesmí počítat znovu

    def _errs(i, p):
        for d in iter(lambda: p.stderr.read(4096), b""):
            tails[i] = (tails[i] + d)[-3000:]

    try:
        for i in range(n):
            p = subprocess.Popen([hb, "-i", clip, "-o", os.path.join(work_dir, f"b{n}_{i}.mkv"), "-f", "av_mkv", *(enc or _bench_enc()),
                                  "-a", "none", "-s", "none", "--crop", "0:0:0:0", "--previews", "2:0"],
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE, **{"env": hb_subprocess_env(), **(popen_kw if popen_kw is not None else svc_popen_kwargs())})
            procs.append(p)
            for fn in (_read, _errs):
                readers.append(threading.Thread(target=fn, args=(i, p), name="bench-read", daemon=True))
                readers[-1].start()
        t_start, t0, c0, last_aff, cpu = time.monotonic(), 0.0, 0.0, 0.0, (0.0, 0.0)
        while True:
            time.sleep(0.1)
            now = time.monotonic()
            if should_stop is not None and should_stop():
                return {"err": "cancelled"}
            if now - last_aff > 1.5:                               # potomek spouštěče staticx vzniká až po startu
                last_aff = now
                for p in procs:
                    svc_apply_affinity(p.pid, cpus)
            done = [p.poll() is not None for p in procs]
            if any(d and p.returncode for d, p in zip(done, procs)) or (all(done) and not t0):
                i = next((k for k, p in enumerate(procs) if p.poll() is not None and p.returncode), 0)
                return {"err": "hb_failed", "detail": _svc_error_line(tails[i].decode("utf-8", "replace"))}
            if not t0 and all(x and x[-1][1] >= BENCH_WARM and now - x[0][0] >= BENCH_WARM_S for x in pts):
                t0, c0 = now, _bench_cpu_s([p.pid for p in procs])
                cpu = (t0, c0)
            elif t0 and not any(done) and now - cpu[0] >= 1.0:     # převod, který doběhne dřív než měření, už čas procesoru neřekne
                cpu = (now, _bench_cpu_s([p.pid for p in procs]))
            if now - t_start > BENCH_PASS_MAX_S and not t0:
                return {"err": "slow"}
            if t0:
                on_part(min(1.0, (now - t0) / secs))
                if now - t0 >= secs or any(done):
                    t1 = min([now] + [x[-1][0] for x, d in zip(pts, done) if d])
                    if t1 - t0 < 0.4 * secs:
                        return {"err": "short"}
                    return {"fps": sum((_bench_at(x, t1) - _bench_at(x, t0)) / (t1 - t0) for x in pts),
                            "use": max(0.0, cpu[1] - c0) / max(1e-3, cpu[0] - t0)}
            else:
                on_part(0.0)
    finally:
        kill_process_trees(procs, wait_s=3.0)
        for t in readers:
            t.join(2.0)
        for p in procs:
            for f in (p.stdout, p.stderr):
                try:
                    f.close()
                except Exception:
                    pass
        for i in range(len(procs)):
            try:
                os.remove(os.path.join(work_dir, f"b{n}_{i}.mkv"))
            except OSError:
                pass


def _bench_gpu(res: dict, hb: str, ff: str, one: str, n: int, enc: str, secs: float, work_dir: str, should_stop, on_part, cpus, popen_kw, low_power: bool) -> str:
    """n převodů naráz na grafice → zapíše do res["gpu"]; vrací "" nebo důvod, proč to nešlo."""
    v, clip = gpu_vendor_of_encoder(enc), os.path.join(work_dir, "benchg.mkv")
    d = res.setdefault("gpu", {}).setdefault(v, {"enc": enc, "fps": {}})
    if not os.path.isfile(clip):                                   # menší datový tok než u procesoru, ať soubor není obří
        small = os.path.join(work_dir, "benchg1.mkv")
        rc, err = frames_run([ff, "-nostdin", "-v", "error", "-y", "-i", one, "-c:v", "mpeg2video", "-q:v", "8", "-g", "12", small], should_stop, cpus=cpus, popen_kw=popen_kw)
        if rc == 0:
            rc, err = frames_run([ff, "-nostdin", "-v", "error", "-y", "-stream_loop", str(BENCH_GPU_FRAMES // BENCH_CLIP_FRAMES - 1), "-i", small, "-c", "copy", clip],
                                 should_stop, cpus=cpus, popen_kw=popen_kw)
        if rc != 0:
            d["err"] = "cancelled" if err == "cancelled" else "clip_failed"
            return d["err"]
    r = _bench_pass(hb, clip, BENCH_GPU_FRAMES // BENCH_CLIP_FRAMES * BENCH_CLIP_FRAMES, n, secs, work_dir, should_stop, on_part, cpus, popen_kw, _bench_enc(enc, low_power=low_power))
    if r.get("err") or r["fps"] <= 0:
        if n == 1:
            d.update(err=r.get("err") or "slow", detail=str(r.get("detail") or "")[:200])
        return r.get("err") or "slow"
    d["fps"][str(n)] = round(r["fps"], 1)
    if n == 1:
        d["use"] = round(r["use"], 1)
    return ""


def svc_bench(a: dict, tools: dict, work_dir: str, should_stop=None, on_frac=None, cpus=None, popen_kw=None) -> dict:
    """Krátký test rychlosti (servisní úloha „bench“) → {"ok", "v", "pre" předvolba x265, "threads" (vláken pro převody), "fps": {"1": x, "2": y, "3", "4"} dohromady,
    "use": kolik jader vytíží jeden převod, "asm": kolikrát je převod s AVX-512 rychlejší (jen když ho procesor má a a["asm"]),
    "gpu": {výrobce: {"enc", "fps": {"1", "2", "3"}, "use"} nebo {"enc", "err"}} podle a["gpu"] (kodéry), "err", "detail", "ms"}."""
    t_all, secs = time.monotonic(), float(a.get("secs") or BENCH_SECS)
    thr = len(cpus) if cpus else (os.cpu_count() or 1)
    cpu = a.get("enc") or None
    res = {"ok": False, "v": BENCH_VER, "pre": str(cpu[0]) if cpu else "slow", "threads": thr, "fps": {}, "use": 0.0, "err": "", "detail": "", "ms": 0}
    ff, hb = str((tools or {}).get("ffmpeg") or ""), str((tools or {}).get("hbcli") or "")
    if not (ff and os.path.isfile(ff) and hb and os.path.isfile(hb)):
        res["err"] = "tools_missing"
        return res
    os.makedirs(work_dir, exist_ok=True)
    top = [0.0]

    def step(x):
        top[0] = max(top[0], min(1.0, x))                          # po přidání čtyř převodů naráz by ukazatel skočil zpátky
        if on_frac:
            on_frac(top[0])
    gpus = [str(e) for e in (a.get("gpu") or [])]
    try:
        free = shutil.disk_usage(work_dir).free / 1024 ** 3
        if free < BENCH_SPACE_GB:
            res["err"] = "no_space"
            return res
        if free < BENCH_SPACE_GB + BENCH_GPU_SPACE_GB:
            gpus = []
        one, clip = os.path.join(work_dir, "bench1.mkv"), os.path.join(work_dir, "bench.mkv")
        rc, err = frames_run([ff, "-nostdin", "-v", "error", "-y", "-filter_complex_threads", "1", "-f", "lavfi", "-i",
                              "perlin=s=2560x1440:r=24:octaves=8:persistence=0.7:xscale=9:yscale=5:random_mode=seed:random_seed=7",
                              "-filter_complex", BENCH_GRAPH, "-map", "[v]", "-frames:v", str(BENCH_CLIP_FRAMES), "-c:v", "mpeg2video", "-q:v", "3", "-g", "12",
                              "-threads", "1", one], should_stop, cpus=cpus, popen_kw=popen_kw)
        if rc == 0:
            rc, err = frames_run([ff, "-nostdin", "-v", "error", "-y", "-stream_loop", str(BENCH_FRAMES // BENCH_CLIP_FRAMES - 1), "-i", one, "-c", "copy", clip],
                                 should_stop, cpus=cpus, popen_kw=popen_kw)
        if rc != 0:
            res.update(err="cancelled" if err == "cancelled" else "clip_failed", detail=err[-300:])
            return res
        # co se bude měřit: (kolik převodů naráz, s AVX-512, kodér grafiky); když dvojice hodně přidala, zkusí se i trojice a na velkém
        # procesoru čtveřice (film v 1080p sám ani s druhým procesor s dvaceti čtyřmi vlákny nevytíží)
        frames, plan = BENCH_FRAMES // BENCH_CLIP_FRAMES * BENCH_CLIP_FRAMES, [(1, False, "")]
        if a.get("asm") and cpu_has_avx512():
            plan.append((1, True, ""))
        plan.append((2, False, ""))
        for e in gpus:
            plan += [(1, False, e), (2, False, e)]
        k = -1
        while k + 1 < len(plan):
            k += 1
            n, asm, enc = plan[k]
            on = lambda x, k=k: step(0.04 + 0.96 * (k + x) / len(plan))  # noqa: E731
            if enc:
                if _bench_gpu(res, hb, ff, one, n, enc, secs / BENCH_GPU_SHORT, work_dir, should_stop, on, cpus, popen_kw, bool(a.get("lp", True))) == "cancelled":
                    res.update(err="cancelled")
                    return res
                f = (res["gpu"].get(gpu_vendor_of_encoder(enc)) or {}).get("fps") or {}
                if n == 1 and "1" not in f:                        # nejde ani jeden
                    plan.remove((2, False, enc))
                elif n == 2 and f.get("2", 0) >= 1.25 * f.get("1", 9e9) and BENCH_GPU_MAX >= 3:
                    plan.insert(k + 1, (3, False, enc))
                continue
            if asm:
                r = _bench_pass(hb, clip, frames, 1, secs, work_dir, should_stop, on, cpus, popen_kw, _bench_enc(asm=True, cpu=cpu))
                if r.get("err") == "cancelled":
                    res.update(err="cancelled")
                    return res
                if r.get("fps", 0) > 0:
                    a1, b1 = res["fps"]["1"], r["fps"]
                    if res["use"] > 0.05 and r["use"] > 0.05:      # podle času procesoru na snímek: co na počítači běží vedle, ho zkreslí míň než hodiny
                        a1, b1 = a1 / res["use"], b1 / r["use"]
                    res["asm"] = round(b1 / a1, 3)
                continue
            if n > 1 and (free_ram_gb() or 99.0) < 2.5 * n:       # na další převod není paměť
                continue
            r = _bench_pass(hb, clip, frames, n, secs, work_dir, should_stop, on, cpus, popen_kw, _bench_enc(cpu=cpu))
            if not r.get("err") and r["fps"] <= 0:                 # za celé měření ani jeden nový snímek
                r = {"err": "slow"}
            if r.get("err"):
                if n == 1 or r["err"] == "cancelled":
                    res.update(err=r["err"], detail=str(r.get("detail") or "")[:300])
                    return res
                continue
            res["fps"][str(n)] = round(r["fps"], 3)
            if n == 1:
                res["use"] = round(r["use"], 2)
            elif (n == 2 and thr >= 12 and r["fps"] >= 1.25 * res["fps"]["1"]) or (n == 3 and thr >= 24 and r["fps"] >= 1.1 * res["fps"]["2"]):
                plan.insert(k + 1, (n + 1, False, ""))             # procesor to zdaleka nevytížilo
        res["ok"] = True
    except OSError as e:
        res.update(err="failed", detail=str(e)[:300])
    finally:
        res["ms"] = int((time.monotonic() - t_all) * 1000)
    step(1.0)
    return res


SVC_MAX_SLOTS = 4                  # servisních úloh najednou (měření 15. 12. 2026: čtyři skeny trvají skoro jako jeden)
SVC_THREADS_PER_SLOT = 4           # slabší počítač: jedna úloha na každá 4 vlákna, která smějí používat převody
SVC_RAM_PER_SLOT_GB = 1.0          # … a jen když na ni zbývá paměť (sken 4K zdroje potřebuje stovky MB)


def free_ram_gb():
    """Volná paměť počítače v GB (v kontejneru s limitem paměti podle limitu); None = nejde zjistit."""
    if os.name == "nt":
        class _Mem(ctypes.Structure):
            _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong)] + [
                (n, ctypes.c_ulonglong) for n in ("total", "avail", "tpf", "apf", "tv", "av", "ave")]
        try:
            m = _Mem()
            m.dwLength = ctypes.sizeof(_Mem)
            return m.avail / 1024 ** 3 if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m)) else None
        except Exception:
            return None

    def _num_file(path):
        try:
            with open(path, "r", encoding="ascii") as f:
                return int(f.read().strip())
        except (OSError, ValueError):                       # „max“ = bez limitu
            return None
    free = None
    try:
        with open("/proc/meminfo", "r", encoding="ascii") as f:
            free = next(int(ln.split()[1]) * 1024 for ln in f if ln.startswith("MemAvailable:"))
    except (OSError, ValueError, StopIteration):
        pass
    for lim, cur, stat, key in (("/sys/fs/cgroup/memory.max", "/sys/fs/cgroup/memory.current", "/sys/fs/cgroup/memory.stat", "inactive_file"),
                                ("/sys/fs/cgroup/memory/memory.limit_in_bytes", "/sys/fs/cgroup/memory/memory.usage_in_bytes",
                                 "/sys/fs/cgroup/memory/memory.stat", "total_inactive_file")):
        mx, used = _num_file(lim), _num_file(cur)
        if mx is None or used is None or mx > 1 << 60:
            continue
        try:                                                # mezipaměť souborů jádro při nedostatku uvolní
            with open(stat, "r", encoding="ascii") as f:
                used -= next((int(ln.split()[1]) for ln in f if ln.startswith(key + " ")), 0)
        except (OSError, ValueError):
            pass
        left = max(0, mx - max(0, used))
        free = left if free is None else min(free, left)
        break
    return None if free is None else free / 1024 ** 3


# ------------------------------------------------------------------------------
# PŘEDÁNÍ HOTOVÉHO FILMU JINÉMU WORKERU (2.20.0-dev.8) – na Manageru handover.py
# Outputs je plné a workeru s hotovými filmy dochází místo v Temp: film přes Manager převezme jiný worker a uloží ho, až se tam vejde.
# Odesílatel svou kopii smaže, až když úloha podle Manageru patří příjemci (held_jobs_upload_loop). Do té doby platí jeho kopie.
# ------------------------------------------------------------------------------
HAND_PART_SIZES = (16 * 1024 ** 2, 4 * 1024 ** 2, 1024 ** 2)      # Manager větší část nevezme; menší, když ji nepustí proxy
HAND_ROOM_GB = 20.0                                                # tolik v Temp příjemce zůstane volných i podle něj samotného


class HandOver:
    """Jedno předání najednou, ve vlastním vlákně. held = {"get": úloha → záznam podržené úlohy v Temp (None = nemá ji, nebo ji právě ukládá),
    "add": (úloha, záznam, odesílatel) – od teď ji drží tenhle worker}. state_fn jako u ServiceTaskRunner, navíc "outputs" a "out_direct"."""

    def __init__(self, server_url_fn, worker_name_fn, temp_dir_fn, state_fn, held, log_fn):
        self.srv, self.wname, self.temp, self.state_fn, self.held, self.log = server_url_fn, worker_name_fn, temp_dir_fn, state_fn, held, log_fn
        self.busy = False
        self.stop = False
        self._seen = ""

    def params(self, st: dict) -> dict:
        """Co se Manager potřebuje dozvědět s každým dotazem: vidí worker Outputs přímo a kolik má volných GB v Temp."""
        free = get_disk_free_gb(self.temp())
        return {"hand": "1" if st.get("out_direct") else "0", "tfree": round(free, 1)} if free >= 0 else {}

    def order(self, h):
        """Pokyn Manageru; opakuje se v každé odpovědi, dokud předání běží."""
        if not isinstance(h, dict) or h.get("role") not in ("in", "out") or not h.get("token") or self.busy or h["token"] == self._seen:
            return
        self._seen, self.busy = h["token"], True
        threading.Thread(target=self._run, args=(dict(h),), name="hb-hand", daemon=True).start()

    def _ends(self, *_a) -> bool:
        return self.stop or not (self.state_fn() or {}).get("ok")

    def _post(self, h: dict, what: str, **data):
        try:
            return http_request("POST", f"{self.srv().rstrip('/')}/api/jobs/{int(h['job'])}/{what}", retries=2, timeout=(10, 60),
                                json=dict(data, token=h["token"], worker_name=self.wname()))
        except Exception:
            return None

    def _run(self, h: dict):
        job, why = int(h["job"]), ""
        try:
            why = (self._send if h["role"] == "out" else self._receive)(h, job, int(h["size"]))
        except InterruptedError:
            why = "other"                                                 # worker končí nebo se aktualizuje
        except Exception as e:
            why = "disk" if _is_disk_full(e) else "other"
            self.log(T('w_hand_failed', job, _relay_error_text(e)))
        finally:
            self.busy = False
        if why:
            self._post(h, "hand_fail", why=why)

    def _session(self):
        s = requests.Session()
        s.headers.update(worker_auth_headers())
        return s

    def _send(self, h: dict, job: int, size: int) -> str:
        meta = self.held["get"](job) or {}
        path, sha, hashed, off, lvl = str(meta.get("w_dest") or ""), hashlib.sha256(), 0, 0, 0
        if not path or held_in_place(path, str(meta.get("job_temp_dir") or "")) or get_file_size(path) != size:
            return "gone"                                                 # už se ukládá, nebo leží rovnou v Outputs a v Temp nic nezabírá
        name = os.path.basename(str(meta.get("orig_d") or "").replace("\\", "/"))
        self.log(T('w_hand_out_start', job, name, h.get("peer") or "?", f"{size / 1024 ** 3:.2f}"))
        url, retry, sess = f"{self.srv().rstrip('/')}/api/jobs/{job}/hand", _RelayRetry(job, self._ends, self.log), self._session()
        try:
            with open(path, "rb") as f:
                while off < size:
                    if self._ends():
                        raise InterruptedError("Cancelled")
                    f.seek(off)
                    buf = f.read(min(HAND_PART_SIZES[lvl], size - off))
                    if not buf:
                        return "gone"
                    if off <= hashed < off + len(buf):                    # část poslaná podruhé už v otisku je
                        sha.update(memoryview(buf)[hashed - off:])
                        hashed = off + len(buf)
                    try:
                        r = sess.put(manager_url_now(url), params={"token": h["token"], "worker_name": self.wname(), "offset": off}, data=buf, allow_redirects=False,
                                     headers={"Content-Type": "application/octet-stream"}, timeout=(RELAY_TIMEOUT[0], RELAY_TIMEOUT[1]))
                        if r.status_code == 413 and lvl < len(HAND_PART_SIZES) - 1:
                            lvl += 1
                            continue
                        _relay_check(r, self._ends)
                        d = r.json()
                    except (InterruptedError, ManagerMismatchError, RelayRefused):
                        raise
                    except Exception as e:
                        if retry.n >= 1 and lvl < len(HAND_PART_SIZES) - 1:
                            lvl += 1                                      # některé proxy velký požadavek rovnou zavřou
                        retry.again(e)
                        continue
                    if d.get("stop"):
                        return ""                                         # zrušené na Manageru, film zůstává tady
                    if int(d["next"]) > off:
                        off = int(d["next"])
                        retry.progress()
                    elif time.time() - retry.last > RELAY_STALL_S:
                        return "other"                                    # příjemce nestíhá
        finally:
            sess.close()
        cp = dict(meta.get("complete_payload") or {})
        info = {"name": name, "sub": str(meta.get("relay_subfolder") or ""), "own_name": bool(cp.get("final_dest_path")), "payload": cp}
        r = self._post(h, "hand_end", sha256=sha.hexdigest(), meta=info)
        return "" if r is not None and r.status_code == 200 else "other"

    def _receive(self, h: dict, job: int, size: int) -> str:
        temp = self.temp()
        dname, d = f"job_{job}", os.path.join(temp, f"job_{job}")
        if os.path.isfile(os.path.join(d, HELD_META_FILENAME)):
            return "other"                                                # hotový film téhle úlohy už tu je – nesahat na něj
        if get_disk_free_gb(temp) - size / 1024 ** 3 < HAND_ROOM_GB:
            return "space"
        with _svc_live_lock:
            _svc_live_dirs.add(dname)                                     # úklid Temp složku nechá být
        keep, todo = False, ("hand", job)
        try:
            shutil.rmtree(d, ignore_errors=True)
            os.makedirs(d, exist_ok=True)
            self.log(T('w_hand_in_start', job, h.get("peer") or "?", f"{size / 1024 ** 3:.2f}"))
            part, sha = os.path.join(d, "film.part"), hashlib.sha256()
            end = self._fetch(h, job, size, part, sha, todo)
            if end is None:
                return ""                                                 # zrušené na Manageru
            info = end.get("meta") if isinstance(end.get("meta"), dict) else {}
            if get_file_size(part) != size or sha.hexdigest() != end.get("sha256"):
                self.log(T('w_hand_hash', job))
                return "hash"
            name = os.path.basename(str(info.get("name") or "").replace("\\", "/"))
            sub = svc_safe_rel(info.get("sub") or "") if info.get("sub") else ""
            if not name or name in (".", "..") or (info.get("sub") and not sub):
                return "other"
            film = os.path.join(d, "film" + os.path.splitext(name)[1].lower())
            os.replace(part, film)
            st = self.state_fn() or {}
            orig = os.path.normpath(os.path.join(st.get("outputs") or "", *[x for x in sub.split("/") if x], name))
            cp = dict(info.get("payload") or {})
            cp["final_dest_path"] = orig if info.get("own_name") else None
            cp.pop("worker_name", None)
            meta = {"job_id": job, "job_temp_dir": d, "w_dest": film, "orig_d": orig, "out_size_bytes": size, "use_relay_output": not st.get("out_direct"),
                    "relay_subfolder": sub, "complete_payload": cp}
            if not save_held_job_meta(d, meta):
                return "disk"
            keep = True                                                   # odteď film nesmaže nikdo, dokud Manager neřekne, čí je
            while True:
                r = self._post(h, "hand_done", sha256=sha.hexdigest())
                if r is not None and r.status_code == 200:
                    break
                for _ in range(20):
                    if self._ends():
                        return ""                                         # po startu se worker zeptá znovu (restore_held_jobs_on_startup)
                    time.sleep(0.25)
            if not (r.json() or {}).get("ok"):
                keep = False
                return "gone"                                             # úlohu mezitím někdo zrušil nebo si film uložil odesílatel
            self.held["add"](job, meta, str(h.get("peer") or ""))
            self.log(T('w_hand_in_done', job, name, sha.hexdigest()[:12]))
            return ""
        finally:
            with _relay_todo_lock:
                _RELAY_TODO.pop(todo, None)
            if not keep:
                shutil.rmtree(d, ignore_errors=True)
            with _svc_live_lock:
                _svc_live_dirs.discard(dname)

    def _fetch(self, h: dict, job: int, size: int, part: str, sha, todo):
        """Stáhne film do souboru. Vrátí závěrečnou odpověď Manageru (otisk, údaje), None = předání je zrušené."""
        url, retry, sess, off = f"{self.srv().rstrip('/')}/api/jobs/{job}/hand", _RelayRetry(job, self._ends, self.log), self._session(), 0
        try:
            with open(part, "wb") as f:
                while True:
                    if self._ends():
                        raise InterruptedError("Cancelled")
                    with _relay_todo_lock:
                        _RELAY_TODO[todo] = size - off                    # s tímhle místem další úloha počítat nesmí
                    try:
                        r = sess.get(manager_url_now(url), params={"token": h["token"], "worker_name": self.wname(), "offset": off}, timeout=RELAY_TIMEOUT, allow_redirects=False)
                        _relay_check(r, self._ends)
                        n = int(r.headers.get("X-HB-Len") or 0)
                        if n and len(r.content) != n:
                            raise requests.exceptions.ConnectionError("short part")
                        d = None if n else r.json()
                    except (InterruptedError, ManagerMismatchError, RelayRefused):
                        raise
                    except Exception as e:
                        retry.again(e)
                        continue
                    if n:
                        f.write(r.content)
                        sha.update(r.content)
                        off += n
                        retry.progress()
                    elif d.get("stop"):
                        return None
                    elif d.get("end"):
                        f.flush()
                        os.fsync(f.fileno())
                        return d
        finally:
            sess.close()


def svc_slots(cpus=None, running: int = 0, free_gb=None) -> int:
    """Kolik servisních úloh smí worker dělat najednou (2.16.0-dev.19): podle vláken, která mají převody k dispozici
    (režim výkonu), a volné paměti; aspoň jednu vždycky, jako dřív."""
    threads = len(cpus) if cpus else (os.cpu_count() or 1)
    n = max(1, min(SVC_MAX_SLOTS, threads // SVC_THREADS_PER_SLOT))
    if free_gb is not None:
        n = min(n, int(running) + int(max(0.0, float(free_gb)) / SVC_RAM_PER_SLOT_GB))
    return max(1, n)


class ServiceTaskRunner:
    """Servisní úlohy workeru – společné pro Windows i Linux worker (2.16.0-dev.6): jedno vlákno se ptá Manageru, každá
    úloha běží ve svém vlákně (od 2.16.0-dev.19 víc najednou, viz svc_slots).

    state_fn() → dict: "ok" (worker běží a není uprostřed aktualizace), "busy" (převádí / kopíruje / drží hotový film),
    "direct" (Inputs dostupné přímo, ne přes HTTP relay), "hb" (verze HandBrake), "night" (režim NIGHT mimo svůj čas),
    "cpus" (jádra podle režimu výkonu), "hb_bin" (HandBrakeCLI), "ffmpeg_bin" (FFmpeg – náhledy, 2.16.0-dev.7),
    "inputs" (kořen Inputs), "version".
    source_view_fn(cesta, pracovní složka) → cesta pro HandBrakeCLI (Linux: zrcadlo Blu-ray s velkými písmeny).
    tools_acquire_fn(klíč) / tools_release_fn(klíč) – zamknou sadu nástrojů na dobu úlohy (jako převod).
    held – přístup k podrženým hotovým filmům, viz HandOver (předání filmu jinému workeru, 2.20.0-dev.8)."""

    def __init__(self, server_url_fn, worker_name_fn, state_fn, temp_dir_fn, log_fn=None, source_view_fn=None,
                 tools_acquire_fn=None, tools_release_fn=None, on_reply_fn=None, api_fn=None, held=None):
        self.hand = HandOver(server_url_fn, worker_name_fn, temp_dir_fn, state_fn, held, log_fn or (lambda m: None)) if held else None
        self.server_url_fn = server_url_fn
        self.worker_name_fn = worker_name_fn
        self.state_fn = state_fn
        self.temp_dir_fn = temp_dir_fn
        self.log_fn = log_fn or (lambda m: None)
        self.source_view_fn = source_view_fn
        self.tools_acquire_fn = tools_acquire_fn
        self.tools_release_fn = tools_release_fn
        self.on_reply_fn = on_reply_fn
        self.api_fn = api_fn or http_request
        self.running = False
        self._lock = threading.Lock()
        self._tasks = {}               # id běžící úlohy → {"kind", "rel", "t0", "frac"}
        self._threads = {}             # id úlohy → vlákno
        self.help = "busy"             # volba workeru podle poslední odpovědi Manageru (pro okno Windows workeru)
        self.help_paused = False
        self.pending_help = None       # změna volby z okna workeru, dokud ji Manager nepotvrdí
        self.pending_help_paused = None
        self._avx = None               # má procesor AVX-512? (zjistí se při prvním dotazu)
        self._thread = None
        self._wake = threading.Event()
        self._no_endpoint_until = 0.0
        self.done_count = 0

    def start(self):
        if self._thread is not None and self._thread.is_alive():
            return
        self.running = True
        if self.hand is not None:
            self.hand.stop = False
        self._thread = threading.Thread(target=self._loop, name="hb-service-tasks", daemon=True)
        self._thread.start()

    @property
    def current(self):
        """Id jedné z běžících úloh (None = nic nedělá)."""
        with self._lock:
            return next(iter(self._tasks), None)

    def active(self) -> list:
        """Právě běžící úlohy pro okno workeru: [{"id", "kind", "rel", "sec", "frac"}]."""
        now = time.monotonic()
        with self._lock:
            return [{"id": i, "kind": t["kind"], "rel": t["rel"], "sec": now - t["t0"], "frac": t["frac"]}
                    for i, t in self._tasks.items()]

    def stop(self, wait_s: float = 0.0) -> bool:
        """Zastaví vlákna. Běžící úlohy se vrátí Manageru (nástroj se ukončí, složka svc_ v Temp se smaže).
        wait_s > 0: počká na to nejvýš wait_s s – před ukončením procesu workeru (aktualizace Windows workeru:
        po os._exit by nástroj bez Job Objectu běžel dál a Temp zůstal neuklizený – AUD-2.5b, 2.16.0-dev.17).
        Vrátí True, když už žádná úloha neběží."""
        self.running = False
        if self.hand is not None:
            self.hand.stop = True
        self._wake.set()
        t_end = time.monotonic() + max(0.0, wait_s)
        with self._lock:
            ths = [self._thread, *self._threads.values()]
        for t in ths:
            if t is not None and t is not threading.current_thread() and time.monotonic() < t_end:
                t.join(max(0.0, t_end - time.monotonic()))
        return self.current is None

    def wake(self):
        self._wake.set()

    def _loop(self):
        poll_s = 3.0
        while self.running:
            if self._wake.wait(poll_s):
                time.sleep(0.2)                              # skončila úloha – hned si říct o další (víc konců = jeden dotaz)
            self._wake.clear()
            if not self.running:
                return
            try:
                poll_s = self._poll_once()
            except Exception:
                poll_s = 10.0

    def _poll_once(self) -> float:
        if time.time() < self._no_endpoint_until:
            return 30.0
        st = self.state_fn() or {}
        srv = str(self.server_url_fn() or "").rstrip("/")
        if not st.get("ok") or not srv:
            return 5.0
        params = {"worker_name": self.worker_name_fn(), "version": st.get("version") or "", "proto": SVC_PROTO,
                  "busy": "1" if st.get("busy") else "0", "direct": "1" if st.get("direct") else "0",
                  "hb": st.get("hb") or "", "night": "1" if st.get("night") else "0",
                  # náhledy jen s FFmpeg (sada nástrojů) – worker bez něj dostane jen skeny (2.16.0-dev.7)
                  "kinds": ",".join(k for k in SVC_KINDS if k not in ("frames", "bench", "grain", "roles", "try") or st.get("ffmpeg_bin"))}
        with self._lock:
            ids = sorted(self._tasks)
        params["slots"] = svc_slots(st.get("cpus"), len(ids), free_ram_gb())
        params["running"] = ",".join(str(i) for i in ids)
        if self._avx is None:
            self._avx = cpu_has_avx512()
        params["avx"] = "1" if self._avx else "0"                         # test rychlosti umí i AVX-512 a grafiku (2.20.0-dev.9)
        if self.hand is not None:
            params.update(self.hand.params(st))
        if self.pending_help is not None:
            params["help"] = self.pending_help
        if self.pending_help_paused is not None:
            params["help_paused"] = "1" if self.pending_help_paused else "0"
        r = self.api_fn("GET", f"{srv}/api/jobs/svc/next", params=params, timeout=10, retries=1)
        if r.status_code == 404:
            self._no_endpoint_until = time.time() + 600      # starší Manager servisní úlohy nezná
            return 30.0
        if r.status_code != 200:
            return 10.0
        d = r.json() or {}
        if self.on_reply_fn is not None:
            try:
                self.on_reply_fn(d)
            except Exception:
                pass
        h = str(d.get("help") or "busy")
        hp = bool(d.get("help_paused"))
        if self.pending_help is not None and h == self.pending_help:
            self.pending_help = None
        if self.pending_help_paused is not None and hp == self.pending_help_paused:
            self.pending_help_paused = None
        self.help, self.help_paused = h, hp
        if self.hand is not None and d.get("hand"):
            self.hand.order(d["hand"])
        tasks = d.get("tasks") if isinstance(d.get("tasks"), list) else [d.get("task")]    # Manager ≤ 2.16.0-dev.18: jen "task"
        for task in tasks:
            if isinstance(task, dict) and str(task.get("id") or "").isdigit():
                self._start_task(task, st, srv)
        try:
            return max(1.0, min(60.0, float(d.get("poll_s") or 3)))
        except (TypeError, ValueError):
            return 3.0

    def _start_task(self, task: dict, st: dict, srv: str):
        """Úloha ve vlastním vlákně; zapíše se hned, aby ji další dotaz už uvedl mezi běžícími."""
        tid = int(task["id"])
        with self._lock:
            if tid in self._tasks:
                return
            self._tasks[tid] = {"kind": str(task.get("kind") or ""), "rel": str(task.get("rel") or ""),
                                "t0": time.monotonic(), "frac": 0.0}

        def _go():
            try:
                self._run(task, st, srv)
            finally:
                with self._lock:
                    self._tasks.pop(tid, None)
                    self._threads.pop(tid, None)
                self._wake.set()
        th = threading.Thread(target=_go, name=f"svc-task-{tid}", daemon=True)
        with self._lock:
            self._threads[tid] = th
        th.start()

    def _post(self, srv, path, payload, timeout=10):
        try:
            return self.api_fn("POST", f"{srv}{path}", json=payload, timeout=timeout, retries=2)
        except Exception:
            return None

    def _run(self, task: dict, st: dict, srv: str):
        tid = int(task.get("id"))
        wname = self.worker_name_fn()
        if not svc_task_args_ok(task):
            self._post(srv, f"/api/jobs/svc/{tid}/result", {"worker_name": wname, "ok": False, "error": "bad_task"})
            return
        bench = task.get("kind") == "bench"
        src = "" if bench else svc_resolve_source(st.get("inputs") or "", task.get("rel"))
        if not src and not bench:
            self._post(srv, f"/api/jobs/svc/{tid}/result", {"worker_name": wname, "ok": False, "error": "no_access"})
            return
        tkey = f"svc-{tid}"
        tools = {}
        if self.tools_acquire_fn is not None:
            try:
                tools = self.tools_acquire_fn(tkey) or {}
            except Exception:
                tools = {}
        hb_bin = tools.get("hbcli") or st.get("hb_bin") or ""
        dname = f"{SVC_DIR_PREFIX}{tid}"
        wdir = os.path.join(self.temp_dir_fn(), dname)
        with _svc_live_lock:
            _svc_live_dirs.add(dname)
        frac = [0.0]
        cancel = [False]
        yielded = [False]
        hb_stop = threading.Event()
        yield_on_busy = bool(task.get("yield_on_busy"))

        def _heartbeat():
            while not hb_stop.wait(SVC_PROGRESS_S):
                r = self._post(srv, f"/api/jobs/svc/{tid}/progress", {"worker_name": wname, "frac": round(frac[0], 3)}, timeout=5)
                try:
                    if r is not None and r.status_code == 200 and (r.json() or {}).get("cancel"):
                        cancel[0] = True
                except Exception:
                    pass

        def _should_stop():
            if cancel[0]:
                return True
            if not self.running:
                yielded[0] = True
                return True
            try:
                stt = self.state_fn() or {}
            except Exception:
                stt = {}
            # aktualizace / ukončení workeru, nebo (volba „jen když nepřevádí“) začal převod → úlohu vrátit
            if not stt.get("ok", True) or (yield_on_busy and stt.get("busy")):
                yielded[0] = True
                return True
            return False

        def _on_frac(v):
            frac[0] = v
            with self._lock:
                if tid in self._tasks:
                    self._tasks[tid]["frac"] = v

        hb_thr = threading.Thread(target=_heartbeat, name="svc-heartbeat", daemon=True)
        hb_thr.start()
        t0 = time.monotonic()
        try:
            os.makedirs(wdir, exist_ok=True)
            view = src
            if self.source_view_fn is not None and not bench:
                try:
                    view = self.source_view_fn(src, wdir) or src
                except Exception:
                    view = src
            tools_all = dict(tools or {})
            if not tools_all.get("ffmpeg"):
                tools_all["ffmpeg"] = st.get("ffmpeg_bin") or ""
            data = svc_execute(task, hb_bin, view, wdir, _should_stop, _on_frac, st.get("cpus"), tools=tools_all,
                               orig_src=src)
            hb_stop.set()
            if cancel[0]:
                pass                                          # Manager úlohu zrušil / vrátil – nic neposílat
            elif yielded[0]:
                self._post(srv, f"/api/jobs/svc/{tid}/result", {"worker_name": wname, "ok": False, "returned": True,
                                                                "error": "yield"})
            else:
                self._post(srv, f"/api/jobs/svc/{tid}/result", {"worker_name": wname, "ok": True, "data": data},
                           timeout=30)
                self.done_count += 1
                sec = f"{time.monotonic() - t0:.1f}"
                self.log_fn(T({"frames": "w_svc_frames_done", "bench": "w_svc_bench_done", "grain": "w_svc_grain_done", "roles": "w_svc_roles_done", "try": "w_svc_try_done", "clip": "w_svc_clip_done"}.get(task.get("kind"), "w_svc_done"), task.get("rel") or "?",
                              sec.replace(".", ",") if WORKER_LANG == "cs" else sec))
        except Exception as e:
            hb_stop.set()
            self._post(srv, f"/api/jobs/svc/{tid}/result", {"worker_name": wname, "ok": False, "error": str(e)[:200]})
        finally:
            hb_stop.set()
            if self.tools_release_fn is not None:
                try:
                    self.tools_release_fn(tkey)
                except Exception:
                    pass
            shutil.rmtree(wdir, ignore_errors=True)          # jen naše složka v Temp (zrcadlo = odkazy, zdroj se nemění)
            with _svc_live_lock:
                _svc_live_dirs.discard(dname)
