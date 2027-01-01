# ==============================================================================
# HB CLUSTER MANAGER - STRUKTURA DISKŮ PRO PŘÍPRAVU ÚLOH (disc_structure.py, 2.16.0)
# ==============================================================================
"""Čtení struktury Blu-ray bez dekódování obrazu (záložka Nové úlohy, 2.16.0-dev.1).

Z playlistů (BDMV/PLAYLIST/*.mpls) a popisů klipů (BDMV/CLIPINF/*.clpi) zjistí délku, kapitoly, úseky (klip + začátek
a konec), stopy s jazyky a kodeky a velikost každého titulu. Čte složku Blu-ray i obraz ISO (malé soubory vybere 7-Zip).

Čísla titulů jsou stejná jako v HandBrake (a tedy v HandBrake GUI): HandBrake 1.11 bere seznam playlistů z libbluray
1.4 s filtrem TITLES_RELEVANT (bez duplicitních playlistů a bez playlistů, kde se stejný úsek opakuje víc než dvakrát),
seřadí ho podle čísla playlistu a tituly čísluje od 1 – nejkratší délka titulu číslování nemění (krátké tituly jen
vynechá ve výsledku skenu). Duplicita = shodné úseky, značky, vedlejší cesty i tabulky stop STN všech úseků (playlisty
se stejnými úseky, ale jinými stopami jsou dva tituly). Které ze dvou shodných playlistů libbluray ponechá, záleží na
pořadí souborů ve složce, proto se číslo vždy ověří skenem HandBrake (pole Playlist) – viz prep.py. Kapitoly, zvuk
a titulky titulu odpovídají seznamu HandBrake (bd.c: kapitola těsně před koncem se vynechá, zvuk z vybraného úseku).

Modul jen čte: nic nezapisuje do zdroje. Formát podle veřejných popisů formátu BD-ROM (žádný převzatý kód).
"""

import os
import re
import signal
import struct
import shutil
import subprocess

import source_check             # je zdroj celý? (2.20.0-dev.7)

TICKS_PER_SEC = 45000          # časy v MPLS a CLPI (45 kHz)
MAX_PLAYLISTS = 3000           # pojistka proti nesmyslně velkým složkám (běžné disky mají do ~1000 playlistů)
MAX_SMALL_FILE = 4 * 1024 * 1024

VIDEO_CODING = {0x01: "mpeg1", 0x02: "mpeg2", 0x1B: "h264", 0x20: "mvc", 0xEA: "vc1", 0x24: "hevc"}
AUDIO_CODING = {0x03: "mp1", 0x04: "mp2", 0x80: "lpcm", 0x81: "ac3", 0x82: "dts", 0x83: "truehd", 0x84: "eac3",
                0x85: "dtshd_hra", 0x86: "dtshd_ma", 0xA1: "eac3", 0xA2: "dtshd"}
GRAPHICS_CODING = {0x90: "pgs", 0x91: "ig", 0x92: "text"}
VIDEO_FORMAT = {1: "480i", 2: "576i", 3: "480p", 4: "1080i", 5: "720p", 6: "1080p", 7: "576p", 8: "2160p"}
VIDEO_HEIGHT = {"480i": 480, "576i": 576, "480p": 480, "1080i": 1080, "720p": 720, "1080p": 1080, "576p": 576, "2160p": 2160}
VIDEO_RATE = {1: 23.976, 2: 24.0, 3: 25.0, 4: 29.97, 6: 50.0, 7: 59.94}
AUDIO_FORMAT = {1: "mono", 3: "stereo", 6: "multi", 12: "stereo+multi"}
AUDIO_RATE = {1: 48000, 4: 96000, 5: 192000, 12: 192000, 14: 96000}
DYNAMIC_RANGE = {0: "", 1: "hdr10", 2: "dv"}      # HEVC v playlistech UHD (verze 0300)

_PLAYLIST_RE = re.compile(r"^(\d{5})\.mpls$", re.I)


def playlist_number(name: str) -> int:
    """Číslo playlistu z názvu souboru („00800.mpls“ → 800) – jako atoi() v libbluray (bez čísla 0)."""
    m = re.match(r"\s*([+-]?\d+)", str(name or ""))
    return int(m.group(1)) if m else 0


def _u8(b, p):
    return b[p]


def _u16(b, p):
    return struct.unpack_from(">H", b, p)[0]


def _u32(b, p):
    return struct.unpack_from(">I", b, p)[0]


# Jazyk stopy jako v HandBrake (libhb/lang.c, lang_for_code2): kód ISO 639-2 z disku (bibliografický převede na „T“:
# fre → fra, ger → deu …); kód, který HandBrake nezná, je „und“.
_LANG_B_TO_T = {"alb": "sqi", "arm": "hye", "baq": "eus", "bur": "mya", "chi": "zho", "cze": "ces", "dut": "nld",
                "fre": "fra", "geo": "kat", "ger": "deu", "gre": "ell", "ice": "isl", "mac": "mkd", "mao": "mri",
                "may": "msa", "per": "fas", "rum": "ron", "scc": "srp", "slo": "slk", "tib": "bod", "wel": "cym"}
_HB_LANGS = frozenset("""
aar abk afr aka amh ara arg asm ava ave aym aze bak bam bel ben bih bis bod bos bre bul cat ces cha che chu chv cor cos
cre cym dan deu div dzo ell eng epo est eus ewe fao fas fij fin fra fry ful gla gle glg glv grn guj hat hau heb her hin
hmo hrv hun hye ibo ido iii iku ile ina ind ipk isl ita jav jpn kal kan kas kat kau kaz khm kik kin kir kom kon kor kua
kur lao lat lav lim lin lit ltz lub lug mah mal mar mkd mlg mlt mol mon mri msa mya nau nav nbl nde ndo nep nld nno nob
nor nya oci oji ori orm oss pan pli pol por pus que roh ron run rus sag san sin slk slv sme smo sna snd som sot spa sqi
srd srp ssw sun swa swe tah tam tat tel tgk tgl tha tir ton tsn tso tuk tur twi uig ukr und urd uzb ven vie vol wln wol
xho yid yor zha zho zul""".split())


