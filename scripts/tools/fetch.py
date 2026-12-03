#!/usr/bin/env python3
# ==============================================================================
# HB CLUSTER - SADA NÁSTROJŮ: STAŽENÍ SOUBORU (scripts/tools/fetch.py)
# ==============================================================================
"""
Stáhne jeden soubor s opakováním a volitelnou kontrolou SHA-256. Jen standardní knihovna Pythonu.

    python3 fetch.py URL CIL [--mirror URL2 ...] [--sha256 HEX] [--gh-asset VLASTNIK/REPO TAG]

--gh-asset: soubor je příloha GitHub Release – otisk SHA-256 se ověří proti údaji „digest“ z GitHub API
(GitHub ho počítá při nahrání přílohy). Když API otisk nevrátí (výpadek, limit dotazů), jen se vypíše varování
a soubor se použije (přenos chrání HTTPS).

HBT_DIGESTS (volitelné): JSON {"název souboru": "sha256"} – otisky příloh, které už zjistil job „check“
(upstream.py, s tokenem GitHubu); kontejner sestavení pak token nepotřebuje.
HBT_DL_CACHE (volitelné, ladění bez internetu): složka s předem staženými soubory – soubor se stejným názvem
se vezme odtud a nestahuje se.
"""
import argparse
import hashlib
import json
import os
import shutil
import sys
import time
import urllib.error
import urllib.request

USER_AGENT = "hb-cluster-tools/1"


def log(msg: str) -> None:
    print(msg, flush=True)


def warn(msg: str) -> None:
    # V GitHub Actions jako žluté upozornění v souhrnu běhu
    print(("::warning::" if os.environ.get("GITHUB_ACTIONS") == "true" else "[!] ") + msg, flush=True)


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _request(url: str, headers: dict = None, timeout: int = 60):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, **(headers or {})})
    return urllib.request.urlopen(req, timeout=timeout)


def github_api(path: str, timeout: int = 30):
    """GET na api.github.com (s tokenem z GITHUB_TOKEN / GH_TOKEN, když je k dispozici). Vrací JSON."""
    hdr = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
    tok = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if tok:
        hdr["Authorization"] = "Bearer " + tok
    last = None
    for attempt in range(1, 4):
        try:
            with _request("https://api.github.com/" + path.lstrip("/"), hdr, timeout) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            if e.code in (401, 403, 404, 410, 422):
                raise
            last = e
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            last = e
        time.sleep(5 * attempt)
    raise RuntimeError(f"GitHub API {path}: {last}")


def github_asset_digest(repo: str, tag: str, name: str) -> str:
    """SHA-256 přílohy GitHub Release podle GitHub API ("digest": "sha256:…"), nebo "" když není."""
    try:
        known = json.loads(os.environ.get("HBT_DIGESTS") or "{}")
    except ValueError:
        known = {}
    if known.get(name):
        return str(known[name]).lower()
    try:
        rel = github_api(f"repos/{repo}/releases/tags/{tag}")
    except Exception as e:
        warn(f"GitHub API for {repo} {tag} not available ({e}) - {name} not verified against the GitHub digest")
        return ""
    for a in rel.get("assets") or []:
        if a.get("name") == name:
            d = str(a.get("digest") or "")
            if d.startswith("sha256:"):
                return d.split(":", 1)[1].lower()
            warn(f"{repo} {tag}: asset {name} has no digest in the GitHub API - not verified")
            return ""
    raise RuntimeError(f"{repo} {tag}: release has no asset {name}")


def download(urls, dest: str, sha256: str = "", gh_asset=None, retries: int = 4, timeout: int = 120) -> str:
    """Stáhne první dostupnou adresu z `urls` do `dest`. Vrací SHA-256 staženého souboru."""
    if isinstance(urls, str):
        urls = [urls]
    os.makedirs(os.path.dirname(os.path.abspath(dest)) or ".", exist_ok=True)
    name = os.path.basename(dest)
    expect = (sha256 or "").lower()
    if gh_asset and not expect:
        repo, tag = gh_asset
        expect = github_asset_digest(repo, tag, os.path.basename(urls[0].split("?", 1)[0]))

    cache = os.environ.get("HBT_DL_CACHE")
    if cache and os.path.isfile(os.path.join(cache, name)):
        shutil.copyfile(os.path.join(cache, name), dest)
        log(f"[cache] {name}")
    else:
        tmp = dest + ".part"
        last = None
        done = False
        for url in urls:
            for attempt in range(1, retries + 1):
                try:
                    log(f"[get] {url}" + (f" (attempt {attempt})" if attempt > 1 else ""))
                    with _request(url, timeout=timeout) as r, open(tmp, "wb") as f:
                        shutil.copyfileobj(r, f, 1 << 20)
                    os.replace(tmp, dest)
                    done = True
                    break
                except urllib.error.HTTPError as e:
                    last = e
                    if e.code in (403, 404, 410):
                        break   # tahle adresa soubor nemá – zkusit další zrcadlo
                except (urllib.error.URLError, TimeoutError, OSError) as e:
                    last = e
                time.sleep(min(60, 5 * attempt * attempt))
            if done:
                break
        if not done:
            try:
                os.remove(tmp)
            except OSError:
                pass
            raise RuntimeError(f"download failed: {name} ({last})")

    got = sha256_file(dest)
    if expect and got != expect:
        os.remove(dest)
        raise RuntimeError(f"SHA-256 mismatch for {name}: expected {expect}, got {got}")
    log(f"[ok] {name} {os.path.getsize(dest)} B sha256={got}" + (" (verified)" if expect else ""))
    return got


def main() -> int:
    ap = argparse.ArgumentParser(description="Download one file (retries, optional SHA-256 check).")
    ap.add_argument("url")
    ap.add_argument("dest")
    ap.add_argument("--mirror", action="append", default=[], help="next URL to try when the first one fails")
    ap.add_argument("--sha256", default="")
    ap.add_argument("--gh-asset", nargs=2, metavar=("OWNER/REPO", "TAG"))
    a = ap.parse_args()
    try:
        download([a.url] + a.mirror, a.dest, a.sha256, tuple(a.gh_asset) if a.gh_asset else None)
    except Exception as e:
        print(f"::error::{e}" if os.environ.get("GITHUB_ACTIONS") == "true" else f"[x] {e}", file=sys.stderr, flush=True)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
