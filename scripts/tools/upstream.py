#!/usr/bin/env python3
# ==============================================================================
# HB CLUSTER - SADA NÁSTROJŮ: NOVÉ VERZE A ROZHODNUTÍ O SESTAVENÍ (scripts/tools/upstream.py)
# ==============================================================================
"""
  python3 upstream.py latest
      Nejnovější vydané verze HandBrake, FFmpeg, MKVToolNix a 7-Zip (JSON na výstup).

  python3 upstream.py plan --event push|workflow_dispatch [--force] [--ref refs/heads/dev]
      Porovná nejnovější verze s nejnovější zveřejněnou sadou (GitHub Release „tools-…“ tohoto repozitáře)
      a rozhodne, jestli stavět novou sadu. Výstupy pro workflow zapíše do $GITHUB_OUTPUT, přehled do
      $GITHUB_STEP_SUMMARY (stránka běhu v Actions).

Stavět se má, když: vyšla nová verze některého nástroje / skripty sestavení (scripts/tools) se liší od těch, podle
kterých vznikla nejnovější sada / změnil se Debian obrazů / ještě žádná sada není / ruční spuštění s volbou „force“.
Push na dev (změna scripts/tools nebo workflow) jen spustí tuhle kontrolu – změna samotného workflow sadu nestaví.
Nestaví se, když nějaké vydání ještě není kompletní (např. HandBrake už má značku, ale ne soubory) – zkusí se
to znovu při dalším běhu.

GitHub API: token z GH_TOKEN / GITHUB_TOKEN, repozitář z GITHUB_REPOSITORY.
"""
import argparse
import datetime
import gzip
import hashlib
import json
import lzma
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, HERE)
import fetch  # noqa: E402

PRODUCTS = ("handbrake", "ffmpeg", "mkvtoolnix", "7zip")
NAMES = {"handbrake": "HandBrake", "ffmpeg": "FFmpeg", "mkvtoolnix": "MKVToolNix", "7zip": "7-Zip"}
DEBIAN_SUITES = ("bullseye", "bookworm", "trixie", "forky", "duke")
SET_PREFIX = "tools-"
BUILD_REF = "refs/heads/dev"
VERSION_RE = re.compile(r"\d+(\.\d+){1,2}")      # verze jdou do příkazů a adres – nic jiného než čísla a tečky
# Klíč, kterým FFmpeg podepisuje vydání (https://ffmpeg.org/download.html, „Release Verification“)
FFMPEG_KEY_URL = "https://ffmpeg.org/ffmpeg-devel.asc"
FFMPEG_KEY_FPR = "FCF986EA15E6E293A5644F10B4322F04D67658D8"


def vtuple(v: str) -> tuple:
    return tuple(int(x) for x in re.findall(r"\d+", v))


def http_bytes(url: str, timeout: int = 60) -> bytes:
    return fetch.http_get(url, timeout=timeout)


def url_exists(url: str) -> bool:
    req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": fetch.USER_AGENT})
    for attempt in range(1, 5):
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return 200 <= r.status < 400
        except urllib.error.HTTPError as e:
            if e.code in (404, 410):
                return False
            if e.code < 500 and e.code != 429 or attempt == 4:
                raise
        except (urllib.error.URLError, TimeoutError, OSError):
            if attempt == 4:
                raise
        time.sleep(5 * attempt)
    return False     # sem se nedostane


# ------------------------------------------------------------------------------
# Nejnovější verze

def _assets(rel: dict, need: list) -> dict:
    """Které potřebné přílohy vydání chybí a jejich SHA-256 podle GitHubu (pro kontrolu stažených souborů)."""
    by_name = {a.get("name"): a for a in rel.get("assets") or []}
    digests = {}
    for n in need:
        d = str((by_name.get(n) or {}).get("digest") or "")
        if d.startswith("sha256:"):
            digests[n] = d.split(":", 1)[1].lower()
    return {"missing": [n for n in need if n not in by_name], "digests": digests}


def latest_handbrake() -> dict:
    rel = fetch.github_api("repos/HandBrake/HandBrake/releases/latest")
    v = str(rel.get("tag_name") or "")
    if not re.fullmatch(r"\d+\.\d+\.\d+", v):
        raise RuntimeError(f"HandBrake: unexpected release tag {v!r}")
    need = [f"HandBrake-{v}-source.tar.bz2", f"HandBrakeCLI-{v}-win-x86_64.zip"]
    return {"version": v, **_assets(rel, need)}


