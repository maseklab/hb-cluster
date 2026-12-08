# ==============================================================================
# HB CLUSTER MANAGER - STRUKTURA DISKŮ PRO PŘÍPRAVU ÚLOH (disc_structure.py, 2.16.0)
# ==============================================================================
"""Čtení struktury Blu-ray bez dekódování obrazu (záložka Nové úlohy, 2.16.0-dev.1).

Z playlistů (BDMV/PLAYLIST/*.mpls) a popisů klipů (BDMV/CLIPINF/*.clpi) zjistí délku, kapitoly, úseky (klip + začátek
a konec), stopy s jazyky a kodeky a velikost každého titulu. Čte složku Blu-ray i obraz ISO (malé soubory vybere 7-Zip).

Čísla titulů jsou stejná jako v HandBrake (a tedy v HandBrake GUI): HandBrake 1.11 bere seznam playlistů z libbluray
s filtrem TITLES_RELEVANT (bez duplicitních playlistů a bez playlistů, kde se stejný úsek opakuje víc než dvakrát),
seřadí ho podle čísla playlistu a tituly čísluje od 1 – nejkratší délka titulu číslování nemění (krátké tituly jen
vynechá ve výsledku skenu). Které ze dvou shodných playlistů libbluray ponechá, záleží na pořadí souborů ve složce,
proto se číslo vždy ověří skenem HandBrake (pole Playlist) – viz prep.py.

Modul jen čte: nic nezapisuje do zdroje. Formát podle veřejných popisů formátu BD-ROM (žádný převzatý kód).
"""

import os
import re
import signal
import struct
import shutil
import subprocess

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
    """Číslo playlistu z názvu souboru („00800.mpls“ → 800) – jako atoi() v libbluray; bez čísla −1."""
    m = re.match(r"\s*(\d+)", str(name or ""))
    return int(m.group(1)) if m else -1


def _u8(b, p):
    return b[p]


def _u16(b, p):
    return struct.unpack_from(">H", b, p)[0]


def _u32(b, p):
    return struct.unpack_from(">I", b, p)[0]


def _lang(raw: bytes) -> str:
    s = raw.decode("ascii", "replace").strip().lower()
    return s if re.match(r"^[a-z]{3}$", s) else "und"


def _parse_stream(b: bytes, p: int, end: int):
    """Jedna položka tabulky STN: stream_entry + stream_attributes. Vrátí (další pozice, údaje stopy)."""
    if p >= end:
        return end, None
    se_len = b[p]
    se = p + 1
    if se + se_len >= end:
        return end, None
    s_type = b[se] if se_len >= 1 else 0
    pid = 0
    if s_type == 1 and se_len >= 3:
        pid = _u16(b, se + 1)
    elif s_type in (2, 4) and se_len >= 5:
        pid = _u16(b, se + 3)
    elif s_type == 3 and se_len >= 4:
        pid = _u16(b, se + 2)
    sa = se + se_len
    sa_len = b[sa]
    a = sa + 1
    nxt = a + sa_len
    if nxt > end or sa_len < 1:
        return end, None
    coding = b[a]
    st = {"pid": pid, "coding": coding}
    if coding in VIDEO_CODING:
        st["kind"] = "video"
        st["codec"] = VIDEO_CODING[coding]
        if sa_len >= 2:
            st["format"] = VIDEO_FORMAT.get(b[a + 1] >> 4, "")
            st["fps"] = VIDEO_RATE.get(b[a + 1] & 0x0F, 0.0)
        if coding == 0x24 and sa_len >= 3:
            st["hdr"] = DYNAMIC_RANGE.get(b[a + 2] >> 4, "")
            st["color_space"] = b[a + 2] & 0x0F
            if sa_len >= 4:
                st["hdr10plus"] = bool(b[a + 3] & 0x40)
    elif coding in AUDIO_CODING:
        st["kind"] = "audio"
        st["codec"] = AUDIO_CODING[coding]
        if sa_len >= 5:
            st["ch"] = AUDIO_FORMAT.get(b[a + 1] >> 4, "")
            st["rate"] = AUDIO_RATE.get(b[a + 1] & 0x0F, 0)
            st["lang"] = _lang(b[a + 2:a + 5])
    elif coding in (0x90, 0x91):
        st["kind"] = "pg" if coding == 0x90 else "ig"
        st["codec"] = GRAPHICS_CODING[coding]
        if sa_len >= 4:
            st["lang"] = _lang(b[a + 1:a + 4])
    elif coding == 0x92:
        st["kind"] = "text"
        st["codec"] = "text"
        if sa_len >= 5:
            st["lang"] = _lang(b[a + 2:a + 5])
    else:
        st["kind"] = "other"
    return nxt, st


