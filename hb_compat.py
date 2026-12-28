# ==============================================================================
# HB CLUSTER - ÚLOHY Z HANDBRAKE 1.12 (hb_compat.py, 2.17.0-dev.1)
# ==============================================================================
"""
Co se v HandBrake 1.12 změnilo ve frontách a co s tím dělá Manager:

  - Fronta Windows GUI 1.12 nemá filtry jako pole úlohy (DeinterlaceFilter, Denoise, DeblockPreset…), ale jako seznam
    Task.VideoFilters a u zvukových stop AudioFilters. Manager je při importu převede na pole, jak je zná zbytek
    HB Clusteru (formát GUI do 1.11); nové filtry: Denoise = 3 (BM3D), DebandPreset / CustomDeband a u stop
    AudioFilters (krátký seznam {Name, Preset, Tune, Custom}). Do 2.16 se filtry z takové fronty potichu ztratily.
  - libhb JSON (export fronty pro CLI, fronta Linux GUI) má filtry a mixdowny jako čísla a HandBrake 1.12 je posunul.
    Verze, podle které se čísla čtou, se při importu zapíše do HBCluster.libhb.
  - Úloha, která něco z toho potřebuje (BM3D, Deband, zvukové filtry, mixdown 3.0 / 4.0 / quad), dostane
    Job.hb_min = „1.12“ – Manager ji dá jen workeru s HandBrake 1.12 a novějším.

Stejná pravidla má worker ve workers/worker_core.py (Manager modul workeru nenačítá) – shodu hlídá test t74.
Jen čisté funkce.
"""
import re

HB_112 = (1, 12)
LIBHB_FILTER_NAMES = {
    "1.11": (None, "first", "adapter_vt", "detelecine", "comb_detect", "comb_detect_vt", "decomb", "yadif", "yadif_vt",
             "bwdif", "bwdif_vt", "vfr", "deblock", "hqdn3d", "nlmeans", "chroma_smooth", "chroma_smooth_vt", "rotate",
             "rotate_vt", "render_sub", "crop_scale", "crop_scale_vt", "lapsharp", "lapsharp_vt", "unsharp", "unsharp_vt",
             "grayscale", "grayscale_vt", "pad", "pad_vt", "colorspace", "format", "rpu", "avfilter"),
    "1.12": (None, "first", "adapter", "adapter_vt", "detelecine", "comb_detect", "comb_detect_vt", "decomb", "yadif",
             "yadif_vt", "bwdif", "bwdif_vt", "vfr", "deblock", "deband", "hqdn3d", "bm3d", "nlmeans", "chroma_smooth",
             "chroma_smooth_vt", "rotate", "rotate_vt", "render_sub", "crop_scale", "crop_scale_vt", "lapsharp",
             "lapsharp_vt", "unsharp", "unsharp_vt", "grayscale", "grayscale_vt", "pad", "pad_vt", "colorspace", "format",
             "rpu", "avfilter"),
}
LIBHB_AUDIO_FILTER_IDS = {10002: "adeclick", 10003: "adeclip", 10004: "afftdn", 10005: "anlmdn", 10006: "agate",
                          10007: "acompressor", 10008: "alimiter", 10009: "dialoguenhance", 10010: "crossfeed",
                          10011: "stereowiden", 10012: "loudnorm"}
AUDIO_FILTERS = ("adeclick", "adeclip", "afftdn", "anlmdn", "agate", "acompressor", "alimiter", "dialoguenhance",
                 "crossfeed", "stereowiden", "loudnorm")
