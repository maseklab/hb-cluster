#!/usr/bin/env python3
# ==============================================================================
# HB CLUSTER - VYDÁNÍ S NOVOU SADOU NÁSTROJŮ (scripts/tools_release.py)
# ==============================================================================
"""
Vydání X.Y.(Z+1), které mění jen sadu nástrojů (workflow .github/workflows/tools-release.yml, 2.15.0-dev.8).

  python3 scripts/tools_release.py plan [--dry-run] [--force]
      Rozhodne, jestli požádat o vydání: nejnovější zveřejněná sada „tools-…“ (vybraná stejně jako ji vybírá Manager
      na kanálu dev) proti sadě v toolset.json této větve. Žádost vznikne, když je sada novější, Manager této větve
      ji přijme (schema, názvy a otisky archivů), je zveřejněná aspoň 3 dny a vlastník ji dřív nezamítl
      (--force: hned a i po zamítnutí).
      Uklidí čekající žádosti (sada už je ve vydání / čeká starší sada a nabízí se novější), po 7 dnech čekání
      založí issue s připomínkou, po 29 dnech žádost zruší (GitHub by ji po 30 dnech nechal spadnout) – nová
      přijde při dalším běhu. --dry-run (větev dev): jen výpis, nic neruší, issue nezakládá ani nezavírá.
      Výstupy do $GITHUB_OUTPUT (release, test, set), přehled do $GITHUB_STEP_SUMMARY.

  python3 scripts/tools_release.py fetch --set TAG --platform linux|linux_arm64|windows --dest DIR
      Stáhne archiv platformy (ověří SHA-256) a vedle něj zapíše popis <platforma>.json – pro
      scripts/tools/test_toolset.py --fragment.

  python3 scripts/tools_release.py apply --set TAG [--date RRRR-MM-DD]
      Po schválení (větev main): znovu ověří, že vydání pořád dává smysl, a připraví změny – verze X.Y.(Z+1)
      (scripts/bump_version.py; první volná podle značek), toolset.json = tools.json sady (bajtově), odznaky release
      a tools (scripts/badges.py) a sekce v CHANGELOG.md. Commit, značku a push dělá workflow. Výstupy: proceed
      (true/false), version.

Stejné funkce používá scripts/release.py (při běžném vydání zapíše nejnovější sadu do toolset.json).
Jen standardní knihovna Pythonu. GitHub API s tokenem z GH_TOKEN / GITHUB_TOKEN (bez něj anonymně – stačí
na čtení veřejného repozitáře).
"""
import argparse
import datetime
import hashlib
import importlib.util
import json
import os
import re
import subprocess
import sys
import time
import types
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_REPO = "maseklab/hb-cluster"
# Adresy GitHubu; HBC_GITHUB_API / HBC_GITHUB_WEB přesměrují API a stahování příloh (jen testy s falešným GitHubem)
GITHUB_API = (os.environ.get("HBC_GITHUB_API") or "https://api.github.com").rstrip("/")
GITHUB_WEB = (os.environ.get("HBC_GITHUB_WEB") or "https://github.com").rstrip("/")
WORKFLOW_FILE = "tools-release.yml"
USER_AGENT = "hb-cluster-tools-release/1"

MIN_AGE_DAYS = 3            # sada musí být zveřejněná aspoň tak dlouho (uživatelé kanálu dev ji mezitím vyzkouší)
REMIND_AFTER_DAYS = 7       # žádost čeká na schválení – issue s připomínkou (GitHub pošle e-mail)
EXPIRE_AFTER_DAYS = 29      # žádost zrušit dřív, než ji GitHub po 30 dnech nechá spadnout
NEWEST_CANDIDATES = 5       # jako Manager: z nejnovějších 5 sad první, kterou přijme
REJECTED_LOOKBACK_DAYS = 365
ISSUE_LABEL = "tools-release"
ISSUE_TITLE_RE = re.compile(r"^Tool set (tools-\S+) is waiting for approval$")
RELEASE_JOB_RE = re.compile(r"^Release (tools-\S+)$")
# Značka v logu jobu Plan, když běh žádá o vydání. GitHub jméno jobu „Release ${{ needs.plan.outputs.set }}“
# v některých stavech ukazuje nevyhodnocené – pak se sada běhu čte odtud.
PLAN_JOB_NAME = "Plan"
REQUEST_MARK = "HBC-TOOLS-RELEASE-REQUEST"
REQUEST_MARK_RE = re.compile(REQUEST_MARK + r" set=(tools-[0-9A-Za-z._-]+)")
RELEASE_VER_RE = re.compile(r"^(\d+)\.(\d+)\.(\d+)$")
MAX_META_BYTES = 4 * 1024 * 1024
MAX_LOG_BYTES = 8 * 1024 * 1024
PRODUCT_NAMES = (("handbrake", "HandBrakeCLI"), ("ffmpeg", "FFmpeg"), ("mkvtoolnix", "MKVToolNix"), ("7zip", "7-Zip"))


