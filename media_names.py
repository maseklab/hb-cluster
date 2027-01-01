# ==============================================================================
# HB CLUSTER MANAGER - NÁZVY SOUBORŮ A SLOŽEK (media_names.py, 2.16.0)
# ==============================================================================
"""Rozpoznání obsahu podle názvů (záložka Nové úlohy, 2.16.0-dev.2): díly a série seriálů v různých zápisech,
REMUX, ukázky (sample). Jen čisté funkce nad řetězci – nic nečte z disku ani nemění.

Díl seriálu: S01E02, s1e2, S01.E02, S01 E02, S01E02E03, S01E02-E03, 1x02, 01x02-03, „Season 1 Episode 2“ a obdoby
v dalších jazycích, „1. série 2. díl“; samotný díl (E05, Ep 05, Episode 5, Díl 5, Folge 5 …) jen spolu se sérií ze
složky. Série: Season 1, S01, S01D01 (disk série), Series 2, Série / Řada / Staffel / Saison / Temporada … 2,
„2. série“, rozsahy S01-S03 a „Complete Series“. Samotné „COMPLETE“ seriál neznamená (u disků = celý disk).
Číslované díly bez série (anime: „Show - 01“) se poznají až ze skupiny aspoň 3 souborů s čísly od 0 nebo 1."""

import re

_SEP = r"[ ._\-]"
# S01E02 (+ další díly E03 / -E03 / -03)
# 2.16.0-dev.15 (P10, AUD-3.11c): „-4K“, „-576i“, „-10bit“, „-5.1“ za dílem nejsou rozsah dílů (číslo před písmenem
# nebo desetinnou tečkou je technický údaj)
_SXE_RE = re.compile(r"(?<![a-z0-9])s(\d{1,2})" + _SEP + r"?e(\d{1,3})((?:" + _SEP + r"?-?" + _SEP + r"?e\d{1,3}(?![0-9a-z])|-\d{1,3}(?![0-9a-z]|\.\d(?!\d)))*)(?![0-9])", re.I)
# 1x02 / 01x02-03 (ne rozlišení 1920x1080: série nejvýš 2 číslice, před ní nesmí být číslice ani písmeno)
_NXN_RE = re.compile(r"(?<![a-z0-9])(\d{1,2})x(\d{2,3})((?:-\d{2,3})*)(?![0-9p])", re.I)
_SEASON_WORDS = r"(?:season|seasons|series|s[ée]rie|serie|s[ée]rii|řada|rada|staffel|saison|temporada|stagione|seizoen|" \
                r"sezon|sez[óo]na|s[äa]song|s[æa]son|kausi|[ée]vad)"
_EP_WORDS = r"(?:episode|episodes|ep|epizoda|epizody|d[íi]l|folge|[ée]pisode|episodio|aflevering|afl|odcinek|jakso)"
# Season 1 Episode 2 / Staffel 1 Folge 2 / Řada 1 Díl 2
_WORDS_RE = re.compile(_SEASON_WORDS + _SEP + r"*(\d{1,2})" + _SEP + r"*(?:,|-)?" + _SEP + r"*" + _EP_WORDS + r"\.?" + _SEP + r"*(\d{1,3})(?![0-9])", re.I)
# 1. série, 2. díl / 1. řada 2. díl
_CZ_RE = re.compile(r"(?<![0-9])(\d{1,2})\." + _SEP + r"*(?:s[ée]rie|řada|rada)\W{0,4}(\d{1,3})\." + _SEP + r"*(?:d[íi]l|epizoda)", re.I)
# samotný díl (série ze složky): E05, Ep 05, Ep.05, Episode 5, Díl 5, Folge 5 …
_EP_ONLY_RE = re.compile(r"(?<![a-z0-9])(?:e|" + _EP_WORDS + r")\.?" + _SEP + r"*(\d{1,3})(?![0-9])", re.I)

