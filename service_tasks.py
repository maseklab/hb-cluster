# ==============================================================================
# HB CLUSTER - SERVISNÍ ÚLOHY (service_tasks.py, 2.16.0-dev.6, náhledy 2.16.0-dev.7)
# ==============================================================================
"""
Servisní úlohy = krátké práce pro záložku Nové úlohy, které místo Manageru udělá worker:
  - "scan"     – HandBrakeCLI --scan celého zdroje nebo jednoho titulu (soubor, DVD, ISO),
  - "bd_title" – titul Blu-ray s ověřením playlistu (při nesouladu worker sám přečísluje a naskenuje správný titul),
  - "frames"   – náhledy (2.16.0-dev.7, prep_frames.py): JPEG z vybraných míst titulu (worker_core.svc_frames).
Manager čte strukturu disků sám (prep.py); sken (dekódování obrazu) dá workeru, a když úlohu do ~30 s nikdo
nepřevezme, udělá ji sám stejně jako dřív (prep.run_hb_scan). Náhled převezme Manager už po 10 s (uživatel na něj
čeká v seznamu titulů nebo v editoru) – a hned, když žádný worker, který náhledy umí, není.

Pravidla (zadání 2.16.0, oddíl 5; rozhodnutí autora 9. 12. 2026):
- Nastavení → Nové úlohy „Kde skenovat a dělat náhledy“ (AppState.prep_scan_where): auto (výchozí – volný worker,
  jinak Manager) / manager (jako dřív) / workers (Manager nikdy; zdroj čeká na volný worker).
- Worker: verze ≥ 2.16.0-dev.6 a protokol 1 – starší worker se na servisní úlohy neptá, takže je nikdy nedostane;
  worker posílá druhy úloh, které umí (dev.6 jen sken), a náhledy navíc chtějí verzi ≥ 2.16.0-dev.7 (KIND_MIN_VERSION);
  volba workeru „Pomáhat s přípravou úloh“ (WorkerPolicy.svc_help): busy = i během převodu (výchozí), idle = jen když
  nepřevádí, off = ne; přímý přístup ke zdrojům (ne přes HTTP relay); u skenu stejná verze HandBrake jako Manager (jiná
  verze může dát jiná čísla stop) – náhledy dělá FFmpeg, ty verzi HandBrake nehlídají; nejvýš jedna servisní úloha
  najednou. Omezení rozlišení workeru se na ně nevztahuje.
- Pozastavený worker (vypnutý příjem úloh, pozastavený cluster, režim NIGHT mimo 22–6) jen s volbou
  „I při pozastavení“ (WorkerPolicy.svc_paused, výchozí vypnuto).
- Pořadí: zdroj otevřený v detailu (posledních 20 s), pak zaškrtnuté tituly, pak zbytek dávky; jinak podle pořadí.
  Volný worker má přednost před převádějícím (převádějící úlohu nedostane, když se před chvílí ptal volný).
- Worker hlásí průběh nejvýš po 5 s; po 20 s bez hlášení se úloha vrátí a ten worker ji už nedostane.
- Převody se nikdy nepřeruší ani nepozastaví: servisní úloha jen krátce dostane přednost (worker ji spouští s vyšší
  prioritou než převody); s volbou „jen když nepřevádí“ ji worker vrátí, jakmile začne převádět.

Modul nesahá na databázi ani na soubory – volby workeru mu předává main.py, výsledky zpracuje prep.py.
Zámek _cv: pod ním se nevolá nic zvenku (should_stop, on_status, on_frac, local_fn) – prep volá capacity() a available()
se svým zámkem, opačné pořadí by vedlo k zablokování.
"""
import itertools
import threading
import time

import manager_core as mc

