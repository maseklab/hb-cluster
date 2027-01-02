# ==============================================================================
# HB CLUSTER - PRESETY PRO NOVÉ ÚLOHY (presets.py, 2.16.0-dev.3)
# ==============================================================================
"""
Presety v záložce Nové úlohy. Tři druhy (klíč presetu = druh:název / číslo):

  hbc:<název>  presety HB Clusteru – sada x265 autora (4K / 1080p / SD Analog / Digital a 4K Purist) a sada AV1
               (od 2.16.0-dev.23). Jsou v kódu, nejdou přepsat ani smazat (jde z nich udělat vlastní). Popis bere web
               z locales (cs / en).
  hb:<název>   vestavěné presety HandBrake. Manager je bere za běhu ze svého HandBrakeCLI (--preset-list,
               --preset-export) a ukládá do mezipaměti podle verze – do repozitáře se z HandBrake nic nekopíruje.
  user:<číslo> vlastní presety v databázi (tabulka presets): import z HandBrake nebo uložené z editoru.
               Preset leží beze změny ve formátu HandBrake (sloupec data), doplňky HB Clusteru vedle (extras),
               takže export vrátí do HandBrake totéž, co přišlo.

Import (soubor .json z HandBrake → Presety → Exportovat, i víc presetů a složky): limit velikosti, kontrola JSON
a verze, vestavěné presety z GUI (Type 0) se přeskočí, ověření přes HandBrakeCLI Manageru (--preset-import-file -z:
nekompatibilita s verzí HandBrake se ukáže hned). Preset ze starší verze HandBrake HandBrakeCLI převede na
aktuální formát (stejně jako ho převede HandBrake GUI při importu).
"""
import copy
import datetime
import json
import os
import re
import subprocess
import tempfile
import threading
import time
from functools import lru_cache

import eta_model as etm
import hb_catalog as hc

PRESET_VERSION = {"VersionMajor": 72, "VersionMicro": 0, "VersionMinor": 0}   # HandBrake 1.11 (formát presetů)
PRESET_VERSION_KNOWN = 78         # HandBrake 1.12 (2.17.0-dev.1): nejnovější formát presetů, který HB Cluster zná
MAX_IMPORT_BYTES = 5 * 1024 * 1024
MAX_IMPORT_PRESETS = 500
NAME_MAX = 80
CLI_TIMEOUT_S = 60
# S7 (2.16.0-dev.16, AUD-4.2): převod starších presetů (každý jedním spuštěním HandBrakeCLI) nejvýš tak dlouho celkem –
# soubor se stovkami starších presetů dřív blokoval Manager desítky minut a prohlížeč skončil na vypršení času
UPGRADE_BUDGET_S = 60.0

HBC_FOLDER = "HB Cluster"

# ------------------------------------------------------------------------------
# Presety HB Clusteru (sada x265): presety autora (export 8. 12. 2026) s rozhodnutými úpravami
#   - u 1080p anamorfní rozměry Žádné (8. 12. 10:23) – 1080p ze 4K jinak vychází 1920 × 1080 s nečtvercovými body,
#   - jazyky zvuku a titulků presety nemají (2.16.0-dev.24, bod 8.33): platí jazyky z Nastavení → Příprava a doplní je
#     set_languages, i do exportu pro HandBrake; do dev.23 měly všechny češtinu, angličtinu a neurčený jazyk,
#   - ořez automaticky (hodnoty ořezu v presetu se nepoužijí – GUI je u filmu počítá znovu),
#   - 4K Purist (8. 12. 10:33): RF 17, slower, psy-rd 2.0, psy-rdoq 1.5, ostatní jako 4K Analog.
#   - SD Analog / SD Digital (2.16.0-dev.9, autor 10. 12.): DVD a zdroje pod 700 řádků – jako 1080p, ale RF o 2 nižší
#     (17 / 18 – obraz se na televizi zvětšuje 2–4×) a anamorfní rozměry Automaticky (s Žádné by 16:9 PAL DVD
#     720 × 576 vyšlo 720 × 404). Nejvýš 1920 × 1080 jako 1080p – zdroj „pod 700 řádků“ může být i 1280 × 536
#     a nesmí se zmenšit. Prokládané DVD řeší Nastavení „Prokládaný zdroj: zapnout odstranění prokládání rovnou“.
#   - generace 2 (2.17.0-dev.9, autor 23. 12. 2026): x265 4.4 (HandBrake 1.12) změnil vlastní předvolby – slow má bframes 8
#     místo 4 a b-pyramid 2 místo 1, slower b-pyramid 2 místo 1 a intra-64x64. Při stejném RF pak vychází horší obraz
#     (Digital by na stejnou kvalitu potřeboval o 15–21 % větší soubor). Presety proto mají původní hodnoty napsané:
#     s HandBrake 1.11 se nemění nic, s 1.12 je nastavení x265 stejné jako s 1.11.
#   - generace 3 byla jen v alfě 2.20.0-dev.15: medium místo slow a k ní RDOQ ze slow (rdoq-level=2, psy-rdoq=1.0). Od 2.20.0-dev.16
#     zase platí generace 2. Změřeno na krátkých ukázkách ze 41 filmů při stejném RF: čas ×0,51, velikost ×0,99, VMAF NEG −0,15; na
#     stejnou kvalitu by soubor musel být většinou o 3 % větší, u každého pátého vydání o víc než 10 %, v nejhorším případě o 40 %.
#     Nastavení obrazu v těchto presetech se mění jen po velkém rozboru, který schválí autor. Číslo 3 už pro nic jiného nepoužít –
#     nesou ho filmy převedené alfou.
# ------------------------------------------------------------------------------
_X265_OLD = {"digital": "no-sao=1:aq-mode=3:psy-rd=1.0:deblock=-1,-1",                                   # generace 1
             "analog": "no-sao=1:aq-mode=3:psy-rd=1.0:deblock=-1,-1:qcomp=0.65",
             "purist": "no-sao=1:aq-mode=3:psy-rd=2.0:psy-rdoq=1.5:deblock=-1,-1:qcomp=0.65"}