AUDIO_FILTER_TUNED = ("acompressor",)
HB_ONLY_112_FILTERS = ("deband", "bm3d")
HB_ENC_112 = ("nvenc_h264_10bit", "qsv_vp9", "qsv_vp9_10bit")   # video kodéry, které HandBrake do 1.11 nezná
GUI_FILTER_NAMES = {"combdetect": "comb_detect", "chromasmooth": "chroma_smooth", "colourspace": "colorspace"}
DN_BM3D = 3
HB_MIX_ORDER = {
    "1.11": ("mono", "left_only", "right_only", "stereo", "dpl1", "dpl2", "5point1", "6point1", "7point1", "7point1_sdds"),
    "1.12": ("mono", "left_only", "right_only", "stereo", "dpl1", "dpl2", "3point0", "4point0", "quad", "5point1",
             "6point1", "7point1", "7point1_sdds"),
}
HB_MIX_CHANNELS = {"mono": 1, "left_only": 1, "right_only": 1, "stereo": 2, "dpl1": 2, "dpl2": 2, "3point0": 3,
                   "4point0": 4, "quad": 4, "5point1": 6, "6point1": 7, "7point1": 8, "7point1_sdds": 8}
HB_MIX_ALIASES = {"6ch": "5point1", "5_2_lfe": "7point1_sdds"}
HB_MIX_NEW_112 = ("3point0", "4point0", "quad")
# Které mixdowny kodér umí (libhb hb_mixdown_has_codec_support) – pro nabídku v editoru (2.17.0-dev.2). Kopie z worker_core
# (HB_ENC_MIXDOWNS_ABOVE_DPL2 a spol.), shodu hlídá t75.
HB_DPL2_AND_BELOW = ("mono", "left_only", "right_only", "stereo", "dpl1", "dpl2")
HB_ENC_MIXDOWNS_ABOVE_DPL2 = {
    "1.11": {
        "av_aac": ("5point1",), "ac3": ("5point1",), "eac3": ("5point1",), "truehd": ("5point1",), "mp3": (),
        "ca_aac": ("5point1", "6point1", "7point1", "7point1_sdds"), "ca_haac": ("5point1", "7point1", "7point1_sdds"),
        "fdk_aac": ("5point1", "7point1"), "fdk_haac": ("5point1", "7point1"),
        "alac16": ("5point1", "6point1", "7point1_sdds"), "alac24": ("5point1", "6point1", "7point1_sdds"),
        "flac16": ("5point1", "6point1", "7point1", "7point1_sdds"), "flac24": ("5point1", "6point1", "7point1", "7point1_sdds"),
        "pcm16": ("5point1", "6point1", "7point1", "7point1_sdds"), "pcm24": ("5point1", "6point1", "7point1", "7point1_sdds"),
        "opus": ("5point1", "6point1", "7point1"), "vorbis": ("5point1", "6point1", "7point1")},
    "1.12": {
        "ac3": ("3point0", "4point0", "quad", "5point1"), "eac3": ("3point0", "4point0", "quad", "5point1"),
        "ca_aac": ("3point0", "4point0", "quad", "5point1", "6point1", "7point1", "7point1_sdds"),
        "ca_haac": ("quad", "5point1", "7point1", "7point1_sdds"),
        "fdk_aac": ("3point0", "4point0", "5point1", "6point1", "7point1"),
        "fdk_haac": ("3point0", "4point0", "5point1", "6point1", "7point1"),
        "av_aac": ("3point0", "4point0", "quad", "5point1", "6point1", "7point1"),
        "alac16": ("3point0", "4point0", "5point1", "6point1", "7point1_sdds"),
        "alac24": ("3point0", "4point0", "5point1", "6point1", "7point1_sdds"),
        "flac16": ("3point0", "4point0", "quad", "5point1", "6point1", "7point1", "7point1_sdds"),
        "flac24": ("3point0", "4point0", "quad", "5point1", "6point1", "7point1", "7point1_sdds"),
        "pcm16": ("3point0", "4point0", "quad", "5point1", "6point1", "7point1", "7point1_sdds"),
        "pcm24": ("3point0", "4point0", "quad", "5point1", "6point1", "7point1", "7point1_sdds"),
        "truehd": ("3point0", "4point0", "5point1"), "mp3": (),
        "opus": ("3point0", "quad", "5point1", "6point1", "7point1"),
        "vorbis": ("3point0", "quad", "5point1", "6point1", "7point1")},
}
HB_ENC_ALIASES = {"ffaac": "av_aac", "ffac3": "ac3", "lame": "mp3", "libvorbis": "vorbis", "ffflac": "flac16", "ffflac24": "flac24"}