PROTO = 1                       # verze dohody Manager ↔ worker (worker posílá proto=1)
MIN_VERSION = "2.16.0-dev.6"
KINDS = ("scan", "bd_title", "frames")
HB_KINDS = ("scan", "bd_title")                     # potřebují stejnou verzi HandBrake jako Manager
KIND_MIN_VERSION = {"frames": "2.16.0-dev.7"}       # druh úlohy, který starší worker neumí (pojistka k seznamu druhů)
WHERE_MODES = ("auto", "manager", "workers")
HELP_MODES = ("busy", "idle", "off")
TAKE_S = 30.0                   # úlohu nikdo nevzal → Manager (jen „auto“)
TAKE_S_KIND = {"frames": 10.0}  # náhled: uživatel čeká – Manager ho převezme dřív
WAIT_MAX_KIND = {"frames": 180.0}   # „Jen workery“ a žádný worker náhled nevezme → po 3 min chyba (sken čeká dál)
LEASE_S = 20.0                  # worker 20 s nehlásí průběh → úloha se vrátí
POLL_FRESH_S = 15.0             # worker, který se ptal naposledy před víc než 15 s, se nepočítá
FREE_FIRST_S = 6.0              # převádějící worker ustoupí volnému, který se ptal před méně než 6 s
VIEW_S = 20.0                   # zdroj otevřený v detailu má přednost (web se ptá na detail co 2–5 s)
POLL_S = 3                      # doporučený interval dotazu workeru
POLL_IDLE_S = 15                # worker nic nedostane ani nedostane (volba vypnutá / Jen Manager)
MAX_TRIES = 3                   # kolikrát úloha přejde na jiný worker, než ji udělá Manager (auto) / skončí chybou
NOACC_LIMIT = 2                 # worker 2× po sobě nedosáhl na zdroj v Inputs → servisní úlohy na chvíli nedostane
NOACC_BLOCK_S = 600.0           # (2.16.0-dev.14, P31) – 10 min; karta workeru řekne proč, do logu jedna věta

_cv = threading.Condition()
_seq = itertools.count(1)
_tasks = {}                     # id → úloha (dict)
_polls = {}                     # worker → poslední dotaz (viz poll)
_running = {}                   # worker → id úlohy, kterou právě dělá
_viewed = {}                    # id zdroje → čas posledního otevření detailu
_noacc = {}                     # worker → počet „nemám přístup ke zdroji“ po sobě
_blocked = {}                   # worker → čas (monotonic), do kdy servisní úlohy nedostane
_counts = {"worker": 0, "local": 0, "returned": 0}


# ------------------------------------------------------------------------------ nastavení a pomocné funkce
def where() -> str:
    w = str(getattr(mc.AppState, "prep_scan_where", "auto") or "auto")
    return w if w in WHERE_MODES else "auto"


def sanitize_help(v) -> str:
    v = str(v or "").strip().lower()
    return v if v in HELP_MODES else "busy"


def version_ok(version: str) -> bool:
    try:
        return mc._version_tuple(str(version or "")) >= mc._version_tuple(MIN_VERSION)
    except Exception:
        return False


def note_view(sid):
    """Web otevřel / obnovil detail zdroje – jeho úlohy dostanou přednost."""
    try:
        sid = int(sid)
    except (TypeError, ValueError):
        return
    with _cv:
        _viewed[sid] = time.monotonic()
        if len(_viewed) > 200:
            for k, _ in sorted(_viewed.items(), key=lambda kv: kv[1])[:100]:
                _viewed.pop(k, None)


def _prio(t, now) -> int:
    v = _viewed.get(t["sid"])
    if v is not None and now - v <= VIEW_S:
        return 0
    return int(t["prio"])


def kind_ok(kind: str, info: dict) -> bool:
    """Umí worker tenhle druh úlohy? (posílá ho v seznamu druhů a má na něj dost novou verzi)"""
    if not kind:
        return True
    if kind not in (info.get("kinds") or ()):
        return False
    need = KIND_MIN_VERSION.get(kind)
    if not need:
        return True
    try:
        return mc._version_tuple(str(info.get("version") or "")) >= mc._version_tuple(need)
    except Exception:
        return False