def _lang(raw: bytes) -> str:
    s = bytes(raw[:3]).decode("ascii", "replace").lower()
    s = _LANG_B_TO_T.get(s, s)
    return s if s in _HB_LANGS or s == "any" else "und"


# ------------------------------------------------------------------------------ playlist (MPLS) jako libbluray 1.4
# Čte se stejně jako v libbluray (mpls_parse.c): stejné kontroly, kdy se playlist nepřečte, a za koncem souboru nuly.
# Porovnání duplicit (_pl_cmp v navigation.c) bere počty úseků, značek a vedlejších cest (i z rozšíření 2.2), všechny
# údaje značek (typ, úsek, čas, PID, délka) a u každého úseku klip, začátek, konec a celou tabulku stop STN.
MPLS_VERSIONS = ("0100", "0200", "0240", "0300")
_PAD = bytes(4096)
_M32 = 0xFFFFFFFF
_M64 = (1 << 64) - 1
MARK_ENTRY = 1                        # značka kapitoly (BD_MARK_ENTRY); 2 = odkaz (link)
_VIDEO_ATTR = (0x01, 0x02, 0xEA, 0x1B, 0x24)
_AUDIO_ATTR = (0x03, 0x04, 0x80, 0x81, 0x82, 0x83, 0x84, 0x85, 0x86, 0xA1, 0xA2)
_HB_TWO_TRACKS = ("truehd", "dtshd_ma", "dtshd_hra")   # HandBrake z nich dělá 2 stopy (jádro AC-3 / DTS + plná stopa)


def _parse_stream(b: bytes, p: int):
    """Jedna položka tabulky STN (stream_entry + stream_attributes) jako _parse_stream v libbluray.
    Vrátí (další pozice, údaje stopy); údaje mají i klíč pro porovnání duplicit (_stream_cmp)."""
    se_len = b[p]
    se = p + 1
    s_type = b[se]
    subpath = subclip = pid = 0
    if s_type == 1:
        pid = _u16(b, se + 1)
    elif s_type == 2:
        subpath, subclip, pid = b[se + 1], b[se + 2], _u16(b, se + 3)
    elif s_type in (3, 4):
        subpath, pid = b[se + 1], _u16(b, se + 2)
    sa = se + se_len
    sa_len = b[sa]
    a = sa + 1
    coding = b[a]
    fmt = rate = char_code = color_space = dr = 0
    hdr_plus = False
    lang = b"\0\0\0"
    if coding in _VIDEO_ATTR:
        fmt, rate = b[a + 1] >> 4, b[a + 1] & 0x0F
        if coding == 0x24:
            dr, color_space = b[a + 2] >> 4, b[a + 2] & 0x0F
            hdr_plus = bool(b[a + 3] & 0x40)
    elif coding in _AUDIO_ATTR:
        fmt, rate = b[a + 1] >> 4, b[a + 1] & 0x0F
        lang = bytes(b[a + 2:a + 5])
    elif coding in (0x90, 0x91):
        lang = bytes(b[a + 1:a + 4])
    elif coding == 0x92:
        char_code = b[a + 1]
        lang = bytes(b[a + 2:a + 5])
    st = {"pid": pid, "coding": coding, "type": s_type,
          "key": (s_type, coding, pid, subpath, subclip, fmt, rate, char_code, color_space, lang)}
    if coding in VIDEO_CODING:
        st["kind"] = "video"
        st["codec"] = VIDEO_CODING[coding]
        st["format"] = VIDEO_FORMAT.get(fmt, "")
        st["fps"] = VIDEO_RATE.get(rate, 0.0)
        if coding == 0x24:
            st["hdr"] = DYNAMIC_RANGE.get(dr, "")
            st["color_space"] = color_space
            st["hdr10plus"] = hdr_plus
    elif coding in AUDIO_CODING:
        st["kind"] = "audio"
        st["codec"] = AUDIO_CODING[coding]
        st["ch"] = AUDIO_FORMAT.get(fmt, "")
        st["rate"] = AUDIO_RATE.get(rate, 0)
        st["lang"] = _lang(lang)
    elif coding in (0x90, 0x91):
        st["kind"] = "pg" if coding == 0x90 else "ig"
        st["codec"] = GRAPHICS_CODING[coding]
        st["lang"] = _lang(lang)
    elif coding == 0x92:
        st["kind"] = "text"
        st["codec"] = "text"
        st["lang"] = _lang(lang)
    else:
        st["kind"] = "other"
    return a + sa_len, st


def _skip_refs(b: bytes, p: int) -> int:
    """Doplňková pole vedlejších stop: počet odkazů (1 B), rezerva (1 B), odkazy (po 1 B), zarovnání na sudý počet."""
    n = b[p]
    return p + 2 + n + (n % 2)


def _parse_stn(b: bytes, p: int) -> dict:
    """Tabulka stop STN jednoho úseku (jako _parse_stn v libbluray 1.4 včetně stop Dolby Vision)."""
    n_v, n_a, n_pg, n_ig, n_a2, n_v2, n_pip, n_dv = (b[p + 4 + i] for i in range(8))
    q = p + 16
    video, audio, pg_all, ig, a2, v2, dv = [], [], [], [], [], [], []
    for lst, cnt in ((video, n_v), (audio, n_a), (pg_all, n_pg + n_pip), (ig, n_ig)):
        for _ in range(cnt):
            q, st = _parse_stream(b, q)
            lst.append(st)
    for _ in range(n_a2):
        q, st = _parse_stream(b, q)
        a2.append(st)
        q = _skip_refs(b, q)
    for _ in range(n_v2):
        q, st = _parse_stream(b, q)
        v2.append(st)
        q = _skip_refs(b, _skip_refs(b, q))
    for _ in range(n_dv):
        q, st = _parse_stream(b, q)
        dv.append(st)

    def keys(lst):
        return tuple(s["key"] for s in lst)
    return {
        "video": video, "audio": audio, "pg": pg_all[:n_pg], "pip_pg": pg_all[n_pg:], "ig": ig, "audio2": a2,
        "video2": v2, "dv": dv,
        # _pi_cmp: počty a stopy (titulky PiP a Dolby Vision libbluray neporovnává)
        "key": ((n_v, n_a, n_pg, n_ig, n_a2, n_v2), keys(video), keys(audio), keys(pg_all[:n_pg]), keys(ig), keys(a2), keys(v2)),
        # bd_audio_equal v HandBrake: hlavní zvuk podle PID a kodeku
        "audio_pc": tuple((s["pid"], s["coding"]) for s in audio),
    }


