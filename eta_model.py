# ==============================================================================
# HB CLUSTER MANAGER - ODHAD DOBY PŘEVODU (eta_model.py, 2.19.0)
# ==============================================================================
"""Jedna rovnice pro celý cluster (2.19.0-dev.1), čistý Python bez databáze a bez knihoven:

  log(délka filmu / čas převodu) = základ kodéru a předvolby + rychlost workeru − souběh workeru × log(převodů naráz) + vlivy

Základ (tabulky níže) stačí, dokud cluster nic nepřevedl. Vlivy – rozlišení, preset, RF, 4K zdroj, filtry, datový tok zdroje,
počet vláken – jsou společné všem workerům, takže odhad má i ten, který převádí zřídka. Každá hodnota má výchozí odhad
a nejistotu; s přibývajícími úlohami rozhodují data (ridge regrese). Starší úlohy váží míň (poločas 120 dní), úlohy mimo řadu
se potlačí. Nakonec se přičte, o kolik se rovnice mýlí u podobných úloh: díly téže série, stejný zdroj, poslední úlohy workeru.

Na 181 skutečných převodech (12/2026) typická chyba 12 % místo 17 %, u každé desáté úlohy víc než 40 % místo 56 %.

Od 2.20.0-dev.1 zná i zrno filmu (prep_grain.py): zrnitý film se převádí déle a soubor je větší. A stejným způsobem se učí velikost
výsledku (SizeModel): na 796 skutečných převodech bez zrna typicky o 25 % vedle, podle dosavadního odhadu z rozlišení o 67 %."""
import hashlib
import math
import re
from functools import lru_cache

PX_1080 = 1920 * 1080
HALF_LIFE_S = 120 * 86400
KEEP = 2000                        # z kolika posledních úloh se učí
NOISE = 0.22                       # jak moc se úlohy běžně liší od rovnice
SERIES, SOURCE, RECENT, CAREFUL = 3.0, 1.0, 0.15, 2.0      # váhy podobných úloh a „kolik úloh“ váží nulová oprava
NEAR_LAST, RECENT_S = 250, 14 * 86400

# --- základ: násobek reálného času pro 1080p, předvolbu medium a jednu úlohu na 16 vláknech; rychlost předvoleb proti medium
FILTER_COST = {"nlmeans": 1.65, "hqdn3d": 1.1, "deint": 1.05, "detel": 1.05, "sharp": 1.1, "deblock": 1.15, "chroma": 1.05, "rotate": 1.05}
X265_SPEED = {"ultrafast": 7.0, "superfast": 6.0, "veryfast": 4.5, "faster": 3.0, "fast": 1.8, "medium": 1.0,
              "slow": 0.42, "slower": 0.16, "veryslow": 0.08, "placebo": 0.03}
# RDOQ jako slow k rychlejší předvolbě (rdoq-level=2, presety HB Clusteru od 2.20.0-dev.6): medium je pak o šestinu pomalejší, soubor ale
# při stejném RF stejně velký jako se slow. V datech má předvolba příponu „+rdoq“ (pre_key).
RDOQ_SPEED, RDOQ_FAST = 0.84, ("ultrafast", "superfast", "veryfast", "faster", "fast", "medium")
X264_SPEED = {"ultrafast": 9.0, "superfast": 7.0, "veryfast": 5.0, "faster": 3.0, "fast": 1.6, "medium": 1.0,
              "slow": 0.7, "slower": 0.35, "veryslow": 0.18, "placebo": 0.06}
NVENC_SPEED = {"fastest": 1.6, "faster": 1.4, "fast": 1.2, "medium": 1.0, "slow": 0.8, "slower": 0.65, "slowest": 0.5,
               "p1": 1.6, "p2": 1.4, "p3": 1.2, "p4": 1.0, "p5": 0.8, "p6": 0.65, "p7": 0.5}
HW_SPEED = {"speed": 1.3, "veryfast": 1.4, "faster": 1.25, "fast": 1.15, "balanced": 1.0, "medium": 1.0,
            "slow": 0.85, "quality": 0.75, "slower": 0.75, "veryslow": 0.65}
