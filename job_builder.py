# ==============================================================================
# HB CLUSTER - SESTAVENÍ ÚLOHY Z PRESETU A SKENU (job_builder.py, 2.16 Nové úlohy)
# ==============================================================================
"""
Úloha ve stejném tvaru jako položka exportu fronty z HandBrake GUI (Windows): TaskId, TaskType, ScannedSourcePath,
SourceTitleInfo (údaje o titulu ze skenu), Task (nastavení převodu), Statistics, SelectedPresetKey.
Převodník workeru (workers/worker_core.build_hb_cmd_from_windows_json) ji proto čte stejně jako úlohu z GUI
a workery se nic nového učit nemusí.

Postup odpovídá tomu, co dělá HandBrake GUI po výběru titulu a presetu (HandBrake 1.11.2, čteno jen pro inspiraci):
  - preset → nastavení úlohy (kontejner, rozměry, filtry, video, výběr zvuku a titulků, kapitoly),
  - ořez podle režimu presetu (automaticky / konzervativně / žádný / vlastní) ze skenu,
  - rozměry výstupu podle limitu, anamorfního režimu a optimální velikosti (stejný výpočet jako libhb),
  - zvukové stopy: stopa v prvním jazyce presetu (jinak první stopa) podle šablon presetu, pak další stopy
    v jazycích presetu (všechny nebo první z každého jazyka), Auto Passthru podle masky kopírování a záložního kodéru,
  - titulky: Foreign Audio Scan, stopy v jazycích presetu, vypalování a skryté titulky (CC) podle presetu,
  - rozsah = všechny kapitoly, názvy kapitol ze zdroje.
Test t43 B ověřuje shodu na 42 úlohách z front autora (převodník z úlohy z webu i z GUI musí dát stejný příkaz).

Modul nic nezapisuje a z Manageru nic neimportuje (jen hb_catalog).
"""
import copy
import os
import re
import sys
import uuid

import hb_catalog as hc
import hb_compat as hbx  # úlohy a presety z HandBrake 1.12 (2.17.0-dev.1)

_WORKERS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "workers")
if os.path.isdir(_WORKERS_DIR) and _WORKERS_DIR not in sys.path:
    sys.path.append(_WORKERS_DIR)
import hb_encoders as hbe  # noqa: E402  (katalog video kodérů – workers/hb_encoders.py)

# Hodnoty výčtů úlohy GUI (čísla v JSON fronty)
ANAM_NONE, ANAM_LOOSE, ANAM_CUSTOM, ANAM_AUTO = 0, 2, 3, 4
CROP_AUTO, CROP_LOOSE, CROP_NONE, CROP_CUSTOM = 0, 1, 2, 3
FR_CFR, FR_PFR, FR_VFR = 0, 1, 2
RATE_ABR, RATE_CQ = 1, 2
DEINT_OFF, DEINT_YADIF, DEINT_DECOMB, DEINT_BWDIF = 0, 1, 2, 3
COMB_OFF, COMB_CUSTOM, COMB_DEFAULT, COMB_PERMISSIVE, COMB_FAST = 0, 1, 2, 3, 4
DETEL_OFF, DETEL_CUSTOM, DETEL_DEFAULT = 0, 1, 2
DN_OFF, DN_HQDN3D, DN_NLMEANS = 0, 1, 2
DN_BM3D = 3                 # BM3D (HandBrake 1.12, 2.17.0-dev.1) – rozšíření HB Clusteru, GUI do 1.11 mělo 0–2
SH_OFF, SH_UNSHARP, SH_LAPSHARP = 0, 1, 2
PAD_NONE = 0
HDR_NONE, HDR_HDR10PLUS, HDR_DOVI, HDR_ALL = 0, 2, 4, 6
SUB_VOBSUB, SUB_CC608, SUB_CC708, SUB_UTF8, SUB_TX3G, SUB_SSA, SUB_PGS, SUB_IMPORTSRT, SUB_IMPORTSSA = range(9)
SUB_TYPE_STRING = {0: "VobSub", 1: "CC608SUB", 2: "CC708SUB", 3: "UTF8", 4: "TX3G", 5: "SSA", 6: "PGS",
                   7: "IMPORTED SRT", 8: "IMPORTED SSA"}
BD_TYPE, DVD_TYPE, STREAM_TYPE, FFSTREAM_TYPE = 1, 0, 2, 3

# libhb (common.h): nejmenší a největší rozměr, kroky zaokrouhlení
_MIN_W, _MIN_H, _MAX_W, _MAX_H = 32, 32, 20480, 20480
KEEP_WIDTH, KEEP_HEIGHT, KEEP_DISPLAY_ASPECT, KEEP_DISPLAY_WIDTH, KEEP_PAD = 0x01, 0x02, 0x04, 0x08, 0x10
GEO_SCALE_UP, GEO_SCALE_BEST = 0x01, 0x02

FAS_LANGUAGE = "Foreign Audio Scan"


