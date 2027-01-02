# ==============================================================================
# HB CLUSTER MANAGER - PRAVIDLA STOP A NÁZVY VÝSTUPU (prep_rules.py, 2.16.0-dev.4 – Nové úlohy, dávka)
# ==============================================================================
"""Společná pravidla stop a šablony názvů pro úlohy z Nových úloh. Jen čisté funkce nad úlohou ve tvaru HandBrake GUI
(job_builder) – nic nečtou z disku ani nezapisují.

Pravidla stop (Nastavení → Příprava) se uplatní po výběru stop podle presetu (job_builder = přesně jako HandBrake
GUI) a nahradí jazyky presetu společným seznamem:
- jazyky uživatele v pořadí, ve kterém je vybral (průvodce prvním spuštěním nebo Nastavení, 2.16.0-dev.24); bez výběru
  zůstanou všechny zvukové stopy i titulky v pořadí zdroje – co se do MKV nedostane, vrátí jen nový převod;
  v jazyce od nejvyšší kvality (2.16.0-dev.5: bezztrátové TrueHD, DTS-HD MA … nahoře, pak DTS, E-AC3, AC3 podle
  datového toku), nebo jako zdroj (HandBrake); ostatní jazyky vynechat / ponechat za nimi;
- komentáře (podle názvu stopy „Commentary“, „Komentář“ …) vynechat / ponechat na konci jazyka – Blu-ray stopy názvy
  nemají, tam komentář poznat nejde;
- záložní AC3 (2.16.0-dev.14, R2 + R3): pro každý jazyk (nebo jen první / vypnuto), jehož nejlepší stopa se nepřehraje
  všude (TrueHD, DTS-HD MA, LPCM / PCM, FLAC, ALAC; volitelně i ztrátové DTS), jedna AC3 se stejným počtem kanálů jako
  ta stopa (nejvýš 5.1; 5.1 448 / 640 kb/s, 2.0 podle Nastavení – výchozí 320, mono polovina) z té nejlepší stopy;
  existující AC3 / E-AC3 / AAC jazyka se stejným počtem kanálů stačí (volba); komentáře se nepočítají. Stopa nese
  značku HBC {"role": "ac3", "o": původ} – editor ji ukáže jako „záložní AC3“ s původem (Nastavení / preset);
- titulky: v jazyce vynucené → plné → SDH → ostatní (podle názvu stopy; titulky PGS na Blu-ray názvy nemají).
Vestavěné presety HandBrake ve výchozím stavu vybírají stopy přesně jako HandBrake (rozsah pravidel jde změnit).

Šablony názvů: značky {title} {year} {edition} {resolution} {codec} {hdr} {source} {folder}; část v <…> zmizí, když je
některá značka v ní prázdná. Profily Plex, Jellyfin, Emby, Kodi, Vlastní; „Vypnuto“ = název podle zdroje.
Výstup je název souboru; film s bonusy dostane složku filmu a bonusy podsložky podle cílové knihovny (2.16.0-dev.5,
extras_folder, film_folder) – názvy složek i souborů platné i na Windows (safe_part)."""

import copy
import re

import hb_catalog as hc
import job_builder as jb

# ------------------------------------------------------------------------------ pravidla stop
LANG_RE = re.compile(r"^[a-z]{3}$")
DEFAULT_TRACK_RULES = {
    "scope": "hbc_user",          # hbc_user = presety HB Clusteru a vlastní; all = i vestavěné HandBrake; off = jen preset
    # jazyky zvuku a titulků – jediné místo pro všechny presety (2.16.0-dev.24; presety HB Clusteru vlastní nemají,
    # job_editor._get_preset_raw je doplní odtud); první = jazyk uživatele, [] = nic nevybráno = zůstanou všechny stopy
    "langs": [],
    "others": "drop",             # ostatní jazyky, když je nějaký vybraný: drop / keep
    "commentary": "keep",         # komentáře: drop / keep (výchozí se nic neodebírá, 2.16.0-dev.24)
    "ac3": "448",                 # záložní AC3 5.1: 448 / 640 kb/s (do 2.16.0-dev.13 i „off“ – teď ac3_scope)
    "ac3_scope": "auto",          # záložní AC3 (R3): each = pro každý jazyk / first = jen první / off; auto = nenastaveno
    "ac3_2ch": "320",             # záložní AC3 2.0 (autor 14. 12.: aspoň 320 kb/s); mono polovina
    "ac3_dts": True,              # ztrátové DTS počítat jako „nepřehraje se všude“ (některé televize DTS neumí)
    "ac3_reuse": True,            # existující AC3 / E-AC3 / AAC jazyka se stejným počtem kanálů stačí
    "sub_order": True,            # titulky v jazyce: vynucené → plné → SDH → ostatní
    "audio_order": "quality",     # zvuk v jazyce: quality = od nejvyšší kvality (2.16.0-dev.5), source = jako zdroj
}
AC3_SCOPES = ("auto", "each", "first", "off")
AC3_2CH_RATES = ("224", "256", "320", "384", "448")
COMMENTARY_RE = re.compile(r"comment|koment|kommentar|commentaire|commento|audio.?descri|popis.?pro.?nevid|"
                           r"descriptive|director.?s.?track", re.I)
AC3_TRACK_NAME = "Compatibility Track"      # název záložní AC3 – tak se doplňková AC3 značí i v remuxech
FORCED_RE = re.compile(r"forced|vynucen|nur.?erzwungen|forc[ée]s?", re.I)
# Titulky ze souboru: „forced“ na konci názvu („Film.cs.forced.srt“); stejné jako worker_core.SUB_FILE_FORCED_RE
SUB_FILE_FORCED_RE = re.compile(r".[^a-z]forced(?:[^a-z0-9]{1,3}[a-z0-9-]{2,5}){0,2}[^a-z0-9]*$", re.I)
SDH_RE = re.compile(r"(?<![a-z])(?:sdh|cc|hi|hoh)(?![a-z])|hearing.?impaired|neslyš|hörgeschädigt", re.I)
# Druh stopy poznaný podle zvuku (2.20.0-dev.3, prep_roles.py): sti["HBC"]["AudioRole"] = {číslo stopy: druh}, u stopy úlohy HBC.rl
ROLE_NAMES = {"commentary": "Commentary", "ad": "Audio Description"}


def audio_roles(sti: dict) -> dict:
    r = ((sti or {}).get("HBC") or {}).get("AudioRole")
    return r if isinstance(r, dict) else {}


def is_comment(st: dict, roles: dict = None) -> bool:
    """Komentář nebo zvukový popis: podle názvu stopy, nebo podle zvuku (roles)."""
    nm = str((st or {}).get("Name") or "")
    return bool(nm and COMMENTARY_RE.search(nm)) or (roles or {}).get(str((st or {}).get("TrackNumber") or "")) in ROLE_NAMES


def mark_track_roles(task: dict, sti: dict, name: bool = False):
    """Druh poznaný podle zvuku ke stopám úlohy (HBC.rl: příznak v MKV, štítek na webu); name = doplnit i název, když ho stopa nemá."""
    roles = audio_roles(sti)
    for tr in (task or {}).get("AudioTracks") or []:
        st = tr.get("ScannedTrack") or {}
        r = roles.get(str(st.get("TrackNumber") or ""))
        if r in ROLE_NAMES:
            tr["HBC"] = dict(tr.get("HBC") or {}, rl=r)
            if name and not str(tr.get("TrackName") or "").strip() and not str(st.get("Name") or "").strip():
                tr["TrackName"] = ROLE_NAMES[r]
        elif isinstance(tr.get("HBC"), dict) and "rl" in tr["HBC"]:
            tr["HBC"] = {k: v for k, v in tr["HBC"].items() if k != "rl"}
            if not tr["HBC"]:
                tr.pop("HBC")


def sanitize_track_rules(d) -> dict:
    out = copy.deepcopy(DEFAULT_TRACK_RULES)
    if not isinstance(d, dict):
        return out
    if d.get("scope") in ("hbc_user", "all", "off"):
        out["scope"] = d["scope"]
    if isinstance(d.get("langs"), list):
        langs = []
        for x in d["langs"][:20]:
            s = str(x or "").strip().lower()
            if LANG_RE.match(s) and s not in langs:
                langs.append(s)
        out["langs"] = langs
    if d.get("others") in ("drop", "keep"):
        out["others"] = d["others"]
    if d.get("commentary") in ("drop", "keep"):
        out["commentary"] = d["commentary"]
    legacy_off = str(d.get("ac3")) == "off"
    if str(d.get("ac3")) in ("448", "640"):
        out["ac3"] = str(d["ac3"])
    if d.get("ac3_scope") in AC3_SCOPES:
        out["ac3_scope"] = d["ac3_scope"]
    elif legacy_off:                       # nastavení z 2.16.0-dev.13 a starší: „off“ = záložní AC3 vypnutá
        out["ac3_scope"] = "off"
    if str(d.get("ac3_2ch")) in AC3_2CH_RATES:
        out["ac3_2ch"] = str(d["ac3_2ch"])
    for k in ("ac3_dts", "ac3_reuse"):
        if k in d:
            out[k] = bool(d[k])
    if "sub_order" in d:
        out["sub_order"] = bool(d["sub_order"])
    if d.get("audio_order") in ("quality", "source"):
        out["audio_order"] = d["audio_order"]
    return out