def _worker_ok(name: str, info: dict, now: float, hb: str = None, kind: str = None) -> bool:
    """Může worker teď dostat servisní úlohu (bez ohledu na vyloučení u konkrétní úlohy)? hb = požadovaná verze
    HandBrake (jen sken; prázdná = bez požadavku), kind = druh úlohy, který musí umět."""
    if not info or now - info["ts"] > POLL_FRESH_S:
        return False
    if not info.get("ver_ok") or info.get("proto") != PROTO:
        return False
    if info.get("help") == "off" or not info.get("direct"):
        return False
    if _blocked.get(name, 0) > now:
        return False
    if info.get("paused") and not info.get("help_paused"):
        return False
    if info.get("busy") and info.get("help") != "busy":
        return False
    if hb and info.get("hb") != hb:
        return False
    if kind and not kind_ok(kind, info):
        return False
    try:
        if mc.worker_storage_unavailable(name):
            return False
    except Exception:
        pass
    return True


def _free_worker_waiting(now: float, hb: str, exclude=(), kind: str = None) -> bool:
    """Ptal se před chvílí volný worker (nepřevádí, nic nedělá), který může úlohu vzít?"""
    for n, info in _polls.items():
        if n in exclude or n in _running:
            continue
        if now - info["ts"] <= FREE_FIRST_S and not info.get("busy") and _worker_ok(n, info, now, hb, kind):
            return True
    return False


def capacity(hb: str) -> int:
    """Kolik skenů navíc teď můžou vzít workery (volné místo pro servisní úlohu) – prep podle toho pouští víc skenů."""
    if where() == "manager" or not hb:
        return 0
    now = time.monotonic()
    with _cv:
        return sum(1 for n, info in _polls.items() if n not in _running and _worker_ok(n, info, now, hb, "scan"))


def available(hb: str, exclude=(), kind: str = None) -> bool:
    """Je teď online aspoň jeden worker, který by úlohu mohl vzít (i když zrovna dělá jinou)?"""
    now = time.monotonic()
    with _cv:
        return any(_worker_ok(n, info, now, hb, kind) for n, info in _polls.items() if n not in exclude)


def worker_view(name: str, hb: str = "") -> dict:
    """Stav servisních úloh pro kartu workeru: ok = teď může pomáhat, why = proč ne (none = neptá se – starší verze
    nebo neběží, off, relay, hb = jiná verze HandBrake, paused, busy = převádí a smí jen když nepřevádí),
    task = id právě běžící úlohy."""
    now = time.monotonic()
    with _cv:
        info = _polls.get(name)
        run_id = _running.get(name, 0)
        run_kind = (_tasks.get(run_id) or {}).get("kind", "") if run_id else ""
    if not info or now - info["ts"] > POLL_FRESH_S:
        return {"ok": False, "why": "none", "task": 0, "kind": ""}
    why = ""
    if not info.get("ver_ok") or info.get("proto") != PROTO:
        why = "none"
    elif info.get("help") == "off":
        why = "off"
    elif not info.get("direct"):
        why = "relay"
    elif _blocked.get(name, 0) > now:
        why = "noaccess"
    elif info.get("paused") and not info.get("help_paused"):
        why = "paused"
    elif info.get("busy") and info.get("help") != "busy":
        why = "busy"
    elif hb and info.get("hb") != hb:
        # jiná verze HandBrake: sken ne, náhledy (FFmpeg) ano – když je worker umí (2.16.0-dev.7)
        return {"ok": kind_ok("frames", info), "why": "hb_frames" if kind_ok("frames", info) else "hb",
                "task": run_id, "kind": run_kind}
    return {"ok": not why, "why": why, "task": run_id, "kind": run_kind}


def status() -> dict:
    """Přehled pro web a testy."""
    now = time.monotonic()
    with _cv:
        return {"where": where(), "waiting": sum(1 for t in _tasks.values() if t["state"] == "wait"),
                "waiting_kinds": sorted({t["kind"] for t in _tasks.values() if t["state"] == "wait"}),
                "running": {w: tid for w, tid in _running.items()},
                "workers": sorted(n for n, i in _polls.items() if _worker_ok(n, i, now)),
                "counts": dict(_counts)}


