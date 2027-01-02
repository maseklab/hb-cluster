# ==============================================================================
# HB CLUSTER MANAGER - VELIKOST SOUBORU PODLE UKÁZEK (size_test.py, 2.20.0-dev.16)
# ==============================================================================
"""Jak velký bude hotový soubor: worker převede krátké ukázky z celého filmu s nastavením úlohy (servisní úloha „try“ bez obrázku), z nich je
datový tok obrazu, a přičte se zvuk a titulky, které úloha opravdu ponese. Víc vyzkoušených nastavení stojí vedle sebe v tabulce (bod 8.74).

Místa     mřížka po 1/22 filmu (místa k/11 jsou zároveň náhledy editoru) a k ní začátek a konec, kde titulky filmu zaberou málo – bez nich
          vychází odhad o 3 % vyšší. Každé místo váží podle toho, jak velký kus filmu zastupuje (weights), takže jde počítat i z nedokončeného
          měření. Na 346 hotových filmech (skutečný průběh datového toku z rejstříku MKV) je obraz z 12 míst vedle nejvýš o 17 % u osmi
          filmů z deseti, z 23 míst o 12 %, ze 43 o 7 %; celý soubor se zvukem asi o 40 % méně. Rozsah v tabulce platí u víc než 8 filmů z 10.
Zvuk      kopírovaná stopa: údaje mkvmerge ve zdroji (přesně), jinak změřené pakety ve stejných místech, jinak obvyklá hodnota pro formát.
          Převáděná stopa podle svého datového toku. Zvuk a titulky dělají v hotovém souboru běžně 20–70 %, bez nich by odhad neřekl nic.
Srovnání  další nastavení stačí zkusit na méně místech: velikost se bere jako poměr k nejlíp změřenému řádku na společných místech.
Obraz     každá ukázka se porovná se zdrojem (2.20.0-dev.22): kolik slabé kresby a zrna v ní zůstalo, zvlášť v tmavých místech, a jak by na tom byl
          současný preset s jiným RF. Jen ve stejných místech, jinak by rozhodovalo, kterou scénu ukázka zachytila.
Kdo       jen worker, Manager nikdy nepřevádí. Měří se dál i po zavření editoru, výsledky zůstávají v databázi (size_tests) i pro příště.
Použití   state() a act() pro web, known() pro odhad v Přípravě, check_done() porovná odhad s hotovým souborem v logu."""
import copy
import hashlib
import json
import math
import os
import re
import threading
import time

import addons as ad
import hb_catalog as hc
import manager_core as mc
import models
import prep_frames as pf
import prep_rules as pr
import service_tasks as svc
from database import SessionLocal

EDITOR = [5, 1, 9, 3, 7, 2, 8, 4, 6, 10]                       # k/11 – v pořadí, aby i první místa pokryla celý film
ENDS = ["a", "z"]
ODD = [11, 1, 21, 7, 15, 3, 19, 9, 13, 5, 17]                  # k/22 mezi nimi
MORE = list(range(3, 42, 2))                                   # k/44 – Zpřesnit
POS = {**{f"e{k}": k / 11 for k in EDITOR}, "a": 1 / 44, "z": 43 / 44, **{f"o{k}": k / 22 for k in ODD}, **{f"x{k}": k / 44 for k in MORE}}
LEVELS = ([f"e{k}" for k in EDITOR] + ENDS, [f"o{k}" for k in ODD], [f"x{k}" for k in MORE])       # 12, 23 a 43 míst
T80 = (0, 3.08, 1.89, 1.64, 1.53, 1.48, 1.44, 1.42, 1.40, 1.38, 1.37, 1.36, 1.36, 1.35, 1.34, 1.34, 1.33, 1.33, 1.33, 1.33)         # Studentovo rozdělení, 80 %
ERR_MAX = 3                                                    # po kolika neúspěšných místech měření skončí
ROWS_MAX = 12                                                  # nastavení u jednoho filmu, nejstarší vypadne
KEEP_DAYS = 365
AU_ENOUGH = 10                                                 # z kolika míst se bere datový tok zvuku
# obvyklý datový tok kopírované stopy (kb/s), když ho zdroj neříká a změřit nejde: podle formátu a počtu kanálů (do 2, do 6, víc)
TYPICAL = {"dtshd_ma": (1600, 3500, 4300), "truehd": (1500, 3200, 4300), "dtshd_hra": (2000, 2300, 3000), "flac": (650, 2400, 3300), "alac": (700, 2500, 3400),
           "dts": (768, 1509, 1509), "eac3": (224, 640, 768), "ac3": (192, 448, 640), "aac": (160, 384, 512), "other": (192, 448, 640)}
SUB_BYTES = {"pgs": 23e6, "vob": 2e6, "text": 8e4}             # běžné titulky na celý film

_lock = threading.RLock()
_runs = {}                       # (film, otisk nastavení) → běžící měření
_films = {}                      # film → {"rows": {otisk: řádek}, "au": {…}} – obsah databáze; zápis jde mimo _lock
_index = {}                      # (cesta v Inputs, titul, část filmu) → film (poslední měřený)
_seen = {}                       # (film, otisk) → místa z náhledu editoru, jejichž nastavení v tabulce ještě není
_busy = [0]                      # kolik míst se zrovna měří (vlákna)
_stop = threading.Event()


# ------------------------------------------------------------------------------ výpočet
def weights(ids) -> dict:
    """{místo: jak velký kus filmu zastupuje} – hranice uprostřed mezi sousedními místy, krajní až na začátek a konec."""
    p = sorted(ids, key=lambda x: POS[x])
    q = [0.0] + [(POS[a] + POS[b]) / 2 for a, b in zip(p, p[1:])] + [1.0]
    return {x: q[i + 1] - q[i] for i, x in enumerate(p)}


def _spread(vals: list, w: list, mean: float) -> float:
    """Na obě strany v poměru k průměru: v téhle mezi je skutečnost u osmi filmů z deseti."""
    n = len(vals)
    if n < 2 or mean <= 0:
        return 0.6
    s = math.sqrt(sum(a * (v - mean) ** 2 for a, v in zip(w, vals)) * n / (n - 1))
    eff = 1.0 / sum(a * a for a in w)
    return T80[min(len(T80) - 1, max(1, int(eff) - 1))] * s / math.sqrt(eff) / mean