# presety, u kterých je předem známo, jak se liší; ostatní začínají na nule a naučí se
PRESET_PRIOR = {"analog": (-0.30, .30), "digital": (0.0, .05)}
# --- zrno (síla v rozlišení výsledku): počítá se jen, o kolik se film liší od běžného filmu téhož druhu – bez měření odhad platí jako dřív.
# Běžné hodnoty (do 1080p, 4K) z 238 filmů; pod GRAIN_SOFT o velikosti i čase rozhoduje víc obsah obrazu než zrno.
GRAIN_TYPICAL = {"analog": (1.3, 1.0), "digital": (0.65, 0.35)}
GRAIN_SOFT, GRAIN_MAX = 0.5, 6.0
LUMA_TYPICAL = 80.0


def encoder_family(enc: str) -> str:
    return re.sub(r"_(10|12)bit$", "", str(enc or "").lower())


@lru_cache(maxsize=2000)
def preset_kind(name: str) -> str:
    """Preset bez rozlišení a poznámek: „1080p Analog (Filmové zrno) (Modified)“ i „4K Analog“ → „analog“."""
    s = re.sub(r"\([^)]*\)|\[[^\]]*\]", " ", str(name or "").lower())
    s = re.sub(r"\b(?:4k|8k|uhd|fhd|hd|sd|\d{3,4}[pi]\d{0,2})\b", " ", s)
    s = " ".join(s.split())
    return "" if s in ("unknown preset", "neznámý preset", "custom preset", "vlastní preset") else s[:60]


def pre_key(enc: str, preset: str, rdoq) -> str:
    """Předvolba kodéru pro odhady: „medium“, s RDOQ jako slow „medium+rdoq“."""
    p = str(preset or "").lower().strip()
    return p + "+rdoq" if rdoq and p in RDOQ_FAST and "x265" in str(enc or "").lower() else p


NO_EFFECT = ("pools", "numa-pools", "frame-threads", "asm", "log-level", "lp", "pin")      # volby kodéru, které výsledek nemění


def opts_key(opts, tune="", fps: float = 1.0) -> str:
    """Otisk nastavení kodéru, které rovnice jednotlivě nezná (2.20.0-dev.17): rozšířené volby, ladění a snížená snímková frekvence
    (fps = kolikrát). Úlohy se stejným otiskem jsou nastavené stejně; co to s nimi dělá, se naučí z hotových (člen „opt“)."""
    o = sorted({x.strip().lower() for x in str(opts or "").split(":") if x.strip() and x.split("=")[0].strip().lower() not in NO_EFFECT})
    t = sorted({x.strip().lower() for x in str(tune or "").split(",") if x.strip().lower() not in ("", "none")})
    return hashlib.md5(repr((o, t, round(fps, 1) if 0 < fps < 0.95 else 1.0)).encode("utf-8", "replace")).hexdigest()[:8]


def preset_speed(enc: str, preset: str) -> float:
    e, p = str(enc or "").lower(), str(preset or "").lower().strip()
    if not p:
        return 1.0
    if "x265" in e:
        return X265_SPEED.get(p.split("+")[0], 1.0) * (RDOQ_SPEED if p.endswith("+rdoq") else 1.0)
    if "x264" in e:
        return X264_SPEED.get(p, 1.0)
    if "svt" in e:
        try:
            return 1.55 ** (min(13, max(-1, int(float(p)))) - 6)
        except (ValueError, OverflowError):
            return 1.0
    if "nvenc" in e:
        return NVENC_SPEED.get(p, 1.0)
    return HW_SPEED.get(p, 1.0) if re.search(r"qsv|vce|mf_|vt_", e) else 1.0


def base_speed(enc: str, gpu: bool) -> float:
    e = str(enc or "").lower()
    if gpu:
        return 6.7
    if "x265" in e:
        return 1.0
    if "x264" in e:
        return 2.6
    return 2.4 if "svt" in e else 4.0


def _num(v, default=0.0) -> float:
    try:
        f = float(v)
        return f if math.isfinite(f) else default
    except (TypeError, ValueError):
        return default