def _subpath_end(b: bytes, n: int, p: int) -> int:
    """Vedlejší cesta (SubPath) jako _parse_subpath v libbluray: vrátí pozici za ní, nebo −1, když ji libbluray
    nepřečte (položka kratší než 24 B nebo za koncem souboru)."""
    ln = _u32(b, p)
    pos = p + 4
    s = pos + 6
    for _ in range(b[pos + 5]):
        sl = _u16(b, s)
        if sl < 24 or n - (s + 2) < sl:
            return -1
        s += 2 + sl
    return pos + ln


def _ext_subpath_count(b: bytes, n: int, ext_pos: int) -> int:
    """Počet vedlejších cest z rozšíření 2.2 (ext_sub_count v libbluray; bdmv_parse_extension_data)."""
    if ext_pos < 1 or ext_pos > n - 12 or _u32(b, ext_pos) < 1:
        return 0
    num = b[ext_pos + 11]
    if ext_pos > n - 12 - num * 12:
        return 0
    count = 0
    e = ext_pos + 12
    for _ in range(num):
        id1, id2, st, ln = _u16(b, e), _u16(b, e + 2), _u32(b, e + 4), _u32(b, e + 8)
        e += 12
        if st + ext_pos + ln > n:
            break
        if (id1, id2) != (2, 2):
            continue
        q = ext_pos + st
        cnt = _u16(b, q + 4)
        if _u32(b, q) < 1 or cnt < 1:
            continue
        q += 6
        for _ in range(cnt):
            q = _subpath_end(b, n, q)
            if q < 0:
                break
        else:
            count = cnt
    return count


def _hb_chapters(items: list, marks: list, ticks: int) -> list:
    """Kapitoly tak, jak je vypíše HandBrake: libbluray (navigation.c _extrapolate_title, bluray.c ×2 na 90 kHz)
    a HandBrake 1.11 (bd.c vynechá kapitolu, která začíná méně než 1,5 s před koncem titulu; aritmetika bez znaménka).
    Vrátí [(začátek, délka)] v 90 kHz."""
    title_time, t = [], 0
    for it in items:
        title_time.append(t)
        t = (t + it["out"] - it["in"]) & _M32
    entries, prev = [], None
    for mk in marks:
        if mk["type"] != MARK_ENTRY:
            continue
        ref = mk["item"]
        tt = (title_time[ref] + mk["time"] - items[ref]["in"]) & _M32 if ref < len(items) else 0
        e = [tt, 0]
        if mk["dur"]:
            e[1] = mk["dur"]
        elif prev is not None and prev[1] == 0:
            prev[1] = (tt - prev[0]) & _M32
        prev = e
        entries.append(e)
    if prev is not None and prev[1] == 0:
        prev[1] = (ticks - prev[0]) & _M32
    starts = [e[0] * 2 for e in entries]
    durs = [e[1] * 2 for e in entries]
    total = ticks * 2
    out = []
    for i in range(len(entries)):
        if ((total - starts[i]) & _M64) < 135000:
            continue
        d = durs[i]
        if i < len(entries) - 1:
            if starts[i + 1] < starts[i]:
                starts[i + 1] = (starts[i] + d) & _M64
            if ((starts[i + 1] - starts[i]) & _M64) != d:
                d = (starts[i + 1] - starts[i]) & _M64
        elif ((total - starts[i]) & _M64) != d:
            d = (total - starts[i]) & _M64
        out.append((starts[i], d))
    return out


def parse_mpls(data: bytes, name: str = "", stn_cache: dict = None) -> dict:
    """Playlist Blu-ray: úseky (klip, začátek, konec v 45 kHz, tabulka stop), značky, vedlejší cesty a kapitoly jako
    v HandBrake. Soubor, který libbluray nepřečte, → None (libbluray ho vynechá). stn_cache = sdílené tabulky stop
    (na disku se stejné tabulky opakují stokrát – rozeberou se jednou)."""
    if not data or len(data) < 48 or data[:4] != b"MPLS":
        return None
    version = data[4:8].decode("ascii", "replace")
    if version not in MPLS_VERSIONS:
        return None
    n = len(data)
    b = data + _PAD                                     # libbluray za koncem souboru čte nuly
    cache = stn_cache if stn_cache is not None else {}
    try:
        list_pos, mark_pos, ext_pos = _u32(b, 8), _u32(b, 12), _u32(b, 16)
        if list_pos + 10 > n or _u32(b, list_pos) > n - (list_pos + 4):
            return None
        n_items, n_sub = _u16(b, list_pos + 6), _u16(b, list_pos + 8)
        items = []
        p = list_pos + 10
        for _ in range(n_items):
            ln = _u16(b, p)
            if ln < 18 or n - (p + 2) < ln:
                return None
            end = p + 2 + ln
            clip_raw = bytes(b[p + 2:p + 7])
            flags = _u16(b, p + 11)
            it = {"clip": clip_raw.decode("ascii", "replace"), "in": _u32(b, p + 14), "out": _u32(b, p + 18),
                  "cc": flags & 0x0F, "angles": 1, "raw": clip_raw}
            q = p + 34
            if (flags >> 4) & 1:
                it["angles"] = max(1, b[q])
                q += 2 + (it["angles"] - 1) * 10
            # tabulka stop se čte i u úseku kratšího, než udává délka (z následujících bajtů) – stejně jako libbluray
            # v HandBrake; 2.16.0-dev.16: ověřeno t42 A1 na skutečném disku (00162.mpls), proto bez úpravy z AUD-3.12c
            raw = bytes(b[q:q + 2 + _u16(b, q)])
            stn = cache.get(raw)
            if stn is None:
                stn = cache[raw] = _parse_stn(b, q)
            it["stn"] = stn
            items.append(it)
            p = end
        for _ in range(n_sub):
            p = _subpath_end(b, n, p)
            if p < 0:
                return None
        if mark_pos + 6 > n or _u32(b, mark_pos) > n - (mark_pos + 4):
            return None
        n_marks = _u16(b, mark_pos + 4)
        if (n - (mark_pos + 6)) // 14 < n_marks:
            return None
        marks = []
        m = mark_pos + 6
        for _ in range(n_marks):
            marks.append({"type": b[m + 1], "item": _u16(b, m + 2), "time": _u32(b, m + 4), "pid": _u16(b, m + 8),
                          "dur": _u32(b, m + 10)})
            m += 14
        n_ext_sub = _ext_subpath_count(b, n, ext_pos)
    except (struct.error, IndexError):
        return None
    ticks = 0
    for it in items:
        ticks = (ticks + it["out"] - it["in"]) & _M32     # _pl_duration v libbluray (uint32)
    chapters = _hb_chapters(items, marks, ticks)
    cmp_key = (len(items), len(marks), n_sub, n_ext_sub,
               tuple((mk["type"], mk["item"], mk["time"], mk["pid"], mk["dur"]) for mk in marks),
               tuple((it["raw"], it["in"], it["out"], it["stn"]["key"]) for it in items))
    return {
        "name": name, "num": playlist_number(name), "version": version, "items": items, "marks": marks,
        "subpaths": n_sub, "ext_subpaths": n_ext_sub, "ticks": ticks, "duration": round(ticks / TICKS_PER_SEC, 3),
        "chapters": len(chapters), "chapter_list": chapters, "entry_marks": sum(1 for mk in marks if mk["type"] == MARK_ENTRY),
        "stn": items[0]["stn"] if items else _parse_stn(_PAD, 0), "cmp": cmp_key,
    }