# Série v názvu složky / disku
_SEASON_TOKEN_RE = re.compile(r"(?<![a-z0-9])s(\d{1,2})(?:" + _SEP + r"?d(?:isc|isk)?" + _SEP + r"?\d{1,2})?(?![0-9a-z])", re.I)
_SEASON_RANGE_RE = re.compile(r"(?<![a-z0-9])s(\d{1,2})" + _SEP + r"?-" + _SEP + r"?s?(\d{1,2})(?![0-9a-z])", re.I)
_SEASON_WORD_RE = re.compile(r"(?<![a-z])" + _SEASON_WORDS + _SEP + r"*(\d{1,2})(?:" + _SEP + r"*-" + _SEP + r"*(\d{1,2}))?(?![0-9])", re.I)
_SEASON_WORD_REV_RE = re.compile(r"(?<![0-9])(\d{1,2})\." + _SEP + r"*(?:s[ée]rie|řada|rada|staffel|saison|[ée]vad|sezona|sezóna)(?![a-z])", re.I)
_COMPLETE_SERIES_RE = re.compile(r"complete" + _SEP + r"*(?:series|seasons|season)|kompletn[íi]" + _SEP + r"*(?:seri[áa]l|s[ée]rie)|"
                                 r"(?:all|v[šs]echny)" + _SEP + r"*(?:seasons|s[ée]rie)", re.I)

_REMUX_RE = re.compile(r"remux", re.I)
_YEAR_RE = re.compile(r"(?<![0-9])(19[0-9]{2}|20[0-9]{2})(?![0-9])")
# Technické údaje v názvu (aby se číslo dílu nespletlo s rozlišením, kodekem nebo kanály)
_NOISE_RE = re.compile(r"\[[^\]]*\]|\([^)]*\)|\{[^}]*\}|(?<![a-z0-9])(?:\d{3,4}[pi]|\d{3,4}x\d{3,4}|[xh]\.?26[45]|hevc|avc|"
                       r"10.?bit|8.?bit|\d\.\d(?:\.\d)?|dts(?:-?hd)?|truehd|atmos|aac\d?|ddp?\d?|ac3|flac|opus|uhd|hdr\d*|"
                       r"web(?:-?dl|rip)?|blu-?ray|bdrip|remux|dv|sdr|hlg)(?![a-z0-9])", re.I)
_NUM_RE = re.compile(r"(?<![0-9])(\d{1,3})(?![0-9])")


def _fmt_ep(season, episode, last=None) -> str:
    e = f"E{int(episode):02d}" + (f"-E{int(last):02d}" if last is not None and int(last) != int(episode) else "")
    return (f"S{int(season):02d}" if season is not None else "") + e


def episode_of(name: str, season_hint=None):
    """Díl seriálu z názvu souboru → (série nebo None, první díl, poslední díl) nebo None.
    season_hint = číslo série ze složky (pro samotné „E05“, „Episode 5“ apod.)."""
    stem = re.sub(r"\.[a-z0-9]{2,4}$", "", str(name or ""), flags=re.I)
    m = _SXE_RE.search(stem)
    if m:
        more = re.findall(r"\d{1,3}", m.group(3) or "")
        return int(m.group(1)), int(m.group(2)), int(more[-1]) if more else int(m.group(2))
    m = _WORDS_RE.search(stem)
    if m:
        return int(m.group(1)), int(m.group(2)), int(m.group(2))
    m = _CZ_RE.search(stem)
    if m:
        return int(m.group(1)), int(m.group(2)), int(m.group(2))
    m = _NXN_RE.search(stem)
    if m:
        more = re.findall(r"\d{2,3}", m.group(3) or "")
        return int(m.group(1)), int(m.group(2)), int(more[-1]) if more else int(m.group(2))
    if season_hint is not None:
        m = _EP_ONLY_RE.search(stem)
        if m:
            return int(season_hint), int(m.group(1)), int(m.group(1))
    return None


def episode_label(name: str, season_hint=None) -> str:
    """Štítek dílu pro výběr zdrojů („S01E02“, „S01E02-E03“) nebo ""."""
    ep = episode_of(name, season_hint)
    if not ep:
        return ""
    return _fmt_ep(ep[0], ep[1], ep[2])


