#!/usr/bin/env python3
"""Regenerates the images used in README.md / README.cs.md (docs/screenshots).

    python scripts/readme_images.py diagram      # how-it-works.png + how-it-works.cs.png
    python scripts/readme_images.py screens      # prepare / queue / plan / workers / monitoring / mobile / themes .png + demo.gif

``screens`` starts a demo Manager (a copy of this folder in a temp folder, its own data, no network) with four
simulated workers (CPU and graphics cards, the tool set from toolset.json), waits 5 minutes so the CPU / RAM / GPU
history fills up, and takes the pictures. It needs:
  * the Manager requirements (``pip install -r requirements.txt``) in the Python given by ``--python``
  * the built web assets in static/vendor (``npm ci && node web/build-vendor.js``)
  * Playwright with Chromium (``pip install playwright pillow && playwright install chromium``) and ffmpeg for the GIF.
A system Chrome can be used instead of Playwright's Chromium: set ``HB_CHROME=/path/to/chrome``.
"""
from __future__ import annotations

import argparse
import base64
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = ROOT / "docs" / "screenshots"

# Colours follow the Manager UI (Tailwind slate + logo gradient).
BG = "#0b1220"
BOX = "#0f172a"
BOX_BORDER = "#1e293b"
ACCENT = "#19e0c8"
TEXT = "#ffffff"
SUB = "#94a3b8"

DIAGRAM_TEXT = {
    "en": {
        "file": "how-it-works.png",
        "hb_sub": "settings per movie",
        "export": "export queue",
        "json": "(.json)",
        "mgr_sub": "web UI · NAS / home server",
        "jobs": "jobs by slots",
        "win_ttl": "Windows workers",
        "lin_ttl": "Linux workers",
        "count": "1 … N",
        "win_sub": "background app",
        "lin_sub": "Docker container",
        "nas_sub": "/inputs · /outputs",
        "mgr_nas": "mount · HTTP relay",
        "mgr_nas2": "for workers without NAS access",
        "win_nas": "SMB",
        "lin_nas": "NFS / SMB",
    },
    "cs": {
        "file": "how-it-works.cs.png",
        "hb_sub": "nastavení pro každý film",
        "export": "export fronty",
        "json": "(.json)",
        "mgr_sub": "web · NAS / domácí server",
        "jobs": "úlohy podle slotů",
        "win_ttl": "Windows workery",
        "lin_ttl": "Linux workery",
        "count": "1 … N",
        "win_sub": "aplikace na pozadí",
        "lin_sub": "Docker kontejner",
        "nas_sub": "/inputs · /outputs",
        "mgr_nas": "mount · HTTP relay",
        "mgr_nas2": "pro workery bez přístupu k NASu",
        "win_nas": "SMB",
        "lin_nas": "NFS / SMB",
    },
}


def _svg_data_uri(name: str) -> str:
    raw = (ROOT / "static" / name).read_bytes()
    return "data:image/svg+xml;base64," + base64.b64encode(raw).decode("ascii")


def diagram_html(lang: str) -> str:
    t = DIAGRAM_TEXT[lang]
    hbm = _svg_data_uri("hbm-gradient.svg")
    hbw = _svg_data_uri("hbw-gradient.svg")
    # Canvas 1440 x 500 CSS px, rendered at 2x -> 2880 x 1000 px.
    return f"""<!doctype html><html><head><meta charset="utf-8"><style>
html,body{{margin:0;background:transparent}}
body{{width:1440px;height:500px;font-family:Inter,system-ui,sans-serif;-webkit-font-smoothing:antialiased}}
.card{{position:absolute;inset:0;background:{BG};border-radius:28px;overflow:hidden}}
.box{{position:absolute;box-sizing:border-box;background:{BOX};border:1.5px solid {BOX_BORDER};border-radius:18px;
     display:flex;align-items:center;gap:18px;padding:0 24px}}
.mgr{{border:3px solid transparent;border-radius:20px;
     background:linear-gradient({BOX},{BOX}) padding-box,linear-gradient(135deg,#38f29b,#19e0c8 50%,#16a8e8) border-box}}
.box img{{flex:none}}
.ttl{{color:{TEXT};font-weight:700;font-size:24px;letter-spacing:-.2px;white-space:nowrap}}
.mgr .ttl{{font-size:25px}}
.sub{{color:{SUB};font-size:17px;margin-top:8px;white-space:nowrap}}
.lbl{{position:absolute;color:{ACCENT};font-weight:600;font-size:15px;white-space:nowrap;transform:translate(-50%,-50%)}}
.lbl.sm{{font-weight:500;font-size:13.5px;color:#5eead4;opacity:.9}}
svg{{position:absolute;inset:0}}
.ghost{{position:absolute;box-sizing:border-box;background:{BOX};border:1.5px solid {BOX_BORDER};border-radius:18px}}
.cnt{{position:absolute;color:{BG};background:{ACCENT};font-weight:800;font-size:15px;line-height:1;padding:6px 10px;
     border-radius:999px;white-space:nowrap;transform:translate(-50%,-50%)}}
</style></head><body><div class="card">
<div class="ghost" style="left:858px;top:44px;width:310px;height:112px;opacity:.45"></div>
<div class="ghost" style="left:849px;top:53px;width:310px;height:112px;opacity:.75"></div>
<div class="ghost" style="left:858px;top:308px;width:310px;height:112px;opacity:.45"></div>
<div class="ghost" style="left:849px;top:317px;width:310px;height:112px;opacity:.75"></div>
<svg width="1440" height="500" viewBox="0 0 1440 500">
  <defs>
    <marker id="ah" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="5.2" markerHeight="5.2" orient="auto-start-reverse">
      <path d="M0 0L10 5L0 10z" fill="{ACCENT}"/></marker>
  </defs>
  <g stroke="{ACCENT}" stroke-width="2.6" fill="none" stroke-linecap="round">
    <line x1="292" y1="250" x2="394" y2="250" marker-end="url(#ah)"/>
    <line x1="749" y1="198" x2="834" y2="134" marker-end="url(#ah)"/>
    <line x1="749" y1="302" x2="834" y2="366" marker-end="url(#ah)"/>
    <line x1="1176" y1="134" x2="1219" y2="180" marker-start="url(#ah)" marker-end="url(#ah)"/>
    <line x1="1176" y1="366" x2="1219" y2="320" marker-start="url(#ah)" marker-end="url(#ah)"/>
    <line x1="757" y1="250" x2="1219" y2="250" marker-start="url(#ah)" marker-end="url(#ah)"/>
  </g>
</svg>
<div class="box" style="left:30px;top:195px;width:262px;height:110px;padding-left:24px">
  <div><div class="ttl">HandBrake</div><div class="sub">{t['hb_sub']}</div></div></div>
<div class="lbl" style="left:343px;top:226px">{t['export']}</div>
<div class="lbl" style="left:343px;top:274px">{t['json']}</div>
<div class="box mgr" style="left:400px;top:170px;width:349px;height:160px">
  <img src="{hbm}" width="56" height="56"><div><div class="ttl">HB Manager</div><div class="sub">{t['mgr_sub']}</div></div></div>
<div class="lbl" style="left:752px;top:124px">{t['jobs']}</div>
<div class="box" style="left:840px;top:62px;width:310px;height:112px">
  <img src="{hbw}" width="50" height="50"><div><div class="ttl">{t['win_ttl']}</div><div class="sub">{t['win_sub']}</div></div></div>
<div class="cnt" style="left:1150px;top:62px">{t['count']}</div>
<div class="box" style="left:840px;top:326px;width:310px;height:112px">
  <img src="{hbw}" width="50" height="50"><div><div class="ttl">{t['lin_ttl']}</div><div class="sub">{t['lin_sub']}</div></div></div>
<div class="cnt" style="left:1150px;top:326px">{t['count']}</div>
<div class="lbl" style="left:990px;top:229px">{t['mgr_nas']}</div>
<div class="lbl sm" style="left:990px;top:271px">{t['mgr_nas2']}</div>
<div class="lbl" style="left:1203px;top:128px">{t['win_nas']}</div>
<div class="lbl" style="left:1240px;top:362px">{t['lin_nas']}</div>
<div class="box" style="left:1225px;top:160px;width:185px;height:180px;padding-left:26px">
  <div><div class="ttl">NAS</div><div class="sub">{t['nas_sub']}</div></div></div>
</div></body></html>"""


