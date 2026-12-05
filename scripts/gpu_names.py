#!/usr/bin/env python3
"""Seznam obchodních názvů grafik pro Linux workery: workers/gpu_names.json z databáze pci.ids.

Linux v kontejneru zná u grafiky Intel a AMD jen číslo zařízení (Windows dostane název od ovladače, NVIDIA
z nvidia-smi). Worker proto název hledá v tomto seznamu (gpu_marketing_name ve workers/worker_core.py).

Spuštění (před vydáním, když přibudou nové grafiky):
    python scripts/gpu_names.py               # stáhne aktuální pci.ids z https://github.com/pciutils/pciids
    python scripts/gpu_names.py cesta/pci.ids # z místního souboru

pci.ids: GNU GPL 2 a novější nebo 3-clause BSD (viz THIRD-PARTY-NOTICES.md)."""
import json
import os
import re
import sys
import urllib.request

PCI_IDS_URL = "https://raw.githubusercontent.com/pciutils/pciids/master/pci.ids"
OUT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "workers", "gpu_names.json")
VENDORS = {"8086": ("intel", "Intel"), "1002": ("amd", "AMD"), "10de": ("nvidia", "NVIDIA")}
# Jen grafiky (ostatní zařízení stejného výrobce – zvuk, USB, sběrnice… – worker hledat nebude)
KEEP = {
    "intel": re.compile(r"Graphics|\bArc\b|\bIris\b|\bUHD\b|\bXe\b|Battlemage|Alchemist|\bDG[12]\b|\bGT[0-9]"),
    "amd": re.compile(r"Radeon|FirePro|FireGL|FireMV|Instinct"),
    "nvidia": re.compile(r"GeForce|Quadro|\bRTX\b|TITAN|Tesla|\bNVS\b|\bGRID\b|Jetson|\bCMP\b|\b[AHLT][0-9]{1,3}[A-Z]?\b|\bA[0-9]{3,4}\b"),
}
DROP = re.compile(r"Audio|HDMI|\bUSB\b|SMBus|SATA|Ethernet|Wireless|Wi-Fi|Thunderbolt|Root Port|Root Complex|Host Bridge|"
                  r"PCI Express|PCI Bridge|\bLPC\b|eSPI|Serial|\bSPI\b|\bI2C\b|UART|Memory Controller|Management Engine|"
                  r"HECI|\bVMD\b|\bNPU\b|Sensor|Crypto|\bPSP\b|nForce|\bIDE\b|Ethernet|Modem|Camera|\bIPU\b", re.I)


def display_name(vendor_label: str, name: str) -> str:
    """„CoffeeLake-S GT2 [UHD Graphics 630]“ → „Intel UHD Graphics 630“ (obchodní název je v hranatých závorkách)."""
    br = re.findall(r"\[([^\]]+)\]", name)
    core = (br[-1] if br else name).strip()
    if not core.lower().startswith(vendor_label.lower()):
        core = f"{vendor_label} {core}"
    return re.sub(r"\s+", " ", core)[:80]


def parse(text: str):
    version, out, cur = "", {k: {} for k, _ in VENDORS.values()}, None
    for line in text.splitlines():
        m = re.match(r"^#\s*Version:\s*(\S+)", line)
        if m:
            version = m.group(1)
            continue
        if not line or line.startswith("#"):
            continue
        if not line.startswith("\t"):
            cur = VENDORS.get(line[:4].lower())
            continue
        if cur is None or line.startswith("\t\t"):
            continue
        m = re.match(r"^\t([0-9a-fA-F]{4})\s+(.+)$", line)
        if not m:
            continue
        key, label = cur
        name = m.group(2).strip()
        if KEEP[key].search(name) and not DROP.search(name):
            out[key][m.group(1).lower()] = display_name(label, name)
    return version, out


def main() -> int:
    if len(sys.argv) > 1:
        with open(sys.argv[1], "r", encoding="utf-8", errors="replace") as f:
            text = f.read()
    else:
        with urllib.request.urlopen(PCI_IDS_URL, timeout=60) as r:
            text = r.read().decode("utf-8", errors="replace")
    version, names = parse(text)
    if not version or not all(names.values()):
        print("pci.ids: chybí verze nebo některý výrobce – soubor nezměněn", file=sys.stderr)
        return 1
    lines = ["{", f'  "_source": {json.dumps("pci.ids " + version + " (https://pci-ids.ucw.cz, GPL-2.0-or-later OR BSD-3-Clause)")},']
    vendors = list(names)
    for vi, v in enumerate(vendors):
        lines.append(f'  "{v}": {{')
        items = sorted(names[v].items())
        for i, (k, n) in enumerate(items):
            lines.append(f'    "{k}": {json.dumps(n, ensure_ascii=False)}' + ("," if i < len(items) - 1 else ""))
        lines.append("  }" + ("," if vi < len(vendors) - 1 else ""))
    lines.append("}")
    with open(OUT, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(lines) + "\n")
    print(f"{OUT}: pci.ids {version}, " + ", ".join(f"{v} {len(n)}" for v, n in names.items()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