def parse_clpi(data: bytes) -> dict:
    """Popis klipu: počet paketů (velikost = 192 B na paket), datový tok a délka (z časů sekvencí STC)."""
    if not data or len(data) < 60 or data[:4] != b"HDMV":
        return None
    try:
        seq_start = _u32(data, 8)
        out = {"rate": _u32(data, 52), "packets": _u32(data, 56), "ticks": 0, "start": None}
        if 0 < seq_start and seq_start + 6 <= len(data):
            n_atc = data[seq_start + 5]
            p = seq_start + 6
            for _ in range(n_atc):
                if p + 6 > len(data):
                    break
                n_stc = data[p + 4]
                p += 6
                for _ in range(n_stc):
                    if p + 14 > len(data):
                        break
                    start, end = _u32(data, p + 6), _u32(data, p + 10)
                    if out["start"] is None:
                        out["start"] = start
                    if end > start:
                        out["ticks"] += end - start
                    p += 14
        return out
    except (struct.error, IndexError):
        return None


def _same_playlist(a: dict, b: dict) -> bool:
    """Shodné playlisty podle libbluray (_pl_cmp – filtr duplicitních titulů)."""
    return a["cmp"] == b["cmp"]


def _too_many_repeats(pl: dict, limit: int = 2) -> bool:
    """Stejný úsek (klip + začátek + konec) víc než dvakrát = smyčka menu – libbluray takový playlist vynechá."""
    seen = {}
    for it in pl["items"]:
        k = (it["raw"], it["in"], it["out"])
        seen[k] = seen.get(k, 0) + 1
        if seen[k] > limit:
            return True
    return False


def hb_title_numbering(entries):
    """entries = [(název souboru, rozebraný playlist nebo None)] v pořadí souborů ve složce.
    Vrátí (tituly, vynechané): tituly seřazené jako v HandBrake (číslo titulu = pořadí od 1), vynechané s důvodem."""
    kept, dropped, first = [], [], {}
    for name, pl in entries:
        if not name or name.startswith("."):
            continue
        if pl is None:
            dropped.append({"mpls": name, "reason": "unreadable"})
            continue
        dup = first.get(pl["cmp"])
        if dup is not None:
            dropped.append({"mpls": name, "reason": "duplicate", "of": dup})
            continue
        if _too_many_repeats(pl):
            dropped.append({"mpls": name, "reason": "repeats"})
            continue
        first[pl["cmp"]] = pl["name"]
        kept.append(pl)
    kept.sort(key=lambda x: x["num"])
    return kept, dropped


def _clip_size(clip: str, sizes: dict, clpi: dict, t_in: int, t_out: int) -> int:
    sz = int(sizes.get(clip) or 0)
    info = clpi.get(clip) or {}
    if not sz and info.get("packets"):
        sz = int(info["packets"]) * 192
    tot = int(info.get("ticks") or 0)
    if sz and tot > 0 and 0 <= t_in < t_out:
        part = min(1.0, (t_out - t_in) / tot)
        return int(sz * part)
    return sz


def hb_audio_item(pl: dict, sizes: dict = None, clpi: dict = None) -> int:
    """Úsek, ze kterého HandBrake (bd.c) bere zvuk a titulky titulu: u víc než dvou úseků ten, se kterým má stejný
    zvuk (PID a kodek) nejvíc úseků, u dvou ten s víc pakety (odhad z popisu klipu; bez popisu 0 jako libbluray),
    jinak první."""
    items = pl.get("items") or []
    if len(items) > 2:
        uniq = {}
        for it in items:
            pc = it["stn"]["audio_pc"]
            uniq[pc] = uniq.get(pc, 0) + 1
        sets = {pc: frozenset(pc) for pc in uniq}
        score = {}
        for pc in uniq:
            score[pc] = sum(c for pc2, c in uniq.items()
                            if pc and len(pc) == len(pc2) and sets[pc] <= sets[pc2])
        best, idx = 0, 0
        for i, it in enumerate(items):
            s = score[it["stn"]["audio_pc"]]
            if s > best:
                best, idx = s, i
        return idx
    if len(items) == 2:
        def spn(info, t):                    # číslo paketu v čase t – odhad z počtu paketů a délky klipu
            tot, start = int(info.get("ticks") or 0), info.get("start")
            if tot <= 0 or start is None:
                return 0
            return int(int(info.get("packets") or 0) * min(1.0, max(0.0, (t - start) / tot)))

        def pkts(i, it):                     # libbluray: první úsek a plynulé napojení (5, 6) od začátku klipu
            info = (clpi or {}).get(it["clip"])
            if not info:
                return 0
            first = 0 if i == 0 or it["cc"] in (5, 6) else spn(info, it["in"])
            return max(0, spn(info, it["out"]) - first)
        return 1 if pkts(0, items[0]) < pkts(1, items[1]) else 0
    return 0


