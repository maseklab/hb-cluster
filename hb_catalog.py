# ==============================================================================
# HB CLUSTER - KATALOG VOLEB HANDBRAKE PRO EDITOR ÚLOH (hb_catalog.py, 2.16)
# ==============================================================================
"""
Nabídky editoru úloh (Nové úlohy, 2.16.0-dev.3) a údaje, které potřebuje úloha ve tvaru fronty z HandBrake GUI.

Fronta z HandBrake GUI (Windows) nese u kodérů celé objekty – číslo kodeku libhb, kontejnery, zobrazovaný název.
Úloha založená ve webu musí mít stejný tvar, aby ji převodník workeru (build_hb_cmd_from_windows_json) četl stejně.
Čísla kodeků, kontejnery a zobrazované názvy odpovídají HandBrake 1.11.2 (libhb/handbrake/common.h, libhb/common.c,
libhb/param.c) – jsou to jen identifikátory a názvy voleb, žádný kód HandBrake. Seznamy, které se mezi verzemi mění
(kodéry, předvolby filtrů, ladění kodéru), bere Manager za běhu z HandBrakeCLI své sady nástrojů (hb_lists).

Modul nic nezapisuje a nic neimportuje z Manageru (testy ho načítají samostatně).
"""
import json
import os
import re
import subprocess
import sys
import threading

_WORKERS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "workers")
if _WORKERS_DIR not in sys.path:
    sys.path.insert(0, _WORKERS_DIR)
import tool_procs  # noqa: E402  (po vypršení času ukončí i program pod spouštěčem staticx, 2.18)

# --- kontejnery (libhb HB_MUX_*) ---
MUX_MP4 = 0x030000
MUX_MOV = 0x001000
MUX_MKV = 0x300000
MUX_AV_MKV = 0x200000
MUX_WEBM = 0x400000

# Fronta GUI: OutputFormat 0 = MP4, 1 = MOV, 2 = MKV, 3 = WebM (převodník čte stejně)
CONTAINERS = [
    {"id": 2, "short": "av_mkv", "name": "MKV", "mux": MUX_MKV, "ext": ".mkv"},
    {"id": 0, "short": "av_mp4", "name": "MP4", "mux": MUX_MP4, "ext": ".mp4"},
    {"id": 3, "short": "av_webm", "name": "WebM", "mux": MUX_WEBM, "ext": ".webm"},
]
CONTAINER_BY_ID = {c["id"]: c for c in CONTAINERS}
CONTAINER_BY_SHORT = {c["short"]: c for c in CONTAINERS}
# preset HandBrake: FileFormat "av_mkv" / "av_mp4" / "av_webm" (starší "mkv", "mp4")
_FILEFORMAT_ALIASES = {"mkv": "av_mkv", "mp4": "av_mp4", "m4v": "av_mp4", "webm": "av_webm", "mov": "av_mp4"}


def container_from_fileformat(ff) -> dict:
    s = str(ff or "av_mkv").replace("file", "").strip().lower()
    s = _FILEFORMAT_ALIASES.get(s, s)
    return CONTAINER_BY_SHORT.get(s) or CONTAINER_BY_SHORT["av_mkv"]


# --- audio kodeky (libhb HB_ACODEC_*) ---
AC_PASS = 0x40000000
AC_FFALAC, AC_FFALAC24, AC_LAME, AC_VORBIS, AC_AC3, AC_LPCM, AC_DCA = 0x80, 0x100, 0x200, 0x400, 0x800, 0x1000, 0x2000
AC_CA_AAC, AC_CA_HAAC, AC_FFAAC, AC_FFMPEG, AC_DCA_HD, AC_MP2, AC_MP3 = 0x4000, 0x8000, 0x10000, 0x20000, 0x40000, 0x08000000, 0x80000
AC_FFFLAC, AC_FFFLAC24, AC_FDK_AAC, AC_FDK_HAAC, AC_FFEAC3, AC_FFTRUEHD = 0x100000, 0x200000, 0x400000, 0x800000, 0x1000000, 0x2000000
AC_OPUS, AC_PCM, AC_FFPCM16, AC_FFPCM24 = 0x4000000, 0x10000000, 0x2, 0x4
AC_PASS_MASK = (AC_AC3 | AC_DCA | AC_DCA_HD | AC_FFAAC | AC_FFEAC3 | AC_FFALAC | AC_FFFLAC | AC_MP2 | AC_MP3 | AC_FFTRUEHD
                | AC_VORBIS | AC_OPUS | AC_PCM)
AC_AUTO_PASS = AC_PASS | AC_PASS_MASK

