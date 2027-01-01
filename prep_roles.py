# ==============================================================================
# HB CLUSTER MANAGER - KOMENTÁŘ A ZVUKOVÝ POPIS PODLE ZVUKU (prep_roles.py, 2.20.0-dev.3)
# ==============================================================================
"""Příprava pozná komentář režiséra a zvukový popis pro nevidomé podle zvuku, ne jen podle názvu stopy (body 8.34, 8.35 a 8.52) – stopy
z Blu-ray názvy nemají.

Měření   servisní úloha „roles“ (workers/worker_core.svc_roles) na workeru, jinak Manager v samostatném procesu (frames_local.py): každá další
         stopa jazyka se na třech místech filmu porovná s jeho hlavní stopou. Vyjde-li to všude stejně a jasně, stačí to; jinak dalších pět míst
         a platí prostřední hodnoty. Zdroj se jen čte (u Blu-ray asi 0,5 GB, u UHD 1 GB).
Kdy      po načtení zdroje, když má film v některém jazyce, který pravidla stop nechávají, víc stop bez názvu. Jádra (DTS uvnitř DTS-HD MA,
         AC3 uvnitř TrueHD) se neporovnávají, je to tatáž stopa.
Hranice  jsou z jádra TrackForge (roles.py), ověřené na skutečných filmech: stejný mix ≥ 80 % shodných úseků, zvukový popis = shoda a k tomu
         řeč navíc, komentář = řeč navíc a málo shody.
Výsledek leží v mezipaměti skenu (data["roles"][titul]) a v úloze (SourceTitleInfo.HBC.AudioRole a HBC.rl u stop). Pravidlo stop „Komentáře“
         pak platí i pro ně: na konec jazyka, nebo vynechat. Stopa dostane název a worker jí do MKV zapíše příznak. Úlohu, na kterou uživatel
         sáhl, měření nezmění – jen u stopy řekne, co to je."""
import os
import statistics
import threading
import time

import disc_structure as ds
import manager_core as mc
import prep
import prep_frames
import prep_grain
import prep_rules as pr
import service_tasks as svc

VER = 2                                # stejná jako worker_core.ROLES_VER; 2 = stopy DVD v pořadí HandBrake (2.20.0-dev.16)
SECS = 40.0
FIRST, REST = (0.443, 0.214, 0.786), (0.1, 0.329, 0.557, 0.671, 0.9)      # místa filmu (podíl délky)
MIN_DUR = 300.0
PARALLEL = 2
MAX_TRACKS = 16
EVERY_S = 20.0
FOUND = ("commentary", "ad")

_lock = threading.RLock()
_ev = threading.Event()
_stop = threading.Event()
_state = {}                            # (zdroj, titul) → {"ck": otisk zdroje, "st": none / wait / worker / local / done / err, "w": worker, "f": podíl,
#                                        u chyby "at" kdy, "try" kolikátý pokus a "err"}
_slots = threading.Semaphore(PARALLEL)
_started = [False]
_seen_ver = [None]


def enabled() -> bool:
    """(HB_PREP_ROLES=0 = starší regresní testy)"""
    return os.environ.get("HB_PREP_ROLES") != "0" and bool(getattr(mc.AppState, "prep_roles", True))


def _ready(r, data: dict) -> bool:
    """Je výsledek porovnání titulu platný? Verze 1 neplatí jen u DVD, tam mohla stopy prohodit."""
    return isinstance(r, dict) and (r.get("v") == VER or r.get("v") == 1 and ((data or {}).get("structure") or {}).get("disc") != "dvd")


# ------------------------------------------------------------------------------ rozhodnutí
def classify(m: float, x: float) -> tuple:
    """Podíl shodných úseků a úseků s řečí navíc → (same / ad / commentary / other, je to jasné). Hranice TrackForge."""
    if m >= 0.80 and x < 0.04:
        return "same", m >= 0.88 and x < 0.02
    if x >= 0.04 and m >= 0.60:
        return "ad", x >= 0.08
    if x >= 0.04:
        return "commentary", x >= 0.08 and m < 0.45
    return "other", m < 0.5


def verdict(points: list) -> dict:
    """Místa z měření → {stopa: {"r": druh, "m", "x", "n": z kolika míst, "ok": na všech místech totéž a jasně}}; málo míst = chybí."""
    by = {}
    for p in points:
        for t, v in ((p or {}).get("r") or {}).items():
            if isinstance(v, dict) and isinstance(v.get("m"), (int, float)) and isinstance(v.get("x"), (int, float)):
                by.setdefault(str(t), []).append((float(v["m"]), float(v["x"])))
    out = {}
    for t, v in by.items():
        if len(v) < 3:
            continue
        m, x = (round(statistics.median(z[i] for z in v), 2) for i in (0, 1))
        r, _clear = classify(m, x)
        out[t] = {"r": r, "m": m, "x": x, "n": len(v), "ok": all(classify(*z) == (r, True) for z in v)}
    return out


