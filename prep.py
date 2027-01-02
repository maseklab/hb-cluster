# ==============================================================================
# HB CLUSTER MANAGER - PŘÍPRAVA ÚLOH VE WEBU (prep.py, 2.16.0 – záložka Nové úlohy, BETA)
# ==============================================================================
"""Nové úlohy bez HandBrake GUI – první krok (2.16.0-dev.1): načtení zdrojů z Inputs.

1. Nalezení: vybrané soubory a složky v Inputs (i s podsložkami) → zdroje: video soubor, ISO, složka Blu-ray (BDMV)
   nebo DVD (VIDEO_TS). Složka disku je jeden zdroj; do ní se nesestupuje.
2. Struktura (bez dekódování obrazu): Blu-ray z playlistů a popisů klipů (disc_structure.py), u ISO malé soubory
   vybere 7-Zip, soubory přečte ffprobe. DVD jde rovnou na sken HandBrake.
3. Sken HandBrake (--scan --json) na Manageru se stejným počtem náhledů jako HandBrake GUI (ořez pak odpovídá GUI):
   u souboru jeho titul, u Blu-ray jen hlavní film (2.16.0-dev.5; další tituly až po zaškrtnutí v seznamu titulů –
   fronta skenů titulů na pozadí; číslo titulu se ověří podle playlistu ve výsledku skenu), u DVD celý disk. Nejvýš 1–2 skeny najednou (Nastavení v záložce), s nižší prioritou procesu.
4. Mezipaměť v /data/prep/cache podle zdroje (cesta, velikost, čas změny, u složky disku otisk souborů) a verze
   HandBrake – znovu přidaný zdroj naskočí hned, vydrží i restart Manageru.

Zdroje se jen čtou: nic se nezapisuje do Inputs (dočasné soubory jen v /data/prep/tmp). Všechny cesty musí ležet
uvnitř Inputs (absolutní cesty mimo, „..“ ani symbolický odkaz ven se nepoužijí).
"""

import os
import re
import json
import time
import unicodedata
import uuid
import signal
import shutil
import sys
import hashlib
import datetime
import threading
from contextlib import contextmanager
import subprocess
from collections import deque

from sqlalchemy import event as _sa_event
from sqlalchemy import func as _sa_func, or_ as _sa_or

import models
import manager_core as mc
import bd_names  # noqa: E402  (workers/bd_names.py – zrcadlo Blu-ray s nesprávnými názvy souborů; cestu přidá manager_core)
import disc_structure as ds
import disc_titles as dt
import media_names as mn
import source_check  # je zdroj celý? (2.20.0-dev.7)
import service_tasks as svc   # 2.16.0-dev.6: sken na workeru (servisní úloha), jinak na Manageru jako dřív
from database import SessionLocal, DATA_DIR, set_tx_immediate

PREP_DIR = os.path.join(DATA_DIR, "prep")
CACHE_DIR = os.path.join(PREP_DIR, "cache")
TMP_DIR = os.path.join(PREP_DIR, "tmp")
MIRROR_DIR = os.path.join(PREP_DIR, "mirror")   # zrcadla Blu-ray s nesprávnými názvy souborů (workers/bd_names.py)
CACHE_FORMAT = 2                    # zvýšit, když se změní obsah mezipaměti (struktura, sken); 2 = dev.2 (tituly
                                    # Blu-ray přesně jako libbluray 1.4 – stopy STN, kapitoly, zvuk z vybraného úseku)
INFO_FORMAT = 4                     # zvýšit, když se změní souhrn pro tabulku (build_info) – stačí přepočítat z mezipaměti;
                                    # 3 = 2.16.0-dev.10 (HDR: Dolby Vision se základem, HDR10+ i u souborů – hdr_fields)
                                    # 4 = 2.16.0-dev.14 (prokládání a HDR10+ ze struktury / ffprobe sken nepřepíše, DVD)
FOLDERS_FILE = os.path.join(PREP_DIR, "folders.json")
TIMES_FILE = os.path.join(PREP_DIR, "scan_times.json")     # naučené časy skenů podle stroje a druhu zdroje (2.16.0-dev.19)
BROWSE_SLOW_S = 10.0                # výběr zdrojů: delší čtení složky se zapíše do logu Manageru (2.16.0-dev.31)
FOLDER_FORMAT = 2                # 2 (2.16.0-dev.31): počty videí podle přípony (ext_n) – starší záznamy se spočítají znovu
FOLDER_STALE_S = 300                # údaje o složce starší než 5 min se ukážou hned a přepočítají na pozadí
FOLDER_MAX_ENTRIES = 100000         # pojistka pro jednu složku (položek při procházení)
FOLDER_MAX_S = 60.0
FOLDER_CACHE_MAX = 20000
CACHE_MAX_BYTES = 256 * 1024 * 1024
CACHE_MAX_FILES = 20000

VIDEO_EXTS = (".mkv", ".mp4", ".m4v", ".ts", ".m2ts", ".mts", ".mov", ".avi", ".webm", ".mpg", ".mpeg", ".wmv")
ISO_EXTS = (".iso",)
SKIP_DIRS = {"@eadir", "#recycle", "#snapshot", "$recycle.bin", "system volume information", "lost+found", ".trash",
             "sample", "samples"}
SAMPLE_RE = re.compile(r"(^|[\W_])sample([\W_]|$)", re.I)
SAMPLE_MAX_BYTES = 1024 ** 3        # „sample“ v názvu: ukázka scény (malá); větší soubor je film (např. „The Sample“)

MAX_ADD_SOURCES = 2000              # jedno přidání (složka se stovkami filmů je v pořádku)
MAX_SOURCES_TOTAL = 5000
MAX_WALK_ENTRIES = 200000
MAX_DEPTH = 16
MAX_BROWSE_ENTRIES = 2000

HB_PREVIEWS = 10                    # jako HandBrake GUI (Předvolby → Pokročilé → počet náhledů při skenu)
ISO_LIST_PREVIEWS = 3               # totéž u ISO z vlastní čtečky – HandBrake 1.12 dělá nejméně 3 náhledy (2.17.0-dev.8)
HB_MIN_DURATION = 10                # jako HandBrake GUI (nejkratší titul v sekundách)
HB_LIST_PREVIEWS = 2                # rychlý sken celého Blu-ray jen kvůli číslům titulů (s 1 náhledem HandBrake titul
                                    # „zkouší víc“ a může ho vynechat)
MAIN_CANDIDATES = 3
SCAN_THREADS = 40                   # vlákna, která čekají na výsledek skenu (2.16.0-dev.19: worker jich dělá víc najednou)
SCAN_AHEAD = 3                      # o kolik skenů víc, než je volných míst – servisní úlohy z nich plánují, kdo co vezme
TITLES_AHEAD = 4                    # … a o kolik navíc smějí zaškrtnuté tituly (nečekají, až doběhne dávka)
PRIO_TITLE = 1                      # servisní úlohy: zaškrtnutý titul (uživatel čeká v seznamu titulů)
PRIO_BATCH = 2                      # načtení dávky; otevřený detail zdroje má přednost (service_tasks, 0)
SCAN_TIMEOUT_S = 1800
PRESENCE_CHECK_S = 120
STRUCT_TIMEOUT_S = 180

ACTIVE_STATUSES = ("waiting", "reading", "scan_wait", "scanning")
QUEUE_JOB_STATUSES = ("WAITING", "PAUSED", "STAGING", "PREMUX", "IN_PROGRESS", "COPYING", "WAITING_DISK")


# ------------------------------------------------------------------------------ cesty (jen uvnitř Inputs)
def inputs_root() -> str:
    return mc.get_manager_inputs_dir()


def _jdict(raw) -> dict:
    """JSON → slovník; poškozený záznam nebo jiný typ (seznam, null) → {}. S10 (2.16.0-dev.16, AUD-3.12e): dřív
    platný JSON jiného typu shodil čtení (AttributeError) místo bezpečné výchozí hodnoty."""
    try:
        d = json.loads(raw) if raw else {}
    except (ValueError, TypeError):
        return {}
    return d if isinstance(d, dict) else {}


def _real(p: str) -> str:
    return os.path.realpath(p)


def resolve_rel(rel) -> str:
    """Cesta relativní k Inputs → absolutní. Odmítne „..“, nulové znaky, absolutní cesty mimo Inputs a symbolické
    odkazy, které vedou ven (ValueError)."""
    root = inputs_root()
    s = str(rel if rel is not None else "")
    if "\x00" in s:
        raise ValueError("bad_path")
    s = s.replace("\\", "/")
    if os.path.isabs(s):
        if not mc.is_path_within(root, s):
            raise ValueError("outside_inputs")
        s = os.path.relpath(_real(s), _real(root)).replace("\\", "/")
        if s == ".":
            s = ""
    parts = [p for p in s.split("/") if p not in ("", ".")]
    if any(p == ".." for p in parts):
        raise ValueError("bad_path")
    full = os.path.join(root, *parts) if parts else root
    if not mc.is_path_within(root, full):
        raise ValueError("outside_inputs")
    return full


def to_rel(abs_path: str) -> str:
    root = inputs_root()
    try:
        r = os.path.relpath(_real(abs_path), _real(root)).replace("\\", "/")
    except ValueError:
        return ""
    return "" if r == "." else r


def _hidden(name: str) -> bool:
    n = name.lower()
    return name.startswith((".", "@", "#", "$", "._")) or n in SKIP_DIRS


def _kind_of_dir(path: str):
    """(druh, kořen disku) pro složku: ("bd", kořen) / ("dvd", kořen) / ("", "")."""
    r = ds.bd_root_of(path)
    if r:
        return "bd", r
    r = ds.dvd_root_of(path)
    if r:
        return "dvd", r
    return "", ""


def _is_sample(name: str, size: int) -> bool:
    return bool(SAMPLE_RE.search(os.path.splitext(name)[0])) and 0 <= int(size or 0) < SAMPLE_MAX_BYTES


def _size_of(entry) -> int:
    try:
        return entry.stat().st_size
    except OSError:
        return 0


def _kind_of_file(name: str) -> str:
    n = name.lower()
    if n.endswith(ISO_EXTS):
        return "iso"
    if n.endswith(VIDEO_EXTS):
        return "file"
    return ""


# ------------------------------------------------------------------------------ procházení (výběr zdroje)
def browse(rel: str = "", nearest: bool = False) -> dict:
    """Obsah složky v Inputs pro výběr zdroje: složky (u disků druh; velikost a obsah z mezipaměti – počítá se na
    pozadí) a video soubory / ISO (u dílu seriálu štítek S01E02). Ukázky (sample) jsou vidět, ale nejdou vybrat.
    Nic nečte uvnitř souborů.
    nearest (2.16.0-dev.26) = složka mezitím zmizela (převedený film už někdo smazal nebo přesunul) → nejbližší
    nadřazená, která existuje; „missing“ = cesta, která chybí."""
    t0 = time.monotonic()
    tk = [0.0]                                   # čas ve zjišťování druhu podsložek (disk Blu-ray / DVD)
    root = inputs_root()
    if not os.path.isdir(root):
        return {"ok": False, "detail": "inputs_missing", "root": root}
    cur, missing = resolve_rel(rel), ""
    if not os.path.isdir(cur):
        if not nearest:
            raise ValueError("not_a_folder")
        missing = to_rel(cur)
        while len(cur) > len(root) and not os.path.isdir(cur):
            cur = os.path.dirname(cur)
        if not os.path.isdir(cur) or not mc.is_path_within(root, cur):
            cur = root
    cur_rel = to_rel(cur)
    kind_here, _ = _kind_of_dir(cur)
    own_seasons = mn.seasons_of_name(os.path.basename(cur))
    hint = own_seasons[0] if len(own_seasons) == 1 and own_seasons[0] > 0 else None
    dirs, files, hidden = [], [], 0
    try:
        entries = sorted(os.scandir(cur), key=lambda e: e.name.lower())
    except OSError as e:
        raise ValueError(f"unreadable: {e.strerror or e}")
    for e in entries[:MAX_BROWSE_ENTRIES * 2]:
        sample_dir = e.name.lower() in ("sample", "samples")
        if _hidden(e.name) and not sample_dir:
            hidden += 1
            continue
        try:
            is_dir = e.is_dir(follow_symlinks=True)
            if e.is_symlink() and not mc.is_path_within(root, e.path):
                hidden += 1
                continue
        except OSError:
            continue
        rel_e = (cur_rel + "/" + e.name) if cur_rel else e.name
        if is_dir:
            if sample_dir:
                dirs.append({"name": e.name, "rel": rel_e, "kind": "", "sample": True})
                continue
            t_k = time.monotonic()
            k, _ = _kind_of_dir(e.path)
            tk[0] += time.monotonic() - t_k
            if not k and e.name.upper() in ("BDMV", "VIDEO_TS") and kind_here:
                continue                       # vnitřek disku – zdrojem je složka disku
            try:
                d_mtime = e.stat(follow_symlinks=True).st_mtime
            except OSError:
                d_mtime = 0
            dirs.append({"name": e.name, "rel": rel_e, "kind": k, "remux": mn.is_remux(e.name),
                         "seasons": mn.seasons_of_name(e.name)[:20], "mtime": d_mtime})
        else:
            k = _kind_of_file(e.name)
            if not k:
                hidden += 1
                continue
            try:
                st = e.stat()
                size, mtime = st.st_size, st.st_mtime
            except OSError:
                size, mtime = 0, 0
            it = {"name": e.name, "rel": rel_e, "kind": k, "size": size, "mtime": mtime}
            if _is_sample(e.name, size):
                it["sample"] = True
            else:
                it["ep"] = mn.episode_label(e.name, hint) if k == "file" else ""
                it["remux"] = mn.is_remux(e.name)
            files.append(it)
        if len(dirs) + len(files) >= MAX_BROWSE_ENTRIES:
            break
    t_list = time.monotonic()
    listed = _listed_rels([d["rel"] for d in dirs if d.get("kind")] + [f["rel"] for f in files if not f.get("sample")])
    for it in dirs + files:
        it["in_list"] = it["rel"] in listed
    # Stav ve výběru (2.16.0-dev.4): u souboru a disku ve frontě / převedeno (stejný index jako stav v seznamu),
    # u složky počty uvnitř – index úloh se projde jednou za dotaz, zdroje ze seznamu jedním dotazem do databáze
    try:
        _picker_marks(cur_rel, dirs, files)
    except Exception as e:                                # výběr musí fungovat i bez stavu
        mc.logger.warning(f"prep browse marks: {e}")
    t_marks = time.monotonic()
    infos = FOLDERS.lookup([d["rel"] for d in dirs if not d.get("sample")], request=True)
    for d in dirs:
        if not d.get("sample"):
            d["info"], d["fresh"] = infos.get(d["rel"], (None, False))
    t_end = time.monotonic()
    if t_end - t0 >= BROWSE_SLOW_S:              # 2.16.0-dev.31: pomalá složka do logu, ať jde dohledat, co zdrželo
        try:
            ms = lambda a: a * 1000.0             # noqa: E731 – _fmt_s bere milisekundy
            mc.append_manager_log(mc.T("prep_log_browse_slow", cur_rel or "Inputs", _fmt_s(ms(t_end - t0)), _fmt_s(ms(t_list - t0)),
                                       _fmt_s(ms(tk[0])), _fmt_s(ms(t_marks - t_list)), _fmt_s(ms(t_end - t_marks)), len(dirs) + len(files)))
        except Exception:
            pass
    parent = None
    if cur_rel:
        parent = cur_rel.rsplit("/", 1)[0] if "/" in cur_rel else ""
    return {"ok": True, "rel": cur_rel, "missing": missing, "parent": parent, "root_name": os.path.basename(os.path.normpath(root)) or root,
            "kind": kind_here, "dirs": dirs, "files": files, "hidden": hidden,
            "truncated": len(dirs) + len(files) >= MAX_BROWSE_ENTRIES}


def _picker_marks(cur_rel: str, dirs: list, files: list):
    pre = (cur_rel + "/") if cur_rel else ""
    db = SessionLocal()
    try:
        listed = [r[0] for r in db.query(models.PrepSource.rel_path).filter(models.PrepSource.rel_path.like(pre + "%")).all()]
    finally:
        db.close()
    inside = {}
    for x in listed:
        if not x.startswith(pre):
            continue
        child = x[len(pre):].split("/", 1)
        if len(child) == 2:                     # zdroj uvnitř podsložky
            inside[child[0]] = inside.get(child[0], 0) + 1
    idx = job_source_index()
    cur_key = "/".join(_path_parts(cur_rel)) if cur_rel else ""
    kpre = (cur_key + "/") if cur_key else ""
    want = {d["name"].lower(): d for d in dirs if not d.get("sample") and not d.get("kind")}
    agg = {}
    for k, rec in idx.items():
        if kpre and not k.startswith(kpre):
            continue
        rest = k[len(kpre):].split("/", 1)
        if len(rest) < 2 or rest[0] not in want:
            continue
        a = agg.setdefault(rest[0], {"q": set(), "d": set(), "f": set()})
        for kk in ("q", "d", "f"):
            a[kk].update(rec.get(kk) or [])
    for d in dirs:
        d["listed_inside"] = inside.get(d["name"], 0)
        if d.get("sample"):
            continue
        if d.get("kind"):                       # složka disku = jeden zdroj
            d["marks"] = job_marks_for(d["rel"], idx)
            continue
        a = agg.get(d["name"].lower())
        if a:
            d["marks"] = {"queued": len(a["q"]), "done": len(a["d"] - a["q"]), "failed": len(a["f"] - a["d"] - a["q"]),
                          "ids": sorted(a["q"] | a["d"])[:5]}
        else:
            d["marks"] = {}
    for f in files:
        if not f.get("sample"):
            f["marks"] = job_marks_for(f["rel"], idx, f.get("size"))
    for x in dirs + files:                      # film, který už je převedený nebo čeká z jiného zdroje (2.19.0-dev.4)
        if not x.get("sample"):
            x["film_else"] = film_elsewhere(film_of(x["rel"], x["name"], x.get("kind") or ("file" if x in files else "bd")), x.get("marks"), idx)


# ------------------------------------------------------------------------------ velikost a obsah složek (na pozadí)
def folder_summary(path: str) -> dict:
    """Celá složka (i podsložky): velikost všech souborů (bez systémových složek NASu), počet videí a ISO, disky
    Blu-ray / DVD uvnitř, ukázky, REMUX, seriál. Jen názvy a velikosti (stat) – do souborů nečte."""
    t0 = time.monotonic()
    root = inputs_root()
    size = n_files = n_samples = walked = 0
    videos, direct_videos, isos, discs, child_dirs = [], [], [], [], []
    ext = {}
    biggest = None
    remux = mn.is_remux(os.path.basename(path))
    truncated = False
    stack = [(path, 0, "", False)]                   # (složka, hloubka, kořen disku, ve kterém leží, ve složce Sample)
    while stack and not truncated:
        folder, depth, in_disc, in_sample = stack.pop()
        if depth > MAX_DEPTH:
            truncated = True
            break
        try:
            entries = list(os.scandir(folder))
        except OSError:
            continue
        for e in entries:
            walked += 1
            if walked > FOLDER_MAX_ENTRIES or time.monotonic() - t0 > FOLDER_MAX_S:
                truncated = True
                break
            name = e.name
            try:
                if e.is_symlink():
                    if not mc.is_path_within(root, e.path) or e.is_dir(follow_symlinks=True):
                        continue                      # odkazy ven a odkazy na složky nesledovat (smyčky)
                is_dir = e.is_dir(follow_symlinks=False)
            except OSError:
                continue
            if is_dir:
                low = name.lower()
                if depth == 0:
                    child_dirs.append(name)
                sample = in_sample or low in ("sample", "samples")
                if not sample and _hidden(name):
                    continue                          # @eaDir, #recycle … se do velikosti nepočítají
                disc = in_disc
                if not in_disc and not sample:
                    k, droot = _kind_of_dir(e.path)
                    if k:
                        disc = droot
                        if len(discs) < 50:
                            discs.append({"kind": k, "rel": to_rel(droot), "name": os.path.basename(droot)})
                        remux = remux or mn.is_remux(name)
                stack.append((e.path, depth + 1, disc, sample))
                continue
            try:
                sz = e.stat(follow_symlinks=True).st_size
            except OSError:
                continue
            size += sz
            n_files += 1
            if in_disc:
                continue                              # obsah disku (m2ts, VOB) nejsou samostatná videa
            k = _kind_of_file(name)
            if not k:
                continue
            if in_sample or _is_sample(name, sz):
                n_samples += 1
                continue
            remux = remux or mn.is_remux(name)
            if k == "iso":
                isos.append(name)
                continue
            videos.append(name)
            if depth == 0:
                direct_videos.append(name)
            x = os.path.splitext(name)[1].lower().lstrip(".")
            ext[x] = ext.get(x, 0) + 1
            if biggest is None or sz > biggest["size"]:
                biggest = {"name": name, "size": sz}
    disc_names = [d["name"] for d in discs]
    series = mn.series_summary(os.path.basename(path), child_dirs + [n for n in isos], videos, direct_videos)
    if series is None and len(discs) >= 2:
        series = mn.series_summary(os.path.basename(path), disc_names, [], [])
    top_ext = sorted(ext.items(), key=lambda kv: (-kv[1], kv[0]))[:4]
    return {"v": FOLDER_FORMAT, "size": size, "files": n_files, "videos": len(videos), "ext": [x for x, _ in top_ext],
            "ext_n": [c for _, c in top_ext],
            "isos": len(isos), "iso_name": isos[0] if len(isos) == 1 else "", "n_discs": len(discs), "discs": discs[:20],
            "samples": n_samples, "remux": remux, "series": series, "biggest": biggest, "truncated": truncated,
            "ms": int((time.monotonic() - t0) * 1000)}