_M3 = MUX_MOV | MUX_MP4 | MUX_MKV
# (zobrazovaný název, krátký název, kodek, kontejnery, název kodeku v GUI, bezztrátový)
_AUDIO = [
    ("None", "none", 0x1, 0, "", False),
    ("AAC (avcodec)", "av_aac", AC_FFAAC, _M3, "AAC", False),
    ("AAC (FDK)", "fdk_aac", AC_FDK_AAC, _M3, "AAC", False),
    ("HE-AAC (FDK)", "fdk_haac", AC_FDK_HAAC, _M3, "HE-AAC", False),
    ("AAC Passthru", "copy:aac", AC_PASS | AC_FFAAC, _M3, "AAC", False),
    ("AC3", "ac3", AC_AC3, _M3, "AC3", False),
    ("AC3 Passthru", "copy:ac3", AC_PASS | AC_AC3, _M3, "AC3", False),
    ("E-AC3", "eac3", AC_FFEAC3, MUX_MOV | MUX_MP4 | MUX_AV_MKV, "E-AC3", False),
    ("E-AC3 Passthru", "copy:eac3", AC_PASS | AC_FFEAC3, MUX_MOV | MUX_MP4 | MUX_AV_MKV, "E-AC3", False),
    ("TrueHD", "truehd", AC_FFTRUEHD, MUX_MP4 | MUX_AV_MKV, "TrueHD", True),
    ("TrueHD Passthru", "copy:truehd", AC_PASS | AC_FFTRUEHD, MUX_MP4 | MUX_AV_MKV, "TrueHD", False),
    ("DTS Passthru", "copy:dts", AC_PASS | AC_DCA, MUX_MP4 | MUX_MKV, "DTS", False),
    ("DTS-HD Passthru", "copy:dtshd", AC_PASS | AC_DCA_HD, MUX_MP4 | MUX_MKV, "DTS-HD", False),
    ("MP2 Passthru", "copy:mp2", AC_PASS | AC_MP2, MUX_MKV, "MP2", False),
    ("MP3", "mp3", AC_LAME, _M3, "MP3", False),
    ("MP3 Passthru", "copy:mp3", AC_PASS | AC_MP3, _M3, "MP3", False),
    ("Opus", "opus", AC_OPUS, MUX_MP4 | MUX_WEBM | MUX_MKV, "Opus", False),
    ("Opus Passthru", "copy:opus", AC_PASS | AC_OPUS, MUX_MP4 | MUX_WEBM | MUX_MKV, "Opus", False),
    ("Vorbis", "vorbis", AC_VORBIS, MUX_WEBM | MUX_MKV, "Vorbis", False),
    ("Vorbis Passthru", "copy:vorbis", AC_PASS | AC_VORBIS, MUX_WEBM | MUX_MKV, "Vorbis", False),
    ("FLAC 16-bit", "flac16", AC_FFFLAC, MUX_MP4 | MUX_MKV, "FLAC", True),
    ("FLAC 24-bit", "flac24", AC_FFFLAC24, MUX_MP4 | MUX_MKV, "FLAC", True),
    ("FLAC Passthru", "copy:flac", AC_PASS | AC_FFFLAC, MUX_MP4 | MUX_MKV, "FLAC", True),
    ("ALAC 16-bit", "alac16", AC_FFALAC, _M3, "ALAC", True),
    ("ALAC 24-bit", "alac24", AC_FFALAC24, _M3, "ALAC", True),
    ("ALAC Passthru", "copy:alac", AC_PASS | AC_FFALAC, _M3, "ALAC", True),
    ("PCM 16-bit", "pcm16", AC_FFPCM16, _M3, "PCM", True),
    ("PCM 24-bit", "pcm24", AC_FFPCM24, _M3, "PCM", True),
    ("PCM Passthru", "copy:pcm", AC_PASS | AC_PCM, _M3, "PCM", True),
    ("Auto Passthru", "copy", AC_AUTO_PASS, _M3, "", False),
]
# kvalita (VBR) a komprese u kodérů, které je mají (libhb hb_audio_quality_get_limits / compression)
_AQ = {AC_FFAAC: (1.0, 5.0, 1.0, True, 3.0), AC_FDK_AAC: (1.0, 5.0, 1.0, True, 3.0), AC_FDK_HAAC: (1.0, 5.0, 1.0, True, 3.0),
       AC_LAME: (0.0, 10.0, 0.5, False, 2.0), AC_VORBIS: (-2.0, 10.0, 0.5, True, 5.0)}
_ACOMP = {AC_FFALAC: (0.0, 2.0, 2.0), AC_FFALAC24: (0.0, 2.0, 2.0), AC_FFFLAC: (0.0, 12.0, 5.0), AC_FFFLAC24: (0.0, 12.0, 5.0),
          AC_LAME: (0.0, 9.0, 2.0), AC_OPUS: (0.0, 10.0, 10.0)}
# Nejvyšší datový tok podle kodeku (kb/s) – nabídka editoru (HandBrake hodnotu při převodu sám srovná)
_ABR_MAX = {AC_AC3: 640, AC_FFEAC3: 1536, AC_FFAAC: 512, AC_FDK_AAC: 512, AC_FDK_HAAC: 256, AC_LAME: 320,
            AC_VORBIS: 512, AC_OPUS: 512}
AUDIO_BITRATES = [32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 288, 320, 384, 448, 512, 576, 640, 768,
                  960, 1152, 1344, 1536]


