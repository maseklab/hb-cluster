# ==============================================================================
# HB CLUSTER - SERVISNÍ ÚLOHY (service_tasks.py, 2.16.0-dev.6, náhledy 2.16.0-dev.7, rozdělování skenů 2.16.0-dev.19)
# ==============================================================================
"""
Servisní úlohy = krátké práce pro záložku Příprava, které místo Manageru udělá worker:
  - "scan"     – HandBrakeCLI --scan celého zdroje nebo jednoho titulu (soubor, DVD, ISO),
  - "bd_title" – titul Blu-ray s ověřením playlistu (při nesouladu worker sám přečísluje a naskenuje správný titul),
  - "frames"   – náhledy (2.16.0-dev.7, prep_frames.py): JPEG z vybraných míst titulu (worker_core.svc_frames),
  - "grain"    – měření zrna filmu (2.20.0-dev.1, prep_grain.py): jen čísla, žádné obrázky (worker_core.svc_grain),
  - "try"      – skutečný převod několika vteřin filmu pro náhled v editoru (2.20.0-dev.10, prep_frames.encoded, worker_core.svc_try),
  - "clip"     – ukázka se zvukem pro prohlížeč (2.20.0-dev.12, prep_frames.sample, worker_core.svc_clip),
  - "bench"    – krátký test rychlosti jednoho určitého workeru (2.19.0-dev.6, worker_tune.py, run_on): bez zdroje, jen když worker nic
    nedělá, bez ohledu na „Pomáhat s přípravou úloh“ a příjem úloh.
Manager čte strukturu disků sám (prep.py); sken (dekódování obrazu) dá workeru nebo ho udělá sám.

Kdo sken udělá (2.16.0-dev.19): ten, kdo ho podle odhadu dokončí nejdřív – počítají se volná místa i skeny, které už
běží (_plan_locked). Worker zvládne víc skenů najednou (počet posílá s dotazem: nejvýš 4, slabší počítač méně) i během
převodu; worker, který nepřevádí, má při podobném čase přednost. Manager se přidá, jen když tím sken skončí dřív
(větší dávka, pomalý nebo žádný worker). Odhad vychází z času posledních skenů (stroj × druh zdroje × převádí /
nepřevádí, _learn_locked), do té doby z výchozích časů BASE_S.

Pravidla:
- Nastavení → Příprava „Kde skenovat“ (AppState.prep_scan_where): auto (výchozí – workery i Manager podle odhadu) /
  fallback (workery; Manager, až když úlohu 30 s nikdo nevezme nebo žádný worker není) / workers (Manager nikdy, zdroj
  čeká na worker) / manager (jen Manager). „Skenů najednou na Manageru“ (prep_scan_parallel) 1 / 2 / 4.
- Náhled převezme Manager po 10 s (uživatel na něj čeká) – a hned, když žádný worker, který náhledy umí, není.
- Worker: verze ≥ 2.16.0-dev.6 a protokol 1 – starší worker se na servisní úlohy neptá, takže je nikdy nedostane;
  worker posílá druhy úloh, které umí (dev.6 jen sken), a náhledy navíc chtějí verzi ≥ 2.16.0-dev.7 (KIND_MIN_VERSION);
  volba workeru „Pomáhat s přípravou úloh“ (WorkerPolicy.svc_help): busy = i během převodu (výchozí), idle = jen když
  nepřevádí, off = ne; přímý přístup ke zdrojům (ne přes HTTP relay); u skenu stejná verze HandBrake jako Manager (jiná
  verze může dát jiná čísla stop) – náhledy dělá FFmpeg, ty verzi HandBrake nehlídají. Worker ≤ 2.16.0-dev.18 dělá
  jednu servisní úlohu po druhé. Omezení rozlišení workeru se na ně nevztahuje.
- Pozastavený worker (vypnutý příjem úloh, pozastavený cluster, režim NIGHT mimo svůj čas) jen s volbou
  „I při pozastavení“ (WorkerPolicy.svc_paused, výchozí vypnuto).
- Pořadí: zdroj otevřený v detailu (posledních 20 s), pak zaškrtnuté tituly, pak zbytek dávky; jinak podle pořadí.
- Worker hlásí průběh nejvýš po 5 s; po 20 s bez hlášení se úloha vrátí a ten worker ji už nedostane. Odhlášený worker
  (vypnutý počítač, ukončený program – worker_left) ji vrátí hned.
- Převody se nikdy nepřeruší ani nepozastaví: servisní úloha jen krátce dostane přednost (worker ji spouští s vyšší
  prioritou než převody); s volbou „jen když nepřevádí“ ji worker vrátí, jakmile začne převádět.

Modul nesahá na databázi ani na soubory – volby workeru mu předává main.py, výsledky i naučené časy ukládá prep.py.
Zámek _cv: pod ním se nevolá nic zvenku (should_stop, on_status, on_frac, local_fn) – prep volá places() a available()
se svým zámkem, opačné pořadí by vedlo k zablokování.
"""
import itertools
import statistics
import threading
import time
from collections import deque

