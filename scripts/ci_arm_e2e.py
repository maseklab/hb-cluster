#!/usr/bin/env python3
"""HB Cluster – end-to-end test (CI, nejčastěji na skutečném ARM stroji GitHubu).

Spustí Manager a Linux worker z publikovaných obrazů vedle sebe (Docker Compose, bez emulace) a ověří celý tok:
  1. obě služby běží na očekávané architektuře,
  2. Manager si stáhne sadu nástrojů z GitHubu pro architekturu workeru (u ARM platforma "linux_arm64") a worker
     ji od něj převezme (obraz workeru vlastní nástroje nemá, 2.15),
  3. import fronty ve formátu Windows HandBrake GUI (scripts/ci/hb-ci-queue.json) projde a převod krátkého
     vygenerovaného videa (vyrobí ho ffmpeg ze sady ve workeru) skončí s výsledkem H.265 + zvuk.
Při chybě uloží logy obou kontejnerů a stav Manageru do <work>/logs (workflow je nahraje jako artefakt).

Použití:  python3 scripts/ci_arm_e2e.py --work /tmp/hb-e2e [--tag dev] [--expect-arch arm64]
Lokálně bez Dockeru (jen pro ladění logiky): --local --manager-url http://127.0.0.1:8383 (Manager a worker spuštěné ručně
s INPUTS_DIR / OUTPUTS_DIR = <work>/inputs, <work>/outputs).
"""
import argparse
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
QUEUE_FIXTURE = os.path.join(REPO_ROOT, "scripts", "ci", "hb-ci-queue.json")
SAMPLE_REL = os.path.join("hb-ci", "hb-ci-sample.mkv")     # odpovídá cestě \\NAS\downloads\hb-ci\hb-ci-sample.mkv ve fixture
ALL_TOOLS = ("hbcli", "ffmpeg", "ffprobe", "mkvpropedit", "mkvmerge", "7z")
LINUX_SETS = {"amd64": "linux", "arm64": "linux_arm64"}
MACHINE = {"amd64": "x86_64", "arm64": "aarch64"}
WORKER_NAME = "CI-Worker"
# Složka s nástroji workeru v kontejneru. Od 2.15.0-dev.7 má každá sada vlastní podsložku a /data/binaries/current.json
# ukazuje na tu, se kterou poběží nové převody – nastaví worker_tools_dir(), jakmile worker nástroje převezme.
WORKER_BIN = "/data/binaries"

COMPOSE = """name: hb-e2e
services:
  manager:
    image: {mgr}
    container_name: hb-e2e-manager
    ports:
      - "127.0.0.1:{port}:8383"
    environment:
      - TZ=UTC
      - HB_UPDATE_CHANNEL={channel}
    volumes:
      - ./manager-data:/data
      - ./inputs:/inputs:ro
      - ./outputs:/outputs
  worker:
    image: {wrk}
    container_name: hb-e2e-worker
    depends_on:
      - manager
    environment:
      - MANAGER_URL=http://manager:8383
      - WORKER_NAME={name}
      - TZ=UTC
    volumes:
      - ./worker-data:/data
      - ./inputs:/inputs:ro
      - ./outputs:/outputs
"""


class TestFailed(Exception):
    pass


def log(msg):
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def host_arch():
    m = (platform.machine() or "").lower()
    return "arm64" if m in ("aarch64", "arm64") else ("amd64" if m in ("x86_64", "amd64") else m)


def run(cmd, check=True, capture=True, timeout=600):
    r = subprocess.run(cmd, capture_output=capture, text=True, errors="replace", timeout=timeout)
    if check and r.returncode != 0:
        raise TestFailed(f"command failed ({r.returncode}): {' '.join(cmd)}\n{(r.stdout or '')[-2000:]}\n{(r.stderr or '')[-2000:]}")
    return r