# ------------------------------------------------------------------------------ co porovnat
def groups_of(data: dict, title: int, sti: dict, langs=None) -> tuple:
    """([[hlavní stopa, další…], …] pro worker, {číslo pro worker: číslo stopy ve skenu HandBrake}). Stopa pro worker = PID u Blu-ray, jinak
    pořadí zvukové stopy od nuly. langs = jazyky, které pravidla nechají (None = všechny)."""
    import job_editor as je
    src = [t for t in (sti or {}).get("AudioTracks") or [] if isinstance(t, dict)]
    if len(src) < 2:
        return [], {}
    core = je.audio_core_map(data, title, sti)
    key = {}                                           # pořadí ve skenu → číslo pro worker
    if ((data or {}).get("structure") or {}).get("disc") == "bd":
        t = je._struct_title(data, title)
        lst = ds.hb_audio_tracks((t or {}).get("audio") or [])
        if len(lst) != len(src):
            return [], {}
        key = {i: int(a.get("pid") or 0) for i, a in enumerate(lst) if not a.get("secondary")}
    else:
        key = {i: i for i in range(len(src))}
    by, back = {}, {}
    for i, a in enumerate(src):
        n = str(int(a.get("TrackNumber") or i + 1))
        if n in core or i not in key or pr.is_comment(a):
            continue
        lc = pr.lang_key(a.get("LanguageCode"))
        if lc == "und" or langs is not None and lc not in langs:             # bez jazyka to mohou být dva dabingy, ne film a komentář
            continue
        by.setdefault(lc, []).append((pr.audio_quality_key(a), i, key[i]))
        back[key[i]] = n
    out, left = [], MAX_TRACKS
    for v in by.values():
        ids = list(dict.fromkeys(k for _q, _i, k in sorted(v)))
        if len(ids) >= 2 and left >= 2:
            out.append(ids[:left])
            left -= len(out[-1])
    return out, back


def _langs_kept(items: list, sti: dict):
    """Jazyky zvuku, které v úlohách titulu zůstanou – ostatní nemá smysl číst. None = všechny."""
    import job_editor as je
    out = set()
    for _i, _sid, _t, _st, pk, _n in items:
        rules, on, _o, _a = je.rules_for(pk or je.DISPLAY_PRESET, je.get_preset(pk or je.DISPLAY_PRESET)[0], "")
        if not on:
            return None
        src = sti.get("AudioTracks") or []
        langs = set(pr._ordered_langs(rules, src))
        if not any(pr._lang_of(t) in langs for t in src):         # film v žádném z vybraných jazyků není: zůstane nejlepší stopa každého, který má
            return None
        out |= langs
    return out or None


def plan_pass() -> int:
    """Projde rozpracované úlohy: u titulu, který porovnaný není, zjistí, jestli je co porovnávat. Vrací, kolik filmů je v práci."""
    import job_builder as jb
    if not enabled():
        return 0
    rows, items = prep_grain._load()
    todo = {}
    for it in items:
        if it[3] == "draft" and (it[5].get("variant") or "main") in prep_grain.VARIANTS + ("extra",):
            todo.setdefault((it[1], it[2]), []).append(it)
    with _lock:
        for k in [k for k, x in _state.items() if k not in todo and x["st"] in ("none", "done", "err")]:
            _state.pop(k)
        fresh = [k for k in todo if k not in _state or (_state[k]["ck"] != prep_grain._ck(rows[k[0]]) and _state[k]["st"] in ("none", "done", "err"))
                 or _due(_state[k])]
        tries = {k: int(_state[k].get("try") or 1) for k in fresh if k in _state and _due(_state[k])}
    for k in fresh:
        if _stop.is_set():
            break
        row = rows[k[0]]
        data = prep.cache_load(row.cache_key or "") or {}
        ck, r = prep_grain._ck(row), (data.get("roles") or {}).get(str(k[1]))
        if _ready(r, data):
            with _lock:
                _state[k] = {"ck": ck, "st": "done" if r.get("t") else ("err" if r.get("err") else "none"), "w": "", "f": 1.0}
            if r.get("t"):
                _apply(k[0], k[1], r)
            continue
        tj = ((data.get("hb") or {}).get("titles") or {}).get(str(k[1]))
        if not isinstance(tj, dict):                  # titul se ještě načítá
            continue
        try:
            sti = jb.sti_from_scan(tj, "", row.name, row.name, 0)
            grp, back = groups_of(data, k[1], sti, _langs_kept(todo[k], sti))
        except Exception as e:
            mc.logger.error(f"prep roles {k}: {e}", exc_info=True)
            grp, back = [], {}
        with _lock:
            _state[k] = {"ck": ck, "st": "wait" if grp else "none", "w": "", "f": 0.0, "try": tries.get(k, 0) + 1}
        if grp:
            threading.Thread(target=_measure, args=(k, row, grp, back), name="prep-roles", daemon=True).start()
    if fresh:
        prep.ENGINE.bump()                             # seznam: co čeká s odesláním do fronty (holds) a kde se porovnává zvuk
    with _lock:
        return sum(1 for x in _state.values() if x["st"] in ("wait", "worker", "local"))