import manager_core as mc

PROTO = 1                       # verze dohody Manager ↔ worker (worker posílá proto=1)
MIN_VERSION = "2.16.0-dev.6"
KINDS = ("scan", "bd_title", "frames", "bench", "grain", "roles", "try", "clip")
HB_KINDS = ("scan", "bd_title")                     # potřebují stejnou verzi HandBrake jako Manager
KIND_MIN_VERSION = {"frames": "2.16.0-dev.7", "bench": "2.19.0-dev.6", "grain": "2.20.0-dev.1", "roles": "2.20.0-dev.16", "try": "2.20.0-dev.16", "clip": "2.20.0-dev.12"}       # druh úlohy, který starší worker neumí (pojistka k seznamu druhů)
WHERE_MODES = ("auto", "fallback", "workers", "manager")
HELP_MODES = ("busy", "idle", "off")
LOCAL = ""                      # Manager v plánu a v naučených časech
LOCAL_SLOTS = (1, 2, 4)         # „Skenů najednou na Manageru“
MAX_SLOTS = 8                   # pojistka: víc úloh najednou worker nedostane, ať pošle cokoli
KIND_EACH = {"grain": 2, "roles": 1, "try": 2}   # měření celého filmu a krátké převody: kolik najednou na jednom workeru (převádějící jeden)
LIMIT_MAX = 12                  # pojistka: víc měření najednou Manager nezadá (každé čte z NASu jiný film)
TAKE_S = 30.0                   # úlohu nikdo nevzal → Manager (jen „fallback“)
# náhled: uživatel čeká – Manager ho převezme dřív; měření zrna spíš počká na worker; skutečný převod za worker nikdo neudělá, počká tedy, až doběhne jeho jiná ukázka
TAKE_S_KIND = {"frames": 10.0, "grain": 60.0, "roles": 90.0, "try": 180.0, "clip": 15.0}
WAIT_MAX_KIND = {"frames": 180.0, "clip": 180.0, "try": 180.0}   # „Jen workery“ a žádný worker náhled nevezme → po 3 min chyba (sken čeká dál)
LEASE_S = 20.0                  # worker 20 s nehlásí průběh → úloha se vrátí
LOST_S = 3.0                    # worker úlohu ve svém seznamu nemá (odpověď se k němu nedostala) → vrátit už po 3 s
POLL_FRESH_S = 15.0             # worker, který se ptal naposledy před víc než 15 s, se nepočítá
VIEW_S = 20.0                   # zdroj otevřený v detailu má přednost (web se ptá na detail co 2–5 s)
POLL_S = 3                      # doporučený interval dotazu workeru
POLL_HOT_S = 1                  # … když je co dělat nebo má někdo otevřenou záložku Příprava (2.16.0-dev.19)
POLL_IDLE_S = 15                # worker nic nedostane ani nedostane (volba vypnutá / Jen Manager)
HOT_S = 20.0                    # jak dlouho po posledním dotazu webu na Přípravu se workery ptají častěji
MAX_TRIES = 3                   # kolikrát úloha přejde na jiný worker, než ji udělá Manager / skončí chybou
NOACC_LIMIT = 2                 # worker 2× po sobě nedosáhl na zdroj v Inputs → servisní úlohy na chvíli nedostane
NOACC_BLOCK_S = 600.0           # (2.16.0-dev.14, P31) – 10 min; karta workeru řekne proč, do logu jedna věta

# Odhad délky skenu v sekundách, dokud ho neupřesní provoz (měření 15. 12. 2026: worker během převodu; Manager = NAS).
BASE_S = {"bd": 2.6, "uhd": 7.0, "dvd": 2.2, "f_hd": 2.6, "f_4k": 5.6, "frames": 3.0, "grain": 12.0, "roles": 25.0, "try": 15.0, "clip": 12.0}
BASE_OTHER_S = 3.0
OTHER_CLS = ("frames", "grain", "roles", "try", "clip")          # nejsou sken – z jejich časů se rychlost skenování neodhaduje
LOCAL_FACTOR = 2.0              # Manager bývá NAS – sken na něm trvá asi dvakrát déle
BUSY_FACTOR = 1.25              # převádějící worker proti témuž, když nepřevádí (jen když neznáme oba časy)
SLOW_PER_SCAN = 0.14            # každý další souběžný sken na stejném stroji ho zpomalí asi o 14 %
BUSY_PENALTY_S = 1.5            # o kolik musí být převádějící worker rychlejší než volný, aby sken dostal
LOCAL_PENALTY_S = 2.0           # … a Manager proti workerům (jeden sken má udělat worker, ne NAS)
TIMES_KEEP = 15                 # kolik posledních časů se pamatuje (medián)
TIMES_MAX_KEYS = 400
PLAN_TASKS = 64                 # kolik čekajících úloh plán rozděluje (dál by to na přidělení nic nezměnilo)