# ------------------------------------------------------------------------------ strana Manageru (prep.py)
def run(kind: str, sid: int, rel: str, args: dict, prio: int, hb: str, should_stop=None, on_status=None,
        on_frac=None, local_fn=None):
    """Udělá servisní úlohu na workeru, nebo zavolá local_fn() (Manager). Blokuje, dokud není výsledek.
    Vrací výsledek workeru (dict, klíč "by" = jméno workeru) nebo výsledek local_fn(); při zastavení {"cancelled": True}.
    on_status(stav, worker) – "wait" (čeká na worker), "worker" (dělá worker), "local" (dělá Manager)."""
    def _status(st, w=None):
        if on_status:
            try:
                on_status(st, w)
            except Exception:
                pass

    def _local():
        _status("local")
        with _cv:
            _counts["local"] += 1
        return local_fn() if local_fn else {"cancelled": True}

    if kind not in KINDS:
        return _local()
    mode = where()
    need_hb = kind in HB_KINDS
    hb = (hb or "") if need_hb else ""          # náhledy: verze HandBrake nerozhoduje (dělá je FFmpeg)
    take_s = TAKE_S_KIND.get(kind, TAKE_S)
    wait_max = WAIT_MAX_KIND.get(kind)
    # Manager hned: „Jen Manager“, neznámá verze HandBrake u skenu, nebo (Automaticky) žádný worker, který úlohu umí
    if mode == "manager" or (need_hb and not hb) or (mode == "auto" and not available(hb, kind=kind)):
        return _local()
    now = time.monotonic()
    with _cv:
        tid = next(_seq)
        t = {"id": tid, "kind": kind, "sid": int(sid), "rel": str(rel or ""), "args": dict(args or {}),
             "prio": int(prio), "hb": hb, "state": "wait", "worker": None, "since": now, "seen": now,
             "excluded": set(), "result": None, "frac": 0.0, "tries": 0, "created": now}
        _tasks[tid] = t
        _cv.notify_all()
    _status("wait")
    try:
        while True:
            go_local = False
            failed = False
            w_now = None
            frac = None
            lost_msg = ""
            # zastavení zjistit mimo zámek: should_stop bere zámek fronty Nových úloh (prep), který drží vlákno skenu,
            # když se ptá na volné workery (capacity) – pod zámkem by se zablokovaly navzájem
            stop_now = False
            if should_stop is not None:
                try:
                    stop_now = bool(should_stop())
                except Exception:
                    stop_now = False
            with _cv:
                if t["state"] != "done" and not stop_now:
                    _cv.wait(1.0)
                now = time.monotonic()
                if t["state"] == "done":
                    res = t["result"]
                    break
                if stop_now:
                    _cancel_locked(t)
                    return {"cancelled": True, "ok": False, "titles": [], "rc": -1, "err": "cancelled", "ms": 0}
                if t["state"] == "run" and now - t["seen"] > LEASE_S:      # worker přestal hlásit průběh → vrátit
                    lost_msg = mc.T("svc_log_lost", t["worker"] or "?", _label(t))   # do logu až mimo zámek (S10)
                    _requeue_locked(t, t["worker"])
                    _counts["returned"] += 1
                mode = where()
                if t["state"] == "wait":
                    if mode == "manager":
                        go_local = True
                    elif mode == "auto" and (now - t["since"] > take_s or t["tries"] >= MAX_TRIES or
                                             not available(hb, exclude=t["excluded"], kind=kind)):
                        go_local = True
                    elif mode == "workers" and (t["tries"] >= MAX_TRIES or
                                                (wait_max is not None and now - t["created"] > wait_max)):
                        failed = True
                    if go_local or failed:
                        _tasks.pop(tid, None)
                elif t["state"] == "run":
                    w_now = t["worker"]
                    frac = t["frac"]
            if lost_msg:
                mc.append_manager_log(lost_msg)
            if go_local:
                return _local()
            if failed:
                _status("local")
                return {"ok": False, "titles": [], "rc": -1, "err": "svc_failed", "ms": 0, "cancelled": False}
            if w_now:
                _status("worker", w_now)
                if on_frac is not None and frac is not None:
                    try:
                        on_frac(frac)
                    except Exception:
                        pass
            else:
                _status("wait")
        with _cv:
            _counts["worker"] += 1
        return res
    finally:
        with _cv:
            if _tasks.get(tid) is t and t["state"] in ("done", "wait"):
                _tasks.pop(tid, None)
            _cv.notify_all()