def _due(x: dict) -> bool:
    """Porovnání, které se nepovedlo kvůli výpadku (NAS, worker): už je čas zkusit ho znovu? Stejná pravidla jako u měření zrna."""
    return x["st"] == "err" and 0 < prep_grain.again_at(x) <= time.time()


def _measure(k, row, grp: list, back: dict):
    import job_editor as je
    out = {}
    try:
        with _slots:
            if _stop.is_set() or not enabled():
                return
            data = prep.cache_load(row.cache_key or "") or {}
            spec = prep_frames.spec_for_title(k[0], je.title_key_of(data, k[1]) or f"t{k[1]}")
            if spec.get("error"):
                spec = prep_frames.spec_for_title(k[0], f"t{k[1]}")
            if spec.get("error"):
                out = {} if spec["error"] == "not_ready" else {"v": VER, "err": str(spec["error"])[:40]}
                return
            if float(spec["dur"]) < MIN_DUR:
                out = {"v": VER, "none": 1}
                return
            pts, res, by = [], {}, ""
            n_src = len((((data.get("hb") or {}).get("titles") or {}).get(str(k[1])) or {}).get("AudioList") or [])
            for n, part in enumerate((FIRST, REST)):
                args = {"v": VER, "src_kind": spec["src_kind"], "positions": [round(float(spec["dur"]) * x, 2) for x in part], "secs": SECS, "groups": grp, "n": n_src,
                        "title": int(spec.get("title") or 0), "playlist": int(spec["playlist"] if spec.get("playlist") is not None else -1)}

                def _status(st, w):
                    with _lock:
                        if k in _state:
                            _state[k].update(st=st if st in ("worker", "local") else "wait", w=w or "")

                def _frac(x, n=n):
                    with _lock:
                        if k in _state:
                            _state[k]["f"] = max(_state[k]["f"], (3 + 5 * x) / 8.0 if n else x)
                res = svc.run("roles", k[0], spec["rel"], args, 4, "", should_stop=_stop.is_set, on_status=_status, on_frac=_frac,
                              local_fn=lambda a=args: prep_frames.run_local(a, spec["abs"], should_stop=_stop.is_set, kind="roles"))
                res = res if isinstance(res, dict) else {}
                if res.get("cancelled") or res.get("err") == "cancelled":
                    return
                by = str(res.get("by") or by)
                pts += [p for p in res.get("p") or [] if isinstance(p, dict)]
                v = verdict(pts)
                want = {str(t) for g in grp for t in g[1:]}
                if n or not pts or (set(v) == want and all(x["ok"] for x in v.values())):
                    break
            v = {back[int(t)]: {q: x[q] for q in ("r", "m", "x", "n")} for t, x in verdict(pts).items() if t.isdigit() and int(t) in back}
            out = {"v": VER, "t": v, "by": by[:80]} if v else {"v": VER, "err": str(res.get("err") or "silent")[:40]}
            hit = [f"{t} ({_track_label(data, k[1], t)})" for t, x in v.items() if x["r"] in FOUND]
            if hit:
                what = [mc.T("roles_log_" + r, ", ".join(f"{t} ({_track_label(data, k[1], t)})" for t, x in v.items() if x["r"] == r)) for r in FOUND if any(x["r"] == r for x in v.values())]
                mc.append_manager_log(mc.T("roles_log_found", spec.get("name") or spec["rel"], "; ".join(what)))
    except Exception as e:
        mc.logger.error(f"prep roles {k}: {e}", exc_info=True)
        out = {"v": VER, "err": "failed"}
    finally:
        try:
            if out and row.cache_key and out.get("err") not in prep_grain.TEMP_ERR:
                prep.cache_update(row.cache_key, lambda d: d.setdefault("roles", {}).__setitem__(str(k[1]), out))
            if out.get("t"):
                _apply(k[0], k[1], out)
        except Exception as e:
            mc.logger.error(f"prep roles {k}: {e}", exc_info=True)
        with _lock:
            if out:
                _state[k] = {"ck": prep_grain._ck(row), "st": "done" if out.get("t") else ("none" if out.get("none") else "err"), "w": "", "f": 1.0,
                             **({"err": out["err"], "at": time.time(), "try": (_state.get(k) or {}).get("try", 1)} if out.get("err") else {})}
            else:
                _state.pop(k, None)
        prep.ENGINE.bump()
        prep_grain.trigger()                           # úlohy, které na to čekají s odesláním do fronty


