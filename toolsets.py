# ==============================================================================
# HB CLUSTER - SADY NÁSTROJŮ (toolsets.py)
# ==============================================================================
"""
Sady nástrojů (2.15). HandBrakeCLI, FFmpeg + FFprobe, MKVToolNix (mkvmerge, mkvpropedit) a 7-Zip staví workflow
.github/workflows/tools.yml a vydává je na GitHubu jako pre-release „tools-RRRR.MM.DD[-N]“:
  hb-tools-<datum>-linux-amd64.tar.xz, -linux-arm64.tar.xz, -windows-x64.zip (nástroje + MANIFEST.json + LICENSES.md),
  tools.json (popis sady: verze, SHA-256 archivů i jednotlivých souborů), SHA256SUMS a archiv zdrojových kódů.

Manager si stáhne jen platformy, které cluster potřebuje (vždy tu svoji a k tomu platformy workerů v clusteru), ověří
SHA-256 archivu i každého souboru a nainstaluje je do /data/binaries/<platforma>/ pod stejnými jmény jako dřív.
Workery si nástroje berou od Manageru beze změny (/api/update/hbcli/info + /api/update/binaries/…, podle MD5).

Která sada:
  - kanál „latest“ (vydání): sada pevně daná verzí Manageru – toolset.json v obrazu (kopie tools.json otestované sady),
  - kanál „dev“: nejnovější sada z GitHubu (kontrola při startu, pak každých 6 h a tlačítkem); přechod automaticky
    jen se zapnutým „Automaticky aktualizovat nástroje“, jinak se jen nabídne,
  - ruční nahrání (bez internetu): sada, kterou by Manager sám nevybral, se „připne“ a Manager ji sám nemění,
    dokud uživatel nevrátí automatický výběr.
Výměna sady je bez výpadku: dokud nejsou všechny potřebné platformy nové sady stažené a ověřené, používá se stará
(i nástroje z 2.14, které postavily workery).

Modul nezná manager_core – napojení (kanál, přepínač, potřebné platformy, log, překlady) dodá configure().
"""
import datetime
import hashlib
import json
import lzma
import os
import re
import shutil
import tarfile
import threading
import time
import zipfile

import requests

GITHUB_REPO = "maseklab/hb-cluster"
GITHUB_API = "https://api.github.com"
GITHUB_WEB = "https://github.com"

SCHEMA = 1
SET_TAG_RE = re.compile(r"^tools-(\d{4})\.(\d{2})\.(\d{2})(?:-(\d{1,3}))?$")
PLATFORMS = ("linux", "linux_arm64", "windows")
PRODUCTS = ("handbrake", "ffmpeg", "mkvtoolnix", "7zip")
# Klíče nástrojů a jména souborů – stejné jako CANONICAL_BINARY_FILENAMES v manager_core.py a scripts/tools/package.py
TOOL_FILES = {
    "linux": {"hbcli": "HandBrakeCLI", "ffmpeg": "ffmpeg", "ffprobe": "ffprobe", "mkvmerge": "mkvmerge",
              "mkvpropedit": "mkvpropedit", "7z": "7zz"},
    "windows": {"hbcli": "HandBrakeCLI.exe", "ffmpeg": "ffmpeg.exe", "ffprobe": "ffprobe.exe", "mkvmerge": "mkvmerge.exe",
                "mkvpropedit": "mkvpropedit.exe", "7z": "7z.exe", "7z_dll": "7z.dll"},
}
TOOL_FILES["linux_arm64"] = dict(TOOL_FILES["linux"])
ARCHIVE_SUFFIX = {"linux": "linux-amd64.tar.xz", "linux_arm64": "linux-arm64.tar.xz", "windows": "windows-x64.zip"}
PLATFORM_LABEL = {"linux": "Linux x86-64", "linux_arm64": "Linux ARM64", "windows": "Windows x64"}
DOC_FILES = ("MANIFEST.json", "LICENSES.md")
_ELF_MACHINE = {"linux": 62, "linux_arm64": 183}   # EM_X86_64, EM_AARCH64

MAX_ARCHIVE_BYTES = 512 * 1024 * 1024
MAX_MEMBER_BYTES = 400 * 1024 * 1024
MAX_META_BYTES = 4 * 1024 * 1024
FREE_SPACE_MARGIN = 64 * 1024 * 1024
CHECK_INTERVAL_S = 6 * 3600          # kanál dev: jak často se ptát GitHubu na novou sadu
MANUAL_CHECK_MIN_S = 30              # tlačítko „Zkontrolovat“ nejvýš jednou za 30 s
RETRY_AFTER_ERROR_S = 15 * 60        # po chybě (GitHub nedostupný, stažení selhalo) další pokus za 15 min
EXTRA_NEED_S = 3600                  # platforma vyžádaná jednorázově (balíček Windows workeru) je potřeba 1 h
INTEGRITY_CHECK_S = 60               # kontrola souborů na disku (velikost / čas změny) nejvýš jednou za minutu
HTTP_TIMEOUT = (15, 60)
DOWNLOAD_TIMEOUT = (15, 120)
DOWNLOAD_ATTEMPTS = 3


class ToolsetError(Exception):
    """Chyba s textem pro uživatele (už přeložený)."""


class _Cfg:
    root = "/data/binaries"
    app_dir = os.path.dirname(os.path.abspath(__file__))
    channel_fn = staticmethod(lambda: "latest")
    auto_fn = staticmethod(lambda: True)
    needed_fn = staticmethod(lambda: ())
    log_fn = staticmethod(lambda msg: None)
    t_fn = staticmethod(lambda key, *args: key + (": " + ", ".join(str(a) for a in args) if args else ""))
    changed_fn = staticmethod(lambda platforms, force=False: None)
    user_agent = "HB-Cluster-Manager"


_cfg = _Cfg()
_lock = threading.RLock()            # stav v paměti (_saved, _rt)
_install_lock = threading.Lock()     # instalace souborů (vlákno na pozadí × ruční nahrání)
_saved = {}
_rt = {}
_extra_need = {}                     # platforma -> do kdy je potřeba (balíček Windows workeru)
_gh_cache = {"etag": "", "releases": None}
_embedded_cache = {"key": None, "meta": None, "error": ""}
_thread = None
_loaded = False


def configure(**kw):
    """root, app_dir, channel_fn, auto_fn, needed_fn, log_fn, t_fn, changed_fn, user_agent."""
    for k, v in kw.items():
        if not hasattr(_Cfg, k):
            raise AttributeError(k)
        setattr(_cfg, k, v)


def _t(key, *args):
    try:
        return str(_cfg.t_fn(key, *args))
    except Exception:
        return key


def _log(msg):
    try:
        _cfg.log_fn(msg)
    except Exception:
        pass


def _now_iso():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ------------------------------------------------------------------------------
# Názvy, cesty, kontroly
# ------------------------------------------------------------------------------
def set_key(tag):
    """Řadicí klíč názvu sady (tools-2026.12.03-2 -> (2026, 12, 3, 2)); None = neplatný název."""
    m = SET_TAG_RE.match(str(tag or ""))
    if not m:
        return None
    return (int(m.group(1)), int(m.group(2)), int(m.group(3)), int(m.group(4) or 0))


