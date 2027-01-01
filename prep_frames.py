# ==============================================================================
# HB CLUSTER MANAGER - NÁHLEDY PRO NOVÉ ÚLOHY (prep_frames.py, 2.16.0-dev.7)
# ==============================================================================
"""Náhledy obrazu pro záložku Nové úlohy: 3 malé snímky u titulu v seznamu titulů (po rozbalení) a 10 větších snímků
v editoru úlohy (stejná místa jako náhledy HandBrake GUI – desetiny délky, ze kterých HandBrake počítá ořez); v editoru
navíc jeden snímek ve skutečném rozlišení zdroje („Původní“) a přesně ve výsledném rozlišení úlohy („Po převodu“ –
ořez, změna rozměrů, okraje, otočení).

Snímky dělá servisní úloha „frames“ (service_tasks.py) – worker ≥ 2.16.0-dev.7 se stejnými pravidly jako sken
(volba workeru, Nastavení „Kde skenovat zdroje a dělat náhledy“, přednost otevřeného detailu a editoru); když vhodný
worker není (nebo úlohu do 10 s nevezme), udělá je Manager sám stejným kódem workeru v samostatném procesu
(frames_local.py; nejvýš jeden najednou, s nižší prioritou). Pohled „Po převodu“ skládá Manager ze snímku ve skutečném
rozlišení sám (FFmpeg nad JPEG, zlomek sekundy).

Skutečný převod (2.20.0-dev.10): místo složeného pohledu „Po převodu“ worker pár vteřin kolem snímku opravdu převede se současným nastavením
úlohy a vrátí tentýž snímek z výsledku a datový tok (servisní úloha „try“, encoded). Manager sám ho nedělá nikdy.

Ukázka se zvukem (2.20.0-dev.12): 25 s filmu jako MP4 pro prohlížeč s vybranou zvukovou stopou a titulky v obraze (servisní úloha „clip“, sample).
Převádí ji worker, když žádný není, tak Manager.

Mezipaměť: /data/prep/frames/<2 znaky>/<klíč>/ (01.jpg …, meta.json, r_<…>.jpg, e_<…>.jpg a .json = skutečný převod, c_<…>.mp4 = ukázka). Klíč = zdroj (cesta a otisk – klíč
mezipaměti skenu, u úlohy z fronty velikost a čas změny), titul, sada a polohy snímků. Limit velikosti v Nastavení →
Nové úlohy (výchozí 500 MB); nad limitem se mažou nejdéle nepoužité náhledy – jen v této složce, odkazy se nenásledují.
Zdroje se jen čtou."""

import base64
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid

import manager_core as mc
import prep
import service_tasks as svc

FRAMES_FORMAT = 1                     # zvýšit, když se změní obsah mezipaměti (velikost, kvalita, převod barev)
FRAMES_DIR = os.path.join(prep.PREP_DIR, "frames")
SETS = {"list": {"n": 3, "width": 384}, "editor": {"n": 10, "width": 1280}, "full": {"n": 1, "width": 0}, "clip": {"n": 1, "width": 1280}}
CACHE_MB_DEFAULT = 500
CACHE_MB_MIN = 100
CACHE_MB_MAX = 20000
JPEG_MAX = 12 << 20
MAX_THREADS = 6                       # náhledy připravované najednou (ostatní počkají ve stavu „připravuje se“)
ERROR_HOLD_S = 45                     # nepovedený náhled se znovu nezkouší hned (opakuje se až tlačítkem / po chvíli)
LOCAL_TIMEOUT_S = 300
PRUNE_EVERY_S = 30
# S10 (2.16.0-dev.16, AUD-3.12i): \Z místo $ – „$“ propustí znak nového řádku na konci (např. barva okrajů „black\n“
# se dostala do filtru FFmpeg a náhled Po převodu selhal)
KEY_RE = re.compile(r"^[0-9a-f]{32}\Z")
NAME_RE = re.compile(r"^(?:(?:\d{2}|[re]_[0-9a-f]{16})\.jpg|c_[0-9a-f]{16}\.mp4)\Z")
HDR_TRANSFERS = (16, 18)              # PQ (HDR10, Dolby Vision s HDR10 základem), HLG

_lock = threading.RLock()
_jobs = {}                            # klíč → {"state": "pending" / "error", "since", "svc", "err", "detail"}
_viewing = {}                         # klíč → počet rozpracovaných pohledů „Po převodu“ (S10: úklid je nesmaže)
JOBS_ERROR_KEEP_S = 600               # S10 (AUD-3.12d): nepovedené náhledy si stav pamatují nejvýš 10 min
_slots = threading.Semaphore(MAX_THREADS)
_local = threading.Semaphore(1)
_stopping = threading.Event()
_last_prune = [0.0]
_usage = {"ts": 0.0, "bytes": 0, "count": 0}


# ------------------------------------------------------------------------------ nastavení a mezipaměť
def cache_limit_mb() -> int:
    return int(mc.clamp_num(getattr(mc.AppState, "prep_frames_cache_mb", CACHE_MB_DEFAULT), CACHE_MB_MIN, CACHE_MB_MAX,
                            CACHE_MB_DEFAULT, as_int=True))


def _key_dir(key: str) -> str:
    return os.path.join(FRAMES_DIR, key[:2], key)


def _key_dirs():
    """Složky náhledů (jen skutečné složky s názvem klíče – odkazy a cizí soubory se přeskočí)."""
    try:
        tops = [e for e in os.scandir(FRAMES_DIR) if e.is_dir(follow_symlinks=False) and re.match(r"^[0-9a-f]{2}$", e.name)]
    except OSError:
        return
    for top in tops:
        try:
            for e in os.scandir(top.path):
                if e.is_dir(follow_symlinks=False) and KEY_RE.match(e.name):
                    yield e
        except OSError:
            continue


def _dir_size(path: str) -> tuple:
    """(bajty, čas posledního použití) složky náhledu – jen soubory přímo v ní, odkazy se nepočítají."""
    total, last = 0, 0.0
    try:
        for e in os.scandir(path):
            if e.is_file(follow_symlinks=False):
                st = e.stat(follow_symlinks=False)
                total += st.st_size
                if e.name == "meta.json":
                    last = st.st_mtime
    except OSError:
        pass
    return total, last


def _remove_key_dir(path: str):
    """Smaže jednu složku náhledu: jen soubory a odkazy přímo v ní (odkaz se smaže jako odkaz – cíl zůstane), pak
    prázdnou složku. Nic mimo mezipaměť náhledů."""
    real_root = os.path.realpath(FRAMES_DIR)
    if os.path.islink(path) or not os.path.realpath(path).startswith(real_root + os.sep):
        return
    try:
        for e in os.scandir(path):
            try:
                if e.is_symlink() or e.is_file(follow_symlinks=False):
                    os.unlink(e.path)
            except OSError:
                pass
        os.rmdir(path)
    except OSError:
        pass


