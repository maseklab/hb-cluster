# ==============================================================================
# HB CLUSTER MANAGER - PRESET PODLE OBRAZU: MĚŘENÍ ZRNA (prep_grain.py, 2.20.0-dev.1)
# ==============================================================================
"""Příprava změří zrno filmu a podle něj vybere Analog, nebo Digital, případně posune RF (bod 8.68).

Měření   servisní úloha „grain“ (workers/worker_core.svc_grain) na workeru, jinak Manager v samostatném procesu (frames_local.py). Film: 12 míst
         rovnoměrně po celé délce, platí prostřední hodnota. Vyjde-li blízko hranice, za kterou by film dostal něco jiného, dalších 12 míst
         mezi nimi. Zdroj se jen čte.
Kdy      po načtení zdroje, u filmů, verzí filmu a dílů seriálů, kterým preset vybírá tabulka „Který preset kdy“. Bonusy ne (mají vlastní volbu).
         U seriálu stačí SERIES_N dílů ze série, celá série pak dostane jedno rozhodnutí.
Výsledek leží v mezipaměti skenu (data["grain"][titul]) a v poznámkách úlohy (notes["grain"], "ck" = otisk zdroje) – podle nich se pozná, co je
         hotové; změněný soubor se změří znovu.
Do fronty  u úlohy, které měření teprve vybere preset, počká odeslání na výsledek (notes["send"]) a úloha pak odejde sama. Čeká, dokud měření
         postupuje; když se SEND_WAIT_S nic nezmění, odejde s presetem podle roku a řekne to log. Otevření úlohy v editoru odeslání zruší.
Použití  prep_rules.kind_by_grain (stupně, druh a změna RF si uživatel upraví) → job_editor.default_preset_for. Dokud film změřený není, platí rok.
         Úlohu, na kterou uživatel sáhl, měření nikdy nezmění – jen u ní řekne, co by podle obrazu vyšlo.

Síla zrna = směrodatná odchylka ve stupních osmibitového jasu; "s" v rozlišení zdroje, "d" po zmenšení 4K na 1080p. Rozhoduje se podle „d“
(když je), aby hranice byly pro 4K a 1080p stejné."""
import json
import os
import statistics
import threading
import time

import manager_core as mc
import models
import prep
import prep_frames
import prep_rules as pr
import service_tasks as svc
from database import SessionLocal

VER = 1                                # stejná jako worker_core.GRAIN_VER
PLACES, EPISODE_PLACES = 12, 8
SERIES_N = 4                           # kolik dílů série se změří
EVERY_S = 20.0
SEND_WAIT_S = 900                      # tak dlouho počká odeslání do fronty, když měření nepostupuje (vypnuté workery, NAS neodpovídá)
VARIANTS = ("main", "cut", "episode")
ERR_TEXTS = ("read", "no_source", "no_picture", "no_duration", "ffmpeg_missing", "svc_failed")     # ostatní chyby: grain_err_failed
TEMP_ERR = ("read", "no_source", "timeout", "svc_failed", "local_failed", "failed")                  # může za to výpadek (NAS, worker), ne film
AGAIN_S, AGAIN_N = 1800.0, 3           # po takové chybě to zkusit znovu za půl hodiny, celkem nejvýš třikrát

_lock = threading.RLock()
_ev = threading.Event()
_stop = threading.Event()
_run = {}                              # (zdroj, titul) → {"st": wait / worker / local, "w": worker, "f": podíl, "since"}
_series = {}                           # (seriál, série) → {"s": síla, "n": kolik dílů}
_dead = set()                          # série, u kterých se nic změřit nepovedlo a znovu se to zkoušet nebude
_mains = {}                            # (zdroj, klíč titulu) s verzí 1080p → má film svou úlohu, na kterou uživatel nesáhl?
_started = [False]
_seen_ver = [None]                     # verze seznamu Přípravy, pro kterou už nebylo co dělat
_moved = [0.0]                         # kdy naposled nějaké měření postoupilo
_again_at = [0.0]                      # kdy zkusit znovu měření, které se nepovedlo kvůli výpadku (0 = žádné takové)