def encoder_mixdowns(enc, hb_version="") -> list:
    """Mixdowny, které kodér zvuku umí (pořadí HandBrake verze hb_version); kopie stopy žádné, neznámý kodér všechny."""
    rv = rules_ver(hb_version)
    e = str(enc or "").strip().lower()
    e = HB_ENC_ALIASES.get(e, e)
    if e.startswith("copy") or e in ("", "none"):
        return []
    above = HB_ENC_MIXDOWNS_ABOVE_DPL2[rv].get(e)
    return [m for m in HB_MIX_ORDER[rv] if above is None or m in HB_DPL2_AND_BELOW or m in above]


def version_tuple(ver):
    m = re.match(r"\s*(\d+)\.(\d+)(?:\.(\d+))?", str(ver or ""))
    return (int(m.group(1)), int(m.group(2)), int(m.group(3) or 0)) if m else None


def rules_ver(ver) -> str:
    """„1.12“ pro HandBrake 1.12 a novější, jinak „1.11“ (i neznámá verze)."""
    vt = version_tuple(ver)
    return "1.12" if (vt is not None and vt[:2] >= HB_112) else "1.11"


def ver_at_least(ver, need: str) -> bool:
    """Je verze HandBrake ver aspoň need („1.12“)? Neznámá verze = ne."""
    a, b = version_tuple(ver), version_tuple(need)
    return a is not None and b is not None and a[:2] >= b[:2]


def mixdown_name(mx, libhb_ver: str = "1.11") -> str:
    if isinstance(mx, dict):
        mx = mx.get("ShortName") or mx.get("Id") or mx.get("Name")
    if isinstance(mx, bool) or mx is None:
        return ""
    s = str(mx).strip().lower()
    if re.fullmatch(r"-?\d+", s):
        order = HB_MIX_ORDER.get(libhb_ver) or HB_MIX_ORDER["1.11"]
        n = int(s)
        return order[n - 1] if 1 <= n <= len(order) else ""
    s = HB_MIX_ALIASES.get(s, s)
    return s if s in HB_MIX_CHANNELS else ""


def mixdown_channels(mx, libhb_ver: str = "1.11") -> int:
    return HB_MIX_CHANNELS.get(mixdown_name(mx, libhb_ver), 0)


def _flt_list(node) -> list:
    f = node.get("Filters") if isinstance(node, dict) and isinstance(node.get("Filters"), dict) else {}
    return [x for x in (f.get("FilterList") or []) if isinstance(x, dict)]


def libhb_json_version(job_node: dict, root_item: dict = None, fallback: str = "") -> str:
    """Číslování libhb JSON (stejně jako worker_core.libhb_json_version): HBCluster.libhb, filtr ořezu, zvukové filtry,
    mixdown nad 10; jinak fallback (verze HandBrake, „1.11“ / „1.12“)."""
    r = root_item if isinstance(root_item, dict) else {}
    hbc = r.get("HBCluster") if isinstance(r.get("HBCluster"), dict) else {}
    v = str(hbc.get("libhb") or "")
    if v in HB_MIX_ORDER:
        return v
    jn = job_node if isinstance(job_node, dict) else {}
    for f in _flt_list(jn):
        st = f.get("Settings") if isinstance(f.get("Settings"), dict) else {}
        if any(str(k).startswith("crop-") for k in st):
            try:
                fid = int(f.get("ID"))
            except (TypeError, ValueError):
                continue
            if fid in (20, 21):
                return "1.11"
            if fid in (23, 24):
                return "1.12"
    aud = jn.get("Audio") if isinstance(jn.get("Audio"), dict) else {}
    for a in (aud.get("AudioList") or []):
        if not isinstance(a, dict):
            continue
        if a.get("FilterList"):
            return "1.12"
        try:
            if int(a.get("Mixdown")) > 10:
                return "1.12"
        except (TypeError, ValueError):
            pass
    return rules_ver(fallback)


