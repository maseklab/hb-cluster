# ==============================================================================
# HB CLUSTER MANAGER - PŘEDÁNÍ HOTOVÝCH FILMŮ Z PLNÉHO WORKERU (handover.py, 2.20.0-dev.8)
# ==============================================================================
"""Outputs je plné, hotové filmy čekají v Temp workeru a rychlému workeru tam dochází místo – další film už by nedostal (bod 8.17).
Hotový film proto převezme jiný worker, který má místa dost, a do Outputs ho uloží, až se tam vejde.

Kdy      worker drží hotový film, v Temp má pod LIMIT_GB (stejná hranice, pod kterou nedostává další úlohy), do Outputs se film nevejde
         a ve frontě je pro něj co dělat. Vždy jen jeden film, největší první.
Komu     zapnutý worker, který vidí Outputs přímo a po převzetí mu zůstane aspoň KEEP_GB. Linux má přednost (počítač s Windows se častěji
         vypíná), potom ten, který má místa nejvíc.
Jak      film jde přes Manager jen pamětí (nejvýš BUF_PARTS částí po PART_MAX), na disk Manageru se nezapisuje. Příjemce spočítá SHA-256
         a porovná ho s odesílatelem. Teprve potom Manager úlohu přepíše na něj a odesílatel svou kopii smaže. Do té chvíle platí film
         u odesílatele: výpadek, restart ani zrušení uprostřed nic neztratí, zkusí se to znovu.
Kdo převáděl, si pamatuje jobs.enc_worker – po uložení se film počítá jemu, ne workeru, který ho jen držel.

Pokyny workery dostávají v odpovědi na dotaz na servisní úlohy (/api/jobs/svc/next), ptá se na ni každý a pořád. Části posílá odesílatel
PUT /api/jobs/{id}/hand, příjemce si je bere GET tamtéž."""
import os
import secrets
import threading
import time
from collections import deque

from sqlalchemy.orm import defer

import manager_core as mc
import models
from database import SessionLocal

GIB = 1024 ** 3
LIMIT_GB = 25.0                        # main.get_next_job: s hotovým filmem a míň místa worker další úlohu nedostane
KEEP_GB = 60.0                         # tolik musí příjemci zůstat, aby sám převáděl dál
STEP_S = 10.0
SEEN_S = 60.0                          # worker se ozval nejpozději před …
WAIT_S = 20.0                          # jak dlouho odpověď čeká na data nebo na místo v paměti
STALL_S = 120.0                        # tak dlouho bez pohybu = předání se ruší
RETRY_S = 900.0                        # nepovedené předání se zkusí znovu nejdřív za …
COOL_S = 30.0                          # po předání: než odesílatel smaže svou kopii a ohlásí volné místo
PART_MAX = 16 * 1024 * 1024
BUF_PARTS = 4

_lock = threading.Lock()               # jen krátké úseky v paměti – smí ho vzít i smyčka serveru
_move = None                           # právě jedno předání (Move), nebo None
_info = {}                             # worker → {"ts", "direct", "free"} z jeho dotazů
_later = {}                            # úloha → do kdy ji znovu nezkoušet
_cool = {}                             # worker → do kdy od něj nic dalšího nebrat
_gave = {}                             # úloha → kdo ji převzal (posledních 100), jen pro řádek v logu odesílatele
eligible_fn = None                     # main._eligible_waiting_count – kolik čekajících úloh by si worker mohl vzít


class Move:
    def __init__(self, job: int, name: str, size: int, src: str, dst: str):
        self.job, self.name, self.size, self.src, self.dst = job, name, size, src, dst
        self.token = secrets.token_hex(16)
        self.t0 = self.ts = time.monotonic()
        self.parts = deque()           # (od kterého bajtu, data)
        self.next = self.ack = 0       # kolik poslal odesílatel, kolik má příjemce na disku
        self.end = None                # {"sha256", "meta"} po poslední části
        self.over = self.closing = False


def enabled() -> bool:
    return bool(mc.AppState.hand_over and mc.AppState.continue_encoding_on_disk_full and not mc.AppState.maintenance_mode)


def note(w: str, direct: bool, free) -> None:
    """Z dotazu workeru: umí předávat, vidí Outputs přímo? a kolik GB má volných v Temp."""
    try:
        _info[w] = {"ts": time.monotonic(), "direct": bool(direct), "free": float(free)}
    except (TypeError, ValueError):
        pass


def orders(w: str) -> dict:
    """Pokyn pro worker, kterého se předání týká, jinak {}."""
    with _lock:
        m = _move
        if m is None or m.over or w not in (m.src, m.dst):
            return {}
        return {"job": m.job, "token": m.token, "size": m.size, "role": "out" if w == m.src else "in", "peer": m.dst if w == m.src else m.src}