def set_stem(tag):
    return "hb-tools-" + str(tag)[len("tools-"):]


def archive_name(tag, platform):
    return f"{set_stem(tag)}-{ARCHIVE_SUFFIX[platform]}"


def platform_from_archive_name(name):
    base = os.path.basename(str(name or "")).strip().lower()
    for p, suf in ARCHIVE_SUFFIX.items():
        if base.endswith("-" + suf):
            return p
    return ""


def release_url(tag):
    return f"{GITHUB_WEB}/{GITHUB_REPO}/releases/tag/{tag}"


def _download_url(tag, name):
    return f"{GITHUB_WEB}/{GITHUB_REPO}/releases/download/{tag}/{name}"


def state_file():
    return os.path.join(_cfg.root, "toolset_state.json")


def cache_dir():
    return os.path.join(_cfg.root, ".toolset")


def platform_dir(platform):
    return os.path.join(_cfg.root, platform)


def embedded_file():
    return os.path.join(_cfg.app_dir, "toolset.json")


def _is_hex64(s):
    return isinstance(s, str) and re.fullmatch(r"[0-9a-f]{64}", s) is not None


def _is_size(v, limit):
    return isinstance(v, int) and not isinstance(v, bool) and 0 < v <= limit


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            b = f.read(1024 * 1024)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def validate_files_map(platform, files):
    errs = []
    if not isinstance(files, dict):
        return ["files: not an object"]
    for tool, fn in TOOL_FILES[platform].items():
        fi = files.get(tool)
        if not isinstance(fi, dict):
            errs.append(f"{tool}: missing")
            continue
        if fi.get("name") != fn:
            errs.append(f"{tool}: name {fi.get('name')!r} != {fn!r}")
        if not _is_hex64(fi.get("sha256")):
            errs.append(f"{tool}: invalid sha256")
        if not _is_size(fi.get("size"), MAX_MEMBER_BYTES):
            errs.append(f"{tool}: invalid size")
    return errs


def validate_set_meta(meta, tag=None):
    """Kontrola tools.json (schema 1). Vrací seznam chyb ([] = v pořádku). Neznámé (budoucí) platformy se přeskočí."""
    if not isinstance(meta, dict):
        return ["not an object"]
    errs = []
    if meta.get("schema") != SCHEMA:
        errs.append(f"unsupported schema {meta.get('schema')!r}")
    st = meta.get("set")
    if not set_key(st):
        errs.append(f"invalid set name {st!r}")
    elif tag and st != tag:
        errs.append(f"set {st} does not match {tag}")
    vers = meta.get("versions")
    if not isinstance(vers, dict) or any(not isinstance(vers.get(p), str) or not vers.get(p) for p in PRODUCTS):
        errs.append("versions incomplete")
    plats = meta.get("platforms")
    if not isinstance(plats, dict) or not any(p in plats for p in PLATFORMS):
        errs.append("no known platform")
        return errs
    for p in PLATFORMS:
        pm = plats.get(p)
        if pm is None:
            continue
        if not isinstance(pm, dict):
            errs.append(f"{p}: not an object")
            continue
        arc = pm.get("archive")
        if not isinstance(arc, dict):
            errs.append(f"{p}: archive missing")
        else:
            if set_key(st) and arc.get("name") != archive_name(st, p):
                errs.append(f"{p}: archive name {arc.get('name')!r}")
            if not _is_hex64(arc.get("sha256")):
                errs.append(f"{p}: archive sha256")
            if not _is_size(arc.get("size"), MAX_ARCHIVE_BYTES):
                errs.append(f"{p}: archive size")
        errs += [f"{p}: {e}" for e in validate_files_map(p, pm.get("files"))]
    return errs


def validate_manifest(man, platform):
    """MANIFEST.json uvnitř archivu platformy."""
    if not isinstance(man, dict):
        return ["not an object"]
    errs = []
    if man.get("schema") != SCHEMA:
        errs.append(f"unsupported schema {man.get('schema')!r}")
    if not set_key(man.get("set")):
        errs.append(f"invalid set name {man.get('set')!r}")
    if man.get("platform") != platform:
        errs.append(f"platform {man.get('platform')!r} != {platform!r}")
    vers = man.get("versions")
    if not isinstance(vers, dict) or any(not isinstance(vers.get(p), str) or not vers.get(p) for p in PRODUCTS):
        errs.append("versions incomplete")
    errs += validate_files_map(platform, man.get("files"))
    return errs


def header_mismatch(platform, path):
    """Spustitelné soubory musí patřit platformě: ELF x86-64 / AArch64 pro Linux, MZ (PE) pro Windows."""
    try:
        with open(path, "rb") as f:
            h = f.read(64)
    except OSError as e:
        return f"cannot read: {e}"
    if platform == "windows":
        return "" if h[:2] == b"MZ" else "not a Windows executable"
    want = _ELF_MACHINE.get(platform)
    if len(h) < 20 or h[:4] != b"\x7fELF":
        return "not a Linux ELF executable"
    if h[4] != 2 or h[5] != 1:
        return "not 64-bit little-endian"
    if int.from_bytes(h[18:20], "little") != want:
        return f"ELF machine {int.from_bytes(h[18:20], 'little')} does not match {platform}"
    return ""


# ------------------------------------------------------------------------------
# Uložený stav (/data/binaries/toolset_state.json)
# ------------------------------------------------------------------------------
def _empty_saved():
    return {"version": 1, "active": None, "source": "", "pinned": False, "platforms": {},
            "github": {"checked_at": 0, "newest": "", "newest_meta": None, "error": "", "attempt_at": 0}}


def _empty_rt():
    return {"busy": False, "phase": "", "platform": "", "set": "", "done": 0, "total": 0, "started_at": 0,
            "error": "", "error_at": 0, "next_attempt_at": 0, "switch_to": "", "force": set(),
            "last_tick": 0, "last_integrity": 0, "damaged": set(), "manual_check_at": 0}


def load_state():
    global _saved, _rt, _loaded
    with _lock:
        st = _empty_saved()
        try:
            with open(state_file(), "r", encoding="utf-8") as f:
                d = json.load(f)
            if isinstance(d, dict):
                for k in st:
                    if k in d:
                        st[k] = d[k]
        except FileNotFoundError:
            pass
        except Exception as e:
            _log(_t("mgr_toolset_state_unreadable", str(e)[:200]))
        if st.get("active") is not None and validate_set_meta(st["active"]):
            st["active"], st["pinned"] = None, False
        if not isinstance(st.get("platforms"), dict):
            st["platforms"] = {}
        st["platforms"] = {p: r for p, r in st["platforms"].items() if p in PLATFORMS and isinstance(r, dict)}
        gh = st.get("github") if isinstance(st.get("github"), dict) else {}
        st["github"] = dict(_empty_saved()["github"], **gh)
        nm = st["github"].get("newest_meta")
        if nm is not None and validate_set_meta(nm):
            st["github"]["newest_meta"], st["github"]["newest"] = None, ""
        _saved = st
        _rt = _empty_rt()
        _loaded = True
        _cleanup_cache(keep_tags=())