def libhb_filter_name(fid, ver: str = "1.11") -> str:
    try:
        i = int(fid)
    except (TypeError, ValueError):
        return ""
    names = LIBHB_FILTER_NAMES.get(ver) or LIBHB_FILTER_NAMES["1.11"]
    return (names[i] or "") if 0 <= i < len(names) else ""


def _gui_key(v, field="Key") -> str:
    if isinstance(v, dict):
        v = v.get(field) or v.get("Key") or v.get("ShortName") or ""
    return str(v or "").strip().lower()


def _gui_obj(v, field: str = "Key") -> dict:
    k = _gui_key(v)
    disp = (v.get("DisplayName") if isinstance(v, dict) else "") or k.capitalize()
    return {"DisplayName": disp, field: k}


def gui_filter_short_name(f: dict) -> str:
    if not isinstance(f, dict):
        return ""
    ch = f.get("HandBrakeFilterChoice") if isinstance(f.get("HandBrakeFilterChoice"), dict) else {}
    n = str(ch.get("ShortName") or f.get("ShortName") or f.get("Name") or "").strip().lower()
    if not n:
        try:
            fid = int(f.get("FilterId") if f.get("FilterId") is not None else ch.get("FilterId"))
        except (TypeError, ValueError):
            fid = 0
        n = LIBHB_AUDIO_FILTER_IDS.get(fid) or libhb_filter_name(fid, "1.12")
    return GUI_FILTER_NAMES.get(n, n)


def gui_task_video_filters_to_fields(task: dict) -> dict:
    """Task.VideoFilters z fronty Windows GUI 1.12 → pole úlohy (stejně jako worker_core)."""
    t = task if isinstance(task, dict) else {}
    vf = t.get("VideoFilters")
    if not isinstance(vf, list):
        return t
    off = lambda: {"DisplayName": "Off", "Key": "off"}
    t.update({"DeinterlaceFilter": 0, "CombDetect": 0, "Detelecine": 0, "Denoise": 0, "Sharpen": 0, "Grayscale": False,
              "DeblockPreset": off(), "ChromaSmooth": off(), "Colourspace": off(), "DebandPreset": off()})
    for k in ("DeinterlacePreset", "DenoisePreset", "DenoiseTune", "SharpenPreset", "SharpenTune", "DeblockTune",
              "ChromaSmoothTune"):
        t.pop(k, None)
    for k in ("CustomDeinterlaceSettings", "CustomCombDetect", "CustomDetelecine", "CustomDenoise", "SharpenCustom",
              "CustomDeblock", "CustomColourspace", "CustomChromaSmooth", "CustomDeband"):
        t[k] = ""
    for f in vf:
        n = gui_filter_short_name(f)
        pk, tk = _gui_key(f.get("Preset")), _gui_key(f.get("Tune"))
        cust = str(f.get("CustomOptions") or "").strip()
        if not n or pk == "off":
            continue
        if n in ("decomb", "yadif", "bwdif"):
            t["DeinterlaceFilter"] = {"yadif": 1, "decomb": 2, "bwdif": 3}[n]
            t["DeinterlacePreset"] = {"DisplayName": _gui_obj(f.get("Preset"))["DisplayName"], "ShortName": pk or "default"}
            t["CustomDeinterlaceSettings"] = cust
        elif n == "comb_detect":
            t["CombDetect"] = {"custom": 1, "default": 2, "permissive": 3, "fast": 4}.get(pk, 2)
            t["CustomCombDetect"] = cust
        elif n == "detelecine":
            t["Detelecine"] = 1 if pk == "custom" else 2
            t["CustomDetelecine"] = cust
        elif n in ("hqdn3d", "nlmeans", "bm3d"):
            t["Denoise"] = {"hqdn3d": 1, "nlmeans": 2, "bm3d": DN_BM3D}[n]
            t["DenoisePreset"] = {"DisplayName": _gui_obj(f.get("Preset"))["DisplayName"], "ShortName": pk or "medium"}
            if n == "nlmeans":
                t["DenoiseTune"] = {"DisplayName": _gui_obj(f.get("Tune"))["DisplayName"], "ShortName": tk or "none"}
            t["CustomDenoise"] = cust
        elif n in ("unsharp", "lapsharp"):
            t["Sharpen"] = 1 if n == "unsharp" else 2
            t["SharpenPreset"] = _gui_obj(f.get("Preset"))
            t["SharpenTune"] = _gui_obj(f.get("Tune")) if tk else {"DisplayName": "None", "Key": "none"}
            t["SharpenCustom"] = cust
        elif n == "deblock":
            t["DeblockPreset"] = _gui_obj(f.get("Preset"))
            if tk:
                t["DeblockTune"] = _gui_obj(f.get("Tune"))
            t["CustomDeblock"] = cust
        elif n == "deband":
            t["DebandPreset"] = _gui_obj(f.get("Preset"))
            t["CustomDeband"] = cust
        elif n == "chroma_smooth":
            t["ChromaSmooth"] = _gui_obj(f.get("Preset"))
            t["ChromaSmoothTune"] = _gui_obj(f.get("Tune")) if tk else {"DisplayName": "None", "Key": "none"}
            t["CustomChromaSmooth"] = cust
        elif n == "colorspace":
            t["Colourspace"] = _gui_obj(f.get("Preset"))
            t["CustomColourspace"] = cust
        elif n == "grayscale":
            t["Grayscale"] = True
    t.pop("VideoFilters", None)
    return t