def _solve(A, b):
    """A x = b pro symetrickou kladně definitní A (Choleského rozklad)."""
    n = len(b)
    L = [[0.0] * n for _ in range(n)]
    for i in range(n):
        Li = L[i]
        for j in range(i + 1):
            Lj = L[j]
            s = A[i][j] - sum(Li[k] * Lj[k] for k in range(j) if Li[k] and Lj[k])
            Li[j] = math.sqrt(max(s, 1e-12)) if i == j else s / Lj[j]
    y = [0.0] * n
    for i in range(n):
        y[i] = (b[i] - sum(L[i][k] * y[k] for k in range(i))) / L[i][i]
    x = [0.0] * n
    for i in range(n - 1, -1, -1):
        x[i] = (y[i] - sum(L[k][i] * x[k] for k in range(i + 1, n))) / L[i][i]
    return x


def grain_dev(gr, kind: str, px: float = PX_1080) -> float:
    """O kolik má film víc (kladné) nebo míň zrna než běžný film stejného druhu, v logaritmu. Nezměřeno = 0."""
    g = _num(gr)
    return math.log((GRAIN_SOFT + min(GRAIN_MAX, g)) / (GRAIN_SOFT + GRAIN_TYPICAL.get(kind or "digital", (0.8, 0.5))[px > 3.2e6])) if g > 0 else 0.0


def _ridge(X: list, y: list, w0: list, pri: list, noise: float) -> tuple:
    """Regrese s výchozími hodnotami pri = [(hodnota, nejistota)]; úlohy mimo řadu dostanou menší váhu. → (čísla rovnice, o kolik se která úloha mýlí)"""
    n, w, b, err = len(pri), w0[:], [], []
    for _ in range(5):
        A = [[0.0] * n for _ in range(n)]
        r = [0.0] * n
        for i, (p, sd) in enumerate(pri):
            A[i][i], r[i] = 1.0 / sd ** 2, p / sd ** 2
        for t, v, g in zip(X, y, w):
            for i, xi in t:
                gx, Ai = g * xi, A[i]
                r[i] += gx * v
                for j, xj in t:
                    if j <= i:
                        Ai[j] += gx * xj
        b = _solve(A, r)
        err = [v - sum(b[i] * x for i, x in t) for t, v in zip(X, y)]
        w = [g * min(1.0, 1.5 * noise / max(1e-9, abs(e))) for g, e in zip(w0, err)]
    return b, err


def _prior(key, threads: dict, tests: dict = None) -> tuple:
    """(výchozí hodnota, nejistota) jednoho čísla rovnice; key = (druh, …) – viz _terms. tests = {worker: (rychlost, souběh nebo None)}
    z krátkého testu (2.19.0-dev.6) – přesnější než počet vláken."""
    k, test = key[0], (tests or {}).get(key[1]) if len(key) > 2 and key[2] == "cpu" else None
    if test and k == "speed":
        return (test[0], .20)
    if test and k == "conc" and test[1] is not None:
        return (test[1], .10)
    if k == "speed":
        thr = threads.get(key[1], 0) if key[2] == "cpu" else 0
        return (0.8 * math.log(thr / 16.0), .7) if thr > 0 else (0.0, 1.0)
    if k == "conc":
        return (0.5, .30) if key[2] == "cpu" else (0.85, .30)
    if k == "enc":
        return (0.0, .5)
    if k == "pre":
        return (0.0, .10)
    if k == "own":
        return (0.0, .12)
    if k == "res":
        return (-0.72, .05) if key[1] == "cpu" else (-0.92, .15)
    if k == "preset":
        return PRESET_PRIOR.get(key[1], (0.0, .25))
    if k == "rf":
        return (0.05, .02)
    if k == "grain":
        return (-0.32, .10)
    if k == "opt":
        return (0.0, .25)
    if k == "down":
        return (0.10, .15) if key[1] == "cpu" else (0.0, .30)
    if k == "flt":
        c = FILTER_COST.get(key[2], 1.0)
        return (-math.log(c), .30 if key[2] in ("nlmeans", "bm3d") else .15) if key[1] == "cpu" else (-math.log(1.0 + (c - 1.0) * 4.0), .40)
    if k == "rate":
        return (-0.10, .10)
    if k == "mp":
        return (-math.log(1.7), .20)
    return (0.8, .20)                                          # "thr"


