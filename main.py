# ==============================================================================
# HB CLUSTER MANAGER - FASTAPI SERVER & ENDPOINTS (main.py)
# ==============================================================================

from fastapi import FastAPI, Request, HTTPException, UploadFile, File
from fastapi.encoders import jsonable_encoder
from fastapi.responses import FileResponse, HTMLResponse, Response, StreamingResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from contextlib import contextmanager, asynccontextmanager
from collections import OrderedDict
import bisect
import os
import re
import errno
import sys
import time
import json
import copy
import hashlib
import secrets
import zipfile
import tempfile
import datetime
import threading
import urllib.parse
import ipaddress
import mimetypes
from html import escape as html_escape
from typing import Optional, List, Dict, Union
import anyio
from sqlalchemy import or_
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import defer

import models
from database import SessionLocal, DATA_DIR, DATA_DIR_PERSISTENT, set_tx_immediate, after_tx, SELFTEST
import manager_core as mc
import package_layout as pkg  # jediný seznam souborů Windows balíčku (workers/package_layout.py)
import hb_encoders as hbe      # katalog video kodérů HandBrake (workers/hb_encoders.py, 2.14)
import security as sec       # volitelné přihlášení do webu (Nastavení → Zabezpečení)
import hosts                 # názvy, pod kterými se web otevře bez hesla (2.20.0-dev.23; soubor je společný s TrackForge)
import prep                  # záložka Nové úlohy – načtení zdrojů z Inputs a sken HandBrake (2.16, BETA)
import job_editor as je      # Nové úlohy: presety, editor úlohy, do fronty, úprava čekající úlohy (2.16.0-dev.3)
import prep_rules           # Nové úlohy: pravidla stop a šablony názvů výstupu (2.16.0-dev.4)
import addons as ad         # doplňky HB Clusteru (úloha → preset → Nastavení) a odchylky od Nastavení (2.16.0-dev.14)
import service_tasks as svc  # servisní úlohy – sken Nových úloh na workerech (2.16.0-dev.6)
import prep_frames           # Nové úlohy: náhledy (seznam titulů a editor), servisní úloha „frames“ (2.16.0-dev.7)
import prep_grain            # Příprava: preset podle změřeného zrna (2.20.0-dev.1)
import prep_roles            # Příprava: komentář a zvukový popis podle zvuku (2.20.0-dev.3)
import size_test             # velikost souboru podle ukázek (2.20.0-dev.16)
import smart_queue as sq     # chytrá fronta: plán, rozdělování podle plánu, Zařazení ve frontě (2.19.0-dev.3)
import wake                  # tlačítko Probudit u workeru, Wake-on-LAN (2.19.0-dev.4)
import worker_tune as tune   # krátký test rychlosti a doporučené nastavení workeru (2.19.0-dev.6)
import handover              # hotové filmy z plného workeru převezme jiný (2.20.0-dev.8)
import web_assets as web     # stránka a skripty webu: přeložené předem, s otiskem v adrese (2.20.0-dev.18)

mc.MANAGER_HB_VERSION_FN = prep.hb_version_nowait     # verze HandBrakeCLI Manageru pro úlohy z HandBrake 1.12 (2.17.0-dev.1)

VERSION = getattr(mc, "APP_VERSION", mc.FALLBACK_VERSION)
_enable_docs = str(os.getenv("HB_ENABLE_DOCS", "")).strip().lower() in ("1", "true", "yes")


WEB_THREADS = 64                     # vlákna pro požadavky (výchozí anyio 40) – workery jich smějí mít nejvýš WORKER_INFLIGHT_MAX


@asynccontextmanager
async def _app_lifespan(app: FastAPI):
    try:
        anyio.to_thread.current_default_thread_limiter().total_tokens = WEB_THREADS
    except Exception:
        pass
    mc.async_console_logging()          # výpis do logu kontejneru přes frontu (2.17.0-dev.3)
    await anyio.to_thread.run_sync(startup_event)
    try:
        yield
    finally:
        await anyio.to_thread.run_sync(shutdown_event)


fastapi_app = FastAPI(
    title="HB Cluster Manager",
    version=VERSION,
    docs_url="/docs" if _enable_docs else None,
    redoc_url="/redoc" if _enable_docs else None,
    openapi_url="/openapi.json" if _enable_docs else None,
    lifespan=_app_lifespan,
)

# /static/* = loga a ikony (hbc-gradient.svg, hbm-gradient.svg, hbm.ico, hbw.ico, favicon.ico), knihovny a písmo webu
# (static/vendor). Písmo .woff2 (2.16.0-dev.8): Python 3.11 v obrazu Debianu typ nezná – bez toho by šlo jako text/plain.
mimetypes.add_type("font/woff2", ".woff2")


def _web_script(request: Request):
    """Skript webu z paměti, už zkomprimovaný (web_assets.py, 2.20.0-dev.18)."""
    x = web.script(request.url.path, "gzip" in (request.headers.get("accept-encoding") or "").lower())
    if x is None:
        raise HTTPException(status_code=404, detail="not found")
    return Response(content=x[0], media_type="application/javascript", headers={"Vary": "Accept-Encoding", **({"Content-Encoding": "gzip"} if x[1] else {})})


fastapi_app.add_api_route("/static/vendor/hb-render.js", _web_script, methods=["GET"])      # před /static, jinak by ho poslalo StaticFiles
if os.path.isdir(mc.STATIC_DIR):
    fastapi_app.mount("/static", StaticFiles(directory=mc.STATIC_DIR), name="static")


# D1: komprese (gzip) jen pro web a JSON API – stav fronty má u tisíce úloh přes 1 MB. Nikdy ne pro relay (filmy),
# binárky, balíčky (.zip) ani OTA soubory: komprimovat 30GB proud za běhu by zbytečně zatěžovalo CPU.
from starlette.middleware.gzip import GZipMiddleware
from starlette.requests import ClientDisconnect

GZIP_EXACT = {"/", "/app.js", "/locales.js", "/login", "/api/locales"}
GZIP_PREFIX = ("/api/v2/", "/static/vendor/")
GZIP_SKIP_PREFIX = ("/api/v2/workers/package/", "/api/v2/toolset/upload", "/api/v2/backups/", "/api/v2/prep/frames/",
                    "/static/vendor/fonts/")   # písmo .woff2 je už komprimované (2.16.0-dev.8)


def gzip_allowed(path: str) -> bool:
    p = path or "/"
    if p.startswith(GZIP_SKIP_PREFIX):
        return False
    return p in GZIP_EXACT or p.startswith(GZIP_PREFIX)


class SelectiveGZipMiddleware:
    def __init__(self, app):
        self.app = app
        self.gz = GZipMiddleware(app, minimum_size=1024, compresslevel=5)

    async def __call__(self, scope, receive, send):
        if scope.get("type") == "http" and gzip_allowed(scope.get("path") or "/"):
            await self.gz(scope, receive, send)
        else:
            await self.app(scope, receive, send)


@fastapi_app.middleware("http")
async def add_nocache_headers_middleware(request: Request, call_next):
    response = await call_next(request)
    p = request.url.path or ""
    if response.status_code == 200 and web.is_current(p, request.query_params.get("v")):
        response.headers["Cache-Control"] = web.KEEP           # otisk obsahu v adrese: prohlížeč už soubor znovu nestahuje (2.20.0-dev.18)
    elif p in ("/", "/app.js", "/locales.js", "/favicon.ico") or p.startswith("/static/"):
        response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
        response.headers["Pragma"] = "no-cache"
        response.headers["Expires"] = "0"
    # Bezpečnostní HTTP hlavičky (ochrana proti clickjackingu, MIME sniffingu, úniku Referer a XSS)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    if p == "/login":
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data:; font-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; "
            "base-uri 'self'; form-action 'self'"
        )
    elif not p.startswith("/api/"):
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self' 'unsafe-inline' 'unsafe-eval'; style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data: blob:; font-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; "
            "base-uri 'self'; form-action 'self'"
        )
    try:
        if sec.is_https(request, SEC):
            response.headers.setdefault("Strict-Transport-Security", "max-age=31536000")   # bez includeSubDomains: jiné služby na doméně nemusí mít HTTPS
    except Exception:
        pass
    return response


def _is_sqlite_lock_error(exc: Exception) -> bool:
    s = str(exc or "").lower()
    return "database is locked" in s or "database table is locked" in s or "sqlite_busy" in s


@contextmanager
def db_scope(commit: bool = False, immediate: Optional[bool] = None):
    use_imm = bool(commit) if immediate is None else bool(immediate)
    prev_imm = set_tx_immediate(use_imm)
    db = SessionLocal()
    try:
        yield db
        if commit:
            try:
                db.commit()
            except OperationalError as oe:
                # S8 (2.16.0-dev.16, AUD-1.4): neúspěšný zápis nejde zopakovat – po chybě commitu SQLAlchemy vyžaduje
                # rollback a změny sezení se tím zahodí (dřívější „4 pokusy“ skončily hned PendingRollbackError a HTTP
                # 500). Zamčená databáze = čisté odvolání a 503 (worker i web to zkusí znovu), ne pád s 500.
                # Zápisové sezení začíná BEGIN IMMEDIATE (zámek už při začátku, čekání až 30 s), takže je to vzácné.
                if _is_sqlite_lock_error(oe):
                    try:
                        db.rollback()
                    except Exception:
                        pass
                    _note_db_busy()
                    raise HTTPException(status_code=503, detail="database_busy")
                raise
    except HTTPException:
        try:
            db.rollback()
        except Exception:
            pass
        raise
    except Exception as e:
        try:
            db.rollback()
        except Exception:
            pass
        if isinstance(e, OperationalError) and _is_sqlite_lock_error(e):
            # zámek databáze ani po 30 s (zápis visí – disk nestíhá): čisté 503, worker i web to zkusí znovu; do logu
            # jeden krátký řádek za minutu (dřív víceřádkový výpis SQLAlchemy u každého požadavku, bod 8.56)
            _note_db_busy()
            raise HTTPException(status_code=503, detail="database_busy")
        mc.logger.error(f"DB scope error: {e}")
        raise
    finally:
        db.close()
        set_tx_immediate(prev_imm)


_db_busy = {"n": 0, "logged": 0.0}
_db_busy_lock = threading.Lock()


def _note_db_busy():
    now = time.time()
    with _db_busy_lock:
        _db_busy["n"] += 1
        if now - _db_busy["logged"] < 60:
            return
        n, _db_busy["n"], _db_busy["logged"] = _db_busy["n"], 0, now
    mc.append_manager_log(mc.T("api_db_busy", n) + " " + mc.DB_WATCH.cause())


# ==============================================================================
# ZABEZPEČENÍ WEBU (krok 1): přihlášení do webového rozhraní, workerů se NETÝKÁ
# ==============================================================================
sec.TR = mc.T          # 2.16.0-dev.15 (P29): řádky SECURITY v logu v jazyce Manageru (dřív jen česky)
SEC = sec.SecurityStore(
    os.path.join(DATA_DIR, "security.json"),
    os.path.join(DATA_DIR, "reset_admin_password"),
    log=lambda m: mc.append_manager_log(m),
)
# WEB BEZ HESLA (2.20.0-dev.23): prohlížeči odpovídá jen na IP adrese, pod názvem z místní sítě a pod názvy, které uživatel povolil.
# Cizí stránka si jinak nechá přeložit své jméno na adresu v domácí síti (DNS rebinding) a prohlížeč ji pustí ke všemu, co je tu
# otevřené bez hesla. Workerů, skriptů a dashboardů se to netýká – nejsou to prohlížeče.
HOSTS = hosts.Hosts(os.path.join(DATA_DIR, "allowed_names.json"), os.environ.get("HB_ALLOWED_NAMES", ""),
                    note=lambda name, ip: mc.append_manager_log(mc.T("sec_log_name", name, ip)))
HOSTS.load()
ANY_NAME_EXACT = {"/manifest.webmanifest", "/favicon.ico"}      # jdou pod každým názvem: nic o uživateli neřeknou (a /static/)


def _read_name_page() -> str:
    try:
        with open(os.path.join(mc.APP_BASE_DIR, "name.html"), encoding="utf-8-sig") as f:
            return f.read()
    except OSError:
        return "<html><body><h2>__NAME__: unknown name</h2></body></html>"


_NAME_PAGE = _read_name_page()                                   # čte se při startu: smyčka serveru na disk nesahá


def let_in(request) -> bool:
    """S heslem: přihlášený, nebo doma, kde se heslo nechce. Pod nepovoleným názvem „doma“ neplatí a web se na heslo zeptá."""
    return bool(not SEC.enabled or SEC.session_for(request)
                or (SEC.is_home_request(request) and not HOSTS.refused(request.headers, SEC.client_ip(request))))


def sec_summary(request) -> dict:
    return {**SEC.summary(request), "names": HOSTS.view()}


_sec_reset_checked_at = [0.0]


def _sec_reset_watch_loop():
    """Soubor /data/reset_admin_password (zapomenuté heslo) – kontrola jednou za 10 s ve vlastním vlákně (2.17.0-dev.3)."""
    while not _shutdown_done.is_set():
        try:
            _sec_reset_checked_at[0] = time.time()
            if SEC.check_reset_flag():
                sync_worker_approval_with_signin("reset_admin_password")
        except Exception:
            pass
        _shutdown_done.wait(10)
WREG = sec.WorkerRegistry(os.path.join(DATA_DIR, "worker_keys.json"), log=lambda m: mc.append_manager_log(m))
# ID tohoto Manageru (posílá se v každé odpovědi; workery se na něj navážou – viz worker_core.check_manager_identity)
# Při --selftest nic nezapisujeme na disk; reálné ID se načte / vytvoří v startup_event().
MANAGER_ID = (
    "selftest"
    if SELFTEST
    else sec.load_or_create_manager_id(os.path.join(DATA_DIR, "manager_identity.json"), log=lambda m: mc.append_manager_log(m))
)
mc.MANAGER_ID = MANAGER_ID   # odpověď UDP discovery (manager_core) posílá stejné ID
# Workery navázané na JINÝ Manager (hlásí se, ale odpovědi tohoto Manageru nepřijmou): jméno → údaje pro web
_bound_elsewhere = {}
_bound_elsewhere_lock = threading.Lock()


def _note_bound_elsewhere(name: str, ip: str, version: str, their_id: str) -> None:
    now = time.time()
    k = name or ip or "?"
    with _bound_elsewhere_lock:
        prev = _bound_elsewhere.get(k)
        if len(_bound_elsewhere) > 200 and not prev:
            return
        _bound_elsewhere[k] = {"name": name or "?", "ip": ip or "", "version": version or "",
                               "first_seen": (prev or {}).get("first_seen") or now, "last_seen": now}
    if not prev:
        mc.append_manager_log(mc.T("api_worker_bound_elsewhere", name or "?", ip or "?"))


def bound_elsewhere_list(max_age_s: float = 600.0) -> list:
    """Workery navázané na jiný Manager, které se ozvaly za posledních 10 minut (pro záložku Workery)."""
    now = time.time()
    with _bound_elsewhere_lock:
        for k in [k for k, v in _bound_elsewhere.items() if now - v["last_seen"] > 3600]:
            _bound_elsewhere.pop(k, None)
        return sorted((dict(v) for v in _bound_elsewhere.values() if now - v["last_seen"] <= max_age_s),
                      key=lambda v: v["name"].lower())


# Dvě instalace workeru pod STEJNÝM jménem (dva PC se stejným názvem, nebo přeinstalace jinam, zatímco stará kopie
# běží dál): každá má vlastní klíč (X-HB-Worker-Key). Přeinstalace = klíč se změní jednou; dvě živé kopie = klíče se
# střídají (A → B → A). Manager by jinak míchal jejich údaje i úlohy pod jedním jménem bez varování.
NAME_CLASH_WINDOW_S = 180.0
NAME_CLASH_MAX_NAMES = 50     # strop varování (ochrana paměti a logu)
NAME_CLASH_MAX_KEYS = 4       # na jedno jméno si pamatovat jen nejnovější klíče
_name_keys = {}           # jméno → {"last": otisk klíče, "seen": {otisk: (čas, ip, verze)}}
_name_clash = {}          # jméno → {"name", "since", "last_seen"}
_name_clash_lock = threading.Lock()


def _note_worker_key(name: str, key: str, ip: str, version: str = "", now: float | None = None) -> None:
    if not name or not key:
        return
    now = time.time() if now is None else now
    kh = hashlib.sha256(key.encode("utf-8", "ignore")).hexdigest()[:16]
    new_clash = ""
    with _name_clash_lock:
        ent = _name_keys.get(name)
        if ent is None:
            if len(_name_keys) >= 500:
                oldest = min(_name_keys, key=lambda n: max((v[0] for v in _name_keys[n]["seen"].values()), default=0))
                _name_keys.pop(oldest, None)
            ent = _name_keys[name] = {"last": "", "seen": {}}
        seen = ent["seen"]
        for k in [k for k, v in seen.items() if now - v[0] > NAME_CLASH_WINDOW_S]:
            seen.pop(k, None)
        if ent["last"] and ent["last"] != kh and kh in seen:
            c = _name_clash.get(name)
            if c is None:
                for n in [n for n, v in _name_clash.items() if now - v["last_seen"] > NAME_CLASH_WINDOW_S]:
                    _name_clash.pop(n, None)
                if len(_name_clash) < NAME_CLASH_MAX_NAMES:
                    c = _name_clash[name] = {"name": name, "since": now}
                    new_clash = ", ".join(sorted({v[1] or "?" for v in seen.values()} | {ip or "?"}))
            if c is not None:
                c["last_seen"] = now
        seen[kh] = (now, ip or "", version or "")
        if len(seen) > NAME_CLASH_MAX_KEYS:
            for k in sorted(seen, key=lambda k: seen[k][0])[:len(seen) - NAME_CLASH_MAX_KEYS]:
                seen.pop(k, None)
        ent["last"] = kh
    if new_clash:
        mc.append_manager_log(mc.T("api_worker_name_clash", name, new_clash))


def worker_name_clashes(now: float | None = None) -> list:
    """Jména, pod kterými se v posledních 3 minutách střídají dvě různé instalace (pro záložku Workery)."""
    now = time.time() if now is None else now
    out = []
    with _name_clash_lock:
        for n in [n for n, c in _name_clash.items() if now - c["last_seen"] > NAME_CLASH_WINDOW_S]:
            _name_clash.pop(n, None)
        for n, c in _name_clash.items():
            seen = (_name_keys.get(n) or {}).get("seen") or {}
            live = sorted((v for v in seen.values() if now - v[0] <= NAME_CLASH_WINDOW_S), key=lambda v: v[1])
            out.append({"name": n, "since": c["since"], "last_seen": c["last_seen"],
                        "installs": [{"ip": v[1], "version": v[2], "last_seen": v[0]} for v in live]})
    return sorted(out, key=lambda v: v["name"].lower())


def sync_worker_approval_with_signin(reason: str = "") -> None:
    """Přihlášení do webu a schvalování workerů platí jen SPOLU (rozhodnutí autora 2026-11-19).
    Zapnuté přihlášení = zapnuté schvalování (známé workery se schválí samy), vypnuté = vypnuté.
    Volá se při startu (sjednotí starší nastavení), po zapnutí / vypnutí přihlášení a po resetu hesla souborem."""
    try:
        if SEC.enabled and not WREG.approval:
            WREG.set_approval(True)
            mc.append_manager_log(mc.T("sec_log_appr_on_login", reason or 'start'))
        elif not SEC.enabled and WREG.approval:
            WREG.set_approval(False)
            mc.append_manager_log(mc.T("sec_log_appr_off_login", reason or 'start'))
    except Exception as e:
        mc.logger.warning(f"sync_worker_approval_with_signin failed: {e}")


_xs_log_last = OrderedDict()                         # (ip, cesta) → čas posledního zápisu do logu
_xs_log_lock = threading.Lock()


def _log_cross_site_refusal(why: str, method: str, path: str, ip: str) -> None:
    """Odmítnutý požadavek z cizího webu zapsat do logu Manageru – stejný zdroj a cesta nejvýš 1× za minutu."""
    k = (ip, path)
    now = time.time()
    with _xs_log_lock:
        if now - _xs_log_last.get(k, 0) < 60:
            return
        mc._lru_set(_xs_log_last, k, now, 500)
    try:
        mc.append_manager_log(mc.T("sec_log_csrf", why, method, path, ip))
    except Exception:
        pass


def _unknown_name(path: str, name: str):
    """Prohlížeč přišel pod názvem, který nikdo nepovolil: API dostane kód, člověk stránku s vysvětlením."""
    if path.startswith("/api/"):
        return JSONResponse({"detail": "unknown_name", "name": name}, status_code=403, headers={"X-HB-Name": "unknown"})
    lang = "cs" if str(mc.AppState.ui_lang or "en").lower().startswith("cs") else "en"
    page = _themed(_NAME_PAGE.replace("__LANG__", lang)).replace("__NAME__", html_escape(name, quote=True))
    return HTMLResponse(page, status_code=403, headers={"Cache-Control": "no-store"})


@fastapi_app.middleware("http")
async def web_login_middleware(request: Request, call_next):
    # Soubor pro obnovu hesla hlídá vlákno _sec_reset_watch_loop (2.17.0-dev.3) – middleware běží ve smyčce serveru
    # a nesmí sahat na disk: zaseklý disk by zastavil celý web
    path = request.url.path or "/"
    xs_why = sec.cross_site_refusal(request.method, path, request.headers)
    if xs_why:
        _log_cross_site_refusal(xs_why, request.method, path, SEC.client_ip(request))
        return JSONResponse({"detail": "cross_site_blocked"}, status_code=403)
    public_stats = (path == "/api/stats" and request.method == "GET" and SEC.data.get("public_stats", True))
    if not SEC.enabled and not public_stats and path not in ANY_NAME_EXACT and not path.startswith("/static/"):
        name = HOSTS.refused(request.headers, SEC.client_ip(request))
        if name:
            return _unknown_name(path, name)
    w_key = request.headers.get("x-hb-worker-key") or ""
    w_name = urllib.parse.unquote(request.headers.get("x-hb-worker-name") or "")[:80]
    ua = request.headers.get("user-agent") or ""
    w_ver = ua.split("HB-Cluster-Worker/", 1)[1].split(" ")[0][:40] if "HB-Cluster-Worker/" in ua else ""
    bound_mid = (request.headers.get("x-hb-bound-manager") or "").strip()
    if bound_mid and bound_mid != MANAGER_ID:
        # worker navázaný na jiný Manager: odpověď by stejně nepřijal → nic nezpracovat (žádná úloha, žádná změna)
        _note_bound_elsewhere(w_name or (request.query_params.get("worker_name") or "")[:80], SEC.client_ip(request), w_ver, bound_mid)
        return JSONResponse({"detail": "worker_bound_elsewhere"}, status_code=409)
    if bound_mid and _bound_elsewhere:
        with _bound_elsewhere_lock:
            _bound_elsewhere.pop(w_name or "?", None)       # worker se mezitím navázal na tento Manager
    kind = sec.worker_guard_kind(path)
    request.state.is_worker_auth = False
    request.state.worker_bound_name = ""
    if WREG.approval and kind:
        # ZABEZPEČENÍ KROK 2: schvalování workerů je zapnuté
        web_ok = let_in(request)
        if kind == "package":
            dl = request.query_params.get("dl") or ""
            if not ((SEC.enabled and let_in(request)) or WREG.join_valid(dl)):
                return JSONResponse({"detail": "download_link_expired"}, status_code=403)
        elif kind == "shared" and not w_key:
            if not web_ok:                            # bez klíče workeru = webové rozhraní → nepřihlášený na přihlášení
                return JSONResponse({"detail": "auth_required"}, status_code=401)
            # akce z webového rozhraní (pauza, příjem, politika workeru, ruční nahrání nástroje)
        else:
            try:
                st = WREG.check(w_key, w_name, SEC.client_ip(request), w_ver, request.headers.get("x-hb-join-token") or "")
            except Exception:
                st = "pending"
            if st != "ok":
                return JSONResponse({"detail": "worker_" + st}, status_code=403)
            request.state.is_worker_auth = True
            request.state.worker_bound_name = WREG.bound_name_for(w_key) or w_name
            try:
                _note_worker_key(request.state.worker_bound_name, w_key, SEC.client_ip(request), w_ver)
            except Exception:
                pass
    else:
        if w_key:                                     # klíče workerů zapisovat (schvalování vypnuté = nic se nevynucuje)
            try:
                WREG.touch(w_key, w_name, SEC.client_ip(request), w_ver)
            except Exception:
                pass
            request.state.is_worker_auth = True
            # S2 (2.16.0-dev.16, AUD-1.3): bez schvalování platí jméno, pod kterým se worker právě ohlásil. Jméno svázané
            # s klíčem z doby zapnutého schvalování (bound_name) by po přejmenování workeru blokovalo jeho politiku,
            # pozastavení vlastních úloh z okna workeru i stahování přes relay (403) a servisní úlohy by šly pod staré jméno.
            request.state.worker_bound_name = w_name
            if kind and len(w_key) >= 32:             # jen provoz workeru se skutečným klíčem (ne web, ne cizí pokusy)
                try:
                    _note_worker_key(request.state.worker_bound_name, w_key, SEC.client_ip(request), w_ver)
                except Exception:
                    pass
        if kind == "package" and SEC.enabled and not let_in(request) and not WREG.join_valid(request.query_params.get("dl") or ""):
            # se zapnutým přihlášením do webu: balíček (obsahuje SMB údaje) jen přihlášeným nebo přes odkaz z průvodce
            return JSONResponse({"detail": "download_link_expired"}, status_code=403)
    if SEC.enabled and not public_stats and not sec.is_public_path(path) and not let_in(request):
        if path.startswith("/api/"):
            return JSONResponse({"detail": "auth_required"}, status_code=401)
        nxt = path + (("?" + request.url.query) if request.url.query else "")
        return RedirectResponse("/login?next=" + urllib.parse.quote(nxt, safe=""), status_code=302)
    return await call_next(request)


# S2 (2.16.0-dev.16, AUD-1.2): se zapnutým schvalováním mluví ověřený worker jen za sebe. Middleware ověří klíč a jméno
# v hlavičce, jméno v těle nebo v adrese požadavku (ping, jobs/next, hlášení úloh, relay) ale dřív nikdo nekontroloval –
# schválený worker tak mohl poslat jméno jiného workeru (Linux worker dostal SMB heslo Windows workeru, vracel cizí
# rozpracované úlohy do fronty, nahrál výsledek k cizí úloze). Bez schvalování se nic nekontroluje (beze změny, bez tokenů).
_foreign_name_logged = OrderedDict()                 # (svázané jméno, cizí jméno) → čas posledního zápisu do logu
_foreign_name_lock = threading.Lock()


def _guard_worker_name(request: Request, *names) -> None:
    """Jméno workeru z těla / adresy požadavku musí být jméno svázané s jeho klíčem (jen se zapnutým schvalováním)."""
    if not (WREG.approval and getattr(request.state, "is_worker_auth", False)):
        return
    bound = str(getattr(request.state, "worker_bound_name", "") or "").strip()[:80]
    for n in names:
        n = str(n or "").strip()[:80]
        if n and n != bound:
            now = time.time()
            k = (bound, n)
            with _foreign_name_lock:
                do_log = now - _foreign_name_logged.get(k, 0) > 600
                if do_log:
                    mc._lru_set(_foreign_name_logged, k, now, 200)
            if do_log:
                try:
                    mc.append_manager_log(mc.T("sec_log_wk_foreign_name", bound or "?", n, request.url.path, SEC.client_ip(request)))
                except Exception:
                    pass
            raise HTTPException(status_code=403, detail="worker_name_mismatch")


def _set_session_cookie(resp, request: Request, token: str, remember: bool):
    resp.set_cookie(
        sec.SESSION_COOKIE, token,
        max_age=sec.REMEMBER_SEC if remember else None,
        httponly=True, samesite="lax", secure=sec.is_https(request, SEC), path="/",
    )


def _themed(html: str) -> str:
    """Vloží do stránky barevné téma (2.19.0-dev.2) a šířku (2.20.0-dev.20) z Nastavení, ať se nezobrazí nejdřív v jiné podobě."""
    t = mc.ui_theme()
    return html.replace("__THEME__", t, 1).replace("__THEME_BAR__", mc.UI_THEMES[t], 1).replace("__WIDTH__", mc.get_effective_ui_prefs()["page_width"], 1)


@fastapi_app.get("/login", response_class=HTMLResponse)
def serve_login_page(request: Request):
    if let_in(request):
        return RedirectResponse("/", status_code=302)
    fp = os.path.join(mc.APP_BASE_DIR, "login.html")
    try:
        with open(fp, "r", encoding="utf-8-sig") as f:
            html = f.read()
    except Exception:
        html = "<html><body><h2>login.html not found</h2></body></html>"
    lang = "cs" if str(mc.AppState.ui_lang or "en").lower().startswith("cs") else "en"
    return HTMLResponse(_themed(html.replace("__LANG__", lang)), headers={"Cache-Control": "no-store"})


class AuthLoginData(BaseModel):
    password: str = ""
    remember: bool = True


@fastapi_app.post("/api/auth/login")
def api_auth_login(data: AuthLoginData, request: Request):
    ip = SEC.client_ip(request)
    if not SEC.enabled:
        return {"ok": True, "enabled": False}
    wait = SEC.locked_for(ip)
    if wait > 0:
        return JSONResponse({"detail": "too_many_attempts", "retry_after": wait}, status_code=429)
    if not SEC.check_password(data.password):
        step = SEC.register_fail(ip)
        if step:
            return JSONResponse({"detail": "too_many_attempts", "retry_after": step}, status_code=429)
        return JSONResponse({"detail": "bad_password"}, status_code=401)
    SEC.register_success(ip)
    tok = SEC.create_session(request, data.remember)
    mc.append_manager_log(mc.T("sec_log_login_rem" if data.remember else "sec_log_login", ip))
    resp = JSONResponse({"ok": True})
    _set_session_cookie(resp, request, tok, data.remember)
    return resp


@fastapi_app.post("/api/auth/logout")
def api_auth_logout(request: Request):
    SEC.drop_session_token(request.cookies.get(sec.SESSION_COOKIE) or "")
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(sec.SESSION_COOKIE, path="/")
    return resp


@fastapi_app.get("/api/auth/status")
def api_auth_status(request: Request):
    return {
        "passkeys": sec.passkey_count_for(SEC, request) if (SEC.enabled and sec.passkeys_usable(request, SEC)) else 0,
        "enabled": SEC.enabled,
        "authorized": let_in(request),
        "session": bool(SEC.session_for(request)) if SEC.enabled else False,
        "home": (let_in(request) and SEC.is_home_request(request)) if SEC.enabled else False,
    }


class PasskeyVerifyData(BaseModel):
    challenge_id: str = ""
    credential: dict = {}
    name: str = ""
    remember: bool = True


_pk_opt_hits = {}
_pk_opt_lock = threading.Lock()


@fastapi_app.post("/api/auth/passkey/options")
def api_auth_passkey_options(request: Request):
    if not (SEC.enabled and sec.passkeys_usable(request, SEC)):
        raise HTTPException(status_code=404, detail="passkeys_unavailable")
    ip = SEC.client_ip(request)
    wait = SEC.locked_for(ip)
    if wait > 0:
        return JSONResponse({"detail": "too_many_attempts", "retry_after": wait}, status_code=429)
    now_t = time.time()
    with _pk_opt_lock:
        if len(_pk_opt_hits) > 1024:
            _pk_opt_hits.clear()
        arr = [t for t in _pk_opt_hits.get(ip, []) if now_t - t < 60.0]
        if len(arr) >= 20:
            return JSONResponse({"detail": "too_many_attempts", "retry_after": 60}, status_code=429)
        arr.append(now_t)
        _pk_opt_hits[ip] = arr
    try:
        return sec.passkey_auth_options(SEC, request)
    except ValueError:
        raise HTTPException(status_code=404, detail="no_passkeys")


@fastapi_app.post("/api/auth/passkey/verify")
def api_auth_passkey_verify(data: PasskeyVerifyData, request: Request):
    if not (SEC.enabled and sec.passkeys_usable(request, SEC)):
        raise HTTPException(status_code=404, detail="passkeys_unavailable")
    ip = SEC.client_ip(request)
    wait = SEC.locked_for(ip)
    if wait > 0:
        return JSONResponse({"detail": "too_many_attempts", "retry_after": wait}, status_code=429)
    if not sec.passkey_auth_verify(SEC, request, data.challenge_id, data.credential):
        step = SEC.register_fail(ip)
        if step:
            return JSONResponse({"detail": "too_many_attempts", "retry_after": step}, status_code=429)
        return JSONResponse({"detail": "passkey_failed"}, status_code=401)
    SEC.register_success(ip)
    tok = SEC.create_session(request, data.remember)
    mc.append_manager_log(mc.T("sec_log_login_pk", ip))
    resp = JSONResponse({"ok": True})
    _set_session_cookie(resp, request, tok, data.remember)
    return resp


@fastapi_app.get("/api/v2/security/passkeys")
def api_security_passkeys(request: Request):
    rp, _ = sec.request_rp(request, SEC)
    return {"ok": True, "usable": bool(SEC.enabled and sec.passkeys_usable(request, SEC)), "https": sec.is_https(request, SEC),
            "lib": sec.passkeys_lib_ok(), "rp_id": rp, "items": sec.passkey_list(SEC, request)}


@fastapi_app.post("/api/v2/security/passkeys/register/options")
def api_security_passkey_reg_options(request: Request):
    if not (SEC.enabled and sec.passkeys_usable(request, SEC)):
        raise HTTPException(status_code=409, detail="passkeys_unavailable")
    return sec.passkey_register_options(SEC, request)


@fastapi_app.post("/api/v2/security/passkeys/register/verify")
def api_security_passkey_reg_verify(data: PasskeyVerifyData, request: Request):
    if not (SEC.enabled and sec.passkeys_usable(request, SEC)):
        raise HTTPException(status_code=409, detail="passkeys_unavailable")
    try:
        sec.passkey_register_verify(SEC, request, data.challenge_id, data.credential, data.name)
    except Exception as e:
        mc.append_manager_log(mc.T("sec_log_pk_save_err", str(e)[:160]))
        raise HTTPException(status_code=400, detail="passkey_register_failed")
    mc.append_manager_log(mc.T("sec_log_pk_added", (data.name or 'Passkey')[:60], SEC.client_ip(request)))
    return {"ok": True, "items": sec.passkey_list(SEC, request)}


@fastapi_app.delete("/api/v2/security/passkeys/{pid}")
def api_security_passkey_delete(pid: str, request: Request):
    ok = sec.passkey_delete(SEC, pid)
    return {"ok": ok, "items": sec.passkey_list(SEC, request)}


class SecurityEnableData(BaseModel):
    password: str = ""
    remember: bool = True


class SecurityPasswordData(BaseModel):
    current: str = ""
    new: str = ""
    logout_others: bool = True


class SecurityDisableData(BaseModel):
    password: str = ""


class SecurityNetworkData(BaseModel):
    home_bypass: Optional[bool] = None
    home_networks: Optional[List[str]] = None
    behind_proxy: Optional[bool] = None
    trusted_proxies: Optional[List[str]] = None
    trust_cf_header: Optional[bool] = None
    public_stats: Optional[bool] = None


@fastapi_app.post("/api/v2/security/enable")
def api_security_enable(data: SecurityEnableData, request: Request):
    if SEC.enabled:
        raise HTTPException(status_code=409, detail="already_enabled")
    if len(data.password or "") < sec.MIN_PASSWORD_LEN:
        raise HTTPException(status_code=400, detail="password_too_short")
    SEC.enable(data.password)
    tok = SEC.create_session(request, data.remember)   # kdo zapíná, zůstane přihlášený
    mc.append_manager_log(mc.T("sec_log_login_on", SEC.client_ip(request)))
    # s přihlášením se zapne i schvalování workerů; 15 minut se nové workery schvalují samy,
    # aby se stihly ohlásit ty, které se právě aktualizují nebo ještě neposlaly svůj klíč
    sync_worker_approval_with_signin("enable")
    WREG.start_auto_window()
    mc.append_manager_log(mc.T("sec_log_auto15_login"))
    resp = JSONResponse({"ok": True, "security": {**sec_summary(request), "workers": WREG.summary()}})
    _set_session_cookie(resp, request, tok, data.remember)
    return resp


@fastapi_app.post("/api/v2/security/disable")
def api_security_disable(data: SecurityDisableData, request: Request):
    ip = SEC.client_ip(request)
    if SEC.enabled:
        wait = SEC.locked_for(ip)
        if wait > 0:
            return JSONResponse({"detail": "too_many_attempts", "retry_after": wait}, status_code=429)
        if not SEC.check_password(data.password):
            step = SEC.register_fail(ip)
            if step:
                return JSONResponse({"detail": "too_many_attempts", "retry_after": step}, status_code=429)
            raise HTTPException(status_code=403, detail="bad_password")
        SEC.register_success(ip)
    SEC.disable()
    mc.append_manager_log(mc.T("sec_log_login_off", ip))
    sync_worker_approval_with_signin("disable")
    resp = JSONResponse({"ok": True, "security": {**sec_summary(request), "workers": WREG.summary()}})
    resp.delete_cookie(sec.SESSION_COOKIE, path="/")
    return resp


@fastapi_app.post("/api/v2/security/password")
def api_security_password(data: SecurityPasswordData, request: Request):
    if not SEC.enabled:
        raise HTTPException(status_code=409, detail="not_enabled")
    ip = SEC.client_ip(request)
    wait = SEC.locked_for(ip)
    if wait > 0:
        return JSONResponse({"detail": "too_many_attempts", "retry_after": wait}, status_code=429)
    if not SEC.check_password(data.current):
        SEC.register_fail(ip)
        raise HTTPException(status_code=403, detail="bad_password")
    if len(data.new or "") < sec.MIN_PASSWORD_LEN:
        raise HTTPException(status_code=400, detail="password_too_short")
    SEC.set_password(data.new, request, data.logout_others)
    mc.append_manager_log(mc.T("sec_log_pw_changed_out" if data.logout_others else "sec_log_pw_changed", ip))
    return {"ok": True, "security": sec_summary(request)}


@fastapi_app.post("/api/v2/security/network")
def api_security_network(data: SecurityNetworkData, request: Request):
    SEC.set_network_options(
        data.home_bypass, data.home_networks, data.behind_proxy,
        data.trusted_proxies, data.public_stats, data.trust_cf_header,
    )
    return {"ok": True, "security": sec_summary(request)}


class SecurityNameData(BaseModel):
    action: str = ""
    name: str = ""


@fastapi_app.post("/api/v2/security/names")
def api_security_names(data: SecurityNameData, request: Request):
    """Názvy, pod kterými se web otevře bez hesla: allow | drop | dismiss (čekající název se přestane nabízet). Sem se dostane jen požadavek
    z povolené adresy (nebo přihlášený), cizí stránka si tedy vlastní jméno povolit nemůže."""
    ip = SEC.client_ip(request)
    if data.action == "allow":
        name = HOSTS.allow(data.name)
        if not name:
            raise HTTPException(status_code=400, detail="bad_name")
        mc.append_manager_log(mc.T("sec_log_name_on", name, ip))
    elif data.action == "drop":
        HOSTS.drop(data.name)
        mc.append_manager_log(mc.T("sec_log_name_off", data.name[:100], ip))
    elif data.action == "dismiss":
        HOSTS.dismiss(data.name)
    else:
        raise HTTPException(status_code=400, detail="unknown_action")
    return {"ok": True, "security": sec_summary(request)}


@fastapi_app.get("/api/v2/security/devices")
def api_security_devices(request: Request):
    return {"ok": True, "devices": SEC.devices(request)}


@fastapi_app.delete("/api/v2/security/devices/{dev_id}")
def api_security_device_delete(dev_id: str):
    return {"ok": SEC.drop_device(dev_id)}


class WorkerApprovalData(BaseModel):
    enabled: bool = False


class JoinTokenData(BaseModel):
    join: bool = True


@fastapi_app.post("/api/v2/security/workers/auto")
def api_security_worker_auto(data: WorkerApprovalData):
    if data.enabled:
        WREG.start_auto_window()
        mc.append_manager_log(mc.T("sec_log_auto15"))
    else:
        WREG.stop_auto_window()
    return {"ok": True, "workers": WREG.summary()}


@fastapi_app.post("/api/v2/security/workers/{rec_id}/{action}")
def api_security_worker_action(rec_id: str, action: str):
    if action not in ("approve", "reject", "ignore", "remove"):
        raise HTTPException(status_code=400, detail="bad_action")
    res = WREG.act(rec_id, action)
    return {**res, "workers": WREG.summary()}


@fastapi_app.post("/api/v2/security/join_token")
def api_security_join_token(data: JoinTokenData):
    return {"ok": True, **WREG.new_join_token(data.join)}


@fastapi_app.post("/api/v2/security/devices/logout_others")
def api_security_logout_others(request: Request):
    return {"ok": True, "removed": SEC.drop_other_devices(request)}


@fastapi_app.middleware("http")
async def disable_api_keepalive(request: Request, call_next):
    resp = await call_next(request)
    resp.headers["X-HB-Manager-Id"] = MANAGER_ID       # workery podle něj poznají „svůj“ Manager
    path = request.url.path
    if path.startswith(("/api/jobs/", "/api/workers/", "/api/update/")):
        # Workery: na jaké verzi Manager běží a jestli se právě aktualizuje – krátký výpadek pak není chyba (2.16.0-dev.26)
        resp.headers["X-HB-Manager-Version"] = mc.MANAGER_VERSION
        upd_to = mc.manager_update_to()
        if upd_to:
            resp.headers["X-HB-Manager-Update"] = upd_to
    # Webové rozhraní (/api/v2/*, /api/auth/*, /api/stats) smí používat HTTP keep-alive (méně TCP/TLS handshaků).
    # Krátké worker endpointy mimo relay drží Connection: close kvůli rychlému uvolnění socketů po restartu.
    if path.startswith(("/api/jobs/", "/api/workers/", "/api/update/")) and not path.endswith(("/relay_download", "/relay_upload", "/relay_source_info", "/hand")):
        resp.headers["Connection"] = "close"
    return resp


# ==============================================================================
# PYDANTIC SCHÉMATA POŽADAVKŮ
# ==============================================================================
class ProgressData(BaseModel):
    progress: float
    worker_name: str = "unknown"
    version: str = VERSION
    telemetry: Optional[dict] = None
    fps_current: float = 0.0
    fps_avg: float = 0.0
    speed_mbps: float = 0.0
    elapsed_sec: int = 0
    eta_sec: int = 0
    transferred_bytes: Optional[int] = None
    src_size_bytes: Optional[int] = None
    is_net_fallback: Optional[bool] = None
    net_fallback_reason: Optional[str] = None
    v_bitrate_in_kbps: Optional[int] = None
    a_bitrate_in_kbps: Optional[int] = None
    premux_applied: Optional[bool] = None
    premux_status: Optional[str] = None
    step_message: Optional[str] = None
    devs: Optional[List[dict]] = None       # odchylky od Nastavení za běhu (Pre-Mux neproběhl a proč …), worker ≥ 2.16.0-dev.14
    power_mode_override: Optional[str] = None
    custom_cores_override: Optional[List[int]] = None
    ui_lang_override: Optional[str] = None
    is_paused_override: Optional[bool] = None
    is_enabled_override: Optional[bool] = None
    log_lines: Optional[List[str]] = None
    windows_settings_state: Optional[dict] = None
    hb_task: Optional[dict] = None          # krok HandBrake {"n", "of", "kind"} (2.15.0-dev.17), starší worker nepošle
    turn: Optional[int] = None              # připravená úloha čeká, než skončí převod téhle (2.20.0-dev.21)


class PingData(BaseModel):
    worker_name: str
    version: str = VERSION
    telemetry: Optional[dict] = None
    power_mode_override: Optional[str] = None
    custom_cores_override: Optional[List[int]] = None
    ui_lang_override: Optional[str] = None
    is_enabled_override: Optional[bool] = None
    log_lines: Optional[List[str]] = None
    held_job_ids: Optional[List[int]] = None
    windows_settings_state: Optional[dict] = None
    storage_ok: Optional[bool] = None   # workery ho posílají odedávna, Manager si ho pamatuje od 2.15


class LeavingData(BaseModel):
    """Odhlášení workeru (2.16.0-dev.19): počítač se vypíná nebo usíná, worker se ukončuje, kontejner se zastavuje."""
    worker_name: str
    reason: str = "quit"                       # mc.LEAVE_REASONS
    version: Optional[str] = None
    held: Optional[List[int]] = None           # úlohy s hotovým filmem na disku workeru (nahraje ho, až se vrátí)
    log_lines: Optional[List[str]] = None


class HandshakeRequest(BaseModel):
    worker_name: str
    phase: str = "init"
    token: str = ""
    worker_saw_mgr_in: bool = False
    worker_saw_mgr_out: bool = False


class UploadSlotRequest(BaseModel):
    worker_name: str
    out_size_bytes: int = 0
    force: bool = False


class WaitingDiskReport(BaseModel):
    worker_name: str
    out_size_bytes: int = 0
    src_size_bytes: Optional[int] = None
    v_bitrate_in_kbps: Optional[int] = None
    a_bitrate_in_kbps: Optional[int] = None
    v_bitrate_out_kbps: Optional[int] = None
    a_bitrate_out_kbps: Optional[int] = None
    reason: str = ""


class CompleteData(BaseModel):
    version: Optional[str] = VERSION
    worker_name: Optional[str] = None
    src_size_bytes: int = 0
    out_size_bytes: int = 0
    duration_sec: int = 0
    subs_removed: int = 0
    subs_status: str = "OK"
    v_bitrate_in_kbps: Optional[int] = 0
    a_bitrate_in_kbps: Optional[int] = 0
    v_bitrate_out_kbps: Optional[int] = 0
    a_bitrate_out_kbps: Optional[int] = 0
    mkv_stats_written: Optional[bool] = False
    lpcm_tracks_muxed: Optional[int] = 0
    premux_applied: Optional[bool] = False
    premux_status: Optional[str] = None
    final_dest_path: Optional[str] = None
    devs: Optional[List[dict]] = None       # odchylky od Nastavení za běhu (2.16.0-dev.14)
    out_tracks: Optional[dict] = None       # skutečné stopy hotového souboru (2.16.0-dev.18): {"audio": [...], "subs": [...]}


class ErrorData(BaseModel):
    error_type: str = "GENERIC"
    version: Optional[str] = VERSION
    worker_name: Optional[str] = None
    error_code: Optional[str] = None
    error_detail: Optional[str] = None
    error_phase: Optional[str] = None   # 2.14: encode (HandBrake) / audit (kontrola výstupu) / other; starší workery neposílají


class JobCancelRequest(BaseModel):
    worker_name: Optional[str] = ""
    reason: Optional[str] = ""


class UiPrefsRequest(BaseModel):
    prefs: dict = {}


class V2JobActionRequest(BaseModel):
    job_ids: List[int]
    action: str


class V2ReorderRequest(BaseModel):
    ordered_ids: List[int]


class V2PlaceRequest(BaseModel):
    job_ids: List[int]
    when: Optional[int] = None
    pin_mode: Optional[str] = None
    pin_workers: Optional[List[str]] = None
    due: Optional[int] = None


class V2WorkerPolicyRequest(BaseModel):
    max_slots: Optional[int] = None
    capability: Optional[str] = None
    allow_4k: Optional[bool] = None
    staging_mode: Optional[str] = None
    power_mode: Optional[str] = None
    custom_cores: Optional[List[int]] = None
    prioritize_4k: Optional[bool] = None
    use_local_temp: Optional[bool] = None
    is_enabled: Optional[bool] = None
    gpu_slots: Optional[int] = None
    gpu_slots_dev: Optional[Dict[str, int]] = None   # 2.14: sloty po výrobcích grafiky {"nvidia": 1, "intel": 2}
    svc_help: Optional[str] = None                   # 2.16.0-dev.6: Pomáhat s přípravou úloh (busy / idle / off)
    svc_paused: Optional[bool] = None                # 2.16.0-dev.6: i při pozastavení
    night_hours: Optional[str] = None                # 2.19.0-dev.4: od–do režimu NIGHT („22:00-06:00“)


class V2WorkerWindowsSettingsRequest(BaseModel):
    autostart_mode: Optional[str] = "after_login"
    smb_server: Optional[str] = ""
    smb_user: Optional[str] = ""
    smb_pass: Optional[str] = ""
    desktop_shortcut: Optional[bool] = True
    start_menu_shortcut: Optional[bool] = True
    tray_minimize: Optional[bool] = True
    sleep_prevention_mode: Optional[str] = None   # None = ponechat (starší webové UI)
    skip_tray_prompt: Optional[bool] = None
    wake_check: Optional[bool] = None
    force_task_repair: Optional[bool] = False   # C+: vynutit vytvoření / opravu / odebrání naplánované úlohy ve Windows


class V2WorkerStopRequest(BaseModel):
    disable_worker: bool = True


class V2ClusterActionRequest(BaseModel):
    action: str
    settings: Optional[dict] = None


class V2DuplicatesResolveRequest(BaseModel):
    action: str
    keep_mode: str = "newer"
    include_diff: bool = False


class V2ClearLogsRequest(BaseModel):
    target: str = "all"


class V2UpdateCheckRequest(BaseModel):
    force: bool = True


# ==============================================================================
# STARTUP & SHUTDOWN UDÁLOSTI (SIGTERM / SIGINT -> čisté uzavření SQLite WAL)
# ==============================================================================
def startup_event():
    global MANAGER_ID
    mc.bootstrap_manager_runtime()
    if not MANAGER_ID or MANAGER_ID == "selftest":
        MANAGER_ID = sec.load_or_create_manager_id(
            os.path.join(DATA_DIR, "manager_identity.json"), log=lambda m: mc.append_manager_log(m)
        )
    mc.MANAGER_ID = MANAGER_ID
    sync_worker_approval_with_signin("start")
    try:
        with db_scope(commit=True) as db:
            db.query(models.Job).filter(models.Job.status == "DELETED").delete()
    except Exception:
        pass

    mc.initialize_structured_metadata()
    if VERSION != mc.MANAGER_VERSION:
        mc.logger.warning(f"VERSION in main.py ({VERSION}) != MANAGER_VERSION in manager_core.py ({mc.MANAGER_VERSION})")
    mc.ensure_shared_dir(mc.WATCH_DIR)
    s_uid, s_gid, s_mask, s_bad = mc.share_env()                 # čí budou soubory, které Manager zakládá v Outputs (2.20.0-dev.14)
    if s_bad:
        mc.append_manager_log(mc.T("share_bad", ", ".join(s_bad)))
    if s_uid >= 0 or s_gid >= 0 or s_mask is not None:
        mc.append_manager_log(mc.T("share_owner", s_uid if s_uid >= 0 else 0, s_gid if s_gid >= 0 else 0, f"{s_mask:03o}" if s_mask is not None else "–"))
    handover.eligible_fn = _eligible_waiting_count
    for target_fn in (mc.poll_directory, mc.ffprobe_worker_loop, mc.source_watch_loop, handover.loop, mc.background_watcher_loop, mc.udp_discovery_responder_loop):
        threading.Thread(target=target_fn, daemon=True).start()
    threading.Thread(target=maintenance_loop, name="hb-maintenance", daemon=True).start()
    threading.Thread(target=_sec_reset_watch_loop, name="hb-sec-reset", daemon=True).start()
    try:
        mc.STORAGE.start()                        # Inputs a Outputs: místo a jestli disk odpovídá – na pozadí (2.17.0-dev.3)
    except Exception as e:
        mc.logger.warning(f"storage probe start failed: {e}")
    try:
        mc.DB_WATCH.start()                       # kdo drží databázi a jestli stíhá disk s /data (2.18.0-dev.1)
    except Exception as e:
        mc.logger.warning(f"database watch start failed: {e}")
    try:
        prep.ENGINE.start()                       # Nové úlohy: rozpracované načítání po restartu pokračuje
        # 2.17.0-dev.4: nástroje Manageru (první spuštění na NASu trvá sekundy) se vyzkouší hned po startu na pozadí, potom vestavěné
        # presety HandBrake; dřív to čekalo na první otevření webu (stav, Příprava i presety stály)
        mc.warm_manager_tools(after=lambda: je.BUILTINS.ensure())
        prep.warm_up()                            # verze HandBrakeCLI a přehled úloh na pozadí
    except Exception as e:
        mc.logger.warning(f"prep engine start failed: {e}")
    tune.start()                                  # výsledky testů rychlosti pro odhady (2.19.0-dev.6)
    sq.start()                                    # chytrá fronta: plán a předpověď fronty na pozadí (2.19.0-dev.3)
    try:
        prep_frames.start()                       # náhledy: složka mezipaměti, úklid nad limitem (2.16.0-dev.7)
    except Exception as e:
        mc.logger.warning(f"prep frames start failed: {e}")
    prep_grain.start()                            # měření zrna rozpracovaných úloh (2.20.0-dev.1)
    prep_roles.start()                            # porovnání zvuku stop (2.20.0-dev.3)
    size_test.load()                              # změřené velikosti filmů (2.20.0-dev.16)
    try:
        prep.backfill_done()                      # převedené zdroje z dokončených úloh (stav „Převedeno“, 2.16.0-dev.4)
        je.drop_drafts_of_done()                  # a zdroje, o kterých se to ví až teď (2.19.0-dev.4)
    except Exception as e:
        mc.logger.warning(f"prep done backfill failed: {e}")
    try:
        prep.repair_source_links()                # odeslané úlohy u zdroje s cizím číslem (odebraný zdroj, 2.16.0-dev.17)
    except Exception as e:
        mc.logger.warning(f"prep source links repair failed: {e}")
    try:
        je.refresh_hbc_presets()                  # úlohy z presetů HB Clusteru starší generace (2.17.0-dev.9)
    except Exception as e:
        mc.logger.warning(f"HB Cluster presets refresh failed: {e}")
    try:
        je.start_autofill()                       # předvyplnění úloh u načtených zdrojů (dávka, 2.16.0-dev.4)
    except Exception as e:
        mc.logger.warning(f"prep autofill start failed: {e}")
    try:
        je.prefetch_lists(delay_s=45)             # nabídky editoru a vestavěné presety HandBrake z HandBrakeCLI
    except Exception as e:
        mc.logger.warning(f"job editor prefetch failed: {e}")
    mc.append_manager_log(
        mc.T("api_hb_cluster_manager_v", mc.MANAGER_VERSION)
    )
    if not DATA_DIR_PERSISTENT:
        # Docker bez svazku pro /data: databáze, nastavení i nástroje by s další aktualizací zmizely
        mc.logger.warning(mc.T("api_data_dir_not_volume", DATA_DIR))
    try:
        mc.evaluate_manager_update_attempt()     # O1: jak dopadla poslední aktualizace Manageru
    except Exception as e:
        mc.logger.warning(f"update attempt check: {e}")


_shutdown_done = threading.Event()
MAINTENANCE_INTERVAL_S = 60


def maintenance_loop():
    """Údržba na pozadí 1× za minutu: zaseknuté úlohy (worker přestal odpovídat) zpět do fronty a automatický
    úklid historie. Dřív běžela jen při načtení stavu webem – bez otevřeného webu se nic nedělo."""
    while not _shutdown_done.is_set():
        try:
            mc.check_zombie_jobs()
        except Exception as e:
            mc.logger.warning(f"maintenance_loop: {e}")
        try:
            relay_parts_cleanup()                    # nedokončená nahrávání přes HTTP relay
        except Exception as e:
            mc.logger.warning(f"relay uploads cleanup: {e}")
        try:
            mc.maybe_daily_backup()                  # D2: denní záloha databáze (posledních 7)
        except Exception as e:
            mc.logger.warning(f"daily backup: {e}")
        try:
            n_sx, b_sx = mc.tool_procs.cleanup_bundles()     # složky /tmp/staticx-* po násilném konci nástroje (2.18.0-dev.4)
            if n_sx:
                mc.append_manager_log(mc.T("w_staticx_cleaned", n_sx, int(b_sx // (1024 * 1024))))
        except Exception as e:
            mc.logger.warning(f"staticx cleanup: {e}")
        try:
            mc.maintain_manager_update_attempt()     # O1: úklid záznamu o aktualizaci
        except Exception as e:
            mc.logger.warning(f"update attempt maintenance: {e}")
        _shutdown_done.wait(MAINTENANCE_INTERVAL_S)


def shutdown_event():
    # Uvicorn převádí SIGTERM (docker stop / Portainer recreate) i SIGINT na tento lifespan hook.
    if _shutdown_done.is_set():
        return
    _shutdown_done.set()
    try:
        WREG.flush(3.0)                           # zápis na pozadí: počkat nejvýš 3 s (zaseklý disk vypnutí nezdrží)
        SEC.wait_saved(2.0)
    except Exception:
        pass
    try:
        mc.append_manager_log(mc.T("api_manager_shutting_down"))
    except Exception:
        pass
    try:
        mc.tool_procs.shut_down(2.0)              # verze a presety HandBrake zjišťované na pozadí (2.18.0-dev.4)
        prep.ENGINE.stop()                        # ukončit rozběhnuté skeny HandBrake (po startu se načtou znovu)
        prep_grain.stop()                         # měření zrna: po startu začne znovu
        prep_roles.stop()
        size_test.stop()
        prep_frames.stop()                        # připravované náhledy (servisní úlohy, Manager) se ukončí
        prep.FOLDERS.stop()                       # uložit spočítané velikosti složek (výběr zdrojů)
        je.stop()
    except Exception:
        pass
    mc.shutdown_database_cleanly()
    mc.LOG_WRITER.wait(0, 3.0)                    # poslední řádky logu na disk (nejvýš 3 s)


# ==============================================================================
# STATICKÉ SOUBORY FRONTENDU, SLOVNÍKU & WORKERŮ (/app/workers/)
# ==============================================================================
@fastapi_app.get("/", response_class=HTMLResponse)
def serve_spa_frontend():
    html = web.page()
    if html:
        return HTMLResponse(
            content=_themed(html),
            headers={
                "Cache-Control": "no-cache, no-store, must-revalidate",
                "Pragma": "no-cache",
                "Expires": "0",
            },
        )
    return HTMLResponse("<html><body><h2>index.html not found</h2></body></html>", status_code=200)


@fastapi_app.get("/manifest.webmanifest")
def serve_pwa_manifest():
    """PWA manifest: „Přidat na plochu“ otevře Manager přes celou obrazovku jako aplikaci.
    Bez service workeru záměrně – žádná mezipaměť, která by po OTA aktualizaci držela starou verzi webu.
    Instalace jako aplikace funguje jen přes HTTPS (např. Cloudflare / reverzní proxy); v LAN přes http je to jen zástupce."""
    manifest = {
        "name": "HB Cluster Manager",
        "short_name": "HB Manager",
        "id": "/",
        "start_url": "/",
        "scope": "/",
        "display": "standalone",
        "background_color": mc.UI_THEMES[mc.ui_theme()],
        "theme_color": mc.UI_THEMES[mc.ui_theme()],
        "icons": [
            {"src": "/static/pwa-192.png", "sizes": "192x192", "type": "image/png", "purpose": "any maskable"},
            {"src": "/static/pwa-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any maskable"},
        ],
    }
    return Response(content=json.dumps(manifest), media_type="application/manifest+json",
                    headers={"Cache-Control": "no-cache"})


@fastapi_app.get("/favicon.ico")
def serve_favicon():
    for fn in ("favicon.ico", "hbm.ico"):
        ico = os.path.join(mc.STATIC_DIR, fn)
        if os.path.isfile(ico):
            return FileResponse(ico, media_type="image/x-icon", headers={"Cache-Control": "public, max-age=86400"})
    return Response(status_code=204)


@fastapi_app.get("/locales.js")
def get_locales_script(request: Request):
    if os.path.isfile(os.path.join(mc.APP_BASE_DIR, "locales.js")):
        return _web_script(request)
    return HTMLResponse("window.HB_LOCALES={};", media_type="application/javascript")


@fastapi_app.get("/api/locales")
def get_locales_json():
    return mc.load_unified_locales_dict()


@fastapi_app.get("/app.js")
def get_frontend_app_script(request: Request):
    return _web_script(request)


# ==============================================================================
# HANDSHAKE, PING, BINÁRKY A STORAGE GUARD ENDPOINTY
# ==============================================================================
def inputs_sample_files(in_root: str, max_files: int = 12, max_dirs: int = 30, max_depth: int = 3) -> list:
    """Vzorek souborů z Inputs (cesta relativně k Inputs + velikost). Worker podle nich ověří, že vidí stejné
    místo jako Manager. Do Inputs se NIC nezapisuje (zdroje jsou jen pro čtení, stack může mít /inputs:ro).
    Když v kořeni nejsou soubory (jen složky Filmy / Seriály …), podívá se o úroveň (max. 3) níž."""
    out = []
    queue = [("", 0)]
    seen = 0
    while queue and len(out) < max_files and seen < max_dirs:
        rel, depth = queue.pop(0)
        seen += 1
        subs = []
        try:
            with os.scandir(os.path.join(in_root, rel) if rel else in_root) as it:
                for n, e in enumerate(it):
                    if n > 500 or len(out) >= max_files:
                        break
                    if e.name.startswith("."):
                        continue
                    try:
                        r_p = f"{rel}/{e.name}" if rel else e.name
                        if e.is_file(follow_symlinks=False):
                            out.append({"path": r_p, "size": int(e.stat(follow_symlinks=False).st_size)})
                        elif e.is_dir(follow_symlinks=False) and depth < max_depth and len(subs) < 8:
                            subs.append(r_p)
                    except Exception:
                        continue
        except Exception:
            continue
        queue.extend((sp, depth + 1) for sp in subs)
    return out


@fastapi_app.post("/api/workers/handshake")
def worker_storage_handshake(req: HandshakeRequest, request: Request):
    _guard_worker_name(request, req.worker_name)
    mc.clear_worker_left(req.worker_name)          # start workeru nebo probuzení počítače: odhlášení už neplatí
    in_root = mc.get_manager_inputs_dir()
    out_root = mc.get_manager_outputs_dir()
    w_safe = re.sub(r"[^a-zA-Z0-9_\-]", "_", req.worker_name)

    p_mgr_out = os.path.join(out_root, f".hb_probe_mgr_{w_safe}.tmp")
    p_wrk_out = os.path.join(out_root, f".hb_probe_wrk_{w_safe}.tmp")
    now_t = time.time()

    if req.phase == "init":
        with mc.handshake_lock:
            cur_tok = mc.active_handshake_tokens.get(req.worker_name)
            reuse_tok = cur_tok["token"] if (cur_tok and (now_t - cur_tok["ts"]) < 8.0) else ""
        if reuse_tok and os.path.isfile(p_mgr_out):
            tok = reuse_tok
        else:
            tok = mc.hashlib.md5(f"{req.worker_name}_{now_t}_{secrets.token_hex(4)}".encode()).hexdigest()[:10]
            with mc.handshake_lock:
                mc.active_handshake_tokens[req.worker_name] = {"token": tok, "ts": now_t}

        wrote_out = False
        files = []
        try:
            if os.path.exists(out_root):
                with open(p_mgr_out, "w", encoding="utf-8") as f:
                    f.write(tok)
                mc.safe_chmod_777(p_mgr_out)       # worker ho čte jako jiný uživatel (NFS s root_squash, SMB účet) – umask Manageru je přísná
                wrote_out = True
        except Exception:
            pass

        try:
            if os.path.exists(in_root):
                files = inputs_sample_files(in_root)   # do Inputs se nezapisuje – worker porovná vzorek souborů
        except Exception:
            pass

        return {
            "ok": True,
            "token": tok,
            "mgr_out_probe_filename": os.path.basename(p_mgr_out) if wrote_out else "",
            "wrk_out_probe_filename": os.path.basename(p_wrk_out),
            "sample_inputs_files": files
        }

    with mc.handshake_lock:
        cur_tok = dict(mc.active_handshake_tokens.get(req.worker_name) or {}) or None

    tok = req.token or (cur_tok["token"] if cur_tok else "")
    saw_wrk_out = False
    # S11 (2.16.0-dev.16): až 3 s (dřív 0,75 s) – Outputs Manageru může být síťová složka (NFS / SMB), která si obsah
    # chvíli pamatuje; worker na odpověď čeká 8 s. Když sám nenašel soubor Manageru, je výsledek jasný a nečeká se
    for _ in range(12 if req.worker_saw_mgr_out else 0):
        try:
            if os.path.isfile(p_wrk_out):
                with open(p_wrk_out, "r", encoding="utf-8") as f:
                    val = f.read().strip()
                    if val == tok or (cur_tok and val == cur_tok.get("token")):
                        saw_wrk_out = True
                        break
        except Exception:
            pass
        time.sleep(0.25)

    for fp in (p_mgr_out, p_wrk_out):                  # jen Outputs – v Inputs se nic nemaže
        try:
            if os.path.exists(fp):
                os.remove(fp)
        except Exception:
            pass

    in_ok = bool(req.worker_saw_mgr_in)
    out_ok = bool(req.worker_saw_mgr_out and saw_wrk_out)
    with mc.handshake_lock:
        mc.active_handshake_tokens.pop(req.worker_name, None)
        mc.worker_handshakes[req.worker_name] = {
            "inputs_ok": in_ok,
            "outputs_ok": out_ok,
            "verified_at": int(time.time())
        }
    return {"ok": True, "inputs_ok": in_ok, "outputs_ok": out_ok}


@fastapi_app.get("/api/stats")
def get_cluster_stats():
    with db_scope() as db:
        act_list = (
            db.query(models.Job)
            .options(defer(models.Job.hb_json_payload))
            .filter(models.Job.status.in_(["WAITING"] + mc.ACTIVE_JOB_STATUSES))
            .all()
        )
        run_cnt = sum(1 for j in act_list if j.status in mc.COMPUTE_ACTIVE_STATUSES)
        wait_cnt = len(act_list) - run_cnt
        c_4k = sum(1 for j in act_list if mc.get_job_height(j) >= 1200)
        c_1080 = len(act_list) - c_4k
        tot_act = len(act_list)
    now_t = time.time()
    on_cnt = sum(1 for n in list(mc.active_workers) if now_t - mc.worker_seen_ts(n) <= 45)
    return {
        "online_workers": on_cnt,
        "running_jobs": run_cnt,
        "waiting_jobs": wait_cnt,
        "total_active": tot_act,
        "jobs_4k": c_4k,
        "jobs_1080p": c_1080
    }


def _delete_worker_stats_response(worker_name: str) -> dict:
    w_req = urllib.parse.unquote(str(worker_name or "")).strip()
    if not w_req:
        raise HTTPException(status_code=400, detail="Missing worker_name")
    with db_scope(commit=True) as db:
        res = mc.delete_worker_stats(db, w_req)
        mc.append_manager_log(mc.T("api_worker_stats_deleted", res["worker_name"], res["deleted_jobs"]))
        analytics_snap = mc.get_cached_analytics(db)
    return {"ok": True, **res, "analytics": analytics_snap}


@fastapi_app.delete("/api/stats/worker/{worker_name}")
def api_delete_worker_stats(worker_name: str):
    return _delete_worker_stats_response(worker_name)


@fastapi_app.get("/api/update/version")
def get_version():
    mf = mc.get_all_binaries_manifest()
    return {
        "version": mc.WORKER_VERSION,
        "ui_lang": mc.AppState.ui_lang,
        "binary_generation": mc.AppState.binary_generation,
        "hbcli_win_md5": mf["windows"]["hbcli"]["md5"],
        "hbcli_linux_md5": mf["linux"]["hbcli"]["md5"],
        "binaries": mf
    }


# ------------------------------------------------------------------------------
# OTA MANIFEST (SHA-256): worker stáhne soubory podle manifestu a ověří jejich otisky.
# ------------------------------------------------------------------------------
_OTA_SCRIPT_FILES = {"worker_core.py", "worker.pyw", "worker_linux.py", "locales.js"}
_OTA_MANIFEST_TARGETS = {
    "windows": ("worker_core.py", "worker.pyw", "locales.js", "VERSION"),
    "linux": ("worker_core.py", "worker_linux.py", "locales.js", "VERSION"),
}
_ota_sha_cache = {}


def _ota_file_path(name: str):
    if name not in _OTA_SCRIPT_FILES:
        return None
    p = os.path.join(mc.APP_BASE_DIR, "locales.js") if name == "locales.js" else mc.resolve_worker_script_file(name)
    return p if (p and os.path.isfile(p)) else None


def _ota_file_bytes(name: str):
    """Vrací (bytes, cesta|None) pro soubor OTA balíčku; None, pokud neexistuje."""
    if name == "VERSION":
        return (f"{mc.WORKER_VERSION}\n").encode("utf-8"), None
    p = _ota_file_path(name)
    if not p:
        return None, None
    with open(p, "rb") as f:
        return f.read(), p


def _ota_file_sha256(name: str):
    if name == "VERSION":
        data = (f"{mc.WORKER_VERSION}\n").encode("utf-8")
        return hashlib.sha256(data).hexdigest(), len(data)
    path = _ota_file_path(name)
    if not path:
        return None, 0
    try:
        st = os.stat(path)
    except OSError:
        return None, 0
    ck = (path, st.st_mtime_ns, st.st_size)
    cached = _ota_sha_cache.get(name)
    if cached and cached[0] == ck:
        return cached[1], st.st_size
    with open(path, "rb") as f:
        digest = hashlib.sha256(f.read()).hexdigest()
    _ota_sha_cache[name] = (ck, digest)
    return digest, st.st_size


def _windows_readme_txt(cfg_lines=None) -> str:
    """README.txt Windows balíčku. Bez cfg_lines obecná verze (pro OTA), s nimi verze do ZIPu."""
    lines = [
        "==================================================================",
        f" HB CLUSTER - WINDOWS WORKER - v{mc.WORKER_VERSION}",
        "==================================================================",
        "",
        "[CZ] RYCHLÝ NÁVOD K INSTALACI:",
        "1. Rozbalte celý tento ZIP archiv do libovolné složky (např. C:\\HBWorker).",
        "2. Poklepejte na 'HBWorker.exe' (případně app\\Start_Worker.bat).",
        "3. V otevřeném okně potvrďte nastavení prvního spuštění a klikněte na",
        "   'Uložit nastavení a spustit HB Worker'.",
        "4. Pro čistou odinstalaci spusťte 'Uninstall_Worker.bat' (nebo zvolte Odinstalovat v menu workeru).",
        "   Smažou se jen soubory HB Workeru; složka zmizí, jen pokud v ní nic dalšího nezůstane.",
        "",
        "[EN] QUICK SETUP GUIDE:",
        "1. Extract this entire ZIP archive into any folder (e.g. C:\\HBWorker).",
        "2. Double-click 'HBWorker.exe' (or app\\Start_Worker.bat).",
        "3. In the setup window, confirm first-run settings and click",
        "   'Save Settings & Launch HB Worker'.",
        "4. For a clean uninstall, run 'Uninstall_Worker.bat' (or choose Uninstall from worker menu).",
        "   Only HB Worker files are removed; the folder disappears only if nothing else is left in it.",
        "",
        "Aktualizace probíhají automaticky z HB Manageru. / Updates are installed automatically from HB Manager.",
    ]
    if cfg_lines:
        lines += ["", "------------------------------------------------------------------",
                  "Předvyplněná konfigurace / Pre-filled configuration:"] + list(cfg_lines)
    return "\n".join(lines) + "\n"


def _windows_pkg_bytes(ent: dict, readme_cfg=None):
    """Obsah jednoho souboru Windows balíčku (bytes) nebo None, pokud na Manageru není."""
    src = ent["src"]
    data = None
    if src == "@version":
        data = (str(mc.WORKER_VERSION).strip() + "\n").encode("utf-8")
    elif src == "@readme":
        data = _windows_readme_txt(readme_cfg).encode("utf-8")
    elif src == "@codesign":
        try:
            mc.ensure_codesign_cert_on_manager()
        except Exception:
            pass
        if os.path.isfile(mc.CODESIGN_CER_FILE):
            with open(mc.CODESIGN_CER_FILE, "rb") as f:
                data = f.read()
    elif not src.startswith("@"):
        if src.startswith("workers/"):
            p = mc.resolve_worker_script_file(src.split("/", 1)[1])
        elif src.startswith("static/"):
            p = os.path.join(mc.STATIC_DIR, src.split("/", 1)[1])
        else:
            p = os.path.join(mc.APP_BASE_DIR, src)
        if p and os.path.isfile(p):
            with open(p, "rb") as f:
                data = f.read()
    if data is not None and ent.get("crlf"):
        data = data.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
    return data


@fastapi_app.get("/api/update/pkg")
def get_update_pkg_file(path: str = ""):
    ent = next((e for e in pkg.ota_file_entries() if e["path"] == path), None)
    if not ent:
        raise HTTPException(status_code=404, detail="Unknown package file")
    data = _windows_pkg_bytes(ent)
    if data is None:
        raise HTTPException(status_code=404, detail=f"{path} not available on Manager")
    return Response(content=data, media_type="application/octet-stream", headers={"Cache-Control": "no-store"})


@fastapi_app.get("/api/update/manifest")
def get_update_manifest(target: str = "windows"):
    t = str(target or "").strip().lower()
    if t not in _OTA_MANIFEST_TARGETS:
        raise HTTPException(status_code=400, detail="target must be 'windows' or 'linux'")
    files = []
    for name in _OTA_MANIFEST_TARGETS[t]:
        digest, size = _ota_file_sha256(name)
        if not digest:
            raise HTTPException(status_code=404, detail=f"{name} not found on Manager")
        files.append({"name": name, "url": f"/api/update/file/{name}", "sha256": digest, "size": size})
    out = {"manifest_version": 2, "version": mc.WORKER_VERSION, "target": t, "files": files}
    if t == "windows":
        # Ostatní soubory balíčku (ikona, .bat, README, certifikát…) – worker je porovná otiskem a vymění kdykoliv.
        package = []
        for ent in pkg.ota_file_entries():
            data = _windows_pkg_bytes(ent)
            if data is None:
                continue
            package.append({"path": ent["path"], "url": "/api/update/pkg?path=" + urllib.parse.quote(ent["path"], safe=""),
                            "sha256": hashlib.sha256(data).hexdigest(), "size": len(data)})
        out["package"] = package
        out["remove"] = list(pkg.WINDOWS_PACKAGE_REMOVED)
    return out


@fastapi_app.get("/api/update/file/{name}")
def get_update_file(name: str):
    data, path = _ota_file_bytes(name)
    if data is None:
        raise HTTPException(status_code=404, detail=f"{name} not found")
    media = "application/javascript" if name.endswith(".js") else ("text/plain" if name == "VERSION" else "text/x-python")
    return Response(content=data, media_type=media, headers={"Cache-Control": "no-store"})


@fastapi_app.get("/api/update/hbcli/info")
def get_binaries_info():
    mf = mc.get_all_binaries_manifest()
    l_hb = mf["linux"]["hbcli"]
    w_hb = mf["windows"]["hbcli"]
    return {
        "binary_generation": mc.AppState.binary_generation,
        "ui_lang": mc.AppState.ui_lang,
        "linux_available": l_hb["available"],
        "linux_md5": l_hb["md5"],
        "linux_size": l_hb["size"],
        "linux_filename": l_hb["filename"],
        "windows_available": w_hb["available"],
        "windows_md5": w_hb["md5"],
        "windows_size": w_hb["size"],
        "windows_filename": w_hb["filename"],
        "binaries": mf
    }


@fastapi_app.get("/api/update/binaries/{os_type}/{tool}")
def download_universal_binary(os_type: str, tool: str):
    bp = mc.resolve_manager_binary_path(os_type, tool)
    if not bp:
        raise HTTPException(status_code=404, detail=f"Binary {tool} for {os_type} not uploaded.")
    return FileResponse(bp, media_type="application/octet-stream", filename=os.path.basename(bp))


def client_ip_of(request: Request) -> str:
    """Adresa klienta, jak ji vidí Manager. Za proxy / Cloudflare tunelem (spojení přichází z privátní
    adresy proxy) se vezme skutečná adresa z CF-Connecting-IP / X-Forwarded-For. Slouží jen k zobrazení."""
    peer = (request.client.host if request.client else "") or ""
    try:
        p_ip = ipaddress.ip_address(peer)
        if p_ip.is_private or p_ip.is_loopback:
            fwd = (request.headers.get("cf-connecting-ip") or (request.headers.get("x-forwarded-for") or "").split(",")[0]).strip()
            if fwd:
                ipaddress.ip_address(fwd)
                return fwd
    except ValueError:
        pass
    return peer


def _eligible_waiting_count(db, pol, worker_name: str) -> int:
    """Počet čekajících úloh, které by si worker mohl vzít (stejná pravidla jako /api/jobs/next, bez ohledu na volné sloty):
    rozlišení / 4K podle nastavení workeru, Pre-Mux disků jen u schopného workeru, bez systémových sestavení a pozastavených.
    2.16.0-dev.30: ani úlohy, které worker teď stejně nedostane (úložiště nevidí, zdroje nevidí ani Manager, úloha je
    otevřená v editoru, film s Dolby Vision u workeru, který ji neumí) – jinak by Windows worker nenechal počítač usnout.
    Se zapnutou chytrou frontou jen ty, které pro něj má plán (2.19.0-dev.3)."""
    try:
        if not pol.is_enabled or mc.AppState.maintenance_mode:
            return 0
        if mc.worker_storage_unavailable(worker_name):
            return 0
        planned = sq.waiting_for(worker_name)
        if planned is not None:
            return planned
        ed_locked = je.locked_ids() | mc.source_held()
        rule = mc.worker_job_rule(worker_name, pol)
        n = 0
        for j in (
            db.query(models.Job)
            .options(defer(models.Job.hb_json_payload))
            .filter(models.Job.status == "WAITING")
            .all()
        ):
            if getattr(j, "is_paused", False) or j.id in ed_locked or rule(j):
                continue
            n += 1
        if n and mc.hold_jobs_without_inputs(worker_name):          # zdroj by posílal Manager, ale svou Inputs nevidí
            return 0
        return n
    except Exception:
        return 0


def _ping_needs_write(worker_name: str, held) -> bool:
    """2.18.0-dev.2: Linux worker hlásí držené úlohy v každém pingu (většinou prázdný seznam) a ping si kvůli tomu pokaždé bral
    zámek zápisu. Zapisuje se, jen když worker něco drží, úloha na něm čeká na místo, nebo ho Manager ještě nezná."""
    if held is None:
        return False
    if held:
        return True
    try:
        with db_scope() as db:
            return (db.query(models.Job.id).filter(models.Job.worker_name == worker_name, models.Job.status == "WAITING_DISK").first() is not None
                    or db.query(models.WorkerPolicy.worker_name).filter(models.WorkerPolicy.worker_name == worker_name).first() is None)
    except Exception:
        return True


@fastapi_app.post("/api/workers/ping")
def worker_ping(data: PingData, request: Request):
    _guard_worker_name(request, data.worker_name)
    now_t = time.time()
    mc.active_workers[data.worker_name] = now_t
    _seen = client_ip_of(request)
    if not sec.is_masked_peer(_seen):            # brána Dockeru (Manager v bridge síti na NAS) není adresa workeru
        mc.record_worker_seen_ip(data.worker_name, _seen)
        wake.note_ip(data.worker_name, _seen)
    mc.worker_versions[data.worker_name] = data.version or mc.WORKER_VERSION
    if data.telemetry:
        mc.record_telemetry_sample(data.worker_name, data.telemetry)
        mc.toolsets.tick()   # nová platforma v clusteru → Manager hned stáhne její nástroje (levné, když není co dělat)
        mc.note_worker_tools_wait(data.worker_name)   # od kdy worker čeká na nástroje (web: „stahuje“ × chyba)
    if data.log_lines:
        mc.append_worker_logs(data.worker_name, data.log_lines)
    mc.note_worker_storage_ok(data.worker_name, data.storage_ok)
    if data.windows_settings_state and isinstance(data.windows_settings_state, dict):
        mc.record_worker_windows_settings_state(data.worker_name, data.windows_settings_state)
    if data.ui_lang_override and data.ui_lang_override in ("en", "cs") and data.ui_lang_override != mc.AppState.ui_lang:
        mc.AppState.ui_lang = data.ui_lang_override
        mc.save_manager_config()
    p_mode, is_en, c_cores, n_hours = "AUTO", True, [], mc.NIGHT_HOURS_DEFAULT
    q_wait = 0
    cleanup_held_ids = []
    will_write = bool(
        data.power_mode_override
        or data.custom_cores_override is not None
        or data.is_enabled_override is not None
        or _ping_needs_write(data.worker_name, data.held_job_ids)
    )
    try:
        with db_scope(immediate=will_write) as db:
            pol = mc.get_or_create_worker_policy(db, data.worker_name)
            pol_dirty = False
            if data.power_mode_override and data.power_mode_override in mc.VALID_POWER_MODES:
                pol.power_mode = data.power_mode_override
                pol_dirty = True
            if data.custom_cores_override is not None:
                pol.custom_cores = mc.serialize_custom_cores_list(data.custom_cores_override)
                pol_dirty = True
            if data.is_enabled_override is not None:
                pol.is_enabled = bool(data.is_enabled_override)
                if pol.is_enabled:
                    mc.AppState.maintenance_mode = False
                    mc.clear_worker_intake_off_reason(data.worker_name)
                pol_dirty = True
            if pol_dirty:
                db.commit()
                mc.save_manager_config(db)
            if data.held_job_ids is not None:
                if mc.reconcile_worker_held_disk_jobs(db, data.worker_name, data.held_job_ids):
                    db.commit()
                cleanup_held_ids = mc.compute_cleanup_held_job_ids(db, data.worker_name, data.held_job_ids)
            p_mode = getattr(pol, 'power_mode', 'AUTO') or "AUTO"
            c_cores, n_hours = mc.parse_custom_cores_list(getattr(pol, 'custom_cores', '')), mc.worker_night_hours(pol)
            is_en = bool(pol.is_enabled and not mc.AppState.maintenance_mode)
            if is_en:
                # chytrý režim spánku Windows workeru: dokud ve frontě čeká úloha, kterou TENTO worker může vzít, PC neusne
                q_wait = _eligible_waiting_count(db, pol, data.worker_name)
    except HTTPException:
        raise
    except Exception as e:
        mc.logger.error(f"Error in worker_ping ({data.worker_name}): {e}")
        raise HTTPException(status_code=503, detail="database_busy")
    is_lin_w = mc.is_linux_worker(data.worker_name)
    return {
        "ok": True,
        "queue_waiting": int(q_wait),
        "power_mode": p_mode,
        "night_hours": n_hours,
        "wake": wake.relay(data.worker_name),
        "custom_cores": c_cores,
        "is_enabled": is_en,
        "ui_lang": mc.AppState.ui_lang,
        "ui_theme": mc.ui_theme(),
        "telemetry_source": mc.AppState.telemetry_source,
        "ram_format": mc.AppState.ram_format,
        "binary_generation": mc.AppState.binary_generation,
        "update_required": bool(data.version and data.version != mc.WORKER_VERSION),
        "update_now": mc.take_worker_update_now(data.worker_name, data.version),
        "gpu_retest": mc.take_worker_gpu_retest(data.worker_name),
        "qsv_low_power": bool(mc.AppState.qsv_low_power),   # test grafiky zkouší Quick Sync stejně jako úlohy (2.15)
        "target_version": mc.WORKER_VERSION,
        "cleanup_held_job_ids": cleanup_held_ids,
        "handed_to": handover.handed(cleanup_held_ids),
        "win_default_inputs_dir": "" if is_lin_w else mc.AppState.win_default_inputs_dir,
        "win_default_outputs_dir": "" if is_lin_w else mc.AppState.win_default_outputs_dir,
        "smb_username": "" if is_lin_w else mc.AppState.smb_username,
        "smb_password": "" if is_lin_w else mc.AppState.smb_password,
        "pending_windows_settings": None if is_lin_w else mc.get_pending_worker_windows_settings(data.worker_name),
    }


@fastapi_app.post("/api/workers/leaving")
def worker_leaving(data: LeavingData, request: Request):
    """Worker se odhlašuje (2.16.0-dev.19): vypnutí nebo uspání počítače, odhlášení z Windows, ukončení programu,
    zastavení kontejneru, odinstalace. Jeho převody jdou hned na začátek fronty a pokus se nepočítá (dřív čekaly 5 minut
    na vypršení a po třetím vypnutí počítače skončily chybou). Hotový film, který worker jen nestihl uložit, zůstává
    jeho – nahraje ho, až se vrátí. Starší workery se neodhlašují – platí pro ně vypršení jako dřív."""
    _guard_worker_name(request, data.worker_name)
    w = str(data.worker_name or "").strip()
    if not w or w.lower() == "unknown":
        raise HTTPException(status_code=400, detail="worker_name")
    reason = data.reason if data.reason in mc.LEAVE_REASONS else "quit"
    mc.active_workers[w] = time.time()
    if data.version:
        mc.worker_versions[w] = data.version
    if data.log_lines:
        mc.append_worker_logs(w, data.log_lines)
    mc.note_worker_left(w, reason)                 # od teď ten worker žádnou úlohu nedostane
    svc.worker_left(w)
    held = {int(x) for x in (data.held or [])}
    back, kept = [], []
    # Zámek přidělení: úloha, kterou si worker v téže chvíli bere, se buď stihne vrátit tady, nebo se mu už nepřidělí.
    # Na odpověď worker čeká jen pár vteřin, proto se zámek nečeká donekonečna.
    locked = job_assignment_lock.acquire(timeout=1.5)
    try:
        with db_scope(commit=True, immediate=True) as db:
            rows = (
                db.query(models.Job)
                .options(defer(models.Job.hb_json_payload))
                .filter(models.Job.worker_name == w, models.Job.status.in_(mc.COMPUTE_ACTIVE_STATUSES))
                .all()
            )
            # nejdřív nejpozději přidělené: každá další jde na začátek fronty, takže první zůstane ta nejrozdělanější
            rows.sort(key=lambda j: mc.job_assigned_time.get(j.id, 0.0), reverse=True)
            for j in rows:
                if j.id in held:
                    mc.release_output_upload_slot(j.id)
                    j.status = "WAITING_DISK"
                    j.progress = 100.0
                    j.fps_current = 0.0
                    j.speed_mbps = 0.0
                    setattr(j, "is_paused", False)
                    setattr(j, "disk_hold_reason", mc.T("api_worker_left_held_reason", w))
                    mc.record_disk_hold_entered(j.id)
                    mc.job_heartbeats[j.id] = time.time()
                    kept.append((j.id, j.original_filename))
                    continue
                mc.note_left_job(j, w)
                mc.reset_job_for_requeue(j, priority=mc.next_top_priority(db), clear_errors=True)
                j.error_code = mc.ERR_WORKER_LEFT
                j.error_detail = f"{reason}|{w}"
                back.append((j.id, j.original_filename))
                db.flush()
    finally:
        if locked:
            job_assignment_lock.release()
    msg = mc.T("api_worker_left_" + reason, w)
    if back:
        msg += " " + mc.T("api_worker_left_jobs", mc.job_names_for_log(back[::-1]))
    if kept:
        msg += " " + mc.T("api_worker_left_held", mc.job_names_for_log(kept))
    mc.append_manager_log(msg)
    return {"ok": True, "returned": [i for i, _ in back], "held": [i for i, _ in kept]}


@fastapi_app.get("/api/workers/{worker_name}/config")
def get_worker_config(worker_name: str, request: Request):
    _guard_worker_name(request, worker_name)
    is_lin_w = mc.is_linux_worker(worker_name)
    with db_scope() as db:
        pol = mc.get_or_create_worker_policy(db, worker_name)
        return {
            "max_slots": pol.max_slots,
            "capability": pol.capability or "all",
            "allow_4k": mc.worker_allows_4k(pol),
            "use_local_temp": pol.use_local_temp,
            "is_enabled": bool(pol.is_enabled and not mc.AppState.maintenance_mode),
            "staging_mode": getattr(pol, 'staging_mode', mc.AppState.default_staging_mode) or mc.AppState.default_staging_mode,
            "power_mode": getattr(pol, 'power_mode', mc.AppState.default_power_mode) or mc.AppState.default_power_mode,
            "night_hours": mc.worker_night_hours(pol),
            "custom_cores": mc.parse_custom_cores_list(getattr(pol, 'custom_cores', '')),
            "ui_lang": mc.AppState.ui_lang,
            "ui_theme": mc.ui_theme(),
            "telemetry_source": mc.AppState.telemetry_source,
            "ram_format": mc.AppState.ram_format,
            "win_default_inputs_dir": "" if is_lin_w else mc.AppState.win_default_inputs_dir,
            "win_default_outputs_dir": "" if is_lin_w else mc.AppState.win_default_outputs_dir,
            "smb_username": "" if is_lin_w else mc.AppState.smb_username,
            "smb_password": "" if is_lin_w else mc.AppState.smb_password,
        }


class WindowsPackageRequest(BaseModel):
    worker_name: str = ""
    manager_url: str = ""
    inputs_dir: str = ""
    outputs_dir: str = ""
    folders_cleared: List[str] = []         # předvyplněné složky, které uživatel v okně Přidat worker smazal (2.16.0-dev.20)
    temp_dir: str = ""
    smb_server: str = ""
    smb_username: str = ""
    smb_password: str = ""
    autostart_mode: str = "after_login"
    desktop_shortcut: bool = True
    start_menu_shortcut: bool = True
    tray_minimize: bool = True
    sleep_mode: str = ""
    wake_check: bool = True
    include_binaries: bool = False
    lang: str = ""
    dl: str = ""


# Balíček Windows workeru s nástroji: nejdéle tak dlouho čekat na stažení Windows sady. S9 (2.16.0-dev.16, AUD-1.9):
# web si sadu vyžádá předem (/api/v2/toolset/prepare) a balíček žádá až s hotovými nástroji – tady jen krátká pojistka
# (dřív 150 s, proxy jako Cloudflare spojení po 100 s ukončí)
WINDOWS_PACKAGE_TOOLS_WAIT_S = 20


def _build_windows_package_response(
    request: Request,
    eff_name: str,
    manager_url: str,
    eff_in: str,
    eff_out: str,
    eff_tmp: str,
    smb_server: str,
    smb_username: str,
    smb_password: str,
    eff_auto: str,
    desktop_shortcut: bool,
    start_menu_shortcut: bool,
    tray_minimize: bool,
    sleep_mode: str,
    wake_check: bool,
    eff_bins: bool,
    lang: str,
    dl: str,
    allow_side_effects: bool = False,
    folders_cleared=(),
):
    eff_lang = str(lang or mc.AppState.ui_lang or "en").strip().lower()
    if eff_lang not in ("cs", "en"):
        eff_lang = "en"
    # Jazyk se týká jen tohoto balíčku (config.json, README.txt) – globální jazyk Manageru se nemění.

    safe_w = re.sub(r"[^a-zA-Z0-9_\-]", "_", mc.sanitize_display_name(eff_name, "Win-Worker")) or "Win-Worker"
    manager_url = mc.sanitize_manager_url(manager_url)
    if not manager_url:
        host_hdr = request.headers.get("host") or f"{mc.get_local_lan_ip()}:8383"
        scheme = "https" if sec.is_https(request, SEC) else (request.url.scheme or "http")
        manager_url = f"{scheme}://{host_hdr}"
    manager_url = manager_url.rstrip("/")

    # Prázdná složka = výchozí z Nastavení; smazaná schválně zůstane prázdná a přenáší ji Manager (HTTP relay)
    cleared = sorted(k for k, v in (("inputs_dir", eff_in), ("outputs_dir", eff_out)) if k in folders_cleared and v == "")
    in_d = mc.normalize_win_share_path(eff_in if eff_in != "" or "inputs_dir" in cleared else mc.AppState.win_default_inputs_dir)
    out_d = mc.normalize_win_share_path(eff_out if eff_out != "" or "outputs_dir" in cleared else mc.AppState.win_default_outputs_dir)
    tmp_d = mc.sanitize_path(eff_tmp)
    smb_u = (smb_username if smb_username != "" else mc.AppState.smb_username) or ""
    smb_p = (smb_password if smb_password not in ("", mc.SECRET_MASK) else mc.AppState.smb_password) or ""
    smb_srv = mc.sanitize_path(smb_server) or mc.extract_unc_server_host(in_d, out_d) or mc.get_default_smb_server()
    # DOČASNĚ VYPNUTO (2.12.3) – režim „před přihlášením“: běžel jako naplánovaná úloha Windows typu S4U a známá chyba
    # Windows (DPAPI + S4U, T. Ormandy 2020) při takové úloze maže uživateli uložená hesla – odhlášené aplikace a prohlížeče,
    # nefunkční síťové disky (potvrzeno u autora 30. 11. 2026). Vrátit až s náhradou bez S4U – viz CHANGELOG 2.12.3.
    auto_m = eff_auto if eff_auto in ("off", "after_login") else "after_login"

    cfg_payload = {
        "worker_name": safe_w,
        "server_url": manager_url,
        "manager_url": manager_url,
        "python_path": "",
        "inputs_dir": in_d,
        "outputs_dir": out_d,
        "inputs_path": in_d,
        "outputs_path": out_d,
        "folders_cleared": cleared,
        "temp_dir": tmp_d,
        "local_temp_dir": tmp_d,
        "smb_server": smb_srv,
        "smb_user": smb_u,
        "smb_pass": smb_p,
        "smb_username": smb_u,
        "smb_password": smb_p,
        "autostart_mode": auto_m,
        "run_on_startup": auto_m == "after_login",
        "run_before_login": auto_m == "before_login",
        "desktop_shortcut": bool(desktop_shortcut),
        "start_menu_shortcut": bool(start_menu_shortcut),
        "tray_minimize": bool(tray_minimize),
        "start_in_tray": bool(tray_minimize),
        "sleep_prevention_mode": mc._norm_sleep_mode(sleep_mode),
        "wake_check": bool(wake_check),
        "first_run_completed": False,
        "lang": eff_lang,
        "ui_lang": eff_lang,
        "ui_theme": mc.ui_theme(),
        "power_mode": mc.AppState.default_power_mode or "AUTO",
        "use_local_temp": bool(mc.AppState.default_use_local_temp),
        # předschválení (Zabezpečení): worker spuštěný do hodiny se schválí sám (jednorázově)
        "join_token": dl if (dl and WREG.join_valid(dl, need_join=True)) else "",
    }
    if allow_side_effects:
        mc.record_worker_windows_settings_state(safe_w, cfg_payload)

    start_bat_file = mc.resolve_worker_script_file("Start_Worker.bat")
    if os.path.isfile(start_bat_file):
        with open(start_bat_file, "r", encoding="utf-8") as f_bat:
            bat_content = f_bat.read().replace("\r\n", "\n").replace("\n", "\r\n")
    else:
        bat_content = (
            "@echo off\r\n"
            "setlocal EnableDelayedExpansion\r\n"
            "chcp 65001 >nul 2>&1\r\n"
            "cd /d \"%~dp0\"\r\n"
            "if exist \"HBWorker.exe\" (\r\n"
            "    start \"\" \"HBWorker.exe\"\r\n"
            "    exit /b 0\r\n"
            ")\r\n"
            "if exist \"..\\HBWorker.exe\" (\r\n"
            "    start \"\" \"..\\HBWorker.exe\"\r\n"
            "    exit /b 0\r\n"
            ")\r\n"
            "where pythonw >nul 2>nul\r\n"
            "if %ERRORLEVEL% EQU 0 (\r\n"
            "    start \"\" pythonw \"worker.pyw\"\r\n"
            ") else (\r\n"
            "    start \"\" python \"worker.pyw\"\r\n"
            ")\r\n"
        )

    readme_cfg = [
        f" - Worker Name:  {safe_w}",
        f" - Manager URL:  {manager_url}",
        f" - Language:     {eff_lang.upper()}",
        f" - Inputs Dir:   {in_d or '(přes Manager / through the Manager)'}",
        f" - Outputs Dir:  {out_d or '(přes Manager / through the Manager)'}",
    ]

    if eff_bins and allow_side_effects and not mc.toolsets.platform_ready("windows"):
        # Balíček s nástroji: Windows sadu Manager bez Windows workeru nepotřebuje – stáhne ji teď (2.15)
        mc.toolsets.wait_for_platform("windows", WINDOWS_PACKAGE_TOOLS_WAIT_S)
    tools_in_zip = False

    buf = tempfile.SpooledTemporaryFile(max_size=16 * 1024 * 1024)
    try:
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            # Obsah balíčku podle jediného seznamu workers/package_layout.py (stejný seznam používá OTA i GitHub Release)
            for ent in pkg.WINDOWS_PACKAGE:
                src = ent["src"]
                if src == "@config":
                    zf.writestr(ent["path"], json.dumps(cfg_payload, indent=4, ensure_ascii=False))
                elif src == "@launcher":
                    mc.ensure_signed_windows_launcher_on_manager()
                    launcher_p = mc.resolve_manager_binary_path("windows", "launcher")
                    if launcher_p and os.path.isfile(launcher_p):
                        zf.write(launcher_p, arcname=ent["path"])
                elif src == "@readme":
                    zf.writestr(ent["path"], _windows_pkg_bytes(ent, readme_cfg))
                else:
                    data = _windows_pkg_bytes(ent)
                    if data is None and ent["path"] == "app/Start_Worker.bat":
                        data = bat_content.encode("utf-8")
                    if data is not None:
                        zf.writestr(ent["path"], data)

            if eff_bins and mc.toolsets.files_present("windows"):
                # Jen celá sada (bez ní si worker nástroje stáhne od Manageru po prvním spuštění)
                for tool_k in (*mc.ALL_TOOLS, "7z_dll"):
                    bp = mc.resolve_manager_binary_path("windows", tool_k)
                    zf.write(bp, arcname=f"app/bin/{os.path.basename(bp)}")
                lic_p = os.path.join(mc.toolsets.platform_dir("windows"), "LICENSES.md")
                if os.path.isfile(lic_p):
                    zf.write(lic_p, arcname="app/bin/LICENSES.md")
                tools_in_zip = True

        buf.seek(0)
    except Exception:
        buf.close()
        raise

    def _stream_spooled_zip():
        try:
            while True:
                chunk = buf.read(256 * 1024)
                if not chunk:
                    break
                yield chunk
        finally:
            try:
                buf.close()
            except Exception:
                pass

    zip_fn = f"HBWorker_{safe_w}_v{mc.WORKER_VERSION}.zip"
    return StreamingResponse(
        _stream_spooled_zip(),
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{zip_fn}"', "Cache-Control": "no-store",
                 "X-HB-Tools-Included": "1" if tools_in_zip else "0"},
    )


@fastapi_app.post("/api/v2/workers/package/windows")
def api_v2_post_windows_package(req: WindowsPackageRequest, request: Request):
    return _build_windows_package_response(
        request=request,
        eff_name=req.worker_name or "Win-Worker",
        manager_url=req.manager_url,
        eff_in=req.inputs_dir,
        eff_out=req.outputs_dir,
        eff_tmp=req.temp_dir,
        smb_server=req.smb_server,
        smb_username=req.smb_username,
        smb_password=req.smb_password,
        eff_auto=req.autostart_mode or "after_login",
        desktop_shortcut=req.desktop_shortcut,
        start_menu_shortcut=req.start_menu_shortcut,
        tray_minimize=req.tray_minimize,
        sleep_mode=req.sleep_mode,
        wake_check=req.wake_check,
        eff_bins=req.include_binaries,
        lang=req.lang,
        dl=req.dl,
        allow_side_effects=True,
        folders_cleared=req.folders_cleared,
    )


@fastapi_app.get("/api/v2/workers/package/windows")
@fastapi_app.get("/api/worker/download_windows_zip")
def api_v2_download_windows_package(
    request: Request,
    worker_name: str = "",
    name: str = "",
    manager_url: str = "",
    inputs_dir: str = "",
    inputs: str = "",
    outputs_dir: str = "",
    outputs: str = "",
    temp_dir: str = "",
    temp: str = "",
    smb_server: str = "",
    smb_username: str = "",
    smb_password: str = "",
    autostart_mode: str = "",
    autostart: str = "",
    desktop_shortcut: bool = True,
    start_menu_shortcut: bool = True,
    tray_minimize: bool = True,
    sleep_mode: str = "",
    wake_check: bool = True,
    include_binaries: bool = False,
    binaries: bool = False,
    lang: str = "",
    dl: str = "",
    no_inputs: bool = False,
    no_outputs: bool = False,
):
    return _build_windows_package_response(
        request=request,
        eff_name=worker_name or name or "Win-Worker",
        manager_url=manager_url,
        eff_in=inputs_dir if inputs_dir != "" else inputs,
        eff_out=outputs_dir if outputs_dir != "" else outputs,
        eff_tmp=temp_dir if temp_dir != "" else temp,
        smb_server=smb_server,
        smb_username=smb_username,
        smb_password=smb_password,
        eff_auto=autostart_mode or autostart or "after_login",
        desktop_shortcut=desktop_shortcut,
        start_menu_shortcut=start_menu_shortcut,
        tray_minimize=tray_minimize,
        sleep_mode=sleep_mode,
        wake_check=wake_check,
        eff_bins=bool(include_binaries or binaries),
        lang=lang,
        dl=dl,
        allow_side_effects=False,
        folders_cleared=[k for k, v in (("inputs_dir", no_inputs), ("outputs_dir", no_outputs)) if v],
    )


class V2SmbTestSaveRequest(BaseModel):
    win_default_inputs_dir: Optional[str] = None
    win_default_outputs_dir: Optional[str] = None
    linux_default_inputs_dir: Optional[str] = None
    linux_default_outputs_dir: Optional[str] = None
    linux_default_temp_dir: Optional[str] = None
    smb_username: Optional[str] = None
    smb_password: Optional[str] = None


@fastapi_app.post("/api/v2/settings/test_smb_and_save")
def api_v2_test_smb_and_save(req: V2SmbTestSaveRequest):
    for fld in (
        "win_default_inputs_dir",
        "win_default_outputs_dir",
        "linux_default_inputs_dir",
        "linux_default_outputs_dir",
        "linux_default_temp_dir",
        "smb_username",
        "smb_password",
    ):
        val = getattr(req, fld, None)
        if fld == "smb_password" and val == mc.SECRET_MASK:
            continue   # UI poslalo masku -> heslo se nemění
        if val is not None:
            if fld.startswith("win_"):
                cleaned = mc.normalize_win_share_path(val)   # NAS\Video -> \\NAS\Video
            else:
                cleaned = mc.sanitize_path(val) if fld.endswith("_dir") else str(val).strip()
            setattr(mc.AppState, fld, cleaned)
    mc.save_manager_config()

    smb_u = mc.AppState.smb_username or ""
    smb_p = mc.AppState.smb_password or ""
    win_in_res = mc.test_smb_unc_path(mc.AppState.win_default_inputs_dir or "", smb_u, smb_p, need_write=False)
    win_out_res = mc.test_smb_unc_path(mc.AppState.win_default_outputs_dir or "", smb_u, smb_p, need_write=True)
    tmpl_note = mc.T("smb_test_linux_template_only")
    lin_in_res = {"path": mc.AppState.linux_default_inputs_dir or "", "ok": True, "skipped": True, "detail": tmpl_note}
    lin_out_res = {"path": mc.AppState.linux_default_outputs_dir or "", "ok": True, "skipped": True, "detail": tmpl_note}

    mgr_in = mc.get_manager_inputs_dir()
    mgr_out = mc.get_manager_outputs_dir()
    in_ok = os.path.exists(mgr_in)
    out_ok = os.path.exists(mgr_out) and os.access(mgr_out, os.W_OK)
    all_ok = bool(win_in_res.get("ok") and win_out_res.get("ok"))
    mc.append_manager_log(mc.T(
        "api_smb_test_result",
        "OK" if all_ok else "FAIL",
        win_in_res.get("detail", ""),
        win_out_res.get("detail", "")
    ))

    return {
        "ok": all_ok,
        "saved": True,
        "win_in": win_in_res,
        "win_out": win_out_res,
        "lin_in": lin_in_res,
        "lin_out": lin_out_res,
        "manager_inputs_ok": in_ok,
        "manager_outputs_ok": out_ok,
        "settings": {
            "win_default_inputs_dir": mc.AppState.win_default_inputs_dir,
            "win_default_outputs_dir": mc.AppState.win_default_outputs_dir,
            "linux_default_inputs_dir": mc.AppState.linux_default_inputs_dir,
            "linux_default_outputs_dir": mc.AppState.linux_default_outputs_dir,
            "linux_default_temp_dir": mc.AppState.linux_default_temp_dir,
            "smb_username": mc.AppState.smb_username,
            "smb_password": mc.mask_secret(mc.AppState.smb_password),
        },
    }


# ==============================================================================
# NOVÉ ÚLOHY (2.16, BETA): výběr zdrojů v Inputs, jejich načtení a sken HandBrake na Manageru (prep.py)
# ==============================================================================
PREP_MAX_PATHS = 500
PREP_MAX_IDS = 5000


class PrepAddData(BaseModel):
    paths: List[str] = []
    recursive: bool = True


class PrepIdsData(BaseModel):
    ids: List[int] = []
    all: bool = False


class PrepSettingsData(BaseModel):
    parallel: Optional[int] = None
    default_preset: Optional[str] = None
    interlace_auto: Optional[bool] = None
    deint_filter: Optional[str] = None      # 2.16.0-dev.15: filtr pro prokládaný zdroj (bwdif / yadif / decomb)
    deint_preset: Optional[str] = None
    comb_detect: Optional[str] = None


class PrepFoldersData(BaseModel):
    rels: List[str] = []


@fastapi_app.get("/api/v2/prep/browse")
def api_v2_prep_browse(path: str = "", nearest: bool = False):
    """Obsah složky v Inputs pro výběr zdroje (jen uvnitř Inputs, soubory i složky disků). nearest = když složka už
    neexistuje, nejbližší nadřazená (2.16.0-dev.26)."""
    try:
        return prep.browse(path, nearest)
    except ValueError as e:
        return JSONResponse({"ok": False, "detail": str(e)[:200]}, status_code=400)


@fastapi_app.post("/api/v2/prep/folders")
def api_v2_prep_folders(data: PrepFoldersData):
    """Velikost a obsah složek z výběru zdrojů (počítá se na pozadí; web se ptá, dokud nejsou všechny spočítané)."""
    return prep.folder_infos(data.rels or [])


@fastapi_app.post("/api/v2/prep/add")
def api_v2_prep_add(data: PrepAddData):
    if len(data.paths or []) > PREP_MAX_PATHS:
        return JSONResponse({"ok": False, "detail": "too_many_paths"}, status_code=400)
    return prep.add_sources([str(p)[:1000] for p in (data.paths or [])], recursive=bool(data.recursive))


@fastapi_app.get("/api/v2/prep/sources")
def api_v2_prep_sources(since: int = 0):
    svc.note_web()                               # otevřená Příprava: workery se ptají na skeny častěji (2.16.0-dev.19)
    res = prep.list_sources(since)
    res["grain"] = prep_grain.live()             # kde se právě měří zrno (2.20.0-dev.1)
    res["roles"] = prep_roles.live()             # a porovnává zvuk stop (2.20.0-dev.3)
    res["size"] = size_test.live()               # a měří velikost na ukázkách (2.20.0-dev.19)
    res["grain_eps"] = prep_grain.SERIES_N       # kolik dílů série se měří (postup u řádku série, 2.20.0-dev.17)
    res["task"] = je.task_view()                 # hromadná akce na pozadí – i pro jiný prohlížeč a obnovenou stránku
    try:
        res["drafts"] = je.drafts_by_source()
    except Exception:
        res["drafts"] = {}
    return res


@fastapi_app.get("/api/v2/prep/sources/{sid}")
def api_v2_prep_source_detail(sid: int):
    svc.note_view(sid)                            # otevřený detail má přednost u servisních úloh (2.16.0-dev.6)
    d = prep.source_detail(sid)
    if d is None:
        return JSONResponse({"ok": False, "detail": "not_found"}, status_code=404)
    try:
        d["tlist"] = je.titles_view(sid)          # seznam titulů disku se zaškrtáváním (2.16.0-dev.5)
    except Exception as e:
        mc.logger.warning(f"prep titles view {sid}: {e}")
        d["tlist"] = None
    return {"ok": True, "source": d}


class PrepTitleData(BaseModel):
    key: str
    on: Optional[bool] = None
    kind: Optional[str] = None
    name: Optional[str] = None
    edition: Optional[str] = None
    pa: Optional[str] = None
    confirm: bool = False


class PrepVersionsData(BaseModel):
    keys: List[str] = []
    confirm: bool = False


class PrepBonusOfData(BaseModel):
    film_id: Optional[int] = None
    confirm: bool = False


def _titles_res(res):
    if res.get("ok"):
        return res
    return JSONResponse(res, status_code=409 if res.get("error") == "confirm" else 400)


@fastapi_app.post("/api/v2/prep/titles/{sid}")
def api_v2_prep_titles_set(sid: int, data: PrepTitleData):
    """Seznam titulů disku (2.16.0-dev.5): zaškrtnout / odškrtnout titul (= úloha), druh a název bonusu, edice verze
    filmu, Přehrát vše jako celek nebo po scénách. Odškrtnutí ručně upravené úlohy chce potvrzení (confirm)."""
    return _titles_res(je.titles_set(sid, str(data.key or "")[:40], on=data.on,
                                     kind=(str(data.kind)[:30] if data.kind is not None else None),
                                     name=(str(data.name)[:200] if data.name is not None else None),
                                     edition=(str(data.edition)[:120] if data.edition is not None else None),
                                     pa=data.pa if data.pa in ("whole", "scenes") else None, confirm=bool(data.confirm)))


@fastapi_app.post("/api/v2/prep/titles/{sid}/versions")
def api_v2_prep_titles_versions(sid: int, data: PrepVersionsData):
    """Na disku je víc verzí filmu: které převést (každá verze = úloha, edice podle šablony názvů)."""
    return _titles_res(je.titles_versions(sid, [str(k)[:40] for k in (data.keys or [])][:50], confirm=bool(data.confirm)))


@fastapi_app.post("/api/v2/prep/titles/{sid}/bonus_of")
def api_v2_prep_titles_bonus_of(sid: int, data: PrepBonusOfData):
    """Bonusový disk k filmu (film_id None = zrušit): tituly disku jsou bonusy filmu, ukládají se do jeho složky."""
    return _titles_res(je.set_bonus_of(sid, data.film_id, confirm=bool(data.confirm)))


class PrepSeriesData(BaseModel):
    on: Optional[bool] = None
    show: Optional[str] = None
    year: Optional[Union[str, int]] = None
    season: Optional[Union[str, int]] = None
    first: Optional[Union[str, int]] = None
    ep_key: Optional[str] = None
    ep_no: Optional[Union[str, int]] = None
    preset: Optional[str] = None
    confirm: bool = False


@fastapi_app.post("/api/v2/prep/titles/{sid}/series")
def api_v2_prep_titles_series(sid: int, data: PrepSeriesData):
    """Seriál na disku (2.16.0-dev.11): přepnout Film / Seriál (rozpracované úlohy zdroje se zahodí – ručně upravené
    s potvrzením), název seriálu, rok, série, první díl, číslo dílu a Preset dílů."""
    def cut(v, n):
        return None if v is None else str(v)[:n]
    return _titles_res(je.series_set(sid, on=data.on, show=cut(data.show, 200), year=cut(data.year, 8),
                                     season=cut(data.season, 4), first=cut(data.first, 5), ep_key=cut(data.ep_key, 40),
                                     ep_no=cut(data.ep_no, 5), preset=cut(data.preset, 220), confirm=bool(data.confirm)))


@fastapi_app.post("/api/v2/prep/rescan")
def api_v2_prep_rescan(data: PrepIdsData):
    ids = (data.ids or [])[:PREP_MAX_IDS]
    prep_grain.retry_failed(ids, all_flag=bool(data.all))          # nepovedené měření zrna a zvuku zkusit znovu
    prep_roles.retry_failed(ids, all_flag=bool(data.all))
    return prep.rescan(ids, all_flag=bool(data.all))


@fastapi_app.post("/api/v2/prep/remove")
def api_v2_prep_remove(data: PrepIdsData):
    ids = (data.ids or [])[:PREP_MAX_IDS]
    res = prep.remove(ids, all_flag=bool(data.all))
    try:
        je.forget_orphans()                       # rozpracované úlohy odebraných zdrojů pryč (odeslané zůstanou)
    except Exception as e:
        mc.logger.warning(f"prep remove drafts failed: {e}")
    return res


@fastapi_app.post("/api/v2/prep/cancel")
def api_v2_prep_cancel(data: PrepIdsData):
    return prep.cancel((data.ids or [])[:PREP_MAX_IDS], all_flag=bool(data.all))


@fastapi_app.post("/api/v2/prep/settings")
def api_v2_prep_settings(data: PrepSettingsData):
    """Nastavení Nových úloh: skenů najednou, výchozí preset pro filmy, prokládání (filtr rovnou zapnout)."""
    res = {"ok": True}
    if data.parallel is not None:
        res.update(prep.set_parallel(data.parallel))
    if data.default_preset is not None:
        v = str(data.default_preset)[:200]
        if v in ("auto", "manual") or (re.match(r"^(hbc|hb|user):.+$", v) and je.get_preset(v)[0] is not None):
            mc.AppState.prep_default_preset = v
        else:
            return JSONResponse({"ok": False, "detail": "bad_preset"}, status_code=400)
    if data.interlace_auto is not None:
        mc.AppState.prep_interlace_auto = bool(data.interlace_auto)
    di_set = any(x is not None for x in (data.deint_filter, data.deint_preset, data.comb_detect))
    if di_set:
        cur = je.deint_settings()
        if data.deint_filter is not None and str(data.deint_filter) != cur["filter"]:
            cur["preset"] = "default"                # jiný filtr má jiné předvolby
        di = prep_rules.sanitize_deint({"filter": data.deint_filter if data.deint_filter is not None else cur["filter"],
                                        "preset": data.deint_preset if data.deint_preset is not None else cur["preset"],
                                        "comb": data.comb_detect if data.comb_detect is not None else cur["comb"]})
        mc.AppState.prep_deint_filter, mc.AppState.prep_deint_preset, mc.AppState.prep_comb_detect = di["filter"], di["preset"], di["comb"]
    if data.default_preset is not None or data.interlace_auto is not None or di_set:
        mc.save_manager_config()
    res.update({"default_preset": mc.AppState.prep_default_preset, "interlace_auto": bool(mc.AppState.prep_interlace_auto),
                "deint": je.deint_settings()})
    return res


# ------------------------------------------------------------------------------
# Nové úlohy (2.16.0-dev.7): náhledy – 3 snímky u titulu v seznamu titulů, 10 snímků v editoru, Původní / Po převodu
# ve skutečném rozlišení (prep_frames.py). Snímky dělá servisní úloha „frames“ (worker), jinak Manager.
# ------------------------------------------------------------------------------
class PrepFramesData(BaseModel):
    sid: Optional[int] = None                 # seznam titulů: zdroj + klíč titulu
    key: Optional[str] = None
    draft: Optional[int] = None               # editor: rozpracovaná úloha …
    job: Optional[int] = None                 # … nebo čekající úloha ve Frontě
    retry: bool = False


class PrepFramesViewData(BaseModel):
    draft: Optional[int] = None
    job: Optional[int] = None
    i: int = 0
    view: str = "source"
    geo: Optional[dict] = None
    task: Optional[dict] = None               # view = enc: úloha, jak je teď v editoru (i neuložená)
    retry: bool = False


def _frames_spec(data) -> tuple:
    if data.draft is not None:
        return prep_frames.spec_for_draft(int(data.draft)), "editor"
    if data.job is not None:
        return prep_frames.spec_for_job(int(data.job)), "editor"
    if data.sid is not None and data.key:
        return prep_frames.spec_for_title(int(data.sid), str(data.key)[:40]), "list"
    return {"error": "not_found"}, "list"         # bez zdroje i úlohy není z čeho náhled udělat


@fastapi_app.post("/api/v2/prep/frames")
def api_v2_prep_frames(data: PrepFramesData):
    """Náhledy titulu (seznam titulů: sid + key) nebo úlohy v editoru (draft / job). Stav ready / pending / error /
    none; web se ptá znovu, dokud se připravují."""
    spec, fset = _frames_spec(data)
    return prep_frames.request(spec, fset, retry=bool(data.retry))


@fastapi_app.post("/api/v2/prep/frames/view")
def api_v2_prep_frames_view(data: PrepFramesViewData):
    """Snímek editoru ve skutečném rozlišení: zdroj (source), výsledek podle úlohy složený ze snímku zdroje (result), nebo opravdu převedený
    workerem (enc, 2.20.0-dev.10)."""
    spec, _ = _frames_spec(PrepFramesData(draft=data.draft, job=data.job))
    if data.view == "enc":
        item = je.try_item(data.draft, data.job, data.task) if not spec.get("error") else {}
        return prep_frames.encoded(spec, int(data.i), item, (f"d{data.draft}" if data.draft is not None else f"j{data.job}"), bool(data.retry))
    return prep_frames.view(spec, int(data.i), str(data.view or "")[:10], data.geo if isinstance(data.geo, dict) else {})


class PrepSampleData(PrepFramesData):
    i: int = 0
    audio: int = 0                            # číslo stopy v HandBrake, 0 = bez zvuku
    sub: int = 0                              # titulky přímo do obrazu, 0 = bez
    forced: bool = False
    geo: Optional[dict] = None


@fastapi_app.post("/api/v2/prep/sample")
def api_v2_prep_sample(data: PrepSampleData):
    """Ukázka se zvukem (2.20.0-dev.12): 25 s filmu od místa náhledu i pro přehrání v prohlížeči, s vybranou stopou a titulky v obraze."""
    spec, fset = _frames_spec(data)
    who = f"c{data.sid}" if fset == "list" else f"c{data.draft or 0}-{data.job or 0}"
    return prep_frames.sample(spec, fset, int(data.i), {"audio": data.audio, "sub": data.sub, "forced": data.forced, "geo": data.geo}, who, bool(data.retry))


class PrepSizeData(BaseModel):
    draft: Optional[int] = None
    job: Optional[int] = None
    task: Optional[dict] = None               # neuložené změny z editoru
    act: str = "state"                        # state / run / add / more / stop / drop (size_test.act)
    sig: str = ""
    add: Optional[List[dict]] = None          # nastavení k porovnání (nejvýš šest): {"preset": "" = podle úlohy, "rf", "pre": předvolba kodéru}


@fastapi_app.post("/api/v2/prep/size")
def api_v2_prep_size(data: PrepSizeData):
    """Velikost souboru podle ukázek (2.20.0-dev.16): tabulka vyzkoušených nastavení filmu a příkazy k měření. Měří worker na pozadí, i po zavření editoru."""
    spec, _ = _frames_spec(PrepFramesData(draft=data.draft, job=data.job))
    if spec.get("error"):
        return {"ok": False, "err": spec["error"]}
    item, pk, pn, scan = je.size_item(data.draft, data.job, data.task)
    if not isinstance(item.get("Task"), dict):
        return {"ok": False, "err": "not_found"}
    if data.act != "state":
        more = []
        for x in (data.add or [])[:6] if data.act == "add" else []:
            try:
                it, k, n = je.size_variant(data.draft, data.job, item, pk, pn, x)
            except ValueError as e:
                return {"ok": False, "err": str(e)[:60]}
            more.append((it, k, n))
        r = size_test.act(spec, item, pk, pn, data.act, data.sig[:40], scan, more)
        if not r.get("ok"):
            return r
    return size_test.state(spec, item, pk, pn)


class PrepSizeBulkData(BaseModel):
    draft_ids: List[int] = []
    stop: bool = False


@fastapi_app.post("/api/v2/prep/size/bulk")
def api_v2_prep_size_bulk(data: PrepSizeBulkData):
    """Změřit velikost víc úloh najednou (2.20.0-dev.19): každá z 12 míst filmu, na pozadí. n = kolik se jich měří, skip = co změřit nejde nebo už je."""
    n = skip = 0
    for i in dict.fromkeys(data.draft_ids[:200]):
        spec, _ = _frames_spec(PrepFramesData(draft=i))
        item, pk, pn, scan = je.size_item(i, None, None) if not spec.get("error") else ({}, "", "", {})
        if not isinstance(item.get("Task"), dict) or (not data.stop and (je.est_facts(item, pn).get("br") is not None or size_test.measured(spec, item) >= 12)):
            skip += 1
            continue
        if not data.stop and not prep_frames._try_workers(item):
            return {"ok": False, "err": prep_frames.try_err(), "n": n, "skip": skip}
        size_test.act(spec, item, pk, pn, "stop") if data.stop else size_test.start(spec, item, pk, pn, 1, scan)
        n += 1
    return {"ok": True, "n": n, "skip": skip}


@fastapi_app.get("/api/v2/prep/frames/usage")
def api_v2_prep_frames_usage():
    return prep_frames.usage(force=True)


@fastapi_app.post("/api/v2/prep/frames/clear")
def api_v2_prep_frames_clear():
    """Vymazat náhledy (Nastavení → Nové úlohy, dvě kliknutí) – jen mezipaměť náhledů."""
    return prep_frames.clear()


@fastapi_app.get("/api/v2/prep/frames/{key}/{name}")
def api_v2_prep_frames_file(key: str, name: str):
    p = prep_frames.file_path(key, name)
    if not p:
        return JSONResponse({"ok": False, "detail": "not_found"}, status_code=404)
    return FileResponse(p, media_type="video/mp4" if p.endswith(".mp4") else "image/jpeg", headers={"Cache-Control": "private, max-age=604800, immutable"})


# ------------------------------------------------------------------------------
# Nové úlohy (2.16.0-dev.3): presety, editor úlohy, do fronty, úprava čekající úlohy (job_editor.py)
# ------------------------------------------------------------------------------
class EdOpenData(BaseModel):
    source_id: int
    title: Optional[int] = None
    preset_key: Optional[str] = ""
    new: bool = False
    draft_id: Optional[int] = None      # konkrétní rozpracovaná úloha zdroje (verze 1080p …, 2.16.0-dev.4)


class EdTaskData(BaseModel):
    task: Optional[dict] = None
    out_name: Optional[str] = None
    dts_mode: Optional[str] = ""
    changed: Optional[str] = ""
    preset_key: Optional[str] = None
    title: Optional[int] = None
    token: Optional[str] = ""
    force: bool = False
    rebuild: bool = False                         # jiný preset / titul → úloha se sestaví znovu
    rebuilt_item: Optional[dict] = None
    addons: Optional[dict] = None                 # ruční doplňky HB Clusteru (LPCM 1:1, vynucené, prázdné titulky – dev.14)


class PresetSaveData(BaseModel):
    name: str
    task: Optional[dict] = None
    base_key: Optional[str] = ""
    replace_key: Optional[str] = ""
    description: Optional[str] = ""


class PresetKeyData(BaseModel):
    key: str
    name: Optional[str] = ""


class PresetKeysData(BaseModel):
    keys: List[str] = []


PRESET_MAX_EXPORT = 300


@fastapi_app.get("/api/v2/presets")
def api_v2_presets():
    return je.list_presets()


@fastapi_app.get("/api/v2/presets/item")
def api_v2_preset_item(key: str):
    d, meta = je.get_preset(key)
    if d is None:
        return JSONResponse({"ok": False, "detail": "not_found"}, status_code=404)
    return {"ok": True, "preset": d, "meta": meta}


class PresetOptsData(BaseModel):
    key: str
    addons: Optional[Dict] = None
    rules: Optional[Dict] = None


@fastapi_app.post("/api/v2/presets/opts")
def api_v2_presets_opts(data: PresetOptsData):
    """Okno presetu (2.16.0-dev.17, R14): výjimky jen pro tento preset – doplňky HB Clusteru a pravidla stop."""
    res = je.set_preset_opts(str(data.key or "")[:220], data.addons, data.rules)
    return res if res.get("ok") else JSONResponse(res, status_code=400)


@fastapi_app.post("/api/v2/presets/share_langs")
def api_v2_presets_share_langs(data: PresetKeyData):
    """Okno presetu (2.16.0-dev.24): jazyky a pořadí zvuku tohoto presetu do Nastavení a do všech ostatních presetů."""
    res = je.share_preset_langs(str(data.key or "")[:220])
    return res if res.get("ok") else JSONResponse(res, status_code=400)


@fastapi_app.post("/api/v2/presets/import")
def api_v2_presets_import(file: UploadFile = File(...), replace: bool = False):
    raw = file.file.read(je.ps.MAX_IMPORT_BYTES + 1)
    res = je.import_presets(raw, bool(replace))
    if not res.get("ok"):
        return JSONResponse(res, status_code=400)
    return res


@fastapi_app.post("/api/v2/presets/export")
def api_v2_presets_export(data: PresetKeysData):
    keys = [str(k)[:300] for k in (data.keys or [])][:PRESET_MAX_EXPORT]
    doc = je.export_presets(keys)
    names = [p.get("PresetName") for f in doc.get("PresetList") or [] for p in f.get("ChildrenArray") or []]
    fn = (names[0] if len(names) == 1 else "presets") + ".json"
    return Response(content=json.dumps(doc, ensure_ascii=False, indent=2).encode("utf-8"), media_type="application/json",
                    headers={"Content-Disposition": _safe_content_disposition(fn)})


@fastapi_app.post("/api/v2/presets/save")
def api_v2_presets_save(data: PresetSaveData):
    res = je.save_preset(data.name, data.task or {}, data.base_key or "", data.replace_key or "", data.description or "")
    return res if res.get("ok") else JSONResponse(res, status_code=400)


@fastapi_app.post("/api/v2/presets/rename")
def api_v2_presets_rename(data: PresetKeyData):
    res = je.rename_preset(data.key, data.name or "")
    return res if res.get("ok") else JSONResponse(res, status_code=400)


@fastapi_app.post("/api/v2/presets/delete")
def api_v2_presets_delete(data: PresetKeyData):
    res = je.delete_preset(data.key)
    return res if res.get("ok") else JSONResponse(res, status_code=400)


@fastapi_app.get("/api/v2/editor/options")
def api_v2_editor_options():
    return je.options()


@fastapi_app.get("/api/v2/editor/encoder")
def api_v2_editor_encoder(id: str):
    return je.encoder_options(str(id)[:40])


@fastapi_app.post("/api/v2/prep/draft")
def api_v2_prep_draft_open(data: EdOpenData):
    res = je.draft_open(data.source_id, data.title, data.preset_key or "", bool(data.new), draft_id=data.draft_id)
    return res if res.get("ok") else JSONResponse(res, status_code=400)


@fastapi_app.post("/api/v2/prep/draft/{did}/update")
def api_v2_prep_draft_update(did: int, data: EdTaskData):
    if data.rebuild:
        res = je.draft_rebuild(did, data.preset_key, data.title)
    else:
        res = je.draft_update(did, data.task or {}, data.out_name, data.dts_mode or "", data.changed or "",
                              data.preset_key or None, addons=data.addons)
    return res if res.get("ok") else JSONResponse(res, status_code=400)


@fastapi_app.post("/api/v2/prep/draft/{did}/queue")
def api_v2_prep_draft_queue(did: int, data: EdTaskData):
    if data.task:
        upd = je.draft_update(did, data.task, data.out_name, data.dts_mode or "", "", addons=data.addons)
        if not upd.get("ok"):
            return JSONResponse(upd, status_code=400)
    res = je.draft_queue(did, bool(data.force))
    return res if res.get("ok") else JSONResponse(res, status_code=409 if res.get("error") == "checks" else 400)


@fastapi_app.post("/api/v2/prep/draft/{did}/delete")
def api_v2_prep_draft_delete(did: int):
    """Odebrat (2.16.0-dev.15, R7): titul disku se odškrtne trvale, verze 1080p zmizí, hlavní úloha = Vrátit výchozí."""
    res = je.draft_delete(did)
    return res if res.get("ok") else JSONResponse(res, status_code=409 if res.get("error") == "confirm" else 400)


@fastapi_app.post("/api/v2/prep/drafts/remove")
def api_v2_prep_drafts_remove(data: PrepIdsData):
    """Koš v liště výběru: jen vybrané úlohy (2.17.0-dev.13); celé zdroje odebírá /api/v2/prep/remove."""
    res = je.drafts_remove((data.ids or [])[:PREP_MAX_IDS])
    return res if res.get("ok") else JSONResponse(res, status_code=404)


@fastapi_app.post("/api/v2/prep/draft/{did}/reset")
def api_v2_prep_draft_reset(did: int):
    """Vrátit výchozí (2.16.0-dev.15, R7): úloha znovu z výchozího presetu a pravidel stop, titul zůstane zaškrtnutý."""
    res = je.draft_reset(did)
    return res if res.get("ok") else JSONResponse(res, status_code=404)


@fastapi_app.post("/api/v2/prep/draft/{did}/reviewed")
def api_v2_prep_draft_reviewed(did: int):
    """Editor rozpracované úlohy zavřen: úloha je zkontrolovaná (mírné důvody ke kontrole pominou, 2.16.0-dev.4)."""
    res = je.draft_reviewed(did)
    return res if res.get("ok") else JSONResponse(res, status_code=404)


class PrepMultiData(BaseModel):
    draft_ids: List[int] = []


@fastapi_app.post("/api/v2/prep/multi")
def api_v2_prep_multi(data: PrepMultiData):
    """Upravit vybrané (2.16.0-dev.17, N1): současné hodnoty vybraných rozpracovaných úloh (stejné / různé)."""
    res = je.multi_open((data.draft_ids or [])[:PREP_MAX_IDS])
    return res if res.get("ok") else JSONResponse(res, status_code=400)


class PrepMultiApplyData(BaseModel):
    draft_ids: List[int] = []
    set: Dict = {}
    remember: Optional[Dict] = None
    background: bool = False       # 2.17.0-dev.4


@fastapi_app.post("/api/v2/prep/multi/apply")
def api_v2_prep_multi_apply(data: PrepMultiApplyData):
    """Upravit vybrané (2.16.0-dev.17, N1): uloží jen změněná pole (preset, RF, předvolba kodéru, filtry, ořez, omezení
    rozměru, výběr stop, doplňky HB Clusteru, zkontrolováno); remember = {show, season} – i pro díly načtené později."""
    rem = data.remember if isinstance(data.remember, dict) else None
    if rem is not None:
        se = rem.get("season")
        rem = {"show": str(rem.get("show") or "")[:300],
               "season": int(se) if str(se if se is not None else "").isdigit() else None}
    dids, opts = (data.draft_ids or [])[:PREP_MAX_IDS], data.set or {}
    if data.background:
        res = je.task_start("multi", "multi", None, lambda: je.multi_apply(dids, opts, rem), n=len(dids))
        return res if res.get("ok") else JSONResponse(res, status_code=409)
    res = je.multi_apply(dids, opts, rem)
    return res if res.get("ok") else JSONResponse(res, status_code=400)


class PrepGroupData(BaseModel):
    show: str
    season: Optional[int] = None


@fastapi_app.post("/api/v2/prep/group/forget")
def api_v2_prep_group_forget(data: PrepGroupData):
    """Zapomenout zapamatované nastavení dílů série / seriálu (2.16.0-dev.17) – úlohy zůstanou, jak jsou."""
    return je.group_forget(str(data.show or "")[:300], data.season)


class PrepAgainData(BaseModel):
    keys: List[str] = []


@fastapi_app.post("/api/v2/prep/titles/{sid}/again")
def api_v2_prep_titles_again(sid: int, data: PrepAgainData):
    """Převést znovu u disku se seriálem (2.16.0-dev.17, N1): nové rozpracované úlohy vybraných dílů a bonusů."""
    return _titles_res(je.titles_again(sid, [str(k)[:40] for k in (data.keys or [])][:200]))


@fastapi_app.post("/api/v2/prep/draft/{did}/fork")
def api_v2_prep_draft_fork(did: int):
    """Editor jako HandBrake (2.16.0-dev.17, N2): další varianta odeslané úlohy – nová rozpracovaná úloha ze stejných
    hodnot (odeslaná úloha ve frontě se nemění)."""
    res = je.draft_fork(did)
    return res if res.get("ok") else JSONResponse(res, status_code=400)


@fastapi_app.post("/api/v2/prep/draft/{did}/discard")
def api_v2_prep_draft_discard(did: int):
    """Zahodit změněnou variantu, která se do fronty neposlala (zavření editoru, 2.16.0-dev.17 N2)."""
    res = je.draft_discard(did)
    return res if res.get("ok") else JSONResponse(res, status_code=400)


class PrepBulkData(BaseModel):
    action: str
    ids: List[int] = []
    draft_ids: List[int] = []
    value: Optional[Union[str, float, int]] = None
    background: bool = False       # 2.17.0-dev.4: na pozadí s průběhem (web od dev.4), bez něj jako dřív


@fastapi_app.post("/api/v2/prep/bulk")
def api_v2_prep_bulk(data: PrepBulkData):
    """Hromadné úpravy vybraných zdrojů (Nové úlohy, 2.16.0-dev.4): preset, RF, pravidla stop znovu, verze 1080p,
    název podle šablony, Do fronty (jen Připraveno, v pořadí tabulky)."""
    action, ids, dids = str(data.action or ""), (data.ids or [])[:PREP_MAX_IDS], (data.draft_ids or [])[:PREP_MAX_IDS]
    if data.background:
        # 2.17.0-dev.4: stovky úloh trvají minuty – web dostane odpověď hned a průběh si čte z /api/v2/prep/task
        if action not in je.BULK_ACTIONS:
            return JSONResponse({"ok": False, "error": "bad_action"}, status_code=400)
        res = je.task_start("bulk", action, data.value, lambda: je.bulk(action, ids, data.value, dids),
                            n=len(dids) or len(ids))
        return res if res.get("ok") else JSONResponse(res, status_code=409)
    res = je.bulk(action, ids, data.value, dids)
    return res if res.get("ok") else JSONResponse(res, status_code=400)


@fastapi_app.get("/api/v2/prep/task")
def api_v2_prep_task():
    """Hromadná akce Přípravy na pozadí (2.17.0-dev.4): probíhá (kolik z kolika), nebo výsledek té poslední."""
    return {"ok": True, "task": je.task_view()}


class PrepNamingData(BaseModel):
    naming: Dict = {}
    folder_tpl: Optional[str] = None
    episode_tpl: Optional[str] = None
    series_year: Optional[bool] = None


@fastapi_app.post("/api/v2/prep/naming_preview")
def api_v2_prep_naming_preview(data: PrepNamingData):
    """Živý náhled šablony názvů výstupu a názvu složky filmu (Nastavení → Nové úlohy, 2.16.0-dev.4 / dev.6),
    od 2.16.0-dev.15 i názvů dílů seriálu (šablona dílu, rok v názvu seriálu)."""
    return {"ok": True, "items": je.naming_preview(data.naming or {}, data.folder_tpl),
            "episodes": je.episode_preview(data.episode_tpl, data.series_year, data.naming or None)}


class PrepSeriesPresetData(BaseModel):
    show: str
    season: Optional[int] = None
    preset_key: str = ""
    background: bool = False       # 2.17.0-dev.4


@fastapi_app.post("/api/v2/prep/series")
def api_v2_prep_series(data: PrepSeriesPresetData):
    """Preset pro celý seriál nebo jednu sérii (zapamatuje se pro další díly, 2.16.0-dev.4)."""
    show, pk = str(data.show or "")[:300], str(data.preset_key or "")[:200]
    if data.background:
        res = je.task_start("series", "series", pk, lambda: je.set_series_preset(show, data.season, pk))
        return res if res.get("ok") else JSONResponse(res, status_code=409)
    res = je.set_series_preset(show, data.season, pk)
    return res if res.get("ok") else JSONResponse(res, status_code=400)


class PrepSeriesConfirmData(BaseModel):
    show: str
    season: Optional[int] = None
    lang: str = ""


@fastapi_app.post("/api/v2/prep/series/confirm")
def api_v2_prep_series_confirm(data: PrepSeriesConfirmData):
    """Potvrdit sérii (2.16.0-dev.15, R4): chybějící jazyk je u celé série v pořádku – i u dílů načtených později."""
    res = je.series_confirm(str(data.show or "")[:300], data.season, str(data.lang or "")[:8])
    return res if res.get("ok") else JSONResponse(res, status_code=400)


@fastapi_app.get("/api/v2/prep/draft/{did}/checks")
def api_v2_prep_draft_checks(did: int):
    db = SessionLocal()
    try:
        d = db.query(models.PrepItem).filter(models.PrepItem.id == int(did)).first()
        if d is None:
            return JSONResponse({"ok": False, "detail": "not_found"}, status_code=404)
        row = db.query(models.PrepSource).filter(models.PrepSource.id == d.source_id).first()
        item = json.loads(d.payload or "{}")
        src = prep.resolve_rel(row.rel_path) if row is not None else ""
        return {"ok": True, "checks": je.checks(item, d.preset_key or "", source_abs=src)}
    finally:
        db.close()


@fastapi_app.post("/api/v2/jobs/{job_id}/edit/open")
def api_v2_job_edit_open(job_id: int, data: EdTaskData):
    res = je.job_open(job_id, bool(data.force), job_assignment_lock)   # zámek přidělení jen na ověření stavu
    return res if res.get("ok") else JSONResponse(res, status_code=409)


@fastapi_app.post("/api/v2/jobs/{job_id}/edit/keep")
def api_v2_job_edit_keep(job_id: int, data: EdTaskData):
    return je.job_keep(job_id, data.token or "")


@fastapi_app.post("/api/v2/jobs/{job_id}/edit/update")
def api_v2_job_edit_update(job_id: int, data: EdTaskData):
    if data.rebuild and data.preset_key:
        res = je.job_rebuild(job_id, data.token or "", data.preset_key, out_name=data.out_name)
    else:
        res = je.job_update(job_id, data.token or "", data.task or {}, data.out_name, data.dts_mode or "",
                            data.changed or "", data.preset_key or "", data.rebuilt_item, addons=data.addons)
    return res if res.get("ok") else JSONResponse(res, status_code=409)


@fastapi_app.post("/api/v2/jobs/{job_id}/edit/save")
def api_v2_job_edit_save(job_id: int, data: EdTaskData):
    # S7 (2.16.0-dev.16, AUD-4.11): zámek přidělení drží job_save jen na ověření stavu a zápis (sestavení úlohy mimo něj)
    res = je.job_save(job_id, data.token or "", data.task or {}, data.out_name, data.dts_mode or "",
                      data.preset_key or "", data.rebuilt_item, addons=data.addons, assign_lock=job_assignment_lock)
    return res if res.get("ok") else JSONResponse(res, status_code=409)


@fastapi_app.post("/api/v2/jobs/{job_id}/edit/close")
def api_v2_job_edit_close(job_id: int, data: EdTaskData):
    return je.job_close(job_id, data.token or "")


# Dokončené → Upravit jako novou (2.16.0-dev.7): editor nad kopií hotové / chybové / zrušené úlohy, „Do fronty“ přidá
# novou úlohu s novým číslem; původní úloha se nemění
@fastapi_app.post("/api/v2/jobs/{job_id}/copy/open")
def api_v2_job_copy_open(job_id: int):
    res = je.job_copy_open(job_id)
    return res if res.get("ok") else JSONResponse(res, status_code=409)


@fastapi_app.post("/api/v2/jobs/{job_id}/copy/update")
def api_v2_job_copy_update(job_id: int, data: EdTaskData):
    if data.rebuild and data.preset_key:
        res = je.job_rebuild(job_id, data.token or "", data.preset_key, copy_mode=True, out_name=data.out_name)
    else:
        res = je.job_update(job_id, data.token or "", data.task or {}, data.out_name, data.dts_mode or "",
                            data.changed or "", data.preset_key or "", data.rebuilt_item, copy_mode=True,
                            addons=data.addons)
    return res if res.get("ok") else JSONResponse(res, status_code=409)


@fastapi_app.post("/api/v2/jobs/{job_id}/copy/queue")
def api_v2_job_copy_queue(job_id: int, data: EdTaskData):
    res = je.job_copy_queue(job_id, data.token or "", data.task or {}, data.out_name, data.dts_mode or "",
                            data.preset_key or "", data.rebuilt_item, bool(data.force), addons=data.addons)
    return res if res.get("ok") else JSONResponse(res, status_code=409 if res.get("error") in ("checks", "lock_lost", "not_finished") else 400)


@fastapi_app.post("/api/v2/jobs/{job_id}/copy/keep")
def api_v2_job_copy_keep(job_id: int, data: EdTaskData):
    return je._copy_keep(data.token or "", job_id)


@fastapi_app.post("/api/v2/jobs/{job_id}/copy/close")
def api_v2_job_copy_close(job_id: int, data: EdTaskData):
    return je.job_copy_close(data.token or "")


# ==============================================================================
# HTTP RELAY ENDPOINTY PRO WORKERY MIMO LOKÁLNÍ NAS (16MB STREAMING + SIZE AUDIT)
# ==============================================================================
RELAY_DOWNLOAD_STATUSES = ("IN_PROGRESS", "STAGING", "PREMUX")


def _safe_content_disposition(filename: str) -> str:
    raw = os.path.basename(str(filename or "file.bin").replace("\\", "/"))
    ascii_fn = re.sub(r'[^A-Za-z0-9._ -]', '_', raw).strip() or "file.bin"
    utf8_fn = urllib.parse.quote(raw, safe="")
    return f"attachment; filename=\"{ascii_fn}\"; filename*=UTF-8''{utf8_fn}"


def _verify_relay_source_owner(job, request: Request, worker_name: str):
    hdr_name = urllib.parse.unquote(request.headers.get("x-hb-worker-name") or "")[:80]
    bname = getattr(request.state, "worker_bound_name", "") or ""
    eff_w = bname or hdr_name or worker_name
    if (
        job.status not in RELAY_DOWNLOAD_STATUSES
        or not job.worker_name
        or (eff_w and job.worker_name != eff_w)
        or (worker_name and job.worker_name != worker_name)
    ):
        mc.append_manager_log(
            mc.T("sec_log_relay_src", job.id, eff_w or '?', job.status, job.worker_name or '-')
        )
        raise HTTPException(status_code=403, detail="relay_download_not_allowed")


def _relay_subtitles(job, src_file: str) -> dict:
    """Titulky ze souboru přidané v editoru: cesta vůči složce filmu → soubor. Worker bez složek si je musí stáhnout
    s filmem (2.16.0-dev.20, dřív je vynechal); u disku leží uvnitř jeho složky a stáhnou se s ním."""
    root, out = os.path.dirname(src_file), {}
    for t in mc.unwrap_job_payload_nodes(job.hb_json_payload)[1].get("SubtitleTracks") or []:
        rel = str(t.get("SrtRel") or "") if isinstance(t, dict) else ""
        p = os.path.normpath(os.path.join(root, rel))
        if rel and not os.path.isabs(rel) and mc.is_path_within(root, p) and os.path.isfile(p) and p != src_file:
            out[os.path.relpath(p, root).replace(os.sep, "/")] = p
    return out


_relay_part_told = OrderedDict()      # úloha → True: v logu už je, že se z disku posílá jen vybraný titul


def _relay_disc_part(job, root: str):
    """Worker bez sdílených složek si ze složky disku stáhne jen titul úlohy (2.20.0-dev.11): u Blu-ray klipy jeho playlistu, u DVD soubory VOB
    jeho sady titulů. Popisy disku (playlisty, IFO) jdou vždycky všechny, podle nich HandBrake tituly čísluje. Vrací funkci
    (cesta v disku) → nepotřebuje ho, nebo None = poslat celý disk (nejistý nebo neobvyklý disk, jiný úhel kamery)."""
    import source_check as sck
    try:
        pl, jn = mc.unwrap_job_payload_nodes(job.hb_json_payload)
        if int(jn.get("Angle") or 1) > 1:
            return None
        vts = root if os.path.basename(root.rstrip("/\\")).upper() == "VIDEO_TS" else sck.find(root, "VIDEO_TS")
        if vts:
            n = int(mc.extract_title_and_range_from_job_node(jn, pl)[0])
            with open(sck.find(vts, "VIDEO_TS.IFO"), "rb") as f:
                ifo = f.read(4 << 20)
            at = int.from_bytes(ifo[196:200], "big") * 2048          # tabulka titulů disku (TT_SRPT), 12 bajtů na titul
            if ifo[:12] != b"DVDVIDEO-VMG" or not 1 <= n <= int.from_bytes(ifo[at:at + 2], "big"):
                return None
            keep = f"VTS_{ifo[at + 8 + 12 * (n - 1) + 6]:02d}_"
            if not any(e.name.upper().startswith(keep) and e.name.upper().endswith(".VOB") for e in os.scandir(vts)):
                return None
            return lambda rel: rel.upper().rsplit("/", 1)[-1].endswith(".VOB") and not rel.upper().rsplit("/", 1)[-1].startswith((keep, "VIDEO_TS."))
        bd = sck.find(root, "BDMV") or root
        with open(sck.find(sck.find(bd, "PLAYLIST"), prep._premux_title_key(None, job.hb_json_payload) + ".MPLS"), "rb") as f:
            clips = {c.decode() for c in re.findall(rb"(\d{5})M2TS", f.read(1 << 20))}     # i klipy vedlejších cest a úhlů
        have = {e.name.upper()[:5] for e in os.scandir(sck.find(bd, "STREAM")) if e.name.upper().endswith(".M2TS")}
        if not clips or not clips <= have:
            return None
        return lambda rel: bool(re.search(r"(?:^|/)STREAM/(?:SSIF/|(?!(?:" + "|".join(sorted(clips)) + r")\.)[^/]*\.M2TS$)", rel.upper()))
    except (OSError, KeyError, TypeError, ValueError, IndexError):
        return None


@fastapi_app.get("/api/jobs/{job_id}/relay_source_info")
def relay_get_source_info(job_id: int, request: Request, worker_name: str = ""):
    _guard_worker_name(request, worker_name)
    with db_scope() as db:
        job = db.query(models.Job).filter(models.Job.id == job_id).first()
        if not job:
            raise HTTPException(status_code=404, detail="Job not found")
        _verify_relay_source_owner(job, request, worker_name)
        if worker_name:
            mc.active_workers[worker_name] = time.time()
        mc.job_heartbeats[job_id] = time.time()
        orig_s = job.source_path or mc.extract_orig_source_from_payload(job.hb_json_payload)
        full_p, _, found = mc.resolve_input_path_smart(orig_s, mc.get_manager_inputs_dir())
        if not found or not os.path.exists(full_p):
            raise HTTPException(status_code=404, detail="Source not found on Manager")

        if os.path.isfile(full_p):
            sz = os.path.getsize(full_p)
            bn = os.path.basename(full_p)
            return {"ok": True, "is_dir": False, "base_name": bn, "total_bytes": sz, "files": [{"rel_path": bn, "size": sz}],
                    "subtitles": [{"rel_path": r, "size": os.path.getsize(p)} for r, p in _relay_subtitles(job, full_p).items()]}

        files_out, tot_b, skipped = [], 0, 0
        useless = _relay_disc_part(job, full_p)
        for root_d, _, fns in os.walk(full_p):
            for f in fns:
                fp = os.path.join(root_d, f)
                if not os.path.islink(fp) and os.path.isfile(fp):
                    fsz = os.path.getsize(fp)
                    rel_f = os.path.relpath(fp, full_p).replace("\\", "/")
                    if useless is not None and useless(rel_f):
                        skipped += fsz
                        continue
                    files_out.append({"rel_path": rel_f, "size": fsz})
                    tot_b += fsz
        if skipped > 100 * 1024 ** 2 and job_id not in _relay_part_told:
            _relay_part_told[job_id] = True
            while len(_relay_part_told) > 500:
                _relay_part_told.popitem(last=False)
            mc.append_manager_log(mc.T("relay_log_part", job_id, job.original_filename or "?", job.worker_name or "?", f"{tot_b / 1024 ** 3:.1f}", f"{(tot_b + skipped) / 1024 ** 3:.1f}"))
        return {
            "ok": True,
            "is_dir": True,
            "base_name": os.path.basename(full_p.rstrip("\\/")) or "DISC_SOURCE",
            "total_bytes": tot_b,
            "files": files_out
        }


def _iter_large_file_16mb(filepath: str, job_id: int, worker_name: str = "", start: int = 0):
    with open(filepath, "rb", buffering=16 * 1024 * 1024) as rf:
        rf.seek(start)
        while True:
            chunk = rf.read(16 * 1024 * 1024)
            if not chunk:
                break
            now_t = time.time()
            mc.job_heartbeats[job_id] = now_t
            if worker_name:
                mc.active_workers[worker_name] = now_t
            yield chunk


def _range_start(request: Request, size: int, etag: str) -> int:
    """„Range: bytes=N-“: worker po výpadku pokračuje od bajtu N (2.16.0-dev.20). Jiný tvar worker neposílá → celý soubor;
    celý i tehdy, když se zdroj mezitím vyměnil (If-Range) – dvě půlky různých filmů se nikdy nespojí."""
    m = re.fullmatch(r"\s*bytes=(\d+)-\s*", request.headers.get("range") or "")
    n = int(m.group(1)) if m else 0
    if (request.headers.get("if-range") or etag).removeprefix("W/") != etag:
        return 0
    if n and n >= size:
        raise HTTPException(status_code=416, detail="source_changed")     # zdroj je mezitím kratší
    return n


@fastapi_app.get("/api/jobs/{job_id}/relay_download")
def relay_download_source_file(job_id: int, request: Request, rel_path: Optional[str] = None, worker_name: str = ""):
    _guard_worker_name(request, worker_name)
    with db_scope() as db:
        job = db.query(models.Job).filter(models.Job.id == job_id).first()
        if not job:
            raise HTTPException(status_code=404, detail="Job not found")
        _verify_relay_source_owner(job, request, worker_name)
        if worker_name:
            mc.active_workers[worker_name] = time.time()
        mc.job_heartbeats[job_id] = time.time()
        orig_s = job.source_path or mc.extract_orig_source_from_payload(job.hb_json_payload)
        full_p, _, found = mc.resolve_input_path_smart(orig_s, mc.get_manager_inputs_dir())
        if not found or not os.path.exists(full_p):
            raise HTTPException(status_code=404, detail="Source not found on Manager")

        if os.path.isfile(full_p):
            target_p = _relay_subtitles(job, full_p).get(rel_path) if rel_path else full_p
            if not target_p:
                raise HTTPException(status_code=404, detail="Requested relative file not found")
        else:
            if not rel_path:
                raise HTTPException(status_code=400, detail="rel_path required for directory source")
            clean_rel = os.path.normpath(rel_path.lstrip("\\/"))
            target_p = os.path.abspath(os.path.join(full_p, clean_rel))
            # Soubor musí ležet uvnitř složky zdroje (commonpath, ne startswith: /inputs/Film ≠ /inputs/Film2)
            # a nesmí to být symlink ven – stejně jako ho nevypisuje relay_source_info.
            if (os.path.islink(target_p) or not mc.is_path_within(full_p, target_p)
                    or not os.path.isfile(target_p)):
                raise HTTPException(status_code=404, detail="Requested relative file not found")

        st = os.stat(target_p)
        f_sz, etag = st.st_size, f'"{st.st_size:x}-{st.st_mtime_ns:x}"'
        start = _range_start(request, f_sz, etag)
        headers = {
            "ETag": etag,
            "Content-Length": str(f_sz - start),
            "Content-Disposition": _safe_content_disposition(os.path.basename(target_p))
        }
        if start:
            headers["Content-Range"] = f"bytes {start}-{f_sz - 1}/{f_sz}"
        return StreamingResponse(
            _iter_large_file_16mb(target_p, job_id, worker_name, start),
            status_code=206 if start else 200,
            media_type="application/octet-stream",
            headers=headers
        )


RELAY_UPLOAD_STATUSES = ("IN_PROGRESS", "COPYING", "WAITING_DISK")
_relay_final_paths = OrderedDict()   # job_id → (požadovaná cesta, uložená cesta, označení nahrávání, velikost) – LRU (nikdy .clear())
_relay_final_lock = threading.Lock()
_RELAY_FINAL_PATHS_MAX = 1000
# Hotové soubory se pamatují i na disku (2.16.0-dev.30): restart Manageru mezi pojmenováním a odpovědí workeru by jinak
# vedl k druhé kopii „Název [ID 1234].mkv“ – worker by se zeptal, Manager by o souboru nevěděl a worker by poslal celý film znovu.
_RELAY_FINALS_FILE = os.path.join(DATA_DIR, "relay_finals.json")
_RELAY_FINALS_KEEP = 200
_relay_finals_loaded = False
# Nahrávání po částech (2.16.0-dev.20): rozdělaný soubor leží vedle budoucího výsledku a kolik z něj už Manager má, říká jeho
# velikost – platí to i po restartu Manageru. Seznam rozdělaných souborů slouží jen k úklidu těch, ke kterým se worker nevrátí.
_RELAY_UPLOAD_ID_RE = re.compile(r"[0-9a-f]{8}")
_RELAY_PARTS_FILE = os.path.join(DATA_DIR, "relay_uploads.json")
RELAY_PARTS_KEEP_S = 24 * 3600
_relay_parts = None                  # cesta rozdělaného souboru → id úlohy (None = ještě nenačteno z disku)
_relay_busy = set()                  # rozdělané soubory, do kterých se právě zapisuje
_relay_parts_lock = threading.Lock()
_relay_parts_save_lock = threading.Lock()


def _relay_finals_load_locked():
    """Načte zapamatované hotové soubory z /data (jen jednou, pod _relay_final_lock); novější záznamy v paměti mají přednost."""
    global _relay_finals_loaded
    if _relay_finals_loaded:
        return
    _relay_finals_loaded = True
    try:
        with open(_RELAY_FINALS_FILE, "r", encoding="utf-8") as f:
            rows = json.load(f) or []
    except Exception:
        return
    old = []
    for r in rows[-_RELAY_FINALS_KEEP:] if isinstance(rows, list) else []:
        try:
            jid, want_p, final_p, upload_id, size = r
            old.append((int(jid), (str(want_p), str(final_p), str(upload_id), int(size))))
        except Exception:
            continue
    for jid, rec in reversed(old):
        if jid not in _relay_final_paths:
            _relay_final_paths[jid] = rec
            _relay_final_paths.move_to_end(jid, last=False)


def _relay_finals_save_locked():
    try:
        rows = [[k, *v] for k, v in list(_relay_final_paths.items())[-_RELAY_FINALS_KEEP:]]
        mc.atomic_write_json(_RELAY_FINALS_FILE, rows, indent=None)
    except Exception as e:
        mc.logger.warning(f"relay_finals.json: {e}")


def _relay_finals_forget(ids):
    """Dokončené úlohy znovu do fronty: nový film dostane nové jméno, dřívější výsledek zůstane (2.19.0-dev.7)."""
    with _relay_final_lock:
        _relay_finals_load_locked()
        if [i for i in ids if _relay_final_paths.pop(i, None)]:
            _relay_finals_save_locked()


def _relay_parts_update(add: dict = None, drop=()) -> dict:
    """Seznam rozdělaných nahrávání (v /data, ať úklid funguje i po restartu Manageru); vrací jeho kopii."""
    global _relay_parts
    with _relay_parts_lock:
        if _relay_parts is None:
            _relay_parts = {}
            try:
                with open(_RELAY_PARTS_FILE, "r", encoding="utf-8") as f:
                    _relay_parts = {str(k): int(v) for k, v in (json.load(f) or {}).items() if str(k).endswith(".relay.tmp")}
            except Exception:
                pass
        new = {k: v for k, v in {**_relay_parts, **(add or {})}.items() if k not in drop}
        changed, _relay_parts = new != _relay_parts, new
    if changed:
        after_tx(_relay_parts_save)              # v zápisové transakci až po uvolnění databáze (2.18.0-dev.2)
    return dict(new)


def _relay_parts_save():
    with _relay_parts_save_lock:                 # zapisuje jen jeden; seznam se zamkne jen na chvíli kopírování (2.19.0-dev.7)
        with _relay_parts_lock:
            data = dict(_relay_parts or {})
        try:
            mc.atomic_write_json(_RELAY_PARTS_FILE, data)
        except Exception as e:
            mc.logger.warning(f"relay_uploads.json: {e}")


def _relay_drop_parts(paths) -> bool:
    """Smaže rozdělaná nahrávání, do kterých se právě nezapisuje. True = něco se opravdu smazalo."""
    gone, removed = [], False
    for p in paths:
        if p in _relay_busy:
            continue
        try:
            os.remove(p)
            removed = True
        except FileNotFoundError:
            pass
        except OSError:
            continue                               # úložiště teď není dostupné – zkusí se příště
        gone.append(p)
    if gone:
        _relay_parts_update(drop=gone)
    return removed


def relay_parts_cleanup():
    """Rozdělané nahrávání, ke kterému se worker nevrátí (úloha zrušená, hotová nebo jinde, den bez dat), v Outputs nezůstane."""
    parts = _relay_parts_update()
    if not parts or not os.path.isdir(mc.get_manager_outputs_dir()):
        return
    with db_scope() as db:
        live = {i for (i,) in db.query(models.Job.id).filter(models.Job.id.in_(set(parts.values())),
                                                             models.Job.status.in_(RELAY_UPLOAD_STATUSES)).all()}
    old = []
    for p, jid in parts.items():
        try:
            age = time.time() - os.path.getmtime(p)
        except OSError:
            age = RELAY_PARTS_KEEP_S + 1
        if age > RELAY_PARTS_KEEP_S or (jid not in live and age > 300):
            old.append(p)
    _relay_drop_parts(old)


def _relay_target(job_id: int, request: Request, worker_name: str, dest_filename: str, subfolder: str) -> tuple:
    """Kam výstup z HTTP relay patří: (název, cesta v Outputs). Přijme ho jen pro úlohu, která se právě převádí / ukládá,
    a jen od workeru, který ji má."""
    hdr_name = urllib.parse.unquote(request.headers.get("x-hb-worker-name") or "")[:80]
    with db_scope() as db:
        job = db.query(models.Job).filter(models.Job.id == job_id).first()
        if not job:
            raise HTTPException(status_code=404, detail="Job not found")
        if (
            job.status not in RELAY_UPLOAD_STATUSES
            or not job.worker_name
            or job.worker_name != worker_name
            or (hdr_name and hdr_name != worker_name)
        ):
            mc.append_manager_log(
                mc.T("sec_log_relay_out", job_id, hdr_name or worker_name or '?', job.status, job.worker_name or '-')
            )
            raise HTTPException(status_code=409, detail="relay_upload_not_allowed")
        mc.job_heartbeats[job_id] = time.time()
        d_fn = os.path.basename((dest_filename or job.dest_path or f"job_{job_id}.mkv").replace("\\", "/"))
        src_orig = job.source_path or mc.extract_orig_source_from_payload(job.hb_json_payload)
    if re.search(r"[\x00-\x1f]", d_fn):         # řídicí znaky v názvu souboru nikdy (2.16.0-dev.30)
        raise HTTPException(status_code=400, detail="Invalid destination name.")
    d_fn = prep_rules.fix_win_reserved(d_fn)    # „CON.mkv“ by na sdílené složce z Windows nešel otevřít

    out_root = mc.get_manager_outputs_dir()
    target_dir = out_root
    sub_parts = mc.relay_subfolder_parts(subfolder)
    if sub_parts:
        # Podsložka nejvýš 3 úrovně („ke kontrole“ / složka filmu / podsložka bonusu, 2.16.0-dev.5); každá část
        # bez lomítek a teček na krajích -> "..", "." ani "..\\" nevyjdou z Outputs.
        target_dir = os.path.join(out_root, *sub_parts)
    if d_fn in ("", ".", ".."):
        d_fn = f"job_{job_id}.mkv"
    out_real = os.path.realpath(out_root)
    want_p = os.path.normpath(os.path.join(target_dir, d_fn))
    if os.path.commonpath([out_real, os.path.realpath(want_p)]) != out_real:
        raise HTTPException(status_code=400, detail="Invalid destination path.")
    # Pojistka: do Inputs (zdroje jsou jen pro čtení) ani přes zdroj úlohy se nikdy nezapisuje.
    in_root = mc.get_manager_inputs_dir()
    src_full, _, src_found = mc.resolve_input_path_smart(src_orig, in_root)
    if mc.is_path_within(in_root, want_p) or (src_found and os.path.realpath(src_full) == os.path.realpath(want_p)):
        mc.append_manager_log(mc.T("api_relay_target_in_inputs", job_id, want_p))
        raise HTTPException(status_code=409, detail="output_target_in_inputs")
    mc.ensure_shared_subdirs(out_root, sub_parts)   # podsložky v Outputs: každá nová úroveň otevřená jako dřív
    return d_fn, want_p


def _relay_finalize(job_id: int, worker_name: str, want_p: str, tmp_p: str, size: int, upload_id: str) -> str:
    """Celý přijatý soubor dostane konečné jméno. Existující soubor v Outputs se nikdy nepřepíše → „Název [ID 1234].mkv“;
    opakovaný pokus téže úlohy (ztracená odpověď, nový pokus workeru) použije stejné jméno – je to její vlastní soubor."""
    # Před finálním přejmenováním ověřit, že úloha nebyla mezitím zrušena ani předána jinému workeru
    with db_scope() as db:
        j_chk = (
            db.query(models.Job)
            .options(defer(models.Job.hb_json_payload))
            .filter(models.Job.id == job_id)
            .first()
        )
        if not j_chk or j_chk.status not in RELAY_UPLOAD_STATUSES or j_chk.worker_name != worker_name:
            raise HTTPException(status_code=409, detail="relay_upload_aborted_stale")
    with _relay_final_lock:
        _relay_finals_load_locked()
        rec = _relay_final_paths.get(job_id)
        final_p = rec[1] if rec and rec[0] == want_p else mc.free_output_path(want_p, job_id)
        # záznam nejdřív na disk, pak přejmenovat: po pádu mezi tím zná Manager jméno, ne naopak
        mc._lru_set(_relay_final_paths, job_id, (want_p, final_p, upload_id, size), _RELAY_FINAL_PATHS_MAX)
        _relay_finals_save_locked()
        os.replace(tmp_p, final_p)
    mc.share_output(final_p, 0o666)
    return final_p


async def _relay_receive(request: Request, path: str, offset: int, job_id: int, worker_name: str) -> int:
    """Tělo požadavku zapíše do souboru od daného místa; vrací počet přijatých bajtů."""
    wf = await anyio.to_thread.run_sync(lambda: open(path, "r+b" if offset else "wb", buffering=16 * 1024 * 1024))
    written, pending = 0, bytearray()
    try:
        if offset:
            await anyio.to_thread.run_sync(wf.seek, offset)
        async for chunk in request.stream():
            if chunk:
                pending.extend(chunk)
                written += len(chunk)
                if len(pending) >= 4 * 1024 * 1024:
                    buf_out = bytes(pending)
                    pending.clear()
                    await anyio.to_thread.run_sync(wf.write, buf_out)
                now_u = time.time()
                mc.job_heartbeats[job_id] = now_u
                if worker_name:
                    mc.active_workers[worker_name] = now_u
        if pending:
            await anyio.to_thread.run_sync(wf.write, bytes(pending))
    finally:
        with anyio.CancelScope(shield=True):        # přerušené spojení: co už přišlo, se na disk uložit stihne
            await anyio.to_thread.run_sync(wf.close)
    return written


def _relay_part_file(want_p: str, job_id: int, upload_id: str) -> str:
    return f"{want_p}.{job_id}.{upload_id}.relay.tmp"


def _file_size_or_0(path: str) -> int:
    try:
        return os.path.getsize(path)
    except OSError:
        return 0


@fastapi_app.get("/api/jobs/{job_id}/relay_upload")
def relay_upload_state(job_id: int, request: Request, worker_name: str = "", dest_filename: str = "", subfolder: str = "",
                       expected_size: int = 0, upload_id: str = ""):
    """Kolik z hotového filmu už Manager má – worker podle toho po výpadku (nebo po restartu) pokračuje."""
    _guard_worker_name(request, worker_name)
    if not _RELAY_UPLOAD_ID_RE.fullmatch(upload_id) or expected_size <= 0:
        raise HTTPException(status_code=400, detail="upload_id")
    if worker_name:
        mc.active_workers[worker_name] = time.time()
    _, want_p = _relay_target(job_id, request, worker_name, dest_filename, subfolder)
    with _relay_final_lock:
        _relay_finals_load_locked()
        rec = _relay_final_paths.get(job_id)
    if rec and rec[0] == want_p and rec[2:] == (upload_id, expected_size) and _file_size_or_0(rec[1]) == expected_size:
        return {"ok": True, "done": True, "received": expected_size, "final_dest_path": rec[1], "size": expected_size}
    tmp_p = _relay_part_file(want_p, job_id, upload_id)
    have = _file_size_or_0(tmp_p)
    if have > expected_size:
        _relay_drop_parts([tmp_p])
        have = 0
    return {"ok": True, "received": have}


@fastapi_app.put("/api/jobs/{job_id}/relay_upload")
async def relay_upload_output_file(
    job_id: int,
    request: Request,
    worker_name: str = "",
    dest_filename: str = "",
    subfolder: str = "",
    expected_size: int = 0,
    upload_id: str = "",
    offset: int = 0
):
    """Hotový film od workeru, který do Outputs nevidí. S upload_id po částech (worker ≥ 2.16.0-dev.20): část musí navázat
    na to, co už Manager má. Bez upload_id celý film jedním požadavkem (starší worker, který právě dokončuje úlohu)."""
    _guard_worker_name(request, worker_name)
    if worker_name:
        mc.active_workers[worker_name] = time.time()
    parts = bool(upload_id)
    if parts and not (_RELAY_UPLOAD_ID_RE.fullmatch(upload_id) and expected_size > 0 and 0 <= offset <= expected_size):
        raise HTTPException(status_code=400, detail="upload_id")
    d_fn, want_p = await anyio.to_thread.run_sync(_relay_target, job_id, request, worker_name, dest_filename, subfolder)
    tmp_p = _relay_part_file(want_p, job_id, upload_id if parts else secrets.token_hex(4))
    keep = False                                   # rozdělaný soubor po chybě nechat (nahrávání po částech na něj naváže)
    if parts:                                      # jen ve smyčce serveru, zámek netřeba – a na zámek by čekal celý Manager
        if tmp_p in _relay_busy:
            raise HTTPException(status_code=503, detail="relay_part_busy")         # předchozí pokus ještě doběhne
        _relay_busy.add(tmp_p)
    try:
        if parts:
            keep = True
            if await anyio.to_thread.run_sync(_file_size_or_0, tmp_p) != offset:
                raise HTTPException(status_code=503, detail="relay_offset")        # worker se zeptá, kolik Manager má
            if offset == 0:
                await anyio.to_thread.run_sync(_relay_parts_update, {tmp_p: job_id})
        total = offset + await _relay_receive(request, tmp_p, offset, job_id, worker_name)
        if parts and total < expected_size:
            return {"ok": True, "received": total}
        if expected_size > 0 and total != expected_size:
            keep = False
            raise RuntimeError(f"Incomplete relay upload ({total} != expected {expected_size} bytes)")
        final_p = await anyio.to_thread.run_sync(_relay_finalize, job_id, worker_name, want_p, tmp_p, total, upload_id)
        if parts:
            await anyio.to_thread.run_sync(lambda: _relay_parts_update(drop=[tmp_p]))
        f_name = os.path.basename(final_p)
        if f_name != d_fn:
            mc.append_manager_log(mc.T("api_relay_saved_new_name", job_id, d_fn, f_name))
        mc.append_manager_log(
            mc.T("api_http_relay_received_verified", job_id, f_name, f'{total / 1024 ** 3:.2f}', worker_name)
        )
        return {"ok": True, "done": True, "final_dest_path": final_p, "size": total}
    except BaseException as e:
        full = isinstance(e, OSError) and e.errno == errno.ENOSPC
        if parts:
            _relay_busy.discard(tmp_p)
        if not keep or full:
            try:
                with anyio.CancelScope(shield=True):
                    await anyio.to_thread.run_sync(_relay_drop_parts, [tmp_p])
            except Exception:
                pass
        if full:
            mc.logger.error(f"Relay upload failed for job {job_id}: {e}")
            raise HTTPException(status_code=507, detail="no_space")
        if isinstance(e, ClientDisconnect):            # běžný výpadek, worker naváže; bez výpisu chyby v logu serveru
            raise HTTPException(status_code=503, detail="interrupted")
        if isinstance(e, Exception) and not isinstance(e, HTTPException):
            mc.logger.error(f"Relay upload failed for job {job_id}: {e}")
            raise HTTPException(status_code=500, detail="relay_upload_failed")
        raise
    finally:
        if parts:
            _relay_busy.discard(tmp_p)


# ------------------------------------------------------------------------------ předání hotového filmu jinému workeru (handover.py, 2.20.0-dev.8)
@fastapi_app.put("/api/jobs/{job_id}/hand")
async def hand_put(job_id: int, request: Request, token: str = "", offset: int = 0, worker_name: str = ""):
    """Část hotového filmu od workeru, kterému dochází místo. Odpověď říká, odkud pokračovat."""
    _guard_worker_name(request, worker_name)
    m = handover.find(job_id, token, worker_name, "out")
    if m is None:
        return {"stop": True}
    mc.active_workers[worker_name] = time.time()
    data = bytearray()
    try:
        async for chunk in request.stream():
            data.extend(chunk)
            if len(data) > handover.PART_MAX:
                raise HTTPException(status_code=413, detail="part_too_large")
    except ClientDisconnect:                          # odesílatel uprostřed části skončil nebo vypadla síť; pošle ji znovu, v logu serveru to chyba není
        raise HTTPException(status_code=503, detail="interrupted") from None
    data, t_end = bytes(data), time.monotonic() + handover.WAIT_S
    while (r := handover.put(m, offset, data)) == "full" and time.monotonic() < t_end:
        await anyio.sleep(0.05)
    return {"stop": True} if r == "stop" else {"next": m.next}


@fastapi_app.get("/api/jobs/{job_id}/hand")
async def hand_get(job_id: int, request: Request, token: str = "", offset: int = 0, worker_name: str = ""):
    """Další část filmu pro příjemce. offset = kolik už má uložené."""
    _guard_worker_name(request, worker_name)
    m = handover.find(job_id, token, worker_name, "in")
    if m is None:
        return {"stop": True}
    mc.active_workers[worker_name] = time.time()
    t_end = time.monotonic() + handover.WAIT_S
    while (r := handover.take(m, offset)) == "wait" and time.monotonic() < t_end:
        await anyio.sleep(0.05)
    if isinstance(r, bytes):
        return Response(content=r, media_type="application/octet-stream", headers={"X-HB-Len": str(len(r))})
    return {"stop": True} if r in ("stop", "lost") else dict(m.end, end=True) if r == "end" else {"wait": True}


@fastapi_app.post("/api/jobs/{job_id}/hand_end")
def hand_end(job_id: int, request: Request, data: dict):
    """Odesílatel poslal celý film: otisk SHA-256 a údaje, se kterými ho příjemce později uloží."""
    w = str(data.get("worker_name") or "")
    _guard_worker_name(request, w)
    m, meta = handover.find(job_id, str(data.get("token") or ""), w, "out"), data.get("meta")
    ok = m is not None and isinstance(meta, dict) and handover.finish(m, str(data.get("sha256") or ""), meta)
    return {"ok": bool(ok)}


@fastapi_app.post("/api/jobs/{job_id}/hand_done")
def hand_done(job_id: int, request: Request, data: dict):
    """Příjemce má film celý, ověřený a uložený i se záznamem → úloha je jeho, odesílatel svou kopii smaže."""
    w, ok = str(data.get("worker_name") or ""), False
    _guard_worker_name(request, w)
    try:
        with db_scope(commit=True, immediate=True) as db:
            ok = handover.done(db, job_id, str(data.get("token") or ""), w, str(data.get("sha256") or ""))
    except BaseException:
        handover.settle(job_id, False)
        raise
    handover.settle(job_id, ok)
    return {"ok": ok}


@fastapi_app.post("/api/jobs/{job_id}/hand_fail")
def hand_fail(job_id: int, request: Request, data: dict):
    w = str(data.get("worker_name") or "")
    _guard_worker_name(request, w)
    handover.fail(job_id, str(data.get("token") or ""), w, str(data.get("why") or ""))
    return {"ok": True}


# ==============================================================================
# PŘIŘAZOVÁNÍ ÚLOH, PRŮBĚH, REZERVACE DISKU A DOKONČENÍ
# ==============================================================================
# Globální zámek přidělování úloh: výběr čekající úlohy + přepnutí na IN_PROGRESS
# proběhne atomicky, takže dva workery nikdy nedostanou stejný film,
# i když se jejich /api/jobs/next potkají ve stejné milisekundě.
job_assignment_lock = threading.Lock()


def _claim_waiting_job(db, job_id: int) -> bool:
    """Atomický podmíněný UPDATE (WHERE status='WAITING') jako druhá pojistka proti souběhu."""
    claimed = db.query(models.Job).filter(
        models.Job.id == job_id,
        models.Job.status == "WAITING"
    ).update({models.Job.status: "IN_PROGRESS"}, synchronize_session=False)
    if claimed == 1:
        mc.forget_left_job(job_id)
    return claimed == 1


def _resume_left_job(job, worker_name: str, lj: dict):
    """Worker po probuzení počítače pokračuje v úloze, kterou mu Manager při uspání vrátil do fronty (2.16.0-dev.19)."""
    if job.error_code in mc.JOB_INFO_CODES:
        job.error_code = None
        job.error_detail = None
    if lj:
        setattr(job, "is_paused", bool(lj.get("paused")))
        if lj.get("frozen"):                                 # stála kvůli Hned teď: po té úloze zase pokračuje sama (2.19.0-dev.7)
            job.frozen_for = int(lj["frozen"])
            sq.note_frozen()
        mc.append_manager_log(mc.T("api_worker_back_continues", worker_name, job.id, job.original_filename))


@fastapi_app.get("/api/jobs/next")
def get_next_job(
    request: Request,
    worker_name: str = "unknown",
    version: str = VERSION,
    running: str = None,
    telemetry: Optional[str] = None,
    power_mode_override: Optional[str] = None,
    custom_cores_override: Optional[str] = None,
    ui_lang_override: Optional[str] = None,
    is_enabled_override: Optional[bool] = None,
    update_blocked: Optional[bool] = None,
    held: Optional[str] = None,
    storage_ok: Optional[str] = None
):
    _guard_worker_name(request, worker_name)
    # 2.17.0-dev.3: na zámek přidělování nejvýš 20 s – když visí disk, nečekají dotazy workerů donekonečna (každý drží vlákno)
    if not job_assignment_lock.acquire(timeout=JOBS_NEXT_LOCK_WAIT_S):
        raise HTTPException(status_code=503, detail="manager_busy")
    try:
        taken = {}
        for force_write in (False, True):
            resp = _get_next_job_locked(
                worker_name, version, running, None if force_write else telemetry,
                power_mode_override, custom_cores_override, ui_lang_override, is_enabled_override, bool(update_blocked), held, storage_ok,
                force_write, taken
            )
            if resp is not _ASSIGN_NEEDS_WRITE:
                break
    finally:
        job_assignment_lock.release()
    if isinstance(resp, dict) and "_src_orig" in resp:
        # cesta zdroje v Inputs se dohledá až po uvolnění zámku (čte NAS – nesmí brzdit přidělování ostatním workerům)
        orig_s = resp.pop("_src_orig")
        try:
            _, resp["verified_rel_source"], _ = mc.resolve_input_path_smart(orig_s, mc.get_manager_inputs_dir())
        except Exception:
            resp["verified_rel_source"] = ""
    return resp


JOBS_NEXT_LOCK_WAIT_S = 20.0
_ASSIGN_NEEDS_WRITE = object()      # čtecí průchod našel úlohu k přidělení → zopakovat v zápisové transakci


def _poll_needs_write(worker_name: str, running, held, overrides) -> bool:
    """S8 (2.16.0-dev.16, AUD-1.9b): bude dotaz workeru na úlohu něco zapisovat? Zápisová transakce (BEGIN IMMEDIATE)
    drží zámek databáze, na který čekají ostatní zápisy (web, Příprava, hlášení průběhu). Běžný dotaz nečinného workeru
    nic nezapisuje – pak stačí čtení. V pochybnostech zápisová transakce jako dřív.
    2.18.0-dev.2: čekající úloha sama zápis neznamená (worker s plnými sloty se ptá každých pár sekund) – vybere se ve čtení
    a teprve když je co přidělit, výběr se zopakuje v zápisové transakci (_ASSIGN_NEEDS_WRITE)."""
    if any(o is not None and o != "" for o in overrides):
        return True
    try:
        rep_run = {int(x) for x in json.loads(running)} if running else set()
        rep_held = {int(x) for x in json.loads(held)} if held else set()
    except Exception:
        return True
    if rep_held:
        return True
    try:
        with db_scope() as db:
            if db.query(models.WorkerPolicy.worker_name).filter(models.WorkerPolicy.worker_name == worker_name).first() is None:
                return True                                # nový worker – založí se mu politika
            mine = db.query(models.Job.id, models.Job.status).filter(
                models.Job.worker_name == worker_name,
                models.Job.status.in_(list(mc.COMPUTE_ACTIVE_STATUSES) + ["WAITING_DISK"])).all()
    except HTTPException:
        return True
    except Exception:
        return True
    if any(st == "WAITING_DISK" for _, st in mine):
        return True
    return {int(jid) for jid, _ in mine} != rep_run         # převzetí / vrácení rozběhnutých úloh


def _get_next_job_locked(
    worker_name: str,
    version: str,
    running: Optional[str],
    telemetry: Optional[str],
    power_mode_override: Optional[str],
    custom_cores_override: Optional[str],
    ui_lang_override: Optional[str],
    is_enabled_override: Optional[bool],
    update_blocked: bool,
    held: Optional[str] = None,
    storage_ok: Optional[str] = None,
    force_write: bool = False,
    taken: Optional[dict] = None
):
    now_t = time.time()
    taken = {} if taken is None else taken       # jednorázové pokyny vyzvednuté v prvním průchodu
    mc.active_workers[worker_name] = now_t
    mc.worker_versions[worker_name] = version
    sq.note_ask(worker_name)
    if telemetry:
        t_obj = mc.safe_json_loads(telemetry, default=None)
        if isinstance(t_obj, dict):
            mc.record_telemetry_sample(worker_name, t_obj)
    if ui_lang_override and ui_lang_override in ("en", "cs") and ui_lang_override != mc.AppState.ui_lang:
        mc.AppState.ui_lang = ui_lang_override
        mc.save_manager_config()

    if mc.worker_left_info(worker_name):
        # dotaz odeslaný těsně před odhlášením workeru (2.16.0-dev.19): nic nepřidělit ani nepřevzít
        return {"job_id": None, "ui_lang": mc.AppState.ui_lang}

    need_write = force_write or _poll_needs_write(worker_name, running, held,
                                                  (power_mode_override, custom_cores_override, is_enabled_override))
    try:
        with db_scope(immediate=need_write) as db:
            rep_run = []
            if running is not None:
                try:
                    rep_run = [int(x) for x in json.loads(running)]
                    for r_id in rep_run:
                        rj = (
                            db.query(models.Job)
                            .options(defer(models.Job.hb_json_payload))
                            .filter(models.Job.id == r_id)
                            .first()
                        )
                        if rj and rj.status in mc.ACTIVE_JOB_STATUSES and rj.worker_name == worker_name:
                            mc.job_heartbeats[r_id] = now_t
                        elif rj and rj.status == "WAITING" and (rj.worker_name is None or rj.worker_name == worker_name):
                            lj = mc.left_job(rj.id, worker_name)
                            if _claim_waiting_job(db, rj.id):
                                rj.status = "IN_PROGRESS"
                                rj.worker_name = worker_name
                                _resume_left_job(rj, worker_name, lj)
                                mc.job_heartbeats[r_id] = now_t

                    rep_held_pre = set()
                    if held is not None:
                        try:
                            rep_held_pre = {int(x) for x in json.loads(held)}
                        except Exception:
                            rep_held_pre = set()

                    db_running = (
                        db.query(models.Job)
                        .options(defer(models.Job.hb_json_payload))
                        .filter(
                            models.Job.status.in_(mc.COMPUTE_ACTIVE_STATUSES),
                            models.Job.worker_name == worker_name
                        )
                        .all()
                    )
                    for dj in db_running:
                        if dj.id in rep_held_pre:
                            # Worker už dokončil převod a drží hotový soubor lokálně (např. Manager byl při /waiting_disk nedostupný)
                            dj.status = "WAITING_DISK"
                            dj.progress = 100.0
                            dj.is_paused = False
                            mc.job_heartbeats[dj.id] = now_t
                            mc.drop_output_reservation(dj.id)
                            with mc.held_sync_lock:
                                mc.disk_hold_entered_ts[dj.id] = now_t
                                mc.orphaned_disk_missing_since.pop(dj.id, None)
                            continue
                        if dj.id not in rep_run:
                            if now_t - mc.job_assigned_time.get(dj.id, 0) < 30.0:
                                continue
                            mc.reset_job_for_requeue(dj, priority=mc.next_top_priority(db), clear_errors=False)
                            mc.append_manager_log(
                                mc.T("api_job_returned_top_queue", dj.id, dj.original_filename, worker_name)
                            )
                    db.commit()
                except Exception as e:
                    db.rollback()
                    if isinstance(e, OperationalError) and _is_sqlite_lock_error(e):
                        # dřív se šlo dál a čekalo dalších 30 s se zámkem přidělování; worker to zkusí znovu (2.18.0-dev.2)
                        _note_db_busy()
                        raise HTTPException(status_code=503, detail="database_busy")
                    else:
                        mc.logger.error(f"Error syncing running jobs: {e}")

            pol = mc.get_or_create_worker_policy(db, worker_name)
            pol_dirty = False
            if power_mode_override and power_mode_override in mc.VALID_POWER_MODES:
                pol.power_mode = power_mode_override
                pol_dirty = True
            if custom_cores_override is not None:
                pol.custom_cores = mc.serialize_custom_cores_list(custom_cores_override)
                pol_dirty = True
            if is_enabled_override is not None:
                pol.is_enabled = bool(is_enabled_override)
                if pol.is_enabled:
                    mc.AppState.maintenance_mode = False
                    mc.clear_worker_intake_off_reason(worker_name)
                pol_dirty = True
            if pol_dirty:
                db.commit()
                mc.save_manager_config(db)
            cleanup_held_ids = []
            if held is not None:
                try:
                    rep_held = [int(x) for x in json.loads(held)]
                except Exception:
                    rep_held = None
                if rep_held is not None:
                    if mc.reconcile_worker_held_disk_jobs(db, worker_name, rep_held, active_running_ids=rep_run):
                        db.commit()
                    cleanup_held_ids = mc.compute_cleanup_held_job_ids(db, worker_name, rep_held)
            p_mode = getattr(pol, 'power_mode', 'AUTO') or "AUTO"
            c_cores, n_hours = mc.parse_custom_cores_list(getattr(pol, 'custom_cores', '')), mc.worker_night_hours(pol)
            is_en = bool(pol.is_enabled and not mc.AppState.maintenance_mode)
            if not taken:
                taken.update(upd=mc.take_worker_update_now(worker_name, version), gpu=mc.take_worker_gpu_retest(worker_name))
            upd_now, gpu_rt = taken["upd"], taken["gpu"]
            if upd_now:
                update_blocked = False        # O4: „Aktualizovat teď“ – čekání po neúspěchu neplatí
            upd_req = bool(version and version != mc.WORKER_VERSION and not update_blocked)
            idle_resp = {
                "job_id": None,
                "power_mode": p_mode,
                "night_hours": n_hours,
                "wake": wake.relay(worker_name),
                "custom_cores": c_cores,
                "is_enabled": is_en,
                "ui_lang": mc.AppState.ui_lang,
                "ui_theme": mc.ui_theme(),
                "telemetry_source": mc.AppState.telemetry_source,
                "ram_format": mc.AppState.ram_format,
                "binary_generation": mc.AppState.binary_generation,
                "update_required": upd_req,
                "update_now": upd_now,
                "gpu_retest": gpu_rt,
                "qsv_low_power": bool(mc.AppState.qsv_low_power),
                "target_version": mc.WORKER_VERSION,
                "cleanup_held_job_ids": cleanup_held_ids,
                "handed_to": handover.handed(cleanup_held_ids),
                "pending_windows_settings": mc.get_pending_worker_windows_settings(worker_name),
            }

            # Worker, který se má aktualizovat, novou úlohu nedostane ani s rozběhnutými převody: odpověď s
            # update_required celou přeskočí (worker.pyw / worker_linux.py: upd_pend → continue), takže by mu přidělená
            # úloha visela, než by ji Manager vrátil do fronty. Dokončí rozběhnuté, aktualizuje se a pak si řekne.
            if upd_req:
                return idle_resp
            if tune.wanted(worker_name) or tune.hold_new(worker_name, version, pol):      # napřed krátký test rychlosti (2.19.0-dev.6)
                return idle_resp

            wait_all = (
                db.query(models.Job)
                .options(defer(models.Job.hb_json_payload))
                .filter(models.Job.status == "WAITING")
                .order_by(models.Job.priority.asc(), models.Job.created_at.asc(), models.Job.id.asc())
                .all()
            )
            if rep_run:
                wait_all = [j for j in wait_all if j.id not in rep_run]
            ed_locked = je.locked_ids() | mc.source_held()       # úloha otevřená v editoru (2.16.0-dev.3), zdroj není celý (2.20.0-dev.7)
            wait_all = [j for j in wait_all if j.id not in ed_locked and not mc.source_new(j.id)]

            # Pokud worker hlásí nedostupné úložiště (SMB odpojeno, vypnutá VPN a není relay), nepřidělovat video úlohy
            mc.note_worker_storage_ok(worker_name, storage_ok)
            if storage_ok is not None and str(storage_ok).strip().lower() in ("false", "0", "no"):
                return idle_resp

            if not pol.is_enabled or mc.AppState.maintenance_mode:
                return idle_resp
            if wait_all and mc.hold_jobs_without_inputs(worker_name):
                return idle_resp                             # zdroj by posílal Manager, ale sám svou složku Inputs nevidí
            if mc.worker_cooldown_left(worker_name) > 0:     # pauza po chybě přístupu ke zdroji (S1)
                return idle_resp
            if mc.note_worker_tools_wait(worker_name):   # nemá ještě nástroje ze sady pro svou platformu (2.15)
                return idle_resp

            compute_jobs = (
                db.query(models.Job)
                .options(defer(models.Job.hb_json_payload))
                .filter(
                    models.Job.status.in_(mc.COMPUTE_ACTIVE_STATUSES),
                    models.Job.worker_name == worker_name
                )
                .all()
            )
            held_disk_jobs = db.query(models.Job.id).filter(
                models.Job.status == "WAITING_DISK",
                models.Job.worker_name == worker_name
            ).count()

            # Sloty grafiky (2.14): úlohy na grafice se do slotů procesoru nepočítají – každá grafika (výrobce)
            # má vlastní řadu míst (worker_gpu_slots_map, každá karta svoje číslo). Uživatel vidí jednu frontu.
            gpu_used = {}
            cpu_jobs = []
            for cj in compute_jobs:
                g_dev = mc.job_gpu_device(cj)
                if g_dev:
                    gpu_used[g_dev] = gpu_used.get(g_dev, 0) + 1
                else:
                    cpu_jobs.append(cj)
            used_slots = sum(mc.get_job_weight(j) for j in cpu_jobs)
            gpu_slots = mc.worker_gpu_slots_map(pol)
            can_4k = mc.worker_allows_4k(pol)
            def_ms = mc.default_slots_for_worker(pol)
            max_slots = mc.clamp_num(getattr(pol, "max_slots", def_ms), 1, 16, def_ms, as_int=True)

            if held_disk_jobs > 0:
                if not mc.AppState.continue_encoding_on_disk_full or not pol.use_local_temp:
                    return idle_resp
                w_free_temp = float(((mc.worker_telemetry.get(worker_name) or {}).get("diag") or {}).get("temp_free_gb") or 0.0)
                if w_free_temp < 25.0:
                    return idle_resp

            cpu_free = used_slots < max_slots
            gpu_free_devs = {hbe.encoder_device(e) for e in mc.worker_verified_encoders(worker_name)}
            gpu_free_devs = {d for d in gpu_free_devs if d in hbe.GPU_DEVICES and gpu_used.get(d, 0) < gpu_slots.get(d, 0)}
            soon = sq.flow_soon(worker_name, pol, compute_jobs, max_slots, gpu_slots, now_t)        # úlohy, které navážou bez čekání (2.20.0-dev.21)
            if not cpu_free and not gpu_free_devs and not soon and not sq.has_now(worker_name):      # Hned teď se pustí i vedle plných slotů
                return idle_resp

            # Úlohy, které tenhle worker smí dostat (mc.worker_job_rule: kodér grafiky, Rozlišení, Pre-Mux, HandBrake 1.12, Dolby
            # Vision, neprošlá kontrola). Ostatní přeskočí – nezablokují mu úlohy pod nimi a kodér se nikdy nezamění.
            rule = mc.worker_job_rule(worker_name, pol, now_t)
            wait_list = [j for j in wait_all if not rule(j)]
            # Úlohu se složkou výstupu (film s bonusy z Nových úloh, 2.16.0-dev.5) dostane jen worker, který složku umí;
            # starší worker (čeká po neúspěšné aktualizaci) by výstup uložil do kořene Outputs. Ruční LPCM 1:1 u stopy
            # (copy:pcm) a „Převést bez Pre-Muxu“ umí worker od 2.16.0-dev.14.
            # S8 (2.16.0-dev.16, AUD-1.9b): obsah úlohy (JSON fronty, odložený sloupec) se čte jen pro starší worker
            # a jedním dotazem – dřív se při každém dotazu workeru načítal zvlášť pro každou čekající úlohu, a to uvnitř
            # zápisové transakce pod zámkem přidělování
            old_out = not je.worker_supports_out_dir(version)
            old_pcm = not ad.worker_version_ok(version)
            old_iso = not je.worker_supports_iso_own(version)     # ISO, které HandBrake neotevře (2.17.0-dev.8)
            if (old_out or old_pcm or old_iso) and wait_list:
                pl_map = dict(db.query(models.Job.id, models.Job.hb_json_payload)
                              .filter(models.Job.id.in_([j.id for j in wait_list])).all())
                if old_out:
                    wait_list = [j for j in wait_list if not je.job_has_out_dir(pl_map.get(j.id))]
                if old_iso:
                    wait_list = [j for j in wait_list if not je.job_has_iso_own(pl_map.get(j.id))]
                if old_pcm:
                    wait_list = [j for j in wait_list
                                 if ad.worker_ok_for(pl_map.get(j.id), version, bool(getattr(j, "no_premux", False)))]
            can_premux = mc.is_worker_premux_capable(worker_name, bool(pol.use_local_temp))
            # Opakování po chybě (2.14): úloha, která tu selhala, jde přednostně na jiný worker – jen když ji nějaký
            # jiný online worker opravdu může vzít; po neprošlé kontrole výstupu sem už nikdy (rule → failed).
            wait_list = [j for j in wait_list if mc.job_avoids_worker(j, worker_name, now_t) == 0
                         or not mc.job_other_candidates(db, j, exclude={worker_name}, now=now_t)]

            chosen = None
            cap_low = str(getattr(pol, "capability", "all") or "all").strip().lower()

            # Chytrá fronta (2.19.0-dev.3): úloha, kterou má pro tenhle worker na řadě plán. Bez platného plánu po staru (níže).
            by_plan = sq.pick(worker_name, {j.id for j in wait_all}, {j.id: j for j in wait_list}, compute_jobs, used_slots, max_slots, gpu_free_devs, now_t)
            start_after = None
            if by_plan is None and soon:
                by_plan = next((j for j in wait_list if j.id in soon and sq.flow_room(worker_name, pol, j, compute_jobs)), None)
                start_after = soon.get(by_plan.id) if by_plan else None
            if by_plan is not sq.OLD:
                chosen = by_plan
            elif sq.mode() == "on":                            # plán chybí → po staru, a to i s Rozlišením workeru
                wait_list = [j for j in wait_list if mc.worker_takes_job_resolution(pol, j, smart=False)]

            # 1) Volné místo na grafice si vezme první úlohu pro tu grafiku kdekoli ve frontě (i pod úlohami pro CPU).
            if by_plan is sq.OLD and gpu_free_devs:
                chosen = next((j for j in wait_list if mc.job_gpu_device(j) in gpu_free_devs), None)

            # 2) Volný slot procesoru: první úloha pro procesor (úlohy pro grafiku se tu přeskakují)
            if by_plan is sq.OLD and not chosen and cpu_free:
                cpu_list = [j for j in wait_list if not mc.job_gpu_device(j)]
                # Upřednostnit 4K jen u workeru se 4+ sloty – jinak by 4K nikdy nevzal a čekal by donekonečna bez práce (P2)
                if pol.prioritize_4k and can_4k and max_slots >= 4 and cap_low not in ("1080p", "sd", "720p") and cpu_list:
                    f_4k = next((j for j in cpu_list if mc.get_job_weight(j) >= 4), None)
                    if f_4k:
                        if used_slots + 4 <= max_slots:
                            chosen = f_4k
                        else:
                            return idle_resp

                if not chosen:
                    chosen = next((j for j in cpu_list if used_slots + mc.get_job_weight(j) <= max_slots), None)

            if chosen and not need_write:
                return _ASSIGN_NEEDS_WRITE               # 2.18.0-dev.2: výběr zopakovat v zápisové transakci
            if chosen:
                if not _claim_waiting_job(db, chosen.id):
                    db.rollback()
                    return idle_resp
                chosen.status = "IN_PROGRESS"
                setattr(chosen, "is_paused", False)
                chosen.progress = 0.0
                chosen.worker_name = worker_name
                chosen.enc_worker = None
                chosen.worker_version = version
                if (chosen.attempt_count or 0) == 0 or chosen.error_code in mc.JOB_INFO_CODES:
                    chosen.error_code = None
                    chosen.error_detail = None
                setattr(chosen, "disk_hold_reason", "")
                db.commit()
                set_tx_immediate(False)                  # zbytek už jen čte – zámek databáze ať mají ostatní (2.19.0-dev.7)
                db.refresh(chosen)

                jid = chosen.id
                j_pl = copy.deepcopy(chosen.hb_json_payload)
                # Předvolby HandBrake pro kodéry grafiky, které Windows GUI do exportované fronty neukládá (2.14).
                # Čte je překladač ve workeru (worker_core.build_hb_cmd_from_windows_json); starší workery klíč ignorují.
                _hw_item = j_pl[0] if (isinstance(j_pl, list) and j_pl and isinstance(j_pl[0], dict)) else j_pl
                if isinstance(_hw_item, dict):
                    _hw_item["HBClusterHW"] = {"hw_decode": bool(mc.AppState.gpu_hw_decode),
                                               "qsv_low_power": bool(mc.AppState.qsv_low_power), "x265_asm": mc.worker_asm.get(worker_name, "")}
                    # Délka části filmu (2.14): worker podle ní pozná úlohu jen na část (bez kopírování celého zdroje)
                    # a kontrola výstupu porovná délku s touto částí. 0 = celý film / nejde zjistit. Starší workery klíč ignorují.
                    _rng = float(getattr(chosen, "range_duration_sec", 0) or 0)
                    _hw_item["HBClusterRange"] = {"range_sec": round(_rng, 1) if _rng > 0 else 0.0,
                                                  "full_sec": round(float(chosen.video_duration_sec or 0), 1),
                                                  "exact": mc.job_range_is_exact(j_pl)}
                orig_s = chosen.source_path or mc.extract_orig_source_from_payload(j_pl)

                mc.job_heartbeats[jid] = now_t
                mc.job_assigned_time[jid] = now_t
                mc.eta_note_assigned(chosen, worker_name, pol)
                _pop_revoke_note(jid, worker_name)
                if not start_after:
                    sq.flow_start(jid)
                if by_plan is sq.OLD:
                    mc.append_manager_log(mc.T("api_job_assigned_worker", jid, chosen.original_filename, worker_name))
                elif start_after:
                    sq.flow_note(chosen, worker_name, start_after)
                else:
                    sq.note_assigned(chosen, worker_name)

                stg_m = getattr(pol, 'staging_mode', mc.AppState.default_staging_mode) or mc.AppState.default_staging_mode
                use_loc = bool(pol.use_local_temp)
                eff_premux = bool(mc.AppState.smart_premux and can_premux and not getattr(chosen, "no_premux", False))
                if mc.is_job_disc_or_iso(chosen):
                    # Pre-Mux, který se u tohoto titulu už nepovedl, se nezkouší znovu (2.19.0-dev.1)
                    pm_fail = prep.premux_fail_for(db, chosen, version, j_pl) if eff_premux else None
                    devs = ad.store_premux_known(getattr(chosen, "hbc_devs", None), pm_fail)
                    if devs != (getattr(chosen, "hbc_devs", None) or ""):
                        db.commit()                      # konec čtení; zápis je nová transakce se zámkem od začátku
                        set_tx_immediate(True)
                        chosen.hbc_devs = devs
                        db.commit()
                        set_tx_immediate(False)
                    if pm_fail:
                        eff_premux = False
                        mc.append_manager_log(mc.T("api_premux_known_fail", jid, chosen.original_filename, f"#{pm_fail['job_id']}"))
                # doplňky HB Clusteru této úlohy: ruční volba → preset → Nastavení (2.16.0-dev.14, R14)
                _addons = ad.values(j_pl)

                return {
                    "job_id": jid,
                    "payload": j_pl,
                    "start_after": start_after,      # {"jobs": {id: sloty}, "slots", "need"}: zdroj připravit, s převodem počkat (2.20.0-dev.21)
                    "verified_rel_source": "",
                    "_src_orig": orig_s,        # get_next_job dohledá cestu v Inputs až mimo zámek (2.17.0-dev.3)
                    "use_local_temp": use_loc,
                    "staging_mode": stg_m,
                    "convert_ass_to_srt": mc.AppState.convert_ass_to_srt,
                    "ass_srt_mode": mc.AppState.ass_srt_mode,
                    "burn_in_mode": mc.AppState.burn_in_subs,
                    "dts_hd_mode": _addons["dts"],     # Rozdělit / Sloučit u úlohy (2.16.0-dev.3), preset, Nastavení
                    # složka výstupu ve složce Outputs (film s bonusy, 2.16.0-dev.5); starší worker klíč ignoruje
                    "out_dir": je.job_out_dir(j_pl),
                    "auto_clean_empty_subs": _addons["clean"],
                    "auto_extract_forced_subs": _addons["forced"],
                    "write_mkv_stats": mc.AppState.write_mkv_stats,
                    "audio_gap_fill": mc.AppState.audio_gap_fill,     # starší worker klíč ignoruje (2.18.0-dev.5)
                    # technické údaje o převodu do výsledného MKV (2.16.0-dev.3); starší worker klíč ignoruje
                    "encoding_tags": je.encoding_tags_info(j_pl) if getattr(mc.AppState, "write_encoding_tags", True) else None,
                    "lpcm_passthru": _addons["lpcm"],
                    "smart_premux": eff_premux,
                    "no_premux": bool(getattr(chosen, "no_premux", False)),   # Převést bez Pre-Muxu (2.16.0-dev.14)
                    "ineffective_action": mc.AppState.ineffective_action,
                    "ineffective_prefix": mc.AppState.ineffective_prefix,
                    "ineffective_subfolder": mc.AppState.ineffective_subfolder,
                    "min_free_output_gb": mc.AppState.min_free_output_gb,
                    "power_mode": p_mode,
                    "night_hours": n_hours,
                    "custom_cores": c_cores,
                    "is_enabled": is_en,
                    "ui_lang": mc.AppState.ui_lang,
                    "ui_theme": mc.ui_theme(),
                    "telemetry_source": mc.AppState.telemetry_source,
                    "ram_format": mc.AppState.ram_format,
                    "binary_generation": mc.AppState.binary_generation,
                    "cleanup_held_job_ids": cleanup_held_ids,
                    "handed_to": handover.handed(cleanup_held_ids),
                    "pending_windows_settings": mc.get_pending_worker_windows_settings(worker_name),
                    "gpu_retest": gpu_rt,
                    "qsv_low_power": bool(mc.AppState.qsv_low_power),
                }

            return idle_resp
    except HTTPException:
        raise
    except Exception as e:
        mc.logger.error(f"Error in get_next_job: {e}")
        raise HTTPException(status_code=503, detail="database_busy")


# ------------------------------------------------------------------------------
# SERVISNÍ ÚLOHY (2.16.0-dev.6) – sken Nových úloh na workerech (service_tasks.py)
# Worker ≥ 2.16.0-dev.6 se ptá zvláštním vláknem (i s vypnutým příjmem úloh – volba „I při pozastavení“); starší
# worker tyhle adresy nezná, takže servisní úlohu nikdy nedostane. Schvalování workerů platí (cesta /api/jobs/…).
# ------------------------------------------------------------------------------
SVC_RESULT_MAX = 32 * 1024 * 1024        # sken celého DVD je ~1 MB, titul Blu-ray ~0,2 MB


def _svc_card_view(w_name: str, hb: str, version: str) -> dict:
    """Stav servisních úloh pro kartu workeru. Worker 2.16.0-dev.6 a novější, který se zatím nezeptal (start,
    aktualizace), není „starší verze“ – karta pak nic neukazuje."""
    v = svc.worker_view(w_name, hb)
    if v.get("why") == "none" and svc.version_ok(version):
        v["why"] = ""
    return v


def _svc_flag(v) -> bool:
    return str(v or "").strip().lower() in ("1", "true", "yes", "on")


def _svc_worker(request: Request, worker_name: str) -> str:
    """Worker mluví jen za sebe: s klíčem workeru platí jméno svázané s klíčem."""
    bound = getattr(request.state, "worker_bound_name", "") or ""
    return mc.sanitize_display_name(bound or worker_name, "")[:80]


class SvcProgressData(BaseModel):
    worker_name: str = ""
    frac: Optional[float] = None


@fastapi_app.get("/api/jobs/svc/next")
def api_svc_next(request: Request, worker_name: str = "", version: str = "", proto: int = 0, busy: str = "0",
                 direct: str = "0", hb: str = "", night: str = "0", kinds: str = "", help: Optional[str] = None,
                 help_paused: Optional[str] = None, slots: Optional[int] = None, running: Optional[str] = None,
                 hand: Optional[str] = None, tfree: Optional[float] = None, avx: Optional[str] = None):
    w = _svc_worker(request, worker_name)
    if not w:
        raise HTTPException(status_code=400, detail="worker_name")
    chg = help is not None or help_paused is not None
    try:
        with db_scope(commit=chg, immediate=chg) as db:
            pol = mc.get_or_create_worker_policy(db, w)
            changed = False
            if help is not None and mc.sanitize_svc_help(help) != mc.worker_svc_help(pol):
                pol.svc_help = mc.sanitize_svc_help(help)          # změna v okně Windows workeru
                changed = True
            if help_paused is not None and _svc_flag(help_paused) != bool(pol.svc_paused):
                pol.svc_paused = _svc_flag(help_paused)
                changed = True
            if changed:
                db.flush()
                mc.save_manager_config(db)
                mc.append_manager_log(mc.T("svc_log_setting", w, mc.T("wrk_svc_help_" + mc.worker_svc_help(pol)),
                                           mc.T("svc_yes" if pol.svc_paused else "svc_no")))
            help_mode, help_p, enabled = mc.worker_svc_help(pol), bool(pol.svc_paused), bool(pol.is_enabled)
            tune_state, clear = tune.load(pol), True
            if tune.wanted(w):
                clear = db.query(models.Job.id).filter(models.Job.worker_name == w, models.Job.status.in_(mc.ACTIVE_JOB_STATUSES)).first() is None
    except HTTPException:
        raise
    except Exception as e:
        mc.logger.error(f"Service task poll failed ({w}): {e}")
        raise HTTPException(status_code=503, detail="database_busy")
    mc.active_workers[w] = time.time()
    if mc.worker_left_info(w):
        return {"task": None, "help": help_mode, "help_paused": help_p, "poll_s": svc.POLL_S, "proto": svc.PROTO}
    kind_list = [k for k in str(kinds or "").split(",") if k][:10]
    tune.note_poll(w, kind_list, tune_state, avx)
    out = svc.poll(w, version, proto, _svc_flag(busy), _svc_flag(direct), str(hb or "")[:40], _svc_flag(night), kind_list, help_mode, help_p, enabled,
                   clear=clear, slots=slots, running=None if running is None else {int(x) for x in running.split(",")[:50] if x.isdigit()})
    if hand is not None and tfree is not None:                 # předání hotového filmu jinému workeru (2.20.0-dev.8, handover.py)
        handover.note(w, _svc_flag(hand), tfree)
        todo = handover.orders(w)
        if todo:
            out["hand"] = todo
    return out


@fastapi_app.post("/api/jobs/svc/{tid}/progress")
def api_svc_progress(tid: int, data: SvcProgressData, request: Request):
    w = _svc_worker(request, data.worker_name)
    if not w:
        raise HTTPException(status_code=400, detail="worker_name")
    mc.active_workers[w] = time.time()
    return svc.progress(w, tid, data.frac)


@fastapi_app.post("/api/jobs/svc/{tid}/result")
async def api_svc_result(tid: int, request: Request):
    try:
        cl = int(request.headers.get("content-length") or 0)
    except ValueError:
        cl = 0
    if cl > SVC_RESULT_MAX:
        raise HTTPException(status_code=413, detail="too_large")
    raw = await request.body()
    if len(raw) > SVC_RESULT_MAX:
        raise HTTPException(status_code=413, detail="too_large")
    try:
        body = json.loads(raw.decode("utf-8") or "{}")
    except (ValueError, UnicodeDecodeError):
        raise HTTPException(status_code=400, detail="bad_json")
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="bad_json")
    w = _svc_worker(request, str(body.get("worker_name") or ""))
    if not w:
        raise HTTPException(status_code=400, detail="worker_name")
    data = body.get("data") if isinstance(body.get("data"), dict) else None
    # výsledek ukládá Příprava (mezipaměť, databáze) – ve vlákně, ne ve smyčce serveru (2.17.0-dev.3)
    return await anyio.to_thread.run_sync(lambda: svc.result(w, tid, bool(body.get("ok")), data, str(body.get("error") or "")[:300],
                                                             bool(body.get("returned"))))


# ------------------------------------------------------------------------------
# P3: PO VÝPADKU HLÁSÍ STEJNOU ÚLOHU DVA WORKERY (úloha se mezitím vrátila do fronty a vzal ji jiný).
# Vyhrává hotový převod (upload / WAITING_DISK / dokončení), jinak ten, kdo je dál ve fázi, pak kratší ETA
# (rozdíl ≥ 5 min), bez ETA procenta (rozdíl ≥ 10 %). Při malém rozdílu zůstává současný worker (žádné přeskakování).
# Poražený dostane REVOKED s důvodem → zastaví, uklidí Temp, zapíše důvod do logu.
# ------------------------------------------------------------------------------
PHASE_RANK = {"STAGING": 1, "PREMUX": 2, "IN_PROGRESS": 3, "COPYING": 4, "WAITING_DISK": 5}
TAKEOVER_ETA_MARGIN_S = 300
TAKEOVER_PROGRESS_MARGIN = 10.0
OWNER_GONE_S = 120
_revoke_notes = OrderedDict()     # (job_id, worker) → důvod pro REVOKED (LRU, nikdy .clear())
_revoke_logged = OrderedDict()    # (job_id, worker) → True (LRU, nikdy .clear())
_given_back = OrderedDict()       # (job_id, worker) → True: připravená úloha se vrátila do fronty (_give_back), další hlášení workeru ji nezíská zpět
_revoke_lock = threading.Lock()
_REVOKE_CACHE_MAX = 500


def _get_revoke_note(job_id: int, worker: str) -> str:
    with _revoke_lock:
        return _revoke_notes.get((job_id, worker), "")


def _has_revoke_note(job_id: int, worker: str) -> bool:
    with _revoke_lock:
        return (job_id, worker) in _revoke_notes


def _pop_revoke_note(job_id: int, worker: str):
    with _revoke_lock:
        _revoke_notes.pop((job_id, worker), None)
        _given_back.pop((job_id, worker), None)


def _was_given_back(job_id: int, worker: str) -> bool:
    with _revoke_lock:
        return (job_id, worker) in _given_back


def _hdr_worker_name(request) -> str:
    """Jméno workeru z požadavku; se zapnutým schvalováním náhradou to, na které je vázaný jeho klíč."""
    try:
        n = urllib.parse.unquote(request.headers.get("x-hb-worker-name") or "")[:80].strip()
    except Exception:
        n = ""
    return n or str(getattr(getattr(request, "state", None), "worker_bound_name", "") or "").strip()[:80]


def _owner_gone(owner: str) -> bool:
    return (time.time() - mc.worker_seen_ts(owner)) > OWNER_GONE_S


def _contender_wins(job, c_rank: int, c_progress: float = 0.0, c_eta: int = 0):
    """Vrací (vyhrává vyzyvatel?, důvod). Vlastník = job.worker_name (jeho poslední hlášení je v řádku úlohy)."""
    owner = job.worker_name or ""
    o_rank = PHASE_RANK.get(job.status, 3)
    if _owner_gone(owner):
        return True, mc.T("api_takeover_r_gone", owner)
    if o_rank >= 4 and c_rank >= 4:
        return False, mc.T("api_takeover_r_owner_finished", owner)
    if c_rank >= 4:
        return True, mc.T("api_takeover_r_finished")
    if o_rank >= 4:
        return False, mc.T("api_takeover_r_owner_finished", owner)
    if c_rank != o_rank:
        return (c_rank > o_rank), mc.T("api_takeover_r_phase")
    o_eta, c_eta = int(job.eta_sec or 0), int(c_eta or 0)
    if o_eta > 0 and c_eta > 0:
        if o_eta - c_eta >= TAKEOVER_ETA_MARGIN_S:
            return True, mc.T("api_takeover_r_eta", int(round((o_eta - c_eta) / 60)))
        return False, mc.T("api_takeover_r_close")
    diff = float(c_progress or 0.0) - float(job.progress or 0.0)
    if diff >= TAKEOVER_PROGRESS_MARGIN:
        return True, mc.T("api_takeover_r_progress", int(diff))
    return False, mc.T("api_takeover_r_close")


def _hand_over_job(job, new_owner: str, reason: str):
    """Úloha přechází na jiného workera; starý dostane při příštím hlášení REVOKED s důvodem."""
    old = job.worker_name or ""
    if old and old != new_owner:
        with _revoke_lock:
            mc._lru_set(_revoke_notes, (job.id, old), mc.T("api_revoked_note", new_owner, reason), _REVOKE_CACHE_MAX)
        mc.append_manager_log(mc.T("api_job_takeover", job.id, new_owner, old, reason))
    job.worker_name = new_owner


def _give_back(job, why: str):
    """Úloha připravovaná dopředu se vrací do fronty na svoje místo, worker ji zastaví podle odpovědi REVOKED (2.20.0-dev.21)."""
    w = job.worker_name
    with _revoke_lock:
        mc._lru_set(_revoke_notes, (job.id, w), mc.T("sq_back_" + why), _REVOKE_CACHE_MAX)
        mc._lru_set(_given_back, (job.id, w), True, _REVOKE_CACHE_MAX)
    mc.append_manager_log(mc.T("sq_log_back_" + why, job.id, job.original_filename, w))
    sq.flow_start(job.id)
    mc.reset_job_for_requeue(job, clear_errors=False)


def _revoked_resp(job_id: int, worker: str, owner: str, reason: str = "", **extra) -> dict:
    note = _get_revoke_note(job_id, worker) or (mc.T("api_revoked_note", owner, reason) if owner else "")
    k = (job_id, worker)
    should_log = False
    if reason:
        with _revoke_lock:
            if k not in _revoke_logged:
                mc._lru_set(_revoke_logged, k, True, _REVOKE_CACHE_MAX)
                should_log = True
    if should_log:
        mc.append_manager_log(mc.T("api_takeover_kept", job_id, worker, owner, reason))
    return {"success": True, "status": "REVOKED", "reason": note, "is_paused": False, **extra}


@fastapi_app.post("/api/jobs/{job_id}/progress")
def update_progress(job_id: int, data: ProgressData, request: Request):
    _guard_worker_name(request, data.worker_name)
    now_t = time.time()
    w_clean = str(data.worker_name or "").strip()
    valid_w = bool(w_clean) and w_clean.lower() != "unknown"
    if valid_w:
        mc.active_workers[data.worker_name] = now_t
        mc.worker_versions[data.worker_name] = data.version or mc.WORKER_VERSION
        if data.telemetry:
            mc.record_telemetry_sample(data.worker_name, data.telemetry)
        if data.log_lines:
            mc.append_worker_logs(data.worker_name, data.log_lines)
        if data.windows_settings_state and isinstance(data.windows_settings_state, dict):
            mc.record_worker_windows_settings_state(data.worker_name, data.windows_settings_state)
    if data.ui_lang_override and data.ui_lang_override in ("en", "cs") and data.ui_lang_override != mc.AppState.ui_lang:
        mc.AppState.ui_lang = data.ui_lang_override
        mc.save_manager_config()

    try:
        with db_scope(immediate=True) as db:
            pol = db.query(models.WorkerPolicy).filter(models.WorkerPolicy.worker_name == data.worker_name).first() if valid_w else None
            pol_dirty = False
            if pol and data.power_mode_override and data.power_mode_override in mc.VALID_POWER_MODES:
                pol.power_mode = data.power_mode_override
                pol_dirty = True
            if pol and data.custom_cores_override is not None:
                pol.custom_cores = mc.serialize_custom_cores_list(data.custom_cores_override)
                pol_dirty = True
            if pol and data.is_enabled_override is not None:
                pol.is_enabled = bool(data.is_enabled_override)
                if pol.is_enabled:
                    mc.AppState.maintenance_mode = False
                    mc.clear_worker_intake_off_reason(data.worker_name)
                pol_dirty = True
            if pol_dirty:
                db.commit()
                mc.save_manager_config(db)
            p_mode = (getattr(pol, 'power_mode', 'AUTO') or "AUTO") if pol else "AUTO"
            c_cores, n_hours = mc.parse_custom_cores_list(getattr(pol, 'custom_cores', '')) if pol else [], mc.worker_night_hours(pol)
            is_en = bool(pol.is_enabled and not mc.AppState.maintenance_mode) if pol else True

            job = (
                db.query(models.Job)
                .options(defer(models.Job.hb_json_payload))
                .filter(models.Job.id == job_id)
                .first()
            )
            if not job:
                return {"success": True, "status": "CANCELLED", "is_paused": False, "power_mode": p_mode, "is_enabled": is_en, "ui_lang": mc.AppState.ui_lang, "ui_theme": mc.ui_theme(), "telemetry_source": mc.AppState.telemetry_source, "ram_format": mc.AppState.ram_format}

            base_r = {"power_mode": p_mode, "is_enabled": is_en, "ui_lang": mc.AppState.ui_lang, "ui_theme": mc.ui_theme(), "telemetry_source": mc.AppState.telemetry_source, "ram_format": mc.AppState.ram_format}
            if job.status == "COMPLETED" and valid_w and job.worker_name and job.worker_name != data.worker_name:
                # úlohu už dokončil jiný worker → tenhle ať zastaví (dřív dostal „COMPLETED“ a převáděl dál)
                return _revoked_resp(job_id, data.worker_name, job.worker_name, **base_r)
            if job.status in ["COMPLETED", "CANCELLED", "ERROR"]:
                return {"success": True, "status": job.status, "is_paused": False, **base_r}
            if job.status == "PAUSED":
                # Pozastavenou úlohu uživatel schválně pozastavil – update_progress ji nikdy samovolně neoživuje.
                return {"success": True, "status": "PAUSED", "is_paused": True, **base_r}

            if valid_w and not job.worker_name and _was_given_back(job_id, data.worker_name):
                return _revoked_resp(job_id, data.worker_name, "", **base_r)      # připravená úloha už je zpátky ve frontě (níže)
            back = sq.flow_back(job, data.worker_name, data.version, is_en) if valid_w and job.worker_name == data.worker_name else ""
            if back:
                _give_back(job, back)
                db.commit()
                return _revoked_resp(job_id, data.worker_name, "", **base_r)

            left_j = mc.left_job(job_id, data.worker_name) if valid_w else {}
            if left_j and mc.worker_left_info(data.worker_name):
                # hlášení, které doběhlo až po odhlášení workeru (2.16.0-dev.19): úloha už čeká ve frontě na jiný worker
                return {"success": True, "status": "WAITING", "is_paused": False, **base_r}

            if job.status == "WAITING" and valid_w and (job.worker_name is None or job.worker_name == data.worker_name):
                if _claim_waiting_job(db, job.id):
                    job.status = "IN_PROGRESS"
                    job.worker_name = data.worker_name
                    _resume_left_job(job, data.worker_name, left_j)
                else:
                    db.refresh(job)

            if valid_w and job.worker_name and job.worker_name != data.worker_name:
                if _has_revoke_note(job_id, data.worker_name):      # už jednou prohrál – žádné přeskakování zpět
                    return _revoked_resp(job_id, data.worker_name, job.worker_name, **base_r)
                c_rank = 3 if (float(data.fps_current or 0) > 0 or float(data.fps_avg or 0) > 0) else 1
                wins, why = _contender_wins(job, c_rank, data.progress, data.eta_sec)
                if not wins:
                    return _revoked_resp(job_id, data.worker_name, job.worker_name, why, **base_r)
                _hand_over_job(job, data.worker_name, why)
                job.status = "IN_PROGRESS"
                _pop_revoke_note(job_id, data.worker_name)

            mc.job_heartbeats[job_id] = now_t

            if data.is_paused_override is not None:
                setattr(job, "is_paused", bool(data.is_paused_override))

            job.progress = data.progress
            job.worker_version = data.version
            job.fps_current = data.fps_current
            job.fps_avg = data.fps_avg or data.fps_current
            job.speed_mbps = data.speed_mbps
            job.elapsed_sec = data.elapsed_sec
            job.eta_sec = data.eta_sec
            mc.note_job_hb_task(job_id, data.hb_task)
            mc.note_job_turn(job_id, data.turn)
            if data.transferred_bytes is not None:
                job.transferred_bytes = data.transferred_bytes
            if data.src_size_bytes is not None and data.src_size_bytes > 0:
                job.src_size_bytes = data.src_size_bytes
            if data.is_net_fallback is not None:
                job.is_net_fallback = data.is_net_fallback
            if data.net_fallback_reason:
                job.net_fallback_reason = str(data.net_fallback_reason)[:500]
            elif data.is_net_fallback is False:
                job.net_fallback_reason = None
            if data.v_bitrate_in_kbps is not None and data.v_bitrate_in_kbps > 0:
                job.v_bitrate_in_kbps = 0 if data.v_bitrate_in_kbps == 2500 else data.v_bitrate_in_kbps
            if data.a_bitrate_in_kbps is not None and data.a_bitrate_in_kbps > 0:
                job.a_bitrate_in_kbps = data.a_bitrate_in_kbps
            if data.premux_applied is not None:
                job.premux_applied = data.premux_applied
            if data.premux_status:
                setattr(job, "premux_status", data.premux_status)
            if data.devs is not None:
                job.hbc_devs = ad.store_runtime(getattr(job, "hbc_devs", None), data.devs)
                prep.premux_fail_note(db, job, data.devs, data.version)

            if job.status in ("PREMUX", "IN_PROGRESS", "STAGING") and data.step_message is not None:
                # STAGING (2.15, D-1): „Sdílená kopie (ID …)“ – úloha čeká na kopii zdroje, kterou dělá jiná úloha
                setattr(job, "disk_hold_reason", data.step_message)

            st = job.status
            paused_flag = bool(getattr(job, "is_paused", False))
            force_up = (job_id in mc.manual_upload_release_ids)
            if valid_w and job.worker_name == data.worker_name:
                mc.eta_note_progress(job, data.worker_name, paused_flag, data.fps_current, data.fps_avg, now_t)
            db.commit()
            return {
                "success": True,
                "status": st,
                "is_paused": paused_flag,
                "power_mode": p_mode,
                "night_hours": n_hours,
                "wake": wake.relay(data.worker_name),
                "custom_cores": c_cores,
                "is_enabled": is_en,
                "ui_lang": mc.AppState.ui_lang,
                "ui_theme": mc.ui_theme(),
                "telemetry_source": mc.AppState.telemetry_source,
                "ram_format": mc.AppState.ram_format,
                "force_upload": force_up,
                "pending_windows_settings": mc.get_pending_worker_windows_settings(data.worker_name) if valid_w else None,
            }
    except HTTPException:
        raise
    except Exception as e:
        mc.logger.error(f"Error in update_progress #{job_id}: {e}")
        raise HTTPException(status_code=503, detail="database_busy")


@fastapi_app.post("/api/jobs/{job_id}/request_upload")
def job_request_upload_slot(job_id: int, req: UploadSlotRequest, request: Request):
    _guard_worker_name(request, req.worker_name)
    if mc.worker_left_info(req.worker_name):
        # worker mezitím končí (2.16.0-dev.19): hotový film si nechá a nahraje ho, až se vrátí
        return {"allowed": False, "reason": mc.T("api_worker_left_held_reason", req.worker_name)}
    mc.active_workers[req.worker_name] = time.time()
    # 2.18.0-dev.2: volné místo se zjišťuje a vlastní rozdělané nahrávání maže mimo zápisovou transakci (čte a píše NAS)
    res = _upload_slot_try(job_id, req, last=False)
    if res is None:
        # místo zabírá vlastní rozdělané nahrávání téhle úlohy → smazat ho a zeptat se znovu
        _relay_drop_parts([p for p, j in _relay_parts_update().items() if j == job_id])
        res = _upload_slot_try(job_id, req, last=True)
    return res


def _upload_slot_try(job_id: int, req, last: bool):
    """Jeden pokus o přidělení místa. None = málo místa, ale úloha tu má vlastní rozdělané nahrávání (jen když last=False)."""
    slot_reserved = False
    free_b = mc.outputs_free_bytes()
    own_parts = False if last else any(j == job_id and p not in _relay_busy for p, j in _relay_parts_update().items())
    try:
        with db_scope(commit=True, immediate=True) as db:
            job = (
                db.query(models.Job)
                .options(defer(models.Job.hb_json_payload))
                .filter(models.Job.id == job_id)
                .first()
            )
            if not job or job.status in ("CANCELLED", "COMPLETED"):
                return {"allowed": False, "obsolete": True, "reason": mc.T("api_upload_obsolete_job")}
            if job.worker_name and job.worker_name != req.worker_name:
                wins, why = _contender_wins(job, 4)
                if not wins:
                    return {"allowed": False, "obsolete": True, "reason": mc.T("api_revoked_note", job.worker_name, why)}
                _hand_over_job(job, req.worker_name, why)
                _pop_revoke_note(job_id, req.worker_name)

            mc.job_heartbeats[job_id] = time.time()
            res = mc.request_output_upload_slot(job_id, req.worker_name, req.out_size_bytes, force_override=req.force, free_b=free_b)
            if not res.get("allowed") and own_parts:
                return None
            slot_reserved = bool(res.get("allowed"))

            # i úloha ve stavu ERROR / WAITING (worker po výpadku vypadl z fronty) se hotovým převodem „oživí“
            if job.status in ("WAITING", "ERROR"):
                mc.append_manager_log(mc.T("api_job_finished_back", job_id, req.worker_name))
                mc.forget_left_job(job_id)
                if job.error_code in mc.JOB_INFO_CODES:
                    job.error_code = job.error_detail = None
            setattr(job, "is_paused", False)
            job.worker_name = req.worker_name
            if req.out_size_bytes > 0:
                job.out_size_bytes = req.out_size_bytes
            if res["allowed"]:
                job.status = "COPYING"
                setattr(job, "disk_hold_reason", "")
            else:
                was_waiting = (job.status == "WAITING_DISK")
                job.status = "WAITING_DISK"
                job.progress = 100.0
                job.fps_current = 0.0
                job.speed_mbps = 0.0
                setattr(job, "disk_hold_reason", res["reason"])
                mc.record_disk_hold_entered(job_id)
                if not was_waiting:
                    mc.append_manager_log(
                        mc.T("api_job_held_waiting_disk", job_id, job.original_filename, req.worker_name, res['reason'])
                    )
        return res
    except HTTPException:
        if slot_reserved:
            mc.release_output_upload_slot(job_id)
        raise
    except Exception as e:
        if slot_reserved:
            mc.release_output_upload_slot(job_id)
        mc.logger.error(f"Error in job_request_upload_slot #{job_id}: {e}")
        raise HTTPException(status_code=503, detail="database_busy")


@fastapi_app.post("/api/jobs/{job_id}/waiting_disk")
def job_report_waiting_disk(job_id: int, req: WaitingDiskReport, request: Request):
    _guard_worker_name(request, req.worker_name)
    mc.active_workers[req.worker_name] = time.time()

    obsolete = False
    try:
        with db_scope(commit=True, immediate=True) as db:
            job = (
                db.query(models.Job)
                .options(defer(models.Job.hb_json_payload))
                .filter(models.Job.id == job_id)
                .first()
            )
            if job and job.worker_name and job.worker_name != req.worker_name \
                    and job.status in ("IN_PROGRESS", "STAGING", "PREMUX", "COPYING", "WAITING_DISK"):
                wins, why = _contender_wins(job, 5)           # hotový převod čeká na místo → vyhrává nad nedokončeným
                if wins:
                    _hand_over_job(job, req.worker_name, why)
                    _pop_revoke_note(job_id, req.worker_name)
            if (
                job
                and job.status in ("IN_PROGRESS", "STAGING", "PREMUX", "COPYING", "WAITING_DISK", "WAITING", "ERROR")
                and (job.worker_name is None or job.worker_name == req.worker_name)
            ):
                mc.release_output_upload_slot(job_id)
                mc.job_heartbeats[job_id] = time.time()
                if job.status in ("WAITING", "ERROR"):
                    mc.append_manager_log(mc.T("api_job_finished_back", job_id, req.worker_name))
                job.status = "WAITING_DISK"
                setattr(job, "is_paused", False)
                job.worker_name = req.worker_name
                job.progress = 100.0
                job.fps_current = 0.0
                job.speed_mbps = 0.0
                if req.out_size_bytes > 0:
                    job.out_size_bytes = req.out_size_bytes
                if req.src_size_bytes and req.src_size_bytes > 0:
                    job.src_size_bytes = req.src_size_bytes
                if req.v_bitrate_in_kbps and req.v_bitrate_in_kbps != 2500:
                    job.v_bitrate_in_kbps = req.v_bitrate_in_kbps
                if req.a_bitrate_in_kbps:
                    job.a_bitrate_in_kbps = req.a_bitrate_in_kbps
                if req.v_bitrate_out_kbps:
                    job.v_bitrate_out_kbps = req.v_bitrate_out_kbps
                if req.a_bitrate_out_kbps:
                    job.a_bitrate_out_kbps = req.a_bitrate_out_kbps
                setattr(job, "disk_hold_reason", req.reason or mc.T("api_waiting_free_space_outputs"))
                mc.record_disk_hold_entered(job_id)
            else:
                obsolete = True
    except HTTPException:
        raise
    except Exception as e:
        mc.logger.error(f"Error in job_report_waiting_disk #{job_id}: {e}")
        raise HTTPException(status_code=503, detail="database_busy")
    return {"success": not obsolete, "obsolete": obsolete}


def _update_job_phase(job_id: int, new_status: str, reset_transfer: bool = False, premux_trying: bool = False, w_name: str = ""):
    try:
        with db_scope(commit=True, immediate=True) as db:
            job = (
                db.query(models.Job)
                .options(defer(models.Job.hb_json_payload))
                .filter(models.Job.id == job_id)
                .first()
            )
            if job and w_name and (job.worker_name != w_name if job.worker_name else _was_given_back(job_id, w_name)):
                return {"success": False, "status": "REVOKED"}      # fázi mění jen worker, který úlohu má
            lj = mc.left_job(job_id, w_name) if job and w_name else {}
            if lj and job.status == "WAITING" and not mc.worker_left_info(w_name) and _claim_waiting_job(db, job_id):
                job.worker_name = w_name                            # probuzený počítač pokračuje (např. rovnou kopírováním)
                job.status = "IN_PROGRESS"
                _resume_left_job(job, w_name, lj)
            if job and (mc.worker_left_info(w_name) or (job.status == "WAITING" and mc.is_left_job(job_id))):
                # hlášení, které doběhlo až po odhlášení workeru (2.16.0-dev.19): úloha už je ve frontě (nebo čeká hotový
                # film na jeho návrat) a fáze končícího převodu na tom nic nemění
                return {"success": False, "status": "LEFT"}
            if job and job.status in ("WAITING", "PAUSED"):
                # úloha mezitím spadla do fronty (výpadek spojení), worker na ní ale pořád dělá: má ji zase on, jako u průběhu. Odložená
                # zůstane odložená. Dřív z ní byla běžící úloha bez workeru (2.19.0-dev.7).
                if job.status == "PAUSED" or not w_name or not _claim_waiting_job(db, job_id):
                    return {"success": False, "status": job.status}
                job.worker_name = w_name
            if job and job.status not in ["CANCELLED", "COMPLETED", "ERROR"]:
                mc.job_heartbeats[job_id] = time.time()
                job.status = new_status
                if new_status != "IN_PROGRESS":
                    setattr(job, "is_paused", False)
                if reset_transfer:
                    job.transferred_bytes = 0
                    job.speed_mbps = 0.0
                if premux_trying:
                    setattr(job, "premux_status", "TRYING")
                else:
                    setattr(job, "disk_hold_reason", "")
    except HTTPException:
        raise
    except Exception as e:
        mc.logger.error(f"Error in _update_job_phase #{job_id} -> {new_status}: {e}")
        raise HTTPException(status_code=503, detail="database_busy")
    return {"success": True}


@fastapi_app.post("/api/jobs/{job_id}/staging")
def job_staging(job_id: int, request: Request):
    return _update_job_phase(job_id, "STAGING", w_name=_hdr_worker_name(request))


@fastapi_app.post("/api/jobs/{job_id}/premux")
def job_premux(job_id: int, request: Request):
    return _update_job_phase(job_id, "PREMUX", premux_trying=True, w_name=_hdr_worker_name(request))


@fastapi_app.post("/api/jobs/{job_id}/encoding")
def job_encoding(job_id: int, request: Request):
    sq.flow_start(job_id)
    return _update_job_phase(job_id, "IN_PROGRESS", reset_transfer=True, w_name=_hdr_worker_name(request))


@fastapi_app.post("/api/jobs/{job_id}/copying")
def job_copying(job_id: int, request: Request):
    return _update_job_phase(job_id, "COPYING", w_name=_hdr_worker_name(request))


@fastapi_app.post("/api/jobs/{job_id}/complete")
def complete_job(request: Request, job_id: int, data: CompleteData = None):
    _guard_worker_name(request, getattr(data, "worker_name", ""))
    c_name = _hdr_worker_name(request) or str(getattr(data, "worker_name", "") or "").strip()
    try:
        with db_scope(commit=True, immediate=True) as db:
            job = db.query(models.Job).filter(models.Job.id == job_id).first()
            if not job:
                mc.release_output_upload_slot(job_id)
                return {"success": True}
            if job.status == "CANCELLED":
                mc.release_output_upload_slot(job_id)
                # zrušená úloha zůstane zrušená; 200, aby worker dokončení neopakoval donekonečna
                out_p = (data.final_dest_path if data and data.final_dest_path else "") or (job.dest_path or "")
                mc.append_manager_log(mc.T("api_complete_rejected_cancelled", job_id, c_name or "?", out_p))
                return {"success": False, "rejected": "cancelled"}
            if job.status == "COMPLETED":
                # Duplicitní / opožděné complete_job nesmí přepsat metadata ani cestu vítězného workeru!
                mc.release_output_upload_slot(job_id)
                return {"success": True, "already_completed": True}
            if c_name and job.worker_name and job.worker_name != c_name:
                _hand_over_job(job, c_name, mc.T("api_takeover_r_finished"))   # dokončený převod vyhrává
            elif job.enc_worker:
                mc.append_manager_log(mc.T("hand_log_saved", job_id, job.original_filename, job.worker_name, job.enc_worker))
                job.worker_name = job.enc_worker                    # hotový film jen držel, převedl ho jiný worker (2.20.0-dev.8)

            mc.release_output_upload_slot(job_id)

            job.status = "COMPLETED"
            setattr(job, "is_paused", False)
            job.progress = 100.0
            job.completed_at = datetime.datetime.utcnow()
            job.error_code = None
            job.error_detail = None
            setattr(job, "disk_hold_reason", "")
            if data:
                cand_w = str(getattr(data, "worker_name", "") or "").strip()
                cur_w = str(job.worker_name or "").strip()
                # Nikdy nepřepisovat existujícího workera prázdnou hodnotou nebo 'Unknown'
                if cand_w and cand_w.lower() != "unknown" and (not cur_w or cur_w.lower() == "unknown"):
                    job.worker_name = cand_w
                if data.version:
                    job.worker_version = data.version
                job.src_size_bytes = data.src_size_bytes
                job.out_size_bytes = data.out_size_bytes
                job.duration_sec = data.duration_sec
                job.subs_removed = data.subs_removed
                job.subs_status = data.subs_status
                if data.v_bitrate_in_kbps is not None and data.v_bitrate_in_kbps > 0:
                    job.v_bitrate_in_kbps = 0 if data.v_bitrate_in_kbps == 2500 else data.v_bitrate_in_kbps
                if data.a_bitrate_in_kbps:
                    job.a_bitrate_in_kbps = data.a_bitrate_in_kbps
                if data.v_bitrate_out_kbps:
                    job.v_bitrate_out_kbps = data.v_bitrate_out_kbps
                if data.a_bitrate_out_kbps:
                    job.a_bitrate_out_kbps = data.a_bitrate_out_kbps
                if data.mkv_stats_written is not None:
                    job.mkv_stats_written = data.mkv_stats_written
                if data.lpcm_tracks_muxed is not None:
                    setattr(job, "lpcm_Tracks_muxed", data.lpcm_tracks_muxed)
                if data.premux_applied is not None:
                    job.premux_applied = data.premux_applied
                cur_pm = getattr(job, "premux_status", "") or ""
                if data.premux_status:
                    setattr(job, "premux_status", data.premux_status)
                elif data.premux_applied:
                    setattr(job, "premux_status", "OK")
                elif cur_pm == "TRYING":
                    setattr(job, "premux_status", "FALLBACK")
                elif mc.is_job_disc_or_iso(job):
                    setattr(job, "premux_status", "FALLBACK" if mc.AppState.smart_premux else "OFF")
                if data.final_dest_path:
                    job.dest_path = data.final_dest_path
                if data.devs is not None:
                    job.hbc_devs = ad.store_runtime(getattr(job, "hbc_devs", None), data.devs)
                    prep.premux_fail_note(db, job, data.devs, data.version or job.worker_version, done=True)
                job.hbc_out = ad.out_tracks(data.out_tracks)
            # Nové úlohy: „Převedeno“ u zdroje i po smazání historie (2.16.0-dev.4) – S6 (2.16.0-dev.16, AUD-1.8): až po
            # zápisu skutečné cesty výsledku (worker mohl název upravit, např. „Název [ID 1234].mkv“ při kolizi)
            prep.record_done(db, job)
            if prep.is_trial(job.range_duration_sec, job.video_duration_sec):         # jen kousek filmu na zkoušku: zdroj dostane novou úlohu na celý film (2.20.0-dev.17)
                _sids = [i for (i,) in db.query(models.PrepItem.source_id).filter(models.PrepItem.job_id == job_id)]
                after_tx(lambda: je.mark_dirty(_sids))
            mc.populate_job_static_metadata(job, allow_disk_probe=False)
            # Dokončené ukazují odchylky tak, jak byly při převodu (ne proti pozdějšímu Nastavení)
            job.hbc_devs = ad.freeze_static(getattr(job, "hbc_devs", None), getattr(job, "hbc_meta", None))
            job.hbc_plan = ad.freeze_plan(getattr(job, "hbc_plan", None),
                                          ad.lpcm_kept(data.lpcm_tracks_muxed, job.hbc_devs) if data else None)
            mc.record_job_to_encoding_stats(db, job)
            _eta_pol = db.query(models.WorkerPolicy).filter(models.WorkerPolicy.worker_name == job.worker_name).first() if job.worker_name else None
            mc.eta_record_completed_job(db, job, float(data.duration_sec or 0) if data else 0.0,
                                        getattr(_eta_pol, "power_mode", "") or "")
            mc.note_worker_job_success(job.worker_name or c_name)
            mc.clear_job_failure_record(job_id)
            _sz = size_test.check_done(job)                                          # předem změřená velikost proti skutečné (2.20.0-dev.16)
            if _sz:
                mc.append_manager_log(_sz)
            mc.append_manager_log(
                mc.T("api_job_completed", job_id, job.original_filename, job.worker_name)
            )
            mc.invalidate_analytics_cache()
            mc.job_heartbeats.pop(job_id, None)
            mc.job_assigned_time.pop(job_id, None)
    except HTTPException:
        raise
    except Exception as e:
        mc.logger.error(f"Error in complete_job #{job_id}: {e}")
        raise HTTPException(status_code=503, detail="database_busy")
    return {"success": True}


@fastapi_app.post("/api/jobs/{job_id}/cancel")
def worker_cancel_job(job_id: int, request: Request, data: JobCancelRequest = None):
    """
    Worker odmítl úlohu hned po přidělení (např. nedostupné úložiště bez HTTP relay).
    Úloha se bez penalizace (attempt_count se nemění) vrátí na začátek fronty.
    """
    _guard_worker_name(request, (data.worker_name if data else "") or "")
    w_req = mc.sanitize_display_name((data.worker_name if data else "") or "")
    reason = str((data.reason if data else "") or "")[:200]
    with db_scope(commit=True, immediate=True) as db:
        job = (
            db.query(models.Job)
            .options(defer(models.Job.hb_json_payload))
            .filter(models.Job.id == job_id)
            .first()
        )
        if not job:
            raise HTTPException(status_code=404, detail="Job not found")
        if job.status not in mc.ACTIVE_JOB_STATUSES:
            return {"ok": False, "detail": f"Job is {job.status}, nothing to cancel."}
        if w_req and job.worker_name and job.worker_name != w_req:
            return {"ok": False, "detail": "Job is assigned to another worker."}
        w_name = job.worker_name or w_req or "?"
        mc.reset_job_for_requeue(job, priority=mc.next_top_priority(db), clear_errors=False)
        mc.append_manager_log(mc.T("api_job_rejected_by_worker", job.id, job.original_filename, w_name, reason or "-"))
    return {"ok": True}


@fastapi_app.post("/api/jobs/{job_id}/error")
def worker_reported_error(request: Request, job_id: int, data: ErrorData = None):
    _guard_worker_name(request, getattr(data, "worker_name", ""))
    caller_w = _hdr_worker_name(request) or str(getattr(data, "worker_name", "") or "").strip()
    # 2.17.0-dev.3: je zdroj na Manageru? – zjistit PŘED zápisovou transakcí. Čte NAS; dřív se četl s drženým zámkem
    # zápisu do databáze, takže pomalý NAS zdržel všechny ostatní zápisy (průběh úloh, web, Příprava).
    nas_pre = None
    if data and data.error_type in ("FILE", "NETWORK"):
        try:
            with db_scope() as db0:
                j0 = db0.query(models.Job.source_path, models.Job.hb_json_payload, models.Job.worker_name).filter(
                    models.Job.id == job_id).first()
            if j0:
                _, _, f0 = mc.resolve_input_path_smart(j0[0] or mc.extract_orig_source_from_payload(j0[1]), mc.get_manager_inputs_dir())
                nas_pre = {"found": bool(f0), "gone": (not f0) and mc.sources_gone(j0[2] or caller_w)}
        except HTTPException:
            raise
        except Exception:
            nas_pre = None
    try:
        with db_scope(commit=True, immediate=True) as db:
            job = db.query(models.Job).filter(models.Job.id == job_id).first()
            if not job:
                mc.release_output_upload_slot(job_id)
                return {"success": True}

            if job.status in ("COMPLETED", "CANCELLED"):
                # Opožděná chyba nesmí nikdy vrátit už hotový nebo zrušený film zpět do fronty!
                return {"success": False, "ignored": job.status.lower()}

            if caller_w and job.worker_name and job.worker_name != caller_w:
                # Opožděná chyba od starého workeru nesmí poškodit práci nového vlastníka ani mu přičíst FILE chybu!
                mc.logger.info(
                    f"Ignoring stale error report for job #{job_id} from '{caller_w}' (owned by '{job.worker_name}', status={job.status})."
                )
                return {"success": False, "ignored": "not_owner"}

            if job.status == "WAITING" and not job.worker_name and mc.left_job(job_id, caller_w):
                # worker se odhlásil a Manager mu úlohu vrátil do fronty; chyba patří převodu, který ukončilo vypnutí
                # nebo uspání počítače – pokus se nepočítá (2.16.0-dev.19)
                return {"success": False, "ignored": "worker_left"}

            mc.release_output_upload_slot(job_id)
            setattr(job, "is_paused", False)

            e_type = data.error_type if data else "GENERIC"
            if data and data.version:
                job.worker_version = data.version
            w_name = job.worker_name or caller_w

            if e_type in ("FILE", "NETWORK"):          # NETWORK dnes žádný worker neposílá – stejné chování jako FILE
                if nas_pre is None:
                    orig_s = job.source_path or mc.extract_orig_source_from_payload(job.hb_json_payload)
                    _, _, found_mgr = mc.resolve_input_path_smart(orig_s, mc.get_manager_inputs_dir())
                    nas_pre = {"found": bool(found_mgr), "gone": None}
                found_mgr = nas_pre["found"]
                if found_mgr:
                    # zdroj na Manageru je → chyba je na straně workeru: úloha zpět, worker pauza / po 3× vypnout příjem
                    mc.note_worker_file_error(db, w_name)
                    mc.reset_job_for_requeue(job, priority=mc.next_top_priority(db), clear_errors=False)
                    job.error_code = "ERR_NAS_UNREACHABLE"
                    job.error_detail = w_name or ""
                elif (nas_pre["gone"] if nas_pre["gone"] is not None else mc.sources_gone(w_name)):
                    # vypadl NAS i pro Manager: úloha, kterou si worker vzal těsně předtím, počká ve frontě jako ostatní
                    # (hold_jobs_without_inputs) a pokus se nepočítá; do 2.16.0-dev.23 skončila chybou „zdroj nenalezen“
                    mc.reset_job_for_requeue(job, priority=mc.next_top_priority(db), clear_errors=False)
                    job.error_code = "ERR_NAS_UNREACHABLE"
                    job.error_detail = w_name or ""
                else:
                    job.attempt_count += 1
                    job.status = "ERROR"
                    job.error_code = "ERR_SOURCE_MISSING"
                    mc.job_heartbeats.pop(job.id, None)
                    mc.job_assigned_time.pop(job.id, None)
            elif data and data.error_code == mc.ERR_NO_DV:
                # HandBrake na workeru by vynechal Dolby Vision (2.16.0-dev.28): „lib“ = jiný worker ho umět může, úloha
                # na něj počká a pokus se nepočítá; „enc“ = neumí ho kodér úlohy a barvy by byly špatné všude
                prof, why = (str(data.error_detail or "").split("|") + ["", ""])[:2]
                if why == "enc":
                    job.status = "ERROR"
                    mc.job_heartbeats.pop(job.id, None)
                    mc.job_assigned_time.pop(job.id, None)
                else:
                    mc.note_worker_no_dv(w_name or "")
                    mc.note_job_dv(job.id)
                    mc.reset_job_for_requeue(job, priority=mc.next_top_priority(db), clear_errors=False)
                job.error_code = mc.ERR_NO_DV
                job.error_detail = f"{prof}|{why}|{w_name or ''}"
                mc.append_manager_log(mc.T("api_job_no_dv_enc" if why == "enc" else "api_job_no_dv", job_id, job.original_filename, w_name or "?", prof))
                return {"success": True}
            elif data and data.error_code == mc.ERR_HB_OLD:
                # Úloha potřebuje HandBrake 1.12 a worker má starší (2.17.0-dev.1): zpět do fronty bez započteného pokusu,
                # dostane ji jen worker s HandBrake 1.12 (worker_hb_ok_for)
                need = str(data.error_detail or "")
                job.hb_min = job.hb_min or "1.12"
                mc.reset_job_for_requeue(job, priority=mc.next_top_priority(db), clear_errors=False)
                job.error_code = mc.ERR_HB_OLD
                job.error_detail = f"{need}|{mc.worker_hb_version(w_name or '')}|{w_name or ''}"
                mc.append_manager_log(mc.T("api_job_hb_old", job_id, job.original_filename, w_name or "?",
                                           mc.worker_hb_version(w_name or "") or "?"))
                return {"success": True}
            elif data and data.error_code == "ERR_HELD_OUTPUT_LOST":
                mc.mark_held_disk_job_lost(db, job, w_name or "")
                return {"success": True}
            else:
                err_code = data.error_code if (data and data.error_code) else "ERR_HB_FAILED"
                # Zdroj se nevejde na disk workeru (bez sdílených složek ho stahuje celý): není to chyba úlohy – když ji může
                # vzít jiný worker, kterému se to ještě nestalo, pokus se nepočítá (2.16.0-dev.20)
                if not (err_code == "ERR_WORKER_DISK_FULL" and w_name
                        and any(not mc.job_avoids_worker(job, x) for x in mc.job_other_candidates(db, job, exclude={w_name}))):
                    job.attempt_count += 1
                raw_det = data.error_detail if (data and data.error_detail) else ""
                err_det = f"[{w_name}] {raw_det}".strip() if w_name else raw_det
                # Fáze chyby (2.14): worker hlásí, jestli selhal samotný HandBrake (encode), kontrola výstupu (audit),
                # nebo něco jiného (kopírování zdroje, síť, ukládání). Starší workery fázi neposílají – podle textu.
                phase = str(getattr(data, "error_phase", "") or "").strip().lower() if data else ""
                audit_fail = phase == "audit" or (not phase and mc.is_output_check_failure_text(raw_det))
                hb_fail = phase == "encode" or (not phase and any(
                    m in raw_det for m in ("HandBrake failed (code", "Output video file was not created")))
                # Kodér grafiky se pozastaví jen po selhání HandBrake – chyba sítě, ukládání nebo kontroly výstupu
                # za kodér nemůže. Worker kodér hned znovu otestuje a když test projde, pokračuje (note_gpu_job_failure).
                if err_code == "ERR_HB_FAILED" and w_name and hb_fail:
                    mc.note_gpu_job_failure(w_name, job)
                if w_name:
                    mc.note_job_failure(job, w_name, audit=audit_fail, encode=err_code == "ERR_HB_FAILED" and hb_fail)
                # Neprošlá kontrola výstupu (2.14): nejvýš jeden další pokus, a to na jiném workeru
                stop_reason = ""
                if audit_fail and job.attempt_count < 3:
                    if mc.job_output_check_failures(job) >= 2:
                        stop_reason = mc.T("api_job_output_check_reason_second")
                    elif not mc.job_other_candidates(db, job, exclude={w_name} if w_name else ()):
                        stop_reason = mc.T("api_job_output_check_reason_no_other")
                if job.attempt_count >= 3 or stop_reason:
                    job.status = "ERROR"
                    job.error_code = err_code
                    job.error_detail = f"{err_det} – {stop_reason}" if stop_reason else err_det
                    mc.job_heartbeats.pop(job.id, None)
                    mc.job_assigned_time.pop(job.id, None)
                    if stop_reason:
                        mc.append_manager_log(mc.T("api_job_output_check_stop", job_id, job.original_filename, stop_reason))
                else:
                    mc.reset_job_for_requeue(job, priority=mc.next_top_priority(db), clear_errors=False)
                    job.error_code = err_code
                    job.error_detail = err_det
                    if w_name and mc.job_other_candidates(db, job, exclude={w_name}):
                        mc.append_manager_log(mc.T("api_job_retry_other_audit" if audit_fail else "api_job_retry_other",
                                                   job_id, w_name))

            mc.append_manager_log(
                mc.T("api_job_error", job_id, job.original_filename, w_name, job.error_code, job.error_detail or '')
            )
    except HTTPException:
        raise
    except Exception as e:
        mc.logger.error(f"Error in worker_reported_error #{job_id}: {e}")
        raise HTTPException(status_code=503, detail="database_busy")
    return {"success": True}


@fastapi_app.get("/api/jobs/{job_id}/status")
def get_job_status(job_id: int, request: Request, worker_name: str = "", held_check: bool = False):
    """Čistě čtecí (read-only) kontrola stavu úlohy – nikdy nemění stav v databázi."""
    _guard_worker_name(request, worker_name)
    now_t = time.time()
    if worker_name:
        mc.active_workers[worker_name] = now_t
    try:
        with db_scope() as db:
            job = (
                db.query(models.Job)
                .options(defer(models.Job.hb_json_payload))
                .filter(models.Job.id == job_id)
                .first()
            )
            if not job:
                return {"status": "CANCELLED", "worker_name": None, "is_paused": False, "ui_lang": mc.AppState.ui_lang}
            if worker_name and job.worker_name == worker_name and job.status in mc.ACTIVE_JOB_STATUSES:
                mc.job_heartbeats[job_id] = now_t
            if worker_name and job.worker_name and job.worker_name != worker_name and \
                    (job.status in mc.ACTIVE_JOB_STATUSES or job.status == "COMPLETED"):
                return {"status": "REVOKED", "worker_name": job.worker_name, "is_paused": False, "ui_lang": mc.AppState.ui_lang,
                        "reason": _get_revoke_note(job_id, worker_name), "handed": bool(job.enc_worker)}
            return {
                "status": job.status,
                "worker_name": job.worker_name,
                "is_paused": bool(getattr(job, "is_paused", False)),
                "force_upload": (job_id in mc.manual_upload_release_ids),
                "ui_lang": mc.AppState.ui_lang
            }
    except HTTPException:
        raise
    except Exception as e:
        mc.logger.error(f"Error in get_job_status #{job_id}: {e}")
        raise HTTPException(status_code=503, detail="database_busy")


# ==============================================================================
# V2 API ENDPOINTY PRO WEBOVÉ ROZHRANÍ (SPA) & GHCR KONTEJNEROVÝ UPDATER
# ==============================================================================
@fastapi_app.post("/api/v2/system/update_check")
def api_v2_check_ghcr_update(req: V2UpdateCheckRequest = None):
    force = True if req is None else bool(req.force)
    return {"ok": True, "manager_version": mc.MANAGER_VERSION, "github_updater": mc.check_ghcr_manager_update(force=force)}


@fastapi_app.post("/api/v2/system/update_apply")
def api_v2_apply_ghcr_update():
    res = mc.perform_cluster_self_update(reason="manual")
    if not res.get("ok"):
        raise HTTPException(status_code=400, detail=res.get("detail") or "GHCR update failed")
    return res


@fastapi_app.get("/api/selfupdate/status")
def api_v2_update_status():
    return {"ok": True, "manager_version": mc.MANAGER_VERSION, "github_updater": mc.get_github_update_state_snapshot()}


# ==============================================================================
# SADA NÁSTROJŮ (2.15): Manager si stahuje hotové nástroje z vydání tools-… na GitHubu (toolsets.py)
# ==============================================================================
def _toolset_payload(**extra) -> dict:
    out = {"ok": True, "toolset": mc.toolsets.status(), "binaries": mc.get_all_binaries_manifest(),
           "missing_binaries": mc.missing_needed_tools(), "binary_generation": mc.AppState.binary_generation}
    out.update(extra)
    return out


@fastapi_app.get("/api/binaries/status")
@fastapi_app.get("/api/v2/toolset")
def api_v2_toolset_status():
    return _toolset_payload()


@fastapi_app.post("/api/v2/toolset/check")
def api_v2_toolset_check():
    """Zkontrolovat novou sadu na GitHubu (kanál dev)."""
    return _toolset_payload(started=bool(mc.toolsets.request_check()))


@fastapi_app.post("/api/v2/toolset/switch")
def api_v2_toolset_switch():
    """Přejít na nejnovější sadu z GitHubu (vypnutá automatika nebo ručně nahraná sada)."""
    if not mc.toolsets.switch_to_newest():
        raise HTTPException(status_code=409, detail=mc.T("api_toolset_no_newer"))
    return _toolset_payload()


class ToolsetPrepareData(BaseModel):
    platform: str = "windows"


@fastapi_app.post("/api/v2/toolset/prepare")
def api_v2_toolset_prepare(data: ToolsetPrepareData):
    """S9 (2.16.0-dev.16): nástroje platformy předem (balíček Windows workeru s nástroji) – vrací hned, stav sleduje web."""
    plat = str(data.platform or "windows")
    if plat not in mc.toolsets.PLATFORMS:
        raise HTTPException(status_code=400, detail="bad_platform")
    return {"ok": True, **mc.toolsets.prepare_platform(plat)}


@fastapi_app.post("/api/v2/toolset/unpin")
def api_v2_toolset_unpin():
    """Po ručním nahrání: vrátit automatický výběr sady."""
    mc.toolsets.unpin()
    return _toolset_payload()


@fastapi_app.post("/api/v2/toolset/reinstall")
def api_v2_toolset_reinstall():
    """Stáhnout znovu všechny potřebné platformy aktivní sady (workery si pak nástroje stáhnou znovu)."""
    if not mc.toolsets.reinstall():
        raise HTTPException(status_code=409, detail=mc.T("api_toolset_none"))
    return _toolset_payload()


@fastapi_app.post("/api/v2/toolset/retry")
def api_v2_toolset_retry():
    """Po chybě (GitHub nedostupný, stažení selhalo) zkusit hned, ne až za 15 minut."""
    mc.toolsets.retry()
    return _toolset_payload()


@fastapi_app.post("/api/v2/toolset/upload")
def api_v2_toolset_upload(file: UploadFile = File(...), tools_json: Optional[UploadFile] = File(None)):
    """Ruční nahrání archivu platformy (bez internetu): hb-tools-…-linux-amd64.tar.xz / -linux-arm64.tar.xz /
    -windows-x64.zip z vydání tools-… na GitHubu, volitelně s tools.json téže sady (ověření archivu)."""
    tmp_p = mc.toolsets.new_upload_path()
    total = 0
    try:
        with open(tmp_p, "wb") as f:
            while True:
                blk = file.file.read(1024 * 1024)
                if not blk:
                    break
                total += len(blk)
                if total > mc.toolsets.MAX_ARCHIVE_BYTES:
                    raise HTTPException(status_code=413, detail=mc.T("ts_err_too_large", f"{mc.toolsets.MAX_ARCHIVE_BYTES // 1048576} MB"))
                f.write(blk)
        tj = None
        if tools_json is not None:
            tj = tools_json.file.read(mc.toolsets.MAX_META_BYTES + 1)
            if len(tj) > mc.toolsets.MAX_META_BYTES:
                raise HTTPException(status_code=413, detail=mc.T("ts_err_too_large", "tools.json"))
        try:
            res = mc.toolsets.install_uploaded(tmp_p, file.filename or "", tj or None)
        except mc.toolsets.ToolsetError as e:
            mc.append_manager_log(mc.T("mgr_toolset_upload_refused", file.filename or "?", str(e)))
            raise HTTPException(status_code=400, detail=str(e))
        return _toolset_payload(result=res)
    finally:
        try:
            os.remove(tmp_p)
        except OSError:
            pass


@fastapi_app.post("/api/v2/ui_prefs")
def api_v2_save_ui_prefs(req: UiPrefsRequest):
    """Uloží nastavení webového rozhraní na Manager (sdílená pro všechny prohlížeče)."""
    clean = mc.sanitize_ui_prefs(req.prefs or {})
    if clean:
        cur = dict(getattr(mc.AppState, "ui_prefs", {}) or {})
        cur.update(clean)
        mc.AppState.ui_prefs = cur
        mc.save_manager_config()
    return {"ok": True, "ui_prefs": mc.get_effective_ui_prefs()}


def _plain_json(d: dict):
    """Velká odpověď z obyčejných hodnot rovnou do JSON (2.19.0-dev.1). FastAPI by ji nejdřív celou prošlo a zkopírovalo – u fronty
    se 400 úlohami třetina času každé odpovědi, na kterou se web ptá každé 2 sekundy."""
    try:
        return JSONResponse(d)
    except TypeError:                         # hodnota, kterou JSON nezná (datum…)
        return JSONResponse(jsonable_encoder(d))


@fastapi_app.get("/api/v2/state")
def api_v2_get_state(request: Request):
    now_t = time.time()
    with db_scope() as db:
        raw_q = (
            db.query(models.Job)
            .options(defer(models.Job.hb_json_payload))
            .filter(models.Job.status.in_(["WAITING", "PAUSED", "ERROR", "CANCELLED"] + mc.ACTIVE_JOB_STATUSES))
            .all()
        )
        sorted_q = mc.sort_jobs_logic(raw_q)
        q_ser = [mc.serialize_job(j) for j in sorted_q]
        # Vizuální pořadí #1, #2, #3... se počítá v RAM bez přepisování celé fronty v SQLite
        disp_pos, wait_keys = 1, []
        for j_obj, d_obj in zip(sorted_q, q_ser):
            if j_obj.status in ("WAITING", "PAUSED"):
                d_obj["priority"] = disp_pos
                disp_pos += 1
                k = (j_obj.priority, j_obj.created_at, j_obj.id)
                if j_obj.status == "WAITING":
                    wait_keys.append(k)
                else:                                        # odložená je ve výpisu dole; kolikátá bude, až se vrátí (2.19.0-dev.1)
                    d_obj["back_at"] = bisect.bisect(wait_keys, k)
        mc.annotate_queue_duplicates(db, sorted_q, q_ser)

        act_by_w, held_by_w, used_slots_by_w, gpu_used_by_w = {}, {}, {}, {}
        for j in raw_q:
            if j.status in mc.COMPUTE_ACTIVE_STATUSES and j.worker_name:
                act_by_w[j.worker_name] = act_by_w.get(j.worker_name, 0) + 1
                if sq.flow_idle(j):                          # připravená úloha čeká, hotový film se jen ukládá: místo nedrží
                    continue
                g_dev = mc.job_gpu_device(j)
                if g_dev:   # úloha na grafice: mimo sloty procesoru (2.14)
                    gu = gpu_used_by_w.setdefault(j.worker_name, {})
                    gu[g_dev] = gu.get(g_dev, 0) + 1
                else:
                    used_slots_by_w[j.worker_name] = used_slots_by_w.get(j.worker_name, 0) + mc.get_job_weight(j)
            elif j.status == "WAITING_DISK" and j.worker_name:
                held_by_w[j.worker_name] = held_by_w.get(j.worker_name, 0) + 1

        pol_map = {p.worker_name: p for p in db.query(models.WorkerPolicy).all()}
        all_names = sorted(set(list(pol_map.keys()) + list(mc.active_workers.keys())))
        smart = sq.view(sorted_q, q_ser)               # kdy a kde která úloha začne a kdy bude hotová (2.19.0-dev.3)

        w_list, smart_on = [], sq.mode() == "on"
        svc_hb = prep.hb_version_nowait()
        for w_name in all_names:
            l_seen = mc.active_workers.get(w_name, 0)
            w_left = mc.worker_left_info(w_name)           # odhlášený worker (vypnutý počítač, ukončený program)
            on_flag = (now_t - l_seen) <= 45 if (l_seen and not w_left) else False
            pol = pol_map.get(w_name)
            # 2.15.0-dev.21: offline worker bez živého hlášení (po restartu Manageru) = poslední známé údaje z databáze;
            # worker, o kterém Manager nic neví, má neznámý systém (is_windows None) – dřív se ukazoval jako Windows
            disp = mc.worker_display_info(w_name)
            t_data = disp["telemetry"]
            os_k = mc.worker_os_kind(t_data)
            is_win = True if os_k == "windows" else (False if os_k == "linux" else None)
            arch_raw = (t_data.get("diag") or {}).get("arch") if isinstance(t_data.get("diag"), dict) else None
            hs_data = mc.worker_handshakes.get(w_name, {})
            u_loc = bool(pol.use_local_temp) if pol else mc.AppState.default_use_local_temp
            pm_ok = mc.is_worker_premux_capable(w_name, u_loc)
            cap_v = (pol.capability if pol else "all") or "all"
            a4k_v = mc.worker_allows_4k(pol) if pol else True
            def_ms = mc.default_slots_for_worker(pol) if pol else 4
            w_list.append({
                "worker_name": w_name,
                "hw_encoders": sorted(mc.worker_verified_encoders(w_name, t_data)),
                "gpu": mc.worker_gpu_summary(w_name, t_data),
                "is_online": on_flag,
                "last_seen_ts": int(l_seen) if l_seen else 0,
                "left": {"reason": w_left["reason"], "ts": int(w_left["ts"])} if w_left else None,
                "is_enabled": pol.is_enabled if pol else True,
                "cooldown_left_s": mc.worker_cooldown_left(w_name),
                "cooldown_reason": (mc.worker_cooldown.get(w_name) or {}).get("reason", ""),
                "intake_off_reason": "" if (not pol or pol.is_enabled) else mc.worker_intake_off_reason.get(w_name, ""),
                "active_jobs_count": act_by_w.get(w_name, 0),
                "used_slots": used_slots_by_w.get(w_name, 0),
                "gpu_slots": mc.worker_gpu_slots(pol) if pol else mc.GPU_SLOTS_DEFAULT,
                "gpu_slots_dev": mc.worker_gpu_slots_map(pol),
                "gpu_used": gpu_used_by_w.get(w_name, {}),
                "held_disk_jobs_count": held_by_w.get(w_name, 0),
                "max_slots": int(pol.max_slots if pol else def_ms),
                "capability": cap_v,
                "allow_4k": a4k_v,
                "smart_limit": mc.worker_smart_limit(w_name) if smart_on else "",      # co omezí chytrou frontu (jinak o rozlišení rozhoduje sama)
                "no_dv": mc.worker_no_dv(w_name),
                "hb12": mc.hbx.ver_at_least(mc.worker_hb_version(w_name), "1.12"),   # HandBrake 1.12 (2.17.0-dev.1)
                "staging_mode": (getattr(pol, "staging_mode", mc.AppState.default_staging_mode) if pol else mc.AppState.default_staging_mode) or mc.AppState.default_staging_mode,
                "power_mode": (getattr(pol, "power_mode", mc.AppState.default_power_mode) if pol else mc.AppState.default_power_mode) or mc.AppState.default_power_mode,
                "custom_cores": mc.parse_custom_cores_list(getattr(pol, "custom_cores", "")) if pol else [],
                "night_hours": mc.worker_night_hours(pol),
                "wake": wake.view(w_name, on_flag, w_left),       # tlačítko Probudit (2.19.0-dev.4)
                "prioritize_4k": bool(pol.prioritize_4k) if pol else mc.AppState.default_prioritize_4k,
                "svc_help": mc.worker_svc_help(pol),
                "svc_paused": bool(getattr(pol, "svc_paused", False)) if pol else False,
                "svc": _svc_card_view(w_name, svc_hb, disp["version"]),
                "tune": tune.view(w_name, pol, on_flag),
                "use_local_temp": u_loc,
                "premux_capable": pm_ok,
                "version": disp["version"],
                "seen_ip": "" if sec.is_masked_peer(mc.worker_seen_ip.get(w_name, "")) else mc.worker_seen_ip.get(w_name, ""),
                "target_version": mc.WORKER_VERSION,
                "is_windows": is_win,
                "arch": mc.normalize_cpu_arch(arch_raw) if arch_raw else "amd64",
                "info_cached_ts": disp["cached_ts"],
                "waits_for_tools": bool(on_flag and mc.worker_waits_for_tools(w_name)),
                "tools_platform": mc.worker_tools_platform(w_name),
                "tools_syncing": bool(on_flag and mc.worker_tools_syncing(w_name)),
                "windows_settings": mc.get_worker_windows_settings_view(w_name) if is_win is True else None,
                "telemetry": t_data,
                "handshake": hs_data,
                "storage": mc.worker_storage_view(w_name, t_data),
                "storage_lost": mc.worker_storage_lost(t_data),
                "history": list(mc.worker_telemetry_history.get(w_name, [])),
            })

        mc.enforce_premux_local_disk_guard(db)

        mf = mc.get_all_binaries_manifest()
        mgr_eng = mc.get_manager_engine_status(mf)
        out_telem = mc.get_output_storage_telemetry()
        ts_snap = mc.toolsets.status()
        ts_snap["missing_binaries"] = mc.missing_needed_tools()

        return _plain_json({
            "server_time": int(now_t),
            "version": mc.MANAGER_VERSION,
            "manager_version": mc.MANAGER_VERSION,
            "manager_uptime_s": int(time.monotonic() - mc.MANAGER_STARTED_MONO),
            "workers_connect_grace_s": mc.WORKERS_CONNECT_GRACE_S,
            "tz_offset_min": mc.utc_offset_minutes(),
            "eta_accuracy": mc.eta_accuracy_summary(),
            "smart": smart,
            "worker_target_version": mc.WORKER_VERSION,
            "maintenance_mode": mc.AppState.maintenance_mode,
            "output_storage": out_telem,
            "github_updater": mc.get_github_update_state_snapshot(),
            "ghcr_images": {"manager": mc.get_manager_image(), "worker": mc.get_worker_image(), "channel": mc.get_update_channel(), "project_url": mc.GITHUB_PROJECT_URL},
            "kofi_url": mc.KOFI_URL,
            "storage_mounts": {
                "inputs_dir": mc.get_manager_inputs_dir(),
                "outputs_dir": mc.get_manager_outputs_dir(),
                # z hlídání na pozadí (2.17.0-dev.3) – stav na disk NASu nesahá
                "inputs_ok": bool(mc.STORAGE.get("inputs").get("exists")),
                "outputs_ok": bool(mc.STORAGE.get("outputs").get("exists")) and bool(mc.STORAGE.get("outputs").get("writable")),
                "manager_engine": mgr_eng,
                "output_storage": out_telem,
            },
            "nas_volumes": mc.nas_volumes_view(),        # svazky s Inputs a Outputs: místo, téměř plný (2.17.0-dev.3)
            "nas_stall": mc.nas_stall_view(),            # disk nestíhá (od kdy, kde)
            "settings": {
                "ui_lang": mc.AppState.ui_lang,
                "onboarding_done": bool(getattr(mc.AppState, "onboarding_done", False)),
                "auto_clean_history": mc.AppState.auto_clean_history,
                "convert_ass_to_srt": mc.AppState.convert_ass_to_srt,
                "ass_srt_mode": mc.AppState.ass_srt_mode,
                "burn_in_subs": mc.AppState.burn_in_subs,
                "dts_hd_mode": mc.AppState.dts_hd_mode,
                "auto_clean_empty_subs": mc.AppState.auto_clean_empty_subs,
                "auto_extract_forced_subs": mc.AppState.auto_extract_forced_subs,
                "write_mkv_stats": mc.AppState.write_mkv_stats,
                "audio_gap_fill": mc.AppState.audio_gap_fill,
                "write_encoding_tags": bool(getattr(mc.AppState, "write_encoding_tags", True)),
                "prep_interlace_auto": bool(getattr(mc.AppState, "prep_interlace_auto", True)),
                **_prep_settings_view(),
                "lpcm_passthru": mc.AppState.lpcm_passthru,
                "gpu_hw_decode": mc.AppState.gpu_hw_decode,
                "qsv_low_power": mc.AppState.qsv_low_power,
                "smart_premux": mc.AppState.smart_premux,
                "ineffective_action": mc.AppState.ineffective_action,
                "ineffective_prefix": mc.AppState.ineffective_prefix,
                "ineffective_subfolder": mc.AppState.ineffective_subfolder,
                "auto_update_binaries": getattr(mc.AppState, "auto_update_binaries", True),
                "auto_update_cluster": getattr(mc.AppState, "auto_update_cluster", False),
                "default_staging_mode": mc.AppState.default_staging_mode,
                "default_power_mode": mc.AppState.default_power_mode,
                "default_use_local_temp": mc.AppState.default_use_local_temp,
                "default_prioritize_4k": mc.AppState.default_prioritize_4k,
                "smart_queue": mc.AppState.smart_queue,
                "smart_queue_4k_h": mc.AppState.smart_queue_4k_h,
                "smart_queue_flow": bool(mc.AppState.smart_queue_flow),
                "tune_new_workers": mc.AppState.tune_new_workers,
                "min_free_output_gb": mc.AppState.min_free_output_gb,
                "nas_low_pct": mc.AppState.nas_low_pct,
                "continue_encoding_on_disk_full": mc.AppState.continue_encoding_on_disk_full,
                "hand_over": bool(mc.AppState.hand_over),
                "telemetry_source": mc.AppState.telemetry_source,
                "worker_cpu_source": mc.AppState.worker_cpu_source,
                "worker_ram_source": mc.AppState.worker_ram_source,
                "ram_format": mc.AppState.ram_format,
                "support_url": mc.KOFI_URL,
                "win_default_inputs_dir": mc.AppState.win_default_inputs_dir,
                "win_default_outputs_dir": mc.AppState.win_default_outputs_dir,
                "smb_username": mc.AppState.smb_username,
                "smb_password": mc.mask_secret(mc.AppState.smb_password),
                "ui_prefs": mc.get_effective_ui_prefs(),
                "linux_default_inputs_dir": mc.AppState.linux_default_inputs_dir,
                "linux_default_outputs_dir": mc.AppState.linux_default_outputs_dir,
                "linux_default_temp_dir": mc.AppState.linux_default_temp_dir,
            },
            "binaries": mf,
            "binary_generation": mc.AppState.binary_generation,
            "toolset": ts_snap,
            "security": {**sec_summary(request), "workers": WREG.summary()},
            "workers_bound_elsewhere": bound_elsewhere_list(),
            "workers_name_clash": worker_name_clashes(),
            # Kodéry grafiky, které teď převede aspoň jeden připojený worker s příjmem úloh (štítek u čekající úlohy).
            # Worker, který čeká na aktualizaci, si do ní nevezme nic (nejdřív dokončí rozběhnuté převody) – nepočítá se.
            "hw_encoders_ready": mc.hw_encoders_ready(
                {w["worker_name"]: w.get("gpu_slots_dev") or {} for w in w_list
                 if w.get("is_online") and w.get("is_enabled") and not mc.worker_waits_for_update(w)}),
            "queue_4k_unservable": bool(w_list) and not any(
                bool(w.get("is_enabled")) and (w["smart_limit"] == "" if smart_on and w["smart_limit"] != "new" else
                                               bool(w.get("allow_4k")) and (smart_on or int(w.get("max_slots") or 0) >= 4)) for w in w_list),
            "workers": w_list,
            "system_tasks": mc.system_tasks_snapshot(w_list),       # 2.16.0-dev.18: aktualizace workerů ve Frontě
            "queue": q_ser,
            "analytics": mc.get_cached_analytics(db),
        })


@fastapi_app.get("/api/v2/logs")
def api_v2_get_logs(worker_name: str = "ALL"):
    return mc.get_worker_logs_snapshot(worker_name)


@fastapi_app.get("/api/v2/logs/history")
def api_v2_logs_history(hours: float = 24.0, job_id: int = 0):
    """Starší řádky logů ze souborů (2.17.0-dev.14): Živé logy → Období (hours), detail úlohy → Log úlohy (job_id)."""
    d = mc.read_log_history(min(max(hours, 1.0), mc.LOG_KEEP_DAYS * 24.0), max(0, job_id))
    return d if "error" not in d else JSONResponse(d, status_code=503)


@fastapi_app.post("/api/v2/logs/clear")
def api_v2_clear_logs(req: V2ClearLogsRequest):
    mc.clear_logs_buffer(req.target)
    return {"ok": True}


@fastapi_app.get("/api/v2/encoders")
def api_v2_encoders():
    """Katalog video kodérů HandBrake (workers/hb_encoders.py) a kodéry grafiky, které jednotliví workery ověřili.
    Pro web a budoucí zakládání úloh: nabídnout jen kodéry, které v clusteru někdo opravdu převede."""
    now_t = time.time()
    workers = {}
    for w_name in sorted(set(list(mc.active_workers.keys()) + list(mc.worker_telemetry.keys()))):
        seen = mc.worker_seen_ts(w_name)
        workers[w_name] = {
            "online": bool(seen) and (now_t - seen) <= 45,
            "hw_encoders": sorted(mc.worker_verified_encoders(w_name)),
        }
    return {
        "catalog": hbe.catalog_for_api(),
        "devices": [{"id": d, "label": hbe.DEVICE_LABELS[d], "gpu": hbe.is_gpu_device(d)} for d in hbe.ALL_DEVICES],
        "workers": workers,
    }


@fastapi_app.get("/api/v2/history")
def api_v2_get_history(
    limit: int = 0,
    offset: int = 0,
    q: str = "",
    worker: str = "",
    preset: str = "",
    sort: str = "completed_at",
    dir: str = "desc",
    with_ids: int = 0,
):
    """Dokončené úlohy. Web je bere po částech (limit, offset – 2.17.0-dev.7): první stránka je hned, zbytek na pozadí;
    with_ids=1 přidá čísla všech úloh v pořadí, podle kterých web pozná, co už má a co mezitím zmizelo. Čísla a počet jdou
    jen z indexu, celé řádky (za velkým zadáním úlohy) se čtou jen pro vrácenou část. limit=0 = všechno najednou."""
    with db_scope() as db:
        q_base = (
            db.query(models.Job)
            .options(defer(models.Job.hb_json_payload))
            .filter(models.Job.status == "COMPLETED")
        )
        q_txt = (q or "").strip()
        if q_txt:
            like_pat = f"%{q_txt}%"
            q_base = q_base.filter(
                or_(
                    models.Job.original_filename.ilike(like_pat),
                    models.Job.dest_path.ilike(like_pat),
                    models.Job.worker_name.ilike(like_pat),
                    models.Job.preset_name.ilike(like_pat),
                )
            )
        w_flt = (worker or "").strip()
        if w_flt:
            q_base = q_base.filter(models.Job.worker_name == w_flt)
        p_flt = (preset or "").strip()
        if p_flt:
            q_base = q_base.filter(models.Job.preset_name == p_flt)

        total = q_base.count()

        sort_map = {
            "completed_at": models.Job.completed_at,
            "id": models.Job.id,
            "original_filename": models.Job.original_filename,
            "duration_sec": models.Job.duration_sec,
            "out_size_bytes": models.Job.out_size_bytes,
            "src_size_bytes": models.Job.src_size_bytes,
        }
        sort_col = sort_map.get((sort or "completed_at").strip().lower(), models.Job.completed_at)
        is_asc = str(dir or "desc").strip().lower() == "asc"
        if is_asc:
            q_ordered = q_base.order_by(sort_col.asc(), models.Job.id.asc())
        else:
            q_ordered = q_base.order_by(sort_col.desc(), models.Job.id.desc())

        eff_offset = max(0, int(offset or 0))
        eff_limit = max(0, min(5000, int(limit or 0)))
        if eff_offset > 0:
            q_ordered = q_ordered.offset(eff_offset)
        if eff_limit > 0:
            q_ordered = q_ordered.limit(eff_limit)

        rows = [mc.serialize_job(j) for j in q_ordered.all()]
        out = {"history": rows, "total": total, "limit": eff_limit, "offset": eff_offset}
        if with_ids:
            out["ids"] = [x[0] for x in q_base.with_entities(models.Job.id).order_by(
                models.Job.completed_at.desc(), models.Job.id.desc()).all()]
        return out


@fastapi_app.get("/api/v2/jobs/{job_id}/inspect")
def api_v2_inspect_job(job_id: int):
    with db_scope() as db:
        j = db.query(models.Job).filter(models.Job.id == job_id).first()
        if not j:
            raise HTTPException(status_code=404, detail="Job not found")
        it, jn = mc.unwrap_job_payload_nodes(j.hb_json_payload)
        vid_d = jn.get("Video") if isinstance(jn.get("Video"), dict) else {}
        t_node = it.get("Title") if isinstance(it.get("Title"), dict) else {}
        s_info = it.get("SourceTitleInfo") if isinstance(it.get("SourceTitleInfo"), dict) else {}
        t_alist = t_node.get("AudioList") or s_info.get("AudioTracks") or []
        t_slist = t_node.get("SubtitleList") or s_info.get("Subtitles") or []

        raw_a = jn.get("AudioTracks")
        is_libhb_a = not isinstance(raw_a, list)
        if is_libhb_a:
            raw_a = (jn.get("Audio") or {}).get("AudioList") if isinstance(jn.get("Audio"), dict) else []

        a_out = []
        for idx, t in enumerate(raw_a or []):
            if isinstance(t, dict):
                sc = t.get("ScannedTrack") or t.get("SourceTrack") or {}
                enc = t.get("Encoder")
                enc_s = enc.get("ShortName") if isinstance(enc, dict) else str(enc or "copy")
                tr = t.get("Track")
                if tr is not None and is_libhb_a and "ScannedTrack" not in t and "SourceTrack" not in t:
                    t_disp = int(tr) + 1
                    if 0 <= int(tr) < len(t_alist) and isinstance(t_alist[int(tr)], dict):
                        sc = t_alist[int(tr)]
                else:
                    t_disp = tr or sc.get("TrackNumber") or (idx + 1)

                a_n = sc.get("Description") or t.get("Name") or t.get("TrackName") or sc.get("Name") or sc.get("Language") or ""
                is_p = ("copy" in enc_s.lower() or "pass" in enc_s.lower())
                a_out.append({
                    "index": idx + 1,
                    "track": t_disp,
                    "name": a_n,
                    "encoder": enc_s,
                    "bitrate": "passthru" if is_p else (t.get("Bitrate") or "auto"),
                })

        raw_s = jn.get("SubtitleTracks")
        is_libhb_s = not isinstance(raw_s, list)
        if is_libhb_s:
            raw_s = (jn.get("Subtitle") or {}).get("SubtitleList") if isinstance(jn.get("Subtitle"), dict) else []

        s_out = []
        for idx, t in enumerate(raw_s or []):
            if isinstance(t, dict):
                sc = t.get("SourceTrack") or t.get("ScannedTrack") or {}
                tr = t.get("Track")
                if tr is not None and is_libhb_s and "SourceTrack" not in t and "ScannedTrack" not in t:
                    t_disp = int(tr) + 1
                    if 0 <= int(tr) < len(t_slist) and isinstance(t_slist[int(tr)], dict):
                        sc = t_slist[int(tr)]
                else:
                    t_disp = tr or sc.get("TrackNumber") or (idx + 1)

                s_n = t.get("Name") or t.get("TrackName") or sc.get("Name") or sc.get("Language") or ""
                s_out.append({
                    "index": idx + 1,
                    "track": t_disp,
                    "name": s_n,
                    "forced": bool(t.get("Forced")),
                    "default": bool(t.get("Default")),
                })

        ct, cb, cl, cr, tw, th, mw, mh = mc.extract_crop_and_dims_from_payload(it, jn)
        v_enc = jn.get("VideoEncoder") or vid_d.get("Encoder")
        v_enc_s = v_enc.get("ShortName") if isinstance(v_enc, dict) else str(v_enc or "")
        v_pre = jn.get("VideoPreset") or vid_d.get("Preset")
        v_pre_s = v_pre.get("ShortName") if isinstance(v_pre, dict) else str(v_pre or "")
        q_rf = jn.get("Quality") if jn.get("Quality") is not None else vid_d.get("Quality")
        ex_opts = jn.get("ExtraAdvancedArguments") or jn.get("AdvancedEncoderOptions") or vid_d.get("Options") or ""

        return {
            "job": mc.serialize_job(j),
            "video": {
                "encoder": v_enc_s,
                "preset": v_pre_s,
                "quality_rf": q_rf,
                "extra_args": ex_opts,
                "crop": {"Top": ct, "Bottom": cb, "Left": cl, "Right": cr},
                "width": tw,
                "height": th,
                "max_width": mw,
                "max_height": mh,
            },
            "audio_tracks": a_out,
            "subtitle_tracks": s_out,
        }


@fastapi_app.post("/api/v2/jobs/action")
def api_v2_jobs_action(req: V2JobActionRequest, request: Request):
    if not req.job_ids:
        return {"ok": True, "affected": 0}
    act = req.action
    is_w_auth = bool(getattr(request.state, "is_worker_auth", False))
    w_bound = getattr(request.state, "worker_bound_name", "") or ""
    if is_w_auth and act not in ("freeze", "unfreeze"):
        mc.append_manager_log(mc.T("sec_log_wk_job_act", w_bound or '?', act))
        raise HTTPException(status_code=403, detail="worker_action_not_allowed")
    if act == "release_disk":
        with db_scope(commit=True, immediate=True) as db:
            target_jobs = (
                db.query(models.Job)
                .options(defer(models.Job.hb_json_payload))
                .filter(models.Job.id.in_(req.job_ids))
                .all()
            )
            released_ids, lost_ids = mc.release_or_fail_held_disk_jobs(db, target_jobs)
            missing_ids = [int(jid) for jid in req.job_ids if jid not in released_ids and jid not in lost_ids]
            if missing_ids:
                with mc.upload_reservation_lock:
                    for jid in missing_ids:
                        mc.manual_upload_release_ids.add(int(jid))
            names = {j.id: j.original_filename for j in target_jobs}
        # Ruční akce do logu Manageru (2.15) – stejný tvar jako mazání
        mc.log_user_job_action("api_jobs_upload_now_user", [(int(jid), names.get(int(jid))) for jid in req.job_ids
                                                             if int(jid) in released_ids or int(jid) in missing_ids])
        return {
            "ok": True,
            "affected": len(released_ids) + len(missing_ids),
            "lost_ids": lost_ids,
            "lost_count": len(lost_ids)
        }

    aff = 0
    # Ruční akce do logu Manageru (2.15): klíč textu → [(číslo, název)]; zapíše se až po uložení do databáze.
    # Přesuny ve frontě se nezapisují.
    acted, again = {}, []

    def _note(key, j):
        if j is not None:
            acted.setdefault(key, []).append((j.id, j.original_filename))

    try:
        with db_scope(commit=True, immediate=True) as db:
            if act in ("no_premux", "premux_on"):
                # „Převést bez Pre-Muxu“ u čekající úlohy z disku (2.16.0-dev.14, R5 A) – dostane ji i worker bez
                # Lokálního disku; „zpět“ vrátí Smart Pre-Mux
                for j in (db.query(models.Job).options(defer(models.Job.hb_json_payload))
                          .filter(models.Job.id.in_(req.job_ids)).all()):
                    if j.status not in ("WAITING", "PAUSED"):
                        continue
                    want = act == "no_premux"
                    if bool(getattr(j, "no_premux", False)) != want:
                        j.no_premux = want
                        _note("api_jobs_no_premux_user" if want else "api_jobs_premux_on_user", j)
                        aff += 1
            elif act == "cut_ok":
                # Převést i tak: zdroj není celý a uživatel to ví (2.20.0-dev.7)
                for j in db.query(models.Job).options(defer(models.Job.hb_json_payload)).filter(models.Job.id.in_(req.job_ids), models.Job.status.in_(["WAITING", "PAUSED"])).all():
                    if not j.cut_ok:
                        j.cut_ok = True
                        _note("api_jobs_cut_ok_user", j)
                        aff += 1
                        if j.id in mc.source_cut:
                            mc.source_cut[j.id] = dict(mc.source_cut[j.id], ok=True)
            elif act in ("freeze", "unfreeze"):
                target_pause = (act == "freeze")
                for jid in req.job_ids:
                    j = (
                        db.query(models.Job)
                        .options(defer(models.Job.hb_json_payload))
                        .filter(models.Job.id == jid)
                        .first()
                    )
                    if j and j.status in mc.COMPUTE_ACTIVE_STATUSES:
                        if is_w_auth and w_bound and (j.worker_name or "") != w_bound:
                            continue
                        if bool(getattr(j, "is_paused", False)) != target_pause and not is_w_auth:
                            # Pozastavení běžící úlohy z webu (pozastavení z okna workeru se nezapisuje)
                            _note("api_jobs_paused_user" if target_pause else "api_jobs_unpaused_user", j)
                        setattr(j, "is_paused", target_pause)
                        mc.job_heartbeats[j.id] = time.time()
                        aff += 1
            elif act in ("up", "down") and len(req.job_ids) == 1:
                tid = req.job_ids[0]
                all_q = (
                    db.query(models.Job)
                    .options(defer(models.Job.hb_json_payload))
                    .filter(models.Job.status.in_(["WAITING", "PAUSED"]))
                    .order_by(models.Job.priority.asc(), models.Job.created_at.asc(), models.Job.id.asc())
                    .all()
                )
                idx = next((i for i, j in enumerate(all_q) if j.id == tid), -1)
                swap_idx = (idx - 1) if (act == "up" and idx > 0) else ((idx + 1) if (act == "down" and 0 <= idx < len(all_q) - 1) else -1)
                if swap_idx != -1:
                    a, b = all_q[idx], all_q[swap_idx]
                    if a.priority == b.priority:
                        # Raritní shoda priorit → srovnat frontu a pak prohodit jen tyto 2 sousedy
                        mc.renumber_waiting_queue(db)
                    a.priority, b.priority = b.priority, a.priority
                    aff = 1
            elif act == "to_top":
                bp = mc.next_top_priority(db) - len(req.job_ids) + 1
                for idx, jid in enumerate(req.job_ids):
                    j = (
                        db.query(models.Job)
                        .options(defer(models.Job.hb_json_payload))
                        .filter(models.Job.id == jid)
                        .first()
                    )
                    if j:
                        j.priority = bp + idx
                        aff += 1
            elif act == "to_bottom":
                bp = mc.next_bottom_priority(db)
                for idx, jid in enumerate(req.job_ids):
                    j = (
                        db.query(models.Job)
                        .options(defer(models.Job.hb_json_payload))
                        .filter(models.Job.id == jid)
                        .first()
                    )
                    if j:
                        j.priority = bp + idx
                        aff += 1
            elif act == "cancel":
                for jid in req.job_ids:
                    j = (
                        db.query(models.Job)
                        .options(defer(models.Job.hb_json_payload))
                        .filter(models.Job.id == jid)
                        .first()
                    )
                    if j:
                        if j.status != "CANCELLED":
                            _note("api_jobs_cancelled_user", j)
                        j.status = "CANCELLED"
                        setattr(j, "is_paused", False)
                        mc.job_heartbeats.pop(j.id, None)
                        mc.job_assigned_time.pop(j.id, None)
                        mc.release_output_upload_slot(j.id)
                        aff += 1
            elif act in ("requeue", "resume"):
                # čekající a odložená úloha zůstane na svém místě (2.19.0-dev.1), na začátek jde jen chybná, zastavená a hotová
                rows = {j.id: j for j in db.query(models.Job).options(defer(models.Job.hb_json_payload)).filter(models.Job.id.in_(req.job_ids)).all()}
                stay = ("WAITING", "PAUSED", *mc.COMPUTE_ACTIVE_STATUSES)
                bp = mc.next_top_priority(db) - sum(1 for j in rows.values() if j.status not in stay) + 1
                for jid in req.job_ids:
                    j = rows.get(jid)
                    if j and (j.status != "WAITING" or j.attempt_count or j.error_code):
                        if j.status in mc.COMPUTE_ACTIVE_STATUSES:
                            if bool(getattr(j, "is_paused", False)):
                                _note("api_jobs_unpaused_user", j)
                            setattr(j, "is_paused", False)
                            mc.job_heartbeats[j.id] = time.time()
                            aff += 1
                            continue
                        _note("api_jobs_requeued_user", j)
                        if j.status == "COMPLETED":
                            again.append(j.id)
                        top = j.status not in stay
                        mc.reset_job_for_requeue(j, priority=bp if top else None, reset_attempts=True, clear_errors=True)
                        bp += int(top)
                        aff += 1
            elif act == "pause":
                for jid in req.job_ids:
                    j = (
                        db.query(models.Job)
                        .options(defer(models.Job.hb_json_payload))
                        .filter(models.Job.id == jid)
                        .first()
                    )
                    if j:
                        if j.status in mc.COMPUTE_ACTIVE_STATUSES:
                            if not bool(getattr(j, "is_paused", False)):
                                _note("api_jobs_paused_user", j)
                            setattr(j, "is_paused", True)
                            mc.job_heartbeats[j.id] = time.time()
                            aff += 1
                        elif j.status == "WAITING":
                            _note("api_jobs_postponed_user", j)
                            j.status = "PAUSED"
                            aff += 1
            elif act == "delete":
                del_rows = (
                    db.query(models.Job.id, models.Job.original_filename)
                    .filter(models.Job.id.in_(req.job_ids))
                    .all()
                )
                with mc.media_cache_lock:
                    for jid in req.job_ids:
                        mc.job_info_cache.pop(jid, None)
                for jid in req.job_ids:
                    mc.job_heartbeats.pop(jid, None)
                    mc.job_assigned_time.pop(jid, None)
                    mc.release_output_upload_slot(jid)
                    mc.clear_job_failure_record(jid)
                aff = db.query(models.Job).filter(models.Job.id.in_(req.job_ids)).delete(synchronize_session=False)
                mc.invalidate_analytics_cache()
                # Smazané úlohy do logu Manageru (2.14) – jinak z logu nejde poznat, proč úloha zmizela
                acted["api_jobs_deleted_user"] = [(r.id, r.original_filename) for r in del_rows]
    except HTTPException:
        raise
    except Exception as e:
        mc.logger.error(f"Error in api_v2_jobs_action ({act}): {e}")
        raise HTTPException(status_code=503, detail="database_busy")
    if again:
        _relay_finals_forget(again)
    for key, rows in acted.items():
        mc.log_user_job_action(key, rows)
    return {"ok": True, "affected": aff}


@fastapi_app.post("/api/v2/jobs/place")
def api_v2_place_jobs(req: V2PlaceRequest):
    """Zařazení ve frontě (2.19.0-dev.3): kdy (hned teď, jako další, až nakonec, podle plánu, hotovo do) a kde (jen na, kromě, kdekoli)."""
    try:
        n = sq.place(req.job_ids[:5000], req.when, None if req.pin_mode is None else (req.pin_mode, list(req.pin_workers or [])[:200]), req.due)
    except sq.PlaceError as e:
        raise HTTPException(status_code=409, detail=str(e))
    except Exception as e:
        mc.logger.error(f"Error in api_v2_place_jobs: {e}")
        raise HTTPException(status_code=503, detail="database_busy")
    return {"ok": True, "affected": n}


@fastapi_app.get("/api/v2/jobs/{job_id}/place")
def api_v2_place_options(job_id: int, due: int = 0):
    """Nabídka Zařazení ve frontě: kdy by byla úloha hotová při každé volbě a které workery ji smějí převést. due = vybíraný termín."""
    try:
        return sq.options(job_id, due)
    except sq.PlaceError as e:
        raise HTTPException(status_code=409, detail=str(e))


@fastapi_app.post("/api/v2/jobs/reorder")
def api_v2_reorder_jobs(req: V2ReorderRequest):
    if not req.ordered_ids:
        return {"ok": True}
    try:
        with db_scope(commit=True, immediate=True) as db:
            j_map = {
                j.id: j
                for j in (
                    db.query(models.Job)
                    .options(defer(models.Job.hb_json_payload))
                    .filter(models.Job.id.in_(req.ordered_ids))
                    .all()
                )
            }
            ordered_jobs = [
                j_map[jid]
                for jid in req.ordered_ids
                if jid in j_map and j_map[jid].status not in (mc.ACTIVE_JOB_STATUSES + ["COMPLETED"])
            ]
            if ordered_jobs:
                prios = sorted(int(j.priority) for j in ordered_jobs)
                if len(set(prios)) == len(prios):
                    # Přesouváme jen mezi stávajícími sloty – O(k) zápis bez přepisování celé fronty
                    for j, new_p in zip(ordered_jobs, prios):
                        if j.priority != new_p:
                            j.priority = new_p
                else:
                    mc.renumber_waiting_queue(db)
                    prios2 = sorted(int(j.priority) for j in ordered_jobs)
                    for j, new_p in zip(ordered_jobs, prios2):
                        if j.priority != new_p:
                            j.priority = new_p
    except HTTPException:
        raise
    except Exception as e:
        mc.logger.error(f"Error in api_v2_reorder_jobs: {e}")
        raise HTTPException(status_code=503, detail="database_busy")
    return {"ok": True}


@fastapi_app.get("/api/v2/jobs/duplicates")
def api_v2_scan_duplicates():
    with db_scope() as db:
        q_jobs = (
            db.query(models.Job).filter(models.Job.status.in_(mc.ACTIVE_JOB_STATUSES + ["WAITING", "PAUSED"]))
            .order_by(models.Job.id.asc()).all()
        )

        meta, by_dest = {}, {}
        for j in q_jobs:
            fp_h, sum_s, rf_v = mc.get_job_encoding_fingerprint(j)
            s_id = mc.get_job_source_identity(j)
            d_norm = mc.normalize_movie_name(j.dest_path)
            meta[j.id] = {"fp": fp_h, "summary": sum_s, "rf": rf_v, "src_id": s_id, "dest_norm": d_norm}
            k = d_norm or f"src_{s_id}"
            by_dest.setdefault(k, []).append(j)

        ex_g, df_g = [], []
        for _, grp in by_dest.items():
            if len(grp) < 2:
                continue
            u_fps = {meta[j.id]["fp"] for j in grp}
            ser = [
                {
                    "id": j.id,
                    "original_filename": j.original_filename,
                    "status": j.status,
                    "summary": meta[j.id]["summary"],
                    "rf": meta[j.id]["rf"],
                    "dest_path": j.dest_path,
                }
                for j in grp
            ]
            (ex_g if len(u_fps) == 1 else df_g).append(ser)

        return {"exact_groups": ex_g, "diff_groups": df_g}


@fastapi_app.post("/api/v2/jobs/duplicates/resolve")
def api_v2_resolve_duplicates(req: V2DuplicatesResolveRequest):
    sc = api_v2_scan_duplicates()
    ex_g, df_g = sc["exact_groups"], sc["diff_groups"]
    log_key, log_rows = "", []   # ruční akce do logu Manageru (2.15) – zapíše se až po uložení do databáze

    try:
        with db_scope(commit=True, immediate=True) as db:
            if req.action == "rename_diff":
                ren_c = 0
                for g in df_g:
                    for it in g:
                        dj = db.query(models.Job).filter(models.Job.id == it["id"]).first()
                        if dj and dj.status in ["WAITING", "PAUSED"]:
                            rf_v = it["rf"]
                            tag = f"RF{rf_v}_ID{dj.id}" if rf_v is not None else f"ID{dj.id}"
                            mc.rename_job_destination(db, dj, tag)
                            ren_c += 1
                            log_rows.append((dj.id, it.get("original_filename")))
                log_key, result = "api_jobs_dup_renamed_user", {"ok": True, "renamed": ren_c}
            else:
                del_ids = []
                t_grps = ex_g + (df_g if req.include_diff else [])
                for g in t_grps:
                    run_g = [x for x in g if x["status"] in mc.ACTIVE_JOB_STATUSES]
                    keeper = run_g[0] if run_g else (max(g, key=lambda x: x["id"]) if req.keep_mode == "newer" else min(g, key=lambda x: x["id"]))
                    for x in g:
                        if x["id"] != keeper["id"] and x["status"] not in mc.ACTIVE_JOB_STATUSES:
                            del_ids.append(x["id"])

                del_c = 0
                del_ids = [i for (i,) in db.query(models.Job.id).filter(models.Job.id.in_(del_ids), models.Job.status.notin_(mc.ACTIVE_JOB_STATUSES)).all()]
                if del_ids:
                    names = {x["id"]: x.get("original_filename") for g in t_grps for x in g}
                    with mc.media_cache_lock:
                        for did in del_ids:
                            mc.job_info_cache.pop(did, None)
                    for did in del_ids:
                        mc.clear_job_failure_record(did)
                    del_c = db.query(models.Job).filter(models.Job.id.in_(del_ids)).delete(synchronize_session=False)
                    log_rows = [(did, names.get(did)) for did in del_ids]
                log_key, result = "api_jobs_dup_deleted_user", {"ok": True, "deleted": del_c}
    except HTTPException:
        raise
    except Exception as e:
        mc.logger.error(f"Error resolving duplicates: {e}")
        raise HTTPException(status_code=503, detail="database_busy")
    if log_key == "api_jobs_dup_deleted_user" and log_rows:
        mc.invalidate_analytics_cache()
    mc.log_user_job_action(log_key, log_rows)
    return result


MAX_QUEUE_IMPORT_BYTES = 20 * 1024 * 1024


@fastapi_app.post("/api/v2/jobs/import")
def api_v2_import_queue(file: UploadFile = File(...)):
    raw = file.file.read(MAX_QUEUE_IMPORT_BYTES + 1)
    if not raw:
        raise HTTPException(status_code=400, detail="Empty file")
    if len(raw) > MAX_QUEUE_IMPORT_BYTES:
        raise HTTPException(status_code=413, detail="Queue JSON file too large (> 20 MB)")
    try:
        q_data = json.loads(raw.decode("utf-8-sig"), parse_constant=lambda x: None)
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid JSON")

    if not isinstance(q_data, list):
        q_data = [q_data]
    added, skipped = mc.import_queue_payloads_to_db(q_data)
    return {"ok": True, "added": added, "skipped": skipped}


def _reconcile_4k_slots(pol, old_state, slots_asked: bool = False) -> str:
    """4K převod zabere 4 sloty → nastavení nesmí být v rozporu (P2). old_state = (sloty, 4K, Upřednostnit 4K) před změnou.
    Zapnutí 4K / Upřednostnit 4K zvedne sloty na 4; snížení slotů pod 4 vypne 4K i Upřednostnit 4K; vypnutí 4K vypne
    i Upřednostnit 4K. Vrací "slots_up_4" / "slots_4k_off" / "" (pro text v rozhraní). Se zapnutou chytrou frontou smí 4K
    i stroj s méně sloty (běží tam samo, 2.19.0-dev.3) → sloty zůstanou, jak byly, a rozhraní to řekne ("4k_alone").
    slots_asked = sloty zadal uživatel ve stejném požadavku."""
    o_slots, o_4k, o_prio = old_state
    n_4k = mc.worker_allows_4k(pol)
    if o_4k and not n_4k:                                   # uživatel vypnul 4K
        pol.prioritize_4k = False
        return ""
    if pol.prioritize_4k and not n_4k:                      # Upřednostnit 4K bez 4K nedává smysl → 4K zapnout
        pol.allow_4k = True
        if (pol.capability or "all") in ("1080p", "sd", "720p"):
            pol.capability = "all"
        n_4k = True
    turned_on = (n_4k and not o_4k) or (bool(pol.prioritize_4k) and not o_prio)
    slots = int(pol.max_slots or 0)
    if sq.mode() == "on":
        if turned_on and not slots_asked and 0 < int(o_slots or 0) < 4:
            pol.max_slots = int(o_slots)
        return "4k_alone" if n_4k and int(pol.max_slots or 0) < 4 and (turned_on or slots < int(o_slots or 0)) else ""
    if turned_on and slots < 4:
        pol.max_slots = 4
        return "slots_up_4"
    if slots < 4 and slots < int(o_slots or 0) and (n_4k or pol.prioritize_4k):
        pol.allow_4k = False
        if (pol.capability or "all") in ("all", "4k"):
            pol.capability = "1080p"
        pol.prioritize_4k = False
        return "slots_4k_off"
    return ""


@fastapi_app.post("/api/v2/workers/bulk_policy")
def api_v2_bulk_update_worker_policy(req: V2WorkerPolicyRequest):
    try:
        with db_scope(commit=True) as db:
            if req.staging_mode is not None:
                mc.AppState.default_staging_mode = req.staging_mode
            if req.power_mode is not None and req.power_mode in mc.VALID_POWER_MODES:
                mc.AppState.default_power_mode = req.power_mode
            if req.use_local_temp is not None:
                mc.AppState.default_use_local_temp = bool(req.use_local_temp)
            if req.prioritize_4k is not None:
                mc.AppState.default_prioritize_4k = bool(req.prioritize_4k)
            if req.is_enabled is True:
                mc.AppState.maintenance_mode = False
            mc.save_manager_config()

            pol_map = {p.worker_name: p for p in db.query(models.WorkerPolicy).all()}
            all_names = sorted(set(list(pol_map.keys()) + list(mc.active_workers.keys())))
            aff = n_fixed = 0
            for w_name in all_names:
                pol = pol_map.get(w_name) or models.WorkerPolicy(
                    worker_name=w_name, max_slots=4, capability="all", allow_4k=True,
                    is_enabled=True, prioritize_4k=mc.AppState.default_prioritize_4k,
                    use_local_temp=mc.AppState.default_use_local_temp,
                    staging_mode=mc.AppState.default_staging_mode,
                    power_mode=mc.AppState.default_power_mode
                )
                if w_name not in pol_map:
                    db.add(pol)
                old_def_ms = mc.default_slots_for_worker(pol)
                old_state = (int(pol.max_slots or 0), mc.worker_allows_4k(pol), bool(pol.prioritize_4k))
                if req.capability is not None:
                    pol.capability = req.capability
                    pol.allow_4k = req.capability.strip().lower() not in ("1080p", "sd", "720p")
                if req.allow_4k is not None:
                    pol.allow_4k = bool(req.allow_4k)
                    if not req.allow_4k and pol.capability in ("all", "4k"):
                        pol.capability = "1080p"
                    elif req.allow_4k and pol.capability in ("1080p", "sd", "720p"):
                        pol.capability = "all"
                if req.max_slots is not None:
                    pol.max_slots = mc.clamp_num(req.max_slots, 1, 16, mc.default_slots_for_worker(pol), as_int=True)
                elif (req.capability is not None or req.allow_4k is not None) and pol.max_slots == old_def_ms:
                    pol.max_slots = mc.default_slots_for_worker(pol)
                if req.staging_mode is not None:
                    pol.staging_mode = req.staging_mode
                if req.power_mode is not None and req.power_mode in mc.VALID_POWER_MODES:
                    pol.power_mode = req.power_mode
                if req.prioritize_4k is not None:
                    pol.prioritize_4k = bool(req.prioritize_4k)
                if req.use_local_temp is not None:
                    pol.use_local_temp = bool(req.use_local_temp)
                if req.is_enabled is not None:
                    pol.is_enabled = bool(req.is_enabled)
                    if pol.is_enabled:
                        mc.clear_worker_intake_off_reason(w_name)
                if req.svc_help is not None:
                    pol.svc_help = mc.sanitize_svc_help(req.svc_help)
                if req.svc_paused is not None:
                    pol.svc_paused = bool(req.svc_paused)
                if mc.parse_night_hours(req.night_hours):
                    pol.night_hours = mc.parse_night_hours(req.night_hours)
                if _reconcile_4k_slots(pol, old_state, req.max_slots is not None) in ("slots_up_4", "slots_4k_off"):
                    n_fixed += 1
                aff += 1
            db.flush()
            pm_ok = mc.enforce_premux_local_disk_guard(db)
            mc.save_manager_config(db)
            return {"ok": True, "affected": aff, "slots_4k_fixed": n_fixed, "smart_premux": mc.AppState.smart_premux, "premux_allowed": pm_ok}
    except HTTPException:
        raise
    except Exception as e:
        mc.logger.error(f"Bulk worker policy update failed: {e}")
        raise HTTPException(status_code=503, detail="database_busy")


@fastapi_app.post("/api/v2/workers/{worker_name}/policy")
def api_v2_update_worker_policy(worker_name: str, req: V2WorkerPolicyRequest, request: Request):
    is_w_auth = bool(getattr(request.state, "is_worker_auth", False))
    w_bound = getattr(request.state, "worker_bound_name", "") or ""
    if is_w_auth:
        if w_bound and w_bound != worker_name:
            mc.append_manager_log(mc.T("sec_log_wk_foreign_policy", w_bound, worker_name))
            raise HTTPException(status_code=403, detail="worker_policy_not_allowed")
        if any(getattr(req, f) is not None for f in ("capability", "allow_4k", "max_slots", "staging_mode", "prioritize_4k", "use_local_temp", "gpu_slots", "gpu_slots_dev")):
            mc.append_manager_log(mc.T("sec_log_wk_reserved", w_bound or worker_name))
            raise HTTPException(status_code=403, detail="worker_policy_field_not_allowed")
    try:
        with db_scope(commit=True, immediate=True) as db:
            pol = mc.get_or_create_worker_policy(db, worker_name)
            old_def_ms = mc.default_slots_for_worker(pol)
            old_state = (int(pol.max_slots or 0), mc.worker_allows_4k(pol), bool(pol.prioritize_4k))
            if req.capability is not None:
                pol.capability = req.capability
                pol.allow_4k = req.capability.strip().lower() not in ("1080p", "sd", "720p")
            if req.allow_4k is not None:
                pol.allow_4k = bool(req.allow_4k)
                if not req.allow_4k and pol.capability in ("all", "4k"):
                    pol.capability = "1080p"
                elif req.allow_4k and pol.capability in ("1080p", "sd", "720p"):
                    pol.capability = "all"
            if req.max_slots is not None:
                pol.max_slots = mc.clamp_num(req.max_slots, 1, 16, mc.default_slots_for_worker(pol), as_int=True)
            elif (req.capability is not None or req.allow_4k is not None) and pol.max_slots == old_def_ms:
                pol.max_slots = mc.default_slots_for_worker(pol)
            if req.staging_mode is not None:
                pol.staging_mode = req.staging_mode
            if req.power_mode is not None and req.power_mode in mc.VALID_POWER_MODES:
                pol.power_mode = req.power_mode
            if req.custom_cores is not None:
                pol.custom_cores = mc.serialize_custom_cores_list(req.custom_cores)
            if req.prioritize_4k is not None:
                pol.prioritize_4k = bool(req.prioritize_4k)
            if req.use_local_temp is not None:
                pol.use_local_temp = bool(req.use_local_temp)
            if req.gpu_slots is not None:
                pol.gpu_slots = mc.clamp_num(req.gpu_slots, 0, mc.GPU_SLOTS_MAX, mc.GPU_SLOTS_DEFAULT, as_int=True)
            if req.gpu_slots_dev is not None:
                dev_m = mc.parse_gpu_slots_dev(pol.gpu_slots_dev)
                dev_m.update(mc.parse_gpu_slots_dev(req.gpu_slots_dev))
                pol.gpu_slots_dev = json.dumps(dev_m, sort_keys=True) if dev_m else None
            if req.is_enabled is not None:
                pol.is_enabled = bool(req.is_enabled)
            if req.is_enabled is True:
                mc.AppState.maintenance_mode = False
                mc.clear_worker_intake_off_reason(worker_name)
            if req.svc_help is not None:
                pol.svc_help = mc.sanitize_svc_help(req.svc_help)
            if req.svc_paused is not None:
                pol.svc_paused = bool(req.svc_paused)
            if mc.parse_night_hours(req.night_hours):
                pol.night_hours = mc.parse_night_hours(req.night_hours)
            note = _reconcile_4k_slots(pol, old_state, req.max_slots is not None)
            db.flush()
            pm_ok = mc.enforce_premux_local_disk_guard(db)
            mc.save_manager_config(db)
            return {"ok": True, "smart_premux": mc.AppState.smart_premux, "premux_allowed": pm_ok, "note": note,
                    "policy": {"max_slots": int(pol.max_slots or 0), "capability": pol.capability or "all",
                               "allow_4k": mc.worker_allows_4k(pol), "prioritize_4k": bool(pol.prioritize_4k),
                               "gpu_slots": mc.worker_gpu_slots(pol), "gpu_slots_dev": mc.worker_gpu_slots_map(pol),
                               "svc_help": mc.worker_svc_help(pol), "svc_paused": bool(pol.svc_paused),
                               "night_hours": mc.worker_night_hours(pol)}}
    except HTTPException:
        raise
    except Exception as e:
        # Chyba musí být vidět i podle HTTP kódu – worker jinak považoval 200 {"ok": false} za úspěch a zahodil změnu.
        mc.logger.error(f"Worker policy update for '{worker_name}' failed: {e}")
        raise HTTPException(status_code=503, detail="policy_update_failed")


@fastapi_app.post("/api/v2/workers/{worker_id}/windows_settings")
def api_v2_update_worker_windows_settings(worker_id: str, req: V2WorkerWindowsSettingsRequest):
    w_name = mc.sanitize_display_name(worker_id, "")
    if not w_name:
        raise HTTPException(status_code=400, detail="Invalid worker_id")
    view = mc.queue_worker_windows_settings(w_name, req.dict())
    mc.append_manager_log(
        mc.L(
            f"[WINDOWS-SETTINGS] Naplánována vzdálená změna spouštění pro worker '{w_name}' (režim: {view['autostart_mode']}, plocha: {view['desktop_shortcut']}, start: {view['start_menu_shortcut']}, tray: {view['tray_minimize']}).",
            f"[WINDOWS-SETTINGS] Queued remote startup settings for worker '{w_name}' (mode: {view['autostart_mode']}, desktop: {view['desktop_shortcut']}, start_menu: {view['start_menu_shortcut']}, tray: {view['tray_minimize']})."
        )
    )
    return {"ok": True, "worker_name": w_name, "windows_settings": view}


@fastapi_app.post("/api/v2/workers/{worker_name}/stop")
def api_v2_stop_worker_and_jobs(worker_name: str, req: V2WorkerStopRequest = None):
    stopped = 0
    try:
        with db_scope(commit=True, immediate=True) as db:
            if req is None or req.disable_worker:
                pol = mc.get_or_create_worker_policy(db, worker_name)
                pol.is_enabled = False
                db.flush()
                mc.save_manager_config(db)

            r_jobs = (
                db.query(models.Job)
                .options(defer(models.Job.hb_json_payload))
                .filter(
                    models.Job.worker_name == worker_name,
                    models.Job.status.in_(mc.ACTIVE_JOB_STATUSES)
                )
                .all()
            )
            for j in r_jobs:
                j.status = "CANCELLED"
                setattr(j, "is_paused", False)
                mc.job_heartbeats.pop(j.id, None)
                mc.job_assigned_time.pop(j.id, None)
                mc.release_output_upload_slot(j.id)
                stopped += 1
        mc.append_manager_log(
            mc.T("api_worker_stopped_by_user", worker_name, stopped)
        )
        return {"ok": True, "stopped_jobs": stopped}
    except HTTPException:
        raise
    except Exception as e:
        mc.logger.error(f"Error stopping worker '{worker_name}': {e}")
        raise HTTPException(status_code=503, detail="database_busy")


@fastapi_app.delete("/api/v2/workers/{worker_name}")
def api_v2_delete_worker(worker_name: str, request: Request, revoke: bool = False, history: bool = False):
    # 2.15.0-dev.15: potvrzení na kartě – volitelně zrušit i schválení (klíč workeru) a smazat historii ve Statistikách.
    # Worker (požadavek s jeho klíčem) mazat nesmí nic – ani sebe, ani jiné workery.
    if getattr(request.state, "is_worker_auth", False):
        raise HTTPException(status_code=403, detail="worker_action_not_allowed")
    with db_scope(commit=True, immediate=True) as db:
        r_cnt = db.query(models.Job.id).filter(
            models.Job.worker_name == worker_name,
            models.Job.status.in_(mc.ACTIVE_JOB_STATUSES)
        ).count()
        if r_cnt > 0:
            raise HTTPException(
                status_code=400,
                detail=mc.T("api_cannot_delete_worker_while", worker_name, r_cnt)
            )
        db.query(models.WorkerPolicy).filter(models.WorkerPolicy.worker_name == worker_name).delete()
        # poslední známé údaje workeru pro kartu offline (2.15.0-dev.21)
        db.query(models.WorkerInfo).filter(models.WorkerInfo.worker_name == worker_name).delete()
        db.flush()
        mc.enforce_premux_local_disk_guard(db)
        mc.cleanup_deleted_worker_state(worker_name)
        svc.forget_worker(worker_name)
        tune.forget(worker_name)
        wake.forget(worker_name)
        mc.save_manager_config(db)
    out = {"ok": True, "revoked": 0}
    if revoke:
        out["revoked"] = WREG.remove_by_name(worker_name)
    if history:
        res = _delete_worker_stats_response(worker_name)
        out["history"] = {"deleted_rows": int(res.get("deleted_rows") or 0), "deleted_jobs": int(res.get("deleted_jobs") or 0)}
    return out


@fastapi_app.post("/api/v2/cluster/action")
def api_v2_cluster_action(req: V2ClusterActionRequest, request: Request):
    act = req.action
    if getattr(request.state, "is_worker_auth", False):
        # Worker smí přes /api/v2/cluster/action synchronizovat výhradně jazyk UI (ui_lang)
        w_bound = getattr(request.state, "worker_bound_name", "") or "?"
        allowed_lang_only = (
            act == "update_settings"
            and isinstance(req.settings, dict)
            and bool(req.settings)
            and set(req.settings.keys()) <= {"ui_lang"}
        )
        if not allowed_lang_only:
            mc.append_manager_log(mc.T("sec_log_wk_cluster_act", w_bound, act))
            raise HTTPException(status_code=403, detail="worker_action_not_allowed")
    action_extra, smart_mode = {}, ""
    try:
        with db_scope(commit=True, immediate=True) as db:
            if act in ("toggle_maintenance", "toggle_all_workers_intake"):
                pol_map = {p.worker_name: p for p in db.query(models.WorkerPolicy).all()}
                all_names = sorted(set(list(pol_map.keys()) + list(mc.active_workers.keys())))
                any_enabled = any((pol_map[wn].is_enabled if wn in pol_map else True) for wn in all_names) and not mc.AppState.maintenance_mode
                target_enabled = not any_enabled
                mc.AppState.maintenance_mode = not target_enabled
                for wn in all_names:
                    pol = pol_map.get(wn) or mc.get_or_create_worker_policy(db, wn)
                    pol.is_enabled = target_enabled
                    if target_enabled:
                        mc.clear_worker_intake_off_reason(wn)
                if target_enabled:
                    db.query(models.Job).filter(models.Job.status == "PAUSED").update(
                        {models.Job.status: "WAITING"}, synchronize_session=False
                    )
                db.flush()
                mc.save_manager_config(db)
                if target_enabled:
                    mc.append_manager_log(mc.T("api_job_intake_across_all_2"))
                else:
                    mc.append_manager_log(mc.T("api_job_intake_across_all"))
            elif act in ("freeze_all_active", "unfreeze_all_active"):
                target_freeze = (act == "freeze_all_active")
                for j in (
                    db.query(models.Job)
                    .options(defer(models.Job.hb_json_payload))
                    .filter(models.Job.status.in_(mc.COMPUTE_ACTIVE_STATUSES))
                    .all()
                ):
                    setattr(j, "is_paused", target_freeze)
                    if target_freeze:                  # stál kvůli Hned teď: teď stojí, protože to chce uživatel – sám se nerozběhne (2.19.0-dev.7)
                        j.frozen_for = 0
                    mc.job_heartbeats[j.id] = time.time()
                if target_freeze:
                    mc.append_manager_log(mc.T("api_all_running_jobs_frozen"))
                else:
                    mc.append_manager_log(mc.T("api_all_running_jobs_unfrozen"))
            elif act == "release_all_disk":
                held_jobs = (
                    db.query(models.Job)
                    .options(defer(models.Job.hb_json_payload))
                    .filter(models.Job.status == "WAITING_DISK")
                    .all()
                )
                # hotové filmy odhlášených workerů čekají na svůj worker, ne na disk – tlačítko na ně nesahá (2.16.0-dev.31)
                held_jobs = [j for j in held_jobs if not (j.worker_name and mc.worker_left_info(j.worker_name))]
                released_ids, lost_ids = mc.release_or_fail_held_disk_jobs(db, held_jobs)
                action_extra = {"released_count": len(released_ids), "lost_count": len(lost_ids), "lost_ids": lost_ids}
            elif act == "stop_all_active":
                for pol in db.query(models.WorkerPolicy).all():
                    pol.is_enabled = False
                for j in (
                    db.query(models.Job)
                    .options(defer(models.Job.hb_json_payload))
                    .filter(models.Job.status.in_(mc.ACTIVE_JOB_STATUSES))
                    .all()
                ):
                    j.status = "CANCELLED"
                    setattr(j, "is_paused", False)
                    mc.job_heartbeats.pop(j.id, None)
                    mc.job_assigned_time.pop(j.id, None)
                    mc.release_output_upload_slot(j.id)
                db.flush()
                mc.save_manager_config(db)
                mc.append_manager_log(
                    mc.T("api_bulk_stop_all_workers")
                )
            elif act in ("pause_all", "resume_all"):
                if act == "pause_all":
                    db.query(models.Job).filter(models.Job.status == "WAITING").update(
                        {models.Job.status: "PAUSED"}, synchronize_session=False
                    )
                else:
                    db.query(models.Job).filter(models.Job.status == "PAUSED").update(
                        {models.Job.status: "WAITING"}, synchronize_session=False
                    )
            elif act == "requeue_errors":
                e_jobs = (
                    db.query(models.Job)
                    .options(defer(models.Job.hb_json_payload))
                    .filter(models.Job.status == "ERROR")
                    .order_by(models.Job.id.asc())
                    .all()
                )
                bp = mc.next_top_priority(db) - len(e_jobs) + 1
                for idx, j in enumerate(e_jobs):
                    mc.reset_job_for_requeue(
                        j,
                        priority=bp + idx,
                        reset_attempts=True,
                        clear_errors=True,
                    )
            elif act in ("clear_history_14", "clear_history_all"):
                if act == "clear_history_14":
                    cutoff = datetime.datetime.utcnow() - datetime.timedelta(days=14)
                    db.query(models.Job).filter(models.Job.status.in_(["COMPLETED", "CANCELLED"]), models.Job.created_at < cutoff).delete()
                else:
                    db.query(models.Job).filter(models.Job.status.in_(["COMPLETED", "CANCELLED"])).delete()
                mc.invalidate_analytics_cache()
            elif act == "reset_analytics":
                db.query(models.EncodingStats).delete()
                mc.AppState.analytics_seeded = True
                mc.save_manager_config()
                mc.invalidate_analytics_cache()
            elif act == "update_settings" and isinstance(req.settings, dict):
                pm_ok = mc.enforce_premux_local_disk_guard(db)
                if "ui_lang" in req.settings and req.settings["ui_lang"] in ("en", "cs"):
                    mc.AppState.ui_lang = req.settings["ui_lang"]

                for bk in (
                    "onboarding_done",
                    "auto_clean_history", "convert_ass_to_srt", "auto_clean_empty_subs",
                    "auto_extract_forced_subs", "write_mkv_stats", "audio_gap_fill", "write_encoding_tags", "lpcm_passthru", "gpu_hw_decode",
                    "qsv_low_power", "smart_premux", "auto_update_binaries", "auto_update_cluster",
                    "default_use_local_temp", "default_prioritize_4k", "tune_new_workers", "continue_encoding_on_disk_full", "hand_over",
                    "prep_interlace_auto"
                ):
                    if bk in req.settings:
                        setattr(mc.AppState, bk, False if (bk == "smart_premux" and not pm_ok) else bool(req.settings[bk]))
                if str(req.settings.get("ass_srt_mode") or "") in mc.VALID_ASS_SRT_MODES:
                    mc.AppState.ass_srt_mode = str(req.settings["ass_srt_mode"])
                if str(req.settings.get("burn_in_subs") or "") in mc.VALID_BURN_IN_MODES:
                    mc.AppState.burn_in_subs = str(req.settings["burn_in_subs"])
                if str(req.settings.get("dts_hd_mode") or "") in mc.VALID_DTS_HD_MODES:
                    mc.AppState.dts_hd_mode = str(req.settings["dts_hd_mode"])
                if "smart_queue" in req.settings:
                    smart_mode = str(req.settings["smart_queue"])      # přepne se až po uvolnění databáze
                if "smart_queue_flow" in req.settings:
                    mc.AppState.smart_queue_flow = bool(req.settings["smart_queue_flow"])
                if req.settings.get("smart_queue_4k_h") is not None:
                    mc.AppState.smart_queue_4k_h = mc.clamp_num(req.settings["smart_queue_4k_h"], 0, mc.SMART_QUEUE_4K_MAX_H, mc.AppState.smart_queue_4k_h, as_int=True)
                if "min_free_output_gb" in req.settings and req.settings["min_free_output_gb"] is not None:
                    mc.AppState.min_free_output_gb = mc.clamp_num(req.settings["min_free_output_gb"], 1.0, 100000.0, mc.AppState.min_free_output_gb)
                if "nas_low_pct" in req.settings and req.settings["nas_low_pct"] is not None:
                    mc.AppState.nas_low_pct = mc.clamp_num(req.settings["nas_low_pct"], 0.0, 50.0, mc.AppState.nas_low_pct)
                if "worker_cpu_source" in req.settings or "worker_ram_source" in req.settings:
                    if str(req.settings.get("worker_cpu_source")) in mc.VALID_TELEMETRY_SOURCES:
                        mc.AppState.worker_cpu_source = str(req.settings["worker_cpu_source"])
                    if str(req.settings.get("worker_ram_source")) in mc.VALID_TELEMETRY_SOURCES:
                        mc.AppState.worker_ram_source = str(req.settings["worker_ram_source"])
                    mc.AppState.telemetry_source = (
                        mc.AppState.worker_cpu_source
                        if mc.AppState.worker_cpu_source == mc.AppState.worker_ram_source
                        else "both"
                    )
                elif "telemetry_source" in req.settings and str(req.settings["telemetry_source"]) in mc.VALID_TELEMETRY_SOURCES:
                    mc.AppState.telemetry_source = str(req.settings["telemetry_source"])
                    mc.AppState.worker_cpu_source = mc.AppState.telemetry_source
                    mc.AppState.worker_ram_source = mc.AppState.telemetry_source
                if "ram_format" in req.settings and str(req.settings["ram_format"]) in mc.VALID_RAM_FORMATS:
                    mc.AppState.ram_format = str(req.settings["ram_format"])
                for sk in (
                    "ineffective_action", "ineffective_prefix", "ineffective_subfolder",
                    "default_staging_mode", "default_power_mode"
                ):
                    if sk in req.settings and req.settings[sk] is not None:
                        vs = mc.sanitize_display_name(req.settings[sk])
                        if sk == "default_power_mode" and vs not in mc.VALID_POWER_MODES:
                            continue
                        if sk not in ("default_staging_mode", "default_power_mode"):
                            vs = re.sub(r'[<>:"/\\|?*]', '_', vs)
                        if sk == "ineffective_subfolder":
                            vs = prep_rules.fix_win_reserved(vs.strip(" ."))      # „..“ by film uložil mimo Outputs
                        if vs:
                            setattr(mc.AppState, sk, vs)
                for pk in (
                    "win_default_inputs_dir", "win_default_outputs_dir",
                    "smb_username", "smb_password",
                    "linux_default_inputs_dir", "linux_default_outputs_dir", "linux_default_temp_dir"
                ):
                    if pk == "smb_password" and req.settings.get(pk) == mc.SECRET_MASK:
                        continue   # maska z UI -> heslo zůstává
                    if pk in req.settings and req.settings[pk] is not None:
                        if pk.startswith("win_"):
                            val_p = mc.normalize_win_share_path(req.settings[pk])   # NAS\Video -> \\NAS\Video
                        else:
                            val_p = mc.sanitize_path(req.settings[pk]) if pk.endswith("_dir") else str(req.settings[pk]).strip()
                        setattr(mc.AppState, pk, val_p)
                # Nové úlohy (2.16.0-dev.4): pravidla stop, názvy, verze 1080p, úklid seznamu, skeny, výchozí preset
                prep_changed = _apply_prep_settings(req.settings)
                mc.save_manager_config()
                if prep_changed:
                    prep.ENGINE.bump()
                if "auto_update_binaries" in req.settings:
                    after_tx(lambda: mc.toolsets.tick(force=True))      # zapnutá automatika na kanálu dev → hned přejít na nejnovější sadu
        if smart_mode and sq.set_mode(smart_mode):
            mc.save_manager_config()
    except HTTPException:
        raise
    except Exception as e:
        mc.logger.error(f"Cluster action '{act}' failed: {e}")
        raise HTTPException(status_code=503, detail="cluster_action_failed")
    return {
        "ok": True,
        "maintenance_mode": mc.AppState.maintenance_mode,
        "smart_premux": mc.AppState.smart_premux,
        "ui_lang": mc.AppState.ui_lang,
        **action_extra
    }


def _resync_film_folders_later():
    time.sleep(1.0)
    try:
        n = je.resync_film_folders()
        if n:
            mc.append_manager_log(mc.T("prep_log_folders_resync", n))
    except Exception as e:
        mc.logger.warning(f"prep: film folder resync failed: {e}")


def _prep_settings_view() -> dict:
    """Nastavení Nových úloh pro web (Nastavení → Nové úlohy, 2.16.0-dev.4)."""
    return {
        "prep_scan_parallel": int(getattr(mc.AppState, "prep_scan_parallel", 1) or 1),
        "prep_default_preset": str(getattr(mc.AppState, "prep_default_preset", "auto") or "auto"),
        # 2.16.0-dev.9: tabulka „Který preset kdy“ (každá buňka vyplněná) a hranice roků pro druh obrazu
        "prep_preset_table": prep_rules.preset_table(getattr(mc.AppState, "prep_preset_table", {})),
        "prep_year_rules": prep_rules.year_rules(getattr(mc.AppState, "prep_year_rules", {})),
        # 2.20.0-dev.1: druh obrazu podle změřeného zrna (vypínač a tabulka stupňů)
        "prep_grain": bool(getattr(mc.AppState, "prep_grain", True)),
        "prep_roles": bool(getattr(mc.AppState, "prep_roles", True)),
        "prep_grain_rules": prep_rules.grain_rules(getattr(mc.AppState, "prep_grain_rules", {})),
        "prep_track_rules": prep_rules.sanitize_track_rules(getattr(mc.AppState, "prep_track_rules", {})),
        "prep_naming": prep_rules.sanitize_naming(getattr(mc.AppState, "prep_naming", {})),
        "prep_add_1080p": str(getattr(mc.AppState, "prep_add_1080p", "never") or "never"),
        "prep_auto_clean": bool(getattr(mc.AppState, "prep_auto_clean", True)),
        "prep_auto_clean_days": int(getattr(mc.AppState, "prep_auto_clean_days", 7) or 7),
        "prep_short_s": int(getattr(mc.AppState, "prep_short_s", 120) or 120),
        "prep_bonus_preset": str(getattr(mc.AppState, "prep_bonus_preset", "digital") or "digital"),
        "prep_bonus_check": str(getattr(mc.AppState, "prep_bonus_check", "off") or "off"),
        "prep_scan_where": svc.where(),
        "prep_film_folder": str(getattr(mc.AppState, "prep_film_folder", "bonus") or "bonus"),
        "prep_folder_tpl": prep_rules.sanitize_folder_template(getattr(mc.AppState, "prep_folder_tpl", "")),
        "prep_frames_cache_mb": prep_frames.cache_limit_mb(),
        "prep_series_extras": str(getattr(mc.AppState, "prep_series_extras", "folder") or "folder"),
        "prep_preset_favs": mc.sanitize_preset_favs(getattr(mc.AppState, "prep_preset_favs", {})),
        # 2.16.0-dev.15 (R6): díly seriálů – šablona názvu dílu a rok v názvu seriálu
        "prep_episode_tpl": prep_rules.sanitize_episode_template(getattr(mc.AppState, "prep_episode_tpl", "")),
        "prep_series_year": bool(getattr(mc.AppState, "prep_series_year", False)),
        # 2.16.0-dev.15: filtr pro prokládaný zdroj
        "prep_deint_filter": je.deint_settings()["filter"],
        "prep_deint_preset": je.deint_settings()["preset"],
        "prep_comb_detect": je.deint_settings()["comb"],
        # 2.16.0-dev.17: zapamatované nastavení dílů (Upravit vybrané → Zapamatovat) a změněná varianta při zavření editoru
        "prep_group_opts": prep_rules.sanitize_group_opts(getattr(mc.AppState, "prep_group_opts", {})),
        "prep_ed_close": str(getattr(mc.AppState, "prep_ed_close", "ask") or "ask"),
    }


def _apply_prep_settings(st: dict) -> bool:
    """Nastavení Nových úloh z webu (update_settings). Vrátí True, když se něco změnilo."""
    before = json.dumps(_prep_settings_view(), sort_keys=True)
    t_before = (getattr(mc.AppState, "prep_short_s", 120), json.dumps(prep_rules.sanitize_track_rules(
        getattr(mc.AppState, "prep_track_rules", {})).get("langs")), json.dumps(getattr(mc.AppState, "prep_naming", {}), sort_keys=True))
    if "prep_track_rules" in st:
        mc.AppState.prep_track_rules = prep_rules.sanitize_track_rules(st.get("prep_track_rules"))
    if "prep_naming" in st:
        mc.AppState.prep_naming = prep_rules.sanitize_naming(st.get("prep_naming"))
    if st.get("prep_add_1080p") in ("never", "always"):
        mc.AppState.prep_add_1080p = st["prep_add_1080p"]
    if "prep_auto_clean" in st:
        mc.AppState.prep_auto_clean = bool(st["prep_auto_clean"])
    if st.get("prep_auto_clean_days") is not None:
        mc.AppState.prep_auto_clean_days = mc.clamp_num(st["prep_auto_clean_days"], 1, 365, 7, as_int=True)
    if st.get("prep_scan_parallel") is not None:
        prep.set_parallel(st["prep_scan_parallel"])
    if st.get("prep_short_s") is not None:
        mc.AppState.prep_short_s = mc.clamp_num(st["prep_short_s"], 10, 1200, 120, as_int=True)
    bp = st.get("prep_bonus_preset")
    # jen tvar klíče: běží uvnitř zápisu Nastavení (dotaz do databáze by čekal na zámek téhož vlákna) – neexistující
    # preset nahradí při sestavení úlohy Digital podle rozlišení (job_editor.bonus_preset_for)
    if isinstance(bp, str) and len(bp) <= 200 and (bp in ("digital", "film") or re.match(r"^(hbc|hb|user):.+$", bp)):
        mc.AppState.prep_bonus_preset = bp
    if st.get("prep_bonus_check") in ("off", "all"):
        mc.AppState.prep_bonus_check = st["prep_bonus_check"]
    dp = st.get("prep_default_preset")
    if isinstance(dp, str) and len(dp) <= 200 and re.match(r"^(auto|manual|(hbc|hb|user):.+)$", dp):
        mc.AppState.prep_default_preset = dp
    # Tabulka „Který preset kdy“ a hranice roků (2.16.0-dev.9): jen tvar klíčů (bez dotazu do databáze, viz výše) –
    # smazaný nebo neexistující preset v buňce znamená při sestavení úlohy Vybrat ručně
    if isinstance(st.get("prep_preset_table"), dict):
        mc.AppState.prep_preset_table = prep_rules.preset_table_store(st["prep_preset_table"])
    if isinstance(st.get("prep_year_rules"), dict):
        y_before = prep_grain.year_matters()
        mc.AppState.prep_year_rules = prep_rules.year_rules_store(st["prep_year_rules"])
        if prep_grain.year_matters() != y_before:
            prep_grain.rules_changed()           # stupeň zrna, kde rozhoduje rok (2.20.0-dev.19)
    g_before = (mc.AppState.prep_grain, prep_grain.rules())
    if "prep_grain" in st:
        mc.AppState.prep_grain = bool(st["prep_grain"])
    if isinstance(st.get("prep_grain_rules"), dict):
        mc.AppState.prep_grain_rules = prep_rules.grain_rules_store(st["prep_grain_rules"])
    if (mc.AppState.prep_grain, prep_grain.rules()) != g_before:
        prep_grain.rules_changed()               # nedotčené rozpracované úlohy hned podle nových hranic
    if "prep_roles" in st:
        mc.AppState.prep_roles = bool(st["prep_roles"])
        prep_roles.trigger()
    if st.get("prep_scan_where") in svc.WHERE_MODES:
        mc.AppState.prep_scan_where = st["prep_scan_where"]
    if st.get("prep_frames_cache_mb") is not None:
        mc.AppState.prep_frames_cache_mb = mc.clamp_num(st["prep_frames_cache_mb"], prep_frames.CACHE_MB_MIN,
                                                        prep_frames.CACHE_MB_MAX, prep_frames.CACHE_MB_DEFAULT, as_int=True)
        prep_frames.prune_soon()
    if isinstance(st.get("prep_preset_favs"), dict):
        mc.AppState.prep_preset_favs = mc.sanitize_preset_favs(st["prep_preset_favs"])
    if st.get("prep_ed_close") in ("ask", "keep", "discard"):
        mc.AppState.prep_ed_close = st["prep_ed_close"]
    # 2.16.0-dev.15 (R6): složka a název dílu závisí i na profilu názvů (Vypnuto = bez složek „Seriál/Season 01“) –
    # rozpracované díly se přepočítají; filmy si název nechají (Název podle šablony), mění se jen jejich složka
    f_before = (getattr(mc.AppState, "prep_film_folder", "bonus"), getattr(mc.AppState, "prep_folder_tpl", ""),
                getattr(mc.AppState, "prep_series_extras", "folder"), getattr(mc.AppState, "prep_episode_tpl", ""),
                bool(getattr(mc.AppState, "prep_series_year", False)), t_before[2])
    if st.get("prep_series_extras") in ("folder", "season0"):
        mc.AppState.prep_series_extras = st["prep_series_extras"]
    if isinstance(st.get("prep_episode_tpl"), str):
        mc.AppState.prep_episode_tpl = prep_rules.sanitize_episode_template(st["prep_episode_tpl"])
    if "prep_series_year" in st:
        mc.AppState.prep_series_year = bool(st["prep_series_year"])
    if any(k in st for k in ("prep_deint_filter", "prep_deint_preset", "prep_comb_detect")):
        cur = je.deint_settings()
        di = prep_rules.sanitize_deint({"filter": st.get("prep_deint_filter", cur["filter"]),
                                        "preset": st.get("prep_deint_preset", cur["preset"]),
                                        "comb": st.get("prep_comb_detect", cur["comb"])})
        mc.AppState.prep_deint_filter, mc.AppState.prep_deint_preset, mc.AppState.prep_comb_detect = di["filter"], di["preset"], di["comb"]
    if st.get("prep_film_folder") in ("bonus", "always"):
        mc.AppState.prep_film_folder = st["prep_film_folder"]
    if isinstance(st.get("prep_folder_tpl"), str):
        mc.AppState.prep_folder_tpl = prep_rules.sanitize_folder_template(st["prep_folder_tpl"])
    mc.sanitize_prep_settings()
    if (getattr(mc.AppState, "prep_film_folder", "bonus"), getattr(mc.AppState, "prep_folder_tpl", ""),
            getattr(mc.AppState, "prep_series_extras", "folder"), getattr(mc.AppState, "prep_episode_tpl", ""),
            bool(getattr(mc.AppState, "prep_series_year", False)),
            json.dumps(getattr(mc.AppState, "prep_naming", {}), sort_keys=True)) != f_before:
        # Složky filmů jen u rozpracovaných úloh (2.16.0-dev.6) – až po zápisu Nastavení, v jiném vlákně (zápis do
        # databáze uvnitř zápisu Nastavení by čekal na zámek téhož vlákna, viz záznam dev.5)
        threading.Thread(target=_resync_film_folders_later, name="prep-folder-resync", daemon=True).start()
    t_after = (getattr(mc.AppState, "prep_short_s", 120), json.dumps(prep_rules.sanitize_track_rules(
        getattr(mc.AppState, "prep_track_rules", {})).get("langs")), json.dumps(getattr(mc.AppState, "prep_naming", {}), sort_keys=True))
    if t_after != t_before:
        je.mark_all_dirty()          # tituly disku: krátké klipy, hlavní film podle jazyků, složky filmů (2.16.0-dev.5)
    return json.dumps(_prep_settings_view(), sort_keys=True) != before


@fastapi_app.get("/api/v2/changelog")
def api_v2_get_changelog():
    cp = os.path.join(mc.APP_BASE_DIR, "CHANGELOG.md")
    if os.path.exists(cp):
        with open(cp, "r", encoding="utf-8-sig") as f:
            return {"markdown": f.read()}
    return {"markdown": "# Changelog\nCHANGELOG.md not found."}


@fastapi_app.get("/api/v2/backups")
def api_v2_list_backups():
    return {"ok": True, "backups": mc.list_db_backups(), "dir": mc.BACKUP_DIR}


@fastapi_app.get("/api/v2/backups/{name}")
def api_v2_download_backup(name: str):
    fn = os.path.basename(name or "")
    if not mc.BACKUP_NAME_RE.match(fn):
        raise HTTPException(status_code=400, detail="Invalid backup name")
    fp = os.path.join(mc.BACKUP_DIR, fn)
    if not os.path.isfile(fp):
        raise HTTPException(status_code=404, detail="Backup not found")
    return FileResponse(fp, media_type="application/octet-stream", filename=fn)


@fastapi_app.post("/api/v2/workers/{worker_name}/update_now")
def api_v2_worker_update_now(worker_name: str):
    """O4: „Aktualizovat teď“ na kartě workeru – worker zkusí aktualizaci hned (mimo čekání po neúspěchu),
    jakmile dokončí rozpracované převody. Doručí se v nejbližším ping / jobs/next."""
    ver = str(mc.worker_versions.get(worker_name) or "")
    if not ver or ver == mc.WORKER_VERSION:
        return {"ok": True, "queued": False, "detail": "up_to_date"}
    mc.request_worker_update_now(worker_name)
    mc.append_manager_log(mc.T("api_worker_update_now_requested", worker_name, ver, mc.WORKER_VERSION))
    return {"ok": True, "queued": True}


@fastapi_app.post("/api/v2/workers/{worker_name}/gpu_retest")
def api_v2_worker_gpu_retest(worker_name: str):
    """„Otestovat znovu“ (test grafiky, 2.14): worker znovu vyzkouší kodéry grafiky, i když se nic nezměnilo
    (např. po instalaci ovladače). Doručí se v nejbližším ping / jobs/next; běžící úlohu na grafice nepřeruší."""
    if not mc.active_workers.get(worker_name):
        return {"ok": True, "queued": False, "detail": "unknown_worker"}
    mc.request_worker_gpu_retest(worker_name)
    mc.append_manager_log(mc.T("api_worker_gpu_retest_requested", worker_name))
    return {"ok": True, "queued": True}


class V2TuneRequest(BaseModel):
    act: str


@fastapi_app.post("/api/v2/workers/{worker_name}/tune")
def api_v2_worker_tune(worker_name: str, req: V2TuneRequest):
    """Krátký test rychlosti (2.19.0-dev.6): test = otestovat, cancel = zrušit, own = nový worker nastavím ručně, apply = použít doporučené."""
    if req.act == "test":
        if not mc.active_workers.get(worker_name) or not svc.worker_can(worker_name, "bench"):
            raise HTTPException(status_code=409, detail="not_ready")
        tune.request(worker_name)
    elif req.act in ("cancel", "own"):
        tune.cancel(worker_name, own=req.act == "own")
    elif req.act == "apply":
        if not tune.apply(worker_name):
            raise HTTPException(status_code=409, detail="no_result")
    else:
        raise HTTPException(status_code=400, detail="act")
    return {"ok": True}


@fastapi_app.post("/api/v2/workers/{worker_name}/wake")
def api_v2_worker_wake(worker_name: str):
    """Probudit (2.19.0-dev.4): magický paket pro uspaný nebo vypnutý počítač workeru; jak to dopadlo, ukáže karta workeru."""
    why = wake.start(worker_name)
    if why:
        raise HTTPException(status_code=409, detail=why)
    return {"ok": True}


# Komprese (D1) jako poslední = nejvnější middleware: komprimuje už hotové odpovědi.
fastapi_app.add_middleware(SelectiveGZipMiddleware)


# ------------------------------------------------------------------------------
# 2.17.0-dev.3: workery nesmějí obsadit všechna vlákna. Když disk NASu nestíhá (22. 12. 2026), dotazy workerů visí na
# zápisu do databáze nebo na zámku přidělování; workery po vypršení posílají další a vlákna pro požadavky (i pro web)
# došla – web přestal odpovídat. Krátkých dotazů workerů smí běžet najednou nejvýš WORKER_INFLIGHT_MAX, další dostanou
# hned 503 „Manager nestíhá“ a worker to zkusí znovu (jako u výpadku). Přenosy filmů (relay) a odhlášení se nepočítají.
# ------------------------------------------------------------------------------
WORKER_INFLIGHT_MAX = 16
_WORKER_LIMIT_SKIP = ("/relay_download", "/relay_upload", "/relay_source_info", "/hand")


def worker_request_limited(path: str, headers) -> bool:
    """Krátký dotaz workeru, který se počítá do limitu? (headers = seznam dvojic bajtů z ASGI)"""
    if not path.startswith(("/api/workers/", "/api/jobs/")) or path.endswith(_WORKER_LIMIT_SKIP) or path == "/api/workers/leaving":
        return False
    for k, v in headers or ():
        if k == b"user-agent":
            return b"HB-Cluster-Worker/" in v
    return False


class WorkerTrafficLimiter:
    def __init__(self, app):
        self.app = app
        self.inflight = 0
        self.refused = 0
        self.refused_logged_at = 0.0

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http" or not worker_request_limited(scope.get("path") or "", scope.get("headers")):
            await self.app(scope, receive, send)
            return
        if self.inflight >= WORKER_INFLIGHT_MAX:
            self.refused += 1
            now = time.time()
            if now - self.refused_logged_at > 60:
                self.refused_logged_at = now
                mc.append_manager_log(mc.T("api_worker_requests_refused", self.inflight, self.refused) + " " + mc.DB_WATCH.cause())
                self.refused = 0
            await send({"type": "http.response.start", "status": 503, "headers": [
                (b"content-type", b"application/json"), (b"retry-after", b"5"), (b"connection", b"close"),
                (b"x-hb-manager-id", str(MANAGER_ID or "").encode()), (b"x-hb-manager-version", mc.MANAGER_VERSION.encode())]})
            await send({"type": "http.response.body", "body": b'{"detail":"manager_busy"}'})
            return
        self.inflight += 1
        try:
            await self.app(scope, receive, send)
        finally:
            self.inflight -= 1


fastapi_app.add_middleware(WorkerTrafficLimiter)


def run_selftest() -> int:
    """O1: zkušební načtení nové verze. Spouští ho STARÝ Manager před aktualizací v dočasném kontejneru
    z nového obrazu (bez sítě a bez svazků). V tu chvíli je už načtený celý main.py (importy, trasy,
    middleware); nic se nespouští, jen se ověří, že je verze úplná a umí se dál aktualizovat."""
    problems = []
    paths = {getattr(r, "path", "") for r in fastapi_app.routes}
    for p in ("/api/jobs/next", "/api/workers/ping", "/api/update/version", "/api/update/manifest",
              "/api/update/file/{name}", "/api/v2/state", "/api/v2/system/update_apply"):
        if p not in paths:
            problems.append(f"route {p} missing")
    for fn in ("trigger_self_recreate", "run_image_selftest", "evaluate_update_attempt", "write_update_attempt"):
        if not callable(getattr(mc.dsu, fn, None)):
            problems.append(f"docker_selfupdate.{fn} missing")
    for name in ("worker_core.py", "worker.pyw", "worker_linux.py", "locales.js"):
        try:
            data, _ = _ota_file_bytes(name)
            if not data:
                problems.append(f"{name} missing")
            elif name.endswith((".py", ".pyw")):
                compile(data.decode("utf-8-sig"), name, "exec")
        except Exception as e:
            problems.append(f"{name}: {e}")
    if not mc.load_unified_locales_dict():
        problems.append("locales.js unreadable")
    if problems:
        print("HB-SELFTEST-FAIL " + "; ".join(problems)[:1500], flush=True)
        return 1
    print(f"{mc.dsu.SELFTEST_OK_MARK} manager {mc.MANAGER_VERSION}", flush=True)
    return 0


if __name__ in {"__main__", "__mp_main__"}:
    if "--selftest" in sys.argv[1:]:
        os._exit(run_selftest())
    import uvicorn
    uvicorn.run(fastapi_app, host="0.0.0.0", port=8383)