def _skip_refs(b: bytes, p: int, end: int) -> int:
    """Doplňková pole vedlejších stop: počet odkazů (1 B), rezerva (1 B), odkazy (po 1 B), zarovnání na sudý počet."""
    if p + 2 > end:
        return end
    n = b[p]
    p += 2 + n + (n % 2)
    return min(p, end)


def _parse_stn(b: bytes, p: int, end: int) -> dict:
    out = {"video": [], "audio": [], "pg": [], "ig": [], "audio2": [], "video2": []}
    if p + 16 > end:
        return out
    stn_len = _u16(b, p)
    stn_end = min(end, p + 2 + stn_len)
    n_v, n_a, n_pg, n_ig, n_a2, n_v2, n_pip = b[p + 4], b[p + 5], b[p + 6], b[p + 7], b[p + 8], b[p + 9], b[p + 10]
    q = p + 16
    for _ in range(n_v):
        q, st = _parse_stream(b, q, stn_end)
        if st:
            out["video"].append(st)
    for _ in range(n_a):
        q, st = _parse_stream(b, q, stn_end)
        if st:
            out["audio"].append(st)
    for i in range(n_pg + n_pip):                  # titulky PiP následují hned za běžnými
        q, st = _parse_stream(b, q, stn_end)
        if st and i < n_pg:
            out["pg"].append(st)
    for _ in range(n_ig):
        q, st = _parse_stream(b, q, stn_end)
        if st:
            out["ig"].append(st)
    for _ in range(n_a2):
        q, st = _parse_stream(b, q, stn_end)
        if st:
            out["audio2"].append(st)
        q = _skip_refs(b, q, stn_end)
    for _ in range(n_v2):
        q, st = _parse_stream(b, q, stn_end)
        if st:
            out["video2"].append(st)
        q = _skip_refs(b, q, stn_end)
        q = _skip_refs(b, q, stn_end)
    return out


def parse_mpls(data: bytes, name: str = "") -> dict:
    """Playlist Blu-ray: úseky (klip, začátek, konec v 45 kHz), značky kapitol, počet vedlejších cest a stopy z tabulky
    STN prvního úseku. Poškozený nebo cizí soubor → None (libbluray ho také vynechá)."""
    if not data or len(data) < 40 or data[:4] != b"MPLS":
        return None
    try:
        version = data[4:8].decode("ascii", "replace")
        pl_start, mark_start = _u32(data, 8), _u32(data, 12)
        if pl_start + 10 > len(data):
            return None
        n_items = _u16(data, pl_start + 6)
        n_sub = _u16(data, pl_start + 8)
        items = []
        stn = None
        p = pl_start + 10
        for _ in range(n_items):
            if p + 34 > len(data):
                return None
            ln = _u16(data, p)
            end = p + 2 + ln
            if ln < 32 or end > len(data):
                return None
            clip = data[p + 2:p + 7].decode("ascii", "replace")
            flags = _u16(data, p + 11)
            multi = bool((flags >> 4) & 1)
            it = {"clip": clip, "in": _u32(data, p + 14), "out": _u32(data, p + 18), "cc": flags & 0x0F, "angles": 1}
            q = p + 34
            if multi and q + 2 <= end:
                it["angles"] = max(1, data[q])
                q += 2 + (it["angles"] - 1) * 10
            if stn is None:
                stn = _parse_stn(data, q, end)
            items.append(it)
            p = end
        marks = []
        if 0 < mark_start and mark_start + 6 <= len(data):
            n_marks = _u16(data, mark_start + 4)
            m = mark_start + 6
            for _ in range(n_marks):
                if m + 14 > len(data):
                    break
                marks.append({"type": data[m + 1], "item": _u16(data, m + 2), "time": _u32(data, m + 4),
                              "pid": _u16(data, m + 8), "dur": _u32(data, m + 10)})
                m += 14
    except (struct.error, IndexError):
        return None
    ticks = sum(max(0, it["out"] - it["in"]) for it in items)
    return {
        "name": name, "num": playlist_number(name), "version": version, "items": items, "marks": marks, "subpaths": n_sub,
        "ticks": ticks, "duration": round(ticks / TICKS_PER_SEC, 3),
        "chapters": sum(1 for mk in marks if mk["type"] == 1),
        "stn": stn or {"video": [], "audio": [], "pg": [], "ig": [], "audio2": [], "video2": []},
    }