_cv = threading.Condition()
_seq = itertools.count(1)
_tasks = {}                     # id → úloha (dict)
_polls = {}                     # worker → poslední dotaz (viz poll)
_running = {}                   # worker → množina id úloh, které právě dělá
_local_run = {}                 # id úlohy, kterou dělá Manager → {"t0", "cls", "k"}
_viewed = {}                    # id zdroje → čas posledního otevření detailu
_noacc = {}                     # worker → počet „nemám přístup ke zdroji“ po sobě
_blocked = {}                   # worker → čas (monotonic), do kdy servisní úlohy nedostane
_counts = {"worker": 0, "local": 0, "returned": 0}
_times = {}                     # (stroj, druh zdroje, převádí) → poslední časy jednoho skenu v s (deque)
_web_ts = [-1e9]                # kdy se web naposledy ptal na záložku Příprava
_rev = [0]                      # zvýší se při každé změně úloh (platnost uloženého plánu)
_plan_cache = [None, 0.0, {}]
times_rev = [0]                 # zvýší se při každém naučeném čase (prep.py podle něj ukládá)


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


def note_web():
    """Někdo má otevřenou záložku Příprava – workery se chvíli ptají častěji, aby nové zdroje nečekaly na dotaz."""
    _web_ts[0] = time.monotonic()


def local_slots() -> int:
    """Skenů najednou na Manageru (Nastavení → Příprava)."""
    try:
        v = int(getattr(mc.AppState, "prep_scan_parallel", 2) or 2)
    except (TypeError, ValueError):
        v = 2
    return v if v in LOCAL_SLOTS else 2


def _changed_locked():
    _rev[0] += 1
    _cv.notify_all()


def _prio(t, now) -> int:
    v = _viewed.get(t["sid"])
    if v is not None and now - v <= VIEW_S:
        return 0
    return int(t["prio"])


def version_has(version: str, kind: str) -> bool:
    """Umí tahle verze workeru daný druh úlohy (podle čísla verze)?"""
    try:
        return mc._version_tuple(str(version or "")) >= mc._version_tuple(KIND_MIN_VERSION.get(kind, MIN_VERSION))
    except Exception:
        return False


def kind_ok(kind: str, info: dict) -> bool:
    """Umí worker tenhle druh úlohy? (posílá ho v seznamu druhů a má na něj dost novou verzi)"""
    if not kind:
        return True
    if kind not in (info.get("kinds") or ()):
        return False
    return kind not in KIND_MIN_VERSION or version_has(info.get("version"), kind)


def _worker_ok(name: str, info: dict, now: float, hb: str = None, kind: str = None) -> bool:
    """Může worker teď dostat servisní úlohu (bez ohledu na vyloučení u konkrétní úlohy)? hb = požadovaná verze
    HandBrake (jen sken; prázdná = bez požadavku), kind = druh úlohy, který musí umět."""
    if not info or now - info["ts"] > POLL_FRESH_S:
        return False
    if not info.get("ver_ok") or info.get("proto") != PROTO:
        return False
    if info.get("help") == "off" or not info.get("direct"):
        return False
    if any(_tasks[i]["kind"] == "bench" for i in _running.get(name, ()) if i in _tasks):      # test rychlosti nic nesmí rušit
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


# ------------------------------------------------------------------------------ odhad a plán (2.16.0-dev.19)
def slow(k) -> float:
    """Kolikrát déle trvá jeden sken, když jich na stejném stroji běží k najednou."""
    return 1.0 + SLOW_PER_SCAN * max(0.0, float(k) - 1.0)


def _learn_locked(name: str, cls: str, busy: bool, wall: float, k: float):
    """Zapamatuje čas skenu (přepočtený na jeden sken samotný)."""
    if not cls or wall <= 0:
        return
    key = (name, cls, bool(busy))
    dq = _times.pop(key, None) or deque(maxlen=TIMES_KEEP)
    dq.append(round(max(0.05, wall / slow(k)), 2))
    _times[key] = dq                               # naposledy použitý klíč na konci (nejstarší se zahodí první)
    while len(_times) > TIMES_MAX_KEYS:
        _times.pop(next(iter(_times)))
    times_rev[0] += 1


def _estimate_locked(name: str, cls: str, busy: bool) -> float:
    """Jak dlouho bude stroji trvat jeden sken tohoto druhu: medián posledních, jinak odvozený z jeho jiných skenů,
    jinak výchozí čas."""
    own = _times.get((name, cls, bool(busy)))
    if own:
        return statistics.median(own)
    base = BASE_S.get(cls, BASE_OTHER_S) * (LOCAL_FACTOR if name == LOCAL else 1.0)
    other = _times.get((name, cls, not busy))
    if other:
        m = statistics.median(other)
        return m * BUSY_FACTOR if busy else m / BUSY_FACTOR
    ratios = [statistics.median(v) / (BASE_S[c] * (LOCAL_FACTOR if name == LOCAL else 1.0))
              for (n, c, _b), v in _times.items() if n == name and c in BASE_S and c not in OTHER_CLS and v]
    if ratios and cls not in OTHER_CLS:
        return base * min(5.0, max(0.2, statistics.median(ratios)))
    return base