def estimate(places: dict) -> tuple:
    """{místo: [kb/s, …]} → (průměrný datový tok obrazu v kb/s, odchylka v poměru k němu, z kolika míst)."""
    v = {k: float(x[0]) for k, x in (places or {}).items() if k in POS and x and float(x[0] or 0) > 0}
    if not v:
        return 0.0, 0.0, 0
    w = weights(v)
    ks = list(v)
    m = sum(w[k] * v[k] for k in ks)
    return m, min(0.9, _spread([v[k] for k in ks], [w[k] for k in ks], m)), len(ks)


def relative(places: dict, base: dict) -> tuple:
    """Kolikrát je obraz větší než u jiného nastavení, na místech, která mají obě → (poměr, odchylka, kolik míst); málo společných = (0, 0, n)."""
    ks = [k for k in places or {} if k in POS and k in (base or {}) and float(places[k][0] or 0) > 0 and float(base[k][0] or 0) > 0]
    if len(ks) < 4:
        return 0.0, 0.0, len(ks)
    w = weights(ks)
    a, b = sum(w[k] * places[k][0] for k in ks), sum(w[k] * base[k][0] for k in ks)
    r = a / b
    # odchylka poměru: o kolik se místa od společného poměru liší, vážené tím, kolik dat nesou
    d = [(places[k][0] - r * base[k][0]) * w[k] for k in ks]
    n = len(ks)
    return r, min(0.5, 1.38 * math.sqrt(sum(x * x for x in d) * n / (n - 1)) / a), n


def sizes(rows: list) -> dict:
    """{otisk: (kb/s obrazu, odchylka, míst)}. Řádek s nejvíc místy je základ, ostatní se k němu vztahují na společných místech."""
    own = {r["sig"]: estimate(r["v"]) for r in rows}
    base = max((r for r in rows if own[r["sig"]][2]), key=lambda r: own[r["sig"]][2], default=None)
    out = {}
    for r in rows:
        m, h, n = own[r["sig"]]
        if base is not None and r is not base and n:
            q, hq, c = relative(r["v"], base["v"])
            if q > 0 and c >= min(n, 4):
                bm, bh, _bn = own[base["sig"]]
                m, h = bm * q, min(0.9, math.hypot(bh, hq))               # dolní mez nesmí vyjít záporná
        out[r["sig"]] = (m, h, n)
    return out


# ------------------------------------------------------------------------------ obraz: kolik toho ze zdroje zůstane (2.20.0-dev.22)
QUAL_COMMON, QUAL_BLOCKS = 4, 200                              # z kolika společných míst a bloků se dá něco říct
RF_DB = {"x265": 0.45, "x264": 0.55, "svt_av1": 0.25}          # o kolik dB klesne věrnost na stupeň RF, dokud u filmu nejsou změřená dvě různá RF


def _quals(r: dict) -> dict:
    return {p: x[2] for p, x in (r.get("v") or {}).items() if p in POS and len(x) > 2 and x[2]}


def _shares(v: dict, ks) -> dict:
    """Průměr přes místa: {"g" zrno, "k" slabá kresba, "d" slabá kresba v tmavých místech} v procentech zdroje, "f" vyhlazeno v procentech obrazu; bez čísla,
    když je toho málo."""
    w, o = weights(ks) if ks else {}, {}
    for key, i in (("g", 1), ("k", 3), ("d", 5), ("f", 7)):
        if all(len(v[p]) > i + 1 for p in ks) and sum(v[p][i + 1] for p in ks) >= QUAL_BLOCKS:
            o[key] = 100.0 * sum(w[p] * v[p][i + 1] * v[p][i] for p in ks) / sum(w[p] * v[p][i + 1] for p in ks)
    return o


def _better(a: dict, b: dict) -> tuple:
    """O kolik dB je a věrnější než b na společných místech → (dB, kolik míst)."""
    ks = [p for p in a if p in b]
    if len(ks) < QUAL_COMMON:
        return 0.0, len(ks)
    w = weights(ks)
    return sum(w[p] * (a[p][0] - b[p][0]) for p in ks), len(ks)


def quality(rows: list, cur: str) -> dict:
    """{otisk: {"k", "d", "g" kolik procent slabé kresby (celkem, v tmavých místech) a zrna zůstane, "f" na kolika procentech obrazu zmizí i jemný šum (hrozí
    pruhování), "n" z kolika míst, "rf" jakému RF současného nastavení se řádek vyrovná – jen u řádků, které se neliší jenom tím RF}}."""
    Q = {r["sig"]: _quals(r) for r in rows}
    ref = next((r for r in rows if r["sig"] == cur and Q[cur]), None) or max((r for r in rows if Q[r["sig"]]), key=lambda r: len(Q[r["sig"]]), default=None)
    if ref is None:
        return {}
    fam = {r["sig"]: sig_of({"Task": r.get("t") or {}}, ("Quality",)) for r in rows}
    full, out = _shares(Q[ref["sig"]], list(Q[ref["sig"]])), {}
    # sklon: o kolik dB se tenhle film zhorší na stupeň RF – nejdřív u současného nastavení, pak u jiného se stejným kodérem
    sl, enc, rf = None, str(ref["l"].get("enc") or ""), ref["l"].get("rf")
    for same in (lambda r: fam[r["sig"]] == fam[ref["sig"]], lambda r: str(r["l"].get("enc") or "") == enc):
        a = b = 0.0
        L = [r for r in rows if same(r) and Q[r["sig"]] and r["l"].get("rf") is not None]
        for i, x in enumerate(L):
            for y in L[i + 1:]:
                d = float(y["l"]["rf"]) - float(x["l"]["rf"])
                v, n = _better(Q[x["sig"]], Q[y["sig"]])
                if fam[x["sig"]] == fam[y["sig"]] and abs(d) >= 0.9 and n >= QUAL_COMMON:
                    a, b = a + v * d, b + d * d
        if b:
            sl = a / b
            break
    sl = max(0.1, min(1.2, sl)) if sl is not None else next((v for k, v in RF_DB.items() if enc.startswith(k)), None)
    for r in rows:
        v = Q[r["sig"]]
        if not v:
            continue
        ks = [p for p in v if p in Q[ref["sig"]]]
        o = dict(full) if r is ref else _shares(v, list(v))
        if r is not ref and len(ks) >= QUAL_COMMON:                         # rozdíl ze společných míst, ne z různých scén
            a, b = _shares(v, ks), _shares(Q[ref["sig"]], ks)
            o = {k: full[k] + a[k] - b[k] for k in full if k in a and k in b}
        o = {k: int(round(max(0.0, min(100.0, x)))) for k, x in o.items()}
        o["n"] = len(v)
        if fam[r["sig"]] != fam[ref["sig"]] and sl and rf is not None and len(ks) >= QUAL_COMMON:
            o["rf"] = round(float(rf) - _better(v, Q[ref["sig"]])[0] / sl, 1)
        out[r["sig"]] = o
    return out