def _terms(s: dict, w: str, conc: float, thr: float, thr_ref: dict) -> list:
    """Členy rovnice pro úlohu s na workeru w: [(klíč, hodnota)]. thr = podíl vláken, se kterými worker převádí (0 = neví se)."""
    gpu = bool(s.get("gpu"))
    lane = str(s.get("lane") or ("gpu" if gpu else "cpu"))
    grp, fam = ("gpu" if gpu else "cpu"), s["fam"]
    px = max(50000.0, _num(s.get("px"), PX_1080))
    out = [(("speed", w, lane), 1.0), (("conc", w, lane), -math.log(max(1.0, _num(conc, 1.0)))), (("res", grp), math.log(px / PX_1080))]
    if fam != "x265":
        out += [(("enc", fam), 1.0), (("own", w, fam), 1.0)]
    elif s.get("pre") and s["pre"] != "slow":                  # o kolik se skutečný poměr předvoleb liší od tabulky
        out.append((("pre", s["pre"]), 1.0))
    kind = s.get("kind") or ""
    if kind and kind != "digital":
        out.append((("preset", kind), 1.0))
    rf = _num(s.get("rf"), 0.0)
    if not gpu and 0 < rf < 64:
        out.append((("rf", "svt" if "svt" in fam else "x26x"), max(-8.0, min(12.0, rf - (28.0 if "svt" in fam else 20.0)))))
    if not gpu:
        out.append((("grain", grp), grain_dev(s.get("gr"), kind, px)))
        if s.get("ox"):
            out.append((("opt", s["ox"]), 1.0))
    if s.get("res_in") == "4K" and px < 3.2e6:
        out.append((("down", grp), 1.0))
    out += [(("flt", grp, t), 1.0) for t in str(s.get("flt") or "").split(",") if t and (t in FILTER_COST or t in ("bm3d", "deband"))]
    if not gpu:
        vk = _num(s.get("vk"), 0.0)
        if vk > 0:
            out.append((("rate",), math.log(max(3000.0, min(120000.0, vk)) / 27000.0)))
        if s.get("mp"):
            out.append((("mp",), 1.0))
        if thr > 0 and thr_ref.get(w):
            out.append((("thr",), math.log(thr / thr_ref[w])))
    return [(k, v) for k, v in out if v]


def _base(s: dict) -> float:
    return math.log(base_speed(s["enc"], bool(s.get("gpu"))) * max(0.01, preset_speed(s["enc"], s.get("pre"))))


