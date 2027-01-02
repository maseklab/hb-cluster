# ==============================================================================
# HB CLUSTER – JE ZDROJ CELÝ? (source_check.py, 2.20.0-dev.7)
# ==============================================================================
"""Nedokončené stahování nebo kopírování pozná z toho, co si o své velikosti nese sám zdroj – bez čtení filmu:
- MKV / WebM: velikost Segmentu v hlavičce, MP4 / M4V / MOV: velikosti částí (box),
- obraz ISO: velikost svazku (ISO 9660) nebo konec oddílu (UDF, Blu-ray),
- složka Blu-ray: popis každého klipu (CLIPINF) říká, kolik má mít paketů po 192 bajtech (disc_structure.bd_structure),
- složka DVD: VTS_xx_0.IFO říká, kolik sektorů má celá sada titulů,
- soubor s konečnou velikostí hned od začátku (kopie z Průzkumníku Windows, torrent): na konci jsou zatím samé nuly.
HandBrake takový zdroj převede bez chyby jen po místo, kde soubor končí (worker to řekne až po převodu – štítek „Kratší o …“).

Úloha s neúplným zdrojem ve frontě počká; zdroje ověřuje vlákno na pozadí (manager_core.source_watch_loop), přidělování jen čte
výsledek. Samostatně: python3 source_check.py <složka> vypíše neúplné zdroje."""
import os
import struct
import threading
import time

wake = threading.Event()        # nové úlohy ve frontě: ověřit hned
MIN_MISS = 1024 ** 2            # menší rozdíl nevadí (výplň na konci, údaj zaokrouhlený programem)
GROW_S = 600                    # zapisovalo se do něj v posledních 10 minutách = ještě se kopíruje
TAIL = 65536                    # tolik nul na konci souboru s filmem nebývá
SECTOR = 2048
VIDEO = (".mkv", ".webm", ".mp4", ".m4v", ".mov")


# ------------------------------------------------------------------------------ kolik bajtů má soubor mít (0 = neví se)
def _vint(b: bytes, at: int, keep: bool = False) -> tuple:
    """Číslo proměnné délky (EBML) → (hodnota, délka); hodnota None = neznámá velikost."""
    if at >= len(b) or not b[at]:
        return None, 0
    n = 9 - b[at].bit_length()
    if at + n > len(b):
        return None, 0
    v = b[at] if keep else b[at] & (0xFF >> n)
    for x in b[at + 1:at + n]:
        v = v << 8 | x
    return (None if not keep and v == (1 << 7 * n) - 1 else v), n


def _mkv_want(f) -> int:
    b, at = f.read(65536), 0
    if b[:4] != b"\x1a\x45\xdf\xa3":
        return 0
    while at < len(b) - 12:                              # hlavička EBML, výplň (Void), Segment
        el, n = _vint(b, at, True)
        size, m = _vint(b, at + n) if n else (None, 0)
        if not n or not m:
            return 0
        at += n + m
        if el == 0x18538067:
            return at + size if size else 0              # nedopsaná hlavička (živý záznam) velikost nemá
        if size is None:
            return 0
        at += size
    return 0


def _mp4_want(f, have: int) -> int:
    at = parts = 0
    for _ in range(10000):
        f.seek(at)
        h = f.read(16)
        if len(h) < 8:
            return at if at > have else 0
        size, kind = struct.unpack(">I4s", h[:8])
        if not kind.strip(b"\0").isalnum() and kind[:1] != b"\xa9" and at:
            return 0                                     # za poslední částí je něco jiného (výplň, značky)
        if size == 1 and len(h) == 16:
            size = struct.unpack(">Q", h[8:])[0]
        if size == 0:
            return 0                                     # část až do konce souboru
        if size < 8:
            return 0
        parts += kind == b"moof"
        if parts > 50:
            return 0                                     # film po kouscích (DASH): prošly by se jich tisíce a konec se z nich stejně nepozná
        at += size
        if at > have:
            return at
        if at == have:
            return -1 if kind in (b"free", b"skip") else 0   # -1: výplň na konci smí být prázdná
    return 0