def compact_audio_filters(lst) -> list:
    """Zvukové filtry stopy jako [{"Name", "Preset", "Tune", "Custom"}] (stejně jako worker_core)."""
    out = []
    for f in (lst if isinstance(lst, list) else []):
        if not isinstance(f, dict):
            continue
        if "AudioFilterName" in f:
            n = str(f.get("AudioFilterName") or "").strip().lower()
            pk, tk, cust = (str(f.get("AudioFilterPreset") or "").strip().lower(),
                            str(f.get("AudioFilterTune") or "").strip().lower(), str(f.get("AudioFilterCustom") or "").strip())
        else:
            n = gui_filter_short_name(f)
            pk = _gui_key(f.get("Preset")) if not isinstance(f.get("Preset"), str) else f["Preset"].strip().lower()
            tk = _gui_key(f.get("Tune")) if not isinstance(f.get("Tune"), str) else f["Tune"].strip().lower()
            cust = str(f.get("Custom") if f.get("Custom") is not None else (f.get("CustomOptions") or "")).strip()
        if n not in AUDIO_FILTERS or not pk or pk == "off" or (pk == "custom" and not cust):
            continue
        if any(x["Name"] == n for x in out):
            continue
        out.append({"Name": n, "Preset": pk, "Tune": tk if (n in AUDIO_FILTER_TUNED and tk not in ("", "none")) else "",
                    "Custom": cust if pk == "custom" else ""})
    return out


def preset_audio_filters(compact: list) -> list:
    """Krátký seznam zvukových filtrů → AudioFilterList presetu HandBrake 1.12 (libhb preset.c)."""
    out = []
    for f in compact_audio_filters(compact):
        d = {"AudioFilterName": f["Name"], "AudioFilterPreset": f["Preset"]}
        if f.get("Tune"):
            d["AudioFilterTune"] = f["Tune"]
        if f["Preset"] == "custom":
            d["AudioFilterCustom"] = f["Custom"]
        out.append(d)
    return out


def _libhb_audio_has_filters(track: dict) -> bool:
    for f in (track.get("FilterList") if isinstance(track, dict) and isinstance(track.get("FilterList"), list) else []):
        try:
            if isinstance(f, dict) and int(f.get("ID")) in LIBHB_AUDIO_FILTER_IDS:
                return True
        except (TypeError, ValueError):
            pass
    return False