def _qual_geo(item: dict):
    """Ořez, okraje a otočení, se kterými se ukázka porovná se zdrojem; None = porovnávat nemá smysl: kodér zrno nahrazuje vlastním (syntéza zrna
    u AV1), jiné barvy nebo jiný počet snímků."""
    t = item.get("Task") or {}
    tags, _mp = mc._eta_filter_tags(item, t)
    opt = str(t.get("ExtraAdvancedArguments") or "")
    if "detel" in tags or t.get("Grayscale") or _norm({"c": t.get("Colourspace")}).get("c") not in (None, "off") or any(float(x) > 0 for x in re.findall(r"film-grain=(\d+)", opt)):
        return None
    if t.get("Framerate") not in (None, "", 0):
        return None
    res = (item.get("SourceTitleInfo") or {}).get("Resolution") or {}
    g = pf.result_geometry(t, int(res.get("Width") or 0) or 8192, int(res.get("Height") or 0) or 8192)
    return {k: g[k] for k in ("crop", "pad", "rot", "hflip")}


# ------------------------------------------------------------------------------ zvuk a titulky
def _typical(fam: str, ch: int) -> int:
    v = TYPICAL.get(fam) or TYPICAL["other"]
    return v[0] if ch <= 2 else v[1] if ch <= 6 else v[2]


def plan(item: dict) -> dict:
    """Co bude v souboru kromě obrazu: {"a": [[stopa zdroje, kb/s, 1 = jen obvyklá hodnota], …], "s": [[titulky zdroje, bajty na 100 minut, 1], …]}.
    Stopa zdroje = pořadí od nuly, když její datový tok zjistí worker; −1 = víc už zjistit nejde."""
    t, sti = item.get("Task") or {}, item.get("SourceTitleInfo") or {}
    eff, now = ad.effective(item), ad.settings_values()
    ts = pr.tracks_summary(t, eff["lpcm"], eff["dts"], pr.forced_numbers(sti))
    order = lambda key: {int(x.get("TrackNumber") or n + 1): n for n, x in enumerate(sti.get(key) or []) if isinstance(x, dict)}  # noqa: E731
    src, out = order("AudioTracks"), {"a": [], "s": []}
    for tr, row in zip([x for x in t.get("AudioTracks") or [] if isinstance(x, dict)], ts["audio"]):
        st, sn = tr.get("ScannedTrack") or {}, str((tr.get("Encoder") or {}).get("ShortName") or "")
        if row.get("core") == "drop" or (row.get("core") == "auto" and now.get("dts") == "merge"):
            continue                                                       # jádro DTS, které sloučení s DTS-HD MA vynechá
        lp = row.get("lpcm")
        if lp == "auto":
            lp = "keep" if now.get("lpcm") else ("drop" if row.get("sib") else "conv")
        if lp == "drop":
            continue
        fam, ch, br = pr.audio_family(st), hc.layout_channels(st.get("ChannelLayout")) or 2, int(st.get("Bitrate") or 0) / 1000.0
        if row["copy"] and lp != "conv":
            if sn == "copy:dts" and fam in ("dtshd_ma", "dtshd_hra"):
                out["a"].append([-1, _typical("dts", ch), 0])              # z DTS-HD se vezme jen jádro
            elif fam == "pcm":
                out["a"].append([-1, round(ch * (int(st.get("SampleRate") or 0) or 48000) * (24 if "24" in str(st.get("Description") or "") else 16) / 1000.0), 0])
            elif fam in ("ac3", "eac3", "dts", "aac", "other") and br > 0:
                out["a"].append([-1, round(br), 0])
            else:
                out["a"].append([src.get(int(st.get("TrackNumber") or 0), -1), _typical(fam, ch), 1])
        elif row.get("br"):
            out["a"].append([-1, int(row["br"]), 0])
        elif sn.startswith(("flac", "alac")):
            out["a"].append([-1, _typical(sn[:4], ch), 1])
        else:                                                              # kvalita místo datového toku
            mx = {"mono": 1, "stereo": 2, "dpl1": 2, "dpl2": 2}.get(row.get("mix") or "", 6 if (row.get("mix") or "").startswith("5") else min(ch, 8))
            out["a"].append([-1, 64 * mx, 1])
    sub = order("Subtitles")
    for tr, row in zip([x for x in t.get("SubtitleTracks") or [] if isinstance(x, dict)], ts["subs"]):
        if row.get("burn") or row.get("lang") == "fas":
            continue
        st = tr.get("SourceTrack") or {}
        typ = "TEXT" if tr.get("IsSrtSubtitle") else str(st.get("TypeString") or st.get("SourceTypeString") or "").upper()
        out["s"].append([-1 if tr.get("IsSrtSubtitle") else sub.get(int(st.get("TrackNumber") or 0), -1),
                         int(SUB_BYTES["pgs" if "PGS" in typ else "vob" if "VOB" in typ else "text"] * (0.05 if row.get("forced") else 1.0)), 1])
    return out


def rest(pl: dict, au: dict, dur: float, full: float = 0.0) -> dict:
    """Kolik zvuk a titulky zaberou: {"a": bajty zvuku, "s": bajty titulků, "q": kolik zvukových stop má jen obvyklou hodnotu}. au = co zjistil
    worker, full = délka celého filmu, když se převádí jen část."""
    ka, ks = (au or {}).get("a") or {}, (au or {}).get("s") or {}
    a_b, s_b, guess = 0.0, 0.0, 0
    for k, kb, g in (pl or {}).get("a") or []:
        m = ka.get(str(k)) if k >= 0 else None
        a_b += float(m or kb) * 125.0 * dur
        guess += 1 if g and not m else 0
    for k, per, _g in (pl or {}).get("s") or []:
        m = ks.get(str(k)) if k >= 0 else None
        s_b += float(m) * (dur / full if full > dur > 0 else 1.0) if m is not None else per * min(1.5, dur / 6000.0)
    return {"a": int(a_b), "s": int(s_b), "q": guess}


