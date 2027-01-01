# ==============================================================================
# HB CLUSTER MANAGER - DOPORUČENÉ NASTAVENÍ WORKERU (worker_tune.py, 2.19.0-dev.6)
# ==============================================================================
"""Krátký test rychlosti workeru a nastavení, které z něj plyne (bod 8.25).

Test         servisní úloha „bench“ (workers/worker_core.svc_bench), asi dvě minuty: kolik snímků za sekundu převede jeden převod a kolik
             dva, na velkém procesoru i čtyři naráz. Worker při něm nepřevádí – nové úlohy mu Manager nedá (mc.worker_bench_busy) a test
             začne, až doběhnou ty rozdělané.
Návrh        recommend(): kolik převodů naráz se vyplatí a na kolik stačí paměť → sloty; 4K jen s dost pamětí a když by běžný film netrval
             déle než strop chytré fronty (24 h) → rozlišení. Od 2.20.0-dev.9 i sloty každé grafiky (gpu_rec).
AVX-512      x265 ho sám nezapne a je na procesoru, jestli pomůže: test porovná převod s ním a bez něj. Když je rychlejší aspoň o ASM_WORTH,
             posílá ho Manager workeru s každou úlohou H.265 z procesoru (mc.worker_asm → HBClusterHW.x265_asm). Obraz je bit po bitu stejný.
Nový worker  se po prvním přihlášení otestuje sám (Nastavení → Obecné → Otestovat nový worker) a návrh se hned použije, pokud uživatel
             mezitím nic nezměnil. U ostatních je návrh jen nabídka: co si uživatel nastavil, test nikdy nepřepíše (apply() volá tlačítko).
Odhady       rychlost z testu bere i rovnice odhadů (mc.worker_bench → eta_model): nový worker má odhad a místo v plánu hned.

Výsledek je ve WorkerPolicy.tune (JSON): {"v" verze ukázky, "ts", "hw" procesor a paměť, "pre" předvolba x265 (chybí = slow),
"fps" {"1", "2", "3", "4"}, "use" kolik jader vytíží jeden převod, "thr" vláken pro převody, "ext" 1 = měřilo se i s AVX-512 a grafikou, "asm" kolikrát je rychlejší AVX-512, "gpu" {výrobce: {"enc", "fps" {"1", "2", "3"}, "use"}},
"new" čeká na první test, "own" uživatel nastavuje ručně, "set" 1 = návrh nastavil Manager}."""
import json
import math
import os
import threading
import time

import manager_core as mc
import hb_encoders as hbe  # po manager_core – ten přidá složku workers do cesty
import models
import presets as ps
import service_tasks as svc
import smart_queue as sq

BENCH_VER = 1                          # stejná jako worker_core.BENCH_VER
FULL = 1.15                            # kolikrát rychleji než ukázka se převádí film v 1080p Digital přes celý obraz (předvolba slow, změřeno 12/2026)
FILM = 1.27                            # … a běžný film, který má nahoře a dole černé pruhy
# Předvolba, se kterou se měřilo (v alfě 2.20.0-dev.15 medium s RDOQ): kolikrát je proti slow rychlejší ukázka a kolikrát skutečný film
PRE_CLIP, PRE_FILM = {"medium": 2.2}, {"medium": 2.0}
PRE_NOW = str(ps.hbc_preset_entry("hbc:1080p Digital")["data"]["VideoPreset"])      # se kterou se filmy převádějí teď
K4 = 2.7                               # kolikrát déle trvá film ve 4K
FILM_FRAMES = 2 * 3600 * 24            # běžný film: 2 hodiny
WORTH = 1.10                           # další převody naráz se vyplatí, když dohromady udělají aspoň o desetinu víc
RAM_SYS, RAM_JOB, RAM_4K = 4.0, 2.5, 11.0      # GB: systém, jeden převod v 1080p, převod ve 4K i se systémem
GONE_S = 180.0                         # worker se tak dlouho neozval → test se zruší
NEW_HOLD_S, NEW_GPU_S = 30.0, 150.0    # jak dlouho nový worker počká s první úlohou, než se řekne o test; … a než si vyzkouší grafiku
ASM_WORTH = 1.02                       # AVX-512 se zapne, když je převod rychlejší aspoň o 2 % (méně se ztratí v nepřesnosti měření)
GPU_ENCODERS = (("h265", "10bit"), ("h265", ""), ("av1", ""), ("h264", ""))      # čím grafiku měřit: první, který jí jde
NEW_DEFAULTS = (4, "all")              # sloty a rozlišení, se kterými worker začíná