def latest_ffmpeg() -> dict:
    html = http_bytes("https://ffmpeg.org/releases/").decode("utf-8", "replace")
    vers = set(re.findall(r'href="ffmpeg-(\d+\.\d+(?:\.\d+)?)\.tar\.xz"', html))
    if not vers:
        raise RuntimeError("FFmpeg: no release tarball found on ffmpeg.org/releases")
    return {"version": max(vers, key=vtuple), "missing": [], "digests": {}}


def gpg_verify(data: bytes, signature: bytes, key: bytes, fingerprint: str) -> None:
    """Ověří oddělený podpis PGP klíčem s daným otiskem (program gpg je na strojích GitHubu). Neplatí => výjimka."""
    if fingerprint not in fetch.pgp_key_fingerprints(key):
        raise RuntimeError(f"the key {fingerprint} is not in the key file")
    with tempfile.TemporaryDirectory() as d:
        os.chmod(d, 0o700)
        paths = {}
        for name, blob in (("key", key), ("sig", signature), ("data", data)):
            paths[name] = os.path.join(d, name)
            with open(paths[name], "wb") as f:
                f.write(blob)
        gpg = ["gpg", "--batch", "--no-tty", "--homedir", d]
        subprocess.run(gpg + ["--import", paths["key"]], check=True, capture_output=True, timeout=120)
        r = subprocess.run(gpg + ["--status-fd", "1", "--verify", paths["sig"], paths["data"]],
                           capture_output=True, text=True, timeout=120)
        # VALIDSIG … <otisk hlavního klíče> (poslední údaj; podepsat smí i podklíč)
        ok = any(ln.startswith("[GNUPG:] VALIDSIG ") and ln.split()[-1] == fingerprint for ln in r.stdout.splitlines())
        if r.returncode != 0 or not ok:
            raise RuntimeError("bad signature: " + (r.stderr.strip() or r.stdout.strip())[-400:])


def ffmpeg_digest(version: str) -> dict:
    """Archiv zdrojů FFmpeg ověřený podpisem → {název: SHA-256}. Všechna sestavení i archiv zdrojů pak berou přesně
    tenhle soubor (HBT_DIGESTS, fetch.py; 2.16.0-dev.29, AUD-6.4b)."""
    name = f"ffmpeg-{version}.tar.xz"
    url = "https://ffmpeg.org/releases/" + name
    data = http_bytes(url, timeout=300)
    try:
        gpg_verify(data, http_bytes(url + ".asc"), http_bytes(FFMPEG_KEY_URL), FFMPEG_KEY_FPR)
    except (RuntimeError, subprocess.SubprocessError, OSError) as e:
        raise RuntimeError(f"{name}: signature not verified ({e})") from e
    return {name: hashlib.sha256(data).hexdigest()}


def _mkv_packages_version(suite: str, arch: str) -> str:
    base = f"https://mkvtoolnix.download/debian/dists/{suite}/main/binary-{arch}/"
    data = None
    for fn, dec in (("Packages.gz", gzip.decompress), ("Packages.xz", lzma.decompress), ("Packages", lambda b: b)):
        try:
            data = dec(http_bytes(base + fn)).decode("utf-8", "replace")
            break
        except urllib.error.HTTPError as e:
            if e.code != 404:
                raise
    if data is None:
        raise RuntimeError(f"MKVToolNix: no package index for {suite}/{arch}")
    best = ""
    for stanza in data.split("\n\n"):
        if re.search(r"^Package: mkvtoolnix$", stanza, re.M):
            m = re.search(r"^Version: (?:\d+:)?(\d+(?:\.\d+){1,2})-", stanza, re.M)
            if m and (not best or vtuple(m.group(1)) > vtuple(best)):
                best = m.group(1)
    if not best:
        raise RuntimeError(f"MKVToolNix: package mkvtoolnix not in the {suite}/{arch} index")
    return best


def latest_mkvtoolnix(suite: str) -> dict:
    """Verze z repozitáře mkvtoolnix.download pro Debian obrazu (z něj se instaluje na Linuxu). Musí být stejná
    pro amd64 i arm64 a pro Windows musí existovat přenosná verze se stejným číslem."""
    va = _mkv_packages_version(suite, "amd64")
    vb = _mkv_packages_version(suite, "arm64")
    missing = []
    if va != vb:
        missing.append(f"Debian {suite}: amd64 has {va}, arm64 has {vb}")
    v = max(va, vb, key=vtuple)
    if not url_exists(f"https://mkvtoolnix.download/windows/releases/{v}/mkvtoolnix-64-bit-{v}.7z"):
        missing.append(f"mkvtoolnix-64-bit-{v}.7z")
    return {"version": v, "missing": missing, "digests": {}}


