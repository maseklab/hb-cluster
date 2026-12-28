#!/usr/bin/env python3
# ==============================================================================
# HB CLUSTER - VYDÁNÍ VERZE (scripts/release.py)
# ==============================================================================
"""
Připraví vydání LOKÁLNĚ. Nikdy nic nepushuje a nic nemaže na GitHubu – na konci vypíše
příkazy `git push`, které spustí autor. Bez --apply jen vypíše, co by udělal (nic nemění,
z GitHubu jen čte).

Vydání (větev dev -> main, na main jeden squash commit na verzi):
    python scripts/release.py 2.12.1 --date 2026-12-20 --apply

Kroky:
  1. kontrola: aktuální větev dev, žádné necommitnuté změny, lokální main existuje
  2. stav GitHubu: git fetch origin --tags a posun lokální main na origin/main (jen dopředu – když má lokální main
     commity, které na GitHubu nejsou, vydání se zastaví). Na main mohou být automatická vydání jen s novou sadou
     nástrojů (workflow Tools release, X.Y.Z+1) – obsazenou verzi skript odmítne a navrhne další volnou.
  3. scripts/bump_version.py <verze>, sada nástrojů (bod 5), pak odznaky docs/badges (release.svg = verze,
     tools.svg = verze HandBrake a FFmpeg ze sady; scripts/badges.py) a datum DEBIAN_REFRESH v obou Dockerfile
     (= datum vydání: obrazy vydání dostanou poslední opravy balíčků Debianu, dev verze mezi vydáními ne)
  4. CHANGELOG.md: "## [<verze>] - Unreleased" -> "## [<verze>] - <datum>" (sekce verze musí existovat);
     sekce automatických vydání z main, které v dev chybí, se převezmou (pod vydávanou verzi)
  5. toolset.json = nejnovější zveřejněná sada nástrojů (tools.json z GitHubu, kontroly jako Manager);
     --toolset keep = ponechat, --toolset tools-RRRR.MM.DD = konkrétní sada, --toolset-file = tools.json ze souboru
  6. commit na dev "Release v<verze>"; má-li main commity, které dev ještě nezná (automatická vydání),
     dev <- "merge -s ours main" (obsah dev se nemění – vše potřebné už převzal v krocích 3–5)
  7. main <- squash dev ("HB Cluster v<verze>"), tag v<verze>,
     dev <- "merge -s ours main" (zaznamená vydání, obsah dev se nemění; další squash vezme jen nové změny)
  8. výpis příkazů git push pro autora
"""
import argparse
import datetime
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SEMVER_RE = re.compile(r"^\d+\.\d+\.\d+$")
SECTION_RE = re.compile(r"^## \[(\d+)\.(\d+)\.(\d+)\][^\n]*$", re.M)
MIN_TOOLSET_AGE_DAYS = 3

sys.path.insert(0, str(ROOT / "scripts"))
import tools_release  # noqa: E402


def git(*args, capture=True, check=True) -> str:
    # autocrlf=input: do historie jdou vždy LF (stejně jako dosud), CRLF v pracovní složce Windows nevadí
    res = subprocess.run(["git", "-c", "core.autocrlf=input", "-c", "core.safecrlf=false", *args], cwd=ROOT, capture_output=capture, text=True, encoding="utf-8")
    if check and res.returncode != 0:
        msg = ((res.stderr or "") + (res.stdout or "")).strip() if capture else ""
        raise SystemExit(f"[x] git {' '.join(args)} selhal: {msg}")
    return (res.stdout or "").strip() if capture else ""


def git_ok(*args) -> bool:
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True).returncode == 0


def step(apply: bool, text: str, fn=None):
    print(("[>] " if apply else "[plan] ") + text)
    if apply and fn:
        return fn()
    return None


def _read_text(p: Path) -> tuple:
    raw = p.read_bytes().decode("utf-8")
    return raw.replace("\r\n", "\n"), "\r\n" in raw


def _write_text(p: Path, text_lf: str, crlf: bool) -> None:
    p.write_bytes((text_lf.replace("\n", "\r\n") if crlf else text_lf).encode("utf-8"))


# ------------------------------------------------------------------------------
# 2. stav GitHubu, obsazené verze
# ------------------------------------------------------------------------------
def remote_tags() -> set:
    out = git("ls-remote", "--tags", "origin")
    return {ln.split("refs/tags/", 1)[1].replace("^{}", "") for ln in out.splitlines() if "refs/tags/" in ln}


def suggest_free(ver: str, tags: set) -> str:
    """Další volná verze se stejným X.Y (obsazené číslo = existující značka)."""
    x, y, _ = (int(p) for p in ver.split("."))
    zs = [int(m.group(1)) for t in tags for m in [re.match(rf"^v{x}\.{y}\.(\d+)$", t)] if m]
    return f"{x}.{y}.{max(zs) + 1 if zs else 0}"