_X265_SLOW = ":b-pyramid=1:bframes=4"                       # hodnoty předvolby slow z x265 v HandBrake 1.11
_X265_SLOWER = ":b-pyramid=1:intra-64x64=0"                 # totéž pro slower (bframes 8 má v obou)
_X265_RDOQ = ":rdoq-level=2:psy-rdoq=1.0"                   # RDOQ ze slow, které měla generace 3 k předvolbě medium
_HBC_BASE = {
    "AlignAVStart": False, "AudioAutomaticNamingBehavior": "unnamed",
    "AudioCopyMask": ["copy:aac", "copy:ac3", "copy:eac3", "copy:truehd", "copy:dts", "copy:dtshd", "copy:opus", "copy:flac"],
    "AudioEncoderFallback": "ac3", "AudioLanguageList": ["any"],
    "AudioList": [{"AudioBitrate": 448, "AudioCompressionLevel": 0, "AudioEncoder": "copy", "AudioMixdown": "5point1",
                   "AudioNormalizeMixLevel": False, "AudioSamplerate": "auto", "AudioTrackDRCSlider": 0,
                   "AudioTrackGainSlider": 0, "AudioTrackQuality": -1, "AudioTrackQualityEnable": False}],
    "AudioSecondaryEncoderMode": True, "AudioTrackNamePassthru": True, "AudioTrackSelectionBehavior": "all",
    "ChapterMarkers": True, "ChildrenArray": [], "Default": False, "FileFormat": "av_mkv", "Folder": False,
    "FolderOpen": False, "MetadataPassthru": True, "Mp4iPodCompatible": False, "Optimize": False,
    "PictureAllowUpscaling": False, "PictureBottomCrop": 0, "PictureChromaSmoothCustom": "",
    "PictureChromaSmoothPreset": "off", "PictureChromaSmoothTune": "none", "PictureColorspaceCustom": "",
    "PictureColorspacePreset": "off", "PictureCombDetectCustom": "", "PictureCombDetectPreset": "off",
    "PictureCropMode": 0, "PictureDARWidth": 0, "PictureDeblockCustom": "strength=strong:thresh=20:blocksize=8",
    "PictureDeblockPreset": "off", "PictureDeblockTune": "medium", "PictureDeinterlaceFilter": "off",
    "PictureDenoiseCustom": "", "PictureDenoiseFilter": "off", "PictureDetelecine": "off", "PictureDetelecineCustom": "",
    "PictureForceHeight": 0, "PictureForceWidth": 0, "PictureHeight": 2160, "PictureItuPAR": False,
    "PictureKeepRatio": True, "PictureLeftCrop": 0, "PicturePAR": "auto", "PicturePARHeight": 0, "PicturePARWidth": 0,
    "PicturePadBottom": 0, "PicturePadColor": "black", "PicturePadLeft": 0, "PicturePadMode": "none",
    "PicturePadRight": 0, "PicturePadTop": 0, "PictureRightCrop": 0, "PictureSharpenCustom": "",
    "PictureSharpenFilter": "off", "PictureSharpenPreset": "medium", "PictureSharpenTune": "none", "PictureTopCrop": 0,
    "PictureUseMaximumSize": True, "PictureWidth": 3840, "PresetDescription": "", "PresetDisabled": False,
    "PresetName": "", "SubtitleAddCC": True, "SubtitleAddForeignAudioSearch": False,
    "SubtitleAddForeignAudioSubtitle": False, "SubtitleBurnBDSub": False, "SubtitleBurnBehavior": "none",
    "SubtitleBurnDVDSub": False, "SubtitleLanguageList": ["any"], "SubtitleTrackNamePassthru": True,
    "SubtitleTrackSelectionBehavior": "all", "Type": 1, "VideoAvgBitrate": 0, "VideoColorMatrixCode": 0,
    "VideoColorRange": "auto", "VideoEncoder": "x265_10bit", "VideoFramerateMode": "vfr", "VideoGrayScale": False,
    "VideoLevel": "auto", "VideoMultiPass": True, "VideoOptionExtra": _X265_OLD["digital"] + _X265_SLOW,
    "VideoPasshtruHDRDynamicMetadata": "all", "VideoPreset": "slow", "VideoProfile": "auto", "VideoQualitySlider": 20,
    "VideoQualityType": 2, "VideoScaler": "swscale", "VideoTune": "", "VideoTurboMultiPass": False,
    "x264UseAdvancedOptions": False,
}
_ANALOG_X265 = _X265_OLD["analog"] + _X265_SLOW
_PURIST_X265 = _X265_OLD["purist"] + _X265_SLOWER
_P1080 = {"PictureWidth": 1920, "PictureHeight": 1080, "PicturePAR": "off"}
_PSD = {"PictureWidth": 1920, "PictureHeight": 1080, "PicturePAR": "auto"}
# ------------------------------------------------------------------------------
# Sada AV1 (2.16.0-dev.23, hodnoty odsouhlasil autor 16. 12. 2026): SVT-AV1 10 bit, předvolba 3, volby jako vestavěné AV1
# presety HandBrake. CRF z měření na skutečných filmech (12/2026): malinko lepší kvalita než H.265
# téže třídy a soubor o 10–22 % menší. SD neměřené – CRF o 2 nižší než 1080p jako u H.265.
# Analog je dvakrát:
#   „Analog“ – kodér zrno z obrazu odstraní a přehrávač ho podle popisu v souboru přidá zpátky (syntéza zrna, film-grain).
#   Soubor je poloviční až třetinový, zrno ale není to původní a je o něco slabší. Síla podle měření: 4K 15 (od 20 výš
#   dělá v silném zrnu šikmé pruhy), 1080p 20; SD neměřené, opatrně 10.
#   „Analog Original Grain“ – obraz i se zrnem. Časový filtr kodéru, který zrno vyhlazuje, je vypnutý (ladění vq): při
#   stejné velikosti a kvalitě zůstalo ve zkoušce 86 % zrna místo 73 %.
# ------------------------------------------------------------------------------
_AV1_OPTS = "enable-variance-boost=1:enable-qm=1:ac-bias=1:tf-strength=1:qp-scale-compress-strength=1:sharpness=1:keyint=10s"
AV1_FILM_GRAIN = {"4k": 15, "1080p": 20, "sd": 10}          # síla syntézy zrna (0–50)
_AV1 = {"VideoEncoder": "svt_av1_10bit", "VideoPreset": "3", "VideoTune": "psnr", "VideoProfile": "main", "VideoMultiPass": False,
        "VideoTurboMultiPass": False, "VideoOptionExtra": _AV1_OPTS}
_AV1_KEEP = {**_AV1, "VideoTune": "vq", "VideoOptionExtra": "keyint=10s:enable-tf=0"}


def _av1_grain(res):
    """Syntéza zrna o síle podle rozlišení."""
    return {**_AV1, "VideoOptionExtra": f"{_AV1_OPTS}:film-grain={AV1_FILM_GRAIN[res]}:film-grain-denoise=1:adaptive-film-grain=1"}