def seasons_of_name(name: str):
    """Série v názvu složky nebo disku → seznam čísel série (prázdný = žádná). „Complete Series“ → [0] (bez čísla)."""
    s = str(name or "")
    if _SXE_RE.search(s) or _NXN_RE.search(s):            # složka jednoho dílu
        ep = episode_of(s)
        return [ep[0]] if ep and ep[0] is not None else []
    out = []
    m = _SEASON_RANGE_RE.search(s)
    if m:
        a, b = int(m.group(1)), int(m.group(2))
        if a <= b <= a + 40:
            return list(range(a, b + 1))
    for m in _SEASON_WORD_RE.finditer(s):
        a = int(m.group(1))
        b = int(m.group(2)) if m.group(2) else a
        out += list(range(a, b + 1)) if a <= b <= a + 40 else [a]
    for m in _SEASON_WORD_REV_RE.finditer(s):
        out.append(int(m.group(1)))
    for m in _SEASON_TOKEN_RE.finditer(s):
        out.append(int(m.group(1)))
    if not out and _COMPLETE_SERIES_RE.search(s):
        out = [0]
    return sorted(set(out))


def is_remux(name: str) -> bool:
    return bool(_REMUX_RE.search(str(name or "")))


def numbered_episodes(names) -> int:
    """Číslované díly bez série (anime „Show - 01“): skupina aspoň 3 souborů, které se liší jen jedním číslem, čísla
    od 0 nebo 1 a skoro bez mezer, a ne sbírka filmů s různými roky. → počet dílů (0 = nic)."""
    groups = {}
    for n in names or []:
        stem = re.sub(r"\.[a-z0-9]{2,4}$", "", str(n), flags=re.I)
        years = tuple(_YEAR_RE.findall(stem))
        clean = _NOISE_RE.sub(" ", _YEAR_RE.sub(" ", stem)).lower()
        parts = _NUM_RE.split(clean)                       # [text, číslo, text, číslo, …, text]
        nums = tuple(int(x) for x in parts[1::2])
        if not nums:
            continue
        texts = tuple(re.sub(r"[\W_]+", " ", t).strip() for t in parts[0::2])
        groups.setdefault(texts, []).append((nums, years))
    best = 0
    for items in groups.values():
        if len(items) < 3:
            continue
        if len({y for _, ys in items for y in ys}) > 1:      # různé roky = sbírka filmů (Toy Story 2, 3, 4)
            continue
        k = len(items[0][0])
        varying = [i for i in range(k) if len({nums[i] for nums, _ in items}) > 1]
        if len(varying) != 1:
            continue
        vals = sorted({nums[varying[0]] for nums, _ in items})
        if len(vals) < 3 or vals[0] > 1 or (vals[-1] - vals[0] + 1) > 1.5 * len(vals):
            continue
        best = max(best, len(vals))
    return best


def _show_key(name: str) -> str:
    """Název pořadu = text před označením dílu (pro rozlišení složky s jedním seriálem od složky s více seriály)."""
    stem = re.sub(r"\.[a-z0-9]{2,4}$", "", str(name or ""), flags=re.I)
    cut = len(stem)
    for rx in (_SXE_RE, _NXN_RE, _WORDS_RE, _CZ_RE, _EP_ONLY_RE):
        m = rx.search(stem)
        if m:
            cut = min(cut, m.start())
    return re.sub(r"[\W_]+", " ", _YEAR_RE.sub(" ", stem[:cut]).lower()).strip()