def rules_apply_to(rules: dict, preset_key: str) -> bool:
    """Platí pravidla pro tento preset? (hbc:…, user:…, hb:…)."""
    sc = (rules or {}).get("scope", "hbc_user")
    if sc == "off":
        return False
    if sc == "all":
        return True
    return str(preset_key or "").startswith(("hbc:", "user:"))


# Kdo vybere norštinu, chce i bokmål a nynorsk – HandBrake je ve zdroji hlásí jako zvláštní jazyky
_LANG_BASE = {"nob": "nor", "nno": "nor"}


def lang_key(code) -> str:
    """Jazyk stopy pro pravidla (2.16.0-dev.24): kód HandBrake, varianta jazyka = jazyk, prázdný = und."""
    c = str(code or "").strip().lower() or "und"
    return _LANG_BASE.get(c, c)


def _codec(track: dict) -> int:
    return int((track or {}).get("Codec") or 0)


# Zvuk, který přehraje skoro každá televize, přehrávač i Plex / Jellyfin bez převodu (2.16.0-dev.10, bod 8.40): AC3,
# E-AC3 a AAC. S takovou stopou ve výsledku se záložní AC3 nepřidává – převod ztrátového zvuku na další ztrátový nic
# nepřidá, jen horší kvalitu a místo (AC3 448 kb/s ≈ 400 MB na dvouhodinový film).
_WIDE_AUDIO = hc.AC_AC3 | hc.AC_FFEAC3 | hc.AC_FFAAC | hc.AC_CA_AAC | hc.AC_CA_HAAC | hc.AC_FDK_AAC | hc.AC_FDK_HAAC


def _plays_everywhere(tr: dict) -> bool:
    """Stopa výsledku je AC3, E-AC3 nebo AAC – kopie i převod (Auto Passthru podle kodeku zdroje)."""
    enc = tr.get("Encoder") or {}
    e = hc.audio_encoder(enc.get("ShortName")) or {}
    if e.get("IsAutoPassthru"):
        cid = _codec(tr.get("ScannedTrack"))
    else:
        cid = int(e.get("Id") or enc.get("Id") or 0) & ~hc.AC_PASS
    return bool(cid & _WIDE_AUDIO)


def _lang_of(track: dict) -> str:
    return lang_key((track or {}).get("LanguageCode"))


def _lang_raw(track: dict) -> str:
    """Jazyk stopy, jak bude v MKV (plán výsledku se porovnává se skutečnými stopami – „nob“ zůstane „nob“)."""
    return str((track or {}).get("LanguageCode") or "und").strip().lower() or "und"


def _source_codes(langs: list, tracks, key: str = "LanguageCode") -> list:
    """Kódy jazyků přesně tak, jak je zdroj hlásí, k jazykům pravidel a v jejich pořadí (norština → nob, nno)."""
    out = []
    for lc in langs:
        for t in tracks or []:
            raw = str((t or {}).get(key) or "")
            if raw and raw not in out and lang_key(raw) == lc:
                out.append(raw)
    return out


def _ordered_langs(rules: dict, tracks) -> list:
    """Jazyky výsledku v pořadí: vybrané, za nimi ostatní (jen s volbou ponechat); nic nevybráno = všechny jazyky zdroje."""
    langs = list(rules.get("langs") or [])
    if not langs or rules.get("others") == "keep":
        for t in tracks or []:
            lc = _lang_of(t)
            if lc not in langs:
                langs.append(lc)
    return langs


def _group_by_lang(items, lang_of, order):
    """Stabilní seřazení podle pořadí jazyků (neznámé jazyky na konec v původním pořadí)."""
    pos = {lc: i for i, lc in enumerate(order)}
    return sorted(items, key=lambda it: (pos.get(lang_of(it), len(order)), 0))


# Pořadí zvuku v jazyce „od nejvyšší kvality“ (2.16.0-dev.5, pořadí autora): bezztrátové nahoře (TrueHD – i Atmos,
# DTS-HD MA, LPCM, FLAC, ALAC), pak ztrátové podle rodiny (DTS – i HRA, E-AC3, AC3, ostatní) a v ní od vyššího
# datového toku a víc kanálů. Jádro AC3 stopy TrueHD je obyčejná AC3 – zařadí se mezi AC3 podle datového toku.
# 2.16.0-dev.14 (V3): rodina podle kodeku i popisu ze skenu – Blu-ray LPCM hlásí HandBrake 1.11 jako kodek FFmpeg
# (0x20000, „BD LPCM“), PCM v MKV jako AC_PCM, FLAC 24 bit a ALAC mají vlastní kódy.
_LOSSLESS_RANK = {"truehd": 0, "dtshd_ma": 1, "pcm": 2, "flac": 3, "alac": 4}
_LOSSY_RANK = {"dts": 0, "eac3": 1, "ac3": 2, "aac": 3}
_FAM_RE = ((re.compile(r"truehd|atmos", re.I), "truehd"), (re.compile(r"dts-?hd\s*ma|dts-?hd master", re.I), "dtshd_ma"),
           (re.compile(r"dts-?hd\s*(?:hra|hr)|dts-?hd high", re.I), "dtshd_hra"), (re.compile(r"flac", re.I), "flac"),
           (re.compile(r"(?<![a-z])alac(?![a-z])", re.I), "alac"), (re.compile(r"e-?ac-?3|dd\+|dolby digital plus", re.I), "eac3"),
           (re.compile(r"(?<![a-z-])ac-?3(?![a-z])|dolby digital", re.I), "ac3"), (re.compile(r"(?<![a-z])dts(?![a-z])", re.I), "dts"),
           (re.compile(r"(?<![a-z])aac(?![a-z])", re.I), "aac"))


def audio_family(st: dict) -> str:
    """Rodina zvukové stopy zdroje: truehd, dtshd_ma, dtshd_hra, pcm, flac, alac, dts, eac3, ac3, aac, other."""
    st = st or {}
    c = _codec(st)
    desc = str(st.get("Description") or "")
    if hc.is_pcm_source(st):
        return "pcm"
    if c & hc.AC_FFTRUEHD:
        return "truehd"
    if c & hc.AC_DCA_HD:
        return "dtshd_hra" if re.search(r"hra|high res", desc, re.I) else "dtshd_ma"
    if c & (hc.AC_FFFLAC | hc.AC_FFFLAC24):
        return "flac"
    if c & (hc.AC_FFALAC | hc.AC_FFALAC24):
        return "alac"
    if c & hc.AC_DCA:
        return "dts"
    if c & hc.AC_FFEAC3:
        return "eac3"
    if c & hc.AC_AC3:
        return "ac3"
    if c & (hc.AC_FFAAC | hc.AC_CA_AAC | hc.AC_CA_HAAC | hc.AC_FDK_AAC | hc.AC_FDK_HAAC):
        return "aac"
    for rx, fam in _FAM_RE:                 # kodek FFmpeg (0x20000) – podle popisu ze skenu
        if rx.search(desc):
            return fam
    return "other"


LOSSLESS_FAMILIES = ("truehd", "dtshd_ma", "pcm", "flac", "alac")


def audio_quality_key(st: dict) -> tuple:
    """Klíč řazení zvukové stopy zdroje (ScannedTrack / AudioTracks ze SourceTitleInfo): menší = výš."""
    ch = hc.layout_channels((st or {}).get("ChannelLayout")) or 0
    br = int((st or {}).get("Bitrate") or 0)
    fam = audio_family(st)
    if fam in _LOSSLESS_RANK:
        return (0, _LOSSLESS_RANK[fam], -ch, -br)
    if fam == "dtshd_hra":                   # DTS-HD HRA je ztrátové (vyšší tok než DTS)
        return (1, 0, -br, -ch)
    return (1, _LOSSY_RANK.get(fam, 9), -br, -ch)


def order_audio_by_quality(tracks: list, langs: list) -> list:
    """AudioTracks úlohy: v rámci jazyka od nejvyšší kvality (pořadí jazyků zůstává). Stabilní (shoda = pořadí zdroje)."""
    pos = {lc: i for i, lc in enumerate(langs or [])}
    idx = {id(t): i for i, t in enumerate(tracks)}
    first_lang = {}
    for i, t in enumerate(tracks):
        first_lang.setdefault(_lang_of(t.get("ScannedTrack")), i)
    return sorted(tracks, key=lambda t: (pos.get(_lang_of(t.get("ScannedTrack")), len(pos) + first_lang.get(_lang_of(t.get("ScannedTrack")), 0)),
                                         audio_quality_key(t.get("ScannedTrack") or {}), idx[id(t)]))


_MIX_CH = {"mono": 1, "left_only": 1, "right_only": 1, "stereo": 2, "dpl1": 2, "dpl2": 2, "5point1": 6, "6point1": 7,
           "7point1": 8, "5_2_lfe": 8, "3point0": 3, "4point0": 4, "quad": 4, "7point1_sdds": 8}   # + HandBrake 1.12
_ENC_FAMILY = {"flac16": "flac", "flac24": "flac", "alac16": "alac", "alac24": "alac", "truehd": "truehd",
               "pcm16": "pcm", "pcm24": "pcm", "copy:dts": "dts"}