def export_times() -> list:
    with _cv:
        return [[n, c, bool(b), list(v)] for (n, c, b), v in _times.items()]


def import_times(rows):
    """Naučené časy z minulého běhu (prep.py je drží v /data/prep/scan_times.json)."""
    with _cv:
        for r in rows or []:
            try:
                n, c, b, v = r
                vals = [float(x) for x in v if 0 < float(x) < 3600][-TIMES_KEEP:]
            except (TypeError, ValueError):
                continue
            if vals and isinstance(n, str) and isinstance(c, str):
                _times.setdefault((n[:80], c[:20], bool(b)), deque(vals, maxlen=TIMES_KEEP))


def _each(kind: str, info: dict) -> int:
    """Kolik úloh tohoto druhu smí worker dělat najednou (KIND_EACH; ostatní druhy omezují jen místa)."""
    return 1 if info.get("busy") and kind in KIND_EACH else min(KIND_EACH.get(kind, MAX_SLOTS), info["slots"])


def _run_end_locked(name, t, now, k, est) -> float:
    """Kdy rozdělaný sken nejspíš skončí: podle hlášeného průběhu, jinak podle odhadu."""
    el = max(0.0, now - t["run_since"])
    if t["frac"] >= 0.2 and el > 1.0:
        return now + el * (1.0 - t["frac"]) / t["frac"]
    return max(now + 0.3, t["run_since"] + est(name, t["cls"], t["busy"]) * slow(k))


def _fits(name: str, info: dict, t: dict) -> bool:
    """Smí tenhle worker tuhle úlohu (vyloučený, verze HandBrake u skenu, druh úlohy)?"""
    return not t.get("only") and name not in t["excluded"] and (t.get("allow") is None or name in t["allow"]) and (not t["hb"] or info.get("hb") == t["hb"]) and kind_ok(t["kind"], info)


def _local_fits_locked(t: dict, now: float, mode: str) -> bool:
    """Smí sken udělat Manager? (náhledy se sem neplánují – Manager je převezme po 10 s, viz run)"""
    if t.get("only"):
        return True
    if t["kind"] not in HB_KINDS or mode == "workers":
        return False
    if mode in ("manager", "auto"):
        return True
    return now - t["since"] > TAKE_S or t["tries"] >= MAX_TRIES or \
        not any(_worker_ok(n, i, now) and _fits(n, i, t) for n, i in _polls.items())


def _plan_locked(now: float, polling: str = None) -> dict:
    """Rozdělí čekající úlohy: každá (v pořadí důležitosti) připadne tomu, kdo ji podle odhadu dokončí nejdřív.
    Vrací {id úlohy: (worker nebo LOCAL, kdy může začít)}. polling = worker, který se právě ptá (je tu hned)."""
    if polling is None and _plan_cache[0] == _rev[0] and abs(now - _plan_cache[1]) < 0.2:
        return _plan_cache[2]
    mode = where()
    wait = [t for t in _tasks.values() if t["state"] == "wait" and not t.get("to")]
    out = {}
    if wait:
        wait.sort(key=lambda t: (_prio(t, now), t["created"], t["id"]))
        memo = {}

        def est(name, cls, busy):
            k_ = (name, cls, bool(busy))
            if k_ not in memo:
                memo[k_] = _estimate_locked(name, cls, busy)
            return memo[k_]
        parts = []                                          # [jméno, info, kdy se uvolní která místa, přirážka, totéž pro druhy z KIND_EACH]
        if mode != "manager":
            for n, info in _polls.items():
                if not _worker_ok(n, info, now):
                    continue
                run_ = [_tasks[i] for i in _running.get(n, ()) if i in _tasks]
                if n == polling:
                    here = now
                else:
                    due = info["ts"] + info["poll_s"]       # kdy se má ozvat; když už měl, nejspíš přijde až později
                    here = due if due > now else now + (now - due) + 0.2
                ends = [_run_end_locked(n, t, now, len(run_), est) + 0.2 for t in run_]
                few = {}
                for k_ in KIND_EACH:
                    e_, m = sorted(e for t, e in zip(run_, ends) if t["kind"] == k_), _each(k_, info)
                    few[k_] = e_[-m:] if len(e_) >= m else [here] * (m - len(e_)) + e_
                parts.append([n, info, [here] * max(0, info["slots"] - len(run_)) + ends,
                              BUSY_PENALTY_S if info.get("busy") else 0.0, few])
        n_loc = len(_local_run)
        loc_ends = [max(now + 0.3, r["t0"] + est(LOCAL, r["cls"], False) * slow(n_loc)) for r in _local_run.values()]
        local = [LOCAL, {}, [now] * max(0, local_slots() - n_loc) + loc_ends, LOCAL_PENALTY_S if parts else 0.0, {}]
        for t in wait[:PLAN_TASKS]:
            best = None
            cands = [x for x in parts if x[2] and _fits(x[0], x[1], t)]
            if local[2] and _local_fits_locked(t, now, mode):
                cands.append(local)
            for x in cands:
                start = max(min(x[2]), min(x[4].get(t["kind"]) or (0.0,)))
                together = sum(1 for e in x[2] if e > start + 1e-6) + 1
                if x[0] != LOCAL:                           # místa, která teď čekají prázdná, sken nezpomalí
                    together = min(together, x[1]["slots"])
                end = start + est(x[0], t["cls"], bool(x[1].get("busy"))) * slow(together)
                if best is None or end + x[3] < best[0]:
                    best = (end + x[3], x, start, end)
            if best is None:
                continue
            _c, x, start, end = best
            for ends in (x[2], x[4].get(t["kind"])):
                if ends:
                    ends.remove(min(ends))
                    ends.append(end + (0.0 if x[0] == LOCAL else 0.2))
            out[t["id"]] = (x[0], start)
    if polling is None:
        _plan_cache[0], _plan_cache[1], _plan_cache[2] = _rev[0], now, out
    return out