# ------------------------------------------------------------------------------
# Pomocné funkce
# ------------------------------------------------------------------------------
def log(msg: str) -> None:
    print(msg, flush=True)


def notice(msg: str) -> None:
    print(("::notice::" if os.environ.get("GITHUB_ACTIONS") == "true" else "[i] ") + msg, flush=True)


def warn(msg: str) -> None:
    print(("::warning::" if os.environ.get("GITHUB_ACTIONS") == "true" else "[!] ") + msg, flush=True)


def write_outputs(values: dict) -> None:
    lines = [f"{k}={v}" for k, v in values.items()]
    p = os.environ.get("GITHUB_OUTPUT")
    if p:
        with open(p, "a", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
    print("\n".join(lines), flush=True)


def write_summary(md: str) -> None:
    p = os.environ.get("GITHUB_STEP_SUMMARY")
    if p:
        with open(p, "a", encoding="utf-8") as f:
            f.write(md + "\n")
    print(md, flush=True)


def parse_time(s) -> datetime.datetime:
    """ISO čas z GitHub API („2026-12-03T12:56:43Z“) -> datetime v UTC; None, když chybí / je neplatný."""
    try:
        return datetime.datetime.strptime(str(s), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=datetime.timezone.utc)
    except (TypeError, ValueError):
        return None


def utc_now() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0)


