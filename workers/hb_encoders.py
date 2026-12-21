# ==============================================================================
# HB CLUSTER - KATALOG VIDEO KODÉRŮ HANDBRAKE (workers/hb_encoders.py)
# ==============================================================================
"""
Jediný seznam video kodérů HandBrake, se kterými HB Cluster počítá (2.14.0).

Ověřeno proti zdrojákům HandBrake 1.11.2 (a 1.12.0 – kodéry s "hb_min": "1.12", 2.17.0-dev.1):
  - názvy a kodeky: libhb/common.c (hb_video_encoders[]),
  - rozsah a název kvality: libhb/common.c (hb_video_quality_get_limits / _get_name),
    pro Intel QSV libhb/qsv_common.c (hb_qsv_video_quality_get_limits),
  - předvolby: libhb/encavcodec.c (h26x_nvenc_preset_names), handbrake/qsv_common.h (hb_qsv_preset_names2),
    handbrake/vce_common.h (hb_vce_preset_names, hb_vce_av1_preset_names), handbrake/av1_common.h (SVT-AV1),
  - dvouprůchod: libhb/common.c (hb_video_multipass_is_supported) – kodéry grafiky ho nepodporují vůbec.

Kdo seznam používá:
  - Manager: štítek „na čem úloha pojede“ (CPU / NVIDIA / Intel / AMD), filtr, přidělování úloh grafice,
  - budoucí zakládání úloh ve webu (nabídne jen kodéry, které má v clusteru aspoň jeden worker ověřené),
  - workery: test grafiky (2.14 – které kodéry zkoušet podle výrobce).

HandBrake hledá kodér podle krátkého názvu (short name) i podle zobrazovaného názvu, bez ohledu na velká
a malá písmena (hb_video_encoder_get_from_name) – get_encoder() dělá totéž.
Tento modul nesmí nic importovat z Manageru ani z workerů (používají ho oba).
"""

# Na čem kodér běží
DEVICE_CPU = "cpu"
DEVICE_NVIDIA = "nvidia"   # NVENC
DEVICE_INTEL = "intel"     # Quick Sync Video (QSV)
DEVICE_AMD = "amd"         # VCN / VCE (AMF)
DEVICE_MF = "mf"           # Windows MediaFoundation – jen Windows na ARM (HB Cluster takový worker nemá)
DEVICE_APPLE = "apple"     # VideoToolbox – jen macOS (HB Cluster takový worker nemá)

GPU_DEVICES = (DEVICE_NVIDIA, DEVICE_INTEL, DEVICE_AMD)
# Výrobci, pro které umí HB Cluster mít workera (ostatní hardwarové kodéry nikdo nepřevede)
WORKER_DEVICES = (DEVICE_CPU,) + GPU_DEVICES
ALL_DEVICES = WORKER_DEVICES + (DEVICE_MF, DEVICE_APPLE)

DEVICE_LABELS = {
    DEVICE_CPU: "CPU",
    DEVICE_NVIDIA: "NVIDIA",
    DEVICE_INTEL: "Intel",
    DEVICE_AMD: "AMD",
    DEVICE_MF: "MediaFoundation",
    DEVICE_APPLE: "Apple",
}

_X26X_PRESETS = ("ultrafast", "superfast", "veryfast", "faster", "fast", "medium", "slow", "slower", "veryslow", "placebo")
_SVT_PRESETS = ("10", "9", "8", "7", "6", "5", "4", "3", "2", "1", "0", "-1")
_NVENC_PRESETS = ("fastest", "faster", "fast", "medium", "slow", "slower", "slowest")
_QSV_PRESETS = ("speed", "balanced", "quality")          # starší Intel (před Haswellem) jen speed, balanced
_VCE_PRESETS = ("speed", "balanced", "quality")
_VCE_AV1_PRESETS = ("speed", "balanced", "quality", "high quality")
_VPX_PRESETS = ("veryfast", "faster", "fast", "medium", "slow", "slower", "veryslow")
_MF_PRESETS = ("default",)