def sync_main(apply: bool) -> None:
    """Lokální main = origin/main (jen posun dopředu). Bez --apply jen porovná (git ls-remote, nic nestahuje)."""
    if not apply:
        remote = git("ls-remote", "origin", "refs/heads/main").split()
        r_sha = remote[0] if remote else ""
        l_sha = git("rev-parse", "main")
        if not r_sha:
            print("[!] Na GitHubu není větev main.")
        elif r_sha == l_sha:
            print("[=] Lokální main odpovídá GitHubu.")
        elif git_ok("cat-file", "-e", r_sha + "^{commit}") and git_ok("merge-base", "--is-ancestor", "main", r_sha):
            print(f"[plan] main se posune na stav GitHubu ({r_sha[:9]}).")
        else:
            print(f"[plan] git fetch origin --tags; main na GitHubu je {r_sha[:9]} (lokálně {l_sha[:9]}) – "
                  "s --apply se stáhne a lokální main se posune, pokud nemá vlastní commity.")
        return
    git("fetch", "origin", "--tags")
    l_sha, r_sha = git("rev-parse", "main"), git("rev-parse", "origin/main")
    if l_sha == r_sha:
        print("[=] Lokální main odpovídá GitHubu.")
    elif git_ok("merge-base", "--is-ancestor", "main", "origin/main"):
        git("branch", "-f", "main", "origin/main")
        print(f"[>] main posunuta na stav GitHubu ({r_sha[:9]}, např. automatické vydání sady nástrojů).")
    else:
        raise SystemExit("[x] Lokální main má commity, které na GitHubu nejsou (nebo se s GitHubem rozešla). "
                         "Nejdřív to vyřešte, pak spusťte vydání znovu.")


# ------------------------------------------------------------------------------
# 4. CHANGELOG
# ------------------------------------------------------------------------------
def changelog_sections(text: str) -> list:
    """[(verze jako n-tice, začátek, konec)] sekcí „## [X.Y.Z] …“ v pořadí v souboru."""
    ms = list(SECTION_RE.finditer(text))
    out = []
    for i, m in enumerate(ms):
        end = ms[i + 1].start() if i + 1 < len(ms) else len(text)
        out.append(((int(m.group(1)), int(m.group(2)), int(m.group(3))), m.start(), end))
    return out


def take_over_sections(dev_text: str, main_text: str) -> tuple:
    """Sekce z CHANGELOG na main, které dev nemá (automatická vydání sady nástrojů), se vloží do dev
    podle verze (sestupně). Vrací (nový text, převzaté verze)."""
    have = {v for v, _, _ in changelog_sections(dev_text)}
    missing = [(v, main_text[s:e]) for v, s, e in changelog_sections(main_text) if v not in have]
    text = dev_text
    for v, block in sorted(missing, reverse=True):
        block = block.rstrip("\n") + "\n\n"
        pos = next((s for w, s, _ in changelog_sections(text) if w < v), None)
        if pos is None:
            text = text.rstrip("\n") + "\n\n" + block
        else:
            text = text[:pos] + block + text[pos:]
    text = re.sub(r"\n{3,}(## \[)", r"\n\n\1", text)
    return text, [".".join(map(str, v)) for v, _ in sorted(missing, reverse=True)]


def plan_changelog(ver: str, date_s: str, main_text: str) -> tuple:
    """(nový text, CRLF?, popisy změn) – nic nezapisuje; chybějící sekce verze zastaví vydání ještě před změnami."""
    txt, crlf = _read_text(ROOT / "CHANGELOG.md")
    pat_unrel = re.compile(r"^## \[" + re.escape(ver) + r"\] - Unreleased[ \t]*$", re.M)
    pat_any = re.compile(r"^## \[" + re.escape(ver) + r"\] - .+$", re.M)
    msgs = []
    if pat_unrel.search(txt):
        new = pat_unrel.sub(f"## [{ver}] - {date_s}", txt, count=1)
        msgs.append(f"CHANGELOG.md: [{ver}] - Unreleased -> [{ver}] - {date_s}")
    elif pat_any.search(txt):
        new = txt
        print(f"[=] CHANGELOG.md už má sekci [{ver}] s datem – beze změny.")
    else:
        raise SystemExit(f"[x] CHANGELOG.md nemá sekci '## [{ver}] - Unreleased'. Nejdřív ji doplň (anglicky, jen pro uživatele).")
    new, taken = take_over_sections(new, main_text.replace("\r\n", "\n"))
    msgs += [f"CHANGELOG.md: převzata sekce [{v}] z main (automatické vydání)" for v in taken]
    return (new if new != txt else None), crlf, msgs