def _audio_obj(row) -> dict:
    disp, short, cid, mux, cname, lossless = row
    is_pass = bool(cid & AC_PASS) and short != "none"
    ql = _AQ.get(cid)
    cl = _ACOMP.get(cid)
    return {
        "CompatibleContainers": mux,
        "CompressionLimits": {"Ascending": True, "Granularity": 1, "High": int(cl[1]) if cl else -1,
                              "Low": int(cl[0]) if cl else -1},
        "DefaultCompression": cl[2] if cl else -1,
        "DefaultQuality": ql[4] if ql else -3,
        "DisplayName": disp,
        "CodecName": cname,
        "Id": cid,
        "IsPassthru": is_pass,
        "IsAutoPassthru": short == "copy",
        "SupportsMP4": bool(mux & MUX_MP4),
        "SupportsMOV": bool(mux & MUX_MOV),
        "SupportsWebM": bool(mux & MUX_WEBM),
        "SupportsMkv": bool(mux & MUX_MKV),
        "QualityLimits": {"Ascending": bool(ql[3]) if ql else True, "Granularity": ql[2] if ql else 1,
                          "High": ql[1] if ql else -3, "Low": ql[0] if ql else -3},
        "ShortName": short,
        "SupportsCompression": bool(cl),
        "SupportsQuality": bool(ql),
        "IsLosslessEncoder": bool(lossless),
    }


AUDIO_ENCODERS = [_audio_obj(r) for r in _AUDIO]
AUDIO_BY_SHORT = {e["ShortName"]: e for e in AUDIO_ENCODERS}
# starší krátké názvy z presetů (HandBrake je při importu převádí stejně)
_AUDIO_ALIASES = {"ca_aac": "av_aac", "ffaac": "av_aac", "faac": "av_aac", "aac": "av_aac", "ffac3": "ac3",
                  "lame": "mp3", "libvorbis": "vorbis", "ffflac": "flac16", "ffflac24": "flac24", "flac": "flac16",
                  "copy:dca": "copy:dts", "dts": "copy:dts", "haac": "fdk_haac"}


def audio_encoder(short) -> dict:
    s = str(short or "").strip()
    e = AUDIO_BY_SHORT.get(s) or AUDIO_BY_SHORT.get(_AUDIO_ALIASES.get(s.lower(), s.lower()))
    if e is None:
        for x in AUDIO_ENCODERS:                    # HandBrake bere i zobrazovaný název
            if x["DisplayName"].lower() == s.lower():
                return dict(x)
        return None
    return dict(e)


def audio_bitrates(enc_short: str) -> list:
    e = audio_encoder(enc_short) or {}
    mx = _ABR_MAX.get(int(e.get("Id") or 0) & ~AC_PASS, 640)
    return [b for b in AUDIO_BITRATES if b <= mx]


def autopassthru_encoder(in_codec: int, copy_mask: int, fallback_short: str, mux: int) -> dict:
    """Auto Passthru jako libhb (hb_autopassthru_get_encoder): kodek zdroje v masce kopírování a kontejner ho umí →
    kopie téhož kodeku, jinak záložní kodér."""
    out = (int(copy_mask) & int(in_codec)) | AC_PASS
    for e in AUDIO_ENCODERS:
        if e["Id"] == out and e["ShortName"] not in ("copy", "none"):
            if e["CompatibleContainers"] & mux:
                return dict(e)
            break
    fb = audio_encoder(fallback_short)
    return fb if fb else dict(AUDIO_BY_SHORT["ac3"])


def copy_mask_of(shorts) -> int:
    m = 0
    for s in shorts or []:
        e = audio_encoder(s)
        if e and e["IsPassthru"] and e["ShortName"] != "copy":
            m |= e["Id"] & ~AC_PASS
    return m


def passthru_compatible(in_codec: int, enc: dict) -> bool:
    """Kopie jen stejného kodeku (libhb hb_audio_encoder_is_compatible / passthru)."""
    if not enc or not enc.get("IsPassthru"):
        return True
    if enc.get("ShortName") == "copy":
        return True
    return bool((int(enc["Id"]) & ~AC_PASS) & int(in_codec))


# Kopie, kterou HandBrake při nesouladu kodeku nahradí kódováním (libhb hb_audio_encoder_get_fallback_for_passthru)
_PASS_FALLBACK = {"copy:aac": "av_aac", "copy:ac3": "ac3", "copy:eac3": "eac3", "copy:truehd": "truehd",
                  "copy:dts": None, "copy:dtshd": None, "copy:mp2": None, "copy:mp3": "mp3", "copy:opus": "opus",
                  "copy:vorbis": "vorbis", "copy:flac": "flac24", "copy:alac": "alac24", "copy:pcm": "pcm24"}


def passthru_fallback(short: str):
    f = _PASS_FALLBACK.get(str(short or ""))
    return audio_encoder(f) if f else None


# --- mixdown, vzorkování ---
MIXDOWNS = [("None", "none"), ("Mono", "mono"), ("Mono (Left Only)", "left_only"), ("Mono (Right Only)", "right_only"),
            ("Stereo", "stereo"), ("Dolby Surround", "dpl1"), ("Dolby Pro Logic II", "dpl2"), ("5.1 Channels", "5point1"),
            ("6.1 Channels", "6point1"), ("7.1 Channels", "7point1"), ("7.1 (5F/2R/LFE)", "5_2_lfe")]