# Název kodeku v logu HandBrake (bd.c add_audio): kodeky „secondary“ (0xA1, 0xA2) HandBrake označí „Unknown FFmpeg“
HB_AUDIO_NAMES = {"mp1": "MPEG1", "mp2": "MPEG2", "lpcm": "BD LPCM", "ac3": "AC3", "dts": "DTS", "truehd": "TrueHD",
                  "eac3": "E-AC3", "dtshd_hra": "DTS-HD HRA", "dtshd_ma": "DTS-HD MA"}


def hb_audio_tracks(audio: list) -> list:
    """Zvukové stopy titulu v číslování HandBrake: u TrueHD a DTS-HD MA / HRA nejdřív jádro (AC-3 / DTS), pak plná
    stopa (2 položky), ostatní 1 položka; kodek, který HandBrake nezná, vynechá.
    → [{"lang", "codec" (jak ho pojmenuje HandBrake), "pid", "coding", "secondary"}]"""
    out = []
    for a in audio or []:
        c = a.get("codec", "")
        if c not in AUDIO_CODING.values():
            continue
        base = {"lang": a.get("lang", "und"), "pid": a.get("pid", 0), "coding": a.get("coding", 0),
                "secondary": bool(a.get("secondary"))}
        if c == "truehd":
            out += [dict(base, codec="AC3"), dict(base, codec="TrueHD")]
        elif c in ("dtshd_ma", "dtshd_hra"):
            out += [dict(base, codec="DTS"), dict(base, codec=HB_AUDIO_NAMES[c])]
        elif a.get("coding") in (0xA1, 0xA2):
            out.append(dict(base, codec="Unknown FFmpeg"))
        else:
            out.append(dict(base, codec=HB_AUDIO_NAMES.get(c, c)))
    return out


PREMUX_SHORT_CLIP_S = 3.0        # = worker_core.PREMUX_SHORT_CLIP_S
_PM_FAMILY = {0x81: "ac3", 0x83: "ac3", 0x84: "ac3", 0xA1: "ac3", 0x82: "dts", 0x85: "dts", 0x86: "dts", 0xA2: "dts"}
_PM_SOUND = {12: 6}, {12: 5, 14: 4}      # kanály „stereo i vícekanálový“ a dvojí vzorkování – o rozdílu nic jistého neříkají


def premux_kind(items: list) -> str:
    """Jak jde titul složit do jednoho souboru (Smart Pre-Mux) podle tabulek stop v playlistu (2.19.0-dev.1): "" = klipy na sebe
    navazují, "film" = klipu před filmem chybí zvuk (worker ho vezme jen z klipů, které ho mají), "no" = delší klip má jiný obraz
    nebo zvuk v jiném formátu a spojit nejde. Stejné pravidlo jako worker_core.premux_clips_rule, shodu hlídá test t97."""
    clips = [((it["out"] - it["in"]) / float(TICKS_PER_SEC),
              {s["pid"]: (s["coding"], VIDEO_HEIGHT.get(s.get("format", ""), 0)) for s in it["stn"]["video"]},
              {s["pid"]: (_PM_FAMILY.get(s["coding"], s["coding"]), *(m.get(v, v) for m, v in zip(_PM_SOUND, s["key"][5:7]))) for s in it["stn"]["audio"]}) for it in items[:61]]
    if not 2 <= len(clips) <= 60 or not all(c[1] for c in clips):
        return ""
    main = max(range(len(clips)), key=lambda i: clips[i][0])
    _, video, audio = clips[main]
    pic = [any(v.get(p) != f for p, f in video.items()) for _, v, _ in clips]
    snd = [any(a.get(p) != f for p, f in audio.items()) for _, _, a in clips]
    if not any((x or y) and (dur > PREMUX_SHORT_CLIP_S or not a) for (dur, _, a), x, y in zip(clips, pic, snd)):
        return ""
    has = [set() for _ in clips]
    for pid, f in audio.items():
        for rng in (range(main, -1, -1), range(main, len(clips))):
            for i in rng:
                if clips[i][2].get(pid) != f:
                    break
                has[i].add(pid)
    lost = any(dur > PREMUX_SHORT_CLIP_S and set(a) - h and (set(a) & set(audio) - h or set(audio) - h) for (dur, _, a), h in zip(clips, has))
    if any(pic) or lost:
        return "no" if any((x or y) and dur > PREMUX_SHORT_CLIP_S for (dur, _, _), x, y in zip(clips, pic, snd)) else ""
    return "film" if any(set(audio) - has[i] for i in range(main)) else ""