def places(hb: str) -> int:
    """Kolik skenů najednou teď dokážou udělat workery a Manager – prep podle toho pouští skeny do fronty."""
    mode = where()
    if mode == "manager" or not hb:
        return local_slots()
    now = time.monotonic()
    with _cv:
        n = sum(i["slots"] for w, i in _polls.items() if _worker_ok(w, i, now, hb, "scan"))
    return n if mode == "workers" else n + local_slots()


def limit(kind: str, allow=None) -> int:
    """Kolik měření (druh z KIND_EACH) pustit najednou: kolik jich teď zvládnou workery, které ho umí (allow = jen tyhle). Bez workeru jedno, to udělá Manager.
    Víc jich v pořadí nečeká: po TAKE_S_KIND by je zbytečně převzal Manager."""
    if where() == "manager":
        return 1
    now = time.monotonic()
    with _cv:
        n = sum(_each(kind, i) for w, i in _polls.items() if (allow is None or w in allow) and _worker_ok(w, i, now, None, kind))
    return max(1, min(LIMIT_MAX, n))


class Gate:
    """Pustí dál nejvýš limit_fn() vláken najednou – počet se mění podle toho, kolik workerů je zrovna k dispozici (2.20.0-dev.17)."""

    def __init__(self, limit_fn):
        self._c, self._n, self._limit = threading.Condition(), 0, limit_fn

    def __enter__(self):
        with self._c:
            while self._n >= self._limit():
                self._c.wait(2.0)
            self._n += 1

    def __exit__(self, *_):
        with self._c:
            self._n -= 1
            self._c.notify_all()


def available(hb: str, exclude=(), kind: str = None) -> bool:
    """Je teď online aspoň jeden worker, který by úlohu mohl vzít (i když zrovna dělá jinou)?"""
    now = time.monotonic()
    with _cv:
        return any(_worker_ok(n, info, now, hb, kind) for n, info in _polls.items() if n not in exclude)


def worker_view(name: str, hb: str = "") -> dict:
    """Stav servisních úloh pro kartu workeru: ok = teď může pomáhat, why = proč ne (none = neptá se – starší verze
    nebo neběží, off, relay, hb = jiná verze HandBrake, paused, busy = převádí a smí jen když nepřevádí),
    task = id jedné z právě běžících úloh, n = kolik jich dělá."""
    now = time.monotonic()
    with _cv:
        info = _polls.get(name)
        ids = sorted(_running.get(name) or ())
        run_id = ids[0] if ids else 0
        run_kind = (_tasks.get(run_id) or {}).get("kind", "") if run_id else ""
    if not info or now - info["ts"] > POLL_FRESH_S:
        return {"ok": False, "why": "none", "task": 0, "kind": "", "n": 0}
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
                "task": run_id, "kind": run_kind, "n": len(ids)}
    return {"ok": not why, "why": why, "task": run_id, "kind": run_kind, "n": len(ids)}


def status() -> dict:
    """Přehled pro web a testy."""
    now = time.monotonic()
    with _cv:
        return {"where": where(), "waiting": sum(1 for t in _tasks.values() if t["state"] == "wait" and not t.get("to")),
                "waiting_kinds": sorted({t["kind"] for t in _tasks.values() if t["state"] == "wait" and not t.get("to")}),
                "running": {w: sorted(ids) for w, ids in _running.items() if ids}, "local": len(_local_run),
                "workers": sorted(n for n, i in _polls.items() if _worker_ok(n, i, now)),
                "counts": dict(_counts)}


