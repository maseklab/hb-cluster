#!/usr/bin/env python3
# ==============================================================================
# HB CLUSTER - SADA NÁSTROJŮ: ZKOUŠKA (scripts/tools/test_toolset.py)
# ==============================================================================
"""
Vyzkouší sadu nástrojů jedné platformy stejnými úkony, jaké dělá HB Cluster:
  - každý nástroj se spustí a nahlásí očekávanou verzi (FFmpeg navíc licenci LGPL a potřebné části),
  - FFmpeg vyrobí 10 s testovacího videa se dvěma zvukovými stopami (AC3, FLAC) a titulky SRT,
  - HandBrakeCLI z něj převede x265 10-bit (zvuk i titulky beze změny) a x264 + AAC; kontrola výstupu ffprobe,
  - FFmpeg: PCM do MKV (jako dodatečné úpravy zvuku), ASS -> SRT, framemd5, bsf dca_core, ukázka pro test grafiky,
  - mkvmerge přidá titulky, mkvpropedit změní název souboru a stopy,
  - 7-Zip zabalí a rozbalí soubory (shoda SHA-256).
Grafiku (QSV / NVENC / VCE) vyzkoušet nejde – stroje GitHubu ji nemají; že je v HandBrake zakompilovaná,
kontroluje sestavení (build_linux.sh).

  python3 test_toolset.py --dir SLOŽKA --platform linux|linux_arm64|windows [--versions JSON] [--work DIR]
  python3 test_toolset.py --fragment DIST/linux.json --platform linux      (archiv leží vedle popisu)

--fragment: popis platformy z package.py – ověří SHA-256 archivu i každého souboru a vezme z něj očekávané verze.
--exec-wrapper (ladění): program, přes který se nástroje spouštějí, např. "wine64" pro sadu Windows na Linuxu.
Jen standardní knihovna Pythonu (běží i uvnitř obrazů HB Clusteru a na Windows). Návratový kód 0 = vše prošlo.
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import zipfile

TOOL_FILES = {
    "linux": {"hbcli": "HandBrakeCLI", "ffmpeg": "ffmpeg", "ffprobe": "ffprobe", "mkvmerge": "mkvmerge",
              "mkvpropedit": "mkvpropedit", "7z": "7zz"},
    "windows": {"hbcli": "HandBrakeCLI.exe", "ffmpeg": "ffmpeg.exe", "ffprobe": "ffprobe.exe", "mkvmerge": "mkvmerge.exe",
                "mkvpropedit": "mkvpropedit.exe", "7z": "7z.exe", "7z_dll": "7z.dll"},
}
TOOL_FILES["linux_arm64"] = dict(TOOL_FILES["linux"])
TOOL_PRODUCT = {"hbcli": "handbrake", "ffmpeg": "ffmpeg", "ffprobe": "ffmpeg", "mkvmerge": "mkvtoolnix",
                "mkvpropedit": "mkvtoolnix", "7z": "7zip", "7z_dll": "7zip"}
SUB_TEXT = "Příliš žluťoučký kůň úpěl ďábelské ódy"   # diakritika: titulky musí projít jako UTF-8
SRT = ("1\n00:00:01,000 --> 00:00:03,000\n" + SUB_TEXT + "\n\n"
       "2\n00:00:05,000 --> 00:00:07,500\nHB Cluster test\n\n")


class Result:
    def __init__(self):
        self.items = []

    def check(self, name: str, ok: bool, detail: str = "") -> bool:
        self.items.append({"name": name, "ok": bool(ok), "detail": detail})
        print(("  [ok]   " if ok else "  [FAIL] ") + name + (f" – {detail}" if detail and not ok else ""), flush=True)
        return bool(ok)

    @property
    def failed(self):
        return [i for i in self.items if not i["ok"]]


EXEC_WRAPPER = []


def run(cmd, timeout=600, cwd=None):
    """(návratový kód, výstup stdout+stderr jako text). Výjimka (nespustitelný soubor, vypršení času) => kód -1."""
    t0 = time.time()
    try:
        p = subprocess.run(EXEC_WRAPPER + list(cmd), cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                           timeout=timeout)
        out = p.stdout.decode("utf-8", "replace")
        rc = p.returncode
    except subprocess.TimeoutExpired:
        out, rc = f"timeout after {timeout} s", -1
    except OSError as e:
        out, rc = str(e), -1
    print(f"    $ {' '.join(os.path.basename(str(c)) if i == 0 else str(c) for i, c in enumerate(cmd))}"
          f"  -> {rc} ({time.time() - t0:.1f} s)", flush=True)
    return rc, out


def sha256_file(p: str) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def probe(ffprobe: str, path: str) -> dict:
    rc, out = run([ffprobe, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", path], timeout=60)
    if rc != 0:
        return {}
    try:
        return json.loads(out)
    except ValueError:
        return {}


def streams(info: dict, kind: str) -> list:
    return [s for s in info.get("streams") or [] if s.get("codec_type") == kind]


def duration(info: dict) -> float:
    try:
        return float((info.get("format") or {}).get("duration") or 0)
    except ValueError:
        return 0.0


def tag(d: dict, key: str) -> str:
    for k, v in (d.get("tags") or {}).items():
        if k.lower() == key:
            return str(v)
    return ""


def prepare(a, res: Result) -> tuple:
    """Složka se sadou a očekávané verze nástrojů."""
    versions = json.loads(a.versions) if a.versions else {}
    frag = json.load(open(a.fragment, encoding="utf-8")) if a.fragment else {}
    files = frag.get("files") or {}
    for tool, fi in files.items():
        versions.setdefault(TOOL_PRODUCT.get(tool, tool), fi.get("version"))
    d = a.dir
    if frag and not a.archive and not a.dir:
        a.archive = os.path.join(os.path.dirname(os.path.abspath(a.fragment)), frag["archive"]["name"])
    if a.archive:
        if frag:
            res.check("archive SHA-256", sha256_file(a.archive) == frag["archive"]["sha256"], a.archive)
        d = os.path.join(a.work, "set")
        shutil.rmtree(d, ignore_errors=True)
        os.makedirs(d)
        if a.archive.endswith(".zip"):
            with zipfile.ZipFile(a.archive) as z:
                z.extractall(d)
        else:
            with tarfile.open(a.archive) as tf:
                tf.extractall(d, filter="data") if hasattr(tarfile, "data_filter") else tf.extractall(d)
    for tool, fn in TOOL_FILES[a.platform].items():
        p = os.path.join(d, fn)
        if not res.check(f"file {fn}", os.path.isfile(p) and os.path.getsize(p) > 10000):
            continue
        if tool in files:
            res.check(f"{fn} SHA-256", sha256_file(p) == files[tool]["sha256"])
        if a.platform != "windows":
            os.chmod(p, 0o755)
    return d, versions


def check_versions(res: Result, t: dict, versions: dict) -> None:
    print("versions:", flush=True)
    rc, out = run([t["hbcli"], "--version"], timeout=120)
    m = re.search(r"HandBrake\s+(\d+\.\d+\.\d+)", out)
    res.check("HandBrakeCLI version", bool(m) and (not versions.get("handbrake") or m.group(1) == versions["handbrake"]),
              m.group(1) if m else out[-300:])
    for tool in ("ffmpeg", "ffprobe"):
        rc, out = run([t[tool], "-hide_banner", "-version"] if tool == "ffmpeg" else [t[tool], "-version"], timeout=60)
        m = re.search(r"version\s+(\S+)", out)
        res.check(f"{tool} version", rc == 0 and bool(m) and (not versions.get("ffmpeg") or m.group(1) == versions["ffmpeg"]),
                  m.group(1) if m else out[-300:])
    rc, out = run([t["ffmpeg"], "-hide_banner", "-L"], timeout=60)
    res.check("ffmpeg license is LGPL", rc == 0 and "GNU Lesser General Public" in out and "GNU General Public License" not in out)
    for tool in ("mkvmerge", "mkvpropedit"):
        rc, out = run([t[tool], "--version"], timeout=60)
        m = re.search(r"\bv(\d+\.\d+(?:\.\d+)?)", out)
        res.check(f"{tool} version", rc == 0 and bool(m) and (not versions.get("mkvtoolnix") or m.group(1) == versions["mkvtoolnix"]),
                  m.group(1) if m else out[-300:])
    rc, out = run([t["7z"]], timeout=60)
    m = re.search(r"7-Zip\s+(?:\([^)]*\)\s+)?(\d+\.\d+)", out)
    res.check("7-Zip version", bool(m) and (not versions.get("7zip") or m.group(1) == versions["7zip"]),
              m.group(1) if m else out[-300:])


def check_ffmpeg_parts(res: Result, ff: str) -> None:
    print("ffmpeg parts used by HB Cluster:", flush=True)
    need = {
        "-encoders": ["pcm_s16le", "pcm_s24le", "srt", "ass", "mpeg4", "flac", "ac3"],
        "-decoders": ["h264", "hevc", "ac3", "eac3", "dca", "truehd", "flac", "pcm_bluray", "subrip", "ass", "hdmv_pgs_subtitle"],
        "-bsfs": ["dca_core"],
        "-filters": ["testsrc2", "sine"],
        "-muxers": ["matroska", "srt", "framemd5"],
        "-demuxers": ["matroska", "mpegts", "mov", "mpeg", "avi", "srt"],
        "-devices": ["lavfi"],
    }
    for opt, names in need.items():
        rc, out = run([ff, "-hide_banner", opt], timeout=60)
        words = set(re.findall(r"[\w.]+", out))
        miss = [n for n in names if n not in words]
        res.check(f"ffmpeg {opt}", rc == 0 and not miss, f"missing: {', '.join(miss)}" if miss else "")


def check_media(res: Result, t: dict, w: str) -> None:
    ff, fp = t["ffmpeg"], t["ffprobe"]
    srt = os.path.join(w, "subs.srt")
    with open(srt, "w", encoding="utf-8", newline="\n") as f:
        f.write(SRT)

    print("test source (FFmpeg):", flush=True)
    src = os.path.join(w, "source.mkv")
    rc, out = run([ff, "-hide_banner", "-nostdin", "-v", "error", "-y",
                   "-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=24:duration=10",
                   "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=10",
                   "-f", "lavfi", "-i", "sine=frequency=880:sample_rate=48000:duration=10",
                   "-i", srt,
                   "-map", "0:v", "-map", "1:a", "-map", "2:a", "-map", "3:s",
                   "-c:v", "mpeg4", "-q:v", "4", "-pix_fmt", "yuv420p",
                   "-c:a:0", "ac3", "-b:a:0", "192k", "-ac:a:0", "2", "-c:a:1", "flac", "-c:s", "srt",
                   "-metadata:s:a:0", "language=cze", "-metadata:s:a:0", "title=Czech",
                   "-metadata:s:a:1", "language=eng", "-metadata:s:s:0", "language=cze", src])
    info = probe(fp, src)
    ok = rc == 0 and [s.get("codec_name") for s in streams(info, "audio")] == ["ac3", "flac"] \
        and [s.get("codec_name") for s in streams(info, "subtitle")] == ["subrip"] and 9.5 < duration(info) < 10.5
    if not res.check("ffmpeg: test source (MPEG-4 + AC3 + FLAC + SRT, 10 s)", ok, out[-400:]):
        return

    print("HandBrakeCLI:", flush=True)
    o265 = os.path.join(w, "hb_x265.mkv")
    rc, out = run([t["hbcli"], "-i", src, "-o", o265, "-f", "av_mkv", "-e", "x265_10bit", "-q", "30",
                   "--encoder-preset", "ultrafast", "-a", "1,2", "-E", "copy:ac3,copy:flac", "-s", "1"], timeout=900)
    info = probe(fp, o265)
    v = (streams(info, "video") or [{}])[0]
    ok = rc == 0 and v.get("codec_name") == "hevc" and v.get("pix_fmt") == "yuv420p10le" \
        and [s.get("codec_name") for s in streams(info, "audio")] == ["ac3", "flac"] \
        and len(streams(info, "subtitle")) == 1 and 9.5 < duration(info) < 10.5
    res.check("HandBrakeCLI: x265 10-bit, audio and subtitles passthrough",
              ok, f"rc={rc} video={v.get('codec_name')}/{v.get('pix_fmt')} " + out[-600:])

    o264 = os.path.join(w, "hb_x264.mkv")
    rc, out = run([t["hbcli"], "-i", src, "-o", o264, "-f", "av_mkv", "-e", "x264", "-q", "30",
                   "--encoder-preset", "ultrafast", "-a", "1", "-E", "av_aac", "-B", "128", "--stop-at", "seconds:5"],
                  timeout=600)
    info = probe(fp, o264)
    v = (streams(info, "video") or [{}])[0]
    ok = rc == 0 and v.get("codec_name") == "h264" and [s.get("codec_name") for s in streams(info, "audio")] == ["aac"]
    res.check("HandBrakeCLI: x264 + AAC", ok, f"rc={rc} video={v.get('codec_name')} " + out[-600:])

    print("FFmpeg post-processing:", flush=True)
    if os.path.isfile(o265):
        pp = os.path.join(w, "pp.mkv")
        rc, out = run([ff, "-hide_banner", "-nostdin", "-v", "error", "-y", "-i", o265, "-i", src,
                       "-map_chapters", "0", "-map", "0:v", "-c:v", "copy", "-map", "1:a:1", "-c:a:0", "pcm_s24le",
                       "-metadata:s:a:0", "title=PCM", "-map", "0:s", "-c:s", "srt", "-f", "matroska", pp])
        info = probe(fp, pp)
        res.check("ffmpeg: PCM 24-bit into MKV next to copied video",
                  rc == 0 and [s.get("codec_name") for s in streams(info, "audio")] == ["pcm_s24le"], out[-400:])
    ass = os.path.join(w, "subs_ass.mkv")
    rc, out = run([ff, "-hide_banner", "-nostdin", "-v", "error", "-y", "-i", src, "-map", "0:s:0", "-c:s", "ass", ass])
    rc2, out2 = run([ff, "-hide_banner", "-nostdin", "-v", "error", "-i", ass, "-map", "0:s:0", "-f", "srt", "-"])
    res.check("ffmpeg: ASS -> SRT (UTF-8)", rc == 0 and rc2 == 0 and SUB_TEXT in out2, (out + out2)[-400:])
    rc, out = run([ff, "-hide_banner", "-nostdin", "-v", "error", "-i", src, "-map", "0:s:0", "-c", "copy", "-f", "framemd5", "-"])
    res.check("ffmpeg: framemd5 of a subtitle track",
              rc == 0 and len([ln for ln in out.splitlines() if ln and not ln.startswith("#")]) >= 2, out[-400:])
    dts = os.path.join(w, "dts.mkv")
    core = os.path.join(w, "dts_core.mkv")
    rc, out = run([ff, "-hide_banner", "-nostdin", "-v", "error", "-y", "-f", "lavfi",
                   "-i", "sine=frequency=1000:sample_rate=48000:duration=2", "-ac", "2", "-c:a", "dca", "-strict", "-2", dts])
    rc2, out2 = run([ff, "-hide_banner", "-nostdin", "-v", "error", "-y", "-i", dts, "-map", "0:a", "-c:a", "copy",
                     "-bsf:a", "dca_core", core])
    res.check("ffmpeg: DTS + bsf dca_core", rc == 0 and rc2 == 0 and
              [s.get("codec_name") for s in streams(probe(fp, core), "audio")] == ["dts"], (out + out2)[-400:])
    gpu = os.path.join(w, "gpu_probe_sample.mkv")
    rc, out = run([ff, "-hide_banner", "-nostdin", "-loglevel", "error", "-f", "lavfi",
                   "-i", "testsrc2=size=1280x720:rate=24:duration=2", "-c:v", "mpeg4", "-q:v", "4",
                   "-pix_fmt", "yuv420p", "-an", "-y", gpu])
    res.check("ffmpeg: GPU test sample (lavfi testsrc2 -> MPEG-4)",
              rc == 0 and os.path.isfile(gpu) and os.path.getsize(gpu) > 1024, out[-400:])

    print("MKVToolNix:", flush=True)
    base = o265 if os.path.isfile(o265) else src
    mm = os.path.join(w, "mkvmerge.mkv")
    rc, out = run([t["mkvmerge"], "-o", mm, base, "--language", "0:eng", "--track-name", "0:Extra", srt], timeout=300)
    info = probe(fp, mm)
    res.check("mkvmerge: add an SRT track", rc in (0, 1) and len(streams(info, "subtitle")) == 2, out[-400:])
    if os.path.isfile(mm):
        rc, out = run([t["mkvpropedit"], mm, "--edit", "info", "--set", "title=HB Cluster test",
                       "--edit", "track:a1", "--set", "name=Czech audio"], timeout=120)
        info = probe(fp, mm)
        a0 = (streams(info, "audio") or [{}])[0]
        res.check("mkvpropedit: file title and track name",
                  rc == 0 and tag(info.get("format") or {}, "title") == "HB Cluster test" and tag(a0, "title") == "Czech audio",
                  out[-400:])

    print("7-Zip:", flush=True)
    arc = os.path.join(w, "test.7z")
    outd = os.path.join(w, "7z_out")
    rc, out = run([t["7z"], "a", "-t7z", "-mx=1", arc, srt, src], timeout=300)
    rc2, out2 = run([t["7z"], "x", "-y", "-o" + outd, arc], timeout=300)
    same = all(os.path.isfile(os.path.join(outd, os.path.basename(p))) and
               sha256_file(os.path.join(outd, os.path.basename(p))) == sha256_file(p) for p in (srt, src))
    res.check("7-Zip: pack + unpack (SHA-256 match)", rc == 0 and rc2 == 0 and same, (out + out2)[-400:])


def main() -> int:
    ap = argparse.ArgumentParser(description="Test one platform of an HB Cluster tool set.")
    ap.add_argument("--platform", required=True, choices=sorted(TOOL_FILES))
    ap.add_argument("--dir", default="")
    ap.add_argument("--archive", default="")
    ap.add_argument("--fragment", default="")
    ap.add_argument("--versions", default="", help='JSON {"handbrake": …, "ffmpeg": …, "mkvtoolnix": …, "7zip": …}')
    ap.add_argument("--work", default="")
    ap.add_argument("--report", default="", help="write results as JSON")
    ap.add_argument("--exec-wrapper", default="", help='run the tools through this program (debugging, e.g. "wine64")')
    a = ap.parse_args()
    if a.exec_wrapper:
        EXEC_WRAPPER[:] = a.exec_wrapper.split()
    if not (a.dir or a.archive or a.fragment):
        ap.error("--dir, --archive or --fragment is required")
    a.work = a.work or tempfile.mkdtemp(prefix="hbt-test-")
    os.makedirs(a.work, exist_ok=True)
    res = Result()
    t0 = time.time()
    print(f"HB Cluster tool set test: platform {a.platform}, work dir {a.work}", flush=True)
    d, versions = prepare(a, res)
    if not res.failed:
        t = {tool: os.path.join(d, fn) for tool, fn in TOOL_FILES[a.platform].items()}
        check_versions(res, t, versions)
        check_ffmpeg_parts(res, t["ffmpeg"])
        media = os.path.join(a.work, "media")
        shutil.rmtree(media, ignore_errors=True)
        os.makedirs(media)
        check_media(res, t, media)
    bad = res.failed
    print(f"\n{len(res.items) - len(bad)}/{len(res.items)} checks passed in {time.time() - t0:.0f} s", flush=True)
    for b in bad:
        print(("::error::" if os.environ.get("GITHUB_ACTIONS") == "true" else "[x] ") + b["name"], flush=True)
    if a.report:
        with open(a.report, "w", encoding="utf-8") as f:
            json.dump({"platform": a.platform, "checks": res.items}, f, indent=2)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