def prune(limit_bytes: int = None) -> int:
    """Nad limitem smaže nejdéle nepoužité náhledy (na 80 % limitu). Vrátí počet smazaných složek."""
    limit = int(limit_bytes if limit_bytes is not None else cache_limit_mb() * 1024 * 1024)
    items = []
    total = 0
    for e in _key_dirs():
        sz, last = _dir_size(e.path)
        items.append((last, sz, e.path, e.name))
        total += sz
    _usage.update(ts=time.time(), bytes=total, count=len(items))
    if total <= limit:
        return 0
    items.sort()
    removed = 0
    with _lock:
        _gc_jobs_locked()
        busy = set(_jobs) | set(_viewing)
    for last, sz, path, name in items:
        if total <= limit * 0.8:
            break
        if name in busy:
            continue
        _remove_key_dir(path)
        total -= sz
        removed += 1
    _usage.update(ts=time.time(), bytes=total, count=len(items) - removed)
    return removed


def _gc_jobs_locked():
    """S10 (2.16.0-dev.16, AUD-3.12d): stavy nepovedených náhledů starší než 10 min pryč (dřív zůstávaly navždy)."""
    now = time.monotonic()
    for k in [k for k, j in _jobs.items() if j.get("state") == "error" and now - float(j.get("since") or 0) > JOBS_ERROR_KEEP_S]:
        _jobs.pop(k, None)


def prune_soon():
    now = time.time()
    if now - _last_prune[0] < PRUNE_EVERY_S:
        return
    _last_prune[0] = now
    threading.Thread(target=_safe_prune, name="prep-frames-prune", daemon=True).start()


def _safe_prune():
    try:
        prune()
    except Exception as e:
        mc.logger.warning(f"prep frames: prune failed: {e}")


def clear() -> dict:
    """Vymazat náhledy (Nastavení → Nové úlohy, dvě kliknutí): celá mezipaměť náhledů, nic jiného."""
    n = 0
    with _lock:
        busy = {k for k, j in _jobs.items() if j.get("state") == "pending"} | set(_viewing)
        for k in [k for k, j in _jobs.items() if j.get("state") != "pending"]:
            _jobs.pop(k, None)
    for e in list(_key_dirs()):
        if e.name in busy:
            continue
        _remove_key_dir(e.path)
        n += 1
    _usage.update(ts=0.0)
    mc.append_manager_log(mc.T("frames_log_cleared", n))
    return {"ok": True, "removed": n, **usage(force=True)}


def usage(force: bool = False) -> dict:
    if force or time.time() - _usage["ts"] > 30:
        total, count = 0, 0
        for e in _key_dirs():
            total += _dir_size(e.path)[0]
            count += 1
        _usage.update(ts=time.time(), bytes=total, count=count)
    return {"bytes": int(_usage["bytes"]), "count": int(_usage["count"]), "limit_mb": cache_limit_mb()}


def file_path(key: str, name: str) -> str:
    """Soubor náhledu pro web (jen klíč a název podle vzoru → žádná cesta mimo mezipaměť). Neexistuje → ""."""
    if not KEY_RE.match(str(key or "")) or not NAME_RE.match(str(name or "")):
        return ""
    p = os.path.join(_key_dir(key), name)
    if os.path.islink(p) or not os.path.isfile(p):
        return ""
    try:
        os.utime(os.path.join(_key_dir(key), "meta.json"), None)        # naposledy použito (úklid maže nejstarší)
    except OSError:
        pass
    return p


def _remove_stale_tmp():
    """S10 (2.16.0-dev.16, AUD-3.12d): rozpracované složky a soubory (.tmp-…) po pádu nebo vypnutí Manageru pryč – jen
    uvnitř mezipaměti náhledů (dřív zůstávaly navždy)."""
    real_root = os.path.realpath(FRAMES_DIR)
    try:
        tops = [e for e in os.scandir(FRAMES_DIR) if e.is_dir(follow_symlinks=False) and re.match(r"^[0-9a-f]{2}\Z", e.name)]
    except OSError:
        return
    for top in tops:
        try:
            ents = list(os.scandir(top.path))
        except OSError:
            continue
        for e in ents:
            try:
                if ".tmp-" in e.name:
                    if e.is_dir(follow_symlinks=False) and os.path.realpath(e.path).startswith(real_root + os.sep):
                        shutil.rmtree(e.path, ignore_errors=True)
                    elif e.is_file(follow_symlinks=False) or e.is_symlink():
                        os.unlink(e.path)
                elif e.is_dir(follow_symlinks=False) and KEY_RE.match(e.name):
                    for f in os.scandir(e.path):
                        if ".tmp-" in f.name and (f.is_file(follow_symlinks=False) or f.is_symlink()):
                            os.unlink(f.path)
            except OSError:
                continue


def start():
    os.makedirs(FRAMES_DIR, exist_ok=True)
    _stopping.clear()
    _remove_stale_tmp()
    prune_soon()


def stop():
    _stopping.set()


def reset_for_tests():
    with _lock:
        _jobs.clear()
    _usage.update(ts=0.0)
    _last_prune[0] = 0.0


# ------------------------------------------------------------------------------ co se má udělat (zdroj, titul, polohy)
def _num(v, d=0.0) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return d


# Titul ze skenu HandBrakeCLI (JSON Title Set → TitleList) …
def _scan_duration(t: dict) -> float:
    d = (t or {}).get("Duration") or {}
    ticks = _num(d.get("Ticks"))
    if ticks > 0:
        return ticks / 90000.0
    return _num(d.get("Hours")) * 3600 + _num(d.get("Minutes")) * 60 + _num(d.get("Seconds"))


def _scan_hdr(t: dict) -> bool:
    c = (t or {}).get("Color") or {}
    return int(_num(c.get("Transfer"), 0)) in HDR_TRANSFERS


def _scan_geo(t: dict) -> dict:
    g = (t or {}).get("Geometry") or {}
    par = g.get("PAR") or {}
    return {"w": int(_num(g.get("Width"))), "h": int(_num(g.get("Height"))),
            "par": [max(1, int(_num(par.get("Num"), 1))), max(1, int(_num(par.get("Den"), 1)))]}