# HandBrake 1.12 (2.17.0-dev.1): 3.0, 4.0 a quad navíc; „7.1 (5F/2R/LFE)“ se jmenuje „7.1 (SDDS)“ (7point1_sdds, starý název
# 5_2_lfe HandBrakeCLI dál přijme). Úloha může nést kterýkoli z těchto názvů; nabídka editoru podle HandBrakeCLI (mixdowns).
MIXDOWNS_ALL = MIXDOWNS[:7] + [("3.0 Channels", "3point0"), ("4.0 Channels", "4point0"), ("Quadrophonic", "quad")] + \
    MIXDOWNS[7:] + [("7.1 (SDDS)", "7point1_sdds")]


def mixdowns_for(cli_names=None) -> list:
    """Mixdowny pro nabídku: ty, které zná HandBrakeCLI Manageru (seznam z nápovědy); bez seznamu jako HandBrake 1.11."""
    names = [str(x) for x in (cli_names or []) if x]
    if not names:
        return list(MIXDOWNS)
    return [("None", "none")] + [(d, s) for d, s in MIXDOWNS_ALL if s in names]
SAMPLERATES = [("auto", 0), ("8", 8000), ("11.025", 11025), ("12", 12000), ("16", 16000), ("22.05", 22050),
               ("24", 24000), ("32", 32000), ("44.1", 44100), ("48", 48000), ("88.2", 88200), ("96", 96000),
               ("176.4", 176400), ("192", 192000)]
_LAYOUT_CH = {"mono": 1, "stereo": 2, "2.1": 3, "3.0": 3, "quad": 4, "4.0": 4, "5.0": 5, "5.0(side)": 5, "5.1": 6,
              "5.1(side)": 6, "6.0": 6, "6.1": 7, "7.0": 7, "7.1": 8, "7.1(wide)": 8, "7.1(wide-side)": 8,
              "quad(side)": 4, "hexagonal": 6, "octagonal": 8, "cube": 8, "hexadecagonal": 16}


_PCM_DESC_RE = re.compile(r"(?<![a-z])l?pcm(?![a-z])", re.I)


def is_pcm_source(st: dict) -> bool:
    """Stopa zdroje je LPCM / PCM: DVD LPCM (AC_LPCM), PCM v MKV (AC_PCM) i Blu-ray LPCM, které HandBrake 1.11 hlásí
    jako kodek FFmpeg 0x20000 s popisem „BD LPCM“ (2.16.0-dev.14, V1). Rozhoduje i popis stopy ze skenu."""
    st = st or {}
    c = int(st.get("Codec") or 0)
    if c & (AC_LPCM | AC_PCM):
        return True
    return bool(_PCM_DESC_RE.search(str(st.get("Description") or "")) or
                str(st.get("CodecName") or "").lower().startswith("pcm"))


def layout_channels(layout: str) -> int:
    s = str(layout or "").strip().lower()
    if s in _LAYOUT_CH:
        return _LAYOUT_CH[s]
    m = re.match(r"(\d+) channels", s)                      # rozložení, které nemá jméno: „7 channels (FL+FR+…)“
    if m:
        return max(1, int(m.group(1)))
    m = re.match(r"(\d+)\.(\d)", s)
    return int(m.group(1)) + int(m.group(2)) if m else 2


def default_mixdown(enc: dict, layout: str) -> str:
    """Výchozí mixdown pro kodér (libhb hb_mixdown_get_default): kopie = none, jinak nejvyšší, který kodér umí."""
    if not enc or enc.get("IsPassthru"):
        return "none"
    ch = layout_channels(layout)
    sn = enc.get("ShortName")
    if sn in ("ac3", "eac3"):
        return "5point1" if ch >= 5 else ("stereo" if ch >= 2 else "mono")
    if sn in ("mp3", "vorbis") or ch <= 2:
        return "stereo" if ch >= 2 else "mono"
    return "7point1" if ch >= 8 else ("6point1" if ch == 7 else "5point1")


# --- video kodéry (libhb HB_VCODEC_*): krátký název → (číslo kodeku, kontejnery, kodek v GUI) ---
_V_H264, _V_H265, _V_AV1, _V_SVT, _V_X264, _V_X265, _V_VT, _V_QSV, _V_FF = (
    0x20000000, 0x10000000, 0x40000000, 0x00800000, 0x00400000, 0x00200000, 0x00080000, 0x00040000, 0x00010000)