# ------------------------------------------------------------------------------ strana Manageru (prep.py)
def run(kind: str, sid: int, rel: str, args: dict, prio: int, hb: str, should_stop=None, on_status=None,
        on_frac=None, local_fn=None, cls: str = "", only_local: bool = False, allow=None):
    """Udělá servisní úlohu na workeru, nebo zavolá local_fn() (Manager). Blokuje, dokud není výsledek.
    Vrací výsledek workeru (dict, klíč "by" = jméno workeru) nebo výsledek local_fn(); při zastavení {"cancelled": True}.
    on_status(stav, worker) – "queue" (čeká na volné místo), "wait" (žádný vhodný worker tu není, čeká se na něj),
    "worker" (dělá worker), "local" (dělá Manager). cls = druh zdroje pro odhad času (BASE_S).
    only_local = sken, který umí jen Manager (ISO z vlastní čtečky, 2.17.0-dev.8). allow = jen tyhle workery (skutečný převod v náhledu: ty,
    které mají potřebný kodér, 2.20.0-dev.10)."""
    def _status(st, w=None):
        if on_status:
            try:
                on_status(st, w)
            except Exception:
                pass

    def _local(tid=None):
        _status("local")
        t0 = time.monotonic()
        with _cv:
            _counts["local"] += 1
        res_ = None
        try:
            res_ = local_fn() if local_fn else {"cancelled": True}
            return res_
        finally:
            with _cv:
                k_end = len(_local_run)
                lr = _local_run.pop(tid, None)
                if lr is not None:
                    if _result_counts(res_):
                        _learn_locked(LOCAL, cls, False, time.monotonic() - t0, (lr["k"] + k_end) / 2.0)
                    _changed_locked()

    if kind not in KINDS or kind == "try" and allow is not None and not list(allow):       # skutečný převod, který teď žádný worker neumí: nečekat
        return _local()
    scan = kind in HB_KINDS
    hb = (hb or "") if scan else ""             # náhledy: verze HandBrake nerozhoduje (dělá je FFmpeg)
    take_s = TAKE_S_KIND.get(kind, TAKE_S)
    wait_max = WAIT_MAX_KIND.get(kind)
    if scan and not hb:                         # Manager verzi HandBrake nezná (nástroj chybí) – chybu ukáže jeho sken
        return _local()
    # Náhled: Manager hned s „Jen Manager“ nebo když žádný worker, který náhledy umí, není
    if not scan and (where() == "manager" or (where() != "workers" and not available(hb, kind=kind))):
        return _local()
    now = time.monotonic()
    with _cv:
        tid = next(_seq)
        t = {"id": tid, "kind": kind, "cls": str(cls or (kind if not scan else "")), "sid": int(sid), "rel": str(rel or ""),
             "args": dict(args or {}), "prio": int(prio), "hb": hb, "state": "wait", "worker": None, "since": now,
             "seen": now, "run_since": now, "busy": False, "k": 1, "excluded": set(), "result": None, "frac": 0.0,
             "tries": 0, "created": now, "only": bool(only_local), "allow": set(allow) if allow is not None else None}
        _tasks[tid] = t
        _changed_locked()
    first = True
    try:
        while True:
            go_local = False
            failed = False
            w_now = None
            frac = None
            lost_msg = ""
            none_fits = False
            # zastavení zjistit mimo zámek: should_stop bere zámek fronty Přípravy (prep), který drží vlákno skenu,
            # když se ptá na volná místa (places) – pod zámkem by se zablokovaly navzájem
            stop_now = False
            if should_stop is not None:
                try:
                    stop_now = bool(should_stop())
                except Exception:
                    stop_now = False
            with _cv:
                if t["state"] != "done" and not stop_now and not first:
                    _cv.wait(1.0)
                first = False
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
                    none_fits = not any(_worker_ok(n, i, now) and _fits(n, i, t) for n, i in _polls.items())
                    if scan:
                        who, start = _plan_locked(now).get(tid, (None, 0.0))
                        go_local = who == LOCAL and start <= now + 0.05 and len(_local_run) < local_slots()
                    elif mode == "manager" or (mode != "workers" and (
                            now - t["since"] > take_s or t["tries"] >= MAX_TRIES or none_fits)):
                        go_local = True
                    if not go_local and mode == "workers" and (
                            t["tries"] >= MAX_TRIES or (wait_max is not None and now - t["created"] > wait_max)):
                        failed = True
                    if go_local or failed:
                        _tasks.pop(tid, None)
                        if go_local and scan:
                            _local_run[tid] = {"t0": now, "cls": t["cls"], "k": len(_local_run) + 1}
                        _changed_locked()
                elif t["state"] == "run":
                    w_now = t["worker"]
                    frac = t["frac"]
            if lost_msg:
                mc.append_manager_log(lost_msg)
            if go_local:
                return _local(tid)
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
                _status("wait" if none_fits and mode == "workers" else "queue")
        with _cv:
            _counts["worker"] += 1
        return res
    finally:
        with _cv:
            if _tasks.get(tid) is t and t["state"] in ("done", "wait"):
                _tasks.pop(tid, None)
            _changed_locked()


def worker_can(worker: str, kind: str) -> bool:
    """Ptá se worker na servisní úlohy a umí tenhle druh?"""
    with _cv:
        i = _polls.get(worker)
        return bool(i and time.monotonic() - i["ts"] <= 2 * POLL_IDLE_S and i.get("ver_ok") and i.get("proto") == PROTO and kind_ok(kind, i))


