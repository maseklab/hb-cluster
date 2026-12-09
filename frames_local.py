# ==============================================================================
# HB CLUSTER - NÁHLEDY NA MANAGERU (frames_local.py, 2.16.0-dev.7)
# ==============================================================================
"""
Samostatný proces pro Manager (prep_frames.run_local): když náhledy nedělá worker, udělá je Manager stejným kódem jako
worker (workers/worker_core.svc_frames). Ze standardního vstupu přečte JSON
{"args": úloha náhledů, "src": zdroj, "hb_src": zdroj pro HandBrakeCLI, "work_dir": dočasná složka v /data,
 "tools": {"ffmpeg", "hbcli"}} a na výstup vypíše výsledek ve stejném tvaru, jaký worker posílá Manageru.
Modul workeru se do procesu Manageru nenačítá – běží jen tady (jako náhled příkazu, cli_preview.py).
"""
import json
import os
import sys


def main() -> int:
    here = os.path.dirname(os.path.abspath(__file__))
    sys.path.insert(0, os.path.join(here, "workers"))
    req = json.loads(sys.stdin.read() or "{}")
    import worker_core as wc            # noqa: E402 – až po úpravě sys.path
    args = req.get("args") or {}
    if not wc.frames_args_ok(args):
        sys.stdout.write(json.dumps({"ok": False, "frames": [], "err": "bad_task"}))
        return 0
    res = wc.svc_frames(args, req.get("tools") or {}, str(req.get("src") or ""), str(req.get("work_dir") or ""),
                        hb_src=str(req.get("hb_src") or ""))
    sys.stdout.write(json.dumps(res))
    return 0


if __name__ == "__main__":
    sys.exit(main())