# … a SourceTitleInfo úlohy (tvar fronty HandBrake GUI – úloha z webu i z GUI)
def _gui_duration(sti: dict) -> float:
    d = ((sti or {}).get("HBC") or {}).get("DurationS")
    if d:
        return _num(d)
    v = (sti or {}).get("Duration")
    if isinstance(v, dict):
        return _scan_duration({"Duration": v})
    m = re.match(r"^\s*(?:(\d+)\.)?(\d+):(\d+):(\d+(?:\.\d+)?)\s*$", str(v or ""))
    if not m:
        return 0.0
    return _num(m.group(1)) * 86400 + _num(m.group(2)) * 3600 + _num(m.group(3)) * 60 + _num(m.group(4))


def _gui_hdr(sti: dict) -> bool:
    ci = (sti or {}).get("ColorInformation") or {}
    if any(ci.get(k) for k in ("HDR", "HDR10", "HDR10plus", "DBV")):
        return True
    m = re.match(r"^\d+-(\d+)-\d+$", str(ci.get("ColourInfoStr") or ""))
    return bool(m) and int(m.group(1)) in HDR_TRANSFERS


def _gui_geo(sti: dict) -> dict:
    r = (sti or {}).get("Resolution") or {}
    pv = (sti or {}).get("ParVal") or {}
    return {"w": int(_num(r.get("Width"))), "h": int(_num(r.get("Height"))),
            "par": [max(1, int(_num(pv.get("Width"), 1))), max(1, int(_num(pv.get("Height"), 1)))]}


def _gui_playlist(sti: dict) -> int:
    m = re.search(r"(\d{1,5})", str((sti or {}).get("Playlist") or ""))
    return int(m.group(1)) if m else -1


def _src_kind_of(abs_p: str) -> str:
    if os.path.isdir(abs_p):
        r = prep._kind_of_dir(abs_p)
        return r[0] or ""
    return "iso" if abs_p.lower().endswith(".iso") else "file"


def _stat_fp(abs_p: str) -> str:
    """Otisk zdroje úlohy z fronty (bez mezipaměti skenu): u souboru velikost a čas změny, u složky disku index."""
    try:
        if os.path.isdir(abs_p):
            parts = []
            for sub in ("BDMV/index.bdmv", "VIDEO_TS/VIDEO_TS.IFO"):
                p = os.path.join(abs_p, *sub.split("/"))
                if os.path.exists(p):
                    st = os.stat(p)
                    parts.append(f"{sub}:{st.st_size}:{int(st.st_mtime)}")
            st = os.stat(abs_p)
            return "|".join(parts) + f"|{int(st.st_mtime)}"
        st = os.stat(abs_p)
        return f"{st.st_size}:{int(st.st_mtime_ns)}"
    except OSError:
        return ""


def _positions(fset: str, dur: float) -> list:
    n = SETS[fset]["n"]
    if fset == "list":
        return [round(dur * f, 3) for f in (0.25, 0.5, 0.75)]
    return [round(dur * (i + 1) / (n + 1), 3) for i in range(n)]


def spec_for_title(sid: int, key: str) -> dict:
    """Titul ze seznamu titulů zdroje (3 malé snímky). Blu-ray podle struktury disku (sken HandBrake netřeba)."""
    import models
    from database import SessionLocal
    db = SessionLocal()
    try:
        r = db.query(models.PrepSource).filter(models.PrepSource.id == int(sid)).first()
        row = {"id": r.id, "rel": r.rel_path, "kind": r.kind, "key": r.cache_key or "", "status": r.status,
               "name": r.name} if r is not None else None
    finally:
        db.close()
    if row is None:
        return {"error": "not_found"}
    if row["status"] != "ready" or not row["key"]:
        return {"error": "not_ready"}
    data = prep.cache_load(row["key"]) or {}
    try:
        abs_p = prep.resolve_rel(row["rel"])
    except ValueError:
        return {"error": "no_source"}
    if not os.path.exists(abs_p):
        return {"error": "no_source"}
    st = data.get("structure") or {}
    hbt = (data.get("hb") or {}).get("titles") or {}
    spec = {"sid": row["id"], "rel": row["rel"], "abs": abs_p, "fp": row["key"], "name": row["name"],
            "src_kind": row["kind"] if row["kind"] in ("file", "bd", "dvd", "iso_bd", "iso_dvd") else "iso",
            "title": 0, "playlist": -1, "dur": 0.0, "hdr": False, "interlaced": False, "geo": {}}
    import disc_titles as dt
    if st.get("disc") == "bd" and st.get("titles"):
        t = next((x for x in st["titles"] if dt.title_key(x) == key), None)
        if t is None:
            return {"error": "no_title"}
        v = t.get("video") or {}
        spec.update(title=int(t.get("hb") or 0), playlist=int(t.get("num", -1)), dur=_num(t.get("duration")),
                    hdr=str(v.get("hdr") or "") in ("hdr10", "hdr10plus", "dv"),
                    interlaced=str(v.get("format") or "").endswith("i"))
        sti = hbt.get(str(int(t.get("hb") or 0))) if t.get("hb") else None
        if isinstance(sti, dict):
            spec["geo"] = _scan_geo(sti)
    else:
        m = re.match(r"^t(\d+)$", str(key or ""))
        n = int(m.group(1)) if m else 0
        sti = hbt.get(str(n)) if n else None
        if not isinstance(sti, dict):
            return {"error": "no_title"}
        spec.update(title=n, dur=_scan_duration(sti), hdr=_scan_hdr(sti), interlaced=bool(sti.get("InterlaceDetected")),
                    geo=_scan_geo(sti))
        if spec["src_kind"] == "file":
            spec["title"] = 1
    if spec["dur"] <= 0:
        return {"error": "no_duration"}
    return spec


def _spec_from_item(item: dict, base: dict) -> dict:
    t = item.get("Task") or {}
    sti = item.get("SourceTitleInfo") or {}
    spec = dict(base)
    spec.update(title=int(_num(t.get("Title"), 0)) or int(_num(sti.get("TitleNumber"), 0)),
                playlist=_gui_playlist(sti), dur=_gui_duration(sti), hdr=_gui_hdr(sti),
                interlaced=bool((sti.get("HBC") or {}).get("InterlaceDetected")), geo=_gui_geo(sti))
    if spec["src_kind"] == "file":
        spec["title"] = 1
    if spec["dur"] <= 0:
        return {"error": "no_duration"}
    return spec


def spec_for_draft(did: int) -> dict:
    import job_editor as je
    d, row, data = je._read_draft(did)
    if d is None or row is None:
        return {"error": "not_found"}
    try:
        abs_p = prep.resolve_rel(row.rel_path)
    except ValueError:
        return {"error": "no_source"}
    if not os.path.exists(abs_p):
        return {"error": "no_source"}
    try:
        item = json.loads(d.payload or "{}")
    except ValueError:
        return {"error": "not_found"}
    if not isinstance(item, dict):                      # S10 (AUD-3.12e)
        return {"error": "not_found"}
    kind = row.kind if row.kind in ("file", "bd", "dvd", "iso_bd", "iso_dvd") else "iso"
    return _spec_from_item(item, {"sid": int(row.id), "rel": row.rel_path, "abs": abs_p, "fp": row.cache_key or "",
                                  "name": row.name, "src_kind": kind})