class _Folders:
    """Velikost a obsah složek pro výběr zdrojů: počítá jedno vlákno na pozadí (nejdřív právě otevřená složka),
    výsledky v paměti a v /data/prep/folders.json – po znovuotevření se ukážou hned a starší než 5 min se přepočítají."""

    def __init__(self):
        self.lock = threading.Lock()
        self.cond = threading.Condition(self.lock)
        self.q = deque()
        self.queued = set()
        self.cache = None
        self.dirty = False
        self.last_save = 0.0
        self.thread = None
        self.busy = ""
        self.stopping = False

    def _ensure(self):
        if self.cache is None:
            self.cache = {}
            try:
                with open(FOLDERS_FILE, "r", encoding="utf-8") as f:
                    d = json.load(f)
                if isinstance(d, dict) and d.get("format") == FOLDER_FORMAT and isinstance(d.get("items"), dict):
                    self.cache = d["items"]
            except (OSError, ValueError):
                pass
        if self.thread is None or not self.thread.is_alive():
            self.stopping = False
            self.thread = threading.Thread(target=self._loop, name="hb-prep-folders", daemon=True)
            self.thread.start()

    @staticmethod
    def _mtime(abs_p):
        try:
            return int(os.stat(abs_p).st_mtime)
        except OSError:
            return None

    def lookup(self, rels, request=True) -> dict:
        """rel → (údaje nebo None, aktuální). Chybějící a zastaralé zařadí k přepočtu (request=True)."""
        out, want, mt = {}, [], {}
        now = time.time()
        for rel in rels or []:                       # disk mimo zámek: když neodpovídá, nečekají na něj ostatní (2.19.0-dev.7)
            try:
                mt[rel] = self._mtime(resolve_rel(rel))
            except ValueError:
                continue
        with self.lock:
            self._ensure()
            for rel, m in mt.items():
                ent = self.cache.get(rel)
                fresh = bool(ent) and now - float(ent.get("t") or 0) < FOLDER_STALE_S and ent.get("m") == m
                out[rel] = ((ent or {}).get("s"), fresh)
                if not fresh and rel not in self.queued and rel != self.busy:
                    want.append(rel)
            if request and want:
                for rel in reversed(want):          # nejdřív to, co uživatel právě vidí
                    self.q.appendleft(rel)
                    self.queued.add(rel)
                self.cond.notify_all()
        return out

    def pending(self, rels) -> list:
        with self.lock:
            return [r for r in rels or [] if r in self.queued or r == self.busy]

    def _loop(self):
        while True:
            with self.lock:
                while not self.stopping and not self.q:
                    self.cond.wait(10)
                    if not self.q and self.dirty:
                        break
                if self.stopping:
                    return
                rel = self.q.popleft() if self.q else None
                if rel is not None:
                    self.queued.discard(rel)
                    self.busy = rel
            if rel is not None:
                try:
                    abs_p = resolve_rel(rel)
                    m = self._mtime(abs_p)
                    s = folder_summary(abs_p) if os.path.isdir(abs_p) else None
                except Exception as e:
                    mc.logger.debug(f"prep: folder {rel}: {e}")
                    s, m = None, None
                with self.lock:
                    self.busy = ""
                    if s is not None:
                        self.cache[rel] = {"t": time.time(), "m": m, "s": s}
                        self.dirty = True
            self._save()

    def _save(self, force=False):
        with self.lock:
            if not self.dirty or (not force and time.monotonic() - self.last_save < 5 and self.q):
                return
            items = self.cache
            if len(items) > FOLDER_CACHE_MAX:
                keep = sorted(items.items(), key=lambda kv: -float(kv[1].get("t") or 0))[:FOLDER_CACHE_MAX]
                items = self.cache = dict(keep)
            data = json.dumps({"format": FOLDER_FORMAT, "items": items}, ensure_ascii=False, separators=(",", ":"))
            self.dirty = False
            self.last_save = time.monotonic()
        try:
            os.makedirs(PREP_DIR, exist_ok=True)
            # S10 (2.16.0-dev.16, AUD-3.12f): vlastní dočasný soubor pro každý zápis – vlákno složek a vypnutí Manageru
            # mohou ukládat současně (dřív oba přes folders.json.tmp → poškozený soubor nebo FileNotFoundError)
            tmp = f"{FOLDERS_FILE}.{os.getpid()}.{threading.get_ident()}.tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                f.write(data)
            os.replace(tmp, FOLDERS_FILE)
        except OSError as e:
            mc.logger.debug(f"prep: folders save: {e}")

    def stop(self):
        with self.lock:
            self.stopping = True
            self.cond.notify_all()
        self._save(force=True)


FOLDERS = _Folders()


def folder_infos(rels) -> dict:
    """Pro výběr zdrojů (dotazuje se, dokud se počítá): {rel: {"info", "fresh"}} a seznam ještě počítaných."""
    rels = [str(r)[:1000] for r in (rels or [])][:MAX_BROWSE_ENTRIES]
    got = FOLDERS.lookup(rels, request=True)
    pend = set(FOLDERS.pending(rels))
    return {"ok": True, "items": {r: {"info": i, "fresh": f and r not in pend} for r, (i, f) in got.items()},
            "pending": sorted(pend)}


def _listed_rels(rels) -> set:
    out = set()
    if not rels:
        return out
    db = SessionLocal()
    try:
        for i in range(0, len(rels), 500):
            out.update(r[0] for r in db.query(models.PrepSource.rel_path).filter(models.PrepSource.rel_path.in_(rels[i:i + 500])).all())
    finally:
        db.close()
    return out


# ------------------------------------------------------------------------------ nalezení zdrojů
def discover(rel_paths, recursive: bool = True, limit: int = MAX_ADD_SOURCES) -> dict:
    """Vybrané položky → seznam zdrojů. Složka disku = jeden zdroj, jinak se prochází (s podsložkami, je-li recursive)."""
    t0 = time.monotonic()
    root = inputs_root()
    found, skipped = [], []
    seen_abs = set()
    visited_real = set()
    walked = [0]

    def add(kind, path, name=None):
        ap = os.path.normpath(path)
        key = _real(ap)
        if key in seen_abs:
            return
        if len(found) >= limit:
            skipped.append({"rel": to_rel(ap), "reason": "limit"})
            return
        seen_abs.add(key)
        try:
            st = os.stat(ap)
            size = st.st_size if kind in ("file", "iso") else 0
            mtime = st.st_mtime
        except OSError:
            size, mtime = 0, 0.0
        found.append({"rel": to_rel(ap), "abs": ap, "kind": kind, "name": name or os.path.basename(ap) or ap,
                      "size": size, "mtime": mtime})

    def walk(folder, depth):
        if depth > MAX_DEPTH or walked[0] > MAX_WALK_ENTRIES:
            return
        rp = _real(folder)
        if rp in visited_real:
            return
        visited_real.add(rp)
        try:
            entries = sorted(os.scandir(folder), key=lambda e: e.name.lower())
        except OSError:
            skipped.append({"rel": to_rel(folder), "reason": "unreadable"})
            return
        for e in entries:
            walked[0] += 1
            if walked[0] > MAX_WALK_ENTRIES:
                skipped.append({"rel": to_rel(folder), "reason": "too_many_entries"})
                return
            if _hidden(e.name):
                continue
            try:
                if e.is_symlink() and not mc.is_path_within(root, e.path):
                    skipped.append({"rel": to_rel(folder) + "/" + e.name, "reason": "symlink_outside"})
                    continue
                is_dir = e.is_dir(follow_symlinks=True)
            except OSError:
                continue
            if is_dir:
                k, disc_root = _kind_of_dir(e.path)
                if k:
                    add(k, disc_root)
                elif recursive:
                    walk(e.path, depth + 1)
            else:
                k = _kind_of_file(e.name)
                if k and not _is_sample(e.name, _size_of(e)):
                    add(k, e.path)

    for rel in rel_paths or []:
        try:
            p = resolve_rel(rel)
        except ValueError as e:
            skipped.append({"rel": str(rel)[:300], "reason": str(e)})
            continue
        if not os.path.exists(p):
            skipped.append({"rel": str(rel)[:300], "reason": "missing"})
            continue
        if os.path.isdir(p):
            k, disc_root = _kind_of_dir(p)
            if k:
                add(k, disc_root)
            else:
                walk(p, 0)
        else:
            k = _kind_of_file(os.path.basename(p))
            if k:
                add(k, p)
            else:
                skipped.append({"rel": to_rel(p), "reason": "not_video"})
    return {"found": found, "skipped": skipped, "ms": int((time.monotonic() - t0) * 1000), "walked": walked[0]}


# ------------------------------------------------------------------------------ nástroje
_hb_version_cache = {}
_hb_version_retry_at = {}         # klíč → kdy znovu zkusit HandBrakeCLI --version po neúspěchu (S5)
HB_VERSION_RETRY_S = 60.0


def hb_binary() -> str:
    return mc.resolve_manager_own_tool("hbcli") or shutil.which("HandBrakeCLI") or ""


def ffprobe_binary() -> str:
    return mc.resolve_manager_own_tool("ffprobe") or shutil.which("ffprobe") or ""


def sevenzip_binary() -> str:
    return ds.find_7z(mc.resolve_manager_own_tool("7z") or "")


def hb_version(hb: str = "") -> str:
    hb = hb or hb_binary()
    if not hb:
        return ""
    try:
        st = os.stat(hb)
        key = (hb, st.st_mtime, st.st_size)
    except OSError:
        return ""
    if key in _hb_version_cache and (_hb_version_cache[key] or time.monotonic() < _hb_version_retry_at.get(key, 0)):
        return _hb_version_cache[key]
    ver = ""
    try:
        r = mc.tool_procs.run([hb, "--version"], capture_output=True, text=True, errors="replace", timeout=30,
                              stdin=subprocess.DEVNULL)
        m = re.search(r"HandBrake\s+(\d+\.\d+(?:\.\d+)?)", (r.stdout or "") + (r.stderr or ""))
        ver = m.group(1) if m else ""
    except Exception:
        ver = ""
    _hb_version_cache.clear()
    _hb_version_cache[key] = ver
    _hb_version_retry_at.clear()
    if not ver:
        # S5 (2.16.0-dev.16, AUD-3.9): jednorázová chyba / vypršený čas `--version` platí jen minutu – dřív prázdná verze
        # zůstala v mezipaměti do restartu Manageru a skeny se už nikdy nesvěřily workerům
        _hb_version_retry_at[key] = time.monotonic() + HB_VERSION_RETRY_S
    return ver


_hb_version_bg = threading.Lock()


def hb_version_nowait() -> str:
    """Verze HandBrake jen z mezipaměti; když ještě není známá (první dotaz po startu – HandBrakeCLI --version trvá
    i několik sekund), zjistí se na pozadí a seznam Nových úloh na ni nečeká (2.16.0-dev.4). Od 2.17.0-dev.4 nečeká
    ani na první zkoušku, jestli HandBrakeCLI Manageru jde spustit (resolve_manager_own_tool – dřív v požadavku)."""
    known, own = mc.manager_own_tool_cached("hbcli")
    if not known:
        _hb_version_bg_start()
        return ""
    hb = own or shutil.which("HandBrakeCLI") or ""
    if not hb:
        return ""
    try:
        st = os.stat(hb)
        key = (hb, st.st_mtime, st.st_size)
    except OSError:
        return ""
    if key in _hb_version_cache and (_hb_version_cache[key] or time.monotonic() < _hb_version_retry_at.get(key, 0)):
        return _hb_version_cache[key]
    _hb_version_bg_start()
    return ""


def _hb_version_bg_start():
    """Zkouška HandBrakeCLI a jeho verze na pozadí (jen jedna najednou); po ní se seznam Přípravy obnoví."""
    if _hb_version_bg.acquire(blocking=False):
        def run():
            try:
                hb_version(hb_binary())
            except Exception as e:                       # noqa: BLE001 – na pozadí nikdy nespadnout
                mc.logger.warning(f"prep: HandBrakeCLI version: {e}")
            finally:
                _hb_version_bg.release()
                ENGINE.bump()
        threading.Thread(target=run, name="prep-hb-version", daemon=True).start()


def warm_up():
    """Po startu Manageru (2.17.0-dev.4): zkouška HandBrakeCLI, jeho verze a přehled úloh na pozadí, ať první
    otevření Přípravy nečeká (HandBrakeCLI ze sady je zabalený staticx – na NASu se spouští sekundy)."""
    _hb_version_bg_start()
    threading.Thread(target=lambda: _safe_index(), name="prep-warm", daemon=True).start()


def _safe_index():
    try:
        job_source_index(force=True)
    except Exception as e:                               # noqa: BLE001
        mc.logger.warning(f"prep: warm-up index: {e}")


_HOLD = threading.local()


@contextmanager
def hold_bumps():
    """Hromadná akce (2.17.0-dev.4): změny v tomto vlákně zvýší verzi seznamu jen jednou na konci – dřív každá úloha
    zvlášť a otevřená Příprava pak během akce znovu a znovu stahovala celý seznam."""
    n = getattr(_HOLD, "n", 0)
    _HOLD.n = n + 1
    if not n:
        _HOLD.pending = False
    try:
        yield
    finally:
        _HOLD.n = n
        if not n and getattr(_HOLD, "pending", False):
            _HOLD.pending = False
            ENGINE.bump()


def kill_tree(p, grace: float = 5.0):
    """Ukončí proces i jeho potomky (spuštěné s vlastní skupinou procesů). Nástroje ze sady jsou zabalené staticx:
    spouštěč rozbalí program do /tmp a spustí ho jako potomka – po SIGKILL jen spouštěče by program běžel dál
    a držel výstup. Nejdřív SIGTERM celé skupině (spouštěč po skončení programu uklidí /tmp), pak SIGKILL."""
    if p is None or p.poll() is not None:
        return
    try:
        pg = os.getpgid(p.pid)
    except OSError:
        pg = None
    try:
        if pg is not None and pg == p.pid:
            os.killpg(pg, signal.SIGTERM)
        else:
            p.terminate()
    except OSError:
        pass
    try:
        p.wait(timeout=grace)
        return
    except subprocess.TimeoutExpired:
        pass
    try:
        if pg is not None and pg == p.pid:
            os.killpg(pg, signal.SIGKILL)
        else:
            p.kill()
    except OSError:
        pass
    try:
        p.wait(timeout=5)            # S10 (2.16.0-dev.16, AUD-3.12g): sklidit proces po SIGKILL (žádný zombie, returncode)
    except Exception:
        pass


def _nice_prefix() -> list:
    n = shutil.which("nice")
    return [n, "-n", "10"] if n else []


def _decode_json_after(text: str, marker: str):
    i = text.rfind(marker)
    if i < 0:
        return None
    try:
        obj, _ = json.JSONDecoder().raw_decode(text[i + len(marker):].lstrip())
        return obj
    except ValueError:
        return None


def _iso_local(req: dict, on_proc=None, timeout: float = 600) -> dict:
    """iso_local.py – Blu-ray v ISO, které 7-Zip ani HandBrake neotevřou (2.17.0-dev.8). → výsledek, při chybě {"ok": False, "err"}."""
    cmd = _nice_prefix() + [sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)), "iso_local.py")]
    try:
        p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)
    except OSError as e:
        return {"ok": False, "err": str(e)[:300]}
    if on_proc:
        on_proc(p)
    killer = threading.Timer(timeout, lambda: kill_tree(p))
    killer.daemon = True
    killer.start()
    try:
        out, err = p.communicate(json.dumps(req).encode("utf-8"))
        res = json.loads(out.decode("utf-8", "replace") or "{}") if p.returncode == 0 else {}
        return res if isinstance(res, dict) and res else {"ok": False, "err": (err or b"").decode("utf-8", "replace").strip()[-300:] or f"rc={p.returncode}"}
    except (OSError, ValueError) as e:
        kill_tree(p, grace=2.0)
        return {"ok": False, "err": str(e)[:300]}
    finally:
        killer.cancel()
        if on_proc:
            on_proc(None)


def _iso_own_order(listing: list, tmp: str) -> list:
    """Playlisty v pořadí, v jakém je ve složce uvidí HandBrake (sken i převod čtou složku, ne obraz) – podle něj se
    odhadují čísla titulů. Ostatní položky beze změny."""
    try:
        pos = {e.name: i for i, e in enumerate(os.scandir(os.path.join(tmp, "BDMV", "PLAYLIST")))}
    except OSError:
        return listing
    is_pl = lambda it: it["path"].upper().startswith("BDMV/PLAYLIST/")  # noqa: E731
    return [it for it in listing if not is_pl(it)] + sorted((it for it in listing if is_pl(it)), key=lambda it: pos.get(os.path.basename(it["path"]), 1 << 30))


def _iso_own_scan(abs_p: str, data: dict, title: int, items: list, previews: int, on_proc, on_progress, stop) -> dict:
    """Sken titulu (0 = všech) z ISO, které HandBrake neotevře: malá složka disku s daty jen v místech náhledů → stejný sken
    jako vždy. Když na obraz nebo zvuk data nestačila, ještě jednou s delšími úseky."""
    r = {"ok": False, "titles": [], "main_feature": 0, "rc": -1, "err": "", "ms": 0, "cancelled": False}
    t0 = time.monotonic()
    for scale in (1.0, 3.0):
        view = os.path.join(TMP_DIR, f"isoview-{uuid.uuid4().hex[:12]}")
        try:
            v = _iso_local({"op": "view", "src": abs_p, "out": view, "items": items, "scale": scale}, on_proc)
            if stop and stop():
                return dict(r, cancelled=True, err="cancelled")
            if not v.get("ok"):
                return dict(r, err=str(v.get("err") or "")[:300])
            r = run_hb_scan(view, title, previews, 0, on_proc, on_progress, should_stop=stop)
        finally:
            shutil.rmtree(view, ignore_errors=True)
        if r["titles"] or r["cancelled"]:
            break
    name = (data.get("iso_own") or {}).get("label") or os.path.splitext(os.path.basename(abs_p))[0]
    r["titles"] = [dict(x, Path=abs_p, Name=name) if isinstance(x, dict) else x for x in r["titles"]]
    r["ms"] = int((time.monotonic() - t0) * 1000)
    return r


def run_hb_scan(src: str, title: int, previews: int, min_duration: int, on_proc=None, on_progress=None,
                timeout: float = SCAN_TIMEOUT_S, should_stop=None) -> dict:
    """HandBrakeCLI --scan --json. Vrátí {"ok", "titles", "main_feature", "rc", "err", "ms", "cancelled"}.
    Postup (Progress:) průběžně hlásí on_progress(titul, počet titulů, náhled, počet náhledů, podíl)."""
    hb = hb_binary()
    if not hb:
        return {"ok": False, "err": "hb_missing", "titles": [], "rc": -1, "ms": 0, "cancelled": False}
    os.makedirs(TMP_DIR, exist_ok=True)
    log_path = os.path.join(TMP_DIR, f"hbscan-{uuid.uuid4().hex[:12]}.log")
    # Blu-ray s názvy playlistů velkými písmeny („00800.MPLS“): HandBrake na Linuxu spadne → čte zrcadlo disku se
    # správnými názvy (odkazy na původní soubory, zdroj se nemění; 2.16.0-dev.4)
    disc, src = src, bd_names.hb_view(src, MIRROR_DIR)
    cmd = _nice_prefix() + [hb, "-i", src, "--scan", "--json", "-t", str(int(title)),
                            "--previews", f"{int(previews)}:0", "--min-duration", str(int(min_duration))]
    t0 = time.monotonic()
    out_chunks = []
    cancelled = [False]
    with open(log_path, "wb") as lf:
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=lf, stdin=subprocess.DEVNULL, start_new_session=True)
    if on_proc:
        on_proc(p)
    killer = threading.Timer(timeout, lambda: kill_tree(p))
    killer.daemon = True
    killer.start()
    buf, depth = None, 0
    try:
        for raw in p.stdout:
            line = raw.decode("utf-8", "replace")
            out_chunks.append(line)
            if should_stop and should_stop():
                cancelled[0] = True
                kill_tree(p)
                break
            if buf is None and line.startswith("Progress:"):
                buf, depth = [line[len("Progress:"):]], 0
                depth = line.count("{") - line.count("}")
            elif buf is not None:
                buf.append(line)
                depth += line.count("{") - line.count("}")
            else:
                continue
            if depth <= 0 and buf is not None:
                txt = "".join(buf)
                buf = None
                if on_progress:
                    try:
                        sc = (json.loads(txt) or {}).get("Scanning") or {}
                        on_progress(int(sc.get("Title") or 0), int(sc.get("TitleCount") or 0),
                                    int(sc.get("Preview") or 0), int(sc.get("PreviewCount") or 0),
                                    float(sc.get("Progress") or 0.0))
                    except (ValueError, TypeError, AttributeError):
                        pass
        p.wait(timeout=30)
    except Exception:
        kill_tree(p, grace=2.0)
    finally:
        killer.cancel()
        try:
            p.stdout.close()
        except Exception:
            pass
        if on_proc:
            on_proc(None)
    rc = p.returncode
    ms = int((time.monotonic() - t0) * 1000)
    err_tail = ""
    try:
        with open(log_path, "rb") as f:
            f.seek(0, 2)
            sz = f.tell()
            f.seek(max(0, sz - 4000))
            err_tail = f.read().decode("utf-8", "replace")
        os.remove(log_path)
    except OSError:
        pass
    ts = _decode_json_after("".join(out_chunks), "JSON Title Set:")
    titles = (ts or {}).get("TitleList") or []
    if src != disc:                                   # ve výsledku cesta disku, ne jeho zrcadla (jako u skenu na workeru)
        titles = [dict(x, Path=disc) if isinstance(x, dict) else x for x in titles]
    return {"ok": ts is not None and not cancelled[0], "titles": titles, "main_feature": int((ts or {}).get("MainFeature") or 0),
            "rc": rc, "err": _last_error_line(err_tail), "ms": ms, "cancelled": cancelled[0]}


def _last_error_line(tail: str) -> str:
    lines = [ln.strip() for ln in (tail or "").splitlines() if ln.strip()]
    for ln in reversed(lines):
        if re.search(r"error|invalid|no title|not found|failed|unrecognized", ln, re.I):
            return re.sub(r"^\[\d\d:\d\d:\d\d\]\s*", "", ln)[:300]
    return (re.sub(r"^\[\d\d:\d\d:\d\d\]\s*", "", lines[-1])[:300]) if lines else ""


# ------------------------------------------------------------------------------ ffprobe (soubory)
def ffprobe_file(path: str, on_proc=None) -> dict:
    fp = ffprobe_binary()
    if not fp:
        raise RuntimeError("ffprobe_missing")
    rc, out, err = ds._run([fp, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", "-show_chapters",
                            "-i", path], STRUCT_TIMEOUT_S, on_proc)
    try:
        d = json.loads(out.decode("utf-8", "replace") or "{}")
    except ValueError:
        d = {}
    if not isinstance(d, dict):
        d = {}
    if not d.get("streams"):
        raise RuntimeError((err or b"").decode("utf-8", "replace").strip()[-300:] or f"ffprobe rc={rc}")
    aud = [s for s in d["streams"] if s.get("codec_type") == "audio"]
    for i, st in enumerate(aud):
        st["hole_ms"] = audio_missing_ms(st, lambda: _first_audio_times(fp, path, i, on_proc))
    return summarize_ffprobe(d, hdr10plus=_ffprobe_hdr10plus(fp, path, d, on_proc))


# Mezera uprostřed zvuku podle údajů mkvmerge v MKV (2.19.0-dev.5, bod 8.69): kolik ve stopě chybí. Stejný výpočet jako
# worker_core.audio_missing_ms (Manager modul workeru nenačítá), shodu hlídá test t101.
HOLE_MIN_MS = 100
AUDIO_BLOCK = {"ac3": (1536,), "eac3": (1536, 768, 512, 256), "dts": (512, 1024, 2048, 256), "truehd": (40,), "aac": (1024, 2048, 960, 1920),
               "mp3": (1152, 576), "mp2": (1152,), "flac": (4096, 4608, 1152, 2304, 8192, 16384, 2048, 1024, 576), "opus": (960, 480, 1920, 2880, 240, 120),
               "alac": (4096,)}


def _mkv_tag(tags, name) -> str:
    for k, v in (tags or {}).items():
        u = str(k).upper()
        if u == name or u.startswith(name + "-"):
            return str(v)
    return ""


def audio_missing_ms(st: dict, first_pts=None):
    tags = st.get("tags") or {}
    sizes = AUDIO_BLOCK.get(str(st.get("codec_name") or "").lower())
    n, sr = _int(_mkv_tag(tags, "NUMBER_OF_FRAMES")), _int(st.get("sample_rate"))
    m = re.match(r"(\d+):(\d+):(\d+(?:\.\d+)?)", _mkv_tag(tags, "DURATION"))
    dur = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3)) if m else 0
    if not sizes or n < 2 or dur <= 0 or sr <= 0 or not re.match(r"(mkvmerge|mkvpropedit|makemkv)\b", _mkv_tag(tags, "_STATISTICS_WRITING_APP"), re.I):
        return None
    if st.get("codec_name") in ("truehd", "dts"):
        sr = 48000 if sr % 48000 == 0 else (44100 if sr % 44100 == 0 else sr)
    size = sizes[0]
    if abs(dur - n * size / sr) * 1000 < HOLE_MIN_MS:
        return 0
    if len(sizes) > 1:
        real = _audio_block_s(first_pts() if first_pts else [])
        size = min(sizes, key=lambda x: abs(x / sr - real))
        if abs(size / sr - real) > 0.03 * real:
            return None
    miss = int(round((dur - n * size / sr) * 1000))
    return miss if miss >= HOLE_MIN_MS else 0