# (název, klíč popisu v locales, změny proti základu)
_HBC_DEFS = [
    ("4K Analog", "preset_desc_hbc_4k_analog", {"VideoQualitySlider": 19, "VideoOptionExtra": _ANALOG_X265}),
    ("4K Digital", "preset_desc_hbc_4k_digital", {}),
    ("1080p Analog", "preset_desc_hbc_1080p_analog", {"VideoQualitySlider": 19, "VideoOptionExtra": _ANALOG_X265,
                                                      "PictureWidth": 1920, "PictureHeight": 1080, "PicturePAR": "off"}),
    ("1080p Digital", "preset_desc_hbc_1080p_digital", {"PictureWidth": 1920, "PictureHeight": 1080, "PicturePAR": "off"}),
    ("SD Analog", "preset_desc_hbc_sd_analog", {"VideoQualitySlider": 17, "VideoOptionExtra": _ANALOG_X265,
                                                "PictureWidth": 1920, "PictureHeight": 1080, "PicturePAR": "auto"}),
    ("SD Digital", "preset_desc_hbc_sd_digital", {"VideoQualitySlider": 18, "PictureWidth": 1920, "PictureHeight": 1080,
                                                  "PicturePAR": "auto"}),
    ("4K Purist", "preset_desc_hbc_4k_purist", {"VideoQualitySlider": 17, "VideoPreset": "slower",
                                                "VideoOptionExtra": _PURIST_X265}),
    ("AV1 4K Analog", "preset_desc_hbc_av1_analog", {**_av1_grain("4k"), "VideoQualitySlider": 21.5}),
    ("AV1 4K Analog Original Grain", "preset_desc_hbc_av1_analog_grain", {**_AV1_KEEP, "VideoQualitySlider": 17}),
    ("AV1 4K Digital", "preset_desc_hbc_av1_digital", {**_AV1, "VideoQualitySlider": 25}),
    ("AV1 1080p Analog", "preset_desc_hbc_av1_analog", {**_av1_grain("1080p"), **_P1080, "VideoQualitySlider": 15}),
    ("AV1 1080p Analog Original Grain", "preset_desc_hbc_av1_analog_grain", {**_AV1_KEEP, **_P1080, "VideoQualitySlider": 14}),
    ("AV1 1080p Digital", "preset_desc_hbc_av1_digital", {**_AV1, **_P1080, "VideoQualitySlider": 18.5}),
    ("AV1 SD Analog", "preset_desc_hbc_av1_analog", {**_av1_grain("sd"), **_PSD, "VideoQualitySlider": 13}),
    ("AV1 SD Analog Original Grain", "preset_desc_hbc_av1_analog_grain", {**_AV1_KEEP, **_PSD, "VideoQualitySlider": 12}),
    ("AV1 SD Digital", "preset_desc_hbc_av1_digital", {**_AV1, **_PSD, "VideoQualitySlider": 16.5}),
]
# Generace presetů HB Clusteru – zapisuje se do výsledného MKV (tag ENCODING_PRESET_VER). Při změně parametrů
# presetu zvýšit o 1 (t43 hlídá otisk parametrů každé generace).
HBC_GEN = {"4K Analog": 2, "4K Digital": 2, "1080p Analog": 2, "1080p Digital": 2, "SD Analog": 2, "SD Digital": 2,
           "4K Purist": 2, "AV1 4K Analog": 1, "AV1 4K Analog Original Grain": 1, "AV1 4K Digital": 1, "AV1 1080p Analog": 1,
           "AV1 1080p Analog Original Grain": 1, "AV1 1080p Digital": 1, "AV1 SD Analog": 1, "AV1 SD Analog Original Grain": 1,
           "AV1 SD Digital": 1}
# Předvolba a volby kodéru jiných generací: úloha z presetu této generace, která je má beze změny, dostane při startu Manageru dnešní
# (job_editor.refresh_hbc_presets) – {název: {generace: (předvolba, volby)}}
HBC_OLD_EXTRA = {n: ({1: ("slower", _X265_OLD["purist"])} if n.endswith("Purist") else {1: ("slow", x), 3: ("medium", x + _X265_SLOW + _X265_RDOQ)})
                 for n, x in ((n, _X265_OLD["analog" if n.endswith("Analog") else "digital"]) for n in HBC_GEN if not n.startswith("AV1"))}
# Popisy pro export a pro případ, že web locales nemá (česky / anglicky)
HBC_DESC = {
    "preset_desc_hbc_4k_analog": (
        "Krotitel 35mm zrna v Ultra HD. Pro filmy natočené na film: do roku 2000 téměř všechny, digitál převládl až kolem "
        "roku 2013; na film točí i později např. Nolan, Tarantino nebo Spielberg.",
        "Tamer of 35mm grain in Ultra HD. For films shot on film: nearly all until 2000, digital took over around 2013; "
        "some directors still shoot on film (e.g. Nolan, Tarantino or Spielberg)."),
    "preset_desc_hbc_1080p_analog": (
        "Filmové zrno a devadesátky. Pro filmy natočené na film (do roku 2000 téměř všechny, digitál převládl až kolem "
        "roku 2013).",
        "Film grain and the nineties. For films shot on film (nearly all until 2000, digital took over around 2013)."),
    "preset_desc_hbc_4k_digital": (
        "Moderní blockbustery a CGI. Pro filmy natočené digitálně (většina od roku 2013) a animované filmy.",
        "Modern blockbusters and CGI. For films shot digitally (most since 2013) and animated films."),
    "preset_desc_hbc_1080p_digital": (
        "Čistý obraz a moderní filmy. Pro filmy natočené digitálně a animované filmy.",
        "Clean picture and modern films. For films shot digitally and animated films."),
    "preset_desc_hbc_sd_analog": (
        "Filmové zrno v nízkém rozlišení. Pro DVD a další SD zdroje natočené na film: nižší RF (obraz se na televizi "
        "zvětšuje) a anamorfní rozměry zůstanou jako ve zdroji.",
        "Film grain in low resolution. For DVDs and other SD sources shot on film: lower RF (the picture gets upscaled "
        "on the TV) and anamorphic dimensions kept as in the source."),
    "preset_desc_hbc_sd_digital": (
        "Čisté DVD a SD. Pro DVD a další SD zdroje natočené digitálně a animované: nižší RF a anamorfní rozměry "
        "zůstanou jako ve zdroji.",
        "Clean DVD and SD. For DVDs and other SD sources shot digitally and animated films: lower RF and anamorphic "
        "dimensions kept as in the source."),
    "preset_desc_hbc_4k_purist": (
        "Nekompromisní srdcovky. Nejvyšší kvalita pro nejoblíbenější filmy – větší soubor a mnohem delší převod.",
        "Uncompromising favourites. Top quality for your most beloved films – bigger files and much longer encodes."),
    "preset_desc_hbc_av1_analog": (
        "Filmy natočené na film, zrno přidá přehrávač: kodér ho z obrazu odstraní, uloží si jeho popis a při "
        "přehrávání se přidá zpátky. Soubor bývá poloviční až třetinový proti H.265; zrno vypadá podobně, není ale "
        "původní a bývá o něco slabší. Přehrávač nebo televize musí AV1 umět.",
        "Films shot on film, the player adds the grain: the encoder removes it, stores its description and it is "
        "added back during playback. Files are usually half to a third of the H.265 size; the grain looks alike, but "
        "is not the original one and tends to be a bit weaker. The player or TV must support AV1."),
    "preset_desc_hbc_av1_analog_grain": (
        "Filmy natočené na film s původním zrnem: převádí se s obrazem, je to tedy skutečné zrno z filmu, jen "
        "kompresí trochu zjemní. Soubor je o 10 až 20 % menší než H.265. Přehrávač nebo televize musí AV1 umět.",
        "Films shot on film with the original grain: it is encoded with the picture, so it is the real grain from "
        "the film, only slightly softened by the compression. Files are 10 to 20 % smaller than H.265. The player or "
        "TV must support AV1."),
    "preset_desc_hbc_av1_digital": (
        "Filmy natočené digitálně a animované. Malinko lepší obraz než H.265 a soubor asi o pětinu menší. "
        "Přehrávač nebo televize musí AV1 umět.",
        "Films shot digitally and animated films. Slightly better picture than H.265 and files about a fifth "
        "smaller. The player or TV must support AV1."),
}


