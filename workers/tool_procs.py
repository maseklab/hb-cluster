# ==============================================================================
# HB CLUSTER - NÁSTROJE ZABALENÉ PŘES STATICX NA LINUXU (workers/tool_procs.py, 2.18.0-dev.4)
# ==============================================================================
"""
HandBrakeCLI, mkvmerge a mkvpropedit ze sady nástrojů jsou zabalené přes staticx: spouštěč rozbalí program do
/tmp/staticx-XXXXXX (asi 75 MB), spustí ho jako svého potomka, počká na něj a složku smaže. Když SIGKILL dostane i spouštěč,
složka zůstane; když ho dostane jen spouštěč (subprocess.run po vypršení času), běží navíc program dál.

Proto se tvrdě ukončí jen vlastní program a spouštěč dostane chvíli na úklid. Pozastavený převod (SIGSTOP) tím neprojde
hůř – spouštěč se před úklidem rozběhne (SIGCONT). FFmpeg, FFprobe a 7-Zip zabalené nejsou a končí hned jako dřív.

Používá ho Manager i Linux worker. Na Windows se staticx nepoužívá a modul v balíčku není.
"""
import os
import re
import shutil
import signal
import subprocess
import threading
import time

BUNDLE_RE = re.compile(r"^staticx-[A-Za-z0-9]{6}$")
HB_TMP_RE = re.compile(r"^handbrake-[A-Za-z0-9]{6}$")
LAUNCHER_GRACE_S = 2.0        # jak dlouho smí spouštěč uklízet, než dostane SIGKILL taky (běžně 0,05–0,2 s)
BUNDLE_MIN_AGE_S = 60.0       # mladší složku úklid nechá – program se do ní právě může rozbalovat

_busy = set()                 # procesy, které právě ukončuje jiné vlákno (storno z Manageru a smyčka úlohy najednou)
_busy_lock = threading.Lock()
_active = set()               # nástroje spuštěné přes run() – při vypnutí se ukončí s úklidem
_closing = threading.Event()


def tmp_root() -> str:
    """Kam staticx rozbaluje: TMPDIR, jinak /tmp (stejné pravidlo má spouštěč)."""
    return os.path.realpath(os.environ.get("TMPDIR") or "/tmp")


def tree_pids(root_pid: int) -> list:
    """Proces a všichni jeho potomci, rodiče před potomky."""
    out, q = [], [int(root_pid or 0)]
    while q:
        pid = q.pop(0)
        if pid <= 0 or pid in out:
            continue
        out.append(pid)
        q.extend(_children(pid))
    return out


def _children(pid: int) -> list:
    kids = []
    try:
        for tid in os.listdir(f"/proc/{pid}/task"):
            try:
                with open(f"/proc/{pid}/task/{tid}/children", "r") as f:
                    kids += [int(x) for x in f.read().split()]
            except (OSError, ValueError):
                pass
    except OSError:
        pass
    return kids


def _exe(pid: int) -> str:
    try:
        return os.readlink(f"/proc/{pid}/exe")
    except OSError:
        return ""


def _argv0(pid: int) -> str:
    try:
        with open(f"/proc/{pid}/cmdline", "rb") as f:
            return os.fsdecode(f.read(4096).split(b"\0", 1)[0])
    except OSError:
        return ""


def _bundle_of(path: str, root: str) -> str:
    """Složka staticx, ve které soubor leží ("" = žádná)."""
    if not path.startswith(root.rstrip("/") + "/"):
        return ""
    top = path[len(root.rstrip("/")) + 1:].split("/", 1)[0]
    return os.path.join(root, top) if BUNDLE_RE.match(top) else ""


def _bundles_used_by(pid: int, root: str) -> set:
    """Složky, ze kterých proces běží nebo do kterých právě rozbaluje."""
    got = {_bundle_of(_exe(pid), root), _bundle_of(_argv0(pid), root)}    # spouštěč dává programu celou cestu jako argv[0]
    try:
        for fd in os.listdir(f"/proc/{pid}/fd"):
            try:
                got.add(_bundle_of(os.readlink(f"/proc/{pid}/fd/{fd}"), root))
            except OSError:
                pass
    except OSError:
        pass
    got.discard("")
    return got


def _signal(pids, sig):
    for pid in pids:
        try:
            os.kill(pid, sig)
        except OSError:
            pass


def _wait(proc, until: float) -> bool:
    try:
        proc.wait(timeout=max(0.0, until - time.monotonic()))
        return True
    except subprocess.TimeoutExpired:
        return False
    except Exception:
        return True


def _begin(proc, root: str) -> dict:
    """Zastaví strom, zjistí, kdo je spouštěč a kdo vlastní program, a program ukončí."""
    pids = tree_pids(proc.pid)
    _signal(pids, signal.SIGSTOP)             # spouštěč teď nemůže spustit program mezi zjištěním a ukončením
    pids = tree_pids(proc.pid)
    exe = {p: _exe(p) for p in pids}
    bundles, launchers = set(), []
    for p in pids:
        bundles |= _bundles_used_by(p, root)
        for c in _children(p):
            # potomek běží z rozbalené složky, nebo se právě rozdvojil a program teprve spustí
            if _bundle_of(exe.get(c) or _exe(c), root) or (exe.get(p) and exe.get(c) == exe[p]):
                launchers.append(p)
                break
    _signal([p for p in reversed(pids) if p not in launchers], signal.SIGKILL)
    _signal(launchers, signal.SIGCONT)
    return {"proc": proc, "pids": pids, "launchers": launchers, "bundles": bundles}