class Manager:
    def __init__(self, url):
        self.url = url.rstrip("/")

    def get(self, path, timeout=15):
        with urllib.request.urlopen(self.url + path, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))

    def try_get(self, path, timeout=15):
        try:
            return self.get(path, timeout)
        except Exception:
            return None

    def upload_json(self, path, filename, data: bytes):
        bnd = "----hbci" + uuid.uuid4().hex
        body = (f"--{bnd}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{filename}\"\r\n"
                f"Content-Type: application/json\r\n\r\n").encode("utf-8") + data + f"\r\n--{bnd}--\r\n".encode("utf-8")
        req = urllib.request.Request(self.url + path, data=body, method="POST",
                                     headers={"Content-Type": f"multipart/form-data; boundary={bnd}"})
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.loads(r.read().decode("utf-8"))


def wait_for(what, fn, timeout_s, interval_s=10):
    """fn() vrací (hotovo: bool, popis stavu: str); TestFailed z fn ukončí čekání hned."""
    t0 = time.time()
    last = None
    while True:
        done, state = fn()
        if state != last:
            log(f"{what}: {state}")
            last = state
        if done:
            return
        if time.time() - t0 > timeout_s:
            raise TestFailed(f"timeout ({timeout_s // 60} min) – {what}: {state}")
        time.sleep(interval_s)


def worker_tools_dir():
    """Složka aktuální sady nástrojů ve workeru (/data/binaries/<sada>_<otisk>_g<generace> podle current.json)."""
    r = run(["docker", "exec", "hb-e2e-worker", "cat", "/data/binaries/current.json"], check=False, timeout=60)
    try:
        name = str((json.loads(r.stdout or "{}") or {}).get("name") or "")
    except (ValueError, AttributeError):
        name = ""
    if not name or "/" in name or "\\" in name or name.startswith("."):
        raise TestFailed(f"worker has no current tool set folder in /data/binaries/current.json: "
                         f"{((r.stdout or '') + (r.stderr or '')).strip()[:300]}")
    return "/data/binaries/" + name


def make_sample(args, work):
    """Krátké zkušební video. V kontejneru workeru ffmpegem ze sady nástrojů (obraz vlastní ffmpeg nemá; sada je
    LGPL build bez libx264 – video MPEG-4 Part 2, zvuk AC-3), lokálně systémovým ffmpeg."""
    dst = os.path.join(work, "inputs", SAMPLE_REL)
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    ff_args = ["-hide_banner", "-loglevel", "error", "-y",
               "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=25",
               "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000",
               "-t", "8", "-map", "0:v", "-map", "1:a",
               "-c:v", "mpeg4", "-q:v", "4", "-pix_fmt", "yuv420p", "-c:a", "ac3", "-b:a", "128k", "-ac", "2"]
    if args.local:
        run(["ffmpeg"] + ff_args + [dst])
    else:
        tmp_c = "/data/" + os.path.basename(dst)
        run(["docker", "exec", "hb-e2e-worker", WORKER_BIN + "/ffmpeg"] + ff_args + [tmp_c])
        shutil.copyfile(os.path.join(work, "worker-data", os.path.basename(dst)), dst)
    log(f"sample video ready: {SAMPLE_REL} ({os.path.getsize(dst)} B)")


def probe(args, path, work):
    pr_args = ["-v", "error", "-show_entries", "stream=codec_type,codec_name:format=duration", "-of", "json"]
    if args.local:
        r = run(["ffprobe"] + pr_args + [path])
    else:
        rel = os.path.relpath(path, os.path.join(work, "outputs")).replace(os.sep, "/")
        r = run(["docker", "exec", "hb-e2e-worker", WORKER_BIN + "/ffprobe"] + pr_args + ["/outputs/" + rel])
    return json.loads(r.stdout or "{}")


