#!/usr/bin/env python3
# ==============================================================================
# HB CLUSTER - SADA NÁSTROJŮ: STAŽENÍ SOUBORU (scripts/tools/fetch.py)
# ==============================================================================
"""
Stáhne jeden soubor s opakováním a volitelnou kontrolou SHA-256. Jen standardní knihovna Pythonu.

    python3 fetch.py URL CIL [--mirror URL2 ...] [--sha256 HEX] [--gh-asset VLASTNIK/REPO TAG] [--pgp-key OTISK]

--gh-asset: soubor je příloha GitHub Release – otisk SHA-256 se ověří proti údaji „digest“ z GitHub API
(GitHub ho počítá při nahrání přílohy). V GitHub Actions soubor bez otisku sestavení zastaví (2.16.0-dev.29,
AUD-6.4b); při ručním ladění se jen vypíše varování.
--pgp-key: soubor je veřejný klíč PGP – musí v něm být právě jeden klíč, a to s tímhle otiskem.
Stažený soubor s jiným SHA-256 se zahodí a zkusí se znovu / z dalšího zrcadla.

HBT_DIGESTS (volitelné): JSON {"název souboru": "sha256"} – otisky souborů, které už zjistil job „check“
(upstream.py: přílohy vydání podle GitHubu, FFmpeg po ověření podpisu); kontejner sestavení pak token nepotřebuje.
Platí pro každý soubor, který je v seznamu, i bez --gh-asset.
HBT_DL_CACHE (volitelné, ladění bez internetu): složka s předem staženými soubory – soubor se stejným názvem
se vezme odtud a nestahuje se.
"""
import argparse
import base64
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


def http_get(url: str, headers: dict = None, timeout: int = 60, attempts: int = 4) -> bytes:
    """Obsah adresy; krátký výpadek sítě nebo chyba serveru (5xx, 429) se zkusí znovu (2.16.0-dev.29, AUD-6.4i)."""
    for attempt in range(1, attempts + 1):
        try:
            with _request(url, headers, timeout) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if (e.code < 500 and e.code != 429) or attempt == attempts:
                raise
        except (urllib.error.URLError, TimeoutError, OSError):
            if attempt == attempts:
                raise
        time.sleep(5 * attempt)
    raise RuntimeError(url)     # sem se nedostane


def known_digest(name: str) -> str:
    """SHA-256 souboru, který už ověřil job „check“ (HBT_DIGESTS), nebo ""."""
    try:
        return str((json.loads(os.environ.get("HBT_DIGESTS") or "{}") or {}).get(name) or "").lower()
    except ValueError:
        return ""


def pgp_key_fingerprints(data: bytes) -> list:
    """Otisky (v4, SHA-1) hlavních klíčů v souboru s veřejným klíčem PGP – binárním i textovém (ASCII armor).
    Bez gpg, protože kontejner sestavení ho nemá. Podklíče a podpisy se přeskočí."""
    if b"-----BEGIN PGP PUBLIC KEY BLOCK-----" in data:
        body, take = [], False
        for ln in data.decode("ascii", "replace").splitlines():
            if ln.startswith("-----"):
                take = False
            elif not ln.strip() and not body:
                take = True         # prázdný řádek odděluje hlavičky od obsahu
            elif take and not ln.startswith("="):
                body.append(ln.strip())
        data = base64.b64decode("".join(body))
    out, i = [], 0
    while i < len(data):
        t = data[i]
        if not t & 0x80:
            raise RuntimeError("not a PGP key file")
        i += 1
        if t & 0x40:                # nový formát hlavičky
            tag, n = t & 0x3F, data[i]
            i += 1
            if 192 <= n < 224:
                n = ((n - 192) << 8) + data[i] + 192
                i += 1
            elif n == 255:
                n = int.from_bytes(data[i:i + 4], "big")
                i += 4
            elif n >= 224:
                raise RuntimeError("unsupported PGP packet length")
        else:                       # starý formát
            tag, size = (t >> 2) & 0x0F, (1, 2, 4, 0)[t & 3]
            if not size:
                raise RuntimeError("unsupported PGP packet length")
            n = int.from_bytes(data[i:i + size], "big")
            i += size
        pkt = data[i:i + n]
        i += n
        if tag == 6 and pkt[:1] == b"\x04":
            out.append(hashlib.sha1(b"\x99" + len(pkt).to_bytes(2, "big") + pkt).hexdigest().upper())
    return out