def hbc_presets() -> list:
    out = []
    for name, dkey, chg in _HBC_DEFS:
        p = copy.deepcopy(_HBC_BASE)
        p.update(copy.deepcopy(chg))
        p["PresetName"] = name
        out.append({"key": "hbc:" + name, "name": name, "folder": HBC_FOLDER, "kind": "hbc", "desc_key": dkey,
                    "data": p, "set": "av1" if p["VideoEncoder"].startswith("svt_av1") else "x265", "gen": HBC_GEN.get(name, 1)})
    return out


@lru_cache(maxsize=1)
def hbc_opts_keys() -> frozenset:
    """Otisky nastavení kodéru presetů HB Clusteru včetně starších generací – z nich vychází výchozí odhad velikosti a času (eta_model.opts_key)."""
    return frozenset([etm.opts_key(x["data"].get("VideoOptionExtra"), x["data"].get("VideoTune")) for x in hbc_presets()]
                     + [etm.opts_key(o) for g in HBC_OLD_EXTRA.values() for _pre, o in g.values()])


_HBC_BY_KEY = {}


def hbc_preset_entry(key: str):
    """Jeden preset HB Clusteru jako položka hbc_presets() (vlastní kopie) nebo None. Sestaví se jednou – dřív každé
    hledání presetu sestavilo a zkopírovalo všechny (hromadný preset pro stovky úloh, 2.17.0-dev.4)."""
    if not _HBC_BY_KEY:
        _HBC_BY_KEY.update({x["key"]: x for x in hbc_presets()})
    x = _HBC_BY_KEY.get(str(key or ""))
    return copy.deepcopy(x) if x is not None else None


def refresh_task(item: dict, preset_key: str = "", test: bool = False) -> bool:
    """Úloha z presetu HB Clusteru jiné generace: předvolbu a volby kodéru, které si uživatel nezměnil, převede na dnešní
    generaci a číslo generace opraví. True = změněno (test = jen zjistit, nic neměnit)."""
    hbo = item.get("HBCluster") if isinstance(item, dict) else None
    t = item.get("Task") if isinstance(item, dict) else None
    if not isinstance(hbo, dict) or not isinstance(t, dict):
        return False
    key = str(hbo.get("preset_key") or preset_key or "")
    name = key[4:] if key.startswith("hbc:") else ""
    try:
        old = HBC_OLD_EXTRA.get(name, {}).get(int(hbo.get("preset_ver") or 0))
    except (TypeError, ValueError):
        return False
    vp = t.get("VideoPreset")
    speed = str(vp.get("ShortName") if isinstance(vp, dict) else vp or "").lower()
    if old is None or (speed, str(t.get("ExtraAdvancedArguments") or "")) != old:
        return False
    if test:
        return True
    new = hbc_preset_entry(key)["data"]
    t["ExtraAdvancedArguments"] = str(new["VideoOptionExtra"])
    t["VideoPreset"] = {**vp, "DisplayName": hc.nice_name(new["VideoPreset"]), "ShortName": new["VideoPreset"]} if isinstance(vp, dict) else new["VideoPreset"]
    hbo["preset_ver"] = HBC_GEN[name]
    return True


LANGUAGE_KEYS = ("AudioLanguageList", "SubtitleLanguageList")


def set_languages(p: dict, rules: dict):
    """Jazyky presetu HB Clusteru podle pravidel stop (langs, others): vybrané v pořadí; nic nevybráno nebo ostatní
    ponechat = „any“ (HandBrake: všechny jazyky)."""
    r = rules or {}
    lst = list(r.get("langs") or [])
    if not lst or r.get("others") == "keep":
        lst.append("any")
    for k in LANGUAGE_KEYS:
        p[k] = list(lst)


def hbc_description(desc_key: str, lang: str = "cs") -> str:
    d = HBC_DESC.get(desc_key)
    return (d[0] if lang == "cs" else d[1]) if d else ""


# ==============================================================================
# Vestavěné presety HandBrake z HandBrakeCLI (mezipaměť podle HandBrakeCLI)
# ==============================================================================
def _run_cli(cmd, timeout=CLI_TIMEOUT_S, nice=False) -> tuple:
    pre = ["nice", "-n", "10"] if (nice and os.name != "nt" and os.path.exists("/usr/bin/nice")) else []
    try:
        r = hc.tool_procs.run(pre + cmd, capture_output=True, timeout=timeout, stdin=subprocess.DEVNULL)
        return r.returncode, (r.stdout or b"").decode("utf-8", "replace"), (r.stderr or b"").decode("utf-8", "replace")
    except (OSError, subprocess.SubprocessError) as e:
        return -1, "", str(e)