def _track_label(data: dict, title: int, n: str) -> str:
    """Stopa pro log: „eng AC3 2.0“."""
    t = next((x for x in (((data.get("hb") or {}).get("titles") or {}).get(str(title)) or {}).get("AudioList") or [] if str(x.get("TrackNumber")) == str(n)), {})
    ch, lfe = int(t.get("ChannelCount") or 0), int(t.get("LFECount") or 0)
    return " ".join(x for x in (str(t.get("LanguageCode") or "und"), prep._hb_audio_codec(t), f"{ch - lfe}.{lfe}" if ch else "") if x)


def found(data: dict, title: int) -> dict:
    """{číslo stopy: commentary / ad} pro stavbu úlohy."""
    r = ((data or {}).get("roles") or {}).get(str(int(title or 0)))
    return {str(t): x["r"] for t, x in (r.get("t") or {}).items() if isinstance(x, dict) and x.get("r") in FOUND} if _ready(r, data) and enabled() else {}


def _apply(sid: int, title: int, r: dict):
    """Výsledek do úloh titulu: nedotčené se sestaví znovu podle pravidel stop, u ostatních se stopy jen označí."""
    import job_editor as je
    roles = {str(t): x["r"] for t, x in (r.get("t") or {}).items() if x.get("r") in FOUND}
    if not roles:
        return
    again = je.roles_into_drafts(sid, title, roles)
    if again:
        with je.batch():
            for i in again:
                je.draft_rebuild(i, auto=True)
        prep.ENGINE.bump()


def holds(sid: int, title: int, n: dict) -> bool:
    """Má pravidlo „komentáře vynechat“ a zvuk se ještě porovnává (nebo se to teprve zjistí)? Odeslání do fronty počká, jako na změření zrna."""
    with _lock:
        x = _state.get((sid, title))
    if (x or {"st": "wait"})["st"] not in ("wait", "worker", "local") or not _started[0] or (n.get("variant") or "main") not in prep_grain.VARIANTS + ("extra",):
        return False
    return bool(enabled() and prep_grain._untouched(n) and pr.sanitize_track_rules(getattr(mc.AppState, "prep_track_rules", {}))["commentary"] == "drop")


def retry_failed(ids, all_flag: bool = False):
    """Načíst znovu: nepovedené porovnání zkusit znovu."""
    with _lock:
        for k in [k for k, x in _state.items() if x["st"] == "err" and (all_flag or k[0] in ids)]:
            _state.pop(k)
    _seen_ver[0] = None
    _ev.set()


def trigger():
    _seen_ver[0] = None
    _ev.set()


def live() -> dict:
    """Co se právě porovnává, pro web: {"zdroj:titul": {"st", "w", "f"}}."""
    with _lock:
        return {f"{sid}:{t}": {"st": x["st"], "w": x["w"], "f": round(x["f"], 2)} for (sid, t), x in _state.items() if x["st"] in ("wait", "worker", "local")}


# ------------------------------------------------------------------------------ vlákno
def _loop():
    _stop.wait(6.0)
    while not _stop.is_set():
        try:
            ver = prep.ENGINE.live()["ver"]
            with _lock:
                due = any(_due(x) for x in _state.values())
            if enabled() and (_seen_ver[0] != ver or due):
                _seen_ver[0] = ver
                plan_pass()
        except Exception as e:
            mc.logger.error(f"prep roles: {e}", exc_info=True)
        _ev.wait(EVERY_S)
        _ev.clear()


def start():
    if _started[0]:
        return
    _started[0] = True
    _stop.clear()
    threading.Thread(target=_loop, name="hb-prep-roles", daemon=True).start()


def stop():
    _stop.set()
    _ev.set()
