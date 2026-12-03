#!/usr/bin/env python3
# ==============================================================================
# HB CLUSTER - IKONY PRO DASHBOARDY (scripts/brand_icons.py)
# ==============================================================================
"""
Ikony HB Clusteru pro dashboardy (Homepage, Homarr, Dashy …) v docs/brand/icons/ – čtyři varianty, každá jako SVG
a PNG 512 × 512 (průhledné pozadí, oříznuté na logo):

  hb-cluster.svg / .png            barevná – výchozí, na tmavé pozadí (barvy loga v Manageru)
  hb-cluster-on-light.svg / .png   barevná pro světlé pozadí (tmavší přechod)
  hb-cluster-white.svg / .png      jednobarevná bílá
  hb-cluster-black.svg / .png      jednobarevná černá

Tvar je stejný jako logo Manageru (static/hbc-gradient.svg, index.html): čip uprostřed, workery v rozích.
Jednobarevnou variantu jde přebarvit jedinou hodnotou – atributem color="#…" na prvku <svg>.

    python scripts/brand_icons.py            # zapíše SVG a PNG (PNG potřebuje: pip install cairosvg)
    python scripts/brand_icons.py --check    # jen kontrola, že SVG v repozitáři odpovídají skriptu
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = ROOT / "docs" / "brand" / "icons"
PNG_SIZE = 512
VIEWBOX = "3 3 58 58"     # logo bez prázdného okraje (kruhy v rozích sahají od 3,3 do 60,7)

# (soubor bez přípony, název do <title>, přechod [(pozice, barva)] nebo jedna barva)
VARIANTS = [
    ("hb-cluster", "HB Cluster", [(0, "#38F29B"), (0.5, "#19E0C8"), (1, "#16A8E8")]),
    ("hb-cluster-on-light", "HB Cluster (for light backgrounds)", [(0, "#059669"), (0.5, "#0D9488"), (1, "#0369A1")]),
    ("hb-cluster-white", "HB Cluster (white)", "#FFFFFF"),
    ("hb-cluster-black", "HB Cluster (black)", "#000000"),
]


# Čip: obrys obdélníku 19–45 i s tahem 3,4 (= 17,3–46,7, roh 6 + 1,7) a otvor 26–38 (roh 2,6). Jedna cesta s evenodd
# místo masky z loga v Manageru – masky některé převodníky SVG (cairosvg, náhledy) nevykreslí a čip by byl bez otvoru.
CHIP_PATH = ("M25 17.3H39A7.7 7.7 0 0 1 46.7 25V39A7.7 7.7 0 0 1 39 46.7H25A7.7 7.7 0 0 1 17.3 39V25A7.7 7.7 0 0 1 25 17.3Z"
             "M28.6 26H35.4A2.6 2.6 0 0 1 38 28.6V35.4A2.6 2.6 0 0 1 35.4 38H28.6A2.6 2.6 0 0 1 26 35.4V28.6A2.6 2.6 0 0 1 28.6 26Z")


def make_svg(slug: str, title: str, paint) -> str:
    """SVG jedné varianty. ID přechodu je podle varianty – víc ikon vložených do jedné stránky si ho nepřepíše."""
    mono = isinstance(paint, str)
    head = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{VIEWBOX}" width="256" height="256" fill="none" role="img"'
            + (f' color="{paint}"' if mono else "") + ">")
    lines = [head, f"<title>{title}</title>"]
    if mono:
        p = "currentColor"
    else:
        grad_id = f"{slug}-g"
        stops = "".join(f'<stop offset="{o:g}" stop-color="{c}"/>' for o, c in paint)
        lines.append(f'<defs><linearGradient id="{grad_id}" x1="0" y1="0" x2="1" y2="1">{stops}</linearGradient></defs>')
        p = f"url(#{grad_id})"
    lines += [
        f'<path d="M22 22L16 16 M42 22L48 16 M22 42L16 48 M42 42L48 48" stroke="{p}" stroke-width="3.4" stroke-linecap="round"/>',
        *(f'<circle cx="{x}" cy="{y}" r="6" fill="{p}" stroke="{p}" stroke-width="3.4"/>' for x, y in ((11, 11), (53, 11), (11, 53), (53, 53))),
        f'<path d="M28 15V19 M36 15V19 M28 45V49 M36 45V49 M15 28H19 M15 36H19 M45 28H49 M45 36H49" stroke="{p}" stroke-width="3" stroke-linecap="round"/>',
        f'<path d="{CHIP_PATH}" fill="{p}" fill-rule="evenodd"/>',
        "</svg>",
    ]
    return "\n".join(lines) + "\n"


def expected() -> dict:
    return {f"{slug}.svg": make_svg(slug, title, paint) for slug, title, paint in VARIANTS}


def check() -> list:
    probs = []
    for name, svg in expected().items():
        p = OUT_DIR / name
        if not p.exists() or p.read_bytes() != svg.encode("utf-8"):
            probs.append(f"docs/brand/icons/{name}: neodpovídá scripts/brand_icons.py (spusť: python scripts/brand_icons.py)")
        if not (OUT_DIR / name.replace(".svg", ".png")).exists():
            probs.append(f"docs/brand/icons/{name.replace('.svg', '.png')}: chybí")
    return probs


def write_all() -> list:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    try:
        import cairosvg
    except ImportError:
        cairosvg = None
    changed = []
    for name, svg in expected().items():
        p = OUT_DIR / name
        if not p.exists() or p.read_bytes() != svg.encode("utf-8"):
            p.write_bytes(svg.encode("utf-8"))
            changed.append(p.relative_to(ROOT).as_posix())
        png = p.with_suffix(".png")
        if cairosvg is None:
            continue
        data = cairosvg.svg2png(bytestring=svg.encode("utf-8"), output_width=PNG_SIZE, output_height=PNG_SIZE)
        if not png.exists() or png.read_bytes() != data:
            png.write_bytes(data)
            changed.append(png.relative_to(ROOT).as_posix())
    if cairosvg is None:
        print("[!] PNG nezapsány – chybí cairosvg (pip install cairosvg)")
    return changed


def main(argv: list) -> int:
    if "-h" in argv or "--help" in argv:
        print(__doc__)
        return 0
    if "--check" in argv:
        probs = check()
        for p in probs:
            print("  [!]", p)
        if not probs:
            print("[✓] Ikony OK.")
        return 1 if probs else 0
    changed = write_all()
    for c in changed:
        print(f"  [✓] {c}")
    if not changed:
        print("  [-] Beze změny.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