def parse_preset_list(text: str) -> list:
    """Výstup HandBrakeCLI --preset-list → [{"folder", "name", "description"}] (pořadí jako v HandBrake)."""
    out = []
    folder = ""
    cur = None
    for ln in text.splitlines():
        if not ln.strip() or ln.startswith("[") or ln.startswith("Cannot ") or ln.startswith("HandBrake "):
            continue
        if re.match(r"^\S.*/\s*$", ln):
            folder = ln.strip().rstrip("/").strip()
            cur = None
            continue
        m = re.match(r"^ {4}(\S.*)$", ln)
        if m and not ln.startswith("        "):
            cur = {"folder": folder, "name": m.group(1).strip(), "description": ""}
            out.append(cur)
            continue
        if cur is not None and ln.startswith("        "):
            cur["description"] = (cur["description"] + " " + ln.strip()).strip()
    return out


class BuiltinPresets:
    """Seznam vestavěných presetů HandBrake (rychle, jedno volání) a jejich JSON (export po jednom, ~2 s – na pozadí
    dva najednou s nižší prioritou, na požádání hned). Vše v mezipaměti podle HandBrakeCLI (název, čas, velikost)."""

    def __init__(self, cache_root: str, hb_bin_fn):
        self.cache_root = cache_root
        self.hb_bin_fn = hb_bin_fn
        self.lock = threading.Lock()
        self.key = ""
        self.items = []          # [{"folder", "name", "description"}]
        self.data = {}           # name → preset JSON (formát HandBrake, jak ho vypíše HandBrakeCLI)
        self.version = dict(PRESET_VERSION)
        self.loading = False
        self._thread = None
        self._stop = threading.Event()

    def _dir(self) -> str:
        return os.path.join(self.cache_root, re.sub(r"[^A-Za-z0-9._-]", "_", self.key)) if self.key else ""

    def ensure(self, background: bool = True):
        hb = self.hb_bin_fn() or ""
        key = hc._bin_key(hb) if hb else ""
        with self.lock:
            if key == self.key and (self.items or self.loading):
                return
            self.key, self.items, self.data = key, [], {}
        if not key:
            return
        d = self._dir()
        try:
            with open(os.path.join(d, "list.json"), "r", encoding="utf-8") as f:
                lst = json.load(f)
            with self.lock:
                self.items = lst.get("items") or []
                self.version = lst.get("version") or dict(PRESET_VERSION)
            for it in self.items:
                fp = os.path.join(d, _safe_name(it["name"]) + ".json")
                if os.path.exists(fp):
                    with open(fp, "r", encoding="utf-8") as f:
                        self.data[it["name"]] = json.load(f)
        except (OSError, ValueError):
            pass
        if len(self.data) >= len(self.items) and self.items:
            return
        if background:
            self._thread = threading.Thread(target=self._load, args=(hb, key), daemon=True, name="hb-presets")
            self._thread.start()
        else:
            self._load(hb, key)

    def _load(self, hb: str, key: str):
        with self.lock:
            if self.loading:
                return
            self.loading = True
        try:
            d = self._dir()
            os.makedirs(d, exist_ok=True)
            if not self.items:
                rc, out, err = _run_cli([hb, "--preset-list"], nice=True)
                items = [x for x in parse_preset_list(out + "\n" + err) if x["folder"] != "CLI Defaults"]
                if not items:
                    return
                with self.lock:
                    self.items = items
            first = self.export_one(self.items[0]["name"])
            if first is not None:
                with self.lock:
                    lst = {"items": self.items, "version": self.version}
                _write_json(os.path.join(d, "list.json"), lst)
            names = [x["name"] for x in self.items if x["name"] not in self.data]
            lock = threading.Lock()

            def worker():
                while not self._stop.is_set():
                    with lock:
                        if not names:
                            return
                        n = names.pop(0)
                    self.export_one(n)

            ths = [threading.Thread(target=worker, daemon=True) for _ in range(2)]
            for t in ths:
                t.start()
            for t in ths:
                t.join()
        finally:
            with self.lock:
                self.loading = False

    def export_one(self, name: str):
        """JSON jednoho vestavěného presetu (z mezipaměti, jinak HandBrakeCLI -Z … --preset-export)."""
        with self.lock:
            if name in self.data:
                return self.data[name]
            key = self.key
        hb = self.hb_bin_fn() or ""
        if not hb or not key:
            return None
        tmpd = tempfile.mkdtemp(prefix="hbpre-", dir=self.cache_root if os.path.isdir(self.cache_root) else None)
        try:
            out = os.path.join(tmpd, "p.json")
            rc, so, se = _run_cli([hb, "-Z", name, "--preset-export", name, "--preset-export-file", out], nice=True)
            with open(out, "r", encoding="utf-8") as f:
                doc = json.load(f)
            p = (doc.get("PresetList") or [None])[0]
            if not isinstance(p, dict):
                return None
            ver = {k: doc.get(k) for k in ("VersionMajor", "VersionMicro", "VersionMinor") if k in doc}
            with self.lock:
                if self.key != key:
                    return None
                self.data[name] = p
                if ver.get("VersionMajor"):
                    self.version = ver
            _write_json(os.path.join(self._dir(), _safe_name(name) + ".json"), p)
            return p
        except (OSError, ValueError):
            return None
        finally:
            try:
                for fn in os.listdir(tmpd):
                    os.remove(os.path.join(tmpd, fn))
                os.rmdir(tmpd)
            except OSError:
                pass

    def status(self) -> dict:
        with self.lock:
            return {"count": len(self.items), "loaded": len(self.data), "loading": self.loading}

    def stop(self):
        self._stop.set()


def _safe_name(n: str) -> str:
    return re.sub(r"[^A-Za-z0-9._ -]", "_", n).strip() or "preset"


def _write_json(path: str, data):
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        os.replace(tmp, path)
    except OSError:
        pass


# ==============================================================================
# Import a export (formát souboru HandBrake)
# ==============================================================================
class ImportError_(Exception):
    def __init__(self, code: str, detail: str = ""):
        super().__init__(code)
        self.code = code
        self.detail = detail


WALK_MAX_DEPTH = 16


def walk_presets(lst, folder: str = "", _depth: int = 0) -> list:
    """[(složka, preset)] ze seznamu PresetList (složky do hloubky). S7 (2.16.0-dev.16, AUD-4.4): poškozený soubor
    (složky zanořené do hloubky, ChildrenArray jako číslo, název jako objekt) se přeskočí – dřív Manager odpověděl
    chybou 500 místo hlášení o poškozeném souboru."""
    out = []
    if not isinstance(lst, list) or _depth > WALK_MAX_DEPTH:
        return out
    for p in lst:
        if not isinstance(p, dict):
            continue
        name = p.get("PresetName")
        if p.get("Folder"):
            out.extend(walk_presets(p.get("ChildrenArray"), name if isinstance(name, str) and name else folder, _depth + 1))
        elif isinstance(name, str) and name.strip():
            out.append((folder, p))
    return out