def out_channels(tr: dict) -> int:
    """Počet kanálů stopy ve výsledku: kopie = zdroj, převod = mix."""
    st = tr.get("ScannedTrack") or {}
    e = hc.audio_encoder((tr.get("Encoder") or {}).get("ShortName")) or {}
    src_ch = hc.layout_channels(st.get("ChannelLayout"))
    if e.get("IsPassthru"):
        return src_ch
    return _MIX_CH.get(str(tr.get("MixDown") or ""), src_ch)


def ch_class(ch: int) -> int:
    """Třída kanálů pro záložní AC3 (AC3 má nejvýš 5.1): 1 = mono, 2 = stereo, 3 = vícekanálový."""
    return 1 if ch <= 1 else (2 if ch == 2 else 3)


def out_family(tr: dict) -> str:
    """Rodina stopy ve výsledku: kopie = rodina zdroje (copy:dts u DTS-HD = jádro DTS), převod = kodek."""
    sn = str((tr.get("Encoder") or {}).get("ShortName") or "")
    if sn in _ENC_FAMILY:
        return _ENC_FAMILY[sn]
    e = hc.audio_encoder(sn) or {}
    if e.get("IsPassthru"):
        return audio_family(tr.get("ScannedTrack") or {})
    if sn in ("ac3",):
        return "ac3"
    if sn in ("eac3",):
        return "eac3"
    if sn in ("av_aac", "fdk_aac", "fdk_haac", "ca_aac", "ca_haac"):
        return "aac"
    return "other"


def needs_fallback(tr: dict, rules: dict) -> bool:
    """Stopa výsledku se nepřehraje všude: bezztrátová (TrueHD, DTS-HD MA, LPCM / PCM, FLAC, ALAC), u volby ac3_dts
    i ztrátové DTS (a DTS-HD HRA). AC3, E-AC3 a AAC přehraje skoro každá televize i přehrávač."""
    if _plays_everywhere(tr):
        return False
    fam = out_family(tr)
    if fam in LOSSLESS_FAMILIES:
        return True
    if fam in ("dts", "dtshd_hra"):
        return bool((rules or {}).get("ac3_dts", True))
    return False


def fallback_bitrate(rules: dict, cls: int) -> int:
    rules = rules or {}
    if cls >= 3:
        return int(rules.get("ac3") or 448) if str(rules.get("ac3")) in ("448", "640") else 448
    br2 = int(rules.get("ac3_2ch") or 320) if str(rules.get("ac3_2ch")) in AC3_2CH_RATES else 320
    if cls == 2:
        return br2
    half = br2 // 2
    return max(b for b in hc.AUDIO_BITRATES if b <= max(half, 64))


def ac3_scope_now(rules: dict) -> str:
    """Pro které jazyky záložní AC3 vznikne: each / first / off. Nastavená volba platí vždy; nenastavená (auto, 2.16.0-dev.24)
    = pro každý jazyk, bez vybraných jazyků jen pro první – zůstávají všechny a disk s osmi jazyky v DTS by dostal osm stop
    navíc (přes 3 GB na dvouhodinový film). Stejně to ukazuje web (app.js ac3ScopeOf)."""
    r = rules or {}
    sc = r.get("ac3_scope") or "auto"
    return sc if sc != "auto" else ("each" if r.get("langs") else "first")


def add_fallback_ac3(audio: list, src_a: list, v: dict, rules: dict, origin: str = "settings", roles: dict = None) -> int:
    """Záložní AC3 po jazycích (R2 + R3, 2.16.0-dev.14). Upraví seznam stop audio na místě, vrátí počet přidaných.
    roles = komentáře poznané podle zvuku: AC3 s komentářem není záložní stopa filmu (2.20.0-dev.3)."""
    rules = rules or {}
    scope = ac3_scope_now(rules)
    if scope == "off" or not audio:
        return 0
    enc = hc.audio_encoder("ac3")
    if not enc or not (v["container"]["mux"] & int(enc.get("CompatibleContainers") or 0)):
        return 0
    langs = []
    for t in audio:
        lc = _lang_of(t.get("ScannedTrack"))
        if lc not in langs:
            langs.append(lc)
    if scope == "first":
        langs = langs[:1]
    added = 0
    for lc in langs:
        own = [t for t in audio if _lang_of(t.get("ScannedTrack")) == lc and (t.get("HBC") or {}).get("role") != "ac3"
               and not is_comment(t.get("ScannedTrack"), roles)]
        if not own:
            continue
        best = min(own, key=lambda t: audio_quality_key(t.get("ScannedTrack") or {}))
        if not needs_fallback(best, rules):
            continue
        cls = ch_class(out_channels(best))
        if rules.get("ac3_reuse", True) and any(_plays_everywhere(t) and ch_class(out_channels(t)) == cls for t in own):
            continue
        bst = best.get("ScannedTrack") or {}
        src = next((x for x in src_a if x.get("TrackNumber") == bst.get("TrackNumber")), bst)
        tmpl = {"encoder": "ac3", "mixdown": {1: "mono", 2: "stereo"}.get(cls, "5point1"),
                "bitrate": fallback_bitrate(rules, cls), "samplerate": 0, "quality_mode": False, "quality": None,
                "gain": 0, "drc": 0}
        new = jb.make_audio_track(src, tmpl, v["AudioCopyMask"], v["AudioFallback"], v["container"]["mux"],
                                  v["AudioNamePassthru"])
        new["Bitrate"] = tmpl["bitrate"]          # make_audio_track sníží AC3 u stereo zdroje na výchozí 224
        # vlastní název (2.16.0-dev.25): s převzatým se AC3 jmenovala třeba „DTS-HD Master Audio / 3876 kbps“
        new["TrackName"] = AC3_TRACK_NAME
        new["HBC"] = {"role": "ac3", "o": origin if origin in ("settings", "preset", "manual") else "settings"}
        ids = {id(t) for t in own}                # za hlavní stopy jazyka, před komentáře (ty jsou na konci jazyka)
        last = max((i for i, t in enumerate(audio) if id(t) in ids), default=len(audio) - 1)
        audio.insert(last + 1, new)
        added += 1
    return added


def _best_per_lang(audio: list) -> list:
    """Z každého jazyka nejlepší stopa, její jádro DTS (Sloučit / Rozdělit platí jako jindy) a hotová AC3 / E-AC3 / AAC se
    stejným počtem kanálů, která poslouží jako záložní."""
    out = []
    for lc in dict.fromkeys(_lang_of(t.get("ScannedTrack")) for t in audio):
        own = [t for t in audio if _lang_of(t.get("ScannedTrack")) == lc]
        best = min(own, key=lambda t: audio_quality_key(t.get("ScannedTrack") or {}))
        cls = ch_class(out_channels(best))
        more = [next((t for t in own if t is not best and ch_class(out_channels(t)) == cls and ok(t)), None) for ok in
                ((lambda t: str(out_family(best)).startswith("dtshd") and out_family(t) == "dts"), _plays_everywhere)]
        out += [t for t in own if t is best or any(t is m for m in more)]
    return out