def parse_clpi(data: bytes) -> dict:
    """Popis klipu: počet paketů (velikost = 192 B na paket), datový tok a délka (z časů sekvencí STC)."""
    if not data or len(data) < 60 or data[:4] != b"HDMV":
        return None
    try:
        seq_start = _u32(data, 8)
        out = {"rate": _u32(data, 52), "packets": _u32(data, 56), "ticks": 0}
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
                    if end > start:
                        out["ticks"] += end - start
                    p += 14
        return out
    except (struct.error, IndexError):
        return None


def _same_playlist(a: dict, b: dict) -> bool:
    """Shodné playlisty podle libbluray (filtr duplicitních titulů): stejné úseky, stejné značky a stejný počet
    vedlejších cest."""
    if len(a["items"]) != len(b["items"]) or len(a["marks"]) != len(b["marks"]) or a["subpaths"] != b["subpaths"]:
        return False
    for x, y in zip(a["marks"], b["marks"]):
        if (x["type"], x["item"], x["time"], x["dur"]) != (y["type"], y["item"], y["time"], y["dur"]):
            return False
    for x, y in zip(a["items"], b["items"]):
        if (x["clip"], x["in"], x["out"]) != (y["clip"], y["in"], y["out"]):
            return False
    return True


def _too_many_repeats(pl: dict, limit: int = 2) -> bool:
    """Stejný úsek (klip + začátek + konec) víc než dvakrát = smyčka menu – libbluray takový playlist vynechá."""
    seen = {}
    for it in pl["items"]:
        k = (it["clip"], it["in"], it["out"])
        seen[k] = seen.get(k, 0) + 1
        if seen[k] > limit:
            return True
    return False


def hb_title_numbering(entries):
    """entries = [(název souboru, rozebraný playlist nebo None)] v pořadí souborů ve složce.
    Vrátí (tituly, vynechané): tituly seřazené jako v HandBrake (číslo titulu = pořadí od 1), vynechané s důvodem."""
    kept, dropped = [], []
    for name, pl in entries:
        if not name or name.startswith("."):
            continue
        if pl is None:
            dropped.append({"mpls": name, "reason": "unreadable"})
            continue
        dup = next((k for k in kept if _same_playlist(pl, k)), None)
        if dup is not None:
            dropped.append({"mpls": name, "reason": "duplicate", "of": dup["name"]})
            continue
        if _too_many_repeats(pl):
            dropped.append({"mpls": name, "reason": "repeats"})
            continue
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


def _title_view(pl: dict, hb_index: int, sizes: dict, clpi: dict) -> dict:
    """Údaje titulu pro tabulku a detail (kompaktní – stopy jen z prvního úseku, jako HandBrake)."""
    stn = pl.get("stn") or {}
    vids = stn.get("video") or []
    v = vids[0] if vids else {}
    hdr = v.get("hdr", "")
    if any(x.get("hdr") == "dv" for x in (stn.get("video2") or [])):
        hdr = "dv"
    elif hdr == "hdr10" and v.get("hdr10plus"):
        hdr = "hdr10plus"
    size = sum(_clip_size(it["clip"], sizes, clpi, it["in"], it["out"]) for it in pl["items"])
    return {
        "hb": hb_index,
        "mpls": pl["name"],
        "num": pl["num"],
        "duration": pl["duration"],
        "chapters": pl["chapters"],
        "items": len(pl["items"]),
        "angles": max((it.get("angles", 1) for it in pl["items"]), default=1),
        "segments": [[it["clip"], it["in"], it["out"]] for it in pl["items"][:400]],
        "size": size,
        "video": {"codec": v.get("codec", ""), "format": v.get("format", ""), "height": VIDEO_HEIGHT.get(v.get("format", ""), 0),
                  "fps": v.get("fps", 0.0), "hdr": hdr},
        "audio": [{"lang": a.get("lang", "und"), "codec": a.get("codec", ""), "ch": a.get("ch", ""), "rate": a.get("rate", 0)}
                  for a in (stn.get("audio") or [])[:32]],
        "subs": [{"lang": s.get("lang", "und"), "codec": s.get("codec", "")} for s in (stn.get("pg") or [])[:64]],
    }