def job_needs_hb112(job_node: dict, root_item: dict = None) -> list:
    """Co z úlohy umí jen HandBrake 1.12 a novější (stejně jako worker_core.job_needs_hb112)."""
    jn = job_node if isinstance(job_node, dict) else {}
    need = []
    vf = jn.get("VideoFilters")
    if isinstance(vf, list):
        for f in vf:
            n = gui_filter_short_name(f)
            if n in HB_ONLY_112_FILTERS and _gui_key(f.get("Preset")) != "off" and n not in need:
                need.append(n)
    try:
        dn = int(jn.get("Denoise") or 0)
    except (TypeError, ValueError):
        dn = 0
    if dn == DN_BM3D and "bm3d" not in need:
        need.append("bm3d")
    if _gui_key(jn.get("DebandPreset")) not in ("", "off") and "deband" not in need:
        need.append("deband")
    ver = None
    for f in _flt_list(jn):
        if ver is None:
            ver = libhb_json_version(jn, root_item)
        n = libhb_filter_name(f.get("ID"), ver)
        if n in HB_ONLY_112_FILTERS and n not in need:
            need.append(n)
    venc = jn.get("VideoEncoder")
    if venc is None and isinstance(jn.get("Video"), dict):
        venc = jn["Video"].get("Encoder")             # libhb JSON
    venc = _gui_key(venc, "ShortName")
    if venc in HB_ENC_112:
        need.append("encoder:" + venc)
    tracks = jn.get("AudioTracks")
    lv = "1.11"
    if not isinstance(tracks, list):
        tracks = (jn.get("Audio") or {}).get("AudioList") if isinstance(jn.get("Audio"), dict) else []
        lv = ver or libhb_json_version(jn, root_item)
    for t in (tracks or []):
        if not isinstance(t, dict):
            continue
        if (compact_audio_filters(t.get("AudioFilters")) or _libhb_audio_has_filters(t)) and "audio_filters" not in need:
            need.append("audio_filters")
        m = mixdown_name(t.get("MixDown") if t.get("MixDown") is not None else t.get("Mixdown"), lv)
        if m in HB_MIX_NEW_112 and ("mixdown:" + m) not in need:
            need.append("mixdown:" + m)
    return need


def item_and_node(payload):
    pl = payload
    if isinstance(pl, list) and pl:
        pl = pl[0]
    if not isinstance(pl, dict):
        return {}, {}
    jn = pl.get("Task") or pl.get("Job") or pl
    return pl, (jn if isinstance(jn, dict) else {})


def job_hb_min(payload) -> str:
    """Nejnižší verze HandBrake, kterou úloha potřebuje: „1.12“, nebo "" (jakákoli)."""
    try:
        it, jn = item_and_node(payload)
        return "1.12" if job_needs_hb112(jn, it) else ""
    except Exception:            # noqa: BLE001 – údaj navíc nesmí shodit import fronty
        return ""


def normalize_import_item(item: dict, manager_hb: str = "") -> dict:
    """Položka fronty při importu: fronta Windows GUI 1.12 → pole úlohy a krátké zvukové filtry, libhb JSON → zapsané
    číslování (HBCluster.libhb). Mění a vrací item."""
    if not isinstance(item, dict):
        return item
    task = item.get("Task") if isinstance(item.get("Task"), dict) else None
    if task is not None:
        gui_task_video_filters_to_fields(task)
        for a in (task.get("AudioTracks") if isinstance(task.get("AudioTracks"), list) else []):
            if isinstance(a, dict) and "AudioFilters" in a:
                cf = compact_audio_filters(a.get("AudioFilters"))
                if cf:
                    a["AudioFilters"] = cf
                else:
                    a.pop("AudioFilters", None)
        return item
    jn = item.get("Job") if isinstance(item.get("Job"), dict) else None
    if jn is None and isinstance(item.get("Video"), dict) and isinstance(item.get("Source"), dict):
        jn = item                                  # libhb JSON bez obalu {"Job": …}
    if jn is not None and (_flt_list(jn) or isinstance(jn.get("Audio"), dict)):
        hbc = item.get("HBCluster") if isinstance(item.get("HBCluster"), dict) else {}
        if not hbc.get("libhb"):
            hbc["libhb"] = libhb_json_version(jn, None, manager_hb)
            item["HBCluster"] = hbc
    return item