def _title_view(pl: dict, hb_index: int, sizes: dict, clpi: dict) -> dict:
    """Údaje titulu pro tabulku a detail: obraz z prvního úseku, zvuk a titulky z úseku, který vybere HandBrake
    (hlavní i vedlejší zvuk, titulky PGS včetně titulků pro obraz v obraze – jako v seznamu stop HandBrake)."""
    items = pl.get("items") or []
    stn0 = pl.get("stn") or {}
    vids = stn0.get("video") or []
    v = vids[0] if vids else {}
    hdr = v.get("hdr", "")
    if stn0.get("dv") or any(x.get("hdr") == "dv" for x in (stn0.get("video2") or [])):
        hdr = "dv"
    elif hdr == "hdr10" and v.get("hdr10plus"):
        hdr = "hdr10plus"
    ai = hb_audio_item(pl, sizes, clpi)
    stn_a = items[ai]["stn"] if items else stn0
    audio = [{"lang": a.get("lang", "und"), "codec": a.get("codec", ""), "ch": a.get("ch", ""), "rate": a.get("rate", 0),
              "pid": a.get("pid", 0), "coding": a.get("coding", 0)} for a in (stn_a.get("audio") or [])[:32]]
    audio += [{"lang": a.get("lang", "und"), "codec": a.get("codec", ""), "ch": a.get("ch", ""), "rate": a.get("rate", 0),
               "pid": a.get("pid", 0), "coding": a.get("coding", 0), "secondary": True} for a in (stn_a.get("audio2") or [])[:32]]
    subs = [{"lang": s.get("lang", "und"), "codec": s.get("codec", ""), "pid": s.get("pid", 0)}
            for s in (stn_a.get("pg") or []) + (stn_a.get("pip_pg") or []) if s.get("coding") == 0x90][:64]
    size = sum(_clip_size(it["clip"], sizes, clpi, it["in"], it["out"]) for it in items)
    # velikost klipů proti jejich popisu: ještě se kopíruje, nebo se nestáhl celý (2.20.0-dev.7, source_check.py)
    clips = [(int(sizes.get(c) or 0), int((clpi.get(c) or {}).get("packets") or 0) * 192) for c in {it["clip"] for it in items}]
    cut = any(w - h > source_check.MIN_MISS for h, w in clips)
    pm = premux_kind(items)
    return {
        **({"premux": pm} if pm else {}),
        **({"cut": {"have": sum(min(h, w) for h, w in clips if w), "want": sum(w for _, w in clips)}} if cut else {}),
        "hb": hb_index,
        "mpls": pl["name"],
        "num": pl["num"],
        "ticks": pl["ticks"],
        "duration": pl["duration"],
        "chapters": pl["chapters"],
        "items": len(items),
        "angles": max((it.get("angles", 1) for it in items), default=1),
        "segments": [[it["clip"], it["in"], it["out"]] for it in items[:400]],
        "size": size,
        "video": dict({"codec": v.get("codec", ""), "format": v.get("format", ""), "height": VIDEO_HEIGHT.get(v.get("format", ""), 0),
                       "fps": v.get("fps", 0.0), "hdr": hdr},
                      # Dolby Vision s HDR10+ (2.16.0-dev.10): štítek „DV · HDR10+“; jinak beze změny tvaru údajů
                      **({"hdr10plus": True} if hdr == "dv" and v.get("hdr10plus") else {})),
        "audio": audio,
        "subs": subs,
    }


def bd_structure(mpls_files, clpi_files: dict, stream_sizes: dict, index_bdmv: bytes = b"", meta_xml: dict = None,
                 backup_reader=None) -> dict:
    """Sestaví strukturu disku z obsahu malých souborů (stejné pro složku i ISO).
    mpls_files = [(název, bajty)] v pořadí složky; clpi_files = {klip: bajty}; stream_sizes = {klip: velikost .m2ts};
    backup_reader(názvy) → {název: bajty} ze složky BDMV/BACKUP/PLAYLIST – libbluray playlist, který nepřečte,
    zkusí znovu ze zálohy."""
    cache = {}
    entries = [(n, parse_mpls(d, n, cache)) for n, d in mpls_files[:MAX_PLAYLISTS]]
    failed = [n for n, pl in entries if pl is None and n and not n.startswith(".")]
    if failed and backup_reader is not None:
        try:
            backup = backup_reader(failed) or {}
        except Exception:
            backup = {}
        if backup:
            fixed = []
            for n, pl in entries:
                if pl is None and backup.get(n):
                    pl = parse_mpls(backup[n], n, cache)
                    if pl is not None:
                        pl["backup"] = True
                fixed.append((n, pl))
            entries = fixed
    clpi = {}
    for clip, d in (clpi_files or {}).items():
        info = parse_clpi(d)
        if info:
            clpi[clip] = info
    kept, dropped = hb_title_numbering(entries)
    titles = [_title_view(pl, i + 1, stream_sizes, clpi) for i, pl in enumerate(kept)]
    for t, pl in zip(titles, kept):
        if pl.get("backup"):
            t["backup"] = True
    version = index_bdmv[4:8].decode("ascii", "replace") if index_bdmv[:4] == b"INDX" else ""
    uhd = version == "0300" or any(t["video"]["format"] == "2160p" for t in titles)
    return {
        "disc": "bd",
        "uhd": uhd,
        "index_version": version,
        "disc_name": disc_name_from_meta(meta_xml or {}),
        "playlists_total": len(mpls_files),
        "titles": titles,
        "filtered": dropped[:500],
        "stream_bytes": int(sum(int(v or 0) for v in (stream_sizes or {}).values())),
        "numbering": "emulated",
    }


_META_NAME_RE = re.compile(r"<di:name>\s*(.*?)\s*</di:name>", re.S | re.I)


def disc_name_from_meta(meta_xml: dict) -> str:
    """Název disku z BDMV/META/DL/bdmt_<jazyk>.xml (přednost angličtina, pak čeština, pak cokoli)."""
    if not meta_xml:
        return ""
    order = sorted(meta_xml, key=lambda n: (0 if "eng" in n.lower() else 1 if "ces" in n.lower() or "cze" in n.lower() else 2, n))
    for n in order:
        try:
            txt = meta_xml[n][:65536].decode("utf-8", "replace")
        except Exception:
            continue
        m = _META_NAME_RE.search(txt)
        if m:
            name = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", m.group(1))).strip()
            if name:
                return name[:200]
    return ""


def _find_ci(folder: str, name: str) -> str:
    """Soubor nebo složka bez ohledu na velikost písmen (disky píší BDMV / bdmv, .MPLS / .mpls různě)."""
    try:
        for e in os.scandir(folder):
            if e.name.lower() == name.lower():
                return e.path
    except OSError:
        pass
    return ""


def bd_root_of(path: str) -> str:
    """Kořen disku Blu-ray (složka, ve které je BDMV s index.bdmv): zadaná složka nebo sama složka BDMV. Jinak ""."""
    if not path or not os.path.isdir(path):
        return ""
    if os.path.basename(os.path.normpath(path)).upper() == "BDMV" and _find_ci(path, "index.bdmv"):
        return os.path.dirname(os.path.normpath(path))
    bdmv = _find_ci(path, "BDMV")
    if bdmv and os.path.isdir(bdmv) and _find_ci(bdmv, "index.bdmv"):
        return path
    return ""


