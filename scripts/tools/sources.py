#!/usr/bin/env python3
# ==============================================================================
# HB CLUSTER - SADA NÁSTROJŮ: ZDROJOVÉ KÓDY (scripts/tools/sources.py)
# ==============================================================================
"""
Zdrojové kódy všeho, co sada nástrojů obsahuje (licence GPL / LGPL – zdroj musí být k dispozici spolu s binárkami).

  python3 sources.py debian-libs --out libs.json BINÁRKA...
      Které knihovny Debianu si binárky berou (ldd) – ty staticx přibalí do zabalené binárky – a z jakých zdrojových
      balíčků Debianu pocházejí (balíček + přesná verze). Běží v kontejneru sestavení (build_linux.sh).

  python3 sources.py collect --dest DIR --versions '{"handbrake": …}' --build-info build-info.json…
      Stáhne zdroje: HandBrake (+ všechny knihovny, které si HandBrake při sestavení stahuje – contrib), FFmpeg
      (+ knihovny přeložené do FFmpeg: dav1d, pro Windows i zlib, bzip2 a libiconv), MKVToolNix, 7-Zip, staticx a zdrojové balíčky Debianu ze seznamů
      v build-info.json (apt-get source).
      Běží jako root v kontejneru debian:<suite> (kvůli apt). Na konec zapíše DIR/SOURCES.md.
"""
import argparse
import json
import os
import re
import subprocess
import sys
import tarfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import fetch  # noqa: E402

STATICX_SDIST_INDEX = "https://pypi.org/pypi/staticx/{v}/json"
PINS = os.path.join(HERE, "pins.sh")


def run(cmd, **kw) -> str:
    return subprocess.run(cmd, check=True, capture_output=True, text=True, **kw).stdout


def pin(name: str) -> str:
    """Hodnota z pins.sh (NÁZEV="hodnota")."""
    with open(PINS, encoding="utf-8") as f:
        m = re.search(rf'^{name}="([^"]*)"$', f.read(), re.M)
    if not m:
        raise RuntimeError(f"{name} is not in pins.sh")
    return m.group(1)


# ------------------------------------------------------------------------------
# debian-libs

def ldd_paths(binary: str) -> list:
    """Absolutní cesty sdílených knihoven, které binárka načte (podle ldd), včetně zavaděče ld-linux."""
    out = run(["ldd", binary])
    paths = []
    for ln in out.splitlines():
        ln = ln.strip()
        m = re.match(r"^\S+\s+=>\s+(/\S+)\s+\(0x[0-9a-f]+\)$", ln) or re.match(r"^(/\S+)\s+\(0x[0-9a-f]+\)$", ln)
        if m:
            paths.append(m.group(1))
        elif "not found" in ln:
            raise RuntimeError(f"{binary}: missing library: {ln}")
    return paths


PKG_OWNER_RE = re.compile(r"^([a-z0-9][a-z0-9+.-]*(?::[a-z0-9-]+)?(?:, [a-z0-9][a-z0-9+.-]*(?::[a-z0-9-]+)?)*): (/.*)$")


def dpkg_owner(path: str) -> str:
    """Balíček Debianu, který soubor dodal. Na systémech s /usr merge dpkg zná soubor někdy jen pod /lib/… nebo
    /usr/lib/… – zkouší se obě podoby i cesta po rozbalení odkazů."""
    cands = [path, os.path.realpath(path)]
    for c in list(cands):
        if c.startswith("/usr/lib/"):
            cands.append(c[4:])
        elif c.startswith("/lib/"):
            cands.append("/usr" + c)
    for c in cands:
        r = subprocess.run(["dpkg", "-S", c], capture_output=True, text=True)
        for ln in (r.stdout or "").splitlines() if r.returncode == 0 else []:
            # "libc6:amd64: /lib/x86_64-linux-gnu/libc.so.6" (u sdílených souborů víc balíčků oddělených čárkou);
            # řádky „diversion by … from/to: …“ / „local diversion …“ (přesměrování souborů) vlastníka neříkají
            m = PKG_OWNER_RE.match(ln)
            if m and m.group(2).strip() == c:
                return m.group(1).split(",")[0].strip().split(":")[0]
    raise RuntimeError(f"no Debian package owns {path}")