_VM3 = MUX_MOV | MUX_MP4 | MUX_MKV
_VAV = MUX_MP4 | MUX_WEBM | MUX_MKV
VIDEO_IDS = {
    "svt_av1": (0x41 | _V_SVT | _V_AV1, _VAV, "AV1"), "svt_av1_10bit": (0x42 | _V_SVT | _V_AV1, _VAV, "AV1"),
    "qsv_av1": (0x70 | _V_FF | _V_QSV | _V_AV1, _VAV, "AV1"), "qsv_av1_10bit": (0x71 | _V_FF | _V_QSV | _V_AV1, _VAV, "AV1"),
    "nvenc_av1": (0x33 | _V_FF | _V_AV1, _VAV, "AV1"), "nvenc_av1_10bit": (0x34 | _V_FF | _V_AV1, _VAV, "AV1"),
    "vce_av1": (0x10 | _V_FF | _V_AV1, _VAV, "AV1"), "vce_av1_10bit": (0x11 | _V_FF | _V_AV1, _VAV, "AV1"),
    "mf_av1": (0x22 | _V_FF | _V_AV1, _VAV, "AV1"),
    "ffv1": (0x40 | _V_FF, MUX_MP4 | MUX_MKV, "FFV1"),
    "x264": (0x02 | _V_X264 | _V_H264, _VM3, "H.264"), "x264_10bit": (0x03 | _V_X264 | _V_H264, _VM3, "H.264"),
    "qsv_h264": (0x60 | _V_FF | _V_QSV | _V_H264, _VM3, "H.264"), "vce_h264": (0x0D | _V_FF | _V_H264, _VM3, "H.264"),
    "nvenc_h264": (0x30 | _V_FF | _V_H264, _VM3, "H.264"), "mf_h264": (0x20 | _V_FF | _V_H264, _VM3, "H.264"),
    "vt_h264": (0x50 | _V_VT | _V_H264, _VM3, "H.264"),
    "x265": (0x04 | _V_X265 | _V_H265, _VM3, "H.265"), "x265_10bit": (0x05 | _V_X265 | _V_H265, _VM3, "H.265"),
    "x265_12bit": (0x06 | _V_X265 | _V_H265, _VM3, "H.265"), "x265_16bit": (0x07 | _V_X265 | _V_H265, _VM3, "H.265"),
    "qsv_h265": (0x61 | _V_FF | _V_QSV | _V_H265, _VM3, "H.265"), "qsv_h265_10bit": (0x62 | _V_FF | _V_QSV | _V_H265, _VM3, "H.265"),
    "vce_h265": (0x0E | _V_FF | _V_H265, _VM3, "H.265"), "vce_h265_10bit": (0x0F | _V_FF | _V_H265, _VM3, "H.265"),
    "nvenc_h265": (0x31 | _V_FF | _V_H265, _VM3, "H.265"), "nvenc_h265_10bit": (0x32 | _V_FF | _V_H265, _VM3, "H.265"),
    "mf_h265": (0x21 | _V_FF | _V_H265, _VM3, "H.265"),
    "vt_h265": (0x51 | _V_VT | _V_H265, _VM3, "H.265"), "vt_h265_10bit": (0x52 | _V_VT | _V_H265, _VM3, "H.265"),
    "mpeg4": (0x08 | _V_FF, _VM3, "MPEG-4"), "mpeg2": (0x09 | _V_FF, _VM3, "MPEG-2"),
    "VP8": (0x0A | _V_FF, MUX_WEBM | MUX_MKV, "VP8"), "VP9": (0x0B | _V_FF, _VAV, "VP9"),
    "VP9_10bit": (0x0C | _V_FF, _VAV, "VP9"), "theora": (0x01, MUX_MKV, "Theora"),
    "ff_prores": (0x100 | _V_FF, MUX_MOV | MUX_MKV, "ProRes"), "dnxhr": (0x101 | _V_FF, MUX_MOV | MUX_MKV, "DNxHR"),
    "dnxhr_10bit": (0x102 | _V_FF, MUX_MOV | MUX_MKV, "DNxHR"),
}


def video_encoder_obj(short: str, display: str = "", bits: int = 8, presets=(), tunes=(), profiles=(), levels=()) -> dict:
    """Objekt kodéru videa ve tvaru fronty z HandBrake GUI (vlastnosti odvozené z krátkého názvu jako v GUI)."""
    sid = str(short or "")
    cid, mux, codec = VIDEO_IDS.get(sid, (0, _VM3, ""))
    low = sid.lower()
    is_qsv = low.startswith("qsv_")
    return {
        "CompatibleContainers": mux, "DisplayName": display or sid, "Id": cid, "ShortName": sid, "Codec": codec,
        "Presets": list(presets), "Tunes": list(tunes), "Profiles": list(profiles), "Levels": list(levels),
        "BitDepth": int(bits or 8),
        "SupportsMP4": bool(mux & MUX_MP4), "SupportsMOV": bool(mux & MUX_MOV), "SupportsMKV": bool(mux & MUX_MKV),
        "SupportsWebM": bool(mux & MUX_WEBM),
        "IsLossless": low == "ffv1",
        "SupportsQuality": True, "SupportsQualityAdjustment": True, "SupportsBitrate": low != "ffv1",
        "IsSVTAV1": low.startswith("svt_av1"), "IsX264": low.startswith("x264"), "IsX265": low.startswith("x265"),
        "IsH264": codec == "H.264", "IsQuickSync": is_qsv, "IsQuickSyncH265": is_qsv and codec == "H.265",
        "IsQuickSyncAV1": is_qsv and codec == "AV1", "IsNVEnc": low.startswith("nvenc"), "IsVCN": low.startswith("vce"),
        "IsMediaFoundation": low.startswith("mf_"), "IsMpeg2": low == "mpeg2", "IsVP9": low.startswith("vp9"),
        "IsHardwareEncoder": low.split("_")[0] in ("qsv", "nvenc", "vce", "mf", "vt"), "IsFFV1": low == "ffv1",
    }


