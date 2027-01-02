# ==============================================================================
# HB CLUSTER MANAGER - CHYTRÁ FRONTA (smart_queue.py, 2.19.0)
# ==============================================================================
"""Chytrá fronta v Manageru (2.19.0-dev.3): skládá vstupy pro plánovač (scheduler.py), drží poslední plán a podle něj vydává úlohy.

Stavy (AppState.smart_queue): off = rozděluje se po staru (kdo se zeptá dřív), plan = totéž, ale web ukáže i plán, on = podle plánu.
Vlákno _loop počítá plán po každé změně (touch – hlídá ji _watch nad databází a _workers_print nad workery) a jinak jednou za
REFRESH_S, aby seděly časy běžících převodů. Dotaz workeru na plán nikdy nečeká: pick() vydá, co má poslední plán na řadě.

Pojistky   plán chybí, spadl nebo je starší než MAX_AGE_S → rozděluje se po staru; pevná pravidla (mc.worker_job_rule, sloty, příjem,
           úložiště) kontroluje /api/jobs/next v okamžiku dotazu znovu a co odmítne, plán příště tomu workeru nedá (_refused)
Hotovo do  úloha s termínem (Job.due_at, 2.20.0-dev.4) jde na řadu tak, aby byla včas; když by to jinak nestihla, nic nového se vedle ní
           nespustí (_tight). Co se nestihne ani tak, je v logu a na kartě úlohy
Navazování další úlohu podle plánu dostane worker už ke konci převodu, který mu běží (2.20.0-dev.21, flow_soon): zdroj si zkopíruje nebo složí
           hned a s převodem počká, až ten předchozí skončí (start_after, hlídá to worker sám). Ukládání hotového filmu místo nedrží
Hned teď   úloha jde na worker, kde bude hotová nejdřív; jakmile tam začne převádět, ostatní převody se pozastaví (Job.frozen_for)
           a po ní pokračují (_apply_now)
Porovnání  jednou denně přehraje posledních 7 dní po staru i podle plánu se skutečnými časy převodů (compare)
Rada       kdyby pracoval i worker, který spí, je vypnutý nebo má vypnutý příjem, o kolik dřív by byla fronta hotová (_advise, 2.19.0-dev.4)

Časy jsou v sekundách od epochy, plánovač dostává hodiny od _T0."""
import datetime
import json
import math
import threading
import time
from contextlib import contextmanager

from sqlalchemy import event, inspect, or_
from sqlalchemy.orm import defer

import models
import manager_core as mc
import hb_encoders as hbe
import scheduler as sch
from database import SessionLocal, set_tx_immediate

OLD = object()                  # pick(): plán není, rozdělit po staru
TICK_S = 5.0
REFRESH_S = 60.0                # jak často se srovnají časy, i když se nic nezměnilo
SOON_S = 3.0                    # otevřená nabídka Zařazení ve frontě: srovnat časy hned, jen mladší plán až za TICK_S
MAX_AGE_S = 900.0               # starší plán neplatí
WAIT_PLAN_S = 8.0               # po změně fronty se na nový plán počká nejvýš takhle dlouho (worker se zeptá za 5 s znovu)
START_HOLD_S = 30.0             # po startu Manageru počkat, než se ozvou workery – první z nich by jinak dostal začátek celé fronty
UPDATE_S = 90.0                 # aktualizace workeru
REFUSED_S = 600.0
ASK_S = 150.0                   # worker, který se tak dlouho nezeptal na úlohu, se do plánu nepočítá
WATCHED_S = 90.0                # web se na stav neptal déle → bez zapnuté chytré fronty se nic nepočítá
NOW_RAM_GB = {4: 8.0, 2: 4.0, 1: 2.0}      # volná paměť pro další převod vedle pozastavených (podle slotů úlohy)
COMPARE_DAYS, COMPARE_EVERY_S, COMPARE_MIN = 7, 86400, 5
ADVICE_EVERY_S = 120.0          # jak často přepočítat radu
ADVICE_MIN_S, ADVICE_SHARE = 3600.0, 0.10      # radit, jen když to ušetří aspoň hodinu a desetinu zbývající doby
ADVICE_JOBS, ADVICE_DAYS = 3, 45               # worker se počítá, když už něco převedl (jinak se neví, jak je rychlý) a nedávno
START_LAG_S = 180.0             # než se počítač probudí a vezme první úlohu
FLOW_WORKER = "2.20.0-dev.21"   # odkdy worker umí připravenou úlohu podržet (start_after)
FLOW_MIN_S = 20.0               # kratší příprava zdroje za to nestojí
FLOW_EARLY, FLOW_EARLY_S = 1.3, 60.0           # o kolik dřív, než podle odhadu trvá příprava (na převod si worker stejně počká)
FLOW_SPARE_GB = 10.0            # kolik musí na disku workeru zbýt
SELF_WAKE_S = 2400.0            # uspaný Windows worker se po 30 minutách sám probudí; když se neozval ani za 40, nebudí se
_T0 = time.time()
_H = 3600.0

_lock = threading.Lock()
_wake = threading.Event()
_planner = sch.Planner()
_plan = None                    # poslední plán (viz _compute); nikdy se nemění, jen vyměňuje
_dirty = 0.0                    # od kdy čeká změna, kterou plán ještě nezná (0 = žádná)
_counting = 0.0                 # totéž pro změnu, se kterou se plán právě počítá (2.19.0-dev.7)
_soon = False                   # přepočítat při nejbližší příležitosti, i když se fronta nezměnila
_refused = {}                   # (úloha, worker) → do kdy ji plán tomu workeru nedá
_asked = {}                     # worker → kdy se naposledy zeptal na úlohu
_watched = 0.0                  # kdy se web naposledy ptal na stav
_advice = {"ts": 0.0, "list": []}
_now_busy = True                # běží úloha s „Hned teď“ nebo je kvůli ní něco pozastavené → hlídat každých TICK_S (a po startu se podívat)
_print = None
_errors = {}
_told_late = {}                 # úloha → termín, o kterém už je v logu, že se nestihne
_after = {}                     # úloha připravovaná dopředu → na co worker s převodem počká (start_after)
_compare_busy = threading.Lock()


def mode() -> str:
    return mc.AppState.smart_queue


def _h(ts: float) -> float:
    return (ts - _T0) / _H


@contextmanager
def _tx(write: bool = False):
    prev = set_tx_immediate(write)
    db = SessionLocal(expire_on_commit=False)
    try:
        yield db
        if write:
            db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()
        set_tx_immediate(prev)


# ------------------------------------------------------------------------------ kdy počítat znovu
_JOB_FIELDS = ("status", "worker_name", "priority", "is_paused", "run_when", "pin_mode", "pin_workers", "frozen_for", "no_premux", "error_code",
               "attempt_count", "src_size_bytes", "video_duration_sec", "range_duration_sec", "eta_feat", "video_encoder", "video_preset", "video_rf",
               "res_out", "hb_min", "hbc_plan", "due_at")


def touch():
    """Fronta nebo workery se změnily – přepočítat plán."""
    global _dirty
    with _lock:
        _dirty = _dirty or time.time()
    _wake.set()


@event.listens_for(SessionLocal, "after_flush")
def _watch_flush(session, _ctx):
    if session.info.get("sq"):
        return
    for o in list(session.new) + list(session.deleted):
        if isinstance(o, (models.Job, models.WorkerPolicy)):
            session.info["sq"] = True
            return
    for o in session.dirty:
        if isinstance(o, models.WorkerPolicy) or (isinstance(o, models.Job) and any(inspect(o).attrs[f].history.has_changes() for f in _JOB_FIELDS)):
            session.info["sq"] = True
            return


def _watch_bulk(ctx):
    m = getattr(ctx, "mapper", None)
    if m is None or m.class_ in (models.Job, models.WorkerPolicy):
        ctx.session.info["sq"] = True