def parse_import(raw: bytes) -> tuple:
    """Soubor z HandBrake → (verze, [(složka, preset)]). Vyhodí ImportError_ s kódem chyby."""
    if not raw:
        raise ImportError_("empty")
    if len(raw) > MAX_IMPORT_BYTES:
        raise ImportError_("too_large")
    try:
        doc = json.loads(raw.decode("utf-8-sig"), parse_constant=lambda x: None)
    except (ValueError, UnicodeDecodeError):
        raise ImportError_("bad_json")
    if isinstance(doc, list):
        doc = {"PresetList": doc}
    if not isinstance(doc, dict):
        raise ImportError_("bad_format")
    if "PresetList" not in doc and doc.get("PresetName"):
        doc = {"PresetList": [doc]}
    lst = doc.get("PresetList")
    if not isinstance(lst, list):
        raise ImportError_("bad_format")
    ver = {k: doc.get(k) for k in ("VersionMajor", "VersionMicro", "VersionMinor") if isinstance(doc.get(k), int)}
    items = walk_presets(lst)
    if not items:
        raise ImportError_("no_presets")
    if len(items) > MAX_IMPORT_PRESETS:
        raise ImportError_("too_many")
    return ver, items


def cli_validate(hb: str, ver: dict, items: list, work_dir: str) -> tuple:
    """Ověření přes HandBrakeCLI: soubor s presety se načte (--preset-import-file … -z). Vrátí (seznam načtených názvů,
    text chyby). Presety ze starší verze formátu se navíc převedou na aktuální formát (stejně jako při importu
    v HandBrake GUI) – vrací i {název: převedený preset}."""
    os.makedirs(work_dir, exist_ok=True)
    tmpd = tempfile.mkdtemp(prefix="hbimp-", dir=work_dir)
    upgraded = {}
    try:
        fp = os.path.join(tmpd, "import.json")
        doc = dict(ver or PRESET_VERSION)
        doc["PresetList"] = [{"ChildrenArray": [p for _, p in items], "Folder": True, "PresetName": "HBC Import",
                              "Type": 1}]
        _write_json(fp, doc)
        rc, out, err = _run_cli([hb, "--preset-import-file", fp, "--preset-list"])
        listed = {x["name"] for x in parse_preset_list(out + "\n" + err) if x["folder"] == "HBC Import"}
        errs = [ln.strip() for ln in (out + "\n" + err).splitlines()
                if re.search(r"(error|invalid|failed|unknown|could not)", ln, re.I) and "libnvidia" not in ln]
        major = int((ver or {}).get("VersionMajor") or 0)
        if major and major < PRESET_VERSION["VersionMajor"]:
            # S7 (2.16.0-dev.16, AUD-4.2): každý preset do vlastního souboru a jen s úspěšným převodem (návratový kód
            # 0 a stejný název) – dřív po neúspěšném převodu zůstal soubor předchozího presetu a uložil se pod cizím
            # názvem. Nepřevedený preset → chyba u presetu (kód místo presetu), ne tichý import ve starém formátu.
            t_end = time.monotonic() + UPGRADE_BUDGET_S
            for i, (_, p) in enumerate(items):
                n = p.get("PresetName")
                if n not in listed:
                    continue
                left = t_end - time.monotonic()
                if left <= 0:
                    upgraded[n] = "upgrade_timeout"
                    continue
                o = os.path.join(tmpd, f"up-{i}.json")
                rc2, _, _ = _run_cli([hb, "--preset-import-file", fp, "-Z", n, "--preset-export", n,
                                      "--preset-export-file", o], timeout=max(5.0, min(CLI_TIMEOUT_S, left)))
                got = None
                if rc2 == 0:
                    try:
                        with open(o, "r", encoding="utf-8") as f:
                            first = (json.load(f).get("PresetList") or [None])[0]
                        if isinstance(first, dict) and first.get("PresetName") == n:
                            got = first
                    except (OSError, ValueError, AttributeError):
                        got = None
                upgraded[n] = got if got is not None else "upgrade_failed"
        return listed, " | ".join(errs[:3]), upgraded
    finally:
        try:
            for fn in os.listdir(tmpd):
                os.remove(os.path.join(tmpd, fn))
            os.rmdir(tmpd)
        except OSError:
            pass


def check_preset(p: dict, known_video: set, known_audio: set) -> list:
    """Upozornění k presetu (nebrání importu): kodér, který HandBrake nezná, prázdná volba atd."""
    warn = []
    ve = str(p.get("VideoEncoder") or "")
    if ve and known_video and ve not in known_video:
        warn.append("video_encoder:" + ve)
    for a in p.get("AudioList") or []:
        ae = str((a or {}).get("AudioEncoder") or "")
        if ae and known_audio and ae not in known_audio and ae not in ("ca_aac", "ca_haac"):
            warn.append("audio_encoder:" + ae)
    if str(p.get("FileFormat") or "av_mkv").replace("file", "").strip().lower() not in (
            "av_mkv", "av_mp4", "av_webm", "mkv", "mp4", "webm", "m4v"):
        warn.append("container:" + str(p.get("FileFormat")))
    return warn


def export_doc(presets: list, version: dict = None) -> dict:
    """Soubor pro HandBrake (Presety → Importovat). presets = [(složka, preset)]; složky se zachovají."""
    folders = {}
    order = []
    for folder, p in presets:
        f = folder or "HB Cluster"
        if f not in folders:
            folders[f] = []
            order.append(f)
        q = copy.deepcopy(p)
        q.pop("HBCluster", None)            # výjimky HB Clusteru (okno presetu) HandBrake nezná – nevyvážejí se
        q["Type"] = 1                       # v HandBrake jako vlastní preset (jde upravit)
        q["Default"] = False
        folders[f].append(q)
    doc = dict(version or PRESET_VERSION)
    doc["PresetList"] = [{"ChildrenArray": folders[f], "Folder": True, "FolderOpen": True, "PresetName": f, "Type": 1}
                         for f in order]
    return doc