def apply_track_rules(task: dict, sti: dict, preset: dict, rules: dict, ac3_origin: str = "settings") -> dict:
    """Upraví AudioTracks a SubtitleTracks úlohy podle pravidel. Vrátí zprávu
    {"langs": [...], "missing_first": bool, "no_audio_first": bool, "commentary": n, "ac3_added": počet}.
    ac3_origin = odkud jsou pravidla záložní AC3 (settings / preset – výjimka v presetu, R14)."""
    rules = sanitize_track_rules(rules)
    v = jb.preset_view(preset or {})
    src_a = sti.get("AudioTracks") or []
    src_s = sti.get("Subtitles") or []
    langs_a = _ordered_langs(rules, src_a)
    langs_s = _ordered_langs(rules, src_s)
    # Film nemá zvuk v žádném z vybraných jazyků (2.16.0-dev.27): nejlepší stopa z každého, který má, ať nezmizí původní
    # znění. Dřív zůstala jen první stopa zdroje – u Blu-ray ztrátové jádro DTS prvního dabingu.
    foreign = bool(src_a) and bool(rules.get("langs")) and not any(_lang_of(t) in langs_a for t in src_a)
    if foreign:
        langs_a = list(dict.fromkeys(_lang_of(t) for t in src_a))
    rep = {"langs": list(rules["langs"]), "missing_first": False, "no_audio_first": False, "commentary": 0,
           "ac3_added": 0}
    # --- zvuk: výběr jako HandBrake GUI, ale s jazyky z pravidel a všemi stopami v nich
    v2 = dict(v)
    # jen jazyky, které zdroj má: první stopa (hlavní) je pak z prvního jazyka pravidel, který ve filmu je – ne první
    # stopa zdroje v jazyce mimo pravidla
    v2["AudioLanguages"] = _source_codes(langs_a, src_a) or langs_a or ["und"]
    v2["AudioAll"] = True
    audio = jb.select_audio(sti, v2) if langs_a else []
    if not langs_a:
        audio = []
    if rules.get("audio_order") == "quality" and audio:
        audio = order_audio_by_quality(audio, langs_a)
    comm, keep, roles = [], [], audio_roles(sti)
    for tr in audio:
        (comm if is_comment(tr.get("ScannedTrack"), roles) else keep).append(tr)
    if comm and not keep:                      # jediná stopa vybraných jazyků je komentář: bez zvuku film nenechat
        comm, keep = [], comm
    if foreign:
        keep = _best_per_lang(keep)
    rep["commentary"] = len(comm)
    if rules["commentary"] == "keep" and comm:
        # komentáře na konec svého jazyka
        merged = []
        for lc in langs_a:
            merged += [t for t in keep if _lang_of(t.get("ScannedTrack")) == lc]
            merged += [t for t in comm if _lang_of(t.get("ScannedTrack")) == lc]
        rest = [t for t in keep + comm if t not in merged]
        audio = merged + rest
    else:
        audio = keep
    # záložní AC3 po jazycích (2.16.0-dev.14, R2 + R3; dřív jedna na film, jen když film neměl žádnou AC3 / E-AC3 / AAC)
    rep["ac3_added"] = add_fallback_ac3(audio, src_a, v, rules, ac3_origin, roles)
    task["AudioTracks"] = audio
    # --- titulky: jazyky z pravidel, všechny stopy; v jazyce vynucené → plné → SDH → ostatní (komentáře)
    v3 = dict(v)
    v3["SubLanguages"] = _source_codes(langs_s, src_s, "LanguageCodeClean") or langs_s or ["und"]
    v3["SubMode"] = "all" if langs_s else "none"
    subs = jb.select_subtitles(sti, v3)

    forced_src = forced_numbers(sti)

    def s_kind(tr):
        st = tr.get("SourceTrack") or {}
        if st.get("IsFakeForeignAudioScanTrack"):
            return -1
        nm = str(st.get("Name") or tr.get("Name") or "")
        if nm and COMMENTARY_RE.search(nm):
            return 3
        if (nm and FORCED_RE.search(nm)) or int(st.get("TrackNumber") or 0) in forced_src:
            return 0
        if nm and SDH_RE.search(nm):
            return 2
        return 1

    out_s = []
    for tr in subs:
        if s_kind(tr) == 3 and rules["commentary"] == "drop":
            rep["commentary"] += 1
            continue
        out_s.append(tr)
    if rules["sub_order"]:
        pos = {lc: i for i, lc in enumerate(langs_s)}
        idx = {id(t): i for i, t in enumerate(out_s)}
        out_s.sort(key=lambda t: (-1 if s_kind(t) == -1 else pos.get(_lang_of(t.get("SourceTrack")), len(pos)),
                                  s_kind(t), idx[id(t)]))
    task["SubtitleTracks"] = out_s
    first = rules["langs"][0] if rules["langs"] else ""
    if first:
        has_a = any(_lang_of(t.get("ScannedTrack")) == first for t in audio)
        has_s = any(_lang_of(t.get("SourceTrack")) == first for t in out_s)
        rep["no_audio_first"] = not has_a
        rep["missing_first"] = not has_a and not has_s
    return rep


def _dts_fam(st: dict, desc: str) -> str:
    c = _codec(st)
    if c & hc.AC_DCA_HD:
        return "dtshd"
    if c & hc.AC_DCA:
        return "dts"
    d = str(desc or "").lower()
    if "dts-hd" in d or "dtshd" in d or "dts:x" in d or "dts-x" in d:
        return "dtshd"
    return "dts" if "dts" in d else ""


def _desc_channels(desc: str) -> int:
    d = str(desc or "")
    return 6 if "5.1" in d else 8 if "7.1" in d else 2 if ("2.0" in d or "stereo" in d.lower()) else 5 if "5.0" in d else 0


def dts_merged_cores(task: dict) -> dict:
    """Stopy jádra DTS, které sloučení DTS-HD MA s jádrem vynechá (2.16.0-dev.17) – stejné pravidlo jako worker
    (worker_core.find_redundant_dts_core_indices): jádro „copy:dts“ jde pryč, když úloha kopíruje DTS-HD MA (ze zdroje
    DTS-HD) téhož jazyka se stejným počtem kanálů (jádro 5.1 i k 7.1). {index jádra: index stopy DTS-HD MA}."""
    specs = []
    for i, tr in enumerate((task or {}).get("AudioTracks") or []):
        if not isinstance(tr, dict):
            continue
        st = tr.get("ScannedTrack") or tr.get("SourceTrack") or {}
        desc = str(st.get("Description") or st.get("Name") or tr.get("Name") or "")
        enc = tr.get("Encoder")
        sn = str(enc.get("ShortName") if isinstance(enc, dict) else (enc or "copy")).strip().lower()
        is_p = "copy" in sn or "pass" in sn
        src = _dts_fam(st, desc)
        tail = sn[5:].strip() if sn.startswith("copy:") else ""
        out = (src if tail in ("", "auto") else ("dtshd" if tail == "dtshd" else "dts" if tail == "dts" else "x")) if is_p else "x"
        specs.append({"i": i, "p": is_p, "src": src, "out": out, "lang": _lang_of(st), "ch": _desc_channels(desc)})
    avail = {}
    for sp in specs:
        if sp["p"] and sp["out"] == "dtshd" and sp["src"] == "dtshd":
            avail.setdefault(sp["lang"], []).append((sp["ch"], sp["i"]))
    out = {}
    for sp in specs:
        if not (sp["p"] and sp["out"] == "dts"):
            continue
        hd = avail.get(sp["lang"]) or []
        for k, (c_hd, j) in enumerate(hd):
            c = sp["ch"]
            if c == 0 or c_hd == 0 or c == c_hd or (c >= 5 and c_hd >= 5):
                out[sp["i"]] = j
                hd.pop(k)
                break
    return out


def forced_numbers(sti: dict) -> set:
    """Čísla titulků, které mají příznak „vynucené“ ve zdroji (sken HandBrake, SourceTitleInfo.HBC.SubForced)."""
    hbc = sti.get("HBC") if isinstance(sti, dict) and isinstance(sti.get("HBC"), dict) else {}
    return {int(x) for x in (hbc.get("SubForced") or []) if str(x).isdigit()}


def tracks_summary(task: dict, lpcm: dict = None, dts: dict = None, forced_src=()) -> dict:
    """Stručný přehled výsledných stop pro tabulku (sloupce Zvuk a Titulky ve výsledku).
    lpcm = doplněk LPCM 1:1 úlohy {"v": hodnota, "o": původ} (2.16.0-dev.14): u stopy LPCM s Auto Passthru „lpcm“ =
    keep (1:1) / drop (vynechá se – tentýž zdroj převádí záložní AC3) / conv (záložní kodér) / auto (podle Nastavení –
    rozhodne web podle dnešního Nastavení, „sib“ = tentýž zdroj převádí jiná stopa); ruční LPCM 1:1 u stopy = keep;
    „role“ ac3 = záložní AC3 z pravidel stop.
    dts = doplněk Sloučit DTS-HD MA s jádrem {"v": "merge" / "keep_both", "o": původ} (2.16.0-dev.17): jádro, které
    sloučení vynechá, má „core“ = drop (vynechá se), auto (podle dnešního Nastavení – rozhodne web) a stopa DTS-HD MA,
    ke které patří, „merged“ stejně – seznam pak neukáže jádro jako další stopu výsledku.
    forced_src = čísla titulků vynucených už ve zdroji (forced_numbers) – název „forced“ mít nemusí."""
    a_out = []
    tracks = [tr for tr in (task or {}).get("AudioTracks") or [] if isinstance(tr, dict)]
    cores = dts_merged_cores({"AudioTracks": tracks}) if dts is not None else {}
    if dts is not None and dts.get("o") in ("preset", "manual"):
        core_flag = "drop" if dts.get("v") == "merge" else ""
    else:
        core_flag = "auto"
    mkv = int((task or {}).get("OutputFormat") if (task or {}).get("OutputFormat") is not None else 2) == 2
    for tr in tracks:
        st = tr.get("ScannedTrack") or {}
        enc = tr.get("Encoder") or {}
        sn = str(enc.get("ShortName") or "")
        e = hc.audio_encoder(sn) or {}
        is_pass = bool(enc.get("IsPassthru")) if "IsPassthru" in enc else bool(e.get("IsPassthru"))
        row = {"lang": _lang_raw(st), "src": _src_codec_label(st), "ch": str(st.get("ChannelLayout") or ""),
               "copy": is_pass, "enc": "" if is_pass else (enc.get("CodecName") or e.get("CodecName") or sn),
               "br": int(tr.get("Bitrate") or 0) if not is_pass else 0,
               "mix": str(tr.get("MixDown") or "") if not is_pass else ""}
        if (tr.get("HBC") or {}).get("role") == "ac3":
            row["role"] = "ac3"
        rl = (tr.get("HBC") or {}).get("rl") or ("name" if is_comment(st) else "")
        if rl:
            row["rl"] = rl                     # komentář / zvukový popis podle zvuku, „name“ = podle názvu stopy
        if hc.is_pcm_source(st) and sn in ("copy", "copy:pcm"):
            sib = any(u is not tr and (u.get("ScannedTrack") or {}).get("TrackNumber") == st.get("TrackNumber")
                      and not (hc.audio_encoder(str((u.get("Encoder") or {}).get("ShortName") or "")) or {}).get("IsPassthru")
                      for u in tracks)
            if sn == "copy:pcm":
                row["lpcm"] = "keep"
            elif not mkv:
                row["lpcm"] = "drop" if sib else "conv"
            elif lpcm and lpcm.get("o") in ("preset", "manual"):
                row["lpcm"] = "keep" if lpcm.get("v") else ("drop" if sib else "conv")
            else:
                row["lpcm"] = "auto"
                row["sib"] = bool(sib)
        a_out.append(row)
    if cores and core_flag:
        for ci, hi in cores.items():
            if ci < len(a_out):
                a_out[ci]["core"] = core_flag
            if hi < len(a_out):
                a_out[hi]["merged"] = core_flag
    if dts is not None:
        # kopírovaná DTS-HD MA bez samostatného jádra v úloze ho má v sobě vždy (2.16.0-dev.27)
        for k, tr in enumerate(tracks):
            st = tr.get("ScannedTrack") or {}
            if a_out[k]["copy"] and k not in cores.values() and _dts_fam(st, st.get("Description")) == "dtshd" \
                    and str((tr.get("Encoder") or {}).get("ShortName") or "") in ("copy", "copy:dtshd"):
                a_out[k]["merged"] = "drop"
    s_out = []
    for tr in (task or {}).get("SubtitleTracks") or []:
        st = tr.get("SourceTrack") or {}
        if st.get("IsFakeForeignAudioScanTrack"):
            s_out.append({"lang": "fas", "forced": True})
            continue
        nm = str(st.get("Name") or tr.get("Name") or "")
        s_out.append({"lang": _lang_raw(st), "forced": bool(tr.get("Forced")) or bool(nm and FORCED_RE.search(nm))
                      or int(st.get("TrackNumber") or 0) in forced_src
                      or bool(tr.get("IsSrtSubtitle") and SUB_FILE_FORCED_RE.search(
                          str(tr.get("SrtFileName") or "").rsplit(".", 1)[0])),
                      "sdh": bool(nm and SDH_RE.search(nm)), "burn": bool(tr.get("Burned")),
                      "srt": bool(tr.get("IsSrtSubtitle"))})
    return {"audio": a_out[:30], "subs": s_out[:40]}