def series_summary(folder_name: str, child_dirs=(), videos=(), direct_videos=()):
    """Je složka seriál (nebo série seriálu)? → {"seasons": [..], "episodes": n} nebo None.
    child_dirs = názvy přímých podsložek (i složek disků), videos = názvy videosouborů bez ukázek ve složce
    i podsložkách, direct_videos = jen přímo ve složce. Složka, ve které je seriálů víc (nebo filmy a jeden seriál),
    seriálem není."""
    own = seasons_of_name(folder_name)
    hint = own[0] if len(own) == 1 and own[0] > 0 else None
    eps, ep_files, shows = set(), 0, {}
    for n in videos or []:
        ep = episode_of(n, hint)
        if ep:
            ep_files += 1
            eps.add((ep[0], ep[1]))
            k = _show_key(n)
            shows[k] = shows.get(k, 0) + 1
    child_seasons, n_child = set(), 0
    dirs = list(child_dirs or [])
    for d in dirs:
        ss = [x for x in seasons_of_name(d) if x > 0]
        if ss:
            n_child += 1
            child_seasons.update(ss)
    n_vid = len(list(videos or []))
    numbered = 0 if eps else numbered_episodes(direct_videos)
    one_show = bool(shows) and max(shows.values()) >= 0.6 * ep_files
    # 2.16.0-dev.31: série ve složkách / ISO s řadou v názvu – jen když vedle nich neleží samostatné filmy (jedno ISO
    # „… S01“ vedle filmu a dílu jiného seriálu dřív udělalo ze složky seriál)
    non_ep = n_vid - ep_files
    is_series = (bool(own)
                 or (n_child >= 1 and n_child >= len(dirs) / 2 and non_ep <= (n_child + ep_files) // 10)
                 or (ep_files >= 2 and n_vid - ep_files <= max(1, n_vid // 10) and one_show)
                 or numbered >= 3)
    if not is_series:
        return None
    seasons = {e[0] for e in eps if e[0] is not None} | child_seasons | {x for x in own if x > 0}
    return {"seasons": sorted(seasons)[:100], "episodes": len(eps) or numbered}


# ------------------------------------------------------------------------------ název a rok filmu (2.16.0-dev.4)
# Jedna funkce pro sloupec Film v Nových úlohách, řazení podle roku i šablonu názvů výstupu.
_EXT_RE = re.compile(r"\.(mkv|mp4|m4v|ts|m2ts|mts|mov|avi|webm|mpg|mpeg|wmv|iso)$", re.I)
_EDITIONS = (
    (r"director'?s" + _SEP + r"*cut", "Director's Cut"), (r"extended" + _SEP + r"*(?:edition|cut|version)?", "Extended"),
    (r"theatrical" + _SEP + r"*(?:cut|edition|version)?", "Theatrical"), (r"unrated", "Unrated"), (r"uncut", "Uncut"),
    (r"final" + _SEP + r"*cut", "Final Cut"), (r"ultimate" + _SEP + r"*(?:edition|cut)", "Ultimate Edition"),
    (r"special" + _SEP + r"*edition", "Special Edition"), (r"collector'?s" + _SEP + r"*edition", "Collector's Edition"),
    (r"anniversary" + _SEP + r"*edition", "Anniversary Edition"), (r"open" + _SEP + r"*matte", "Open Matte"),
    (r"remastered", "Remastered"), (r"imax", "IMAX"), (r"criterion", "Criterion"), (r"redux", "Redux"),
)
_EDITION_RES = [(re.compile(r"(?<![a-z])" + rx + r"(?![a-z])", re.I), label) for rx, label in _EDITIONS]
_EXTRA_RE = re.compile(r"(?<![a-z])(?:extras?|bonus(?:es)?|featurettes?|trailers?|behind" + _SEP + r"*the" + _SEP +
                       r"*scenes|deleted" + _SEP + r"*scenes|making" + _SEP + r"*of)(?![a-z])", re.I)
# Začátek technické části názvu vydání (po roce nebo bez roku): rozlišení, zdroj, kodek …
_TECH_START_RE = re.compile(r"(?<![a-z0-9])(?:\d{3,4}[pi]|4k|uhd|hdr\d*|dv|sdr|blu-?ray|bdrip|brrip|bdremux|remux|web(?:-?dl|rip)?|"
                            r"hdtv|dvd(?:rip|5|9)?|[xh]\.?26[45]|hevc|avc|av1|10.?bit|dts(?:-?hd)?|truehd|atmos|ddp?5\.1|"
                            r"aac|ac3|flac|multi|complete|proper|repack|internal|limited)(?![a-z0-9])", re.I)
_DISC_LABEL_RE = re.compile(r"^[A-Z0-9_]+$")
# Sběrné složky stahování a knihoven (2.16.0-dev.15, P10): u štítku disku („DEVILS_OWN_P3“) se název bere ze složky
# nad diskem, jen když je to složka vydání filmu – ne „radarr“, „complete_nzb“, „Movies“…
_GENERIC_DIRS = {
    "radarr", "sonarr", "lidarr", "readarr", "whisparr", "prowlarr", "sabnzbd", "nzbget", "qbittorrent", "transmission",
    "deluge", "rtorrent", "jdownloader", "complete", "completed", "complete nzb", "complete torrent", "incomplete",
    "downloads", "download", "stazene", "stažené", "movies", "movie", "films", "film", "filmy", "tv", "tv shows",
    "shows", "series", "serialy", "seriály", "anime", "iso", "isos", "bluray", "blu ray", "bd", "bdmv", "uhd", "dvd",
    "4k", "video", "videos", "media", "inputs", "input", "incoming", "nzb", "torrent", "torrents", "usenet", "done",
    "hotove", "hotové", "temp", "tmp", "new", "staging", "remux", "remuxes", "rips", "backup", "zalohy", "zálohy",
    "disky", "disks", "discs", "library", "knihovna", "seed", "seeding", "share", "public", "data", "volume1",
}
# Části štítku disku, které do názvu filmu nepatří: číslo disku / části a druh disku („_P3“, „_D1“, „_DISC2“, „_UHD“)
_DISC_TAIL_RE = re.compile(r"(?:_(?:P|D|CD|DISC|DISK|PART|PT)\d{1,2}|_(?:UHD|BD|BLURAY|DVD|4K|3D|HD))+$", re.I)
# Obecný název souboru bez názvu filmu (MakeMKV „title_t00“, „A1_t00“, „movie.mkv“) – název a rok ze složky
_MAKEMKV_SUFFIX_RE = re.compile(r"_t\d{2,3}$", re.I)
_GENERIC_FILE_RE = re.compile(r"^(?:movie|film|title|main|feature|video|untitled|[a-z]\d{1,2})?$", re.I)


def _clean_title(s: str) -> str:
    s = re.sub(r"\[[^\]]*\]|\{[^}]*\}", " ", s)
    s = re.sub(r"[._]+", " ", s)
    s = re.sub(r"\s+", " ", s).strip(" -([{")
    s = re.sub(r"\(\s*\)", "", s).strip(" -([{")
    if s and s == s.lower():
        s = re.sub(r"(?<![\w'])(\w)", lambda m: m.group(1).upper(), s)
    return s


def _year_split(stem: str):
    """(název, rok) z jednoho názvu: poslední rozumný rok, před kterým je nějaký text (1917.2019 → 1917, 2019)."""
    import datetime as _dt
    max_y = _dt.date.today().year + 1
    best = None
    for m in _YEAR_RE.finditer(stem):
        y = int(m.group(1))
        if y < 1920 or y > max_y:
            continue
        before = stem[:m.start()]
        if not re.sub(r"[\W_]+", "", before):
            continue
        best = (before, y)
    if best is None:
        return None
    title = _clean_title(best[0])
    return (title, best[1]) if title else None


def _no_year_title(stem: str) -> str:
    m = _TECH_START_RE.search(stem)
    cut = stem[:m.start()] if m and m.start() > 0 else stem
    return _clean_title(cut)


# Číslo disku nebo souboru, když je film či seriál rozdělený („Disc 2“, „Film_D2“, „CD1“, za rokem i „Part 2“). DVD5, DVD9 a BD50 jsou druhy disků.
_DISC_NO_RE = re.compile(r"(?:^|[\s._(\[-])(?:(disc|disk|disque|cd|dvd|bd)[\s._-]*0*(\d{1,2})(?![0-9a-z])|d0*(\d{1,2})$)", re.I)
_PART_NO_RE = re.compile(r"(?<![a-z])(?:part|pt|teil|část|cast|díl|dil)[\s._-]*0*(\d{1,2})(?![0-9a-z])", re.I)


def release_part(name: str, parents=(), is_disc: bool = False) -> str:
    """Která část rozděleného vydání to je: „d2“ (druhý disk nebo soubor), „s2d1“ (druhá série, první disk). "" = celek nebo první část. Dva
    disky jednoho filmu tak nejsou dvě vydání téhož (2.19.0-dev.7)."""
    names, no, season = [_EXT_RE.sub("", str(name or ""))], 0, None
    for p in list(parents or [])[:2 if is_disc else 1]:
        if _generic_dir(p):
            break
        names.append(str(p))
    for x in names:
        for m in _DISC_NO_RE.finditer(x):
            k, n = (m.group(1) or "").lower(), int(m.group(2) or m.group(3))
            if not no and not (k == "dvd" and n in (5, 9)) and not (k == "bd" and n > 9):
                no = n
        y = list(_YEAR_RE.finditer(x))
        m = _PART_NO_RE.search(x, y[-1].end()) if y else None
        no = no or (int(m.group(1)) if m else 0)
        ss = [s for s in seasons_of_name(x) if s > 0] if is_disc else []
        season = season or (ss[0] if len(ss) == 1 else None)
    return f"s{season}d{no or 1}" if season else (f"d{no}" if no > 1 else "")


def film_info(name: str, parents=(), kind: str = "") -> dict:
    """Název, rok, edice a díl seriálu z názvu zdroje a nadřazených složek (nejbližší první).

    → {"title", "year" (int nebo None), "edition", "show", "season", "episode", "episode_last", "ep_label", "extra", "part"}.
    Disk ve vnořené složce („SPRING_UHD“ v „Spring.2019.2160p…“) bere název ze složky vydání."""
    base = _EXT_RE.sub("", str(name or ""))
    parents = [str(p or "") for p in (parents or []) if p]
    out = {"title": "", "year": None, "edition": "", "show": "", "season": None, "episode": None, "episode_last": None,
           "ep_label": "", "ep_title": "", "extra": False, "part": release_part(name, parents, kind in ("bd", "dvd", "iso", "iso_bd", "iso_dvd"))}
    joined = " ".join([base] + parents[:2])
    for rx, label in _EDITION_RES:
        if rx.search(joined):
            out["edition"] = label
            break
    out["extra"] = bool(_EXTRA_RE.search(base) or (parents and _EXTRA_RE.search(parents[0])))
    # díl seriálu (série může být jen ve složce)
    hint = None
    for p in parents[:2]:
        ss = [x for x in seasons_of_name(p) if x > 0]
        if len(ss) == 1:
            hint = ss[0]
            break
    ep = episode_of(base, hint) if kind in ("", "file") else None
    if ep:
        out["season"], out["episode"], out["episode_last"] = ep[0], ep[1], ep[2]
        out["ep_label"] = _fmt_ep(ep[0], ep[1], ep[2])
        stem = base
        cut = len(stem)
        for rx in (_SXE_RE, _NXN_RE, _WORDS_RE, _CZ_RE, _EP_ONLY_RE):
            m = rx.search(stem)
            if m:
                cut = min(cut, m.start())
        show = _clean_title(_YEAR_RE.sub(" ", stem[:cut]))
        if not show:                         # „S01E02.mkv“ ve složce seriálu
            for p in parents:
                if _generic_dir(p):
                    continue
                # „1. série“ / „2. řada“ (AUD-3.11b) i „Season 01“ / „S01“ – zbylá čísla nejsou název seriálu
                s2 = _SEASON_WORD_REV_RE.sub(" ", _SEASON_WORD_RE.sub(" ", _SEASON_TOKEN_RE.sub(" ", p)))
                s2 = _no_year_title(_YEAR_RE.sub(" ", s2))
                if s2 and re.search(r"[^\W\d_]", s2):
                    show = s2
                    break
        out["show"] = show
        out["title"] = show
        out["ep_title"] = episode_title(stem[cut:])
        yr = _year_split(base[:cut])
        for p in parents[:2]:                # „Show (2008)/Season 01/S01E01.mkv“ – rok i ze složky seriálu (AUD-3.11a)
            if yr:
                break
            if not _generic_dir(p):
                yr = _year_split(p)
        if yr:
            out["year"] = yr[1]
        return out
    is_disc = kind in ("bd", "dvd", "iso", "iso_bd", "iso_dvd")
    if not is_disc:
        base = _MAKEMKV_SUFFIX_RE.sub("", base)          # „Inception_t00“ (MakeMKV) → „Inception“
    generic = (not is_disc) and bool(parents) and bool(_GENERIC_FILE_RE.match(re.sub(r"[\s._-]+", "", base)))
    # soubor: jen nejbližší složka (Radarr „Film (2020)/Film.mkv“); disk: i složka vydání nad složkou disku
    cands = [base] + (parents[:2] if is_disc else parents[:1])
    if generic:
        cands = parents[:1] + [base]
    disc_label = is_disc and bool(_DISC_LABEL_RE.match(base)) and ("_" in base or base.upper() in ("BDMV", "VIDEO_TS"))
    if is_disc:
        # 2.16.0-dev.15 (P10): složky nad diskem jen do první sběrné složky („radarr“, „complete“…) – ta název nedává
        rel_parents = []
        for p in parents[:2]:
            if _generic_dir(p):
                break
            rel_parents.append(p)
        if disc_label:
            cands = rel_parents + [base]
        else:
            cands = [base] + rel_parents
    own_words = set() if generic else _words(_no_year_title(base))
    for c in cands:
        ys = _year_split(c)
        if not ys:
            continue
        if c is not base and not is_disc and own_words and not (own_words & _words(ys[0])):
            continue                         # soubor bez roku ve složce s jiným názvem (např. „Movies 2020“, „Filmy (2020)“)
        out["title"], out["year"] = ys
        return out
    lbl_words = _words(_DISC_TAIL_RE.sub("", base).replace("_", " ")) if disc_label else set()
    for c in cands:
        if disc_label and c == base:
            break                            # štítek disku až jako poslední možnost (níže, očištěný)
        if disc_label and not (_TECH_START_RE.search(c) or (lbl_words & _words(c))):
            continue                         # složka nad štítkem disku, která nevypadá jako vydání filmu
        t = _no_year_title(c)
        if t and not (generic and c is base):
            out["title"] = t
            return out
    if disc_label:
        lbl = _DISC_TAIL_RE.sub("", base) or base       # „DEVILS_OWN_P3“ → „Devils Own“
        lbl = _clean_title(lbl.lower()) if lbl.upper() == lbl else _clean_title(lbl)
        if lbl and lbl.upper() not in ("BDMV", "VIDEO TS", "VIDEO_TS"):
            out["title"] = lbl
            return out
        for p in parents[:2]:
            if not _generic_dir(p):
                out["title"] = _no_year_title(p) or p
                return out
    out["title"] = _clean_title(base) or base
    return out


def _words(s: str) -> set:
    """Slova názvu pro porovnání se složkou: i s diakritikou a krátká („Up“, „Čára“, „Tři oříšky“ – AUD-3.11d)."""
    return {w for w in re.findall(r"[^\W_]{2,}", str(s or "").lower()) if not w.isdigit()}


def _generic_dir(name: str) -> bool:
    """Sběrná složka (radarr, complete_nzb, Movies…) – nedává název filmu ani seriálu (2.16.0-dev.15, P10)."""
    k = re.sub(r"[\W_]+", " ", str(name or "").lower()).strip()
    return not k or k in _GENERIC_DIRS


def episode_title(tail: str) -> str:
    """Název dílu z části názvu souboru za označením dílu (2.16.0-dev.15, R6): „S03E01.Dish.and.Dishonesty.1080i…“ →
    „Dish and Dishonesty“. Technické údaje, skupina vydání a druhé označení dílu se zahodí; nic rozumného → ""."""
    t = str(tail or "")
    for rx in (_SXE_RE, _NXN_RE, _WORDS_RE, _CZ_RE, _EP_ONLY_RE):
        m = rx.match(t) or rx.search(t[:12])
        if m:
            t = t[m.end():]
            break
    m = _TECH_START_RE.search(t)
    if m:
        t = t[:m.start()]
    t = re.sub(r"-[A-Za-z0-9]+$", "", t.strip(" ._-")) if not re.search(r"[ ._]", t.strip(" ._-")) else t
    t = _YEAR_RE.sub(" ", t)
    t = _clean_title(t)
    if not t or not re.search(r"[^\W\d_]{2,}", t) or len(t) > 120:
        return ""
    return t
