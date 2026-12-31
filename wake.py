# ==============================================================================
# HB CLUSTER MANAGER - PROBUZENÍ POČÍTAČE PŘES SÍŤ (wake.py, 2.19.0)
# ==============================================================================
"""Tlačítko Probudit (2.19.0-dev.4): pošle do sítě magický paket (Wake-on-LAN) pro počítač workeru, který spí nebo je vypnutý.

Adresy síťových karet hlásí worker sám. Kontejner vidí jen síť Dockeru, takže u Linux workeru je Manager zjistí z tabulky sousedů
(/proc/net/arp – jen když sám běží v síti počítače, network_mode: host). Zůstávají v worker_info i po restartu, web je nedostane.
Paket posílá Manager do všech svých sítí a po dobu buzení i každý připojený worker (klíč "wake" v odpovědi Manageru) – Manager
v síti Dockeru by se k ostatním počítačům nedostal."""
import ipaddress
import re
import socket
import threading
import time

import manager_core as mc

WAIT_SLEEP_S, WAIT_OFF_S = 150.0, 420.0            # jak dlouho čekat, než se worker ozve: uspaný počítač / vypnutý (start systému)
SEND_AT_S = (0, 2, 5, 10, 20, 35, 60, 90, 120, 180, 240)
RELAY_S = 120.0                                    # jak dlouho posílají paket i ostatní workery
FAIL_SHOW_S = 12 * 3600                            # jak dlouho karta workeru ukazuje, že se počítač neprobudil
CAN_WAKE = ("sleep", "shutdown", "")               # u ukončeného programu nebo odhlášeného uživatele počítač běží, buzení nepomůže
ARP_FILE, ARP_EVERY_S = "/proc/net/arp", 600.0

_lock = threading.Lock()
_waking = {}                                       # worker → {"ts", "macs", "why"}
_failed = {}                                       # worker → {"ts", "why"}
_arp_at = {}                                       # worker → kdy se naposledy hledal v tabulce sousedů


def packet(mac: str) -> bytes:
    return b"\xff" * 6 + bytes.fromhex(mac.replace(":", "")) * 16


def targets() -> list:
    """Kam paket poslat: do sítě každého rozhraní zvlášť (255.255.255.255 by odešlo jen jedním z nich)."""
    out = ["255.255.255.255"]
    try:
        import psutil
        st = psutil.net_if_stats() or {}
        for nic, addrs in (psutil.net_if_addrs() or {}).items():
            if nic in st and not st[nic].isup:
                continue
            for a in addrs:
                if a.family == socket.AF_INET and a.address and a.netmask and not a.address.startswith(("127.", "169.254.")):
                    net = ipaddress.ip_interface(f"{a.address}/{a.netmask}").network
                    if net.prefixlen < 31:
                        out.append(str(net.broadcast_address))
    except Exception as e:
        mc.logger.debug(f"wake: interfaces: {e}")
    return list(dict.fromkeys(out))


def send(macs) -> int:
    n, data = 0, [packet(m) for m in macs]
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        for ip in targets():
            for d in data:
                try:
                    s.sendto(d, (ip, 9))
                    n += 1
                except OSError:
                    pass
    return n


def note_ip(w: str, ip: str):
    """Worker, který adresu své karty nehlásí (kontejner): zkusit ji najít podle IP v tabulce sousedů Manageru."""
    now = time.time()
    if not ip or mc.worker_macs.get(w) or now - _arp_at.get(w, 0) < ARP_EVERY_S:
        return
    _arp_at[w] = now
    try:
        with open(ARP_FILE, encoding="ascii", errors="replace") as f:
            for row in f.read().splitlines()[1:]:
                c = row.split()
                # druhá číslice 2/6/a/e = adresa přidělená programem (kontejner na stejném počítači), ne síťová karta
                if len(c) >= 6 and c[0] == ip and int(c[2], 16) & 2 and re.match(r"[0-9a-f][048c]:", c[3].lower()):
                    macs = mc.clean_macs([c[3]])
                    if macs:
                        mc.worker_macs[w] = macs
                    return
    except (OSError, ValueError):
        pass


def start(w: str) -> str:
    """Začne budit počítač workeru. Vrátí "" nebo proč to nejde (online, no_mac)."""
    now, seen = time.time(), mc.worker_seen_ts(w)
    if seen and now - seen <= 45:
        return "online"
    macs, why = list(mc.worker_macs.get(w) or ()), mc.worker_left_info(w).get("reason") or ""
    if not macs:
        return "no_mac"
    with _lock:
        if w in _waking:
            return ""
        _failed.pop(w, None)
        _waking[w] = {"ts": now, "macs": macs, "why": why}
    mc.append_manager_log(mc.T("wake_log_start", w))
    threading.Thread(target=_run, args=(w, macs, why, now), name="hb-wake", daemon=True).start()
    return ""


def _run(w: str, macs: list, why: str, t0: float):
    todo, end, ok = [t0 + x for x in SEND_AT_S], t0 + (WAIT_SLEEP_S if why == "sleep" else WAIT_OFF_S), False
    try:
        while time.time() < end and w in _waking:
            if todo and time.time() >= todo[0]:
                todo.pop(0)
                send(macs)
            if mc.worker_seen_ts(w) > t0:
                ok = True
                break
            time.sleep(0.5)
    except Exception as e:
        mc.logger.error(f"wake {w}: {e}")
    with _lock:
        gone = _waking.pop(w, None) is None        # worker se mezitím smazal
        if not ok and not gone:
            _failed[w] = {"ts": time.time(), "why": why}
    if not gone:
        mc.append_manager_log(mc.T("wake_log_ok", w, max(1, round(time.time() - t0))) if ok else mc.T("wake_log_fail", w))


def relay(w: str) -> list:
    """Adresy, na které má paket poslat i worker w (v odpovědi na jeho hlášení)."""
    now = time.time()
    return [m for x, r in list(_waking.items()) if x != w and now - r["ts"] < RELAY_S for m in r["macs"]]


def forget(w: str):
    with _lock:
        _waking.pop(w, None)
        _failed.pop(w, None)
    _arp_at.pop(w, None)


def view(w: str, online: bool, left: dict) -> dict:
    """Pro kartu workeru: can = jde probudit, on = od kdy se budí, fail = kdy se neprobudil, off = počítač byl vypnutý (ne uspaný)."""
    if online:
        _failed.pop(w, None)
        return {}
    why, run, bad = (left or {}).get("reason") or "", _waking.get(w), _failed.get(w)
    out = {"can": bool(mc.worker_macs.get(w)) and why in CAN_WAKE}
    if run:
        out["on"] = round(run["ts"])
    elif bad and time.time() - bad["ts"] < FAIL_SHOW_S:
        out.update(fail=round(bad["ts"]), off=bad["why"] == "shutdown")
    return out