_SRC_CODECS = ((hc.AC_FFTRUEHD, "TrueHD"), (hc.AC_DCA_HD, "DTS-HD"), (hc.AC_DCA, "DTS"), (hc.AC_FFEAC3, "E-AC3"),
               (hc.AC_AC3, "AC3"), (hc.AC_FFFLAC, "FLAC"), (hc.AC_LPCM, "LPCM"), (hc.AC_FFAAC, "AAC"),
               (hc.AC_OPUS, "Opus"), (hc.AC_MP3, "MP3"), (hc.AC_MP2, "MP2"), (hc.AC_VORBIS, "Vorbis"))


def _src_codec_label(st: dict) -> str:
    c = _codec(st)
    d = str(st.get("Description") or "")
    for bit, label in _SRC_CODECS:
        if c & bit:
            # 2.16.0-dev.18: Dolby Atmos (TrueHD, E-AC3), DTS:X a ztrátové DTS-HD HRA podle popisu ze skenu HandBrake
            if label in ("TrueHD", "E-AC3") and re.search(r"atmos", d, re.I):
                return label + " Atmos"
            if label == "DTS-HD":
                if re.search(r"dts[: ]?x\b", d, re.I):
                    return "DTS-HD MA DTS:X"
                if re.search(r"hra|high res", d, re.I):
                    return "DTS-HD HRA"
            return label
    m = re.search(r"\(([^,)]+)", d)
    return m.group(1).strip() if m else ""


# ------------------------------------------------------------------------------ verze 1080p ze 4K
_HBC_1080 = {"hbc:4K Analog": "hbc:1080p Analog", "hbc:4K Digital": "hbc:1080p Digital",
             "hbc:4K Purist": "hbc:1080p Analog", "hbc:AV1 4K Analog": "hbc:AV1 1080p Analog",
             "hbc:AV1 4K Analog Original Grain": "hbc:AV1 1080p Analog Original Grain", "hbc:AV1 4K Digital": "hbc:AV1 1080p Digital"}


def is_4k_sti(sti: dict) -> bool:
    res = (sti or {}).get("Resolution") or {}
    return int(res.get("Width") or 0) > 1920 or int(res.get("Height") or 0) > 1088


def preset_1080p_for(preset_key: str, table=None, kind: str = "") -> str:
    """Preset verze 1080p k presetu 4K filmu. 2.16.0-dev.9: podle tabulky „Který preset kdy“ – preset z řádku 4K
    (druh obrazu z výchozího presetu filmu, jinak první shodný sloupec) → týž sloupec řádku 1080p, když tam není
    Vybrat ručně; jinak jako dřív 4K Analog → 1080p Analog, 4K Digital → 1080p Digital, 4K Purist → 1080p Analog;
    jiný preset → "" (použije se týž preset s omezením na 1920 × 1080)."""
    k = str(preset_key or "")
    if table is not None and k:
        t = preset_table(table)
        kinds = ([kind] if kind in PRESET_KINDS else []) + [x for x in PRESET_KINDS if x != kind]
        for kd in kinds:
            if t["4k"][kd] == k and t["1080p"][kd] != "manual":
                return t["1080p"][kd]
    return _HBC_1080.get(k, "")


# ------------------------------------------------------------------------------ výchozí preset filmu (2.16.0-dev.9)
# Tabulka „Který preset kdy“ (Nastavení → Nové úlohy, autor 10. 12. 2026): rozlišení zdroje × druh obrazu → preset
# nebo „manual“ (Vybrat ručně). Druh obrazu se dnes určuje podle roku v názvu (hranice nastavitelné); tabulka na tom,
# jak se druh určí, nezávisí – po analýze zrna se jen přidá další zdroj rozhodnutí a rok zůstane jako záloha.
# Uloží se jen buňky, které se liší od výchozích ({} = výchozí – nová výchozí hodnota v další verzi se pak projeví).
PRESET_RES = ("4k", "1080p", "sd")
PRESET_KINDS = ("analog", "digital", "unknown")
DEFAULT_PRESET_TABLE = {
    "4k": {"analog": "hbc:4K Analog", "digital": "hbc:4K Digital", "unknown": "manual"},
    "1080p": {"analog": "hbc:1080p Analog", "digital": "hbc:1080p Digital", "unknown": "manual"},
    "sd": {"analog": "hbc:SD Analog", "digital": "hbc:SD Digital", "unknown": "manual"},
}
DEFAULT_YEAR_RULES = {"analog_until": 2001, "verify_until": 2012}
YEAR_RULE_MIN, YEAR_RULE_MAX = 1900, 2100
_PRESET_CELL_RE = re.compile(r"^(hbc|hb|user):.{1,190}$")


def _preset_cell(v) -> str:
    v = str(v or "").strip() if isinstance(v, str) else ""
    return v if (v == "manual" or _PRESET_CELL_RE.match(v)) else ""


def preset_table(d) -> dict:
    """Celá tabulka (každá buňka vyplněná): uložené buňky přes výchozí."""
    d = d if isinstance(d, dict) else {}
    out = {}
    for r in PRESET_RES:
        row = d.get(r) if isinstance(d.get(r), dict) else {}
        out[r] = {k: (_preset_cell(row.get(k)) or DEFAULT_PRESET_TABLE[r][k]) for k in PRESET_KINDS}
    return out


def preset_table_store(d) -> dict:
    """Co uložit do manager_config.json: jen buňky, které se liší od výchozích (všechny výchozí = {})."""
    full = preset_table(d)
    out = {}
    for r in PRESET_RES:
        for k in PRESET_KINDS:
            if full[r][k] != DEFAULT_PRESET_TABLE[r][k]:
                out.setdefault(r, {})[k] = full[r][k]
    return out


def _year_val(v, default: int) -> int:
    try:
        n = int(float(v))
    except (TypeError, ValueError):
        return default
    return max(YEAR_RULE_MIN, min(YEAR_RULE_MAX, n))


def year_rules(d) -> dict:
    """Hranice roků (celé): Analog do roku analog_until, Analog s upozorněním „ověřit“ do verify_until, potom Digital.
    verify_until nikdy menší než analog_until (stejné = bez přechodného období)."""
    d = d if isinstance(d, dict) else {}
    a = _year_val(d.get("analog_until"), DEFAULT_YEAR_RULES["analog_until"])
    v = _year_val(d.get("verify_until"), DEFAULT_YEAR_RULES["verify_until"])
    return {"analog_until": a, "verify_until": max(a, v)}


def year_rules_store(d) -> dict:
    r = year_rules(d)
    return {} if r == DEFAULT_YEAR_RULES else r


def kind_by_year(year, rules=None) -> tuple:
    """Druh obrazu podle roku v názvu → ("analog" / "digital" / "unknown", ověřit)."""
    try:
        y = int(year or 0)
    except (TypeError, ValueError):
        y = 0
    if not y:
        return "unknown", False
    r = year_rules(rules)
    if y <= r["analog_until"]:
        return "analog", False
    if y <= r["verify_until"]:
        return "analog", True
    return "digital", False


