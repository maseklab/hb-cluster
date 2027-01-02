# ==============================================================================
# HB CLUSTER MANAGER - CORE LOGIC, STORAGE GUARD & LOG HUB (manager_core.py)
# ==============================================================================

import os
import re
import ast
import sys
import math
import time
import json
import copy
import queue
import shutil
import socket
import struct
import hashlib
import logging
import logging.handlers
import datetime
import threading
import subprocess
import tempfile
from collections import deque, OrderedDict
from functools import lru_cache
from sqlalchemy import text, func, Column, Integer, BigInteger, Float, String, Boolean, DateTime
from sqlalchemy.orm import defer
from sqlalchemy.schema import CreateTable
from sqlalchemy.orm.attributes import InstrumentedAttribute
from sqlalchemy.exc import IntegrityError, OperationalError

try:
    os.umask(0o027)
except Exception:
    pass

SAFE_VERSION_RE = re.compile(r"^\d+(?:\.\d+){1,3}$")


def is_safe_version_string(val) -> bool:
    s = str(val or "").strip().lstrip("v")
    return bool(s and SAFE_VERSION_RE.match(s))

import models
import toolsets  # sady nástrojů z GitHubu (2.15)
import database as dbm
from database import engine, SessionLocal, DATA_DIR, set_tx_immediate, run_sqlite_pragma

_WORKERS_DIR_FOR_IMPORT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "workers")
if _WORKERS_DIR_FOR_IMPORT not in sys.path:
    sys.path.insert(0, _WORKERS_DIR_FOR_IMPORT)
import tool_procs  # noqa: E402  (ukončování nástrojů zabalených přes staticx – workers/tool_procs.py, 2.18)
import docker_selfupdate as dsu  # noqa: E402  (sdílený GHCR / docker.sock modul ve workers/)
import hb_encoders as hbe  # noqa: E402  (katalog video kodérů HandBrake – workers/hb_encoders.py, 2.14)
import hb_compat as hbx  # noqa: E402  (úlohy z HandBrake 1.12, 2.17.0-dev.1)
import eta_model as etm  # noqa: E402  (odhad doby převodu, 2.19.0-dev.1)
import source_check  # noqa: E402  (je zdroj celý? 2.20.0-dev.7)
import bd_names  # noqa: E402  (Blu-ray s nesprávnými názvy souborů – zrcadlo pro HandBrake, workers/bd_names.py, 2.16)

FALLBACK_VERSION = "2.20.0-dev.23"  # záloha pro chybějící VERSION, udržuje scripts/bump_version.py


def _load_app_version(fallback: str = FALLBACK_VERSION) -> str:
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


APP_VERSION = _load_app_version()
MANAGER_VERSION = APP_VERSION
# Start procesu Manageru (2.16.0-dev.4): web podle doby běhu Manageru nehlásí „žádný worker online“ jako chybu hned
# po restartu – workery se ozvou do několika sekund (logo modře „Workery se připojují…“).
MANAGER_STARTED_MONO = time.monotonic()
WORKERS_CONNECT_GRACE_S = 60
WORKER_VERSION = APP_VERSION
VERSION = APP_VERSION
UDP_DISCOVERY_PORT = 8383
MANAGER_ID = ""   # ID tohoto Manageru pro odpověď UDP discovery – nastavuje main.py (mc.MANAGER_ID)

VALID_POWER_MODES = ("AUTO", "FULL", "ECO", "NIGHT", "HYBRID_ECO", "CUSTOM")
VALID_TELEMETRY_SOURCES = ("system", "hb", "both")
VALID_RAM_FORMATS = ("gb_ratio", "gb_pct", "pct_gb", "pct_only")
SMART_QUEUE_MODES = ("off", "plan", "on")
SMART_QUEUE_4K_MAX_H = 240


def parse_custom_cores_list(val) -> list:
    if val is None:
        return []
    if isinstance(val, str):
        s = val.strip()
        if not s:
            return []
        if s.startswith("[") and s.endswith("]"):
            try:
                val = json.loads(s)
            except Exception:
                val = [x.strip() for x in s.strip("[]").split(",") if x.strip()]
        else:
            out_s = []
            for part in s.split(","):
                p = part.strip()
                if not p:
                    continue
                if "-" in p:
                    a, _, b = p.partition("-")
                    if a.strip().isdigit() and b.strip().isdigit():
                        s_i, e_i = int(a.strip()), int(b.strip())
                        if 0 <= s_i <= e_i <= 1024:
                            out_s.extend(range(s_i, e_i + 1))
                elif p.isdigit():
                    out_s.append(int(p))
            return sorted(set(x for x in out_s if 0 <= x < 1024))
    if not isinstance(val, (list, tuple, set)):
        return []
    out = []
    for item in val:
        try:
            idx = int(item)
            if 0 <= idx < 1024:
                out.append(idx)
        except (TypeError, ValueError):
            continue
    return sorted(set(out))


def serialize_custom_cores_list(val) -> str:
    lst = parse_custom_cores_list(val)
    return json.dumps(lst) if lst else ""

_INVISIBLE_WS_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\ufeff\u00a0]+")


def sanitize_path(val) -> str:
    """Odstraní neviditelné znaky, mezery a okolní uvozovky z cesty nebo složky."""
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
    """Očistí URL Managera, odstraní koncové lomítko a případně doplní http://."""
    s = sanitize_path(val)
    if not s:
        return ""
    if not re.match(r"^https?://", s, re.IGNORECASE):
        s = "http://" + s.lstrip("/")
    return s.rstrip("/")


def sanitize_display_name(val, default: str = "") -> str:
    """Očistí zobrazované jméno od řídicích/neviditelných znaků a okolních mezer."""
    s = _INVISIBLE_WS_RE.sub("", str(val or "")).replace("\r", "").replace("\n", "").strip()
    return s if s else default


def slugify_worker_name(val, default: str = "worker") -> str:
    """Převede název workeru na bezpečný systémový identifikátor [a-zA-Z0-9_-]."""
    s = sanitize_display_name(val, default)
    slug = re.sub(r"[^a-zA-Z0-9_-]+", "-", s).strip("-")
    return slug or default


def clamp_num(val, min_v, max_v, default=0, as_int: bool = False):
    """Bezpečně převede číslo (hlídá None, prázdný string, NaN, inf) a omezí na [min_v, max_v]."""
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
    """Bezpečné parsování JSON řetězce / bytes bez pádu při prázdném či poškozeném vstupu."""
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

COMPUTE_ACTIVE_STATUSES = ["IN_PROGRESS", "STAGING", "PREMUX", "COPYING"]
ACTIVE_JOB_STATUSES = ["IN_PROGRESS", "STAGING", "PREMUX", "COPYING", "WAITING_DISK"]
ALL_TOOLS = ("hbcli", "ffmpeg", "ffprobe", "mkvpropedit", "mkvmerge", "7z")

APP_BASE_DIR = os.path.dirname(os.path.abspath(__file__))
WORKERS_DIR = os.path.join(APP_BASE_DIR, "workers")
LOCALES_JS_FILE = os.path.join(APP_BASE_DIR, "locales.js")
# D3: vždy v datové složce Manageru (HB_DATA_DIR / /data) – dřív mimo Docker v /app (zmizelo při nové verzi)
MEDIA_CACHE_FILE = os.path.join(DATA_DIR, "media_cache.json")
MANAGER_LOG_FILE = os.path.join(DATA_DIR, "cluster_manager.log")
# Logy workerů na disku (2.14): Živé logy po restartu / aktualizaci Manageru navážou na předchozí historii
WORKER_LOGS_FILE = os.path.join(DATA_DIR, "cluster_workers.log")
WATCH_DIR = "/watch_dir"


def atomic_write_json(path_str: str, payload, mode: int = 0o600, indent=2):
    """Atomický zápis JSON (unikátní .tmp + flush + fsync + chmod + os.replace)."""
    parent = os.path.dirname(os.path.abspath(path_str))
    if parent:
        os.makedirs(parent, exist_ok=True)
    tmp_p = f"{path_str}.{os.getpid()}.{threading.get_ident()}.tmp"
    try:
        fd = os.open(tmp_p, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=indent)
            f.flush()
            try:
                os.fsync(f.fileno())
            except Exception:
                pass
        try:
            os.chmod(tmp_p, mode)
        except Exception:
            pass
        os.replace(tmp_p, path_str)
    except Exception:
        try:
            if os.path.exists(tmp_p):
                os.remove(tmp_p)
        except Exception:
            pass
        raise


def _lru_set(cache: OrderedDict, key, val, maxlen: int):
    cache[key] = val
    # S8 (2.16.0-dev.16, AUD-1.6): mezipaměti odhadů času plní souběžně víc vláken (Fronta z víc prohlížečů, dokončení
    # úlohy) – položku mezitím mohlo vyhodit jiné vlákno; to není chyba (dřív KeyError a chyba odhadu)
    try:
        cache.move_to_end(key)
    except KeyError:
        pass
    while len(cache) > maxlen:
        try:
            cache.popitem(last=False)
        except KeyError:
            break


# ==============================================================================
# 0. OCHRANA SQLITE PROTI ZAMKNUTÍ (WAL REŽIM + EXPLICITNÍ QueuePool v database.py)
# ==============================================================================
# v2.11.2: PRAGMA (WAL, synchronous, busy_timeout) nastavuje jediný connect-listener
# v database.py. Duplicitní listener a přepisování privátních atributů poolu
# (engine.pool._max_overflow / _timeout) byly odstraněny.
def configure_database_pool_and_wal():
    try:
        run_sqlite_pragma("PRAGMA journal_mode=WAL")
    except Exception:
        pass
    try:
        import database as _dbm
        _dbm.warm_pool()                   # spojení předem (2.17.0-dev.3) – nová na zaseklém disku visí
    except Exception:
        pass


def safe_chmod_777(path_str: str):
    if path_str and os.path.exists(path_str):
        try:
            os.chmod(path_str, 0o777)
        except Exception:
            pass


def share_env(env=None) -> tuple:
    """(uid, gid, umask, [co nejde použít]) podle PUID, PGID a UMASK – čí budou soubory, které Manager založí v Outputs (2.20.0-dev.14).
    Stejné pravidlo jako worker_core.share_env (modul workeru Manager nenačítá)."""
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


def share_output(path_str: str, mode: int) -> None:
    """Soubor nebo nová složka v Outputs: otevřená všem jako dřív (mode), s PUID a PGID patří tomuhle uživateli a UMASK práva zpřísní."""
    uid, gid, mask, _bad = share_env()
    try:
        if uid >= 0 or gid >= 0:
            os.chown(path_str, uid, gid)
    except (OSError, AttributeError):
        pass
    try:
        os.chmod(path_str, mode & ~(mask or 0))
    except OSError:
        pass


def ensure_shared_dir(path_str: str) -> str:
    """Složka pro uživatele, Plex a SMB mimo /data (podsložka „ke kontrole“ v Outputs, /watch_dir).
    Přísná umask 027 má chránit jen soubory Manageru v /data – složku, kterou Manager nově založí tady,
    otevře jako dřív (0777), aby do ní viděli i jiní uživatelé. Existující složky uživatele nemění."""
    if not path_str:
        return path_str
    existed = os.path.isdir(path_str)
    os.makedirs(path_str, exist_ok=True)
    if not existed:
        share_output(path_str, 0o777)
    return path_str


def ensure_shared_subdirs(root: str, parts) -> str:
    """Podsložky v Outputs po úrovních (složka „ke kontrole“, složka filmu s bonusy, podsložka bonusu – 2.16.0-dev.5):
    každá nově založená úroveň otevřená jako ensure_shared_dir (jinak by mezilehlé složky dostaly přísnou umask)."""
    p = root
    for x in parts or []:
        p = os.path.join(p, x)
        ensure_shared_dir(p)
    return p


RELAY_SUBFOLDER_MAX_DEPTH = 3


def relay_subfolder_parts(subfolder: str) -> list:
    """Podsložka výstupu z HTTP relay → bezpečné části cesty: zakázané znaky pryč, bez teček a mezer na krajích
    (".." ani "." nevyjdou z Outputs), nejvýš 3 úrovně (víc = jen první tři). Starší workery posílají jednu úroveň."""
    import prep_rules                       # rezervované názvy Windows (CON, NUL, COM1 …) – Outputs bývá sdílená složka (2.16.0-dev.30)
    out = []
    for x in str(subfolder or "").replace("\\", "/").split("/"):
        p = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', x.strip()).strip(" .")
        if p:
            out.append(prep_rules.fix_win_reserved(p[:120]))
    return out[:RELAY_SUBFOLDER_MAX_DEPTH]


def enforce_open_permissions():
    # v2.11.2: /app je neměnný obraz (bez chmod) a soubory s citlivými údaji
    # (manager_config.json se SMB heslem, SQLite DB) už nedostávají 0o777.
    # v2.12.0: tajné soubory a složky (security.json, worker_keys.json, manager_config.json,
    # cluster.db*, certs, backup) se zamykají na 0600 / 0700; binaries jen 0755 (nikdy 0777).
    private_files = ("security.json", "worker_keys.json", "manager_config.json", "cluster.db")
    private_dirs = ("certs", "backup")
    ro_exec_dirs = ("binaries",)
    for folder in (DATA_DIR,):
        if os.path.isdir(folder):
            try:
                os.chmod(folder, 0o755)
            except Exception:
                pass
            try:
                for fn in os.listdir(folder):
                    fp = os.path.join(folder, fn)
                    if fn.startswith(private_files) or fn in private_dirs:
                        try:
                            os.chmod(fp, 0o700 if os.path.isdir(fp) else 0o600)
                        except Exception:
                            pass
                        continue
                    if fn in ro_exec_dirs and os.path.isdir(fp):
                        try:
                            os.chmod(fp, 0o755)
                        except Exception:
                            pass
                        continue
                    try:
                        os.chmod(fp, 0o755 if os.path.isdir(fp) else 0o644)
                    except Exception:
                        pass
            except Exception:
                pass


GHCR_MANAGER_REPO = "ghcr.io/maseklab/hb-manager"
GHCR_WORKER_REPO = "ghcr.io/maseklab/hb-worker"
GITHUB_PROJECT_URL = "https://github.com/maseklab/hb-cluster"
KOFI_URL = "https://ko-fi.com/maseklab"          # pevná adresa podpory (není editovatelná v UI)
STATIC_DIR = os.path.join(APP_BASE_DIR, "static")  # loga a ikony (HBC / HBM / HBW)

_update_channel_cache = {"value": None}


def get_update_channel() -> str:
    """'latest' (větev main) nebo 'dev' (větev dev) – podle tagu obrazu, ze kterého Manager běží."""
    if _update_channel_cache["value"] is None:
        ch = dsu.detect_own_channel(user_agent=f"HB-Cluster-Manager/{MANAGER_VERSION}")
        # Cachuje se jen jistý výsledek (env override, nebo úspěšný docker inspect).
        if os.getenv("HB_UPDATE_CHANNEL", "").strip() or dsu.docker_sock_available():
            _update_channel_cache["value"] = ch
        return ch
    return _update_channel_cache["value"]


def get_manager_image() -> str:
    return dsu.channel_image_ref(GHCR_MANAGER_REPO, get_update_channel())


def get_worker_image() -> str:
    return dsu.channel_image_ref(GHCR_WORKER_REPO, get_update_channel())


VALID_ASS_SRT_MODES = ("replace", "keep_both")
VALID_BURN_IN_MODES = ("respect", "separate")
VALID_DTS_HD_MODES = ("keep_both", "merge")


class AppState:
    ui_lang = "en"
    onboarding_done = False
    maintenance_mode = False
    auto_clean_history = False
    convert_ass_to_srt = False
    ass_srt_mode = "keep_both"   # při zapnutém převodu: "replace" = ASS nahradit SRT, "keep_both" = ponechat ASS a přidat SRT
    burn_in_subs = "respect"     # R1: titulky s Burn In v HandBrake GUI: "respect" = vypálit do obrazu, "separate" = samostatná stopa
    dts_hd_mode = "keep_both"    # DTS-HD MA a DTS jádro: "keep_both" = dle HandBrake GUI, "merge" = sloučit do 1 stopy DTS-HD MA
    auto_clean_empty_subs = True
    auto_extract_forced_subs = True
    write_mkv_stats = True
    audio_gap_fill = True        # zvuk, který ve zdroji začíná pozdě: doplnit ticho (Plex takový film jinak nepřekóduje, 2.18.0-dev.5)
    # Technické údaje o převodu v globálních tagech výsledného MKV (2.16.0-dev.3): preset, generace presetu, parametry
    # převodu, verze HandBrake a datum – nikdy jméno, počítač, worker ani název HB Clusteru (zapisuje worker)
    write_encoding_tags = True
    lpcm_passthru = True
    # Kodéry grafiky (2.14) – stejné předvolby jako HandBrake → Preferences → Video (do exportované fronty se neukládají),
    # výchozí hodnoty jako v HandBrake: dekódovat na grafice (QSV / NVDEC) a Intel QSV v režimu Low Power.
    gpu_hw_decode = True
    qsv_low_power = True
    smart_premux = False  # beta – po instalaci vypnuto
    ineffective_action = "both"
    ineffective_prefix = "[HIGHER_BITRATE]_"
    ineffective_subfolder = "_HIGHER_BITRATE_THAN_SOURCE"
    auto_update_binaries = True   # kanál dev: přecházet na novou sadu nástrojů z GitHubu automaticky (2.15)
    auto_update_cluster = True
    default_staging_mode = "Všechny formáty"
    default_power_mode = "AUTO"
    default_use_local_temp = True
    default_prioritize_4k = False
    # Chytrá fronta (2.19.0-dev.3, smart_queue.py): off = po staru, plan = jen ukazovat plán, on = rozdělovat podle plánu
    smart_queue = "plan"
    tune_new_workers = True              # nový worker se po prvním přihlášení krátce otestuje a nastaví (worker_tune.py, 2.19.0-dev.6)
    smart_queue_flow = True              # další úlohu připravit už ke konci té předchozí (jen se zapnutou chytrou frontou, 2.20.0-dev.21)
    smart_queue_4k_h = 24                # 4K film nedostane stroj, kde by podle odhadu trval déle (h), když ho jiný zvládne rychleji; 0 = bez stropu
    smart_queue_since = 0.0              # od kdy se rozděluje podle plánu / po staru (porovnání v Nastavení)
    smart_queue_cmp = {}                 # poslední porovnání: za jak dlouho byl průměrný film hotový a jak by to bylo opačně
    min_free_output_gb = 10.0
    nas_low_pct = 2.0                    # upozornit, když na svazku s Inputs / Outputs zbývá méně % (0 = nehlídat), 2.17.0-dev.3
    continue_encoding_on_disk_full = True
    hand_over = True                        # hotové filmy z plného workeru převezme jiný (2.20.0-dev.8, handover.py)
    telemetry_source = "both"
    worker_cpu_source = "both"
    worker_ram_source = "both"
    ram_format = "gb_ratio"
    support_url = "https://ko-fi.com/maseklab"  # konstanta, v Nastavení se needituje
    binary_generation = 1
    worker_policies_backup = {}
    worker_windows_settings = {}
    pending_worker_windows_settings = {}
    ui_prefs = {}   # nastavení webového rozhraní (sdílená pro všechny prohlížeče), viz UI_PREF_DEFAULTS
    win_default_inputs_dir = ""
    win_default_outputs_dir = ""
    smb_username = ""
    smb_password = ""
    linux_default_inputs_dir = "/mnt/nas/inputs"
    linux_default_outputs_dir = "/mnt/nas/outputs"
    linux_default_temp_dir = "/mnt/nvme/hb_temp"
    prep_scan_parallel = 2   # Příprava: skenů HandBrake na Manageru najednou (1 / 2 / 4, service_tasks.LOCAL_SLOTS)
    # Nové úlohy (2.16.0-dev.3): výchozí preset nového filmu – "auto" = podle roku a rozlišení (presety HB Clusteru),
    # "manual" = vybrat ručně, jinak klíč presetu (hbc:… / user:… / hb:…); prokládaný zdroj → filtr rovnou zapnout
    prep_default_preset = "auto"
    prep_interlace_auto = True     # 2.16.0-dev.4: výchozí zapnuto (součást profilu „Doporučeno“)
    # 2.16.0-dev.15: jaký filtr se u prokládaného zdroje zapne (prep_rules.DEINT_FILTERS / DEINT_PRESETS / COMB_MODES)
    prep_deint_filter = "bwdif"
    prep_deint_preset = "default"
    prep_comb_detect = "default"
    # 2.16.0-dev.9: „auto“ = tabulka „Který preset kdy“ (rozlišení × druh obrazu, prep_rules.DEFAULT_PRESET_TABLE) a hranice
    # roků pro druh obrazu (prep_rules.DEFAULT_YEAR_RULES); ukládají se jen hodnoty jiné než výchozí ({} = výchozí)
    prep_preset_table = {}
    prep_year_rules = {}
    # 2.20.0-dev.1: druh obrazu podle změřeného zrna (prep_grain.py) – vypnuto = jen podle roku; tabulka hranic, druhu obrazu
    # a změny RF ({} = výchozí, prep_rules.DEFAULT_GRAIN_RULES)
    prep_grain = True
    prep_grain_rules = {}
    # Komentář a zvukový popis poznat i podle zvuku, porovnáním s hlavní stopou jazyka (prep_roles.py, 2.20.0-dev.3)
    prep_roles = True
    # Nové úlohy – dávka (2.16.0-dev.4): pravidla stop, pojmenování výstupu, verze 1080p u 4K, úklid seznamu a presety
    # seriálů (slovníky se ukládají v manager_config.json; ověřuje je prep_rules / sanitize_prep_settings)
    prep_track_rules = {}          # {} = výchozí pravidla (prep_rules.DEFAULT_TRACK_RULES)
    prep_naming = {}               # {} = Vypnuto (název podle zdroje)
    prep_add_1080p = "never"       # never / always – u 4K zdroje přidat verzi 1080p
    prep_auto_clean = True         # převedené zdroje, které zmizely z Inputs, odebrat ze seznamu po N dnech
    prep_auto_clean_days = 7
    prep_short_s = 120             # tituly disku kratší než N s jsou „krátký klip“ a schovají se (2.16.0-dev.5, MakeMKV 120 s)
    prep_bonus_preset = "digital"  # preset bonusů: digital (1080p / 4K Digital podle rozlišení), film (jako film), klíč presetu
    prep_bonus_check = "off"       # bonusy na disku s filmem: off = nezaškrtnuté, all = zaškrtnout (kromě trailerů a skrytých)
    prep_series_presets = {}       # {klíč seriálu: {"*": preset, "1": preset …}} – preset pro seriál a série
    # 2.16.0-dev.15 (R4, P7): potvrzení série – {klíč seriálu: {"*" nebo číslo série: {"all": bool, "langs": [..]}}};
    # all = sérii uživatel prošel (preset série), langs = chybějící jazyk potvrzený pro celou sérii (i později načtené díly)
    prep_series_ok = {}
    # 2.16.0-dev.6: kde skenovat (servisní úlohy – service_tasks.py): auto = ten, kdo sken dokončí nejdřív (workery
    # i Manager, 2.16.0-dev.19) / fallback = workery, Manager až když sken nikdo nevezme / workers / manager
    prep_scan_where = "auto"
    # 2.16.0-dev.6 (bod 8.36): složka filmu – bonus = jen film s bonusy (jako dev.5) / always = každý film; název složky
    # vlastní šablonou (zvlášť od šablony názvu souboru – výhledově český název z databáze filmů)
    prep_film_folder = "bonus"
    prep_folder_tpl = "{title} ({year})"
    # 2.16.0-dev.7: náhledy (prep_frames.py) – limit mezipaměti v MB; nad ním se mažou nejdéle nepoužité náhledy
    prep_frames_cache_mb = 500
    # 2.16.0-dev.11: bonusy seriálu na disku – folder = složka seriálu a podsložky podle knihovny (jako u filmu),
    # season0 = speciály „Season 00“ (S00Exx); oblíbené presety pro výběr ve sloupci Preset ({klíč presetu: 1})
    prep_series_extras = "folder"
    prep_preset_favs = {}
    # 2.16.0-dev.15 (R6): díly seriálů – šablona názvu dílu (soubory i disky, s „Názvy podle šablony“) a rok v názvu
    # seriálu (výchozí vypnuto)
    prep_episode_tpl = "{series} - S{season}E{episode}< - {ep_title}>"
    prep_series_year = False
    # 2.16.0-dev.17 (N1, N2, R14): zapamatované nastavení dílů série / seriálu ({klíč seriálu: {"*" nebo číslo série:
    # pole Upravit vybrané}} – prep_rules.sanitize_group_opts), výjimky presetů ({klíč presetu: {"addons", "rules"}} –
    # okno presetu) a co udělat se změněnou variantou při zavření editoru (ask = zeptat se / keep / discard)
    prep_group_opts = {}
    prep_preset_opts = {}
    prep_ed_close = "ask"


_locales_cache = {"mtime": 0.0, "checked_at": 0.0, "data": {"en": {}, "cs": {}}}
_locales_lock = threading.RLock()


def load_unified_locales_dict(force: bool = False) -> dict:
    now_t = time.time()
    if not force and _locales_cache["data"].get("en") and (now_t - _locales_cache["checked_at"]) < 30.0:
        return _locales_cache["data"]
    with _locales_lock:
        now_t = time.time()
        if not force and _locales_cache["data"].get("en") and (now_t - _locales_cache["checked_at"]) < 30.0:
            return _locales_cache["data"]
        _locales_cache["checked_at"] = now_t
        if not os.path.isfile(LOCALES_JS_FILE):
            return _locales_cache["data"]
        try:
            mt = os.path.getmtime(LOCALES_JS_FILE)
            if not force and mt == _locales_cache["mtime"] and _locales_cache["data"].get("en"):
                return _locales_cache["data"]
            with open(LOCALES_JS_FILE, "r", encoding="utf-8-sig") as f:
                txt = f.read()
            idx = txt.find("window.HB_LOCALES")
            if idx != -1:
                b_start = txt.find("{", idx)
                b_end = txt.rfind("}")
                if b_start != -1 and b_end != -1:
                    raw_block = re.sub(r'(?m)^\s*//.*$', '', txt[b_start:b_end + 1])
                    py_obj = re.sub(r'(?m)^(\s*)([a-zA-Z0-9_]+)\s*:', r'\1"\2":', raw_block)
                    parsed = ast.literal_eval(py_obj)
                    if isinstance(parsed, dict):
                        _locales_cache["mtime"] = mt
                        _locales_cache["data"] = parsed
        except Exception:
            pass
        return _locales_cache["data"]


def T(key: str, *args, **kwargs) -> str:
    d = load_unified_locales_dict()
    lang = getattr(AppState, "ui_lang", "en")
    tmpl = (d.get(lang) or {}).get(key) or (d.get("en") or {}).get(key) or kwargs.get("default") or key
    if args or kwargs:
        try:
            return str(tmpl).format(*args, **kwargs)
        except Exception:
            return str(tmpl)
    return str(tmpl)


def L(cs_txt: str, en_txt: str) -> str:
    return cs_txt if getattr(AppState, "ui_lang", "en") == "cs" else en_txt


# ==============================================================================
# 1. CENTRÁLNÍ LOGOVACÍ HUB (MANAGER + SPOJENÝ LOG VŠECH WORKERŮ) & UDP DISCOVERY
# ==============================================================================
manager_log_buffer = deque(maxlen=500)
worker_logs_store = {}
combined_worker_logs = deque(maxlen=800)
logs_lock = threading.Lock()


# Historie logů (2.17.0-dev.14, přání autora 24. 12.: „alespoň týden zpět“). Soubory cluster_manager.log a cluster_workers.log
# drží LOG_KEEP_DAYS dní; řádky průběhu (procenta – u rychlého workeru přes 90 % logu) jen LOG_PROGRESS_KEEP_H hodin. Dřív se
# soubor nad 5 MB zkrátil na poslední 2 MB bez ohledu na stáří. Čas v řádku je místní čas toho, kdo ho psal – na posunu
# několika hodin tady nezáleží.
LOG_KEEP_DAYS = 30
LOG_PROGRESS_KEEP_H = 24
LOG_FILE_MAX_BYTES = 30 * 1024 * 1024        # pojistka: víc soubor nemá nikdy, pak zůstanou jen nejnovější řádky
LOG_COMPACT_GROW = 5 * 1024 * 1024           # úklid jednou denně, nebo když soubor o tolik naroste
LOG_HISTORY_MAX_LINES = 60000
LOG_PROGRESS_RE = re.compile(r"\d ?% \([\d.,]+ (?:fps|MB/s)")     # stejný vzor má app.js (LOG_PROGRESS_RE) – hlídá t87
_LOG_TS_RE = re.compile(r"\[(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)\]")
_worker_log_file_lock = threading.Lock()
_log_compacted = {}                          # cesta → (den posledního úklidu, velikost po něm); jen vlákno zápisu logů


def _trim_log_file(path: str, force: bool = False):
    """Úklid souboru logu před zápisem (volá ho vlákno zápisu): řádky starší než LOG_KEEP_DAYS a starší průběh pryč."""
    try:
        size = os.path.getsize(path)
    except OSError:
        return
    today = time.strftime("%Y-%m-%d")
    day, base = _log_compacted.get(path, ("", 0))
    if not force and day == today and size <= base + LOG_COMPACT_GROW:
        return
    now = time.time()
    fmt = "%Y-%m-%d %H:%M:%S"
    oldest = time.strftime(fmt, time.localtime(now - LOG_KEEP_DAYS * 86400))
    prog = time.strftime(fmt, time.localtime(now - LOG_PROGRESS_KEEP_H * 3600))
    tmp = path + ".tmp"
    ts = ""
    kept = dropped = 0
    with open(path, "r", encoding="utf-8", errors="replace", newline="\n") as rf, open(tmp, "w", encoding="utf-8", newline="\n") as wf:
        for ln in rf:
            m = _LOG_TS_RE.search(ln[:140])
            ts = m.group(1) if m else ts      # řádek bez času patří k předchozímu
            if ts and (ts < oldest or (ts < prog and LOG_PROGRESS_RE.search(ln))):
                dropped += 1
                continue
            wf.write(ln if ln.endswith("\n") else ln + "\n")
            kept += 1
    out_size = os.path.getsize(tmp)
    if out_size > LOG_FILE_MAX_BYTES:         # ani tak se nevejde: jen nejnovější dvě třetiny stropu, od začátku řádku
        with open(tmp, "rb") as rf:
            rf.seek(-(LOG_FILE_MAX_BYTES * 2 // 3), os.SEEK_END)
            tail = rf.read()
        with open(tmp, "wb") as wf:
            wf.write(tail[tail.find(b"\n") + 1:])
        out_size, dropped = os.path.getsize(tmp), dropped + 1
    if dropped:
        os.replace(tmp, path)
        safe_chmod_777(path)
    else:
        os.remove(tmp)
    _log_compacted[path] = (today, out_size)


_log_read_slots = threading.BoundedSemaphore(2)   # zaseklý disk nesmí zabrat víc vláken webu


def read_log_history(hours: float = 24.0, job_id: int = 0) -> dict:
    """Řádky logu Manageru a workerů ze souborů za posledních hours hodin, nebo všechny k jedné úloze (job_id, bez průběhu).
    {"manager": [...], "workers": [...], "truncated": bool} – workers v pořadí souboru, řádek nese [čas] [worker]."""
    if not _log_read_slots.acquire(timeout=1.0):
        return {"error": "busy"}
    try:
        LOG_WRITER.wait(0, 1.0)
        since = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time() - max(0.1, float(hours)) * 3600)) if not job_id else ""
        jre = re.compile(rf"(?:#|\b(?:ID|job|úloh\w*) ?#?){int(job_id)}(?!\d)", re.IGNORECASE) if job_id else None
        out = {"truncated": False}
        for key, path in (("manager", MANAGER_LOG_FILE), ("workers", WORKER_LOGS_FILE)):
            rows, ts = deque(maxlen=LOG_HISTORY_MAX_LINES), ""
            try:
                with open(path, "r", encoding="utf-8", errors="replace") as f:
                    for ln in f:
                        if key == "workers":
                            _, sep, ln = ln.partition("\t")
                            if not sep:
                                continue
                        ln = ln.strip()
                        if not ln:
                            continue
                        if jre is not None:
                            if jre.search(ln) and not LOG_PROGRESS_RE.search(ln):
                                rows.append(ln)
                            continue
                        m = _LOG_TS_RE.match(ln)
                        ts = m.group(1) if m else ts
                        if ts >= since:
                            out["truncated"] = out["truncated"] or len(rows) == rows.maxlen
                            rows.append(ln)
            except FileNotFoundError:
                pass
            out[key] = list(rows)
        return out
    finally:
        _log_read_slots.release()


class LogFileWriter:
    """Zápis logů na disk na pozadí (2.17.0-dev.3). Řádek jde hned do paměti (Živé logy) a do fronty; soubor zapisuje jen
    tohle vlákno. Když disk nestíhá (22. 12. 2026: plný svazek btrfs, zápisy visely minuty), čeká jen ono – dřív visel
    každý, kdo psal do logu (dotazy workerů i webu, pod jedním zámkem), a s ním celý Manager.
    Operace: ("a", cesta, [řádky]), ("t", cesta) = vyprázdnit, ("f", funkce) = vlastní práce se souborem (přepis bez řádků
    jednoho workeru). Fronta má strop; co se nevejde, se do souboru nezapíše (v paměti a ve Živých logech zůstane)."""
    MAX_QUEUED = 20000
    STALL_S = 20.0

    def __init__(self):
        self._q = deque()
        self._cv = threading.Condition()
        self._th = None
        self._busy_since = 0.0           # od kdy trvá právě běžící zápis (0 = nic se nezapisuje)
        self._busy_path = ""
        self._dropped = 0
        self._seq = 0                    # počet zařazených operací
        self._done = 0                   # počet dokončených operací

    def _ensure(self):
        if self._th is None or not self._th.is_alive():
            self._th = threading.Thread(target=self._loop, name="hb-log-writer", daemon=True)
            self._th.start()

    def put(self, op) -> int:
        with self._cv:
            if len(self._q) >= self.MAX_QUEUED and op[0] == "a":
                self._dropped += len(op[2])
                return self._seq
            self._q.append(op)
            self._seq += 1
            seq = self._seq
            self._ensure()                       # pod zámkem, ať vlákno nevznikne dvakrát
            self._cv.notify()
        return seq

    def wait(self, seq: int = 0, timeout: float = 2.0) -> bool:
        """Počká, až se zapíše všechno do operace seq (0 = všechno zařazené). False = nestihlo se (disk nestíhá)."""
        end = time.monotonic() + max(0.0, timeout)
        with self._cv:
            seq = seq or self._seq
            while self._done < seq:
                left = end - time.monotonic()
                if left <= 0:
                    return False
                self._cv.wait(min(left, 0.2))
        return True

    def stall(self) -> dict:
        """Visí zápis na disk déle než STALL_S? {"since": čas, "path": soubor} nebo {}."""
        b = self._busy_since
        if b and time.time() - b > self.STALL_S:
            return {"since": int(b), "path": self._busy_path}
        return {}

    def _loop(self):
        while True:
            with self._cv:
                while not self._q:
                    self._cv.wait(5)
                batch = []
                while self._q and len(batch) < 500:
                    batch.append(self._q.popleft())
                dropped, self._dropped = self._dropped, 0
            if dropped:
                batch.append(("a", MANAGER_LOG_FILE, [time.strftime("[%Y-%m-%d %H:%M:%S] [MANAGER] ") + T("api_log_lines_dropped", dropped)]))
            # sloučit po sobě jdoucí přidání do téhož souboru (jedno otevření souboru na dávku)
            merged = []
            for op in batch:
                if op[0] == "a" and merged and merged[-1][0] == "a" and merged[-1][1] == op[1]:
                    merged[-1][2].extend(op[2])
                else:
                    merged.append((op[0], op[1], list(op[2])) if op[0] == "a" else op)
            for op in merged:
                self._busy_path = op[1] if op[0] in ("a", "t") else ""
                self._busy_since = time.time()
                try:
                    if op[0] == "a":
                        _trim_log_file(op[1])
                        with open(op[1], "a", encoding="utf-8") as f:
                            f.write("".join(x + "\n" for x in op[2]))
                        safe_chmod_777(op[1])
                    elif op[0] == "t":
                        if os.path.isfile(op[1]):
                            open(op[1], "w", encoding="utf-8").close()
                            safe_chmod_777(op[1])
                    elif op[0] == "f":
                        op[1]()
                except Exception:
                    pass
                finally:
                    self._busy_since = 0.0
            with self._cv:
                self._done += len(batch) - (1 if dropped else 0)
                self._cv.notify_all()


LOG_WRITER = LogFileWriter()
import atexit  # noqa: E402
atexit.register(lambda: LOG_WRITER.wait(0, 3.0))    # skript nebo test, který skončí hned po zápisu: řádky do souboru


def one_line(msg) -> str:
    """Víceřádková zpráva (chyba SQLAlchemy, výpis nástroje) na jeden řádek – v souboru logu se po restartu Manageru
    pokračovací řádky bez času řadily na začátek (bod 8.56)."""
    s = str(msg or "")
    if "\n" not in s and "\r" not in s:
        return s
    return " · ".join(x.strip() for x in s.splitlines() if x.strip())


class RingBufferLogHandler(logging.Handler):
    def emit(self, record):
        try:
            msg = one_line(self.format(record))
            with logs_lock:
                manager_log_buffer.append(msg)
            LOG_WRITER.put(("a", MANAGER_LOG_FILE, [msg]))
        except Exception:
            pass


logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("HBClusterManager")


class _DropQueueHandler(logging.handlers.QueueHandler):
    """QueueHandler, který při plné frontě řádek zahodí (nečeká a nic nevypisuje). Záznam předá beze změny – formátuje
    ho až původní výpis ve vlákně (formát uvicornu potřebuje původní args)."""

    def enqueue(self, record):
        try:
            self.queue.put_nowait(record)
        except queue.Full:
            pass

    def prepare(self, record):
        return record


_console_listeners = {}
_console_lock = threading.Lock()


def async_console_logging(names=("", "uvicorn", "uvicorn.error", "uvicorn.access")) -> int:
    """Výpis do konzole (log kontejneru v Dockeru / Arcane / Portaineru) přes frontu a vlastní vlákno (2.17.0-dev.3).
    Docker log kontejneru ukládá na disk; když disk nestíhá, přestane ho odebírat a kdo vypisuje, čeká – i smyčka
    serveru (záznam o každém požadavku), a s ní celý web. Teď čeká jen vlákno výpisu; při plné frontě se řádky zahodí.
    Každý logger má vlastní frontu (řádek se vypíše jen jeho výpisem). Volá se po startu uvicornu (výpisy si nastavuje sám)."""
    moved_n = 0
    with _console_lock:
        for n in names:
            lg = logging.getLogger(n)
            streams = [h for h in lg.handlers if isinstance(h, logging.StreamHandler) and not isinstance(h, logging.FileHandler)]
            if not streams:
                continue
            q_ = queue.Queue(maxsize=20000)
            for h in streams:
                lg.removeHandler(h)
            lg.addHandler(_DropQueueHandler(q_))
            lis = logging.handlers.QueueListener(q_, *streams, respect_handler_level=True)
            lis.start()
            old = _console_listeners.get(n)
            _console_listeners[n] = lis
            moved_n += len(streams)
            if old is not None:
                try:
                    old.stop()
                except Exception:
                    pass
    return moved_n

_ring_handler = RingBufferLogHandler()
_ring_handler.setFormatter(logging.Formatter("[%(asctime)s] [MANAGER] %(message)s", datefmt="%Y-%m-%d %H:%M:%S"))
if not any(isinstance(h, RingBufferLogHandler) for h in logger.handlers):
    logger.addHandler(_ring_handler)


def utc_offset_minutes() -> int:
    """Posun času v logu Manageru proti UTC (kontejner bez proměnné TZ běží v UTC) – web podle něj přepočítá časy logů."""
    try:
        return int(round(float(time.localtime().tm_gmtoff or 0) / 60.0))
    except Exception:
        return 0


def append_manager_log(msg: str):
    logger.info(msg)


def log_user_job_action(key: str, rows):
    """Ruční akce uživatele s úlohami do logu Manageru (2.14 mazání, 2.15 i ostatní akce): počet + nejvýš 5×
    „#číslo název“ + „a N dalších“. rows = [(id, název souboru)]; systémové úlohy sem volající nedává."""
    rows = [r for r in (rows or []) if r]
    if not rows:
        return
    append_manager_log(T(key, len(rows), job_names_for_log(rows)))


def job_names_for_log(rows) -> str:
    """„#12 Film.mkv, #13 …“ – nejvýš 5 úloh a „… a N dalších“. rows = [(id, název souboru)]."""
    shown = ", ".join(f"#{jid} {name or ''}".strip() for jid, name in rows[:5])
    if len(rows) > 5:
        shown += " " + T("api_jobs_deleted_more", len(rows) - 5)
    return shown


def _format_worker_log_line_with_name(worker_name: str, raw_line: str) -> str:
    s = str(raw_line or "").strip()
    if not s:
        return ""
    tag = f"[{worker_name}]"
    if tag in s:
        return s
    if s.startswith("[") and "]" in s:
        idx = s.find("]")
        return f"{s[:idx + 1]} {tag} {s[idx + 1:].lstrip()}"
    return f"{tag} {s}"


def _persist_worker_log_lines(rows: list):
    """Řádky logu workerů do souboru (jméno workeru TAB řádek) – po restartu Manageru se načtou zpět."""
    if not rows:
        return
    LOG_WRITER.put(("a", WORKER_LOGS_FILE, [f"{w_name}\t{line}" for w_name, line in rows]))


def append_worker_logs(worker_name: str, lines: list):
    if not worker_name or not lines or not isinstance(lines, list):
        return
    w_clean = re.sub(r"[\t\r\n]+", " ", str(worker_name)).strip()
    new_rows = []
    with logs_lock:
        buf = worker_logs_store.setdefault(worker_name, deque(maxlen=500))
        for ln in lines:
            formatted = _format_worker_log_line_with_name(worker_name, ln)
            formatted = re.sub(r"[\r\n]+", " ", formatted).strip() if formatted else ""
            if formatted and (not buf or buf[-1] != formatted):
                buf.append(formatted)
                new_rows.append((w_clean, formatted))
                if not combined_worker_logs or combined_worker_logs[-1] != formatted:
                    combined_worker_logs.append(formatted)
    _persist_worker_log_lines(new_rows)


def _read_log_tail(path: str, max_lines: int, max_bytes: int = 1024 * 1024) -> list:
    try:
        if not os.path.isfile(path):
            return []
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - max_bytes))
            data = f.read()
        if size > max_bytes:
            nl_idx = data.find(b"\n")
            data = data[nl_idx + 1:] if nl_idx != -1 else b""
        lines = [ln for ln in data.decode("utf-8", "replace").splitlines() if ln.strip()]
        return lines[-max_lines:] if max_lines > 0 else lines
    except Exception:
        return []


def load_persisted_logs():
    """Po startu Manageru vrátí do Živých logů poslední řádky ze souborů (Manager i workery).
    Všechno, co je v paměti, je už i v souborech (zápis jde hned po přidání do paměti), takže se paměť jen nahradí.
    Zápis jde přes vlákno (2.17.0-dev.3) – nejdřív počkat, až zapíše řádky ze začátku startu (nejvýš 3 s)."""
    LOG_WRITER.wait(0, 3.0)
    mgr_lines = _read_log_tail(MANAGER_LOG_FILE, manager_log_buffer.maxlen or 500)
    w_rows = []
    for raw in _read_log_tail(WORKER_LOGS_FILE, 4000, max_bytes=1536 * 1024):
        w_name, sep, line = raw.partition("\t")
        if sep and w_name.strip() and line.strip():
            w_rows.append((w_name.strip(), line.strip()))
    with logs_lock:
        if mgr_lines:
            manager_log_buffer.clear()
            manager_log_buffer.extend(mgr_lines)
        if w_rows:
            worker_logs_store.clear()
            combined_worker_logs.clear()
            for w_name, line in w_rows:
                worker_logs_store.setdefault(w_name, deque(maxlen=500)).append(line)
            combined_worker_logs.extend(line for _, line in w_rows[-(combined_worker_logs.maxlen or 800):])


def get_worker_logs_snapshot(worker_name: str = "ALL") -> dict:
    sel = (worker_name or "ALL").strip()
    with logs_lock:
        mgr_lines = list(manager_log_buffer)
        w_names = sorted(worker_logs_store.keys())
        if sel in ("", "ALL"):
            w_lines = list(combined_worker_logs)
            if not w_lines and worker_logs_store:
                merged = [ln for wn in w_names for ln in worker_logs_store.get(wn, [])]
                merged.sort()
                w_lines = merged[-800:]
        else:
            w_lines = list(worker_logs_store.get(sel, []))
    return {
        "manager_logs": mgr_lines,
        "workers_with_logs": w_names,
        "selected_worker": sel or "ALL",
        "worker_logs": w_lines,
    }


def clear_logs_buffer(target: str = "all"):
    # 2.16.0-dev.14 (S1): chybu úklidu souboru zapsat až po uvolnění logs_lock – logger.warning
    # by v RingBufferLogHandler žádal tentýž (nereentrantní) zámek a celé logování by zamrzlo
    # 2.17.0-dev.3: soubory upravuje vlákno zápisu logů ve stejném pořadí jako zápisy (nic se nevrátí, nic nepřibude
    # z dřívějška); tady se na ně čeká nejvýš 2 s, když disk nestíhá, akce webu přesto hned skončí
    seq = 0
    with logs_lock:
        if target in ("all", "manager"):
            manager_log_buffer.clear()
            seq = LOG_WRITER.put(("t", MANAGER_LOG_FILE))
        if target in ("all", "ALL", "workers"):
            worker_logs_store.clear()
            combined_worker_logs.clear()
            seq = LOG_WRITER.put(("t", WORKER_LOGS_FILE))
        elif target in worker_logs_store:
            worker_logs_store[target].clear()
            tag = f"[{target}]"
            kept = [ln for ln in combined_worker_logs if tag not in ln]
            combined_worker_logs.clear()
            combined_worker_logs.extend(kept)
            # I ze souboru (audit 2.14.0, nález 7) – jinak by se řádky workeru po restartu Manageru vrátily

            def _drop(t=target):
                err = _drop_worker_from_log_file(t)
                if err:
                    logger.warning(f"Worker log file cleanup failed ({t}): {err}")
            seq = LOG_WRITER.put(("f", _drop))
    if seq:
        LOG_WRITER.wait(seq, 2.0)


def _drop_worker_from_log_file(worker_name: str):
    """Přepíše cluster_workers.log bez řádků jednoho workeru (řádek = jméno TAB text, jméno jako v _persist_worker_log_lines).
    Volá ho vlákno zápisu logů (2.17.0-dev.3) – chybu vrátí jako text, None = v pořádku."""
    w_clean = re.sub(r"[\t\r\n]+", " ", str(worker_name or "")).strip()
    if not w_clean:
        return None
    try:
        with _worker_log_file_lock:
            if not os.path.isfile(WORKER_LOGS_FILE):
                return
            with open(WORKER_LOGS_FILE, "r", encoding="utf-8", errors="replace") as f:
                rows = f.readlines()
            kept = [ln for ln in rows if ln.partition("\t")[0].strip() != w_clean]
            if len(kept) == len(rows):
                return None
            tmp = WORKER_LOGS_FILE + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                f.writelines(kept)
            os.replace(tmp, WORKER_LOGS_FILE)
            safe_chmod_777(WORKER_LOGS_FILE)
    except Exception as e:
        return str(e) or e.__class__.__name__
    return None


UDP_LOG_EVERY_S = 600.0     # 22. 12. 2026: worker, který Manager nemohl přes web dosáhnout, hledal ho každou minutu
                            # dvě hodiny – řádky „Odpovězeno workeru“ vytlačily z Živých logů všechno ostatní


def udp_discovery_responder_loop():
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("0.0.0.0", UDP_DISCOVERY_PORT))
    except Exception as e:
        logger.warning(f"UDP Discovery responder error on port {UDP_DISCOVERY_PORT}: {e}")
        return

    # (ip, port) -> ts, max 1 odpověď / s. V kontejneru přicházejí všesměrové dotazy všech počítačů z adresy brány Dockeru –
    # jen podle IP by dotaz druhého počítače v téže sekundě zůstal bez odpovědi (2.17.0-dev.7).
    last_reply = {}
    last_log = {}     # ip -> ts (max 1 zápis do logu / min na IP)
    while True:
        try:
            data, addr = sock.recvfrom(1024)
            msg = (data or b"").decode("utf-8", errors="ignore").strip()
            if msg.startswith("HB_DISCOVER_MANAGER_V1"):
                ip = str(addr[0] if addr else "")
                now_t = time.time()
                if now_t - last_reply.get(addr, 0.0) < 1.0:
                    continue
                if len(last_reply) > 1024:
                    last_reply.clear()
                    last_log.clear()
                last_reply[addr] = now_t
                reply = json.dumps({
                    "magic": "HB_MANAGER_HERE",
                    "port": UDP_DISCOVERY_PORT,
                    "version": MANAGER_VERSION,
                    "ui_lang": AppState.ui_lang,
                    "manager_id": MANAGER_ID
                }).encode("utf-8")
                sock.sendto(reply, addr)
                if now_t - last_log.get(ip, 0.0) >= UDP_LOG_EVERY_S:   # do logu jednou za 10 min na adresu (2.17.0-dev.3)
                    last_log[ip] = now_t
                    append_manager_log(
                        T("mgr_udp_discovery_answered_discovery", ip)
                    )
        except Exception:
            time.sleep(1)


# ==============================================================================
# 2. AUTOMATICKÁ MIGRACE DATABÁZE A ORM MODELŮ
# ==============================================================================
# Sloupce přidané do modelů PO veřejném vydání 2.12.0 (databáze z 2.12.0+ je ještě nemusí mít); ostatní sloupce má
# každá databáze od založení. Nový sloupec = nový řádek (tabulka, sloupec, SQL typ a výchozí hodnota).
DB_MIGRATION_COLS = [
    ("worker_policies", "gpu_slots", "INTEGER DEFAULT 1"),
    ("worker_policies", "gpu_slots_dev", "VARCHAR"),
    ("jobs", "range_duration_sec", "FLOAT DEFAULT -1"),
    ("jobs", "eta_feat", "VARCHAR"),
    ("prep_sources", "missing_since", "FLOAT DEFAULT 0"),   # 2.16.0-dev.4 (tabulka z 2.16.0-dev.1)
    ("prep_sources", "titles_sel", "VARCHAR DEFAULT ''"),   # 2.16.0-dev.5 – výběr titulů disku a bonusový disk
    ("worker_policies", "svc_help", "VARCHAR DEFAULT 'busy'"),   # 2.16.0-dev.6 – servisní úlohy (Pomáhat s přípravou úloh)
    ("worker_policies", "svc_paused", "BOOLEAN DEFAULT 0"),      # 2.16.0-dev.6 – i při pozastavení
    ("jobs", "hbc_meta", "VARCHAR"),                             # 2.16.0-dev.14 – odchylky od Nastavení (R5, R14)
    ("jobs", "hbc_devs", "VARCHAR"),
    ("jobs", "no_premux", "BOOLEAN DEFAULT 0"),                  # 2.16.0-dev.14 – „Převést bez Pre-Muxu“
    ("jobs", "hbc_plan", "VARCHAR"),                             # 2.16.0-dev.18 – plán výsledku (N9)
    ("jobs", "hbc_out", "VARCHAR"),                              # 2.16.0-dev.18 – skutečné stopy hotového souboru
    ("jobs", "hb_min", "VARCHAR"),                               # 2.17.0-dev.1 – úloha potřebuje HandBrake 1.12
    ("encode_samples", "kind", "VARCHAR"),                       # 2.19.0-dev.1 – přesnější odhady (eta_model.py), časy fází
    ("encode_samples", "res_in", "VARCHAR DEFAULT ''"),
    ("encode_samples", "src_kbps", "INTEGER DEFAULT 0"),
    ("encode_samples", "thr_share", "FLOAT DEFAULT 0"),
    ("encode_samples", "series", "VARCHAR DEFAULT ''"),
    ("encode_samples", "src_key", "VARCHAR DEFAULT ''"),
    ("encode_samples", "stage_sec", "FLOAT"),
    ("encode_samples", "premux_sec", "FLOAT"),
    ("encode_samples", "save_sec", "FLOAT"),
    ("encode_samples", "out_bytes", "BIGINT DEFAULT 0"),
    ("jobs", "run_when", "INTEGER DEFAULT 0"),                   # 2.19.0-dev.3 – Zařazení ve frontě (chytrá fronta)
    ("jobs", "pin_mode", "VARCHAR DEFAULT ''"),
    ("jobs", "pin_workers", "VARCHAR DEFAULT ''"),
    ("jobs", "frozen_for", "INTEGER DEFAULT 0"),
    ("worker_policies", "night_hours", "VARCHAR DEFAULT ''"),     # 2.19.0-dev.4 – vlastní hodiny režimu NIGHT
    ("worker_policies", "tune", "VARCHAR DEFAULT ''"),            # 2.19.0-dev.6 – krátký test rychlosti workeru
    ("jobs", "cut_ok", "BOOLEAN DEFAULT 0"),                     # 2.20.0-dev.7 – převést, i když zdroj není celý
    ("jobs", "enc_worker", "VARCHAR"),                           # 2.20.0-dev.8 – kdo film převedl, když ho drží jiný worker
    ("prep_done", "part", "INTEGER DEFAULT 0"),                  # 2.19.0-dev.7 – převedený byl jen kousek filmu nebo bonus
    ("encode_samples", "grain", "FLOAT"),                        # 2.20.0-dev.1 – zrno a jas filmu pro odhady
    ("encode_samples", "luma", "FLOAT"),
    ("encode_samples", "opts", "VARCHAR"),                       # 2.20.0-dev.17 – nastavení kodéru, které odhady jinak neznají
    ("jobs", "due_at", "INTEGER DEFAULT 0"),                     # 2.20.0-dev.4 – Hotovo do (termín)
]

# Indexy přidané po 2.12.0 (CREATE INDEX IF NOT EXISTS …). Všechny dosavadní jsou v models.py a měla je už 2.12.0;
# seznam zůstává pro budoucí indexy (spouští ho i převod tabulky úloh v ensure_jobs_ids_never_reused).
DB_MIGRATION_INDEXES = []


def init_database_and_migrations():
    models.Base.metadata.create_all(bind=engine)
    with engine.connect() as conn:
        for tbl_name, col_n, col_spec in DB_MIGRATION_COLS:
            try:
                conn.execute(text(f'ALTER TABLE {tbl_name} ADD COLUMN "{col_n}" {col_spec}'))     # uvozovky: název smí být i slovo SQL
                conn.commit()
            except Exception:
                pass
        for idx_sql in DB_MIGRATION_INDEXES:
            try:
                conn.execute(text(idx_sql))
                conn.commit()
            except Exception:
                pass

    col_types = {
        "VARCHAR": (String, ""),
        "FLOAT": (Float, 0.0),
        "INTEGER": (Integer, 0),
        "BIGINT": (BigInteger, 0),
        "BOOLEAN": (Boolean, False),
        "DATETIME": (DateTime, None),
    }
    model_map = {
        "worker_policies": getattr(models, "WorkerPolicy", None),
        "jobs": getattr(models, "Job", None),
        "encoding_stats": getattr(models, "EncodingStats", None),
        "prep_sources": getattr(models, "PrepSource", None),
    }
    for tbl_name, col_n, col_spec in DB_MIGRATION_COLS:
        cls = model_map.get(tbl_name)
        if cls is None:
            continue
        attr = getattr(cls, col_n, None)
        if not isinstance(attr, InstrumentedAttribute):
            if attr is not None:
                try:
                    delattr(cls, col_n)
                except Exception:
                    pass
            base_t = col_spec.split()[0].upper()
            sa_type, def_val = col_types.get(base_t, (String, ""))
            try:
                if col_n not in cls.__table__.c:
                    c_obj = Column(col_n, sa_type, default=def_val)
                    cls.__table__.append_column(c_obj)
                    cls.__mapper__.add_property(col_n, c_obj)
                else:
                    cls.__mapper__.add_property(col_n, cls.__table__.c[col_n])
            except Exception:
                setattr(cls, col_n, def_val)

    try:
        ensure_jobs_ids_never_reused()
    except Exception as e:
        logger.error(f"Job table conversion (never reuse job numbers) failed: {e}")
    try:
        purge_system_build_jobs()
    except Exception as e:
        logger.error(f"Removing tool build jobs from 2.14 failed: {e}")


def purge_system_build_jobs() -> int:
    """Přechod z 2.14: nástroje už nestaví workery (systémové úlohy SYSTEM_BUILD), Manager si stahuje hotové sady
    (2.15). Úlohy stavby z 2.14 – čekající, rozběhnuté i hotové – se smažou, ve frontě ani v historii nemají co dělat.
    Pozná se podle zadání, které zakládal jen Manager: předvolba SYSTEM_BUILD a job_hash „sys_build_…“."""
    with engine.begin() as conn:
        n = conn.execute(text("DELETE FROM jobs WHERE preset_name = 'SYSTEM_BUILD' AND job_hash LIKE 'sys!_build!_%' ESCAPE '!'")).rowcount
    if n:
        append_manager_log(T("mgr_system_build_jobs_removed", n))
    return int(n or 0)


# ------------------------------------------------------------------------------
# Čísla úloh se nikdy nepoužijí znovu (2.14): workery úlohy poznají jen podle čísla. SQLite bez AUTOINCREMENT dával
# nové úloze číslo „nejvyšší + 1“, takže po smazání posledních úloh a novém importu dostaly nové úlohy stejná čísla.
# Worker, který byl zrovna offline, pak mohl k nové úloze nahrát hotový výstup smazané úlohy (podržený výstup)
# nebo jí dokončit rozběhnutý převod (audit 2.14.0, nález 1). Nové databáze vznikají rovnou s AUTOINCREMENT
# (models.Job), starší se jednou přestaví: nová tabulka, zkopírovat řádky, vyměnit, obnovit indexy – v jedné transakci,
# před tím záloha databáze. Počítadlo začne s rezervou nad nejvyšším známým číslem, aby se nevrátila ani čísla úloh
# smazaných těsně před převodem (ta může mít u sebe offline worker).
# ------------------------------------------------------------------------------
JOB_ID_RESERVE = 1000


def jobs_table_has_autoincrement() -> bool:
    with engine.connect() as conn:
        row = conn.execute(text("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'jobs'")).fetchone()
    return bool(row and row[0] and "AUTOINCREMENT" in str(row[0]).upper())


def ensure_jobs_ids_never_reused() -> bool:
    """Jednou převede tabulku jobs na AUTOINCREMENT. True = převod právě proběhl."""
    if jobs_table_has_autoincrement():
        return False
    try:
        backup_database("update")
    except Exception:
        pass
    tbl = models.Job.__table__
    with engine.begin() as conn:
        row = conn.execute(text("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'jobs'")).fetchone()
        if not row or "AUTOINCREMENT" in str(row[0] or "").upper():
            return False
        old_cols = {r[1] for r in conn.execute(text("PRAGMA table_info(jobs)")).fetchall()}
        cols = [c.name for c in tbl.columns if c.name in old_cols]
        n_rows = int(conn.execute(text("SELECT COUNT(*) FROM jobs")).scalar() or 0)
        max_id = int(conn.execute(text("SELECT COALESCE(MAX(id), 0) FROM jobs")).scalar() or 0)
        try:
            max_s = int(conn.execute(text("SELECT COALESCE(MAX(job_id), 0) FROM encode_samples")).scalar() or 0)
        except Exception:
            max_s = 0
        ddl = str(CreateTable(tbl).compile(dialect=engine.dialect))
        ddl_new = re.sub(r"^(\s*CREATE TABLE\s+)jobs\b", r"\g<1>jobs_ai_new", ddl, count=1)
        if ddl_new == ddl or "AUTOINCREMENT" not in ddl_new.upper():
            raise RuntimeError("unexpected CREATE TABLE for jobs")
        conn.execute(text("DROP TABLE IF EXISTS jobs_ai_new"))
        conn.execute(text(ddl_new))
        col_sql = ", ".join('"' + c + '"' for c in cols)
        conn.execute(text(f"INSERT INTO jobs_ai_new ({col_sql}) SELECT {col_sql} FROM jobs"))
        if int(conn.execute(text("SELECT COUNT(*) FROM jobs_ai_new")).scalar() or 0) != n_rows:
            raise RuntimeError("row count mismatch")
        conn.execute(text("DROP TABLE jobs"))
        conn.execute(text("ALTER TABLE jobs_ai_new RENAME TO jobs"))
        for idx in tbl.indexes:
            idx.create(conn, checkfirst=True)
        for idx_sql in DB_MIGRATION_INDEXES:
            conn.execute(text(idx_sql))
        seq = max(max_id, max_s) + JOB_ID_RESERVE
        conn.execute(text("DELETE FROM sqlite_sequence WHERE name IN ('jobs', 'jobs_ai_new')"))
        conn.execute(text("INSERT INTO sqlite_sequence (name, seq) VALUES ('jobs', :seq)"), {"seq": seq})
    append_manager_log(T("mgr_jobs_ids_converted", n_rows, seq + 1))
    return True


# ==============================================================================
# 3. SKRIPTY WORKERŮ (/app/workers/) A KONFIGURACE MANAGERA
# ==============================================================================
# v2.11.2: Zdrojové soubory v /app jsou neměnné (immutable image). Manager je
# NIKDY nepřepisuje za běhu — aktualizace probíhá výhradně výměnou Docker obrazu
# z GHCR (docker pull + recreate). Skripty workerů jsou jen v /app/workers.
def resolve_worker_script_file(filename: str) -> str:
    return os.path.join(WORKERS_DIR, filename)


def get_manager_inputs_dir() -> str:
    return sanitize_path(os.getenv("INPUTS_DIR")) or "/inputs"


def get_manager_outputs_dir() -> str:
    return sanitize_path(os.getenv("OUTPUTS_DIR")) or "/outputs"


def get_local_lan_ip() -> str:
    """LAN IP Managera (UDP 'connect' neodesílá žádná data). Dříve volané z main.py, ale chybějící."""
    s = None
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))
        return s.getsockname()[0]
    except Exception:
        return "127.0.0.1"
    finally:
        if s:
            try:
                s.close()
            except Exception:
                pass


# Barevná témata (2.19.0-dev.2): název → barva horního pruhu stránky (lišta prohlížeče v telefonu, aplikace na ploše). Barvy
# témat jsou ve web/themes.js, okno Windows workeru má stejné názvy ve WIN_THEMES (worker.pyw).
UI_THEMES = {"dark": "#020617", "light": "#f3f6fa", "oled": "#000000", "graphite": "#181817", "contrast": "#000000"}


def ui_theme() -> str:
    """Barevné téma zvolené v Nastavení – pro web, přihlášení i okno Windows workeru."""
    t = (getattr(AppState, "ui_prefs", {}) or {}).get("theme")
    return t if t in UI_THEMES else "dark"


UI_PAGE_WIDTHS = ("normal", "wide", "full")       # šířka stránky: obsah nejvýš 1 600 px / 2 000 px / přes celé okno (2.20.0-dev.20)

# Nastavení webového rozhraní – ukládají se na Manager, aby byla stejná ve všech prohlížečích a na všech PC.
# Hodnota zde = výchozí stav po první instalaci.
UI_PREF_DEFAULTS = {
    "theme": "dark",              # barevné téma (UI_THEMES); prohlížeč si může vybrat vlastní (localStorage hb_theme)
    "page_width": "normal",        # šířka stránky (UI_PAGE_WIDTHS)
    "workers_placement": "auto",   # bubliny workerů: auto / header / sidebar / compact
    "sidebar_side": "right",
    "card_dest": True,             # karta úlohy: řádek s výstupním souborem
    "card_preset": True,           # karta úlohy: štítek presetu
    "card_tech": True,             # karta úlohy: technické parametry
    "enable_pagination": False,    # stránkování čekající fronty
    "show_eta": True,              # odhad času celé fronty
    "two_click": True,             # dvojklik pro Stop / Smazat
    "changelog_seen": "",          # poslední verze, jejíž historii změn uživatel otevřel
    "log_sources": [],             # Živé logy: vybrané zdroje (prázdné = vše)
    "queue_per_page": 50,          # Fronta: úloh na stránku (jen se zapnutým stránkováním)
    "history_per_page": 50,        # Dokončené + Hledání: položek na stránku
    "tips_seen": [],               # jednorázové tipy v záložkách, které už uživatel zavřel
    "logo_motion": "on",           # pohyb loga v hlavičce: on / events (jen při událostech) / off
    "help_detailed": False,        # Nastavení: u všech voleb celý popis místo krátkého s „?“ (2.16.0-dev.18)
    "set_advanced": False,         # Nastavení: ukazovat i rozšířené možnosti (2.17.0-dev.11)
}
UI_PER_PAGE_CHOICES = (25, 50, 100, 250, 10000)   # 10000 = „Vše“


def sanitize_ui_prefs(raw) -> dict:
    """Ponechá jen známé klíče se správným typem (bool / krátký text / seznam krátkých textů)."""
    out = {}
    if not isinstance(raw, dict):
        return out
    for k, dv in UI_PREF_DEFAULTS.items():
        if k not in raw:
            continue
        v = raw[k]
        if k in ("theme", "page_width"):
            if isinstance(v, str) and v in (UI_THEMES if k == "theme" else UI_PAGE_WIDTHS):
                out[k] = v
        elif isinstance(dv, bool):
            out[k] = bool(v)
        elif isinstance(dv, int):
            try:
                iv = int(v)
            except (TypeError, ValueError):
                continue
            if iv in UI_PER_PAGE_CHOICES:
                out[k] = iv
        elif isinstance(dv, list):
            if isinstance(v, list):
                out[k] = [str(x)[:120] for x in v[:64] if isinstance(x, (str, int, float))]
        else:
            out[k] = str(v if v is not None else "")[:200]
    return out


def get_effective_ui_prefs() -> dict:
    eff = copy.deepcopy(UI_PREF_DEFAULTS)
    eff.update(sanitize_ui_prefs(getattr(AppState, "ui_prefs", {}) or {}))
    return eff


CONFIG_KEYS = (
    "ui_lang", "onboarding_done", "maintenance_mode", "auto_clean_history", "convert_ass_to_srt", "ass_srt_mode", "burn_in_subs", "dts_hd_mode", "auto_clean_empty_subs",
    "auto_extract_forced_subs", "write_mkv_stats", "audio_gap_fill", "write_encoding_tags", "lpcm_passthru", "gpu_hw_decode", "qsv_low_power",
    "smart_premux", "ineffective_action", "ineffective_prefix", "ineffective_subfolder",
    "auto_update_binaries", "auto_update_cluster",
    "default_staging_mode", "default_power_mode", "default_use_local_temp",
    "default_prioritize_4k", "tune_new_workers", "smart_queue", "smart_queue_flow", "smart_queue_4k_h", "min_free_output_gb", "nas_low_pct", "continue_encoding_on_disk_full", "hand_over",
    "telemetry_source", "worker_cpu_source", "worker_ram_source", "ram_format",
    "binary_generation",
    "win_default_inputs_dir", "win_default_outputs_dir", "smb_username", "smb_password",
    "linux_default_inputs_dir", "linux_default_outputs_dir", "linux_default_temp_dir",
    "prep_scan_parallel", "prep_default_preset", "prep_interlace_auto",
    "prep_add_1080p", "prep_auto_clean", "prep_auto_clean_days", "prep_short_s", "prep_bonus_preset", "prep_bonus_check",
    "prep_scan_where", "prep_film_folder", "prep_folder_tpl", "prep_frames_cache_mb", "prep_series_extras",
    "prep_episode_tpl", "prep_series_year", "prep_deint_filter", "prep_deint_preset", "prep_comb_detect", "prep_ed_close",
    "prep_grain", "prep_roles"
)
# Slovníková nastavení (2.16.0-dev.4) – mimo CONFIG_KEYS (ty umí jen čísla, texty a ano/ne)
CONFIG_DICT_KEYS = ("prep_track_rules", "prep_naming", "prep_series_presets", "prep_preset_table", "prep_year_rules", "prep_grain_rules",
                    "prep_preset_favs", "prep_series_ok", "prep_group_opts", "prep_preset_opts", "smart_queue_cmp")


def sanitize_series_ok(d) -> dict:
    """Potvrzení sérií (2.16.0-dev.15): {klíč seriálu: {"*" nebo číslo série: {"all": bool, "langs": [kódy jazyků]}}}."""
    out = {}
    if not isinstance(d, dict):
        return out
    for k, v in list(d.items())[:500]:
        ks = str(k or "").strip().lower()[:200]
        if not ks or not isinstance(v, dict):
            continue
        m = {}
        for sk, e in list(v.items())[:100]:
            sk = str(sk)
            if not (sk == "*" or sk.isdigit()) or not isinstance(e, dict):
                continue
            langs = sorted({str(x).lower()[:8] for x in (e.get("langs") or []) if re.match(r"^[a-z]{2,3}$", str(x).lower())})[:20]
            if e.get("all") or langs:
                m[sk] = {"all": bool(e.get("all")), "langs": langs}
        if m:
            out[ks] = m
    return out


def sanitize_series_presets(d) -> dict:
    """{klíč seriálu: {"*" nebo číslo série: klíč presetu}} – nejvýš 500 seriálů, klíče presetů jako u výchozího presetu."""
    out = {}
    if not isinstance(d, dict):
        return out
    for k, v in list(d.items())[:500]:
        ks = str(k or "").strip().lower()[:200]
        if not ks or not isinstance(v, dict):
            continue
        m = {}
        for sk, pk in list(v.items())[:100]:
            sk = str(sk)
            if (sk == "*" or sk.isdigit()) and isinstance(pk, str) and (re.match(r"^(hbc|hb|user):.{1,190}$", pk) or pk == "auto" and sk != "*"):       # auto = série na doporučeném
                m[sk] = pk
        if m:
            out[ks] = m
    return out


def sanitize_prep_settings():
    """Ověří slovníková a výčtová nastavení Nových úloh (po načtení i po uložení z webu)."""
    import prep_rules as _pr
    AppState.prep_track_rules = _pr.sanitize_track_rules(AppState.prep_track_rules)
    AppState.prep_naming = _pr.sanitize_naming(AppState.prep_naming)
    AppState.prep_series_presets = sanitize_series_presets(AppState.prep_series_presets)
    AppState.prep_series_ok = sanitize_series_ok(AppState.prep_series_ok)
    AppState.prep_group_opts = _pr.sanitize_group_opts(getattr(AppState, "prep_group_opts", {}))
    AppState.prep_preset_opts = _pr.sanitize_preset_opts(getattr(AppState, "prep_preset_opts", {}))
    if getattr(AppState, "prep_ed_close", "ask") not in ("ask", "keep", "discard"):
        AppState.prep_ed_close = "ask"
    AppState.prep_preset_table = _pr.preset_table_store(AppState.prep_preset_table)
    AppState.prep_year_rules = _pr.year_rules_store(AppState.prep_year_rules)
    AppState.prep_grain = bool(AppState.prep_grain)
    AppState.prep_grain_rules = _pr.grain_rules_store(AppState.prep_grain_rules)
    if AppState.prep_add_1080p not in ("never", "always"):
        AppState.prep_add_1080p = "never"
    AppState.prep_auto_clean = bool(AppState.prep_auto_clean)
    AppState.prep_auto_clean_days = clamp_num(AppState.prep_auto_clean_days, 1, 365, 7, as_int=True)
    AppState.prep_short_s = clamp_num(AppState.prep_short_s, 10, 1200, 120, as_int=True)
    bp = str(AppState.prep_bonus_preset or "digital")
    if bp not in ("digital", "film") and not re.match(r"^(hbc|hb|user):.{1,190}$", bp):
        bp = "digital"
    AppState.prep_bonus_preset = bp
    if AppState.prep_bonus_check not in ("off", "all"):
        AppState.prep_bonus_check = "off"
    if AppState.prep_scan_where not in ("auto", "fallback", "workers", "manager"):
        AppState.prep_scan_where = "auto"
    if AppState.prep_film_folder not in ("bonus", "always"):
        AppState.prep_film_folder = "bonus"
    AppState.prep_folder_tpl = _pr.sanitize_folder_template(AppState.prep_folder_tpl)
    AppState.prep_frames_cache_mb = clamp_num(AppState.prep_frames_cache_mb, 100, 20000, 500, as_int=True)
    if AppState.prep_series_extras not in ("folder", "season0"):
        AppState.prep_series_extras = "folder"
    AppState.prep_episode_tpl = _pr.sanitize_episode_template(AppState.prep_episode_tpl)
    AppState.prep_series_year = bool(AppState.prep_series_year)
    di = _pr.sanitize_deint({"filter": AppState.prep_deint_filter, "preset": AppState.prep_deint_preset,
                             "comb": AppState.prep_comb_detect})
    AppState.prep_deint_filter, AppState.prep_deint_preset, AppState.prep_comb_detect = di["filter"], di["preset"], di["comb"]
    AppState.prep_preset_favs = sanitize_preset_favs(AppState.prep_preset_favs)


def sanitize_preset_favs(d) -> dict:
    """Oblíbené presety (2.16.0-dev.11): {klíč presetu: 1}, nejvýš 300, klíče jako u výchozího presetu."""
    out = {}
    if not isinstance(d, dict):
        return out
    for k, v in list(d.items())[:300]:
        if v and isinstance(k, str) and len(k) <= 200 and re.match(r"^(hbc|hb|user):.{1,190}$", k):
            out[k] = 1
    return out

PERSISTENT_CONFIG_FILE = os.path.join(DATA_DIR, "manager_config.json")
config_file_lock = threading.Lock()


def preload_ui_lang():
    """Jen jazyk z manager_config.json – ještě před převodem databáze (2.15). Řádky logu při prvním startu po
    aktualizaci (záloha databáze, převod tabulky úloh) se jinak psaly anglicky, protože jazyk se načítal až po nich."""
    if not os.path.isfile(PERSISTENT_CONFIG_FILE):
        return
    try:
        with open(PERSISTENT_CONFIG_FILE, 'r', encoding='utf-8-sig') as f:
            cfg = safe_json_loads(f.read(), default=None)
    except Exception:
        return
    if isinstance(cfg, dict) and cfg.get("ui_lang") in ("en", "cs"):
        AppState.ui_lang = cfg["ui_lang"]


def load_manager_config():
    # Nastavení je v datové složce (HB_DATA_DIR / /data).
    cand = PERSISTENT_CONFIG_FILE
    if not os.path.isfile(cand):
        return
    try:
        with open(cand, 'r', encoding='utf-8-sig') as f:
            cfg = safe_json_loads(f.read(), default=None)
        if not isinstance(cfg, dict):
            return
        for k in CONFIG_KEYS:
            if k in cfg and cfg[k] is not None:
                def_v = getattr(AppState, k)
                if isinstance(def_v, bool):
                    setattr(AppState, k, bool(cfg[k]))
                elif isinstance(def_v, float):
                    setattr(AppState, k, clamp_num(cfg[k], 0.0, 1e9, def_v))
                elif isinstance(def_v, int):
                    setattr(AppState, k, clamp_num(cfg[k], 0, 10**9, def_v, as_int=True))
                elif k.endswith("_dir"):
                    setattr(AppState, k, sanitize_path(cfg[k]))
                else:
                    setattr(AppState, k, sanitize_display_name(cfg[k], str(def_v)))
        if isinstance(cfg.get("worker_policies"), dict):
            AppState.worker_policies_backup = dict(cfg["worker_policies"])
        if isinstance(cfg.get("ui_prefs"), dict):
            AppState.ui_prefs = sanitize_ui_prefs(cfg["ui_prefs"])
        if isinstance(cfg.get("worker_windows_settings"), dict):
            AppState.worker_windows_settings = dict(cfg["worker_windows_settings"])
        if isinstance(cfg.get("pending_worker_windows_settings"), dict):
            AppState.pending_worker_windows_settings = dict(cfg["pending_worker_windows_settings"])
        AppState.analytics_seeded = bool(cfg.get("analytics_seeded", False))
        if AppState.ui_lang not in ("en", "cs"):
            AppState.ui_lang = "en"
        if AppState.ass_srt_mode not in VALID_ASS_SRT_MODES:
            AppState.ass_srt_mode = "keep_both"
        if AppState.burn_in_subs not in VALID_BURN_IN_MODES:
            AppState.burn_in_subs = "respect"
        if AppState.dts_hd_mode not in VALID_DTS_HD_MODES:
            AppState.dts_hd_mode = "keep_both"
        if AppState.telemetry_source not in VALID_TELEMETRY_SOURCES:
            AppState.telemetry_source = "both"
        if AppState.worker_cpu_source not in VALID_TELEMETRY_SOURCES:
            AppState.worker_cpu_source = "both"
        if AppState.worker_ram_source not in VALID_TELEMETRY_SOURCES:
            AppState.worker_ram_source = "both"
        if AppState.ram_format not in VALID_RAM_FORMATS:
            AppState.ram_format = "gb_ratio"
        if AppState.default_power_mode not in VALID_POWER_MODES:
            AppState.default_power_mode = "AUTO"
        if AppState.smart_queue not in SMART_QUEUE_MODES:
            AppState.smart_queue = "plan"
        AppState.smart_queue_flow = bool(AppState.smart_queue_flow)
        AppState.smart_queue_4k_h = clamp_num(AppState.smart_queue_4k_h, 0, SMART_QUEUE_4K_MAX_H, 24, as_int=True)
        AppState.smart_queue_since = _eta_num(cfg.get("smart_queue_since"))
        if not isinstance(AppState.prep_default_preset, str) or len(AppState.prep_default_preset) > 200 or \
                not re.match(r"^(auto|manual|(hbc|hb|user):.+)$", AppState.prep_default_preset or ""):
            AppState.prep_default_preset = "auto"
        AppState.prep_interlace_auto = bool(AppState.prep_interlace_auto)
        if AppState.prep_scan_parallel not in (1, 2, 4):
            AppState.prep_scan_parallel = 2
        for k in CONFIG_DICT_KEYS:
            if isinstance(cfg.get(k), dict):
                setattr(AppState, k, cfg[k])
        sanitize_prep_settings()
    except Exception as e:
        logger.error(f"Config load error ({cand}): {e}")


def save_manager_config(db_session=None):
    if db_session is not None:
        try:
            wp_snap = {}
            for p in db_session.query(models.WorkerPolicy).all():
                if p.worker_name:
                    cap_s = str(p.capability or "all")
                    allow_4k_v = bool(getattr(p, "allow_4k", cap_s not in ("1080p", "sd", "720p"))) and (cap_s not in ("1080p", "sd", "720p"))
                    def_ms = default_slots_for_worker(p)
                    wp_snap[p.worker_name] = {
                        "is_enabled": bool(p.is_enabled),
                        "max_slots": clamp_num(p.max_slots, 1, 16, def_ms, as_int=True),
                        "capability": cap_s,
                        "allow_4k": allow_4k_v,
                        "staging_mode": str(getattr(p, "staging_mode", AppState.default_staging_mode) or AppState.default_staging_mode),
                        "power_mode": str(getattr(p, "power_mode", AppState.default_power_mode) or AppState.default_power_mode),
                        "custom_cores": parse_custom_cores_list(getattr(p, "custom_cores", "")),
                        "prioritize_4k": bool(p.prioritize_4k),
                        "use_local_temp": bool(p.use_local_temp),
                        "gpu_slots": worker_gpu_slots(p),
                        "gpu_slots_dev": parse_gpu_slots_dev(getattr(p, "gpu_slots_dev", None)),
                        "svc_help": worker_svc_help(p),
                        "svc_paused": bool(getattr(p, "svc_paused", False)),
                        "night_hours": parse_night_hours(getattr(p, "night_hours", "")),
                        "tune": str(getattr(p, "tune", "") or ""),
                    }
            AppState.worker_policies_backup = wp_snap
        except Exception:
            pass
    dbm.after_tx(_write_manager_config)        # soubor až po uvolnění databáze (2.18.0-dev.2)


def _write_manager_config():
    # Atomický zápis (tmp + fsync + os.replace) pod zámkem s právy 0600: payload se sestavuje
    # AŽ uvnitř config_file_lock, takže pomalejší vlákno nikdy nepřepíše novější nastavení.
    with config_file_lock:
        try:
            payload = {k: getattr(AppState, k) for k in CONFIG_KEYS}
            for k in CONFIG_DICT_KEYS:
                payload[k] = copy.deepcopy(getattr(AppState, k, {}) or {})
            payload["analytics_seeded"] = bool(getattr(AppState, "analytics_seeded", False))
            payload["smart_queue_since"] = AppState.smart_queue_since      # čas v s se do CONFIG_KEYS nevejde (hodnoty do 1e9)
            payload["worker_policies"] = dict(getattr(AppState, "worker_policies_backup", {}) or {})
            payload["ui_prefs"] = sanitize_ui_prefs(getattr(AppState, "ui_prefs", {}) or {})
            payload["worker_windows_settings"] = dict(getattr(AppState, "worker_windows_settings", {}) or {})
            payload["pending_worker_windows_settings"] = dict(getattr(AppState, "pending_worker_windows_settings", {}) or {})
            atomic_write_json(PERSISTENT_CONFIG_FILE, payload, mode=0o600, indent=2)
        except Exception as e:
            logger.error(f"Config save error: {e}")


# ==============================================================================
# 3B. ČISTÁ GHCR KONTEJNEROVÁ AKTUALIZACE (WATCHTOWER STYL, BEZ os.execv)
# ==============================================================================
# Fáze 1: Manager zjistí novou verzi přímo z veřejného GHCR (OCI label verze +
#         SHA256 digest), přes /var/run/docker.sock stáhne
#         ghcr.io/maseklab/hb-manager:latest a přetvoří vlastní kontejner.
# Fáze 2: Linux Workery (ghcr.io/maseklab/hb-worker:latest) se samy přetvoří ve
#         stavu Idle; Windows Workery si stáhnou klientské soubory z API Managera.
DOCKER_SOCK_PATH = dsu.DOCKER_SOCK_PATH
GHCR_CHECK_MIN_INTERVAL_S = 300       # lehký manifest dotaz na ghcr.io každých 5 minut

github_update_state = {
    "image": GHCR_MANAGER_REPO + ":latest",
    "channel": "latest",
    "remote_version": "",
    "remote_digest": "",
    "local_digest": "",
    "local_image_version": "",
    "update_available": False,
    "digest_update": False,
    "checked_at": 0,
    "last_error": "",
    "updating": False,
    "phase": "idle",
    # O1/O4: poslední neúspěšný pokus {to, kind, reason, until, count, log_tail}; automatika do „until“ čeká
    "failure": {},
    "docker_sock_available": dsu.docker_sock_available(),
    # Živý strukturovaný postup OTA (pro Web UI): krok 1/4–4/4, procenta, detail a uběhlý čas.
    "progress": {
        "phase": "", "step": 0, "total_steps": 4, "percent": 0.0, "detail": "",
        "elapsed_sec": 0, "started_at": 0, "layers_done": 0, "layers_total": 0,
        "mb_done": 0.0, "mb_total": 0.0, "target_version": "",
    },
}
ghcr_update_lock = threading.Lock()
OTA_TOTAL_STEPS = 4


def _set_ota_progress(step: int, percent: float, info: dict = None):
    """Uloží strukturovaný postup OTA aktualizace (volá se z vlákna self-update)."""
    info = info or {}
    pr = github_update_state.setdefault("progress", {})
    step = max(0, min(OTA_TOTAL_STEPS, int(step)))
    prev_step = int(pr.get("step") or 0)
    prev_pct = float(pr.get("percent") or 0.0)
    pr["step"] = max(step, prev_step) if step else 0
    pr["total_steps"] = OTA_TOTAL_STEPS
    # Procenta nikdy necouvají (monotónní progress bar), jen při resetu (step 0).
    pr["percent"] = round(max(prev_pct, float(percent)) if step else 0.0, 1)
    step = pr["step"]
    pr["phase"] = f"{step}/{OTA_TOTAL_STEPS} {T('ota_prog_step_' + str(step))}" if step else ""
    for k in ("layers_done", "layers_total", "mb_done", "mb_total"):
        if k in info:
            pr[k] = info[k]
    if info.get("detail"):
        pr["detail"] = str(info["detail"])
    elif step == 2 and int(pr.get("layers_total") or 0) > 0:
        pr["detail"] = T("ota_prog_layers_fmt", pr.get("layers_done", 0), pr.get("layers_total", 0),
                         f"{float(pr.get('mb_done') or 0):.0f}", f"{float(pr.get('mb_total') or 0):.0f}")
    elif step:
        pr["detail"] = T("ota_prog_detail_" + str(step))
    started = int(pr.get("started_at") or 0)
    pr["elapsed_sec"] = int(time.time() - started) if started else 0


def get_github_update_state_snapshot() -> dict:
    """Kopie stavu GHCR updateru s živě přepočítaným uběhlým časem OTA."""
    snap = dict(github_update_state)
    pr = dict(snap.get("progress") or {})
    started = int(pr.get("started_at") or 0)
    if snap.get("updating") and started:
        pr["elapsed_sec"] = int(time.time() - started)
    snap["progress"] = pr
    return snap


def _version_tuple(v_str: str):
    return dsu.version_tuple(v_str)


def check_ghcr_manager_update(force: bool = False) -> dict:
    st = github_update_state
    st["docker_sock_available"] = dsu.docker_sock_available()
    now_t = int(time.time())
    if not force and st.get("checked_at") and (now_t - int(st.get("checked_at") or 0)) < GHCR_CHECK_MIN_INTERVAL_S:
        return dict(st)
    ua = f"HB-Cluster-Manager/{MANAGER_VERSION}"
    try:
        mgr_image = get_manager_image()
        st["image"] = mgr_image
        st["channel"] = get_update_channel()
        loc_digests = []
        if st["docker_sock_available"]:
            try:
                loc = dsu.get_own_image_info(user_agent=ua)
                loc_digests = list(loc.get("repo_digests") or [])
                st["local_image_version"] = str(loc.get("version") or "")
            except Exception:
                loc_digests = []
        # HEAD na manifest (jen digest); GET až při skutečně novém buildu.
        remote = dsu.ghcr_fetch_remote_image_info(
            mgr_image, user_agent=ua,
            known_local={"digests": loc_digests, "version": st.get("local_image_version") or MANAGER_VERSION}
        )
        r_ver = str(remote.get("version") or "")
        r_dig = str(remote.get("digest") or "")
        newer = dsu.is_version_newer(r_ver, MANAGER_VERSION)
        same_ver = bool(r_ver) and _version_tuple(r_ver) == _version_tuple(MANAGER_VERSION)
        digest_upd = bool(same_ver and r_dig and loc_digests and r_dig not in loc_digests)
        # Pojistka vydání: novou verzi Manageru nabídnout (i automaticky spustit) až ve chvíli, kdy je na GHCR
        # i obraz Linux workeru stejné verze. Jinak by se Manager aktualizoval a Linux workery by čekaly
        # na obraz, který se třeba zasekl při sestavení (Windows workery berou soubory přímo z Manageru).
        worker_pending = False
        worker_remote_ver = ""
        if newer:
            try:
                w_remote = dsu.ghcr_fetch_remote_image_info(get_worker_image(), user_agent=ua)
                worker_remote_ver = str(w_remote.get("version") or "")
                worker_pending = not worker_remote_ver or _version_tuple(worker_remote_ver) < _version_tuple(r_ver)
            except Exception:
                worker_pending = True
        st.update({
            "remote_version": r_ver,
            "remote_digest": r_dig,
            "local_digest": loc_digests[0] if loc_digests else "",
            "update_available": bool((newer and not worker_pending) or digest_upd),
            "worker_image_pending": bool(worker_pending),
            "worker_remote_version": worker_remote_ver,
            "digest_update": digest_upd,
            "checked_at": now_t,
            "last_error": "",
        })
    except Exception as e:
        st["checked_at"] = now_t
        st["last_error"] = str(e)[:180]
    return dict(st)


# ------------------------------------------------------------------------------
# D2: ZÁLOHY DATABÁZE (SQLite backup API – bezpečná kopie i za běhu): denně, posledních 7, a před každou
# aktualizací Manageru, poslední 3. Složka data/backup; seznam a stažení v Nastavení → O aplikaci.
# Obnova jen ručně podle nápovědy (zastavit Manager, nahradit cluster.db).
# ------------------------------------------------------------------------------
BACKUP_DIR = os.path.join(DATA_DIR, "backup")
BACKUP_KEEP = {"daily": 7, "update": 3}
BACKUP_NAME_RE = re.compile(r"^cluster-(daily|update)-\d{8}-\d{6}\.db$")
DAILY_BACKUP_EVERY_S = 24 * 3600


def list_db_backups() -> list:
    out = []
    try:
        for fn in os.listdir(BACKUP_DIR):
            if BACKUP_NAME_RE.match(fn):
                st = os.stat(os.path.join(BACKUP_DIR, fn))
                out.append({"name": fn, "kind": fn.split("-")[1], "size": int(st.st_size), "created": int(st.st_mtime)})
    except Exception:
        pass
    out.sort(key=lambda b: b["created"], reverse=True)
    return out


def backup_database(kind: str = "daily", progress_fn=None) -> str:
    """Vytvoří zálohu databáze a smaže nejstarší nad limit. Vrací název souboru ("" = nepovedlo se).
    progress_fn(0..1) = průběh (záloha před aktualizací, 2.17.0-dev.3 – na vytíženém NASu trvala i 2 minuty)."""
    import sqlite3
    if kind not in BACKUP_KEEP:
        kind = "daily"
    try:
        from database import DB_PATH
        os.makedirs(BACKUP_DIR, exist_ok=True)
        try:
            os.chmod(BACKUP_DIR, 0o700)
        except Exception:
            pass
        fn = f"cluster-{kind}-{datetime.datetime.now().strftime('%Y%m%d-%H%M%S')}.db"
        dst = os.path.join(BACKUP_DIR, fn)
        src_c = sqlite3.connect(DB_PATH, timeout=30)
        try:
            dst_c = sqlite3.connect(dst + ".tmp")
            try:
                if progress_fn:
                    def _bk(status, remaining, total):
                        try:
                            progress_fn(1.0 - (remaining / total) if total else 1.0)
                        except Exception:
                            pass
                    src_c.backup(dst_c, pages=256, progress=_bk)
                else:
                    src_c.backup(dst_c)
            finally:
                dst_c.close()
        finally:
            src_c.close()
        os.replace(dst + ".tmp", dst)
        try:
            os.chmod(dst, 0o600)
        except Exception:
            pass
        same = [b for b in list_db_backups() if b["kind"] == kind]
        for old_b in same[BACKUP_KEEP[kind]:]:
            try:
                os.remove(os.path.join(BACKUP_DIR, old_b["name"]))
            except Exception:
                pass
        append_manager_log(T("mgr_db_backup_done", fn))
        return fn
    except Exception as e:
        logger.error(f"Database backup failed: {e}")
        append_manager_log(T("mgr_db_backup_failed", str(e)[:200]))
        return ""


def maybe_daily_backup():
    daily = [b for b in list_db_backups() if b["kind"] == "daily"]
    if not daily or time.time() - daily[0]["created"] >= DAILY_BACKUP_EVERY_S:
        backup_database("daily")


# ------------------------------------------------------------------------------
# O1 + O4: OVĚŘENÁ AKTUALIZACE MANAGERU A ČEKÁNÍ PO NEÚSPĚCHU
# ------------------------------------------------------------------------------
# Neúspěch (zkušební spuštění, stažení, pomocník): automatika zkusí další kolo kontroly (5 min),
# po druhém neúspěchu stejné verze až za 6 h. Vrácení nové verze pomocníkem (nenaběhla) = hned 6 h.
# Ruční „Aktualizovat“ v Nastavení čekání nerespektuje.
UPDATE_LONG_RETRY_S = dsu.UPDATE_RETRY_AFTER_ROLLBACK_S
_update_attempt_clear_at = {"ts": 0.0}


def _fmt_retry_time(ts: float) -> str:
    return time.strftime("%d.%m. %H:%M", time.localtime(float(ts or 0)))


def manager_update_blocked(remote_version: str = "") -> bool:
    """True, když automatická aktualizace na tuto verzi čeká po neúspěchu (O4)."""
    f = github_update_state.get("failure") or {}
    until = float(f.get("until") or 0)
    if until <= time.time():
        return False
    tgt = str(f.get("to") or "")
    return not tgt or not remote_version or dsu._same_version(tgt, remote_version)


def note_manager_update_failure(kind: str, target: str, reason: str, log_tail=None, rollback: bool = False) -> dict:
    st = github_update_state
    prev = st.get("failure") or {}
    tgt = str(target or st.get("remote_version") or "")
    count = int(prev.get("count") or 0) + 1 if dsu._same_version(prev.get("to"), tgt) else 1
    long_wait = rollback or count >= 2
    until = time.time() + (UPDATE_LONG_RETRY_S if long_wait else GHCR_CHECK_MIN_INTERVAL_S)
    st["failure"] = {"to": tgt, "kind": str(kind or "error"), "reason": str(reason or "")[:300], "count": count,
                     "until": int(until), "long": bool(long_wait), "log_tail": [str(x)[:300] for x in (log_tail or [])][-15:]}
    return st["failure"]


def evaluate_manager_update_attempt():
    """Po startu (O1): nová verze záznam o pokusu smaže až po 5 min běhu; stará verze po vrácení
    zapíše důvod a automatika další 6 h nic nezkouší."""
    cur_img = ""
    if dsu.docker_sock_available():
        try:
            cur_img = str(dsu.get_own_image_info(user_agent=f"HB-Cluster-Manager/{MANAGER_VERSION}").get("id") or "")
        except Exception:
            cur_img = ""
    state, rec, res = dsu.evaluate_update_attempt(DATA_DIR, MANAGER_VERSION, cur_img)
    if state == "updated":
        append_manager_log(T("mgr_update_done", rec.get("from") or "?", MANAGER_VERSION))
        _update_attempt_clear_at["ts"] = time.time() + dsu.UPDATE_ATTEMPT_KEEP_S
    elif state == "failed":
        until = int(rec.get("ts") or 0) + UPDATE_LONG_RETRY_S
        if until <= time.time():
            dsu.clear_update_attempt(DATA_DIR)
            return
        reason = str(res.get("reason") or "") or T("mgr_update_reason_unknown")
        st = github_update_state
        st["failure"] = {"to": str(rec.get("to") or ""), "kind": "rollback", "reason": reason[:300], "count": 2,
                         "until": until, "long": True, "log_tail": [str(x)[:300] for x in (res.get("log_tail") or [])][-15:]}
        append_manager_log(T("mgr_update_rolled_back", rec.get("to") or "?", reason, MANAGER_VERSION, _fmt_retry_time(until)))
        for ln in st["failure"]["log_tail"][-12:]:
            append_manager_log(f"[SELF-UPDATE]   | {ln}")
    elif state == "stale":
        dsu.clear_update_attempt(DATA_DIR)


def maintain_manager_update_attempt():
    """Volá maintenance_loop 1× za minutu."""
    ts = _update_attempt_clear_at["ts"]
    if ts and time.time() >= ts:
        _update_attempt_clear_at["ts"] = 0.0
        dsu.clear_update_attempt(DATA_DIR)
    f = github_update_state.get("failure") or {}
    if f.get("kind") == "rollback" and float(f.get("until") or 0) <= time.time():
        dsu.clear_update_attempt(DATA_DIR)


def manager_update_to() -> str:
    """Verze, na kterou se Manager právě aktualizuje ('' = neaktualizuje se). Posílá se workerům v každé odpovědi už od
    stahování (2.16.0-dev.26), takže o krátkém výpadku vědí předem a neukážou ho jako chybu."""
    st = github_update_state
    if not st.get("updating"):
        return ""
    v = str((st.get("progress") or {}).get("target_version") or st.get("remote_version") or "")
    return re.sub(r"[^0-9A-Za-z.+-]", "", v)[:40] or "?"


def perform_cluster_self_update(reason: str = "manual") -> dict:
    """Fáze 1: docker pull hb-manager:latest + recreate vlastního kontejneru (na pozadí)."""
    st = github_update_state
    st["docker_sock_available"] = dsu.docker_sock_available()
    if not st["docker_sock_available"]:
        return {"ok": False, "detail": T("mgr_update_requires_docker_sock")}
    with ghcr_update_lock:
        if st.get("updating"):
            return {"ok": True, "started": False, "already_running": True, "phase": st.get("phase")}
        if reason == "auto" and manager_update_blocked(st.get("remote_version") or ""):
            return {"ok": False, "detail": "blocked"}
        st["updating"] = True
        st["phase"] = "pulling"
        st["last_error"] = ""
        st["progress"] = {
            "phase": "", "step": 0, "total_steps": OTA_TOTAL_STEPS, "percent": 0.0, "detail": "",
            "elapsed_sec": 0, "started_at": int(time.time()), "layers_done": 0, "layers_total": 0,
            "mb_done": 0.0, "mb_total": 0.0, "target_version": str(st.get("remote_version") or ""),
        }
        _set_ota_progress(1, 1.0)

    def _run():
        ua = f"HB-Cluster-Manager/{MANAGER_VERSION}"
        target = str(st.get("remote_version") or "")
        try:
            # D2: záloha DB před každou aktualizací Manageru – na pozadí s průběhem (2.17.0-dev.3; dřív v požadavku
            # tlačítka, web na vytíženém NASu skoro 2 minuty nic neukázal)
            _set_ota_progress(1, 1.0, {"detail": T("ota_prog_backup", 0)})
            backup_database("update", progress_fn=lambda f: _set_ota_progress(1, 1.0 + 4.0 * f, {"detail": T("ota_prog_backup", int(f * 100))}))
            mgr_image = get_manager_image()
            append_manager_log(T("mgr_ghcr_pull_started", mgr_image, reason))
            res = dsu.trigger_self_recreate(
                mgr_image, log_fn=append_manager_log, user_agent=ua, stop_timeout=30,
                progress_fn=_set_ota_progress,
                selftest_cmd=["python", os.path.join(APP_BASE_DIR, "main.py"), "--selftest"],
                attempt_dir=DATA_DIR, current_version=MANAGER_VERSION, verify_role="manager",
            )
            if res.get("ok"):
                st["phase"] = "recreating"
                _set_ota_progress(4, 95.0)
                append_manager_log(T("mgr_ghcr_recreating", res.get("version") or "?"))
                # Pomocník Manager do pár sekund zastaví. Když se do 3 min nic nestane, pokus se nepovedl.
                time.sleep(180)
                dsu.clear_update_attempt(DATA_DIR)
                f = note_manager_update_failure("helper", res.get("version") or target, T("mgr_update_helper_no_effect"))
                st["phase"] = "error"
                st["last_error"] = T("mgr_update_helper_no_effect")
                append_manager_log(f"[SELF-UPDATE] {st['last_error']} {T('mgr_update_next_try', _fmt_retry_time(f['until']))}")
            else:
                rsn = str(res.get("reason") or "error")
                st["phase"] = "unchanged" if rsn == "image_unchanged" else "error"
                if rsn == "image_unchanged":
                    st["last_error"] = T("mgr_ghcr_image_unchanged")
                    note_manager_update_failure(rsn, target, st["last_error"])
                    append_manager_log(f"[SELF-UPDATE] {st['last_error']}")
                elif rsn == "selftest_failed":
                    st["last_error"] = T("mgr_update_selftest_failed", res.get("version") or target, res.get("detail") or "?")
                    f = note_manager_update_failure(rsn, res.get("version") or target, res.get("detail") or "", res.get("log_tail"))
                    append_manager_log(f"[SELF-UPDATE] {st['last_error']} {T('mgr_update_next_try', _fmt_retry_time(f['until']))}")
                    for ln in f["log_tail"][-12:]:
                        append_manager_log(f"[SELF-UPDATE]   | {ln}")
                else:
                    st["last_error"] = f"{rsn}: {res.get('detail') or ''}".strip(": ")
                    note_manager_update_failure(rsn, target, st["last_error"])
                    append_manager_log(f"[SELF-UPDATE] {st['last_error']}")
        except Exception as e:
            st["phase"] = "error"
            st["last_error"] = str(e)[:180]
            note_manager_update_failure("error", target, st["last_error"])
            append_manager_log(f"[SELF-UPDATE] Error: {e}")
        st["updating"] = False
        st["progress"] = dict(st.get("progress") or {}, step=0, percent=0.0, phase="", detail="")

    threading.Thread(target=_run, name="hb-ghcr-self-update", daemon=True).start()
    return {"ok": True, "started": True, "phase": "pulling"}


# ==============================================================================
# 4. ATOMICKÝ KOORDINÁTOR MÍSTA NA VÝSTUPNÍM DISKU (STORAGE GUARD)
# ==============================================================================
upload_reservation_lock = threading.Lock()
active_upload_reservations = {}
UPLOAD_RESERVATION_TTL_S = 180.0


def _upload_reservation_stale(job_id, r: dict, now_t: float) -> bool:
    """S3 (2.16.0-dev.16, AUD-1.7): rezervace místa pro výsledek platí, dokud úloha žije – nahrávání přes HTTP relay
    i kopírování do sdílené složky obnovují job_heartbeats (každý blok dat / každé hlášení průběhu). Dřív rezervace
    vypršela 180 s od přidělení i uprostřed nahrávání velkého 4K a Storage Guard pustil další nahrávání na plný disk.
    Worker, který zmizel, rezervaci uvolní po 180 s bez známky života."""
    return (now_t - max(float(r.get("ts") or 0), float(job_heartbeats.get(job_id, 0) or 0))) > UPLOAD_RESERVATION_TTL_S
manual_upload_release_ids = set()
held_sync_lock = threading.Lock()
worker_reported_held_jobs = {}   # worker_name -> (ts, set[int])
orphaned_disk_missing_since = {} # job_id -> first_missing_ts
disk_hold_entered_ts = {}        # job_id -> ts when WAITING_DISK was entered
hand_moves = {}                  # úloha → {"to": komu, "pct": kolik} – hotový film se právě předává (handover.py, nahrazuje se celé)


class StorageProbe:
    """Složky Inputs a Outputs na NASu (2.17.0-dev.3): existence, zápis, volné místo a jestli disk vůbec odpovídá – zjišťuje
    vlákno na pozadí každých PERIOD_S, web (stav, Příprava) jen čte poslední výsledek. Dřív se to zjišťovalo přímo v dotazu
    webu: když disk NASu visel (22. 12. 2026, plný svazek btrfs), visel i stav a web zůstal prázdný.
    Každé čtení běží ve vlastním vlákně; trvá-li déle než SLOW_S, je složka „neodpovídá“ (od kdy) a další čtení té složky
    se nespustí, dokud to visící nedoběhne (vlákna se nehromadí)."""
    PERIOD_S = 10.0
    SLOW_S = 8.0

    def __init__(self):
        self.lock = threading.Lock()
        self.res = {}           # "inputs" / "outputs" → {ts, exists, writable, total, free, dev}
        self.running = {}       # "inputs" / "outputs" → začátek běžícího čtení
        self._th = None

    def dirs(self) -> dict:
        return {"inputs": get_manager_inputs_dir(), "outputs": get_manager_outputs_dir()}

    @staticmethod
    def _read(path: str, want_write: bool) -> dict:
        r = {"ts": time.time(), "exists": False, "writable": False, "total": 0, "free": 0, "dev": None}
        try:
            st = os.stat(path)
            r["exists"] = os.path.isdir(path)
            r["dev"] = int(st.st_dev)
            r["writable"] = bool(want_write and os.access(path, os.W_OK))
            u = shutil.disk_usage(path)
            r["total"], r["free"] = int(u.total), int(u.free)
        except Exception:
            pass
        return r

    def _probe_one(self, key: str, path: str):
        try:
            r = self._read(path, key == "outputs")
            with self.lock:
                self.res[key] = r
        finally:
            with self.lock:
                self.running.pop(key, None)

    def probe(self, wait_s: float = 0.0):
        ths = []
        for key, path in self.dirs().items():
            with self.lock:
                if key in self.running:
                    continue                  # předchozí čtení ještě visí
                self.running[key] = time.time()
            th = threading.Thread(target=self._probe_one, args=(key, path), name=f"hb-storage-{key}", daemon=True)
            th.start()
            ths.append(th)
        end = time.time() + wait_s
        for th in ths:
            th.join(max(0.0, end - time.time()))

    def _loop(self):
        while True:
            try:
                self.probe(0)
            except Exception:
                pass
            time.sleep(self.PERIOD_S)

    def start(self):
        self.probe(5.0)                       # první výsledek hned (stav po startu nemá ukázat „není připojeno“)
        if self._th is None or not self._th.is_alive():
            self._th = threading.Thread(target=self._loop, name="hb-storage-probe", daemon=True)
            self._th.start()

    def get(self, key: str) -> dict:
        with self.lock:
            r = dict(self.res.get(key) or {})
            since = self.running.get(key)
        if not r:                             # ještě nic (testy bez startu Manageru): přečíst hned
            r = self._read(self.dirs()[key], key == "outputs")
            with self.lock:
                self.res.setdefault(key, r)
        r["stalled_since"] = int(since) if since and time.time() - since > self.SLOW_S else 0
        return r


STORAGE = StorageProbe()


class DbWatch:
    """Proč se čeká na databázi (2.18.0-dev.1): nestíhá disk s daty Manageru, nebo databázi drží něco v Manageru?
    1) Zkouška disku: malý soubor v /data přepsat a nechat potvrdit (fsync) – totéž, na co čeká databáze. Vlastní vlákno, takže
       zaseklý disk nic dalšího nezdrží; dokud zkouška visí, další nezačne. Běží jen, když se do databáze zapisuje (ať se
       disky nečinného NASu mohou uspat).
    2) Hlídání transakcí (database.TxRecord): dlouhé držení zámku = jeden řádek do logu s tím, kdo a čím ho držel; když
       drží dál, i místo v kódu, kde vlákno právě stojí."""
    TICK_S = 1.0
    PROBE_EVERY_S = 10.0
    PROBE_IDLE_S = 60.0          # tak dlouho po posledním zápisu do databáze se disk ještě zkouší
    SLOW_S = 5.0                 # od kdy je zápis pomalý nebo držení zámku dlouhé
    STUCK_S = 20.0               # od kdy se vypíše místo v kódu (dřív než ostatním po 30 s vyprší čekání)
    LOG_EVERY_S = 60.0

    def __init__(self):
        self.lock = threading.Lock()
        self.path = os.path.join(DATA_DIR, ".hb_disk_probe")
        self.probe_since = 0.0           # od kdy běží zkouška (monotonic, 0 = neběží)
        self.probe_s = 0.0               # jak dlouho trvala poslední
        self.probe_end = 0.0
        self.last_write = 0.0
        self._logged = {}                # druh řádku → (čas posledního, kolik jich mezitím bylo vynecháno)
        self._stuck_told = None
        self._th = None
        self.swap_mb = 0.0               # kolik paměti Manageru NAS odložil do swapu
        self._faults = deque(maxlen=16)  # (čas, počet čtení paměti z disku od startu) za posledních ~15 s

    # ---- swap (2.18.0-dev.2): NAS odložil paměť Manageru na disk. Každý krok pak čeká, než se kousek paměti načte zpátky –
    # i ten, který zrovna drží databázi; samotný disk s daty přitom může být v pořádku (záseky 27.–29. 12. 2026).
    SWAP_MIN_MB = 20.0
    SWAP_FAULTS_S = 2.0

    @staticmethod
    def _read_swap() -> tuple:
        """(MB ve swapu, počet stránek paměti načtených z disku od startu); mimo Linux (0, 0)."""
        try:
            with open("/proc/self/status", encoding="ascii", errors="replace") as f:
                kb = next((int(x.split()[1]) for x in f if x.startswith("VmSwap:")), 0)
            with open("/proc/self/stat", encoding="ascii", errors="replace") as f:
                return kb / 1024.0, int(f.read().rsplit(")", 1)[1].split()[9])
        except (OSError, ValueError, IndexError):
            return 0.0, 0

    def note_swap(self):
        mb, faults = self._read_swap()
        with self.lock:
            self.swap_mb = mb
            self._faults.append((time.monotonic(), faults))

    def swapping(self) -> float:
        """Kolik MB je odložených, když se z nich právě čte; jinak 0."""
        with self.lock:
            if self.swap_mb < self.SWAP_MIN_MB or len(self._faults) < 2:
                return 0.0
            (t0, f0), (t1, f1) = self._faults[0], self._faults[-1]
            return self.swap_mb if t1 > t0 and (f1 - f0) / (t1 - t0) >= self.SWAP_FAULTS_S else 0.0

    # ---- zkouška disku
    def _probe(self):
        t0 = self.probe_since
        ok = False
        try:
            fd = os.open(self.path, os.O_RDWR | os.O_CREAT, 0o600)
            try:
                os.pwrite(fd, os.urandom(512), 0) if hasattr(os, "pwrite") else os.write(fd, os.urandom(512))
                os.fsync(fd)
                ok = True
            finally:
                os.close(fd)
        except OSError:
            pass                         # plný nebo odpojený svazek hlásí jiná místa; tady jde jen o rychlost
        now = time.monotonic()
        with self.lock:
            self.probe_s, self.probe_end, self.probe_since = (now - t0 if ok else 0.0), now, 0.0
        if ok and now - t0 >= self.SLOW_S:
            self._log("disk", T("mgr_disk_was_slow", self._sec(now - t0)))

    def disk_wait(self) -> float:
        """Kolik sekund trvá právě běžící zkušební zápis, nebo trval ten poslední (ne starší než 30 s)."""
        now = time.monotonic()
        with self.lock:
            run = now - self.probe_since if self.probe_since else 0.0
            return max(run, self.probe_s if now - self.probe_end < 30 else 0.0)

    def disk_known(self) -> bool:
        with self.lock:
            return bool(self.probe_since) or (bool(self.probe_end) and time.monotonic() - self.probe_end < 30)

    def stalled_since(self) -> int:
        with self.lock:
            run = time.monotonic() - self.probe_since if self.probe_since else 0.0
        return int(time.time() - run) if run > StorageProbe.SLOW_S else 0

    # ---- transakce
    @staticmethod
    def _sec(v: float) -> str:
        return f"{v:.0f}" if v >= 1 else "<1"

    @staticmethod
    def who_text(name: str) -> str:
        return T("db_who_" + str(name).lstrip("_"), default=str(name))

    def _log(self, kind: str, msg: str):
        """Jeden řádek svého druhu za minutu; kolik jich bylo vynecháno, řekne další."""
        now = time.monotonic()
        with self.lock:
            last, skipped = self._logged.get(kind, (None, 0))
            if last is not None and now - last < self.LOG_EVERY_S:
                self._logged[kind] = (last, skipped + 1)
                return
            self._logged[kind] = (now, 0)
        append_manager_log(msg + (" " + T("mgr_db_more", skipped) if skipped else ""))

    def tx_done(self, r):
        if r.changed:
            self.last_write = time.monotonic()
        held = r.work_s + r.commit_s
        if held < self.SLOW_S:
            return
        disk = self.disk_wait()
        self._log("held", T("mgr_db_held", self._sec(held), self.who_text(r.who), self._sec(r.work_s), self._sec(r.commit_s),
                            self._disk_text(disk)))

    def _disk_text(self, disk: float) -> str:
        sw = self.swapping()
        if sw:
            return T("mgr_db_swap", self._sec(sw))
        if disk >= self.SLOW_S:
            return T("mgr_db_disk_slow", self._sec(disk))
        return T("mgr_db_disk_ok") if self.disk_known() else T("mgr_db_disk_unknown")

    def cause(self) -> str:
        """Věta do logu: na co databáze právě čeká."""
        disk, sw = self.disk_wait(), self.swapping()
        if sw:
            return T("mgr_db_cause_swap", self._sec(sw))
        if disk >= self.SLOW_S:
            return T("mgr_db_cause_disk", self._sec(disk))
        now = time.monotonic()
        for r in dbm.active_transactions()[:1]:
            commit_since = r.commit_since
            if commit_since and now - commit_since >= self.SLOW_S:
                return T("mgr_db_cause_commit", self._sec(now - commit_since), self.who_text(r.who))
            if now - r.since >= self.SLOW_S:
                return T("mgr_db_cause_holder", self._sec(now - r.since), self.who_text(r.who), self._disk_text(disk))
        return T("mgr_db_cause_unknown")

    @staticmethod
    def where(thread_id: int, depth: int = 5) -> str:
        """Kde vlákno právě stojí: poslední volání v Manageru (soubor:řádek funkce), nejvnitřnější první."""
        f = sys._current_frames().get(thread_id)
        out = []
        while f is not None and len(out) < depth:
            fn = os.path.abspath(f.f_code.co_filename)
            if os.path.dirname(fn) == APP_BASE_DIR or not out:
                out.append(f"{os.path.basename(fn)}:{f.f_lineno} {f.f_code.co_name}")
            f = f.f_back
        return " < ".join(out) or "?"

    def tick(self):
        self.note_swap()
        now = time.monotonic()
        txs = dbm.active_transactions()
        r = txs[0] if txs else None
        busy = r is not None and now - r.since > 3
        with self.lock:
            due = not self.probe_since and now - self.probe_end >= (self.TICK_S if busy else self.PROBE_EVERY_S)
            if due and (busy or (self.last_write and now - self.last_write < self.PROBE_IDLE_S)):
                self.probe_since = now
            else:
                due = False
        if due:
            threading.Thread(target=self._probe, name="hb-disk-probe", daemon=True).start()
        if r is not None and now - r.since >= self.STUCK_S and self._stuck_told is not r:
            self._stuck_told = r
            self._log("stuck", self.cause() + " " + T("mgr_db_where", self.where(r.thread_id)))

    def _loop(self):
        while True:
            try:
                self.tick()
            except Exception as e:
                logger.debug(f"db watch: {e}")
            time.sleep(self.TICK_S)

    def start(self):
        dbm._tx_done_cb[0] = self.tx_done
        if self._th is None or not self._th.is_alive():
            self._th = threading.Thread(target=self._loop, name="hb-db-watch", daemon=True)
            self._th.start()


DB_WATCH = DbWatch()


def nas_volumes_view() -> list:
    """Svazky s Inputs a Outputs pro web: místo a jestli odpovídají. Leží-li obě složky na tomtéž svazku, je jeden řádek.
    low = zbývá méně než Nastavení nas_low_pct (0 = nehlídat)."""
    pct_lim = float(getattr(AppState, "nas_low_pct", 2.0) or 0)
    out, seen = [], {}
    for key in ("inputs", "outputs"):
        r = STORAGE.get(key)
        tot, free = int(r.get("total") or 0), int(r.get("free") or 0)
        dev = r.get("dev")
        if dev is not None and dev in seen and tot and seen[dev]["total_gb"] == round(tot / 1024 ** 3, 1):
            seen[dev]["dirs"].append(key)
            seen[dev]["stalled_since"] = max(seen[dev]["stalled_since"], int(r.get("stalled_since") or 0))
            continue
        pct = round(free * 100.0 / tot, 2) if tot else None
        v = {"dirs": [key], "total_gb": round(tot / 1024 ** 3, 1), "free_gb": round(free / 1024 ** 3, 1), "free_pct": pct,
             "low": bool(pct_lim > 0 and pct is not None and pct < pct_lim), "stalled_since": int(r.get("stalled_since") or 0),
             "exists": bool(r.get("exists"))}
        out.append(v)
        if dev is not None:
            seen[dev] = v
    return out


def nas_stall_view() -> dict:
    """Nestíhá disk? Nejstarší z: čtení Inputs / Outputs, zkušební zápis a zápis logu do /data, uložení klíčů workerů a přihlášení.
    {"since": čas, "where": inputs | outputs | data} nebo {}."""
    cands = []
    for key in ("inputs", "outputs"):
        st_ = STORAGE.get(key).get("stalled_since")
        if st_:
            cands.append((st_, key))
    pr = DB_WATCH.stalled_since()          # 2.18.0-dev.1: zápis potvrzený diskem, na který čeká i databáze
    if pr:
        cands.append((pr, "data"))
    lw = LOG_WRITER.stall()
    if lw:
        cands.append((lw["since"], "data"))
    try:
        import security as _sec
        b = float(_sec.SAVER.busy_since or 0)
        if b and time.time() - b > LogFileWriter.STALL_S:
            cands.append((int(b), "data"))
    except Exception:
        pass
    if not cands:
        return {}
    since, where = min(cands)
    return {"since": int(since), "where": where}


def get_output_storage_telemetry() -> dict:
    r = STORAGE.get("outputs")             # 2.17.0-dev.3: z hlídání na pozadí, dotaz webu na disk nesahá
    free_b, total_b = int(r.get("free") or 0), int(r.get("total") or 0)

    now_t = time.time()
    with upload_reservation_lock:
        for jid in [jid for jid, r in active_upload_reservations.items() if _upload_reservation_stale(jid, r, now_t)]:
            active_upload_reservations.pop(jid, None)
        reserved_b = sum(r["bytes"] for r in active_upload_reservations.values())
        active_uploads_cnt = len(active_upload_reservations)

    min_res_b = int(AppState.min_free_output_gb * (1024**3))
    eff_free_b = max(0, free_b - reserved_b)
    return {
        "free_gb": round(free_b / (1024**3), 1),
        "total_gb": round(total_b / (1024**3), 1),
        "reserved_gb": round(reserved_b / (1024**3), 2),
        "effective_free_gb": round(eff_free_b / (1024**3), 1),
        "min_free_gb": round(AppState.min_free_output_gb, 1),
        "active_uploads_count": active_uploads_cnt,
        "is_low_space": (free_b > 0 and eff_free_b < min_res_b),
    }


def outputs_free_bytes():
    """Volné místo v Outputs; None = nejde zjistit. Čte NAS – volat mimo zápisovou transakci."""
    try:
        return shutil.disk_usage(get_manager_outputs_dir())[2]
    except Exception:
        return None


def outputs_fit(size_bytes: int, free_b) -> bool:
    """Vešel by se film teď do Outputs? Bez rezervace. Neznámé volné místo (None) = ano, stejně jako u request_output_upload_slot."""
    if free_b is None:
        return True
    with upload_reservation_lock:
        res = sum(r["bytes"] for r in active_upload_reservations.values())
    return free_b - res >= int(size_bytes or 0) + int(AppState.min_free_output_gb * (1024 ** 3))


def request_output_upload_slot(job_id: int, worker_name: str, file_size_bytes: int, force_override: bool = False, free_b=-1) -> dict:
    """free_b = volné místo zjištěné předem (outputs_free_bytes); -1 = zjistit tady."""
    if free_b == -1:
        free_b = outputs_free_bytes()
    if free_b is None:
        return {"allowed": True, "free_gb": 999.0, "reason": ""}

    now_t = time.time()
    with upload_reservation_lock:
        for jid in [jid for jid, r in active_upload_reservations.items() if _upload_reservation_stale(jid, r, now_t)]:
            active_upload_reservations.pop(jid, None)

        manual_forced = force_override or (job_id in manual_upload_release_ids)
        other_reserved = sum(r["bytes"] for jid, r in active_upload_reservations.items() if jid != job_id)
        avail_b = max(0, free_b - other_reserved)
        min_res_b = int(512 * 1024 * 1024) if manual_forced else int(AppState.min_free_output_gb * (1024**3))
        needed_b = int(file_size_bytes or 0) + min_res_b

        if avail_b >= needed_b:
            active_upload_reservations[job_id] = {
                "worker_name": worker_name,
                "bytes": int(file_size_bytes or 0),
                "ts": now_t,
            }
            manual_upload_release_ids.discard(job_id)
            return {
                "allowed": True,
                "free_gb": round(free_b / (1024**3), 1),
                "effective_free_gb": round((avail_b - file_size_bytes) / (1024**3), 1),
                "reason": "",
            }

        active_upload_reservations.pop(job_id, None)      # na film místo není: rezervace z minulého pokusu nesmí blokovat ostatní (2.19.0-dev.7)
        missing_gb = max(0.1, (needed_b - avail_b) / (1024**3))
        reason_str = T("mgr_insufficient_space_outputs_gb", f'{free_b / 1024 ** 3:.1f}', f'{other_reserved / 1024 ** 3:.1f}', f'{file_size_bytes / 1024 ** 3:.1f}', f'{AppState.min_free_output_gb:.0f}', f'{missing_gb:.1f}')
        return {
            "allowed": False,
            "free_gb": round(free_b / (1024**3), 1),
            "missing_gb": round(missing_gb, 1),
            "reason": reason_str,
        }


def drop_output_reservation(job_id: int):
    """Film zůstává u workeru (Čeká na disk): místo, které měl v Outputs zamluvené, se hned uvolní ostatním. Ruční uvolnění uživatelem platí dál."""
    with upload_reservation_lock:
        active_upload_reservations.pop(job_id, None)


def release_output_upload_slot(job_id: int):
    with upload_reservation_lock:
        active_upload_reservations.pop(job_id, None)
        manual_upload_release_ids.discard(job_id)
    with held_sync_lock:
        disk_hold_entered_ts.pop(job_id, None)
        orphaned_disk_missing_since.pop(job_id, None)


# ==============================================================================
# 5. STAV WORKERŮ, BINÁREK A TELEMETRIE
# ==============================================================================
active_workers = {}

# Odhlášení workeru (2.16.0-dev.19): před vypnutím počítače, uspáním, ukončením programu nebo zastavením kontejneru pošle
# worker důvod (POST /api/workers/leaving). Manager jeho převody hned vrátí do fronty – dřív čekaly 5 minut na vypršení
# a počítal se jim neúspěšný pokus – a karta workeru ukáže důvod místo „Offline“. Hlášení, která po odhlášení ještě
# doběhnou (průběh, chyba HandBrake ukončeného Windows, dotaz na další úlohu), LEAVE_LATE_S nic nemění; nový start
# workeru i probuzení počítače (handshake) odhlášení zruší hned.
LEAVE_REASONS = ("quit", "shutdown", "logoff", "sleep", "stop", "uninstall")
LEAVE_LATE_S = 15.0
ERR_WORKER_LEFT = "ERR_WORKER_LEFT"            # úloha vrácená po odhlášení workeru; error_detail = "důvod|worker"
ERR_PAUSED_WORKER_GONE = "ERR_PAUSED_GONE"     # pozastavená úloha, jejíž worker zmizel bez odhlášení; error_detail = worker
ERR_NO_DV = "ERR_NO_DV"                        # film s Dolby Vision dostal worker, který ho neumí; error_detail = "profil|lib|worker"
ERR_HB_OLD = "ERR_HB_OLD"                      # úloha potřebuje HandBrake 1.12, worker má starší; error_detail = "co|verze|worker"
JOB_INFO_CODES = (ERR_WORKER_LEFT, ERR_PAUSED_WORKER_GONE, ERR_NO_DV, ERR_HB_OLD)   # vrácení do fronty, které není chyba převodu
worker_left = {}                               # worker → {"ts": čas, "reason": důvod}
left_jobs = OrderedDict()                      # id úlohy → {"worker", "ts", "paused", "frozen"} (do dalšího převzetí úlohy)
worker_left_lock = threading.Lock()

worker_versions = {}
worker_seen_ip = {}   # adresa, ze které worker naposledy přišel (jak ji vidí Manager); jen pro zobrazení
worker_macs = {}      # adresy síťových karet pro tlačítko Probudit (wake.py, 2.19.0-dev.4); webu se neposílají
worker_update_now = {}   # O4: „Aktualizovat teď“ – worker_name -> čas požadavku (doručí se 1× v ping / jobs/next)
WORKER_UPDATE_NOW_TTL_S = 900


def request_worker_update_now(w_name: str):
    if w_name:
        worker_update_now[w_name] = time.time()


def take_worker_update_now(w_name: str, version: str) -> bool:
    """Jednorázový příkaz „Aktualizovat teď“ pro worker; jen když opravdu potřebuje jinou verzi."""
    ts = worker_update_now.get(w_name)
    if not ts:
        return False
    if time.time() - ts > WORKER_UPDATE_NOW_TTL_S or not version or version == WORKER_VERSION:
        worker_update_now.pop(w_name, None)
        return False
    worker_update_now.pop(w_name, None)
    return True


worker_gpu_retest = {}   # „Otestovat znovu“ (test grafiky, 2.14) – worker_name -> čas požadavku (doručí se 1×)
WORKER_GPU_RETEST_TTL_S = 900


def request_worker_gpu_retest(w_name: str, clear_blocks: bool = True):
    """„Otestovat znovu“ (tlačítko: zruší i pozastavení kodérů) nebo automatický test po selhání HandBrake
    (clear_blocks=False – pozastavení skončí, až nový test kodér ověří, viz release_gpu_blocks_after_retest)."""
    if w_name:
        worker_gpu_retest[w_name] = time.time()
        if clear_blocks:
            clear_worker_gpu_blocks(w_name)


def take_worker_gpu_retest(w_name: str) -> bool:
    """Jednorázový příkaz „Otestovat grafiku znovu“ pro worker (v odpovědi ping / jobs/next)."""
    ts = worker_gpu_retest.pop(w_name, None) if w_name else None
    return bool(ts) and (time.time() - ts) <= WORKER_GPU_RETEST_TTL_S


worker_seen_ip_recent = {}   # worker → {adresa: kdy naposledy} – jen kvůli tichému střídání adres v logu
WORKER_IP_NOTE_QUIET_S = 86400    # 2.16.0-dev.2: 24 h (dřív 30 min – přes tunel se adresy NASu střídaly po hodině)


def record_worker_seen_ip(w_name: str, ip: str, now: float | None = None):
    """Uloží adresu workeru; při změně zapíše krátkou poznámku do logu Manageru (nic neblokuje).
    Poznámka jen u adresy, kterou worker posledních 24 h neměl: přes tunel (Cloudflare / WARP) Manager vidí
    adresu toho, kdo požadavek předal, a ta se může střídat (po sekundách i po hodinách) – to není změna workeru."""
    if not w_name or not ip:
        return
    now = time.time() if now is None else now
    old = worker_seen_ip.get(w_name)
    worker_seen_ip[w_name] = ip
    recent = worker_seen_ip_recent.setdefault(w_name, {})
    seen_before = recent.get(ip)
    recent[ip] = now
    if len(recent) > 8:
        for k in sorted(recent, key=recent.get)[:len(recent) - 8]:
            recent.pop(k, None)
    if old and old != ip and (seen_before is None or now - seen_before > WORKER_IP_NOTE_QUIET_S):
        try:
            logger.info(T('mgr_worker_ip_changed', w_name, ip, old))
        except Exception:
            pass
worker_telemetry = {}
worker_bench = {}                # krátký test rychlosti: worker → (rychlost pro odhady, jak moc se převody naráz brzdí) – worker_tune.py
worker_asm = {}                  # worker → "avx512", když mu podle testu převod H.265 na procesoru zrychlí (2.20.0-dev.9)
worker_bench_busy = set()        # workery, které na test čekají nebo ho dělají (zatím nedostanou novou úlohu)
worker_telemetry_history = {}
# Poslední známé údaje workerů pro kartu offline workeru (2.15.0-dev.21, tabulka worker_info): jméno → {"telemetry", "version", "ts"}
worker_last_info = {}
worker_last_info_lock = threading.Lock()
_worker_info_write_lock = threading.Lock()
_worker_info_saving = set()      # workery, jejichž údaje se právě ukládají na pozadí (2.15.0-dev.23)
worker_handshakes = {}
active_handshake_tokens = {}
handshake_lock = threading.Lock()
job_heartbeats = {}
job_assigned_time = {}
windows_settings_lock = threading.Lock()


def extract_unc_server_host(*paths) -> str:
    for raw_p in paths:
        p = str(raw_p or "").strip().replace("/", "\\")
        if p.startswith("\\\\"):
            pts = [x for x in p.lstrip("\\").split("\\") if x]
            if pts:
                return pts[0]
    return ""


def get_default_smb_server() -> str:
    return extract_unc_server_host(AppState.win_default_inputs_dir, AppState.win_default_outputs_dir)


SECRET_MASK = "********"   # zástupná hodnota hesla v odpovědích pro webové UI


def mask_secret(value) -> str:
    return SECRET_MASK if str(value or "") else ""


WIN_SLEEP_MODES = ("encoding", "always", "off")


def _clean_caps(raw: dict) -> dict:
    """Schopnosti PC hlášené workerem – jen známé klíče a krátké hodnoty."""
    out = {}
    for k in ("modern_standby", "s3", "has_battery", "on_ac", "can_elevate", "is_elevated"):
        if k in raw:
            out[k] = bool(raw.get(k))
    wt = str(raw.get("wake_timers") or "").strip().lower()
    if wt in ("enabled", "disabled", "important_only", "unknown"):
        out["wake_timers"] = wt
    if raw.get("wake_lan") in ("ok", "off"):                    # smí ho probudit síťová karta (2.19.0-dev.4)
        out["wake_lan"] = raw["wake_lan"]
    err = str(raw.get("autostart_error") or "").strip()
    if err:
        out["autostart_error"] = err[:300]
    a_st = str(raw.get("autostart_status") or "").strip().lower()
    if a_st in ("uac_pending", "uac_cancelled", "uac_no_desktop", "no_admin", "failed"):
        out["autostart_status"] = a_st
    a_tk = str(raw.get("autostart_task") or "").strip().lower()
    if a_tk in ("ok", "legacy", "none", "unknown"):
        out["autostart_task"] = a_tk
    pv = raw.get("priv")
    if isinstance(pv, dict):   # W3: kontrola práv Windows workeru při startu
        p_out = {"admin": bool(pv.get("admin"))}
        for k in ("priority", "affinity", "wake_timer", "keep_awake"):
            v = str(pv.get(k) or "").strip().lower()
            p_out[k] = v if v in ("ok", "fail", "unsupported") else "fail"
        t = str(pv.get("task") or "").strip().lower()
        p_out["task"] = t if t in ("ok", "legacy", "none", "unknown") else "unknown"
        try:
            p_out["ts"] = int(pv.get("ts") or 0)
        except (TypeError, ValueError):
            p_out["ts"] = 0
        out["priv"] = p_out
    return out


def _norm_sleep_mode(v, fallback="encoding") -> str:
    m = str(v or "").strip().lower()
    return m if m in WIN_SLEEP_MODES else fallback


def get_worker_windows_settings_view(worker_name: str) -> dict:
    """Pohled pro webové UI – heslo SMB je zamaskované."""
    view = _get_worker_windows_settings_effective(worker_name)
    view["smb_pass"] = mask_secret(view.get("smb_pass"))
    return view


def _get_worker_windows_settings_effective(worker_name: str) -> dict:
    with windows_settings_lock:
        cur = dict((AppState.worker_windows_settings or {}).get(worker_name) or {})
        pend = dict((AppState.pending_worker_windows_settings or {}).get(worker_name) or {})
    eff = dict(cur)
    if pend:
        eff.update(pend)
    mode = str(eff.get("autostart_mode") or "after_login").strip().lower()
    # DOČASNĚ VYPNUTO (2.12.3) – režim „před přihlášením“: běžel jako naplánovaná úloha Windows typu S4U a známá chyba
    # Windows (DPAPI + S4U, T. Ormandy 2020) při takové úloze maže uživateli uložená hesla – odhlášené aplikace a prohlížeče,
    # nefunkční síťové disky (potvrzeno u autora 30. 11. 2026). Vrátit až s náhradou bez S4U – viz CHANGELOG 2.12.3.
    if mode not in ("off", "after_login"):
        mode = "after_login"
    smb_srv = str(eff.get("smb_server") or get_default_smb_server() or "").strip()
    smb_u = str(eff.get("smb_user") if eff.get("smb_user") is not None else (eff.get("smb_username") or AppState.smb_username or "")).strip()
    smb_p = str(eff.get("smb_pass") if eff.get("smb_pass") is not None else (eff.get("smb_password") or AppState.smb_password or ""))
    return {
        "autostart_mode": mode,
        "smb_server": smb_srv,
        "smb_user": smb_u,
        "smb_pass": smb_p,
        "desktop_shortcut": bool(eff.get("desktop_shortcut", True)),
        "start_menu_shortcut": bool(eff.get("start_menu_shortcut", True)),
        "tray_minimize": bool(eff.get("tray_minimize", eff.get("start_in_tray", True))),
        "sleep_prevention_mode": _norm_sleep_mode(eff.get("sleep_prevention_mode")),
        "skip_tray_prompt": bool(eff.get("skip_tray_prompt", False)),
        "wake_check": bool(eff.get("wake_check", True)),
        "caps": dict(cur.get("caps") or {}) if isinstance(cur.get("caps"), dict) else {},   # co PC umí (šednutí voleb v UI)
        "reported": bool(cur.get("reported")),   # worker už sám poslal svůj stav (verze s těmito volbami)
        "pending_sync": bool(pend),
        "updated_at": int(eff.get("updated_at") or cur.get("updated_at") or 0),
    }


def queue_worker_windows_settings(worker_name: str, req_data: dict) -> dict:
    now_ts = int(time.time())
    mode = str(req_data.get("autostart_mode") or "after_login").strip().lower()
    # DOČASNĚ VYPNUTO (2.12.3) – režim „před přihlášením“: běžel jako naplánovaná úloha Windows typu S4U a známá chyba
    # Windows (DPAPI + S4U, T. Ormandy 2020) při takové úloze maže uživateli uložená hesla – odhlášené aplikace a prohlížeče,
    # nefunkční síťové disky (potvrzeno u autora 30. 11. 2026). Vrátit až s náhradou bez S4U – viz CHANGELOG 2.12.3.
    if mode not in ("off", "after_login"):
        mode = "after_login"
    smb_srv = sanitize_path(req_data.get("smb_server") or "") or get_default_smb_server()
    smb_u = str(req_data.get("smb_user") if req_data.get("smb_user") is not None else (req_data.get("smb_username") or AppState.smb_username or "")).strip()
    smb_p = str(req_data.get("smb_pass") if req_data.get("smb_pass") is not None else (req_data.get("smb_password") or AppState.smb_password or ""))
    cur_eff = _get_worker_windows_settings_effective(worker_name)
    if smb_p == SECRET_MASK:
        smb_p = str(cur_eff.get("smb_pass") or AppState.smb_password or "")

    def _opt_bool(key):
        v = req_data.get(key)
        return bool(cur_eff.get(key)) if v is None else bool(v)

    item = {
        "autostart_mode": mode,
        "smb_server": smb_srv,
        "smb_user": smb_u,
        "smb_pass": smb_p,
        "desktop_shortcut": bool(req_data.get("desktop_shortcut", True)),
        "start_menu_shortcut": bool(req_data.get("start_menu_shortcut", True)),
        "tray_minimize": bool(req_data.get("tray_minimize", True)),
        "sleep_prevention_mode": _norm_sleep_mode(req_data.get("sleep_prevention_mode"), cur_eff.get("sleep_prevention_mode") or "encoding"),
        "skip_tray_prompt": _opt_bool("skip_tray_prompt"),
        "wake_check": _opt_bool("wake_check"),
        "req_ts": now_ts,
        "updated_at": now_ts,
    }
    force_repair = bool(req_data.get("force_task_repair"))
    with windows_settings_lock:
        if not isinstance(AppState.worker_windows_settings, dict):
            AppState.worker_windows_settings = {}
        if not isinstance(AppState.pending_worker_windows_settings, dict):
            AppState.pending_worker_windows_settings = {}
        prev_cur = AppState.worker_windows_settings.get(worker_name) or {}
        prev_pend = AppState.pending_worker_windows_settings.get(worker_name) or {}
        req_ts = max(
            now_ts,
            int(prev_pend.get("req_ts") or 0) + 1,
            int(prev_cur.get("req_ts") or 0) + 1,
            int(prev_cur.get("last_ack_ts") or 0) + 1,
        )
        item["req_ts"] = req_ts
        item["updated_at"] = req_ts
        prev_caps = dict(prev_cur.get("caps") or {}) if isinstance(prev_cur.get("caps"), dict) else {}
        AppState.worker_windows_settings[worker_name] = dict(
            item,
            reported=bool(prev_cur.get("reported")),
            last_ack_ts=int(prev_cur.get("last_ack_ts") or 0),
            caps=prev_caps,
        )
        pend_item = dict(item)
        if force_repair:
            pend_item["force_task_repair"] = True
        AppState.pending_worker_windows_settings[worker_name] = pend_item
    save_manager_config()
    return get_worker_windows_settings_view(worker_name)


def record_worker_windows_settings_state(worker_name: str, state_dict: dict):
    if not worker_name or not isinstance(state_dict, dict):
        return
    dirty = False
    with windows_settings_lock:
        if not isinstance(AppState.worker_windows_settings, dict):
            AppState.worker_windows_settings = {}
        if not isinstance(AppState.pending_worker_windows_settings, dict):
            AppState.pending_worker_windows_settings = {}
        prev = AppState.worker_windows_settings.get(worker_name) or {}
        mode = str(state_dict.get("autostart_mode") or prev.get("autostart_mode") or "off").strip().lower()
        if mode not in ("off", "after_login", "before_login"):
            mode = "off"
        norm = {
            "autostart_mode": mode,
            "smb_server": str(state_dict.get("smb_server") or prev.get("smb_server") or get_default_smb_server() or "").strip(),
            "smb_user": str(state_dict.get("smb_user") if state_dict.get("smb_user") is not None else (state_dict.get("smb_username") or prev.get("smb_user") or AppState.smb_username or "")).strip(),
            "smb_pass": str(state_dict.get("smb_pass") if state_dict.get("smb_pass") is not None else (state_dict.get("smb_password") or prev.get("smb_pass") or AppState.smb_password or "")),
            "desktop_shortcut": bool(state_dict.get("desktop_shortcut", prev.get("desktop_shortcut", True))),
            "start_menu_shortcut": bool(state_dict.get("start_menu_shortcut", prev.get("start_menu_shortcut", True))),
            "tray_minimize": bool(state_dict.get("tray_minimize", state_dict.get("start_in_tray", prev.get("tray_minimize", False)))),
            "sleep_prevention_mode": _norm_sleep_mode(state_dict.get("sleep_prevention_mode"), _norm_sleep_mode(prev.get("sleep_prevention_mode"))),
            "skip_tray_prompt": bool(state_dict.get("skip_tray_prompt", prev.get("skip_tray_prompt", False))),
            "wake_check": bool(state_dict.get("wake_check", prev.get("wake_check", True))),
            "caps": _clean_caps(state_dict.get("caps")) if isinstance(state_dict.get("caps"), dict) else dict(prev.get("caps") or {}),
            "reported": bool(prev.get("reported")) or ("sleep_prevention_mode" in state_dict),
            "updated_at": int(time.time()),
        }
        ack_ts = int(state_dict.get("ack_ts") or 0)
        norm["last_ack_ts"] = max(ack_ts, int(prev.get("last_ack_ts") or 0))
        norm["req_ts"] = max(int(prev.get("req_ts") or 0), norm["last_ack_ts"])
        pend = AppState.pending_worker_windows_settings.get(worker_name)
        if pend:
            req_ts = int(pend.get("req_ts") or 0)
            if ack_ts >= req_ts or (
                not pend.get("force_task_repair")
                and not norm.get("reported")
                and norm["autostart_mode"] == pend.get("autostart_mode")
                and norm["desktop_shortcut"] == bool(pend.get("desktop_shortcut", True))
                and norm["start_menu_shortcut"] == bool(pend.get("start_menu_shortcut", True))
                and norm["tray_minimize"] == bool(pend.get("tray_minimize", True))
            ):
                AppState.pending_worker_windows_settings.pop(worker_name, None)
                dirty = True
        if any(prev.get(k) != norm[k] for k in ("autostart_mode", "desktop_shortcut", "start_menu_shortcut", "tray_minimize",
                                                 "sleep_prevention_mode", "skip_tray_prompt", "wake_check", "reported")):
            dirty = True
        AppState.worker_windows_settings[worker_name] = norm
    if dirty:
        save_manager_config()


def get_pending_worker_windows_settings(worker_name: str):
    if not worker_name:
        return None
    with windows_settings_lock:
        pend = (AppState.pending_worker_windows_settings or {}).get(worker_name)
        return dict(pend) if isinstance(pend, dict) else None

analytics_cache = {"dirty": True, "data": None}
analytics_lock = threading.Lock()


def invalidate_analytics_cache():
    with analytics_lock:
        analytics_cache["dirty"] = True


def normalize_cpu_arch(raw) -> str:
    """Stejná logika jako worker_core.normalize_cpu_arch (Manager worker_core neimportuje).
    'amd64' = x86-64, 'arm64' = 64bitový ARM, 'arm' = 32bitový ARM, '386' = 32bitové x86."""
    s = str(raw or "").strip().lower()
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


# Podpora ARM (2.13.0, krok 2): centrální nástroje pro Linux jsou ve dvou sadách podle architektury.
#   "linux"       = x86-64 (amd64) – původní sada, beze změny (běžící x86 workery nic nepoznají)
#   "linux_arm64" = 64bitový ARM (aarch64) – staví ji ARM worker, jen nástroje pro Linux
# Windows sada je jen jedna (x64). Jiná architektura (32bitový ARM apod.) centrální sadu nemá.
LINUX_BINARY_SETS = {"amd64": "linux", "arm64": "linux_arm64"}
LINUX_SET_ARCH = {v: k for k, v in LINUX_BINARY_SETS.items()}
ALL_BINARY_OS_KEYS = ("linux", "linux_arm64", "windows")


def linux_set_for_arch(arch) -> str:
    """Klíč centrální sady nástrojů pro Linux podle architektury ('' = pro tuto architekturu žádná sada není)."""
    return LINUX_BINARY_SETS.get(normalize_cpu_arch(arch), "")


try:
    import platform as _platform
    MANAGER_ARCH = normalize_cpu_arch(_platform.machine())
    if sys.maxsize <= 2**32:   # 32bitový Python na 64bitovém jádře (machine() hlásí jádro) – stejně jako worker_core
        MANAGER_ARCH = {"arm64": "arm", "amd64": "386"}.get(MANAGER_ARCH, MANAGER_ARCH)
except Exception:
    MANAGER_ARCH = "amd64"
# Sada, kterou Manager používá SÁM pro sebe (sken ISO / BDMV, ffprobe, 7-Zip). Na ARM Manageru sada x86 nejde spustit.
MANAGER_LINUX_SET = linux_set_for_arch(MANAGER_ARCH)

BINARIES_ROOT_DIR = os.path.join(DATA_DIR, "binaries")
BINARIES_LINUX_DIR = os.path.join(BINARIES_ROOT_DIR, "linux")
BINARIES_LINUX_ARM64_DIR = os.path.join(BINARIES_ROOT_DIR, "linux_arm64")
BINARIES_WIN_DIR = os.path.join(BINARIES_ROOT_DIR, "windows")
CERTS_DIR = os.path.join(BINARIES_ROOT_DIR, "certs")
ROOT_CERTS_DIR = os.path.join(DATA_DIR, "certs")
CODESIGN_CER_FILE = os.path.join(CERTS_DIR, "maseklab_codesign.cer")   # veřejný certifikát (DER) -> do .zip workera
# Soukromý klíč a heslo leží jen v /data/certs (mimo /data/binaries, které má práva 777) a Manager je nikdy neposílá ven.
CODESIGN_PFX_FILE = os.path.join(ROOT_CERTS_DIR, "maseklab_codesign.pfx")
CODESIGN_PASS_FILE = os.path.join(ROOT_CERTS_DIR, "maseklab_codesign.pass")
ROOT_CODESIGN_CER_FILE = os.path.join(ROOT_CERTS_DIR, "maseklab_codesign.cer")
PREBUILT_WIN_LAUNCHER = os.path.join(APP_BASE_DIR, "prebuilt", "HBWorker.exe")

CANONICAL_BINARY_FILENAMES = {
    ("linux", "hbcli"): "HandBrakeCLI",
    ("linux", "ffmpeg"): "ffmpeg",
    ("linux", "ffprobe"): "ffprobe",
    ("linux", "mkvpropedit"): "mkvpropedit",
    ("linux", "mkvmerge"): "mkvmerge",
    ("linux", "7z"): "7zz",
    ("windows", "hbcli"): "HandBrakeCLI.exe",
    ("windows", "ffmpeg"): "ffmpeg.exe",
    ("windows", "ffprobe"): "ffprobe.exe",
    ("windows", "mkvpropedit"): "mkvpropedit.exe",
    ("windows", "mkvmerge"): "mkvmerge.exe",
    ("windows", "7z"): "7z.exe",
    ("windows", "7z_dll"): "7z.dll",
    ("windows", "launcher"): "HBWorker.exe",
}
# Sada pro ARM má stejné názvy souborů jako sada x86 (jen jiná složka /data/binaries/linux_arm64)
CANONICAL_BINARY_FILENAMES.update({("linux_arm64", t): fn for (o, t), fn in list(CANONICAL_BINARY_FILENAMES.items()) if o == "linux"})

binary_hash_cache = {}


def ensure_binary_dirs():
    for folder in (BINARIES_ROOT_DIR, BINARIES_LINUX_DIR, BINARIES_LINUX_ARM64_DIR, BINARIES_WIN_DIR, CERTS_DIR):
        try:
            os.makedirs(folder, exist_ok=True)
            os.chmod(folder, 0o755)
        except Exception:
            pass
    try:
        os.makedirs(ROOT_CERTS_DIR, exist_ok=True)
        os.chmod(ROOT_CERTS_DIR, 0o700)   # soukromý klíč – jen pro proces Manageru
    except Exception:
        pass


def _archive_legacy_codesign_files():
    """Neúplná sada podpisových souborů (chybí .pfx, heslo nebo .cer) se nemaže: přesune se do /data/certs jako
    *.legacy-<čas> s právy 0600 a vygeneruje se nová."""
    ts = int(time.time())
    os.makedirs(ROOT_CERTS_DIR, exist_ok=True)
    for p in (CODESIGN_CER_FILE, CODESIGN_PFX_FILE, ROOT_CODESIGN_CER_FILE):
        try:
            if os.path.isfile(p):
                src_tag = "binaries" if os.path.dirname(os.path.abspath(p)) != os.path.abspath(ROOT_CERTS_DIR) else "data"
                dst = os.path.join(ROOT_CERTS_DIR, f"{os.path.basename(p)}.{src_tag}.legacy-{ts}")
                shutil.move(p, dst)
                os.chmod(dst, 0o600)
        except Exception:
            pass


codesign_cert_lock = threading.RLock()
# Podepsaný spouštěč HBWorker.exe v /data/binaries/windows: pro jakou verzi workeru je (po aktualizaci Manageru se podepíše znovu)
LAUNCHER_META_FILE = os.path.join(BINARIES_ROOT_DIR, "launcher.json")


def read_launcher_meta() -> dict:
    try:
        with open(LAUNCHER_META_FILE, "r", encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def ensure_codesign_cert_on_manager() -> bool:
    """
    Zajistí lokální podpisový certifikát MasekLab přímo na Manageru:
      - koncový certifikát CA:FALSE, keyUsage=digitalSignature, extendedKeyUsage=codeSigning (nemůže vydávat další certifikáty),
      - náhodné heslo k .pfx v /data/certs/maseklab_codesign.pass (0600),
      - veřejný .cer se kopíruje do /data/binaries/certs (do .zip workeru), .pfx nikdy neopouští /data/certs.
    Staré certifikáty bez souboru s heslem (CA:TRUE / heslo 'maseklab' či 'hbcluster') se archivují a vygeneruje se nový.
    """
    with codesign_cert_lock:
        ensure_binary_dirs()
        try:
            if not (os.path.isfile(CODESIGN_PFX_FILE) and os.path.isfile(CODESIGN_PASS_FILE) and os.path.isfile(ROOT_CODESIGN_CER_FILE)):
                openssl_bin = shutil.which("openssl")
                if not openssl_bin:
                    return False
                _archive_legacy_codesign_files()
                import secrets
                tmp_dir = tempfile.mkdtemp(prefix="hb_cert_", dir=ROOT_CERTS_DIR)
                try:
                    key_p = os.path.join(tmp_dir, "cs.key")
                    pem_p = os.path.join(tmp_dir, "cs.pem")
                    cnf_p = os.path.join(tmp_dir, "openssl.cnf")
                    pass_tmp = os.path.join(tmp_dir, "cs.pass")
                    pfx_tmp = os.path.join(tmp_dir, "cs.pfx")
                    cer_tmp = os.path.join(tmp_dir, "cs.cer")
                    fd = os.open(pass_tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
                    with os.fdopen(fd, "w", encoding="utf-8") as pf:
                        pf.write(secrets.token_urlsafe(32))
                        pf.flush()
                        try:
                            os.fsync(pf.fileno())
                        except Exception:
                            pass
                    with open(cnf_p, "w", encoding="utf-8") as cf:
                        cf.write(
                            "[req]\n"
                            "distinguished_name = dn\n"
                            "x509_extensions = v3_cs\n"
                            "prompt = no\n"
                            "[dn]\n"
                            "C = CZ\n"
                            "O = MasekLab\n"
                            "CN = MasekLab HB Cluster Code Signing\n"
                            "[v3_cs]\n"
                            "basicConstraints = critical,CA:FALSE\n"
                            "keyUsage = critical,digitalSignature\n"
                            "extendedKeyUsage = codeSigning\n"
                            "subjectKeyIdentifier = hash\n"
                        )
                    subprocess.run(
                        [openssl_bin, "req", "-x509", "-newkey", "rsa:3072", "-nodes",
                         "-keyout", key_p, "-out", pem_p, "-days", "3650", "-sha256", "-config", cnf_p],
                        check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=60
                    )
                    subprocess.run(
                        [openssl_bin, "x509", "-in", pem_p, "-outform", "DER", "-out", cer_tmp],
                        check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10
                    )
                    subprocess.run(
                        [openssl_bin, "pkcs12", "-export", "-out", pfx_tmp,
                         "-inkey", key_p, "-in", pem_p, "-name", "MasekLab HB Cluster Code Signing",
                         "-passout", f"file:{pass_tmp}"],
                        check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10
                    )
                    os.chmod(pfx_tmp, 0o600)
                    os.replace(pfx_tmp, CODESIGN_PFX_FILE)
                    os.replace(pass_tmp, CODESIGN_PASS_FILE)
                    os.replace(cer_tmp, ROOT_CODESIGN_CER_FILE)
                    logger.info("Generated local MasekLab code-signing certificate (CA:FALSE, random password) on Manager.")
                finally:
                    shutil.rmtree(tmp_dir, ignore_errors=True)

            # Veřejný certifikát (.cer) do /data/binaries/certs pro .zip balíček workeru
            try:
                with open(ROOT_CODESIGN_CER_FILE, "rb") as f_src:
                    cer_b = f_src.read()
                cur_b = b""
                if os.path.isfile(CODESIGN_CER_FILE):
                    with open(CODESIGN_CER_FILE, "rb") as f_cur:
                        cur_b = f_cur.read()
                if cur_b != cer_b:
                    tmp_c = f"{CODESIGN_CER_FILE}.{os.getpid()}.{threading.get_ident()}.tmp"
                    with open(tmp_c, "wb") as f_dst:
                        f_dst.write(cer_b)
                        f_dst.flush()
                        try:
                            os.fsync(f_dst.fileno())
                        except Exception:
                            pass
                    os.replace(tmp_c, CODESIGN_CER_FILE)
            except Exception:
                pass
            return os.path.isfile(CODESIGN_PFX_FILE) and os.path.isfile(CODESIGN_PASS_FILE) and os.path.isfile(CODESIGN_CER_FILE)
        except Exception as e:
            logger.warning(f"ensure_codesign_cert_on_manager warning: {e}")
            return False


def sign_windows_exe_on_manager(src_exe: str, dst_exe: str) -> bool:
    """
    Podepíše .exe lokálním certifikátem Manageru (osslsigncode). Případný cizí podpis (např. ze staršího
    Linux workeru) se nejdřív odstraní. Vrací True jen při úspěšném podpisu; dst_exe se zapisuje atomicky.
    """
    ossl_bin = shutil.which("osslsigncode")
    if not ossl_bin or not ensure_codesign_cert_on_manager():
        return False
    work_dir = tempfile.mkdtemp(prefix="hb_sign_")
    try:
        unsigned_p = os.path.join(work_dir, "unsigned.exe")
        signed_p = os.path.join(work_dir, "signed.exe")
        r0 = subprocess.run([ossl_bin, "remove-signature", "-in", src_exe, "-out", unsigned_p],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30)
        if r0.returncode != 0 or not os.path.isfile(unsigned_p):
            shutil.copy2(src_exe, unsigned_p)   # soubor nebyl podepsaný
        res = subprocess.run(
            [ossl_bin, "sign", "-pkcs12", CODESIGN_PFX_FILE, "-readpass", CODESIGN_PASS_FILE,
             "-h", "sha256", "-n", "HB Cluster Windows Worker",
             "-i", "https://github.com/maseklab/hb-cluster",
             "-in", unsigned_p, "-out", signed_p],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=60
        )
        if res.returncode != 0 or not os.path.isfile(signed_p) or os.path.getsize(signed_p) <= 10000:
            return False
        tmp_dst = dst_exe + ".signtmp"
        shutil.copy2(signed_p, tmp_dst)
        os.replace(tmp_dst, dst_exe)
        return True
    except Exception as e:
        logger.warning(f"sign_windows_exe_on_manager error: {e}")
        return False
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)


def ensure_signed_windows_launcher_on_manager(force: bool = False) -> bool:
    """
    Pokud v /data/binaries/windows/HBWorker.exe chybí platný podepsaný spouštěč
    aktuální verze, vezme předkompilovaný /app/prebuilt/HBWorker.exe, okamžitě jej
    podepíše lokálním certifikátem přes osslsigncode (< 0.1 s) a uloží do /data/binaries/windows/HBWorker.exe.
    """
    with codesign_cert_lock:
        ensure_codesign_cert_on_manager()
        dst_exe = get_canonical_binary_path("windows", "launcher")
        if not dst_exe:
            return False
        rec = read_launcher_meta()
        cur_ver = str(rec.get("version") or "").lstrip("v")
        if not force and os.path.isfile(dst_exe) and os.path.getsize(dst_exe) > 10000 and cur_ver == WORKER_VERSION:
            return True

        src_unsigned = PREBUILT_WIN_LAUNCHER if (os.path.isfile(PREBUILT_WIN_LAUNCHER) and os.path.getsize(PREBUILT_WIN_LAUNCHER) > 10000) else None
        tmp_compiled = None
        if not src_unsigned and shutil.which("x86_64-w64-mingw32-gcc"):
            try:
                from workers import launcher_builder as lb
                tmp_compiled = f"{dst_exe}.{os.getpid()}.unsigned.tmp"
                ico_p = os.path.join(STATIC_DIR, "hbw.ico")
                if lb.build_windows_launcher_exe(tmp_compiled, ico_p, version_str=WORKER_VERSION):
                    src_unsigned = tmp_compiled
            except Exception as e:
                logger.warning(f"Fallback mingw compile on Manager failed: {e}")

        if not src_unsigned:
            return os.path.isfile(dst_exe) and os.path.getsize(dst_exe) > 10000

        tmp_signed = f"{dst_exe}.{os.getpid()}.signed.tmp"
        try:
            if os.path.exists(tmp_signed):
                os.remove(tmp_signed)
            signed_ok = sign_windows_exe_on_manager(src_unsigned, tmp_signed)
            if not signed_ok:
                shutil.copy2(src_unsigned, tmp_signed)

            os.makedirs(os.path.dirname(dst_exe), exist_ok=True)
            os.replace(tmp_signed, dst_exe)
            try:
                os.chmod(dst_exe, 0o755)
            except Exception:
                pass
            binary_hash_cache.pop("key_" + dst_exe, None)
            binary_hash_cache.pop("md5_" + dst_exe, None)
            md5, _ = get_file_md5_cached(dst_exe)
            atomic_write_json(LAUNCHER_META_FILE, {"version": WORKER_VERSION, "md5": md5, "updated_at": int(time.time())},
                              mode=0o644)
            logger.info(f"Prepared signed Windows launcher HBWorker.exe v{WORKER_VERSION} on Manager (signed={signed_ok}).")
            return True
        except Exception as e:
            logger.warning(f"ensure_signed_windows_launcher_on_manager error: {e}")
            return False
        finally:
            for tp in (tmp_signed, tmp_compiled):
                if tp and os.path.exists(tp):
                    try:
                        os.remove(tp)
                    except Exception:
                        pass


def get_canonical_binary_path(os_type: str, tool: str) -> str:
    fn = CANONICAL_BINARY_FILENAMES.get((os_type.lower(), tool.lower()))
    return os.path.join(BINARIES_ROOT_DIR, os_type.lower(), fn) if fn else ""


def resolve_manager_binary_path(os_type: str, tool: str):
    p = get_canonical_binary_path(os_type, tool)
    return p if (p and os.path.isfile(p) and os.path.getsize(p) > 10000) else None


_own_tool_ok_cache = {}   # cesta -> ((mtime, velikost), True/False) – jeden záznam na cestu
_own_tool_ok_lock = threading.Lock()
_HB_VERSION_RE = re.compile(r"handbrake\s+\d+\.\d+", re.I)


def tool_version_output_ok(tool: str, returncode: int, out: str) -> bool:
    """Opravdu se nástroj spustil? HandBrakeCLI vrací u --version někdy nenulový kód, proto u něj stačí výpis verze
    („HandBrake 1.10.2“) – samotné slovo „handbrake“ ne: je i v cestě souboru, kterou vypíše chyba zavaděče
    (ld.so: „…/HandBrakeCLI: error while loading shared libraries“). Ostatní nástroje: návratový kód 0."""
    if returncode == 0:
        return True
    return tool == "hbcli" and bool(_HB_VERSION_RE.search(out or ""))


def resolve_manager_own_tool(tool: str):
    """Centrální nástroj, který Manager spouští SÁM (sada jeho architektury; na ARM Manageru ne x86 sada).
    Před prvním použitím (a po každé změně souboru) se jednou zkusí spustit – nástroj, který na tomto Manageru nejde
    spustit (jiná architektura, poškozený soubor, chybějící knihovny), se nepoužije a Manager vezme systémový nástroj
    z obrazu (audit 2.13.0)."""
    p = resolve_manager_binary_path(MANAGER_LINUX_SET, tool) if MANAGER_LINUX_SET else None
    if not p:
        return None
    try:
        st = os.stat(p)
        key = (st.st_mtime, st.st_size)
    except Exception:
        return None
    rec = _own_tool_ok_cache.get(p)
    if rec and rec[0] == key:
        return p if rec[1] else None
    with _own_tool_ok_lock:   # souběžné dotazy po nahrání nového souboru: test jen jednou, ostatní počkají na výsledek
        rec = _own_tool_ok_cache.get(p)
        if rec and rec[0] == key:
            return p if rec[1] else None
        args = {"hbcli": ["--version"], "ffprobe": ["-version"], "ffmpeg": ["-version"], "7z": ["i"],
                "mkvmerge": ["--version"], "mkvpropedit": ["--version"]}.get(tool, ["--version"])
        try:
            res = tool_procs.run([p] + args, capture_output=True, text=True, errors="replace", timeout=15)
            ok = tool_version_output_ok(tool, res.returncode, (res.stdout or "") + (res.stderr or ""))
        except Exception:
            ok = False
        if not ok:
            logger.warning(f"Central tool {p} cannot run on this Manager ({MANAGER_ARCH}) - using the system one instead.")
        _own_tool_ok_cache[p] = (key, ok)
    return p if ok else None


def manager_own_tool_cached(tool: str):
    """(známo, cesta) bez spuštění nástroje (2.17.0-dev.4): známo = zkouška resolve_manager_own_tool už proběhla pro
    tento soubor (nebo nástroj Manager nemá); cesta = vlastní nástroj, který jde spustit, jinak None. Pro dotazy webu,
    které na první zkoušku HandBrakeCLI (na NASu sekundy) čekat nesmějí."""
    p = resolve_manager_binary_path(MANAGER_LINUX_SET, tool) if MANAGER_LINUX_SET else None
    if not p:
        return True, None
    try:
        st = os.stat(p)
        key = (st.st_mtime, st.st_size)
    except Exception:
        return True, None
    rec = _own_tool_ok_cache.get(p)
    if rec and rec[0] == key:
        return True, (p if rec[1] else None)
    return False, None


_own_tool_bg = set()
_own_tool_bg_lock = threading.Lock()


def manager_own_tool_nowait(tool: str):
    """Jako resolve_manager_own_tool, ale bez čekání (2.17.0-dev.4): když zkouška ještě neproběhla, spustí ji na pozadí
    a vrátí soubor ze sady (předpoklad, že jde spustit – za pár sekund se to ověří). Pro dotazy webu (stav)."""
    known, path = manager_own_tool_cached(tool)
    if known:
        return path
    _own_tool_bg_start(tool)
    return resolve_manager_binary_path(MANAGER_LINUX_SET, tool) if MANAGER_LINUX_SET else None


def _own_tool_bg_start(tool: str):
    with _own_tool_bg_lock:
        if tool in _own_tool_bg:
            return
        _own_tool_bg.add(tool)

    def run():
        try:
            resolve_manager_own_tool(tool)
        except Exception as e:                       # noqa: BLE001 – na pozadí nikdy nespadnout
            logger.warning(f"tool check {tool}: {e}")
        finally:
            with _own_tool_bg_lock:
                _own_tool_bg.discard(tool)
    threading.Thread(target=run, name=f"tool-check-{tool}", daemon=True).start()


def warm_manager_tools(after=None):
    """Po startu Manageru (2.17.0-dev.4): zkouška nástrojů Manageru na pozadí hned, ne až při prvním otevření webu –
    nástroje ze sady se na NASu při prvním spuštění rozbalují a trvá to sekundy (stav, Příprava i presety na
    to čekaly). after() se zavolá po zkouškách (vestavěné presety HandBrake, verze pro Přípravu)."""
    def run():
        for t in ("hbcli", "ffprobe", "7z"):
            try:
                resolve_manager_own_tool(t)
            except Exception as e:                   # noqa: BLE001
                logger.warning(f"tool check {t}: {e}")
        if after:
            try:
                after()
            except Exception as e:                   # noqa: BLE001
                logger.warning(f"warm-up: {e}")
    threading.Thread(target=run, name="manager-warm", daemon=True).start()


def get_file_md5_cached(filepath):
    if not filepath or not os.path.isfile(filepath):
        return None, 0
    try:
        st = os.stat(filepath)
        ck = (filepath, st.st_mtime, st.st_size)
        if binary_hash_cache.get("key_" + filepath) == ck:
            return binary_hash_cache.get("md5_" + filepath), st.st_size
        h = hashlib.md5()
        with open(filepath, "rb") as f:
            while True:
                blk = f.read(1024 * 1024)
                if not blk:
                    break
                h.update(blk)
        dg = h.hexdigest()
        binary_hash_cache["key_" + filepath] = ck
        binary_hash_cache["md5_" + filepath] = dg
        return dg, st.st_size
    except Exception:
        return None, 0


def worker_arch(w_name: str) -> str:
    """Architektura workeru z telemetrie (diag["arch"]). Podpora ARM, 2.13.0 krok 1:
    starší workery (do 2.12.x) architekturu neposílají a existovaly jen pro x86 → 'amd64'."""
    diag = (worker_telemetry.get(w_name) or {}).get("diag") or {}
    raw = diag.get("arch")
    return normalize_cpu_arch(raw) if raw else "amd64"


def is_x86_linux_worker(w_name: str) -> bool:
    """Linux worker s x86-64 (amd64). Jen ten smí stavět a používat centrální sadu nástrojů "linux"
    (+ Windows nástroje). ARM worker má vlastní sadu "linux_arm64" (podpora ARM, 2.13.0)."""
    return is_linux_worker(w_name) and worker_arch(w_name) == "amd64"


def has_any_linux_worker(arch: str = "amd64") -> bool:
    """True, pokud je v klastru (zaregistrovaný nebo online) Linux worker dané architektury.
    Výchozí 'amd64': rozhoduje, zda Manager potřebuje centrální sadu nástrojů "linux" (x86-64)
    a zda je kdo by ji postavil. 'arm64': zda je potřeba sada "linux_arm64" (podpora ARM, 2.13.0)."""
    want = normalize_cpu_arch(arch)
    for _, telem in list(worker_telemetry.items()):
        diag = (telem or {}).get("diag") or {}
        os_s = str(diag.get("os") or "").lower()
        if "linux" in os_s and (normalize_cpu_arch(diag.get("arch")) if diag.get("arch") else "amd64") == want:
            return True
    return False


def has_any_windows_worker() -> bool:
    """Vrátí True, pokud je v klastru zaregistrován nebo online alespoň jeden Windows worker."""
    for _, telem in list(worker_telemetry.items()):
        os_s = str(((telem or {}).get("diag") or {}).get("os") or "").lower()
        if "win" in os_s:
            return True
    return False


def has_any_connected_or_registered_worker() -> bool:
    """Vrátí True, pokud se k Manageru už připojil (nebo je v telemetrii/politikách) alespoň jeden worker."""
    if active_workers or worker_telemetry:
        return True
    if getattr(AppState, "worker_policies_backup", None):
        return True
    return False


TOOL_PRODUCT = {"hbcli": "handbrake", "ffmpeg": "ffmpeg", "ffprobe": "ffmpeg", "mkvmerge": "mkvtoolnix",
                "mkvpropedit": "mkvtoolnix", "7z": "7zip", "7z_dll": "7zip"}


def toolset_needed_platforms() -> set:
    """Platformy, pro které Manager potřebuje sadu nástrojů (2.15): vždy svou (sken disků a ISO, ffprobe, 7-Zip)
    a platformy workerů v clusteru (i offline – po zapnutí mají nástroje hned)."""
    need = {MANAGER_LINUX_SET} if MANAGER_LINUX_SET else set()
    if has_any_linux_worker("amd64"):
        need.add("linux")
    if has_any_linux_worker("arm64"):
        need.add("linux_arm64")
    if has_any_windows_worker():
        need.add("windows")
    return need


def _on_toolset_changed(platforms, force=False):
    """Po instalaci sady si workery nové nástroje stáhnou samy podle MD5 (mezi převody, brána worker_waits_for_tools
    jim do té doby nedá nové filmy). „Stáhnout znovu“ navíc zvýší generaci nástrojů: workery smažou svoje kopie
    a stáhnou je znovu."""
    if force:
        AppState.binary_generation = int(AppState.binary_generation or 1) + 1
        save_manager_config()


def configure_toolsets():
    toolsets.configure(root=BINARIES_ROOT_DIR, app_dir=APP_BASE_DIR, channel_fn=get_update_channel,
                       auto_fn=lambda: bool(AppState.auto_update_binaries), needed_fn=toolset_needed_platforms,
                       log_fn=append_manager_log, t_fn=T, changed_fn=_on_toolset_changed,
                       user_agent=f"HB-Cluster-Manager/{MANAGER_VERSION}")
    toolsets.load_state()


def worker_tools_platform(w_name: str) -> str:
    """Platforma sady nástrojů workeru: linux / linux_arm64 / windows ("" = pro jeho platformu sada není)."""
    if is_linux_worker(w_name):
        return linux_set_for_arch(worker_arch(w_name))
    os_s = str((((worker_telemetry.get(w_name) or {}).get("diag")) or {}).get("os") or "").lower()
    return "windows" if "win" in os_s else ""


_WORKER_TOOL_MD5_KEYS = (("hbcli", "hb_md5"), ("ffmpeg", "ffmpeg_md5"), ("mkvmerge", "mkvmerge_md5"), ("7z", "sevenzip_md5"))


def worker_waits_for_tools(w_name: str) -> bool:
    """Worker dostane film, až má nástroje ze sady pro svou platformu (2.15, všechny platformy): Manager je má
    a worker hlásí stejné soubory (MD5 HandBrakeCLI, FFmpeg, mkvmerge, 7-Zip). Po výměně sady tak rozběhnuté převody
    doběhnou starými nástroji a nový film už worker převede novými. Worker platformy, pro kterou sada není, čeká."""
    plat = worker_tools_platform(w_name)
    if not plat:
        return True
    diag = (worker_telemetry.get(w_name) or {}).get("diag") or {}
    # HandBrakeCLI od Manageru, který se u workeru opravdu spustil (soubor se stejným MD5, ale nefunkční, nestačí)
    if "manager" not in str(diag.get("hb_source") or "").lower() \
            or str(diag.get("hb_version") or "").upper() in ("", "MISSING", "CHYBÍ"):
        return True
    for tool, d_key in _WORKER_TOOL_MD5_KEYS:
        p = resolve_manager_binary_path(plat, tool)
        md5 = get_file_md5_cached(p)[0] if p else None
        if not md5 or str(diag.get(d_key) or "").lower() != md5:
            return True
    return False


TOOLS_SYNC_GRACE_S = 600          # worker bez nástrojů, které Manager má: do 10 min „stahuje nástroje“ (modře), pak chyba
worker_tools_wait_since = {}      # worker -> od kdy čeká na nástroje ze sady (ping, /api/jobs/next)


def note_worker_tools_wait(w_name: str) -> bool:
    """worker_waits_for_tools + zapamatovat si, od kdy worker na nástroje čeká (web pak rozliší „stahuje“ od chyby)."""
    waits = worker_waits_for_tools(w_name)
    if waits:
        worker_tools_wait_since.setdefault(w_name, time.time())
    else:
        worker_tools_wait_since.pop(w_name, None)
    return waits


def worker_tools_syncing(w_name: str) -> bool:
    """Worker zatím nemá nástroje ze sady, ale dostane je – to není chyba (web: modře „Stahuje nástroje“, ne červeně):
    Manager sadu pro jeho platformu právě stahuje, nebo ji má (či ji teprve začne stahovat) a worker si nástroje vezme
    při nejbližší synchronizaci. Chyba je, když stažení sady selhalo, pro platformu sada není, nebo to trvá přes
    TOOLS_SYNC_GRACE_S (worker si nástroje nedokáže stáhnout)."""
    since = worker_tools_wait_since.get(w_name)
    plat = worker_tools_platform(w_name)
    if since is None or not plat:
        return False
    if toolsets.platform_updating(plat):
        return True
    if time.time() - since >= TOOLS_SYNC_GRACE_S:
        return False
    return toolsets.platform_ready(plat) or toolsets.busy() or not toolsets.last_error()


def get_all_binaries_manifest():
    """Nástroje, které Manager rozdává workerům (/api/update/hbcli/info): MD5 a velikost souborů, verze ze sady nástrojů
    (2.15: MANIFEST.json nainstalované sady; soubory neznámého původu – např. nástroje postavené ve 2.14 – verzi nemají)."""
    manifest = {"linux": {}, "linux_arm64": {}, "windows": {}, "binary_generation": AppState.binary_generation}
    for os_type in ALL_BINARY_OS_KEYS:
        vers = toolsets.platform_versions(os_type)
        set_tag = toolsets.platform_set(os_type)
        upd = toolsets.platform_updating(os_type)
        for tool in ALL_TOOLS + (("7z_dll",) if os_type == "windows" else ()):
            p = resolve_manager_binary_path(os_type, tool)
            md5, sz = get_file_md5_cached(p) if p else (None, 0)
            manifest[os_type][tool] = {
                "available": bool(p and md5),
                "md5": md5,
                "size": sz,
                "version": (vers.get(TOOL_PRODUCT[tool]) or "") if (p and md5) else "",
                "set": set_tag if (p and md5) else "",
                "updating": upd,
                "filename": p or ""
            }
    lnch_p = resolve_manager_binary_path("windows", "launcher")
    lnch_md5, lnch_sz = get_file_md5_cached(lnch_p) if lnch_p else (None, 0)
    l_meta = read_launcher_meta()
    manifest["windows"]["launcher"] = {
        "available": bool(lnch_p and lnch_md5),
        "md5": lnch_md5,
        "size": lnch_sz,
        "version": str(l_meta.get("version") or "") if (lnch_md5 and l_meta.get("md5") == lnch_md5) else "",
        "filename": lnch_p or ""
    }
    return manifest


def missing_needed_tools() -> list:
    """Nástroje, které Manager pro potřebné platformy nemá („platforma_nástroj“) – červený pruh v Nastavení a Monitoringu."""
    out = []
    for os_type in sorted(toolset_needed_platforms()):
        for tool in ALL_TOOLS + (("7z_dll",) if os_type == "windows" else ()):
            if not resolve_manager_binary_path(os_type, tool):
                out.append(f"{os_type}_{tool}")
    return out


def get_manager_engine_status(manifest: dict):
    lin = (manifest.get(MANAGER_LINUX_SET) or {}) if MANAGER_LINUX_SET else {}
    hb_m, fp_m, sz_m = lin.get("hbcli") or {}, lin.get("ffprobe") or {}, lin.get("7z") or {}

    # Centrální = Manager ho opravdu používá (prošel zkouškou spuštění); jinak se ukáže systémový (audit 2.13.0).
    # Stav webu na zkoušku nečeká (2.17.0-dev.4): dokud neproběhla, počítá se se souborem ze sady a zkouška běží na pozadí
    hb_c, fp_c, sz_c = manager_own_tool_nowait("hbcli"), manager_own_tool_nowait("ffprobe"), manager_own_tool_nowait("7z")
    hb_p = hb_c or shutil.which("HandBrakeCLI")
    fp_p = fp_c or shutil.which("ffprobe")
    sz_p = sz_c or shutil.which("7zz") or shutil.which("7z")

    def _ver(central, m, path):
        if central:
            return m.get("version") or "central"
        return "system" if path else "MISSING"

    return {
        "all_ok": bool(hb_p and fp_p and sz_p),
        "hbcli_ok": bool(hb_p),
        "hbcli_version": _ver(hb_c, hb_m, hb_p),
        "hbcli_central": bool(hb_c),
        "ffprobe_ok": bool(fp_p),
        "ffprobe_version": _ver(fp_c, fp_m, fp_p),
        "ffprobe_central": bool(fp_c),
        "sevenzip_ok": bool(sz_p),
        "sevenzip_version": _ver(sz_c, sz_m, sz_p),
        "sevenzip_central": bool(sz_c),
    }


# ==============================================================================
# 6. PARSOVÁNÍ MÉDIÍ, UDF .ISO ČTEČKA, STATISTIKY A POMOCNÉ FUNKCE FRONTY
# ==============================================================================
media_cache = OrderedDict()
media_cache_lock = threading.Lock()
media_cache_version = 1
job_info_cache = OrderedDict()
iso_playlist_size_cache = OrderedDict()
ffprobe_queue = queue.Queue()
ffprobe_queued_paths = OrderedDict()
MEDIA_CACHE_MAX = 5000
JOB_INFO_CACHE_MAX = 5000
ISO_SIZE_CACHE_MAX = 2000


def load_media_cache():
    if os.path.exists(MEDIA_CACHE_FILE):
        try:
            with open(MEDIA_CACHE_FILE, 'r', encoding='utf-8-sig') as f:
                loaded = json.load(f)
                if isinstance(loaded, dict):
                    with media_cache_lock:
                        media_cache.clear()
                        for k, v in loaded.items():
                            if isinstance(v, dict) and (v.get("w") or v.get("h")):
                                _lru_set(media_cache, k, v, MEDIA_CACHE_MAX)
        except Exception:
            pass


def save_media_cache():
    try:
        with media_cache_lock:
            valid = {k: v for k, v in media_cache.items() if isinstance(v, dict) and (v.get("w") or v.get("h"))}
        atomic_write_json(MEDIA_CACHE_FILE, valid, mode=0o644, indent=None)
    except Exception:
        pass


_runtime_bootstrapped = False
_runtime_bootstrap_lock = threading.Lock()


def bootstrap_manager_runtime():
    """Jednorázová inicializace disku/DB/konfigurace/binárek – volá se z FastAPI lifespan, NIKDY při --selftest."""
    global _runtime_bootstrapped
    if _runtime_bootstrapped:
        return
    with _runtime_bootstrap_lock:
        if _runtime_bootstrapped:
            return
        os.makedirs(DATA_DIR, exist_ok=True)
        configure_database_pool_and_wal()
        preload_ui_lang()
        init_database_and_migrations()
        try:
            load_worker_last_info()
        except Exception as e:
            logger.error(f"Loading the last known worker info failed: {e}")
        load_manager_config()
        ensure_binary_dirs()
        configure_toolsets()
        ensure_signed_windows_launcher_on_manager()
        load_media_cache()
        load_persisted_logs()
        _runtime_bootstrapped = True


# HandBrake 1.12 (2.17.0-dev.1): verzi HandBrakeCLI Manageru zná prep (hb_version_nowait) – main.py ji sem připojí
MANAGER_HB_VERSION_FN = None


def manager_hb_version() -> str:
    try:
        return str(MANAGER_HB_VERSION_FN() or "") if MANAGER_HB_VERSION_FN else ""
    except Exception:                                             # noqa: BLE001
        return ""


def worker_hb_version(w_name: str) -> str:
    d = (worker_telemetry.get(w_name) or {}).get("diag")
    return str(d.get("hb_version") or "") if isinstance(d, dict) else ""


def worker_hb_ok_for(w_name: str, job) -> bool:
    """Umí HandBrake workeru, co úloha potřebuje (Job.hb_min, např. BM3D nebo zvukové filtry z HandBrake 1.12)?"""
    need = str(getattr(job, "hb_min", None) or "")
    return not need or hbx.ver_at_least(worker_hb_version(w_name), need)


def unwrap_job_payload_nodes(payload):
    """Sjednocený rozbalovač JSON úlohy (vrací dvojici `(root_dict, job_node_dict)`)."""
    pl = payload or {}
    if isinstance(pl, str):
        try:
            pl = json.loads(pl)
        except Exception:
            pl = {}
    if isinstance(pl, list) and pl:
        pl = pl[0]
    if not isinstance(pl, dict):
        return {}, {}
    jn = pl.get("Task") or pl.get("Job") or pl
    return pl, (jn if isinstance(jn, dict) else {})


def _to_int(v):
    try:
        return int(round(float(v))) if v is not None else 0
    except Exception:
        return 0


def renumber_waiting_queue(db_session):
    waiting = (
        db_session.query(models.Job)
        .options(defer(models.Job.hb_json_payload))
        .filter(models.Job.status.in_(["WAITING", "PAUSED"]))
        .order_by(models.Job.priority.asc(), models.Job.created_at.asc(), models.Job.id.asc())
        .all()
    )

    pos = 1
    for j in waiting:
        if j.priority != pos:
            j.priority = pos
        pos += 1


def next_top_priority(db_session) -> int:
    """Vrátí prioritu pro zařazení běžné úlohy na začátek fronty bez přepisování celé fronty (O(1) zápis)."""
    row = (
        db_session.query(func.min(models.Job.priority))
        .filter(models.Job.status.in_(["WAITING", "PAUSED"]))
        .first()
    )
    min_p = row[0] if (row and row[0] is not None) else None
    if min_p is None:
        return 1
    return int(min_p) - 1


def next_bottom_priority(db_session) -> int:
    """Vrátí prioritu pro zařazení běžné úlohy na konec fronty bez přepisování celé fronty (O(1) zápis)."""
    row = (
        db_session.query(func.max(models.Job.priority))
        .filter(models.Job.status.in_(["WAITING", "PAUSED"]))
        .first()
    )
    max_p = row[0] if (row and row[0] is not None) else 0
    return max(1, int(max_p) + 1)


def is_linux_worker(w_name: str) -> bool:
    diag = (worker_telemetry.get(w_name) or {}).get("diag") or {}
    return "linux" in str(diag.get("os") or "").lower()


def is_worker_premux_capable(w_name: str, use_local_temp: bool) -> bool:
    if not use_local_temp:
        return False
    diag = (worker_telemetry.get(w_name) or {}).get("diag")
    return True if not diag else bool(diag.get("mkvmerge_ok") and diag.get("sevenzip_ok", True))


# ------------------------------------------------------------------------------
# Kodéry grafiky (2.14): úlohu s kodérem grafiky (NVENC / QSV / AMD) dostane jen worker, který ten kodér
# ověřil skutečným krátkým testem. Worker výsledek posílá v telemetrii:
#   diag.gpu.encoders = {"nvenc_h265_10bit": {"ok": true, ...}, "qsv_av1": {"ok": false, "why": "..."}}
# Workery bez testu grafiky (2.13 a starší) nic nehlásí -> úlohy pro grafiku nikdy nedostanou.
# Kodér se nikdy tiše nezamění (NVENC za QSV ani za CPU) – úloha počká na schopného workera.
# ------------------------------------------------------------------------------
def worker_verified_encoders(w_name: str, telem: dict = None) -> set:
    """Kodéry, které worker ověřil testem grafiky (krátké názvy z katalogu hb_encoders).
    telem = jen pro zobrazení na kartě (2.15.0-dev.21); přidělování úloh volá bez něj = živé hlášení."""
    diag = ((telem if telem is not None else worker_telemetry.get(w_name)) or {}).get("diag")
    gpu = diag.get("gpu") if isinstance(diag, dict) else None
    encs = gpu.get("encoders") if isinstance(gpu, dict) else None
    out = set()
    if isinstance(encs, dict):
        for k, v in encs.items():
            if v is True or (isinstance(v, dict) and v.get("ok") is True):
                out.add(hbe.canonical_encoder_id(k))
    elif isinstance(encs, list):
        for k in encs:
            if isinstance(k, str):
                out.add(hbe.canonical_encoder_id(k))
    out.discard("")
    return out


def job_video_encoder_id(job) -> str:
    """Krátký název kodéru úlohy. Bez předpočítaného sloupce (úloha bez metadat) ho vezme z JSON fronty."""
    enc = getattr(job, "video_encoder", None)
    if not enc:
        try:
            _, jn = unwrap_job_payload_nodes(job.hb_json_payload)
            vid_d = jn.get("Video") if isinstance(jn.get("Video"), dict) else {}
            enc = jn.get("VideoEncoder") or vid_d.get("Encoder")
        except Exception:
            enc = None
    return hbe.canonical_encoder_id(enc) or "default"


def worker_can_encode_job(w_name: str, job, gpu_slots=None) -> bool:
    """Smí worker úlohu převést kvůli kodéru? Úlohy pro CPU ano vždy, úlohy pro grafiku jen s ověřeným kodérem,
    který mu Manager zrovna nepozastavil po chybě, a jen když má worker na té grafice sloty (0 = grafiku nebere).
    gpu_slots: sloty po výrobcích {"nvidia": 1, …} (worker_gpu_slots_map) nebo jedno číslo pro všechny grafiky."""
    enc = job_video_encoder_id(job)
    if not hbe.needs_hw_encoder(enc):
        return True
    if gpu_slots is not None:
        n = gpu_slots.get(hbe.encoder_device(enc), 0) if isinstance(gpu_slots, dict) else gpu_slots
        if int(n or 0) <= 0:
            return False
    if worker_gpu_block_left(w_name, enc) > 0:
        return False
    return enc in worker_verified_encoders(w_name)


# ------------------------------------------------------------------------------
# Sloty grafiky (2.14): úlohy pro grafiku běží mimo sloty procesoru – každá grafika (výrobce) má vlastní
# řadu `gpu_slots` míst (výchozí 1). Uživatel vidí jednu frontu; volné místo na grafice si vezme první úlohu
# pro tu grafiku kdekoli ve frontě, volný slot procesoru první úlohu pro procesor.
# ------------------------------------------------------------------------------
GPU_SLOTS_DEFAULT = 1
GPU_SLOTS_MAX = 4
GPU_FAIL_BLOCK_S = 1800
worker_gpu_blocks = {}       # (worker, kodér) -> do kdy je kodér workeru pozastavený po selhání HandBrake
worker_gpu_block_info = {}   # (worker, kodér) -> {"job": úloha, která to způsobila, "probe_ts": test grafiky při pozastavení}
job_gpu_fail_workers = OrderedDict()   # job_id -> {worker: kodér} – kde úloha selhala v HandBrake (vadná úloha × kodér)


def job_gpu_device(job) -> str:
    """nvidia / intel / amd pro úlohu s kodérem grafiky (řada slotů grafiky), jinak "" (úloha pro procesor)."""
    enc = job_video_encoder_id(job)
    if not hbe.needs_hw_encoder(enc):
        return ""
    dev = hbe.encoder_device(enc)
    return dev if dev in hbe.GPU_DEVICES else ""


def worker_gpu_slots(pol) -> int:
    """Výchozí sloty grafiky workeru (platí pro výrobce, kterému uživatel sloty zvlášť nenastavil)."""
    return clamp_num(getattr(pol, "gpu_slots", GPU_SLOTS_DEFAULT) if pol is not None else GPU_SLOTS_DEFAULT,
                     0, GPU_SLOTS_MAX, GPU_SLOTS_DEFAULT, as_int=True)


def parse_gpu_slots_dev(raw) -> dict:
    """Sloty po výrobcích grafiky z JSON (nebo slovníku): {"nvidia": 1, "intel": 2}; jen známí výrobci, 0–GPU_SLOTS_MAX."""
    try:
        d = json.loads(raw) if isinstance(raw, str) and raw.strip() else raw
    except (TypeError, ValueError):
        d = None
    out = {}
    if isinstance(d, dict):
        for k, v in d.items():
            dev = str(k or "").strip().lower()
            if dev in hbe.GPU_DEVICES and v is not None and not isinstance(v, bool):
                out[dev] = clamp_num(v, 0, GPU_SLOTS_MAX, GPU_SLOTS_DEFAULT, as_int=True)
    return out


def worker_gpu_slots_for(pol, dev: str) -> int:
    """Kolik úloh worker převádí zároveň na grafice daného výrobce (2.14: každá karta vlastní sloty)."""
    m = parse_gpu_slots_dev(getattr(pol, "gpu_slots_dev", None)) if pol is not None else {}
    return m[dev] if dev in m else worker_gpu_slots(pol)


def worker_gpu_slots_map(pol) -> dict:
    return {d: worker_gpu_slots_for(pol, d) for d in hbe.GPU_DEVICES}


def worker_gpu_block_left(w_name: str, enc: str) -> int:
    until = worker_gpu_blocks.get((w_name, enc))
    if not until:
        return 0
    left = int(until - time.time())
    if left <= 0:
        worker_gpu_blocks.pop((w_name, enc), None)
        worker_gpu_block_info.pop((w_name, enc), None)
        return 0
    return left


def _worker_gpu_probe(w_name: str) -> dict:
    diag = (worker_telemetry.get(w_name) or {}).get("diag")
    gpu = diag.get("gpu") if isinstance(diag, dict) else None
    return gpu if isinstance(gpu, dict) else {}


def _worker_gpu_probe_ts(w_name: str) -> int:
    try:
        return int(_worker_gpu_probe(w_name).get("ts") or 0)
    except (TypeError, ValueError):
        return 0


def note_gpu_job_failure(w_name: str, job) -> bool:
    """HandBrake s kodérem grafiky selhal (2.14): kodér se tomuto workeru pozastaví a worker ho hned znovu otestuje
    (test proběhne, jakmile na jeho grafice nic neběží). Když test projde, pozastavení skončí (release_gpu_blocks_after_retest),
    jinak nejdéle po 30 min. Volá se jen pro selhání samotného HandBrake – ne pro kopírování, ukládání nebo kontrolu výstupu.
    Když stejná úloha selhala v HandBrake už na jiném workeru, je chyba spíš v úloze než v kodéru: kodér se nepozastaví
    a pozastavení, které úloha způsobila dřív, se zruší. True = kodér pozastaven."""
    if not w_name or not job_gpu_device(job):
        return False
    enc = job_video_encoder_id(job)
    jid = getattr(job, "id", None)
    prev = dict(job_gpu_fail_workers.get(jid) or {}) if jid is not None else {}
    if jid is not None:
        rec = dict(prev)
        rec[w_name] = enc
        _lru_set(job_gpu_fail_workers, jid, rec, 2000)
    others = sorted(w for w in prev if w != w_name)
    if others:
        for key, info in list(worker_gpu_block_info.items()):
            if info.get("job") == jid:
                worker_gpu_blocks.pop(key, None)
                worker_gpu_block_info.pop(key, None)
        append_manager_log(T("api_worker_gpu_enc_job_fault", jid, enc, ", ".join(others + [w_name])))
        return False
    worker_gpu_blocks[(w_name, enc)] = time.time() + GPU_FAIL_BLOCK_S
    worker_gpu_block_info[(w_name, enc)] = {"job": jid, "probe_ts": _worker_gpu_probe_ts(w_name) or None}
    request_worker_gpu_retest(w_name, clear_blocks=False)
    append_manager_log(T("api_worker_gpu_enc_paused", w_name, enc, GPU_FAIL_BLOCK_S // 60))
    return True


def release_gpu_blocks_after_retest(w_name: str):
    """Nový výsledek testu grafiky po pozastavení kodéru (2.14): kodér, který testem prošel, pokračuje hned.
    Neprošel-li, pozastavení také skončí – kodér pak mezi ověřenými chybí, takže úlohy pro něj worker stejně nedostane."""
    keys = [k for k in worker_gpu_blocks if k[0] == w_name]
    if not keys:
        return
    gpu = _worker_gpu_probe(w_name)
    if not gpu or str(gpu.get("state") or "") in ("running", "waiting", "pending"):
        return
    ts = _worker_gpu_probe_ts(w_name)
    encs = gpu.get("encoders") if isinstance(gpu.get("encoders"), dict) else {}
    for k in keys:
        info = worker_gpu_block_info.get(k)
        if info is None or not ts:
            continue
        if info.get("probe_ts") is None:      # při pozastavení ještě žádný výsledek testu – čekat na další změnu
            info["probe_ts"] = ts
            continue
        if ts == int(info.get("probe_ts") or 0):
            continue                          # nový test ještě neproběhl
        r = next((rv for eid, rv in encs.items() if hbe.canonical_encoder_id(eid) == k[1]), None)
        worker_gpu_blocks.pop(k, None)
        worker_gpu_block_info.pop(k, None)
        if isinstance(r, dict) and r.get("ok") is True:
            append_manager_log(T("api_worker_gpu_enc_resumed", w_name, k[1]))


def clear_worker_gpu_blocks(w_name: str):
    for k in [k for k in worker_gpu_blocks if k[0] == w_name]:
        worker_gpu_blocks.pop(k, None)
        worker_gpu_block_info.pop(k, None)


# ------------------------------------------------------------------------------
# Opakování úlohy po chybě (2.14, audit nález 5): úloha, která na workeru selhala, jde přednostně na jiný worker
# (JOB_RETRY_OTHER_WORKER_S, jen když nějaký jiný online worker úlohu opravdu může vzít). Po neprošlé kontrole
# výstupu se zkusí nejvýš jednou znovu, a to na jiném workeru – na stejném PC by neprošla znovu.
# Po restartu Manageru zůstane z paměti jen poslední selhání v error_detail („[worker] …“).
# ------------------------------------------------------------------------------
JOB_RETRY_OTHER_WORKER_S = 900
job_failed_on = OrderedDict()   # job_id -> {worker: {"ts": čas selhání, "audit": neprošla kontrola výstupu}}


def is_output_check_failure_text(s) -> bool:
    """Text chyby neprošlé kontroly výstupu od workeru (česky i anglicky; starší workery neposílají error_phase)."""
    return any(m in str(s or "") for m in ("[AUDIT STOP", "[STREAM AUDIT"))


def job_failure_record(job) -> dict:
    jid = getattr(job, "id", None)
    rec = job_failed_on.get(jid) if jid is not None else None
    if rec is not None:
        return rec
    det = str(getattr(job, "error_detail", "") or "")
    if int(getattr(job, "attempt_count", 0) or 0) > 0 and det.startswith("["):
        m = re.match(r"^\[([^\]]+)\]\s*(.*)$", det, re.S)
        if m and is_output_check_failure_text(m.group(2)):
            return {m.group(1): {"ts": 0.0, "audit": True}}
    return {}


def note_job_failure(job, w_name: str, audit: bool = False, encode: bool = False):
    """encode = selhal samotný HandBrake (ne síť, zdroj nebo ukládání) – jen to říká, že worker na 4K nestačí (worker_smart_limit)."""
    jid = getattr(job, "id", None)
    if jid is None or not w_name:
        return
    rec = {k: dict(v) for k, v in job_failure_record(job).items()}
    prev = rec.get(w_name) or {}
    rec[w_name] = {"ts": time.time(), "audit": bool(audit or prev.get("audit")), "4k": bool(prev.get("4k") or (encode and get_job_weight(job) >= 4 and not job_gpu_device(job)))}
    _lru_set(job_failed_on, jid, rec, 5000)


def job_output_check_failures(job) -> int:
    return sum(1 for v in job_failure_record(job).values() if v.get("audit"))


def job_avoids_worker(job, w_name: str, now: float = None) -> int:
    """0 = worker smí úlohu vzít, 1 = přednostně jiný worker (selhala tu nedávno), 2 = nikdy (tady neprošla kontrola výstupu)."""
    r = job_failure_record(job).get(w_name)
    if not r:
        return 0
    if r.get("audit"):
        return 2
    now = time.time() if now is None else now
    return 1 if (now - float(r.get("ts") or 0.0)) < JOB_RETRY_OTHER_WORKER_S else 0


def clear_job_failure_record(job_id):
    job_failed_on.pop(job_id, None)
    job_gpu_fail_workers.pop(job_id, None)


RAM_4K_GB = 11.0                 # převod 4K (x265, slow) zabere 6–7 GB, zbytek potřebuje systém → počítač s 8 GB 4K nedostane
FAILS_4K, FAILS_4K_DAYS = 2, 14  # tolik různých 4K filmů na workeru selhalo a žádný tam nedoběhl → 4K už nedostane


def worker_smart_limit(w_name: str) -> str:
    """Chytrá fronta si o rozlišení rozhoduje sama podle toho, jak rychle worker převádí (2.19.0-dev.4, přání autora). Co ji omezí:
    memory = na 4K má málo paměti; fails = 4K na něm opakovaně selhalo – obojí i u workeru, který ještě nic nepřevedl (2.19.0-dev.7);
    new = ještě nic nepřevedl, zatím platí jeho nastavení Rozlišení; "" = nic."""
    ram = _eta_num((worker_telemetry.get(w_name) or {}).get("ram_total_gb") or (worker_display_info(w_name)["telemetry"] or {}).get("ram_total_gb"))
    if 0 < ram < RAM_4K_GB:
        return "memory"
    since = time.time() - FAILS_4K_DAYS * 86400
    bad = sum(1 for rec in list(job_failed_on.values()) if (rec.get(w_name) or {}).get("4k") and rec[w_name]["ts"] > since)
    with eta_lock:
        good = bad >= FAILS_4K and any(x["w"] == w_name and x["px"] > 3.2e6 and not x["gpu"] for x in eta_samples)
    if bad >= FAILS_4K and not good:
        return "fails"
    return "" if ("speed", w_name, "cpu") in eta_model_now().b else "new"      # rychlost má každý, kdo kdy něco převedl


def worker_takes_job_resolution(pol, job, smart: bool = None, limit: str = None) -> bool:
    """Nastavení „Rozlišení“ workeru (Všechna / Max 1080p / Jen SD / 720p / Jen 4K) a 4K pravidlo.
    Platí jen pro převod na procesoru (2.14): úloha pro grafiku v jakémkoli rozlišení zabere jeden slot grafiky
    a 4K zvládne každá grafika, kterou HandBrake podporuje – úlohy pro grafiku řídí sloty grafiky a test kodérů.
    Se zapnutou chytrou frontou se nastavení nepoužije (2.19.0-dev.4) – kam se co vyplatí, pozná plán; na stroji s méně než
    4 sloty běží 4K samo. Omezuje jen worker_smart_limit (limit = už zjištěná hodnota)."""
    if job_gpu_device(job):
        return True
    jw = get_job_weight(job)
    is_4k = jw >= 4
    smart = AppState.smart_queue == "on" if smart is None else smart
    if smart and pol is not None:
        limit = worker_smart_limit(pol.worker_name) if limit is None else limit
        if limit != "new":
            return not is_4k or not limit
    if is_4k and not smart and pol is not None and 0 < int(getattr(pol, "max_slots", 0) or 0) < 4:
        return False
    cap_low = str(getattr(pol, "capability", "all") or "all").strip().lower() if pol is not None else "all"
    if (not worker_allows_4k(pol) or cap_low in ("1080p", "sd", "720p")) and is_4k:
        return False
    if cap_low in ("sd", "720p") and jw > 1:
        return False
    if cap_low == "4k" and not is_4k:
        return False
    return True


worker_storage_state = {}   # worker → (úložiště OK podle posledního hlášení workeru, čas, od kdy to platí) – ping a jobs/next (2.15)
WORKER_STORAGE_STATE_TTL_S = 120
WORKER_STORAGE_GRACE_S = 90     # po startu worker složky teprve ověřuje a nedostupnou do minuty zastoupí Manager (2.16.0-dev.21) – do té doby na kartě nehlásit problém


def note_worker_storage_ok(w_name: str, value):
    """Hlášení workeru „úložiště dostupné“ (storage_ok z ping / jobs/next). None = worker ho neposlal (starší verze)."""
    if not w_name or value is None:
        return
    v = bool(value if isinstance(value, bool) else str(value).strip().lower() not in ("false", "0", "no"))
    now, st = time.time(), worker_storage_state.get(w_name)
    same = st and st[0] == v and now - st[1] <= WORKER_STORAGE_STATE_TTL_S
    worker_storage_state[w_name] = (v, now, st[2] if same else now)


def worker_storage_unavailable(w_name: str, now: float = None) -> bool:
    """Worker naposledy (před nejvýš 2 min) hlásil nedostupné úložiště (SMB odpojené, bez HTTP Relay) – nové úlohy
    teď nedostane (_get_next_job_locked), proto se nepočítá ani jako „jiný worker“ pro opakování úlohy."""
    st = worker_storage_state.get(w_name)
    if not st:
        return False
    now = time.time() if now is None else now
    return (not st[0]) and (now - st[1]) <= WORKER_STORAGE_STATE_TTL_S


def worker_storage_view(w_name: str, telem: dict) -> str:
    """Jak se worker dostane ke zdrojům a výsledkům (karta workeru, Monitoring): ok = přímo, relay = přes Manager,
    wait = zadanou složku nevidí a úlohy nedostává (worker ≤ 2.16.0-dev.20, nebo ji nevidí ani Manager), '' = ještě se neví."""
    if worker_storage_unavailable(w_name):
        return "wait" if time.time() - worker_storage_state[w_name][2] >= WORKER_STORAGE_GRACE_S else ""
    d = (telem or {}).get("diag")
    if not isinstance(d, dict) or "inputs_ok" not in d:
        d = worker_handshakes.get(w_name) or {}
    if "inputs_ok" not in d:
        return ""
    return "ok" if d.get("inputs_ok") and d.get("outputs_ok") else "relay"


def worker_storage_lost(telem: dict) -> str:
    """Zadané složky, které worker nevidí a zastupuje je Manager: in | out | both | '' (2.16.0-dev.21)."""
    d = (telem or {}).get("diag")
    v = str(d.get("sto_lost") or "") if isinstance(d, dict) else ""
    return v if v in ("in", "out", "both") else ""


# SLOŽKA INPUTS MANAGERU (2.16.0-dev.21): workerům, které své složky nevidí, posílá zdroje Manager. Když ji sám nevidí
# (nepřipojil se NAS), úlohy pro ně počkají – jinak by jedna po druhé skončily chybou „zdroj nenalezen“. Čte se jen, když
# se takový worker ptá na úlohu, a ve vlastním vlákně: odpojený NAS umí čtení složky zdržet i na minuty a přidělování
# úloh na něj nesmí čekat. Dokud odpověď není, bere se složka jako nedostupná (worker se zeptá za pár sekund znovu).
INPUTS_WATCH_S = 15
_inputs_watch = {"ok": False, "ts": 0.0, "since": 0.0, "told": False}
_inputs_watch_lock = threading.Lock()


def _read_manager_inputs(done: threading.Event):
    try:
        with os.scandir(get_manager_inputs_dir()) as it:
            ok = any(not e.name.startswith((".", "@", "#")) for e in it)
    except OSError:
        ok = False
    _inputs_watch.update(ok=ok, ts=time.time(), since=0.0)
    done.set()


def manager_inputs_ready() -> bool:
    """Vidí Manager ve své složce Inputs soubory?"""
    w, done = _inputs_watch, None
    with _inputs_watch_lock:
        if not w["since"] and time.time() - w["ts"] > INPUTS_WATCH_S:
            w["since"], done = time.time(), threading.Event()
    if done:
        threading.Thread(target=_read_manager_inputs, args=(done,), daemon=True).start()
        done.wait(0.5)
    return w["ok"] and time.time() - w["ts"] <= INPUTS_WATCH_S


def hold_jobs_without_inputs(w_name: str) -> bool:
    """Má worker počkat, protože by mu zdroj posílal Manager, ale sám svou složku Inputs nevidí? (Do logu jednou.)"""
    if not worker_reads_via_manager(w_name):
        return False
    w = _inputs_watch
    if manager_inputs_ready():
        if w["told"]:
            w["told"] = False
            append_manager_log(T("api_inputs_back"))
        return False
    if not w["told"] and (not w["since"] or time.time() - w["since"] > 30):     # přečteno a nic tam není, nebo čtení vázne
        w["told"] = True
        append_manager_log(T("api_inputs_gone", get_manager_inputs_dir()))
    return True


def worker_reads_via_manager(w_name: str) -> bool:
    """Dostává worker zdroje přes Manager? (Složku Inputs nemá zadanou, nebo ji nevidí.) Podle pravidelného hlášení workeru
    i podle posledního ověření složek – to je čerstvější, worker ho dělá těsně před úlohou."""
    d = (worker_telemetry.get(w_name) or {}).get("diag")
    h = worker_handshakes.get(w_name) or {}
    return (isinstance(d, dict) and d.get("inputs_ok") is False) or h.get("inputs_ok") is False


def sources_gone(w_name: str) -> bool:
    """Vypadl celý NAS – zdroje nevidí worker ani Manager (2.16.0-dev.24)? Složka Managera se čte hned znovu: až 15 s stará
    odpověď by výpadek ještě neukázala."""
    if not worker_reads_via_manager(w_name):
        return False
    with _inputs_watch_lock:
        _inputs_watch["ts"] = 0.0
    return not manager_inputs_ready()


@lru_cache(maxsize=1000)
def _pins_of(raw: str) -> frozenset:
    v = safe_json_loads(raw, default=None)
    return frozenset(str(x) for x in v) if isinstance(v, list) else frozenset()


def job_pins(job) -> frozenset:
    """Workery z „Jen na…“ / „Kromě…“ (Job.pin_workers, 2.19.0-dev.3)."""
    return _pins_of(getattr(job, "pin_workers", None) or "")


def worker_job_rule(w_name: str, pol, now: float = None, smart: bool = None):
    """Kdo smí co (2.19.0-dev.1) – jedno pravidlo pro přidělování, počet úloh, které worker může dostat, opakování po chybě
    i odhady. Vrátí funkci úloha → "" (smí), nebo proč ne: pin (Zařazení ve frontě – jen na / kromě), encoder (kodér grafiky),
    resolution (Rozlišení a 4K; s chytrou frontou místo něj memory / fails – worker_smart_limit), premux (disk se Smart Pre-Muxem), hb (HandBrake 1.12), dv (Dolby Vision), failed (neprošla tu
    kontrola výstupu). Jen to, co platí trvale –
    volné sloty, pauza workeru, úložiště nebo úloha otevřená v editoru sem nepatří. smart = pravidla zapnuté chytré fronty (None =
    podle nastavení); náhled plánu je potřebuje, i když se ještě rozděluje po staru."""
    now = time.time() if now is None else now
    gpu = worker_gpu_slots_map(pol) if pol is not None else None
    can_premux = is_worker_premux_capable(w_name, bool(pol.use_local_temp) if pol is not None else bool(AppState.default_use_local_temp))
    no_dv = worker_no_dv(w_name)
    smart = AppState.smart_queue == "on" if smart is None else smart
    limit = worker_smart_limit(w_name) if smart and pol is not None else None

    def why(job) -> str:
        if getattr(job, "pin_mode", None) and (w_name in job_pins(job)) != (job.pin_mode == "only"):
            return "pin"
        if not worker_can_encode_job(w_name, job, gpu):
            return "encoder"
        if not worker_takes_job_resolution(pol, job, smart, limit):
            return limit if limit in ("memory", "fails") else "resolution"
        if not can_premux and job_needs_premux_worker(job):
            return "premux"
        if not worker_hb_ok_for(w_name, job):                   # HandBrake 1.12 (2.17.0-dev.1)
            return "hb"
        if no_dv and job_wants_dv(job):                         # 2.16.0-dev.28: bez Dolby Vision film nepřevádět
            return "dv"
        return "failed" if job_avoids_worker(job, w_name, now) == 2 else ""
    return why


def job_other_candidates(db_session, job, exclude=(), now: float = None) -> list:
    """Online workery s příjmem úloh (kromě exclude), které by úlohu mohly převést (kodér grafiky, rozlišení, Pre-Mux,
    neprošlá kontrola výstupu u nich). Rozhoduje, jestli úlohu po chybě zkusit jinde.
    Stejné podmínky jako přidělování (2.15): worker s nedostupným úložištěm, v pauze po chybě přístupu ke zdroji
    nebo worker čekající na nástroje ze sady teď úlohy nedostane, takže se nepočítá."""
    now = time.time() if now is None else now
    if AppState.maintenance_mode:
        return []
    excl = set(exclude or ())
    pols = {p.worker_name: p for p in db_session.query(models.WorkerPolicy).all()}
    out = []
    for w_name in list(active_workers):
        seen = worker_seen_ts(w_name)
        if w_name in excl or not seen or (now - seen) > 45:
            continue
        pol = pols.get(w_name)
        if pol is None or not pol.is_enabled:
            continue
        if worker_storage_unavailable(w_name, now) or worker_cooldown_left(w_name) > 0 \
                or worker_waits_for_tools(w_name):
            continue
        if worker_job_rule(w_name, pol, now)(job):
            continue
        out.append(w_name)
    return out


# DOLBY VISION (2.16.0-dev.28): HandBrakeCLI pro Linux ze sady nástrojů je bez knihovny libdovi a Dolby Vision ve výsledku
# mlčky vynechá – u zdroje bez základu HDR10 (profil 5) pak film se špatnými barvami. Worker to pozná hned na začátku
# převodu, úlohu vrátí a Manager si zapamatuje MD5 toho HandBrakeCLI: filmy s Dolby Vision pak workery se stejným
# souborem nedostanou (nová sada = jiné MD5 = zkusí se znovu). Po restartu Manageru se to zjistí znovu první úlohou.
no_dv_hb_md5 = set()
no_dv_lock = threading.Lock()


def _worker_hb_md5(w_name: str) -> str:
    d = (worker_telemetry.get(w_name) or {}).get("diag")
    return str(d.get("hb_md5") or "").lower() if isinstance(d, dict) else ""


def note_worker_no_dv(w_name: str):
    with no_dv_lock:
        no_dv_hb_md5.add(_worker_hb_md5(w_name) or f"worker:{w_name}")


def worker_no_dv(w_name: str) -> bool:
    """Neumí HandBrakeCLI tohoto workeru zachovat Dolby Vision (už se to ukázalo)?"""
    return bool(no_dv_hb_md5) and ((_worker_hb_md5(w_name) or f"worker:{w_name}") in no_dv_hb_md5)


dv_jobs = set()            # úlohy, u kterých worker zjistil Dolby Vision (ERR_NO_DV) – i po převzetí jiným workerem (2.16.0-dev.30)


def note_job_dv(job_id):
    """Zapamatovat úlohu s Dolby Vision, kterou worker vrátil: chybový kód zmizí, když ji vezme jiný worker, a kdyby se
    vrátila do fronty (odhlášení, výpadek), dostal by ji zase worker bez Dolby Vision. Do restartu, jako no_dv_hb_md5."""
    try:
        with no_dv_lock:
            dv_jobs.add(int(job_id))
    except (TypeError, ValueError):
        pass


def job_wants_dv(job) -> bool:
    """Má film Dolby Vision, které má zůstat? Podle skenu zdroje (plán úlohy; u UHD disku „ddv“), nebo to zjistil worker."""
    if getattr(job, "error_code", None) == ERR_NO_DV or getattr(job, "id", None) in dv_jobs:
        return True
    pl = str(getattr(job, "hbc_plan", None) or "")
    return '"dv":' in pl or '"ddv":' in pl


worker_gpu_seen = {}   # worker → poslední ověřené kodéry grafiky (jen kvůli záznamu změny do logu)


def _note_worker_gpu_change(w_name: str):
    """Do logu Manageru jen při změně: worker nově umí / už neumí nějaký kodér grafiky. Hned po startu worker o grafice
    ještě nic nehlásí – to není změna (2.16.0-dev.26; po aktualizaci se psalo „nemá žádný funkční kodér“)."""
    try:
        diag = (worker_telemetry.get(w_name) or {}).get("diag")
        if not isinstance(diag, dict) or not isinstance(diag.get("gpu"), dict):
            return
        cur = frozenset(worker_verified_encoders(w_name))
    except Exception:
        return
    prev = worker_gpu_seen.get(w_name)
    if prev == cur:
        return
    worker_gpu_seen[w_name] = cur
    if prev is None and not cur:
        return
    if cur:
        append_manager_log(T("api_worker_gpu_verified", w_name, ", ".join(sorted(cur))))
    else:
        append_manager_log(T("api_worker_gpu_none", w_name))


def worker_gpu_summary(w_name: str, telem: dict = None):
    """Test grafiky pro kartu workeru: grafiky, kodéry (ověřené / neúspěšné) s popisky z katalogu, stav testu.
    None = worker test grafiky neposílá (starší verze) nebo nemá grafiku ani kodéry grafiky.
    telem = hlášení pro kartu (2.15.0-dev.21: u offline workeru poslední známé); bez něj živé."""
    diag = ((telem if telem is not None else worker_telemetry.get(w_name)) or {}).get("diag")
    gpu = diag.get("gpu") if isinstance(diag, dict) else None
    if not isinstance(gpu, dict):
        return None
    devs = []
    for d in gpu.get("devices") or []:
        if isinstance(d, dict) and d.get("vendor") in hbe.GPU_DEVICES:
            devs.append({"vendor": d.get("vendor"), "label": hbe.DEVICE_LABELS.get(d.get("vendor"), d.get("vendor")),
                         "name": str(d.get("name") or "")[:80], "driver": str(d.get("driver") or "")[:40],
                         "access": d.get("access") is not False})
    encs = []
    raw = gpu.get("encoders") if isinstance(gpu.get("encoders"), dict) else {}
    for eid, r in raw.items():
        cid = hbe.canonical_encoder_id(eid)
        if not cid or not isinstance(r, dict):
            continue
        # Rychlost z dvousekundového testu se neukazuje (2.15, D-2) – „fps“ od starších workerů se ignoruje
        encs.append({"id": cid, "label": hbe.encoder_label(cid), "device": hbe.encoder_device(cid),
                     "ok": r.get("ok") is True, "blocked_s": worker_gpu_block_left(w_name, cid),
                     "why": "" if r.get("ok") is True else str(r.get("why") or "")[:120]})
    order = {d: i for i, d in enumerate(hbe.ALL_DEVICES)}
    encs.sort(key=lambda e: (order.get(e["device"], 99), not e["ok"], e["label"]))
    state = str(gpu.get("state") or "")
    if not devs and not encs and state in ("no_gpu", "pending", ""):
        return None
    prog = gpu.get("prog") if isinstance(gpu.get("prog"), list) and len(gpu.get("prog")) == 2 else None
    # Dekóduje procesor místo grafiky (2.15.0-dev.13): „failed“ = dekódování na grafice na tomto workeru selhalo (do nového
    # testu grafiky). Karta to ukáže u výrobce. „lost“ (2.17.0-dev.9) = jen formáty v hwdec_fmt, u kterých grafika vynechávala snímky.
    hwdec, hwdec_fmt = {}, {}
    raw_hd = gpu.get("hwdec") if isinstance(gpu.get("hwdec"), dict) else {}
    for v, r in raw_hd.items():
        if v in hbe.GPU_DEVICES and isinstance(r, dict) and r.get("off") is True:
            hwdec[v] = "lost" if r.get("why") == "lost" else "failed"
            if hwdec[v] == "lost":
                hwdec_fmt[v] = [str(x)[:24] for x in (r.get("fmt") if isinstance(r.get("fmt"), list) else [])[:6]]
    return {"state": state, "ts": int(gpu.get("ts") or 0), "devices": devs, "encoders": encs,
            "why": str(gpu.get("why") or "")[:120], "prog": prog, "hwdec": hwdec, "hwdec_fmt": hwdec_fmt}


def worker_waits_for_update(w: dict, now: float = None) -> bool:
    """Worker se má aktualizovat (jiná verze než WORKER_VERSION) a není v čekání po neúspěšném pokusu:
    novou úlohu si nevezme, dokud nedokončí rozběhnuté převody a neaktualizuje se. w = položka workers[] ze stavu."""
    ver = str((w or {}).get("version") or "")
    if not ver or ver == "?" or ver == WORKER_VERSION:
        return False
    ota = (((w or {}).get("telemetry") or {}).get("diag") or {}).get("ota")
    if isinstance(ota, dict):
        try:
            if float(ota.get("blocked_until") or 0) > (time.time() if now is None else now):
                return False
        except (TypeError, ValueError):
            pass
    return True


# Systémové úlohy ve Frontě (2.16.0-dev.18): proč worker teď nebere úlohy, i když má volné místo – čeká na aktualizaci,
# aktualizuje se, restartuje se. Jen v paměti; podle toho, co worker hlásí (verze, rozpracované úlohy, telemetrie diag.ota –
# od 2.16.0-dev.18 i „phase“ a „pct“), starší worker bez postupu. {jméno: {"st", "since", "from", "to", "seen"}}
_system_upd = {}
_system_upd_lock = threading.Lock()
SYS_UPD_RESTART_S = 300.0      # worker, který se při aktualizaci odmlčel: nejdéle takhle dlouho „Restartuje se“
SYS_UPD_DONE_S = 20.0          # „Aktualizováno“ zůstane chvíli vidět
OTA_PHASES = ("check", "download", "selftest", "restart")


def system_tasks_snapshot(w_list, now: float = None) -> list:
    """Řádky systémových úloh pro záložku Fronta: [{"k": "upd", "worker", "st": wait | run | restart | done, "from", "to",
    "age" (s v tomto stavu), "jobs", "phase", "pct"}]. w_list = workers[] ze stavu (online i offline)."""
    now = time.time() if now is None else float(now)
    out = []
    with _system_upd_lock:
        names = set()
        for w in w_list or []:
            n = str(w.get("worker_name") or "")
            if not n:
                continue
            names.add(n)
            cur = _system_upd.get(n)
            ver = str(w.get("version") or "")
            online = bool(w.get("is_online"))
            jobs = int(w.get("active_jobs_count") or 0)
            st = ""
            if online and worker_waits_for_update(w, now):
                st = "wait" if jobs > 0 else "run"
            elif not online and cur and cur["st"] in ("run", "restart") and now - cur["seen"] < SYS_UPD_RESTART_S:
                st = "restart"
            elif online and cur and cur["st"] in ("run", "restart") and ver == WORKER_VERSION:
                st = "done"
            elif online and cur and cur["st"] == "done" and ver == WORKER_VERSION and now - cur["since"] < SYS_UPD_DONE_S:
                st = "done"
            if not st:
                _system_upd.pop(n, None)
                continue
            if not cur or cur["st"] != st:
                cur = {"st": st, "since": now, "from": (cur or {}).get("from") or ver, "to": WORKER_VERSION, "seen": now}
                _system_upd[n] = cur
            if online:
                cur["seen"] = now
            row = {"k": "upd", "worker": n, "st": st, "from": cur["from"], "to": WORKER_VERSION,
                   "age": int(now - cur["since"]), "jobs": jobs}
            ota = (((w.get("telemetry") or {}).get("diag") or {}).get("ota")) if online else None
            if st == "run" and isinstance(ota, dict) and ota.get("phase") in OTA_PHASES:
                row["phase"] = ota["phase"]
                try:
                    row["pct"] = max(0, min(100, int(float(ota.get("pct") or 0))))
                except (TypeError, ValueError):
                    pass
            out.append(row)
        for n in [x for x in _system_upd if x not in names]:
            _system_upd.pop(n, None)
    return out


def hw_encoders_ready(workers) -> list:
    """Kodéry grafiky, které teď může převést aspoň jeden z uvedených workerů (online, s příjmem úloh).
    workers: {jméno: sloty po výrobcích grafiky} – grafika s 0 sloty se nepočítá; nebo jen seznam jmen."""
    ready = set()
    items = workers.items() if isinstance(workers, dict) else ((wn, None) for wn in (workers or ()))
    for wn, slots in items:
        for e in worker_verified_encoders(wn):
            if worker_gpu_block_left(wn, e) > 0:
                continue
            if isinstance(slots, dict) and int(slots.get(hbe.encoder_device(e), 0) or 0) <= 0:
                continue
            ready.add(e)
    return sorted(ready)


def extract_basename(path_str):
    if not path_str:
        return "Unknown_source"
    pts = [p for p in str(path_str).replace('\\', '/').rstrip('/').split('/') if p and ':' not in p]
    return pts[-1] if pts else "Unknown_source"


def extract_orig_source_from_payload(payload):
    pl, j_node = unwrap_job_payload_nodes(payload)
    if not pl:
        return ""
    src = j_node.get("Source")
    if isinstance(src, dict) and src.get("Path"):
        return str(src.get("Path"))
    if isinstance(src, str) and src:
        return src
    if pl.get("ScannedSourcePath"):
        return str(pl.get("ScannedSourcePath"))
    t_node = pl.get("Title")
    if isinstance(t_node, dict) and t_node.get("Path"):
        return str(t_node.get("Path"))
    ui_s = pl.get("uiSettings")
    if isinstance(ui_s, dict) and ui_s.get("source"):
        return str(ui_s.get("source"))
    return ""


def is_path_within(root: str, path: str) -> bool:
    """True, když skutečná cesta (po rozbalení symlinků) leží uvnitř root (nebo je to root sám)."""
    if not root or not path:
        return False
    try:
        r = os.path.realpath(root)
        p = os.path.realpath(path)
        return os.path.commonpath([r, p]) == r
    except Exception:
        return False


_ID_SUFFIX_RE = re.compile(r" \[ID \d+(?:-\d+)?\]$")


def free_output_path(dest_path: str, job_id) -> str:
    """Výstup nikdy nepřepíše existující soubor: když dest_path existuje, vrátí „Název [ID 1234].mkv“
    (pak „[ID 1234-2]“ …). Stejné pravidlo jako worker_core.free_output_path ve workerech."""
    if not dest_path or not os.path.lexists(dest_path):
        return dest_path
    stem, ext = os.path.splitext(dest_path)
    stem = _ID_SUFFIX_RE.sub("", stem)
    for n in range(1, 1000):
        cand = f"{stem} [ID {job_id}]{ext}" if n == 1 else f"{stem} [ID {job_id}-{n}]{ext}"
        if not os.path.lexists(cand):
            return cand
    raise RuntimeError(f"No free output file name for {dest_path}")


def resolve_input_path_smart(raw_path: str, input_root: str = None):
    """Najde zdroj úlohy v Inputs Manageru. Vrací (plná cesta, cesta relativně k Inputs, nalezeno).
    Zdroj smí ležet JEN uvnitř Inputs: absolutní cesty mimo, „..“ ani symlink ven se nikdy nepoužijí
    (jinak by relay / ffprobe mohly sáhnout na libovolný soubor Manageru, třeba /data)."""
    if not raw_path:
        return "", "", False
    if input_root is None:
        input_root = get_manager_inputs_dir()
    root = input_root or "/inputs"
    if os.path.isabs(str(raw_path)) and os.path.exists(raw_path) and is_path_within(root, raw_path):
        try:
            rel_a = os.path.relpath(os.path.realpath(raw_path), os.path.realpath(root)).replace("\\", "/")
        except Exception:
            rel_a = os.path.basename(raw_path)
        return raw_path, ("" if rel_a == "." else rel_a), True
    pts = [p for p in str(raw_path).replace('\\', '/').strip('/').split('/') if p and p not in (".", "..") and not p.endswith(':')]
    if os.path.exists(root):
        for i in range(len(pts)):
            rel_c = "/".join(pts[i:])
            full_c = os.path.normpath(os.path.join(root, rel_c))
            if os.path.exists(full_c) and is_path_within(root, full_c):
                return full_c, rel_c, True
    fb_rel = "/".join(pts[1:]) if len(pts) > 1 else (pts[0] if pts else "")
    return os.path.normpath(os.path.join(root, fb_rel)), fb_rel, False


def payload_title_is_disc(pl) -> bool:
    """Disk (DVD nebo Blu-ray) podle prohlídky HandBrake ve frontě – bez přístupu na disk a bez ohledu na název složky
    (2.15.0-dev.22): typ titulu 0 = DVD, 1 = Blu-ray (HandBrake HB_DVD_TYPE / HB_BD_TYPE; soubor MKV, MP4, TS má 2 nebo 3)
    nebo playlist Blu-ray „xxxxx.MPLS“. Fronta z GUI má obojí v SourceTitleInfo, fronta libhb v Title."""
    if not isinstance(pl, dict):
        return False
    for node in (pl.get("SourceTitleInfo"), pl.get("Title")):
        if not isinstance(node, dict):
            continue
        typ = node.get("Type")
        if isinstance(typ, int) and not isinstance(typ, bool) and typ in (0, 1):
            return True
        p_ = node.get("Playlist")
        if isinstance(p_, str) and p_.strip().lower().endswith(".mpls"):
            return True
    return False


def job_needs_premux_worker(job) -> bool:
    """Smart Pre-Mux posílá úlohy z disků jen workerům s Lokálním diskem – kromě úlohy s „Převést bez Pre-Muxu“
    (2.16.0-dev.14, R5 A)."""
    return bool(AppState.smart_premux and is_job_disc_or_iso(job) and not getattr(job, "no_premux", False))


def is_job_disc_or_iso(job: models.Job, allow_disk_check: bool = False) -> bool:
    persisted = getattr(job, "is_disc_source", None)
    if persisted is True:
        return True
    src_raw = getattr(job, "source_path", None)
    if not src_raw and allow_disk_check:
        src_raw = extract_orig_source_from_payload(getattr(job, "hb_json_payload", None))
    orig_src = (src_raw or "").lower()
    if orig_src.endswith(".iso") or "bdmv" in orig_src or "video_ts" in orig_src:
        return True
    if persisted is False and not allow_disk_check:
        return False
    if allow_disk_check and orig_src:
        full_p, _, found = resolve_input_path_smart(orig_src, get_manager_inputs_dir())
        return bool(found and os.path.isdir(full_p))
    return False


def enforce_premux_local_disk_guard(db_session):
    policies = {p.worker_name: p for p in db_session.query(models.WorkerPolicy).all()}
    if policies and not any(bool(p.use_local_temp) for p in policies.values()):
        if AppState.smart_premux:
            AppState.smart_premux = False
            save_manager_config()
        return False
    return True


GPU_LOAD_MAX_ADAPTERS = 4


def _clean_gpu_load(raw) -> list:
    """Vytížení grafiky z telemetrie workeru (2.14): jen rozumné hodnoty, max 4 grafiky.
    util / hb = None → nejde změřit (Intel na Linuxu celkové, NVIDIA na Linuxu podíl HB)."""
    out = []
    if not isinstance(raw, list):
        return out

    def pct(v):
        try:
            return None if v is None else round(min(100.0, max(0.0, float(v))), 1)
        except (TypeError, ValueError):
            return None

    def gb(v):
        try:
            return None if v is None else round(min(1024.0, max(0.0, float(v))), 2)
        except (TypeError, ValueError):
            return None
    for g in raw[:16]:
        if len(out) >= GPU_LOAD_MAX_ADAPTERS:
            break
        if not isinstance(g, dict):
            continue
        vend = str(g.get("vendor") or "")
        ent = {"vendor": vend if vend in hbe.GPU_DEVICES else "", "name": str(g.get("name") or "GPU")[:80],
               "util": pct(g.get("util")), "hb": pct(g.get("hb"))}
        if ent["util"] is None and ent["hb"] is None:
            continue
        if pct(g.get("enc")) is not None:
            ent["enc"] = pct(g.get("enc"))
        if ent["util"] is None and g.get("util_na") in ("perfmon", "paranoid", "other"):
            # Intel na Linuxu bez celkového vytížení – karta nabídne „Jak zapnout“ (2.15.0-dev.13) jen s chybějícím krokem
            # (2.15.0-dev.15): perfmon = compose, paranoid = příkazy pro počítač, other = odkaz na dokumentaci
            ent["util_na"] = g.get("util_na")
            par = g.get("paranoid")
            if isinstance(par, int) and not isinstance(par, bool) and -5 <= par <= 10:
                ent["paranoid"] = par
        mt, mu = gb(g.get("mem_total_gb")), gb(g.get("mem_used_gb"))
        if mt:
            ent["mem_total_gb"] = mt
            if mu is not None:
                ent["mem_used_gb"] = min(mu, mt)
        out.append(ent)
    return out


# ------------------------------------------------------------------------------
# Poslední známé údaje workeru (2.15.0-dev.21). Hlášení workerů (systém, verze, procesor, grafika) drží Manager jen
# v paměti – po restartu by u offline workeru nic nevěděl a karta by ukázala Windows, „v?“ a 8 vláken. Neměnné části
# posledního hlášení se proto ukládají do tabulky worker_info (zapisuje se jen změna) a karta offline workeru je ukáže
# s poznámkou, že jsou z posledního spojení. Jen pro zobrazení: přidělování úloh, nástroje i test grafiky se řídí
# výhradně živým hlášením workeru.
# ------------------------------------------------------------------------------
WORKER_INFO_DIAG_KEYS = ("os", "host_os", "arch", "cpu_model", "cpu_topology", "physical_cores", "is_hybrid_cpu", "has_smt",
                         "e_core_count", "gpu")


# Síťové karty Dockeru a virtuálních strojů – počítač se přes ně probudit nedá
VIRTUAL_MACS = ("0242", "00155d", "005056", "000c29", "000569", "0a0027", "080027", "525400")


def clean_macs(macs) -> list:
    """Adresy skutečných síťových karet ve tvaru aa:bb:cc:dd:ee:ff, nejvýš 4 (2.19.0-dev.4)."""
    out = []
    for m in macs if isinstance(macs, (list, tuple)) else ():
        h = re.sub(r"[^0-9a-f]", "", str(m).lower())
        if len(h) == 12 and int(h, 16) and not int(h[1], 16) & 1 and not h.startswith(VIRTUAL_MACS):
            out.append(":".join(h[i:i + 2] for i in range(0, 12, 2)))
    return list(dict.fromkeys(out))[:4]


def worker_info_snapshot(telem: dict, version: str = "") -> dict:
    """Neměnná část hlášení workeru pro uložení (bez vytížení, průběhu a podobných okamžitých hodnot)."""
    diag = telem.get("diag") if isinstance(telem, dict) and isinstance(telem.get("diag"), dict) else {}
    d = {}
    for k in WORKER_INFO_DIAG_KEYS:
        v = diag.get(k)
        if v is None or v == "" or v == {} or v == []:
            continue
        if k == "gpu" and isinstance(v, dict):
            v = {kk: vv for kk, vv in v.items() if kk != "prog"}     # průběh testu grafiky je jen okamžitý stav
        d[k] = v
    snap = {"diag": d}
    for k in ("cores", "cores_total"):
        v = telem.get(k) if isinstance(telem, dict) else None
        if isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0:
            snap[k] = int(v)
    return {"telemetry": snap, "version": str(version or "")}


def remember_worker_info(w_name: str, telem: dict):
    """Uloží poslední známé údaje workeru, když se změnily (systém, verze, procesor, grafika). Zápis běží na pozadí,
    takže hlášení workeru na databázi nečeká; nepovedený zápis se tiše zopakuje při dalším hlášení (2.15.0-dev.23)."""
    if not w_name or not isinstance(telem, dict):
        return
    new = worker_info_snapshot(telem, worker_versions.get(w_name, ""))
    if not new["telemetry"]["diag"].get("os"):
        return                                                    # neúplné hlášení (bez systému) se neukládá
    if worker_macs.get(w_name):
        new["macs"] = list(worker_macs[w_name])
    with worker_last_info_lock:
        old = worker_last_info.get(w_name) or {}
        if all(old.get(k) == new.get(k) for k in ("telemetry", "version", "macs")):
            return
        if w_name in _worker_info_saving:
            return                                                # zápis už běží; případnou další změnu vezme příští hlášení
        _worker_info_saving.add(w_name)
    new["ts"] = int(time.time())
    try:
        threading.Thread(target=_save_worker_info, args=(w_name, new), daemon=True, name="worker-info-save").start()
    except Exception:
        with worker_last_info_lock:
            _worker_info_saving.discard(w_name)


def _save_worker_info(w_name: str, new: dict):
    """Zápis údajů workeru do databáze rovnou jako zapisovatel (BEGIN IMMEDIATE): při souběhu se zápisy jiných hlášení
    počká na zámek místo chyby „database is locked“ (WAL). Po neúspěchu do logu nic – zkusí se znovu při dalším hlášení."""
    ok = False
    prev_imm = set_tx_immediate(True)
    _worker_info_write_lock.acquire()                             # zápisy po jednom a vždy s posledním odhlášením, ne s tím ze začátku vlákna (2.19.0-dev.7)
    try:
        with worker_last_info_lock:
            left = (worker_last_info.get(w_name) or {}).get("left")
        new = dict({k: v for k, v in new.items() if k != "left"}, **({"left": left} if left else {}))
        payload = json.dumps(new, ensure_ascii=False)
        for attempt in range(3):
            db = SessionLocal()
            try:
                db.merge(models.WorkerInfo(worker_name=w_name, info=payload, updated_at=datetime.datetime.utcnow()))
                db.commit()
                ok = True
                break
            except Exception as e:
                try:
                    db.rollback()
                except Exception:
                    pass
                logger.debug(f"worker_info {w_name}: save attempt {attempt + 1} failed: {e.__class__.__name__}")
                time.sleep(0.5 * (attempt + 1))
            finally:
                db.close()
    except Exception:
        pass
    finally:
        _worker_info_write_lock.release()
        set_tx_immediate(prev_imm)
        with worker_last_info_lock:
            _worker_info_saving.discard(w_name)
            if ok:
                left = (worker_last_info.get(w_name) or {}).get("left")
                worker_last_info[w_name] = dict({k: v for k, v in new.items() if k != "left"}, **({"left": left} if left else {}))


def wait_worker_info_saved(timeout: float = 10.0) -> bool:
    """Počká, až doběhnou zápisy údajů workerů na pozadí (pro vypínání Manageru a testy)."""
    t_end = time.time() + max(0.0, float(timeout))
    while True:
        with worker_last_info_lock:
            if not _worker_info_saving:
                return True
        if time.time() >= t_end:
            return False
        time.sleep(0.05)


def load_worker_last_info() -> int:
    """Při startu Manageru načte poslední známé údaje workerů z databáze."""
    db = SessionLocal()
    try:
        rows = db.query(models.WorkerInfo).all()
        loaded = {}
        for r in rows:
            try:
                v = json.loads(r.info or "{}")
            except Exception:
                continue
            if isinstance(v, dict) and isinstance(v.get("telemetry"), dict):
                loaded[r.worker_name] = v
    finally:
        db.close()
    with worker_last_info_lock:
        worker_last_info.clear()
        worker_last_info.update(loaded)
    for w_name, v in loaded.items():
        if clean_macs(v.get("macs")):
            worker_macs.setdefault(w_name, clean_macs(v["macs"]))
    with worker_left_lock:
        for w_name, v in loaded.items():
            lf = v.get("left")
            if isinstance(lf, dict) and lf.get("reason") in LEAVE_REASONS and isinstance(lf.get("ts"), (int, float)):
                worker_left.setdefault(w_name, {"ts": float(lf["ts"]), "reason": lf["reason"]})
    return len(loaded)


def worker_os_kind(telem: dict) -> str:
    """'linux' / 'windows' podle hlášeného systému, '' = neznámý."""
    os_s = str((((telem or {}).get("diag")) or {}).get("os") or "").lower()
    if "linux" in os_s:
        return "linux"
    if "win" in os_s:
        return "windows"
    return ""


def worker_display_info(w_name: str) -> dict:
    """Údaje pro kartu workeru: živé hlášení; bez něj poslední známé z databáze (cached_ts = kdy); jinak prázdné.
    Živé hlášení bez systému (neúplné) se doplní neměnnými údaji z posledního známého."""
    live = worker_telemetry.get(w_name)
    with worker_last_info_lock:
        last = worker_last_info.get(w_name)
    if live:
        tel = live
        if last and not worker_os_kind(live):
            tel = dict(live)
            tel["diag"] = {**((last.get("telemetry") or {}).get("diag") or {}), **(live.get("diag") or {})}
        return {"telemetry": tel, "version": worker_versions.get(w_name, "?"), "cached_ts": 0}
    if last:
        return {"telemetry": last.get("telemetry") or {}, "version": worker_versions.get(w_name) or last.get("version") or "?",
                "cached_ts": int(last.get("ts") or 0)}
    return {"telemetry": {}, "version": worker_versions.get(w_name, "?"), "cached_ts": 0}


def worker_left_info(w_name: str) -> dict:
    """Platné odhlášení workeru {"ts", "reason"}; prázdné, když se worker od té doby ozval (nebo se neodhlásil)."""
    with worker_left_lock:
        inf = worker_left.get(w_name or "")
        if not inf:
            return {}
        if (active_workers.get(w_name) or 0) <= inf["ts"] + LEAVE_LATE_S:
            return dict(inf)
        worker_left.pop(w_name, None)
    _store_worker_left(w_name, None)
    return {}


def worker_seen_ts(w_name: str) -> float:
    """Kdy se worker naposledy ozval; 0 = nikdy, nebo se odhlásil (vypnutý počítač, ukončený program)."""
    return 0.0 if worker_left_info(w_name) else float(active_workers.get(w_name or "") or 0)


def note_worker_left(w_name: str, reason: str):
    """Worker se odhlásil: od teď se bere jako offline a do LEAVE_LATE_S nedostane žádnou úlohu."""
    inf = {"ts": time.time(), "reason": reason if reason in LEAVE_REASONS else "quit"}
    with worker_left_lock:
        worker_left[w_name] = inf
    _store_worker_left(w_name, inf)


def clear_worker_left(w_name: str):
    """Worker se znovu hlásí (start, probuzení počítače) – odhlášení už neplatí."""
    with worker_left_lock:
        had = worker_left.pop(w_name or "", None)
    if had:
        _store_worker_left(w_name, None)


def _store_worker_left(w_name: str, inf):
    """Důvod odhlášení k posledním známým údajům workeru (tabulka worker_info) – karta ho ukáže i po restartu
    Manageru. Zápis na pozadí; worker, o kterém nic uloženého není, zůstane jen v paměti."""
    with worker_last_info_lock:
        old = worker_last_info.get(w_name)
        if not old or (old.get("left") or None) == (inf or None):
            return
        new = {k: v for k, v in old.items() if k != "left"}
        if inf:
            new["left"] = dict(inf)
        worker_last_info[w_name] = new
        _worker_info_saving.add(w_name)
    try:
        threading.Thread(target=_save_worker_info, args=(w_name, new), daemon=True, name="worker-left-save").start()
    except Exception:
        with worker_last_info_lock:
            _worker_info_saving.discard(w_name)


def note_left_job(job, w_name: str):
    """Úloha vrácená do fronty, protože se její worker odhlásil. Po probuzení počítače v ní smí pokračovat – i s tím, jestli stála a jestli
    kvůli úloze Hned teď (frozen; bez něj by ji po ní už nikdo nepustil, 2.19.0-dev.7)."""
    with worker_left_lock:
        _lru_set(left_jobs, int(job.id), {"worker": w_name, "ts": time.time(), "paused": bool(getattr(job, "is_paused", False)), "frozen": int(getattr(job, "frozen_for", 0) or 0)}, 500)


def left_job(job_id: int, w_name: str) -> dict:
    """Záznam o úloze, kterou tomuhle workeru Manager vzal při odhlášení a nikdo ji mezitím nepřevzal."""
    with worker_left_lock:
        e = left_jobs.get(int(job_id))
        return dict(e) if e and e["worker"] == w_name else {}


def is_left_job(job_id: int) -> bool:
    """Vrátila se úloha do fronty při odhlášení workeru a nikdo ji mezitím nepřevzal?"""
    with worker_left_lock:
        return int(job_id) in left_jobs


def forget_left_job(job_id: int):
    with worker_left_lock:
        left_jobs.pop(int(job_id), None)


def record_telemetry_sample(w_name: str, telem: dict):
    if not w_name or not isinstance(telem, dict):
        return
    if "gpu" in telem:
        telem["gpu"] = _clean_gpu_load(telem.get("gpu"))
    diag = telem.get("diag")
    if isinstance(diag, dict):
        if "inputs_ok" not in diag and "nas_dl_ok" in diag:
            diag["inputs_ok"] = bool(diag["nas_dl_ok"])
        if "outputs_ok" not in diag and "nas_out_ok" in diag:
            diag["outputs_ok"] = bool(diag["nas_out_ok"])
        if "nas_dl_ok" not in diag and "inputs_ok" in diag:
            diag["nas_dl_ok"] = bool(diag["inputs_ok"])
        if "nas_out_ok" not in diag and "outputs_ok" in diag:
            diag["nas_out_ok"] = bool(diag["outputs_ok"])
        net = diag.get("net")
        if isinstance(net, dict) and "macs" in net:              # adresy karet zůstanou v Manageru, do stavu pro web nejdou
            macs = clean_macs(net.pop("macs"))
            if macs:
                worker_macs[w_name] = macs

    worker_telemetry[w_name] = telem
    remember_worker_info(w_name, telem)
    _note_worker_gpu_change(w_name)
    release_gpu_blocks_after_retest(w_name)
    hist = worker_telemetry_history.setdefault(w_name, deque(maxlen=60))
    now_ts = int(time.time())
    if not hist or (now_ts - hist[-1]["ts"]) >= 5:
        hist.append({
            "ts": now_ts,
            "time": datetime.datetime.now().strftime("%H:%M:%S"),
            "cpu_total": telem.get("cpu_total", 0.0),
            "cpu_hb": telem.get("cpu_hb", 0.0),
            "ram_used_gb": telem.get("ram_used_gb", 0.0),
            "ram_hb_gb": telem.get("ram_hb_gb", 0.0),
            **{f"gpu{i}{sfx}": (g.get(key) or 0.0)
               for i, g in enumerate(telem.get("gpu") or []) for sfx, key in (("", "util"), ("_hb", "hb"))},
        })


def find_probeable_file_in_dir(dir_path):
    best_f, best_sz = None, -1
    exts = ('.mkv', '.mp4', '.m4v', '.m2ts', '.ts', '.vob', '.avi', '.mov', '.wmv')
    try:
        for root_d, _, files in os.walk(dir_path):
            for f in files:
                fl = f.lower()
                if fl == "video_ts.vob" or fl.startswith("vts_01_0."):
                    continue
                if fl.endswith(exts):
                    fp = os.path.join(root_d, f)
                    try:
                        sz = os.path.getsize(fp)
                        if sz > best_sz:
                            best_sz, best_f = sz, fp
                    except Exception:
                        pass
    except Exception:
        pass
    return best_f


def parse_mpls_playitem_clips_only(mpls_bytes: bytes) -> list:
    if not mpls_bytes or len(mpls_bytes) < 64 or b"MPLS" not in mpls_bytes[:8]:
        return []
    clips = []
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
                if clip_id.isdigit() and codec_id == b"M2TS" and clip_id not in clips:
                    clips.append(clip_id)
                pos += 2 + item_len
    except Exception:
        pass
    if not clips:
        for c in re.findall(rb"(\d{5})M2TS", mpls_bytes):
            cs = c.decode("ascii")
            if cs not in clips:
                clips.append(cs)
    return clips


def inspect_bluray_iso_via_7z(iso_path: str, mpls_upper: str = "") -> int:
    sz_bin = resolve_manager_own_tool("7z") or shutil.which("7zz") or shutil.which("7z")
    if not sz_bin or not os.path.isfile(iso_path):
        return 0
    try:
        clips = []
        if mpls_upper:
            res_mpls = subprocess.run(
                [sz_bin, "e", "-so", iso_path, f"-ir!*{mpls_upper}", f"-ir!*{mpls_upper.lower()}"],
                capture_output=True, timeout=20
            )
            mpls_bytes = res_mpls.stdout or b""
            if b"MPLS" in mpls_bytes[:8]:
                clips = parse_mpls_playitem_clips_only(mpls_bytes)

        res_list = subprocess.run([sz_bin, "l", "-slt", iso_path], capture_output=True, text=True, errors="ignore", timeout=25)
        clip_sizes, curr_p = {}, ""
        for line in (res_list.stdout or "").splitlines():
            ls = line.strip()
            if ls.startswith("Path = "):
                curr_p = os.path.basename(ls[7:].strip().replace("\\", "/")).upper()
            elif ls.startswith("Size = ") and curr_p.endswith(".M2TS"):
                c_id = curr_p[:5]
                try:
                    sv = int(ls[7:].strip())
                    if sv > 0:
                        clip_sizes[c_id] = max(clip_sizes.get(c_id, 0), sv)
                except Exception:
                    pass
        if clips:
            matched_sz = sum(clip_sizes.get(c_id, 0) for c_id in clips if c_id in clip_sizes)
            if matched_sz > 0:
                return matched_sz
        if clip_sizes:
            return max(clip_sizes.values())
    except Exception:
        pass
    return 0


def inspect_bluray_playlist_bytes(source_path: str, mpls_name: str = "", min_valid_bytes: int = 100 * 1024 * 1024) -> int:
    if not source_path or not os.path.exists(source_path):
        return 0
    mpls_up = (mpls_name or "").strip().upper()
    if mpls_up and not mpls_up.endswith(".MPLS"):
        mpls_up = f"{int(mpls_up):05d}.MPLS" if mpls_up.isdigit() else ""

    eff_min_pl = 5 * 1024 * 1024 if mpls_up else min_valid_bytes
    ck = (source_path, mpls_up or "__AUTO__")
    with media_cache_lock:
        cached_sz = iso_playlist_size_cache.get(ck)
    if cached_sz is not None and cached_sz >= eff_min_pl:
        return cached_sz

    if os.path.isdir(source_path):
        try:
            if mpls_up:
                for root_d, _, files in os.walk(source_path):
                    for f in files:
                        if f.upper() == mpls_up:
                            with open(os.path.join(root_d, f), "rb") as mf:
                                clips = parse_mpls_playitem_clips_only(mf.read())
                            if clips:
                                stream_d = os.path.join(os.path.dirname(root_d), "STREAM")
                                if os.path.isdir(stream_d):
                                    pl_b = 0
                                    for c_id in clips:
                                        for ext_c in (".m2ts", ".M2TS"):
                                            cfp = os.path.join(stream_d, c_id + ext_c)
                                            if os.path.isfile(cfp):
                                                pl_b += os.path.getsize(cfp)
                                                break
                                    if pl_b >= eff_min_pl:
                                        with media_cache_lock:
                                            _lru_set(iso_playlist_size_cache, ck, pl_b, ISO_SIZE_CACHE_MAX)
                                        return pl_b
            largest_f = find_probeable_file_in_dir(source_path)
            if largest_f and os.path.isfile(largest_f):
                lsz = os.path.getsize(largest_f)
                if lsz >= eff_min_pl:
                    with media_cache_lock:
                        _lru_set(iso_playlist_size_cache, ck, lsz, ISO_SIZE_CACHE_MAX)
                    return lsz
        except Exception:
            pass
        return 0

    if os.path.isfile(source_path) and source_path.lower().endswith(".iso"):
        iso_sz = os.path.getsize(source_path)
        eff_min = eff_min_pl if mpls_up else (max(min_valid_bytes, 500 * 1024 * 1024) if iso_sz > 2 * (1024**3) else min_valid_bytes)
        try:
            with open(source_path, "rb") as f:
                buf = f.read(64 * 1024 * 1024)
            if len(buf) >= 65536:
                efe_sz, efe_pos = {}, {}
                b_len = len(buf)
                part_lba = 0                         # začátek oddílu na disku (Partition Descriptor, tag 5)
                for pos in range(32 * 2048, min(b_len - 2048, 512 * 2048), 2048):
                    if struct.unpack_from("<H", buf, pos)[0] == 5 and struct.unpack_from("<I", buf, pos + 12)[0] == pos // 2048:
                        part_lba = struct.unpack_from("<I", buf, pos + 188)[0]
                        break
                for pos in range(0, b_len - 2048, 2048):
                    tid = struct.unpack_from("<H", buf, pos)[0]
                    if tid in (261, 266):
                        tloc = struct.unpack_from("<I", buf, pos + 12)[0]
                        ilen = struct.unpack_from("<Q", buf, pos + 56)[0]
                        if tloc > 0 and ilen > 0:
                            efe_sz[tloc], efe_pos[tloc] = ilen, pos

                if efe_sz:
                    m2ts_map, mpls_lbn = {}, None
                    for m in re.finditer(rb"(?:\x08([0-9]{5}\.(?:M2TS|MPLS|m2ts|mpls))|\x10((?:\x00[0-9A-Za-z\.]){10}))", buf):
                        mpos = m.start()
                        fn = m.group(1).decode("ascii", errors="ignore").upper() if m.group(1) else m.group(2)[1::2].decode("ascii", errors="ignore").upper()
                        fstart = mpos - 38
                        if fstart >= 0 and buf[fstart:fstart + 2] == b"\x01\x01":
                            lbn = struct.unpack_from("<I", buf, fstart + 24)[0]
                            if fn.endswith(".M2TS") and lbn in efe_sz:
                                cid = fn[:5]
                                m2ts_map[cid] = max(m2ts_map.get(cid, 0), efe_sz[lbn])
                            elif mpls_up and fn == mpls_up:
                                mpls_lbn = lbn

                    if m2ts_map and mpls_lbn and mpls_lbn in efe_pos:
                        epos = efe_pos[mpls_lbn]
                        tid = struct.unpack_from("<H", buf, epos)[0]
                        iflags = struct.unpack_from("<H", buf, epos + 30)[0] & 0x07
                        lea = struct.unpack_from("<I", buf, epos + (208 if tid == 266 else 168))[0]
                        adoff = epos + (216 if tid == 266 else 176) + lea
                        mbuf = b""
                        if iflags == 3 and adoff + 64 < b_len:
                            mbuf = buf[adoff:adoff + min(efe_sz[mpls_lbn], 16384)]
                        elif iflags in (0, 1) and adoff + 8 <= b_len:
                            adlbn = struct.unpack_from("<I", buf, adoff + 4)[0]
                            # 2.17.0-dev.16: od začátku oddílu, ne od záznamu souboru – ten leží v metadatovém souboru (UDF 2.50)
                            # a posun ukazoval na jiný playlist (Er Ist Wieder Da: 24 MB místo 21,8 GB)
                            tpos = (part_lba + adlbn) * 2048 if part_lba else -1
                            if 0 <= tpos < b_len - 2048 and buf[tpos:tpos + 4] == b"MPLS":
                                mbuf = buf[tpos:tpos + min(efe_sz[mpls_lbn], 65536)]

                        if mbuf and b"MPLS" in mbuf[:8]:
                            clips = parse_mpls_playitem_clips_only(mbuf)
                            if clips and all(cid in m2ts_map for cid in clips):
                                tot_b = sum(m2ts_map.get(cid, 0) for cid in clips)
                                if tot_b >= max(eff_min, min_valid_bytes):      # menší, než film může mít → ověří 7-Zip
                                    with media_cache_lock:
                                        _lru_set(iso_playlist_size_cache, ck, tot_b, ISO_SIZE_CACHE_MAX)
                                    return tot_b

                    if not mpls_up and m2ts_map:
                        max_m2ts = max(m2ts_map.values())
                        if max_m2ts >= eff_min:
                            res_sz = iso_sz if (iso_sz > 20 * (1024**3) and max_m2ts < iso_sz * 0.35) else max_m2ts
                            with media_cache_lock:
                                _lru_set(iso_playlist_size_cache, ck, res_sz, ISO_SIZE_CACHE_MAX)
                            return res_sz
        except Exception:
            pass

        sz_fb = inspect_bluray_iso_via_7z(source_path, mpls_up)
        if sz_fb >= eff_min:
            res_sz = iso_sz if (not mpls_up and iso_sz > 20 * (1024**3) and sz_fb < iso_sz * 0.35) else sz_fb
            with media_cache_lock:
                _lru_set(iso_playlist_size_cache, ck, res_sz, ISO_SIZE_CACHE_MAX)
            return res_sz
    return 0


def estimate_disc_bitrates_from_size_and_duration(src_size_bytes: int, duration_sec: float, payload: dict = None, existing_a_kbps: int = 0):
    if not src_size_bytes or src_size_bytes < 50 * 1024 * 1024 or not duration_sec or duration_sec <= 30.0:
        return 0, existing_a_kbps or 0

    a_kbps = int(existing_a_kbps or 0)
    if a_kbps <= 0 and payload:
        it, j_node = unwrap_job_payload_nodes(payload)
        if it:
            t_meta = it.get("Title") if isinstance(it.get("Title"), dict) else {}
            s_info = it.get("SourceTitleInfo") if isinstance(it.get("SourceTitleInfo"), dict) else {}
            for at in (t_meta.get("AudioList") or s_info.get("AudioTracks") or []):
                if isinstance(at, dict):
                    br_r = int(at.get("BitRate") or at.get("Bitrate") or 0)
                    dl = str(at.get("Description") or "").lower()
                    if 1000 < br_r <= 8000000:
                        a_kbps += int(round(br_r / 1000.0))
                    elif any(k in dl for k in ("dts-hd", "truehd", "dts-x", "atmos")):
                        a_kbps += 3200
                    elif "pcm" in dl:
                        a_kbps += 1536
                    elif "ac3" in dl or "dts" in dl:
                        a_kbps += 640
            if a_kbps <= 0 and j_node:
                a_tr = j_node.get("AudioTracks") or ((j_node.get("Audio") or {}).get("AudioList") if isinstance(j_node.get("Audio"), dict) else []) or []
                for t in a_tr:
                    if isinstance(t, dict):
                        enc = t.get("Encoder")
                        es = str(enc.get("ShortName") if isinstance(enc, dict) else (enc or "")).lower()
                        if "dtshd" in es or "truehd" in es:
                            a_kbps += 3200
                        elif any(k in es for k in ("dts", "ac3", "eac3")):
                            a_kbps += 640
        a_kbps = min(a_kbps, 12000)

    if a_kbps <= 0:
        a_kbps = 2500

    stream_payload_bytes = int(src_size_bytes * 0.94)
    total_kbps = int(round((stream_payload_bytes * 8.0) / (float(duration_sec) * 1000.0)))
    eff_a = min(a_kbps, int(total_kbps * 0.35))
    v_kbps = max(0, total_kbps - eff_a) if total_kbps > eff_a + 1000 else 0
    return (0 if v_kbps == 2500 else v_kbps), eff_a


def extract_title_and_range_from_job_node(job_node: dict, root_payload: dict = None):
    if not isinstance(job_node, dict):
        return 1, "", ""
    src_d = job_node.get("Source") if isinstance(job_node.get("Source"), dict) else {}
    r_title = (root_payload.get("Title") if isinstance(root_payload, dict) and isinstance(root_payload.get("Title"), dict) else {})
    title = job_node.get("Title")
    if title is None:
        title = src_d.get("Title") if src_d.get("Title") is not None else r_title.get("Index", 1)
    rng = src_d.get("Range") if isinstance(src_d.get("Range"), dict) else {}
    c_start = job_node.get("StartPoint")
    if c_start is None:
        c_start = job_node.get("ChapterStart") if job_node.get("ChapterStart") is not None else rng.get("Start", "")
    c_end = job_node.get("EndPoint")
    if c_end is None:
        c_end = job_node.get("ChapterEnd") if job_node.get("ChapterEnd") is not None else rng.get("End", "")
    return title, c_start, c_end


def extract_crop_and_dims_from_payload(payload: dict, job_node: dict):
    pic_n = job_node.get("Picture") if isinstance(job_node.get("Picture"), dict) else {}
    ui_s = payload.get("uiSettings") if isinstance(payload.get("uiSettings"), dict) else {}
    t_node = payload.get("Title") if isinstance(payload.get("Title"), dict) else {}
    s_info = payload.get("SourceTitleInfo") if isinstance(payload.get("SourceTitleInfo"), dict) else {}

    ct, cb, cl, cr = 0, 0, 0, 0
    has_crop = False

    cd = job_node.get("Cropping") or job_node.get("Crop") or pic_n.get("Crop")
    if isinstance(cd, dict):
        ct, cb, cl, cr = _to_int(cd.get("Top")), _to_int(cd.get("Bottom")), _to_int(cd.get("Left")), _to_int(cd.get("Right"))
        has_crop = True
    elif isinstance(cd, list) and len(cd) >= 4:
        ct, cb, cl, cr = _to_int(cd[0]), _to_int(cd[1]), _to_int(cd[2]), _to_int(cd[3])
        has_crop = True

    flist = (job_node.get("Filters") or {}).get("FilterList") if isinstance(job_node.get("Filters"), dict) else []
    fw, fh = 0, 0
    lv = hbx.libhb_json_version(job_node, payload, manager_hb_version()) if isinstance(flist, list) and flist else "1.11"
    if isinstance(flist, list):
        for flt in flist:
            if isinstance(flt, dict) and isinstance(flt.get("Settings"), dict):
                fid = flt.get("ID")
                st = flt["Settings"]
                # Filtr CROP_SCALE (HandBrake 1.11: 20/21, 1.12: 23/24); okraje (PAD) nesmí být zaměněny za ořez
                is_crop_flt = (hbx.libhb_filter_name(fid, lv) in ("crop_scale", "crop_scale_vt")) or (fid is None and any(k in st for k in ("crop-top", "crop-bottom", "crop-left", "crop-right")))
                if is_crop_flt:
                    if not has_crop and any(k in st for k in ("crop-top", "crop-bottom", "crop-left", "crop-right", "top", "bottom", "left", "right")):
                        ct = _to_int(st.get("crop-top") if "crop-top" in st else st.get("top"))
                        cb = _to_int(st.get("crop-bottom") if "crop-bottom" in st else st.get("bottom"))
                        cl = _to_int(st.get("crop-left") if "crop-left" in st else st.get("left"))
                        cr = _to_int(st.get("crop-right") if "crop-right" in st else st.get("right"))
                        has_crop = True
                    if st.get("width") or st.get("height"):
                        fw, fh = _to_int(st.get("width")), _to_int(st.get("height"))

    if not has_crop and ui_s and any(k in ui_s for k in ("PictureTopCrop", "PictureBottomCrop", "PictureLeftCrop", "PictureRightCrop")):
        ct, cb, cl, cr = _to_int(ui_s.get("PictureTopCrop")), _to_int(ui_s.get("PictureBottomCrop")), _to_int(ui_s.get("PictureLeftCrop")), _to_int(ui_s.get("PictureRightCrop"))
        has_crop = True

    if not has_crop and isinstance(t_node.get("Crop"), list) and len(t_node["Crop"]) >= 4:
        tc = t_node["Crop"]
        ct, cb, cl, cr = _to_int(tc[0]), _to_int(tc[1]), _to_int(tc[2]), _to_int(tc[3])
        has_crop = True

    if not has_crop and isinstance(s_info.get("AutoCropDimensions"), dict):
        ac = s_info["AutoCropDimensions"]
        ct, cb, cl, cr = _to_int(ac.get("Top")), _to_int(ac.get("Bottom")), _to_int(ac.get("Left")), _to_int(ac.get("Right"))

    tw = _to_int(job_node.get("Width") or pic_n.get("Width") or fw or ui_s.get("scale_width") or ui_s.get("PictureWidth"))
    th = _to_int(job_node.get("Height") or pic_n.get("Height") or fh or ui_s.get("scale_height") or ui_s.get("PictureHeight"))
    mw = _to_int(job_node.get("MaxWidth") or pic_n.get("MaxWidth") or ui_s.get("PictureWidth") or ui_s.get("maxWidth"))
    mh = _to_int(job_node.get("MaxHeight") or pic_n.get("MaxHeight") or ui_s.get("PictureHeight") or ui_s.get("maxHeight"))

    return ct, cb, cl, cr, tw, th, mw, mh


def translate_path_for_manager(path_str):
    full_p, _, found = resolve_input_path_smart(path_str, get_manager_inputs_dir())
    return full_p if found else ""      # nenalezený zdroj se nesondáží (a nikdy ne mimo Inputs)


def format_duration(seconds):
    if not seconds or seconds <= 0:
        return "N/A"
    h, m = int(seconds // 3600), int((seconds % 3600) // 60)
    return f"{h:02d}h {m:02d}m" if h > 0 else f"{m:02d}m"


def classify_pixels(width, height):
    w, h = _to_int(width), _to_int(height)
    if w <= 0 and h <= 0:
        return None
    if w >= 2500 or h >= 1400:
        return "4K"
    if w >= 1600 or h >= 900:
        return "1080p"
    if w >= 1000 or h >= 650:
        return "720p"
    return "576p" if h >= 520 else "480p"


def _measured_later(src: str, tag: str, kind: str, field: str) -> int:
    """Údaj o zdroji z mezipaměti; když ještě není změřený, zařadí měření na pozadí → 0."""
    ck = f"{src}::{tag}"
    with media_cache_lock:
        c = media_cache.get(ck)
        if isinstance(c, dict):
            return int(c.get(field) or 0)
        if ck in ffprobe_queued_paths:
            return 0
        _lru_set(ffprobe_queued_paths, ck, True, 5000)
    ffprobe_queue.put((ck, src, 0, "", kind))
    return 0


def file_vkbps_cached(src: str) -> int:
    """Datový tok obrazu souboru (kb/s), P14."""
    return _measured_later(src, "VBR", "vbr", "vkbps")


def disc_bytes_cached(src: str) -> int:
    """Velikost celého disku (složka nebo ISO): tolik worker kopíruje, když titul neskládá Pre-Muxem (odhad času, 2.19.0-dev.3)."""
    return _measured_later(src, "DISC", "disc", "bytes")


def _probe_disc_bytes(raw_p: str) -> int:
    p = translate_path_for_manager(raw_p)
    try:
        if p and os.path.isfile(p):
            return os.path.getsize(p)
        return sum(os.path.getsize(os.path.join(d, f)) for d, _, ff in os.walk(p) for f in ff) if p else 0
    except OSError:
        return 0


def _probe_file_vkbps(raw_p: str) -> int:
    """Datový tok obrazu souboru: statistika BPS z MKV (mkvmerge), jinak bit_rate stopy (MP4), jinak celkový datový tok
    souboru (stejně jako Příprava – job_editor._source_vkbps); jen čtení hlavičky."""
    p = raw_p if (raw_p and os.path.isabs(raw_p) and os.path.isfile(raw_p) and is_path_within(get_manager_inputs_dir(), raw_p)) \
        else translate_path_for_manager(raw_p)
    if not p or not os.path.isfile(p) or p.lower().endswith(".iso"):
        return 0
    fp_bin = resolve_manager_own_tool("ffprobe") or shutil.which("ffprobe") or "ffprobe"
    try:
        cmd = [fp_bin, "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=bit_rate:stream_tags:format=bit_rate",
               "-of", "json", p]
        d = json.loads(subprocess.check_output(cmd, stderr=subprocess.STDOUT, text=True, timeout=12))
        st = (d.get("streams") or [{}])[0] or {}
        tags = {str(k).upper(): v for k, v in (st.get("tags") or {}).items()}
        for k in ("BPS", "BPS-ENG"):
            if str(tags.get(k) or "").isdigit():
                return int(tags[k]) // 1000
        if str(st.get("bit_rate") or "").isdigit():
            return int(st["bit_rate"]) // 1000
        fb = str(((d.get("format") or {}).get("bit_rate")) or "")
        if fb.isdigit():
            return int(fb) // 1000
    except Exception:
        pass
    return 0


# Čekající úlohy, jejichž zdroj není celý – kopíruje se, nebo se nestáhl (2.20.0-dev.7): {id: výsledek source_check.look + "ok" (uživatel
# chce převést i tak)}. Plní je jen source_watch_loop; přidělování, plán a web čtou.
source_cut = {}
_source_whole = set()           # úlohy s ověřeným zdrojem; sám se nezmenší, znovu se nečte
_source_new = {}                # ještě neověřené úlohy: odkdy na ně přidělování čeká
_source_loop = [False]          # běží source_watch_loop? (bez něj by se neověřilo nic)
SOURCE_CHECK_S = 30
SOURCE_FIRST_S = float(os.environ.get("HB_SOURCE_FIRST_S") or 30)          # nejdéle tolik počká přidělení na první ověření zdroje (NAS neodpovídá → dál jako dřív); 0 = starší regresní testy


def source_held() -> set:
    """Úlohy, které se nepřidělí, dokud jejich zdroj není celý nebo uživatel nedá Převést i tak."""
    return {i for i, c in list(source_cut.items()) if not c["ok"]}


def source_new(jid: int) -> bool:
    """Ještě se neví, jestli je zdroj úlohy celý – právě ji někdo přidal, nebo se Manager teprve rozběhl (2.20.0-dev.16)? Ověření trvá
    zlomek vteřiny, worker ji dostane při dalším dotazu."""
    if not _source_loop[0] or jid in _source_whole or jid in source_cut:
        return False
    t = _source_new.get(jid)
    if t is None:
        t = _source_new[jid] = time.monotonic()
        source_check.wake.set()
    return time.monotonic() - t < SOURCE_FIRST_S


def _source_clips(jid: int, root: str):
    """Klipy titulu úlohy na disku Blu-ray – neúplný bonus na stejném disku nevadí. None = všechny."""
    import disc_structure as ds
    import prep
    db = SessionLocal()
    try:
        payload = db.query(models.Job.hb_json_payload).filter(models.Job.id == jid).scalar()
    finally:
        db.close()
    try:
        bd = source_check.find(root, "BDMV") or root
        p = source_check.find(source_check.find(bd, "PLAYLIST"), prep._premux_title_key(None, payload) + ".MPLS")
        with open(p, "rb") as f:
            m = ds.parse_mpls(f.read(), os.path.basename(p), {})
        return {it["clip"] for it in m["items"]} if m and m["items"] else None
    except (OSError, KeyError, TypeError):
        return None


def source_watch_step() -> bool:
    """Ověří zdroje čekajících úloh: novou úlohu jednou, s neúplným zdrojem znovu, dokud není celý. True = fronta se má přepočítat."""
    db = SessionLocal()
    try:
        rows = db.query(models.Job.id, models.Job.source_path, models.Job.original_filename, models.Job.cut_ok).filter(
            models.Job.status.in_(["WAITING", "PAUSED"])).order_by(models.Job.priority.asc(), models.Job.created_at.asc(), models.Job.id.asc()).all()      # první ve frontě se ověří první
    finally:
        db.close()                                     # disk se čte bez otevřené databáze
    ids, changed, seen, sizes = {r[0] for r in rows}, False, {}, {}
    _source_whole.intersection_update(ids)
    for i in [i for i in source_cut if i not in ids]:
        source_cut.pop(i, None)
    for i in [i for i in list(_source_new) if i not in ids or i in _source_whole or i in source_cut]:
        _source_new.pop(i, None)
    for jid, src, name, ok in rows:
        if jid in _source_whole:
            continue
        path, old = translate_path_for_manager(src), source_cut.get(jid)
        clips = _source_clips(jid, path) if path and os.path.isdir(path) else None
        key = (path, tuple(sorted(clips or ())))
        if key not in seen:
            seen[key] = (source_check.look(path, clips, old) if path else {}) or ({} if source_check.readable(path, get_manager_inputs_dir()) else None)
        m = seen[key]
        if m is None:
            _source_new[jid] = -math.inf               # zdroj teď nejde číst (výpadek NASu): nechat, jak to bylo, a zeptat se příště; přidělení na to nečeká
            continue
        if not m:
            _source_whole.add(jid)
            if source_cut.pop(jid, None):
                changed = True
                if path and os.path.isfile(path):
                    sizes[jid] = os.path.getsize(path)
                append_manager_log(T("mgr_source_whole", jid, name))
            continue
        source_cut[jid] = dict(m, ok=bool(ok) or bool(old and old["ok"]))
        if not old:
            changed = True
            append_manager_log(T("mgr_source_grow" if m["grow"] else "mgr_source_cut", jid, name, f"{(m['want'] - m['have']) / 1024 ** 3:.1f}" if m["have"] else "?"))
    if sizes:                                          # odhady jinak počítají s velikostí, kterou měl zdroj při zařazení
        prev, db = set_tx_immediate(True), SessionLocal()
        try:
            for jid, size in sizes.items():
                db.query(models.Job).filter(models.Job.id == jid).update({"src_size_bytes": size}, synchronize_session=False)
            db.commit()
        finally:
            db.close()
            set_tx_immediate(prev)
    return changed


def source_watch_loop():
    """Zdroje čte jen tohle vlákno – když NAS neodpovídá, přidělování na něj nečeká."""
    import smart_queue as sq
    _source_loop[0] = True
    while True:
        try:
            if source_watch_step():
                sq.touch()
        except Exception as e:
            logger.warning(f"source check: {type(e).__name__}: {e}")
        source_check.wake.wait(SOURCE_CHECK_S)
        source_check.wake.clear()


def ffprobe_worker_loop():
    global media_cache_version
    dirty = 0
    while True:
        ck = None
        try:
            item = ffprobe_queue.get()
            ck, raw_p, t_num = item[0], item[1], item[2]
            if len(item) > 4 and item[4] == "vbr":
                vk = _probe_file_vkbps(raw_p)
                with media_cache_lock:
                    _lru_set(media_cache, ck, {"vkbps": vk if 50 <= vk <= 1000000 else 0}, MEDIA_CACHE_MAX)
                    media_cache_version += 1
                continue
            if len(item) > 4 and item[4] == "disc":
                n_b = _probe_disc_bytes(raw_p)
                with media_cache_lock:
                    _lru_set(media_cache, ck, {"bytes": n_b}, MEDIA_CACHE_MAX)
                    media_cache_version += 1
                continue
            mpls_hint = item[3] if len(item) > 3 else ""
            w, h, dur_s, det_mpls, src_bytes = 0, 0, 0.0, str(mpls_hint or ""), 0
            is_disc_p = False

            trans_p = (
                raw_p
                if (raw_p and os.path.isabs(raw_p) and os.path.exists(raw_p) and is_path_within(get_manager_inputs_dir(), raw_p))
                else translate_path_for_manager(raw_p)
            )
            if trans_p and os.path.exists(trans_p):
                if trans_p.lower().endswith('.iso') or os.path.isdir(trans_p):
                    is_disc_p = True
                    hb_bin = resolve_manager_own_tool("hbcli") or shutil.which("HandBrakeCLI")
                    if hb_bin:
                        try:
                            # Blu-ray s názvy playlistů velkými písmeny: HandBrake čte zrcadlo disku (workers/bd_names.py)
                            hb_in = bd_names.hb_view(trans_p, os.path.join(DATA_DIR, "prep", "mirror"))
                            s_res = tool_procs.run([hb_bin, "-i", hb_in, "-t", str(t_num or 1), "--previews", "2:0", "--scan"], capture_output=True, text=True, errors="ignore", timeout=60)
                            s_out = (s_res.stdout or "") + "\n" + (s_res.stderr or "")
                            m_sz = re.search(r"\+\s*size:\s*(\d+)x(\d+)", s_out)
                            if m_sz:
                                w, h = int(m_sz.group(1)), int(m_sz.group(2))
                            m_dur = re.search(r"\+\s*duration:\s*(\d+):(\d+):(\d+)", s_out)
                            if m_dur:
                                dur_s = int(m_dur.group(1)) * 3600 + int(m_dur.group(2)) * 60 + float(m_dur.group(3))
                            m_pl = re.search(r"\+\s*playlist:\s*(\d+\.MPLS)", s_out, re.IGNORECASE)
                            if m_pl:
                                det_mpls = m_pl.group(1).upper()
                        except Exception:
                            pass
                    try:
                        min_sz = 100 * 1024 * 1024 if dur_s >= 1200 else 1024 * 1024
                        pl_b = inspect_bluray_playlist_bytes(trans_p, det_mpls, min_valid_bytes=min_sz)
                        if pl_b >= min_sz:
                            src_bytes = int(pl_b)
                    except Exception:
                        pass

                if w == 0 and h == 0:
                    t_file = find_probeable_file_in_dir(trans_p) if os.path.isdir(trans_p) else trans_p
                    if t_file and os.path.isfile(t_file) and not t_file.lower().endswith('.iso'):
                        fp_bin = resolve_manager_own_tool("ffprobe") or shutil.which("ffprobe") or "ffprobe"
                        try:
                            cmd = [fp_bin, "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height:format=duration", "-of", "json", t_file]
                            d = json.loads(subprocess.check_output(cmd, stderr=subprocess.STDOUT, text=True, timeout=12))
                            st = d.get("streams") or []
                            if st:
                                w, h = int(st[0].get("width") or 0), int(st[0].get("height") or 0)
                            fmt = d.get("format") or {}
                            if fmt.get("duration"):
                                dur_s = float(fmt["duration"])
                        except Exception:
                            pass

            if w > 0 or h > 0 or src_bytes > 0:
                c_obj = {"w": w, "h": h, "dur": dur_s}
                if det_mpls:
                    c_obj["mpls"] = det_mpls
                if src_bytes > 0:
                    c_obj["src_bytes"] = src_bytes
                if is_disc_p:
                    c_obj["is_disc"] = True
                with media_cache_lock:
                    _lru_set(media_cache, ck, c_obj, MEDIA_CACHE_MAX)
                    media_cache_version += 1
                dirty += 1
                if dirty >= 5 or ffprobe_queue.empty():
                    save_media_cache()
                    dirty = 0
            else:
                with media_cache_lock:
                    _lru_set(media_cache, ck, {"w": 0, "h": 0, "dur": 0.0}, MEDIA_CACHE_MAX)
        except Exception as e:
            logger.error(f"Error in ffprobe_worker_loop: {e}")
        finally:
            if ck is not None:
                with media_cache_lock:
                    ffprobe_queued_paths.pop(ck, None)
            try:
                ffprobe_queue.task_done()
            except Exception:
                pass


def get_job_media_info_ext(job):
    if job.id is not None:
        with media_cache_lock:
            ce = job_info_cache.get(job.id)
            cur_ver = media_cache_version
        if ce and ce[0] == cur_ver and ce[1][0] not in ("Neznámé", "Unknown") and ce[1][3] > 0:
            return ce[1]

    try:
        pl, j_node = unwrap_job_payload_nodes(job.hb_json_payload)
        if not pl:
            return T("job_unknown"), T("job_unknown"), T("job_unavailable"), 0.0, T("job_unknown_preset")

        s_info = pl.get("SourceTitleInfo") or j_node.get("SourceTitleInfo") or pl.get("Title") or {}
        st_node = pl.get("Statistics") if isinstance(pl.get("Statistics"), dict) else {}
        ui_s = pl.get("uiSettings") if isinstance(pl.get("uiSettings"), dict) else {}

        t_num, _, _ = extract_title_and_range_from_job_node(j_node, pl)

        preset_n = T("job_unknown_preset")
        if pl.get("SelectedPresetKey"):
            preset_n = str(pl.get("SelectedPresetKey"))
        elif ui_s:
            pf, ps = str(ui_s.get("PresetFullName") or ""), str(ui_s.get("PresetName") or "")
            if pf and "/" in pf:
                preset_n = pf.rsplit("/", 1)[-1].strip() or ps or T("job_custom_preset")
            elif ps:
                preset_n = (ps + ")") if ("(" in ps and ")" not in ps) else ps
        elif j_node.get("PresetName"):
            preset_n = str(j_node.get("PresetName"))

        ct, cb, cl, cr, tw, th, mw, mh = extract_crop_and_dims_from_payload(pl, j_node)
        disp_w = _to_int(j_node.get("DisplayWidth"))
        par_x = _to_int(j_node.get("PixelAspectX") or (j_node.get("PAR") or {}).get("Num"))
        par_y = _to_int(j_node.get("PixelAspectY") or (j_node.get("PAR") or {}).get("Den"))

        in_w, in_h = 0, 0
        r_obj = s_info.get("Resolution") if isinstance(s_info, dict) else {}
        g_obj = s_info.get("Geometry") if isinstance(s_info, dict) else {}
        if isinstance(r_obj, dict) and (r_obj.get("Width") or r_obj.get("Height")):
            in_w, in_h = _to_int(r_obj.get("Width")), _to_int(r_obj.get("Height"))
        elif isinstance(g_obj, dict) and (g_obj.get("Width") or g_obj.get("Height")):
            in_w, in_h = _to_int(g_obj.get("Width")), _to_int(g_obj.get("Height"))
        elif isinstance(s_info, dict) and (s_info.get("Width") or s_info.get("Height")):
            in_w, in_h = _to_int(s_info.get("Width")), _to_int(s_info.get("Height"))
        else:
            src_o = j_node.get("Source")
            if isinstance(src_o, dict):
                sr = src_o.get("Resolution") if isinstance(src_o.get("Resolution"), dict) else {}
                in_w, in_h = _to_int(sr.get("Width") or src_o.get("Width")), _to_int(sr.get("Height") or src_o.get("Height"))
            if in_w == 0 and in_h == 0 and ui_s:
                in_w, in_h = _to_int(ui_s.get("source_width") or ui_s.get("SourceWidth")), _to_int(ui_s.get("source_height") or ui_s.get("SourceHeight"))

        dur_s = 0.0
        d_obj = s_info.get("Duration") if isinstance(s_info, dict) else None
        if isinstance(d_obj, dict) and (d_obj.get("Hours") is not None or d_obj.get("Minutes") is not None):
            dur_s = _to_int(d_obj.get("Hours")) * 3600 + _to_int(d_obj.get("Minutes")) * 60 + _to_int(d_obj.get("Seconds"))
        else:
            d_str = (d_obj if isinstance(d_obj, str) else "") or st_node.get("SourceLength") or st_node.get("ContentLength") or ""
            if d_str and isinstance(d_str, str) and d_str != "Not Available":
                pts = d_str.split(':')
                if len(pts) >= 3:
                    try:
                        dur_s = int(pts[0]) * 3600 + int(pts[1]) * 60 + float(pts[2])
                    except Exception:
                        pass

        src_p = extract_orig_source_from_payload(pl)
        t_ck = f"{src_p}::T{t_num}" if src_p else ""
        queue_probe = False
        with media_cache_lock:
            c_item = media_cache.get(t_ck) or media_cache.get(src_p)
            if t_ck and t_ck not in media_cache and t_ck not in ffprobe_queued_paths and (in_w == 0 or dur_s <= 0):
                _lru_set(ffprobe_queued_paths, t_ck, True, 5000)
                queue_probe = True
        if queue_probe:
            ffprobe_queue.put((t_ck, src_p, t_num))

        if in_w == 0 and in_h == 0:
            if c_item and (c_item.get("w") or c_item.get("h")):
                in_w, in_h = c_item.get("w", 0), c_item.get("h", 0)
                if dur_s <= 0:
                    dur_s = c_item.get("dur", 0.0)
            else:
                name_hint = f"{src_p or ''} {job.original_filename or ''}"
                is_down_4k = (
                    bool(re.search(r'(?:2160p|\buhd\b|\b4k\b)', name_hint, re.IGNORECASE))
                    or (th == 1080 and (ct + cb) > 0 and mw == 0)
                    or (tw == 1920 and disp_w > 1930)
                    or (tw == 1920 and par_x > par_y and par_y > 0)
                    or (th + ct + cb) > 1150
                    or (tw + cl + cr) > 2000
                )
                if is_down_4k:
                    in_w, in_h = 3840, 2160
                elif tw > 0 or th > 0:
                    in_w, in_h = tw + cl + cr, th + ct + cb
                elif mw > 0 or mh > 0:
                    in_w, in_h = mw, mh

        if dur_s <= 0 and c_item:
            dur_s = c_item.get("dur", 0.0)

        eff_w = tw or mw or in_w
        if th > 0:
            sc = (eff_w / in_w) if (in_w > 0 and eff_w > 0 and eff_w < in_w) else 1.0
            eff_h = int(round(th + (ct + cb) * sc))
        elif mh > 0:
            eff_h = min(in_h, mh) if in_h > 0 else mh
        else:
            eff_h = in_h or 1080

        if mw > 0 and eff_w > mw:
            eff_w = mw
        if mh > 0 and eff_h > mh:
            eff_h = mh

        in_lbl = classify_pixels(in_w, in_h) or T("job_unknown")
        out_lbl = classify_pixels(eff_w, eff_h) or "1080p"

        ranks = {"480p": 1, "576p": 2, "720p": 3, "1080p": 4, "4K": 5}
        if in_lbl in ranks and out_lbl in ranks and ranks[in_lbl] < ranks[out_lbl]:
            out_lbl = in_lbl

        res = (in_lbl, out_lbl, format_duration(dur_s), float(dur_s), preset_n)
        if job.id is not None and in_lbl not in ("Neznámé", "Unknown") and dur_s > 0:
            with media_cache_lock:
                _lru_set(job_info_cache, job.id, (media_cache_version, res), JOB_INFO_CACHE_MAX)
        return res
    except Exception:
        return T("job_unknown"), "1080p", T("job_unavailable"), 0.0, T("job_unknown_preset")


def get_job_media_info(job):
    in_l, out_l, dur_f, _, _ = get_job_media_info_ext(job)
    return in_l, out_l, dur_f


def get_job_height(job):
    explicit_h = _to_int(getattr(job, "height", 0))
    if explicit_h > 0:
        return explicit_h
    res_attr = str(getattr(job, "res_out", "") or "").strip()
    res_low = res_attr.lower()
    if res_low == "4k":
        return 2160
    if res_low == "1080p":
        return 1080
    if res_low == "720p":
        return 720
    if res_low in ("576p", "480p"):
        return 480
    # Fallback jen když res_out ještě nebylo vyplněno v DB
    out_h = get_job_media_info(job)[1]
    if str(out_h or "").strip().lower() == "4k":
        return 2160
    if out_h == "1080p":
        return 1080
    if out_h == "720p":
        return 720
    return 480


def get_job_weight(job) -> int:
    """3-úrovňová váha úlohy ve slotech: 4K (height >= 1400 / 4K příznak) = 4, 1080p (900..1399) = 2, SD/720p (< 900) = 1."""
    res_attr = str(getattr(job, "res_out", "") or "").strip().lower()
    if res_attr == "4k":
        return 4
    if res_attr == "1080p":
        return 2
    if res_attr in ("720p", "576p", "480p"):
        return 1
    h = get_job_height(job)
    if h >= 1400:
        return 4
    if h >= 900:
        return 2
    return 1


def worker_allows_4k(pol_or_cap) -> bool:
    if isinstance(pol_or_cap, str):
        return pol_or_cap.strip().lower() not in ("1080p", "sd", "720p")
    if pol_or_cap is None:
        return True
    cap = str(getattr(pol_or_cap, "capability", "all") or "all").strip().lower()
    if cap in ("1080p", "sd", "720p"):
        return False
    a4 = getattr(pol_or_cap, "allow_4k", None)
    return True if a4 is None else bool(a4)


def default_slots_for_worker(pol_or_cap) -> int:
    """Výchozí kapacita slotů podle nejvyšší povolené kvality: 4K = 4, 1080p = 2, SD/720p = 1."""
    if isinstance(pol_or_cap, str):
        cap = pol_or_cap.strip().lower()
        return 1 if cap in ("sd", "720p") else (2 if cap == "1080p" else 4)
    if pol_or_cap is None:
        return 4
    cap = str(getattr(pol_or_cap, "capability", "all") or "all").strip().lower()
    if cap in ("sd", "720p"):
        return 1
    if cap == "1080p":
        return 2
    a4 = getattr(pol_or_cap, "allow_4k", None)
    if a4 is False:
        return 2
    return 4
def sort_jobs_logic(jobs):
    def _key(j):
        cat = 0 if j.status in COMPUTE_ACTIVE_STATUSES else (1 if j.status == "WAITING_DISK" else (2 if j.status == "WAITING" else (3 if j.status == "PAUSED" else 4)))
        return (cat, j.priority, j.created_at, j.id)
    return sorted(jobs, key=_key)


def normalize_movie_name(name_str):
    if not name_str:
        return ""
    base, _ = os.path.splitext(extract_basename(name_str).lower())
    return re.sub(r'[\.\_\-\s]+', ' ', base).strip()


def extract_structured_encoding_params(job):
    pl, job_node = unwrap_job_payload_nodes(job.hb_json_payload)
    if not pl:
        return "unknown", "Unknown parameters", "default", "", None, 0, 0

    vid_d = job_node.get("Video") if isinstance(job_node.get("Video"), dict) else {}
    ui_s = pl.get("uiSettings") if isinstance(pl.get("uiSettings"), dict) else {}

    # Kodér: Windows GUI {ShortName, DisplayName}, libhb JSON / předvolba krátký název – vždy krátký název z katalogu
    # (hb_encoders), aby štítek „na čem úloha pojede“ a přidělování grafice nezávisely na formátu fronty.
    v_enc = hbe.canonical_encoder_id(job_node.get("VideoEncoder") or vid_d.get("Encoder") or ui_s.get("VideoEncoder")) or "default"

    is_cq_mode = (job_node.get("VideoEncodeRateType", 2) == 2) and not vid_d.get("Bitrate")
    rf_v = None
    v_abr = 0
    if is_cq_mode:
        rf_v = job_node.get("Quality")
        if rf_v is None:
            rf_v = vid_d.get("Quality") if vid_d.get("Quality") is not None else ui_s.get("VideoQualitySlider")
    else:
        try:
            v_abr = int(float(job_node.get("VideoBitrate") or vid_d.get("Bitrate") or 0))
        except Exception:
            v_abr = 0
    try:
        rf_fl = float(rf_v) if rf_v is not None else None
    except Exception:
        rf_fl = None

    vp_obj = job_node.get("VideoPreset") or vid_d.get("Preset") or ui_s.get("VideoPreset")
    v_preset = vp_obj.get("ShortName") if isinstance(vp_obj, dict) else str(vp_obj or "")
    v_extra = str(job_node.get("ExtraAdvancedArguments") or job_node.get("AdvancedEncoderOptions") or vid_d.get("Options") or ui_s.get("VideoOptionExtra") or "")

    ct, cb, cl, cr, tw, th, mw, mh = extract_crop_and_dims_from_payload(pl, job_node)
    w, h = tw or mw or 0, th or mh or 0
    crop = {"Top": ct, "Bottom": cb, "Left": cl, "Right": cr}

    a_tracks = job_node.get("AudioTracks")
    is_libhb_a = not isinstance(a_tracks, list)
    if is_libhb_a:
        a_tracks = (job_node.get("Audio") or {}).get("AudioList") if isinstance(job_node.get("Audio"), dict) else []
    a_sig = []
    for idx_a, t in enumerate(a_tracks or []):
        if isinstance(t, dict):
            sc = t.get("ScannedTrack") or t.get("SourceTrack") or {}
            tr = t.get("Track")
            t_num = (int(tr) + 1) if (tr is not None and is_libhb_a and "ScannedTrack" not in t and "SourceTrack" not in t) else (sc.get("TrackNumber") or tr or (idx_a + 1))
            enc = t.get("Encoder")
            enc_s = str(enc.get("ShortName") if isinstance(enc, dict) else (enc or ""))
            br_v = 0 if ("copy" in enc_s.lower() or "pass" in enc_s.lower()) else int(t.get("Bitrate") or 0)
            a_sig.append((int(t_num), enc_s, br_v))

    s_tracks = job_node.get("SubtitleTracks")
    is_libhb_s = not isinstance(s_tracks, list)
    if is_libhb_s:
        s_tracks = (job_node.get("Subtitle") or {}).get("SubtitleList") if isinstance(job_node.get("Subtitle"), dict) else []
    s_sig = []
    for idx_s, t in enumerate(s_tracks or []):
        if isinstance(t, dict):
            st = t.get("SourceTrack") or t.get("ScannedTrack") or {}
            tr = t.get("Track")
            t_num = (int(tr) + 1) if (tr is not None and is_libhb_s and "SourceTrack" not in t and "ScannedTrack" not in t) else (st.get("TrackNumber") or tr or (idx_s + 1))
            s_sig.append((int(t_num), bool(t.get("Forced")), bool(t.get("Burned") or t.get("Burn"))))

    t_num, ch_s, ch_e = extract_title_and_range_from_job_node(job_node, pl)
    sig_d = {
        "title": int(t_num or 1), "ch_start": ch_s, "ch_end": ch_e,
        "v_enc": v_enc, "rf": rf_fl, "v_preset": v_preset, "v_extra": v_extra,
        "w": w, "h": h, "crop": crop, "audio": a_sig, "subs": s_sig
    }
    if v_abr > 0:
        sig_d["v_abr"] = v_abr
    fp_h = hashlib.md5(json.dumps(sig_d, sort_keys=True).encode('utf-8')).hexdigest()

    rf_s = f"{hbe.quality_name(v_enc)}:{int(rf_fl) if rf_fl is not None and rf_fl.is_integer() else rf_fl}" if rf_fl is not None else (f"ABR:{v_abr}k" if v_abr > 0 else "ABR")
    sum_s = f"{v_enc} | {rf_s}" + (f" | {v_preset}" if v_preset else "") + f" | Audio:{len(a_sig)}x | Sub:{len(s_sig)}x"
    return fp_h, sum_s, v_enc, v_preset, rf_fl, len(a_sig), len(s_sig)


def get_job_encoding_fingerprint(job):
    fp_h, sum_s, _, _, rf_v, _, _ = extract_structured_encoding_params(job)
    return fp_h, sum_s, rf_v


def get_job_source_identity(job):
    pl, job_node = unwrap_job_payload_nodes(job.hb_json_payload)
    title, cs, ce = extract_title_and_range_from_job_node(job_node, pl)
    orig_s = extract_orig_source_from_payload(pl)
    _, rel_s, _ = resolve_input_path_smart(orig_s, get_manager_inputs_dir())
    rel_s = rel_s.lower().strip('/') or normalize_movie_name(job.original_filename)
    return (rel_s, str(title), str(cs), str(ce))


# ------------------------------------------------------------------------------
# Podezření na duplicitu: stejný zdrojový soubor (+ titul / kapitoly) a stejné parametry převodu
# (get_job_encoding_fingerprint – kodek, RF, preset, rozlišení, ořez, stopy) jako úloha, která už
# byla dokončena, nebo jako jiná úloha ve frontě. Jen upozornění v UI, nic se neblokuje.
# Klíč zdroje se počítá jen z textu cesty (bez přístupu na disk / SMB), výsledky se cachují.
# ------------------------------------------------------------------------------
_dup_key_cache = OrderedDict()     # job_id -> (ts, key)
_dup_cache_lock = threading.Lock()
_dup_hist_cache = {"sig": None, "index": {}}
DUP_KEY_TTL_S = 300
DUP_KEY_CACHE_MAX = 10000


def compute_job_duplicate_key_str(job) -> str:
    """Spočítá stabilní textový klíč duplicity (zdroj|titul|kapitoly|otisk) bez přístupu na disk."""
    try:
        pl, job_node = unwrap_job_payload_nodes(job.hb_json_payload)
        src = str(extract_orig_source_from_payload(pl) or job.source_path or "").replace("\\", "/").strip().rstrip("/").lower()
        if not src:
            return ""
        title, cs, ce = extract_title_and_range_from_job_node(job_node, pl)
        fp_h = get_job_encoding_fingerprint(job)[0]
        if not fp_h or fp_h == "unknown":
            return ""
        return f"{src}|{title}|{cs}|{ce}|{fp_h}"
    except Exception:
        return ""


def get_job_duplicate_key(job):
    """Textový klíč duplicity nebo None. Čte primárně perzistovaný sloupec `dup_key` (bez lazy loadu JSONu)."""
    dk = getattr(job, "dup_key", None)
    if isinstance(dk, str):
        return dk if dk else None
    now = time.time()
    if job.id:
        with _dup_cache_lock:
            hit = _dup_key_cache.get(job.id)
        if hit and now - hit[0] < DUP_KEY_TTL_S:
            return hit[1]
    key = compute_job_duplicate_key_str(job) or None
    if job.id:
        with _dup_cache_lock:
            _lru_set(_dup_key_cache, job.id, (now, key), DUP_KEY_CACHE_MAX)
    return key


def utc_iso(dt):
    """Čas z databáze (UTC bez pásma) pro web – s „Z“, jinak ho prohlížeč bere jako místní a ukáže o hodinu či dvě méně."""
    return dt.isoformat() + "Z" if dt else None


def get_completed_duplicate_index(db_session) -> dict:
    """klíč duplicity -> poslední dokončená úloha se stejným klíčem. Přepočítá se jen při změně historie a bez načítání JSONů."""
    try:
        cnt, mx_id, mx_ts = db_session.query(
            func.count(models.Job.id), func.max(models.Job.id), func.max(models.Job.completed_at)
        ).filter(models.Job.status == "COMPLETED").one()
    except Exception:
        with _dup_cache_lock:
            return _dup_hist_cache["index"]
    sig = (cnt, mx_id, str(mx_ts))
    with _dup_cache_lock:
        if _dup_hist_cache["sig"] == sig:
            return _dup_hist_cache["index"]
    idx = {}
    rows = (
        db_session.query(
            models.Job.id,
            models.Job.dup_key,
            models.Job.completed_at,
            models.Job.worker_name,
            models.Job.dest_path,
        )
        .filter(
            models.Job.status == "COMPLETED",
            models.Job.dup_key.isnot(None),
            models.Job.dup_key != "",
        )
        .all()
    )
    for jid, dk, comp_at, w_name, dest_p in rows:
        if not dk:
            continue
        prev = idx.get(dk)
        if prev and prev["id"] > jid:
            continue
        idx[dk] = {
            "id": jid,
            "completed_at": utc_iso(comp_at),
            "worker": w_name or "",
            "dest": dest_p or "",
        }
    with _dup_cache_lock:
        _dup_hist_cache.update(sig=sig, index=idx)
    return idx


def annotate_queue_duplicates(db_session, jobs, serialized):
    """Doplní do serializovaných úloh fronty `dup_done` (dokončená shoda) a `dup_queue` (ID shod ve frontě)."""
    try:
        hist = get_completed_duplicate_index(db_session)
        keys, by_key = {}, {}
        for j in jobs:
            if j.status in ("ERROR", "CANCELLED"):
                continue
            k = get_job_duplicate_key(j)
            if k:
                keys[j.id] = k
                by_key.setdefault(k, []).append(j.id)
        for d in serialized:
            k = keys.get(d.get("id"))
            if not k:
                continue
            h = hist.get(k)
            if h and h["id"] != d.get("id"):
                d["dup_done"] = h
            others = [x for x in by_key.get(k, []) if x != d.get("id")]
            if others:
                d["dup_queue"] = sorted(others)
    except Exception as e:
        logger.debug(f"duplicate annotate failed: {e}")


def rename_job_destination(db_session, job, suffix_tag):
    b_dest, e_dest = os.path.splitext(job.dest_path)
    e_dest = e_dest or ".mkv"
    if suffix_tag not in b_dest:
        job.dest_path = f"{b_dest}_{suffix_tag}{e_dest}"

    pl = copy.deepcopy(job.hb_json_payload)
    _, jn = unwrap_job_payload_nodes(pl)
    if jn:
        dst = jn.get("Destination")
        if isinstance(dst, dict) and dst.get("File"):
            bf, ef = os.path.splitext(str(dst["File"]))
            if suffix_tag not in bf:
                dst["File"] = f"{bf}_{suffix_tag}{ef or '.mkv'}"
        elif isinstance(dst, str) and dst:
            bf, ef = os.path.splitext(dst)
            if suffix_tag not in bf:
                jn["Destination"] = f"{bf}_{suffix_tag}{ef or '.mkv'}"
    job.hb_json_payload = pl


def _hms_to_sec(v) -> float:
    """„01:35:00“ / „00:05:00.500“ → sekundy (0 = nejde)."""
    try:
        parts = [float(x) for x in str(v or "").strip().split(":")]
    except ValueError:
        return 0.0
    if len(parts) == 3:
        return parts[0] * 3600 + parts[1] * 60 + parts[2]
    if len(parts) == 2:
        return parts[0] * 60 + parts[1]
    return 0.0


def payload_source_fps(payload) -> float:
    """Snímková frekvence zdroje z fronty HandBrake GUI (SourceTitleInfo – jen u některých úloh exportu). 0.0 = neznámá
    (pak se dál počítá s 24 snímky/s). Audit 2.14.0, nález 9."""
    try:
        it, jn = unwrap_job_payload_nodes(payload)
        sti = it.get("SourceTitleInfo") if isinstance(it.get("SourceTitleInfo"), dict) else jn.get("SourceTitleInfo")
        if not isinstance(sti, dict):
            return 0.0
        fps = float(sti.get("Fps") or 0.0)
        if not (1.0 < fps < 400.0):
            num, den = float(sti.get("FramerateNumerator") or 0), float(sti.get("FramerateDenominator") or 0)
            fps = (num / den) if (num > 0 and den > 0) else 0.0
        return round(fps, 6) if 1.0 < fps < 400.0 else 0.0
    except Exception:
        return 0.0


def job_range_duration_sec(payload, full_dur: float = 0.0) -> float:
    """Délka části filmu, kterou úloha převádí (HandBrake: sekundy, snímky nebo kapitoly). 0.0 = celý film
    nebo délku nejde zjistit. Pro odhad času, délku ve frontě a statistiku rychlosti (fps) – jinak by se 5 minut
    počítalo jako celý film."""
    try:
        it, jn = unwrap_job_payload_nodes(payload)
        if not jn:
            return 0.0
        src = jn.get("Source") if isinstance(jn.get("Source"), dict) else {}
        rng = src.get("Range") if isinstance(src.get("Range"), dict) else {}
        stats = it.get("Statistics") if isinstance(it.get("Statistics"), dict) else {}
        full = float(full_dur or 0.0) or _hms_to_sec(stats.get("SourceLength"))
        gui = "PointToPointMode" in jn
        if gui:
            pt = int(jn.get("PointToPointMode") or 0)
            s_v, e_v = jn.get("StartPoint"), jn.get("EndPoint")
            rt = ""
        else:
            rt = str(rng.get("Type") or "chapter").lower()
            pt = 0 if "chap" in rt else (1 if ("time" in rt or "sec" in rt) else (2 if "frame" in rt else -1))
            s_v, e_v = rng.get("Start"), rng.get("End")
        si = float(s_v) if s_v is not None else 0.0
        ei = float(e_v) if e_v is not None else 0.0
        dur = 0.0
        if pt == 1:
            if rt == "time" or ei > 500000 or si > 500000:   # libhb: 90 kHz
                si, ei = si / 90000.0, ei / 90000.0
            dur = (ei - si) if ei > 0 else ((full - si) if (full > 0 and si > 0) else 0.0)
        elif pt == 2:
            frames = (ei - si + (0 if gui else 1)) if ei > 0 else 0.0
            dur = frames / (payload_source_fps(payload) or 24.0) if frames > 0 else 0.0
        elif pt == 0 and gui:
            names = jn.get("ChapterNames") if isinstance(jn.get("ChapterNames"), list) else []
            durs = [_hms_to_sec(c.get("Duration")) for c in names if isinstance(c, dict)]
            a, b = max(1, int(si or 1)), int(ei or 0)
            if b and len(durs) >= b and all(d > 0 for d in durs[a - 1:b]):
                dur = sum(durs[a - 1:b])
            elif b and len(durs) == (b - a + 1) and all(d > 0 for d in durs):
                dur = sum(durs)
            else:
                dur = _hms_to_sec(stats.get("ContentLength"))
        if dur <= 0 or (full > 0 and dur >= full - 5.0):
            return 0.0
        return round(dur, 1)
    except Exception:
        return 0.0


def job_range_is_exact(payload) -> bool:
    """Je délka části z job_range_duration_sec přesná? Kapitoly (z délek kapitol) a sekundy ano, snímky ne (počítá se
    s 24 fps) – worker podle toho rozhodne, jestli kontrolou výstupu porovnat délku s délkou části (2.14)."""
    try:
        _it, jn = unwrap_job_payload_nodes(payload)
        if not jn:
            return False
        if "PointToPointMode" in jn:
            return int(jn.get("PointToPointMode") or 0) in (0, 1)
        src = jn.get("Source") if isinstance(jn.get("Source"), dict) else {}
        rng = src.get("Range") if isinstance(src.get("Range"), dict) else {}
        return "frame" not in str(rng.get("Type") or "chapter").lower()
    except Exception:
        return False


def job_effective_duration_sec(job) -> float:
    """Délka videa, kterou úloha opravdu převádí (část filmu, jinak celý film)."""
    rd = float(getattr(job, "range_duration_sec", 0.0) or 0.0)
    return rd if rd > 0 else float(getattr(job, "video_duration_sec", 0.0) or 0.0)


def populate_job_static_metadata(job: models.Job, allow_disk_probe: bool = True):
    try:
        in_l, out_l, _, dur_s, preset_n = get_job_media_info_ext(job)
        _, enc_sum, v_enc, v_preset, rf_val, a_cnt, s_cnt = extract_structured_encoding_params(job)
        job.res_in = in_l
        job.res_out = out_l
        job.video_duration_sec = dur_s if dur_s > 0 else 0.0
        job.range_duration_sec = job_range_duration_sec(job.hb_json_payload, job.video_duration_sec)
        job.eta_feat = compute_job_eta_features(job)
        job.preset_name = preset_n
        job.encoder_summary = enc_sum
        job.video_encoder = v_enc
        job.video_preset = v_preset
        job.video_rf = rf_val
        job.audio_count = a_cnt
        job.subs_count = s_cnt
        job.burned_subs = count_burned_subtitles(job.hb_json_payload)
        job.dup_key = compute_job_duplicate_key_str(job)
        job.hb_min = hbx.job_hb_min(job.hb_json_payload) or None     # HandBrake 1.12 (2.17.0-dev.1)
        try:
            import addons as _ad
            job.hbc_meta = _ad.meta_of(job.hb_json_payload)        # odchylky od Nastavení pro kartu (2.16.0-dev.14)
            if getattr(job, "status", "") != "COMPLETED" or getattr(job, "hbc_plan", None) is None:
                # plán výsledku (2.16.0-dev.18, N9); u hotové úlohy je zmrazený podle převodu – nepřepočítávat
                job.hbc_plan = _ad.plan_of(job.hb_json_payload)
        except Exception:
            pass

        if job.v_bitrate_in_kbps == 2500:
            job.v_bitrate_in_kbps = 0

        pl, j_node = unwrap_job_payload_nodes(job.hb_json_payload)
        # 2.16.0-dev.15 (P14): úloha z Přípravy nese datový tok obrazu změřený při načtení zdroje (ffprobe / statistika
        # BPS u MKV) – Fronta ho ukáže hned, ne až po hlášení workeru
        if (job.v_bitrate_in_kbps or 0) <= 0 and isinstance(pl, dict):
            try:
                hbc_n = pl.get("HBCluster") if isinstance(pl.get("HBCluster"), dict) else {}
                vk = int(float(hbc_n.get("src_vkbps") or 0))
                if 50 <= vk <= 1000000:
                    job.v_bitrate_in_kbps = vk
            except (TypeError, ValueError):
                pass
        is_disc = is_job_disc_or_iso(job, allow_disk_check=allow_disk_probe) or payload_title_is_disc(pl)
        job.is_disc_source = bool(is_disc)

        min_valid_sz = 100 * 1024 * 1024 if dur_s >= 1200 else 1024 * 1024
        # 2.17.0-dev.16: úloha z Přípravy nese velikost titulu disku ze struktury (i u ISO, které 7-Zip neotevře)
        if is_disc and (job.src_size_bytes or 0) < min_valid_sz and isinstance(pl, dict):
            sb = (pl.get("HBCluster") or {}).get("src_title") if isinstance(pl.get("HBCluster"), dict) else None
            if isinstance(sb, dict) and _to_int(sb.get("num")) == _to_int(extract_title_and_range_from_job_node(j_node, pl)[0]):
                sv = _to_int(sb.get("bytes"))
                if min_valid_sz <= sv <= 1024 ** 4:
                    job.src_size_bytes = sv
        if not job.src_size_bytes or job.src_size_bytes < min_valid_sz:
            if pl:
                t_num, _, _ = extract_title_and_range_from_job_node(j_node, pl)
                t_meta = pl.get("Title") if isinstance(pl.get("Title"), dict) else {}
                s_info = pl.get("SourceTitleInfo") if isinstance(pl.get("SourceTitleInfo"), dict) else {}
                pl_raw = t_meta.get("Playlist") if t_meta.get("Playlist") is not None else s_info.get("Playlist")
                orig_s = extract_orig_source_from_payload(pl)
                t_ck = f"{orig_s}::T{t_num}" if orig_s else ""
                with media_cache_lock:
                    c_item = media_cache.get(t_ck) or media_cache.get(orig_s) or {}
                if not pl_raw and c_item.get("mpls"):
                    pl_raw = c_item.get("mpls")
                if c_item.get("is_disc"):
                    is_disc = True
                    job.is_disc_source = True
                if int(c_item.get("src_bytes") or 0) >= min_valid_sz:
                    job.src_size_bytes = int(c_item["src_bytes"])

                if (not job.src_size_bytes or job.src_size_bytes < min_valid_sz) and allow_disk_probe:
                    full_p, _, found_p = resolve_input_path_smart(orig_s, get_manager_inputs_dir())
                    if found_p and (pl_raw is not None or full_p.lower().endswith(".iso") or os.path.isdir(full_p)):
                        if full_p.lower().endswith(".iso") or os.path.isdir(full_p):
                            is_disc = True
                            job.is_disc_source = True
                        pl_b = inspect_bluray_playlist_bytes(full_p, str(pl_raw or ""), min_valid_bytes=min_valid_sz)
                        if pl_b >= min_valid_sz:
                            job.src_size_bytes = pl_b
                elif (not job.src_size_bytes or job.src_size_bytes < min_valid_sz) and not allow_disk_probe and is_disc and t_ck:
                    # Odložit pomalé čtení 64MB ISO / 7z na vlákno ffprobe_worker_loop
                    queue_disc_probe = False
                    with media_cache_lock:
                        if t_ck not in ffprobe_queued_paths and not int((media_cache.get(t_ck) or {}).get("src_bytes") or 0):
                            _lru_set(ffprobe_queued_paths, t_ck, True, 5000)
                            queue_disc_probe = True
                    if queue_disc_probe:
                        ffprobe_queue.put((t_ck, orig_s, t_num, str(pl_raw or "")))

                if not job.src_size_bytes or job.src_size_bytes < min_valid_sz:
                    st_n = pl.get("Statistics")
                    if isinstance(st_n, dict) and st_n.get("SourceFileSizeInBytes"):
                        sv = _to_int(st_n.get("SourceFileSizeInBytes"))
                        if sv >= min_valid_sz:
                            job.src_size_bytes = sv

                if job.src_size_bytes and job.src_size_bytes < min_valid_sz:
                    job.src_size_bytes = 0

        if (job.src_size_bytes or 0) >= min_valid_sz and dur_s > 60.0 and is_disc:
            est_v, est_a = estimate_disc_bitrates_from_size_and_duration(
                int(job.src_size_bytes), float(dur_s), pl, int(job.a_bitrate_in_kbps or 0)
            )
            cur_v = int(job.v_bitrate_in_kbps or 0)
            if est_v > 0 and (cur_v <= 0 or (est_v >= 8000 and cur_v < est_v * 0.55) or (cur_v > est_v * 1.65)):
                job.v_bitrate_in_kbps = est_v
            if est_a > 0 and (job.a_bitrate_in_kbps or 0) <= 0:
                job.a_bitrate_in_kbps = est_a
    except Exception:
        pass


def _fix_stats_for_partial_job(db_session, job: models.Job, range_dur: float):
    """Jednorázová oprava statistiky rychlosti (2.14): dokončená úloha jen na část filmu se dřív započítala
    celou délkou filmu (fps vyšlo mnohonásobně vyšší). Odečte rozdíl a přepočítá průměrné fps."""
    if range_dur <= 0 or job.status != "COMPLETED":
        return
    if (job.v_bitrate_in_kbps or 0) <= 0 or (job.src_size_bytes or 0) <= 0:
        return   # do statistiky se nikdy nezapočítala
    w_clean = str(job.worker_name or "").strip() or "Unknown"
    row = db_session.query(models.EncodingStats).filter(
        models.EncodingStats.worker_name == w_clean,
        models.EncodingStats.res_in == (job.res_in or "1080p"),
        models.EncodingStats.res_out == (job.res_out or "1080p"),
        models.EncodingStats.video_encoder == (job.video_encoder or "x265_10bit"),
        models.EncodingStats.video_preset == (job.video_preset or "slow"),
        models.EncodingStats.video_rf == job.video_rf
    ).first()
    full = float(job.video_duration_sec or 0.0)
    if not row or full <= range_dur:
        return
    row.total_video_duration_sec = max(0.0, float(row.total_video_duration_sec or 0.0) - (full - range_dur))
    if (row.total_encoding_sec or 0) > 0 and row.total_video_duration_sec > 0:
        row.avg_fps = round((row.total_video_duration_sec * 24.0) / row.total_encoding_sec, 2)


def record_job_to_encoding_stats(db_session, job: models.Job):
    if (job.v_bitrate_in_kbps or 0) <= 0 or job.v_bitrate_in_kbps == 2500 or (job.src_size_bytes or 0) <= 0:
        return
    try:
        w_clean = str(getattr(job, "worker_name", "") or "").strip()
        if not w_clean or w_clean.lower() == "unknown":
            w_clean = "Unknown"
        res_in, res_out = job.res_in or "1080p", job.res_out or "1080p"
        v_enc, v_preset, v_rf = job.video_encoder or "x265_10bit", job.video_preset or "slow", job.video_rf

        stat_row = db_session.query(models.EncodingStats).filter(
            models.EncodingStats.worker_name == w_clean,
            models.EncodingStats.res_in == res_in,
            models.EncodingStats.res_out == res_out,
            models.EncodingStats.video_encoder == v_enc,
            models.EncodingStats.video_preset == v_preset,
            models.EncodingStats.video_rf == v_rf
        ).first()

        if not stat_row:
            stat_row = models.EncodingStats(
                worker_name=w_clean, res_in=res_in, res_out=res_out,
                video_encoder=v_enc, video_preset=v_preset, video_rf=v_rf,
                jobs_count=0, total_src_bytes=0, total_out_bytes=0,
                total_encoding_sec=0, total_video_duration_sec=0.0,
                avg_fps=0.0, avg_v_bitrate_in_kbps=0, avg_v_bitrate_out_kbps=0
            )
            db_session.add(stat_row)

        prev_cnt = stat_row.jobs_count or 0
        new_cnt = prev_cnt + 1
        stat_row.jobs_count = new_cnt
        stat_row.total_src_bytes = (stat_row.total_src_bytes or 0) + int(job.src_size_bytes or 0)
        stat_row.total_out_bytes = (stat_row.total_out_bytes or 0) + int(job.out_size_bytes or 0)
        stat_row.total_encoding_sec = (stat_row.total_encoding_sec or 0) + int(job.duration_sec or 0)
        stat_row.total_video_duration_sec = float(stat_row.total_video_duration_sec or 0.0) + job_effective_duration_sec(job)
        if stat_row.total_encoding_sec > 0 and stat_row.total_video_duration_sec > 0:
            stat_row.avg_fps = round((stat_row.total_video_duration_sec * 24.0) / stat_row.total_encoding_sec, 2)

        if (job.v_bitrate_in_kbps or 0) > 0:
            old_in = stat_row.avg_v_bitrate_in_kbps or job.v_bitrate_in_kbps
            stat_row.avg_v_bitrate_in_kbps = int(round((old_in * prev_cnt + job.v_bitrate_in_kbps) / new_cnt))
        if (job.v_bitrate_out_kbps or 0) > 0:
            old_out = stat_row.avg_v_bitrate_out_kbps or job.v_bitrate_out_kbps
            stat_row.avg_v_bitrate_out_kbps = int(round((old_out * prev_cnt + job.v_bitrate_out_kbps) / new_cnt))

        stat_row.updated_at = datetime.datetime.utcnow()
        invalidate_analytics_cache()
    except Exception as e:
        logger.error(f"Error recording EncodingStats: {e}")


# ==============================================================================
# ODHAD ČASU PŘEVODU (2.14) – učí se z dokončených úloh
# ==============================================================================
# Rovnice odhadu je v eta_model.py (2.19.0-dev.1); tady se sbírá, co o úlohách víme: z hlášení workeru čas převodu, souběh,
# počet vláken a časy ostatních fází (kopie zdroje, Pre-Mux, uložení), z úlohy preset, rozlišení a zdroj. Úlohy, které brzdila
# síť nebo disk (nízké vytížení HandBrake), mají malou váhu. Bez dat = výchozí odhady podle kodéru a počtu vláken.
ETA_SAMPLES_KEEP = 4000
ETA_PX_1080 = etm.PX_1080
ETA_PRED_CACHE_MAX = 30000
ETA_RES_DIMS = {"4K": (3840, 2160), "1080p": (1920, 1080), "720p": (1280, 720), "576p": (720, 576), "480p": (720, 480)}
ETA_IO_UTIL_CPU = 30.0     # HandBrake vytížil procesor méně → převod brzdilo něco jiného
ETA_IO_UTIL_GPU = 25.0     # video kodér grafiky vytížený méně

eta_lock = threading.Lock()
eta_samples = deque(maxlen=ETA_SAMPLES_KEEP)
eta_model_ver = 0                    # roste s každou hotovou úlohou
_eta_fit = [None]                    # (verze dat, EtaModel) – naučená rovnice, čte se bez zámku
_eta_fit_lock = threading.Lock()
_eta_learning = [False]              # učí se vlákno na pozadí → zatím platí předchozí rovnice
_eta_pred_cache = OrderedDict()
job_perf = OrderedDict()            # job_id -> průběžné měření převodu (čas, souběh, vytížení)
encoding_now = {}                   # worker -> {job_id: (čas posledního hlášení, řada)}
job_hb_tasks = OrderedDict()        # job_id -> {"n", "of", "kind"} – krok HandBrake běžící úlohy (2.15.0-dev.17), jen v paměti
HB_TASK_KINDS = ("scan", "analysis", "encode", "seek")
job_turn = OrderedDict()            # job_id -> po které úloze začne převádět: je připravená a čeká na workeru (2.20.0-dev.21), jen v paměti


def note_job_turn(job_id, after):
    """Worker drží připravenou úlohu, dokud neskončí převod úlohy after; 0 nebo nic = nečeká."""
    if isinstance(after, int) and after > 0:
        _lru_set(job_turn, job_id, after, 500)
    else:
        job_turn.pop(job_id, None)


def note_job_hb_task(job_id, info):
    """Krok HandBrake z hlášení workeru (2.15.0-dev.17): úloha s hledáním titulků nebo dvěma průchody běží ve víc
    krocích a procenta i ETA platí jen pro právě běžící krok; u části filmu může HandBrake hledat začátek úseku.
    Web krok ukáže u procent. Prázdné / chybějící (starší worker, jediný krok) = nic se neukáže."""
    d = None
    if isinstance(info, dict) and info:
        try:
            n, of = int(info.get("n") or 0), int(info.get("of") or 0)
        except (TypeError, ValueError):
            n = of = -1
        kind = str(info.get("kind") or "")
        if 0 <= n <= of <= 99 and (of > 1 or kind == "seek"):
            d = {"n": n, "of": of, "kind": kind if kind in HB_TASK_KINDS else ""}
    if d:
        _lru_set(job_hb_tasks, job_id, d, 2000)
    else:
        job_hb_tasks.pop(job_id, None)
job_pred_at_assign = OrderedDict()  # job_id -> odhad při přidělení (pro přesnost odhadů)


def _eta_num(v, default=0.0):
    try:
        f = float(v)
        return f if math.isfinite(f) else default
    except (TypeError, ValueError):
        return default


def _eta_on(v) -> bool:
    if isinstance(v, dict):
        v = v.get("Key") or v.get("ShortName") or v.get("DisplayName")
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return v != 0
    s = str(v or "").strip().lower()
    return s not in ("", "0", "off", "none", "false", "disabled", "default")


def _eta_filter_tags(pl: dict, jn: dict):
    """Zapnuté náročné filtry z fronty HandBrake GUI (Task), z předvolby (uiSettings) i z libhb JSON."""
    tags, mp = set(), False
    srcs = [d for d in (jn, pl.get("uiSettings") if isinstance(pl.get("uiSettings"), dict) else None) if isinstance(d, dict)]
    for d in srcs:
        dn = d.get("Denoise", d.get("PictureDenoiseFilter"))
        if isinstance(dn, (int, float)) and not isinstance(dn, bool):
            if dn:
                tags.add({2: "nlmeans", hbx.DN_BM3D: "bm3d"}.get(int(dn), "hqdn3d"))
        elif _eta_on(dn):
            raw = str(dn.get("Key") if isinstance(dn, dict) else dn).lower()
            tags.add("nlmeans" if "nl" in raw else ("bm3d" if "bm3d" in raw else "hqdn3d"))
        if hbx._gui_key(d.get("DebandPreset", d.get("PictureDebandPreset"))) not in ("", "off", "none"):
            tags.add("deband")                    # předvolba „default“ = zapnutý filtr (_eta_on ji bere jako vypnutou)
        if _eta_on(d.get("DeinterlaceFilter", d.get("PictureDeinterlaceFilter"))):
            tags.add("deint")
        if _eta_on(d.get("Detelecine", d.get("PictureDetelecine"))):
            tags.add("detel")
        if _eta_on(d.get("Sharpen", d.get("PictureSharpenFilter"))):
            tags.add("sharp")
        if _eta_on(d.get("DeblockPreset", d.get("PictureDeblockPreset"))):
            tags.add("deblock")
        if _eta_on(d.get("ChromaSmooth", d.get("PictureChromaSmoothPreset"))):
            tags.add("chroma")
        rot = d.get("Rotation", d.get("PictureRotate"))
        if (_eta_num(rot) % 360) != 0 or _eta_on(d.get("FlipVideo")):
            tags.add("rotate")
    flt = jn.get("Filters") if isinstance(jn.get("Filters"), dict) else None
    if flt and isinstance(flt.get("FilterList"), list):
        lv = hbx.libhb_json_version(jn, pl, manager_hb_version())
        for f in flt["FilterList"]:
            if isinstance(f, dict) and f.get("ID") is not None:
                # název filtru – čísla se v HandBrake 1.12 posunula (2.17.0-dev.1); dřív „f20“, „f11“…
                tags.add("f:" + (hbx.libhb_filter_name(f.get("ID"), lv) or f"{_eta_num(f.get('ID'), 0):.0f}"))
    # Víc průchodů jen při převodu na průměrný datový tok (u kvality RF je HandBrake ignoruje – jako překladač ve workeru)
    vid = jn.get("Video") if isinstance(jn.get("Video"), dict) else {}
    qv = jn.get("Quality") if jn.get("Quality") is not None else vid.get("Quality")
    quality_mode = qv is not None and jn.get("VideoEncodeRateType", 2) == 2 and not vid.get("Bitrate")
    if not quality_mode and any(_eta_on(x) for x in (jn.get("MultiPass"), vid.get("MultiPass"), jn.get("TwoPass"), vid.get("TwoPass"))):
        mp = True
    return sorted(tags), mp


def x265_rdoq(*nodes) -> bool:
    """Mají volby kodéru úlohy RDOQ jako předvolba slow (rdoq-level=2)? U rychlejší předvolby mění čas i velikost (eta_model.pre_key).
    nodes = Task z fronty HandBrake GUI, uiSettings nebo libhb JSON."""
    for d in nodes:
        if isinstance(d, dict):
            o = d.get("ExtraAdvancedArguments") or d.get("VideoOptionExtra") or ((d.get("Video") or {}).get("Options") if isinstance(d.get("Video"), dict) else "")
            if o:
                return re.search(r"(?:^|:)rdoq-level=2(?::|$)", str(o)) is not None
    return False


def eta_opts_key(enc: str, *nodes, sti: dict = None) -> str:
    """Nastavení kodéru, které se liší od presetů HB Clusteru a odhady ho zvlášť neznají: otisk rozšířených voleb, ladění a snížené snímkové
    frekvence (2.20.0-dev.17). "" = jako presety, nebo kodér grafiky. nodes = Task, libhb JSON nebo uiSettings – platí první, který má kodér nebo volby."""
    import presets
    if hbe.needs_hw_encoder(enc):
        return ""
    for d in nodes:
        if not isinstance(d, dict):
            continue
        v = d.get("Video") if isinstance(d.get("Video"), dict) else {}
        if not any(k in d for k in ("VideoEncoder", "ExtraAdvancedArguments", "VideoOptionExtra")) and not v:
            continue
        tn = d.get("VideoTunes") if d.get("VideoTunes") is not None else d.get("VideoTune") or v.get("Tune") or ""
        tn = ",".join(str(x.get("ShortName") or x.get("DisplayName") or "") if isinstance(x, dict) else str(x) for x in tn) if isinstance(tn, list) else str(tn)
        want, have = _eta_num(d.get("Framerate")), _eta_num((sti or {}).get("Fps"))
        k = etm.opts_key(d.get("ExtraAdvancedArguments") or d.get("VideoOptionExtra") or v.get("Options") or "", tn, want / have if want > 0 and have > 0 else 1.0)
        return "" if k in presets.hbc_opts_keys() else k
    return ""


def eta_opts_known(ox: str) -> bool:
    """Převádělo se už tady s tímhle nastavením kodéru? Jinak je odhad velikosti jen hrubý."""
    return eta_model_now().size.known(ox)


def compute_job_eta_features(job) -> str:
    """Rysy úlohy pro odhad času (počítá se při importu z JSON fronty, ukládá se do jobs.eta_feat)."""
    try:
        pl, jn = unwrap_job_payload_nodes(job.hb_json_payload)
        ow, oh = ETA_RES_DIMS.get(str(job.res_out or "").strip(), (1920, 1080))
        iw, ih = ETA_RES_DIMS.get(str(job.res_in or "").strip(), (ow, oh))
        fy = fx = 1.0
        try:
            ct, cb, cl, cr, _, _, _, _ = extract_crop_and_dims_from_payload(pl or {}, jn or {})
            fy = 1.0 - min(0.6, max(0.0, (ct + cb) / float(ih or 1)))
            fx = 1.0 - min(0.6, max(0.0, (cl + cr) / float(iw or 1)))
        except Exception:
            pass
        tags, mp = _eta_filter_tags(pl or {}, jn or {})
        g = ((pl or {}).get("HBCluster") or {}).get("grain") if isinstance((pl or {}).get("HBCluster"), dict) else None
        gr = {k: round(_eta_num(g.get(q)), 2) for k, q in (("gr", "o"), ("y", "y")) if _eta_num(g.get(q)) > 0} if isinstance(g, dict) else {}      # změřené zrno (2.20.0-dev.1)
        if x265_rdoq((pl or {}).get("Task"), jn, (pl or {}).get("uiSettings")):
            gr["rq"] = 1
        ox = _eta_job_opts(job, pl, jn)
        if ox:
            gr["ox"] = ox
        return json.dumps({"px": int(ow * oh * fy * fx), "flt": ",".join(tags), "mp": 1 if mp else 0, **gr}, separators=(",", ":"))
    except Exception:
        return json.dumps({"px": ETA_PX_1080, "flt": "", "mp": 0}, separators=(",", ":"))


def _eta_job_opts(job, pl=None, jn=None) -> str:
    if pl is None:
        pl, jn = unwrap_job_payload_nodes(job.hb_json_payload)
    pl = pl or {}
    return eta_opts_key(job_video_encoder_id(job), pl.get("Task"), jn, pl.get("uiSettings"), sti=pl.get("SourceTitleInfo"))


def job_eta_features(job) -> dict:
    raw = getattr(job, "eta_feat", None)
    try:
        d = json.loads(raw) if raw else {}
    except Exception:
        d = {}
    if not isinstance(d, dict) or not d.get("px"):
        ow, oh = ETA_RES_DIMS.get(str(getattr(job, "res_out", "") or "").strip(), (1920, 1080))
        d = {"px": ow * oh, "flt": "", "mp": 0}
    return d


_eta_enc_family = etm.encoder_family


def _eta_worker_threads(w_name: str) -> int:
    try:
        diag = (worker_telemetry.get(w_name) or {}).get("diag") or {}
        topo = diag.get("cpu_topology") or {}
        return int(_eta_num(topo.get("total_threads"), 0))
    except Exception:
        return 0


@lru_cache(maxsize=256)
def _threads_share_of(power_mode_active: str) -> float:
    m = re.search(r"(\d+)/(\d+)t", power_mode_active)
    return max(0.02, min(1.0, int(m.group(1)) / int(m.group(2)))) if m and int(m.group(2)) > 0 else 0.0


def _eta_threads_share(w_name: str) -> float:
    """Kolik ze svých vláken worker převodu právě dává (0–1) – hlásí to v režimu výkonu („AUTO (ECO (22/24t))“). 0 = neví se."""
    return _threads_share_of(str((worker_telemetry.get(w_name) or {}).get("power_mode_active") or ""))


@lru_cache(maxsize=10000)
def eta_series_key(name: str) -> str:
    """Díly jedné série mají stejný klíč („frasier|3“) – podle hotových dílů se zpřesní odhad dalších. Film = ""."""
    import media_names as mn
    stem = os.path.basename(str(name or "").replace("\\", "/"))
    ep = mn.episode_of(stem)
    if not ep:
        return ""
    head = re.split(r"s\d{1,2}[ ._-]*e\d|(?<!\d)\d{1,2}x\d{2}|season|s[eé]rie", stem.lower(), maxsplit=1)[0]
    head = " ".join(re.findall(r"[^\W_]+", head))
    return f"{head}|{ep[0]}" if head else ""


@lru_cache(maxsize=10000)
def _eta_src_key(path: str) -> str:
    p = str(path or "").replace("\\", "/").strip().rstrip("/").lower()
    return hashlib.md5(p.encode("utf-8", "replace")).hexdigest()[:12] if p else ""


def _eta_sample_from_row(r) -> dict:
    gpu = hbe.needs_hw_encoder(r.encoder)
    dur, src_b = float(r.dur_sec or 0.0), float(r.src_bytes or 0)
    return {
        "id": r.id, "job": r.job_id, "w": r.worker_name or "", "enc": str(r.encoder or "").lower(),
        "fam": _eta_enc_family(r.encoder), "pre": str(r.preset or "").lower(), "rf": r.rf,
        "px": int(r.px or ETA_PX_1080), "flt": r.filters or "", "mp": 1 if r.multipass else 0,
        "dur": dur, "enc_s": float(r.enc_sec or 0.0), "wall": float(r.wall_sec or 0.0),
        "src_gb": src_b / (1024 ** 3), "part": bool(r.partial), "conc": r.conc,
        "io": bool(r.io_bound), "pm": str(r.power_mode or ""), "threads": int(r.threads or 0), "leg": bool(r.legacy),
        "ts": (r.created_at.replace(tzinfo=datetime.timezone.utc).timestamp() if r.created_at else time.time()),
        "pred": float(r.pred_sec if r.pred_sec is not None else -1.0),
        "gpu": gpu, "lane": (hbe.encoder_device(r.encoder) or "gpu") if gpu else "cpu",
        "kind": r.kind or "", "res_in": r.res_in or "", "vk": _eta_src_kbps(r.src_kbps, src_b, dur, bool(r.partial)),
        "thr": float(r.thr_share or 0.0), "series": r.series or "", "src": r.src_key or "",
        "stage": r.stage_sec, "premux": r.premux_sec, "save": r.save_sec, "out_gb": float(r.out_bytes or 0) / (1024 ** 3),
        "gr": r.grain, "y": r.luma, "ox": r.opts or "",
    }


def _eta_src_kbps(v_kbps, src_bytes, dur, partial) -> int:
    """Datový tok obrazu zdroje: změřený, jinak z velikosti a délky (obraz bývá 87 % celku). 0 = neví se."""
    if _eta_num(v_kbps) > 0:
        return int(v_kbps)
    return int(float(src_bytes) * 8 / 1000 / dur * 0.87) if (src_bytes or 0) > 1e8 and dur > 0 and not partial else 0


def _eta_add_sample(s: dict):
    global eta_model_ver
    with eta_lock:
        eta_samples.append(s)
        eta_model_ver += 1


def eta_load_samples(db):
    """Po startu načte posledních N měření do paměti."""
    global eta_model_ver
    rows = db.query(models.EncodeSample).order_by(models.EncodeSample.id.desc()).limit(ETA_SAMPLES_KEEP).all()
    with eta_lock:
        eta_samples.clear()
        for r in reversed(rows):
            if (r.dur_sec or 0) > 0 and (r.enc_sec or 0) > 0:
                eta_samples.append(_eta_sample_from_row(r))
        eta_model_ver += 1


def eta_note_bench(w_name: str, speed):
    """Nový výsledek krátkého testu workeru (None = žádný) – odhady i plán se přepočítají."""
    global eta_model_ver
    if worker_bench.get(w_name) == speed:
        return
    if speed is None:
        worker_bench.pop(w_name, None)
    else:
        worker_bench[w_name] = speed
    with eta_lock:
        eta_model_ver += 1


def _eta_learn_now():
    """Naučí rovnici z dosavadních úloh (tisíce úloh ~0,1 s, na NASu asi sekunda)."""
    with _eta_fit_lock:
        with eta_lock:
            ver, rows = eta_model_ver, list(eta_samples)
        if _eta_fit[0] is not None and _eta_fit[0][0] == ver:
            return _eta_fit[0][1]
        names = {s["w"] for s in rows} | set(worker_telemetry)
        thr = {w: _eta_worker_threads(w) or max((s.get("threads") or 0 for s in rows if s["w"] == w), default=0) for w in names}
        fit = etm.learn(rows, time.time(), {w: n for w, n in thr.items() if n > 0}, worker_bench)
        fit.size = etm.learn_size(rows, time.time())               # velikost výsledku (2.20.0-dev.1)
        _eta_fit[0] = (ver, fit)
        return fit


def _eta_learn_bg():
    """Po dokončené úloze na pozadí: dokončení úlohy ani web na učení nečekají."""
    if _eta_learning[0]:
        return
    _eta_learning[0] = True

    def _run():
        try:
            time.sleep(1.0)
            _eta_learn_now()
        except Exception as e:
            logger.error(f"Error learning time estimates: {e}")
        finally:
            _eta_learning[0] = False
    threading.Thread(target=_run, daemon=True, name="eta-learn").start()


def eta_model_now():
    f = _eta_fit[0]
    if f is not None and (f[0] == eta_model_ver or _eta_learning[0]):
        return f[1]
    return _eta_learn_now()


def eta_predict_encode(w_name: str, enc: str, preset: str, rf, feat: dict, dur: float, conc: float = 1.0, **more):
    """Odhad čistého času převodu (s). Vrací (sekundy, počet podobných úloh, základ): 2 = podobné úlohy tohoto workeru,
    1 = úlohy jiných workerů nebo méně podobné, 0 = výchozí odhad. more = kind, res_in, vk, series, src (viz eta_model)."""
    enc = str(enc or "").lower() or "x265_10bit"
    gpu = hbe.needs_hw_encoder(enc)
    s = {"enc": enc, "fam": _eta_enc_family(enc), "pre": etm.pre_key(enc, preset, feat.get("rq")), "rf": rf, "px": feat.get("px"), "flt": feat.get("flt") or "",
         "mp": feat.get("mp"), "dur": dur, "gpu": gpu, "lane": (hbe.encoder_device(enc) or "gpu") if gpu else "cpu", "gr": feat.get("gr"), "y": feat.get("y"), "ox": feat.get("ox") or "", **more}
    m = eta_model_now()
    if w_name not in m.threads and _eta_worker_threads(w_name) > 0:
        m.threads[w_name] = _eta_worker_threads(w_name)         # worker, který se připojil až po posledním učení
    return m.predict(s, w_name, conc, _eta_threads_share(w_name))


ETA_PHASE_GB_S = {"stage": 9.0, "premux": 12.0, "save": 9.0}     # výchozí s na GB, než worker nějakou úlohu dokončí (~110 MB/s)


def _eta_worker_phases(w_name: str) -> dict:
    """Čas mimo převod podle posledních úloh workeru: stage / premux / save = s na GB, rest = zbytek v s (kontroly, statistiky),
    gb = celý čas mimo převod na GB zdroje, part = v s u části filmu. Úlohy z 2.18 a starší fáze rozdělené nemají – podle nich
    se jen přizpůsobí výchozí rychlost (pomalá Wi-Fi, rychlá síť)."""
    ck = (eta_model_ver, "phases", w_name)
    hit = _eta_pred_cache.get(ck)
    if hit is not None:
        return hit
    with eta_lock:
        mine = [x for x in eta_samples if x["w"] == w_name and x["wall"] > 0 and not x["leg"]][-60:]

    def med(v, default=0.0):
        v = sorted(v[-20:])
        return v[len(v) // 2] if v else default
    side = lambda x: max(0.0, x["wall"] - x["enc_s"])  # noqa: E731
    out, old = {}, [side(x) / (ETA_PHASE_GB_S["stage"] * (x["src_gb"] + _eta_num(x.get("out_gb")))) for x in mine if x.get("save") is None and not x["part"] and x["src_gb"] > 1]
    speed = max(0.3, min(5.0, med(old))) if len(old) > 1 else 1.0
    for ph, dflt in ETA_PHASE_GB_S.items():
        gb = "out_gb" if ph == "save" else "src_gb"
        out[ph] = med([x[ph] / x[gb] for x in mine if _eta_num(x.get(ph)) > 0 and _eta_num(x.get(gb)) > 0.2], dflt * speed)
    out["rest"] = min(900.0, med([max(0.0, side(x) - sum(_eta_num(x.get(p)) for p in ETA_PHASE_GB_S)) for x in mine if x.get("save") is not None and not x["part"]]))
    whole, part = [side(x) / max(0.5, x["src_gb"]) for x in mine if not x["part"]], [side(x) for x in mine if x["part"]]
    out["gb"], out["part"] = (med(whole) if len(whole) > 1 else 0.0), (med(part) if len(part) > 1 else 0.0)
    _lru_set(_eta_pred_cache, ck, out, ETA_PRED_CACHE_MAX)
    return out


def job_source_phases(job, pol) -> tuple:
    """Co worker se zdrojem úlohy udělá, než začne převádět: (zkopíruje ho, složí ho Pre-Muxem) – stejná pravidla jako worker."""
    disc = is_job_disc_or_iso(job)
    local = bool(pol.use_local_temp) if pol is not None else True
    if disc and local and AppState.smart_premux and not getattr(job, "no_premux", False):
        return False, True
    if float(getattr(job, "range_duration_sec", 0) or 0) > 0:
        return False, False                                    # část filmu se nekopíruje, HandBrake čte jen svůj úsek
    if pol is not None and worker_reads_via_manager(pol.worker_name):
        return True, False                                     # zdroj posílá Manager (worker sdílenou složku nevidí)
    mode = str(getattr(pol, "staging_mode", "") or AppState.default_staging_mode)
    src = str(getattr(job, "source_path", "") or "").lower()
    return mode == "Všechny formáty" or (mode == "Jen ISO" and src.endswith(".iso")) or (mode == "ISO a BDMV" and (disc or src.endswith(".m2ts"))), False


def eta_predict_overhead(w_name: str, src_bytes: int, partial: bool, stage: bool = None, premux: bool = False, out_bytes: float = 0.0) -> float:
    """Čas mimo převod: kopie zdroje, Pre-Mux a uložení výsledku podle toho, co worker u téhle úlohy opravdu udělá.
    stage None = neví se (celý čas mimo převod na GB zdroje jako do 2.18)."""
    ph, gb = _eta_worker_phases(w_name), float(src_bytes or 0) / (1024 ** 3)
    if partial:
        return ph["part"]
    if stage is None:
        return min(3 * 3600.0, ph["gb"] * gb)
    sec = (ph["stage"] * gb if stage else 0.0) + (ph["premux"] * gb if premux else 0.0)
    return min(6 * 3600.0, sec + ph["save"] * float(out_bytes or 0) / (1024 ** 3) + ph["rest"])


def _eta_job_lane_conc(pol, job) -> float:
    """Kolik úloh stejného druhu poběží na workeru najednou (podle slotů)."""
    dev = job_gpu_device(job)
    if dev:
        return float(max(1, worker_gpu_slots_for(pol, dev) if pol is not None else GPU_SLOTS_DEFAULT))
    ms = int(getattr(pol, "max_slots", 0) or 0) if pol is not None else 0
    if ms <= 0:
        return 1.0
    return float(max(1, min(4, ms // max(1, get_job_weight(job)))))


def eta_job_facts(job) -> dict:
    """Co o úloze ví databáze a rozhoduje to o délce převodu (eta_model): preset, zdroj, jeho datový tok, série."""
    dur = job_effective_duration_sec(job)
    part = float(getattr(job, "range_duration_sec", 0) or 0) > 0
    return {"kind": etm.preset_kind(str(getattr(job, "preset_name", "") or "")), "res_in": str(getattr(job, "res_in", "") or ""),
            "vk": _eta_src_kbps(getattr(job, "v_bitrate_in_kbps", 0), getattr(job, "src_size_bytes", 0), dur, part),
            "series": eta_series_key(str(getattr(job, "original_filename", "") or "")), "src": _eta_src_key(str(getattr(job, "source_path", "") or ""))}


def eta_predict_size(enc: str, rf, feat: dict, dur: float, src_bytes: float, partial: bool = False, preset: str = "", **more) -> tuple:
    """(odhad velikosti výsledku v bajtech, kolikrát se v osmi z deseti případů mýlí). Grafika a neznámá délka: (0, 0)."""
    enc = str(enc or "").lower() or "x265_10bit"
    if dur <= 0 or hbe.needs_hw_encoder(enc):
        return 0, 0.0
    s = {"fam": _eta_enc_family(enc), "pre": etm.pre_key(enc, preset, feat.get("rq")), "rf": rf, "px": feat.get("px"), "flt": feat.get("flt") or "", "dur": dur, "gr": feat.get("gr"), "y": feat.get("y"), "ox": feat.get("ox") or "",
         "sk": 0.0 if partial else float(src_bytes or 0) / 125.0 / dur, **more}
    n, spread = eta_model_now().size.predict(s)
    return int(n), round(spread, 2)


def eta_out_bytes(job, src_bytes: int) -> int:
    """Odhad velikosti výsledku (kvůli času uložení); u grafiky podle hotových úloh se stejným rozlišením, jinak čtvrtina zdroje."""
    if int(getattr(job, "out_size_bytes", 0) or 0) > 0:
        return int(job.out_size_bytes)
    big, dur = get_job_weight(job) >= 4, job_effective_duration_sec(job)
    m = eta_job_facts(job)
    est = eta_predict_size(job_video_encoder_id(job), job.video_rf, job_eta_features(job), dur, src_bytes, float(getattr(job, "range_duration_sec", 0) or 0) > 0,
                           job.video_preset, kind=m["kind"], res_in=m["res_in"], series=m["series"], src=m["src"])[0]
    if est > 0:
        return est
    ck = (eta_model_ver, "out", big)
    r = _eta_pred_cache.get(ck)
    if r is None:
        with eta_lock:
            v = sorted(s["out_gb"] / s["dur"] for s in eta_samples if _eta_num(s.get("out_gb")) > 0 and s["dur"] > 0 and (s["px"] > 3.2e6) == big)
        r = v[len(v) // 2] if v else 0.0
        _lru_set(_eta_pred_cache, ck, r, ETA_PRED_CACHE_MAX)
    return int(r * dur * 1024 ** 3) if r > 0 else int(src_bytes * 0.25)


def eta_job_prediction(job, w_name: str, pol, facts: dict = None) -> tuple:
    """(sekundy převodu, sekundy mimo převod, počet podobných, základ) s mezipamětí – volá se z /api/v2/state."""
    dur = job_effective_duration_sec(job)
    if dur <= 0:
        return None
    conc = _eta_job_lane_conc(pol, job)
    enc = job_video_encoder_id(job)
    stage, premux = job_source_phases(job, pol)
    src_b = int(job.src_size_bytes or 0)
    more = facts or eta_job_facts(job)
    eta_model_now()
    key = (job.id, w_name, _eta_fit[0][0], enc, job.video_preset, job.video_rf, getattr(job, "eta_feat", None), dur, conc,
           src_b, stage, premux, more["vk"], more["kind"], _eta_threads_share(w_name))
    hit = _eta_pred_cache.get(key)
    if hit is not None:
        return hit
    feat = job_eta_features(job)
    sec, n_sim, basis = eta_predict_encode(w_name, enc, job.video_preset, job.video_rf, feat, dur, conc, **more)
    part = float(getattr(job, "range_duration_sec", 0) or 0) > 0
    save = eta_out_bytes(job, src_b) if (pol is None or pol.use_local_temp) else 0
    ovh = eta_predict_overhead(w_name, src_b, part, stage, premux, save)
    res = (int(round(sec)), int(round(ovh)), n_sim, basis)
    _lru_set(_eta_pred_cache, key, res, ETA_PRED_CACHE_MAX)
    return res


def eta_guess_duration(job) -> float:
    """Délka filmu, když ji fronta nezná: podle velikosti zdroje. Bez ní by úloha neměla odhad a plán by ji nikam nezařadil."""
    gb = float(getattr(job, "src_size_bytes", 0) or 0) / 1024 ** 3
    return 7200.0 if gb > 25 or gb <= 0.1 else (5400.0 if gb > 4 else 3600.0)


def eta_job_parts(job, w_name: str, pol, facts: dict = None, src_bytes: int = 0) -> tuple:
    """Pro plánovač (smart_queue.py): (příprava zdroje, převod, kdyby úloha na workeru běžela sama, dokončení – v s, kolik podobných
    úloh, základ odhadu). src_bytes = kolik se opravdu kopíruje (u disku bez Pre-Muxu celý disk), 0 = velikost zdroje úlohy."""
    dur = job_effective_duration_sec(job) or eta_guess_duration(job)
    stage, premux = job_source_phases(job, pol)
    src_b, copy_b = int(job.src_size_bytes or 0), int((src_bytes if stage else 0) or job.src_size_bytes or 0)
    enc, more = job_video_encoder_id(job), facts or eta_job_facts(job)
    eta_model_now()
    key = ("parts", job.id, w_name, _eta_fit[0][0], enc, job.video_preset, job.video_rf, getattr(job, "eta_feat", None), dur,
           copy_b, stage, premux, more["vk"], more["kind"], _eta_threads_share(w_name), bool(pol is None or pol.use_local_temp))
    hit = _eta_pred_cache.get(key)
    if hit is not None:
        return hit
    sec, n_sim, basis = eta_predict_encode(w_name, enc, job.video_preset, job.video_rf, job_eta_features(job), dur, 1.0, **more)
    ph, gb = _eta_worker_phases(w_name), copy_b / (1024 ** 3)
    if float(getattr(job, "range_duration_sec", 0) or 0) > 0:
        before, after = 0.0, ph["part"]
    else:
        before = min(6 * 3600.0, (ph["stage"] * gb if stage else 0.0) + (ph["premux"] * gb if premux else 0.0))
        after = ph["rest"] + (ph["save"] * eta_out_bytes(job, src_b) / (1024 ** 3) if (pol is None or pol.use_local_temp) else 0.0)
    res = (before, sec, after, n_sim, basis)
    _lru_set(_eta_pred_cache, key, res, ETA_PRED_CACHE_MAX)
    return res


def eta_overlap(w_name: str, lane: str) -> float:
    """Jak se na workeru zpomalí převody, které běží naráz: n převodů jede každý rychlostí n^-hodnota (0 = nezpomalí se)."""
    m = eta_model_now()
    v = m.b.get(("conc", w_name, lane))
    return max(0.0, min(1.0, v if v is not None else etm._prior(("conc", w_name, lane), m.threads, m.tests)[0]))


def _eta_lane_util(w_name: str, lane: str):
    t = worker_telemetry.get(w_name) or {}
    if lane in ("", "cpu"):
        v = t.get("cpu_hb")
        return _eta_num(v, -1.0) if v is not None else None
    for g in (t.get("gpu") or []):
        if isinstance(g, dict) and str(g.get("vendor") or "").lower() == lane:
            v = g.get("enc") if g.get("enc") is not None else g.get("hb")
            return _eta_num(v, -1.0) if v is not None else None
    return None


def eta_note_progress(job, w_name: str, paused: bool, fps_cur: float, fps_avg: float, now: float = None):
    """Průběžné měření převodu z hlášení workeru: čistý čas převodu (bez pauz), souběh a vytížení."""
    if not w_name or job is None:
        return
    now = now or time.time()
    jid = job.id
    st = job.status
    encoding = st == "IN_PROGRESS" and (_eta_num(fps_cur) > 0 or _eta_num(fps_avg) > 0) and _eta_num(job.progress) < 100
    phase = "enc" if encoding else (st if st in ("STAGING", "PREMUX", "COPYING") and not job_turn.get(jid) else "")        # připravená úloha jen čeká
    lane = job_gpu_device(job) or "cpu"
    with eta_lock:
        acc = job_perf.get(jid)
        if acc is None or acc.get("w") != w_name:
            acc = {"w": w_name, "enc_s": 0.0, "last": None, "phase": "", "conc_sum": 0.0, "conc_n": 0,
                   "util_sum": 0.0, "util_n": 0, "cpu_sum": 0.0, "cpu_n": 0, "fps": 0.0, "lane": lane, "ph": {}, "thr_sum": 0.0, "thr_n": 0}
            _lru_set(job_perf, jid, acc, 600)
        last = acc.get("last")
        if last is not None and acc.get("phase") == "enc" and not acc.get("paused"):
            gap = now - last
            if 0 < gap <= 90:
                acc["enc_s"] += gap
        elif last is not None and acc.get("phase") in ("STAGING", "PREMUX", "COPYING") and 0 < now - last <= 90:
            acc["ph"][acc["phase"]] = acc["ph"].get(acc["phase"], 0.0) + now - last      # časy ostatních fází (2.19.0-dev.1)
        acc["last"], acc["phase"], acc["paused"] = now, phase, bool(paused)
        wn = encoding_now.setdefault(w_name, {})
        if encoding and not paused:
            if _eta_num(fps_avg) > 0:
                acc["fps"] = _eta_num(fps_avg)
            wn[jid] = (now, lane)
            for k in [k for k, v in wn.items() if now - v[0] > 45]:
                wn.pop(k, None)
            acc["conc_sum"] += sum(1 for v in wn.values() if v[1] == lane)
            acc["conc_n"] += 1
            share = _eta_threads_share(w_name)
            if share > 0:
                acc["thr_sum"] += share
                acc["thr_n"] += 1
        else:
            wn.pop(jid, None)
    if encoding and not paused:
        u = _eta_lane_util(w_name, lane)
        if u is not None and u >= 0:
            with eta_lock:
                acc["util_sum"] += u
                acc["util_n"] += 1
        if lane != "cpu":
            # U grafiky i vytížení procesoru (audit 2.14.0, nález 9): převod brzděný procesorem (např. zmenšení
            # 4K → 1080p u NVENC) má kodér málo vytížený, ale „brzděný sítí“ není.
            uc = _eta_lane_util(w_name, "cpu")
            if uc is not None and uc >= 0:
                with eta_lock:
                    acc["cpu_sum"] = acc.get("cpu_sum", 0.0) + uc
                    acc["cpu_n"] = acc.get("cpu_n", 0) + 1


def eta_note_assigned(job, w_name: str, pol):
    """Odhad v okamžiku přidělení – po dokončení se porovná se skutečností (přesnost odhadů v Monitoringu)."""
    with eta_lock:
        job_perf.pop(job.id, None)   # nové přidělení = nové měření (opakovaný pokus nepočítá čas toho předchozího)
    try:
        p = eta_job_prediction(job, w_name, pol)
        if p:
            _lru_set(job_pred_at_assign, job.id, float(p[0]), 2000)
    except Exception:
        pass


def eta_record_completed_job(db, job, wall_sec: float = 0.0, power_mode: str = ""):
    """Dokončená úloha → nové měření pro odhady (volá se z complete_job)."""
    try:
        dur = job_effective_duration_sec(job)
        with eta_lock:
            acc = job_perf.pop(job.id, None)
            for wn in encoding_now.values():
                wn.pop(job.id, None)
        pred = job_pred_at_assign.pop(job.id, -1.0)
        if dur <= 0:
            return
        enc_s = float(acc.get("enc_s") or 0.0) if acc else 0.0
        fps = (float(acc.get("fps") or 0.0) if acc else 0.0) or _eta_num(job.fps_avg)
        src_fps = 24.0
        if fps > 0:
            try:
                src_fps = payload_source_fps(job.hb_json_payload) or 24.0   # skutečná snímková frekvence, když ji fronta zná
            except Exception:
                src_fps = 24.0
        fps_based = (dur * src_fps / fps) if fps > 0 else 0.0
        if enc_s < 20 or (fps_based > 0 and enc_s < 0.6 * fps_based):
            enc_s = fps_based
        if enc_s <= 0:
            return
        lane = (acc or {}).get("lane") or (job_gpu_device(job) or "cpu")
        util = (acc["util_sum"] / acc["util_n"]) if (acc and acc.get("util_n")) else None
        io = bool(util is not None and acc.get("util_n", 0) >= 3
                  and util < (ETA_IO_UTIL_CPU if lane == "cpu" else ETA_IO_UTIL_GPU))
        if io and lane != "cpu" and acc.get("cpu_n", 0) >= 3 and (acc["cpu_sum"] / acc["cpu_n"]) >= ETA_IO_UTIL_CPU:
            io = False   # grafika čekala na procesor, ne na síť nebo disk
        conc = (acc["conc_sum"] / acc["conc_n"]) if (acc and acc.get("conc_n")) else None
        feat, more, ph = job_eta_features(job), eta_job_facts(job), (acc or {}).get("ph")
        row = models.EncodeSample(
            job_id=job.id, worker_name=job.worker_name or "", encoder=job_video_encoder_id(job),
            preset=etm.pre_key(job_video_encoder_id(job), job.video_preset, feat.get("rq")), rf=job.video_rf, px=int(_eta_num(feat.get("px"), ETA_PX_1080)),
            filters=str(feat.get("flt") or ""), multipass=bool(feat.get("mp")), dur_sec=round(dur, 1),
            enc_sec=round(enc_s, 1), wall_sec=round(max(enc_s, _eta_num(wall_sec)), 1), src_bytes=int(job.src_size_bytes or 0),
            partial=float(getattr(job, "range_duration_sec", 0) or 0) > 0, conc=round(conc, 2) if conc else None,
            util=round(util, 1) if util is not None else None, io_bound=io, power_mode=str(power_mode or "").upper(),
            threads=_eta_worker_threads(job.worker_name or ""), legacy=False, pred_sec=round(pred, 1),
            kind=more["kind"], res_in=more["res_in"], src_kbps=int(more["vk"]), series=more["series"], src_key=more["src"],
            thr_share=round(acc["thr_sum"] / acc["thr_n"], 3) if (acc and acc.get("thr_n")) else 0.0,
            stage_sec=round(ph.get("STAGING", 0.0), 1) if ph is not None else None, premux_sec=round(ph.get("PREMUX", 0.0), 1) if ph is not None else None,
            save_sec=round(ph.get("COPYING", 0.0), 1) if ph is not None else None, out_bytes=int(job.out_size_bytes or 0),
            grain=feat.get("gr"), luma=feat.get("y"), opts=feat.get("ox") or "",
            created_at=datetime.datetime.utcnow(),
        )
        db.add(row)
        db.flush()
        _eta_add_sample(_eta_sample_from_row(row))
        _eta_learn_bg()
        if row.id and row.id % 200 == 0:
            cut = row.id - 2 * ETA_SAMPLES_KEEP
            if cut > 0:
                db.query(models.EncodeSample).filter(models.EncodeSample.id < cut).delete(synchronize_session=False)
    except Exception as e:
        logger.error(f"Error recording EncodeSample: {e}")


def eta_backfill_from_history(db, completed_jobs):
    """Jednorázově (po aktualizaci na 2.14) doplní měření z dosavadní historie dokončených úloh."""
    added = 0
    for j in completed_jobs:
        try:
            if not j.worker_name:
                continue
            dur = job_effective_duration_sec(j)
            if dur <= 0:
                continue
            fps = _eta_num(j.fps_avg)
            wall = _eta_num(j.duration_sec)
            enc_s = dur * 24.0 / fps if fps > 0 else wall
            if enc_s < 20:
                continue
            feat, more = job_eta_features(j), eta_job_facts(j)
            db.add(models.EncodeSample(
                job_id=j.id, worker_name=j.worker_name, encoder=job_video_encoder_id(j),
                preset=etm.pre_key(job_video_encoder_id(j), j.video_preset, feat.get("rq")), rf=j.video_rf, px=int(_eta_num(feat.get("px"), ETA_PX_1080)),
                filters=str(feat.get("flt") or ""), multipass=bool(feat.get("mp")), dur_sec=round(dur, 1),
                enc_sec=round(enc_s, 1), wall_sec=round(wall, 1) if fps > 0 else 0.0, src_bytes=int(j.src_size_bytes or 0),
                partial=float(getattr(j, "range_duration_sec", 0) or 0) > 0, conc=None, util=None, io_bound=False,
                power_mode="", threads=0, legacy=True, pred_sec=-1.0,
                kind=more["kind"], res_in=more["res_in"], src_kbps=int(more["vk"]), series=more["series"], src_key=more["src"],
                out_bytes=int(j.out_size_bytes or 0), grain=feat.get("gr"), luma=feat.get("y"), opts=feat.get("ox") or "",
                created_at=j.completed_at or datetime.datetime.utcnow(),
            ))
            added += 1
        except Exception:
            continue
    return added


def eta_backfill_facts(db, jobs_by_id: dict) -> int:
    """Po aktualizaci na 2.19: ke starším měřením doplní preset, zdroj a jeho datový tok z úloh, které jsou ještě v historii."""
    n = 0
    for r in db.query(models.EncodeSample).filter(models.EncodeSample.kind.is_(None)).all():
        j = jobs_by_id.get(r.job_id)
        f = eta_job_facts(j) if j is not None else {}
        r.kind, r.res_in, r.src_kbps = f.get("kind", ""), f.get("res_in", ""), int(f.get("vk") or 0)
        r.series, r.src_key, r.out_bytes = f.get("series", ""), f.get("src", ""), int(getattr(j, "out_size_bytes", 0) or 0)
        n += 1
    for r in db.query(models.EncodeSample).filter(models.EncodeSample.opts.is_(None)).all():          # po aktualizaci na 2.20: jestli měly volby kodéru jako presety
        j = jobs_by_id.get(r.job_id)
        try:
            r.opts = _eta_job_opts(j) if j is not None else ""
        except Exception:                                          # noqa: BLE001
            r.opts = ""
    return n


def eta_accuracy_summary(limit: int = 50) -> dict:
    """Přesnost odhadů: medián odchylky odhadu při přidělení od skutečného času převodu (posledních N úloh)."""
    with eta_lock:
        lst = [s for s in eta_samples if s["pred"] > 0 and not s["leg"] and not s["io"]][-limit:]
    if len(lst) < 3:
        return {"n": len(lst)}
    errs = sorted(abs(s["pred"] - s["enc_s"]) / max(1.0, s["enc_s"]) * 100.0 for s in lst)
    return {"n": len(lst), "median_err_pct": round(errs[len(errs) // 2], 1)}


def get_cached_analytics(db_session):
    with analytics_lock:
        if not analytics_cache["dirty"] and analytics_cache["data"] is not None:
            return analytics_cache["data"]

    t_cnt, t_src, t_out, t_dur = 0, 0, 0, 0
    pw_stats, prof_list = {}, []

    for sr in db_session.query(models.EncodingStats).all():
        c, sb, ob, ds = sr.jobs_count or 0, sr.total_src_bytes or 0, sr.total_out_bytes or 0, sr.total_encoding_sec or 0
        t_cnt += c
        t_src += sb
        t_out += ob
        t_dur += ds
        wc_raw = str(sr.worker_name or "").strip()
        wc = "Unknown" if (not wc_raw or wc_raw.lower() in ("unknown", "neznámý")) else wc_raw
        pw = pw_stats.setdefault(wc, {"count": 0, "src_bytes": 0, "out_bytes": 0})
        pw["count"] += c
        pw["src_bytes"] += sb
        pw["out_bytes"] += ob
        prof_list.append({
            "worker_name": wc, "res_in": sr.res_in, "res_out": sr.res_out,
            "video_encoder": sr.video_encoder, "video_preset": sr.video_preset,
            "video_rf": sr.video_rf, "jobs_count": c, "avg_fps": sr.avg_fps,
            "avg_v_bitrate_in_kbps": sr.avg_v_bitrate_in_kbps or 0,
            "avg_v_bitrate_out_kbps": sr.avg_v_bitrate_out_kbps or 0,
            "total_src_bytes": sb, "total_out_bytes": ob, "total_encoding_sec": ds,
        })

    sw_list = [
        {
            "worker_name": wn,
            "count": int(vd.get("count") or 0),
            "src_bytes": int(vd.get("src_bytes") or 0),
            "out_bytes": int(vd.get("out_bytes") or 0),
        }
        for wn, vd in pw_stats.items()
    ]
    sw_list.sort(key=lambda x: (0 if x["worker_name"] == "Unknown" else 1, -x["count"], x["worker_name"].lower()))

    h_cnt = db_session.query(models.Job.id).filter(models.Job.status == "COMPLETED").count()
    res = {
        "completed_count": max(t_cnt, h_cnt),
        "history_rows_count": h_cnt,
        "total_src_bytes": t_src,
        "total_out_bytes": t_out,
        "total_saved_bytes": max(0, t_src - t_out),
        "total_encoding_sec": t_dur,
        "per_worker": pw_stats,
        "stats_workers": sw_list,
        "profiles": prof_list,
    }
    with analytics_lock:
        analytics_cache["data"] = res
        analytics_cache["dirty"] = False
    return res


def delete_worker_stats(db_session, worker_name: str) -> dict:
    """Smaže statistiky (EncodingStats) pro vybraný worker (vč. Unknown = NULL / '' / Unknown) bez dopadu na ostatní."""
    raw = str(worker_name or "").strip()
    is_unknown = (raw == "" or raw.lower() in ("unknown", "neznámý"))
    target_lbl = "Unknown" if is_unknown else raw
    deleted_rows = 0
    deleted_jobs = 0
    for sr in db_session.query(models.EncodingStats).all():
        sw = str(sr.worker_name or "").strip()
        if is_unknown:
            matched = (sw == "" or sw.lower() in ("unknown", "neznámý"))
        else:
            matched = (sw == raw or str(sr.worker_name or "").strip() == str(worker_name or "").strip())
        if matched:
            deleted_jobs += int(sr.jobs_count or 0)
            db_session.delete(sr)
            deleted_rows += 1
    AppState.analytics_seeded = True
    db_session.commit()
    save_manager_config()
    invalidate_analytics_cache()
    return {"deleted_rows": deleted_rows, "deleted_jobs": deleted_jobs, "worker_name": target_lbl}


def initialize_structured_metadata():
    prev_imm = set_tx_immediate(True)
    db = SessionLocal()
    try:
        with media_cache_lock:
            job_info_cache.clear()
        all_jobs = db.query(models.Job).all()
        stats_existed = db.query(models.EncodingStats).count() > 0
        for j in all_jobs:
            if not j.source_path:
                # úlohy z prvních verzí mají cestu jen v zadání – Příprava pak nepoznala, že je film převedený (2.19.0-dev.4)
                j.source_path = extract_orig_source_from_payload(j.hb_json_payload) or None
            if getattr(j, "range_duration_sec", None) is None or float(j.range_duration_sec) < 0:
                # 2.14: délka části filmu (dřív se nepočítala) – u dokončených i oprava statistiky rychlosti
                j.range_duration_sec = job_range_duration_sec(j.hb_json_payload, j.video_duration_sec or 0.0)
                if stats_existed and j.range_duration_sec > 0:
                    _fix_stats_for_partial_job(db, j, j.range_duration_sec)
            if j.v_bitrate_in_kbps == 2500:
                j.v_bitrate_in_kbps = 0
            if (j.video_duration_sec or 0) >= 1200 and (j.src_size_bytes or 0) < 100 * 1024 * 1024:
                j.src_size_bytes = 0
            needs_backfill = (
                getattr(j, "dup_key", None) is None
                or getattr(j, "burned_subs", None) is None
                or int(getattr(j, "burned_subs", -1) if getattr(j, "burned_subs", None) is not None else -1) < 0
                or getattr(j, "is_disc_source", None) is None
            )
            if j.status != "COMPLETED":
                # 2.17.0-dev.1: úloha z fronty Windows GUI 1.12 uložená verzí do 2.16 (filtry v Task.VideoFilters) – převést
                # jako při importu, ať ji editor a odhady vidí stejně jako worker
                try:
                    pl0 = j.hb_json_payload
                    t0 = pl0.get("Task") if isinstance(pl0, dict) else None
                    if isinstance(t0, dict) and (isinstance(t0.get("VideoFilters"), list) or any(
                            isinstance(a, dict) and any(isinstance(f, dict) and "HandBrakeFilterChoice" in f
                                                        for f in (a.get("AudioFilters") or []))
                            for a in (t0.get("AudioTracks") or []))):
                        pl1 = copy.deepcopy(pl0)
                        hbx.normalize_import_item(pl1, manager_hb_version())
                        j.hb_json_payload = pl1
                except Exception:                                 # noqa: BLE001
                    pass
            if j.status == "COMPLETED" and '"gr":' not in (getattr(j, "hbc_meta", None) or ""):
                # 2.20.0-dev.17: změřené zrno i u filmů převedených staršími alfa verzemi (úloha ho v sobě má, web ho neukazoval)
                try:
                    import addons as _ad
                    if ((_ad.item_of(j.hb_json_payload).get("HBCluster") or {}).get("grain") or {}).get("s") is not None:
                        j.hbc_meta = _ad.meta_of(j.hb_json_payload)
                except Exception:                                 # noqa: BLE001
                    pass
            if j.status == "COMPLETED" and getattr(j, "hbc_plan", None) is None:
                # 2.16.0-dev.18 (N9): plán výsledku i u dřívějších převodů (jednou po aktualizaci)
                try:
                    import addons as _ad
                    j.hbc_plan = _ad.freeze_plan(_ad.plan_of(j.hb_json_payload),
                                                 _ad.lpcm_kept(getattr(j, "lpcm_Tracks_muxed", 0), getattr(j, "hbc_devs", None)))
                except Exception:
                    j.hbc_plan = ""
            if (
                j.status != "COMPLETED"
                or needs_backfill
                or not j.res_in
                or j.res_in in ("Neznámé", "Unknown")
                or not j.preset_name
                or not j.video_encoder
                or (j.src_size_bytes or 0) == 0
                or (j.v_bitrate_in_kbps or 0) == 0
            ):
                populate_job_static_metadata(j, allow_disk_probe=(j.status != "COMPLETED"))

        for j in all_jobs:
            if getattr(j, "eta_feat", None) is None or j.status not in ("COMPLETED", "ERROR", "CANCELLED", "DELETED"):       # čekající vždycky: nová verze zná víc rysů
                j.eta_feat = compute_job_eta_features(j)
        # 2.14: odhady času se učí z dokončených úloh – jednorázově doplnit měření z dosavadní historie
        if db.query(models.EncodeSample).count() == 0:
            n_bf = eta_backfill_from_history(db, [j for j in all_jobs if j.status == "COMPLETED"])
            if n_bf:
                db.flush()
                append_manager_log(T("mgr_eta_backfill_done", n_bf))
        eta_backfill_facts(db, {j.id: j for j in all_jobs})

        if db.query(models.EncodingStats).count() == 0 and not getattr(AppState, "analytics_seeded", False):
            for cj in [j for j in all_jobs if j.status == "COMPLETED"]:
                record_job_to_encoding_stats(db, cj)
            AppState.analytics_seeded = True
        elif db.query(models.EncodingStats).count() > 0:
            AppState.analytics_seeded = True

        renumber_waiting_queue(db)
        try:
            eta_load_samples(db)
        except Exception as e:
            logger.error(f"Error loading time estimate samples: {e}")
        restore_worker_policies_from_backup(db)
        enforce_premux_local_disk_guard(db)
        db.commit()
        save_manager_config(db)
        invalidate_analytics_cache()
    except Exception as e:
        try:
            db.rollback()
        except Exception:
            pass
        logger.error(f"Error initializing metadata: {e}")
    finally:
        db.close()
        set_tx_immediate(prev_imm)
        enforce_open_permissions()


def import_queue_payloads_to_db(jobs_list: list, log: bool = True):
    prepared_items = []
    for item in (jobs_list or []):
        if not isinstance(item, dict):
            continue
        # Přeskočit zarážky (Breakpoint) z exportované fronty Windows HandBrake GUI (TaskType==1 nebo Task: null)
        if item.get("TaskType") == 1 or ("Task" in item and not isinstance(item.get("Task"), dict)):
            continue
        # Bezpečnost: importovaná fronta nesmí obsahovat interní SystemTask (BUILD_BINARIES)
        _, j_node = unwrap_job_payload_nodes(item)
        if "SystemTask" in item or (isinstance(j_node, dict) and "SystemTask" in j_node):
            append_manager_log("[SECURITY] Odmítnuta položka fronty obsahující zakázaný klíč SystemTask.")
            continue
        # HandBrake 1.12 (2.17.0-dev.1): fronta Windows GUI 1.12 má filtry v jiném tvaru (Task.VideoFilters) a libhb JSON
        # jiná čísla filtrů a mixdownů – převést / zapsat číslování, dřív než se úloha uloží (do 2.16 se filtry ztratily)
        try:
            hbx.normalize_import_item(item, manager_hb_version())
        except Exception as e:                                    # noqa: BLE001
            logger.warning(f"HandBrake 1.12 queue normalization failed: {e}")
        orig_s = extract_orig_source_from_payload(item)
        raw_b = extract_basename(orig_s)
        j_hash = hashlib.md5(json.dumps(item, sort_keys=True).encode('utf-8')).hexdigest()

        dst_v = j_node.get("Destination", {})
        orig_d = dst_v.get("File", "") if isinstance(dst_v, dict) else str(dst_v)
        if not orig_d and isinstance(item.get("uiSettings"), dict):
            orig_d = str(item["uiSettings"].get("destination") or "")

        dest_b = extract_basename(orig_d if orig_d else orig_s)
        base, ext = os.path.splitext(dest_b)
        if ext.lower() == '.iso' or ext.lower() not in ['.mkv', '.mp4', '.m4v', '.webm', '.mov']:
            dest_b = base + '.mkv'

        if orig_d and ("\\" in orig_d or "/" in orig_d):
            sep = "\\" if "\\" in orig_d else "/"
            disp_dest = orig_d.rsplit(sep, 1)[0] + sep + dest_b
        else:
            disp_dest = f"/outputs/{dest_b}"

        temp_j = models.Job(
            job_hash=j_hash, original_filename=raw_b, source_path=orig_s,
            dest_path=disp_dest, hb_json_payload=item, status="WAITING", priority=1
        )
        # Nepřistupovat na disk / 7z při HTTP importu (ISO/BDMV sondování proběhne asynchronně ve ffprobe_worker_loop)
        populate_job_static_metadata(temp_j, allow_disk_probe=False)
        prepared_items.append(temp_j)

    prev_imm = set_tx_immediate(True)
    db = SessionLocal()
    added_cnt, skipped_cnt = 0, 0
    try:
        existing_hashes = {
            r[0] for r in db.query(models.Job.job_hash).filter(
                models.Job.status.in_(["WAITING", "IN_PROGRESS", "STAGING", "PREMUX", "COPYING", "WAITING_DISK", "PAUSED"])
            ).all()
        }
        next_p = next_bottom_priority(db)

        # job_hash je v DB unikátní i pro dokončené / zrušené / chybové úlohy. Když se znovu načte úloha,
        # která už jednou proběhla, starý záznam (historie) dostane příponu a nová úloha se normálně zařadí.
        # Duplicita v aktivní frontě se dál přeskakuje.
        new_hashes = {nj.job_hash for nj in prepared_items if nj.job_hash not in existing_hashes}
        if new_hashes:
            nh_list = list(new_hashes)
            old_rows = []
            for i in range(0, len(nh_list), 500):
                old_rows += (
                    db.query(models.Job)
                    .options(defer(models.Job.hb_json_payload))
                    .filter(models.Job.job_hash.in_(nh_list[i:i + 500]))
                    .all()
                )
            for orow in old_rows:
                orow.job_hash = f"{orow.job_hash}~{orow.id}"
            if old_rows:
                db.flush()

        for nj in prepared_items:
            if nj.job_hash in existing_hashes:
                skipped_cnt += 1
                continue
            existing_hashes.add(nj.job_hash)
            nj.priority = next_p
            next_p += 1
            db.add(nj)
            added_cnt += 1

        if added_cnt > 0:
            db.commit()
            source_check.wake.set()                      # nové úlohy: je jejich zdroj celý?
            if log:              # Příprava píše vlastní řádek (2.16.0-dev.14, P32 – dřív dva řádky na každou úlohu)
                append_manager_log(
                    T("mgr_imported_new_jobs_into", added_cnt, skipped_cnt)
                )
    except Exception as e:
        try:
            db.rollback()
        except Exception:
            pass
        logger.error(f"Error importing queue to DB: {e}")
        raise
    finally:
        db.close()
        set_tx_immediate(prev_imm)
    return added_cnt, skipped_cnt


def process_watchdog_file(filepath):
    try:
        # Počkat na dokončení SMB/lokálního zápisu (2 shodné po sobě jdoucí kontroly velikosti a mtime, max. 5 s)
        prev_stat = None
        stable = 0
        for _ in range(10):
            try:
                st = os.stat(filepath)
            except FileNotFoundError:
                return
            cur_stat = (st.st_size, st.st_mtime_ns)
            if cur_stat == prev_stat and st.st_size > 0:
                stable += 1
                if stable >= 2:
                    break
            else:
                stable = 0
                prev_stat = cur_stat
            time.sleep(0.5)
        with open(filepath, 'r', encoding='utf-8-sig') as f:
            pl = json.load(f, parse_constant=lambda x: None)
        if pl:
            import_queue_payloads_to_db(pl if isinstance(pl, list) else [pl])
        try:
            os.remove(filepath)
        except Exception:
            try:
                os.replace(filepath, filepath + ".imported")
            except Exception:
                pass
    except Exception as e:
        logger.error(f"Error processing watchdog file ({filepath}): {e}")
        try:
            os.replace(filepath, filepath + ".error")
        except Exception:
            pass


def poll_directory():
    while True:
        try:
            if os.path.exists(WATCH_DIR):
                for fn in os.listdir(WATCH_DIR):
                    if fn.startswith("queue") and fn.endswith(".json"):
                        fp = os.path.join(WATCH_DIR, fn)
                        if os.path.isfile(fp):
                            process_watchdog_file(fp)
        except Exception:
            pass
        time.sleep(3)


def parse_unc_path(p: str):
    s = str(p or "").strip().replace("/", "\\")
    if not s.startswith("\\\\"):
        return None
    parts = [x for x in s.lstrip("\\").split("\\") if x]
    if len(parts) < 2:
        return None
    return parts[0], parts[1], "\\".join(parts[2:])


def test_smb_unc_path(unc_path: str, username: str, password: str, need_write: bool = False, timeout_s: int = 8) -> dict:
    """
    Reálný test síťové cesty z Managera: (1) TCP 445, (2) SMB přihlášení,
    (3) výpis složky (čtení), (4) volitelně zápis + smazání testovacího souboru.
    Používá čistě Python knihovnu smbprotocol (bez mount/CAP_SYS_ADMIN v kontejneru).
    """
    res = {"path": unc_path or "", "ok": False, "skipped": False, "stage": "", "detail": "",
           "reachable": False, "auth_ok": False, "read_ok": False, "write_ok": None}
    if not str(unc_path or "").strip():
        res.update(ok=True, skipped=True, stage="empty", detail=T("smb_test_empty"))
        return res
    parsed = parse_unc_path(unc_path)
    if not parsed:
        res.update(ok=True, skipped=True, stage="not_unc", detail=T("smb_test_not_unc"))
        return res
    host, share, sub = parsed
    try:
        socket.create_connection((host, 445), timeout=3.0).close()
        res["reachable"] = True
    except Exception as e:
        res.update(stage="tcp", detail=T("smb_test_unreachable", host, str(e)[:80]))
        return res

    try:
        import smbclient  # z balíčku smbprotocol
    except Exception:
        res.update(ok=True, stage="tcp_only", detail=T("smb_test_tcp_only", host))
        return res

    stage = "auth"
    try:
        smbclient.register_session(host, username=(username or None), password=(password or None), connection_timeout=int(timeout_s))
        res["auth_ok"] = True
        stage = "read"
        full = f"\\\\{host}\\{share}" + (f"\\{sub}" if sub else "")
        entries = smbclient.listdir(full)
        res["read_ok"] = True
        if need_write:
            stage = "write"
            probe = f"{full}\\.hb_smb_probe_manager.tmp"     # fixed name: a failed delete leaves one file, not one per test
            try:
                with smbclient.open_file(probe, mode="w") as fh:
                    fh.write("hb-cluster-smb-probe")
            finally:
                for _i in range(3):
                    try:
                        smbclient.remove(probe)
                        break
                    except Exception:
                        time.sleep(0.3 * (_i + 1))
            res["write_ok"] = True
        res.update(ok=True, stage="ok", detail=T("smb_test_ok_rw" if need_write else "smb_test_ok_read", len(entries)))
    except Exception as e:
        if stage == "write":
            res["write_ok"] = False
        key = {"auth": "smb_test_auth_failed", "read": "smb_test_read_failed", "write": "smb_test_write_failed"}[stage]
        res.update(stage=stage, detail=T(key, str(e)[:140]))
    finally:
        try:
            smbclient.delete_session(host)
        except Exception:
            pass
    return res


def _cluster_has_active_transfers() -> bool:
    db = SessionLocal()
    try:
        return db.query(models.Job.id).filter(models.Job.status.in_(["COPYING", "STAGING", "PREMUX"])).count() > 0
    except Exception:
        return True
    finally:
        db.close()


TOOLSET_TICK_S = 60


def background_watcher_loop():
    """Hlídání na pozadí: sada nástrojů každou minutu (stažení pro nově připojené platformy, kontrola nové sady na
    GitHubu podle kanálu – toolsets.tick je levný, když není co dělat) a nová verze Manageru na GHCR každých 5 minut."""
    time.sleep(15)  # po startu nechat workery zaregistrovat (heartbeat) – podle nich se rozhoduje, které platformy stáhnout
    last_ghcr = 0.0
    while True:
        try:
            toolsets.tick()
        except Exception as e:
            logger.warning(f"Tool set check failed: {e}")
        if time.time() - last_ghcr >= GHCR_CHECK_MIN_INTERVAL_S:
            last_ghcr = time.time()
            try:
                st = check_ghcr_manager_update(force=True)
                if (
                    getattr(AppState, "auto_update_cluster", False)
                    and st.get("update_available")
                    and st.get("docker_sock_available")
                    and not st.get("updating")
                    and not manager_update_blocked(st.get("remote_version") or "")
                    and not toolsets.busy()
                    and not _cluster_has_active_transfers()
                ):
                    perform_cluster_self_update(reason="auto")
            except Exception:
                pass
        time.sleep(TOOLSET_TICK_S)


def shutdown_database_cleanly():
    """SIGTERM/SIGINT (docker stop): WAL checkpoint + uzavření všech SQLite spojení,
    aby po zastavení kontejneru nezůstaly neuzavřené soubory cluster.db-wal / -shm."""
    wait_worker_info_saved(3.0)          # rozběhnuté zápisy údajů workerů (2.15.0-dev.23)
    try:
        run_sqlite_pragma("PRAGMA wal_checkpoint(TRUNCATE)")
    except Exception as e:
        logger.warning(f"WAL checkpoint on shutdown failed: {e}")
    try:
        engine.dispose()
    except Exception:
        pass


def restore_worker_policies_from_backup(db_session):
    backup = getattr(AppState, "worker_policies_backup", None) or {}
    if not isinstance(backup, dict) or not backup:
        return
    existing = {p.worker_name: p for p in db_session.query(models.WorkerPolicy).all()}
    for w_name, b_cfg in backup.items():
        if not w_name or not isinstance(b_cfg, dict):
            continue
        pol = existing.get(w_name)
        if not pol:
            cap_b = str(b_cfg.get("capability") or "all")
            allow_4k_b = bool(b_cfg.get("allow_4k", cap_b not in ("1080p", "sd", "720p"))) and (cap_b not in ("1080p", "sd", "720p"))
            def_b = default_slots_for_worker(cap_b if not allow_4k_b or cap_b in ("sd", "720p", "1080p") else "all")
            pol = models.WorkerPolicy(
                worker_name=w_name,
                max_slots=clamp_num(b_cfg.get("max_slots"), 1, 16, def_b, as_int=True),
                capability=cap_b,
                allow_4k=allow_4k_b,
                is_enabled=bool(b_cfg.get("is_enabled", True)),
                prioritize_4k=bool(b_cfg.get("prioritize_4k", AppState.default_prioritize_4k)),
                use_local_temp=bool(b_cfg.get("use_local_temp", AppState.default_use_local_temp)),
                staging_mode=str(b_cfg.get("staging_mode") or AppState.default_staging_mode),
                power_mode=str(b_cfg.get("power_mode") or AppState.default_power_mode),
                custom_cores=serialize_custom_cores_list(b_cfg.get("custom_cores")),
                gpu_slots=clamp_num(b_cfg.get("gpu_slots"), 0, GPU_SLOTS_MAX, GPU_SLOTS_DEFAULT, as_int=True),
                gpu_slots_dev=json.dumps(parse_gpu_slots_dev(b_cfg.get("gpu_slots_dev")), sort_keys=True) if parse_gpu_slots_dev(b_cfg.get("gpu_slots_dev")) else None,
                svc_help=sanitize_svc_help(b_cfg.get("svc_help")),
                svc_paused=bool(b_cfg.get("svc_paused", False)),
                night_hours=parse_night_hours(b_cfg.get("night_hours")),
                tune=str(b_cfg.get("tune") or "")[:4000],
            )
            db_session.add(pol)
        else:
            if "is_enabled" in b_cfg and b_cfg["is_enabled"] is not None:
                pol.is_enabled = bool(b_cfg["is_enabled"])
            if "custom_cores" in b_cfg and not getattr(pol, "custom_cores", ""):
                pol.custom_cores = serialize_custom_cores_list(b_cfg.get("custom_cores"))
    db_session.flush()


SVC_HELP_MODES = ("busy", "idle", "off")


def sanitize_svc_help(v) -> str:
    """Volba workeru „Pomáhat s přípravou úloh“ (2.16.0-dev.6): busy = i během převodu (výchozí), idle = jen když
    nepřevádí, off = ne."""
    v = str(v or "").strip().lower()
    return v if v in SVC_HELP_MODES else "busy"


def worker_svc_help(pol) -> str:
    return sanitize_svc_help(getattr(pol, "svc_help", None) if pol is not None else None)


NIGHT_HOURS_DEFAULT = "22:00-06:00"


def parse_night_hours(v) -> str:
    """Od–do režimu NIGHT ve tvaru „22:00-06:00“ (2.19.0-dev.4); "" = nesmysl nebo nezadáno. Přes půlnoc i ve dne."""
    m = re.fullmatch(r"\s*(\d{1,2}):(\d{2})\s*-\s*(\d{1,2}):(\d{2})\s*", str(v or ""))
    if not m:
        return ""
    a, b, c, d = (int(x) for x in m.groups())
    return f"{a:02d}:{b:02d}-{c:02d}:{d:02d}" if a < 24 and c < 24 and b < 60 and d < 60 and (a, b) != (c, d) else ""


def worker_night_hours(pol) -> str:
    return parse_night_hours(getattr(pol, "night_hours", "") if pol is not None else "") or NIGHT_HOURS_DEFAULT


def get_or_create_worker_policy(db_session, w_name: str):
    pol = db_session.query(models.WorkerPolicy).filter(models.WorkerPolicy.worker_name == w_name).first()
    if not pol:
        b_cfg = (getattr(AppState, "worker_policies_backup", None) or {}).get(w_name) or {}
        cap_s = str(b_cfg.get("capability") or "all")
        allow_4k_v = bool(b_cfg.get("allow_4k", cap_s not in ("1080p", "sd", "720p"))) and (cap_s not in ("1080p", "sd", "720p"))
        def_slots = default_slots_for_worker(cap_s) if not (cap_s == "all" and not allow_4k_v) else 2
        pol = models.WorkerPolicy(
            worker_name=w_name,
            max_slots=clamp_num(b_cfg.get("max_slots"), 1, 16, def_slots, as_int=True),
            capability=cap_s,
            allow_4k=allow_4k_v,
            is_enabled=bool(b_cfg.get("is_enabled", True)),
            prioritize_4k=bool(b_cfg.get("prioritize_4k", AppState.default_prioritize_4k)),
            use_local_temp=bool(b_cfg.get("use_local_temp", AppState.default_use_local_temp)),
            staging_mode=str(b_cfg.get("staging_mode") or AppState.default_staging_mode),
            power_mode=str(b_cfg.get("power_mode") or AppState.default_power_mode),
            custom_cores=serialize_custom_cores_list(b_cfg.get("custom_cores")),
            gpu_slots=clamp_num(b_cfg.get("gpu_slots"), 0, GPU_SLOTS_MAX, GPU_SLOTS_DEFAULT, as_int=True),
            gpu_slots_dev=json.dumps(parse_gpu_slots_dev(b_cfg.get("gpu_slots_dev")), sort_keys=True) if parse_gpu_slots_dev(b_cfg.get("gpu_slots_dev")) else None,
            svc_help=sanitize_svc_help(b_cfg.get("svc_help")),
            svc_paused=bool(b_cfg.get("svc_paused", False)),
            night_hours=parse_night_hours(b_cfg.get("night_hours")),
            tune=str(b_cfg.get("tune") or "")[:4000] if b_cfg else '{"new": 1}',       # úplně nový worker se otestuje (worker_tune.py)
        )
        try:
            db_session.add(pol)
            db_session.commit()
            db_session.refresh(pol)
            save_manager_config(db_session)
        except IntegrityError:
            db_session.rollback()
            pol = db_session.query(models.WorkerPolicy).filter(models.WorkerPolicy.worker_name == w_name).first()
            if not pol:
                raise
        except OperationalError as e:
            # První hlášení nového workeru během cizího zápisu: čtení se na zápis povýšit nedá a SQLite hned hlásí
            # „database is locked“. Vytvoří se znovu jako zapisovatel, který na uvolnění databáze počká (2.15.0-dev.23).
            if not _is_db_lock_error(e):
                raise
            db_session.rollback()
            prev_imm = set_tx_immediate(True)
            try:
                found = db_session.query(models.WorkerPolicy).filter(models.WorkerPolicy.worker_name == w_name).first()
                if found is None:
                    db_session.add(pol)
                db_session.commit()
            finally:
                set_tx_immediate(prev_imm)
            if found is None:
                db_session.refresh(pol)
                save_manager_config(db_session)
            else:
                pol = found
    return pol


def _is_db_lock_error(exc: Exception) -> bool:
    s = str(exc or "").lower()
    return "database is locked" in s or "database table is locked" in s or "sqlite_busy" in s


# S1: chyba přístupu ke zdroji (FILE – worker zdroj nevidí a nestáhl ho ani přes relay, Manager ho přitom má):
# úloha se vrátí do fronty, worker dostane pauzu 10 min (vidět na kartě), 3× za sebou → vypnout příjem s důvodem.
# Úspěšně dokončená úloha počítadlo nuluje.
FILE_ERROR_COOLDOWN_S = 600
FILE_ERROR_DISABLE_AFTER = 3
worker_file_errors = {}         # jméno → počet chyb FILE za sebou
worker_cooldown = {}            # jméno → {"until": čas, "reason": text}
worker_intake_off_reason = {}   # jméno → proč Manager sám vypnul příjem (zmizí po zapnutí příjmu)


def note_worker_file_error(db_session, w_name: str) -> str:
    """Zaznamená chybu FILE workeru. Vrací 'cooldown' (pauza 10 min) nebo 'disabled' (vypnutý příjem)."""
    if not w_name:
        return ""
    n = worker_file_errors.get(w_name, 0) + 1
    if n >= FILE_ERROR_DISABLE_AFTER:
        worker_file_errors.pop(w_name, None)
        worker_cooldown.pop(w_name, None)
        disable_worker_in_db(db_session, w_name)
        worker_intake_off_reason[w_name] = T("wrk_reason_file_errors", FILE_ERROR_DISABLE_AFTER)
        append_manager_log(T("api_worker_file_errors_disabled", w_name, FILE_ERROR_DISABLE_AFTER))
        return "disabled"
    worker_file_errors[w_name] = n
    worker_cooldown[w_name] = {"until": time.time() + FILE_ERROR_COOLDOWN_S, "reason": T("wrk_reason_file_error_pause")}
    append_manager_log(T("api_worker_file_error_pause", w_name, FILE_ERROR_COOLDOWN_S // 60, n, FILE_ERROR_DISABLE_AFTER))
    return "cooldown"


def worker_cooldown_left(w_name: str) -> int:
    """Kolik sekund má worker ještě pauzu po chybě FILE (0 = žádná)."""
    c = worker_cooldown.get(w_name or "")
    if not c:
        return 0
    left = int(c.get("until", 0) - time.time())
    if left <= 0:
        worker_cooldown.pop(w_name, None)
        return 0
    return left


def note_worker_job_success(w_name: str):
    if not w_name:
        return
    worker_file_errors.pop(w_name, None)
    worker_cooldown.pop(w_name, None)


def clear_worker_intake_off_reason(w_name: str):
    """Volá se při zapnutí příjmu (is_enabled=True): vymaže důvod předchozího auto-vypnutí i pauzu."""
    if not w_name:
        return
    worker_intake_off_reason.pop(w_name, None)
    worker_cooldown.pop(w_name, None)
    worker_file_errors.pop(w_name, None)


def cleanup_deleted_worker_state(w_name: str):
    """Uklidí veškerý in-memory stav smazaného workeru ze všech slovníků (ochrana proti úniku RAM)."""
    if not w_name:
        return
    for d in (
        active_workers, worker_versions, worker_seen_ip, worker_seen_ip_recent, worker_macs, worker_update_now,
        worker_gpu_retest, worker_gpu_seen, encoding_now,
        worker_telemetry, worker_telemetry_history,
        worker_file_errors, worker_cooldown, worker_intake_off_reason, worker_storage_state, worker_tools_wait_since,
        worker_left,
    ):
        d.pop(w_name, None)
    with worker_last_info_lock:
        worker_last_info.pop(w_name, None)
    clear_worker_gpu_blocks(w_name)
    with handshake_lock:
        worker_handshakes.pop(w_name, None)
        active_handshake_tokens.pop(w_name, None)
    with held_sync_lock:
        worker_reported_held_jobs.pop(w_name, None)
    with logs_lock:
        worker_logs_store.pop(w_name, None)
    with windows_settings_lock:
        if isinstance(AppState.worker_windows_settings, dict):
            AppState.worker_windows_settings.pop(w_name, None)
        if isinstance(AppState.pending_worker_windows_settings, dict):
            AppState.pending_worker_windows_settings.pop(w_name, None)
    with config_file_lock:
        if isinstance(AppState.worker_policies_backup, dict):
            AppState.worker_policies_backup.pop(w_name, None)


def reset_job_for_requeue(job, priority=None, reset_attempts: bool = False, clear_errors: bool = True):
    """Jednotný reset všech běhových polí úlohy při vrácení zpět do fronty (WAITING)."""
    if job.status == "COMPLETED":                  # dokončená úloha znovu = nová úloha, přednost ani připnutí si nenese
        job.run_when, job.pin_mode, job.pin_workers, job.due_at = 0, "", "", 0
    job.frozen_for = 0
    job.status = "WAITING"
    setattr(job, "is_paused", False)
    if priority is not None:
        job.priority = int(priority)
    job.worker_name = job.enc_worker = None
    job_turn.pop(job.id, None)
    job.progress = 0.0
    job.fps_current = 0.0
    job.fps_avg = 0.0
    job.speed_mbps = 0.0
    job.elapsed_sec = 0
    job.eta_sec = 0
    job.transferred_bytes = 0
    job.is_net_fallback = False
    setattr(job, "net_fallback_reason", None)
    setattr(job, "disk_hold_reason", "")
    try:
        # úloha z presetu HB Clusteru starší generace (2.17.0-dev.9), hlavně dokončená „Znovu do fronty“: dnešní volby kodéru
        import presets as _ps
        if _ps.refresh_task(job.hb_json_payload, test=True):
            pl = copy.deepcopy(dict(job.hb_json_payload))
            _ps.refresh_task(pl)
            job.hb_json_payload = pl
    except Exception:
        pass
    if getattr(job, "hbc_out", None) or '"st"' in str(getattr(job, "hbc_devs", None) or ""):
        # dokončená úloha znovu do fronty (2.16.0-dev.18): skutečné stopy a zmrazené odchylky patří předchozímu převodu,
        # kroky plánu se zase řídí Nastavením
        job.hbc_out = None
        job.hbc_devs = None
        try:
            import addons as _ad
            job.hbc_plan = _ad.plan_of(job.hb_json_payload)
        except Exception:
            pass
    if getattr(job, "id", None) is not None:
        job_hb_tasks.pop(job.id, None)
    if reset_attempts:
        job.attempt_count = 0
        if getattr(job, "id", None) is not None:
            clear_job_failure_record(job.id)
    if clear_errors:
        job.error_code = None
        job.error_detail = None
    if getattr(job, "id", None) is not None:
        clear_disk_hold_tracking(job.id)
        job_heartbeats.pop(job.id, None)
        job_assigned_time.pop(job.id, None)
        release_output_upload_slot(job.id)


def disable_worker_in_db(db_session, w_name: str):
    if w_name:
        pol = db_session.query(models.WorkerPolicy).filter(models.WorkerPolicy.worker_name == w_name).first()
        if pol:
            pol.is_enabled = False
            db_session.flush()
            save_manager_config(db_session)


def clean_old_jobs(days=30):
    prev_imm = set_tx_immediate(True)
    db = SessionLocal()
    try:
        cutoff = datetime.datetime.utcnow() - datetime.timedelta(days=days)
        deleted = db.query(models.Job).filter(models.Job.status.in_(["COMPLETED", "CANCELLED"]), models.Job.created_at < cutoff).delete()
        db.commit()
        if deleted:
            invalidate_analytics_cache()
    except Exception:
        try:
            db.rollback()
        except Exception:
            pass
    finally:
        db.close()
        set_tx_immediate(prev_imm)



def _job_preset_mod(j, preset_name) -> list:
    """Klíče presetu upravené v editoru HB Clusteru (2.16.0-dev.15, R8) – jen u úlohy „(Modified)“; úloha z fronty
    HandBrake GUI je nemá."""
    if "(Modified)" not in str(preset_name or ""):
        return []
    p = j.hb_json_payload
    if isinstance(p, str):
        try:
            p = json.loads(p)
        except Exception:
            return []
    mod = ((p or {}).get("HBCluster") or {}).get("preset_mod") if isinstance(p, dict) else None
    return [str(x) for x in mod][:40] if isinstance(mod, list) else []


def record_disk_hold_entered(job_id: int):
    now_t = time.time()
    with held_sync_lock:
        disk_hold_entered_ts[job_id] = now_t
        orphaned_disk_missing_since.pop(job_id, None)


def clear_disk_hold_tracking(job_id: int):
    with held_sync_lock:
        disk_hold_entered_ts.pop(job_id, None)
        orphaned_disk_missing_since.pop(job_id, None)


def mark_held_disk_job_lost(db, job, worker_name: str = ""):
    """Vrátí osiřelou úlohu z WAITING_DISK zpět na začátek fronty (WAITING), pokud její výstup v /temp zmizel."""
    w_lbl = sanitize_display_name(worker_name or getattr(job, "worker_name", "") or "worker", "worker")
    reset_job_for_requeue(job, priority=next_top_priority(db), clear_errors=False)
    job.error_code = "ERR_HELD_OUTPUT_LOST"
    job.error_detail = w_lbl
    append_manager_log(T("api_job_held_output_lost", job.id, job.original_filename, w_lbl))


def reconcile_worker_held_disk_jobs(db, worker_name: str, reported_held_ids, active_running_ids=None, grace_sec: float = 45.0) -> list:
    """Porovná workerem hlášené podržené úlohy s DB; dlouhodobě chybějící vrátí zpět na začátek fronty (WAITING)."""
    if not worker_name or reported_held_ids is None:
        return []
    now_t = time.time()
    held_set = set()
    for x in reported_held_ids:
        try:
            held_set.add(int(x))
        except (TypeError, ValueError):
            pass
    present_ids = set(held_set)
    for x in (active_running_ids or ()):
        try:
            present_ids.add(int(x))
        except (TypeError, ValueError):
            pass

    with held_sync_lock:
        worker_reported_held_jobs[worker_name] = (now_t, held_set)

    disk_jobs = (
        db.query(models.Job)
        .options(defer(models.Job.hb_json_payload))
        .filter(models.Job.status == "WAITING_DISK", models.Job.worker_name == worker_name)
        .all()
    )
    if not disk_jobs:
        return []

    lost_ids = []
    for dj in disk_jobs:
        if dj.id in present_ids:
            with held_sync_lock:
                orphaned_disk_missing_since.pop(dj.id, None)
            job_heartbeats[dj.id] = now_t
            continue
        with held_sync_lock:
            entered_ts = disk_hold_entered_ts.get(dj.id, 0.0)
        if (now_t - entered_ts) < 12.0 or (now_t - job_assigned_time.get(dj.id, 0.0)) < grace_sec:
            continue
        with held_sync_lock:
            first_ts = orphaned_disk_missing_since.setdefault(dj.id, now_t)
        if (now_t - first_ts) >= grace_sec:
            mark_held_disk_job_lost(db, dj, worker_name)
            lost_ids.append(dj.id)
    return lost_ids


def is_job_known_missing_on_worker(job_id: int, worker_name: str, max_age_sec: float = 30.0) -> bool:
    """Vrátí True, pokud online worker čerstvě nahlásil seznam podržených úloh a toto ID v něm není."""
    if not worker_name:
        return False
    now_t = time.time()
    l_seen = worker_seen_ts(worker_name)
    if not l_seen or (now_t - l_seen) > max_age_sec:
        return False
    with held_sync_lock:
        rep = worker_reported_held_jobs.get(worker_name)
        entered_ts = disk_hold_entered_ts.get(job_id, 0.0)
    if not rep:
        return False
    rep_ts, held_set = rep
    if (now_t - rep_ts) > max_age_sec:
        return False
    if entered_ts > 0.0 and rep_ts < (entered_ts + 5.0):
        return False
    return int(job_id) not in held_set


def release_or_fail_held_disk_jobs(db, jobs_list) -> tuple:
    """Při ručním pokusu o nahrání buď uvolní slot, nebo rovnou vrátí ztracené úlohy zpět do fronty."""
    released_ids, lost_ids = [], []
    for j in jobs_list:
        if j.status == "WAITING_DISK" and is_job_known_missing_on_worker(j.id, j.worker_name):
            mark_held_disk_job_lost(db, j, j.worker_name)
            lost_ids.append(j.id)
        else:
            with upload_reservation_lock:
                manual_upload_release_ids.add(j.id)
            released_ids.append(j.id)
    return released_ids, lost_ids


def compute_cleanup_held_job_ids(db, worker_name: str, reported_held_ids) -> list:
    """Vrátí ID podržených úloh hlášených workerem, které v DB neexistují, jsou hotové/zrušené nebo patří jinému workeru.
    Pokud úloha mezitím spadla do WAITING/ERROR bez cizího vlastníka (např. při restartu Manageru během výpadku NAS),
    obnoví ji zpět do WAITING_DISK pro tento worker místo zničení hotového videa."""
    if not worker_name or not reported_held_ids:
        return []
    req_ids = []
    seen = set()
    for x in reported_held_ids:
        try:
            jid = int(x)
        except (TypeError, ValueError):
            continue
        if jid not in seen:
            seen.add(jid)
            req_ids.append(jid)
    if not req_ids:
        return []
    jobs = db.query(models.Job).options(defer(models.Job.hb_json_payload)).filter(
        models.Job.id.in_(req_ids)
    ).all()
    by_id = {j.id: j for j in jobs}
    cleanup_ids = []
    revived = False
    now_t = time.time()
    for jid in req_ids:
        j = by_id.get(jid)
        if j is None:
            cleanup_ids.append(jid)
            continue
        st, w_name = j.status, j.worker_name
        if st in ("WAITING_DISK", "COPYING") and w_name == worker_name:
            job_heartbeats[jid] = now_t
            continue
        if st in ("WAITING", "ERROR") and (not w_name or w_name == worker_name):
            # Worker má hotové video v local temp – nikdy ho neničit, obnovit WAITING_DISK
            j.status = "WAITING_DISK"
            j.worker_name = worker_name
            j.progress = 100.0
            j.is_paused = False
            job_heartbeats[jid] = now_t
            drop_output_reservation(jid)
            with held_sync_lock:
                disk_hold_entered_ts[jid] = now_t
                orphaned_disk_missing_since.pop(jid, None)
            revived = True
            continue
        cleanup_ids.append(jid)
    if revived:
        try:
            db.commit()
        except Exception:
            db.rollback()
    return cleanup_ids


def check_zombie_jobs():
    now_t = time.time()
    prev_imm = set_tx_immediate(True)
    db = SessionLocal()
    try:
        running_list = (
            db.query(models.Job)
            .options(defer(models.Job.hb_json_payload))
            .filter(models.Job.status.in_(ACTIVE_JOB_STATUSES))
            .all()
        )
        dirty = False

        for j in running_list:
            if j.id not in job_heartbeats:
                job_heartbeats[j.id] = now_t
                continue
            if j.status != "WAITING_DISK":
                left = worker_left_info(j.worker_name or "")
                if left and now_t - left["ts"] > LEAVE_LATE_S:
                    # worker se odhlásil, ale úlohu se tehdy vrátit nepodařilo (třeba obsazená databáze) – 2.16.0-dev.19
                    w_gone = j.worker_name
                    note_left_job(j, w_gone)
                    reset_job_for_requeue(j, priority=next_top_priority(db), clear_errors=True)
                    j.error_code = ERR_WORKER_LEFT
                    j.error_detail = f"{left['reason']}|{w_gone}"
                    append_manager_log(T("api_worker_left_" + left["reason"], w_gone) + " " +
                                       T("api_worker_left_jobs", job_names_for_log([(j.id, j.original_filename)])))
                    dirty = True
                    continue
            if j.status == "WAITING_DISK" or bool(getattr(j, "is_paused", False)):
                w_last = worker_seen_ts(j.worker_name or "")
                if (now_t - w_last) <= 120:
                    job_heartbeats[j.id] = now_t
                    continue

            if now_t - job_heartbeats[j.id] > 300:
                if j.status == "WAITING_DISK":
                    continue
                if bool(getattr(j, "is_paused", False)):
                    # 2.16.0-dev.19: převod stál (pozastavil ho uživatel) a worker mezitím zmizel – úloha za to nemůže
                    w_gone = sanitize_display_name(j.worker_name or "worker", "worker")
                    append_manager_log(T("mgr_paused_job_worker_gone", j.id, j.original_filename, w_gone))
                    reset_job_for_requeue(j, priority=next_top_priority(db), clear_errors=True)
                    j.error_code = ERR_PAUSED_WORKER_GONE
                    j.error_detail = w_gone
                    dirty = True
                    continue
                j.attempt_count += 1
                j.error_code = "ERR_ZOMBIE_TIMEOUT"
                j.error_detail = f"Timeout on {j.worker_name or 'worker'}"
                append_manager_log(
                    T("mgr_job_worker_stopped_responding", j.id, j.original_filename, j.worker_name)
                )
                if j.attempt_count >= 3:
                    j.status = "ERROR"
                    setattr(j, "is_paused", False)
                    job_heartbeats.pop(j.id, None)
                    job_assigned_time.pop(j.id, None)
                    release_output_upload_slot(j.id)
                else:
                    reset_job_for_requeue(j, priority=next_top_priority(db), clear_errors=False)
                dirty = True

        if dirty:
            db.commit()

        # Úklid neaktivních klíčů z in-memory heartbeat map (prevence pomalého úniku RAM)
        active_ids = {j.id for j in running_list if j.status in ACTIVE_JOB_STATUSES}
        for stale_id in list(job_heartbeats.keys()):
            if stale_id not in active_ids and (now_t - float(job_heartbeats.get(stale_id) or 0)) > 60:
                job_heartbeats.pop(stale_id, None)
        for stale_id in list(job_assigned_time.keys()):
            if stale_id not in active_ids and (now_t - float(job_assigned_time.get(stale_id) or 0)) > 60:
                job_assigned_time.pop(stale_id, None)
    except Exception:
        try:
            db.rollback()
        except Exception:
            pass
    finally:
        db.close()
        set_tx_immediate(prev_imm)

    if AppState.auto_clean_history:
        clean_old_jobs(30)


def count_burned_subtitles(payload) -> int:
    """R1: kolik titulků má v HandBrake GUI zapnuté vypálení do obrazu (štítek Burn-in u úlohy)."""
    try:
        _, job_node = unwrap_job_payload_nodes(payload)
        st = job_node.get("SubtitleTracks") if isinstance(job_node, dict) else None
        if not isinstance(st, list):
            st = (job_node.get("Subtitle") or {}).get("SubtitleList") if isinstance(job_node, dict) and isinstance(job_node.get("Subtitle"), dict) else []
        return sum(1 for t in (st or []) if isinstance(t, dict) and (t.get("Burned") or t.get("Burn")))
    except Exception:
        return 0


def serialize_job(j: models.Job) -> dict:
    has_meta = bool(
        j.res_in
        and j.res_in not in ("Neznámé", "Unknown")
        and j.res_out
        and j.preset_name
        and j.video_encoder
        and ((j.video_duration_sec or 0) > 0 or j.status == "COMPLETED")
    )
    if has_meta:
        in_l = j.res_in
        out_l = j.res_out
        dur_s = float(j.video_duration_sec or 0.0)
        preset_n = j.preset_name
    else:
        in_l, out_l, _, dur_s, preset_n = get_job_media_info_ext(j)

    full_s = j.source_path or extract_orig_source_from_payload(j.hb_json_payload) or j.original_filename
    dest_fn = j.dest_path.split('\\')[-1] if '\\' in (j.dest_path or "") else (j.dest_path or "").split('/')[-1]

    if not j.video_encoder:
        populate_job_static_metadata(j, allow_disk_probe=False)

    eff_res_in = in_l if (in_l and in_l not in ("Neznámé", "Unknown")) else (j.res_in if (j.res_in and j.res_in not in ("Neznámé", "Unknown")) else T("job_unknown"))
    eff_res_out = out_l if out_l else (j.res_out or "1080p")
    eff_vid_dur = int(dur_s if dur_s > 0 else (j.video_duration_sec or 0))
    # Úloha jen na část filmu (2.14): délka = ta část, celý film zvlášť (odhad času, délka ve frontě, velikosti)
    rng_dur = float(getattr(j, "range_duration_sec", 0.0) or 0.0)
    src_vid_dur = 0
    if rng_dur > 0:
        src_vid_dur, eff_vid_dur = eff_vid_dur, int(round(rng_dur))

    rf_clean = None
    if j.video_rf is not None:
        rf_clean = int(j.video_rf) if float(j.video_rf).is_integer() else round(float(j.video_rf), 1)

    lpcm_c = getattr(j, "lpcm_Tracks_muxed", getattr(j, "lpcm_tracks_muxed", 0)) or 0
    v_in = 0 if int(j.v_bitrate_in_kbps or 0) == 2500 else int(j.v_bitrate_in_kbps or 0)
    a_in = int(j.a_bitrate_in_kbps or 0)
    v_out = int(j.v_bitrate_out_kbps or 0)
    src_b = int(j.src_size_bytes or 0)
    out_b = int(j.out_size_bytes or 0)

    s_low = (full_s or "").lower()
    persisted_disc = getattr(j, "is_disc_source", None)
    is_disc = bool(
        persisted_disc is True
        or s_low.endswith(".iso")
        or "bdmv" in s_low
        or "video_ts" in s_low
    )

    if src_b <= 0 and is_disc and full_s:
        with media_cache_lock:
            c_hit = media_cache.get(f"{full_s}::T1") or media_cache.get(full_s)
        if isinstance(c_hit, dict) and int(c_hit.get("src_bytes") or 0) > 0:
            src_b = int(c_hit["src_bytes"])

    # Soubor z fronty HandBrake GUI (2.16.0-dev.15, P14): datový tok obrazu ze statistiky BPS / ffprobe hned po importu
    # (dřív „Neměřeno“, dokud worker převod nezačal) – měří vlákno ffprobe na pozadí, jen pro zobrazení
    if v_in <= 0 and not is_disc and full_s and j.status in ("WAITING", "PAUSED", "WAITING_DISK", "STAGING"):
        v_in = file_vkbps_cached(full_s)

    full_vid_dur = src_vid_dur or eff_vid_dur   # velikost zdroje patří k celému filmu, ne k části
    if src_b >= 100 * 1024 * 1024 and full_vid_dur > 60 and is_disc and (v_in <= 0 or a_in <= 0):
        est_v, est_a = estimate_disc_bitrates_from_size_and_duration(
            src_b, float(full_vid_dur), None, a_in
        )
        if est_v > 0 and (v_in <= 0 or (est_v >= 8000 and v_in < est_v * 0.55) or (v_in > est_v * 1.65)):
            v_in = est_v
        if est_a > 0 and a_in <= 0:
            a_in = est_a

    is_ineff = bool(j.status == "COMPLETED" and v_in > 0 and v_out >= v_in)

    pm_stat = str(getattr(j, "premux_status", "") or "") if isinstance(getattr(j, "premux_status", ""), str) else ""
    if not pm_stat:
        if j.premux_applied:
            pm_stat = "OK"
        elif is_disc and j.status in ("IN_PROGRESS", "COPYING", "WAITING_DISK", "COMPLETED"):
            pm_stat = "FALLBACK" if AppState.smart_premux else "OFF"

    hold_reason = str(getattr(j, "disk_hold_reason", "") or "") if isinstance(getattr(j, "disk_hold_reason", ""), str) else ""

    b_subs_col = getattr(j, "burned_subs", None)
    if b_subs_col is not None and int(b_subs_col) >= 0:
        burned_val = int(b_subs_col)
    else:
        burned_val = count_burned_subtitles(j.hb_json_payload)

    return {
        "id": j.id,
        "is_disc_source": is_disc,
        "burned_subs": burned_val,
        "original_filename": j.original_filename,
        "dest_filename": dest_fn,
        "source_path": full_s,
        "dest_path": j.dest_path,
        "status": j.status,
        "is_paused": bool(getattr(j, "is_paused", False)),
        "priority": j.priority,
        "attempt_count": j.attempt_count,
        "progress": round(float(j.progress or 0.0), 1),
        "worker_name": j.worker_name or "",
        "worker_version": j.worker_version or "",
        "res_in": eff_res_in,
        "res_out": eff_res_out,
        "video_duration_sec": eff_vid_dur,
        "source_duration_sec": src_vid_dur,
        "preset_name": j.preset_name or preset_n,
        "preset_mod": _job_preset_mod(j, j.preset_name or preset_n),
        "encoder_summary": j.encoder_summary or "",
        "video_encoder": j.video_encoder or "",
        "enc_id": hbe.canonical_encoder_id(j.video_encoder or "default"),
        "enc_device": hbe.encoder_device(j.video_encoder or "default"),
        "enc_label": hbe.encoder_label(j.video_encoder or "default"),
        "enc_quality": hbe.quality_name(j.video_encoder or "default"),
        "video_preset": j.video_preset or "",
        "video_rf": rf_clean,
        "audio_count": int(j.audio_count or 0),
        "subs_count": int(j.subs_count or 0),
        "fps_current": round(float(j.fps_current or 0.0), 1),
        "fps_avg": round(float(j.fps_avg or 0.0), 1),
        "speed_mbps": round(float(j.speed_mbps or 0.0), 1),
        "elapsed_sec": int(j.elapsed_sec or 0),
        "eta_sec": int(j.eta_sec or 0),
        "hb_task": job_hb_tasks.get(j.id) if j.status == "IN_PROGRESS" else None,
        "turn": job_turn.get(j.id, 0) if j.status in COMPUTE_ACTIVE_STATUSES else 0,
        "transferred_bytes": int(j.transferred_bytes or 0),
        "src_size_bytes": src_b,
        "out_size_bytes": out_b,
        "duration_sec": int(j.duration_sec or 0),
        "completed_at": utc_iso(j.completed_at or j.created_at),
        "created_at": utc_iso(j.created_at),
        "subs_removed": int(j.subs_removed or 0),
        "subs_status": j.subs_status or "",
        "error_code": j.error_code or "",
        "error_detail": j.error_detail or "",
        "disk_hold_reason": hold_reason,
        # 2.16.0-dev.31: hotový film čeká na odhlášený worker (vypnutý počítač, zastavený kontejner), ne na místo
        # na disku – web ho nepočítá do upozornění na plný disk a místo „Čeká na disk“ ukáže „Čeká na worker“
        "held_for_worker": bool(j.status == "WAITING_DISK" and j.worker_name and worker_left_info(j.worker_name)),
        "enc_worker": j.enc_worker or "",                       # kdo film převedl, když ho drží jiný worker (2.20.0-dev.8)
        "hand": hand_moves.get(j.id) if j.status == "WAITING_DISK" else None,
        "is_net_fallback": bool(j.is_net_fallback),
        "net_fallback_reason": getattr(j, "net_fallback_reason", None) or "",
        "v_bitrate_in_kbps": v_in,
        "a_bitrate_in_kbps": a_in,
        "v_bitrate_out_kbps": v_out,
        "a_bitrate_out_kbps": int(j.a_bitrate_out_kbps or 0),
        "mkv_stats_written": bool(j.mkv_stats_written),
        "lpcm_tracks_muxed": int(lpcm_c),
        "premux_applied": bool(j.premux_applied),
        "premux_status": pm_stat,
        "is_ineffective": is_ineff,
        "job_weight": get_job_weight(j),
        # Čekající úloha, která na těchto workerech neprošla kontrolou výstupu – dostane ji jen jiný worker (2.15: štítek)
        "check_failed_on": (sorted(w for w, r in job_failure_record(j).items() if r.get("audit"))
                            if j.status == "WAITING" else []),
        # 2.16.0-dev.14 (R5): odchylky od Nastavení s důvodem (statické z dat úlohy + za běhu od workeru)
        "devs": _job_devs_safe(j),
        "no_premux": bool(getattr(j, "no_premux", False)),
        "run_when": int(getattr(j, "run_when", 0) or 0),           # Zařazení ve frontě (2.19.0-dev.3)
        "due": int(getattr(j, "due_at", 0) or 0),                  # Hotovo do (2.20.0-dev.4)
        "pin": [j.pin_mode, sorted(job_pins(j))] if getattr(j, "pin_mode", None) else None,
        "frozen_for": max(0, int(getattr(j, "frozen_for", 0) or 0)),
        "cut": source_cut.get(j.id) if j.status in ("WAITING", "PAUSED") else None,      # zdroj není celý (2.20.0-dev.7)
        "hb_min": str(getattr(j, "hb_min", None) or ""),            # potřebuje HandBrake 1.12 (2.17.0-dev.1)
        # 2.16.0-dev.18 (N9): stopy výsledku (stejně jako v Přípravě) a skutečné stopy hotového souboru
        "plan": _job_json_safe("plan_view", getattr(j, "hbc_plan", None)),
        "out": _job_json_safe("_store", getattr(j, "hbc_out", None)),
        "grain": _job_json_safe("grain_of", getattr(j, "hbc_meta", None)) or None,      # změřené zrno (2.20.0-dev.17)
    }


def _job_json_safe(fn: str, raw) -> dict:
    if not raw:
        return {}
    try:
        import addons as _ad
        return getattr(_ad, fn)(raw)
    except Exception:
        return {}


def _job_devs_safe(j) -> list:
    try:
        import addons as _ad
        return _ad.job_devs(getattr(j, "hbc_meta", None), getattr(j, "hbc_devs", None), bool(getattr(j, "no_premux", False)))
    except Exception:
        return []