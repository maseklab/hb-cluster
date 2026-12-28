# ==============================================================================
# HB CLUSTER - NÁHLED PŘÍKAZU HANDBRAKECLI PRO EDITOR ÚLOH (cli_preview.py, 2.16.0-dev.3)
# ==============================================================================
"""
Samostatný proces pro Manager (job_editor.preview): ze standardního vstupu přečte JSON
{"item": položka fronty, "dts_hd_mode", "burn_in_mode", "auto_extract_forced"} a na výstup vypíše
{"cli": [argumenty HandBrakeCLI], "dts_drop": [indexy zvukových stop, které by sloučení DTS vynechalo]}.

Příkaz sestaví stejný převodník jako na workeru (workers/worker_core.build_hb_cmd_from_windows_json), takže editor
ukazuje přesně to, co worker spustí (bez Pre-Muxu a místních cest workeru). Modul workeru se do procesu Manageru
nenačítá – běží jen tady, v krátkém samostatném procesu.
"""
import copy
import json
import os
import sys


def main() -> int:
    here = os.path.dirname(os.path.abspath(__file__))
    sys.path.insert(0, os.path.join(here, "workers"))
    req = json.loads(sys.stdin.read() or "{}")
    item = req.get("item") or {}
    task = copy.deepcopy(item.get("Task") or {})
    import worker_core as wc            # noqa: E402 – až po úpravě sys.path
    src = str(task.get("Source") or "")
    dst = str(task.get("Destination") or "output.mkv").replace("\\", "/")
    mode = str(req.get("dts_hd_mode") or "keep_both")
    try:
        cli = wc.build_hb_cmd_from_windows_json(
            "HandBrakeCLI", task, src, dst, bool(req.get("auto_extract_forced")), set(), root_item=item,
            burn_in_mode=str(req.get("burn_in_mode") or "separate"), dts_hd_mode=mode, marker_dir="",
            hb_version=str(req.get("hb_version") or ""))
    except wc.HbTooOld as e:           # úloha potřebuje HandBrake 1.12, Manager má starší (2.17.0-dev.1)
        sys.stdout.write(json.dumps({"cli": [], "dts_drop": [], "error": f"HandBrake 1.12: {e}"}, ensure_ascii=False))
        return 0
    drop = []
    try:
        drop = sorted(int(x) for x in wc.find_redundant_dts_core_indices(task, item))
    except Exception:                  # noqa: BLE001 – náhled nesmí spadnout kvůli vedlejšímu údaji
        drop = []
    sys.stdout.write(json.dumps({"cli": [str(x) for x in cli], "dts_drop": drop}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
