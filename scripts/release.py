#!/usr/bin/env python3
# ==============================================================================
# HB CLUSTER - VYDÁNÍ VERZE (scripts/release.py)
# ==============================================================================
"""
Připraví vydání LOKÁLNĚ. Nikdy nic nepushuje a nic nemaže na GitHubu – na konci vypíše
příkazy `git push`, které spustí autor. Bez --apply jen vypíše, co by udělal (nic nemění).

Vydání (větev dev -> main, na main jeden squash commit na verzi):
    python scripts/release.py 2.12.1 --date 2026-12-20 --apply

Kroky:
  1. kontrola: aktuální větev dev, žádné necommitnuté změny
  2. scripts/bump_version.py <verze> + odznak docs/badges/release.svg (scripts/badges.py)
  3. CHANGELOG.md: "## [<verze>] - Unreleased" -> "## [<verze>] - <datum>" (sekce verze musí existovat)
  4. commit na dev "Release v<verze>"
  5. main <- squash dev ("HB Cluster v<verze>"), tag v<verze>,
     dev <- "merge -s ours main" (zaznamená vydání, obsah dev se nemění; další squash vezme jen nové změny)
  6. výpis příkazů git push pro autora
"""
import argparse
import datetime
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SEMVER_RE = re.compile(r"^\d+\.\d+\.\d+$")


def git(*args, capture=True, check=True) -> str:
    # autocrlf=input: do historie jdou vždy LF (stejně jako dosud), CRLF v pracovní složce Windows nevadí
    res = subprocess.run(["git", "-c", "core.autocrlf=input", "-c", "core.safecrlf=false", *args], cwd=ROOT, capture_output=capture, text=True, encoding="utf-8")
    if check and res.returncode != 0:
        msg = ((res.stderr or "") + (res.stdout or "")).strip() if capture else ""
        raise SystemExit(f"[x] git {' '.join(args)} selhal: {msg}")
    return (res.stdout or "").strip() if capture else ""


def step(apply: bool, text: str, fn=None):
    print(("[>] " if apply else "[plan] ") + text)
    if apply and fn:
        return fn()
    return None


def update_changelog(ver: str, date_s: str, apply: bool) -> None:
    p = ROOT / "CHANGELOG.md"
    raw = p.read_bytes().decode("utf-8")
    crlf = "\r\n" in raw
    txt = raw.replace("\r\n", "\n")
    pat_unrel = re.compile(r"^## \[" + re.escape(ver) + r"\] - Unreleased[ \t]*$", re.M)
    pat_any = re.compile(r"^## \[" + re.escape(ver) + r"\] - .+$", re.M)
    if pat_unrel.search(txt):
        new = pat_unrel.sub(f"## [{ver}] - {date_s}", txt, count=1)
        step(apply, f"CHANGELOG.md: [{ver}] - Unreleased -> [{ver}] - {date_s}",
             lambda: p.write_bytes((new.replace("\n", "\r\n") if crlf else new).encode("utf-8")))
    elif pat_any.search(txt):
        print(f"[=] CHANGELOG.md už má sekci [{ver}] s datem – beze změny.")
    else:
        raise SystemExit(f"[x] CHANGELOG.md nemá sekci '## [{ver}] - Unreleased'. Nejdřív ji doplň (anglicky, jen pro uživatele).")


def _release_badge(ver: str) -> None:
    # odznak „release“ v README je lokální SVG (README nezávisí na shields.io)
    sys.path.insert(0, str(ROOT / "scripts"))
    import badges
    for c in badges.write_all(ver):
        print(f"  [✓] {c}")


def main() -> int:
    ap = argparse.ArgumentParser(description="Připraví vydání HB Cluster lokálně (bez pushe).")
    ap.add_argument("version", help="verze vydání, např. 2.12.0 (bez -dev)")
    ap.add_argument("--date", default=datetime.date.today().isoformat(), help="datum vydání YYYY-MM-DD (výchozí dnes)")
    ap.add_argument("--apply", action="store_true", help="opravdu provést (bez něj jen výpis kroků)")
    a = ap.parse_args()

    ver, date_s, apply = a.version.strip().lstrip("v"), a.date.strip(), a.apply
    if not SEMVER_RE.match(ver):
        raise SystemExit(f"[x] '{ver}' není verze vydání ve tvaru X.Y.Z")
    try:
        datetime.date.fromisoformat(date_s)
    except ValueError:
        raise SystemExit(f"[x] '{date_s}' není datum ve tvaru YYYY-MM-DD")
    tag = f"v{ver}"
    msg_release = f"HB Cluster {tag}"

    # 1. předpoklady
    branch = git("rev-parse", "--abbrev-ref", "HEAD")
    if branch != "dev":
        raise SystemExit(f"[x] Vydání se dělá z větve dev (teď: {branch}).")
    if git("status", "--porcelain", "--untracked-files=no"):
        raise SystemExit("[x] Ve větvi dev jsou necommitnuté změny – nejdřív je commitni.")
    if git("tag", "-l", tag):
        raise SystemExit(f"[x] Tag {tag} už existuje.")
    if not git("branch", "--list", "main"):
        raise SystemExit("[x] Chybí lokální větev main (git branch main origin/main).")
    print(f"HB Cluster – vydání {tag} ({date_s}){'' if apply else ' – jen výpis, nic se nemění (přidej --apply)'}")

    # 2.–4. verze, CHANGELOG, commit na dev
    step(apply, f"scripts/bump_version.py {ver}",
         lambda: subprocess.run([sys.executable, str(ROOT / "scripts" / "bump_version.py"), ver], cwd=ROOT, check=True))
    step(apply, f"docs/badges/release.svg -> v{ver}", lambda: _release_badge(ver))
    update_changelog(ver, date_s, apply)

    def _commit_dev():
        if git("status", "--porcelain", "--untracked-files=no"):
            git("commit", "-a", "-m", f"Release {tag}")

    step(apply, f"commit na dev: \"Release {tag}\"", _commit_dev)

    # 5. squash na main, tag, záznam vydání na dev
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
