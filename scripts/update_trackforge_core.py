#!/usr/bin/env python3
"""Převezme pevnou kopii jádra TrackForge do workers/trackforge_core.zip (oprava začátku zvuku ve workerech, 2.18.0-dev.5).

    python scripts/update_trackforge_core.py <složka repozitáře trackforge> [značka nebo commit, výchozí HEAD]
    python scripts/update_trackforge_core.py --check      # jen ověří, že soubor odpovídá záznamu ve worker_core.py

Jádro se upravuje jen v TrackForge (https://github.com/maseklab/trackforge, MIT) – v téhle kopii nikdy nic neměnit, novou
verzi převzít tímto skriptem a projít testy. Bere jen moduly, které oprava potřebuje, z commitu (ne z pracovní složky), a
archiv skládá vždy stejně, takže stejný commit dá stejný SHA-256 na každém počítači.
"""
import hashlib
import io
import re
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ZIP = ROOT / "workers" / "trackforge_core.zip"
CORE = ROOT / "workers" / "worker_core.py"
MODULES = ("__init__.py", "context.py", "probe.py", "mux.py", "gap.py", "dts/__init__.py", "dts/model.py", "dts/scan.py", "dts/proof.py",
           "dts/control.py", "dts/first_frame.py", "dts/merge.py", "dts/report.py")


def git(repo, *args) -> bytes:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True).stdout


def build(repo, ref: str):
    commit = git(repo, "rev-parse", ref + "^{commit}").decode().strip()
    files = {f"trackforge_core/{m}": git(repo, "show", f"{commit}:trackforge_core/{m}") for m in MODULES}
    ver = re.search(rb'__version__ = "([^"]+)"', files["trackforge_core/__init__.py"]).group(1).decode()
    files["trackforge_core/LICENSE"] = git(repo, "show", f"{commit}:LICENSE")
    files["trackforge_core/SOURCE.txt"] = (f"TrackForge core {ver}\nhttps://github.com/maseklab/trackforge\ncommit {commit}\n"
                                           "Unmodified copy of the modules HB Cluster uses.\n").encode()
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as z:
        for name in sorted(files):
            zi = zipfile.ZipInfo(name, (1980, 1, 1, 0, 0, 0))
            zi.create_system, zi.external_attr = 3, 0o644 << 16
            z.writestr(zi, files[name].replace(b"\r\n", b"\n"))
    return buf.getvalue(), ver, commit


def recorded():
    s = CORE.read_text(encoding="utf-8")
    return re.search(r'^TF_CORE_VERSION = "([^"]*)"', s, re.M).group(1), re.search(r'^TF_CORE_SHA256 = "([0-9a-f]*)"', s, re.M).group(1)


def main():
    if len(sys.argv) < 2 or sys.argv[1] in ("-h", "--help"):
        print(__doc__)
        return 0
    if sys.argv[1] == "--check":
        ver, sha = recorded()
        ok = ZIP.is_file() and hashlib.sha256(ZIP.read_bytes()).hexdigest() == sha
        print(f"[✓] Jádro TrackForge {ver} odpovídá záznamu." if ok else "[!] workers/trackforge_core.zip neodpovídá TF_CORE_SHA256.")
        return 0 if ok else 1
    data, ver, commit = build(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else "HEAD")
    sha = hashlib.sha256(data).hexdigest()
    ZIP.write_bytes(data)
    raw = CORE.read_bytes()
    raw, n1 = re.subn(rb'(?m)^TF_CORE_VERSION = "[^"]*"', f'TF_CORE_VERSION = "{ver}"'.encode(), raw)
    raw, n2 = re.subn(rb'(?m)^TF_CORE_SHA256 = "[^"]*"', f'TF_CORE_SHA256 = "{sha}"'.encode(), raw)
    if (n1, n2) != (1, 1):
        print("[!] Ve workers/worker_core.py chybí TF_CORE_VERSION nebo TF_CORE_SHA256.")
        return 1
    CORE.write_bytes(raw)
    print(f"[✓] Jádro TrackForge {ver} ({commit[:7]}), {len(data)} B, SHA-256 {sha}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