# ------------------------------------------------------------------------------
# 5. sada nástrojů
# ------------------------------------------------------------------------------
def choose_toolset(mode: str, file_path: str) -> tuple:
    """(bajty tools.json, název sady, popis) podle --toolset / --toolset-file; (None, "", popis) = ponechat."""
    ts = tools_release.load_toolsets(ROOT)
    if file_path:
        raw = Path(file_path).read_bytes()
        try:
            meta = json.loads(raw.decode("utf-8-sig"))
        except ValueError as e:
            raise SystemExit(f"[x] {file_path}: neplatný JSON ({e})")
        errs = ts.validate_set_meta(meta)
        if errs:
            raise SystemExit(f"[x] {file_path}: Manager by sadu nepřijal – " + "; ".join(errs[:3]))
        return raw, str(meta.get("set")), f"ze souboru {file_path}"
    if mode == "keep":
        return None, "", "ponechána (--toolset keep)"
    gh = tools_release.GitHub(tools_release.DEFAULT_REPO)
    try:
        if mode == "newest":
            rel, skipped = tools_release.newest_set(gh, ts)
            for tag, why in skipped:
                print(f"[!] Sada {tag} přeskočena: {why}")
            if not rel:
                raise SystemExit("[x] Na GitHubu není sada nástrojů, kterou by Manager přijal (--toolset keep = ponechat).")
        else:
            rel, err = tools_release.find_set(gh, ts, mode)
            if not rel:
                raise SystemExit(f"[x] {err}")
    except (OSError, RuntimeError) as e:
        raise SystemExit(f"[x] GitHub nejde načíst ({e}). Bez internetu: --toolset keep nebo --toolset-file tools.json")
    desc = rel["tag"]
    if rel.get("published_at"):
        age = tools_release.utc_now() - rel["published_at"]
        desc += f", zveřejněná před {tools_release.age_text(age)}"
        if age < datetime.timedelta(days=MIN_TOOLSET_AGE_DAYS):
            print(f"[!] Sada {rel['tag']} je zveřejněná teprve {tools_release.age_text(age)} – automatická vydání čekají "
                  f"{MIN_TOOLSET_AGE_DAYS} dny. Starší sadu ponecháte volbou --toolset keep.")
    return rel["raw"], rel["tag"], desc


DEBIAN_REFRESH_RE = re.compile(r"^(ARG DEBIAN_REFRESH=)(\S+)$", re.M)


def refresh_debian(date_s: str) -> None:
    """Datum v obou Dockerfile = datum vydání; tím se vrstva s balíčky Debianu sestaví znovu (apt-get upgrade)."""
    for rel in ("Dockerfile.manager", "Dockerfile.worker"):
        txt, crlf = _read_text(ROOT / rel)
        new, n = DEBIAN_REFRESH_RE.subn(rf"\g<1>{date_s}", txt)
        if n != 1:
            raise SystemExit(f"[x] {rel}: čekám právě jeden řádek ARG DEBIAN_REFRESH=…, je jich {n}")
        if new != txt:
            _write_text(ROOT / rel, new, crlf)


def _release_badge(ver: str) -> None:
    # odznak „release“ v README je lokální SVG (README nezávisí na shields.io)
    import badges
    for c in badges.write_all(ver):
        print(f"  [✓] {c}")