def _save():
    with _lock:
        data = json.loads(json.dumps(_saved))
    os.makedirs(_cfg.root, exist_ok=True)
    tmp = state_file() + f".{os.getpid()}.{threading.get_ident()}.tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, sort_keys=True)
            f.flush()
            try:
                os.fsync(f.fileno())
            except OSError:
                pass
        os.chmod(tmp, 0o644)
        os.replace(tmp, state_file())
    except Exception:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def _ensure_loaded():
    if not _loaded:
        load_state()


def _cleanup_cache(keep_tags=()):
    """Úklid po přerušeném stahování / instalaci (rozpracované archivy, složky staging)."""
    cd = cache_dir()
    if not os.path.isdir(cd):
        return
    for name in os.listdir(cd):
        p = os.path.join(cd, name)
        if name in keep_tags:
            continue
        try:
            if os.path.isdir(p):
                shutil.rmtree(p, ignore_errors=True)
            else:
                os.remove(p)
        except OSError:
            pass


# ------------------------------------------------------------------------------
# Sada v obrazu (toolset.json) a GitHub
# ------------------------------------------------------------------------------
def load_embedded():
    """Sada pevně daná verzí (toolset.json vedle main.py). None, když chybí nebo je neplatná."""
    p = embedded_file()
    try:
        st = os.stat(p)
        key = (st.st_mtime_ns, st.st_size)
    except OSError:
        _embedded_cache.update(key=None, meta=None, error="")
        return None
    if _embedded_cache["key"] == key:
        return _embedded_cache["meta"]
    meta, err = None, ""
    try:
        with open(p, "r", encoding="utf-8-sig") as f:
            d = json.load(f)
        errs = validate_set_meta(d)
        if errs:
            err = "; ".join(errs[:5])
        else:
            meta = d
    except Exception as e:
        err = str(e)[:200]
    if err:
        _log(_t("mgr_toolset_embedded_invalid", err))
    _embedded_cache.update(key=key, meta=meta, error=err)
    return meta


def _http_get(url, stream=False, headers=None, timeout=HTTP_TIMEOUT):
    h = {"User-Agent": _cfg.user_agent}
    if headers:
        h.update(headers)
    return requests.get(url, headers=h, timeout=timeout, stream=stream, allow_redirects=True)


def _read_limited(resp, limit):
    data = bytearray()
    for chunk in resp.iter_content(64 * 1024):
        data += chunk
        if len(data) > limit:
            raise ToolsetError(_t("ts_err_too_large", f"{limit // (1024 * 1024)} MB"))
    return bytes(data)


def fetch_set_meta(tag):
    """tools.json sady z vydání na GitHubu (ověřený proti názvu sady)."""
    try:
        with _http_get(_download_url(tag, "tools.json"), stream=True) as r:
            if r.status_code != 200:
                raise ToolsetError(_t("ts_err_github", f"tools.json {tag}: HTTP {r.status_code}"))
            raw = _read_limited(r, MAX_META_BYTES)
    except requests.RequestException as e:
        raise ToolsetError(_t("ts_err_github", str(e)[:200]))
    try:
        meta = json.loads(raw.decode("utf-8-sig"))
    except Exception as e:
        raise ToolsetError(_t("ts_err_meta_invalid", tag, str(e)[:120]))
    errs = validate_set_meta(meta, tag)
    if errs:
        raise ToolsetError(_t("ts_err_meta_invalid", tag, "; ".join(errs[:4])))
    return meta


def _list_releases():
    url = f"{GITHUB_API}/repos/{GITHUB_REPO}/releases?per_page=100"
    h = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
    if _gh_cache.get("etag") and _gh_cache.get("releases") is not None:
        h["If-None-Match"] = _gh_cache["etag"]
    try:
        with _http_get(url, stream=True, headers=h) as r:
            if r.status_code == 304 and _gh_cache.get("releases") is not None:
                return _gh_cache["releases"]
            if r.status_code in (403, 429) and str(r.headers.get("X-RateLimit-Remaining", "")) == "0":
                try:
                    reset = time.strftime("%H:%M", time.localtime(int(r.headers.get("X-RateLimit-Reset") or 0)))
                except Exception:
                    reset = "?"
                raise ToolsetError(_t("ts_err_github_rate", reset))
            if r.status_code != 200:
                raise ToolsetError(_t("ts_err_github", f"HTTP {r.status_code}"))
            raw = _read_limited(r, 16 * 1024 * 1024)
            etag = r.headers.get("ETag") or ""
    except requests.RequestException as e:
        raise ToolsetError(_t("ts_err_github", str(e)[:200]))
    try:
        rels = json.loads(raw.decode("utf-8"))
    except Exception as e:
        raise ToolsetError(_t("ts_err_github", f"invalid JSON: {str(e)[:120]}"))
    if not isinstance(rels, list):
        raise ToolsetError(_t("ts_err_github", "unexpected answer"))
    out = []
    for rel in rels:
        if not isinstance(rel, dict) or rel.get("draft"):
            continue
        tag = rel.get("tag_name")
        if not set_key(tag):
            continue
        names = sorted({str(a.get("name")) for a in (rel.get("assets") or []) if isinstance(a, dict) and a.get("name")})
        out.append({"tag": tag, "assets": names})
    _gh_cache.update(etag=etag, releases=out)
    return out


def github_newest_set():
    """(tag, tools.json) nejnovější kompletní sady na GitHubu. ToolsetError, když GitHub nejde nebo sada není."""
    rels = _list_releases()
    cands = []
    for rel in rels:
        if "tools.json" in rel["assets"]:
            cands.append((set_key(rel["tag"]), rel["tag"], set(rel["assets"])))
    cands.sort(reverse=True)
    last = None
    for _, tag, names in cands[:5]:
        try:
            meta = fetch_set_meta(tag)
        except ToolsetError as e:
            last = e
            continue
        if all(meta["platforms"][p]["archive"]["name"] in names for p in PLATFORMS if p in meta["platforms"]):
            return tag, meta
        last = ToolsetError(_t("ts_err_meta_invalid", tag, "archives missing in the release"))
    raise last or ToolsetError(_t("ts_err_no_set"))


# ------------------------------------------------------------------------------
# Stažení, rozbalení, ověření, instalace
# ------------------------------------------------------------------------------
def _progress(done, total):
    with _lock:
        _rt["done"], _rt["total"] = int(done), int(total)