def _label(t) -> str:
    a = t.get("args") or {}
    title = a.get("title")
    return f"{t['rel']}" + (f" #{title}" if title else "")


def _cancel_locked(t):
    if t["state"] == "run":
        t["state"] = "cancel"                 # worker se to dozví při hlášení průběhu a sken ukončí
        t["seen"] = time.monotonic()
    else:
        _tasks.pop(t["id"], None)
    _cv.notify_all()


def _requeue_locked(t, worker, exclude: bool = True):
    if worker:
        if exclude:
            t["excluded"].add(worker)
        if _running.get(worker) == t["id"]:
            _running.pop(worker, None)
    t["state"] = "wait"
    t["worker"] = None
    t["since"] = time.monotonic()
    t["tries"] += 1
    t["frac"] = 0.0
    _cv.notify_all()


def _gc_locked(now):
    """Zrušené úlohy, které si worker nevyzvedl, a úlohy bez čekajícího vlákna (pojistka)."""
    for tid, t in list(_tasks.items()):
        if t["state"] == "cancel" and now - t["seen"] > LEASE_S:
            if t["worker"] and _running.get(t["worker"]) == tid:
                _running.pop(t["worker"], None)
            _tasks.pop(tid, None)
    for w, tid in list(_running.items()):
        if tid not in _tasks:
            _running.pop(w, None)


# ------------------------------------------------------------------------------ strana workeru (main.py)
def poll(worker: str, version: str, proto: int, busy: bool, direct: bool, hb: str, night: bool, kinds,
         help_mode: str, help_paused: bool, enabled: bool) -> dict:
    """Dotaz workeru. help_mode / help_paused / enabled = jeho volby z databáze (main.py). Vrací úlohu nebo None."""
    now = time.monotonic()
    help_mode = sanitize_help(help_mode)
    kinds = {k for k in (kinds or ()) if k in KINDS}
    info = {"ts": now, "ver_ok": version_ok(version), "version": str(version or "")[:40], "proto": int(proto or 0),
            "busy": bool(busy),
            "direct": bool(direct), "hb": str(hb or ""), "help": help_mode, "help_paused": bool(help_paused),
            "paused": bool((not enabled) or night or getattr(mc.AppState, "maintenance_mode", False)),
            "kinds": kinds}
    out = {"task": None, "help": help_mode, "help_paused": bool(help_paused), "poll_s": POLL_S, "proto": PROTO}
    if where() == "manager" or help_mode == "off":
        out["poll_s"] = POLL_IDLE_S
    with _cv:
        _polls[worker] = info
        _gc_locked(now)
        if worker in _running or not _worker_ok(worker, info, now):
            return out
        best = None
        for t in _tasks.values():
            if t["state"] != "wait" or worker in t["excluded"] or t["kind"] not in kinds:
                continue
            if (t["hb"] and t["hb"] != info["hb"]) or not kind_ok(t["kind"], info):
                continue
            key = (_prio(t, now), t["created"], t["id"])
            if best is None or key < best[0]:
                best = (key, t)
        if best is None:
            return out
        t = best[1]
        if info["busy"] and _free_worker_waiting(now, t["hb"], exclude=t["excluded"] | {worker}, kind=t["kind"]):
            return out                          # přednost má volný worker – ten se zeptá za chvíli
        t["state"] = "run"
        t["worker"] = worker
        t["seen"] = now
        t["frac"] = 0.0
        _running[worker] = t["id"]
        _cv.notify_all()
        out["task"] = {"id": t["id"], "kind": t["kind"], "rel": t["rel"], "args": dict(t["args"]),
                       "yield_on_busy": help_mode == "idle", "lease_s": LEASE_S}
        return out