def _e(eid, name, codec, bits, device, q_name, q_min, q_max, q_step, presets=(), multipass=False, hb_min=""):
    return {
        "hb_min": hb_min,          # nejnižší verze HandBrake, která kodér má ("" = HandBrake 1.11)
        "id": eid,                 # krátký název pro HandBrakeCLI -e
        "name": name,              # zobrazovaný název v HandBrake
        "codec": codec,            # h264 / h265 / av1 / …
        "bits": bits,              # bitová hloubka
        "device": device,          # cpu / nvidia / intel / amd / mf / apple
        "hw": device != DEVICE_CPU,
        "quality": {"name": q_name, "min": q_min, "max": q_max, "step": q_step} if q_name else None,
        "presets": list(presets),
        "multipass": multipass,    # HandBrake umí dvouprůchod (u kvality CQ/RF jen VP9 a FFV1)
    }


ENCODERS = [
    # --- AV1 ---
    _e("svt_av1", "AV1 (SVT)", "av1", 8, DEVICE_CPU, "RF", 0, 70, 0.25, _SVT_PRESETS, True),
    _e("svt_av1_10bit", "AV1 10-bit (SVT)", "av1", 10, DEVICE_CPU, "RF", 0, 70, 0.25, _SVT_PRESETS, True),
    _e("qsv_av1", "AV1 (Intel QSV)", "av1", 8, DEVICE_INTEL, "ICQ", 0, 51, 1, _QSV_PRESETS),
    _e("qsv_av1_10bit", "AV1 10-bit (Intel QSV)", "av1", 10, DEVICE_INTEL, "ICQ", 0, 51, 1, _QSV_PRESETS),
    _e("nvenc_av1", "AV1 (NVEnc)", "av1", 8, DEVICE_NVIDIA, "CQ", 1, 63, 0.1, _NVENC_PRESETS),
    _e("nvenc_av1_10bit", "AV1 10-bit (NVEnc)", "av1", 10, DEVICE_NVIDIA, "CQ", 1, 63, 0.1, _NVENC_PRESETS),
    _e("vce_av1", "AV1 (AMD VCE)", "av1", 8, DEVICE_AMD, "CQ", 0, 255, 1, _VCE_AV1_PRESETS),
    _e("vce_av1_10bit", "AV1 10-bit (AMD VCE)", "av1", 10, DEVICE_AMD, "CQ", 0, 255, 1, _VCE_AV1_PRESETS),
    _e("mf_av1", "AV1 (MediaFoundation)", "av1", 8, DEVICE_MF, "Quality", 0, 100, 1, _MF_PRESETS),
    # --- H.264 ---
    _e("x264", "H.264 (x264)", "h264", 8, DEVICE_CPU, "RF", 0, 51, 0.1, _X26X_PRESETS, True),
    _e("x264_10bit", "H.264 10-bit (x264)", "h264", 10, DEVICE_CPU, "RF", -12, 51, 0.1, _X26X_PRESETS, True),
    _e("qsv_h264", "H.264 (Intel QSV)", "h264", 8, DEVICE_INTEL, "ICQ", 0, 51, 1, _QSV_PRESETS),
    _e("vce_h264", "H.264 (AMD VCE)", "h264", 8, DEVICE_AMD, "CQ", 0, 51, 0.1, _VCE_PRESETS),
    _e("nvenc_h264", "H.264 (NVEnc)", "h264", 8, DEVICE_NVIDIA, "CQ", 1, 51, 0.1, _NVENC_PRESETS),
    # HandBrake 1.12 (2.17.0-dev.1): H.264 10 bit na grafice NVIDIA – jen Blackwell (RTX 50) a novější
    _e("nvenc_h264_10bit", "H.264 10-bit (NVEnc)", "h264", 10, DEVICE_NVIDIA, "CQ", 1, 51, 0.1, _NVENC_PRESETS, hb_min="1.12"),
    _e("mf_h264", "H.264 (MediaFoundation)", "h264", 8, DEVICE_MF, "Quality", 0, 100, 1, _MF_PRESETS),
    _e("vt_h264", "H.264 (VideoToolbox)", "h264", 8, DEVICE_APPLE, "CQ", 0, 100, 1),
    # --- H.265 ---
    _e("x265", "H.265 (x265)", "h265", 8, DEVICE_CPU, "RF", 0, 51, 0.1, _X26X_PRESETS, True),
    _e("x265_10bit", "H.265 10-bit (x265)", "h265", 10, DEVICE_CPU, "RF", -12, 51, 0.1, _X26X_PRESETS, True),
    _e("x265_12bit", "H.265 12-bit (x265)", "h265", 12, DEVICE_CPU, "RF", -24, 51, 0.1, _X26X_PRESETS, True),
    _e("x265_16bit", "H.265 16-bit (x265)", "h265", 16, DEVICE_CPU, "RF", -48, 51, 0.1, _X26X_PRESETS, True),
    _e("qsv_h265", "H.265 (Intel QSV)", "h265", 8, DEVICE_INTEL, "ICQ", 0, 51, 1, _QSV_PRESETS),
    _e("qsv_h265_10bit", "H.265 10-bit (Intel QSV)", "h265", 10, DEVICE_INTEL, "ICQ", 0, 51, 1, _QSV_PRESETS),
    _e("vce_h265", "H.265 (AMD VCE)", "h265", 8, DEVICE_AMD, "CQ", 0, 51, 0.1, _VCE_PRESETS),
    _e("vce_h265_10bit", "H.265 10-bit (AMD VCE)", "h265", 10, DEVICE_AMD, "CQ", 0, 51, 0.1, _VCE_PRESETS),
    _e("nvenc_h265", "H.265 (NVEnc)", "h265", 8, DEVICE_NVIDIA, "CQ", 1, 51, 0.1, _NVENC_PRESETS),
    _e("nvenc_h265_10bit", "H.265 10-bit (NVEnc)", "h265", 10, DEVICE_NVIDIA, "CQ", 1, 51, 0.1, _NVENC_PRESETS),
    _e("mf_h265", "H.265 (MediaFoundation)", "h265", 8, DEVICE_MF, "Quality", 0, 100, 1, _MF_PRESETS),
    _e("vt_h265", "H.265 (VideoToolbox)", "h265", 8, DEVICE_APPLE, "CQ", 0, 100, 1),
    _e("vt_h265_10bit", "H.265 10-bit (VideoToolbox)", "h265", 10, DEVICE_APPLE, "CQ", 0, 100, 1),
    # --- ostatní (jen CPU, kromě ProRes přes VideoToolbox) ---
    _e("mpeg4", "MPEG-4", "mpeg4", 8, DEVICE_CPU, "QP", 1, 31, 1, (), True),
    _e("mpeg2", "MPEG-2", "mpeg2", 8, DEVICE_CPU, "QP", 1, 31, 1, (), True),
    _e("VP8", "VP8", "vp8", 8, DEVICE_CPU, "CQ", 0, 63, 1, _VPX_PRESETS, True),
    _e("VP9", "VP9", "vp9", 8, DEVICE_CPU, "CQ", 0, 63, 1, _VPX_PRESETS, True),
    _e("VP9_10bit", "VP9 10-bit", "vp9", 10, DEVICE_CPU, "CQ", 0, 63, 1, _VPX_PRESETS, True),
    # HandBrake 1.12 (2.17.0-dev.1): VP9 na grafice Intel (kvalita jen CQP 0–255, libhb/qsv_common.c)
    _e("qsv_vp9", "VP9 (Intel QSV)", "vp9", 8, DEVICE_INTEL, "CQP", 0, 255, 1, _QSV_PRESETS, hb_min="1.12"),
    _e("qsv_vp9_10bit", "VP9 10-bit (Intel QSV)", "vp9", 10, DEVICE_INTEL, "CQP", 0, 255, 1, _QSV_PRESETS, hb_min="1.12"),
    _e("ffv1", "FFV1", "ffv1", 8, DEVICE_CPU, None, 0, 0, 1, ("default", "preservation"), True),
    _e("dnxhr", "DNxHR", "dnxhr", 8, DEVICE_CPU, None, 0, 0, 1),
    _e("dnxhr_10bit", "DNxHR 10-bit", "dnxhr", 10, DEVICE_CPU, None, 0, 0, 1),
    _e("ff_prores", "ProRes", "prores", 10, DEVICE_CPU, None, 0, 0, 1),
    _e("vt_prores", "ProRes (VideoToolbox)", "prores", 10, DEVICE_APPLE, None, 0, 0, 1),
    _e("theora", "Theora", "theora", 8, DEVICE_CPU, "QP", 0, 63, 1, (), True),
]