# Druh obrazu podle zrna (2.20.0-dev.1, bod 8.68): změřená síla zrna (prep_grain.py, v obraze 1080p) → stupeň → Analog / Digital a změna RF.
# Hranice stupňů, druh i RF si uživatel upraví (Nastavení → Příprava, Rozšířené možnosti). Výchozí hodnoty z měření 238 filmů (12/2026).
# Druh „year“ = podle roku v názvu, když je jistý: do „Analog do roku“ Analog, jinak Digital (2.20.0-dev.19).
GRAIN_LEVELS = ("clean", "light", "grain", "strong", "extreme")
GRAIN_KINDS = ("analog", "digital", "year")
DEFAULT_GRAIN_RULES = {"max": [0.5, 1.0, 1.8, 3.0], "kind": ["digital", "year", "analog", "analog", "analog"], "rf": [0.0, 0.0, 0.0, 0.0, 0.0]}
GRAIN_MAX_LIMIT, GRAIN_RF_LIMIT = 20.0, 6.0


def _limited(v, lo: float, hi: float, d: float) -> float:
    try:
        f = float(v)
        return max(lo, min(hi, f)) if f == f else d
    except (TypeError, ValueError):
        return d


def grain_rules(d) -> dict:
    """Celá tabulka: {"max": horní hranice prvních čtyř stupňů (vzestupně), "kind": druh obrazu, "rf": změna RF po půl stupni}."""
    d, D = d if isinstance(d, dict) else {}, DEFAULT_GRAIN_RULES
    mx, kd, rf = (d.get(k) if isinstance(d.get(k), list) else [] for k in ("max", "kind", "rf"))
    top, out = 0.05, {"max": [], "kind": [], "rf": []}
    for i, v in enumerate(D["max"]):
        top = max(top, round(_limited(mx[i] if i < len(mx) else v, 0.1, GRAIN_MAX_LIMIT, v), 2))
        out["max"].append(top)
    for i in range(len(GRAIN_LEVELS)):
        k = kd[i] if i < len(kd) else ""
        out["kind"].append(k if k in GRAIN_KINDS else D["kind"][i])
        out["rf"].append(round(2 * _limited(rf[i] if i < len(rf) else D["rf"][i], -GRAIN_RF_LIMIT, GRAIN_RF_LIMIT, D["rf"][i])) / 2)
    return out


def grain_rules_store(d) -> dict:
    r = grain_rules(d)
    return {} if r == DEFAULT_GRAIN_RULES else r


def _year_kind(k: str, by_year) -> str:
    return k if k != "year" else "analog" if tuple(by_year or ()) == ("analog", False) else "digital"


def kind_by_grain(s, rules=None, by_year=None) -> dict:
    """Síla zrna → {"lvl": stupeň 0–4, "kind": analog / digital, "rf": změna RF, "fy": 1 = druh určil rok}; nezměřeno → {}.
    by_year = co vychází podle roku filmu (kind_by_year) – pro stupně, kde má rozhodnout on."""
    if s is None:
        return {}
    r = grain_rules(rules)
    i = next((n for n, m in enumerate(r["max"]) if float(s) < m), len(r["max"]))
    return {"lvl": i, "kind": _year_kind(r["kind"][i], by_year), "rf": r["rf"][i], **({"fy": 1} if r["kind"][i] == "year" else {})}


def grain_near_edge(s: float, rules=None, by_year=None) -> bool:
    """Je výsledek tak blízko hranice, za kterou by film dostal něco jiného, že se vyplatí změřit ještě jednou tolik míst?"""
    r = grain_rules(rules)
    r["kind"] = [_year_kind(k, by_year) for k in r["kind"]]
    return any(abs(float(s) - m) < max(0.12, 0.12 * m) and (r["kind"][i], r["rf"][i]) != (r["kind"][i + 1], r["rf"][i + 1]) for i, m in enumerate(r["max"]))


def res_class(sti: dict) -> str:
    """Řádek tabulky podle zdroje: DVD a obraz pod 700 řádků → sd, nad 1920 × 1080 → 4k, jinak 1080p (720p i 1080p).
    Stejné hranice jako výchozí preset do 2.16.0-dev.8."""
    sti = sti or {}
    res = sti.get("Resolution") or {}
    w, h = int(res.get("Width") or 0), int(res.get("Height") or 0)
    typ = sti.get("Type")
    if int(typ if typ is not None else 3) == jb.DVD_TYPE or h < 700:
        return "sd"
    return "4k" if (w > 1920 or h > 1080) else "1080p"


def limit_task_to_1080p(task: dict, sti: dict):
    """Omezí úlohu na nejvýš 1920 × 1080 (anamorfní Žádné) – verze 1080p s vlastním presetem."""
    task["MaxWidth"] = 1920
    task["MaxHeight"] = 1080
    task["Anamorphic"] = jb.ANAM_NONE
    task["Width"] = 0
    task["Height"] = 0
    jb.apply_picture(task, sti, "source")


# ------------------------------------------------------------------------------ názvy výstupu
TOKENS = ("title", "year", "edition", "resolution", "codec", "hdr", "source", "folder")
NAMING_PROFILES = {
    "off": {"template": "", "version": " - {version}"},
    "plex": {"template": "{title} ({year})< {edition-{edition}}>", "version": " - {version}"},
    "jellyfin": {"template": "{title} ({year})", "version": " - {version}"},
    "emby": {"template": "{title} ({year})", "version": " - {version}"},
    "kodi": {"template": "{title} ({year})", "version": " - {version}"},
    "custom": {"template": "{title} ({year})< - {edition}>", "version": " - {version}"},
}
DEFAULT_NAMING = {"profile": "off", "template": NAMING_PROFILES["custom"]["template"]}
_BAD_CHARS_RE = re.compile(r'[\\/:*?"<>|\x00-\x1f]')


def sanitize_naming(d) -> dict:
    out = dict(DEFAULT_NAMING)
    if not isinstance(d, dict):
        return out
    if d.get("profile") in NAMING_PROFILES:
        out["profile"] = d["profile"]
    t = str(d.get("template") or "").strip()
    if t and len(t) <= 300:
        out["template"] = t
    return out


def _fill(tpl: str, fields: dict) -> str:
    """Značky {x} a volitelné části <…> (zmizí, když je některá značka v nich prázdná). Plex {edition-…} je značka
    edice v názvu (Plex ji čte ze složených závorek)."""
    def seg(m):
        inner = m.group(1)
        names = re.findall(r"\{([a-z_]+)\}", inner)
        if any(not str(fields.get(n) or "").strip() for n in names):
            return ""
        return inner
    s = re.sub(r"<([^<>]*)>", seg, tpl)
    # {edition-{edition}} (Plex): vnitřní značku nahradit, vnější závorky ponechat
    s = re.sub(r"\{edition-\{edition\}\}", lambda m: "{edition-" + str(fields.get("edition") or "") + "}", s)
    s = re.sub(r"\{([a-z_]+)\}", lambda m: str(fields.get(m.group(1), m.group(0))) if m.group(1) in TOKENS
               else m.group(0), s)
    return s


def clean_file_stem(s: str) -> str:
    s = _BAD_CHARS_RE.sub(" ", str(s or ""))
    s = re.sub(r"\(\s*\)", "", s)
    s = re.sub(r"\s+", " ", s).strip(" .-")
    return s[:180]


def render_name(naming: dict, fields: dict, fallback: str, version: str = "", edition: str = "") -> str:
    """Název výstupu (bez přípony). naming = Nastavení (profile, template); fallback = název podle zdroje (Vypnuto,
    nebo chybí název filmu); version = např. „1080p“ u odvozené verze; edition = edice zvolené verze filmu
    (2.16.0-dev.5, víc střihů na disku) – do značky {edition}, a když ji šablona nemá, za název „ - edice“."""
    nm = sanitize_naming(naming)
    prof = NAMING_PROFILES[nm["profile"]]
    tpl = nm["template"] if nm["profile"] == "custom" else prof["template"]
    ed = clean_file_stem(edition) if edition else ""
    used_ed = False
    if tpl and str(fields.get("title") or "").strip():
        f = dict(fields)
        if ed:
            f["edition"] = ed
            used_ed = "{edition" in tpl
        if not f.get("year"):
            # rok chybí: „Název ()“ nedává smysl – kolem roku se odstraní i závorky
            tpl = re.sub(r"\s*\(\{year\}\)", "", tpl)
        base = clean_file_stem(_fill(tpl, {k: ("" if v is None else str(v)) for k, v in f.items()}))
    else:
        base = clean_file_stem(fallback)
    if ed and not used_ed:
        base = clean_file_stem(base + " - " + ed)
    if version:
        base = clean_file_stem(base + prof["version"].replace("{version}", version))
    return fix_win_reserved(base) or "output"


# ------------------------------------------------------------------------------ složka filmu s bonusy (2.16.0-dev.5)
# Film bez bonusů jde do Outputs jako dosud (jen soubor). Film s bonusy dostane složku „Název (Rok)“ a bonusy podsložky
# podle cílové knihovny: Plex (a Vypnuto / Vlastní) Behind The Scenes … Other; Jellyfin a Emby stejné druhy malými
# písmeny, neurčený druh do „extras“ (Emby složku „other“ nezná); Kodi 21 jen jednu složku Extras.
EXTRA_KIND_KEYS = ("behindthescenes", "deleted", "featurettes", "interviews", "scenes", "shorts", "trailers", "other")
_PLEX_EXTRAS = {"behindthescenes": "Behind The Scenes", "deleted": "Deleted Scenes", "featurettes": "Featurettes",
                "interviews": "Interviews", "scenes": "Scenes", "shorts": "Shorts", "trailers": "Trailers",
                "other": "Other"}