def bd_structure(mpls_files, clpi_files: dict, stream_sizes: dict, index_bdmv: bytes = b"", meta_xml: dict = None) -> dict:
    """Sestaví strukturu disku z obsahu malých souborů (stejné pro složku i ISO).
    mpls_files = [(název, bajty)] v pořadí složky; clpi_files = {klip: bajty}; stream_sizes = {klip: velikost .m2ts}."""
    entries = [(n, parse_mpls(d, n)) for n, d in mpls_files[:MAX_PLAYLISTS]]
    clpi = {}
    for clip, d in (clpi_files or {}).items():
        info = parse_clpi(d)
        if info:
            clpi[clip] = info
    kept, dropped = hb_title_numbering(entries)
    titles = [_title_view(pl, i + 1, stream_sizes, clpi) for i, pl in enumerate(kept)]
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


def read_bd_folder(root: str) -> dict:
    """Struktura složky Blu-ray (root = složka, ve které je BDMV)."""
    bdmv = _find_ci(root, "BDMV")
    if not bdmv:
        raise FileNotFoundError("BDMV")
    pl_dir, ci_dir, st_dir = _find_ci(bdmv, "PLAYLIST"), _find_ci(bdmv, "CLIPINF"), _find_ci(bdmv, "STREAM")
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
    sizes = {}
    for e in _sorted_dir(st_dir) if st_dir else []:
        if e.name.lower().endswith((".m2ts", ".ssif")) and e.is_file(follow_symlinks=False):
            try:
                if e.name.lower().endswith(".m2ts"):
                    sizes[e.name[:5]] = e.stat(follow_symlinks=False).st_size
            except OSError:
                pass
    meta = {}
    meta_dir = _find_ci(bdmv, "META")
    dl = _find_ci(meta_dir, "DL") if meta_dir else ""
    for e in _sorted_dir(dl) if dl else []:
        if e.name.lower().endswith(".xml") and e.is_file(follow_symlinks=False):
            meta[e.name] = _read_small(e.path)
    idx = _find_ci(bdmv, "index.bdmv")
    return bd_structure(mpls_files, clpi_files, sizes, _read_small(idx) if idx else b"", meta)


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


def read_bd_iso(iso: str, sz_bin: str, tmp_dir: str, listing: list = None, timeout: float = 180, proc_cb=None) -> dict:
    """Struktura Blu-ray v ISO: 7-Zip vybere jen malé soubory (playlisty, popisy klipů, index, název disku)
    do dočasné složky v /data (zdroj se nemění); velikosti klipů jsou ze seznamu obsahu."""
    listing = listing if listing is not None else list_iso(iso, sz_bin, proc_cb=proc_cb)
    want, mpls_order, sizes = [], [], {}
    for it in listing:
        up = it["path"].upper()
        if it.get("dir"):
            continue
        if up.startswith("BDMV/PLAYLIST/") and up.count("/") == 2:
            want.append(it["path"])
            mpls_order.append(it["path"])
        elif (up.startswith("BDMV/CLIPINF/") and up.endswith(".CLPI")) or up == "BDMV/INDEX.BDMV" or \
                (up.startswith("BDMV/META/DL/") and up.endswith(".XML")):
            if it.get("size", 0) <= MAX_SMALL_FILE:
                want.append(it["path"])
        elif up.startswith("BDMV/STREAM/") and up.endswith(".M2TS"):
            sizes[os.path.basename(it["path"])[:5]] = int(it.get("size") or 0)
    mpls_order = mpls_order[:MAX_PLAYLISTS]
    os.makedirs(tmp_dir, exist_ok=True)
    if want:
        rc, out, err = _run([sz_bin, "x", "-y", "-bd", "-sccUTF-8", f"-o{tmp_dir}", iso, "--"] + want[:6000], timeout, proc_cb)
        if rc not in (0, 1):
            raise RuntimeError((err or b"").decode("utf-8", "replace").strip()[-300:] or f"7-Zip rc={rc}")

    def rd(rel):
        p = os.path.join(tmp_dir, *rel.split("/"))
        return _read_small(p) if os.path.isfile(p) else b""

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
    return bd_structure(mpls_files, clpi, sizes, idx, meta)


def find_7z(own_tool: str = "") -> str:
    return own_tool or shutil.which("7zz") or shutil.which("7z") or ""