def latest_7zip() -> dict:
    rel = fetch.github_api("repos/ip7z/7zip/releases/latest")
    v = str(rel.get("tag_name") or "")
    if not re.fullmatch(r"\d+\.\d+", v):
        raise RuntimeError(f"7-Zip: unexpected release tag {v!r}")
    nd = v.replace(".", "")
    need = [f"7z{nd}-linux-x64.tar.xz", f"7z{nd}-linux-arm64.tar.xz", f"7z{nd}-x64.exe", f"7z{nd}-src.tar.xz"]
    return {"version": v, **_assets(rel, need)}


def latest_all(suite: str) -> dict:
    out = {"handbrake": latest_handbrake(), "ffmpeg": latest_ffmpeg(),
           "mkvtoolnix": latest_mkvtoolnix(suite), "7zip": latest_7zip()}
    for k, d in out.items():
        if not VERSION_RE.fullmatch(d["version"]):
            raise RuntimeError(f"{NAMES[k]}: unexpected version {d['version']!r}")
    return out


# ------------------------------------------------------------------------------
# Recept, Debian, zveřejněné sady

def recipe_hash() -> str:
    """Otisk skriptů sestavení (scripts/tools). Konce řádků se sjednotí, aby otisk nezávisel na Windows / Linux."""
    h = hashlib.sha256()
    for dp, dns, fns in os.walk(HERE):
        dns[:] = sorted(d for d in dns if d != "__pycache__")
        for fn in sorted(fns):
            if fn.endswith((".pyc", ".pyo")):
                continue
            p = os.path.join(dp, fn)
            rel = os.path.relpath(p, HERE).replace(os.sep, "/")
            with open(p, "rb") as f:
                data = f.read().replace(b"\r\n", b"\n")
            h.update(rel.encode("utf-8") + b"\0" + hashlib.sha256(data).digest())
    return h.hexdigest()[:16]


def debian_suite() -> str:
    """Debian, ze kterého jsou obrazy Manageru i workeru (poslední FROM v Dockerfile) – v něm se nástroje staví."""
    found = {}
    for fn in ("Dockerfile.worker", "Dockerfile.manager"):
        froms = re.findall(r"^FROM\s+(?:--platform=\S+\s+)?(\S+)", open(os.path.join(ROOT, fn), encoding="utf-8").read(), re.M)
        if not froms:
            raise RuntimeError(f"{fn}: no FROM line")
        m = re.search(r"[:-](" + "|".join(DEBIAN_SUITES) + r")\b", froms[-1])
        if not m:
            raise RuntimeError(f"{fn}: cannot tell the Debian release from {froms[-1]!r}")
        found[fn] = m.group(1)
    if len(set(found.values())) != 1:
        raise RuntimeError(f"Manager and worker images use different Debian releases: {found}")
    return next(iter(found.values()))


def published_sets(repo: str) -> list:
    rels = fetch.github_api(f"repos/{repo}/releases?per_page=100")
    sets = [r for r in rels if str(r.get("tag_name") or "").startswith(SET_PREFIX) and not r.get("draft")]
    sets.sort(key=lambda r: r.get("created_at") or "", reverse=True)
    return sets


def set_manifest(rel: dict) -> dict:
    for a in rel.get("assets") or []:
        if a.get("name") == "tools.json":
            return json.loads(http_bytes(a["browser_download_url"]).decode("utf-8"))
    return {}


def tag_exists(repo: str, tag: str) -> bool:
    try:
        fetch.github_api(f"repos/{repo}/git/ref/tags/{tag}")
        return True
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return False
        raise


def next_tag(repo: str, sets: list, today: datetime.date) -> str:
    base = SET_PREFIX + today.strftime("%Y.%m.%d")
    used = {r.get("tag_name") for r in sets}
    tag, n = base, 2
    while tag in used or tag_exists(repo, tag):
        tag, n = f"{base}-{n}", n + 1
    return tag


# ------------------------------------------------------------------------------

