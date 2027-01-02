# ==============================================================================
# HB CLUSTER WORKER - LINUX HEADLESS CLIENT (worker_linux.py)
# ==============================================================================

import os
import sys
import time
import errno
import socket
import requests
import subprocess
import re
import json
import threading
import shutil
import signal
import copy
import hashlib

# O1: zkušební načtení této verze před aktualizací (python worker_linux.py --selftest; nic nespouští ani nezapisuje)
SELFTEST = "--selftest" in sys.argv[1:]


def _load_app_version(fallback: str = "0.0.0") -> str:
    """Verze se čte jen ze souboru VERSION (je v obrazu). Bez něj 0.0.0 – Manager pak nabídne aktualizaci."""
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

APP_DIR = os.path.dirname(os.path.abspath(__file__))


def _resolve_worker_data_dir() -> str:
    """Připojená /data (Docker), jinak HB_WORKER_DATA_DIR / HB_DATA_DIR, jinak /data v kontejneru,
    mimo Docker `data` vedle skriptu (místní spuštění, testy)."""
    try:
        if os.path.ismount("/data"):
            return "/data"
    except Exception:
        pass
    env_d = (os.getenv("HB_WORKER_DATA_DIR") or os.getenv("HB_DATA_DIR") or "").strip()
    if env_d:
        return env_d
    if os.path.isdir("/data") or os.path.exists("/.dockerenv"):
        return "/data"
    return os.path.join(APP_DIR, "data")


def _is_custom_temp_mount() -> bool:
    # Vlastní složka Temp připojená do /temp (compose z „Přidat worker“: -v <složka>:/temp).
    try:
        return os.path.ismount("/temp")
    except Exception:
        return False


WORKER_DATA_DIR = _resolve_worker_data_dir()
os.makedirs(WORKER_DATA_DIR, exist_ok=True)
BIN_DIR = os.path.join(WORKER_DATA_DIR, "binaries")   # nástroje se spouštějí vždy celou cestou ze složky sady (PATH ne)
os.makedirs(BIN_DIR, exist_ok=True)
DEFAULT_HB_TEMP_DIR = os.path.join(WORKER_DATA_DIR, "temp")
os.makedirs(DEFAULT_HB_TEMP_DIR, exist_ok=True)
WORKER_LOG_FILE = os.path.join(WORKER_DATA_DIR, "worker.log")
LOCAL_CONFIG_FILE = os.path.join(WORKER_DATA_DIR, "config.json")
GEN_MARKER_FILE = os.path.join(BIN_DIR, ".binary_generation")
CORE_FILE_PATH = os.path.join(APP_DIR, "worker_core.py")
_log_file_lock = threading.Lock()

try:
    INITIAL_ALLOWED_CPUS = sorted(list(os.sched_getaffinity(0)))
except Exception:
    INITIAL_ALLOWED_CPUS = []


def _bootstrap_udp_discover(port: int = UDP_DISCOVERY_PORT, timeout: float = 2.5) -> str:
    sock = None
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.settimeout(timeout)
        pkt = b"HB_DISCOVER_MANAGER_V1"
        targets = {"255.255.255.255"}
        try:
            sp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sp.connect(("8.8.8.8", 80))
            lip = sp.getsockname()[0]
            sp.close()
            pts = lip.split(".")
            if len(pts) == 4:
                targets.add(f"{pts[0]}.{pts[1]}.{pts[2]}.255")
        except Exception:
            pass
        for tip in targets:
            try:
                sock.sendto(pkt, (tip, int(port)))
            except Exception:
                pass
        data, addr = sock.recvfrom(1024)
        resp = json.loads((data or b"{}").decode("utf-8", errors="ignore"))
        if isinstance(resp, dict) and resp.get("magic") == "HB_MANAGER_HERE":
            m_port = int(resp.get("port") or port)
            return f"http://{addr[0]}:{m_port}"
    except Exception:
        pass
    finally:
        if sock:
            try:
                sock.close()
            except Exception:
                pass
    return ""


def _clean_str(val: str) -> str:
    s = re.sub(r"[\u200b-\u200f\u202a-\u202e\ufeff\u00a0]+", "", str(val or "")).replace("\r", "").replace("\n", "").strip()
    while len(s) >= 2 and s[0] == s[-1] and s[0] in ('"', "'"):
        s = s[1:-1].strip()
    return s


def load_initial_worker_settings():
    cfg_d = {}
    if os.path.exists(LOCAL_CONFIG_FILE):
        try:
            with open(LOCAL_CONFIG_FILE, "r", encoding="utf-8-sig") as f:
                raw_cfg = f.read().lstrip("\ufeff").strip()
            parsed_cfg = json.loads(raw_cfg) if raw_cfg else {}
            if isinstance(parsed_cfg, dict):
                cfg_d = parsed_cfg
        except (OSError, PermissionError, ValueError):
            pass
    m_url = _clean_str(os.getenv("MANAGER_URL") or cfg_d.get("manager_url") or cfg_d.get("server_url") or "http://localhost:8383")
    if m_url.upper() == "AUTO":
        disc_u = _bootstrap_udp_discover()
        m_url = _clean_str(disc_u) if disc_u else "http://localhost:8383"
    if m_url and not re.match(r"^https?://", m_url, re.IGNORECASE):
        m_url = "http://" + m_url.lstrip("/")
    w_name = _clean_str(os.getenv("WORKER_NAME") or cfg_d.get("worker_name") or socket.gethostname()) or "linux-worker"

    env_tmp = _clean_str(os.getenv("LOCAL_TEMP_DIR") or ("/temp" if _is_custom_temp_mount() else ""))
    cfg_tmp = _clean_str(cfg_d.get("local_temp_dir") or cfg_d.get("temp_dir") or "")
    if env_tmp:
        t_dir = env_tmp
    elif cfg_tmp and cfg_tmp != "/temp":       # /temp jen jako vlastní připojená složka (viz výše)
        t_dir = cfg_tmp
    else:
        t_dir = DEFAULT_HB_TEMP_DIR

    raw_lang = str(cfg_d.get("lang") or cfg_d.get("ui_lang") or "en").strip().lower()
    u_lang = raw_lang if raw_lang in ("en", "cs") else "en"
    return m_url.rstrip("/"), w_name, t_dir, u_lang


MANAGER_URL, WORKER_NAME, LOCAL_TEMP_DIR, INITIAL_LANG = load_initial_worker_settings()
START_MANAGER_URL = MANAGER_URL       # adresa z nastavení kontejneru; za běhu ji může nahradit ta, na které Manager našel

# One worker per data folder. Two containers sharing /data would share the worker key, the config and the
# Temp folder – the start-up cleanup of the second one would delete the files of the job the first one encodes.
DATA_DIR_LOCK_FILE = ".hb_worker.lock"
DATA_DIR_LOCK_WAIT_S = 60


def acquire_data_dir_lock(data_dir: str, worker_name: str, wait_s: float = DATA_DIR_LOCK_WAIT_S, poll_s: float = 5.0):
    """Locks <data_dir>/.hb_worker.lock (flock, released by the kernel when the process ends).
    Returns the open file (keep it open) or None when the file system cannot lock (then the worker runs as before).
    Held by another worker: waits up to wait_s (e.g. a container that is just stopping), then ends the process
    with exit code 3 – Docker restarts it later and the message stays in `docker logs`."""
    import fcntl
    path = os.path.join(data_dir, DATA_DIR_LOCK_FILE)
    try:
        fh = open(path, "a+", encoding="utf-8")
    except OSError as e:
        print(f"[WARN] Data folder lock not available ({e}) – continuing without it.", flush=True)
        return None
    t_end = time.time() + max(0.0, wait_s)
    told = False
    while True:
        try:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            break
        except OSError as e:
            if e.errno not in (errno.EAGAIN, errno.EACCES, errno.EWOULDBLOCK):
                print(f"[WARN] Data folder lock not supported here ({e}) – continuing without it.", flush=True)
                return fh
            owner = {}
            try:
                with open(path, "r", encoding="utf-8") as rf:
                    owner = json.loads(rf.read() or "{}")
            except Exception:
                pass
            who = f"worker \"{owner.get('worker_name') or '?'}\", container {owner.get('host') or '?'}"
            if owner.get("since"):
                who += f", since {owner['since']}"
            if not told:
                print(f"[ERROR] The data folder {data_dir} is already used by another HB worker ({who}). "
                      f"Every worker needs its own data folder: give this container a different host folder for "
                      f"{data_dir} (e.g. /opt/hb_worker/{re.sub(r'[^a-z0-9_-]+', '-', (worker_name or 'worker').lower())}). "
                      f"Waiting {int(wait_s)} s in case the other container is just stopping...", flush=True)
                told = True
            if time.time() >= t_end:
                print(f"[ERROR] Data folder {data_dir} is still in use ({who}) – this worker does not start. "
                      f"Docker will try again later.", flush=True)
                try:
                    fh.close()
                except Exception:
                    pass
                sys.exit(3)
            time.sleep(poll_s)
    try:
        fh.seek(0)
        fh.truncate()
        fh.write(json.dumps({"worker_name": worker_name, "host": socket.gethostname(), "pid": os.getpid(),
                             "since": time.strftime("%Y-%m-%d %H:%M:%S")}))
        fh.flush()
    except Exception:
        pass
    if told:
        print(f"[INFO] Data folder {data_dir} is free now – starting.", flush=True)
    return fh


_DATA_DIR_LOCK = None if SELFTEST else acquire_data_dir_lock(WORKER_DATA_DIR, WORKER_NAME)
log_buffer = None
_config_file_lock = threading.Lock()
_bin_sync_lock = threading.Lock()
# Nástroje pro diagnostiku se zveřejní najednou a první heartbeat počká na první kontrolu nástrojů (2.15.0-dev.8):
# heartbeat běží souběžně se synchronizací při startu a viděl HandBrakeCLI a FFmpeg bez MKVToolNix a 7-Zip – Manager
# pak pár sekund po každém startu workeru ukazoval červenou „! Tools“ a „! Pre-Mux“.
_tools_pub_lock = threading.Lock()
_tools_first_sync = threading.Event()
TOOLS_FIRST_SYNC_WAIT_S = 30
_shutdown_event = threading.Event()
_updating_or_restarting = False


def is_http_relay_active() -> bool:
    if str(os.getenv("HB_HTTP_RELAY", "")).strip().lower() in ("1", "true", "yes", "on"):
        return True
    try:
        if os.path.isfile(LOCAL_CONFIG_FILE):
            with open(LOCAL_CONFIG_FILE, "r", encoding="utf-8") as f:
                cfg = json.load(f) or {}
            if cfg.get("http_relay") or cfg.get("use_http_relay"):
                return True
    except Exception:
        pass
    return False


def save_local_worker_config():
    with _config_file_lock:
        try:
            lang_v = wc.get_worker_lang() if "wc" in globals() else INITIAL_LANG
            payload = {
                "server_url": MANAGER_URL,
                "manager_url": MANAGER_URL,
                "worker_name": WORKER_NAME,
                "local_temp_dir": LOCAL_TEMP_DIR,
                "lang": lang_v,
                "ui_lang": lang_v
            }
            if is_http_relay_active():
                payload["http_relay"] = True
            tmp_p = LOCAL_CONFIG_FILE + ".tmp"
            with open(tmp_p, "w", encoding="utf-8") as f:
                json.dump(payload, f, indent=2)
                f.flush()
                try:
                    os.fsync(f.fileno())
                except Exception:
                    pass
            os.replace(tmp_p, LOCAL_CONFIG_FILE)
        except Exception:
            pass


def log(msg):
    ts = time.strftime("%Y-%m-%d %H:%M:%S")
    line = f"[{ts}] [{WORKER_NAME}] {msg}"
    print(line, flush=True)
    if log_buffer is not None:
        log_buffer.append(line)
    with _log_file_lock:
        try:
            if os.path.isfile(WORKER_LOG_FILE) and os.path.getsize(WORKER_LOG_FILE) > 5 * 1024 * 1024:
                with open(WORKER_LOG_FILE, "rb") as rf:
                    rf.seek(-2 * 1024 * 1024, os.SEEK_END)
                    tail_bytes = rf.read()
                nl_idx = tail_bytes.find(b"\n")
                if nl_idx != -1:
                    tail_bytes = tail_bytes[nl_idx + 1:]
                with open(WORKER_LOG_FILE, "wb") as wf:
                    wf.write(tail_bytes)
            with open(WORKER_LOG_FILE, "a", encoding="utf-8") as wf:
                wf.write(line + "\n")
        except Exception:
            pass


def _bootstrap_bound_manager_ok(resp) -> bool:
    """Před načtením worker_core: odpověď Manageru s jiným ID, než je v manager_binding.json, nepřijmout."""
    try:
        with open(os.path.join(WORKER_DATA_DIR, "manager_binding.json"), "r", encoding="utf-8") as f:
            bound = str((json.load(f) or {}).get("manager_id") or "")
    except Exception:
        return True
    return (not bound) or (resp.headers.get("X-HB-Manager-Id") or "") == bound


def _bootstrap_fetch_text(url: str, timeout: float = 8.0) -> str:
    r = requests.get(url, headers={"Connection": "close"}, timeout=timeout)
    if r.status_code != 200 or not _bootstrap_bound_manager_ok(r):
        return ""
    return r.content.decode("utf-8-sig").lstrip("\ufeff").replace("\r\n", "\n")


def _bootstrap_fetch_core() -> str:
    """worker_core.py z Manageru podle OTA manifestu (kontrola SHA-256). "" = nepovedlo se."""
    rm = requests.get(f"{MANAGER_URL}/api/update/manifest?target=linux", headers={"Connection": "close"}, timeout=10)
    if rm.status_code != 200 or not _bootstrap_bound_manager_ok(rm):
        return ""
    ent = next((e for e in ((rm.json() or {}).get("files") or []) if isinstance(e, dict) and e.get("name") == "worker_core.py"), None)
    if not ent:
        return ""
    r = requests.get(f"{MANAGER_URL}/api/update/file/worker_core.py", headers={"Connection": "close"}, timeout=20)
    if r.status_code != 200 or not _bootstrap_bound_manager_ok(r):
        return ""
    if hashlib.sha256(r.content).hexdigest() != str(ent.get("sha256") or "").strip().lower():
        return ""
    return r.content.decode("utf-8-sig").lstrip("\ufeff").replace("\r\n", "\n")


def ensure_worker_core_module():
    """worker_core.py je součástí obrazu. Jen když chybí nebo je poškozený, stáhne se z Manageru podle OTA
    manifestu (SHA-256)."""
    global MANAGER_URL
    os.makedirs(BIN_DIR, exist_ok=True)
    loc_p = os.path.join(APP_DIR, "locales.js")
    while True:
        if os.path.isfile(CORE_FILE_PATH):
            try:
                with open(CORE_FILE_PATH, "r", encoding="utf-8-sig") as f:
                    compile(f.read().lstrip("\ufeff").replace("\r\n", "\n"), "worker_core.py", "exec")
                if not os.path.isfile(loc_p) and not SELFTEST:
                    try:
                        l_txt = _bootstrap_fetch_text(f"{MANAGER_URL}/locales.js")
                        if len(l_txt) > 500:
                            with open(loc_p, "w", encoding="utf-8", newline="\n") as wf:
                                wf.write(l_txt)
                    except Exception:
                        pass
                return
            except Exception as e:
                if SELFTEST:
                    raise
                log(f"worker_core.py is damaged ({e}) - downloading it from Manager...")
        elif SELFTEST:
            raise RuntimeError("worker_core.py is missing")
        try:
            log(f"Downloading shared core worker_core.py from Manager ({MANAGER_URL})...")
            c_txt = _bootstrap_fetch_core()
            if len(c_txt) > 1000:
                compile(c_txt, "worker_core.py", "exec")
                tmp_c = CORE_FILE_PATH + ".tmp"
                with open(tmp_c, "w", encoding="utf-8", newline="\n") as wf:
                    wf.write(c_txt)
                os.replace(tmp_c, CORE_FILE_PATH)
                try:
                    l_txt = _bootstrap_fetch_text(f"{MANAGER_URL}/locales.js")
                    if len(l_txt) > 500:
                        with open(loc_p, "w", encoding="utf-8", newline="\n") as wf:
                            wf.write(l_txt)
                except Exception:
                    pass
                log("Module worker_core.py verified (SHA-256) and saved.")
                return
            log("Manager did not provide a valid worker_core.py yet.")
        except Exception as e:
            disc = _bootstrap_udp_discover()
            if disc and disc.rstrip("/") != MANAGER_URL:
                MANAGER_URL = disc.rstrip("/")
                log(f"UDP Discovery found Manager at new address: {MANAGER_URL}")
            else:
                log(f"Waiting for Manager ({e})...")
        time.sleep(5)


ensure_worker_core_module()
import worker_core as wc
try:
    import bd_names  # Blu-ray s názvy playlistů velkými písmeny – HandBrake čte zrcadlo disku (2.16.0-dev.4)
except ImportError:                       # obraz bez modulu (nemělo by nastat – workers/ jde do obrazu celá)
    bd_names = None


def hb_source_view(path: str, work_dir: str) -> str:
    """Cesta ke zdroji pro HandBrakeCLI: Blu-ray s nesprávnými názvy souborů přes zrcadlo ve složce úlohy."""
    return bd_names.hb_view(path, work_dir) if bd_names is not None else path

# Architektura procesoru (podpora ARM, 2.13.0): 'amd64' = x86-64, 'arm64' = 64bitový ARM.
# Nástroje dává Manager ze sady nástrojů (2.15): platforma "linux" (x86-64) nebo "linux_arm64" (ARM).
# Jiná architektura (např. 32bitový ARM) sadu nemá – takový worker nástroje nedostane a filmy nepřevádí.
WORKER_ARCH = wc.normalize_cpu_arch()
WORKER_LINUX_SET = {"amd64": "linux", "arm64": "linux_arm64"}.get(WORKER_ARCH, "")
_arch_skip_logged = False

if not SELFTEST and not wc.WORKER_LOCALES.get("en"):
    # Vlastní texty (locales.js) nejdou přečíst: vzít je z Manageru dřív, než se cokoli zapíše do logu (2.16.0-dev.24).
    # Nejde-li zrovna spojení, zkusí to po jeho obnovení sync_locales_from_manager.
    try:
        wc.use_locales_text(_bootstrap_fetch_text(f"{MANAGER_URL}/locales.js"))
    except Exception:
        pass

if not SELFTEST:
    # Vlastní klíč workeru (/data/worker_identity.json). Až PO importu worker_core (dev.27 to volal dřív → pád při startu).
    # Chyba tady nesmí nikdy zastavit worker – bez klíče worker běží dál jako dřív.
    try:
        wc.init_worker_identity(WORKER_DATA_DIR, WORKER_NAME, os.getenv("HB_JOIN_TOKEN", ""))
        wc.approval_log_fn = lambda m: log(m)
    except Exception as _e_ident:
        print(f"[WARN] Worker identity init failed: {_e_ident}", flush=True)
    # Navázání na Manager (/data/manager_binding.json). HB_MANAGER_REBIND=1 vazbu při startu zapomene.
    try:
        wc.manager_bind_log_fn = lambda m: log(m)
        wc.MGR_UPDATE.log_fn = lambda m: log(m)
        wc.manager_moved_fn = lambda old, new: log(wc.T('w_mgr_moved', old, new))     # proxy před Managerem (http → https)
        _rebind = str(os.getenv("HB_MANAGER_REBIND", "")).strip().lower() in ("1", "true", "yes", "on")
        if wc.init_manager_binding(WORKER_DATA_DIR, rebind=_rebind):
            log(wc.T('w_mgr_bind_loaded', wc.bound_manager_id()))
        elif _rebind:
            log(wc.T('w_mgr_bind_rebind_env'))
    except Exception as _e_bind:
        print(f"[WARN] Manager binding init failed: {_e_bind}", flush=True)
    # Složka Temp: důkladně se uklízí jen složka se značkou HB; vlastní /temp s cizími soubory → podsložka HB_Temp.
    try:
        _tmp_ready = wc.prepare_worker_temp_dir(LOCAL_TEMP_DIR, (DEFAULT_HB_TEMP_DIR,), log_fn=lambda m: log(m))
        if _tmp_ready:
            LOCAL_TEMP_DIR = _tmp_ready
    except Exception as _e_tmp:
        print(f"[WARN] Temp folder check failed: {_e_tmp}", flush=True)
try:
    import docker_selfupdate as dsu
except Exception:  # běh mimo oficiální Docker obraz bez sdíleného modulu
    dsu = None
if dsu and not SELFTEST:
    try:
        os.remove(dsu.WORKER_READY_FILE)   # O1: značku „naběhl jsem“ zapíše až tento běh
    except OSError:
        pass

GHCR_WORKER_REPO = "ghcr.io/maseklab/hb-worker"


def get_own_channel() -> str:
    """Kanál (:latest / :dev), ze kterého kontejner běží – 1× za hodinu z docker inspect. Kanál se sám
    nikdy nepřepíná (O4); když se liší od Manageru, ukáže to karta workeru."""
    now = time.time()
    if _own_channel_cache["ts"] and now - _own_channel_cache["ts"] < (3600 if _own_channel_cache["value"] else 300):
        return _own_channel_cache["value"]
    env_c = os.getenv("HB_UPDATE_CHANNEL", "").strip().lower()
    ch = env_c if (dsu and env_c in dsu.KNOWN_CHANNELS) else ""
    if not ch and dsu and dsu.docker_sock_available():
        try:
            info = dsu.inspect_own_container(user_agent=f"HB-Cluster-Worker/{CURRENT_VERSION}")
            if info:
                ch = dsu.normalize_channel(dsu.split_image_ref((info.get("Config") or {}).get("Image") or "")[1])
        except Exception:
            ch = ""
    _own_channel_cache.update(value=ch, ts=now)
    return ch   # "" = nejde zjistit (bez docker.sock) – karta workeru pak kanál neporovnává


def get_worker_image() -> str:
    """Obraz workeru ve STEJNÉM kanálu (:latest / :dev), ze kterého tento kontejner běží."""
    env_img = os.getenv("HB_WORKER_IMAGE", "").strip()
    if env_img:
        return env_img
    if dsu:
        try:
            return dsu.channel_image_ref(GHCR_WORKER_REPO, get_own_channel() or "latest")
        except Exception:
            pass
    return GHCR_WORKER_REPO + ":latest"

wc.set_worker_lang(INITIAL_LANG)
log_buffer = wc.WorkerLogBuffer(maxlen=250)
if not SELFTEST:
    wc.sync_locales_from_manager(MANAGER_URL, log)
    save_local_worker_config()


def sync_worker_lang(lang_code: str):
    if not lang_code or lang_code not in ("en", "cs"):
        return
    prev = wc.get_worker_lang()
    if prev != lang_code:
        wc.set_worker_lang(lang_code)
        save_local_worker_config()


def try_auto_discover_manager() -> bool:
    global MANAGER_URL
    disc_url, resp = wc.discover_manager_udp(prefer_bound=True)
    if disc_url:
        clean_u = disc_url.rstrip("/")
        bound_id = wc.bound_manager_id()
        resp_mid = str((resp or {}).get("manager_id") or "").strip()
        if bound_id and resp_mid and resp_mid != bound_id:
            log(f"[UDP-DISCOVERY] Ignored foreign Manager at {clean_u} (id={resp_mid[:10]}...)")
            return False
        if resp and resp.get("_all_managers"):
            log(f"[UDP-DISCOVERY] Multiple Managers detected on LAN: {', '.join(resp['_all_managers'])} (selected {clean_u})")
        if resp and resp.get("ui_lang"):
            sync_worker_lang(resp.get("ui_lang"))
        if clean_u != MANAGER_URL:
            # Novou adresu jen když na ní Manager opravdu odpovídá (2.16.0-dev.15, jako Windows worker): odpověď UDP
            # nese port 8383 – při jiném mapování portu, nebo když Manager jen chvíli neodpovídal (aktualizace, zátěž),
            # by si worker uložil adresu, na které Manager není, a už by se k němu nevrátil
            try:
                r_chk = api_request("GET", f"{clean_u}/api/update/version", timeout=3)
                if r_chk.status_code != 200:
                    return False
            except Exception:
                return False
            MANAGER_URL = clean_u
            save_local_worker_config()
            log(wc.T('w_udp_discovery_found_manager', MANAGER_URL))
        return True
    if isinstance(resp, dict) and resp.get("_foreign_managers"):
        log(f"[UDP-DISCOVERY] Only foreign Manager(s) responded ({', '.join(resp['_foreign_managers'])}) – keeping bound URL {MANAGER_URL}")
    return False


def look_for_manager():
    """Manager neodpovídá: nejvýš jednou za minutu ho zkusí najít v síti (UDP), a když tam není (worker jinde než Manager),
    pod stejným jménem za reverse proxy – https místo portu 8383 (2.16.0-dev.20)."""
    global MANAGER_URL, last_udp_discovery_ts
    if wc.MGR_UPDATE.active() or time.time() - last_udp_discovery_ts <= 60.0:
        return                       # Manager se jen aktualizuje – za chvíli je zpátky na téže adrese
    last_udp_discovery_ts = time.time()
    cur = MANAGER_URL
    if not try_auto_discover_manager() and not wc.other_manager_answers():
        real = wc.find_manager_url(cur, (START_MANAGER_URL,))
        if real and real != cur:
            MANAGER_URL = real
            save_local_worker_config()
            log(wc.T('w_mgr_url_other', cur, real))
    if MANAGER_URL != cur:
        wc.note_manager_url_change(cur, MANAGER_URL)