def handed(ids) -> dict:
    """Z úloh, jejichž kopii má worker smazat, ty, které převzal jiný: {číslo: kdo}."""
    return {str(i): _gave[i] for i in ids or () if i in _gave}


def find(job: int, token: str, w: str, role: str):
    with _lock:
        m = _move
        if m is None or m.over or m.job != job or not secrets.compare_digest(m.token.encode(), str(token or "").encode()):
            return None
        return m if w == (m.src if role == "out" else m.dst) else None


def _view_locked(m) -> None:
    mc.hand_moves = {m.job: {"to": m.dst, "pct": min(99, int(m.ack * 100 / max(1, m.size)))}} if m is not None and not m.over else {}


def _stop(m, why: str, log: bool = True) -> None:
    """Zrušené předání. Film zůstává u odesílatele, příjemce svou část smaže, jakmile se to dozví."""
    global _move
    with _lock:
        if m.over or m.closing:
            return
        m.over = True
        m.parts.clear()
        if _move is m:
            _move = None
        _later[m.job] = time.monotonic() + RETRY_S
        _view_locked(None)
    if log:
        mc.append_manager_log(mc.T("hand_log_fail", m.job, m.name, m.src, m.dst, mc.T("hand_why_" + why)))


# ------------------------------------------------------------------------------ přenos (volá main.py)
def put(m, offset: int, data: bytes) -> str:
    """Část od odesílatele: ok | skip (už tu je, ztratila se jen odpověď) | full (příjemce nestíhá) | stop."""
    with _lock:
        if m.over:
            return "stop"
        if offset != m.next or offset + len(data) > m.size:
            return "skip"
        if len(m.parts) >= BUF_PARTS:
            return "full"
        if data:
            m.parts.append((offset, data))
            m.next += len(data)
            m.ts = time.monotonic()
        return "ok"


def take(m, offset: int):
    """Data pro příjemce od daného místa; tím zároveň říká, kolik už má uložené. bytes | wait | end | lost | stop."""
    with _lock:
        if m.over:
            return "stop"
        while m.parts and m.parts[0][0] + len(m.parts[0][1]) <= offset:
            m.parts.popleft()
        if offset > m.ack:
            m.ack, m.ts = offset, time.monotonic()
            _view_locked(m)
        if m.parts:
            first, data = m.parts[0]
            return "lost" if offset < first else data if offset == first else data[offset - first:]
        if offset < m.next:
            return "lost"                                     # tuhle část už Manager nemá
        return "end" if m.end is not None and offset == m.size else "wait"


def finish(m, sha: str, meta: dict) -> bool:
    """Odesílatel poslal všechno a přidal otisk a záznam o úloze."""
    with _lock:
        if m.over or m.next != m.size:
            return False
        m.end, m.ts = {"sha256": sha, "meta": meta}, time.monotonic()
        return True


def done(db, job_id: int, token: str, w: str, sha: str) -> bool:
    """Příjemce má film celý a ověřený → úloha patří jemu. Opakovaný dotaz (ztracená odpověď) odpoví stejně. Volá se v zápisové transakci."""
    job = db.query(models.Job).options(defer(models.Job.hb_json_payload)).filter(models.Job.id == job_id).first()
    if job is None:
        return False
    if job.worker_name == w and job.enc_worker and job.status in ("WAITING_DISK", "COPYING"):
        return True
    m = find(job_id, token, w, "in")
    if m is None or m.end is None or sha != m.end["sha256"] or job.status != "WAITING_DISK" or job.worker_name != m.src:
        return False
    with _lock:
        if m.over:
            return False
        m.closing = True                                      # od teď už předání nikdo nezruší
    job.enc_worker = job.enc_worker or m.src
    job.worker_name = w
    now = time.time()
    mc.job_heartbeats[job_id] = mc.job_assigned_time[job_id] = now       # než příjemce film poprvé ohlásí, není ztracený
    mc.record_disk_hold_entered(job_id)
    return True


def settle(job_id: int, ok: bool) -> None:
    """Po zápisu: předání skončilo. Nepovedený zápis ho nechá běžet dál, příjemce se zeptá znovu."""
    global _move
    with _lock:
        m = _move
        if m is None or m.job != job_id or not m.closing:
            return
        m.closing = False
        if not ok:
            return
        m.over, _move = True, None
        m.parts.clear()
        _cool[m.src] = time.monotonic() + COOL_S
        _gave[m.job] = m.dst
        for k in list(_gave)[:-100]:
            _gave.pop(k)
        _view_locked(None)
    mc.append_manager_log(mc.T("hand_log_done", m.job, m.name, m.src, m.dst, f"{m.size / GIB:.1f}", max(1, int(round((time.monotonic() - m.t0) / 60)))))