GPU_NAMES = {"nvidia": "NVIDIA", "intel": "Intel", "amd": "AMD"}

_lock = threading.Lock()
_jobs = {}                             # worker → {"auto", "state": wait / run, "frac", "since", "stop"}
_errors = {}                           # worker → proč se poslední test nedokončil
_first = {}                            # nový worker → kdy se poprvé zeptal na úlohu
_avx = {}                              # worker, jehož test umí i AVX-512 a grafiku → má jeho procesor AVX-512?


def auto_on() -> bool:
    """HB_TUNE_NEW=0 = nové workery netestovat, ať je v Nastavení cokoli."""
    return bool(mc.AppState.tune_new_workers) and os.environ.get("HB_TUNE_NEW", "1") != "0"


def load(pol) -> dict:
    try:
        d = json.loads(getattr(pol, "tune", "") or "{}")
        return d if isinstance(d, dict) else {}
    except ValueError:
        return {}


def _save(w: str, change) -> dict:
    """change(tune, pol) upraví uložený výsledek; vrací, co se uložilo. Worker, kterého mezitím někdo smazal, se tím nevrátí ({})."""
    with sq._tx(True) as db:
        pol = db.query(models.WorkerPolicy).filter(models.WorkerPolicy.worker_name == w).first()
        if pol is None:
            return {}
        d = load(pol)
        change(d, pol)
        pol.tune = json.dumps(d, sort_keys=True) if d else ""
        db.flush()
        mc.save_manager_config(db)
    remember(w, d)
    return d


def _num(v) -> float:
    try:
        f = float(v)
        return f if math.isfinite(f) else 0.0
    except (TypeError, ValueError):
        return 0.0


def remember(w: str, d: dict):
    """Rychlost pro odhady: {worker: (kolikrát rychlejší než základ rovnice – logaritmus, jak moc se převody naráz brzdí, nebo None)}
    a jestli worker převádí s AVX-512."""
    if _num(d.get("asm")) >= ASM_WORTH:
        mc.worker_asm[w] = "avx512"
    else:
        mc.worker_asm.pop(w, None)
    f1, f2 = (_num((d.get("fps") or {}).get(n)) / PRE_CLIP.get(d.get("pre"), 1.0) for n in "12")       # jako by se měřilo se slow
    if f1 > 0 and d.get("v") == BENCH_VER:
        # základ rovnice: 1080p Digital, předvolba slow = 0,45× délky filmu (24 snímků/s)
        mc.eta_note_bench(w, (math.log(FULL * f1 / (24 * 0.45)), min(1.0, max(0.0, 1.0 - math.log(f2 / f1) / math.log(2))) if f2 > 0 else None))
    else:
        mc.eta_note_bench(w, None)


def start():
    """Po startu Manageru: výsledky testů pro odhady."""
    try:
        with sq._tx() as db:
            for p in db.query(models.WorkerPolicy).all():
                remember(p.worker_name, load(p))
    except Exception as e:
        mc.logger.error(f"Worker tune: {e}")


def _hw(w: str) -> str:
    t = (mc.worker_display_info(w) or {}).get("telemetry") or {}
    g = t.get("diag") or {}
    ram = _num(t.get("ram_total_gb"))
    return f"{g.get('cpu_model') or ''}|{int(_num((g.get('cpu_topology') or {}).get('total_threads') or g.get('cpu_threads')))}|{round(ram / 4) * 4 if ram else 0}"


def _ram(w: str) -> float:
    return _num(((mc.worker_display_info(w) or {}).get("telemetry") or {}).get("ram_total_gb"))


def _gpu_pending(w: str) -> bool:
    """Zkouší si worker teprve grafiku? Test rychlosti na ni u nového workeru počká, ať ví, které kodéry fungují."""
    return str(mc._worker_gpu_probe(w).get("state") or "") in ("pending", "running", "waiting")


def gpu_encoders(w: str, pol) -> list:
    """Kterým kodérem změřit každou grafiku workeru, které uživatel nedal nula slotů."""
    have, out = mc.worker_verified_encoders(w), []
    for v in hbe.GPU_DEVICES:
        mine = sorted(e for e in have if hbe.encoder_device(e) == v)
        if mine and mc.worker_gpu_slots_map(pol).get(v, 0) > 0:
            out.append(next((e for c, b in GPU_ENCODERS for e in mine if c in e and (b in e if b else "10bit" not in e)), mine[0]))
    return out