def get_linux_inputs_dir() -> str:
    return wc.sanitize_path(os.getenv("INPUTS_DIR")) or "/inputs"


def get_linux_outputs_dir() -> str:
    return wc.sanitize_path(os.getenv("OUTPUTS_DIR")) or "/outputs"


def shares_set() -> tuple:
    """(Inputs, Outputs) – má worker složku zadanou (připojený svazek nebo vlastní cesta)? Nezadaná jde přes Manager."""
    return (wc.linux_share_set(get_linux_inputs_dir(), os.getenv("INPUTS_DIR", "")),
            wc.linux_share_set(get_linux_outputs_dir(), os.getenv("OUTPUTS_DIR", "")))


def outputs_direct() -> bool:
    """Může worker výsledek zapsat sám? Bez připojeného svazku je /outputs jen prázdná složka uvnitř kontejneru – film by
    v ní s další aktualizací zmizel, proto ho tam worker nikdy neuloží a pošle ho přes Manager. Stejně tak ne do složky,
    ve které Manager výsledky nevidí (na hostiteli není připojený NAS, /outputs je prázdná složka jeho disku)."""
    out_r = get_linux_outputs_dir()
    if handshake_status.get("verified") and not handshake_status.get("outputs_ok"):
        return False
    return shares_set()[1] and os.path.exists(out_r) and os.access(out_r, os.W_OK)


SHARES = wc.ShareWatch()             # zadané složky, které worker nevidí → po chvíli přes Manager (2.16.0-dev.21)


def storage_ready() -> bool:
    """Může worker dostávat úlohy (složky ověřené, zastoupené Managerem, nebo ručně zapnutý HTTP relay)?"""
    return is_http_relay_active() or wc.storage_ready(handshake_status, *shares_set(), watch=SHARES)


def share_diag() -> dict:
    """Složky pro Manager (karta workeru, Monitoring): vidí je worker přímo? sto_lost = zadané, které teď zastupuje Manager."""
    in_set, _ = shares_set()
    if handshake_status.get("verified"):
        in_ok, out_ok = bool(handshake_status.get("inputs_ok")), bool(handshake_status.get("outputs_ok"))
    else:
        in_ok, out_ok = in_set and os.path.exists(get_linux_inputs_dir()), outputs_direct()     # prázdné /inputs z obrazu nic neznamená
    return {"inputs_ok": in_ok, "outputs_ok": out_ok, "nas_dl_ok": in_ok, "nas_out_ok": out_ok, "sto_lost": SHARES.sides()}


def note_share_switch():
    """Přechod na přenos přes Manager a zpět: řádek do logu a hned i karta workeru na Manageru."""
    sw = SHARES.switched()
    if sw is None:
        return
    log(wc.share_switch_text(sw, get_linux_inputs_dir(), get_linux_outputs_dir()))
    cached_diagnostics.update(share_diag())


CUSTOM_HB_PATH = os.path.join(BIN_DIR, "HandBrakeCLI")   # jen výchozí hodnota, dokud worker nemá sadu (diagnostika „CHYBÍ“)

# Značky a ploché nástroje starších verzí přímo v BIN_DIR – při startu je TOOLS.load() převezme do složky sady
MARKER_HB_MANAGER = os.path.join(BIN_DIR, ".hbcli_from_manager")
MARKER_FFMPEG_MANAGER = os.path.join(BIN_DIR, ".ffmpeg_from_manager")
MARKER_FFPROBE_MANAGER = os.path.join(BIN_DIR, ".ffprobe_from_manager")
MARKER_MKVPROPEDIT_MANAGER = os.path.join(BIN_DIR, ".mkvpropedit_from_manager")
MARKER_MKVMERGE_MANAGER = os.path.join(BIN_DIR, ".mkvmerge_from_manager")
MARKER_7Z_MANAGER = os.path.join(BIN_DIR, ".7z_from_manager")

# Nástroje jsou jen ze sady od Manageru (2.15) – obraz workeru vlastní HandBrakeCLI, FFmpeg ani MKVToolNix nemá.
# Dokud je worker nemá, Manager mu nedá žádný film (worker_waits_for_tools).
HANDBRAKE_CLI = CUSTOM_HB_PATH
FFMPEG_CLI = None
FFPROBE_CLI = None
MKVPROPEDIT_CLI = None
MKVMERGE_CLI = None
SEVENZIP_CLI = None

HB_BINARY_SOURCE = "MISSING!"
FFMPEG_BINARY_SOURCE = "MISSING!"

# Každá sada nástrojů od Manageru ve vlastní složce BIN_DIR/<sada>_<otisk>_g<generace> (2.15.0-dev.7): novou si worker
# stáhne hned, i během převodů; běžící převody dál používají nástroje, se kterými začaly (TOOLS.acquire / job_paths).
TOOL_FILES = {"hbcli": "HandBrakeCLI", "ffmpeg": "ffmpeg", "ffprobe": "ffprobe", "mkvpropedit": "mkvpropedit",
              "mkvmerge": "mkvmerge", "7z": "7zz"}
TOOLS = wc.ToolStore(
    BIN_DIR, TOOL_FILES, lambda tk, dst: _download_tool(tk, dst), log_fn=lambda m: log(m), gen_marker=GEN_MARKER_FILE,
    legacy_markers=(MARKER_HB_MANAGER, MARKER_FFMPEG_MANAGER, MARKER_FFPROBE_MANAGER, MARKER_MKVPROPEDIT_MANAGER,
                    MARKER_MKVMERGE_MANAGER, MARKER_7Z_MANAGER))


def _tool_globals() -> dict:
    """Aktuální nástroje pro nové převody (záloha, dokud worker cesty nezveřejnil v TOOLS)."""
    return {"hbcli": HANDBRAKE_CLI, "ffmpeg": FFMPEG_CLI, "ffprobe": FFPROBE_CLI, "mkvpropedit": MKVPROPEDIT_CLI,
            "mkvmerge": MKVMERGE_CLI, "7z": SEVENZIP_CLI}


_bin_probe_cache = {}
active_jobs = {}
held_jobs = {}
jobs_lock = threading.Lock()
held_lock = threading.Lock()
handshake_lock = threading.Lock()
uploading_held_job_id = None
update_blocked_until = 0.0
update_block_reason = ""
# O4: neúspěšné pokusy o aktualizaci (1. → krátká pauza, 2. stejné verze → 6 h; „Aktualizovat teď“ vynuluje)
update_retry_state = {}
update_attempt_clear_at = 0.0
_own_channel_cache = {"value": "", "ts": 0.0}
# Hlídání spojení s Dockerem (docker.sock). Po restartu / aktualizaci Dockeru se zapnutým live-restore
# kontejner dál drží starý, mrtvý socket -> nejde se aktualizovat. Worker to pozná a až nic nedělá,
# ukončí se; Docker ho podle restart policy hned spustí znovu s funkčním socketem.
docker_sock_state = {"ever_ok": False, "restart_policy": "", "fail_since": 0.0, "last_check": 0.0, "last_note": 0.0}
DOCKER_SOCK_STALE_AFTER_S = 180

is_running = True
force_update_check = True
current_power_mode = "AUTO"
current_custom_cores = []
cached_diagnostics = {}
gpu_probe = None   # test grafiky (2.14), vytvoří se při startu (wc.GpuProbe)
gpu_load = None    # vytížení grafiky (2.14), wc.GpuLoadMonitor
handshake_status = {"inputs_ok": False, "outputs_ok": False, "verified": False}
last_logged_handshake_tuple = None
manager_reachable = True
last_udp_discovery_ts = 0.0
telemetry_state = {"last_sys_total": 0, "last_sys_idle": 0, "last_proc_ticks": {}, "stats": {}}


def get_held_job_ids() -> list:
    with held_lock:
        ids = set(held_jobs.keys())
    if uploading_held_job_id is not None:
        ids.add(uploading_held_job_id)
    return sorted(ids)


def discard_held_jobs_by_ids(cleanup_ids, handed=None):
    if not cleanup_ids:
        return
    cset = set()
    for x in cleanup_ids:
        try:
            cset.add(int(x))
        except (TypeError, ValueError):
            continue
    if not cset:
        return
    removed = []
    with held_lock:
        for jid in list(cset):
            if jid == uploading_held_job_id:
                continue
            meta = held_jobs.pop(jid, None)
            if meta is not None:
                removed.append((jid, meta.get("job_temp_dir") or os.path.join(LOCAL_TEMP_DIR, f"job_{jid}")))
            else:
                j_tmp = os.path.join(LOCAL_TEMP_DIR, f"job_{jid}")
                if os.path.isdir(j_tmp):
                    removed.append((jid, j_tmp))
    for jid, j_tmp in removed:
        with jobs_lock:
            if jid in active_jobs:
                continue
        if str(jid) in (handed or {}):                 # film převzal jiný worker (2.20.0-dev.8)
            log(wc.T('w_hand_out_done', jid, handed[str(jid)]))
        shutil.rmtree(j_tmp, ignore_errors=True)


def api_request(method, url, **kwargs):
    # Sdílená requests.Session s výchozím timeoutem (viz worker_core.http_request).
    return wc.http_request(method, url, **kwargs)


def handle_sigterm(*args):
    # Signal handler nesmí brát zámky ani dělat HTTP/disk I/O (hrozil deadlock při přerušení hlavního vlákna).
    global is_running, _shutdown_ts
    is_running = False
    _shutdown_ts = _shutdown_ts or time.time()
    _shutdown_event.set()


_shutdown_ts = 0.0
_shutdown_lock = threading.Lock()
_shutdown_begun = False


def perform_graceful_shutdown():
    """Čisté ukončení po SIGTERM/SIGINT – jen jednou; druhé volání počká, až první doběhne."""
    global _shutdown_begun
    with _shutdown_lock:
        if not _shutdown_begun:
            _shutdown_begun = True
            _graceful_shutdown()


def shutdown_guard():
    """Docker dává kontejneru na ukončení 10 s, hlavní vlákno ale může zrovna desítky sekund čekat na odpověď Manageru
    (přetížený nebo zamrzlý NAS). Když se do sekundy po SIGTERM nedostane ke slovu, ukončí worker tohle vlákno – ať se
    worker stihne odhlásit a uklidit po sobě (2.16.0-dev.19)."""
    _shutdown_event.wait()
    t_end = time.time() + 1.0
    while time.time() < t_end and not _shutdown_begun:
        time.sleep(0.05)
    if not _shutdown_begun:
        perform_graceful_shutdown()
        sys.stdout.flush()
        os._exit(0)


def _graceful_shutdown():
    """Odhlásí worker u Manageru, zabije podprocesy, počká na úklid .tmp a odešle zbylé řádky logu."""
    try:
        log(wc.T('w_received_sigterm_sigint_signal'))
    except Exception:
        pass
    t_dead = (_shutdown_ts or time.time()) + 8.0         # Docker čeká 10 s od signálu, pak proces zabije
    answers = True
    if not _updating_or_restarting:
        # 2.16.0-dev.19: rozdělané převody jdou hned zpět do fronty (bez čekání na vypršení a bez započtení pokusu).
        # Vlastní aktualizace se nehlásí – worker při ní nic nepřevádí a hned se vrátí.
        lines = log_buffer.drain(50) if log_buffer else []
        answers = wc.report_leaving(MANAGER_URL, WORKER_NAME, "stop", LOCAL_TEMP_DIR, lines, budget_s=2.5)
        if not answers and log_buffer:
            log_buffer.requeue(lines)
    if svc_runner is not None:
        svc_runner.stop()                    # běžící servisní sken se ukončí (Manager úlohu vrátí)
    with jobs_lock:
        snap = list(active_jobs.values())
    for jd in snap:
        jd["cancelled"] = True
    # všechny najednou se společným limitem – dřív po jedné, každá až 2 s (2.18.0-dev.4)
    wc.kill_process_trees([jd.get("process") for jd in snap], wait_s=2.5)
    if wc.tool_procs is not None:
        wc.tool_procs.shut_down(1.0)
    # Krátce vyčkat (max 5 s), aby vlákna úloh a uploadu doběhla do finally: a smazala částečné .tmp soubory
    t_wait = min(time.time() + 5.0, max(time.time() + 1.0, t_dead))
    t_svc = time.time() + 1.5                # sken HandBrake se ukončí do půl vteřiny a stihne po sobě smazat složku v /tmp
    while time.time() < t_wait:
        with jobs_lock:
            has_act = len(active_jobs) > 0
        with held_lock:
            has_up = uploading_held_job_id is not None
        has_svc = svc_runner is not None and svc_runner.current is not None and time.time() < t_svc
        if not has_act and not has_up and not has_svc:
            break
        time.sleep(0.2)
    try:
        wc.flush_held_jobs_metadata(held_jobs, held_lock, LOCAL_TEMP_DIR)
    except Exception:
        pass
    try:
        final_logs = log_buffer.drain(50) if log_buffer and answers else []      # Manager, který mlčí, by konec jen zdržel
        if final_logs:
            wc.http_request(
                "POST", f"{MANAGER_URL}/api/workers/ping",
                json={"worker_name": WORKER_NAME, "version": CURRENT_VERSION, "log_lines": final_logs},
                timeout=2, retries=1
            )
    except Exception:
        pass


signal.signal(signal.SIGTERM, handle_sigterm)
signal.signal(signal.SIGINT, handle_sigterm)


def perform_storage_handshake(force_log=False):
    global handshake_status, last_logged_handshake_tuple
    if not handshake_lock.acquire(blocking=False):
        return handshake_status.get("inputs_ok") and handshake_status.get("outputs_ok")
    try:
        in_d = get_linux_inputs_dir()
        out_d = get_linux_outputs_dir()
        in_set, out_set = shares_set()
        relay = is_http_relay_active()
        if not in_set and not out_set:
            # Bez sdílených složek není co ověřovat (a Manager by kvůli tomu pořád dokola zapisoval do Outputs)
            handshake_status = {"inputs_ok": False, "outputs_ok": False, "verified": True}
            SHARES.reset()
            if force_log or last_logged_handshake_tuple != "relay":
                last_logged_handshake_tuple = "relay"
                log(wc.T('w_sto_all_relay'))
            return True
        r_init = api_request("POST", f"{MANAGER_URL}/api/workers/handshake", json={"worker_name": WORKER_NAME, "phase": "init"}, timeout=8)
        if r_init.status_code != 200:
            return False
        id_d = r_init.json()
        tok = id_d.get("token", "")
        m_out = id_d.get("mgr_out_probe_filename", "")
        w_out = id_d.get("wrk_out_probe_filename", "")

        saw_out = False
        if m_out and out_set and os.path.isdir(out_d):
            # S11 (2.16.0-dev.16): až 12 s, když Outputs dosud fungovalo – NFS / SMB si obsah síťové složky chvíli
            # pamatuje (dřív ~1 s → „HTTP RELAY“); při relay krátce (ověření se opakuje)
            saw_out = wc.wait_probe_token(os.path.join(out_d, m_out), tok, wc.storage_probe_wait_s(handshake_status))

        if w_out and out_set and os.path.isdir(out_d):
            try:
                with open(os.path.join(out_d, w_out), "w", encoding="utf-8") as f:
                    f.write(tok)
            except Exception:
                pass

        saw_in = wc.inputs_match_manager(in_d, id_d)    # jména + velikosti vzorku souborů (Manager do Inputs nic nepíše)

        r_ver = api_request(
            "POST", f"{MANAGER_URL}/api/workers/handshake",
            json={"worker_name": WORKER_NAME, "phase": "verify", "token": tok, "worker_saw_mgr_in": saw_in, "worker_saw_mgr_out": saw_out},
            timeout=8
        )
        if r_ver.status_code == 200:
            vd = r_ver.json()
            in_ok = bool(vd.get("inputs_ok"))
            out_ok = bool(vd.get("outputs_ok"))
            handshake_status = {"inputs_ok": in_ok, "outputs_ok": out_ok, "verified": True}
            SHARES.note((in_ok, out_ok), (in_set, out_set), (id_d.get("sample_inputs_files") != [], bool(m_out)))
            tup = (in_ok, out_ok, in_set, out_set)
            if force_log or tup != last_logged_handshake_tuple:
                last_logged_handshake_tuple = tup
                log(wc.T('w_storage_handshake_manager_inputs', wc.storage_side_text(in_ok, in_set, relay),
                         wc.storage_side_text(out_ok, out_set, relay, 'R/W OK')))
            note_share_switch()
            return in_ok and out_ok
    except Exception:
        handshake_status = {"inputs_ok": False, "outputs_ok": False, "verified": False}
    finally:
        handshake_lock.release()
    return False


def recheck_shares():
    """Těsně před úlohou a před uložením filmu: nezmizela složka? A vidí už worker tu, kterou zatím zastupuje Manager?"""
    if SHARES.recheck_due() or wc.shares_gone(handshake_status, get_linux_inputs_dir(), get_linux_outputs_dir()):
        perform_storage_handshake(force_log=False)
    note_share_switch()


def resolve_worker_source_path(raw_path: str, verified_rel_source: str = "") -> str:
    in_r = get_linux_inputs_dir()
    if verified_rel_source and os.path.isdir(in_r):
        c_p = os.path.normpath(os.path.join(in_r, verified_rel_source.lstrip("\\/")))
        if os.path.exists(c_p):
            return c_p
    if raw_path and os.path.exists(raw_path):
        return os.path.normpath(raw_path)
    norm = str(raw_path or "").replace("\\", "/").strip("/")
    pts = [p for p in norm.split("/") if p and not p.endswith(":")]
    if os.path.isdir(in_r):
        for i in range(len(pts)):
            rc = "/".join(pts[i:])
            fc = os.path.normpath(os.path.join(in_r, rc))
            if os.path.exists(fc):
                return fc
    fb_rel = verified_rel_source or ("/".join(pts[1:]) if len(pts) > 1 else (pts[0] if pts else ""))
    return os.path.normpath(os.path.join(in_r, fb_rel.lstrip("\\/")))


def _get_bin_cache_key(bin_path: str):
    if not bin_path:
        return None
    rp = bin_path if os.path.isabs(bin_path) else (shutil.which(bin_path) or bin_path)
    if os.path.isfile(rp):
        try:
            st = os.stat(rp)
            return (rp, st.st_mtime, st.st_size)
        except Exception:
            return None
    return None


def test_hb_binary(bin_path):
    if not bin_path:
        return False, ""
    ck = _get_bin_cache_key(bin_path)
    if ck and ck in _bin_probe_cache:
        return _bin_probe_cache[ck]
    try:
        res = wc.run_tool([bin_path, "--version"], capture_output=True, text=True, timeout=15)
        out = (res.stdout or "") + "\n" + (res.stderr or "")
        m = re.search(r"HandBrake\s+(\d+\.[\d\.]+)", out)
        # Samotné slovo „HandBrake“ nestačí – je i v cestě souboru, kterou vypíše chyba zavaděče knihoven (review 2.13.0)
        if res.returncode == 0 or m:
            ver = (m.group(1) if m else "OK")
            if ck:
                _bin_probe_cache[ck] = (True, ver)
            return True, ver
    except Exception:
        pass
    if ck:
        for old_k, old_v in _bin_probe_cache.items():
            if old_k[0] == ck[0] and old_v[0]:
                return old_v
    return False, ""


def _normalize_ffmpeg_version(raw_ver: str) -> str:
    s = str(raw_ver or "").strip().lstrip("v")
    if not s:
        return ""
    if s.startswith("N-") or s.lower().startswith(("master", "git-", "autobuild")):
        return s[:14]
    m_st = re.match(r"^n?(\d+\.\d+)(?:\.\d+)?(?:[-+].*)?$", s, re.IGNORECASE)
    return m_st.group(1) if m_st else s[:14]


def test_ff_binary(bin_path):
    if not bin_path:
        return False, ""
    ck = _get_bin_cache_key(bin_path)
    if ck and ck in _bin_probe_cache:
        return _bin_probe_cache[ck]
    for flg in ("-version", "--version", "i"):
        try:
            res = wc.run_tool([bin_path, flg], capture_output=True, text=True, timeout=12)
            out = (res.stdout or "") + "\n" + (res.stderr or "")
            low = out.lower()
            if res.returncode == 0 and any(k in low for k in ("version", "mkvpropedit", "mkvmerge", "7-zip")):
                m_mkv = re.search(r"v(\d+\.\d+(?:\.\d+)?)", out)
                if ("mkvmerge" in low or "mkvpropedit" in low) and m_mkv:
                    ver = m_mkv.group(1)
                    if ck:
                        _bin_probe_cache[ck] = (True, ver)
                    return True, ver
                m_7z = re.search(r"7-zip\s+(?:[\(\[][^\)\]]+[\)\]]\s+)?(\d+\.\d+)", out, re.IGNORECASE)
                if "7-zip" in low and m_7z:
                    ver = m_7z.group(1)
                    if ck:
                        _bin_probe_cache[ck] = (True, ver)
                    return True, ver
                m_v = re.search(r"version\s+([^\s]+)", out, re.IGNORECASE)
                ver = _normalize_ffmpeg_version(m_v.group(1)) if (m_v and ("ffmpeg" in low or "ffprobe" in low)) else (m_v.group(1)[:14] if m_v else "OK")
                if ck:
                    _bin_probe_cache[ck] = (True, ver)
                return True, ver
        except Exception:
            pass
    if ck:
        for old_k, old_v in _bin_probe_cache.items():
            if old_k[0] == ck[0] and old_v[0]:
                return old_v
    return False, ""


def _download_tool(tool_key: str, dst: str):
    """Jeden nástroj sady od Manageru (pro TOOLS.sync)."""
    r = api_request("GET", f"{MANAGER_URL}/api/update/binaries/{WORKER_LINUX_SET}/{tool_key}", timeout=120, stream=True)
    # po kouscích rovnou na disk: HandBrakeCLI bez komprese má kolem 80 MB a celý by ležel v paměti (2.18.0-dev.4)
    n = 0
    try:
        if r.status_code == 200:
            with open(dst, "wb") as f:
                for part in r.iter_content(1024 * 1024):
                    f.write(part)
                    n += len(part)
    finally:
        r.close()
    if r.status_code != 200 or n <= 10000:
        raise RuntimeError(f"HTTP {r.status_code}, {n} B")


def sync_and_resolve_hb_binary():
    """Nástroje jen ze sady od Manageru (2.15). Nová sada (nebo nová generace po „Stáhnout znovu“) se stáhne do nové
    složky hned, i když worker převádí – běžící převody dál používají svou složku. Tady se ověří nástroje aktuální
    složky (spuštěním) a zveřejní se pro nové převody, diagnostiku a bránu Manageru (MD5)."""
    global HANDBRAKE_CLI, FFMPEG_CLI, FFPROBE_CLI, MKVPROPEDIT_CLI, MKVMERGE_CLI, SEVENZIP_CLI, HB_BINARY_SOURCE, FFMPEG_BINARY_SOURCE, _arch_skip_logged
    with _bin_sync_lock:
        TOOLS.load()
        try:
            r_info = api_request("GET", f"{MANAGER_URL}/api/update/hbcli/info", timeout=5)
            if r_info.status_code == 200:
                inf = r_info.json()
                if inf.get("ui_lang"):
                    sync_worker_lang(inf.get("ui_lang"))
                # Sada podle architektury: "linux" (x86-64) / "linux_arm64" (ARM)
                if WORKER_LINUX_SET:
                    TOOLS.sync((inf.get("binaries") or {}).get(WORKER_LINUX_SET) or {}, inf.get("binary_generation"))
                elif not _arch_skip_logged:
                    _arch_skip_logged = True
                    log(wc.T('w_arch_central_tools_skipped', WORKER_ARCH))
        except Exception:
            pass

        try:
            cp = TOOLS.current_paths()
            for p in cp.values():
                try:
                    if not os.access(p, os.X_OK):
                        os.chmod(p, 0o755)
                except OSError:
                    pass
            hb = cp.get("hbcli")
            ok_hb = bool(hb) and test_hb_binary(hb)[0]
            ff = cp.get("ffmpeg")
            ok_ff = bool(ff) and test_ff_binary(ff)[0]

            def _tool_ok(k):
                p = cp.get(k)
                return p if (p and test_ff_binary(p)[0]) else None

            fp, mp, mm, sz = _tool_ok("ffprobe"), _tool_ok("mkvpropedit"), _tool_ok("mkvmerge"), _tool_ok("7z")
            with _tools_pub_lock:   # všechny nástroje najednou (diagnostika v heartbeatu běží souběžně)
                HANDBRAKE_CLI = hb or CUSTOM_HB_PATH
                HB_BINARY_SOURCE = "Manager (bin/)" if ok_hb else "MISSING!"
                FFMPEG_CLI = ff if ok_ff else None
                FFMPEG_BINARY_SOURCE = "Manager (bin/)" if ok_ff else "MISSING!"
                FFPROBE_CLI, MKVPROPEDIT_CLI, MKVMERGE_CLI, SEVENZIP_CLI = fp, mp, mm, sz
            TOOLS.publish(_tool_globals())
            return HANDBRAKE_CLI
        finally:
            _tools_first_sync.set()