def spec_for_job(jid: int) -> dict:
    """Čekající úloha ve Frontě (editor): zdroj musí být v Inputs Manageru (jinak náhled není k dispozici)."""
    import job_editor as je
    j = je._read_job(jid)
    if j is None:
        return {"error": "not_found"}
    item = j.hb_json_payload or {}
    if not isinstance(item.get("Task"), dict):
        return {"error": "not_found"}
    full, _rel, ok = mc.resolve_input_path_smart(str(item["Task"].get("Source") or ""), mc.get_manager_inputs_dir())
    if not ok or not os.path.exists(full):
        return {"error": "not_in_inputs"}
    rel = prep.to_rel(full)
    if not rel:
        return {"error": "not_in_inputs"}
    kind = _src_kind_of(full)
    if not kind:
        return {"error": "no_source"}
    return _spec_from_item(item, {"sid": 0, "rel": rel, "abs": full, "fp": _stat_fp(full),
                                  "name": os.path.basename(full.rstrip("/")), "src_kind": kind})


def frames_key(spec: dict, fset: str, positions: list) -> str:
    w = SETS[fset]["width"]
    raw = "|".join(str(x) for x in (FRAMES_FORMAT, spec["rel"], spec.get("fp", ""), spec["src_kind"], spec["title"],
                                    spec["playlist"], fset, ",".join(f"{p:.3f}" for p in positions), w,
                                    int(bool(spec["hdr"])), 2 * int(bool(spec["interlaced"]))))     # 2 = Bwdif se sousedními snímky
    return hashlib.sha256(raw.encode("utf-8", "replace")).hexdigest()[:32]


# ------------------------------------------------------------------------------ žádost z webu → stav
def _meta(key: str):
    try:
        with open(os.path.join(_key_dir(key), "meta.json"), "r", encoding="utf-8") as f:
            m = json.load(f)
        # S10 (AUD-3.12e): poškozený meta.json jiného typu než slovník = žádný náhled (ne AttributeError)
        return m if isinstance(m, dict) and m.get("format") == FRAMES_FORMAT and m.get("key") == key else None
    except (OSError, ValueError):
        return None


def _view(key: str, m: dict, spec: dict) -> dict:
    frames = []
    for f in m.get("frames") or []:
        if f.get("file"):
            frames.append({"n": int(f["n"]), "pos": f.get("pos"), "w": f.get("w"), "h": f.get("h"),
                           "url": f"/api/v2/prep/frames/{key}/{f['file']}"})
        else:
            frames.append({"n": int(f["n"]), "pos": f.get("pos"), "w": 0, "h": 0, "url": ""})
    return {"ok": True, "state": "ready", "key": key, "frames": frames, "by": m.get("by") or "",
            "method": m.get("method") or "", "err": m.get("err") or "", "hdr": bool(spec.get("hdr")),
            "geo": spec.get("geo") or {}, "dur": spec.get("dur")}


def request(spec: dict, fset: str, retry: bool = False) -> dict:
    """Stav náhledů; když nejsou v mezipaměti a nepřipravují se, spustí přípravu (servisní úloha, jinak Manager)."""
    if spec.get("error"):
        return {"ok": True, "state": "none", "err": spec["error"]}
    if fset not in SETS:
        return {"ok": False, "state": "none", "err": "bad_set"}
    positions = spec.get("positions") or _positions(fset, float(spec["dur"]))
    key = frames_key(spec, fset, positions)
    if spec.get("sid"):
        svc.note_view(spec["sid"])                     # otevřený detail / editor má u servisních úloh přednost
    m = _meta(key)
    if m is not None:
        try:
            os.utime(os.path.join(_key_dir(key), "meta.json"), None)
        except OSError:
            pass
        return _view(key, m, spec)
    with _lock:
        j = _jobs.get(key)
        if j is not None and j["state"] == "pending":
            return {"ok": True, "state": "pending", "key": key, "svc": dict(j.get("svc") or {}),
                    "elapsed": round(time.monotonic() - j["since"], 1)}
        if j is not None and j["state"] == "error" and not retry and time.monotonic() - j["since"] < ERROR_HOLD_S:
            return {"ok": True, "state": "error", "key": key, "err": j.get("err") or "", "detail": j.get("detail") or ""}
        _jobs[key] = {"state": "pending", "since": time.monotonic(), "svc": {"state": "wait", "worker": ""}}
    threading.Thread(target=_produce, args=(key, dict(spec), fset, positions), name="prep-frames", daemon=True).start()
    return {"ok": True, "state": "pending", "key": key, "svc": {"state": "wait", "worker": ""}, "elapsed": 0.0}


def _set_job(key: str, **kw):
    with _lock:
        j = _jobs.get(key)
        if j is not None:
            j.update(kw)


def _args_of(spec: dict, fset: str, positions: list) -> dict:
    return {"set": fset, "src_kind": spec["src_kind"], "positions": [float(p) for p in positions],
            "width": SETS[fset]["width"], "hdr": bool(spec["hdr"]), "interlaced": bool(spec["interlaced"]),
            "title": int(spec["title"] or 0), "playlist": int(spec["playlist"] if spec["playlist"] is not None else -1)}


def _manager_tools() -> dict:
    return {"ffmpeg": mc.resolve_manager_own_tool("ffmpeg") or shutil.which("ffmpeg") or "", "hbcli": prep.hb_binary()}