def write_outputs(values: dict) -> None:
    p = os.environ.get("GITHUB_OUTPUT")
    lines = [f"{k}={v}" for k, v in values.items()]
    if p:
        with open(p, "a", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
    print("\n".join(lines))


def write_summary(md: str) -> None:
    p = os.environ.get("GITHUB_STEP_SUMMARY")
    if p:
        with open(p, "a", encoding="utf-8") as f:
            f.write(md + "\n")
    print(md)


def cmd_latest(a) -> int:
    print(json.dumps(latest_all(a.suite or debian_suite()), indent=2))
    return 0


def cmd_plan(a) -> int:
    if a.ref and a.ref != BUILD_REF:
        raise RuntimeError(f"tool sets are built only from the dev branch (this run: {a.ref}) - choose 'dev' in 'Use workflow from'")
    repo = a.repo or os.environ.get("GITHUB_REPOSITORY") or ""
    if not repo:
        raise RuntimeError("GITHUB_REPOSITORY is not set")
    suite = debian_suite()
    recipe = recipe_hash()
    latest = latest_all(suite)
    versions = {k: latest[k]["version"] for k in PRODUCTS}
    blocked = [f"{NAMES[k]} {latest[k]['version']}: {', '.join(latest[k]['missing'])} not published yet"
               for k in PRODUCTS if latest[k]["missing"]]

    sets = published_sets(repo)
    prev = sets[0] if sets else None
    prev_m = set_manifest(prev) if prev else {}
    prev_v = prev_m.get("versions") or {}

    reasons = []
    if a.force:
        reasons.append("manual run with 'force'")
    if not prev:
        reasons.append("no tool set published yet")
    else:
        for k in PRODUCTS:
            if prev_v.get(k) != versions[k]:
                reasons.append(f"{NAMES[k]} {prev_v.get(k) or '?'} -> {versions[k]}")
        if prev_m.get("recipe") != recipe:
            reasons.append("build scripts differ from the newest set")
        if prev_m.get("debian") != suite:
            reasons.append(f"Debian {prev_m.get('debian') or '?'} -> {suite}")

    build = bool(reasons) and not blocked
    if build:
        latest["ffmpeg"]["digests"] = ffmpeg_digest(versions["ffmpeg"])
    tag = next_tag(repo, sets, datetime.datetime.now(datetime.timezone.utc).date()) if build else ""

    rows = "\n".join(f"| {NAMES[k]} | {prev_v.get(k) or '–'} | {versions[k]} |" for k in PRODUCTS)
    md = [f"### Tool set check ({a.event})", "",
          f"Newest published set: **{prev.get('tag_name') if prev else 'none'}** · Debian **{suite}** · recipe `{recipe}`", "",
          "| Tool | Newest set | Upstream |", "|---|---|---|", rows, ""]
    if blocked:
        for b in blocked:
            print(f"::warning::{b} - no build this time, the next run tries again")
        md += ["**Not building:** " + "; ".join(blocked), ""]
    elif build:
        md += [f"**Building {tag}:** " + "; ".join(reasons), ""]
    else:
        md += ["Nothing new - no build.", ""]
    write_summary("\n".join(md))
    write_outputs({
        "build": "true" if build else "false",
        "tag": tag,
        "previous": prev.get("tag_name") if prev else "",
        "versions": json.dumps(versions, separators=(",", ":")),
        "handbrake": versions["handbrake"],
        "ffmpeg": versions["ffmpeg"],
        "mkvtoolnix": versions["mkvtoolnix"],
        "sevenzip": versions["7zip"],
        "recipe": recipe,
        "suite": suite,
        "digests": json.dumps({n: h for k in PRODUCTS for n, h in latest[k]["digests"].items()}, separators=(",", ":"),
                              sort_keys=True),
    })
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="HB Cluster tool set: newest upstream versions and build decision.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("latest")
    p.add_argument("--suite", default="")
    p = sub.add_parser("plan")
    p.add_argument("--event", required=True, help="github.event_name (only shown in the summary)")
    p.add_argument("--force", action="store_true")
    p.add_argument("--ref", default="")
    p.add_argument("--repo", default="")
    a = ap.parse_args()
    try:
        return cmd_latest(a) if a.cmd == "latest" else cmd_plan(a)
    except Exception as e:
        print(f"::error::{e}" if os.environ.get("GITHUB_ACTIONS") == "true" else f"[x] {e}", file=sys.stderr, flush=True)
        return 1


if __name__ == "__main__":
    sys.exit(main())
