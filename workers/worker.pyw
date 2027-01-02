# ==============================================================================
# HB CLUSTER WORKER - WINDOWS GUI CLIENT (worker.pyw)
# ==============================================================================
# FEATURE MANIFEST (DO NOT REMOVE ANY OF THESE FEATURES IN FUTURE EDITS):
# 1. Immortal Bootstrap Guard (`ensure_worker_core_module`): Strips UTF-8 BOM (`utf-8-sig`)
#    and normalizes CRLF before `compile()` verification + fallback UDP discovery.
# 2. Verified OTA Auto-Update with rollback (`wc.stage_windows_update` + --selftest + update_worker.bat).
# 3. Dynamic 32-bit RGBA Win32 System Tray & Window Status Icon (`render_tray_status_icon`):
#    - Replaces generic Python icon with live color-coded status badge (Green + active job count,
#      Amber + Pause/Disk warning, Sky Blue + Checkmark when idle, Red + '!' when offline).
# 4. Window in the style of the Manager web (`WorkerWindow` + `UiKit`): tabs Jobs / Settings / Log, permanent worker
#    name badge, connection state, at most 3 banners, load of the computer at the bottom.
#    - Every colour comes from `WIN_THEMES` through `TH` (a colour theme of the Manager = one more palette here);
#      no colour is written anywhere else in the window code.
#    - Every size goes through `UiKit.px()` / `UiKit.font()` – the window must stay readable at 100-200 % scaling.
#    - The connection (address, name, folders) is saved with a button, every other option right away.
# 5. Direct Live Job Pause Button (`⏸/▶`) in GUI & System Tray + Automatic Temp Disk Guard:
#    - Freezes `HandBrakeCLI.exe` (`NtSuspendProcess`) directly from the Worker GUI, Manager UI,
#      or when `HB_Temp` drops below 3.5 GB, preventing `code 4` crashes at the end of 4K encodes.
# 6. Strict Multi-Thread ECO Affinity Enforcement + Laptop Wake-Lock & Instant Standby Reconnect
#    (`WM_POWERBROADCAST` + `PowerSetRequest` Display/System/AwayMode/Execution).
# 7. One card per job: output name, source and title, state and step (`WIN_JOB_PHASES`), encoder, speed and
#    remaining time; bars of CPU / RAM / graphics split into the whole computer (grey) and HB jobs (blue).
# 8. Real-Time Non-Blocking Pre-Mux Progress + Exact `.MPLS` Playlist Enforcement +
#    Output Stream Contract Audit Gate (`wc.verify_output_stream_contract`) + Tail Error Reporting.
# 9. Sign-off to the Manager (`report_leaving`) when the worker quits or Windows shuts down, signs out or goes to sleep:
#    the jobs return to the queue right away and no attempt is counted.
# ==============================================================================

import os
import sys
import math
import time
import zlib
import errno
import socket
import struct
import subprocess
import re
import json
import base64
import threading
import shutil
import traceback
import importlib
import importlib.util
import _tkinter
import tkinter as tk
import tkinter.font as tkfont
from tkinter import messagebox, filedialog
import collections
import itertools
import copy
import ctypes
from ctypes import wintypes
import winreg
import webbrowser
import datetime
import tempfile
import xml.etree.ElementTree as ET
from xml.sax.saxutils import escape as _xml_escape

_this_dir = os.path.dirname(os.path.abspath(__file__))
if _this_dir not in sys.path:
    sys.path.insert(0, _this_dir)
# O1: zkušební načtení nové verze před aktualizací (worker.pyw --selftest v app/ota_stage; nic nespouští)
SELFTEST = "--selftest" in sys.argv[1:]

try:
    import worker_core as wc
except Exception:
    wc = None

if os.name == "nt":
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass

def _load_app_version(fallback: str = "0.0.0") -> str:
    """Verze se čte jen ze souboru VERSION (app/VERSION). Bez něj 0.0.0 – Manager nabídne aktualizaci,
    která VERSION obnoví."""
    this_dir = os.path.dirname(os.path.abspath(__file__))
    candidates = [
        os.path.join(this_dir, "VERSION"),
        os.path.join(os.path.dirname(this_dir), "VERSION"),
        os.path.join(os.getcwd(), "VERSION"),
    ]
    for c in candidates:
        if os.path.isfile(c):
            try:
                with open(c, "r", encoding="utf-8") as f:
                    v = f.read().strip()
                    if v:
                        return v
            except Exception:
                pass
    return fallback


CURRENT_VERSION = _load_app_version()
VERSION = CURRENT_VERSION


class _GUID(ctypes.Structure):
    _fields_ = [("Data1", ctypes.c_ulong), ("Data2", ctypes.c_ushort), ("Data3", ctypes.c_ushort), ("Data4", ctypes.c_ubyte * 8)]


def _guid(s: str) -> "_GUID":
    import uuid as _uuid
    b = _uuid.UUID(s).bytes_le
    g = _GUID()
    ctypes.memmove(ctypes.byref(g), b, 16)
    return g


_GUID_SLEEP_SUBGROUP = "238c9fa8-0aad-41ed-83f4-97be242c8f20"
_GUID_ALLOW_RTC_WAKE = "bd3b718a-0680-4d9d-8ab2-e1d2b4ac806d"


def read_wake_timers_setting() -> str:
    """„Povolit časovače probuzení“ v aktivním plánu napájení (napájení ze sítě):
    enabled / disabled / important_only / unknown. Jen čtení, bez práv správce."""
    try:
        pp = ctypes.windll.powrprof
        k32 = ctypes.windll.kernel32
        pp.PowerGetActiveScheme.argtypes = [wintypes.HKEY, ctypes.POINTER(ctypes.POINTER(_GUID))]
        pp.PowerGetActiveScheme.restype = wintypes.DWORD
        pp.PowerReadACValueIndex.argtypes = [wintypes.HKEY, ctypes.POINTER(_GUID), ctypes.POINTER(_GUID), ctypes.POINTER(_GUID), ctypes.POINTER(wintypes.DWORD)]
        pp.PowerReadACValueIndex.restype = wintypes.DWORD
        k32.LocalFree.argtypes = [ctypes.c_void_p]
        k32.LocalFree.restype = ctypes.c_void_p
        scheme_ptr = ctypes.POINTER(_GUID)()
        if pp.PowerGetActiveScheme(None, ctypes.byref(scheme_ptr)) != 0 or not scheme_ptr:
            return "unknown"
        try:
            val = wintypes.DWORD(0)
            sub = _guid(_GUID_SLEEP_SUBGROUP)
            rtc = _guid(_GUID_ALLOW_RTC_WAKE)
            rc = pp.PowerReadACValueIndex(None, scheme_ptr, ctypes.byref(sub), ctypes.byref(rtc), ctypes.byref(val))
        finally:
            try:
                k32.LocalFree(scheme_ptr)
            except Exception:
                pass
        if rc != 0:
            return "unknown"
        return {0: "disabled", 1: "enabled", 2: "important_only"}.get(int(val.value), "unknown")
    except Exception:
        return "unknown"


def _resolve_and_persist_python_exe() -> tuple:
    base_dir = os.path.dirname(os.path.abspath(__file__))
    cfg_path = os.path.join(base_dir, "config.json")
    cfg_data = {}
    if os.path.isfile(cfg_path):
        try:
            with open(cfg_path, "r", encoding="utf-8-sig") as f:
                loaded = json.load(f)
                if isinstance(loaded, dict):
                    cfg_data = loaded
        except Exception:
            cfg_data = {}

    configured_py = str(cfg_data.get("python_path") or "").strip()
    if configured_py and "windowsapps" not in configured_py.lower() and os.path.isfile(configured_py):
        return configured_py, cfg_path, cfg_data

    cand = os.path.join(os.path.dirname(sys.executable), "python.exe")
    if not os.path.isfile(cand):
        cand = sys.executable

    if cand and "windowsapps" not in cand.lower() and os.path.isfile(cand):
        if configured_py != cand:
            try:
                cfg_data["python_path"] = cand
                with open(cfg_path, "w", encoding="utf-8") as f:
                    json.dump(cfg_data, f, indent=4, ensure_ascii=False)
            except Exception:
                pass
    return cand, cfg_path, cfg_data


def _extract_unc_host_from_paths(*paths) -> str:
    for raw_p in paths:
        p = str(raw_p or "").strip().replace("/", "\\")
        if p.startswith("\\\\"):
            pts = [x for x in p.lstrip("\\").split("\\") if x]
            if pts:
                return pts[0]
    return ""


def _resolve_launcher_target_and_workdir(base_dir: str) -> tuple:
    """What starts the worker (shortcut, restart): HBWorker.exe in the installation folder one level above app\\,
    without it app\\Start_Worker.bat (also the case of running straight from the repository: workers\\Start_Worker.bat)."""
    root_dir = os.path.dirname(base_dir)
    exe = os.path.join(root_dir, "HBWorker.exe")
    if os.path.isfile(exe):
        return exe, root_dir
    bat = os.path.join(base_dir, "Start_Worker.bat")
    if os.path.isfile(bat):
        return bat, base_dir
    return exe, root_dir


def _create_or_remove_windows_shortcuts(base_dir: str, desktop_enabled: bool = True, start_menu_enabled: bool = True):
    if os.name != "nt":
        return
    target_path, work_dir = _resolve_launcher_target_and_workdir(base_dir)
    if not os.path.isfile(target_path):
        return
    ico_loc = f"{target_path},0" if target_path.lower().endswith(".exe") and os.path.isfile(target_path) else os.path.join(base_dir, "hbw.ico")
    t_esc = target_path.replace("'", "''")
    w_esc = work_dir.replace("'", "''")
    i_esc = ico_loc.replace("'", "''")
    r_esc = os.path.normpath(work_dir).rstrip("\\").replace("'", "''")
    d_flag = "$true" if desktop_enabled else "$false"
    s_flag = "$true" if start_menu_enabled else "$false"
    ps_cmd = (
        "$WshShell = New-Object -ComObject WScript.Shell; "
        "$deskLnk = Join-Path ([Environment]::GetFolderPath('Desktop')) 'HB Worker.lnk'; "
        "$smDir = [Environment]::GetFolderPath('Programs'); "
        "$smLnk = Join-Path $smDir 'HB Worker.lnk'; "
        f"$root = '{r_esc}'; "
        "$mine = { param($l) $t = [string]$WshShell.CreateShortcut($l).TargetPath; "
        "  (-not $t) -or $t.ToLower().StartsWith($root.ToLower() + '\\') -or (-not (Test-Path -LiteralPath $t)) }; "
        f"if ({d_flag}) {{ "
        f"  $s1 = $WshShell.CreateShortcut($deskLnk); $s1.TargetPath = '{t_esc}'; $s1.WorkingDirectory = '{w_esc}'; "
        f"  $s1.Description = 'HandBrake Cluster Worker'; $s1.IconLocation = '{i_esc}'; $s1.Save() "
        "} else { if ((Test-Path $deskLnk) -and (& $mine $deskLnk)) { Remove-Item $deskLnk -Force -ErrorAction SilentlyContinue } }; "
        f"if ({s_flag}) {{ "
        f"  $s2 = $WshShell.CreateShortcut($smLnk); $s2.TargetPath = '{t_esc}'; $s2.WorkingDirectory = '{w_esc}'; "
        f"  $s2.Description = 'HandBrake Cluster Worker'; $s2.IconLocation = '{i_esc}'; $s2.Save() "
        "} else { if ((Test-Path $smLnk) -and (& $mine $smLnk)) { Remove-Item $smLnk -Force -ErrorAction SilentlyContinue } }"
    )
    try:
        subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps_cmd],
            creationflags=0x08000000, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15
        )
    except Exception:
        pass


AUTOSTART_TASK_NAME = "HBClusterWorker"


def _safe_autostart_mode(m) -> str:
    """DOČASNĚ VYPNUTO (2.12.3) – režim „před přihlášením“.
    Běžel jako naplánovaná úloha Windows typu S4U („spustit bez uložení hesla“). Známá chyba Windows (DPAPI + S4U,
    popsal Tavis Ormandy 2020; Microsoft ji opravoval, ale stále se projevuje) při existenci takové úlohy maže
    uživateli uložená hesla v LSASS / Správci přihlašovacích údajů: odhlášené aplikace a prohlížeče, ztracené heslo
    k NASu a nefunkční síťové disky. Potvrzeno u autora 30. 11. 2026 (po smazání úlohy S4U problém zmizel).
    Proto se každá hodnota „before_login“ (config, Manager, průvodce) převádí na „after_login“ a stávající
    instalace se jednou přepnou (_retire_before_login_mode, smaže úlohu S4U).
    Vrátit až s bezpečnou náhradou bez S4U (služba Windows, nebo úloha s uloženým heslem) – viz CHANGELOG 2.12.3.
    Kód úlohy (_create_before_login_task aj.) zůstává kvůli mazání starých úloh a pro budoucí náhradu."""
    m = str(m or "").strip().lower()
    if m == "before_login":
        return "after_login"
    return m if m in ("off", "after_login") else "off"


def _get_windows_session_id() -> int:
    if os.name != "nt":
        return 1
    try:
        sess_id = wintypes.DWORD(0)
        if ctypes.windll.kernel32.ProcessIdToSessionId(os.getpid(), ctypes.byref(sess_id)):
            return int(sess_id.value)
    except Exception:
        pass
    return 1


def _is_windows_pid_alive(pid: int) -> bool:
    if os.name != "nt" or not pid or int(pid) <= 0:
        return False
    try:
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k32.OpenProcess.restype = wintypes.HANDLE
        k32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        k32.GetExitCodeProcess.restype = wintypes.BOOL
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        hp = k32.OpenProcess(0x1000, False, int(pid))   # PROCESS_QUERY_LIMITED_INFORMATION
        if not hp:
            return False
        try:
            code = wintypes.DWORD(0)
            if k32.GetExitCodeProcess(hp, ctypes.byref(code)):
                return int(code.value) == 259   # STILL_ACTIVE
            return False
        finally:
            k32.CloseHandle(hp)
    except Exception:
        return False


def _is_windows_process_elevated() -> bool:
    if os.name != "nt":
        return False
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def _get_current_windows_user_sid() -> str:
    if os.name != "nt":
        return ""
    try:
        a32 = ctypes.WinDLL("advapi32", use_last_error=True)
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.GetCurrentProcess.restype = wintypes.HANDLE
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        k32.LocalFree.argtypes = [ctypes.c_void_p]
        a32.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
        a32.OpenProcessToken.restype = wintypes.BOOL
        a32.GetTokenInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
        a32.GetTokenInformation.restype = wintypes.BOOL
        a32.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.LPWSTR)]
        a32.ConvertSidToStringSidW.restype = wintypes.BOOL
        htok = wintypes.HANDLE()
        if not a32.OpenProcessToken(k32.GetCurrentProcess(), 0x0008, ctypes.byref(htok)):   # TOKEN_QUERY
            return ""
        try:
            sz = wintypes.DWORD(0)
            a32.GetTokenInformation(htok, 1, None, 0, ctypes.byref(sz))   # TokenUser = 1
            if not sz.value:
                return ""
            buf = ctypes.create_string_buffer(sz.value)
            if not a32.GetTokenInformation(htok, 1, buf, sz.value, ctypes.byref(sz)):
                return ""
            sid_ptr = ctypes.c_void_p.from_buffer(buf)
            sptr = wintypes.LPWSTR()
            if not a32.ConvertSidToStringSidW(sid_ptr, ctypes.byref(sptr)):
                return ""
            try:
                return str(sptr.value or "").strip()
            finally:
                k32.LocalFree(sptr)
        finally:
            k32.CloseHandle(htok)
    except Exception:
        return ""


def _get_current_windows_user_account() -> str:
    dom = str(os.environ.get("USERDOMAIN") or "").strip()
    usr = str(os.environ.get("USERNAME") or "").strip()
    if dom and usr:
        return f"{dom}\\{usr}"
    return usr


def _resolve_autostart_task_exec(base_dir: str, py_exe: str = "") -> tuple:
    """Vrací (command, arguments, work_dir) pro naplánovanou úlohu před přihlášením."""
    target_path, work_dir = _resolve_launcher_target_and_workdir(base_dir)
    if os.path.isfile(target_path) and target_path.lower().endswith(".exe"):
        return target_path, "--bg-boot", work_dir
    cand_py = str(py_exe or sys.executable or "").strip()
    if cand_py and os.path.isfile(cand_py):
        pyw_p = os.path.join(os.path.dirname(cand_py), "pythonw.exe")
        run_py = pyw_p if os.path.isfile(pyw_p) else cand_py
    else:
        run_py = sys.executable
    script_p = os.path.join(base_dir, "worker.pyw")
    return run_py, f'"{script_p}" --bg-boot', base_dir


def _build_before_login_task_xml(user_id: str, command: str, arguments: str, work_dir: str) -> str:
    """XML definice úlohy Plánovače úloh (C+): pod účtem uživatele bez hesla (S4U), běžná práva (LeastPrivilege)."""
    cmd_val = f'"{command}"' if (" " in command and not command.startswith('"')) else command
    return (
        '<?xml version="1.0" encoding="UTF-16"?>\r\n'
        '<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">\r\n'
        '  <RegistrationInfo>\r\n'
        '    <Description>HB Cluster Worker (before sign-in)</Description>\r\n'
        '  </RegistrationInfo>\r\n'
        '  <Triggers>\r\n'
        '    <BootTrigger>\r\n'
        '      <Enabled>true</Enabled>\r\n'
        '      <Delay>PT10S</Delay>\r\n'
        '    </BootTrigger>\r\n'
        '  </Triggers>\r\n'
        '  <Principals>\r\n'
        '    <Principal id="Author">\r\n'
        f'      <UserId>{_xml_escape(str(user_id or ""))}</UserId>\r\n'
        '      <LogonType>S4U</LogonType>\r\n'
        '      <RunLevel>LeastPrivilege</RunLevel>\r\n'
        '    </Principal>\r\n'
        '  </Principals>\r\n'
        '  <Settings>\r\n'
        '    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>\r\n'
        '    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>\r\n'
        '    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>\r\n'
        '    <AllowHardTerminate>true</AllowHardTerminate>\r\n'
        '    <StartWhenAvailable>true</StartWhenAvailable>\r\n'
        '    <RunOnlyIfNetworkAvailable>false</RunOnlyIfNetworkAvailable>\r\n'
        '    <IdleSettings>\r\n'
        '      <StopOnIdleEnd>false</StopOnIdleEnd>\r\n'
        '      <RestartOnIdle>false</RestartOnIdle>\r\n'
        '    </IdleSettings>\r\n'
        '    <AllowStartOnDemand>true</AllowStartOnDemand>\r\n'
        '    <Enabled>true</Enabled>\r\n'
        '    <Hidden>false</Hidden>\r\n'
        '    <RunOnlyIfIdle>false</RunOnlyIfIdle>\r\n'
        '    <WakeToRun>false</WakeToRun>\r\n'
        '    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>\r\n'
        '    <Priority>7</Priority>\r\n'
        '  </Settings>\r\n'
        '  <Actions Context="Author">\r\n'
        '    <Exec>\r\n'
        f'      <Command>{_xml_escape(cmd_val)}</Command>\r\n'
        f'      <Arguments>{_xml_escape(str(arguments or ""))}</Arguments>\r\n'
        f'      <WorkingDirectory>{_xml_escape(str(work_dir or ""))}</WorkingDirectory>\r\n'
        '    </Exec>\r\n'
        '  </Actions>\r\n'
        '</Task>\r\n'
    )


def _classify_autostart_task_xml(xml_text: str, user_sid: str = "", user_account: str = "", expected_cmd: str = "") -> str:
    """Vyhodnotí XML úlohy HBClusterWorker: 'ok' (S4U, běžná práva, náš účet, BootTrigger, cesta) nebo 'legacy'."""
    if not xml_text or not xml_text.strip():
        return "unknown"
    try:
        cleaned = re.sub(r"^\s*<\?xml[^>]*\?>\s*", "", xml_text.lstrip("\ufeff"), count=1)
        root = ET.fromstring(cleaned)
    except Exception:
        return "legacy"

    def _local(tag: str) -> str:
        return tag.rsplit("}", 1)[-1] if "}" in tag else tag

    def _child_text(node, name: str) -> str:
        for ch in node:
            if _local(ch.tag) == name:
                return (ch.text or "").strip()
        return ""

    principal = None
    has_boot = False
    exec_cmd = ""
    for el in root.iter():
        lt = _local(el.tag)
        if lt == "Principal" and principal is None:
            principal = el
        elif lt == "BootTrigger":
            en = _child_text(el, "Enabled").lower()
            if en != "false":
                has_boot = True
        elif lt == "Exec" and not exec_cmd:
            exec_cmd = _child_text(el, "Command")

    if principal is None or not has_boot:
        return "legacy"
    logon_type = _child_text(principal, "LogonType").lower()
    run_level = _child_text(principal, "RunLevel").lower()
    task_uid = _child_text(principal, "UserId").lower()
    # Windows při výchozím LeastPrivilege značku <RunLevel> v exportovaném XML vynechává
    if logon_type != "s4u" or run_level not in ("", "leastprivilege"):
        return "legacy"

    allowed_ids = set()
    if user_sid:
        allowed_ids.add(user_sid.strip().lower())
    if user_account:
        ua = user_account.strip().lower()
        allowed_ids.add(ua)
        if "\\" in ua:
            allowed_ids.add(ua.split("\\", 1)[1])
    if allowed_ids and task_uid not in allowed_ids:
        return "legacy"

    if expected_cmd:
        norm_got = os.path.normcase(os.path.normpath(exec_cmd.strip().strip('"'))) if exec_cmd else ""
        norm_exp = os.path.normcase(os.path.normpath(expected_cmd.strip().strip('"')))
        if norm_got != norm_exp:
            return "legacy"
    return "ok"


def inspect_autostart_task(base_dir: str = "", py_exe: str = "", expected_cmd: str = "") -> str:
    """Stav naplánované úlohy HBClusterWorker: 'ok' | 'legacy' | 'none' | 'unknown'."""
    if os.name != "nt":
        return "none"
    if not expected_cmd and base_dir:
        try:
            expected_cmd, _, _ = _resolve_autostart_task_exec(base_dir, py_exe)
        except Exception:
            expected_cmd = ""
    try:
        r = subprocess.run(
            ["schtasks", "/Query", "/TN", AUTOSTART_TASK_NAME, "/XML"],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=10, creationflags=0x08000000
        )
        if r.returncode != 0:
            msg = ((r.stderr or "") + "\n" + (r.stdout or "")).lower()
            if any(k in msg for k in ("access is denied", "přístup byl odepřen", "zugriff verweigert", "0x80070005", "denied", "odepřen")):
                return "unknown"
            if any(k in msg for k in ("cannot find", "nemůže nalézt", "not exist", "neexistuje", "file specified", "uvedený soubor", "angegebene datei")):
                return "none"
            return "unknown"
        return _classify_autostart_task_xml(
            r.stdout or "",
            user_sid=_get_current_windows_user_sid(),
            user_account=_get_current_windows_user_account(),
            expected_cmd=expected_cmd,
        )
    except Exception:
        return "unknown"


class _SHELLEXECUTEINFOW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("fMask", wintypes.ULONG),
        ("hwnd", wintypes.HWND),
        ("lpVerb", wintypes.LPCWSTR),
        ("lpFile", wintypes.LPCWSTR),
        ("lpParameters", wintypes.LPCWSTR),
        ("lpDirectory", wintypes.LPCWSTR),
        ("nShow", ctypes.c_int),
        ("hInstApp", wintypes.HINSTANCE),
        ("lpIDList", ctypes.c_void_p),
        ("lpClass", wintypes.LPCWSTR),
        ("hkeyClass", wintypes.HKEY),
        ("dwHotKey", wintypes.DWORD),
        ("hIconOrMonitor", wintypes.HANDLE),
        ("hProcess", wintypes.HANDLE),
    ]


def _run_schtasks_elevated(args_list: list, params_str: str, allow_uac: bool = True, hwnd=None) -> tuple:
    """Spustí schtasks.exe přímo (jako správce) nebo přes UAC (runas). Vrací (status, detail)."""
    if os.name != "nt":
        return "failed", "not windows"
    schtasks_exe = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "schtasks.exe")
    if not os.path.isfile(schtasks_exe):
        schtasks_exe = "schtasks.exe"

    if _is_windows_process_elevated():
        try:
            res = subprocess.run(
                [schtasks_exe] + list(args_list),
                capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=20, creationflags=0x08000000
            )
            if res.returncode == 0:
                return "ok", ""
            return "failed", ((res.stderr or res.stdout or "").strip() or f"schtasks exit code {res.returncode}")[:240]
        except Exception as e:
            return "failed", str(e)[:240]

    if not allow_uac:
        return "no_admin", ""
    if _get_windows_session_id() == 0:
        return "uac_no_desktop", ""

    try:
        s32 = ctypes.WinDLL("shell32", use_last_error=True)
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        s32.ShellExecuteExW.argtypes = [ctypes.POINTER(_SHELLEXECUTEINFOW)]
        s32.ShellExecuteExW.restype = wintypes.BOOL
        k32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        k32.WaitForSingleObject.restype = wintypes.DWORD
        k32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        k32.GetExitCodeProcess.restype = wintypes.BOOL
        k32.CloseHandle.argtypes = [wintypes.HANDLE]

        sei = _SHELLEXECUTEINFOW()
        sei.cbSize = ctypes.sizeof(_SHELLEXECUTEINFOW)
        sei.fMask = 0x00000040 | 0x00000100   # SEE_MASK_NOCLOSEPROCESS | SEE_MASK_NOASYNC
        sei.hwnd = hwnd
        sei.lpVerb = "runas"
        sei.lpFile = schtasks_exe
        sei.lpParameters = params_str
        sei.nShow = 0   # SW_HIDE

        ctypes.set_last_error(0)
        ok = bool(s32.ShellExecuteExW(ctypes.byref(sei)))
        if not ok:
            err = ctypes.get_last_error()
            if err == 1223:   # ERROR_CANCELLED (uživatel klikl Ne nebo vypršel čas UAC)
                return "uac_cancelled", ""
            return "failed", f"ShellExecuteExW error {err}"
        if not sei.hProcess:
            return "failed", "no process handle"
        try:
            k32.WaitForSingleObject(sei.hProcess, 30000)
            code = wintypes.DWORD(1)
            k32.GetExitCodeProcess(sei.hProcess, ctypes.byref(code))
            if code.value == 0:
                return "ok", ""
            return "failed", f"schtasks exit code {code.value}"
        finally:
            k32.CloseHandle(sei.hProcess)
    except Exception as e:
        return "failed", str(e)[:240]


def _create_before_login_task(base_dir: str, py_exe: str = "", allow_uac: bool = True, on_uac_start=None, hwnd=None) -> tuple:
    user_id = _get_current_windows_user_sid() or _get_current_windows_user_account()
    if not user_id:
        return "failed", "user identity unknown"
    cmd, args, work_dir = _resolve_autostart_task_exec(base_dir, py_exe)
    xml_body = _build_before_login_task_xml(user_id, cmd, args, work_dir)
    xml_path = ""
    try:
        fd, xml_path = tempfile.mkstemp(prefix="hb_task_", suffix=".xml")
        os.close(fd)
        with open(xml_path, "w", encoding="utf-16") as xf:
            xf.write(xml_body)
        if on_uac_start and allow_uac and not _is_windows_process_elevated() and _get_windows_session_id() != 0:
            try:
                on_uac_start()
            except Exception:
                pass
        return _run_schtasks_elevated(
            ["/Create", "/TN", AUTOSTART_TASK_NAME, "/XML", xml_path, "/F"],
            f'/Create /TN "{AUTOSTART_TASK_NAME}" /XML "{xml_path}" /F',
            allow_uac=allow_uac,
            hwnd=hwnd,
        )
    except Exception as e:
        return "failed", str(e)[:240]
    finally:
        if xml_path and os.path.exists(xml_path):
            try:
                os.remove(xml_path)
            except Exception:
                pass


def _delete_before_login_task(allow_uac: bool = True, on_uac_start=None, hwnd=None) -> tuple:
    if inspect_autostart_task() == "none":
        return "ok", ""
    if on_uac_start and allow_uac and not _is_windows_process_elevated() and _get_windows_session_id() != 0:
        try:
            on_uac_start()
        except Exception:
            pass
    return _run_schtasks_elevated(
        ["/Delete", "/TN", AUTOSTART_TASK_NAME, "/F"],
        f'/Delete /TN "{AUTOSTART_TASK_NAME}" /F',
        allow_uac=allow_uac,
        hwnd=hwnd,
    )


# --- One installation per PC (2.12.0) ------------------------------------------------------------------------------
# HKCU\Software\MasekLab\HB Cluster Worker: InstallDir = folder of the installation that ran last, AppDir = its app
# folder (IPC files of the running worker are there). A second copy in another folder uses it to show the running
# worker's window and, on its first start, to offer the existing installation instead of a duplicate.
HBW_REG_PATH = r"Software\MasekLab\HB Cluster Worker"
RUN_KEY_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"


def _hbw_reg_get(name: str) -> str:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, HBW_REG_PATH, 0, winreg.KEY_READ) as k:
            v, _ = winreg.QueryValueEx(k, name)
            return str(v or "")
    except Exception:
        return ""


def _hbw_register_install(app_dir: str) -> None:
    if os.name != "nt" or wc is None:
        return
    try:
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, HBW_REG_PATH, 0, winreg.KEY_SET_VALUE) as k:
            winreg.SetValueEx(k, "InstallDir", 0, winreg.REG_SZ, wc.win_install_root(app_dir))
            winreg.SetValueEx(k, "AppDir", 0, winreg.REG_SZ, app_dir)
            winreg.SetValueEx(k, "Version", 0, winreg.REG_SZ, str(CURRENT_VERSION))
    except Exception:
        pass


def _hbw_unregister_install(app_dir: str) -> None:
    """Uninstall: forget the record only when it belongs to this installation."""
    if os.name != "nt" or wc is None:
        return
    if not wc.win_same_dir(_hbw_reg_get("InstallDir"), wc.win_install_root(app_dir)):
        return
    try:
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, HBW_REG_PATH)
    except Exception:
        pass


def _read_run_key_command() -> str:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY_PATH, 0, winreg.KEY_READ) as k:
            v, _ = winreg.QueryValueEx(k, "HBClusterWorker")
            return str(v or "")
    except Exception:
        return ""


def _read_autostart_task_command() -> str:
    """Command + arguments of the scheduled task HBClusterWorker ('' = none or not readable)."""
    if os.name != "nt":
        return ""
    try:
        import html as _html
        r = subprocess.run(["schtasks", "/Query", "/TN", AUTOSTART_TASK_NAME, "/XML"], capture_output=True,
                           timeout=10, creationflags=0x08000000)
        if r.returncode != 0:
            return ""
        # schtasks prints through the console code page – decode it so that folder names with diacritics stay readable
        xml = wc.decode_console_output(r.stdout or b"") if wc else (r.stdout or b"").decode("utf-8", "replace")
        cmd = re.search(r"<Command>(.*?)</Command>", xml, re.DOTALL)
        args = re.search(r"<Arguments>(.*?)</Arguments>", xml, re.DOTALL)
        c = _html.unescape(cmd.group(1).strip()) if cmd else ""
        a = _html.unescape(args.group(1).strip()) if args else ""
        if c and not c.startswith('"'):
            c = f'"{c}"'
        return (c + " " + a).strip()
    except Exception:
        return ""


def _is_worker_install_dir(root: str) -> bool:
    return bool(root) and any(os.path.isfile(os.path.join(root, *p)) for p in (("HBWorker.exe",), ("app", "worker.pyw")))


def _find_other_install_root(app_dir: str) -> str:
    """Another existing installation of the worker on this PC ('' = none). Older versions did not write the registry
    record, so autostart entries pointing to another folder count as well."""
    if os.name != "nt" or wc is None:
        return ""
    my_root = wc.win_install_root(app_dir)
    cands = [_hbw_reg_get("InstallDir")]
    for cmd in (_read_run_key_command(), _read_autostart_task_command()):
        t = wc.win_cmd_worker_target(cmd)
        if t:
            cands.append(wc.win_root_from_worker_target(t))
    for c in cands:
        if c and not wc.win_same_dir(c, my_root) and _is_worker_install_dir(c):
            return c
    return ""


def _launch_install(root: str) -> bool:
    """Starts the worker of another installation (HBWorker.exe, otherwise app\\Start_Worker.bat)."""
    for p in (os.path.join(root, "HBWorker.exe"), os.path.join(root, "app", "Start_Worker.bat")):
        if os.path.isfile(p):
            try:
                if p.lower().endswith(".exe"):
                    subprocess.Popen([p], cwd=root, creationflags=0x00000008)          # DETACHED_PROCESS
                else:
                    subprocess.Popen(["cmd.exe", "/c", p], cwd=os.path.dirname(p), creationflags=0x08000000)
                return True
            except Exception:
                pass
    return False


class _NETRESOURCEW(ctypes.Structure):
    _fields_ = [
        ("dwScope", wintypes.DWORD),
        ("dwType", wintypes.DWORD),
        ("dwDisplayType", wintypes.DWORD),
        ("dwUsage", wintypes.DWORD),
        ("lpLocalName", wintypes.LPWSTR),
        ("lpRemoteName", wintypes.LPWSTR),
        ("lpComment", wintypes.LPWSTR),
        ("lpProvider", wintypes.LPWSTR),
    ]


def _connect_unc_share_win32(share_root: str, username: str, password: str, allow_reset: bool = True) -> int:
    """Připojí síťovou SMB složku přes Win32 API (heslo není v příkazovém řádku ani v seznamu procesů).
    allow_reset=False: při chybě 1219 nic neodpojovat (na stejný server je připojený i uživatel – jeho síťové disky)."""
    if os.name != "nt" or not share_root:
        return 0
    try:
        mpr = ctypes.WinDLL("mpr", use_last_error=True)
        mpr.WNetAddConnection2W.argtypes = [ctypes.POINTER(_NETRESOURCEW), wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD]
        mpr.WNetAddConnection2W.restype = wintypes.DWORD
        mpr.WNetCancelConnection2W.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.BOOL]
        mpr.WNetCancelConnection2W.restype = wintypes.DWORD
        nr = _NETRESOURCEW()
        nr.dwType = 1   # RESOURCETYPE_DISK
        nr.lpRemoteName = share_root
        rc = int(mpr.WNetAddConnection2W(ctypes.byref(nr), password, username, 0))
        if rc == 1219 and allow_reset and not os.path.isdir(share_root):
            # Zastaralé nebo kolidující spojení na stejný server (včetně IPC$) → uvolnit a připojit znovu
            try:
                mpr.WNetCancelConnection2W(share_root, 0, True)
            except Exception:
                pass
            try:
                pts = [x for x in str(share_root).replace("/", "\\").lstrip("\\").split("\\") if x]
                if pts:
                    mpr.WNetCancelConnection2W(f"\\\\{pts[0]}\\IPC$", 0, True)
            except Exception:
                pass
            rc = int(mpr.WNetAddConnection2W(ctypes.byref(nr), password, username, 0))
        return rc
    except Exception:
        return -1


_IPV4_RE = re.compile(r"^\d{1,3}(?:\.\d{1,3}){3}$")


def _unc_host_share(path: str):
    """`\\\\host\\share\\...` -> ("host", "share"); jinak (None, None)."""
    p = str(path or "").strip().replace("/", "\\")
    if not p.startswith("\\\\"):
        return None, None
    pts = [x for x in p.lstrip("\\").split("\\") if x]
    return (pts[0], pts[1]) if len(pts) >= 2 else (None, None)


def _smb_user_short(u: str) -> str:
    """`DOMÉNA\\uživatel` / `uživatel@doména` / `uživatel` -> `uživatel` (malými písmeny) pro porovnání účtů."""
    s = str(u or "").strip().lower()
    if "\\" in s:
        s = s.rsplit("\\", 1)[1]
    if "@" in s:
        s = s.split("@", 1)[0]
    return s


def _windows_mapped_drives() -> list:
    """Trvale namapované síťové disky přihlášeného uživatele (HKCU\\Network\\<písmeno>): [(písmeno, host, účet)].
    Windows je obnovuje po přihlášení – kdyby se worker k témuž názvu serveru připojil dřív jiným účtem,
    Windows obnovení disků odmítne (chyba 1219 / 85)."""
    out = []
    if os.name != "nt":
        return out
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Network") as k:
            i = 0
            while True:
                try:
                    letter = winreg.EnumKey(k, i)
                except OSError:
                    break
                i += 1
                try:
                    with winreg.OpenKey(k, letter) as sk:
                        remote = str(winreg.QueryValueEx(sk, "RemotePath")[0] or "")
                        try:
                            user = str(winreg.QueryValueEx(sk, "UserName")[0] or "")
                        except OSError:
                            user = ""
                    host, _ = _unc_host_share(remote)
                    if host:
                        out.append((letter.upper(), host, user))
                except OSError:
                    pass
    except OSError:
        pass
    return out


def _netbios_name_of(ip: str, timeout: float = 1.0) -> str:
    """Zeptá se zařízení na jeho síťový název Windows (NetBIOS dotaz „node status“, UDP 137).
    Odpovídá Samba na většině NASů (Synology, QNAP, Asustor, TrueNAS, Unraid, OMV…) i Windows se sdílenou složkou."""
    try:
        enc = b"".join(bytes([0x41 + (c >> 4), 0x41 + (c & 0x0F)]) for c in (b"*" + b"\x00" * 15))
        pkt = b"\x13\x37" + b"\x00\x00" + b"\x00\x01" + b"\x00\x00" * 3 + b"\x20" + enc + b"\x00" + b"\x00\x21\x00\x01"
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.settimeout(timeout)
            s.sendto(pkt, (ip, 137))
            data, _ = s.recvfrom(2048)
        finally:
            s.close()
        off = 12
        while off < len(data) and data[off] != 0:        # jméno v odpovědi
            if data[off] & 0xC0 == 0xC0:
                off += 1
                break
            off += data[off] + 1
        off += 1 + 10                                     # konec jména + type/class/ttl/rdlength
        if off >= len(data):
            return ""
        count = data[off]
        off += 1
        best = ""
        for _ in range(count):
            ent = data[off:off + 18]
            off += 18
            if len(ent) < 18:
                break
            name = ent[:15].decode("ascii", "ignore").strip()
            suffix, flags = ent[15], int.from_bytes(ent[16:18], "big")
            if not name or flags & 0x8000:                # skupinové názvy (pracovní skupina) ne
                continue
            if suffix == 0x20:                            # služba „sdílení souborů“ = přesně to, co chceme
                return name
            if suffix == 0x00 and not best:
                best = name
        return best
    except Exception:
        return ""


def _smb_alternate_hosts(host: str) -> list:
    """Jiné názvy téhož NASu: k IP adrese síťový název (NetBIOS, reverzní DNS), k názvu jeho IP adresa.
    Windows bere každý název jako samostatný server, takže se worker připojí vlastním účtem vedle uživatele."""
    h = str(host or "").strip().rstrip(".")
    out = []
    if _IPV4_RE.match(h):
        nb = _netbios_name_of(h)
        if nb:
            out.append(nb)
        try:
            rn = socket.gethostbyaddr(h)[0]
            if rn:
                out.append(rn)
                out.append(rn.split(".")[0])
        except Exception:
            pass
    else:
        try:
            for inf in socket.getaddrinfo(h, 445, socket.AF_INET, socket.SOCK_STREAM):
                out.append(inf[4][0])
        except Exception:
            pass
        if "." in h:
            out.append(h.split(".")[0])                   # nas.local / nas.domena.cz -> nas
    seen, res = {h.lower()}, []
    for c in out:
        c = str(c or "").strip().rstrip(".")
        if c and c.lower() not in seen:
            seen.add(c.lower())
            res.append(c)
    return res


def _apply_autostart_in_windows_early(base_dir: str, py_exe: str, cfg_data: dict):
    if os.name != "nt":
        return
    mode = _safe_autostart_mode(cfg_data.get("autostart_mode") or "off")
    target_path, work_dir = _resolve_launcher_target_and_workdir(base_dir)
    if os.path.isfile(target_path) and target_path.lower().endswith(".exe"):
        base_cmd = f'"{target_path}"'
    else:
        pyw_p = os.path.join(os.path.dirname(py_exe), "pythonw.exe")
        run_py = pyw_p if os.path.isfile(pyw_p) else py_exe
        script_p = os.path.join(base_dir, "worker.pyw")
        base_cmd = f'"{run_py}" "{script_p}"'
    try:
        my_root = wc.win_install_root(base_dir) if wc else ""
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run", 0, winreg.KEY_SET_VALUE)
        if mode == "after_login":
            winreg.SetValueEx(key, "HBClusterWorker", 0, winreg.REG_SZ, f"{base_cmd} --autostart-login")
        elif mode == "before_login":
            winreg.SetValueEx(key, "HBClusterWorker", 0, winreg.REG_SZ, f"{base_cmd} --desktop-takeover")
        else:
            run_ours = (not wc or not my_root) or wc.win_ref_is_ours_or_stale(_read_run_key_command(), my_root)
            if run_ours:
                try:
                    winreg.DeleteValue(key, "HBClusterWorker")
                except FileNotFoundError:
                    pass
        winreg.CloseKey(key)
    except Exception:
        pass

    try:
        if mode == "before_login":
            _create_before_login_task(base_dir, py_exe=py_exe, allow_uac=True)
        else:
            my_root = wc.win_install_root(base_dir) if wc else ""
            task_cmd = _read_autostart_task_command()
            task_ours = (wc.win_ref_is_ours_or_stale(task_cmd, my_root) if (task_cmd and wc and my_root) else (not _find_other_install_root(base_dir)))
            if task_ours:
                _delete_before_login_task(allow_uac=False)
    except Exception:
        pass


def _probe_manager_url_stdlib(raw_url: str, timeout: float = 2.0) -> tuple:
    import urllib.request
    u = str(raw_url or "").strip().rstrip("/")
    if not u or u.lower() in ("auto", "http://auto", "https://auto", "none", "null"):
        return False, ""
    if not re.match(r"^https?://", u, re.IGNORECASE):
        u = "http://" + u.lstrip("/")
    try:
        req = urllib.request.Request(f"{u}/api/update/version", headers={"User-Agent": f"HBWorker-FirstRun/{CURRENT_VERSION}"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if resp.status == 200:
                data = json.loads(resp.read().decode("utf-8", errors="ignore") or "{}")
                ver = data.get("version") or data.get("worker_version") or "OK"
                return True, f"v{ver}" if not str(ver).startswith("v") else str(ver)
    except Exception:
        pass
    return False, ""


# Pillow kreslí zaoblené tvary a ikony okna. Na novém počítači ho nainstaluje až první spuštění, proto se načítá zvlášť.
Image = ImageDraw = ImageTk = None
_HAS_PIL_TK = False


def _load_pillow() -> bool:
    global Image, ImageDraw, ImageTk, _HAS_PIL_TK
    try:
        from PIL import Image as _im, ImageDraw as _dr, ImageTk as _tk
        Image, ImageDraw, ImageTk, _HAS_PIL_TK = _im, _dr, _tk, True
    except Exception:
        pass
    return _HAS_PIL_TK


# ==============================================================================
# OKNO WORKERU (2.16.0-dev.19): barvy, ikony a stavební prvky ve stylu webu (tady nahoře, používá je i první spuštění)
# ==============================================================================
# Všechny barvy okna jsou JEN tady (WIN_THEMES), v kódu okna se žádná nepíše (hlídá test t59). Témata mají stejné názvy a barvy jako
# web (web/themes.js, 2.19.0-dev.2); vybírá se v Manageru (Nastavení → Vzhled), worker ho dostane v každé odpovědi (ui_theme) a okno se
# překreslí přes App.use_theme. Poloprůhledné barvy webu jsou tu složené na pozadí karty, Tk průhlednost neumí.
# Jeden význam = jedna barva: zelená běží, tyrkysová přenos a Pre-Mux, oranžová pauza a pozor, červená chyba, modrá výběr a akce,
# fialová jen aktualizace. on_fill = písmo na plné výplni (accent_fill, core_on …).
WIN_THEMES = {
    "dark": {
        "head": "#040814", "head_line": "#141d2e",                                   # hlavička a patička okna
        "bg": "#090d16", "card": "#0f172a", "line": "#1e293b", "row_line": "#172033",
        "field": "#1e293b", "field_line": "#475569",
        "strong": "#ffffff", "text": "#f1f5f9", "label": "#e2e8f0", "text2": "#cbd5e1", "muted": "#94a3b8", "dim": "#77879d",
        "accent": "#38bdf8", "accent_t": "#7dd3fc", "accent_fill": "#0284c7", "on_fill": "#ffffff", "select": "#0369a1",
        "ok": "#34d399", "ok_t": "#6ee7b7", "warn": "#fbbf24", "warn_t": "#fcd34d", "err": "#fb7185", "err_t": "#fda4af",
        "tab_off": "#a3b1c6", "tab_on": "#06283f", "tab_on_line": "#0369a1",
        "side_on": "#0b2a40", "side_on_line": "#0369a1", "side_on_t": "#e0f2fe",
        "seg_line": "#334155", "seg_hot": "#1e293b", "seg_off": "#94a3b8",
        "sw_off": "#334155", "sw_on": "#0284c7", "sw_intake": "#059669", "knob": "#ffffff",
        "core_on": "#0369a1", "core_on_line": "#38bdf8", "ecore_on": "#047857", "ecore_on_line": "#34d399",
        "core_off": "#0b1220", "core_off_line": "#334155",
        "log_bg": "#05080f", "log_info": "#7dd3fc",
        "track": "#1e293b", "load_track": "#1b2537", "load_hb": "#0ea5e9", "load_sys": "#a3afc2",
        "shade": "#05080f", "dialog_line": "#334155", "tip_bg": "#0b1220", "tip_line": "#334155", "thumb": "#334155",
        "menu_bg": "#1e293b", "menu_t": "#f8fafc", "menu_on": "#0284c7", "menu_on_t": "#ffffff",
        "kofi": "#94a3b8", "kofi_hot": "#fbbf24",
        # tlačítko: (výplň, okraj, písmo, výplň pod myší, okraj pod myší, písmo pod myší)
        "btn": {
            "pri": ("#0284c7", "#0ea5e9", "#ffffff", "#0ea5e9", "#38bdf8", "#ffffff"),
            "sec": ("#1e293b", "#475569", "#e2e8f0", "#334155", "#64748b", "#ffffff"),
            "warn": ("#b45309", "#f59e0b", "#ffffff", "#d97706", "#fbbf24", "#ffffff"),
            "danger": ("#31162a", "#9f1239", "#fda4af", "#be123c", "#f43f5e", "#ffffff"),
            "mute": (None, None, "#94a3b8", "#1e293b", "#1e293b", "#f1f5f9"),
            "armed": ("#e11d48", "#fb7185", "#ffffff", "#f43f5e", "#fda4af", "#ffffff"),
            "amber": ("#3e271d", "#b45309", "#fcd34d", "#5a3413", "#f59e0b", "#fde68a"),      # Pokračovat v převodech
        },
        # štítek: (výplň, okraj, písmo)
        "chip": {
            "sky": ("#0b2237", "#0369a1", "#7dd3fc"), "emerald": ("#0b3031", "#047857", "#6ee7b7"),
            "amber": ("#3e271d", "#b45309", "#fcd34d"), "rose": ("#3a152f", "#be123c", "#fda4af"),
            "slate": ("#0f172a", "#475569", "#cbd5e1"), "violet": ("#2a1c5a", "#7c3aed", "#ddd6fe"),
            "tag": ("#0b1220", "#334155", "#cbd5e1"), "hw": ("#0f172a", "#94a3b8", "#f1f5f9"),
            "run": ("#047857", "#047857", "#ffffff"), "stop": ("#b45309", "#b45309", "#ffffff"),
            "copy": ("#0e7490", "#0e7490", "#ffffff"), "prep": ("#334155", "#334155", "#ffffff"),
        },
        # karta převodu podle stavu: (levý okraj, pruh, procenta)
        "job": {
            "run": ("#10b981", "#10b981", "#34d399"), "step": ("#10b981", "#0ea5e9", "#7dd3fc"),
            "stop": ("#f59e0b", "#d97706", "#fbbf24"), "copy": ("#06b6d4", "#06b6d4", "#67e8f9"),
            "prep": ("#64748b", "#64748b", "#cbd5e1"),
        },
        # pruh se stavem: (výplň, okraj, čára vlevo a ikona, písmo, výplň postupu, dráha postupu)
        "banner": {
            "violet": ("#1f1b44", "#4c1d95", "#8b5cf6", "#ddd6fe", "#8b5cf6", "#1e1b3a"),
            "sky": ("#0c2438", "#075985", "#0ea5e9", "#bae6fd", "#0ea5e9", "#10304a"),
            "amber": ("#2c2018", "#92400e", "#f59e0b", "#fde68a", "#f59e0b", "#3b2a1a"),
            "rose": ("#2c1526", "#9f1239", "#f43f5e", "#fecdd3", "#f43f5e", "#3b1c2f"),
        },
    },
    "light": {
        "head": "#f3f6fa", "head_line": "#d5dde8",
        "bg": "#e9eef4", "card": "#ffffff", "line": "#d5dde8", "row_line": "#e2e7ef",
        "field": "#f3f6fa", "field_line": "#a3b0c2",
        "strong": "#0b1324", "text": "#0f172a", "label": "#1e293b", "text2": "#334155", "muted": "#4b596f", "dim": "#5c6b82",
        "accent": "#0369a1", "accent_t": "#0369a1", "accent_fill": "#0284c7", "on_fill": "#ffffff", "select": "#0284c7",
        "ok": "#047857", "ok_t": "#047857", "warn": "#aa4d0a", "warn_t": "#aa4d0a", "err": "#e11d48", "err_t": "#be123c",
        "tab_off": "#4b596f", "tab_on": "#e3f3fe", "tab_on_line": "#0ea5e9",
        "side_on": "#e6f5fe", "side_on_line": "#0ea5e9", "side_on_t": "#0c4a6e",
        "seg_line": "#c0cbd9", "seg_hot": "#e6ecf3", "seg_off": "#4b596f",
        "sw_off": "#cbd5e1", "sw_on": "#0284c7", "sw_intake": "#059669", "knob": "#ffffff",
        "core_on": "#0369a1", "core_on_line": "#0ea5e9", "ecore_on": "#047857", "ecore_on_line": "#10b981",
        "core_off": "#f3f6fa", "core_off_line": "#c0cbd9",
        "log_bg": "#f3f6fa", "log_info": "#0369a1",
        "track": "#e6ecf3", "load_track": "#e6ecf3", "load_hb": "#0ea5e9", "load_sys": "#a9b5c5",
        "shade": "#74777a", "dialog_line": "#c0cbd9", "tip_bg": "#f3f6fa", "tip_line": "#c0cbd9", "thumb": "#c0cbd9",
        "menu_bg": "#e6ecf3", "menu_t": "#0f172a", "menu_on": "#0284c7", "menu_on_t": "#ffffff",
        "kofi": "#4b596f", "kofi_hot": "#aa4d0a",
        "btn": {
            "pri": ("#0284c7", "#0284c7", "#ffffff", "#0ea5e9", "#0ea5e9", "#ffffff"),
            "sec": ("#e6ecf3", "#a3b0c2", "#1e293b", "#cbd5e1", "#8a97aa", "#0b1324"),
            "warn": ("#b45309", "#d97706", "#ffffff", "#d97706", "#f59e0b", "#ffffff"),
            "danger": ("#ffe9eb", "#f43f5e", "#be123c", "#be123c", "#f43f5e", "#ffffff"),
            "mute": (None, None, "#4b596f", "#e6ecf3", "#e6ecf3", "#0f172a"),
            "armed": ("#e11d48", "#f43f5e", "#ffffff", "#f43f5e", "#fb7185", "#ffffff"),
            "amber": ("#fef4cd", "#f59e0b", "#b45309", "#fdeba1", "#d97706", "#92400e"),
        },
        "chip": {
            "sky": ("#e8f5fe", "#38bdf8", "#0369a1"), "emerald": ("#dcfbec", "#34d399", "#047857"), "amber": ("#fef6d5", "#f59e0b", "#b45309"),
            "rose": ("#ffebec", "#fb7185", "#be123c"), "violet": ("#f2eefe", "#a78bfa", "#6d28d9"), "slate": ("#ffffff", "#a3b0c2", "#334155"),
            "tag": ("#f3f6fa", "#c0cbd9", "#334155"), "hw": ("#ffffff", "#64748b", "#0f172a"), "run": ("#047857", "#047857", "#ffffff"),
            "stop": ("#b45309", "#b45309", "#ffffff"), "copy": ("#0e7490", "#0e7490", "#ffffff"), "prep": ("#cbd5e1", "#cbd5e1", "#0f172a"),
        },
        "job": {
            "run": ("#10b981", "#10b981", "#047857"), "step": ("#10b981", "#0ea5e9", "#0369a1"),
            "stop": ("#d97706", "#d97706", "#aa4d0a"), "copy": ("#06b6d4", "#06b6d4", "#0e7490"),
            "prep": ("#8a97aa", "#8a97aa", "#334155"),
        },
        "banner": {
            "violet": ("#f1edfe", "#c4b5fd", "#8b5cf6", "#5b21b6", "#8b5cf6", "#cbd5e1"),
            "sky": ("#e6f5fe", "#7dd3fc", "#0ea5e9", "#075985", "#0ea5e9", "#cbd5e1"),
            "amber": ("#fef5d2", "#fcd34d", "#d97706", "#92400e", "#f59e0b", "#cbd5e1"),
            "rose": ("#ffe9eb", "#fda4af", "#f43f5e", "#9f1239", "#f43f5e", "#cbd5e1"),
        },
    },
    "oled": {
        "head": "#000000", "head_line": "#2a2f37",
        "bg": "#000000", "card": "#000000", "line": "#2a2f37", "row_line": "#1d2126",
        "field": "#1a1d22", "field_line": "#565d69",
        "strong": "#ffffff", "text": "#f3f4f6", "label": "#e5e7eb", "text2": "#d1d5db", "muted": "#a3a8b1", "dim": "#7b818c",
        "accent": "#38bdf8", "accent_t": "#7dd3fc", "accent_fill": "#0284c7", "on_fill": "#ffffff", "select": "#0284c7",
        "ok": "#34d399", "ok_t": "#6ee7b7", "warn": "#fbbf24", "warn_t": "#fcd34d", "err": "#fb7185", "err_t": "#fda4af",
        "tab_off": "#a3a8b1", "tab_on": "#021923", "tab_on_line": "#0ea5e9",
        "side_on": "#021a25", "side_on_line": "#0284c7", "side_on_t": "#e0f2fe",
        "seg_line": "#3c424c", "seg_hot": "#1a1d22", "seg_off": "#a3a8b1",
        "sw_off": "#2b3038", "sw_on": "#0284c7", "sw_intake": "#059669", "knob": "#ffffff",
        "core_on": "#0369a1", "core_on_line": "#38bdf8", "ecore_on": "#047857", "ecore_on_line": "#34d399",
        "core_off": "#08090b", "core_off_line": "#3c424c",
        "log_bg": "#000000", "log_info": "#7dd3fc",
        "track": "#1a1d22", "load_track": "#1a1d22", "load_hb": "#0ea5e9", "load_sys": "#a3a8b1",
        "shade": "#000000", "dialog_line": "#3c424c", "tip_bg": "#08090b", "tip_line": "#3c424c", "thumb": "#3c424c",
        "menu_bg": "#1a1d22", "menu_t": "#f3f4f6", "menu_on": "#0284c7", "menu_on_t": "#ffffff",
        "kofi": "#a3a8b1", "kofi_hot": "#fbbf24",
        "btn": {
            "pri": ("#0284c7", "#0ea5e9", "#ffffff", "#0ea5e9", "#38bdf8", "#ffffff"),
            "sec": ("#1a1d22", "#565d69", "#e5e7eb", "#2b3038", "#7b818c", "#ffffff"),
            "warn": ("#b45309", "#f59e0b", "#ffffff", "#d97706", "#fbbf24", "#ffffff"),
            "danger": ("#26050f", "#9f1239", "#fda4af", "#be123c", "#f43f5e", "#ffffff"),
            "mute": (None, None, "#a3a8b1", "#1a1d22", "#1a1d22", "#f3f4f6"),
            "armed": ("#e11d48", "#fb7185", "#ffffff", "#f43f5e", "#fda4af", "#ffffff"),
            "amber": ("#361807", "#b45309", "#fcd34d", "#602a0c", "#f59e0b", "#fde68a"),
        },
        "chip": {
            "sky": ("#062537", "#0369a1", "#7dd3fc"), "emerald": ("#03271e", "#047857", "#6ee7b7"), "amber": ("#361807", "#b45309", "#fcd34d"),
            "rose": ("#300713", "#be123c", "#fda4af"), "violet": ("#220d43", "#6d28d9", "#c4b5fd"), "slate": ("#000000", "#565d69", "#d1d5db"),
            "tag": ("#08090b", "#3c424c", "#d1d5db"), "hw": ("#000000", "#a3a8b1", "#f3f4f6"), "run": ("#047857", "#047857", "#ffffff"),
            "stop": ("#b45309", "#b45309", "#ffffff"), "copy": ("#0e7490", "#0e7490", "#ffffff"), "prep": ("#2b3038", "#2b3038", "#f3f4f6"),
        },
        "job": {
            "run": ("#10b981", "#10b981", "#34d399"), "step": ("#10b981", "#0ea5e9", "#7dd3fc"),
            "stop": ("#f59e0b", "#d97706", "#fbbf24"), "copy": ("#06b6d4", "#06b6d4", "#67e8f9"),
            "prep": ("#7b818c", "#7b818c", "#d1d5db"),
        },
        "banner": {
            "violet": ("#1d0b39", "#5b21b6", "#8b5cf6", "#ddd6fe", "#8b5cf6", "#2e1159"),
            "sky": ("#051c2a", "#075985", "#0ea5e9", "#bae6fd", "#0ea5e9", "#072c42"),
            "amber": ("#2e1406", "#92400e", "#f59e0b", "#fde68a", "#f59e0b", "#482009"),
            "rose": ("#340715", "#9f1239", "#f43f5e", "#fecdd3", "#f43f5e", "#520b21"),
        },
    },
    "graphite": {
        "head": "#0a0a0a", "head_line": "#363634",
        "bg": "#131312", "card": "#262625", "line": "#363634", "row_line": "#313130",
        "field": "#363634", "field_line": "#62625f",
        "strong": "#ffffff", "text": "#f2f2f1", "label": "#e4e4e2", "text2": "#cdcdca", "muted": "#a8a8a5", "dim": "#929290",
        "accent": "#38bdf8", "accent_t": "#7dd3fc", "accent_fill": "#0284c7", "on_fill": "#ffffff", "select": "#0284c7",
        "ok": "#34d399", "ok_t": "#6ee7b7", "warn": "#fbbf24", "warn_t": "#fcd34d", "err": "#fb7185", "err_t": "#fda4af",
        "tab_off": "#a8a8a5", "tab_on": "#122932", "tab_on_line": "#0ea5e9",
        "side_on": "#223a44", "side_on_line": "#0284c7", "side_on_t": "#e0f2fe",
        "seg_line": "#474745", "seg_hot": "#363634", "seg_off": "#a8a8a5",
        "sw_off": "#474745", "sw_on": "#0284c7", "sw_intake": "#059669", "knob": "#ffffff",
        "core_on": "#0369a1", "core_on_line": "#38bdf8", "ecore_on": "#047857", "ecore_on_line": "#34d399",
        "core_off": "#1f1f1e", "core_off_line": "#474745",
        "log_bg": "#0a0a09", "log_info": "#7dd3fc",
        "track": "#363634", "load_track": "#363634", "load_hb": "#0ea5e9", "load_sys": "#a8a8a5",
        "shade": "#0a0a09", "dialog_line": "#474745", "tip_bg": "#1f1f1e", "tip_line": "#474745", "thumb": "#474745",
        "menu_bg": "#363634", "menu_t": "#f2f2f1", "menu_on": "#0284c7", "menu_on_t": "#ffffff",
        "kofi": "#a8a8a5", "kofi_hot": "#fbbf24",
        "btn": {
            "pri": ("#0284c7", "#0ea5e9", "#ffffff", "#0ea5e9", "#38bdf8", "#ffffff"),
            "sec": ("#363634", "#62625f", "#e4e4e2", "#474745", "#929290", "#ffffff"),
            "warn": ("#b45309", "#f59e0b", "#ffffff", "#d97706", "#fbbf24", "#ffffff"),
            "danger": ("#41212a", "#9f1239", "#fda4af", "#be123c", "#f43f5e", "#ffffff"),
            "mute": (None, None, "#a8a8a5", "#363634", "#363634", "#f2f2f1"),
            "armed": ("#e11d48", "#fb7185", "#ffffff", "#f43f5e", "#fda4af", "#ffffff"),
            "amber": ("#4b2d1b", "#b45309", "#fcd34d", "#683213", "#f59e0b", "#fde68a"),
        },
        "chip": {
            "sky": ("#19384a", "#0369a1", "#7dd3fc"), "emerald": ("#163a30", "#047857", "#6ee7b7"), "amber": ("#4b2d1b", "#b45309", "#fcd34d"),
            "rose": ("#481f2b", "#be123c", "#fda4af"), "violet": ("#372257", "#6d28d9", "#c4b5fd"), "slate": ("#262625", "#62625f", "#cdcdca"),
            "tag": ("#1f1f1e", "#474745", "#cdcdca"), "hw": ("#262625", "#a8a8a5", "#f2f2f1"), "run": ("#047857", "#047857", "#ffffff"),
            "stop": ("#b45309", "#b45309", "#ffffff"), "copy": ("#0e7490", "#0e7490", "#ffffff"), "prep": ("#474745", "#474745", "#f2f2f1"),
        },
        "job": {
            "run": ("#10b981", "#10b981", "#34d399"), "step": ("#10b981", "#0ea5e9", "#7dd3fc"),
            "stop": ("#f59e0b", "#d97706", "#fbbf24"), "copy": ("#06b6d4", "#06b6d4", "#67e8f9"),
            "prep": ("#929290", "#929290", "#cdcdca"),
        },
        "banner": {
            "violet": ("#342350", "#5b21b6", "#8b5cf6", "#ddd6fe", "#8b5cf6", "#3d2168"),
            "sky": ("#1c3441", "#075985", "#0ea5e9", "#bae6fd", "#0ea5e9", "#163c51"),
            "amber": ("#452c1d", "#92400e", "#f59e0b", "#fde68a", "#f59e0b", "#572f18"),
            "rose": ("#4b1f2c", "#9f1239", "#f43f5e", "#fecdd3", "#f43f5e", "#611b30"),
        },
    },
    "contrast": {
        "head": "#000000", "head_line": "#767676",
        "bg": "#000000", "card": "#000000", "line": "#767676", "row_line": "#535353",
        "field": "#000000", "field_line": "#d0d0d0",
        "strong": "#ffffff", "text": "#ffffff", "label": "#ffffff", "text2": "#f0f0f0", "muted": "#d6d6d6", "dim": "#bdbdbd",
        "accent": "#ffffff", "accent_t": "#ffffff", "accent_fill": "#ffffff", "on_fill": "#000000", "select": "#ffffff",
        "ok": "#6ee7b7", "ok_t": "#6ee7b7", "warn": "#fcd34d", "warn_t": "#fcd34d", "err": "#fda4af", "err_t": "#fda4af",
        "tab_off": "#d6d6d6", "tab_on": "#2e2e2e", "tab_on_line": "#ffffff",
        "side_on": "#2e2e2e", "side_on_line": "#ffffff", "side_on_t": "#ffffff",
        "seg_line": "#9a9a9a", "seg_hot": "#1f1f1f", "seg_off": "#d6d6d6",
        "sw_off": "#3a3a3a", "sw_on": "#ffffff", "sw_intake": "#34d399", "knob": "#000000",
        "core_on": "#e0e0e0", "core_on_line": "#ffffff", "ecore_on": "#34d399", "ecore_on_line": "#34d399",
        "core_off": "#000000", "core_off_line": "#9a9a9a",
        "log_bg": "#000000", "log_info": "#ffffff",
        "track": "#1f1f1f", "load_track": "#1f1f1f", "load_hb": "#ffffff", "load_sys": "#d6d6d6",
        "shade": "#000000", "dialog_line": "#9a9a9a", "tip_bg": "#000000", "tip_line": "#9a9a9a", "thumb": "#9a9a9a",
        "menu_bg": "#1f1f1f", "menu_t": "#ffffff", "menu_on": "#ffffff", "menu_on_t": "#000000",
        "kofi": "#d6d6d6", "kofi_hot": "#fcd34d",
        "btn": {
            "pri": ("#ffffff", "#ffffff", "#000000", "#e1e1e1", "#ffffff", "#000000"),
            "sec": ("#1f1f1f", "#d0d0d0", "#ffffff", "#3a3a3a", "#ffffff", "#ffffff"),
            "warn": ("#fbbf24", "#fbbf24", "#000000", "#fbbf24", "#fbbf24", "#000000"),
            "danger": ("#0e0105", "#f43f5e", "#fda4af", "#fb7185", "#fb7185", "#000000"),
            "mute": (None, None, "#d6d6d6", "#1f1f1f", "#1f1f1f", "#ffffff"),
            "armed": ("#fb7185", "#fb7185", "#000000", "#fb7185", "#fda4af", "#000000"),
            "amber": ("#140801", "#fbbf24", "#fcd34d", "#240e02", "#fbbf24", "#fde68a"),
        },
        "chip": {
            "sky": ("#171717", "#ffffff", "#ffffff"), "emerald": ("#010e0b", "#34d399", "#6ee7b7"), "amber": ("#140801", "#fbbf24", "#fcd34d"),
            "rose": ("#110106", "#fb7185", "#fda4af"), "violet": ("#0d051e", "#a78bfa", "#c4b5fd"), "slate": ("#000000", "#d0d0d0", "#f0f0f0"),
            "tag": ("#000000", "#9a9a9a", "#f0f0f0"), "hw": ("#000000", "#d6d6d6", "#ffffff"), "run": ("#34d399", "#34d399", "#000000"),
            "stop": ("#fbbf24", "#fbbf24", "#000000"), "copy": ("#22d3ee", "#22d3ee", "#000000"), "prep": ("#3a3a3a", "#3a3a3a", "#ffffff"),
        },
        "job": {
            "run": ("#34d399", "#34d399", "#6ee7b7"), "step": ("#34d399", "#ffffff", "#ffffff"),
            "stop": ("#fbbf24", "#fbbf24", "#fcd34d"), "copy": ("#22d3ee", "#22d3ee", "#67e8f9"),
            "prep": ("#ffffff", "#ffffff", "#f0f0f0"),
        },
        "banner": {
            "violet": ("#0b0419", "#8b5cf6", "#a78bfa", "#ddd6fe", "#a78bfa", "#120627"),
            "sky": ("#111111", "#ffffff", "#ffffff", "#ffffff", "#ffffff", "#1c1c1c"),
            "amber": ("#110601", "#f59e0b", "#fbbf24", "#fde68a", "#fbbf24", "#1b0a01"),
            "rose": ("#130106", "#f43f5e", "#fb7185", "#fecdd3", "#fb7185", "#1e020a"),
        },
    },
}


class _WinTheme:
    """Barvy právě použitého tématu jako vlastnosti (TH.card, TH.btn["pri"] …)."""

    def __init__(self):
        self.name = ""
        self.use("dark")

    def use(self, name: str) -> bool:
        """Přepne téma; True = je jiné než dosud (okno je potřeba překreslit)."""
        name = name if isinstance(name, str) and name in WIN_THEMES else "dark"
        changed = name != self.name
        self.name = name
        self.__dict__.update(WIN_THEMES[name])
        return changed


TH = _WinTheme()

# Ikony = SVG_ICONS z app.js (Heroicons a Tabler Icons, MIT), jen ty, které okno používá
WIN_ICONS = {
    'pause': ("M6 6a1 1 0 0 1 1 -1h2a1 1 0 0 1 1 1v12a1 1 0 0 1 -1 1h-2a1 1 0 0 1 -1 -1l0 -12", "M14 6a1 1 0 0 1 1 -1h2a1 1 0 0 1 1 1v12a1 1 0 0 1 -1 1h-2a1 1 0 0 1 -1 -1l0 -12",),
    'play': ("M7 4v16l13 -8l-13 -8",),
    'intake-on': ("M11.5 12h3", "M3 21h18", "M5 21v-16a2 2 0 0 1 2 -2h6m4 10.5v7.5", "M21 7h-7m3 -3l-3 3l3 3",),
    'intake-off': ("M12.5 12h3", "M3 21h18", "M6 21v-16a2 2 0 0 1 2 -2h8a2 2 0 0 1 2 2v16",),
    'bolt': ("M3.75 13.5l10.5-11.25L12 10.5h8.25L9.75 21.75 12 13.5H3.75z",),
    'cog': ("M10.343 3.94c.09-.542.56-.94 1.11-.94h1.093c.55 0 1.02.398 1.11.94l.149.894c.07.424.384.764.78.93.398.164.855.142 1.205-.108l.737-.527a1.125 1.125 0 011.45.12l.773.774c.39.389.44 1.002.12 1.45l-.527.737c-.25.35-.272.806-.107 1.204.165.397.505.71.93.78l.893.15c.543.09.94.56.94 1.109v1.094c0 .55-.397 1.02-.94 1.11l-.893.149c-.425.07-.765.383-.93.78-.165.398-.143.854.107 1.204l.527.738c.32.447.269 1.06-.12 1.45l-.774.773a1.125 1.125 0 01-1.449.12l-.738-.527c-.35-.25-.806-.272-1.203-.107-.397.165-.71.505-.781.929l-.149.894c-.09.542-.56.94-1.11.94h-1.094c-.55 0-1.019-.398-1.11-.94l-.148-.894c-.071-.424-.384-.764-.781-.93-.398-.164-.854-.142-1.204.108l-.738.527c-.447.32-1.06.269-1.45-.12l-.773-.774a1.125 1.125 0 01-.12-1.45l.527-.737c.25-.35.273-.806.108-1.204-.165-.397-.505-.71-.93-.78l-.894-.15c-.542-.09-.94-.56-.94-1.109v-1.094c0 .55.398-1.02.94-1.11l.894-.149c.424-.07.765-.383.93-.78.165-.398.143-.854-.107-1.204l-.527-.738a1.125 1.125 0 01.12-1.45l.773-.773a1.125 1.125 0 011.45-.12l.737.527c.35.25.807.272 1.204.107.397-.165.71-.505.78-.929l.15-.894z", "M15 12a3 3 0 11-6 0 3 3 0 016 0z",),
    'stop-sign': ("M7.86 2.0L16.14 2.0L22.0 7.86L22.0 16.14L16.14 22.0L7.86 22.0L2.0 16.14L2.0 7.86L7.86 2.0Z", "M9.5 9.5l5 5m0-5l-5 5",),
    'search': ("M21 21l-5.197-5.197m0 0A7.5 7.5 0 105.196 5.196a7.5 7.5 0 0010.607 10.607z",),
    'save': ("M17.593 3.322c1.1.128 1.907 1.077 1.907 2.185V21L12 17.25 4.5 21V5.507c0-1.108.806-2.057 1.907-2.185a48.507 48.507 0 0111.186 0z",),
    'x': ("M6 18L18 6M6 6l12 12",),
    'check': ("M4.5 12.75l6 6 9-13.5",),
    'alert': ("M12 9v3.75m-9.303 3.376c-.866 1.5.217 3.374 1.948 3.374h14.71c1.73 0 2.813-1.874 1.948-3.374L13.949 3.378c-.866-1.5-3.032-1.5-3.898 0L2.697 16.126zM12 15.75h.007v.008H12v-.008z",),
    'info': ("M11.25 11.25l.041-.02a.75.75 0 011.063.852l-.708 2.836a.75.75 0 001.063.853l.041-.021M21 12a9 9 0 11-18 0 9 9 0 0118 0zm-9-3.75h.008v.008H12V8.25z",),
    'clock': ("M12 6v6h4.5m4.5 0a9 9 0 11-18 0 9 9 0 0118 0z",),
    'folder': ("M2.25 12.75V12A2.25 2.25 0 014.5 9.75h15A2.25 2.25 0 0121.75 12v.75m-8.69-6.44l-2.12-2.12a1.5 1.5 0 00-1.061-.44H4.5A2.25 2.25 0 002.25 6v12a2.25 2.25 0 002.25 2.25h15A2.25 2.25 0 0021.75 18V9a2.25 2.25 0 00-2.25-2.25h-5.379a1.5 1.5 0 01-1.06-.44z",),
    'server': ("M4.0 3.0h16.0a2.0 2.0 0 0 1 2.0 2.0v4.0a2.0 2.0 0 0 1 -2.0 2.0h-16.0a2.0 2.0 0 0 1 -2.0 -2.0v-4.0a2.0 2.0 0 0 1 2.0 -2.0z", "M4.0 13.0h16.0a2.0 2.0 0 0 1 2.0 2.0v4.0a2.0 2.0 0 0 1 -2.0 2.0h-16.0a2.0 2.0 0 0 1 -2.0 -2.0v-4.0a2.0 2.0 0 0 1 2.0 -2.0z", "M6 7L6.01 7", "M6 17L6.01 17",),
    'terminal': ("M6.75 7.5l3 2.25-3 2.25m4.5 0h3m-9 8.25h13.5A2.25 2.25 0 0021 18V6a2.25 2.25 0 00-2.25-2.25H5.25A2.25 2.25 0 003 6v12a2.25 2.25 0 002.25 2.25z",),
    'film': ("M3.375 19.5h17.25m-17.25 0a1.125 1.125 0 01-1.125-1.125M3.375 19.5h1.5C5.496 19.5 6 18.996 6 18.375m-3.75 0V5.625m0 12.75v-1.5c0-.621.504-1.125 1.125-1.125m18.375 2.625V5.625m0 12.75c0 .621-.504 1.125-1.125 1.125m1.125-1.125v-1.5c0-.621-.504-1.125-1.125-1.125m0 3.75h-1.5A1.125 1.125 0 0118 18.375M20.625 4.5H3.375m17.25 0c.621 0 1.125.504 1.125 1.125M20.625 4.5h-1.5C18.504 4.5 18 5.004 18 5.625m3.75 0v1.5c0 .621-.504 1.125-1.125 1.125M3.375 4.5c-.621 0-1.125.504-1.125 1.125M3.375 4.5h1.5C5.496 4.5 6 5.004 6 5.625m-3.75 0v1.5c0 .621.504 1.125 1.125 1.125m0 0h1.5m-1.5 0c-.621 0-1.125.504-1.125 1.125v1.5c0 .621.504 1.125 1.125 1.125m1.5-3.75C5.496 8.25 6 7.746 6 7.125v-1.5M4.875 8.25C5.496 8.25 6 8.754 6 9.375v1.5m0-5.25v5.25m0-5.25C6 5.004 6.504 4.5 7.125 4.5h9.75c.621 0 1.125.504 1.125 1.125m1.125 2.625h1.5m-1.5 0A1.125 1.125 0 0118 7.125v-1.5m1.125 2.625c-.621 0-1.125.504-1.125 1.125v1.5m2.625-2.625c.621 0 1.125.504 1.125 1.125v1.5c0 .621-.504 1.125-1.125 1.125M18 5.625v5.25M7.125 12h9.75m-9.75 0A1.125 1.125 0 016 10.875M7.125 12C6.504 12 6 12.504 6 13.125m0-2.25C6 11.496 5.496 12 4.875 12M18 10.875c0 .621-.504 1.125-1.125 1.125M18 10.875c0 .621.504 1.125 1.125 1.125m-2.25 0c.621 0 1.125.504 1.125 1.125m-12 5.25v-5.25m0 5.25c0 .621.504 1.125 1.125 1.125h9.75c.621 0 1.125-.504 1.125-1.125m-12 0v-1.5c0-.621-.504-1.125-1.125-1.125M18 18.375v-5.25m0 5.25v-1.5c0-.621.504-1.125 1.125-1.125M18 13.125v1.5c0 .621.504 1.125 1.125 1.125M18 13.125c0-.621.504-1.125 1.125-1.125M6 13.125v1.5c0 .621-.504 1.125-1.125 1.125M6 13.125C6 12.504 5.496 12 4.875 12m-1.5 0h1.5m-1.5 0c-.621 0-1.125.504-1.125 1.125v1.5c0 .621.504 1.125 1.125 1.125M19.125 12h1.5m0 0c.621 0 1.125.504 1.125 1.125v1.5c0 .621-.504 1.125-1.125 1.125m-17.25 0h1.5m14.25 0h1.5",),
    'refresh': ("M16.023 9.348h4.992v-.001M2.985 19.644v-4.992m0 0h4.992m-4.993 0l3.181 3.183a8.25 8.25 0 0013.803-3.7M4.031 9.865a8.25 8.25 0 0113.803-3.7l3.181 3.182m0-4.991v4.99",),
    'arrow-up-circle': ("M15 11.25l-3-3m0 0l-3 3m3-3v7.5M21 12a9 9 0 11-18 0 9 9 0 0118 0z",),
    'copy': ("M15.75 17.25v3.375c0 .621-.504 1.125-1.125 1.125h-9.75a1.125 1.125 0 01-1.125-1.125V7.875c0-.621.504-1.125 1.125-1.125H6.75a9.06 9.06 0 011.5.124m7.5 10.376h3.375c.621 0 1.125-.504 1.125-1.125V11.25c0-4.46-3.243-8.161-7.5-8.876a9.06 9.06 0 00-1.5-.124H9.375c-.621 0-1.125.504-1.125 1.125v3.5m7.5 10.375H9.375a1.125 1.125 0 01-1.125-1.125v-9.25m12 6.625v-1.875a3.375 3.375 0 00-3.375-3.375h-1.5a1.125 1.125 0 01-1.125-1.125v-1.5a3.375 3.375 0 00-3.375-3.375H9.75",),
    'trash': ("M14.74 9l-.346 9m-4.788 0L9.26 9m9.968-3.21c.342.052.682.107 1.022.166m-1.022-.165L18.16 19.673a2.25 2.25 0 01-2.244 2.077H8.084a2.25 2.25 0 01-2.244-2.077L4.772 5.79m14.456 0a48.108 48.108 0 00-3.478-.397m-12 .562c.34-.059.68-.114 1.022-.165m0 0a48.11 48.11 0 013.478-.397m7.5 0v-.916c0-1.18-.91-2.164-2.09-2.201a51.964 51.964 0 00-3.32 0c-1.18.037-2.09 1.022-2.09 2.201v.916m7.5 0a48.667 48.667 0 00-7.5 0",),
    'moon': ("M21.752 15.002A9.718 9.718 0 0118 15.75c-5.385 0-9.75-4.365-9.75-9.75 0-1.33.266-2.597.748-3.752A9.753 9.753 0 003 11.25C3 16.635 7.365 21 12.75 21a9.753 9.753 0 009.002-5.998z",),
    'desktop': ("M9 17.25v1.007a3 3 0 01-.879 2.122L7.5 21h9l-.621-.621A3 3 0 0115 18.257V17.25m6-12V15a2.25 2.25 0 01-2.25 2.25H5.25A2.25 2.25 0 013 15V5.25m18 0A2.25 2.25 0 0018.75 3H5.25A2.25 2.25 0 003 5.25m18 0V12a2.25 2.25 0 01-2.25 2.25H5.25A2.25 2.25 0 013 12V5.25",),
    'chevron-down': ("M19.5 8.25l-7.5 7.5-7.5-7.5",),
    'cpu': ("M8.25 3v1.5M4.5 8.25H3m18 0h-1.5M4.5 12H3m18 0h-1.5m-15 3.75H3m18 0h-1.5M8.25 19.5V21M12 3v1.5m0 15V21m3.75-18v1.5m0 15V21m-9-1.5h10.5a2.25 2.25 0 002.25-2.25V6.75a2.25 2.25 0 00-2.25-2.25H6.75A2.25 2.25 0 004.5 6.75v10.5a2.25 2.25 0 002.25 2.25zm.75-12h9v9h-9v-9z",),
    'gpu': ("M3 5.25v14.25M3 7.5h16.5a1.5 1.5 0 011.5 1.5v6a1.5 1.5 0 01-1.5 1.5H3m4.5 0v2.25h9V16.5m-6-2.25a2.25 2.25 0 100-4.5 2.25 2.25 0 000 4.5zm5.25-3.75v3m2.25-3v3",),
    'disk-hold': ("M4 6a8 3 0 1 0 16 0a8 3 0 1 0 -16 0", "M4 6v6a8 3 0 0 0 16 0v-6", "M4 12v6a8 3 0 0 0 16 0v-6",),
    'relay': ("M21 17l-18 0", "M6 10l-3 -3l3 -3", "M3 7l18 0", "M18 20l3 -3l-3 -3",),
    'shield': ("M9 12.75L11.25 15 15 9.75m-3-7.036A11.959 11.959 0 013.598 6 11.99 11.99 0 003 9.749c0 5.592 3.824 10.29 9 11.623 5.176-1.332 9-6.03 9-11.622 0-1.31-.21-2.571-.598-3.751h-.152c-3.196 0-6.1-1.248-8.25-3.285z",),
    'download': ("M3 16.5v2.25A2.25 2.25 0 005.25 21h13.5A2.25 2.25 0 0021 18.75V16.5M16.5 12L12 16.5m0 0L7.5 12m4.5 4.5V3",),
    'wrench': ("M11.42 15.17L17.25 21A2.652 2.652 0 0021 17.25l-5.877-5.877M11.42 15.17l2.496-3.03c.317-.384.74-.626 1.208-.766M11.42 15.17l-4.655 5.653a2.548 2.548 0 11-3.586-3.586l6.837-5.63m5.108-.233c.55-.164 1.163-.188 1.743-.14a4.5 4.5 0 004.486-6.336l-3.276 3.277a3.004 3.004 0 01-2.25-2.25l3.276-3.276a4.5 4.5 0 00-6.336 4.486c.091 1.076-.071 2.264-.904 2.95l-.102.085m-1.745 1.437L5.909 7.5H4.5L2.25 3.75l1.5-1.5L7.5 4.5v1.409l4.26 4.26m-1.745 1.437l1.745-1.437m6.615 8.206L15.75 15.75M4.867 19.125h.008v.008h-.008v-.008z",),
}


_SVG_NUM = re.compile(r"[+-]?(?:\d+\.\d+|\d+\.|\.\d+|\d+)(?:[eE][+-]?\d+)?")


def _svg_arc(x1, y1, rx, ry, phi, large, sweep, x2, y2, n=18):
    """Oblouk SVG (koncové body) → body lomené čáry."""
    if rx == 0 or ry == 0 or (x1 == x2 and y1 == y2):
        return [(x2, y2)]
    ph = math.radians(phi)
    c, s = math.cos(ph), math.sin(ph)
    dx, dy = (x1 - x2) / 2.0, (y1 - y2) / 2.0
    xp, yp = c * dx + s * dy, -s * dx + c * dy
    rx, ry = abs(rx), abs(ry)
    lam = xp * xp / (rx * rx) + yp * yp / (ry * ry)
    if lam > 1:
        rx, ry = rx * math.sqrt(lam), ry * math.sqrt(lam)
    num = rx * rx * ry * ry - rx * rx * yp * yp - ry * ry * xp * xp
    den = rx * rx * yp * yp + ry * ry * xp * xp
    k = math.sqrt(max(0.0, num / den)) if den else 0.0
    if bool(large) == bool(sweep):
        k = -k
    cxp, cyp = k * rx * yp / ry, -k * ry * xp / rx
    cx, cy = c * cxp - s * cyp + (x1 + x2) / 2.0, s * cxp + c * cyp + (y1 + y2) / 2.0
    a1 = math.atan2((yp - cyp) / ry, (xp - cxp) / rx)
    d = math.atan2((-yp - cyp) / ry, (-xp - cxp) / rx) - a1
    if sweep and d < 0:
        d += 2 * math.pi
    elif not sweep and d > 0:
        d -= 2 * math.pi
    out = []
    for i in range(1, n + 1):
        a = a1 + d * i / n
        ex, ey = rx * math.cos(a), ry * math.sin(a)
        out.append((c * ex - s * ey + cx, s * ex + c * ey + cy))
    return out


def _svg_split_arc_flags(d: str) -> str:
    """Příznaky oblouku bývají bez mezer („0 011.5 0“) – oddělit je, ať se dají číst jako čísla."""
    res, pos = [], 0
    for m in re.finditer(r"[Aa]([^A-Za-z]*)", d):
        res.append(d[pos:m.start()])
        body, vals, j = m.group(1), [], 0
        while j < len(body):
            if body[j] in " ,\t\n":
                j += 1
                continue
            if len(vals) % 7 in (3, 4):
                vals.append(body[j])
                j += 1
                continue
            k = _SVG_NUM.match(body, j)
            if not k:
                break
            vals.append(k.group(0))
            j = k.end()
        res.append(m.group(0)[0] + " ".join(vals) + " ")
        pos = m.end()
    res.append(d[pos:])
    return "".join(res)


def _svg_path_lines(d: str):
    """Cesta SVG → seznam (body, uzavřená). Stačí příkazy, které mají ikony webu."""
    toks = re.findall(r"[MmLlHhVvCcSsAaZz]|" + _SVG_NUM.pattern, _svg_split_arc_flags(d))
    i, cmd, x, y, sx, sy, px, py = 0, "", 0.0, 0.0, 0.0, 0.0, None, None
    out, cur = [], []

    def num():
        nonlocal i
        v = float(toks[i])
        i += 1
        return v

    def pt(rel):
        a, b = num(), num()
        return (x + a, y + b) if rel else (a, b)
    while i < len(toks):
        if toks[i].isalpha():
            cmd = toks[i]
            i += 1
            if cmd in "Zz":
                if cur:
                    out.append((cur, True))
                x, y, cur, px, py = sx, sy, [], None, None
                continue
        rel, c = cmd.islower(), cmd.upper()
        if c == "M":
            x, y = pt(rel)
            if cur:
                out.append((cur, False))
            cur, sx, sy, px, py = [(x, y)], x, y, None, None
            cmd = "l" if rel else "L"
            continue
        if not cur:
            cur = [(x, y)]
        if c == "L":
            x, y = pt(rel)
            cur.append((x, y))
        elif c == "H":
            x = num() + (x if rel else 0.0)
            cur.append((x, y))
        elif c == "V":
            y = num() + (y if rel else 0.0)
            cur.append((x, y))
        elif c in "CS":
            if c == "C":
                x1, y1 = pt(rel)
            else:
                x1, y1 = (2 * x - px, 2 * y - py) if px is not None else (x, y)
            x2, y2 = pt(rel)
            ex, ey = pt(rel)
            for k in range(1, 13):
                t = k / 12.0
                u = 1 - t
                cur.append((u ** 3 * x + 3 * u * u * t * x1 + 3 * u * t * t * x2 + t ** 3 * ex,
                            u ** 3 * y + 3 * u * u * t * y1 + 3 * u * t * t * y2 + t ** 3 * ey))
            x, y, px, py = ex, ey, x2, y2
            continue
        elif c == "A":
            rx, ry, rot, la, sw = num(), num(), num(), num(), num()
            ex, ey = pt(rel)
            cur.extend(_svg_arc(x, y, rx, ry, rot, la, sw, ex, ey))
            x, y = ex, ey
        else:
            break
        px = py = None
    if cur:
        out.append((cur, False))
    return out


def ui_mix(a: str, b: str, k: float) -> str:
    """Barva a smíchaná s b (k = podíl a)."""
    pa, pb = [int(a[i:i + 2], 16) for i in (1, 3, 5)], [int(b[i:i + 2], 16) for i in (1, 3, 5)]
    return "#%02x%02x%02x" % tuple(int(round(x * k + y * (1 - k))) for x, y in zip(pa, pb))


class UiKit:
    """Zvětšení, písma a obrázky jednoho okna. Velikosti se zadávají v bodech při 100 % a násobí se zvětšením Windows,
    i písmo – při 125–200 % se proto nic neořízne. Zaoblené a vyhlazené tvary Tk neumí, kreslí je Pillow (worker si ho
    instaluje sám); bez něj zůstanou tvary hranaté a ikony prázdné, ovládání funguje stejně."""

    def __init__(self, root, scale: float = 0.0, family: str = "Segoe UI", mono: str = "Consolas"):
        self.root = root
        if not scale:
            try:
                scale = float(root.winfo_fpixels("1i")) / 96.0
            except Exception:
                scale = 1.0
        self.s = max(1.0, min(4.0, scale))
        self.family, self.mono_f = family, mono
        self._fonts, self._img = {}, {}
        self._tip, self._tip_job, self._tip_w = None, None, None

    def px(self, n) -> int:
        return int(round(n * self.s))

    def font(self, size: float = 12, weight: str = "normal", mono: bool = False):
        key = (size, weight, mono)
        f = self._fonts.get(key)
        if f is None:
            # záporná velikost = výška v bodech obrazovky, ne typografické body (zvětšení už je započítané)
            f = self._fonts[key] = tkfont.Font(root=self.root, family=self.mono_f if mono else self.family,
                                               size=-max(8, int(round(size * self.s))), weight=weight)
        return f

    @staticmethod
    def fit(text: str, font, width: int) -> str:
        """Zkrátí text, aby se vešel do šířky (s „…“)."""
        text = str(text or "")
        if width <= 0:
            return ""
        if font.measure(text) <= width:
            return text
        lo, hi = 0, len(text)
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if font.measure(text[:mid].rstrip() + "…") <= width:
                lo = mid
            else:
                hi = mid - 1
        return text[:lo].rstrip() + "…"

    # ---- obrázky (Tk obrázek zmizí, když na něj nikdo neodkazuje; mezipaměť žije s oknem, různých tvarů jsou stovky)
    def _keep(self, key, make):
        im = self._img.get(key)
        if im is None:
            im = self._img[key] = make()
        return im

    def icon(self, name: str, color: str, size: int = 16, stroke: float = 2.0):
        """Ikona z WIN_ICONS v barvě color; bez Pillow None."""
        paths = WIN_ICONS.get(name)
        if not _HAS_PIL_TK or not paths:
            return None
        px = self.px(size)

        def make():
            q = 6
            n = px * q
            im = Image.new("L", (n, n), 0)
            dr = ImageDraw.Draw(im)
            k = n / 24.0
            w = max(1.0, stroke * k)
            r = w / 2.0
            for d in paths:
                for pts, closed in _svg_path_lines(d):
                    pp = [(a * k, b * k) for a, b in pts]
                    if closed:
                        pp.append(pp[0])
                    if len(pp) > 1:
                        dr.line(pp, fill=255, width=int(round(w)), joint="curve")
                    for a, b in pp:                       # zaoblené konce a spoje
                        dr.ellipse((a - r, b - r, a + r, b + r), fill=255)
            out = Image.new("RGBA", (px, px), color)
            out.putalpha(im.resize((px, px), Image.LANCZOS))
            return ImageTk.PhotoImage(out, master=self.root)
        return self._keep(("i", name, color, px, stroke), make)

    def box(self, w: int, h: int, r: int, fill, line=None, bg=None):
        """Zaoblený obdélník w × h (skutečné body) na barvě bg. fill None = jen rámeček. Bez Pillow None."""
        bg = bg or TH.bg
        if not _HAS_PIL_TK or w <= 0 or h <= 0:
            return None

        def make():
            q = 4
            im = Image.new("RGB", (w * q, h * q), bg)
            ImageDraw.Draw(im).rounded_rectangle((0, 0, w * q - 1, h * q - 1), radius=min(r * q, h * q // 2, w * q // 2),
                                                 fill=fill or bg, outline=line, width=q if line else 0)
            return ImageTk.PhotoImage(im.resize((w, h), Image.LANCZOS), master=self.root)
        return self._keep(("b", w, h, r, fill, line, bg), make)

    def corners(self, r: int, fill, line, bg):
        """Čtyři rohy r × r (levý horní, pravý horní, pravý dolní, levý dolní) pro velké plochy."""
        if not _HAS_PIL_TK:
            return None

        def make():
            q, n = 4, 2 * r + 2
            im = Image.new("RGB", (n * q, n * q), bg)
            ImageDraw.Draw(im).rounded_rectangle((0, 0, n * q - 1, n * q - 1), radius=r * q, fill=fill, outline=line,
                                                 width=q if line else 0)
            im = im.resize((n, n), Image.LANCZOS)
            return [ImageTk.PhotoImage(im.crop(b), master=self.root) for b in
                    ((0, 0, r, r), (n - r, 0, n, r), (n - r, n - r, n, n), (0, n - r, r, n))]
        return self._keep(("c", r, fill, line, bg), make)

    def draw_box(self, cv, x0, y0, x1, y1, r, fill, line=None, bg=None, tags=(), bg_r=None):
        """Zaoblená plocha na plátně z obdélníků a čtyř rohů – libovolná velikost bez velkých obrázků. bg_r = co je za
        pravými rohy, když je to jiná barva než vlevo (pruh postupu přes delší pruh)."""
        bg = bg or TH.bg
        x0, y0, x1, y1 = int(x0), int(y0), int(x1), int(y1)
        if x1 <= x0 or y1 <= y0:
            return
        r = max(0, min(int(r), (x1 - x0) // 2, (y1 - y0) // 2))
        ln = line or fill
        c = self.corners(r, fill, line, bg) if r > 1 else None
        if not c:
            cv.create_rectangle(x0, y0, x1 - 1, y1 - 1, fill=fill, outline=ln, tags=tags)
            return
        if bg_r and bg_r != bg:
            cr = self.corners(r, fill, line, bg_r)
            c = [c[0], cr[1], cr[2], c[3]]
        cv.create_rectangle(x0, y0 + r, x1 - 1, y1 - 1 - r, fill=fill, outline=ln, tags=tags)
        cv.create_rectangle(x0 + r, y0, x1 - 1 - r, y1 - 1, fill=fill, outline=ln, tags=tags)
        cv.create_rectangle(x0 + 1, y0 + r, x1 - 2, y1 - 1 - r, fill=fill, outline=fill, tags=tags)
        cv.create_rectangle(x0 + r, y0 + 1, x1 - 1 - r, y1 - 2, fill=fill, outline=fill, tags=tags)
        for im, x, y, an in zip(c, (x0, x1, x1, x0), (y0, y0, y1, y1), ("nw", "ne", "se", "sw")):
            cv.create_image(x, y, image=im, anchor=an, tags=tags)

    def accent_box(self, cv, x0, y0, x1, y1, r, fill, line, edge, bg=None, tags=()):
        """Karta s barevným levým okrajem (stav převodu, pruh se stavem) – jako border-left ve webu."""
        bg = bg or TH.bg
        x0, y0, x1, y1 = int(x0), int(y0), int(x1), int(y1)
        self.draw_box(cv, x0, y0, x1, y1, r, fill, line, bg, tags)
        h, e = y1 - y0, self.px(4)
        w = int(r) + e + 2
        if not _HAS_PIL_TK:
            cv.create_rectangle(x0, y0, x0 + e, y1 - 1, fill=edge, outline=edge, tags=tags)
            return

        def make():
            q = 4
            im = Image.new("RGB", (w * 3 * q, h * q), bg)
            dr = ImageDraw.Draw(im)
            dr.rounded_rectangle((0, 0, w * 3 * q - 1, h * q - 1), radius=r * q, fill=edge)
            dr.rounded_rectangle((e * q, 0, w * 3 * q - 1, h * q - 1), radius=max(1, r - e // 2) * q, fill=line or fill)
            dr.rounded_rectangle((e * q, q, w * 3 * q - 1, h * q - 1 - q), radius=max(1, r - e // 2 - 1) * q, fill=fill)
            return ImageTk.PhotoImage(im.resize((w * 3, h), Image.LANCZOS).crop((0, 0, w, h)), master=self.root)
        cv.create_image(x0, y0, image=self._keep(("a", w, h, r, fill, line, edge, bg), make), anchor="nw", tags=tags)

    def chip(self, cv, x, y, text, kind="slate", icon=None, h=20, mono=False, bg=None, tags=()):
        """Štítek na plátně; y = střed. Vrátí jeho pravý okraj."""
        bg = bg or TH.card
        fill, line, fg = TH.chip[kind]
        tag = kind == "tag"
        f = self.font(10 if tag else 11, "normal" if tag else "bold", mono or tag)
        pad, gap, hh = self.px(6 if tag else 7), self.px(4), self.px(h)
        ic = self.icon(icon, fg, 12) if icon else None
        iw = (self.px(12) + gap) if ic else 0
        w = pad * 2 + iw + f.measure(text)
        y0 = int(y - hh / 2)
        im = self.box(w, hh, self.px(4 if tag else 6), fill, line, bg)
        if im:
            cv.create_image(x, y0, image=im, anchor="nw", tags=tags)
        else:
            cv.create_rectangle(x, y0, x + w - 1, y0 + hh - 1, fill=fill, outline=line, tags=tags)
        if ic:
            cv.create_image(x + pad, y, image=ic, anchor="w", tags=tags)
        cv.create_text(x + pad + iw, y, text=text, fill=fg, font=f, anchor="w", tags=tags)
        return x + w

    def pill(self, cv, x, y, text, kind, bg=None, tags=()):
        """Stav spojení v hlavičce: oválný štítek s tečkou. Vrátí pravý okraj."""
        bg = bg or TH.head
        fill, line, fg = TH.chip[kind]
        f, hh, d = self.font(12, "bold"), self.px(26), self.px(8)
        w = self.px(12) * 2 + self.px(15) + f.measure(text)
        im = self.box(w, hh, hh, fill, line, bg)
        if im:
            cv.create_image(x, y - hh // 2, image=im, anchor="nw", tags=tags)
        else:
            cv.create_rectangle(x, y - hh // 2, x + w - 1, y - hh // 2 + hh - 1, fill=fill, outline=line, tags=tags)
        di = self.box(d, d, d, fg, None, fill)
        if di:
            cv.create_image(x + self.px(12), y, image=di, anchor="w", tags=tags)
        else:
            cv.create_rectangle(x + self.px(12), y - d // 2, x + self.px(12) + d, y + d // 2, fill=fg, outline=fg, tags=tags)
        cv.create_text(x + self.px(27), y, text=text, fill=fg, font=f, anchor="w", tags=tags)
        return x + w

    def bar(self, cv, x0, y0, x1, h, frac, color, track, bg=None, tags=(), frac2=None, color2=None):
        """Pruh postupu se zaoblenými konci; frac2 = delší pruh pod ním (celý počítač u vytížení)."""
        bg = bg or TH.card
        self.draw_box(cv, x0, y0, x1, y0 + h, h // 2, track, None, bg, tags)
        full, under, end = x1 - x0, track, 0
        for fr, col in ((frac2, color2), (frac, color)):
            if not fr or fr <= 0:
                continue
            w = min(full, max(h, int(full * min(1.0, fr))))
            self.draw_box(cv, x0, y0, x0 + w, y0 + h, h // 2, col, None, bg, tags,
                          bg_r=bg if w >= full else (under if w < end else track))
            under, end = col, w

    # ---- bublina s nápovědou
    def tip_show(self, w, text: str, delay: int = 450):
        self.tip_hide()
        if not text:
            return

        def _open():
            self._tip_job = None
            try:
                if not w.winfo_exists():
                    return
                t = tk.Toplevel(w)
                t.overrideredirect(True)
                t.attributes("-topmost", True)
                fr = tk.Frame(t, bg=TH.tip_bg, highlightbackground=TH.tip_line, highlightthickness=1)
                fr.pack()
                tk.Label(fr, text=text, bg=TH.tip_bg, fg=TH.text2, font=self.font(11), justify="left",
                         wraplength=self.px(340)).pack(padx=self.px(10), pady=self.px(6))
                t.update_idletasks()
                x = w.winfo_rootx() + w.winfo_width() // 2 - t.winfo_reqwidth() // 2
                y = w.winfo_rooty() + w.winfo_height() + self.px(6)
                if y + t.winfo_reqheight() > w.winfo_screenheight() - 4 and w.winfo_rooty() > t.winfo_reqheight():
                    y = w.winfo_rooty() - t.winfo_reqheight() - self.px(6)
                t.geometry(f"+{x}+{y}")
                self._tip = t
            except tk.TclError:
                pass
        self._tip_w = w
        self._tip_job = w.after(delay, _open)

    def tip_hide(self):
        j, self._tip_job = self._tip_job, None
        t, self._tip = self._tip, None
        try:
            if j:
                self._tip_w.after_cancel(j)
            if t is not None:
                t.destroy()
        except tk.TclError:
            pass


class _UiBase(tk.Canvas):
    """Ovládací prvek kreslený na plátně: klepnutí, mezerník a Enter, rámeček při přechodu klávesou Tab, bublina."""

    def __init__(self, parent, ui, bg=None, tip=""):
        self.ui, self.bgc, self.tip = ui, bg or str(parent.cget("bg")), tip
        self.enabled, self.hover, self.focus_on = True, False, False
        super().__init__(parent, width=1, height=1, bg=self.bgc, bd=0, highlightthickness=0, takefocus=1)
        self.bind("<Enter>", lambda e: self._hover(True))
        self.bind("<Leave>", lambda e: self._hover(False))
        self.bind("<FocusIn>", lambda e: self._focus(True))
        self.bind("<FocusOut>", lambda e: self._focus(False))
        self.bind("<Destroy>", lambda e: self._gone())

    def _hover(self, v):
        self.hover = v
        self.draw()
        if self.tip and v:
            self.ui.tip_show(self, self.tip)
        elif not v:
            self.ui.tip_hide()

    def _focus(self, v):
        self.focus_on = v
        self.draw()

    def _gone(self):
        if self.ui._tip_w is self:
            self.ui.tip_hide()

    def draw(self):
        raise NotImplementedError


class _VarBound:
    """Prvek navázaný na proměnnou Tk: změna odjinud (Manager, jiná část okna) ho překreslí."""

    def _bind_var(self, var):
        self.var = var
        self._tr = var.trace_add("write", lambda *a: self.draw()) if var is not None else None

    def _unbind_var(self):
        if self.var is not None and self._tr:
            try:
                self.var.trace_remove("write", self._tr)
            except tk.TclError:
                pass
            self._tr = None


class UiButton(_UiBase):
    """Tlačítko webu (.hb-btn). set(text=, icon=, kind=, enabled=, tip=) překreslí. size: m 32 / s 26 bodů."""

    def __init__(self, parent, ui, text="", icon=None, kind="sec", size="m", command=None, tip="", enabled=True, caret=False, bg=None):
        super().__init__(parent, ui, bg, tip)
        self.text, self.icon, self.kind, self.size, self.command = text, icon, kind, size, command
        self.enabled, self.caret = enabled, caret
        self.bind("<ButtonRelease-1>", self._click)
        self.bind("<space>", self._key)
        self.bind("<Return>", self._key)
        self.draw()

    def _click(self, e):
        if self.enabled and self.command and 0 <= e.x <= self.winfo_width() and 0 <= e.y <= self.winfo_height():
            self.ui.tip_hide()
            self.command()

    def _key(self, _e):
        if self.enabled and self.command:
            self.command()
        return "break"

    def set(self, **kw):
        ch = False
        for k, v in kw.items():
            if getattr(self, k) != v:
                setattr(self, k, v)
                ch = ch or k not in ("command", "tip")
        if ch:
            self.draw()

    def draw(self):
        ui, small = self.ui, self.size == "s"
        fill, line, fg, hfill, hline, hfg = TH.btn[self.kind]
        if self.hover and self.enabled:
            fill, line, fg = hfill, hline, hfg
        if not self.enabled:
            fill = ui_mix(fill, self.bgc, 0.45) if fill else None
            line = ui_mix(line, self.bgc, 0.45) if line else None
            fg = ui_mix(fg, self.bgc, 0.45)
        if self.focus_on and self.enabled:
            line = TH.accent
        h, f, isz, gap = ui.px(26 if small else 32), ui.font(11 if small else 12, "bold"), ui.px(14 if small else 16), ui.px(6)
        ic = ui.icon(self.icon, fg, 14 if small else 16) if self.icon else None
        only = bool(self.icon) and not self.text
        pad = ui.px(9 if small else 12)
        tw, cw = f.measure(self.text) if self.text else 0, ui.px(12) if self.caret else 0
        w = h if only else pad * 2 + tw + ((isz + gap) if self.icon else 0) + ((cw + gap) if cw else 0)
        self.config(width=w, height=h, cursor="hand2" if self.enabled else "arrow")
        self.delete("all")
        im = ui.box(w, h, ui.px(6 if small else 8), fill, line, self.bgc)
        if im:
            self.create_image(0, 0, image=im, anchor="nw")
        elif fill or line:
            self.create_rectangle(0, 0, w - 1, h - 1, fill=fill or self.bgc, outline=line or fill)
        x = (w - isz) // 2 if only else pad
        if self.icon:
            self.create_image(x, h // 2, image=ic, anchor="w")
            x += isz + gap
        if self.text:
            self.create_text(x, h // 2, text=self.text, fill=fg, font=f, anchor="w")
            x += tw + gap
        if cw:
            self.create_image(x, h // 2, image=ui.icon("chevron-down", fg, 12, 2.5), anchor="w")


class UiSwitch(_UiBase, _VarBound):
    """Přepínač webu (.hb-sw) navázaný na proměnnou (BooleanVar); command(hodnota) po přepnutí uživatelem."""

    def __init__(self, parent, ui, var, command=None, intake=False, size=1.0, bg=None, tip="", enabled=True):
        super().__init__(parent, ui, bg, tip)
        self.command, self.intake, self.k, self.enabled = command, intake, size, enabled
        self._bind_var(var)
        self.bind("<ButtonRelease-1>", self._toggle)
        self.bind("<space>", self._toggle)
        self.bind("<Return>", self._toggle)
        self.draw()

    def _gone(self):
        self._unbind_var()
        super()._gone()

    def _toggle(self, _e=None):
        if self.enabled:
            v = not bool(self.var.get())
            self.var.set(v)
            if self.command:
                self.command(v)
        return "break"

    def draw(self):
        ui, on = self.ui, bool(self.var.get())
        w, h = ui.px(36 * self.k), ui.px(20 * self.k)
        tr, kn = (TH.sw_intake if self.intake else TH.sw_on) if on else TH.sw_off, TH.knob
        if not self.enabled:
            tr, kn = ui_mix(tr, self.bgc, 0.45), ui_mix(kn, self.bgc, 0.45)
        m = ui.px(3 * self.k)
        d = h - 2 * m
        x = w - m - d if on else m
        self.config(width=w, height=h, cursor="hand2" if self.enabled else "arrow")
        self.delete("all")
        im, kb = ui.box(w, h, h, tr, TH.accent if self.focus_on else None, self.bgc), ui.box(d, d, d, kn, None, tr)
        if im and kb:
            self.create_image(0, 0, image=im, anchor="nw")
            self.create_image(x, m, image=kb, anchor="nw")
        else:
            self.create_rectangle(0, 0, w - 1, h - 1, fill=tr, outline=tr)
            self.create_rectangle(x, m, x + d, m + d, fill=kn, outline=kn)


class UiSegment(_UiBase, _VarBound):
    """Přepínač z několika možností (.hb-seg) navázaný na proměnnou. options = [(hodnota, text)]."""

    def __init__(self, parent, ui, options, var, command=None, bg=None):
        super().__init__(parent, ui, bg)
        self.options, self.command, self.hot, self._x = [tuple(o) for o in options], command, None, []
        self._bind_var(var)
        self.bind("<Motion>", lambda e: self._set_hot(self._at(e.x) if self.enabled else None))
        self.bind("<ButtonRelease-1>", self._click)
        self.bind("<Left>", lambda e: self._step(-1))
        self.bind("<Right>", lambda e: self._step(1))
        self.draw()

    def _gone(self):
        self._unbind_var()
        super()._gone()

    def _hover(self, v):
        if not v:
            self.hot = None
        super()._hover(v)

    def _at(self, x):
        return next((i for i, (a, b) in enumerate(self._x) if a <= x < b), None)

    def _set_hot(self, i):
        if i != self.hot:
            self.hot = i
            self.draw()

    def _pick(self, i):
        v = self.options[i][0]
        if v != self.var.get():
            self.var.set(v)
            if self.command:
                self.command(v)

    def _click(self, e):
        i = self._at(e.x)
        if self.enabled and i is not None:
            self._pick(i)

    def _step(self, d):
        vals = [o[0] for o in self.options]
        i = vals.index(self.var.get()) if self.var.get() in vals else 0
        if self.enabled:
            self._pick(max(0, min(len(vals) - 1, i + d)))
        return "break"

    def draw(self):
        ui, cur = self.ui, self.var.get()
        h, m, pad, f = ui.px(32), ui.px(3), ui.px(12), ui.font(12, "bold")
        xs, x = [], m
        for o in self.options:
            w = pad * 2 + f.measure(o[1])
            xs.append((x, x + w))
            x += w + ui.px(2)
        full = x - ui.px(2) + m
        self._x = xs
        self.config(width=full, height=h, cursor="hand2" if self.enabled else "arrow")
        self.delete("all")
        ui.draw_box(self, 0, 0, full, h, ui.px(8), TH.bg, TH.accent if self.focus_on else TH.seg_line, self.bgc)
        for i, (o, (a, b)) in enumerate(zip(self.options, xs)):
            on = o[0] == cur
            fill = TH.accent_fill if on else (TH.seg_hot if i == self.hot else None)
            fg = TH.on_fill if on else (TH.text if i == self.hot else TH.seg_off)
            if fill:
                ui.draw_box(self, a, m, b, h - m, ui.px(6), fill, None, TH.bg)
            self.create_text(a + pad, h // 2, text=o[1], fill=fg, font=f, anchor="w")


class UiEntry(tk.Canvas):
    """Textové pole se zaobleným rámečkem (.hb-field)."""

    def __init__(self, parent, ui, var, bg=None, on_return=None):
        self.ui, self.bgc, self.h, self.var = ui, bg or str(parent.cget("bg")), ui.px(32), var
        super().__init__(parent, height=self.h, width=ui.px(120), bg=self.bgc, bd=0, highlightthickness=0)
        self.ent = tk.Entry(self, textvariable=var, bd=0, relief="flat", highlightthickness=0, bg=TH.field, fg=TH.strong,
                            insertbackground=TH.strong, selectbackground=TH.select, selectforeground=TH.on_fill, font=ui.font(12))
        self.win = self.create_window(ui.px(10), self.h // 2, window=self.ent, anchor="w")
        self.line = TH.field_line
        self.bind("<Configure>", self._draw)
        self.bind("<Button-1>", lambda e: self.ent.focus_set())
        self.ent.bind("<FocusIn>", lambda e: self._frame(TH.accent))
        self.ent.bind("<FocusOut>", lambda e: self._frame(TH.field_line))
        if on_return:
            self.ent.bind("<Return>", lambda e: on_return())

    def _frame(self, c):
        self.line = c
        self._draw()

    def _draw(self, _e=None):
        w = max(1, self.winfo_width())
        self.delete("bx")
        self.ui.draw_box(self, 0, 0, w, self.h, self.ui.px(8), TH.field, self.line, self.bgc, tags=("bx",))
        self.tag_lower("bx")
        self.itemconfig(self.win, width=max(1, w - 2 * self.ui.px(10)))


class UiCard(tk.Canvas):
    """Karta webu (.hb-card): rámeček se zaoblenými rohy a vnitřní rám body."""

    def __init__(self, parent, ui, pad=16, fill=None, line=None, expand=False):
        self.ui, self.fill, self.line, self.expand = ui, fill or TH.card, line or TH.line, expand
        self.bgc, self.pad = str(parent.cget("bg")), ui.px(pad)
        super().__init__(parent, bg=self.bgc, bd=0, highlightthickness=0, height=ui.px(40), width=ui.px(100))
        self.body = tk.Frame(self, bg=self.fill)
        self.win = self.create_window(self.pad, self.pad, window=self.body, anchor="nw")
        self.bind("<Configure>", self._draw)
        self.body.bind("<Configure>", self._fit)

    def _fit(self, _e=None):
        h = self.body.winfo_reqheight() + 2 * self.pad
        if not self.expand and int(float(self.cget("height"))) != h:
            self.config(height=h)

    def _draw(self, _e=None):
        w, h = self.winfo_width(), self.winfo_height()
        self.delete("bx")
        self.ui.draw_box(self, 0, 0, w, h, self.ui.px(12), self.fill, self.line, self.bgc, tags=("bx",))
        self.tag_lower("bx")
        kw = {"width": max(1, w - 2 * self.pad)}
        if self.expand:
            kw["height"] = max(1, h - 2 * self.pad)
        self.itemconfig(self.win, **kw)


class UiScroll(tk.Frame):
    """Posuvná oblast s tenkým posuvníkem jako na webu. Obsah patří do self.body (rám), nebo se kreslí na self.cv.
    Kolečko myši obsluhuje okno (WorkerWindow._wheel) podle toho, nad čím je ukazatel."""

    def __init__(self, parent, ui, canvas_only=False):
        bg = str(parent.cget("bg"))
        super().__init__(parent, bg=bg)
        self.ui = ui
        self.cv = tk.Canvas(self, bg=bg, bd=0, highlightthickness=0, yscrollincrement=1)
        self.cv.pack(side="left", fill="both", expand=True)
        self.th = tk.Canvas(self, width=ui.px(8), bg=bg, bd=0, highlightthickness=0)
        self._shown, self._f, self._drag, self.body = False, (0.0, 1.0), None, None
        self.cv.configure(yscrollcommand=self._set)
        self.th.bind("<Configure>", lambda e: self._thumb())
        self.th.bind("<Button-1>", self._down)
        self.th.bind("<B1-Motion>", self._move)
        if not canvas_only:
            self.body = tk.Frame(self.cv, bg=bg)
            win = self.cv.create_window(0, 0, window=self.body, anchor="nw")
            self.body.bind("<Configure>", lambda e: self.cv.configure(scrollregion=(0, 0, 1, self.body.winfo_reqheight())))
            self.cv.bind("<Configure>", lambda e: self.cv.itemconfig(win, width=e.width))

    def by(self, d):
        if self._shown:
            self.cv.yview_scroll(int(d * self.ui.s), "units")

    def _set(self, a, b):
        a, b = float(a), float(b)
        self._f = (a, b)
        need = b - a < 0.999
        if need != self._shown:
            self._shown = need
            if need:
                self.th.pack(side="right", fill="y", padx=(self.ui.px(4), 0))
            else:
                self.th.pack_forget()
        self._thumb()

    def _thumb(self):
        if not self._shown:
            return
        self.th.delete("all")
        h, w = self.th.winfo_height(), self.ui.px(6)
        a, b = self._f
        y0, y1 = int(a * h), max(int(b * h), int(a * h) + self.ui.px(24))
        self.ui.draw_box(self.th, 1, y0, 1 + w, min(h, y1), w // 2, TH.thumb, None, str(self.th.cget("bg")))

    def _down(self, e):
        a, b = self._f
        h = max(1, self.th.winfo_height())
        if not a * h <= e.y <= b * h:
            self.cv.yview_moveto(max(0.0, e.y / h - (b - a) / 2))
        self._drag = (e.y, self._f[0])

    def _move(self, e):
        if self._drag:
            self.cv.yview_moveto(max(0.0, self._drag[1] + (e.y - self._drag[0]) / max(1, self.th.winfo_height())))


class UiWindow:
    """Společné pro okno workeru (WorkerWindow) a okno prvního spuštění (FirstRunWindow): popisky, řádky nastavení, nabídky,
    dotazy a kolečko myši. Potomek nastaví root (okno), ui (UiKit), _flash (místa pro „Uloženo“) a _dlg (otevřený dotaz)."""

    def visible(self) -> bool:
        try:
            return bool(self.root.winfo_viewable())
        except tk.TclError:
            return False

    def _label(self, parent, text="", size=12, weight="normal", fg=None, **kw):
        return tk.Label(parent, text=text, bd=0, padx=0, pady=0, highlightthickness=0, bg=str(parent.cget("bg")),
                        fg=fg or TH.text, font=self.ui.font(size, weight), **kw)

    def _cv(self, parent, w, h, **kw):
        return tk.Canvas(parent, width=self.ui.px(w), height=self.ui.px(h), bg=str(parent.cget("bg")), bd=0, highlightthickness=0, **kw)

    def _menu(self, btn, items, current, pick):
        """Rozbalovací nabídka pod tlačítkem: items = [(hodnota, text)]."""
        m = tk.Menu(self.root, tearoff=0, bg=TH.menu_bg, fg=TH.menu_t, activebackground=TH.menu_on, activeforeground=TH.menu_on_t,
                    font=self.ui.font(12), bd=0, relief="flat")
        for v, t in items:
            m.add_command(label=("✓  " if v == current else "     ") + t, command=lambda v=v: pick(v))
        try:
            m.tk_popup(btn.winfo_rootx(), btn.winfo_rooty() + btn.winfo_height() + self.ui.px(2))
        finally:
            m.grab_release()

    def _wheel(self, e):
        d = {4: -60.0, 5: 60.0}.get(getattr(e, "num", 0), -getattr(e, "delta", 0) / 2.0)
        try:
            w = self.root.winfo_containing(e.x_root, e.y_root)
        except (KeyError, tk.TclError):
            return
        while w is not None and not isinstance(w, UiScroll):
            w = getattr(w, "master", None)
        if w is not None and self._dlg is None:
            w.by(d)

    def _wrap(self, lbl, parent, take=0):
        """Text se zalamuje podle šířky rámu parent (take = kolik bodů z ní zabírá něco jiného)."""
        def _fit(_e=None):
            try:
                lbl.config(wraplength=max(self.ui.px(120), parent.winfo_width() - (take() if callable(take) else take)))
            except tk.TclError:
                pass
        parent.bind("<Configure>", _fit, add="+")
        return lbl

    def _row(self, b, title, sub, make, first=False, key=""):
        """Řádek nastavení: vlevo název a vysvětlení, vpravo prvek (make(rám) → prvek); key = kde se ukáže „Uloženo“."""
        px = self.ui.px
        if not first:
            tk.Frame(b, bg=TH.row_line, height=1).pack(fill="x", pady=(px(10), 0))
        r = tk.Frame(b, bg=TH.card)
        r.pack(fill="x", pady=(px(10), 0))
        w = make(r)
        w.pack(side="right", anchor="center")
        sv = tk.Canvas(r, width=1, height=px(20), bg=TH.card, bd=0, highlightthickness=0)
        sv.pack(side="right", padx=px(8))
        if key:
            self._flash[key] = sv
        l = tk.Frame(r, bg=TH.card)
        l.pack(side="left", fill="x", expand=True, padx=(0, px(6)))
        self._label(l, title, 12, "bold", TH.label).pack(anchor="w")
        s = self._wrap(self._label(l, sub, 11, fg=TH.muted, justify="left"), l)
        if sub:
            s.pack(anchor="w")
        return w, s

    def dialog(self, title, text, buttons, icon="alert", tone="warn", check=None, focus=-1):
        """Dotaz uprostřed ztmaveného okna. buttons = [(text, ikona, druh, funkce nebo None)] zprava; focus = které se
        stiskne klávesou Enter (výchozí poslední = bezpečná volba), Esc a křížek dotaz jen zavřou. check = (text, proměnná)
        je přepínač pod textem."""
        ui, px = self.ui, self.ui.px
        self.close_dialog()
        back = self._grab()
        ov = self._dlg = tk.Canvas(self.root, bg=TH.shade, bd=0, highlightthickness=0)
        ov.place(relx=0, rely=0, relwidth=1, relheight=1)
        ov.bind("<Button-1>", lambda e: "break")
        if back is not None:
            self._dlg_img = back
            ov.create_image(0, 0, image=back, anchor="nw")
        width = min(px(470), max(px(300), self.root.winfo_width() - px(40)))
        k = UiCard(ov, ui, pad=20, line=TH.dialog_line)
        k.place(relx=.5, rely=.5, anchor="center", width=width)
        b = k.body
        h = tk.Frame(b, bg=TH.card)
        h.pack(fill="x")
        UiButton(h, ui, icon="x", kind="mute", size="s", command=self.close_dialog).pack(side="right")
        c = self._cv(h, 26, 24)
        c.pack(side="left")
        c.create_image(0, px(12), image=ui.icon(icon, {"warn": TH.warn, "err": TH.err}.get(tone, TH.accent), 20), anchor="w")
        self._label(h, title, 15, "bold", wraplength=width - px(120), justify="left").pack(side="left", padx=(px(4), 0))
        self._label(b, text, 12, fg=TH.text2, justify="left", wraplength=width - px(42)).pack(anchor="w", pady=(px(10), 0))
        if check:
            r = tk.Frame(b, bg=TH.card)
            r.pack(anchor="w", pady=(px(12), 0))
            UiSwitch(r, ui, check[1], size=.9).pack(side="left")
            self._label(r, check[0], 12, fg=TH.text2).pack(side="left", padx=px(8))
        r = tk.Frame(b, bg=TH.card)
        r.pack(fill="x", pady=(px(16), 0))
        made = []
        for t, ic, kind, fn in buttons:
            def _go(fn=fn):
                self.close_dialog()
                if fn:
                    fn()
            made.append(UiButton(r, ui, t, icon=ic, kind=kind, command=_go))
            made[-1].pack(side="right", padx=(px(8), 0))
        self.root.bind("<Escape>", lambda e: self.close_dialog())
        made[focus].focus_set()
        return ov

    def close_dialog(self):
        d, self._dlg = self._dlg, None
        self._dlg_img = None
        if d is not None:
            self.root.unbind("<Escape>")
            try:
                d.destroy()
            except tk.TclError:
                pass

    def _grab(self):
        """Ztmavený obraz okna pod dotaz. Když ho nejde získat, nebo okno něco překrývá (rohy nemají barvu hlavičky),
        zůstane jednobarevné tmavé pozadí."""
        if not _HAS_PIL_TK or not self.visible():
            return None
        try:
            from PIL import ImageGrab
            self.ui.tip_hide()
            self.root.update_idletasks()
            x, y, w, h = self.root.winfo_rootx(), self.root.winfo_rooty(), self.root.winfo_width(), self.root.winfo_height()
            im = ImageGrab.grab((x, y, x + w, y + h), **({"all_screens": True} if os.name == "nt" else {})).convert("RGB")
            want = tuple(int(TH.head[i:i + 2], 16) for i in (1, 3, 5))
            for p in ((2, 2), (w - 3, 2), (2, h - 3), (w - 3, h - 3)):
                if im.size != (w, h) or max(abs(a - b) for a, b in zip(im.getpixel(p), want)) > 12:
                    return None
            dim = .5 if TH.name == "light" else .34
            return ImageTk.PhotoImage(im.point(lambda v: int(v * dim)), master=self.root)
        except Exception:
            return None


def apply_windows_titlebar(tk_win):
    """Titulkový pruh Windows v barvě hlavičky okna (bere ji z palety okna): tmavý, ve světlém tématu světlý."""
    def _bgr(c):
        return int(c[5:7] + c[3:5] + c[1:3], 16)
    try:
        tk_win.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(tk_win.winfo_id()) or tk_win.winfo_id()
        dark_v = ctypes.c_int(0 if TH.name == "light" else 1)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(dark_v), ctypes.sizeof(dark_v))
        ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 19, ctypes.byref(dark_v), ctypes.sizeof(dark_v))
        cap_col = ctypes.c_int(_bgr(TH.head))
        ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 35, ctypes.byref(cap_col), ctypes.sizeof(cap_col))
        txt_col = ctypes.c_int(_bgr(TH.text))
        ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 36, ctypes.byref(txt_col), ctypes.sizeof(txt_col))
    except Exception:
        pass


def _top_hwnd(tk_win):
    return ctypes.windll.user32.GetParent(tk_win.winfo_id()) or tk_win.winfo_id()


# ==============================================================================
# PRVNÍ SPUŠTĚNÍ (2.19.0-dev.2: ve stylu okna workeru)
# ==============================================================================
PY_PACKAGES = (("requests", "requests"), ("psutil", "psutil"), ("PIL", "pillow"))      # modul, název pro pip


def _missing_py_packages() -> list:
    return [pkg for mod, pkg in PY_PACKAGES if importlib.util.find_spec(mod) is None]


def _install_py_packages(py_exe: str, step=lambda frac, line: None) -> bool:
    """Doinstaluje součásti Pythonu (pip). step(podíl 0–1, řádek výpisu) = průběh. True = worker může běžet (bez psutil nebo
    Pillow jen něco neukáže, bez requests ne)."""
    flags = 0x08000000 if os.name == "nt" else 0
    pkgs = [pkg for _, pkg in PY_PACKAGES]
    step(.08, "")
    try:
        subprocess.run([py_exe, "-m", "ensurepip", "--upgrade"], creationflags=flags, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, timeout=180)
    except Exception:
        pass
    for extra in ([], ["--user"]):                       # Python pro všechny uživatele nemusí jít měnit → jen pro tohoto
        frac = .25
        try:
            proc = subprocess.Popen([py_exe, "-m", "pip", "install", *extra, "--disable-pip-version-check", *pkgs],
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                                    errors="replace", creationflags=flags)
            for raw in proc.stdout:
                line = raw.strip()
                if line:
                    frac = .92 if line.startswith("Installing") else min(.88, frac + (.1 if "Collecting" in line else .04 if "Downloading" in line else 0))
                    step(frac, line)
            if proc.wait(timeout=300) == 0:
                break
        except Exception as ex:
            step(frac, str(ex))
    importlib.invalidate_caches()
    try:                                                 # složka balíčků uživatele nemusela při startu existovat
        import site
        user_dir = site.getusersitepackages()
        if os.path.isdir(user_dir) and user_dir not in sys.path:
            site.addsitedir(user_dir)
    except Exception:
        pass
    return "requests" not in _missing_py_packages()


class FirstRunWindow(UiWindow):
    """Jedno okno, ve kterém se podle potřeby vystřídají stránky: dotaz na druhou instalaci (ask_existing), doinstalování součástí
    Pythonu (install) a nastavení (setup). Každá funkce počká, až se uživatel rozhodne. Běží dřív než zbytek programu, bez Pillow
    má hranaté tvary; jakmile je Pillow nainstalovaný, další stránka už je celá ve stylu okna."""

    WIDTH = 760

    def __init__(self, base_dir: str, cfg_path: str, cfg: dict, py_exe: str):
        self.base_dir, self.cfg_path, self.cfg, self.py_exe = base_dir, cfg_path, cfg, py_exe
        self.packaged = os.path.basename(base_dir).lower() == "app"       # spuštěno z balíčku; přímo z repozitáře se nikam nekopíruje
        self.package_root = os.path.dirname(base_dir) if self.packaged else base_dir
        self.other_root = ""
        self._dlg = self._dlg_img = self._page = None
        self._placing = False
        self._flash, self.v, self.result, self._url_note, self._probe_n, self._probe_job = {}, {}, "", ("", ""), 0, None
        TH.use(cfg.get("ui_theme"))                       # balíček z Manageru má jeho barevné téma
        _load_pillow()
        r = self.root = tk.Tk()
        r.withdraw()
        r.configure(bg=TH.bg)
        r.resizable(False, False)
        for d in (base_dir, self.package_root, os.path.join(self.package_root, "app"), os.path.join(os.path.dirname(base_dir), "static")):
            try:
                if os.path.isfile(os.path.join(d, "hbw.ico")):
                    r.iconbitmap(os.path.join(d, "hbw.ico"))
                    break
            except tk.TclError:
                break
        r.protocol("WM_DELETE_WINDOW", self._on_close)
        r.bind_all("<MouseWheel>", self._wheel, add="+")
        self.ui = UiKit(r)

    # ------------------------------------------------------------------ okno a střídání stránek
    def _run(self, page) -> str:
        """Ukáže stránku a počká na výsledek; „exit“ = uživatel okno zavřel."""
        self._page, self.result = page, ""
        self.build()
        if not self.result:                               # na pomalém počítači se může rozhodnout už během stavby okna
            self.root.mainloop()
        return self.result or "exit"

    def _done(self, result: str):
        self.result = result
        self.root.quit()

    def destroy(self):
        self._probe_n += 1                                # odpovědi, které teprve přijdou, už nikoho nezajímají
        try:
            self.root.destroy()
        except tk.TclError:
            pass

    def build(self):
        """Postaví stránku znovu (začátek, změna jazyka). Vyplněné hodnoty zůstanou, drží je proměnné self.v."""
        self._dlg = None
        for c in self.root.winfo_children():
            c.destroy()
        ui = self.ui = UiKit(self.root)
        px = ui.px
        self.root.title(wc.T("wiz_title"))
        head = self._head = tk.Frame(self.root, bg=TH.head)
        head.pack(fill="x")
        hi = tk.Frame(head, bg=TH.head)
        hi.pack(fill="x", padx=px(18), pady=px(11))
        try:
            self._logo = tk.PhotoImage(data=wc.render_e1_logo_png_b64("W", px(40)), master=self.root)
            tk.Label(hi, bg=TH.head, bd=0, image=self._logo).pack(side="left", padx=(0, px(11)))
        except Exception:
            pass
        lang = (wc.get_worker_lang() or "en").lower()
        self.lang_btn = UiButton(hi, ui, {"cs": "CZ"}.get(lang, lang.upper()), kind="mute", size="s", caret=True, command=self._lang_menu)
        self.lang_btn.pack(side="right")
        q = tk.Frame(hi, bg=TH.head)
        q.pack(side="left")
        self._label(q, "HB Worker", 17, "bold", TH.strong).pack(anchor="w")
        if not self.cfg.get("first_run_completed"):
            self._label(q, wc.T("wiz_sub"), 11, fg=TH.muted).pack(anchor="w")
        tk.Frame(head, bg=TH.line, height=1).pack(fill="x")
        foot = self._foot = tk.Frame(self.root, bg=TH.head)
        foot.pack(side="bottom", fill="x")
        tk.Frame(foot, bg=TH.line, height=1).pack(fill="x")
        self.foot = tk.Frame(foot, bg=TH.head)
        self.foot.pack(fill="x", padx=px(18), pady=px(11))
        mid = tk.Frame(self.root, bg=TH.bg)
        mid.pack(fill="both", expand=True, padx=px(16), pady=px(12))
        self._sc = UiScroll(mid, ui)
        self._sc.pack(fill="both", expand=True)
        self._page(self._sc.body)
        self._place()

    def _place(self):
        """Výška podle obsahu, nejvýš podle obrazovky (pak se obsah posouvá). Napoprvé doprostřed obrazovky."""
        r, px = self.root, self.ui.px
        sw, sh = r.winfo_screenwidth(), r.winfo_screenheight()
        w, first = min(px(self.WIDTH), sw - 20), str(r.state()) == "withdrawn"
        self._placing = True
        try:
            if first:
                r.attributes("-alpha", 0.0)               # změřit jde až zobrazené okno; ukáže se hotové
                r.geometry(f"{w}x{px(560)}")
                r.deiconify()
            for _ in range(3):
                r.update()
            h = min(self._head.winfo_reqheight() + self._foot.winfo_reqheight() + self._sc.body.winfo_reqheight() + 2 * px(12), sh - px(70))
            x, y = ((sw - w) // 2, (sh - h) // 3) if first else (r.winfo_x(), min(r.winfo_y(), max(0, sh - h - px(60))))
            r.geometry(f"{w}x{h}+{max(0, x)}+{max(0, y)}")
            apply_windows_titlebar(r)
            r.update()
        finally:
            self._placing = False
            r.attributes("-alpha", 1.0)
        if first:
            r.attributes("-topmost", True)                # průvodce spuštěný z Průzkumníka se jinak otevře za ním
            r.after(150, lambda: r.attributes("-topmost", False))
            r.focus_force()

    def _on_close(self):
        if self._page != self._page_setup:
            self._done("exit")
            return
        self.dialog(wc.T("wiz_close_t"), wc.T("wiz_close_d"),
                    [(wc.T("wiz_close_back"), "check", "sec", None), (wc.T("wiz_close_yes"), "x", "danger", lambda: self._done("exit"))], focus=0)

    def _lang_menu(self):
        self._menu(self.lang_btn, [(str(x.get("code")), str(x.get("label"))) for x in wc.get_available_langs()], (wc.get_worker_lang() or "en").lower(), self._set_lang)

    def _set_lang(self, code: str):
        wc.set_worker_lang(code)
        self.cfg["ui_lang"] = self.cfg["lang"] = code
        self._write_cfg(self.cfg_path)
        self.build()

    def _write_cfg(self, path: str):
        try:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(self.cfg, f, indent=4, ensure_ascii=False)
        except Exception:
            pass

    def _card(self, parent, last=False):
        c = UiCard(parent, self.ui)
        c.pack(fill="x", pady=(0, 0 if last else self.ui.px(10)))
        return c.body

    def _message(self, parent, icon, title, text, color=None):
        """Karta s ikonou, nadpisem a textem (dotaz, stažení součástí)."""
        ui, px = self.ui, self.ui.px
        b = self._card(parent, last=True)
        h = tk.Frame(b, bg=TH.card)
        h.pack(fill="x")
        c = self._cv(h, 28, 24)
        c.pack(side="left")
        c.create_image(0, px(12), image=ui.icon(icon, color or TH.accent, 20), anchor="w")
        self._label(h, title, 15, "bold").pack(side="left")
        self._wrap(self._label(b, text, 12, fg=TH.text2, justify="left"), b).pack(anchor="w", pady=(px(8), 0))
        return b

    def _button(self, text, icon, kind, command, side="right", **kw):
        bt = UiButton(self.foot, self.ui, text, icon=icon, kind=kind, command=command, **kw)
        bt.pack(side=side, padx=(self.ui.px(8), 0) if side == "right" else 0)
        return bt

    # ------------------------------------------------------------------ druhá instalace na tomto počítači
    def ask_existing(self, other_root: str) -> str:
        """„open“ (otevřít stávající) | „here“ (přesto instalovat sem) | „exit“."""
        self.other_root = other_root
        return self._run(self._page_existing)

    def _page_existing(self, p):
        self._message(p, "info", wc.T("w_dup_install_title"), wc.T("w_dup_install_msg", self.other_root))
        self._button(wc.T("w_dup_install_open"), "desktop", "pri", self._open_existing).focus_set()
        self._button(wc.T("w_dup_install_here"), None, "sec", lambda: self._done("here"))
        self._button(wc.T("w_dup_install_cancel"), None, "mute", lambda: self._done("exit"), side="left")

    def _open_existing(self):
        if _launch_install(self.other_root):
            self._done("open")
        else:
            self.dialog(wc.T("w_dup_install_title"), wc.T("w_dup_open_failed", self.other_root),
                        [(wc.T("wnd_understood"), "check", "pri", lambda: self._done("exit"))], tone="err")

    # ------------------------------------------------------------------ součásti Pythonu
    def install(self) -> bool:
        """Doinstaluje chybějící součásti. False = nepovedlo se a uživatel okno zavřel."""
        self._start_install()
        return self._run(self._page_install) == "ok"

    def _start_install(self):
        st = self._inst = {"frac": .02, "shown": .02, "line": "", "state": "run"}

        def _work():
            ok = _install_py_packages(self.py_exe, lambda frac, line: st.update(frac=frac, line=line or st["line"]))
            st["state"] = "ok" if ok else "fail"
        threading.Thread(target=_work, daemon=True).start()
        self.root.after(60, self._tick_install)

    def _page_install(self, p):
        fail = self._inst["state"] == "fail"
        b = self._message(p, "alert" if fail else "download", wc.T("wiz_pkg_fail_t" if fail else "wiz_pkg_t"),
                          wc.T("wiz_pkg_fail_d" if fail else "wiz_pkg_d"), TH.warn if fail else None)
        self._bar = tk.Canvas(b, height=self.ui.px(38), width=10, bg=TH.card, bd=0, highlightthickness=0)
        self._bar.pack(fill="x", pady=(self.ui.px(14), 0))
        self._bar.bind("<Configure>", lambda e: self._draw_install())
        if fail:
            self._button(wc.T("wiz_retry"), "refresh", "pri", self._retry_install).focus_set()
        self._button(wc.T("wiz_close_yes"), "x", "sec" if fail else "mute", lambda: self._done("exit"))

    def _retry_install(self):
        self._start_install()
        self.build()

    def _draw_install(self):
        c, ui, st, w = self._bar, self.ui, self._inst, self._bar.winfo_width()
        c.delete("all")
        ui.bar(c, 0, 0, w, ui.px(8), st["shown"], TH.warn if st["state"] == "fail" else TH.accent_fill, TH.track)
        f = ui.font(11, "normal", True)
        c.create_text(0, ui.px(27), text=ui.fit(st["line"], f, w), fill=TH.muted, font=f, anchor="w")

    def _tick_install(self):
        st = self._inst
        if self._placing:                                 # stránka se právě staví
            self.root.after(60, self._tick_install)
            return
        if st["state"] == "run":
            st["shown"] = max(st["shown"], min(st["frac"], st["shown"] + .02)) if st["shown"] < st["frac"] else min(.94, st["shown"] + .0015)
        elif st["state"] == "ok":
            st["shown"] = 1.0
        try:
            self._draw_install()
            if st["state"] == "run":
                self.root.after(60, self._tick_install)
            elif st["state"] == "ok":
                _load_pillow()
                self.root.after(250, lambda: self._done("ok"))
            else:
                self.build()                              # co se nepovedlo a Zkusit znovu
        except tk.TclError:
            pass

    # ------------------------------------------------------------------ nastavení
    def setup(self, other_root: str = "") -> str:
        """Nastavení prvního spuštění: „ok“ = worker poběží odsud, „moved“ = nainstaloval se jinam a už se spustil, „exit“."""
        c, var = self.cfg, lambda v: (tk.BooleanVar if isinstance(v, bool) else tk.StringVar)(master=self.root, value=v)
        self.other_root = other_root
        drive = (os.environ.get("SystemDrive") or "C:").rstrip("\\")
        self.default_dir = drive + "\\HBWorker\\"
        inst = (str(c.get("install_dir") or "").strip() or self.default_dir) if self.packaged else self.package_root
        if other_root and (wc.win_same_dir(inst, other_root) or wc.win_path_inside(inst, other_root)):
            # „Přesto instalovat sem“: ne do stávající instalace, ale do složky tohoto balíčku
            inst = self.package_root if not wc.win_path_inside(self.package_root, other_root) else ""
        url = str(c.get("server_url") or c.get("manager_url") or "").strip().rstrip("/")
        if url.lower() in ("auto", "http://auto", "https://auto", "none", "null"):
            url = ""
        sleep = str(c.get("sleep_prevention_mode") or "encoding")
        try:
            self.wake_ok = read_wake_timers_setting() not in ("disabled", "important_only")
        except Exception:
            self.wake_ok = True
        self.v = {"dir": var(inst), "url": var(url), "auto": var(_safe_autostart_mode(c.get("autostart_mode") or "after_login")),
                  "sleep": var(sleep if sleep in ("encoding", "always", "off") else "encoding"), "wake": var(bool(c.get("wake_check", True)) and self.wake_ok),
                  "tray": var(bool(c.get("tray_minimize", c.get("start_in_tray", True)))),
                  "desk": var(bool(c.get("desktop_shortcut", True))), "menu": var(bool(c.get("start_menu_shortcut", True)))}
        self.v["url"].trace_add("write", lambda *a: self._url_typed())
        self.root.after(50, self._probe)                  # hned na začátku ověřit adresu z balíčku, bez ní hledat v síti
        return self._run(self._page_setup)

    def _page_setup(self, p):
        ui, px, T, v = self.ui, self.ui.px, wc.T, self.v
        b = self._card(p)
        h = tk.Frame(b, bg=TH.card)
        h.pack(fill="x", pady=(0, px(5)))
        self._label(h, T("wiz_url"), 12, "bold", TH.label).pack(side="left")
        self._note_cv = tk.Canvas(h, height=px(18), width=10, bg=TH.card, bd=0, highlightthickness=0)
        self._note_cv.pack(side="left", fill="x", expand=True, padx=(px(12), 0))
        self._note_cv.bind("<Configure>", lambda e: self._draw_note())
        self._field(b, v["url"], T("wnd_find"), "search", lambda: self._probe(search=True), self._probe)
        if self.packaged:
            self._label(b, T("wiz_inst"), 12, "bold", TH.label).pack(anchor="w", pady=(px(12), px(5)))
            self._field(b, v["dir"], T("wiz_browse"), "folder", self._browse)
        b = self._card(p)
        self._first_row(b, T("wnd_auto"), T("wnd_auto_d"), lambda r: UiSegment(r, ui, [("off", T("wnd_auto_off")), ("after_login", T("wnd_auto_on"))], v["auto"]))
        self._row(b, T("wnd_sleep"), T("wnd_sleep_d"), lambda r: UiSegment(r, ui, [("encoding", T("wnd_sleep_enc")), ("always", T("wnd_sleep_always")), ("off", T("wnd_sleep_off"))], v["sleep"]))
        self._row(b, T("wnd_wake"), T("wnd_wake_d" if self.wake_ok else "wnd_wake_blocked"), lambda r: UiSwitch(r, ui, v["wake"], enabled=self.wake_ok))
        b = self._card(p, last=True)
        self._first_row(b, T("wnd_tray"), T("wnd_tray_d"), lambda r: UiSwitch(r, ui, v["tray"]))
        self._row(b, T("wiz_desk"), "", lambda r: UiSwitch(r, ui, v["desk"]))
        self._row(b, T("wiz_menu"), "", lambda r: UiSwitch(r, ui, v["menu"]))
        self._button(T("wiz_start"), "check", "pri", self._save).focus_set()
        s = tk.Canvas(self.foot, height=px(20), width=px(360), bg=TH.head, bd=0, highlightthickness=0)
        s.pack(side="left")
        s.create_image(0, px(10), image=ui.icon("check", TH.ok, 14), anchor="w")
        s.create_text(px(20), px(10), text=T("wiz_ready"), fill=TH.text2, font=ui.font(11), anchor="w")

    def _first_row(self, b, title, sub, make):
        """První řádek karty bez nadpisu – bez mezery nad ním."""
        self._row(b, title, sub, make, first=True)[0].master.pack_configure(pady=0)

    def _field(self, b, var, text, icon, command, on_return=None):
        r = tk.Frame(b, bg=TH.card)
        r.pack(fill="x")
        UiButton(r, self.ui, text, icon=icon, command=command).pack(side="right", padx=(self.ui.px(8), 0))
        UiEntry(r, self.ui, var, on_return=on_return).pack(side="left", fill="x", expand=True)

    def _browse(self):
        cur = self.v["dir"].get().strip() or self.default_dir
        sel = filedialog.askdirectory(initialdir=cur if os.path.isdir(cur) else (os.path.dirname(cur.rstrip("\\/")) or "C:\\"), parent=self.root)
        if sel:
            self.v["dir"].set(os.path.abspath(sel).rstrip("\\") + "\\")

    # ---- adresa Manageru: ověřuje se sama, Najít ji hledá v síti
    def _draw_note(self):
        kind, key, *args = self._url_note
        c, ui, px = self._note_cv, self.ui, self.ui.px
        c.delete("all")
        if not key:
            return
        icon, ic, col = {"ok": ("check", TH.ok, TH.ok_t), "warn": ("alert", TH.warn, TH.warn_t)}.get(kind, ("refresh", TH.muted, TH.muted))
        c.create_image(0, px(9), image=ui.icon(icon, ic, 13), anchor="w")
        f = ui.font(11)
        c.create_text(px(18), px(9), text=ui.fit(wc.T(key, *args), f, c.winfo_width() - px(20)), fill=col, font=f, anchor="w")

    def _set_note(self, *note):
        self._url_note = note
        try:
            self._draw_note()
        except (AttributeError, tk.TclError):
            pass

    def _url_typed(self):
        """Při psaní počká na chvíli klidu a adresu ověří."""
        if self._probe_job:
            self.root.after_cancel(self._probe_job)
        self._probe_job = self.root.after(700, self._probe)

    def _probe(self, search: bool = False):
        if self._probe_job:
            self.root.after_cancel(self._probe_job)
            self._probe_job = None
        self._probe_n += 1
        n, typed, box = self._probe_n, self.v["url"].get().strip(), []
        search = search or not typed
        self._set_note("busy", "wiz_probe_search" if search else "wiz_probe_checking")

        def _work():
            url = typed
            if search:
                try:
                    url = str(wc.discover_manager_udp(timeout=2.5, prefer_bound=False)[0] or "").rstrip("/")
                except Exception:
                    url = ""
            box.append((url, *(_probe_manager_url_stdlib(url, timeout=2.5) if url else (False, ""))))

        def _wait():                                      # výsledek si vybírá okno samo – dokud se staví, vlákno by ho předat nemohlo
            if n != self._probe_n:
                return                                    # mezitím se hledá něco jiného
            if not box:
                self.root.after(60, _wait)
                return
            url, ok, ver = box[0]
            if ok:
                if url != typed:
                    self.v["url"].set(url)
                    self.root.after_cancel(self._probe_job)      # nalezená adresa je právě ověřená
                    self._probe_job = None
                self._set_note("ok", "wiz_probe_ok", ver)
            else:
                self._set_note("warn", "wiz_probe_none" if search else "wiz_probe_fail")
        threading.Thread(target=_work, daemon=True).start()
        self.root.after(60, _wait)

    # ---- uložení
    def _save(self):
        title, text = self._store()
        if title:
            self.dialog(title, text, [(wc.T("wnd_understood"), "check", "pri", None)], tone="err")

    def _copy_package(self, target: str) -> str:
        """Zkopíruje balíček do zvolené složky; vrátí její app\\."""
        app = os.path.join(target, "app")
        os.makedirs(app, exist_ok=True)
        for src_dir, dst_dir in ((self.package_root, target), (self.base_dir, app)):
            for item in os.listdir(src_dir):
                if src_dir == self.package_root and item.lower() == "app":
                    continue
                s, d = os.path.join(src_dir, item), os.path.join(dst_dir, item)
                if os.path.isdir(s):
                    shutil.copytree(s, d, dirs_exist_ok=True)
                elif os.path.isfile(s):
                    shutil.copy2(s, d)
        for s in (os.path.join(self.package_root, "Uninstall_Worker.bat"), os.path.join(self.base_dir, "Uninstall_Worker.bat")):
            if os.path.isfile(s):                         # odinstalace i přímo v kořeni instalace
                for d in (target, app):
                    try:
                        shutil.copy2(s, os.path.join(d, "Uninstall_Worker.bat"))
                    except Exception:
                        pass
                break
        return app

    def _store(self) -> tuple:
        """Uloží nastavení a případně worker nainstaluje do zvolené složky. Vrátí (nadpis, text) chyby, nebo ("", "")."""
        c, v = self.cfg, self.v
        target = os.path.abspath(v["dir"].get().strip() or self.default_dir) if self.packaged else self.package_root
        if self.other_root and (wc.win_same_dir(target, self.other_root) or wc.win_path_inside(target, self.other_root)):
            # stávající instalace: přes ni instalovat nejde (dvě kopie dohromady, nebo zamčený program)
            return wc.T("wiz_inst_err_t"), wc.T("w_dup_same_folder", self.other_root)
        base, moved = self.base_dir, False
        if os.path.normcase(target) != os.path.normcase(self.package_root):
            try:
                base, moved = self._copy_package(target), True
            except Exception as err:
                return wc.T("wiz_inst_err_t"), wc.T("wiz_inst_err", target, err)
        url = v["url"].get().strip().rstrip("/")
        if url:
            url = url if re.match(r"^https?://", url, re.IGNORECASE) else "http://" + url.lstrip("/")
            c["server_url"] = c["manager_url"] = url
        auto = _safe_autostart_mode(v["auto"].get() or "after_login")
        smb_user = str(c.get("smb_user") or c.get("smb_username") or "").strip()
        smb_pass = str(c.get("smb_pass") or c.get("smb_password") or "")
        c.update({"install_dir": target, "autostart_mode": auto, "run_on_startup": auto == "after_login", "run_before_login": auto == "before_login",
                  "smb_server": str(c.get("smb_server") or _extract_unc_host_from_paths(c.get("inputs_dir"), c.get("outputs_dir")) or "").strip(),
                  "smb_user": smb_user, "smb_username": smb_user, "smb_pass": smb_pass, "smb_password": smb_pass,
                  "desktop_shortcut": bool(v["desk"].get()), "start_menu_shortcut": bool(v["menu"].get()), "desktop_shortcut_created": True,
                  "tray_minimize": bool(v["tray"].get()), "start_in_tray": bool(v["tray"].get()),
                  "sleep_prevention_mode": v["sleep"].get(), "wake_check": bool(v["wake"].get()),
                  "first_run_completed": True, "first_run_just_completed": True})
        c["lang"] = c["ui_lang"] = wc.get_worker_lang()
        self._write_cfg(os.path.join(base, "config.json"))
        _create_or_remove_windows_shortcuts(base, c["desktop_shortcut"], c["start_menu_shortcut"])
        _apply_autostart_in_windows_early(base, self.py_exe, dict(c))
        if moved:
            try:
                exe, work_dir = _resolve_launcher_target_and_workdir(base)
                flags = 0x08000000 if os.name == "nt" else 0
                if os.path.isfile(exe) and exe.lower().endswith(".exe"):
                    subprocess.Popen([exe], cwd=work_dir, creationflags=flags)
                else:
                    pyw = os.path.join(os.path.dirname(self.py_exe), "pythonw.exe")
                    subprocess.Popen([pyw if os.path.isfile(pyw) else self.py_exe, os.path.join(base, "worker.pyw")], cwd=base, creationflags=flags)
            except Exception:
                moved = False                             # spustit se nepovedlo: worker poběží odsud
        self._done("moved" if moved else "ok")
        return "", ""


def _ensure_first_run_python_and_packages():
    """Před zbytkem programu: součásti Pythonu (requests, psutil, Pillow) a při prvním spuštění dotaz na druhou instalaci a průvodce."""
    base_dir = os.path.dirname(os.path.abspath(__file__))
    py_exe, cfg_path, cfg = _resolve_and_persist_python_exe()
    missing = _missing_py_packages()
    silent = _get_windows_session_id() == 0 or any(
        str(a).strip().startswith(("--bg-boot", "--autostart-login", "--desktop-takeover", "--restore-state="))
        for a in sys.argv[1:]
    )
    first_run_done = bool(cfg.get("first_run_completed"))
    if first_run_done and not missing:
        if not cfg.get("desktop_shortcut_created"):
            threading.Thread(
                target=_create_or_remove_windows_shortcuts,
                args=(base_dir, bool(cfg.get("desktop_shortcut", True)), bool(cfg.get("start_menu_shortcut", True))),
                daemon=True
            ).start()
            cfg["desktop_shortcut_created"] = True
            try:
                with open(cfg_path, "w", encoding="utf-8") as f:
                    json.dump(cfg, f, indent=4, ensure_ascii=False)
            except Exception:
                pass
        return
    if silent and missing:
        _install_py_packages(py_exe)                      # start s Windows nebo po aktualizaci: bez okna
        return
    if wc is None:                                        # poškozený balíček: worker_core.py teprve stáhne ensure_worker_core_module
        if missing:
            _install_py_packages(py_exe)
        return
    lang = str(cfg.get("lang") or cfg.get("ui_lang") or "").strip().lower()
    wc.set_worker_lang(lang if lang in ("cs", "en") else wc.default_ui_lang())     # bez volby jazyk Windows
    other_root = ""
    if not first_run_done and not silent:
        try:
            other_root = _find_other_install_root(base_dir)      # na jednom počítači stačí jedna instalace
        except Exception:
            other_root = ""
    win, leave = None, False
    try:
        win = FirstRunWindow(base_dir, cfg_path, cfg, py_exe)
        leave = bool(other_root) and win.ask_existing(other_root) != "here"
        leave = leave or (bool(missing) and not win.install())
        leave = leave or (not first_run_done and win.setup(other_root) != "ok")
    except Exception:
        _log_first_run_error(base_dir)                   # okno nejde ukázat: worker se spustí s výchozím nastavením
    finally:
        if win is not None:
            win.destroy()
    if leave:
        sys.exit(0)
    importlib.invalidate_caches()


def _log_first_run_error(base_dir: str):
    """Chyba okna prvního spuštění do cluster_debug.log (log programu ještě neběží)."""
    try:
        with open(os.path.join(base_dir, "cluster_debug.log"), "a", encoding="utf-8") as f:
            f.write(f"[{datetime.datetime.now():%Y-%m-%d %H:%M:%S}] First run window failed:\n{traceback.format_exc()}\n")
    except Exception:
        pass


def _selftest_ensure_packages():
    """--selftest: chybějící balíčky doinstalovat potichu (stejně jako start po aktualizaci), bez průvodce."""
    missing = [mod for mod in ("requests", "psutil", "PIL") if importlib.util.find_spec(mod) is None]
    if missing:
        py_exe = os.path.join(os.path.dirname(sys.executable), "python.exe")
        if not os.path.isfile(py_exe):
            py_exe = sys.executable
        try:
            subprocess.run([py_exe, "-m", "pip", "install", "--disable-pip-version-check", "requests", "psutil", "pillow"],
                           creationflags=0x08000000, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=300)
        except Exception:
            pass
        importlib.invalidate_caches()


if SELFTEST:
    _selftest_ensure_packages()
else:
    _ensure_first_run_python_and_packages()

import requests
try:
    import psutil
except Exception:
    psutil = None

_load_pillow()

UDP_DISCOVERY_PORT = 8383
KOFI_URL = "https://ko-fi.com/maseklab"

try:
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("MasekLab.HBCluster.Worker")
except Exception:
    pass

if getattr(sys, 'frozen', False):
    APP_ROOT_PATH = os.path.dirname(sys.executable)
else:
    APP_ROOT_PATH = os.path.dirname(os.path.abspath(__file__))

BIN_DIR = os.path.join(APP_ROOT_PATH, "bin")   # nástroje se spouštějí vždy celou cestou ze složky sady (PATH ne)
GEN_MARKER_FILE = os.path.join(BIN_DIR, ".binary_generation")
CORE_FILE_PATH = os.path.join(APP_ROOT_PATH, "worker_core.py")

CONFIG_FILE = os.path.join(APP_ROOT_PATH, "config.json")
IPC_STATE_FILE = os.path.join(APP_ROOT_PATH, ".worker_instance.json")
IPC_CMD_FILE = os.path.join(APP_ROOT_PATH, ".worker_ipc_cmd.json")


def get_current_windows_session_id() -> int:
    return _get_windows_session_id()


def acquire_worker_single_instance_mutex():
    try:
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
        k32.CreateMutexW.restype = wintypes.HANDLE
        for m_name in ("Global\\HBClusterWorkerSingleInstance", "Local\\HBClusterWorkerSingleInstance"):
            ctypes.set_last_error(0)
            h = k32.CreateMutexW(None, False, m_name)
            if h:
                already = (ctypes.get_last_error() == 183)
                return h, already
    except Exception:
        pass
    return None, False


def release_worker_single_instance_mutex():
    h = globals().get("_SINGLE_INSTANCE_MUTEX")
    globals()["_SINGLE_INSTANCE_MUTEX"] = None
    if h:
        try:
            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            k32.CloseHandle.argtypes = [wintypes.HANDLE]
            k32.CloseHandle(h)
        except Exception:
            pass


def _running_worker_app_dir(own_app_dir: str) -> str:
    """App folder of the worker that holds the single-instance mutex: the registry AppDir when a worker from that
    folder is alive (its .worker_instance.json names a running PID), otherwise this copy's folder."""
    reg_app = _hbw_reg_get("AppDir")
    if not reg_app or wc is None or wc.win_same_dir(reg_app, own_app_dir):
        return own_app_dir
    try:
        with open(os.path.join(reg_app, os.path.basename(IPC_STATE_FILE)), "r", encoding="utf-8") as rf:
            pid = int((json.load(rf) or {}).get("pid") or 0)
        if pid and _is_windows_pid_alive(pid):
            return reg_app
    except Exception:
        pass
    return own_app_dir


def _show_other_copy_running(other_root: str) -> None:
    try:
        if wc is not None:
            try:
                with open(CONFIG_FILE, "r", encoding="utf-8") as cf:
                    lang = str((json.load(cf) or {}).get("lang") or "").strip().lower()
                if lang in ("cs", "en"):
                    wc.set_worker_lang(lang)
            except Exception:
                pass
        t_fn = wc.T if wc is not None else (lambda k, *a: k)
        r = tk.Tk()
        r.withdraw()
        messagebox.showinfo(t_fn("w_dup_install_title"), t_fn("w_dup_running_msg", other_root), parent=r)
        r.destroy()
    except Exception:
        pass


def unblock_smartscreen_files():
    """Odstraní NTFS ADS stream :Zone.Identifier ze všech souborů workeru a binárek."""
    try:
        del_fn = ctypes.windll.kernel32.DeleteFileW
        del_fn.argtypes = [wintypes.LPCWSTR]
        del_fn.restype = wintypes.BOOL
        scan_dirs = [APP_ROOT_PATH, BIN_DIR]
        if os.path.isdir(BIN_DIR):   # i složky sad nástrojů (bin\<sada>_…)
            scan_dirs += [os.path.join(BIN_DIR, d) for d in os.listdir(BIN_DIR) if os.path.isdir(os.path.join(BIN_DIR, d))]
        for scan_dir in scan_dirs:
            if os.path.isdir(scan_dir):
                for fn in os.listdir(scan_dir):
                    fp = os.path.join(scan_dir, fn)
                    if os.path.isfile(fp):
                        try:
                            del_fn(f"{fp}:Zone.Identifier")
                        except Exception:
                            pass
    except Exception:
        pass


if not SELFTEST:
    unblock_smartscreen_files()

DEFAULT_TEMP_DIR = os.path.join(APP_ROOT_PATH, "temp")
LOCAL_TEMP_DIR = DEFAULT_TEMP_DIR
if os.path.isfile(CONFIG_FILE):
    try:
        with open(CONFIG_FILE, "r", encoding="utf-8-sig") as _cf:
            _cd = json.load(_cf)
        if isinstance(_cd, dict):
            _t_val = str(_cd.get("temp_dir") or _cd.get("local_temp_dir") or "").strip()
            if _t_val:
                LOCAL_TEMP_DIR = _t_val
    except Exception:
        pass
try:
    os.makedirs(LOCAL_TEMP_DIR, exist_ok=True)
except Exception:
    pass
LOG_FILE = os.path.join(APP_ROOT_PATH, "cluster_debug.log")
MAX_LOG_BYTES = 2 * 1024 * 1024
KEEP_LOG_LINES = 5000

# Nástroje ze sady od Manageru: každá sada ve vlastní složce bin\<sada>_<otisk>_g<generace> (2.15.0-dev.7) – viz TOOLS.
# Přímo v bin\ jsou jen ze starších verzí a z balíčku workeru; při startu je TOOLS.load() převezme do složky sady.
TOOL_FILES = {"hbcli": "HandBrakeCLI.exe", "ffmpeg": "ffmpeg.exe", "ffprobe": "ffprobe.exe", "mkvpropedit": "mkvpropedit.exe",
              "mkvmerge": "mkvmerge.exe", "7z": "7z.exe", "7z_dll": "7z.dll"}
LOCAL_HB_EXE = os.path.join(BIN_DIR, "HandBrakeCLI.exe")   # jen výchozí hodnota, dokud worker nemá sadu (diagnostika „CHYBÍ“)
# HBWorker.exe leží v kořeni instalace (o úroveň nad app\); při spuštění přímo z repozitáře vedle worker.pyw ve workers\
LOCAL_LAUNCHER_EXE = (
    os.path.join(os.path.dirname(APP_ROOT_PATH), "HBWorker.exe")
    if os.path.basename(APP_ROOT_PATH).lower() == "app"
    else os.path.join(APP_ROOT_PATH, "HBWorker.exe")
)

MARKER_HB_MANAGER = os.path.join(BIN_DIR, ".hbcli_from_manager")
MARKER_FFMPEG_MANAGER = os.path.join(BIN_DIR, ".ffmpeg_from_manager")
MARKER_FFPROBE_MANAGER = os.path.join(BIN_DIR, ".ffprobe_from_manager")
MARKER_MKVPROPEDIT_MANAGER = os.path.join(BIN_DIR, ".mkvpropedit_from_manager")
MARKER_MKVMERGE_MANAGER = os.path.join(BIN_DIR, ".mkvmerge_from_manager")
MARKER_7Z_MANAGER = os.path.join(BIN_DIR, ".7z_from_manager")
MARKER_7Z_DLL_MANAGER = os.path.join(BIN_DIR, ".7z_dll_from_manager")
MARKER_LAUNCHER_MANAGER = os.path.join(BIN_DIR, ".launcher_from_manager")

HANDBRAKE_CLI = LOCAL_HB_EXE
FFMPEG_CLI = None
FFPROBE_CLI = None
MKVPROPEDIT_CLI = None
MKVMERGE_CLI = None
SEVENZIP_CLI = None

HB_BINARY_SOURCE = "MISSING!"
FFMPEG_BINARY_SOURCE = "MISSING!"

# Novou sadu si worker stáhne hned, i během převodů: do nové složky (spuštěný .exe se nepřepisuje); běžící převody dál
# používají nástroje, se kterými začaly (TOOLS.acquire / job_paths), starou složku worker smaže, až ji nikdo nepoužívá.
_TOOLS_SERVER_URL = ""
TOOLS = wc.ToolStore(
    BIN_DIR, TOOL_FILES, lambda tk, dst: _download_win_tool(tk, dst), gen_marker=GEN_MARKER_FILE,
    legacy_markers=(MARKER_HB_MANAGER, MARKER_FFMPEG_MANAGER, MARKER_FFPROBE_MANAGER, MARKER_MKVPROPEDIT_MANAGER,
                    MARKER_MKVMERGE_MANAGER, MARKER_7Z_MANAGER, MARKER_7Z_DLL_MANAGER))


def _tool_globals() -> dict:
    """Aktuální nástroje pro nové převody (záloha, dokud worker cesty nezveřejnil v TOOLS)."""
    return {"hbcli": HANDBRAKE_CLI, "ffmpeg": FFMPEG_CLI, "ffprobe": FFPROBE_CLI, "mkvpropedit": MKVPROPEDIT_CLI,
            "mkvmerge": MKVMERGE_CLI, "7z": SEVENZIP_CLI}


_bin_probe_cache = {}
log_file_lock = threading.Lock()
global_log_buffer = None

CREATE_NO_WINDOW = 0x08000000
BELOW_NORMAL_PRIORITY_CLASS = 0x00004000
IDLE_PRIORITY_CLASS = 0x00000040

ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001
ES_AWAYMODE_REQUIRED = 0x00000040
PROCESS_SET_INFORMATION = 0x0200
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
PROCESS_VM_READ = 0x0010

IS_AMD_CPU = "authenticamd" in os.environ.get("PROCESSOR_IDENTIFIER", "").lower()

SLEEP_GRACE_SEC = 1800   # režim spánku „Během převodu“: PC zůstane vzhůru ještě 30 min po poslední úloze


def render_tray_status_icon(bg_hex: str, border_hex: str, symbol_str: str, size: int = 32):
    """Deleguje vykreslení plnoplošné ikony (bez nožiček, 4x supersampling) na sdílené jádro worker_core."""
    return wc.render_tray_status_icon(bg_hex, border_hex, symbol_str, size)


class _TaskbarOverlay:
    """Stavový odznak v rohu tlačítka na hlavním panelu Windows (ITaskbarList3::SetOverlayIcon) – stejně jako Teams
    ukazuje počet zpráv. Velká ikona na hlavním panelu zůstává logo HB Workeru: Windows 11 změny celé ikony okna
    (WM_SETICON ICON_BIG) na hlavním panelu často neprovedly a ikona zůstala viset na starém stavu (2.12.1–2.12.3).
    Volat jen z hlavního (Tk) vlákna. Bez tlačítka na hlavním panelu (okno v trayi) volání tiše selže – po obnovení
    okna se odznak nastaví znovu (restore_from_tray -> refresh_tray_and_window_icon(force=True))."""
    _IDX_HRINIT, _IDX_SET_OVERLAY = 3, 18          # pořadí metod ve vtable ITaskbarList3

    def __init__(self):
        self._ptr = None
        self._failed = False
        self._hicon = None

    def _com(self, index, argtypes, *args):
        vtbl = ctypes.cast(self._ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
        fn = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, *argtypes)(vtbl[index])
        return fn(self._ptr, *args)

    def _ensure(self) -> bool:
        if self._ptr:
            return True
        if self._failed or os.name != "nt":
            return False
        try:
            ole32 = ctypes.windll.ole32
            ole32.CoInitialize(None)
            clsid = _guid("56FDF344-FD6D-11d0-958A-006097C9A090")   # CLSID_TaskbarList
            iid = _guid("EA1AFB91-9E28-4B86-90E9-9E9F8A5EEFAF")     # IID_ITaskbarList3
            ptr = ctypes.c_void_p()
            hr = ole32.CoCreateInstance(ctypes.byref(clsid), None, 1, ctypes.byref(iid), ctypes.byref(ptr))   # CLSCTX_INPROC_SERVER
            if hr != 0 or not ptr.value:
                self._failed = True
                return False
            self._ptr = ptr
            self._com(self._IDX_HRINIT, [])
            return True
        except Exception:
            self._failed = True
            return False

    def set(self, hwnd, hicon, description: str = "") -> None:
        """hicon=None = odznak skrýt. Předchozí odznak se uvolní až po nastavení nového."""
        if not hwnd or not self._ensure():
            if hicon:
                try:
                    ctypes.windll.user32.DestroyIcon(wintypes.HICON(hicon))
                except Exception:
                    pass
            return
        try:
            self._com(self._IDX_SET_OVERLAY, [wintypes.HWND, wintypes.HICON, wintypes.LPCWSTR],
                      wintypes.HWND(hwnd), wintypes.HICON(hicon or 0), description or None)
        except Exception:
            pass
        old, self._hicon = self._hicon, hicon
        if old and old != hicon:
            try:
                ctypes.windll.user32.DestroyIcon(wintypes.HICON(old))
            except Exception:
                pass


def write_file_log(msg):
    ts_line = f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {msg}"
    if global_log_buffer is not None:
        global_log_buffer.append(ts_line)
    with log_file_lock:
        try:
            if os.path.isfile(LOG_FILE) and os.path.getsize(LOG_FILE) > MAX_LOG_BYTES:
                with open(LOG_FILE, "r", encoding="utf-8", errors="ignore") as rf:
                    lns = rf.readlines()
                if len(lns) > KEEP_LOG_LINES:
                    with open(LOG_FILE, "w", encoding="utf-8") as wf:
                        wf.writelines(lns[-KEEP_LOG_LINES:])
            with open(LOG_FILE, "a", encoding="utf-8") as f:
                f.write(ts_line + "\n")
        except Exception:
            pass


def _bootstrap_udp_discover(port: int = UDP_DISCOVERY_PORT, timeout: float = 3.0) -> str:
    sock = None
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.settimeout(timeout)
        pkt = b"HB_DISCOVER_MANAGER_V1"
        targets = {"255.255.255.255"}
        try:
            sp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sp.connect(("8.8.8.8", 80))
            lip = sp.getsockname()[0]
            sp.close()
            pts = lip.split(".")
            if len(pts) == 4:
                targets.add(f"{pts[0]}.{pts[1]}.{pts[2]}.255")
        except Exception:
            pass
        for tip in targets:
            try:
                sock.sendto(pkt, (tip, int(port)))
            except Exception:
                pass
        data, addr = sock.recvfrom(1024)
        resp = json.loads((data or b"{}").decode("utf-8", errors="ignore"))
        if isinstance(resp, dict) and resp.get("magic") == "HB_MANAGER_HERE":
            m_port = int(resp.get("port") or port)
            return f"http://{addr[0]}:{m_port}"
    except Exception:
        pass
    finally:
        if sock:
            try:
                sock.close()
            except Exception:
                pass
    return ""


def _get_bootstrap_server_url() -> str:
    if os.path.exists(CONFIG_FILE):
        try:
            with open(CONFIG_FILE, "r", encoding="utf-8-sig") as f:
                d = json.load(f)
                srv = str(d.get("server_url") or d.get("manager_url") or "").strip().rstrip("/")
                if srv and srv.lower() not in ("auto", "http://auto", "https://auto", "none", "null"):
                    return srv
        except Exception:
            pass
    return os.getenv("MANAGER_URL", "http://localhost:8383").rstrip("/")


def _bootstrap_bound_manager_ok(resp) -> bool:
    """Před načtením worker_core: odpověď Manageru s jiným ID, než je v manager_binding.json, nepřijmout."""
    try:
        with open(os.path.join(APP_ROOT_PATH, "manager_binding.json"), "r", encoding="utf-8") as f:
            bound = str((json.load(f) or {}).get("manager_id") or "")
    except Exception:
        return True
    return (not bound) or (resp.headers.get("X-HB-Manager-Id") or "") == bound


def _bootstrap_fetch_core(srv: str) -> str:
    """worker_core.py z Manageru podle OTA manifestu (kontrola SHA-256). "" = nepovedlo se."""
    import hashlib
    rm = requests.get(f"{srv}/api/update/manifest?target=windows", headers={"Connection": "close"}, timeout=10)
    if rm.status_code != 200 or not _bootstrap_bound_manager_ok(rm):
        return ""
    ent = next((e for e in ((rm.json() or {}).get("files") or []) if isinstance(e, dict) and e.get("name") == "worker_core.py"), None)
    if not ent:
        return ""
    r = requests.get(f"{srv}/api/update/file/worker_core.py", headers={"Connection": "close"}, timeout=20)
    if r.status_code != 200 or not _bootstrap_bound_manager_ok(r):
        return ""
    if hashlib.sha256(r.content).hexdigest() != str(ent.get("sha256") or "").strip().lower():
        return ""
    return r.content.decode("utf-8-sig").lstrip("\ufeff").replace("\r\n", "\n")


def _bootstrap_fetch_locales(srv: str, loc_p: str):
    try:
        rl = requests.get(f"{srv}/locales.js", headers={"Connection": "close"}, timeout=8)
        if rl.status_code == 200 and len(rl.content) > 500 and _bootstrap_bound_manager_ok(rl):
            with open(loc_p, "w", encoding="utf-8", newline="\n") as wf:
                wf.write(rl.content.decode("utf-8-sig").lstrip("\ufeff").replace("\r\n", "\n"))
    except Exception:
        pass


def _ota_recover_interrupted_update() -> bool:
    """O1: výpadek proudu (nebo zamčený soubor) během prohazování v update_worker.bat nechá směs verzí.
    Podle otisků v update_attempt.json se to pozná: vrátí se celá předchozí verze ze záloh *.prev
    a worker se spustí znovu. Vrací True, když se obnovovalo (proces se pak sám ukončí)."""
    import hashlib
    try:
        with open(os.path.join(APP_ROOT_PATH, "update_attempt.json"), "r", encoding="utf-8") as f:
            rec = json.load(f)
        files = rec.get("files") if isinstance(rec, dict) else None
    except Exception:
        return False
    if not isinstance(files, dict) or not files or rec.get("settled"):
        return False      # některá verze už po pokusu normálně naběhla – ruční změny souborů nevracet

    def _sha(p):
        try:
            with open(p, "rb") as fh:
                return hashlib.sha256(fh.read()).hexdigest()
        except OSError:
            return ""

    cur = {n: _sha(os.path.join(APP_ROOT_PATH, n)) for n in files}
    if all(cur[n] == str((files[n] or {}).get("new") or "") for n in files):
        return False      # celá nová verze – v pořádku
    if all(cur[n] == str((files[n] or {}).get("prev") or "") for n in files):
        return False      # celá předchozí verze (aktualizace neproběhla / byla vrácena)
    for n, ent in files.items():
        prev_sha = str((ent or {}).get("prev") or "")
        if cur[n] != prev_sha and (not prev_sha or _sha(os.path.join(APP_ROOT_PATH, n + ".prev")) != prev_sha):
            write_file_log(f"[OTA] Mixed versions after an interrupted update, but backup {n}.prev is missing - leaving as is.")
            return False
    for n, ent in files.items():
        dst = os.path.join(APP_ROOT_PATH, n)
        try:
            if cur[n] != str((ent or {}).get("prev") or ""):
                shutil.copyfile(dst + ".prev", dst)
            if os.path.exists(dst + ".tmp"):
                os.remove(dst + ".tmp")
        except Exception as e:
            write_file_log(f"[OTA] Restoring {n} failed: {e}")
            return False
    if os.path.basename(APP_ROOT_PATH).lower() == "app":
        try:
            shutil.copyfile(os.path.join(APP_ROOT_PATH, "VERSION"), os.path.join(os.path.dirname(APP_ROOT_PATH), "VERSION"))
        except Exception:
            pass
    write_file_log(f"[OTA] Update to {rec.get('to')} was interrupted (mixed files) - previous version {rec.get('from')} restored, restarting.")
    try:
        subprocess.Popen([sys.executable, os.path.abspath(__file__)] + [a for a in sys.argv[1:] if a != "--selftest"],
                         cwd=APP_ROOT_PATH, creationflags=0x08000000)
    except Exception:
        return False
    return True


def ensure_worker_core_module():
    """worker_core.py je součástí balíčku (app/). Jen když chybí nebo je poškozený, stáhne se z Manageru podle
    OTA manifestu (SHA-256)."""
    os.makedirs(BIN_DIR, exist_ok=True)
    loc_p = os.path.join(APP_ROOT_PATH, "locales.js")
    while True:
        if os.path.isfile(CORE_FILE_PATH):
            try:
                with open(CORE_FILE_PATH, "r", encoding="utf-8-sig") as f:
                    compile(f.read().lstrip("\ufeff").replace("\r\n", "\n"), "worker_core.py", "exec")
                if not os.path.isfile(loc_p) and not SELFTEST:
                    _bootstrap_fetch_locales(_get_bootstrap_server_url(), loc_p)
                return
            except Exception as e:
                if SELFTEST:
                    raise
                write_file_log(f"worker_core.py is damaged ({e}) - downloading it from Manager...")
        elif SELFTEST:
            raise RuntimeError("worker_core.py is missing")
        srv = _get_bootstrap_server_url()
        try:
            write_file_log(f"Downloading shared core worker_core.py from {srv} ...")
            c_txt = _bootstrap_fetch_core(srv)
            if len(c_txt) > 1000:
                compile(c_txt, "worker_core.py", "exec")
                tmp_c = CORE_FILE_PATH + ".tmp"
                with open(tmp_c, "w", encoding="utf-8", newline="\n") as wf:
                    wf.write(c_txt)
                os.replace(tmp_c, CORE_FILE_PATH)
                _bootstrap_fetch_locales(srv, loc_p)
                write_file_log("Module worker_core.py verified (SHA-256) and saved.")
                return
            write_file_log("Manager did not provide a valid worker_core.py yet.")
        except Exception as e:
            disc = _bootstrap_udp_discover()
            if disc and disc != srv:
                try:
                    cfg = {}
                    if os.path.isfile(CONFIG_FILE):
                        with open(CONFIG_FILE, "r", encoding="utf-8-sig") as rf:
                            cfg = json.load(rf)
                    cfg["server_url"] = disc
                    with open(CONFIG_FILE, "w", encoding="utf-8") as wf:
                        json.dump(cfg, wf, indent=4)
                    write_file_log(f"UDP Discovery found Manager at {disc}")
                    continue
                except Exception:
                    pass
            write_file_log(f"Waiting for Manager ({e})...")
        time.sleep(5)


if not SELFTEST and _ota_recover_interrupted_update():
    os._exit(0)
ensure_worker_core_module()
if "worker_core" in sys.modules:
    wc = importlib.reload(sys.modules["worker_core"])
else:
    import worker_core as wc

global_log_buffer = wc.WorkerLogBuffer(maxlen=250)

# O1: jak dopadla poslední aktualizace (app/update_attempt.json). Nová verze hned zapíše PID (kdyby do 2 min
# nenaběhla, update_worker.bat ji ukončí) a po startu okna ota_ok.txt („naběhl jsem“).
OTA_START_STATE, OTA_START_REC = ("none", {}) if SELFTEST else wc.evaluate_ota_attempt(APP_ROOT_PATH, CURRENT_VERSION)
if OTA_START_STATE in ("updated", "failed") and not OTA_START_REC.get("settled"):
    wc.mark_ota_attempt_settled(APP_ROOT_PATH, OTA_START_REC)   # obnova po přerušení už se pak nespustí
if OTA_START_STATE == "updated":
    try:
        with open(os.path.join(APP_ROOT_PATH, wc.OTA_PID_FILE), "w", encoding="utf-8") as _pf:
            _pf.write(f"{os.getpid()} {os.path.basename(sys.executable)}\n")
    except Exception:
        pass
elif OTA_START_STATE == "stale":
    wc.clear_ota_attempt(APP_ROOT_PATH)

# AUD-2.4 (2.16.0-dev.17): kořenový VERSION (Start_Worker.bat, odinstalace) = verze, která opravdu běží. Do 2.16.0-dev.16
# ho synchronizace souborů balíčku přepisovala na verzi Manageru i bez aktualizace programu (např. během dlouhého převodu).
if not SELFTEST and os.path.basename(APP_ROOT_PATH).lower() == "app":
    try:
        _root_ver_p = os.path.join(os.path.dirname(APP_ROOT_PATH), "VERSION")
        _root_ver = ""
        if os.path.isfile(_root_ver_p):
            with open(_root_ver_p, encoding="utf-8", errors="replace") as _rvf:
                _root_ver = _rvf.read().strip()
        if _root_ver != CURRENT_VERSION and os.path.isfile(os.path.join(APP_ROOT_PATH, "VERSION")):
            shutil.copyfile(os.path.join(APP_ROOT_PATH, "VERSION"), _root_ver_p)
    except Exception:
        pass

# Složka Temp: důkladně se uklízí jen složka se značkou HB; vlastní Temp s cizími soubory → podsložka HB_Temp
try:
    if not SELFTEST:
        _tmp_ready = wc.prepare_worker_temp_dir(LOCAL_TEMP_DIR, (DEFAULT_TEMP_DIR,), log_fn=write_file_log)
        if _tmp_ready:
            LOCAL_TEMP_DIR = _tmp_ready
except Exception:
    pass


def window_cloak(tk_win, on: bool) -> bool:
    """Skryje okno jen na obrazovce (DWM „cloak“, Windows 8+): pro Windows je dál otevřené a kreslí se, jen ho nikdo nevidí."""
    try:
        v = ctypes.c_int(1 if on else 0)
        return ctypes.windll.dwmapi.DwmSetWindowAttribute(_top_hwnd(tk_win), 13, ctypes.byref(v), ctypes.sizeof(v)) == 0
    except Exception:
        return False


def window_in_front(tk_win) -> bool:
    try:
        return ctypes.windll.user32.GetForegroundWindow() == _top_hwnd(tk_win)
    except Exception:
        return False


def own_process_counters():
    """(výpadky stránek, paměť procesu v RAM v bajtech, čas procesoru v s) tohoto procesu, mimo Windows nebo při chybě None.
    Rozbor pomalého otevření okna (2.16.0-dev.29): po hodině v liště u hodin se okno občas kreslí 3–4 s. Kolik stránek
    paměti se při tom muselo načíst zpátky a kolik procesoru kreslení opravdu stálo, řekne, jestli čekalo na disk."""
    if os.name != "nt":
        return None
    try:
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)          # vlastní kopie – argtypes nesdílet s telemetrií
        psapi = ctypes.WinDLL("psapi", use_last_error=True)
        k32.GetCurrentProcess.restype = wintypes.HANDLE
        k32.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(FILETIME)] * 4
        k32.GetProcessTimes.restype = wintypes.BOOL
        psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESS_MEMORY_COUNTERS), wintypes.DWORD]
        psapi.GetProcessMemoryInfo.restype = wintypes.BOOL
        hp = k32.GetCurrentProcess()
        pmc = PROCESS_MEMORY_COUNTERS()
        pmc.cb = ctypes.sizeof(PROCESS_MEMORY_COUNTERS)
        fts = [FILETIME() for _ in range(4)]
        if not psapi.GetProcessMemoryInfo(hp, ctypes.byref(pmc), pmc.cb):
            return None
        if not k32.GetProcessTimes(hp, *(ctypes.byref(x) for x in fts)):
            return None
        return int(pmc.PageFaultCount), int(pmc.WorkingSetSize), (ft_to_int(fts[2]) + ft_to_int(fts[3])) / 1e7
    except Exception:
        return None


def window_paint_now(tk_win):
    """Dokreslí celé okno hned, ne až v hlavní smyčce: kreslicí zprávy všem prvkům a odložené kreslení Tk. Časovače a data
    z jiných vláken počkají, takže se uprostřed nic dalšího nespustí. Nejdéle vteřinu – zbytek dokreslí hlavní smyčka."""
    flags, end = _tkinter.WINDOW_EVENTS | _tkinter.DONT_WAIT, time.monotonic() + 1.0
    while True:                                          # vykreslení může změnit rozměry a ty zase vykreslení (Nastavení 6×)
        try:
            ctypes.windll.user32.RedrawWindow(_top_hwnd(tk_win), None, None, 0x0180)      # RDW_UPDATENOW | RDW_ALLCHILDREN
        except Exception:
            pass
        n = 0
        while time.monotonic() < end and tk_win.tk.dooneevent(flags):
            n += 1
        tk_win.update_idletasks()
        if not n or time.monotonic() > end:
            break
    try:
        ctypes.windll.gdi32.GdiFlush()
    except Exception:
        pass


class window_swap:
    """with window_swap(rám): v rámu se postaví nový obsah, ale na obrazovce do konce zůstane starý (WM_SETREDRAW). Jinak byla
    po kliknutí na záložku chvíli vidět prázdná plocha a pak prvky, které se teprve rovnaly na své místo (2.16.0-dev.22)."""

    def __init__(self, frame):
        self.frame, self.hwnd = frame, 0

    def __enter__(self):
        if self.frame.winfo_viewable():
            self.hwnd = self.frame.winfo_id()
            ctypes.windll.user32.SendMessageW(self.hwnd, 0x000B, 0, 0)                # WM_SETREDRAW vypnout
        return self

    def __exit__(self, *exc):
        if not self.hwnd:
            return False
        try:
            if exc[0] is None:
                self.frame.update_idletasks()                                         # všechno na konečné místo, ještě neviditelně
        finally:
            ctypes.windll.user32.SendMessageW(self.hwnd, 0x000B, 1, 0)
            ctypes.windll.user32.RedrawWindow(self.hwnd, None, None, 0x0085)          # RDW_INVALIDATE | RDW_ERASE | RDW_ALLCHILDREN
        window_paint_now(self.frame.winfo_toplevel())
        return False


class FILETIME(ctypes.Structure):
    _fields_ = [("dwLowDateTime", wintypes.DWORD), ("dwHighDateTime", wintypes.DWORD)]


class MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [
        ("dwLength", wintypes.DWORD), ("dwMemoryLoad", wintypes.DWORD),
        ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
        ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
        ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
        ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
    ]


class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
        ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
        ("PagefileUsage", wintypes.c_size_t if hasattr(wintypes, 'c_size_t') else ctypes.c_size_t),
        ("PeakPagefileUsage", ctypes.c_size_t),
    ]


class LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]


class PROCESS_POWER_THROTTLING_STATE(ctypes.Structure):
    _fields_ = [("Version", wintypes.ULONG), ("ControlMask", wintypes.ULONG), ("StateMask", wintypes.ULONG)]


class REASON_CONTEXT(ctypes.Structure):
    # Reason union má ve Win32 velikost max(LPWSTR, Detailed{HMODULE, ULONG, ULONG, LPWSTR*}) = 32 B na x64.
    _fields_ = [
        ("Version", wintypes.ULONG),
        ("Flags", wintypes.DWORD),
        ("SimpleReasonString", wintypes.LPWSTR),
        ("_reserved_union_pad", ctypes.c_byte * 24),
    ]


_power_request_handle = None
_power_request_active = False


def set_keep_awake(enable=True):
    """
    Zabrání uspání systému (System / Execution Required), ale NIKDY nepoužívá
    ES_DISPLAY_REQUIRED (0x00000002) ani PowerRequestDisplayRequired (0),
    aby se monitor mohl normálně vypnout podle nastavení napájení ve Windows.
    """
    global _power_request_handle, _power_request_active
    try:
        k32 = ctypes.windll.kernel32
        if enable:
            k32.SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED)
            if _power_request_handle is None:
                rc = REASON_CONTEXT(0, 0x00000001, "HB Cluster Worker - active node")
                k32.PowerCreateRequest.argtypes = [ctypes.POINTER(REASON_CONTEXT)]
                k32.PowerCreateRequest.restype = wintypes.HANDLE
                h_req = k32.PowerCreateRequest(ctypes.byref(rc))
                # Při chybě vrací INVALID_HANDLE_VALUE (-1), ne NULL -> takový handle nepoužívat.
                invalid_handle = ctypes.c_void_p(-1).value
                _power_request_handle = h_req if (h_req and h_req != invalid_handle) else None
            if _power_request_handle and not _power_request_active:
                k32.PowerSetRequest.argtypes = [wintypes.HANDLE, ctypes.c_int]
                # Pouze PowerRequestSystemRequired (1) a PowerRequestExecutionRequired (3);
                # NIKDY PowerRequestDisplayRequired (0)!
                k32.PowerSetRequest(_power_request_handle, 1)
                k32.PowerSetRequest(_power_request_handle, 3)
                _power_request_active = True
        else:
            k32.SetThreadExecutionState(ES_CONTINUOUS)
            if _power_request_handle and _power_request_active:
                k32.PowerClearRequest.argtypes = [wintypes.HANDLE, ctypes.c_int]
                for p_type in (0, 1, 2, 3):
                    try:
                        k32.PowerClearRequest(_power_request_handle, p_type)
                    except Exception:
                        pass
                _power_request_active = False
    except Exception:
        pass


_wake_timer_handle = None
_wake_timer_armed = False
WAKE_CHECK_MINUTES = 30    # „kontrolní buzení“: uspané PC se po této době samo probudí a zeptá se Manageru na úlohy


class _SYSTEM_POWER_STATUS(ctypes.Structure):
    _fields_ = [("ACLineStatus", ctypes.c_ubyte), ("BatteryFlag", ctypes.c_ubyte), ("BatteryLifePercent", ctypes.c_ubyte),
                ("SystemStatusFlag", ctypes.c_ubyte), ("BatteryLifeTime", ctypes.c_ulong), ("BatteryFullLifeTime", ctypes.c_ulong)]


def is_on_ac_power() -> bool:
    """True = napájení ze sítě (nebo stolní PC bez baterie). Na baterii PC kontrolně nebudíme."""
    try:
        st = _SYSTEM_POWER_STATUS()
        if ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(st)):
            return st.ACLineStatus != 0   # 0 = baterie, 1 = síť, 255 = neznámo (stolní PC)
    except Exception:
        pass
    return True


_wake_lan_cache = [0.0, ""]


def read_wake_lan_setting() -> str:
    """Smí síťová karta tento počítač probudit z uspání (tlačítko Probudit v Manageru, 2.19.0-dev.4)? "ok" / "off" / "" = neví se.
    Windows to vedou u karty: Správce zařízení → síťová karta → Řízení spotřeby → Povolit tomuto zařízení probouzet počítač."""
    if _wake_lan_cache[0] and time.time() - _wake_lan_cache[0] < 1800:
        return _wake_lan_cache[1]
    res = ""
    try:
        import winreg
        nics = []
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Class\{4d36e972-e325-11ce-bfc1-08002be10318}") as k:
            for i in range(winreg.QueryInfoKey(k)[0]):
                sub = winreg.EnumKey(k, i)
                if not sub.isdigit():
                    continue
                try:
                    with winreg.OpenKey(k, sub) as s:
                        if str(winreg.QueryValueEx(s, "ComponentId")[0]).lower().startswith(("pci\\", "usb\\")):      # jen skutečné karty
                            nics.append(str(winreg.QueryValueEx(s, "DriverDesc")[0]).strip())
                except OSError:
                    continue
        p = subprocess.run(["powercfg", "/devicequery", "wake_armed"], capture_output=True, timeout=10, creationflags=0x08000000)
        if nics and p.returncode == 0:
            armed = [x.strip() for x in p.stdout.decode("oem", errors="replace").splitlines() if x.strip()]
            res = "ok" if any(a == n or a.startswith(n + " #") for a in armed for n in nics) else "off"
    except Exception:
        res = ""
    _wake_lan_cache[:] = [time.time(), res]
    return res


def arm_wake_timer(minutes: int = WAKE_CHECK_MINUTES) -> bool:
    """Nastaví (posune) časovač, který uspané PC za `minutes` minut probudí. Dokud PC běží, posouvá se dál,
    takže probouzí jen skutečně uspaný počítač. Windows ho poslechne, jen když jsou v napájení povolené časovače probuzení."""
    global _wake_timer_handle, _wake_timer_armed
    try:
        k32 = ctypes.windll.kernel32
        if _wake_timer_handle is None:
            k32.CreateWaitableTimerW.restype = wintypes.HANDLE
            k32.CreateWaitableTimerW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
            _wake_timer_handle = k32.CreateWaitableTimerW(None, True, None) or None
        if not _wake_timer_handle:
            return False
        due = ctypes.c_longlong(-int(max(1, int(minutes)) * 60 * 10_000_000))   # relativně, jednotky 100 ns
        k32.SetWaitableTimer.argtypes = [wintypes.HANDLE, ctypes.POINTER(ctypes.c_longlong), wintypes.LONG,
                                         ctypes.c_void_p, ctypes.c_void_p, wintypes.BOOL]
        ok = bool(k32.SetWaitableTimer(_wake_timer_handle, ctypes.byref(due), 0, None, None, True))
        _wake_timer_armed = ok
        return ok
    except Exception:
        return False


def cancel_wake_timer():
    global _wake_timer_armed
    try:
        if _wake_timer_handle and _wake_timer_armed:
            k32 = ctypes.windll.kernel32
            k32.CancelWaitableTimer.argtypes = [wintypes.HANDLE]
            k32.CancelWaitableTimer.restype = wintypes.BOOL
            k32.CancelWaitableTimer(_wake_timer_handle)
    except Exception:
        pass
    _wake_timer_armed = False


# _GUID / _guid / read_wake_timers_setting jsou definovány v horní části souboru (využívá je i průvodce prvním spuštěním).


def read_power_capabilities() -> dict:
    """Moderní úsporný režim (Modern Standby / S0) a přítomnost baterie – z SYSTEM_POWER_CAPABILITIES."""
    out = {"modern_standby": False, "s3": True, "has_battery": False}
    try:
        buf = (ctypes.c_ubyte * 256)()
        rc = ctypes.windll.powrprof.CallNtPowerInformation(4, None, 0, ctypes.byref(buf), ctypes.sizeof(buf))   # 4 = SystemPowerCapabilities
        if rc == 0:
            out["s3"] = bool(buf[5])
            out["modern_standby"] = bool(buf[20])     # AoAc
    except Exception:
        pass
    try:
        st = _SYSTEM_POWER_STATUS()
        if ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(st)):
            out["has_battery"] = not bool(st.BatteryFlag & 128)   # 128 = bez systémové baterie
    except Exception:
        pass
    return out


def windows_user_can_elevate() -> bool:
    """Je přihlášený uživatel ve skupině Administrators (i když proces neběží jako správce)?"""
    try:
        if ctypes.windll.shell32.IsUserAnAdmin():
            return True
    except Exception:
        pass
    try:
        r = subprocess.run(["whoami", "/groups"], capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=8, creationflags=CREATE_NO_WINDOW)
        return "S-1-5-32-544" in (r.stdout or "")
    except Exception:
        return False


def run_windows_privilege_selftest(base_dir: str = "", py_exe: str = "") -> dict:
    """W3: kontrola práv při startu – co worker s aktuálními právy opravdu umí. Nic trvale nemění: priorita
    a afinita vlastního procesu se nastaví a hned vrátí, budicí časovač a požadavek proti spánku se hned zruší."""
    out = {"admin": False, "priority": "fail", "affinity": "fail", "wake_timer": "fail", "keep_awake": "fail",
           "task": "unknown", "ts": int(time.time())}
    try:
        out["admin"] = bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        pass
    try:
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.GetCurrentProcess.restype = wintypes.HANDLE
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        hp = k32.GetCurrentProcess()
        try:
            k32.GetPriorityClass.argtypes = [wintypes.HANDLE]
            k32.GetPriorityClass.restype = wintypes.DWORD
            k32.SetPriorityClass.argtypes = [wintypes.HANDLE, wintypes.DWORD]
            k32.SetPriorityClass.restype = wintypes.BOOL
            orig = k32.GetPriorityClass(hp) or 0x00000020
            ok = bool(k32.SetPriorityClass(hp, 0x00004000))          # BELOW_NORMAL (jako HandBrakeCLI)
            k32.SetPriorityClass(hp, orig)
            out["priority"] = "ok" if ok else "fail"
        except Exception:
            pass
        try:
            pm, sm = ctypes.c_size_t(0), ctypes.c_size_t(0)
            k32.GetProcessAffinityMask.argtypes = [wintypes.HANDLE, ctypes.POINTER(ctypes.c_size_t), ctypes.POINTER(ctypes.c_size_t)]
            k32.GetProcessAffinityMask.restype = wintypes.BOOL
            k32.SetProcessAffinityMask.argtypes = [wintypes.HANDLE, ctypes.c_size_t]
            k32.SetProcessAffinityMask.restype = wintypes.BOOL
            if k32.GetProcessAffinityMask(hp, ctypes.byref(pm), ctypes.byref(sm)) and pm.value:
                out["affinity"] = "ok" if k32.SetProcessAffinityMask(hp, pm.value) else "fail"
        except Exception:
            pass
        try:
            k32.CreateWaitableTimerW.restype = wintypes.HANDLE
            k32.CreateWaitableTimerW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
            k32.SetWaitableTimer.argtypes = [wintypes.HANDLE, ctypes.POINTER(ctypes.c_longlong), wintypes.LONG,
                                             ctypes.c_void_p, ctypes.c_void_p, wintypes.BOOL]
            k32.SetWaitableTimer.restype = wintypes.BOOL
            k32.CancelWaitableTimer.argtypes = [wintypes.HANDLE]
            ht = k32.CreateWaitableTimerW(None, True, None)
            if ht:
                due = ctypes.c_longlong(-24 * 3600 * 10_000_000)          # za 24 h, hned se zruší
                ctypes.set_last_error(0)
                ok = bool(k32.SetWaitableTimer(ht, ctypes.byref(due), 0, None, None, True))
                err = ctypes.get_last_error()
                out["wake_timer"] = "unsupported" if (ok and err == 50) else ("ok" if ok else "fail")
                k32.CancelWaitableTimer(ht)
                k32.CloseHandle(ht)
        except Exception:
            pass
        try:
            rc = REASON_CONTEXT(0, 0x00000001, "HB Cluster Worker - rights check")
            k32.PowerCreateRequest.argtypes = [ctypes.POINTER(REASON_CONTEXT)]
            k32.PowerCreateRequest.restype = wintypes.HANDLE
            k32.PowerSetRequest.argtypes = [wintypes.HANDLE, ctypes.c_int]
            k32.PowerSetRequest.restype = wintypes.BOOL
            k32.PowerClearRequest.argtypes = [wintypes.HANDLE, ctypes.c_int]
            hr = k32.PowerCreateRequest(ctypes.byref(rc))
            if hr and hr != ctypes.c_void_p(-1).value:
                out["keep_awake"] = "ok" if k32.PowerSetRequest(hr, 1) else "fail"     # PowerRequestSystemRequired
                k32.PowerClearRequest(hr, 1)
                k32.CloseHandle(hr)
        except Exception:
            pass
    except Exception:
        pass
    out["task"] = inspect_autostart_task(base_dir=base_dir or APP_ROOT_PATH, py_exe=py_exe)
    return out


def format_privilege_selftest(res: dict) -> str:
    """Řádek do logu: Kontrola práv: správce ano · priorita OK · …"""
    def _v(x):
        x = str(x or "")
        return "OK" if x == "ok" else (wc.T('w_priv_unsupported') if x == "unsupported" else wc.T('w_priv_fail'))
    task_k = {"none": 'w_priv_task_none', "ok": 'w_priv_task_ok', "legacy": 'w_priv_task_legacy'}.get(str(res.get("task") or ""), 'w_priv_task_unknown')
    return wc.T('w_priv_selftest', wc.T('w_priv_yes') if res.get("admin") else wc.T('w_priv_no'), _v(res.get("priority")),
                _v(res.get("affinity")), _v(res.get("wake_timer")), _v(res.get("keep_awake")), wc.T(task_k))


def ft_to_int(ft):
    return (ft.dwHighDateTime << 32) | ft.dwLowDateTime


def get_user_idle_seconds():
    try:
        lii = LASTINPUTINFO()
        lii.cbSize = ctypes.sizeof(LASTINPUTINFO)
        if ctypes.windll.user32.GetLastInputInfo(ctypes.byref(lii)):
            tck = ctypes.windll.kernel32.GetTickCount()
            return max(0.0, ((tck - lii.dwTime) & 0xFFFFFFFF) / 1000.0)
    except Exception:
        pass
    return 9999.0


def apply_process_power_and_affinity(pid, mode_or_eco=False, hybrid_info=None, custom_cores=None):
    """
    Aplikuje afinitu a prioritu procesu a vláknový throttling:
      - FULL: 100% vláken, PRIORITA BELOW_NORMAL, EcoQoS OFF.
      - ECO: (cores - 2) vláken, PRIORITA BELOW_NORMAL, EcoQoS VYPNUTO (plný takt P-cores i Ryzen).
      - NIGHT / HYBRID_ECO: pouze E-cores (pokud jsou, jinak polovina vláken), priorita IDLE + Windows EcoQoS ON.
      - CUSTOM: přesně vybraná vlákna (custom_cores), PRIORITA BELOW_NORMAL, EcoQoS VYPNUTO.
    """
    try:
        if isinstance(mode_or_eco, str):
            mode = mode_or_eco.strip().upper()
            if mode not in ("FULL", "ECO", "NIGHT", "HYBRID_ECO", "CUSTOM"):
                mode = "ECO" if mode else "FULL"
        else:
            mode = "ECO" if mode_or_eco else "FULL"

        k32 = ctypes.WinDLL('kernel32', use_last_error=True)
        k32.GetCurrentProcess.restype = wintypes.HANDLE
        k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k32.OpenProcess.restype = wintypes.HANDLE
        k32.SetProcessInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
        k32.CloseHandle.argtypes = [wintypes.HANDLE]

        if pid is None:
            hp = k32.GetCurrentProcess()
            if hp:
                st = PROCESS_POWER_THROTTLING_STATE(1, 0x1, 0)
                k32.SetProcessInformation(hp, 4, ctypes.byref(st), ctypes.sizeof(st))
            return

        wc.apply_eco_affinity_to_process_tree(int(pid), enable_eco=mode, hybrid_info=hybrid_info, custom_cores=custom_cores)

        # Windows EcoQoS pouze v režimech HYBRID_ECO / NIGHT na Intel CPU; v režimech ECO a CUSTOM musí být VYPNUTO!
        enable_ecoqos = bool(mode in ("HYBRID_ECO", "NIGHT") and not IS_AMD_CPU)
        hp = k32.OpenProcess(PROCESS_SET_INFORMATION | PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if hp:
            st = PROCESS_POWER_THROTTLING_STATE(1, 0x1, 0x1 if enable_ecoqos else 0)
            k32.SetProcessInformation(hp, 4, ctypes.byref(st), ctypes.sizeof(st))
            k32.CloseHandle(hp)
    except Exception:
        pass


WM_USER = 0x0400
WM_TRAYICON = WM_USER + 20
WM_COMMAND = 0x0111
WM_QUERYENDSESSION = 0x0011              # Windows se ptají, jestli se můžou vypnout / odhlásit uživatele
WM_ENDSESSION = 0x0016                   # … a opravdu končí (wParam ≠ 0)
ENDSESSION_LOGOFF = 0x80000000
WM_POWERBROADCAST = 0x0218
PBT_APMSUSPEND = 0x0004
PBT_APMRESUMESUSPEND = 0x0007
PBT_APMRESUMEAUTOMATIC = 0x0012
WM_LBUTTONUP = 0x0202
WM_LBUTTONDBLCLK = 0x0203
WM_RBUTTONUP = 0x0205
NIM_ADD = 0x00000000
NIM_MODIFY = 0x00000001
NIM_DELETE = 0x00000002
NIF_MESSAGE = 0x00000001
NIF_ICON = 0x00000002
NIF_TIP = 0x00000004
TPM_BOTTOMALIGN = 0x0020
TPM_LEFTALIGN = 0x0000
MF_STRING = 0x00000000
MF_SEPARATOR = 0x00000800

WNDPROCTYPE = ctypes.WINFUNCTYPE(ctypes.c_longlong, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)


class WNDCLASSW(ctypes.Structure):
    _fields_ = [
        ("style", wintypes.UINT), ("lpfnWndProc", WNDPROCTYPE),
        ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int),
        ("hInstance", wintypes.HINSTANCE), ("hIcon", wintypes.HICON),
        ("hCursor", wintypes.HANDLE), ("hbrBackground", wintypes.HBRUSH),
        ("lpszMenuName", wintypes.LPCWSTR), ("lpszClassName", wintypes.LPCWSTR),
    ]


class NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD), ("hWnd", wintypes.HWND),
        ("uID", wintypes.UINT), ("uFlags", wintypes.UINT),
        ("uCallbackMessage", wintypes.UINT), ("hIcon", wintypes.HICON),
        ("szTip", wintypes.WCHAR * 128), ("dwState", wintypes.DWORD),
        ("dwStateMask", wintypes.DWORD), ("szInfo", wintypes.WCHAR * 256),
        ("uTimeoutOrVersion", wintypes.UINT), ("szInfoTitle", wintypes.WCHAR * 64),
        ("dwInfoFlags", wintypes.DWORD),
    ]


class Win32TrayIcon:
    def __init__(self, app):
        self.app = app
        self.hwnd = None
        self.nid = None
        self._current_hicon = None
        self._last_icon_sig = None
        self._icon_lock = threading.Lock()
        self._wndproc_ref = WNDPROCTYPE(self._wnd_proc)
        threading.Thread(target=self._message_loop, daemon=True).start()

    def _create_win32_hicon(self, bgra_bytes: bytes, size: int = 32):
        try:
            u32 = ctypes.windll.user32
            u32.CreateIcon.argtypes = [wintypes.HINSTANCE, ctypes.c_int, ctypes.c_int, ctypes.c_byte, ctypes.c_byte, ctypes.c_char_p, ctypes.c_char_p]
            u32.CreateIcon.restype = wintypes.HICON
            and_mask = b"\x00" * ((size * size) // 8)
            return u32.CreateIcon(None, size, size, 1, 32, and_mask, bgra_bytes)
        except Exception:
            return None

    def _wnd_proc(self, hwnd, msg, wparam, lparam):
        u32 = ctypes.windll.user32
        if msg == WM_TRAYICON:
            if lparam in (WM_LBUTTONUP, WM_LBUTTONDBLCLK):
                self.app.run_in_main_thread(self.app.restore_from_tray)
            elif lparam == WM_RBUTTONUP:
                self._show_context_menu(hwnd)
            return 0
        elif msg == WM_POWERBROADCAST:
            if wparam in (PBT_APMRESUMEAUTOMATIC, PBT_APMRESUMESUSPEND):
                self.app.run_in_main_thread(self.app.on_system_wake_up)
            elif wparam == PBT_APMSUSPEND:
                # rovnou v tomhle vlákně: Windows počkají na návrat jen asi 2 vteřiny (2.16.0-dev.19)
                self.app.on_system_suspend()
            return 0
        elif msg == WM_QUERYENDSESSION:
            self.app.on_windows_session_query()
            return 1
        elif msg == WM_ENDSESSION:
            # Windows čekají, dokud se tahle funkce nevrátí – Manager se to dozví ještě před ukončením workeru
            self.app.on_windows_session_end(bool(wparam), bool(int(lparam or 0) & ENDSESSION_LOGOFF))
            return 0
        elif msg == WM_COMMAND:
            cid = wparam & 0xFFFF
            if cid == 1001:
                self.app.run_in_main_thread(self.app.restore_from_tray)
            elif cid == 1002:
                self.app.run_in_main_thread(self.app.cycle_power_mode)
            elif cid == 1003:
                self.app.run_in_main_thread(self.app.toggle_accept_jobs)
            elif cid == 1004:
                self.app.run_in_main_thread(self.app.request_stop)
            elif cid == 1005:
                self.app.run_in_main_thread(self.app.toggle_ui_language)
            elif cid == 1006:
                self.app.run_in_main_thread(self.app.toggle_pause_running_jobs)
            elif cid == 1007:
                self.app.run_in_main_thread(self.app.prompt_uninstall_worker)
            return 0
        u32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        u32.DefWindowProcW.restype = ctypes.c_longlong
        return u32.DefWindowProcW(hwnd, msg, wparam, lparam)

    def _show_context_menu(self, hwnd):
        u32 = ctypes.windll.user32
        u32.CreatePopupMenu.restype = wintypes.HMENU
        u32.AppendMenuW.argtypes = [wintypes.HMENU, wintypes.UINT, ctypes.c_size_t, wintypes.LPCWSTR]
        u32.AppendMenuW.restype = wintypes.BOOL
        u32.TrackPopupMenu.argtypes = [wintypes.HMENU, wintypes.UINT, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.HWND, ctypes.c_void_p]
        u32.TrackPopupMenu.restype = wintypes.BOOL
        u32.DestroyMenu.argtypes = [wintypes.HMENU]
        u32.DestroyMenu.restype = wintypes.BOOL
        u32.SetForegroundWindow.argtypes = [wintypes.HWND]
        m = u32.CreatePopupMenu()
        u32.AppendMenuW(m, MF_STRING, 1001, wc.T('w_open_hb_cluster_worker'))
        u32.AppendMenuW(m, MF_STRING, 1006, wc.T('w_resume_running_encode') if self.app.any_running_job_paused() else wc.T('w_pause_running_encode'))
        u32.AppendMenuW(m, MF_STRING, 1002, wc.T('w_switch_power_mode_current', self.app.power_mode))
        u32.AppendMenuW(m, MF_STRING, 1003, wc.T('w_pause_job_intake') if self.app.accept_jobs else wc.T('w_resume_job_intake'))
        u32.AppendMenuW(m, MF_STRING, 1005, wc.T('w_switch_language_e_tina'))
        u32.AppendMenuW(m, MF_SEPARATOR, 0, None)
        u32.AppendMenuW(m, MF_STRING, 1007, wc.T('w_uninstall_worker'))
        u32.AppendMenuW(m, MF_STRING, 1004, wc.T('w_quit_hb_cluster_worker'))
        pt = wintypes.POINT()
        u32.GetCursorPos(ctypes.byref(pt))
        u32.SetForegroundWindow(hwnd)
        u32.TrackPopupMenu(m, TPM_BOTTOMALIGN | TPM_LEFTALIGN, pt.x, pt.y, 0, hwnd, None)
        u32.DestroyMenu(m)

    def _message_loop(self):
        u32 = ctypes.windll.user32
        k32 = ctypes.windll.kernel32
        s32 = ctypes.windll.shell32

        k32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
        k32.GetModuleHandleW.restype = wintypes.HMODULE
        u32.CreateWindowExW.argtypes = [
            wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
            ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
            wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, ctypes.c_void_p
        ]
        u32.CreateWindowExW.restype = wintypes.HWND
        u32.LoadIconW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR]
        u32.LoadIconW.restype = wintypes.HICON
        u32.DestroyIcon.argtypes = [wintypes.HICON]
        u32.DestroyIcon.restype = wintypes.BOOL

        hi = k32.GetModuleHandleW(None)
        cn = f"HBClusterWorkerTray_{os.getpid()}"
        wc_cls = WNDCLASSW()
        wc_cls.lpfnWndProc = self._wndproc_ref
        wc_cls.hInstance = hi
        wc_cls.lpszClassName = cn
        u32.RegisterClassW(ctypes.byref(wc_cls))

        self.hwnd = u32.CreateWindowExW(0, cn, "HBClusterWorkerTray", 0, 0, 0, 0, 0, None, None, hi, None)
        self._register_session_events()
        bgra_init, _ = render_tray_status_icon("#0b1626", "#22d3ee", "HBW", 32)
        hico = self._create_win32_hicon(bgra_init, 32)
        if not hico:
            hico = u32.LoadIconW(None, ctypes.cast(32512, wintypes.LPCWSTR))
        with self._icon_lock:
            self._current_hicon = hico

            self.nid = NOTIFYICONDATAW()
            self.nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
            self.nid.hWnd = self.hwnd
            self.nid.uID = 1
            self.nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
            self.nid.uCallbackMessage = WM_TRAYICON
            self.nid.hIcon = hico
            self.nid.szTip = f"HB Cluster Worker [{self.app.config.get('worker_name')}] v{CURRENT_VERSION}"
            s32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(self.nid))

        msg = wintypes.MSG()
        while u32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            u32.TranslateMessage(ctypes.byref(msg))
            u32.DispatchMessageW(ctypes.byref(msg))

    def _register_session_events(self):
        """Vypínání a uspání počítače (2.16.0-dev.19): při vypínání dostane slovo nejdřív worker a teprve po něm převody
        (jinak by Windows ukončily HandBrake dřív, než se to worker dozví), uspání hlásit i na počítačích s Modern Standby."""
        try:
            ctypes.windll.kernel32.SetProcessShutdownParameters(0x300, 0)
        except Exception:
            pass
        try:
            fn = ctypes.windll.user32.RegisterSuspendResumeNotification
            fn.argtypes = [wintypes.HANDLE, wintypes.DWORD]
            fn.restype = ctypes.c_void_p
            self._power_reg = fn(self.hwnd, 0)           # 0 = zprávy do okna
        except Exception:
            pass

    def update_status_visual(self, bg_hex: str, border_hex: str, symbol_str: str, tooltip_text: str):
        sig = (bg_hex, border_hex, symbol_str)
        with self._icon_lock:
            icon_changed = (sig != self._last_icon_sig)
            self._last_icon_sig = sig

        new_hicon = None
        png_b64 = None
        if icon_changed:
            bgra_b, _ = render_tray_status_icon(bg_hex, border_hex, symbol_str, 32)
            _, png128_b64 = render_tray_status_icon(bg_hex, border_hex, symbol_str, 128)
            _, png48_b64 = render_tray_status_icon(bg_hex, border_hex, symbol_str, 48)
            _, png32_b64 = render_tray_status_icon(bg_hex, border_hex, symbol_str, 32)
            png_b64 = (png128_b64, png48_b64, png32_b64)
            new_hicon = self._create_win32_hicon(bgra_b, 32)

        u32 = ctypes.windll.user32
        u32.DestroyIcon.argtypes = [wintypes.HICON]
        u32.DestroyIcon.restype = wintypes.BOOL
        with self._icon_lock:
            if self.nid and self.hwnd:
                old_ico = None
                try:
                    if new_hicon:
                        old_ico = self._current_hicon
                        self._current_hicon = new_hicon
                        self.nid.hIcon = new_hicon
                    if tooltip_text:
                        self.nid.szTip = str(tooltip_text)[:127]
                    ctypes.windll.shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(self.nid))
                except Exception:
                    pass
                finally:
                    if old_ico and old_ico != self._current_hicon:
                        try:
                            u32.DestroyIcon(old_ico)
                        except Exception:
                            pass
            elif new_hicon:
                try:
                    u32.DestroyIcon(new_hicon)
                except Exception:
                    pass
        return png_b64

    def remove(self):
        if self.nid and self.hwnd:
            try:
                ctypes.windll.shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(self.nid))
            except Exception:
                pass


def _detect_windows_version_label() -> str:
    """Windows 10 / 11 podle čísla sestavení (Windows 11 = build 22000 a vyšší)."""
    try:
        build = int(sys.getwindowsversion().build)
        if build >= 22000:
            return "Windows 11"
        if build >= 10240:
            return "Windows 10"
        return f"Windows (build {build})"
    except Exception:
        return "Windows"


def _detect_windows_cpu_name() -> str:
    """Skutečný název procesoru z registru (např. „AMD Ryzen 9 5900X 12-Core Processor“)."""
    try:
        k = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0")
        try:
            val, _ = winreg.QueryValueEx(k, "ProcessorNameString")
        finally:
            winreg.CloseKey(k)
        val = " ".join(str(val or "").split())
        if val:
            return val
    except Exception:
        pass
    return os.environ.get("PROCESSOR_IDENTIFIER", "Windows CPU")


WINDOWS_VERSION_LABEL = _detect_windows_version_label()
WINDOWS_CPU_NAME = _detect_windows_cpu_name()


def api_request(method, url, **kwargs):
    # Sdílená requests.Session s výchozím timeoutem (viz worker_core.http_request).
    return wc.http_request(method, url, **kwargs)


def _policy_saved_ok(resp) -> bool:
    """Politika je uložená jen při HTTP 200 a zároveň bez {"ok": false} v těle odpovědi."""
    try:
        if resp is None or resp.status_code != 200:
            return False
        body = resp.json()
        return not (isinstance(body, dict) and body.get("ok") is False)
    except Exception:
        return False


def _get_win_bin_cache_key(bin_path: str):
    if not bin_path or not os.path.isfile(bin_path):
        return None
    try:
        st = os.stat(bin_path)
        return (bin_path, st.st_mtime, st.st_size)
    except Exception:
        return None


def probe_win_binary_version(bin_path: str, flag: str, regex_pat: str, default_val: str = "OK"):
    if not bin_path or not os.path.isfile(bin_path):
        return ""
    ck = _get_win_bin_cache_key(bin_path)
    if ck and ck in _bin_probe_cache:
        return _bin_probe_cache[ck]
    try:
        res = subprocess.run([bin_path, flag], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=6, creationflags=CREATE_NO_WINDOW)
        out = (res.stdout or "") + "\n" + (res.stderr or "")
        m = re.search(regex_pat, out, re.IGNORECASE)
        ver = m.group(1) if m else default_val
        if ck:
            _bin_probe_cache[ck] = ver
        return ver
    except Exception:
        if ck:
            for ok_k, ok_v in _bin_probe_cache.items():
                if ok_k[0] == ck[0] and ok_v:
                    return ok_v
        return default_val


_bin_sync_lock = threading.Lock()


def _download_win_tool(tool_key: str, dst: str):
    """Jeden nástroj sady od Manageru (pro TOOLS.sync)."""
    r = api_request("GET", f"{_TOOLS_SERVER_URL}/api/update/binaries/windows/{tool_key}", timeout=120)
    if r.status_code != 200 or len(r.content) <= 10000:
        raise RuntimeError(f"HTTP {r.status_code}, {len(r.content)} B")
    with open(dst, "wb") as f:
        f.write(r.content)


def _sync_launcher(server_url, ti, log_fn=None):
    """HBWorker.exe (spouštěč workeru, ne součást sady nástrojů): běží celou dobu, nová verze se proto vymění
    přejmenováním staré na .old (smaže se při dalším startu – cleanup_stale_old_tools)."""
    r_md5 = str((ti or {}).get("md5") or "").strip().lower()
    if not (ti or {}).get("available") or not r_md5 or wc.compute_file_md5(LOCAL_LAUNCHER_EXE) == r_md5:
        return
    if log_fn:
        log_fn(wc.T('w_downloading_central_bin_folder', "HBWorker.exe", r_md5[:8]))
    te = LOCAL_LAUNCHER_EXE + ".tmp"
    try:
        dl = api_request("GET", f"{server_url}/api/update/binaries/windows/launcher", timeout=90)
        if dl.status_code != 200 or len(dl.content) <= 10000:
            return
        with open(te, "wb") as f:
            f.write(dl.content)
        got_md5 = wc.compute_file_md5(te)
        if got_md5 != r_md5:
            os.remove(te)
            if log_fn:
                log_fn(wc.T('w_cannot_download_manager', "HBWorker.exe", f"MD5 mismatch ({got_md5[:8]} != {r_md5[:8]})"))
            return
        try:
            os.replace(te, LOCAL_LAUNCHER_EXE)
        except OSError:
            old_p = LOCAL_LAUNCHER_EXE + ".old"
            try:
                if os.path.isfile(old_p):
                    os.remove(old_p)
            except Exception:
                pass
            os.replace(LOCAL_LAUNCHER_EXE, old_p)
            os.replace(te, LOCAL_LAUNCHER_EXE)
        wc.local_md5_cache.pop(LOCAL_LAUNCHER_EXE, None)
        try:
            with open(MARKER_LAUNCHER_MANAGER, "w", encoding="utf-8") as mf:
                mf.write(r_md5)
        except OSError:
            pass
        if log_fn:
            log_fn(wc.T('w_central_saved_bin_activated', "HBWorker.exe"))
    except Exception as e:
        try:
            if os.path.isfile(te):
                os.remove(te)
        except OSError:
            pass
        if log_fn:
            log_fn(wc.T('w_cannot_download_manager', "HBWorker.exe", e))


def sync_and_resolve_binaries(server_url=None, allow_download=False, allow_launcher_update=True, win_manifest=None, remote_gen=None, log_fn=None):
    """Nástroje jen ze sady od Manageru (2.15): HandBrake, FFmpeg, MKVToolNix ani 7-Zip nainstalované
    jinde v systému se nepoužijí – celý cluster převádí stejnými verzemi; dokud je worker nemá, Manager mu nedá žádný
    film (worker_waits_for_tools). Nová sada (nebo nová generace po „Stáhnout znovu“) se stáhne do nové složky hned,
    i když worker převádí; běžící převody dál používají svou složku. Tady se nastaví nástroje pro nové převody."""
    global HANDBRAKE_CLI, FFMPEG_CLI, FFPROBE_CLI, MKVPROPEDIT_CLI, MKVMERGE_CLI, SEVENZIP_CLI, HB_BINARY_SOURCE, FFMPEG_BINARY_SOURCE, _TOOLS_SERVER_URL
    if log_fn:
        TOOLS.log = log_fn
    with _bin_sync_lock:
        TOOLS.load()
        if allow_download and server_url and isinstance(win_manifest, dict):
            _TOOLS_SERVER_URL = server_url
            TOOLS.sync({k: v for k, v in win_manifest.items() if k != "launcher"}, remote_gen)
            if allow_launcher_update:
                _sync_launcher(server_url, win_manifest.get("launcher"), log_fn)

        cp = TOOLS.current_paths()
        HANDBRAKE_CLI = cp.get("hbcli") or LOCAL_HB_EXE
        HB_BINARY_SOURCE = "Manager (bin/)" if cp.get("hbcli") else "MISSING!"
        FFMPEG_CLI = cp.get("ffmpeg")
        FFMPEG_BINARY_SOURCE = "Manager (bin/)" if FFMPEG_CLI else "MISSING!"
        FFPROBE_CLI = cp.get("ffprobe")
        MKVPROPEDIT_CLI = cp.get("mkvpropedit")
        MKVMERGE_CLI = cp.get("mkvmerge")
        SEVENZIP_CLI = cp.get("7z") if cp.get("7z_dll") else None
        TOOLS.publish(_tool_globals())
        return HANDBRAKE_CLI

def _kofi_bezier_pts(p0, p1, p2, p3, steps: int = 20):
    """Sample a cubic Bezier curve into (x, y) tuples on the 24x24 grid."""
    pts = []
    for i in range(steps + 1):
        t = i / float(steps)
        mt = 1.0 - t
        x = (mt ** 3) * p0[0] + 3 * (mt ** 2) * t * p1[0] + 3 * mt * (t ** 2) * p2[0] + (t ** 3) * p3[0]
        y = (mt ** 3) * p0[1] + 3 * (mt ** 2) * t * p1[1] + 3 * mt * (t ** 2) * p2[1] + (t ** 3) * p3[1]
        pts.append((x, y))
    return pts


def _kofi_arc_pts(cx: float, cy: float, rx: float, ry: float, deg_start: float, deg_end: float, steps: int = 20):
    """Sample an elliptical arc into (x, y) tuples on the 24x24 grid."""
    pts = []
    for i in range(steps + 1):
        ang = math.radians(deg_start + (deg_end - deg_start) * (i / float(steps)))
        pts.append((cx + rx * math.cos(ang), cy + ry * math.sin(ang)))
    return pts


def _kofi_vector_strokes(is_evening: bool):
    """Return list of (polyline_24x24, width_at_96x96) matching the Web UI icons."""
    if is_evening:
        mug = (
            [(5.0, 9.2), (16.0, 9.2), (16.0, 19.0)]
            + _kofi_arc_pts(14.0, 19.0, 2.0, 2.0, 0, 90, 14)
            + [(7.0, 21.0)]
            + _kofi_arc_pts(7.0, 19.0, 2.0, 2.0, 90, 180, 14)
            + [(5.0, 19.0), (5.0, 9.2)]
        )
        handle = (
            [(16.0, 11.2), (18.5, 11.2)]
            + _kofi_arc_pts(18.5, 13.2, 2.0, 2.0, -90, 0, 12)
            + [(20.5, 16.0)]
            + _kofi_arc_pts(18.5, 16.0, 2.0, 2.0, 0, 90, 12)
            + [(16.0, 18.0)]
        )
        foam = (
            [(5.0, 9.2)]
            + _kofi_arc_pts(5.4, 7.2, 2.1, 2.0, 105, 315, 18)
            + _kofi_arc_pts(10.5, 5.2, 3.2, 2.5, 190, 350, 22)
            + _kofi_arc_pts(15.6, 7.2, 2.1, 2.0, 225, 435, 18)
            + [(16.0, 9.2)]
        )
        return [
            (mug, 8),
            (handle, 8),
            ([(8.5, 12.6), (8.5, 18.0)], 8),
            ([(12.5, 12.6), (12.5, 18.0)], 8),
            (foam, 8),
        ]

    cup = (
        [(3.0, 9.0), (16.5, 9.0), (16.5, 14.0)]
        + _kofi_arc_pts(11.5, 14.0, 5.0, 5.0, 0, 90, 20)
        + [(8.0, 19.0)]
        + _kofi_arc_pts(8.0, 14.0, 5.0, 5.0, 90, 180, 20)
        + [(3.0, 14.0), (3.0, 9.0)]
    )
    handle = (
        [(16.5, 9.6), (18.0, 9.6)]
        + _kofi_arc_pts(18.0, 12.6, 3.0, 3.0, -90, 90, 22)
        + [(18.0, 15.6), (16.5, 15.6)]
    )
    return [
        (cup, 8),
        (handle, 8),
        ([(5.2, 21.8), (14.3, 21.8)], 7),
        (_kofi_bezier_pts((7.2, 6.2), (6.0, 4.9), (8.9, 3.8), (7.6, 2.3), 22), 7),
        (_kofi_bezier_pts((11.9, 6.2), (10.7, 4.9), (13.6, 3.8), (12.3, 2.3), 22), 7),
    ]


def _render_kofi_photo_pil(is_evening: bool, color_hex: str, size: int = 24):
    """Draw the vector icon 4x larger (stroke 8 of 96) and downsample via LANCZOS to size x size pixels."""
    hx = color_hex.lstrip("#")
    rgba = (int(hx[0:2], 16), int(hx[2:4], 16), int(hx[4:6], 16), 255)
    k = size / 6.0                            # 24x24 grid -> 4 * size pixels
    canvas_hi = Image.new("RGBA", (size * 4, size * 4), (0, 0, 0, 0))
    draw = ImageDraw.Draw(canvas_hi)
    for pts_24, stroke_w in _kofi_vector_strokes(is_evening):
        stroke_w = max(1, int(round(stroke_w * k / 4.0)))
        pts_hi = [(p[0] * k, p[1] * k) for p in pts_24]
        draw.line(pts_hi, fill=rgba, width=stroke_w, joint="curve")
        r = (stroke_w - 1.0) / 2.0
        for end_pt in (pts_hi[0], pts_hi[-1]):
            draw.ellipse((end_pt[0] - r, end_pt[1] - r, end_pt[0] + r, end_pt[1] + r), fill=rgba)
    resample = Image.Resampling.LANCZOS if hasattr(Image, "Resampling") else Image.LANCZOS
    return ImageTk.PhotoImage(canvas_hi.resize((size, size), resample))


def _render_kofi_photo_fallback(is_evening: bool, color_hex: str, size: int = 24):
    """Pure-Python 4x supersampled capsule rasterizer fallback when Pillow is not installed (always 24x24)."""
    hx = color_hex.lstrip("#")
    cr, cg, cb = int(hx[0:2], 16), int(hx[2:4], 16), int(hx[4:6], 16)
    segments = []
    for pts_24, stroke_w in _kofi_vector_strokes(is_evening):
        rad2 = (stroke_w / 8.0) ** 2
        for idx in range(len(pts_24) - 1):
            ax, ay = pts_24[idx]
            bx, by = pts_24[idx + 1]
            dx, dy = bx - ax, by - ay
            segments.append((ax, ay, dx, dy, dx * dx + dy * dy, rad2))

    raw = bytearray()
    sub_offsets = (0.125, 0.375, 0.625, 0.875)
    for y in range(24):
        raw.append(0)
        for x in range(24):
            hits = 0
            for sy in sub_offsets:
                py = y + sy
                for sx in sub_offsets:
                    px = x + sx
                    for ax, ay, dx, dy, seg_len2, rad2 in segments:
                        if seg_len2 > 1e-9:
                            t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / seg_len2))
                            cx, cy = ax + t * dx, ay + t * dy
                        else:
                            cx, cy = ax, ay
                        if (px - cx) ** 2 + (py - cy) ** 2 <= rad2:
                            hits += 1
                            break
            if hits:
                raw.extend((cr, cg, cb, int(round((hits / 16.0) * 255.0))))
            else:
                raw.extend((0, 0, 0, 0))

    def _chunk(ctype: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(ctype + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + ctype + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", 24, 24, 8, 6, 0, 0, 0)
    png = b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", zlib.compress(bytes(raw), 9)) + _chunk(b"IEND", b"")
    return tk.PhotoImage(data=base64.b64encode(png).decode("ascii"))


# ------------------------------------------------------------------------------ okno: texty a čísla
def win_num(v, dec: int = 1) -> str:
    """Číslo s desetinnou čárkou (česky) nebo tečkou (anglicky)."""
    s = f"{float(v or 0):.{dec}f}"
    return s.replace(".", ",") if wc.get_worker_lang() == "cs" else s


def win_dur(sec, up: bool = False) -> str:
    """„45 s“, „8 min“, „1 h 4 min“; up = zaokrouhlit nahoru (zbývající čas)."""
    s = max(0, int(math.ceil(float(sec or 0))))
    if s < 60:
        return f"{s} s"
    m = int(math.ceil(s / 60.0)) if up else s // 60
    h, m = divmod(m, 60)
    return f"{m} min" if not h else (f"{h} h {m} min" if m else f"{h} h")


def win_gb(gb) -> str:
    """„812 GB“, „4,1 TB“, „6,4 GB“."""
    g = max(0.0, float(gb or 0))
    if g >= 1000:
        return f"{win_num(g / 1024.0)} TB"
    return f"{win_num(g)} GB" if g < 10 else f"{int(round(g))} GB"


def win_plural(key: str, n: int, *args) -> str:
    """Text podle počtu: <klíč>_1, <klíč>_2 (česky 2–4), <klíč>_5 (ostatní)."""
    n = int(n)
    return wc.T(f"{key}_{1 if n == 1 else (2 if 2 <= n <= 4 else 5)}", n, *args)


def win_when(ts: float) -> str:
    """„dnes 11:48“, „včera 23:10“, „12. 12. 8:15“."""
    d, now = datetime.datetime.fromtimestamp(ts), datetime.datetime.now()
    hm = f"{d.hour}:{d.minute:02d}"
    days = (now.date() - d.date()).days
    if days in (0, 1):
        return f"{wc.T('wnd_today' if days == 0 else 'wnd_yesterday')} {hm}"
    return f"{d.day}. {d.month}. {hm}" if wc.get_worker_lang() == "cs" else f"{d.day}/{d.month} {hm}"


_WIN_LOG_ERR = re.compile(r"(chyba|error|selhal|failed|critical|kritick|exception|traceback|✗)", re.I)
_WIN_LOG_WARN = re.compile(r"(warn|varování|pozor|timeout|odkládám|deferring|pauza|paused|waiting_disk|storage guard|přeskočen|skipped|"
                           r"nedostupn|unreachable|retry|zkusím)", re.I)
_WIN_LOG_OK = re.compile(r"(✓|handshake ok|obnoven|restored|spojení s|connected|hotov|finished|completed|dokončen)", re.I)
_WIN_LOG_JOB = re.compile(r"(\bID[: ]+\d+|#\d+|\bjob \d+|úloh[ayu] \d+)", re.I)


def win_log_kind(msg: str) -> str:
    """Barva řádku v záložce Log: err / warn / ok / "" – stejná pravidla jako Živé logy na webu."""
    return "err" if _WIN_LOG_ERR.search(msg) else ("warn" if _WIN_LOG_WARN.search(msg) else ("ok" if _WIN_LOG_OK.search(msg) else ""))


# krok úlohy → (stav na štítku, vzhled karty a štítku, popis kroku)
WIN_JOB_PHASES = {
    "load": ("wnd_j_prep", "prep", ""), "probe": ("wnd_j_prep", "prep", "wnd_s_probe"),
    "relay": ("wnd_j_copy", "copy", "wnd_s_relay"), "copy": ("wnd_j_copy", "copy", "wnd_s_copy"),
    "shared": ("wnd_j_copy", "copy", ""), "premux1": ("wnd_j_premux", "copy", "wnd_s_premux1"),
    "premux2": ("wnd_j_premux", "copy", "wnd_s_premux2"), "start": ("wnd_j_run", "run", "wnd_s_start"),
    "encode": ("wnd_j_run", "run", ""), "finish": ("wnd_j_finish", "run", "wnd_s_finish"),
    "save": ("wnd_j_save", "copy", "wnd_s_save"), "hold": ("wnd_j_hold", "stop", "wnd_s_hold"), "turn": ("wnd_j_turn", "prep", ""),
}


def win_job_card(jid, row: dict, jd: dict, now: float) -> dict:
    """Co ukázat na kartě převodu. row = krok a čísla od převodu (update_job_ui), jd = active_jobs[jid] (prázdné u hotového
    filmu, který čeká na místo). Vrací hotové texty – kreslí je WorkerWindow._draw_card."""
    ph = row.get("phase") or "load"
    st_key, look, step_key = WIN_JOB_PHASES.get(ph, WIN_JOB_PHASES["load"])
    state, chip = wc.T(st_key), look
    step = row.get("note") or (wc.T(step_key) if step_key else "")
    suspended = bool((jd.get("pause_guard_state") or {}).get("suspended"))
    task = jd.get("hb_task") if ph == "encode" else None
    one_step = False
    if ph == "encode" and task:
        step = wc.hb_task_label(task)
        n, of = int(task.get("n") or 0), int(task.get("of") or 0)
        one_step = bool(step) and not (of > 1 and n == of and task.get("kind") != "seek")
    if jd.get("disk_paused") and not jd.get("user_paused"):
        state, look, chip, step = wc.T("wnd_j_hold"), "stop", "stop", wc.T("wnd_s_disk")
    elif jd.get("user_paused") and (suspended or ph in ("encode", "start")):
        state, look, chip, step = wc.T("wnd_j_pause"), "stop", "stop", ""
    elif jd.get("user_paused"):
        step = wc.T("wnd_s_then_pause", step) if step else step
    elif one_step:
        look = "step"
    stopped = look == "stop"
    pct = max(0.0, min(100.0, float(row.get("prog") or 0.0)))
    info = row.get("info") or {}
    ven = wc.gpu_vendor_of_encoder(info.get("enc_id"))
    rate = ""
    if float(row.get("fps") or 0) > 0:
        rate = wc.T("wnd_fps", win_num(row["fps"], 0 if row["fps"] >= 100 else 1))
    elif float(row.get("speed") or 0) > 0:
        rate = f"{win_num(row['speed'], 0 if row['speed'] >= 100 else 1)} MB/s"
    el = float(row.get("elapsed") or 0)
    if el <= 0 and row.get("t0"):
        el = now - row["t0"]
    done_b, total_b = float(row.get("done_b") or 0), float(row.get("total_b") or 0)
    gb = 1024.0 ** 3
    eta = row.get("eta")
    if eta is None and total_b > done_b > 0 and float(row.get("speed") or 0) > 0:
        eta = (total_b - done_b) / (float(row["speed"]) * 1024 * 1024)
    left, clock = "", ""
    if ph == "hold":
        left = f"{win_num(total_b / gb)} GB" if total_b else ""
    elif eta and eta > 0:
        left = wc.T("wnd_was_left" if stopped else ("mon_eta_left_step" if one_step else "mon_eta_left"), win_dur(eta, up=True))
        if ph == "encode" and not one_step and not stopped:
            d = datetime.datetime.fromtimestamp(now + eta)
            clock = wc.T("wnd_done_at", f"{d.hour}:{d.minute:02d}")
    amount = f"{win_num(done_b / gb)} / {win_num(total_b / gb)} GB" if (total_b and done_b and ph != "hold") else ""
    return {"id": jid, "title": info.get("title") or row.get("title") or f"#{jid}", "src": info.get("src") or "",
            "titul": wc.T("wnd_titul", info["titul"]) if info.get("titul") else "", "pct": pct, "look": look, "chip": chip,
            "state": state, "step": step, "stopped": stopped, "gpu": bool(ven),
            "enc": f"{wc.GPU_VENDOR_NAMES.get(ven, 'CPU')} · {info['enc']}" if info.get("enc") and ph in ("encode", "start", "finish") else "",
            "show_pct": ph not in ("load", "probe", "hold"), "rate": "" if stopped else rate,
            "run": "" if ph == "hold" or el < 1 else wc.T("wnd_running", win_dur(el)),
            "amount": amount, "left": left, "clock": clock}


class WorkerWindow(UiWindow):
    """Okno Windows workeru ve stylu webu (2.16.0-dev.19): hlavička se stavem spojení a ovládáním, záložky Převody,
    Nastavení a Log, dole vytížení počítače. Kreslí stav aplikace (HandBrakeWorkerApp) a volá její funkce, sám nic
    nerozhoduje. Vše jen v hlavním vlákně; změna jazyka nebo tématu okno celé postaví znovu (rebuild)."""

    TABS = (("jobs", "film", "wnd_tab_jobs"), ("set", "cog", "tab_settings"), ("log", "terminal", "wnd_tab_log"))
    SECTIONS = (("conn", "server", "wnd_set_conn"), ("start", "desktop", "wnd_set_start"), ("power", "bolt", "wnd_set_power"),
                ("prep", "search", "tab_prep"), ("prog", "wrench", "wnd_set_prog"))
    SIZE, MIN_SIZE = (980, 530), (860, 440)

    def __init__(self, app):
        self.app, self.root = app, app.root
        self.tab, self.section = "jobs", "conn"
        self.log_filter = tk.StringVar(master=self.root, value="all")
        self._dlg, self._dlg_img, self._shown_mode, self._log_last = None, None, "", 0
        self.root.bind_all("<MouseWheel>", self._wheel, add="+")
        if os.name != "nt":
            self.root.bind_all("<Button-4>", self._wheel, add="+")
            self.root.bind_all("<Button-5>", self._wheel, add="+")
        self.build()
        w, h = (self.ui.px(v) for v in self.SIZE)
        self.root.minsize(*(self.ui.px(v) for v in self.MIN_SIZE))
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        self.root.geometry(f"{min(w, max(400, sw - 40))}x{min(h, max(300, sh - 80))}")
        self.root.after(1000, self._tick)

    # ------------------------------------------------------------------ stavba
    def build(self):
        """Postaví celé okno (při změně jazyka znovu – staré zůstane na obrazovce, dokud není nové hotové)."""
        with window_swap(self.root):
            self._build()

    def _build(self):
        old = list(self.root.winfo_children())
        self._dlg = None
        ui = self.ui = UiKit(self.root)
        self.root.configure(bg=TH.bg)
        self._ban, self._cards, self._logw, self._sig = {}, None, None, {}
        top = tk.Frame(self.root, bg=TH.head)
        top.pack(fill="x")
        self._build_head(top)
        self._build_controls(top)
        tk.Frame(top, bg=TH.line, height=1).pack(fill="x")
        foot = tk.Frame(self.root, bg=TH.head)
        foot.pack(side="bottom", fill="x")
        tk.Frame(foot, bg=TH.line, height=1).pack(fill="x")
        self.load_cv = tk.Canvas(foot, height=ui.px(44), bg=TH.head, bd=0, highlightthickness=0)
        self.load_cv.pack(fill="x")
        self.load_cv.bind("<Configure>", lambda e: self.draw_load())
        self.main = tk.Frame(self.root, bg=TH.bg)
        self.main.pack(fill="both", expand=True, padx=ui.px(16), pady=ui.px(12))
        self.page = None
        for c in old:
            c.destroy()
        self.show(self.tab)
        self.refresh()

    rebuild = build

    def _build_head(self, top):
        ui, px, app = self.ui, self.ui.px, self.app
        hi = self._hi = tk.Frame(top, bg=TH.head)
        hi.pack(fill="x", padx=px(16), pady=(px(10), px(8)))
        self._logo = None
        try:
            b64 = wc.render_e1_logo_png_b64("W", px(40)) or wc.render_procedural_chip_logo_png_b64("HBW", px(40))
            self._logo = tk.PhotoImage(data=b64, master=self.root)
        except Exception:
            pass
        lg = tk.Label(hi, bg=TH.head, bd=0, **({"image": self._logo} if self._logo else {}))
        lg.pack(side="left", padx=(0, px(10)))
        self._label(hi, "HB Worker", 17, "bold", TH.strong).pack(side="left")
        self.name_cv = self._cv(hi, 10, 24)
        self.name_cv.pack(side="left", padx=(px(10), 0))
        self.name_cv.bind("<Enter>", lambda e: ui.tip_show(self.name_cv, app.config.get("worker_name", "")) if self._name_cut else None)
        self.name_cv.bind("<Leave>", lambda e: ui.tip_hide())
        self._name_cut = False
        lang = (wc.get_worker_lang() or "cs").lower()
        self.lang_btn = UiButton(hi, ui, {"cs": "CZ"}.get(lang, lang.upper()), kind="mute", size="s", caret=True, command=self._lang_menu)
        self.lang_btn.pack(side="right")
        self.kofi_cv = self._cv(hi, 26, 26, cursor="hand2")
        self.kofi_cv.pack(side="right", padx=px(4))
        self.kofi_cv.bind("<Button-1>", lambda e: app.open_kofi_support())
        self.kofi_cv.bind("<Enter>", lambda e: self._kofi(True))
        self.kofi_cv.bind("<Leave>", lambda e: self._kofi(False))
        self._kofi(False)
        tk.Frame(hi, bg=TH.line, width=1, height=px(20)).pack(side="right", padx=px(8))
        self.mgr_btn = UiButton(hi, ui, wc.T("wnd_open_mgr"), icon="server", size="s", command=lambda: app.open_manager())
        self.mgr_btn.pack(side="right")
        self.state_cv = self._cv(hi, 10, 26)
        self.state_cv.pack(side="right", padx=(0, px(10)))
        hi.bind("<Configure>", lambda e: self._draw_name())
        tk.Frame(top, bg=TH.head_line, height=1).pack(fill="x")

    def _build_controls(self, top):
        ui, px, app = self.ui, self.ui.px, self.app
        n = self._ctl = tk.Frame(top, bg=TH.head)
        n.pack(fill="x", padx=px(16), pady=px(8))
        self.tabs_cv = tk.Canvas(n, height=px(40), width=10, bg=TH.head, bd=0, highlightthickness=0, cursor="hand2", takefocus=1)
        self.tabs_cv.pack(side="left")
        self.tabs_cv.bind("<Button-1>", lambda e: self._tab_click(e.x))
        self.tabs_cv.bind("<Left>", lambda e: self._tab_step(-1))
        self.tabs_cv.bind("<Right>", lambda e: self._tab_step(1))
        self.tabs_cv.bind("<FocusIn>", lambda e: self._draw_tabs())
        self.tabs_cv.bind("<FocusOut>", lambda e: self._draw_tabs())
        self._tab_geo = []
        UiButton(n, ui, wc.T("wnd_quit"), icon="stop-sign", kind="danger", command=app.request_stop).pack(side="right")
        self.pause_btn = UiButton(n, ui, wc.T("wnd_pause"), icon="pause", kind="sec", command=app.toggle_pause_running_jobs)
        self.pause_btn.pack(side="right", padx=px(8))
        self.mode_btn = UiButton(n, ui, "", icon="bolt", caret=True, command=self._mode_menu)
        self.mode_btn.pack(side="right")
        f = tk.Frame(n, bg=TH.head)
        f.pack(side="right", padx=(0, px(14)))
        UiSwitch(f, ui, app.accept_var, lambda v: app.set_accept_jobs(v), intake=True, size=1.15).pack(side="right")
        self.intake_lbl = self._label(f, wc.T("wrk_intake_short"), 12, "bold", TH.label)
        self.intake_lbl.pack(side="right", padx=(0, px(8)))
        n.bind("<Configure>", lambda e: self.refresh_controls())

    # ------------------------------------------------------------------ hlavička a ovládání
    def _kofi(self, hover):
        """Kafe, večer pivo (stejně jako na webu); funkce a odkaz jsou v aplikaci."""
        self._kofi_hover = hover
        c = self.kofi_cv
        c.delete("all")
        self._kofi_img = self.app._get_kofi_image(hover, self.ui.px(22))
        if self._kofi_img is not None:
            c.create_image(self.ui.px(13), self.ui.px(13), image=self._kofi_img)
        self.ui.tip_show(c, self.app._kofi_tooltip_text()) if hover else self.ui.tip_hide()

    def refresh_kofi(self):
        self._kofi(self._kofi_hover)

    def _draw_name(self):
        """Verze a jméno workeru; dlouhé jméno se zkrátí podle místa, na úzkém okně zůstane z „Otevřít Manager“ ikona."""
        ui, px, c = self.ui, self.ui.px, self.name_cv
        room = self._hi.winfo_width()
        if room <= 1:
            return
        others = sum(w.winfo_reqwidth() for w in self._hi.winfo_children() if w not in (c, self.mgr_btn)) + px(10 + 10 + 10 + 8 + 16)
        mgr_w = ui.font(11, "bold").measure(wc.T("wnd_open_mgr")) + px(9 * 2 + 14 + 6)
        name, ver, f = str(self.app.config.get("worker_name") or ""), "v" + CURRENT_VERSION, ui.font(11, "bold")
        ver_w = ui.font(11, "bold", True).measure(ver) + px(14)
        left = room - others - ver_w - px(8 + 14 + 16)
        wide = left - mgr_w >= min(f.measure(name), px(90))
        self.mgr_btn.set(text=wc.T("wnd_open_mgr") if wide else "", tip="" if wide else wc.T("wnd_open_mgr"))
        shown = ui.fit(name, f, max(px(40), left - (mgr_w if wide else px(26))))
        self._name_cut = shown != name
        c.delete("all")
        x = ui.chip(c, 0, px(12), ver, "sky", mono=True, bg=TH.head)
        x = ui.chip(c, x + px(8), px(12), shown, "slate", icon="desktop", bg=TH.head)
        c.config(width=x + 1)

    def _draw_tabs(self):
        ui, px, c = self.ui, self.ui.px, self.tabs_cv
        h, f, x, geo = px(40), ui.font(12, "bold"), px(4), []
        count = len(self.app._job_ui_order)
        items = [(k, ic, wc.T(t).upper(), str(count) if k == "jobs" and count else "") for k, ic, t in self.TABS]
        for k, ic, t, n in items:
            w = px(14) * 2 + px(24) + f.measure(t) + (px(28) if n else 0)
            geo.append((k, x, w))
            x += w + px(4)
        self._tab_geo = geo
        c.delete("all")
        c.config(width=x)
        ui.draw_box(c, 0, 0, x, h, px(12), TH.head, TH.accent if c.focus_get() is c else TH.line, TH.head)
        for (k, ic, t, n), (_, x, w) in zip(items, geo):
            on = k == self.tab
            if on:
                ui.draw_box(c, x, px(4), x + w, h - px(4), px(9), TH.tab_on, TH.tab_on_line, TH.head)
            tx = x + px(14)
            c.create_image(tx, h // 2, image=ui.icon(ic, TH.accent if on else TH.muted, 16), anchor="w")
            tx += px(24)
            c.create_text(tx, h // 2, text=t, fill=TH.accent_t if on else TH.tab_off, font=f, anchor="w")
            if n:
                tx += f.measure(t) + px(8)
                ui.draw_box(c, tx, h // 2 - px(9), tx + px(20), h // 2 + px(9), px(9), TH.accent_fill, None, TH.tab_on if on else TH.head)
                c.create_text(tx + px(10), h // 2, text=n, fill=TH.on_fill, font=ui.font(11, "bold"))

    def _tab_click(self, x):
        for k, a, w in self._tab_geo:
            if a <= x < a + w:
                self.show(k)

    def _tab_step(self, d):
        keys = [t[0] for t in self.TABS]
        self.show(keys[max(0, min(len(keys) - 1, keys.index(self.tab) + d))])
        return "break"

    def _lang_menu(self):
        self._menu(self.lang_btn, [(str(x.get("code")), str(x.get("label"))) for x in wc.get_available_langs()],
                   (wc.get_worker_lang() or "cs").lower(), self.app.set_ui_language)

    def modes(self):
        """Režimy výkonu pro tento počítač (úsporná jádra jen u procesoru, který je má)."""
        hyb = bool((self.app.hybrid_cpu or {}).get("is_hybrid"))
        return [(m, wc.T(k)) for m, k in (("AUTO", "wnd_mode_auto"), ("FULL", "wnd_mode_full"), ("ECO", "wnd_mode_eco"),
                                          ("NIGHT", "wnd_mode_night"), ("HYBRID_ECO", "wnd_mode_hybrid"), ("CUSTOM", "wnd_mode_custom"))
                if m != "HYBRID_ECO" or hyb or self.app.power_mode == m]

    def _mode_menu(self):
        self._menu(self.mode_btn, self.modes(), self.app.power_mode, self.app.set_power_mode)

    def mode_text(self) -> str:
        """„Auto · plný“ – zvolený režim a u Auto / Noční i to, jak se teď převádí."""
        a = self.app
        names = {"AUTO": "wnd_mode_auto", "FULL": "wnd_mode_full", "ECO": "wnd_mode_eco", "NIGHT": "wnd_mode_night",
                 "HYBRID_ECO": "wnd_mode_hybrid", "CUSTOM": "wnd_mode_custom"}
        t = wc.T(names.get(a.power_mode, "wnd_mode_auto"))
        if a.power_mode in ("AUTO", "NIGHT"):
            t += " · " + wc.T(names.get(a.resolve_windows_power_mode(), "wnd_mode_full")).lower()
        return t

    def refresh_controls(self):
        a = self.app
        with a.jobs_lock:
            n = len(a.active_jobs)
            paused = any(bool(d.get("user_paused")) for d in a.active_jobs.values())
        narrow = 1 < self._ctl.winfo_width() < self.ui.px(920)
        t = wc.T("wnd_resume" if paused else "wnd_pause")
        self.pause_btn.set(text="" if narrow else t, tip=t if narrow else "", icon="play" if paused else "pause",
                           kind="amber" if paused else "sec", enabled=n > 0)
        self.mode_btn.set(text=self.mode_text())
        self.intake_lbl.config(fg=TH.label if a.accept_jobs else TH.muted)

    def power_changed(self):
        """Režim výkonu se změnil (tady, u hodin nebo z Manageru) nebo Auto přešel mezi plným a úsporným."""
        self.refresh_controls()
        if self.tab == "set" and self.section == "power" and self._shown_mode != (self.app.power_mode, wc.night_hours_text()):
            self.show("set")

    # ------------------------------------------------------------------ překreslování
    def visible(self) -> bool:
        try:
            return not self.app.is_in_tray and bool(self.root.winfo_viewable())
        except tk.TclError:
            return False

    def _tick(self):
        """Jednou za sekundu: uplynulý čas, průběh aktualizace, skeny pro Přípravu – jen když je okno vidět."""
        try:
            if self.visible():
                self.refresh(live=True)
        except tk.TclError:
            pass
        finally:
            try:
                self.root.after(1000, self._tick)
            except tk.TclError:
                pass

    def _changed(self, key, sig) -> bool:
        if self._sig.get(key) == sig:
            return False
        self._sig[key] = sig
        return True

    def refresh(self, live: bool = False):
        """Celé okno podle stavu aplikace; kreslí jen to, co se změnilo."""
        kind, text = self.app.win_state()
        if self._changed("state", (kind, text)):
            self.state_cv.delete("all")
            self.state_cv.config(width=self.ui.pill(self.state_cv, 0, self.ui.px(13), text, kind) + 1)
            self._draw_name()
        if self._changed("name", self.app.config.get("worker_name")):
            self._draw_name()
        self.refresh_controls()
        if self._changed("tabs", (self.tab, len(self.app._job_ui_order))):
            self._draw_tabs()
        if self.tab == "jobs":
            self._refresh_banners()
            self.draw_jobs()
        elif self.tab == "set" and not live:
            self._refresh_notes()
        elif self.tab == "log":
            self.log_new()

    def show(self, tab, section=None):
        """Přepne záložku (a část Nastavení)."""
        self.tab = tab if tab in ("jobs", "set", "log") else "jobs"
        if section:
            self.section = section
        with window_swap(self.main):
            old, self._ban, self._cards, self._logw = self.page, {}, None, None
            self._notes, self._flash = {}, {}
            self.page = tk.Frame(self.main, bg=TH.bg)
            {"jobs": self._page_jobs, "set": self._page_set, "log": self._page_log}[self.tab](self.page)
            if old is not None:
                old.destroy()
            self.page.pack(fill="both", expand=True)
            self._sig.pop("tabs", None)
            self.refresh()

    # ------------------------------------------------------------------ Převody
    def _page_jobs(self, p):
        self._ban_box = tk.Frame(p, bg=TH.bg)
        self._ban_box.pack(fill="x")
        self._cards = UiScroll(p, self.ui, canvas_only=True)
        self._cards.pack(fill="both", expand=True)
        self._cards.cv.bind("<Configure>", lambda e: self.draw_jobs(force=True))

    def _refresh_banners(self):
        want = self.app.win_banners()[:3]
        ids = [b["id"] for b in want]
        gone = [k for k in self._ban if k not in ids]
        for k in gone:
            self._ban.pop(k).destroy()
        order = list(self._ban)
        for b in want:
            w = self._ban.get(b["id"])
            if w is None:
                w = self._ban[b["id"]] = _UiBanner(self._ban_box, self.ui)
            w.set(b)
        if [k for k in order if k in ids] != ids:
            for k in ids:                               # nový pruh patří podle důležitosti, ne na konec
                self._ban[k].pack_forget()
                self._ban[k].pack(fill="x", pady=(0, self.ui.px(10)))
        if gone and not ids:
            self._ban_box.configure(height=1)           # prázdný rámec se sám nezmenší, nad kartami by zůstala mezera

    def focus_url(self):
        b = self._ban.get("url")
        if b is not None:
            b.focus_entry()

    def draw_jobs(self, force=False):
        if self._cards is None:
            return
        a, c, px = self.app, self._cards.cv, self.ui.px
        w, h = c.winfo_width(), c.winfo_height()
        if w <= 1:
            return
        now = time.time()
        with a.jobs_lock:
            jds = {str(k): dict(v) for k, v in a.active_jobs.items()}
        cards = [win_job_card(sid, a._job_ui_rows[sid], jds.get(sid) or {}, now) for sid in a._job_ui_order if sid in a._job_ui_rows]
        idle = None if cards else a.win_idle()
        if not self._changed("cards", repr((w, h, cards, idle))) and not force:
            return
        c.delete("all")
        if not cards:
            self._draw_idle(c, w, h, idle)
            c.configure(scrollregion=(0, 0, w, h))
            return
        y = 0
        for card in cards:
            y = self._draw_card(c, y, w, card) + px(10)
        c.configure(scrollregion=(0, 0, w, max(h, y - px(10))))

    def _draw_idle(self, c, w, h, d):
        ui, px = self.ui, self.ui.px
        ui.draw_box(c, 0, 0, w, h, px(12), TH.card, TH.line, TH.bg)
        col, y, r = {"ok": TH.ok, "warn": TH.warn}.get(d["tone"], TH.dim), h // 2, px(44)
        bg, ln = ui_mix(col, TH.card, .16), ui_mix(col, TH.card, .5)
        ui.draw_box(c, w // 2 - r // 2, y - px(52), w // 2 - r // 2 + r, y - px(52) + r, r // 2, bg, ln, TH.card)
        c.create_image(w // 2, y - px(30), image=ui.icon(d["icon"], col, 22))
        f, fs = ui.font(14, "bold"), ui.font(12)
        c.create_text(w // 2, y + px(14), text=ui.fit(d["title"], f, w - px(40)), fill=TH.text, font=f)
        if d.get("sub"):
            c.create_text(w // 2, y + px(27), text=d["sub"], fill=TH.muted, font=fs, width=max(50, w - px(60)), justify="center", anchor="n")

    def _draw_card(self, c, y0, w, j):
        """Karta převodu: název výstupu, zdroj, pruh, stav s krokem, vpravo zbývající čas. Vrátí spodní okraj."""
        ui, px = self.ui, self.ui.px
        edge, bar, pct_c = TH.job[j["look"]]
        y1 = y0 + px(104)
        ui.accent_box(c, 0, y0, w, y1, px(12), TH.card, TH.line, edge)
        l, r = px(20), w - px(18)
        f, fm, pt, pw = ui.font(14, "bold"), ui.font(16, "bold", True), "", 0
        if j["show_pct"]:
            pt = f"{win_num(j['pct'])} %"
            pw = fm.measure(pt) + px(16)
            c.create_text(r, y0 + px(21), text=pt, fill=pct_c, font=fm, anchor="e")
        c.create_text(l, y0 + px(20), text=ui.fit(j["title"], f, r - l - pw), fill=TH.text, font=f, anchor="w")
        fs = ui.font(11)
        if j["src"]:
            tail = f" · {j['titul']}" if j["titul"] else ""
            c.create_image(l, y0 + px(40), image=ui.icon("film", TH.dim, 13), anchor="w")
            c.create_text(l + px(19), y0 + px(40), text=ui.fit(j["src"], fs, r - l - px(19) - pw - fs.measure(tail)) + tail,
                          fill=TH.muted, font=fs, anchor="w")
        ui.bar(c, l, y0 + px(54), r, px(8), j["pct"] / 100.0, bar, TH.track, TH.card)
        y, ft, fb = y0 + px(82), ui.font(12), ui.font(12, "bold")
        x2 = r
        for t, col, fo in ((j["clock"] and " · " + j["clock"], TH.muted, ft), (j["left"], TH.muted if j["stopped"] else TH.strong, fb if not j["stopped"] else ft),
                           (j["amount"] and j["amount"] + "   ", TH.muted, ft)):
            if t:
                c.create_text(x2, y, text=t, fill=col, font=fo, anchor="e")
                x2 -= fo.measure(t)
        # zleva podle důležitosti; co se na úzké okno nevejde, vynechá se (stav zůstane vždy)
        room, fr = x2 - l - px(12), ui.font(12, "normal", True)

        def chip_w(t, icon=None, tag=False):
            return ui.font(10 if tag else 11, "normal" if tag else "bold", tag).measure(t) + px(12 if tag else 14) + (px(16) if icon else 0) + px(6)
        gi = "gpu" if j["gpu"] else "cpu"
        items = [(0, "state", chip_w(j["state"])), (3, "enc", chip_w(j["enc"], gi) if j["enc"] else 0), (1, "step", chip_w(j["step"]) if j["step"] else 0),
                 (4, "id", chip_w(f"#{j['id']}", tag=True) + px(4)), (2, "rate", fr.measure(j["rate"]) + px(14) if j["rate"] else 0),
                 (5, "run", ft.measure(j["run"]) if j["run"] else 0)]
        keep = {k for _, k, wd in items if wd}
        for _, k, wd in sorted(items, reverse=True):
            if sum(i[2] for i in items if i[1] in keep) > room and k != "state":
                keep.discard(k)
        x = l
        for _, k, _w in items:
            if k not in keep:
                continue
            if k == "state":
                x = ui.chip(c, x, y, j["state"], j["chip"]) + px(6)
            elif k == "enc":
                x = ui.chip(c, x, y, j["enc"], "hw" if j["gpu"] else "slate", icon=gi) + px(6)
            elif k == "step":
                x = ui.chip(c, x, y, j["step"], "sky") + px(6)
            elif k == "id":
                x = ui.chip(c, x, y, f"#{j['id']}", "tag") + px(10)
            else:
                c.create_text(x, y, text=j[k], fill=TH.text2 if k == "rate" else TH.muted, font=fr if k == "rate" else ft, anchor="w")
                x += (fr if k == "rate" else ft).measure(j[k]) + px(14)
        return y1

    # ------------------------------------------------------------------ vytížení (patička)
    def draw_load(self):
        """CPU, RAM, grafiky a místo na disku pro převody: modře převody, šedě celý počítač (jako karta workeru na webu)."""
        c, ui, px = self.load_cv, self.ui, self.ui.px
        w = c.winfo_width()
        items = self.app.win_load()
        c.delete("all")
        if w <= 1 or not items:
            return
        pad, gap, y = px(16), px(22), px(22)
        fb, fm = ui.font(11, "bold"), ui.font(11, "normal", True)

        def widths(with_hb):
            return [fb.measure(i["lbl"]) + px(8) + (px(6) if i["bar"] else 0) + fm.measure(i["text"]) +
                    ((px(8) + fm.measure(i["hb"])) if i["hb"] and with_hb else 0) for i in items]
        for with_hb in (True, False):                 # na úzkém okně nejdřív zmizí podíl převodů, pak místo na disku
            ws = widths(with_hb)
            bars = sum(1 for i in items if i["bar"])
            bw = (w - 2 * pad - gap * (len(items) - 1) - sum(ws)) // max(1, bars)
            if bw >= px(44):
                break
        if bw < px(30) and len(items) > 2:
            items = [i for i in items if i["bar"]]
            ws = widths(False)
            bw = max(px(16), (w - 2 * pad - gap * (len(items) - 1) - sum(ws)) // max(1, len(items)))
        x = pad
        for i in items:
            c.create_text(x, y, text=i["lbl"], fill=TH.muted, font=fb, anchor="w")
            x += fb.measure(i["lbl"]) + px(8)
            if i["bar"]:
                ui.bar(c, x, y - px(4), x + bw, px(8), i["frac_hb"], TH.load_hb, TH.load_track, TH.head,
                       frac2=i["frac"], color2=TH.warn if i.get("warn") else TH.load_sys)
                x += bw + px(6)
            c.create_text(x, y, text=i["text"], fill=TH.warn_t if i.get("warn") else TH.label, font=fm, anchor="w")
            x += fm.measure(i["text"])
            if i["hb"] and with_hb:
                c.create_text(x + px(8), y, text=i["hb"], fill=TH.accent, font=fm, anchor="w")
                x += px(8) + fm.measure(i["hb"])
            x += gap

    # ------------------------------------------------------------------ Nastavení
    def _page_set(self, p):
        ui, px = self.ui, self.ui.px
        h, sw = px(38) * len(self.SECTIONS) + px(12), px(184)
        side = self.side_cv = tk.Canvas(p, width=sw, height=h, bg=TH.bg, bd=0, highlightthickness=0, cursor="hand2", takefocus=1)
        side.pack(side="left", anchor="n", padx=(0, px(12)))
        side.bind("<Button-1>", lambda e: self._section((e.y - px(6)) // px(38)))
        side.bind("<Up>", lambda e: self._section(self._sec_i() - 1))
        side.bind("<Down>", lambda e: self._section(self._sec_i() + 1))
        side.bind("<FocusIn>", lambda e: self._draw_side())
        side.bind("<FocusOut>", lambda e: self._draw_side())
        self._draw_side()
        right = tk.Frame(p, bg=TH.bg)
        right.pack(side="left", fill="both", expand=True)
        self._right, self._unsaved_bar = right, None
        sc = UiScroll(right, ui)
        sc.pack(fill="both", expand=True)
        card = UiCard(sc.body, ui)
        card.pack(fill="x")
        getattr(self, "_set_" + self.section)(card.body)
        self._refresh_notes()

    def _sec_i(self):
        return [s[0] for s in self.SECTIONS].index(self.section)

    def _section(self, i):
        i = max(0, min(len(self.SECTIONS) - 1, int(i)))
        had = self.side_cv.focus_get() is self.side_cv
        self.show("set", self.SECTIONS[i][0])
        if had:
            self.side_cv.focus_set()

    def _draw_side(self):
        ui, px, c = self.ui, self.ui.px, self.side_cv
        c.delete("all")
        w, h = px(184), px(38) * len(self.SECTIONS) + px(12)
        ui.draw_box(c, 0, 0, w, h, px(12), TH.card, TH.accent if c.focus_get() is c else TH.line, TH.bg)
        for i, (k, ic, t) in enumerate(self.SECTIONS):
            y, on = px(6) + i * px(38), k == self.section
            if on:
                ui.draw_box(c, px(6), y, px(178), y + px(38), px(8), TH.side_on, TH.side_on_line, TH.card)
            c.create_image(px(18), y + px(19), image=ui.icon(ic, TH.accent if on else TH.muted, 16), anchor="w")
            c.create_text(px(42), y + px(19), text=wc.T(t), fill=TH.side_on_t if on else TH.text2, font=ui.font(12, "bold"), anchor="w")
            if k == "conn" and self.app.conn_changed():        # neuložená změna čeká i po přepnutí jinam
                ui.draw_box(c, px(164), y + px(15), px(172), y + px(23), px(4), TH.warn, None, TH.side_on if on else TH.card)

    def _title(self, b, t, sub=""):
        self._label(b, t, 14, "bold").pack(anchor="w")
        if sub:
            self._wrap(self._label(b, sub, 11, fg=TH.muted, justify="left"), b).pack(anchor="w", pady=(self.ui.px(1), 0))

    def saved(self, key):
        """„✓ Uloženo“ vedle volby, zmizí po třech sekundách."""
        c = self._flash.get(key)
        ui, px = self.ui, self.ui.px
        try:
            f, t = ui.font(11, "bold"), wc.T("set_saved")
            c.delete("all")
            c.config(width=px(18) + f.measure(t) + 2)
            c.create_image(0, px(10), image=ui.icon("check", TH.ok, 14), anchor="w")
            c.create_text(px(18), px(10), text=t, fill=TH.ok_t, font=f, anchor="w")

            def _off():
                try:
                    c.delete("all")
                    c.config(width=1)
                except tk.TclError:
                    pass
            c.after(3000, _off)
        except (AttributeError, tk.TclError):
            pass

    def _note(self, key, parent):
        """Místo pro měnící se poznámku („✓ čtení v pořádku“, „⚠ složka není dostupná“) – obsah dodá _refresh_notes."""
        c = tk.Canvas(parent, width=1, height=self.ui.px(18), bg=str(parent.cget("bg")), bd=0, highlightthickness=0)
        self._notes[key] = c
        return c

    def _refresh_notes(self):
        """Poznámky u polí Připojení, lišta neuložených změn a proměnlivé části ostatních oddílů."""
        ui, px = self.ui, self.ui.px
        for key, (tone, text) in self.app.win_notes().items():
            c = self._notes.get(key)
            if c is None or not self._changed("note_" + key, (tone, text, str(c))):
                continue
            c.delete("all")
            if not text:
                c.config(width=1)
                continue
            f = ui.font(11)
            ico, col, col_t = {"ok": ("check", TH.ok, TH.ok_t), "relay": ("relay", TH.accent, TH.accent_t), "upd": ("arrow-up-circle", TH.accent, TH.accent_t)}.get(tone, ("alert", TH.warn, TH.warn_t))
            c.config(width=px(17) + f.measure(text) + 2)
            c.create_image(0, px(9), image=ui.icon(ico, col, 13), anchor="w")
            c.create_text(px(17), px(9), text=text, fill=col_t, font=f, anchor="w")
        if self.section == "conn":
            self._refresh_unsaved()
        elif self.section == "start":
            self._refresh_autostart()
        elif self.section == "prog":
            self._refresh_gpu()
        self._draw_side()

    def _field(self, b, key, title, var, btn=None):
        ui, px = self.ui, self.ui.px
        hh = tk.Frame(b, bg=TH.card)
        hh.pack(fill="x", pady=(px(10), px(4)))
        self._label(hh, title, 12, "bold", TH.text2).pack(side="left")
        self._note(key, hh).pack(side="left", padx=px(10))
        q = tk.Frame(b, bg=TH.card)
        q.pack(fill="x")
        if btn:
            UiButton(q, ui, btn[0], icon=btn[1], command=btn[2]).pack(side="right", padx=(px(8), 0))
        UiEntry(q, ui, var, on_return=self._save_conn).pack(side="left", fill="x", expand=True)

    def _set_conn(self, b):
        a = self.app
        self._title(b, wc.T("wnd_set_conn"), wc.T("wnd_conn_d"))
        self._field(b, "url", wc.T("wnd_f_url"), a.url_var, (wc.T("wnd_find"), "search", a.discover_manager_clicked))
        self._field(b, "name", wc.T("wnd_f_name"), a.name_var)
        self._field(b, "in", wc.T("wnd_f_in"), a.in_var, (wc.T("wnd_pick"), "folder", a.browse_in))
        self._field(b, "out", wc.T("wnd_f_out"), a.out_var, (wc.T("wnd_pick"), "folder", a.browse_out))
        # 2.17.0-dev.7: smazané nebo přepsané složky vrátit na ty z Nastavení Manageru
        UiButton(b, self.ui, wc.T("wnd_mgr_folders"), icon="refresh", size="s", command=a.folders_from_manager_clicked,
                 tip=wc.T("wnd_mgr_folders_tip")).pack(anchor="w", pady=(self.ui.px(12), 0))

    def _refresh_unsaved(self):
        """Lišta „Neuložené změny“ u Připojení."""
        want, px = self.app.conn_changed(), self.ui.px
        if want and self._unsaved_bar is None:
            k = self._unsaved_bar = UiCard(self._right, self.ui, pad=10, line=TH.select)
            k.pack(side="bottom", fill="x", pady=(px(10), 0), before=self._right.winfo_children()[0])
            self._label(k.body, wc.T("sec_net_unsaved"), 12, "bold", TH.warn_t).pack(side="left", padx=px(6))
            UiButton(k.body, self.ui, wc.T("wnd_save_check"), icon="save", kind="pri", command=self._save_conn).pack(side="right")
            UiButton(k.body, self.ui, wc.T("ed_close_discard"), command=self.app.discard_conn).pack(side="right", padx=px(8))
        elif not want and self._unsaved_bar is not None:
            self._unsaved_bar.destroy()
            self._unsaved_bar = None

    def _save_conn(self):
        self.app.save_config()
        self._refresh_notes()

    def conn_edited(self):
        """Uživatel (nebo Manager) změnil pole Připojení."""
        if self.tab == "set":
            self._refresh_notes()

    def _set_start(self, b):
        a, ui = self.app, self.ui
        self._title(b, wc.T("wnd_set_start"))

        def ch(key, fn):
            def _f(_v=None):
                fn()
                self.saved(key)
            return _f
        self._row(b, wc.T("wnd_auto"), wc.T("wnd_auto_d"), lambda r: UiSegment(
            r, ui, [("off", wc.T("wnd_auto_off")), ("after_login", wc.T("wnd_auto_on"))], a.autostart_mode_var,
            ch("auto", a.on_autostart_mode_changed)), first=True, key="auto")
        self._auto_box = tk.Frame(b, bg=TH.card)
        self._auto_box.pack(fill="x")
        self._row(b, wc.T("wnd_tray"), wc.T("wnd_tray_d"), lambda r: UiSwitch(r, ui, a.start_tray_var, ch("tray", a.on_tray_checkbox_changed)), key="tray")
        self._row(b, wc.T("wnd_x"), wc.T("wnd_x_d"), lambda r: UiSwitch(r, ui, a.skip_prompt_var, ch("x", a.on_tray_checkbox_changed)), key="x")
        self._row(b, wc.T("wnd_desk"), "", lambda r: UiSwitch(r, ui, a.desk_sc_var, ch("desk", a.on_shortcuts_pref_changed)), key="desk")
        self._row(b, wc.T("wnd_smenu"), "", lambda r: UiSwitch(r, ui, a.smenu_sc_var, ch("smenu", a.on_shortcuts_pref_changed)), key="smenu")

    def _refresh_autostart(self):
        """Upozornění na naplánovanou úlohu Windows (chybí, je stará, čeká se na povolení) s tlačítkem opravy."""
        d, ui, px = self.app.autostart_note(), self.ui, self.ui.px
        if not self._changed("auto_note", (d, str(self._auto_box))):
            return
        for c in self._auto_box.winfo_children():
            c.destroy()
        if not d:
            tk.Frame(self._auto_box, bg=TH.card, height=1).pack()
            return
        fill, line, edge, fg = TH.banner[{"info": "sky", "err": "rose"}.get(d["tone"], "amber")][:4]
        k = UiCard(self._auto_box, ui, pad=10, fill=fill, line=line)
        k.pack(fill="x", pady=(px(8), 0))
        if d.get("btn"):
            UiButton(k.body, ui, d["btn"], icon="wrench", kind="warn", size="s", enabled=d["enabled"],
                     command=self.app.repair_autostart_task_clicked).pack(side="right", padx=(px(10), 0))
        self._wrap(self._label(k.body, d["msg"], 11, "bold", fg, justify="left"), k.body, px(190) if d.get("btn") else 0).pack(side="left")

    def _set_power(self, b):
        a, ui, px = self.app, self.ui, self.ui.px
        self._shown_mode = (a.power_mode, wc.night_hours_text())
        hyb = a.hybrid_cpu or {}
        tot = int(hyb.get("total_threads") or (os.cpu_count() or 1))
        self._title(b, wc.T("wnd_set_power"), wc.T("wnd_cpu", WINDOWS_CPU_NAME, int(hyb.get("physical_cores") or tot), tot))
        self._row(b, wc.T("wnd_mode"), wc.T("wnd_mode_d_" + a.power_mode.lower(), *(wc.night_hours_text() if a.power_mode == "NIGHT" else ())), lambda r: tk.Frame(r, bg=TH.card, width=1, height=1), first=True, key="mode")
        g = tk.Frame(b, bg=TH.card)
        g.pack(fill="x", pady=(px(8), 0))
        UiSegment(g, ui, self.modes(), a.power_var, a.set_power_mode).pack(side="left")
        if a.power_mode == "CUSTOM":
            self._core_grid(b, hyb, tot)
        self._row(b, wc.T("wnd_sleep"), wc.T("wnd_sleep_d"), lambda r: UiSegment(
            r, ui, [("encoding", wc.T("wnd_sleep_enc")), ("always", wc.T("wnd_sleep_always")), ("off", wc.T("wnd_sleep_off"))],
            a.sleep_mode_var, lambda v: (a.on_sleep_mode_changed(), self.saved("sleep"))), key="sleep")
        blocked = a.wake_timers_blocked()
        self._row(b, wc.T("wnd_wake"), wc.T("wnd_wake_blocked" if blocked else "wnd_wake_d"), lambda r: UiSwitch(
            r, ui, a.wake_check_var, lambda v: (a.on_wake_check_changed(), self.saved("wake")), enabled=not blocked,
            tip=wc.T("wrk_cap_wake_disabled") if blocked else ""), key="wake")

    def _core_grid(self, b, hyb, tot):
        """Výběr vláken procesoru pro režim Vybraná jádra."""
        a, ui, px = self.app, self.ui, self.ui.px
        g = tk.Frame(b, bg=TH.card)
        g.pack(fill="x", pady=(px(10), 0))
        q = tk.Frame(g, bg=TH.card)
        q.pack(side="right", anchor="n")
        presets = [("all", "wnd_cores_all")]
        if hyb.get("has_smt"):
            presets.append(("no_smt", "wnd_cores_phys"))
        if hyb.get("is_hybrid"):
            presets += [("p_only", "wnd_cores_p"), ("e_only", "wnd_cores_e")]
        for i, (k, t) in enumerate(presets):
            UiButton(q, ui, wc.T(t), size="s", command=lambda k=k: a.apply_custom_cpu_preset(k)).grid(row=i // 2, column=i % 2, sticky="e", padx=(px(6), 0), pady=(0, px(6)))
        c = self.core_cv = tk.Canvas(g, height=px(30), bg=TH.card, bd=0, highlightthickness=0, cursor="hand2")
        c.pack(side="left", fill="x", expand=True)
        self._core_geo = (tot, set(hyb.get("e_core_indices") or []) if hyb.get("is_hybrid") else set())
        c.bind("<Configure>", lambda e: self.draw_cores())
        c.bind("<Button-1>", self._core_click)

    def _core_cols(self):
        return max(4, (self.core_cv.winfo_width() + self.ui.px(4)) // self.ui.px(34))

    def draw_cores(self):
        try:
            c, ui, px = self.core_cv, self.ui, self.ui.px
            if c.winfo_width() <= 1:
                return
        except (AttributeError, tk.TclError):
            return
        tot, e_set = self._core_geo
        cols = self._core_cols()
        c.config(height=((tot + cols - 1) // cols) * px(32))
        sel = set(self.app.custom_cores) if self.app.custom_cores else set(range(tot))
        c.delete("all")
        f = ui.font(11, "normal", True)
        for i in range(tot):
            x, y, on, eco = (i % cols) * px(34), (i // cols) * px(32), i in sel, i in e_set
            fill = (TH.ecore_on if eco else TH.core_on) if on else TH.core_off
            ui.draw_box(c, x, y, x + px(30), y + px(28), px(6), fill, (TH.ecore_on_line if eco else TH.core_on_line) if on else TH.core_off_line, TH.card)
            c.create_text(x + px(15), y + px(14), text=str(i), fill=TH.on_fill if on else TH.dim, font=f)

    def _core_click(self, e):
        i = (e.y // self.ui.px(32)) * self._core_cols() + e.x // self.ui.px(34)
        if 0 <= i < self._core_geo[0] and e.x // self.ui.px(34) < self._core_cols():
            self.app.toggle_custom_core_idx(int(i))

    def _set_prep(self, b):
        a, ui = self.app, self.ui
        self._title(b, wc.T("tab_prep"), wc.T("wnd_prep_d"))
        ch = lambda key: lambda v: (a.on_svc_help_changed(), self.saved(key))
        self._row(b, wc.T("wnd_help"), win_plural("wnd_help_d", a.svc_max_slots()), lambda r: UiSegment(
            r, ui, [("busy", wc.T("wrk_svc_help_busy")), ("idle", wc.T("wrk_svc_help_idle")), ("off", wc.T("wrk_svc_help_off"))],
            a.svc_help_var, ch("help")), key="help")
        self._row(b, wc.T("wnd_help_paused"), wc.T("wnd_help_paused_d"), lambda r: UiSwitch(r, ui, a.svc_paused_var, ch("helpp")), key="helpp")

    def _set_prog(self, b):
        a, ui = self.app, self.ui
        diag = a.cached_diag or {}
        hb = str(diag.get("hb_version") or "")
        bits = [f"HB Worker {CURRENT_VERSION}", f"HandBrake {hb}" if hb[:1].isdigit() else "", a.toolset_text()]
        self._title(b, wc.T("wnd_set_prog"), " · ".join(x for x in bits if x))
        _, self._gpu_lbl = self._row(b, wc.T("wrk_gpu_lbl"), " ", lambda r: UiButton(
            r, ui, wc.T("wrk_gpu_retest_btn"), icon="refresh", size="s", tip=wc.T("wrk_gpu_retest_tip"), command=a.retest_gpu))
        self._row(b, wc.T("wnd_folder"), APP_ROOT_PATH, lambda r: UiButton(r, ui, wc.T("wnd_open"), icon="folder", size="s", command=a.open_worker_folder))
        self._row(b, wc.T("wnd_uninstall"), wc.T("wnd_uninstall_d"), lambda r: UiButton(
            r, ui, wc.T("wnd_uninstall"), icon="trash", kind="danger", size="s", command=a.prompt_uninstall_worker))

    def _refresh_gpu(self):
        t = self.app.gpu_text()
        if self._changed("gpu", (t, str(self._gpu_lbl))):
            self._gpu_lbl.config(text=t)

    # ------------------------------------------------------------------ Log
    def _page_log(self, p):
        ui, px, a = self.ui, self.ui.px, self.app
        t = tk.Frame(p, bg=TH.bg)
        t.pack(fill="x", pady=(0, px(10)))
        UiSegment(t, ui, [("all", wc.T("wnd_log_all")), ("jobs", wc.T("wnd_log_jobs")), ("err", wc.T("wnd_log_err"))], self.log_filter,
                  lambda v: self._fill_log()).pack(side="left")
        UiButton(t, ui, wc.T("wnd_log_file"), icon="folder", command=a.open_log_file).pack(side="right")
        self.copy_btn = UiButton(t, ui, wc.T("logs_copy_btn"), icon="copy", command=self._copy_log)
        self.copy_btn.pack(side="right", padx=px(8))
        k = UiCard(p, ui, pad=12, fill=TH.log_bg, expand=True)
        k.pack(fill="both", expand=True)
        tx = self._logw = tk.Text(k.body, bg=TH.log_bg, fg=TH.text2, bd=0, highlightthickness=0, font=ui.font(12, "normal", True), spacing1=px(2),
                                  wrap="word", insertwidth=0, selectbackground=TH.select, selectforeground=TH.on_fill, cursor="arrow")
        tx.pack(fill="both", expand=True)
        for tag, col in (("t", TH.dim), ("ok", TH.ok_t), ("warn", TH.warn_t), ("err", TH.err_t)):
            tx.tag_configure(tag, foreground=col)
        tx.bind("<Key>", lambda e: None if (e.state & 0x4 and e.keysym.lower() in ("c", "a")) or e.keysym in ("Up", "Down", "Prior", "Next", "Home", "End") else "break")
        self._fill_log()

    def _log_match(self, ln) -> bool:
        f = self.log_filter.get()
        return f == "all" or (f == "err" and ln[1] in ("err", "warn")) or (f == "jobs" and bool(_WIN_LOG_JOB.search(ln[2])))

    def _put_log(self, ln):
        self._logw.insert("end", ln[0] + "  ", "t")
        self._logw.insert("end", ln[2] + "\n", ln[1])

    def _fill_log(self):
        if self._logw is None:
            return
        self._logw.delete("1.0", "end")
        self._log_last = 0
        self.log_new()
        self._logw.see("end")

    def log_new(self):
        """Doplní nové řádky; posouvá se sám, jen dokud si uživatel neodjel nahoru."""
        if self._logw is None:
            return
        new = self.app.log_since(self._log_last)
        if not new:
            return
        self._log_last = new[-1][3]
        follow = self._logw.yview()[1] >= 0.999
        for ln in new:
            if self._log_match(ln):
                self._put_log(ln)
        if int(self._logw.index("end-1c").split(".")[0]) > 2200:
            self._logw.delete("1.0", "400.0")
        if follow:
            self._logw.see("end")

    def _copy_log(self):
        try:
            t = self._logw.get("sel.first", "sel.last")
        except tk.TclError:
            t = "\n".join(f"{ln[0]}  {ln[2]}" for ln in self.app.log_since(0) if self._log_match(ln))
        self.root.clipboard_clear()
        self.root.clipboard_append(t)
        self.copy_btn.set(text=wc.T("wnd_copied"), icon="check")
        self.root.after(2000, lambda b=self.copy_btn: b.winfo_exists() and b.set(text=wc.T("logs_copy_btn"), icon="copy"))

    # ------------------------------------------------------------------ dotaz přes okno
class _UiBanner(tk.Canvas):
    """Pruh se stavem nad kartami: ikona, věta, vysvětlení, případně postup, tlačítko nebo pole pro adresu."""

    def __init__(self, parent, ui):
        self.ui, self.d, self.btn, self.ent = ui, None, None, None
        super().__init__(parent, height=ui.px(44), bg=TH.bg, bd=0, highlightthickness=0)
        self.bind("<Configure>", lambda e: self.draw())

    def set(self, d):
        key = {k: v for k, v in d.items() if k not in ("btn", "btn2", "var", "enter")}
        key["b"] = [x[:3] for x in (d.get("btn"), d.get("btn2")) if x]
        if key == self.d:
            return
        first, self.d = self.d is None, key
        fill = TH.banner[d["kind"]][0]
        for w in self.btn or ():
            w.destroy()
        self.btn = [UiButton(self, self.ui, t, icon=ic, kind=kd, size="s", command=fn, bg=fill)
                    for t, ic, kd, fn in (x for x in (d.get("btn"), d.get("btn2")) if x)]
        if d.get("var") is not None and first:
            self.ent = UiEntry(self, self.ui, d["var"], bg=fill, on_return=d.get("enter"))
        self.draw()

    def focus_entry(self):
        if self.ent is not None:
            self.ent.ent.focus_set()

    def draw(self):
        if not self.d:
            return
        ui, px, d = self.ui, self.ui.px, self.d
        fill, line, edge, fg, pfill, ptrack = TH.banner[d["kind"]]
        self.delete("all")
        w, h = self.winfo_width(), px(44)
        if w <= 1:
            return
        ui.accent_box(self, 0, 0, w, h, px(10), fill, line, edge)
        self.create_image(px(18), h // 2, image=ui.icon(d["icon"], edge, 18), anchor="w")
        x, r, f, fs = px(46), w - px(14), ui.font(12, "bold"), ui.font(11)
        for b in self.btn:
            self.create_window(r, h // 2, window=b, anchor="e")
            r -= b.winfo_reqwidth() + px(8)
        if self.btn:
            r -= px(4)
        if d.get("frac") is not None:
            self.create_text(r, h // 2, text=f"{int(d['frac'] * 100)} %", fill=fg, font=ui.font(11, "normal", True), anchor="e")
            r -= px(44)
            ui.bar(self, r - px(170), h // 2 - px(3), r, px(6), d["frac"], pfill, ptrack, fill)
            r -= px(182)
        t = ui.fit(d["title"], f, r - x)
        self.create_text(x, h // 2, text=t, fill=fg, font=f, anchor="w")
        x += f.measure(t) + px(10)
        if self.ent is not None:
            self.create_window(x, h // 2, window=self.ent, anchor="w", width=max(px(80), r - x), height=self.ent.h)
        elif d.get("sub") and r - x > px(60):
            self.create_text(x, h // 2, text=ui.fit(d["sub"], fs, r - x), fill=ui_mix(fg, fill, .72), font=fs, anchor="w")


class HandBrakeWorkerApp:
    def __init__(self, root, cli_restore_state: str = "", is_bg_boot: bool = False, is_desktop_takeover: bool = False, is_autostart_login: bool = False, wait_session0_handover: bool = False):
        self.root = root
        # okno (2.16.0-dev.19); log() se volá dřív, než okno vznikne
        self.win = None
        self.log_lines = collections.deque(maxlen=2000)   # (čas, druh, text, pořadí) pro záložku Log
        self._log_seq = itertools.count(1)
        self._log_lock = threading.Lock()
        self._log_due = False
        self._ui_err = ("", 0.0)
        self._load = {}                                   # poslední změřené vytížení pro patičku okna
        self._job_info = {}                               # úloha -> název výstupu, zdroj, titul, kodér (wc.job_card_info)
        self._last_done = None                            # poslední dokončený převod
        self._svc_seen = (0.0, "", "")                    # kdy worker naposledy pomáhal s Přípravou a s čím
        self.manager_version = ""
        self.update_target = ""                           # verze, na kterou worker přechází nebo čeká
        self.update_waiting = False                       # nová verze čeká, až doběhnou převody
        self._ever_connected_logged = False
        self.is_bg_boot = bool(is_bg_boot or get_current_windows_session_id() == 0)
        self.is_desktop_takeover = bool(is_desktop_takeover)
        self.is_autostart_login = bool(is_autostart_login)
        self.wait_session0_handover = bool(wait_session0_handover)
        self.handover_requested = False
        self.update_blocked_until = 0.0
        self.update_retry_state = {}      # O4: neúspěšné pokusy o aktualizaci (1. → 5 min, 2. → 6 h)
        self._ota_clear_at = 0.0
        self.is_in_tray = False
        self._win_zoomed = False
        self._painting = False            # okno se právě kreslí skryté (_show_painted)
        self._win_hidden = True           # okno nebylo vidět (start, lišta u hodin, minimalizace) – viz _on_root_state_event
        self._paint_ms = 0.0              # nejdelší vykreslení okna od startu (do souboru s logem)
        self._hidden_at = time.monotonic()  # od kdy okno není vidět (rozbor pomalého otevření, 2.16.0-dev.29)
        self._smb_connect_lock = threading.Lock()
        self._smb_alias = {}            # "\\\\host\\share" (malými) -> "\\\\jiný-název\\share" (konflikt se síťovými disky uživatele)
        self._smb_alias_logged = set()
        self._smb_alt_cache = {}        # host -> (čas, [jiné názvy])
        self._smb_last_err = {}
        self._autostart_op_lock = threading.Lock()
        self._config_file_lock = threading.Lock()
        self._cached_win_state = "normal"
        self.update_in_progress = False
        self._autostart_status = ""
        self._autostart_last_error = ""
        self._autostart_task_state = "unknown"
        self.config = {
            "server_url": os.getenv("MANAGER_URL", "http://localhost:8383"),
            "worker_name": os.getenv("WORKER_NAME", socket.gethostname()),
            "inputs_dir": os.getenv("INPUTS_DIR", ""),
            "outputs_dir": os.getenv("OUTPUTS_DIR", ""),
            "smb_username": "",
            "smb_password": "",
            "ui_lang": "",
            "start_in_tray": False,
            "skip_tray_prompt": False,
            "autostart_mode": "off",
            "run_on_startup": False,
            "run_before_login": False,
            "sleep_prevention_mode": "encoding",
            "custom_cores": []
        }
        self.needs_manager_url_setup = False
        self._mgr_folders_seen = False      # Manager už poslal výchozí složky (i prázdné); do té doby se neví, jestli nějaké jsou
        self._last_udp_discovery_ts = 0.0   # kdy worker naposledy hledal Manager, který neodpovídal
        self._url_check = False             # po uložení se právě ověřuje nová adresa Manageru
        self._url_in_use = ""               # adresa, se kterou worker pracoval naposledy (rozdělané přenosy)
        self._ping_fail_n = 0               # nepovedená hlášení nečinného workeru po sobě
        self.load_config()
        self._start_tray_val = bool(self.config.get("start_in_tray", self.config.get("tray_minimize", False)))
        self._skip_prompt_val = bool(self.config.get("skip_tray_prompt", False))
        self._autostart_mode_val = self.get_autostart_mode()
        try:
            wc.init_worker_identity(APP_ROOT_PATH, self.config.get("worker_name", ""), self.config.get("join_token", ""))   # vlastní klíč workeru (app/worker_identity.json) + předschválení z balíčku
            wc.approval_log_fn = lambda m: self.log(m)
        except Exception:
            pass   # bez klíče worker běží dál jako dřív
        try:
            # navázání na Manager (app/manager_binding.json): od Manageru s jiným ID worker nic nepřijme
            wc.manager_bind_log_fn = lambda m: self.log(m)
            wc.MGR_UPDATE.log_fn = lambda m: self.log(m)
            wc.manager_moved_fn = self._manager_moved        # proxy před Managerem přesměrovává (http → https)
            wc.init_manager_binding(APP_ROOT_PATH)
        except Exception:
            pass
        self.auto_sync_zero_config_from_manager()
        self._url_in_use = str(self.config.get("server_url") or "")
        _lang_default = wc.default_ui_lang()                    # no language in config.json yet → language of Windows
        cfg_lang = str(self.config.get("ui_lang") or self.config.get("lang") or _lang_default).strip().lower()
        if cfg_lang not in ("cs", "en"):
            cfg_lang = _lang_default
        self.config["ui_lang"] = cfg_lang
        wc.set_worker_lang(cfg_lang)
        self.pending_lang_override = cfg_lang
        TH.use(self.config.get("ui_theme"))                      # barevné téma z minula; nové pošle Manager
        wc.sync_locales_from_manager(self.config.get("server_url"), self.log)

        is_first_run_boot = bool(self.config.pop("first_run_just_completed", False))
        if is_first_run_boot:
            try:
                self.save_tray_prefs()
            except Exception:
                pass

        ota_restore_state = (cli_restore_state or str(self.config.get("ota_restore_window_state") or "")).strip().lower()
        if "ota_restore_window_state" in self.config:
            self.config.pop("ota_restore_window_state", None)
            self._atomic_save_config()

        self.root.title(f"HB Cluster Worker [{self.config['worker_name']}] v{CURRENT_VERSION}")
        self.root.configure(bg=TH.bg)
        self.root.protocol("WM_DELETE_WINDOW", self.on_close_button_clicked)
        self.root.bind("<Map>", self._on_root_state_event)
        self.root.bind("<Unmap>", self._on_root_state_event)
        self.root.bind("<Configure>", self._on_root_state_event)

        self.active_jobs = {}
        self.held_jobs = {}
        self.uploading_held_job_id = None
        self.jobs_lock = threading.Lock()
        self.held_lock = threading.Lock()
        self.handshake_lock = threading.Lock()
        self.is_running = True
        self._leave_lock = threading.Lock()      # odhlášení u Manageru (konec, vypnutí, uspání) – 2.16.0-dev.19
        self._leaving = ""
        self._woken_at = 0.0                              # kdy Windows naposledy oznámily probuzení
        self._leaving_ts = 0.0
        self._session_query_ts = 0.0
        self.accept_jobs = bool(self.config.get("accept_jobs", True))
        self.pending_accept_override = None
        self.force_update_check = True
        cfg_pm = str(self.config.get("power_mode") or "AUTO").strip().upper()
        self.power_mode = cfg_pm if cfg_pm in wc.VALID_POWER_MODES else "AUTO"
        wc.set_night_hours(self.config.get("night_hours"))
        self.hybrid_cpu = wc.detect_cpu_topology()
        self.custom_cores = wc.normalize_custom_cores(self.config.get("custom_cores"), self.hybrid_cpu.get("total_threads"))
        self.telemetry_source = self.config.get("telemetry_source", "both") if self.config.get("telemetry_source") in ("system", "hb", "both") else "both"
        self.ram_format = self.config.get("ram_format", "gb_ratio") if self.config.get("ram_format") in ("gb_ratio", "gb_pct", "pct_gb", "pct_only") else "gb_ratio"
        self.pending_power_override = None
        self.pending_custom_cores_override = None
        self.pending_lang_override = None
        self.pending_pause_override = None
        self.active_eco_state = False
        self.cached_diag = {}
        # Test grafiky (2.14): které kodéry grafiky tento počítač opravdu převede → diag["gpu"] pro Manager
        self.gpu_probe = wc.GpuProbe(APP_ROOT_PATH, lambda: (HANDBRAKE_CLI, FFMPEG_CLI, FFPROBE_CLI),
                                     busy_fn=self._gpu_job_running, log_fn=self.log)
        # Vytížení grafiky (2.14) – jako CPU a RAM: celá grafika a podíl převodů HB → telemetrie "gpu"
        self.gpu_load = wc.GpuLoadMonitor(devices_fn=self.gpu_probe.devices)
        self.remote_win_binaries = None
        self.remote_binary_gen = None
        self.handshake_state = {"verified": False, "inputs_ok": False, "outputs_ok": False}
        self.shares = wc.ShareWatch()        # zadané složky, které worker nevidí → po chvíli přes Manager (2.16.0-dev.21)
        self.last_logged_handshake = None
        self.manager_reachable = True
        self.is_online_state = False
        self._initial_conn_checked = False
        self.telem_state = {"sys_idle": 0, "sys_kernel": 0, "sys_user": 0, "proc_times": {}}
        self._job_ui_rows = {}
        self._job_ui_order = []
        self._job_ui_start_ts = {}
        self._kofi_images = {}
        _sm = str(self.config.get("sleep_prevention_mode") or "encoding").strip().lower()
        self.sleep_prevention_mode = _sm if _sm in ("encoding", "always", "off") else "encoding"
        self._last_job_activity_ts = 0.0     # chytrý režim spánku: konec poslední úlohy
        self.manager_waiting_jobs = 0        # chytrý režim spánku: čekající úlohy ve frontě Manageru (z odpovědi na ping)
        self.wake_check = bool(self.config.get("wake_check", True))   # kontrolní buzení uspaného PC každých 30 min
        self._sleep_tick_ts = 0.0
        self._wake_check_until = 0.0
        self._wake_arm_ts = 0.0
        self._tk_win_icon_ref = None
        self._win_hicon_small = None
        self._win_hicon_big = None
        self._last_win_icon_sig = None
        # Ikony okna a traye kreslí jen hlavní Tk vlákno; volání z vedlejších vláken se slučují (viz refresh_tray_and_window_icon).
        self._ui_thread = threading.current_thread()
        self._icon_refresh_lock = threading.Lock()
        self._icon_refresh_pending = False
        self._icon_refresh_force = False
        self._icon_start_ts = time.time()   # krátké „rozkoukání“ po startu: první kontrola úložiště nesmí rozsvítit [!]

        apply_process_power_and_affinity(None, "FULL", hybrid_info=self.hybrid_cpu, custom_cores=self.custom_cores)
        self.update_sleep_prevention_state()

        self.create_widgets()
        try:
            _hbw_ico = os.path.join(APP_ROOT_PATH, "hbw.ico")
            if os.path.isfile(_hbw_ico):
                self.root.iconbitmap(_hbw_ico)
        except Exception:
            pass
        self.apply_current_power_state_now()
        self.root.title(f"HB Worker [{self.config['worker_name']}] v{CURRENT_VERSION}")
        self.tray_icon = Win32TrayIcon(self)
        self.refresh_tray_and_window_icon(force=True)
        self.root.after(250, lambda: self.refresh_tray_and_window_icon(force=True))
        self.root.after(1200, lambda: self.refresh_tray_and_window_icon(force=True))
        self.root.after(60000, self._tick_kofi_icon)

        # Restart after an update (update_worker.bat passes --restore-state=tray|minimized|normal): the window comes back
        # exactly as it was. Without this check every update counted as a manual start and opened the window (2.11.4S).
        is_ota_restart = bool(str(cli_restore_state or "").strip())
        is_interactive_manual_boot = (not self.is_bg_boot and not self.is_desktop_takeover and not self.is_autostart_login
                                      and not self.wait_session0_handover and not is_ota_restart)
        if is_first_run_boot or is_interactive_manual_boot:
            # První spuštění po instalaci nebo manuální interaktivní spuštění -> VŽDY otevřít okno!
            self.is_in_tray = False
            self.root.deiconify()
            self.root.lift()
            self.root.focus_force()
            if self.needs_manager_url_setup:
                self.win.focus_url()
        elif ota_restore_state == "tray":
            self.hide_to_tray()
        elif ota_restore_state == "minimized":
            self.is_in_tray = False
            self._cached_win_state = "iconic"
            self.root.deiconify()        # a never-mapped Tk window has to be mapped first, otherwise iconify() only
            self.root.iconify()          # remembers the state and the window would not appear on the taskbar at all
        elif ota_restore_state == "normal":
            # window was open before the update → open again (start_in_tray applies to starts with Windows only)
            self.is_in_tray = False
            self.root.deiconify()
        else:
            if self.is_bg_boot or self.is_desktop_takeover or self.wait_session0_handover or (self.is_autostart_login and self.config.get("start_in_tray")):
                self.hide_to_tray()
            else:
                self.is_in_tray = False
                self.root.deiconify()

        raw_auto = str(self.config.get("autostart_mode") or "").strip().lower()
        if raw_auto == "before_login" or (not raw_auto and self.config.get("run_before_login")):
            self._retire_before_login_mode()
        else:
            cur_auto = self.get_autostart_mode()
            if cur_auto in ("after_login", "before_login"):
                threading.Thread(target=self.apply_autostart_mode_in_os, args=(cur_auto, False, False), daemon=True).start()

        # Při předávání ze Session 0 nesmíme přepsat .worker_instance.json ani číst IPC příkazy dřív,
        # než stará instance na pozadí bezpečně dokončí předání.
        if not self.wait_session0_handover:
            self.write_ipc_instance_state()
            threading.Thread(target=self.ipc_control_loop, daemon=True).start()
        threading.Thread(target=self._startup_background_workers, daemon=True).start()
        self._ota_after_start()

    def _ota_after_start(self):
        """O1: nová verze potvrdí update_worker.bat „naběhl jsem“ (ota_ok.txt, až běží okno);
        stará verze po vrácení zapíše důvod a další pokus až za 6 h."""
        try:
            if OTA_START_STATE == "updated":
                self.log(wc.T('w_update_done', OTA_START_REC.get("from") or "?", CURRENT_VERSION))
                self.root.after(5000, self._ota_mark_started)
                self._ota_clear_at = time.time() + wc.OTA_ATTEMPT_KEEP_S
            elif OTA_START_STATE == "failed":
                until = float(OTA_START_REC.get("ts") or 0) + wc.UPDATE_RETRY_LONG_S
                if until <= time.time():
                    wc.clear_ota_attempt(APP_ROOT_PATH)
                    return
                why = wc.T('w_update_win_not_started')
                self.update_retry_state.update({"target": str(OTA_START_REC.get("to") or ""), "fails": 2,
                                                "reason": "rollback", "detail": why, "until": until})
                self.update_blocked_until = until
                self.log(wc.T('w_update_rolled_back', OTA_START_REC.get("to") or "?", why, CURRENT_VERSION, wc.fmt_retry_time(until)))
        except Exception:
            pass

    def _ota_mark_started(self):
        try:
            with open(os.path.join(APP_ROOT_PATH, wc.OTA_OK_FILE), "w", encoding="utf-8") as f:
                f.write(f"{CURRENT_VERSION} {int(time.time())}\n")
        except Exception:
            pass

    def request_update_now(self):
        """O4: „Aktualizovat teď“ z Manageru – zruší čekání po neúspěchu a hned zkusí aktualizaci."""
        if self.update_blocked_until > time.time() or self.update_retry_state:
            self.log(wc.T('w_update_now_requested'))
        wc.update_retry_reset(self.update_retry_state)
        self.update_blocked_until = 0.0
        self.force_update_check = True
        try:
            self.cached_diag["ota"] = wc.update_retry_view(self.update_retry_state)
        except Exception:
            pass

    def note_update_failure(self, target: str, reason: str, short_s: float, detail: str = "") -> float:
        """Neúspěch aktualizace: 1. → short_s, 2. stejné verze → 6 h (O4). Vrací čas dalšího pokusu."""
        self.update_blocked_until = wc.update_retry_note(self.update_retry_state, target, reason, short_s, detail=detail)
        try:
            self.cached_diag["ota"] = wc.update_retry_view(self.update_retry_state)
        except Exception:
            pass
        return self.update_blocked_until

    def _startup_background_workers(self):
        if self.wait_session0_handover:
            self.log(wc.T("w_autostart_wait_session0"))
            t_wait0 = time.time()
            while self.is_running and (time.time() - t_wait0) < 7200:
                if not os.path.isfile(IPC_STATE_FILE):
                    break
                try:
                    with open(IPC_STATE_FILE, "r", encoding="utf-8") as rf:
                        st = json.load(rf)
                    st_pid = int(st.get("pid") or 0)
                    if st_pid == os.getpid() or int(st.get("session_id", 1)) != 0 or not _is_windows_pid_alive(st_pid):
                        break
                except Exception:
                    break
                time.sleep(0.5)
            self.wait_session0_handover = False
            self.write_ipc_instance_state()
            threading.Thread(target=self.ipc_control_loop, daemon=True).start()

        sync_and_resolve_binaries(self.config.get("server_url"), allow_download=False, log_fn=self.log)   # převezme nástroje do složky sady
        try:
            self._priv_test = run_windows_privilege_selftest(base_dir=APP_ROOT_PATH, py_exe=str(self.config.get("python_path") or ""))
            self._autostart_task_state = str(self._priv_test.get("task") or "unknown")
            self._caps_cache = None
            self.log(format_privilege_selftest(self._priv_test))
            self.run_in_main_thread(self.update_autostart_status_ui)
        except Exception:
            pass
        self.collect_diagnostics()
        self.restore_held_jobs_on_startup()
        self.log(wc.T('w_hb_cluster_worker_started', self.config['worker_name'], CURRENT_VERSION, wc.CURRENT_VERSION, self.cached_diag.get('hb_version', '?'), self.cached_diag.get('x265_version', '?')))
        threading.Thread(target=self.perform_storage_handshake, kwargs={"force_log": True}, daemon=True).start()
        threading.Thread(target=self.heartbeat_loop, daemon=True).start()
        threading.Thread(target=self.power_manager_loop, daemon=True).start()
        threading.Thread(target=self.held_jobs_upload_loop, daemon=True).start()
        threading.Thread(target=self.worker_loop, daemon=True).start()
        self.start_service_tasks()
        self.gpu_probe.start()
        self.gpu_load.start()

    def _gpu_job_running(self) -> bool:
        """Běží úloha na grafice? Test grafiky na ni počká (nepřekáží jí a neměří zpomalenou grafiku)."""
        with self.jobs_lock:
            return any(jd.get("hw_enc") for jd in self.active_jobs.values())

    # ==================================================================== okno (2.16.0-dev.19)
    def create_widgets(self):
        """Proměnné Nastavení (mění je uživatel v okně i Manager) a okno samotné – viz WorkerWindow."""
        r = self.root
        r.report_callback_exception = self._on_ui_error
        self.url_var = tk.StringVar(r, str(self.config.get("server_url") or ""))
        self.name_var = tk.StringVar(r, str(self.config.get("worker_name") or ""))
        self.in_var = tk.StringVar(r, self.get_cfg_share_dir("inputs_dir"))
        self.out_var = tk.StringVar(r, self.get_cfg_share_dir("outputs_dir"))
        self.start_tray_var = tk.BooleanVar(r, bool(self._start_tray_val))
        self.skip_prompt_var = tk.BooleanVar(r, bool(self._skip_prompt_val))
        self.autostart_mode_var = tk.StringVar(r, self.get_autostart_mode())
        self.sleep_mode_var = tk.StringVar(r, self.sleep_prevention_mode)
        self.wake_check_var = tk.BooleanVar(r, bool(self.wake_check))
        self.svc_help_var = tk.StringVar(r, str(self.config.get("svc_help") or "busy"))
        self.svc_paused_var = tk.BooleanVar(r, bool(self.config.get("svc_help_paused", False)))
        self.desk_sc_var = tk.BooleanVar(r, bool(self.config.get("desktop_shortcut", True)))
        self.smenu_sc_var = tk.BooleanVar(r, bool(self.config.get("start_menu_shortcut", True)))
        self.accept_var = tk.BooleanVar(r, bool(self.accept_jobs))
        self.power_var = tk.StringVar(r, self.power_mode)
        for v in (self.url_var, self.name_var, self.in_var, self.out_var):
            v.trace_add("write", lambda *a: self.win is not None and self.win.conn_edited())
        self.win = WorkerWindow(self)

    def _on_ui_error(self, exc, val, tb):
        """Chyba v okně nesmí zmizet beze stopy (pythonw nemá konzoli): jednou za minutu do logu."""
        sig = f"{getattr(exc, '__name__', exc)}: {val}"
        if sig != self._ui_err[0] or time.time() - self._ui_err[1] > 60:
            self._ui_err = (sig, time.time())
            write_file_log("[UI] " + "".join(traceback.format_exception(exc, val, tb))[-1500:])

    def _win_refresh(self):
        """Překreslí okno podle stavu – z libovolného vlákna."""
        def _upd():
            if self.win is not None and self.root.winfo_exists():
                self.win.refresh()
        self.run_in_main_thread(_upd)

    # ---- co okno ukazuje
    def storage_view(self) -> tuple:
        """Úložiště pro okno a ikonu: (ok | relay | checking | problem, co je špatně).
        relay = přenáší Manager: složka není zadaná nebo je relay zapnutý ručně (bez poznámky), nebo ji worker nevidí
        (2.16.0-dev.21; in | out | both = není dostupná, diff_in | diff_out = Manager vidí jinou složku).
        problem = složku nevidí ani Manager (mgr_in | mgr_out), úlohy čekají."""
        hs = self.handshake_state or {}
        if not hs.get("verified"):
            return "checking", ""
        if self.is_storage_ok():
            return "ok", ""
        ready, (in_set, out_set) = self.storage_ready(), self.shares_set()
        i, o = bool(hs.get("inputs_ok")) or not in_set, bool(hs.get("outputs_ok")) or not out_set
        if (i and o) or not self._shares_checked():
            return ("relay" if ready else "checking"), ""
        bad = hs.get("local") or (False, False)     # které zadané složky nejsou z počítače dostupné (ostatní vidí Manager jinak)
        what = {(True, True): "both", (True, False): "in", (False, True): "out"}.get(tuple(bad), "diff_in" if not i else "diff_out")
        if ready:
            return "relay", what if self.shares.sides() else ""
        mgr = [n for n, seen, ok in (("mgr_in", i, self.shares.mgr_ok[0]), ("mgr_out", o, self.shares.mgr_ok[1])) if not seen and not ok]
        if time.time() - self._icon_start_ts < 90 or not mgr:
            return "checking", ""           # Windows složky teprve připojují, nebo je za chvíli zastoupí Manager
        return "problem", mgr[0]

    def win_state(self) -> tuple:
        """Stav spojení v hlavičce okna: (barva štítku, text)."""
        if self.needs_manager_url_setup:
            return "amber", wc.T("wnd_st_nourl")
        if wc.foreign_manager_id():
            return "amber", wc.T("wnd_st_foreign")
        if wc.approval_state and self.manager_reachable:
            return ("amber", wc.T("wnd_st_pending")) if wc.approval_state == "worker_pending" else ("rose", wc.T("wnd_st_refused"))
        if not self.is_online_state:
            if wc.MGR_UPDATE.active():
                return "violet", wc.T("wnd_st_mgr_upd")          # výpadek, o kterém worker věděl předem (2.16.0-dev.26)
            return ("rose", wc.T("wnd_st_offline")) if self._initial_conn_checked else ("sky", wc.T("wnd_st_connecting"))
        return {"ok": ("emerald", wc.T("wnd_st_ok")), "relay": ("sky", wc.T("wnd_st_relay")),
                "checking": ("sky", wc.T("wnd_st_checking"))}.get(self.storage_view()[0], ("amber", wc.T("wnd_st_storage")))

    def win_banners(self) -> list:
        """Pruhy nad kartami převodů podle důležitosti (okno ukáže první tři)."""
        T, out = wc.T, []
        url, now = str(self.config.get("server_url") or ""), time.time()
        ap = wc.approval_state if self.manager_reachable else ""
        if self.needs_manager_url_setup:
            out.append({"id": "url", "kind": "sky", "icon": "server", "title": T("wnd_b_url"), "var": self.url_var,
                        "enter": self.save_quick_manager_url, "btn": (T("wnd_connect"), "check", "pri", self.save_quick_manager_url),
                        "btn2": (T("wnd_find"), "search", "sec", self.discover_manager_clicked)})
        elif wc.foreign_manager_id():
            out.append({"id": "foreign", "kind": "amber", "icon": "shield", "title": T("wnd_b_foreign", url), "sub": T("wnd_b_foreign_d"),
                        "btn": (T("w_mgr_bind_btn"), "check", "warn", self.rebind_manager_clicked)})
        elif ap == "worker_pending":
            out.append({"id": "approve", "kind": "amber", "icon": "shield", "title": T("wnd_b_pending"), "sub": T("wnd_b_pending_d"),
                        "btn": (T("wnd_open_workers"), "server", "warn", lambda: self.open_manager("/#workers"))})
        elif ap:
            k = {"worker_rejected": "rejected", "worker_no_key": "nokey", "worker_name_mismatch": "name"}.get(ap, "ignored")
            out.append({"id": "approve", "kind": "rose", "icon": "shield", "title": T("wnd_b_" + k), "sub": T("wnd_b_nokey_d" if k == "nokey" else "wnd_b_refused_d"),
                        "btn": None if k == "nokey" else (T("wnd_open_mgr"), "server", "sec", lambda: self.open_manager("/#settings/security"))})
        elif not self.is_online_state and self._initial_conn_checked:
            with self.jobs_lock:
                busy = bool(self.active_jobs)
            if wc.MGR_UPDATE.active():
                out.append({"id": "offline", "kind": "violet", "icon": "arrow-up-circle", "title": T("wnd_b_mgr_upd", wc.MGR_UPDATE.to),
                            "sub": T("wnd_b_mgr_upd_run" if busy else "wnd_b_mgr_upd_d")})
            else:
                out.append({"id": "offline", "kind": "rose", "icon": "alert", "title": T("wnd_b_offline", url),
                            "sub": T("wnd_b_offline_run" if busy else "wnd_b_offline_d"), "btn": (T("wnd_change_url"), "cog", "sec", lambda: self.win.show("set", "conn"))})
        if self.update_in_progress:
            ph, pct = wc.OTA_PROGRESS["phase"] or "check", wc.OTA_PROGRESS["pct"]
            out.append({"id": "upd", "kind": "violet", "icon": "arrow-up-circle", "title": T("sys_upd_run", self.update_target or "?"), "sub": T("sys_upd_ph_" + ph),
                        "frac": {"check": 0.03, "download": 0.05 + 0.55 * pct / 100.0, "selftest": 0.65, "restart": 0.95}.get(ph, 0.5)})
        elif self.update_waiting:
            out.append({"id": "upd", "kind": "violet", "icon": "arrow-up-circle", "title": T("sys_upd_wait", self.update_target or "?"), "sub": T("wnd_b_upd_wait_d")})
        elif self.update_retry_state and self.update_blocked_until > now:
            out.append({"id": "upd", "kind": "amber", "icon": "arrow-up-circle", "title": T("wnd_b_upd_fail", self.update_retry_state.get("target") or "?"),
                        "sub": T("wnd_b_upd_fail_d", wc.fmt_retry_time(self.update_blocked_until)), "btn": (T("wnd_upd_now"), "refresh", "sec", self.request_update_now)})
        st, what = self.storage_view()
        if self.is_online_state and not ap and what:
            paths = {"in": self.get_cfg_share_dir("inputs_dir"), "out": self.get_cfg_share_dir("outputs_dir")}
            out.append({"id": "storage", "kind": "amber", "icon": "alert", "title": T("wnd_b_sto_" + what, paths.get(what.replace("diff_", ""), "")),
                        "sub": T("wnd_b_sto_relay_d" if st == "relay" else "wnd_b_sto_d"),
                        "btn": (T("wnd_b_sto_btn"), "folder", "sec", lambda: self.win.show("set", "conn"))})
        if self.is_online_state and not ap and self.tools_missing():
            out.append({"id": "tools", "kind": "sky", "icon": "download", "title": T("wnd_b_tools"), "sub": T("wnd_b_tools_d")})
        if self.any_running_job_paused():
            out.append({"id": "paused", "kind": "amber", "icon": "pause", "title": T("wnd_b_paused"), "sub": T("wnd_b_paused_d")})
        out.extend(self._svc_banner(now))
        return out

    def tools_missing(self) -> bool:
        """Worker ještě nemá HandBrakeCLI (první spuštění, stahuje se sada nástrojů od Manageru)."""
        return str((self.cached_diag or {}).get("hb_version") or "") == "MISSING"

    def _svc_banner(self, now: float) -> list:
        """„Pomáhá s Přípravou: skenuje 3 zdroje“. Skeny trvají pár sekund – pruh se ukáže až po sekundě a drží se čtyři
        sekundy po posledním, ať karty pod ním neposkakují."""
        runner = getattr(self, "svc_runner", None)
        tasks = [t for t in (runner.active() if runner is not None else []) if t["sec"] >= 1.0 or self._svc_seen[0] > now - 4.0]
        if any(t["kind"] == "bench" for t in tasks):                # krátký test rychlosti (2.19.0-dev.6)
            self._svc_seen = (now, wc.T("wnd_b_bench"), "")
        elif tasks:
            scans = [t for t in tasks if t["kind"] not in ("frames", "grain", "roles", "try", "clip")]
            other = next((x for k, x in (("grain", "wnd_b_grain"), ("roles", "wnd_b_roles"), ("try", "wnd_b_try"), ("clip", "wnd_b_clip")) if any(t["kind"] == k for t in tasks)), "wnd_b_frames")
            names = " · ".join(dict.fromkeys(os.path.basename(t["rel"].rstrip("/")) for t in (scans or tasks)))
            self._svc_seen = (now, win_plural("wnd_b_scan", len(scans)) if scans else wc.T(other), names)
        if self._svc_seen[0] <= now - 4.0:
            return []
        return [{"id": "svc", "kind": "sky", "icon": "search", "title": self._svc_seen[1], "sub": self._svc_seen[2]}]

    def win_idle(self) -> dict:
        """Co ukázat, když nic neběží: proč worker čeká a co převedl naposled."""
        T = wc.T
        if not self.accept_jobs:
            return {"icon": "intake-off", "tone": "warn", "title": T("wnd_idle_intake"), "sub": T("wnd_idle_intake_d")}
        ready = self.is_online_state and not wc.approval_state and self.storage_view()[0] in ("ok", "relay")
        if not ready or self.update_in_progress or self.tools_missing():
            return {"icon": "clock", "tone": "", "title": T("wnd_idle_none"), "sub": ""}
        sub = [T("wnd_idle_queue", self.manager_waiting_jobs) if self.manager_waiting_jobs else T("wnd_idle_queue0")]
        if self._last_done:
            d = self._last_done
            sub.append(T("wnd_idle_last", d["title"], win_when(d["ts"]), win_dur(d["sec"])))
        return {"icon": "check", "tone": "ok", "title": T("wnd_idle_ok"), "sub": "\n".join(sub)}

    def win_load(self) -> list:
        """Vytížení v patičce: procesor, paměť, grafiky, volné místo pro převody. Podle Nastavení Manageru (co ukazovat:
        celý počítač, jen převody, obojí; tvar paměti)."""
        d = self._load
        if not d:
            return []
        src, cs = self.telemetry_source, wc.get_worker_lang() == "cs"
        pct_s = lambda v: "–" if v is None else f"{int(round(v))}{' ' if cs else ''}%"

        def item(lbl, tot, hb, text, hb_text, warn=False):
            only_hb = src == "hb"
            return {"lbl": lbl, "bar": True, "frac": None if only_hb or tot is None else tot / 100.0,
                    "frac_hb": None if src == "system" or hb is None else hb / 100.0,
                    "text": f"HB {hb_text}" if only_hb else text, "hb": f"HB {hb_text}" if src == "both" and hb else "", "warn": warn and not only_hb}
        out = [item("CPU", d["cpu"], d["cpu_hb"], pct_s(d["cpu"]), pct_s(d["cpu_hb"]))]
        tot = max(0.1, d["ram_total"])
        rp, rat = d["ram"] / tot * 100.0, f"{win_gb(d['ram'])[:-3]} / {win_gb(tot)}"
        ram = {"gb_pct": f"{rat} ({pct_s(rp)})", "pct_gb": f"{pct_s(rp)} ({rat})", "pct_only": pct_s(rp)}.get(self.ram_format, rat)
        out.append(item("RAM", rp, d["ram_hb"] / tot * 100.0, ram, win_gb(d["ram_hb"]), warn=rp > 90.0))
        gpus = [g for g in (d["gpus"] or []) if isinstance(g, dict)][:4]
        vens = [str(g.get("vendor") or "").lower() for g in gpus]
        for i, (g, v) in enumerate(zip(gpus, vens)):
            lbl = wc.GPU_VENDOR_NAMES.get(v, "GPU") + (f" {vens[:i + 1].count(v)}" if vens.count(v) > 1 else "")
            num = [None if g.get(k) is None else max(0.0, min(100.0, float(g.get(k)))) for k in ("util", "hb")]
            out.append(item(lbl, num[0], num[1], pct_s(num[0]), pct_s(num[1])))
        free = (self.cached_diag or {}).get("temp_free_gb")
        if free:
            out.append({"lbl": wc.T("wnd_disk"), "bar": False, "text": wc.T("wnd_disk_free", win_gb(free)), "hb": "", "warn": float(free) < 25.0})
        return out

    def win_notes(self) -> dict:
        """Poznámky u polí Připojení: pole → (ok | warn | relay, text); u rozepsané změny nic."""
        T, hs, ch = wc.T, self.handshake_state or {}, self._conn_diff()
        n = {"url": ("", ""), "name": ("", ""), "in": ("", ""), "out": ("", "")}
        if "url" not in ch and not self.needs_manager_url_setup:
            if self.is_online_state:
                n["url"] = ("ok", T("wnd_n_url_ok", self.manager_version) if self.manager_version else T("wnd_st_ok"))
            elif wc.MGR_UPDATE.active():
                n["url"] = ("upd", T("wnd_st_mgr_upd"))
            elif self._initial_conn_checked:
                n["url"] = ("warn", T("wnd_st_offline"))
        if "name" in ch:
            raw = str(self.name_var.get() or "").strip()
            norm = wc.normalize_worker_name(raw)
            if not norm:
                n["name"] = ("warn", T("wnd_n_name_bad"))
            elif norm != raw:
                n["name"] = ("warn", T("wnd_n_name_adj", norm))
        if self._shares_checked():
            bad = dict(zip(("in", "out"), hs.get("local") or (False, False)))
            for k, ok_t in (("in", T("wnd_n_in_ok")), ("out", T("wnd_n_out_ok"))):
                cfg_k, ok = ("inputs_dir", "outputs_dir")[k == "out"], hs.get("inputs_ok" if k == "in" else "outputs_ok")
                if k in ch:
                    continue
                if ok:
                    free = hs.get("out_free_gb")
                    n[k] = ("ok", ok_t + (", " + T("wnd_disk_free", win_gb(free)) if k == "out" and free else ""))
                elif self.get_cfg_share_dir(cfg_k):
                    t = T("wnd_n_dir_bad" if bad[k] else "wnd_n_dir_diff")
                    n[k] = ("warn", f"{t}, {T('wnd_n_by_manager')}" if self.shares.relay(int(k == "out")) else t)
                elif self._mgr_folders_seen:
                    n[k] = ("relay", T("wnd_n_in_relay" if k == "in" else "wnd_n_out_relay"))
        return n

    def _conn_diff(self) -> set:
        """Která pole Připojení se liší od uloženého nastavení."""
        out = set()
        if wc.sanitize_manager_url(self.url_var.get()) != wc.sanitize_manager_url(self.config.get("server_url") or ""):
            out.add("url")
        if str(self.name_var.get() or "").strip() != str(self.config.get("worker_name") or ""):
            out.add("name")
        for k, var, cfg in (("in", self.in_var, "inputs_dir"), ("out", self.out_var, "outputs_dir")):
            if wc.normalize_win_share_path(var.get()).rstrip("\\/") != self.get_cfg_share_dir(cfg):
                out.add(k)
        return out

    def conn_changed(self) -> bool:
        return bool(self._conn_diff())

    def discard_conn(self):
        """Vrátí pole Připojení na uložené hodnoty."""
        self.url_var.set(str(self.config.get("server_url") or ""))
        self.name_var.set(str(self.config.get("worker_name") or ""))
        self.in_var.set(self.get_cfg_share_dir("inputs_dir"))
        self.out_var.set(self.get_cfg_share_dir("outputs_dir"))

    def autostart_note(self) -> dict:
        """Upozornění pod volbou spouštění: naplánovaná úloha Windows chybí, je stará nebo se čeká na povolení ({} = nic)."""
        T, mode = wc.T, self.get_autostart_mode()
        task_st = str(getattr(self, "_autostart_task_state", "unknown") or "unknown").lower()
        op_st = str(getattr(self, "_autostart_status", "") or "").lower()
        can_elev = getattr(self, "_can_elevate", None)
        fix, btn, on, tone = T("w_autostart_repair_btn" if mode == "before_login" else "w_autostart_remove_btn"), "", True, "warn"
        if op_st == "uac_pending":
            msg, btn, on, tone = T("w_autostart_uac_pending_local"), fix, False, "info"
        elif op_st == "uac_cancelled":
            msg, btn = T("w_autostart_uac_cancelled_local"), fix
        elif op_st == "uac_no_desktop":
            msg = T("wrk_autostart_uac_no_desktop", self.config.get("worker_name", ""))
        elif op_st == "no_admin" or (mode == "before_login" and task_st != "ok" and can_elev is False):
            msg, tone = T("wrk_cap_before_login_no_admin"), "err"
        elif op_st == "failed":
            msg, btn, tone = T("wrk_cap_autostart_failed", str(getattr(self, "_autostart_last_error", "") or "?")), fix, "err"
        elif mode == "before_login" and task_st in ("none", "legacy"):
            msg, btn = T("w_autostart_task_missing_local" if task_st == "none" else "w_autostart_task_legacy_local"), fix
        elif mode != "before_login" and task_st in ("ok", "legacy"):
            msg, btn = T("w_autostart_task_leftover_local"), fix
        else:
            return {}
        return {"msg": msg, "btn": btn if can_elev is not False else "", "enabled": on, "tone": tone}

    def wake_timers_blocked(self) -> bool:
        """Windows nepovolují časovače probuzení – kontrolní buzení by nefungovalo."""
        try:
            return str(self.get_platform_caps().get("wake_timers") or "") in ("disabled", "important_only")
        except Exception:
            return False

    def svc_max_slots(self) -> int:
        """Kolik zdrojů tento počítač pro Přípravu skenuje najednou (podle vláken procesoru v režimu výkonu a volné paměti)."""
        cpus = wc.power_mode_cpus(self.resolve_windows_power_mode(), list(range(os.cpu_count() or 1)), self.hybrid_cpu, self.custom_cores)
        return wc.svc_slots(cpus, 0, wc.free_ram_gb())

    def toolset_text(self) -> str:
        lbl = TOOLS.current_label().replace("tools-", "")
        return wc.T("wnd_toolset", lbl) if lbl[:1].isdigit() else ""

    def gpu_text(self) -> str:
        """Grafika v Nastavení → Program: karty a kodéry, které prošly testem, nebo proč žádný není."""
        T, s = wc.T, self.gpu_probe.snapshot()
        st, names = s.get("state"), ", ".join(d.get("name") or "?" for d in s.get("devices") or [])
        if st == "running" and s.get("prog"):
            return T("wrk_gpu_st_running", *s["prog"])
        if st in ("waiting", "pending", "no_hb"):
            return T("wrk_gpu_st_" + st)
        if st == "no_gpu" or (not names and not s.get("encoders")):
            return T("wnd_gpu_none")
        if st == "no_encoders":
            return f"{names}: {T('wrk_gpu_st_no_encoders')}"
        if st == "error":
            return T("wrk_gpu_st_error", s.get("why") or "?")
        parts = []
        for v in dict.fromkeys(d.get("vendor") for d in s.get("devices") or []):
            ok = {wc.encoder_short_label(e) for e, r in (s.get("encoders") or {}).items() if r.get("ok") and wc.gpu_vendor_of_encoder(e) == v}
            ok = sorted(ok, key=lambda x: (x.startswith("AV1"), x))          # H.264, H.265, H.265 10-bit, AV1, AV1 10-bit
            card = ", ".join(d.get("name") or "?" for d in s["devices"] if d.get("vendor") == v)
            parts.append(f"{card}: {', '.join(ok) if ok else T('wnd_gpu_bad')}")
        return "\n".join(parts) + (". " + T("wnd_gpu_tested", win_when(s["ts"])) if s.get("ts") else "")

    def retest_gpu(self):
        self.gpu_probe.request_retest(local=True)
        self.win.refresh()

    def open_log_file(self):
        try:
            if os.name == "nt":
                os.startfile(LOG_FILE)
            else:
                subprocess.Popen(["xdg-open", LOG_FILE])
        except Exception as e:
            self.log(f"Open log error: {e}")

    def open_manager(self, path: str = ""):
        """Web Manageru v prohlížeči (path = rovnou některá záložka)."""
        url = wc.sanitize_manager_url(self.config.get("server_url") or "")
        if not url:
            self.win.show("set", "conn")
            return
        try:
            webbrowser.open(url.rstrip("/") + path)
        except Exception as e:
            self.log(f"Open Manager error: {e}")

    # ---- ovládání z okna
    def save_quick_manager_url(self, event=None):
        """„Připojit“ v pruhu se zadáním adresy (první spuštění bez Manageru)."""
        clean_u = wc.sanitize_manager_url(str(self.url_var.get() or "").strip())
        if not clean_u:
            return
        self.url_var.set(clean_u)
        self.config["server_url"] = clean_u
        self.needs_manager_url_setup = False
        self._initial_conn_checked = False
        self.save_config()

        def _sync():
            self.auto_sync_zero_config_from_manager()         # složky a účet z Manageru
            self.run_in_main_thread(self.discard_conn)        # a hned je ukázat v polích
        threading.Thread(target=_sync, daemon=True).start()

    def update_pause_encode_btn_ui(self):
        self._win_refresh()

    def _refresh_custom_cpu_core_buttons_ui(self):
        if self.win is not None:
            self.win.draw_cores()

    def refresh_ui_language(self):
        """Změna jazyka: okno se postaví znovu s novými texty (záložka, rozepsané změny i log zůstanou)."""
        def _upd():
            if self.win is not None and self.root.winfo_exists():
                self.win.rebuild()
                self.refresh_tray_and_window_icon()
        self.run_in_main_thread(_upd)

    def discover_manager_clicked(self):
        self.log(wc.T('w_searching_hb_cluster_manager'))

        def _run_disc():
            cur = wc.sanitize_manager_url(self.config.get("server_url") or "")
            disc_url, resp = wc.discover_manager_udp(known=[cur, *(self.config.get("known_manager_urls") or [])])
            if disc_url:
                def _apply():
                    self.url_var.set(disc_url)
                    self.config["server_url"] = disc_url
                    if resp and resp.get("ui_lang"):
                        self.sync_worker_lang(resp.get("ui_lang"))
                    self.save_config()
                    self.log(wc.T('w_manager_found_at_v', disc_url, resp.get('version', '?')))
                self.run_in_main_thread(_apply)
            else:
                self.log(wc.T('w_no_manager_responded_udp'))
                # 2.17.0-dev.7: hledání v síti nic nenašlo, ale worker svůj Manager na dosavadní adrese má → říct to
                real = wc.probe_manager_url(cur) if cur else ""
                other = ((resp or {}).get("_foreign_managers") or [""])[0]
                if real:
                    self.log(wc.T('w_find_have_mgr', real))
                    args = (wc.T("wnd_find_have_t"), wc.T("wnd_find_have_d", real)), dict(icon="check", tone="info")
                elif other:
                    args = (wc.T("wnd_nofind_t"), wc.T("wnd_nofind_other", other)), dict(icon="search")
                else:
                    args = (wc.T("wnd_nofind_t"), wc.T("wnd_nofind_d")), dict(icon="search")
                self.run_in_main_thread(lambda: self.win.dialog(*args[0], [(wc.T("wnd_understood"), "check", "pri", None)], **args[1]))

        threading.Thread(target=_run_disc, daemon=True).start()

    def _is_evening_kofi(self) -> bool:
        try:
            hr = datetime.datetime.now().hour
            return hr >= 18 or hr < 5
        except Exception:
            return False

    def _kofi_tooltip_text(self) -> str:
        return wc.T('support_tip_beer') if self._is_evening_kofi() else wc.T('support_tip_coffee')

    def _get_kofi_image(self, hover: bool, size: int = 24):
        """Kafe (večer pivo) pro tlačítko podpory; size ve skutečných bodech."""
        key = (self._is_evening_kofi(), bool(hover), size, TH.name)
        if key not in self._kofi_images:
            photo, col = None, TH.kofi_hot if hover else TH.kofi
            for fn in ((_render_kofi_photo_pil,) if _HAS_PIL_TK else ()) + (_render_kofi_photo_fallback,):
                try:
                    photo = fn(key[0], col, size)
                    break
                except Exception:
                    continue
            if photo is None:
                return None
            self._kofi_images[key] = photo
        return self._kofi_images[key]

    def _tick_kofi_icon(self):
        try:
            if self.root.winfo_exists():
                self.win.refresh_kofi()
                self.root.after(60000, self._tick_kofi_icon)
        except Exception:
            pass

    def open_kofi_support(self):
        try:
            webbrowser.open(KOFI_URL)
        except Exception as e:
            self.log(f"Ko-fi open error: {e}")

    def update_autostart_status_ui(self):
        self._win_refresh()

    def repair_autostart_task_clicked(self):
        mode = self.get_autostart_mode()
        threading.Thread(target=self.apply_autostart_mode_in_os, args=(mode, True, True, True), daemon=True).start()

    def on_autostart_mode_changed(self):
        mode = _safe_autostart_mode(self.autostart_mode_var.get())
        self._autostart_mode_val = mode
        self.config["autostart_mode"] = mode
        self.config["run_on_startup"] = (mode == "after_login")
        self.config["run_before_login"] = (mode == "before_login")
        self.save_tray_prefs()
        threading.Thread(target=self.apply_autostart_mode_in_os, args=(mode, True, True, False), daemon=True).start()

    def on_shortcuts_pref_changed(self):
        d_val, s_val = bool(self.desk_sc_var.get()), bool(self.smenu_sc_var.get())
        self.config["desktop_shortcut"] = d_val
        self.config["start_menu_shortcut"] = s_val
        self._atomic_save_config()
        threading.Thread(target=_create_or_remove_windows_shortcuts, args=(APP_ROOT_PATH, d_val, s_val), daemon=True).start()

    def save_tray_prefs(self):
        # Thread-safe: čte pouze čistě Pythonové atributy, nikdy Tk proměnné (lze volat z libovolného vlákna i z __init__).
        st_val = bool(getattr(self, "_start_tray_val", self.config.get("start_in_tray", False)))
        sp_val = bool(getattr(self, "_skip_prompt_val", self.config.get("skip_tray_prompt", False)))
        am_val = _safe_autostart_mode(getattr(self, "_autostart_mode_val", self.get_autostart_mode()) or "off")
        self.config["start_in_tray"] = st_val
        self.config["tray_minimize"] = st_val
        self.config["skip_tray_prompt"] = sp_val
        self.config["autostart_mode"] = am_val
        self.config["run_on_startup"] = (am_val == "after_login")
        self.config["run_before_login"] = (am_val == "before_login")
        self.config["ui_lang"] = wc.get_worker_lang()
        self.config["accept_jobs"] = bool(getattr(self, "accept_jobs", self.config.get("accept_jobs", True)))
        self._atomic_save_config()

    def on_close_button_clicked(self):
        """Křížek okna: worker běží dál u hodin; napoprvé (a dokud uživatel nezvolí „Příště se neptat“) se zeptá."""
        if self.skip_prompt_var.get():
            self.hide_to_tray()
            return
        ask = tk.BooleanVar(self.root, False)

        def _hide():
            if ask.get():
                self.skip_prompt_var.set(True)
                self._skip_prompt_val = True
                self.save_tray_prefs()
            self.hide_to_tray()
        self.win.dialog(wc.T("wnd_close_t"), wc.T("wnd_close_d"),
                        [(wc.T("wnd_close_hide"), "chevron-down", "pri", _hide), (wc.T("wnd_close_quit"), "stop-sign", "danger", self.request_stop)],
                        icon="desktop", tone="info", check=(wc.T("wnd_close_ask"), ask), focus=0)

    def update_telemetry_canvas_ui(self, cpu_tot, cpu_hb, ram_usd, ram_tot, ram_hb, gpus=None):
        self._load = {"cpu": float(cpu_tot or 0), "cpu_hb": float(cpu_hb or 0), "ram": float(ram_usd or 0), "ram_total": float(ram_tot or 0),
                      "ram_hb": float(ram_hb or 0), "gpus": gpus}

        def _draw():
            if self.win is not None and self.root.winfo_exists() and self.win.visible():
                self.win.draw_load()
        self.run_in_main_thread(_draw)

    # ---- karty převodů
    def set_job_info(self, job_id, payload, rel_source: str = "", title: str = ""):
        """Název výstupu, zdroj, titul a kodér úlohy pro kartu (title = jen název, u filmu čekajícího z minula)."""
        try:
            info = wc.job_card_info(payload, rel_source) if payload is not None else {}
        except Exception:
            info = {}
        if title:
            info["title"] = title
        self._job_info[str(job_id)] = info

    def update_job_ui(self, job_id, phase: str, prog=0.0, fps=0.0, eta=None, speed=0.0, done_b=0, total_b=0, elapsed=0, note=""):
        """Krok převodu (WIN_JOB_PHASES) a jeho čísla pro kartu v okně: fps = snímky za sekundu, eta = zbývá sekund,
        speed = MB/s, done_b / total_b = zkopírováno / celkem bajtů, elapsed = uplynulo sekund (0 = od začátku úlohy)."""
        sid = str(job_id)
        row = {"phase": phase, "prog": wc.clamp_num(prog, 0.0, 100.0, 0.0), "fps": float(fps or 0), "eta": eta, "speed": float(speed or 0),
               "done_b": int(done_b or 0), "total_b": int(total_b or 0), "elapsed": int(elapsed or 0), "note": str(note or ""),
               "t0": self._job_ui_start_ts.setdefault(sid, time.time()), "info": self._job_info.get(sid) or {}}

        def _upd():
            self._job_ui_rows[sid] = row
            new = sid not in self._job_ui_order
            if new:
                self._job_ui_order.append(sid)
            if self.win is not None and self.win.visible():
                self.win.refresh() if new else self.win.draw_jobs()
        self.run_in_main_thread(_upd)

    def remove_job_ui(self, job_id):
        sid = str(job_id)
        self._job_ui_start_ts.pop(sid, None)
        self._job_info.pop(sid, None)

        def _upd():
            self._job_ui_rows.pop(sid, None)
            if sid in self._job_ui_order:
                self._job_ui_order.remove(sid)
            if self.win is not None:
                self.win.refresh()
        self.run_in_main_thread(_upd)

    def note_job_done(self, job_id, sec: float):
        """Poslední dokončený převod – ukáže se, když worker nic nedělá."""
        self._last_done = {"title": (self._job_info.get(str(job_id)) or {}).get("title") or f"#{job_id}", "ts": time.time(), "sec": float(sec or 0)}

    def log(self, message):
        write_file_log(message)
        with self._log_lock:                              # pořadí v paměti = pořadové číslo, i když loguje víc vláken najednou
            self.log_lines.append((time.strftime("%H:%M:%S"), win_log_kind(str(message)), str(message), next(self._log_seq)))
            first, self._log_due = not self._log_due, True

        def _upd():
            self._log_due = False
            if self.win is not None and self.root.winfo_exists():
                self.win.log_new()
        if first and not self.run_in_main_thread(_upd):   # nával řádků = jedno doplnění okna
            self._log_due = False

    def log_since(self, seq: int) -> list:
        """Řádky logu novější než pořadové číslo seq."""
        with self._log_lock:
            return list(itertools.takewhile(lambda ln: ln[3] > seq, reversed(self.log_lines)))[::-1]

    def rebind_manager_clicked(self):
        """Uživatel potvrdí, že Manager na nastavené adrese je ten správný → worker se na něj naváže."""
        f_id = wc.foreign_manager_id()
        if not f_id:
            self._win_refresh()
            return
        url = str(self.config.get("server_url") or "")
        # odpověď bez ID (starší Manager) – jde jen zapomenout vazbu; ID se uloží z první odpovědi, která ho má
        text = wc.T('w_mgr_bind_confirm_noid', url, wc.bound_manager_id()) if f_id == "-" else wc.T('w_mgr_bind_confirm', url, f_id, wc.bound_manager_id())

        def _bind():
            if not wc.rebind_to_manager("" if f_id == "-" else f_id):
                self.win.dialog(wc.T('w_mgr_bind_title'), wc.T('w_mgr_bind_failed'), [(wc.T("wnd_understood"), None, "sec", None)], tone="err")
            self.force_update_check = True
            self._win_refresh()
        self.win.dialog(wc.T('w_mgr_bind_title'), text, [(wc.T("wnd_bind"), "check", "warn", _bind), (wc.T("wnd_back"), None, "sec", None)], icon="shield")

    def set_connection_status(self, online, mark_checked: bool = False):
        if mark_checked:
            self._initial_conn_checked = True
        self.is_online_state = bool(online)
        if online:
            self.needs_manager_url_setup = False
            if not self._ever_connected_logged:
                self._ever_connected_logged = True
                self.log(wc.T('w_init_connected_log'))
        self._win_refresh()
        self.refresh_tray_and_window_icon()

    def update_accept_btn_ui(self):
        def _upd():
            if self.win is not None:
                self.accept_var.set(self.accept_jobs)
                self.win.refresh()
            self.refresh_tray_and_window_icon()
        self.run_in_main_thread(_upd)

    def request_stop(self):
        """Ukončit: s běžícím převodem se nejdřív zeptá (úlohy se pak hned vrátí do fronty)."""
        with self.jobs_lock:
            n = len(self.active_jobs)
        if n == 0:
            self._quit_now()
            return
        text = win_plural("wnd_quit", n)
        if self.get_held_job_ids():
            text += "\n\n" + wc.T("wnd_quit_held")
        self._ask_in_window(wc.T("wnd_quit_t"), text, [(wc.T("wnd_quit"), "stop-sign", "armed", self._quit_now), (wc.T("wnd_back"), None, "sec", None)], "stop-sign")

    def _ask_in_window(self, title, text, buttons, icon):
        """Dotaz v okně; z nabídky u hodin se okno nejdřív ukáže."""
        wait = 0
        if not self.win.visible():
            self.restore_from_tray()
            wait = 250
        self.root.after(wait, lambda: self.win.dialog(title, text, buttons, icon=icon, tone="err"))

    def prompt_uninstall_worker(self):
        """Odinstalovat: dotaz řekne i to, co se stane s běžícími převody a s hotovými filmy, které ještě nejsou uložené."""
        with self.jobs_lock:
            n = len(self.active_jobs)
        held = self.get_held_job_ids()
        text = wc.T("wnd_un_d")
        if n:
            text += "\n\n" + wc.T("wnd_un_jobs", n)
        if held:
            names = ", ".join((self._job_info.get(str(j)) or {}).get("title") or f"#{j}" for j in held)
            text += "\n\n" + wc.T("wnd_un_held", names)
        self._ask_in_window(wc.T("wnd_un_t"), text, [(wc.T("wnd_uninstall"), "trash", "armed", self._uninstall_now), (wc.T("wnd_back"), None, "sec", None)], "trash")

    def _uninstall_now(self):
        self._stop_work("uninstall")
        self._when_cleaned(time.time() + 6.0, self._uninstall_files)

    def _uninstall_files(self):
        base_d = APP_ROOT_PATH
        target_path, work_d = _resolve_launcher_target_and_workdir(base_d)

        try:
            _create_or_remove_windows_shortcuts(base_d, desktop_enabled=False, start_menu_enabled=False)
        except Exception:
            pass

        if os.name == "nt":
            # Autostart has a fixed name: remove it only when it starts THIS installation (or a deleted one) –
            # a newer copy of the worker in another folder keeps its autostart.
            try:
                my_root = wc.win_install_root(base_d)
                run_ours = wc.win_ref_is_ours_or_stale(_read_run_key_command(), my_root)
                _task_cmd = _read_autostart_task_command()
                task_ours = wc.win_ref_is_ours_or_stale(_task_cmd, my_root) if _task_cmd else (not _find_other_install_root(base_d))
            except Exception:
                run_ours = task_ours = True       # helper unavailable → behaviour before 2.12.0
            if run_ours:
                try:
                    k = winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run", 0, winreg.KEY_SET_VALUE)
                    try:
                        winreg.DeleteValue(k, "HBClusterWorker")
                    except Exception:
                        pass
                    winreg.CloseKey(k)
                except Exception:
                    pass
            if task_ours:
                try:
                    _delete_before_login_task(allow_uac=True)
                except Exception:
                    pass
            try:
                _hbw_unregister_install(base_d)
            except Exception:
                pass

        cands = [
            os.path.join(work_d, "Uninstall_Worker.bat"),
            os.path.join(base_d, "Uninstall_Worker.bat"),
            os.path.join(os.path.dirname(base_d), "Uninstall_Worker.bat"),
        ]
        uninst_bat = None
        for cb in cands:
            if os.path.isfile(cb):
                uninst_bat = cb
                break

        if hasattr(self, "tray_icon") and self.tray_icon:
            try:
                self.tray_icon.remove()
            except Exception:
                pass

        # Job Object: vypnout KILL_ON_JOB_CLOSE před spuštěním Uninstall_Worker.bat, jinak by ho Windows zabil spolu s tímto procesem!
        try:
            wc.release_windows_kill_on_close_job()
        except Exception:
            pass

        if uninst_bat:
            try:
                subprocess.Popen(["cmd.exe", "/c", uninst_bat, "--silent"], creationflags=0x08000000)
            except Exception:
                pass
        else:
            try:
                del_cmd = f'ping 127.0.0.1 -n 2 >nul & rmdir /s /q "{work_d}"'
                subprocess.Popen(["cmd.exe", "/c", del_cmd], creationflags=0x08000000)
            except Exception:
                pass

        try:
            self.root.destroy()
        except Exception:
            pass
        sys.exit(0)

    def any_running_job_paused(self) -> bool:
        with self.jobs_lock:
            return any(bool(d.get("user_paused")) for d in self.active_jobs.values())

    def _sync_job_suspend_state(self, job_id):
        """Idempotentně sladí stav pozastavení (NtSuspendProcess/NtResumeProcess) procesu úlohy s user_paused."""
        with self.jobs_lock:
            jd = self.active_jobs.get(job_id)
            if not jd:
                return
            proc = jd.get("process")
            want_paused = bool(jd.get("user_paused"))
            p_state = jd.get("pause_guard_state")
            if p_state is None:
                p_state = {"suspended": False, "reason": "", "lock": threading.Lock()}
                jd["pause_guard_state"] = p_state
        if not proc or proc.poll() is not None:
            return
        st_lock = p_state.get("lock")
        if st_lock is not None:
            st_lock.acquire()
        try:
            if want_paused:
                if not p_state.get("suspended"):
                    wc.suspend_or_resume_process_tree(proc, suspend=True)
                    p_state["suspended"] = True
                    p_state["reason"] = "USER"
            else:
                if p_state.get("suspended") and p_state.get("reason") != "DISK":
                    wc.suspend_or_resume_process_tree(proc, suspend=False)
                    p_state["suspended"] = False
                    p_state["reason"] = ""
                    with self.jobs_lock:
                        if job_id in self.active_jobs:
                            self.active_jobs[job_id]["step_message"] = ""
                            self.active_jobs[job_id]["disk_paused"] = False
        finally:
            if st_lock is not None:
                st_lock.release()

    def toggle_pause_running_jobs(self):
        with self.jobs_lock:
            j_ids = list(self.active_jobs.keys())
            if not j_ids:
                self.log(wc.T('w_no_active_job_running'))
                return
            cur_p = any(bool(d.get("user_paused")) for d in self.active_jobs.values())
            target_p = not cur_p
            self.pending_pause_override = target_p
            for jid, jd in self.active_jobs.items():
                jd["user_paused"] = target_p

        for jid in j_ids:
            self._sync_job_suspend_state(jid)

        self.update_pause_encode_btn_ui()
        self.refresh_tray_and_window_icon()
        if target_p:
            self.log(wc.T('w_running_encode_paused_frozen', len(j_ids)))
        else:
            self.log(wc.T('w_running_encode_resumed', len(j_ids)))

        def _sync_pause(ids_list, pause_val):
            try:
                srv = self.config.get("server_url", "").rstrip("/")
                act_s = "freeze" if pause_val else "unfreeze"
                r = api_request("POST", f"{srv}/api/v2/jobs/action", json={"job_ids": ids_list, "action": act_s}, timeout=5)
                if r.status_code == 200 and self.pending_pause_override == pause_val:
                    self.pending_pause_override = None
            except Exception:
                pass

        threading.Thread(target=_sync_pause, args=(j_ids, target_p), daemon=True).start()

    def update_sleep_prevention_state(self):
        mode = str(getattr(self, "sleep_prevention_mode", "encoding") or "encoding").strip().lower()
        if mode == "always":
            keep = True
        elif mode == "off":
            keep = False
        else:
            # „Během převodu“ (chytře): vzhůru při převodu, ještě SLEEP_GRACE_SEC po poslední úloze
            # a dokud ve frontě Manageru čekají úlohy, které může tento worker vzít (příjem zapnutý, online).
            with self.jobs_lock:
                act_cnt = len(self.active_jobs)
            hand = getattr(getattr(self, "svc_runner", None), "hand", None)
            busy = (act_cnt > 0 or self.uploading_held_job_id is not None or bool(hand and hand.busy))
            now_t = time.time()
            if busy:
                self._last_job_activity_ts = now_t
            recent = (now_t - float(getattr(self, "_last_job_activity_ts", 0) or 0)) < SLEEP_GRACE_SEC
            queued = bool(getattr(self, "accept_jobs", True) and (getattr(self, "is_online_state", False) or wc.MGR_UPDATE.active())
                          and int(getattr(self, "manager_waiting_jobs", 0) or 0) > 0)
            keep = busy or recent or queued
        now_t = time.time()
        # Probuzení ze spánku (mezera v pravidelném 3s tiku): pár minut vzhůru, ať se worker stihne spojit
        # s Managerem a vzít čekající úlohu; když nic nečeká, Windows PC zase uspí.
        last_tick = float(getattr(self, "_sleep_tick_ts", 0) or 0)
        if last_tick and now_t - last_tick > 90:
            self._wake_check_until = now_t + 60      # nejvýš minuta; po první odpovědi Manageru se zkrátí
            self._wake_check_pending = True
        self._sleep_tick_ts = now_t
        if mode == "encoding" and now_t < float(getattr(self, "_wake_check_until", 0) or 0):
            keep = True
        # Kontrolní buzení: jen v režimu „Během převodu“, se zapnutým příjmem úloh a na napájení ze sítě.
        want_timer = (mode == "encoding" and bool(getattr(self, "wake_check", True))
                      and bool(getattr(self, "accept_jobs", True)) and is_on_ac_power())
        if want_timer:
            if now_t - float(getattr(self, "_wake_arm_ts", 0) or 0) > 60:
                self._wake_arm_ts = now_t
                arm_wake_timer(WAKE_CHECK_MINUTES)
        elif _wake_timer_armed:
            cancel_wake_timer()
            self._wake_arm_ts = 0.0
        set_keep_awake(keep)

    def on_wake_check_changed(self):
        self.wake_check = bool(self.wake_check_var.get())
        self.config["wake_check"] = self.wake_check
        self.save_tray_prefs()
        self.update_sleep_prevention_state()

    def on_sleep_mode_changed(self):
        mode = str(self.sleep_mode_var.get() or "encoding").strip().lower()
        if mode not in ("encoding", "always", "off"):
            mode = "encoding"
        self.sleep_prevention_mode = mode
        self.config["sleep_prevention_mode"] = mode
        self.save_tray_prefs()
        self.update_sleep_prevention_state()

    # ------------------------------------------------------------------ servisní úlohy (2.16.0-dev.6)
    def on_svc_help_changed(self):
        """Změna volby „Pomáhat s přípravou úloh“ v okně: pošle se Manageru s dalším dotazem na servisní úlohu
        (Manager je pro volbu zdroj pravdy – jde nastavit i z karty workeru)."""
        h = str(self.svc_help_var.get() or "busy")
        if h not in ("busy", "idle", "off"):
            h = "busy"
        hp = bool(self.svc_paused_var.get())
        self.config["svc_help"] = h
        self.config["svc_help_paused"] = hp
        self.save_tray_prefs()
        runner = getattr(self, "svc_runner", None)
        if runner is not None:
            runner.pending_help = h
            runner.pending_help_paused = hp
            runner.wake()

    def on_svc_reply(self, d: dict):
        """Odpověď Manageru na dotaz na servisní úlohu: worker je spojený a volby z Manageru se ukážou v okně."""
        if not getattr(self, "is_online_state", False):
            self.set_connection_status(True, mark_checked=True)
        runner = getattr(self, "svc_runner", None)
        if runner is None or runner.pending_help is not None or runner.pending_help_paused is not None:
            return
        h = str(d.get("help") or "busy")
        hp = bool(d.get("help_paused"))
        if h != self.config.get("svc_help") or hp != bool(self.config.get("svc_help_paused", False)):
            self.config["svc_help"] = h
            self.config["svc_help_paused"] = hp
            self.save_tray_prefs()

            def _ui():
                if hasattr(self, "svc_help_var"):
                    self.svc_help_var.set(h)
                    self.svc_paused_var.set(hp)
            self.run_in_main_thread(_ui)

    def svc_state(self) -> dict:
        """Stav workeru pro servisní úlohy (worker_core.ServiceTaskRunner)."""
        with self.jobs_lock:
            busy = bool(self.active_jobs)
        busy = busy or self.uploading_held_job_id is not None
        hs = getattr(self, "handshake_state", {}) or {}
        eff = self.resolve_windows_power_mode()
        night = str(self.power_mode or "").upper() == "NIGHT" and eff != "FULL"
        direct = bool(hs.get("verified") and hs.get("inputs_ok")) and not self.is_http_relay_active()
        return {"ok": bool(self.is_running and not self.update_in_progress and self.config.get("server_url")),
                "busy": busy, "direct": direct, "hb": str((self.cached_diag or {}).get("hb_version") or ""),
                "night": night, "cpus": wc.power_mode_cpus(eff, list(range(os.cpu_count() or 1)), self.hybrid_cpu, self.custom_cores),
                "hb_bin": HANDBRAKE_CLI, "ffmpeg_bin": FFMPEG_CLI or "", "inputs": self.get_inputs_dir(),
                "outputs": self.get_outputs_dir(), "version": CURRENT_VERSION,
                "out_direct": bool(hs.get("verified") and hs.get("outputs_ok")) and not self.is_http_relay_active()}

    def _hand_get(self, jid: int):
        """Podržený hotový film k předání jinému workeru (worker_core.HandOver); None = nemá ho, nebo ho právě ukládá."""
        with self.held_lock:
            return dict(self.held_jobs[jid]) if jid in self.held_jobs and jid != self.uploading_held_job_id else None

    def _hand_add(self, jid: int, meta: dict, peer: str):
        """Převzatý hotový film: od teď ho drží a později uloží tenhle worker."""
        with self.held_lock:
            self.held_jobs[jid] = meta
        self.set_job_info(jid, None, title=os.path.splitext(os.path.basename(str(meta.get("orig_d") or "")))[0])
        self.update_job_ui(jid, "hold", 100.0, total_b=int(meta.get("out_size_bytes") or 0), note=wc.T('w_hand_from', peer))

    def start_service_tasks(self):
        try:
            self.svc_runner = wc.ServiceTaskRunner(
                lambda: self.config.get("server_url", ""), lambda: self.config.get("worker_name", ""), self.svc_state,
                lambda: LOCAL_TEMP_DIR, log_fn=self.log,
                tools_acquire_fn=lambda k: (TOOLS.acquire(k, _tool_globals), TOOLS.job_paths(k, _tool_globals))[1],
                tools_release_fn=TOOLS.release, on_reply_fn=self.on_svc_reply, api_fn=api_request,
                held={"get": self._hand_get, "add": self._hand_add})
            self.svc_runner.start()
        except Exception as e:
            self.log(f"[SVC] {e}")

    def apply_custom_cpu_preset(self, preset: str):
        hyb = self.hybrid_cpu or {}
        tot = int(hyb.get("total_threads") or (os.cpu_count() or 1))
        if preset == "p_only" and hyb.get("p_core_indices"):
            cores = list(hyb["p_core_indices"])
        elif preset == "e_only" and hyb.get("e_core_indices"):
            cores = list(hyb["e_core_indices"])
        elif preset == "no_smt" and hyb.get("no_smt_indices"):
            cores = list(hyb["no_smt_indices"])
        else:
            cores = list(range(tot))
        self.custom_cores = wc.normalize_custom_cores(cores, tot) or list(range(tot))
        self.power_mode = "CUSTOM"
        self.pending_power_override = "CUSTOM"
        self.pending_custom_cores_override = list(self.custom_cores)
        self.config["custom_cores"] = list(self.custom_cores)
        self.save_tray_prefs()
        self._refresh_custom_cpu_core_buttons_ui()
        self.apply_current_power_state_now()
        self.save_custom_cores_to_manager()

    def toggle_custom_core_idx(self, idx: int):
        hyb = self.hybrid_cpu or {}
        tot = int(hyb.get("total_threads") or (os.cpu_count() or 1))
        cur = set(self.custom_cores) if self.custom_cores else set(range(tot))
        if idx in cur:
            if len(cur) <= 1:
                return
            cur.remove(idx)
        else:
            cur.add(idx)
        self.custom_cores = sorted(cur)
        self.power_mode = "CUSTOM"
        self.pending_power_override = "CUSTOM"
        self.pending_custom_cores_override = list(self.custom_cores)
        self.config["custom_cores"] = list(self.custom_cores)
        self.save_tray_prefs()
        self._refresh_custom_cpu_core_buttons_ui()
        self.apply_current_power_state_now()
        self.save_custom_cores_to_manager()

    def save_custom_cores_to_manager(self):
        cores_copy = list(self.custom_cores)
        pm_copy = self.power_mode

        def _sync():
            try:
                wn = self.config.get("worker_name", "")
                srv = self.config.get("server_url", "").rstrip("/")
                if not srv or not wn:
                    return
                r = api_request(
                    "POST", f"{srv}/api/v2/workers/{wn}/policy",
                    json={"power_mode": pm_copy, "custom_cores": cores_copy},
                    timeout=5
                )
                if _policy_saved_ok(r):
                    if self.pending_power_override == pm_copy:
                        self.pending_power_override = None
                    if self.pending_custom_cores_override == cores_copy:
                        self.pending_custom_cores_override = None
            except Exception:
                pass

        threading.Thread(target=_sync, daemon=True).start()

    def open_worker_folder(self):
        target_dir = APP_ROOT_PATH if os.path.isdir(APP_ROOT_PATH) else os.path.dirname(os.path.abspath(__file__))
        try:
            if os.name == "nt":
                os.startfile(target_dir)
            else:
                subprocess.Popen(["xdg-open", target_dir])
        except Exception as e:
            self.log(f"Open folder error: {e}")

    # ---- konec workeru, vypnutí a uspání počítače (2.16.0-dev.19) ---------------------------------------------------
    def report_leaving(self, reason: str, budget_s: float = 3.0) -> bool:
        """Řekne Manageru, proč worker končí: rozdělané převody jdou hned zpět do fronty a pokus se jim nepočítá.
        Volá se z vlákna okna zpráv (Windows na něj při vypínání čekají) i z hlavního vlákna; stejný důvod jen jednou."""
        with self._leave_lock:
            if self._leaving == reason and time.time() - self._leaving_ts < 30:
                return True
            self._leaving, self._leaving_ts = reason, time.time()
            lines = global_log_buffer.drain(100) if global_log_buffer else []
            ok = wc.report_leaving(self.config.get("server_url"), self.config.get("worker_name"), reason,
                                   LOCAL_TEMP_DIR, lines, budget_s=budget_s)
            if not ok and lines:
                global_log_buffer.requeue(lines)
            return ok

    def on_system_suspend(self):
        self._woken_at = 0.0
        try:
            self.report_leaving("sleep", budget_s=1.5)
        except Exception:
            pass

    def on_windows_session_query(self):
        """Windows se chystají vypnout nebo odhlásit uživatele. Ještě to může zrušit jiný program, proto se jen
        poznamená čas – převod, který teď spadne, nejspíš ukončily Windows (_ended_by_windows)."""
        self._session_query_ts = time.time()

    def on_windows_session_end(self, ending: bool, logoff: bool):
        if not ending:
            self._session_query_ts = 0.0             # vypnutí zrušené – worker jede dál
            return
        try:
            self.report_leaving("logoff" if logoff else "shutdown", budget_s=3.0)
        except Exception:
            pass

    def _ended_by_windows(self) -> bool:
        """Skončil převod proto, že se Windows vypínají nebo odhlašují uživatele? Pak to není chyba úlohy."""
        def _sure():
            return self._leaving in ("shutdown", "logoff") or wc.windows_session_ending()
        if _sure():
            return True
        if not self._session_query_ts or time.time() - self._session_query_ts > 60:
            return False
        t_end = time.time() + 5.0                    # Windows se zeptaly – počkat, jestli opravdu skončí
        while time.time() < t_end and self._session_query_ts:
            if _sure():
                return True
            time.sleep(0.1)
        return False

    def on_system_wake_up(self):
        self._leaving = ""
        again, self._woken_at = time.time() - self._woken_at < 10, time.time()      # Windows probuzení oznamují dvěma zprávami za sebou
        # Po WM_POWERBROADCAST hned nastavit okno kontroly (60 s), aby Windows neuspal PC zpět dřív než Manager odpoví
        self._wake_check_until = time.time() + 60
        self._wake_check_pending = True
        self.update_sleep_prevention_state()
        self.force_update_check = True
        if again:
            return
        self.log(wc.T('w_system_resumed_standby_reconnectin'))
        self.shares.reset()                  # síťové disky se po probuzení teprve připojují
        threading.Thread(target=self.perform_storage_handshake, kwargs={"force_log": False}, daemon=True).start()

    def refresh_tray_and_window_icon(self, force: bool = False):
        # Kreslí se výhradně v hlavním vlákně a stav se čte až v okamžiku kreslení. Dřív si každé vlákno spočítalo
        # stav samo a poslalo hotové barvy přes root.after(0) – starší „červený“ snímek pak mohl přepsat novější
        # zelený a velká ikona na hlavním panelu Windows 11 zůstala viset na [!] (hlášení 2.12.1).
        if threading.current_thread() is not getattr(self, "_ui_thread", threading.current_thread()):
            lk = getattr(self, "_icon_refresh_lock", None)
            if lk is None:
                return
            with lk:
                self._icon_refresh_force = bool(self._icon_refresh_force or force)
                if self._icon_refresh_pending:
                    return
                self._icon_refresh_pending = True

            def _run_icon_refresh():
                with lk:
                    f = self._icon_refresh_force
                    self._icon_refresh_pending = False
                    self._icon_refresh_force = False
                self.refresh_tray_and_window_icon(force=f)
            self.run_in_main_thread(_run_icon_refresh)
            return

        with self.jobs_lock:
            act_list = list(self.active_jobs.values())
        with self.held_lock:
            held_cnt = len(self.held_jobs)

        act_cnt = len(act_list)
        user_paused = any(d.get("user_paused") for d in act_list)
        disk_paused = any(d.get("disk_paused") for d in act_list)
        any_io = any((d.get("speed_mbps") or 0) > 0 and (d.get("fps_current") or 0) == 0 for d in act_list)

        init_checked = bool(getattr(self, "_initial_conn_checked", False))
        # Upozornění [!] jen při skutečném problému s úložištěm = zadaná složka není dostupná a worker nedostává úlohy.
        # Worker bez složek pracuje přes Manager, to problém není. A ne v prvních 90 s po startu (viz storage_view): první
        # kontrola často proběhne dřív, než Windows připojí sdílené složky, a hned další projde (hlášení 2.12.1, 2.12.3-dev.2).
        storage_failed = self.storage_view()[0] == "problem"
        mgr_upd = not self.is_online_state and wc.MGR_UPDATE.active()      # ikona zůstane, jaká byla; proč, je v popisku

        if not init_checked and not self.is_online_state:
            # Při startu aplikace (dokud ještě neproběhl první test spojení s Managerem)
            # nikdy nenastavujeme červenou chybovou ikonu s vykřičníkem [!], ale výchozí ikonu aplikace.
            bg_h, brd_h, sym = "#0b1626", "#22d3ee", "HBW"
            dot_h = wc.TITLE_DOT_COLORS["ok"]
            st_tip = wc.T('w_ready_awaiting_manager')
        elif not self.is_online_state and not mgr_upd:
            bg_h, brd_h, sym = "#e11d48", "#fda4af", "!"
            dot_h = wc.TITLE_DOT_COLORS["offline"]
            st_tip = wc.T('w_offline')
        elif storage_failed:
            # Manager je online, jen úložiště ještě neprošlo (často jen první krátký pokus po startu / aktualizaci).
            # Stejně jako stavový řádek v okně: oranžové upozornění, ne červená chyba.
            bg_h, brd_h, sym = "#d97706", "#fde68a", "!"
            dot_h = wc.TITLE_DOT_COLORS["paused"]
            st_tip = wc.T('w_manager_online_storage_unreachable')
        # Pauza převodu a vypnutý příjem úloh jsou dvě různé věci (2.12.3, dotaz autora – dřív obojí stejná oranžová „1“):
        #  - pozastavený převod (tlačítko ⏸) = oranžový odznak se symbolem pauzy (‖), převod opravdu stojí,
        #  - čekání na místo na disku / na odeslání výsledku = oranžový s počtem úloh,
        #  - vypnutý příjem úloh, ale převod běží dál = zelený s počtem (práce pokračuje), v popisku poznámka,
        #  - vypnutý příjem a nic neběží = oranžový symbol pauzy (worker nic nedělá a nic nového nevezme).
        elif user_paused:
            bg_h, brd_h, sym = "#d97706", "#fde68a", "I"
            dot_h = wc.TITLE_DOT_COLORS["paused"]
            st_tip = wc.T('logo_st_warn_paused')
        elif disk_paused or held_cnt > 0:
            bg_h, brd_h = "#d97706", "#fde68a"
            sym = wc.tray_symbol_for_count(act_cnt) or "I"
            dot_h = wc.TITLE_DOT_COLORS["paused"]
            st_tip = wc.T('w_paused_waiting_disk')
        elif act_cnt > 0:
            bg_h, brd_h = "#059669", "#6ee7b7"
            sym = "↓" if (any_io and act_cnt == 1) else wc.tray_symbol_for_count(act_cnt)
            dot_h = wc.TITLE_DOT_COLORS["ok"]
            st_tip = wc.T('w_active', act_cnt)
            if not self.accept_jobs:
                st_tip = f"{st_tip} · {wc.T('logo_st_warn_intake')}"
        elif not self.accept_jobs:
            bg_h, brd_h, sym = "#d97706", "#fde68a", "I"
            dot_h = wc.TITLE_DOT_COLORS["paused"]
            st_tip = wc.T('logo_st_warn_intake')
        else:
            bg_h, brd_h, sym = "#0b1626", "#22d3ee", "HBW"
            dot_h = wc.TITLE_DOT_COLORS["ok"]
            st_tip = wc.T('w_online_idle')
        if mgr_upd:
            st_tip = wc.T('wnd_st_mgr_upd')

        w_name = self.config.get("worker_name", "Worker")
        tip_full = f"HB Worker [{w_name}] v{CURRENT_VERSION} — {st_tip}"
        sig = (bg_h, brd_h, sym, dot_h, st_tip)
        sig_changed = force or (sig != getattr(self, "_last_win_icon_sig", None))

        if hasattr(self, "tray_icon") and self.tray_icon:
            png_b64 = self.tray_icon.update_status_visual(bg_h, brd_h, sym, tip_full)
            if png_b64 or sig_changed:
                self._last_win_icon_sig = sig
                if not png_b64:
                    _, b64_32 = render_tray_status_icon(bg_h, brd_h, sym, 32)
                    _, b64_48 = render_tray_status_icon(bg_h, brd_h, sym, 48)
                    png_b64 = (b64_48, b64_32)
                dot_pngs = []
                for d_sz in (24, 20, 16):
                    try:
                        dot_pngs.append(wc.render_title_dot_icon(dot_h, d_sz)[1])
                    except Exception:
                        pass
                if isinstance(png_b64, tuple):
                    png_b64 = tuple(list(png_b64) + dot_pngs)

                def _set_win_ico(b64_pair, _bg=bg_h, _brd=brd_h, _sym=sym, _dot=dot_h, _tip=st_tip):
                    try:
                        if not self.root.winfo_exists():
                            return
                        if os.name != "nt":
                            if isinstance(b64_pair, tuple):
                                imgs = [tk.PhotoImage(data=b) for b in b64_pair if b]
                                if imgs:
                                    self._tk_win_icon_ref = imgs
                                    self.root.wm_iconphoto(True, *imgs)
                            else:
                                self._tk_win_icon_ref = tk.PhotoImage(data=b64_pair)
                                self.root.wm_iconphoto(True, self._tk_win_icon_ref)

                        # Windows (2.12.3): velká ikona okna / hlavního panelu = stále logo HB Workeru, stav ukazuje
                        # odznak v rohu (_TaskbarOverlay) – změny celé ikony Windows 11 na hlavním panelu neprováděly
                        # spolehlivě. Malá ikona v titulku okna dál ukazuje barevnou tečku stavu.
                        if os.name == "nt" and hasattr(self, "tray_icon") and self.tray_icon:
                            bgra_sm, _ = wc.render_title_dot_icon(_dot, 16)
                            new_sm = self.tray_icon._create_win32_hicon(bgra_sm, 16)
                            new_lg = getattr(self, "_win_hicon_logo", None)
                            if not new_lg:
                                try:
                                    _ico_p = os.path.join(APP_ROOT_PATH, "hbw.ico")
                                    if os.path.isfile(_ico_p):
                                        _li = ctypes.windll.user32.LoadImageW
                                        _li.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT, ctypes.c_int, ctypes.c_int, wintypes.UINT]
                                        _li.restype = wintypes.HANDLE
                                        new_lg = _li(None, _ico_p, 1, 48, 48, 0x10)   # IMAGE_ICON, LR_LOADFROMFILE
                                except Exception:
                                    new_lg = None
                                if not new_lg:
                                    _bgra_logo, _ = render_tray_status_icon("#0b1626", "#22d3ee", "HBW", 48)
                                    new_lg = self.tray_icon._create_win32_hicon(_bgra_logo, 48)
                                self._win_hicon_logo = new_lg
                            u32 = ctypes.windll.user32
                            u32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
                            u32.SendMessageW.restype = wintypes.LPARAM
                            u32.GetParent.argtypes = [wintypes.HWND]
                            u32.GetParent.restype = wintypes.HWND
                            hwnd_self = self.root.winfo_id()
                            hwnd_parent = u32.GetParent(hwnd_self)
                            for hw in (hwnd_self, hwnd_parent):
                                if hw:
                                    if new_sm:
                                        u32.SendMessageW(hw, 0x0080, 0, new_sm)  # WM_SETICON, ICON_SMALL
                                    if new_lg:
                                        u32.SendMessageW(hw, 0x0080, 1, new_lg)  # WM_SETICON, ICON_BIG
                            # Hlavní panel Windows 11 si po obnovení okna z traye někdy vezme ikonu třídy okna
                            # místo ikony okna → nastavit stejnou ikonu i třídě (GCLP_HICON / GCLP_HICONSM).
                            if hwnd_parent:
                                try:
                                    _scl = getattr(u32, "SetClassLongPtrW", None) or u32.SetClassLongW
                                    _scl.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_void_p]
                                    _scl.restype = ctypes.c_void_p
                                    if new_lg:
                                        _scl(hwnd_parent, -14, new_lg)   # GCLP_HICON
                                    if new_sm:
                                        _scl(hwnd_parent, -34, new_sm)   # GCLP_HICONSM
                                except Exception:
                                    pass
                            old_sm = getattr(self, "_win_hicon_small", None)
                            self._win_hicon_small = new_sm
                            u32.DestroyIcon.argtypes = [wintypes.HICON]
                            u32.DestroyIcon.restype = wintypes.BOOL
                            if old_sm and old_sm != new_sm:
                                u32.DestroyIcon(old_sm)
                            # logo (self._win_hicon_logo) se neuvolňuje – používá se po celou dobu běhu
                            # Stavový odznak: v klidu žádný, jinak stejný symbol jako v trayi (počet úloh, „!“, „↓“, „I“)
                            if not hasattr(self, "_taskbar_overlay"):
                                self._taskbar_overlay = _TaskbarOverlay()
                            if _sym == "HBW":
                                self._taskbar_overlay.set(hwnd_parent or hwnd_self, None)
                            else:
                                bgra_ov, _ = render_tray_status_icon(_bg, _brd, _sym, 32)
                                self._taskbar_overlay.set(hwnd_parent or hwnd_self, self.tray_icon._create_win32_hicon(bgra_ov, 32), _tip)
                    except Exception:
                        pass
                _set_win_ico(png_b64)   # už jsme v hlavním vlákně (viz začátek funkce)

    def set_ui_language(self, lang_code: str):
        if not lang_code:
            return
        wc.set_worker_lang(lang_code)
        self.config["ui_lang"] = lang_code
        self.config["lang"] = lang_code
        self.pending_lang_override = lang_code
        self.save_tray_prefs()
        self.refresh_ui_language()
        self.log(wc.T('w_interface_language_switched_englis'))

        def _push_lang(lg):
            try:
                srv = self.config.get("server_url", "").rstrip("/")
                r = api_request("POST", f"{srv}/api/v2/cluster/action", json={"action": "update_settings", "settings": {"ui_lang": lg}}, timeout=5)
                if r.status_code == 200 and self.pending_lang_override == lg:
                    self.pending_lang_override = None
            except Exception:
                pass

        threading.Thread(target=_push_lang, args=(lang_code,), daemon=True).start()

    def sync_worker_lang(self, lang_code: str):
        if not lang_code:
            return
        if self.pending_lang_override and lang_code != self.pending_lang_override:
            return
        if self.pending_lang_override == lang_code:
            self.pending_lang_override = None
        if wc.get_worker_lang() != lang_code:
            wc.set_worker_lang(lang_code)
            self.config["ui_lang"] = lang_code
            self.config["lang"] = lang_code
            self.save_tray_prefs()
            self.refresh_ui_language()

    def toggle_ui_language(self):
        next_lang = "cs" if wc.get_worker_lang() == "en" else "en"
        self.set_ui_language(next_lang)

    def _get_autostart_command_str(self, extra_arg: str = "") -> str:
        if os.path.isfile(LOCAL_LAUNCHER_EXE):
            base = f'"{LOCAL_LAUNCHER_EXE}"'
        else:
            py_exec = sys.executable
            cfg_py = str(self.config.get("python_path") or "").strip() if hasattr(self, "config") and isinstance(self.config, dict) else ""
            if cfg_py and "windowsapps" not in cfg_py.lower() and os.path.isfile(cfg_py):
                cand_pyw = os.path.join(os.path.dirname(cfg_py), "pythonw.exe")
                py_exec = cand_pyw if os.path.isfile(cand_pyw) else cfg_py
            base = f'"{py_exec}" "{os.path.abspath(__file__)}"'
        return f"{base} {extra_arg}".strip()

    def get_autostart_mode(self) -> str:
        m = str(self.config.get("autostart_mode") or "").strip().lower()
        if m in ("off", "after_login", "before_login"):
            return _safe_autostart_mode(m)
        if self.config.get("run_before_login"):
            return "after_login"
        if self.config.get("run_on_startup"):
            return "after_login"
        return "off"

    def _retire_before_login_mode(self):
        """Jednorázově (2.12.3): „před přihlášením“ -> „po přihlášení“ a smazat naplánovanou úlohu S4U, která v systému
        způsobuje mazání uložených hesel. Mimo přihlášenou plochu (Session 0) se úloha smazat nedá (UAC) – to udělá
        okno po přihlášení; do té doby ukazuje upozornění s tlačítkem „Odstranit úlohu“."""
        self.config["autostart_mode"] = "after_login"
        self.config["run_on_startup"] = True
        self.config["run_before_login"] = False
        self._autostart_mode_val = "after_login"
        try:
            self.save_tray_prefs()
        except Exception:
            pass
        try:
            self.log(wc.T("w_autostart_before_login_retired"))
        except Exception:
            pass
        on_desktop = (not self.is_bg_boot) and _get_windows_session_id() != 0
        threading.Thread(target=self.apply_autostart_mode_in_os, args=("after_login", True, on_desktop, False), daemon=True).start()

    def apply_autostart_mode_in_os(self, mode: str, log_change: bool = True, allow_uac: bool = False, force_task: bool = False):
        with self._autostart_op_lock:
            try:
                key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run", 0, winreg.KEY_SET_VALUE)
                if mode == "after_login":
                    winreg.SetValueEx(key, "HBClusterWorker", 0, winreg.REG_SZ, self._get_autostart_command_str("--autostart-login"))
                elif mode == "before_login":
                    winreg.SetValueEx(key, "HBClusterWorker", 0, winreg.REG_SZ, self._get_autostart_command_str("--desktop-takeover"))
                else:
                    my_root = wc.win_install_root(APP_ROOT_PATH) if wc else ""
                    run_ours = (not wc or not my_root) or wc.win_ref_is_ours_or_stale(_read_run_key_command(), my_root)
                    if run_ours:
                        try:
                            winreg.DeleteValue(key, "HBClusterWorker")
                        except FileNotFoundError:
                            pass
                winreg.CloseKey(key)
            except Exception as e:
                if log_change:
                    self.log(wc.T("w_autostart_reg_warn", str(e)))

            py_cfg = str(self.config.get("python_path") or "").strip()
            try:
                cur_task = inspect_autostart_task(base_dir=APP_ROOT_PATH, py_exe=py_cfg)
                if mode == "before_login":
                    if cur_task == "ok" and not force_task:
                        self._autostart_status = ""
                        self._autostart_last_error = ""
                        self._autostart_task_state = "ok"
                        if log_change:
                            self.log(wc.T("w_autostart_before_login_active"))
                    elif not allow_uac and not _is_windows_process_elevated():
                        # Tichá kontrola při startu: UAC neotvíráme, jen ukážeme upozornění + tlačítko opravy
                        self._autostart_task_state = cur_task
                        self._autostart_status = ""
                        self._autostart_last_error = ""
                    else:
                        if getattr(self, "_can_elevate", None) is None:
                            self._can_elevate = windows_user_can_elevate()
                        if not _is_windows_process_elevated() and not self._can_elevate:
                            self._autostart_status = "no_admin"
                            self._autostart_last_error = ""
                            self._autostart_task_state = cur_task
                            if log_change:
                                self.log(wc.T("wrk_cap_before_login_no_admin"))
                        else:
                            def _mark_uac():
                                self._autostart_status = "uac_pending"
                                self._autostart_last_error = ""
                                self._caps_cache = None
                                self.run_in_main_thread(self.update_autostart_status_ui)

                            st, det = _create_before_login_task(
                                APP_ROOT_PATH, py_exe=py_cfg, allow_uac=allow_uac, on_uac_start=_mark_uac
                            )
                            new_task = inspect_autostart_task(base_dir=APP_ROOT_PATH, py_exe=py_cfg)
                            self._autostart_task_state = new_task
                            if st == "ok":
                                self._autostart_status = "" if new_task in ("ok", "unknown") else "failed"
                                self._autostart_last_error = "" if self._autostart_status == "" else f"task state={new_task}"
                                if log_change:
                                    self.log(wc.T("w_autostart_before_login_active"))
                            elif st == "uac_cancelled":
                                self._autostart_status = "uac_cancelled"
                                self._autostart_last_error = ""
                                if log_change:
                                    self.log(wc.T("w_autostart_uac_cancelled_log"))
                            elif st == "uac_no_desktop":
                                self._autostart_status = "uac_no_desktop"
                                self._autostart_last_error = ""
                                if log_change:
                                    self.log(wc.T("w_autostart_uac_no_desktop_log"))
                            elif st == "no_admin":
                                self._autostart_status = "no_admin"
                                self._autostart_last_error = ""
                            else:
                                self._autostart_status = "failed"
                                self._autostart_last_error = str(det or "schtasks failed")[:300]
                                if log_change:
                                    self.log(wc.T("w_autostart_task_warn", self._autostart_last_error))
                else:
                    if cur_task == "none":
                        self._autostart_status = ""
                        self._autostart_last_error = ""
                        self._autostart_task_state = "none"
                        if log_change:
                            self.log(wc.T("w_autostart_after_login_active" if mode == "after_login" else "w_autostart_off"))
                    elif not allow_uac and not _is_windows_process_elevated():
                        self._autostart_task_state = cur_task
                        self._autostart_status = ""
                        self._autostart_last_error = ""
                    else:
                        my_root = wc.win_install_root(APP_ROOT_PATH) if wc else ""
                        task_cmd = _read_autostart_task_command()
                        task_ours = (wc.win_ref_is_ours_or_stale(task_cmd, my_root) if (task_cmd and wc and my_root) else (not _find_other_install_root(APP_ROOT_PATH)))
                        if not task_ours:
                            self._autostart_status = ""
                            self._autostart_last_error = ""
                            self._autostart_task_state = "none"
                            if log_change:
                                self.log(wc.T("w_autostart_after_login_active" if mode == "after_login" else "w_autostart_off"))
                        else:
                            def _mark_uac_del():
                                self._autostart_status = "uac_pending"
                                self._autostart_last_error = ""
                                self._caps_cache = None
                                self.run_in_main_thread(self.update_autostart_status_ui)

                            st, det = _delete_before_login_task(allow_uac=allow_uac, on_uac_start=_mark_uac_del)
                            new_task = inspect_autostart_task(base_dir=APP_ROOT_PATH, py_exe=py_cfg)
                            self._autostart_task_state = new_task
                            if st == "ok":
                                self._autostart_status = ""
                                self._autostart_last_error = ""
                                if log_change:
                                    self.log(wc.T("w_autostart_after_login_active" if mode == "after_login" else "w_autostart_off"))
                            elif st == "uac_cancelled":
                                self._autostart_status = "uac_cancelled"
                                self._autostart_last_error = ""
                                if log_change:
                                    self.log(wc.T("w_autostart_uac_cancelled_log"))
                            elif st == "uac_no_desktop":
                                self._autostart_status = "uac_no_desktop"
                                self._autostart_last_error = ""
                                if log_change:
                                    self.log(wc.T("w_autostart_uac_no_desktop_log"))
                            else:
                                self._autostart_status = "failed"
                                self._autostart_last_error = str(det or "schtasks failed")[:300]
                                if log_change:
                                    self.log(wc.T("w_autostart_task_warn", self._autostart_last_error))
            except Exception as e:
                self._autostart_status = "failed"
                self._autostart_last_error = str(e)[:300]
                if log_change:
                    self.log(wc.T("w_autostart_task_warn", str(e)))
            if isinstance(getattr(self, "_priv_test", None), dict):
                self._priv_test["task"] = self._autostart_task_state
            self._caps_cache = None
            self.run_in_main_thread(self.update_autostart_status_ui)

    def get_windows_settings_state(self) -> dict:
        return {
            "autostart_mode": self.get_autostart_mode(),
            "smb_server": str(self.config.get("smb_server") or _extract_unc_host_from_paths(self.get_cfg_share_dir("inputs_dir"), self.get_cfg_share_dir("outputs_dir")) or "").strip(),
            "smb_user": str(self.config.get("smb_user") or self.config.get("smb_username") or "").strip(),
            "smb_pass": str(self.config.get("smb_pass") or self.config.get("smb_password") or ""),
            "desktop_shortcut": bool(self.config.get("desktop_shortcut", True)),
            "start_menu_shortcut": bool(self.config.get("start_menu_shortcut", True)),
            "tray_minimize": bool(self.config.get("start_in_tray", self.config.get("tray_minimize", False))),
            "sleep_prevention_mode": str(getattr(self, "sleep_prevention_mode", "encoding") or "encoding"),
            "skip_tray_prompt": bool(self.config.get("skip_tray_prompt", False)),
            "wake_check": bool(getattr(self, "wake_check", True)),
            "caps": self.get_platform_caps(),
            "ack_ts": int(getattr(self, "last_windows_settings_ack_ts", 0) or 0),
        }

    def get_platform_caps(self) -> dict:
        """Co tento počítač umí – Manager podle toho šedne volby a vysvětlí proč (obnovuje se po 60 s)."""
        now_t = time.time()
        cache = getattr(self, "_caps_cache", None)
        if cache and now_t - cache[0] < 60:
            caps = dict(cache[1])
        else:
            caps = read_power_capabilities()
            caps["wake_timers"] = read_wake_timers_setting()
            caps["wake_lan"] = read_wake_lan_setting()
            if getattr(self, "_can_elevate", None) is None:
                self._can_elevate = windows_user_can_elevate()
            caps["can_elevate"] = bool(self._can_elevate)
            try:
                caps["is_elevated"] = bool(ctypes.windll.shell32.IsUserAnAdmin())
            except Exception:
                caps["is_elevated"] = False
            self._caps_cache = (now_t, dict(caps))
        caps["on_ac"] = is_on_ac_power()
        caps["autostart_status"] = str(getattr(self, "_autostart_status", "") or "")[:40]
        caps["autostart_task"] = str(getattr(self, "_autostart_task_state", "") or (self._priv_test.get("task") if isinstance(getattr(self, "_priv_test", None), dict) else "") or "unknown")
        caps["autostart_error"] = str(getattr(self, "_autostart_last_error", "") or "")[:300]
        if isinstance(getattr(self, "_priv_test", None), dict):
            caps["priv"] = dict(self._priv_test)      # W3: výsledek kontroly práv při startu
        return caps

    def apply_remote_windows_settings(self, pend: dict):
        if not isinstance(pend, dict):
            return
        req_ts = int(pend.get("req_ts") or pend.get("updated_at") or int(time.time()))
        if req_ts <= int(getattr(self, "_last_applied_win_settings_ts", 0) or 0):
            return
        self._last_applied_win_settings_ts = req_ts
        self.last_windows_settings_ack_ts = req_ts

        prev_mode = self.get_autostart_mode()
        mode = _safe_autostart_mode(pend.get("autostart_mode") or prev_mode or "off")
        force_repair = bool(pend.get("force_task_repair"))
        desk_lnk = bool(pend.get("desktop_shortcut", self.config.get("desktop_shortcut", True)))
        smenu_lnk = bool(pend.get("start_menu_shortcut", self.config.get("start_menu_shortcut", True)))
        tray_min = bool(pend.get("tray_minimize", self.config.get("start_in_tray", False)))
        sleep_m = str(pend.get("sleep_prevention_mode") or getattr(self, "sleep_prevention_mode", "encoding") or "encoding").strip().lower()
        if sleep_m not in ("encoding", "always", "off"):
            sleep_m = "encoding"
        skip_prompt = bool(pend.get("skip_tray_prompt", self.config.get("skip_tray_prompt", False)))
        wake_chk = bool(pend.get("wake_check", getattr(self, "wake_check", True)))

        self._autostart_mode_val = mode
        self._start_tray_val = tray_min
        self._skip_prompt_val = skip_prompt
        self.config["autostart_mode"] = mode
        self.config["run_on_startup"] = (mode == "after_login")
        self.config["run_before_login"] = (mode == "before_login")
        self.config["desktop_shortcut"] = desk_lnk
        self.config["start_menu_shortcut"] = smenu_lnk
        self.config["tray_minimize"] = tray_min
        self.config["start_in_tray"] = tray_min
        self.config["sleep_prevention_mode"] = sleep_m
        self.config["skip_tray_prompt"] = skip_prompt
        self.config["wake_check"] = wake_chk
        self.sleep_prevention_mode = sleep_m
        self.wake_check = wake_chk
        if pend.get("smb_server") is not None:
            self.config["smb_server"] = str(pend.get("smb_server") or "").strip()
        if pend.get("smb_user") is not None:
            u_val = str(pend.get("smb_user") or "").strip()
            if u_val:
                self.config["smb_user"] = u_val
                self.config["smb_username"] = u_val
        if pend.get("smb_pass") is not None:
            p_val = str(pend.get("smb_pass") or "")
            if p_val:
                self.config["smb_pass"] = p_val
                self.config["smb_password"] = p_val

        self._atomic_save_config()

        def _sync_local_ui():
            if not self.root.winfo_exists():
                return
            if hasattr(self, "autostart_mode_var"):
                self.autostart_mode_var.set(mode)
            if hasattr(self, "start_tray_var"):
                self.start_tray_var.set(tray_min)
            if hasattr(self, "desk_sc_var"):
                self.desk_sc_var.set(desk_lnk)
            if hasattr(self, "smenu_sc_var"):
                self.smenu_sc_var.set(smenu_lnk)
            if hasattr(self, "sleep_mode_var"):
                self.sleep_mode_var.set(sleep_m)
            if hasattr(self, "skip_prompt_var"):
                self.skip_prompt_var.set(skip_prompt)
            if hasattr(self, "wake_check_var"):
                self.wake_check_var.set(wake_chk)
            try:
                self.update_sleep_prevention_state()
            except Exception:
                pass
            self.update_autostart_status_ui()

        self.run_in_main_thread(_sync_local_ui)
        self.log(f"[WINDOWS-SETTINGS] Applied remote startup configuration from Manager (mode={mode}, repair={force_repair}, desktop={desk_lnk}, start_menu={smenu_lnk}, tray={tray_min}, sleep={sleep_m}, wake_check={wake_chk}, no_close_prompt={skip_prompt}).")

        allow_uac_remote = bool(force_repair or (mode != prev_mode))

        def _apply_os_bg():
            self.apply_autostart_mode_in_os(mode, log_change=True, allow_uac=allow_uac_remote, force_task=force_repair)
            _create_or_remove_windows_shortcuts(APP_ROOT_PATH, desk_lnk, smenu_lnk)
            self.ensure_smb_shares_connected()

        threading.Thread(target=_apply_os_bg, daemon=True).start()

    def _atomic_save_config(self):
        """Atomický a thread-safe zápis config.json (.tmp + fsync + os.replace)."""
        with self._config_file_lock:
            tmp_cfg = CONFIG_FILE + ".tmp"
            try:
                snap = dict(self.config)
                with open(tmp_cfg, "w", encoding="utf-8") as wf:
                    json.dump(snap, wf, indent=4)
                    wf.flush()
                    os.fsync(wf.fileno())
                os.replace(tmp_cfg, CONFIG_FILE)
            except Exception:
                try:
                    if os.path.isfile(tmp_cfg):
                        os.remove(tmp_cfg)
                except OSError:
                    pass

    def on_tray_checkbox_changed(self):
        """Voláno z hlavního Tk vlákna při přepnutí checkboxů tray/skip_prompt."""
        if hasattr(self, "start_tray_var"):
            self._start_tray_val = bool(self.start_tray_var.get())
        if hasattr(self, "skip_prompt_var"):
            self._skip_prompt_val = bool(self.skip_prompt_var.get())
        self.save_tray_prefs()

    def _on_root_state_event(self, _event=None):
        """Aktualizuje cache stavu okna výhradně z hlavního Tk vlákna; znovu ukázané okno se hned překreslí."""
        if _event is not None and _event.widget is not self.root:
            return                                       # <Configure> dostává i každý prvek uvnitř okna
        try:
            st = str(self.root.state() or "").lower()
            if st:
                self._cached_win_state = st
            if _event is None or self.win is None:
                return
            if _event.type == tk.EventType.Unmap:
                if not self._win_hidden:
                    self._hidden_at = time.monotonic()
                self._win_hidden = True
            elif _event.type == tk.EventType.Map and st != "iconic":
                hidden, self._win_hidden = self._win_hidden, False
                if hidden and not self._painting:
                    self._show_painted()
                else:                                    # zvětšení a zmenšení okna hlásí Tk taky jako <Map>
                    self.win.refresh()
                    self.win.draw_load()
        except Exception:
            pass

    REBUILD_HIDDEN_S = 900                               # po čtvrthodině skryté okno se při otevření postaví znovu

    def _show_painted(self, show=None):
        """Ukáže okno, až když je celé vykreslené (2.16.0-dev.22). Windows otevřou okno hned, ale každý prvek se do něj kreslí
        zvlášť a naposledy – po otevření z lišty u hodin nebo z hlavního panelu tak 0,1–0,3 s svítila jen černá plocha.
        show = čím okno otevřít (z lišty u hodin); bez něj už ho otevřely samy Windows (hlavní panel, start programu)."""
        self._painting, t0 = True, time.perf_counter()
        c0, hid = own_process_counters(), time.monotonic() - self._hidden_at
        front = show is None and window_in_front(self.root)
        window_cloak(self.root, True)
        t1 = t2 = tb = t0
        try:
            if hid >= self.REBUILD_HIDDEN_S and self.win._dlg is None:
                # Po hodině v liště se staré prvky kreslily 1–3 s, a přitom procesor pracoval 0,1 s a paměť programu zůstala
                # v RAM (měření 17.–28. 12. 2026) – čekalo se na obrázky prvků, které Windows mezitím odložily.
                # Nové prvky jsou v paměti celé, okno se s nimi otevře jako po startu programu (2.19.0-dev.2, bod 8.47).
                self.win.rebuild()
                tb = t1 = t2 = time.perf_counter()
            if show is not None:
                show()
            apply_windows_titlebar(self.root)
            t1 = time.perf_counter()
            self.win.refresh()
            self.win.draw_load()
            t2 = time.perf_counter()
            window_paint_now(self.root)
        finally:
            self._painting = False
            window_cloak(self.root, False)
        if front and not window_in_front(self.root):
            self.root.focus_force()                      # kdyby Windows skryté okno mezitím přeskočily, klávesnice zůstane v něm
        end = time.perf_counter()
        ms = (end - t0) * 1000
        if ms > self._paint_ms or ms >= 1000:          # nejpomalejší otevření od startu a každé pomalé, ať se log neplní
            self._paint_ms = max(self._paint_ms, ms)
            parts = [round(ms)] + [round(x * 1000) for x in (t1 - tb, t2 - t1, end - t2)]
            c1 = own_process_counters()
            if c0 and c1:                                # skryté (min), výpadky stránek, paměť předtím (MB), procesor (ms)
                write_file_log(wc.T("w_ui_painted_mem", *parts, max(0, round(hid / 60)), c1[0] - c0[0],
                                    round(c0[1] / 1048576), round((c1[2] - c0[2]) * 1000), round((tb - t0) * 1000)))
            else:
                write_file_log(wc.T("w_ui_painted", *parts))

    def hide_to_tray(self):
        try:
            self._win_zoomed = str(self.root.state()) == "zoomed"
        except Exception:
            self._win_zoomed = False
        self.is_in_tray = True
        self._cached_win_state = "withdrawn"
        self.root.withdraw()

    def restore_from_tray(self):
        self.is_in_tray = False
        self._cached_win_state = "normal"

        def _open():
            self.root.deiconify()
            try:
                self.root.state("zoomed" if self._win_zoomed else "normal")
            except Exception:
                pass
            self.root.lift()
        if str(self.root.state()) in ("normal", "zoomed") and self.root.winfo_viewable():
            self.root.lift()                             # okno je otevřené, jen za jinými – velikost nechat, jak je
        else:
            self._show_painted(_open)
        self.root.focus_force()
        # Windows 11 drží po skrytí do traye starou velkou ikonu v mezipaměti hlavního panelu → znovu nastavit
        # hned a ještě jednou po chvíli (až Explorer tlačítko okna znovu vytvoří).
        self.root.after(1, lambda: self.refresh_tray_and_window_icon(force=True))
        self.root.after(400, lambda: self.refresh_tray_and_window_icon(force=True))

    def get_current_window_state_for_ota(self) -> str:
        # Thread-safe: nevolá self.root.state() z worker_loop vlákna.
        st = str(getattr(self, "_cached_win_state", "normal") or "").lower()
        if getattr(self, "is_in_tray", False) or st == "withdrawn":
            return "tray"
        if st == "iconic":
            return "minimized"
        return "normal"

    def _remove_own_ipc_state_file(self):
        """Odstraní .worker_instance.json jen pokud patří tomuto procesu (ochrana před smazáním souboru nové instance)."""
        try:
            if not os.path.isfile(IPC_STATE_FILE):
                return
            with open(IPC_STATE_FILE, "r", encoding="utf-8") as rf:
                st = json.load(rf) or {}
            if int(st.get("pid") or 0) == os.getpid():
                os.remove(IPC_STATE_FILE)
        except Exception:
            pass

    def write_ipc_instance_state(self):
        try:
            payload = {
                "pid": os.getpid(),
                "session_id": 0 if self.is_bg_boot else get_current_windows_session_id(),
                "bg_boot": bool(self.is_bg_boot),
                "ts": time.time(),
            }
            tmp_ipc = IPC_STATE_FILE + ".tmp"
            with open(tmp_ipc, "w", encoding="utf-8") as wf:
                json.dump(payload, wf)
            os.replace(tmp_ipc, IPC_STATE_FILE)
        except Exception:
            pass

    def ipc_control_loop(self):
        while self.is_running:
            time.sleep(0.5)
            try:
                if os.path.isfile(IPC_CMD_FILE):
                    cmd_data = {}
                    try:
                        with open(IPC_CMD_FILE, "r", encoding="utf-8") as rf:
                            cmd_data = json.load(rf) or {}
                    except Exception:
                        cmd_data = {}
                    cmd_type = str(cmd_data.get("cmd") or "").upper()
                    cmd_age = time.time() - float(cmd_data.get("ts") or 0.0)
                    # Příkaz konzumuje jen ta instance, pro kterou je určený (DESKTOP_TAKEOVER jen Session 0, SHOW_WINDOW jen GUI).
                    handled = False
                    if cmd_type == "SHOW_WINDOW" and not self.is_bg_boot:
                        handled = True
                        self.run_in_main_thread(self.restore_from_tray)
                    elif cmd_type == "DESKTOP_TAKEOVER" and self.is_bg_boot:
                        handled = True
                        if not self.handover_requested:
                            self.handover_requested = True
                            self.accept_jobs = False
                            self.log("[AUTOSTART] User logged into desktop — handing over background Session 0 worker to System Tray GUI...")
                    elif cmd_age > 60.0 or not cmd_type:
                        handled = True
                    if handled:
                        try:
                            os.remove(IPC_CMD_FILE)
                        except Exception:
                            pass
                if self.is_bg_boot and self.handover_requested:
                    with self.jobs_lock:
                        act_cnt = len(self.active_jobs)
                    with self.held_lock:
                        up_id = self.uploading_held_job_id
                    if act_cnt == 0 and up_id is None and not self.update_in_progress:      # rozdělaná aktualizace napřed doběhne
                        self._remove_own_ipc_state_file()
                        if hasattr(self, "tray_icon"):
                            self.tray_icon.remove()
                        self.is_running = False
                        os._exit(0)
            except Exception:
                pass

    def get_cfg_share_dir(self, key: str) -> str:
        """Cesta přesně podle nastavení (zobrazuje se v okně a ukládá do config.json)."""
        return wc.normalize_win_share_path(self.config.get(key)).rstrip("\\/")

    def _apply_smb_alias(self, p: str) -> str:
        """Pokud se worker kvůli síťovým diskům uživatele připojil k NASu pod jiným názvem, použije ho i pro soubory."""
        amap = getattr(self, "_smb_alias", None)
        if not p or not amap:
            return p
        host, share = _unc_host_share(p)
        if not host:
            return p
        root = f"\\\\{host}\\{share}"
        alias = amap.get(root.lower())
        return (alias + p[len(root):]) if alias else p

    def get_inputs_dir(self) -> str:
        return self._apply_smb_alias(self.get_cfg_share_dir("inputs_dir"))

    def get_outputs_dir(self) -> str:
        return self._apply_smb_alias(self.get_cfg_share_dir("outputs_dir"))

    def _probe_manager_reachable(self, url_str: str, timeout: float = 1.5) -> bool:
        u = wc.sanitize_manager_url(url_str)
        if not u:
            return False
        try:
            r = api_request("GET", f"{u}/api/update/version", timeout=timeout)
            return r.status_code == 200
        except Exception:
            return False

    def _use_manager_url(self, new: str, msg: str):
        """Nová adresa Manageru, kterou worker zjistil sám: uloží ji a ukáže v poli Připojení (rozepsanou změnu nepřepíše)."""
        old = str(self.config.get("server_url") or "").rstrip("/")
        self.config["server_url"] = self.config["manager_url"] = new
        wc.note_manager_url_change(old, new)
        self._url_in_use = new
        self._atomic_save_config()
        self.log(msg)

        def _ui():
            if wc.sanitize_manager_url(self.url_var.get()) == old:
                self.url_var.set(new)
            self._win_refresh()
        if getattr(self, "url_var", None) is not None:
            self.run_in_main_thread(_ui)

    def _note_manager_url(self):
        """Manager na téhle adrese odpověděl – zapamatovat si ji (viz _look_for_manager)."""
        cur = str(self.config.get("server_url") or "").rstrip("/")
        known = self.config.get("known_manager_urls") or []
        if cur and cur not in known[:1]:
            self.config["known_manager_urls"] = wc.remember_manager_url(known, cur)
            self._atomic_save_config()

    def _manager_moved(self, old: str, new: str):
        """Proxy před Managerem tuhle adresu přesměrovává jinam (wc.http_request novou ověřil) – příště rovnou tam."""
        cur = str(self.config.get("server_url") or "").rstrip("/")
        if wc.url_base(cur) == old:
            self._use_manager_url(new, wc.T('w_mgr_moved', cur, new))

    def _check_manager_url(self):
        """Po uložení: když na zadané adrese Manager neodpovídá, zkusí totéž jméno za reverse proxy (https bez portu 8383)
        nebo naopak přímo port 8383 a použije adresu, která funguje."""
        cur = str(self.config.get("server_url") or "").rstrip("/")
        real, msg = wc.probe_manager_url(cur), 'w_mgr_moved'
        if not real:
            real, msg = next((r for r in map(wc.probe_manager_url, wc.manager_url_variants(cur)) if r), ""), 'w_mgr_url_other'
        if real and real != cur and str(self.config.get("server_url") or "").rstrip("/") == cur:
            self._use_manager_url(real, wc.T(msg, cur, real))

    def _look_for_manager(self):
        """Manager neodpovídá: nejvýš jednou za minutu ho zkusí najít v síti (UDP, chráněno manager_binding.json), a když
        tam není (notebook jinde než doma), pod stejným jménem za reverse proxy a na adresách, přes které už odpovídal."""
        if self._url_check or wc.MGR_UPDATE.active() or time.time() - self._last_udp_discovery_ts <= 60.0:
            return                       # Manager se jen aktualizuje – za chvíli je zpátky na téže adrese
        self._last_udp_discovery_ts = time.time()
        try:
            cur = str(self.config.get("server_url") or "").rstrip("/")
            disc_url, disc_resp = wc.discover_manager_udp(port=UDP_DISCOVERY_PORT, timeout=2.5, prefer_bound=True, known=[cur])
            bound_id = wc.bound_manager_id()
            resp_mid = str((disc_resp or {}).get("manager_id") or "").strip()
            new = wc.probe_manager_url(disc_url) if disc_url and (not bound_id or not resp_mid or resp_mid == bound_id) else ""
            new = new or ("" if wc.other_manager_answers() else wc.find_manager_url(cur, self.config.get("known_manager_urls")))
            if new and new != cur and str(self.config.get("server_url") or "").rstrip("/") == cur:
                self._use_manager_url(new, wc.T('w_mgr_url_other', cur, new))
        except Exception:
            pass

    def auto_sync_zero_config_from_manager(self):
        srv = wc.sanitize_manager_url(self.config.get("server_url") or self.config.get("manager_url") or "")
        is_local_default = (not srv or "localhost" in srv.lower() or "127.0.0.1" in srv.lower())
        if is_local_default:
            if srv and self._probe_manager_reachable(srv, timeout=1.2):
                self.needs_manager_url_setup = False
            else:
                disc = _bootstrap_udp_discover(timeout=3.0)
                if disc:
                    srv = disc.rstrip("/")
                    self.config["server_url"] = srv
                    self.needs_manager_url_setup = False
                else:
                    srv = ""
                    self.config["server_url"] = ""
                    self.needs_manager_url_setup = True
        else:
            if self._probe_manager_reachable(srv, timeout=2.0):
                self.needs_manager_url_setup = False
            else:
                disc_url, disc_resp = wc.discover_manager_udp(port=UDP_DISCOVERY_PORT, timeout=3.0, prefer_bound=True)
                bound_id = wc.bound_manager_id()
                resp_mid = str((disc_resp or {}).get("manager_id") or "").strip()
                can_adopt = bool(disc_url) and (not bound_id or (resp_mid == bound_id) or (not resp_mid and self._probe_manager_reachable(disc_url, timeout=2.0)))
                if can_adopt:
                    srv = disc_url.rstrip("/")
                    self.config["server_url"] = srv
                    self.needs_manager_url_setup = False
                else:
                    self.needs_manager_url_setup = not bool(bound_id)
        if not srv:
            return
        if not self.config.get("inputs_dir") or not self.config.get("outputs_dir") or not self.config.get("smb_username"):
            try:
                wn = self.config.get("worker_name") or socket.gethostname()
                r = api_request("GET", f"{srv}/api/workers/{wn}/config", timeout=5)
                if r.status_code == 200:
                    cd = r.json() or {}
                    self.apply_telemetry_prefs_from_server(cd)
                    changed = self._adopt_manager_folders(cd)
                    if cd.get("smb_username") is not None and not (self.config.get("smb_user") or self.config.get("smb_username")):
                        su = str(cd.get("smb_username") or "").strip()
                        self.config["smb_username"] = su
                        self.config["smb_user"] = su
                        changed = True
                    if cd.get("smb_password") is not None and not (self.config.get("smb_pass") or self.config.get("smb_password")):
                        spw = str(cd.get("smb_password") or "")
                        self.config["smb_password"] = spw
                        self.config["smb_pass"] = spw
                        changed = True
                    if cd.get("ui_lang") in ("en", "cs"):
                        self.config["ui_lang"] = cd["ui_lang"]
                        changed = True
                    if changed:
                        self._atomic_save_config()
            except Exception:
                pass
        self.ensure_smb_shares_connected(log_events=False)

    def _smb_alt_hosts_cached(self, host: str) -> list:
        now = time.time()
        ent = self._smb_alt_cache.get(host.lower())
        if ent and now - ent[0] < 600:
            return ent[1]
        alts = _smb_alternate_hosts(host)
        self._smb_alt_cache[host.lower()] = (now, alts)
        return alts

    def _smb_log_once(self, key: str, msg: str, log_events: bool):
        if log_events and key not in self._smb_alias_logged:
            self._smb_alias_logged.add(key)
            try:
                self.log(msg)
            except Exception:
                pass

    def ensure_smb_shares_connected(self, log_events: bool = True):
        smb_u = str(self.config.get("smb_user") or self.config.get("smb_username") or "").strip()
        smb_p = str(self.config.get("smb_pass") or self.config.get("smb_password") or "")
        if not smb_u or not smb_p:
            return
        roots = {}
        for raw_p in (self.get_cfg_share_dir("inputs_dir"), self.get_cfg_share_dir("outputs_dir")):
            host, share = _unc_host_share(raw_p)
            if host:
                roots[f"\\\\{host}\\{share}".lower()] = (f"\\\\{host}\\{share}", host, share)
        if not roots:
            self._smb_alias.clear()
            return
        with self._smb_connect_lock:
            for key, (share_root, host, share) in sorted(roots.items()):
                # už připojeno pod náhradním názvem → hotovo
                alias = self._smb_alias.get(key)
                if alias and os.path.isdir(alias):
                    continue
                self._smb_alias.pop(key, None)
                # složka je už dostupná (např. přes síťový disk uživatele na stejný NAS) → nic nepřipojovat
                if os.path.isdir(share_root):
                    self._smb_last_err.pop(share_root, None)
                    continue
                # Síťové disky uživatele na stejný název serveru s jiným (nebo neznámým) účtem: kdyby se worker připojil
                # tímto názvem jako první, Windows by po přihlášení disky uživatele neobnovil (chyba 1219 / 85).
                # Proto rovnou zkusit jiný název téhož NASu a spojení uživatele nikdy neodpojovat.
                drives = _windows_mapped_drives()
                busy_hosts = {h.lower() for (_, h, u) in drives if _smb_user_short(u) != _smb_user_short(smb_u)}
                user_on_host = any(h.lower() == host.lower() for (_, h, _u) in drives)
                if host.lower() not in busy_hosts:
                    rc = _connect_unc_share_win32(share_root, smb_u, smb_p, allow_reset=not user_on_host)
                    if rc in (0, 85) or os.path.isdir(share_root):
                        prev_err = self._smb_last_err.pop(share_root, None)
                        if log_events and (prev_err is not None or self.is_bg_boot):
                            try:
                                self.log(wc.T("w_smb_connected", share_root))
                            except Exception:
                                pass
                        continue
                    if rc != 1219:
                        if log_events and self._smb_last_err.get(share_root) != rc:
                            self._smb_last_err[share_root] = rc
                            try:
                                self.log(wc.T("w_smb_connect_failed", share_root, rc))
                            except Exception:
                                pass
                        continue
                # Konflikt (čekaný podle síťových disků, nebo chyba 1219): připojit se k témuž NASu pod jiným názvem.
                used = None
                for alt in self._smb_alt_hosts_cached(host):
                    if alt.lower() in busy_hosts:
                        continue
                    alt_root = f"\\\\{alt}\\{share}"
                    if os.path.isdir(alt_root) or _connect_unc_share_win32(alt_root, smb_u, smb_p, allow_reset=False) in (0, 85) or os.path.isdir(alt_root):
                        used = alt_root
                        break
                if used:
                    self._smb_alias[key] = used
                    self._smb_last_err.pop(share_root, None)
                    self._smb_log_once("alias:" + key + ">" + used.lower(), wc.T("w_smb_alias_used", share_root, used), log_events)
                else:
                    self._smb_log_once("noalias:" + key, wc.T("w_smb_alias_none", share_root), log_events)

    def is_http_relay_active(self) -> bool:
        """HTTP relay ručně zapnutý v config.json (platí i se zadanými složkami)."""
        cfg = getattr(self, "config", {}) or {}
        return bool(cfg.get("http_relay_enabled") or cfg.get("use_http_relay") or cfg.get("relay_mode"))

    def shares_set(self) -> tuple:
        """(Inputs, Outputs) – má worker složku zadanou? Nezadaná jde sama přes Manager (2.16.0-dev.20)."""
        return bool(self.get_cfg_share_dir("inputs_dir")), bool(self.get_cfg_share_dir("outputs_dir"))

    def storage_ready(self) -> bool:
        """Může worker dostávat úlohy? Složky jsou ověřené, zastoupené Managerem (nezadané, nebo je worker delší dobu
        nevidí), nebo je ručně zapnutý relay. Nový worker nejdřív počká na výchozí složky z Manageru – bez nich by první
        úlohu zbytečně vzal přes Manager."""
        if self.is_storage_ok() or self.is_http_relay_active():
            return True
        hs = self.handshake_state or {}
        return bool(self._mgr_folders_seen and hs.get("verified") and wc.storage_ready(hs, *self.shares_set(), watch=self.shares))

    def _shares_checked(self) -> bool:
        """Proběhlo poslední ověření složek celé? (Výpadek spojení s Managerem o složkách nic neříká.)"""
        hs = self.handshake_state or {}
        return bool(hs.get("verified") and (hs.get("local") or not hs.get("error")))

    def outputs_direct(self) -> bool:
        """Může worker výsledek zapsat sám? Ne do složky, ve které Manager výsledky nevidí (jiná složka než jeho)."""
        d, hs = self.get_outputs_dir(), self.handshake_state or {}
        if not d or (self._shares_checked() and not hs.get("outputs_ok") and not (hs.get("local") or (False, False))[1]):
            return False
        return os.path.isdir(d)

    def share_diag(self) -> dict:
        """Složky pro Manager (karta workeru, Monitoring): vidí je worker přímo? sto_lost = zadané, které zastupuje Manager."""
        hs = self.handshake_state or {}
        if self._shares_checked():
            in_ok, out_ok = bool(hs.get("inputs_ok")), bool(hs.get("outputs_ok"))
        else:
            d_in, d_out = self.get_inputs_dir(), self.get_outputs_dir()
            in_ok, out_ok = bool(d_in and os.path.exists(d_in)), bool(d_out and os.path.exists(d_out))
        return {"inputs_ok": in_ok, "outputs_ok": out_ok, "nas_dl_ok": in_ok, "nas_out_ok": out_ok, "sto_lost": self.shares.sides()}

    def note_share_switch(self):
        """Přechod na přenos přes Manager a zpět: řádek do logu, okno a hned i karta workeru na Manageru."""
        sw = self.shares.switched()
        if sw is None:
            return
        self.log(wc.share_switch_text(sw, self.get_cfg_share_dir("inputs_dir"), self.get_cfg_share_dir("outputs_dir")))
        if self.cached_diag:
            self.cached_diag.update(self.share_diag())
        self._win_refresh()
        self.refresh_tray_and_window_icon()

    def recheck_shares(self):
        """Těsně před úlohou a před uložením filmu: nezmizela složka? A vidí už worker tu, kterou zatím zastupuje Manager?"""
        if self.shares.recheck_due() or wc.shares_gone(self.handshake_state, self.get_inputs_dir(), self.get_outputs_dir()):
            self.perform_storage_handshake(force_log=False)
        self.note_share_switch()

    def _folders_from_manager(self):
        """Složky doplněné z Manageru ukáže v polích Připojení (rozepsanou změnu nepřepíše)."""
        for var, k in ((self.in_var, "inputs_dir"), (self.out_var, "outputs_dir")):
            if not str(var.get() or "").strip():
                var.set(self.get_cfg_share_dir(k))

    def folders_from_manager_clicked(self):
        """Do polí Připojení doplní složky nastavené v Manageru (i ty, které uživatel dřív smazal) – uloží je až Uložit a ověřit.
        Přihlášení k NASu si worker z Manageru bere průběžně sám."""
        url = wc.sanitize_manager_url(self.config.get("server_url") or "")

        def _run():
            d = None
            try:
                r = api_request("GET", f"{url}/api/workers/{self.config.get('worker_name') or socket.gethostname()}/config", timeout=6)
                d = r.json() if r.status_code == 200 else None
            except Exception:
                d = None
            self.run_in_main_thread(lambda: _apply(d))

        def _apply(d):
            got = [(var, wc.sanitize_path((d or {}).get(k))) for var, k in ((self.in_var, "win_default_inputs_dir"), (self.out_var, "win_default_outputs_dir"))]
            ok = [(wc.T("wnd_understood"), "check", "pri", None)]
            if not isinstance(d, dict):
                self.win.dialog(wc.T("wnd_mgr_folders"), wc.T("wnd_mgr_folders_err", url or "?"), ok)
            elif not any(v for _var, v in got):
                self.win.dialog(wc.T("wnd_mgr_folders"), wc.T("wnd_mgr_folders_none"), ok, icon="folder", tone="info")
            elif all(str(var.get() or "").strip() == v for var, v in got if v):
                self.win.dialog(wc.T("wnd_mgr_folders"), wc.T("wnd_mgr_folders_same"), ok, icon="check", tone="info")
            else:
                for var, v in got:
                    if v:
                        var.set(v)

        threading.Thread(target=_run, daemon=True).start()

    def _adopt_manager_folders(self, d: dict) -> bool:
        """Nezadané složky doplní výchozími z Manageru – kromě těch, které uživatel schválně smazal. True = změna."""
        off, changed = self.config.get("folders_cleared") or [], False
        for k, src in (("inputs_dir", "win_default_inputs_dir"), ("outputs_dir", "win_default_outputs_dir")):
            v = wc.sanitize_path(d.get(src))
            if v and not self.config.get(k) and k not in off:
                self.config[k] = v
                changed = True
        self._mgr_folders_seen = True
        return changed

    def is_storage_ok(self) -> bool:
        hs = getattr(self, "handshake_state", {}) or {}
        if not hs.get("verified"):
            return False
        return bool(hs.get("inputs_ok") and hs.get("outputs_ok"))

    def perform_storage_handshake(self, force_log=False):
        if not self.handshake_lock.acquire(blocking=False):
            return
        try:
            self.ensure_smb_shares_connected()
            in_dir = self.get_inputs_dir()
            out_dir = self.get_outputs_dir()
            srv = self.config.get("server_url", "").rstrip("/")
            w_name = self.config.get("worker_name", "")
            if not srv or not w_name:
                return

            in_set, out_set = bool(in_dir), bool(out_dir)
            relay = self.is_http_relay_active()
            if not in_set and not out_set:                        # bez složek není co ověřovat, všechno jde přes Manager
                self.handshake_state = {"verified": True, "inputs_ok": False, "outputs_ok": False}
                self.shares.reset()
                self.set_connection_status(self.is_online_state)
                if self._mgr_folders_seen and (force_log or self.last_logged_handshake != "relay"):
                    self.last_logged_handshake = "relay"
                    self.log(wc.T('w_sto_all_relay'))
                return

            st_check = wc.check_worker_storage_accessible(in_dir, out_dir)
            local_in_ok = bool(st_check.get("inputs_ok"))
            local_out_ok = bool(st_check.get("outputs_ok"))
            bad = (in_set and not local_in_ok, out_set and not local_out_ok)
            bad_state = {"error": st_check.get("reason") or "Storage path inaccessible",
                         "local": bad} if any(bad) else {}        # zjistil to worker sám (složka není dostupná), ne Manager

            # Manager se ptá i tehdy, když tu není dostupná žádná složka – řekne, jestli ji vidí aspoň on (jinak ji nemá kdo
            # zastoupit), a bez spojení s ním se o složkách nic nesoudí (počítač nejspíš jen nemá síť)
            r_init = api_request("POST", f"{srv}/api/workers/handshake", json={"worker_name": w_name, "phase": "init"}, timeout=8)
            if r_init.status_code != 200:
                self.handshake_state = {"verified": True, "inputs_ok": False, "outputs_ok": False, "error": f"Manager handshake HTTP {r_init.status_code}"}
                self.set_connection_status(self.is_online_state)
                return
            idat = r_init.json()
            token = idat.get("token", "")
            m_out = idat.get("mgr_out_probe_filename", "")
            w_out = idat.get("wrk_out_probe_filename", "")

            saw_out = False
            if m_out and local_out_ok:
                # S11 (2.16.0-dev.16): až 12 s, když Outputs dosud fungovalo – Windows si obsah síťové složky pamatuje 10 s
                # (dřív ~1 s → „HTTP RELAY“); při relay krátce
                saw_out = wc.wait_probe_token(os.path.join(out_dir, m_out), token, wc.storage_probe_wait_s(self.handshake_state))

            if w_out and local_out_ok:
                try:
                    with open(os.path.join(out_dir, w_out), "w", encoding="utf-8") as f:
                        f.write(token)
                except Exception:
                    pass

            # jména + velikosti vzorku souborů (Manager do Inputs nic nepíše)
            saw_in = local_in_ok and wc.inputs_match_manager(in_dir, idat)

            r_ver = api_request(
                "POST", f"{srv}/api/workers/handshake",
                json={"worker_name": w_name, "phase": "verify", "token": token, "worker_saw_mgr_in": saw_in, "worker_saw_mgr_out": saw_out},
                timeout=8
            )
            try:
                wc.sweep_old_storage_probes(wc.sanitize_path(out_dir))   # úklid zapomenutých zkušebních souborů až po ověření (S11)
            except Exception:
                pass
            if r_ver.status_code == 200:
                vd = r_ver.json()
                in_ok = bool(vd.get("inputs_ok"))
                out_ok = bool(vd.get("outputs_ok"))
                free = wc.get_disk_free_gb(out_dir) if out_ok else 0
                self.handshake_state = {"verified": True, "inputs_ok": in_ok, "outputs_ok": out_ok, "out_free_gb": max(0.0, float(free or 0)), **bad_state}
                self.shares.note((in_ok, out_ok), (in_set, out_set), (idat.get("sample_inputs_files") != [], bool(m_out)))
                self.set_connection_status(self.is_online_state)
                tup = (in_ok, out_ok, in_set, out_set) + bad
                if force_log or tup != self.last_logged_handshake:
                    self.last_logged_handshake = tup
                    if bad_state:
                        self.log(f"{wc.T('w_manager_online_storage_unreachable')}: {bad_state['error']}")
                    elif in_ok and out_ok:
                        self.log(wc.T('w_storage_handshake_ok_inputs'))
                    else:
                        self.log(wc.T('w_storage_handshake_inputs_outputs', wc.storage_side_text(in_ok, in_set, relay),
                                      wc.storage_side_text(out_ok, out_set, relay, 'R/W OK')))
                self.note_share_switch()
            else:
                self.handshake_state = {"verified": True, "inputs_ok": False, "outputs_ok": False, "error": f"Verify HTTP {r_ver.status_code}"}
                self.set_connection_status(self.is_online_state)
        except Exception as e:
            self.handshake_state = {"verified": True, "inputs_ok": False, "outputs_ok": False, "error": str(e)}
            self.set_connection_status(self.is_online_state)
            if force_log:
                self.log(wc.T('w_storage_handshake_manager_temporar'))
        finally:
            self.handshake_lock.release()

    def resolve_worker_source_path(self, raw_path: str, verified_rel_source: str = "") -> str:
        in_r = self.get_inputs_dir()
        if verified_rel_source and in_r and os.path.isdir(in_r):
            cand = os.path.normpath(os.path.join(in_r, verified_rel_source.lstrip("\\/")))
            if os.path.exists(cand):
                return cand
        if raw_path and os.path.exists(raw_path):
            return os.path.normpath(raw_path)
        norm = str(raw_path or "").replace("\\", "/").strip("/")
        pts = [p for p in norm.split("/") if p and not p.endswith(":")]
        if in_r and os.path.isdir(in_r):
            for i in range(len(pts)):
                rc = "/".join(pts[i:])
                fc = os.path.normpath(os.path.join(in_r, rc))
                if os.path.exists(fc):
                    return fc
        fb_rel = verified_rel_source or ("/".join(pts[1:]) if len(pts) > 1 else (pts[0] if pts else ""))
        return os.path.normpath(os.path.join(in_r, fb_rel.lstrip("\\/")))

    def collect_diagnostics(self):
        hb_ver = "MISSING"
        x265_ver = "N/A"
        hb_bin = sync_and_resolve_binaries(self.config.get("server_url"), allow_download=False)
        hb_res = hb_bin if (hb_bin and os.path.isfile(hb_bin)) else None
        if hb_res:
            hb_ver = probe_win_binary_version(hb_res, "--version", r"HandBrake\s+([\d\.]+)", "OK")
            x265_ver = wc.extract_x265_version(hb_res) or ("4.1" if hb_ver.startswith(("1.9", "1.10", "1.11", "1.12")) else ("4.0" if hb_ver.startswith("1.8") else "3.5"))

        ff_res = FFMPEG_CLI if (FFMPEG_CLI and os.path.isfile(FFMPEG_CLI)) else None
        fp_res = FFPROBE_CLI if (FFPROBE_CLI and os.path.isfile(FFPROBE_CLI)) else None
        mp_res = MKVPROPEDIT_CLI if (MKVPROPEDIT_CLI and os.path.isfile(MKVPROPEDIT_CLI)) else None
        mm_res = MKVMERGE_CLI if (MKVMERGE_CLI and os.path.isfile(MKVMERGE_CLI)) else None
        sz_res = SEVENZIP_CLI if (SEVENZIP_CLI and os.path.isfile(SEVENZIP_CLI)) else None
        cp = TOOLS.current_paths()   # MD5 pro bránu Manageru = soubory aktuální složky sady

        ff_ok = bool(ff_res)
        fp_ok = bool(fp_res)
        mp_ok = bool(mp_res)
        mm_ok = bool(mm_res)
        sz_ok = bool(sz_res)
        ff_ver = probe_win_binary_version(ff_res, "-version", r"ffmpeg version\s+([^\s]+)", "OK")[:14] if ff_ok else ""
        mkv_ver = probe_win_binary_version(mm_res, "--version", r"v(\d+\.\d+(?:\.\d+)?)", "OK") if mm_ok else ""
        sz_ver = probe_win_binary_version(sz_res, "i", r"7-Zip\s+(?:[\(\[][^\)\]]+[\)\]]\s+)?(\d+\.\d+)", "OK") if sz_ok else ""

        t_free = 0.0
        try:
            os.makedirs(LOCAL_TEMP_DIR, exist_ok=True)
            _, _, free = shutil.disk_usage(LOCAL_TEMP_DIR)
            t_free = round(free / (1024**3), 1)
        except Exception:
            pass

        self.cached_diag = {
            "ota": wc.update_retry_view(self.update_retry_state),   # O4: proč a do kdy čeká aktualizace
            "os": WINDOWS_VERSION_LABEL,
            "arch": wc.normalize_cpu_arch(),   # podpora ARM (2.13.0): x64 Python i na Windows ARM hlásí amd64 = nástroje x64
            "cpu_model": WINDOWS_CPU_NAME,
            "tz_off": wc.utc_offset_minutes() if hasattr(wc, "utc_offset_minutes") else 0,   # časy v logu workeru (2.14)
            "net": wc.get_worker_network_info(self.config.get('server_url', '')),
            "is_hybrid_cpu": bool((self.hybrid_cpu or {}).get("is_hybrid")),
            "e_core_count": int((self.hybrid_cpu or {}).get("e_core_count") or 0),
            "p_core_count": int((self.hybrid_cpu or {}).get("p_core_count") or 0),
            "physical_cores": int((self.hybrid_cpu or {}).get("physical_cores") or 0),
            "has_smt": bool((self.hybrid_cpu or {}).get("has_smt")),
            "cpu_topology": self.hybrid_cpu or {},
            "custom_cores": list(self.custom_cores or []),
            "hb_version": hb_ver,
            "hb_source": HB_BINARY_SOURCE,
            "hb_path": hb_res or "",
            "hb_md5": wc.compute_file_md5(cp.get("hbcli") or hb_res),
            "x265_version": x265_ver,
            "ffmpeg_ok": ff_ok,
            "ffmpeg_version": ff_ver,
            "ffmpeg_source": FFMPEG_BINARY_SOURCE,
            "ffmpeg_md5": wc.compute_file_md5(cp.get("ffmpeg") or ff_res),
            "ffprobe_ok": fp_ok,
            "ffprobe_md5": wc.compute_file_md5(cp.get("ffprobe") or fp_res),
            "mkvpropedit_ok": mp_ok,
            "mkvpropedit_md5": wc.compute_file_md5(cp.get("mkvpropedit") or mp_res),
            "mkvmerge_ok": mm_ok,
            "mkvmerge_md5": wc.compute_file_md5(cp.get("mkvmerge") or mm_res),
            "mkv_version": mkv_ver,
            "sevenzip_ok": sz_ok,
            "sevenzip_version": sz_ver,
            "sevenzip_md5": wc.compute_file_md5(cp.get("7z") or sz_res),
            **self.share_diag(),
            "temp_free_gb": t_free
        }
        return self.cached_diag

    def sample_telemetry(self):
        if not hasattr(self, "_telem_lock"):
            self._telem_lock = threading.Lock()
        with self._telem_lock:
            now_t = time.time()
            last_ts = float(self.telem_state.get("last_sample_ts") or 0.0)
            if (now_t - last_ts) < 1.5 and self.telem_state.get("last_sample"):
                return self.telem_state["last_sample"]

            cores = os.cpu_count() or 1
            idle_ft, kernel_ft, user_ft = FILETIME(), FILETIME(), FILETIME()
            cpu_tot_pct = float(self.telem_state.get("last_cpu_tot") or 0.0)
            cpu_hb_pct = float(self.telem_state.get("last_cpu_hb") or 0.0)

            if ctypes.windll.kernel32.GetSystemTimes(ctypes.byref(idle_ft), ctypes.byref(kernel_ft), ctypes.byref(user_ft)):
                idl = ft_to_int(idle_ft)
                krn = ft_to_int(kernel_ft)
                usr = ft_to_int(user_ft)
                d_idl = idl - self.telem_state["sys_idle"]
                d_sys = (krn - self.telem_state["sys_kernel"]) + (usr - self.telem_state["sys_user"])

                with self.jobs_lock:
                    root_pids = [d["process"].pid for d in self.active_jobs.values() if d.get("process") and d["process"].poll() is None]

                all_pids = set()
                for rpid in root_pids:
                    for cpid in wc.get_process_tree_pids(rpid):
                        all_pids.add(cpid)

                c_times = {}
                hb_ram = 0
                k32 = ctypes.windll.kernel32
                k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
                k32.OpenProcess.restype = wintypes.HANDLE
                k32.GetProcessTimes.argtypes = [wintypes.HANDLE, ctypes.POINTER(FILETIME), ctypes.POINTER(FILETIME), ctypes.POINTER(FILETIME), ctypes.POINTER(FILETIME)]
                k32.GetProcessTimes.restype = wintypes.BOOL
                k32.CloseHandle.argtypes = [wintypes.HANDLE]
                psapi = ctypes.windll.psapi
                psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESS_MEMORY_COUNTERS), wintypes.DWORD]
                psapi.GetProcessMemoryInfo.restype = wintypes.BOOL
                for pid in all_pids:
                    hp = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION | PROCESS_VM_READ, False, int(pid))
                    if hp:
                        c_ft, e_ft, k_ft, u_ft = FILETIME(), FILETIME(), FILETIME(), FILETIME()
                        if k32.GetProcessTimes(hp, ctypes.byref(c_ft), ctypes.byref(e_ft), ctypes.byref(k_ft), ctypes.byref(u_ft)):
                            c_times[pid] = ft_to_int(k_ft) + ft_to_int(u_ft)
                        pmc = PROCESS_MEMORY_COUNTERS()
                        pmc.cb = ctypes.sizeof(PROCESS_MEMORY_COUNTERS)
                        if psapi.GetProcessMemoryInfo(hp, ctypes.byref(pmc), pmc.cb):
                            hb_ram += pmc.WorkingSetSize
                        k32.CloseHandle(hp)

                if self.telem_state["sys_kernel"] == 0:
                    cpu_tot_pct, cpu_hb_pct = 0.0, 0.0
                    self.telem_state["sys_idle"] = idl
                    self.telem_state["sys_kernel"] = krn
                    self.telem_state["sys_user"] = usr
                    self.telem_state["proc_times"] = c_times
                elif d_sys > 0:
                    cpu_tot_pct = max(0.0, min(100.0, ((d_sys - d_idl) / float(d_sys)) * 100.0))
                    d_proc = sum((pt - self.telem_state["proc_times"].get(pid, 0)) for pid, pt in c_times.items() if self.telem_state["proc_times"].get(pid, 0) > 0 and pt >= self.telem_state["proc_times"].get(pid, 0))
                    cpu_hb_pct = max(0.0, min(100.0, (d_proc / float(d_sys)) * 100.0))
                    self.telem_state["sys_idle"] = idl
                    self.telem_state["sys_kernel"] = krn
                    self.telem_state["sys_user"] = usr
                    self.telem_state["proc_times"] = c_times
            else:
                hb_ram = 0

            self.telem_state["last_cpu_tot"] = cpu_tot_pct
            self.telem_state["last_cpu_hb"] = cpu_hb_pct

            mem = MEMORYSTATUSEX()
            mem.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(mem))
            ram_tot_gb = round(mem.ullTotalPhys / (1024**3), 1)
            ram_usd_gb = round((mem.ullTotalPhys - mem.ullAvailPhys) / (1024**3), 1)
            ram_hb_gb = round(hb_ram / (1024**3), 2)

            if not self.cached_diag:
                self.collect_diagnostics()
            else:
                try:
                    _, _, free = shutil.disk_usage(LOCAL_TEMP_DIR)
                    self.cached_diag["temp_free_gb"] = round(free / (1024**3), 1)
                except Exception:
                    pass
            try:
                # průběh aktualizace do Manageru (2.16.0-dev.18) – hlášení jde každých 5 s i během ní
                self.cached_diag["ota"] = wc.update_retry_view(self.update_retry_state)
            except Exception:
                pass
            try:
                self.cached_diag["gpu"] = self.gpu_probe.snapshot()
            except Exception:
                pass

            eco_t = max(1, cores - 2) if cores >= 4 else cores
            hyb = self.hybrid_cpu or {}
            cust_cnt = len(self.custom_cores) if self.custom_cores else cores
            eff_mode = self.resolve_windows_power_mode()
            if eff_mode == "CUSTOM":
                inner_lbl = f"CUSTOM ({cust_cnt}/{cores}t)"
            elif eff_mode == "HYBRID_ECO" and hyb.get("is_hybrid"):
                inner_lbl = f"HYBRID ECO [{int(hyb.get('e_core_count') or eco_t)}/{cores}t E-cores]"
            elif eff_mode in ("ECO", "HYBRID_ECO"):
                inner_lbl = f"ECO ({eco_t}/{cores}t)"
            else:
                inner_lbl = f"FULL ({cores}/{cores}t)"
            if self.power_mode in ("AUTO", "NIGHT"):
                eff_m = f"{self.power_mode} ({inner_lbl})"
            else:
                eff_m = inner_lbl

            st_out = {
                "cpu_total": round(cpu_tot_pct, 1),
                "cpu_hb": round(cpu_hb_pct, 1),
                "cores": cores,
                "cores_total": cores,
                "ram_used_gb": ram_usd_gb,
                "ram_total_gb": ram_tot_gb,
                "ram_hb_gb": ram_hb_gb,
                "power_mode_active": eff_m,
                "custom_cores": list(self.custom_cores or []),
                "gpu": self.gpu_load.snapshot(),
                "diag": self.cached_diag
            }
            self.telem_state["last_sample_ts"] = now_t
            self.telem_state["last_sample"] = st_out
            self.update_telemetry_canvas_ui(cpu_tot_pct, cpu_hb_pct, ram_usd_gb, ram_tot_gb, ram_hb_gb, st_out.get("gpu"))
            self.refresh_tray_and_window_icon()
            return st_out

    def use_theme(self, name: str):
        """Přebarví okno (hlavní vlákno): postaví se znovu jako při změně jazyka, záložka i rozepsané změny zůstanou."""
        if TH.use(name) and self.win is not None:
            self.win.rebuild()
            apply_windows_titlebar(self.root)

    def apply_telemetry_prefs_from_server(self, payload: dict):
        """Zobrazení podle Nastavení → Vzhled v Manageru: zdroj a zápis telemetrie, barevné téma okna (2.19.0-dev.2); hodiny
        režimu Noční a prosba o magický paket pro jiný počítač (2.19.0-dev.4)."""
        if not isinstance(payload, dict):
            return
        if payload.get("wake"):
            wc.send_wake(payload["wake"])
        if wc.set_night_hours(payload.get("night_hours")):
            self.config["night_hours"] = payload["night_hours"]        # pro příští start, než se Manager ozve
            self.save_tray_prefs()
            if self.power_mode == "NIGHT":
                self.apply_current_power_state_now()
        theme = payload.get("ui_theme")
        themed = isinstance(theme, str) and theme in WIN_THEMES and theme != self.config.get("ui_theme")
        if themed:
            self.config["ui_theme"] = theme               # uložené pro příští start, než se Manager ozve
            self.run_in_main_thread(self.use_theme, theme)
        t_src = payload.get("telemetry_source")
        r_fmt = payload.get("ram_format")
        changed = False
        if t_src in ("system", "hb", "both") and t_src != getattr(self, "telemetry_source", "both"):
            self.telemetry_source = t_src
            self.config["telemetry_source"] = t_src
            changed = True
        if r_fmt in ("gb_ratio", "gb_pct", "pct_gb", "pct_only") and r_fmt != getattr(self, "ram_format", "gb_ratio"):
            self.ram_format = r_fmt
            self.config["ram_format"] = r_fmt
            changed = True
        if changed or themed:
            self.save_tray_prefs()

    def resolve_windows_power_mode(self, idle_s=None) -> str:
        """Jednotný výpočet aktivního režimu výkonu (FULL / ECO / HYBRID_ECO / CUSTOM) pro telemetrii, afinitu i HandBrake pools."""
        hyb = self.hybrid_cpu or {}
        if self.power_mode == "AUTO":
            if idle_s is None:
                idle_s = get_user_idle_seconds()
            return "ECO" if (idle_s < 180.0) else "FULL"
        if self.power_mode == "CUSTOM":
            return "CUSTOM"
        if self.power_mode == "NIGHT":
            if wc.is_night():
                return "FULL"
            return "HYBRID_ECO" if hyb.get("is_hybrid") else "ECO"
        if self.power_mode == "HYBRID_ECO":
            return "HYBRID_ECO" if hyb.get("is_hybrid") else "ECO"
        if self.power_mode == "ECO":
            return "ECO"
        return "FULL"

    def apply_current_power_state_now(self):
        hyb = self.hybrid_cpu or {}
        eff_mode = self.resolve_windows_power_mode()
        self.active_eco_state = (eff_mode in ("ECO", "HYBRID_ECO", "CUSTOM"))

        with self.jobs_lock:
            pids = [d["process"].pid for d in self.active_jobs.values() if d.get("process") and d["process"].poll() is None]
        for pid in pids:
            apply_process_power_and_affinity(pid, eff_mode, hybrid_info=hyb, custom_cores=self.custom_cores)

        def _ui():
            if self.win is not None:
                self.power_var.set(self.power_mode)
                self.win.power_changed()
        self.run_in_main_thread(_ui)

    def power_manager_loop(self):
        while self.is_running:
            time.sleep(3)
            try:
                self.run_in_main_thread(self.update_sleep_prevention_state)
                self.apply_current_power_state_now()
            except Exception:
                pass

    def cleanup_temp_dir(self, on_startup: bool = False):
        with self.jobs_lock:
            act_ids = set(self.active_jobs.keys())
        with self.held_lock:
            h_ids = set(self.held_jobs.keys())
            up_id = self.uploading_held_job_id

        def _is_still_live(jid, is_sb):
            with self.jobs_lock:
                if jid in self.active_jobs:
                    return True
            if not is_sb:
                with self.held_lock:
                    if jid in self.held_jobs or jid == self.uploading_held_job_id:
                        return True
            return False

        wc.cleanup_orphaned_job_temp_dirs(
            LOCAL_TEMP_DIR, act_ids, h_ids, up_id,
            live_check_fn=_is_still_live,
            min_age_sec=0.0 if on_startup else 30.0
        )

    def get_held_job_ids(self) -> list:
        with self.held_lock:
            ids = set(self.held_jobs.keys())
            if self.uploading_held_job_id is not None:
                ids.add(self.uploading_held_job_id)
        return sorted(ids)

    def discard_held_jobs_by_ids(self, cleanup_ids, handed=None):
        if not cleanup_ids:
            return
        cset = set()
        for x in cleanup_ids:
            try:
                cset.add(int(x))
            except (TypeError, ValueError):
                continue
        if not cset:
            return
        removed = []
        with self.held_lock:
            for jid in list(cset):
                if jid == self.uploading_held_job_id:
                    continue
                meta = self.held_jobs.pop(jid, None)
                if meta is not None:
                    removed.append((jid, meta.get("job_temp_dir") or os.path.join(LOCAL_TEMP_DIR, f"job_{jid}")))
                else:
                    j_tmp = os.path.join(LOCAL_TEMP_DIR, f"job_{jid}")
                    if os.path.isdir(j_tmp):
                        removed.append((jid, j_tmp))
        for jid, j_tmp in removed:
            with self.jobs_lock:
                if jid in self.active_jobs:
                    continue
            if str(jid) in (handed or {}):                 # film převzal jiný worker (2.20.0-dev.8)
                self.log(wc.T('w_hand_out_done', jid, handed[str(jid)]))
            self.remove_job_ui(jid)
            shutil.rmtree(j_tmp, ignore_errors=True)

    def restore_held_jobs_on_startup(self):
        loaded = wc.load_persisted_held_jobs(LOCAL_TEMP_DIR)
        if loaded:
            with self.held_lock:
                self.held_jobs.update(loaded)
            for jid, meta in loaded.items():
                cp = meta.get("complete_payload") or {}
                orig_d = meta.get("orig_d") or ""
                out_sz = int(meta.get("out_size_bytes") or 0)
                self.log(wc.T('w_restoring_held_completed_job', jid, os.path.basename(orig_d)))
                self.set_job_info(jid, None, title=os.path.splitext(os.path.basename(orig_d))[0])
                self.update_job_ui(jid, "hold", 100.0, total_b=out_sz)
                try:
                    rw = api_request(
                        "POST", f"{self.config['server_url']}/api/jobs/{jid}/waiting_disk",
                        json={
                            "worker_name": self.config["worker_name"],
                            "out_size_bytes": out_sz,
                            "src_size_bytes": int(cp.get("src_size_bytes") or 0),
                            "v_bitrate_in_kbps": int(cp.get("v_bitrate_in_kbps") or 0),
                            "a_bitrate_in_kbps": int(cp.get("a_bitrate_in_kbps") or 0),
                            "v_bitrate_out_kbps": int(cp.get("v_bitrate_out_kbps") or 0),
                            "a_bitrate_out_kbps": int(cp.get("a_bitrate_out_kbps") or 0),
                            "reason": wc.T('w_restored_worker_local_hold')
                        }, timeout=5
                    )
                    if rw.status_code == 200 and rw.json().get("obsolete"):
                        self.discard_held_jobs_by_ids([jid])
                except Exception:
                    pass
        self.cleanup_temp_dir(on_startup=True)
        self.cleanup_stale_old_tools()

    def cleanup_stale_old_tools(self):
        """Smaže zbytky „*.old“ po výměně nástroje, který byl zrovna spuštěný (2.15). Hlavně HBWorker.exe: spouštěč
        běží s workerem celou dobu, nová verze z Manageru se proto vymění přejmenováním staré na .old. Po novém
        startu už .old nikdo nepoužívá; když ještě běží (starý spouštěč), smaže se při dalším startu."""
        for p in [LOCAL_LAUNCHER_EXE] + [os.path.join(BIN_DIR, fn) for fn in TOOL_FILES.values()]:
            old_p = p + ".old"
            try:
                if os.path.isfile(old_p):
                    os.remove(old_p)
            except OSError:
                pass

    def held_jobs_upload_loop(self):
        last_slot_try = {}
        while self.is_running:
            time.sleep(5)
            if not self.is_running or self.update_in_progress:
                continue
            with self.held_lock:
                h_items = list(self.held_jobs.items())
            if not h_items:
                continue

            for jid, meta in h_items:
                if not self.is_running or self.update_in_progress:
                    break
                j_tmp = meta.get("job_temp_dir") or os.path.join(LOCAL_TEMP_DIR, f"job_{jid}")
                w_dest = meta.get("w_dest") or ""
                orig_d = meta.get("orig_d") or ""
                tmp_orig_d = orig_d + ".tmp"
                o_sz = int(meta.get("out_size_bytes") or wc.get_file_size(w_dest))
                disp_fn = os.path.basename(orig_d) or f"Job #{jid}"
                use_relay_out = bool(meta.get("use_relay_output", False))
                relay_sub = str(meta.get("relay_subfolder") or "")

                in_place = wc.held_in_place(w_dest, j_tmp)           # film je rovnou v Outputs, stačí ho přejmenovat
                if in_place and not os.path.isfile(w_dest):
                    if not self.outputs_direct():
                        continue                                   # složka zrovna není vidět – film v ní není ztracený
                    if o_sz > 0 and wc.get_file_size(orig_d) == o_sz:
                        w_dest = meta["w_dest"] = meta["final_d"] = orig_d      # přejmenovat se ho povedlo těsně před koncem workeru
                if not w_dest or not os.path.isfile(w_dest):
                    self.log(wc.T('w_held_file_missing_error', jid, w_dest or j_tmp))
                    try:
                        api_request(
                            "POST", f"{self.config['server_url']}/api/jobs/{jid}/error",
                            json={"error_type": "GENERIC", "error_code": "ERR_HELD_OUTPUT_LOST", "error_detail": str(w_dest or j_tmp)[-200:], "version": CURRENT_VERSION},
                            timeout=5
                        )
                    except Exception:
                        pass
                    with self.held_lock:
                        self.held_jobs.pop(jid, None)
                    self.remove_job_ui(jid)
                    shutil.rmtree(j_tmp, ignore_errors=True)
                    continue

                force_up = False
                try:
                    rs = api_request("GET", f"{self.config['server_url']}/api/jobs/{jid}/status", params={"worker_name": self.config["worker_name"], "held_check": "true"}, timeout=5)
                    if rs.status_code == 200:
                        sd = rs.json()
                        if sd.get("ui_lang"):
                            self.sync_worker_lang(sd.get("ui_lang"))
                        st = sd.get("status")
                        w_own = sd.get("worker_name")
                        force_up = bool(sd.get("force_upload"))
                        if st in ("WAITING", "ERROR", "IN_PROGRESS", "STAGING", "PREMUX") and (not w_own or w_own == self.config["worker_name"]):
                            # WAITING/ERROR: úloha spadla zpět do fronty po restartu Manageru; IN_PROGRESS/STAGING/PREMUX: hlášení
                            # „hotovo, čeká na místo“ se k Manageru nedostalo (výpadek sítě / restart) -> obnovit WAITING_DISK,
                            # hotové video nikdy nemazat. Pokud worker úlohu právě znovu převádí, nedělat nic.
                            with self.jobs_lock:
                                busy_here = jid in self.active_jobs
                            if busy_here:
                                continue
                            try:
                                api_request(
                                    "POST", f"{self.config['server_url']}/api/jobs/{jid}/waiting_disk",
                                    json={"worker_name": self.config["worker_name"], "out_size_bytes": o_sz, "reason": "Re-registered held finished video after Manager reconnect"},
                                    timeout=5
                                )
                            except Exception:
                                pass
                            continue
                        if st not in ("WAITING_DISK", "COPYING") or (w_own and w_own != self.config["worker_name"]):
                            self.log(wc.T('w_hand_out_done', jid, w_own) if sd.get("handed") else wc.T('w_id_waiting_disk_job', jid, st))
                            wc.drop_held_output(meta)
                            with self.held_lock:
                                self.held_jobs.pop(jid, None)
                            self.remove_job_ui(jid)
                            shutil.rmtree(j_tmp, ignore_errors=True)
                            continue
                except Exception:
                    continue

                now_t = time.time()
                if not force_up and (now_t - last_slot_try.get(jid, 0)) < 25.0:
                    continue
                last_slot_try[jid] = now_t

                try:
                    ru = api_request(
                        "POST", f"{self.config['server_url']}/api/jobs/{jid}/request_upload",
                        json={"worker_name": self.config["worker_name"], "out_size_bytes": o_sz, "force": force_up},
                        timeout=8
                    )
                    if ru.status_code != 200 or not ru.json().get("allowed"):
                        continue
                except Exception:
                    continue

                with self.held_lock:
                    if self.update_in_progress or not self.is_running:
                        break
                    self.uploading_held_job_id = jid
                self.log(wc.T('w_id_storage_guard_target', jid, disp_fn, f'{o_sz / 1024 ** 3:.2f}'))
                remote_cancelled = [False]
                try:
                    last_p_ui = [0.0, 0.0]

                    def _chk_c(rem_chk):
                        if not self.is_running:
                            return True
                        if rem_chk:
                            try:
                                rc = api_request("GET", f"{self.config['server_url']}/api/jobs/{jid}/status", params={"worker_name": self.config["worker_name"], "held_check": "true"}, timeout=5)
                                if rc.status_code == 200:
                                    rj = rc.json()
                                    r_own = rj.get("worker_name")
                                    if rj.get("status") not in ("WAITING_DISK", "COPYING") or (r_own and r_own != self.config["worker_name"]):
                                        remote_cancelled[0] = True
                                        return True
                            except Exception:
                                pass
                        return False

                    def _on_p(prog, spd, copied_b, elap_s, nt):
                        if nt - last_p_ui[0] > 0.6:
                            self.update_job_ui(jid, "save", prog, speed=spd, done_b=copied_b, total_b=o_sz, elapsed=elap_s)
                            last_p_ui[0] = nt
                        if nt - last_p_ui[1] > 4.0:
                            try:
                                api_request(
                                    "POST", f"{self.config['server_url']}/api/jobs/{jid}/progress",
                                    json={
                                        "progress": prog, "fps_current": 0.0, "fps_avg": 0.0,
                                        "speed_mbps": round(spd, 2), "transferred_bytes": copied_b,
                                        "src_size_bytes": o_sz, "elapsed_sec": elap_s,
                                        "worker_name": self.config["worker_name"], "version": CURRENT_VERSION
                                    }, timeout=5
                                )
                            except Exception:
                                pass
                            last_p_ui[1] = nt

                    if not use_relay_out:
                        st_dir = self.get_outputs_dir()
                        if st_dir.startswith("\\\\") and not os.path.isdir(st_dir):
                            self.ensure_smb_shares_connected()
                        self.recheck_shares()
                    by_mgr = use_relay_out or not self.outputs_direct()
                    own_final = str(meta.get("final_d") or "")
                    if by_mgr and own_final:
                        pass                               # film se uložil ještě před výpadkem složky, stačí ho potvrdit
                    elif by_mgr:
                        if not meta.get("relay_uploaded"):
                            rel_res = wc.relay_upload_output_to_manager(
                                self.config["server_url"].rstrip("/"), jid, self.config["worker_name"],
                                w_dest, disp_fn, relay_sub, _chk_c, _on_p, log_fn=self.log
                            )
                            if rel_res.get("final_dest_path"):
                                meta["complete_payload"]["final_dest_path"] = rel_res["final_dest_path"]
                            meta["relay_uploaded"] = True
                            wc.save_held_job_meta(j_tmp, meta)
                    else:
                        o_refuse = wc.output_target_refusal(orig_d, "", self.get_inputs_dir())
                        if o_refuse:
                            raise RuntimeError(o_refuse)
                        if own_final and os.path.isfile(own_final) and wc.get_file_size(own_final) == o_sz:
                            final_d = own_final            # doručeno už při minulém pokusu (pád před potvrzením)
                        elif in_place:
                            os.makedirs(os.path.dirname(orig_d), exist_ok=True)
                            final_d = meta["w_dest"] = wc.place_output_file(w_dest, orig_d, jid)
                        else:
                            os.makedirs(os.path.dirname(orig_d), exist_ok=True)
                            wc.copy_path_with_progress(w_dest, tmp_orig_d, o_sz, _chk_c, _on_p)
                            final_d = wc.place_output_file(tmp_orig_d, own_final or orig_d, jid, own=bool(own_final))
                        if final_d != orig_d:
                            self.log(wc.T('w_out_saved_new_name', jid, os.path.basename(orig_d), os.path.basename(final_d)))
                            meta["complete_payload"]["final_dest_path"] = final_d
                        meta["final_d"] = final_d
                        wc.save_held_job_meta(j_tmp, meta)

                    rc = api_request("POST", f"{self.config['server_url']}/api/jobs/{jid}/complete", json=meta["complete_payload"], timeout=10)
                    if rc.status_code == 200:
                        self.log(wc.T('w_id_storage_guard_held', jid))
                        self.note_job_done(jid, (meta.get("complete_payload") or {}).get("duration_sec") or 0)
                        wc.drop_held_output(meta)
                        wc.remove_held_job_meta(j_tmp)
                        with self.held_lock:
                            self.held_jobs.pop(jid, None)
                        self.remove_job_ui(jid)
                        shutil.rmtree(j_tmp, ignore_errors=True)
                    elif wc.is_own_manager_refusal(rc):
                        self.log(f"ID {jid}: Manager rejected held /complete (HTTP {rc.status_code}) - dropping held job.")
                        wc.drop_held_output(meta)
                        wc.remove_held_job_meta(j_tmp)
                        with self.held_lock:
                            self.held_jobs.pop(jid, None)
                        self.remove_job_ui(jid)
                        shutil.rmtree(j_tmp, ignore_errors=True)
                    else:
                        self.log(f"ID {jid}: Held /complete returned HTTP {rc.status_code} - keeping held for retry.")
                except InterruptedError:
                    try:
                        if os.path.exists(tmp_orig_d) and not in_place:
                            os.remove(tmp_orig_d)
                    except Exception:
                        pass
                    # NIKDY nemazat hotové video v j_tmp při místním vypnutí aplikace – smazat JEN při zrušení Managerem!
                    if remote_cancelled[0]:
                        wc.drop_held_output(meta)
                        with self.held_lock:
                            self.held_jobs.pop(jid, None)
                        self.remove_job_ui(jid)
                        shutil.rmtree(j_tmp, ignore_errors=True)
                except Exception as e:
                    self.log(wc.T('w_id_storage_guard_upload', jid, e))
                    self.update_job_ui(jid, "hold", 100.0, total_b=o_sz)
                    try:
                        if os.path.exists(tmp_orig_d) and not in_place:
                            os.remove(tmp_orig_d)
                    except Exception:
                        pass
                    try:
                        api_request(
                            "POST", f"{self.config['server_url']}/api/jobs/{jid}/waiting_disk",
                            json={"worker_name": self.config["worker_name"], "out_size_bytes": o_sz, "reason": f"Upload error: {e}"},
                            timeout=5
                        )
                    except Exception:
                        pass
                finally:
                    with self.held_lock:
                        self.uploading_held_job_id = None
                    with self.jobs_lock:
                        idle_now = (len(self.active_jobs) == 0)
                    if idle_now and self.is_running:
                        self.cleanup_temp_dir()

    def run_in_main_thread(self, func, *args, **kwargs) -> bool:
        """Zavolá funkci v hlavním vlákně okna; False = teď to nejde (okno ještě neběží nebo už se zavírá)."""
        try:
            if self.root and self.root.winfo_exists():
                self.root.after(0, lambda: func(*args, **kwargs))
                return True
        except Exception:
            pass
        return False

    def _stop_work(self, reason: str):
        """Společný začátek konce (Ukončit, Odinstalovat): odhlásit se u Manageru a ukončit převody i servisní úlohu."""
        self.is_running = False
        set_keep_awake(False)
        try:
            self.root.withdraw()             # okno zmizí hned, ať se konec nezdá zaseknutý (Manager má na odpověď ~2 s)
            self.root.update_idletasks()
        except Exception:
            pass
        self.report_leaving(reason, budget_s=2.5)
        runner = getattr(self, "svc_runner", None)
        if runner is not None:
            runner.stop()           # běžící servisní sken se ukončí dřív, než odinstalace vypne Job Object (2.16.0-dev.6)
        with self.jobs_lock:
            for _, jd in self.active_jobs.items():
                jd["cancelled"] = True
                if jd.get("process"):
                    try:
                        wc.kill_process_tree(jd["process"], wait_s=2.0)
                    except Exception:
                        pass
        self._remove_own_ipc_state_file()

    def _quit_now(self):
        if hasattr(self, "tray_icon"):
            self.tray_icon.remove()
        self._stop_work("quit")
        release_worker_single_instance_mutex()      # worker jde hned spustit znovu, i když tenhle ještě uklízí
        self._when_cleaned(time.time() + 6.0, self.root.destroy)

    def _when_cleaned(self, until: float, then):
        """Okno je schované a převody zastavené; jejich vlákna ještě uklidí kopii zdroje v Temp (desítky GB) a rozepsaný
        .tmp v Outputs, teprve pak program skončí. Dřív tam obojí zůstalo do dalšího startu workeru."""
        with self.jobs_lock:
            busy = bool(self.active_jobs) or self.uploading_held_job_id is not None
        if busy and time.time() < until:
            self.root.after(100, self._when_cleaned, until, then)
        else:
            self.root.after(0, then)

    def load_config(self):
        if os.path.exists(CONFIG_FILE):
            try:
                with open(CONFIG_FILE, 'r', encoding='utf-8-sig') as f:
                    ld = wc.safe_json_loads(f.read(), default=None)
                if not isinstance(ld, dict):
                    return
                migrated = False
                if not ld.get("server_url") and ld.get("manager_url"):
                    ld["server_url"] = wc.sanitize_manager_url(ld["manager_url"])
                    migrated = True
                if not ld.get("inputs_dir") and ld.get("inputs_path"):
                    ld["inputs_dir"] = wc.sanitize_path(ld["inputs_path"])
                    migrated = True
                if not ld.get("outputs_dir") and ld.get("outputs_path"):
                    ld["outputs_dir"] = wc.sanitize_path(ld["outputs_path"])
                    migrated = True
                if "manager_url" in ld and not ld.get("server_url"):
                    ld["server_url"] = ld.get("manager_url")
                for k, v in ld.items():
                    if k in ("inputs_dir", "outputs_dir") and not str(v or "").strip() and self.config.get(k):
                        continue
                    if k in ("inputs_dir", "outputs_dir", "temp_dir", "local_temp_dir", "inputs_path", "outputs_path"):
                        self.config[k] = wc.sanitize_path(v)
                    elif k in ("server_url", "manager_url"):
                        self.config["server_url"] = wc.sanitize_manager_url(v)
                    elif k == "worker_name":
                        self.config[k] = wc.sanitize_display_name(v, self.config.get("worker_name", "Win-Worker"))
                    else:
                        self.config[k] = v
                if self.config.get("autostart_mode") not in ("off", "after_login", "before_login"):
                    if self.config.get("run_before_login") or self.config.get("run_on_startup"):
                        self.config["autostart_mode"] = "after_login"
                    else:
                        self.config["autostart_mode"] = "off"
                self.config["autostart_mode"] = _safe_autostart_mode(self.config["autostart_mode"])
                self.config["run_on_startup"] = (self.config["autostart_mode"] == "after_login")
                self.config["run_before_login"] = (self.config["autostart_mode"] == "before_login")
                _su = str(self.config.get("smb_user") or self.config.get("smb_username") or "").strip()
                _sp = str(self.config.get("smb_pass") or self.config.get("smb_password") or "")
                if _su:
                    self.config["smb_user"] = _su
                    self.config["smb_username"] = _su
                if _sp:
                    self.config["smb_pass"] = _sp
                    self.config["smb_password"] = _sp
                if migrated:
                    self._atomic_save_config()
            except (OSError, PermissionError, ValueError):
                pass

    def save_config(self) -> bool:
        """Uloží pole Připojení a hned ověří spojení i složky. Nový název workeru se upraví (é->e, mezera->'-'), stávající
        (i starší s diakritikou) zůstává; když z názvu nic nezbude, neuloží se nic (důvod je u pole). True = uloženo."""
        cur_wname, raw_wname = str(self.config.get("worker_name") or ""), str(self.name_var.get() or "").strip()
        new_wname = cur_wname if raw_wname == cur_wname else wc.normalize_worker_name(raw_wname)
        if not new_wname:
            self._win_refresh()
            return False
        if new_wname != raw_wname:
            self.log(wc.T('w_worker_name_adjusted', new_wname))
        mgr_u = wc.sanitize_manager_url(self.url_var.get())
        self.config["server_url"] = mgr_u
        self.config["manager_url"] = mgr_u
        wc.note_manager_url_change(self._url_in_use, mgr_u)
        if mgr_u:
            self._url_in_use = mgr_u
            self.needs_manager_url_setup = False
        self.config["worker_name"] = new_wname
        try:
            wc.set_worker_identity(name=self.config["worker_name"])
        except Exception:
            pass
        # Složka, kterou uživatel smazal, zůstane prázdná a přenáší ji Manager – dřív se z Manageru hned doplnila zpátky
        off = set(self.config.get("folders_cleared") or [])
        for k, var in (("inputs_dir", self.in_var), ("outputs_dir", self.out_var)):
            v = wc.normalize_win_share_path(var.get())                               # NAS\Video -> \\NAS\Video
            if v:
                off.discard(k)
            elif self.get_cfg_share_dir(k):
                off.add(k)
            self.config[k] = v
        self.config["folders_cleared"] = sorted(off)
        self.config["inputs_path"] = self.config["inputs_dir"]
        self.config["outputs_path"] = self.config["outputs_dir"]
        self.config["lang"] = self.config["ui_lang"] = wc.get_worker_lang()
        self._atomic_save_config()
        self.discard_conn()                    # pole ukážou, co se opravdu uložilo
        self.root.title(f"HB Worker [{self.config['worker_name']}] v{CURRENT_VERSION}")
        self.handshake_state = {"verified": False, "inputs_ok": False, "outputs_ok": False}
        self.shares.reset()
        self._win_refresh()
        self.refresh_tray_and_window_icon()
        self.log(wc.T('w_settings_saved_running_bidirection'))

        self._url_check = True

        def _check():
            try:
                self._check_manager_url()
            finally:
                self._url_check = False
            self.collect_diagnostics()
            self.perform_storage_handshake(force_log=True)
        threading.Thread(target=_check, daemon=True).start()
        self.force_update_check = True
        return True

    def toggle_accept_jobs(self):
        self.set_accept_jobs(not self.accept_jobs)

    def set_accept_jobs(self, on: bool):
        """Příjem úloh zapnout / vypnout (přepínač v okně, nabídka u hodin)."""
        if bool(on) == bool(self.accept_jobs):
            return
        self.accept_jobs = bool(on)
        self.pending_accept_override = self.accept_jobs
        self.save_tray_prefs()
        self.update_accept_btn_ui()
        self.update_sleep_prevention_state()
        self.log(wc.T('w_job_intake_state_changed', self.accept_jobs))

        def _sync_en(en_val):
            try:
                wn = self.config.get("worker_name", "")
                srv = self.config.get("server_url", "").rstrip("/")
                r = api_request("POST", f"{srv}/api/v2/workers/{wn}/policy", json={"is_enabled": en_val}, timeout=5)
                if _policy_saved_ok(r) and self.pending_accept_override == en_val:
                    self.pending_accept_override = None
            except Exception:
                pass

        threading.Thread(target=_sync_en, args=(self.accept_jobs,), daemon=True).start()

    def cycle_power_mode(self):
        """Další režim výkonu (nabídka u hodin)."""
        order = ["AUTO", "FULL", "ECO", "NIGHT", "HYBRID_ECO", "CUSTOM"] if (self.hybrid_cpu or {}).get("is_hybrid") else ["AUTO", "FULL", "ECO", "NIGHT", "CUSTOM"]
        self.set_power_mode(order[(order.index(self.power_mode) + 1) % len(order)] if self.power_mode in order else order[0])

    def set_power_mode(self, mode: str):
        if mode not in wc.VALID_POWER_MODES or mode == self.power_mode:
            return
        self.power_mode = mode
        self.pending_power_override = self.power_mode
        self.apply_current_power_state_now()
        self.log(wc.T('w_switched_power_mode_sending', self.power_mode))

        def _sync(tm):
            try:
                wn = self.config.get("worker_name", "")
                srv = self.config.get("server_url", "").rstrip("/")
                r = api_request("POST", f"{srv}/api/v2/workers/{wn}/policy", json={"power_mode": tm, "custom_cores": list(self.custom_cores)}, timeout=5)
                if _policy_saved_ok(r) and self.pending_power_override == tm:
                    self.pending_power_override = None
            except Exception:
                pass

        threading.Thread(target=_sync, args=(self.power_mode,), daemon=True).start()

    def browse_in(self):
        self._browse(self.in_var, 'w_select_inputs_folder')

    def browse_out(self):
        self._browse(self.out_var, 'w_select_outputs_folder')

    def _browse(self, var, title_key):
        p = filedialog.askdirectory(title=wc.T(title_key), initialdir=var.get(), parent=self.root)
        if p:
            var.set(os.path.normpath(p))

    def heartbeat_loop(self):
        while self.is_running:
            time.sleep(5)
            st_data = self.sample_telemetry()
            new_logs = global_log_buffer.drain(50) if global_log_buffer else []
            with self.jobs_lock:
                snap = list(self.active_jobs.items())
            logs_sent = not new_logs   # audit 2.14.0, nález 8: neodeslané řádky logu se vrátí do fronty
            if not snap:
                try:
                    self.note_share_switch()
                    ready = self.storage_ready()
                    if not ready or self.shares.sides():       # když složku zastupuje Manager, úlohy běží – stačí po minutě
                        now_t = time.time()
                        if now_t - getattr(self, "_last_storage_retry", 0) > (60 if ready else 20):
                            self._last_storage_retry = now_t
                            threading.Thread(target=self.perform_storage_handshake, kwargs={"force_log": False}, daemon=True).start()

                    rp = api_request(
                        "POST", f"{self.config['server_url']}/api/workers/ping",
                        json={
                            "worker_name": self.config["worker_name"],
                            "version": CURRENT_VERSION,
                            "telemetry": st_data,
                            "storage_ok": self.storage_ready(),
                            "power_mode_override": self.pending_power_override,
                            "custom_cores_override": self.pending_custom_cores_override,
                            "ui_lang_override": self.pending_lang_override,
                            "is_enabled_override": self.pending_accept_override,
                            "log_lines": new_logs,
                            "held_job_ids": self.get_held_job_ids(),
                            "windows_settings_state": self.get_windows_settings_state()
                        },
                        timeout=5
                    )
                    if new_logs and global_log_buffer and not wc.logs_delivered(rp):
                        global_log_buffer.requeue(new_logs)
                    logs_sent = True
                    self._ping_fail_n = 0
                    if rp.status_code == 200:
                        self.set_connection_status(True, mark_checked=True)
                        rd = rp.json()
                        if self.config.get("join_token"):
                            # Jednorázový schvalovací kód už splnil účel – smazat z paměti i config.json
                            self.config["join_token"] = ""
                            wc.set_worker_identity(join="")
                            try:
                                self.save_tray_prefs()
                            except Exception:
                                pass
                        if rd.get("pending_windows_settings"):
                            self.apply_remote_windows_settings(rd.get("pending_windows_settings"))
                        try:
                            self.manager_waiting_jobs = int(rd.get("queue_waiting") or 0)
                        except (TypeError, ValueError):
                            self.manager_waiting_jobs = 0
                        if getattr(self, "_wake_check_pending", False):
                            # po probuzení: Manager odpověděl – když nic nečeká a není aktualizace, hned pustit spánek
                            self._wake_check_pending = False
                            self._wake_check_until = time.time() + (90 if rd.get("update_required") else 8)
                        if rd.get("cleanup_held_job_ids"):
                            self.discard_held_jobs_by_ids(rd.get("cleanup_held_job_ids"), rd.get("handed_to"))
                        if rd.get("ui_lang"):
                            self.sync_worker_lang(rd.get("ui_lang"))
                        if rd.get("update_now"):
                            self.request_update_now()
                        if rd.get("gpu_retest"):
                            self.gpu_probe.request_retest()
                        self.gpu_probe.set_qsv_low_power(rd.get("qsv_low_power"))
                        if rd.get("update_required") and time.time() >= self.update_blocked_until:
                            self.force_update_check = True
                        if rd.get("is_enabled") is not None:
                            srv_en = bool(rd.get("is_enabled"))
                            if self.pending_accept_override is not None:
                                if srv_en == self.pending_accept_override:
                                    self.pending_accept_override = None
                            elif srv_en != self.accept_jobs:
                                self.accept_jobs = srv_en
                                self.save_tray_prefs()
                                self.update_accept_btn_ui()
                        pm = rd.get("power_mode")
                        self.apply_telemetry_prefs_from_server(rd)
                        if self.pending_power_override and pm == self.pending_power_override:
                            self.pending_power_override = None
                        elif not self.pending_power_override and pm and pm != self.power_mode:
                            self.power_mode = pm
                            self.apply_current_power_state_now()
                            self.log(wc.T('w_power_mode_changed_manager', self.power_mode))
                        if rd.get("custom_cores") is not None:
                            tot_t = int((self.hybrid_cpu or {}).get("total_threads") or (os.cpu_count() or 1))
                            srv_cc = wc.normalize_custom_cores(rd.get("custom_cores"), tot_t)
                            if self.pending_custom_cores_override is not None:
                                if srv_cc == self.pending_custom_cores_override:
                                    self.pending_custom_cores_override = None
                            elif srv_cc and srv_cc != self.custom_cores:
                                self.custom_cores = srv_cc
                                self.config["custom_cores"] = list(srv_cc)
                                self.save_tray_prefs()
                                self.run_in_main_thread(self._refresh_custom_cpu_core_buttons_ui)
                                self.apply_current_power_state_now()
                        if rd.get("smb_username") is not None:
                            new_u = str(rd.get("smb_username") or "").strip()
                            new_p = str(rd.get("smb_password") or "")
                            cur_u = str(self.config.get("smb_user") or self.config.get("smb_username") or "").strip()
                            cur_p = str(self.config.get("smb_pass") or self.config.get("smb_password") or "")
                            if new_u and (new_u != cur_u or new_p != cur_p or self.config.get("smb_user") != new_u or self.config.get("smb_pass") != new_p):
                                self.config["smb_username"] = new_u
                                self.config["smb_user"] = new_u
                                self.config["smb_password"] = new_p
                                self.config["smb_pass"] = new_p
                                self.save_tray_prefs()
                                self.ensure_smb_shares_connected()
                        if self._adopt_manager_folders(rd):
                            self.run_in_main_thread(self._folders_from_manager)
                            self.save_tray_prefs()
                        rg = rd.get("binary_generation")
                        if rg and int(rg) != TOOLS.current_gen():
                            self.force_update_check = True   # „Stáhnout znovu“ na Manageru → hned čerstvé nástroje (nová složka)
                except Exception as e:
                    if not logs_sent and global_log_buffer and wc.request_not_delivered(e):
                        global_log_buffer.requeue(new_logs)
                    self._ping_fail_n += 1
                    if self._ping_fail_n >= 3:
                        self._look_for_manager()
                continue

            prog_ok = None                    # bod 8.36: stav spojení i z hlášení průběhu převodu
            for idx_s, (jid, jd) in enumerate(snap):
                try:
                    r = api_request(
                        "POST", f"{self.config['server_url']}/api/jobs/{jid}/progress",
                        json={
                            "progress": jd["progress"],
                            "fps_current": jd.get("fps_current", 0.0),
                            "fps_avg": jd.get("fps_avg", 0.0),
                            "speed_mbps": jd.get("speed_mbps", 0.0),
                            "elapsed_sec": jd.get("elapsed_sec", 0),
                            "eta_sec": jd.get("eta_sec", 0),
                            "transferred_bytes": jd.get("transferred_bytes", 0),
                            "src_size_bytes": jd.get("src_size_bytes", 0),
                            "is_net_fallback": jd.get("is_net_fallback", False),
                            "net_fallback_reason": jd.get("net_fallback_reason", ""),
                            "v_bitrate_in_kbps": jd.get("v_bitrate_in_kbps", 0),
                            "a_bitrate_in_kbps": jd.get("a_bitrate_in_kbps", 0),
                            "premux_applied": jd.get("premux_applied", False),
                            "premux_status": jd.get("premux_status", ""),
                            "step_message": jd.get("step_message"),
                            "hb_task": jd.get("hb_task") or {},
                            "turn": jd.get("turn") or 0,       # připravená úloha čeká na konec téhle (2.20.0-dev.21)
                            "devs": jd.get("devs") or [],          # odchylky od Nastavení (2.16.0-dev.14)
                            "worker_name": self.config["worker_name"],
                            "version": CURRENT_VERSION,
                            "telemetry": st_data,
                            "power_mode_override": self.pending_power_override,
                            "custom_cores_override": self.pending_custom_cores_override,
                            "ui_lang_override": self.pending_lang_override,
                            "is_paused_override": self.pending_pause_override,
                            "is_enabled_override": self.pending_accept_override,
                            "log_lines": new_logs if idx_s == 0 else [],
                            "windows_settings_state": self.get_windows_settings_state() if idx_s == 0 else None
                        },
                        timeout=5
                    )
                    if idx_s == 0:
                        if new_logs and global_log_buffer and not wc.logs_delivered(r):
                            global_log_buffer.requeue(new_logs)
                        logs_sent = True
                    if r.status_code == 200:
                        prog_ok = True
                        rd = r.json()
                        if rd.get("pending_windows_settings"):
                            self.apply_remote_windows_settings(rd.get("pending_windows_settings"))
                        if rd.get("ui_lang"):
                            self.sync_worker_lang(rd.get("ui_lang"))
                        if rd.get("update_now"):
                            self.request_update_now()
                        if rd.get("gpu_retest"):
                            self.gpu_probe.request_retest()
                        self.gpu_probe.set_qsv_low_power(rd.get("qsv_low_power"))
                        if rd.get("update_required") and time.time() >= self.update_blocked_until:
                            self.force_update_check = True
                        if rd.get("is_enabled") is not None:
                            srv_en = bool(rd.get("is_enabled"))
                            if self.pending_accept_override is not None:
                                if srv_en == self.pending_accept_override:
                                    self.pending_accept_override = None
                            elif srv_en != self.accept_jobs:
                                self.accept_jobs = srv_en
                                self.save_tray_prefs()
                                self.update_accept_btn_ui()
                        pm = rd.get("power_mode")
                        self.apply_telemetry_prefs_from_server(rd)
                        if self.pending_power_override and pm == self.pending_power_override:
                            self.pending_power_override = None
                        elif not self.pending_power_override and pm and pm != self.power_mode:
                            self.power_mode = pm
                            self.apply_current_power_state_now()
                            self.log(wc.T('w_power_mode_changed_manager', self.power_mode))
                        if rd.get("custom_cores") is not None:
                            tot_t = int((self.hybrid_cpu or {}).get("total_threads") or (os.cpu_count() or 1))
                            srv_cc = wc.normalize_custom_cores(rd.get("custom_cores"), tot_t)
                            if self.pending_custom_cores_override is not None:
                                if srv_cc == self.pending_custom_cores_override:
                                    self.pending_custom_cores_override = None
                            elif srv_cc and srv_cc != self.custom_cores:
                                self.custom_cores = srv_cc
                                self.config["custom_cores"] = list(srv_cc)
                                self.save_tray_prefs()
                                self.run_in_main_thread(self._refresh_custom_cpu_core_buttons_ui)
                                self.apply_current_power_state_now()
                        srv_paused = bool(rd.get("is_paused", False))
                        if self.pending_pause_override is not None:
                            if srv_paused == self.pending_pause_override:
                                self.pending_pause_override = None
                        else:
                            if jd.get("user_paused") != srv_paused:
                                jd["user_paused"] = srv_paused
                                self._sync_job_suspend_state(jid)
                                self.update_pause_encode_btn_ui()
                                self.refresh_tray_and_window_icon()
                        st = rd.get("status")
                        if st in ["CANCELLED", "REVOKED"]:
                            self.note_cancel_received(jid, st, rd.get("reason"))
                            jd["cancelled"] = True
                            self.force_update_check = True
                            if jd.get("process"):
                                try:
                                    wc.kill_process_tree(jd["process"], wait_s=2.0)
                                except Exception:
                                    pass
                    elif prog_ok is None:
                        prog_ok = False
                except Exception as e:
                    if prog_ok is None:
                        prog_ok = False
                    if idx_s == 0 and not logs_sent and global_log_buffer and wc.request_not_delivered(e):
                        global_log_buffer.requeue(new_logs)
            if prog_ok:
                self._prog_fail_n = 0
                self.set_connection_status(True, mark_checked=True)
            elif prog_ok is False:
                # několik nepovedených hlášení po sobě (~15 s) = Odpojeno; jedno nepovedené nic nemění
                self._prog_fail_n = int(getattr(self, "_prog_fail_n", 0) or 0) + 1
                if self._prog_fail_n >= 3:
                    self.set_connection_status(False, mark_checked=True)
                    self._look_for_manager()

    def flush_logs_now(self, timeout_s: float = 3.0):
        """Před ukončením kvůli aktualizaci odešle zbylé řádky logu hned (audit 2.14.0, nález 8) – jinak by se řádky
        z posledních sekund (nová verze, stahování, zkušební spuštění) nikdy neodeslaly. Nejvýš ~3 s, chyba nevadí."""
        try:
            lines = global_log_buffer.drain(250) if global_log_buffer else []
            if lines:
                api_request("POST", f"{self.config['server_url']}/api/workers/ping",
                            json={"worker_name": self.config["worker_name"], "version": CURRENT_VERSION, "log_lines": lines},
                            timeout=timeout_s, retries=1)
        except Exception:
            pass

    def note_cancel_received(self, job_id, st, reason=None):
        """Řádek „Přijat příkaz ke zrušení z Managera“ jednou na úlohu (2.15) – ať se zrušení dozví z hlášení průběhu,
        nebo z dotazu na stav úlohy (dřív se psal jen v první cestě, v logu pak u většiny zrušení chyběl)."""
        with self.jobs_lock:
            jd = self.active_jobs.get(job_id)
            if not jd or jd.get("cancel_logged"):
                return
            jd["cancel_logged"] = True
        self.log(wc.T('w_id_received_cancellation_command', job_id, st))
        if st == "REVOKED" and reason:
            self.log(wc.T('w_id_job_taken_over', job_id, reason))

    def is_job_cancelled(self, job_id):
        with self.jobs_lock:
            jd = self.active_jobs.get(job_id)
            return bool(not jd or jd.get("cancelled"))

    def is_job_user_paused(self, job_id) -> bool:
        with self.jobs_lock:
            jd = self.active_jobs.get(job_id)
            return bool(jd and jd.get("user_paused"))

    def _premux_clips_no(self, job_id: int, mpls_bytes: bytes, mpls_name: str) -> bool:
        """Klipy titulu podle playlistu spojit nejdou (2.19.0-dev.1) → Pre-Mux se vůbec nespustí, nic se nevybaluje."""
        if wc.premux_clips_kind(mpls_bytes) != "no":
            return False
        self.log(wc.T('w_pm_clips_no', job_id, mpls_name))
        with self.jobs_lock:
            if job_id in self.active_jobs:
                self.active_jobs[job_id]["premux_why"] = {"why": "clips"}
        return True

    def extract_iso_playlist_for_premux(self, job_id: int, iso_path: str, mpls_name: str, job_temp_dir: str, expected_bytes: int = 0, orig_display_name: str = ""):
        sz_b = TOOLS.job_paths(job_id, _tool_globals).get("7z")
        if not sz_b or not mpls_name:
            return "", 0, []

        ext_d = os.path.join(job_temp_dir, "ISO_EXTRACT")
        shutil.rmtree(ext_d, ignore_errors=True)
        os.makedirs(ext_d, exist_ok=True)

        m_clean = mpls_name.strip().upper()
        if not m_clean.endswith(".MPLS"):
            m_clean = f"{int(m_clean):05d}.MPLS" if m_clean.isdigit() else ""
        if not m_clean:
            return "", 0, []

        m_cmd = [
            sz_b, "x", "-y", iso_path, f"-o{ext_d}",
            "-ir!*PLAYLIST/*.mpls", "-ir!*PLAYLIST/*.MPLS",
            "-ir!*CLIPINF/*.clpi", "-ir!*CLIPINF/*.CLPI",
            "-ir!*BDMV/*.bdmv", "-ir!*BDMV/*.BDMV"
        ]
        subprocess.run(m_cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60, creationflags=CREATE_NO_WINDOW)

        ext_mpls_p = wc.resolve_bdmv_mpls_path(ext_d, m_clean, require_stream_dir=False)

        clips, md = [], b""
        if ext_mpls_p and os.path.isfile(ext_mpls_p):
            try:
                with open(ext_mpls_p, "rb") as mf:
                    md = mf.read()
                wc.save_premux_mpls_metadata(job_temp_dir, md, m_clean)
                clips, _ = wc.parse_mpls_header_info(md)
            except Exception:
                pass

        pl_exact_b, u_clips, mb_iso = wc.parse_bluray_iso_mpls_details(iso_path, m_clean, min_valid_bytes=1024 * 1024, sevenzip_bin=sz_b)
        if mb_iso and not (ext_mpls_p and os.path.isfile(ext_mpls_p)):
            wc.save_premux_mpls_metadata(job_temp_dir, mb_iso, m_clean)
        if not clips:
            clips = u_clips

        if not clips or self._premux_clips_no(job_id, md or mb_iso, m_clean):
            shutil.rmtree(ext_d, ignore_errors=True)
            return "", 0, []

        unique_clips = sorted(set(clips))
        inc_args = []
        for cid in unique_clips:
            inc_args.extend([f"-ir!*STREAM/{cid}.m2ts", f"-ir!*STREAM/{cid}.M2TS", f"-ir!*{cid}.m2ts", f"-ir!*{cid}.M2TS"])

        target_b = pl_exact_b if pl_exact_b > 0 else expected_bytes
        d_title = f"[PRE-MUX 1/2] {orig_display_name or os.path.basename(iso_path)}"
        self.update_job_ui(job_id, "premux1")
        self.log(wc.T('w_id_extracting_playlist_clips', job_id, d_title, m_clean, len(clips)))
        s_cmd = [sz_b, "x", "-y", "-bsp1", iso_path, f"-o{ext_d}"] + inc_args
        proc = subprocess.Popen(s_cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace", creationflags=CREATE_NO_WINDOW | BELOW_NORMAL_PRIORITY_CLASS)
        with self.jobs_lock:
            if job_id in self.active_jobs:
                self.active_jobs[job_id]["process"] = proc
                self.active_jobs[job_id]["step_message"] = wc.T('w_pre_mux_1_2')
                if target_b > 0:
                    self.active_jobs[job_id]["src_size_bytes"] = target_b

        last_7z_ui = [0.0, -1, 0.0]

        def _is_canc(rem_chk: bool) -> bool:
            if not self.is_running or self.is_job_cancelled(job_id):
                return True
            if rem_chk and self.check_job_status(job_id) in ["CANCELLED", "REVOKED"]:
                return True
            return False

        def _on_7z_prog(pct, spd, cur_b, tot_b, elap_s, now_t):
            with self.jobs_lock:
                if job_id in self.active_jobs:
                    self.active_jobs[job_id]["progress"] = round(pct, 1)
                    self.active_jobs[job_id]["speed_mbps"] = round(spd, 2)
                    self.active_jobs[job_id]["transferred_bytes"] = cur_b
                    if tot_b > 0:
                        self.active_jobs[job_id]["src_size_bytes"] = tot_b
                    self.active_jobs[job_id]["elapsed_sec"] = elap_s
                    self.active_jobs[job_id]["step_message"] = wc.T('w_pre_mux_1_2')
            if now_t - last_7z_ui[0] > 0.8:
                self.update_job_ui(job_id, "premux1", pct, speed=spd, done_b=cur_b, total_b=tot_b, elapsed=elap_s)
                last_7z_ui[0] = now_t
            if int(pct) >= last_7z_ui[1] + 10 and now_t - last_7z_ui[2] > 8.0:
                self.log(wc.T('w_pre_mux_1_2_2', job_id, f'{pct:.1f}', f'{spd:.1f}', f'{cur_b / 1024 ** 3:.1f}'))
                last_7z_ui[1] = int(pct)
                last_7z_ui[2] = now_t

        rc_7z = wc.run_7z_extract_with_disk_progress(proc, ext_d, unique_clips, target_b, _is_canc, _on_7z_prog)

        # 2.16.0-dev.14 (V6): kontrola podle přesné velikosti každého klipu z obrazu disku – bez dolní meze (hlavní
        # playlist může mít vedle filmu i jednosekundový klip o velikosti 30 kB); chybějící klip se vybalí ještě jednou
        exp_sizes = wc.iso_clip_sizes(sz_b, iso_path, unique_clips)
        clip_file_map, bad_clips = wc.check_extracted_clips(ext_d, unique_clips, exp_sizes)
        if bad_clips and not _is_canc(False):
            self.log(wc.T('w_id_iso_clips_retry', job_id, rc_7z, ", ".join(bad_clips)))
            r_args = []
            for cid in bad_clips:
                r_args.extend([f"-ir!*STREAM/{cid}.m2ts", f"-ir!*STREAM/{cid}.M2TS"])
            proc = subprocess.Popen([sz_b, "x", "-y", "-bsp1", iso_path, f"-o{ext_d}"] + r_args, stdout=subprocess.PIPE,
                                    stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace",
                                    creationflags=CREATE_NO_WINDOW | BELOW_NORMAL_PRIORITY_CLASS)
            with self.jobs_lock:
                if job_id in self.active_jobs:
                    self.active_jobs[job_id]["process"] = proc
            rc_7z = wc.run_7z_extract_with_disk_progress(proc, ext_d, bad_clips, sum(exp_sizes.get(c, 0) for c in bad_clips),
                                                         _is_canc, _on_7z_prog)
            clip_file_map, bad_clips = wc.check_extracted_clips(ext_d, unique_clips, exp_sizes)

        ordered_clip_files = [clip_file_map[cid] for cid in clips if cid in clip_file_map]
        ext_b = sum(os.path.getsize(fp) for fp in ordered_clip_files if os.path.isfile(fp))

        ref_pl_bytes = pl_exact_b if pl_exact_b > 0 else 0
        if bad_clips or len(ordered_clip_files) < len(clips) or (not exp_sizes and ref_pl_bytes > 0 and ext_b < ref_pl_bytes * 0.90):
            n_ok = len(unique_clips) - len(bad_clips)
            self.log(wc.T('w_id_iso_extraction_integrity', job_id, n_ok, len(unique_clips), f'{ext_b / 1024 ** 3:.2f}'))
            self.log(wc.T('w_id_iso_clips_rc', job_id, rc_7z, ", ".join(bad_clips) or "-"))
            with self.jobs_lock:
                if job_id in self.active_jobs:
                    self.active_jobs[job_id]["premux_why"] = {"why": "iso_check", "n": n_ok, "m": len(unique_clips)}
            shutil.rmtree(ext_d, ignore_errors=True)
            return "", 0, []

        verified_mpls_p = wc.resolve_bdmv_mpls_path(ext_d, m_clean, require_stream_dir=True) or ext_mpls_p
        return (verified_mpls_p if (verified_mpls_p and os.path.isfile(verified_mpls_p)) else ""), ext_b, ordered_clip_files

    def _run_mkvmerge_process_with_progress(self, job_id: int, mm_cmd: list, p_out: str, expected_bytes: int, d_title: str, errors: list = None) -> int:
        mm_p = subprocess.Popen(
            mm_cmd,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            universal_newlines=True, encoding="utf-8", errors="replace",
            creationflags=CREATE_NO_WINDOW | BELOW_NORMAL_PRIORITY_CLASS
        )

        with self.jobs_lock:
            if job_id in self.active_jobs:
                self.active_jobs[job_id]["process"] = mm_p
                self.active_jobs[job_id]["progress"] = 0.0
                self.active_jobs[job_id]["transferred_bytes"] = 0
                self.active_jobs[job_id]["step_message"] = wc.T('w_pre_mux_2_2')

        last_mm_ui = [0.0, -1, 0.0]

        def _is_canc(rem_chk: bool) -> bool:
            if not self.is_running or self.is_job_cancelled(job_id):
                return True
            if rem_chk and self.check_job_status(job_id) in ["CANCELLED", "REVOKED"]:
                return True
            return False

        def _on_mm_prog(pct, spd, cur_b, tot_b, elap_s, now_t):
            with self.jobs_lock:
                if job_id in self.active_jobs:
                    self.active_jobs[job_id]["progress"] = round(pct, 1)
                    self.active_jobs[job_id]["speed_mbps"] = round(spd, 2)
                    self.active_jobs[job_id]["transferred_bytes"] = cur_b
                    if tot_b > 0:
                        self.active_jobs[job_id]["src_size_bytes"] = tot_b
                    self.active_jobs[job_id]["elapsed_sec"] = elap_s
                    self.active_jobs[job_id]["step_message"] = wc.T('w_pre_mux_2_2')
            if now_t - last_mm_ui[0] > 0.8:
                self.update_job_ui(job_id, "premux2", pct, speed=spd, done_b=cur_b, total_b=tot_b, elapsed=elap_s)
                last_mm_ui[0] = now_t
            if int(pct) >= last_mm_ui[1] + 10 and now_t - last_mm_ui[2] > 8.0:
                self.log(wc.T('w_pre_mux_2_2_2', job_id, f'{pct:.1f}', f'{spd:.1f}', f'{cur_b / 1024 ** 3:.1f}'))
                last_mm_ui[1] = int(pct)
                last_mm_ui[2] = now_t

        return wc.run_mkvmerge_with_disk_progress(mm_p, p_out, expected_bytes, _is_canc, _on_mm_prog, errors)

    def run_local_mkvmerge_premux(self, job_id: int, orig_source: str, mpls_name: str, job_temp_dir: str, expected_src_bytes: int = 0, orig_display_name: str = "", job_dur_s: float = 0.0, allow_raw_m2ts_fallback: bool = True) -> str:
        jt = TOOLS.job_paths(job_id, _tool_globals)
        mm_b = jt.get("mkvmerge")
        if not mm_b:
            return ""

        m_lbl = orig_display_name or os.path.basename(orig_source.rstrip("\\/"))
        d_title = f"[PRE-MUX 2/2] {m_lbl}"

        try:
            api_request("POST", f"{self.config['server_url']}/api/jobs/{job_id}/premux", timeout=5)
        except Exception:
            pass

        t_in = None
        playlist_clips_bytes = 0
        extracted_clips = []
        iso_clean_d = os.path.join(job_temp_dir, "ISO_EXTRACT")

        if os.path.isfile(orig_source) and orig_source.lower().endswith(".iso") and mpls_name:
            t_in, playlist_clips_bytes, extracted_clips = self.extract_iso_playlist_for_premux(job_id, orig_source, mpls_name, job_temp_dir, expected_bytes=expected_src_bytes, orig_display_name=m_lbl)
        elif os.path.isdir(orig_source):
            if not mpls_name:
                det_m, _, _, _ = wc.find_matching_mpls_in_bdmv(orig_source, target_duration_sec=job_dur_s)
                if det_m:
                    mpls_name = det_m
                    self.log(wc.T('w_id_automatically_resolved_matching', job_id, mpls_name))
            if mpls_name:
                t_in = wc.resolve_bdmv_mpls_path(orig_source, mpls_name, require_stream_dir=True) or wc.resolve_bdmv_mpls_path(orig_source, mpls_name, require_stream_dir=False)
                if t_in and os.path.isfile(t_in):
                    try:
                        with open(t_in, "rb") as mf:
                            mb = mf.read()
                        if self._premux_clips_no(job_id, mb, os.path.basename(t_in)):
                            return ""
                        wc.save_premux_mpls_metadata(job_temp_dir, mb, mpls_name.strip().upper())
                        clips, _ = wc.parse_mpls_header_info(mb)
                        sd = os.path.join(os.path.dirname(os.path.dirname(t_in)), "STREAM")
                        if clips and os.path.isdir(sd):
                            for cid in clips:
                                for ec in (".m2ts", ".M2TS"):
                                    cfp = os.path.join(sd, cid + ec)
                                    if os.path.isfile(cfp):
                                        playlist_clips_bytes += os.path.getsize(cfp)
                                        extracted_clips.append(cfp)
                                        break
                    except Exception:
                        pass

        if extracted_clips:
            try:
                largest_clip = max(extracted_clips, key=lambda p: os.path.getsize(p) if os.path.isfile(p) else 0)
                vp_m2ts, ap_m2ts = wc.probe_media_bitrates(largest_clip, ffprobe_bin=jt.get("ffprobe"))
                if len(extracted_clips) > 1 and job_dur_s > 60.0 and playlist_clips_bytes > 100 * 1024 * 1024:
                    vp_m2ts = wc.reconcile_disc_video_bitrate(playlist_clips_bytes, job_dur_s, vp_m2ts, ap_m2ts)
                with self.jobs_lock:
                    if job_id in self.active_jobs:
                        if playlist_clips_bytes > 0:
                            self.active_jobs[job_id]["src_size_bytes"] = playlist_clips_bytes
                        if vp_m2ts > 0 and vp_m2ts != 2500:
                            self.active_jobs[job_id]["v_bitrate_in_kbps"] = vp_m2ts
                        if ap_m2ts > 0:
                            self.active_jobs[job_id]["a_bitrate_in_kbps"] = ap_m2ts
            except Exception:
                pass

        if not t_in or not os.path.isfile(t_in):
            shutil.rmtree(iso_clean_d, ignore_errors=True)
            return ""

        ref_b = playlist_clips_bytes if playlist_clips_bytes > 0 else expected_src_bytes
        p_out = os.path.join(job_temp_dir, "premux_source.mkv")
        self.update_job_ui(job_id, "premux2")
        self.log(wc.T('w_id_starting_mkvmerge_premux', job_id, d_title, os.path.basename(t_in), len(extracted_clips) or 1))
        mm_err, why, rc = [], "", 2
        # klip bez zvuku před filmem (2.19.0-dev.1): mkvmerge by playlist odmítl, klipy se rovnou spojí jinak
        film = bool(extracted_clips and allow_raw_m2ts_fallback and wc.premux_file_kind(t_in) == "film")
        if not film:
            rc = self._run_mkvmerge_process_with_progress(job_id, [mm_b, "--gui-mode", "-o", p_out, t_in], p_out, ref_b, d_title, mm_err)

        if self.is_job_cancelled(job_id):
            shutil.rmtree(iso_clean_d, ignore_errors=True)
            raise InterruptedError("Cancelled")

        if rc not in (0, 1) and extracted_clips and allow_raw_m2ts_fallback:
            try:
                if os.path.isfile(p_out):
                    os.remove(p_out)
            except Exception:
                pass
            free_gb_pre = wc.get_disk_free_gb(os.path.dirname(p_out))
            if free_gb_pre >= 0 and free_gb_pre < 2.0:
                self.log(f"ID {job_id}: Pre-Mux raw M2TS fallback skipped (low temp disk space: {free_gb_pre:.1f} GB)")
            else:
                # 2.16.0-dev.18: skutečný důvod do logu; krátký klip s jiným formátem (1 s s PCM za dílem s DTS-HD MA) Pre-Mux nezastaví
                if not film:
                    self.log(wc.T('w_pm_playlist_err', job_id, rc, wc.mkvmerge_error_text(mm_err)))
                jn = wc.premux_join_clips(mm_b, t_in, extracted_clips, p_out, job_temp_dir, jt.get("ffprobe"))
                for k_n, a_n in jn["notes"]:
                    self.log(wc.T(k_n, job_id, *a_n))
                why = "clips" if film and not jn["cmd"] else jn["why"]
                if jn["cmd"]:
                    if not film:
                        self.log(wc.T('w_id_mkvmerge_mpls_returned', job_id, d_title, rc, len(extracted_clips)))
                    mm_err = []
                    rc = self._run_mkvmerge_process_with_progress(job_id, jn["cmd"], p_out, ref_b, d_title, mm_err)
                    if rc not in (0, 1) and mm_err:
                        self.log(wc.T('w_pm_playlist_err', job_id, rc, wc.mkvmerge_error_text(mm_err)))
                    elif rc in (0, 1) and not wc.premux_join_in_sync(jn, p_out, jt.get("ffprobe")):
                        rc, why = 2, "clips"
                        self.log(wc.T('w_pm_join_out_of_sync', job_id))

        shutil.rmtree(iso_clean_d, ignore_errors=True)

        if self.is_job_cancelled(job_id):
            raise InterruptedError("Cancelled")

        if rc in (0, 1) and os.path.isfile(p_out):
            osz = os.path.getsize(p_out)
            if osz > 5 * 1024 * 1024 and (ref_b <= 0 or osz >= ref_b * 0.70):
                self.log(wc.T('w_id_completed_verified_gb', job_id, d_title, f'{osz / 1024 ** 3:.2f}'))
                return p_out
            self.log(wc.T('w_id_pre_mux_output', job_id, f'{osz / 1024 ** 3:.2f}', f'{ref_b / 1024 ** 3:.2f}'))
            try:
                os.remove(p_out)
            except Exception:
                pass
            return ""

        try:
            if os.path.isfile(p_out):
                os.remove(p_out)
        except Exception:
            pass
        self.log(wc.T('w_id_mkvmerge_pre_mux', job_id, rc))
        with self.jobs_lock:
            if job_id in self.active_jobs:
                self.active_jobs[job_id]["premux_why"] = {"why": "clips"} if why == "clips" else {
                    "why": "mkvmerge", "rc": rc, "keep": int(wc.mkvmerge_error_is_lasting(mm_err))}      # keep: příště to nezkoušet
        return ""
    def worker_loop(self):
        l_clean = time.time()
        l_upd = 0
        l_diag = time.time()
        upd_pend = False
        upd_target = ""

        while self.is_running:
            try:
                ct = time.time()
                if ct - l_diag > 60:
                    self.collect_diagnostics()
                    l_diag = ct
                if self._ota_clear_at and ct >= self._ota_clear_at:
                    self._ota_clear_at = 0.0
                    wc.clear_ota_attempt(APP_ROOT_PATH)   # nová verze běží 5 min – záznam o pokusu už netřeba

                with self.jobs_lock:
                    act_cnt = len(self.active_jobs)
                held_ids = self.get_held_job_ids()

                if ct - l_clean > 300:
                    if act_cnt == 0 and self.uploading_held_job_id is None:
                        self.cleanup_temp_dir()
                    self.perform_storage_handshake(force_log=False)
                    l_clean = ct

                if self.force_update_check or (ct - l_upd > 30):
                    self.force_update_check = False
                    try:
                        rv = api_request("GET", f"{self.config['server_url']}/api/update/version", timeout=5)
                        if rv.status_code == 200:
                            # Bod 8.36: spojení i z kontroly verze – worker, který čeká s aktualizací na konec převodu,
                            # se na další úlohu neptá, a okno pak hodiny ukazovalo „Odpojeno“
                            if not self.manager_reachable:
                                self.manager_reachable = True
                                wc.sync_locales_from_manager(self.config.get("server_url"), self.log)
                                self.log(wc.T('w_connection_hb_cluster_manager', self.config['server_url']))
                                threading.Thread(target=self.perform_storage_handshake, kwargs={"force_log": False}, daemon=True).start()
                            self.set_connection_status(True, mark_checked=True)
                            vd = rv.json()
                            if vd.get("ui_lang"):
                                self.sync_worker_lang(vd.get("ui_lang"))
                            lv = vd.get("version")
                            self.manager_version = str(lv or "")
                            self.remote_binary_gen = vd.get("binary_generation")
                            self.remote_win_binaries = (vd.get("binaries") or {}).get("windows")
                            if lv and lv != CURRENT_VERSION:
                                upd_pend = True
                                upd_target = self.update_target = str(lv)
                    except Exception:
                        pass
                    if self.remote_win_binaries:
                        sync_and_resolve_binaries(   # nová sada se stáhne i během převodů (běžící převody mají svou složku)
                            self.config["server_url"], allow_download=True,
                            allow_launcher_update=(act_cnt == 0), win_manifest=self.remote_win_binaries,
                            remote_gen=self.remote_binary_gen, log_fn=self.log
                        )
                        self.collect_diagnostics()
                    if ct - getattr(self, "_last_pkg_sync", 0) > 600:
                        # Ostatní soubory balíčku (ikona, .bat, README, certifikát) – podle otisku, kdykoliv.
                        self._last_pkg_sync = ct
                        try:
                            wc.sync_windows_package_files(self.config["server_url"], os.path.dirname(os.path.abspath(__file__)), api_request, log_fn=self.log)
                        except Exception:
                            pass
                    l_upd = ct

                if upd_pend and time.time() < self.update_blocked_until:
                    upd_pend = False
                if not upd_pend:
                    self.update_waiting = False

                if upd_pend:
                    with self.held_lock:
                        can_start_upd = (act_cnt == 0 and self.uploading_held_job_id is None)
                        if can_start_upd:
                            self.update_in_progress = True
                        self.update_waiting = not can_start_upd
                    if can_start_upd:
                        try:
                            self.log(wc.T('w_new_version_detected_server'))
                            sp = os.path.abspath(__file__)
                            sd = os.path.dirname(sp)
                            # O1: nová verze se stáhne podle manifestu, zkusmo načte (--selftest) a připraví se
                            # *.tmp + zálohy *.prev; update_worker.bat ji spustí a když do 2 min nenaběhne, vrátí starou.
                            res = wc.stage_windows_update(self.config['server_url'], sd, sp, api_request, CURRENT_VERSION,
                                                          selftest_fn=run_ota_selftest, log_fn=self.log)
                            if res.get("ok"):
                                svc_r = getattr(self, "svc_runner", None)
                                try:
                                    # AUD-2.5b (2.16.0-dev.17): běžící servisní úloha (sken, náhledy) se před ukončením
                                    # vrátí Manageru a uklidí – po vypnutí Job Objectu by HandBrakeCLI / FFmpeg běžel dál
                                    if svc_r is not None and not svc_r.stop(wait_s=15):
                                        self.log(wc.T('w_update_svc_still_running'))
                                    wc.flush_held_jobs_metadata(self.held_jobs, self.held_lock, LOCAL_TEMP_DIR)
                                    ota_win_state = self.get_current_window_state_for_ota()
                                    self.config["ota_restore_window_state"] = ota_win_state
                                    self._atomic_save_config()
                                    self._remove_own_ipc_state_file()
                                    bp = os.path.join(sd, "update_worker.bat")
                                    with open(bp, "w", encoding="utf-8", newline="") as b:
                                        b.write(wc.build_windows_update_bat(sd, sp, sys.executable, ota_win_state))

                                    if hasattr(self, "tray_icon"):
                                        self.tray_icon.remove()
                                    # Job Object: vypnout KILL_ON_JOB_CLOSE, jinak by Windows update skript
                                    # ukončil spolu s tímto procesem.
                                    wc.release_windows_kill_on_close_job()
                                    subprocess.Popen(["cmd.exe", "/c", bp], cwd=sd, creationflags=CREATE_NO_WINDOW)
                                    self.log(wc.T('w_both_files_worker_core'))
                                    self.is_running = False
                                    self.flush_logs_now()
                                    os._exit(0)
                                except Exception as e:
                                    self.log(f"Error starting update_worker.bat: {e}")
                                    if svc_r is not None and self.is_running:
                                        svc_r.start()          # aktualizace se nespustila – servisní úlohy běží dál
                                    wc.clear_ota_attempt(sd)
                                    for _n in wc.OTA_FILES_WINDOWS:
                                        try:
                                            os.remove(os.path.join(sd, _n + ".tmp"))
                                        except OSError:
                                            pass
                                    nxt = self.note_update_failure(res.get("target") or upd_target, "error", 300, str(e))
                                    self.log(wc.T('w_update_win_failed', "bat", str(e)[:120], wc.fmt_retry_time(nxt)))
                                    upd_pend = False
                                    time.sleep(10)
                                    continue
                            else:
                                rsn = str(res.get("reason") or "error")
                                upd_pend = False
                                if rsn == "same":
                                    self.update_blocked_until = time.time() + 60
                                else:
                                    nxt = self.note_update_failure(res.get("target") or upd_target, rsn, 300, res.get("detail") or "")
                                    if rsn == "selftest_failed":
                                        self.log(wc.T('w_update_selftest_failed', res.get("target") or "?", res.get("detail") or "?", wc.fmt_retry_time(nxt)))
                                    else:
                                        self.log(wc.T('w_update_win_failed', rsn, res.get("detail") or "", wc.fmt_retry_time(nxt)))
                                time.sleep(10)
                                continue
                        finally:
                            if self.is_running:
                                self.update_in_progress = False
                                wc.set_ota_progress()        # aktualizace se nespustila – ve Frontě Manageru už neběží
                    else:
                        time.sleep(5)
                        continue

                if not self.accept_jobs:
                    time.sleep(5)
                    continue

                st_data = self.sample_telemetry()
                with self.jobs_lock:
                    r_ids = list(self.active_jobs.keys())
                prms = {
                    "worker_name": self.config["worker_name"],
                    "version": CURRENT_VERSION,
                    "running": json.dumps(r_ids),
                    "held": json.dumps(held_ids),
                    "telemetry": json.dumps(st_data),
                    "storage_ok": "true" if self.storage_ready() else "false"
                }
                if time.time() < self.update_blocked_until:
                    prms["update_blocked"] = "true"
                if self.pending_power_override:
                    prms["power_mode_override"] = self.pending_power_override
                if self.pending_custom_cores_override is not None:
                    prms["custom_cores_override"] = json.dumps(self.pending_custom_cores_override)
                if self.pending_lang_override:
                    prms["ui_lang_override"] = self.pending_lang_override
                if self.pending_accept_override is not None:
                    prms["is_enabled_override"] = self.pending_accept_override

                resp = api_request("GET", f"{self.config['server_url']}/api/jobs/next", params=prms, timeout=20)
                if resp.status_code == 200:
                    if not self.manager_reachable:
                        self.manager_reachable = True
                        wc.sync_locales_from_manager(self.config.get("server_url"), self.log)
                        self.log(wc.T('w_connection_hb_cluster_manager', self.config['server_url']))
                        threading.Thread(target=self.perform_storage_handshake, kwargs={"force_log": False}, daemon=True).start()
                    self.set_connection_status(True, mark_checked=True)
                    self._note_manager_url()
                    d = resp.json()
                    if d.get("pending_windows_settings"):
                        self.apply_remote_windows_settings(d.get("pending_windows_settings"))
                    if d.get("cleanup_held_job_ids"):
                        self.discard_held_jobs_by_ids(d.get("cleanup_held_job_ids"), d.get("handed_to"))
                    if d.get("ui_lang"):
                        self.sync_worker_lang(d.get("ui_lang"))
                    if d.get("update_now"):
                        self.request_update_now()
                    if d.get("gpu_retest"):
                        self.gpu_probe.request_retest()
                    self.gpu_probe.set_qsv_low_power(d.get("qsv_low_power"))   # test grafiky jako úlohy (2.15)
                    if d.get("update_required") and time.time() >= self.update_blocked_until:
                        upd_pend = True
                        upd_target = self.update_target = str(d.get("target_version") or upd_target)
                        continue
                    if d.get("is_enabled") is not None:
                        srv_en = bool(d.get("is_enabled"))
                        if self.pending_accept_override is not None:
                            if srv_en == self.pending_accept_override:
                                self.pending_accept_override = None
                        elif srv_en != self.accept_jobs:
                            self.accept_jobs = srv_en
                            self.save_tray_prefs()
                            self.update_accept_btn_ui()
                    rg = d.get("binary_generation")
                    if rg and int(rg) != TOOLS.current_gen():
                        self.force_update_check = True   # „Stáhnout znovu“ na Manageru → hned čerstvé nástroje (nová složka)
                    pm = d.get("power_mode")
                    self.apply_telemetry_prefs_from_server(d)
                    if self.pending_power_override and pm == self.pending_power_override:
                        self.pending_power_override = None
                    elif not self.pending_power_override and pm and pm != self.power_mode:
                        self.power_mode = pm
                        self.apply_current_power_state_now()
                        self.log(wc.T('w_power_mode_changed_manager', self.power_mode))
                    if d.get("custom_cores") is not None:
                        tot_t = int((self.hybrid_cpu or {}).get("total_threads") or (os.cpu_count() or 1))
                        srv_cc = wc.normalize_custom_cores(d.get("custom_cores"), tot_t)
                        if self.pending_custom_cores_override is not None:
                            if srv_cc == self.pending_custom_cores_override:
                                self.pending_custom_cores_override = None
                        elif srv_cc and srv_cc != self.custom_cores:
                            self.custom_cores = srv_cc
                            self.config["custom_cores"] = list(srv_cc)
                            self.save_tray_prefs()
                            self.run_in_main_thread(self._refresh_custom_cpu_core_buttons_ui)
                            self.apply_current_power_state_now()
                    if d.get("job_id"):
                        if not self.storage_ready():
                            # zadaná složka mezitím přestala být dostupná -> novou úlohu nepřijímat
                            jid_rej = d["job_id"]
                            try:
                                api_request("POST", f"{self.config['server_url']}/api/jobs/{jid_rej}/cancel", json={"worker_name": self.config["worker_name"], "reason": "Storage unreachable"}, timeout=5)
                            except Exception:
                                pass
                            continue
                        jid = d["job_id"]
                        self.log(wc.T('w_acquired_job_id_preparing', jid))

                        with self.jobs_lock:
                            self.active_jobs[jid] = {
                                "hw_enc": wc.job_hw_encoder_name(d.get("payload")),
                                "progress": 0.0, "fps_current": 0.0, "fps_avg": 0.0, "speed_mbps": 0.0,
                                "elapsed_sec": 0, "eta_sec": 0, "transferred_bytes": 0, "src_size_bytes": 0,
                                "is_net_fallback": False, "net_fallback_reason": "",
                                "v_bitrate_in_kbps": 0, "a_bitrate_in_kbps": 0,
                                "premux_applied": False, "premux_status": "", "step_message": None,
                                "process": None, "cancelled": False, "user_paused": False, "disk_paused": False, "start_after": d.get("start_after"),
                                "pause_guard_state": {"suspended": False, "reason": "", "lock": threading.Lock()}
                            }
                        self.update_pause_encode_btn_ui()

                        t = threading.Thread(
                            target=self.run_job_thread,
                            args=(
                                jid, d["payload"], d.get("verified_rel_source", ""), d.get("use_local_temp", True),
                                d.get("staging_mode", "Nikdy"), wc.resolve_ass_srt_mode(d),
                                d.get("auto_clean_empty_subs", True), d.get("auto_extract_forced_subs", False),
                                d.get("write_mkv_stats", True), d.get("lpcm_passthru", True),
                                d.get("smart_premux", False), d.get("ineffective_action", "both"),
                                d.get("ineffective_prefix", "[HIGHER_BITRATE]_"), d.get("ineffective_subfolder", "_HIGHER_BITRATE_THAN_SOURCE"),
                                str(d.get("burn_in_mode") or "separate"),
                                str(d.get("dts_hd_mode") or "keep_both"),
                                d.get("encoding_tags") if isinstance(d.get("encoding_tags"), dict) else None,
                                wc.job_out_dir(d, d["payload"]), bool(d.get("audio_gap_fill"))
                            ),
                            daemon=True
                        )
                        t.start()
                        time.sleep(1)
                        continue
                else:
                    self.set_connection_status(False, mark_checked=True)

            except Exception:
                lost = wc.MGR_UPDATE.lost_text(self.config.get('server_url'), self.manager_reachable)
                self.manager_reachable = False
                if lost:
                    self.log(lost)
                self.set_connection_status(False, mark_checked=True)
                self._look_for_manager()
            time.sleep(5)

    def check_job_status(self, job_id):
        if self.is_job_cancelled(job_id):
            return "CANCELLED"
        try:
            r = api_request("GET", f"{self.config['server_url']}/api/jobs/{job_id}/status", params={"worker_name": self.config["worker_name"]}, timeout=5)
            if r.status_code == 200:
                sd = r.json()
                if sd.get("ui_lang"):
                    self.sync_worker_lang(sd.get("ui_lang"))
                st = sd.get("status")
                srv_p = bool(sd.get("is_paused", False))
                pause_changed = False
                with self.jobs_lock:
                    if job_id in self.active_jobs:
                        if self.pending_pause_override is not None:
                            if srv_p == self.pending_pause_override:
                                self.pending_pause_override = None
                        else:
                            if self.active_jobs[job_id].get("user_paused") != srv_p:
                                self.active_jobs[job_id]["user_paused"] = srv_p
                                pause_changed = True
                if st in ["CANCELLED", "REVOKED"]:
                    self.note_cancel_received(job_id, st, sd.get("reason"))
                    with self.jobs_lock:
                        if job_id in self.active_jobs:
                            self.active_jobs[job_id]["cancelled"] = True
                if pause_changed:
                    self._sync_job_suspend_state(job_id)
                    self.update_pause_encode_btn_ui()
                    self.refresh_tray_and_window_icon()
                return st
        except Exception:
            pass
        return "IN_PROGRESS"

    def run_job_thread(self, job_id, *args, **kwargs):
        """Vlákno převodu: převod si na celou dobu zamkne nástroje, se kterými začal (2.15.0-dev.7) – když mezitím
        přijde nová sada, doběhne s nimi ve všech krocích; další převody už poběží s novou sadou."""
        TOOLS.acquire(job_id, _tool_globals)
        try:
            return self.process_job_thread(job_id, *args, **kwargs)
        finally:
            TOOLS.release(job_id)

    def process_job_thread(
        self, job_id, payload, verified_rel_source, use_local_write, staging_mode, convert_ass,
        auto_clean_empty_subs, auto_extract_forced_subs, write_mkv_stats,
        lpcm_passthru, smart_premux, ineffective_action="both",
        ineffective_prefix="[HIGHER_BITRATE]_", ineffective_subfolder="_HIGHER_BITRATE_THAN_SOURCE",
        burn_in_mode="separate", dts_hd_mode="keep_both", encoding_tags=None, out_parts=None, payload_gap_fill=False
    ):
        out_parts = [x for x in (out_parts or []) if x]   # složka výstupu z Nových úloh (2.16.0-dev.5): film s bonusy
        jt = TOOLS.job_paths(job_id, _tool_globals)   # nástroje, se kterými převod začal (všechny kroky z jedné sady)
        hb_p = None
        t0 = time.time()
        j_tmp = os.path.join(LOCAL_TEMP_DIR, f"job_{job_id}")
        pm_done = False
        bd_pl_checked, bd_title_fix = False, 0    # ověření playlistu Blu-ray (jednou na úlohu; oprava čísla titulu)
        pm_stat = ""
        keep_temp_for_disk_hold = False
        use_relay_mode = False           # výsledek odejde přes Manager
        src_relay = False                # zdroj přišel přes Manager (leží v Temp, nikam dál se nekopíruje)
        iso_own = ""                     # ISO, které HandBrake neotevře – titul se z něj vybalí do Temp (2.17.0-dev.8)
        shared_src_e = None          # sdílená kopie zdroje (2.15, D-1) – na konci úlohy se pustí
        encode_completed_ok = False
        saved_meta_obj = None
        w_dest = ""
        orig_d = ""
        tmp_orig_d = net_src = ""        # net_src = zdroj čtený ze sdílené složky
        src_sz = 0
        v_in = 0
        a_in = 0

        with self.jobs_lock:
            prev_jd = self.active_jobs.get(job_id) or {}
            pause_guard_state = prev_jd.get("pause_guard_state") or {"suspended": False, "reason": "", "lock": threading.Lock()}
            self.active_jobs[job_id] = {
                "hw_enc": wc.job_hw_encoder_name(payload),
                "progress": 0.0, "fps_current": 0.0, "fps_avg": 0.0, "speed_mbps": 0.0,
                "elapsed_sec": 0, "eta_sec": 0, "transferred_bytes": 0, "src_size_bytes": 0,
                "is_net_fallback": False, "net_fallback_reason": "",
                "v_bitrate_in_kbps": 0, "a_bitrate_in_kbps": 0,
                "premux_applied": False, "premux_status": "", "step_message": None,
                "process": None,
                "cancelled": bool(prev_jd.get("cancelled", False)),
                "user_paused": bool(prev_jd.get("user_paused", False)),
                "disk_paused": False, "start_after": prev_jd.get("start_after"),
                "pause_guard_state": pause_guard_state
            }
        if self.is_job_cancelled(job_id):
            with self.jobs_lock:
                self.active_jobs.pop(job_id, None)
            self.update_pause_encode_btn_ui()
            self.refresh_tray_and_window_icon()
            return
        self.update_pause_encode_btn_ui()
        self.set_job_info(job_id, payload, verified_rel_source)
        self.update_job_ui(job_id, "load")
        self.refresh_tray_and_window_icon()

        def _check_cancel(remote_check: bool) -> bool:
            if not self.is_running or self.is_job_cancelled(job_id):
                return True
            if remote_check and self.check_job_status(job_id) in ["CANCELLED", "REVOKED"]:
                return True
            return False

        def _note_phase(name: str):
            try:
                api_request("POST", f"{self.config['server_url']}/api/jobs/{job_id}/{name}", timeout=5)
            except Exception:
                pass

        try:
            os.makedirs(j_tmp, exist_ok=True)
            it = payload[0] if (isinstance(payload, list) and len(payload) > 0) else payload
            if not isinstance(it, dict):
                it = {}
            job_node = copy.deepcopy(it.get("Task") or it.get("Job") or it)
            if not isinstance(job_node, dict):
                job_node = {}

            sv = job_node.get("Source", "")
            r_src = str(sv.get("Path", "")) if isinstance(sv, dict) else str(sv)
            if not r_src and isinstance(it.get("Title"), dict) and it["Title"].get("Path"):
                r_src = str(it["Title"]["Path"])
            if not r_src and isinstance(it.get("uiSettings"), dict):
                r_src = str(it["uiSettings"].get("source") or "")
            self.recheck_shares()
            by_mgr = self.shares.relay(0)                         # složku Inputs worker delší dobu nevidí
            orig_s = self.resolve_worker_source_path(r_src, verified_rel_source)
            orig_disp = os.path.basename((orig_s or r_src).replace("\\", "/").rstrip("/")) or f"Job_{job_id}"

            if not by_mgr and orig_s and orig_s.startswith("\\\\") and not os.path.exists(orig_s):
                self.ensure_smb_shares_connected()

            net_src = orig_s
            if by_mgr or not orig_s or not os.path.exists(orig_s):
                net_src = ""                                      # zdroj přijde přes Manager, sdílená složka se nečte
                self.log(wc.T('w_id_source_not_locally', job_id, orig_s) if self.shares_set()[0] else wc.T('w_id_source_by_manager', job_id))
                self.update_job_ui(job_id, "relay")
                try:
                    api_request("POST", f"{self.config['server_url']}/api/jobs/{job_id}/staging", timeout=5)
                except Exception:
                    pass
                relay_s_dir = os.path.join(j_tmp, "SOURCE")
                last_rel_ui = [0.0, -1, 0.0]

                def _on_rel_dl(prog, spd, copied_b, elap_s, now_t):
                    with self.jobs_lock:
                        if job_id in self.active_jobs:
                            self.active_jobs[job_id]["progress"] = prog
                            self.active_jobs[job_id]["fps_current"] = 0.0
                            self.active_jobs[job_id]["fps_avg"] = 0.0
                            self.active_jobs[job_id]["speed_mbps"] = round(spd, 2)
                            self.active_jobs[job_id]["transferred_bytes"] = copied_b
                            self.active_jobs[job_id]["elapsed_sec"] = elap_s
                    if now_t - last_rel_ui[0] > 0.6:
                        self.update_job_ui(job_id, "relay", prog, speed=spd, done_b=copied_b, total_b=int(copied_b * 100.0 / prog) if prog > 0 else 0, elapsed=elap_s)
                        last_rel_ui[0] = now_t
                    if int(prog) >= last_rel_ui[1] + 5 and now_t - last_rel_ui[2] > 5.0:
                        self.log(wc.T('w_http_relay_download_job', job_id, f'{prog:.1f}', f'{spd:.1f}'))
                        last_rel_ui[1] = int(prog)
                        last_rel_ui[2] = now_t

                try:
                    orig_s = wc.relay_download_source_to_temp(
                        self.config["server_url"].rstrip("/"), job_id, self.config["worker_name"],
                        relay_s_dir, _check_cancel, _on_rel_dl, log_fn=self.log
                    )
                    orig_disp = os.path.basename(orig_s.rstrip("\\/"))
                    src_relay = True
                    use_local_write = True
                except InterruptedError:
                    raise
                except Exception as rel_err:
                    is_enospc = isinstance(rel_err, OSError) and (getattr(rel_err, "errno", 0) == errno.ENOSPC or getattr(rel_err, "winerror", 0) == 112 or "space" in str(rel_err).lower())
                    self.log(wc.T('w_id_source_missing_http', job_id, orig_s, rel_err))
                    try:
                        if is_enospc:
                            api_request("POST", f"{self.config['server_url']}/api/jobs/{job_id}/error", json={"error_type": "GENERIC", "error_code": "ERR_WORKER_DISK_FULL", "error_detail": str(rel_err)[-250:], "version": CURRENT_VERSION}, timeout=5)
                        else:
                            api_request("POST", f"{self.config['server_url']}/api/jobs/{job_id}/error", json={"error_type": "FILE", "error_code": "ERR_SOURCE_MISSING", "error_detail": orig_s, "version": CURRENT_VERSION}, timeout=5)
                    except Exception:
                        pass
                    return

            iso_src_d = os.path.join(j_tmp, "ISO_SRC")
            last_iso = [0.0, -1, 0.0]

            def _on_iso_prog(prog, spd, copied_b, elap_s, now_t):
                tot_b = int(copied_b * 100.0 / prog) if prog > 0 else 0
                with self.jobs_lock:
                    if job_id in self.active_jobs:
                        self.active_jobs[job_id].update(progress=prog, fps_current=0.0, fps_avg=0.0, speed_mbps=round(spd, 2), transferred_bytes=copied_b,
                                                        src_size_bytes=tot_b, elapsed_sec=elap_s, step_message=wc.T('w_iso_own_step'))
                if now_t - last_iso[0] > 0.6:
                    self.update_job_ui(job_id, "copy", prog, speed=spd, done_b=copied_b, total_b=tot_b, elapsed=elap_s, note=wc.T('w_iso_own_step'))
                    last_iso[0] = now_t
                if int(prog) >= last_iso[1] + 10 and now_t - last_iso[2] > 8.0:
                    self.log(wc.T('w_id_iso_own_prog', job_id, f'{prog:.0f}', f'{spd:.0f}'))
                    last_iso[1], last_iso[2] = int(prog), now_t

            def _unpack_iso() -> str:
                """Titul úlohy z ISO, které HandBrake ani 7-Zip neotevřou, do Temp – dál se převádí jako Blu-ray ve složce."""
                self.update_job_ui(job_id, "copy", note=wc.T('w_iso_own_step'))
                try:
                    api_request("POST", f"{self.config['server_url']}/api/jobs/{job_id}/staging", timeout=5)
                except Exception:
                    pass
                last_iso[0], last_iso[1], last_iso[2] = 0.0, -1, 0.0
                self.log(wc.T('w_id_iso_own', job_id, os.path.basename(iso_own), wc.expected_bd_playlist(job_node, it)))
                out_d = wc.iso_unpack_for_job(iso_own, iso_src_d, job_id, wc.expected_bd_playlist(job_node, it), _check_cancel, _on_iso_prog)
                with self.jobs_lock:
                    if job_id in self.active_jobs:
                        self.active_jobs[job_id].update(progress=0.0, speed_mbps=0.0, transferred_bytes=0, step_message="")
                return out_d

            if wc.expected_bd_playlist(job_node, it) and wc.iso_needs_own_reader(orig_s):
                iso_own = orig_s
                try:
                    orig_s = _unpack_iso()
                except OSError as iso_err:
                    if getattr(iso_err, "errno", 0) != errno.ENOSPC and getattr(iso_err, "winerror", 0) != 112:
                        raise
                    self.log(wc.T('w_id_iso_own_no_space', job_id, iso_err))
                    try:
                        api_request("POST", f"{self.config['server_url']}/api/jobs/{job_id}/error", json={"error_type": "GENERIC", "error_code": "ERR_WORKER_DISK_FULL", "error_detail": str(iso_err)[-250:], "version": CURRENT_VERSION}, timeout=5)
                    except Exception:
                        pass
                    return
                if src_relay:                         # stažený obraz už není potřeba, vybalený titul zůstane do konce převodu
                    try:
                        os.remove(iso_own)
                    except OSError:
                        pass

            self.update_job_ui(job_id, "probe")
            hb_bin = jt.get("hbcli")
            src_sz, v_in, a_in, mpls_n = wc.probe_source_size_and_bitrates(
                orig_s, job_node, hb_bin, root_item=it, ffprobe_bin=jt.get("ffprobe"), sevenzip_bin=jt.get("7z")
            )
            phys_sz = wc.get_file_size(orig_s)
            job_dur_s = wc.extract_job_duration_seconds(job_node, it)

            with self.jobs_lock:
                if job_id in self.active_jobs:
                    self.active_jobs[job_id]["src_size_bytes"] = src_sz
                    self.active_jobs[job_id]["v_bitrate_in_kbps"] = v_in
                    self.active_jobs[job_id]["a_bitrate_in_kbps"] = a_in

            dv = job_node.get("Destination", "")
            g_dest = str(dv.get("File", "")) if isinstance(dv, dict) else str(dv)
            if not g_dest and isinstance(it.get("uiSettings"), dict):
                g_dest = str(it["uiSettings"].get("destination") or "")
            d_base = os.path.basename(g_dest.replace("\\", "/")) or (os.path.splitext(orig_disp)[0] + ".mkv")

            bn_only, o_ext = os.path.splitext(d_base)
            if o_ext.lower() not in ['.mkv', '.mp4', '.m4v', '.webm', '.mov']:
                d_base = bn_only + ".mkv"

            st_p = self.get_outputs_dir()
            if not st_p or not self.outputs_direct():
                use_relay_mode = True
                use_local_write = True
                st_p = j_tmp

            orig_d = os.path.normpath(os.path.join(st_p, *out_parts, d_base))
            tmp_orig_d = orig_d + ".tmp"
            if not use_relay_mode:
                o_refuse = wc.output_target_refusal(orig_d, iso_own or orig_s, self.get_inputs_dir())
                if o_refuse:
                    tmp_orig_d = ""                       # nic v cílové složce nemazat ani nevytvářet
                    raise RuntimeError(o_refuse)
                if out_parts and not use_local_write:     # zápis rovnou do Outputs: složka filmu musí být před převodem
                    os.makedirs(os.path.dirname(orig_d), exist_ok=True)
            if out_parts:
                self.log(wc.T('w_id_out_dir', job_id, "/".join(out_parts)))

            base_orig_s = orig_s
            # Titulky ze souboru přidané v editoru Manageru: cesta na tomto workeru podle složky zdroje (2.16.0-dev.3)
            srt_missing = wc.remap_external_subtitles(job_node, iso_own or base_orig_s)
            if srt_missing:
                self.log(wc.T('w_id_srt_missing', job_id, ', '.join(srt_missing)))
            base_src_sz = src_sz
            base_phys_sz = phys_sz
            base_v_in = v_in
            base_a_in = a_in
            base_use_local_write = use_local_write
            base_job_node = copy.deepcopy(job_node)
            is_partial_job, is_chapter_rng_job = wc.is_job_partial_range(job_node, it)
            is_nonzero_start_job = wc.is_job_nonzero_start(job_node, it)
            premux_blocked_partial = bool(
                is_nonzero_start_job and wc.job_needs_premux_audio_postproc(job_node, it, lpcm_passthru, dts_hd_mode)
            )
            s_rem, s_stat, lpcm_c = 0, "OK", 0
            job_devs = []                              # odchylky od Nastavení za běhu (2.16.0-dev.14, R5) → Manager
            pm_fail = {}                                # proč se nepoužil hotový Pre-Mux (druhý pokus, 2.19.0-dev.1)
            hbo, pic = None, {"level": "skip"}               # výpis HandBrake a kontrola obrazu (2.16.0-dev.29)

            def _set_devs():
                with self.jobs_lock:
                    if job_id in self.active_jobs:
                        self.active_jobs[job_id]["devs"] = list(job_devs)

            def _gap_step(txt):
                with self.jobs_lock:
                    if job_id in self.active_jobs:
                        self.active_jobs[job_id]["step_message"] = txt

            def _cleanup_premux_retry_artifacts():
                for _fp in (
                    w_dest,
                    os.path.join(j_tmp, "premux_source.mkv"),
                    os.path.join(j_tmp, wc.PREMUX_MPLS_META_FILENAME),
                ):
                    if _fp and os.path.isfile(_fp):
                        try:
                            os.remove(_fp)
                        except Exception:
                            pass
                shutil.rmtree(os.path.join(j_tmp, "ISO_EXTRACT"), ignore_errors=True)
                if not src_relay:
                    shutil.rmtree(os.path.join(j_tmp, "SOURCE"), ignore_errors=True)

            for _pm_try in (0, 1):
                job_devs.clear()
                with self.jobs_lock:
                    if job_id in self.active_jobs:
                        self.active_jobs[job_id].pop("premux_why", None)
                if _pm_try == 1:
                    _cleanup_premux_retry_artifacts()
                    orig_s = base_orig_s
                    if iso_own and not os.path.isdir(orig_s):
                        orig_s = base_orig_s = _unpack_iso()  # po Pre-Muxu se smazal, ať v Temp nezabírá místo dvakrát
                    src_sz = base_src_sz
                    phys_sz = base_phys_sz
                    v_in = base_v_in
                    a_in = base_a_in
                    use_local_write = base_use_local_write
                    job_node = copy.deepcopy(base_job_node)
                    pm_done = False
                    pm_stat = "FALLBACK"
                    encode_completed_ok = False
                    hb_p = None
                    s_rem, s_stat, lpcm_c = 0, "OK", 0

                eff_try_premux = bool(smart_premux and _pm_try == 0 and not premux_blocked_partial)

                do_stg = False
                s_low = orig_s.lower()
                if not src_relay and not iso_own:
                    if staging_mode == "Všechny formáty":
                        do_stg = True
                    elif staging_mode == "Jen ISO" and s_low.endswith(".iso"):
                        do_stg = True
                    elif staging_mode == "ISO a BDMV" and (s_low.endswith(".iso") or s_low.endswith(".m2ts") or "bdmv" in s_low or "video_ts" in s_low or os.path.isdir(orig_s)):
                        do_stg = True
                if do_stg and is_partial_job:
                    # Úloha jen na část filmu: celý zdroj nekopírovat, HandBrake ze sdílené složky přečte jen potřebný úsek
                    do_stg = False
                    if _pm_try == 0:
                        self.log(wc.T('w_id_staging_skip_partial', job_id))

                is_disc = os.path.isdir(orig_s) or "bdmv" in s_low or "video_ts" in s_low or s_low.endswith(".iso")
                if _pm_try == 0 and is_disc and smart_premux and premux_blocked_partial:
                    self.log(wc.T('w_id_premux_skip_partial_audio', job_id))

                is_4k_job = wc.is_job_4k_target(job_node, it, orig_s)
                # Stejný zdroj už kopíruje (nebo zkopírovala) jiná úloha → na kopii není potřeba další místo (D-1)
                shared_hint = bool(do_stg and wc.SHARED_SOURCES.has_live(wc.shared_source_key(orig_s, phys_sz)))
                sp_plan = wc.evaluate_disk_space_strategy(
                    LOCAL_TEMP_DIR, st_p, phys_sz, src_sz, is_4k_job,
                    use_local_write, do_stg, eff_try_premux, is_disc, s_low.endswith(".iso"), use_relay_mode,
                    staging_shared=shared_hint, est_out_bytes=wc.estimate_output_bytes(job_node, src_sz or phys_sz, job_dur_s)
                )

                if sp_plan["premux_skip_reason"]:
                    self.log(f"ID {job_id}: {sp_plan['premux_skip_reason']}")
                if sp_plan["staging_skip_reason"]:
                    self.log(f"ID {job_id}: {sp_plan['staging_skip_reason']}")
                if sp_plan["direct_outputs_reason"]:
                    self.log(f"ID {job_id}: {sp_plan['direct_outputs_reason']}")

                do_stg = sp_plan["allow_staging"]
                use_local_write = sp_plan["allow_local_write"]
                fb_net = sp_plan["is_net_fallback"]
                fb_reason = sp_plan.get("net_fallback_reason", "")
                with self.jobs_lock:
                    if job_id in self.active_jobs:
                        self.active_jobs[job_id]["is_net_fallback"] = bool(fb_net)
                        self.active_jobs[job_id]["net_fallback_reason"] = fb_reason

                if is_disc:
                    if eff_try_premux and use_local_write:
                        pm_stat = "FALLBACK"
                        if sp_plan["allow_premux"]:
                            try:
                                pm_p = self.run_local_mkvmerge_premux(
                                    job_id, orig_s, mpls_n, j_tmp, expected_src_bytes=src_sz,
                                    orig_display_name=orig_disp, job_dur_s=job_dur_s,
                                    allow_raw_m2ts_fallback=(not is_chapter_rng_job)
                                )
                            except InterruptedError:
                                raise
                            except Exception as pm_err:
                                self.log(f"ID {job_id}: Pre-Mux failed ({pm_err}) - falling back to direct encode.")
                                pm_p = ""
                            with self.jobs_lock:
                                if job_id in self.active_jobs:
                                    if self.active_jobs[job_id].get("v_bitrate_in_kbps", 0) > 0:
                                        v_in = self.active_jobs[job_id]["v_bitrate_in_kbps"]
                                    if self.active_jobs[job_id].get("a_bitrate_in_kbps", 0) > 0:
                                        a_in = self.active_jobs[job_id]["a_bitrate_in_kbps"]
                                    if self.active_jobs[job_id].get("src_size_bytes", 0) > 0:
                                        src_sz = self.active_jobs[job_id]["src_size_bytes"]
                            if pm_p and os.path.isfile(pm_p):
                                orig_s = pm_p
                                src_sz = wc.get_file_size(orig_s)
                                phys_sz = src_sz
                                vp, ap = wc.probe_media_bitrates(orig_s, ffprobe_bin=jt.get("ffprobe"))
                                if vp > 0:
                                    v_in = vp
                                if ap > 0:
                                    a_in = ap
                                pm_done = True
                                pm_stat = "OK"
                                if pm_p.startswith(j_tmp):
                                    do_stg = False
                                if iso_own and not src_relay:
                                    shutil.rmtree(iso_src_d, ignore_errors=True)
                                job_node["Title"] = 1
                                if isinstance(job_node.get("Source"), dict):
                                    job_node["Source"]["Title"] = 1
                    else:
                        pm_stat = "FALLBACK" if smart_premux else "OFF"
                    if smart_premux and not pm_done:
                        with self.jobs_lock:
                            pm_why = dict((self.active_jobs.get(job_id) or {}).get("premux_why") or {}) or pm_fail
                        job_devs.append({"k": "premux_skip", "p": wc.premux_skip_params(
                            _pm_try, premux_blocked_partial, eff_try_premux, use_local_write, sp_plan, pm_why)})
                        _set_devs()

                    if job_dur_s > 60.0 and src_sz > 100 * 1024 * 1024:
                        v_in = wc.reconcile_disc_video_bitrate(src_sz, job_dur_s, v_in, a_in)

                    with self.jobs_lock:
                        if job_id in self.active_jobs:
                            self.active_jobs[job_id]["src_size_bytes"] = src_sz
                            self.active_jobs[job_id]["v_bitrate_in_kbps"] = v_in
                            self.active_jobs[job_id]["a_bitrate_in_kbps"] = a_in
                            self.active_jobs[job_id]["premux_applied"] = pm_done
                            self.active_jobs[job_id]["premux_status"] = pm_stat
                            self.active_jobs[job_id]["step_message"] = ""
                            self.active_jobs[job_id]["speed_mbps"] = 0.0
                            self.active_jobs[job_id]["transferred_bytes"] = 0

                w_dest = os.path.normpath(os.path.join(j_tmp, d_base) if use_local_write else tmp_orig_d)
                os.makedirs(os.path.dirname(w_dest), exist_ok=True)

                if do_stg:
                    self.update_job_ui(job_id, "copy")
                    try:
                        api_request("POST", f"{self.config['server_url']}/api/jobs/{job_id}/staging", timeout=5)
                    except Exception:
                        pass

                    last_stg_ui = [0.0, -1, 0.0]

                    def _on_stg_prog(prog, spd, copied_b, elap_s, now_t):
                        with self.jobs_lock:
                            if job_id in self.active_jobs:
                                self.active_jobs[job_id]["progress"] = prog
                                self.active_jobs[job_id]["fps_current"] = 0.0
                                self.active_jobs[job_id]["fps_avg"] = 0.0
                                self.active_jobs[job_id]["speed_mbps"] = round(spd, 2)
                                self.active_jobs[job_id]["transferred_bytes"] = copied_b
                                self.active_jobs[job_id]["src_size_bytes"] = phys_sz
                                self.active_jobs[job_id]["elapsed_sec"] = elap_s
                                self.active_jobs[job_id]["step_message"] = ""
                        if now_t - last_stg_ui[0] > 0.6:
                            self.update_job_ui(job_id, "copy", prog, speed=spd, done_b=copied_b, total_b=phys_sz, elapsed=elap_s)
                            last_stg_ui[0] = now_t
                        if int(prog) >= last_stg_ui[1] + 5 and now_t - last_stg_ui[2] > 5.0:
                            self.log(wc.T('w_staging_job_mb_s', job_id, f'{prog:.1f}', f'{spd:.1f}', f'{copied_b / 1024 ** 3:.1f}', f'{phys_sz / 1024 ** 3:.1f}'))
                            last_stg_ui[1] = int(prog)
                            last_stg_ui[2] = now_t

                    def _on_stg_wait(prog, spd, copied_b, now_t, owner_id):
                        # Úloha čeká na kopii jiné úlohy (D-1): karta ukáže stejný průběh a štítek „Sdílená kopie (ID …)“
                        with self.jobs_lock:
                            if job_id in self.active_jobs:
                                self.active_jobs[job_id]["progress"] = prog
                                self.active_jobs[job_id]["fps_current"] = 0.0
                                self.active_jobs[job_id]["fps_avg"] = 0.0
                                self.active_jobs[job_id]["speed_mbps"] = round(spd, 2)
                                self.active_jobs[job_id]["transferred_bytes"] = copied_b
                                self.active_jobs[job_id]["src_size_bytes"] = phys_sz
                                self.active_jobs[job_id]["step_message"] = wc.T('w_shared_source_step', owner_id)
                        if now_t - last_stg_ui[0] > 0.6:
                            self.update_job_ui(job_id, "shared", prog, speed=spd, done_b=copied_b, total_b=phys_sz, note=wc.T('w_shared_source_step', owner_id))
                            last_stg_ui[0] = now_t

                    stg_plan_box = [None]

                    def _stg_space_ok():
                        stg_plan_box[0] = wc.evaluate_disk_space_strategy(
                            LOCAL_TEMP_DIR, st_p, phys_sz, src_sz, is_4k_job,
                            use_local_write, True, False, is_disc, s_low.endswith(".iso"), use_relay_mode
                        )
                        return bool(stg_plan_box[0]["allow_staging"])

                    def _stg_log(ev, other_id):
                        if ev == "copy":
                            self.log(wc.T('w_id_starting_local_source', job_id, f'{phys_sz / 1024 ** 3:.2f}'))
                        else:
                            self.log(wc.T('w_id_shared_source_' + ev, job_id, other_id))

                    s_src, sh_e = wc.stage_source_shared(
                        orig_s, phys_sz, job_id, LOCAL_TEMP_DIR, _check_cancel, _on_stg_prog, _on_stg_wait,
                        space_ok_fn=_stg_space_ok, log_fn=_stg_log, space_checked=not shared_hint
                    )
                    if sh_e is not None:
                        shared_src_e = sh_e
                    if not s_src:
                        # kopírování převzala tato úloha, ale na disku není místo → zdroj čte ze sdílené složky
                        pl = stg_plan_box[0] or {}
                        self.log(wc.T('w_id_shared_source_no_space', job_id))
                        if pl.get("staging_skip_reason"):
                            self.log(f"ID {job_id}: {pl['staging_skip_reason']}")
                        fb_net = True
                        fb_reason = pl.get("net_fallback_reason", "")
                        with self.jobs_lock:
                            if job_id in self.active_jobs:
                                self.active_jobs[job_id]["is_net_fallback"] = True
                                self.active_jobs[job_id]["net_fallback_reason"] = fb_reason
                                self.active_jobs[job_id]["step_message"] = ""
                    else:
                        orig_s = s_src
                    if s_src and orig_s.lower().endswith(".iso"):
                        nv_b = wc.inspect_bluray_iso_playlist_bytes(orig_s, mpls_n, min_valid_bytes=5 * 1024 * 1024, sevenzip_bin=jt.get("7z"))
                        if nv_b >= 5 * 1024 * 1024:
                            src_sz = nv_b
                        _, v_p2, a_p2, _ = wc.probe_source_size_and_bitrates(orig_s, job_node, hb_bin, root_item=it, ffprobe_bin=jt.get("ffprobe"), sevenzip_bin=jt.get("7z"))
                        if v_p2 > 0:
                            v_in = v_p2
                        if a_p2 > 0:
                            a_in = a_p2
                    if is_disc and job_dur_s > 60.0 and src_sz > 100 * 1024 * 1024:
                        v_in = wc.reconcile_disc_video_bitrate(src_sz, job_dur_s, v_in, a_in)
                    with self.jobs_lock:
                        if job_id in self.active_jobs:
                            self.active_jobs[job_id]["src_size_bytes"] = src_sz
                            self.active_jobs[job_id]["v_bitrate_in_kbps"] = v_in
                            self.active_jobs[job_id]["a_bitrate_in_kbps"] = a_in

                if _check_cancel(False):
                    raise InterruptedError("Cancelled")

                with self.jobs_lock:
                    if job_id in self.active_jobs:
                        self.active_jobs[job_id]["progress"] = 0.0
                        self.active_jobs[job_id]["speed_mbps"] = 0.0
                        self.active_jobs[job_id]["transferred_bytes"] = 0
                        self.active_jobs[job_id]["step_message"] = ""

                with self.jobs_lock:
                    ahead = wc.job_turn(self.active_jobs, job_id) > 0    # připravuje se dopředu: převod začne, až skončí ten předchozí (2.20.0-dev.21)
                self.update_job_ui(job_id, "start")
                if not ahead:
                    _note_phase("encoding")

                # Blu-ray: titul na tomto HandBrake musí mít playlist z úlohy (2.16.0-dev.3); Pre-Mux převádí z MKV
                if not pm_done and bd_pl_checked and bd_title_fix:
                    wc.set_job_title_number(job_node, bd_title_fix)      # nová kopie úlohy (druhý pokus) – oprava zůstává
                if not pm_done and not bd_pl_checked:
                    bd_pl_checked = True
                    pl_st, pl_msg = wc.verify_bd_playlist_title(hb_bin, orig_s, job_node, root_item=it)
                    if pl_st in ("renumbered", "duplicate"):
                        bd_title_fix = wc.job_title_number(job_node)
                        self.log(wc.T('w_id_bd_title_renumbered' if pl_st == "renumbered" else 'w_id_bd_title_duplicate', job_id, pl_msg))
                    elif pl_st == "ok":
                        self.log(wc.T('w_id_bd_playlist_ok', job_id, pl_msg))
                    elif pl_st == "missing":
                        raise RuntimeError(wc.T('w_bd_playlist_missing', pl_msg))
                out_mkv_j = wc.output_is_mkv(w_dest)
                n_lpcm_drop = wc.apply_lpcm_addon(job_node, lpcm_passthru, out_mkv_j)     # 2.16.0-dev.14 (V1)
                if n_lpcm_drop:
                    self.log(wc.T('w_id_lpcm_dropped', job_id, n_lpcm_drop))
                lpcm_tr = wc.detect_lpcm_audio_tracks_in_source(
                    orig_s, job_node, ffprobe_bin=jt.get("ffprobe"), root_item=it,
                    lpcm_passthru=lpcm_passthru, dts_hd_mode=dts_hd_mode, is_partial_range=is_nonzero_start_job
                ) if (out_mkv_j and jt.get("ffmpeg") and jt.get("mkvmerge")) else []
                skip_a = [x["hb_audio_idx"] for x in lpcm_tr]
                if lpcm_tr:
                    self.log(wc.T('w_id_ffmpeg_audio_tracks', job_id, *wc.ffmpeg_audio_track_counts(lpcm_tr)))
                n_pcm24 = wc.lpcm_tracks_to_hb_pcm24(job_node, skip_a, lpcm_passthru, out_mkv_j)   # V9: bez Pre-Muxu
                if n_pcm24:
                    self.log(wc.T('w_id_lpcm_hb_pcm24', job_id, n_pcm24))
                    job_devs.append({"k": "lpcm_hb", "info": True, "p": {"n": n_pcm24}})
                    _set_devs()

                cores_tot = os.cpu_count() or 4
                hyb = self.hybrid_cpu or {}
                eff_pm = self.resolve_windows_power_mode()
                if eff_pm == "CUSTOM" and self.custom_cores:
                    eco_t_cmd = max(1, len(self.custom_cores))
                elif eff_pm == "HYBRID_ECO" and hyb.get("is_hybrid"):
                    eco_t_cmd = max(1, int(hyb.get("e_core_count") or (cores_tot - 2)))
                else:
                    eco_t_cmd = max(1, cores_tot - 2)

                def _hb_cmd(ins):
                    # ins = stopy, které HandBrake nedostane – po převodu se vloží ze zdroje
                    return wc.build_hb_cmd_from_windows_json(
                        hb_bin, job_node, orig_s, w_dest,
                        auto_extract_forced_subs, [x["hb_audio_idx"] for x in ins], root_item=it,
                        eco_mode=(eff_pm in ("ECO", "HYBRID_ECO", "CUSTOM")), eco_threads=eco_t_cmd,
                        burn_in_mode=burn_in_mode, dts_hd_mode=dts_hd_mode, marker_dir=j_tmp
                    )
                cmd = _hb_cmd(lpcm_tr)
                # Kopírovaný zvuk s mezerou uvnitř nejde přes HandBrake – vynechal by kus filmu (2.19.0-dev.5)
                src_audio = wc.SourceAudio(orig_s, job_node, it, jt, out_mkv=out_mkv_j, nonzero_start=is_nonzero_start_job,
                                      log_fn=lambda m: self.log(f"ID {job_id}: {m}"), dur_s=job_dur_s)

                def _set_audio_dev(hbo=None):
                    job_devs[:] = [d for d in job_devs if d.get("k") not in ("hole", "short")] + src_audio.devs(hbo)
                    _set_devs()
                lpcm_tr = src_audio.before(lpcm_tr)
                if src_audio.miss:
                    cmd = _hb_cmd(lpcm_tr)
                _set_audio_dev()
                if pm_done and _pm_try == 0:
                    # stopy složeného filmu proti úloze hned, ne až po hodinách převodu (2.19.0-dev.1)
                    bad_tr = wc.premux_tracks_problem(cmd, orig_s, job_node, root_item=it, ffprobe_bin=jt.get("ffprobe"), lpcm_tracks=lpcm_tr,
                                                      dts_hd_mode=dts_hd_mode, burn_in_respected=(burn_in_mode == "respect"))
                    if bad_tr:
                        self.log(wc.T('w_pm_tracks_differ', job_id, bad_tr))
                        pm_fail = {"why": "tracks"}
                        continue
                # Dekódování na grafice (2.15.0-dev.13): když na tomto počítači dřív selhalo, dekóduje procesor, kodér grafiky zůstává
                cmd, hwd = wc.plan_hw_decode(cmd, self.gpu_probe)
                if hwd["skipped"]:
                    self.log(wc.T('w_id_hwdec_skipped_' + hwd["skipped"], job_id, wc.GPU_VENDOR_NAMES.get(hwd["vendor"], hwd["vendor"])))
                self.log(wc.T('w_id_full_assembled_cli', job_id, HB_BINARY_SOURCE, ' '.join(cmd)))
                if ahead:
                    def _on_turn(i):
                        self.log(wc.T('w_id_turn_wait', job_id, i))
                        self.update_job_ui(job_id, "turn", 100.0, note=wc.T('wnd_s_turn', i))
                    _note_phase("staging")
                    t0 += wc.wait_turn(self.active_jobs, self.jobs_lock, job_id, lambda: _check_cancel(False), _on_turn)
                    if _check_cancel(False):
                        raise InterruptedError("Cancelled")
                    self.log(wc.T('w_id_turn_go', job_id))
                    self.update_job_ui(job_id, "start")
                    _note_phase("encoding")
                _hd_try, hole_hit = 0, False
                while True:
                    hb_p = subprocess.Popen(
                        cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                        universal_newlines=True, encoding='utf-8', errors='replace',
                        creationflags=CREATE_NO_WINDOW | BELOW_NORMAL_PRIORITY_CLASS
                    )

                    with self.jobs_lock:
                        if job_id not in self.active_jobs or self.active_jobs[job_id].get("cancelled"):
                            wc.kill_process_tree(hb_p, wait_s=2.0)
                            raise InterruptedError("Cancelled")
                        self.active_jobs[job_id]["process"] = hb_p
                        pause_guard_state = self.active_jobs[job_id].get("pause_guard_state") or {"suspended": False, "reason": "", "lock": threading.Lock()}
                        pause_guard_state["suspended"] = False
                        pause_guard_state["reason"] = ""
                        self.active_jobs[job_id]["pause_guard_state"] = pause_guard_state

                    self.apply_current_power_state_now()

                    p_re = re.compile(r"Encoding: task \d+ of \d+, (\d+\.\d+) % \((.*?)\)")
                    l_chk, l_ui, l_log, l_pwr = 0.0, 0.0, 0.0, time.time()
                    l_pct = -1
                    hbo = wc.HbOutput()      # posledních 15 řádků, chybové řádky z celého běhu (2.15.0-dev.13)
                    hbt = wc.HbTasks()       # který krok HandBrake běží – hledání titulků, dva průchody (2.15.0-dev.17)
                    dv_err, hd_known = None, False
                    with self.jobs_lock:
                        if job_id in self.active_jobs:
                            self.active_jobs[job_id]["hb_task"] = {}
                    e_t0 = time.time()
                    cur_prog, last_eta = [0.0], [None]
                    write_dir_to_watch = os.path.dirname(os.path.abspath(w_dest))

                    def _on_pause_state_cb(status_txt: str):
                        with self.jobs_lock:
                            if job_id in self.active_jobs:
                                self.active_jobs[job_id]["step_message"] = status_txt
                                self.active_jobs[job_id]["disk_paused"] = bool(status_txt)
                        self.update_job_ui(job_id, "encode", cur_prog[0], eta=last_eta[0], elapsed=int(time.time() - e_t0))
                        self.update_pause_encode_btn_ui()
                        self.refresh_tray_and_window_icon()

                    for ln in hb_p.stdout:
                        if _check_cancel(False):
                            try:
                                wc.kill_process_tree(hb_p, wait_s=2.0)
                            except Exception:
                                pass
                            break

                        hbo.feed(ln)
                        dv_err = hbo.dv_lost(cmd)
                        if dv_err:
                            wc.kill_process_tree(hb_p, wait_s=2.0)          # bez Dolby Vision nepřevádět (2.16.0-dev.28)
                            break
                        if _hd_try == 0 and wc.hw_decode_known_lossy(hwd, hbo, self.gpu_probe):
                            hd_known = True                     # tenhle formát grafika čte špatně (2.17.0-dev.9) → rovnou procesorem
                            wc.kill_process_tree(hb_p, wait_s=2.0)
                            break
                        if src_audio.hit(hbo, lpcm_tr):
                            hole_hit = True                     # mezera v kopírovaném zvuku (2.19.0-dev.5) → znovu, zvuk až po převodu
                            wc.kill_process_tree(hb_p, wait_s=2.0)
                            break
                        if hbt.feed(ln):
                            # jiný krok HandBrake (2.15.0-dev.17): Manager a okno ukážou který, do logu jeden řádek
                            hb_task = hbt.info()
                            l_pct = -1               # log postupu hned i v dalším kroku (procenta začínají od nuly)
                            with self.jobs_lock:
                                if job_id in self.active_jobs:
                                    self.active_jobs[job_id]["hb_task"] = hb_task
                            step_lbl = wc.hb_task_label(hb_task)
                            if step_lbl:
                                self.log(wc.T('w_job_hb_step', job_id, step_lbl))

                        m = p_re.search(ln)
                        ct = time.time()
                        if ct - l_pwr >= 5.0:
                            self.apply_current_power_state_now()
                            l_pwr = ct

                        if not m and hbt.seek and "Searching for start time" in ln:
                            # hledání začátku úseku (2.15.0-dev.17): jeho postup místo zamrzlých 0 %
                            elap = ct - e_t0
                            cur_prog[0] = hbt.pct
                            with self.jobs_lock:
                                if job_id in self.active_jobs:
                                    self.active_jobs[job_id]["progress"] = hbt.pct
                                    self.active_jobs[job_id]["fps_current"] = 0.0
                                    self.active_jobs[job_id]["elapsed_sec"] = int(elap)
                                    self.active_jobs[job_id]["eta_sec"] = wc.parse_hb_eta_to_seconds(hbt.eta)
                            if ct - l_ui > 1.0:
                                self.update_job_ui(job_id, "encode", hbt.pct, eta=wc.parse_hb_eta_to_seconds(hbt.eta), elapsed=int(elap))
                                l_ui = ct

                        if m:
                            prog = float(m.group(1))
                            cur_prog[0] = prog
                            st_s = m.group(2)
                            fm = re.search(r"([\d\.]+)\s*fps(?:,\s*avg\s*([\d\.]+)\s*fps)?", st_s)
                            em = re.search(r"ETA ([\w\d]+)", st_s)

                            f_cur = float(fm.group(1)) if fm else 0.0
                            f_avg = float(fm.group(2)) if (fm and fm.group(2)) else f_cur
                            eta_r = em.group(1) if em else ""
                            eta_s = wc.parse_hb_eta_to_seconds(eta_r)
                            elap = ct - e_t0

                            with self.jobs_lock:
                                if job_id in self.active_jobs:
                                    self.active_jobs[job_id]["progress"] = prog
                                    self.active_jobs[job_id]["fps_current"] = f_cur
                                    self.active_jobs[job_id]["fps_avg"] = f_avg
                                    self.active_jobs[job_id]["speed_mbps"] = 0.0
                                    self.active_jobs[job_id]["elapsed_sec"] = int(elap)
                                    self.active_jobs[job_id]["eta_sec"] = eta_s
                                    self.active_jobs[job_id]["transferred_bytes"] = 0
                                    self.active_jobs[job_id]["is_net_fallback"] = bool(fb_net)
                                    self.active_jobs[job_id]["net_fallback_reason"] = fb_reason
                            last_eta[0] = eta_s or None
                            if ct - l_ui > 1.0:
                                self.update_job_ui(job_id, "encode", prog, fps=f_cur, eta=eta_s or None, elapsed=int(elap))
                                l_ui = ct

                            cur_int_pct = int(prog)
                            if (cur_int_pct > l_pct and ct - l_log >= 20.0) or (ct - l_log >= 300.0):
                                self.log(wc.T('w_job_progress_fps_avg', job_id, f'{prog:.1f}', f'{f_cur:.1f}', f'{f_avg:.1f}'))
                                l_log = ct
                                l_pct = cur_int_pct

                        if self.is_job_user_paused(job_id) or (ct - l_chk > 3.0):
                            if _check_cancel(True):
                                try:
                                    wc.kill_process_tree(hb_p, wait_s=2.0)
                                except Exception:
                                    pass
                                break
                            wc.check_live_pause_and_disk_guard(
                                hb_p, write_dir_to_watch, pause_guard_state,
                                _check_cancel, lambda: self.is_job_user_paused(job_id),
                                log_fn=self.log, status_cb=_on_pause_state_cb
                            )
                            l_chk = time.time()

                    hb_p.wait()

                    if _check_cancel(True):
                        raise InterruptedError("Cancelled")
                    if dv_err:
                        raise dv_err

                    if hole_hit and self.is_running:
                        hole_hit = False
                        lpcm_tr = src_audio.again(hbo, lpcm_tr)
                        _set_audio_dev()
                        cmd = _hb_cmd(lpcm_tr)
                        cmd = wc.plan_hw_decode(cmd, self.gpu_probe)[0] if hwd["used"] else wc.hb_cmd_without_hw_decode(cmd)
                        try:
                            if os.path.isfile(w_dest):
                                os.remove(w_dest)
                        except Exception:
                            pass
                        with self.jobs_lock:
                            if job_id in self.active_jobs:
                                self.active_jobs[job_id]["progress"] = 0.0
                        self.log(wc.T('w_id_full_assembled_cli', job_id, HB_BINARY_SOURCE, ' '.join(cmd)))
                        continue

                    # Zopakovat s dekódováním na procesoru (kodér grafiky zůstává): dekódování se nerozběhlo – počítač si to pamatuje
                    # do nového testu grafiky (C, 2.15.0-dev.13), grafika vynechala snímky, nebo je to o tomto formátu už známo (2.17.0-dev.9)
                    hd_why = wc.hw_decode_retry_reason(hwd, hbo, hb_p.returncode, hd_known) if (_hd_try == 0 and self.is_running) else ""
                    if hd_why:
                        hd_ven = wc.GPU_VENDOR_NAMES.get(hwd["vendor"], hwd["vendor"])
                        hd_lost = None
                        if hd_why == "start":
                            self.log(wc.T('w_id_hwdec_retry_cpu', job_id, hd_ven))
                            if hbo.errors:
                                self.log(f"ID {job_id}: HandBrake: {' | '.join(hbo.errors)}")
                            self.gpu_probe.note_hwdec_failure(hwd["vendor"], hbo.errors[0] if hbo.errors else "")
                        elif hd_why == "known":
                            self.log(wc.T('w_id_hwdec_known_lossy', job_id, hd_ven, wc.video_format_label(hbo.dec_fmt)))
                        else:
                            hd_lost = hbo.frames_lost()
                            hd_n, hd_m = wc.hw_decode_lost_estimate(hd_lost)
                            self.log(wc.T('w_id_hwdec_lost', job_id, hd_ven, hd_n, hd_m, hd_lost["errors"]))
                            job_devs.append({"k": "hwdec_retry", "info": True, "p": {"n": hd_n, "m": hd_m}})
                            _set_devs()
                        cmd = wc.hb_cmd_without_hw_decode(cmd)
                        hwd = dict(hwd, used=False, retried=hd_why, lost=hd_lost)
                        _hd_try = 1
                        try:
                            if os.path.isfile(w_dest):
                                os.remove(w_dest)
                        except Exception:
                            pass
                        with self.jobs_lock:
                            if job_id in self.active_jobs:
                                self.active_jobs[job_id]["progress"] = 0.0
                        self.log(wc.T('w_id_full_assembled_cli', job_id, HB_BINARY_SOURCE, ' '.join(cmd)))
                        continue
                    if hwd.get("lost") and hb_p.returncode == 0 and self.is_running:
                        # s procesorem je hotovo: vynechala snímky grafika, nebo je poškozený zdroj?
                        hd_ven = wc.GPU_VENDOR_NAMES.get(hwd["vendor"], hwd["vendor"])
                        hd_res = wc.hw_decode_lost_result(hwd["lost"], hbo)
                        job_devs[:] = [d for d in job_devs if d.get("k") != "hwdec_retry"]
                        if hd_res["who"] == "gpu":
                            self.log(wc.T('w_id_hwdec_lost_gpu', job_id, hd_ven, hd_res["n"], hd_res["m"]))
                            job_devs.append({"k": "hwdec_lost", "info": True, "p": {"n": hd_res["n"], "m": hd_res["m"]}})
                        elif hd_res["who"] == "source":
                            self.log(wc.T('w_id_hwdec_lost_source', job_id, hd_res["n"]))
                            job_devs.append({"k": "src_errors", "p": {"n": hd_res["n"]}})
                        else:
                            self.log(wc.T('w_id_hwdec_lost_same', job_id))
                        if hd_res["remember"]:
                            self.gpu_probe.note_hwdec_lossy(hwd["vendor"], hwd["lost"]["fmt"], hd_res["n"], hd_res["m"])
                            self.log(wc.T('w_id_hwdec_lost_remember', job_id, wc.video_format_label(hwd["lost"]["fmt"])))
                        _set_devs()
                    if hwd.get("retried") == "start" and hb_p.returncode != 0 and self.is_running and hbo.max_pct <= 0.0:
                        # ani s procesorem se převod nerozběhl → příčina není v dekódování, paměť zrušit
                        self.gpu_probe.clear_hwdec_failure(hwd["vendor"])
                        self.log(wc.T('w_id_hwdec_retry_failed', job_id))
                    break

                if hb_p.returncode != 0 and self.is_running:
                    hb_err_msg = hbo.failure_message(hb_p.returncode)
                    if pm_done and _pm_try == 0:
                        self.log(wc.T('w_id_premux_audit_fallback', job_id, hb_err_msg))
                        continue
                    raise wc.HandBrakeFailure(hb_err_msg)

                if not self.is_running:
                    break

                if not os.path.exists(w_dest):
                    if pm_done and _pm_try == 0:
                        self.log(wc.T('w_id_premux_audit_fallback', job_id, "Output video file was not created!"))
                        continue
                    raise wc.HandBrakeFailure("Output video file was not created!")
                encode_completed_ok = True
                if not (pm_done and _pm_try == 0):
                    wc.mark_encoded(self.active_jobs, self.jobs_lock, job_id)
                self.update_job_ui(job_id, "finish", 100.0)

                lpcm_tr = src_audio.after(hbo, w_dest, lpcm_tr)

                def _reg_pp(p, _jid=job_id):
                    with self.jobs_lock:
                        if _jid in self.active_jobs:
                            self.active_jobs[_jid]["process"] = p

                def _run_ins(cmd_i):
                    return wc.run_logged(cmd_i, os.path.join(j_tmp, "audio.log"), register_fn=_reg_pp, creationflags=CREATE_NO_WINDOW)

                err_ins = ""
                if lpcm_tr:                                # zvuk ze zdroje do Temp; zdroj pak už není potřeba
                    _gap_step(wc.T('w_ins_step_read'))
                    err_ins = src_audio.extract(hbo, w_dest, lpcm_tr, j_tmp, _run_ins)
                    _gap_step("")
                if not src_relay:
                    shutil.rmtree(os.path.join(j_tmp, "SOURCE"), ignore_errors=True)
                if iso_own and (_pm_try == 1 or not pm_done):
                    shutil.rmtree(iso_src_d, ignore_errors=True)
                wc.SHARED_SOURCES.release(shared_src_e, job_id)      # zdroj už není potřeba (D-1)
                shared_src_e = None
                pm_tmp_f = os.path.join(j_tmp, "premux_source.mkv")
                if os.path.isfile(pm_tmp_f) and os.path.abspath(pm_tmp_f) != os.path.abspath(w_dest):
                    try:
                        os.remove(pm_tmp_f)
                    except Exception:
                        pass

                s_rem, s_stat, lpcm_c = 0, "OK", 0
                ff_p, fp_p = jt.get("ffmpeg"), jt.get("ffprobe")
                is_mkv_output = wc.output_is_mkv(w_dest)

                if is_mkv_output and ff_p and fp_p and not err_ins:
                    try:
                        do_cln = auto_clean_empty_subs or auto_extract_forced_subs
                        sub_kinds, f_set = wc.mark_forced_subtitles(w_dest, fp_p, jt.get("mkvpropedit"))
                        m_list, to_rem, n_ass = wc.analyze_subtitle_tracks_packets(ff_p, fp_p, w_dest, do_clean=do_cln, convert_ass=convert_ass, kinds=sub_kinds)
                        if f_set - set(to_rem):
                            self.log(wc.T('w_id_forced_flag', job_id, len(f_set - set(to_rem))))

                        if to_rem or n_ass:
                            self.log(wc.T('w_id_post_processing_ffmpeg', job_id, len(to_rem)))
                            t_mkv = wc.choose_safe_postproc_temp_mkv(w_dest, orig_d if not use_relay_mode else "")
                            f_cmd = wc.build_postproc_ffmpeg_cmd(ff_p, w_dest, t_mkv, m_list, to_rem, convert_ass)
                            fp_rc = wc.run_tracked_subprocess(f_cmd, register_fn=_reg_pp, creationflags=CREATE_NO_WINDOW)

                            if fp_rc == 0 and os.path.exists(t_mkv):
                                w_dest, moved_out = wc.replace_output(w_dest, t_mkv)
                                if moved_out:
                                    use_local_write = False
                                s_rem, s_stat = wc.compute_subtitle_postproc_status(m_list, to_rem, job_node=job_node, auto_extract_forced_subs=auto_extract_forced_subs, kinds=sub_kinds, burn_in_respected=(burn_in_mode == "respect"))
                            else:
                                try:
                                    if os.path.exists(t_mkv):
                                        os.remove(t_mkv)
                                except Exception:
                                    pass
                                s_stat = "ERROR"
                        else:
                            s_rem, s_stat = wc.compute_subtitle_postproc_status(m_list, set(), job_node=job_node, auto_extract_forced_subs=auto_extract_forced_subs, kinds=sub_kinds, burn_in_respected=(burn_in_mode == "respect"))
                    except Exception:
                        s_stat = "ANALYZE_ERR"

                if _check_cancel(False):                   # zrušená při čištění titulků: zbytek úprav už nemá smysl (2.20.0-dev.17)
                    raise InterruptedError("Cancelled")
                if lpcm_tr and not err_ins:                # mkvmerge je složí s filmem
                    _gap_step(wc.T('w_ins_step_join'))
                    t_mkv = wc.choose_safe_postproc_temp_mkv(w_dest, orig_d if not use_relay_mode else "")
                    err_ins = src_audio.insert(w_dest, t_mkv, lpcm_tr, _run_ins)
                    _gap_step("")
                    if not err_ins:
                        w_dest, moved_out = wc.replace_output(w_dest, t_mkv)
                        if moved_out:
                            use_local_write = False
                        lpcm_c = wc.ffmpeg_audio_track_counts(lpcm_tr)[0]   # štítek „LPCM 1:1“ jen pro LPCM/PCM, ne jádro DTS
                if err_ins:
                    encode_completed_ok = False
                    if _check_cancel(True):
                        raise InterruptedError("Cancelled")
                    self.log(f"ID {job_id}: {err_ins}")
                    if pm_done and _pm_try == 0:
                        self.log(wc.T('w_id_premux_audit_fallback', job_id, err_ins))
                        continue
                    raise src_audio.failure(err_ins)

                if is_mkv_output:
                    wc.sync_mkv_audio_titles(w_dest, mkvpropedit_bin=jt.get("mkvpropedit"))
                    wc.check_mkv_edits(w_dest)
                # Kontrola výstupních stop před nahráním na cílové úložiště
                audit_ok, audit_detail = wc.verify_output_stream_contract(
                    w_dest, job_node, root_item=it, ffprobe_bin=jt.get("ffprobe"), auto_clean_empty_subs=auto_clean_empty_subs,
                    burn_in_respected=(burn_in_mode == "respect"), dts_hd_mode=dts_hd_mode, premux_used=pm_done,
                    lpcm_tracks=lpcm_tr
                )
                if not audit_ok:
                    encode_completed_ok = False
                    err_audit_msg = wc.T('w_stream_audit_failed_output', audit_detail)
                    self.log(f"ID {job_id}: {err_audit_msg}")
                    if pm_done and _pm_try == 0 and not _check_cancel(False):
                        self.log(wc.T('w_id_premux_audit_fallback', job_id, audit_detail))
                        continue
                    raise wc.OutputCheckFailure(err_audit_msg)
                elif audit_detail == wc.STREAM_AUDIT_SKIPPED:
                    self.log(wc.T('w_id_stream_audit_skipped', job_id))
                else:
                    self.log(wc.T('w_id_output_stream_contract', job_id, audit_detail))
                err_hole_msg = src_audio.finish(w_dest, lpcm_tr, cancel_fn=lambda: _check_cancel(False), step_fn=_gap_step)
                if _check_cancel(False):                   # zrušená úloha: kontrola nedoběhla, film se nesmí dostat do Outputs (2.19.0-dev.7)
                    raise InterruptedError("Cancelled")
                if err_hole_msg:
                    encode_completed_ok = False
                    self.log(f"ID {job_id}: {err_hole_msg}")
                    raise wc.OutputCheckFailure(err_hole_msg)
                _set_audio_dev(hbo)
                # Obraz proti zdroji a slibu HandBrake (2.16.0-dev.29): HDR, barvy, bity, Dolby Vision, HDR10+
                pic = wc.picture_check(hbo, cmd, w_dest, ffprobe_bin=jt.get("ffprobe"),
                                       disc_dv=wc.job_disc_dv(it) if (is_disc and not pm_done) else 0)
                if pic["level"] == "error":
                    encode_completed_ok = False
                    err_pic_msg = wc.T('w_picture_failed_output', wc.picture_problem_text(pic))
                    self.log(f"ID {job_id}: {err_pic_msg}")
                    raise wc.OutputCheckFailure(err_pic_msg)
                if pic["level"] == "warn":
                    job_devs.extend(wc.picture_devs(pic))
                    self.log(wc.T('w_id_picture_warn', job_id, wc.picture_label(pic["out"]), wc.picture_problem_text(pic)))
                elif pic["level"] == "ok":
                    self.log(wc.T('w_id_picture_ok', job_id, wc.picture_label(pic["out"])))
                break

            wc.mark_encoded(self.active_jobs, self.jobs_lock, job_id)
            if encode_completed_ok and self.is_running:
                shutil.rmtree(os.path.join(j_tmp, "SOURCE"), ignore_errors=True)
                wc.SHARED_SOURCES.release(shared_src_e, job_id)
                shared_src_e = None

                # zvuk, který začíná pozdě: doplnit ticho (2.18.0-dev.5) – před statistikami, ať odpovídají výslednému souboru
                gap_added = []
                if payload_gap_fill:
                    gp = wc.fill_audio_gap(w_dest, jt, j_tmp, cancel_fn=lambda: _check_cancel(False), step_fn=_gap_step,
                                           log_fn=lambda m: self.log(f"ID {job_id}: {m}"),
                                           fetch_fn=lambda: wc.sync_windows_package_files(self.config["server_url"], os.path.dirname(os.path.abspath(__file__)), api_request, log_fn=self.log))
                    job_devs.extend(gp["devs"])
                    gap_added = gp["added"]
                    if _check_cancel(False):               # zrušená při doplňování zvuku (2.20.0-dev.17)
                        raise InterruptedError("Cancelled")

                # Zápis MKV statistik a měření výsledného bitratu (pouze pro .mkv)
                m_stats_ok = False
                if write_mkv_stats and wc.output_is_mkv(w_dest):
                    m_stats_ok = wc.write_mkv_statistics_tags(w_dest, mkvpropedit_bin=jt.get("mkvpropedit"))
                    if m_stats_ok:
                        self.log(wc.T('w_id_mkv_track_statistics', job_id))
                # Technické údaje o převodu v globálních tazích MKV (2.16.0-dev.3) – chyba převod nezastaví
                if encoding_tags is not None and wc.output_is_mkv(w_dest):
                    et_ok, et_msg = wc.write_encoding_tags(w_dest, encoding_tags, cmd, "", ffprobe_bin=jt.get("ffprobe"),
                                                           mkvpropedit_bin=jt.get("mkvpropedit"), hb_bin=jt.get("hbcli"))
                    self.log(wc.T('w_id_encoding_tags' if et_ok else 'w_id_encoding_tags_failed', job_id, et_msg))

                v_out, a_out = wc.probe_media_bitrates(w_dest, ffprobe_bin=jt.get("ffprobe"))
                wc.check_mkv_edits(w_dest)           # rozepsaný film neuložit (2.18.0-dev.4)
                if _check_cancel(False):                   # zrušená při posledních úpravách (2.19.0-dev.7)
                    raise InterruptedError("Cancelled")
                o_sz = wc.get_file_size(w_dest)
                dur = time.time() - t0

                # Detekce neefektivní komprese (vyšší bitrate než zdroj)
                is_ineff = (v_in > 0 and v_in != 2500 and v_out >= v_in)
                f_dest_rep = None
                relay_sub = "/".join(out_parts)
                if is_ineff and ineffective_action and ineffective_action != "none":
                    f_fn = d_base
                    if ineffective_action in ("prefix", "both") and ineffective_prefix and not f_fn.startswith(ineffective_prefix):
                        f_fn = f"{ineffective_prefix}{f_fn}"
                    t_odir = os.path.join(st_p, *out_parts)
                    if ineffective_action in ("subfolder", "both") and ineffective_subfolder:
                        # složka „ke kontrole“ v kořeni Outputs, uvnitř složka filmu (knihovna ji neuvidí, struktura zůstane)
                        relay_sub = "/".join([ineffective_subfolder] + out_parts)
                        t_odir = os.path.join(st_p, ineffective_subfolder, *out_parts)
                        if not use_relay_mode:
                            os.makedirs(t_odir, exist_ok=True)
                    d_base = f_fn
                    orig_d = os.path.normpath(os.path.join(t_odir, f_fn))
                    tmp_orig_d = orig_d + ".tmp"
                    f_dest_rep = orig_d
                    self.log(wc.T('w_id_output_bitrate_source', job_id, v_in, v_out, orig_d))

                complete_pl = {
                    "version": CURRENT_VERSION,
                    "src_size_bytes": int(src_sz),
                    "out_size_bytes": int(o_sz),
                    "duration_sec": int(round(dur)),
                    "subs_removed": int(s_rem),
                    "subs_status": s_stat,
                    "v_bitrate_in_kbps": int(v_in),
                    "a_bitrate_in_kbps": int(a_in),
                    "v_bitrate_out_kbps": int(v_out),
                    "a_bitrate_out_kbps": int(a_out),
                    "mkv_stats_written": bool(m_stats_ok),
                    "lpcm_tracks_muxed": int(lpcm_c),
                    "premux_applied": bool(pm_done),
                    "premux_status": pm_stat,
                    "final_dest_path": f_dest_rep,
                    "devs": list(job_devs),               # odchylky od Nastavení (2.16.0-dev.14, R5)
                    "out_tracks": wc.with_picture(wc.output_tracks(w_dest, ffprobe_bin=jt.get("ffprobe"), gap_added=gap_added), pic),   # skutečné stopy (2.16.0-dev.18, N9) a obraz (dev.29)
                }

                # Koordinace volného místa na výstupu (Storage Guard) a přesun do Outputs
                if use_local_write:
                    if not use_relay_mode:
                        if orig_d.startswith("\\\\") and not os.path.isdir(st_p):
                            self.ensure_smb_shares_connected()
                        self.recheck_shares()
                        if not self.outputs_direct():    # Outputs mezitím zmizelo: hotový film nečeká, odnese ho Manager
                            use_relay_mode = True
                            self.log(wc.T('w_id_outputs_by_manager', job_id))
                    slot_allowed = True
                    hold_reason = ""
                    try:
                        ru = api_request(
                            "POST", f"{self.config['server_url']}/api/jobs/{job_id}/request_upload",
                            json={"worker_name": self.config["worker_name"], "out_size_bytes": int(o_sz), "force": False},
                            timeout=8
                        )
                        if ru.status_code == 200:
                            rd = ru.json()
                            slot_allowed = bool(rd.get("allowed", True))
                            hold_reason = rd.get("reason") or ""
                    except Exception:
                        pass

                    meta_obj = {
                        "job_id": job_id,
                        "job_temp_dir": j_tmp,
                        "w_dest": w_dest,
                        "orig_d": orig_d,
                        "out_size_bytes": int(o_sz),
                        "use_relay_output": use_relay_mode,
                        "relay_subfolder": relay_sub,
                        "complete_payload": complete_pl
                    }
                    if not slot_allowed:
                        self.log(wc.T('w_id_storage_guard_target_2', job_id, hold_reason))
                        wc.save_held_job_meta(j_tmp, meta_obj)
                        with self.held_lock:
                            self.held_jobs[job_id] = meta_obj
                        self.update_job_ui(job_id, "hold", 100.0, total_b=o_sz)
                        keep_temp_for_disk_hold = True
                        return

                    # Před zahájením kopírování uložíme held_job_meta.json jako pojistku proti pádu/restartu uprostřed přenosu
                    saved_meta_obj = meta_obj
                    wc.save_held_job_meta(j_tmp, meta_obj)

                    try:
                        api_request("POST", f"{self.config['server_url']}/api/jobs/{job_id}/copying", timeout=5)
                    except Exception:
                        pass

                    self.update_job_ui(job_id, "save", total_b=o_sz)
                    last_cpy_ui = [0.0, -1, 0.0]

                    def _on_cpy_prog(prog, spd, copied_b, elap_s, now_t):
                        with self.jobs_lock:
                            if job_id in self.active_jobs:
                                self.active_jobs[job_id]["progress"] = prog
                                self.active_jobs[job_id]["fps_current"] = 0.0
                                self.active_jobs[job_id]["fps_avg"] = 0.0
                                self.active_jobs[job_id]["speed_mbps"] = round(spd, 2)
                                self.active_jobs[job_id]["transferred_bytes"] = copied_b
                                self.active_jobs[job_id]["src_size_bytes"] = o_sz
                                self.active_jobs[job_id]["elapsed_sec"] = elap_s
                        if now_t - last_cpy_ui[0] > 0.6:
                            self.update_job_ui(job_id, "save", prog, speed=spd, done_b=copied_b, total_b=o_sz, elapsed=elap_s)
                            last_cpy_ui[0] = now_t
                        if int(prog) >= last_cpy_ui[1] + 5 and now_t - last_cpy_ui[2] > 5.0:
                            self.log(wc.T('w_copying_outputs_mb_s', f'{prog:.1f}', f'{spd:.1f}'))
                            last_cpy_ui[1] = int(prog)
                            last_cpy_ui[2] = now_t

                    try:
                        if use_relay_mode:
                            self.log(wc.T('w_id_uploading_finished_video', job_id))
                            rel_res = wc.relay_upload_output_to_manager(
                                self.config["server_url"].rstrip("/"), job_id, self.config["worker_name"],
                                w_dest, d_base, relay_sub, _check_cancel, _on_cpy_prog, log_fn=self.log
                            )
                            if rel_res.get("final_dest_path"):
                                complete_pl["final_dest_path"] = rel_res["final_dest_path"]
                            self.log(wc.T('w_id_http_relay_upload', job_id))
                        else:
                            self.log(wc.T('w_id_encoding_finished_moving', job_id))
                            os.makedirs(os.path.dirname(orig_d), exist_ok=True)
                            wc.copy_path_with_progress(w_dest, tmp_orig_d, o_sz, _check_cancel, _on_cpy_prog)
                            final_d = wc.place_output_file(tmp_orig_d, orig_d, job_id)
                            if final_d != orig_d:
                                self.log(wc.T('w_out_saved_new_name', job_id, os.path.basename(orig_d), os.path.basename(final_d)))
                                complete_pl["final_dest_path"] = final_d
                            meta_obj["final_d"] = final_d          # pád před potvrzením → held smyčka soubor znovu nekopíruje
                            wc.save_held_job_meta(j_tmp, meta_obj)
                            self.log(wc.T('w_id_finished_saved_as', job_id))
                    except OSError as ose:
                        try:
                            if os.path.exists(tmp_orig_d):
                                os.remove(tmp_orig_d)
                        except Exception:
                            pass
                        win_err = getattr(ose, "winerror", 0)
                        if ose.errno == errno.ENOSPC or win_err == 112 or "space" in str(ose).lower():
                            h_msg = wc.T('w_out_disk_space_while', ose)
                            self.log(f"ID {job_id} [Storage Guard]: {h_msg}")
                            meta_obj = {
                                "job_id": job_id,
                                "job_temp_dir": j_tmp,
                                "w_dest": w_dest,
                                "orig_d": orig_d,
                                "out_size_bytes": int(o_sz),
                                "use_relay_output": use_relay_mode,
                                "relay_subfolder": relay_sub,
                                "complete_payload": complete_pl
                            }
                            wc.save_held_job_meta(j_tmp, meta_obj)
                            with self.held_lock:
                                self.held_jobs[job_id] = meta_obj
                            self.update_job_ui(job_id, "hold", 100.0, total_b=o_sz)
                            try:
                                api_request(
                                    "POST", f"{self.config['server_url']}/api/jobs/{job_id}/waiting_disk",
                                    json={
                                        "worker_name": self.config["worker_name"], "out_size_bytes": int(o_sz),
                                        "src_size_bytes": int(src_sz), "v_bitrate_in_kbps": int(v_in),
                                        "a_bitrate_in_kbps": int(a_in), "v_bitrate_out_kbps": int(v_out),
                                        "a_bitrate_out_kbps": int(a_out), "reason": h_msg
                                    }, timeout=5
                                )
                            except Exception:
                                pass
                            keep_temp_for_disk_hold = True
                            return
                        raise
                else:
                    if orig_d.startswith("\\\\") and not os.path.isdir(st_p):
                        self.ensure_smb_shares_connected()
                    os.makedirs(os.path.dirname(orig_d), exist_ok=True)
                    # záznam jako u přenosu z Temp: výpadek složky nebo konec workeru před potvrzením film nezahodí (2.19.0-dev.7)
                    saved_meta_obj = {"job_id": job_id, "job_temp_dir": j_tmp, "w_dest": w_dest, "orig_d": orig_d, "out_size_bytes": int(o_sz),
                                      "use_relay_output": use_relay_mode, "relay_subfolder": relay_sub, "complete_payload": complete_pl}
                    wc.save_held_job_meta(j_tmp, saved_meta_obj)
                    if os.path.abspath(w_dest) != os.path.abspath(orig_d):
                        final_d = wc.place_output_file(w_dest, orig_d, job_id)
                        if final_d != orig_d:
                            self.log(wc.T('w_out_saved_new_name', job_id, os.path.basename(orig_d), os.path.basename(final_d)))
                            complete_pl["final_dest_path"] = final_d
                        w_dest = final_d
                        saved_meta_obj.update(w_dest=final_d, final_d=final_d)
                        wc.save_held_job_meta(j_tmp, saved_meta_obj)
                    self.log(wc.T('w_id_finished_renamed_clean', job_id))

                # Potvrzení dokončení úlohy Manageru
                confirmed = False
                while self.is_running:
                    try:
                        r = api_request(
                            "POST", f"{self.config['server_url']}/api/jobs/{job_id}/complete",
                            json=complete_pl,
                            timeout=5
                        )
                        if r.status_code == 200:
                            confirmed = True
                            break
                        if wc.is_own_manager_refusal(r):
                            self.log(f"ID {job_id}: Manager rejected /complete (HTTP {r.status_code}) - stopping retry.")
                            confirmed = True
                            break
                        time.sleep(5)
                    except Exception:
                        time.sleep(5)
                if confirmed:
                    self.note_job_done(job_id, time.time() - t0)
                if not confirmed and saved_meta_obj:
                    # worker končí dřív, než Manager dokončení potvrdil: záznam v Temp zůstane a potvrdí se po startu
                    keep_temp_for_disk_hold = True

        except InterruptedError:
            if saved_meta_obj and not self.is_running and w_dest and os.path.isfile(w_dest):
                # worker končí uprostřed ukládání hotového filmu (2.16.0-dev.19): film zůstane v Temp a po dalším startu
                # se uloží – dřív se smazal a film se převáděl znovu
                self.log(wc.T('w_finished_kept_for_restart', job_id))
                keep_temp_for_disk_hold = True
            else:
                self.log(wc.T('w_job_cleanly_cancelled_temp', job_id))
        except Exception as e:
            if not self.is_job_cancelled(job_id):
                # Záchrana hotového videa při chybě uložení (mimo selhání auditu stop)
                away = bool(saved_meta_obj) and wc.held_in_place(w_dest, j_tmp) and not os.path.isfile(w_dest) and not self.outputs_direct()     # hotový film leží ve složce, která právě vypadla
                if encode_completed_ok and w_dest and not isinstance(e, wc.OutputCheckFailure) and (away or os.path.isfile(w_dest) and os.path.getsize(w_dest) > 256 * 1024):
                    o_sz = saved_meta_obj["out_size_bytes"] if away else os.path.getsize(w_dest)
                    h_msg = wc.T('w_encoding_finished_but_post', e, f'{o_sz / 1024 ** 3:.1f}')
                    self.log(f"ID {job_id} [RESCUE]: {h_msg}")
                    if isinstance(saved_meta_obj, dict) and saved_meta_obj.get("complete_payload"):
                        meta_obj = dict(saved_meta_obj)
                        meta_obj["out_size_bytes"] = int(o_sz)
                    else:
                        meta_obj = {
                            "job_id": job_id,
                            "job_temp_dir": j_tmp,
                            "w_dest": w_dest,
                            "orig_d": orig_d or os.path.join(self.get_outputs_dir() or j_tmp, os.path.basename(w_dest)),
                            "out_size_bytes": int(o_sz),
                            "use_relay_output": use_relay_mode,
                            "relay_subfolder": "/".join(out_parts),
                            "complete_payload": {
                                "version": CURRENT_VERSION,
                                "src_size_bytes": int(src_sz),
                                "out_size_bytes": int(o_sz),
                                "duration_sec": int(round(time.time() - t0)),
                                "subs_removed": 0,
                                "subs_status": "OK",
                                "v_bitrate_in_kbps": int(v_in),
                                "a_bitrate_in_kbps": int(a_in),
                                "v_bitrate_out_kbps": 0,
                                "a_bitrate_out_kbps": 0,
                                "mkv_stats_written": False,
                                "lpcm_tracks_muxed": 0,
                                "premux_applied": bool(pm_done),
                                "premux_status": pm_stat,
                                "final_dest_path": None
                            }
                        }
                    wc.save_held_job_meta(j_tmp, meta_obj)
                    with self.held_lock:
                        self.held_jobs[job_id] = meta_obj
                    self.update_job_ui(job_id, "hold", 100.0, total_b=o_sz)
                    try:
                        api_request(
                            "POST", f"{self.config['server_url']}/api/jobs/{job_id}/waiting_disk",
                            json={"worker_name": self.config["worker_name"], "out_size_bytes": int(o_sz), "src_size_bytes": int(src_sz), "reason": h_msg},
                            timeout=5
                        )
                    except Exception:
                        pass
                    keep_temp_for_disk_hold = True
                elif self._ended_by_windows():
                    # HandBrake ukončily Windows při vypínání (2.16.0-dev.19) – není to chyba úlohy, pokus se nepočítá
                    self.log(wc.T('w_job_ended_by_windows', job_id))
                    self.report_leaving("shutdown")
                else:
                    if isinstance(e, wc.DolbyVisionLost):
                        self.log(wc.T('w_id_no_dv_' + e.why, job_id, e.profile))
                    else:
                        self.log(wc.T('w_job_error', job_id, traceback.format_exc()))
                    try:
                        api_request("POST", f"{self.config['server_url']}/api/jobs/{job_id}/error", json=wc.job_error_body(e, net_src, CURRENT_VERSION), timeout=5)
                    except Exception:
                        pass
        finally:
            try:
                wc.SHARED_SOURCES.release(shared_src_e, job_id)      # sdílenou kopii zdroje pustit vždy (i při chybě a zrušení)
                wc.clear_pending_audio_titles(w_dest)
                if not keep_temp_for_disk_hold:
                    try:
                        if os.path.exists(j_tmp):
                            shutil.rmtree(j_tmp, ignore_errors=True)
                    except Exception:
                        pass
                    wc.drop_held_output({"w_dest": w_dest, "job_temp_dir": j_tmp})
                    for _lo in (tmp_orig_d, (orig_d + ".clean.tmp.mkv") if orig_d else "", (tmp_orig_d + ".clean.tmp.mkv") if tmp_orig_d else "", *wc.insert_leftovers(orig_d)):
                        try:
                            if _lo and os.path.exists(_lo):
                                os.remove(_lo)
                        except Exception:
                            pass
                    self.remove_job_ui(job_id)
            finally:
                with self.jobs_lock:
                    self.active_jobs.pop(job_id, None)
                self.update_pause_encode_btn_ui()
                self.refresh_tray_and_window_icon()
                self.force_update_check = True


def run_ota_selftest(stage_dir: str, target_ver: str):
    """O1: novou verzi z app/ota_stage zkusmo načte v samostatném procesu (worker.pyw --selftest).
    Vrací (ok, detail). Projde jen s kódem 0 a výsledkem selftest_result.json pro cílovou verzi."""
    py = os.path.join(os.path.dirname(sys.executable), "python.exe")
    if not os.path.isfile(py):
        py = sys.executable
    res_p = os.path.join(stage_dir, "selftest_result.json")
    try:
        cp = subprocess.run([py, os.path.join(stage_dir, "worker.pyw"), "--selftest"], cwd=stage_dir, timeout=120,
                            creationflags=CREATE_NO_WINDOW, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    except subprocess.TimeoutExpired:
        return False, "timeout 120 s"
    except Exception as e:
        return False, str(e)[:300]
    try:
        with open(res_p, "r", encoding="utf-8") as f:
            res = json.load(f)
    except Exception:
        res = {}
    if cp.returncode == 0 and res.get("ok") and str(res.get("version") or "") == str(target_ver):
        return True, ""
    tail = [ln for ln in (cp.stdout or b"").decode("utf-8", errors="replace").splitlines() if ln.strip()][-4:]
    return False, (str(res.get("error") or "") or " | ".join(tail) or f"exit code {cp.returncode}")[:400]


def run_selftest() -> int:
    """--selftest: celý modul je načtený z app/ota_stage (importy, sdílené jádro); ověří se jádro, překlady,
    okno Tk a to, že se tato verze umí dál aktualizovat. Výsledek do selftest_result.json. Nic se nespouští."""
    problems = []
    try:
        if str(getattr(wc, "CURRENT_VERSION", "")) != CURRENT_VERSION:
            problems.append(f"worker_core {getattr(wc, 'CURRENT_VERSION', '?')} != {CURRENT_VERSION}")
        for fn in ("stage_windows_update", "build_windows_update_bat", "evaluate_ota_attempt", "update_retry_note",
                   "update_retry_view", "build_hb_cmd_from_windows_json", "init_worker_identity", "init_manager_binding",
                   "win_install_root", "win_cmd_worker_target", "win_ref_is_ours_or_stale", "win_same_dir",
                   "win_path_inside", "win_path_inside_garbled", "decode_console_output", "default_ui_lang",
                   "GpuProbe", "job_hw_encoder_name", "GpuLoadMonitor", "HandBrakeFailure", "OutputCheckFailure",
                   "job_error_phase", "job_range_from_manager", "job_card_info", "encoder_short_label", "report_leaving"):
            if not callable(getattr(wc, fn, None)):
                problems.append(f"worker_core.{fn} missing")
        for m in ("worker_loop", "heartbeat_loop", "collect_diagnostics", "request_update_now", "_ota_after_start"):
            if not callable(getattr(HandBrakeWorkerApp, m, None)):
                problems.append(f"HandBrakeWorkerApp.{m} missing")
        with open(os.path.join(_this_dir, "locales.js"), "r", encoding="utf-8-sig") as f:
            if not wc.parse_locales_js_text(f.read()):
                problems.append("locales.js empty")
        _r = tk.Tk()
        _r.withdraw()
        # okno z vlastních prvků: od každého druhu jeden (2.16.0-dev.19)
        _r.configure(bg=TH.bg)                              # prvky berou barvu od rodiče; výchozí barva Windows není #rrggbb
        _ui = UiKit(_r)
        _scr = UiScroll(_r, _ui)
        _card = UiCard(_scr.body, _ui)
        _card.pack(fill="x")
        _var, _txt = tk.BooleanVar(_r, True), tk.StringVar(_r, "a")
        for _w in (UiButton(_card.body, _ui, "a", icon="cog"), UiSwitch(_card.body, _ui, _var),
                   UiSegment(_card.body, _ui, [("a", "a"), ("b", "b")], _txt), UiEntry(_card.body, _ui, _txt), _UiBanner(_card.body, _ui)):
            _w.pack()
        _scr.pack(fill="both", expand=True)
        _r.update_idletasks()
        _r.destroy()
    except Exception as e:
        problems.append(f"{type(e).__name__}: {e}")
    res = {"ok": not problems, "version": CURRENT_VERSION, "error": "; ".join(problems)[:1500]}
    try:
        with open(os.path.join(_this_dir, "selftest_result.json"), "w", encoding="utf-8") as f:
            json.dump(res, f)
    except Exception:
        return 1
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    if SELFTEST:
        os._exit(run_selftest())
    _cli_restore_state = ""
    _is_bg_boot = False
    _is_desktop_takeover = False
    _is_autostart_login = False
    for _arg in sys.argv[1:]:
        _a = str(_arg or "").strip()
        if _a.startswith("--restore-state="):
            _cli_restore_state = _a.split("=", 1)[1].strip().lower()
        elif _a == "--bg-boot":
            _is_bg_boot = True
        elif _a == "--desktop-takeover":
            _is_desktop_takeover = True
        elif _a == "--autostart-login":
            _is_autostart_login = True

    _my_sess = 0 if _is_bg_boot else get_current_windows_session_id()
    _wait_session0_handover = False
    _SINGLE_INSTANCE_MUTEX, _already_exists = acquire_worker_single_instance_mutex()
    if _already_exists:
        # The running worker reads its commands from ITS app folder – with a second copy of the worker in another
        # folder (registry AppDir), the command has to go there, not into this copy's folder.
        _ipc_dir = _running_worker_app_dir(APP_ROOT_PATH)
        _other_copy = _ipc_dir != APP_ROOT_PATH
        _ipc_state = os.path.join(_ipc_dir, os.path.basename(IPC_STATE_FILE))
        _ipc_cmd = os.path.join(_ipc_dir, os.path.basename(IPC_CMD_FILE))
        _running_sess = 1
        _running_bg = False
        _running_pid = 0
        try:
            if os.path.isfile(_ipc_state):
                with open(_ipc_state, "r", encoding="utf-8") as _rf:
                    _st = json.load(_rf) or {}
                _running_sess = int(_st.get("session_id", 1))
                _running_bg = bool(_st.get("bg_boot", False))
                _running_pid = int(_st.get("pid") or 0)
        except Exception:
            pass
        if not _other_copy and (_running_sess == 0 or _running_bg) and _my_sess >= 1 and (_running_pid == 0 or _is_windows_pid_alive(_running_pid)):
            try:
                with open(_ipc_cmd, "w", encoding="utf-8") as _wf:
                    json.dump({"cmd": "DESKTOP_TAKEOVER", "requester_pid": os.getpid(), "ts": time.time()}, _wf)
            except Exception:
                pass
            _wait_session0_handover = True
        else:
            if not _is_bg_boot and not _is_desktop_takeover and not _is_autostart_login:
                try:
                    with open(_ipc_cmd, "w", encoding="utf-8") as _wf:
                        json.dump({"cmd": "SHOW_WINDOW", "ts": time.time()}, _wf)
                except Exception:
                    pass
                if _other_copy:
                    _show_other_copy_running(wc.win_install_root(_ipc_dir) if wc else _ipc_dir)
            sys.exit(0)
    elif _my_sess >= 1 and os.path.isfile(IPC_STATE_FILE):
        # Záloha pro případ, že Session 0 a Session 1 nesdílely Global mutex: ověřit živý PID ze souboru
        try:
            with open(IPC_STATE_FILE, "r", encoding="utf-8") as _rf:
                _st = json.load(_rf) or {}
            _st_pid = int(_st.get("pid") or 0)
            if (_st.get("bg_boot") or int(_st.get("session_id", 1)) == 0) and _st_pid != os.getpid() and _is_windows_pid_alive(_st_pid):
                with open(IPC_CMD_FILE, "w", encoding="utf-8") as _wf:
                    json.dump({"cmd": "DESKTOP_TAKEOVER", "requester_pid": os.getpid(), "ts": time.time()}, _wf)
                _wait_session0_handover = True
        except Exception:
            pass

    _hbw_register_install(APP_ROOT_PATH)     # this copy runs → it is the installation other copies refer to
    root = tk.Tk()
    root.withdraw()
    # Kill-on-close Job Object: HandBrakeCLI / ffmpeg / mkvmerge / 7z se ukončí i při
    # pádu nebo násilném ukončení workeru (žádné osiřelé procesy držící soubory v Temp).
    wc.install_windows_kill_on_close_job()
    app = HandBrakeWorkerApp(
        root,
        cli_restore_state=_cli_restore_state,
        is_bg_boot=_is_bg_boot,
        is_desktop_takeover=_is_desktop_takeover,
        is_autostart_login=_is_autostart_login,
        wait_session0_handover=_wait_session0_handover,
    )
    root.mainloop()