def run_local(args: dict, abs_p: str, should_stop=None, kind: str = "frames") -> dict:
    """Náhledy (a od 2.20.0-dev.1 měření zrna, kind = "grain") na Manageru: stejný kód jako worker v samostatném procesu s nižší prioritou."""
    with _local:
        work = os.path.join(prep.TMP_DIR, f"frames-{uuid.uuid4().hex[:12]}")
        os.makedirs(work, exist_ok=True)
        hb_src = prep.bd_names.hb_view(abs_p, prep.MIRROR_DIR) if os.path.isdir(abs_p) else abs_p
        req = {"kind": kind, "args": args, "src": abs_p, "hb_src": hb_src, "work_dir": work, "tools": _manager_tools()}
        here = os.path.dirname(os.path.abspath(__file__))
        cmd = prep._nice_prefix() + [sys.executable, os.path.join(here, "frames_local.py")]
        try:
            p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                 start_new_session=True)
            done, off = threading.Event(), [False]

            def _watch():
                t0 = time.monotonic()
                while not done.wait(0.5):
                    off[0] = bool(should_stop is not None and should_stop())
                    if off[0] or time.monotonic() - t0 > LOCAL_TIMEOUT_S:
                        prep.kill_tree(p, grace=2.0)
                        return
            threading.Thread(target=_watch, name="prep-frames-local-watch", daemon=True).start()
            try:
                out, err = p.communicate(json.dumps(req).encode("utf-8"))
            finally:
                done.set()
            if off[0]:                                     # jiná stopa, jiné místo nebo zavřené okno – není to chyba (2.20.0-dev.16)
                return {"ok": False, "frames": [], "cancelled": True, "err": "cancelled"}
            if p.returncode != 0:
                return {"ok": False, "frames": [], "err": "local_failed",
                        "detail": (err or b"").decode("utf-8", "replace").strip()[-300:]}
            res = json.loads((out or b"{}").decode("utf-8", "replace") or "{}")
            return res if isinstance(res, dict) else {"ok": False, "frames": [], "err": "local_failed"}
        except (OSError, ValueError) as e:
            return {"ok": False, "frames": [], "err": "local_failed", "detail": str(e)[:300]}
        finally:
            shutil.rmtree(work, ignore_errors=True)


def _save(key: str, res: dict, positions: list, by: str) -> bool:
    """Výsledek (worker nebo Manager) → JPEG do mezipaměti. Data se ověří: jen JPEG, nejvýš 12 MB, počet podle zadání."""
    frames = res.get("frames") if isinstance(res.get("frames"), list) else []
    d = _key_dir(key)
    tmp = d + ".tmp-" + uuid.uuid4().hex[:8]
    os.makedirs(tmp, exist_ok=True)
    meta = {"format": FRAMES_FORMAT, "key": key, "created": time.time(), "by": by[:80],
            "method": str(res.get("method") or "")[:20], "err": str(res.get("err") or "")[:60], "frames": []}
    got = 0
    for n in range(len(positions)):
        f = next((x for x in frames if isinstance(x, dict) and int(_num(x.get("i"), -1)) == n), None)
        ent = {"n": n + 1, "pos": positions[n], "file": "", "w": 0, "h": 0}
        if f and f.get("jpg"):
            try:
                data = base64.b64decode(str(f["jpg"]), validate=True)
            except (ValueError, TypeError):
                data = b""
            if data[:2] == b"\xff\xd8" and len(data) <= JPEG_MAX:
                name = f"{n + 1:02d}.jpg"
                with open(os.path.join(tmp, name), "wb") as fh:
                    fh.write(data)
                ent.update(file=name, w=int(_num(f.get("w"))), h=int(_num(f.get("h"))))
                got += 1
        meta["frames"].append(ent)
    if not got:
        shutil.rmtree(tmp, ignore_errors=True)
        return False
    with open(os.path.join(tmp, "meta.json"), "w", encoding="utf-8") as fh:
        json.dump(meta, fh)
    if os.path.isdir(d) and not os.path.islink(d):
        _remove_key_dir(d)
    try:
        os.makedirs(os.path.dirname(d), exist_ok=True)
        os.replace(tmp, d)
    except OSError:
        shutil.rmtree(tmp, ignore_errors=True)
        return False
    return True


def _err_text(code) -> str:
    """Kód chyby náhledu → text pro log Manageru (stejné texty jako na webu: frames_err_<kód>)."""
    c = str(code or "failed")
    return mc.T("frames_err_" + c, default=c) if re.match(r"^[a-z_]{1,40}$", c) else c


def _produce(key: str, spec: dict, fset: str, positions: list):
    """Vlákno jedné žádosti: servisní úloha (worker), jinak Manager; výsledek do mezipaměti, chyba do stavu."""
    with _slots:
        if _stopping.is_set():
            _set_job(key, state="error", since=time.monotonic(), err="cancelled")
            return
        args = _args_of(spec, fset, positions)

        def _status(st, w):
            _set_job(key, svc={"state": st, "worker": w or ""})

        def _local():
            _status("local", "")
            return run_local(args, spec["abs"], should_stop=_stopping.is_set)
        try:
            res = svc.run("frames", int(spec.get("sid") or 0), spec["rel"], args, 0, "", should_stop=_stopping.is_set,
                          on_status=_status, local_fn=_local)
        except Exception as e:
            res = {"ok": False, "frames": [], "err": "failed", "detail": str(e)[:300]}
        res = res if isinstance(res, dict) else {}
        by = str(res.get("by") or "")
        ok = False
        if res.get("frames"):
            try:
                ok = _save(key, res, positions, by)
            except OSError as e:
                res.setdefault("detail", str(e)[:300])
        if ok:
            with _lock:
                _jobs.pop(key, None)
            if res.get("method") in ("hb", "mixed"):
                mc.append_manager_log(mc.T("frames_log_hb", spec.get("name") or spec["rel"], _err_text(res.get("err"))))
            prune_soon()
            return
        err = str(res.get("err") or "no_frames")[:60] if not res.get("cancelled") else "cancelled"
        _set_job(key, state="error", since=time.monotonic(), err=err, detail=str(res.get("detail") or "")[:300])
        if err not in ("cancelled",):
            mc.append_manager_log(mc.T("frames_log_failed", spec.get("name") or spec["rel"], _err_text(err)))


# ------------------------------------------------------------------------------ Původní / Po převodu (skutečná velikost)
def _clamp_int(v, lo, hi, d=0) -> int:
    try:
        return max(lo, min(hi, int(float(v))))
    except (TypeError, ValueError):
        return d


_COLOR_RE = re.compile(r"^(?:[a-zA-Z]{3,20}|0x[0-9a-fA-F]{6}|#[0-9a-fA-F]{6})\Z")