def check_pgp_key(path: str, fingerprint: str) -> None:
    with open(path, "rb") as f:
        got = pgp_key_fingerprints(f.read())
    want = fingerprint.replace(" ", "").upper()
    if got != [want]:
        os.remove(path)
        raise RuntimeError(f"{os.path.basename(path)}: expected the PGP key {want}, got {', '.join(got) or 'none'}")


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
    """SHA-256 přílohy GitHub Release podle GitHub API ("digest": "sha256:…"). Když není: v Actions chyba, jinak ""."""
    known = known_digest(name)
    if known:
        return known

    def missing(why: str) -> str:
        if os.environ.get("GITHUB_ACTIONS") == "true":
            raise RuntimeError(f"{repo} {tag}: {name} cannot be verified ({why})")
        warn(f"{repo} {tag}: {name} not verified ({why})")
        return ""
    try:
        rel = github_api(f"repos/{repo}/releases/tags/{tag}")
    except Exception as e:
        return missing(f"GitHub API: {e}")
    for a in rel.get("assets") or []:
        if a.get("name") == name:
            d = str(a.get("digest") or "")
            if d.startswith("sha256:"):
                return d.split(":", 1)[1].lower()
            return missing("no digest in the GitHub API")
    raise RuntimeError(f"{repo} {tag}: release has no asset {name}")


def download(urls, dest: str, sha256: str = "", gh_asset=None, retries: int = 4, timeout: int = 120) -> str:
    """Stáhne první dostupnou adresu z `urls` do `dest`. Vrací SHA-256 staženého souboru."""
    if isinstance(urls, str):
        urls = [urls]
    os.makedirs(os.path.dirname(os.path.abspath(dest)) or ".", exist_ok=True)
    name = os.path.basename(dest)
    expect = (sha256 or "").lower() or known_digest(name)
    if gh_asset and not expect:
        repo, tag = gh_asset
        expect = github_asset_digest(repo, tag, os.path.basename(urls[0].split("?", 1)[0]))

    cache = os.environ.get("HBT_DL_CACHE")
    if cache and os.path.isfile(os.path.join(cache, name)):
        shutil.copyfile(os.path.join(cache, name), dest)
        log(f"[cache] {name}")
        got = sha256_file(dest)
        if expect and got != expect:
            os.remove(dest)
            raise RuntimeError(f"SHA-256 mismatch for {name}: expected {expect}, got {got}")
        return _done(name, dest, got, expect)

    tmp = dest + ".part"
    last = None
    for url in urls:
        bad = 0
        for attempt in range(1, retries + 1):
            try:
                log(f"[get] {url}" + (f" (attempt {attempt})" if attempt > 1 else ""))
                with _request(url, timeout=timeout) as r, open(tmp, "wb") as f:
                    shutil.copyfileobj(r, f, 1 << 20)
                got = sha256_file(tmp)
                if not expect or got == expect:
                    os.replace(tmp, dest)
                    return _done(name, dest, got, expect)
                # poškozený přenos nebo jiný soubor: zkusit ještě jednou, pak další zrcadlo (2.16.0-dev.29, AUD-6.4b)
                last = RuntimeError(f"SHA-256 mismatch: expected {expect}, got {got}")
                warn(f"{name} from {url}: {last}")
                bad += 1
                if bad >= 2:
                    break
            except urllib.error.HTTPError as e:
                last = e
                if e.code in (403, 404, 410):
                    break   # tahle adresa soubor nemá – zkusit další zrcadlo
            except (urllib.error.URLError, TimeoutError, OSError) as e:
                last = e
            if attempt < retries:
                time.sleep(min(60, 5 * attempt * attempt))
    try:
        os.remove(tmp)
    except OSError:
        pass
    raise RuntimeError(f"download failed: {name} ({last})")


def _done(name: str, dest: str, got: str, expect: str) -> str:
    log(f"[ok] {name} {os.path.getsize(dest)} B sha256={got}" + (" (verified)" if expect else ""))
    return got


def main() -> int:
    ap = argparse.ArgumentParser(description="Download one file (retries, optional SHA-256 check).")
    ap.add_argument("url")
    ap.add_argument("dest")
    ap.add_argument("--mirror", action="append", default=[], help="next URL to try when the first one fails")
    ap.add_argument("--sha256", default="")
    ap.add_argument("--gh-asset", nargs=2, metavar=("OWNER/REPO", "TAG"))
    ap.add_argument("--pgp-key", default="", metavar="FINGERPRINT", help="the file must be exactly this PGP public key")
    a = ap.parse_args()
    try:
        download([a.url] + a.mirror, a.dest, a.sha256, tuple(a.gh_asset) if a.gh_asset else None)
        if a.pgp_key:
            check_pgp_key(a.dest, a.pgp_key)
    except Exception as e:
        print(f"::error::{e}" if os.environ.get("GITHUB_ACTIONS") == "true" else f"[x] {e}", file=sys.stderr, flush=True)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