# Starší / zastaralé názvy, které HandBrake 1.11.2 pořád přijme (v common.c označené jako deprecated)
_ALIASES = {
    "ffmpeg": "mpeg4",
    "ffmpeg4": "mpeg4",
    "ffmpeg2": "mpeg2",
    "libtheora": "theora",
    "prores": "ff_prores",
}

_BY_KEY = {}
for _enc in ENCODERS:
    _BY_KEY[_enc["id"].lower()] = _enc
    _BY_KEY.setdefault(_enc["name"].lower(), _enc)
for _alias, _target in _ALIASES.items():
    _BY_KEY.setdefault(_alias, _BY_KEY[_target.lower()])
del _enc, _alias, _target


def encoder_ref_text(raw) -> str:
    """Kodér z fronty HandBrake jako text: Windows GUI má objekt {ShortName, DisplayName, …},
    libhb JSON a předvolby krátký název, starší záznamy v DB někdy zobrazovaný název."""
    if isinstance(raw, dict):
        raw = raw.get("ShortName") or raw.get("DisplayName") or raw.get("Name") or ""
    return str(raw or "").strip()


def get_encoder(raw):
    """Záznam z katalogu, nebo None (neznámý kodék / nic)."""
    s = encoder_ref_text(raw)
    return _BY_KEY.get(s.lower()) if s else None