def progress(worker: str, tid: int, frac=None) -> dict:
    """Hlášení průběhu (i bez změny = „žiju“). {"cancel": True} = úlohu ukončit (zrušená, vrácená, cizí)."""
    now = time.monotonic()
    with _cv:
        t = _tasks.get(int(tid))
        if t is None or t["worker"] != worker:
            if _running.get(worker) == int(tid):
                _running.pop(worker, None)
            return {"cancel": True}
        if t["state"] == "cancel":
            _tasks.pop(t["id"], None)
            if _running.get(worker) == t["id"]:
                _running.pop(worker, None)
            _cv.notify_all()
            return {"cancel": True}
        if t["state"] != "run":
            return {"cancel": True}
        t["seen"] = now
        info = _polls.get(worker)
        if info is not None:
            info["ts"] = now                    # během dlouhého skenu se worker neptá – hlášení průběhu = je tu dál
        try:
            if frac is not None:
                t["frac"] = max(0.0, min(1.0, float(frac)))
        except (TypeError, ValueError):
            pass
        return {"cancel": False}


def result(worker: str, tid: int, ok: bool, data: dict = None, error: str = "", returned: bool = False) -> dict:
    """Výsledek od workeru. ok=False (worker na zdroj nedosáhl, chybí nástroj, vrátil úlohu) → úloha se vrátí a ten
    worker ji už nedostane. ok=True = výsledek skenu (i prázdný – stejně jako u Manageru)."""
    logs = []
    try:
        return _result_locked(worker, tid, ok, data, error, returned, logs)
    finally:
        # S10 (2.16.0-dev.16, AUD-3.12h): zápis do logu (soubor) až po uvolnění zámku servisních úloh
        for m in logs:
            mc.append_manager_log(m)


def _result_locked(worker: str, tid: int, ok: bool, data, error: str, returned: bool, logs: list) -> dict:
    with _cv:
        if _running.get(worker) == int(tid):
            _running.pop(worker, None)
        t = _tasks.get(int(tid))
        if t is None or t["worker"] != worker or t["state"] not in ("run", "cancel"):
            _cv.notify_all()
            return {"ok": True, "accepted": False}
        if t["state"] == "cancel":
            _tasks.pop(t["id"], None)
            _cv.notify_all()
            return {"ok": True, "accepted": False}
        if not ok or not isinstance(data, dict):
            err = str(error or "?")
            if err == "no_access" and not returned:
                # worker nedosáhl na zdroj v Inputs (např. špatná cesta Inputs) – do logu první neúspěch s důvodem
                # a pak jedna věta o pauze, ne řádek za každou úlohu; po NOACC_LIMIT neúspěších po sobě servisní
                # úlohy na chvíli nedostane (P31)
                _noacc[worker] = _noacc.get(worker, 0) + 1
                if _noacc[worker] == 1:
                    logs.append(mc.T("svc_log_failed", worker, _label(t), err[:200]))
                if _noacc[worker] >= NOACC_LIMIT and _blocked.get(worker, 0) <= time.monotonic():
                    _blocked[worker] = time.monotonic() + NOACC_BLOCK_S
                    logs.append(mc.T("svc_log_noaccess", worker, int(NOACC_BLOCK_S // 60)))
            elif not returned:
                logs.append(mc.T("svc_log_failed", worker, _label(t), err[:200]))
            # S5 (2.16.0-dev.16, AUD-3.2): worker, který úlohu vrátil (začal převádět, aktualizuje se), ji smí dostat
            # znovu – dřív se vyřadil natrvalo a v režimu „Jen workery“ s jedním workerem sken čekal navždy
            _requeue_locked(t, worker, exclude=not returned)
            if returned:
                t["tries"] -= 1                 # vrácení kvůli převodu není chyba workeru
            return {"ok": True, "accepted": True}
        _noacc.pop(worker, None)
        _blocked.pop(worker, None)
        res = dict(data)
        res["by"] = worker
        t["result"] = res
        t["state"] = "done"
        _cv.notify_all()
        return {"ok": True, "accepted": True}


def reset_for_tests():
    with _cv:
        _tasks.clear()
        _polls.clear()
        _running.clear()
        _viewed.clear()
        _noacc.clear()
        _blocked.clear()
        for k in _counts:
            _counts[k] = 0