def _mod(a, b):
    return b * int((a + b // 2) // b)


def _mod_up(a, b):
    return b * int((a + b - 1) // b)


def _mod_down(a, b):
    return b * int(a // b)


def _gcd(a, b):
    a, b = abs(int(a)), abs(int(b))
    while b:
        a, b = b, a % b
    return a or 1


def _reduce(num, den):
    g = _gcd(num, den)
    return int(num // g), int(den // g)


def _limit_rational(num, den, limit=65535):
    """libhb hb_limit_rational64: zmenší zlomek pod limit (nejbližší aproximace řetězovým zlomkem)."""
    num, den = int(num), int(den)
    if num < limit and den < limit:
        return _reduce(num, den)
    # Řetězový zlomek: nejlepší přiblížení s čitatelem i jmenovatelem pod limitem
    p0, q0, p1, q1 = 0, 1, 1, 0
    n, d = num, den
    while d:
        a = n // d
        p2, q2 = p0 + a * p1, q0 + a * q1
        if p2 > limit or q2 > limit:
            break
        p0, q0, p1, q1 = p1, q1, p2, q2
        n, d = d, n - a * d
    return _reduce(p1, q1) if q1 else (1, 1)


def anamorphic_size(src_w, src_h, src_par, crop, pad, max_w, max_h, mode, keep, flags,
                    geo_w, geo_h, geo_par, disp_w=0, disp_h=0, modulus=2):
    """Rozměry výstupu jako libhb hb_set_anamorphic_size2 (HandBrake 1.11). Vrací (šířka, výška, par_num, par_den).
    crop / pad = [top, bottom, left, right], *_par = (num, den)."""
    keep_da = bool(keep & KEEP_DISPLAY_ASPECT)
    keep_dw = bool(keep & KEEP_DISPLAY_WIDTH)
    keep_h = bool(keep & KEEP_HEIGHT)
    keep_w = bool(keep & KEEP_WIDTH)
    keep_pad = bool(keep & KEEP_PAD)
    upscale = bool(flags & GEO_SCALE_UP)
    best = bool(flags & GEO_SCALE_BEST)
    cw = int(src_w) - int(crop[2]) - int(crop[3])
    ch = int(src_h) - int(crop[0]) - int(crop[1])
    cw, ch = max(cw, 2), max(ch, 2)
    csar = cw / ch
    mod = modulus + (modulus & 1) if modulus > 0 else 2
    pad_w = int(pad[2]) + int(pad[3])
    pad_h = int(pad[0]) + int(pad[1])
    gpar = tuple(geo_par) if geo_par and geo_par[0] and geo_par[1] else (1, 1)
    spar = tuple(src_par) if src_par and src_par[0] and src_par[1] else (1, 1)
    in_par = gpar
    if not keep_w and not keep_dw:
        orig_par = (disp_w, int(geo_w) + pad_w) if (int(geo_w) + pad_w) else (1, 1)
    else:
        orig_par = in_par
    dwidth = float(disp_w) - (pad_w * orig_par[1] / orig_par[0] if orig_par[0] else 0.0)
    dheight = float(disp_h) - pad_h
    if not keep_pad:
        pad_w = pad_h = 0
    mw = min(max(_mod_down(int(max_w), mod), _MIN_W), _MAX_W) if max_w and max_w > 0 else _MAX_W
    mh = min(max(_mod_down(int(max_h), mod), _MIN_H), _MAX_H) if max_h and max_h > 0 else _MAX_H
    if not upscale:
        if mw > cw + pad_w:
            mw = _mod_down(cw + pad_w, mod)
        if mh > ch + pad_h:
            mh = _mod_down(ch + pad_h, mod)
    width, height = int(geo_w), int(geo_h)
    if best and not keep_dw:
        width, height = cw, ch
        if upscale and mw > 0:
            width = mw - pad_w
        if upscale and mh > 0:
            height = mh - pad_h
    if mode == ANAM_LOOSE:
        in_par = spar
    elif mode == ANAM_NONE:
        in_par = (1, 1)
    dst_num, dst_den = _reduce(in_par[0], in_par[1])

    def _dar():
        """Poměr stran výstupu, když se poměr zdroje nedrží; bez zadané šířky zobrazení podle rozměrů obrazu (2.19.0-dev.7 – dřív dělení nulou)."""
        return dwidth / dheight if dwidth > 0 and dheight > 0 else width * dst_num / dst_den / max(1, height)
    if mode in (ANAM_LOOSE, ANAM_NONE, ANAM_CUSTOM):
        dar = 0.0
        if keep_da:
            par = spar[0] / spar[1]
            dar = par * csar
            if not keep_h:
                width = _mod_up(width, mod)
                height = _mod(width * dst_num / dst_den / dar, mod)
            else:
                height = _mod_up(height, mod)
                width = _mod_up(dar * height * dst_den / dst_num, mod)
        elif keep_dw:
            dar = _dar()
            dw = dwidth * dst_den / dst_num
            width = _mod_up(int(dw), mod) if dw > geo_w else _mod_down(int(dw), mod)
            height = _mod_up(height, mod)
        else:
            dar = _dar()
            if not keep_h:
                width = _mod_up(width, mod)
                height = _mod(width * dst_num / dst_den / dar, mod)
            else:
                height = _mod_up(height, mod)
                width = _mod(dar * height * dst_den / dst_num, mod)
        if width + pad_w > mw:
            width = mw - pad_w
            if keep_da:
                height = _mod(width * dst_num / dst_den / dar, mod)
        if height + pad_h > mh:
            height = mh - pad_h
            if keep_da:
                width = _mod_up(dar * height * dst_den / dst_num, mod)
        if width < _MIN_W:
            width = _MIN_W
            if keep_da:
                height = _mod(width * dst_num / dst_den / dar, mod)
        if height < _MIN_H:
            height = _MIN_H
            if keep_da:
                width = _mod_up(dar * height * dst_den / dst_num, mod)
        if mode not in (ANAM_CUSTOM, ANAM_NONE) and keep_da:
            dst_num = height * cw * spar[0]
            dst_den = width * ch * spar[1]
    else:                                                   # automaticky
        if not keep_da and keep_dw:
            width, height = int(geo_w), int(geo_h)
            dst_num, dst_den = int(dwidth), width
        else:
            width = _mod_up(width, mod)
            height = _mod_up(height, mod)
            if width + pad_w > mw:
                width = mw - pad_w
            if height + pad_h > mh:
                height = mh - pad_h
            width = max(width, _MIN_W)
            height = max(height, _MIN_H)
            if keep_da:
                dst_num = height * cw * spar[0]
                dst_den = width * ch * spar[1]
            else:
                dst_num, dst_den = int(dwidth), width
    if mode in (ANAM_CUSTOM, ANAM_NONE):
        pn, pd = in_par
    else:
        pn, pd = _limit_rational(dst_num, dst_den, 65535)
    return int(width), int(height), int(pn), int(pd)


# ==============================================================================
# Údaje o titulu (SourceTitleInfo) ze skenu HandBrakeCLI --json
# ==============================================================================
def _hms(d) -> str:
    d = d or {}
    return "%02d:%02d:%02d" % (int(d.get("Hours") or 0), int(d.get("Minutes") or 0), int(d.get("Seconds") or 0))


def duration_s(d) -> float:
    d = d or {}
    if d.get("Ticks"):
        return int(d["Ticks"]) / 90000.0
    return int(d.get("Hours") or 0) * 3600 + int(d.get("Minutes") or 0) * 60 + int(d.get("Seconds") or 0)


def hms_to_s(s) -> float:
    m = re.match(r"^\s*(?:(\d+)\.)?(\d+):(\d+):(\d+(?:\.\d+)?)\s*$", str(s or ""))
    if not m:
        return 0.0
    return int(m.group(1) or 0) * 86400 + int(m.group(2)) * 3600 + int(m.group(3)) * 60 + float(m.group(4))


def _color_info(t: dict) -> dict:
    c = t.get("Color") or {}
    prim, trc, mat = int(c.get("Primary") or 2), int(c.get("Transfer") or 2), int(c.get("Matrix") or 2)
    hdr10 = trc == 16 and prim == 9                          # PQ + BT.2020
    hlg = trc == 18
    dv = bool(t.get("DolbyVisionConfigurationRecord") or (c.get("DolbyVision") if isinstance(c, dict) else False))
    hdr10p = bool(t.get("HDR10+") or c.get("HDR10Plus"))
    return {"HDR10plus": hdr10p, "HDR10": hdr10, "HDR": bool(hdr10 or hlg or dv or hdr10p), "DBV": dv,
            "BitDepth": int(c.get("BitDepth") or 8), "ChromaSubsampling": str(c.get("ChromaSubsampling") or "4:2:0"),
            "ColourInfoStr": "%d-%d-%d" % (prim, trc, mat)}


def sti_from_scan(t: dict, source_path: str, display_name: str = "", drive_label: str = "", main_feature: int = 0) -> dict:
    """Titul ze skenu HandBrakeCLI (JSON Title Set → TitleList[i]) ve tvaru SourceTitleInfo z fronty GUI."""
    t = t or {}
    geo = t.get("Geometry") or {}
    par = geo.get("PAR") or {}
    crop = list(t.get("Crop") or [0, 0, 0, 0]) + [0, 0, 0, 0]
    lcrop = list(t.get("LooseCrop") or crop) + [0, 0, 0, 0]
    fr = t.get("FrameRate") or {}
    num, den = int(fr.get("Num") or 0), int(fr.get("Den") or 1)
    audio = []
    for a in t.get("AudioList") or []:
        x = {"TrackNumber": int(a.get("TrackNumber") or (len(audio) + 1)), "Language": a.get("Language") or "",
             "LanguageCode": a.get("LanguageCode") or "und", "Description": a.get("Description") or "",
             "Codec": int(a.get("Codec") or 0), "SampleRate": int(a.get("SampleRate") or 0),
             "Bitrate": int(a.get("BitRate") or 0), "ChannelLayout": a.get("ChannelLayout") or ""}
        if a.get("Name"):
            x["Name"] = a["Name"]
        audio.append(x)
    subs = []
    for i, s in enumerate(t.get("SubtitleList") or []):
        src = int(s.get("Source") or 0)
        x = {"SourceId": src, "TrackNumber": int(s.get("TrackNumber") or (i + 1)), "Language": s.get("Language") or "",
             "LanguageCode": s.get("LanguageCode") or "und", "LanguageCodeClean": (s.get("LanguageCode") or "und").strip(),
             "CanBurnIn": src in (0, 6, 5, 1, 3, 4, 7, 8, 9), "CanForce": src in (0, 6), "SubtitleType": src}
        if s.get("Name"):
            x["Name"] = s["Name"]
        x["IsFakeForeignAudioScanTrack"] = False
        x["TypeString"] = SUB_TYPE_STRING.get(src, "")
        subs.append(x)
    chapters = []
    for i, c in enumerate(t.get("ChapterList") or []):
        chapters.append({"ChapterNumber": i + 1, "ChapterName": c.get("Name") or "", "Duration": _hms(c.get("Duration"))})
    idx = int(t.get("Index") or 1)
    dur = _hms(t.get("Duration"))
    typ = int(t.get("Type") if t.get("Type") is not None else FFSTREAM_TYPE)
    sti = {
        "Chapters": chapters, "AudioTracks": audio, "Subtitles": subs, "Metadata": {}, "CoverArts": [],
        "TitleNumber": idx, "KeepDuplicateTitles": False, "Type": typ,
    }
    pl = t.get("Playlist")
    if typ == BD_TYPE and pl is not None and int(pl) >= 0:
        sti["Playlist"] = " %05d.MPLS" % int(pl)
    sti.update({
        "Duration": dur,
        "Resolution": {"Height": int(geo.get("Height") or 0), "Width": int(geo.get("Width") or 0), "IsEmpty": False},
        "AngleCount": int(t.get("AngleCount") or 1),
        "ParVal": {"Height": int(par.get("Den") or 1), "Width": int(par.get("Num") or 1), "IsEmpty": False},
        "AutoCropDimensions": {"CropMode": 0, "Top": int(crop[0]), "Bottom": int(crop[1]), "Left": int(crop[2]), "Right": int(crop[3])},
        "LooseCropDimensions": {"CropMode": 0, "Top": int(lcrop[0]), "Bottom": int(lcrop[1]), "Left": int(lcrop[2]), "Right": int(lcrop[3])},
        "Fps": (num / den) if den else 0.0, "FramerateNumerator": num, "FramerateDenominator": den,
        "MainTitle": bool(main_feature) and idx == int(main_feature),
        "SourcePath": source_path, "DisplaySourceName": display_name, "DriveLabel": drive_label or display_name,
        "SourceDisplayName": "",
    })
    disp = "%d %s (%s)" % (idx, sti.get("Playlist", ""), dur) if sti.get("Playlist") else "%d (%s)" % (idx, dur)
    sti["ItemDisplayText"] = disp + " "
    sti["ItemDisplayTextClosed"] = disp
    sti["ColorInformation"] = _color_info(t)
    # HB Cluster: prokládání a metadata zdroje (GUI je v SourceTitleInfo nemá – navíc, převodník je nečte)
    sti["HBC"] = {"InterlaceDetected": bool(t.get("InterlaceDetected")), "Metadata": t.get("Metadata") or {},
                  "DurationS": round(duration_s(t.get("Duration")), 3),
                  # titulky označené ve zdroji jako vynucené (pořadí titulků v Nových úlohách, 2.16.0-dev.4)
                  "SubForced": [int(s.get("TrackNumber") or (i + 1)) for i, s in enumerate(t.get("SubtitleList") or [])
                                if (s.get("Attributes") or {}).get("Forced")]}
    return sti


# ==============================================================================
# Preset (formát HandBrake) → nastavení jako HandBrake GUI při načtení presetu
# ==============================================================================
def _b(v, default=False) -> bool:
    if v is None:
        return default
    if isinstance(v, str):
        return v.strip().lower() in ("1", "true", "yes", "on")
    return bool(v)


def _i(v, default=0) -> int:
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return default


def _f(v, default=0.0) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def preset_view(p: dict) -> dict:
    """Hodnoty presetu tak, jak je HandBrake GUI čte při načtení (chybějící klíče = výchozí hodnoty GUI)."""
    p = p or {}
    v = {}
    v["container"] = hc.container_from_fileformat(p.get("FileFormat"))
    v["Optimize"] = _b(p.get("Optimize"))
    v["IPod5GSupport"] = _b(p.get("Mp4iPodCompatible"))
    v["AlignAVStart"] = _b(p.get("AlignAVStart"))
    v["PassthruMetadataEnabled"] = _b(p.get("MetadataPassthru"), True)
    pw, ph = _i(p.get("PictureWidth")), _i(p.get("PictureHeight"))
    v["MaxWidth"] = pw if pw > 0 else None
    v["MaxHeight"] = ph if ph > 0 else None
    v["CropMode"] = _i(p.get("PictureCropMode"), 0)
    v["PresetCrop"] = [_i(p.get("PictureTopCrop")), _i(p.get("PictureBottomCrop")), _i(p.get("PictureLeftCrop")),
                       _i(p.get("PictureRightCrop"))]
    v["KeepDisplayAspect"] = _b(p.get("PictureKeepRatio"), True)
    v["AllowUpscaling"] = _b(p.get("PictureAllowUpscaling"))
    v["OptimalSize"] = _b(p.get("PictureUseMaximumSize"), True)
    v["Padding"] = padding_obj(_i(p.get("PicturePadTop")), _i(p.get("PicturePadBottom")), _i(p.get("PicturePadLeft")),
                               _i(p.get("PicturePadRight")), str(p.get("PicturePadColor") or "black"),
                               _pad_mode(p.get("PicturePadMode")))
    par = str(p.get("PicturePAR") or "auto").lower()
    if par == "custom":
        v["Anamorphic"] = ANAM_CUSTOM
        v["DisplayWidth"] = _f(p.get("PictureDARWidth"))
        v["PixelAspectX"] = _i(p.get("PicturePARWidth")) or 1
        v["PixelAspectY"] = _i(p.get("PicturePARHeight")) or 1
    elif par in ("auto", "loose"):
        v["Anamorphic"] = ANAM_AUTO
    else:
        v["Anamorphic"] = ANAM_NONE
    rot = str(p.get("PictureRotate") or "")
    v["Rotation"], v["FlipVideo"] = 0, False
    m = re.match(r"^\s*(?:angle=)?(-?\d+)\s*:\s*(?:hflip=)?(\d)\s*$", rot)
    if m:
        v["Rotation"], v["FlipVideo"] = int(m.group(1)), m.group(2) == "1"
    # filtry
    v["Grayscale"] = _b(p.get("VideoGrayScale"))
    v["Colourspace"] = hc.filter_obj("colorspace", p.get("PictureColorspacePreset") or "off")
    v["CustomColourspace"] = str(p.get("PictureColorspaceCustom") or "") if p.get("PictureColorspacePreset") else ""
    if p.get("PictureChromaSmoothPreset"):
        v["ChromaSmooth"] = hc.filter_obj("chroma_smooth", p.get("PictureChromaSmoothPreset"))
        v["ChromaSmoothTune"] = hc.filter_obj("chroma_smooth_tune", p.get("PictureChromaSmoothTune") or "none", "none")
        v["CustomChromaSmooth"] = str(p.get("PictureChromaSmoothCustom") or "")
    else:
        v["ChromaSmooth"] = hc.filter_obj("chroma_smooth", "off")
        v["ChromaSmoothTune"] = hc.filter_obj("chroma_smooth_tune", "none", "none")
        v["CustomChromaSmooth"] = ""
    v["DeblockPreset"] = hc.filter_obj("deblock", p.get("PictureDeblockPreset") or "off")
    v["DeblockTune"] = hc.filter_obj("deblock_tune", p.get("PictureDeblockTune") or "medium", "medium")
    v["CustomDeblock"] = str(p.get("PictureDeblockCustom") if p.get("PictureDeblockCustom") is not None
                             else "strength=strong:thresh=20:blocksize=8")
    shf = str(p.get("PictureSharpenFilter") or "off").lower()
    v["Sharpen"] = {"unsharp": SH_UNSHARP, "lapsharp": SH_LAPSHARP}.get(shf, SH_OFF)
    if v["Sharpen"] == SH_UNSHARP:
        v["SharpenPreset"] = hc.filter_obj("unsharp", p.get("PictureSharpenPreset") or "medium", "medium")
        v["SharpenTune"] = hc.filter_obj("unsharp_tune", p.get("PictureSharpenTune") or "none", "none")
        v["SharpenCustom"] = str(p.get("PictureSharpenCustom") or "")
    elif v["Sharpen"] == SH_LAPSHARP:
        v["SharpenPreset"] = hc.filter_obj("lapsharp", p.get("PictureSharpenPreset") or "medium", "medium")
        v["SharpenTune"] = hc.filter_obj("lapsharp_tune", p.get("PictureSharpenTune") or "none", "none")
        v["SharpenCustom"] = str(p.get("PictureSharpenCustom") or "")
    else:
        v["SharpenPreset"] = {"DisplayName": "Medium", "Key": "medium"}
        v["SharpenTune"] = {"DisplayName": "None", "Key": "none"}
        v["SharpenCustom"] = ""
    dint = str(p.get("PictureDeinterlaceFilter") or "off").lower()
    v["DeinterlaceFilter"] = {"decomb": DEINT_DECOMB, "yadif": DEINT_YADIF, "bwdif": DEINT_BWDIF}.get(dint, DEINT_OFF)
    if v["DeinterlaceFilter"] != DEINT_OFF:
        kind = {DEINT_DECOMB: "decomb", DEINT_YADIF: "yadif", DEINT_BWDIF: "bwdif"}[v["DeinterlaceFilter"]]
        o = hc.filter_obj(kind, p.get("PictureDeinterlacePreset") or "default", "default", "ShortName")
        v["DeinterlacePreset"] = o
        v["CustomDeinterlaceSettings"] = str(p.get("PictureDeinterlaceCustom") or "")
        cmb = str(p.get("PictureCombDetectPreset") or "off").lower()
        v["CombDetect"] = {"custom": COMB_CUSTOM, "default": COMB_DEFAULT, "permissive": COMB_PERMISSIVE,
                           "fast": COMB_FAST}.get(cmb, COMB_OFF)
    else:
        v["CombDetect"] = COMB_OFF
    v["CustomDenoise"] = str(p.get("PictureDenoiseCustom") or "")
    v["CustomDetelecine"] = str(p.get("PictureDetelecineCustom") or "")
    v["CustomCombDetect"] = str(p.get("PictureCombDetectCustom") or "")
    dt = str(p.get("PictureDetelecine") or "off").lower()
    v["Detelecine"] = {"custom": DETEL_CUSTOM, "default": DETEL_DEFAULT}.get(dt, DETEL_OFF)
    dn = str(p.get("PictureDenoiseFilter") or "off").lower()
    v["Denoise"] = {"nlmeans": DN_NLMEANS, "hqdn3d": DN_HQDN3D, "bm3d": DN_BM3D}.get(dn, DN_OFF)
    bm3d_p = str(p.get("PictureBM3DPreset") or "").lower()
    if v["Denoise"] == DN_OFF and bm3d_p and bm3d_p != "off":
        # preset HandBrake 1.12 s BM3D zvlášť (libhb preset.c: PictureBM3DPreset)
        v["Denoise"] = DN_BM3D
        v["CustomDenoise"] = str(p.get("PictureBM3DCustom") or "")
    if v["Denoise"] != DN_OFF:
        kind = {DN_NLMEANS: "nlmeans", DN_BM3D: "bm3d"}.get(v["Denoise"], "hqdn3d")
        dflt = "default" if kind == "bm3d" else "medium"
        key = (bm3d_p if (v["Denoise"] == DN_BM3D and dn != "bm3d") else p.get("PictureDenoisePreset")) or dflt
        v["DenoisePreset"] = hc.filter_obj(kind, key, dflt, "ShortName")
        if v["Denoise"] == DN_NLMEANS:
            v["DenoiseTune"] = hc.filter_obj("nlmeans_tune", p.get("PictureDenoiseTune") or "none", "none", "ShortName")
    # Deband (HandBrake 1.12, 2.17.0-dev.1)
    dbd = str(p.get("PictureDebandPreset") or "off").lower()
    if dbd != "off":
        v["DebandPreset"] = hc.filter_obj("deband", dbd, "default")
        v["CustomDeband"] = str(p.get("PictureDebandCustom") or "")
    # video
    v["VideoEncoderShort"] = str(p.get("VideoEncoder") or "x264")
    v["VideoBitrate"] = _i(p.get("VideoAvgBitrate")) or None
    v["MultiPass"] = _b(p.get("VideoMultiPass"))
    v["TurboAnalysisPass"] = _b(p.get("VideoTurboMultiPass"))
    hdr = str(p.get("VideoPasshtruHDRDynamicMetadata") or "all").lower()
    v["PasshtruHDRDynamicMetadata"] = {"none": HDR_NONE, "hdr10plus": HDR_HDR10PLUS, "dolbyvision": HDR_DOVI}.get(hdr, HDR_ALL)
    v["ExtraAdvancedArguments"] = str(p.get("VideoOptionExtra") or "")
    q = _f(p.get("VideoQualitySlider"), 22.0)
    v["Quality"] = int(q) if float(q).is_integer() else q
    v["VideoEncodeRateType"] = _i(p.get("VideoQualityType"), RATE_CQ)
    v["VideoLevel"] = str(p.get("VideoLevel") or "auto")
    v["VideoPreset"] = str(p.get("VideoPreset") or "")
    v["VideoProfile"] = str(p.get("VideoProfile") or "auto")
    cr = str(p.get("VideoColorRange") or "").lower()
    v["VideoColourRange"] = {"limited": 1, "full": 2}.get(cr, 0)
    v["VideoTunes"] = [x.strip() for x in str(p.get("VideoTune") or "").split(",") if x.strip()]
    vf = str(p.get("VideoFramerate") or "auto")
    v["Framerate"] = None if vf.lower() in ("auto", "same as source", "") else _f(vf, None)
    v["FramerateMode"] = {"vfr": FR_VFR, "cfr": FR_CFR}.get(str(p.get("VideoFramerateMode") or "").lower(), FR_PFR)
    # zvuk (chování výběru stop)
    v["AudioFallback"] = str(p.get("AudioEncoderFallback") or "ac3")
    v["AudioAll"] = str(p.get("AudioTrackSelectionBehavior") or "first").lower() == "all"
    v["AudioNamePassthru"] = _b(p.get("AudioTrackNamePassthru"))
    v["AudioSecondaryFirstOnly"] = _b(p.get("AudioSecondaryEncoderMode"), True)
    cm = p.get("AudioCopyMask")
    v["AudioCopyMask"] = list(cm) if isinstance(cm, list) else ["copy:aac", "copy:ac3", "copy:eac3", "copy:truehd",
                                                                  "copy:dts", "copy:dtshd", "copy:mp2", "copy:mp3",
                                                                  "copy:opus", "copy:vorbis", "copy:flac", "copy:alac", "copy:pcm"]
    v["AudioLanguages"] = [str(x) for x in (p.get("AudioLanguageList") or [])]
    templates = []
    for a in p.get("AudioList") or []:
        enc = str(a.get("AudioEncoder") or "copy")
        if enc == "ca_aac":
            enc = "av_aac"
        sr = str(a.get("AudioSamplerate") or "auto")
        templates.append({
            "encoder": enc, "mixdown": str(a.get("AudioMixdown") or "") or None, "bitrate": _i(a.get("AudioBitrate")),
            "samplerate": 0 if sr.lower() == "auto" else _f(sr, 0),
            "quality_mode": _b(a.get("AudioTrackQualityEnable")), "quality": a.get("AudioTrackQuality"),
            "gain": _i(a.get("AudioTrackGainSlider")), "drc": _f(a.get("AudioTrackDRCSlider")),
            "filters": hbx.compact_audio_filters(a.get("AudioFilterList")),   # HandBrake 1.12 (2.17.0-dev.1)
        })
    v["AudioTemplates"] = templates
    # titulky
    sb = str(p.get("SubtitleTrackSelectionBehavior") or "none").lower()
    v["SubMode"] = sb if sb in ("first", "all") else "none"
    v["SubBurn"] = str(p.get("SubtitleBurnBehavior") or "none").lower()
    v["SubNamePassthru"] = _b(p.get("SubtitleTrackNamePassthru"))
    v["SubAddCC"] = _b(p.get("SubtitleAddCC"))
    v["SubFAS"] = _b(p.get("SubtitleAddForeignAudioSearch"))
    v["SubLanguages"] = [str(x) for x in (p.get("SubtitleLanguageList") or [])]
    v["IncludeChapterMarkers"] = _b(p.get("ChapterMarkers"), True)
    return v


def padding_obj(top, bottom, left, right, color="black", mode=0) -> dict:
    """Okraje jako ve frontě GUI: X = vlevo, Y = nahoře, W = vlevo + vpravo, H = nahoře + dole."""
    top, bottom, left, right = int(top or 0), int(bottom or 0), int(left or 0), int(right or 0)
    return {"Color": str(color or "black"), "Mode": int(mode or 0), "X": left, "Y": top, "W": left + right,
            "H": top + bottom, "Bottom": bottom, "Right": right}


def _pad_mode(m) -> int:
    s = str(m or "none").lower()
    return {"none": 0, "fill-height": 1, "fillheight": 1, "fill-width": 2, "fillwidth": 2, "fill": 3,
            "custom": 4}.get(s, _i(s, 0))


# ==============================================================================
# Rozměry podle titulu (jako GUI po výběru titulu: PictureSettingsViewModel.SetSource)
# ==============================================================================
def apply_picture(task: dict, sti: dict, changed: str = "width") -> dict:
    """Spočítá Width / Height / PixelAspect / DisplayWidth úlohy z ořezu, limitu a anamorfního režimu."""
    res = sti.get("Resolution") or {}
    sw, sh = int(res.get("Width") or 0), int(res.get("Height") or 0)
    pv = sti.get("ParVal") or {}
    spar = (int(pv.get("Width") or 1), int(pv.get("Height") or 1))
    rot = int(task.get("Rotation") or 0)
    if rot in (90, 270):                               # otočení prohodí rozměry zdroje (GUI RotateGeometry)
        sw, sh = sh, sw
        spar = (spar[1], spar[0])
    c = task.get("Cropping") or {}
    crop = [int(c.get("Top") or 0), int(c.get("Bottom") or 0), int(c.get("Left") or 0), int(c.get("Right") or 0)]
    pd = task.get("Padding") or {}
    pad = [int(pd.get("Y") or 0), int(pd.get("Bottom") or 0), int(pd.get("X") or 0), int(pd.get("Right") or 0)]
    if not int(pd.get("Mode") or 0):
        pad = [0, 0, 0, 0]
    mode = int(task.get("Anamorphic") or 0)
    mw = int(task.get("MaxWidth") or 0)
    mh = int(task.get("MaxHeight") or 0)
    keep = {"width": KEEP_WIDTH, "height": KEEP_HEIGHT, "display_width": KEEP_DISPLAY_WIDTH,
            "par": KEEP_HEIGHT, "pad": KEEP_PAD}.get(changed, 0)
    if task.get("KeepDisplayAspect", True):
        keep |= KEEP_DISPLAY_ASPECT
    flags = (GEO_SCALE_UP if task.get("AllowUpscaling") else 0) | (GEO_SCALE_BEST if task.get("OptimalSize") else 0)
    if changed == "source":
        cw, ch = sw - crop[2] - crop[3], sh - crop[0] - crop[1]
        task["Width"] = _mod(min(cw, mw) if mw else cw, 2)
        task["Height"] = _mod(min(ch, mh) if mh else ch, 2)
        keep = KEEP_WIDTH | (KEEP_DISPLAY_ASPECT if task.get("KeepDisplayAspect", True) else 0)
    gpar = (1, 1) if mode == ANAM_NONE else (int(task.get("PixelAspectX") or 1), int(task.get("PixelAspectY") or 1))
    gpar = _reduce(*gpar)
    w, h, pn, pdn = anamorphic_size(sw, sh, spar, crop, pad, mw, mh, mode, keep, flags,
                                    int(task.get("Width") or sw), int(task.get("Height") or sh), gpar,
                                    float(task.get("DisplayWidth") or 0), int(task.get("Height") or sh))
    task["Width"], task["Height"] = w, h
    task["PixelAspectX"], task["PixelAspectY"] = pn or 1, pdn or 1
    task["DisplayWidth"] = int(round(w * (pn or 1) / (pdn or 1)))
    return task


# ==============================================================================
# Zvuk a titulky – výběr stop jako HandBrake GUI
# ==============================================================================
def _lang_match(track_code: str, codes) -> bool:
    return str(track_code or "") in codes


_MIX_CH = {"mono": 1, "left_only": 1, "right_only": 1, "stereo": 2, "dpl1": 2, "dpl2": 2, "5point1": 6, "6point1": 7,
           "7point1": 8, "5_2_lfe": 8, "3point0": 3, "4point0": 4, "quad": 4, "7point1_sdds": 8}   # + HandBrake 1.12
# Výchozí datový tok HandBrake pro AC3 / E-AC3 podle mixu (stereo 224, mono 96) – po snížení mixu podle zdroje
_AC3_MIX_BR = {1: 96, 2: 224}


def make_audio_track(src: dict, tmpl: dict, copy_mask_shorts, fallback: str, mux: int, name_passthru: bool) -> dict:
    """Jedna zvuková stopa podle šablony presetu (GUI AudioTrack(template, sourceTrack, …)).
    2.16.0-dev.14: stopa LPCM / PCM s Auto Passthru zůstane „copy“ jako v HandBrake GUI (V1) – co z ní vznikne, rozhodne
    doplněk LPCM 1:1 (úloha → preset → Nastavení) až na workeru; ruční „copy:pcm“ (LPCM 1:1 u stopy) zůstane taky.
    Mix nad počet kanálů zdroje se sníží (V2: stereo zdroj s šablonou 5.1 = stereo, AC3 pak 224 kb/s, ne 448)."""
    enc = hc.audio_encoder(tmpl.get("encoder")) or hc.audio_encoder("copy")
    codec = int(src.get("Codec") or 0)
    pcm = hc.is_pcm_source(src)
    if enc["IsPassthru"]:
        if pcm and enc["ShortName"] in ("copy", "copy:pcm"):
            pass
        elif enc["IsAutoPassthru"]:
            enc = hc.autopassthru_encoder(codec, hc.copy_mask_of(copy_mask_shorts), fallback, mux)
        elif not hc.passthru_compatible(codec, enc):
            enc = hc.passthru_fallback(enc["ShortName"]) or hc.audio_encoder(fallback) or hc.audio_encoder("ac3")
    tr = {"ScannedTrack": copy.deepcopy(src), "DRC": tmpl.get("drc") or 0, "Gain": int(tmpl.get("gain") or 0),
          "Encoder": enc}
    mix = tmpl.get("mixdown") or "dpl2"
    reduced = 0
    if not enc["IsPassthru"]:
        if not mix or mix == "none":
            mix = hc.default_mixdown(enc, src.get("ChannelLayout"))
        src_ch = hc.layout_channels(src.get("ChannelLayout")) if src.get("ChannelLayout") else 0
        if 0 < src_ch <= 2 and _MIX_CH.get(mix, 2) > src_ch:
            mix = "stereo" if src_ch == 2 else "mono"
            reduced = src_ch
        tr["MixDown"] = mix
    sr = tmpl.get("samplerate") or 0
    tr["SampleRate"] = int(sr) if float(sr).is_integer() else sr
    tr["EncoderRateType"] = 1 if tmpl.get("quality_mode") else 0
    br = int(tmpl.get("bitrate") or 0)
    if not enc["IsPassthru"]:
        if reduced and enc["ShortName"] in ("ac3", "eac3") and br > _AC3_MIX_BR[reduced]:
            br = _AC3_MIX_BR[reduced]
        elif br <= 0 and enc["ShortName"] in ("ac3", "eac3"):     # bez datového toku = výchozí HandBrake podle mixu
            br = _AC3_MIX_BR.get(_MIX_CH.get(tr["MixDown"], 6), 448)
        allowed = hc.audio_bitrates(enc["ShortName"])
        if br not in allowed and allowed:
            br = 448 if 448 in allowed else allowed[-1]
    tr["Bitrate"] = br
    q = tmpl.get("quality")
    tr["Quality"] = q if q is not None else -1
    afl = hbx.compact_audio_filters(tmpl.get("filters"))
    if afl and not enc["IsPassthru"]:
        tr["AudioFilters"] = afl               # zvukové filtry z presetu HandBrake 1.12 (2.17.0-dev.1)
    if name_passthru and src.get("Name"):
        tr["TrackName"] = src["Name"]
    return tr


def select_audio(sti: dict, v: dict) -> list:
    """Zvukové stopy podle presetu (GUI AudioViewModel.SetupTracks)."""
    srcs = sti.get("AudioTracks") or []
    if not srcs:
        return []
    mux = v["container"]["mux"]
    langs = [x for x in v["AudioLanguages"] if x != "any"]
    any_lang = "any" in v["AudioLanguages"]
    out = []

    def add(src, templates):
        for tm in templates:
            enc = hc.audio_encoder(tm.get("encoder")) or {}
            fb = hc.audio_encoder(v["AudioFallback"]) or {}
            if fb.get("ShortName") == "none" and enc.get("IsPassthru") and not (int(src.get("Codec") or 0) & int(enc.get("Id") or 0)):
                continue
            out.append(make_audio_track(src, tm, v["AudioCopyMask"], v["AudioFallback"], mux, v["AudioNamePassthru"]))

    # 1) stopa v prvním jazyce presetu (jinak první stopa zdroje) podle všech šablon
    pref = None
    if langs:
        pref = next((s for s in srcs if langs[0] in str(s.get("LanguageCode") or "")), None)
    pref = pref or srcs[0]
    add(pref, v["AudioTemplates"])
    # 2) další stopy v jazycích presetu (v pořadí jazyků)
    ordered = []
    if any_lang:
        ordered = list(srcs)
    else:
        for code in langs:
            ordered.extend(s for s in srcs if s.get("LanguageCode") == code)
    seconds = v["AudioTemplates"][:1] if v["AudioSecondaryFirstOnly"] else v["AudioTemplates"]
    if v["AudioAll"]:
        for s in ordered:
            if any(t["ScannedTrack"].get("TrackNumber") == s.get("TrackNumber") for t in out):
                continue
            add(s, seconds)
    else:
        if any_lang and out:
            return out
        for s in ordered:
            if any(t["ScannedTrack"].get("TrackNumber") == s.get("TrackNumber") for t in out):
                continue
            if any(t["ScannedTrack"].get("LanguageCode") and t["ScannedTrack"]["LanguageCode"] in str(s.get("LanguageCode") or "")
                   for t in out):
                continue
            add(s, seconds)
            if any_lang:
                break
    return out


def fas_source() -> dict:
    return {"SourceId": 0, "TrackNumber": 0, "Language": FAS_LANGUAGE, "LanguageCode": None, "LanguageCodeClean": "",
            "CanBurnIn": False, "CanForce": False, "SubtitleType": 0, "IsFakeForeignAudioScanTrack": True,
            "TypeString": "VobSub"}


def make_subtitle_track(src: dict, name_passthru: bool = False) -> dict:
    st = int(src.get("SubtitleType") or 0)
    # Foreign Audio Scan jde vypálit i vynutit vždy (HandBrake GUI SubtitleTrack.CanBeBurned / CanBeForced);
    # 2.16.0-dev.15 (GUI-2.1.1): dřív editor vypálení při každé úpravě zrušil
    fas = bool(src.get("IsFakeForeignAudioScanTrack"))
    tr = {"Burned": False, "Default": False, "Forced": False, "SourceTrack": copy.deepcopy(src), "SrtOffset": 0,
          "SubtitleType": st, "CanBeForced": bool(src.get("CanForce")) or fas, "CanBeBurned": bool(src.get("CanBurnIn")) or fas,
          "IsSrtSubtitle": False}
    if name_passthru and src.get("Name"):
        tr["Name"] = src["Name"]
    return tr


def select_subtitles(sti: dict, v: dict) -> list:
    """Titulky podle presetu (GUI SubtitlesViewModel.AutomaticSubtitleSelection)."""
    srcs = [s for s in (sti.get("Subtitles") or [])]
    out = []
    mp4 = v["container"]["id"] == 0
    burn = v["SubBurn"]

    def burned_other(keep):
        for t in out:
            if t is not keep:
                t["Burned"] = False

    def add(src, is_fas=False):
        if is_fas and any(t["SourceTrack"].get("IsFakeForeignAudioScanTrack") for t in out):
            return
        tr = make_subtitle_track(src, v["SubNamePassthru"])
        if burn in ("foreign", "foreign_first") and is_fas:
            if mp4 and any(t["Burned"] for t in out):
                tr["Burned"] = False
            else:
                tr["Burned"] = True
                burned_other(tr)
        if not tr["Burned"] and tr["SubtitleType"] == SUB_PGS and mp4:
            if any(t["Burned"] for t in out):
                return
            if tr["CanBeBurned"]:
                tr["Burned"] = True
                burned_other(tr)
        out.append(tr)

    if v["SubFAS"]:
        add(fas_source(), True)
    langs = [x for x in v["SubLanguages"] if x != "any"]
    any_lang = "any" in v["SubLanguages"]
    ordered = []
    if any_lang:
        ordered = list(srcs)
    else:
        for code in langs:
            ordered.extend(s for s in srcs if s.get("LanguageCodeClean") == code)
    if v["SubMode"] == "first":
        for s in ordered:
            if any(t["SourceTrack"] is s or t["SourceTrack"].get("TrackNumber") == s.get("TrackNumber") and not t["SourceTrack"].get("IsFakeForeignAudioScanTrack") for t in out):
                continue
            lc = s.get("LanguageCode") or ""
            if any((t["SourceTrack"].get("LanguageCode") or None) and t["SourceTrack"]["LanguageCode"] in lc for t in out):
                continue
            add(s)
            if any_lang:
                break
    elif v["SubMode"] == "all":
        for s in ordered:
            if any(not t["SourceTrack"].get("IsFakeForeignAudioScanTrack") and t["SourceTrack"].get("TrackNumber") == s.get("TrackNumber") for t in out):
                continue
            add(s)
    if out:
        burn_set = False
        if burn == "none":
            for t in out:
                if t["SourceTrack"].get("IsFakeForeignAudioScanTrack"):
                    t["Forced"] = True
                    break
        elif burn == "foreign":
            for t in out:
                if t["SourceTrack"].get("IsFakeForeignAudioScanTrack"):
                    t["Burned"] = t["Forced"] = True
                    burned_other(t)
                    break
        elif burn == "first":
            for t in out:
                if t["SourceTrack"].get("IsFakeForeignAudioScanTrack"):
                    t["Forced"] = True
                    continue
                if not burn_set:
                    burn_set = True
                    t["Burned"] = True
                    burned_other(t)
        elif burn == "foreign_first":
            for t in out:
                if not burn_set:
                    burn_set = True
                    t["Burned"] = True
                    burned_other(t)
                if t["SourceTrack"].get("IsFakeForeignAudioScanTrack"):
                    t["Burned"] = t["Forced"] = True
                    burned_other(t)
                    break
    if v["SubAddCC"]:
        for s in srcs:
            if int(s.get("SubtitleType") or 0) in (SUB_CC608, SUB_CC708) and \
                    not any(t["SourceTrack"].get("TrackNumber") == s.get("TrackNumber") for t in out):
                add(s)
    return out


# ==============================================================================
# Celá úloha
# ==============================================================================
def video_encoder_for(short: str, lists: dict = None) -> dict:
    """Objekt kodéru videa: zobrazovaný název a bitová hloubka z katalogu kodérů, seznamy z HandBrakeCLI."""
    e = hbe.get_encoder(short)
    disp = (e or {}).get("name") or short
    bits = int((e or {}).get("bits") or 8)
    sid = (e or {}).get("id") or short
    lst = (lists or {}).get(sid) or {}
    presets = lst.get("presets") or list((e or {}).get("presets") or [])
    return hc.video_encoder_obj(sid, disp, bits, presets, lst.get("tunes") or [], lst.get("profiles") or [],
                                lst.get("levels") or [])


DEINT_BY_NAME = {"yadif": DEINT_YADIF, "decomb": DEINT_DECOMB, "bwdif": DEINT_BWDIF}
COMB_BY_NAME = {"off": COMB_OFF, "default": COMB_DEFAULT, "permissive": COMB_PERMISSIVE, "fast": COMB_FAST}


def deint_task_fields(deint: dict = None) -> dict:
    """Pole úlohy (Task) pro odstranění prokládání podle Nastavení → Příprava (2.16.0-dev.15); bez nastavení Bwdif
    s předvolbou Default a detekcí prokládání Default (jako dev.14)."""
    d = deint if isinstance(deint, dict) else {}
    f = d.get("filter") if d.get("filter") in DEINT_BY_NAME else "bwdif"
    p = str(d.get("preset") or "default")
    c = d.get("comb") if d.get("comb") in COMB_BY_NAME else "default"
    return {"DeinterlaceFilter": DEINT_BY_NAME[f], "DeinterlacePreset": hc.filter_obj(f, p, "default", "ShortName"),
            "CustomDeinterlaceSettings": "", "CombDetect": COMB_BY_NAME[c]}


def build_task(sti: dict, preset: dict, *, source: str, destination: str, encoder_lists: dict = None,
               interlace_auto: bool = False, deint: dict = None) -> dict:
    """Nastavení převodu (Task) z presetu a titulu jako HandBrake GUI."""
    v = preset_view(preset)
    chapters = sti.get("Chapters") or []
    t = {
        "Source": source, "Title": int(sti.get("TitleNumber") or 1), "KeepDuplicateTitles": False, "Angle": 1,
        "PointToPointMode": 0, "StartPoint": 1, "EndPoint": max(1, len(chapters)),
        "Destination": destination, "OutputFormat": v["container"]["id"],
        "Optimize": v["Optimize"], "IPod5GSupport": v["IPod5GSupport"], "AlignAVStart": v["AlignAVStart"],
        "Width": 0, "Height": 0, "MaxWidth": v["MaxWidth"], "MaxHeight": v["MaxHeight"],
    }
    ac = sti.get("AutoCropDimensions") or {}
    lc = sti.get("LooseCropDimensions") or {}
    cm = v["CropMode"]
    if cm == CROP_CUSTOM:
        crop = v["PresetCrop"]
    elif cm == CROP_AUTO:
        crop = [ac.get("Top", 0), ac.get("Bottom", 0), ac.get("Left", 0), ac.get("Right", 0)]
    elif cm == CROP_LOOSE:
        crop = [lc.get("Top", 0), lc.get("Bottom", 0), lc.get("Left", 0), lc.get("Right", 0)]
    else:
        crop = [0, 0, 0, 0]
    t["Cropping"] = {"CropMode": cm, "Top": int(crop[0]), "Bottom": int(crop[1]), "Left": int(crop[2]), "Right": int(crop[3])}
    t["Anamorphic"] = v["Anamorphic"]
    t["DisplayWidth"] = v.get("DisplayWidth", 0)
    t["KeepDisplayAspect"] = v["KeepDisplayAspect"]
    t["PixelAspectX"] = v.get("PixelAspectX", 1)
    t["PixelAspectY"] = v.get("PixelAspectY", 1)
    t["AllowUpscaling"] = v["AllowUpscaling"]
    t["OptimalSize"] = v["OptimalSize"]
    for k in ("DeinterlaceFilter", "DeinterlacePreset", "CustomDeinterlaceSettings", "CombDetect", "CustomCombDetect",
              "Detelecine", "CustomDetelecine", "Denoise", "DenoisePreset", "DenoiseTune", "CustomDenoise", "Grayscale",
              "Rotation", "FlipVideo", "Sharpen", "SharpenPreset", "SharpenTune", "SharpenCustom", "DeblockPreset",
              "DeblockTune", "CustomDeblock", "Padding", "Colourspace", "CustomColourspace", "ChromaSmooth",
              "ChromaSmoothTune", "CustomChromaSmooth", "DebandPreset", "CustomDeband"):
        if k in v:
            t[k] = copy.deepcopy(v[k])
    # Volba HB Clusteru (Nastavení): u prokládaného zdroje rovnou zapnout odstranění prokládání (jinak jen doporučit).
    # 2.16.0-dev.14 (R1): Bwdif (Default) + detekce česání (Default) místo Decomb – stejně výběrově (jen snímky, na
    # kterých HandBrake česání najde; progresivní snímky zůstanou), u skutečně prokládaného videa čistší hrany.
    # 2.16.0-dev.15: filtr, předvolba a detekce podle Nastavení → Příprava (deint = {"filter", "preset", "comb"}).
    if interlace_auto and (sti.get("HBC") or {}).get("InterlaceDetected") and t.get("DeinterlaceFilter", 0) == DEINT_OFF:
        t.update(deint_task_fields(deint))
    t["VideoEncodeRateType"] = v["VideoEncodeRateType"]
    t["VideoEncoder"] = video_encoder_for(v["VideoEncoderShort"], encoder_lists)
    t["VideoColourRange"] = v["VideoColourRange"]
    t["VideoProfile"] = {"DisplayName": hc.nice_name(v["VideoProfile"]), "ShortName": v["VideoProfile"]}
    t["VideoLevel"] = {"DisplayName": hc.nice_name(v["VideoLevel"]), "ShortName": v["VideoLevel"]}
    if v["VideoPreset"]:
        t["VideoPreset"] = {"DisplayName": hc.nice_name(v["VideoPreset"]), "ShortName": v["VideoPreset"]}
    t["VideoTunes"] = [{"DisplayName": hc.nice_name(x), "ShortName": x} for x in v["VideoTunes"] if x.lower() != "none"]
    t["ExtraAdvancedArguments"] = v["ExtraAdvancedArguments"]
    t["FramerateMode"] = v["FramerateMode"]
    if v["Framerate"]:
        t["Framerate"] = v["Framerate"]
    t["Quality"] = v["Quality"]
    if v["VideoBitrate"]:
        t["VideoBitrate"] = v["VideoBitrate"]
    t["MultiPass"] = v["MultiPass"]
    t["TurboAnalysisPass"] = v["TurboAnalysisPass"]
    t["PasshtruHDRDynamicMetadata"] = v["PasshtruHDRDynamicMetadata"]
    t["AudioTracks"] = select_audio(sti, v)
    t["AudioPassthruOptions"] = [e for e in (hc.audio_encoder(s) for s in v["AudioCopyMask"]) if e]
    t["AudioFallbackEncoder"] = hc.audio_encoder(v["AudioFallback"]) or hc.audio_encoder("ac3")
    t["SubtitleTracks"] = select_subtitles(sti, v)
    t["IncludeChapterMarkers"] = v["IncludeChapterMarkers"]
    # GUI dá kapitole bez názvu výchozí „Chapter N“ (stejný název zapíše i HandBrakeCLI)
    t["ChapterNames"] = [{"ChapterNumber": c["ChapterNumber"], "Duration": c["Duration"],
                          "ChapterName": c.get("ChapterName") or "Chapter %d" % int(c["ChapterNumber"])} for c in chapters]
    t["PassthruMetadataEnabled"] = v["PassthruMetadataEnabled"]
    md = ((sti.get("HBC") or {}).get("Metadata") or {})
    t["MetaData"] = [{"Annotation": k, "Value": str(val)} for k, val in md.items()] if isinstance(md, dict) else []
    t["CoverArts"] = []
    t["IsPreviewEncode"] = False
    apply_picture(t, sti, "source")
    return t


def statistics_for(sti: dict) -> dict:
    d = sti.get("Duration") or "00:00:00"
    return {"StartTime": "0001-01-01T00:00:00", "StartTimeDisplay": "Not Available",
            "EndTime": "0001-01-01T00:00:00", "EndTimeDisplay": "Not Available",
            "PausedDuration": "00:00:00", "PausedDisplay": "Not Available",
            "Duration": "00:00:00", "DurationDisplay": "Not Available",
            "FinalFileSizeInMegaBytes": 0, "FileSizeDisplay": "Not Available",
            "EncodingSpeed": 0, "EncodingSpeedDisplay": "Not Available", "ContentLength": d, "SourceLength": d}


def build_item(sti: dict, task: dict, preset_name: str, scanned_source_path: str, hbc: dict = None) -> dict:
    """Položka fronty ve tvaru exportu z HandBrake GUI (+ volitelný klíč HBCluster s údaji HB Clusteru)."""
    item = {"TaskId": str(uuid.uuid4()), "TaskType": 0, "ScannedSourcePath": scanned_source_path,
            "SourceTitleInfo": sti, "Status": 0, "Task": task, "Statistics": statistics_for(sti),
            "SelectedPresetKey": preset_name}
    if hbc:
        item["HBCluster"] = hbc
    return item
