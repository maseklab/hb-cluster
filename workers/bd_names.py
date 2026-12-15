# ==============================================================================
# HB CLUSTER - BLU-RAY S NÁZVY SOUBORŮ VELKÝMI PÍSMENY (workers/bd_names.py, 2.16.0-dev.4)
# ==============================================================================
"""Blu-ray ve složce, jehož soubory nemají názvy, které čeká libbluray (např. „00800.MPLS“ místo „00800.mpls“).

libbluray (v HandBrake) vypíše tituly podle obsahu složky PLAYLIST, ale každý playlist pak otevírá znovu jako
„%05u.mpls“ – na Linuxu (rozlišuje velikost písmen) takový soubor nenajde a HandBrake spadne (chyba v qsort, rc −11).
Na Windows nevadí (velikost písmen nerozhoduje).

Zdroj se nikdy nemění (Inputs jsou jen pro čtení, často seedované torrenty): pro HandBrake se ve složce úlohy / skenu
vytvoří „zrcadlo“ disku – skutečné složky se správnými názvy a v nich symbolické odkazy na původní soubory. HandBrake
čte zrcadlo, data zůstanou na místě. Používá Manager (sken Nových úloh, údaje o disku) i Linux worker (odhad velikosti,
ověření playlistu, převod)."""

import hashlib
import os
import threading

# Složky disku, které libbluray hledá velkými písmeny (bd-*.c: „BDMV“, „PLAYLIST“, „CLIPINF“, „STREAM“ …)
_UPPER_DIRS = {"bdmv", "playlist", "clipinf", "stream", "backup", "auxdata", "meta", "bdjo", "jar", "ssif",
               "certificate", "dl", "track"}
# Přípony, které libbluray otevírá malými písmeny
_LOWER_EXTS = {".mpls", ".clpi", ".m2ts", ".ssif", ".bdmv", ".bdjo", ".jar", ".xml", ".otf", ".bdm"}
# Soubory s pevným názvem (index.bdmv, MovieObject.bdmv, sound.bdmv)
_FIXED = {"index.bdmv": "index.bdmv", "movieobject.bdmv": "MovieObject.bdmv", "sound.bdmv": "sound.bdmv",
          "id.bdmv": "id.bdmv", "app.discroot.crt": "app.discroot.crt", "bu.discroot.crt": "bu.discroot.crt"}
MAX_ENTRIES = 50000          # pojistka (disk má jednotky tisíc souborů)
MIRROR_DIRNAME = "bd_names"


def canonical_name(name: str, is_dir: bool) -> str:
    """Název, pod kterým libbluray soubor nebo složku hledá."""
    low = name.lower()
    if is_dir:
        return name.upper() if low in _UPPER_DIRS else name
    if low in _FIXED:
        return _FIXED[low]
    stem, ext = os.path.splitext(name)
    if ext.lower() in _LOWER_EXTS:
        return stem + ext.lower()
    return name


def _bdmv_dir(root: str) -> str:
    try:
        for e in os.scandir(root):
            if e.name.lower() == "bdmv" and e.is_dir():
                return e.path
    except OSError:
        pass
    return ""


def disc_root(path: str) -> str:
    """Kořen disku Blu-ray (složka s BDMV) pro zadanou cestu (kořen, sama složka BDMV nebo index.bdmv), jinak ""."""
    if not path or os.name == "nt":
        return ""
    p = os.path.normpath(path)
    if os.path.isfile(p):
        if os.path.basename(p).lower() != "index.bdmv":
            return ""
        p = os.path.dirname(p)
    if not os.path.isdir(p):
        return ""
    if os.path.basename(p).lower() == "bdmv":
        p = os.path.dirname(p)
    return p if _bdmv_dir(p) else ""


def needs_mirror(path: str) -> bool:
    """True = disk má soubor nebo složku s jiným názvem, než čeká libbluray (jen mimo Windows)."""
    root = disc_root(path)
    if not root:
        return False
    n = 0
    for dirpath, dirnames, filenames in os.walk(_bdmv_dir(root)):
        for d in dirnames:
            if canonical_name(d, True) != d:
                return True
        for f in filenames:
            n += 1
            if n > MAX_ENTRIES:
                return False
            if canonical_name(f, False) != f:
                return True
    bd = _bdmv_dir(root)
    return os.path.basename(bd) != "BDMV"