def result_geometry(geo: dict, src_w: int, src_h: int) -> dict:
    """Úprava obrazu podle úlohy (ořez, rozměr, poměr bodu, okraje, otočení) – ověřené hodnoty pro FFmpeg."""
    g = geo if isinstance(geo, dict) else {}
    # Otočení o 90° / 270°: ořez, rozměr a okraje úlohy platí pro otočený obraz (jako HandBrake GUI – RotateGeometry,
    # job_builder.apply_picture); 2.16.0-dev.15 (GUI-2.1.2) – dřív se zdroj nejdřív zmenšil na prohozené rozměry
    rot = _clamp_int(g.get("Rotation"), 0, 270, 0)
    rot = rot if rot in (0, 90, 180, 270) else 0
    if rot in (90, 270):
        src_w, src_h = src_h, src_w
    c = g.get("Cropping") if isinstance(g.get("Cropping"), dict) else {}
    t, b = _clamp_int(c.get("Top"), 0, max(0, src_h - 2)), _clamp_int(c.get("Bottom"), 0, max(0, src_h - 2))
    left, r = _clamp_int(c.get("Left"), 0, max(0, src_w - 2)), _clamp_int(c.get("Right"), 0, max(0, src_w - 2))
    if t + b > src_h - 2:
        t, b = 0, 0
    if left + r > src_w - 2:
        left, r = 0, 0
    w = _clamp_int(g.get("Width"), 16, 8192, src_w - left - r)
    h = _clamp_int(g.get("Height"), 16, 8192, src_h - t - b)
    pax, pay = _clamp_int(g.get("PixelAspectX"), 1, 1000, 1), _clamp_int(g.get("PixelAspectY"), 1, 1000, 1)
    pad = g.get("Padding") if isinstance(g.get("Padding"), dict) else {}
    pm = _clamp_int(pad.get("Mode"), 0, 10, 0)
    pt, pb = (_clamp_int(pad.get("Y"), 0, 4096), _clamp_int(pad.get("Bottom"), 0, 4096)) if pm else (0, 0)
    pl, pr = (_clamp_int(pad.get("X"), 0, 4096), _clamp_int(pad.get("Right"), 0, 4096)) if pm else (0, 0)
    color = str(pad.get("Color") or "black")
    if not _COLOR_RE.match(color):
        color = "black"
    return {"crop": [t, b, left, r], "w": w - w % 2, "h": h - h % 2, "par": [pax, pay],
            "pad": [pt, pb, pl, pr], "color": color.replace("#", "0x"), "rot": rot, "hflip": bool(g.get("FlipVideo"))}


def _render_vf(view: str, gm: dict, src_par: list) -> tuple:
    """(filtry FFmpeg, výsledná šířka, výška) – „source“ = zdroj se čtvercovými body, „result“ = výstup úlohy."""
    if view == "source":
        px, py = src_par
        if px == py:
            return "", 0, 0
        return f"scale=w='trunc(iw*{px}/{py}/2)*2':h=ih,setsar=1", 0, 0
    # nejdřív převrácení a otočení zdroje (HandBrake: zrcadlení se počítá před otočením), pak ořez, rozměr a okraje
    # v otočeném obraze – stejné souřadnice jako v úloze (result_geometry)
    v = []
    if gm["hflip"]:
        v.append("hflip")
    if gm["rot"] == 90:
        v.append("transpose=1")
    elif gm["rot"] == 180:
        v.append("hflip,vflip")
    elif gm["rot"] == 270:
        v.append("transpose=2")
    t, b, left, r = gm["crop"]
    v += [f"crop=iw-{left}-{r}:ih-{t}-{b}:{left}:{t}", f"scale={gm['w']}:{gm['h']}:flags=lanczos"]
    pt, pb, pl, pr = gm["pad"]
    if pt or pb or pl or pr:
        v.append(f"pad=iw+{pl}+{pr}:ih+{pt}+{pb}:{pl}:{pt}:color={gm['color']}")
    px, py = gm["par"]
    if px != py:
        v.append(f"scale=w='trunc(iw*{px}/{py}/2)*2':h=ih")
    v.append("setsar=1")
    return ",".join(v), 0, 0


def view(spec: dict, i: int, view_kind: str, geo: dict = None) -> dict:
    """Jeden snímek editoru ve skutečném rozlišení: „source“ (zdroj) nebo „result“ (jak vyjde z převodu).
    Potřebný snímek zdroje v plném rozlišení se připraví servisní úlohou (stav „pending“), pohled pak složí Manager."""
    if spec.get("error"):
        return {"ok": True, "state": "none", "err": spec["error"]}
    if view_kind not in ("source", "result"):
        return {"ok": False, "state": "none", "err": "bad_view"}
    pos_all = _positions("editor", float(spec["dur"]))
    i = max(0, min(len(pos_all) - 1, int(i)))
    fs = dict(spec, positions=[pos_all[i]])
    st = request(fs, "full")
    if st.get("state") != "ready":
        return st
    key = st["key"]
    fr = (st.get("frames") or [{}])[0]
    src = file_path(key, "01.jpg")
    if not src:
        return {"ok": True, "state": "error", "key": key, "err": "no_frames"}
    sw, sh = int(fr.get("w") or 0), int(fr.get("h") or 0)
    par = (spec.get("geo") or {}).get("par") or [1, 1]
    gm = result_geometry(geo or {}, sw, sh) if view_kind == "result" else None
    vf, _w, _h = _render_vf(view_kind, gm, par)
    if not vf:
        return {"ok": True, "state": "ready", "key": key, "url": f"/api/v2/prep/frames/{key}/01.jpg", "w": sw, "h": sh,
                "pos": fr.get("pos")}
    rk = hashlib.sha256(f"{FRAMES_FORMAT}|{view_kind}|{vf}".encode()).hexdigest()[:16]
    name = f"r_{rk}.jpg"
    out = os.path.join(_key_dir(key), name)
    if not os.path.isfile(out):
        ff = mc.resolve_manager_own_tool("ffmpeg") or shutil.which("ffmpeg") or ""
        if not ff:
            return {"ok": True, "state": "error", "key": key, "err": "ffmpeg_missing"}
        tmp = out + f".tmp-{uuid.uuid4().hex[:6]}.jpg"
        with _lock:
            _viewing[key] = _viewing.get(key, 0) + 1          # S10 (AUD-3.12d): úklid složku mezitím nesmaže
        p = None
        try:
            # S10 (AUD-3.12d): vlastní skupina procesů – po vypršení času se ukončí i FFmpeg pod spouštěčem staticx
            p = subprocess.Popen(prep._nice_prefix() + [ff, "-nostdin", "-hide_banner", "-loglevel", "error", "-i", src,
                                                       "-vf", vf, "-frames:v", "1", "-update", "1", "-q:v", "2", "-y", tmp],
                                 stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL,
                                 start_new_session=True)
            try:
                _o, err_b = p.communicate(timeout=60)
            except subprocess.TimeoutExpired:
                prep.kill_tree(p, grace=2.0)
                return {"ok": True, "state": "error", "key": key, "err": "render_failed", "detail": "timeout"}
            if p.returncode != 0 or not os.path.isfile(tmp):
                return {"ok": True, "state": "error", "key": key, "err": "render_failed",
                        "detail": (err_b or b"").decode("utf-8", "replace")[-200:]}
            os.replace(tmp, out)
        except OSError as e:
            return {"ok": True, "state": "error", "key": key, "err": "render_failed", "detail": str(e)[:200]}
        finally:
            with _lock:
                n_v = _viewing.get(key, 1) - 1
                if n_v > 0:
                    _viewing[key] = n_v
                else:
                    _viewing.pop(key, None)
            try:
                os.remove(tmp)
            except OSError:
                pass
    try:
        with open(out, "rb") as f:
            w, h = _jpeg_size(f.read(65536))
    except OSError:
        w, h = 0, 0
    return {"ok": True, "state": "ready", "key": key, "url": f"/api/v2/prep/frames/{key}/{name}", "w": w, "h": h,
            "pos": fr.get("pos")}