# --- filtry: zobrazované názvy předvoleb a ladění (libhb/param.c) – objekty {DisplayName, Key} ve frontě GUI ---
FILTER_NAMES = {
    "deblock": [("Off", "off"), ("Custom", "custom"), ("Ultralight", "ultralight"), ("Light", "light"), ("Medium", "medium"),
                ("Strong", "strong"), ("Stronger", "stronger"), ("Very Strong", "verystrong")],
    "deblock_tune": [("Small (4x4)", "small"), ("Medium (8x8)", "medium"), ("Large (16x16)", "large")],
    "nlmeans": [("Custom", "custom"), ("Ultralight", "ultralight"), ("Light", "light"), ("Medium", "medium"), ("Strong", "strong")],
    "nlmeans_tune": [("None", "none"), ("Film", "film"), ("Grain", "grain"), ("High Motion", "highmotion"),
                     ("Animation", "animation"), ("Tape", "tape"), ("Sprite", "sprite")],
    "hqdn3d": [("Custom", "custom"), ("Ultralight", "ultralight"), ("Light", "light"), ("Medium", "medium"), ("Strong", "strong")],
    "chroma_smooth": [("Off", "off"), ("Custom", "custom"), ("Ultralight", "ultralight"), ("Light", "light"), ("Medium", "medium"),
                      ("Strong", "strong"), ("Stronger", "stronger"), ("Very Strong", "verystrong")],
    "chroma_smooth_tune": [("None", "none"), ("Tiny", "tiny"), ("Small", "small"), ("Medium", "medium"), ("Wide", "wide"),
                           ("Very Wide", "verywide")],
    "colorspace": [("Off", "off"), ("Custom", "custom"), ("BT.2020", "bt2020"), ("BT.709", "bt709"),
                   ("BT.601 SMPTE-C", "bt601-6-525"), ("BT.601 EBU", "bt601-6-625")],
    "unsharp": [("Custom", "custom"), ("Ultralight", "ultralight"), ("Light", "light"), ("Medium", "medium"), ("Strong", "strong"),
                ("Stronger", "stronger"), ("Very Strong", "verystrong")],
    "unsharp_tune": [("None", "none"), ("Ultrafine", "ultrafine"), ("Fine", "fine"), ("Medium", "medium"), ("Coarse", "coarse"),
                     ("Very Coarse", "verycoarse")],
    "lapsharp": [("Custom", "custom"), ("Ultralight", "ultralight"), ("Light", "light"), ("Medium", "medium"), ("Strong", "strong"),
                 ("Stronger", "stronger"), ("Very Strong", "verystrong")],
    "lapsharp_tune": [("None", "none"), ("Film", "film"), ("Grain", "grain"), ("Animation", "animation"), ("Sprite", "sprite")],
    "detelecine": [("Off", "off"), ("Custom", "custom"), ("Default", "default")],
    "comb_detect": [("Off", "off"), ("Custom", "custom"), ("Default", "default"), ("Less Sensitive", "permissive"), ("Fast", "fast")],
    "decomb": [("Custom", "custom"), ("Default", "default"), ("Bob", "bob"), ("EEDI2", "eedi2"), ("EEDI2 Bob", "eedi2bob")],
    "yadif": [("Custom", "custom"), ("Default", "default"), ("Skip Spatial Check", "skip-spatial"), ("Bob", "bob")],
    "bwdif": [("Custom", "custom"), ("Default", "default"), ("Bob", "bob")],
    # HandBrake 1.12 (2.17.0-dev.1)
    "bm3d": [("Custom", "custom"), ("Default", "default"), ("Medium", "medium"), ("Strong", "strong")],
    "deband": [("Off", "off"), ("Custom", "custom"), ("Default", "default")],
}
FILTERS_HB112 = ("bm3d", "deband")      # jen s HandBrakeCLI 1.12 a novějším (v nápovědě starší verze nejsou)


def filter_obj(kind: str, key, default_key: str = "off", key_field: str = "Key") -> dict:
    """{DisplayName, Key} jako ve frontě GUI. Neznámý klíč = výchozí (GUI dělá totéž)."""
    k = str(key or "").strip().lower()
    for disp, short in FILTER_NAMES.get(kind, []):
        if short == k:
            return {"DisplayName": disp, key_field: short}
    for disp, short in FILTER_NAMES.get(kind, []):
        if short == default_key:
            return {"DisplayName": disp, key_field: short}
    return {"DisplayName": default_key.capitalize(), key_field: default_key}


def nice_name(short: str) -> str:
    """Zobrazovaný název předvolby kodéru jako v GUI („slow“ → „Slow“, „auto“ → „Auto“)."""
    s = str(short or "")
    return s[:1].upper() + s[1:] if s else s


# ==============================================================================
# Seznamy z HandBrakeCLI (podle verze ve sadě nástrojů Manageru) – mezipaměť v paměti podle cesty a času změny
# ==============================================================================
_lists_lock = threading.Lock()
_enc_locks = {}                                   # kodér → zámek výpočtu seznamů (jeden výpočet najednou)
_lists_cache = {}