def canonical_encoder_id(raw) -> str:
    """Krátký název podle katalogu; neznámý text vrátí beze změny (jen ořezaný)."""
    enc = get_encoder(raw)
    return enc["id"] if enc else encoder_ref_text(raw)


def encoder_device(raw) -> str:
    """Na čem úloha pojede. Prázdný / „default“ = výchozí kodér HandBrake (CPU).
    Neznámý název se odhadne podle stejných značek jako v HandBrake GUI (HBVideoEncoder.IsNVEnc / IsQuickSync / IsVCN)."""
    enc = get_encoder(raw)
    if enc:
        return enc["device"]
    s = encoder_ref_text(raw).lower()
    if not s or s == "default":
        return DEVICE_CPU
    if "nvenc" in s:
        return DEVICE_NVIDIA
    if "qsv" in s:
        return DEVICE_INTEL
    if "vce" in s or "vcn" in s or "amd" in s:
        return DEVICE_AMD
    if s.startswith("mf_") or "mediafoundation" in s:
        return DEVICE_MF
    if s.startswith("vt_") or "videotoolbox" in s:
        return DEVICE_APPLE
    return DEVICE_CPU


def is_gpu_device(device: str) -> bool:
    return device in GPU_DEVICES


def needs_hw_encoder(raw) -> bool:
    """True = úlohu smí převést jen worker, který tento kodér ověřil skutečným testem."""
    return encoder_device(raw) != DEVICE_CPU


def encoder_label(raw) -> str:
    """Zobrazovaný název kodéru (jak ho ukazuje HandBrake), u neznámého původní text."""
    enc = get_encoder(raw)
    return enc["name"] if enc else encoder_ref_text(raw)


def quality_name(raw) -> str:
    """Název stupnice kvality (RF / CQ / ICQ / QP / Quality); neznámý kodér = RF."""
    enc = get_encoder(raw)
    if enc and enc.get("quality"):
        return enc["quality"]["name"]
    return "RF"


def encoders_for_device(device: str):
    """Krátké názvy kodérů jednoho výrobce (pořadí jako v katalogu)."""
    return [e["id"] for e in ENCODERS if e["device"] == device]


def catalog_for_api():
    """Kopie katalogu pro web / API (nikdo zvenku nesmí měnit seznam v paměti)."""
    out = []
    for e in ENCODERS:
        d = dict(e)
        d["presets"] = list(e["presets"])
        d["quality"] = dict(e["quality"]) if e["quality"] else None
        out.append(d)
    return out