def _check_free_space(need):
    os.makedirs(_cfg.root, exist_ok=True)
    try:
        free = shutil.disk_usage(_cfg.root).free
    except OSError:
        return
    if free < need + FREE_SPACE_MARGIN:
        raise ToolsetError(_t("ts_err_disk_space", (need + FREE_SPACE_MARGIN) // (1024 * 1024), free // (1024 * 1024)))


def download_archive(tag, platform, pm):
    """Stáhne archiv platformy do /data/binaries/.toolset/<sada>/ a ověří velikost a SHA-256. Vrací cestu."""
    name, exp_sha, exp_size = pm["archive"]["name"], pm["archive"]["sha256"], pm["archive"]["size"]
    d = os.path.join(cache_dir(), tag)
    os.makedirs(d, exist_ok=True)
    dst = os.path.join(d, name)
    if os.path.isfile(dst) and os.path.getsize(dst) == exp_size and sha256_file(dst) == exp_sha:
        return dst
    files_total = sum(int(f["size"]) for f in pm["files"].values())
    _check_free_space(exp_size + files_total)
    url = _download_url(tag, name)
    tmp = dst + ".part"
    last = None
    for attempt in range(DOWNLOAD_ATTEMPTS):
        try:
            with _http_get(url, stream=True, timeout=DOWNLOAD_TIMEOUT) as r:
                if r.status_code != 200:
                    raise ToolsetError(_t("ts_err_download", name, f"HTTP {r.status_code}"))
                h = hashlib.sha256()
                n = 0
                _progress(0, exp_size)
                with open(tmp, "wb") as f:
                    for chunk in r.iter_content(1024 * 1024):
                        if not chunk:
                            continue
                        n += len(chunk)
                        if n > exp_size:
                            raise ToolsetError(_t("ts_err_download", name, "larger than expected"))
                        h.update(chunk)
                        f.write(chunk)
                        _progress(n, exp_size)
            if n != exp_size:
                raise ToolsetError(_t("ts_err_download", name, f"{n} of {exp_size} B"))
            if h.hexdigest() != exp_sha:
                raise ToolsetError(_t("ts_err_archive_hash", tag))
            os.replace(tmp, dst)
            return dst
        except requests.RequestException as e:
            last = ToolsetError(_t("ts_err_download", name, str(e)[:200]))
        except OSError as e:
            last = ToolsetError(_t("ts_err_download", name, str(e)[:200]))
        except ToolsetError as e:
            last = e
        try:
            os.remove(tmp)
        except OSError:
            pass
        if attempt + 1 < DOWNLOAD_ATTEMPTS:
            time.sleep(min(20, 5 * (attempt + 1)))
    try:
        os.rmdir(d)          # prázdná složka sady (jiné archivy téže sady, už stažené v pořádku, v ní zůstanou)
    except OSError:
        pass
    raise last


def extract_archive(path, platform, dest_dir, expect_files=None):
    """Rozbalí archiv platformy do prázdné složky dest_dir a ověří obsah: jen očekávané soubory (bez podsložek a odkazů),
    MANIFEST.json platný a pro tuto platformu, každý nástroj sedí na MANIFEST.json i na expect_files (popis souborů
    z tools.json – None u ručního nahrání bez tools.json) a je pro správnou platformu (ELF / PE).
    Vrací (MANIFEST.json, {jméno: (sha256, velikost)})."""
    allowed = set(TOOL_FILES[platform].values()) | set(DOC_FILES)
    got = {}

    def _write(name, fobj, size):
        if name not in allowed:
            raise ToolsetError(_t("ts_err_unknown_file", name[:120]))
        if name in got:
            raise ToolsetError(_t("ts_err_unknown_file", name + " (2x)"))
        if size is not None and size > MAX_MEMBER_BYTES:
            raise ToolsetError(_t("ts_err_too_large", name))
        h = hashlib.sha256()
        n = 0
        with open(os.path.join(dest_dir, name), "wb") as f:
            while True:
                b = fobj.read(1024 * 1024)
                if not b:
                    break
                n += len(b)
                if n > MAX_MEMBER_BYTES:
                    raise ToolsetError(_t("ts_err_too_large", name))
                h.update(b)
                f.write(b)
        got[name] = (h.hexdigest(), n)

    try:
        if platform == "windows":
            if not zipfile.is_zipfile(path):
                raise ToolsetError(_t("ts_err_bad_archive", "not a ZIP file"))
            with zipfile.ZipFile(path) as z:
                for zi in z.infolist():
                    name = zi.filename
                    if zi.is_dir() or "/" in name or "\\" in name or name in ("", ".", ".."):
                        raise ToolsetError(_t("ts_err_unknown_file", name[:120]))
                    if zi.flag_bits & 0x1:
                        raise ToolsetError(_t("ts_err_bad_archive", "encrypted"))
                    with z.open(zi) as fo:
                        _write(name, fo, zi.file_size)
        else:
            with tarfile.open(path, mode="r:xz") as tf:
                for ti in tf:
                    name = ti.name[2:] if ti.name.startswith("./") else ti.name
                    if not ti.isreg() or "/" in name or "\\" in name or name in ("", ".", ".."):
                        raise ToolsetError(_t("ts_err_unknown_file", ti.name[:120]))
                    fo = tf.extractfile(ti)
                    if fo is None:
                        raise ToolsetError(_t("ts_err_unknown_file", ti.name[:120]))
                    _write(name, fo, ti.size)
    except ToolsetError:
        raise
    except (zipfile.BadZipFile, tarfile.TarError, lzma.LZMAError, EOFError, RuntimeError, OSError) as e:
        raise ToolsetError(_t("ts_err_bad_archive", str(e)[:200]))

    if "MANIFEST.json" not in got:
        raise ToolsetError(_t("ts_err_missing_file", "MANIFEST.json"))
    try:
        with open(os.path.join(dest_dir, "MANIFEST.json"), "r", encoding="utf-8") as f:
            man = json.load(f)
    except Exception as e:
        raise ToolsetError(_t("ts_err_manifest", str(e)[:200]))
    errs = validate_manifest(man, platform)
    if errs:
        raise ToolsetError(_t("ts_err_manifest", "; ".join(errs[:4])))
    for tool, fn in TOOL_FILES[platform].items():
        if fn not in got:
            raise ToolsetError(_t("ts_err_missing_file", fn))
        mf = man["files"][tool]
        if got[fn] != (mf["sha256"], mf["size"]):
            raise ToolsetError(_t("ts_err_file_hash", fn))
        if expect_files is not None:
            ef = expect_files[tool]
            if got[fn] != (ef["sha256"], ef["size"]):
                raise ToolsetError(_t("ts_err_file_hash", fn))
        if not fn.endswith(".dll"):
            why = header_mismatch(platform, os.path.join(dest_dir, fn))
            if why:
                raise ToolsetError(_t("ts_err_wrong_platform", fn, why))
    return man, got


def _install_files(platform, staging, got):
    """Výměna souborů v /data/binaries/<platforma>/ (po souborech – HBWorker.exe a jiné soubory ve složce zůstanou).
    Běžící procesy starý soubor dál používají (rename na stejném disku), workery si nový stáhnou podle MD5."""
    pdir = platform_dir(platform)
    os.makedirs(pdir, exist_ok=True)
    try:
        os.chmod(pdir, 0o755)
    except OSError:
        pass
    recs = {}
    for name in sorted(got):
        src = os.path.join(staging, name)
        dst = os.path.join(pdir, name)
        mode = 0o644 if (name in DOC_FILES or name.endswith(".dll")) else 0o755
        os.chmod(src, mode)
        os.replace(src, dst)
        st = os.stat(dst)
        recs[name] = {"sha256": got[name][0], "size": got[name][1], "mtime_ns": st.st_mtime_ns}
    return recs


def _platform_record(platform, man, recs, source, verified):
    return {"set": man["set"], "source": source, "verified": bool(verified), "installed_at": _now_iso(),
            "versions": {p: str(man["versions"].get(p) or "") for p in PRODUCTS}, "files": recs}


def _verify_installed(platform, rec):
    """Jsou nainstalované soubory pořád ty ověřené? Rychle podle velikosti a času změny, při rozdílu SHA-256."""
    files = (rec or {}).get("files") or {}
    for fn in TOOL_FILES[platform].values():
        fr = files.get(fn)
        p = os.path.join(platform_dir(platform), fn)
        if not isinstance(fr, dict):
            return False
        try:
            st = os.stat(p)
        except OSError:
            return False
        if st.st_size != fr.get("size"):
            return False
        if st.st_mtime_ns != fr.get("mtime_ns"):
            try:
                if sha256_file(p) != fr.get("sha256"):
                    return False
            except OSError:
                return False
            fr["mtime_ns"] = st.st_mtime_ns
    return True


def files_present(platform):
    """Má Manager v /data/binaries/<platforma>/ všechny nástroje (bez ohledu na původ)?"""
    for fn in TOOL_FILES[platform].values():
        p = os.path.join(platform_dir(platform), fn)
        try:
            if os.path.getsize(p) <= 10000:
                return False
        except OSError:
            return False
    return True


def _install_platform_from_archive(tag, platform, archive, expect_pm, source, verified):
    """Rozbalení do staging (stejný disk), ověření, výměna souborů. Vrací záznam platformy (bez uložení stavu)."""
    staging = os.path.join(cache_dir(), f"staging-{platform}-{os.getpid()}-{threading.get_ident()}")
    shutil.rmtree(staging, ignore_errors=True)
    os.makedirs(staging)
    try:
        with _lock:
            _rt["phase"] = "verify"
        man, got = extract_archive(archive, platform, staging, expect_files=(expect_pm or {}).get("files"))
        if man["set"] != tag:
            raise ToolsetError(_t("ts_err_manifest", f"set {man['set']} != {tag}"))
        with _lock:
            _rt["phase"] = "install"
        recs = _install_files(platform, staging, got)
        return _platform_record(platform, man, recs, source, verified)
    finally:
        shutil.rmtree(staging, ignore_errors=True)


# ------------------------------------------------------------------------------
# Rozhodování: která sada, které platformy
# ------------------------------------------------------------------------------
def channel():
    try:
        return "dev" if str(_cfg.channel_fn() or "").strip().lower() == "dev" else "latest"
    except Exception:
        return "latest"


def auto_update():
    try:
        return bool(_cfg.auto_fn())
    except Exception:
        return True


def needed_platforms():
    now = time.time()
    try:
        base = set(_cfg.needed_fn() or ())
    except Exception:
        base = set()
    with _lock:
        for p, until in list(_extra_need.items()):
            if until > now:
                base.add(p)
            else:
                _extra_need.pop(p, None)
    return {p for p in base if p in PLATFORMS}


def _target():
    """(tools.json cílové sady, odkud) – volat pod _lock."""
    act = _saved.get("active")
    if _saved.get("pinned") and act:
        return act, "pinned"
    emb = load_embedded()
    newest = (_saved.get("github") or {}).get("newest_meta")
    if channel() != "dev":
        if emb:
            return emb, "image"
        if act:
            return act, "active"
        return newest, ("github" if newest else "")
    if newest and (act is None or auto_update() or _rt.get("switch_to") == newest.get("set")):
        if act is None or set_key(newest["set"]) >= set_key(act["set"]) or _rt.get("switch_to") == newest.get("set"):
            return newest, "github"
    if act:
        return act, "active"
    if emb:
        return emb, "image"
    return None, ""


def _platform_ok(platform, tag):
    rec = (_saved.get("platforms") or {}).get(platform)
    return bool(rec and rec.get("set") == tag and platform not in _rt["damaged"] and platform not in _rt["force"]
                and files_present(platform))


def _plan(force_check=False):
    """Co je potřeba udělat (volat pod _lock): {"check": bool, "work": bool}."""
    now = time.time()
    gh = _saved["github"]
    check = False
    if channel() == "dev" and not _saved.get("pinned"):
        if force_check or not gh.get("checked_at") or now - float(gh.get("checked_at") or 0) >= CHECK_INTERVAL_S:
            check = True
        if gh.get("error") and now - float(gh.get("attempt_at") or 0) < RETRY_AFTER_ERROR_S and not force_check:
            check = False
    tgt, _src = _target()
    work = False
    if tgt:
        need = needed_platforms() & set(tgt["platforms"])
        act = _saved.get("active")
        # stáhnout chybějící platformy, nebo jen převzít sadu, jejíž soubory už na disku jsou (např. po poškozeném stavu)
        work = any(not _platform_ok(p, tgt["set"]) for p in need) or bool(need and (not act or act.get("set") != tgt["set"]))
    return {"check": check, "work": work}


def _integrity_pass():
    now = time.time()
    if now - _rt["last_integrity"] < INTEGRITY_CHECK_S:
        return
    _rt["last_integrity"] = now
    for p, rec in list((_saved.get("platforms") or {}).items()):
        if p in _rt["damaged"]:
            continue
        if not _verify_installed(p, rec):
            _rt["damaged"].add(p)
            _log(_t("mgr_toolset_damaged", PLATFORM_LABEL.get(p, p)))


def busy():
    with _lock:
        return bool(_rt.get("busy"))


def tick(force_check=False, force=False):
    """Levné: rozhodne, jestli je co dělat (kontrola GitHubu, stažení, instalace), a případně spustí vlákno.
    Volá se z hlídací smyčky Manageru (každou minutu), po připojení workeru a z tlačítek v Nastavení."""
    global _thread
    _ensure_loaded()
    with _lock:
        now = time.time()
        if _rt["busy"]:
            return False
        if not force and not force_check and now - _rt["last_tick"] < 2:
            return False
        _rt["last_tick"] = now
        _integrity_pass()
        plan = _plan(force_check=force_check)
        if not (plan["check"] or plan["work"]):
            return False
        if plan["work"] and not plan["check"] and not force and now < _rt["next_attempt_at"]:
            return False
        _rt.update(busy=True, phase="check" if plan["check"] else "download", platform="", set="", done=0, total=0,
                   started_at=now)
        _thread = threading.Thread(target=_run, args=(plan["check"],), name="hb-toolset", daemon=True)
        _thread.start()
        return True


def _run(do_check):
    try:
        if do_check:
            _do_check()
        _do_work()
    except Exception as e:   # nečekaná chyba nesmí shodit vlákno ani nechat „busy“
        with _lock:
            _rt.update(error=str(e)[:300], error_at=time.time(), next_attempt_at=time.time() + RETRY_AFTER_ERROR_S)
        _log(_t("mgr_toolset_failed", "?", "?", str(e)[:300]))
    finally:
        with _lock:
            _rt.update(busy=False, phase="", platform="", done=0, total=0)


def _do_check():
    with _lock:
        _rt["phase"] = "check"
        _saved["github"]["attempt_at"] = time.time()
        prev = _saved["github"].get("newest") or ""
    try:
        tag, meta = github_newest_set()
    except ToolsetError as e:
        with _lock:
            _saved["github"]["error"] = str(e)[:300]
        _log(_t("mgr_toolset_check_failed", str(e)[:300]))
        _save_quiet()
        return
    with _lock:
        _saved["github"].update(checked_at=time.time(), newest=tag, newest_meta=meta, error="")
        act = _saved.get("active")
        announce = tag != prev and act is not None and act.get("set") != tag and set_key(tag) > set_key(act["set"])
    _save_quiet()
    if announce:
        _log(_t("mgr_toolset_new_available", tag, meta["versions"]["handbrake"], meta["versions"]["ffmpeg"]))


def _save_quiet():
    try:
        _save()
    except Exception as e:
        _log(_t("mgr_toolset_state_unwritable", str(e)[:200]))


def _do_work():
    with _lock:
        tgt, src = _target()
        if not tgt:
            if channel() == "dev" and _saved["github"].get("error"):
                _rt.update(error=_saved["github"]["error"], error_at=time.time(),
                           next_attempt_at=time.time() + RETRY_AFTER_ERROR_S)
            return
        tag = tgt["set"]
        act = _saved.get("active")
        switching = act is None or act.get("set") != tag
        need = sorted(needed_platforms() & set(tgt["platforms"]))
        todo = [p for p in need if not _platform_ok(p, tag)]
        forced = bool(_rt["force"])
    if not todo:
        if switching and need:
            with _lock:
                _activate(tgt, src)
            _save_quiet()
        return
    if switching:
        _log(_t("mgr_toolset_switch", tag, (act or {}).get("set") or "-"))
    _drop_other_sets(tag)
    # 1) stáhnout všechno (při změně sady se nic nevymění, dokud nejsou stažené všechny potřebné platformy)
    archives = {}
    for p in todo:
        pm = tgt["platforms"][p]
        with _lock:
            _rt.update(phase="download", platform=p, set=tag, done=0, total=pm["archive"]["size"])
        _log(_t("mgr_toolset_downloading", tag, PLATFORM_LABEL[p], f"{pm['archive']['size'] / 1048576:.0f}"))
        try:
            archives[p] = download_archive(tag, p, pm)
        except ToolsetError as e:
            _fail(tag, p, e)
            return
    # 2) ověřit a vyměnit (pod zámkem instalace – ne souběžně s ručním nahráním)
    installed = []
    with _install_lock:
        with _lock:
            now_tgt, _now_src = _target()
        if not now_tgt or now_tgt.get("set") != tag:
            # mezitím ruční nahrání jiné sady (nebo přepnutí) – nic neměnit, další tick rozhodne znovu
            _drop_downloads(tag, archives)
            return
        for p in todo:
            with _lock:
                _rt.update(phase="verify", platform=p, set=tag, done=0, total=0)
            try:
                rec = _install_platform_from_archive(tag, p, archives[p], tgt["platforms"][p],
                                                     source=("image" if src == "image" else "github"), verified=True)
            except (ToolsetError, OSError) as e:
                _fail(tag, p, e if isinstance(e, ToolsetError) else ToolsetError(str(e)[:200]))
                if installed:
                    _save_quiet()
                    _notify(installed, forced)
                return
            with _lock:
                _saved["platforms"][p] = rec
                _rt["damaged"].discard(p)
                _rt["force"].discard(p)
            installed.append(p)
            v = tgt["versions"]
            _log(_t("mgr_toolset_installed", tag, PLATFORM_LABEL[p], v["handbrake"], v["ffmpeg"], v["mkvtoolnix"], v["7zip"]))
        with _lock:
            _activate(tgt, src)
            _rt.update(error="", error_at=0, next_attempt_at=0)
            if _rt.get("switch_to") == tag:
                _rt["switch_to"] = ""
        _save_quiet()
    _drop_downloads(tag, archives)
    _notify(installed, forced)


def _drop_other_sets(keep_tag):
    """Archivy jiných sad z dřívějších nepovedených pokusů (cíl se mezitím změnil) – ruční nahrání a jeho rozbalení
    (incoming-…, upload-…) mají jiná jména a zůstanou."""
    cd = cache_dir()
    try:
        names = os.listdir(cd)
    except OSError:
        return
    for name in names:
        if name != keep_tag and set_key(name) and os.path.isdir(os.path.join(cd, name)):
            shutil.rmtree(os.path.join(cd, name), ignore_errors=True)


def _drop_downloads(tag, archives):
    """Stažené archivy po instalaci nejsou potřeba (při dalším použití se stáhnou znovu)."""
    for path in archives.values():
        try:
            os.remove(path)
        except OSError:
            pass
    try:
        os.rmdir(os.path.join(cache_dir(), tag))
    except OSError:
        pass


def _activate(tgt, src):
    """Cílová sada je aktivní (volat pod _lock)."""
    if (_saved.get("active") or {}).get("set") != tgt["set"]:
        _saved["active"] = tgt
        _saved["source"] = {"image": "image", "pinned": _saved.get("source") or "upload"}.get(src, "github")
    if src != "pinned":
        _saved["pinned"] = False


def _fail(tag, platform, err):
    msg = str(err)[:300]
    with _lock:
        _rt.update(error=msg, error_at=time.time(), next_attempt_at=time.time() + RETRY_AFTER_ERROR_S,
                   error_platform=platform)
    _log(_t("mgr_toolset_failed", tag, PLATFORM_LABEL.get(platform, platform), msg))


def _notify(platforms, force):
    try:
        _cfg.changed_fn(list(platforms), force=bool(force))
    except Exception:
        pass


# ------------------------------------------------------------------------------
# Akce z webu
# ------------------------------------------------------------------------------
def request_check():
    """Tlačítko „Zkontrolovat“ (kanál dev). Vrací False, když se kontrolovalo před chvílí nebo nejde spustit."""
    _ensure_loaded()
    with _lock:
        now = time.time()
        if now - _rt["manual_check_at"] < MANUAL_CHECK_MIN_S:
            return False
        _rt["manual_check_at"] = now
        if channel() != "dev":
            return False
    return tick(force_check=True)


def switch_to_newest():
    """Přechod na nejnovější sadu z GitHubu, když je automatika vypnutá (nebo je sada připnutá ručním nahráním)."""
    _ensure_loaded()
    with _lock:
        newest = _saved["github"].get("newest_meta")
        if not newest:
            return False
        act = _saved.get("active")
        if act and act.get("set") == newest.get("set") and _platforms_current(newest["set"]):
            return False                      # aktivní sada je nejnovější – není na co přejít (web: 409)
        _rt["switch_to"] = newest["set"]
        _saved["pinned"] = False
        _rt["next_attempt_at"] = 0
    _save_quiet()
    # S9 (2.16.0-dev.16, AUD-1.9): běží-li zrovna jiné stahování, převezme požadavek další kolo (hlídací smyčka
    # Manageru každou minutu) – přepnutí je uložené, takže to není chyba (dřív web hlásil 409, i když se přešlo)
    tick(force=True)
    return True


def _platforms_current(tag) -> bool:
    """Volat pod _lock: všechny potřebné platformy sady jsou nainstalované a v pořádku."""
    return all(_platform_ok(p, tag) for p in needed_platforms())


def unpin():
    """Vrátit automatický výběr sady (po ručním nahrání)."""
    _ensure_loaded()
    with _lock:
        _saved["pinned"] = False
        _rt["next_attempt_at"] = 0
    _save_quiet()
    return tick(force=True)


def reinstall():
    """Stáhnout a nainstalovat znovu všechny potřebné platformy aktivní sady (workery pak nástroje stáhnou znovu)."""
    _ensure_loaded()
    with _lock:
        tgt, _src = _target()
        if not tgt:
            return False
        _rt["force"] = set(needed_platforms() & set(tgt["platforms"]))
        _rt["next_attempt_at"] = 0
    tick(force=True)                 # S9 (AUD-1.9): požadavek je uložený, i když zrovna běží jiné stahování
    return True


def retry():
    _ensure_loaded()
    with _lock:
        _rt["next_attempt_at"] = 0
        if channel() == "dev":
            _saved["github"]["attempt_at"] = 0
    return tick(force=True, force_check=(channel() == "dev" and bool(_saved["github"].get("error"))))


def want_platform(platform, hold_s=EXTRA_NEED_S):
    """Platforma je potřeba i bez workeru (balíček Windows workeru s nástroji)."""
    if platform not in PLATFORMS:
        return
    with _lock:
        _extra_need[platform] = max(_extra_need.get(platform, 0), time.time() + hold_s)


def platform_ready(platform):
    """Má Manager pro platformu nástroje aktivní sady (ověřené)?"""
    _ensure_loaded()
    with _lock:
        act = _saved.get("active")
        return bool(act and _platform_ok(platform, act["set"]))


def prepare_platform(platform) -> dict:
    """S9 (2.16.0-dev.16, AUD-1.9): web si nástroje platformy (balíček Windows workeru s nástroji) vyžádá předem
    a stav sleduje sám – požadavek na balíček pak nečeká až 150 s (proxy jako Cloudflare spojení ukončí po 100 s).
    → {"ready", "busy", "failed"}"""
    want_platform(platform)
    if not platform_ready(platform):
        tick(force=True)
    with _lock:
        busy = bool(_rt["busy"])
        failed = bool(_rt["error"]) and not busy
    return {"ready": platform_ready(platform), "busy": busy, "failed": failed}


def wait_for_platform(platform, timeout_s):
    """Balíček Windows workeru: zajistí nástroje platformy a počká na ně (nejvýš timeout_s). Po chybě stažení
    nečeká dál (další pokus až podle běžného rozvrhu, ne každou sekundu)."""
    want_platform(platform)
    t0 = time.time()
    tick(force=True)
    while time.time() - t0 < timeout_s:
        if platform_ready(platform):
            return True
        with _lock:
            running = bool(_rt["busy"])
            failed = bool(_rt["error"]) and float(_rt["error_at"] or 0) >= t0
        if not running:
            if failed:
                return False
            tick(force=True)   # vlákno mezitím dělalo něco jiného (nebo ještě neběželo)
        time.sleep(1.0)
    return platform_ready(platform)


def platform_versions(platform):
    """Verze nástrojů nainstalované sady pro platformu ({} = neznámý původ / nic)."""
    with _lock:
        rec = (_saved.get("platforms") or {}).get(platform) or {}
        return dict(rec.get("versions") or {})


def platform_updating(platform):
    """Stahuje / instaluje se právě sada pro tuto platformu?"""
    with _lock:
        return bool(_rt.get("busy") and _rt.get("platform") == platform and _rt.get("phase") in ("download", "verify", "install"))


def last_error():
    """Poslední chyba stahování / instalace sady ("" = žádná) – pro rozlišení „worker si nástroje stahuje“ × „chyba“."""
    with _lock:
        return str(_rt.get("error") or "")


def platform_set(platform):
    with _lock:
        return str(((_saved.get("platforms") or {}).get(platform) or {}).get("set") or "")


def active_set():
    with _lock:
        act = _saved.get("active")
        return dict(act) if act else None


def new_upload_path():
    """Dočasný soubor pro ruční nahrání (na stejném disku jako /data/binaries – rozbalení bez kopírování)."""
    _ensure_loaded()
    os.makedirs(cache_dir(), exist_ok=True)
    return os.path.join(cache_dir(), f"incoming-{os.getpid()}-{threading.get_ident()}-{int(time.time() * 1000)}.part")


def install_uploaded(path, filename, tools_json_bytes=None):
    """Ruční nahrání archivu platformy (Nastavení → Nástroje, bez internetu). Ověření:
      1) obsah archivu sedí na MANIFEST.json uvnitř (vždy),
      2) archiv sedí na tools.json téže sady – nahraný spolu s archivem, sada v obrazu, poslední sada z GitHubu
         nebo aktivní sada; když tools.json té sady Manager má a archiv na něj nesedí, nahrání se odmítne,
      3) bez tools.json se archiv přijme jako „neověřený“ (jen kontrola vnitřní shody).
    Vrací {"set", "platform", "verified", "pinned"}; ToolsetError s textem pro uživatele."""
    _ensure_loaded()
    platform = platform_from_archive_name(filename)
    if not platform:
        if zipfile.is_zipfile(path):
            platform = "windows"
        else:
            raise ToolsetError(_t("ts_err_upload_name"))
    size = os.path.getsize(path)
    if not _is_size(size, MAX_ARCHIVE_BYTES):
        raise ToolsetError(_t("ts_err_too_large", f"{MAX_ARCHIVE_BYTES // (1024 * 1024)} MB"))
    up_meta = None
    if tools_json_bytes:
        try:
            up_meta = json.loads(tools_json_bytes.decode("utf-8-sig"))
        except Exception as e:
            raise ToolsetError(_t("ts_err_meta_invalid", "tools.json", str(e)[:120]))
        errs = validate_set_meta(up_meta)
        if errs:
            raise ToolsetError(_t("ts_err_meta_invalid", "tools.json", "; ".join(errs[:4])))
    with _install_lock:
        staging = os.path.join(cache_dir(), f"upload-{platform}-{os.getpid()}-{threading.get_ident()}")
        shutil.rmtree(staging, ignore_errors=True)
        os.makedirs(staging)
        try:
            man, got = extract_archive(path, platform, staging, expect_files=None)
            tag = man["set"]
            # S9 (2.16.0-dev.16, AUD-1.5): přiložený tools.json musí patřit k nahranému archivu – dřív se jiný tools.json
            # tiše přeskočil a archiv prošel jako neověřený bez upozornění
            if up_meta is not None and (up_meta.get("set") != tag or platform not in (up_meta.get("platforms") or {})):
                raise ToolsetError(_t("ts_err_meta_other_set", str(up_meta.get("set") or "?"), tag,
                                      PLATFORM_LABEL.get(platform, platform)))
            refs = []
            with _lock:
                # popis, který Manager zná sám, má přednost před přiloženým (2.19.0-dev.7)
                for m in (load_embedded(), _saved["github"].get("newest_meta"), _saved.get("active"), up_meta):
                    # S9 (AUD-1.5): popis odvozený z dřívějšího ručního nahrání (unverified) ověřením není – dřív druhé
                    # nahrání téhož neověřeného archivu prošlo „proti sobě“ a sada se označila jako ověřená
                    if m and not m.get("unverified") and m.get("set") == tag and platform in (m.get("platforms") or {}):
                        refs.append(m)
            arc_sha = sha256_file(path)
            ref = refs[0] if refs else None
            if ref:
                pm = ref["platforms"][platform]
                if arc_sha != pm["archive"]["sha256"] or size != pm["archive"]["size"]:
                    raise ToolsetError(_t("ts_err_archive_hash", tag))
                for tool, fn in TOOL_FILES[platform].items():
                    ef = pm["files"][tool]
                    if got[fn] != (ef["sha256"], ef["size"]):
                        raise ToolsetError(_t("ts_err_file_hash", fn))
                meta = ref
            else:
                meta = {"schema": SCHEMA, "set": tag, "created": "", "versions": dict(man["versions"]),
                        "commit": str(man.get("commit") or ""), "recipe": str(man.get("recipe") or ""),
                        "platforms": {platform: {"archive": {"name": archive_name(tag, platform), "sha256": arc_sha,
                                                             "size": size},
                                                 "files": man["files"]}},
                        "unverified": True}
            recs = _install_files(platform, staging, got)
        finally:
            shutil.rmtree(staging, ignore_errors=True)
        rec = _platform_record(platform, man, recs, "upload", verified=bool(ref))
        with _lock:
            auto_tgt, _src = _target_without_pin()
            act = _saved.get("active")
            _saved["platforms"][platform] = rec
            _rt["damaged"].discard(platform)
            _rt["force"].discard(platform)
            if not act or act.get("set") != tag:
                _saved["active"] = meta
                _saved["source"] = "upload"
                _saved["pinned"] = not (auto_tgt and auto_tgt.get("set") == tag)
            elif act.get("unverified"):
                # stejná sada, dosud jen z ručně nahraných archivů: ověřený popis nahradí odvozený, jinak se doplní platforma
                if ref:
                    _saved["active"] = ref
                else:
                    merged = json.loads(json.dumps(act))
                    merged.setdefault("platforms", {})[platform] = meta["platforms"][platform]
                    _saved["active"] = merged
            pinned = bool(_saved.get("pinned"))
            _rt.update(error="", error_at=0, next_attempt_at=0)
        _save_quiet()
    _log(_t("mgr_toolset_uploaded", tag, PLATFORM_LABEL[platform],
            _t("ts_verified") if ref else _t("ts_unverified")))
    _notify([platform], False)
    tick(force=True)
    return {"set": tag, "platform": platform, "verified": bool(ref), "pinned": pinned}


def _target_without_pin():
    """Sada, kterou by Manager vybral sám (bez ručního připnutí) – volat pod _lock."""
    saved_pin = _saved.get("pinned")
    _saved["pinned"] = False
    try:
        return _target()
    finally:
        _saved["pinned"] = saved_pin


# ------------------------------------------------------------------------------
# Stav pro web a API
# ------------------------------------------------------------------------------
def _meta_summary(m):
    if not m:
        return None
    return {"set": m.get("set"), "created": m.get("created") or "", "versions": dict(m.get("versions") or {}),
            "commit": str(m.get("commit") or "")[:12], "unverified": bool(m.get("unverified")),
            "platforms": sorted(p for p in (m.get("platforms") or {}) if p in PLATFORMS),
            "url": release_url(m.get("set")) if not m.get("unverified") else ""}


def status():
    _ensure_loaded()
    need = needed_platforms()
    with _lock:
        act = _saved.get("active")
        tgt, src = _target()
        gh = _saved["github"]
        newest = gh.get("newest_meta")
        emb = load_embedded()
        plats = {}
        for p in PLATFORMS:
            rec = (_saved.get("platforms") or {}).get(p) or {}
            present = files_present(p)
            inst = rec.get("set") or ""
            if _rt["busy"] and _rt["platform"] == p and _rt["phase"] in ("download", "verify", "install"):
                state = "downloading" if _rt["phase"] == "download" else "installing"
            elif inst and present and p not in _rt["damaged"] and act and inst == act["set"]:
                state = "ok"
            elif inst and present and p not in _rt["damaged"]:
                state = "other_set"
            elif present and p not in _rt["damaged"]:
                state = "unknown_origin"
            elif p in _rt["damaged"]:
                state = "damaged"
            else:
                state = "missing"
            plats[p] = {"needed": p in need, "set": inst, "state": state, "source": rec.get("source") or "",
                        "verified": bool(rec.get("verified")), "versions": dict(rec.get("versions") or {}),
                        "installed_at": rec.get("installed_at") or "", "label": PLATFORM_LABEL[p],
                        "in_target": bool(tgt and p in tgt.get("platforms", {}))}
        upd = bool(channel() == "dev" and newest and act and newest.get("set") != act.get("set")
                   and set_key(newest["set"]) > set_key(act["set"]))
        return {
            "channel": channel(),
            "auto": auto_update(),
            "pinned": bool(_saved.get("pinned")),
            "source": _saved.get("source") or "",
            "active": _meta_summary(act),
            "image_set": _meta_summary(emb),
            "newest": _meta_summary(newest),
            "target": (tgt or {}).get("set") or "",
            "target_source": src,
            "update_available": upd,
            "checked_at": int(gh.get("checked_at") or 0),
            "check_error": gh.get("error") or "",
            "busy": bool(_rt["busy"]),
            "phase": _rt["phase"],
            "platform": _rt["platform"],
            "busy_set": _rt["set"],
            "done": _rt["done"],
            "total": _rt["total"],
            "error": _rt["error"],
            "error_at": int(_rt["error_at"] or 0),
            "next_attempt_at": int(_rt["next_attempt_at"] or 0),
            "platforms": plats,
            "repo_url": f"{GITHUB_WEB}/{GITHUB_REPO}/releases",
        }