def _run(cmd, timeout=60) -> str:
    try:
        r = tool_procs.run(cmd, capture_output=True, timeout=timeout, stdin=subprocess.DEVNULL)
        return (r.stdout or b"").decode("utf-8", "replace") + "\n" + (r.stderr or b"").decode("utf-8", "replace")
    except (OSError, subprocess.SubprocessError):
        return ""


def _help_section(help_txt: str, opt: str, head: str = "Presets:") -> list:
    """Hodnoty pod „Presets:“ / „Tunes:“ u volby v nápovědě HandBrakeCLI."""
    lines = help_txt.splitlines()
    out = []
    for i, ln in enumerate(lines):
        if re.match(r"^\s+(-\w, )?" + re.escape(opt) + r"(\[=| <|\s|$)", ln):
            j = i + 1
            while j < len(lines) and not lines[j].strip().startswith(head):
                if re.match(r"^\s{2,4}-", lines[j]):
                    return out
                j += 1
            j += 1
            while j < len(lines):
                s = lines[j].strip()
                if not s or s.endswith(":") or " " in s or s.startswith("-"):
                    break
                out.append(s)
                j += 1
            return out
    return out


def _help_encoders(help_txt: str, opt: str) -> list:
    """Kodéry ze seznamu u -e / -E v nápovědě („Select video encoder:“ + řádky s názvy)."""
    lines = help_txt.splitlines()
    for i, ln in enumerate(lines):
        if re.match(r"^\s+" + re.escape(opt) + r"\b", ln):
            out = []
            for ln2 in lines[i + 1:i + 60]:
                s = ln2.strip()
                if re.match(r"^-{1,2}\w", s) or (out and not s):
                    break
                m = re.match(r"^([A-Za-z0-9_:]+)(\s*\(default.*\))?$", s)
                if m and not s.endswith(":"):
                    out.append(m.group(1))
            return out
    return []


def _bin_key(hb_bin: str):
    try:
        st = os.stat(hb_bin)
        return "%s|%d|%d" % (os.path.basename(hb_bin), int(st.st_mtime), int(st.st_size))
    except OSError:
        return ""


def _load_disk(cache_dir: str, key: str) -> dict:
    if not cache_dir:
        return {}
    try:
        with open(os.path.join(cache_dir, "hb_lists.json"), "r", encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) and d.get("key") == key else {}
    except (OSError, ValueError):
        return {}


