# ==============================================================================
# HB CLUSTER - NÁHLEDY NA MANAGERU (frames_local.py, 2.16.0-dev.7)
# ==============================================================================
"""
Samostatný proces pro Manager (prep_frames.run_local): když náhledy, měření zrna, porovnání zvuku nebo ukázku se zvukem nedělá worker,
udělá je Manager stejným kódem jako worker (workers/worker_core.svc_frames, svc_grain, svc_roles, svc_clip). Ze standardního vstupu přečte JSON
{"args": úloha náhledů, "src": zdroj, "hb_src": zdroj pro HandBrakeCLI, "work_dir": dočasná složka v /data,
 "tools": {"ffmpeg", "hbcli"}} a na výstup vypíše výsledek ve stejném tvaru, jaký worker posílá Manageru.
Modul workeru se do procesu Manageru nenačítá – běží jen tady (jako náhled příkazu, cli_preview.py).
"""
import json
import os
import subprocess
import sys


def main() -> int:
    here = os.path.dirname(os.path.abspath(__file__))
    sys.path.insert(0, os.path.join(here, "workers"))
    req = json.loads(sys.stdin.read() or "{}")
    import worker_core as wc            # noqa: E402 – až po úpravě sys.path
    args = req.get("args") or {}
    if req.get("kind") == "grain":      # měření zrna (2.20.0-dev.1)
        res = {"ok": False, "p": [], "err": "bad_task"}
        if wc.grain_args_ok(args):
            res = wc.svc_grain(args, req.get("tools") or {}, str(req.get("src") or ""), str(req.get("work_dir") or ""), popen_kw={"stdin": subprocess.DEVNULL})
        sys.stdout.write(json.dumps(res))
        return 0
    if req.get("kind") == "roles":      # komentář a zvukový popis podle zvuku (2.20.0-dev.3)
        res = {"ok": False, "p": [], "err": "bad_task"}
        if wc.roles_args_ok(args):
            res = wc.svc_roles(args, req.get("tools") or {}, str(req.get("src") or ""), str(req.get("work_dir") or ""), popen_kw={"stdin": subprocess.DEVNULL})
        sys.stdout.write(json.dumps(res))
        return 0
    if req.get("kind") == "clip":       # ukázka se zvukem (2.20.0-dev.12)
        res = {"ok": False, "err": "bad_task"}
        if wc.clip_args_ok(args):
            res = wc.svc_clip(args, req.get("tools") or {}, str(req.get("hb_src") or req.get("src") or ""), str(req.get("work_dir") or ""), popen_kw={"stdin": subprocess.DEVNULL})
        sys.stdout.write(json.dumps(res))
        return 0
    if not wc.frames_args_ok(args):
        sys.stdout.write(json.dumps({"ok": False, "frames": [], "err": "bad_task"}))
        return 0
    # S5 (2.16.0-dev.16, AUD-3.1): FFmpeg a HandBrakeCLI zůstanou ve skupině procesů tohoto procesu – Manager při
    # vypršení času nebo zrušení ukončí celou skupinu (prep.kill_tree). Dřív si nástroje založily vlastní skupinu
    # (svc_popen_kwargs) a po zabití frames_local běžely na Manageru dál.
    res = wc.svc_frames(args, req.get("tools") or {}, str(req.get("src") or ""), str(req.get("work_dir") or ""),
                        hb_src=str(req.get("hb_src") or ""), popen_kw={"stdin": subprocess.DEVNULL})
    sys.stdout.write(json.dumps(res))
    return 0


if __name__ == "__main__":
    sys.exit(main())
