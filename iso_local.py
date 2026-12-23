# ==============================================================================
# HB CLUSTER - ISO, KTERÉ HANDBRAKE ANI 7-ZIP NEOTEVŘOU (iso_local.py, 2.17.0-dev.8)
# ==============================================================================
"""
Samostatný proces pro Manager (prep._iso_local): Blu-ray v ISO s metadaty UDF zapsanými starším způsobem přečte stejným
kódem jako worker (workers/worker_core.py – UdfImage, iso_scan_view). Ze standardního vstupu přečte JSON
  {"op": "tree", "src": iso, "out": složka}      malé soubory disku do složky → {"ok", "listing", "label"}
  {"op": "view", "src": iso, "out": složka, "items": [[playlist, náhledů]], "scale": 1.0}   složka pro sken HandBrake
                                                  → {"ok", "bytes"}
a na výstup vypíše výsledek; co se nepovedlo, je v "err". Modul workeru se do procesu Manageru nenačítá – běží jen tady
(jako náhledy, frames_local.py).
"""
import json
import os
import sys


def main() -> int:
    here = os.path.dirname(os.path.abspath(__file__))
    sys.path.insert(0, os.path.join(here, "workers"))
    req = json.loads(sys.stdin.read() or "{}")
    import worker_core as wc            # noqa: E402 – až po úpravě sys.path
    src, out = str(req.get("src") or ""), str(req.get("out") or "")
    try:
        if not wc.iso_needs_own_reader(src):
            raise wc.FramesError("not_needed")
        if req.get("op") == "view":
            res = wc.iso_scan_view(src, out, [(int(p), int(n)) for p, n in req.get("items") or []], float(req.get("scale") or 1.0))
        else:
            with wc.UdfImage(src) as u:
                tree = wc.iso_tree(u)
                wc.iso_copy_small(u, out, tree, backup=True)
                res = {"listing": tree, "label": u.label}
        res = dict(res, ok=True)
    except (wc.FramesError, OSError) as e:
        res = {"ok": False, "err": str(e)[:300]}
    sys.stdout.write(json.dumps(res))
    return 0


if __name__ == "__main__":
    sys.exit(main())