_LOWER_EXTRAS = {k: v.lower() for k, v in _PLEX_EXTRAS.items()}
_LOWER_EXTRAS["other"] = "extras"


def extras_folder(profile: str, kind: str) -> str:
    """Název podsložky bonusu podle cílové knihovny (profil názvů v Nastavení)."""
    k = kind if kind in EXTRA_KIND_KEYS else "other"
    if profile == "kodi":
        return "Extras"
    if profile in ("jellyfin", "emby"):
        return _LOWER_EXTRAS[k]
    return _PLEX_EXTRAS[k]


_WIN_RESERVED = ({"con", "prn", "aux", "nul"} | {f"com{i}" for i in range(1, 10)} | {f"lpt{i}" for i in range(1, 10)}
                 | {"com¹", "com²", "com³", "lpt¹", "lpt²", "lpt³"})


def fix_win_reserved(s: str) -> str:
    """Rezervovaný název Windows (CON, NUL, COM1 …) podtržítkem hned za ním. Windows bere za název část před první
    tečkou bez mezer na konci: „CON.2024“ i „CON .2024“ jsou rezervované. S7 (2.16.0-dev.16, AUD-2.2, 4.9): dřív se
    podtržítko přidalo na konec („CON.2024_“ – pořád rezervované) a název výstupu se nekontroloval vůbec („CON.mkv“)."""
    s = str(s or "")
    stem = s.split(".", 1)[0].rstrip(" ")
    if stem.lower() in _WIN_RESERVED:
        return s[:len(stem)] + "_" + s[len(stem):]
    return s


def safe_part(s, n: int = 120) -> str:
    """Jedna část cesty (složka nebo název souboru bez přípony) platná i na Windows: bez zakázaných znaků a lomítek,
    bez teček a mezer na konci, ne rezervované názvy (CON, NUL, COM1 …), nejvýš n znaků."""
    s = _BAD_CHARS_RE.sub(" ", str(s or ""))
    s = re.sub(r"\s+", " ", s).strip(" .")
    s = s[:n].strip(" .")
    return fix_win_reserved(s)


def join_rel(*parts) -> str:
    """Relativní cesta ve výstupní složce (oddělovač /) z platných částí; prázdné části vynechá."""
    out = [safe_part(p) for p in parts if str(p or "").strip()]
    return "/".join(x for x in out if x)


def film_folder(naming: dict, fields: dict, fallback: str) -> str:
    """Složka filmu s bonusy: název filmu podle šablony bez edice a verze (Plex: „Název (Rok)“), u Vypnuto podle zdroje."""
    f = dict(fields or {})
    f["edition"] = ""
    return safe_part(render_name(naming, f, fallback))


# ------------------------------------------------------------------------------ název složky filmu (2.16.0-dev.6, bod 8.36)
# Vlastní šablona složky, zvlášť od šablony názvu souboru: Nastavení → Nové úlohy „Název složky filmu“. Výchozí
# „{title} ({year})“ (Plex, Jellyfin, Emby i Kodi čekají „Název (Rok)“). Značky {title} a {year}, volitelné části <…>;
# bez rozpoznaného názvu filmu podle zdroje. Výhledově český název z databáze filmů (zadání oddíl 5 „Později“).
FOLDER_TOKENS = ("title", "year")
DEFAULT_FOLDER_TPL = "{title} ({year})"


def sanitize_folder_template(t) -> str:
    """Šablona názvu složky – musí obsahovat {title} (jinak by všechny filmy šly do jedné složky), nejvýš 200 znaků."""
    t = re.sub(r"[\x00-\x1f]", "", str(t or "")).strip()
    if not t or len(t) > 200 or "{title}" not in t:
        return DEFAULT_FOLDER_TPL
    return t


def folder_name(tpl: str, fields: dict, fallback: str) -> str:
    """Název složky filmu podle šablony složky (jedna část cesty platná i na Windows)."""
    tpl = sanitize_folder_template(tpl)
    f = {"title": str((fields or {}).get("title") or ""), "year": (fields or {}).get("year") or ""}
    if not f["title"].strip():
        return safe_part(clean_file_stem(fallback))
    if not f["year"]:                         # bez roku i bez závorek kolem něj: „Název ({year})“, „Název [{year}]“
        tpl = re.sub(r"\s*(?:\(\{year\}\)|\[\{year\}\]|\{year\})", "", tpl)
    vals = {k: "" for k in TOKENS}
    vals.update({k: ("" if v is None else str(v)) for k, v in f.items()})
    out = re.sub(r"\{[a-z_]+\}", "", _fill(tpl, vals))
    return safe_part(clean_file_stem(out)) or safe_part(clean_file_stem(fallback))


# ------------------------------------------------------------------------------ díly seriálů (2.16.0-dev.15, R6)
# Jedna šablona pro díly ze souborů i z disku, když jsou zapnuté „Názvy podle šablony“: složka „Seriál/Season 01“,
# soubor „Seriál - S01E02 - Název dílu“. Rok v názvu seriálu jen s volbou (výchozí vypnuto – „Seriál (2012)“).
# Názvy vypnuté: díly ze souborů jako zdroj, díly z disku „název disku - S01E02“ (disk názvy dílů nemá).
# Odstranění prokládání u prokládaného zdroje (2.16.0-dev.15, autor 14. 12.): filtr, jeho předvolba a detekce prokládání
# pro úlohy z Přípravy a tlačítko „Zapnout …“ v editoru; výchozí Bwdif / Výchozí / detekce Výchozí (R1 z dev.14).
# Předvolby jako HandBrake 1.11 (hb_catalog), bez „custom“ (potřebuje vlastní řetězec – jde nastavit v editoru úlohy).
DEINT_FILTERS = ("bwdif", "yadif", "decomb")
DEINT_PRESETS = {"bwdif": ("default", "bob"), "yadif": ("default", "skip-spatial", "bob"),
                 "decomb": ("default", "bob", "eedi2", "eedi2bob")}
COMB_MODES = ("default", "permissive", "fast", "off")
DEFAULT_DEINT = {"filter": "bwdif", "preset": "default", "comb": "default"}


def sanitize_deint(d) -> dict:
    """{"filter", "preset", "comb"} – neznámé hodnoty nahradí výchozí; předvolba, kterou filtr nemá, = „default“."""
    d = d if isinstance(d, dict) else {}
    f = str(d.get("filter") or "").lower()
    f = f if f in DEINT_FILTERS else DEFAULT_DEINT["filter"]
    p = str(d.get("preset") or "").lower()
    p = p if p in DEINT_PRESETS[f] else "default"
    c = str(d.get("comb") or "").lower()
    c = c if c in COMB_MODES else DEFAULT_DEINT["comb"]
    return {"filter": f, "preset": p, "comb": c}


EPISODE_TOKENS = ("series", "show", "year", "season", "episode", "ep_title")
DEFAULT_EPISODE_TPL = "{series} - S{season}E{episode}< - {ep_title}>"


def sanitize_episode_template(t) -> str:
    """Šablona názvu dílu – musí obsahovat {episode} (jinak by díly měly stejný název), nejvýš 200 znaků."""
    t = re.sub(r"[\x00-\x1f]", "", str(t or "")).strip()
    if not t or len(t) > 200 or "{episode}" not in t:
        return DEFAULT_EPISODE_TPL
    return t


def series_name(show, year=None, year_on: bool = False) -> str:
    """Název seriálu pro složku a soubor: „Seriál“, s volbou roku „Seriál (2012)“ (jedna část cesty)."""
    s = clean_file_stem(show) or "Serial"
    if year_on and str(year or "").strip().isdigit():
        s = "%s (%s)" % (s, int(year))
    return safe_part(s) or "Serial"


def episode_fields(show, year, season, episode, episode_last=None, ep_title: str = "", year_on: bool = False) -> dict:
    """Hodnoty značek šablony dílu: {series} (s rokem podle volby), {show}, {year}, {season} a {episode} dvoumístně
    („02“, díl přes víc dílů „02-E03“), {ep_title}."""
    se = int(season or 0)
    e = int(episode or 0)
    el = int(episode_last) if episode_last not in (None, "") else e
    ep = "%02d" % e + ("-E%02d" % el if el and el != e else "")
    return {"series": series_name(show, year, year_on), "show": clean_file_stem(show) or "Serial",
            "year": str(year or ""), "season": "%02d" % se, "episode": ep, "ep_title": clean_file_stem(ep_title or "")}


def episode_name(tpl: str, fields: dict) -> str:
    """Název souboru dílu (bez přípony) podle šablony; volitelné části <…> zmizí, když je značka v nich prázdná."""
    tpl = sanitize_episode_template(tpl)
    f = {k: ("" if v is None else str(v)) for k, v in (fields or {}).items()}

    def seg(m):
        names = re.findall(r"\{([a-z_]+)\}", m.group(1))
        return "" if any(not f.get(n, "").strip() for n in names) else m.group(1)
    out = re.sub(r"<([^<>]*)>", seg, tpl)
    out = re.sub(r"\{([a-z_]+)\}", lambda m: f.get(m.group(1), "") if m.group(1) in EPISODE_TOKENS else m.group(0), out)
    out = re.sub(r"\(\s*\)", "", out)
    return safe_part(clean_file_stem(out), 180) or "Episode"