# ------------------------------------------------------------------------------ návrh
def gpu_rec(gpu: dict) -> dict:
    """{výrobce: kolik převodů naráz se na grafice vyplatí}; grafika, která se nezměřila, tu není."""
    out = {}
    for v, d in (gpu or {}).items():
        f = {n: _num((d.get("fps") or {}).get(str(n))) for n in (1, 2, 3)} if isinstance(d, dict) else {}
        if f.get(1, 0) > 0:
            out[v] = 1 if f[2] < WORTH * f[1] else (3 if f[3] >= WORTH * f[2] else 2)
    return out


def film_fps(d: dict) -> float:
    """Kolik snímků za sekundu by běžný film v dnešním presetu 1080p Digital udělal sám na celém procesoru (i z testu s jinou předvolbou)."""
    return FILM * _num((d.get("fps") or {}).get("1")) * PRE_FILM.get(PRE_NOW, 1.0) / PRE_CLIP.get(d.get("pre"), 1.0)


def recommend(fps: dict, ram: float, limit_h: float = 24.0, smart: bool = False, film: float = 0.0) -> dict:
    """{"max_slots", "capability", "n" převodů v 1080p naráz, "h4" kolik hodin by trval běžný film ve 4K, "no4" proč 4K ne: ram / slow / ""}.
    smart = rozděluje chytrá fronta: 4K pak smí běžet samo i na dvou slotech; jinak na něj worker potřebuje čtyři. film = film_fps()."""
    f = {n: _num(fps.get(str(n))) for n in (1, 2, 3, 4)}
    n = 1
    for k in (2, 3, 4):
        if f[k] >= WORTH * f[n]:
            n = k
    while n > 1 and 0 < ram < RAM_SYS + RAM_JOB * n:
        n -= 1
    h4 = K4 * FILM_FRAMES / max(0.01, film or FILM * f[1]) / 3600.0
    no4 = "ram" if 0 < ram < RAM_4K else ("slow" if h4 > (limit_h or 1e9) else "")
    return {"max_slots": 2 * n if no4 or smart else max(4, 2 * n), "capability": "1080p" if no4 else "all", "n": n, "h4": round(h4, 1), "no4": no4}


def _rec(d: dict, w: str, pol=None):
    if not d.get("fps") or d.get("v") != BENCH_VER:
        return None
    rec = recommend(d["fps"], _ram(w), float(mc.AppState.smart_queue_4k_h or 0), mc.AppState.smart_queue == "on", film_fps(d))
    have = {hbe.encoder_device(e) for e in mc.worker_verified_encoders(w, (mc.worker_display_info(w) or {}).get("telemetry"))}      # i u vypnutého počítače
    slots = mc.worker_gpu_slots_map(pol)
    rec["gpu"] = {v: n for v, n in gpu_rec(d.get("gpu")).items() if slots.get(v, 0) > 0 and v in have}      # nula slotů = uživatel grafiku nechce
    return rec


def _matches(pol, rec: dict) -> bool:
    cap, slots = str(pol.capability or "all").lower(), mc.worker_gpu_slots_map(pol)
    return int(pol.max_slots or 0) == rec["max_slots"] and ("1080p" if cap in ("1080p", "sd", "720p") else "all") == rec["capability"] \
        and all(slots.get(v) == n for v, n in rec["gpu"].items())


def _set(pol, rec: dict):
    pol.max_slots, pol.capability, pol.allow_4k = rec["max_slots"], rec["capability"], rec["capability"] == "all"
    if rec["capability"] != "all":
        pol.prioritize_4k = False
    if rec["gpu"]:
        pol.gpu_slots_dev = json.dumps(dict(mc.parse_gpu_slots_dev(pol.gpu_slots_dev), **rec["gpu"]), sort_keys=True)


# ------------------------------------------------------------------------------ test
def wanted(w: str) -> bool:
    """Čeká nebo běží test – worker zatím nedostane nic nového."""
    return w in mc.worker_bench_busy


def note_poll(w: str, kinds, tune: dict, avx=None):
    """Dotaz workeru na servisní úlohy: nový worker, který test umí, se otestuje sám. tune = load(pol)."""
    if avx is not None:
        _avx[w] = str(avx) == "1"
    if tune.get("new") and "bench" in kinds and w not in _jobs and auto_on():
        if _gpu_pending(w) and time.time() - _first.setdefault(w, time.time()) < NEW_GPU_S:
            return
        request(w, auto=True)


def hold_new(w: str, version: str, pol) -> bool:
    """Nový worker se na úlohu často zeptá dřív než na servisní úlohy – chvíli počkat, ať první film nepředběhne test."""
    if not load(pol).get("new") or not auto_on() or not svc.version_has(version, "bench"):
        return False
    return time.time() - _first.setdefault(w, time.time()) < (NEW_GPU_S + NEW_HOLD_S if _gpu_pending(w) else NEW_HOLD_S)