def main() -> int:
    ap = argparse.ArgumentParser(description="Připraví vydání HB Cluster lokálně (bez pushe).")
    ap.add_argument("version", help="verze vydání, např. 2.12.0 (bez -dev)")
    ap.add_argument("--date", default=datetime.date.today().isoformat(), help="datum vydání YYYY-MM-DD (výchozí dnes)")
    ap.add_argument("--toolset", default="newest",
                    help="sada nástrojů do toolset.json: newest (výchozí, nejnovější na GitHubu), keep (ponechat) nebo název tools-RRRR.MM.DD[-N]")
    ap.add_argument("--toolset-file", default="", help="tools.json sady ze souboru (bez internetu)")
    ap.add_argument("--apply", action="store_true", help="opravdu provést (bez něj jen výpis kroků)")
    a = ap.parse_args()

    ver, date_s, apply = a.version.strip().lstrip("v"), a.date.strip(), a.apply
    if not SEMVER_RE.match(ver):
        raise SystemExit(f"[x] '{ver}' není verze vydání ve tvaru X.Y.Z")
    try:
        datetime.date.fromisoformat(date_s)
    except ValueError:
        raise SystemExit(f"[x] '{date_s}' není datum ve tvaru YYYY-MM-DD")
    mode = a.toolset.strip()
    if mode not in ("newest", "keep") and not re.match(r"^tools-\d{4}\.\d{2}\.\d{2}(-\d{1,3})?$", mode):
        raise SystemExit(f"[x] --toolset {mode}: čekám newest, keep nebo název sady tools-RRRR.MM.DD")
    tag = f"v{ver}"
    msg_release = f"HB Cluster {tag}"

    # 1. předpoklady
    branch = git("rev-parse", "--abbrev-ref", "HEAD")
    if branch != "dev":
        raise SystemExit(f"[x] Vydání se dělá z větve dev (teď: {branch}).")
    if git("status", "--porcelain", "--untracked-files=no"):
        raise SystemExit("[x] Ve větvi dev jsou necommitnuté změny – nejdřív je commitni.")
    if not git("branch", "--list", "main"):
        raise SystemExit("[x] Chybí lokální větev main (git branch main origin/main).")
    print(f"HB Cluster – vydání {tag} ({date_s}){'' if apply else ' – jen výpis, nic se nemění (přidej --apply)'}")

    # 2. stav GitHubu (automatická vydání sady nástrojů na main), obsazená verze
    sync_main(apply)
    tags = set(git("tag", "-l", "v*").split()) | (set() if apply else remote_tags())
    if tag in tags:
        free = suggest_free(ver, tags)
        raise SystemExit(f"[x] Verze {tag} už je vydaná (značka existuje – např. automatické vydání sady nástrojů). "
                         f"Použijte {free}: v CHANGELOG.md přejmenujte sekci na '## [{free}] - Unreleased' "
                         f"a spusťte python scripts/release.py {free}.")
    # CHANGELOG a sada nástrojů se připraví před první změnou souborů (chybějící sekce nebo GitHub bez
    # internetu zastaví vydání dřív, než se cokoli změní)
    cl_new, cl_crlf, cl_msgs = plan_changelog(ver, date_s, git("show", "main:CHANGELOG.md"))
    raw_ts, ts_tag, ts_desc = choose_toolset(mode, a.toolset_file)

    # 3.–5. verze, sada nástrojů, odznaky (release + tools – verze ze sady), CHANGELOG
    step(apply, f"scripts/bump_version.py {ver}",
         lambda: subprocess.run([sys.executable, str(ROOT / "scripts" / "bump_version.py"), ver], cwd=ROOT, check=True))
    step(apply, f"Dockerfile.manager, Dockerfile.worker: opravy balíčků Debianu k {date_s} (DEBIAN_REFRESH)",
         lambda: refresh_debian(date_s))
    cur_set = tools_release.branch_set(ROOT)[0]
    if raw_ts is None:
        print(f"[=] toolset.json: {cur_set or 'žádná sada'} {ts_desc}")
    elif ts_tag == cur_set and (ROOT / "toolset.json").read_bytes() == raw_ts:
        print(f"[=] toolset.json: už je {ts_tag} ({ts_desc})")
    else:
        step(apply, f"toolset.json: {cur_set or 'žádná sada'} -> {ts_tag} ({ts_desc})",
             lambda: (ROOT / "toolset.json").write_bytes(raw_ts))
    step(apply, f"docs/badges: release.svg -> v{ver}, tools.svg podle toolset.json", lambda: _release_badge(ver))
    for i, m in enumerate(cl_msgs):
        step(apply, m, (lambda: _write_text(ROOT / "CHANGELOG.md", cl_new, cl_crlf)) if (i == 0 and cl_new is not None) else None)

    # 6. commit na dev; automatická vydání z main zaznamenat do dev (obsah už převzal)
    def _commit_dev():
        if git("status", "--porcelain", "--untracked-files=no"):
            git("commit", "-a", "-m", f"Release {tag}")
        if not git_ok("merge-base", "--is-ancestor", "main", "dev"):
            git("merge", "-s", "ours", "--no-edit", "-m", f"Sync dev with main before release {tag}", "main")
            print("  [✓] dev <- merge -s ours main (automatická vydání z main zaznamenána)")

    step(apply, f"commit na dev: \"Release {tag}\" (+ záznam automatických vydání z main, pokud nějaká jsou)", _commit_dev)

    # 7. squash na main, tag, záznam vydání na dev
    def _squash():
        git("checkout", "main")
        git("merge", "--squash", "dev")
        if git("status", "--porcelain", "--untracked-files=no"):
            git("commit", "-m", msg_release)
        git("tag", "-a", tag, "-m", msg_release)
        git("checkout", "dev")
        git("merge", "-s", "ours", "--no-edit", "-m", f"Sync dev with release {tag}", "main")

    step(apply, f"main <- squash dev (\"{msg_release}\"), tag {tag}, dev <- merge -s ours main", _squash)
    print("\n" + ("Hotovo lokálně." if apply else "Nic nezměněno (bez --apply).") + " Na GitHub pak pushuje autor:")
    # dva samostatné řádky: Windows PowerShell 5.1 nezná „&&“
    print("  git push origin main dev")
    print(f"  git push origin {tag}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