event.listen(SessionLocal, "after_bulk_update", _watch_bulk)
event.listen(SessionLocal, "after_bulk_delete", _watch_bulk)


@event.listens_for(SessionLocal, "after_commit")
def _watch_commit(session):
    if session.info.pop("sq", None):
        touch()


@event.listens_for(SessionLocal, "after_rollback")
def _watch_rollback(session):
    session.info.pop("sq", None)


def _workers_print() -> tuple:
    """Co o workerech rozhoduje a není v databázi. Když se to změní, plán se přepočítá."""
    now, out = time.time(), []
    for w in sorted(mc.active_workers):
        seen = mc.worker_seen_ts(w)
        if not seen or now - seen > 45:
            continue
        out.append((w, mc.worker_storage_unavailable(w, now), mc.worker_waits_for_tools(w), mc.worker_cooldown_left(w) > 0, _waits_update(w),
                    round(mc._eta_threads_share(w), 1), tuple(sorted(e for e in mc.worker_verified_encoders(w) if mc.worker_gpu_block_left(w, e) <= 0)),
                    mc.worker_no_dv(w), mc.worker_hb_version(w), now - _asked.get(w, _T0) > ASK_S, flow_on(w)))
    a = mc.AppState
    return (tuple(out), tuple(sorted(mc.worker_bench_busy)), a.smart_queue, a.smart_queue_4k_h, a.maintenance_mode, a.smart_premux, a.default_staging_mode, a.continue_encoding_on_disk_full,
            mc.eta_model_ver, (mc._eta_fit[0] or (0,))[0], bool(mc._inputs_watch["told"]))       # nové měření a pak i nově naučená rovnice


def _loop():
    global _print, _soon
    while True:
        _wake.wait(TICK_S)
        if _wake.is_set():
            _wake.clear()
            time.sleep(0.3)                                    # víc změn těsně za sebou = jeden plán
        try:
            now, pr = time.time(), _workers_print()
            if pr != _print:
                _print = pr
                _advice["ts"] = min(_advice["ts"], now - ADVICE_EVERY_S + 10)      # rada se přepočítá hned po novém plánu
                touch()
                _wake.clear()
            watched = now - _watched < WATCHED_S or mode() == "on"
            if watched and (_dirty or _soon or _plan is None or now - _plan["ts"] > REFRESH_S):
                _soon = False
                _refresh(now)
            if _now_busy or (_plan and _plan["now"]):
                _apply_now()
            if now - _watched < WATCHED_S and now - _advice["ts"] > ADVICE_EVERY_S and mode() != "off":
                _advise(now)
            if mode() != "off":
                _compare_when_due(now)
        except Exception as e:
            _note_error(e)


def note_frozen():
    """Vrátila se úloha, která stojí kvůli Hned teď – hlídat, kdy ji pustit."""
    global _now_busy
    _now_busy = True
    _wake.set()


def _stale() -> float:
    """Od kdy plán nezná poslední změnu fronty (čeká na výpočet, nebo se právě počítá); 0 = zná všechno."""
    return _dirty or _counting


def _note_error(e: Exception):
    """Chyba plánovače do logu jen jednou za hodinu (stejná)."""
    k, now = f"{type(e).__name__}: {e}"[:200], time.time()
    if now - _errors.get(k, 0) > 3600:
        _errors[k] = now
        mc.logger.error(f"Smart queue: {k}", exc_info=True)
        if mode() == "on":
            mc.append_manager_log(mc.T("sq_log_failed", k))


def start():
    threading.Thread(target=_loop, name="hb-smart-queue", daemon=True).start()


# ------------------------------------------------------------------------------ vstupy plánovače
def _waits_update(w: str) -> bool:
    """Dodělá, co má, a pak se aktualizuje nebo krátce otestuje (worker_tune.py) – do té doby nic nového nedostane."""
    return w in mc.worker_bench_busy or mc.worker_waits_for_update({"version": mc.worker_versions.get(w), "telemetry": mc.worker_telemetry.get(w)})


def _out_of_play(w: str, pol, now: float, held: int, forced: bool) -> bool:
    """Nedostane worker teď žádnou úlohu (stejné podmínky jako /api/jobs/next)? forced = příjem je vypnutý všude, plán ho nebere v úvahu."""
    if not forced and (mc.AppState.maintenance_mode or (pol is not None and not pol.is_enabled)):
        return True
    if mc.worker_storage_unavailable(w, now) or mc.worker_waits_for_tools(w) or (mc._inputs_watch["told"] and mc.worker_reads_via_manager(w)):
        return True
    if held:
        free = float(((mc.worker_telemetry.get(w) or {}).get("diag") or {}).get("temp_free_gb") or 0.0)
        if not mc.AppState.continue_encoding_on_disk_full or not (pol is None or pol.use_local_temp) or free < 25.0:
            return True
    return now - _asked.get(w, _T0) > ASK_S and not _waits_update(w)


def _left(j, parts: tuple, r: float) -> tuple:
    """Kolik běžící úloze zbývá: (příprava, převod, kdyby běžela sama, dokončení) v s. r = rychlost, kterou teď jede (souběh)."""
    before, enc, after = parts[:3]
    p, eta = max(0.0, min(100.0, float(j.progress or 0.0))) / 100.0, float(j.eta_sec or 0)
    if j.status in ("STAGING", "PREMUX"):
        return (eta if eta > 0 else max(5.0, before * (1 - p)), enc, after)
    if j.status == "COPYING":
        return (0.0, 0.0, eta if eta > 0 else max(5.0, after * (1 - p)))
    if p <= 0 and float(j.fps_current or 0) <= 0:
        return (before, enc, after)                            # právě přidělená
    step = mc.job_hb_tasks.get(j.id)
    if step and step.get("n") and step.get("of") and step["n"] < step["of"]:
        return (0.0, enc + eta * r, after)                     # hledání titulků, analýza… – vlastní převod teprve přijde
    guess = enc * (1 - p)
    if eta <= 0:
        return (0.0, guess, after)
    k = min(1.0, p / 0.05)                                     # na začátku převodu odhad HandBrake skáče
    return (0.0, k * eta * r + (1 - k) * guess, after)


def _tight(j, a: float, e: float, b: float, n: int, beta: float, now: float) -> bool:
    """Běžící úloha s termínem, kterou by další převod vedle (n naráz) o termín připravil? Hodiny. O kolik se převody zpomalí, se bere
    radši hůř, než jak se zatím ví: co se vedle jednou spustí, už se nezastaví."""
    if not j.due_at or n < 2:
        return False
    left = _h(j.due_at) - _h(now)
    return a + e * n ** min(1.0, beta + 0.2) + b > left - sch.due_spare(left)


def _encoding(j) -> bool:
    return j.status == "IN_PROGRESS" and not j.is_paused and (float(j.fps_current or 0) > 0 or 0 < float(j.progress or 0) < 100)


def _turn(x, run, size, cap: int, r: float) -> float:
    """Za jak dlouho (h) přijde řada na úlohu připravenou dopředu: až převody vedle ní uvolní dost slotů. run = [[úloha, před, převod, po]]."""
    busy = sorted((y[1] + y[2] / r, size(y[0])) for y in run if y is not x and y[0].status != "COPYING" and not _waits(y[0]))
    used, t = sum(s for _, s in busy) + size(x[0]), 0.0
    for e, s in busy:
        if used <= cap:
            break
        used, t = used - s, e
    return t


def _waits(j) -> bool:
    """Úloha připravovaná dopředu, které převod ještě nezačal."""
    return j.id in _after or bool(mc.job_turn.get(j.id))