def _launch(p):
    exe = os.environ.get("HB_CHROME") or None
    return p.chromium.launch(executable_path=exe) if exe else p.chromium.launch()


# ---------------------------------------------------------------------------------------------------------------------
# Demo cluster for the UI screenshots: a real Manager (copy of this repo in a temp folder, own data folder, no network)
# with four simulated workers. Movies = open movies of the Blender Studio (CC BY) and classics in the public domain;
# worker names, CPUs, graphics cards and IP addresses are made up. Nothing here touches the real data of a Manager.
# ---------------------------------------------------------------------------------------------------------------------
GB = 1024 ** 3


def _toolset_meta() -> dict:
    """The tool set of this version (toolset.json); the demo Manager shows it as installed. {} when it is missing."""
    import json
    try:
        meta = json.loads((ROOT / "toolset.json").read_bytes().decode("utf-8-sig"))
    except (OSError, ValueError):
        return {}
    return meta if isinstance(meta, dict) and meta.get("set") and isinstance(meta.get("versions"), dict) else {}


def _tool_versions() -> dict:
    v = _toolset_meta().get("versions") or {}
    hb, ff = v.get("handbrake") or "1.11.2", v.get("ffmpeg") or "9.1"
    mkv, sz = v.get("mkvtoolnix") or "104.0", v.get("7zip") or "26.06"
    return {"hbcli": hb, "ffmpeg": ff, "ffprobe": ff, "mkvpropedit": mkv, "mkvmerge": mkv, "7z": sz}


TOOL_VERSIONS = _tool_versions()

DEMO_WORKERS = [
    # name, os, cpu model, threads, RAM GB, slots, power mode, prioritize 4K, IP, CPU load %, RAM used GB
    dict(name="Gaming-PC", os="win", cpu="AMD Ryzen 9 7950X", threads=32, ram=64, slots=4, power="AUTO",
         prio4k=True, ip="192.168.1.21", load=92.0, ram_used=27.6),
    dict(name="Render-Node", os="linux", cpu="AMD Ryzen 9 5950X", threads=32, ram=64, slots=4, power="FULL",
         prio4k=True, ip="192.168.1.30", load=96.5, ram_used=24.9),
    dict(name="Office-Laptop", os="win", cpu="AMD Ryzen 7 7840U", threads=16, ram=32, slots=2, power="ECO",
         prio4k=False, ip="192.168.1.42", load=88.5, ram_used=12.4),
    dict(name="Mini-Server", os="linux", cpu="Intel Core i5-12500", threads=12, ram=32, slots=2, power="AUTO",
         prio4k=False, ip="192.168.1.50", load=90.5, ram_used=10.8),
]

# Graphics cards of the demo workers (made up): vendor, name, driver, video memory GB (0 = shared memory, not
# reported), PCI address (Linux) and the encoders the worker's graphics test verified. Render-Node has none.
DEMO_GPUS = {
    "Gaming-PC": dict(vendor="nvidia", name="NVIDIA GeForce RTX 4070", driver="566.36", mem=12.0, pci="",
                      enc=("nvenc_h264", "nvenc_h265", "nvenc_h265_10bit", "nvenc_av1", "nvenc_av1_10bit")),
    "Office-Laptop": dict(vendor="amd", name="AMD Radeon 780M Graphics", driver="32.0.12033.1030", mem=2.0, pci="",
                          enc=("vce_h264", "vce_h265", "vce_h265_10bit", "vce_av1", "vce_av1_10bit")),
    "Mini-Server": dict(vendor="intel", name="Intel UHD Graphics 770", driver="i915", mem=0.0, pci="0000:00:02.0",
                        enc=("qsv_h264", "qsv_h265", "qsv_h265_10bit")),
}
# Workers without access to the NAS folders: source and result go through the Manager (HTTP relay)
RELAY_WORKERS = {"Office-Laptop"}

# file, source WxH, output WxH, length s, preset, RF
MOVIES = {
    "sintel": ("Sintel (2010) [4K].mkv", (4096, 1744), (3840, 1636), 888, "4K Analog", 19),
    "tos": ("Tears of Steel (2012) [4K].mkv", (3840, 1714), (3840, 1714), 734, "4K Digital", 20),
    "cosmos": ("Cosmos Laundromat (2015) [2K].mkv", (2048, 858), (1920, 804), 730, "1080p Analog", 19),
    "ed": ("Elephants Dream (2006) [1080p].mkv", (1920, 1080), (1920, 1080), 654, "1080p Animation", 18),
    "spring": ("Spring (2019) [4K].mkv", (3840, 1608), (3840, 1608), 464, "4K NVENC 10-bit", 26),
    "sprite": ("Sprite Fright (2021) [4K].mkv", (3840, 1608), (3840, 1608), 629, "4K Animation", 18),
    "charge": ("Charge (2022) [4K].mkv", (3840, 1608), (3840, 1608), 230, "4K NVENC 10-bit", 26),
    "wingit": ("Wing It! (2023) [1080p].mkv", (1920, 1080), (1920, 1080), 210, "1080p QSV 10-bit", 22),
    "llamadrama": ("Caminandes - Llama Drama (2013) [1080p].mkv", (1920, 1080), (1920, 1080), 90, "1080p Animation", 18),
    "bbb": ("Big Buck Bunny (2008) [4K].mkv", (3840, 2160), (3840, 2160), 596, "4K Animation", 18),
    "glass": ("Glass Half (2015) [1080p].mkv", (1920, 1080), (1920, 1080), 193, "1080p Animation", 18),
    "llamigos": ("Caminandes - Llamigos (2016) [1080p].mkv", (1920, 1080), (1920, 1080), 150, "1080p Animation", 18),
    "agent": ("Agent 327 - Operation Barbershop (2017) [4K].mkv", (3840, 1608), (3840, 1608), 231, "4K Animation", 18),
    "hero": ("Hero (2018) [4K].mkv", (3840, 1608), (3840, 1608), 237, "4K Digital", 20),
    "coffee": ("Coffee Run (2020) [4K].mkv", (3840, 1608), (3840, 1608), 184, "4K Animation", 18),
    "dweebs": ("The Daily Dweebs (2017) [1080p].mkv", (1920, 1080), (1920, 1080), 60, "1080p Animation", 18),
    "dillama": ("Caminandes - Gran Dillama (2013) [1080p].mkv", (1920, 1080), (1920, 1080), 146, "1080p Animation", 18),
    # classics in the public domain: films of the usual length, so the plan of the smart queue covers hours
    "night": ("Night of the Living Dead (1968) [4K].mkv", (3840, 2160), (2880, 2160), 5782, "4K Analog", 19),
    "charade": ("Charade (1963) [1080p].mkv", (1920, 1080), (1920, 1036), 6790, "1080p Analog", 19),
    "metropolis": ("Metropolis (1927) [1080p].mkv", (1920, 1080), (1440, 1080), 8930, "1080p Analog", 19),
    "friday": ("His Girl Friday (1940) [1080p].mkv", (1920, 1080), (1440, 1080), 5523, "1080p Analog", 19),
    "general": ("The General (1926) [4K].mkv", (3840, 2160), (2880, 2160), 4722, "4K Analog", 19),
    "stranger": ("The Stranger (1946) [1080p].mkv", (1920, 1080), (1440, 1080), 5706, "1080p Analog", 19),
}

