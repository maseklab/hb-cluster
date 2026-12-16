# ==============================================================================
# HB CLUSTER MANAGER - TITULY DISKU JAKO V MAKEMKV (disc_titles.py, 2.16.0-dev.5 – Nové úlohy)
# ==============================================================================
"""Rozbor titulů disku pro seznam se zaškrtáváním (Nové úlohy → detail zdroje). Jen čisté funkce nad strukturou
disku z disc_structure.py (playlisty Blu-ray: úseky = klip + začátek + konec, délky, kapitoly, jazyky stop) –
nic nečte z disku a nic nezapisuje.

Každý titul dostane:
- rozdíl proti hlavnímu filmu podle úseků: shodné úseky (jiné stopy), jiný začátek, jiný konec, jiný začátek i konec,
  jiné uprostřed (± čas), část filmu, jiný obsah,
- štítek s nízkou jistotou (jen podle struktury, ne podle obrazu): hlavní film, jiný střih, jazyková verze,
  Přehrát vše (z kterých titulů se skládá), část filmu, trailer, krátký klip, duplicita, bonus,
- příznak „skrytý“ (krátké klipy a duplicity – v seznamu až po „Zobrazit skryté“).

Za disk navíc: hlavní film (mezi playlisty se stejnými úseky přednost ten s jazyky z pravidel stop), verze filmu,
na které se má Manager zeptat (víc střihů / jazyková verze s prvním jazykem, který hlavní film nemá), a upozornění
„disk možná obsahuje díly“ (nejdelší titul je Přehrát vše z dlouhých, podobně dlouhých titulů).

DVD nemá strukturu úseků (čte se jen skenem HandBrake) – dostane štítky jen podle délek, kapitol a jazyků."""

TICKS_PER_SEC = 45000

# Hranice (sekundy / podíly). Hranici krátkých klipů nastavuje uživatel (Nastavení → Nové úlohy, výchozí 120 s jako
# MakeMKV); ostatní jsou pevné – testy s krátkými syntetickými disky je mění přes LIMITS.
LIMITS = {
    "short_s": 120.0,          # kratší tituly jsou „krátký klip“ a schovají se
    "trailer_min_s": 45.0,     # délka, podle které titul dostane nápovědu „možná trailer“ (jeden úsek, jiný obsah)
    "trailer_max_s": 210.0,
    "cut_min_frac": 0.70,      # jiný střih / verze: aspoň 70 % délky hlavního filmu
    "lang_max_delta_s": 240.0, # jazyková verze se liší začátkem / koncem nejvýš o 4 min (jinak spíš jiný střih)
    "same_frac": 0.90,         # úsek je společný, když ho z 90 % pokrývá úsek téhož klipu ve druhém titulu
    "other_frac": 0.50,        # pod 50 % společného času = jiný obsah (bonus)
    "near_equal_frac": 0.98,   # hlavní film: playlisty skoro stejné délky se stejnými úseky
    "episode_min_s": 900.0,    # Přehrát vše z dílů: každý aspoň 15 min
    "episode_ratio": 1.6,      # … a podobně dlouhé (nejdelší / nejkratší)
    "dup_tol_s": 1.0,          # DVD: duplicita = stejná délka ±1 s, kapitoly a jazyky
}

LABELS = ("main", "cut", "lang", "playall", "part", "trailer", "short", "dup", "extra")
DIFF_TYPES = ("main", "same", "start", "end", "start_end", "middle", "part", "other")

# Druhy bonusů (Plex: názvy podsložek; ostatní knihovny podle prep_rules.extras_folder)
EXTRA_KINDS = ("behindthescenes", "deleted", "featurettes", "interviews", "scenes", "shorts", "trailers", "other")


def _lim(limits, k):
    return float((limits or {}).get(k, LIMITS[k]))


def title_key(t: dict) -> str:
    """Stabilní klíč titulu: playlist u Blu-ray („00800.mpls“), jinak číslo titulu HandBrake („t3“)."""
    m = str((t or {}).get("mpls") or "").strip()
    return m.lower() if m else "t%d" % int((t or {}).get("hb") or 0)


def _segs(t: dict) -> list:
    out = []
    for s in (t or {}).get("segments") or []:
        try:
            c, i, o = str(s[0]), int(s[1]), int(s[2])
        except (TypeError, ValueError, IndexError):
            continue
        out.append((c, i, max(i, o)))
    return out


def _seg_s(seg) -> float:
    return max(0, seg[2] - seg[1]) / TICKS_PER_SEC