# ------------------------------------------------------------------------------ skutečný převod jednoho místa (2.20.0-dev.10)
TRY_VER = 2                           # stejná jako worker_core.TRY_VER
TRY_IDLE_S = 20.0                     # web se přestal ptát (zavřený editor) → převod zastavit
# co výsledný obraz nemění – kvůli tomu se znovu nepřevádí
TRY_SAME = ("Source", "Destination", "AudioTracks", "SubtitleTracks", "ChapterNames", "IncludeChapterMarkers", "StartPoint", "EndPoint", "PointToPointMode", "MetaData",
            "OptimizeMP4", "Optimize", "IPod5GSupport", "AlignAVStart", "OutputFormat")
_tries = {}                           # úloha v editoru → převod, který se pro ni připravuje; jiné nastavení předchozí zastaví


def try_sig(item: dict) -> str:
    """Otisk všeho, na čem záleží výsledný obraz."""
    t = {k: v for k, v in (item.get("Task") or {}).items() if k not in TRY_SAME}
    return hashlib.sha256(json.dumps([TRY_VER, t, bool(mc.AppState.qsv_low_power)], sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:16]


def try_err() -> str:
    """Proč ukázku teď nemá kdo převést (Manager nepřevádí nikdy)."""
    return "try_mgr_only" if svc.where() == "manager" else "try_no_worker"


def _try_workers(item: dict) -> list:
    """Workery, které tenhle kousek umí převést: nová verze, ověřený kodér grafiky, HandBrake 1.12 pro volby z něj."""
    import job_editor as je
    t = item.get("Task") or {}
    enc = mc.hbe.canonical_encoder_id((t.get("VideoEncoder") or {}).get("ShortName") if isinstance(t.get("VideoEncoder"), dict) else t.get("VideoEncoder"))
    hw = mc.hbe.needs_hw_encoder(enc)
    new = set(je.workers_with_hb("1.12")) if mc.hbx.job_needs_hb112(t) else None
    return [w for w in list(mc.active_workers) if svc.worker_can(w, "try") and (new is None or w in new)
            and (not hw or (enc in mc.worker_verified_encoders(w) and mc.worker_gpu_block_left(w, enc) <= 0))]


def encoded(spec: dict, i: int, item: dict, who: str, retry: bool = False) -> dict:
    """Snímek i editoru po skutečném převodu se současným nastavením úlohy (item): obraz, datový tok v tomhle místě a kdo ho převedl. who = úloha
    v editoru; nové nastavení předchozí převod zastaví."""
    if spec.get("error"):
        return {"ok": True, "state": "none", "err": spec["error"]}
    if not isinstance((item or {}).get("Task"), dict):
        return {"ok": True, "state": "none", "err": "not_found"}
    pos_all = _positions("editor", float(spec["dur"]))
    i = max(0, min(len(pos_all) - 1, int(i)))
    st = request(dict(spec, positions=[pos_all[i]]), "full", retry)
    if st.get("state") != "ready":
        return st
    key, fr = st["key"], (st.get("frames") or [{}])[0]
    name = "e_" + try_sig(item)
    path = os.path.join(_key_dir(key), name)
    try:
        with open(path + ".json", "r", encoding="utf-8") as f:
            m = json.load(f)
        if isinstance(m, dict) and os.path.isfile(path + ".jpg"):
            return {"ok": True, "state": "ready", "key": key, "url": f"/api/v2/prep/frames/{key}/{name}.jpg", "pos": fr.get("pos"),
                    **{k: m.get(k) for k in ("w", "h", "kbps", "fps", "by")}}
    except (OSError, ValueError):
        pass
    def _args():
        gm = result_geometry(item["Task"], int(fr.get("w") or 0), int(fr.get("h") or 0))
        it = {x: item[x] for x in ("Task", "SourceTitleInfo", "HBCluster") if x in item}
        it["HBClusterHW"] = {"hw_decode": False, "qsv_low_power": bool(mc.AppState.qsv_low_power)}
        return {"v": TRY_VER, "src_kind": spec["src_kind"], "pos": float(pos_all[i]), "item": it, "geo": {"crop": gm["crop"], "pad": gm["pad"], "rot": gm["rot"], "hflip": gm["hflip"]},
                "par": gm["par"], "hdr": bool(spec["hdr"]), "interlaced": bool(spec["interlaced"]), "title": int(spec["title"] or 0),
                "playlist": int(spec["playlist"] if spec["playlist"] is not None else -1)}

    def _save_try(res):
        _put(path + ".jpg", res.get("jpg"), lambda d: d[:2] == b"\xff\xd8" and len(d) <= JPEG_MAX)
        _put_json(path + ".json", {"w": int(_num(res.get("w"))), "h": int(_num(res.get("h"))), "kbps": int(_num(res.get("kbps"))), "fps": round(_num(res.get("fps")), 1),
                                   "diff": _num(res.get("diff")), "by": str(res.get("by") or "")[:80]})
        import size_test
        size_test.note_place(spec, item, i, int(_num(res.get("kbps"))), _num(res.get("fps")))                # totéž místo v tabulce velikostí (2.20.0-dev.16)
    return _make(f"{key}|{name}", key, who, retry, spec, "try", _args, _save_try, lambda a, stop: {"ok": False, "err": try_err()}, allow=lambda: _try_workers(item))


def _put(path: str, b64, good):
    """Data z workeru → soubor v mezipaměti; co neprojde kontrolou, se neuloží."""
    data = base64.b64decode(str(b64 or ""), validate=True)
    if not good(data):
        raise ValueError("bad_data")
    _swap(path, data)


def _put_json(path: str, d: dict):
    _swap(path, json.dumps(d).encode("utf-8"))


def _swap(path: str, data: bytes):
    tmp = f"{path}.tmp-{uuid.uuid4().hex[:6]}"
    try:
        with open(tmp, "wb") as f:
            f.write(data)
        os.replace(tmp, path)
    except OSError:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def _make(k: str, key: str, who: str, retry: bool, spec: dict, kind: str, args, save, local, allow=None) -> dict:
    """Převod pro editor (skutečný převod „try“, ukázka „clip“), který v mezipaměti není: když už běží nebo se nepovedl, jen jeho stav, jinak ho
    spustí. Jiný převod pro stejné místo webu (who) předchozí zastaví. local(args, stop) = co dělat, když ho worker nevezme."""
    now = time.monotonic()
    with _lock:
        j = _jobs.get(k)
        if j is not None and j["state"] == "pending":
            j["asked"] = now
            return {"ok": True, "state": "pending", "key": key, "svc": dict(j.get("svc") or {}), "frac": round(float(j.get("frac") or 0), 2)}
        if j is not None and not retry and now - j["since"] < ERROR_HOLD_S:
            return {"ok": True, "state": "error", "key": key, "err": j.get("err") or "", "detail": j.get("detail") or ""}
        _jobs[k] = {"state": "pending", "since": now, "asked": now, "svc": {"state": "queue", "worker": ""}, "frac": 0.0}
        _tries[who] = k
        while len(_tries) > 50:
            _tries.pop(next(iter(_tries)))
    threading.Thread(target=_make_run, args=(k, key, who, dict(spec), kind, args, save, local, allow), name="prep-" + kind, daemon=True).start()
    return {"ok": True, "state": "pending", "key": key, "svc": {"state": "queue", "worker": ""}, "frac": 0.0}


def _make_run(k: str, key: str, who: str, spec: dict, kind: str, args, save, local, allow):
    """Vlákno jednoho převodu: servisní úloha, výsledek do mezipaměti, chyba do stavu."""
    def _stop():
        with _lock:
            j = _jobs.get(k) or {}
            return _stopping.is_set() or _tries.get(who) != k or time.monotonic() - float(j.get("asked") or 0) > TRY_IDLE_S
    with _lock:
        _viewing[key] = _viewing.get(key, 0) + 1                # úklid složku mezitím nesmaže
    try:
        a = args()
        res = svc.run(kind, int(spec.get("sid") or 0), spec["rel"], a, 0, "", should_stop=_stop, on_status=lambda st, w: _set_job(k, svc={"state": st, "worker": w or ""}),
                      on_frac=lambda x: _set_job(k, frac=x), local_fn=lambda: local(a, _stop), allow=allow() if allow is not None else None)
        res = res if isinstance(res, dict) else {}
        if res.get("ok"):
            save(res)
            with _lock:
                _jobs.pop(k, None)
            prune_soon()
            return
        err, detail = "cancelled" if res.get("cancelled") else str(res.get("err") or ""), str(res.get("detail") or "")[:300]
    except Exception as e:
        mc.logger.error(f"prep {kind}: {e}", exc_info=True)
        err, detail = "", str(e)[:300]
    finally:
        with _lock:
            n = _viewing.get(key, 1) - 1
            if n > 0:
                _viewing[key] = n
            else:
                _viewing.pop(key, None)
    if err == "cancelled":                                     # jiné nastavení nebo zavřený editor – příště znovu
        with _lock:
            _jobs.pop(k, None)
        return
    err = (err or kind + "_failed")[:60]
    _set_job(k, state="error", since=time.monotonic(), err=err, detail=detail)
    if err != "try_no_worker":
        mc.append_manager_log(mc.T("frames_log_failed", spec.get("name") or spec["rel"], _err_text(err) + (f" ({detail})" if detail else "")))


# ------------------------------------------------------------------------------ ukázka se zvukem (2.20.0-dev.12)
CLIP_VER = 1                          # stejná jako worker_core.CLIP_VER
CLIP_SECS = 25
CLIP_MAX = 20 << 20


def sample(spec: dict, fset: str, i: int, opt: dict, who: str, retry: bool = False) -> dict:
    """Ukázka se zvukem od místa náhledu i. opt = {"audio": číslo stopy v HandBrake (0 = bez zvuku), "sub": titulky do obrazu (0 = bez), "forced": jen
    vynucené, "geo": ořez a otočení podle úlohy v editoru}."""
    if spec.get("error"):
        return {"ok": True, "state": "none", "err": spec["error"]}
    if int(spec.get("title") or 0) < 1:
        return {"ok": True, "state": "none", "err": "no_title"}
    pos_all, dur = _positions(fset, float(spec["dur"])), float(spec["dur"])
    i = max(0, min(len(pos_all) - 1, int(i)))
    pos = round(max(0.0, min(pos_all[i], dur - CLIP_SECS)), 1)
    g = spec.get("geo") or {}
    gm = result_geometry(opt.get("geo") or {}, int(g.get("w") or 0) or 8192, int(g.get("h") or 0) or 8192)
    a = {"v": CLIP_VER, "src_kind": spec["src_kind"], "title": int(spec["title"]), "pos": pos, "secs": CLIP_SECS, "audio": _clamp_int(opt.get("audio"), 0, 999),
         "sub": _clamp_int(opt.get("sub"), 0, 999), "forced": bool(opt.get("forced")), "crop": gm["crop"], "rot": gm["rot"], "hflip": gm["hflip"],
         "hdr": bool(spec["hdr"]), "interlaced": bool(spec["interlaced"])}
    key = frames_key(spec, "clip", [pos])
    name = "c_" + hashlib.sha256(json.dumps(a, sort_keys=True).encode()).hexdigest()[:16] + ".mp4"
    path = os.path.join(_key_dir(key), name)
    if file_path(key, name):
        return {"ok": True, "state": "ready", "key": key, "url": f"/api/v2/prep/frames/{key}/{name}", "pos": pos, "secs": min(CLIP_SECS, int(dur))}

    def _save_clip(res):
        os.makedirs(_key_dir(key), exist_ok=True)
        _put_json(os.path.join(_key_dir(key), "meta.json"), {"format": FRAMES_FORMAT, "key": key, "created": time.time(), "frames": []})
        _put(path, res.get("mp4"), lambda d: d[4:8] == b"ftyp" and len(d) <= CLIP_MAX)
    return _make(f"{key}|{name}", key, who, retry, spec, "clip", lambda: a, _save_clip, lambda args, stop: run_local(args, spec["abs"], should_stop=stop, kind="clip"))


def _jpeg_size(b: bytes) -> tuple:
    i = 2
    while i + 9 < len(b) and b[i] == 0xFF:
        mk = b[i + 1]
        if mk in (0xC0, 0xC1, 0xC2, 0xC3):
            return int.from_bytes(b[i + 7:i + 9], "big"), int.from_bytes(b[i + 5:i + 7], "big")
        if mk in (0xD8, 0x01) or 0xD0 <= mk <= 0xD7:
            i += 2
            continue
        i += 2 + int.from_bytes(b[i + 2:i + 4], "big")
    return 0, 0