def _in_common(v: list) -> tuple:
    """(kolik úloh, součet odchylek) podobných úloh, v = [(o kolik se u úlohy rovnice mýlí, váha)]. Úloha mimo řadu ostatní
    nestrhne; když se ale víc úloh mýlí stejně (celá série), počítají se naplno."""
    x = sorted(e for e, _ in v)
    mid = (x[(len(x) - 1) // 2] + x[len(x) // 2]) / 2 if len(x) > 1 else 0.0
    n = q = 0.0
    for e, g in v:
        g *= min(1.0, 1.5 * NOISE / max(1e-9, min(abs(e), abs(e - mid))))
        n, q = n + g, q + g * e
    return n, q


class EtaModel:
    """Naučená rovnice. learn() vrátí nový objekt, předpověď ho jen čte – během učení platí ten předchozí."""

    def __init__(self):
        self.b, self.threads, self.thr_ref = {}, {}, {}
        self.tests, self.shift = {}, 0.0                       # krátké testy workerů a o kolik se film převádí rychleji, než test čeká
        self.series, self.source, self.recent = {}, {}, {}
        self.count, self.lanes, self.fams = {}, {}, set()
        self.n = 0
        self.size = SizeModel()                                # velikost výsledku (doplní ji learn_size)

    @staticmethod
    def _similar_key(s, w):
        return (w, s["fam"], str(s.get("pre") or ""), s.get("kind") or "", str(s.get("flt") or ""), round(math.log(max(50000.0, _num(s.get("px"), PX_1080)) / PX_1080) / .7))

    def predict(self, s: dict, w: str, conc: float = 1.0, thr: float = 0.0) -> tuple:
        """(čas převodu v s, kolik podobných úloh na tomto workeru, základ): 2 = podobné úlohy tohoto workeru, 1 = úlohy jiných
        workerů nebo méně podobné, 0 = výchozí odhad. s = úloha (viz learn), conc = kolik převodů poběží naráz."""
        lane = str(s.get("lane") or ("gpu" if s.get("gpu") else "cpu"))
        y = _base(s)
        for k, v in _terms(s, w, conc, thr, self.thr_ref):
            q = self.b.get(k)
            if q is None:
                q = _prior(k, self.threads, self.tests)[0]
                if k[0] == "speed":                            # nový worker: podle testu, jinak jako ostatní, přepočtené na jeho vlákna
                    q += self.shift if lane == "cpu" and w in self.tests else self.lanes.get(lane, 0.0)
            y += v * q
        n_ser, e_ser = self.series.get(s.get("series") or None, (0, 0.0))
        n_src, e_src = self.source.get(s.get("src") or None, (0, 0.0))
        n_rec, e_rec = self.recent.get((w, lane), (0, 0.0))
        if n_ser:                                              # díl téže série je i „stejný zdroj“ – počítat jednou
            n_src = e_src = 0
        sw = SERIES * n_ser + SOURCE * n_src + RECENT * n_rec
        y += (SERIES * e_ser + SOURCE * e_src + RECENT * e_rec) / (sw + CAREFUL)
        n = self.count.get(self._similar_key(s, w), 0)
        basis = 2 if n else (1 if s["fam"] in self.fams else 0)
        return max(1.0, _num(s.get("dur"))) / math.exp(max(-7.0, min(7.0, y))), n, basis


def learn(samples: list, now: float, threads: dict = None, tests: dict = None) -> EtaModel:
    """samples = hotové úlohy v pořadí dokončení: w, lane (cpu / výrobce grafiky), gpu, enc, fam, pre, kind, rf, px, res_in, flt, mp,
    vk (datový tok zdroje kb/s), dur, enc_s (čas převodu), conc, thr (podíl vláken, 0 = neví se), ts, series, src, leg, io.
    threads = {worker: počet vláken} pro odhad workeru, který ještě nic nepřevedl, tests = {worker: (rychlost, souběh)} z krátkého testu."""
    m = EtaModel()
    m.threads, m.tests = dict(threads or {}), dict(tests or {})
    rows = [s for s in samples[-KEEP:] if _num(s.get("dur")) > 0 and _num(s.get("enc_s")) > 0]
    m.n = len(rows)
    m.fams = {s["fam"] for s in rows}
    known = {}
    for s in rows:
        if _num(s.get("thr")) > 0:
            known.setdefault(s["w"], []).append(_num(s["thr"]))
    m.thr_ref = {w: math.exp(sum(math.log(x) for x in v) / len(v)) for w, v in known.items()}
    X, y, w0, idx = [], [], [], {}
    for s in rows:
        t = [(idx.setdefault(k, len(idx)), v) for k, v in _terms(s, s["w"], s.get("conc") or 1.0, _num(s.get("thr")), m.thr_ref)]
        X.append(t)
        y.append(math.log(_num(s["dur"]) / max(1.0, _num(s["enc_s"]))) - _base(s))
        w0.append((.1 if s.get("io") else (.6 if s.get("leg") else 1.0)) * .5 ** (max(0.0, now - s["ts"]) / HALF_LIFE_S) / NOISE ** 2)
    n = len(idx)
    if not n:
        return m
    b, err = _ridge(X, y, w0, [_prior(k, m.threads, m.tests) for k in idx], NOISE)
    m.b = dict(zip(idx, b))
    byl = {}
    for (k, *rest), v in m.b.items():
        if k == "speed":
            byl.setdefault(rest[1], []).append(v - _prior(("speed", *rest), m.threads)[0])
    m.lanes = {lane: sum(v) / len(v) for lane, v in byl.items()}
    miss = [m.b["speed", w, "cpu"] - t[0] for w, t in m.tests.items() if ("speed", w, "cpu") in m.b]
    m.shift = sum(miss) / (len(miss) + 1.0)                    # opatrně: jeden naučený worker posune ostatní jen o polovinu
    for s in rows:
        k = m._similar_key(s, s["w"])
        m.count[k] = m.count.get(k, 0) + 1
    near = ({}, {}, {})                                        # série, stejný zdroj, poslední úlohy workeru
    for s, e in list(zip(rows, err))[-NEAR_LAST:]:
        for d, k in zip(near, (s.get("series"), s.get("src"), (s["w"], str(s.get("lane") or ("gpu" if s.get("gpu") else "cpu"))) if now - s["ts"] < RECENT_S else None)):
            if k:
                d.setdefault(k, []).append((e, .1 if s.get("io") else 1.0))
    m.series, m.source, m.recent = ({k: _in_common(v) for k, v in d.items()} for d in near)
    return m


# ------------------------------------------------------------------------------ velikost výsledku (2.20.0-dev.1)
# log(kb/s celého výsledku) = základ + rozlišení + preset + RF + datový tok zdroje + zrno a jas filmu; učí se z hotových úloh stejně jako čas.
# Vliv RF je pevný (změřený na 47 filmech): v historii se RF volí podle filmu, takže by se z ní naučil špatně.
SIZE_NOISE = 0.30
SIZE_RF = {"x26x": -0.17, "svt": -0.06}
SIZE_RF_GRAIN = -0.03                                          # u zrnitých filmů dělá RF víc
# Předvolba x265 při stejném RF (změřeno na 55 filmech: medium ×0,73 proti slow, bez RDOQ kodér víc zahodí); s RDOQ stejně jako slow
SIZE_X265 = {"medium": -0.31, "fast": -0.31, "faster": -0.31, "veryfast": -0.31}
SIZE_PRIOR = {"base": (9.02, .5), "res": (.45, .25), "enc": (0.0, .4), "preset": (0.0, .3), "preset4k": (0.0, .3), "rate": (.45, .25), "rate2": (.08, .1), "down": (-.5, .3),
              "flt": (0.0, .3), "grain": (.95, .25), "luma": (.5, .2), "pre": (0.0, .1), "opt": (0.0, .35)}
OPT_KNOWN = 3                                                  # od kolika hotových filmů se stejným nastavením kodéru odhad ví, co dělá


def rf_size_slope(fam: str, gr, kind: str = "") -> float:
    """O kolik se změní logaritmus velikosti, když se RF zvýší o 1 (u kodérů grafiky a bitrate 0 = neví se)."""
    if "svt" in fam:
        return SIZE_RF["svt"]
    if fam not in ("x265", "x264"):
        return 0.0
    return max(-0.30, min(-0.10, SIZE_RF["x26x"] + SIZE_RF_GRAIN * (math.log(max(0.1, min(GRAIN_MAX, _num(gr))) / 0.8) if _num(gr) > 0 else 0.0)))


def _size_terms(s: dict) -> tuple:
    """(členy rovnice, pevná část) – klíče jako v _terms."""
    fam, kind, px = s["fam"], s.get("kind") or "", max(50000.0, _num(s.get("px"), PX_1080))
    out = [(("base",), 1.0), (("res",), math.log(px / PX_1080))]
    if fam != "x265":
        out.append((("enc", fam), 1.0))
    if kind and kind != "digital":
        out.append((("preset", kind), 1.0))
        if px > 3.2e6:
            out.append((("preset4k", kind), 1.0))
    src = _num(s.get("sk"))                                    # datový tok celého zdroje
    if src > 0:
        r = math.log(max(800.0, min(120000.0, src)) / 30000.0)
        out += [(("rate",), r), (("rate2",), r * r)]
    if s.get("res_in") == "4K" and px < 3.2e6:
        out.append((("down",), 1.0))
    out += [(("flt", t), 1.0) for t in str(s.get("flt") or "").split(",") if t in ("nlmeans", "bm3d", "hqdn3d")]
    out.append((("grain",), grain_dev(s.get("gr"), kind, px)))
    if _num(s.get("y")) > 0:
        out.append((("luma",), math.log(max(25.0, min(180.0, _num(s["y"]))) / LUMA_TYPICAL)))
    if s.get("ox"):
        out.append((("opt", s["ox"]), 1.0))
    pre = str(s.get("pre") or "") if fam == "x265" else ""
    if pre in SIZE_X265:
        out.append((("pre", pre), 1.0))
    rf = _num(s.get("rf"))
    fix = rf_size_slope(fam, s.get("gr"), kind) * (max(8.0, min(40.0, rf)) - (28.0 if "svt" in fam else 20.0)) if rf > 0 else 0.0
    return [(k, v) for k, v in out if v], fix + SIZE_X265.get(pre, 0.0)


class SizeModel:
    """Naučená velikost výsledku. predict() → (bajty, kolikrát se typicky mýlí nahoru i dolů u osmi úloh z deseti)."""

    def __init__(self):
        self.b, self.series, self.source, self.n, self.spread = {}, {}, {}, 0, 1.8
        self.opts = {}                                         # kolik hotových filmů bylo převedeno s kterým nastavením kodéru (opts_key)

    def known(self, ox: str) -> bool:
        """Má odhad zkušenost s tímhle nastavením kodéru? ("" = presety HB Clusteru, na nich stojí výchozí hodnoty)"""
        return not ox or self.opts.get(ox, 0) >= OPT_KNOWN

    def predict(self, s: dict) -> tuple:
        t, fix = _size_terms(s)
        y = fix + sum(v * self.b.get(k, SIZE_PRIOR[k[0]][0]) for k, v in t)
        n_ser, e_ser = self.series.get(s.get("series") or None, (0, 0.0))
        n_src, e_src = self.source.get(s.get("src") or None, (0, 0.0)) if not n_ser else (0, 0.0)
        y += (SERIES * e_ser + 2.0 * e_src) / (SERIES * n_ser + 2.0 * n_src + 1.0)
        near = n_ser + n_src
        sp = 1.0 + (self.spread - 1.0) * (0.5 if near >= 2 else 1.0)
        if not self.known(s.get("ox") or ""):                  # co dělá neznámé nastavení, se neví: o to je rozmezí širší (osm z deseti)
            sp = math.exp(math.hypot(math.log(sp), 1.28 * SIZE_PRIOR["opt"][1]))
        return math.exp(max(4.0, min(12.5, y))) * 125.0 * max(1.0, _num(s.get("dur"))), sp


def learn_size(samples: list, now: float) -> SizeModel:
    """samples jako u learn(); potřebuje out_gb (velikost výsledku) a src_gb. Části filmu se neučí."""
    m = SizeModel()
    rows = [dict(s, sk=_num(s.get("src_gb")) * 1024 ** 3 / 125.0 / s["dur"]) for s in samples[-KEEP:] if _num(s.get("out_gb")) > 0.01 and _num(s.get("dur")) > 300 and not s.get("part") and not s.get("gpu")]
    m.n = len(rows)
    X, y, w0, idx = [], [], [], {}
    for s in rows:
        if s.get("ox"):
            m.opts[s["ox"]] = m.opts.get(s["ox"], 0) + 1
        t, fix = _size_terms(s)
        X.append([(idx.setdefault(k, len(idx)), v) for k, v in t])
        y.append(math.log(_num(s["out_gb"]) * 1024 ** 3 / 125.0 / s["dur"]) - fix)
        w0.append(.5 ** (2 * max(0.0, now - s["ts"]) / HALF_LIFE_S) / SIZE_NOISE ** 2)
    if not idx:
        return m
    b, err = _ridge(X, y, w0, [SIZE_PRIOR[k[0]] for k in idx], SIZE_NOISE)
    m.b = dict(zip(idx, b))
    near = ({}, {})
    for s, e in list(zip(rows, err))[-NEAR_LAST:]:
        for d, k in zip(near, (s.get("series"), s.get("src"))):
            if k:
                d.setdefault(k, []).append((e, 1.0))
    m.series, m.source = ({k: _in_common(v) for k, v in d.items()} for d in near)
    if len(err) >= 20:
        a = sorted(abs(e) for e in err[-300:])
        m.spread = max(1.2, min(2.5, math.exp(a[int(.8 * len(a))])))
    return m