def _shared_flags(sa: list, sb: list, frac: float) -> list:
    """U každého úseku sa: True, když ho úseky téhož klipu v sb pokrývají aspoň z „frac“."""
    by_clip = {}
    for c, i, o in sb:
        by_clip.setdefault(c, []).append((i, o))
    flags = []
    for c, i, o in sa:
        ln = max(1, o - i)
        ov = 0
        for bi, bo in by_clip.get(c, ()):
            ov += max(0, min(o, bo) - max(i, bi))
        flags.append(min(ov, ln) >= frac * ln)
    return flags


def _where(flags: list) -> set:
    """Kde leží nesdílené úseky: start / middle / end; prázdná množina = všechno sdílené, {"all"} = nic."""
    if not flags or all(flags):
        return set()
    if not any(flags):
        return {"all"}
    first = flags.index(True)
    last = len(flags) - 1 - flags[::-1].index(True)
    pos = set()
    if first > 0:
        pos.add("start")
    if last < len(flags) - 1:
        pos.add("end")
    if any(not f for f in flags[first:last + 1]):
        pos.add("middle")
    return pos


def _time(segs: list, flags: list = None, want=True) -> float:
    return sum(_seg_s(s) for k, s in enumerate(segs) if flags is None or flags[k] == want)


def compare(t: dict, m: dict, limits: dict = None) -> dict:
    """Rozdíl titulu t proti hlavnímu filmu m podle úseků.
    → {"type": same/start/end/start_end/middle/part/other, "delta": s (t − m), "shared": podíl času t sdílený s m}"""
    st, sm = _segs(t), _segs(m)
    dur_t = float(t.get("duration") or _time(st))
    dur_m = float(m.get("duration") or _time(sm))
    out = {"type": "other", "delta": round(dur_t - dur_m, 3), "shared": 0.0}
    if not st or not sm:
        return out
    frac = _lim(limits, "same_frac")
    ft, fm = _shared_flags(st, sm, frac), _shared_flags(sm, st, frac)
    tt = _time(st) or 1e-9
    out["shared"] = round(_time(st, ft, True) / tt, 4)
    if out["shared"] < _lim(limits, "other_frac"):
        return out
    pt, pm = _where(ft), _where(fm)
    if not pt and not pm:
        same_order = [(c, i, o) for c, i, o in st] == [(c, i, o) for c, i, o in sm]
        out["type"] = "same" if same_order else "middle"
        return out
    if not pt and dur_t < _lim(limits, "cut_min_frac") * dur_m:
        out["type"] = "part"                      # celý titul leží ve filmu a je výrazně kratší (scéna, akt)
        return out
    pos = (pt | pm) - {"all"}
    if "middle" in pos:
        out["type"] = "middle"
    elif pos == {"start"}:
        out["type"] = "start"
    elif pos == {"end"}:
        out["type"] = "end"
    elif pos == {"start", "end"}:
        out["type"] = "start_end"
    else:
        out["type"] = "middle"
    return out


def _lang_list(items) -> list:
    return [str((x or {}).get("lang") or "und").lower() for x in items or []]


def _lang_score(t: dict, langs: list) -> tuple:
    """Kolik jazyků z pravidel stop titul má (první jazyk ve zvuku má přednost)."""
    a = set(_lang_list(t.get("audio")))
    s = set(_lang_list(t.get("subs")))
    want = [x for x in (langs or []) if x and x != "und"]
    first = want[0] if want else ""
    return (1 if first and first in a else 0, sum(1 for x in want if x in a), sum(1 for x in want if x in s))


def _lang_count(t: dict) -> tuple:
    """Kolik jazyků titul má celkem (zvuk, zvukové stopy, titulky) – když uživatel žádné nevybral."""
    a, s = _lang_list(t.get("audio")), _lang_list(t.get("subs"))
    return (len(set(a)), len(a), len(set(s)))


def _video_titles(titles: list) -> list:
    return [t for t in titles or [] if ((t.get("video") or {}).get("codec") or not t.get("video"))]


def pick_main(titles: list, langs: list = None, limits: dict = None) -> dict:
    """Hlavní film: nejdelší titul s obrazem (při shodě víc kapitol, nižší číslo – jako dosud); mezi playlisty skoro
    stejné délky se stejnými úseky přednost ten, který má jazyky z pravidel stop (čeština jen v jednom z nich), bez
    vybraných jazyků ten, který jich má nejvíc (zůstávají všechny, 2.16.0-dev.24)."""
    vt = _video_titles(titles)
    if not vt:
        return None
    vt = sorted(vt, key=lambda t: (-round(float(t.get("duration") or 0)), -int(t.get("chapters") or 0), int(t.get("hb") or 0)))
    best = vt[0]
    seq = _segs(best)
    if not seq:
        return best
    ne = _lim(limits, "near_equal_frac")
    twins = [t for t in vt if float(t.get("duration") or 0) >= ne * float(best.get("duration") or 0) and _segs(t) == seq]
    if len(twins) < 2:
        return best
    chosen = any(x and x != "und" for x in langs or [])
    score = (lambda t: _lang_score(t, langs)) if chosen else _lang_count
    twins.sort(key=lambda t: tuple(-x for x in score(t)) + (-int(t.get("chapters") or 0), int(t.get("hb") or 0)))
    return twins[0]