# Video encoder of a movie's job (default x265 10-bit on the CPU); a graphics card job goes to the card's own slots
MOVIE_ENCODER = {"spring": "nvenc_h265_10bit", "charge": "nvenc_h265_10bit", "wingit": "qsv_h265_10bit"}
ENCODER_SPEED = {"nvenc": "slow", "qsv": "quality", "vce": "quality"}     # encoder preset in the queue

# movie, worker, progress % when the screenshots are taken, fps, video bitrate in kb/s, source GB,
# fps of a subtitle scan that HandBrake runs first (step 1 of 2, then the encode at `fps`; 0 = no scan)
RUNNING = [
    ("sintel", "Render-Node", 63.7, 8.1, 61000, 21.4, 0),
    ("spring", "Gaming-PC", 41.0, 94.0, 52000, 12.3, 0),          # NVIDIA, next to the CPU job of Gaming-PC
    ("cosmos", "Office-Laptop", 23.0, 11.5, 29000, 7.6, 0),       # through the HTTP relay
    ("tos", "Gaming-PC", 64.0, 7.0, 58000, 18.9, 176.0),          # Foreign Audio Search first
    ("ed", "Mini-Server", 79.0, 14.6, 18000, 4.1, 0),
    ("wingit", "Mini-Server", 52.0, 156.0, 16000, 1.6, 0),        # Intel Quick Sync
]
# movie, source GB, fps, video bitrate in kb/s (used when a worker takes the job in the GIF)
WAITING = [("sprite", 16.5, 7.2, 56000), ("night", 61.2, 7.6, 71000), ("charade", 31.4, 14.2, 34000), ("charge", 6.1, 98.0, 54000),
           ("metropolis", 36.8, 15.1, 32000), ("friday", 24.9, 15.4, 33000), ("general", 48.3, 7.9, 69000), ("stranger", 22.7, 15.2, 31000),
           ("llamadrama", 0.7, 15.8, 15000)]
# movie, worker, source GB, output GB, encoding time s, video kb/s in, out, finished minutes ago
COMPLETED = [
    ("bbb", "Render-Node", 9.8, 2.6, 1810, 132000, 33500, 610),
    ("dillama", "Mini-Server", 0.8, 0.21, 290, 41000, 10600, 560),
    ("agent", "Gaming-PC", 5.3, 1.4, 1020, 180000, 47000, 470),
    ("glass", "Mini-Server", 1.2, 0.31, 380, 49000, 12400, 400),
    ("hero", "Render-Node", 4.9, 1.6, 980, 162000, 52000, 300),
    ("llamigos", "Office-Laptop", 0.9, 0.24, 330, 47000, 12500, 210),
    ("coffee", "Gaming-PC", 3.6, 0.95, 760, 153000, 40000, 120),
    ("dweebs", "Mini-Server", 0.4, 0.11, 140, 51000, 14000, 45),
]


# Prepare tab: sources in Inputs (file, source WxH, black bars top + bottom, length s, GB, HDR, audio, subtitles). Three of
# them are also in the queue or finished and one has another version there, so the list shows every state; the rest is new.
# Audio: language, codec, channels.
PREP_SOURCES = [
    ("Sintel (2010) [4K].mkv", (4096, 1744), 0, 888, 21.4, False, (("eng", "truehd", 8), ("eng", "ac3", 6)), ("eng", "ger", "spa")),
    ("Charade (1963) [1080p].mkv", (1920, 1080), 22, 6790, 31.4, False, (("eng", "dts", 2), ("ger", "ac3", 2)), ("eng", "ger")),
    ("Big Buck Bunny (2008) [4K].mkv", (3840, 2160), 0, 596, 9.8, False, (("eng", "ac3", 6),), ()),
    ("Tears of Steel (2012) [1080p].mkv", (1920, 1080), 111, 734, 5.2, False, (("eng", "dts", 6), ("ger", "ac3", 6)), ("eng", "ger", "fre")),
    ("Nosferatu (1922) [1080p].mkv", (1920, 1080), 0, 5671, 27.6, False, (("ger", "dts", 6), ("eng", "ac3", 2)), ("eng", "ger")),
    ("Scarlet Street (1945) [1080p].mkv", (1920, 1080), 0, 6122, 29.3, False, (("eng", "flac", 2),), ("eng", "fre")),
    ("Detour (1945) [4K].mkv", (3840, 2160), 0, 4128, 44.1, False, (("eng", "flac", 2), ("eng", "ac3", 2)), ("eng",)),
    ("Project Gold (2024) [4K HDR].mkv", (3840, 2160), 276, 426, 11.8, True, (("eng", "truehd", 8), ("eng", "ac3", 6)), ("eng", "spa")),
    ("The Hitch-Hiker (1953) [1080p].mkv", (1920, 1080), 0, 4252, 21.9, False, (("eng", "dts", 2),), ("eng",)),
]
# codec → HandBrake codec number, name in the track description, profile in ffprobe, kb/s
PREP_CODECS = {"ac3": (0x800, "AC3", "", 448), "dts": (0x2000, "DTS", "DTS", 1509), "truehd": (0x2000000, "TrueHD", "", 3200),
               "flac": (0x100000, "FLAC", "", 900)}
PREP_LANGS = {"eng": "English", "ger": "Deutsch", "fre": "Français", "spa": "Español"}