# ==============================================================================
# Úloha → preset (Uložit jako preset v editoru) a „upraveno“ proti presetu
# ==============================================================================
_DEINT_NAME = {0: "off", 1: "yadif", 2: "decomb", 3: "bwdif"}
_COMB_NAME = {0: "off", 1: "custom", 2: "default", 3: "permissive", 4: "fast"}
_DETEL_NAME = {0: "off", 1: "custom", 2: "default"}
_DN_NAME = {0: "off", 1: "hqdn3d", 2: "nlmeans", 3: "bm3d"}      # 3 = BM3D (HandBrake 1.12, 2.17.0-dev.1)
_SH_NAME = {0: "off", 1: "unsharp", 2: "lapsharp"}
_FR_NAME = {0: "cfr", 1: "pfr", 2: "vfr"}
_HDR_NAME = {0: "none", 2: "hdr10plus", 4: "dolbyvision", 6: "all"}
_PAD_NAME = {0: "none", 1: "fill-height", 2: "fill-width", 3: "fill", 4: "custom"}
_FMT = {0: "av_mp4", 1: "av_mp4", 2: "av_mkv", 3: "av_webm"}


def _k(o, field="Key", default=""):
    return str(o.get(field) or default) if isinstance(o, dict) else str(o or default)


def preset_from_task(task: dict, base: dict, name: str, description: str = "") -> dict:
    """Preset HandBrake z nastavení úlohy (jako „Uložit nový preset“ v GUI): obraz, filtry a video z úlohy, výběr zvuku
    a titulků (jazyky, šablony, chování) ze zdrojového presetu."""
    t = task or {}
    p = copy.deepcopy(base or _HBC_BASE)
    p.pop("HBCluster", None)                # výjimky presetu z okna presetu má každý preset vlastní (2.16.0-dev.17)
    p["PresetName"] = name
    p["PresetDescription"] = description or ""
    p["Type"], p["Default"], p["Folder"], p["ChildrenArray"] = 1, False, False, []
    p["FileFormat"] = _FMT.get(int(t.get("OutputFormat", 2)), "av_mkv")
    p["Optimize"] = bool(t.get("Optimize"))
    p["Mp4iPodCompatible"] = bool(t.get("IPod5GSupport"))
    p["AlignAVStart"] = bool(t.get("AlignAVStart"))
    p["MetadataPassthru"] = t.get("PassthruMetadataEnabled", True) is not False
    p["PictureWidth"] = int(t.get("MaxWidth") or 0)
    p["PictureHeight"] = int(t.get("MaxHeight") or 0)
    c = t.get("Cropping") or {}
    p["PictureCropMode"] = int(c.get("CropMode") or 0)
    if p["PictureCropMode"] == 3:
        p["PictureTopCrop"], p["PictureBottomCrop"] = int(c.get("Top") or 0), int(c.get("Bottom") or 0)
        p["PictureLeftCrop"], p["PictureRightCrop"] = int(c.get("Left") or 0), int(c.get("Right") or 0)
    p["PictureKeepRatio"] = bool(t.get("KeepDisplayAspect", True))
    p["PictureAllowUpscaling"] = bool(t.get("AllowUpscaling"))
    p["PictureUseMaximumSize"] = bool(t.get("OptimalSize", True))
    an = int(t.get("Anamorphic") or 0)
    p["PicturePAR"] = {0: "off", 3: "custom", 4: "auto", 2: "loose"}.get(an, "auto")
    if an == 3:
        p["PictureDARWidth"] = int(float(t.get("DisplayWidth") or 0))
        p["PicturePARWidth"] = int(t.get("PixelAspectX") or 1)
        p["PicturePARHeight"] = int(t.get("PixelAspectY") or 1)
    pd = t.get("Padding") or {}
    p["PicturePadMode"] = _PAD_NAME.get(int(pd.get("Mode") or 0), "none")
    p["PicturePadTop"], p["PicturePadBottom"] = int(pd.get("Y") or 0), int(pd.get("Bottom") or 0)
    p["PicturePadLeft"], p["PicturePadRight"] = int(pd.get("X") or 0), int(pd.get("Right") or 0)
    p["PicturePadColor"] = str(pd.get("Color") or "black")
    p["PictureRotate"] = "angle=%d:hflip=%d" % (int(t.get("Rotation") or 0), 1 if t.get("FlipVideo") else 0)
    p["VideoGrayScale"] = bool(t.get("Grayscale"))
    p["PictureColorspacePreset"] = _k(t.get("Colourspace"), "Key", "off")
    p["PictureColorspaceCustom"] = str(t.get("CustomColourspace") or "")
    p["PictureChromaSmoothPreset"] = _k(t.get("ChromaSmooth"), "Key", "off")
    p["PictureChromaSmoothTune"] = _k(t.get("ChromaSmoothTune"), "Key", "none")
    p["PictureChromaSmoothCustom"] = str(t.get("CustomChromaSmooth") or "")
    p["PictureDeblockPreset"] = _k(t.get("DeblockPreset"), "Key", "off")
    p["PictureDeblockTune"] = _k(t.get("DeblockTune"), "Key", "medium")
    p["PictureDeblockCustom"] = str(t.get("CustomDeblock") or "")
    dbd = _k(t.get("DebandPreset"), "Key", "off")
    if dbd != "off" or "PictureDebandPreset" in p:        # Deband (HandBrake 1.12, 2.17.0-dev.1)
        p["PictureDebandPreset"] = dbd
        p["PictureDebandCustom"] = str(t.get("CustomDeband") or "")
    p["PictureSharpenFilter"] = _SH_NAME.get(int(t.get("Sharpen") or 0), "off")
    p["PictureSharpenPreset"] = _k(t.get("SharpenPreset"), "Key", "medium")
    p["PictureSharpenTune"] = _k(t.get("SharpenTune"), "Key", "none")
    p["PictureSharpenCustom"] = str(t.get("SharpenCustom") or "")
    p["PictureDeinterlaceFilter"] = _DEINT_NAME.get(int(t.get("DeinterlaceFilter") or 0), "off")
    if p["PictureDeinterlaceFilter"] != "off":
        p["PictureDeinterlacePreset"] = _k(t.get("DeinterlacePreset"), "ShortName", "default")
        p["PictureDeinterlaceCustom"] = str(t.get("CustomDeinterlaceSettings") or "")
    p["PictureCombDetectPreset"] = _COMB_NAME.get(int(t.get("CombDetect") or 0), "off")
    p["PictureCombDetectCustom"] = str(t.get("CustomCombDetect") or "")
    p["PictureDetelecine"] = _DETEL_NAME.get(int(t.get("Detelecine") or 0), "off")
    p["PictureDetelecineCustom"] = str(t.get("CustomDetelecine") or "")
    p["PictureDenoiseFilter"] = _DN_NAME.get(int(t.get("Denoise") or 0), "off")
    if p["PictureDenoiseFilter"] != "off":
        p["PictureDenoisePreset"] = _k(t.get("DenoisePreset"), "ShortName", "medium")
        p["PictureDenoiseTune"] = _k(t.get("DenoiseTune"), "ShortName", "none")
    p["PictureDenoiseCustom"] = str(t.get("CustomDenoise") or "")
    if "PictureBM3DPreset" in p:                          # preset HandBrake 1.12 má BM3D zvlášť; filtr úlohy je výš (2.19.0-dev.7)
        p["PictureBM3DPreset"], p["PictureBM3DCustom"] = "off", ""
    ve = t.get("VideoEncoder")
    p["VideoEncoder"] = _k(ve, "ShortName", "x265_10bit")
    p["VideoQualityType"] = int(t.get("VideoEncodeRateType") or 2)
    q = float(t.get("Quality") if t.get("Quality") is not None else 20)
    p["VideoQualitySlider"] = int(q) if q.is_integer() else q
    p["VideoAvgBitrate"] = int(t.get("VideoBitrate") or 0)
    p["VideoMultiPass"] = bool(t.get("MultiPass"))
    p["VideoTurboMultiPass"] = bool(t.get("TurboAnalysisPass"))
    p["VideoPreset"] = _k(t.get("VideoPreset"), "ShortName", "")
    p["VideoTune"] = ",".join(_k(x, "ShortName") for x in (t.get("VideoTunes") or []) if _k(x, "ShortName"))
    p["VideoProfile"] = _k(t.get("VideoProfile"), "ShortName", "auto")
    p["VideoLevel"] = _k(t.get("VideoLevel"), "ShortName", "auto")
    p["VideoOptionExtra"] = str(t.get("ExtraAdvancedArguments") or "")
    fr = t.get("Framerate")
    p["VideoFramerate"] = ("%g" % float(fr)) if fr else "auto"
    p["VideoFramerateMode"] = _FR_NAME.get(int(t.get("FramerateMode") or 0), "vfr")
    if t.get("PasshtruHDRDynamicMetadata") is not None:       # úloha, která to neurčuje, nechá volbu presetu
        p["VideoPasshtruHDRDynamicMetadata"] = _HDR_NAME.get(int(t.get("PasshtruHDRDynamicMetadata") or 0), "all")
    p["VideoColorRange"] = {0: "auto", 1: "limited", 2: "full"}.get(int(t.get("VideoColourRange") or 0), "auto")
    p["ChapterMarkers"] = bool(t.get("IncludeChapterMarkers", True))
    return p