def _au_keys(pl: dict, item: dict, spec: dict, data: dict) -> dict:
    """{stopa zdroje: pod čím ji hledá worker} – u souboru pořadí, u Blu-ray PID podle struktury disku. DVD bezeztrátový zvuk nemá."""
    ks = sorted({x[0] for x in pl["a"] if x[0] >= 0})
    if spec.get("src_kind") == "file":
        return {k: k for k in ks}
    if not ks or spec.get("src_kind") not in ("bd", "iso_bd"):
        return {}
    import job_editor as je
    lst = je.ds.hb_audio_tracks((je._struct_title(data or {}, int(spec.get("title") or 0)) or {}).get("audio") or [])
    if len(lst) != len((item.get("SourceTitleInfo") or {}).get("AudioTracks") or []):
        return {}
    return {k: int(lst[k].get("pid") or 0) for k in ks if k < len(lst) and lst[k].get("pid")}


def _range(item: dict, d: float) -> tuple:
    """(začátek, délka v s) – celý film (d = jeho délka), nebo jeho část, kterou úloha převádí."""
    part = float(mc.job_range_duration_sec(item, d) or 0)
    if 0 < part < d:
        t = item.get("Task") or {}
        mode = int(t.get("PointToPointMode") or 0)
        try:
            if mode == 1:
                return max(0.0, min(d - part, float(t.get("StartPoint") or 0))), part
            if mode == 0:
                import job_builder as jb
                ch = (item.get("SourceTitleInfo") or {}).get("Chapters") or []
                return max(0.0, min(d - part, sum(jb.hms_to_s(c.get("Duration")) for c in ch[:max(0, int(t.get("StartPoint") or 1) - 1)]))), part
        except (TypeError, ValueError):
            pass
        return 0.0, part
    return 0.0, d


def part_tag(item: dict, d: float) -> str:
    """Která část filmu se převádí („začátek+délka“ v s), "" = celý film. Část má vlastní tabulku – místa z ní by o celém filmu nic neřekla."""
    a, n = _range(item, d)
    return f"{a:.0f}+{n:.0f}" if n < d else ""


def _for(spec: dict, item: dict) -> dict:
    return spec if spec.get("error") else dict(spec, part=part_tag(item, float(spec["dur"])))


# ------------------------------------------------------------------------------ uložené výsledky
def film_key(spec: dict) -> str:
    """Film = soubor (velikost a čas změny), titul a playlist, případně jen jeho část. Vyměněný soubor se měří znovu."""
    return hashlib.sha256("|".join(str(x) for x in (spec["rel"], pf._stat_fp(spec["abs"]), spec["src_kind"], spec["title"], spec["playlist"], spec.get("part") or "")).encode("utf-8", "replace")).hexdigest()[:24]


def load():
    """Po startu Manageru: výsledky z databáze do paměti; rok staré zmizí."""
    try:
        with SessionLocal() as db:
            if db.query(models.SizeTest).filter(models.SizeTest.updated < time.time() - KEEP_DAYS * 86400).delete(synchronize_session=False):
                db.commit()
            rows = db.query(models.SizeTest).order_by(models.SizeTest.updated).all()
        with _lock:
            for r in rows:
                _put_row(r)
    except Exception as e:
        mc.logger.error(f"size tests load: {e}", exc_info=True)


def _put_row(r):
    try:
        d = json.loads(r.data or "{}")
    except ValueError:
        return
    f = _films.setdefault(r.film, {"rows": {}, "au": {}})
    if r.sig == "-":
        f["au"] = d
    else:
        f["rows"][r.sig] = dict({k: {} for k in ("v", "l", "t", "ef", "p")}, **d, sig=r.sig, ts=float(r.updated or 0))
    _index[(r.rel, int(r.title or 0), r.part or "")] = r.film


def _film(key: str) -> dict:
    with _lock:
        return _films.setdefault(key, {"rows": {}, "au": {}})


def _table(rel: str, title: int, ef: dict):
    """Co je o filmu změřené: tabulka části, kterou úloha převádí, jinak celého filmu; None = nic. Volá se pod _lock."""
    for part in dict.fromkeys((ef.get("rg") or "", "")):
        f = _films.get(_index.get((rel, int(title or 0), part)) or "")
        if f is not None:
            return f
    return None


def _save(key: str, sig: str, spec: dict):
    """Jeden řádek do databáze (celý obsah znovu, pár kB)."""
    import job_editor as je
    with _lock:
        f = _films.get(key) or {"rows": {}, "au": {}}
        d = dict(f["au"]) if sig == "-" else {k: v for k, v in (f["rows"].get(sig) or {}).items() if k not in ("sig", "ts")}
        if not d:
            return
        raw = json.dumps(d, ensure_ascii=False)
        _index[(spec["rel"], int(spec["title"] or 0), spec.get("part") or "")] = key
    try:
        with je._tx() as db:
            x = db.query(models.SizeTest).filter(models.SizeTest.film == key, models.SizeTest.sig == sig).first()
            if x is None:
                x = models.SizeTest(film=key, sig=sig, rel=spec["rel"], title=int(spec["title"] or 0), part=spec.get("part") or "")
                db.add(x)
            x.data, x.updated = raw, time.time()
    except Exception as e:
        mc.logger.error(f"size tests save: {e}", exc_info=True)


def _delete(key: str, sigs: list):
    import job_editor as je
    with _lock:
        for s in sigs:
            _film(key)["rows"].pop(s, None)
    try:
        with je._tx() as db:
            db.query(models.SizeTest).filter(models.SizeTest.film == key, models.SizeTest.sig.in_(list(sigs))).delete(synchronize_session=False)
    except Exception as e:
        mc.logger.error(f"size tests delete: {e}", exc_info=True)