def fail(job: int, token: str, w: str, why: str) -> None:
    m = find(job, token, w, "out") or find(job, token, w, "in")
    if m is not None:
        _stop(m, why if why in ("space", "hash", "gone", "disk") else "other")


# ------------------------------------------------------------------------------ rozhodování
def _here(w: str, now: float):
    """Poslední údaje workeru, když je online a umí předávat."""
    i = _info.get(w)
    return i if i and now - i["ts"] <= SEEN_S and not mc.worker_left_info(w) else None


def _check(m, now: float) -> None:
    """Běžící předání: platí ještě?"""
    db = SessionLocal()
    try:
        row = db.query(models.Job.status, models.Job.worker_name).filter(models.Job.id == m.job).first()
    finally:
        db.close()
    if row is None or row[1] != m.src or row[0] not in ("WAITING_DISK", "COPYING"):
        _stop(m, "gone")
    elif row[0] == "COPYING":
        _stop(m, "room", log=False)                           # v Outputs se udělalo místo, film si ukládá odesílatel sám
    elif not enabled():
        _stop(m, "off", log=False)
    elif _here(m.src, now) is None or _here(m.dst, now) is None:
        _stop(m, "offline")
    elif now - m.ts > STALL_S:
        _stop(m, "stall")


def pick(held: list, pols: dict, free_b, now: float, work=None):
    """Který film komu: (úloha, příjemce), nebo None. held = [(id, worker, velikost, název)] – úlohy čekající na místo v Outputs,
    work(worker) = je pro něj ve frontě nějaká práce? Komu místo nechybí, film si nechá."""
    todo = {}
    for jid, w, size, name in held:
        if w and size > 0 and now >= _later.get(jid, 0) and not mc.outputs_fit(size, free_b):
            todo.setdefault(w, []).append((size, jid, name))
    for w, films in sorted(todo.items(), key=lambda x: (_info.get(x[0]) or {}).get("free", 0)):
        i, pol = _here(w, now), pols.get(w)
        if i is None or not 0 <= i["free"] < LIMIT_GB or now < _cool.get(w, 0) or pol is None or not pol.is_enabled or not pol.use_local_temp \
                or work is not None and not work(w):
            continue
        for size, jid, name in sorted(films, reverse=True):
            to = []
            for x, px in pols.items():
                ix = _here(x, now)
                if x == w or ix is None or not ix["direct"] or not px.is_enabled or not px.use_local_temp or mc.worker_storage_unavailable(x):
                    continue
                if ix["free"] - size / GIB >= KEEP_GB:
                    to.append((not mc.is_linux_worker(x), -ix["free"], x))
            if to:
                return (jid, name, size, w), min(to)[2]
    return None


def step() -> bool:
    """Jeden krok hlídání. Vrátí True, když předání začalo."""
    global _move
    m, now = _move, time.monotonic()
    if m is not None:
        _check(m, now)
        return False
    if not enabled():
        return False
    db = SessionLocal()
    try:
        held = [(j[0], j[1], int(j[2] or 0), os.path.basename(str(j[3] or "").replace("\\", "/"))) for j in
                db.query(models.Job.id, models.Job.worker_name, models.Job.out_size_bytes, models.Job.original_filename).filter(
                    models.Job.status == "WAITING_DISK").all()]
        if not held or not any(0 <= (_info.get(h[1]) or {}).get("free", -1) < LIMIT_GB for h in held):
            return False
    finally:
        db.close()
    free_b = mc.outputs_free_bytes()                          # čte NAS – mimo sezení databáze
    db = SessionLocal()
    try:
        pols = {p.worker_name: p for p in db.query(models.WorkerPolicy).all()}
        got = pick(held, pols, free_b, now, None if eligible_fn is None else lambda w: eligible_fn(db, pols[w], w))
        if got is None:
            return False                                      # není komu předat, nebo pro plné workery ve frontě nic není
    finally:
        db.close()
    (jid, name, size, src), dst = got
    m = Move(jid, name, size, src, dst)
    with _lock:
        if _move is not None:
            return False
        _move = m
        _view_locked(m)
        for k in [k for k, t in _later.items() if now > t]:
            _later.pop(k, None)
    mc.append_manager_log(mc.T("hand_log_start", jid, name, src, dst, f"{size / GIB:.1f}"))
    return True


def loop() -> None:
    while True:
        time.sleep(STEP_S)
        try:
            step()
        except Exception as e:
            mc.logger.warning(f"handover: {e}")