# Klíče presetu, podle kterých GUI pozná „Upraveno“ (obraz, filtry, video – ne výběr stop)
MODIFIED_KEYS = ("FileFormat", "PictureWidth", "PictureHeight", "PictureCropMode", "PictureKeepRatio", "PictureAllowUpscaling",
                 "PictureUseMaximumSize", "PicturePAR", "PicturePadMode", "VideoGrayScale", "PictureColorspacePreset",
                 "PictureChromaSmoothPreset", "PictureDeblockPreset", "PictureDebandPreset", "PictureSharpenFilter",
                 "PictureDeinterlaceFilter",
                 "PictureDetelecine", "PictureDenoiseFilter", "VideoEncoder", "VideoQualityType", "VideoQualitySlider",
                 "VideoAvgBitrate", "VideoPreset", "VideoTune", "VideoProfile", "VideoLevel", "VideoOptionExtra",
                 "VideoFramerate", "VideoFramerateMode", "ChapterMarkers", "Optimize", "AlignAVStart")


def modified_keys(task: dict, preset: dict) -> list:
    """Které volby úlohy se liší od presetu (prázdné = úloha odpovídá presetu)."""
    import job_builder as jb
    a = jb.preset_view(preset_from_task(task, preset, preset.get("PresetName", "")))
    b = jb.preset_view(preset)
    out = []
    pairs = {"FileFormat": ("container",), "PictureWidth": ("MaxWidth",), "PictureHeight": ("MaxHeight",),
             "PictureCropMode": ("CropMode",), "PictureKeepRatio": ("KeepDisplayAspect",),
             "PictureAllowUpscaling": ("AllowUpscaling",), "PictureUseMaximumSize": ("OptimalSize",),
             "PicturePAR": ("Anamorphic",), "PicturePadMode": ("Padding",), "VideoGrayScale": ("Grayscale",),
             "PictureColorspacePreset": ("Colourspace", "CustomColourspace"),
             "PictureChromaSmoothPreset": ("ChromaSmooth", "ChromaSmoothTune", "CustomChromaSmooth"),
             "PictureDeblockPreset": ("DeblockPreset", "DeblockTune"),
             "PictureDebandPreset": ("DebandPreset", "CustomDeband"),
             "PictureSharpenFilter": ("Sharpen", "SharpenPreset", "SharpenTune", "SharpenCustom"),
             "PictureDeinterlaceFilter": ("DeinterlaceFilter", "DeinterlacePreset", "CombDetect"),
             "PictureDetelecine": ("Detelecine",), "PictureDenoiseFilter": ("Denoise", "DenoisePreset", "DenoiseTune"),
             "VideoEncoder": ("VideoEncoderShort",), "VideoQualityType": ("VideoEncodeRateType",),
             "VideoQualitySlider": ("Quality",), "VideoAvgBitrate": ("VideoBitrate",), "VideoPreset": ("VideoPreset",),
             "VideoTune": ("VideoTunes",), "VideoProfile": ("VideoProfile",), "VideoLevel": ("VideoLevel",),
             "VideoOptionExtra": ("ExtraAdvancedArguments",), "VideoFramerate": ("Framerate",),
             "VideoFramerateMode": ("FramerateMode",), "ChapterMarkers": ("IncludeChapterMarkers",),
             "Optimize": ("Optimize",), "AlignAVStart": ("AlignAVStart",)}
    for k in MODIFIED_KEYS:
        for vk in pairs.get(k, ()):
            if json.dumps(a.get(vk), sort_keys=True, default=str) != json.dumps(b.get(vk), sort_keys=True, default=str):
                out.append(k)
                break
    return out


def valid_name(name: str) -> str:
    n = re.sub(r"\s+", " ", str(name or "")).strip()
    n = n.replace(" (Modified)", "").strip()
    return n[:NAME_MAX]


def now_utc():
    return datetime.datetime.utcnow()


def ts() -> float:
    return time.time()