def dvd_root_of(path: str) -> str:
    """Kořen DVD (složka s VIDEO_TS/VIDEO_TS.IFO) nebo sama složka VIDEO_TS. Jinak ""."""
    if not path or not os.path.isdir(path):
        return ""
    if os.path.basename(os.path.normpath(path)).upper() == "VIDEO_TS" and _find_ci(path, "VIDEO_TS.IFO"):
        return os.path.dirname(os.path.normpath(path))
    vts = _find_ci(path, "VIDEO_TS")
    if vts and os.path.isdir(vts) and _find_ci(vts, "VIDEO_TS.IFO"):
        return path
    return ""


def _read_small(path: str) -> bytes:
    try:
        if os.path.getsize(path) > MAX_SMALL_FILE:
            return b""
        with open(path, "rb") as f:
            return f.read()
    except OSError:
        return b""


def _sorted_dir(folder: str):
    """Položky složky v pořadí, jak je vrací systém souborů (stejně jako readdir v libbluray)."""
    try:
        return [e for e in os.scandir(folder)]
    except OSError:
        return []


def bd_folder_fingerprint(root: str) -> str:
    """Otisk složky Blu-ray pro mezipaměť: názvy, velikosti a časy změny playlistů, klipů a souborů .m2ts (jen stat)."""
    bdmv = _find_ci(root, "BDMV")
    parts = []
    for sub in ("PLAYLIST", "CLIPINF", "STREAM"):
        d = _find_ci(bdmv, sub) if bdmv else ""
        for e in sorted(_sorted_dir(d) if d else [], key=lambda x: x.name):
            try:
                st = e.stat(follow_symlinks=False)
                parts.append(f"{sub}/{e.name}:{st.st_size}:{int(st.st_mtime)}")
            except OSError:
                continue
    idx = _find_ci(bdmv, "index.bdmv") if bdmv else ""
    if idx:
        try:
            st = os.stat(idx)
            parts.append(f"index:{st.st_size}:{int(st.st_mtime)}")
        except OSError:
            pass
    return "\n".join(parts)


def _within(root_real: str, p: str) -> bool:
    """Leží cesta (po rozbalení odkazů) uvnitř složky disku? S10 (2.16.0-dev.16, AUD-3.12b)."""
    try:
        rp = os.path.realpath(p)
        return os.path.commonpath([root_real, rp]) == root_real
    except (OSError, ValueError):
        return False


def read_bd_folder(root: str) -> dict:
    """Struktura složky Blu-ray (root = složka, ve které je BDMV). S10 (2.16.0-dev.16, AUD-3.12b): složky a soubory
    disku se čtou jen uvnitř složky disku – odkaz (symlink) složky BDMV / PLAYLIST / META ven ze zdroje se nečte."""
    root_real = os.path.realpath(root)

    def fci(folder, name):
        p = _find_ci(folder, name) if folder else ""
        return p if p and _within(root_real, p) else ""
    bdmv = fci(root, "BDMV")
    if not bdmv:
        raise FileNotFoundError("BDMV")
    pl_dir, ci_dir, st_dir = fci(bdmv, "PLAYLIST"), fci(bdmv, "CLIPINF"), fci(bdmv, "STREAM")
    mpls_files = []
    for e in _sorted_dir(pl_dir) if pl_dir else []:
        if e.name.startswith(".") or not e.is_file(follow_symlinks=False):
            continue
        mpls_files.append((e.name, _read_small(e.path)))
        if len(mpls_files) >= MAX_PLAYLISTS:
            break
    clpi_files = {}
    for e in _sorted_dir(ci_dir) if ci_dir else []:
        if e.name.lower().endswith(".clpi") and e.is_file(follow_symlinks=False):
            clpi_files[e.name[:5]] = _read_small(e.path)
    try:
        sizes = {n[:5]: s for n, s in source_check.disc_sizes(st_dir, (".M2TS",)).items()} if st_dir else {}
    except OSError:
        sizes = {}
    meta = {}
    meta_dir = fci(bdmv, "META")
    dl = fci(meta_dir, "DL") if meta_dir else ""
    for e in _sorted_dir(dl) if dl else []:
        if e.name.lower().endswith(".xml") and e.is_file(follow_symlinks=False):
            meta[e.name] = _read_small(e.path)
    idx = fci(bdmv, "index.bdmv")

    def backup(names):
        bk = fci(bdmv, "BACKUP")
        bk_pl = fci(bk, "PLAYLIST") if bk else ""
        out = {}
        for n in names if bk_pl else []:
            f = fci(bk_pl, n)
            if f and os.path.isfile(f) and not os.path.islink(f):
                out[n] = _read_small(f)
        return out
    return bd_structure(mpls_files, clpi_files, sizes, _read_small(idx) if idx else b"", meta, backup)


# ------------------------------------------------------------------------------ ISO (Blu-ray i DVD) přes 7-Zip
def _run(cmd, timeout, proc_cb=None):
    """Spustí nástroj ve vlastní skupině procesů (zastavení a vypršení času ukončí i potomky – nástroje ze sady
    jsou zabalené staticx a vlastní program běží jako potomek spouštěče)."""
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL, start_new_session=True)
    if proc_cb:
        proc_cb(p)
    try:
        out, err = p.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except OSError:
            p.kill()
        p.communicate()
        raise
    finally:
        if proc_cb:
            proc_cb(None)
    return p.returncode, out, err