def _build(src_dir: str, dst_dir: str, budget: list):
    os.makedirs(dst_dir, exist_ok=True)
    with os.scandir(src_dir) as it:
        for e in it:
            budget[0] -= 1
            if budget[0] < 0:
                raise OSError("too many entries")
            # S10 (2.16.0-dev.16, AUD-2.5f): odkaz na složku se nesleduje (zacyklený odkaz by procházel donekonečna) –
            # do zrcadla jde jako odkaz
            is_dir = e.is_dir(follow_symlinks=False)
            target = os.path.join(dst_dir, canonical_name(e.name, is_dir))
            if os.path.lexists(target):           # dva soubory lišící se jen velikostí písmen – první vyhrává
                continue
            if is_dir:
                _build(e.path, target, budget)
            else:
                os.symlink(os.path.abspath(e.path), target)


_mirror_lock = threading.Lock()       # víc skenů stejného disku najednou (2.16.0-dev.19) – zrcadlo staví jen jeden


def mirror_for(path: str, work_dir: str) -> str:
    """Zrcadlo disku se správnými názvy ve work_dir (odkazy na původní soubory); vrátí cestu ke kořeni zrcadla
    (stejné jméno jako původní složka disku – HandBrake z něj bere název titulu). Existující zrcadlo se použije znovu."""
    with _mirror_lock:
        return _mirror_for(path, work_dir)


def _mirror_for(path: str, work_dir: str) -> str:
    root = disc_root(path)
    if not root:
        return path
    key = hashlib.sha1(os.path.abspath(root).encode("utf-8", "replace")).hexdigest()[:12]
    base = os.path.join(work_dir, MIRROR_DIRNAME, key)
    out = os.path.join(base, os.path.basename(root.rstrip("/")) or "disc")
    done = os.path.join(base, ".ok")
    if os.path.isfile(done) and os.path.isdir(out) and not _changed_since(root, os.path.getmtime(done)):
        return out
    tmp = base + ".part"
    _rmtree_links(tmp)
    os.makedirs(tmp, exist_ok=True)
    tmp_out = os.path.join(tmp, os.path.basename(out))
    os.makedirs(tmp_out, exist_ok=True)
    budget = [MAX_ENTRIES]
    try:
        with os.scandir(root) as it:
            for e in it:
                is_dir = e.is_dir(follow_symlinks=False)
                name = canonical_name(e.name, is_dir) if e.name.lower() in ("bdmv", "certificate") else e.name
                target = os.path.join(tmp_out, name)
                if os.path.lexists(target):
                    continue
                if is_dir and e.name.lower() in ("bdmv", "certificate"):
                    _build(e.path, target, budget)
                else:
                    os.symlink(os.path.abspath(e.path), target)
    except Exception:
        _rmtree_links(tmp)        # S10 (AUD-2.5f): nedokončené zrcadlo (.part) nezůstane v Temp (jen odkazy – zdroj se nemaže)
        raise
    _rmtree_links(base)
    os.replace(tmp, base)
    with open(done, "w") as f:
        f.write(os.path.abspath(root))
    return out


def _changed_since(root: str, ts: float) -> bool:
    """Změnil se obsah disku po vytvoření zrcadla (nový nebo přejmenovaný soubor ve složkách BDMV)? Jen stat složek."""
    try:
        bd = _bdmv_dir(root)
        dirs = [root, bd] + [e.path for e in os.scandir(bd) if e.is_dir()]
        return any(os.stat(d).st_mtime > ts for d in dirs)
    except OSError:
        return True


def _rmtree_links(p: str):
    """Smaže zrcadlo: jen odkazy a prázdné složky (cíle odkazů – zdroj – se nikdy nemažou)."""
    if not os.path.lexists(p):
        return
    if os.path.islink(p) or os.path.isfile(p):
        try:
            os.remove(p)
        except OSError:
            pass
        return
    for dirpath, dirnames, filenames in os.walk(p, topdown=False):
        for f in filenames:
            fp = os.path.join(dirpath, f)
            try:
                os.remove(fp)                     # odkaz nebo pomocný soubor .ok (os.walk do odkazů nevstupuje)
            except OSError:
                pass
        for d in dirnames:
            dp = os.path.join(dirpath, d)
            try:
                if os.path.islink(dp):
                    os.remove(dp)
                else:
                    os.rmdir(dp)
            except OSError:
                pass
    try:
        os.rmdir(p)
    except OSError:
        pass


def remove_mirror(work_dir: str):
    _rmtree_links(os.path.join(work_dir, MIRROR_DIRNAME))


def hb_view(path: str, work_dir: str) -> str:
    """Cesta, kterou dostane HandBrake: u Blu-ray složky s nesprávnými názvy zrcadlo, jinak beze změny.
    Při jakékoli chybě vrátí původní cestu (HandBrake pak hlásí chybu jako dřív)."""
    try:
        if not work_dir or not needs_mirror(path):
            return path
        return mirror_for(path, work_dir)
    except Exception:
        return path