def forget(w: str):
    """Smazaný worker."""
    j = _jobs.get(w)
    if j:
        j["stop"].set()
    _first.pop(w, None)
    _errors.pop(w, None)
    _avx.pop(w, None)
    mc.worker_asm.pop(w, None)
    mc.eta_note_bench(w, None)


def request(w: str, auto: bool = False) -> bool:
    with _lock:
        if w in _jobs:
            return False
        _errors.pop(w, None)
        j = _jobs[w] = {"auto": auto, "state": "wait", "frac": 0.0, "since": time.time(), "stop": threading.Event()}
        mc.worker_bench_busy.add(w)
    mc.append_manager_log(mc.T("tune_log_new" if auto else "tune_log_start", w))
    threading.Thread(target=_run, args=(w, j), name="hb-worker-tune", daemon=True).start()
    return True


def cancel(w: str, own: bool = False) -> bool:
    """Zrušit test; own = uživatel si nový worker nastaví sám (už se neotestuje)."""
    j = _jobs.get(w)
    if j:
        j["stop"].set()
    if own or (j and j["auto"]):
        _save(w, lambda d, _pol: (d.pop("new", None), d.update(own=1)))
    return bool(j)


def _cpu_enc() -> list:
    """[předvolba, RF, možnosti x265] presetu 1080p Digital – test má převádět tak, jak se bude převádět doopravdy."""
    d = ps.hbc_preset_entry("hbc:1080p Digital")["data"]
    return [str(d["VideoPreset"]), float(d["VideoQualitySlider"]), str(d.get("VideoOptionExtra") or "")]


def _run(w: str, j: dict):
    def stop():
        return j["stop"].is_set() or time.time() - mc.worker_seen_ts(w) > GONE_S or bool(mc.worker_left_info(w))

    def status(state, _worker):
        j["state"] = "run" if state == "worker" else "wait"

    res = {}
    try:
        with sq._tx() as db:
            encs = gpu_encoders(w, db.query(models.WorkerPolicy).filter(models.WorkerPolicy.worker_name == w).first())
        res = svc.run_on(w, "bench", {"v": BENCH_VER, "secs": float(os.environ.get("HB_TUNE_SECS") or 25), "enc": _cpu_enc(), "asm": 1, "gpu": encs, "lp": bool(mc.AppState.qsv_low_power)},
                         stop, status, lambda x: j.update(frac=x))
    except Exception as e:
        res = {"err": f"{type(e).__name__}: {e}"[:200]}
    try:
        _finish(w, j, res if isinstance(res, dict) else {})
    except Exception as e:
        mc.logger.error(f"Worker tune {w}: {e}", exc_info=True)
    finally:                                               # až s uloženým výsledkem – dřív mohl worker dostat film podle starého nastavení, nebo druhý test
        with _lock:
            _jobs.pop(w, None)
            mc.worker_bench_busy.discard(w)