def _iso_want(f, have: int) -> int:
    if have < 257 * SECTOR:
        return 257 * SECTOR + MIN_MISS                   # teprve začátek obrazu, popis svazku ještě chybí
    f.seek(16 * SECTOR)
    b = f.read(SECTOR)
    if len(b) == SECTOR and b[1:6] == b"CD001" and b[0] == 1:
        blocks, size = struct.unpack("<I", b[80:84])[0], struct.unpack("<H", b[128:130])[0]
        if blocks and size in (512, 1024, 2048):
            return blocks * size
    f.seek(256 * SECTOR)                                 # UDF (Blu-ray): kotva → popis svazku → oddíl
    b = f.read(SECTOR)
    if len(b) < SECTOR or struct.unpack("<H", b[:2])[0] != 2:
        return 0
    n, at = struct.unpack("<II", b[16:24])
    want = 0
    for i in range(min(64, n // SECTOR)):
        f.seek((at + i) * SECTOR)
        b = f.read(SECTOR)
        tag = struct.unpack("<H", b[:2])[0] if len(b) == SECTOR else 8
        if tag == 5:
            start, count = struct.unpack("<II", b[188:196])
            want = max(want, (start + count) * SECTOR)
        if tag == 8:                                     # konec seznamu
            break
    if want > have:                                      # obraz oříznutý o volné místo má na konci druhou kotvu
        for at in (have // SECTOR - 1, have // SECTOR - 257):
            if at > 256:                                 # na 256 je první kotva, ta nic neříká
                f.seek(at * SECTOR)
                if f.read(2) == b"\x02\0":
                    return 0
    return want


def _void_end(path: str, have: int) -> bool:
    """Končí soubor MKV výplní (prvek Void)? Nuly na konci jsou pak v pořádku – zbudou, když mkvpropedit něco odstraní."""
    with open(path, "rb") as f:
        end, left = have, 64 << 20
        while end > 0 and left > 0:
            n = min(1 << 20, end)
            f.seek(end - n)
            k = len(f.read(n).rstrip(b"\0"))
            if k:                                        # poslední nenulový bajt patří hlavičce výplně: 0xEC a délka (ta může nulami končit)
                at = max(0, end - n + k - 9)
                f.seek(at)
                h = f.read(24)
                return any(h[i] == 0xEC and m and v is not None and at + i + 1 + m + v == have for i in range(9) for v, m in (_vint(h, i + 1),) if i < len(h))
            end, left = end - n, left - n
    return False


def _hollow(path: str, size: int) -> bool:
    """Místo pro celý soubor je zabrané, ale konec ještě není zapsaný (samé nuly)."""
    if size < 4 * TAIL:
        return False
    with open(path, "rb") as f:
        f.seek(size - TAIL)
        return not f.read(TAIL).strip(b"\0")


def _fresh(st) -> bool:
    """Obraz disku a soubor VOB smí mít na konci prázdné místo – rozhoduje, jestli se do něj právě zapisuje."""
    return time.time() - st.st_mtime < GROW_S


def _written(st) -> int:
    """Kolik bajtů takového souboru už na disku je; 0 = úložiště to neřekne."""
    n = getattr(st, "st_blocks", 0) * 512
    return n if n < st.st_size - MIN_MISS else 0


def file_missing(path: str) -> dict:
    """{"have", "want"} v bajtech, když soubor nebo obraz ISO není celý (have 0 = neví se, kolik ho je); {} = je celý, nebo to nejde poznat."""
    ext = os.path.splitext(path)[1].lower()
    try:
        st = os.stat(path)
        have = st.st_size
        with open(path, "rb") as f:
            want = _mkv_want(f) if ext in (".mkv", ".webm") else _mp4_want(f, have) if ext in VIDEO else _iso_want(f, have) if ext == ".iso" else 0
        if want - have > MIN_MISS:
            return {"have": have, "want": want}
        if want >= 0 and (ext != ".iso" or _fresh(st)) and _hollow(path, have) and not (ext in (".mkv", ".webm") and _void_end(path, have)):
            return {"have": _written(st), "want": have}
    except (OSError, struct.error, ValueError):
        pass
    return {}


def disc_sizes(folder: str, exts: tuple) -> dict:
    """{jméno souboru velkými písmeny: velikost} ve složce disku; u naposledy zapisovaných, které nemají konec, jen kolik jich už je."""
    st = {e.name.upper(): (e.stat(follow_symlinks=False), e.path) for e in os.scandir(folder) if e.name.upper().endswith(exts) and e.is_file(follow_symlinks=False)}
    size = {n: x.st_size for n, (x, _) in st.items()}
    last = sorted(st, key=lambda n: -st[n][0].st_mtime)[:8] + sorted(st, key=lambda n: -size[n])[:4]                   # kopíruje se postupně, stačí poslední; torrent píše všude, tam rozhodují největší
    for n in dict.fromkeys(last):
        if (n.endswith(".M2TS") or n.endswith(".VOB") and _fresh(st[n][0])) and _hollow(st[n][1], size[n]):
            size[n] = _written(st[n][0])
    return size


def dvd_missing(vts_dir: str) -> dict:
    """Složka VIDEO_TS: chybí některé sadě titulů kus (nebo celý soubor VOB)?"""
    have = want = sets = 0
    short = False
    try:
        size = disc_sizes(vts_dir, (".VOB", ".IFO", ".BUP"))
        for e in os.scandir(vts_dir):
            n = e.name.upper()
            if not (n.startswith("VTS_") and n.endswith("_0.IFO") and e.is_file(follow_symlinks=False)):
                continue
            with open(e.path, "rb") as f:
                b = f.read(16)
            if b[:12] != b"DVDVIDEO-VTS" or len(b) < 16:
                continue
            h, w = sum(s for x, s in size.items() if x.startswith(n[:7])), (struct.unpack(">I", b[12:16])[0] + 1) * SECTOR
            sets += 1
            if w < 9 * 1024 ** 3:
                have, want, short = have + min(h, w), want + w, short or w - h > MIN_MISS
        top = find(vts_dir, "VIDEO_TS.IFO")                 # kolik sad má disk: další se teprve zkopírují
        if top and time.time() - touched(vts_dir) < GROW_S:
            with open(top, "rb") as f:
                b = f.read(64)
            if b[:12] == b"DVDVIDEO-VMG" and len(b) == 64 and struct.unpack(">H", b[62:64])[0] > sets:
                return {"have": 0, "want": max(want, 1)}
    except (OSError, struct.error):
        return {}
    return {"have": have, "want": want} if short else {}


def find(folder: str, name: str) -> str:
    return next((e.path for e in os.scandir(folder) if e.name.upper() == name), "")


def bd_missing(root: str, clips=None) -> dict:
    """Složka Blu-ray: velikost klipů proti jejich popisu; clips = jen tyhle klipy („00800“), None = všechny. Klip, který chybí celý, se počítá."""
    have = want = 0
    short = False
    try:
        bd = find(root, "BDMV") or root
        st = find(bd, "STREAM")                             # složka s filmem se kopíruje jako poslední, ještě tu být nemusí
        size = {n[:5]: s for n, s in disc_sizes(st, (".M2TS",)).items()} if st else {}
        info = find(bd, "CLIPINF")
        if not info:                                        # popisy klipů na disku jsou vždycky; kopírují se před filmem
            empty = not size and os.path.basename(bd).upper() == "BDMV"                      # složka disku bez jediného klipu není celá nikdy
            return {"have": 0, "want": MIN_MISS + 1} if empty or st and time.time() - touched(root) < GROW_S else {}
        for e in os.scandir(info):
            c = e.name[:5]
            if not e.name.upper().endswith(".CLPI") or clips is not None and c not in clips:
                continue
            with open(e.path, "rb") as f:
                w = clip_bytes(f.read(60))
            h = size.get(c.upper(), 0)
            if w:
                have, want, short = have + min(h, w), want + w, short or w - h > MIN_MISS
    except (OSError, struct.error):
        return {}
    return {"have": have, "want": want} if short else {}


def clip_bytes(clpi: bytes) -> int:
    """Velikost klipu .m2ts podle jeho popisu (počet paketů po 192 bajtech; na discích sedí na bajt)."""
    return struct.unpack(">I", clpi[56:60])[0] * 192 if len(clpi or b"") >= 60 and clpi[:4] == b"HDMV" else 0


def _parts(path: str) -> str:
    """Složka s filmem na disku (STREAM / VIDEO_TS), nebo prázdno."""
    if os.path.basename(path).upper() == "VIDEO_TS":
        return path
    bd = find(path, "BDMV") or (path if os.path.basename(path).upper() == "BDMV" else "")
    return find(bd, "STREAM") if bd else find(path, "VIDEO_TS")


def missing(path: str, clips=None) -> dict:
    """Zdroj úlohy (soubor, ISO, složka disku) na Manageru."""
    try:
        if not os.path.isdir(path):
            return file_missing(path)
        d = _parts(path)
        return dvd_missing(d) if d and os.path.basename(d).upper() == "VIDEO_TS" else bd_missing(path, clips)
    except OSError:
        return {}


def touched(path: str) -> float:
    """Kdy se do zdroje naposledy zapisovalo (složka disku: do kteréhokoli jejího filmu)."""
    try:
        d = _parts(path) if os.path.isdir(path) else ""
        t = max([e.stat(follow_symlinks=False).st_mtime for e in os.scandir(d)] or [0.0]) if d else os.path.getmtime(path)
        return t if t < time.time() + 3600 else 0.0      # čas z budoucnosti (špatné hodiny) nic neříká
    except OSError:
        return 0.0


def readable(path: str, root: str = "") -> bool:
    """Ví se o zdroji teď něco? Když neodpovídá NAS (chyba čtení, prázdná Inputs), neznamená to, že je celý. Zdroj, který ve složce root
    (Inputs) opravdu není, někdo smazal nebo přejmenoval – to je odpověď taky."""
    try:
        if os.path.isdir(path):
            return bool(os.listdir(_parts(path) or path))
        if os.path.isfile(path):
            with open(path, "rb") as f:
                return len(f.read(1)) == 1
        return bool(root and os.listdir(root))
    except OSError:
        return False


def look(path: str, clips=None, old: dict = None) -> dict:
    """missing() a k tomu grow = ještě se kopíruje, g = kdy se naposledy zapisovalo. old = minulý výsledek stejného zdroje; {} = je celý."""
    m = missing(path, clips)
    if not m:
        return {}
    now, old = time.time(), old or {}
    g = max(touched(path), float(old.get("g") or 0), now if old and m["have"] > int(old.get("have") or 0) else 0.0)
    return dict(m, g=int(g), grow=now - g < GROW_S)


# ------------------------------------------------------------------------------ samostatně: python3 source_check.py <složka>
if __name__ == "__main__":
    import sys
    n = bad = 0
    for top in sys.argv[1:]:
        for d, dirs, files in os.walk(top):
            up = {x.upper() for x in dirs}
            todo = [d] if up & {"BDMV", "VIDEO_TS"} else [os.path.join(d, x) for x in files if x.lower().endswith(VIDEO + (".iso",))]
            if up & {"BDMV", "VIDEO_TS"}:
                dirs[:] = []
            for p in todo:
                n += 1
                m = missing(p)
                if m:
                    bad += 1
                    print(f"{(m['want'] - m['have']) / 1024 ** 3:8.2f} GB chybí z {m['want'] / 1024 ** 3:.2f} GB   {p}", flush=True)
                    if "BDMV" in up:                     # které tituly to jsou (bonus nevadí)
                        import disc_structure
                        for t in disc_structure.read_bd_folder(p)["titles"]:
                            if t.get("cut"):
                                print(f"              {t['mpls']}  {t['duration'] / 60:.0f} min  chybí {(t['cut']['want'] - t['cut']['have']) / 1024 ** 3:.2f} GB")
    print(f"Zdrojů: {n}, neúplných: {bad}")