def _prep_scan(src) -> dict:
    """What HandBrakeCLI --scan --json and ffprobe would say about a demo source (the fields the Manager reads)."""
    fname, (w, h), bars, length, gb, hdr, audio, subs = src
    dur = {"Hours": length // 3600, "Minutes": length % 3600 // 60, "Seconds": length % 60, "Ticks": length * 90000}
    crop = [bars, bars, 0, 0]
    lay = {8: "7.1", 6: "5.1(side)", 2: "stereo"}
    al, sl, streams = [], [], []
    streams.append({"index": 0, "codec_type": "video", "codec_name": "hevc" if hdr else "h264", "width": w, "height": h,
                    "pix_fmt": "yuv420p10le" if hdr else "yuv420p", "avg_frame_rate": "24/1", "field_order": "progressive",
                    "color_transfer": "smpte2084" if hdr else "bt709", "disposition": {"default": 1}, "tags": {}})
    for i, (lang, codec, ch) in enumerate(audio, 1):
        num, label, prof, kbps = PREP_CODECS[codec]
        chs = {8: "7.1", 6: "5.1", 2: "2.0"}[ch]
        al.append({"Attributes": {k: k == "Default" and i == 1 for k in ("AltCommentary", "Commentary", "Default", "Normal", "Secondary", "VisuallyImpaired")},
                   "BitRate": kbps * 1000, "ChannelCount": ch, "ChannelLayout": lay[ch], "Codec": num, "CodecName": codec,
                   "CodecParam": 0, "Description": f"{PREP_LANGS[lang]} ({label}, {chs} ch, {kbps} kbps)", "LFECount": int(ch > 2),
                   "Language": PREP_LANGS[lang], "LanguageCode": lang, "SampleRate": 48000, "TrackNumber": i})
        streams.append({"index": i, "codec_type": "audio", "codec_name": codec, "profile": prof, "channels": ch, "channel_layout": lay[ch],
                        "disposition": {"default": int(i == 1)}, "tags": {"language": lang}})
    for i, lang in enumerate(subs, 1):
        sl.append({"Attributes": {k: False for k in ("4By3", "Children", "ClosedCaption", "Commentary", "Default", "Forced", "Large",
                                                     "Letterbox", "Normal", "PanScan", "Wide")},
                   "Format": "text", "Language": f"{PREP_LANGS[lang]} (UTF-8)", "LanguageCode": lang, "Source": 3, "SourceName": "UTF-8",
                   "TrackNumber": i})
        streams.append({"index": len(audio) + i, "codec_type": "subtitle", "codec_name": "subrip", "disposition": {}, "tags": {"language": lang}})
    prim, trc, mat = (9, 16, 9) if hdr else (1, 1, 1)
    title = {"AngleCount": 1, "AudioList": al, "ChapterList": [{"Duration": dur, "Name": ""}],
             "Color": {"BitDepth": 10 if hdr else 8, "ChromaLocation": 1, "ChromaSubsampling": "4:2:0", "Format": 0, "Matrix": mat,
                       "Primary": prim, "Range": 1, "Transfer": trc},
             "Container": "matroska,webm", "Crop": crop, "LooseCrop": crop, "Duration": dur,
             "FrameRate": {"Den": 1125000, "Num": 27000000}, "Geometry": {"Width": w, "Height": h, "PAR": {"Num": 1, "Den": 1}},
             "Index": 1, "InterlaceDetected": False, "KeepDuplicateTitles": False, "Metadata": {}, "Multiview": 0,
             "Name": fname[:-4], "Path": fname, "Playlist": -1, "SubtitleList": sl, "Type": 3, "VideoCodec": "hevc" if hdr else "h264"}
    if hdr:
        title["MasteringDisplayColorVolume"] = {"HasPrimaries": True, "HasLuminance": True}
    probe = {"streams": streams, "chapters": [], "format": {"format_name": "matroska,webm", "duration": f"{length}.000000",
                                                             "bit_rate": str(int(gb * GB * 8 / length))}}
    return {"scan": {"MainFeature": 0, "TitleList": [title]}, "probe": probe}


# Placeholder of HandBrakeCLI / ffprobe on the demo Manager: prints its version, or the prepared answer for a demo source
_DEMO_TOOL = '''#!{python}
# HB Cluster README demo: placeholder, prints prepared answers (nothing is scanned or encoded)
import json, os, sys
a = sys.argv[1:]
if a and a[0] in ("--version", "-version"):
    print({ver!r}); sys.exit(0)
src = a[a.index("-i") + 1] if "-i" in a else ""
rec = json.load(open({data!r}, encoding="utf-8")).get(os.path.basename(src))
if not rec:
    sys.exit(1)
if "--scan" in a:
    print("JSON Title Set: " + json.dumps(rec["scan"], indent=1))
elif "-show_streams" in a:
    print(json.dumps(rec["probe"]))
else:
    print("{{}}")
sys.exit(0)
'''


def _encoder(key: str) -> str:
    return MOVIE_ENCODER.get(key, "x265_10bit")


def _encoder_device(enc: str) -> str:
    """nvidia / intel / amd for a graphics card encoder, "" for the CPU."""
    return {"nvenc": "nvidia", "qsv": "intel", "vce": "amd"}.get(enc.split("_")[0], "")


def _hb_queue_item(key: str) -> dict:
    """One item of a HandBrake queue export (.json), as the HandBrake GUI writes it."""
    fname, (sw, sh), (ow, oh), length, preset, rf = MOVIES[key]
    crop_tb = max(0, (sh * ow // sw - oh) // 2) if sw == ow else 0
    enc = _encoder(key)
    return {
        "Job": {
            "Source": {"Path": f"/inputs/{fname}", "Title": 1, "Range": {"Type": "chapter", "Start": 1, "End": 1}},
            "Destination": {"File": f"/outputs/{fname}", "Mux": "mkv"},
            "PAR": {"Num": 1, "Den": 1},
            "Video": {"Encoder": enc, "Quality": rf, "Preset": ENCODER_SPEED.get(enc.split("_")[0], "slow"),
                      "Profile": "main10"},
            "Audio": {"AudioList": [{"Track": 0, "Encoder": "copy"}, {"Track": 1, "Encoder": "copy"}]},
            "Subtitle": {"SubtitleList": [{"Track": 0}, {"Track": 1}, {"Track": 2}]},
            "Filters": {"FilterList": [{"ID": 11, "Settings": {"crop-top": crop_tb, "crop-bottom": crop_tb,
                                                               "crop-left": 0, "crop-right": 0, "width": ow, "height": oh}}]},
        },
        "Title": {"Path": f"/inputs/{fname}", "Geometry": {"Width": sw, "Height": sh},
                  "Duration": {"Hours": length // 3600, "Minutes": length % 3600 // 60, "Seconds": length % 60}},
        "uiSettings": {"PresetFullName": f"Custom Presets/{preset}", "PresetName": preset},
    }


def _release_version() -> str:
    v = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
    return v.split("-dev")[0]


class DemoCluster:
    def __init__(self, python: str, port: int, vendor: Path, keep: bool = False):
        import tempfile
        self.python, self.port, self.vendor, self.keep = python, port, vendor, keep
        self.base = Path(tempfile.mkdtemp(prefix="hb-demo-"))
        self.url = f"http://127.0.0.1:{port}"
        self.proc = None
        self.jobs = {}            # movie key -> job id
        self.running = []         # dicts with live state of the simulated encodes
        self.waiting = []
        self.speed = 1.0          # simulated time factor (GIF = time-lapse)
        self.max_rate = 0.0       # GIF: at most this many % per second (fast graphics card jobs stay visible)
        self.gpu_test_ts = 0
        self.md5 = {}
        self._stop = False
        self._thread = None
        self._lock = None

    # -- HTTP ----------------------------------------------------------------------------------------------------
    def api(self, method: str, path: str, payload=None, raw: bytes | None = None, ctype: str = "application/json"):
        import json
        import urllib.request
        data = raw if raw is not None else (json.dumps(payload).encode() if payload is not None else None)
        req = urllib.request.Request(self.url + path, data=data, method=method)
        if data is not None:
            req.add_header("Content-Type", ctype)
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(req, timeout=20) as r:
            body = r.read()
        return json.loads(body) if body else {}

    def import_queue(self, keys):
        import json
        body = json.dumps([_hb_queue_item(k) for k in keys]).encode()
        bnd = "----hbdemo7d1f"
        raw = (f"--{bnd}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"queue.json\"\r\n"
               f"Content-Type: application/json\r\n\r\n").encode() + body + f"\r\n--{bnd}--\r\n".encode()
        self.api("POST", "/api/v2/jobs/import", raw=raw, ctype=f"multipart/form-data; boundary={bnd}")
        st = self.api("GET", "/api/v2/state")
        by_name = {}
        for j in (st.get("queue") or []) + (st.get("active_jobs") or []) + (st.get("jobs") or []):
            if isinstance(j, dict) and j.get("original_filename"):
                by_name[j["original_filename"]] = j["id"]
        for k in keys:
            jid = by_name.get(MOVIES[k][0])
            if jid is None:
                raise RuntimeError(f"imported job not found in state: {MOVIES[k][0]}")
            self.jobs[k] = jid

    # -- Manager -------------------------------------------------------------------------------------------------
    def start(self):
        import hashlib
        import json
        import shutil
        import subprocess
        import time
        app = self.base / "app"
        shutil.copytree(ROOT, app, ignore_dangling_symlinks=True, ignore=shutil.ignore_patterns(
            ".git", "node_modules", "__pycache__", "docs", "Claude outputs", "data", "binaries", "*.db",
            "manager_config.json"))
        (app / "static" / "vendor").mkdir(parents=True, exist_ok=True)
        for f in ("vue.global.prod.js", "Sortable.min.js", "hb-tailwind.css"):
            shutil.copy2(self.vendor / f, app / "static" / "vendor" / f)
        version = _release_version()
        (app / "VERSION").write_text(version + "\n", encoding="utf-8")
        self.version = version
        data, inputs, outputs = self.base / "data", self.base / "inputs", self.base / "outputs"
        for d in (data, inputs, outputs):
            d.mkdir(parents=True, exist_ok=True)
        # Central tools: placeholders installed as the tool set of this version (toolset.json), with the state file
        # the Manager keeps for a downloaded and verified set – so it does not try to download it. They have the size
        # of the real tools; the Linux ones are small shell scripts that only print their version (the Manager tries
        # its own tools once), nothing is encoded.
        ts = _toolset_meta()
        ver_line = {"hbcli": f"HandBrake {TOOL_VERSIONS['hbcli']}", "ffmpeg": f"ffmpeg version {TOOL_VERSIONS['ffmpeg']}",
                    "ffprobe": f"ffprobe version {TOOL_VERSIONS['ffprobe']}",
                    "mkvmerge": f"mkvmerge v{TOOL_VERSIONS['mkvmerge']}",
                    "mkvpropedit": f"mkvpropedit v{TOOL_VERSIONS['mkvpropedit']}", "7z": f"7-Zip (z) {TOOL_VERSIONS['7z']}"}
        names = {"linux": {"hbcli": "HandBrakeCLI", "ffmpeg": "ffmpeg", "ffprobe": "ffprobe", "mkvpropedit": "mkvpropedit",
                           "mkvmerge": "mkvmerge", "7z": "7zz"},
                 "windows": {"hbcli": "HandBrakeCLI.exe", "ffmpeg": "ffmpeg.exe", "ffprobe": "ffprobe.exe",
                             "mkvpropedit": "mkvpropedit.exe", "mkvmerge": "mkvmerge.exe", "7z": "7z.exe", "7z_dll": "7z.dll"}}
        platforms = {}
        for os_t, tools in names.items():
            (data / "binaries" / os_t).mkdir(parents=True, exist_ok=True)
            files = {}
            sizes = ((ts.get("platforms") or {}).get(os_t) or {}).get("files") or {}
            for tool, fn in tools.items():
                if os_t == "linux" and tool in ver_line:
                    head = (f"#!/bin/sh\n# HB Cluster README demo: placeholder of {fn}\n"
                            f"case \"$1\" in --version|-version|i) echo \"{ver_line[tool]}\"; exit 0 ;; esac\nexit 1\n")
                else:
                    head = f"HB Cluster README demo: placeholder of {os_t}/{fn}\n"
                if os_t == "linux" and tool in ("hbcli", "ffprobe"):
                    head = _DEMO_TOOL.format(python=self.python, ver=ver_line[tool], data=str(self.base / "sources.json"))
                size = int((sizes.get(tool) or {}).get("size") or 0)
                blob = head.encode().ljust(max(size, 20000), b"\n")
                path = data / "binaries" / os_t / fn
                path.write_bytes(blob)
                path.chmod(0o755)
                self.md5[(os_t, tool)] = hashlib.md5(blob).hexdigest()
                files[fn] = {"sha256": hashlib.sha256(blob).hexdigest(), "size": len(blob),
                             "mtime_ns": path.stat().st_mtime_ns}
            if ts:
                platforms[os_t] = {"set": ts["set"], "source": "image", "verified": True,
                                   "installed_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                                   "versions": {k: str(ts["versions"].get(k) or "")
                                                for k in ("handbrake", "ffmpeg", "mkvtoolnix", "7zip")},
                                   "files": files}
        if ts:
            state = {"version": 1, "active": ts, "source": "image", "pinned": False, "platforms": platforms,
                     "github": {"checked_at": 0, "newest": "", "newest_meta": None, "error": "", "attempt_at": 0}}
            (data / "binaries" / "toolset_state.json").write_text(json.dumps(state, indent=2), encoding="utf-8")
        # sources for the Prepare tab: empty files of the right size (sparse, they take no space)
        (self.base / "sources.json").write_text(json.dumps({x[0]: _prep_scan(x) for x in PREP_SOURCES}), encoding="utf-8")
        for x in PREP_SOURCES:
            with open(inputs / x[0], "wb") as f:
                f.truncate(int(x[4] * GB))
        # Settings live in the data folder (2.15); tips and "what's new" already seen, no automatic updates
        cfg = {
            "ui_lang": "en", "onboarding_done": True, "auto_update_binaries": False, "auto_update_cluster": False, "smart_queue": "on",
            "ui_prefs": {"tips_seen": ["queue_add", "workers_stop", "history_menu", "monitoring_ip"],
                         "changelog_seen": version, "logo_motion": "on"},
        }
        (data / "manager_config.json").write_text(json.dumps(cfg, indent=2), encoding="utf-8")
        env = dict(os.environ)
        env.update({
            "HB_DATA_DIR": str(data), "INPUTS_DIR": str(inputs), "OUTPUTS_DIR": str(outputs), "TZ": "UTC",
            # no network: update checks fail at once instead of reaching GitHub / GHCR
            "HTTP_PROXY": "http://127.0.0.1:9", "HTTPS_PROXY": "http://127.0.0.1:9",
            "http_proxy": "http://127.0.0.1:9", "https_proxy": "http://127.0.0.1:9", "NO_PROXY": "127.0.0.1,localhost",
            "no_proxy": "127.0.0.1,localhost", "HB_UPDATE_CHANNEL": "",
        })
        self.log = open(self.base / "manager.log", "wb")
        self.proc = subprocess.Popen(
            [self.python, "-m", "uvicorn", "main:fastapi_app", "--host", "127.0.0.1", "--port", str(self.port),
             "--log-level", "warning"], cwd=app, env=env, stdout=self.log, stderr=subprocess.STDOUT)
        t0 = time.time()
        while time.time() - t0 < 120:
            if self.proc.poll() is not None:
                raise RuntimeError(f"Manager exited, see {self.base / 'manager.log'}")
            try:
                if self.api("GET", "/api/v2/state").get("version"):
                    return
            except Exception:
                time.sleep(1)
        raise RuntimeError("Manager did not start in 120 s")

    def stop(self):
        import shutil
        self._stop = True
        if self._thread:
            self._thread.join(timeout=10)
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=15)
            except Exception:
                self.proc.kill()
        try:
            self.log.close()
        except Exception:
            pass
        if not self.keep:
            shutil.rmtree(self.base, ignore_errors=True)

    # -- simulated workers ---------------------------------------------------------------------------------------
    def _gpu_busy(self, w: dict) -> bool:
        g = DEMO_GPUS.get(w["name"])
        return bool(g) and any(r["worker"] == w["name"] and _encoder_device(_encoder(r["key"])) == g["vendor"]
                               for r in self.running)

    def gpu_probe(self, w: dict) -> dict:
        """Result of the worker's graphics card test (diag.gpu): the card and the encoders that passed."""
        g = DEMO_GPUS.get(w["name"])
        if not g:
            return {"v": 1, "state": "no_gpu", "ts": self.gpu_test_ts, "devices": [], "encoders": {}}
        dev = {"vendor": g["vendor"], "name": g["name"], "driver": g["driver"], "id": "", "access": True, "pci": g["pci"]}
        return {"v": 1, "state": "ok", "ts": self.gpu_test_ts, "devices": [dev],
                "encoders": {e: {"ok": True} for e in g["enc"]}}

    def gpu_load(self, w: dict) -> list:
        """Graphics card load (telemetry.gpu): the whole card and the share of HB Cluster jobs."""
        import random
        g = DEMO_GPUS.get(w["name"])
        if not g:
            return []
        busy = self._gpu_busy(w)
        util = random.uniform(58.0, 66.0) if busy else random.uniform(1.0, 4.0)
        ent = {"vendor": g["vendor"], "name": g["name"], "util": round(util, 1),
               "hb": round(max(0.0, util - random.uniform(1.0, 3.0)), 1) if busy else 0.0}
        if busy:
            ent["enc"] = round(util, 1)
        if g["mem"]:
            ent["mem_total_gb"] = g["mem"]
            ent["mem_used_gb"] = round((2.7 if busy else 0.4) + random.uniform(-0.1, 0.1), 2)
        return [ent]

    def telemetry(self, w: dict, busy: bool = True) -> dict:
        import random
        os_t = "linux" if w["os"] == "linux" else "windows"
        load = (w["load"] + random.uniform(-2.2, 2.2)) if busy else random.uniform(2, 6)
        load = max(1.0, min(99.6, load))
        thr = w["threads"]
        if w["power"] == "ECO":
            mode = f"ECO ({max(1, thr - 2)}/{thr}t)"
        else:
            mode = f"FULL ({thr}/{thr}t)"
        nas = w["name"] not in RELAY_WORKERS
        diag = {
            "os": "Linux (Docker)" if os_t == "linux" else "Windows 11 Pro 24H2",
            "host_os": "Ubuntu 24.04 LTS" if os_t == "linux" else "", "arch": "amd64",
            "net": {"route_ip": w["ip"], "ips": [w["ip"]]},
            "cpu_model": w["cpu"], "is_hybrid_cpu": False, "e_core_count": 0, "cpu_topology": {}, "custom_cores": [],
            "hb_version": TOOL_VERSIONS["hbcli"], "hb_source": "manager", "hb_md5": self.md5[(os_t, "hbcli")],
            "x265_version": "4.4",
            "ffmpeg_ok": True, "ffmpeg_version": TOOL_VERSIONS["ffmpeg"], "ffmpeg_source": "manager",
            "ffmpeg_md5": self.md5[(os_t, "ffmpeg")],
            "ffprobe_ok": True, "ffprobe_md5": self.md5[(os_t, "ffprobe")],
            "mkvpropedit_ok": True, "mkvpropedit_md5": self.md5[(os_t, "mkvpropedit")],
            "mkvmerge_ok": True, "mkvmerge_md5": self.md5[(os_t, "mkvmerge")], "mkv_version": TOOL_VERSIONS["mkvmerge"],
            "sevenzip_ok": True, "sevenzip_version": TOOL_VERSIONS["7z"], "sevenzip_md5": self.md5[(os_t, "7z")],
            "inputs_ok": nas, "outputs_ok": nas, "nas_dl_ok": nas, "nas_out_ok": nas,
            "temp_free_gb": {"Gaming-PC": 1612.4, "Render-Node": 812.6, "Office-Laptop": 241.7, "Mini-Server": 418.3}[w["name"]],
            "gpu": self.gpu_probe(w),
        }
        hb_ram = 3.4 if busy else 0.0
        return {
            "cpu_total": round(load, 1), "cpu_hb": round(max(0.0, load - random.uniform(1.5, 3.5)) if busy else 0.0, 1),
            "cores": thr, "cores_total": thr,
            "ram_used_gb": round(w["ram_used"] + random.uniform(-0.3, 0.3), 1), "ram_total_gb": float(w["ram"]),
            "ram_hb_gb": hb_ram, "power_mode_active": mode, "diag": diag, "gpu": self.gpu_load(w),
        }

    def ping_all(self):
        for w in DEMO_WORKERS:
            busy = any(r["worker"] == w["name"] for r in self.running)
            self.api("POST", "/api/workers/ping", {"worker_name": w["name"], "version": self.version,
                                                    "telemetry": self.telemetry(w, busy), "storage_ok": True})

    def ask_all(self):
        """Ask for a job like a real worker does every few seconds (the smart queue plans only with workers that ask). The
        Manager answers with a job when a slot is free, and the worker "encodes" it from then on."""
        import json
        import urllib.parse
        for w in DEMO_WORKERS:
            mine = [r for r in self.running if r["worker"] == w["name"]]
            q = {"worker_name": w["name"], "version": self.version, "running": json.dumps([self.jobs[r["key"]] for r in mine]), "held": "[]",
                 "telemetry": json.dumps(self.telemetry(w, bool(mine))), "storage_ok": "true"}
            jid = (self.api("GET", "/api/jobs/next?" + urllib.parse.urlencode(q)) or {}).get("job_id")
            item = next((x for x in self.waiting if jid and self.jobs[x[0]] == jid), None)
            if item:
                key, src_gb, fps, kbps = item
                self.waiting.remove(item)
                r = {"key": key, "worker": w["name"], "progress": 0.3, "fps": fps, "base_fps": fps, "enc_fps": fps, "kbps": kbps,
                     "src_gb": src_gb, "hold": False}
                self.running.append(r)
                self.send_progress(r)

    def send_progress(self, r: dict):
        w = next(x for x in DEMO_WORKERS if x["name"] == r["worker"])
        length = MOVIES[r["key"]][3]
        frames = length * 24.0
        done = frames * r["progress"] / 100.0
        r["fps_avg"] = r["fps"] * 0.97
        elapsed = int(done / max(0.1, r["fps_avg"]))
        eta = int((frames - done) / max(0.1, r["fps"]))
        src = int(r["src_gb"] * GB)
        self.api("POST", f"/api/jobs/{self.jobs[r['key']]}/progress", {
            "progress": round(r["progress"], 1), "worker_name": w["name"], "version": self.version,
            "telemetry": self.telemetry(w, True), "fps_current": r["fps"], "fps_avg": round(r["fps_avg"], 1),
            "speed_mbps": 0.0, "elapsed_sec": elapsed, "eta_sec": eta, "src_size_bytes": src,
            "transferred_bytes": int(src * r["progress"] / 100.0), "v_bitrate_in_kbps": r["kbps"],
            "a_bitrate_in_kbps": 1509, "is_net_fallback": False, "premux_status": "OFF", "hb_task": r.get("step")})

    def seed(self, warmup: int = 0):
        import random
        import sqlite3
        import datetime
        import time
        random.seed(7)
        self.gpu_test_ts = int(time.time()) - 26 * 3600     # graphics card test: yesterday
        self.ping_all()
        for w in DEMO_WORKERS:
            self.api("POST", f"/api/v2/workers/{w['name']}/policy", {
                "max_slots": w["slots"], "power_mode": w["power"], "prioritize_4k": w["prio4k"],
                "allow_4k": w["slots"] >= 4, "is_enabled": True, "gpu_slots": 1})
        # history: imported, taken by a worker and finished
        self.import_queue([c[0] for c in COMPLETED])
        for key, wname, src_gb, out_gb, enc_s, kin, kout, _ in COMPLETED:
            jid = self.jobs[key]
            self.api("POST", f"/api/jobs/{jid}/progress", {"progress": 1.0, "worker_name": wname, "version": self.version,
                                                           "fps_current": 9.0, "v_bitrate_in_kbps": kin})
            self.api("POST", f"/api/jobs/{jid}/complete", {
                "worker_name": wname, "version": self.version, "src_size_bytes": int(src_gb * GB),
                "out_size_bytes": int(out_gb * GB), "duration_sec": enc_s, "v_bitrate_in_kbps": kin,
                "a_bitrate_in_kbps": 1509, "v_bitrate_out_kbps": kout, "a_bitrate_out_kbps": 1509,
                "mkv_stats_written": True, "subs_status": "OK", "final_dest_path": f"/outputs/{MOVIES[key][0]}"})
        db = sqlite3.connect(str(self.base / "data" / "cluster.db"), timeout=30)
        now = datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)
        for key, *_rest in COMPLETED:
            ago = _rest[-1]
            db.execute("UPDATE jobs SET completed_at=?, created_at=? WHERE id=?",
                       ((now - datetime.timedelta(minutes=ago)).strftime("%Y-%m-%d %H:%M:%S.%f"),
                        (now - datetime.timedelta(minutes=ago + 40)).strftime("%Y-%m-%d %H:%M:%S.%f"), self.jobs[key]))
        db.commit()
        db.close()
        # queue: CPU and graphics card encodes running (every slot taken except the AMD card), a few waiting
        self.import_queue([r[0] for r in RUNNING] + [w[0] for w in WAITING])
        for key, wname, prog, fps, kbps, src_gb, scan_fps in RUNNING:
            cur = scan_fps or fps
            adv = 100.0 * cur * warmup / (MOVIES[key][3] * 24.0)
            # reaches `prog` after the warm-up; a job too fast for that (graphics card, subtitle scan) waits instead
            hold = prog - adv < 1.0
            r = {"key": key, "worker": wname, "progress": prog if hold else prog - adv, "fps": cur, "base_fps": cur,
                 "enc_fps": fps, "kbps": kbps, "src_gb": src_gb, "hold": hold}
            if scan_fps:
                r["step"] = {"n": 1, "of": 2, "kind": "scan"}
            self.running.append(r)
        self.waiting = list(WAITING)
        for r in self.running:
            self.send_progress(r)

    def seed_prepare(self):
        """Prepare tab: add the sources and wait until every one of them has its job."""
        import time
        self.api("POST", "/api/v2/prep/add", {"paths": [x[0] for x in PREP_SOURCES], "recursive": False})
        t0 = time.time()
        while time.time() - t0 < 60:
            st = [x.get("status") for x in self.api("GET", "/api/v2/prep/sources").get("items") or []]
            if len(st) == len(PREP_SOURCES) and not [x for x in st if x not in ("ready", "error")]:
                return
            time.sleep(1)
        print("  Prepare: sources not ready:", st)

    def finish(self, r: dict):
        """Encode done: report it like a worker does. The worker asks for its next job by itself (ask_all)."""
        length = MOVIES[r["key"]][3]
        src = int(r["src_gb"] * GB)
        self.api("POST", f"/api/jobs/{self.jobs[r['key']]}/complete", {
            "worker_name": r["worker"], "version": self.version, "src_size_bytes": src, "out_size_bytes": int(src * 0.27),
            "duration_sec": int(length * 24.0 / max(0.5, r["enc_fps"])), "v_bitrate_in_kbps": r["kbps"],
            "a_bitrate_in_kbps": 1509, "v_bitrate_out_kbps": int(r["kbps"] * 0.27), "a_bitrate_out_kbps": 1509,
            "mkv_stats_written": True, "subs_status": "OK", "final_dest_path": f"/outputs/{MOVIES[r['key']][0]}"})
        self.running.remove(r)

    def _loop(self):
        import random
        import time
        last = time.time()
        while not self._stop:
            time.sleep(1.0)
            now = time.time()
            dt, last = now - last, now
            try:
                for r in list(self.running):
                    length = MOVIES[r["key"]][3]
                    r["fps"] = round(max(0.5, r["base_fps"] + random.uniform(-0.4, 0.4)), 1)
                    if not r["hold"]:
                        inc = 100.0 * r["fps"] * dt * self.speed / (length * 24.0)
                        if self.max_rate:
                            inc = min(inc, self.max_rate * dt)
                        r["progress"] += inc
                    if r["progress"] >= 100.0 and r.get("step") and r["step"]["n"] < r["step"]["of"]:
                        # subtitle scan done: HandBrake starts the encode, the bar starts again from zero
                        r["step"] = {"n": r["step"]["n"] + 1, "of": r["step"]["of"], "kind": "encode"}
                        r["progress"], r["fps"], r["base_fps"] = 0.3, r["enc_fps"], r["enc_fps"]
                        self.send_progress(r)
                    elif r["progress"] >= 100.0:
                        self.finish(r)
                    else:
                        self.send_progress(r)
                self.ping_all()
                self.ask_all()
            except Exception as e:      # a busy Manager only delays the next tick
                print("  tick failed:", e)

    def release(self, max_rate: float = 0.0):
        """Time-lapse for the GIF: jobs that waited during the warm-up run too; max_rate caps % per second."""
        self.max_rate = max_rate
        for r in self.running:
            r["hold"] = False

    def run_background(self):
        import threading
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()


def _find_vendor(arg: str = "") -> Path:
    for cand in ([Path(arg)] if arg else []) + [ROOT / "static" / "vendor"]:
        if (cand / "vue.global.prod.js").is_file() and (cand / "hb-tailwind.css").is_file():
            return cand
    raise SystemExit("static/vendor is missing – build it first: npm ci && node web/build-vendor.js "
                     "(or pass --vendor <folder>)")


def _shoot(page, url: str, out: Path, wait_ms: int = 2500, prep=None):
    from PIL import Image
    page.goto(url)
    page.wait_for_timeout(wait_ms)
    if prep:
        prep(page)
    page.screenshot(path=str(out))
    # 256 colours are plenty for the dark UI and make the files ~7x smaller
    im = Image.open(out).convert("RGB")
    im.quantize(colors=256, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE).save(out, optimize=True)
    print("wrote", out, f"({out.stat().st_size // 1024} kB)")


def _open_plan(page):
    """Queue: switch to the timeline of the smart queue."""
    page.locator('[data-queue-view="plan"]').click()
    page.wait_for_timeout(1500)


THEMES = ("dark", "light", "oled", "graphite", "contrast")


def _themes_strip(page, url: str, out: Path):
    """One picture of the queue cut into slanted strips, each in another color theme."""
    import io
    from PIL import Image, ImageDraw
    page.goto(url)
    page.wait_for_timeout(2500)
    shots = []
    for t in THEMES:
        page.evaluate("t => document.documentElement.setAttribute('data-theme', t)", t)
        page.wait_for_timeout(500)
        shots.append(Image.open(io.BytesIO(page.screenshot())).convert("RGB"))
    w, h = shots[0].size
    n, lean, line = len(shots), h // 5, max(2, w // 480)
    im = shots[0].copy()
    for i in range(1, n):
        x = w * i // n                                 # the strip starts here at half the height
        mask = Image.new("L", (w, h), 0)
        ImageDraw.Draw(mask).polygon([(x + lean, 0), (w * 2, 0), (w * 2, h), (x - lean, h)], fill=255)
        im.paste(shots[i], (0, 0), mask)
    d = ImageDraw.Draw(im)
    for i in range(1, n):
        x = w * i // n
        d.line([(x + lean, 0), (x - lean, h)], fill=(25, 224, 200), width=line)
    im.quantize(colors=256, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE).save(out, optimize=True)
    print("wrote", out, f"({out.stat().st_size // 1024} kB)")


def _open_tools_panel(page, base: str = ""):
    """Monitoring: unfold the tools row (tool set and versions of every platform, Manager mounts). The demo folders
    are shown as /inputs and /outputs, the paths a Manager in Docker has."""
    page.locator("button[aria-expanded]", has_text="Tools").first.click()
    page.wait_for_timeout(600)
    if base:
        page.evaluate("""(base) => { for (const el of document.querySelectorAll('span')) {
            if (!el.children.length && el.textContent.includes(base)) el.textContent = el.textContent.split(base).join(''); } }""",
                      base)


def cmd_screens(args) -> int:
    import time
    from playwright.sync_api import sync_playwright

    out = Path(args.out or OUT_DIR)
    out.mkdir(parents=True, exist_ok=True)
    demo = DemoCluster(args.python, args.port, _find_vendor(args.vendor), keep=args.keep)
    try:
        print("starting demo Manager in", demo.base)
        demo.start()
        demo.seed(args.warmup)
        demo.seed_prepare()
        demo.run_background()
        if args.warmup:
            print(f"warming up {args.warmup} s (fills the 5-minute CPU / RAM history)")
            time.sleep(args.warmup)
        with sync_playwright() as p:
            browser = _launch(p)
            only = set(args.only or [])
            if not only or "desktop" in only:
                pg = browser.new_page(viewport={"width": 1440, "height": 900}, device_scale_factor=2)
                pg.add_init_script("localStorage.setItem('hb_prep_intro_ok', '1')")
                _shoot(pg, demo.url + "/#prep", out / "prepare.png", wait_ms=4000)
                _shoot(pg, demo.url + "/#queue", out / "queue.png")
                _shoot(pg, demo.url + "/#queue", out / "plan.png", prep=_open_plan)
                pg.evaluate("localStorage.removeItem('hb_queue_view')")
                pg.set_viewport_size({"width": 1680, "height": 1050})
                _shoot(pg, demo.url + "/#workers", out / "workers.png")
                _shoot(pg, demo.url + "/#monitoring", out / "monitoring.png",
                       prep=lambda page: _open_tools_panel(page, str(demo.base)))
                pg.close()
            if not only or "mobile" in only:
                ctx = browser.new_context(viewport={"width": 390, "height": 844}, device_scale_factor=2,
                                          is_mobile=True, has_touch=True)
                pg = ctx.new_page()
                _shoot(pg, demo.url + "/#queue", out / "mobile.png")
                ctx.close()
            if not only or "themes" in only:
                pg = browser.new_page(viewport={"width": 1440, "height": 640}, device_scale_factor=2)
                _themes_strip(pg, demo.url + "/#queue", out / "themes.png")
                pg.close()
            if not only or "gif" in only:
                make_gif(browser, demo, out / "demo.gif", args)
            browser.close()
    finally:
        demo.stop()
        if args.keep:
            print("kept", demo.base)
    return 0


def make_gif(browser, demo: DemoCluster, target: Path, args):
    """Short tour: queue (time-lapse) → plan → workers → monitoring → queue; frames from the browser, GIF made by ffmpeg."""
    import shutil
    import subprocess
    import tempfile
    import time
    w, h = args.gif_size
    frames_dir = Path(tempfile.mkdtemp(prefix="hb-gif-"))
    pg = browser.new_page(viewport={"width": w, "height": h}, device_scale_factor=args.gif_scale)
    pg.goto(demo.url + "/#queue")
    pg.wait_for_timeout(2500)
    fps = args.gif_fps
    n = 0

    def grab(seconds: float, scroll_px: int = 0):
        """Frames for `seconds`; with scroll_px the page scrolls that far, evenly, in the middle 60 % of the time."""
        nonlocal n
        count = max(1, round(seconds * fps))
        a, b = int(count * 0.2), int(count * 0.8)
        step = scroll_px / max(1, b - a)
        for i in range(count):
            t0 = time.time()
            if scroll_px and a <= i < b:
                pg.evaluate(f"window.scrollBy(0, {step:.1f})")
            pg.screenshot(path=str(frames_dir / f"f{n:04d}.png"))
            n += 1
            time.sleep(max(0.0, 1.0 / fps - (time.time() - t0)))

    def go(tab: str):
        pg.evaluate(f"location.hash = '#{tab}'; window.scrollTo(0, 0)")
        pg.wait_for_timeout(300)

    demo.speed = args.gif_speed
    demo.release(args.gif_max_rate)
    try:
        grab(6.0, scroll_px=args.gif_scroll)
        _open_plan(pg)
        grab(3.0)
        pg.locator('[data-queue-view="list"]').click()
        go("workers")
        grab(3.0)
        go("monitoring")
        grab(5.0, scroll_px=args.gif_scroll)
        go("queue")
        grab(2.5)
    finally:
        demo.speed = 1.0
        pg.close()
    print(f"captured {n} frames")
    ff = shutil.which("ffmpeg")
    if not ff:
        raise SystemExit("ffmpeg not found (needed for the GIF)")
    out_w = int(w * args.gif_scale)
    vf = (f"fps={fps},scale={out_w}:-1:flags=lanczos,split[a][b];"
          f"[a]palettegen=max_colors=128:stats_mode=diff[p];[b][p]paletteuse=dither=none:diff_mode=rectangle")
    subprocess.run([ff, "-y", "-loglevel", "error", "-framerate", str(fps), "-i", str(frames_dir / "f%04d.png"),
                    "-vf", vf, "-loop", "0", str(target)], check=True)
    shutil.rmtree(frames_dir, ignore_errors=True)
    print("wrote", target, f"({target.stat().st_size / 1e6:.1f} MB)")


def cmd_diagram(args) -> int:
    from playwright.sync_api import sync_playwright

    out = Path(args.out or OUT_DIR)
    out.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        browser = _launch(p)
        page = browser.new_page(viewport={"width": 1440, "height": 500}, device_scale_factor=2)
        for lang, t in DIAGRAM_TEXT.items():
            page.set_content(diagram_html(lang))
            page.evaluate("document.fonts.ready")
            page.wait_for_timeout(150)
            page.screenshot(path=str(out / t["file"]), omit_background=True)
            print("wrote", out / t["file"])
        browser.close()
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    d = sub.add_parser("diagram", help="how-it-works diagram (EN + CS)")
    d.add_argument("--out", help="output folder (default docs/screenshots)")
    d.set_defaults(func=cmd_diagram)
    s = sub.add_parser("screens", help="UI screenshots + demo.gif from a demo cluster")
    s.add_argument("--out", help="output folder (default docs/screenshots)")
    s.add_argument("--python", default=sys.executable, help="Python with the Manager requirements (requirements.txt)")
    s.add_argument("--port", type=int, default=8399)
    s.add_argument("--vendor", default="", help="folder with the built web assets (default static/vendor)")
    s.add_argument("--warmup", type=int, default=300, help="seconds before the screenshots (CPU history), default 300")
    s.add_argument("--only", nargs="*", choices=("desktop", "mobile", "themes", "gif"), help="make only some of the images")
    s.add_argument("--gif-size", type=lambda v: tuple(int(x) for x in v.lower().split("x")), default=(1200, 900),
                   help="GIF viewport in CSS px, default 1200x900 (narrower, the tab bar scrolls sideways)")
    s.add_argument("--gif-scale", type=float, default=1.4, help="GIF pixel ratio, default 1.4")
    s.add_argument("--gif-fps", type=int, default=5)
    s.add_argument("--gif-speed", type=float, default=40.0, help="time-lapse factor of the encodes in the GIF")
    s.add_argument("--gif-max-rate", type=float, default=6.0,
                   help="in the GIF a job moves at most this many %% per second (graphics card jobs), 0 = no limit")
    s.add_argument("--gif-scroll", type=int, default=0,
                   help="scroll the queue and monitoring this far in the GIF (CSS px); "
                        "every scrolled frame makes the GIF much bigger")
    s.add_argument("--keep", action="store_true", help="keep the demo folder (Manager log, database)")
    s.set_defaults(func=cmd_screens)
    args = ap.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