def extract_x265_version(hb_path):
    if not hb_path or not os.path.exists(hb_path):
        return "N/A"
    ck = ("x265",) + (_get_bin_cache_key(hb_path) or (hb_path,))
    if ck in _bin_probe_cache:
        return _bin_probe_cache[ck]
    ver = wc.extract_x265_version(hb_path) or "?"      # z binárky, jinak podle verze HandBrake (2.17.0-dev.3; dřív „4.1“)
    _bin_probe_cache[ck] = ver
    return ver


def _read_cgroup_cpu_quota_cores():
    """Přečte Docker/cgroup CPU limit (--cpus / cpu.max / cpu.cfs_quota_us), pokud je nastaven."""
    try:
        # cgroup v2
        if os.path.isfile("/sys/fs/cgroup/cpu.max"):
            with open("/sys/fs/cgroup/cpu.max", "r", encoding="utf-8") as f:
                parts = (f.read() or "").strip().split()
            if len(parts) >= 2 and parts[0] != "max":
                q, per = int(parts[0]), int(parts[1])
                if q > 0 and per > 0:
                    return max(1, int(round(q / float(per))))
    except Exception:
        pass
    try:
        # cgroup v1
        qf, pf = "/sys/fs/cgroup/cpu/cpu.cfs_quota_us", "/sys/fs/cgroup/cpu/cpu.cfs_period_us"
        if os.path.isfile(qf) and os.path.isfile(pf):
            q = int(open(qf, "r", encoding="utf-8").read().strip())
            per = int(open(pf, "r", encoding="utf-8").read().strip())
            if q > 0 and per > 0:
                return max(1, int(round(q / float(per))))
    except Exception:
        pass
    return 0


def get_effective_cpu_cores():
    aff_n = len(INITIAL_ALLOWED_CPUS) if INITIAL_ALLOWED_CPUS else (os.cpu_count() or 1)
    cg_n = _read_cgroup_cpu_quota_cores()
    if cg_n > 0:
        return max(1, min(aff_n, cg_n))
    return max(1, aff_n)


# ARM procesory v /proc/cpuinfo nemají „model name“ – jen kód výrobce a typu jádra (CPU implementer / CPU part).
# Překlad nejběžnějších (stejně jako lscpu); neznámé jádro = „ARM 0x…“. (Podpora ARM, 2.13.0)
_ARM_CPU_PARTS = {
    0x41: ("", {0xd03: "Cortex-A53", 0xd04: "Cortex-A35", 0xd05: "Cortex-A55", 0xd07: "Cortex-A57",
                0xd08: "Cortex-A72", 0xd09: "Cortex-A73", 0xd0a: "Cortex-A75", 0xd0b: "Cortex-A76",
                0xd0c: "Neoverse-N1", 0xd0d: "Cortex-A77", 0xd0e: "Cortex-A76AE", 0xd40: "Neoverse-V1",
                0xd41: "Cortex-A78", 0xd42: "Cortex-A78AE", 0xd44: "Cortex-X1", 0xd46: "Cortex-A510",
                0xd47: "Cortex-A710", 0xd48: "Cortex-X2", 0xd49: "Neoverse-N2", 0xd4a: "Neoverse-E1",
                0xd4b: "Cortex-A78C", 0xd4d: "Cortex-A715", 0xd4e: "Cortex-X3", 0xd4f: "Neoverse-V2",
                0xd80: "Cortex-A520", 0xd81: "Cortex-A720", 0xd82: "Cortex-X4", 0xd84: "Neoverse-V3",
                0xd85: "Cortex-X925", 0xd87: "Cortex-A725", 0xd8e: "Neoverse-N3"}),
    0xc0: ("Ampere ", {0xac3: "AmpereOne", 0xac4: "AmpereOne A"}),
    0x48: ("HiSilicon ", {0xd01: "TaiShan-v110", 0xd02: "TaiShan-v120"}),
    0x51: ("Qualcomm ", {0x001: "Oryon", 0x800: "Kryo-2XX-Gold", 0x801: "Kryo-2XX-Silver",
                         0x802: "Kryo-3XX-Gold", 0x803: "Kryo-3XX-Silver", 0x804: "Kryo-4XX-Gold", 0x805: "Kryo-4XX-Silver"}),
    0x61: ("Apple ", {}),
    0x46: ("Fujitsu ", {0x001: "A64FX"}),
    0x6d: ("Microsoft ", {0xd49: "Azure-Cobalt-100"}),
}


def _arm_cpu_model_from_cpuinfo(txt: str) -> str:
    """'4× Cortex-A76' nebo 'Raspberry Pi 5 Model B Rev 1.0 (4× Cortex-A76)'; big.LITTLE '4× Cortex-A76 + 4× Cortex-A55'."""
    board = ""
    cores = []          # (implementer, part) pro každé jádro
    impl = None
    for ln in txt.splitlines():
        if ":" not in ln:
            continue
        k, v = (x.strip() for x in ln.split(":", 1))
        kl = k.lower()
        try:
            if kl == "cpu implementer":
                impl = int(v, 16)
            elif kl == "cpu part" and impl is not None:
                cores.append((impl, int(v, 16)))
                impl = None
        except ValueError:
            pass
        if kl == "model" and v and not v.isdigit():
            board = v
    if not board:
        for dt in ("/proc/device-tree/model", "/sys/firmware/devicetree/base/model"):
            try:
                with open(dt, "rb") as f:
                    board = f.read().decode("utf-8", "replace").strip("\x00 \n")
                if board:
                    break
            except Exception:
                pass
    counts = {}
    for im, pt in cores:
        pref, parts = _ARM_CPU_PARTS.get(im, ("", {}))
        name = parts.get(pt)
        if not name:
            name = f"{pref}ARM 0x{pt:03x}"
        elif pref and not name.startswith(pref.strip()):
            name = pref + name
        counts[name] = counts.get(name, 0) + 1
    cpu = " + ".join(f"{n}× {nm}" for nm, n in sorted(counts.items(), key=lambda x: -x[1]))
    if board and cpu:
        return f"{board} ({cpu})"
    return board or cpu


def get_cpu_model_name():
    txt = ""
    try:
        with open("/proc/cpuinfo", "r", encoding="utf-8", errors="replace") as f:
            txt = f.read()
    except Exception:
        pass
    for ln in txt.splitlines():
        if ln.lower().startswith("model name") and ":" in ln:
            v = ln.split(":", 1)[1].strip()
            # ARM jádra někdy hlásí jen obecné „ARMv8 Processor rev 1 (v8l)“ – pak radši typ jader / desku
            if v and not v.lower().startswith("armv"):
                return v
    if WORKER_ARCH in ("arm64", "arm"):
        try:
            arm = _arm_cpu_model_from_cpuinfo(txt)
            if arm:
                return arm
        except Exception:
            pass
    return "Linux CPU"


_host_os_cache = {"value": "", "ts": 0.0}


def get_docker_host_os() -> str:
    """Systém serveru, na kterém běží kontejner (přes docker.sock /info), např. „Debian 13“. Obnova 1× za hodinu."""
    now = time.time()
    if _host_os_cache["value"] and now - _host_os_cache["ts"] < 3600:
        return _host_os_cache["value"]
    val = ""
    try:
        if dsu and dsu.docker_sock_responding(timeout=3.0):
            st, info = dsu.docker_api_request("GET", "/info", timeout=5.0)
            if int(st) == 200 and isinstance(info, dict):
                raw = str(info.get("OperatingSystem") or "").strip()
                val = re.sub(r"\s*GNU/Linux", "", raw)
                val = re.sub(r"\s*\([^)]*\)\s*$", "", val).strip()
    except Exception:
        val = ""
    if val:
        _host_os_cache.update(value=val, ts=now)
    return val or _host_os_cache["value"]


_linux_caps_cache = {"value": None, "ts": 0.0}


def get_linux_caps() -> dict:
    """Co kontejner umí / neumí – Manager podle toho zašedne volby a vysvětlí, co nastavit (obnova 1× za minutu).
    docker_sock: ok | stale (připojený, ale neodpovídá) | missing; restart_policy: no | always | unless-stopped | on-failure | ""."""
    now = time.time()
    if _linux_caps_cache["value"] is not None and now - _linux_caps_cache["ts"] < 60:
        return dict(_linux_caps_cache["value"])
    sock = "missing"
    try:
        if dsu and dsu.docker_sock_available():
            sock = "ok" if dsu.docker_sock_responding(timeout=3.0) else "stale"
    except Exception:
        sock = "stale"
    rp = str(docker_sock_state.get("restart_policy") or "")
    if sock == "ok" and not rp:
        try:
            info = dsu.inspect_own_container(user_agent=f"HB-Cluster-Worker/{CURRENT_VERSION}") or {}
            rp = str(((info.get("HostConfig") or {}).get("RestartPolicy") or {}).get("Name") or "no")
            docker_sock_state["restart_policy"] = rp
        except Exception:
            pass
    host_t = int(os.cpu_count() or 0)
    allowed_t = len(INITIAL_ALLOWED_CPUS) or host_t
    caps = {
        "docker_sock": sock,
        "restart_policy": rp,
        "cpus_allowed": allowed_t,
        "cpus_host": host_t,
        "update_blocked": update_block_reason if update_blocked_until > now else "",
    }
    _linux_caps_cache.update(value=caps, ts=now)
    return dict(caps)


def collect_diagnostics():
    global cached_diagnostics
    with _tools_pub_lock:   # snímek nástrojů z jedné synchronizace (ne napůl stará, napůl nová)
        hb_p, ff_p, fp_p, mp_p, mm_p, sz_p = HANDBRAKE_CLI, FFMPEG_CLI, FFPROBE_CLI, MKVPROPEDIT_CLI, MKVMERGE_CLI, SEVENZIP_CLI
        hb_src, ff_src = HB_BINARY_SOURCE, FFMPEG_BINARY_SOURCE
    ok, hb_v = test_hb_binary(hb_p) if os.path.isfile(hb_p) else (False, "")
    if not ok:
        hb_v = "MISSING"
    x265_v = extract_x265_version(hb_p) if ok else "N/A"

    cp = TOOLS.current_paths()   # MD5 pro bránu Manageru = soubory aktuální složky sady (i když nejdou spustit)

    ok_ff, ff_v = test_ff_binary(ff_p)
    ok_mm, mkv_v = test_ff_binary(mm_p)
    ok_sz, sz_v = test_ff_binary(sz_p)

    t_free = 0.0
    try:
        os.makedirs(LOCAL_TEMP_DIR, exist_ok=True)
        _, _, fb = shutil.disk_usage(LOCAL_TEMP_DIR)
        t_free = round(fb / (1024**3), 1)
    except Exception:
        pass

    topo = wc.detect_cpu_topology() or {}
    cached_diagnostics = {
        "os": "Linux (Docker)",
        "arch": WORKER_ARCH,
        "host_os": get_docker_host_os(),
        "tz_off": wc.utc_offset_minutes(),   # časy v logu workeru (kontejner bez TZ = UTC)
        "net": wc.get_worker_network_info(MANAGER_URL),
        "cpu_model": get_cpu_model_name(),
        "is_hybrid_cpu": bool(topo.get("is_hybrid")),
        "e_core_count": int(topo.get("e_core_count") or 0),
        "cpu_topology": topo,
        "custom_cores": list(current_custom_cores),
        "hb_version": hb_v,
        "hb_source": hb_src,
        "hb_path": hb_p,
        "hb_md5": wc.compute_file_md5(cp.get("hbcli") or hb_p),
        "x265_version": x265_v,
        "ffmpeg_ok": bool(ff_p and ok_ff),
        "ffmpeg_version": ff_v,
        "ffmpeg_source": ff_src,
        "ffmpeg_md5": wc.compute_file_md5(cp.get("ffmpeg") or ff_p),
        "ffprobe_ok": fp_p is not None,
        "ffprobe_md5": wc.compute_file_md5(cp.get("ffprobe") or fp_p),
        "mkvpropedit_ok": mp_p is not None,
        "mkvpropedit_md5": wc.compute_file_md5(cp.get("mkvpropedit") or mp_p),
        "mkvmerge_ok": mm_p is not None,
        "mkvmerge_md5": wc.compute_file_md5(cp.get("mkvmerge") or mm_p),
        "mkv_version": mkv_v if ok_mm else "",
        "sevenzip_ok": bool(sz_p and ok_sz),
        "sevenzip_version": sz_v if ok_sz else "",
        "sevenzip_md5": wc.compute_file_md5(cp.get("7z") or sz_p),
        **share_diag(),
        "temp_free_gb": t_free
    }
    return cached_diagnostics


_telemetry_lock = threading.Lock()


def sample_telemetry():
    global telemetry_state
    with _telemetry_lock:
        now_t = time.time()
        last_ts = float(telemetry_state.get("last_sample_ts") or 0.0)
        if (now_t - last_ts) < 1.5 and telemetry_state.get("stats"):
            return telemetry_state["stats"]

        c_eff = get_effective_cpu_cores()
        c_tot = os.cpu_count() or c_eff

        s_tot, s_idl = 0, 0
        try:
            with open("/proc/stat", "r") as f:
                cols = [int(x) for x in f.readline().split()[1:]]
                s_tot = sum(cols)
                s_idl = cols[3] + (cols[4] if len(cols) > 4 else 0)
        except Exception:
            pass

        with jobs_lock:
            root_pids = [d["process"].pid for d in active_jobs.values() if d.get("process") and d["process"].poll() is None]

        all_tree_pids = set()
        for rpid in root_pids:
            for cpid in wc.get_process_tree_pids(rpid):
                all_tree_pids.add(cpid)

        p_ticks, hb_ram = {}, 0
        for pid in all_tree_pids:
            try:
                with open(f"/proc/{pid}/stat", "r") as f:
                    st = f.read()
                    flds = st[st.rfind(")") + 2:].split()
                    p_ticks[pid] = int(flds[11]) + int(flds[12])
                with open(f"/proc/{pid}/status", "r") as f:
                    for ln in f:
                        if ln.startswith("VmRSS:"):
                            hb_ram += int(ln.split()[1]) * 1024
                            break
            except Exception:
                pass

        cpu_t = float(telemetry_state.get("last_cpu_tot") or 0.0)
        cpu_hb = float(telemetry_state.get("last_cpu_hb") or 0.0)
        d_sys = s_tot - telemetry_state["last_sys_total"]
        d_idl = s_idl - telemetry_state["last_sys_idle"]

        if telemetry_state["last_sys_total"] == 0:
            cpu_t, cpu_hb = 0.0, 0.0
            telemetry_state["last_sys_total"] = s_tot
            telemetry_state["last_sys_idle"] = s_idl
            telemetry_state["last_proc_ticks"] = p_ticks
        elif d_sys > 0:
            cpu_t = max(0.0, min(100.0, (1.0 - (d_idl / float(d_sys))) * 100.0))
            d_p = sum(
                (tks - telemetry_state["last_proc_ticks"].get(pid, 0))
                for pid, tks in p_ticks.items()
                if telemetry_state["last_proc_ticks"].get(pid, 0) > 0 and tks >= telemetry_state["last_proc_ticks"].get(pid, 0)
            )
            cpu_hb = max(0.0, min(100.0, (d_p / float(d_sys)) * 100.0))
            telemetry_state["last_sys_total"] = s_tot
            telemetry_state["last_sys_idle"] = s_idl
            telemetry_state["last_proc_ticks"] = p_ticks

        telemetry_state["last_cpu_tot"] = cpu_t
        telemetry_state["last_cpu_hb"] = cpu_hb

        r_tot, r_usd = 0.0, 0.0
        try:
            mm = {}
            with open("/proc/meminfo", "r") as f:
                for ln in f:
                    ps = ln.split(":")
                    if len(ps) == 2:
                        mm[ps[0].strip()] = int(ps[1].strip().split()[0])
            tkb = mm.get("MemTotal", 0)
            akb = mm.get("MemAvailable", mm.get("MemFree", 0))
            r_tot = round(tkb / (1024**2), 1)
            r_usd = round((tkb - akb) / (1024**2), 1)
        except Exception:
            pass

        if not cached_diagnostics:
            # první heartbeat: počkat na první kontrolu nástrojů (obvykle pár sekund; při stahování sady nejvýš 30 s,
            # pak worker nahlásí, že nástroje nemá – Manager ukáže modře „stahuje nástroje“)
            _tools_first_sync.wait(TOOLS_FIRST_SYNC_WAIT_S)
            collect_diagnostics()
        else:
            try:
                _, _, fb = shutil.disk_usage(LOCAL_TEMP_DIR)
                cached_diagnostics["temp_free_gb"] = round(fb / (1024**3), 1)
            except Exception:
                pass

        eco_t = max(1, c_eff - 2) if c_eff >= 4 else c_eff
        hyb = wc.detect_cpu_topology()
        try:
            cached_diagnostics["linux_caps"] = get_linux_caps()
        except Exception:
            pass
        if gpu_probe is not None:
            try:
                cached_diagnostics["gpu"] = gpu_probe.snapshot()
            except Exception:
                pass
        try:
            # O4: stav aktualizace pro kartu workeru (kanál, proč a do kdy čeká po neúspěchu)
            cached_diagnostics["ota"] = wc.update_retry_view(update_retry_state, get_own_channel() if dsu else "")
        except Exception:
            pass
        eff_pm = resolve_linux_power_mode(current_power_mode, hyb)
        if eff_pm == "CUSTOM" and current_custom_cores:
            inner = f"CUSTOM ({len(current_custom_cores)}/{c_eff}t)"
        elif eff_pm == "HYBRID_ECO":
            inner = f"HYBRID ECO [{hyb.get('e_core_count', eco_t)}/{c_eff}t E-cores]"
        elif eff_pm == "ECO":
            inner = f"ECO ({eco_t}/{c_eff}t)"
        else:
            inner = f"FULL ({c_eff}/{c_eff}t)"
        p_label = f"NIGHT ({inner})" if current_power_mode == "NIGHT" else inner
        st_out = {
            "cpu_total": round(cpu_t, 1),
            "cpu_hb": round(cpu_hb, 1),
            "cores": c_eff,
            "cores_total": c_tot,
            "ram_used_gb": r_usd,
            "ram_total_gb": r_tot,
            "ram_hb_gb": round(hb_ram / (1024**3), 2),
            "power_mode_active": p_label,
            "gpu": gpu_load.snapshot() if gpu_load is not None else [],
            "diag": cached_diagnostics
        }
        telemetry_state["last_sample_ts"] = now_t
        telemetry_state["stats"] = st_out
        return st_out


def resolve_linux_power_mode(mode=None, hyb=None):
    """Skutečný režim pro procesy (stejná pravidla jako Windows worker):
    AUTO → FULL (server bez uživatele), NIGHT → ve svých hodinách FULL, jinak ECO (na hybridních CPU jen E-cores),
    HYBRID_ECO bez E-cores → ECO. Čas = časové pásmo kontejneru (TZ)."""
    m = str(mode or current_power_mode or "AUTO").strip().upper()
    if hyb is None:
        hyb = wc.detect_cpu_topology()
    is_hyb = bool((hyb or {}).get("is_hybrid"))
    if m == "AUTO":
        return "FULL"
    if m == "NIGHT":
        if wc.is_night():
            return "FULL"
        return "HYBRID_ECO" if is_hyb else "ECO"
    if m == "HYBRID_ECO" and not is_hyb:
        return "ECO"
    return m if m in ("FULL", "ECO", "HYBRID_ECO", "CUSTOM") else "FULL"


def apply_power_from_manager(d: dict):
    """Režim výkonu, vlastní jádra a hodiny režimu NIGHT z odpovědi Manageru – použije, co se změnilo."""
    pm, cc = d.get("power_mode"), d.get("custom_cores")
    hours = wc.set_night_hours(d.get("night_hours"))
    if (pm and pm != current_power_mode) or (hours and current_power_mode == "NIGHT") or \
            (cc is not None and wc.normalize_custom_cores(cc, get_effective_cpu_cores()) != current_custom_cores):
        apply_linux_power_mode(pm or current_power_mode, cc)
    if d.get("wake"):                                          # Manager budí jiný počítač a chce, ať paket pošle i tenhle worker
        wc.send_wake(d["wake"])


def apply_linux_power_mode(mode, custom_cores=None):
    global current_power_mode, current_custom_cores
    norm_m = str(mode or "AUTO").strip().upper()
    if norm_m not in ("AUTO", "FULL", "ECO", "NIGHT", "HYBRID_ECO", "CUSTOM"):
        norm_m = "AUTO"
    current_power_mode = norm_m
    if custom_cores is not None:
        current_custom_cores = wc.normalize_custom_cores(custom_cores, get_effective_cpu_cores())
        if cached_diagnostics:
            cached_diagnostics["custom_cores"] = list(current_custom_cores)
    hyb = wc.detect_cpu_topology()
    eff_mode = resolve_linux_power_mode(norm_m, hyb)
    with jobs_lock:
        root_pids = [d["process"].pid for d in active_jobs.values() if d.get("process") and d["process"].poll() is None]
    for rpid in root_pids:
        wc.apply_eco_affinity_to_process_tree(rpid, enable_eco=eff_mode, initial_allowed_cpus=INITIAL_ALLOWED_CPUS, hybrid_info=hyb, custom_cores=current_custom_cores)


def is_job_cancelled(job_id):
    with jobs_lock:
        jd = active_jobs.get(job_id)
        return bool(not jd or jd.get("cancelled"))


def is_job_user_paused(job_id) -> bool:
    with jobs_lock:
        jd = active_jobs.get(job_id)
        return bool(jd and jd.get("user_paused"))


def note_cancel_received(job_id, st, reason=None):
    """Řádek „Přijat příkaz ke zrušení z Managera“ jednou na úlohu (2.15) – ať se zrušení dozví z hlášení průběhu,
    nebo z dotazu na stav úlohy (dřív se psal jen v první cestě, v logu pak u většiny zrušení chyběl)."""
    with jobs_lock:
        jd = active_jobs.get(job_id)
        if not jd or jd.get("cancel_logged"):
            return
        jd["cancel_logged"] = True
    log(wc.T('w_id_received_cancellation_command', job_id, st))
    if st == "REVOKED" and reason:
        log(wc.T('w_id_job_taken_over', job_id, reason))


def check_job_status(job_id):
    if is_job_cancelled(job_id):
        return "CANCELLED"
    try:
        r = api_request("GET", f"{MANAGER_URL}/api/jobs/{job_id}/status", params={"worker_name": WORKER_NAME}, timeout=5)
        if r.status_code == 200:
            sd = r.json()
            if sd.get("ui_lang"):
                sync_worker_lang(sd.get("ui_lang"))
            st = sd.get("status")
            with jobs_lock:
                if job_id in active_jobs:
                    active_jobs[job_id]["user_paused"] = bool(sd.get("is_paused", False))
            if st in ["CANCELLED", "REVOKED"]:
                note_cancel_received(job_id, st, sd.get("reason"))
                with jobs_lock:
                    if job_id in active_jobs:
                        active_jobs[job_id]["cancelled"] = True
            return st
    except Exception:
        pass
    return "IN_PROGRESS"


def _premux_clips_no(job_id: int, mpls_bytes: bytes, mpls_name: str) -> bool:
    """Klipy titulu podle playlistu spojit nejdou (2.19.0-dev.1) → Pre-Mux se vůbec nespustí, nic se nevybaluje."""
    if wc.premux_clips_kind(mpls_bytes) != "no":
        return False
    log(wc.T('w_pm_clips_no', job_id, mpls_name))
    with jobs_lock:
        if job_id in active_jobs:
            active_jobs[job_id]["premux_why"] = {"why": "clips"}
    return True