def age_text(delta: datetime.timedelta) -> str:
    h = max(0, int(delta.total_seconds() // 3600))
    return f"{h // 24} d {h % 24} h" if h >= 24 else f"{h} h"


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def load_toolsets(root=ROOT):
    """toolsets.py dané větve – sadu tak posoudí stejný kód jako Manager z této větve (schema, archivy, otisky).
    Modul na začátku importuje requests (potřebuje ho jen pro stahování); když chybí, dostane prázdnou náhradu."""
    stub = None
    if "requests" not in sys.modules and importlib.util.find_spec("requests") is None:
        stub = types.ModuleType("requests")

        class RequestException(Exception):
            pass

        stub.RequestException = RequestException
        sys.modules["requests"] = stub
    try:
        spec = importlib.util.spec_from_file_location("hbc_branch_toolsets", str(Path(root) / "toolsets.py"))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    finally:
        if stub is not None and sys.modules.get("requests") is stub:
            del sys.modules["requests"]
    return mod


def asset_url(repo: str, tag: str, name: str) -> str:
    return f"{GITHUB_WEB}/{repo}/releases/download/{tag}/{name}"


def release_page(repo: str, tag: str) -> str:
    return f"https://github.com/{repo}/releases/tag/{tag}"


class GitHub:
    """Tenký klient GitHub REST API (urllib). Stahování příloh vydání bez tokenu (repozitář je veřejný)."""

    def __init__(self, repo: str, token: str = ""):
        self.repo = repo
        self.token = token

    def _call(self, method: str, path: str, body=None):
        url = path if path.startswith(("https://", "http://")) else GITHUB_API + "/" + path.lstrip("/")
        data = json.dumps(body).encode("utf-8") if body is not None else None
        last = None
        for attempt in range(1, 4):
            req = urllib.request.Request(url, data=data, method=method, headers={
                "User-Agent": USER_AGENT, "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"})
            if data is not None:
                req.add_header("Content-Type", "application/json")
            if self.token:
                req.add_unredirected_header("Authorization", "Bearer " + self.token)
            try:
                with urllib.request.urlopen(req, timeout=30) as r:
                    raw = r.read()
                    return json.loads(raw.decode("utf-8")) if raw.strip() else None
            except urllib.error.HTTPError as e:
                if e.code < 500 or method != "GET":
                    raise
                last = e
            except (urllib.error.URLError, TimeoutError, OSError) as e:
                if method != "GET":
                    raise
                last = e
            time.sleep(5 * attempt)
        raise RuntimeError(f"GitHub API {method} {path}: {last}")

    def get(self, path: str):
        return self._call("GET", path)

    def post(self, path: str, body=None):
        return self._call("POST", path, body if body is not None else {})

    def patch(self, path: str, body: dict):
        return self._call("PATCH", path, body)

    def job_log(self, job_id, limit: int = MAX_LOG_BYTES) -> str:
        """Log jobu jako text (nejvýš limit bajtů). API přesměruje na úložiště logů; token jde jen na API
        (add_unredirected_header), ne na adresu, kam GitHub přesměruje."""
        url = f"{GITHUB_API}/repos/{self.repo}/actions/jobs/{job_id}/logs"
        last = None
        for attempt in range(1, 4):
            req = urllib.request.Request(url, headers={
                "User-Agent": USER_AGENT, "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"})
            if self.token:
                req.add_unredirected_header("Authorization", "Bearer " + self.token)
            try:
                with urllib.request.urlopen(req, timeout=60) as r:
                    return r.read(limit).decode("utf-8", "replace")
            except urllib.error.HTTPError as e:
                if e.code < 500:
                    raise
                last = e
            except (urllib.error.URLError, TimeoutError, OSError) as e:
                last = e
            time.sleep(5 * attempt)
        raise RuntimeError(f"log of job {job_id}: {last}")

    def download(self, url: str, dest=None, limit: int = MAX_META_BYTES):
        """Příloha vydání: bajty (dest=None), nebo zápis do souboru dest. Nejvýš limit bajtů, 3 pokusy."""
        last = None
        for attempt in range(1, 4):
            try:
                req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
                with urllib.request.urlopen(req, timeout=120) as r:
                    if dest is None:
                        data = r.read(limit + 1)
                        if len(data) > limit:
                            raise RuntimeError(f"{url}: larger than {limit} bytes")
                        return data
                    n = 0
                    with open(str(dest) + ".part", "wb") as f:
                        for chunk in iter(lambda: r.read(1 << 20), b""):
                            n += len(chunk)
                            if n > limit:
                                raise RuntimeError(f"{url}: larger than {limit} bytes")
                            f.write(chunk)
                    os.replace(str(dest) + ".part", str(dest))
                    return None
            except urllib.error.HTTPError as e:
                if e.code < 500:
                    raise
                last = e
            except (urllib.error.URLError, TimeoutError, OSError) as e:
                last = e
            time.sleep(5 * attempt)
        raise RuntimeError(f"download {url}: {last}")


# ------------------------------------------------------------------------------
# Sady nástrojů
# ------------------------------------------------------------------------------
def branch_set(root=ROOT) -> tuple:
    """(název sady, tools.json) z toolset.json větve; ("", {}) když soubor není nebo je neplatný."""
    try:
        meta = json.loads((Path(root) / "toolset.json").read_bytes().decode("utf-8-sig"))
    except (OSError, ValueError):
        return "", {}
    return (str(meta.get("set") or ""), meta) if isinstance(meta, dict) else ("", {})


def published_sets(gh: GitHub, ts) -> list:
    """Zveřejněné sady (ne koncepty) s tools.json, od nejnovější podle názvu – stejně jako Manager."""
    rels = gh.get(f"repos/{gh.repo}/releases?per_page=100") or []
    out = []
    for rel in rels:
        if not isinstance(rel, dict) or rel.get("draft"):
            continue
        tag = str(rel.get("tag_name") or "")
        key = ts.set_key(tag)
        if not key:
            continue
        names = {str(a.get("name")) for a in (rel.get("assets") or []) if isinstance(a, dict) and a.get("name")}
        if "tools.json" not in names:
            continue
        out.append({"tag": tag, "key": key, "assets": names,
                    "published_at": parse_time(rel.get("published_at")) or parse_time(rel.get("created_at"))})
    out.sort(key=lambda r: r["key"], reverse=True)
    return out


def load_set(gh: GitHub, ts, rel: dict) -> tuple:
    """(tools.json bajty, tools.json, chyby) jedné sady – kontroly jako Manager (validate_set_meta + archivy ve vydání)."""
    try:
        raw = gh.download(asset_url(gh.repo, rel["tag"], "tools.json"), limit=MAX_META_BYTES)
        meta = json.loads(raw.decode("utf-8-sig"))
    except (ValueError, RuntimeError, urllib.error.URLError, OSError) as e:
        return b"", {}, [f"tools.json: {str(e)[:160]}"]
    errs = ts.validate_set_meta(meta, rel["tag"])
    if not errs:
        missing = [pm["archive"]["name"] for p, pm in meta["platforms"].items()
                   if p in ts.PLATFORMS and pm["archive"]["name"] not in rel["assets"]]
        if missing:
            errs = ["archives missing in the release: " + ", ".join(missing)]
    return raw, meta, errs


def newest_set(gh: GitHub, ts) -> tuple:
    """(sada, přeskočené): nejnovější sada, kterou Manager této větve přijme. sada = dict z published_sets
    doplněný o raw (bajty tools.json) a meta; None, když žádná není. přeskočené = [(název, důvod)]."""
    skipped = []
    for rel in published_sets(gh, ts)[:NEWEST_CANDIDATES]:
        raw, meta, errs = load_set(gh, ts, rel)
        if errs:
            skipped.append((rel["tag"], "; ".join(errs[:3])))
            continue
        return dict(rel, raw=raw, meta=meta), skipped
    return None, skipped


def find_set(gh: GitHub, ts, tag: str) -> tuple:
    """(sada, chyba) pro konkrétní název – po schválení se vydává přesně schválená sada."""
    for rel in published_sets(gh, ts):
        if rel["tag"] == tag:
            raw, meta, errs = load_set(gh, ts, rel)
            if errs:
                return None, "; ".join(errs[:3])
            return dict(rel, raw=raw, meta=meta), ""
    return None, f"{tag} is not a published tool set (deleted, a draft or without tools.json)"


def versions_line(meta: dict) -> str:
    v = meta.get("versions") or {}
    return ", ".join(f"{name} {v.get(k) or '?'}" for k, name in PRODUCT_NAMES)


# ------------------------------------------------------------------------------
# Žádosti o schválení (běhy tohoto workflow čekající na prostředí „release“)
# ------------------------------------------------------------------------------
def release_set_of_run(gh: GitHub, run_id) -> str:
    """Sada, o kterou běh žádal ("" = nezjištěno): podle jména jobu „Release tools-…“, a když ho GitHub neukazuje
    vyhodnocené, podle značky REQUEST_MARK v logu jobu Plan. Volá se jen pro běhy, které na schválení čekají
    nebo ho dostaly zamítnuté – ty o vydání žádaly."""
    jobs = [j for j in (gh.get(f"repos/{gh.repo}/actions/runs/{run_id}/jobs?per_page=50") or {}).get("jobs") or []
            if isinstance(j, dict)]
    for j in jobs:
        m = RELEASE_JOB_RE.match(str(j.get("name") or ""))
        if m:
            return m.group(1)
    plan = next((j for j in jobs if str(j.get("name") or "") == PLAN_JOB_NAME and j.get("id")), None)
    if plan is None:
        return ""
    try:
        text = gh.job_log(plan["id"])
    except (urllib.error.HTTPError, RuntimeError) as e:
        warn(f"run {run_id}: the log of job {PLAN_JOB_NAME} could not be read ({getattr(e, 'code', e)})")
        return ""
    m = REQUEST_MARK_RE.search(text)
    return m.group(1) if m else ""


def workflow_runs(gh: GitHub, status: str) -> list:
    """Běhy tohoto workflow v daném stavu (nejnovějších 50). Workflow, který GitHub ještě nezná (nikdy neběžel), = žádné."""
    try:
        res = gh.get(f"repos/{gh.repo}/actions/workflows/{WORKFLOW_FILE}/runs?status={status}&per_page=50") or {}
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return []
        raise
    return [r for r in (res.get("workflow_runs") or []) if isinstance(r, dict)]


ACTIVE_RUN_STATUSES = ("queued", "in_progress", "requested", "pending")


def active_runs(gh: GitHub, branch: str, own_id=None) -> list:
    """Jiné rozběhnuté běhy tohoto workflow na téže větvi (bez čekajících na schválení): [{id, url}].
    2.16.0-dev.16 (AUD-6.4c): běh, který o vydání požádá, je při testu sady ještě „in_progress“, ne „waiting“ –
    druhý běh spuštěný mezitím ho jako žádost nevidí a požádal by podruhé."""
    out, seen = [], set()
    for st in ACTIVE_RUN_STATUSES:
        for r in workflow_runs(gh, st):
            rid = r.get("id")
            if rid in seen or (own_id and str(rid) == str(own_id)):
                continue
            if branch and r.get("head_branch") and r.get("head_branch") != branch:
                continue
            seen.add(rid)
            out.append({"id": rid, "url": r.get("html_url") or ""})
    return out


def waiting_requests(gh: GitHub) -> list:
    """Běhy, které čekají na schválení: [{id, set, since, url}]."""
    runs = workflow_runs(gh, "waiting")
    out = []
    for r in runs:
        out.append({"id": r.get("id"), "set": release_set_of_run(gh, r.get("id")),
                    "since": parse_time(r.get("created_at")), "url": r.get("html_url") or ""})
    return out


def rejected_sets(gh: GitHub, now: datetime.datetime) -> dict:
    """Sady, jejichž vydání vlastník zamítl (běh skončil chybou a v jeho schváleních je „rejected“)."""
    runs = workflow_runs(gh, "failure")
    out = {}
    for r in runs:
        t = parse_time(r.get("created_at"))
        if t and (now - t).days > REJECTED_LOOKBACK_DAYS:
            continue
        reviews = gh.get(f"repos/{gh.repo}/actions/runs/{r.get('id')}/approvals") or []
        rej = [a for a in reviews if isinstance(a, dict) and a.get("state") == "rejected"]
        if not rej:
            continue
        s = release_set_of_run(gh, r.get("id"))
        if s and s not in out:
            out[s] = {"url": r.get("html_url") or "", "at": t, "by": str((rej[0].get("user") or {}).get("login") or ""),
                      "comment": str(rej[0].get("comment") or "")}
    return out


def decide(now, current: str, newest, waiting: list, rejected: dict, force: bool, set_key, active=None) -> dict:
    """Rozhodnutí bez vedlejších účinků.
    current: sada v toolset.json větve ("" = žádná); newest: {"tag", "key", "published_at"} nebo None;
    waiting: [{"id", "set", "since", "url"}]; rejected: {sada: info}; set_key: řadicí klíč názvu sady;
    active: jiné rozběhnuté běhy tohoto workflow na téže větvi [{"id", "url"}] (2.16.0-dev.16).
    Vrací {release, set, reason, cancel: [(žádost, důvod)], remind: žádost|None, expired: žádost|None, keep: [žádosti]}."""
    d = {"release": False, "set": "", "reason": "", "cancel": [], "remind": None, "expired": None, "keep": [], "aged": []}
    ck = set_key(current) if current else None
    nk = newest["key"] if newest else None
    eligible, why = False, ""
    if not newest:
        why = "no published tool set that this branch's Manager accepts"
    elif current == newest["tag"]:
        why = f"{current} is already in this branch's toolset.json"
    elif ck and nk <= ck:
        why = f"this branch already has a newer tool set ({current})"
    elif newest["tag"] in rejected and not force:
        why = f"{newest['tag']} was rejected - it is not offered again (a newer set will be; 'force' offers it anyway)"
    else:
        age = now - newest["published_at"] if newest.get("published_at") else datetime.timedelta(days=MIN_AGE_DAYS)
        if age < datetime.timedelta(days=MIN_AGE_DAYS) and not force:
            ready = newest["published_at"] + datetime.timedelta(days=MIN_AGE_DAYS)
            why = (f"{newest['tag']} was published {age_text(age)} ago - it is offered {MIN_AGE_DAYS} days after "
                   f"publishing ({ready:%Y-%m-%d %H:%M} UTC)")
        else:
            eligible = True

    pending_same = None
    for w in waiting:
        wk = set_key(w["set"]) if w.get("set") else None
        if not wk:
            d["keep"].append(w)   # cizí / neznámý běh – nesahat
            continue
        if ck and wk <= ck:
            d["cancel"].append((w, f"{w['set']} is already in a release"))
            continue
        if newest and w["set"] == newest["tag"]:
            waited = now - w["since"] if w.get("since") else datetime.timedelta(0)
            if waited >= datetime.timedelta(days=EXPIRE_AFTER_DAYS):
                d["cancel"].append((w, f"the request waited {EXPIRE_AFTER_DAYS} days - a new request follows with the next run"))
                d["expired"] = w
                continue
            pending_same = w
            if waited >= datetime.timedelta(days=REMIND_AFTER_DAYS):
                d["remind"] = w
            d["keep"].append(w)
            continue
        if eligible and wk < nk:
            d["cancel"].append((w, f"superseded by {newest['tag']}"))
            continue
        # 2.16.0-dev.16 (AUD-6.4c): i starší žádost, kterou novější sada (zatím) nenahradila, se po 29 dnech zruší –
        # GitHub by ji po 30 dnech čekání nechal spadnout jako chybu workflow
        waited = now - w["since"] if w.get("since") else datetime.timedelta(0)
        if waited >= datetime.timedelta(days=EXPIRE_AFTER_DAYS):
            d["cancel"].append((w, f"the request waited {EXPIRE_AFTER_DAYS} days"))
            d["aged"].append(w)
            continue
        d["keep"].append(w)

    if eligible and active:
        eligible, why = False, (f"another run of this workflow is in progress ({active[0]['url'] or active[0]['id']}) - "
                                f"it decides about {newest['tag']}; this run requests nothing")
    if eligible and pending_same:
        eligible, why = False, f"{newest['tag']} already waits for approval: {pending_same['url']}"
    elif eligible and d["expired"]:
        eligible, why = False, f"the request for {newest['tag']} expired - a new one follows with the next run"
    d["release"] = eligible
    d["set"] = newest["tag"] if eligible else ""
    d["reason"] = (f"offer {newest['tag']} (tools-only release)" if eligible else why)
    return d


def release_env_protected(gh: GitHub) -> tuple:
    """(True, popis) když prostředí „release“ existuje a vyžaduje schválení. Bez něj by GitHub prostředí při prvním
    použití založil bez ochrany a vydání by proběhlo bez schválení – proto se v tom případě o vydání nežádá."""
    try:
        env = gh.get(f"repos/{gh.repo}/environments/release") or {}
    except urllib.error.HTTPError as e:
        return False, ("environment 'release' does not exist" if e.code == 404 else f"environment 'release': HTTP {e.code}")
    revs = [r for r in (env.get("protection_rules") or [])
            if isinstance(r, dict) and r.get("type") == "required_reviewers" and r.get("reviewers")]
    if not revs:
        return False, "environment 'release' has no required reviewers"
    names = sorted({str((x.get("reviewer") or {}).get("login") or (x.get("reviewer") or {}).get("name") or "?")
                    for r in revs for x in r.get("reviewers") or [] if isinstance(x, dict)})
    return True, "approval by " + ", ".join(names)


# ------------------------------------------------------------------------------
# Připomínka (issue)
# ------------------------------------------------------------------------------
def open_reminders(gh: GitHub) -> list:
    """Otevřená issue s připomínkou: [(číslo, sada)]."""
    items = gh.get(f"repos/{gh.repo}/issues?labels={ISSUE_LABEL}&state=open&per_page=30") or []
    out = []
    for it in items:
        if isinstance(it, dict) and "pull_request" not in it:
            m = ISSUE_TITLE_RE.match(str(it.get("title") or ""))
            out.append((it.get("number"), m.group(1) if m else ""))
    return out


def create_reminder(gh: GitHub, owner: str, w: dict, meta_line: str) -> None:
    try:
        gh.post(f"repos/{gh.repo}/labels", {"name": ISSUE_LABEL, "color": "FBCA04",
                                             "description": "Tools-only release waits for approval"})
    except urllib.error.HTTPError as e:
        if e.code != 422:   # 422 = štítek už existuje
            raise
    since = f"{w['since']:%Y-%m-%d}" if w.get("since") else "?"
    body = (f"@{owner} The tools-only release with tool set `{w['set']}` ({meta_line}) has been waiting for your "
            f"approval since {since}.\n\n"
            f"Approve or reject it in the run: {w['url']} (*Review deployments*) - this also works in the GitHub Mobile "
            f"app. If nobody approves it, the request is cancelled after {EXPIRE_AFTER_DAYS} days and a new one follows "
            f"the next day. A rejected tool set is not offered again; a newer one will be.")
    gh.post(f"repos/{gh.repo}/issues", {"title": f"Tool set {w['set']} is waiting for approval", "body": body,
                                        "labels": [ISSUE_LABEL]})


def close_issue(gh: GitHub, number, comment: str) -> None:
    gh.post(f"repos/{gh.repo}/issues/{number}/comments", {"body": comment})
    gh.patch(f"repos/{gh.repo}/issues/{number}", {"state": "closed", "state_reason": "completed"})


# ------------------------------------------------------------------------------
# plan
# ------------------------------------------------------------------------------
def cmd_plan(a, gh: GitHub = None, now: datetime.datetime = None, root=ROOT) -> int:
    gh = gh or GitHub(a.repo, os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN") or "")
    now = now or utc_now()
    ts = load_toolsets(root)
    current, cur_meta = branch_set(root)
    newest, skipped = newest_set(gh, ts)
    waiting = waiting_requests(gh)
    rejected = rejected_sets(gh, now)
    active = active_runs(gh, os.environ.get("GITHUB_REF_NAME") or "", os.environ.get("GITHUB_RUN_ID") or None)
    d = decide(now, current, newest, waiting, rejected, a.force, ts.set_key, active)
    protected, env_text = release_env_protected(gh)
    env_error = ""
    if d["release"] and not protected:
        env_error = (f"{env_text} - no release is requested. Create it in Settings → Environments: "
                     f"Required reviewers = the owner, Deployment branches = main.")
        d.update(release=False, set="", reason=env_error)

    acted = []
    if not a.dry_run:
        for w, why in d["cancel"]:
            try:
                gh.post(f"repos/{gh.repo}/actions/runs/{w['id']}/cancel")
                acted.append(f"cancelled the request for {w['set']} ({why}): {w['url']}")
            except urllib.error.HTTPError as e:
                warn(f"could not cancel run {w['id']}: HTTP {e.code}")
        reminders = open_reminders(gh)
        if d["remind"] and not any(s == d["remind"]["set"] for _, s in reminders):
            create_reminder(gh, a.owner, d["remind"], versions_line(newest["meta"]) if newest else "")
            acted.append(f"opened a reminder issue for {d['remind']['set']}")
        if d["expired"]:
            for num, s in reminders:
                if s == d["expired"]["set"]:
                    gh.post(f"repos/{gh.repo}/issues/{num}/comments", {"body": (
                        f"@{a.owner} The request for `{s}` was cancelled after {EXPIRE_AFTER_DAYS} days without approval. "
                        f"A new request follows with the next run.")})
        waiting_sets = {w["set"] for w in d["keep"]} | ({d["expired"]["set"]} if d["expired"] else set()) | \
                       ({d["set"]} if d["release"] else set())
        ck = ts.set_key(current) if current else None
        aged = {w["set"] for w in d.get("aged") or []}
        for num, s in reminders:
            if s and s not in waiting_sets:
                released = bool(ck and ts.set_key(s) and ts.set_key(s) <= ck)
                why = ("it is in a release" if released else
                       f"it was cancelled after {EXPIRE_AFTER_DAYS} days without approval" if s in aged else
                       "a newer tool set is offered instead")
                close_issue(gh, num, f"No request for `{s}` waits for approval any more ({why}) - closing.")
                acted.append(f"closed reminder issue #{num}")
    else:
        acted = [f"(dry run) would cancel the request for {w['set']}: {why}" for w, why in d["cancel"]]
        if d["remind"]:
            acted.append(f"(dry run) would open a reminder issue for {d['remind']['set']}")

    # Nanečisto (dev) se vyzkouší i stažení a test nejnovější sady, aby se ověřilo, že ta část workflow funguje
    test = d["release"] or (a.dry_run and newest is not None)
    test_set = d["set"] or (newest["tag"] if (a.dry_run and newest) else "")

    md = [f"### Tools release{' (dry run - nothing is released or changed)' if a.dry_run else ''}", "",
          f"- This branch's tool set (toolset.json): **{current or 'none'}**" + (f" - {versions_line(cur_meta)}" if cur_meta else ""),
          f"- Newest published tool set: **{newest['tag'] if newest else 'none'}**" +
          (f" - {versions_line(newest['meta'])}, published {newest['published_at']:%Y-%m-%d %H:%M} UTC" if newest and newest.get('published_at') else "")]
    for tag, why in skipped:
        md.append(f"- Skipped {tag}: {why}")
    for w in waiting:
        md.append(f"- Waiting for approval: {w['set'] or '?'} since {w['since']:%Y-%m-%d} - {w['url']}" if w.get("since") else
                  f"- Waiting for approval: {w['set'] or '?'} - {w['url']}")
    for s, info in rejected.items():
        md.append(f"- Rejected earlier: {s}" + (f" by {info['by']}" if info.get("by") else "") +
                  (f" ({info['comment']})" if info.get("comment") else ""))
    md.append(f"- Environment 'release': {env_text}")
    md += ["", f"**{'Release requested' if d['release'] and not a.dry_run else 'Decision'}:** {d['reason']}"]
    md += [f"- {x}" for x in acted]
    write_summary("\n".join(md) + "\n")
    for tag, why in skipped:
        warn(f"tool set {tag} skipped: {why}")
    if d["release"] and not a.dry_run:
        print(f"{REQUEST_MARK} set={d['set']}", flush=True)     # pro release_set_of_run (log jobu Plan)
    write_outputs({"release": "true" if (d["release"] and not a.dry_run) else "false",
                   "test": "true" if test else "false", "set": test_set})
    if env_error and not a.dry_run:
        print(("::error::" if os.environ.get("GITHUB_ACTIONS") == "true" else "[x] ") + env_error, flush=True)
        return 1
    return 0


# ------------------------------------------------------------------------------
# fetch
# ------------------------------------------------------------------------------
def cmd_fetch(a, gh: GitHub = None, root=ROOT) -> int:
    gh = gh or GitHub(a.repo, os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN") or "")
    ts = load_toolsets(root)
    rel, err = find_set(gh, ts, a.set)
    if not rel:
        raise SystemExit(f"[x] {err}")
    pm = (rel["meta"].get("platforms") or {}).get(a.platform)
    if not pm:
        raise SystemExit(f"[x] {a.set} has no {a.platform} archive")
    dest = Path(a.dest)
    dest.mkdir(parents=True, exist_ok=True)
    arc = pm["archive"]
    target = dest / arc["name"]
    log(f"downloading {arc['name']} ({arc['size'] / 1048576:.0f} MB)")
    gh.download(asset_url(gh.repo, a.set, arc["name"]), target, limit=ts.MAX_ARCHIVE_BYTES)
    got = sha256_file(target)
    if got != arc["sha256"]:
        raise SystemExit(f"[x] {arc['name']}: SHA-256 {got} != {arc['sha256']}")
    (dest / f"{a.platform}.json").write_text(json.dumps(pm, indent=2) + "\n", encoding="utf-8")
    log(f"{target} OK (SHA-256 {got[:16]}…), description {a.platform}.json")
    return 0


# ------------------------------------------------------------------------------
# apply (po schválení, větev main)
# ------------------------------------------------------------------------------
def next_free_patch(ver: str, tags) -> str:
    """X.Y.Z -> X.Y.(Z+1); obsazené číslo (existující značka vX.Y.N) se přeskočí."""
    m = RELEASE_VER_RE.match(ver)
    if not m:
        raise ValueError(f"'{ver}' is not a release version X.Y.Z")
    taken = set(tags)
    x, y, z = int(m.group(1)), int(m.group(2)), int(m.group(3)) + 1
    while f"v{x}.{y}.{z}" in taken:
        z += 1
    return f"{x}.{y}.{z}"


def changelog_section(ver: str, date_s: str, repo: str, tag: str, new_v: dict, old_v: dict) -> str:
    """Sekce CHANGELOG (anglicky) pro vydání jen s novou sadou nástrojů."""
    link = f"[`{tag}`]({release_page(repo, tag)})"
    changed = [f"{name} {old_v.get(k)} → {new_v.get(k)}" for k, name in PRODUCT_NAMES
               if old_v.get(k) and new_v.get(k) and old_v.get(k) != new_v.get(k)]
    same = [f"{name} {new_v.get(k)}" for k, name in PRODUCT_NAMES if not (old_v.get(k) and old_v.get(k) != new_v.get(k))]
    if changed:
        txt = f"**Tools:** {', '.join(changed)} (tool set {link})"
        if same:
            txt += "; " + (", ".join(same[:-1]) + " and " + same[-1] if len(same) > 1 else same[0]) + \
                   (" are" if len(same) > 1 else " is") + " unchanged"
    else:
        txt = (f"**Tools rebuilt with the same versions** (tool set {link}): " +
               ", ".join(f"{name} {new_v.get(k) or '?'}" for k, name in PRODUCT_NAMES))
    txt += (". This release changes nothing else: the Manager switches to these tools when it updates and the workers "
            "get them from the Manager.")
    return f"## [{ver}] - {date_s}\n### Changed\n- {txt}\n"


def insert_changelog_section(text: str, section: str) -> str:
    """Nová sekce nad první „## [“ (nejnovější vydání); text s LF."""
    m = re.search(r"^## \[", text, re.M)
    if not m:
        raise ValueError("CHANGELOG.md has no '## [' section")
    return text[:m.start()] + section + "\n" + text[m.start():]


def git_tags(root=ROOT) -> list:
    r = subprocess.run(["git", "tag", "-l", "v*"], cwd=str(root), capture_output=True, text=True, check=True)
    return [t.strip() for t in r.stdout.splitlines() if t.strip()]


def cmd_apply(a, gh: GitHub = None, root=ROOT, today: datetime.date = None) -> int:
    gh = gh or GitHub(a.repo, os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN") or "")
    root = Path(root)
    ts = load_toolsets(root)
    current, cur_meta = branch_set(root)
    rel, err = find_set(gh, ts, a.set)
    if not rel:
        raise SystemExit(f"[x] approved tool set {a.set}: {err}")
    ck, nk = ts.set_key(current) if current else None, rel["key"]
    if ck and nk <= ck:
        notice(f"{current} is already on this branch (a release contains {a.set} or a newer set) - nothing to release")
        write_outputs({"proceed": "false", "version": ""})
        return 0
    ver = (root / "VERSION").read_text(encoding="utf-8").strip()
    try:
        new_ver = next_free_patch(ver, git_tags(root))
    except ValueError:
        raise SystemExit(f"[x] VERSION is '{ver}' - this branch is not a release (main has X.Y.Z)")
    date_s = a.date or (today or datetime.datetime.now(datetime.timezone.utc).date()).isoformat()
    log(f"release {new_ver}: {current or 'no tool set'} -> {a.set} ({versions_line(rel['meta'])})")

    # Pořadí jako release.py: verze, sada, odznaky. bump_version po zápisu kontroluje odznaky – s novou sadou
    # a starým odznakem tools by selhal.
    r = subprocess.run([sys.executable, str(root / "scripts" / "bump_version.py"), new_ver], cwd=str(root))
    if r.returncode != 0:
        raise SystemExit("[x] scripts/bump_version.py failed")
    (root / "toolset.json").write_bytes(rel["raw"])
    spec = importlib.util.spec_from_file_location("hbc_branch_badges", str(root / "scripts" / "badges.py"))
    badges = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(badges)
    for c in badges.write_all(new_ver):
        log(f"  [✓] {c}")
    cl = root / "CHANGELOG.md"
    raw = cl.read_bytes().decode("utf-8")
    crlf = "\r\n" in raw
    sec = changelog_section(new_ver, date_s, gh.repo, a.set, rel["meta"].get("versions") or {},
                            (cur_meta or {}).get("versions") or {})
    new = insert_changelog_section(raw.replace("\r\n", "\n"), sec)
    cl.write_bytes((new.replace("\n", "\r\n") if crlf else new).encode("utf-8"))
    r = subprocess.run([sys.executable, str(root / "scripts" / "bump_version.py"), "--check"], cwd=str(root))
    if r.returncode != 0:
        raise SystemExit("[x] scripts/bump_version.py --check failed after the changes")
    write_summary(f"### Release {new_ver}\n\n{sec}")
    write_outputs({"proceed": "true", "version": new_ver})
    return 0


# ------------------------------------------------------------------------------
def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Tools-only releases of HB Cluster (see the module docstring).")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY") or DEFAULT_REPO)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("plan", parents=[common])
    p.add_argument("--owner", default=os.environ.get("GITHUB_REPOSITORY_OWNER") or DEFAULT_REPO.split("/")[0])
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--force", action="store_true")
    f = sub.add_parser("fetch", parents=[common])
    f.add_argument("--set", required=True)
    f.add_argument("--platform", required=True, choices=("linux", "linux_arm64", "windows"))
    f.add_argument("--dest", required=True)
    x = sub.add_parser("apply", parents=[common])
    x.add_argument("--set", required=True)
    x.add_argument("--date", default="")
    a = ap.parse_args(argv)
    if a.cmd == "apply" and a.date:
        datetime.date.fromisoformat(a.date)
    return {"plan": cmd_plan, "fetch": cmd_fetch, "apply": cmd_apply}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