def collect_logs(args, work, mgr):
    """Logy se sbírají vždy (i po pádu samotného skriptu) a nikdy nesmí shodit úklid – každá část zvlášť."""
    ld = os.path.join(work, "logs")
    try:
        os.makedirs(ld, exist_ok=True)
    except Exception as e:
        log(f"cannot create log dir {ld}: {e}")
        return
    if not args.local:
        for c in ("hb-e2e-manager", "hb-e2e-worker"):
            try:
                r = subprocess.run(["docker", "logs", c], capture_output=True, text=True, errors="replace", timeout=60)
                with open(os.path.join(ld, f"{c}.log"), "w", encoding="utf-8") as f:
                    f.write((r.stdout or "") + (r.stderr or ""))
            except Exception as e:
                log(f"docker logs {c} failed: {e}")
    for name, path in (("state.json", "/api/v2/state"), ("toolset.json", "/api/v2/toolset")):
        try:
            d = mgr.try_get(path, 30) if mgr else None
            if d is not None:
                with open(os.path.join(ld, name), "w", encoding="utf-8") as f:
                    json.dump(d, f, indent=2, ensure_ascii=False)
        except Exception as e:
            log(f"saving {name} failed: {e}")
    log(f"logs saved to {ld}")


def find_worker(state):
    for w in (state or {}).get("workers") or []:
        if w.get("worker_name") == WORKER_NAME:
            return w
    return None