def _save_disk(cache_dir: str, data: dict):
    if not cache_dir:
        return
    try:
        os.makedirs(cache_dir, exist_ok=True)
        tmp = os.path.join(cache_dir, "hb_lists.json.tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        os.replace(tmp, os.path.join(cache_dir, "hb_lists.json"))
    except OSError:
        pass


LISTS_FMT = 3          # 2.17.0-dev.2: zvukové filtry HandBrake 1.12 (starší mezipaměť se načte znovu); dev.1: verze, mixdowny, filtry
# Zvukové filtry HandBrake 1.12 (2.17.0-dev.2): pořadí, v jakém je HandBrake na stopu použije, a volba HandBrakeCLI
AUDIO_FILTERS_UI = (("adeclick", "--adeclick"), ("adeclip", "--adeclip"), ("afftdn", "--afftdn"), ("anlmdn", "--anlmeans"),
                    ("agate", "--agate"), ("acompressor", "--acompressor"), ("alimiter", "--alimiter"),
                    ("dialoguenhance", "--dialoguenhance"), ("crossfeed", "--crossfeed"), ("stereowiden", "--stereowiden"),
                    ("loudnorm", "--loudnorm"))
# Kompresor: HandBrakeCLI 1.12 vlastní nastavení nepřijme (worker_core.AcompCustomUnsupported) – v editoru jen předvolby
AUDIO_FILTERS_NO_CUSTOM = ("acompressor",)


def _audio_help_block(help_txt: str, opt: str, head: str) -> list:
    """Řádky pod „Presets:“ / „Tunes:“ / „Default:“ jen ve vlastním popisu volby (zvukové filtry mají odsazení jako
    popis, proto končí na řádku další volby, ne podle odsazení jako _help_section)."""
    lines = help_txt.splitlines()
    for i, ln in enumerate(lines):
        if not re.match(r"^\s+" + re.escape(opt) + r"(\[=| <|\s|$)", ln):
            continue
        out, on = [], False
        for s_ in lines[i + 1:]:
            s = s_.strip()
            if re.match(r"^\s+--", s_) or not s:
                break
            if s.endswith(":") and "=" not in s:
                on = s == head
                continue
            if on:
                out.append(s)
        return out
    return []


def audio_filters_from_help(help_txt: str) -> list:
    """Zvukové filtry, které HandBrakeCLI zná (HandBrake 1.12+): [{key, presets, tunes, default, custom}]; starší = []."""
    out = []
    for key, opt in AUDIO_FILTERS_UI:
        if not re.search(r"^\s+" + re.escape(opt) + r"\[=", help_txt, re.M):
            continue
        out.append({"key": key, "presets": _audio_help_block(help_txt, opt, "Presets:"),
                    "tunes": _audio_help_block(help_txt, opt + "-tune", "Tunes:"),
                    "default": "".join(_audio_help_block(help_txt, opt, "Default:")),
                    "custom": key not in AUDIO_FILTERS_NO_CUSTOM})
    return out


def hb_lists(hb_bin: str, cache_dir: str = "") -> dict:
    """Nabídky z HandBrakeCLI: kodéry videa a zvuku, předvolby a ladění filtrů. Seznamy u jednotlivých kodérů
    (předvolby, ladění, profily, levely) doplňuje encoder_lists() – každé volání HandBrakeCLI trvá ~2 s.
    Mezipaměť v paměti i na disku podle (název, čas změny, velikost) HandBrakeCLI – nová sada nástrojů = nové seznamy."""
    key = _bin_key(hb_bin)
    if not key:
        return {}
    with _lists_lock:
        if _lists_cache.get("key") == key:
            return _lists_cache
    d = _load_disk(cache_dir, key)
    if not d.get("video_encoders") or d.get("fmt") != LISTS_FMT:
        help_txt = _run([hb_bin, "--help"])
        m_ver = re.search(r"HandBrake\s+(\d+\.[\d.]+)", _run([hb_bin, "--version"], timeout=30))
        d = {
            "key": key,
            "fmt": LISTS_FMT,
            "version": m_ver.group(1).rstrip(".") if m_ver else "",
            "mixdowns": _help_encoders(help_txt, "-6, --mixdown"),
            # filtry HandBrake 1.12: Deband nemá v nápovědě „Presets:“ (jen off / custom / default) – podle volby
            "filter_opts": [k for k in FILTERS_HB112 if re.search(r"^\s+--" + k + r"\[=", help_txt, re.M)],
            "afilters": audio_filters_from_help(help_txt),
            "video_encoders": _help_encoders(help_txt, "-e, --encoder"),
            "audio_encoders": _help_encoders(help_txt, "-E, --aencoder"),
            "filters": {
                "nlmeans": _help_section(help_txt, "--nlmeans"),
                "nlmeans_tune": _help_section(help_txt, "--nlmeans-tune", "Tunes:"),
                "hqdn3d": _help_section(help_txt, "--hqdn3d"),
                "chroma_smooth": _help_section(help_txt, "--chroma-smooth"),
                "chroma_smooth_tune": _help_section(help_txt, "--chroma-smooth-tune", "Tunes:"),
                "unsharp": _help_section(help_txt, "--unsharp"),
                "unsharp_tune": _help_section(help_txt, "--unsharp-tune", "Tunes:"),
                "lapsharp": _help_section(help_txt, "--lapsharp"),
                "lapsharp_tune": _help_section(help_txt, "--lapsharp-tune", "Tunes:"),
                "deblock": _help_section(help_txt, "--deblock"),
                "deblock_tune": _help_section(help_txt, "--deblock-tune", "Tunes:"),
                "colorspace": _help_section(help_txt, "--colorspace"),
                "comb_detect": _help_section(help_txt, "--comb-detect"),
                "decomb": _help_section(help_txt, "--decomb"),
                "yadif": _help_section(help_txt, "-d, --deinterlace"),
                "bwdif": _help_section(help_txt, "--bwdif"),
                "bm3d": _help_section(help_txt, "--bm3d"),
                "deband": _help_section(help_txt, "--deband"),
            },
            "encoder_lists": {},
        }
        if d["video_encoders"]:
            _save_disk(cache_dir, d)
    with _lists_lock:
        _lists_cache.clear()
        _lists_cache.update(d)
        return _lists_cache


def _list_values(out: str) -> list:
    vals = []
    for ln in out.splitlines():
        s = ln.strip()
        if not s or s.startswith("[") or ":" in s or " " in s or s.startswith("Cannot"):
            continue
        vals.append(s)
    return vals


def encoder_lists(hb_bin: str, enc: str, cache_dir: str = "") -> dict:
    """Předvolby, ladění, profily a levely kodéru z HandBrakeCLI – jen poprvé (4 volání najednou, ~3 s), pak
    z mezipaměti. Souběžné dotazy na týž kodér (načítání na pozadí a otevřený editor) počkají na jeden výpočet."""
    base = hb_lists(hb_bin, cache_dir)
    if not base:
        return {}
    with _lists_lock:
        have = (_lists_cache.get("encoder_lists") or {}).get(enc)
        lk = _enc_locks.setdefault(enc, threading.Lock())
    if have is not None:
        return have
    with lk:
        with _lists_lock:
            have = (_lists_cache.get("encoder_lists") or {}).get(enc)
        if have is not None:
            return have
        opts = (("presets", "--encoder-preset-list"), ("tunes", "--encoder-tune-list"),
                ("profiles", "--encoder-profile-list"), ("levels", "--encoder-level-list"))
        res = {}

        def one(nm, opt):
            res[nm] = _list_values(_run([hb_bin, opt, enc], timeout=30))

        ths = [threading.Thread(target=one, args=o, daemon=True) for o in opts]
        for t in ths:
            t.start()
        for t in ths:
            t.join(40)
        res = {nm: res.get(nm, []) for nm, _ in opts}
        with _lists_lock:
            _lists_cache.setdefault("encoder_lists", {})[enc] = res
            snap = dict(_lists_cache)
        _save_disk(cache_dir, snap)
        return res