def enabled() -> bool:
    """Preset vybírá tabulka a měření je zapnuté. (HB_PREP_GRAIN=0 = starší regresní testy, které čekají preset podle roku)"""
    return os.environ.get("HB_PREP_GRAIN") != "0" and bool(getattr(mc.AppState, "prep_grain", True)) and str(getattr(mc.AppState, "prep_default_preset", "auto") or "auto") == "auto"


def rules() -> dict:
    return pr.grain_rules(getattr(mc.AppState, "prep_grain_rules", {}))


def by_year(year) -> tuple:
    """Druh obrazu podle roku filmu – pro stupně zrna, kde má rozhodnout on (prep_rules.kind_by_grain)."""
    return pr.kind_by_year(year, getattr(mc.AppState, "prep_year_rules", {}))


def strength(g):
    """Síla zrna pro rozhodnutí (v obraze 1080p), nebo None."""
    if not isinstance(g, dict) or g.get("v") != VER or g.get("s") is None:
        return None
    return float(g["d"] if g.get("d") is not None else g["s"])


def summary(points: list) -> dict:
    """Místa z měření → výsledek filmu: prostřední hodnota, rozptyl (čtvrtina míst pod lo, čtvrtina nad hi), podíl tmavých bloků, jas."""
    good = [p for p in points if isinstance(p, dict) and isinstance(p.get("s"), (int, float))]
    if not good:
        return {}
    main = sorted(float(p["d"] if p.get("d") is not None else p["s"]) for p in good)
    q = lambda x: main[min(len(main) - 1, int(x * len(main)))]  # noqa: E731
    out = {"v": VER, "s": round(statistics.median(float(p["s"]) for p in good), 2), "n": len(good), "lo": round(q(0.25), 2), "hi": round(q(0.75), 2),
           "k": round(statistics.median(float(p.get("k") or 0) for p in points if isinstance(p, dict)), 2),
           "y": round(statistics.median(float(p.get("y") or 0) for p in good), 1)}
    d = [float(p["d"]) for p in good if p.get("d") is not None]
    if len(d) >= max(1, len(good) // 2):
        out["d"] = round(statistics.median(d), 2)
    return out


def _ck(row) -> str:
    """Otisk zdroje (cesta, velikost, čas změny – klíč mezipaměti skenu): výsledek platí jen pro soubor, na kterém vznikl."""
    return str(row.cache_key or "")[:16]


def _series_key(row, variant: str, tinfo: dict):
    """(seriál, série) dílu – jen díly, u filmu None."""
    import job_editor as je
    g = je._episode_group(row, variant, tinfo or {})
    return (je.series_key({"show": g[0]}), int(g[1]) if str(g[1] if g[1] is not None else "").isdigit() else None) if g and g[0] else None


def measured(row, data: dict, title: int, variant: str = "main", tinfo: dict = None) -> dict:
    """Výsledek pro novou nebo přestavovanou úlohu: u dílu série rozhodnutí celé série, jinak vlastní měření titulu; {} = nezměřeno."""
    if not enabled() or variant not in VARIANTS + ("1080p",):
        return {}
    g = ((data or {}).get("grain") or {}).get(str(int(title or 0))) or {}
    k = _series_key(row, variant, tinfo)
    if k is not None:
        with _lock:
            x = _series.get(k)
        return dict(g if strength(g) is not None else {}, v=VER, s=x["s"], d=x["s"], sn=x["n"]) if x else {}
    return g if strength(g) is not None else {}


def own(data: dict, title: int) -> dict:
    """Vlastní měření titulu bez ohledu na to, čím se vybírá preset (odhady času)."""
    g = ((data or {}).get("grain") or {}).get(str(int(title or 0))) or {}
    return g if strength(g) is not None else {}


def decided(row, n: dict):
    """Síla zrna, podle které by úloha dostala preset (u dílu rozhodnutí celé série); None = neměřilo se, nebo se ještě neví."""
    if not enabled():
        return None
    k = _series_key(row, n.get("variant") or "main", n)
    if k is None:
        return strength(n.get("grain"))
    with _lock:
        x = _series.get(k)
    return x["s"] if x else None


# ------------------------------------------------------------------------------ co změřit
def _load():
    """[(id úlohy, zdroj, titul, stav, preset, poznámky)] načtených zdrojů a jejich řádky."""
    db = SessionLocal()
    try:
        rows = {r.id: r for r in db.query(models.PrepSource).filter(models.PrepSource.status == "ready").all()}
        items = db.query(models.PrepItem.id, models.PrepItem.source_id, models.PrepItem.title, models.PrepItem.status, models.PrepItem.preset_key, models.PrepItem.notes).all()
        db.expunge_all()
    finally:
        db.close()
    out = []
    for i, sid, t, st, pk, notes in items:
        if sid not in rows:
            continue
        try:
            n = json.loads(notes) if notes else {}
        except ValueError:
            n = {}
        out.append((i, sid, int(t or 1), st, pk or "", n if isinstance(n, dict) else {}))
    return rows, out


def _own(g, row) -> bool:
    """Je titul úlohy změřený (nebo se to nepovedlo a znovu se to zatím zkoušet nemá)?"""
    if not isinstance(g, dict) or g.get("v") != VER or g.get("ck") != _ck(row):
        return False
    return g.get("s") is not None or "err" in g and not 0 < again_at(g) <= time.time()


def again_at(g: dict) -> float:
    """Kdy nepovedené měření zkusit znovu; 0 = nikdy (chyba je v samotném filmu, nebo už se to zkoušelo dost)."""
    if g.get("err") not in TEMP_ERR or int(g.get("try") or 1) >= AGAIN_N:
        return 0.0
    return float(g.get("at") or 0) + AGAIN_S


def _spread(lst: list, n: int) -> list:
    """n prvků rovnoměrně z celého seznamu (díly ze začátku, prostředku i konce série)."""
    if n <= 0:
        return []
    return lst if len(lst) <= n else [lst[round(i * (len(lst) - 1) / max(1, n - 1))] for i in range(n)]


def plan_pass() -> int:
    """Projde rozpracované úlohy: co ještě není změřené, dá do práce, a hotová měření promítne do úloh. Vrací, kolik míst v práci."""
    if not enabled():
        return 0
    rows, items = _load()
    vals, waiting = {}, {}                 # série → {(zdroj, titul): síla}; série nebo titul → [(zdroj, titul, je to díl)]
    tries, later = {}, []                  # kolikrát se titul měřil bez úspěchu; kdy zkusit další
    shows, mains, small = set(), set(), set()
    for _i, sid, t, st, pk, n in items:
        v = n.get("variant") or "main"
        if v == "1080p" and st == "draft":
            small.add((sid, str(n.get("key") or "")))
        if v not in VARIANTS:
            continue
        if st == "draft" and _auto(n, pk):
            mains.add((sid, str(n.get("key") or "")))
        row, g = rows[sid], n.get("grain")
        k = _series_key(row, v, n)
        if k is not None:
            shows.add(k)
        if k is not None and strength(g) is not None:
            vals.setdefault(k, {})[sid, t] = strength(g)
        if st == "draft" and isinstance(g, dict) and "err" in g and g.get("ck") == _ck(row):
            tries[sid, t] = int(g.get("try") or 1)
            later += [x for x in (again_at(g),) if x > time.time()]
        if st == "draft" and not _own(g, row):
            lst = waiting.setdefault(k if k is not None else (sid, t), [])
            if (sid, t, k is not None) not in lst:
                lst.append((sid, t, k is not None))
    todo, most = [], svc.limit("grain")
    with _lock:
        busy = set(_run)
        _series.clear()
        _dead.clear()
        _dead.update(k for k in shows if k not in vals and k not in waiting)
        _mains.clear()
        _mains.update({k: k in mains for k in small})
        for k, v in vals.items():          # rozhodnutí série, až je změřeno dost dílů (nebo už není co měřit)
            if len(v) >= SERIES_N or not waiting.get(k):
                _series[k] = {"s": round(statistics.median(v.values()), 2), "n": len(v)}
        for k, lst in waiting.items():
            free = [x for x in lst if x[:2] not in busy]
            todo += _spread(free, SERIES_N - len(vals.get(k, ())) - (len(lst) - len(free))) if lst[0][2] else free
        for x in todo[:max(0, 4 * most - len(_run))]:
            _run[x[:2]] = {"st": "wait", "w": "", "f": 0.0, "try": tries.get(x[:2], 0) + 1}
            threading.Thread(target=_measure, args=x, name="prep-grain", daemon=True).start()
            busy.add(x[:2])
    _again_at[0] = min(later, default=0.0)
    apply_all(rows, items)
    send_waiting()
    return len(busy)


_slots = svc.Gate(lambda: svc.limit("grain"))         # filmů najednou: svc.KIND_EACH na workeru, Manager sám nejvýš jeden (prep_frames.run_local)


def _spec(sid: int, title: int) -> dict:
    """Údaje titulu pro měření (jako u náhledů): cesta, druh, délka, rozměry, prokládání."""
    import job_editor as je
    db = SessionLocal()
    try:
        row = db.query(models.PrepSource).filter(models.PrepSource.id == int(sid)).first()
        if row is None or row.status != "ready":
            return {"error": "not_ready"}
        db.expunge(row)
    finally:
        db.close()
    data = prep.cache_load(row.cache_key or "") or {}
    g = (data.get("grain") or {}).get(str(int(title)))
    if strength(g) is not None:
        return {"done": g}
    key = je.title_key_of(data, title) or f"t{int(title)}"
    spec = prep_frames.spec_for_title(sid, key)
    if spec.get("error"):
        spec = prep_frames.spec_for_title(sid, f"t{int(title)}")
    return spec


def _year(spec: dict):
    """Rok filmu z názvu zdroje (stejně jako výchozí preset)."""
    import job_editor as je
    return next((y for y in (je.year_from_name(x) for x in (spec.get("name"), spec.get("rel"))) if y), None)


def _positions(dur: float, n: int, second: bool = False) -> list:
    """n míst rovnoměrně mezi 6 a 90 % délky (úvodní loga a závěrečné titulky ne); second = místa mezi nimi."""
    step = 0.84 / n
    return [round(dur * (0.06 + step * (i + (1.0 if second else 0.5))), 2) for i in range(n)]


def _measure(sid: int, title: int, episode: bool):
    k = (sid, title)
    out = {}
    try:
        with _slots:
            if _stop.is_set() or not enabled():
                return
            spec = _spec(sid, title)
            if spec.get("done"):                   # titul už změřený je (další úloha téhož titulu, úloha založená znovu)
                out = spec["done"]
                return
            if spec.get("error"):
                out = {} if spec["error"] == "not_ready" else {"v": VER, "err": str(spec["error"])[:40]}
                return
            geo = spec.get("geo") or {}
            if not (geo.get("w") and geo.get("h")):
                out = {"v": VER, "err": "no_size"}
                return
            n, pts, res, by = EPISODE_PLACES if episode else PLACES, [], {}, ""
            for second in (False, True):
                args = {"v": VER, "src_kind": spec["src_kind"], "positions": _positions(float(spec["dur"]), n, second), "w": int(geo["w"]), "h": int(geo["h"]),
                        "interlaced": bool(spec.get("interlaced")), "title": int(spec.get("title") or 0), "playlist": int(spec["playlist"] if spec.get("playlist") is not None else -1)}

                def _status(st, w):
                    with _lock:
                        if k in _run:
                            _run[k].update(st="worker" if st == "worker" else ("local" if st == "local" else "wait"), w=w or "")

                def _frac(x, second=second):
                    _moved[0] = time.time()
                    with _lock:
                        if k in _run:
                            _run[k]["f"] = max(_run[k]["f"], 0.5 + 0.5 * x if second else x)
                res = svc.run("grain", sid, spec["rel"], args, 3, "", should_stop=_stop.is_set, on_status=_status, on_frac=_frac,
                              local_fn=lambda a=args: prep_frames.run_local(a, spec["abs"], should_stop=_stop.is_set, kind="grain"))
                res = res if isinstance(res, dict) else {}
                if res.get("cancelled") or res.get("err") == "cancelled":
                    return
                by = str(res.get("by") or by)
                pts += [p for p in res.get("p") or [] if isinstance(p, dict)]
                out = summary(pts)
                if not out or second or episode or not pr.grain_near_edge(strength(out), rules(), by_year(_year(spec))):
                    break
                with _lock:
                    if k in _run:
                        _run[k]["f"] = 0.5
            out = dict(out, by=by[:80]) if out else {"v": VER, "err": str(res.get("err") or "no_picture")[:40], "detail": str(res.get("detail") or "")[:200]}
            if out.get("err"):
                mc.append_manager_log(mc.T("grain_log_failed", spec.get("name") or spec["rel"], mc.T("grain_err_" + (out["err"] if out["err"] in ERR_TEXTS else "failed"))))
    except Exception as e:
        mc.logger.error(f"prep grain {sid}/{title}: {e}", exc_info=True)
        out = {"v": VER, "err": "failed", "detail": str(e)[:200]}
    finally:
        ok = True
        try:
            if out.get("err"):
                with _lock:
                    out = dict(out, at=int(time.time()), **{"try": (_run.get(k) or {}).get("try", 1)})
            if out:
                _store(sid, title, out)
        except Exception as e:
            ok = False
            mc.logger.error(f"prep grain {sid}/{title}: {e}", exc_info=True)
        with _lock:
            _run.pop(k, None)
        _moved[0] = time.time()
        _seen_ver[0] = None
        if ok:                                     # výsledek se neuložil → zkusit až v dalším kole, ne hned
            _ev.set()


def _store(sid: int, title: int, g: dict):
    """Výsledek do mezipaměti skenu a do všech úloh titulu: poznámky, u rozpracovaných i úloha sama (pro odhady času)."""
    import job_editor as je
    db = SessionLocal()
    try:
        row = db.query(models.PrepSource).filter(models.PrepSource.id == int(sid)).first()
        if row is None:
            return
        db.expunge(row)
    finally:
        db.close()
    g = dict(g, ck=_ck(row))
    if g.get("s") is not None and row.cache_key:
        prep.cache_update(row.cache_key, lambda d: d.setdefault("grain", {}).__setitem__(str(int(title)), g))
    with je._tx() as db:
        for d in db.query(models.PrepItem).filter(models.PrepItem.source_id == int(sid), models.PrepItem.title == int(title)).all():
            n = je._notes(d)
            n["grain"] = g
            d.notes = json.dumps(n, ensure_ascii=False)
            if d.status == "draft" and strength(g) is not None:
                item = json.loads(d.payload or "{}")
                je.grain_mark(item, g)
                d.payload = json.dumps(item, ensure_ascii=False)
    prep.ENGINE.bump()


# ------------------------------------------------------------------------------ promítnutí do úloh
TABLE_REASONS = ("year", "table", "no_year", "sd", "table_manual", "grain")


def _untouched(n: dict) -> bool:
    """Uživatel úlohu neměnil ani nepotvrdil. rv_hold = prošel ji, ještě než byl film změřený: preset podle roku tím nepotvrdil."""
    return not any(n.get(x) for x in ("manual", "name_manual", "again", "fork_of")) and (not n.get("reviewed") or bool(n.get("rv_hold")))


def _auto(n: dict, pk: str) -> bool:
    """Úloha, kterou založil Manager a uživatel ji nezměnil: preset vybrala tabulka."""
    d = n.get("default") or {}
    return _untouched(n) and str(d.get("key") or "") == pk and d.get("reason") in TABLE_REASONS


def holds(row, n: dict, pk: str, title: int = 0):
    """Vybere téhle úloze preset teprve měření? (film se měří nebo teprve bude) – odeslání do fronty na to počká. "roles" = preset už má, jen se
    ještě porovnává zvuk a komentáře se mají vynechat (prep_roles)."""
    import prep_roles
    return _holds(row, n, pk) or ("roles" if prep_roles.holds(row.id, title, n) else False)


def _holds(row, n: dict, pk: str) -> bool:
    v, d = n.get("variant") or "main", n.get("default") or {}
    if not enabled() or v not in VARIANTS + ("1080p",) or not (_untouched(n) and d.get("reason") in TABLE_REASONS if v == "1080p" else _auto(n, pk)):
        return False
    if v == "1080p":                                   # preset dostane podle filmu; když film svou úlohu nemá nebo na ni uživatel sáhl, není na co čekat
        with _lock:
            if not _mains.get((row.id, str(n.get("key") or "")), True):
                return False
    k = _series_key(row, v, n)
    if k is not None:
        with _lock:
            x, dead = _series.get(k), k in _dead
        return not dead if x is None else [d.get("by"), d.get("s")] != ["grain", round(x["s"], 2)]       # rozhodnuto, jen se to ještě nepromítlo do tohohle dílu
    g = n.get("grain")
    return not _own(g, row) or (strength(g) is not None and d.get("by") != "grain")


def send_waiting():
    """Úlohy, které uživatel poslal do fronty před změřením: jakmile mají preset podle zrna (nebo čekají moc dlouho), odešlou se."""
    import job_editor as je
    db = SessionLocal()
    try:
        items = db.query(models.PrepItem).filter(models.PrepItem.status == "draft", models.PrepItem.notes.like('%"send"%')).order_by(models.PrepItem.id).all()
        rows = {r.id: r for r in db.query(models.PrepSource).filter(models.PrepSource.id.in_({d.source_id for d in items})).all()} if items else {}
        db.expunge_all()
    finally:
        db.close()
    sent = []
    for d in items:
        n = je._notes(d)
        w, row = n.get("send"), rows.get(d.source_id)
        if not isinstance(w, dict) or row is None:
            continue
        held = holds(row, n, d.preset_key or "", int(d.title or 1))
        if held and time.time() - max(float(w.get("t") or 0), _moved[0]) < SEND_WAIT_S:
            continue
        if not je.send_asked(d.id):                        # uživatel to mezitím zrušil
            continue
        r = je.draft_queue(d.id, force=bool(w.get("force")), log=False)
        if r.get("ok"):
            sent.append((r["job_id"], r.get("name") or row.name))
            if held is True:
                mc.append_manager_log(mc.T("grain_log_late", r.get("name") or row.name, SEND_WAIT_S // 60))
        else:                                             # mezitím se něco změnilo (stejný název ve frontě…) – rozhodne uživatel
            je.send_mark(d.id, None)
            mc.append_manager_log(mc.T("grain_log_send_failed", row.name))
    if sent:
        mc.log_user_job_action("prep_log_queued_n", sent)
        prep.ENGINE.bump()


def apply_all(rows=None, items=None) -> int:
    """Hotová měření → úlohy: preset a RF u nedotčených, u ostatních jen údaj. Volá se i po změně hranic v Nastavení."""
    import job_editor as je
    if rows is None:
        rows, items = _load()
    R, done, on = rules(), [], enabled()
    with je.batch():
        for i, sid, _t, st, pk, n in items:
            v = n.get("variant") or "main"
            if st != "draft" or v not in VARIANTS or not _auto(n, pk):
                continue
            k, d = _series_key(rows[sid], v, n), n.get("default") or {}
            with _lock:
                x = _series.get(k) if k is not None else None
            s = (x["s"] if x else None if k is not None else strength(n.get("grain"))) if on else None
            if s is None:
                if on or d.get("by") != "grain":              # nezměřeno: zůstává podle roku; měření vypnuté: zpátky podle roku
                    continue
            else:
                want = pr.kind_by_grain(s, R, by_year(d.get("year")))
                if [d.get(q) for q in ("by", "kind", "lvl", "rf", "s")] == ["grain", want["kind"], want["lvl"], want["rf"], round(s, 2)]:
                    continue
            r = je.draft_rebuild(i, preset_key="", auto=True)
            if r.get("ok", True) and not r.get("error"):
                done.append((i, sid, str(n.get("key") or "")))
        for i, sid, key in done:
            _sync_1080p(i, sid, key, items)
    if done:
        prep.ENGINE.bump()
    return len(done)


def _sync_1080p(main_id: int, sid: int, key: str, items):
    """Verze 1080p k úloze, které měření změnilo preset: týž druh obrazu a změna RF jako film (jen když na ni uživatel nesáhl)."""
    import job_editor as je
    mine = [i for i, s2, _t, st, _pk, n in items if s2 == sid and st == "draft" and n.get("variant") == "1080p" and str(n.get("key") or "") == key and _untouched(n)]
    if not mine:
        return
    with je._tx() as db:
        m = db.query(models.PrepItem).filter(models.PrepItem.id == int(main_id)).first()
        pk, dflt = (m.preset_key or "", je._notes(m).get("default")) if m is not None else ("", None)
        for d in db.query(models.PrepItem).filter(models.PrepItem.id.in_(mine)).all() if pk else ():
            n = je._notes(d)
            n["default"] = dflt
            d.notes = json.dumps(n, ensure_ascii=False)
    if pk:
        for i in mine:
            je.draft_rebuild(i, preset_key=pk, why=dflt, auto=True)


def year_matters():
    """Hranice roku, když podle něj některý stupeň zrna vybírá; jinak None."""
    return pr.year_rules(getattr(mc.AppState, "prep_year_rules", {}))["analog_until"] if "year" in rules()["kind"] else None


def rules_changed():
    """Uživatel změnil hranice nebo měření zapnul či vypnul: přepočítat nedotčené úlohy (v jiném vlákně – běží uvnitř zápisu Nastavení)."""
    def run():
        time.sleep(1.0)
        try:
            apply_all()
        except Exception as e:
            mc.logger.error(f"prep grain rules: {e}", exc_info=True)
        trigger()
    threading.Thread(target=run, name="prep-grain-rules", daemon=True).start()


def retry_failed(ids, all_flag: bool = False):
    """Načíst znovu: nepovedené měření zkusit znovu. Povedené platí dál, dokud se soubor nezmění."""
    import job_editor as je
    with je._tx() as db:
        q = db.query(models.PrepItem).filter(models.PrepItem.status == "draft", models.PrepItem.notes.like('%"err"%'))
        for d in q.all():
            n = je._notes(d)
            if (all_flag or d.source_id in ids) and (n.get("grain") or {}).get("err"):
                n.pop("grain")
                d.notes = json.dumps(n, ensure_ascii=False)
    trigger()


def trigger():
    """Přibyly úlohy – nečekat na další kolo."""
    _seen_ver[0] = None
    _ev.set()


def live() -> dict:
    """Co se právě měří, pro web: {"zdroj:titul": {"st", "w", "f"}}."""
    with _lock:
        return {f"{sid}:{t}": {"st": x["st"], "w": x["w"], "f": round(x["f"], 2)} for (sid, t), x in _run.items()}


# ------------------------------------------------------------------------------ vlákno
def _loop():
    _stop.wait(4.0)
    while not _stop.is_set():
        try:
            ver = prep.ENGINE.live()["ver"]
            if enabled() and (_seen_ver[0] != ver or _run or 0 < _again_at[0] <= time.time()):
                _seen_ver[0] = ver
                plan_pass()
            else:                                      # měření vypnuté: co na něj nebo na porovnání zvuku (prep_roles) čekalo s odesláním, odejde
                send_waiting()
        except Exception as e:
            mc.logger.error(f"prep grain: {e}", exc_info=True)
        _ev.wait(EVERY_S)
        _ev.clear()


def start():
    if _started[0]:
        return
    _started[0] = True
    _stop.clear()
    threading.Thread(target=_loop, name="hb-prep-grain", daemon=True).start()


def stop():
    _stop.set()
    _ev.set()