def main():
    global WORKER_BIN
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--work", default="/tmp/hb-e2e")
    ap.add_argument("--tag", default="dev", help="tag obrazů ghcr.io/maseklab/hb-manager|hb-worker")
    ap.add_argument("--registry", default="ghcr.io/maseklab")
    ap.add_argument("--expect-arch", default="", help="amd64 / arm64 (výchozí = architektura tohoto stroje)")
    ap.add_argument("--port", type=int, default=8383)
    ap.add_argument("--tools-timeout", type=int, default=20, help="minuty na stažení sady nástrojů")
    ap.add_argument("--channel", default="dev", help="kanál Manageru pro sadu nástrojů (dev = nejnovější sada z GitHubu)")
    ap.add_argument("--encode-timeout", type=int, default=20, help="minuty na zkušební převod")
    ap.add_argument("--local", action="store_true", help="bez Dockeru – Manager a worker už běží (ladění)")
    ap.add_argument("--manager-url", default="")
    ap.add_argument("--skip-tools", action="store_true", help="jen s --local: nečekat na nástroje (ladění)")
    args = ap.parse_args()

    arch = args.expect_arch or host_arch()
    lin_set = LINUX_SETS.get(arch)
    if not lin_set:
        raise SystemExit(f"unsupported architecture: {arch}")
    args.manager_image = f"{args.registry}/hb-manager:{args.tag}"
    args.worker_image = f"{args.registry}/hb-worker:{args.tag}"
    work = os.path.abspath(args.work)
    mgr = Manager(args.manager_url or f"http://127.0.0.1:{args.port}")
    log(f"HB Cluster e2e test – architecture {arch} (tool set '{lin_set}'), images :{args.tag}, work dir {work}")

    try:
        # 0) příprava: čistá pracovní složka
        if not args.local:
            if os.path.isdir(work):
                shutil.rmtree(work, ignore_errors=True)
            for d in ("manager-data", "worker-data", "inputs", "outputs"):
                os.makedirs(os.path.join(work, d), exist_ok=True)
            run(["docker", "pull", "-q", args.manager_image], timeout=900)
            run(["docker", "pull", "-q", args.worker_image], timeout=900)

        # 1) start a architektura
        if not args.local:
            with open(os.path.join(work, "docker-compose.yml"), "w", encoding="utf-8") as f:
                f.write(COMPOSE.format(mgr=args.manager_image, wrk=args.worker_image, port=args.port, name=WORKER_NAME,
                                       channel=args.channel))
            run(["docker", "compose", "-f", os.path.join(work, "docker-compose.yml"), "up", "-d"], timeout=300)
            for c in ("hb-e2e-manager", "hb-e2e-worker"):
                m = run(["docker", "exec", c, "uname", "-m"]).stdout.strip()
                if m != MACHINE[arch]:
                    raise TestFailed(f"{c} runs as '{m}', expected {MACHINE[arch]}")
                log(f"{c}: {m} OK")

        def mgr_ready():
            v = mgr.try_get("/api/update/version", 10)
            return (bool(v and v.get("version")), f"version {v.get('version')}" if v else "not answering")
        wait_for("Manager", mgr_ready, 180, 3)

        def worker_online():
            w = find_worker(mgr.try_get("/api/v2/state", 30))
            if not w:
                return False, "not connected yet"
            return bool(w.get("is_online")) and w.get("arch") == arch, f"online={w.get('is_online')} arch={w.get('arch')} v{w.get('version')}"
        wait_for("worker", worker_online, 300, 5)

        # 2) sada nástrojů pro architekturu workeru: Manager ji stáhne z GitHubu sám (platforma workeru v clusteru)
        def tools_ready():
            b = mgr.try_get("/api/v2/toolset", 30)
            if not b:
                return False, "Manager not answering"
            ts = b.get("toolset") or {}
            pl = (ts.get("platforms") or {}).get(lin_set) or {}
            sset = (b.get("binaries") or {}).get(lin_set) or {}
            have = [t for t in ALL_TOOLS if (sset.get(t) or {}).get("available")]
            if ts.get("error") and not ts.get("busy") and pl.get("state") != "ok":
                raise TestFailed(f"tool set download failed: {ts.get('error')}")
            state = (f"{len(have)}/{len(ALL_TOOLS)} {lin_set} tools, platform {pl.get('state')} {pl.get('set') or ''}, "
                     f"Manager {ts.get('phase') or 'idle'} {ts.get('busy_set') or ''} {ts.get('done', 0)}/{ts.get('total', 0)} B, "
                     f"active {(ts.get('active') or {}).get('set') or '-'}")
            return len(have) == len(ALL_TOOLS) and pl.get("state") == "ok", state
        if args.local and args.skip_tools:
            log("tools: skipped (--local --skip-tools)")
        else:
            wait_for("tools", tools_ready, args.tools_timeout * 60, 10)
            b = mgr.get("/api/v2/toolset")
            hb_ver = ((b.get("binaries") or {}).get(lin_set) or {}).get("hbcli", {}).get("version") or ""
            log(f"{lin_set} tool set {((b.get('toolset') or {}).get('active') or {}).get('set')}: HandBrakeCLI {hb_ver or '?'}")

        def worker_uses_central():
            w = find_worker(mgr.try_get("/api/v2/state", 30)) or {}
            d = ((w.get("telemetry") or {}).get("diag") or {})
            src, ver = str(d.get("hb_source") or ""), str(d.get("hb_version") or "")
            ff_src = str(d.get("ffmpeg_source") or "")
            ok = ("manager" in src.lower() and "manager" in ff_src.lower()
                  and (not hb_ver or ver.lstrip("v") == hb_ver.lstrip("v")))
            return ok, f"HandBrakeCLI {ver or '?'} from '{src or '?'}', ffmpeg {d.get('ffmpeg_version') or '?'} from '{d.get('ffmpeg_source') or '?'}'"
        if not (args.local and args.skip_tools):
            wait_for("worker tools", worker_uses_central, 600, 10)
            if not args.local:
                # Centrální nástroje, které si worker stáhl, musí jít na této architektuře opravdu spustit
                # (ze složky aktuální sady – od 2.15.0-dev.7 má každá sada ve workeru vlastní složku)
                WORKER_BIN = worker_tools_dir()
                log(f"worker tool set folder: {WORKER_BIN}")
                for cmd in ([WORKER_BIN + "/HandBrakeCLI", "--version"], [WORKER_BIN + "/ffmpeg", "-version"],
                            [WORKER_BIN + "/ffprobe", "-version"],
                            [WORKER_BIN + "/mkvmerge", "--version"], [WORKER_BIN + "/mkvpropedit", "--version"],
                            [WORKER_BIN + "/7zz", "i"]):
                    r = run(["docker", "exec", "hb-e2e-worker"] + cmd, check=False, timeout=60)
                    first = ((r.stdout or "") + (r.stderr or "")).strip().splitlines()
                    # HandBrakeCLI: stačí výpis verze („HandBrake 1.x“) – ne samotné slovo z cesty v chybě zavaděče knihoven
                    if r.returncode != 0 and not (cmd[0].endswith("HandBrakeCLI") and re.search(r"HandBrake\s+\d+\.\d+", "\n".join(first))):
                        raise TestFailed(f"central tool does not run in the worker: {' '.join(cmd)} (exit {r.returncode}): {' | '.join(first[-5:])}")
                    log(f"{os.path.basename(cmd[0])}: {first[0][:100] if first else 'OK'}")

        # 3) zkušební video (ffmpeg ze sady) a převod z exportu fronty Windows HandBrake GUI
        make_sample(args, work)
        with open(QUEUE_FIXTURE, "rb") as f:
            res = mgr.upload_json("/api/v2/jobs/import", "hb-ci-queue.json", f.read())
        if not res.get("ok") or int(res.get("added") or 0) != 1:
            raise TestFailed(f"queue import failed: {res}")
        log(f"queue imported: {res}")

        job_id = None
        for j in (mgr.get("/api/v2/state").get("queue") or []):
            if not j.get("is_system_job") and "hb-ci-sample" in str(j.get("original_filename") or ""):
                job_id = j.get("id")
        if not job_id:
            raise TestFailed("imported job not found in queue")
        log(f"job #{job_id} queued")

        def job_done():
            s = mgr.try_get(f"/api/jobs/{job_id}/status", 15) or {}
            status = s.get("status") or "?"
            if status in ("ERROR", "CANCELLED", "REVOKED"):
                det = ""
                for j in (mgr.try_get("/api/v2/state", 30) or {}).get("queue") or []:
                    if j.get("id") == job_id:
                        det = j.get("error_detail") or ""
                raise TestFailed(f"job #{job_id} ended {status}: {det}")
            return status == "COMPLETED", status
        wait_for(f"job #{job_id}", job_done, args.encode_timeout * 60, 10)

        # 4) výstup: H.265 + zvuk, délka odpovídá vzorku
        outs = []
        for root_d, _, files in os.walk(os.path.join(work, "outputs")):
            outs += [os.path.join(root_d, fn) for fn in files if "hb-ci-sample" in fn and fn.lower().endswith(".mkv")]
        if not outs:
            raise TestFailed("no output file hb-ci-sample*.mkv in outputs")
        out = max(outs, key=os.path.getmtime)
        info = probe(args, out, work)
        streams = info.get("streams") or []
        vcod = [s.get("codec_name") for s in streams if s.get("codec_type") == "video"]
        acod = [s.get("codec_name") for s in streams if s.get("codec_type") == "audio"]
        dur = float((info.get("format") or {}).get("duration") or 0)
        log(f"output {os.path.relpath(out, work)}: video {vcod}, audio {acod}, {dur:.1f} s, {os.path.getsize(out)} B")
        if vcod != ["hevc"] or not acod or not (6.0 <= dur <= 10.0):
            raise TestFailed(f"unexpected output: video={vcod} audio={acod} duration={dur}")

        log("E2E TEST PASSED")
        if not args.local:
            collect_logs(args, work, mgr)
        return 0
    except (TestFailed, subprocess.TimeoutExpired, urllib.error.URLError) as e:
        log(f"E2E TEST FAILED: {e}")
        collect_logs(args, work, mgr)
        return 1
    except BaseException as e:   # chyba samotného skriptu i přerušení – logy uložit vždy
        log(f"E2E TEST FAILED (unexpected {type(e).__name__}): {e}")
        collect_logs(args, work, mgr)
        if isinstance(e, (KeyboardInterrupt, SystemExit)):
            raise
        return 1
    finally:
        if not args.local:
            try:
                subprocess.run(["docker", "compose", "-f", os.path.join(work, "docker-compose.yml"), "down", "--remove-orphans"],
                               capture_output=True, text=True, errors="replace", timeout=180)
            except Exception as e:
                log(f"docker compose down failed: {e}")


if __name__ == "__main__":
    sys.exit(main())