def cmd_debian_libs(a) -> int:
    libs = {}
    for b in a.binaries:
        for p in ldd_paths(b):
            libs.setdefault(p, set()).add(os.path.basename(b))
    rows = []
    srcs = {}
    for p in sorted(libs):
        pkg = dpkg_owner(p)
        q = run(["dpkg-query", "-W", "-f=${Package}\t${Version}\t${source:Package}\t${source:Version}\n", pkg])
        name, ver, src, src_ver = q.strip().splitlines()[0].split("\t")
        rows.append({"path": p, "package": name, "version": ver, "source": src, "source_version": src_ver,
                     "used_by": sorted(libs[p])})
        srcs[(src, src_ver)] = True
    data = {"libraries": rows, "source_packages": [{"name": s, "version": v} for (s, v) in sorted(srcs)]}
    with open(a.out, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    for r in rows:
        print(f"{r['path']:60s} {r['package']} {r['version']} (source {r['source']} {r['source_version']})")
    print(f"{len(rows)} libraries from {len(srcs)} Debian source packages")
    return 0


# ------------------------------------------------------------------------------
# collect

FETCH_RE = re.compile(r"^\s*([A-Za-z0-9_.-]+)\.FETCH\.(url|sha256|basename)\s*(\+?=)\s*(\S+)\s*$")


def handbrake_contribs(hb_tarball: str) -> list:
    """Knihovny, které si HandBrake při sestavení stahuje (contrib/*/module.defs v archivu zdrojů HandBrake):
    [{"name", "urls", "sha256"}]. Bere se každé přiřazení „X.FETCH.url = …“ (i podmíněné varianty – např. libdovi
    s přibalenými balíčky Rustu, ze které se staví HandBrakeCLI pro Linux, i bez nich), takže výsledek pokrývá
    sestavení pro Linux i pro Windows."""
    entries = []
    with tarfile.open(hb_tarball, "r:*") as tf:
        for m in sorted(tf.getmembers(), key=lambda x: x.name):
            if not (m.isfile() and re.search(r"/contrib/[^/]+/module\.defs$", m.name)):
                continue
            last = {}
            for raw in tf.extractfile(m).read().decode("utf-8", "replace").splitlines():
                if raw.lstrip().startswith("#"):
                    continue
                mm = FETCH_RE.match(raw)
                if not mm:
                    continue
                var, key, op, val = mm.groups()
                if key == "url" and op == "=":
                    last[var] = {"urls": [val], "sha256": "", "name": ""}
                    entries.append(last[var])
                elif var in last:
                    if key == "url":
                        last[var]["urls"].append(val)
                    elif key == "sha256":
                        last[var]["sha256"] = val.lower()
                    elif key == "basename":
                        last[var]["name"] = val
    out, seen = [], set()
    for e in entries:
        e["name"] = e["name"] or e["urls"][0].rstrip("/").rsplit("/", 1)[-1]
        if e["name"] in seen:
            continue
        seen.add(e["name"])
        out.append(e)
    return out


def enable_deb_src() -> None:
    """Zapne v kontejneru Debianu zdrojové balíčky (deb-src) pro stejné repozitáře jako binární."""
    changed = False
    d = "/etc/apt/sources.list.d"
    for fn in sorted(os.listdir(d)) if os.path.isdir(d) else []:
        p = os.path.join(d, fn)
        if fn.endswith(".sources"):
            txt = open(p, encoding="utf-8").read()
            new = re.sub(r"^Types:\s*deb\s*$", "Types: deb deb-src", txt, flags=re.M)
            if new != txt:
                open(p, "w", encoding="utf-8").write(new)
                changed = True
    p = "/etc/apt/sources.list"
    if os.path.isfile(p):
        lines = open(p, encoding="utf-8").read().splitlines()
        add = [ln.replace("deb ", "deb-src ", 1) for ln in lines if ln.startswith("deb ")]
        if add:
            open(p, "a", encoding="utf-8").write("\n" + "\n".join(add) + "\n")
            changed = True
    if not changed:
        raise RuntimeError("cannot enable deb-src (no apt sources found)")


def add_mkvtoolnix_deb_src() -> None:
    """Zdrojové balíčky i z repozitáře mkvtoolnix.download (z něj se na Linuxu instaluje MKVToolNix) – kdyby některá
    přibalená knihovna nepocházela z Debianu, ale z tohoto repozitáře. Když repozitář zdroje nenabízí, apt to jen ohlásí."""
    suite = ""
    with open("/etc/os-release", encoding="utf-8") as f:
        for ln in f:
            if ln.startswith("VERSION_CODENAME="):
                suite = ln.split("=", 1)[1].strip().strip('"')
    if not suite:
        return
    key = "/etc/apt/keyrings/gpg-pub-moritzbunkus.gpg"
    os.makedirs(os.path.dirname(key), exist_ok=True)
    fetch.download("https://mkvtoolnix.download/gpg-pub-moritzbunkus.gpg", key)
    fetch.check_pgp_key(key, pin("MKVTOOLNIX_KEY_FPR"))
    os.chmod(key, 0o644)
    with open("/etc/apt/sources.list.d/mkvtoolnix.download-src.list", "w", encoding="utf-8") as f:
        f.write(f"deb-src [signed-by={key}] https://mkvtoolnix.download/debian/ {suite} main\n")


def cmd_collect(a) -> int:
    v = json.loads(a.versions)
    dest = os.path.abspath(a.dest)
    rows = []   # (sekce, soubor, původ, sha256)

    def get(section, url, name=None, sha256="", gh=None, mirrors=()):
        d = os.path.join(dest, section)
        os.makedirs(d, exist_ok=True)
        fn = name or url.rstrip("/").rsplit("/", 1)[-1]
        h = fetch.download([url, *mirrors], os.path.join(d, fn), sha256=sha256, gh_asset=gh)
        rows.append((section, fn, url, h))
        return os.path.join(d, fn)

    hb = v["handbrake"]
    hb_tar = get("handbrake", f"https://github.com/HandBrake/HandBrake/releases/download/{hb}/HandBrake-{hb}-source.tar.bz2",
                 gh=("HandBrake/HandBrake", hb))
    for e in handbrake_contribs(hb_tar):
        get("handbrake/contrib", e["urls"][0], name=e["name"], sha256=e["sha256"], mirrors=e["urls"][1:])

    ff = v["ffmpeg"]
    get("ffmpeg", f"https://ffmpeg.org/releases/ffmpeg-{ff}.tar.xz")
    mkv = v["mkvtoolnix"]
    get("mkvtoolnix", f"https://mkvtoolnix.download/sources/mkvtoolnix-{mkv}.tar.xz")
    sz = v["7zip"]
    get("7-zip", f"https://github.com/ip7z/7zip/releases/download/{sz}/7z{sz.replace('.', '')}-src.tar.xz", gh=("ip7z/7zip", sz))

    # staticx (jeho zavaděč je součástí každé zabalené binárky) a zdrojové balíčky Debianu (knihovny, které staticx
    # přibalil) – sjednoceně ze všech architektur podle build-info.json
    pkgs, sx_vers, ff_deps = {}, set(), {}
    for bi in a.build_info:
        with open(bi, encoding="utf-8") as f:
            info = json.load(f)
        if info.get("staticx"):
            sx_vers.add(info["staticx"])
        for d in info.get("ffmpeg_deps") or []:     # knihovny přeložené do FFmpeg (dav1d; pro Windows i zlib, bzip2…)
            ff_deps[d["name"]] = d
        for sp in ((info.get("debian_libs") or {}).get("source_packages") or []):
            pkgs[(sp["name"], sp["version"])] = True
    for sxv in sorted(sx_vers):
        meta = json.loads(fetch.http_get(STATICX_SDIST_INDEX.format(v=sxv)).decode("utf-8"))
        sd = [u for u in meta.get("urls") or [] if u.get("packagetype") == "sdist"]
        if not sd:
            raise RuntimeError(f"staticx {sxv}: no sdist on PyPI")
        sha = pin("STATICX_SHA256") if sxv == pin("STATICX_VERSION") else sd[0]["digests"]["sha256"]
        get("staticx", sd[0]["url"], name=sd[0]["filename"], sha256=sha)
    for name in sorted(ff_deps):
        d = ff_deps[name]
        get("ffmpeg/libs", d["url"], name=name, sha256=d["sha256"])
    deb_rows = []
    if pkgs:
        enable_deb_src()
        add_mkvtoolnix_deb_src()
        subprocess.run(["apt-get", "update"], check=True)
        d = os.path.join(dest, "debian")
        os.makedirs(d, exist_ok=True)
        failed = []
        for (name, ver) in sorted(pkgs):
            print(f"[apt-get source] {name}={ver}", flush=True)
            r = subprocess.run(["apt-get", "source", "--download-only", f"{name}={ver}"], cwd=d)
            if r.returncode != 0:
                failed.append(f"{name}={ver}")     # zkusit všechny – jeden běh ukáže všechny chybějící
                continue
            deb_rows.append((name, ver))
        if failed:
            raise RuntimeError(f"apt-get source failed for {len(failed)} package(s): {', '.join(failed)}")

    with open(os.path.join(dest, "SOURCES.md"), "w", encoding="utf-8") as f:
        f.write("# Source code of the HB Cluster tool set\n\n")
        f.write("Every binary in this tool set is built from (or is the unmodified upstream release of) the sources below.\n"
                "Build scripts: `scripts/tools/` in the HB Cluster repository (https://github.com/maseklab/hb-cluster) "
                "at the commit named in `tools.json` of the release.\n\n")
        f.write("| Folder | File | Origin | SHA-256 |\n|---|---|---|---|\n")
        for sec, fn, url, h in rows:
            f.write(f"| `{sec}` | `{fn}` | {url} | `{h}` |\n")
        if deb_rows:
            f.write("\n## Debian source packages (`debian/`)\n\n"
                    "Libraries from Debian that staticx bundles into `HandBrakeCLI`, `mkvmerge` and `mkvpropedit` on Linux "
                    "(downloaded with `apt-get source`).\n\n| Source package | Version |\n|---|---|\n")
            for name, ver in deb_rows:
                f.write(f"| `{name}` | `{ver}` |\n")
    print(f"sources: {len(rows)} upstream files, {len(deb_rows)} Debian source packages -> {dest}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="HB Cluster tool set: source code collection.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("debian-libs")
    p.add_argument("--out", required=True)
    p.add_argument("binaries", nargs="+")
    p = sub.add_parser("collect")
    p.add_argument("--dest", required=True)
    p.add_argument("--versions", required=True, help="JSON: handbrake, ffmpeg, mkvtoolnix, 7zip")
    p.add_argument("--build-info", nargs="*", default=[])
    a = ap.parse_args()
    try:
        return cmd_debian_libs(a) if a.cmd == "debian-libs" else cmd_collect(a)
    except Exception as e:
        print(f"::error::{e}" if os.environ.get("GITHUB_ACTIONS") == "true" else f"[x] {e}", file=sys.stderr, flush=True)
        return 1


if __name__ == "__main__":
    sys.exit(main())