def _disc_bytes(j, pol) -> int:
    """Kolik dat worker zkopíruje u titulu z disku, když ho neskládá Pre-Muxem: celý disk (0 = nekopíruje se, nebo se ještě neví)."""
    if not mc.is_job_disc_or_iso(j) or not mc.job_source_phases(j, pol)[0] or not j.source_path:
        return 0
    return mc.disc_bytes_cached(j.source_path)


def _cap_4k(lanes: dict, ids, limit_h: float) -> set:
    """Strop pro 4K (2.19.0-dev.6, AppState.smart_queue_4k_h): film nedostane stroj, na kterém by podle odhadu trval déle než limit_h, když ho
    jiný zvládne rychleji. Když se do stropu nevejde nikde, zůstane mu jen nejrychlejší stroj. Vrací úlohy, kterým nějaký stroj ubyl.
    Po staru strop neplatí – původní odhady si pruh nechá v est_old."""
    cut = set()
    for i in ids if limit_h > 0 else ():
        t = {l: sum(L["est"][i]) for l, L in lanes.items() if i in L["est"]}
        if len(t) < 2 or max(t.values()) <= limit_h:
            continue
        keep = {l for l, h in t.items() if h <= limit_h} or {min(t, key=lambda l: (t[l], l))}
        for l in t:
            if l not in keep:
                lanes[l].setdefault("est_old", dict(lanes[l]["est"]))
                lanes[l]["est"].pop(i)
                cut.add(i)
    return cut