def run_on(worker: str, kind: str, args: dict, should_stop, on_status=None, on_frac=None) -> dict:
    """Úloha pro jednoho určitého workera (krátký test rychlosti); čeká, až ji udělá nebo až should_stop() řekne dost. Když worker odejde
    nebo test vrátí, začne znovu. on_status("wait" / "worker", jméno) po každé změně."""
    now, last = time.monotonic(), None
    with _cv:
        tid = next(_seq)
        t = _tasks[tid] = {"id": tid, "kind": kind, "cls": "", "sid": 0, "rel": "", "args": dict(args or {}), "prio": 0, "hb": "", "state": "wait", "worker": None,
                           "since": now, "seen": now, "run_since": now, "busy": False, "k": 1, "excluded": set(), "result": None, "frac": 0.0, "tries": 0,
                           "created": now, "only": False, "to": worker}
        _changed_locked()
    try:
        while True:
            stop = should_stop()                            # mimo zámek (viz run)
            with _cv:
                if t["state"] == "done":
                    return t["result"]
                if stop:
                    _cancel_locked(t)
                    return {"ok": False, "err": "cancelled", "cancelled": True}
                if t["state"] == "run" and time.monotonic() - t["seen"] > LEASE_S:
                    _requeue_locked(t, t["worker"], exclude=False)
                if t["tries"] >= MAX_TRIES:
                    return {"ok": False, "err": "svc_failed"}
                st, frac = t["state"], t["frac"]
                _cv.wait(0.5)
            if on_frac:
                on_frac(frac if st == "run" else 0.0)
            if on_status and st != last:
                last = st
                on_status("worker" if st == "run" else "wait", worker)
    finally:
        with _cv:
            if _tasks.get(tid) is t:
                if t["state"] == "run":                     # nikdo už na výsledek nečeká, worker ať skončí (2.19.0-dev.7)
                    _cancel_locked(t)
                elif t["state"] != "cancel":
                    _tasks.pop(tid, None)
            _changed_locked()


def _result_counts(data) -> bool:
    """Počítá se čas tohoto skenu do odhadu? Jen povedený sken bez přečíslování titulů (to trvá několikrát déle)."""
    if not isinstance(data, dict) or data.get("cancelled") or data.get("numbering") or data.get("renumbered"):
        return False
    return bool(data.get("titles") or data.get("title") or data.get("tj") or data.get("frames") or data.get("p") or data.get("jpg"))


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
    _changed_locked()


def _drop_running(worker, tid):
    """Worker úlohu už nedělá (pod zámkem)."""
    ids = _running.get(worker)
    if ids is not None:
        ids.discard(tid)
        if not ids:
            _running.pop(worker, None)


def _requeue_locked(t, worker, exclude: bool = True):
    if worker:
        if exclude:
            t["excluded"].add(worker)
        _drop_running(worker, t["id"])
    t["state"] = "wait"
    t["worker"] = None
    t["since"] = time.monotonic()
    t["tries"] += 1
    t["frac"] = 0.0
    _changed_locked()


def _gc_locked(now):
    """Zrušené úlohy, které si worker nevyzvedl, a úlohy bez čekajícího vlákna (pojistka)."""
    for tid, t in list(_tasks.items()):
        if t["state"] == "cancel" and now - t["seen"] > LEASE_S:
            if t["worker"]:
                _drop_running(t["worker"], tid)
            _tasks.pop(tid, None)
    for w, ids in list(_running.items()):
        for tid in [i for i in ids if i not in _tasks]:
            _drop_running(w, tid)


def worker_left(worker: str):
    """Worker se odhlásil (vypnutý počítač, ukončený program): jeho úlohy hned vrátit, do dalšího dotazu tu není."""
    with _cv:
        _polls.pop(worker, None)
        for tid in list(_running.get(worker) or ()):
            t = _tasks.get(tid)
            if t is not None and t["state"] == "run":
                _requeue_locked(t, worker, exclude=False)
                t["tries"] -= 1                     # vypnutý počítač není chyba úlohy
            else:
                _tasks.pop(tid, None)
        _running.pop(worker, None)
        _changed_locked()


def forget_worker(worker: str):
    """Smazaný worker: i jeho naučené časy skenů."""
    worker_left(worker)
    with _cv:
        for k in [k for k in _times if k[0] == worker]:
            _times.pop(k, None)
        times_rev[0] += 1