def _audio_block_s(pts) -> float:
    d = sorted(b - a for a, b in zip(pts, pts[1:]))
    if len(d) < 8:
        return 0.0
    d = [x for x in d if x <= d[len(d) // 2] * 1.5]
    return sum(d) / len(d)


def _first_audio_times(fp: str, path: str, i: int, on_proc=None) -> list:
    """Časy prvních bloků i-té zvukové stopy (jen při podezření na mezeru)."""
    try:
        _rc, out, _err = ds._run([fp, "-v", "error", "-select_streams", f"a:{i}", "-read_intervals", "%+#80", "-show_entries", "packet=pts_time",
                                  "-of", "csv=p=0", "-i", path], 60, on_proc)
        return [float(x.strip().strip(",")) for x in out.decode("ascii", "replace").splitlines() if x.strip().strip(",")]
    except Exception:
        return []


HDR10PLUS_PROBE_TIMEOUT_S = 30


def _ffprobe_hdr10plus(fp: str, path: str, d: dict, on_proc=None) -> bool:
    """HDR10+ v souboru (2.16.0-dev.10, bod 8.40): ffprobe ho ukáže jen v datech snímku (stopa nic nenese), proto
    u obrazu PQ přečte první snímek. Nepovedené čtení = bez HDR10+ (štítek HDR10, sken HandBrake pak řekne své)."""
    vids = [s for s in d.get("streams") or [] if s.get("codec_type") == "video" and not (s.get("disposition") or {}).get("attached_pic")]
    if not vids or str(vids[0].get("color_transfer") or "") != "smpte2084":
        return False
    try:
        rc, out, _err = ds._run([fp, "-v", "error", "-print_format", "json", "-select_streams", "v:0", "-read_intervals", "%+#1",
                                 "-show_frames", "-show_entries", "frame=side_data_list", "-i", path],
                                HDR10PLUS_PROBE_TIMEOUT_S, on_proc)
        fr = (json.loads(out.decode("utf-8", "replace") or "{}").get("frames") or [])
    except Exception:
        return False
    sd = [str(x.get("side_data_type") or "") for x in ((fr[0] if fr else {}).get("side_data_list") or [])]
    return any("HDR10+" in x or "2094-40" in x for x in sd)


def _num(v, default=0.0):
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _rate(s) -> float:
    try:
        a, b = str(s).split("/")
        return round(float(a) / float(b), 3) if float(b) else 0.0
    except (ValueError, ZeroDivisionError):
        return _num(s)


def summarize_ffprobe(d: dict, hdr10plus: bool = False) -> dict:
    fmt = d.get("format") or {}
    vids = [s for s in d.get("streams") or [] if s.get("codec_type") == "video" and not (s.get("disposition") or {}).get("attached_pic")]
    v = vids[0] if vids else {}
    trc = str(v.get("color_transfer") or "")
    dovi = next((x for x in (v.get("side_data_list") or [])
                 if "DOVI" in str(x.get("side_data_type") or "") or "Dolby Vision" in str(x.get("side_data_type") or "")), None)
    hf = hdr_fields(dv=dovi is not None, dv_profile=_int((dovi or {}).get("dv_profile")),
                    dv_compat=_int((dovi or {}).get("dv_bl_signal_compatibility_id"), -1),
                    transfer={"smpte2084": "pq", "arib-std-b67": "hlg"}.get(trc, ""), hdr10plus=hdr10plus)
    audio, subs = [], []
    for s in d.get("streams") or []:
        tags = s.get("tags") or {}
        disp = s.get("disposition") or {}
        lang = str(tags.get("language") or "und").lower()[:8]
        if s.get("codec_type") == "audio":
            prof = str(s.get("profile") or "")
            codec = prof if prof and prof.lower() not in ("lc", "unknown") and s.get("codec_name") in ("dts", "truehd", "eac3", "ac3") else str(s.get("codec_name") or "")
            title = str(tags.get("title") or "")[:120]
            audio.append({"lang": lang, "codec": codec, "ch": _channels_label(int(s.get("channels") or 0), str(s.get("channel_layout") or "")),
                          "name": title, "default": bool(disp.get("default")),
                          "commentary": bool(disp.get("comment") or COMMENTARY_RE.search(title)),
                          **({"hole": int(s["hole_ms"])} if s.get("hole_ms") else {})})
        elif s.get("codec_type") == "subtitle":
            subs.append({"lang": lang, "codec": str(s.get("codec_name") or ""), "name": str(tags.get("title") or "")[:120],
                         "forced": bool(disp.get("forced")), "default": bool(disp.get("default"))})
    return {
        "container": str(fmt.get("format_name") or "").split(",")[0],
        "duration": round(_num(fmt.get("duration")), 3),
        "bitrate": int(_num(fmt.get("bit_rate"))),
        "chapters": len(d.get("chapters") or []),
        "video": dict({"codec": str(v.get("codec_name") or ""), "width": int(v.get("width") or 0), "height": int(v.get("height") or 0),
                       "fps": _rate(v.get("avg_frame_rate") or v.get("r_frame_rate") or 0),
                       "pix_fmt": str(v.get("pix_fmt") or ""), "field_order": str(v.get("field_order") or ""),
                       "bitrate": _stream_bitrate(v)}, **hf),
        "audio": audio[:48],
        "subs": subs[:96],
    }


def _stream_bitrate(s: dict) -> int:
    """Datový tok stopy: bit_rate z ffprobe, u MKV statistika ze mkvmerge (tag BPS, BPS-eng …)."""
    b = int(_num(s.get("bit_rate")))
    if b > 0:
        return b
    for k, v in (s.get("tags") or {}).items():
        if str(k).upper() == "BPS" or str(k).upper().startswith("BPS-"):
            b = int(_num(v))
            if b > 0:
                return b
    return 0


def _channels_label(n: int, layout: str = "") -> str:
    lay = (layout or "").split("(")[0]
    if re.match(r"^\d+\.\d$", lay):
        return lay
    return {1: "1.0", 2: "2.0", 3: "2.1", 6: "5.1", 7: "6.1", 8: "7.1"}.get(n, str(n) if n else "")


# ------------------------------------------------------------------------------ HDR a Dolby Vision (2.16.0-dev.10, bod 8.40)
# Základ Dolby Vision pro televize bez Dolby Vision podle dv_bl_signal_compatibility_id (1 HDR10, 6 HDR10 z UHD Blu-ray,
# 2 SDR, 4 HLG; 0 = žádný – profil 5 a 10.0: obraz v barvách IPT, bez RPU se ukáže špatně).
DV_BASES = {1: "HDR10", 6: "HDR10", 2: "SDR", 4: "HLG"}
HDR_KEYS = ("hdr", "hdr_label", "hdr_base", "hdr_warn", "dv_name", "hdr10plus")


def hdr_fields(dv: bool = False, dv_profile: int = 0, dv_compat: int = -1, transfer: str = "", hdr10plus: bool = False) -> dict:
    """Údaje HDR zdroje pro tabulku, detail a názvy:
    hdr – jeden štítek jako do 2.16.0-dev.9 (DV, HDR10+, HDR10, HLG; značka {hdr} v šabloně názvu),
    hdr_label – co ukázat: u Dolby Vision i základ, který přehraje televize bez Dolby Vision („DV · HDR10“, „DV · HDR10+“),
    hdr_base – ten základ, hdr_warn – „dv_no_base“ u Dolby Vision bez základu (profil 5), dv_name – profil („8.1“, „7“, „5“),
    hdr10plus – dynamická metadata HDR10+ (i vedle Dolby Vision)."""
    dv = bool(dv or dv_profile)
    out = {"hdr": "", "hdr_label": "", "hdr_base": "", "hdr_warn": "", "dv_name": "", "hdr10plus": bool(hdr10plus)}
    if dv:
        base = DV_BASES.get(dv_compat, "")
        if not base and dv_profile == 7:
            base = "HDR10"                         # profil 7 (UHD Blu-ray): základní vrstva je vždy HDR10
        if base == "HDR10" and hdr10plus:
            base = "HDR10+"
        out.update(hdr="DV", hdr_base=base, hdr_label="DV · " + base if base else "DV")
        if dv_profile == 5 or dv_compat == 0:
            out["hdr_warn"] = "dv_no_base"
        if dv_profile in (8, 10) and dv_compat >= 0:
            out["dv_name"] = f"{dv_profile}.{dv_compat}"
        elif dv_profile:
            out["dv_name"] = str(dv_profile)
    elif hdr10plus:
        out.update(hdr="HDR10+", hdr_label="HDR10+")
    elif transfer == "pq":
        out.update(hdr="HDR10", hdr_label="HDR10")
    elif transfer == "hlg":
        out.update(hdr="HLG", hdr_label="HLG")
    return out


def _hdr_of(m: dict) -> dict:
    return {k: m[k] for k in HDR_KEYS if k in (m or {})}


# ------------------------------------------------------------------------------ souhrn pro tabulku
COMMENTARY_RE = re.compile(r"comment|koment", re.I)
SUB_SOURCE_LABELS = {"UTF-8": "SRT", "VOBSUB": "VobSub", "CC608": "CC", "CC708": "CC"}
HDR_TRANSFER_PQ = 16
HDR_TRANSFER_HLG = 18


def _res_label(w: int, h: int) -> str:
    return mc.classify_pixels(w, h) or ""


def _hb_audio_codec(a: dict) -> str:
    desc = str(a.get("Description") or "")
    m = re.search(r"\(([^,()]+)", desc)
    return (m.group(1).strip() if m else str(a.get("CodecName") or ""))[:40]


def hb_title_summary(t: dict) -> dict:
    """Údaje titulu ze skenu HandBrake pro tabulku a detail."""
    geo = t.get("Geometry") or {}
    col = t.get("Color") or {}
    fr = t.get("FrameRate") or {}
    dur = t.get("Duration") or {}
    dvr = t.get("DolbyVisionConfigurationRecord") or {}
    tr = int(col.get("Transfer") or 0)
    hf = hdr_fields(dv=bool(dvr), dv_profile=_int(dvr.get("DVProfile")), dv_compat=_int(dvr.get("BLSignalCompatibilityId"), -1),
                    transfer="pq" if tr == HDR_TRANSFER_PQ else ("hlg" if tr == HDR_TRANSFER_HLG else ""),
                    hdr10plus=bool(t.get("HDR10+")))
    if (_int(dvr.get("DVProfile")) in (8, 10)) and _int(dvr.get("BLSignalCompatibilityId"), -1) == 1 and not t.get("MasteringDisplayColorVolume"):
        hf["hdr_warn"] = "dv_meta"             # HandBrake u profilu 8.1 a 10.1 bez údajů o mastering displeji Dolby Vision vynechá (bod 8.53)
    w, h = int(geo.get("Width") or 0), int(geo.get("Height") or 0)
    audio = []
    for a in t.get("AudioList") or []:
        att = a.get("Attributes") or {}
        lfe = int(a.get("LFECount") or 0)
        chn = int(a.get("ChannelCount") or 0)
        name = str(a.get("Name") or "")[:120]
        audio.append({"lang": str(a.get("LanguageCode") or "und"), "codec": _hb_audio_codec(a),
                      "ch": f"{chn - lfe}.{lfe}" if chn else "", "name": name,
                      "commentary": bool(att.get("Commentary") or att.get("AltCommentary") or COMMENTARY_RE.search(name)),
                      "default": bool(att.get("Default"))})
    subs = []
    for s in t.get("SubtitleList") or []:
        att = s.get("Attributes") or {}
        subs.append({"lang": str(s.get("LanguageCode") or "und"), "codec": SUB_SOURCE_LABELS.get(str(s.get("SourceName") or ""), str(s.get("SourceName") or "")),
                     "name": str(s.get("Name") or "")[:120], "forced": bool(att.get("Forced")), "default": bool(att.get("Default"))})
    try:
        fps = round(float(fr.get("Num") or 0) / float(fr.get("Den") or 1), 3)
    except (ValueError, ZeroDivisionError):
        fps = 0.0
    return {
        "hb": int(t.get("Index") or 0),
        "mpls": f"{int(t['Playlist']):05d}.mpls" if int(t.get("Playlist") if t.get("Playlist") is not None else -1) >= 0 else "",
        "duration": round(int(dur.get("Ticks") or 0) / 90000.0, 3),
        "chapters": len(t.get("ChapterList") or []),
        "width": w, "height": h, "res": _res_label(w, h), "fps": fps,
        "codec": str(t.get("VideoCodec") or ""), **hf, "bit_depth": int(col.get("BitDepth") or 0),
        "interlaced": bool(t.get("InterlaceDetected")),
        "crop": [int(x) for x in (t.get("Crop") or [0, 0, 0, 0])][:4],
        "par": [int((geo.get("PAR") or {}).get("Num") or 1), int((geo.get("PAR") or {}).get("Den") or 1)],
        "audio": audio[:48], "subs": subs[:96], "source": "hb",
    }


def _struct_title_main(t: dict) -> dict:
    """Údaje titulu jen ze struktury disku (než doběhne sken HandBrake)."""
    v = t.get("video") or {}
    h = int(v.get("height") or 0)
    w = {2160: 3840, 1080: 1920, 720: 1280, 576: 720, 480: 720}.get(h, 0)
    vh = str(v.get("hdr", "") or "")
    hf = hdr_fields(dv=vh == "dv", dv_profile=7 if vh == "dv" else 0, transfer="pq" if vh in ("hdr10", "hdr10plus") else "",
                    hdr10plus=vh == "hdr10plus" or bool(v.get("hdr10plus")))
    return {
        "hb": t.get("hb"), "mpls": t.get("mpls", ""), "duration": t.get("duration", 0.0), "chapters": t.get("chapters", 0),
        "width": w, "height": h, "res": _res_label(w, h), "fps": v.get("fps", 0.0), "codec": v.get("codec", ""), **hf,
        "interlaced": str(v.get("format", "")).endswith("i"), "crop": None,
        "audio": [{"lang": a["lang"], "codec": _bd_codec_label(a["codec"]), "ch": a.get("ch", "")} for a in t.get("audio") or []],
        "subs": [{"lang": s["lang"], "codec": "PGS" if s.get("codec") == "pgs" else s.get("codec", "")} for s in t.get("subs") or []],
        "source": "structure",
    }


_BD_CODEC_LABELS = {"lpcm": "LPCM", "ac3": "AC3", "dts": "DTS", "truehd": "TrueHD", "eac3": "E-AC3",
                    "dtshd_hra": "DTS-HD HRA", "dtshd_ma": "DTS-HD MA", "dtshd": "DTS-HD", "mp1": "MP1", "mp2": "MP2"}


def _bd_codec_label(c: str) -> str:
    return _BD_CODEC_LABELS.get(c, c.upper() if c else "")


def _probe_main(pr: dict) -> dict:
    v = pr.get("video") or {}
    w, h = int(v.get("width") or 0), int(v.get("height") or 0)
    return {
        "hb": 1, "mpls": "", "duration": pr.get("duration", 0.0), "chapters": pr.get("chapters", 0),
        "width": w, "height": h, "res": _res_label(w, h), "fps": v.get("fps", 0.0), "codec": v.get("codec", ""),
        "hdr": v.get("hdr", ""), **_hdr_of(v), "interlaced": v.get("field_order", "") in ("tt", "bb", "tb", "bt"), "crop": None,
        "audio": [{"lang": a["lang"], "codec": a["codec"], "ch": a["ch"], "name": a.get("name", ""), "commentary": a.get("commentary", False)}
                  for a in pr.get("audio") or []],
        "subs": [{"lang": s["lang"], "codec": s["codec"], "name": s.get("name", ""), "forced": s.get("forced", False)}
                 for s in pr.get("subs") or []],
        "source": "ffprobe",
    }


def rules_langs() -> list:
    """Jazyky pravidel stop (Nastavení → Nové úlohy) – podle nich se mezi shodnými playlisty vybere hlavní film."""
    try:
        import prep_rules as _pr
        return list(_pr.sanitize_track_rules(getattr(mc.AppState, "prep_track_rules", {})).get("langs") or [])
    except Exception:
        return []


def bd_scan_order(structure: dict) -> list:
    """Pořadí skenu hlavního filmu Blu-ray (2.16.0-dev.5): hlavní film podle disc_titles.pick_main (mezi playlisty se
    stejnými úseky ten s jazyky z pravidel stop), za ním ostatní kandidáti jako záloha, kdyby HandBrake titul nepřečetl."""
    st = structure or {}
    cands = bd_main_candidates(st)
    main = dt.pick_main([t for t in st.get("titles") or [] if (t.get("video") or {}).get("codec")], rules_langs())
    out = [main] if main else []
    out += [c for c in cands if not main or c.get("mpls") != main.get("mpls")]
    return out


def _rekey_scanned_titles(hbres: dict, by_pl: dict) -> None:
    """S6 (2.16.0-dev.16, AUD-3.3): po přečíslování titulů Blu-ray (čísla HandBrake se lišila od odhadu nebo od jiného
    systému) přeznačit i už naskenované tituly a hlavní film podle playlistu – dřív zůstaly pod starými čísly a titul
    naskenovaný po přečíslování mohl pod stejným číslem přepsat hlavní film (tabulka pak ukazovala jiný hlavní titul).
    Titul, jehož playlist nový sken nezná, zůstane pod svým číslem, pokud ho nezabere titul s novým číslem."""
    old = hbres.get("titles") or {}
    if not old or not by_pl:
        return
    new, keep = {}, {}
    main_pl = None
    main_old = hbres.get("main")
    for k, tj in old.items():
        pl = _int((tj or {}).get("Playlist"), -1) if isinstance(tj, dict) else -1
        if main_old is not None and str(k) == str(main_old):
            main_pl = pl
        n = by_pl.get(pl)
        if n:
            tj2 = dict(tj)
            tj2["Index"] = int(n)
            new[str(int(n))] = tj2
        else:
            keep[str(k)] = tj
    for k, tj in keep.items():
        new.setdefault(k, tj)
    hbres["titles"] = new
    if main_old is not None:
        n = by_pl.get(main_pl) if main_pl is not None else None
        if n:
            hbres["main"] = int(n)


def bd_main_candidates(structure: dict, n: int = MAIN_CANDIDATES) -> list:
    """Kandidáti na hlavní film: nejdelší tituly (aspoň 70 % nejdelšího), každá jiná skladba úseků jen jednou;
    přednost má delší, při shodě víc kapitol a nižší číslo titulu (podobně jako výběr hlavního filmu v HandBrake)."""
    titles = [t for t in (structure or {}).get("titles") or [] if (t.get("video") or {}).get("codec")]
    if not titles:
        return []
    longest = max(t["duration"] for t in titles)
    pool = [t for t in titles if t["duration"] >= 0.7 * longest]
    # S6 (2.16.0-dev.16, AUD-3.3): titul bez čísla HandBrake (playlist, který HandBrake při přečíslování vynechal) má
    # číslo None – při shodě délky a kapitol by porovnání None s číslem shodilo načtení disku (TypeError)
    pool.sort(key=lambda t: (-round(t["duration"]), -t["chapters"], t["hb"] if t.get("hb") is not None else 1 << 30))
    out, seen = [], set()
    for t in pool:
        sig = tuple(tuple(s) for s in t.get("segments") or [])
        if sig in seen:
            continue
        seen.add(sig)
        out.append(t)
        if len(out) >= n:
            break
    return out


# ------------------------------------------------------------------------------ mezipaměť
def _cache_path(key: str) -> str:
    return os.path.join(CACHE_DIR, key[:2], key + ".json")


def cache_load(key: str):
    p = _cache_path(key)
    try:
        with open(p, "r", encoding="utf-8") as f:
            d = json.load(f)
        if not isinstance(d, dict) or d.get("format") != CACHE_FORMAT or d.get("key") != key:
            return None
        try:
            os.utime(p, None)              # naposledy použito – úklid maže nejdéle nepoužité
        except OSError:
            pass
        return d
    except (OSError, ValueError):
        return None


def cache_save(key: str, data: dict):
    p = _cache_path(key)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    data = dict(data, format=CACHE_FORMAT, key=key)
    with _cache_lock:
        mc.atomic_write_json(p, data, mode=0o640, indent=None)


_cache_lock = threading.RLock()


def cache_update(key: str, fn):
    """Načte poslední obsah mezipaměti, upraví ho fn(data) a uloží – pod zámkem, aby sken titulu na pozadí a sken
    v editoru nepřepsaly výsledky toho druhého (2.16.0-dev.5). Vrátí uložená data (None = záznam chybí)."""
    with _cache_lock:
        data = cache_load(key)
        if data is None:
            return None
        fn(data)
        cache_save(key, data)
        return data


def cache_prune(max_bytes: int = CACHE_MAX_BYTES, max_files: int = CACHE_MAX_FILES) -> int:
    files = []
    try:
        for d in os.scandir(CACHE_DIR):
            if not d.is_dir():
                continue
            for f in os.scandir(d.path):
                if f.name.endswith(".json"):
                    st = f.stat()
                    files.append((st.st_mtime, st.st_size, f.path))
    except OSError:
        return 0
    total = sum(x[1] for x in files)
    if total <= max_bytes and len(files) <= max_files:
        return 0
    files.sort()
    removed = 0
    while files and (total > max_bytes * 0.8 or len(files) > max_files * 0.8):
        _, sz, path = files.pop(0)
        try:
            os.remove(path)
            total -= sz
            removed += 1
        except OSError:
            pass
    return removed


def _dvd_fingerprint(root: str) -> str:
    vts = ds._find_ci(root, "VIDEO_TS")
    parts = []
    try:
        for e in sorted(os.scandir(vts), key=lambda x: x.name):
            st = e.stat()
            parts.append(f"{e.name}:{st.st_size}:{int(st.st_mtime)}")
    except OSError:
        pass
    return "\n".join(parts)


def source_fingerprint(kind: str, abs_path: str) -> str:
    if kind == "bd":
        return ds.bd_folder_fingerprint(abs_path)
    if kind == "dvd":
        return _dvd_fingerprint(abs_path)
    st = os.stat(abs_path)
    return f"{st.st_size}:{int(st.st_mtime_ns)}"


def cache_key(rel: str, kind: str, fp: str, hb_ver: str) -> str:
    h = hashlib.sha256(f"{CACHE_FORMAT}\n{rel}\n{kind}\n{hb_ver}\n{fp}".encode("utf-8", "replace")).hexdigest()
    return h[:40]


# ------------------------------------------------------------------------------ označení „už ve frontě / v historii“
_job_index = {"ts": 0.0, "map": {}}                # map = JobIndex
_job_index_lock = threading.Lock()
JOB_INDEX_TTL_S = 15.0
_DISC_TAILS = (("bdmv", "index.bdmv"), ("bdmv",), ("video_ts", "video_ts.ifo"), ("video_ts",))


def _path_parts(p: str) -> list:
    parts = [x for x in str(p or "").replace("\\", "/").split("/") if x and not x.endswith(":")]
    low = [x.lower() for x in parts]
    for tail in _DISC_TAILS:
        if len(low) > len(tail) and tuple(low[-len(tail):]) == tail:
            low = low[:-len(tail)]
            break
    return low


def norm_key(p: str) -> str:
    """Normalizovaná cesta zdroje pro porovnání se seznamem (malá písmena, bez složky disku BDMV / VIDEO_TS)."""
    return "/".join(_path_parts(p))


def same_source(job_parts: list, rel_parts: list, root_parts: list) -> bool:
    """Cesta zdroje úlohy (části z _path_parts) patří zdroji seznamu s relativní cestou rel_parts (2.16.0-dev.17):
    uvnitř Inputs Manageru přesně (jako job_source_index od dev.16), cesta odjinud (změněná složka Inputs) koncem cesty."""
    if not job_parts or not rel_parts:
        return False
    if root_parts and len(job_parts) > len(root_parts) and job_parts[:len(root_parts)] == root_parts:
        return job_parts[len(root_parts):] == rel_parts
    return len(job_parts) >= len(rel_parts) and job_parts[-len(rel_parts):] == rel_parts


class JobIndex(dict):
    """{konec cesty zdroje: záznam}; files = {(název souboru, velikost): záznam} – stejný soubor v jiné složce; films = {(klíč filmu,
    čeká nebo se převádí): {"job", "at", "name", "res"}} – stejný film nebo díl z jiného zdroje (2.19.0-dev.4)."""

    def __init__(self, m=(), files=None, films=None):
        super().__init__(m)
        self.files, self.films = files or {}, films or {}


_ROMAN = {"ii": "2", "iii": "3", "iv": "4", "vi": "6", "vii": "7", "viii": "8", "ix": "9"}
_job_film = {}                                     # cesta zdroje úlohy → klíč filmu (cesta se u úlohy nemění)


def film_key(f: dict) -> tuple:
    """Podle čeho poznat stejný film nebo díl v jiném vydání: název bez diakritiky a rok, u dílu seriál, série a díl; u rozděleného vydání
    i která je to část (media_names.release_part). () = nejde (název bez roku, bonus)."""
    def t(x):
        x = "".join(c for c in unicodedata.normalize("NFKD", str(x or "").lower()) if not unicodedata.combining(c)).replace("&", " and ")
        return " ".join(_ROMAN.get(w, w) for w in re.findall(r"[^\W_]+", x))
    if f.get("extra"):
        return ()
    if f.get("episode") is not None:
        return ("e", t(f.get("show")), f["season"], f["episode"]) if f.get("show") and f.get("season") is not None else ()
    return ("f", t(f["title"]), int(f["year"])) + ((f["part"],) if f.get("part") else ()) if f.get("title") and f.get("year") else ()


def film_keys(k: tuple) -> list:
    """Klíč filmu a totéž o rok vedle – vydání uvádějí rok různě."""
    return [k] + ([k[:2] + (k[2] + d,) + k[3:] for d in (-1, 1)] if k[0] == "f" else []) if k else []


def is_trial(range_s, full_s) -> bool:
    """Úloha převáděla jen kousek filmu – nejspíš zkouška, zdroj po ní převedený není (2.20.0-dev.17). Film jen bez úvodních log nebo závěrečných
    titulků (víc než 80 % délky) je celý film."""
    r, d = float(range_s or 0), float(full_s or 0)
    return r > 0 and (r < 0.8 * d if d > 0 else r < 1200)


def _trials_of(rows) -> set:
    """Čísla zkušebních převodů z hotových úloh [(číslo, zdroj, délka kousku, délka titulu)]. Kousky jednoho titulu, které dohromady dávají celý
    film (díly seriálu jako rozsahy kapitol), zkouška nejsou; stejně dlouhý kousek se počítá jednou – je to tatáž ukázka s jiným nastavením."""
    by = {}
    for jid, src, rng, full in rows:
        if is_trial(rng, full):
            by.setdefault((str(src or ""), round(float(full or 0))), []).append((int(jid), round(float(rng))))
    return {jid for (_, full), v in by.items() if not full or sum({r for _, r in v}) < 0.8 * full for jid, _ in v}


def trial_ids(db) -> set:
    """Hotové úlohy, které převedly jen kousek filmu na zkoušku – titul je po nich pořád k převedení (2.20.0-dev.17)."""
    J = models.Job
    return _trials_of(db.query(J.id, J.source_path, J.range_duration_sec, J.video_duration_sec).filter(J.status == "COMPLETED", J.range_duration_sec > 0).all())


def _part_kind(range_s, full_s, meta) -> int:
    """Co úloha z filmu převádí (prep_done.part): 0 = celý film, 1 = bonus nebo díl z disku (2.19.0-dev.7), 2 = jen kousek na zkoušku."""
    return 2 if is_trial(range_s, full_s) else 1 if '"part":"' in (meta or "") else 0


def _film_key_of_path(path: str) -> tuple:
    k = _job_film.get(path)
    if k is None:
        parts = [x for x in str(path or "").replace("\\", "/").split("/") if x and not x.endswith(":")]
        n = len(_path_parts(path))                 # bez BDMV / VIDEO_TS na konci
        parts, name = parts[:n], (parts[n - 1] if n else "")
        kind = "file" if re.search(r"\.(?!iso$)[a-z0-9]{2,4}$", name, re.I) else ("iso" if name.lower().endswith(".iso") else "bd")
        k = film_key(film_of("/".join(parts), name, kind)) if name else ()
        if len(_job_film) > 20000:
            _job_film.clear()
        _job_film[path] = k
    return k


def film_elsewhere(film: dict, marks: dict, index) -> dict:
    """Film nebo díl zdroje, který už je převedený nebo čeká ve frontě z jiného zdroje: {"code": film_done / film_queued, "job", "at",
    "name", "res", "ep"}. {} = není, nebo je převedený tenhle zdroj (to říká marks)."""
    k, films, marks = film_key(film), getattr(index, "films", {}), marks or {}
    if not k or marks.get("done"):
        return {}
    keys = film_keys(k)
    for queued in ((False,) if marks.get("queued") else (True, False)):          # zdroj ve frontě: jen jestli už není hotový odjinud
        r = next((films[x, queued] for x in keys if (x, queued) in films), None)
        if r:
            return {"code": "film_queued" if queued else "film_done", "ep": k[0] == "e", **r}
    return {}


def job_source_index(force: bool = False) -> JobIndex:
    """{konec cesty zdroje: záznam} z úloh (Fronta, Dokončené, chyby) a z převedených zdrojů (prep_done – zůstanou
    i po smazání historie, 2.16.0-dev.4). Záznam: queued / done / failed (počty), ids (prvních 5 úloh), q / d / f (čísla
    úloh podle stavu), done_at / done_job / done_name (poslední převod). Zrušené úlohy se nepočítají jako chyba.
    files a films (JobIndex) jen z celých filmů – zkušební převod části filmu ani bonus ho převedeným nedělá."""
    now = time.monotonic()
    with _job_index_lock:
        if not force and now - _job_index["ts"] < JOB_INDEX_TTL_S:
            return _job_index["map"]
    m = {}
    db = SessionLocal()
    try:
        rows = db.query(models.Job.id, models.Job.source_path, models.Job.status, models.Job.completed_at, models.Job.dest_path,
                        models.Job.src_size_bytes, models.Job.range_duration_sec, models.Job.video_duration_sec, models.Job.res_out,
                        models.Job.hbc_meta).filter(models.Job.status != "DELETED").all()
        done_rows = db.query(models.PrepDone.path_key, models.PrepDone.job_id, models.PrepDone.out_name,
                             models.PrepDone.done_at, models.PrepDone.part).all()
    finally:
        db.close()
    entries, files, films = {}, {}, {}
    trials = _trials_of((r[0], r[1], r[6], r[7]) for r in rows if r[2] == "COMPLETED")

    def film(k, jid, at, name, res, queued):
        if k and jid >= films.get((k, queued), {"job": 0})["job"]:
            films[k, queued] = {"job": jid, "at": at.isoformat() + "Z" if at else None, "name": name, "res": "" if res in (None, "Unknown", "Neznámé") else res}

    for jid, src, status, comp, dest, size, rng, full, res, meta in rows:
        part = _part_kind(rng, full, meta)
        if status in QUEUE_JOB_STATUSES:
            kind = "queued"
        elif status == "COMPLETED":
            kind = "trial" if int(jid) in trials else "done"
        elif status == "ERROR":
            kind = "failed"
        else:
            kind = "cancelled"
        entries[int(jid)] = (_path_parts(src), kind, comp, os.path.basename(str(dest or "").replace("\\", "/")))
        if kind in ("done", "queued") and not part:
            p, _, _, name = entries[int(jid)]
            film(_film_key_of_path(src), int(jid), comp if kind == "done" else None, name, res, kind == "queued")
            if kind == "done" and p and int(size or 0) > 0 and "." in p[-1]:
                f = files.setdefault((p[-1], int(size)), {"queued": 0, "done": 0, "failed": 0, "ids": [], "q": [], "d": [], "f": [], "moved": True})
                f["done"] += 1
                f["ids"], f["d"] = (f["ids"] + [int(jid)])[:5], f["d"] + [int(jid)]
                if int(jid) > f.get("done_job", 0):
                    f.update(done_job=int(jid), done_at=comp.isoformat() + "Z" if comp else None, done_name=name)
    for key, jid, name, at, part in done_rows:
        jid = int(jid or 0)
        cur = entries.get(jid)
        if cur is None or cur[1] == "cancelled":           # úloha smazaná z historie (nebo zrušená) – převod platí
            entries[jid] = ([x for x in str(key or "").split("/") if x], "trial" if part == 2 else "done", at, name or "")
            if not part:
                film(_film_key_of_path(key), jid, at, name or "", "", False)
        elif cur[1] == "done" and not cur[3]:
            entries[jid] = (cur[0], "done", cur[2] or at, name or "")
    try:
        root_parts = _path_parts(inputs_root())
    except Exception:
        root_parts = []
    for jid in sorted(entries):
        parts, kind, at, name = entries[jid]
        if not parts:
            continue
        # S10 (2.16.0-dev.16, AUD-3.12a): cesta uvnitř Inputs Manageru (úlohy z Přípravy, převedené zdroje) = jen přesná
        # relativní cesta – konce cesty jen u cest odjinud (fronta z HandBrake GUI s cestou Windows). Dřív i samotný
        # název souboru: převedený /inputs/StaryFilm/movie.mkv označil jako převedený i nový /inputs/movie.mkv.
        starts = [len(root_parts)] if (root_parts and len(parts) > len(root_parts)
                                        and parts[:len(root_parts)] == root_parts) else range(len(parts))
        for i in starts:
            key = "/".join(parts[i:])
            rec = m.get(key)
            if rec is None:
                rec = m[key] = {"queued": 0, "done": 0, "failed": 0, "ids": [], "q": [], "d": [], "f": []}
            if kind in ("cancelled", "trial"):             # po zkušebním převodu kousku je zdroj pořád k převedení (2.20.0-dev.17)
                continue
            rec[kind] += 1
            if len(rec["ids"]) < 5:
                rec["ids"].append(jid)
            lst = rec[kind[0]]
            if len(lst) < 20:
                lst.append(jid)
            if kind == "done":
                ts = at.isoformat() + "Z" if isinstance(at, datetime.datetime) else None
                if not rec.get("done_job") or jid > rec["done_job"]:
                    rec["done_job"], rec["done_at"], rec["done_name"] = jid, ts, name
    m = JobIndex({k: v for k, v in m.items() if v["queued"] or v["done"] or v["failed"]}, files, films)
    with _job_index_lock:
        _job_index["map"] = m
        _job_index["ts"] = now
    return m


def job_marks_for(rel: str, index: dict, size: int = 0) -> dict:
    """size = velikost zdroje v bajtech: stejně pojmenovaný a stejně velký soubor převedený z jiné složky je tentýž (moved)."""
    p = _path_parts(rel) if rel else []
    rec = index.get("/".join(p)) or (getattr(index, "files", {}).get((p[-1], int(size))) if p and size else None)
    return dict(rec) if rec else {}


def invalidate_job_index():
    with _job_index_lock:
        _job_index["ts"] = 0.0


def record_done(db, job) -> bool:
    """Převedený zdroj do prep_done (volá Manager při dokončení úlohy ve stejné transakci). True = nový záznam."""
    try:
        jid = int(job.id)
        if db.query(models.PrepDone.id).filter(models.PrepDone.job_id == jid).first():
            return False
        key = norm_key(job.source_path)
        if not key:
            return False
        part = _part_kind(job.range_duration_sec, job.video_duration_sec, job.hbc_meta)
        if part == 2:
            J, me = models.Job, (jid, job.source_path, job.range_duration_sec, job.video_duration_sec)
            rows = db.query(J.id, J.source_path, J.range_duration_sec, J.video_duration_sec).filter(J.status == "COMPLETED", J.range_duration_sec > 0, J.source_path == job.source_path, J.id != jid).all()
            if jid not in _trials_of([me] + list(rows)):                          # tímhle kouskem je film hotový celý
                part = 1
                db.query(models.PrepDone).filter(models.PrepDone.job_id.in_([r[0] for r in rows]), models.PrepDone.part == 2).update({"part": 1}, synchronize_session=False)
        db.add(models.PrepDone(path_key=key[:2000], job_id=jid, part=part,
                               out_name=os.path.basename(str(job.dest_path or "").replace("\\", "/"))[:500],
                               done_at=job.completed_at or datetime.datetime.utcnow()))
        invalidate_job_index()
        try:                                     # znovu až po zápisu (seznam se mezitím mohl načíst se starým stavem)
            _sa_event.listen(db, "after_commit", lambda _s: invalidate_job_index(), once=True)
        except Exception:
            pass
        return True
    except Exception as e:
        mc.logger.warning(f"prep: done record {getattr(job, 'id', '?')}: {e}")
        return False


# ------------------------------------------------------------------------------ Smart Pre-Mux, který se nepovedl (2.19.0-dev.1)
_pm_noted = set()                  # úlohy, u kterých už je neúspěch zapsaný (hlášení workeru chodí každých pár sekund)


def _premux_title_key(job, payload=None) -> str:
    pl, jn = mc.unwrap_job_payload_nodes(payload if payload is not None else job.hb_json_payload)
    for d in (pl.get("Title"), pl.get("SourceTitleInfo")) if isinstance(pl, dict) else ():
        v = d.get("Playlist") if isinstance(d, dict) else None
        if isinstance(v, int) and not isinstance(v, bool) and v >= 0:
            return f"{v:05d}"
        m = re.search(r"(\d{1,5})\.mpls", str(v or ""), re.I)
        if m:
            return f"{int(m.group(1)):05d}"
    return f"t{mc.extract_title_and_range_from_job_node(jn, pl)[0]}"


def _active_toolset() -> str:
    try:
        return str((mc.toolsets.active_set() or {}).get("set") or "")
    except Exception:
        return ""


def premux_fail_note(db, job, devs, version: str, done: bool = False) -> bool:
    """Neúspěšný Pre-Mux z hlášení workeru, který by se u další úlohy ze stejného disku zopakoval → premux_fails. Převod, který
    se souborem Pre-Mux selhal („failed“), se zapíše až po dokončení bez něj. Dolby Vision z disku zachová jen Pre-Mux, proto se
    u takového filmu zapíše jen to, co spojit opravdu nejde."""
    p = next((x.get("p") or {} for x in devs or [] if isinstance(x, dict) and x.get("k") == "premux_skip"), None)
    why = str((p or {}).get("why") or "")
    if why not in ("clips", "tracks", "mkvmerge", "failed") or (why == "mkvmerge" and not p.get("keep")) or (why == "failed" and not done) \
            or job.id in _pm_noted or (why != "clips" and mc.job_wants_dv(job)):
        return False
    _pm_noted.add(job.id)
    try:
        key, title = norm_key(job.source_path)[:2000], _premux_title_key(job)
        if not key:
            return False
        db.query(models.PremuxFail).filter(models.PremuxFail.path_key == key, models.PremuxFail.title_key == title).delete(synchronize_session=False)
        db.add(models.PremuxFail(path_key=key, title_key=title, why=why, job_id=job.id, worker_version=str(version or ""), toolset=_active_toolset()))
        return True
    except Exception as e:
        mc.logger.warning(f"prep: premux record {getattr(job, 'id', '?')}: {e}")
        return False


def premux_fail_for(db, job, version: str, payload=None):
    """Záznam o neúspěšném Pre-Muxu tohoto titulu ({"why", "job_id"}), když pro worker této verze pořád platí, jinak None."""
    try:
        key = norm_key(job.source_path)[:2000]
        rows = db.query(models.PremuxFail).filter(models.PremuxFail.path_key == key).all() if key else []
        if not rows:
            return None
        title = _premux_title_key(job, payload)
        r = next((r for r in rows if r.title_key == title), None)
        if r is None or r.toolset != _active_toolset() or mc._version_tuple(str(version or "")) > mc._version_tuple(r.worker_version or "0"):
            return None
        return {"why": r.why, "job_id": r.job_id}
    except Exception as e:
        mc.logger.warning(f"prep: premux record {getattr(job, 'id', '?')}: {e}")
        return None


def _premux_forget(db, rel_paths) -> None:
    """Načíst znovu: Pre-Mux se u zdrojů zkusí znovu. Úloha nese celou cestu, zdroj relativní k Inputs."""
    root = _path_parts(inputs_root())
    want = [_path_parts(p) for p in rel_paths]
    for r in db.query(models.PremuxFail).all():
        parts = str(r.path_key or "").split("/")
        if any(same_source(parts, w, root) for w in want):
            _pm_noted.discard(r.job_id)
            db.delete(r)


def backfill_done() -> int:
    """Dokončené úlohy z doby před 2.16.0-dev.4 (a úlohy dokončené mimo complete_job) → prep_done. Jen chybějící. U zapsaných doplní, že šlo
    jen o část filmu, dokud je úloha v historii (2.19.0-dev.7)."""
    prev = set_tx_immediate(True)
    db = SessionLocal()
    n = 0
    try:
        have = {int(r[0]) for r in db.query(models.PrepDone.job_id).all()}
        trials = trial_ids(db)

        def part_of(jid, rng, full, meta):
            return 2 if int(jid) in trials else min(1, _part_kind(rng, full, meta))

        for r, rng, full, meta in db.query(models.PrepDone, models.Job.range_duration_sec, models.Job.video_duration_sec, models.Job.hbc_meta).join(
                models.Job, models.Job.id == models.PrepDone.job_id).filter(models.Job.status == "COMPLETED", models.Job.range_duration_sec > 0).all():
            if r.part != part_of(r.job_id, rng, full, meta):
                r.part = part_of(r.job_id, rng, full, meta)
        for jid, src, dest, comp, rng, full, meta in db.query(models.Job.id, models.Job.source_path, models.Job.dest_path, models.Job.completed_at, models.Job.range_duration_sec,
                                                              models.Job.video_duration_sec, models.Job.hbc_meta).filter(models.Job.status == "COMPLETED").all():
            if int(jid) in have:
                continue
            key = norm_key(src)
            if not key:
                continue
            db.add(models.PrepDone(path_key=key[:2000], job_id=int(jid), part=part_of(jid, rng, full, meta),
                                   out_name=os.path.basename(str(dest or "").replace("\\", "/"))[:500],
                                   done_at=comp or datetime.datetime.utcnow()))
            n += 1
        db.commit()
    except Exception as e:
        db.rollback()
        mc.logger.warning(f"prep: done backfill: {e}")
    finally:
        db.close()
        set_tx_immediate(prev)
    if n:
        invalidate_job_index()
    return n


# ------------------------------------------------------------------------------ fronta zpracování na pozadí
def _fmt_s(ms) -> str:
    s = (ms or 0) / 1000.0
    txt = f"{s:.1f} s" if s < 100 else f"{int(round(s))} s"
    return txt.replace(".", ",") if getattr(mc.AppState, "ui_lang", "en") == "cs" else txt


def _load_times() -> list:
    """Naučené časy skenů z minulého běhu ({"v": 1, "t": [[stroj, druh zdroje, převádí, [sekundy…]], …]})."""
    try:
        with open(TIMES_FILE, "r", encoding="utf-8") as f:
            t = _jdict(f.read()).get("t")
        return t if isinstance(t, list) else []
    except OSError:
        return []


class _Engine:
    def __init__(self):
        self.lock = threading.RLock()
        self.cond = threading.Condition(self.lock)
        self.read_q = deque()
        self.scan_q = deque()
        self.active = {}          # id → {"phase", "proc", "progress", "since"}
        self.stop_ids = set()
        self.ver = 1
        self.started = False
        self.stopping = False
        self.scans_running = 0
        self.saves = 0
        self._times_saved = 0
        self.last_presence_check = 0.0
        self._cut_done = {}                                # zdroje načtené znovu, protože už jsou celé: {id: kdy se do nich zapisovalo}
        self._pending = {}        # id → struktura čekající na sken HandBrake (jen v paměti)
        self._scan_data = {}      # id → struktura právě skenovaného zdroje (pro detail během skenu)
        # Sken zaškrtnutých titulů (2.16.0-dev.5): (id zdroje, číslo titulu, klíč titulu) – mají přednost před
        # skenem dalších zdrojů dávky (uživatel na ně čeká v seznamu titulů); od 2.16.0-dev.19 i víc titulů
        # stejného zdroje najednou (self.active[zdroj]["t"] = {klíč titulu: průběh})
        self.title_q = deque()
        self.title_pending = {}   # id → {klíč titulu}
        # S6 (2.16.0-dev.16, AUD-3.8): zdroje, které se mají načíst znovu, jakmile dojede jejich zastavené načítání
        self._requeue = set()

    # -------------------------------------------------------------- spuštění
    def start(self):
        with self.lock:
            if self.started:
                return
            self.started = True
        for d in (PREP_DIR, CACHE_DIR, TMP_DIR):
            os.makedirs(d, exist_ok=True)
        for name in os.listdir(TMP_DIR):                     # zbytky po přerušeném běhu (jen naše dočasné soubory)
            p = os.path.join(TMP_DIR, name)
            shutil.rmtree(p, ignore_errors=True) if os.path.isdir(p) else _silent_remove(p)
        bd_names.remove_mirror(MIRROR_DIR)                    # zrcadla disků: jen odkazy (zdroje se nemažou)
        try:
            cache_prune()
        except Exception:
            pass
        svc.import_times(_load_times())                       # naučené časy skenů (odhad, kdo sken dokončí nejdřív)
        self._times_saved = svc.times_rev[0]
        pending = []
        db = SessionLocal()
        try:
            for r in db.query(models.PrepSource).filter(models.PrepSource.status.in_(ACTIVE_STATUSES + ("ready", "error"))).order_by(models.PrepSource.sort_order).all():
                if r.status in ACTIVE_STATUSES or _info_outdated(r.info):
                    pending.append(r.id)          # po aktualizaci s novým formátem souhrnu / mezipaměti načíst znovu
        except Exception as e:
            mc.logger.warning(f"prep: start: {e}")
        finally:
            db.close()
        if pending:
            self._set_status(pending, "waiting", "")
            with self.lock:
                self.read_q.extend(pending)
        threading.Thread(target=self._reader_loop, name="hb-prep-read", daemon=True).start()
        for i in range(SCAN_THREADS):
            threading.Thread(target=self._scanner_loop, name=f"hb-prep-scan{i + 1}", daemon=True).start()

    def stop(self):
        with self.lock:
            self.stopping = True
            procs = [p for a in self.active.values() for p in self._procs(a)]
            self.cond.notify_all()
        for p in procs:
            kill_tree(p, grace=2.0)
        self.save_times()

    def save_times(self):
        """Naučené časy skenů na disk, když přibyly (nejvýš jednou za pár minut z vlákna čtení a při vypnutí)."""
        rev = svc.times_rev[0]
        if rev == self._times_saved:
            return
        try:
            mc.atomic_write_json(TIMES_FILE, {"v": 1, "t": svc.export_times()}, mode=0o644, indent=None)
            self._times_saved = rev
        except OSError as e:
            mc.logger.warning(f"prep: scan times: {e}")

    # -------------------------------------------------------------- záznamy o běžící práci (pod zámkem)
    @staticmethod
    def _procs(a) -> list:
        return [x["proc"] for x in [a, *(a.get("t") or {}).values()] if x.get("proc")]

    def _slot(self, who):
        """Běžící práce: who = číslo zdroje, nebo (číslo zdroje, klíč titulu) u skenu zaškrtnutého titulu."""
        if isinstance(who, tuple):
            return ((self.active.get(who[0]) or {}).get("t") or {}).get(who[1])
        return self.active.get(who)

    def bump(self):
        if getattr(_HOLD, "n", 0):          # hromadná akce v tomto vlákně (hold_bumps): jedno zvýšení až na konci
            _HOLD.pending = True
            return
        with self.lock:
            self.ver += 1

    # -------------------------------------------------------------- databáze
    def _set_status(self, ids, status, detail="", **fields):
        if not ids:
            return
        prev = set_tx_immediate(True)
        db = SessionLocal()
        try:
            now = datetime.datetime.utcnow()
            for r in db.query(models.PrepSource).filter(models.PrepSource.id.in_(list(ids))).all():
                r.status = status
                r.detail = (detail or "")[:500]
                r.updated_at = now
                # kdy zdroj zmizel z Inputs (automatický úklid převedených zdrojů po N dnech, 2.16.0-dev.4)
                if status == "missing":
                    if not float(getattr(r, "missing_since", 0) or 0):
                        r.missing_since = time.time()
                else:
                    r.missing_since = 0.0
                for k, v in fields.items():
                    setattr(r, k, v)
            db.commit()
        except Exception as e:
            db.rollback()
            mc.logger.warning(f"prep: status update failed: {e}")
        finally:
            db.close()
            set_tx_immediate(prev)
        self.bump()

    def _row(self, sid):
        db = SessionLocal()
        try:
            r = db.query(models.PrepSource).filter(models.PrepSource.id == sid).first()
            if r is None:
                return None
            return {"id": r.id, "rel": r.rel_path, "kind": r.kind, "name": r.name, "status": r.status}
        finally:
            db.close()

    # -------------------------------------------------------------- zařazení, zrušení
    def enqueue(self, ids, front=False):
        ids = [int(i) for i in ids]
        with self.lock:
            for i in ids:
                if i in self.active:
                    # S6 (2.16.0-dev.16, AUD-3.8): zdroj se ještě načítá (zastavený HandBrake dojíždí) – zařadí se, až
                    # doběhne (_take_requeue). Dřív se požadavek ztratil (a zastavení zrušilo) a „Načíst znovu“
                    # nechalo zdroj natrvalo „Čeká“.
                    self._requeue.add(i)
                    continue
                self.stop_ids.discard(i)
                if i in self.read_q or i in self.scan_q:
                    continue
                if front:
                    self.read_q.appendleft(i)
                else:
                    self.read_q.append(i)
            self.cond.notify_all()

    def _take_requeue(self, sid) -> bool:
        """Pod zámkem: zdroj, který doběhl a má se načíst znovu (S6) → na začátek fronty. True = zařazen."""
        if sid not in self._requeue or self.stopping:
            return False
        self._requeue.discard(sid)
        self.stop_ids.discard(sid)
        if sid not in self.read_q and sid not in self.scan_q:
            self.read_q.appendleft(sid)
        self.cond.notify_all()
        return True

    def cancel(self, ids=None) -> int:
        """Zastaví načítání vybraných zdrojů (None = všech). Vrátí počet zastavených."""
        with self.lock:
            if ids is None:
                ids = set(self.read_q) | set(self.scan_q) | set(self.active)
            ids = {int(i) for i in ids}
            self._requeue.difference_update(ids)
            hit = set()
            for q in (self.read_q, self.scan_q):
                for i in list(q):
                    if i in ids:
                        q.remove(i)
                        hit.add(i)
            for job in list(self.title_q):
                if job[0] in ids:
                    self.title_q.remove(job)
            for i in ids:
                self.title_pending.pop(i, None)
            for i, a in self.active.items():
                if i in ids:
                    self.stop_ids.add(i)
                    hit.add(i)
                    for p in self._procs(a):
                        threading.Thread(target=kill_tree, args=(p,), daemon=True).start()
            queued_only = [i for i in hit if i not in self.active]
        if queued_only:
            self._set_status(queued_only, "cancelled", "")
        return len(hit)

    def forget(self, ids):
        self.cancel(ids)

    def request_titles(self, sid, items) -> int:
        """Zařadí sken zaškrtnutých titulů zdroje (items = [(číslo titulu, klíč)]). Vrátí počet nově zařazených."""
        n = 0
        with self.lock:
            pend = self.title_pending.setdefault(int(sid), set())
            for hb, key in items or []:
                if not hb or key in pend:
                    continue
                pend.add(key)
                self.title_q.append((int(sid), int(hb), str(key)))
                n += 1
            if not pend:
                self.title_pending.pop(int(sid), None)
            self.cond.notify_all()
        if n:
            self.bump()
        return n

    def pending_titles(self, sid) -> set:
        with self.lock:
            return set(self.title_pending.get(int(sid)) or ())

    def _done_title(self, sid, key):
        with self.lock:
            pend = self.title_pending.get(int(sid))
            if pend is not None:
                pend.discard(key)
                if not pend:
                    self.title_pending.pop(int(sid), None)

    def live(self) -> dict:
        with self.lock:
            out = {}
            for i, a in self.active.items():
                # víc titulů zdroje najednou (2.16.0-dev.19): průběh ukazuje nejstarší z nich, n = kolik jich běží
                x = next(iter((a.get("t") or {}).values()), a)
                out[i] = {"phase": a.get("phase"), "progress": dict(x.get("progress") or {}),
                          "elapsed": round(time.monotonic() - x.get("since", time.monotonic()), 1)}
                if x.get("svc"):
                    out[i]["svc"] = dict(x["svc"])
                if len(a.get("t") or ()) > 1:
                    out[i]["n"] = len(a["t"])
            return {"active": out, "read_q": len(self.read_q), "scan_q": len(self.scan_q), "ver": self.ver,
                    "parallel": prep_parallel(), "running": self.scans_running, "title_q": len(self.title_q)}

    def _stopped(self, sid) -> bool:
        with self.lock:
            return self.stopping or sid in self.stop_ids

    # -------------------------------------------------------------- 1. fáze: struktura
    def _reader_loop(self):
        while True:
            with self.lock:
                while not self.read_q and not self.stopping:
                    self.cond.wait(5)
                    if not self.read_q and not self.stopping and time.monotonic() - self.last_presence_check > PRESENCE_CHECK_S:
                        break
                if self.stopping:
                    return
                if not self.read_q:
                    self.last_presence_check = time.monotonic()
            if not self.read_q:
                self.save_times()
                try:
                    self._presence_check()
                except Exception as e:
                    mc.logger.warning(f"prep: presence check: {e}")
                continue
            with self.lock:
                if not self.read_q:
                    continue
                sid = self.read_q.popleft()
                self.active[sid] = {"phase": "reading", "proc": None, "progress": {}, "since": time.monotonic()}
            try:
                self._read_one(sid)
            except Exception as e:
                mc.logger.warning(f"prep: read {sid}: {e}")
                self._finish_error(sid, str(e))
            finally:
                requeued = False
                with self.lock:
                    a = self.active.get(sid)
                    if a and a.get("phase") == "reading":
                        self.active.pop(sid, None)
                        requeued = self._take_requeue(sid)
                    self.cond.notify_all()
                if requeued:
                    self._set_status([sid], "waiting", "")

    def _presence_check(self):
        """Zdroj smazaný z Inputs → „Nenalezeno“; vrácený zpět → načíst znovu (obvykle z mezipaměti). Jen stat."""
        gone, back = [], []
        # celé Inputs nedostupné – nic neměnit. S6 (2.16.0-dev.16, AUD-3.7): i prázdná složka (odpojený disk NASu nechá
        # na Linuxu prázdný přípojný bod) – dřív se všechny zdroje označily „Nenalezeno“ a po připojení načetly znovu
        if not _inputs_available():
            return
        db = SessionLocal()
        try:
            rows = db.query(models.PrepSource.id, models.PrepSource.rel_path, models.PrepSource.status).filter(
                models.PrepSource.status.in_(("ready", "error", "cancelled", "missing"))).all()
        finally:
            db.close()
        for sid, rel, st in rows:
            try:
                ok = os.path.exists(resolve_rel(rel))
            except ValueError:
                ok = False
            if st == "missing" and ok:
                back.append(sid)
            elif st != "missing" and not ok:
                gone.append(sid)
        if gone:
            self._set_status(gone, "missing", "")
        if back:
            self._set_status(back, "waiting", "")
            self.enqueue(back)
        try:
            auto_clean()
        except Exception as e:
            mc.logger.warning(f"prep: auto clean: {e}")
        self._cut_check()

    def _cut_check(self):
        """Zdroje, které nebyly celé (2.20.0-dev.7): ještě se kopírují → nová čísla, už jsou celé → načíst znovu od začátku."""
        db = SessionLocal()
        try:
            rows = db.query(models.PrepSource.id, models.PrepSource.rel_path, models.PrepSource.info, models.PrepSource.status, models.PrepSource.detail, models.PrepSource.kind).filter(
                models.PrepSource.status.in_(("ready", "error")), _sa_or(models.PrepSource.info.like('%"cut": {"%'), models.PrepSource.info.like('%"cuts": {"%'))).all()
        finally:
            db.close()
        whole = []
        for sid, rel, raw, st, detail, kind in rows:
            info = _jdict(raw)
            old = info.get("cut") or {}
            if not old and kind != "bd":                # celý obraz disku, ve kterém chybí jen klip některého titulu – líp už nebude
                continue
            try:
                p = resolve_rel(rel)
                if not os.path.exists(p):
                    continue
                now_ = source_check.look(p, None, old)
            except (ValueError, OSError):
                continue
            if not now_:
                if not source_check.readable(p):        # NAS zrovna neodpovídá – o zdroji to nic neříká
                    continue
                t = source_check.touched(p)
                if self._cut_done.get(sid) != t:        # jednou na každou změnu zdroje
                    self._cut_done[sid] = t
                    whole.append(sid)
            elif old and (now_["have"], now_["grow"]) != (old.get("have"), old.get("grow")):
                info["cut"] = now_
                self._set_status([sid], st, detail or "", info=json.dumps(info, ensure_ascii=False))
        if whole:
            rescan(whole)

    def _set_proc(self, who, p):
        with self.lock:
            a = self._slot(who)
            if a is not None:
                a["proc"] = p
            if p is not None and (who[0] if isinstance(who, tuple) else who) in self.stop_ids:
                threading.Thread(target=kill_tree, args=(p,), daemon=True).start()

    def _read_one(self, sid):
        row = self._row(sid)
        if row is None:
            return
        if self._stopped(sid):
            self._set_status([sid], "cancelled", "")
            return
        try:
            abs_p = resolve_rel(row["rel"])
        except ValueError as e:
            self._finish_error(sid, str(e))
            return
        if not os.path.exists(abs_p):
            self._set_status([sid], "missing", "")
            return
        self._set_status([sid], "reading", "")
        t0 = time.monotonic()
        kind = row["kind"]
        if kind in ("iso_bd", "iso_dvd"):
            # ISO se při prvním načtení přeznačí podle obsahu (iso_bd / iso_dvd); při opětovném načtení (Načíst znovu,
            # restart s novým formátem souhrnu) se musí číst znovu jako ISO – dřív skončilo „Nenalezen titul s videem“
            # (2.16.0-dev.4). Klíč mezipaměti tak zůstává stejný jako při prvním načtení.
            kind = "iso"
        hb_ver = hb_version()
        try:
            fp = source_fingerprint(kind, abs_p)
        except OSError as e:
            self._finish_error(sid, str(e))
            return
        key = cache_key(row["rel"], kind, fp, hb_ver)
        cached = cache_load(key)
        cut = source_check.look(abs_p) if kind != "bd" else {}          # disk Blu-ray po titulech (disc_structure._title_view)
        if cached and cached.get("complete") and not cached.get("iso_7z"):      # ISO, které 7-Zip neotevřel, zkusit znovu
            cached["cut"] = cut
            info = build_info(cached)
            tm = dict(cached.get("timings") or {})
            tm["cache"] = True
            tm["cache_ms"] = int((time.monotonic() - t0) * 1000)
            size = _source_size(kind, abs_p, cached)
            self._set_status([sid], "ready", "", info=json.dumps(info, ensure_ascii=False), timings=json.dumps(tm),
                             cache_key=key, size_bytes=size, kind=cached.get("kind") or kind)
            return
        data = {"rel": row["rel"], "kind": kind, "fp_len": len(fp), "hb_version": hb_ver, "created": time.time(),
                "structure": None, "probe": None, "hb": {}, "complete": False, "cut": cut,
                "size": _source_size(kind, abs_p, {}) if kind in ("file", "iso") else 0}
        timings = {}
        on_proc = lambda p: self._set_proc(sid, p)  # noqa: E731
        try:
            if kind == "file":
                data["probe"] = ffprobe_file(abs_p, on_proc)
            elif kind == "bd":
                data["structure"] = ds.read_bd_folder(abs_p)
            elif kind == "iso":
                sz = sevenzip_binary()
                if not sz:
                    raise RuntimeError("sevenzip_missing")
                try:
                    listing = ds.list_iso(abs_p, sz, proc_cb=on_proc)
                except RuntimeError as e:
                    # 2.16.0-dev.31: obraz s nestandardním souborovým systémem UDF (u autora 19. 12. Blu-ray ISO, které
                    # 7-Zip ani knihovna Blu-ray v HandBrake neotevřou) – nekončit chybou, ať ho zkusí sken HandBrake jako
                    # neznámé ISO; co 7-Zip vypsal, zůstane v Technických údajích a v upozornění zdroje
                    if not ISO_UNREADABLE_RE.search(str(e)):
                        raise
                    data["iso_7z"] = str(e).strip()[-300:]
                    listing = []
                tmp = os.path.join(TMP_DIR, f"iso-{sid}-{uuid.uuid4().hex[:8]}")
                if data.get("iso_7z"):
                    # 2.17.0-dev.8: Blu-ray, které neotevře ani HandBrake, přečte vlastní čtečka (iso_local.py)
                    own = _iso_local({"op": "tree", "src": abs_p, "out": tmp}, on_proc)
                    if own.get("ok"):
                        listing = _iso_own_order(own.get("listing") or [], tmp)
                        data["iso_own"] = {"label": str(own.get("label") or "")[:200]}
                        data.pop("iso_7z")
                    elif not str(own.get("err") or "").startswith("not_needed"):
                        data["iso_7z"] = (data["iso_7z"] + " · UDF: " + str(own.get("err") or "?"))[-300:]
                disc = ds.iso_disc_kind(listing)
                if disc == "bd":
                    try:
                        data["structure"] = ds.read_bd_iso(abs_p, sz, tmp, listing, proc_cb=on_proc, unpacked=bool(data.get("iso_own")))
                    finally:
                        shutil.rmtree(tmp, ignore_errors=True)
                    data["kind"] = "iso_bd"
                elif disc == "dvd":
                    data["kind"] = "iso_dvd"
                    data["structure"] = {"disc": "dvd"}
                else:
                    data["kind"] = "iso"
            elif kind == "dvd":
                data["structure"] = {"disc": "dvd"}
        except Exception as e:
            if self._stopped(sid):
                self._set_status([sid], "cancelled", "")
                return
            self._finish_error(sid, ("incomplete\n" + str(e))[:400] if cut else _err_text(e), info={"cut": cut} if cut else None)
            return
        if self._stopped(sid):
            self._set_status([sid], "cancelled", "")
            return
        timings["structure"] = int((time.monotonic() - t0) * 1000)
        info = build_info(data)
        # stav zapsat dřív, než si zdroj vezme skener (jinak by „Čeká na sken“ přepsalo „Sken HandBrake“)
        self._set_status([sid], "scan_wait", "", info=json.dumps(info, ensure_ascii=False), timings=json.dumps(timings),
                         cache_key=key, kind=data["kind"], size_bytes=_source_size(data["kind"], abs_p, data))
        with self.lock:
            self.active.pop(sid, None)
            stopped = self.stopping or sid in self.stop_ids
            requeued = self._take_requeue(sid)
            if not stopped and not requeued:
                self._pending[sid] = {"data": data, "key": key, "timings": timings, "abs": abs_p}
                self.scan_q.append(sid)
            self.stop_ids.discard(sid)
            self.cond.notify_all()
        if requeued:
            self._set_status([sid], "waiting", "")
        elif stopped:
            self._set_status([sid], "cancelled", "")

    # -------------------------------------------------------------- 2. fáze: sken HandBrake
    def _next_title_job(self):
        """První sken titulu, jehož zdroj se zrovna nenačítá (pod zámkem). Víc titulů stejného zdroje smí běžet najednou
        (2.16.0-dev.19 – dřív se díly seriálu a bonusy na disku skenovaly jeden po druhém)."""
        for job in list(self.title_q):
            a = self.active.get(job[0])
            if a is None or (a.get("phase") == "title" and job[0] not in self.stop_ids):
                self.title_q.remove(job)
                return job
        return None

    def _scanner_loop(self):
        while True:
            tjob = None
            with self.lock:
                while not self.stopping:
                    if self.title_q or self.scan_q:
                        room = svc.places(hb_version_nowait()) + SCAN_AHEAD - self.scans_running
                        if room + TITLES_AHEAD > 0:
                            tjob = self._next_title_job()
                        if tjob is not None or (room > 0 and self.scan_q):
                            break
                    self.cond.wait(1.0 if (self.title_q or self.scan_q) else 5)     # worker se mezitím mohl přihlásit
                if self.stopping:
                    return
                if tjob is not None:
                    sid = tjob[0]
                    job = None
                    a = self.active.setdefault(sid, {"phase": "title", "proc": None, "progress": {}, "since": time.monotonic(), "t": {}})
                    a["t"][tjob[2]] = {"proc": None, "progress": {"hb": tjob[1]}, "since": time.monotonic()}
                else:
                    sid = self.scan_q.popleft()
                    job = self._pending.pop(sid, None)
                    if job is not None:
                        self._scan_data[sid] = job
                    self.active[sid] = {"phase": "scanning", "proc": None, "progress": {}, "since": time.monotonic()}
                self.scans_running += 1
            try:
                if tjob is not None:
                    self._scan_title_job(*tjob)
                elif job is None:                     # zdroj zařazený znovu po restartu – začít strukturou
                    self.enqueue([sid], front=True)
                else:
                    self._scan_one(sid, job)
            except Exception as e:
                mc.logger.warning(f"prep: scan {sid}: {e}")
                if tjob is None:
                    self._finish_error(sid, _err_text(e))
            finally:
                if tjob is not None:
                    self._done_title(sid, tjob[2])
                with self.lock:
                    self.scans_running -= 1
                    others = (self.active.get(sid) or {}).get("t") if tjob is not None else None
                    if others is not None:
                        others.pop(tjob[2], None)
                    requeued = False
                    if not others:                        # poslední běžící titul zdroje (nebo sken celého zdroje)
                        self.active.pop(sid, None)
                        self._scan_data.pop(sid, None)
                        self.stop_ids.discard(sid)
                        requeued = self._take_requeue(sid)
                    self.cond.notify_all()
                if requeued:
                    self._set_status([sid], "waiting", "")
                if tjob is not None:
                    self.bump()
                    hook = ON_TITLES_SCANNED
                    if hook is not None:
                        try:
                            hook(sid)
                        except Exception:
                            pass

    def _progress(self, who, title, titles, prev, prevs, frac, step=0, steps=1):
        with self.lock:
            a = self._slot(who)
            if a is not None:
                a["progress"] = {"title": title, "titles": titles, "preview": prev, "previews": prevs,
                                 "frac": round((step + max(0.0, min(1.0, frac))) / max(1, steps), 3), "step": step + 1, "steps": steps}

    # -------------------------------------------------------------- 2.16.0-dev.6: sken na workeru, nebo na Manageru
    def _svc_status(self, who, state, worker):
        with self.lock:
            a = self._slot(who)
            if a is not None:
                a["svc"] = {"state": state, "worker": worker or ""}

    def _hb_scan(self, sid, rel, abs_p, title, previews, min_duration, on_proc, prog, stop, prio=PRIO_BATCH, who=None,
                 cls="") -> dict:
        """HandBrakeCLI --scan: servisní úlohou na workeru, nebo na Manageru (run_hb_scan; kolik najednou, hlídají
        servisní úlohy). Výsledek ve tvaru run_hb_scan; cesta ve výsledku workeru je cesta na Manageru."""
        who = sid if who is None else who

        def local():
            return run_hb_scan(abs_p, title, previews, min_duration, on_proc, prog, should_stop=stop)
        # S5 (2.16.0-dev.16, AUD-3.9): verzi HandBrake zjistit i za cenu čekání (vlákno skenu) – s hb_version_nowait()
        # šel první sken po startu Manageru nebo po výměně sady nástrojů na Manager i v režimu „Jen workery“
        res = svc.run("scan", sid, rel, {"title": int(title), "previews": int(previews), "min_duration": int(min_duration)},
                      prio, hb_version(), should_stop=stop,
                      on_status=lambda st, w: self._svc_status(who, st, w),
                      on_frac=lambda fr: prog(0, 0, 0, 0, fr) if prog else None, local_fn=local, cls=cls)
        return _svc_scan_result(res, abs_p)

    def _scan_one(self, sid, job):
        data, key, timings, abs_p = job["data"], job["key"], job["timings"], job["abs"]
        self._set_status([sid], "scanning", "")
        t0 = time.monotonic()
        kind = data["kind"]
        stop = lambda: self._stopped(sid)  # noqa: E731
        on_proc = lambda p: self._set_proc(sid, p)  # noqa: E731
        hbres = data["hb"] = {"titles": {}, "numbering": "", "runs": [], "main": None}
        err = ""
        rel = data.get("rel") or ""
        if kind == "file":
            r = self._hb_scan(sid, rel, abs_p, 1, HB_PREVIEWS, 0, on_proc, lambda *a: self._progress(sid, *a), stop, cls=_scan_class(data))
            hbres["runs"].append(_run_note(1, r))
            if r["titles"]:
                hbres["titles"]["1"] = r["titles"][0]
                hbres["main"] = 1
            err = "" if r["titles"] else (_tool_err(r["err"]) or r["err"] or "no_title")
        elif kind in ("bd", "iso_bd"):
            err = self._scan_bd(sid, abs_p, data, hbres, on_proc, stop)
        else:                                           # dvd, iso_dvd, neznámé ISO: celý disk jako HandBrake GUI
            r = self._hb_scan(sid, rel, abs_p, 0, HB_PREVIEWS, HB_MIN_DURATION, on_proc,
                              lambda *a: self._progress(sid, *a), stop, cls=_scan_class(data))
            hbres["runs"].append(_run_note(0, r))
            for t in r["titles"]:
                hbres["titles"][str(int(t.get("Index") or 0))] = t
            hbres["numbering"] = "handbrake"
            if r["titles"]:
                mf = r.get("main_feature") or 0
                if str(mf) not in hbres["titles"]:
                    mf = max(r["titles"], key=lambda t: int((t.get("Duration") or {}).get("Ticks") or 0)).get("Index")
                hbres["main"] = int(mf)
                if kind == "iso":
                    data["kind"] = kind = "iso_dvd" if int(r["titles"][0].get("Type", -1)) == 0 else ("iso_bd" if int(r["titles"][0].get("Type", -1)) == 1 else "iso")
            err = "" if r["titles"] else (r["err"] or "no_title")
            if not r["titles"] and data.get("iso_7z"):
                # ISO nepřečte 7-Zip ani HandBrake (2.16.0-dev.31): věta „Obraz ISO nejde otevřít“, výpisy obou nástrojů pod ní
                err = ("iso_unreadable\n7-Zip: " + data["iso_7z"] + ("\nHandBrake: " + str(r["err"]) if r["err"] else ""))[:400]
        if self._stopped(sid):
            self._set_status([sid], "cancelled", "")
            return
        timings["scan"] = int((time.monotonic() - t0) * 1000)
        timings["scan_titles"] = len(hbres["titles"])
        timings["scan_runs"] = len(hbres["runs"])
        info = build_info(data)
        if err and not hbres["titles"]:
            self._finish_error(sid, err, info=info, timings=timings)
            return
        hbres.pop("_renum", None)
        data["complete"] = True
        data["info"] = info
        data["timings"] = timings
        try:
            cache_save(key, data)
            self.saves += 1
            if self.saves % 50 == 0:
                cache_prune()
        except OSError as e:
            mc.logger.warning(f"prep: cache save failed: {e}")
        if data.get("iso_own") and ON_DISC_OPENED is not None:
            try:
                ON_DISC_OPENED(sid)                   # dřív jeden soubor bez jazyků, teď disk (2.17.0-dev.8)
            except Exception as e:
                mc.logger.warning(f"prep: disc opened {sid}: {e}")
        self._set_status([sid], "ready", "", info=json.dumps(info, ensure_ascii=False), timings=json.dumps(timings),
                         cache_key=key, kind=data["kind"])
        row = self._row(sid) or {}
        mc.append_manager_log(mc.T("prep_log_ready", row.get("name") or row.get("rel") or "?", _fmt_s(timings.get("structure")),
                                   _fmt_s(timings.get("scan")), timings.get("scan_titles", 0)))

    def _renumber(self, sid, abs_p, data, hbres, on_proc, stop, who=None) -> bool:
        """Čísla titulů HandBrake se liší od odhadu (jiné pořadí souborů na disku, jiná verze libbluray): rychlý sken
        celého disku (2 náhledy) → skutečná čísla všech titulů. Už ověřené tituly ve skenu zůstávají (mají svoje číslo)."""
        st = data.get("structure") or {}
        prog = lambda *a: self._progress(sid if who is None else who, *a)  # noqa: E731
        if data.get("iso_own"):
            r = _iso_own_scan(abs_p, data, 0, [(t["num"], ISO_LIST_PREVIEWS) for t in st.get("titles") or []], ISO_LIST_PREVIEWS, on_proc, prog, stop)
        else:
            r = run_hb_scan(abs_p, 0, HB_LIST_PREVIEWS, 0, on_proc, prog, should_stop=stop)
        hbres.setdefault("runs", []).append({"t": 0, "ms": r["ms"], "rc": r["rc"], "list": True})
        if not r["titles"]:
            return False
        by_pl = {int(t.get("Playlist", -1)): int(t.get("Index") or 0) for t in r["titles"]}
        hbres["numbering"] = "handbrake"
        hbres["numbering_by"] = ""                      # čísla podle HandBrake na Manageru (2.16.0-dev.6)
        hbres["_renum"] = True
        for t in st.get("titles") or []:
            t["hb"] = by_pl.get(t["num"])
        _rekey_scanned_titles(hbres, by_pl)
        st["numbering"] = "handbrake"
        row = self._row(sid) or {}
        mc.append_manager_log(mc.T("prep_log_numbering", row.get("name") or "?", 1))
        return True

    def _scan_bd_title(self, sid, abs_p, data, hbres, t, on_proc, stop, step=0, steps=1, prio=PRIO_BATCH, who=None):
        """Sken jednoho titulu Blu-ray s ověřením playlistu – servisní úlohou na workeru (worker přečísluje sám, stejně
        jako Manager), nebo na Manageru (_scan_bd_title_local). → titul ze skenu (JSON) nebo None."""
        if not t.get("hb") or stop():
            return None
        who = sid if who is None else who
        prog = (lambda a, b, cc, d, e, _s=step: self._progress(who, a, b, cc, d, e, _s, steps))

        def local():
            n0 = len(hbres.get("runs") or [])
            tj = self._scan_bd_title_local(sid, abs_p, data, hbres, t, on_proc, stop, step, steps, who=who)
            return {"_local": True, "tj": tj, "renumbered": len(hbres.get("runs") or []) - n0 > 1}
        args = {"title": int(t.get("hb") or 0), "playlist": int(t["num"]), "previews": HB_PREVIEWS,
                "list_previews": HB_LIST_PREVIEWS}
        res = svc.run("bd_title", sid, data.get("rel") or "", args, prio, hb_version(), should_stop=stop,
                      on_status=lambda st, w: self._svc_status(who, st, w),
                      on_frac=lambda fr: prog(0, 0, 0, 0, fr), local_fn=local, cls=_scan_class(data),
                      only_local=bool(data.get("iso_own")))      # obraz pro HandBrake připraví jen Manager (2.17.0-dev.8)
        if not isinstance(res, dict) or res.get("cancelled"):
            return None
        if res.get("_local"):
            return res.get("tj")
        return self._apply_worker_bd_title(sid, abs_p, data, hbres, t, res)

    def _apply_worker_bd_title(self, sid, abs_p, data, hbres, t, res):
        """Výsledek titulu Blu-ray od workeru: běhy HandBrake, přečíslování (stejně jako _renumber) a titul."""
        st = data.get("structure") or {}
        for rn in res.get("runs") or []:
            if isinstance(rn, dict):
                hbres.setdefault("runs", []).append({"t": _int(rn.get("t")), "ms": _int(rn.get("ms")),
                                                     "rc": _int(rn.get("rc")), "by": str(res.get("by") or "")[:80],
                                                     **({"list": True} if rn.get("list") else {})})
        num = res.get("numbering")
        if isinstance(num, dict) and num:
            by_pl = {}
            for k, v in num.items():
                try:
                    by_pl[int(k)] = int(v)
                except (TypeError, ValueError):
                    continue
            hbres["numbering"] = "handbrake"
            hbres["numbering_by"] = str(res.get("by") or "")[:80]
            hbres["_renum"] = True
            for x in st.get("titles") or []:
                x["hb"] = by_pl.get(x["num"])
            _rekey_scanned_titles(hbres, by_pl)
            st["numbering"] = "handbrake"
            row = self._row(sid) or {}
            mc.append_manager_log(mc.T("prep_log_numbering", row.get("name") or "?", 1))
        tj = res.get("title")
        if not isinstance(tj, dict) or _int(tj.get("Playlist"), -1) != int(t["num"]):
            return None
        n = _int(res.get("hb")) or _int(t.get("hb"))
        if not n:
            return None
        t["hb"] = n
        tj = dict(tj)
        tj["Path"] = abs_p
        hbres.setdefault("titles", {})[str(n)] = tj
        return tj

    def _scan_bd_title_local(self, sid, abs_p, data, hbres, t, on_proc, stop, step=0, steps=1, who=None):
        """Sken jednoho titulu Blu-ray s ověřením playlistu na Manageru. Nesouhlasí-li číslo, jednou přečísluje podle
        skutečného skenu disku a titul naskenuje pod správným číslem. → titul ze skenu (JSON) nebo None."""
        for attempt in range(2):
            n = t.get("hb")
            if not n or stop():
                return None
            prog = lambda a, b, cc, d, e, _s=step: self._progress(sid if who is None else who, a, b, cc, d, e, _s, steps)  # noqa: E731
            if data.get("iso_own"):
                r = _iso_own_scan(abs_p, data, int(n), [(t["num"], HB_PREVIEWS)], HB_PREVIEWS, on_proc, prog, stop)
            else:
                r = run_hb_scan(abs_p, int(n), HB_PREVIEWS, 0, on_proc, prog, should_stop=stop)
            hbres.setdefault("runs", []).append({"t": int(n), "ms": r["ms"], "rc": r["rc"]})
            tj = r["titles"][0] if r["titles"] else None
            if tj is not None and int(tj.get("Playlist", -1)) == int(t["num"]):
                hbres.setdefault("titles", {})[str(int(n))] = tj
                return tj
            # přečíslovat nejvýš jednou; čísla, která přečísloval worker (jiný systém – jiné pořadí shodných kopií
            # playlistu), smí Manager přečíslovat znovu podle sebe (2.16.0-dev.6)
            if attempt or (hbres.get("numbering") == "handbrake" and not hbres.get("numbering_by")) or stop():
                return None
            if not self._renumber(sid, abs_p, data, hbres, on_proc, stop, who=who):
                return None
        return None

    def _scan_bd(self, sid, abs_p, data, hbres, on_proc, stop) -> str:
        """Blu-ray při načtení: jen hlavní film (2.16.0-dev.5). Další tituly se skenují až po zaškrtnutí v seznamu
        titulů (request_titles). Když HandBrake hlavní film nepřečte, zkusí se další kandidát."""
        st = data.get("structure") or {}
        order = bd_scan_order(st)
        if not order:
            return "no_video_title"
        hbres["numbering"] = "emulated"
        steps = min(len(order), MAIN_CANDIDATES)
        for i, c in enumerate(order[:MAIN_CANDIDATES]):
            if stop():
                return "cancelled"
            if self._scan_bd_title(sid, abs_p, data, hbres, c, on_proc, stop, i, steps) is not None:
                hbres["main"] = int(c["hb"])
                break
        else:
            hbres["main"] = None
        return "" if hbres.get("titles") else "scan_failed"

    def _scan_title_job(self, sid, hb, key):
        """Sken zaškrtnutého titulu na pozadí (2.16.0-dev.5): výsledek se přidá do mezipaměti zdroje, předvyplnění pak
        z něj založí úlohu. Zdroj musí být načtený (ready)."""
        db = SessionLocal()
        try:
            r = db.query(models.PrepSource).filter(models.PrepSource.id == int(sid)).first()
            row = {"rel": r.rel_path, "status": r.status, "key": r.cache_key or "", "name": r.name} if r is not None else None
        finally:
            db.close()
        if row is None or row["status"] != "ready" or not row["key"]:
            return
        data = cache_load(row["key"])
        if not data:
            return
        try:
            abs_p = resolve_rel(row["rel"])
        except ValueError:
            return
        who = (int(sid), key)                           # vlastní průběh – zároveň můžou běžet další tituly zdroje
        stop = lambda: self._stopped(sid)  # noqa: E731
        on_proc = lambda p: self._set_proc(who, p)  # noqa: E731
        hbres = dict(data.get("hb") or {})
        hbres["titles"] = dict(hbres.get("titles") or {})
        hbres["runs"] = []                              # jen běhy tohoto skenu; k ostatním je přidá merge
        st = data.get("structure") or {}
        bd = st.get("disc") == "bd"
        if bd:
            t = next((x for x in st.get("titles") or [] if dt.title_key(x) == key), None)
            if t is None:
                return
            if str(t.get("hb")) in hbres["titles"]:
                return
            tj = self._scan_bd_title(sid, abs_p, data, hbres, t, on_proc, stop, prio=PRIO_TITLE, who=who)
        else:
            if str(int(hb)) in hbres["titles"]:
                return
            res = self._hb_scan(sid, row["rel"], abs_p, int(hb), HB_PREVIEWS, 0, on_proc,
                                lambda *a: self._progress(who, *a), stop, prio=PRIO_TITLE, who=who, cls=_scan_class(data))
            hbres["runs"].append(_run_note(int(hb), res))
            tj = res["titles"][0] if res["titles"] else None
        renum = bool(hbres.pop("_renum", False)) or (
            hbres.get("numbering") == "handbrake" and (data.get("hb") or {}).get("numbering") != "handbrake")

        def merge(d):
            # d = dnešní obsah mezipaměti: souběžný sken jiného titulu mezitím mohl přidat svůj titul nebo disk
            # přečíslovat (2.16.0-dev.19) – proto se přidává jen to, co zjistil tenhle sken
            h = d.setdefault("hb", {})
            cur = d.setdefault("structure", st) if bd else {}
            if renum:
                # S6 (2.16.0-dev.16, AUD-3.3): po přečíslování platí naskenované tituly i hlavní film pod novými čísly
                by_pl = {x["num"]: x.get("hb") for x in st.get("titles") or []}
                for x in cur.get("titles") or []:
                    x["hb"] = by_pl.get(x["num"])
                _rekey_scanned_titles(h, by_pl)
                h["numbering"] = cur["numbering"] = "handbrake"
                h["numbering_by"] = hbres.get("numbering_by") or ""
            if tj is not None:
                n = int(hb)
                if bd:
                    n = next((_int(x.get("hb")) for x in cur.get("titles") or [] if dt.title_key(x) == key), 0) or _int(t.get("hb"))
                h.setdefault("titles", {})[str(n)] = dict(tj, Index=n) if bd else tj
            h["runs"] = ((h.get("runs") or []) + hbres["runs"])[-200:]
        saved = cache_update(row["key"], merge)
        if saved is not None and renum:
            self._set_status([sid], "ready", "", info=json.dumps(build_info(saved), ensure_ascii=False))
        if tj is None and not stop():
            mc.append_manager_log(mc.T("prep_log_title_failed", row["name"] or "?", hb))

    def _finish_error(self, sid, msg, info=None, timings=None):
        fields = {}
        if info is not None:
            fields["info"] = json.dumps(info, ensure_ascii=False)
        if timings is not None:
            fields["timings"] = json.dumps(timings)
        self._set_status([sid], "error", msg, **fields)
        row = self._row(sid) or {}
        # kód s výpisem nástroje (2.16.0-dev.31): do logu věta a výpis na jednom řádku
        code, _, raw = str(msg or "").partition("\n")
        txt = mc.T("prep_err_" + code) if re.fullmatch(r"[a-z][a-z0-9_]{2,40}", code) else ""
        line = (txt + (" (" + " · ".join(raw.split("\n")) + ")" if raw else "")) if txt and txt != "prep_err_" + code else " · ".join(str(msg or "").split("\n"))
        mc.append_manager_log(mc.T("prep_log_failed", row.get("name") or row.get("rel") or "?", line))


def _int(v, default=0) -> int:
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


def _run_note(title, r) -> dict:
    """Záznam o jednom běhu HandBrake v mezipaměti (u workeru i jeho jméno – 2.16.0-dev.6)."""
    note = {"t": int(title), "ms": _int(r.get("ms")), "rc": _int(r.get("rc"), -1)}
    if r.get("by"):
        note["by"] = str(r["by"])[:80]
    return note


def _svc_scan_result(res, abs_p: str) -> dict:
    """Výsledek skenu (Manager nebo worker) ve tvaru run_hb_scan; data od workeru se ověří a cesta v titulech je cesta
    na Manageru (worker ji má jinou – SMB, vlastní připojení NASu)."""
    res = res if isinstance(res, dict) else {}
    titles = [dict(x) for x in (res.get("titles") or []) if isinstance(x, dict)] if isinstance(res.get("titles"), list) else []
    if res.get("by"):
        for x in titles:
            x["Path"] = abs_p
    out = {"ok": bool(res.get("ok")) and not res.get("cancelled"), "titles": titles,
           "main_feature": _int(res.get("main_feature")), "rc": _int(res.get("rc"), -1),
           "err": str(res.get("err") or "")[:300], "ms": _int(res.get("ms")), "cancelled": bool(res.get("cancelled"))}
    if res.get("by"):
        out["by"] = str(res["by"])[:80]
    return out


# 2.16.0-dev.31: výpis nástroje, který znamená vadný soubor – v Přípravě srozumitelná věta, výpis jen v Technických údajích
# (ffprobe u MKV bez začátku „EBML header parsing failed“, u jiných „Invalid data found when processing input“)
BAD_FILE_RE = re.compile(r"EBML header parsing failed|Invalid data found when processing input|moov atom not found|"
                         r"End of file|could not find codec parameters", re.I)
ISO_UNREADABLE_RE = re.compile(r"Cannot open the file as (?:\[\w+\] )?archive|Unsupported feature", re.I)


def _err_text(e) -> str:
    """Chyba pro řádek tabulky: krátký kód (ffprobe_missing …) web přeloží, jinak „Typ: text“.
    Známý výpis nástroje (2.16.0-dev.31) = kód, nový řádek a výpis (web ukáže větu podle kódu, výpis v Technických údajích)."""
    msg = str(e or "").strip()
    if re.fullmatch(r"[a-z][a-z0-9_]{2,40}", msg):
        return msg
    if isinstance(e, subprocess.TimeoutExpired):
        return "timeout"
    return _tool_err(msg) or f"{type(e).__name__}: {msg}"[:300]


def _tool_err(msg: str) -> str:
    """Kód a výpis pro známou chybu nástroje (2.16.0-dev.31), jinak prázdný řetězec."""
    msg = str(msg or "").strip()
    if BAD_FILE_RE.search(msg):
        return ("bad_file\n" + msg)[:400]
    if ISO_UNREADABLE_RE.search(msg):
        return ("iso_unreadable\n" + msg)[:400]
    return ""


def _silent_remove(p):
    try:
        os.remove(p)
    except OSError:
        pass


def _source_size(kind: str, abs_p: str, data: dict) -> int:
    if kind in ("file", "iso", "iso_bd", "iso_dvd"):
        try:
            return os.path.getsize(abs_p)
        except OSError:
            return 0
    if kind == "bd":
        return int(((data or {}).get("structure") or {}).get("stream_bytes") or 0)
    if kind == "dvd":
        tot = 0
        vts = ds._find_ci(abs_p, "VIDEO_TS")
        try:
            for e in os.scandir(vts):
                if e.name.upper().endswith(".VOB"):
                    tot += e.stat().st_size
        except OSError:
            pass
        return tot
    return 0


def build_info(data: dict) -> dict:
    """Souhrn zdroje pro řádek tabulky: druh, počet titulů, hlavní titul (sken HandBrake, jinak struktura / ffprobe)."""
    kind = data.get("kind") or ""
    st = data.get("structure") or {}
    hbres = data.get("hb") or {}
    titles_hb = hbres.get("titles") or {}
    info = {"kind": kind, "disc": "", "titles": 0, "titles_long": 0, "main": None, "candidates": [], "disc_name": "",
            "hb_version": data.get("hb_version", ""), "numbering": hbres.get("numbering") or st.get("numbering") or "",
            "warnings": [], "cf": CACHE_FORMAT, "if": INFO_FORMAT}
    if data.get("cut"):
        info["cut"] = data["cut"]                      # soubor, ISO nebo DVD není celé (2.20.0-dev.7)
    cuts = {str(t["hb"]): t["cut"] for t in st.get("titles") or [] if t.get("cut") and t.get("hb") is not None}
    if cuts:
        info["cuts"] = cuts                            # Blu-ray: které tituly nejsou celé
    if kind == "file":
        pr = data.get("probe") or {}
        info["disc"] = "file"
        info["container"] = pr.get("container", "")
        info["titles"] = info["titles_long"] = 1
        info["main"] = _probe_main(pr) if pr else None
        holes = [{"lang": ds._LANG_B_TO_T.get(a.get("lang"), a.get("lang") or "und"), "codec": a.get("codec") or "", "ms": a["hole"]}
                 for a in pr.get("audio") or [] if a.get("hole")]
        if holes:
            info["holes"] = holes[:6]
            info["warnings"].append("audio_hole")      # mezera uprostřed zvuku: worker ho přidá až po převodu (2.19.0-dev.5)
    elif st.get("disc") == "bd":
        info["disc"] = "uhd" if st.get("uhd") else "bd"
        info["disc_name"] = st.get("disc_name", "")
        ts = st.get("titles") or []
        info["titles"] = len(ts)
        info["titles_long"] = sum(1 for t in ts if t.get("duration", 0) >= HB_MIN_DURATION)
        info["playlists_total"] = st.get("playlists_total", 0)
        cands = bd_main_candidates(st)
        info["candidates"] = [{"hb": c["hb"], "mpls": c["mpls"], "duration": c["duration"], "chapters": c["chapters"],
                               "scanned": str(c["hb"]) in titles_hb} for c in cands]
        if cands:
            info["main"] = _struct_title_main(cands[0])
    elif st.get("disc") == "dvd" or kind in ("dvd", "iso_dvd"):
        info["disc"] = "dvd"
    if titles_hb:
        main = hbres.get("main")
        t = titles_hb.get(str(main)) if main is not None else None
        if t is None:
            t = next(iter(titles_hb.values()))
        pre = info.get("main") or {}
        info["main"] = hb_title_summary(t)
        _merge_pre_scan(info["main"], pre, st, kind)
        if info["disc"] == "dvd" or not info["disc"]:
            vals = list(titles_hb.values())
            info["titles"] = len(vals)
            info["titles_long"] = sum(1 for x in vals if int((x.get("Duration") or {}).get("Ticks") or 0) >= HB_MIN_DURATION * 90000)
            if not info["disc"]:
                ty = int(vals[0].get("Type", -1))
                info["disc"] = {0: "dvd", 1: "bd"}.get(ty, "file")
            info["disc_name"] = str(vals[0].get("Name") or "")[:200] if info["disc"] != "file" else ""
            if info["disc"] == "dvd":
                longest = sorted(vals, key=lambda x: -int((x.get("Duration") or {}).get("Ticks") or 0))[:MAIN_CANDIDATES]
                info["candidates"] = [{"hb": int(x.get("Index") or 0), "mpls": "",
                                       "duration": round(int((x.get("Duration") or {}).get("Ticks") or 0) / 90000.0, 3),
                                       "chapters": len(x.get("ChapterList") or []), "scanned": True} for x in longest]
    m = info.get("main") or {}
    if info["disc"] == "dvd" and m and not m.get("interlaced"):
        # DVD-Video je vždy 480i / 576i (i film se ukládá po půlsnímcích) – odstranění prokládání s detekcí česání
        # zpracuje jen snímky, na kterých česání najde (2.16.0-dev.14, R1)
        m["interlaced"], m["interlaced_by"] = True, "dvd"
    if any(t.get("premux") == "no" and t.get("mpls") == m.get("mpls") for t in st.get("titles") or [] if m.get("mpls")):
        m["premux"] = "no"                             # klipy titulu spojit nejdou – Příprava to řekne dopředu (2.19.0-dev.1)
    _add_bitrate(info, data)
    if m.get("interlaced"):
        info["warnings"].append("interlaced")
    if hbres.get("numbering") == "handbrake" and st.get("disc") == "bd":
        info["warnings"].append("numbering_handbrake")
    if data.get("iso_own") and st.get("disc") == "bd":
        info["warnings"].append("iso_own")             # převod ho nejdřív celý vybalí do Temp workeru (2.17.0-dev.8)
    if data.get("iso_7z") and titles_hb:
        # ISO, které 7-Zip neotevře (2.16.0-dev.31): HandBrake ho přečetl sám – jako disk (knihovna Blu-ray), nebo
        # jako jeden soubor (bez kapitol a jazyků stop); Pre-Mux u takového obrazu nepoběží
        info["warnings"].append("iso_raw" if info["disc"] == "file" else "iso_7z")
        info["iso_7z"] = data["iso_7z"]
    hbv = info.get("hb_version") or ""
    if hbv and _cluster_hb_version() and hbv != _cluster_hb_version():
        info["warnings"].append("hb_version_differs")
    return info


def _merge_pre_scan(m: dict, pre: dict, st: dict, kind: str):
    """Sken HandBrake nesmí smazat, co víme ze struktury disku a z ffprobe (2.16.0-dev.14, V4): HandBrake pozná
    prokládání jen na svých 10 náhledech – u klidných scén (REMUX seriálu 1080i) ho nenajde, ffprobe ho přečte
    z hlavičky videa (field_order) a struktura Blu-ray z formátu videa (1080i, 576i, 480i). Stejně HDR10+ u souborů.
    Pořadí: struktura disku → ffprobe → HandBrake (HandBrake jen doplní, např. soubor chybně označený jako progresivní)."""
    if not isinstance(m, dict):
        return
    pre = pre or {}
    il_by, t_bd = "", None
    if st.get("disc") == "bd":
        hb_i = m.get("hb")
        t_bd = next((x for x in st.get("titles") or [] if (x.get("hb") is not None and hb_i is not None and int(x["hb"]) == int(hb_i))
                     or (m.get("mpls") and x.get("mpls") == m.get("mpls"))), None)
        if t_bd is not None and str((t_bd.get("video") or {}).get("format") or "").endswith("i"):
            il_by = "structure"
    elif kind == "file" and pre.get("interlaced"):
        il_by = "probe"
    if st.get("disc") == "bd" and t_bd is not None and str((t_bd.get("video") or {}).get("hdr") or "") == "dv" \
            and m.get("hdr") in ("HDR10", "HDR10+"):
        # Dolby Vision UHD Blu-ray je ve druhé obrazové stopě – sken HandBrake ji nevidí, struktura disku ano (2.16.0-dev.29).
        # Zůstane jen s Pre-Muxem (mkvmerge spojí obě stopy) – web to při vypnutém Smart Pre-Muxu řekne (hdr_warn)
        base = m["hdr"]
        m.update(hdr="DV", hdr_base=base, hdr_label="DV · " + base, dv_name="7", hdr_warn="dv_premux")
    if il_by and not m.get("interlaced"):
        m["interlaced"], m["interlaced_by"] = True, il_by
    elif m.get("interlaced") and not m.get("interlaced_by"):
        m["interlaced_by"] = "hb"
    if pre.get("hdr10plus") and not m.get("hdr10plus"):
        m["hdr10plus"] = True
        if m.get("hdr") == "HDR10":
            m.update(hdr="HDR10+", hdr_label="HDR10+")
        elif m.get("hdr") == "DV" and m.get("hdr_base") == "HDR10":
            m.update(hdr_base="HDR10+", hdr_label="DV · HDR10+")


def _add_bitrate(info: dict, data: dict):
    """Průměrný datový tok hlavního titulu (celkem: velikost × 8 / délka; u souboru i obraz z ffprobe, je-li uložen
    – MKV ze mkvmerge má statistiku stopy BPS)."""
    m = info.get("main") or {}
    dur = float(m.get("duration") or 0)
    kind = data.get("kind") or ""
    size = 0
    if kind == "file":
        pr = data.get("probe") or {}
        if pr.get("bitrate"):
            info["bitrate"] = int(pr["bitrate"])
        size = int(data.get("size") or 0)
        vb = int(((pr.get("video") or {}).get("bitrate")) or 0)
        if vb:
            info["vbitrate"] = vb
    else:
        st = data.get("structure") or {}
        t = next((x for x in st.get("titles") or [] if m.get("mpls") and x.get("mpls") == m.get("mpls")), None)
        if t is not None:
            size = int(t.get("size") or 0)
    if not info.get("bitrate") and size and dur > 0:
        info["bitrate"] = int(size * 8 / dur)


def _info_outdated(raw) -> bool:
    i = _jdict(raw)
    return i.get("cf") != CACHE_FORMAT or i.get("if") != INFO_FORMAT


def _cluster_hb_version() -> str:
    """Verze HandBrake v sadě nástrojů clusteru (jakou mají workery) – sken se stejnou verzí dá stejná čísla titulů."""
    try:
        for plat in (mc.MANAGER_LINUX_SET, "linux", "windows", "linux_arm64"):
            v = (mc.toolsets.platform_versions(plat) or {}).get("handbrake") if plat else ""
            if v:
                return str(v)
    except Exception:
        pass
    return ""


ENGINE = _Engine()


def prep_parallel() -> int:
    """Skenů najednou na Manageru (1 / 2 / 4) – hlídají servisní úlohy."""
    return svc.local_slots()


def _scan_class(data: dict) -> str:
    """Druh zdroje pro odhad, jak dlouho sken potrvá (service_tasks.BASE_S)."""
    kind = data.get("kind") or ""
    if kind == "file":
        v = (data.get("probe") or {}).get("video") or {}
        return "f_4k" if _int(v.get("height")) > 1200 or _int(v.get("width")) > 2600 else "f_hd"
    if kind in ("bd", "iso_bd"):
        return "uhd" if (data.get("structure") or {}).get("uhd") else "bd"
    return "dvd"


# ------------------------------------------------------------------------------ rozhraní pro main.py
def _next_source_id(db) -> int:
    """Číslo pro nový zdroj (2.16.0-dev.17): nikdy číslo dřívějšího zdroje. SQLite by dalšímu zdroji dalo číslo
    smazaného posledního řádku a nový zdroj by „zdědil“ odeslané úlohy odebraného zdroje (převedeno, strom, převedeno
    dříve). Odeslané úlohy odebraných zdrojů nesou jeho číslo záporně (remove) – i to se počítá."""
    a = db.query(_sa_func.max(models.PrepSource.id)).scalar() or 0
    b = db.query(_sa_func.max(_sa_func.abs(models.PrepItem.source_id))).scalar() or 0
    return max(int(a), int(b)) + 1


def add_sources(rel_paths, recursive: bool = True) -> dict:
    t0 = time.monotonic()
    disc = discover(rel_paths, recursive=recursive)
    added, existing = [], []
    prev = set_tx_immediate(True)
    db = SessionLocal()
    try:
        total = db.query(models.PrepSource).count()
        rels = [f["rel"] for f in disc["found"]]
        have = {}
        for i in range(0, len(rels), 500):
            for r in db.query(models.PrepSource).filter(models.PrepSource.rel_path.in_(rels[i:i + 500])).all():
                have[r.rel_path] = r
        top = db.query(models.PrepSource.sort_order).order_by(models.PrepSource.sort_order.desc()).first()
        order = (top[0] if top and top[0] is not None else 0) + 1
        next_id = _next_source_id(db)
        now = datetime.datetime.utcnow()
        for f in disc["found"]:
            r = have.get(f["rel"])
            if r is not None:
                existing.append(r.id)
                continue
            if total + len(added) >= MAX_SOURCES_TOTAL:
                disc["skipped"].append({"rel": f["rel"], "reason": "list_full"})
                continue
            r = models.PrepSource(id=next_id, rel_path=f["rel"], kind=f["kind"], name=f["name"][:300],
                                  size_bytes=int(f["size"] or 0),
                                  mtime=float(f["mtime"] or 0.0), status="waiting", detail="", info="", timings="",
                                  cache_key="", sort_order=order, added_at=now, updated_at=now)
            order += 1
            next_id += 1
            db.add(r)
            db.flush()
            added.append(r.id)
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()
        set_tx_immediate(prev)
    retry = []
    if existing:                                   # už v seznamu: chybu nebo zastavené načíst znovu
        db = SessionLocal()
        try:
            retry = [r.id for r in db.query(models.PrepSource).filter(models.PrepSource.id.in_(existing),
                     models.PrepSource.status.in_(("error", "cancelled", "missing"))).all()]
        finally:
            db.close()
    ENGINE.enqueue(added + retry)
    ENGINE.bump()
    ms = int((time.monotonic() - t0) * 1000)
    mc.append_manager_log(mc.T("prep_log_added", len(added), len(existing), len(disc["skipped"]), _fmt_s(disc["ms"])))
    return {"ok": True, "added": len(added), "existing": len(existing), "skipped": disc["skipped"][:200],
            "skipped_count": len(disc["skipped"]), "discover_ms": disc["ms"], "ms": ms, "ids": added + existing}


_FILM_CACHE = {}


def film_of(rel: str, name: str, kind: str) -> dict:
    """Název, rok, edice a díl seriálu (media_names.film_info) pro řádek seznamu – v paměti podle cesty."""
    key = (rel or "", kind or "")
    v = _FILM_CACHE.get(key)
    if v is None:
        parts = [x for x in str(rel or "").split("/") if x]
        parents = list(reversed(parts[:-1]))
        v = mn.film_info(name or (parts[-1] if parts else ""), parents, kind or "")
        if len(_FILM_CACHE) > 20000:
            _FILM_CACHE.clear()
        _FILM_CACHE[key] = v
    return dict(v)


# Stav práce u zdroje (2.16.0-dev.4) – počítá se jen tady (seznam, detail, filtr na webu).
# Pořadí důležitosti: Nenalezeno, Načítá se, Chyba načtení, Ve frontě, Převedeno, Zkontrolovat / Připraveno.
# Nová úloha (rozpracovaná) u převedeného zdroje ukáže svůj stav s poznámkou „převedeno dříve“.
HARD_REVIEW = ("no_preset", "prefill_failed", "cuts", "no_titles")


def cut_of(info: dict, title) -> dict:
    """Není zdroj (u Blu-ray titul úlohy) celý? {"have", "want" v bajtech, "grow"}, nebo {}."""
    return (info or {}).get("cut") or ((info or {}).get("cuts") or {}).get(str(title or 1)) or {}


def draft_view(d: dict, marks: dict, sctx: str = "", elsewhere: dict = None, hold=False, cut: dict = None) -> dict:
    """Jedna rozpracovaná úloha zdroje pro seznam: stav Připraveno / Zkontrolovat s důvody. elsewhere = film už je převedený nebo
    čeká z jiného zdroje (film_elsewhere) – důvod, dokud uživatel tuhle úlohu neprojde; potvrzení série na něj nestačí.
    sctx = rozhodnutí u série (2.16.0-dev.15, R4 / P7): "ok" = sérii uživatel potvrdil (preset série nebo „Potvrdit
    sérii“) – platí i pro díly načtené později; "others" = dílu chybí jazyk, který ostatní díly série mají – potvrzení
    série se na něj nevztahuje (zůstane Zkontrolovat s poznámkou).
    hold = na co čeká odeslání do fronty (prep_grain.holds): True = preset teprve vybere měření zrna, ověřovat ten podle roku nemá smysl;
    "roles" = porovnává se zvuk a komentáře se mají vynechat (2.20.0-dev.3)."""
    notes = d.get("notes") or {}
    reasons = [dict(x) for x in (notes.get("review") or []) if isinstance(x, dict) and x.get("code") and not (hold is True and x["code"] == "verify_preset")]
    if notes.get("variant", "main") == "main" and marks.get("failed") and not marks.get("queued") and not marks.get("done"):
        reasons.append({"code": "failed", "job": (marks.get("f") or [None])[-1]})
    reviewed = bool(notes.get("reviewed"))
    if sctx == "others":
        for x in reasons:
            if x["code"] == "no_lang":
                x["others"] = True
    elif sctx == "ok" and reasons:
        reviewed = True
    hard = [x for x in reasons if x["code"] in HARD_REVIEW]
    if reviewed and not hard:
        reasons = []
    if elsewhere and notes.get("variant", "main") == "main" and not notes.get("reviewed"):
        reasons.insert(0, elsewhere)
    if cut and not (d.get("notes") or {}).get("reviewed"):
        reasons.insert(0, dict(cut, code="incomplete"))
    k = "review" if reasons else "ready"
    sm = notes.get("sum") or {}
    return {"draft": d["id"], "k": k, "reasons": reasons if k == "review" else [], "variant": notes.get("variant", "main"),
            "title": d.get("title"), "preset_key": d.get("preset_key") or "", "preset": sm.get("preset_name", ""),
            "preset_why": notes.get("default") or {}, "out": sm.get("out", ""), "res": sm.get("res", ""), "rf": sm.get("rf"),
            "tracks": sm.get("tracks") or {"audio": [], "subs": []}, "manual": bool(notes.get("manual")),
            "no_audio_first": bool(sm.get("no_audio_first")), "lang": sm.get("lang", ""),
            "updated": d.get("updated") or "", "reviewed": reviewed, "series_ok": sctx == "ok",
            # titul disku (2.16.0-dev.5): klíč, edice verze filmu, bonus (druh, název), složka výstupu
            "key": notes.get("key") or "", "edition": notes.get("edition") or "",
            "extra": notes.get("extra") or None, "dir": sm.get("dir", ""),
            "episode": notes.get("episode") or None,                       # díl seriálu na disku (2.16.0-dev.11)
            # prokládání (2.16.0-dev.13): None = úloha z doby před dev.13 (neví se), "" = bez odstranění, jinak filtr
            "interlaced": sm.get("interlaced"), "deint": sm.get("deint"),
            # 2.20.0-dev.1: změřené zrno, jestli na něj preset teprve čeká a jestli má úloha po změření sama do fronty
            "grain": notes.get("grain") or None, "hold": hold or False, "send": bool(hold and notes.get("send")),
            "trial": notes.get("trial") or 0}                              # nastavení převzaté z převedené části filmu (2.20.0-dev.17)


def title_reasons(tsel: dict, drafts: list) -> list:
    """Důvody ke kontrole ze seznamu titulů disku (2.16.0-dev.5): víc verzí filmu, dokud uživatel volbu nepotvrdí
    (vážný důvod); disk možná obsahuje díly, disk vypadá jako bonusový k filmu ve stejné složce (mírné – pominou,
    když je hlavní úloha zkontrolovaná, bonusový disk zmizí přiřazením)."""
    sm = (tsel or {}).get("sum") or {}
    out = []
    if len(sm.get("versions") or []) >= 2 and not tsel.get("cuts_ok") and not tsel.get("bonus_of"):
        out.append({"code": "cuts", "n": len(sm["versions"])})
    reviewed = any(d.get("reviewed") for d in drafts if d.get("variant") == "main")
    if sm.get("episodes") and not reviewed and not sm.get("series"):     # seriál na disku: díly už jsou úlohy (dev.11)
        out.append({"code": "episodes"})
    if sm.get("suggest") and not tsel.get("bonus_of") and not reviewed:
        out.append({"code": "bonus_disc", "film": sm["suggest"]})
    return out


def _job_ident(j: dict) -> tuple:
    """Která úloha zdroje to je (P3): varianta + titul disku (klíč playlistu, jinak číslo titulu) + edice."""
    return ((j.get("variant") or "main"), str(j.get("key") or "") or "t%s" % (j.get("title") or ""), str(j.get("edition") or ""))


def source_state(status: str, marks: dict, drafts: list, prefill_err: str = "", tsel: dict = None, sent: list = None) -> dict:
    """Stav práce u zdroje. tsel = výběr titulů disku (prep_sources.titles_sel, 2.16.0-dev.5): zaškrtnutý titul
    čekající na sken = Načítá se, nic zaškrtnutého = Zkontrolovat (nevybrán žádný titul), víc verzí filmu a díly.
    sent = odeslané úlohy zdroje (2.16.0-dev.15, P3): „převedeno dříve“ jen u převodu, který k nim nepatří (dřívější
    převod téhož zdroje, fronta z HandBrake GUI); počty po úlohách pro souhrn „Ve frontě 3 · Připraveno 1 · Převedeno 1“."""
    marks = marks or {}
    tsel = tsel or {}
    sent = sent or []
    tsm = tsel.get("sum") or {}
    own = {int(x["job"]) for x in sent if x.get("job")}
    q_ids = list(dict.fromkeys([int(x["job"]) for x in sent if x["k"] in ("queued", "running")] +
                               [int(j) for j in (marks.get("q") or []) if int(j) not in own]))
    other_done = [int(j) for j in (marks.get("d") or []) if int(j) not in own]
    # převedeno dříve po úlohách (P3): převod téhož titulu a varianty (díl, bonus, verze), u hlavní úlohy i převod,
    # který k odeslaným úlohám zdroje nepatří (fronta z HandBrake GUI, starší převod před úklidem seznamu)
    own_done = {_job_ident(x) for x in sent if x["k"] == "done"}
    for d in drafts:
        d["done_before"] = _job_ident(d) in own_done or (bool(other_done) and (d.get("variant") or "main") == "main")
    st = {"k": "", "reasons": [], "manual": any(d.get("manual") for d in drafts), "done_at": marks.get("done_at"),
          "done_job": marks.get("done_job"), "done_name": marks.get("done_name") or "", "queued_ids": q_ids,
          "failed_ids": marks.get("f") or [], "done_before": False,
          "counts": {"queued": sum(1 for x in sent if x["k"] in ("queued", "running")),
                     "running": sum(1 for x in sent if x["k"] == "running"),
                     "done": sum(1 for x in sent if x["k"] == "done"),
                     "failed": sum(1 for x in sent if x["k"] == "failed"),
                     "ready": sum(1 for d in drafts if d.get("k") == "ready"),
                     "review": sum(1 for d in drafts if d.get("k") == "review")}}
    if status == "missing":
        st["k"] = "missing"
    elif status in ACTIVE_STATUSES:
        st["k"] = "loading"
    elif status in ("error", "cancelled"):
        st["k"] = "error"
    elif q_ids:
        st["k"] = "queued"
        st["done_before"] = bool(other_done) or any(d["done_before"] for d in drafts)
        st["drafts_left"] = len(drafts)            # rozpracované úlohy navíc (bonus zaškrtnutý později, verze) – poznámka
    elif drafts:
        tr = title_reasons(tsel, drafts)
        hard_t = [r for r in tr if r["code"] in HARD_REVIEW]
        st["k"] = "review" if hard_t or any(d["k"] == "review" for d in drafts) or tr else "ready"
        for r in tr:
            st["reasons"].append(r)
        for d in drafts:
            if d["k"] == "review":
                st["reasons"] += [r for r in d["reasons"] if r not in st["reasons"]]
        st["done_before"] = any(d["done_before"] for d in drafts)
        st["send"] = st["k"] == "ready" and all(d.get("send") for d in drafts)
    elif marks.get("done"):
        st["k"] = "done"
    elif tsm.get("pending"):
        st["k"] = "loading"                       # zaškrtnutý titul se načítá (sken HandBrake na pozadí)
        st["titles"] = True
    elif tsel.get("init") and int(tsm.get("on") or 0) == 0 and not prefill_err:
        st["k"] = "review"
        st["reasons"] = [{"code": "no_titles"}]
    elif prefill_err:
        st["k"] = "review"
        st["reasons"] = [{"code": "prefill_failed", "detail": prefill_err}]
    else:
        st["k"] = "loading"                       # připravuje se úloha (předvyplnění běží na pozadí)
        st["prefill"] = True
    return st


def titles_sel_of(r) -> dict:
    try:
        d = json.loads(getattr(r, "titles_sel", "") or "{}")
    except (ValueError, TypeError):
        d = {}
    return d if isinstance(d, dict) else {}


# Předvyplnění, které se nepovedlo (zdroj → kód chyby) – nastavuje job_editor; bez záznamu = zatím neproběhlo
PREFILL_ERRORS = {}
# Po skenu zaškrtnutého titulu (2.16.0-dev.5): hook(id zdroje) – job_editor sem dá spuštění předvyplnění
# (prep ho nemůže importovat)
ON_TITLES_SCANNED = None
# ISO, které HandBrake neotevře, přečetla jako disk vlastní čtečka (2.17.0-dev.8): hook(id zdroje) před stavem „ready“
ON_DISC_OPENED = None


def _drafts_by_source(db, sids=None) -> dict:
    q = db.query(models.PrepItem.id, models.PrepItem.source_id, models.PrepItem.title, models.PrepItem.preset_key,
                 models.PrepItem.notes, models.PrepItem.updated_at).filter(models.PrepItem.status == "draft")
    if sids is not None:
        q = q.filter(models.PrepItem.source_id.in_(list(sids)))
    out = {}
    for did, sid, title, pk, notes, upd in q.order_by(models.PrepItem.id).all():
        nt = _jdict(notes)
        out.setdefault(int(sid), []).append({"id": int(did), "title": title, "preset_key": pk or "", "notes": nt,
                                             "updated": upd.isoformat() + "Z" if upd else ""})
    def _order(d):                                # hlavní úloha první, díly seriálu podle čísla, odvozené verze za ní
        v = d["notes"].get("variant") or "main"
        ep = d["notes"].get("episode") or {}
        return (0 if v == "main" else 1 if v == "episode" else 2, int(ep.get("e") or 0) if v == "episode" else 0, d["id"])
    for lst in out.values():
        lst.sort(key=_order)
    return out


SENT_KIND = {"COMPLETED": "done", "ERROR": "failed", "IN_PROGRESS": "running", "STAGING": "running", "PREMUX": "running",
             "COPYING": "running", "WAITING": "queued", "PAUSED": "queued", "WAITING_DISK": "queued"}


def _sent_by_source(db, sids=None) -> dict:
    """Odeslané úlohy zdrojů (2.16.0-dev.15, P3–P5): záznamy prep_items se stavem queued a stav jejich úlohy ve Frontě /
    Dokončených. Strom zdroje tak ukáže i odeslané a převedené úlohy (díl, bonus, verze) se svým stavem a výsledkem.
    Zrušené a smazané nepřevedené úlohy se vynechají (titul dostane novou rozpracovanou úlohu jako dosud)."""
    q = db.query(models.PrepItem.id, models.PrepItem.source_id, models.PrepItem.title, models.PrepItem.preset_key,
                 models.PrepItem.notes, models.PrepItem.job_id).filter(models.PrepItem.status == "queued",
                                                                       models.PrepItem.job_id.isnot(None))
    if sids is not None:
        q = q.filter(models.PrepItem.source_id.in_(list(sids)))
    rows = q.order_by(models.PrepItem.id).all()
    jids = list({int(r[5]) for r in rows})
    jobs, done, trials = {}, {}, trial_ids(db)
    for i in range(0, len(jids), 500):
        part = jids[i:i + 500]
        for jid, st_, comp, dest, sp in db.query(models.Job.id, models.Job.status, models.Job.completed_at,
                                                 models.Job.dest_path, models.Job.source_path).filter(
                models.Job.id.in_(part)).all():
            jobs[int(jid)] = (st_, comp, dest, sp)
        for jid, at, name, key, pt in db.query(models.PrepDone.job_id, models.PrepDone.done_at, models.PrepDone.out_name,
                                               models.PrepDone.path_key, models.PrepDone.part).filter(models.PrepDone.job_id.in_(part)).all():
            done[int(jid)] = (at, name, key, pt == 2)
    # 2.16.0-dev.17: úloha patří zdroji jen se stejnou cestou zdroje – číslo zdroje po odebraném zdroji mohl dostat jiný
    # zdroj (do dev.16 se odeslané úlohy odebraného zdroje neodpojovaly a SQLite číslo použilo znovu)
    rels = {}
    sid_set = sorted({int(r[1]) for r in rows if r[1] is not None and int(r[1]) > 0})
    for i in range(0, len(sid_set), 500):
        for sid_, rel_ in db.query(models.PrepSource.id, models.PrepSource.rel_path).filter(
                models.PrepSource.id.in_(sid_set[i:i + 500])).all():
            rels[int(sid_)] = _path_parts(rel_)
    try:
        root = _path_parts(inputs_root())
    except Exception:
        root = []
    out = {}
    for did, sid, title, pk, notes, jid in rows:
        jid = int(jid)
        j = jobs.get(jid)
        if sid is None or int(sid) <= 0:
            continue                                  # odeslaná úloha odebraného zdroje (dev.17)
        jp = _path_parts(j[3]) if j and j[3] else (
            [x for x in str((done.get(jid) or ("", "", ""))[2] or "").split("/") if x] if jid in done else None)
        if jp and int(sid) in rels and not same_source(jp, rels[int(sid)], root):
            continue
        st_ = j[0] if j else ""
        if st_ == "COMPLETED" or (st_ in ("", "DELETED") and jid in done):
            k = "trial" if (jid in trials if st_ == "COMPLETED" else done[jid][3]) else "done"        # jen kousek filmu na zkoušku (2.20.0-dev.17)
        elif st_ in SENT_KIND:
            k = SENT_KIND[st_]
        else:
            continue                                  # zrušená nebo smazaná nepřevedená úloha
        nt = _jdict(notes)
        sm = nt.get("sum") or {}
        at = (j[1] if j and j[1] else (done.get(jid) or (None,))[0])
        out.setdefault(int(sid), []).append({
            "job": jid, "draft": int(did), "k": k, "status": st_ or "COMPLETED", "title": title,
            "variant": nt.get("variant") or "main", "key": nt.get("key") or "", "edition": nt.get("edition") or "",
            "extra": nt.get("extra") or None, "episode": nt.get("episode") or None, "preset_key": pk or "",
            "preset": sm.get("preset_name", ""), "out": sm.get("out", ""), "res": sm.get("res", ""), "dir": sm.get("dir", ""),
            "tracks": sm.get("tracks") or {"audio": [], "subs": []}, "lang": sm.get("lang", ""),
            "interlaced": sm.get("interlaced"), "deint": sm.get("deint"), "grain": nt.get("grain") or None, "preset_why": nt.get("default") or {},
            "no_lang": [r.get("lang") or "" for r in nt.get("review") or [] if isinstance(r, dict) and r.get("code") == "no_lang"],
            "done_at": at.isoformat() + "Z" if isinstance(at, datetime.datetime) else None})
    def _order(x):
        ep = x.get("episode") or {}
        return (0 if x["variant"] == "main" else 1 if x["variant"] == "episode" else 2,
                int(ep.get("e") or 0) if x["variant"] == "episode" else 0, x["draft"])
    for sid, lst in out.items():
        whole = {}                                    # po odeslání celého filmu už zkouška téhož titulu v seznamu nepřekáží
        for x in lst:
            if x["k"] != "trial":
                whole[_job_ident(x)] = max(x["job"], whole.get(_job_ident(x), 0))
        out[sid] = sorted((x for x in lst if x["k"] != "trial" or x["job"] > whole.get(_job_ident(x), 0)), key=_order)
    return out


def series_group_of(film: dict, tsum: dict = None):
    """Klíč série pro potvrzení u série (R4 / P7): (klíč seriálu, číslo série nebo None) – díl ze souboru podle názvu,
    seriál na disku podle nastavení seriálu u disku; jinak None."""
    ser = (tsum or {}).get("series") if tsum else None
    if ser and ser.get("show"):
        show, season = ser.get("show"), ser.get("season")
    elif film and film.get("show") and film.get("episode") is not None:
        show, season = film.get("show"), film.get("season")
    else:
        return None
    k = re.sub(r"[\W_]+", " ", str(show or "").lower()).strip()[:200]
    return (k, None if season is None else int(season)) if k else None


def series_ok_for(group) -> dict:
    """Potvrzení série uložené v Nastavení Manageru (prep_series_ok): {"all": bool, "langs": [..]} nebo {}."""
    if not group:
        return {}
    m = (getattr(mc.AppState, "prep_series_ok", {}) or {}).get(group[0]) or {}
    a = m.get("*") or {}
    b = m.get(str(group[1])) or {} if group[1] is not None else {}
    return {"all": bool(a.get("all") or b.get("all")), "langs": sorted(set((a.get("langs") or []) + (b.get("langs") or [])))}


def _no_lang_of(notes: dict) -> list:
    return [r.get("lang") or "" for r in (notes or {}).get("review") or [] if isinstance(r, dict) and r.get("code") == "no_lang"]


def series_context(entries) -> dict:
    """{id rozpracované úlohy: "ok" / "others"} pro díly sérií (R4, P7). entries = [(skupina série, [rozpracované úlohy
    jako slovníky {id, notes}], [odeslané úlohy {variant, no_lang}])] pro všechny zdroje seznamu – rozhoduje celá série
    (i díly už odeslané do fronty), ne jen vybrané zdroje.
    - díl, kterému chybí jazyk, který jiný díl téže série má → "others" (potvrzení série se na něj nevztahuje);
    - jinak, když je série potvrzená (preset série nebo „Potvrdit sérii“ pro ten jazyk) → "ok"."""
    groups = {}
    for e in entries:
        grp, drafts = e[0], e[1]
        sent = e[2] if len(e) > 2 else []
        if grp is None:
            continue
        g = groups.setdefault(grp, {"d": [], "miss": []})
        for d in drafts or []:
            nt = d.get("notes") or {}
            if (nt.get("variant") or "main") not in ("main", "episode"):
                continue
            g["d"].append(d)
            g["miss"].append(set(_no_lang_of(nt)))
        for x in sent or []:
            if (x.get("variant") or "main") in ("main", "episode"):
                g["miss"].append(set(x.get("no_lang") or []))
    out = {}
    for grp, g in groups.items():
        ok = series_ok_for(grp)
        n = len(g["miss"])
        for d in g["d"]:
            miss = _no_lang_of(d.get("notes") or {})
            if miss and n > 1 and any(sum(1 for m in g["miss"] if lg in m) < n for lg in miss):
                out[d["id"]] = "others"
            elif ok.get("all") or (miss and all(lg in ok.get("langs", []) for lg in miss)):
                out[d["id"]] = "ok"
    return out


def _row_view(r, index, live, drafts=None, sent=None, sctx=None) -> dict:
    info = _jdict(r.info)
    tm = _jdict(r.timings)
    marks = job_marks_for(r.rel_path, index, r.size_bytes)
    v = {"id": r.id, "rel": r.rel_path, "name": r.name, "kind": r.kind, "size": int(r.size_bytes or 0), "status": r.status,
         "detail": r.detail or "", "info": info, "timings": tm, "marks": marks,
         "added_at": r.added_at.isoformat() + "Z" if r.added_at else None,
         "missing_since": float(getattr(r, "missing_since", 0) or 0),
         "film": film_of(r.rel_path, r.name, r.kind)}
    sctx = sctx or {}
    els = film_elsewhere(v["film"], marks, index)
    import prep_grain
    dv = [draft_view(d, marks, sctx.get(d["id"], ""), None if marks.get("queued") else els,
                     r.status == "ready" and prep_grain.holds(r, d["notes"], d["preset_key"], int(d.get("title") or 1)), cut_of(info, d.get("title"))) for d in (drafts or [])]
    if dv:
        import job_editor as je                      # odhad velikosti výsledku (2.20.0-dev.1)
        for d, x in zip(drafts, dv):
            x["rec"] = je.recommended(r, d["notes"], d["preset_key"] or "")
            x["est"] = je.size_estimate((d["notes"].get("sum") or {}).get("ef"), v["size"] if r.kind == "file" else 0, r.name, resolve_rel(r.rel_path), r.rel_path, int(d.get("title") or 1))
    v["jobs"] = dv
    v["sent"] = list(sent or [])
    tsel = titles_sel_of(r)
    v["state"] = source_state(r.status, marks, dv, PREFILL_ERRORS.get(r.id, ""), tsel, v["sent"])
    if els:
        v["state"]["elsewhere"] = els
    tsm = tsel.get("sum") or {}
    if tsel.get("init"):                             # tituly disku (2.16.0-dev.5) – souhrn pro řádek tabulky
        v["tsum"] = {"n": int(tsm.get("n") or 0), "on": int(tsm.get("on") or 0), "extras_on": int(tsm.get("extras_on") or 0),
                     "versions": len(tsm.get("versions") or []), "episodes": bool(tsm.get("episodes")),
                     "pending": len(tsm.get("pending") or []), "bonus_of": tsel.get("bonus_of"),
                     "cuts_ok": bool(tsel.get("cuts_ok")), "series": tsm.get("series") or None}
    lv = live.get(r.id)
    if lv:
        v["live"] = lv
    return v


def _tsum_series(r) -> dict:
    """{"series": {...}} seriálu na disku ze souhrnu výběru titulů (pro skupinu série), jinak {}."""
    ser = ((titles_sel_of(r).get("sum") or {}).get("series")) or None
    return {"series": ser} if ser else {}


def series_ctx_all(db) -> dict:
    """Kontext série (series_context) pro všechny zdroje seznamu – Do fronty a detail rozhodují stejně jako tabulka."""
    rows = db.query(models.PrepSource).all()
    drafts = _drafts_by_source(db)
    sent = _sent_by_source(db)
    return series_context([(series_group_of(film_of(r.rel_path, r.name, r.kind), _tsum_series(r)), drafts.get(r.id),
                            sent.get(r.id)) for r in rows])


def list_sources(since: int = 0) -> dict:
    lv = ENGINE.live()
    if since and since == lv["ver"]:
        return {"ok": True, "ver": lv["ver"], "unchanged": True, "live": {str(k): v for k, v in lv["active"].items()},
                "engine": {k: lv[k] for k in ("read_q", "scan_q", "parallel", "running")}}
    index = job_source_index()
    db = SessionLocal()
    try:
        rows = db.query(models.PrepSource).order_by(models.PrepSource.sort_order, models.PrepSource.id).all()
        drafts = _drafts_by_source(db)
        sent = _sent_by_source(db)
        sctx = series_context([(series_group_of(film_of(r.rel_path, r.name, r.kind), _tsum_series(r)), drafts.get(r.id),
                                sent.get(r.id)) for r in rows])
        items = [_row_view(r, index, lv["active"], drafts.get(r.id), sent.get(r.id), sctx) for r in rows]
    finally:
        db.close()
    hbv = hb_version_nowait()
    return {"ok": True, "ver": lv["ver"], "items": items, "live": {str(k): v for k, v in lv["active"].items()},
            "engine": {k: lv[k] for k in ("read_q", "scan_q", "parallel", "running")},
            "hb_version": hbv, "cluster_hb_version": _cluster_hb_version(),
            # verze se teprve zjišťuje (první dotaz po startu, 2.17.0-dev.4) – web neukáže „Manager nemá HandBrakeCLI“
            "hb_pending": (not hbv) and _hb_version_bg.locked(),
            "inputs_ok": bool(mc.STORAGE.get("inputs").get("exists")),     # z hlídání na pozadí (2.17.0-dev.3)
            "limits": {"max_sources": MAX_SOURCES_TOTAL, "previews": HB_PREVIEWS, "min_duration": HB_MIN_DURATION},
            "clean": {"auto": bool(getattr(mc.AppState, "prep_auto_clean", True)),
                      "days": int(getattr(mc.AppState, "prep_auto_clean_days", 7) or 7)}}


def _inputs_available() -> bool:
    """Inputs jsou dostupné: složka existuje a není prázdná (prázdná složka bývá nepřipojený disk NASu)."""
    try:
        with os.scandir(inputs_root()) as it:
            return any(True for _ in it)
    except OSError:
        return False


def auto_clean(now: float = None) -> int:
    """Automatický úklid seznamu (Nastavení → Nové úlohy): převedené zdroje, které z Inputs zmizely před víc než N dny.
    Nikdy zdroje nepřevedené ani převedené, které v Inputs pořád jsou; když Inputs nejsou dostupné, nic."""
    if not bool(getattr(mc.AppState, "prep_auto_clean", True)):
        return 0
    if not _inputs_available():
        return 0
    days = int(getattr(mc.AppState, "prep_auto_clean_days", 7) or 7)
    cutoff = (now or time.time()) - days * 86400
    db = SessionLocal()
    try:
        rows = db.query(models.PrepSource.id, models.PrepSource.rel_path, models.PrepSource.missing_since, models.PrepSource.size_bytes).filter(
            models.PrepSource.status == "missing").all()
    finally:
        db.close()
    idx = job_source_index()
    ids = [sid for sid, rel, ms, size in rows if float(ms or 0) > 0 and float(ms) < cutoff and job_marks_for(rel, idx, size).get("done")]
    if not ids:
        return 0
    res = remove(ids, log=False)
    if res.get("count"):
        mc.append_manager_log(mc.T("prep_log_auto_removed", res["count"], days))
    return res.get("count", 0)


def source_detail(sid: int) -> dict:
    db = SessionLocal()
    try:
        r = db.query(models.PrepSource).filter(models.PrepSource.id == int(sid)).first()
        if r is None:
            return None
        view = _row_view(r, job_source_index(), ENGINE.live()["active"], _drafts_by_source(db, [r.id]).get(r.id),
                         _sent_by_source(db, [r.id]).get(r.id), series_ctx_all(db))
        key = r.cache_key or ""
    finally:
        db.close()
    data = cache_load(key) if key else None
    if data is None and view["status"] in ("scan_wait", "scanning"):
        with ENGINE.lock:
            data = (ENGINE._pending.get(view["id"]) or ENGINE._scan_data.get(view["id"]) or {}).get("data")
    st = (data or {}).get("structure") or {}
    # S6 (2.16.0-dev.16, AUD-3.10): během skenu do slovníků zapisuje skener – kopie najednou (dict() / list() proběhnou
    # bez přerušení) a pak se prochází kopie; dřív detail otevřený během skenu disku občas spadl s HTTP 500
    hbres = dict((data or {}).get("hb") or {})
    scanned = {k: hb_title_summary(t) for k, t in dict(hbres.get("titles") or {}).items()}
    titles = []
    for t in st.get("titles") or []:
        tv = {k: t[k] for k in ("hb", "mpls", "duration", "chapters", "items", "angles", "size") if k in t}
        tv["video"] = t.get("video")
        tv["audio"] = t.get("audio")
        tv["subs"] = t.get("subs")
        tv["clips"] = sorted({s[0] for s in t.get("segments") or []})[:50]
        tv["scanned"] = str(t.get("hb")) in scanned
        titles.append(tv)
    if not titles and scanned:                       # DVD a soubory: tituly ze skenu HandBrake
        for k, s in sorted(scanned.items(), key=lambda kv: int(kv[0])):
            titles.append({"hb": s["hb"], "mpls": s["mpls"], "duration": s["duration"], "chapters": s["chapters"],
                           "video": {"codec": s["codec"], "height": s["height"], "hdr": s["hdr"], "hdr_label": s.get("hdr_label", "")},
                           "audio": s["audio"], "subs": s["subs"], "scanned": True})
    view["detail_titles"] = titles[:2000]
    view["filtered"] = (st.get("filtered") or [])[:500]
    view["scanned"] = scanned
    view["probe"] = (data or {}).get("probe")
    view["runs"] = list(hbres.get("runs") or [])
    view["numbering"] = hbres.get("numbering") or st.get("numbering") or ""
    view["playlists_total"] = st.get("playlists_total", 0)
    return view


def _ids_or_all(ids, all_flag: bool):
    if all_flag:
        db = SessionLocal()
        try:
            return [r[0] for r in db.query(models.PrepSource.id).all()]
        finally:
            db.close()
    return [int(i) for i in (ids or []) if str(i).isdigit()]


def rescan(ids, all_flag: bool = False) -> dict:
    """Načíst znovu (bez mezipaměti): smaže záznam v mezipaměti a zařadí zdroje na začátek fronty."""
    ids = _ids_or_all(ids, all_flag)
    if not ids:
        return {"ok": True, "count": 0}
    ENGINE.cancel(ids)
    prev = set_tx_immediate(True)
    db = SessionLocal()
    try:
        rows = db.query(models.PrepSource).filter(models.PrepSource.id.in_(ids)).all()
        keys = [r.cache_key for r in rows if r.cache_key]
        _premux_forget(db, [r.rel_path for r in rows])
        db.commit()
    finally:
        db.close()
        set_tx_immediate(prev)
    for k in keys:
        _silent_remove(_cache_path(k))
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:            # zastavené zdroje dojedou (HandBrake se ukončí), pak zařadit
        with ENGINE.lock:
            busy = [i for i in ids if i in ENGINE.active]
        if not busy:
            break
        time.sleep(0.1)
    ENGINE._set_status(ids, "waiting", "", info="", timings="", cache_key="")
    with ENGINE.lock:
        for i in ids:
            ENGINE._pending.pop(i, None)
    ENGINE.enqueue(ids, front=True)
    return {"ok": True, "count": len(ids)}


def _detach_sources(db, ids) -> int:
    """Odebrané zdroje (2.16.0-dev.17): jejich odeslané úlohy a bonusové disky, které k nim patřily, si číslo zdroje
    nechají záporně – stejně jako dosud se pak chovají jako úloha / bonusový disk bez zdroje, ale číslo už nepatří
    žádnému jinému zdroji (dřív ho SQLite dalo dalšímu přidanému zdroji a ten ukázal cizí převody)."""
    ids = [int(i) for i in ids if int(i) > 0]
    if not ids:
        return 0
    n = 0
    for i in range(0, len(ids), 500):
        n += db.query(models.PrepItem).filter(models.PrepItem.source_id.in_(ids[i:i + 500])).update(
            {models.PrepItem.source_id: models.PrepItem.source_id * -1}, synchronize_session=False)
    gone = set(ids)
    for r in db.query(models.PrepSource).filter(models.PrepSource.titles_sel.like('%"bonus_of"%')).all():
        sel = _jdict(r.titles_sel)
        try:
            fid = int(sel.get("bonus_of") or 0)
        except (TypeError, ValueError):
            continue
        if fid in gone:
            sel["bonus_of"] = -fid                # bonusový disk filmu, který už v seznamu není (jako dosud)
            r.titles_sel = json.dumps(sel, ensure_ascii=False)
    return n


def repair_source_links() -> int:
    """Při startu (2.16.0-dev.17): odeslané úlohy, které k zdroji se svým číslem nepatří – zdroj odebraný (do dev.16 se
    neodpojovaly), nebo jeho číslo po odebrání dostal jiný zdroj: úloha vznikla dřív, než byl zdroj přidán, nebo cesta
    zdroje úlohy (Fronta / Dokončené, jinak záznam převedených) není cesta zdroje. Takové se odpojí (záporné číslo).
    Vrátí počet odpojených."""
    prev = set_tx_immediate(True)
    db = SessionLocal()
    bad = []
    try:
        srcs = {int(i): (rel, at) for i, rel, at in db.query(models.PrepSource.id, models.PrepSource.rel_path,
                                                               models.PrepSource.added_at).all()}
        items = db.query(models.PrepItem.id, models.PrepItem.source_id, models.PrepItem.job_id,
                         models.PrepItem.created_at).filter(models.PrepItem.status != "draft",
                                                            models.PrepItem.source_id > 0).all()
        jids = sorted({int(j) for _i, _s, j, _c in items if j})
        paths = {}
        for k in range(0, len(jids), 500):
            part = jids[k:k + 500]
            for jid, sp in db.query(models.Job.id, models.Job.source_path).filter(models.Job.id.in_(part)).all():
                if sp:
                    paths[int(jid)] = _path_parts(sp)
            for jid, key in db.query(models.PrepDone.job_id, models.PrepDone.path_key).filter(
                    models.PrepDone.job_id.in_(part)).all():
                if int(jid) not in paths and key:
                    paths[int(jid)] = [x for x in str(key).split("/") if x]
        try:
            root = _path_parts(inputs_root())
        except Exception:
            root = []
        for iid, sid, jid, cat in items:
            src = srcs.get(int(sid))
            if src is None:
                bad.append(int(iid))
                continue
            rel, added = src
            if cat is not None and added is not None and cat < added - datetime.timedelta(seconds=1):
                bad.append(int(iid))              # úloha je starší než zdroj – patřila dřívějšímu zdroji s tímto číslem
                continue
            jp = paths.get(int(jid or 0))
            if jp is not None and not same_source(jp, _path_parts(rel), root):
                bad.append(int(iid))
        for k in range(0, len(bad), 500):
            db.query(models.PrepItem).filter(models.PrepItem.id.in_(bad[k:k + 500])).update(
                {models.PrepItem.source_id: models.PrepItem.source_id * -1}, synchronize_session=False)
        db.commit()
    except Exception as e:
        db.rollback()
        mc.logger.warning(f"prep: source links: {e}")
        bad = []
    finally:
        db.close()
        set_tx_immediate(prev)
    if bad:
        mc.append_manager_log(mc.T("prep_log_links_fixed", len(bad)))
        ENGINE.bump()
    return len(bad)


def remove(ids, all_flag: bool = False, log: bool = True) -> dict:
    """Odebere zdroje ze seznamu (mezipaměť zůstává – znovu přidaný zdroj naskočí hned). Zdroj na disku se nemění.
    Rozpracované úlohy odebraných zdrojů zmizí s nimi (odeslané úlohy jsou ve Frontě / Dokončených)."""
    ids = _ids_or_all(ids, all_flag)
    if not ids:
        return {"ok": True, "count": 0}
    ENGINE.cancel(ids)
    prev = set_tx_immediate(True)
    db = SessionLocal()
    n = 0
    try:
        n = db.query(models.PrepSource).filter(models.PrepSource.id.in_(ids)).delete(synchronize_session=False)
        db.query(models.PrepItem).filter(models.PrepItem.source_id.in_(ids),
                                          models.PrepItem.status == "draft").delete(synchronize_session=False)
        _detach_sources(db, ids)
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()
        set_tx_immediate(prev)
    with ENGINE.lock:
        for i in ids:
            ENGINE._pending.pop(i, None)
    for i in ids:
        PREFILL_ERRORS.pop(i, None)
    ENGINE.bump()
    if n and log:
        mc.append_manager_log(mc.T("prep_log_removed", n))
    return {"ok": True, "count": n}


def cancel(ids, all_flag: bool = False) -> dict:
    n = ENGINE.cancel(None if all_flag else [int(i) for i in (ids or []) if str(i).isdigit()])
    if n:
        mc.append_manager_log(mc.T("prep_log_cancelled", n))
    return {"ok": True, "count": n}


def set_parallel(n) -> dict:
    try:
        v = max([x for x in svc.LOCAL_SLOTS if x <= int(n)] or [svc.LOCAL_SLOTS[0]])     # 1, 2 nebo 4
    except (TypeError, ValueError):
        v = svc.LOCAL_SLOTS[0]
    mc.AppState.prep_scan_parallel = v
    mc.save_manager_config()
    with ENGINE.lock:
        ENGINE.cond.notify_all()
    ENGINE.bump()
    return {"ok": True, "parallel": v}