def _find_playall(titles: list) -> dict:
    """Přehrát vše: titul, jehož úseky jsou za sebou úseky aspoň dvou jiných titulů (v pořadí). → {klíč: [čísla titulů]}"""
    by_first = {}
    for t in titles:
        s = _segs(t)
        if s:
            by_first.setdefault(s[0], []).append(t)
    out = {}
    for p in titles:
        sp = _segs(p)
        if len(sp) < 2:
            continue
        pos, parts = 0, []
        while pos < len(sp):
            # S6 (2.16.0-dev.16, AUD-3.4): částí může být jen kratší titul – druhé Přehrát vše (jiný jazyk, stejné úseky)
            # jako kandidát dřív hledání hned ukončilo a seriál se dvěma Přehrát vše se nepoznal
            cands = [t for t in by_first.get(sp[pos], ()) if t is not p and len(_segs(t)) < len(sp)
                     and _segs(t) == sp[pos:pos + len(_segs(t))]]
            if not cands:
                break
            c = max(cands, key=lambda t: len(_segs(t)))
            if len(_segs(c)) >= len(sp):
                break
            parts.append(c)
            pos += len(_segs(c))
        if pos == len(sp) and len(parts) >= 2:
            out[title_key(p)] = [int(c.get("hb") or 0) for c in parts]
    return out


def classify(titles: list, main_key: str = "", langs: list = None, short_s: float = None, limits: dict = None) -> dict:
    """Rozbor titulů Blu-ray (struktura z disc_structure, pole „segments“). main_key = playlist hlavního filmu (podle
    skenu HandBrake), jinak se vybere pick_main.
    → {"main": klíč, "titles": {klíč: {"label", "diff", "of", "hidden", "in_playall"}}, "versions": [klíče],
       "episodes": bool}"""
    lim = dict(LIMITS, **(limits or {}))
    if short_s is not None:
        lim["short_s"] = float(short_s)
    titles = [t for t in titles or [] if t]
    main = None
    if main_key:
        main = next((t for t in titles if title_key(t) == str(main_key).lower()), None)
    if main is None:
        main = pick_main(titles, langs, lim)
    res = {"main": title_key(main) if main else "", "titles": {}, "versions": [], "episodes": False}
    if main is None:
        for t in titles:
            res["titles"][title_key(t)] = {"label": "extra", "diff": {"type": "other", "delta": 0.0, "shared": 0.0},
                                           "of": [], "hidden": False, "in_playall": []}
        return res
    playall = _find_playall(titles)
    in_pa = {}
    for pk, comps in playall.items():
        for hb in comps:
            in_pa.setdefault(hb, []).append(pk)
    dur_m = float(main.get("duration") or 0)
    seen_same = {}
    for t in titles:
        k = title_key(t)
        dur = float(t.get("duration") or 0)
        nseg = len(_segs(t))
        e = {"of": [], "hidden": False, "in_playall": in_pa.get(int(t.get("hb") or 0), [])}
        if t is main:
            e["label"], e["diff"] = "main", {"type": "main", "delta": 0.0, "shared": 1.0}
        else:
            d = compare(t, main, lim)
            e["diff"] = d
            typ = d["type"]
            if typ == "same":
                same_streams = (_lang_list(t.get("audio")) == _lang_list(main.get("audio"))
                                and _lang_list(t.get("subs")) == _lang_list(main.get("subs")))
                if same_streams:
                    e["label"], e["hidden"] = "dup", True
                    e["of"] = [int(main.get("hb") or 0)]
                else:
                    sig = (tuple(_lang_list(t.get("audio"))), tuple(_lang_list(t.get("subs"))))
                    if sig in seen_same:                  # stejné úseky i jazyky jako jiná jazyková verze
                        e["label"], e["hidden"] = "dup", True
                        e["of"] = [seen_same[sig]]
                    else:
                        seen_same[sig] = int(t.get("hb") or 0)
                        e["label"] = "lang"
            elif typ in ("start", "end", "start_end"):
                e["label"] = "lang" if abs(d["delta"]) <= lim["lang_max_delta_s"] else "cut"
            elif typ == "middle":
                e["label"] = "cut" if dur >= lim["cut_min_frac"] * dur_m else "part"
            elif typ == "part":
                e["label"] = "part"
            else:
                if k in playall:
                    e["label"] = "playall"
                    e["of"] = list(playall[k])
                elif nseg <= 1 and lim["trailer_min_s"] <= dur <= lim["trailer_max_s"]:
                    e["label"] = "trailer"
                elif dur < lim["short_s"]:
                    e["label"] = "short"
                else:
                    e["label"] = "extra"
            if e["label"] in ("trailer", "extra", "short", "part") and dur < lim["short_s"]:
                e["hidden"] = True
        res["titles"][k] = e
    if title_key(main) in playall:
        comps = [t for t in titles if int(t.get("hb") or 0) in playall[title_key(main)]]
        ds = [float(t.get("duration") or 0) for t in comps]
        if len(ds) >= 2 and min(ds) >= lim["episode_min_s"] and max(ds) <= lim["episode_ratio"] * min(ds):
            res["episodes"] = True
        res["titles"][title_key(main)]["of"] = list(playall[title_key(main)])
    # verze filmu, na které se zeptat: jiné střihy (aspoň 70 % délky) a jazykové verze s prvním jazykem, který
    # hlavní film nemá ve zvuku
    first = next((x for x in (langs or []) if x and x != "und"), "")
    main_has_first = first in set(_lang_list(main.get("audio"))) if first else True
    vers = []
    for t in titles:
        k = title_key(t)
        e = res["titles"].get(k) or {}
        if t is main:
            continue
        if e.get("label") == "cut" and float(t.get("duration") or 0) >= lim["cut_min_frac"] * dur_m:
            vers.append(k)
        elif e.get("label") == "lang" and first and not main_has_first and first in set(_lang_list(t.get("audio"))):
            vers.append(k)
    if vers:
        res["versions"] = [title_key(main)] + vers
    return res