def _inputs(db, now: float, forced: bool = False, extra: str = "") -> dict:
    """Pruhy a úlohy pro plánovač (scheduler.Planner.plan) i pro přehrání po staru. extra = worker, který teď nepracuje, ale počítat,
    jako by za START_LAG_S začal (rada v Plánu)."""
    q = db.query(models.Job).options(defer(models.Job.hb_json_payload))
    waiting = (q.filter(models.Job.status == "WAITING")
               .order_by(models.Job.priority.asc(), models.Job.created_at.asc(), models.Job.id.asc()).all())
    cut = mc.source_held()                                     # zdroj není celý: neplánuje se, dokud nebude (2.20.0-dev.7)
    waiting = [j for j in waiting if j.id not in cut]
    running, held = {}, {}
    for j in q.filter(models.Job.status.in_(mc.ACTIVE_JOB_STATUSES)).all():
        if not j.worker_name:
            continue
        if j.status == "WAITING_DISK":
            held[j.worker_name] = held.get(j.worker_name, 0) + 1
        else:
            running.setdefault(j.worker_name, []).append(j)
    for i in set(_after) - {j.id for v in running.values() for j in v}:
        _after.pop(i, None)
    pols = {p.worker_name: p for p in db.query(models.WorkerPolicy).all()}
    dev = {j.id: mc.job_gpu_device(j) or "cpu" for j in waiting}
    wt = {j.id: mc.get_job_weight(j) if dev[j.id] == "cpu" else 1 for j in waiting}
    facts = {j.id: mc.eta_job_facts(j) for j in waiting}
    out = {"lanes": {}, "first4k": set(), "parts": {}, "run_end": 0.0, "second": {}, "blocked": set(), "alone": set(), "online": set(), "tight": set(),
           "jobs": [{"id": j.id, "order": n, "arr": _h(_ts(j.created_at, now)), "wt": wt[j.id], "prio": int(j.run_when or 0), "due": _h(j.due_at) if j.due_at else None,
                     "set": (lambda s: f"s:{s}" if s else None)(facts[j.id].get("series"))} for n, j in enumerate(waiting)]}
    for w in sorted(set(mc.active_workers) | set(running) | ({extra} if extra else set())):
        pol, mine_w = pols.get(w), running.get(w, [])
        seen = mc.worker_seen_ts(w)
        online = bool(seen) and now - seen <= 45 or w == extra
        slots = mc.clamp_num(getattr(pol, "max_slots", None), 1, 16, mc.default_slots_for_worker(pol), as_int=True)
        caps = {"cpu": slots}
        enc = {hbe.encoder_device(e) for e in mc.worker_verified_encoders(w)}
        caps.update({d: n for d, n in mc.worker_gpu_slots_map(pol).items() if n > 0 and d in enc})
        rule, plain, lanes_w, ends = mc.worker_job_rule(w, pol, now, smart=True), mc.worker_job_rule(w, pol, now, smart=False), {}, [now]
        for d in sorted(set(caps) | {mc.job_gpu_device(j) or "cpu" for j in mine_w}, key=lambda d: (d != "cpu", d)):
            cap, beta = caps.get(d, 1), mc.eta_overlap(w, d)
            mine = [j for j in mine_w if (mc.job_gpu_device(j) or "cpu") == d]
            size = lambda j: min(mc.get_job_weight(j), cap) if d == "cpu" else 1  # noqa: E731,B023
            stopped = [j for j in mine if j.is_paused and not (j.frozen_for or 0) > 0]          # pozastavil uživatel – drží místo a neví se, dokdy
            if stopped:                                        # a s ním stojí i to, co na něj čeká
                stopped += [j for j in mine if j not in stopped and _waits(j)]
            live = [j for j in mine if j not in stopped]
            r = max(1, sum(1 for j in live if _encoding(j))) ** -beta
            run = []
            for j in live:
                a, e, b = _left(j, mc.eta_job_parts(j, w, pol, src_bytes=_disc_bytes(j, pol)), r)
                run.append([j, a / _H, e / _H, b / _H])
            for x in run:
                if _waits(x[0]):
                    x[1] = max(x[1], _turn(x, run, size, cap, r))
            flow = flow_on(w)
            head = next((x for x in run if (x[0].run_when or 0) == 2 and not x[0].is_paused), None)
            if head:                                           # Hned teď: ostatní počkají, až dokončí převod
                for x in run:
                    if x is not head and not (x[0].frozen_for or 0) < 0:
                        x[1] += head[2]
            tight = {j.id for j, a, e, b in run if _tight(j, a, e, b, -(-cap // size(j)), beta, now)}      # i menší úloha do zbylých slotů ho zpomalí
            out["tight"] |= tight
            lane = {"cap": cap - sum(size(j) for j in stopped), "beta": beta, "est": {}, "flow": flow,
                    "run": [(a, e, max(b, 1e-6), 0, None) if flow and j.status == "COPYING" else
                            (a, e, max(b, 1e-6), size(j), -1 if (j.run_when or 0) > 0 or j.id in tight else None) for j, a, e, b in run]}
            ends.append(_T0 + _H * sch.lane_end(_h(now), lane))
            if head:
                out["alone"].add((w, d))
            if d in caps and lane["cap"] > 0:
                lanes_w[d] = (lane, cap)
        out["run_end"] = max(out["run_end"], max(ends))
        if online:
            out["online"].add(w)
        if not online or w != extra and _out_of_play(w, pol, now, held.get(w, 0), forced):
            continue
        wait_s = START_LAG_S if w == extra else max(ends) - now + UPDATE_S if _waits_update(w) else float(mc.worker_cooldown_left(w))
        for d, (lane, cap) in lanes_w.items():
            if wait_s > 0:                                     # do té doby nezačne nic nového
                lane["run"].append((wait_s / _H, 0.0, 0.0, cap, -1))
                out["blocked"].add((w, d))
            fits, lane["old"] = {}, {j.id for j in waiting if dev[j.id] == d and not plain(j)}
            for j in waiting:
                if dev[j.id] != d or (wt[j.id] > lane["cap"] and not (wt[j.id] > cap == lane["cap"])) or rule(j):
                    continue
                if _refused.get((j.id, w), 0) > now:           # přidělování ji tomuhle workeru odmítlo: 10 minut s ním nepočítat, ani když je sám
                    continue
                parts = mc.eta_job_parts(j, w, pol, facts[j.id], _disc_bytes(j, pol))
                out["parts"][j.id, w] = parts
                est = tuple(x / _H for x in parts[:3])
                if mc.job_avoids_worker(j, w, now):
                    out["second"].setdefault(j.id, []).append(((w, d), est))      # jen když ji nevezme nikdo jiný
                else:
                    fits[j.id] = est
            lane["est"] = fits
            out["lanes"][w, d] = lane
            if d == "cpu" and pol is not None and pol.prioritize_4k and slots >= 4 and mc.worker_allows_4k(pol) \
                    and str(pol.capability or "all").lower() not in ("1080p", "sd", "720p"):
                out["first4k"].add((w, d))
    for i, v in out["second"].items():
        if not any(i in L["est"] for L in out["lanes"].values()):
            for l, est in v:
                out["lanes"][l]["est"][i] = est
    out["cut"] = _cap_4k(out["lanes"], [j.id for j in waiting if dev[j.id] == "cpu" and wt[j.id] >= 4], float(mc.AppState.smart_queue_4k_h or 0))
    if not out["lanes"] and waiting and not forced:
        return _inputs(db, now, True)
    return out


def _ts(d, default: float) -> float:
    return d.replace(tzinfo=datetime.timezone.utc).timestamp() if d else default


def _now_lane(I: dict, i, wt: int):
    """Kam s úlohou Hned teď: pruh, kde bude hotová nejdřív, když ostatní převody počkají. None = nikam (nic vhodného, málo paměti)."""
    best = None
    for l, L in I["lanes"].items():
        if i not in L["est"] or l in I["blocked"] or l in I["alone"] or not _ram_ok(l[0], wt if l[1] == "cpu" else 1, bool(L["run"])):
            continue
        t = sum(L["est"][i])
        if best is None or t < best[0]:
            best = (t, l)
    return best and best[1]


def _ram_ok(w: str, wt: int, busy: bool) -> bool:
    t = mc.worker_telemetry.get(w) or {}
    total, used = float(t.get("ram_total_gb") or 0), float(t.get("ram_used_gb") or 0)
    return not busy or total <= 0 or total - used >= NOW_RAM_GB.get(wt, 4.0)


def _solve(I: dict, planner, now: float, old: dict) -> dict:
    """Plán pro složené vstupy: {"seq", "place" {id: (worker, zařízení, začátek, konec)}, "now" {id: pruh}, "end_new" konec
    všeho i s běžícími úlohami}. Vstupy zůstanou beze změny.
    old = předpověď po staru (_old_way): později než podle ní celá fronta neskončí."""
    lanes = {l: dict(L, run=list(L["run"]), est=dict(L["est"])) for l, L in I["lanes"].items()}
    I2, first, place, jobs = dict(I, lanes=lanes, alone=set(I["alone"])), {}, {}, []
    for j in I["jobs"]:
        if j["prio"] == 2:
            l = _now_lane(I2, j["id"], j["wt"])
            if l:
                a, e, b = lanes[l]["est"][j["id"]]
                # převody, které běží, během přípravy zdroje jedou dál a potom počkají, než tahle úloha dokončí převod
                lanes[l]["run"] = [(x[0] + e, *x[1:]) for x in lanes[l]["run"]] + [(a, e, b, min(j["wt"], lanes[l]["cap"]), -1)]
                I2["alone"].add(l)
                first[j["id"]] = l
                place[j["id"]] = (*l, now, now + (a + e + b) * _H)
                for L in lanes.values():
                    L["est"].pop(j["id"], None)
                continue
        jobs.append(dict(j, prio=1 if j["prio"] > 0 else j["prio"]))
    seq, begin, end = planner.plan(_h(now), lanes, jobs, old, follow=mode() == "on")
    for l, q in seq.items():
        for i in q:
            place[i] = (*l, _T0 + begin[i] * _H, _T0 + end[i] * _H)
    return {"seq": {l: [i for i, x in first.items() if x == l] + list(seq.get(l, ())) for l in lanes}, "place": place, "now": first, "end_new": _T0 + planner.last * _H,
            "tight": I["tight"] | planner.alone}


def _refresh(now: float):
    """Nový plán a předpověď po staru. Změna, která přijde během počítání, zůstane označená."""
    global _plan, _dirty, _counting
    with _lock:
        since, _dirty = _dirty, 0.0
        _counting = since
    try:
        _plan = _compute(now)
    except Exception:
        with _lock:
            _dirty = _dirty or since
        old = _plan
        _plan = {"ts": now, "err": True, "smart": False, "seq": {}, "place": {}, "now": {}, "why": {}, "tight": set(), "old": (old or {}).get("old", {}), "parts": (old or {}).get("parts", {}),
                 "online": set(), "idle": [], "end_old": 0.0, "end_new": 0.0, "gain": 0.0, "n": 0, "jobs": 0}
        raise
    finally:
        _counting = 0.0


def _compute(now: float) -> dict:
    global _now_busy
    with _tx() as db:
        I = _inputs(db, now)
        _now_busy = bool(I["alone"]) or db.query(models.Job.id).filter(models.Job.frozen_for > 0).first() is not None
    for k in [k for k, v in _refused.items() if v < now]:
        _refused.pop(k, None)
    raw = _old_way(I, now)
    old = _places(raw)
    P = {"ts": now, "err": False, "smart": mode() != "off", "old": old, "parts": I["parts"], "seq": {}, "place": {}, "now": {}, "why": {}, "tight": set(), "idle": [], "gain": 0.0, "n": 0,
         "end_old": max(I["run_end"], _T0 + raw.end * _H), "end_new": 0.0, "online": I["online"], "jobs": len(I["jobs"]), "wt": {j["id"]: j["wt"] for j in I["jobs"]}}
    if not P["smart"]:
        return P
    P.update(_solve(I, _planner, now, raw))
    P["end_new"] = max(I["run_end"], P["end_new"])
    both = [old[i][3] - x[3] for i, x in P["place"].items() if i in old]
    P["n"], P["gain"] = len(both), sum(both) / len(both) if both else 0.0
    for i, (why, l, t) in _planner.reasons().items():
        P["why"][i] = (why, l[0], round(_T0 + t * _H) if t else 0)
    for i in I["cut"]:                                         # čeká na rychlejší stroj kvůli stropu pro 4K
        if i in P["place"] and P["why"].get(i, ("",))[0] in ("", "only", "long", "wait"):
            P["why"][i] = ("cap", str(mc.AppState.smart_queue_4k_h), 0)
    P["why"].update({i: ("now", l[0], 0) for i, l in P["now"].items()})
    if mode() == "on":
        _tell_late(P, {j["id"] for j in I["jobs"] if j["due"] is not None})
    P["idle"] = sorted({l[0] for l, L in I["lanes"].items() if l[1] == "cpu" and not L["run"] and L["est"] and not P["seq"].get(l)})
    return P


def _tell_late(P: dict, with_due: set):
    """Do logu jednou za termín: úloha ho podle plánu nestihne, a o kolik."""
    for i in [i for i in _told_late if i not in with_due]:
        _told_late.pop(i)
    late = {i: y[2] for i, y in P["why"].items() if y[0] == "late" and P["place"][i][3] - y[2] > 300 and _told_late.get(i) != y[2]}
    if not late:
        return
    with _tx() as db:
        names = dict(db.query(models.Job.id, models.Job.original_filename).filter(models.Job.id.in_(list(late))).all())
    for i, due in sorted(late.items()):
        _told_late[i] = due
        m = round((P["place"][i][3] - due) / 60)
        mc.append_manager_log(mc.T("sq_log_late", i, names.get(i) or "?", f"{m // 60} h {m % 60:02d} min" if m >= 60 else f"{m} min"))


def _old_way(I: dict, now: float) -> dict:
    """{úloha: (pruh, začátek, konec)} v hodinách plánovače, když se rozděluje po staru."""
    return sch.old_way(_h(now), I["lanes"], I["jobs"], I["first4k"])


def _places(raw: dict) -> dict:
    """Totéž jako {úloha: (worker, zařízení, začátek, konec)} v sekundách od epochy."""
    return {i: (*l, _T0 + a * _H, _T0 + b * _H) for i, (l, a, b) in raw.items()}


# ------------------------------------------------------------------------------ rada v Plánu
def _resting(w: str, pol, now: float) -> dict:
    """Proč worker teď nepracuje, i když by mohl: {"why": sleep / shutdown / quit / logoff / stop / offline / intake, "self": sám se ozve}.
    Prázdné = pracuje, nebo má vypnutý příjem a k tomu je pryč (to si uživatel vypnul schválně)."""
    seen, left = mc.worker_seen_ts(w), mc.worker_left_info(w)
    if seen and now - seen <= 45:
        return {} if pol is None or pol.is_enabled else {"why": "intake", "self": False}
    if pol is not None and not pol.is_enabled or left.get("reason") == "uninstall" or (seen and now - seen < 300):
        return {}                                              # výpadek do 5 minut: restart nebo aktualizace, za chvíli je zpátky
    ws = mc.get_worker_windows_settings_view(w) if left.get("reason") == "sleep" else {}
    return {"why": left.get("reason") or "offline", "self": bool(ws.get("wake_check")) and ws.get("sleep_prevention_mode") == "encoding"
            and ws["caps"].get("wake_timers") == "enabled" and now - left["ts"] < SELF_WAKE_S}


def _advise(now: float):
    """O kolik dřív by byla fronta hotová, kdyby pracoval i worker, který teď nepracuje (každý zvlášť, nejvýš tři nejlepší); more =
    kolik filmů čeká jen na něj, due = kolik termínů Hotovo do by se s ním stihlo navíc (2.20.0-dev.4)."""
    out, smart = [], valid(now)

    def run(db, extra=""):
        I = _inputs(db, now, extra=extra)
        old = _old_way(I, now)
        R = _solve(I, _planner.copy(), now, old) if smart else {"place": old, "end_new": _T0 + old.end * _H}
        late = sum(1 for j in I["jobs"] if j["due"] is not None and j["id"] in R["place"] and R["place"][j["id"]][3] > _T0 + j["due"] * _H + 60) if smart else 0
        return max(I["run_end"], R["end_new"]), len(R["place"]), late

    if not mc.AppState.maintenance_mode and _plan and not _plan["err"] and _plan["jobs"]:
        with _tx() as db:
            J, S, base = models.Job, models.EncodeSample, None
            pols = {p.worker_name: p for p in db.query(models.WorkerPolicy).all()}
            since = datetime.datetime.utcfromtimestamp(now - ADVICE_DAYS * 86400)
            for w in sorted(set(pols) | set(mc.active_workers)):
                rest = _resting(w, pols.get(w), now)
                if not rest or db.query(S.id).filter(S.worker_name == w).limit(ADVICE_JOBS).count() < ADVICE_JOBS \
                        or not db.query(J.id).filter(J.worker_name == w, J.status == "COMPLETED", J.completed_at >= since).first():
                    continue
                base = base or run(db)
                end, n, late = run(db, w)
                gain, more, due = base[0] - end, n - base[1], base[2] - late
                if more > 0 or due > 0 or gain >= max(ADVICE_MIN_S, ADVICE_SHARE * (base[0] - now)):
                    out.append({"w": w, "gain": round(gain), "end": round(end), "more": max(0, more), "due": max(0, due), **rest})
    _advice.update(ts=now, list=sorted(out, key=lambda a: (-a["more"], -a["due"], -a["gain"]))[:3])


# ------------------------------------------------------------------------------ přidělování
def valid(now: float = None) -> bool:
    """Rozděluje se podle plánu (zapnuto a plán je čerstvý)?"""
    now = now or time.time()
    return mode() == "on" and _plan is not None and _plan["smart"] and now - _plan["ts"] <= MAX_AGE_S


def note_ask(w: str):
    if time.time() - _asked.get(w, 0) > ASK_S:
        _wake.set()
    _asked[w] = time.time()


def has_now(w: str) -> bool:
    """Má worker podle plánu dostat úlohu Hned teď, i když nemá volné sloty?"""
    return valid() and any(l[0] == w for l in _plan["now"].values())


def pick(w: str, known: set, can: dict, running: list, used: int, slots: int, gpu_free: set, now: float):
    """Úloha, kterou má plán pro worker na řadě a která se teď vejde. None = teď nic, OLD = plán není, rozdělit po staru.
    known = čísla čekajících úloh, can = {id: úloha} ty, které worker smí; running = jeho běžící úlohy."""
    if mode() != "on":
        return OLD
    if now - _T0 < START_HOLD_S:
        return None
    if not valid(now):
        return OLD
    if _stale() and now - _stale() < WAIT_PLAN_S:
        return None
    P = _plan
    if w not in P["online"]:                                   # worker se právě vrátil, plán s ním ještě nepočítá
        touch()
        return None
    for l, q in sorted(P["seq"].items(), key=lambda x: x[0][1] == "cpu"):
        if l[0] != w:
            continue
        busy = any(((j.run_when or 0) > 0 or j.id in P["tight"]) and not j.is_paused for j in running if (mc.job_gpu_device(j) or "cpu") == l[1])
        for i in q:
            j = can.get(i)
            if j is None:
                if i in known and _refused.get((i, w), 0) <= now:      # pevné pravidlo ji tady nepustí a plán o tom nevěděl
                    _refused[i, w] = now + REFUSED_S
                    touch()
                continue
            if i in P["now"]:
                return j
            if busy:
                break
            if l[1] != "cpu":
                if l[1] in gpu_free:
                    return j
            elif used == 0 or used + min(mc.get_job_weight(j), slots) <= slots:
                return j
            break
    return None


# ------------------------------------------------------------------------------ navazování: další úloha dřív, než se uvolní místo (2.20.0-dev.21)
def flow_on(w: str) -> bool:
    """Umí worker další úlohu připravit během konce té předchozí a s převodem počkat? Jen s chytrou frontou."""
    return bool(mc.AppState.smart_queue_flow) and mode() != "off" and mc._version_tuple(str(mc.worker_versions.get(w) or "0")) >= mc._version_tuple(FLOW_WORKER)


def flow_soon(w: str, pol, running: list, slots: int, gpu_slots: dict, now: float) -> dict:
    """Úlohy, které má worker podle plánu dostat, i když nemá volné místo: {úloha: start_after pro worker, None = může převádět hned (místo drží
    jen ukládání hotového filmu)}. running = jeho běžící úlohy. Kontroluje jen plán a časy, pravidla a místo na disku až /api/jobs/next."""
    P, out = _plan, {}
    if mode() != "on" or not running or not flow_on(w) or not valid(now) or w not in P["online"] or has_now(w):
        return out
    for l, q in P["seq"].items():
        cap = (slots if l[1] == "cpu" else int(gpu_slots.get(l[1], 0))) if l[0] == w and q else 0
        mine = [j for j in running if (mc.job_gpu_device(j) or "cpu") == l[1]] if cap > 0 else []
        busy = [j for j in mine if j.status != "COPYING"]
        if not mine or any(_waits(j) or j.is_paused or (j.run_when or 0) > 0 or j.id in P["tight"] for j in busy):
            continue
        size = lambda j: min(mc.get_job_weight(j), cap) if l[1] == "cpu" else 1  # noqa: E731,B023
        need, used = min(P["wt"].get(q[0], 1), cap), sum(size(j) for j in busy)
        if used + need <= cap:
            if len(busy) < len(mine):
                out[q[0]] = None
            continue
        before = P["parts"].get((q[0], w), (0.0,))[0]
        if before < FLOW_MIN_S:
            continue
        r = max(1, sum(1 for j in busy if _encoding(j))) ** -mc.eta_overlap(w, l[1])
        left = []
        for j in busy:
            a, e, _b = _left(j, mc.eta_job_parts(j, w, pol, src_bytes=_disc_bytes(j, pol)), r)
            left.append((a + e / r, size(j)))
        t = 0.0
        for e, s in sorted(left):
            used, t = used - s, e
            if used + need <= cap:
                break
        if t <= before * FLOW_EARLY + FLOW_EARLY_S:
            out[q[0]] = {"jobs": {str(j.id): size(j) for j in busy}, "slots": cap, "need": need}
    return out


def flow_room(w: str, pol, j, running: list) -> bool:
    """Vejde se další úloha na disk workeru vedle toho, co na něm ještě přibude? Hotový film se na konci může skládat znovu, počítá se dvakrát.
    Když worker volné místo nehlásí, ne."""
    free = float(((mc.worker_telemetry.get(w) or {}).get("diag") or {}).get("temp_free_gb") or 0.0)
    local, need = pol is None or bool(pol.use_local_temp), FLOW_SPARE_GB * 1024 ** 3
    for x in [*running, j]:
        if x is not j and x.status == "COPYING":
            continue
        stage, premux = mc.job_source_phases(x, pol)
        src = max(int(x.src_size_bytes or 0), _disc_bytes(x, pol))
        p = 0.0 if x is j else max(0.0, min(1.0, float(x.progress or 0.0) / 100.0))
        out = mc.eta_out_bytes(x, int(x.src_size_bytes or 0)) if local else 0
        if x is j or x.status in ("STAGING", "PREMUX"):
            need += src * (stage + 2 * premux) * (1 - p) + 2 * out
        else:
            need += out * (2 - p)
    return free * 1024 ** 3 >= need


def flow_note(j, w: str, after: dict):
    """Úloha se připravuje dopředu: zapamatovat, na co čeká, a napsat to do logu."""
    _after[j.id] = after
    mc.append_manager_log(mc.T("sq_log_ahead", j.id, j.original_filename, w, ", ".join(f"#{i}" for i in after["jobs"])))


def flow_idle(j) -> bool:
    """Běžící úloha, která na workeru nedrží místo: připravuje se dopředu, nebo se už jen ukládá hotový film."""
    return mode() == "on" and (_waits(j) or j.status == "COPYING" and flow_on(j.worker_name))


def flow_start(job_id: int):
    """Převod úlohy začal (nebo už nezačne): na nic nečeká."""
    _after.pop(job_id, None)
    mc.job_turn.pop(job_id, None)


def flow_back(j, w: str, version: str, enabled: bool) -> str:
    """Má se úloha připravovaná dopředu vrátit do fronty? Worker čeká na aktualizaci („update“), nebo už nemá brát další úlohy („intake“) –
    převod celého filmu by obojí zdržel o hodiny. "" = nechat, a taky když se už převádí."""
    if not _waits(j) or _encoding(j):
        return ""
    if not enabled:
        return "intake"
    return "update" if mc.worker_waits_for_update({"version": version, "telemetry": mc.worker_telemetry.get(w)}) else ""


def waiting_for(w: str):
    """Kolik čekajících úloh plán dává tomuhle workeru (Windows podle toho smí usnout). None = plán není, počítat po staru."""
    if not valid() or _stale() or time.time() - _T0 < START_HOLD_S:
        return None
    return sum(len(q) for l, q in _plan["seq"].items() if l[0] == w)


def note_assigned(j, w: str):
    """Do logu: přiděleno podle plánu a za jak dlouho má být hotovo (doba, ne čas – kontejner může mít jiné časové pásmo než uživatel)."""
    x = (_plan or {}).get("place", {}).get(j.id)
    m = max(1, round((x[3] - time.time()) / 60)) if x else 0
    if m:
        mc.append_manager_log(mc.T("sq_log_assigned", j.id, j.original_filename, w, f"{m // 60} h {m % 60:02d} min" if m >= 60 else f"{m} min"))
    else:
        mc.append_manager_log(mc.T("api_job_assigned_worker", j.id, j.original_filename, w))


# ------------------------------------------------------------------------------ Hned teď: pozastavit ostatní a potom pustit dál
def _apply_now():
    """Převody na stejném workeru stojí, dokud úloha s Hned teď převádí. Kdo z nich je pozastavený kvůli ní, říká Job.frozen_for; když
    ho uživatel mezitím pustí sám, dostane záporné číslo a znovu se nepozastaví."""
    global _now_busy
    J = models.Job

    def changes(db):
        rows = (db.query(J).options(defer(J.hb_json_payload))
                .filter(or_(J.frozen_for != 0, J.status.in_(mc.COMPUTE_ACTIVE_STATUSES))).all())
        lane = lambda j: (j.worker_name, mc.job_gpu_device(j) or "cpu")  # noqa: E731
        lead = {lane(j): j for j in rows if (j.run_when or 0) == 2 and _encoding(j)} if mode() == "on" else {}
        out = []
        for k in rows:
            f, h = int(k.frozen_for or 0), lead.get(lane(k)) if k.status in mc.COMPUTE_ACTIVE_STATUSES else None
            if f > 0 and not k.is_paused:
                out.append((k, "let", f))
            elif f and (h is None or h.id != abs(f)):
                out.append((k, "go" if f > 0 and k.status in mc.COMPUTE_ACTIVE_STATUSES else "clear", abs(f)))
            elif not f and h is not None and h is not k and _encoding(k):
                out.append((k, "stop", h.id))
        return out, bool(lead) or any((j.run_when or 0) == 2 for j in rows)

    with _tx() as db:
        todo, busy = changes(db)
    if not todo:
        _now_busy = busy
        return
    with _tx(True) as db:
        names, logs = {}, []
        for k, act, n in changes(db)[0]:
            k.frozen_for = {"stop": n, "let": -n}.get(act, 0)
            if act in ("stop", "go"):
                k.is_paused = act == "stop"
                mc.job_heartbeats[k.id] = time.time()
                if n not in names:
                    names[n] = db.query(J.original_filename).filter(J.id == n).scalar() or "?"
                logs.append(("sq_log_stop" if act == "stop" else "sq_log_go", k.id, k.original_filename, k.worker_name, n, names[n]))
    for key, *a in logs:
        mc.append_manager_log(mc.T(key, *a))
    _now_busy = True


# ------------------------------------------------------------------------------ Zařazení ve frontě
WHEN_TEXT = {0: "sq_when_plan", 1: "sq_when_next", 2: "sq_when_now", -1: "sq_when_last"}


class PlaceError(Exception):
    pass


def _known_workers(db) -> dict:
    pols = {p.worker_name: p for p in db.query(models.WorkerPolicy).all()}
    return {w: pols.get(w) for w in sorted(set(pols) | set(mc.active_workers))}


DUE_MAX_S = 60 * 86400


def place(ids: list, when=None, pin=None, due=None) -> int:
    """when: 0 podle plánu, 1 jako další, 2 hned teď, -1 až nakonec; pin: ("only" / "not" / "", [workery]); due: termín Hotovo do (sekundy
    od epochy, 0 = zrušit). None = neměnit. Termín a přednost se vylučují, platí to, co uživatel zvolil naposledy."""
    if when is not None and when not in (0, 1, 2, -1):
        raise PlaceError("bad_when")
    if due and not time.time() < due < time.time() + DUE_MAX_S:
        raise PlaceError("bad_due")
    n, note, kind, names = 0, [], "", []
    with _tx(True) as db:
        known = _known_workers(db)
        if pin is not None:
            names = sorted({str(x) for x in pin[1] if str(x) in known})
            kind = pin[0] if names and pin[0] in ("only", "not") else ""
        # pravidla workerů jednou pro všechny úlohy (u stovek úloh by jinak zápis držel databázi vteřiny); po staru platí i Rozlišení
        rules = [mc.worker_job_rule(w, p, smart=mode() == "on") for w, p in known.items()] if kind else []
        for j in db.query(models.Job).options(defer(models.Job.hb_json_payload)).filter(models.Job.id.in_(ids)).all():
            if j.status not in ("WAITING", "PAUSED"):
                continue
            if pin is not None:
                j.pin_mode, j.pin_workers = kind, json.dumps(names, ensure_ascii=False) if kind else ""
                if kind and all(r(j) for r in rules):
                    raise PlaceError("nobody")
            if when is not None:
                j.run_when, j.due_at = when, 0
            if due is not None:
                j.run_when, j.due_at = 0, int(due)
            note.append((j.id, j.original_filename))
            n += 1
    if note:
        what = [mc.T("sq_log_due", _span(due - time.time())) if due else mc.T(WHEN_TEXT[when or 0])] if when is not None or due is not None else []
        if pin is not None:
            what.append(mc.T("sq_log_pin_" + (kind or "any"), ", ".join(names)))
        mc.append_manager_log(mc.T("sq_log_place", mc.job_names_for_log(note), ", ".join(what)))
    return n


def _span(sec: float) -> str:
    """Doba do logu: „3 d 5 h“, „5 h 10 min“ (doba, ne čas – kontejner může mít jiné časové pásmo než uživatel)."""
    m = max(1, round(sec / 60))
    return f"{m // 1440} d {m % 1440 // 60} h" if m >= 2880 else f"{m // 60} h {m % 60:02d} min" if m >= 60 else f"{m} min"


def options(job_id: int, due: int = 0) -> dict:
    """Nabídka Zařazení ve frontě: kdy by byla úloha hotová při každé volbě a které workery ji smějí převést. due = termín, který uživatel
    právě vybírá (0 = ten, který úloha má); soon = kdy může být hotová nejdřív."""
    global _soon
    now = time.time()
    _soon = True                                               # nabídka počítá s časy běžících převodů teď → ať totéž za chvilku píše i karta
    if _plan and now - _plan["ts"] > SOON_S:
        _wake.set()
    with _tx() as db:
        j = db.query(models.Job).options(defer(models.Job.hb_json_payload)).filter(models.Job.id == job_id).first()
        if j is None or j.status != "WAITING":
            raise PlaceError("not_waiting")
        I, workers, free = _inputs(db, now), [], _Unpinned(j)
        for w, p in _known_workers(db).items():
            seen = mc.worker_seen_ts(w)
            workers.append({"name": w, "online": bool(seen) and now - seen <= 45, "why": mc.worker_job_rule(w, p, now, smart=mode() == "on")(free)})
    out, old = {"workers": workers, "when": {}, "cur": int(j.run_when or 0), "due": int(j.due_at or 0), "pin": [j.pin_mode or "", sorted(mc.job_pins(j))]}, _old_way(I, now)
    due = int(due or j.due_at or 0)
    for key, v in (("plan", 0), ("now", 2), ("next", 1), ("last", -1)) + ((("due", 0),) if due else ()):
        jobs = [dict(x, prio=v, due=_h(due) if key == "due" else None) if x["id"] == job_id else x for x in I["jobs"]]
        if v == 2 and not _now_lane(I, job_id, next((x["wt"] for x in jobs if x["id"] == job_id), 2)):
            out["when"][key] = None
            continue
        R = _solve(dict(I, jobs=jobs), _planner.copy(), now, old)
        x = R["place"].get(job_id)
        out["when"][key] = {"w": x[0], "s": round(x[2]), "e": round(x[3]),
                            "stops": sum(1 for r in I["lanes"][x[0], x[1]]["run"] if r[1] > 0) if v == 2 else 0} if x else None
    out["soon"] = min((x["e"] for k, x in out["when"].items() if x and k in ("next", "due")), default=0)        # Hned teď by pozastavilo běžící převody, to termín nedělá
    return out


class _Unpinned:
    """Úloha bez připnutí (pravidlo „kdo smí co“ pro nabídku Jen na… / Kromě…)."""

    def __init__(self, j):
        self._j = j
        self.pin_mode = ""

    def __getattr__(self, k):
        return getattr(self._j, k)


def set_mode(v: str) -> bool:
    """Vypnuto / Jen plán / Zapnuto. Po vypnutí se přednost převede na místo ve frontě (šipky ji pak umí změnit)."""
    old, freed = mode(), []
    if v not in mc.SMART_QUEUE_MODES or v == old:
        return False
    if old == "on":
        with _tx(True) as db:
            rows = (db.query(models.Job).options(defer(models.Job.hb_json_payload)).filter(or_(models.Job.run_when != 0, models.Job.due_at > 0), models.Job.status.in_(["WAITING", "PAUSED"]))
                    .order_by(models.Job.priority.asc(), models.Job.created_at.asc(), models.Job.id.asc()).all())
            up = [j for j in rows if j.run_when > 0 or j.due_at]
            top, end = mc.next_top_priority(db) - len(up) + 1, mc.next_bottom_priority(db)
            for n, j in enumerate(sorted(up, key=lambda j: (-j.run_when, j.due_at or 0))):       # termíny za přednosti, nejbližší první
                j.priority = top + n
            for n, j in enumerate(j for j in rows if j.run_when < 0):
                j.priority = end + n
            for j in rows:
                j.run_when, j.due_at = 0, 0
            # připnutí, které po staru nikdo nesplní (4K „jen na“ stroji s méně než 4 sloty), by úlohu nechalo stát navždy (2.19.0-dev.7)
            rules = [mc.worker_job_rule(w, p, smart=False) for w, p in _known_workers(db).items()]
            for j in db.query(models.Job).options(defer(models.Job.hb_json_payload)).filter(models.Job.pin_mode.in_(["only", "not"]), models.Job.status.in_(["WAITING", "PAUSED"])).all():
                if rules and all(r(j) for r in rules) and not all(r(_Unpinned(j)) for r in rules):
                    j.pin_mode, j.pin_workers = "", ""
                    freed.append((j.id, j.original_filename))
    if "on" in (v, old):
        mc.AppState.smart_queue_since = time.time()
    mc.AppState.smart_queue = v
    mc.append_manager_log(mc.T("sq_log_mode", mc.T("sq_mode_" + v)))
    if freed:
        mc.append_manager_log(mc.T("sq_log_unpinned", mc.job_names_for_log(freed)))
    touch()
    if old == "on":
        _apply_now()
    return True


# ------------------------------------------------------------------------------ pohled pro web
def view(sorted_q, q_ser) -> dict:
    """Doplní čekajícím úlohám, kdy a kde začnou a kdy budou hotové (pl = jak to opravdu bude, sp = plán v režimu Jen plán), a vrátí souhrn."""
    global _watched
    now, P = time.time(), _plan
    if now - _watched > WATCHED_S:
        _wake.set()
    _watched = now
    m = mode()
    on = m == "on" and valid(now)
    out = {"mode": m, "ok": P is not None and not P["err"], "since": mc.AppState.smart_queue_since, "cmp": mc.AppState.smart_queue_cmp or None}
    if P is None:
        return out
    real = P["place"] if on else P["old"]
    for j, d in zip(sorted_q, q_ser):
        if j.status != "WAITING":
            continue
        x = real.get(j.id)
        if x:
            p = P["parts"].get((j.id, x[0])) or (0, 0, 0, 0, 0)
            d["pl"] = {"w": x[0], "d": x[1], "s": round(x[2]), "e": round(x[3]), "o": round(p[0] + p[2]), "n": p[3], "b": p[4]}
            if on and j.id in P["why"]:
                d["pl"]["y"] = P["why"][j.id]
        if m == "plan" and j.id in P["place"]:
            x = P["place"][j.id]
            d["sp"] = {"w": x[0], "d": x[1], "s": round(x[2]), "e": round(x[3])}
    out.update(ts=round(P["ts"]), end=round(P["end_new"] if on else P["end_old"]), end_old=round(P["end_old"]), end_new=round(P["end_new"]),
               gain=round(P["gain"]), n=P["n"], idle=P["idle"] if on else [], left=max(0, P["jobs"] - len(real)),       # left = nemá je kdo převést
               advice=_advice["list"] if m != "off" else [])
    return out


# ------------------------------------------------------------------------------ porovnání za posledních 7 dní
def _compare_when_due(now: float):
    last = float((mc.AppState.smart_queue_cmp or {}).get("ts") or 0)
    if now - _T0 < 120 or now - last < COMPARE_EVERY_S or not _compare_busy.acquire(blocking=False):
        return

    def _run():
        try:
            r = compare(now)
            old = mc.AppState.smart_queue_cmp or {}
            mc.AppState.smart_queue_cmp = {**(r or {k: v for k, v in old.items() if k != "ts"}), "ts": round(now)}
            mc.save_manager_config()
        except Exception as e:
            mc.AppState.smart_queue_cmp = {**(mc.AppState.smart_queue_cmp or {}), "ts": round(now)}
            _note_error(e)
        finally:
            _compare_busy.release()
    threading.Thread(target=_run, name="hb-smart-compare", daemon=True).start()


def _nap(plan):
    """Plánovač pro porovnání: mezi plány na chvíli pustí ostatní vlákna (přehrání 7 dní jsou stovky plánů za sebou)."""
    def run(*a):
        r = plan(*a)
        time.sleep(0.004)
        return r
    return run


def compare(now: float, days: float = COMPARE_DAYS):
    """{"n": filmů, "days", "on": rozdělovalo se podle plánu, "real": za kolik hodin byl průměrný film hotový, "other": kolik by to bylo
    opačně}, None = málo filmů. Přehraje hotové úlohy po staru i podle plánu se skutečnými časy; worker mimo své převody (mezera přes
    3 h) se bere jako vypnutý. Skutečnost se přepočítá poměrem obou přehrání, takže nezáleží na tom, co přehrání nezná (pauzy, výpadky)."""
    since = mc.AppState.smart_queue_since
    start = max(now - days * 86400, since if since else 0)
    with _tx() as db:
        cut = datetime.datetime.utcfromtimestamp(start)
        rows = (db.query(models.Job, models.EncodeSample).join(models.EncodeSample, models.EncodeSample.job_id == models.Job.id)
                .options(defer(models.Job.hb_json_payload))
                .filter(models.Job.status == "COMPLETED", models.Job.completed_at >= cut).order_by(models.Job.completed_at.asc()).all())
        rows = [(j, s) for j, s in rows if j.worker_name and s.worker_name == j.worker_name and (s.wall_sec or 0) > 0 and (s.enc_sec or 0) > 0]
        last = {}
        for j, s in rows:                                      # úloha převedená víckrát: platí poslední převod
            if j.id not in last or s.id > last[j.id][1].id:
                last[j.id] = (j, s)
        rows = list(last.values())
        if len(rows) < COMPARE_MIN:
            return None
        pols = {p.worker_name: p for p in db.query(models.WorkerPolicy).all()}
        names = sorted({j.worker_name for j, _ in rows})
        t0, spans, jobs, real, lanes = _h(start), {}, [], [], {}
        for w in names:
            slots = mc.clamp_num(getattr(pols.get(w), "max_slots", None), 1, 16, mc.default_slots_for_worker(pols.get(w)), as_int=True)
            for d, cap in [("cpu", slots)] + [(d, n) for d, n in mc.worker_gpu_slots_map(pols.get(w)).items() if n > 0]:
                lanes[w, d] = {"cap": cap, "beta": mc.eta_overlap(w, d), "run": [], "est": {}, "true": {}, "old": set()}
        for j, s in rows:
            end, w, d = _ts(j.completed_at, now), j.worker_name, mc.job_gpu_device(j) or "cpu"
            begin, arr = end - s.wall_sec, _ts(j.created_at, now)
            spans.setdefault(w, []).append((_h(begin), _h(end)))
            wt = mc.get_job_weight(j) if d == "cpu" else 1
            if begin < start:                                  # na začátku okna už běžela: jen zabírá místo
                if (w, d) in lanes:
                    lanes[w, d]["run"].append((0.0, s.enc_sec / _H * (end - start) / s.wall_sec, 1e-6, min(wt, lanes[w, d]["cap"]), None))
                continue
            real.append((end - max(start, arr)) / _H)
            f = mc.eta_job_facts(j)
            mine = mc.eta_job_parts(j, w, pols.get(w), f, _disc_bytes(j, pols.get(w)))
            alone = s.enc_sec * max(1.0, s.conc or 1.0) ** -mc.eta_overlap(w, d)       # jak dlouho by převod trval sám
            side = max(0.0, s.wall_sec - s.enc_sec)
            for (w2, d2), L in lanes.items():
                if d2 != d or (w2 != w and mc.worker_job_rule(w2, pols.get(w2), now, smart=True)(j) not in ("", "failed")):
                    continue
                if w2 == w or mc.worker_job_rule(w2, pols.get(w2), now, smart=False)(j) in ("", "failed"):
                    L["old"].add(j.id)
                p = mc.eta_job_parts(j, w2, pols.get(w2), f, _disc_bytes(j, pols.get(w2)))
                L["est"][j.id] = tuple(x / _H for x in p[:3])
                k = alone / max(1.0, mine[1])
                L["true"][j.id] = (p[0] / _H, k * p[1] / _H, p[2] / _H) if w2 != w else (min(side, mine[0]) / _H, alone / _H, max(0.0, side - mine[0]) / _H)
            jobs.append({"id": j.id, "order": 0, "arr": max(t0, _h(arr)), "wt": wt, "prio": 0, "set": f"s:{f['series']}" if f.get("series") else None})
    if len(jobs) < COMPARE_MIN:
        return None
    _cap_4k(lanes, [x["id"] for x in jobs if x["wt"] >= 4], float(mc.AppState.smart_queue_4k_h or 0))
    # jaké bylo tehdy pořadí ve frontě, se už neví: po staru to, ve kterém úlohy začaly, podle plánu to, ve kterém přibyly
    on = mode() == "on" and bool(since)
    begins = {j.id: _ts(j.created_at if on else j.completed_at, now) - (0 if on else s.wall_sec) for j, s in rows}
    for n, x in enumerate(sorted(jobs, key=lambda x: (begins[x["id"]], x["id"]))):
        x["order"] = n
    latest = max(b for v in spans.values() for _, b in v)
    for (w, d), L in lanes.items():
        up = []
        for a, b in sorted(spans[w]):
            if up and a - up[-1][1] < 3:
                up[-1][1] = max(up[-1][1], b)
            else:
                up.append([a, b])
        seen = mc.worker_seen_ts(w)
        up[-1][1] += 1e5 if up[-1][1] == latest or (seen and now - seen <= 45) else 1.0      # kdo je zapnutý teď, byl i po svém posledním převodu
        L["on"] = [tuple(x) for x in up]
    P = sch.Planner()
    P.plan = _nap(P.plan)
    a, b = sch.replay(t0, sch.old_lanes(lanes, jobs), jobs), sch.replay(t0, lanes, jobs, P)
    ids = [x for x in jobs if x["id"] in a and x["id"] in b]
    if len(ids) < COMPARE_MIN:
        return None
    fo, fn = (sum(r[x["id"]][2] - x["arr"] for x in ids) / len(ids) for r in (a, b))
    avg = sum(real) / len(real)
    ratio = (fo / fn if on else fn / fo) if min(fo, fn) > 0 else 1.0
    if not math.isfinite(ratio):
        return None
    return {"n": len(real), "days": round((now - start) / 86400, 1), "on": on, "real": round(avg, 2), "other": round(avg * ratio, 2)}