def kill_trees(procs, wait_s: float = 5.0):
    """Ukončí stromy procesů najednou se společným limitem a sklidí je (žádné zombie, žádné zbylé složky)."""
    if os.name == "nt":                       # Manager spuštěný při vývoji na Windows – nic zabaleného tam není
        for p in procs:
            if p is not None and p.poll() is None:
                p.kill()
        return
    root = tmp_root()
    mine, others = [], []
    with _busy_lock:
        for p in procs:
            if p is None or not getattr(p, "pid", None):
                continue
            if p.pid in _busy:
                others.append(p)
            elif p.poll() is None:
                _busy.add(p.pid)
                mine.append(p)
    t_end = time.monotonic() + max(0.5, wait_s)
    t_grace = time.monotonic() + min(LAUNCHER_GRACE_S, max(0.5, wait_s))
    try:
        jobs = [_begin(p, root) for p in mine]
        for j in jobs:
            if j["launchers"] and not _wait(j["proc"], t_grace):
                _signal(j["pids"], signal.SIGKILL)
        for j in jobs:
            _wait(j["proc"], t_end)
            for b in j["bundles"]:            # spouštěč ukončený při rozbalování nebo po limitu po sobě neuklidil
                if os.path.isdir(b) and not any(_exe(p) for p in j["pids"]):
                    shutil.rmtree(b, ignore_errors=True)
    finally:
        with _busy_lock:
            _busy.difference_update(p.pid for p in mine)
    for p in others:
        _wait(p, t_end)


def kill_tree(proc, wait_s: float = 5.0):
    kill_trees([proc], wait_s)


def run(cmd, timeout: float = None, input=None, capture_output: bool = False, writes: bool = False, **kw) -> subprocess.CompletedProcess:  # noqa: A002
    """Jako subprocess.run, ale po vypršení času skončí celý strom, ne jen spouštěč staticx. writes = nástroj zapisuje do
    hotového filmu: vypnutí programu (shut_down) ho nepřeruší."""
    if capture_output:
        kw["stdout"] = kw["stderr"] = subprocess.PIPE
    if input is not None:
        kw["stdin"] = subprocess.PIPE
    if _closing.is_set() and not writes:
        raise OSError("shutting down")
    p = subprocess.Popen(cmd, **kw)
    if not writes:
        _active.add(p)
        if _closing.is_set():                 # vypnutí začalo, zrovna když se nástroj spouštěl
            kill_tree(p, wait_s=2.0)
    try:
        out, err = p.communicate(input, timeout=timeout)
    except BaseException:
        kill_tree(p, wait_s=3.0)
        for f in (p.stdin, p.stdout, p.stderr):
            try:
                if f:
                    f.close()
            except Exception:
                pass
        raise
    finally:
        _active.discard(p)
    return subprocess.CompletedProcess(cmd, p.returncode, out, err)


def shut_down(wait_s: float = 2.5):
    """Vypnutí Manageru nebo workeru: krátké dotazy na nástroje (verze, nabídky, presety) skončí s úklidem a nové nezačnou."""
    _closing.set()
    kill_trees(list(_active), wait_s)


def _in_container() -> bool:
    return os.path.exists("/.dockerenv") or os.path.exists("/run/.containerenv") or bool(os.environ.get("KUBERNETES_SERVICE_HOST"))


def cleanup_bundles(min_age_s: float = BUNDLE_MIN_AGE_S) -> tuple:
    """Smaže z /tmp složky, které tu zůstaly po násilném konci nástroje (storno, výpadek proudu, starší verze) a žádný proces
    je nepoužívá: staticx-XXXXXX (rozbalený program, asi 75 MB) a handbrake-XXXXXX (dočasná složka HandBrake, většinou prázdná –
    HandBrake ji při ukončení zvenku nemaže; jen když žádný HandBrake neběží). → (počet, bajty)"""
    root = tmp_root()
    n = size = 0
    try:
        if os.name == "nt" or not os.path.isdir("/proc/self") or (_in_container() and os.path.ismount(root)):
            return 0, 0                       # složku připojenou zvenku můžou používat procesy, které odsud nejsou vidět
        uid, now, cand = os.getuid(), time.time(), []
        for e in os.scandir(root):
            if (BUNDLE_RE.match(e.name) or HB_TMP_RE.match(e.name)) and e.is_dir(follow_symlinks=False):
                st = e.stat(follow_symlinks=False)
                if st.st_uid == uid and now - st.st_mtime >= min_age_s:
                    cand.append(e.path)
        if not cand:
            return 0, 0
        used, hb_runs = set(), False
        for name in os.listdir("/proc"):
            if name.isdigit():
                used |= _bundles_used_by(int(name), root)
                hb_runs = hb_runs or any(os.path.basename(x).lower().startswith(("handbrake", "ghb")) for x in (_exe(int(name)), _argv0(int(name))))
        for d in cand:
            if d in used or (hb_runs and HB_TMP_RE.match(os.path.basename(d))):
                continue
            b = 0
            for dp, _dn, fns in os.walk(d):
                for fn in fns:
                    try:
                        b += os.lstat(os.path.join(dp, fn)).st_size
                    except OSError:
                        pass
            shutil.rmtree(d, ignore_errors=True)
            if not os.path.exists(d):
                n, size = n + 1, size + b
    except OSError:
        pass
    return n, size