def classify_scanned(titles: list, main_hb: int, langs: list = None, short_s: float = None, limits: dict = None) -> dict:
    """DVD (a jiné disky bez struktury úseků): jen délky, kapitoly a jazyky ze skenu HandBrake.
    titles = [{"hb", "duration", "chapters", "audio": [{"lang"}], "subs": [{"lang"}]}]."""
    lim = dict(LIMITS, **(limits or {}))
    if short_s is not None:
        lim["short_s"] = float(short_s)
    titles = [t for t in titles or [] if t]
    main = next((t for t in titles if int(t.get("hb") or 0) == int(main_hb or 0)), None)
    if main is None and titles:
        main = max(titles, key=lambda t: (float(t.get("duration") or 0), int(t.get("chapters") or 0)))
    res = {"main": title_key(main) if main else "", "titles": {}, "versions": [], "episodes": False}
    if main is None:
        return res
    dur_m = float(main.get("duration") or 0)
    # S6 (2.16.0-dev.16, AUD-3.5): podpis hlavního filmu znát předem – kopie hlavního filmu s nižším číslem titulu
    # (DVD: hlavní film je titul 2, titul 1 jeho kopie) byla dřív „jiná verze“ a zdroj hlásil více verzí filmu
    sigs = {(round(dur_m), int(main.get("chapters") or 0), tuple(_lang_list(main.get("audio")))): int(main.get("hb") or 0)}
    for t in sorted(titles, key=lambda x: int(x.get("hb") or 0)):
        k = title_key(t)
        dur = float(t.get("duration") or 0)
        e = {"of": [], "hidden": False, "in_playall": [], "diff": {"type": "other", "delta": round(dur - dur_m, 3), "shared": 0.0}}
        if t is main:
            e["label"], e["diff"] = "main", {"type": "main", "delta": 0.0, "shared": 1.0}
            sigs[(round(dur), int(t.get("chapters") or 0), tuple(_lang_list(t.get("audio"))))] = int(t.get("hb") or 0)
            res["titles"][k] = e
            continue
        sig = (round(dur), int(t.get("chapters") or 0), tuple(_lang_list(t.get("audio"))))
        dup_of = next((hb for s, hb in sigs.items() if abs(s[0] - sig[0]) <= lim["dup_tol_s"] and s[1:] == sig[1:]), None)
        if dup_of is not None:
            e["label"], e["hidden"], e["of"] = "dup", True, [dup_of]
        elif dur >= lim["cut_min_frac"] * dur_m:
            e["label"] = "cut"
        elif lim["trailer_min_s"] <= dur <= lim["trailer_max_s"]:
            e["label"] = "trailer"
        elif dur < lim["short_s"]:
            e["label"] = "short"
        else:
            e["label"] = "extra"
        if e["label"] in ("trailer", "short", "extra") and dur < lim["short_s"]:
            e["hidden"] = True
        sigs.setdefault(sig, int(t.get("hb") or 0))
        res["titles"][k] = e
    vers = [k for k, e in res["titles"].items() if e.get("label") == "cut"]
    if vers:
        res["versions"] = [title_key(main)] + vers
    return res