# ------------------------------------------------------------------------------ měření
def _norm(v):
    """Totéž nastavení zapsané jinak (18 a 18.0, kodér s popisem i bez něj, „auto“ a nevyplněno) musí mít stejný otisk."""
    if isinstance(v, dict):
        k = next((k for k in ("ShortName", "Key") if k in v), None)
        if k:
            return "" if v[k] in (None, "auto", "none") else str(v[k])
        return {k: x for k, x in ((k, _norm(x)) for k, x in v.items()) if x not in (None, "", [], {})}
    if isinstance(v, list):
        return [x for x in map(_norm, v) if x not in (None, "", [], {})]
    return round(float(v), 3) if isinstance(v, (int, float)) and not isinstance(v, bool) else v


def sig_of(item: dict, skip=()) -> str:
    """Otisk všeho, na čem záleží obraz výsledku (skip = čeho si nevšímat)."""
    t = _norm({k: v for k, v in (item.get("Task") or {}).items() if k not in pf.TRY_SAME and k not in skip})
    return hashlib.sha256(json.dumps([t, bool(mc.AppState.qsv_low_power)], sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:16]


def _label(item: dict, pk: str, pn: str) -> dict:
    t = item.get("Task") or {}
    enc, vp = (t.get(k) if isinstance(t.get(k), dict) else {"ShortName": t.get(k)} for k in ("VideoEncoder", "VideoPreset"))
    cq = int(t.get("VideoEncodeRateType") if t.get("VideoEncodeRateType") is not None else 2) == 2
    return {"pk": pk or "", "pn": pn or "", "rf": t.get("Quality") if cq else None, "br": None if cq else int(t.get("VideoBitrate") or 0), "enc": str(enc.get("ShortName") or ""),
            "pre": str(vp.get("ShortName") or "")}


def _row(key: str, item: dict, pk: str, pn: str) -> dict:
    """Řádek tabulky pro nastavení úlohy (nový, když ještě není) s čerstvým popisem."""
    import job_editor as je
    sig, gone = sig_of(item), []
    lab, pl, ef = _label(item, pk, pn), plan(item), je.est_facts(item, pn)
    with _lock:
        rows = _film(key)["rows"]
        r = rows.get(sig)
        if r is None:
            r = rows[sig] = {"sig": sig, "v": _seen.pop((key, sig), {}), "ts": time.time()}
            gone = [x["sig"] for x in sorted((x for x in rows.values() if x is not r), key=lambda x: x["ts"])[:max(0, len(rows) - ROWS_MAX)]]
        r.update(l=lab, t={k: v for k, v in (item.get("Task") or {}).items() if k not in pf.TRY_SAME}, ef=ef, p=pl, ts=time.time())
    if gone:
        _delete(key, gone)
    return r


def start(spec: dict, item: dict, pk: str, pn: str, level: int, data: dict = None, row: dict = None) -> str:
    """Přidá nastavení k měření, nebo ho zpřesní: level 1 = 12 míst, 2 = 23, 3 = 43. row = řádek, který už v tabulce je (jeho popis a stopy se
    nemění). → otisk nastavení"""
    spec = _for(spec, item)
    key = film_key(spec)
    r = row or _row(key, item, pk, pn)
    sig, aks = r["sig"], _au_keys(r["p"], item, spec, data)
    with _lock:
        left = [p for lv in LEVELS[:max(1, min(3, level))] for p in lv if p not in r["v"]]
        run = _runs.get((key, sig))
        if run is not None and run["err"]:                                 # předchozí měření skončilo chybou: začít znovu, změřená místa zůstala
            del _runs[(key, sig)]
            run = None
        if run is not None:
            run["left"] += [p for p in left if p not in run["left"] and p not in run["busy"]]
            run["n"] = len(r["v"]) + len(run["left"]) + len(run["busy"])
        elif left:
            _runs[(key, sig)] = {"key": key, "sig": sig, "spec": dict(spec), "item": copy.deepcopy({k: item[k] for k in ("Task", "SourceTitleInfo", "HBCluster") if k in item}),
                                 "left": left, "busy": {}, "n": len(r["v"]) + len(left), "n0": len(r["v"]), "bad": 0, "err": "", "range": _range(item, float(spec["dur"])), "au": aks, "ord": time.monotonic()}
    _save(key, sig, spec)
    _pump()
    return sig


def _next():
    """Další místo: nejdřív nastavení, které jich má nejmíň, ať tabulka přibývá u všech stejně."""
    best = None
    for run in _runs.values():
        if run["left"] and len(run["busy"]) < 4:
            r = _film(run["key"])["rows"].get(run["sig"]) or {"v": {}}
            k = (len(r["v"]) + len(run["busy"]), run["ord"])
            if best is None or k < best[0]:
                best = (k, run)
    if best is None:
        return None
    run = best[1]
    p = run["left"].pop(0)
    run["busy"][p] = ["", 0.0]
    return run, p


def _pump():
    """Spustí tolik míst najednou, kolik jich workery pobere (každý dvě, při převodu jedno); z jednoho filmu nejvýš čtyři."""
    with _lock:
        act = [r for r in _runs.values() if r["left"]]
    lim = max([svc.limit("try", pf._try_workers(r["item"])) for r in act], default=0)
    with _lock:
        while _busy[0] < lim and not _stop.is_set():
            x = _next()
            if x is None:
                return
            _busy[0] += 1
            threading.Thread(target=_place, args=x, name="hb-size-test", daemon=True).start()


def _au_want(run: dict):
    """Zvukové stopy, u kterých worker v tomhle místě zjistí datový tok: dokud u nich není údaj ze zdroje nebo dost míst. None = nic nezjišťovat."""
    au = _film(run["key"])["au"]
    want = {k: x for k, x in run["au"].items() if k not in (au.get("x") or []) and len((au.get("m") or {}).get(str(k)) or []) < AU_ENOUGH}
    return want if want or (run["spec"]["src_kind"] == "file" and "s" not in au) else None


def _note_audio(run: dict, want: dict, got: dict):
    """Datový tok zvuku z jednoho místa: přesný údaj ze zdroje, nebo průměr naměřených."""
    au = _film(run["key"])["au"]
    a, x, m = au.setdefault("a", {}), au.setdefault("x", []), au.setdefault("m", {})
    for k, wk in want.items():
        v = float((got.get("a") or {}).get(str(wk)) or 0)
        if not 8 <= v <= 40000 or k in x:
            continue
        if wk in (got.get("x") or []):
            a[str(k)] = v
            x.append(k)
            m.pop(str(k), None)
        else:
            m.setdefault(str(k), []).append(round(v, 1))
            a[str(k)] = round(sum(m[str(k)]) / len(m[str(k)]), 1)
    if run["spec"]["src_kind"] == "file":
        s = {str(k): int(v) for k, v in (got.get("s") or {}).items() if 0 <= int(v) < 1 << 40}
        if s or "s" not in au:                               # jedno místo, kde se údaje přečíst nepodařilo, dřívější nesmaže
            au["s"] = s


def _qual_of(q) -> list:
    """Porovnání ukázky se zdrojem z workeru → [[dB, zrno, bloků, kresba, bloků, kresba v tmě, bloků, vyhlazeno, bloků]], [] = worker ho nemá."""
    try:
        v = [round(float(q["x"]), 3)]
        for k in ("g", "k", "d", *(["f"] if "f" in q else [])):
            v += [round(min(1.0, max(0.0, float(q[k][0]))), 4), max(0, int(q[k][1]))]
        return [v] if 5 < v[0] < 100 else []
    except (TypeError, KeyError, ValueError, IndexError):
        return []


def _place(run: dict, p: str):
    """Vlákno jednoho místa: ukázka na workeru, výsledek do tabulky."""
    spec, item, k2, err, res, want = run["spec"], run["item"], (run["key"], run["sig"]), "", {}, None
    gone = lambda: _stop.is_set() or _runs.get(k2) is not run  # noqa: E731

    def _note(i, x):
        with _lock:
            if p in run["busy"]:
                run["busy"][p][i] = x
    try:
        a0, d = run["range"]
        with _lock:
            want = _au_want(run)
        args = {"v": pf.TRY_VER, "src_kind": spec["src_kind"], "pos": round(a0 + max(0.0, min(d - 6.0, d * POS[p])), 3), "pic": 0, "hdr": bool(spec["hdr"]), "interlaced": bool(spec["interlaced"]),
                "item": dict(item, HBClusterHW={"hw_decode": False, "qsv_low_power": bool(mc.AppState.qsv_low_power)}), "title": int(spec["title"] or 0),
                "playlist": int(spec["playlist"] if spec["playlist"] is not None else -1)}
        if want is not None:
            args["au"] = sorted(want.values())
        geo = None if spec["interlaced"] else _qual_geo(item)
        if geo:
            args.update(q=1, geo=geo)                                      # starší worker to přeskočí, velikost změří stejně
        res = svc.run("try", int(spec.get("sid") or 0), spec["rel"], args, 0, "", should_stop=gone, on_status=lambda st, w: _note(0, w or ""), on_frac=lambda x: _note(1, float(x or 0)),
                      local_fn=lambda: {"ok": False, "err": pf.try_err()}, allow=pf._try_workers(item))
        res = res if isinstance(res, dict) else {}
        err = "" if res.get("ok") and int(res.get("kbps") or 0) > 0 else "cancelled" if res.get("cancelled") else str(res.get("err") or "try_failed")
    except Exception as e:
        mc.logger.error(f"size test: {e}", exc_info=True)
        err = "try_failed"
    done, told = False, ""
    if err not in ("", "cancelled"):
        told = f"{pf._err_text(err)}" + (f" ({res['detail']})" if res.get("detail") else "")
        mc.logger.warning(f"size test {spec['rel']} {p}: {told}")
    with _lock:
        _busy[0] -= 1
        run["busy"].pop(p, None)
        live, r = not gone(), _film(run["key"])["rows"].get(run["sig"])
        if live and r is not None and not err:
            r["v"][p] = [int(res["kbps"]), round(float(res.get("fps") or 0), 1), *_qual_of(res.get("q"))]
            if isinstance(res.get("au"), dict):
                _note_audio(run, want or {}, res["au"])
            run["bad"] = 0
        elif live and err != "cancelled":
            run["bad"] += 1
            if err in ("try_no_worker", "try_mgr_only", "try_old") or run["bad"] >= ERR_MAX:
                run["err"], run["left"] = err, []
            else:
                run["left"].append(p)                                      # jiné místo napřed, tohle ještě jednou na konec
                told = ""
        else:
            told = ""
        if live and not run["left"] and not run["busy"] and not run["err"]:
            _runs.pop(k2)
            done = True
    if live and not err:
        _save(run["key"], run["sig"], spec)
        if isinstance(res.get("au"), dict):
            _save(run["key"], "-", spec)
    if live and (done or run["err"] or not err and len(r["v"]) in (6, 12, 23, 43)):
        import prep
        prep.ENGINE.bump()                                                 # Příprava ukáže zpřesněný odhad (2.20.0-dev.19)
    if done:
        _log_done(run)
    if told and err not in ("try_no_worker", "try_mgr_only"):
        mc.append_manager_log(mc.T("size_log_failed", spec["rel"].rsplit("/", 1)[-1], told))
    _pump()


def note_place(spec: dict, item: dict, i: int, kbps: int, fps: float):
    """Skutečný převod v náhledu editoru (místo i z deseti) měří totéž: řádek tabulky se o něj doplní, a když ještě není, použije se, až vznikne.
    Náhled ukazuje místa celého filmu, i když úloha převádí jen část – patří proto do tabulky celého filmu."""
    if spec.get("error") or not 0 <= i < 10 or kbps <= 0:
        return
    key, sig = film_key(spec), sig_of(item)
    with _lock:
        r = (_films.get(key) or {"rows": {}})["rows"].get(sig)
        (r["v"] if r else _seen.setdefault((key, sig), {})).setdefault(f"e{i + 1}", [int(kbps), round(float(fps or 0), 1)])
        while len(_seen) > 50:
            _seen.pop(next(iter(_seen)))
    if r:
        _save(key, sig, spec)


def _gb(b: float, n: int = 2) -> str:
    return f"{b / 1024 ** 3:.{n}f}".replace(".", "," if mc.AppState.ui_lang == "cs" else ".")


def _log_done(run: dict):
    try:
        with _lock:
            f = _film(run["key"])
            m, _h, n = sizes(list(f["rows"].values())).get(run["sig"], (0, 0, 0))
            r, au = f["rows"][run["sig"]], copy.deepcopy(f["au"])
        d = run["range"][1]
        x, l = rest(r["p"], au, d, float(run["spec"]["dur"])), r["l"]
        what = ", ".join(v for v in (l["pn"], f"RF {l['rf']:g}" if l.get("rf") is not None else "", l["pre"]) if v)
        mc.append_manager_log(mc.T("size_log_done", run["spec"]["rel"].rsplit("/", 1)[-1], what, _gb(m * 125.0 * d + x["a"] + x["s"], 1), n))
    except Exception as e:
        mc.logger.warning(f"size test log: {e}")


def halt(key: str, sig: str = ""):
    """Zastaví měření filmu (nebo jednoho nastavení); co je změřené, zůstane."""
    with _lock:
        for k in [k for k in _runs if k[0] == key and (not sig or k[1] == sig)]:
            _runs.pop(k)
    _pump()


def stop():
    _stop.set()


def live() -> dict:
    """Co se právě měří, pro řádky a souhrn v Přípravě (2.20.0-dev.19): {"zdroj:titul": {"st": worker / wait, "w": worker, "f": podíl}}."""
    out = {}
    with _lock:
        for run in _runs.values():
            sid, n = int(run["spec"].get("sid") or 0), max(1, run["n"])
            if not sid or run["err"]:
                continue
            w = [b for b in run["busy"].values() if b[0]]
            f = (n - len(run["left"]) - len(run["busy"]) + sum(b[1] for b in w)) / n
            k = f"{sid}:{int(run['spec'].get('title') or 1)}"
            if k not in out or w and out[k]["st"] == "wait":
                out[k] = {"st": "worker" if w else "wait", "w": ", ".join(sorted({b[0] for b in w})), "f": round(f, 3)}
    return out


def measured(spec: dict, item: dict) -> int:
    """Na kolika místech už je současné nastavení úlohy změřené."""
    with _lock:
        f = _films.get(film_key(_for(spec, item)))
        r = f["rows"].get(sig_of(item)) if f else None
        return len(r["v"]) if r else 0


# ------------------------------------------------------------------------------ pro web
def _workers() -> list:
    """Připojené workery, které berou úlohy; když zrovna žádný není, všechny, které je brát smějí."""
    now = time.time()
    with SessionLocal() as db:
        off = {x[0] for x in db.query(models.WorkerPolicy.worker_name).filter(models.WorkerPolicy.is_enabled.is_(False)).all()}
    ws = [w for w in list(mc.active_workers) if w not in off]
    return [w for w in ws if now - mc.worker_seen_ts(w) <= 45] or ws


def _best_time(ef: dict, name: str, workers: list) -> dict:
    """Na kterém z workerů by převod skončil nejdřív: {"w", "s"}."""
    best = None
    if ef.get("enc") and ef.get("dur"):
        more = {"kind": ef.get("kind") or "", "res_in": "4K" if ef.get("in4") else "", "vk": 0, "series": mc.eta_series_key(name), "src": ""}
        for w in workers:
            if mc.hbe.needs_hw_encoder(ef["enc"]) and ef["enc"] not in mc.worker_verified_encoders(w):
                continue
            s = mc.eta_predict_encode(w, ef["enc"], ef.get("pre") or "slow", ef.get("rf"), ef, float(ef["dur"]), 1.0, **more)[0]
            if s and s > 0 and (best is None or s < best[1]):
                best = (w, s)
    return {"w": best[0], "s": int(best[1])} if best else {}


def state(spec: dict, item: dict, pk: str, pn: str) -> dict:
    """Tabulka vyzkoušených nastavení filmu a to, co se ví o nastavení, které je právě v editoru."""
    import job_editor as je
    if spec.get("error"):
        return {"ok": False, "err": spec["error"]}
    spec = _for(spec, item)
    key, sig, dur, pl, ef = film_key(spec), sig_of(item), _range(item, float(spec["dur"]))[1], plan(item), je.est_facts(item, pn)
    name, full, cq = spec["rel"].rsplit("/", 1)[-1], float(spec["dur"]), ef.get("br") is None
    with _lock:
        f = _films.get(key) or {"rows": {}, "au": {}}
        rows, au = [dict(r, v=dict(r["v"])) for r in f["rows"].values()], copy.deepcopy(f["au"] or (_table(spec["rel"], spec["title"], ef) or {}).get("au") or {})
        runs = {k[1]: {"n": x["n"], "n0": x["n0"], "err": x["err"], "w": sorted({b[0] for b in x["busy"].values() if b[0]}), "f": round(sum(b[1] for b in x["busy"].values()), 2),
                       "s": int(time.monotonic() - x["ord"])} for k, x in _runs.items() if k[0] == key}
    kb, ql, ws, out = sizes(rows), quality(rows, sig), _workers(), []
    for r in rows:
        (m, h, n), run = kb[r["sig"]], runs.get(r["sig"])
        if not n and not run:
            continue
        x = {"sig": r["sig"], "l": r["l"], "t": r["t"], "n": n, "cur": r["sig"] == sig, "eta": _best_time(r["ef"], name, ws)}
        if n:                                                              # stopy má řádek téhož presetu takové, jaké jsou teď v editoru
            o, v = rest(pl if r["l"].get("pk") == (pk or "") else r["p"], au, dur, full), m * 125.0 * dur
            x.update(v=int(v), a=o["a"], s=o["s"], q=o["q"], b=int(v) + o["a"] + o["s"], lo=int(v * (1 - h)) + o["a"] + o["s"], hi=int(v * (1 + h)) + o["a"] + o["s"])
        if ql.get(r["sig"]):                                               # pruhování hrozí jen u HDR; osmibitový zdroj ho má sám a převod ho spíš zmírní
            x["pic"] = {k: q for k, q in ql[r["sig"]].items() if k != "f" or spec.get("hdr")}
        if run:
            x["run"] = run
        out.append(x)
    src = int(((item.get("HBCluster") or {}).get("src_title") or {}).get("bytes") or 0)
    if not src and spec["src_kind"] == "file":
        try:
            src = os.path.getsize(spec["abs"])
        except OSError:
            src = 0
    res = {"ok": True, "sig": sig, "rows": sorted(out, key=lambda x: (x["l"].get("enc") or "", x["l"].get("rf") if x["l"].get("rf") is not None else 999, x["l"].get("pre") or "", x["sig"])),
           "src": src if dur >= full - 1 else 0, "label": _label(item, pk, pn), "cq": cq, "can": bool(pf._try_workers(item)), "why": pf.try_err(), "busy": any(not x["err"] for x in runs.values())}
    if not any(x["cur"] and x.get("b") for x in out):                      # současné nastavení změřené není: datový tok obrazu dává přímo úloha, nebo odhad
        res["cur"] = dict(je.size_estimate(ef, src, name, spec["abs"], spec["rel"], int(spec["title"] or 0)) or {}, **{k: v for k, v in rest(pl, au, dur, full).items() if k != "q"},
                          eta=_best_time(ef, name, ws))
    return res


def act(spec: dict, item: dict, pk: str, pn: str, what: str, sig: str = "", data: dict = None, more: list = None) -> dict:
    """Příkaz z webu: run (současné nastavení), add (jiná nastavení, more = [(úloha, klíč presetu, název), …]), more (zpřesnit řádek), stop, drop (smazat řádek)."""
    if spec.get("error"):
        return {"ok": False, "err": spec["error"]}
    key = film_key(_for(spec, item))
    with _lock:
        for k in [k for k, x in _runs.items() if k[0] == key and x["err"]]:          # chybu předchozího měření nový příkaz zapomene
            _runs.pop(k)
    if what == "stop":
        halt(key)
    elif what == "drop" and sig:
        halt(key, sig)
        _delete(key, [sig])
    elif what == "more":
        with _lock:
            r = _film(key)["rows"].get(sig)
        if r is None:
            return {"ok": False, "err": "not_found"}
        n = len(r["v"])
        start(spec, dict(item, Task=dict(item["Task"], **copy.deepcopy(r["t"]))), "", "", 1 if n < 12 else 2 if n < 23 else 3, data, r)
    elif what == "run":
        start(spec, item, pk, pn, 2, data)
    elif what == "add":
        for it, k, n in more or []:
            start(spec, it, k, n, 1, data)
    return {"ok": True}


# ------------------------------------------------------------------------------ odhad v Přípravě a kontrola po převodu
def known(rel: str, title: int, ef: dict):
    """Co o velikosti úlohy říká měření jejího filmu → (bajty obrazu, odchylka v poměru, bajty zvuku a titulků, míst, 1 = přepočteno z jiného RF nebo
    předvolby kodéru), None = nic. ef = job_editor.est_facts."""
    if not ef or not ef.get("sg") or not ef.get("dur"):
        return None
    with _lock:
        f = _table(rel, title, ef)
        if f is None or not f["rows"]:
            return None
        rows, au = [dict(r, v=dict(r["v"])) for r in f["rows"].values()], copy.deepcopy(f["au"])
    kb, dur = sizes(rows), float(ef["dur"])
    add = lambda r: sum(rest(ef.get("rp") or r["p"], au, dur, float(ef.get("full") or 0))[k] for k in ("a", "s"))  # noqa: E731
    r = next((r for r in rows if r["sig"] == ef["sg"] and kb[r["sig"]][2] >= 6), None)
    if r is not None:
        m, h, n = kb[r["sig"]]
        return m * 125.0 * dur, h, add(r), n, 0
    got, pre = [], lambda e: 0.0 if e.get("rq") else mc.etm.SIZE_X265.get(e.get("pre") or "slow", 0.0) if str(e.get("enc") or "").startswith("x265") else 0.0  # noqa: E731
    for r in rows:
        e, (m, h, n) = r["ef"] or {}, kb[r["sig"]]
        if n >= 6 and ef.get("sh") and e.get("sh") == ef["sh"] and e.get("rf") is not None and ef.get("rf") is not None:
            got.append((float(e["rf"]), pre(e), m, h, n, r))
    if not got:
        return None
    rf, p0 = float(ef["rf"]), pre(ef)
    got.sort(key=lambda x: (x[1] != p0, abs(x[0] - rf)))                   # stejná předvolba kodéru má přednost, pak nejbližší RF
    a = got[0]
    b = next((x for x in got[1:] if x[1] == a[1] and abs(x[0] - a[0]) >= 1), None)
    sl = max(-0.35, min(-0.02, math.log(b[2] / a[2]) / (b[0] - a[0]))) if b else mc.etm.rf_size_slope(mc._eta_enc_family(ef.get("enc")), ef.get("gr"), ef.get("kind") or "") or -0.12
    far = abs(rf - a[0])
    return a[2] * math.exp(sl * (rf - a[0]) + p0 - a[1]) * 125.0 * dur, min(0.9, math.hypot(a[3], (0.01 if b else 0.03) * far + (0.1 if p0 != a[1] else 0.0))), add(a[5]), a[4], 1


def extras(rel: str, title: int, ef: dict) -> int:
    """Bajty zvuku a titulků úlohy podle toho, co se o filmu ví (obraz má pevný datový tok a neměří se)."""
    with _lock:
        au = copy.deepcopy((_table(rel, title, ef) or {}).get("au") or {})
    o = rest(ef.get("rp") or {}, au, float(ef["dur"]), float(ef.get("full") or 0))
    return o["a"] + o["s"]


def check_done(job) -> str:
    """Hotová úloha, jejíž velikost byla předem změřená: věta do logu, jak odhad vyšel ("" = změřená nebyla)."""
    item, out = job.hb_json_payload if isinstance(job.hb_json_payload, dict) else {}, int(job.out_size_bytes or 0)
    if out <= 0 or not isinstance(item.get("Task"), dict) or not _index:
        return ""
    import job_editor as je
    # cesta úlohy z HandBrake je cesta Windows a na disk se tu nesahá (volá se uprostřed zápisu): film se hledá podle konce cesty
    p, title = [x for x in str(job.source_path or "").replace("\\", "/").split("/") if x], int(item["Task"].get("Title") or 0)
    with _lock:
        have = {x[0] for x in _index}
    ef, rel = je.est_facts(item, job.preset_name or ""), next((r for r in ("/".join(p[i:]) for i in range(len(p))) if r in have), "")
    for t in dict.fromkeys((title, 1)):
        k = known(rel, t, ef) if rel else None
        if k:
            b = k[0] + k[2]
            return mc.T("size_log_check", job.id, _gb(b), _gb(out), f"{(out / b - 1) * 100:+.0f}".replace("-", "−")) if b > 0 else ""
    return ""