def episode_folder(fields: dict) -> str:
    """Složka dílu: „Seriál/Season 01“ (Plex, Jellyfin, Emby i Kodi)."""
    return join_rel((fields or {}).get("series") or "Serial", "Season %s" % ((fields or {}).get("season") or "00"))


def resolution_label(w: int, h: int) -> str:
    w, h = int(w or 0), int(h or 0)
    if w >= 3200 or h >= 1800:
        return "2160p"
    if w >= 1700 or h >= 1000:
        return "1080p"
    if w >= 1100 or h >= 700:
        return "720p"
    if h >= 560:
        return "576p"
    return "480p" if h else ""


def codec_label(task: dict) -> str:
    sn = str(((task or {}).get("VideoEncoder") or {}).get("ShortName") or "").lower()
    if "265" in sn or "hevc" in sn:
        return "HEVC"
    if "264" in sn or "avc" in sn:
        return "H.264"
    if "av1" in sn:
        return "AV1"
    if "vp9" in sn:
        return "VP9"
    return sn.upper()


_SRC_TAGS = ((r"remux", "Remux"), (r"web-?dl", "WEB-DL"), (r"webrip", "WEBRip"), (r"hdtv", "HDTV"),
             (r"blu-?ray|bdrip|brrip", "BluRay"), (r"dvd", "DVD"))


def source_label(kind: str, name: str, is_4k: bool) -> str:
    if kind in ("bd", "iso_bd"):
        return "UHD BluRay" if is_4k else "BluRay"
    if kind in ("dvd", "iso_dvd"):
        return "DVD"
    for rx, label in _SRC_TAGS:
        if re.search(r"(?<![a-z])" + rx + r"(?![a-z])", str(name or ""), re.I):
            return label
    return ""


def name_fields(film: dict, task: dict, sti: dict, kind: str, src_name: str, folder: str, hdr: str = "") -> dict:
    """Hodnoty značek šablony z rozpoznaného filmu a úlohy (hdr = HDR10 / Dolby Vision ze souhrnu zdroje)."""
    res = (sti or {}).get("Resolution") or {}
    ow, oh = int((task or {}).get("Width") or 0), int((task or {}).get("Height") or 0)
    return {"title": str((film or {}).get("title") or ""), "year": (film or {}).get("year") or "",
            "edition": str((film or {}).get("edition") or ""),
            "resolution": resolution_label(ow or res.get("Width"), oh or res.get("Height")),
            "codec": codec_label(task), "hdr": str(hdr or ""),
            "source": source_label(kind, src_name, is_4k_sti(sti)), "folder": str(folder or "")}


# ------------------------------------------------------------------------------ Upravit vybrané a výjimky presetu (2.16.0-dev.17)
# Pole editoru Upravit vybrané (N1) – i zapamatované nastavení série nebo seriálu (Nastavení prep_group_opts), které
# dostanou díly načtené později. Výška omezení rozměru → (šířka, výška) jako v editoru úlohy (ED_RES_LIMITS ve webu).
JOB_OPT_RES = {"4320": (7680, 4320), "2160": (3840, 2160), "1440": (2560, 1440), "1080": (1920, 1080),
               "720": (1280, 720), "576": (720, 576), "480": (720, 480)}
JOB_OPT_ADDONS = ("lpcm", "dts", "forced", "clean")
_OPT_RES = {
    "enc_preset": re.compile(r"^[A-Za-z0-9_.-][A-Za-z0-9_. -]{0,23}$"),       # i „high quality“ (AMD) – 2.19.0-dev.7
    "deint": re.compile(r"^(off|(bwdif|yadif|decomb):[a-z0-9_-]{1,24})$"),     # i „yadif:skip-spatial“
    "denoise": re.compile(r"^(off|nlmeans:[a-z0-9_]{1,24}(:[a-z0-9_]{1,24})?|(hqdn3d|bm3d):[a-z0-9_]{1,24})$"),   # bm3d 2.17.0-dev.2
    "deband": re.compile(r"^(off|default|custom)$"),                          # Deband (HandBrake 1.12, 2.17.0-dev.2)
    "sharpen": re.compile(r"^(off|(unsharp|lapsharp):[a-z0-9_]{1,24}(:[a-z0-9_]{1,24})?)$"),
}
PRESET_KEY_RE = re.compile(r"^(hbc|hb|user):.{1,190}$")


def sanitize_job_opts(d) -> dict:
    """Jen známá pole se známým tvarem: preset, quality (RF), enc_preset, deint / denoise / sharpen ("off" nebo
    "filtr:předvolba[:ladění]"), crop (auto / loose / none), maxres ("" = rozlišení zdroje, jinak výška), rules (again
    = vybrat stopy znovu podle pravidel / hb = přesně jako HandBrake), ad_<doplněk> (on / off / inherit), reviewed."""
    out = {}
    if not isinstance(d, dict):
        return out
    pk = d.get("preset")
    if isinstance(pk, str) and PRESET_KEY_RE.match(pk):
        out["preset"] = pk
    q = d.get("quality")
    if q not in (None, "") and not isinstance(q, bool):
        try:
            qf = float(q)
        except (TypeError, ValueError):
            qf = None
        if qf is not None and 0 <= qf <= 70:
            out["quality"] = round(qf, 2)
    for k, rx in _OPT_RES.items():
        v = d.get(k)
        if isinstance(v, str) and rx.match(v):
            out[k] = v
    if d.get("crop") in ("auto", "loose", "none"):
        out["crop"] = d["crop"]
    if "maxres" in d and (d["maxres"] in ("", None) or str(d["maxres"]) in JOB_OPT_RES):
        out["maxres"] = "" if d["maxres"] in ("", None) else str(d["maxres"])
    if d.get("rules") in ("again", "hb"):
        out["rules"] = d["rules"]
    for k in JOB_OPT_ADDONS:
        v = d.get("ad_" + k)
        if v in ("on", "off", "inherit"):
            out["ad_" + k] = v
    if d.get("reviewed") is True:
        out["reviewed"] = True
    return out


def sanitize_group_opts(d) -> dict:
    """Zapamatované nastavení dílů (Nastavení prep_group_opts): {klíč seriálu: {"*" nebo číslo série: pole}} – pro
    díly načtené později. Výchozí hodnoty („podle pravidel“, doplněk „podle presetu / Nastavení“) se neukládají."""
    out = {}
    if not isinstance(d, dict):
        return out
    for k, v in list(d.items())[:500]:
        ks = str(k or "").strip().lower()[:200]
        if not ks or not isinstance(v, dict):
            continue
        m = {}
        for sk, o in list(v.items())[:100]:
            sk = str(sk)
            if not (sk == "*" or sk.isdigit()):
                continue
            so = sanitize_job_opts(o)
            if so.get("rules") == "again":
                so.pop("rules")
            for a in JOB_OPT_ADDONS:
                if so.get("ad_" + a) == "inherit":
                    so.pop("ad_" + a)
            if so:
                m[sk] = so
        if m:
            out[ks] = m
    return out


PRESET_RULE_FIELDS = ("langs", "others", "commentary", "audio_order", "sub_order", "ac3", "ac3_scope", "ac3_2ch", "ac3_dts",
                      "ac3_reuse")


def sanitize_preset_rules(d) -> dict:
    """Pravidla stop jednoho presetu (okno presetu): {"mode": "hb"} = přesně jako HandBrake, {"mode": "custom", …} =
    vlastní pravidla; „podle Nastavení“ = {} (neukládá se)."""
    if not isinstance(d, dict):
        return {}
    if d.get("mode") == "hb":
        return {"mode": "hb"}
    if d.get("mode") != "custom":
        return {}
    r = sanitize_track_rules(d)
    out = {"mode": "custom"}
    for k in PRESET_RULE_FIELDS:
        out[k] = r[k]
    return out


def sanitize_preset_addons(d) -> dict:
    """Doplňky HB Clusteru jednoho presetu: lpcm / forced / clean = true / false, dts = merge / keep_both."""
    out = {}
    if not isinstance(d, dict):
        return out
    for k in ("lpcm", "forced", "clean"):
        if isinstance(d.get(k), bool):
            out[k] = d[k]
    if d.get("dts") in ("merge", "keep_both"):
        out["dts"] = d["dts"]
    return out


def sanitize_preset_opts(d) -> dict:
    """Výjimky presetů (Nastavení prep_preset_opts): {klíč presetu: {"addons": {...}, "rules": {...}}} – nejvýš 500."""
    out = {}
    if not isinstance(d, dict):
        return out
    for k, v in list(d.items())[:500]:
        if not (isinstance(k, str) and len(k) <= 200 and PRESET_KEY_RE.match(k)) or not isinstance(v, dict):
            continue
        e = {}
        a = sanitize_preset_addons(v.get("addons"))
        if a:
            e["addons"] = a
        r = sanitize_preset_rules(v.get("rules"))
        if r:
            e["rules"] = r
        if e:
            out[k] = e
    return out