def list_iso(iso: str, sz_bin: str, timeout: float = 90, proc_cb=None) -> list:
    """Obsah obrazu ISO (cesta, velikost, je složka) v pořadí, jak ho vypíše 7-Zip."""
    rc, out, err = _run([sz_bin, "l", "-slt", "-ba", "-sccUTF-8", iso], timeout, proc_cb)
    items, cur = [], {}
    for line in out.decode("utf-8", "replace").splitlines():
        line = line.strip()
        if not line:
            if cur.get("path"):
                items.append(cur)
            cur = {}
            continue
        k, _, v = line.partition(" = ")
        if k == "Path":
            if cur.get("path"):
                items.append(cur)
            cur = {"path": v.replace("\\", "/").strip("/"), "size": 0, "dir": False}
        elif k == "Size" and cur:
            try:
                cur["size"] = int(v or 0)
            except ValueError:
                pass
        elif k == "Folder" and cur:
            cur["dir"] = v.strip() == "+"
        elif k == "Attributes" and cur and v.strip().startswith("D"):
            cur["dir"] = True
    if cur.get("path"):
        items.append(cur)
    if rc != 0 and not items:
        raise RuntimeError((err or b"").decode("utf-8", "replace").strip()[-300:] or f"7-Zip rc={rc}")
    return items


def iso_disc_kind(listing: list) -> str:
    paths = {it["path"].upper() for it in listing}
    if "BDMV/INDEX.BDMV" in paths:
        return "bd"
    if "VIDEO_TS/VIDEO_TS.IFO" in paths:
        return "dvd"
    return ""


def read_bd_iso(iso: str, sz_bin: str, tmp_dir: str, listing: list = None, timeout: float = 180, proc_cb=None,
                unpacked: bool = False) -> dict:
    """Struktura Blu-ray v ISO: 7-Zip vybere jen malé soubory (playlisty, popisy klipů, index, název disku)
    do dočasné složky v /data (zdroj se nemění); velikosti klipů jsou ze seznamu obsahu.
    unpacked (2.17.0-dev.8): malé soubory už v tmp_dir jsou (iso_local.py – obraz, který 7-Zip neotevře)."""
    def extract(paths):
        return (0, b"", b"") if unpacked else _run([sz_bin, "x", "-y", "-bd", "-sccUTF-8", f"-o{tmp_dir}", iso, "--"] + paths, timeout, proc_cb)
    listing = listing if listing is not None else list_iso(iso, sz_bin, proc_cb=proc_cb)
    want, mpls_order, sizes = [], [], {}
    for it in listing:
        up = it["path"].upper()
        if it.get("dir"):
            continue
        # S10 (2.16.0-dev.16, AUD-3.12b): jen běžné cesty uvnitř obrazu – „..“, absolutní cesta ani zpětné lomítko ne
        # (rozbalené soubory se čtou z dočasné složky a nesmí z ní vyjít)
        parts_ = it["path"].split("/")
        if it["path"].startswith("/") or "\\" in it["path"] or any(x in ("", ".", "..") for x in parts_):
            continue
        if up.startswith("BDMV/PLAYLIST/") and up.count("/") == 2:
            if it.get("size", 0) > MAX_SMALL_FILE:      # S10: obří „playlist“ se nevybaluje
                continue
            mpls_order.append(it["path"])
        elif (up.startswith("BDMV/CLIPINF/") and up.endswith(".CLPI")) or up == "BDMV/INDEX.BDMV" or \
                (up.startswith("BDMV/META/DL/") and up.endswith(".XML")):
            if it.get("size", 0) <= MAX_SMALL_FILE:
                want.append(it["path"])
        elif up.startswith("BDMV/STREAM/") and up.endswith(".M2TS"):
            sizes[os.path.basename(it["path"])[:5]] = int(it.get("size") or 0)
    mpls_order = mpls_order[:MAX_PLAYLISTS]
    # index, popisy klipů a názvy disku napřed, pak playlisty – ořez počtu dřív mohl vynechat index a CLIPINF
    want = want[:6000 - len(mpls_order)] + mpls_order
    os.makedirs(tmp_dir, exist_ok=True)
    tmp_real = os.path.realpath(tmp_dir)
    big = {it["path"]: int(it.get("size") or 0) for it in listing}

    def whole(paths):
        """Vybalilo se všechno a celé? Obraz z některých programů končí jinak, než 7-Zip čeká („Headers Error“, kód 2),
        soubory z něj ale vybalí správně – přehrávače ani HandBrake to nepoznají (2.19.0-dev.4)."""
        fp = [(os.path.join(tmp_dir, *p.split("/")), big.get(p, -1)) for p in paths]
        return all(os.path.isfile(f) and os.path.getsize(f) == n for f, n in fp)
    if want:
        rc, out, err = extract(want)
        text = (err or b"").decode("utf-8", "replace").strip()
        if rc not in (0, 1) and not (rc == 2 and "Unexpected end" not in text and whole(want)):      # useknutý obraz (nedokončené stahování) je chyba
            raise RuntimeError(text[-300:] or f"7-Zip rc={rc}")

    def rd(rel):
        p = os.path.join(tmp_dir, *rel.split("/"))
        # jen obyčejný soubor uvnitř dočasné složky (ne odkaz vybalený z obrazu)
        if os.path.islink(p) or not os.path.isfile(p) or not _within(tmp_real, p):
            return b""
        return _read_small(p)

    mpls_files = [(os.path.basename(p), rd(p)) for p in mpls_order]
    clpi = {}
    meta = {}
    idx = b""
    for p in want:
        up = p.upper()
        if up.endswith(".CLPI"):
            clpi[os.path.basename(p)[:5]] = rd(p)
        elif up.endswith(".XML"):
            meta[os.path.basename(p)] = rd(p)
        elif up == "BDMV/INDEX.BDMV":
            idx = rd(p)
    backups = {}
    for it in listing:
        up = it["path"].upper()
        if not it.get("dir") and up.startswith("BDMV/BACKUP/PLAYLIST/") and up.count("/") == 3 and \
                ".." not in it["path"].split("/") and int(it.get("size") or 0) <= MAX_SMALL_FILE:
            backups.setdefault(os.path.basename(it["path"]), it["path"])

    def backup(names):
        paths = [backups[n] for n in names if n in backups][:2000]
        if not paths:
            return {}
        rc, out, err = extract(paths)
        return {os.path.basename(p): rd(p) for p in paths} if rc in (0, 1) or whole(paths) else {}
    return bd_structure(mpls_files, clpi, sizes, idx, meta, backup)


def find_7z(own_tool: str = "") -> str:
    return own_tool or shutil.which("7zz") or shutil.which("7z") or ""