def _finish(w: str, j: dict, res: dict):
    if res.get("cancelled") or res.get("err") == "cancelled" or j["stop"].is_set():       # zrušený nebo smazaný worker, i když výsledek zrovna došel
        if not j["stop"].is_set():                         # worker mezitím odešel; nový se otestuje, až se vrátí
            _errors[w] = "gone"
        mc.append_manager_log(mc.T("tune_log_cancel", w))
        return
    f1 = _num((res.get("fps") or {}).get("1"))
    if not res.get("ok") or f1 <= 0:
        _errors[w] = str(res.get("err") or "failed")[:60]
        mc.append_manager_log(mc.T("tune_log_failed", w, str(res.get("detail") or res.get("err") or "?")[:200]))
        if j["auto"]:
            _save(w, lambda d, _pol: d.pop("new", None))    # nezkoušet dokola při každém dotazu
        return
    note = {}

    def keep(d, pol):
        d.update(v=BENCH_VER, ts=int(time.time()), hw=_hw(w), fps={k: round(_num(v), 2) for k, v in res["fps"].items() if k in ("1", "2", "3", "4")},
                 use=round(_num(res.get("use")), 1), thr=int(_num(res.get("threads"))))
        for k in ("new", "set", "asm", "gpu", "ext", "pre"):
            d.pop(k, None)
        if res.get("pre") in PRE_CLIP:
            d["pre"] = res["pre"]
        if w in _avx:
            d["ext"] = 1                                           # test, který umí i AVX-512 a grafiku
        if _num(res.get("asm")) > 0:
            d["asm"] = round(_num(res["asm"]), 3)
        gpu = {v: {"enc": str(x.get("enc") or ""), "fps": {k: round(_num(y), 1) for k, y in x["fps"].items() if k in ("1", "2", "3")}, "use": round(_num(x.get("use")), 1)}
               for v, x in (res.get("gpu") or {}).items() if v in hbe.GPU_DEVICES and isinstance(x, dict) and isinstance(x.get("fps"), dict) and _num(x["fps"].get("1")) > 0}
        if gpu:
            d["gpu"] = gpu
        rec = _rec(d, w, pol)
        note.update(rec, same=_matches(pol, rec))
        if j["auto"] and not d.get("own") and (int(pol.max_slots or 0), str(pol.capability or "all")) == NEW_DEFAULTS:
            own = mc.parse_gpu_slots_dev(pol.gpu_slots_dev)        # sloty grafiky, které uživatel mezitím zadal, nechat
            _set(pol, dict(rec, gpu={v: n for v, n in rec["gpu"].items() if v not in own}))
            d["set"] = 1
            note["set"] = True

    d = _save(w, keep)
    if not d:
        return
    dec = lambda x: f"{x:.1f}".replace(".", "," if mc.AppState.ui_lang == "cs" else ".")  # noqa: E731
    mc.append_manager_log(mc.T("tune_log_done", w, dec(film_fps(d)),
                               mc.T("tune_log_set" if note.get("set") else ("tune_log_same" if note["same"] else "tune_log_offer"),
                                    note["max_slots"], mc.T("wrk_res_all" if note["capability"] == "all" else "wrk_res_1080p"))))
    if d.get("asm"):
        mc.append_manager_log(mc.T("tune_log_asm_on" if d["asm"] >= ASM_WORTH else "tune_log_asm_off", w, dec(abs(100 * (d["asm"] - 1)))))
    for v, x in (d.get("gpu") or {}).items():
        mc.append_manager_log(mc.T("tune_log_gpu", w, GPU_NAMES.get(v, v), " / ".join(str(round(_num(y))) for _, y in sorted(x["fps"].items())), note["gpu"].get(v, 1)))
    for v, x in (res.get("gpu") or {}).items():
        if isinstance(x, dict) and x.get("err"):
            mc.append_manager_log(mc.T("tune_log_gpu_failed", w, GPU_NAMES.get(v, v), str(x.get("detail") or x["err"])[:200]))


def apply(w: str) -> bool:
    """Tlačítko Použít doporučené."""
    ok = []

    def do(d, pol):
        rec = _rec(d, w, pol)
        if rec:
            _set(pol, rec)
            d["set"] = 1
            d.pop("own", None)
            ok.append(rec)

    _save(w, do)
    if ok:
        mc.append_manager_log(mc.T("tune_log_applied", w, ok[0]["max_slots"], mc.T("wrk_res_all" if ok[0]["capability"] == "all" else "wrk_res_1080p")))
    return bool(ok)


# ------------------------------------------------------------------------------ pohled pro web
def view(w: str, pol, online: bool) -> dict:
    """Pro kartu workeru: st = none / wait / run / done, can = worker test umí, rec = návrh, same = je tak nastavený."""
    d, j = load(pol), _jobs.get(w)
    out = {"st": "none", "can": bool(online and svc.worker_can(w, "bench")), "err": _errors.get(w, "")}
    rec = _rec(d, w, pol) if pol is not None else None
    if rec:
        f = {k: _num(v) for k, v in d["fps"].items()}
        out.update(st="done", ts=int(_num(d.get("ts"))), fps=round(film_fps(d), 1), gain=round(100 * (f["2"] / f["1"] - 1)) if f.get("2") else None,
                   gain3=round(100 * (f["3"] / f["1"] - 1)) if f.get("3") else None, gain4=round(100 * (f["4"] / f["1"] - 1)) if f.get("4") else None, rec=rec, same=_matches(pol, rec), set=bool(d.get("set")),
                   hw=bool(online and d.get("hw") and _hw(w) != d["hw"] and not _hw(w).startswith("|")),
                   asm=round(100 * (_num(d["asm"]) - 1), 1) if d.get("asm") else None, asm_on=w in mc.worker_asm,
                   # výsledek ze staršího testu, který AVX-512 nebo grafiku neměřil
                   more=bool(online and w in _avx and not d.get("ext") and (_avx[w] or gpu_encoders(w, pol))),
                   gpu=[{"v": v, "fps": x["fps"], "n": rec["gpu"][v]} for v, x in (d.get("gpu") or {}).items() if v in rec["gpu"]])
    if j:
        out.update(st=j["state"], frac=round(j["frac"], 2), auto=j["auto"])
    return out