# ------------------------------------------------------------------------------ strana workeru (main.py)
def poll(worker: str, version: str, proto: int, busy: bool, direct: bool, hb: str, night: bool, kinds,
         help_mode: str, help_paused: bool, enabled: bool, slots=None, running=None, clear: bool = True) -> dict:
    """Dotaz workeru. help_mode / help_paused / enabled = jeho volby z databáze (main.py), slots = kolik úloh zvládne
    najednou, running = id úloh, které právě dělá (oboje posílá worker od 2.16.0-dev.19; starší dělá jednu po druhé).
    clear = worker nemá podle databáze žádnou úlohu (jen kvůli testu rychlosti).
    Vrací úlohy, které má začít ("tasks"; starší worker čte jen první – "task")."""
    now = time.monotonic()
    help_mode = sanitize_help(help_mode)
    kinds = {k for k in (kinds or ()) if k in KINDS}
    try:
        n_slots = max(1, min(MAX_SLOTS, int(slots))) if slots is not None else 1
    except (TypeError, ValueError):
        n_slots = 1
    idle = where() == "manager" or help_mode == "off"
    info = {"ts": now, "ver_ok": version_ok(version), "version": str(version or "")[:40], "proto": int(proto or 0),
            "busy": bool(busy),
            "direct": bool(direct), "hb": str(hb or ""), "help": help_mode, "help_paused": bool(help_paused),
            "paused": bool((not enabled) or night or getattr(mc.AppState, "maintenance_mode", False)),
            "kinds": kinds, "slots": n_slots, "poll_s": POLL_S}
    out = {"task": None, "tasks": [], "help": help_mode, "help_paused": bool(help_paused), "poll_s": POLL_S, "proto": PROTO}
    with _cv:
        if idle:
            info["poll_s"] = POLL_IDLE_S
        elif _tasks or now - _web_ts[0] <= HOT_S:
            info["poll_s"] = POLL_HOT_S                 # je co skenovat, nebo se na Přípravu někdo dívá
        out["poll_s"] = info["poll_s"]
        _polls[worker] = info
        _gc_locked(now)
        if running is not None:
            # úloha, o které worker neví (odpověď s ní se k němu nedostala), jde hned zpět – ne až po LEASE_S
            for tid in [i for i in (_running.get(worker) or ()) if i not in running]:
                t = _tasks.get(tid)
                if t is not None and t["state"] == "run" and now - t["run_since"] > LOST_S:
                    _requeue_locked(t, worker, exclude=False)
        free = n_slots - len(_running.get(worker) or ())
        mine = next((t["id"] for t in _tasks.values() if t.get("to") == worker and t["state"] == "wait"), None)
        if mine is not None and not busy and kind_ok(_tasks[mine]["kind"], info):
            if not clear or _running.get(worker) or not info["ver_ok"] or info["proto"] != PROTO:
                return out                              # test rychlosti čeká, až worker dodělá, co má – nic dalšího mu nedávat
            take = [mine]
        elif free <= 0 or not _worker_ok(worker, info, now):
            return out
        else:
            plan = _plan_locked(now, polling=worker)
            take = [tid for tid, (who, start) in plan.items() if who == worker and start <= now + 0.05][:free]
        for tid in take:
            t = _tasks[tid]
            t["state"] = "run"
            t["worker"] = worker
            t["seen"] = t["run_since"] = now
            t["frac"] = 0.0
            t["busy"] = bool(busy)
            _running.setdefault(worker, set()).add(tid)
            t["k"] = len(_running[worker])
            out["tasks"].append({"id": t["id"], "kind": t["kind"], "rel": t["rel"], "args": dict(t["args"]),
                                 "yield_on_busy": help_mode == "idle" or t["kind"] == "bench", "lease_s": LEASE_S})
        if take:
            out["task"] = out["tasks"][0]
            _changed_locked()
        return out


def progress(worker: str, tid: int, frac=None) -> dict:
    """Hlášení průběhu (i bez změny = „žiju“). {"cancel": True} = úlohu ukončit (zrušená, vrácená, cizí)."""
    now = time.monotonic()
    with _cv:
        t = _tasks.get(int(tid))
        if t is None or t["worker"] != worker:
            _drop_running(worker, int(tid))
            return {"cancel": True}
        if t["state"] == "cancel":
            _tasks.pop(t["id"], None)
            _drop_running(worker, t["id"])
            _changed_locked()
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
        k_end = len(_running.get(worker) or ()) or 1
        _drop_running(worker, int(tid))
        t = _tasks.get(int(tid))
        if t is None or t["worker"] != worker or t["state"] not in ("run", "cancel"):
            _changed_locked()
            return {"ok": True, "accepted": False}
        if t["state"] == "cancel":
            _tasks.pop(t["id"], None)
            _changed_locked()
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
        if _result_counts(data):
            _learn_locked(worker, t["cls"], t["busy"], time.monotonic() - t["run_since"], (t["k"] + k_end) / 2.0)
        res = dict(data)
        res["by"] = worker
        t["result"] = res
        t["state"] = "done"
        _changed_locked()
        return {"ok": True, "accepted": True}


def reset_for_tests():
    with _cv:
        _tasks.clear()
        _polls.clear()
        _running.clear()
        _viewed.clear()
        _noacc.clear()
        _blocked.clear()
        _local_run.clear()
        _times.clear()
        _web_ts[0] = -1e9
        _changed_locked()
        for k in _counts:
            _counts[k] = 0