def extract_iso_playlist_for_premux(job_id: int, iso_path: str, mpls_name: str, job_temp_dir: str, expected_bytes: int = 0):
    sz_bin = TOOLS.job_paths(job_id, _tool_globals).get("7z")
    if not sz_bin or not mpls_name:
        return "", 0, []

    ext_d = os.path.join(job_temp_dir, "ISO_EXTRACT")
    shutil.rmtree(ext_d, ignore_errors=True)
    os.makedirs(ext_d, exist_ok=True)

    m_clean = mpls_name.strip().upper()
    if not m_clean.endswith(".MPLS"):
        m_clean = f"{int(m_clean):05d}.MPLS" if m_clean.isdigit() else ""
    if not m_clean:
        return "", 0, []

    m_cmd = [
        sz_bin, "x", "-y", iso_path, f"-o{ext_d}",
        "-ir!*PLAYLIST/*.mpls", "-ir!*PLAYLIST/*.MPLS",
        "-ir!*CLIPINF/*.clpi", "-ir!*CLIPINF/*.CLPI",
        "-ir!*BDMV/*.bdmv", "-ir!*BDMV/*.BDMV"
    ]
    subprocess.run(m_cmd, capture_output=True, text=True, timeout=60)

    ext_mpls_p = wc.resolve_bdmv_mpls_path(ext_d, m_clean, require_stream_dir=False)

    clips, md = [], b""
    if ext_mpls_p and os.path.isfile(ext_mpls_p):
        try:
            with open(ext_mpls_p, "rb") as mf:
                md = mf.read()
            wc.save_premux_mpls_metadata(job_temp_dir, md, m_clean)
            clips, _ = wc.parse_mpls_header_info(md)
        except Exception:
            pass

    pl_exact_b, u_clips, mb_iso = wc.parse_bluray_iso_mpls_details(iso_path, m_clean, min_valid_bytes=1024 * 1024, sevenzip_bin=sz_bin)
    if mb_iso and not (ext_mpls_p and os.path.isfile(ext_mpls_p)):
        wc.save_premux_mpls_metadata(job_temp_dir, mb_iso, m_clean)
    if not clips:
        clips = u_clips

    if not clips or _premux_clips_no(job_id, md or mb_iso, m_clean):
        shutil.rmtree(ext_d, ignore_errors=True)
        return "", 0, []

    unique_clips = sorted(set(clips))
    inc_args = []
    for cid in unique_clips:
        inc_args.extend([f"-ir!*STREAM/{cid}.m2ts", f"-ir!*STREAM/{cid}.M2TS", f"-ir!*{cid}.m2ts", f"-ir!*{cid}.M2TS"])

    target_b = pl_exact_b if pl_exact_b > 0 else expected_bytes
    log(wc.T('w_id_system_pre_mux', job_id, os.path.basename(iso_path), m_clean, len(clips)))
    s_cmd = [sz_bin, "x", "-y", "-bsp1", iso_path, f"-o{ext_d}"] + inc_args
    proc = subprocess.Popen(s_cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace")
    with jobs_lock:
        if job_id in active_jobs:
            active_jobs[job_id]["process"] = proc
            active_jobs[job_id]["step_message"] = wc.T('w_pre_mux_1_2')
            if target_b > 0:
                active_jobs[job_id]["src_size_bytes"] = target_b

    last_7z_log = [0.0, -1]

    def _is_canc(rem_chk: bool) -> bool:
        if not is_running or is_job_cancelled(job_id):
            return True
        if rem_chk and check_job_status(job_id) in ["CANCELLED", "REVOKED"]:
            return True
        return False

    def _on_7z_prog(pct, spd, cur_b, tot_b, elap_s, now_t):
        with jobs_lock:
            if job_id in active_jobs:
                active_jobs[job_id]["progress"] = round(pct, 1)
                active_jobs[job_id]["speed_mbps"] = round(spd, 2)
                active_jobs[job_id]["transferred_bytes"] = cur_b
                if tot_b > 0:
                    active_jobs[job_id]["src_size_bytes"] = tot_b
                active_jobs[job_id]["elapsed_sec"] = elap_s
                active_jobs[job_id]["step_message"] = wc.T('w_pre_mux_1_2')
        if int(pct) >= last_7z_log[1] + 10 and now_t - last_7z_log[0] > 8.0:
            log(wc.T('w_pre_mux_1_2_2', job_id, f'{pct:.1f}', f'{spd:.1f}', f'{cur_b / 1024 ** 3:.1f}'))
            last_7z_log[0] = now_t
            last_7z_log[1] = int(pct)

    rc_7z = wc.run_7z_extract_with_disk_progress(proc, ext_d, unique_clips, target_b, _is_canc, _on_7z_prog)

    # 2.16.0-dev.14 (V6): kontrola podle přesné velikosti každého klipu z obrazu disku – bez dolní meze (hlavní playlist
    # může mít vedle filmu i jednosekundový klip o velikosti 30 kB); chybějící klip se vybalí ještě jednou
    exp_sizes = wc.iso_clip_sizes(sz_bin, iso_path, unique_clips)
    clip_file_map, bad_clips = wc.check_extracted_clips(ext_d, unique_clips, exp_sizes)
    if bad_clips and not _is_canc(False):
        log(wc.T('w_id_iso_clips_retry', job_id, rc_7z, ", ".join(bad_clips)))
        r_args = []
        for cid in bad_clips:
            r_args.extend([f"-ir!*STREAM/{cid}.m2ts", f"-ir!*STREAM/{cid}.M2TS"])
        proc = subprocess.Popen([sz_bin, "x", "-y", "-bsp1", iso_path, f"-o{ext_d}"] + r_args,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace")
        with jobs_lock:
            if job_id in active_jobs:
                active_jobs[job_id]["process"] = proc
        rc_7z = wc.run_7z_extract_with_disk_progress(proc, ext_d, bad_clips, sum(exp_sizes.get(c, 0) for c in bad_clips),
                                                     _is_canc, _on_7z_prog)
        clip_file_map, bad_clips = wc.check_extracted_clips(ext_d, unique_clips, exp_sizes)

    ordered_clip_files = [clip_file_map[cid] for cid in clips if cid in clip_file_map]
    ext_b = sum(os.path.getsize(fp) for fp in ordered_clip_files if os.path.isfile(fp))

    ref_pl_bytes = pl_exact_b if pl_exact_b > 0 else 0
    if bad_clips or len(ordered_clip_files) < len(clips) or (not exp_sizes and ref_pl_bytes > 0 and ext_b < ref_pl_bytes * 0.90):
        n_ok = len(unique_clips) - len(bad_clips)
        log(wc.T('w_id_iso_extraction_integrity', job_id, n_ok, len(unique_clips), f'{ext_b / 1024 ** 3:.2f}'))
        log(wc.T('w_id_iso_clips_rc', job_id, rc_7z, ", ".join(bad_clips) or "-"))
        with jobs_lock:
            if job_id in active_jobs:
                active_jobs[job_id]["premux_why"] = {"why": "iso_check", "n": n_ok, "m": len(unique_clips)}
        shutil.rmtree(ext_d, ignore_errors=True)
        return "", 0, []

    verified_mpls_p = wc.resolve_bdmv_mpls_path(ext_d, m_clean, require_stream_dir=True) or ext_mpls_p
    return (verified_mpls_p if (verified_mpls_p and os.path.isfile(verified_mpls_p)) else ""), ext_b, ordered_clip_files


def _run_mkvmerge_process_with_progress(job_id: int, mm_cmd: list, p_out: str, expected_bytes: int, errors: list = None) -> int:
    mm_p = subprocess.Popen(mm_cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True, encoding="utf-8", errors="replace")
    with jobs_lock:
        if job_id in active_jobs:
            active_jobs[job_id]["process"] = mm_p
            active_jobs[job_id]["progress"] = 0.0
            active_jobs[job_id]["transferred_bytes"] = 0
            active_jobs[job_id]["step_message"] = wc.T('w_pre_mux_2_2')

    last_mm_log = [0.0, -1]

    def _is_canc(rem_chk: bool) -> bool:
        if not is_running or is_job_cancelled(job_id):
            return True
        if rem_chk and check_job_status(job_id) in ["CANCELLED", "REVOKED"]:
            return True
        return False

    def _on_mm_prog(pct, spd, cur_b, tot_b, elap_s, now_t):
        with jobs_lock:
            if job_id in active_jobs:
                active_jobs[job_id]["progress"] = round(pct, 1)
                active_jobs[job_id]["speed_mbps"] = round(spd, 2)
                active_jobs[job_id]["transferred_bytes"] = cur_b
                if tot_b > 0:
                    active_jobs[job_id]["src_size_bytes"] = tot_b
                active_jobs[job_id]["elapsed_sec"] = elap_s
                active_jobs[job_id]["step_message"] = wc.T('w_pre_mux_2_2')
        if int(pct) >= last_mm_log[1] + 10 and now_t - last_mm_log[0] > 8.0:
            log(wc.T('w_pre_mux_2_2_2', job_id, f'{pct:.1f}', f'{spd:.1f}', f'{cur_b / 1024 ** 3:.1f}'))
            last_mm_log[0] = now_t
            last_mm_log[1] = int(pct)

    return wc.run_mkvmerge_with_disk_progress(mm_p, p_out, expected_bytes, _is_canc, _on_mm_prog, errors)


def run_local_mkvmerge_premux(job_id: int, orig_source: str, mpls_name: str, job_temp_dir: str, expected_src_bytes: int = 0, job_dur_s: float = 0.0, allow_raw_m2ts_fallback: bool = True) -> str:
    jt = TOOLS.job_paths(job_id, _tool_globals)
    mm_b = jt.get("mkvmerge")
    if not mm_b:
        return ""

    m_title = os.path.basename(orig_source.rstrip("\\/"))
    try:
        api_request("POST", f"{MANAGER_URL}/api/jobs/{job_id}/premux", timeout=5)
    except Exception:
        pass

    t_in = None
    playlist_clips_bytes = 0
    extracted_clips = []
    iso_clean_d = os.path.join(job_temp_dir, "ISO_EXTRACT")

    if os.path.isfile(orig_source) and orig_source.lower().endswith(".iso") and mpls_name:
        t_in, playlist_clips_bytes, extracted_clips = extract_iso_playlist_for_premux(job_id, orig_source, mpls_name, job_temp_dir, expected_bytes=expected_src_bytes)
    elif os.path.isdir(orig_source):
        # AUD-2.5a (2.16.0-dev.17): Blu-ray složka s názvy malými písmeny (bdmv/playlist, bdmv/stream) – playlist a klipy
        # se hledají ve zrcadle se správnými názvy jako u HandBrake (odkazy na původní soubory, zdroj se nemění).
        # Surový playlist mkvmerge nepozná („could not be recognized“) a Pre-Mux by skončil převodem přímo z disku.
        bd_src = hb_source_view(orig_source, job_temp_dir)
        if not mpls_name:
            det_m, _, _, _ = wc.find_matching_mpls_in_bdmv(bd_src, target_duration_sec=job_dur_s)
            if det_m:
                mpls_name = det_m
                log(wc.T('w_id_automatically_resolved_matching', job_id, mpls_name))
        if mpls_name:
            t_in = wc.resolve_bdmv_mpls_path(bd_src, mpls_name, require_stream_dir=True) or wc.resolve_bdmv_mpls_path(bd_src, mpls_name, require_stream_dir=False)
            if t_in and os.path.isfile(t_in):
                try:
                    with open(t_in, "rb") as mf:
                        mb = mf.read()
                    if _premux_clips_no(job_id, mb, os.path.basename(t_in)):
                        return ""
                    wc.save_premux_mpls_metadata(job_temp_dir, mb, mpls_name.strip().upper())
                    clips, _ = wc.parse_mpls_header_info(mb)
                    sd = os.path.join(os.path.dirname(os.path.dirname(t_in)), "STREAM")
                    if clips and os.path.isdir(sd):
                        for cid in clips:
                            for ec in (".m2ts", ".M2TS"):
                                cfp = os.path.join(sd, cid + ec)
                                if os.path.isfile(cfp):
                                    playlist_clips_bytes += os.path.getsize(cfp)
                                    extracted_clips.append(cfp)
                                    break
                except Exception:
                    pass

    if extracted_clips:
        try:
            largest_clip = max(extracted_clips, key=lambda p: os.path.getsize(p) if os.path.isfile(p) else 0)
            vp_m2ts, ap_m2ts = wc.probe_media_bitrates(largest_clip, ffprobe_bin=jt.get("ffprobe"))
            if len(extracted_clips) > 1 and job_dur_s > 60.0 and playlist_clips_bytes > 100 * 1024 * 1024:
                vp_m2ts = wc.reconcile_disc_video_bitrate(playlist_clips_bytes, job_dur_s, vp_m2ts, ap_m2ts)
            with jobs_lock:
                if job_id in active_jobs:
                    if playlist_clips_bytes > 0:
                        active_jobs[job_id]["src_size_bytes"] = playlist_clips_bytes
                    if vp_m2ts > 0 and vp_m2ts != 2500:
                        active_jobs[job_id]["v_bitrate_in_kbps"] = vp_m2ts
                    if ap_m2ts > 0:
                        active_jobs[job_id]["a_bitrate_in_kbps"] = ap_m2ts
        except Exception:
            pass

    if not t_in or not os.path.isfile(t_in):
        shutil.rmtree(iso_clean_d, ignore_errors=True)
        return ""

    ref_b = playlist_clips_bytes if playlist_clips_bytes > 0 else expected_src_bytes
    p_out = os.path.join(job_temp_dir, "premux_source.mkv")
    log(wc.T('w_id_system_pre_mux_2', job_id, m_title, os.path.basename(t_in), len(extracted_clips) or 1))
    mm_err, why, rc = [], "", 2
    # klip bez zvuku před filmem (2.19.0-dev.1): mkvmerge by playlist odmítl, klipy se rovnou spojí jinak
    film = bool(extracted_clips and allow_raw_m2ts_fallback and wc.premux_file_kind(t_in) == "film")
    if not film:
        rc = _run_mkvmerge_process_with_progress(job_id, [mm_b, "--gui-mode", "-o", p_out, t_in], p_out, ref_b, mm_err)

    if is_job_cancelled(job_id):
        shutil.rmtree(iso_clean_d, ignore_errors=True)
        raise InterruptedError("Cancelled")

    if rc not in (0, 1) and extracted_clips and allow_raw_m2ts_fallback:
        try:
            if os.path.isfile(p_out):
                os.remove(p_out)
        except Exception:
            pass
        free_gb_pre = wc.get_disk_free_gb(os.path.dirname(p_out))
        if free_gb_pre >= 0 and free_gb_pre < 2.0:
            log(f"ID {job_id}: Pre-Mux raw M2TS fallback skipped (low temp disk space: {free_gb_pre:.1f} GB)")
        else:
            # 2.16.0-dev.18: skutečný důvod do logu; krátký klip s jiným formátem (1 s s PCM za dílem s DTS-HD MA) Pre-Mux nezastaví
            if not film:
                log(wc.T('w_pm_playlist_err', job_id, rc, wc.mkvmerge_error_text(mm_err)))
            jn = wc.premux_join_clips(mm_b, t_in, extracted_clips, p_out, job_temp_dir, jt.get("ffprobe"))
            for k_n, a_n in jn["notes"]:
                log(wc.T(k_n, job_id, *a_n))
            why = "clips" if film and not jn["cmd"] else jn["why"]
            if jn["cmd"]:
                if not film:
                    log(wc.T('w_id_system_pre_mux_3', job_id, m_title, rc, len(extracted_clips)))
                mm_err = []
                rc = _run_mkvmerge_process_with_progress(job_id, jn["cmd"], p_out, ref_b, mm_err)
                if rc not in (0, 1) and mm_err:
                    log(wc.T('w_pm_playlist_err', job_id, rc, wc.mkvmerge_error_text(mm_err)))
                elif rc in (0, 1) and not wc.premux_join_in_sync(jn, p_out, jt.get("ffprobe")):
                    rc, why = 2, "clips"
                    log(wc.T('w_pm_join_out_of_sync', job_id))

    shutil.rmtree(iso_clean_d, ignore_errors=True)

    if is_job_cancelled(job_id):
        raise InterruptedError("Cancelled")

    if rc in (0, 1) and os.path.isfile(p_out):
        osz = os.path.getsize(p_out)
        if osz > 5 * 1024 * 1024 and (ref_b <= 0 or osz >= ref_b * 0.70):
            log(wc.T('w_id_system_pre_mux_4', job_id, m_title, f'{osz / 1024 ** 3:.2f}'))
            return p_out
        log(wc.T('w_id_pre_mux_output', job_id, f'{osz / 1024 ** 3:.2f}', f'{ref_b / 1024 ** 3:.2f}'))
        try:
            os.remove(p_out)
        except Exception:
            pass
        return ""

    try:
        if os.path.isfile(p_out):
            os.remove(p_out)
    except Exception:
        pass
    log(wc.T('w_id_mkvmerge_pre_mux', job_id, rc))
    with jobs_lock:
        if job_id in active_jobs:
            active_jobs[job_id]["premux_why"] = {"why": "clips"} if why == "clips" else {
                "why": "mkvmerge", "rc": rc, "keep": int(wc.mkvmerge_error_is_lasting(mm_err))}      # keep: příště to nezkoušet
    return ""


def heartbeat_loop():
    global is_running, force_update_check
    last_hs_retry = 0.0
    fails = 0                        # nepovedená hlášení po sobě; hlavní smyčka se Manageru někdy neptá (čeká na aktualizaci)
    while is_running:
        if fails >= 3:
            look_for_manager()
        time.sleep(5)
        if not is_running:
            break
        st_data = sample_telemetry()
        new_logs = log_buffer.drain(50) if log_buffer else []
        logs_sent = not new_logs   # audit 2.14.0, nález 8: neodeslané řádky logu se vrátí do fronty
        with jobs_lock:
            snap = list(active_jobs.items())
        if not snap:
            # Rychlé opakování handshake (každých 20 s) při nedostupném úložišti (parita s Windows); když složku zatím
            # zastupuje Manager, stačí po minutě – úlohy běží a před každou další se složka ověří sama (recheck_shares)
            note_share_switch()
            st_ok = storage_ready()
            if (time.time() - last_hs_retry) >= (60.0 if st_ok else 20.0) and (not st_ok or not handshake_status.get("verified") or SHARES.sides()):
                last_hs_retry = time.time()
                perform_storage_handshake(force_log=False)
                st_ok = storage_ready()
            try:
                rp = api_request(
                    "POST", f"{MANAGER_URL}/api/workers/ping",
                    json={"worker_name": WORKER_NAME, "version": CURRENT_VERSION, "telemetry": st_data, "log_lines": new_logs, "held_job_ids": get_held_job_ids(), "storage_ok": st_ok},
                    timeout=5
                )
                if new_logs and log_buffer and not wc.logs_delivered(rp):
                    log_buffer.requeue(new_logs)
                logs_sent = True
                fails = 0
                if rp.status_code == 200:
                    rd = rp.json()
                    if rd.get("cleanup_held_job_ids"):
                        discard_held_jobs_by_ids(rd.get("cleanup_held_job_ids"), rd.get("handed_to"))
                    if rd.get("ui_lang"):
                        sync_worker_lang(rd.get("ui_lang"))
                    if rd.get("update_now"):
                        request_update_now()
                    if rd.get("gpu_retest") and gpu_probe is not None:
                        gpu_probe.request_retest()
                    if gpu_probe is not None:
                        gpu_probe.set_qsv_low_power(rd.get("qsv_low_power"))
                    if rd.get("update_required") and time.time() >= update_blocked_until:
                        force_update_check = True
                    apply_power_from_manager(rd)
                    rg = int(rd.get("binary_generation") or 0)
                    if rg and rg != TOOLS.current_gen():
                        force_update_check = True   # „Stáhnout znovu“ na Manageru → hned čerstvé nástroje (nová složka)
            except Exception as e:
                fails += 1
                if not logs_sent and log_buffer and wc.request_not_delivered(e):
                    log_buffer.requeue(new_logs)
            continue

        for idx_s, (jid, jd) in enumerate(snap):
            try:
                r = api_request(
                    "POST", f"{MANAGER_URL}/api/jobs/{jid}/progress",
                    json={
                        "progress": jd["progress"],
                        "fps_current": jd.get("fps_current", 0.0),
                        "fps_avg": jd.get("fps_avg", 0.0),
                        "speed_mbps": jd.get("speed_mbps", 0.0),
                        "elapsed_sec": jd.get("elapsed_sec", 0),
                        "eta_sec": jd.get("eta_sec", 0),
                        "transferred_bytes": jd.get("transferred_bytes", 0),
                        "src_size_bytes": jd.get("src_size_bytes", 0),
                        "is_net_fallback": jd.get("is_net_fallback", False),
                        "net_fallback_reason": jd.get("net_fallback_reason", ""),
                        "v_bitrate_in_kbps": jd.get("v_bitrate_in_kbps", 0),
                        "a_bitrate_in_kbps": jd.get("a_bitrate_in_kbps", 0),
                        "premux_applied": jd.get("premux_applied", False),
                        "premux_status": jd.get("premux_status", ""),
                        "step_message": jd.get("step_message"),
                        "hb_task": jd.get("hb_task") or {},
                        "turn": jd.get("turn") or 0,           # připravená úloha čeká na konec téhle (2.20.0-dev.21)
                        "devs": jd.get("devs") or [],          # odchylky od Nastavení (2.16.0-dev.14)
                        "worker_name": WORKER_NAME,
                        "version": CURRENT_VERSION,
                        "telemetry": st_data,
                        "log_lines": new_logs if idx_s == 0 else []
                    }, timeout=5
                )
                if idx_s == 0:
                    if new_logs and log_buffer and not wc.logs_delivered(r):
                        log_buffer.requeue(new_logs)
                    logs_sent = True
                fails = 0
                if r.status_code == 200:
                    rd = r.json()
                    if rd.get("ui_lang"):
                        sync_worker_lang(rd.get("ui_lang"))
                    if rd.get("update_now"):
                        request_update_now()
                    if rd.get("gpu_retest") and gpu_probe is not None:
                        gpu_probe.request_retest()
                    if gpu_probe is not None:
                        gpu_probe.set_qsv_low_power(rd.get("qsv_low_power"))
                    if rd.get("update_required") and time.time() >= update_blocked_until:
                        force_update_check = True
                    apply_power_from_manager(rd)
                    jd["user_paused"] = bool(rd.get("is_paused", False))
                    st = rd.get("status")
                    if st in ["CANCELLED", "REVOKED"]:
                        note_cancel_received(jid, st, rd.get("reason"))
                        jd["cancelled"] = True
                        force_update_check = True
                        if jd.get("process"):
                            wc.kill_process_tree(jd["process"])
            except Exception as e:
                fails += 1 if idx_s == 0 else 0
                if idx_s == 0 and not logs_sent and log_buffer and wc.request_not_delivered(e):
                    log_buffer.requeue(new_logs)


def cleanup_tool_leftovers():
    """Složky /tmp/staticx-* po násilném konci nástroje (výpadek proudu, starší verze workeru) – 2.18.0-dev.4."""
    if wc.tool_procs is None:
        return
    n, size = wc.tool_procs.cleanup_bundles()
    if n:
        log(wc.T('w_staticx_cleaned', n, int(size // (1024 * 1024))))


def cleanup_temp_dir(on_startup: bool = False):
    with jobs_lock:
        act_ids = set(active_jobs.keys())
    with held_lock:
        h_ids = set(held_jobs.keys())
        up_id = uploading_held_job_id

    def _is_still_live(jid, is_sb):
        with jobs_lock:
            if jid in active_jobs:
                return True
        if not is_sb:
            with held_lock:
                if jid in held_jobs or jid == uploading_held_job_id:
                    return True
        return False

    wc.cleanup_orphaned_job_temp_dirs(
        LOCAL_TEMP_DIR, act_ids, h_ids, up_id,
        live_check_fn=_is_still_live,
        min_age_sec=0.0 if on_startup else 30.0
    )


def held_jobs_upload_loop():
    global uploading_held_job_id
    last_slot_try = {}

    while is_running:
        time.sleep(5)
        if not is_running or _updating_or_restarting:
            continue
        with held_lock:
            h_items = list(held_jobs.items())
        if not h_items:
            continue

        for jid, meta in h_items:
            if not is_running or _updating_or_restarting:
                break
            j_tmp = meta.get("job_temp_dir") or os.path.join(LOCAL_TEMP_DIR, f"job_{jid}")
            w_dest = meta.get("w_dest") or ""
            orig_d = meta.get("orig_d") or ""
            tmp_orig_d = orig_d + ".tmp"
            o_sz = int(meta.get("out_size_bytes") or wc.get_file_size(w_dest))
            use_relay_out = bool(meta.get("use_relay_output", False))
            relay_sub = str(meta.get("relay_subfolder") or "")

            in_place = wc.held_in_place(w_dest, j_tmp)           # film je rovnou v Outputs, stačí ho přejmenovat
            if in_place and not os.path.isfile(w_dest):
                if not outputs_direct():
                    continue                                   # složka zrovna není vidět – film v ní není ztracený
                if o_sz > 0 and wc.get_file_size(orig_d) == o_sz:
                    w_dest = meta["w_dest"] = meta["final_d"] = orig_d      # přejmenovat se ho povedlo těsně před koncem workeru
            if not w_dest or not os.path.isfile(w_dest):
                log(wc.T('w_held_file_missing_error', jid, w_dest or j_tmp))
                try:
                    api_request(
                        "POST", f"{MANAGER_URL}/api/jobs/{jid}/error",
                        json={"error_type": "GENERIC", "error_code": "ERR_HELD_OUTPUT_LOST", "error_detail": str(w_dest or j_tmp)[-200:], "version": CURRENT_VERSION},
                        timeout=5
                    )
                except Exception:
                    pass
                with held_lock:
                    held_jobs.pop(jid, None)
                shutil.rmtree(j_tmp, ignore_errors=True)
                continue

            force_up = False
            try:
                rs = api_request("GET", f"{MANAGER_URL}/api/jobs/{jid}/status", params={"worker_name": WORKER_NAME, "held_check": "true"}, timeout=5)
                if rs.status_code == 200:
                    sd = rs.json()
                    if sd.get("ui_lang"):
                        sync_worker_lang(sd.get("ui_lang"))
                    st = sd.get("status")
                    w_own = sd.get("worker_name")
                    force_up = bool(sd.get("force_upload"))
                    if st in ("WAITING", "ERROR", "IN_PROGRESS", "STAGING", "PREMUX") and (not w_own or w_own == WORKER_NAME):
                        # WAITING/ERROR: úloha spadla zpět do fronty po restartu Manageru; IN_PROGRESS/STAGING/PREMUX: hlášení
                        # „hotovo, čeká na místo“ se k Manageru nedostalo (výpadek sítě / restart) -> obnovit WAITING_DISK,
                        # hotové video nikdy nemazat. Pokud worker úlohu právě znovu převádí, nedělat nic.
                        with jobs_lock:
                            busy_here = jid in active_jobs
                        if busy_here:
                            continue
                        try:
                            api_request(
                                "POST", f"{MANAGER_URL}/api/jobs/{jid}/waiting_disk",
                                json={"worker_name": WORKER_NAME, "out_size_bytes": o_sz, "reason": "Re-registered held finished video after Manager reconnect"},
                                timeout=5
                            )
                        except Exception:
                            pass
                        continue
                    if st not in ("WAITING_DISK", "COPYING") or (w_own and w_own != WORKER_NAME):
                        log(wc.T('w_hand_out_done', jid, w_own) if sd.get("handed") else wc.T('w_id_waiting_disk_job', jid, st))
                        wc.drop_held_output(meta)
                        with held_lock:
                            held_jobs.pop(jid, None)
                        shutil.rmtree(j_tmp, ignore_errors=True)
                        continue
            except Exception:
                continue

            now_t = time.time()
            if not force_up and (now_t - last_slot_try.get(jid, 0)) < 25.0:
                continue
            last_slot_try[jid] = now_t

            try:
                ru = api_request(
                    "POST", f"{MANAGER_URL}/api/jobs/{jid}/request_upload",
                    json={"worker_name": WORKER_NAME, "out_size_bytes": o_sz, "force": force_up},
                    timeout=8
                )
                if ru.status_code != 200 or not ru.json().get("allowed"):
                    continue
            except Exception:
                continue

            with held_lock:
                if _updating_or_restarting or not is_running:
                    break
                uploading_held_job_id = jid
            log(wc.T('w_id_storage_guard_target', jid, os.path.basename(orig_d), f'{o_sz / 1024 ** 3:.2f}'))
            remote_cancelled = [False]
            try:
                last_p_log = [0.0]

                def _chk_c(rem_chk):
                    if not is_running:
                        return True
                    if rem_chk:
                        try:
                            rc = api_request("GET", f"{MANAGER_URL}/api/jobs/{jid}/status", params={"worker_name": WORKER_NAME, "held_check": "true"}, timeout=5)
                            if rc.status_code == 200:
                                rj = rc.json()
                                r_own = rj.get("worker_name")
                                if rj.get("status") not in ("WAITING_DISK", "COPYING") or (r_own and r_own != WORKER_NAME):
                                    remote_cancelled[0] = True
                                    return True
                        except Exception:
                            pass
                    return False

                def _on_p(prog, spd, copied_b, elap_s, nt):
                    if nt - last_p_log[0] > 4.0:
                        try:
                            api_request(
                                "POST", f"{MANAGER_URL}/api/jobs/{jid}/progress",
                                json={
                                    "progress": prog, "fps_current": 0.0, "fps_avg": 0.0,
                                    "speed_mbps": round(spd, 2), "transferred_bytes": copied_b,
                                    "src_size_bytes": o_sz, "elapsed_sec": elap_s,
                                    "worker_name": WORKER_NAME, "version": CURRENT_VERSION
                                }, timeout=5
                            )
                        except Exception:
                            pass
                        last_p_log[0] = nt

                if not use_relay_out:
                    recheck_shares()
                by_mgr = use_relay_out or not outputs_direct()
                own_final = str(meta.get("final_d") or "")
                if by_mgr and own_final:
                    pass                               # film se uložil ještě před výpadkem složky, stačí ho potvrdit
                elif by_mgr:
                    if not meta.get("relay_uploaded"):
                        rel_res = wc.relay_upload_output_to_manager(
                            MANAGER_URL, jid, WORKER_NAME, w_dest,
                            os.path.basename(orig_d), relay_sub, _chk_c, _on_p, log_fn=log
                        )
                        if rel_res.get("final_dest_path"):
                            meta["complete_payload"]["final_dest_path"] = rel_res["final_dest_path"]
                        meta["relay_uploaded"] = True
                        wc.save_held_job_meta(j_tmp, meta)
                else:
                    o_refuse = wc.output_target_refusal(orig_d, "", get_linux_inputs_dir())
                    if o_refuse:
                        raise RuntimeError(o_refuse)
                    if own_final and os.path.isfile(own_final) and wc.get_file_size(own_final) == o_sz:
                        final_d = own_final            # doručeno už při minulém pokusu (pád před potvrzením)
                    elif in_place:
                        wc.make_output_dir(os.path.dirname(orig_d))
                        final_d = meta["w_dest"] = wc.place_output_file(w_dest, orig_d, jid)
                    else:
                        wc.make_output_dir(os.path.dirname(orig_d))
                        wc.copy_path_with_progress(w_dest, tmp_orig_d, o_sz, _chk_c, _on_p)
                        final_d = wc.place_output_file(tmp_orig_d, own_final or orig_d, jid, own=bool(own_final))
                    if final_d != orig_d:
                        log(wc.T('w_out_saved_new_name', jid, os.path.basename(orig_d), os.path.basename(final_d)))
                        meta["complete_payload"]["final_dest_path"] = final_d
                    meta["final_d"] = final_d
                    wc.save_held_job_meta(j_tmp, meta)

                rc = api_request("POST", f"{MANAGER_URL}/api/jobs/{jid}/complete", json=meta["complete_payload"], timeout=10)
                if rc.status_code == 200:
                    log(wc.T('w_id_storage_guard_held', jid))
                    wc.drop_held_output(meta)
                    wc.remove_held_job_meta(j_tmp)
                    with held_lock:
                        held_jobs.pop(jid, None)
                    shutil.rmtree(j_tmp, ignore_errors=True)
                elif wc.is_own_manager_refusal(rc):
                    log(f"ID {jid}: Manager rejected held /complete (HTTP {rc.status_code}) - dropping held job.")
                    wc.drop_held_output(meta)
                    wc.remove_held_job_meta(j_tmp)
                    with held_lock:
                        held_jobs.pop(jid, None)
                    shutil.rmtree(j_tmp, ignore_errors=True)
                else:
                    log(f"ID {jid}: Held /complete returned HTTP {rc.status_code} - keeping held for retry.")
            except InterruptedError:
                try:
                    if os.path.exists(tmp_orig_d) and not in_place:
                        os.remove(tmp_orig_d)
                except Exception:
                    pass
                # NIKDY nemazat hotové video v j_tmp při místním vypnutí/SIGTERM – smazat JEN při zrušení Managerem!
                if remote_cancelled[0]:
                    wc.drop_held_output(meta)
                    with held_lock:
                        held_jobs.pop(jid, None)
                    shutil.rmtree(j_tmp, ignore_errors=True)
            except Exception as e:
                log(wc.T('w_id_storage_guard_target_3', jid, e))
                try:
                    if os.path.exists(tmp_orig_d) and not in_place:
                        os.remove(tmp_orig_d)
                except Exception:
                    pass
                try:
                    api_request(
                        "POST", f"{MANAGER_URL}/api/jobs/{jid}/waiting_disk",
                        json={"worker_name": WORKER_NAME, "out_size_bytes": o_sz, "reason": f"Upload error: {e}"},
                        timeout=5
                    )
                except Exception:
                    pass
            finally:
                with held_lock:
                    uploading_held_job_id = None
                with jobs_lock:
                    idle_now = (len(active_jobs) == 0)
                if idle_now and is_running:
                    cleanup_temp_dir()


# Podepisování HBWorker.exe probíhá výhradně na Manageru (klíč nikdy neopouští Manager).
# Linux builder nahrává nepodepsaný build a Manager ho při uložení podepíše.


def run_job_thread(job_id, *args, **kwargs):
    """Vlákno převodu: převod si na celou dobu zamkne nástroje, se kterými začal (2.15.0-dev.7) – když mezitím přijde
    nová sada, doběhne s nimi ve všech krocích (HandBrakeCLI i úpravy výstupu); další převody už poběží s novou sadou."""
    TOOLS.acquire(job_id, _tool_globals)
    try:
        return process_job_thread(job_id, *args, **kwargs)
    finally:
        TOOLS.release(job_id)


def process_job_thread(
    job_id, payload, verified_rel_source, use_local_write, staging_mode, convert_ass,
    auto_clean_empty_subs, auto_extract_forced_subs, write_mkv_stats,
    lpcm_passthru, smart_premux, ineffective_action="both",
    ineffective_prefix="[HIGHER_BITRATE]_", ineffective_subfolder="_HIGHER_BITRATE_THAN_SOURCE",
    burn_in_mode="separate", dts_hd_mode="keep_both", encoding_tags=None, out_parts=None, payload_gap_fill=False
):
    global is_running, force_update_check
    out_parts = [x for x in (out_parts or []) if x]   # složka výstupu z Nových úloh (2.16.0-dev.5): film s bonusy
    jt = TOOLS.job_paths(job_id, _tool_globals)   # nástroje, se kterými převod začal (všechny kroky z jedné sady)
    hb_p = None
    t0 = time.time()
    keep_temp_for_disk_hold = False
    encode_completed_ok = False
    saved_meta_obj = None
    w_dest = ""
    orig_d = ""
    tmp_orig_d = net_src = ""                          # net_src = zdroj čtený ze sdílené složky
    src_sz = 0
    v_in = 0
    a_in = 0

    with jobs_lock:
        prev_jd = active_jobs.get(job_id) or {}
        active_jobs[job_id] = {
            "hw_enc": wc.job_hw_encoder_name(payload),
            "progress": 0.0, "fps_current": 0.0, "fps_avg": 0.0, "speed_mbps": 0.0,
            "elapsed_sec": 0, "eta_sec": 0, "transferred_bytes": 0, "src_size_bytes": 0,
            "is_net_fallback": False, "net_fallback_reason": "", "v_bitrate_in_kbps": 0, "a_bitrate_in_kbps": 0,
            "premux_applied": False, "premux_status": "", "step_message": None,
            "process": None,
            "cancelled": bool(prev_jd.get("cancelled", False)),
            "user_paused": bool(prev_jd.get("user_paused", False)),
            "start_after": prev_jd.get("start_after"),
        }
    if is_job_cancelled(job_id):
        with jobs_lock:
            active_jobs.pop(job_id, None)
        return

    j_tmp = os.path.join(LOCAL_TEMP_DIR, f"job_{job_id}")
    os.makedirs(j_tmp, exist_ok=True)
    fb_net = False
    fb_reason = ""
    pm_done = False
    bd_pl_checked, bd_title_fix = False, 0    # ověření playlistu Blu-ray (jednou na úlohu; oprava čísla titulu)
    pm_stat = ""
    use_relay_mode = False       # výsledek odejde přes Manager
    src_relay = False            # zdroj přišel přes Manager (leží v Temp, nikam dál se nekopíruje)
    iso_own = ""                 # ISO, které HandBrake neotevře – titul se z něj vybalí do Temp (2.17.0-dev.8)
    shared_src_e = None          # sdílená kopie zdroje (2.15, D-1) – na konci úlohy se pustí

    def _check_cancel(remote_check: bool) -> bool:
        if not is_running or is_job_cancelled(job_id):
            return True
        if remote_check and check_job_status(job_id) in ["CANCELLED", "REVOKED"]:
            return True
        return False

    def _note_phase(name: str):
        try:
            api_request("POST", f"{MANAGER_URL}/api/jobs/{job_id}/{name}", timeout=5)
        except Exception:
            pass

    try:
        it = payload[0] if (isinstance(payload, list) and len(payload) > 0) else payload
        if not isinstance(it, dict):
            it = {}
        job_node = copy.deepcopy(it.get("Task") or it.get("Job") or it)
        if not isinstance(job_node, dict):
            job_node = {}

        sv = job_node.get("Source", "")
        r_src = str(sv.get("Path", "")) if isinstance(sv, dict) else str(sv)
        if not r_src and isinstance(it.get("Title"), dict) and it["Title"].get("Path"):
            r_src = str(it["Title"]["Path"])
        if not r_src and isinstance(it.get("uiSettings"), dict):
            r_src = str(it["uiSettings"].get("source") or "")
        recheck_shares()
        orig_s = net_src = resolve_worker_source_path(r_src, verified_rel_source)

        if SHARES.relay(0) or not os.path.exists(orig_s):
            net_src = ""                               # zdroj přijde přes Manager, sdílená složka se nečte
            log(wc.T('w_id_source_not_locally', job_id, orig_s) if shares_set()[0] else wc.T('w_id_source_by_manager', job_id))
            try:
                api_request("POST", f"{MANAGER_URL}/api/jobs/{job_id}/staging", timeout=5)
            except Exception:
                pass
            relay_s_dir = os.path.join(j_tmp, "SOURCE")
            last_rel_log = [0.0, -1]

            def _on_rel_dl(prog, spd, copied_b, elap_s, now_t):
                with jobs_lock:
                    if job_id in active_jobs:
                        active_jobs[job_id]["progress"] = prog
                        active_jobs[job_id]["fps_current"] = 0.0
                        active_jobs[job_id]["fps_avg"] = 0.0
                        active_jobs[job_id]["speed_mbps"] = round(spd, 2)
                        active_jobs[job_id]["transferred_bytes"] = copied_b
                        active_jobs[job_id]["elapsed_sec"] = elap_s
                if int(prog) >= last_rel_log[1] + 5 and now_t - last_rel_log[0] > 5.0:
                    log(wc.T('w_http_relay_download_job', job_id, f'{prog:.1f}', f'{spd:.1f}'))
                    last_rel_log[0] = now_t
                    last_rel_log[1] = int(prog)

            try:
                orig_s = wc.relay_download_source_to_temp(
                    MANAGER_URL, job_id, WORKER_NAME, relay_s_dir, _check_cancel, _on_rel_dl, log_fn=log
                )
                src_relay = True
                use_local_write = True
            except InterruptedError:
                raise
            except Exception as rel_err:
                is_enospc = isinstance(rel_err, OSError) and (getattr(rel_err, "errno", 0) == errno.ENOSPC or "No space left" in str(rel_err))
                log(wc.T('w_id_source_missing_http', job_id, orig_s, rel_err))
                try:
                    if is_enospc:
                        api_request("POST", f"{MANAGER_URL}/api/jobs/{job_id}/error", json={"error_type": "GENERIC", "error_code": "ERR_WORKER_DISK_FULL", "error_detail": str(rel_err)[-250:], "version": CURRENT_VERSION}, timeout=5)
                    else:
                        api_request("POST", f"{MANAGER_URL}/api/jobs/{job_id}/error", json={"error_type": "FILE", "error_code": "ERR_SOURCE_MISSING", "error_detail": orig_s, "version": CURRENT_VERSION}, timeout=5)
                except Exception:
                    pass
                return

        iso_src_d = os.path.join(j_tmp, "ISO_SRC")
        last_iso_log = [0.0, -1]

        def _on_iso_prog(prog, spd, copied_b, elap_s, now_t):
            with jobs_lock:
                if job_id in active_jobs:
                    active_jobs[job_id].update(progress=prog, fps_current=0.0, fps_avg=0.0, speed_mbps=round(spd, 2), transferred_bytes=copied_b,
                                               src_size_bytes=int(copied_b * 100.0 / prog) if prog > 0 else 0, elapsed_sec=elap_s, step_message=wc.T('w_iso_own_step'))
            if int(prog) >= last_iso_log[1] + 10 and now_t - last_iso_log[0] > 8.0:
                log(wc.T('w_id_iso_own_prog', job_id, f'{prog:.0f}', f'{spd:.0f}'))
                last_iso_log[0], last_iso_log[1] = now_t, int(prog)

        def _unpack_iso() -> str:
            """Titul úlohy z ISO, které HandBrake ani 7-Zip neotevřou, do Temp – dál se převádí jako Blu-ray ve složce."""
            try:
                api_request("POST", f"{MANAGER_URL}/api/jobs/{job_id}/staging", timeout=5)
            except Exception:
                pass
            last_iso_log[0], last_iso_log[1] = 0.0, -1
            log(wc.T('w_id_iso_own', job_id, os.path.basename(iso_own), wc.expected_bd_playlist(job_node, it)))
            out_d = wc.iso_unpack_for_job(iso_own, iso_src_d, job_id, wc.expected_bd_playlist(job_node, it), _check_cancel, _on_iso_prog)
            with jobs_lock:
                if job_id in active_jobs:
                    active_jobs[job_id].update(progress=0.0, speed_mbps=0.0, transferred_bytes=0, step_message="")
            return out_d

        if wc.expected_bd_playlist(job_node, it) and wc.iso_needs_own_reader(orig_s):
            iso_own = orig_s
            try:
                orig_s = _unpack_iso()
            except OSError as iso_err:
                if getattr(iso_err, "errno", 0) != errno.ENOSPC:
                    raise
                log(wc.T('w_id_iso_own_no_space', job_id, iso_err))
                try:
                    api_request("POST", f"{MANAGER_URL}/api/jobs/{job_id}/error", json={"error_type": "GENERIC", "error_code": "ERR_WORKER_DISK_FULL", "error_detail": str(iso_err)[-250:], "version": CURRENT_VERSION}, timeout=5)
                except Exception:
                    pass
                return
            if src_relay:                             # stažený obraz už není potřeba, vybalený titul zůstane do konce převodu
                try:
                    os.remove(iso_own)
                except OSError:
                    pass

        src_sz, v_in, a_in, mpls_n = wc.probe_source_size_and_bitrates(
            hb_source_view(orig_s, j_tmp), job_node, jt.get("hbcli"), root_item=it, ffprobe_bin=jt.get("ffprobe"), sevenzip_bin=jt.get("7z")
        )
        phys_sz = wc.get_file_size(orig_s)
        job_dur_s = wc.extract_job_duration_seconds(job_node, it)

        with jobs_lock:
            if job_id in active_jobs:
                active_jobs[job_id]["src_size_bytes"] = src_sz
                active_jobs[job_id]["v_bitrate_in_kbps"] = v_in
                active_jobs[job_id]["a_bitrate_in_kbps"] = a_in

        dv = job_node.get("Destination", "")
        g_dest = str(dv.get("File", "")) if isinstance(dv, dict) else str(dv)
        if not g_dest and isinstance(it.get("uiSettings"), dict):
            g_dest = str(it["uiSettings"].get("destination") or "")
        d_base = os.path.basename(g_dest.replace("\\", "/")) or (os.path.splitext(os.path.basename(orig_s))[0] + ".mkv")

        bn_only, o_ext = os.path.splitext(d_base)
        if o_ext.lower() not in ['.mkv', '.mp4', '.m4v', '.webm', '.mov']:
            d_base = bn_only + ".mkv"

        out_r = get_linux_outputs_dir()
        if not outputs_direct():
            use_relay_mode = True
            use_local_write = True

        orig_d = os.path.normpath(os.path.join(out_r, *out_parts, d_base))
        tmp_orig_d = orig_d + ".tmp"
        if not use_relay_mode:
            o_refuse = wc.output_target_refusal(orig_d, iso_own or orig_s, get_linux_inputs_dir())
            if o_refuse:
                tmp_orig_d = ""                       # nic v cílové složce nemazat ani nevytvářet
                raise RuntimeError(o_refuse)
            if out_parts and not use_local_write:     # zápis rovnou do Outputs: složka filmu musí být před převodem
                wc.make_output_dir(os.path.dirname(orig_d))
        if out_parts:
            log(wc.T('w_id_out_dir', job_id, "/".join(out_parts)))

        base_orig_s = orig_s
        # Titulky ze souboru přidané v editoru Manageru: cesta na tomto workeru podle složky zdroje (2.16.0-dev.3)
        srt_missing = wc.remap_external_subtitles(job_node, iso_own or base_orig_s)
        if srt_missing:
            log(wc.T('w_id_srt_missing', job_id, ', '.join(srt_missing)))
        base_src_sz = src_sz
        base_phys_sz = phys_sz
        base_v_in = v_in
        base_a_in = a_in
        base_use_local_write = use_local_write
        base_job_node = copy.deepcopy(job_node)
        is_partial_job, is_chapter_rng_job = wc.is_job_partial_range(job_node, it)
        is_nonzero_start_job = wc.is_job_nonzero_start(job_node, it)
        premux_blocked_partial = bool(
            is_nonzero_start_job and wc.job_needs_premux_audio_postproc(job_node, it, lpcm_passthru, dts_hd_mode)
        )
        s_rem, s_stat, lpcm_c = 0, "OK", 0
        job_devs = []                                  # odchylky od Nastavení za běhu (2.16.0-dev.14, R5) → Manager
        pm_fail = {}                                   # proč se nepoužil hotový Pre-Mux (druhý pokus, 2.19.0-dev.1)
        hbo, pic = None, {"level": "skip"}               # výpis HandBrake a kontrola obrazu (2.16.0-dev.29)

        def _set_devs():
            with jobs_lock:
                if job_id in active_jobs:
                    active_jobs[job_id]["devs"] = list(job_devs)

        def _gap_step(txt):
            with jobs_lock:
                if job_id in active_jobs:
                    active_jobs[job_id]["step_message"] = txt

        def _cleanup_premux_retry_artifacts():
            for _fp in (
                w_dest,
                os.path.join(j_tmp, "premux_source.mkv"),
                os.path.join(j_tmp, wc.PREMUX_MPLS_META_FILENAME),
            ):
                if _fp and os.path.isfile(_fp):
                    try:
                        os.remove(_fp)
                    except Exception:
                        pass
            shutil.rmtree(os.path.join(j_tmp, "ISO_EXTRACT"), ignore_errors=True)
            if not src_relay:
                shutil.rmtree(os.path.join(j_tmp, "SOURCE"), ignore_errors=True)

        for _pm_try in (0, 1):
            job_devs.clear()
            with jobs_lock:
                if job_id in active_jobs:
                    active_jobs[job_id].pop("premux_why", None)
            if _pm_try == 1:
                _cleanup_premux_retry_artifacts()
                orig_s = base_orig_s
                if iso_own and not os.path.isdir(orig_s):
                    orig_s = base_orig_s = _unpack_iso()      # po Pre-Muxu se smazal, ať v Temp nezabírá místo dvakrát
                src_sz = base_src_sz
                phys_sz = base_phys_sz
                v_in = base_v_in
                a_in = base_a_in
                use_local_write = base_use_local_write
                job_node = copy.deepcopy(base_job_node)
                pm_done = False
                pm_stat = "FALLBACK"
                encode_completed_ok = False
                hb_p = None
                s_rem, s_stat, lpcm_c = 0, "OK", 0

            eff_try_premux = bool(smart_premux and _pm_try == 0 and not premux_blocked_partial)

            do_stg = False
            s_low = orig_s.lower()
            if not src_relay and not iso_own:
                if staging_mode == "Všechny formáty":
                    do_stg = True
                elif staging_mode == "Jen ISO" and s_low.endswith(".iso"):
                    do_stg = True
                elif staging_mode == "ISO a BDMV" and (s_low.endswith(".iso") or s_low.endswith(".m2ts") or "bdmv" in s_low or "video_ts" in s_low or os.path.isdir(orig_s)):
                    do_stg = True
            if do_stg and is_partial_job:
                # Úloha jen na část filmu: celý zdroj nekopírovat, HandBrake ze sdílené složky přečte jen potřebný úsek
                do_stg = False
                if _pm_try == 0:
                    log(wc.T('w_id_staging_skip_partial', job_id))

            is_disc = os.path.isdir(orig_s) or "bdmv" in s_low or "video_ts" in s_low or s_low.endswith(".iso")
            if _pm_try == 0 and is_disc and smart_premux and premux_blocked_partial:
                log(wc.T('w_id_premux_skip_partial_audio', job_id))

            is_4k_job = wc.is_job_4k_target(job_node, it, orig_s)
            # Stejný zdroj už kopíruje (nebo zkopírovala) jiná úloha → na kopii není potřeba další místo (D-1)
            shared_hint = bool(do_stg and wc.SHARED_SOURCES.has_live(wc.shared_source_key(orig_s, phys_sz)))
            sp_plan = wc.evaluate_disk_space_strategy(
                LOCAL_TEMP_DIR, out_r, phys_sz, src_sz, is_4k_job,
                use_local_write, do_stg, eff_try_premux, is_disc, s_low.endswith(".iso"), use_relay_mode,
                staging_shared=shared_hint, est_out_bytes=wc.estimate_output_bytes(job_node, src_sz or phys_sz, job_dur_s)
            )

            if sp_plan["premux_skip_reason"]:
                log(f"ID {job_id}: {sp_plan['premux_skip_reason']}")
            if sp_plan["staging_skip_reason"]:
                log(f"ID {job_id}: {sp_plan['staging_skip_reason']}")
            if sp_plan["direct_outputs_reason"]:
                log(f"ID {job_id}: {sp_plan['direct_outputs_reason']}")

            do_stg = sp_plan["allow_staging"]
            use_local_write = sp_plan["allow_local_write"]
            fb_net = sp_plan["is_net_fallback"]
            fb_reason = sp_plan.get("net_fallback_reason", "")
            with jobs_lock:
                if job_id in active_jobs:
                    active_jobs[job_id]["is_net_fallback"] = bool(fb_net)
                    active_jobs[job_id]["net_fallback_reason"] = fb_reason

            if is_disc:
                if eff_try_premux and use_local_write:
                    pm_stat = "FALLBACK"
                    if sp_plan["allow_premux"]:
                        try:
                            pm_p = run_local_mkvmerge_premux(
                                job_id, orig_s, mpls_n, j_tmp, expected_src_bytes=src_sz,
                                job_dur_s=job_dur_s, allow_raw_m2ts_fallback=(not is_chapter_rng_job)
                            )
                        except InterruptedError:
                            raise
                        except Exception as pm_exc:
                            log(f"ID {job_id}: Pre-Mux failed ({pm_exc}), falling back to direct encode.")
                            pm_p = None
                        with jobs_lock:
                            if job_id in active_jobs:
                                if active_jobs[job_id].get("v_bitrate_in_kbps", 0) > 0:
                                    v_in = active_jobs[job_id]["v_bitrate_in_kbps"]
                                if active_jobs[job_id].get("a_bitrate_in_kbps", 0) > 0:
                                    a_in = active_jobs[job_id]["a_bitrate_in_kbps"]
                                if active_jobs[job_id].get("src_size_bytes", 0) > 0:
                                    src_sz = active_jobs[job_id]["src_size_bytes"]
                        if pm_p and os.path.isfile(pm_p):
                            orig_s = pm_p
                            src_sz = wc.get_file_size(orig_s)
                            phys_sz = src_sz
                            vp, ap = wc.probe_media_bitrates(orig_s, ffprobe_bin=jt.get("ffprobe"))
                            if vp > 0:
                                v_in = vp
                            if ap > 0:
                                a_in = ap
                            pm_done = True
                            pm_stat = "OK"
                            if pm_p.startswith(j_tmp):
                                do_stg = False
                            if iso_own and not src_relay:
                                shutil.rmtree(iso_src_d, ignore_errors=True)
                            job_node["Title"] = 1
                            if isinstance(job_node.get("Source"), dict):
                                job_node["Source"]["Title"] = 1
                else:
                    pm_stat = "FALLBACK" if smart_premux else "OFF"
                if smart_premux and not pm_done:
                    with jobs_lock:
                        pm_why = dict((active_jobs.get(job_id) or {}).get("premux_why") or {}) or pm_fail
                    job_devs.append({"k": "premux_skip", "p": wc.premux_skip_params(
                        _pm_try, premux_blocked_partial, eff_try_premux, use_local_write, sp_plan, pm_why)})
                    _set_devs()

                if job_dur_s > 60.0 and src_sz > 100 * 1024 * 1024:
                    v_in = wc.reconcile_disc_video_bitrate(src_sz, job_dur_s, v_in, a_in)

                with jobs_lock:
                    if job_id in active_jobs:
                        active_jobs[job_id]["src_size_bytes"] = src_sz
                        active_jobs[job_id]["v_bitrate_in_kbps"] = v_in
                        active_jobs[job_id]["a_bitrate_in_kbps"] = a_in
                        active_jobs[job_id]["premux_applied"] = pm_done
                        active_jobs[job_id]["premux_status"] = pm_stat
                        active_jobs[job_id]["step_message"] = ""
                        active_jobs[job_id]["speed_mbps"] = 0.0
                        active_jobs[job_id]["transferred_bytes"] = 0

            w_dest = os.path.normpath(os.path.join(j_tmp, d_base) if use_local_write else tmp_orig_d)
            if use_local_write:
                os.makedirs(os.path.dirname(w_dest), exist_ok=True)
            else:
                wc.make_output_dir(os.path.dirname(w_dest))

            if do_stg:
                try:
                    api_request("POST", f"{MANAGER_URL}/api/jobs/{job_id}/staging", timeout=5)
                except Exception:
                    pass

                last_stg_log = [0.0, -1]

                def _on_stg_prog(prog, spd, copied_b, elap_s, now_t):
                    with jobs_lock:
                        if job_id in active_jobs:
                            active_jobs[job_id]["progress"] = prog
                            active_jobs[job_id]["fps_current"] = 0.0
                            active_jobs[job_id]["fps_avg"] = 0.0
                            active_jobs[job_id]["speed_mbps"] = round(spd, 2)
                            active_jobs[job_id]["transferred_bytes"] = copied_b
                            active_jobs[job_id]["src_size_bytes"] = phys_sz
                            active_jobs[job_id]["elapsed_sec"] = elap_s
                            active_jobs[job_id]["step_message"] = ""
                    if int(prog) >= last_stg_log[1] + 5 and now_t - last_stg_log[0] > 5.0:
                        log(wc.T('w_staging_job_mb_s_2', job_id, f'{prog:.1f}', f'{spd:.1f}'))
                        last_stg_log[0] = now_t
                        last_stg_log[1] = int(prog)

                def _on_stg_wait(prog, spd, copied_b, now_t, owner_id):
                    # Úloha čeká na kopii jiné úlohy (D-1): karta ukáže stejný průběh a štítek „Sdílená kopie (ID …)“
                    with jobs_lock:
                        if job_id in active_jobs:
                            active_jobs[job_id]["progress"] = prog
                            active_jobs[job_id]["fps_current"] = 0.0
                            active_jobs[job_id]["fps_avg"] = 0.0
                            active_jobs[job_id]["speed_mbps"] = round(spd, 2)
                            active_jobs[job_id]["transferred_bytes"] = copied_b
                            active_jobs[job_id]["src_size_bytes"] = phys_sz
                            active_jobs[job_id]["step_message"] = wc.T('w_shared_source_step', owner_id)

                stg_plan_box = [None]

                def _stg_space_ok():
                    stg_plan_box[0] = wc.evaluate_disk_space_strategy(
                        LOCAL_TEMP_DIR, out_r, phys_sz, src_sz, is_4k_job,
                        use_local_write, True, False, is_disc, s_low.endswith(".iso"), use_relay_mode
                    )
                    return bool(stg_plan_box[0]["allow_staging"])

                def _stg_log(ev, other_id):
                    if ev in ("wait", "ready", "takeover"):
                        log(wc.T('w_id_shared_source_' + ev, job_id, other_id))

                s_src, sh_e = wc.stage_source_shared(
                    orig_s, phys_sz, job_id, LOCAL_TEMP_DIR, _check_cancel, _on_stg_prog, _on_stg_wait,
                    space_ok_fn=_stg_space_ok, log_fn=_stg_log, space_checked=not shared_hint
                )
                if sh_e is not None:
                    shared_src_e = sh_e
                if not s_src:
                    # kopírování převzala tato úloha, ale na disku není místo → zdroj čte ze sdílené složky
                    pl = stg_plan_box[0] or {}
                    log(wc.T('w_id_shared_source_no_space', job_id))
                    if pl.get("staging_skip_reason"):
                        log(f"ID {job_id}: {pl['staging_skip_reason']}")
                    fb_net = True
                    fb_reason = pl.get("net_fallback_reason", "")
                    with jobs_lock:
                        if job_id in active_jobs:
                            active_jobs[job_id]["is_net_fallback"] = True
                            active_jobs[job_id]["net_fallback_reason"] = fb_reason
                            active_jobs[job_id]["step_message"] = ""
                else:
                    orig_s = s_src
                if s_src and orig_s.lower().endswith(".iso"):
                    nv_b = wc.inspect_bluray_iso_playlist_bytes(orig_s, mpls_n, min_valid_bytes=5 * 1024 * 1024, sevenzip_bin=jt.get("7z"))
                    if nv_b >= 5 * 1024 * 1024:
                        src_sz = nv_b
                    _, v_p2, a_p2, _ = wc.probe_source_size_and_bitrates(orig_s, job_node, jt.get("hbcli"), root_item=it, ffprobe_bin=jt.get("ffprobe"), sevenzip_bin=jt.get("7z"))
                    if v_p2 > 0:
                        v_in = v_p2
                    if a_p2 > 0:
                        a_in = a_p2
                if is_disc and job_dur_s > 60.0 and src_sz > 100 * 1024 * 1024:
                    v_in = wc.reconcile_disc_video_bitrate(src_sz, job_dur_s, v_in, a_in)
                with jobs_lock:
                    if job_id in active_jobs:
                        active_jobs[job_id]["src_size_bytes"] = src_sz
                        active_jobs[job_id]["v_bitrate_in_kbps"] = v_in
                        active_jobs[job_id]["a_bitrate_in_kbps"] = a_in

            if _check_cancel(False):
                raise InterruptedError("Cancelled")

            with jobs_lock:
                if job_id in active_jobs:
                    active_jobs[job_id]["progress"] = 0.0
                    active_jobs[job_id]["speed_mbps"] = 0.0
                    active_jobs[job_id]["transferred_bytes"] = 0
                    active_jobs[job_id]["step_message"] = ""

            with jobs_lock:
                ahead = wc.job_turn(active_jobs, job_id) > 0    # připravuje se dopředu: převod začne, až skončí ten předchozí (2.20.0-dev.21)
            if not ahead:
                _note_phase("encoding")

            # Blu-ray: titul na tomto HandBrake musí mít playlist z úlohy (2.16.0-dev.3); Pre-Mux převádí z MKV
            if not pm_done and bd_pl_checked and bd_title_fix:
                wc.set_job_title_number(job_node, bd_title_fix)      # nová kopie úlohy (druhý pokus) – oprava zůstává
            if not pm_done and not bd_pl_checked:
                bd_pl_checked = True
                pl_st, pl_msg = wc.verify_bd_playlist_title(jt.get("hbcli"), hb_source_view(orig_s, j_tmp), job_node, root_item=it)
                if pl_st in ("renumbered", "duplicate"):
                    bd_title_fix = wc.job_title_number(job_node)
                    log(wc.T('w_id_bd_title_renumbered' if pl_st == "renumbered" else 'w_id_bd_title_duplicate', job_id, pl_msg))
                elif pl_st == "ok":
                    log(wc.T('w_id_bd_playlist_ok', job_id, pl_msg))
                elif pl_st == "missing":
                    raise RuntimeError(wc.T('w_bd_playlist_missing', pl_msg))
            out_mkv_j = wc.output_is_mkv(w_dest)
            n_lpcm_drop = wc.apply_lpcm_addon(job_node, lpcm_passthru, out_mkv_j)     # 2.16.0-dev.14 (V1)
            if n_lpcm_drop:
                log(wc.T('w_id_lpcm_dropped', job_id, n_lpcm_drop))
            lpcm_tr = wc.detect_lpcm_audio_tracks_in_source(
                orig_s, job_node, ffprobe_bin=jt.get("ffprobe"), root_item=it,
                lpcm_passthru=lpcm_passthru, dts_hd_mode=dts_hd_mode, is_partial_range=is_nonzero_start_job
            ) if (out_mkv_j and jt.get("ffmpeg") and jt.get("mkvmerge")) else []
            skip_a = [x["hb_audio_idx"] for x in lpcm_tr]
            if lpcm_tr:
                log(wc.T('w_id_ffmpeg_audio_tracks', job_id, *wc.ffmpeg_audio_track_counts(lpcm_tr)))
            n_pcm24 = wc.lpcm_tracks_to_hb_pcm24(job_node, skip_a, lpcm_passthru, out_mkv_j)   # V9: bez Pre-Muxu
            if n_pcm24:
                log(wc.T('w_id_lpcm_hb_pcm24', job_id, n_pcm24))
                job_devs.append({"k": "lpcm_hb", "info": True, "p": {"n": n_pcm24}})
                _set_devs()

            eff_cores = get_effective_cpu_cores()
            hyb = wc.detect_cpu_topology()
            eff_pm = resolve_linux_power_mode(current_power_mode, hyb)
            if eff_pm == "CUSTOM" and current_custom_cores:
                is_eco_start = len(current_custom_cores) < eff_cores
                eco_t_start = max(1, len(current_custom_cores))
            elif eff_pm == "HYBRID_ECO":
                is_eco_start = True
                eco_t_start = max(1, int(hyb.get("e_core_count") or (eff_cores - 2)))
            else:
                is_eco_start = (eff_pm == "ECO")
                eco_t_start = max(1, eff_cores - 2)

            def _hb_cmd(ins):
                # ins = stopy, které HandBrake nedostane – po převodu se vloží ze zdroje
                return wc.build_hb_cmd_from_windows_json(
                    jt.get("hbcli"), job_node, hb_source_view(orig_s, j_tmp), w_dest,
                    auto_extract_forced_subs, [x["hb_audio_idx"] for x in ins], root_item=it,
                    eco_mode=is_eco_start, eco_threads=eco_t_start,
                    burn_in_mode=burn_in_mode, dts_hd_mode=dts_hd_mode, marker_dir=j_tmp
                )
            cmd = _hb_cmd(lpcm_tr)
            # Kopírovaný zvuk s mezerou uvnitř nejde přes HandBrake – vynechal by kus filmu (2.19.0-dev.5)
            src_audio = wc.SourceAudio(orig_s, job_node, it, jt, out_mkv=out_mkv_j, nonzero_start=is_nonzero_start_job,
                                  log_fn=lambda m: log(f"ID {job_id}: {m}"), dur_s=job_dur_s)

            def _set_audio_dev(hbo=None):
                job_devs[:] = [d for d in job_devs if d.get("k") not in ("hole", "short")] + src_audio.devs(hbo)
                _set_devs()
            lpcm_tr = src_audio.before(lpcm_tr)
            if src_audio.miss:
                cmd = _hb_cmd(lpcm_tr)
            _set_audio_dev()
            if pm_done and _pm_try == 0:
                # stopy složeného filmu proti úloze hned, ne až po hodinách převodu (2.19.0-dev.1)
                bad_tr = wc.premux_tracks_problem(cmd, orig_s, job_node, root_item=it, ffprobe_bin=jt.get("ffprobe"), lpcm_tracks=lpcm_tr,
                                                  dts_hd_mode=dts_hd_mode, burn_in_respected=(burn_in_mode == "respect"))
                if bad_tr:
                    log(wc.T('w_pm_tracks_differ', job_id, bad_tr))
                    pm_fail = {"why": "tracks"}
                    continue
            hb_ver_job = test_hb_binary(jt.get("hbcli"))[1] if jt.get("hbcli") else ""        # do technických údajů v MKV
            # Dekódování na grafice (2.15.0-dev.13): když na tomto workeru dřív selhalo, dekóduje procesor, kodér grafiky zůstává
            cmd, hwd = wc.plan_hw_decode(cmd, gpu_probe)
            if hwd["skipped"]:
                log(wc.T('w_id_hwdec_skipped_' + hwd["skipped"], job_id, wc.GPU_VENDOR_NAMES.get(hwd["vendor"], hwd["vendor"])))
            log(wc.T('w_id_full_assembled_cli', job_id, HB_BINARY_SOURCE, ' '.join(cmd)))

            if ahead:
                _note_phase("staging")
                t0 += wc.wait_turn(active_jobs, jobs_lock, job_id, lambda: _check_cancel(False), lambda i: log(wc.T('w_id_turn_wait', job_id, i)))
                if _check_cancel(False):
                    raise InterruptedError("Cancelled")
                log(wc.T('w_id_turn_go', job_id))
                _note_phase("encoding")
            _hd_try, hole_hit = 0, False
            while True:
                # env: složky s knihovnami ovladače NVIDIA mimo standardní místa (WSL 2 aj.) – jinak je HandBrakeCLI nenačte (2.15.0-dev.11)
                hb_p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True, encoding='utf-8', errors='replace',
                                        env=wc.hb_subprocess_env())
                with jobs_lock:
                    if job_id not in active_jobs or active_jobs[job_id].get("cancelled"):
                        wc.kill_process_tree(hb_p)
                        raise InterruptedError("Cancelled")
                    active_jobs[job_id]["process"] = hb_p

                apply_linux_power_mode(current_power_mode)

                p_re = re.compile(r"Encoding: task \d+ of \d+, (\d+\.\d+) % \((.*?)\)")
                l_chk, l_log, l_pwr = 0.0, 0.0, time.time()
                l_pct = -1
                hbo = wc.HbOutput()      # posledních 15 řádků, chybové řádky z celého běhu (2.15.0-dev.13)
                hbt = wc.HbTasks()       # který krok HandBrake běží – hledání titulků, dva průchody (2.15.0-dev.17)
                dv_err, hd_known = None, False
                with jobs_lock:
                    if job_id in active_jobs:
                        active_jobs[job_id]["hb_task"] = {}
                e_t0 = time.time()
                pause_guard_state = {"suspended": False, "reason": ""}
                write_dir_to_watch = os.path.dirname(os.path.abspath(w_dest))

                def _set_step_msg(msg_txt: str):
                    with jobs_lock:
                        if job_id in active_jobs:
                            active_jobs[job_id]["step_message"] = msg_txt

                for ln in hb_p.stdout:
                    if _check_cancel(False):
                        wc.kill_process_tree(hb_p)
                        break
                    hbo.feed(ln)
                    dv_err = hbo.dv_lost(cmd)
                    if dv_err:
                        wc.kill_process_tree(hb_p)          # bez Dolby Vision nepřevádět (2.16.0-dev.28)
                        break
                    if _hd_try == 0 and wc.hw_decode_known_lossy(hwd, hbo, gpu_probe):
                        hd_known = True                     # tenhle formát grafika čte špatně (2.17.0-dev.9) → rovnou procesorem
                        wc.kill_process_tree(hb_p)
                        break
                    if src_audio.hit(hbo, lpcm_tr):
                        hole_hit = True                     # mezera v kopírovaném zvuku (2.19.0-dev.5) → znovu, zvuk až po převodu
                        wc.kill_process_tree(hb_p)
                        break
                    if hbt.feed(ln):
                        # jiný krok HandBrake (2.15.0-dev.17): Manager ukáže který, do logu jeden řádek
                        hb_task = hbt.info()
                        l_pct = -1               # log postupu hned i v dalším kroku (procenta začínají od nuly)
                        with jobs_lock:
                            if job_id in active_jobs:
                                active_jobs[job_id]["hb_task"] = hb_task
                        if hb_task:
                            log(wc.T('w_job_hb_step', job_id, wc.hb_task_label(hb_task)))

                    m = p_re.search(ln)
                    ct = time.time()
                    if ct - l_pwr >= 5.0:
                        apply_linux_power_mode(current_power_mode)
                        l_pwr = ct

                    if not m and hbt.seek and "Searching for start time" in ln:
                        # hledání začátku úseku (2.15.0-dev.17): jeho postup místo zamrzlých 0 %
                        with jobs_lock:
                            if job_id in active_jobs:
                                active_jobs[job_id]["progress"] = hbt.pct
                                active_jobs[job_id]["fps_current"] = 0.0
                                active_jobs[job_id]["elapsed_sec"] = int(ct - e_t0)
                                active_jobs[job_id]["eta_sec"] = wc.parse_hb_eta_to_seconds(hbt.eta)

                    if m:
                        prog = float(m.group(1))
                        st_s = m.group(2)
                        fm = re.search(r"([\d\.]+)\s*fps(?:,\s*avg\s*([\d\.]+)\s*fps)?", st_s)
                        em = re.search(r"ETA ([\w\d]+)", st_s)
                        f_cur = float(fm.group(1)) if fm else 0.0
                        f_avg = float(fm.group(2)) if (fm and fm.group(2)) else f_cur
                        eta_s = wc.parse_hb_eta_to_seconds(em.group(1) if em else "")
                        elap = ct - e_t0

                        with jobs_lock:
                            if job_id in active_jobs:
                                active_jobs[job_id]["progress"] = prog
                                active_jobs[job_id]["fps_current"] = f_cur
                                active_jobs[job_id]["fps_avg"] = f_avg
                                active_jobs[job_id]["speed_mbps"] = 0.0
                                active_jobs[job_id]["elapsed_sec"] = int(elap)
                                active_jobs[job_id]["eta_sec"] = eta_s
                                active_jobs[job_id]["transferred_bytes"] = 0
                                active_jobs[job_id]["is_net_fallback"] = bool(fb_net)
                                active_jobs[job_id]["net_fallback_reason"] = fb_reason

                        cur_int_pct = int(prog)
                        if (cur_int_pct > l_pct and ct - l_log >= 20.0) or (ct - l_log >= 300.0):
                            log(wc.T('w_job_progress_fps_avg', job_id, f'{prog:.1f}', f'{f_cur:.1f}', f'{f_avg:.1f}'))
                            l_log = ct
                            l_pct = cur_int_pct

                    if is_job_user_paused(job_id) or (ct - l_chk > 3.0):
                        if _check_cancel(True):
                            wc.kill_process_tree(hb_p)
                            break
                        wc.check_live_pause_and_disk_guard(
                            hb_p, write_dir_to_watch, pause_guard_state,
                            _check_cancel, lambda: is_job_user_paused(job_id),
                            log_fn=log, status_cb=_set_step_msg
                        )
                        l_chk = time.time()

                hb_p.wait()

                if _check_cancel(True):
                    raise InterruptedError("Cancelled")
                if dv_err:
                    raise dv_err

                if hole_hit and is_running:
                    hole_hit = False
                    lpcm_tr = src_audio.again(hbo, lpcm_tr)
                    _set_audio_dev()
                    cmd = _hb_cmd(lpcm_tr)
                    cmd = wc.plan_hw_decode(cmd, gpu_probe)[0] if hwd["used"] else wc.hb_cmd_without_hw_decode(cmd)
                    try:
                        if os.path.isfile(w_dest):
                            os.remove(w_dest)
                    except Exception:
                        pass
                    with jobs_lock:
                        if job_id in active_jobs:
                            active_jobs[job_id]["progress"] = 0.0
                    log(wc.T('w_id_full_assembled_cli', job_id, HB_BINARY_SOURCE, ' '.join(cmd)))
                    continue

                # Zopakovat s dekódováním na procesoru (kodér grafiky zůstává): dekódování se nerozběhlo – počítač si to pamatuje
                # do nového testu grafiky (C, 2.15.0-dev.13), grafika vynechala snímky, nebo je to o tomto formátu už známo (2.17.0-dev.9)
                hd_why = wc.hw_decode_retry_reason(hwd, hbo, hb_p.returncode, hd_known) if (_hd_try == 0 and is_running) else ""
                if hd_why:
                    hd_ven = wc.GPU_VENDOR_NAMES.get(hwd["vendor"], hwd["vendor"])
                    hd_lost = None
                    if hd_why == "start":
                        log(wc.T('w_id_hwdec_retry_cpu', job_id, hd_ven))
                        if hbo.errors:
                            log(f"ID {job_id}: HandBrake: {' | '.join(hbo.errors)}")
                        if gpu_probe is not None:
                            gpu_probe.note_hwdec_failure(hwd["vendor"], hbo.errors[0] if hbo.errors else "")
                    elif hd_why == "known":
                        log(wc.T('w_id_hwdec_known_lossy', job_id, hd_ven, wc.video_format_label(hbo.dec_fmt)))
                    else:
                        hd_lost = hbo.frames_lost()
                        hd_n, hd_m = wc.hw_decode_lost_estimate(hd_lost)
                        log(wc.T('w_id_hwdec_lost', job_id, hd_ven, hd_n, hd_m, hd_lost["errors"]))
                        job_devs.append({"k": "hwdec_retry", "info": True, "p": {"n": hd_n, "m": hd_m}})
                        _set_devs()
                    cmd = wc.hb_cmd_without_hw_decode(cmd)
                    hwd = dict(hwd, used=False, retried=hd_why, lost=hd_lost)
                    _hd_try = 1
                    try:
                        if os.path.isfile(w_dest):
                            os.remove(w_dest)
                    except Exception:
                        pass
                    with jobs_lock:
                        if job_id in active_jobs:
                            active_jobs[job_id]["progress"] = 0.0
                    log(wc.T('w_id_full_assembled_cli', job_id, HB_BINARY_SOURCE, ' '.join(cmd)))
                    continue
                if hwd.get("lost") and hb_p.returncode == 0 and is_running:
                    # s procesorem je hotovo: vynechala snímky grafika, nebo je poškozený zdroj?
                    hd_ven = wc.GPU_VENDOR_NAMES.get(hwd["vendor"], hwd["vendor"])
                    hd_res = wc.hw_decode_lost_result(hwd["lost"], hbo)
                    job_devs[:] = [d for d in job_devs if d.get("k") != "hwdec_retry"]
                    if hd_res["who"] == "gpu":
                        log(wc.T('w_id_hwdec_lost_gpu', job_id, hd_ven, hd_res["n"], hd_res["m"]))
                        job_devs.append({"k": "hwdec_lost", "info": True, "p": {"n": hd_res["n"], "m": hd_res["m"]}})
                    elif hd_res["who"] == "source":
                        log(wc.T('w_id_hwdec_lost_source', job_id, hd_res["n"]))
                        job_devs.append({"k": "src_errors", "p": {"n": hd_res["n"]}})
                    else:
                        log(wc.T('w_id_hwdec_lost_same', job_id))
                    if hd_res["remember"] and gpu_probe is not None:
                        gpu_probe.note_hwdec_lossy(hwd["vendor"], hwd["lost"]["fmt"], hd_res["n"], hd_res["m"])
                        log(wc.T('w_id_hwdec_lost_remember', job_id, wc.video_format_label(hwd["lost"]["fmt"])))
                    _set_devs()
                if (hwd.get("retried") == "start" and hb_p.returncode != 0 and is_running and hbo.max_pct <= 0.0
                        and gpu_probe is not None):
                    # ani s procesorem se převod nerozběhl → příčina není v dekódování, paměť zrušit
                    gpu_probe.clear_hwdec_failure(hwd["vendor"])
                    log(wc.T('w_id_hwdec_retry_failed', job_id))
                break

            if hb_p.returncode != 0 and is_running:
                hb_err_msg = hbo.failure_message(hb_p.returncode)
                if pm_done and _pm_try == 0:
                    log(wc.T('w_id_premux_audit_fallback', job_id, hb_err_msg))
                    continue
                raise wc.HandBrakeFailure(hb_err_msg)

            if not is_running:
                break

            if not os.path.exists(w_dest):
                if pm_done and _pm_try == 0:
                    log(wc.T('w_id_premux_audit_fallback', job_id, "Output video file was not created!"))
                    continue
                raise wc.HandBrakeFailure("Output video file was not created!")
            encode_completed_ok = True
            if not (pm_done and _pm_try == 0):
                wc.mark_encoded(active_jobs, jobs_lock, job_id)

            lpcm_tr = src_audio.after(hbo, w_dest, lpcm_tr)

            def _reg_pp(p, _jid=job_id):
                with jobs_lock:
                    if _jid in active_jobs:
                        active_jobs[_jid]["process"] = p

            def _run_ins(cmd_i):
                return wc.run_logged(cmd_i, os.path.join(j_tmp, "audio.log"), register_fn=_reg_pp)

            err_ins = ""
            if lpcm_tr:                                # zvuk ze zdroje do Temp; zdroj pak už není potřeba
                _gap_step(wc.T('w_ins_step_read'))
                err_ins = src_audio.extract(hbo, w_dest, lpcm_tr, j_tmp, _run_ins)
                _gap_step("")
            if not src_relay:
                shutil.rmtree(os.path.join(j_tmp, "SOURCE"), ignore_errors=True)
            if iso_own and (_pm_try == 1 or not pm_done):
                shutil.rmtree(iso_src_d, ignore_errors=True)
            wc.SHARED_SOURCES.release(shared_src_e, job_id)      # zdroj už není potřeba (D-1)
            shared_src_e = None
            pm_tmp_f = os.path.join(j_tmp, "premux_source.mkv")
            if os.path.isfile(pm_tmp_f) and os.path.abspath(pm_tmp_f) != os.path.abspath(w_dest):
                try:
                    os.remove(pm_tmp_f)
                except Exception:
                    pass

            s_rem, s_stat, lpcm_c = 0, "OK", 0
            ff_p, fp_p = jt.get("ffmpeg"), jt.get("ffprobe")

            if ff_p and fp_p and wc.output_is_mkv(w_dest) and not err_ins:
                try:
                    do_cln = auto_clean_empty_subs or auto_extract_forced_subs
                    sub_kinds, f_set = wc.mark_forced_subtitles(w_dest, fp_p, jt.get("mkvpropedit"))
                    m_list, to_rem, n_ass = wc.analyze_subtitle_tracks_packets(ff_p, fp_p, w_dest, do_clean=do_cln, convert_ass=convert_ass, kinds=sub_kinds)
                    if f_set - set(to_rem):
                        log(wc.T('w_id_forced_flag', job_id, len(f_set - set(to_rem))))

                    if to_rem or n_ass:
                        log(wc.T('w_id_post_processing_ffmpeg', job_id, len(to_rem)))
                        t_mkv = wc.choose_safe_postproc_temp_mkv(w_dest, orig_d if not use_relay_mode else "")
                        f_cmd = wc.build_postproc_ffmpeg_cmd(ff_p, w_dest, t_mkv, m_list, to_rem, convert_ass)
                        fp_rc = wc.run_tracked_subprocess(f_cmd, register_fn=_reg_pp)

                        if fp_rc == 0 and os.path.exists(t_mkv):
                            w_dest, moved_out = wc.replace_output(w_dest, t_mkv)
                            if moved_out:
                                use_local_write = False
                            s_rem, s_stat = wc.compute_subtitle_postproc_status(m_list, to_rem, job_node=job_node, auto_extract_forced_subs=auto_extract_forced_subs, kinds=sub_kinds, burn_in_respected=(burn_in_mode == "respect"))
                        else:
                            try:
                                if os.path.exists(t_mkv):
                                    os.remove(t_mkv)
                            except Exception:
                                pass
                            s_stat = "ERROR"
                    else:
                        s_rem, s_stat = wc.compute_subtitle_postproc_status(m_list, set(), job_node=job_node, auto_extract_forced_subs=auto_extract_forced_subs, kinds=sub_kinds, burn_in_respected=(burn_in_mode == "respect"))
                except Exception:
                    s_stat = "ANALYZE_ERR"

            if _check_cancel(False):                   # zrušená při čištění titulků: zbytek úprav už nemá smysl (2.20.0-dev.17)
                raise InterruptedError("Cancelled")
            if lpcm_tr and not err_ins:                # mkvmerge je složí s filmem
                _gap_step(wc.T('w_ins_step_join'))
                t_mkv = wc.choose_safe_postproc_temp_mkv(w_dest, orig_d if not use_relay_mode else "")
                err_ins = src_audio.insert(w_dest, t_mkv, lpcm_tr, _run_ins)
                _gap_step("")
                if not err_ins:
                    w_dest, moved_out = wc.replace_output(w_dest, t_mkv)
                    if moved_out:
                        use_local_write = False
                    lpcm_c = wc.ffmpeg_audio_track_counts(lpcm_tr)[0]   # štítek „LPCM 1:1“ jen pro LPCM/PCM, ne jádro DTS
            if err_ins:
                encode_completed_ok = False
                if _check_cancel(True):
                    raise InterruptedError("Cancelled")
                log(f"ID {job_id}: {err_ins}")
                if pm_done and _pm_try == 0:
                    log(wc.T('w_id_premux_audit_fallback', job_id, err_ins))
                    continue
                raise src_audio.failure(err_ins)

            wc.sync_mkv_audio_titles(w_dest, mkvpropedit_bin=jt.get("mkvpropedit"))
            wc.check_mkv_edits(w_dest)

            audit_ok, audit_detail = wc.verify_output_stream_contract(
                w_dest, job_node, root_item=it, ffprobe_bin=jt.get("ffprobe"), auto_clean_empty_subs=auto_clean_empty_subs,
                burn_in_respected=(burn_in_mode == "respect"), dts_hd_mode=dts_hd_mode, premux_used=pm_done,
                lpcm_tracks=lpcm_tr
            )
            if not audit_ok:
                encode_completed_ok = False
                err_audit_msg = wc.T('w_stream_audit_failed_output', audit_detail)
                log(f"ID {job_id}: {err_audit_msg}")
                if pm_done and _pm_try == 0 and not _check_cancel(False):
                    log(wc.T('w_id_premux_audit_fallback', job_id, audit_detail))
                    continue
                raise wc.OutputCheckFailure(err_audit_msg)
            elif audit_detail == wc.STREAM_AUDIT_SKIPPED:
                log(wc.T('w_id_stream_audit_skipped', job_id))
            else:
                log(wc.T('w_id_output_stream_contract', job_id, audit_detail))
            err_hole_msg = src_audio.finish(w_dest, lpcm_tr, cancel_fn=lambda: _check_cancel(False), step_fn=_gap_step)
            if _check_cancel(False):                   # zrušená úloha: kontrola nedoběhla, film se nesmí dostat do Outputs (2.19.0-dev.7)
                raise InterruptedError("Cancelled")
            if err_hole_msg:
                encode_completed_ok = False
                log(f"ID {job_id}: {err_hole_msg}")
                raise wc.OutputCheckFailure(err_hole_msg)
            _set_audio_dev(hbo)
            # Obraz proti zdroji a slibu HandBrake (2.16.0-dev.29): HDR, barvy, bity, Dolby Vision, HDR10+
            pic = wc.picture_check(hbo, cmd, w_dest, ffprobe_bin=jt.get("ffprobe"),
                                   disc_dv=wc.job_disc_dv(it) if (is_disc and not pm_done) else 0)
            if pic["level"] == "error":
                encode_completed_ok = False
                err_pic_msg = wc.T('w_picture_failed_output', wc.picture_problem_text(pic))
                log(f"ID {job_id}: {err_pic_msg}")
                raise wc.OutputCheckFailure(err_pic_msg)
            if pic["level"] == "warn":
                job_devs.extend(wc.picture_devs(pic))
                log(wc.T('w_id_picture_warn', job_id, wc.picture_label(pic["out"]), wc.picture_problem_text(pic)))
            elif pic["level"] == "ok":
                log(wc.T('w_id_picture_ok', job_id, wc.picture_label(pic["out"])))
            break

        wc.mark_encoded(active_jobs, jobs_lock, job_id)
        if encode_completed_ok and is_running:
            shutil.rmtree(os.path.join(j_tmp, "SOURCE"), ignore_errors=True)
            wc.SHARED_SOURCES.release(shared_src_e, job_id)
            shared_src_e = None

            # zvuk, který začíná pozdě: doplnit ticho (2.18.0-dev.5) – před statistikami, ať odpovídají výslednému souboru
            gap_added = []
            if payload_gap_fill:
                gp = wc.fill_audio_gap(w_dest, jt, j_tmp, cancel_fn=lambda: _check_cancel(False), step_fn=_gap_step,
                                       log_fn=lambda m: log(f"ID {job_id}: {m}"))
                job_devs.extend(gp["devs"])
                gap_added = gp["added"]
                if _check_cancel(False):               # zrušená při doplňování zvuku (2.20.0-dev.17)
                    raise InterruptedError("Cancelled")

            m_stats_ok = False
            if write_mkv_stats:
                m_stats_ok = wc.write_mkv_statistics_tags(w_dest, mkvpropedit_bin=jt.get("mkvpropedit"))
                if m_stats_ok:
                    log(wc.T('w_id_mkv_track_statistics', job_id))
            # Technické údaje o převodu v globálních tazích MKV (2.16.0-dev.3) – chyba převod nezastaví
            if encoding_tags is not None and wc.output_is_mkv(w_dest):
                et_ok, et_msg = wc.write_encoding_tags(w_dest, encoding_tags, cmd, hb_ver_job, ffprobe_bin=jt.get("ffprobe"),
                                                       mkvpropedit_bin=jt.get("mkvpropedit"), hb_bin=jt.get("hbcli"))
                log(wc.T('w_id_encoding_tags' if et_ok else 'w_id_encoding_tags_failed', job_id, et_msg))

            v_out, a_out = wc.probe_media_bitrates(w_dest, ffprobe_bin=jt.get("ffprobe"))
            wc.check_mkv_edits(w_dest)               # rozepsaný film neuložit (2.18.0-dev.4)
            if _check_cancel(False):                   # zrušená při posledních úpravách (2.19.0-dev.7)
                raise InterruptedError("Cancelled")
            o_sz = wc.get_file_size(w_dest)
            dur = time.time() - t0

            is_ineff = (v_in > 0 and v_in != 2500 and v_out >= v_in)
            f_dest_rep = None
            relay_sub = "/".join(out_parts)
            if is_ineff and ineffective_action and ineffective_action != "none":
                f_fn = d_base
                if ineffective_action in ("prefix", "both") and ineffective_prefix and not f_fn.startswith(ineffective_prefix):
                    f_fn = f"{ineffective_prefix}{f_fn}"
                t_odir = os.path.join(out_r, *out_parts)
                if ineffective_action in ("subfolder", "both") and ineffective_subfolder:
                    # složka „ke kontrole“ v kořeni Outputs, uvnitř složka filmu (knihovna ji neuvidí, struktura zůstane)
                    relay_sub = "/".join([ineffective_subfolder] + out_parts)
                    t_odir = os.path.join(out_r, ineffective_subfolder, *out_parts)
                    if not use_relay_mode:
                        wc.make_output_dir(t_odir)
                d_base = f_fn
                orig_d = os.path.normpath(os.path.join(t_odir, f_fn))
                tmp_orig_d = orig_d + ".tmp"
                f_dest_rep = orig_d
                log(wc.T('w_id_output_bitrate_source_2', job_id, v_in, v_out, orig_d))

            complete_pl = {
                "version": CURRENT_VERSION,
                "src_size_bytes": int(src_sz),
                "out_size_bytes": int(o_sz),
                "duration_sec": int(round(dur)),
                "subs_removed": int(s_rem),
                "subs_status": s_stat,
                "v_bitrate_in_kbps": int(v_in),
                "a_bitrate_in_kbps": int(a_in),
                "v_bitrate_out_kbps": int(v_out),
                "a_bitrate_out_kbps": int(a_out),
                "mkv_stats_written": bool(m_stats_ok),
                "lpcm_tracks_muxed": int(lpcm_c),
                "premux_applied": bool(pm_done),
                "premux_status": pm_stat,
                "final_dest_path": f_dest_rep,
                "devs": list(job_devs),               # odchylky od Nastavení (2.16.0-dev.14, R5)
                "out_tracks": wc.with_picture(wc.output_tracks(w_dest, ffprobe_bin=jt.get("ffprobe"), gap_added=gap_added), pic),   # skutečné stopy (2.16.0-dev.18, N9) a obraz (dev.29)
            }

            if use_local_write:
                if not use_relay_mode:
                    recheck_shares()
                    if not outputs_direct():             # Outputs mezitím zmizelo: hotový film nečeká, odnese ho Manager
                        use_relay_mode = True
                        log(wc.T('w_id_outputs_by_manager', job_id))
                slot_allowed = True
                hold_reason = ""
                try:
                    ru = api_request(
                        "POST", f"{MANAGER_URL}/api/jobs/{job_id}/request_upload",
                        json={"worker_name": WORKER_NAME, "out_size_bytes": int(o_sz), "force": False},
                        timeout=8
                    )
                    if ru.status_code == 200:
                        rd = ru.json()
                        slot_allowed = bool(rd.get("allowed", True))
                        hold_reason = rd.get("reason") or ""
                except Exception:
                    pass

                meta_obj = {
                    "job_id": job_id,
                    "job_temp_dir": j_tmp,
                    "w_dest": w_dest,
                    "orig_d": orig_d,
                    "out_size_bytes": int(o_sz),
                    "use_relay_output": use_relay_mode,
                    "relay_subfolder": relay_sub,
                    "complete_payload": complete_pl
                }
                if not slot_allowed:
                    log(wc.T('w_id_storage_guard_target_2', job_id, hold_reason))
                    wc.save_held_job_meta(j_tmp, meta_obj)
                    with held_lock:
                        held_jobs[job_id] = meta_obj
                    keep_temp_for_disk_hold = True
                    return

                # Před zahájením kopírování uložíme held_job_meta.json jako pojistku proti pádu/restartu uprostřed přenosu
                saved_meta_obj = meta_obj
                wc.save_held_job_meta(j_tmp, meta_obj)

                try:
                    api_request("POST", f"{MANAGER_URL}/api/jobs/{job_id}/copying", timeout=5)
                except Exception:
                    pass

                last_cpy_log = [0.0, -1]

                def _on_cpy_prog(prog, spd, copied_b, elap_s, now_t):
                    with jobs_lock:
                        if job_id in active_jobs:
                            active_jobs[job_id]["progress"] = prog
                            active_jobs[job_id]["fps_current"] = 0.0
                            active_jobs[job_id]["fps_avg"] = 0.0
                            active_jobs[job_id]["speed_mbps"] = round(spd, 2)
                            active_jobs[job_id]["transferred_bytes"] = copied_b
                            active_jobs[job_id]["src_size_bytes"] = o_sz
                            active_jobs[job_id]["elapsed_sec"] = elap_s
                    if int(prog) >= last_cpy_log[1] + 5 and now_t - last_cpy_log[0] > 5.0:
                        log(wc.T('w_copying_outputs_mb_s_2', f'{prog:.1f}', f'{spd:.1f}'))
                        last_cpy_log[0] = now_t
                        last_cpy_log[1] = int(prog)

                try:
                    if use_relay_mode:
                        log(wc.T('w_job_uploading_finished_video', job_id))
                        rel_res = wc.relay_upload_output_to_manager(
                            MANAGER_URL, job_id, WORKER_NAME, w_dest, d_base, relay_sub, _check_cancel, _on_cpy_prog, log_fn=log
                        )
                        if rel_res.get("final_dest_path"):
                            complete_pl["final_dest_path"] = rel_res["final_dest_path"]
                        log(wc.T('w_job_http_relay_upload', job_id))
                    else:
                        log(wc.T('w_job_encoding_finished_moving', job_id))
                        wc.make_output_dir(os.path.dirname(orig_d))
                        wc.copy_path_with_progress(w_dest, tmp_orig_d, o_sz, _check_cancel, _on_cpy_prog)
                        final_d = wc.place_output_file(tmp_orig_d, orig_d, job_id)
                        if final_d != orig_d:
                            log(wc.T('w_out_saved_new_name', job_id, os.path.basename(orig_d), os.path.basename(final_d)))
                            complete_pl["final_dest_path"] = final_d
                        meta_obj["final_d"] = final_d          # pád před potvrzením → held smyčka soubor znovu nekopíruje
                        wc.save_held_job_meta(j_tmp, meta_obj)
                        log(wc.T('w_job_finished_saved_as', job_id))
                except OSError as ose:
                    try:
                        if os.path.exists(tmp_orig_d):
                            os.remove(tmp_orig_d)
                    except Exception:
                        pass
                    if ose.errno == errno.ENOSPC or "No space left" in str(ose):
                        h_msg = wc.T('w_out_disk_space_while', ose)
                        log(f"ID {job_id} [Storage Guard]: {h_msg}")
                        meta_obj = {
                            "job_id": job_id,
                            "job_temp_dir": j_tmp,
                            "w_dest": w_dest,
                            "orig_d": orig_d,
                            "out_size_bytes": int(o_sz),
                            "use_relay_output": use_relay_mode,
                            "relay_subfolder": relay_sub,
                            "complete_payload": complete_pl
                        }
                        wc.save_held_job_meta(j_tmp, meta_obj)
                        with held_lock:
                            held_jobs[job_id] = meta_obj
                        try:
                            api_request(
                                "POST", f"{MANAGER_URL}/api/jobs/{job_id}/waiting_disk",
                                json={
                                    "worker_name": WORKER_NAME, "out_size_bytes": int(o_sz),
                                    "src_size_bytes": int(src_sz), "v_bitrate_in_kbps": int(v_in),
                                    "a_bitrate_in_kbps": int(a_in), "v_bitrate_out_kbps": int(v_out),
                                    "a_bitrate_out_kbps": int(a_out), "reason": h_msg
                                }, timeout=5
                            )
                        except Exception:
                            pass
                        keep_temp_for_disk_hold = True
                        return
                    raise
            else:
                wc.make_output_dir(os.path.dirname(orig_d))
                # záznam jako u přenosu z Temp: výpadek složky nebo konec workeru před potvrzením film nezahodí (2.19.0-dev.7)
                saved_meta_obj = {"job_id": job_id, "job_temp_dir": j_tmp, "w_dest": w_dest, "orig_d": orig_d, "out_size_bytes": int(o_sz),
                                  "use_relay_output": use_relay_mode, "relay_subfolder": relay_sub, "complete_payload": complete_pl}
                wc.save_held_job_meta(j_tmp, saved_meta_obj)
                if os.path.abspath(w_dest) != os.path.abspath(orig_d):
                    final_d = wc.place_output_file(w_dest, orig_d, job_id)
                    if final_d != orig_d:
                        log(wc.T('w_out_saved_new_name', job_id, os.path.basename(orig_d), os.path.basename(final_d)))
                        complete_pl["final_dest_path"] = final_d
                    w_dest = final_d
                    saved_meta_obj.update(w_dest=final_d, final_d=final_d)
                    wc.save_held_job_meta(j_tmp, saved_meta_obj)
                else:
                    wc.share_output(w_dest)
                log(wc.T('w_job_finished_renamed_clean', job_id))

            confirmed = False
            while is_running:
                try:
                    r = api_request("POST", f"{MANAGER_URL}/api/jobs/{job_id}/complete", json=complete_pl, timeout=5)
                    if r.status_code == 200 or wc.is_own_manager_refusal(r):
                        confirmed = True
                        break
                    _shutdown_event.wait(5)
                except Exception:
                    _shutdown_event.wait(5)
            if not confirmed and saved_meta_obj:
                # worker končí dřív, než Manager dokončení potvrdil: záznam v Temp zůstane a potvrdí se po startu
                keep_temp_for_disk_hold = True

    except InterruptedError:
        if saved_meta_obj and not is_running and w_dest and os.path.isfile(w_dest):
            # worker končí uprostřed ukládání hotového filmu (2.16.0-dev.19): film zůstane v Temp a po dalším startu se
            # uloží – dřív se smazal a film se převáděl znovu
            log(wc.T('w_finished_kept_for_restart', job_id))
            keep_temp_for_disk_hold = True
        else:
            log(wc.T('w_job_cleanly_cancelled_temp', job_id))
    except Exception as e:
        if not is_job_cancelled(job_id):
            away = bool(saved_meta_obj) and wc.held_in_place(w_dest, j_tmp) and not os.path.isfile(w_dest) and not outputs_direct()     # hotový film leží ve složce, která právě vypadla
            if encode_completed_ok and w_dest and not isinstance(e, wc.OutputCheckFailure) and (away or os.path.isfile(w_dest) and os.path.getsize(w_dest) > 256 * 1024):
                o_sz = saved_meta_obj["out_size_bytes"] if away else os.path.getsize(w_dest)
                h_msg = wc.T('w_encoding_finished_but_post', e, f'{o_sz / 1024 ** 3:.1f}')
                log(f"ID {job_id} [RESCUE]: {h_msg}")
                if isinstance(saved_meta_obj, dict) and saved_meta_obj.get("complete_payload"):
                    meta_obj = dict(saved_meta_obj)
                    meta_obj["out_size_bytes"] = int(o_sz)
                else:
                    meta_obj = {
                        "job_id": job_id,
                        "job_temp_dir": j_tmp,
                        "w_dest": w_dest,
                        "orig_d": orig_d or os.path.join(get_linux_outputs_dir(), os.path.basename(w_dest)),
                        "out_size_bytes": int(o_sz),
                        "use_relay_output": use_relay_mode,
                        "relay_subfolder": "/".join(out_parts),
                        "complete_payload": {
                            "version": CURRENT_VERSION,
                            "src_size_bytes": int(src_sz),
                            "out_size_bytes": int(o_sz),
                            "duration_sec": int(round(time.time() - t0)),
                            "subs_removed": 0,
                            "subs_status": "OK",
                            "v_bitrate_in_kbps": int(v_in),
                            "a_bitrate_in_kbps": int(a_in),
                            "v_bitrate_out_kbps": 0,
                            "a_bitrate_out_kbps": 0,
                            "mkv_stats_written": False,
                            "lpcm_tracks_muxed": 0,
                            "premux_applied": bool(pm_done),
                            "premux_status": pm_stat,
                            "final_dest_path": None
                        }
                    }
                wc.save_held_job_meta(j_tmp, meta_obj)
                with held_lock:
                    held_jobs[job_id] = meta_obj
                try:
                    api_request(
                        "POST", f"{MANAGER_URL}/api/jobs/{job_id}/waiting_disk",
                        json={"worker_name": WORKER_NAME, "out_size_bytes": int(o_sz), "src_size_bytes": int(src_sz), "reason": h_msg},
                        timeout=5
                    )
                except Exception:
                    pass
                keep_temp_for_disk_hold = True
            else:
                if isinstance(e, wc.DolbyVisionLost):
                    log(wc.T('w_id_no_dv_' + e.why, job_id, e.profile))
                else:
                    log(wc.T('w_critical_error_job', job_id, e))
                try:
                    api_request("POST", f"{MANAGER_URL}/api/jobs/{job_id}/error", json=wc.job_error_body(e, net_src, CURRENT_VERSION), timeout=5)
                except Exception:
                    pass
    finally:
        try:
            wc.SHARED_SOURCES.release(shared_src_e, job_id)      # sdílenou kopii zdroje pustit vždy (i při chybě a zrušení)
            wc.clear_pending_audio_titles(w_dest)
            if not keep_temp_for_disk_hold:
                try:
                    if os.path.exists(j_tmp):
                        shutil.rmtree(j_tmp, ignore_errors=True)
                except Exception:
                    pass
                wc.drop_held_output({"w_dest": w_dest, "job_temp_dir": j_tmp})
                for _lo in (tmp_orig_d, (orig_d + ".clean.tmp.mkv") if orig_d else "", *wc.insert_leftovers(orig_d)):
                    try:
                        if _lo and os.path.exists(_lo):
                            os.remove(_lo)
                    except Exception:
                        pass
        finally:
            with jobs_lock:
                active_jobs.pop(job_id, None)
            force_update_check = True


_held_restored_once = False


def restore_held_jobs_on_startup():
    global _held_restored_once
    if _held_restored_once:
        return
    _held_restored_once = True
    os.makedirs(LOCAL_TEMP_DIR, exist_ok=True)
    loaded = wc.load_persisted_held_jobs(LOCAL_TEMP_DIR)
    if loaded:
        with held_lock:
            held_jobs.update(loaded)
        for jid, meta in loaded.items():
            cp = meta.get("complete_payload") or {}
            log(wc.T('w_restoring_held_completed_job', jid, meta.get('w_dest')))
            try:
                rw = api_request(
                    "POST", f"{MANAGER_URL}/api/jobs/{jid}/waiting_disk",
                    json={
                        "worker_name": WORKER_NAME,
                        "out_size_bytes": int(meta.get("out_size_bytes") or 0),
                        "src_size_bytes": int(cp.get("src_size_bytes") or 0),
                        "v_bitrate_in_kbps": int(cp.get("v_bitrate_in_kbps") or 0),
                        "a_bitrate_in_kbps": int(cp.get("a_bitrate_in_kbps") or 0),
                        "v_bitrate_out_kbps": int(cp.get("v_bitrate_out_kbps") or 0),
                        "a_bitrate_out_kbps": int(cp.get("a_bitrate_out_kbps") or 0),
                        "reason": wc.T('w_restored_worker_local_hold')
                    }, timeout=5
                )
                if rw.status_code == 200 and rw.json().get("obsolete"):
                    discard_held_jobs_by_ids([jid])
            except Exception:
                pass
    cleanup_temp_dir(on_startup=True)


def check_docker_sock_and_self_heal(act_c: int):
    """
    Když spojení s Dockerem dříve fungovalo a teď je přes 3 minuty mrtvé, worker počká, až nebude
    nic převádět ani nahrávat, a ukončí se. Docker ho podle restart policy (unless-stopped / always /
    on-failure) spustí znovu s novým docker.sock. Bez restart policy jen zapíše návod do logu.
    """
    st = docker_sock_state
    now = time.time()
    if not dsu.docker_sock_available():
        return
    if dsu.docker_sock_responding():
        if not st["ever_ok"] or not st["restart_policy"]:
            try:
                info = dsu.inspect_own_container(user_agent=f"HB-Cluster-Worker/{CURRENT_VERSION}") or {}
                st["restart_policy"] = str(((info.get("HostConfig") or {}).get("RestartPolicy") or {}).get("Name") or "no")
            except Exception:
                pass
        if st["fail_since"]:
            log(wc.T('w_docker_sock_recovered'))
        st["ever_ok"] = True
        st["fail_since"] = 0.0
        return
    if not st["ever_ok"]:
        return
    if not st["fail_since"]:
        st["fail_since"] = now
        return
    if now - st["fail_since"] < DOCKER_SOCK_STALE_AFTER_S:
        return
    can_restart = st["restart_policy"] in ("always", "unless-stopped", "on-failure")
    if not can_restart:
        if now - st["last_note"] > 3600:
            st["last_note"] = now
            log(wc.T('w_docker_sock_stale_manual'))
        return
    global _updating_or_restarting
    with held_lock:
        busy = act_c > 0 or uploading_held_job_id is not None
        if not busy:
            _updating_or_restarting = True
    if busy:
        if now - st["last_note"] > 3600:
            st["last_note"] = now
            log(wc.T('w_docker_sock_stale_wait'))
        return
    log(wc.T('w_docker_sock_stale_restart'))
    try:
        wc.flush_held_jobs_metadata(held_jobs, held_lock, LOCAL_TEMP_DIR)
    except Exception:
        pass
    time.sleep(8)  # heartbeat ještě stihne poslat poslední řádky logu do Manageru
    os._exit(75)


def request_update_now():
    """O4: „Aktualizovat teď“ z Manageru – zruší čekání po neúspěchu a hned zkusí aktualizaci."""
    global update_blocked_until, update_block_reason, force_update_check
    if update_blocked_until > time.time() or update_retry_state:
        log(wc.T('w_update_now_requested'))
    wc.update_retry_reset(update_retry_state)
    update_blocked_until = 0.0
    update_block_reason = ""
    force_update_check = True


def evaluate_update_attempt_on_start():
    """O1: jak dopadla poslední aktualizace (záznam v /data/update_attempt.json)."""
    global update_blocked_until, update_block_reason, update_attempt_clear_at
    if not dsu:
        return
    cur_img = ""
    if dsu.docker_sock_available():
        try:
            cur_img = str(dsu.get_own_image_info(user_agent=f"HB-Cluster-Worker/{CURRENT_VERSION}").get("id") or "")
        except Exception:
            cur_img = ""
    state, rec, res = dsu.evaluate_update_attempt(WORKER_DATA_DIR, CURRENT_VERSION, cur_img)
    if state == "updated":
        log(wc.T('w_update_done', rec.get("from") or "?", CURRENT_VERSION))
        update_attempt_clear_at = time.time() + dsu.UPDATE_ATTEMPT_KEEP_S
    elif state == "failed":
        until = float(rec.get("ts") or 0) + dsu.UPDATE_RETRY_AFTER_ROLLBACK_S
        if until <= time.time():
            dsu.clear_update_attempt(WORKER_DATA_DIR)
            return
        reason = str(res.get("reason") or "") or wc.T('w_update_reason_unknown')
        update_retry_state.update({"target": str(rec.get("to") or ""), "fails": 2, "reason": "rollback",
                                   "detail": reason[:300], "until": until})
        update_blocked_until, update_block_reason = until, "rollback"
        log(wc.T('w_update_rolled_back', rec.get("to") or "?", reason, CURRENT_VERSION, wc.fmt_retry_time(until)))
        for ln in list(res.get("log_tail") or [])[-12:]:
            log(f"  | {ln}")
    elif state == "stale":
        dsu.clear_update_attempt(WORKER_DATA_DIR)


def note_update_failure(target: str, reason: str, short_s: float, detail: str = "") -> float:
    """Neúspěch aktualizace: 1. → short_s, 2. stejné verze → 6 h (O4). Vrací čas dalšího pokusu."""
    global update_blocked_until, update_block_reason
    update_blocked_until = wc.update_retry_note(update_retry_state, target, reason, short_s, detail=detail)
    update_block_reason = reason
    return update_blocked_until


def write_ready_marker():
    """O1: „naběhl jsem“ pro pomocníka aktualizace (ověřuje nový kontejner 60 s)."""
    if not dsu:
        return
    try:
        with open(dsu.WORKER_READY_FILE, "w", encoding="utf-8") as f:
            f.write(f"{CURRENT_VERSION} {int(time.time())}\n")
    except Exception:
        pass


# ------------------------------------------------------------------------------ servisní úlohy (2.16.0-dev.6)
svc_runner = None


def svc_state() -> dict:
    """Stav workeru pro servisní úlohy (worker_core.ServiceTaskRunner): sken Nových úloh místo Manageru."""
    with jobs_lock:
        busy = bool(active_jobs)
    with held_lock:
        busy = busy or uploading_held_job_id is not None
    hyb = wc.detect_cpu_topology()
    eff = resolve_linux_power_mode(current_power_mode, hyb)
    night = str(current_power_mode or "").upper() == "NIGHT" and eff != "FULL"
    direct = bool(handshake_status.get("verified") and handshake_status.get("inputs_ok")) and not is_http_relay_active()
    return {"ok": bool(is_running and not _updating_or_restarting and MANAGER_URL), "busy": busy, "direct": direct,
            "hb": str(cached_diagnostics.get("hb_version") or ""), "night": night,
            "cpus": wc.power_mode_cpus(eff, INITIAL_ALLOWED_CPUS, hyb, current_custom_cores),
            "hb_bin": HANDBRAKE_CLI, "ffmpeg_bin": FFMPEG_CLI or "", "inputs": get_linux_inputs_dir(),
            "outputs": get_linux_outputs_dir(), "version": CURRENT_VERSION,
            "out_direct": bool(handshake_status.get("verified") and handshake_status.get("outputs_ok")) and not is_http_relay_active()}


def _hand_get(jid: int):
    """Podržený hotový film k předání jinému workeru (worker_core.HandOver); None = nemá ho, nebo ho právě ukládá."""
    with held_lock:
        return dict(held_jobs[jid]) if jid in held_jobs and jid != uploading_held_job_id else None


def _hand_add(jid: int, meta: dict, peer: str):
    """Převzatý hotový film: od teď ho drží a později uloží tenhle worker."""
    with held_lock:
        held_jobs[jid] = meta


def start_service_tasks():
    global svc_runner
    try:
        svc_runner = wc.ServiceTaskRunner(
            lambda: MANAGER_URL, lambda: WORKER_NAME, svc_state, lambda: LOCAL_TEMP_DIR, log_fn=log,
            source_view_fn=hb_source_view,
            tools_acquire_fn=lambda k: (TOOLS.acquire(k, _tool_globals), TOOLS.job_paths(k, _tool_globals))[1],
            tools_release_fn=TOOLS.release, api_fn=api_request, held={"get": _hand_get, "add": _hand_add})
        svc_runner.start()
    except Exception as e:
        log(f"[SVC] {e}")


def worker_loop():
    global is_running, force_update_check, manager_reachable, update_blocked_until, update_block_reason
    global update_attempt_clear_at
    os.makedirs(LOCAL_TEMP_DIR, exist_ok=True)
    evaluate_update_attempt_on_start()
    sync_and_resolve_hb_binary()
    collect_diagnostics()
    sample_telemetry()
    perform_storage_handshake()                      # výsledek zapíše do logu ten, kdo ho zjistí první (nebo už heartbeat_loop)
    restore_held_jobs_on_startup()
    log(wc.T('w_hb_cluster_worker_linux', CURRENT_VERSION, wc.CURRENT_VERSION, cached_diagnostics.get('hb_version'), HB_BINARY_SOURCE, cached_diagnostics.get('x265_version'), get_effective_cpu_cores(), LOCAL_TEMP_DIR))
    s_uid, s_gid, s_mask, s_bad = wc.share_env()                 # PUID, PGID, UMASK: čí budou hotové filmy v Outputs (2.20.0-dev.14)
    if s_bad:
        log(wc.T('share_bad', ', '.join(s_bad)))
    if s_uid >= 0 or s_gid >= 0 or s_mask is not None:
        log(wc.T('share_owner', s_uid if s_uid >= 0 else os.geteuid(), s_gid if s_gid >= 0 else os.getegid(), f"{s_mask:03o}" if s_mask is not None else '–'))
    l_clean = time.time()
    l_upd = 0
    l_diag = time.time()
    upd_pend = False
    upd_target = ""
    write_ready_marker()

    while is_running:
        ct = time.time()
        if ct - l_diag > 60:
            collect_diagnostics()
            l_diag = ct
        if update_attempt_clear_at and ct >= update_attempt_clear_at:
            update_attempt_clear_at = 0.0
            dsu.clear_update_attempt(WORKER_DATA_DIR)   # nová verze běží 5 min – záznam o pokusu už netřeba

        with jobs_lock:
            act_c = len(active_jobs)
        held_ids = get_held_job_ids()

        if ct - l_clean > 300:
            if act_c == 0 and uploading_held_job_id is None:
                cleanup_temp_dir()
            cleanup_tool_leftovers()                 # i za převodu – používané složky pozná (vytížený worker by neuklízel nikdy)
            perform_storage_handshake(force_log=False)
            l_clean = ct

        if dsu and ct - docker_sock_state["last_check"] > 60:
            docker_sock_state["last_check"] = ct
            check_docker_sock_and_self_heal(act_c)

        if force_update_check or (ct - l_upd > 30):
            force_update_check = False
            sync_and_resolve_hb_binary()   # nová sada se stáhne i během převodů (běžící převody mají svou složku)
            collect_diagnostics()
            try:
                rv = api_request("GET", f"{MANAGER_URL}/api/update/version", timeout=5)
                if rv.status_code == 200:
                    if not manager_reachable:
                        # Spojení obnovené i během čekání na aktualizaci (bod 8.36) – dřív to zapsal jen dotaz na
                        # další úlohu, který worker čekající na konec převodu nevolá, takže v logu „obnoveno“ chybělo;
                        # totéž co po obnovení spojení dotazem na úlohu (překlady, ověření úložiště)
                        manager_reachable = True
                        wc.sync_locales_from_manager(MANAGER_URL, log)
                        log(wc.T('w_connection_hb_cluster_manager', MANAGER_URL))
                        perform_storage_handshake(force_log=False)
                    vd = rv.json()
                    if vd.get("ui_lang"):
                        sync_worker_lang(vd.get("ui_lang"))
                    lv = vd.get("version")
                    if lv and lv != CURRENT_VERSION:
                        upd_pend = True
                        upd_target = str(lv)
            except Exception:
                pass
            l_upd = ct

        if upd_pend and time.time() < update_blocked_until:
            upd_pend = False

        if upd_pend:
            global _updating_or_restarting
            with held_lock:
                can_start_upd = (act_c == 0 and uploading_held_job_id is None)
                if can_start_upd:
                    _updating_or_restarting = True
            if can_start_upd:
                try:
                    log(wc.T('w_new_version_detected_server_2'))
                    wc.flush_held_jobs_metadata(held_jobs, held_lock, LOCAL_TEMP_DIR)
                    # v2.11.2: Žádné stahování .py skriptů ani os.execv. Linux Worker se
                    # aktualizuje výhradně výměnou Docker obrazu z GHCR přes docker.sock.
                    # O1: nový obraz se nejdřív zkusmo načte (--selftest), pomocník nový kontejner 60 s ověří
                    # a když nenaběhne, vrátí tento; o pokusu ví záznam v /data/update_attempt.json.
                    worker_image = get_worker_image()
                    res = dsu.trigger_self_recreate(
                        worker_image, log_fn=log,
                        user_agent=f"HB-Cluster-Worker/{CURRENT_VERSION}", stop_timeout=20,
                        selftest_cmd=["python", os.path.abspath(__file__), "--selftest"],
                        attempt_dir=WORKER_DATA_DIR, current_version=CURRENT_VERSION, verify_role="worker",
                        progress_fn=wc.ota_progress_from_docker,
                    ) if dsu else {"ok": False, "reason": "no_docker_sock"}
                    if res.get("ok"):
                        wc.set_ota_progress("restart")
                        log(wc.T('w_docker_recreate_started', worker_image, res.get("version") or "?"))
                        # Pomocník tento kontejner do pár sekund zastaví. Když se do 2 min nic nestane, nepovedlo se.
                        t_wait = time.time()
                        while is_running and time.time() - t_wait < 120:
                            time.sleep(2)
                        if not is_running:
                            continue
                        dsu.clear_update_attempt(WORKER_DATA_DIR)
                        nxt = note_update_failure(res.get("version") or upd_target, "helper_failed", 900)
                        log(wc.T('w_update_recreate_failed', "helper", wc.T('w_update_helper_no_effect'), wc.fmt_retry_time(nxt)))
                        upd_pend = False
                        continue
                    rsn = str(res.get("reason") or "error")
                    if rsn == "no_docker_sock":
                        update_retry_state.update({"target": upd_target, "fails": 1, "reason": rsn, "detail": "", "until": time.time() + 6 * 3600})
                        update_blocked_until = update_retry_state["until"]
                        update_block_reason = "no_docker_sock"
                        log(wc.T('w_update_needs_docker_sock', worker_image))
                    elif rsn == "image_unchanged":
                        nxt = note_update_failure(upd_target, rsn, 600)
                        log(wc.T('w_update_image_not_published', worker_image, wc.fmt_retry_time(nxt)))
                    elif rsn == "selftest_failed":
                        nxt = note_update_failure(res.get("version") or upd_target, rsn, 900, detail=res.get("detail") or "")
                        log(wc.T('w_update_selftest_failed', res.get("version") or "?", res.get("detail") or "?", wc.fmt_retry_time(nxt)))
                        for ln in list(res.get("log_tail") or [])[-12:]:
                            log(f"  | {ln}")
                    else:
                        nxt = note_update_failure(upd_target, rsn, 900, detail=res.get("detail") or "")
                        log(wc.T('w_update_recreate_failed', rsn, res.get("detail") or "", wc.fmt_retry_time(nxt)))
                    upd_pend = False
                    continue
                except Exception as e_upd:
                    # S4 (2.16.0-dev.16, AUD-2.1): neočekávaná chyba při aktualizaci (Docker, soubor s úlohami…) nesmí
                    # shodit celý worker – Docker by ho s restart: unless-stopped spouštěl dokola. Zapíše se čekání
                    # po neúspěchu (1. pokus za 15 min, opakovaný neúspěch téže verze 6 h) jako u ostatních chyb.
                    det = f"{type(e_upd).__name__}: {e_upd}"[:300]
                    nxt = note_update_failure(upd_target, "error", 900, detail=det)
                    log(wc.T('w_update_recreate_failed', "error", det, wc.fmt_retry_time(nxt)))
                    upd_pend = False
                    continue
                finally:
                    if is_running:
                        _updating_or_restarting = False
                        wc.set_ota_progress()                # aktualizace se nespustila – ve Frontě Manageru už neběží
            else:
                time.sleep(5)
                continue

        try:
            st_data = sample_telemetry()
            with jobs_lock:
                r_ids = list(active_jobs.keys())
            st_ok = storage_ready()
            prms = {
                "worker_name": WORKER_NAME,
                "version": CURRENT_VERSION,
                "running": json.dumps(r_ids),
                "held": json.dumps(held_ids),
                "telemetry": json.dumps(st_data),
                "storage_ok": "true" if st_ok else "false"
            }
            if time.time() < update_blocked_until:
                prms["update_blocked"] = "true"

            resp = api_request("GET", f"{MANAGER_URL}/api/jobs/next", params=prms, timeout=20)
            if resp.status_code == 200:
                if not manager_reachable:
                    manager_reachable = True
                    wc.sync_locales_from_manager(MANAGER_URL, log)
                    log(wc.T('w_connection_hb_cluster_manager', MANAGER_URL))
                    perform_storage_handshake(force_log=False)
                d = resp.json()
                if d.get("cleanup_held_job_ids"):
                    discard_held_jobs_by_ids(d.get("cleanup_held_job_ids"), d.get("handed_to"))
                if d.get("ui_lang"):
                    sync_worker_lang(d.get("ui_lang"))
                if d.get("update_now"):
                    request_update_now()
                if d.get("gpu_retest") and gpu_probe is not None:
                    gpu_probe.request_retest()
                if gpu_probe is not None:
                    gpu_probe.set_qsv_low_power(d.get("qsv_low_power"))   # test grafiky jako úlohy (2.15)
                if d.get("update_required") and time.time() >= update_blocked_until:
                    upd_pend = True
                    upd_target = str(d.get("target_version") or upd_target)
                    continue
                rg = int(d.get("binary_generation") or 0)
                if rg and rg != TOOLS.current_gen():
                    force_update_check = True   # „Stáhnout znovu“ na Manageru → hned čerstvé nástroje (nová složka)
                apply_power_from_manager(d)
                if d.get("job_id"):
                    jid = d["job_id"]
                    j_pl = d.get("payload") or {}
                    if not st_ok:
                        try:
                            api_request("POST", f"{MANAGER_URL}/api/jobs/{jid}/cancel", json={"worker_name": WORKER_NAME, "reason": "Storage unreachable"}, timeout=5)
                        except Exception:
                            pass
                        continue

                    with jobs_lock:
                        active_jobs[jid] = {
                            "hw_enc": wc.job_hw_encoder_name(j_pl),
                            "progress": 0.0, "fps_current": 0.0, "fps_avg": 0.0, "speed_mbps": 0.0,
                            "elapsed_sec": 0, "eta_sec": 0, "transferred_bytes": 0, "src_size_bytes": 0,
                            "is_net_fallback": False, "net_fallback_reason": "", "v_bitrate_in_kbps": 0, "a_bitrate_in_kbps": 0,
                            "premux_applied": False, "premux_status": "", "step_message": None,
                            "process": None, "cancelled": False, "user_paused": False, "start_after": d.get("start_after")
                        }

                    t = threading.Thread(
                        target=run_job_thread,
                        args=(
                            jid, j_pl, d.get("verified_rel_source", ""), d.get("use_local_temp", True),
                            d.get("staging_mode", "Nikdy"), wc.resolve_ass_srt_mode(d),
                            d.get("auto_clean_empty_subs", True), d.get("auto_extract_forced_subs", False),
                            d.get("write_mkv_stats", True), d.get("lpcm_passthru", True),
                            d.get("smart_premux", False), d.get("ineffective_action", "both"),
                            d.get("ineffective_prefix", "[HIGHER_BITRATE]_"), d.get("ineffective_subfolder", "_HIGHER_BITRATE_THAN_SOURCE"),
                            str(d.get("burn_in_mode") or "separate"),
                            str(d.get("dts_hd_mode") or "keep_both"),
                            d.get("encoding_tags") if isinstance(d.get("encoding_tags"), dict) else None,
                            wc.job_out_dir(d, j_pl), bool(d.get("audio_gap_fill"))
                        ),
                        daemon=True
                    )
                    t.start()
                    time.sleep(1)
                    continue
        except Exception:
            lost = wc.MGR_UPDATE.lost_text(MANAGER_URL, manager_reachable)
            manager_reachable = False
            if lost:
                log(lost)
            look_for_manager()
        time.sleep(5)


def _gpu_job_running() -> bool:
    """Běží úloha na grafice? Test grafiky na ni počká."""
    with jobs_lock:
        return any(jd.get("hw_enc") for jd in active_jobs.values())


def run_selftest() -> int:
    """O1: zkušební načtení této verze. Spouští ho STARÝ worker před aktualizací v dočasném kontejneru
    z nového obrazu (bez sítě a bez svazků). Modul je už celý načtený; ověří se sdílené jádro, překlady
    a to, že se tato verze umí dál aktualizovat. Nic se nespouští."""
    problems = []
    if str(getattr(wc, "CURRENT_VERSION", "")) != CURRENT_VERSION:
        problems.append(f"worker_core {getattr(wc, 'CURRENT_VERSION', '?')} != {CURRENT_VERSION}")
    for fn in ("build_hb_cmd_from_windows_json", "update_retry_note", "update_retry_view", "init_worker_identity",
               "init_manager_binding", "prepare_worker_temp_dir", "T", "GpuProbe", "job_hw_encoder_name", "GpuLoadMonitor",
               "HandBrakeFailure", "OutputCheckFailure", "job_error_phase", "job_range_from_manager"):
        if not callable(getattr(wc, fn, None)):
            problems.append(f"worker_core.{fn} missing")
    if dsu is None:
        problems.append("docker_selfupdate missing")
    else:
        for fn in ("trigger_self_recreate", "run_image_selftest", "evaluate_update_attempt", "write_update_attempt"):
            if not callable(getattr(dsu, fn, None)):
                problems.append(f"docker_selfupdate.{fn} missing")
    for fn in ("worker_loop", "heartbeat_loop", "held_jobs_upload_loop", "process_job_thread", "evaluate_update_attempt_on_start"):
        if not callable(globals().get(fn)):
            problems.append(f"{fn} missing")
    try:
        with open(os.path.join(APP_DIR, "locales.js"), "r", encoding="utf-8-sig") as f:
            if not wc.parse_locales_js_text(f.read()):
                problems.append("locales.js empty")
    except Exception as e:
        problems.append(f"locales.js: {e}")
    if problems:
        print("HB-SELFTEST-FAIL " + "; ".join(problems)[:1500], flush=True)
        return 1
    print(f"{dsu.SELFTEST_OK_MARK} worker {CURRENT_VERSION}", flush=True)
    return 0


if __name__ == "__main__":
    if SELFTEST:
        os._exit(run_selftest())
    restore_held_jobs_on_startup()
    cleanup_tool_leftovers()
    try:
        gpu_probe = wc.GpuProbe(WORKER_DATA_DIR, lambda: (HANDBRAKE_CLI, FFMPEG_CLI, FFPROBE_CLI),
                                busy_fn=_gpu_job_running, log_fn=log)
        gpu_probe.start()
        gpu_load = wc.GpuLoadMonitor(devices_fn=gpu_probe.devices)
        gpu_load.start()
    except Exception as e:
        log(wc.T('w_gpu_probe_error', str(e)[:200]))
    t_hb = threading.Thread(target=heartbeat_loop, daemon=True)
    t_hb.start()
    t_up = threading.Thread(target=held_jobs_upload_loop, daemon=True)
    t_up.start()
    start_service_tasks()
    threading.Thread(target=shutdown_guard, daemon=True, name="hb-shutdown").start()
    try:
        worker_loop()
    finally:
        perform_graceful_shutdown()