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
_SXE_RE = re.compile(r"(?<![a-z0-9])s(\d{1,2})" + _SEP + r"?e(\d{1,3})((?:" + _SEP + r"?-?" + _SEP + r"?e\d{1,3}|-\d{1,3}(?![0-9p]))*)(?![0-9])", re.I)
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
    is_series = (bool(own)
                 or (n_child >= 1 and n_child >= len(dirs) / 2)
                 or (ep_files >= 2 and n_vid - ep_files <= max(1, n_vid // 10) and one_show)
                 or numbered >= 3)
    if not is_series:
        return None
    seasons = {e[0] for e in eps if e[0] is not None} | child_seasons | {x for x in own if x > 0}
    return {"seasons": sorted(seasons)[:100], "episodes": len(eps) or numbered}
