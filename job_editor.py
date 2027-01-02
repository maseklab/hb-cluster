# ==============================================================================
# HB CLUSTER - EDITOR ÚLOH A PRESETY (job_editor.py, 2.16.0-dev.3)
# ==============================================================================
"""
Manager: presety, editor úlohy (nová úloha ze zdroje v Nových úlohách i čekající úloha ve frontě) a odeslání do fronty.

- Rozpracovaná úloha (tabulka prep_items) = položka fronty ve tvaru exportu z HandBrake GUI (job_builder.py).
  Ukládá se při každé úpravě, takže zavření prohlížeče úpravy neztratí.
- Do fronty jde stejnou cestou jako import fronty z GUI (manager_core.import_queue_payloads_to_db).
- Čekající úloha (Čeká / Pozastaveno) se upravuje v tomtéž editoru. Dokud je otevřená, worker ji nedostane
  (zámek s vypršením – main.py ho kontroluje při přidělování pod job_assignment_lock); úloha si ponechá číslo i místo.
- Výsledný příkaz HandBrakeCLI počítá převodník workeru (worker_core) v samostatném procesu (cli_preview.py),
  aby import velkého modulu workeru neovlivnil běh Manageru.

Údaje od prohlížeče se nikdy nepřebírají celé: stopy se skládají znovu ze skenu titulu podle čísel stop, kodéry
a filtry podle krátkých názvů z katalogu, rozměry se přepočítají (stejný výpočet jako HandBrake).
"""
import copy
import datetime
import hashlib
import json
import math
import os
import re
import subprocess
import sys
import threading
import time
import uuid
from contextlib import contextmanager, nullcontext

from sqlalchemy import String, cast

import models
import manager_core as mc
import addons as ad
import prep
import presets as ps
import job_builder as jb
import hb_catalog as hc
import hb_compat as hbx      # úlohy z HandBrake 1.12 (2.17.0-dev.1)
import prep_rules as pr
import media_names as mn
import prep_grain                # preset podle změřeného zrna (2.20.0-dev.1)
import prep_roles                # komentář a zvukový popis podle zvuku (2.20.0-dev.3)
import disc_titles as dt
import disc_structure as ds
from database import SessionLocal, set_tx_immediate

PRESET_CACHE_DIR = os.path.join(prep.PREP_DIR, "presets")
LISTS_CACHE_DIR = os.path.join(prep.PREP_DIR, "hblists")
IMPORT_TMP_DIR = os.path.join(prep.PREP_DIR, "tmp")
BUILTINS = ps.BuiltinPresets(PRESET_CACHE_DIR, prep.hb_binary)

LOCK_TTL_S = 90                       # zámek čekající úlohy v editoru (prohlížeč ho obnovuje každých 30 s)
PREVIEW_TIMEOUT_S = 30
OUT_NAME_MAX = 180
TRACK_NAME_MAX = 200
SUB_EXTS = (".srt", ".ass", ".ssa")
SUB_LIST_MAX = 200
USER_FOLDER_DEFAULT = "Custom Presets"
EDITABLE_TASK_KEYS = (
    "Angle", "PointToPointMode", "StartPoint", "EndPoint", "OutputFormat", "Optimize", "IPod5GSupport", "AlignAVStart",
    "Width", "Height", "MaxWidth", "MaxHeight", "Cropping", "Anamorphic", "DisplayWidth", "KeepDisplayAspect",
    "PixelAspectX", "PixelAspectY", "AllowUpscaling", "OptimalSize", "DeinterlaceFilter", "DeinterlacePreset",
    "CustomDeinterlaceSettings", "CombDetect", "CustomCombDetect", "Detelecine", "CustomDetelecine", "Denoise",
    "DenoisePreset", "DenoiseTune", "CustomDenoise", "Grayscale", "Rotation", "FlipVideo", "Sharpen", "SharpenPreset",
    "SharpenTune", "SharpenCustom", "DeblockPreset", "DeblockTune", "CustomDeblock", "Padding", "Colourspace",
    "CustomColourspace", "ChromaSmooth", "ChromaSmoothTune", "CustomChromaSmooth", "DebandPreset", "CustomDeband",
    "VideoEncodeRateType",
    "VideoEncoder", "VideoColourRange", "VideoProfile", "VideoLevel", "VideoPreset", "VideoTunes",
    "ExtraAdvancedArguments", "FramerateMode", "Framerate", "Quality", "VideoBitrate", "MultiPass", "TurboAnalysisPass",
    "PasshtruHDRDynamicMetadata", "AudioTracks", "AudioPassthruOptions", "AudioFallbackEncoder", "SubtitleTracks",
    "IncludeChapterMarkers", "ChapterNames", "PassthruMetadataEnabled",
)
_lock = threading.Lock()
_edit_locks = {}                      # id úlohy → {"token", "until"}
_queue_lock = threading.Lock()        # odeslání do fronty: dvojí kliknutí ani druhé okno nepřidají úlohu dvakrát


# ==============================================================================
# Pomocné
# ==============================================================================
@contextmanager
def _tx():
    """Krátká zapisovací transakce (BEGIN IMMEDIATE: na zámek databáze se počká, místo okamžité chyby).

    Databáze běží ve WAL. Zápis ze čtecí transakce, kterou mezitím předběhl zápis jiného vlákna (sken, workery),
    SQLite odmítne hned („database is locked“ – snímek zastaral, čekání nepomůže). Proto se čte v krátkém
    samostatném sezení, pomalé kroky (sken, HandBrakeCLI, náhled příkazu) běží mimo transakci a zapisuje se až tady.
    Uvnitř nevolat nic, co otevírá vlastní sezení databáze (zablokovalo by se o vlastní zámek)."""
    prev = set_tx_immediate(True)
    db = SessionLocal(expire_on_commit=False)
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()
        set_tx_immediate(prev)


def _rev(extras) -> int:
    """Generace vlastního presetu (počítadlo úprav v extras) – tag ENCODING_PRESET_VER ve výsledném MKV."""
    try:
        e = json.loads(extras or "{}")
        return max(1, int((e if isinstance(e, dict) else {}).get("rev") or 1))
    except (ValueError, TypeError):
        return 1


def _extras_rev(extras, new: bool = False, import_name: str = "") -> str:
    """extras s generací: nový preset 1, uložení přes něj nebo přepsání importem +1 (přejmenování ne).
    import_name: název v importovaném souboru, když se preset uložil pod jiným názvem (obsazený název) – podle něj
    ho další import s přepsáním najde."""
    try:
        e = json.loads(extras or "{}")
    except ValueError:
        e = {}
    if not isinstance(e, dict):
        e = {}
    e["rev"] = 1 if new else _rev(extras) + 1
    if import_name:
        e["import_name"] = import_name
    return json.dumps(e, ensure_ascii=False)


def _extras_get(extras) -> dict:
    try:
        e = json.loads(extras or "{}")
    except ValueError:
        return {}
    return e if isinstance(e, dict) else {}


def _now():
    return datetime.datetime.utcnow()


def _lang() -> str:
    return "cs" if str(getattr(mc.AppState, "ui_lang", "en")) == "cs" else "en"


def _safe_text(s, n) -> str:
    s = re.sub(r"[\x00-\x1f\x7f]", "", str(s if s is not None else ""))
    return s.strip()[:n]


def safe_out_name(name: str) -> str:
    """Název výstupního souboru bez přípony: bez znaků, které Windows ani NAS nepřijmou, ne rezervovaný název
    Windows (S7, 2.16.0-dev.16: „CON“ → „CON_“)."""
    n = re.sub(r'[\\/:*?"<>|\x00-\x1f]', " ", str(name or ""))
    n = re.sub(r"\s+", " ", n).strip().strip(".")
    return pr.fix_win_reserved(n[:OUT_NAME_MAX]) or "output"


def _hb_lists() -> dict:
    hb = prep.hb_binary()
    return hc.hb_lists(hb, LISTS_CACHE_DIR) if hb else {}


def _encoder_lists_for(short: str) -> dict:
    hb = prep.hb_binary()
    lst = _hb_lists()
    if not hb or short not in (lst.get("video_encoders") or []):
        return {}
    return {short: hc.encoder_lists(hb, short, LISTS_CACHE_DIR)}


def prefetch_lists(delay_s: float = 0):
    """Seznamy HandBrakeCLI a vestavěné presety na pozadí po startu Manageru (jinak se načtou na požádání – při
    otevření editoru nebo presetů, i po nové sadě nástrojů). delay_s: až po chvíli – start (načtení zdrojů, ffprobe
    fronty) má přednost; výsledky jsou v mezipaměti na disku, takže se to týká jen prvního startu s novou verzí
    HandBrake."""
    def run():
        if delay_s:
            time.sleep(delay_s)
        try:
            for e in ("x265_10bit", "svt_av1_10bit", "x264", "x265"):   # nabídky editoru první (nová úloha je čeká)
                _encoder_lists_for(e)
            BUILTINS.ensure(background=False)        # pak vestavěné presety (poprvé asi 2 min, s nižší prioritou)
        except Exception as e:                       # noqa: BLE001 – na pozadí nikdy nespadnout
            mc.logger.warning(f"job_editor: prefetch failed: {e}")
    threading.Thread(target=run, daemon=True, name="hb-lists").start()


def stop():
    BUILTINS.stop()


# ==============================================================================
# Presety
# ==============================================================================
def _encoder_set(enc: str) -> str:
    e = str(enc or "").lower()
    if "av1" in e:
        return "av1"
    if "265" in e or "hevc" in e:
        return "h265"
    if "264" in e:
        return "h264"
    return e.split("_")[0] or "other"


def _meta(key, name, folder, kind, data, desc="", desc_key="", loaded=True, ver=None) -> dict:
    d = data or {}
    pw, ph = int(d.get("PictureWidth") or 0), int(d.get("PictureHeight") or 0)
    rf = d.get("VideoQualitySlider") if int(d.get("VideoQualityType") or 2) == 2 else None
    return {"key": key, "name": name, "folder": folder, "kind": kind, "desc": desc, "desc_key": desc_key,
            "encoder": d.get("VideoEncoder") or "", "set": _encoder_set(d.get("VideoEncoder")),
            "max": f"{pw}×{ph}" if pw and ph else "", "max_h": ph, "rf": rf,
            "bitrate": int(d.get("VideoAvgBitrate") or 0) if rf is None else 0,
            "container": str(d.get("FileFormat") or "av_mkv").replace("av_", "").upper() if d else "",
            "readonly": kind != "user", "loaded": bool(loaded), "ver": int(ver) if ver else None}


def list_presets() -> dict:
    lang = _lang()
    BUILTINS.ensure()
    items = []
    for x in ps.hbc_presets():
        items.append(_meta(x["key"], x["name"], x["folder"], "hbc", x["data"], ps.hbc_description(x["desc_key"], lang),
                           x["desc_key"], ver=x["gen"]))
    db = SessionLocal()
    try:
        for r in db.query(models.Preset).order_by(models.Preset.folder.asc(), models.Preset.name.asc()).all():
            try:
                d = json.loads(r.data or "{}")
            except ValueError:
                d = {}
            items.append(_meta(f"user:{r.id}", r.name, r.folder or USER_FOLDER_DEFAULT, "user", d,
                               str(d.get("PresetDescription") or ""), ver=_rev(r.extras)))
    finally:
        db.close()
    with BUILTINS.lock:
        bl = list(BUILTINS.items)
        bd = dict(BUILTINS.data)
    for b in bl:
        items.append(_meta("hb:" + b["name"], b["name"], b["folder"], "hb", bd.get(b["name"]), b.get("description") or "",
                           loaded=b["name"] in bd))
    popts = getattr(mc.AppState, "prep_preset_opts", {}) or {}
    own = set(own_lang_presets())
    for it in items:                            # výjimky z okna presetu (2.16.0-dev.17) – tečka u ozubeného kolečka
        it["hbc_set"] = it["key"] in popts
        it["own_langs"] = it["key"] in own      # jiné jazyky nebo pořadí zvuku než Nastavení (2.16.0-dev.24)
    return {"items": items, "builtin": BUILTINS.status(), "default": getattr(mc.AppState, "prep_default_preset", "auto"),
            "interlace_auto": bool(getattr(mc.AppState, "prep_interlace_auto", False)),
            "hb_version": prep.hb_version_nowait()}      # bez čekání na HandBrakeCLI (2.17.0-dev.4; web ji z presetů nepoužívá)


def get_preset(key: str):
    """(preset ve formátu HandBrake, meta) nebo (None, None). Výjimky presetu z okna presetu (2.16.0-dev.17, R14 –
    doplňky HB Clusteru a pravidla stop, Nastavení prep_preset_opts) jsou v bloku HBCluster."""
    d, meta = _get_preset_raw(key)
    if d is not None:
        _merge_preset_opts(str(key or ""), d)
    return d, meta


def preset_opts_of(key: str) -> dict:
    return dict((getattr(mc.AppState, "prep_preset_opts", {}) or {}).get(str(key or "")) or {})


def _merge_preset_opts(key: str, d: dict):
    o = preset_opts_of(key)
    if not o:
        return
    hbc = d.get("HBCluster") if isinstance(d.get("HBCluster"), dict) else {}
    if o.get("addons"):
        hbc["addons"] = {**(hbc.get("addons") if isinstance(hbc.get("addons"), dict) else {}), **o["addons"]}
    if o.get("rules"):
        hbc["rules"] = dict(o["rules"])
        if key.startswith("hbc:") and o["rules"].get("mode") == "custom":
            ps.set_languages(d, pr.sanitize_track_rules(o["rules"]))      # i export do HandBrake = vlastní jazyky presetu
    if hbc:
        d["HBCluster"] = hbc


def set_preset_opts(key: str, addons=None, rules=None) -> dict:
    """Okno presetu (2.16.0-dev.17, R14): výjimky jen pro tento preset – doplňky HB Clusteru (None = beze změny,
    {} = vše podle Nastavení) a pravidla stop ({"mode": "settings" / "custom" / "hb", …}). Platí pro nové úlohy
    a Vrátit výchozí; úlohy si hodnoty uloží při vzniku."""
    k = str(key or "")
    if _get_preset_raw(k)[0] is None:
        return {"ok": False, "error": "preset_not_found"}
    allo = {kk: dict(v) for kk, v in (getattr(mc.AppState, "prep_preset_opts", {}) or {}).items()}
    e = dict(allo.get(k) or {})
    if addons is not None:
        e["addons"] = pr.sanitize_preset_addons(addons)
    if rules is not None:
        e["rules"] = pr.sanitize_preset_rules(rules)
    e = {kk: v for kk, v in e.items() if v}
    if e:
        allo[k] = e
    else:
        allo.pop(k, None)
    mc.AppState.prep_preset_opts = pr.sanitize_preset_opts(allo)
    mc.save_manager_config()
    return {"ok": True, "key": k, "opts": preset_opts_of(k), "own_langs": own_lang_presets()}


# Co se po změně v jednom presetu nabídne změnit i v ostatních (bod 8.33, 2.16.0-dev.24): jazyky a pořadí zvuku
SHARED_RULE_KEYS = ("langs", "others", "audio_order")


def _langs_differ(a: dict, b: dict) -> bool:
    """Liší se pravidla v jazycích nebo v pořadí zvuku? Ostatní jazyky bez vybraných nic neznamenají (stejně web: ppxLangsDiffer)."""
    return any(a[x] != b[x] for x in SHARED_RULE_KEYS if x != "others" or a["langs"])


def own_lang_presets() -> list:
    """Klíče presetů s vlastními pravidly stop, které mají jiné jazyky nebo pořadí zvuku než Nastavení."""
    base = _rules_now()
    out = []
    for k, o in (getattr(mc.AppState, "prep_preset_opts", {}) or {}).items():
        r = (o or {}).get("rules") or {}
        if r.get("mode") == "custom" and _langs_differ(pr.sanitize_track_rules(r), base):
            out.append(k)
    return out


def share_preset_langs(key: str) -> dict:
    """„Ve všech presetech“ v okně presetu (2.16.0-dev.24): jazyky a pořadí zvuku z vlastních pravidel presetu do Nastavení →
    Příprava a do vlastních pravidel ostatních presetů. Preset, kterému pak z výjimky nic nezbyde, se řídí zase Nastavením."""
    k = str(key or "")
    allo = {kk: copy.deepcopy(v) for kk, v in (getattr(mc.AppState, "prep_preset_opts", {}) or {}).items()}
    mine = (allo.get(k) or {}).get("rules") or {}
    if mine.get("mode") != "custom":
        return {"ok": False, "error": "no_own_rules"}
    src = pr.sanitize_track_rules(mine)
    base = {**_rules_now(), **{x: src[x] for x in SHARED_RULE_KEYS}}
    old_langs = _rules_now()["langs"]
    mc.AppState.prep_track_rules = pr.sanitize_track_rules(base)
    changed = []
    for kk, o in list(allo.items()):
        r = o.get("rules") or {}
        if r.get("mode") != "custom":
            continue
        full = pr.sanitize_track_rules(r)
        if kk != k and _langs_differ(full, src):
            changed.append(kk)
        full.update({x: copy.deepcopy(src[x]) for x in SHARED_RULE_KEYS})
        if all(full[x] == mc.AppState.prep_track_rules[x] for x in full if x != "scope"):
            o.pop("rules", None)                         # stejná pravidla jako Nastavení = žádná výjimka
            if not o:
                allo.pop(kk, None)
        else:
            o["rules"] = {"mode": "custom", **{x: v for x, v in full.items() if x != "scope"}}
    mc.AppState.prep_preset_opts = pr.sanitize_preset_opts(allo)
    mc.save_manager_config()
    if old_langs != mc.AppState.prep_track_rules["langs"]:
        mark_all_dirty()                                 # hlavní film a jazykové verze disků podle nových jazyků
    return {"ok": True, "key": k, "opts": preset_opts_of(k), "rules": _rules_now(), "changed": changed, "own_langs": own_lang_presets()}


def preset_rules_cfg(preset: dict) -> dict:
    """Pravidla stop presetu: {"mode": "settings"} = podle Nastavení, {"mode": "hb"} = přesně jako HandBrake,
    {"mode": "custom", …} = vlastní pravidla presetu."""
    hbc = (preset or {}).get("HBCluster") if isinstance(preset, dict) else None
    r = (hbc or {}).get("rules") if isinstance(hbc, dict) else None
    r = pr.sanitize_preset_rules(r) if isinstance(r, dict) else {}
    return r or {"mode": "settings"}


def rules_for(preset_key: str, preset: dict, job_mode: str = "") -> tuple:
    """Pravidla stop pro sestavení úlohy (2.16.0-dev.17): → (pravidla, platí, původ záložní AC3 settings / preset,
    kdo vypnul záložní AC3, kterou by Nastavení přidalo: "preset" / "manual" / "").
    Přednost: úloha „Přesně jako HandBrake“ (job_mode "hb", Upravit vybrané) → pravidla presetu (okno presetu: přesně
    jako HandBrake / vlastní pravidla – platí i pro vestavěné presety HandBrake) → Nastavení (s výjimkou presetu pro
    záložní AC3 z dev.14)."""
    base = _rules_now()
    applies = pr.rules_apply_to(base, preset_key)
    settings_ac3 = applies and base.get("ac3_scope") != "off"
    if job_mode == "hb":
        return base, False, "settings", ("manual" if settings_ac3 else "")
    cfg = preset_rules_cfg(preset)
    if cfg["mode"] == "hb":
        return base, False, "preset", ("preset" if settings_ac3 else "")
    if cfg["mode"] == "custom":
        r = pr.sanitize_track_rules({**{k: v for k, v in cfg.items() if k != "mode"}, "scope": "all"})
        return r, True, "preset", ("preset" if settings_ac3 and r.get("ac3_scope") == "off" else "")
    p_ac3 = ad.preset_ac3_rules(preset)
    if p_ac3 and applies:
        r2 = pr.sanitize_track_rules({**base, **p_ac3})
        return r2, True, "preset", ("preset" if settings_ac3 and r2.get("ac3_scope") == "off" else "")
    return base, applies, "settings", ""


def _get_preset_raw(key: str):
    k = str(key or "")
    if k.startswith("hbc:"):
        x = ps.hbc_preset_entry(k)                         # vlastní kopie, bez sestavování všech (2.17.0-dev.4)
        if x is None:
            return None, None
        d = x["data"]
        ps.set_languages(d, _rules_now())                  # jazyky jen na jednom místě (Nastavení → Příprava, 2.16.0-dev.24)
        d["PresetDescription"] = ps.hbc_description(x["desc_key"], _lang())
        return d, _meta(x["key"], x["name"], x["folder"], "hbc", d, d["PresetDescription"], x["desc_key"],
                        ver=x["gen"])
    if k.startswith("user:"):
        try:
            pid = int(k.split(":", 1)[1])
        except ValueError:
            return None, None
        db = SessionLocal()
        try:
            r = db.query(models.Preset).filter(models.Preset.id == pid).first()
            if r is None:
                return None, None
            d = json.loads(r.data or "{}")
            return d, _meta(k, r.name, r.folder or USER_FOLDER_DEFAULT, "user", d, str(d.get("PresetDescription") or ""),
                            ver=_rev(r.extras))
        except ValueError:
            return None, None
        finally:
            db.close()
    if k.startswith("hb:"):
        BUILTINS.ensure()
        name = k[3:]
        with BUILTINS.lock:
            meta = next((b for b in BUILTINS.items if b["name"] == name), None)
        if meta is None:
            return None, None
        d = BUILTINS.export_one(name)
        if d is None:
            return None, None
        return copy.deepcopy(d), _meta(k, name, meta["folder"], "hb", d, meta.get("description") or "")
    return None, None


def find_preset_by_name(name: str):
    """Klíč presetu podle názvu z fronty (SelectedPresetKey bez „ (Modified)“): vlastní, HB Cluster, vestavěný."""
    n = ps.valid_name(name)
    if not n:
        return ""
    db = SessionLocal()
    try:
        r = db.query(models.Preset).filter(models.Preset.name == n).order_by(models.Preset.id.desc()).first()
        if r is not None:
            return f"user:{r.id}"
    finally:
        db.close()
    for x in ps.hbc_presets():
        if x["name"] == n:
            return x["key"]
    with BUILTINS.lock:
        if any(b["name"] == n for b in BUILTINS.items):
            return "hb:" + n
    return ""


_PRESET_IGNORE_KEYS = ("PresetName", "PresetDescription", "Type", "Default", "Folder", "ChildrenArray")


def _hbc_by_name() -> dict:
    return {x["name"]: x for x in ps.hbc_presets()}


def _name_taken(db, name: str, exclude_id=None) -> bool:
    """Název presetu je obsazený: vlastní preset téhož názvu, nebo preset HB Clusteru (názvy musí jít jednoznačně
    přiřadit – úloha z GUI nese jen název presetu)."""
    if name in _hbc_by_name():
        return True
    q = db.query(models.Preset.id).filter(models.Preset.name == name)
    if exclude_id is not None:
        q = q.filter(models.Preset.id != exclude_id)
    return q.first() is not None


def _imported_as(db, name: str):
    """Vlastní preset, který dřívější import téhož názvu uložil pod jiným názvem („4K Analog (2)“ – název má preset
    HB Clusteru); po přejmenování uživatelem už ne."""
    for r in db.query(models.Preset).filter(models.Preset.source == "import").order_by(models.Preset.id.desc()).all():
        if _extras_get(r.extras).get("import_name") == name:
            return r
    return None


def _same_as_hbc(data: dict, hbc: dict) -> bool:
    """Preset HB Clusteru, který se vrátil z HandBrake beze změny parametrů (popis, název a jazyky – ty má z Nastavení
    v době exportu – se nepočítají)."""
    return all(data.get(k) == v for k, v in (hbc or {}).items() if k not in _PRESET_IGNORE_KEYS + ps.LANGUAGE_KEYS)


def _known_encoders():
    lst = _hb_lists()
    video = set(lst.get("video_encoders") or [])
    try:
        import hb_encoders as hbe
        video |= {e["id"] for e in hbe.ENCODERS}
    except ImportError:
        pass
    audio = set(lst.get("audio_encoders") or []) | {"copy", "none"}
    return video, audio


def import_presets(raw: bytes, replace: bool = False) -> dict:
    """Import souboru z HandBrake. Vrací {"added", "replaced", "skipped", "errors", "warnings"} (názvy a důvody)."""
    try:
        ver, items = ps.parse_import(raw)
    except ps.ImportError_ as e:
        return {"ok": False, "error": e.code}
    known = max(ps.PRESET_VERSION_KNOWN, int((BUILTINS.version or {}).get("VersionMajor") or 0))
    if int(ver.get("VersionMajor") or 0) > known + 5:   # 2.17.0-dev.1: presety HandBrake 1.12 (78) dřív „příliš nové“
        return {"ok": False, "error": "too_new", "detail": str(ver.get("VersionMajor"))}
    hb = prep.hb_binary()
    if not hb:
        return {"ok": False, "error": "hb_missing"}
    skipped, custom = [], []
    for folder, p in items:
        try:
            p_type = int(p.get("Type", 1) or 0)
        except (TypeError, ValueError):                  # S7 (AUD-4.4): nečíselný typ = vlastní preset
            p_type = 1
        if p_type == 0:
            skipped.append({"name": p.get("PresetName"), "why": "builtin"})
            continue
        custom.append((folder, p))
    if not custom:
        return {"ok": True, "added": [], "replaced": [], "renamed": [], "skipped": skipped, "errors": [], "warnings": []}
    listed, err_txt, upgraded = ps.cli_validate(hb, ver, custom, IMPORT_TMP_DIR)
    kv, ka = _known_encoders()
    hbc = _hbc_by_name()
    added, replaced, renamed, errors, warnings = [], [], [], [], []
    prev_imm = set_tx_immediate(True)
    db = SessionLocal()
    try:
        for folder, p in custom:
            name = ps.valid_name(p.get("PresetName"))
            if not name:
                errors.append({"name": "?", "why": "no_name"})
                continue
            if p.get("PresetName") not in listed:
                errors.append({"name": name, "why": "hb_rejected", "detail": err_txt[:300]})
                continue
            up = upgraded.get(p.get("PresetName"))
            if isinstance(up, str):                        # starší preset se nepodařilo převést (S7, AUD-4.2)
                errors.append({"name": name, "why": up})
                continue
            data = copy.deepcopy(up or p)
            if name in hbc and _same_as_hbc(data, hbc[name]["data"]):
                skipped.append({"name": name, "why": "hbc"})      # vlastní preset HB Clusteru vrácený z HandBrake
                continue
            data["PresetName"] = name
            data["Type"], data["Default"] = 1, False
            w = ps.check_preset(data, kv, ka)
            if w:
                warnings.append({"name": name, "items": w})
            ex = db.query(models.Preset).filter(models.Preset.name == name).first()
            if ex is None and replace:
                ex = _imported_as(db, name)                  # dřívější import téhož presetu pod jiným názvem
            if ex is not None and replace:
                data["PresetName"] = ex.name
                ex.data = json.dumps(data, ensure_ascii=False)
                ex.folder = (folder or ex.folder or USER_FOLDER_DEFAULT)[:80]
                ex.extras = _extras_rev(ex.extras)
                ex.updated_at = _now()
                replaced.append(ex.name)
                continue
            orig = ""
            if ex is not None or name in hbc:               # stejný název jako vlastní preset nebo preset HB Clusteru
                orig, base, i = name, name, 2
                while _name_taken(db, f"{base} ({i})"[:ps.NAME_MAX]):
                    i += 1
                name = f"{base} ({i})"[:ps.NAME_MAX]
                data["PresetName"] = name
                renamed.append({"from": orig, "to": name, "why": "hbc" if orig in hbc else "user"})
            db.add(models.Preset(name=name, folder=(folder or USER_FOLDER_DEFAULT)[:80],
                                 data=json.dumps(data, ensure_ascii=False), extras=_extras_rev("", True, orig),
                                 source="import", created_at=_now(), updated_at=_now()))
            added.append(name)
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()
        set_tx_immediate(prev_imm)
    if added or replaced:
        mc.append_manager_log(mc.T("prep_log_presets_imported", len(added) + len(replaced), len(errors)))
    return {"ok": True, "added": added, "replaced": replaced, "renamed": renamed, "skipped": skipped, "errors": errors,
            "warnings": warnings}


def export_presets(keys) -> dict:
    out = []
    ver = dict(ps.PRESET_VERSION)
    for k in keys or []:
        d, meta = get_preset(k)
        if d is None:
            continue
        out.append((meta["folder"], d))
    if BUILTINS.version.get("VersionMajor"):
        ver = dict(BUILTINS.version)
    return ps.export_doc(out, ver)


def save_preset(name: str, task: dict, base_key: str = "", replace_key: str = "", description: str = "",
                folder: str = "") -> dict:
    """Uložit nastavení úlohy jako preset (nový, nebo přepsat vlastní preset)."""
    nm = ps.valid_name(name)
    if not nm:
        return {"ok": False, "error": "no_name"}
    base, _ = get_preset(base_key) if base_key else (None, None)
    data = ps.preset_from_task(task or {}, base or ps.hbc_presets()[1]["data"], nm, _safe_text(description, 500))
    hb = prep.hb_binary()
    if hb:
        listed, err_txt, _ = ps.cli_validate(hb, ps.PRESET_VERSION, [("", data)], IMPORT_TMP_DIR)
        if nm not in listed:
            return {"ok": False, "error": "hb_rejected", "detail": err_txt[:300]}
    prev_imm = set_tx_immediate(True)
    db = SessionLocal()
    try:
        row = None
        if str(replace_key or "").startswith("user:"):
            try:
                rid = int(replace_key.split(":", 1)[1])
            except ValueError:                           # S7 (AUD-4.4): neplatný klíč → chyba 400, ne 500
                return {"ok": False, "error": "not_found"}
            row = db.query(models.Preset).filter(models.Preset.id == rid).first()
        if row is None:
            if _name_taken(db, nm):
                return {"ok": False, "error": "name_exists"}
            row = models.Preset(name=nm, folder=(folder or USER_FOLDER_DEFAULT)[:80], extras=_extras_rev("", True),
                                source="web", created_at=_now())
            db.add(row)
        else:
            if nm != row.name and _name_taken(db, nm, exclude_id=row.id):
                return {"ok": False, "error": "name_exists"}
            row.name = nm
            row.extras = _extras_rev(row.extras)
        row.data = json.dumps(data, ensure_ascii=False)
        row.updated_at = _now()
        db.commit()
        return {"ok": True, "key": f"user:{row.id}", "name": nm}
    finally:
        db.close()
        set_tx_immediate(prev_imm)


def rename_preset(key: str, name: str) -> dict:
    nm = ps.valid_name(name)
    if not str(key).startswith("user:") or not nm:
        return {"ok": False, "error": "readonly" if nm else "no_name"}
    try:
        pid = int(str(key).split(":", 1)[1])
    except ValueError:
        return {"ok": False, "error": "not_found"}
    with _tx() as db:
        row = db.query(models.Preset).filter(models.Preset.id == pid).first()
        if row is None:
            return {"ok": False, "error": "not_found"}
        if _name_taken(db, nm, exclude_id=row.id):
            return {"ok": False, "error": "name_exists"}
        try:
            d = json.loads(row.data or "{}")
        except ValueError:
            d = {}
        d["PresetName"] = nm
        row.name, row.data, row.updated_at = nm, json.dumps(d, ensure_ascii=False), _now()
        e = _extras_get(row.extras)
        if e.pop("import_name", None) is not None:      # přejmenovaný uživatelem: import s přepsáním ho už nepřepíše
            row.extras = json.dumps(e, ensure_ascii=False)
    return {"ok": True}


def delete_preset(key: str) -> dict:
    if not str(key).startswith("user:"):
        return {"ok": False, "error": "readonly"}
    try:
        pid = int(str(key).split(":", 1)[1])
    except ValueError:
        return {"ok": False, "error": "not_found"}
    with _tx() as db:
        row = db.query(models.Preset).filter(models.Preset.id == pid).first()
        if row is None:
            return {"ok": False, "error": "not_found"}
        db.delete(row)
    changed = False
    if getattr(mc.AppState, "prep_default_preset", "") == key:      # výchozí preset pro filmy byl tento → podle tabulky
        mc.AppState.prep_default_preset = "auto"
        changed = True
    # tabulka „Který preset kdy“ (2.16.0-dev.9): buňka se smazaným presetem se vrátí na výchozí hodnotu
    tbl = pr.preset_table_store(getattr(mc.AppState, "prep_preset_table", {}))
    tbl2 = {r: {k: v for k, v in row.items() if v != key} for r, row in tbl.items()}
    tbl2 = {r: row for r, row in tbl2.items() if row}
    if tbl2 != tbl:
        mc.AppState.prep_preset_table = tbl2
        changed = True
    # S7 (2.16.0-dev.16, AUD-4.3): i ostatní odkazy – preset bonusů, presety seriálů a sérií, oblíbené, Preset dílů
    # u disku a rozpracované úlohy (ty dostanou „bez presetu“ a čekají na výběr). Dřív odkaz zůstal: editor ukazoval
    # prázdný výběr, kontrola úlohu pustila a pravidla tiše použila jiný preset.
    if getattr(mc.AppState, "prep_bonus_preset", "") == key:
        mc.AppState.prep_bonus_preset = "digital"
        changed = True
    sp = dict(getattr(mc.AppState, "prep_series_presets", {}) or {})
    sp2 = {k: {sk: pk for sk, pk in (v or {}).items() if pk != key} for k, v in sp.items()}
    sp2 = {k: v for k, v in sp2.items() if v}
    if sp2 != sp:
        mc.AppState.prep_series_presets = sp2
        changed = True
    favs = dict(getattr(mc.AppState, "prep_preset_favs", {}) or {})
    if key in favs:
        favs.pop(key, None)
        mc.AppState.prep_preset_favs = favs
        changed = True
    # 2.16.0-dev.17: výjimky smazaného presetu a zapamatovaný preset dílů (Upravit vybrané → Zapamatovat)
    po = dict(getattr(mc.AppState, "prep_preset_opts", {}) or {})
    if key in po:
        po.pop(key, None)
        mc.AppState.prep_preset_opts = po
        changed = True
    go = getattr(mc.AppState, "prep_group_opts", {}) or {}
    go2 = {k: {sk: {f: v for f, v in o.items() if not (f == "preset" and v == key)} for sk, o in (m or {}).items()}
           for k, m in go.items()}
    go2 = pr.sanitize_group_opts(go2)
    if go2 != go:
        mc.AppState.prep_group_opts = go2
        changed = True
    if changed:
        mc.save_manager_config()
    n_refs = 0
    with _tx() as db:
        # 2.16.0-dev.31 (VZ-05): rozpracované úlohy se sestaví znovu s výchozím presetem (tabulka „Který preset kdy“,
        # preset série, bonusů, dílů) – dřív dostaly „vyberte preset“ a v úloze zůstal název smazaného presetu
        redo = [int(i) for (i,) in db.query(models.PrepItem.id).filter(models.PrepItem.status == "draft", models.PrepItem.preset_key == key).all()]
        n_refs += len(redo)
        for src in db.query(models.PrepSource).filter(models.PrepSource.titles_sel.like('%' + key + '%')).all():
            try:
                sel = json.loads(src.titles_sel or "{}")
            except ValueError:
                continue
            ser = sel.get("series") if isinstance(sel, dict) else None
            if isinstance(ser, dict) and ser.get("preset") == key:
                ser.pop("preset", None)
                src.titles_sel = json.dumps(sel, ensure_ascii=False)
                n_refs += 1
    with batch():                            # bez náhledu pro editor, seznam se obnoví jednou (2.17.0-dev.4)
        for did in redo:                     # až po úklidu presetu série a dílů – nový preset podle Nastavení a tabulky
            r = draft_rebuild(did, preset_key="")
            if not r.get("ok", True) and r.get("error"):
                with _tx() as db:            # úlohu nejde sestavit (zdroj zmizel…) – aspoň bez odkazu na smazaný preset
                    db.query(models.PrepItem).filter(models.PrepItem.id == did, models.PrepItem.status == "draft").update(
                        {models.PrepItem.preset_key: ""}, synchronize_session=False)
    if n_refs:
        prep.ENGINE.bump()
    return {"ok": True}


# ==============================================================================
# Nabídky editoru
# ==============================================================================
def options() -> dict:
    lst = _hb_lists()
    try:
        import hb_encoders as hbe
    except ImportError:                                  # pragma: no cover
        hbe = None
    workers_by_enc = {}
    for w in sorted(set(list(mc.active_workers.keys()) + list(mc.worker_telemetry.keys()))):
        for e in mc.worker_verified_encoders(w):
            workers_by_enc.setdefault(e, []).append(w)
    video = []
    seen = set()
    for sid in list(lst.get("video_encoders") or []) + sorted(workers_by_enc):
        if sid in seen:
            continue
        seen.add(sid)
        e = hbe.get_encoder(sid) if hbe else None
        video.append({"id": sid, "name": (e or {}).get("name") or sid, "codec": (e or {}).get("codec") or "",
                      "bits": (e or {}).get("bits") or 8, "device": (e or {}).get("device") or "cpu",
                      "hw": bool((e or {}).get("hw")), "quality": (e or {}).get("quality"),
                      "presets": (e or {}).get("presets") or [], "multipass": bool((e or {}).get("multipass")),
                      "workers": workers_by_enc.get(sid, []), "on_manager": sid in (lst.get("video_encoders") or [])})
    audio = [hc.audio_encoder(s) for s in (lst.get("audio_encoders") or []) if hc.audio_encoder(s)]
    flt = {}
    for kind, names in hc.FILTER_NAMES.items():
        have = set((lst.get("filters") or {}).get(kind) or [])
        if kind in hc.FILTERS_HB112 and kind not in (lst.get("filter_opts") or []):
            flt[kind] = []                               # BM3D / Deband: HandBrakeCLI Manageru je nezná (starší než 1.12)
            continue
        allowed = have | {"off", "custom", "default", "none"}
        flt[kind] = [{"key": s, "name": d} for d, s in names if s in allowed]
    hbv = prep.hb_version()
    # 2.17.0-dev.2: mixdowny podle kodéru (jako HandBrake GUI) a zvukové filtry HandBrake 1.12 (HandBrakeCLI Manageru)
    mix_enc = {a["ShortName"]: hbx.encoder_mixdowns(a["ShortName"], hbv) for a in audio if not a.get("IsPassthru")}
    return {"video": video, "audio": audio, "mixdowns": [{"key": s, "name": d} for d, s in hc.mixdowns_for(lst.get("mixdowns"))],
            "samplerates": [{"key": n, "rate": r} for n, r in hc.SAMPLERATES], "filters": flt,
            "containers": hc.CONTAINERS, "bitrates": hc.AUDIO_BITRATES, "hb_version": hbv, "mix_enc": mix_enc,
            "afilters": list(lst.get("afilters") or [])}


WORKER_ONLINE_S = 45                                     # jako „online“ ve stavu workerů (main.py)


def workers_with_hb(need: str = "1.12") -> list:
    """Workery online s HandBrake aspoň need (2.17.0-dev.2: kdo převede úlohu s BM3D, Debandem, zvukovými filtry…)."""
    now = time.time()
    return sorted(w for w in list(mc.active_workers.keys())
                  if now - mc.worker_seen_ts(w) <= WORKER_ONLINE_S and hbx.ver_at_least(mc.worker_hb_version(w), need))


def encoder_options(short: str) -> dict:
    lst = _encoder_lists_for(short).get(short)
    if lst is None:
        try:
            import hb_encoders as hbe
            e = hbe.get_encoder(short) or {}
        except ImportError:
            e = {}
        lst = {"presets": list(e.get("presets") or []), "tunes": [], "profiles": ["auto"], "levels": ["auto"],
               "static": True}
    return {"id": short, **lst}


# ==============================================================================
# Výchozí preset nového filmu (Nastavení „Výchozí preset pro filmy“, rozhodnutí autora 8. 12. 12:46)
# ==============================================================================
_YEAR_RE = re.compile(r"(?<![0-9])(19[2-9][0-9]|20[0-9]{2})(?![0-9])")


def year_from_name(name: str):
    """Rok z názvu zdroje (Name.2020.2160p…, „Název (2005)“). Bere poslední rozumný rok (název filmu může rok obsahovat)."""
    yrs = [int(y) for y in _YEAR_RE.findall(str(name or "")) if 1920 <= int(y) <= datetime.date.today().year + 1]
    return yrs[-1] if yrs else None


def preset_table_now() -> dict:
    """Tabulka „Který preset kdy“ z Nastavení (každá buňka vyplněná, 2.16.0-dev.9)."""
    return pr.preset_table(getattr(mc.AppState, "prep_preset_table", {}))


def _kind_of(notes: dict) -> str:
    """Druh obrazu (analog / digital / unknown) z výchozího presetu v poznámkách úlohy – verze 1080p ho má po filmu."""
    d = (notes or {}).get("default") if isinstance(notes, dict) else None
    k = str((d or {}).get("kind") or "") if isinstance(d, dict) else ""
    return k if k in pr.PRESET_KINDS else ""


def default_preset_for(sti: dict, names, grain: dict = None) -> dict:
    """{"key", "reason", "verify", …}: podle Nastavení – konkrétní preset, vybrat ručně, nebo podle tabulky „Který
    preset kdy“ (2.16.0-dev.9): řádek podle rozlišení zdroje (4K / 1080p / SD a DVD), sloupec podle druhu obrazu –
    podle změřeného zrna (grain = prep_grain.measured, 2.20.0-dev.1), a dokud změřené není, podle roku v názvu (hranice
    v Nastavení; výchozí do 2001 Analog, 2002–2012 Analog + „ověřit“, od 2013 Digital), bez roku sloupec „nejde určit“.
    Buňka Vybrat ručně (nebo smazaný preset) → bez presetu.
    Navíc res (řádek), kind (sloupec) a by (odkud je druh: "grain" / "year" / "") – pro verzi 1080p; u zrna i s (síla), lvl (stupeň),
    rf (změna RF) a year (rok, podle kterého by se rozhodovalo jinak)."""
    setting = str(getattr(mc.AppState, "prep_default_preset", "auto") or "auto")
    if setting == "manual":
        return {"key": "", "reason": "manual", "verify": False}
    if setting != "auto":
        d, _ = get_preset(setting)
        if d is not None:
            return {"key": setting, "reason": "setting", "verify": False}
    res_c = pr.res_class(sti)
    year = None
    for n in names or []:
        year = year_from_name(n) or year
        if year:
            break
    kind, verify = pr.kind_by_year(year, getattr(mc.AppState, "prep_year_rules", {}))
    info = {"res": res_c, "kind": kind, "by": "year" if year else ""}
    s = prep_grain.strength(grain)
    if s is not None:
        g = pr.kind_by_grain(s, prep_grain.rules(), (kind, verify))
        info = {"res": res_c, "kind": g["kind"], "by": "grain", "s": round(s, 2), "lvl": g["lvl"], "rf": g["rf"], "year": year, "ykind": kind if year else "",
                **({"sn": grain["sn"]} if grain.get("sn") else {}), **({"fy": 1} if g.get("fy") and year else {})}
        kind, verify = g["kind"], False
    key = preset_table_now()[res_c][kind]
    if key != "manual" and get_preset(key)[0] is not None:
        if s is not None:
            return {"key": key, "reason": "grain", "verify": False, **info}
        if year:
            return {"key": key, "reason": "year", "year": year, "verify": verify, **info}
        return {"key": key, "reason": "table", "verify": False, **info}
    reason = "no_year" if not year and s is None else ("sd" if res_c == "sd" else "table_manual")
    return {"key": "", "reason": reason, "verify": False, **info}


REC_KEYS = ("key", "reason", "res", "kind", "by", "year", "sn")


def recommended(row, n: dict, preset_key: str):
    """Preset, který by úloze vybral Manager, když ho uživatel změnil nebo úlohu upravil (2.20.0-dev.16): podle změřeného zrna, jinak ten,
    který měla předtím. {"key", "name"} (bez klíče = bude se vědět až při vrácení), None = úloha doporučené nastavení má."""
    d = n.get("default") or {}
    chosen = d.get("reason") == "chosen" or bool(d.get("key")) and d["key"] != preset_key
    if not chosen and not n.get("manual") or (n.get("variant") or "main") == "1080p":
        return None
    r = d.get("rec") or ({} if d.get("reason") == "chosen" else d)
    s, key = prep_grain.decided(row, n) if r.get("res") and r.get("reason") in prep_grain.TABLE_REASONS else None, str(r.get("key") or "")
    if s is not None:
        key = preset_table_now()[r["res"]][pr.kind_by_grain(s, prep_grain.rules(), prep_grain.by_year(r.get("year")))["kind"]]
    meta = get_preset(key)[1] if key and key != "manual" else None
    return {"key": key, "name": (meta or {}).get("name") or key} if meta else {"key": "", "name": ""}


# ==============================================================================
# Úloha: normalizace údajů z editoru
# ==============================================================================
def _int(v, d=0):
    try:
        return int(float(v))
    except (TypeError, ValueError, OverflowError):     # S7 (AUD-4.7): „1e309“ / nekonečno → výchozí hodnota, ne 500
        return d


def _num(v, d=0.0):
    try:
        f = float(v)
        if f != f or f in (float("inf"), float("-inf")):
            return d
        return int(f) if f.is_integer() else f
    except (TypeError, ValueError, OverflowError):
        return d


def _bool(v):
    return v if isinstance(v, bool) else str(v).strip().lower() in ("1", "true", "yes", "on")


def _short(o, field="ShortName"):
    if isinstance(o, dict):
        return str(o.get(field) or o.get("Key") or o.get("ShortName") or "")
    return str(o or "")


def _clamp_crop_pair(a: int, b: int, limit: int) -> tuple:
    """Ořez dvou protilehlých stran tak, aby dohromady nepřesáhly limit (zbytek obrazu aspoň 32 px)."""
    a, b, limit = max(0, int(a)), max(0, int(b)), max(0, int(limit))
    if a + b <= limit:
        return a, b
    a = min(a, limit)
    return a, max(0, min(b, limit - a))


def normalize_task(base_task: dict, new: dict, sti: dict, changed: str = "", srt_root: str = "") -> dict:
    """Úloha z editoru: povolené klíče z prohlížeče přes původní úlohu, stopy a kodéry znovu ze skenu a katalogu,
    rozměry přepočítané. Zdroj, cíl a titul se z prohlížeče nepřebírají (mění je samostatné akce)."""
    t = copy.deepcopy(base_task or {})
    new = new if isinstance(new, dict) else {}
    for k in EDITABLE_TASK_KEYS:
        if k in new:
            t[k] = copy.deepcopy(new[k])
    for k in ("OutputFormat", "Angle", "PointToPointMode", "StartPoint", "EndPoint", "Width", "Height", "Anamorphic",
              "PixelAspectX", "PixelAspectY", "DeinterlaceFilter", "CombDetect", "Detelecine", "Denoise", "Rotation",
              "Sharpen", "VideoEncodeRateType", "VideoColourRange", "FramerateMode", "PasshtruHDRDynamicMetadata"):
        if k in t:
            t[k] = _int(t[k])
    if t.get("OutputFormat") not in hc.CONTAINER_BY_ID:
        t["OutputFormat"] = 2
    for k in ("Optimize", "IPod5GSupport", "AlignAVStart", "KeepDisplayAspect", "AllowUpscaling", "OptimalSize",
              "Grayscale", "FlipVideo", "MultiPass", "TurboAnalysisPass", "IncludeChapterMarkers",
              "PassthruMetadataEnabled"):
        if k in t:
            t[k] = _bool(t[k])
    for k in ("MaxWidth", "MaxHeight"):
        t[k] = _int(t.get(k)) or None
    t["Quality"] = _num(t.get("Quality"), 22)
    if t.get("VideoBitrate"):
        t["VideoBitrate"] = _int(t["VideoBitrate"]) or None
    if not t.get("VideoBitrate"):
        t.pop("VideoBitrate", None)
    if t.get("Framerate") in (None, "", 0, "auto"):
        t.pop("Framerate", None)
    else:
        t["Framerate"] = _num(t["Framerate"], None)
    for k in ("ExtraAdvancedArguments", "CustomDeinterlaceSettings", "CustomCombDetect", "CustomDetelecine",
              "CustomDenoise", "SharpenCustom", "CustomDeblock", "CustomColourspace", "CustomChromaSmooth", "CustomDeband"):
        if k in t:
            t[k] = _safe_text(t[k], 2000)
    c = t.get("Cropping") or {}
    t["Cropping"] = {"CropMode": _int(c.get("CropMode")), "Top": max(0, _int(c.get("Top"))),
                     "Bottom": max(0, _int(c.get("Bottom"))), "Left": max(0, _int(c.get("Left"))),
                     "Right": max(0, _int(c.get("Right")))}
    if changed == "crop" and t["Cropping"]["CropMode"] != jb.CROP_CUSTOM:   # jiný režim ořezu → hodnoty ze skenu
        cm = t["Cropping"]["CropMode"]
        src_c = (sti.get("AutoCropDimensions") if cm == jb.CROP_AUTO else
                 sti.get("LooseCropDimensions") if cm == jb.CROP_LOOSE else {}) or {}
        for k in ("Top", "Bottom", "Left", "Right"):
            t["Cropping"][k] = max(0, _int(src_c.get(k)))
    # S7 (2.16.0-dev.16, AUD-4.7): ořez nejvýš tak, aby zůstalo aspoň 32 px obrazu (jako HandBrake), poměr pixelů
    # (PAR) jen kladný a šířka zobrazení jako číslo – dřív nesmyslný ořez nebo PAR dal neplatný příkaz HandBrakeCLI
    # nebo chybu 500 (nečíselná šířka zobrazení)
    res_ = sti.get("Resolution") or {}
    sw_, sh_ = _int(res_.get("Width")), _int(res_.get("Height"))
    if _int(t.get("Rotation")) in (90, 270):
        sw_, sh_ = sh_, sw_
    cr_ = t["Cropping"]
    if sh_ > 64:
        cr_["Top"], cr_["Bottom"] = _clamp_crop_pair(cr_["Top"], cr_["Bottom"], sh_ - 32)
    if sw_ > 64:
        cr_["Left"], cr_["Right"] = _clamp_crop_pair(cr_["Left"], cr_["Right"], sw_ - 32)
    for k in ("PixelAspectX", "PixelAspectY"):
        if k in t:
            t[k] = min(max(_int(t[k]), 1), 65535)
    if "DisplayWidth" in t:
        dw_ = _num(t.get("DisplayWidth"), 0)
        t["DisplayWidth"] = max(0, min(int(dw_ or 0), 65535))
    pdo = t.get("Padding") or {}
    t["Padding"] = jb.padding_obj(pdo.get("Y"), pdo.get("Bottom"), pdo.get("X"), pdo.get("Right"), pdo.get("Color"),
                                  _int(pdo.get("Mode")))
    # filtry: objekty {DisplayName, Key/ShortName} podle katalogu
    t["Colourspace"] = hc.filter_obj("colorspace", _short(t.get("Colourspace"), "Key") or "off")
    t["ChromaSmooth"] = hc.filter_obj("chroma_smooth", _short(t.get("ChromaSmooth"), "Key") or "off")
    t["ChromaSmoothTune"] = hc.filter_obj("chroma_smooth_tune", _short(t.get("ChromaSmoothTune"), "Key") or "none", "none")
    t["DeblockPreset"] = hc.filter_obj("deblock", _short(t.get("DeblockPreset"), "Key") or "off")
    t["DeblockTune"] = hc.filter_obj("deblock_tune", _short(t.get("DeblockTune"), "Key") or "medium", "medium")
    sh = t.get("Sharpen", 0)
    skind = "lapsharp" if sh == jb.SH_LAPSHARP else "unsharp"
    t["SharpenPreset"] = hc.filter_obj(skind, _short(t.get("SharpenPreset"), "Key") or "medium", "medium")
    t["SharpenTune"] = hc.filter_obj(skind + "_tune", _short(t.get("SharpenTune"), "Key") or "none", "none")
    di = t.get("DeinterlaceFilter", 0)
    if di:
        dkind = {jb.DEINT_YADIF: "yadif", jb.DEINT_DECOMB: "decomb", jb.DEINT_BWDIF: "bwdif"}.get(di, "decomb")
        t["DeinterlacePreset"] = hc.filter_obj(dkind, _short(t.get("DeinterlacePreset")) or "default", "default", "ShortName")
    else:
        t.pop("DeinterlacePreset", None)
        t["CombDetect"] = 0
    dn = t.get("Denoise", 0)
    if dn:
        nkind = {jb.DN_NLMEANS: "nlmeans", jb.DN_BM3D: "bm3d"}.get(dn, "hqdn3d")
        dflt = "default" if dn == jb.DN_BM3D else "medium"
        t["DenoisePreset"] = hc.filter_obj(nkind, _short(t.get("DenoisePreset")) or dflt, dflt, "ShortName")
        if dn == jb.DN_NLMEANS:
            t["DenoiseTune"] = hc.filter_obj("nlmeans_tune", _short(t.get("DenoiseTune")) or "none", "none", "ShortName")
        else:
            t.pop("DenoiseTune", None)
    else:
        t.pop("DenoisePreset", None)
        t.pop("DenoiseTune", None)
    # video
    ve = _short(t.get("VideoEncoder")) or "x265_10bit"
    t["VideoEncoder"] = jb.video_encoder_for(ve, _encoder_lists_for(ve))
    for k in ("VideoProfile", "VideoLevel"):
        s = _short(t.get(k)) or "auto"
        t[k] = {"DisplayName": hc.nice_name(s), "ShortName": s}
    vp = _short(t.get("VideoPreset"))
    if vp:
        t["VideoPreset"] = {"DisplayName": hc.nice_name(vp), "ShortName": vp}
    else:
        t.pop("VideoPreset", None)
    t["VideoTunes"] = [{"DisplayName": hc.nice_name(_short(x)), "ShortName": _short(x)} for x in (t.get("VideoTunes") or [])
                       if _short(x) and _short(x).lower() != "none"][:4]
    # zvuk: stopy ze skenu podle čísla stopy (údaje o stopě zdroje se nepřebírají z prohlížeče)
    mux = hc.CONTAINER_BY_ID.get(t["OutputFormat"], hc.CONTAINERS[0])["mux"]
    src_a = {int(a.get("TrackNumber") or 0): a for a in (sti.get("AudioTracks") or [])}
    tracks = []
    for a in (t.get("AudioTracks") or [])[:64]:
        if not isinstance(a, dict):
            continue
        tn = _int((a.get("ScannedTrack") or {}).get("TrackNumber"))
        src = src_a.get(tn)
        if src is None:
            continue
        enc = hc.audio_encoder(_short(a.get("Encoder"))) or hc.audio_encoder("copy")
        lay = src.get("ChannelLayout") or (re.search(r"(\d\.\d) ch", str(src.get("Description") or "")) or [None, ""])[1]
        pcm_ = hc.is_pcm_source(src)
        if enc.get("IsPassthru") and not hc.passthru_compatible(int(src.get("Codec") or 0), enc) and not (pcm_ and enc["ShortName"] == "copy:pcm"):
            enc = hc.audio_encoder("copy")          # kopie jiného kodeku (změněný zdroj stopy) = pořád kopírovat (2.16.0-dev.27)
        hb_in = a.get("HBC") if isinstance(a.get("HBC"), dict) else {}
        # převod bez zvoleného mixu: výchozí mix kodéru podle zdroje („none“ u kopie = totéž pro případný náhradní kodér),
        # AC3 bez datového toku: jako záložní AC3 v pravidlech stop (2.16.0-dev.27) – nikdy Dolby Pro Logic II a 224 kb/s
        mix_in, br_in = a.get("MixDown") or hc.default_mixdown(enc, lay), _int(a.get("Bitrate"), 0)
        if enc["ShortName"] == "ac3" and br_in <= 0:
            br_in = pr.fallback_bitrate(mc.AppState.prep_track_rules, pr.ch_class(min(pr._MIX_CH.get(mix_in, 6), hc.layout_channels(lay))))
        tmpl = {"encoder": enc["ShortName"], "mixdown": mix_in, "bitrate": br_in,
                "samplerate": _num(a.get("SampleRate"), 0), "quality_mode": _int(a.get("EncoderRateType")) == 1,
                "quality": a.get("Quality"), "gain": _int(a.get("Gain")), "drc": _num(a.get("DRC"), 0)}
        fb = _short(t.get("AudioFallbackEncoder")) or "ac3"
        copy_mask = [_short(x) for x in (t.get("AudioPassthruOptions") or [])]
        tr = jb.make_audio_track(src, tmpl, copy_mask, fb, mux, False)
        if a.get("MixDown") and not tr["Encoder"]["IsPassthru"] and any(a["MixDown"] == s for _, s in hc.MIXDOWNS_ALL):
            tr["MixDown"] = a["MixDown"]
        afl = hbx.compact_audio_filters(a.get("AudioFilters"))
        if afl and not tr["Encoder"]["IsPassthru"]:
            tr["AudioFilters"] = afl                # zvukové filtry HandBrake 1.12 (2.17.0-dev.1) – editor je zatím jen nese
        if not tr["Encoder"]["IsPassthru"] and enc["ShortName"] == "ac3" and _int(a.get("Bitrate"), 0) <= 0:
            tr["Bitrate"] = br_in                   # make_audio_track sníží AC3 u stereo zdroje na 224
        if hb_in.get("role") == "ac3" and not tr["Encoder"]["IsPassthru"]:   # záložní AC3 z pravidel stop (2.16.0-dev.14)
            tr["HBC"] = {"role": "ac3", "o": hb_in.get("o") if hb_in.get("o") in ad.ORIGINS else "settings"}
        name = _safe_text(a.get("TrackName"), TRACK_NAME_MAX)
        if name:
            tr["TrackName"] = name
        tracks.append(tr)
    t["AudioTracks"] = tracks
    pr.mark_track_roles(t, sti)                     # komentář podle zvuku u stop přidaných v editoru (2.20.0-dev.3)
    t["AudioPassthruOptions"] = [e for e in (hc.audio_encoder(_short(x)) for x in (t.get("AudioPassthruOptions") or [])) if e]
    t["AudioFallbackEncoder"] = hc.audio_encoder(_short(t.get("AudioFallbackEncoder"))) or hc.audio_encoder("ac3")
    # titulky: stopy ze skenu podle čísla, Foreign Audio Scan, externí SRT / SSA jen ze složky zdroje
    src_s = {int(s.get("TrackNumber") or 0): s for s in (sti.get("Subtitles") or [])}
    subs = []
    for s in (t.get("SubtitleTracks") or [])[:64]:
        if not isinstance(s, dict):
            continue
        st = s.get("SourceTrack") or {}
        if s.get("IsSrtSubtitle") or s.get("SrtPath"):
            tr = srt_track(s.get("SrtPath"), srt_root, s.get("SrtLangCode"), s.get("SrtCharCode"), _int(s.get("SrtOffset")))
            if tr is None:
                # titulky ze souboru, který Manager nevidí (úloha z GUI s cestou na jiném počítači) – zůstanou beze změny
                old = next((x for x in (base_task.get("SubtitleTracks") or []) if isinstance(x, dict)
                            and x.get("SrtPath") and x.get("SrtPath") == s.get("SrtPath")), None)
                if old is None:
                    continue
                tr = copy.deepcopy(old)
        elif st.get("IsFakeForeignAudioScanTrack"):
            if any(x["SourceTrack"].get("IsFakeForeignAudioScanTrack") for x in subs):
                continue
            tr = jb.make_subtitle_track(jb.fas_source())
        else:
            src = src_s.get(_int(st.get("TrackNumber")))
            if src is None:
                continue
            tr = jb.make_subtitle_track(src)
        tr["Burned"] = _bool(s.get("Burned")) and tr["CanBeBurned"]
        tr["Forced"] = _bool(s.get("Forced"))
        tr["Default"] = _bool(s.get("Default"))
        name = _safe_text(s.get("Name"), TRACK_NAME_MAX)
        if name:
            tr["Name"] = name
        subs.append(tr)
    burned = [x for x in subs if x["Burned"]]
    for x in burned[1:]:                               # HandBrake vypálí jen jednu stopu
        x["Burned"] = False
    defaults = [x for x in subs if x["Default"]]
    for x in defaults[1:]:
        x["Default"] = False
    t["SubtitleTracks"] = subs
    # kapitoly a rozsah
    chs = sti.get("Chapters") or []
    names = {}
    for c in t.get("ChapterNames") or []:
        if isinstance(c, dict):
            names[_int(c.get("ChapterNumber"))] = _safe_text(c.get("ChapterName"), 200)
    t["ChapterNames"] = [{"ChapterNumber": c["ChapterNumber"], "Duration": c["Duration"],
                          "ChapterName": names.get(c["ChapterNumber"]) or c.get("ChapterName") or "Chapter %d" % c["ChapterNumber"]}
                         for c in chs]
    if t.get("PointToPointMode", 0) == 0:
        n = max(1, len(chs))
        t["StartPoint"] = min(max(1, t.get("StartPoint", 1)), n)
        t["EndPoint"] = min(max(t["StartPoint"], t.get("EndPoint", n)), n)
    else:
        t["StartPoint"] = max(0, t.get("StartPoint", 0))
        t["EndPoint"] = max(t["StartPoint"] + 1, t.get("EndPoint", 0))
    t["Angle"] = min(max(1, t.get("Angle", 1)), max(1, int(sti.get("AngleCount") or 1)))
    jb.apply_picture(t, sti, changed or "width")
    return t


# kódování externích titulků (HandBrakeCLI --srt-codeset, názvy iconv) – 2.16.0-dev.15 (GUI-2.2.2a): volba v editoru
SRT_CHARSETS = ("UTF-8", "CP1250", "ISO-8859-2", "CP1252", "ISO-8859-1", "CP1251", "UTF-16")


def srt_charset(v) -> str:
    """Kódování z prohlížeče jen ze seznamu (worker ho spojuje čárkou do jednoho přepínače HandBrakeCLI)."""
    c = str(v or "").strip().upper().replace("WINDOWS-", "CP")
    return c if c in SRT_CHARSETS else "UTF-8"


def guess_srt_charset(path: str) -> str:
    """Kódování souboru titulků odhadem (jen čtení): platné UTF-8 → UTF-8, jinak Windows-1250 (české a slovenské titulky
    bývají v něm); v editoru jde změnit."""
    try:
        with open(path, "rb") as f:
            raw = f.read(65536)
    except OSError:
        return "UTF-8"
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return "UTF-16"
    try:
        raw.decode("utf-8")
        return "UTF-8"
    except UnicodeDecodeError as e:
        # useknutý vícebajtový znak na konci přečteného kusu není chyba
        if e.start >= len(raw) - 3:
            return "UTF-8"
        return "CP1250"


def srt_track(path, root: str, lang=None, charset=None, offset=0):
    """Externí titulky (SRT / SSA) – jen soubor ve složce zdroje v Inputs."""
    p = str(path or "")
    if not p or not root or not mc.is_path_within(root, p) or not os.path.isfile(p) or not p.lower().endswith(SUB_EXTS):
        return None
    ssa = p.lower().endswith((".ass", ".ssa"))
    lc = str(lang or "und")[:3].lower() if re.match(r"^[a-z]{3}$", str(lang or "")) else "und"
    return {"Burned": False, "Default": False, "Forced": False,
            "SourceTrack": {"SourceId": 8 if ssa else 7, "TrackNumber": 0, "Language": lc, "LanguageCode": lc,
                            "LanguageCodeClean": lc, "CanBurnIn": True, "CanForce": False,
                            "SubtitleType": 8 if ssa else 7, "IsFakeForeignAudioScanTrack": False,
                            "TypeString": "IMPORTED SSA" if ssa else "IMPORTED SRT"},
            "SrtOffset": max(-600000, min(600000, int(offset or 0))), "SubtitleType": 8 if ssa else 7, "CanBeForced": False, "CanBeBurned": True,
            "IsSrtSubtitle": True, "SrtPath": p, "SrtFileName": os.path.basename(p), "SrtLangCode": lc,
            "SrtLang": lc, "SrtCharCode": srt_charset(charset),
            # cesta vůči složce zdroje – worker si podle ní najde soubor ve svém pohledu na Inputs (SrtPath je cesta Manageru)
            "SrtRel": os.path.relpath(p, root).replace(os.sep, "/")}


def subtitle_files(source_abs: str) -> list:
    """Soubory titulků vedle zdroje (u souboru jeho složka, u složky disku ta složka) – jen čtení."""
    d = source_abs if os.path.isdir(source_abs) else os.path.dirname(source_abs)
    root = prep.inputs_root()
    if not d or not mc.is_path_within(root, d):
        return []
    out = []
    try:
        for e in sorted(os.scandir(d), key=lambda x: x.name.lower()):
            if e.is_file() and e.name.lower().endswith(SUB_EXTS):
                m = re.search(r"[._ -]([a-z]{2,3})(?:[._ -](?:forced|sdh|cc))?\.(srt|ass|ssa)$", e.name.lower())
                lang = m.group(1) if m else "und"
                lang = {"cs": "ces", "cz": "ces", "cze": "ces", "en": "eng", "sk": "slk", "de": "deu", "ger": "deu",
                        "fr": "fra", "fre": "fra"}.get(lang, lang if len(lang) == 3 else "und")
                out.append({"path": e.path, "name": e.name, "lang": lang, "size": e.stat().st_size,
                            "charset": guess_srt_charset(e.path)})
                if len(out) >= SUB_LIST_MAX:
                    break
    except OSError:
        pass
    return out


# ==============================================================================
# Příkaz HandBrakeCLI a sloučené DTS (převodník workeru v samostatném procesu)
# ==============================================================================
def preview(item: dict, dts_hd_mode: str = "") -> dict:
    """{"cli": [...], "dts_drop": [indexy zvukových stop, které by sloučení vynechalo], "error"}."""
    script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cli_preview.py")
    req = {"item": item, "dts_hd_mode": dts_hd_mode or mc.AppState.dts_hd_mode,
           "burn_in_mode": mc.AppState.burn_in_subs, "auto_extract_forced": bool(mc.AppState.auto_extract_forced_subs),
           "hb_version": prep.hb_version_nowait()}         # příkaz pro HandBrake Manageru (2.17.0-dev.1)
    try:
        r = subprocess.run([sys.executable, "-I", script], input=json.dumps(req).encode("utf-8"), capture_output=True,
                           timeout=PREVIEW_TIMEOUT_S)
        out = json.loads((r.stdout or b"{}").decode("utf-8", "replace") or "{}")
        if r.returncode != 0 and not out.get("cli"):
            return {"cli": [], "dts_drop": [], "error": (r.stderr or b"").decode("utf-8", "replace")[-400:]}
        return out
    except (OSError, ValueError, subprocess.SubprocessError) as e:
        return {"cli": [], "dts_drop": [], "error": str(e)[:300]}


def dts_core_map(sti: dict, duration_s: float = 0) -> dict:
    """Blu-ray: DTS-HD MA / HRA → její jádro DTS: {"4": {"core": 3, "bytes": velikost jádra}} (2.16.0-dev.27). Na disku je to
    jedna stopa, HandBrake z ní dělá dvě a jádro dává těsně před ni; editor je ukazuje jako jednu. U souboru (MKV) nic –
    DTS vedle DTS-HD MA je tam opravdu samostatná stopa."""
    if (sti or {}).get("Type") != jb.BD_TYPE:
        return {}
    src = sti.get("AudioTracks") or []
    out = {}
    for a, b in zip(src, src[1:]):
        if int(a.get("Codec") or 0) & hc.AC_DCA and int(b.get("Codec") or 0) & hc.AC_DCA_HD \
                and str(a.get("LanguageCode") or "") == str(b.get("LanguageCode") or ""):
            out[str(int(b.get("TrackNumber") or 0))] = {
                "core": int(a.get("TrackNumber") or 0),
                "bytes": int(int(a.get("Bitrate") or 1536000) / 8 * float(duration_s or 0))}
    return out


def dts_info(task: dict, sti: dict, drop: list, mode: str, duration_s: float) -> dict:
    """Dvojice jádro DTS + DTS-HD MA téže stopy: které stopy sloučení vynechá a kolik místa ušetří (jádro × délka).
    2.16.0-dev.5: u každého jádra i stopa DTS-HD MA, ke které patří (full) – editor je ukáže jako jeden řádek
    „DTS-HD MA + Core“ s Rozdělit / Sloučit. Které jádro se vynechá, rozhoduje worker (find_redundant_dts_core_indices,
    přes náhled příkazu); dvojici pro zobrazení hledá: stejná stopa zdroje (MKV), následující stopa (Blu-ray – HandBrake
    dává jádro před DTS-HD MA), jinak první DTS-HD MA stejného jazyka."""
    tracks = task.get("AudioTracks") or []
    src = {int(a.get("TrackNumber") or 0): a for a in (sti or {}).get("AudioTracks") or []}
    disc = (sti or {}).get("Type") == jb.BD_TYPE

    def _tn(i):
        return int(((tracks[i].get("ScannedTrack") or {}).get("TrackNumber")) or 0)

    def _lang(i):
        sc = tracks[i].get("ScannedTrack") or {}
        return str(sc.get("LanguageCode") or (src.get(_tn(i)) or {}).get("LanguageCode") or "und").lower()

    def _is_hd(j):
        return str(((tracks[j].get("Encoder") or {}).get("ShortName")) or "").lower() == "copy:dtshd"

    pairs = []
    save = 0
    used = set()
    for i in sorted(set(int(x) for x in (drop or []) if 0 <= int(x) < len(tracks))):
        sc = tracks[i].get("ScannedTrack") or {}
        br = int(sc.get("Bitrate") or (src.get(_tn(i)) or {}).get("Bitrate") or 1536000)
        save += int(br / 8 * float(duration_s or 0))
        cands = [j for j in range(len(tracks)) if j != i and j not in used and _is_hd(j)]
        full = next((j for j in cands if _tn(j) == _tn(i)), None)
        # sousední stopa zdroje: Blu-ray – HandBrake dává jádro před DTS-HD MA (o jedna dál), soubor (MKV) – jádro bývá
        # hned za svou DTS-HD MA (o jedna dřív); u souboru by „o jedna dál“ chytlo DTS-HD MA další dvojice
        for off in ((1, -1) if disc else (-1, 1)):
            if full is None:
                full = next((j for j in cands if _tn(j) == _tn(i) + off and _lang(j) == _lang(i)), None)
        if full is None:
            full = next((j for j in cands if _lang(j) == _lang(i)), None)
        if full is not None:
            used.add(full)
        pairs.append({"index": i, "full": full, "track": sc.get("TrackNumber"), "lang": sc.get("LanguageCode"), "bitrate": br})
    return {"pairs": pairs, "mode": mode, "save_bytes": save, "src": dts_core_map(sti, duration_s)}


# ==============================================================================
# Kontroly před odesláním
# ==============================================================================
def checks(item: dict, preset_key: str, exclude_job_id=None, source_abs: str = "") -> list:
    out = []
    t = item.get("Task") or {}
    if not preset_key:
        out.append({"code": "no_preset", "level": "error"})
    if source_abs and not os.path.exists(source_abs):
        out.append({"code": "source_missing", "level": "error"})
    dest = os.path.basename(str(t.get("Destination") or "").replace("\\", "/"))
    if dest:
        # cesta výstupu v Outputs: u filmu s bonusy i se složkou (2.16.0-dev.5), jinak jen název jako dřív
        rel = _rel_out(t.get("Destination"))
        db = SessionLocal()
        try:
            q = db.query(models.Job.id, models.Job.dest_path).filter(
                models.Job.status.in_(["WAITING", "PAUSED", "WAITING_DISK"] + list(mc.ACTIVE_JOB_STATUSES)))
            for jid, dp in q.all():
                if exclude_job_id and jid == exclude_job_id:
                    continue
                if _rel_out(dp) == rel:
                    out.append({"code": "name_in_queue", "level": "warn", "job_id": jid})
                    break
        finally:
            db.close()
        od = mc.get_manager_outputs_dir()
        if od and os.path.exists(os.path.join(od, *_rel_out(t.get("Destination"), lower=False).split("/"))):
            out.append({"code": "name_in_outputs", "level": "warn"})
    if not t.get("AudioTracks"):
        out.append({"code": "no_audio", "level": "warn"})
    # průměrný datový tok bez čísla – HandBrake by nepřevedl (2.16.0-dev.15, GUI-2.1.5b)
    if int(t.get("VideoEncodeRateType") or jb.RATE_CQ) != jb.RATE_CQ and _int(t.get("VideoBitrate")) <= 0:
        out.append({"code": "no_bitrate", "level": "error"})
    sti = item.get("SourceTitleInfo") or {}
    hbv = ((item.get("HBCluster") or {}).get("scan_hb") or "")
    cl = prep._cluster_hb_version()
    if hbv and cl and hbv != cl and sti.get("Type") == jb.BD_TYPE:
        out.append({"code": "hb_version", "level": "warn", "scan": hbv, "cluster": cl})
    if t.get("Anamorphic") == jb.ANAM_AUTO and (t.get("MaxHeight") or 0) and (sti.get("Resolution") or {}).get("Height", 0) > int(t.get("MaxHeight") or 0) \
            and int(t.get("PixelAspectX") or 1) != int(t.get("PixelAspectY") or 1):
        out.append({"code": "anamorphic_downscale", "level": "warn"})
    if (sti.get("HBC") or {}).get("InterlaceDetected") and not t.get("DeinterlaceFilter"):
        out.append({"code": "interlaced", "level": "info"})
    cd = crop_diff(item)
    if cd:
        out.append(dict(cd, code="crop_diff", level="info"))
    # 2.17.0-dev.2: co umí jen HandBrake 1.12 – úlohu převede jen worker s ním (jinak ve frontě počká), jen upozornění
    need = hbx.job_needs_hb112(t)
    if need:
        out.append({"code": "hb112", "level": "info", "need": need, "workers": workers_with_hb("1.12")})
    return out


def _rel_out(path, lower: bool = True) -> str:
    """Výstup relativně k Outputs Manageru (pro porovnání malými písmeny): úloha z Nových úloh se složkou filmu
    „Film/Featurettes/Bonus 1.mkv“; jinak (úloha z GUI, cíl mimo Outputs) jen název souboru – worker zapisuje do Outputs
    bez složek."""
    p = str(path or "").replace("\\", "/")
    od = str(mc.get_manager_outputs_dir() or "").replace("\\", "/").rstrip("/")
    r = os.path.basename(p)
    if od and p.startswith(od + "/"):
        r2 = p[len(od) + 1:]
        if 0 < r2.count("/") <= 2:
            r = r2
    return r.lower() if lower else r


# ==============================================================================
# Model pro editor (stejný pro novou i čekající úlohu)
# ==============================================================================
def _out_name_of(item: dict) -> tuple:
    dest = str((item.get("Task") or {}).get("Destination") or "").replace("\\", "/")
    base = os.path.basename(dest)
    stem, ext = os.path.splitext(base)
    return stem or "output", ext or ".mkv"


def deint_settings() -> dict:
    """Filtr, předvolba a detekce prokládání pro prokládaný zdroj (Nastavení → Příprava, 2.16.0-dev.15)."""
    return pr.sanitize_deint({"filter": getattr(mc.AppState, "prep_deint_filter", "bwdif"),
                              "preset": getattr(mc.AppState, "prep_deint_preset", "default"),
                              "comb": getattr(mc.AppState, "prep_comb_detect", "default")})


def modified_of(t: dict, sti: dict, base: dict) -> list:
    """Volby úlohy odlišné od presetu (2.16.0-dev.15, R8): automatické odstranění prokládání, které Příprava zapne
    u prokládaného zdroje (filtr podle Nastavení → Příprava), se nepočítá – úloha bez ruční úpravy není „(Modified)“."""
    mod = ps.modified_keys(t, base) if base else []
    if "PictureDeinterlaceFilter" in mod and (sti.get("HBC") or {}).get("InterlaceDetected") \
            and str((base or {}).get("PictureDeinterlaceFilter") or "off").lower() == "off":
        want = jb.deint_task_fields(deint_settings())
        if int(t.get("DeinterlaceFilter") or 0) == want["DeinterlaceFilter"] \
                and int(t.get("CombDetect") or 0) == want["CombDetect"] \
                and str(((t.get("DeinterlacePreset") or {}).get("ShortName")) or "default") == want["DeinterlacePreset"]["ShortName"]:
            mod = [k for k in mod if k != "PictureDeinterlaceFilter"]
    return mod


def _sti_duration(sti: dict) -> float:
    d = (sti.get("HBC") or {}).get("DurationS")
    return float(d) if d else jb.hms_to_s(sti.get("Duration"))


EST_WARN = 0.75                                  # od kolika zdroje web řekne, že výsledek nejspíš nebude o moc menší


def est_facts(item: dict, preset_name: str) -> dict:
    """Co o úloze rozhoduje o velikosti výsledku (eta_model.SizeModel, 2.20.0-dev.1) – počítá se při uložení úlohy, odhad až při zobrazení."""
    t, sti, hbc = item.get("Task") or {}, item.get("SourceTitleInfo") or {}, item.get("HBCluster") or {}
    dur, res = _sti_duration(sti), sti.get("Resolution") or {}
    part = mc.job_range_duration_sec(item, dur)
    tags, _mp = mc._eta_filter_tags(item, t)
    g, cq = hbc.get("grain") or {}, int(t.get("VideoEncodeRateType") or jb.RATE_CQ) == jb.RATE_CQ
    out = {"enc": _mshort(t.get("VideoEncoder"), "ShortName"), "px": int(t.get("Width") or 0) * int(t.get("Height") or 0), "flt": ",".join(tags), "dur": round(part or dur, 1),
           "kind": mc.etm.preset_kind(preset_name), "in4": int(res.get("Width") or 0) > 2600 or int(res.get("Height") or 0) > 1100}
    if out["enc"].startswith("x265") and _mshort(t.get("VideoPreset"), "ShortName").lower() != "slow":
        out["pre"] = _mshort(t.get("VideoPreset"), "ShortName").lower()          # předvolba a RDOQ mění velikost při stejném RF (2.20.0-dev.6)
        if mc.x265_rdoq(t):
            out["rq"] = 1
    ox = mc.eta_opts_key(out["enc"], t, sti=sti)                                   # volby kodéru jiné než v presetech HB Clusteru (2.20.0-dev.17)
    if ox:
        out["ox"] = ox
    import size_test
    if part:
        out.update(part=1, full=round(dur, 1), rg=size_test.part_tag(item, dur))
    if cq and t.get("Quality") is not None:
        out["rf"] = _num(t.get("Quality"))
    elif not cq:
        out["br"] = int(_num(t.get("VideoBitrate")) or 0)
    out.update({k: g[q] for k, q in (("gr", "o"), ("y", "y")) if g.get(q)})
    sz = int(((hbc.get("src_title") or {}).get("bytes")) or 0)
    if sz:
        out["sb"] = sz
    # velikost změřená na ukázkách (2.20.0-dev.16): otisk nastavení obrazu, totéž bez RF a předvolby kodéru a co v souboru bude kromě obrazu
    out.update(sg=size_test.sig_of(item), sh=size_test.sig_of(item, ("Quality", "VideoPreset")), rp=size_test.plan(item))
    return out


def size_estimate(ef: dict, src_bytes: int = 0, name: str = "", path: str = "", rel: str = "", title: int = 0):
    """Odhad velikosti výsledku: {"b": bajty, "lo", "hi": osm z deseti výsledků, "src": velikost zdroje, "m": z kolika ukázek filmu je změřený,
    "nr": 1 = změřený s jiným RF, "un": 1 = s takovým nastavením kodéru se zatím nepřevádělo, u málo zmenšeného i "rf2", "b2": s jakým RF by měl asi 60 % zdroje}. None = neví se (grafika, neznámá délka).
    rel a title = film, jehož měření (size_test, 2.20.0-dev.16) má přednost před odhadem podle dosavadních převodů."""
    if not isinstance(ef, dict) or not ef.get("dur") or not ef.get("px"):
        return None
    src, add = 0 if ef.get("part") else int(ef.get("sb") or src_bytes or 0), 0.0                   # add = zvuk a titulky, když se vědí zvlášť
    import size_test
    k = size_test.known(rel, title, ef) if rel and not ef.get("br") else None
    if ef.get("br") or k:                                # datový tok obrazu je daný úlohou, nebo změřený na ukázkách
        v, h, add = k[:3] if k else (ef["br"] * 125.0 * ef["dur"], 0.05, size_test.extras(rel, title, ef))
        out = dict({"b": int(v + add), "lo": int(v * (1 - h) + add), "hi": int(v * (1 + h) + add), "src": src}, **({"m": k[3]} if k else {}), **({"nr": 1} if k and k[4] else {}))
    else:
        n, sp = mc.eta_predict_size(ef.get("enc"), ef.get("rf"), ef, ef["dur"], src, bool(ef.get("part")), ef.get("pre") or "slow", kind=ef.get("kind") or "", res_in="4K" if ef.get("in4") else "",
                                    series=mc.eta_series_key(name) if name else "", src=mc._eta_src_key(path) if path else "")
        if n <= 0:
            return None
        out = {"b": n, "lo": int(n / sp), "hi": int(n * sp), "src": src}
        if ef.get("ox") and not mc.eta_opts_known(ef["ox"]):
            out["un"] = 1                                # s tímhle nastavením kodéru se tu zatím nepřevádělo
    n = out["b"]
    k = mc.etm.rf_size_slope(mc._eta_enc_family(ef.get("enc")), ef.get("gr"), ef.get("kind") or "") if ef.get("rf") is not None else 0.0
    if src and n >= EST_WARN * src:
        out["warn"] = True
        up = math.ceil(2 * math.log((n - add) / (0.6 * src - add)) / -k) / 2 if k and add < 0.6 * src else 0.0
        if 0.5 <= up <= 5.0:
            out.update(rf2=ef["rf"] + up, b2=int((n - add) * math.exp(k * up) + add))
    return out


def model(item: dict, preset_key: str, mode: str, ident, token: str = "", extra: dict = None,
          with_preview: bool = True) -> dict:
    t = item.get("Task") or {}
    sti = item.get("SourceTitleInfo") or {}
    base, meta = get_preset(preset_key) if preset_key else (None, None)
    mod = modified_of(t, sti, base) if base else []
    eff = ad.effective(item)                    # doplňky HB Clusteru s původem (2.16.0-dev.14, R14)
    dts_mode = eff["dts"]["v"]
    pv = preview(item, "merge") if with_preview else {"cli": [], "dts_drop": []}
    stem, ext = _out_name_of(item)
    hbc = item.get("HBCluster") or {}
    m = {"ok": True, "mode": mode, "id": ident, "token": token, "item": item, "preset_key": preset_key,
         "preset": meta, "modified": mod, "out_name": stem, "out_ext": ext,
         "dts": dts_info(t, sti, pv.get("dts_drop"), dts_mode, _sti_duration(sti)),
         # „Sloučit / Rozdělit“ bez ruční volby = zděděná hodnota (preset, jinak Nastavení)
         "dts_setting": ad.inherited(item, "dts"),
         "addons": eff, "addons_set": {k: v for k, v in ad.job_manual(item).items() if k != "dts"},
         "ac3_origin": "preset" if hbc.get("ac3_off_preset") or hbc.get("ac3_rules_preset") else "settings",
         "devs": ad.static_devs(item),
         "cli": (preview(item, dts_mode).get("cli") if with_preview and dts_mode != "merge" else pv.get("cli")) or []}
    x = dict(extra or {})
    at, late = x.pop("est_at", None) or ("", 0, "", ""), x.pop("late", None)                # (cesta v Inputs, titul, název, celá cesta)
    if late:
        row, notes, pk0, no = late
        at, x["rec"] = (row.rel_path, no, row.name, prep.resolve_rel(row.rel_path)), recommended(row, notes, pk0)
        x["hold"] = bool(prep_grain.holds(row, notes, pk0, no) is True)                       # preset teprve vybere měření zrna (2.20.0-dev.17)
    m["est"] = size_estimate(est_facts(item, (meta or {}).get("name") or ""), int(x.pop("src_b", 0) or 0), at[2], at[3], at[0], at[1])
    m.update(x)
    return m


# ==============================================================================
# Rozpracovaná úloha ze zdroje (Nové úlohy)
# ==============================================================================
def _source_row(db, sid):
    return db.query(models.PrepSource).filter(models.PrepSource.id == int(sid)).first()


def _scan_title_now(row, data: dict, title: int) -> dict:
    """Sken HandBrake jednoho titulu na požádání (titul, který se při načtení neskenoval)."""
    abs_p = prep.resolve_rel(row.rel_path)
    r = prep.run_hb_scan(abs_p, int(title), prep.HB_PREVIEWS, 0)
    t = r["titles"][0] if r.get("titles") else None
    if t is not None:
        hbres = data.setdefault("hb", {"titles": {}})
        hbres.setdefault("titles", {})[str(int(title))] = t
        try:                                   # sloučit s mezipamětí (sken titulu na pozadí mezitím mohl přidat jiný)
            prep.cache_update(row.cache_key, lambda d, _k=str(int(title)), _t=t:
                              d.setdefault("hb", {}).setdefault("titles", {}).__setitem__(_k, _t))
        except OSError:
            pass
    return t


def _titles_of(data: dict) -> list:
    hbres = data.get("hb") or {}
    st = data.get("structure") or {}
    scanned = hbres.get("titles") or {}
    out = []
    for t in st.get("titles") or []:
        if t.get("hb") is None:
            continue
        out.append({"title": int(t["hb"]), "playlist": t.get("mpls") or "", "duration": t.get("duration"),
                    "chapters": t.get("chapters"), "scanned": str(t["hb"]) in scanned,
                    "main": int(t["hb"]) == int(hbres.get("main") or -1)})
    if not out:
        for k, t in sorted(scanned.items(), key=lambda kv: int(kv[0])):
            out.append({"title": int(k), "playlist": "", "duration": jb.duration_s(t.get("Duration")),
                        "chapters": len(t.get("ChapterList") or []), "scanned": True,
                        "main": int(k) == int(hbres.get("main") or -1)})
    return out[:2000]


def _set_preset_ref(item: dict, preset_key: str, meta: dict = None):
    """Klíč a generace presetu v bloku HBCluster úlohy. Generace jde do tagu ENCODING_PRESET_VER ve výsledném MKV;
    u vestavěných presetů HandBrake a u úloh z GUI (bez nové volby presetu) se nevyplní – verzi neznáme."""
    hbo = item.setdefault("HBCluster", {})
    hbo["preset_key"] = preset_key
    ver = (meta or {}).get("ver")
    if ver:
        hbo["preset_ver"] = int(ver)
    else:
        hbo.pop("preset_ver", None)


# ------------------------------------------------------------------------------ dávka (2.16.0-dev.4)
# Předvyplnění všech načtených zdrojů, pravidla stop, šablony názvů, verze 1080p ze 4K, presety seriálů, hromadné
# úpravy. Rozpracovaná úloha (prep_items) má v notes: default (proč tento preset), review (co zkontrolovat), variant
# (main / 1080p), manual (upraveno ručně), reviewed (uživatel úlohu prošel v editoru), sum (přehled pro tabulku),
# rules (zpráva pravidel stop).
_draft_lock = threading.RLock()
DRAFT_VARIANTS = ("main", "1080p", "cut", "extra", "episode")   # cut = další verze filmu, extra = bonus (2.16.0-dev.5),
                                                              # episode = díl seriálu na disku (2.16.0-dev.11)
DISPLAY_PRESET = "hbc:1080p Digital"      # „vybrat ručně“: úloha se zobrazí s tímto presetem, do fronty nepůjde
AUTOFILL_EVERY_S = 15.0
_autofill = {"started": False, "event": threading.Event(), "stop": False}


def _rules_now() -> dict:
    return pr.sanitize_track_rules(getattr(mc.AppState, "prep_track_rules", {}))


def _naming_now() -> dict:
    return pr.sanitize_naming(getattr(mc.AppState, "prep_naming", {}))


def _row_info(row) -> dict:
    try:
        return json.loads(row.info) if row.info else {}
    except ValueError:
        return {}


def series_key(film: dict) -> str:
    return re.sub(r"[\W_]+", " ", str((film or {}).get("show") or "").lower()).strip()[:200]


def series_preset_for(film: dict):
    """Preset pro díl seriálu: série, jinak celý seriál (Nové úlohy → seriál). → klíč nebo "" (i u série, která je na doporučeném presetu,
    když má celý seriál svůj – „auto“, 2.20.0-dev.16)."""
    k = series_key(film)
    if not k:
        return ""
    m = (getattr(mc.AppState, "prep_series_presets", {}) or {}).get(k) or {}
    se = film.get("season")
    x = m.get(str(se)) if se is not None and m.get(str(se)) else (m.get("*") or "")
    return "" if x == "auto" else x


def _source_stem(row) -> str:
    base = os.path.splitext(row.name)[0] if row.kind in ("file", "iso", "iso_bd", "iso_dvd") else row.name
    return safe_out_name(base)


def _out_stem(row, sti: dict, task: dict, preset: dict, preset_key: str, variant: str, edition: str = "",
              film_row=None) -> str:
    """Název výstupu: šablona z Nastavení (u filmů), jinak podle zdroje; u verze 1080p přípona podle knihovny;
    edition = edice zvolené verze filmu (víc střihů na disku, 2.16.0-dev.5); film_row = film bonusového disku."""
    if film_row is not None:
        row = film_row
    film = prep.film_of(row.rel_path, row.name, row.kind)
    version = ""
    if variant == "1080p":
        version = "1080p"
    elif preset_key and pr.is_4k_sti(sti) and 0 < int(preset.get("PictureHeight") or 0) <= 1080:
        version = "1080p"                     # 4K zdroj s presetem 1080p (konvence autora: „Název (ROK) - 1080p“)
    parts = [x for x in str(row.rel_path or "").split("/") if x]
    folder = parts[-2] if len(parts) >= 2 else ""
    m_ = _row_info(row).get("main") or {}
    hdr = str(m_.get("hdr") or "")
    if m_.get("hdr_warn") == "dv_meta" or m_.get("hdr_warn") == "dv_premux" and not getattr(mc.AppState, "smart_premux", False):
        hdr = str(m_.get("hdr_base") or hdr)  # Dolby Vision disku zůstane jen s Pre-Muxem (2.16.0-dev.29) a bez údajů o displeji ji HandBrake vynechá – název bez DV
    fields = pr.name_fields(film, task, sti, row.kind, row.name, folder, hdr)
    naming = _naming_now()
    if film.get("ep_label"):
        # díl seriálu ze souboru (2.16.0-dev.15, R6): šablona dílu jako u dílů z disku; s Vypnuto název podle zdroje
        ep = file_episode(row)
        if ep is not None and naming.get("profile", "off") != "off":
            stem = episode_stem(ep)
            return safe_out_name(stem + (" - " + version if version else ""))
        naming = dict(naming, profile="off")
    return safe_out_name(pr.render_name(naming, fields, _source_stem(row), version, edition))


# Formát souhrnu rozpracované úlohy (notes.sum) – 2.16.0-dev.15 (P12): úlohy uložené starší verzí (bez údajů, které
# nová verze ukazuje – např. prokládání z dev.13) se při startu přepočítají z uložené úlohy (úloha sama se nemění).
# 3 = 2.16.0-dev.17: jádra DTS, která sloučení vynechá (sloupec Zvuk ve výsledku) – přepočítá i stopy odeslaných úloh
# 4 = 2.16.0-dev.18: Dolby Atmos a DTS:X v názvu stopy (TrueHD Atmos)
# 5 = 2.16.0-dev.27: u každé kopírované DTS-HD MA je vidět, že má jádro uvnitř
# 8 = 2.20.0-dev.3: komentář a zvukový popis u stop (rl)
# 9 = 2.20.0-dev.16: otisk nastavení a stopy výsledku pro velikost změřenou na ukázkách (ef.sg, sh, rp)
DRAFT_SUM_FORMAT = 10


def _tracks_sum(item: dict) -> dict:
    eff = ad.effective(item)
    return pr.tracks_summary((item or {}).get("Task") or {}, eff["lpcm"], eff["dts"],
                             pr.forced_numbers((item or {}).get("SourceTitleInfo")))


def _lang_present(task: dict, lang: str) -> tuple:
    a = any(pr.lang_key((t.get("ScannedTrack") or {}).get("LanguageCode")) == lang for t in task.get("AudioTracks") or [])
    s = any(pr.lang_key((t.get("SourceTrack") or {}).get("LanguageCode") or t.get("SrtLangCode")) == lang
            for t in task.get("SubtitleTracks") or [])
    return a, s


CROP_DIFF_PCT = 2.5         # rozdíl protilehlých ořezů v % rozměru zdroje, od kterého stojí za kontrolu


def crop_diff(item: dict):
    """2.18.0-dev.3: automatický ořez, který je nahoře a dole (nebo vlevo a vpravo) hodně různý. HandBrake bere střední
    hodnotu z ukázkových snímků – vypálené titulky nebo logo v černém pruhu ho zmatou a pruh z části zůstane (film Run 2020:
    nahoře 276, dole 74). → {"side": "tb" / "lr", "a", "b"} nebo None. Ruční ořez se nehlídá."""
    t = item.get("Task") or {}
    c = t.get("Cropping") or {}
    if _int(c.get("CropMode")) not in (jb.CROP_AUTO, jb.CROP_LOOSE):
        return None
    res = (item.get("SourceTitleInfo") or {}).get("Resolution") or {}
    for side, a, b, size in (("tb", "Top", "Bottom", "Height"), ("lr", "Left", "Right", "Width")):
        full = _int(res.get(size))
        if full > 0 and abs(_int(c.get(a)) - _int(c.get(b))) * 100.0 / full >= CROP_DIFF_PCT:
            return {"side": side, "a": _int(c.get(a)), "b": _int(c.get(b))}
    return None


def draft_notes(item: dict, preset_key: str, meta: dict, dflt: dict, rules_on: bool, variant: str = "main",
                prev: dict = None, manual=None, reviewed=None, tinfo: dict = None) -> dict:
    """Poznámky rozpracované úlohy: co zkontrolovat a přehled pro tabulku (počítá se při každém uložení).
    tinfo = titul disku (2.16.0-dev.5): klíč titulu, edice verze filmu, bonus (druh, název); None = jako dosud."""
    prev = prev or {}
    tinfo = tinfo if tinfo is not None else {k: prev.get(k) for k in ("key", "edition", "extra", "episode") if prev.get(k)}
    t = item.get("Task") or {}
    sti = item.get("SourceTitleInfo") or {}
    d = dflt if dflt is not None else prev.get("default")
    # první jazyk pravidel: vlastní pravidla presetu (2.16.0-dev.17; bez vybraných jazyků = nechává všechny), jinak Nastavení
    rl = (item.get("HBCluster") or {}).get("rules_langs")
    langs = rl if isinstance(rl, list) else _rules_now()["langs"]
    first = langs[0] if langs else ""
    if reviewed is None and not prev and (d or {}).get("grp_rv"):
        reviewed = True                      # zapamatované nastavení dílů „zkontrolováno“ (2.16.0-dev.17, N1)
    review = []
    if not preset_key:
        review.append({"code": "no_preset"})
    elif d and d.get("verify") and preset_key == d.get("key"):
        review.append({"code": "verify_preset", "year": d.get("year")})
    has_a, has_s = _lang_present(t, first) if first else (True, True)
    if rules_on and first and first != "und" and not has_a and not has_s:
        review.append({"code": "no_lang", "lang": first})
    if (sti.get("HBC") or {}).get("InterlaceDetected") and not t.get("DeinterlaceFilter"):
        review.append({"code": "interlaced"})
    cd = crop_diff(item)
    if cd:
        review.append(dict(cd, code="crop_diff"))
    stem, ext = _out_name_of(item)
    res = sti.get("Resolution") or {}
    ow, oh = int(t.get("Width") or 0), int(t.get("Height") or 0)
    sm = {"preset_name": (meta or {}).get("name") or "", "out": stem + ext,
          "res": pr.resolution_label(ow or res.get("Width"), oh or res.get("Height")),
          "tracks": _tracks_sum(item),
          "no_audio_first": bool(rules_on and first and first != "und" and not has_a), "lang": first if rules_on else ""}
    if int(t.get("VideoEncodeRateType") or 2) == jb.RATE_CQ and t.get("Quality") is not None:
        try:
            sm["rf"] = round(float(t.get("Quality")), 2)           # RF pro hodnotu v detailu a liště výběru (P8)
        except (TypeError, ValueError):
            pass
    sm["ef"] = est_facts(item, sm["preset_name"])                      # odhad velikosti výsledku (2.20.0-dev.1)
    # prokládání (2.16.0-dev.13, bod 8.45): seznam Nových úloh ukáže, že úloha prokládání odstraní (nebo že ho nechává)
    interlaced = bool((sti.get("HBC") or {}).get("InterlaceDetected"))
    di = t.get("DeinterlaceFilter", 0)
    # 2.16.0-dev.15 (Gemini R10): vždy zapsat – progresivní úloha (bonus, díl) pak nezdědí „Prokládaný“ od hlavního titulu
    sm["interlaced"] = interlaced
    sm["deint"] = {jb.DEINT_YADIF: "yadif", jb.DEINT_DECOMB: "decomb", jb.DEINT_BWDIF: "bwdif"}.get(di, "") if di else ""
    out = {"default": d, "review": review, "variant": variant if variant in DRAFT_VARIANTS else "main",
           "manual": bool(prev.get("manual")) if manual is None else bool(manual),
           "reviewed": bool(prev.get("reviewed")) if reviewed is None else bool(reviewed),
           "rules_on": bool(rules_on), "sum": sm}
    for k in ("key", "edition", "extra", "episode"):
        if tinfo.get(k):
            out[k] = tinfo[k]
    if prev.get("name_manual"):
        out["name_manual"] = True                # výstup přejmenovaný ručně (šablona dílu ho nepřepíše, R6)
    if prev.get("fork_of"):
        out["fork_of"] = int(prev["fork_of"])    # další varianta z editoru po Do fronty (2.16.0-dev.17, N2)
    if prev.get("again"):
        out["again"] = True                      # nová úloha z Převést znovu (2.18.0-dev.3) – při zavření editoru jde zahodit
    if prev.get("grain"):
        out["grain"] = prev["grain"]             # změřené zrno titulu (prep_grain, 2.20.0-dev.1)
    if prev.get("trial"):
        out["trial"] = prev["trial"]             # nastavení převzaté z převedené části filmu (_from_trial, 2.20.0-dev.17)
    if prev.get("rv_hold") and out["reviewed"] and not out["manual"] and (d or {}).get("by") != "grain":
        out["rv_hold"] = True                    # prošel ji, než byl film změřený – preset podle zrna ještě dostane
    if prev.get("send") and not out["manual"]:
        out["send"] = prev["send"]               # do fronty hned po změření zrna
    out["sf"] = DRAFT_SUM_FORMAT
    od = str((item.get("HBCluster") or {}).get("out_dir") or "")
    if od:
        sm["dir"] = od
    return out


def _dest_path(out_dir: str, fname: str) -> str:
    """Cíl úlohy na Manageru: Outputs[/složka filmu[/podsložka bonusu]]/soubor (worker bere složku z HBCluster.out_dir)."""
    parts = [x for x in str(out_dir or "").split("/") if x]
    return os.path.join(mc.get_manager_outputs_dir(), *parts, fname)


def _struct_title(data: dict, title: int):
    st = (data or {}).get("structure") or {}
    if st.get("disc") != "bd":
        return None
    return next((t for t in st.get("titles") or [] if t.get("hb") is not None and int(t["hb"]) == int(title)), None)


_FULL_CODECS = {"TrueHD": "truehd", "DTS-HD MA": "dtshd_ma", "DTS-HD HRA": "dtshd_hra"}


def audio_core_map(data: dict, title: int, sti: dict) -> dict:
    """Blu-ray: které zvukové stopy ve skenu HandBrake jsou jádro jiné stopy (AC3 z TrueHD, DTS z DTS-HD MA / HRA).
    Na disku je to jedna stopa, HandBrake z ní dělá dvě (disc_structure.hb_audio_tracks – stejné pořadí jako sken).
    → {číslo stopy jádra: "truehd" / "dtshd_ma" / "dtshd_hra"}; nesedí-li počet stop se skenem, prázdné."""
    t = _struct_title(data, title)
    if t is None:
        return {}
    lst = ds.hb_audio_tracks(t.get("audio") or [])
    src = sti.get("AudioTracks") or []
    if len(lst) != len(src):
        return {}
    out = {}
    for i, a in enumerate(lst[:-1]):
        nx = lst[i + 1]
        if a.get("codec") in ("AC3", "DTS") and nx.get("pid") == a.get("pid") and nx.get("codec") in _FULL_CODECS:
            if (a["codec"] == "AC3") == (nx["codec"] == "TrueHD"):
                out[str(int(src[i].get("TrackNumber") or (i + 1)))] = _FULL_CODECS[nx["codec"]]
    return out


def _title_interlaced(data: dict, title: int) -> bool:
    """Prokládaný obraz podle struktury disku (1080i, 480i, 576i)."""
    t = _struct_title(data, title)
    return bool(t and str((t.get("video") or {}).get("format") or "").endswith("i"))


def _title_disc_dv(data: dict, title: int) -> int:
    """Dolby Vision titulu disku podle struktury (2.16.0-dev.29): UHD Blu-ray ji má ve druhé obrazové stopě (profil 7,
    PID 0x1015). HandBrake ji při převodu přímo z disku nevidí a nepřenese – zachová ji jen Pre-Mux. → 7, jinak 0."""
    t = _struct_title(data, title)
    return 7 if t and str((t.get("video") or {}).get("hdr") or "") == "dv" else 0


def _file_interlaced(row) -> bool:
    """Soubor s prokládaným obrazem podle ffprobe (field_order tt / bb / tb / bt) ze souhrnu zdroje (2.16.0-dev.11).
    Od 2.16.0-dev.14 (V4) souhrn údaj z ffprobe drží i po skenu HandBrake (prep._merge_pre_scan)."""
    if getattr(row, "kind", "") != "file":
        return False
    return bool((_row_info(row).get("main") or {}).get("interlaced"))


def _dvd_source(data: dict) -> bool:
    """DVD-Video (složka i ISO) – obraz je vždy 480i / 576i (2.16.0-dev.14, R1)."""
    return ((data or {}).get("structure") or {}).get("disc") == "dvd" or (data or {}).get("kind") in ("dvd", "iso_dvd")


def _episode_preset(row, sti: dict, ep: dict, grain: dict = None) -> tuple:
    """Preset dílu seriálu na disku (2.16.0-dev.11): Preset dílů zvolený u disku, jinak preset seriálu / série
    (Nové úlohy → seriál, i ze souborů), jinak výchozí podle tabulky „Který preset kdy“ (rok seriálu, je-li)."""
    pk = str(((sel_of(row).get("series")) or {}).get("preset") or "")
    if pk and get_preset(pk)[0] is not None:
        return pk, {"key": pk, "reason": "series", "verify": False, "season": ep.get("s")}
    sp = series_preset_for({"show": ep.get("show") or "", "season": ep.get("s")})
    if sp and get_preset(sp)[0] is not None:
        return sp, {"key": sp, "reason": "series", "verify": False, "season": ep.get("s")}
    names = ["%s (%s)" % (ep.get("show") or "", ep["year"])] if ep.get("year") else []
    d = default_preset_for(sti, names + [row.name, row.rel_path], grain)
    return d["key"], d


def bonus_preset_for(sti: dict, film_pk: str = "") -> tuple:
    """Výchozí preset bonusu (Nastavení → Nové úlohy): Digital podle rozlišení (výchozí), jako film, nebo zvolený."""
    mode = str(getattr(mc.AppState, "prep_bonus_preset", "digital") or "digital")
    if mode == "film" and film_pk and get_preset(film_pk)[0] is not None:
        return film_pk, {"key": film_pk, "reason": "bonus_film", "verify": False}
    if mode not in ("digital", "film") and get_preset(mode)[0] is not None:
        return mode, {"key": mode, "reason": "bonus_setting", "verify": False}
    # Digital podle rozlišení = sloupec Digital tabulky „Který preset kdy“ (2.16.0-dev.9; bonus DVD tak dostane SD
    # Digital s anamorfními rozměry); Vybrat ručně nebo smazaný preset → jako dřív 4K / 1080p Digital
    pk = preset_table_now()[pr.res_class(sti)]["digital"]
    if pk == "manual" or get_preset(pk)[0] is None:
        pk = "hbc:4K Digital" if pr.is_4k_sti(sti) else "hbc:1080p Digital"
    return pk, {"key": pk, "reason": "bonus", "verify": False}


def _build_draft_item(row, data: dict, title: int, preset_key: str, out_name: str = "", variant: str = "main",
                      base_task: dict = None, tinfo: dict = None, base_kind: str = "", rules_mode=None,
                      group: bool = True, keep: dict = None) -> tuple:
    """Úloha ze zdroje jako HandBrake GUI + pravidla stop + název podle šablony.
    tinfo (2.16.0-dev.5) = {"key", "edition", "extra": {"kind", "name"}, "out_dir", "film_row", "film_pk"} – titul
    disku: edice verze filmu, bonus (název souboru a výchozí preset bonusu), složka filmu s bonusy.
    rules_mode (2.16.0-dev.17): None = podle zapamatovaného nastavení dílů / presetu / Nastavení, "" = podle pravidel,
    "hb" = stopy přesně jako HandBrake (Upravit vybrané). Zapamatované nastavení dílů série (Upravit vybrané →
    Zapamatovat) se použije u nové úlohy dílu i po změně presetu (preset + úpravy série; zapomenout ho jde v Přípravě);
    group=False: bez něj (Vybrat stopy znovu – bere se jen výběr stop).
    keep = proč má úloha svůj preset, když se sestavuje znovu se stejným (změna RF podle zrna zůstane, 2.20.0-dev.16).
    → (položka fronty, klíč presetu, výchozí preset (proč), pravidla použita)"""
    tinfo = tinfo or {}
    titles = (data.get("hb") or {}).get("titles") or {}
    tj = titles.get(str(int(title)))
    if tj is None:
        tj = _scan_title_now(row, data, title)
        if tj is None:
            raise ValueError("scan_failed")
    abs_src = prep.resolve_rel(row.rel_path)
    disc_name = ((data.get("info") or {}).get("disc_name")) or ""
    sti = jb.sti_from_scan(tj, abs_src, row.name, disc_name or row.name, (data.get("hb") or {}).get("main") or 0)
    core = audio_core_map(data, title, sti)
    if core:
        sti["HBC"]["AudioCore"] = core
    rl = prep_roles.found(data, title)          # komentář a zvukový popis poznané podle zvuku (2.20.0-dev.3)
    if rl:
        sti["HBC"]["AudioRole"] = rl
    if _title_interlaced(data, title) or _file_interlaced(row) or _dvd_source(data):
        # prokládaný obraz podle struktury disku (1080i, 576i, 480i) nebo souboru (ffprobe), i když ho HandBrake
        # v náhledech nenašel (2.16.0-dev.11; dřív jen u bonusů) → zapnout (nebo jen doporučit) odstranění prokládání
        sti["HBC"]["InterlaceDetected"] = True
    dflt = None
    grain = prep_grain.measured(row, data, title, variant, tinfo)      # změřené zrno (2.20.0-dev.1); nezměřeno = {}
    limit_1080 = False
    # zapamatované nastavení dílů série / seriálu (2.16.0-dev.17, N1): díly načtené později ho dostanou hned
    grp = _episode_group(row, variant, tinfo) if group else None
    gopts = group_opts_for(grp[0], grp[1]) if grp else {}
    if gopts and not preset_key and gopts.get("preset") and get_preset(gopts["preset"])[0] is not None:
        preset_key = gopts["preset"]
        dflt = {"key": preset_key, "reason": "series", "verify": False,
                "season": int(grp[1]) if str(grp[1] or "").isdigit() else None}
    if rules_mode is None:
        rules_mode = "hb" if gopts.get("rules") == "hb" else ""
    if variant == "1080p" and preset_key:
        # 4K Analog → 1080p Analog, 4K Digital → 1080p Digital, 4K Purist → 1080p Analog; 2.16.0-dev.9 podle tabulky
        # „Který preset kdy“ (řádek 4K → týž sloupec řádku 1080p, base_kind = druh obrazu z výchozího presetu filmu)
        mapped = pr.preset_1080p_for(preset_key, preset_table_now(), base_kind)
        if mapped:
            preset_key = mapped
        p0 = get_preset(preset_key)[0] or {}
        h0 = int(p0.get("PictureHeight") or 0)
        limit_1080 = not (0 < h0 <= 1080)      # preset bez omezení na 1080p: týž preset s omezením na 1920 × 1080
    if not preset_key:
        if variant == "extra":
            preset_key, dflt = bonus_preset_for(sti, str(tinfo.get("film_pk") or ""))
        elif variant == "episode":
            preset_key, dflt = _episode_preset(row, sti, tinfo.get("episode") or {}, grain)
        else:
            film = prep.film_of(row.rel_path, row.name, row.kind)
            sp = series_preset_for(film)
            if sp and get_preset(sp)[0] is not None:
                preset_key = sp
                dflt = {"key": sp, "reason": "series", "verify": False, "season": film.get("season")}
            else:
                dflt = default_preset_for(sti, [row.name, row.rel_path], grain)
                preset_key = dflt["key"]
    preset, meta = get_preset(preset_key) if preset_key else (None, None)
    if preset is None:
        preset_key = ""
        preset, meta = get_preset(DISPLAY_PRESET)        # jen pro zobrazení – do fronty nepůjde bez volby presetu
    container = hc.container_from_fileformat(preset.get("FileFormat"))
    task = jb.build_task(sti, preset, source=abs_src, destination="",
                         encoder_lists=_encoder_lists_for(str(preset.get("VideoEncoder") or "")),
                         interlace_auto=bool(getattr(mc.AppState, "prep_interlace_auto", True)), deint=deint_settings())
    if limit_1080:
        pr.limit_task_to_1080p(task, sti)
    rf_by_grain = _grain_rf(task, (dflt or keep) if variant != "1080p" else (pr.kind_by_grain(prep_grain.strength(grain), prep_grain.rules()) if base_kind else None))
    # pravidla stop: úloha (Přesně jako HandBrake) → preset (okno presetu) → Nastavení (2.16.0-dev.17)
    rules, rules_on, r_orig, ac3_off_by = rules_for(preset_key or DISPLAY_PRESET, preset, rules_mode)
    ac3_n = 0
    if rules_on:
        ac3_n = pr.apply_track_rules(task, sti, preset, rules, r_orig).get("ac3_added", 0)
    pr.mark_track_roles(task, sti, name=rules_on)
    if gopts:
        chg, _skip = _opts_task(task, gopts)
        if chg or any(k in gopts for k in ("quality", "enc_preset", "deint", "denoise", "deband", "sharpen")):
            task = normalize_task(task, task, sti, chg, "")
    if base_task is not None:                 # verze 1080p: stejné stopy jako hlavní úloha
        task["AudioTracks"] = copy.deepcopy(base_task.get("AudioTracks") or [])
        task["SubtitleTracks"] = copy.deepcopy(base_task.get("SubtitleTracks") or [])
        ac3_n = sum(1 for a in task["AudioTracks"] if (a.get("HBC") or {}).get("role") == "ac3")
    if not out_name:
        if tinfo.get("out_name"):              # díl seriálu, bonus seriálu jako speciál (2.16.0-dev.11)
            out_name = pr.safe_part(tinfo["out_name"], 180) or "output"
        elif variant == "extra":
            out_name = pr.safe_part(((tinfo.get("extra") or {}).get("stem")) or ((tinfo.get("extra") or {}).get("name"))
                                    or default_extra_name(title)) or "Bonus"
        else:
            out_name = _out_stem(row, sti, task, preset, preset_key, variant, str(tinfo.get("edition") or ""),
                                 tinfo.get("film_row"))
    out_dir = str(tinfo.get("out_dir") or "")
    task["Destination"] = _dest_path(out_dir, safe_out_name(out_name) + container["ext"])
    name = (meta or {}).get("name") or preset.get("PresetName") or ""
    hbc = {"origin": "web", "prep_source": row.id, "scan_hb": prep.hb_version(), "preset_key": preset_key}
    if out_dir:
        hbc["out_dir"] = out_dir
    if ac3_n:
        hbc["ac3_n"] = int(ac3_n)               # kolik záložních AC3 přidala pravidla (odebraná = odchylka, R5)
    _rules_hbc(hbc, rules, rules_on, r_orig, ac3_off_by, rules_mode)
    pv_add = ad.preset_values(preset)
    if pv_add:
        hbc["addons_preset"] = pv_add           # výjimky presetu se do úlohy zkopírují (pozdější změna presetu ji nezmění)
    hdr_mark(hbc, task, None, True)
    sz = int((_struct_title(data, title) or {}).get("size") or 0)
    if sz > 0:                                  # velikost titulu disku – odhad velikosti výsledku (do fronty se zapíše znovu)
        hbc["src_title"] = {"num": int(title), "bytes": sz}
    if _title_disc_dv(data, title):
        hbc["disc_dv"] = 7                      # worker: Dolby Vision zůstane jen s Pre-Muxem (kontrola obrazu)
    if data.get("iso_own"):
        hbc["iso_own"] = 1                      # ISO, které HandBrake neotevře – jen worker, který ho umí vybalit (2.17.0-dev.8)
    item = jb.build_item(sti, task, name, abs_src, hbc)
    grain_mark(item, grain or prep_grain.own(data, title), rf_by_grain, dflt or keep)
    if preset_key:
        _set_preset_ref(item, preset_key, meta)
    if gopts:
        _addon_opts(item, gopts)
        if gopts.get("reviewed"):
            dflt = dict(dflt or {"key": preset_key, "reason": "series", "verify": False})
            dflt["grp_rv"] = True              # zapamatováno „zkontrolováno“ → nová úloha rovnou Připraveno
    return item, preset_key, dflt, rules_on


GRAIN_RF_ENCODERS = ("x264", "x265")              # stupnice kvality, pro kterou je změna RF změřená (AV1 a grafika mají jinou)


def grain_mark(item: dict, g: dict, rf: float = None, why: dict = None):
    """Změřené zrno do úlohy (HBCluster.grain) pro odhady času a pro Frontu a Dokončené: s = síla v obraze 1080p, o = v rozlišení výsledku,
    rf = změna RF proti presetu (None = nechat, jak je), n, lo, hi = na kolika místech a mezi čím je polovina z nich, sn = podle kolika dílů série.
    why = proč má úloha svůj preset: l = stupeň zrna, yr a yk = rok a druh podle něj, když by vyšel jiný (2.20.0-dev.17), fy = rok, který rozhodl."""
    s = prep_grain.strength(g)
    if s is None:
        return
    hbc = item.setdefault("HBCluster", {})
    rf = (hbc.get("grain") or {}).get("rf") if rf is None else rf
    big = int((item.get("Task") or {}).get("Width") or 0) > 1920 or g.get("d") is None
    w = why if isinstance(why, dict) and why.get("by") == "grain" else {}
    hbc["grain"] = {"s": round(s, 2), "o": round(float(g["s"] if big else g["d"]), 2), **({"y": g["y"]} if g.get("y") else {}), **({"rf": rf} if rf else {}),
                    **{k: g[k] for k in ("n", "lo", "hi", "sn") if g.get(k) is not None}, **({"l": w["lvl"]} if w.get("lvl") is not None else {}),
                    **({"fy": w["year"]} if w.get("fy") else {"yr": w["year"], "yk": w["ykind"]} if w.get("ykind") and w["ykind"] != w.get("kind") else {})}


def _grain_rf(task: dict, d) -> float:
    """Změna RF podle zrna (Nastavení → Příprava, tabulka zrna): přičte se k RF presetu. → o kolik se RF opravdu změnilo."""
    rf = _num((d or {}).get("rf"))
    if not rf or int(task.get("VideoEncodeRateType") or jb.RATE_CQ) != jb.RATE_CQ or task.get("Quality") is None or \
            not _mshort(task.get("VideoEncoder"), "ShortName").startswith(GRAIN_RF_ENCODERS):
        return 0.0
    old = float(task["Quality"])
    task["Quality"] = max(0.0, min(51.0, old + rf))
    return round(task["Quality"] - old, 2)


RULES_HBC_KEYS = ("ac3_n", "ac3_rules_preset", "ac3_off_preset", "ac3_off_job", "rules_langs", "rules_mode")


def _rules_hbc(hbc: dict, rules: dict, rules_on: bool, r_orig: str, ac3_off_by: str, rules_mode: str):
    """Údaje o pravidlech stop v bloku HBCluster úlohy: kolik záložních AC3 přidala, odkud pravidla jsou, kdo záložní
    AC3 vypnul (odchylka od Nastavení R5), první jazyky vlastních pravidel presetu (kontrola „chybí jazyk“) a „přesně
    jako HandBrake“ u úlohy (přestavba úlohy ho zachová)."""
    for k in RULES_HBC_KEYS:
        if k != "ac3_n":
            hbc.pop(k, None)
    if rules_on and r_orig == "preset":
        hbc["ac3_rules_preset"] = True
    if ac3_off_by == "preset":
        hbc["ac3_off_preset"] = True
    elif ac3_off_by == "manual":
        hbc["ac3_off_job"] = True
    if rules_on and rules.get("langs") != _rules_now().get("langs"):
        hbc["rules_langs"] = list(rules.get("langs") or [])[:4]
    if rules_mode == "hb":
        hbc["rules_mode"] = "hb"


def _episode_group(row, variant: str, tinfo: dict):
    """(seriál, série) dílu – díl na disku podle údajů seriálu, díl ze souboru podle názvu; jinak None."""
    if variant == "episode":
        ep = (tinfo or {}).get("episode") or {}
        return (ep.get("show"), ep.get("s")) if ep.get("show") else None
    if variant == "main":
        film = prep.film_of(row.rel_path, row.name, row.kind)
        if film.get("show") and film.get("episode") is not None:
            return film["show"], film.get("season")
    return None


def group_opts_for(show, season) -> dict:
    """Zapamatované nastavení dílů (Upravit vybrané → Zapamatovat): celý seriál ("*") a přes něj série."""
    k = series_key({"show": show})
    m = (getattr(mc.AppState, "prep_group_opts", {}) or {}).get(k) or {} if k else {}
    out = dict(m.get("*") or {})
    if str(season if season is not None else "").isdigit():
        own = m.get(str(int(season))) or {}
        out.update(own)
        if "preset" not in own and ((getattr(mc.AppState, "prep_series_presets", {}) or {}).get(k) or {}).get(str(int(season))) == "auto":
            out.pop("preset", None)                 # série vrácená na doporučený preset (2.20.0-dev.16)
    return out


def _opts_task(t: dict, o: dict) -> tuple:
    """Pole Upravit vybrané (a zapamatovaného nastavení dílů) do zadání úlohy – mění t na místě; rozměry a stopy
    přepočítá normalize_task. → (changed pro normalize_task, [přeskočená pole])"""
    skipped = []
    changed = ""
    if "quality" in o:
        if int(t.get("VideoEncodeRateType") or jb.RATE_CQ) == jb.RATE_CQ:
            t["Quality"] = float(o["quality"])
        else:
            skipped.append("bitrate")                 # úloha s průměrným datovým tokem – RF nemá
    if "enc_preset" in o:
        ve = _mshort(t.get("VideoEncoder"), "ShortName")
        presets = jb.video_encoder_for(ve, _encoder_lists_for(ve)).get("Presets") or []
        if o["enc_preset"] in presets:
            t["VideoPreset"] = {"DisplayName": hc.nice_name(o["enc_preset"]), "ShortName": o["enc_preset"]}
        else:
            skipped.append("enc_preset")              # kodér úlohy tuto předvolbu nemá
    if "deint" in o:
        if o["deint"] == "off":
            t["DeinterlaceFilter"] = jb.DEINT_OFF
            t.pop("DeinterlacePreset", None)
            t["CombDetect"] = 0
        else:
            f, p_ = o["deint"].split(":", 1)
            comb = int(t.get("CombDetect") or 0) or jb.COMB_BY_NAME.get(deint_settings()["comb"], 0)
            t["DeinterlaceFilter"] = jb.DEINT_BY_NAME[f]
            t["DeinterlacePreset"] = hc.filter_obj(f, p_, "default", "ShortName")
            t["CustomDeinterlaceSettings"] = ""
            t["CombDetect"] = comb
    if "denoise" in o:
        if o["denoise"] == "off":
            t["Denoise"] = jb.DN_OFF
            t.pop("DenoisePreset", None)
            t.pop("DenoiseTune", None)
        else:
            parts = o["denoise"].split(":")
            nl = parts[0] == "nlmeans"
            t["Denoise"] = {"nlmeans": jb.DN_NLMEANS, "bm3d": jb.DN_BM3D}.get(parts[0], jb.DN_HQDN3D)
            t["DenoisePreset"] = hc.filter_obj(parts[0], parts[1], "default" if parts[0] == "bm3d" else "medium", "ShortName")
            if nl:
                t["DenoiseTune"] = hc.filter_obj("nlmeans_tune", parts[2] if len(parts) > 2 else "none", "none", "ShortName")
            else:
                t.pop("DenoiseTune", None)
            t["CustomDenoise"] = ""
    if "deband" in o:                                  # Deband (HandBrake 1.12, 2.17.0-dev.2); vlastní nastavení zůstane
        v = o["deband"]
        if v == "custom" and not str(t.get("CustomDeband") or "").strip():
            v = "default"
        t["DebandPreset"] = hc.filter_obj("deband", v, "default")
        if v != "custom":
            t["CustomDeband"] = ""
    if "sharpen" in o:
        if o["sharpen"] == "off":
            t["Sharpen"] = jb.SH_OFF
        else:
            parts = o["sharpen"].split(":")
            t["Sharpen"] = jb.SH_LAPSHARP if parts[0] == "lapsharp" else jb.SH_UNSHARP
            t["SharpenPreset"] = hc.filter_obj(parts[0], parts[1], "medium")
            t["SharpenTune"] = hc.filter_obj(parts[0] + "_tune", parts[2] if len(parts) > 2 else "none", "none")
            t["SharpenCustom"] = ""
    if "crop" in o:
        t.setdefault("Cropping", {})["CropMode"] = {"auto": jb.CROP_AUTO, "loose": jb.CROP_LOOSE,
                                                    "none": jb.CROP_NONE}[o["crop"]]
        changed = "crop"
    if "maxres" in o:
        w, h = pr.JOB_OPT_RES.get(str(o["maxres"]), (None, None))
        t["MaxWidth"], t["MaxHeight"] = w, h
        changed = changed or "width"
    return changed, skipped


def _addon_opts(item: dict, o: dict) -> bool:
    """Doplňky HB Clusteru z Upravit vybrané: on / off = ručně u úlohy, inherit = podle presetu / Nastavení.
    Ruční volba shodná se zděděnou hodnotou se neukládá (úloha dál sleduje preset / Nastavení). True = změna."""
    if not any("ad_" + k in o for k in ad.KEYS):
        return False
    before = json.dumps(item.get("HBCluster") or {}, sort_keys=True)
    man = ad.job_manual(item)
    for k in ad.KEYS:
        v = o.get("ad_" + k)
        if v is None:
            continue
        if v == "inherit":
            man.pop(k, None)
        elif k == "dts":
            man[k] = "merge" if v == "on" else "keep_both"
        else:
            man[k] = v == "on"
    hbo = item.setdefault("HBCluster", {})
    dts = man.pop("dts", None)
    hbo.pop("dts_hd_mode", None)
    if isinstance(hbo.get("addons"), dict):
        hbo["addons"].pop("dts", None)
    if dts is not None and dts != ad.inherited(item, "dts"):
        hbo["dts_hd_mode"] = dts
    keep = {k: v for k, v in man.items() if v != ad.inherited(item, k)}
    if keep:
        hbo["addons"] = keep
    else:
        hbo.pop("addons", None)
    return json.dumps(item.get("HBCluster") or {}, sort_keys=True) != before


def default_extra_name(title) -> str:
    return "Bonus %d" % int(title or 0)


def _main_title(data: dict) -> int:
    return int((data.get("hb") or {}).get("main") or next(iter(((data.get("hb") or {}).get("titles") or {"1": 0}))))


def _insert_draft(db, row, title, preset_key, item, notes) -> models.PrepItem:
    d2 = models.PrepItem(source_id=row.id, created_at=_now())
    db.add(d2)
    d2.title, d2.preset_key, d2.payload = int(title), preset_key, json.dumps(item, ensure_ascii=False)
    d2.out_name, d2.status, d2.updated_at = _out_name_of(item)[0], "draft", _now()
    d2.notes = json.dumps(notes, ensure_ascii=False)
    if (notes.get("variant") or "main") == "main" and '"main_gone"' in (row.titles_sel or ""):
        # odebraná hlavní úloha (drafts_remove) je zpátky – zdroj se zase chová jako dřív
        r = db.query(models.PrepSource).filter(models.PrepSource.id == row.id).first()
        if r is not None:
            sel = sel_of(r)
            sel.pop("main_gone", None)
            r.titles_sel = json.dumps(sel, ensure_ascii=False)
    db.flush()
    return d2


def draft_open(source_id: int, title=None, preset_key: str = "", new: bool = False, draft_id=None) -> dict:
    db = SessionLocal()
    try:
        row = _source_row(db, source_id)
        d = None
        if row is not None and draft_id is not None and not new:
            d = db.query(models.PrepItem).filter(models.PrepItem.id == int(draft_id), models.PrepItem.source_id == row.id,
                                                 models.PrepItem.status == "draft").first()
        elif row is not None and not new:
            ds_ = (db.query(models.PrepItem).filter(models.PrepItem.source_id == row.id, models.PrepItem.status == "draft")
                   .order_by(models.PrepItem.updated_at.desc()).all())
            # hlavní úloha má přednost před odvozenou verzí 1080p
            ds_.sort(key=lambda x: 0 if (_notes(x).get("variant") or "main") == "main" else 1)
            d = ds_[0] if ds_ else None
    finally:
        db.close()                      # jen čtení – sken a sestavení úlohy běží mimo transakci (viz _tx)
    if row is None:
        return {"ok": False, "error": "not_found"}
    if row.status != "ready":
        return {"ok": False, "error": "not_ready"}
    data = prep.cache_load(row.cache_key) or {}
    if not (data.get("hb") or {}).get("titles"):
        return {"ok": False, "error": "not_ready"}
    if d is not None and _notes(d).get("send"):
        send_mark(d.id, None)                    # uživatel úlohu otevřel – sama se teď do fronty nepošle
        prep.ENGINE.bump()
    if d is not None and title is None and not preset_key:
        return model(json.loads(d.payload or "{}"), d.preset_key or "", "draft", d.id, extra=_draft_extra(row, data, d))
    # titul disku (2.16.0-dev.5): stávající úloha si nese svůj titul, nová dostane roli podle seznamu titulů
    if d is not None:
        prev0 = _notes(d)
        variant = prev0.get("variant") or "main"
        t_no = int(title) if title is not None else int(d.title or _main_title(data))
        tinfo = _tinfo_from(row, prev0, json.loads(d.payload or "{}"))
        if title is not None and int(title) != int(d.title or 0):
            tinfo["key"] = title_key_of(data, t_no)
    else:
        t_no = int(title) if title is not None else _main_title(data)
        cls = classify_source(row, data)
        sel = sel_of(row)
        key = title_key_of(data, t_no)
        variant = title_role(cls, key, sel) if key in cls["titles"] else ("extra" if sel.get("bonus_of") else "main")
        tinfo = _title_tinfo(row, cls, sel, key, variant, t_no)
    base_task = _base_task_of(row.id, tinfo.get("key") or "") if variant == "1080p" else None
    try:
        item, pk, dflt, rules_on = _build_draft_item(row, data, t_no, preset_key, variant=variant, base_task=base_task,
                                                     tinfo=tinfo, base_kind=_kind_of(prev0 if d is not None else {}))
    except ValueError as e:
        return {"ok": False, "error": str(e)}
    meta = get_preset(pk)[1] if pk else None
    srt = _srt_files(row)
    with _draft_lock, _tx() as db:
        d2 = db.query(models.PrepItem).filter(models.PrepItem.id == d.id).first() if d is not None else None
        prev = _notes(d2) if d2 is not None else {}
        notes = draft_notes(item, pk, meta, dflt, rules_on, variant, prev, manual=False, tinfo=_tinfo_keep(tinfo))
        if d2 is None or d2.status != "draft":
            if new:
                notes["again"] = True
            d2 = _insert_draft(db, row, t_no, pk, item, notes)
        else:
            d2.title, d2.preset_key, d2.payload = t_no, pk, json.dumps(item, ensure_ascii=False)
            d2.out_name, d2.status, d2.updated_at = _out_name_of(item)[0], "draft", _now()
            d2.notes = json.dumps(notes, ensure_ascii=False)
            db.flush()
        extra = _draft_extra(row, data, d2, srt)
        did = d2.id
    new_key = tinfo.get("key") or ""
    if d is not None and prev0.get("key") and new_key and new_key != prev0.get("key"):
        _sel_move(row.id, prev0["key"], new_key)
    elif d is None and new_key:
        _sel_write(row.id, lambda s2, _k=new_key: s2.setdefault("t", {}).setdefault(_k, {}).update({"on": True}))
        mark_dirty([row.id])
    prep.PREFILL_ERRORS.pop(row.id, None)
    prep.ENGINE.bump()
    return model(item, pk, "draft", did, extra=extra)


def _notes(d) -> dict:
    try:
        return json.loads(d.notes or "{}") if d is not None else {}
    except ValueError:
        return {}


def _srt_files(row) -> list:
    """Titulky vedle zdroje pro _draft_extra. Čte Inputs (NAS) – před zápisovou transakcí, ne v ní (2.18.0-dev.2)."""
    return subtitle_files(prep.resolve_rel(row.rel_path))


def _draft_extra(row, data, d, srt=None) -> dict:
    """Co editor potřebuje vedle úlohy. Volá se i uvnitř zápisové transakce – co čte Inputs nebo si otevírá vlastní sezení databáze (jméno vlastního
    presetu), dopočítá až model() podle „late“."""
    notes = _notes(d)
    return {"source": {"id": row.id, "name": row.name, "rel": row.rel_path, "kind": row.kind,
                       "film": prep.film_of(row.rel_path, row.name, row.kind)},
            "src_b": int(row.size_bytes or 0) if row.kind == "file" else 0, "late": (row, notes, d.preset_key or "", int(d.title or 0)),
            "titles": _titles_of(data), "title": d.title, "default": notes.get("default"),
            "srt_files": [dict(f) for f in (_srt_files(row) if srt is None else srt)],
            "status": d.status, "job_id": d.job_id, "variant": notes.get("variant") or "main",
            "review": notes.get("review") or [], "manual": bool(notes.get("manual")), "reviewed": bool(notes.get("reviewed"))}


def _read_draft(draft_id):
    """(rozpracovaná úloha, zdroj, data skenu) – jen čtení v krátkém sezení (zápis až v _tx)."""
    db = SessionLocal()
    try:
        d = db.query(models.PrepItem).filter(models.PrepItem.id == int(draft_id)).first()
        row = _source_row(db, d.source_id) if d is not None else None
    finally:
        db.close()
    if d is None or row is None:
        return d, row, None
    return d, row, prep.cache_load(row.cache_key) or {}


def roles_into_drafts(sid: int, title: int, roles: dict) -> list:
    """Komentáře poznané podle zvuku do rozpracovaných úloh titulu (prep_roles). → úlohy, které je má sestavit znovu podle pravidel
    (nedotčené); u ostatních se stopy jen označí, výběr ani pořadí se nemění."""
    again = []
    with _tx() as db:
        for d in db.query(models.PrepItem).filter(models.PrepItem.source_id == int(sid), models.PrepItem.title == int(title), models.PrepItem.status == "draft").all():
            item, n = json.loads(d.payload or "{}"), _notes(d)
            hbc = item.setdefault("SourceTitleInfo", {}).setdefault("HBC", {})
            if hbc.get("AudioRole") == roles:
                continue
            if prep_grain._untouched(n) and (item.get("HBCluster") or {}).get("rules_mode") != "hb":
                again.append(d.id)
                continue
            hbc["AudioRole"] = roles
            pr.mark_track_roles(item.get("Task"), item["SourceTitleInfo"])
            d.payload = json.dumps(item, ensure_ascii=False)
            n["sum"] = dict(n.get("sum") or {}, tracks=_tracks_sum(item))
            d.notes = json.dumps(n, ensure_ascii=False)
    return again


def draft_rebuild(draft_id: int, preset_key: str = None, title=None, reviewed=None, why: dict = None,
                  rules_mode=None, auto: bool = False) -> dict:
    """Jiný preset nebo titul: úloha se sestaví znovu (jako v GUI – stopy podle nového presetu).
    why = proč tento preset (sloupec Preset): zvolený uživatelem, pro sérii …; None = beze změny.
    rules_mode (2.16.0-dev.17): None = jako dosud u úlohy (přesně jako HandBrake zůstane), "" = podle pravidel, "hb".
    auto = sestavuje ji Manager sám (zrno, komentáře): když ji mezitím změnil uživatel, platí jeho změna (2.20.0-dev.16)."""
    d, row, data = _read_draft(draft_id)
    if d is None or row is None:
        return {"ok": False, "error": "not_found"}
    if d.status != "draft":
        return {"ok": False, "error": "queued"}
    item_old = json.loads(d.payload or "{}")
    prev = _notes(d)
    variant = prev.get("variant") or "main"
    t_no = int(title) if title is not None else int(d.title or 1)
    pk = preset_key if preset_key is not None else (d.preset_key or "")
    keep_name = _out_name_of(item_old)[0] if title is None else ""
    tinfo = _tinfo_from(row, prev, item_old)
    if title is not None and int(title) != int(d.title or 0):
        tinfo["key"] = title_key_of(data, t_no)      # jiný titul v editoru = jiný zaškrtnutý titul (2.16.0-dev.5)
    base_task = _base_task_of(row.id, prev.get("key") or "") if variant == "1080p" else None
    rm = rules_mode if rules_mode is not None else str((item_old.get("HBCluster") or {}).get("rules_mode") or "")
    try:
        item, pk2, dflt, rules_on = _build_draft_item(row, data, t_no, pk, keep_name if preset_key is None else "",
                                                      variant=variant, base_task=base_task, tinfo=tinfo,
                                                      base_kind=_kind_of(prev), rules_mode=rm,
                                                      keep=prev.get("default") if preset_key is None and title is None and (prev.get("default") or {}).get("key") == pk else None)
    except ValueError as e:
        return {"ok": False, "error": str(e)}
    if pk and not pk2:
        return {"ok": False, "error": "preset_not_found"}
    hbo = item_old.get("HBCluster") or {}
    if hbo.get("dts_hd_mode"):
        item["HBCluster"]["dts_hd_mode"] = hbo["dts_hd_mode"]
    meta = get_preset(pk2)[1] if pk2 else None
    srt = None if in_batch() else _srt_files(row)
    with _tx() as db:
        d2 = db.query(models.PrepItem).filter(models.PrepItem.id == d.id).first()
        if d2 is None or d2.status != "draft":
            return {"ok": False, "error": "not_found" if d2 is None else "queued"}
        if auto and (d2.payload, d2.notes, d2.preset_key) != (d.payload, d.notes, d.preset_key):
            return {"ok": False, "error": "changed"}
        d2.title, d2.preset_key, d2.payload, d2.updated_at = t_no, pk2, json.dumps(item, ensure_ascii=False), _now()
        d2.out_name = _out_name_of(item)[0]
        if why is None and preset_key == "" and dflt:
            why = dflt                       # bez presetu = výchozí podle Nastavení a tabulky (2.16.0-dev.31, VZ-05)
        elif why is None and preset_key is not None and preset_key != (d.preset_key or ""):
            why = {"key": pk2, "reason": "chosen", "verify": False}      # preset vybraný v editoru
        if why and why.get("reason") == "chosen":                       # co vybral Manager předtím, kvůli návratu k doporučenému (2.20.0-dev.16)
            was = prev.get("default") or {}
            rec = was.get("rec") or ({k: was[k] for k in REC_KEYS if was.get(k) is not None} if was.get("key") and was.get("reason") != "chosen" else None)
            why = dict(why, **({"rec": rec} if rec else {}))
        d2.notes = json.dumps(draft_notes(item, pk2, meta, why, rules_on, variant, prev, manual=False, reviewed=reviewed,
                                          tinfo=_tinfo_keep(tinfo)), ensure_ascii=False)
        extra = None if in_batch() else _draft_extra(row, data, d2, srt)
    if title is not None and prev.get("key") and tinfo.get("key") and tinfo["key"] != prev.get("key"):
        _sel_move(row.id, prev["key"], tinfo["key"])
    prep.ENGINE.bump()
    if in_batch():
        return {"ok": True, "id": d.id}
    return model(item, pk2, "draft", d.id, extra=extra)


def _main_task_of(source_id: int):
    """Úloha (Task) hlavní rozpracované úlohy zdroje – pro verzi 1080p se stejnými stopami. Jinak None."""
    return _base_task_of(source_id, "")


def _base_task_of(source_id: int, key: str = ""):
    """Úloha (Task) verze filmu, ze které vznikla verze 1080p: titul „key“ (hlavní film nebo další střih, 2.16.0-dev.5),
    bez klíče hlavní úloha zdroje (úlohy z dev.4). Jinak None."""
    db = SessionLocal()
    try:
        ds_ = db.query(models.PrepItem).filter(models.PrepItem.source_id == int(source_id),
                                               models.PrepItem.status == "draft").order_by(models.PrepItem.id).all()
    finally:
        db.close()
    for d in ds_:
        n = _notes(d)
        v = n.get("variant") or "main"
        if v in ("main", "cut") and ((key and n.get("key") == key) or (not key and v == "main")):
            return (json.loads(d.payload or "{}").get("Task")) or None
    if key:
        return _base_task_of(source_id, "")
    return None


def tracks_by_rules(sti: dict, preset_key: str, container, rules_mode: str = "") -> tuple:
    """Stopy zdroje vybrané znovu podle presetu a pravidel stop – jako Reload v HandBrake GUI (2.16.0-dev.27).
    → (stopy, (pravidla, platí, původ, kdo vypnul záložní AC3), počet přidaných záložních AC3)"""
    key = preset_key if preset_key and get_preset(preset_key)[0] is not None else DISPLAY_PRESET
    preset = get_preset(key)[0]
    v = jb.preset_view(preset)
    t = {"OutputFormat": container, "AudioTracks": jb.select_audio(sti, v), "SubtitleTracks": jb.select_subtitles(sti, v)}
    how = rules_for(key, preset, rules_mode)
    n = pr.apply_track_rules(t, sti, preset, how[0], how[2]).get("ac3_added", 0) if how[1] else 0
    pr.mark_track_roles(t, sti, name=how[1])
    return t, how, int(n)


HDR_DYN_VALUES = (0, 2, 4)                     # bez HDR10+ a Dolby Vision, jen HDR10+, jen Dolby Vision; 6 = vše (výchozí)


def hdr_mark(hbc: dict, task: dict, old=None, own: bool = False):
    """Volba Video → HDR (HDR10+ a Dolby Vision) do bloku HBCluster úlohy (2.16.0-dev.29). HandBrake GUI ji ve frontě
    ukládá (Task.PasshtruHDRDynamicMetadata), ale do převodu nepředá – úloha z GUI proto zůstane, jak by ji převedlo GUI.
    Platí u úloh z Přípravy a editoru (own) a u úlohy z GUI, jen když volbu v editoru někdo změnil. Worker čte hbc["hdr"]."""
    v = task.get("PasshtruHDRDynamicMetadata") if isinstance(task, dict) else None
    v = int(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else 6
    if not own and "hdr" not in hbc and v == (int(old) if isinstance(old, (int, float)) and not isinstance(old, bool) else 6):
        return
    if v in HDR_DYN_VALUES:
        hbc["hdr"] = v
    else:
        hbc.pop("hdr", None)


def _apply_edits(item: dict, task_in: dict, out_name: str, dts_mode: str, changed: str, preset_key: str,
                 addons: dict = None) -> dict:
    sti = item.get("SourceTitleInfo") or {}
    again = {"rules_audio": "AudioTracks", "rules_subs": "SubtitleTracks"}.get(changed)
    if again and isinstance(task_in, dict):
        rm = str((item.get("HBCluster") or {}).get("rules_mode") or "")      # „přesně jako HandBrake“ u úlohy platí dál
        fresh, how, ac3_n = tracks_by_rules(sti, preset_key, task_in.get("OutputFormat", 2), rm)
        task_in = dict(task_in, **{again: fresh[again]})
    # titulky ze souboru jen ze složky zdroje v Inputs Manageru – u úlohy z HandBrake GUI je zdroj cesta z Windows
    # (W:\…), kterou je třeba najít v Inputs stejně jako při otevření editoru (_job_src, 2.16.0-dev.30)
    src, src_ok = _job_src(item)
    srt_root = (src if os.path.isdir(src) else os.path.dirname(src)) if src_ok else ""
    t = normalize_task(item.get("Task") or {}, task_in, sti, changed, srt_root)
    cont = hc.CONTAINER_BY_ID.get(t.get("OutputFormat"), hc.CONTAINERS[0])
    if out_name is not None:
        stem = safe_out_name(out_name)
    else:
        stem = _out_name_of(item)[0]
    dest_dir = os.path.dirname(str((item.get("Task") or {}).get("Destination") or "").replace("\\", "/"))
    if (item.get("HBCluster") or {}).get("origin") == "web" or not dest_dir:
        # úloha z Nových úloh: Outputs, u filmu s bonusy jeho složka (2.16.0-dev.5)
        t["Destination"] = _dest_path(str((item.get("HBCluster") or {}).get("out_dir") or ""), stem + cont["ext"])
    else:                                        # úloha z GUI: složka cíle jako v GUI (worker bere jen název)
        sep = "\\" if "\\" in str((item.get("Task") or {}).get("Destination") or "") else "/"
        t["Destination"] = dest_dir.replace("/", sep) + sep + stem + cont["ext"]
    old_hdr = (item.get("Task") or {}).get("PasshtruHDRDynamicMetadata")
    item["Task"] = t
    hbo = item.setdefault("HBCluster", {})
    hdr_mark(hbo, t, old_hdr, hbo.get("origin") == "web")
    if again == "AudioTracks" and hbo.get("origin") == "web":
        hbo["ac3_n"] = ac3_n
        _rules_hbc(hbo, how[0], how[1], how[2], how[3], rm)
        if not ac3_n:
            hbo.pop("ac3_n")
    if dts_mode in mc.VALID_DTS_HD_MODES:
        # ruční volba shodná se zděděnou hodnotou (preset, jinak Nastavení) se neukládá – úloha dál sleduje Nastavení
        if dts_mode == ad.inherited(item, "dts"):
            hbo.pop("dts_hd_mode", None)
        else:
            hbo["dts_hd_mode"] = dts_mode
        if isinstance(hbo.get("addons"), dict):
            hbo["addons"].pop("dts", None)
    if addons is not None:                      # LPCM 1:1, vynucené titulky, prázdné titulky (2.16.0-dev.14, R14)
        ad.set_manual(item, addons)
    if not hbo:
        item.pop("HBCluster", None)
    base, meta = get_preset(preset_key) if preset_key else (None, None)
    name = (meta or {}).get("name") or ps.valid_name(item.get("SelectedPresetKey") or "")
    if base is not None and name:
        mod = modified_of(t, sti, base)
        item["SelectedPresetKey"] = name + (" (Modified)" if mod else "")
        # co je proti presetu upravené – bublina u „(Modified)“ ve Frontě (2.16.0-dev.15, R8)
        if mod:
            item.setdefault("HBCluster", {})["preset_mod"] = list(dict.fromkeys(str(k) for k in mod))[:40]
        elif isinstance(item.get("HBCluster"), dict):
            item["HBCluster"].pop("preset_mod", None)
            if not item["HBCluster"]:
                item.pop("HBCluster", None)
    return item


def try_item(draft_id, job_id, task) -> dict:
    """Úloha z editoru i s neuloženými změnami – pro skutečný převod v náhledu (prep_frames.encoded, 2.20.0-dev.10). Nic se neukládá."""
    if draft_id is not None:
        d, row, _data = _read_draft(draft_id)
        item, pk = (json.loads(d.payload or "{}"), d.preset_key or "") if d is not None and row is not None else ({}, "")
    else:
        j = _read_job(job_id)
        item, pk = (copy.deepcopy(j.hb_json_payload or {}) if j is not None else {}), ""
    if not isinstance(item, dict) or not isinstance(item.get("Task"), dict):
        return {}
    return _apply_edits(item, task, None, "", "", pk) if isinstance(task, dict) else item


def size_item(draft_id, job_id, task) -> tuple:
    """Úloha z editoru i s neuloženými změnami pro měření velikosti (size_test, 2.20.0-dev.16). → (položka, klíč presetu, jeho název, data skenu)"""
    data, pk = {}, ""
    if draft_id is not None:
        d, _row, data = _read_draft(draft_id)
        pk = (d.preset_key or "") if d is not None else ""
    else:
        j = _read_job(job_id)
        pk = _job_preset_key(j.hb_json_payload or {}) if j is not None else ""
    meta = get_preset(pk)[1] if pk else None
    return try_item(draft_id, job_id, task), pk, (meta or {}).get("name") or "", data or {}


def size_variant(draft_id, job_id, item: dict, pk: str, pn: str, x: dict) -> tuple:
    """Totéž s jiným nastavením k porovnání: x = {"preset": klíč jiného presetu, "rf": kvalita, "pre": předvolba kodéru}. Nic se neukládá.
    → (položka, klíč presetu, jeho název), nedostupný preset = ValueError"""
    key = str(x.get("preset") or "")[:200]
    if key and key != pk:
        if draft_id is not None:
            d, row, data = _read_draft(draft_id)
            n, p = _notes(d), json.loads(d.payload or "{}")
            base = _base_task_of(row.id, n.get("key") or "") if n.get("variant") == "1080p" else None
            item, pk = _build_draft_item(row, data or {}, int(d.title or 1), key, variant=n.get("variant") or "main", base_task=base, tinfo=_tinfo_from(row, n, p), base_kind=_kind_of(n),
                                         rules_mode=str((p.get("HBCluster") or {}).get("rules_mode") or ""))[:2]
        else:
            item, pk = (_rebuild_item(_read_job(job_id), key)[0] or {}), key
        pn = (get_preset(pk)[1] or {}).get("name") or ""
        if pk != key or not isinstance(item.get("Task"), dict):
            raise ValueError("preset_not_found")
    else:
        item = copy.deepcopy(item)
    t = item["Task"]
    if str(x.get("pre") or ""):
        t["VideoPreset"] = {"ShortName": str(x["pre"])[:30]}
    if x.get("rf") is not None:
        q = (mc.hbe.get_encoder(_mshort(t.get("VideoEncoder"), "ShortName")) or {}).get("quality") or {}
        rf = max(float(q.get("min", 0)), min(float(q.get("max", 51)), _num(x["rf"]) or 0.0))
        t.update(Quality=rf, VideoEncodeRateType=jb.RATE_CQ)
    return item, pk, pn


def draft_update(draft_id: int, task: dict, out_name: str = None, dts_mode: str = "", changed: str = "",
                 preset_key: str = None, manual: bool = True, addons: dict = None) -> dict:
    """Úprava rozpracované úlohy (uloží se hned). preset_key bez přestavby = jen odkaz na preset (např. po uložení
    nastavení jako nový preset – úloha se nemění, jen přestane být „(Modified)“)."""
    d, row, data = _read_draft(draft_id)
    if d is None or row is None:
        return {"ok": False, "error": "not_found"}
    if d.status != "draft":
        return {"ok": False, "error": "queued"}
    pk = d.preset_key or ""
    meta = None
    if preset_key and preset_key != pk:
        base, meta = get_preset(preset_key)
        if base is None:
            return {"ok": False, "error": "preset_not_found"}
        pk = preset_key
    old_item = json.loads(d.payload or "{}")
    old_sig = json.dumps([old_item.get("Task"), old_item.get("HBCluster")], sort_keys=True)
    item = _apply_edits(json.loads(d.payload or "{}"), task, out_name, dts_mode, changed, pk, addons)
    if meta is not None:
        _set_preset_ref(item, pk, meta)
    prev = _notes(d)
    # „upraveno ručně“ jen při skutečné změně (zavření editoru bez úprav úlohu neoznačí)
    edited = json.dumps([item.get("Task"), item.get("HBCluster")], sort_keys=True) != old_sig
    meta2 = meta or (get_preset(pk)[1] if pk else None)
    if out_name is not None and safe_out_name(out_name) != _out_name_of(old_item)[0]:
        prev = dict(prev, name_manual=True)
    srt = None if in_batch() else _srt_files(row)
    with _tx() as db:
        d2 = db.query(models.PrepItem).filter(models.PrepItem.id == d.id).first()
        if d2 is None or d2.status != "draft":
            return {"ok": False, "error": "not_found" if d2 is None else "queued"}
        d2.payload, d2.out_name, d2.updated_at = json.dumps(item, ensure_ascii=False), _out_name_of(item)[0], _now()
        d2.preset_key = pk
        d2.notes = json.dumps(draft_notes(item, pk, meta2, None, bool(prev.get("rules_on")), prev.get("variant") or "main",
                                          prev, manual=True if (manual and edited) else None), ensure_ascii=False)
        extra = None if in_batch() else _draft_extra(row, data, d2, srt)
    prep.ENGINE.bump()
    if in_batch():
        return {"ok": True, "id": d.id}
    return model(item, pk, "draft", d.id, extra=extra)


def draft_reviewed(draft_id: int) -> dict:
    """Uživatel úlohu prošel v editoru (zavřel ho): mírné důvody ke kontrole (ověřit preset, chybí jazyk, prokládání,
    minulá chyba) už stav Zkontrolovat nedrží. Bez presetu zůstává Zkontrolovat."""
    with _tx() as db:
        d = db.query(models.PrepItem).filter(models.PrepItem.id == int(draft_id)).first()
        if d is None or d.status != "draft":
            return {"ok": False, "error": "not_found"}
        n = _notes(d)
        row = _source_row(db, d.source_id)
        if row is not None and prep_grain.holds(row, n, d.preset_key or "", int(d.title or 1)):
            n["rv_hold"] = True                  # preset teprve vybere měření zrna (2.20.0-dev.1)
        n["reviewed"] = True
        d.notes = json.dumps(n, ensure_ascii=False)
    prep.ENGINE.bump()
    return {"ok": True}


def send_mark(draft_id: int, send):
    """Do fronty hned po změření zrna (2.20.0-dev.1): send = {"t": čas, "force": i s varováním}, None = neposílat."""
    with _tx() as db:
        d = db.query(models.PrepItem).filter(models.PrepItem.id == int(draft_id), models.PrepItem.status == "draft").first()
        n = _notes(d) if d is not None else {}
        if d is not None and (send or n.get("send")):
            n.pop("send", None)
            if send:
                n["send"] = send
            d.notes = json.dumps(n, ensure_ascii=False)


def send_asked(draft_id: int) -> bool:
    """Má se úloha pořád poslat do fronty po změření? Uživatel to mezitím mohl zrušit nebo ji otevřít v editoru."""
    db = SessionLocal()
    try:
        d = db.query(models.PrepItem).filter(models.PrepItem.id == int(draft_id), models.PrepItem.status == "draft").first()
        return d is not None and isinstance(_notes(d).get("send"), dict)
    finally:
        db.close()


def draft_queue(draft_id: int, force: bool = False, log: bool = True) -> dict:
    """Do fronty stejnou cestou jako import z GUI. Varování (stejný název…) projdou jen s force (druhé kliknutí).
    log=False: řádek do logu napíše volající (hromadné Do fronty – jeden souhrnný řádek, 2.16.0-dev.14 P32)."""
    with _queue_lock:
        d, row, _data = _read_draft(draft_id)
        if d is None or row is None:
            return {"ok": False, "error": "not_found"}
        if d.status != "draft":
            return {"ok": False, "error": "queued", "job_id": d.job_id}
        item = json.loads(d.payload or "{}")
        ch = checks(item, d.preset_key or "", source_abs=prep.resolve_rel(row.rel_path))
        if any(c["level"] == "error" for c in ch) or (not force and any(c["level"] == "warn" for c in ch)):
            return {"ok": False, "error": "checks", "checks": ch}
        item["TaskId"] = str(uuid.uuid4())
        if _notes(d).get("variant") in ("extra", "episode"):
            item.setdefault("HBCluster", {})["part"] = _notes(d)["variant"]
        vk = _source_vkbps(row)
        if vk:                               # P14: datový tok obrazu ze zdroje → Fronta ho ukáže hned (ne „Neměřeno“)
            item.setdefault("HBCluster", {})["src_vkbps"] = vk
        sz = int((_struct_title(_data, int(d.title or 1)) or {}).get("size") or 0)
        if sz > 0:                           # 2.17.0-dev.16: velikost titulu disku → velikost a datový tok ve Frontě hned
            item.setdefault("HBCluster", {})["src_title"] = {"num": int(d.title or 1), "bytes": sz}
        h = hashlib.md5(json.dumps(item, sort_keys=True).encode("utf-8")).hexdigest()
        added, _skipped = mc.import_queue_payloads_to_db([item], log=False)
        with _tx() as db:
            job = db.query(models.Job.id).filter(models.Job.job_hash == h).order_by(models.Job.id.desc()).first()
            jid = int(job[0]) if job else None
            d2 = db.query(models.PrepItem).filter(models.PrepItem.id == d.id).first()
            if jid is not None and d2 is not None:
                d2.status, d2.job_id, d2.updated_at = "queued", jid, _now()
                d2.payload = json.dumps(item, ensure_ascii=False)
    if jid is None:
        return {"ok": False, "error": "import_failed"}
    prep.invalidate_job_index()
    prep.ENGINE.bump()
    if log:
        mc.append_manager_log(mc.T("prep_log_queued", row.name, jid))
    return {"ok": True, "added": added, "job_id": jid, "name": _out_name_of(item)[0] or row.name}


def _source_vkbps(row) -> int:
    """Datový tok obrazu zdroje v kb/s pro úlohu (2.16.0-dev.15, P14): u souboru z ffprobe (u MKV statistika BPS
    obrazové stopy), jinak celkový datový tok souboru; disky si Manager odhadne sám z velikosti playlistu (0)."""
    if getattr(row, "kind", "") != "file":
        return 0
    info = _row_info(row)
    bps = int(info.get("vbitrate") or info.get("bitrate") or 0)
    return int(round(bps / 1000.0)) if bps >= 50000 else 0


def draft_delete(draft_id: int) -> dict:
    """Odebrat rozpracovanou úlohu (2.16.0-dev.15, R7):
    - titul disku (další verze filmu, bonus, díl seriálu) → titul se odškrtne trvale, úloha se znovu nezaloží
      (dřív ji předvyplnění hned vrátilo – P6);
    - verze 1080p → zmizí;
    - hlavní úloha zdroje → za chvíli nová s výchozími hodnotami (= Vrátit výchozí, jako dosud)."""
    sid, variant, key, other = None, "", "", False
    with _tx() as db:
        d = db.query(models.PrepItem).filter(models.PrepItem.id == int(draft_id)).first()
        if d is not None and d.status == "draft":
            nt = _notes(d)
            sid, variant, key = d.source_id, (nt.get("variant") or "main"), str(nt.get("key") or "")
            if variant in ("cut", "extra", "episode") and key:
                # 2.16.0-dev.31 (VZ-02): další úloha téhož titulu (Převést znovu, varianta z editoru) – titul má i jinou
                # rozpracovanou, odeslanou nebo převedenou úlohu, odebere se jen tahle (dřív se titul odškrtl a díl
                # zmizel z počtu dílů, i když se převádí)
                sib = [x for x in db.query(models.PrepItem).filter(models.PrepItem.source_id == d.source_id, models.PrepItem.id != d.id).all()
                       if _notes(x).get("key") == key and (_notes(x).get("variant") or "main") != "1080p"]
                ids = [int(x.job_id) for x in sib if x.status == "queued" and x.job_id]
                trials = prep.trial_ids(db)
                alive = {int(i) for i, st in db.query(models.Job.id, models.Job.status).filter(models.Job.id.in_(ids)).all()
                         if st not in ("CANCELLED", "DELETED") and int(i) not in trials} if ids else set()
                other = any(x.status == "draft" or (x.status == "queued" and x.job_id and int(x.job_id) in alive) for x in sib)
            if variant not in ("cut", "extra", "episode") or not key or other:
                db.delete(d)
    if other:
        prep.ENGINE.bump()
        return {"ok": True, "removed": "draft"}
    if sid is not None and variant in ("cut", "extra", "episode"):
        if key:
            r = titles_set(sid, key, on=False, confirm=True)
            if not r.get("ok"):
                return r
        else:
            mark_dirty([sid])
    prep.ENGINE.bump()
    trigger_autofill()
    return {"ok": True, "removed": "title" if variant in ("cut", "extra", "episode") and key else "draft"}


def drafts_remove(draft_ids) -> dict:
    """Koš v liště výběru nad jednotlivými úlohami (2.17.0-dev.13): odeberou se jen vybrané rozpracované úlohy, ostatní
    úlohy zdroje (i ve frontě a převedené) zůstanou. Odebraná se nesmí sama založit znovu:
    - titul disku (verze filmu, bonus, díl) → draft_delete (titul se odškrtne, když nemá jinou úlohu);
    - hlavní úloha, když má zdroj ještě jinou (další varianta, ve frontě, převedená) → zmizí, předvyplnění ji nezakládá;
    - hlavní úloha filmu, ze kterého zůstává jen verze 1080p → zmizí a zdroj si to pamatuje (titles_sel main_gone);
    - hlavní úloha disku bez další úlohy → titul se odškrtne v seznamu titulů;
    - soubor, kterému nezůstane žádná úloha → odebere se ze seznamu celý (jako Odebrat ze seznamu)."""
    ids = {int(i) for i in draft_ids or []}
    db = SessionLocal()
    try:
        by_src = {}
        for did, sid in db.query(models.PrepItem.id, models.PrepItem.source_id).filter(
                models.PrepItem.id.in_(list(ids)), models.PrepItem.status == "draft").order_by(models.PrepItem.id).all():
            by_src.setdefault(int(sid), []).append(int(did))
    finally:
        db.close()
    if not by_src:
        return {"ok": False, "error": "not_found"}
    idx = prep.job_source_index(force=True)
    n, gone, wake = 0, [], False
    for sid, dids in by_src.items():
        row = _row_by_id(sid)
        items = _source_items(sid)[0]
        mk = prep.job_marks_for(row.rel_path, idx, row.size_bytes) if row is not None else {}
        sent = bool(mk.get("queued") or mk.get("done"))     # stejná podmínka jako autofill_pass (chybná úloha se nepočítá)
        rest = [d for d in items if d.status == "draft" and d.id not in ids]
        if row is None or (row.kind == "file" and not rest and not sent):
            gone.append(sid)                      # souboru nezbyla žádná úloha (nebo zdroj už v seznamu není)
            n += len(dids)
            continue
        for d in [x for x in items if x.id in dids]:
            nt = _notes(d)
            variant, key = nt.get("variant") or "main", str(nt.get("key") or "")
            if variant in ("cut", "extra", "episode"):
                n += 1 if draft_delete(d.id).get("ok") else 0
                continue
            only1080 = variant == "main" and not sent and rest and not any((_notes(x).get("variant") or "main") == "main" for x in rest)
            keep1080 = only1080 and any(_notes(x).get("variant") == "1080p" and str(_notes(x).get("key") or "") == key for x in rest)
            if _drop_drafts([d], True):
                continue
            n += 1
            if keep1080:
                _sel_write(sid, lambda s: s.update({"main_gone": True}))
            elif variant == "main" and not sent and (only1080 or not rest) and key:
                r = titles_set(sid, key, on=False, confirm=True)
                wake = wake or not r.get("ok")
    if gone:
        prep.remove(gone)
    prep.ENGINE.bump()
    if wake:
        trigger_autofill()
    return {"ok": True, "count": n, "sources": len(gone)}


def draft_reset(draft_id: int) -> dict:
    """Vrátit výchozí (2.16.0-dev.15, R7): rozpracovaná úloha se zahodí a hned vznikne znovu z výchozího presetu
    a pravidel stop (titul disku zůstane zaškrtnutý)."""
    sid = None
    with _tx() as db:
        d = db.query(models.PrepItem).filter(models.PrepItem.id == int(draft_id)).first()
        if d is not None and d.status == "draft":
            sid = d.source_id
            db.delete(d)
    if sid is None:
        return {"ok": False, "error": "not_found"}
    mark_dirty([sid])                        # zaškrtnutý titul (verze, bonus, díl) dostane úlohu s výchozími hodnotami
    prep.ENGINE.bump()
    trigger_autofill()
    return {"ok": True}


def drafts_by_source() -> dict:
    """{id zdroje: {"draft": id hlavní rozpracované úlohy, "queued": úloh ve frontě}} – pro starší web a testy.
    Počet ve frontě se bere z úloh (Fronta), ne z odeslaných záznamů (dřív zůstával navždy, 2.16.0-dev.4)."""
    idx = prep.job_source_index()
    db = SessionLocal()
    try:
        rows = db.query(models.PrepSource.id, models.PrepSource.rel_path).all()
        drafts = prep._drafts_by_source(db)
    finally:
        db.close()
    out = {}
    for sid, rel in rows:
        q = int(prep.job_marks_for(rel, idx).get("queued") or 0)
        ds_ = drafts.get(int(sid)) or []
        if q or ds_:
            out[int(sid)] = {"draft": ds_[0]["id"] if ds_ else None, "queued": q, "drafts": [x["id"] for x in ds_]}
    return out


# ------------------------------------------------------------------------------ hromadné akce na pozadí (2.17.0-dev.4)
# Hromadná akce nad stovkami úloh (preset pro celý seriál) trvala minuty: web po 30 s vzdal a ukázal chybu, i když
# Manager práci dokončil. Teď běží ve vlákně „prep-task“ s průběhem (task_view – web se ptá každou sekundu, stav je
# i v seznamu Přípravy, takže ho uvidí i jiný prohlížeč a obnovená stránka). Jen jedna najednou.
_BATCH = threading.local()
_task = {"id": 0, "kind": "", "action": "", "value": None, "n": 0, "total": 0, "done": 0, "running": False,
         "started": 0.0, "ended": 0.0, "result": None}
_task_lock = threading.Lock()
_task_ident = [0]
TASK_KINDS = ("bulk", "multi", "series")


def in_batch() -> bool:
    """Probíhá hromadná akce v tomto vlákně: úpravy úloh nevracejí náhled pro editor (příkaz HandBrakeCLI v samostatném
    procesu – u stovek úloh většina času) a seznam Přípravy se obnoví jednou na konci."""
    return bool(getattr(_BATCH, "on", 0))


@contextmanager
def batch():
    _BATCH.on = getattr(_BATCH, "on", 0) + 1
    try:
        with prep.hold_bumps():
            yield
    finally:
        _BATCH.on -= 1


def _task_total(n: int):
    if threading.get_ident() == _task_ident[0]:
        with _task_lock:
            _task["total"] = max(0, int(n))


def _tick(n: int = 1):
    if threading.get_ident() == _task_ident[0]:
        with _task_lock:
            _task["done"] += n


def task_view() -> dict:
    """Stav poslední hromadné akce: probíhá (kolik z kolika), nebo výsledek té poslední."""
    with _task_lock:
        v = {k: _task[k] for k in ("id", "kind", "action", "value", "n", "total", "done", "running", "started", "ended")}
        v["done"] = min(v["done"], v["total"]) if v["total"] else v["done"]
        if not _task["running"]:
            v["result"] = _task["result"]
        return v


def task_start(kind: str, action: str, value, fn, n: int = 0) -> dict:
    """Spustí hromadnou akci na pozadí. fn() vrací výsledek jako synchronní volání (done, skipped…). n = kolik úloh
    uživatel vybral (než Manager spočítá přesný počet). Běží-li jiná, {"ok": False, "error": "busy", "task": …}."""
    with _task_lock:
        if _task["running"]:
            busy = True
        else:
            busy = False
            _task.update(id=_task["id"] + 1, kind=str(kind), action=str(action or ""), value=value, n=int(n or 0),
                         total=int(n or 0), done=0, running=True, started=time.time(), ended=0.0, result=None)
    if busy:
        return {"ok": False, "error": "busy", "task": task_view()}

    def run():
        _task_ident[0] = threading.get_ident()
        res = None
        try:
            with batch():
                res = fn()
        except Exception as e:                       # noqa: BLE001 – výsledek musí dostat i web
            mc.logger.warning(f"prep task {kind}/{action}: {e}")
            res = {"ok": False, "error": "failed"}
        finally:
            _task_ident[0] = 0
            with _task_lock:
                _task.update(running=False, ended=time.time(), result=res)
    threading.Thread(target=run, name="prep-task", daemon=True).start()
    return {"ok": True, "task": task_view()}


# ------------------------------------------------------------------------------ předvyplnění (B1)
def trigger_autofill():
    _autofill["event"].set()


def start_autofill():
    if _autofill["started"]:
        return
    _autofill["started"] = True
    _autofill["stop"] = False
    threading.Thread(target=_autofill_loop, name="prep-autofill", daemon=True).start()


def stop_autofill():
    _autofill["stop"] = True
    _autofill["event"].set()


def refresh_legacy_drafts() -> int:
    """Rozpracované úlohy z 2.16.0-dev.3 (v poznámkách jen výchozí preset) a úlohy se starším formátem souhrnu
    (2.16.0-dev.15, P12 – např. bez prokládání z dev.13): doplní přehled pro tabulku a důvody ke kontrole z uložené
    úlohy – úloha samotná se nemění (pravidla stop se na ni dodatečně nepoužijí)."""
    db = SessionLocal()
    try:
        rows = [(d.id, d.preset_key or "", d.payload, d.notes) for d in
                db.query(models.PrepItem).filter(models.PrepItem.status == "draft").all()]
        sent = [(d.id, d.payload, d.notes) for d in db.query(models.PrepItem).filter(
            models.PrepItem.status == "queued", models.PrepItem.notes.like('%"sum"%')).all()]
    finally:
        db.close()
    n = 0
    # odeslané úlohy (2.16.0-dev.17): jen stopy výsledku ve stromu zdroje (jádra DTS), důvody ani nic jiného se nemění
    for did, payload, notes in sent:
        try:
            nt = json.loads(notes) if notes else {}
            if not isinstance(nt, dict) or not isinstance(nt.get("sum"), dict) or int(nt.get("sf") or 0) >= DRAFT_SUM_FORMAT:
                continue
            nt["sum"]["tracks"] = _tracks_sum(json.loads(payload or "{}"))
            nt["sf"] = DRAFT_SUM_FORMAT
        except Exception as e:
            mc.logger.warning(f"prep: sent {did} notes: {e}")
            continue
        with _tx() as db2:
            d = db2.query(models.PrepItem).filter(models.PrepItem.id == did).first()
            if d is not None and d.status == "queued":
                d.notes = json.dumps(nt, ensure_ascii=False)
                n += 1
    for did, pk, payload, notes in rows:
        try:
            nt = json.loads(notes) if notes else {}
            if not isinstance(nt, dict):
                nt = {}
        except ValueError:
            nt = {}
        if "sum" in nt and int(nt.get("sf") or 0) >= DRAFT_SUM_FORMAT:
            continue
        try:
            item = json.loads(payload or "{}")
            meta = get_preset(pk)[1] if pk else None
            if "sum" in nt:                  # starší formát souhrnu (P12): přepočítat souhrn i důvody, zbytek ponechat
                new = draft_notes(item, pk, meta, nt.get("default"), bool(nt.get("rules_on")), nt.get("variant") or "main", nt)
            else:
                new = draft_notes(item, pk, meta, nt.get("default"), False, "main", nt)
        except Exception as e:
            mc.logger.warning(f"prep: draft {did} notes: {e}")
            continue
        with _tx() as db2:
            d = db2.query(models.PrepItem).filter(models.PrepItem.id == did).first()
            if d is not None and d.status == "draft":
                d.notes = json.dumps(new, ensure_ascii=False)
                n += 1
    if n:
        prep.ENGINE.bump()
    return n


def _autofill_loop():
    time.sleep(2.0)
    try:
        refresh_legacy_drafts()
    except Exception as e:
        mc.logger.warning(f"prep: legacy drafts: {e}")
    while not _autofill["stop"]:
        try:
            if getattr(mc.AppState, "prep_autofill", True):
                autofill_pass()
        except Exception as e:
            mc.logger.warning(f"prep autofill: {e}")
        _autofill["event"].wait(AUTOFILL_EVERY_S)
        _autofill["event"].clear()


def drop_drafts_of_done() -> int:
    """Po startu (2.19.0-dev.4): zdroj, o kterém se teprve teď ví, že je převedený (starší úloha bez uložené cesty, stejný soubor
    v jiné složce), má rozpracovanou úlohu založenou automaticky. Když na ni uživatel nesáhl, zmizí a zdroj je Převedeno."""
    idx, n = prep.job_source_index(force=True), 0
    with _draft_lock, _tx() as db:
        by = {}
        for d in db.query(models.PrepItem).filter(models.PrepItem.status == "draft").all():
            by.setdefault(d.source_id, []).append(d)
        have = {x for (x,) in db.query(models.PrepItem.source_id).filter(models.PrepItem.status == "queued")}
        for r in db.query(models.PrepSource).filter(models.PrepSource.id.in_(list(by))).all():
            mk = prep.job_marks_for(r.rel_path, idx, r.size_bytes)
            if r.id in have or not mk.get("done") or mk.get("queued"):
                continue
            if any((_notes(d).get("variant") or "main") not in ("main", "1080p") or
                   any(_notes(d).get(k) for k in ("manual", "reviewed", "again", "fork_of", "name_manual")) for d in by[r.id]):
                continue
            for d in by[r.id]:
                db.delete(d)
            n += 1
    if n:
        prep.ENGINE.bump()
    return n


def autofill_pass(limit: int = 40) -> int:
    """Načtené zdroje bez hlavní rozpracované úlohy, které nejsou ve frontě ani převedené → úloha z výchozího presetu
    a pravidel (Připraveno / Zkontrolovat). Při nastavení „vždy“ i verze 1080p u 4K. Vrátí počet nových úloh."""
    idx = prep.job_source_index()
    db = SessionLocal()
    try:
        rows = db.query(models.PrepSource).filter(models.PrepSource.status == "ready").order_by(models.PrepSource.id).all()
        drafts = prep._drafts_by_source(db)
        db.expunge_all()
    finally:
        db.close()
    with _dirty_lock:                          # změna Nastavení (krátké klipy, jazyky, šablona): všechny zdroje znovu
        if _dirty_all["v"]:
            _dirty_all["v"] = False
            _dirty.update(int(r.id) for r in rows)
    n = 0
    for row in rows:
        if n >= limit or _autofill["stop"]:
            break
        ds_ = drafts.get(row.id) or []
        mk = prep.job_marks_for(row.rel_path, idx, row.size_bytes)
        sel = sel_of(row)
        if row.id not in prep.PREFILL_ERRORS and not _main_off(sel) and not mk.get("queued") and not mk.get("done") \
                and not any((x["notes"].get("variant") or "main") == "main" for x in ds_):
            try:
                if _prefill_one(row):
                    n += 1
            except Exception as e:
                prep.PREFILL_ERRORS[row.id] = _safe_text(str(e) or type(e).__name__, 200)
                mc.logger.warning(f"prep prefill {row.id}: {e}")
        # tituly disku (2.16.0-dev.5): první rozbor, nebo když se výběr změnil / doběhl sken titulu
        if not sel.get("init") or _take_dirty(row.id):
            try:
                n += reconcile_titles(row)
            except Exception as e:
                mc.logger.warning(f"prep titles {row.id}: {e}")
    if n:
        prep.ENGINE.bump()
    return n


def _trials(source_id: int) -> list:
    """Hotové zkušební převody kousku filmu ze zdroje, nejnovější první (2.20.0-dev.17) → [rozpracovaná úloha, ze které vznikly]."""
    db = SessionLocal()
    try:
        ids = prep.trial_ids(db)
        rows = db.query(models.PrepItem).filter(models.PrepItem.source_id == int(source_id), models.PrepItem.status == "queued",
                                                models.PrepItem.job_id.isnot(None)).order_by(models.PrepItem.id.desc()).all() if ids else []
        db.expunge_all()
    finally:
        db.close()
    return [d for d in rows if int(d.job_id) in ids]


def _from_trial(trials: list, key: str, variant: str, item: dict, tinfo: dict):
    """Nová úloha titulu, ze kterého se na zkoušku převedl jen kousek: nastavení z té zkoušky, rozsah celý film. item = úloha s výchozím nastavením.
    Použije se jednou – po odebrání úlohy nebo Vrátit výchozí už platí výchozí hodnoty.
    → (položka fronty, klíč presetu, poznámky, id zkušební úlohy), None = zkouška nebyla, už se použila, nebo se zdroj od ní změnil."""
    sti = item.get("SourceTitleInfo") or {}
    look = lambda x: (round(_sti_duration(x)), len(x.get("AudioTracks") or []), len(x.get("Subtitles") or []))  # noqa: E731
    for d in trials:
        n = _notes(d)
        if (n.get("variant") or "main") != variant or (n.get("key") or "") != (key or ""):
            continue
        it = json.loads(d.payload or "{}")
        t = it.get("Task")
        if n.get("trial_used") or not isinstance(t, dict) or look(it.get("SourceTitleInfo") or {}) != look(sti):
            return None
        for k in ("PointToPointMode", "StartPoint", "EndPoint"):
            t[k] = item["Task"].get(k)
        if n.get("name_manual"):                 # ručně pojmenovaná ukázka: film dostane název podle šablony
            t["Destination"] = item["Task"].get("Destination")
        for k in ("src_vkbps", "src_title"):
            (it.get("HBCluster") or {}).pop(k, None)
        pk = d.preset_key or ""
        prev = dict({k: v for k, v in n.items() if k not in ("fork_of", "again", "send", "name_manual", "rv_hold")}, trial=int(d.job_id))
        return it, pk, draft_notes(it, pk, get_preset(pk)[1] if pk else None, n.get("default"), bool(n.get("rules_on")), variant, prev, tinfo=_tinfo_keep(tinfo)), d.id
    return None


def _trial_used(db, trial_id):
    d = db.query(models.PrepItem).filter(models.PrepItem.id == int(trial_id)).first() if trial_id else None
    if d is not None:
        d.notes = json.dumps(dict(_notes(d), trial_used=1), ensure_ascii=False)


def _prefill_one(row) -> bool:
    data = prep.cache_load(row.cache_key) or {}
    if not (data.get("hb") or {}).get("titles"):
        prep.PREFILL_ERRORS[row.id] = "not_ready"
        return False
    # 2.16.0-dev.5: bonusový disk hlavní film nemá; hlavní film odškrtnutý v seznamu titulů se nezakládá
    sel = sel_of(row)
    if sel.get("bonus_of"):
        return False
    t_no = _main_title(data)
    key = title_key_of(data, t_no)
    cls = classify_source(row, data)
    if series_on(sel, row, cls):                # seriál na disku: díly zakládá seznam titulů (2.16.0-dev.11)
        return False
    if key and key in cls["titles"] and not is_on(cls, sel, key):
        return False
    ent = (sel.get("t") or {}).get(key) or {}
    tinfo = {"key": key, "edition": str(ent.get("edition") or ""), "out_dir": main_out_dir(row)}
    item, pk, dflt, rules_on = _build_draft_item(row, data, t_no, "", tinfo=tinfo)
    meta = get_preset(pk)[1] if pk else None
    notes = draft_notes(item, pk, meta, dflt, rules_on, "main", tinfo=_tinfo_keep(tinfo))
    item, pk, notes, trial = _from_trial(_trials(row.id), key, "main", item, tinfo) or (item, pk, notes, 0)
    want_1080 = (getattr(mc.AppState, "prep_add_1080p", "never") == "always" and pk
                 and pr.is_4k_sti(item.get("SourceTitleInfo") or {})
                 and int((get_preset(pk)[0] or {}).get("PictureHeight") or 0) > 1080)
    with _draft_lock, _tx() as db:
        cur = db.query(models.PrepItem).filter(models.PrepItem.source_id == row.id, models.PrepItem.status == "draft").all()
        if any((_notes(x).get("variant") or "main") == "main" for x in cur):
            return False                      # mezitím ji založil editor
        _insert_draft(db, row, t_no, pk, item, notes)
        _trial_used(db, trial)
        has_1080 = any(_notes(x).get("variant") == "1080p" for x in cur)
    if want_1080 and not has_1080:
        add_1080p_version(row.id, key)
    return True


def add_1080p_version(source_id: int, base_key: str = None) -> dict:
    """Verze 1080p 4K filmu: odvozená rozpracovaná úloha se stejnými stopami, nejvýš 1920 × 1080 (HDR zůstává),
    preset 1080p téže řady (4K Analog → 1080p Analog …), název s příponou verze podle cílové knihovny.
    2.16.0-dev.5: ke každé převáděné verzi filmu (hlavní film i další střih – base_key = klíč titulu; None = všechny),
    bonusy verzi 1080p nedostávají."""
    db = SessionLocal()
    try:
        row = _source_row(db, source_id)
        cur = db.query(models.PrepItem).filter(models.PrepItem.source_id == int(source_id),
                                               models.PrepItem.status == "draft").order_by(models.PrepItem.id).all()
        db.expunge_all()
    finally:
        db.close()
    if row is None or row.status != "ready":
        return {"ok": False, "error": "not_found"}
    films = [x for x in cur if (_notes(x).get("variant") or "main") in ("main", "cut")]
    if base_key is not None:
        films = [x for x in films if (_notes(x).get("key") or "") == base_key]
    if not films:
        return {"ok": False, "error": "no_main"}
    have = {(_notes(x).get("key") or "") for x in cur if _notes(x).get("variant") == "1080p"}
    data = prep.cache_load(row.cache_key) or {}
    made, err = [], "exists"
    for base in films:
        bn = _notes(base)
        bkey = bn.get("key") or ""
        if bkey in have or (not bkey and "" in have):
            continue
        mitem = json.loads(base.payload or "{}")
        if not pr.is_4k_sti(mitem.get("SourceTitleInfo") or {}):
            err = "not_4k"
            continue
        tinfo = _tinfo_from(row, bn, mitem)
        try:
            item, pk, _, rules_on = _build_draft_item(row, data, int(base.title or 1), base.preset_key or "", variant="1080p",
                                                      base_task=mitem.get("Task") or {}, tinfo=tinfo, base_kind=_kind_of(bn))
        except ValueError as e:
            err = str(e)
            continue
        meta = get_preset(pk)[1] if pk else None
        with _draft_lock, _tx() as db:
            d2 = _insert_draft(db, row, int(base.title or 1), pk, item,
                               draft_notes(item, pk, meta, bn.get("default"), rules_on, "1080p", tinfo=_tinfo_keep(tinfo)))
            made.append(d2.id)
        have.add(bkey)
    if not made:
        return {"ok": False, "error": err}
    prep.ENGINE.bump()
    return {"ok": True, "id": made[0], "ids": made}


# ------------------------------------------------------------------------------ tituly disku jako MakeMKV (2.16.0-dev.5)
# Výběr titulů zdroje (prep_sources.titles_sel, JSON):
#   {"t": {klíč titulu: {"on", "kind", "name", "edition", "pa"}}, "init", "cuts_ok", "bonus_of", "sum": {...}}
# Zaškrtnutý titul = rozpracovaná úloha. Hlavní film zakládá předvyplnění jako dosud; další verze filmu a bonusy
# reconcile_titles – titul bez skenu HandBrake nejdřív zařadí ke skenu na pozadí (prep.ENGINE.request_titles).
# Odškrtnutí úlohu zahodí (ručně upravenou jen s potvrzením). Film s bonusy dostane složku (prep_rules.film_folder),
# bonusy podsložky podle cílové knihovny; čekající úlohy filmu ve frontě se přesměrují do složky taky.
TITLE_ROLES = ("main", "cut", "extra")
_cls_cache = {}
_cls_lock = threading.Lock()
_dirty = set()
_dirty_all = {"v": False}
_dirty_lock = threading.Lock()
# stejné jazyky jako web (app.js PREP_LANG_NAMES) – název jazykové verze filmu
LANG_NAMES_EN = {"ara": "Arabic", "bul": "Bulgarian", "cat": "Catalan", "ces": "Czech", "dan": "Danish",
                 "deu": "German", "ell": "Greek", "eng": "English", "est": "Estonian", "eus": "Basque",
                 "fas": "Persian", "fin": "Finnish", "fra": "French", "glg": "Galician", "heb": "Hebrew",
                 "hin": "Hindi", "hrv": "Croatian", "hun": "Hungarian", "ind": "Indonesian", "isl": "Icelandic",
                 "ita": "Italian", "jpn": "Japanese", "kor": "Korean", "lav": "Latvian", "lit": "Lithuanian",
                 "msa": "Malay", "nld": "Dutch", "nor": "Norwegian", "pol": "Polish", "por": "Portuguese",
                 "ron": "Romanian", "rus": "Russian", "slk": "Slovak", "slv": "Slovenian", "spa": "Spanish",
                 "srp": "Serbian", "swe": "Swedish", "tam": "Tamil", "tel": "Telugu", "tha": "Thai", "tur": "Turkish",
                 "ukr": "Ukrainian", "vie": "Vietnamese", "zho": "Chinese"}


def mark_dirty(sids):
    with _dirty_lock:
        for i in sids or []:
            _dirty.add(int(i))
    trigger_autofill()


def mark_all_dirty():
    """Nastavení, na kterém závisí rozbor titulů (krátké klipy, jazyky, šablona názvů): všechny zdroje znovu.
    Bez dotazu do databáze – volá se i uvnitř zápisu Nastavení (vlastní transakce by čekala na zámek téhož vlákna);
    zdroje označí vlákno předvyplnění."""
    with _cls_lock:
        _cls_cache.clear()
    with _dirty_lock:
        _dirty_all["v"] = True
    trigger_autofill()


def _take_dirty(sid) -> bool:
    with _dirty_lock:
        if int(sid) in _dirty:
            _dirty.discard(int(sid))
            return True
        return False


def _short_s() -> int:
    return int(getattr(mc.AppState, "prep_short_s", 120) or 120)


def _sel_parse(raw) -> dict:
    try:
        d = json.loads(raw) if raw else {}
    except (ValueError, TypeError):
        d = {}
    if not isinstance(d, dict):
        d = {}
    if not isinstance(d.get("t"), dict):
        d["t"] = {}
    return d


def sel_of(row) -> dict:
    """Výběr titulů zdroje (řádek prep_sources)."""
    return _sel_parse(getattr(row, "titles_sel", "") or "")


def _sel_write(sid, fn) -> dict:
    """Upraví výběr titulů v transakci nad posledním uloženým stavem: fn(sel). Vrátí nový výběr (None = zdroj není)."""
    with _tx() as db:
        r = db.query(models.PrepSource).filter(models.PrepSource.id == int(sid)).first()
        if r is None:
            return None
        sel = sel_of(r)
        fn(sel)
        r.titles_sel = json.dumps(sel, ensure_ascii=False)
        return sel


def _sel_move(sid, old_key: str, new_key: str):
    """Editor přepnul titul úlohy: zaškrtnutí se přesune na nový titul."""
    def fn(sel):
        t = sel.setdefault("t", {})
        t.setdefault(old_key, {})["on"] = False
        t.setdefault(new_key, {})["on"] = True
    _sel_write(sid, fn)
    mark_dirty([sid])


def source_titles(data: dict) -> list:
    """Tituly zdroje pro seznam: Blu-ray ze struktury (s úseky), jinak (DVD, soubor) ze skenu HandBrake."""
    st = (data or {}).get("structure") or {}
    hbres = (data or {}).get("hb") or {}
    if st.get("disc") == "bd" and st.get("titles"):
        return st["titles"]
    out = []
    for k, t in sorted((hbres.get("titles") or {}).items(), key=lambda kv: int(kv[0])):
        sm = prep.hb_title_summary(t)
        out.append({"hb": int(k), "mpls": "", "duration": sm["duration"], "chapters": sm["chapters"],
                    "audio": [{"lang": a["lang"], "codec": a["codec"], "ch": a.get("ch", "")} for a in sm["audio"]],
                    "subs": [{"lang": x["lang"], "codec": x["codec"]} for x in sm["subs"]],
                    "video": {"codec": sm["codec"], "height": sm["height"], "hdr": sm["hdr"], "hdr_label": sm.get("hdr_label", ""),
                              "format": ("%di" if sm.get("interlaced") else "%dp") % int(sm["height"] or 0)}})
    return out


def title_key_of(data: dict, hb) -> str:
    t = _struct_title(data, int(hb or 0)) if hb else None
    return dt.title_key(t) if t is not None else ("t%d" % int(hb or 0))


def classify_source(row, data: dict) -> dict:
    """Rozbor titulů zdroje (disc_titles) – v paměti podle mezipaměti zdroje, jazyků pravidel a hranice krátkých klipů."""
    st = (data or {}).get("structure") or {}
    hbres = (data or {}).get("hb") or {}
    langs = prep.rules_langs()
    short = _short_s()
    titles = source_titles(data)
    main_hb = hbres.get("main")
    ck = (row.cache_key or "", short, tuple(langs), main_hb, st.get("numbering"), len(hbres.get("titles") or {}),
          len(titles))
    with _cls_lock:
        c = _cls_cache.get(row.id)
        if c is not None and c[0] == ck:
            return c[1]
    if st.get("disc") == "bd":
        mk = next((dt.title_key(t) for t in titles if main_hb is not None and t.get("hb") is not None
                   and int(t["hb"]) == int(main_hb)), "")
        res = dt.classify(titles, mk, langs, short)
    else:
        res = dt.classify_scanned(titles, int(main_hb or 1), langs, short)
    res["by_key"] = {dt.title_key(t): t for t in titles}
    with _cls_lock:
        if len(_cls_cache) > 3000:
            _cls_cache.clear()
        _cls_cache[row.id] = (ck, res)
    return res


def _is_playall(e: dict) -> bool:
    """Přehrát vše: titul složený z jiných titulů (i hlavní titul bonusového disku, který je Přehrát vše)."""
    return (e or {}).get("label") in ("playall", "main") and bool((e or {}).get("of"))


def title_role(cls: dict, key: str, sel: dict) -> str:
    """Úloha titulu: main = hlavní film, cut = další verze filmu (jiný střih, jazyková verze), extra = bonus.
    Na bonusovém disku je bonus všechno."""
    if sel.get("bonus_of"):
        return "extra"
    if series_on(sel):                         # seriál na disku (2.16.0-dev.11): díly a bonusy
        return "episode" if key in series_episodes(cls) else "extra"
    if key == cls.get("main"):
        return "main"
    lab = ((cls.get("titles") or {}).get(key) or {}).get("label")
    return "cut" if lab in ("cut", "lang") else "extra"


def is_on(cls: dict, sel: dict, key: str) -> bool:
    e = (sel.get("t") or {}).get(key) or {}
    if "on" in e:
        return bool(e["on"])
    if series_on(sel):
        return key in series_episodes(cls)
    return key == cls.get("main") and not sel.get("bonus_of")


def default_kind(cls: dict, key: str) -> str:
    lab = ((cls.get("titles") or {}).get(key) or {}).get("label")
    return "trailers" if lab == "trailer" else "other"


def default_edition(cls: dict, sel: dict, key: str) -> str:
    """Návrh edice další verze filmu – jen když se převádí víc verzí (jinak název bez edice). Jde přepsat."""
    ons = [k for k in cls.get("titles") or {} if is_on(cls, sel, k) and title_role(cls, k, sel) in ("main", "cut")]
    if key not in ons:
        ons.append(key)
    if len(ons) < 2 or key == cls.get("main"):
        return ""
    e = (cls.get("titles") or {}).get(key) or {}
    if e.get("label") == "lang":
        by = cls.get("by_key") or {}
        mine = [str(a.get("lang") or "") for a in (by.get(key) or {}).get("audio") or []]
        main_l = {str(a.get("lang") or "") for a in (by.get(cls.get("main")) or {}).get("audio") or []}
        for lc in prep.rules_langs() or mine:             # bez vybraných jazyků první jazyk, který hlavní film nemá
            if lc in mine and lc not in main_l and lc in LANG_NAMES_EN:
                return LANG_NAMES_EN[lc] + " Version"
        return "Language Version"
    return "Extended Cut" if float((e.get("diff") or {}).get("delta") or 0) > 0 else "Theatrical Cut"


def _row_by_id(sid):
    if not sid:
        return None
    db = SessionLocal()
    try:
        r = db.query(models.PrepSource).filter(models.PrepSource.id == int(sid)).first()
        if r is not None:
            db.expunge(r)
        return r
    finally:
        db.close()


def film_row_of(row):
    """Bonusový disk → zdroj filmu, ke kterému patří (název, rok a složka filmu); jinak None (i když film už ze seznamu
    někdo odebral – bonusy pak dostanou složku podle bonusového disku, v detailu je upozornění)."""
    fid = sel_of(row).get("bonus_of")
    return _row_by_id(fid) if fid else None


def _main_off(sel: dict) -> bool:
    """Hlavní film se nezakládá: bonusový disk, seriál na disku (2.16.0-dev.11), nebo hlavní film odškrtnutý v seznamu
    titulů (bez čtení mezipaměti)."""
    if sel.get("bonus_of") or (sel.get("series") or {}).get("on") or sel.get("main_gone"):
        return True                                # main_gone: z filmu zůstala jen verze 1080p (drafts_remove, 2.17.0-dev.13)
    mk = ((sel.get("sum") or {}).get("main")) or ""
    return bool(mk) and ((sel.get("t") or {}).get(mk) or {}).get("on") is False


def _on_titles_scanned(sid):
    mark_dirty([sid])


def film_sid_of(row) -> int:
    return int(sel_of(row).get("bonus_of") or row.id)


def _tinfo_from(row, notes: dict, item: dict) -> dict:
    ti = {k: notes.get(k) for k in ("key", "edition", "extra", "episode") if notes.get(k)}
    if ti.get("episode"):
        ti["out_name"] = episode_stem(ti["episode"])
    od = str(((item or {}).get("HBCluster") or {}).get("out_dir") or "")
    if od:
        ti["out_dir"] = od
    fr = film_row_of(row)
    if fr is not None:
        ti["film_row"] = fr
    return ti


def _tinfo_keep(ti: dict) -> dict:
    return {k: ti[k] for k in ("key", "edition", "extra", "episode") if (ti or {}).get(k)}


def film_folder_name(film_row) -> str:
    """Složka filmu podle šablony názvu složky z Nastavení (2.16.0-dev.6, výchozí „Název (Rok)“ – zvlášť od šablony
    názvu souboru); díl seriálu a film bez rozpoznaného názvu podle zdroje."""
    film = prep.film_of(film_row.rel_path, film_row.name, film_row.kind)
    if film.get("ep_label"):
        return pr.safe_part(pr.clean_file_stem(_source_stem(film_row))) or "Film"
    fields = {"title": str(film.get("title") or ""), "year": film.get("year") or ""}
    return pr.folder_name(getattr(mc.AppState, "prep_folder_tpl", pr.DEFAULT_FOLDER_TPL), fields,
                          _source_stem(film_row)) or "Film"


def wants_film_folder(film_row, film_sid) -> bool:
    """Dostane film vlastní složku? Film s bonusy vždy (knihovny hledají bonusy ve složce filmu); s volbou
    Nastavení → Nové úlohy „Složka filmu: každý film“ i film bez bonusů (2.16.0-dev.6, bod 8.36). Díly seriálu ne."""
    if has_bonuses(film_sid):
        return True
    if str(getattr(mc.AppState, "prep_film_folder", "bonus")) != "always" or film_row is None:
        return False
    try:
        return not prep.film_of(film_row.rel_path, film_row.name, film_row.kind).get("ep_label")
    except Exception:
        return False


def _bonus_disc_ids(film_sid: int) -> list:
    db = SessionLocal()
    try:
        rows = db.query(models.PrepSource.id, models.PrepSource.titles_sel).all()
    finally:
        db.close()
    return [int(i) for i, raw in rows if raw and int(_sel_parse(raw).get("bonus_of") or 0) == int(film_sid)]


def has_bonuses(film_sid: int) -> bool:
    """Film má bonusy: zaškrtnutý bonus u něj nebo na jeho bonusovém disku, nebo bonus už odeslaný do fronty (ne zrušený)."""
    sids = {int(film_sid)} | set(_bonus_disc_ids(film_sid))
    db = SessionLocal()
    try:
        for i, raw in db.query(models.PrepSource.id, models.PrepSource.titles_sel).filter(models.PrepSource.id.in_(list(sids))).all():
            if int(((_sel_parse(raw).get("sum")) or {}).get("extras_on") or 0) > 0:
                return True
        sent = [(jid, nt) for jid, nt in db.query(models.PrepItem.job_id, models.PrepItem.notes).filter(
            models.PrepItem.source_id.in_(list(sids)), models.PrepItem.status == "queued").all() if jid]
        ids = [jid for jid, nt in sent if '"variant": "extra"' in (nt or "")]
        if ids:
            alive = db.query(models.Job.id).filter(models.Job.id.in_(ids), models.Job.status.notin_(("CANCELLED", "DELETED"))).first()
            return alive is not None
    finally:
        db.close()
    return False


def _extra_dir(film_row, kind: str) -> str:
    return pr.join_rel(film_folder_name(film_row), pr.extras_folder(_naming_now()["profile"], kind))


def _set_out_dir(item: dict, od: str) -> bool:
    """Složka výstupu v úloze (HBCluster.out_dir + Task.Destination). True = změna."""
    hbo = item.setdefault("HBCluster", {})
    if str(hbo.get("out_dir") or "") == od:
        return False
    if od:
        hbo["out_dir"] = od
    else:
        hbo.pop("out_dir", None)
    t = item.get("Task") or {}
    fname = os.path.basename(str(t.get("Destination") or "").replace("\\", "/")) or "output.mkv"
    t["Destination"] = _dest_path(od, fname)
    return True


def _sync_out_dirs(film_sid: int, queued: bool = True) -> int:
    """Složky výstupu filmu a jeho bonusů podle toho, jestli film bonusy má (nebo Nastavení chce složku pro každý
    film): rozpracované úlohy filmu, bonusů a jeho bonusových disků; čekající úlohy filmu ve frontě (Čeká / Pozastaveno,
    ne otevřené v editoru) se přesměrují taky (podmíněný zápis – úlohu, kterou si mezitím vzal worker, nechá být).
    queued=False (změna Nastavení, 2.16.0-dev.6) = jen rozpracované úlohy. Vrátí počet změněných úloh."""
    film = _row_by_id(film_sid)
    if film is None:
        return 0
    if series_on(sel_of(film)):
        return _series_resync(film)
    if file_episode(film) is not None and not _bonus_disc_ids(film_sid):
        return _file_episode_resync(film)
    want = wants_film_folder(film, film_sid)
    folder = film_folder_name(film) if want else ""
    sids = [int(film_sid)] + _bonus_disc_ids(film_sid)
    n = 0
    db = SessionLocal()
    try:
        items = db.query(models.PrepItem).filter(models.PrepItem.source_id.in_(sids)).all()
        db.expunge_all()
    finally:
        db.close()
    for d in items:
        nt = _notes(d)
        v = nt.get("variant") or "main"
        if v == "extra":
            od = _extra_dir(film, ((nt.get("extra") or {}).get("kind")) or "other")
        elif int(d.source_id) == int(film_sid):
            od = folder
        else:
            continue
        if d.status == "draft":
            with _tx() as db2:
                d2 = db2.query(models.PrepItem).filter(models.PrepItem.id == d.id).first()
                if d2 is None or d2.status != "draft":
                    continue
                item = json.loads(d2.payload or "{}")
                if _set_out_dir(item, od):
                    d2.payload = json.dumps(item, ensure_ascii=False)
                    nn = _notes(d2)
                    sm = nn.setdefault("sum", {})
                    if od:
                        sm["dir"] = od
                    else:
                        sm.pop("dir", None)
                    d2.notes = json.dumps(nn, ensure_ascii=False)
                    n += 1
        elif queued and d.status == "queued" and d.job_id and not is_locked(d.job_id):
            with _tx() as db2:
                j = db2.query(models.Job).filter(models.Job.id == int(d.job_id)).first()
                if j is None or j.status not in EDITABLE_JOB_STATUSES:     # mezitím ji worker vzal → nechat být
                    continue
                pl = copy.deepcopy(dict(j.hb_json_payload or {}))
                if not isinstance(pl, dict) or not isinstance(pl.get("Task"), dict):
                    continue
                if _set_out_dir(pl, od):
                    j.hb_json_payload = pl
                    j.dest_path = pl["Task"]["Destination"]
                    n += 1
    if n:
        prep.invalidate_job_index()
        prep.ENGINE.bump()
    return n


def _file_episode_resync(row) -> int:
    """Díl seriálu ze souboru (R6): složka a název rozpracovaných úloh podle šablony dílu a „Názvy podle šablony“
    (úloha s ručně přejmenovaným výstupem si název nechá). Úlohy ve frontě zůstanou. → počet změn."""
    ep = file_episode(row)
    if ep is None:
        return 0
    n = 0
    for d in (_source_drafts([row.id]).get(row.id) or []):
        nt = _notes(d)
        v = nt.get("variant") or "main"
        if v not in ("main", "1080p"):
            continue
        # preset přečíst před zápisovou transakcí: uvnitř _tx() čeká každé další sezení databáze (i čtení) na zámek
        # téhož vlákna – 30 s a „database is locked“ pro celý Manager (nalezeno testem t55)
        pk = d.preset_key or ""
        preset = (get_preset(pk)[0] if pk else get_preset(DISPLAY_PRESET)[0]) or {}
        with _tx() as db:
            d2 = db.query(models.PrepItem).filter(models.PrepItem.id == d.id).first()
            if d2 is None or d2.status != "draft" or (d2.preset_key or "") != pk:
                continue                       # mezitím jiný preset → příští přepočet (preset čtený výše by neseděl)
            item = json.loads(d2.payload or "{}")
            t = item.get("Task") or {}
            ext = os.path.splitext(str(t.get("Destination") or ""))[1] or ".mkv"
            od = episode_dir(ep) if naming_on() else ""
            n2 = _notes(d2)
            if n2.get("name_manual"):
                stem = _out_name_of(item)[0]
            else:
                stem = _out_stem(row, item.get("SourceTitleInfo") or {}, t, preset, pk, v)
            ch = _set_out_dir(item, od)
            dest = _dest_path(od, safe_out_name(stem) + ext)
            if dest != t.get("Destination") or ch:
                t["Destination"] = dest
                sm = n2.setdefault("sum", {})
                sm["out"] = _out_name_of(item)[0] + _out_name_of(item)[1]
                if od:
                    sm["dir"] = od
                else:
                    sm.pop("dir", None)
                d2.payload, d2.out_name, d2.updated_at = json.dumps(item, ensure_ascii=False), _out_name_of(item)[0], _now()
                d2.notes = json.dumps(n2, ensure_ascii=False)
                n += 1
    if n:
        prep.ENGINE.bump()
    return n


def resync_film_folders() -> int:
    """Změna Nastavení „Složka filmu“ nebo šablony názvu složky (2.16.0-dev.6): složky se přepočítají jen
    u rozpracovaných úloh – úlohy ve frontě a soubory v Outputs zůstanou, jak jsou. Vrátí počet změněných úloh."""
    db = SessionLocal()
    try:
        sids = {int(x[0]) for x in db.query(models.PrepItem.source_id).filter(models.PrepItem.status == "draft").all()}
        rows = db.query(models.PrepSource.id, models.PrepSource.titles_sel).filter(models.PrepSource.id.in_(list(sids))).all() if sids else []
    finally:
        db.close()
    films = set()
    for i, raw in rows:
        films.add(int(_sel_parse(raw).get("bonus_of") or i))
    n = 0
    for fs in sorted(films):
        try:
            n += _sync_out_dirs(fs, queued=False)
        except Exception as e:
            mc.logger.warning(f"prep: film folder resync {fs}: {e}")
    return n


def _sel_init(cls: dict, sel: dict, existing: set, bonus: bool, series: bool = False):
    """První výběr titulů: hlavní film (bez záznamu = zaškrtnutý), úlohy z dřívějška (i „Úloha z titulu“ z dev.4)
    zaškrtnuté; bonusy podle Nastavení (výchozí nezaškrtnuté) a na bonusovém disku všechny kromě trailerů, krátkých
    klipů, duplicit a částí filmu – u Přehrát vše výchozí celek (scény nezaškrtnuté)."""
    t = sel.setdefault("t", {})
    if series and not bonus and "series" not in sel:
        sel["series"] = {"on": True, "auto": True}    # seriál na disku rozpoznaný sám (2.16.0-dev.11) – jde vrátit
    for k in existing:
        if k:
            t.setdefault(k, {})["on"] = True
    auto = bonus or str(getattr(mc.AppState, "prep_bonus_check", "off")) == "all"
    if auto:
        comps = set()
        for e in cls["titles"].values():
            if _is_playall(e):
                comps.update(int(x) for x in e.get("of") or [])
        for k, e in cls["titles"].items():
            if e.get("hidden"):
                continue
            ok = e.get("label") in (("main", "extra", "playall") if bonus else ("extra", "playall"))
            hb = int(((cls.get("by_key") or {}).get(k) or {}).get("hb") or 0)
            if ok and hb not in comps:
                t.setdefault(k, {}).setdefault("on", True)
    sel["init"] = True


def _unique_extra_name(film_sid: int, out_dir: str, name: str, exclude_id=None) -> str:
    """Bonusy ve stejné podsložce nesmí mít stejný název – druhý dostane „ (2)“ atd."""
    sids = [int(film_sid)] + _bonus_disc_ids(film_sid)
    db = SessionLocal()
    try:
        used = set()
        for did, payload, nt in db.query(models.PrepItem.id, models.PrepItem.payload, models.PrepItem.notes).filter(
                models.PrepItem.source_id.in_(sids)).all():
            if exclude_id is not None and did == exclude_id or '"variant": "extra"' not in (nt or ""):
                continue
            try:
                it = json.loads(payload or "{}")
            except ValueError:
                continue
            if str((it.get("HBCluster") or {}).get("out_dir") or "") == out_dir:
                used.add(_out_name_of(it)[0].lower())
    finally:
        db.close()
    base, cand, i = name, name, 2
    while cand.lower() in used:
        cand = f"{base} ({i})"
        i += 1
    return cand


def _film_preset_key(film_sid: int) -> str:
    db = SessionLocal()
    try:
        for d in db.query(models.PrepItem).filter(models.PrepItem.source_id == int(film_sid)).order_by(models.PrepItem.id).all():
            if (_notes(d).get("variant") or "main") in ("main", "episode") and d.preset_key:
                return d.preset_key
    finally:
        db.close()
    return ""


def _title_tinfo(row, cls: dict, sel: dict, key: str, role: str, hb) -> dict:
    """Titul disku pro sestavení úlohy: bonus (druh, název, podsložka, preset filmu) nebo verze filmu (edice, složka)."""
    ent = (sel.get("t") or {}).get(key) or {}
    film = film_row_of(row)
    fsid = int(film.id) if film is not None else int(row.id)
    tinfo = {"key": key}
    if film is not None:
        tinfo["film_row"] = film
    if role == "episode":
        cfg = series_cfg(row, sel)
        nums = series_numbers(cfg, series_episodes(cls))
        ep = {"s": int(cfg["season"]), "e": int(nums.get(key) or cfg["first"]), "show": cfg["show"], "year": cfg.get("year")}
        tinfo["episode"] = ep
        tinfo["out_dir"], tinfo["out_name"] = episode_target(row, ep)
    elif role == "extra":
        kind = ent.get("kind") if ent.get("kind") in pr.EXTRA_KIND_KEYS else default_kind(cls, key)
        cfg = series_cfg(row, sel) if series_on(sel) else None
        od = series_extra_dir(cfg, kind) if cfg else _extra_dir(film or row, kind)
        name = pr.safe_part(ent.get("name") or default_extra_name(hb)) or default_extra_name(hb)
        tinfo["extra"] = {"kind": kind, "name": _unique_extra_name(fsid, od, name)}
        if cfg and series_specials():
            tinfo["extra"]["stem"] = special_stem(cfg, special_no(cls, key), tinfo["extra"]["name"])
        tinfo["out_dir"] = od
        tinfo["film_pk"] = _film_preset_key(fsid)
    else:
        tinfo["edition"] = str(ent["edition"] if "edition" in ent else default_edition(cls, sel, key))
        if film is None and file_episode(row) is not None:
            tinfo["out_dir"] = main_out_dir(row)          # díl seriálu ze souboru (R6)
        else:
            tinfo["out_dir"] = film_folder_name(film or row) if wants_film_folder(film or row, fsid) else ""
    return tinfo


def _create_title_draft(row, data: dict, cls: dict, sel: dict, key: str, role: str, again: bool = False) -> bool:
    """Nová rozpracovaná úloha zaškrtnutého titulu disku. again (2.16.0-dev.17, Převést znovu): i když už titul
    odeslaný nebo převedený je (jen ne, když má rozpracovanou úlohu)."""
    t = (cls.get("by_key") or {}).get(key) or {}
    hb = int(t.get("hb") or 0)
    if not hb:
        return False
    tinfo = _title_tinfo(row, cls, sel, key, role, hb)
    item, pk, dflt, rules_on = _build_draft_item(row, data, hb, "", variant=role, tinfo=tinfo)
    meta = get_preset(pk)[1] if pk else None
    notes, old, used = draft_notes(item, pk, meta, dflt, rules_on, role, tinfo=_tinfo_keep(tinfo)), _trials(row.id), 0
    if not again:
        item, pk, notes, used = _from_trial(old, key, role, item, tinfo) or (item, pk, notes, 0)
    trial = {d.job_id for d in old}
    with _draft_lock, _tx() as db:
        cur = db.query(models.PrepItem).filter(models.PrepItem.source_id == row.id).all()
        for x in cur:
            if x.status in ("draft", "queued") and _notes(x).get("key") == key and (_notes(x).get("variant") or "main") != "1080p":
                if x.status == "draft" or (x.job_id and x.job_id not in trial and not again):
                    return False
        _insert_draft(db, row, hb, pk, item, notes)
        _trial_used(db, used)
    if role == "cut" and getattr(mc.AppState, "prep_add_1080p", "never") == "always" and pk \
            and pr.is_4k_sti(item.get("SourceTitleInfo") or {}) and int((get_preset(pk)[0] or {}).get("PictureHeight") or 0) > 1080:
        add_1080p_version(row.id, key)
    return True


def _source_items(sid: int) -> tuple:
    """(rozpracované a odeslané úlohy zdroje, živé úlohy ve frontě / dokončené {id úlohy: stav}). Hotový zkušební převod kousku filmu se mezi
    živé nepočítá – titul je pořád k převedení (2.20.0-dev.17)."""
    db = SessionLocal()
    try:
        items = db.query(models.PrepItem).filter(models.PrepItem.source_id == int(sid)).order_by(models.PrepItem.id).all()
        db.expunge_all()
        ids = [d.job_id for d in items if d.status == "queued" and d.job_id]
        trials = prep.trial_ids(db)
        alive = {int(i): st for i, st in db.query(models.Job.id, models.Job.status).filter(models.Job.id.in_(ids)).all()
                 if st not in ("CANCELLED", "DELETED") and int(i) not in trials} if ids else {}
    finally:
        db.close()
    return items, alive


def _item_key(d, hb_to_key: dict) -> str:
    return _notes(d).get("key") or hb_to_key.get(int(d.title or 0), "t%d" % int(d.title or 0))


def reconcile_titles(row, data: dict = None) -> int:
    """Výběr titulů → úlohy: první výběr, souhrn pro tabulku (verze filmu, díly, skryté), úlohy pro zaškrtnuté další
    verze filmu a bonusy (bez skenu titulu nejdřív sken na pozadí), složky výstupu. Vrátí počet nových úloh."""
    if row.status != "ready":
        return 0
    data = data if data is not None else (prep.cache_load(row.cache_key) or {})
    hbres = data.get("hb") or {}
    if not hbres.get("titles"):
        return 0
    cls = classify_source(row, data)
    sel = sel_of(row)
    by_key = cls.get("by_key") or {}
    hb_to_key = {int(t["hb"]): k for k, t in by_key.items() if t.get("hb") is not None}
    items, alive = _source_items(row.id)
    film_items = [d for d in items if (_notes(d).get("variant") or "main") != "1080p"]
    draft_keys = {_item_key(d, hb_to_key) for d in film_items if d.status == "draft"}
    sent_keys = {_item_key(d, hb_to_key) for d in film_items if d.status == "queued" and d.job_id in alive}
    first = not sel.get("init")
    if first:
        _sel_init(cls, sel, draft_keys | (sent_keys if sel.get("bonus_of") else set()), bool(sel.get("bonus_of")),
                  series=series_detected(row, cls) and not any((_notes(d).get("variant") or "main") == "main" and _notes(d).get("manual")
                                                              for d in film_items if d.status == "draft"))
        if (sel.get("series") or {}).get("on"):
            # seriál rozpoznaný při prvním rozboru: hlavní úloha filmu (založená dřív) pryč, díly založí seznam titulů;
            # její titul (často Přehrát vše) se odškrtne, jinak by z něj vznikl bonus ze všech dílů (Gemini R8)
            mains = [d for d in film_items if d.status == "draft" and (_notes(d).get("variant") or "main") == "main"]
            for d in mains:
                mk = _item_key(d, hb_to_key)
                if mk and mk not in set(series_episodes(cls)):
                    ((sel.setdefault("t", {})).setdefault(mk, {}))["on"] = False
            _drop_drafts(mains, True)
            items, alive = _source_items(row.id)
            film_items = [d for d in items if (_notes(d).get("variant") or "main") != "1080p"]
            draft_keys = {_item_key(d, hb_to_key) for d in film_items if d.status == "draft"}
    on = [k for k in cls["titles"] if is_on(cls, sel, k)]
    ser = None
    if series_on(sel):
        cfg = series_cfg(row, sel)
        ser = {"show": cfg["show"], "year": cfg.get("year"), "season": cfg["season"],
               "n": sum(1 for k in on if k in set(series_episodes(cls)))}
    summ = {"main": cls.get("main") or "", "versions": list(cls.get("versions") or []), "episodes": bool(cls.get("episodes")),
            "series": ser,
            "n": len(cls["titles"]), "hidden": sum(1 for e in cls["titles"].values() if e.get("hidden")), "on": len(on),
            "extras_on": sum(1 for k in on if title_role(cls, k, sel) == "extra"),
            "pending": sorted(k for k in on if title_role(cls, k, sel) != "main" and k not in draft_keys and k not in sent_keys)}
    # možná bonusový disk k filmu (název Bonus / Extras / DISC2 … u filmu ve stejné složce) – jen návrh, zjistí se jednou
    old_sug = (sel.get("sum") or {}).get("suggest")
    if sel.get("bonus_of") or ser:
        summ["suggest"] = None if ser else old_sug
    elif first or "suggest" not in (sel.get("sum") or {}):
        summ["suggest"] = _film_candidates(row)[1]
    else:
        summ["suggest"] = old_sug
    old_extras = int(((sel.get("sum") or {}).get("extras_on")) or 0)
    if first or sel.get("sum") != summ:
        def fn(s2, _sel=sel, _summ=summ, _first=first):
            if _first:
                t2 = s2.setdefault("t", {})
                for k, e in (_sel.get("t") or {}).items():
                    cur = t2.setdefault(k, {})
                    if "on" in e and "on" not in cur:
                        cur["on"] = e["on"]
                if "series" in _sel and "series" not in s2:
                    s2["series"] = _sel["series"]
                s2["init"] = True
            s2["sum"] = _summ
        _sel_write(row.id, fn)
        prep.ENGINE.bump()
    n, want, made = 0, [], []
    for k in on:
        role = title_role(cls, k, sel)
        if role == "main" or k in draft_keys or k in sent_keys:
            continue
        t = by_key.get(k) or {}
        hb = t.get("hb")
        if not hb:
            continue
        if str(int(hb)) not in hbres["titles"]:
            want.append((int(hb), k))
            continue
        try:
            if _create_title_draft(row, data, cls, sel, k, role):
                n += 1
                made.append(k)
        except ValueError as e:
            mc.logger.warning(f"prep title {row.id}/{k}: {e}")
    if made and summ.get("pending"):
        # souhrn se zapsal před založením úloh – titul, který úlohu právě dostal, už „nečeká“ (2.16.0-dev.17: dřív
        # zůstal v souhrnu, dokud se zdroj znovu neprošel – zdroj bez úloh by pak zůstal „Načítá se“)
        left = [k for k in summ["pending"] if k not in made]

        def fn_p(s2, _left=left):
            if isinstance(s2.get("sum"), dict):
                s2["sum"]["pending"] = _left
        _sel_write(row.id, fn_p)
    if want:
        prep.ENGINE.request_titles(row.id, want)
    if n or (summ["extras_on"] > 0) != (old_extras > 0) or ser:
        _sync_out_dirs(film_sid_of(row))
    return n


def source_title_reasons(row) -> list:
    """Důvody ke kontrole celého zdroje ze seznamu titulů (víc verzí filmu, díly) – jako sloupec Stav."""
    db = SessionLocal()
    try:
        ds_ = prep._drafts_by_source(db, [row.id]).get(row.id) or []
    finally:
        db.close()
    return prep.title_reasons(sel_of(row), [prep.draft_view(d, {}) for d in ds_])


def _drop_drafts(drafts, confirm: bool):
    """Zahodit rozpracované úlohy (odškrtnutý titul). Ručně upravené jen s potvrzením. → None nebo chyba."""
    if not confirm and any(_notes(d).get("manual") for d in drafts):
        return {"ok": False, "error": "confirm", "manual": True}
    if drafts:
        with _tx() as db:
            db.query(models.PrepItem).filter(models.PrepItem.id.in_([d.id for d in drafts]),
                                             models.PrepItem.status == "draft").delete(synchronize_session=False)
    return None


def _drafts_for_keys(items, keys, hb_to_key) -> list:
    out = []
    for d in items:
        if d.status != "draft":
            continue
        nt = _notes(d)
        k = nt.get("key") or hb_to_key.get(int(d.title or 0), "")
        if k in keys:
            out.append(d)
    return out


def _load_titles_ctx(sid: int):
    row = _row_by_id(sid)
    if row is None:
        return None, None, None
    if row.status != "ready":
        return row, None, None
    data = prep.cache_load(row.cache_key) or {}
    if not (data.get("hb") or {}).get("titles"):
        return row, None, None
    return row, data, classify_source(row, data)


def _rename_drafts(drafts, row, cls, sel, new_name: str = None):
    """Nový název nebo druh bonusu / edice verze filmu ze seznamu titulů → název a složka rozpracované úlohy.
    Bez nového názvu zůstane bonusu název, který úloha má (i upravený v editoru)."""
    film = film_row_of(row)
    fsid = int(film.id) if film is not None else int(row.id)
    if series_on(sel):
        cfg = series_cfg(row, sel)
        for d in drafts:
            nt = _notes(d)
            if (nt.get("variant") or "main") != "extra":
                continue
            ent = (sel.get("t") or {}).get(nt.get("key") or "") or {}
            x = dict(nt.get("extra") or {})
            kind = ent.get("kind") if ent.get("kind") in pr.EXTRA_KIND_KEYS else (x.get("kind") or "other")
            # C3 (2.16.0-dev.15): nový druh bonusu = nová podsložka; název hlídá shodu s jiným bonusem téže složky
            name = pr.safe_part(new_name) if new_name else (x.get("name") or default_extra_name(d.title))
            name = _unique_extra_name(fsid, series_extra_dir(cfg, kind), name or default_extra_name(d.title), exclude_id=d.id)
            if x.get("kind") != kind or x.get("name") != name:
                with _tx() as db:
                    d2 = db.query(models.PrepItem).filter(models.PrepItem.id == d.id).first()
                    if d2 is not None and d2.status == "draft":
                        n2 = _notes(d2)
                        e2 = n2.setdefault("extra", {})
                        e2["kind"], e2["name"] = kind, name
                        d2.notes = json.dumps(n2, ensure_ascii=False)
        _series_resync(row)
        return
    for d in drafts:
        nt = _notes(d)
        v = nt.get("variant") or "main"
        key = nt.get("key") or ""
        ent = (sel.get("t") or {}).get(key) or {}
        item = json.loads(d.payload or "{}")
        if v == "extra":
            kind = ent.get("kind") if ent.get("kind") in pr.EXTRA_KIND_KEYS else ((nt.get("extra") or {}).get("kind") or "other")
            od = _extra_dir(film or row, kind)
            name = pr.safe_part(new_name if new_name else _out_name_of(item)[0]) or default_extra_name(d.title)
            name = _unique_extra_name(fsid, od, name, exclude_id=d.id)
            nt["extra"] = {"kind": kind, "name": name}
            _set_out_dir(item, od)
            stem = name
        else:
            ed = str(ent.get("edition") if "edition" in ent else nt.get("edition") or "")
            if ed:
                nt["edition"] = ed
            else:
                nt.pop("edition", None)
            preset = get_preset(d.preset_key)[0] if d.preset_key else (get_preset(DISPLAY_PRESET)[0] or {})
            stem = _out_stem(row, item.get("SourceTitleInfo") or {}, item.get("Task") or {}, preset or {}, d.preset_key or "",
                             v, ed, film)
        t = item.get("Task") or {}
        ext = os.path.splitext(str(t.get("Destination") or ""))[1] or ".mkv"
        t["Destination"] = _dest_path(str((item.get("HBCluster") or {}).get("out_dir") or ""), safe_out_name(stem) + ext)
        with _tx() as db:
            d2 = db.query(models.PrepItem).filter(models.PrepItem.id == d.id).first()
            if d2 is None or d2.status != "draft":
                continue
            d2.payload, d2.out_name, d2.updated_at = json.dumps(item, ensure_ascii=False), _out_name_of(item)[0], _now()
            sm = nt.setdefault("sum", {})
            sm["out"] = _out_name_of(item)[0] + _out_name_of(item)[1]
            od_now = str((item.get("HBCluster") or {}).get("out_dir") or "")
            if od_now:
                sm["dir"] = od_now
            else:
                sm.pop("dir", None)
            d2.notes = json.dumps(nt, ensure_ascii=False)


def titles_set(sid: int, key: str, on=None, kind=None, name=None, edition=None, pa=None, confirm: bool = False) -> dict:
    """Seznam titulů v detailu zdroje: zaškrtnout / odškrtnout titul, druh a název bonusu, edice verze filmu,
    Přehrát vše jako celek nebo po scénách. Odškrtnutí ručně upravené úlohy chce potvrzení (confirm)."""
    row, data, cls = _load_titles_ctx(sid)
    if row is None:
        return {"ok": False, "error": "not_found"}
    if cls is None:
        return {"ok": False, "error": "not_ready"}
    key = str(key or "").lower()
    if key not in cls["titles"]:
        return {"ok": False, "error": "bad_title"}
    sel = sel_of(row)
    by_key = cls.get("by_key") or {}
    hb_to_key = {int(t["hb"]): k for k, t in by_key.items() if t.get("hb") is not None}
    items, _alive = _source_items(row.id)
    e = cls["titles"][key]
    turn_on, turn_off = set(), set()
    if pa in ("whole", "scenes") and _is_playall(e):
        comps = {hb_to_key.get(int(x)) for x in e.get("of") or []} - {None}
        if pa == "scenes":
            turn_off.add(key)
            turn_on |= comps
        else:
            turn_on.add(key)
            turn_off |= comps
    if on is True:
        turn_on.add(key)
    elif on is False:
        turn_off.add(key)
    drop = _drafts_for_keys(items, turn_off, hb_to_key)
    drop += [d for d in items if d.status == "draft" and _notes(d).get("variant") == "1080p" and _notes(d).get("key") in turn_off]
    err = _drop_drafts(drop, confirm)
    if err:
        return err
    versions = set(cls.get("versions") or [])

    def fn(s2):
        t = s2.setdefault("t", {})
        for k in turn_off:
            t.setdefault(k, {})["on"] = False
        for k in turn_on:
            t.setdefault(k, {})["on"] = True
        if cls.get("main") in turn_on:
            s2.pop("main_gone", None)
        ent = t.setdefault(key, {})
        if pa in ("whole", "scenes"):
            ent["pa"] = pa
        if kind is not None and kind in pr.EXTRA_KIND_KEYS:
            ent["kind"] = kind
        if name is not None:
            ent["name"] = pr.safe_part(name, 100)
        if edition is not None:
            ent["edition"] = pr.clean_file_stem(edition)[:80]
        if (turn_on | turn_off) & versions:
            s2["cuts_ok"] = True                 # volba verze filmu v seznamu titulů = rozhodnuto
    sel = _sel_write(row.id, fn) or sel
    if kind is not None or name is not None or edition is not None:
        _rename_drafts(_drafts_for_keys(items, {key}, hb_to_key) +
                       [d for d in items if d.status == "draft" and _notes(d).get("variant") == "1080p" and _notes(d).get("key") == key],
                       row, cls, sel, new_name=pr.safe_part(name, 100) if name else None)
    row2 = _row_by_id(row.id)
    reconcile_titles(row2, data)
    _sync_out_dirs(film_sid_of(row2))
    if key == cls.get("main") and on is True:
        prep.PREFILL_ERRORS.pop(row.id, None)
    prep.ENGINE.bump()
    trigger_autofill()
    return {"ok": True, "view": titles_view(row.id)}


def titles_versions(sid: int, keys, confirm: bool = False) -> dict:
    """Dotaz „Na disku je víc verzí filmu“: zvolené verze zaškrtnout, ostatní verze odškrtnout, rozhodnuto."""
    row, data, cls = _load_titles_ctx(sid)
    if row is None:
        return {"ok": False, "error": "not_found"}
    if cls is None:
        return {"ok": False, "error": "not_ready"}
    vers = list(cls.get("versions") or [])
    want = {str(k).lower() for k in keys or [] if str(k).lower() in vers}
    if vers and not want:
        return {"ok": False, "error": "no_version"}
    by_key = cls.get("by_key") or {}
    hb_to_key = {int(t["hb"]): k for k, t in by_key.items() if t.get("hb") is not None}
    items, _alive = _source_items(row.id)
    off = set(vers) - want
    drop = _drafts_for_keys(items, off, hb_to_key)
    drop += [d for d in items if d.status == "draft" and _notes(d).get("variant") == "1080p" and _notes(d).get("key") in off]
    err = _drop_drafts(drop, confirm)
    if err:
        return err

    def fn(s2):
        t = s2.setdefault("t", {})
        for k in vers:
            t.setdefault(k, {})["on"] = k in want
        s2["cuts_ok"] = True
        s2.pop("main_gone", None)
    sel = _sel_write(row.id, fn)
    # edice: při víc verzích dostanou další verze návrh (Theatrical / Extended Cut …), hlavní film žádnou
    rn = []
    for k in want:
        ent = (sel.get("t") or {}).get(k) or {}
        if "edition" not in ent and k != cls.get("main"):
            ed = default_edition(cls, sel, k)
            if ed:
                _sel_write(row.id, lambda s3, _k=k, _ed=ed: s3.setdefault("t", {}).setdefault(_k, {}).update({"edition": _ed}))
                rn.append(k)
    if rn:
        sel = sel_of(_row_by_id(row.id))
        _rename_drafts(_drafts_for_keys(items, set(rn), hb_to_key), row, cls, sel)
    row2 = _row_by_id(row.id)
    reconcile_titles(row2, data)
    prep.PREFILL_ERRORS.pop(row.id, None)
    prep.ENGINE.bump()
    trigger_autofill()
    return {"ok": True, "view": titles_view(row.id)}


_BONUS_RE = re.compile(r"(?<![a-z])(bonus|extras?|special[ ._-]?features?|supplements?|disc[ ._-]?2|d2|bd2|disk[ ._-]?2)(?![a-z0-9])", re.I)


def _shared_folder(film_parent: str, disc_parent: str) -> bool:
    """Film a disk leží ve stejné složce vydání (stejná složka, nebo jedna uvnitř druhé). 2.16.0-dev.17: společná složka,
    která je sběrná (complete, prowlarr, Movies…), se nepočítá – leží v ní filmy, které spolu nesouvisí (dřív
    „Blackadder – Bonus Content“ v complete/prowlarr/… nabízel film ležící přímo v complete/prowlarr)."""
    if not film_parent or not disc_parent:
        return False
    if film_parent == disc_parent:
        shared = film_parent
    elif disc_parent.startswith(film_parent + "/"):
        shared = film_parent
    elif film_parent.startswith(disc_parent + "/"):
        shared = disc_parent
    else:
        return False
    return not mn._generic_dir(shared.rsplit("/", 1)[-1])


def _film_candidates(row) -> tuple:
    """Filmy, ke kterým jde disk přiřadit jako bonusový (ne bonusové disky, ne díly), a návrh podle složky a názvu."""
    db = SessionLocal()
    try:
        rows = db.query(models.PrepSource.id, models.PrepSource.rel_path, models.PrepSource.name, models.PrepSource.kind,
                        models.PrepSource.titles_sel).filter(models.PrepSource.id != row.id).all()
    finally:
        db.close()
    me = prep.film_of(row.rel_path, row.name, row.kind)
    my_parts = [x for x in str(row.rel_path or "").split("/") if x]
    my_parent = "/".join(my_parts[:-1]).lower()
    my_title = re.sub(r"[\W_]+", " ", str(me.get("title") or "")).strip().lower()
    # návrh jen pro disk, který se jako bonusový jmenuje (Bonus, Extras, Special Features, DISC2 …) – ve stejné
    # složce jako film nebo se stejným názvem filmu
    looks_bonus = bool(_BONUS_RE.search("/".join(my_parts[-2:])))
    out, best, best_score = [], None, 0
    for sid, rel, name, kind, raw in rows:
        if raw and (_sel_parse(raw).get("bonus_of") or series_on(_sel_parse(raw))):
            continue                         # bonusový disk ani seriál na disku nejsou film (R9)
        f = prep.film_of(rel, name, kind)
        if f.get("ep_label"):
            continue
        parent = "/".join(str(rel or "").split("/")[:-1]).lower()
        ttl = re.sub(r"[\W_]+", " ", str(f.get("title") or "")).strip().lower()
        score = 0
        if _shared_folder(parent, my_parent):
            score += 2
        if ttl and my_title and (ttl == my_title or my_title.startswith(ttl) or ttl.startswith(my_title)):
            score += 2
        out.append({"id": int(sid), "name": name, "title": f.get("title") or name, "year": f.get("year")})
        if looks_bonus and not _BONUS_RE.search(str(rel or "").split("/")[-1]) and score >= 2 and score > best_score:
            best, best_score = int(sid), score
    out.sort(key=lambda x: (str(x["title"]).lower(), x["id"]))
    return out[:500], best


def set_bonus_of(sid: int, film_sid, confirm: bool = False) -> dict:
    """Bonusový disk k filmu (film_sid None = zrušit). Disk pak nemá hlavní film: jeho tituly jsou bonusy filmu (název,
    rok a složka filmu), na začátku zaškrtnuté kromě trailerů, krátkých klipů a duplicit."""
    row = _row_by_id(sid)
    if row is None:
        return {"ok": False, "error": "not_found"}
    film = _row_by_id(film_sid) if film_sid else None
    if film_sid and (film is None or int(film.id) == int(row.id) or sel_of(film).get("bonus_of") or series_on(sel_of(film))):
        return {"ok": False, "error": "bad_film"}             # seriál na disku nemůže mít bonusový disk (R9)
    if film is not None and _bonus_disc_ids(row.id):
        return {"ok": False, "error": "has_bonus_discs"}      # film s vlastními bonusovými disky nemůže být bonusem
    old = sel_of(row).get("bonus_of")
    if (int(old) if old else None) == (int(film.id) if film is not None else None):
        return {"ok": True, "view": titles_view(row.id)}
    items, _alive = _source_items(row.id)
    err = _drop_drafts([d for d in items if d.status == "draft"], confirm)
    if err:
        return err

    def fn(s2):
        s2["t"] = {k: {x: y for x, y in v.items() if x in ("kind", "name")} for k, v in (s2.get("t") or {}).items()}
        s2["init"] = False
        s2["cuts_ok"] = False
        s2.pop("sum", None)
        if film is not None:
            s2["bonus_of"] = int(film.id)
            s2.pop("series", None)           # C2b: bonusový disk už není seriál
        else:
            s2.pop("bonus_of", None)
    _sel_write(row.id, fn)
    prep.PREFILL_ERRORS.pop(row.id, None)
    row2 = _row_by_id(row.id)
    reconcile_titles(row2)
    for fs in {int(old) if old else None, int(film.id) if film is not None else None} - {None}:
        _sync_out_dirs(fs)
    prep.ENGINE.bump()
    trigger_autofill()
    return {"ok": True, "view": titles_view(row.id)}


def titles_view(sid: int) -> dict:
    """Seznam titulů pro detail zdroje: rozbor (štítek, rozdíl proti hlavnímu filmu, skryté), výběr a stav úloh."""
    row = _row_by_id(sid)
    if row is None:
        return None
    data = prep.cache_load(row.cache_key) or {} if row.cache_key else {}
    hbres = data.get("hb") or {}
    titles = source_titles(data)
    sel = sel_of(row)
    films, suggest = _film_candidates(row)
    base = {"titles": [], "main": "", "versions": [], "episodes": False, "cuts_ok": bool(sel.get("cuts_ok")),
            "bonus_of": sel.get("bonus_of"), "films": films, "suggest": suggest, "short_s": _short_s(),
            "kinds": list(pr.EXTRA_KIND_KEYS), "profile": _naming_now()["profile"],
            "bonus_film_missing": bool(sel.get("bonus_of")) and film_row_of(row) is None, "series": None}
    if not titles or not hbres.get("titles"):
        return base
    cls = classify_source(row, data)
    by_key = cls.get("by_key") or {}
    hb_to_key = {int(t["hb"]): k for k, t in by_key.items() if t.get("hb") is not None}
    items, alive = _source_items(row.id)
    pend = prep.ENGINE.pending_titles(row.id)
    film = film_row_of(row)
    fsid = int(film.id) if film is not None else int(row.id)
    ser_on = series_on(sel)
    cfg = series_cfg(row, sel)
    eps = series_episodes(cls)
    nums = series_numbers(cfg, eps) if ser_on else {}
    sep = {"show": cfg["show"], "year": cfg.get("year"), "s": cfg["season"]}
    base["series"] = {"on": ser_on, "auto": bool((sel.get("series") or {}).get("auto")),
                      "detected": series_detected(row, cls) and not sel.get("bonus_of"),
                      "show": cfg["show"], "year": cfg.get("year"), "season": cfg["season"], "first": cfg["first"],
                      "preset": cfg.get("preset") or "", "eps": eps, "specials": series_specials(),
                      # díly s „Názvy podle šablony“ Vypnuto do Outputs bez složky (R6, episode_target)
                      "folder": series_folder(sep), "dir": episode_dir(sep) if naming_on() else "",
                      "extras_dir": series_extra_dir(cfg, "other")}
    out = []
    for t in titles:
        k = dt.title_key(t)
        e = cls["titles"].get(k) or {}
        ent = (sel.get("t") or {}).get(k) or {}
        hb = t.get("hb")
        drafts = [d for d in items if d.status == "draft" and _item_key(d, hb_to_key) == k]
        sent = [d for d in items if d.status == "queued" and d.job_id in alive and _item_key(d, hb_to_key) == k
                and (_notes(d).get("variant") or "main") != "1080p"]
        dv = None
        main_d = next((d for d in drafts if (_notes(d).get("variant") or "main") != "1080p"), None)
        if main_d is not None:
            v = prep.draft_view({"id": main_d.id, "title": main_d.title, "preset_key": main_d.preset_key,
                                 "notes": _notes(main_d)}, {})
            dv = {"id": main_d.id, "k": v["k"], "manual": v["manual"], "variant": v["variant"], "out": v["out"],
                  "dir": ((_notes(main_d).get("sum")) or {}).get("dir") or "", "n1080": sum(
                      1 for d in drafts if _notes(d).get("variant") == "1080p")}
        role = title_role(cls, k, sel)
        out.append({
            "key": k, "hb": hb, "mpls": t.get("mpls") or "", "duration": t.get("duration"), "chapters": t.get("chapters"),
            "items": len(t.get("segments") or []) or t.get("items"), "angles": t.get("angles", 1), "size": t.get("size"),
            "video": t.get("video"), "audio": t.get("audio"), "subs": t.get("subs"),
            "label": e.get("label") or "extra", "diff": e.get("diff") or {}, "of": e.get("of") or [], "is_pa": _is_playall(e),
            "hidden": bool(e.get("hidden")), "in_playall": e.get("in_playall") or [],
            "on": is_on(cls, sel, k), "role": role,
            "kind": ent.get("kind") if ent.get("kind") in pr.EXTRA_KIND_KEYS else default_kind(cls, k),
            "name": ent.get("name") or "", "name_default": default_extra_name(hb) if hb else "",
            "edition": ent.get("edition") or "", "pa": ent.get("pa") or "whole",
            "scanned": hb is not None and str(int(hb)) in (hbres.get("titles") or {}), "pending": k in pend,
            "draft": dv, "sent": [{"job": int(d.job_id), "status": alive.get(int(d.job_id))} for d in sent][:5],
            "ep": nums.get(k), "ep_set": k in (cfg.get("ep") or {}),
        })
    base.update({"titles": out[:2000], "main": cls.get("main") or "", "versions": list(cls.get("versions") or []),
                 "episodes": bool(cls.get("episodes")), "has_bonuses": has_bonuses(fsid),
                 "folder_on": wants_film_folder(film or row, fsid),
                 "folder": film_folder_name(film or row)})
    return base


# ------------------------------------------------------------------------------ seriál na disku (2.16.0-dev.11, bod 8.42)
# Disk se seriálem: díly = tituly (části „Přehrát vše“ z podobně dlouhých titulů v pořadí na disku, jinak tituly aspoň
# 15 min kromě Přehrát vše, duplicit a trailerů); každý díl = úloha „Název (Rok) - S01E02“ ve složce
# „Název (Rok)/Season 01“ (šablona názvu složky z Nastavení), bonusy do složky seriálu (podsložky podle knihovny), nebo
# jako speciály do „Season 00“ (Nastavení → Nové úlohy). Seriál se zapne sám u nově načteného disku (díly ve struktuře,
# série v názvu); ručně jde přepnout kdykoli – rozpracované úlohy zdroje se zahodí (ručně upravené s potvrzením).
SERIES_SEASON_MAX = 99
SERIES_EP_MAX = 999
_SEASON_TAIL_RE = re.compile(
    r"[\s._-]+(?:s\d{1,2}(?:[\s._-]*(?:d|disc|disk)\d{1,2})?|(?:season|series|staffel|saison|s[ée]rie|řada|temporada)"
    r"[\s._-]*\d{1,2}|(?:disc|disk|dvd|bd)[\s._-]*\d{1,2}|complete(?:[\s._-]*series)?)(?=$|[\s._-]).*$", re.I)


def series_detected(row, cls: dict) -> bool:
    """Vypadá disk jako seriál? Přehrát vše z podobně dlouhých dílů ve struktuře disku, nebo série v názvu disku či
    jeho složky (S01, Season 2, Staffel 1 …). Soubor ne – seriály ze souborů řeší skupina dílů v tabulce."""
    if getattr(row, "kind", "") == "file":
        return False
    if (cls or {}).get("episodes"):
        return True
    try:
        names = [row.name, os.path.basename(os.path.dirname(str(row.rel_path or "")))]
        return any(any(int(x) > 0 for x in (mn.seasons_of_name(n) or [])) for n in names if n)
    except Exception:
        return False


def series_on(sel: dict, row=None, cls: dict = None) -> bool:
    """Je zdroj seriál? Volba uživatele (nebo zapnutí při prvním rozboru); u ještě nerozebraného zdroje rozpoznání.
    Bonusový disk k filmu seriálem není nikdy (C2b – dřív zůstal napůl seriálem)."""
    if (sel or {}).get("bonus_of"):
        return False
    s = (sel or {}).get("series") or {}
    if "on" in s:
        return bool(s["on"])
    if (sel or {}).get("bonus_of") or (sel or {}).get("init") or row is None or cls is None:
        return False
    return series_detected(row, cls)


def series_defaults(row) -> dict:
    film = prep.film_of(row.rel_path, row.name, row.kind)
    base = str(film.get("title") or "").strip() or _source_stem(row)
    show = _SEASON_TAIL_RE.sub("", base).strip(" .-_") or base
    season = 1
    for n in (row.name, os.path.basename(os.path.dirname(str(row.rel_path or "")))):
        se = [int(x) for x in (mn.seasons_of_name(n) or []) if int(x) > 0] if n else []
        if se:
            season = se[0]
            break
    return {"show": show[:120], "year": film.get("year"), "season": season, "first": 1}


def series_cfg(row, sel: dict = None) -> dict:
    """Údaje seriálu zdroje: výchozí podle názvu + úpravy uživatele (titles_sel.series)."""
    sel = sel if sel is not None else sel_of(row)
    s = sel.get("series") or {}
    out = series_defaults(row)
    for k in ("show", "year", "season", "first"):
        if s.get(k) not in (None, ""):
            out[k] = s[k]
    if s.get("no_year"):                     # rok smazaný uživatelem (C4) – nevracet ten rozpoznaný z názvu
        out["year"] = None
    out["ep"] = dict(s.get("ep") or {})
    out["preset"] = str(s.get("preset") or "")
    return out


def series_episodes(cls: dict) -> list:
    """Klíče titulů – dílů v pořadí: části Přehrát vše z dílů (pořadí na disku), jinak tituly aspoň 15 min kromě
    Přehrát vše, duplicit, trailerů a krátkých klipů podle čísla titulu (bez titulu delšího než 1,6× medián – DVD
    s Přehrát vše, které struktura nepozná)."""
    titles = (cls or {}).get("titles") or {}
    by = (cls or {}).get("by_key") or {}
    hb_to_key = {int(t["hb"]): k for k, t in by.items() if t.get("hb") is not None}
    me = titles.get((cls or {}).get("main") or "") or {}
    if (cls or {}).get("episodes") and me.get("of"):
        return [hb_to_key[int(x)] for x in me["of"] if int(x) in hb_to_key]
    cand = []
    for k, e in titles.items():
        if e.get("hidden") or _is_playall(e) or e.get("label") in ("trailer", "short", "dup"):
            continue
        dur = float((by.get(k) or {}).get("duration") or 0)
        if dur >= dt.LIMITS["episode_min_s"]:
            cand.append((k, dur))
    if len(cand) >= 3:
        dd = sorted(d for _, d in cand)
        med = dd[len(dd) // 2]
        cand = [(k, d) for k, d in cand if d <= dt.LIMITS["episode_ratio"] * med]
    return [k for k, _ in sorted(cand, key=lambda x: int((by.get(x[0]) or {}).get("hb") or 0))]


def series_numbers(cfg: dict, eps: list) -> dict:
    """Číslo dílu podle pořadí (od „První díl“); číslo zadané u dílu má přednost."""
    first = int(cfg.get("first") or 1)
    ov = cfg.get("ep") or {}
    out = {}
    for i, k in enumerate(eps):
        n = ov.get(k)
        out[k] = int(n) if str(n or "").isdigit() and int(n) > 0 else first + i
    return out


def series_year_on() -> bool:
    return bool(getattr(mc.AppState, "prep_series_year", False))


def naming_on() -> bool:
    """Jsou zapnuté „Názvy podle šablony“ (Nastavení → Příprava)? Díly seriálů se pak pojmenují šablonou dílu."""
    return _naming_now().get("profile", "off") != "off"


def series_folder(ep: dict) -> str:
    """Složka seriálu (2.16.0-dev.15, R6): „Seriál“, s volbou „Rok v názvu seriálu“ „Seriál (2012)“."""
    return pr.series_name(str(ep.get("show") or "").strip() or "Serial", ep.get("year"), series_year_on())


def _episode_fields(ep: dict) -> dict:
    return pr.episode_fields(ep.get("show") or "", ep.get("year"), ep.get("s"), ep.get("e"), ep.get("el"),
                             ep.get("t") or "", series_year_on())


def episode_dir(ep: dict) -> str:
    return pr.episode_folder(_episode_fields(ep))


def episode_stem(ep: dict) -> str:
    """Název dílu podle šablony dílu z Nastavení (výchozí „Seriál - S01E02 - Název dílu“)."""
    return pr.episode_name(getattr(mc.AppState, "prep_episode_tpl", pr.DEFAULT_EPISODE_TPL), _episode_fields(ep))


def episode_target(row, ep: dict) -> tuple:
    """(složka, název) dílu seriálu na disku (R6): s „Názvy podle šablony“ šablona dílu ve složce „Seriál/Season 01“,
    s Vypnuto „název disku - S01E02“ v Outputs (disk vlastní názvy dílů nemá)."""
    if naming_on():
        return episode_dir(ep), episode_stem(ep)
    return "", pr.safe_part("%s - S%02dE%02d" % (_source_stem(row), int(ep.get("s") or 0), int(ep.get("e") or 0)), 180) or "Episode"


def file_episode(row):
    """Díl seriálu ze souboru (R6): {"s", "e", "el", "show", "year", "t"} nebo None (film, disk)."""
    if getattr(row, "kind", "") != "file":
        return None
    f = prep.film_of(row.rel_path, row.name, row.kind)
    if not f.get("ep_label") or f.get("episode") is None:
        return None
    return {"s": int(f.get("season") or 0), "e": int(f.get("episode") or 0),
            "el": int(f.get("episode_last") or f.get("episode") or 0), "show": f.get("show") or f.get("title") or "",
            "year": f.get("year"), "t": f.get("ep_title") or ""}


def main_out_dir(row) -> str:
    """Složka hlavní úlohy zdroje: díl seriálu ze souboru s „Názvy podle šablony“ „Seriál/Season 01“ (R6), film
    podle Nastavení „Složka filmu“ (film s bonusy vždy), jinak Outputs."""
    ep = file_episode(row)
    if ep is not None:
        return episode_dir(ep) if naming_on() else ""
    return film_folder_name(row) if wants_film_folder(row, row.id) else ""


def series_specials() -> bool:
    return str(getattr(mc.AppState, "prep_series_extras", "folder")) == "season0"


def series_extra_dir(cfg: dict, kind: str) -> str:
    """Bonus seriálu: složka seriálu a podsložka podle knihovny, nebo „Season 00“ (speciály, Nastavení)."""
    ep = {"show": cfg.get("show"), "year": cfg.get("year")}
    if series_specials():
        return pr.join_rel(series_folder(ep), "Season 00")
    return pr.join_rel(series_folder(ep), pr.extras_folder(_naming_now()["profile"], kind))


def special_no(cls: dict, key: str) -> int:
    """Číslo speciálu (S00Exx) = pořadí titulu mezi bonusy disku (bez dílů a skrytých) podle čísla titulu – nemění se
    zaškrtáváním dalších bonusů."""
    eps = set(series_episodes(cls))
    by = cls.get("by_key") or {}
    keys = sorted((k for k, e in (cls.get("titles") or {}).items() if k not in eps and not e.get("hidden")),
                  key=lambda k: int((by.get(k) or {}).get("hb") or 0))
    return keys.index(key) + 1 if key in keys else len(keys) + 1


def special_stem(cfg: dict, no: int, name: str) -> str:
    ep = {"show": cfg.get("show"), "year": cfg.get("year")}
    return pr.safe_part("%s - S00E%02d - %s" % (series_folder(ep), int(no), name or "Bonus"), 180) or "Bonus"


def _series_resync(row) -> int:
    """Seriál na disku: čísla, názvy a složky rozpracovaných dílů a bonusů podle údajů seriálu (název, rok, série,
    první díl, čísla dílů) a Nastavení (šablona složky, bonusy jako speciály). Úlohy ve frontě zůstanou. → počet změn."""
    data = (prep.cache_load(row.cache_key) or {}) if row.cache_key else {}
    if not (data.get("hb") or {}).get("titles"):
        return 0
    cls = classify_source(row, data)
    sel = sel_of(row)
    cfg = series_cfg(row, sel)
    nums = series_numbers(cfg, series_episodes(cls))
    items, _alive = _source_items(row.id)
    n = 0
    for d in items:
        if d.status != "draft":
            continue
        nt = _notes(d)
        v = nt.get("variant") or "main"
        key = nt.get("key") or ""
        if v == "episode":
            ep = {"s": int(cfg["season"]), "e": int(nums.get(key) or (nt.get("episode") or {}).get("e") or cfg["first"]),
                  "show": cfg["show"], "year": cfg.get("year")}
            od, stem = episode_target(row, ep)
            upd = {"episode": ep}
        elif v == "extra":
            x = dict(nt.get("extra") or {})
            kind = x.get("kind") if x.get("kind") in pr.EXTRA_KIND_KEYS else "other"
            od = series_extra_dir(cfg, kind)
            if series_specials():
                x["stem"] = special_stem(cfg, special_no(cls, key), x.get("name") or default_extra_name(d.title))
            else:
                x.pop("stem", None)
            stem, upd = (x.get("stem") or x.get("name") or default_extra_name(d.title)), {"extra": x}
        else:
            continue
        with _tx() as db:
            d2 = db.query(models.PrepItem).filter(models.PrepItem.id == d.id).first()
            if d2 is None or d2.status != "draft":
                continue
            item = json.loads(d2.payload or "{}")
            t = item.get("Task") or {}
            ext = os.path.splitext(str(t.get("Destination") or ""))[1] or ".mkv"
            ch = _set_out_dir(item, od)
            dest = _dest_path(od, safe_out_name(stem) + ext)
            n2 = _notes(d2)
            if dest != t.get("Destination") or ch or any(n2.get(k) != v2 for k, v2 in upd.items()):
                t["Destination"] = dest
                n2.update(upd)
                sm = n2.setdefault("sum", {})
                sm["out"] = _out_name_of(item)[0] + _out_name_of(item)[1]
                sm["dir"] = od
                d2.payload, d2.out_name, d2.updated_at = json.dumps(item, ensure_ascii=False), _out_name_of(item)[0], _now()
                d2.notes = json.dumps(n2, ensure_ascii=False)
                n += 1
    if n:
        prep.invalidate_job_index()
        prep.ENGINE.bump()
    return n


def series_set(*args, **kw) -> dict:
    """Viz _series_set_impl; přestavba dílů bez náhledu pro editor a s jedním obnovením seznamu (2.17.0-dev.4)."""
    with batch():
        return _series_set_impl(*args, **kw)


def _series_set_impl(sid: int, on=None, show=None, year=None, season=None, first=None, ep_key=None, ep_no=None, preset=None,
               confirm: bool = False) -> dict:
    """Seriál na disku (detail zdroje): přepnout Film / Seriál, název seriálu, rok, série, první díl, číslo dílu
    a Preset dílů. Přepnutí zahodí rozpracované úlohy zdroje (ručně upravené jen s potvrzením – confirm)."""
    row, data, cls = _load_titles_ctx(sid)
    if row is None:
        return {"ok": False, "error": "not_found"}
    if cls is None:
        return {"ok": False, "error": "not_ready"}
    sel = sel_of(row)
    if sel.get("bonus_of"):
        return {"ok": False, "error": "bonus_disc"}
    if on and _bonus_disc_ids(row.id):
        return {"ok": False, "error": "has_bonus_discs"}      # film s bonusovým diskem nejde přepnout na seriál (R9)
    if on is not None and bool(on) != series_on(sel, row, cls):
        items, _alive = _source_items(row.id)
        err = _drop_drafts([d for d in items if d.status == "draft"], confirm)
        if err:
            return err

        def fn(s2, _on=bool(on)):
            s = dict(s2.get("series") or {})
            s["on"] = _on
            s.pop("auto", None)
            s2["series"] = s
            s2["init"] = True
            for e in (s2.get("t") or {}).values():      # zaškrtnutí podle druhu disku (názvy a druhy bonusů zůstanou)
                e.pop("on", None)
        _sel_write(row.id, fn)
        prep.PREFILL_ERRORS.pop(row.id, None)
    vals = {}
    if show is not None:
        vals["show"] = pr.safe_part(pr.clean_file_stem(show), 120)
    if year is not None:
        y = str(year).strip()
        vals["year"] = int(y) if y.isdigit() and 1900 <= int(y) <= 2100 else None
    if season is not None and str(season).strip().isdigit():
        vals["season"] = max(0, min(SERIES_SEASON_MAX, int(season)))
    if first is not None and str(first).strip().isdigit():
        vals["first"] = max(1, min(SERIES_EP_MAX, int(first)))
    if vals or ep_key is not None:
        def fn2(s2, _vals=vals):
            s = dict(s2.get("series") or {})
            for k, v in _vals.items():
                if v in (None, ""):
                    s.pop(k, None)
                else:
                    s[k] = v
            if "year" in _vals:
                if _vals["year"] in (None, ""):
                    s["no_year"] = True      # C4: prázdné pole Rok = bez roku (ne „rozpoznat znovu“)
                else:
                    s.pop("no_year", None)
            if ep_key is not None:
                epm = dict(s.get("ep") or {})
                k = str(ep_key).lower()[:40]
                if str(ep_no or "").strip().isdigit() and 0 < int(ep_no) <= SERIES_EP_MAX:
                    epm[k] = int(ep_no)
                else:
                    epm.pop(k, None)
                s["ep"] = epm
            s2["series"] = s
        _sel_write(row.id, fn2)
    if preset is not None:
        pk = str(preset or "")
        if pk and get_preset(pk)[0] is None:
            return {"ok": False, "error": "preset_not_found"}

        def fn3(s2, _pk=pk):
            s = dict(s2.get("series") or {})
            if _pk:
                s["preset"] = _pk
            else:
                s.pop("preset", None)
            s2["series"] = s
        _sel_write(row.id, fn3)
        cfg = series_cfg(_row_by_id(row.id))
        if pk:
            set_series_preset(cfg["show"], cfg["season"], pk, apply=False)    # další disky téhož seriálu
            items, _alive = _source_items(row.id)
            for d in items:
                if d.status == "draft" and (_notes(d).get("variant") or "") == "episode":
                    draft_rebuild(d.id, preset_key=pk, reviewed=True,
                                  why={"key": pk, "reason": "series", "verify": False, "season": cfg["season"]})
        else:
            # R11 (2.16.0-dev.15): zpět na Výchozí – zapamatovaný preset seriálu pryč a díly s výchozím presetem
            set_series_preset(cfg["show"], cfg["season"], "", apply=False)
            items, _alive = _source_items(row.id)
            for d in items:
                if d.status == "draft" and (_notes(d).get("variant") or "") == "episode" \
                        and (_notes(d).get("default") or {}).get("reason") == "series":
                    draft_rebuild(d.id, preset_key="", reviewed=False)
    row2 = _row_by_id(row.id)
    reconcile_titles(row2, data)
    _sync_out_dirs(film_sid_of(row2))
    prep.ENGINE.bump()
    trigger_autofill()
    return {"ok": True, "view": titles_view(row.id)}


def _drafts_by_ids(ids) -> list:
    db = SessionLocal()
    try:
        out = db.query(models.PrepItem).filter(models.PrepItem.id.in_(list(ids)), models.PrepItem.status == "draft").all()
        db.expunge_all()
        return out
    finally:
        db.close()


# ==============================================================================
# Upravit vybrané (2.16.0-dev.17, N1): editor nad víc rozpracovanými úlohami – stejná hodnota se ukáže, rozdílná
# jako „různé – beze změny“; uloží se jen pole, na která uživatel sáhl
# ==============================================================================
MULTI_MAX = 500
MULTI_FIELDS = ("preset", "quality", "enc_preset", "deint", "denoise", "deband", "sharpen", "crop", "maxres")
_DEINT_NAME = {jb.DEINT_YADIF: "yadif", jb.DEINT_DECOMB: "decomb", jb.DEINT_BWDIF: "bwdif"}
_DN_NAME = {jb.DN_NLMEANS: "nlmeans", jb.DN_HQDN3D: "hqdn3d", jb.DN_BM3D: "bm3d"}
_SH_NAME = {jb.SH_UNSHARP: "unsharp", jb.SH_LAPSHARP: "lapsharp"}
_CROP_NAME = {jb.CROP_AUTO: "auto", jb.CROP_LOOSE: "loose", jb.CROP_NONE: "none", jb.CROP_CUSTOM: "custom"}


def _mshort(o, *fields) -> str:
    """Krátký název z objektu úlohy (pole v pořadí; text beze změny). Pozor: _short výše má jiný tvar."""
    if isinstance(o, dict):
        for f in fields or ("ShortName", "Key"):
            if o.get(f):
                return str(o[f])
    return str(o or "") if isinstance(o, str) else ""


def multi_values(task: dict, preset_key: str = "") -> dict:
    """Hodnoty polí editoru Upravit vybrané z jedné úlohy (Task jako HandBrake GUI)."""
    t = task or {}
    cq = int(t.get("VideoEncodeRateType") or jb.RATE_CQ) == jb.RATE_CQ
    q = t.get("Quality")
    di = int(t.get("DeinterlaceFilter") or 0)
    dn = int(t.get("Denoise") or 0)
    sh = int(t.get("Sharpen") or 0)
    crop = (t.get("Cropping") or {}).get("CropMode")
    mh = int(t.get("MaxHeight") or 0)
    return {
        "preset": str(preset_key or ""),
        "quality": (float(q) if q is not None else None) if cq else "bitrate",
        "encoder": _mshort(t.get("VideoEncoder"), "ShortName"),
        "enc_preset": _mshort(t.get("VideoPreset"), "ShortName"),
        "deint": (_DEINT_NAME[di] + ":" + (_mshort(t.get("DeinterlacePreset"), "ShortName", "Key") or "default"))
        if di in _DEINT_NAME else "off",
        "denoise": (_DN_NAME[dn] + ":" + (_mshort(t.get("DenoisePreset"), "ShortName", "Key") or ("default" if dn == jb.DN_BM3D else "medium"))
                    + (":" + (_mshort(t.get("DenoiseTune"), "ShortName", "Key") or "none") if dn == jb.DN_NLMEANS else ""))
        if dn in _DN_NAME else "off",
        "deband": (_mshort(t.get("DebandPreset"), "Key", "ShortName") or "off").lower(),
        "sharpen": (_SH_NAME[sh] + ":" + (_mshort(t.get("SharpenPreset"), "Key", "ShortName") or "medium")) if sh in _SH_NAME else "off",
        "crop": _CROP_NAME.get(int(crop) if crop is not None else jb.CROP_AUTO, "auto"),
        "maxres": str(mh) if mh > 0 else "",
    }


def multi_open(draft_ids) -> dict:
    """Současné hodnoty vybraných rozpracovaných úloh: {pole: {"v": hodnota nebo None (různé), "mixed", "n": {hodnota: počet}}}
    + doplňky HB Clusteru (lpcm, dts, forced, clean – hodnota a původ) + kolik je zkontrolovaných."""
    ids = [int(i) for i in (draft_ids or []) if str(i).isdigit()][:MULTI_MAX]
    ds_ = _drafts_by_ids(ids)
    if not ds_:
        return {"ok": False, "error": "not_found"}
    counts = {k: {} for k in MULTI_FIELDS + ("encoder",)}
    addons = {k: {} for k in ad.KEYS}
    origins = {k: {} for k in ad.KEYS}
    reviewed = 0
    names = []
    for d in ds_:
        item = json.loads(d.payload or "{}")
        vals = multi_values(item.get("Task") or {}, d.preset_key or "")
        for k, v in vals.items():
            key = json.dumps(v)
            counts[k][key] = counts[k].get(key, 0) + 1
        for k, e in ad.effective(item).items():
            key = json.dumps(e["v"])
            addons[k][key] = addons[k].get(key, 0) + 1
            origins[k][e["o"]] = origins[k].get(e["o"], 0) + 1
        nt = _notes(d)
        reviewed += 1 if nt.get("reviewed") else 0
        names.append(_out_name_of(item)[0] or "")

    def pack(c):
        vals = {k: n for k, n in c.items()}
        one = len(vals) == 1
        return {"v": json.loads(next(iter(vals))) if one else None, "mixed": not one,
                "n": {str(json.loads(k)): n for k, n in vals.items()}}

    fields = {k: pack(counts[k]) for k in counts}
    qs = [float(json.loads(k)) for k in counts["quality"] if json.loads(k) not in (None, "bitrate")]
    fields["quality"]["range"] = [min(qs), max(qs)] if qs else None
    fields["quality"]["bitrate"] = sum(n for k, n in counts["quality"].items() if json.loads(k) == "bitrate")
    ao = {}
    for k in ad.KEYS:
        a = pack(addons[k])
        a["o"] = next(iter(origins[k])) if len(origins[k]) == 1 else "mixed"
        a["s"] = ad.settings_values()[k]
        ao[k] = a
    return {"ok": True, "n": len(ds_), "ids": [d.id for d in ds_], "fields": fields, "addons": ao,
            "reviewed": reviewed, "names": names[:6]}


def _save_item(d0, item: dict, pk: str, prev: dict, edited: bool, reviewed=None) -> bool:
    """Uložit upravenou rozpracovanou úlohu (Upravit vybrané) – poznámky se přepočítají."""
    meta = get_preset(pk)[1] if pk else None
    with _tx() as db:
        d2 = db.query(models.PrepItem).filter(models.PrepItem.id == d0.id).first()
        if d2 is None or d2.status != "draft":
            return False
        d2.payload, d2.out_name, d2.updated_at = json.dumps(item, ensure_ascii=False), _out_name_of(item)[0], _now()
        d2.notes = json.dumps(draft_notes(item, pk, meta, None, bool(prev.get("rules_on")), prev.get("variant") or "main",
                                          prev, manual=True if edited else None, reviewed=reviewed), ensure_ascii=False)
    return True


def _multi_one(did: int, o: dict) -> tuple:
    """Upravit vybrané pro jednu rozpracovanou úlohu: nejdřív preset (přestavba jako v editoru – stopy podle
    pravidel), pak výběr stop (podle pravidel / přesně jako HandBrake), pak ostatní pole a doplňky, nakonec
    „zkontrolováno“. → (změněno, [přeskočená pole], chyba)"""
    d0 = next(iter(_drafts_by_ids([did])), None)
    if d0 is None:
        return False, [], "not_found"
    changed = False
    rm = None if "rules" not in o else ("hb" if o["rules"] == "hb" else "")
    pk = o.get("preset")
    if pk and pk != (d0.preset_key or ""):
        r = draft_rebuild(did, preset_key=pk, reviewed=None, why={"key": pk, "reason": "chosen", "verify": False},
                          rules_mode=rm)
        if not r.get("ok"):
            return False, [], r.get("error") or "failed"
        changed = True
    elif rm is not None:
        if not _rules_again(d0, rm):
            return False, [], "failed"
        changed = True
    rest = {k: v for k, v in o.items() if k not in ("preset", "rules", "reviewed")}
    skipped = []
    if rest:
        d1, row, _data = _read_draft(did)
        if d1 is None or row is None or d1.status != "draft":
            return changed, [], "queued" if d1 is not None else "not_found"
        item = json.loads(d1.payload or "{}")
        pk1 = d1.preset_key or ""
        old_sig = json.dumps([item.get("Task"), item.get("HBCluster")], sort_keys=True)
        t = copy.deepcopy(item.get("Task") or {})
        chg, skipped = _opts_task(t, rest)
        item = _apply_edits(item, t, None, "", chg, pk1)
        _addon_opts(item, rest)
        edited = json.dumps([item.get("Task"), item.get("HBCluster")], sort_keys=True) != old_sig
        if edited:
            if not _save_item(d1, item, pk1, _notes(d1), True):
                return changed, skipped, "queued"
            changed = True
    if o.get("reviewed"):
        draft_reviewed(did)
        changed = True
    return changed, skipped, ""


def group_remember(show, season, o: dict) -> dict:
    """Zapamatovat pole Upravit vybrané pro sérii (season číslo) nebo celý seriál (None) – díly načtené později je
    dostanou hned (2.16.0-dev.17, N1). Změněná pole přepíší dřívější, ostatní zapamatovaná zůstanou; „podle pravidel“
    a doplněk „podle presetu / Nastavení“ zapamatovanou hodnotu smažou. Preset se zapíše i jako preset série."""
    k = series_key({"show": show})
    if not k:
        return {"ok": False, "error": "bad_show"}
    sk = "*" if season in (None, "", "*") else str(int(season))
    go = {kk: {s2: dict(v) for s2, v in (m or {}).items()} for kk, m in (getattr(mc.AppState, "prep_group_opts", {}) or {}).items()}
    cur = dict((go.get(k) or {}).get(sk) or {})
    cur.update(pr.sanitize_job_opts(o))
    go.setdefault(k, {})[sk] = cur
    mc.AppState.prep_group_opts = pr.sanitize_group_opts(go)
    if o.get("preset"):
        # jako preset série (záhlaví série v Přípravě, Preset dílů u disku): série je zkontrolovaná (dev.15, P7)
        set_series_preset(show, None if sk == "*" else int(sk), o["preset"], apply=False)
    mc.save_manager_config()
    return {"ok": True, "opts": ((mc.AppState.prep_group_opts.get(k) or {}).get(sk) or {})}


def group_forget(show, season) -> dict:
    """Zapomenout zapamatované nastavení dílů (úlohy zůstanou, jak jsou; nové díly dostanou výchozí hodnoty)."""
    k = series_key({"show": show})
    sk = "*" if season in (None, "", "*") else str(int(season))
    go = {kk: dict(m) for kk, m in (getattr(mc.AppState, "prep_group_opts", {}) or {}).items()}
    m = go.get(k) or {}
    had = m.pop(sk, None)
    if m:
        go[k] = m
    else:
        go.pop(k, None)
    mc.AppState.prep_group_opts = pr.sanitize_group_opts(go)
    mc.save_manager_config()
    prep.ENGINE.bump()
    return {"ok": True, "removed": bool(had)}


def multi_apply(draft_ids, opts: dict, remember: dict = None) -> dict:
    """Upravit vybrané (2.16.0-dev.17, N1): uloží jen pole, na která uživatel sáhl, u každé vybrané rozpracované
    úlohy. remember = {"show", "season"} – totéž zapamatovat pro díly načtené později. → {"ok", "done", "skipped"}"""
    o = pr.sanitize_job_opts(opts)
    ids = [int(i) for i in (draft_ids or []) if str(i).isdigit()][:MULTI_MAX]
    if not o:
        return {"ok": False, "error": "no_changes"}
    if o.get("preset") and get_preset(o["preset"])[0] is None:
        return {"ok": False, "error": "preset_not_found"}
    res = {"ok": True, "done": 0, "skipped": []}
    _task_total(len(ids))
    with batch():
        for did in ids:
            _tick()
            ch, sk, err = _multi_one(did, o)
            if err:
                res["skipped"].append({"draft": did, "why": err})
            elif sk:
                res["skipped"].extend({"draft": did, "why": w} for w in sk)
            if ch:
                res["done"] += 1
    if isinstance(remember, dict) and str(remember.get("show") or "").strip():
        res["remembered"] = group_remember(remember.get("show"), remember.get("season"), o).get("ok", False)
    prep.ENGINE.bump()
    if res["done"]:
        names = [mc.T(_ME_LABELS.get(k, k)) for k in o if k in _ME_LABELS]
        mc.append_manager_log(mc.T("prep_log_multi", res["done"], ", ".join(names)))
    return res


_ME_LABELS = {"preset": "me_f_preset", "quality": "me_f_quality", "enc_preset": "me_f_enc_preset", "deint": "me_f_deint",
              "denoise": "me_f_denoise", "deband": "me_f_deband", "sharpen": "me_f_sharpen", "crop": "me_f_crop", "maxres": "me_f_maxres",
              "rules": "me_f_rules", "ad_lpcm": "ed_addon_lpcm", "ad_dts": "ed_addon_dts", "ad_forced": "ed_addon_forced",
              "ad_clean": "ed_addon_clean", "reviewed": "me_f_reviewed"}


# ------------------------------------------------------------------------------ Převést znovu u disku se seriálem (N1)
def titles_again(sid: int, keys) -> dict:
    """Převést znovu vybrané díly a bonusy disku: každý dostane novou rozpracovanou úlohu (i když už je ve frontě
    nebo převedený) se zapamatovaným nastavením série. Titul s rozpracovanou úlohou se přeskočí („už připraveno“)."""
    row, data, cls = _load_titles_ctx(sid)
    if row is None:
        return {"ok": False, "error": "not_found"}
    if cls is None:
        return {"ok": False, "error": "not_ready"}
    sel = sel_of(row)
    by_key = cls.get("by_key") or {}
    hbres = data.get("hb") or {}
    res = {"ok": True, "done": 0, "skipped": []}
    want = []
    for k in [str(x)[:40] for x in (keys or [])][:200]:
        if k not in cls["titles"]:
            res["skipped"].append({"key": k, "why": "not_found"})
            continue
        role = title_role(cls, k, sel)
        if role not in ("episode", "extra", "cut"):
            res["skipped"].append({"key": k, "why": "main"})
            continue
        if not is_on(cls, sel, k):             # odebraný titul se zase zaškrtne
            _sel_write(row.id, lambda s2, _k=k: s2.setdefault("t", {}).setdefault(_k, {}).update({"on": True}))
            sel = sel_of(row)
        hb = (by_key.get(k) or {}).get("hb")
        if not hb or str(int(hb)) not in (hbres.get("titles") or {}):
            if hb:
                want.append((int(hb), k))
            res["skipped"].append({"key": k, "why": "scanning"})
            continue
        try:
            if _create_title_draft(row, data, cls, sel, k, role, again=True):
                res["done"] += 1
            else:
                res["skipped"].append({"key": k, "why": "exists"})
        except ValueError as e:
            res["skipped"].append({"key": k, "why": str(e)[:40]})
    if want:
        prep.ENGINE.request_titles(row.id, want)
    if res["done"]:
        _sync_out_dirs(film_sid_of(row))
    prep.ENGINE.bump()
    return res


# ------------------------------------------------------------------------------ další varianta v editoru (N2)
def draft_fork(draft_id: int) -> dict:
    """Editor jako HandBrake (2.16.0-dev.17, N2): po Do fronty zůstane okno otevřené – první další změna připraví
    novou rozpracovanou úlohu ze stejných hodnot (odeslaná úloha ve frontě se nemění)."""
    d, row, data = _read_draft(draft_id)
    if d is None or row is None:
        return {"ok": False, "error": "not_found"}
    if d.status != "queued":
        return {"ok": False, "error": "not_queued"}
    item = json.loads(d.payload or "{}")
    hbo = item.get("HBCluster") or {}
    hbo.pop("src_vkbps", None)
    hbo.pop("src_title", None)
    notes = dict(_notes(d))
    notes["fork_of"] = int(d.id)
    notes["reviewed"] = True                 # uživatel úlohu prošel v editoru
    for k in ("manual", "trial", "trial_used"):
        notes.pop(k, None)
    srt = _srt_files(row)
    with _draft_lock, _tx() as db:
        d2 = _insert_draft(db, row, int(d.title or 1), d.preset_key or "", item, notes)
        extra = _draft_extra(row, data, d2, srt)
        did = d2.id
    prep.ENGINE.bump()
    return model(item, d.preset_key or "", "draft", did, extra=extra)


def draft_discard(draft_id: int) -> dict:
    """Zahodit změněnou variantu, která se do fronty neposlala (zavření editoru – N2). Jen varianta vzniklá
    v editoru po Do fronty (fork_of) nebo nová úloha z Převést znovu (again, 2.18.0-dev.3); titul disku zůstane zaškrtnutý a odeslaná úloha beze změny."""
    with _tx() as db:
        d = db.query(models.PrepItem).filter(models.PrepItem.id == int(draft_id)).first()
        if d is None or d.status != "draft":
            return {"ok": False, "error": "not_found"}
        if not (_notes(d).get("fork_of") or _notes(d).get("again")):
            return {"ok": False, "error": "not_fork"}
        db.delete(d)
    prep.ENGINE.bump()
    return {"ok": True}


# ------------------------------------------------------------------------------ hromadné úpravy (B2) a seriály (B5)
BULK_ACTIONS = ("preset", "rf", "rules", "add1080", "rename", "queue", "reviewed", "unsend")


def _source_drafts(source_ids) -> dict:
    db = SessionLocal()
    try:
        out = {}
        for d in db.query(models.PrepItem).filter(models.PrepItem.source_id.in_([int(i) for i in source_ids]),
                                                  models.PrepItem.status == "draft").order_by(models.PrepItem.id).all():
            out.setdefault(int(d.source_id), []).append(d)
        db.expunge_all()
        return out
    finally:
        db.close()


def bulk(action: str, source_ids=(), value=None, draft_ids=(), value_why: dict = None) -> dict:
    """Hromadná úprava vybraných zdrojů (lišta výběru v Nových úlohách). → {"ok", "done", "skipped": [...], ...}
    Od 2.17.0-dev.4 bez náhledu pro editor u každé úlohy a s jedním obnovením seznamu na konci (batch); na pozadí
    s průběhem ji spouští task_start."""
    with batch():
        return _bulk_impl(action, source_ids, value, draft_ids, value_why)


def _bulk_impl(action: str, source_ids=(), value=None, draft_ids=(), value_why: dict = None) -> dict:
    if action not in BULK_ACTIONS:
        return {"ok": False, "error": "bad_action"}
    sids = [int(i) for i in (source_ids or []) if str(i).isdigit()][:2000]
    res = {"ok": True, "done": 0, "skipped": []}
    if action == "queue":
        # value "warn" (2.16.0-dev.31) = druhé kliknutí po varování (výsledek už v Outputs, stejný název ve frontě) – jako
        # „Odeslat i tak“ v editoru; zahrnuje i „force“ (uživatel řádek viděl a potvrdil)
        return _bulk_queue([int(i) for i in (draft_ids or []) if str(i).isdigit()][:2000], res,
                           force_review=str(value or "") in ("force", "warn"), force_warn=str(value or "") == "warn")
    if action == "unsend":                                       # nečekat s odesláním na změření zrna (2.20.0-dev.1)
        for i in [int(i) for i in (draft_ids or []) if str(i).isdigit()][:2000]:
            send_mark(i, None)
            res["done"] += 1
        prep.ENGINE.bump()
        return res
    if action == "add1080":
        _task_total(len(sids))
        for sid in sids:
            _tick()
            r = add_1080p_version(sid)
            if r.get("ok"):
                res["done"] += 1
            else:
                res["skipped"].append({"source": sid, "why": r.get("error")})
        return res
    by_src = _source_drafts(sids)
    if action in ("preset", "rf"):
        for sid in sids:
            ds_ = by_src.get(sid) or []
            films = [d for d in ds_ if (_notes(d).get("variant") or "main") != "extra"]
            by_src[sid] = films or ds_
    # vybrané jednotlivé úlohy (2.16.0-dev.11): i bonusy a díly seriálu, i bez vybraného zdroje
    dids = [int(i) for i in (draft_ids or []) if str(i).isdigit()][:2000]
    if dids and action in ("preset", "rf", "rules", "reviewed"):
        for d in _drafts_by_ids(dids):
            lst = by_src.setdefault(int(d.source_id), [])
            if all(x.id != d.id for x in lst):
                lst.append(d)
            if int(d.source_id) not in sids:
                sids.append(int(d.source_id))
    _task_total(sum(len(by_src.get(sid) or []) for sid in sids))
    if action == "preset":
        pk = str(value or "")
        if pk and get_preset(pk)[0] is None:
            return {"ok": False, "error": "preset_not_found"}
        why = value_why if isinstance(value_why, dict) else {"key": pk, "reason": "chosen", "verify": False}
        for sid in sids:
            for d in by_src.get(sid) or []:
                _tick()
                r = draft_rebuild(d.id, preset_key=pk, reviewed=True if pk else None, why=why if pk else None)
                if r.get("ok"):
                    res["done"] += 1
                else:
                    res["skipped"].append({"draft": d.id, "why": r.get("error")})
        return res
    if action == "rf":
        try:
            q = float(value)
        except (TypeError, ValueError):
            return {"ok": False, "error": "bad_value"}
        if not 0 <= q <= 70:
            return {"ok": False, "error": "bad_value"}
        for sid in sids:
            for d in by_src.get(sid) or []:
                _tick()
                t = (json.loads(d.payload or "{}").get("Task")) or {}
                if int(t.get("VideoEncodeRateType") or 2) != jb.RATE_CQ:
                    res["skipped"].append({"draft": d.id, "why": "bitrate"})
                    continue
                t["Quality"] = q
                r = draft_update(d.id, t, changed="quality")
                res["done"] += 1 if r.get("ok") else 0
        return res
    if action == "rules":
        for sid in sids:
            ds_ = sorted(by_src.get(sid) or [], key=lambda x: 0 if (_notes(x).get("variant") or "main") == "main" else 1)
            for d in ds_:
                _tick()
                r = _rules_again(d)
                if r:
                    res["done"] += 1
                else:
                    res["skipped"].append({"draft": d.id, "why": "failed"})
        return res
    if action == "rename":
        films = set()
        for sid in sids:
            for d in by_src.get(sid) or []:
                _tick()
                if _rename_by_template(d):
                    res["done"] += 1
            r0 = _row_by_id(sid)
            if r0 is not None:
                films.add(film_sid_of(r0))
        for fs in films:                     # složky filmů s bonusy podle aktuální šablony (2.16.0-dev.5)
            _sync_out_dirs(fs)
        return res
    if action == "reviewed":
        for sid in sids:
            for d in by_src.get(sid) or []:
                _tick()
                draft_reviewed(d.id)
                res["done"] += 1
        return res
    return res


def _rules_again(d, mode: str = "") -> bool:
    """Pravidla stop znovu: stopy se vyberou podle aktuálních pravidel a presetu, ostatní úpravy úlohy zůstanou.
    mode "hb" (2.16.0-dev.17, Upravit vybrané): stopy přesně jako HandBrake – bez pravidel HB Clusteru."""
    d0, row, data = _read_draft(d.id)
    if d0 is None or row is None or d0.status != "draft":
        return False
    prev = _notes(d0)
    variant = prev.get("variant") or "main"
    old_item = json.loads(d0.payload or "{}")
    try:
        fresh, _pk, _, rules_on = _build_draft_item(row, data, int(d0.title or 1), d0.preset_key or "",
                                                    out_name=_out_name_of(old_item)[0],
                                                    variant=variant,
                                                    base_task=_base_task_of(row.id, prev.get("key") or "") if variant == "1080p" else None,
                                                    tinfo=_tinfo_from(row, prev, old_item), base_kind=_kind_of(prev),
                                                    rules_mode="hb" if mode == "hb" else "", group=False)
    except ValueError:
        return False
    item = json.loads(d0.payload or "{}")
    t = item.get("Task") or {}
    t["AudioTracks"] = fresh["Task"].get("AudioTracks") or []
    t["SubtitleTracks"] = fresh["Task"].get("SubtitleTracks") or []
    # údaje o pravidlech (počet záložních AC3, odkud pravidla, přesně jako HandBrake) podle nového výběru stop
    hbo = item.setdefault("HBCluster", {})
    fh = fresh.get("HBCluster") or {}
    for k in RULES_HBC_KEYS:
        if k in fh:
            hbo[k] = copy.deepcopy(fh[k])
        else:
            hbo.pop(k, None)
    meta = get_preset(d0.preset_key)[1] if d0.preset_key else None
    with _tx() as db:
        d2 = db.query(models.PrepItem).filter(models.PrepItem.id == d0.id).first()
        if d2 is None or d2.status != "draft":
            return False
        d2.payload, d2.updated_at = json.dumps(item, ensure_ascii=False), _now()
        d2.notes = json.dumps(draft_notes(item, d0.preset_key or "", meta, None, rules_on, variant, prev), ensure_ascii=False)
    prep.ENGINE.bump()
    return True


def _rename_by_template(d) -> bool:
    d0, row, data = _read_draft(d.id)
    if d0 is None or row is None or d0.status != "draft":
        return False
    item = json.loads(d0.payload or "{}")
    nt = _notes(d0)
    variant = nt.get("variant") or "main"
    if variant == "episode":                   # díl seriálu na disku (2.16.0-dev.11)
        stem = episode_stem(nt.get("episode") or {})
    elif variant == "extra":                   # bonus má název zvolený v seznamu titulů (2.16.0-dev.5)
        stem = pr.safe_part(((nt.get("extra") or {}).get("stem")) or ((nt.get("extra") or {}).get("name"))
                            or default_extra_name(d0.title)) or "Bonus"
    else:
        preset = get_preset(d0.preset_key)[0] if d0.preset_key else (get_preset(DISPLAY_PRESET)[0] or {})
        stem = _out_stem(row, item.get("SourceTitleInfo") or {}, item.get("Task") or {}, preset or {}, d0.preset_key or "",
                         variant, str(nt.get("edition") or ""), film_row_of(row))
    r = draft_update(d0.id, item.get("Task") or {}, out_name=stem, manual=False)
    return bool(r.get("ok"))


def _bulk_queue(draft_ids, res, force_review: bool = False, force_warn: bool = False) -> dict:
    """Do fronty (N úloh): jen úlohy ve stavu Připraveno, v pořadí z tabulky. Úloha s varováním (stejný název…) nebo
    chybou se přeskočí – vyřešit ji jde v editoru. force_review (2.16.0-dev.15, R13 – „Přesto do fronty“): úlohy
    Zkontrolovat s mírnými důvody (chybí jazyk, ověřit preset, prokládání…) se označí jako zkontrolované a odešlou se;
    vážné důvody (bez presetu, víc verzí filmu…) ne a dvě vydání jednoho filmu v dávce taky ne – druhé dostane důvod, který uživatel ještě
    neviděl (2.19.0-dev.7). force_warn (2.16.0-dev.31): varování (stejný název v Outputs
    nebo ve frontě…) projdou – druhé kliknutí v řádku; chyby nikdy. Přeskočená úloha jen s varováním má warn: True,
    web podle toho nabídne druhé kliknutí."""
    idx = prep.job_source_index()
    db = SessionLocal()
    try:
        items = {d.id: d for d in db.query(models.PrepItem).filter(models.PrepItem.id.in_(draft_ids)).all()}
        srcs = {r.id: r for r in db.query(models.PrepSource).filter(
            models.PrepSource.id.in_({d.source_id for d in items.values()})).all()}
        sctx = prep.series_ctx_all(db)
        db.expunge_all()
    finally:
        db.close()
    res["jobs"] = []
    # filmy (a jejich verze) před bonusy – v pořadí tabulky (2.16.0-dev.5)
    order = sorted(draft_ids, key=lambda i: 1 if items.get(i) is not None and _notes(items[i]).get("variant") == "extra" else 0)
    t_reasons, sent_films = {}, {}
    logged = []
    _task_total(len(order))
    for did in order:
        _tick()
        d = items.get(did)
        if d is None or d.status != "draft":
            res["skipped"].append({"draft": did, "why": "not_found"})
            continue
        row = srcs.get(d.source_id)
        if row is None:
            res["skipped"].append({"draft": did, "why": "not_found"})
            continue
        if row.id not in t_reasons:          # víc verzí filmu, díly na disku: celý zdroj Zkontrolovat
            t_reasons[row.id] = source_title_reasons(row)
        if t_reasons[row.id]:
            res["skipped"].append({"draft": did, "why": "review", "reasons": t_reasons[row.id]})
            continue
        mk, film = prep.job_marks_for(row.rel_path, idx, row.size_bytes), prep.film_of(row.rel_path, row.name, row.kind)
        key = prep.film_key(film) if (_notes(d).get("variant") or "main") == "main" else ()
        twin = next((sent_films[x] for x in prep.film_keys(key) if x in sent_films), None)       # stejný film už odešel touhle dávkou
        els = {"code": "film_queued", "job": twin} if twin is not None else None if mk.get("queued") else prep.film_elsewhere(film, mk, idx)
        hold = prep_grain.holds(row, _notes(d), d.preset_key or "", int(d.title or 1))
        dv = prep.draft_view({"id": d.id, "title": d.title, "preset_key": d.preset_key, "notes": _notes(d)}, mk, sctx.get(d.id, ""), els, hold,
                             prep.cut_of(prep._jdict(row.info), d.title))
        if dv["k"] != "ready" and force_review and twin is None and not any(r["code"] in prep.HARD_REVIEW for r in dv["reasons"]):
            draft_reviewed(did)
            dv["k"] = "ready"
        if dv["k"] != "ready":
            res["skipped"].append({"draft": did, "why": "review", "reasons": dv["reasons"]})
            continue
        if hold:                                  # preset teprve vybere měření zrna – odejde sama, až bude (2.20.0-dev.1)
            send_mark(did, {"t": int(time.time()), "force": force_warn})
            res["waiting"] = res.get("waiting", 0) + 1
            if key:
                sent_films[key] = 0
            continue
        r = draft_queue(did, force=force_warn, log=False)
        if r.get("ok"):
            res["done"] += 1
            res["jobs"].append(r["job_id"])
            logged.append((r["job_id"], r.get("name") or row.name))
            if key:
                sent_films[key] = r["job_id"]    # stejný film z jiného zdroje ve stejné dávce: podruhé už ne (2.19.0-dev.4)
        else:
            chs = [c for c in r.get("checks") or [] if c.get("level") in ("warn", "error")]
            res["skipped"].append({"draft": did, "why": r.get("error"), "checks": [c.get("code") for c in chs],
                                   "warn": bool(chs) and all(c.get("level") == "warn" for c in chs)})
    mc.log_user_job_action("prep_log_queued_n", logged)     # jeden řádek za celé Do fronty (P32)
    if res.get("waiting"):
        prep.ENGINE.bump()
        prep_grain.trigger()
    return res


def _series_ok_write(k: str, sk: str, all_=None, lang: str = None):
    """Potvrzení série (2.16.0-dev.15, R4 / P7) v Nastavení Manageru: all = sérii uživatel prošel (preset série),
    lang = chybějící jazyk potvrzený pro celou sérii. all=False smaže „prošel“ (preset série zrušen)."""
    so = {kk: {s2: dict(e) for s2, e in vv.items()} for kk, vv in (getattr(mc.AppState, "prep_series_ok", {}) or {}).items()}
    m = so.setdefault(k, {})
    e = dict(m.get(sk) or {"all": False, "langs": []})
    if all_ is not None:
        e["all"] = bool(all_)
    if lang:
        e["langs"] = sorted(set(e.get("langs") or []) | {str(lang).lower()[:8]})
    if e.get("all") or e.get("langs"):
        m[sk] = e
    else:
        m.pop(sk, None)
    if sk == "*" and all_:
        for s2 in list(m):                   # celý seriál: potvrzení jednotlivých sérií pod ním
            if s2 != "*":
                m[s2] = {"all": True, "langs": m[s2].get("langs") or []}
    if not m:
        so.pop(k, None)
    mc.AppState.prep_series_ok = mc.sanitize_series_ok(so)


def _series_sids(k: str, sk: str) -> list:
    """Zdroje seznamu, které patří k seriálu / sérii: díly ze souborů podle názvu, disky se seriálem podle údajů disku."""
    db = SessionLocal()
    try:
        rows = db.query(models.PrepSource).all()
        db.expunge_all()
    finally:
        db.close()
    sids = []
    for r in rows:
        grp = prep.series_group_of(prep.film_of(r.rel_path, r.name, r.kind), prep._tsum_series(r))
        if grp and grp[0] == k and (sk == "*" or str(grp[1]) == sk):
            sids.append(int(r.id))
    return sids


def set_series_preset(*args, **kw) -> dict:
    """Viz _set_series_preset_impl; přestavba dílů bez náhledu pro editor a s jedním obnovením seznamu (2.17.0-dev.4)."""
    with batch():
        return _set_series_preset_impl(*args, **kw)


def _set_series_preset_impl(show: str, season, preset_key: str, apply: bool = True) -> dict:
    """Preset pro celý seriál (season None) nebo jednu sérii; zapamatuje se pro další díly a použije se na rozpracované
    úlohy dílů v seznamu. 2.16.0-dev.15 (P7): zvolený preset = série zkontrolovaná – díly načtené později jsou rovnou
    Připraveno (kromě dílu, kterému chybí jazyk, který ostatní díly mají – R4). Zrušený preset (R11) se zapomene
    a rozpracované díly dostanou zase výchozí preset. preset_key „auto“ = Doporučený (2.20.0-dev.16): totéž a vrátí se i díly, kterým uživatel
    změnil preset nebo nastavení; u celého seriálu i presety jednotlivých sérií, u disku i jeho Preset dílů."""
    k = re.sub(r"[\W_]+", " ", str(show or "").lower()).strip()[:200]
    if not k:
        return {"ok": False, "error": "bad_show"}
    rec = preset_key == "auto"
    pk = "" if rec else str(preset_key or "")
    if pk and get_preset(pk)[0] is None:
        return {"ok": False, "error": "preset_not_found"}
    sp = dict(getattr(mc.AppState, "prep_series_presets", {}) or {})
    m = dict(sp.get(k) or {})
    sk = "*" if season in (None, "", "*") else str(int(season))
    had = any(m.get(x) not in (None, "auto") for x in (sk, "*"))
    if pk:
        m[sk] = pk
    else:
        m.pop(sk, None)
        if m.get("*"):
            m[sk] = "auto"                   # celý seriál svůj preset má, tahle série ho nechce
    if sk == "*" and (pk or rec):
        m = {"*": pk} if pk else {}          # celý seriál přepíše presety jednotlivých sérií
    if not m.get("*"):
        m = {a: x for a, x in m.items() if x != "auto"}
    sp[k] = m
    if not m:
        sp.pop(k, None)
    mc.AppState.prep_series_presets = mc.sanitize_series_presets(sp)
    _series_ok_write(k, sk, all_=bool(pk))
    # zapamatované nastavení dílů (2.16.0-dev.17): preset série zvolený jinde (záhlaví série, Preset dílů u disku)
    # platí i pro díly načtené později – zapamatovaný preset se srovná
    go = {kk: {s2: dict(v) for s2, v in (m or {}).items()} for kk, m in (getattr(mc.AppState, "prep_group_opts", {}) or {}).items()}
    ge = [x for s2, x in (go.get(k) or {}).items() if s2 == sk or rec and sk == "*"]
    if any(pk or "preset" in x for x in ge):
        for x in ge:
            if pk:
                x["preset"] = pk
            else:
                x.pop("preset", None)
        mc.AppState.prep_group_opts = pr.sanitize_group_opts(go)
    mc.save_manager_config()
    n = 0
    if apply and pk:
        sids = _series_sids(k, sk)
        if sids:
            why = {"key": pk, "reason": "series", "verify": False, "season": None if sk == "*" else int(sk)}
            n = bulk("preset", sids, pk, value_why=why).get("done", 0)
    elif apply and (had or rec):
        # R11: zpět na výchozí – rozpracované díly (dosud s presetem série) dostanou výchozí preset podle tabulky
        for sid in _series_sids(k, sk):
            row = _row_by_id(sid)
            if rec and ((sel_of(row) if row is not None else {}).get("series") or {}).get("preset"):
                _sel_write(sid, lambda s2: (s2.get("series") or {}).pop("preset", None))
            for d in (_source_drafts([sid]).get(sid) or []):
                x = _notes(d)
                if (x.get("variant") or "main") in ("main", "episode") and ((x.get("default") or {}).get("reason") == "series" or rec and recommended(row, x, d.preset_key or "")):
                    if draft_rebuild(d.id, preset_key="", reviewed=None if rec else False).get("ok"):
                        n += 1
    return {"ok": True, "applied": n, "presets": mc.AppState.prep_series_presets.get(k, {})}


def series_confirm(show: str, season, lang: str = "") -> dict:
    """„Potvrdit sérii“ (2.16.0-dev.15, R4): chybějící jazyk je u celé série v pořádku – potvrzení se uloží u série
    (platí i pro díly načtené později) a rozpracované díly, kterým chybí, jsou Připraveno. Díl, kterému chybí jazyk,
    který ostatní díly mají, zůstane Zkontrolovat (potvrzení série se na něj nevztahuje)."""
    k = re.sub(r"[\W_]+", " ", str(show or "").lower()).strip()[:200]
    if not k:
        return {"ok": False, "error": "bad_show"}
    lg = str(lang or "").strip().lower()[:8] or (_rules_now()["langs"] or [""])[0]
    if not re.match(r"^[a-z]{2,3}$", lg or ""):
        return {"ok": False, "error": "bad_lang"}
    sk = "*" if season in (None, "", "*") else str(int(season))
    _series_ok_write(k, sk, lang=lg)
    mc.save_manager_config()
    prep.ENGINE.bump()
    return {"ok": True, "lang": lg, "sources": len(_series_sids(k, sk))}


def forget_orphans():
    """Zdroje odebrané ze seznamu: jejich rozpracované úlohy pryč (odeslané zůstanou jako záznam)."""
    with _tx() as db:
        live = {r[0] for r in db.query(models.PrepSource.id).all()}
        gone = [i for i, sid in db.query(models.PrepItem.id, models.PrepItem.source_id)
                .filter(models.PrepItem.status == "draft").all() if sid not in live]
        if gone:
            db.query(models.PrepItem).filter(models.PrepItem.id.in_(gone)).delete(synchronize_session=False)


# ==============================================================================
# Úprava čekající úlohy (Fronta → Upravit)
# ==============================================================================
# 2.16.0-dev.31: i zastavená a chybná úloha – kdo převod zastaví, často ho chce právě upravit (Velká zkouška 18. 12.).
# Uložení stav nemění: zastavená zůstane zastavená, dokud uživatel nedá Znovu do fronty.
EDITABLE_JOB_STATUSES = ("WAITING", "PAUSED", "CANCELLED", "ERROR")
# Dokončené → Upravit jako novou (2.16.0-dev.7): editor nad kopií hotové / chybové / zrušené úlohy; původní úloha
# se nemění (nezamyká se), „Do fronty“ přidá novou úlohu s novým číslem
COPY_JOB_STATUSES = ("COMPLETED", "ERROR", "CANCELLED")
_copy_sessions = {}                       # token → {"job": číslo původní úlohy, "until": čas}


def is_locked(job_id: int) -> bool:
    with _lock:
        lk = _edit_locks.get(int(job_id))
        if lk is None:
            return False
        if lk["until"] < time.time():
            _edit_locks.pop(int(job_id), None)
            return False
        return True


def locked_ids() -> set:
    now = time.time()
    with _lock:
        for k in [k for k, v in _edit_locks.items() if v["until"] < now]:
            _edit_locks.pop(k, None)
        return set(_edit_locks.keys())


def _read_job(job_id):
    db = SessionLocal()
    try:
        return db.query(models.Job).filter(models.Job.id == int(job_id)).first()
    finally:
        db.close()


def _is_rebuilt(rebuilt_item) -> bool:
    return isinstance(rebuilt_item, dict) and isinstance(rebuilt_item.get("Task"), dict)


def _job_base_item(j, rebuilt: bool = False, preset_key: str = "", out_name=None) -> dict:
    """Položka úlohy ve frontě; po volbě jiného presetu (job_rebuild, zatím neuložená) nastavení z nového presetu –
    zdroj, titul a údaje o titulu zůstávají z úlohy.
    S7 (2.16.0-dev.16, AUD-4.1): položku po změně presetu sestaví znovu Manager (stejně jako job_rebuild) – prohlížeč
    posílá rebuilt_item jen jako znamení „preset se změnil“. Dřív se celá úloha z prohlížeče brala jako důvěryhodný
    základ, takže šlo obejít seznam upravitelných polí i kontrolu cesty titulů ze souboru (libovolná cesta na workeru)."""
    item = copy.deepcopy(j.hb_json_payload or {})
    if rebuilt and preset_key and isinstance(item.get("Task"), dict):
        rb, _meta = _rebuild_item(j, preset_key, out_name)
        if rb is not None and isinstance(rb.get("Task"), dict):
            old_t = item["Task"]
            item["Task"] = {**rb["Task"], "Source": old_t.get("Source"), "Title": old_t.get("Title")}
            # volba HDR v úloze před změnou presetu – hdr_mark v _apply_edits pozná, že ji nový preset změnil (2.16.0-dev.30)
            if "PasshtruHDRDynamicMetadata" in old_t:
                item["Task"]["PasshtruHDRDynamicMetadata"] = old_t["PasshtruHDRDynamicMetadata"]
            else:
                item["Task"].pop("PasshtruHDRDynamicMetadata", None)
            item["SelectedPresetKey"] = rb.get("SelectedPresetKey") or item.get("SelectedPresetKey")
    return item


def _rebuild_item(j, preset_key: str, out_name=None):
    """Úloha sestavená znovu z údajů o titulu ve frontě (SourceTitleInfo) a presetu. → (položka, meta) / (None, None)."""
    item = copy.deepcopy(j.hb_json_payload or {})
    preset, meta = get_preset(preset_key)
    if preset is None:
        return None, None
    sti = item.get("SourceTitleInfo") or {}
    old = item.get("Task") or {}
    stem, _ = _out_name_of(item)
    # ručně přepsaný název výstupu v okně editoru zůstane i po změně presetu (2.16.0-dev.15, AUD-4.6)
    if out_name is not None and str(out_name).strip():
        stem = safe_out_name(out_name)
    cont = hc.container_from_fileformat(preset.get("FileFormat"))
    old_dest = str(old.get("Destination") or "")
    sep = "\\" if "\\" in old_dest else "/"
    dest_dir = os.path.dirname(old_dest.replace("\\", "/")).replace("/", sep) if old_dest else ""
    dest = (dest_dir + sep + stem + cont["ext"]) if dest_dir else os.path.join(mc.get_manager_outputs_dir(), stem + cont["ext"])
    task = jb.build_task(sti, preset, source=old.get("Source") or "", destination=dest,
                         encoder_lists=_encoder_lists_for(str(preset.get("VideoEncoder") or "")),
                         interlace_auto=bool(getattr(mc.AppState, "prep_interlace_auto", False)), deint=deint_settings())
    task["Title"], task["Angle"] = old.get("Title", task["Title"]), old.get("Angle", 1)
    item["Task"] = task
    item["SelectedPresetKey"] = meta["name"]
    _set_preset_ref(item, preset_key, meta)
    return item, meta


def job_open(job_id: int, force: bool = False, assign_lock=None) -> dict:
    """Otevřít čekající úlohu v editoru. Stav a zámek se ověří pod assign_lock (main.job_assignment_lock – souběh
    s přidělením úlohy workeru), jen krátce; náhled příkazu se počítá až mimo něj."""
    with (assign_lock if assign_lock is not None else nullcontext()):
        j = _read_job(job_id)
        if j is None:
            return {"ok": False, "error": "not_found"}
        if j.status not in EDITABLE_JOB_STATUSES:
            return {"ok": False, "error": "not_waiting", "status": j.status}
        item = copy.deepcopy(j.hb_json_payload or {})
        if not isinstance(item.get("Task"), dict) or not isinstance(item.get("SourceTitleInfo"), dict):
            return {"ok": False, "error": "unsupported_format"}
        with _lock:
            lk = _edit_locks.get(j.id)
            if lk and lk["until"] >= time.time() and not force:
                return {"ok": False, "error": "editing_elsewhere"}
            token = uuid.uuid4().hex
            _edit_locks[j.id] = {"token": token, "until": time.time() + LOCK_TTL_S}
    try:
        pk = ((item.get("HBCluster") or {}).get("preset_key")) or find_preset_by_name(item.get("SelectedPresetKey") or "")
        if pk and get_preset(pk)[0] is None:
            pk = ""
        src = str(item["Task"].get("Source") or "")
        full, _, ok = mc.resolve_input_path_smart(src, mc.get_manager_inputs_dir())
        extra = {"job": {"id": j.id, "status": j.status, "name": j.original_filename, "priority": j.priority},
                 "titles": [], "srt_files": subtitle_files(full) if ok else [], "source_ok": bool(ok),
                 "checks": _job_checks(item, pk, j.id)}
        return model(item, pk, "job", j.id, token, extra)
    except Exception:
        job_close(j.id, token)                       # editor se neotevřel → zámek pustit hned, ne až po vypršení
        raise


def _check_token(job_id: int, token: str, copy_mode: bool = False) -> bool:
    with _lock:
        if copy_mode:
            s_ = _copy_sessions.get(str(token or ""))
            return bool(s_ and s_["job"] == int(job_id) and s_["until"] >= time.time())
        lk = _edit_locks.get(int(job_id))
        return bool(lk and lk["token"] == token and lk["until"] >= time.time())


def _copy_keep(token: str, job_id=None) -> dict:
    """Prodloužit kopii hotové úlohy v editoru. S7 (2.16.0-dev.16, AUD-4.5): jen platná (nevypršelá) kopie téže úlohy."""
    with _lock:
        s_ = _copy_sessions.get(str(token or ""))
        now = time.time()
        if not s_ or s_["until"] < now or (job_id is not None and s_["job"] != int(job_id)):
            return {"ok": False, "error": "lock_lost"}
        s_["until"] = now + LOCK_TTL_S
    return {"ok": True}


def _job_checks(item: dict, preset_key: str, job_id: int) -> list:
    """Kontroly u úpravy čekající úlohy (2.16.0-dev.15, GUI-2.1.6): stejný název ve frontě nebo v Outputs, bez zvuku…
    Úloha z fronty HandBrake GUI preset HB Clusteru mít nemusí a její zdroj může být mimo Inputs Manageru – to nevadí."""
    return [c for c in checks(item, preset_key or "", exclude_job_id=job_id) if c["code"] not in ("no_preset", "source_missing")]


def _job_extra(j, item: dict, preset_key: str, copy_mode: bool) -> dict:
    """Údaje okna editoru, které se s přepočtem nemění (název úlohy, titulky ze souboru u zdroje) + kontroly.
    2.16.0-dev.15 (GUI-2.1.3): přepočet je dřív nevracel a po první úpravě z okna zmizely."""
    full, ok = _job_src(item)
    extra = {"job": {"id": j.id, "status": j.status, "name": j.original_filename, "priority": j.priority},
             "srt_files": subtitle_files(full) if ok else [], "source_ok": ok, "src_b": int(j.src_size_bytes or 0),
             "est_at": ((prep.to_rel(full) if ok else "") or "", int(_num((item.get("Task") or {}).get("Title"), 0) or 0), j.original_filename or "", full or "")}
    if copy_mode:
        extra["checks"] = _copy_checks(item, preset_key, ok, full)
        extra["job"]["copy"] = True
    else:
        extra["checks"] = _job_checks(item, preset_key, j.id)
    return extra


def _copy_checks(item: dict, preset_key: str, src_ok: bool, src_full: str) -> list:
    """Kontroly před „Do fronty“ u kopie hotové úlohy: jako u nové úlohy, jen bez presetu nevadí (úloha má vlastní
    nastavení) a zdroj musí být v Inputs Manageru."""
    out = [c for c in checks(item, preset_key or "", source_abs=src_full if src_ok else "") if c["code"] != "no_preset"]
    if not src_ok and not any(c["code"] == "source_missing" for c in out):
        out.insert(0, {"code": "source_missing", "level": "error"})
    return out


def _job_src(item: dict) -> tuple:
    full, _rel, ok = mc.resolve_input_path_smart(str(((item or {}).get("Task") or {}).get("Source") or ""),
                                                 mc.get_manager_inputs_dir())
    return full, bool(ok and full and os.path.exists(full))


def _job_preset_key(item: dict) -> str:
    pk = ((item.get("HBCluster") or {}).get("preset_key")) or find_preset_by_name(item.get("SelectedPresetKey") or "")
    if pk and get_preset(pk)[0] is None:
        pk = ""
    return pk


def job_copy_open(job_id: int) -> dict:
    """Upravit jako novou: editor nad kopií hotové / chybové / zrušené úlohy (původní se nezamyká ani nemění)."""
    j = _read_job(job_id)
    if j is None:
        return {"ok": False, "error": "not_found"}
    if j.status not in COPY_JOB_STATUSES:
        return {"ok": False, "error": "not_finished", "status": j.status}
    item = copy.deepcopy(j.hb_json_payload or {})
    if not isinstance(item.get("Task"), dict) or not isinstance(item.get("SourceTitleInfo"), dict):
        return {"ok": False, "error": "unsupported_format"}
    ps.refresh_task(item)                         # preset HB Clusteru starší generace → dnešní volby kodéru (2.17.0-dev.9)
    token = uuid.uuid4().hex
    with _lock:
        now = time.time()
        for k in [k for k, v in _copy_sessions.items() if v["until"] < now]:
            _copy_sessions.pop(k, None)
        _copy_sessions[token] = {"job": j.id, "until": now + LOCK_TTL_S}
    pk = _job_preset_key(item)
    full, ok = _job_src(item)
    extra = {"job": {"id": j.id, "status": j.status, "name": j.original_filename, "copy": True},
             "titles": [], "srt_files": subtitle_files(full) if ok else [], "source_ok": ok,
             "checks": _copy_checks(item, pk, ok, full)}
    return model(item, pk, "copy", j.id, token, extra)


def job_copy_close(token: str) -> dict:
    with _lock:
        _copy_sessions.pop(str(token or ""), None)
    return {"ok": True}


def job_copy_queue(job_id: int, token: str, task: dict, out_name=None, dts_mode: str = "", preset_key: str = "",
                   rebuilt_item: dict = None, force: bool = False, addons: dict = None) -> dict:
    """Do fronty z kopie hotové úlohy: nová úloha s novým číslem (stejnou cestou jako import z GUI), původní úloha
    v Dokončených zůstane. Varování (stejný název, soubor už je v Outputs) projdou jen s force (druhé kliknutí)."""
    with _queue_lock:
        # S7 (2.16.0-dev.16, AUD-4.5): token ověřit až pod zámkem a po zařazení ho tamtéž spotřebovat – dva souběžné
        # požadavky dřív prošly kontrolou oba a ve frontě vznikla kopie dvakrát; druhý teď dostane „lock_lost“ (jako dřív
        # požadavek po zařazení)
        if not _check_token(job_id, token, copy_mode=True):
            return {"ok": False, "error": "lock_lost"}
        j = _read_job(job_id)
        if j is None:
            return {"ok": False, "error": "not_found"}
        if j.status not in COPY_JOB_STATUSES:
            return {"ok": False, "error": "not_finished", "status": j.status}
        rebuilt = _is_rebuilt(rebuilt_item)
        base_item = _job_base_item(j, rebuilt, preset_key, out_name)
        ps.refresh_task(base_item)                # jako při otevření – ať k volbám z editoru sedí i generace presetu
        item = _apply_edits(base_item, task, out_name, dts_mode, "", preset_key, addons)
        old_pk = _job_preset_key(copy.deepcopy(j.hb_json_payload or {}))
        if preset_key and (rebuilt or preset_key != old_pk):
            _set_preset_ref(item, preset_key, get_preset(preset_key)[1])
        full, ok = _job_src(item)
        ch = _copy_checks(item, preset_key, ok, full)
        if any(c["level"] == "error" for c in ch) or (not force and any(c["level"] == "warn" for c in ch)):
            return {"ok": False, "error": "checks", "checks": ch}
        item["TaskId"] = str(uuid.uuid4())
        h = hashlib.md5(json.dumps(item, sort_keys=True).encode("utf-8")).hexdigest()
        added, _skipped = mc.import_queue_payloads_to_db([item], log=False)
        db = SessionLocal()
        try:
            row = db.query(models.Job.id).filter(models.Job.job_hash == h).order_by(models.Job.id.desc()).first()
            jid = int(row[0]) if row else None
        finally:
            db.close()
        if jid is not None:
            with _lock:
                _copy_sessions.pop(str(token or ""), None)
    if jid is None:
        return {"ok": False, "error": "import_failed"}
    prep.invalidate_job_index()
    prep.ENGINE.bump()
    mc.append_manager_log(mc.T("api_job_copied_web", jid, j.id, j.original_filename))
    return {"ok": True, "added": added, "job_id": jid}


def job_keep(job_id: int, token: str) -> dict:
    with _lock:
        lk = _edit_locks.get(int(job_id))
        if not lk or lk["token"] != token:
            return {"ok": False, "error": "lock_lost"}
        lk["until"] = time.time() + LOCK_TTL_S
    return {"ok": True}


def job_close(job_id: int, token: str) -> dict:
    with _lock:
        lk = _edit_locks.get(int(job_id))
        if lk and lk["token"] == token:
            _edit_locks.pop(int(job_id), None)
    return {"ok": True}


def job_update(job_id: int, token: str, task: dict, out_name=None, dts_mode: str = "", changed: str = "",
               preset_key: str = "", rebuilt_item: dict = None, copy_mode: bool = False, addons: dict = None) -> dict:
    """Náhled změn (přepočet rozměrů, příkaz) – nic se neukládá. copy_mode: kopie hotové úlohy (Upravit jako novou)."""
    if not _check_token(job_id, token, copy_mode):
        return {"ok": False, "error": "lock_lost"}
    if copy_mode:
        _copy_keep(token, job_id)
    else:
        job_keep(job_id, token)
    j = _read_job(job_id)
    if j is None or j.status not in (COPY_JOB_STATUSES if copy_mode else EDITABLE_JOB_STATUSES):
        return {"ok": False, "error": "not_finished" if copy_mode else "not_waiting"}
    item = _apply_edits(_job_base_item(j, _is_rebuilt(rebuilt_item), preset_key, out_name), task, out_name, dts_mode,
                        changed, preset_key, addons)
    return model(item, preset_key, "copy" if copy_mode else "job", j.id, token, _job_extra(j, item, preset_key, copy_mode))


def job_rebuild(job_id: int, token: str, preset_key: str, copy_mode: bool = False, out_name=None) -> dict:
    """Jiný preset u čekající úlohy (i u kopie hotové úlohy): nastavení se sestaví znovu z údajů o titulu ve frontě
    (SourceTitleInfo). Nic se neukládá – prohlížeč si sestavenou položku (item) drží a pošle ji s uložením (rebuilt_item)."""
    if not _check_token(job_id, token, copy_mode):
        return {"ok": False, "error": "lock_lost"}
    if copy_mode:
        _copy_keep(token, job_id)
    else:
        job_keep(job_id, token)
    j = _read_job(job_id)
    if j is None or j.status not in (COPY_JOB_STATUSES if copy_mode else EDITABLE_JOB_STATUSES):
        return {"ok": False, "error": "not_finished" if copy_mode else "not_waiting"}
    item, _meta = _rebuild_item(j, preset_key, out_name)
    if item is None:
        return {"ok": False, "error": "preset_not_found"}
    return model(item, preset_key, "copy" if copy_mode else "job", j.id, token, _job_extra(j, item, preset_key, copy_mode))


def job_save(job_id: int, token: str, task: dict, out_name=None, dts_mode: str = "", preset_key: str = "",
             rebuilt_item: dict = None, addons: dict = None, assign_lock=None) -> dict:
    """Uložit úpravu čekající úlohy: stejné číslo i místo ve frontě, přepočet údajů pro kartu úlohy.
    S7 (2.16.0-dev.16, AUD-4.11): úloha se sestaví mimo zámek přidělení (main.job_assignment_lock) – sestavení může
    spustit HandBrakeCLI (export vestavěného presetu, seznam kodérů) a dřív po tu dobu žádný worker nedostal úlohu;
    pod zámkem se jen ověří stav a zapíše."""
    if not _check_token(job_id, token):
        return {"ok": False, "error": "lock_lost"}
    j = _read_job(job_id)
    if j is None:
        return {"ok": False, "error": "not_found"}
    if j.status not in EDITABLE_JOB_STATUSES:
        return {"ok": False, "error": "not_waiting", "status": j.status}
    rebuilt = _is_rebuilt(rebuilt_item)
    item = _apply_edits(_job_base_item(j, rebuilt, preset_key, out_name), task, out_name, dts_mode,
                        "", preset_key, addons)
    old_pk = ((j.hb_json_payload or {}).get("HBCluster") or {}).get("preset_key") or \
        find_preset_by_name((j.hb_json_payload or {}).get("SelectedPresetKey") or "")
    if preset_key and (rebuilt or preset_key != old_pk):   # nově zvolený / uložený preset: klíč a generace (tag MKV)
        _set_preset_ref(item, preset_key, get_preset(preset_key)[1])
    new_hash = hashlib.md5(json.dumps(item, sort_keys=True).encode("utf-8")).hexdigest()
    dest = str(item["Task"].get("Destination") or "")
    with (assign_lock if assign_lock is not None else nullcontext()):
        if not _check_token(job_id, token):
            return {"ok": False, "error": "lock_lost"}
        return _job_save_write(j, job_id, item, new_hash, dest)


def _job_save_write(j, job_id: int, item: dict, new_hash: str, dest: str) -> dict:
    """Zápis upravené úlohy (pod zámkem přidělení): stav se ověří znovu v transakci."""
    with _tx() as db:
        j2 = db.query(models.Job).filter(models.Job.id == j.id).first()
        if j2 is None:
            return {"ok": False, "error": "not_found"}
        if j2.status not in EDITABLE_JOB_STATUSES:
            return {"ok": False, "error": "not_waiting", "status": j2.status}
        j2.hb_json_payload = item
        if db.query(models.Job.id).filter(models.Job.job_hash == new_hash, models.Job.id != j2.id).first() is None:
            j2.job_hash = new_hash
        j2.dest_path = dest if ("/" in dest or "\\" in dest) else os.path.join(mc.get_manager_outputs_dir(), dest)
        with mc.media_cache_lock:                    # karta úlohy: údaje z upravené úlohy, ne z mezipaměti
            mc.job_info_cache.pop(j2.id, None)
        mc.populate_job_static_metadata(j2, allow_disk_probe=False)
        name = j2.original_filename
    with _lock:
        _edit_locks.pop(int(job_id), None)
    mc.append_manager_log(mc.T("api_job_edited_web", j.id, name))
    return {"ok": True, "job_id": j.id}


def job_dts_mode(payload) -> str:
    """Režim DTS pro konkrétní úlohu (Rozdělit / Sloučit v editoru), jinak preset (2.16.0-dev.14), jinak Nastavení."""
    try:
        return ad.values(payload)["dts"]
    except Exception:
        return mc.AppState.dts_hd_mode


OUT_DIR_MIN_WORKER = "2.16.0-dev.5"
ISO_OWN_MIN_WORKER = "2.17.0-dev.8"


def job_out_dir(payload) -> str:
    """Složka výstupu úlohy v Outputs (film s bonusy z Nových úloh, 2.16.0-dev.5) – relativní cesta, nejvýš 2 úrovně,
    jinak "" (výstup do Outputs jako dřív)."""
    it = payload[0] if isinstance(payload, list) and payload and isinstance(payload[0], dict) else payload
    try:
        raw = str(((it or {}).get("HBCluster") or {}).get("out_dir") or "")
    except AttributeError:
        return ""
    parts = [pr.safe_part(x) for x in raw.replace("\\", "/").split("/") if x.strip() not in ("", ".", "..")]
    if ".." in raw.replace("\\", "/").split("/") or not all(parts) or len(parts) > 2:
        return ""
    return "/".join(parts)


def job_has_out_dir(payload) -> bool:
    return bool(job_out_dir(payload))


def job_has_iso_own(payload) -> bool:
    """Zdroj je ISO, které HandBrake ani 7-Zip neotevřou a worker ho musí vybalit (2.17.0-dev.8)."""
    it = payload[0] if isinstance(payload, list) and payload and isinstance(payload[0], dict) else payload
    hbc = it.get("HBCluster") if isinstance(it, dict) else None
    return bool(isinstance(hbc, dict) and hbc.get("iso_own"))


def _worker_at_least(version: str, need: str) -> bool:
    try:
        return mc._version_tuple(str(version or "")) >= mc._version_tuple(need)
    except Exception:
        return False


def worker_supports_out_dir(version: str) -> bool:
    """Worker umí složku výstupu (2.16.0-dev.5 a novější)."""
    return _worker_at_least(version, OUT_DIR_MIN_WORKER)


def worker_supports_iso_own(version: str) -> bool:
    """Worker umí vybalit ISO, které HandBrake neotevře (2.17.0-dev.8 a novější)."""
    return _worker_at_least(version, ISO_OWN_MIN_WORKER)


def refresh_hbc_presets() -> int:
    """Při startu (2.17.0-dev.9): rozpracované úlohy a úlohy, které ve Frontě čekají nebo stojí, vytvořené presetem HB
    Clusteru starší generace dostanou jeho dnešní volby kodéru – jinak by se dál převáděly po staru a v editoru by se
    ukazovaly jako „(Modified)“. Volby, které si uživatel změnil, zůstanou. Vrátí počet upravených úloh."""
    n = 0
    with _tx() as db:
        for r in db.query(models.PrepItem).filter(models.PrepItem.status == "draft", models.PrepItem.preset_key.like("hbc:%")).all():
            try:
                item = json.loads(r.payload or "{}")
            except ValueError:
                continue
            if ps.refresh_task(item, r.preset_key):
                r.payload = json.dumps(item, ensure_ascii=False)
                n += 1
        for j in db.query(models.Job).filter(models.Job.status.in_(EDITABLE_JOB_STATUSES),
                                             cast(models.Job.hb_json_payload, String).like('%"preset_key": "hbc:%')).all():
            if ps.refresh_task(j.hb_json_payload, test=True):
                pl = copy.deepcopy(dict(j.hb_json_payload))
                ps.refresh_task(pl)
                j.hb_json_payload = pl
                mc.populate_job_static_metadata(j, allow_disk_probe=False)      # předvolba na kartě a odhad času (2.20.0-dev.6)
                n += 1
    if n:
        mc.append_manager_log(mc.T("prep_log_presets_refreshed", n))
    return n


ENC_TAG_PRESET_MAX = 200


def encoding_tags_info(payload) -> dict:
    """Údaje pro tagy ENCODING_PRESET a ENCODING_PRESET_VER výsledného MKV (posílá se workeru s úlohou).
    Název presetu z úlohy (u upravené úlohy s „(Modified)“ jako v HandBrake), generace jen u presetů se známou verzí
    (HB Cluster, vlastní presety) – u vestavěných presetů HandBrake a úloh z GUI se nevyplní."""
    pl = payload if isinstance(payload, dict) else {}
    name = pl.get("SelectedPresetKey")
    if not name and isinstance(pl.get("uiSettings"), dict):
        name = pl["uiSettings"].get("PresetName")
    name = re.sub(r"[\x00-\x1f\x7f]", " ", str(name or "")).strip()[:ENC_TAG_PRESET_MAX]
    ver = ((pl.get("HBCluster") or {}).get("preset_ver")) if isinstance(pl.get("HBCluster"), dict) else None
    try:
        ver = int(ver) if ver not in (None, "") and int(ver) > 0 else None
    except (TypeError, ValueError):
        ver = None
    try:                                         # doplňky HB Clusteru úlohy do ENCODING_PARAMS (2.16.0-dev.14, V7)
        addons = ad.values(pl)
    except Exception:
        addons = None
    return {"preset": name, "preset_ver": ver, "addons": addons}



# ------------------------------------------------------------------------------ náhled šablony názvů (Nastavení)
_NAMING_SAMPLES = (("Spring.2019.2160p.UHD.BluRay.REMUX.HDR.HEVC-HBC", "bd", 3840, 2160, "HDR10"),
                   ("The.Others.2001.Remastered.1080p.BluRay.x264.mkv", "file", 1920, 1080, ""),
                   ("Charge.2022.1080p.WEB-DL.DDP5.1.H.264-HBC.mkv", "file", 1920, 1080, ""))


def episode_preview(tpl: str = None, year_on=None, naming: dict = None) -> list:
    """Náhled názvů dílů seriálu (Nastavení → Příprava, 2.16.0-dev.15 – R6): díl ze souboru ze seznamu, nebo ukázky.
    S „Názvy podle šablony“ Vypnuto si díl ze souboru nechá svůj název (off = True)."""
    t = pr.sanitize_episode_template(tpl if isinstance(tpl, str) and tpl.strip() else getattr(mc.AppState, "prep_episode_tpl", ""))
    yo = series_year_on() if year_on is None else bool(year_on)
    on = (pr.sanitize_naming(naming).get("profile", "off") != "off") if isinstance(naming, dict) and naming else naming_on()
    samples = []
    db = SessionLocal()
    try:
        for r in db.query(models.PrepSource).filter(models.PrepSource.status == "ready").order_by(models.PrepSource.id.desc()).limit(60).all():
            f = prep.film_of(r.rel_path, r.name, r.kind)
            if f.get("ep_label") and f.get("show") and f.get("season") is not None and f.get("episode") is not None:
                samples.append((r.name, f.get("show"), f.get("year"), f.get("season"), f.get("episode"),
                                f.get("episode_last"), f.get("ep_title") or ""))
                if len(samples) >= 2:
                    break
    finally:
        db.close()
    for x in (("The.Office.S02E01.The.Dundies.1080p.WEB-DL.mkv", "The Office", 2005, 2, 1, None, "The Dundies"),
              ("Blackadder.S01E01.1080p.BluRay.mkv", "Blackadder", 1983, 1, 1, None, "")):
        if len(samples) >= 2:
            break
        samples.append(x)
    out = []
    for name, show, year, season, ep, ep_last, ep_title in samples:
        fields = pr.episode_fields(show, year, season, ep, ep_last, ep_title, yo)
        if on:
            out.append({"src": name, "folder": pr.episode_folder(fields), "out": pr.episode_name(t, fields) + ".mkv"})
        else:
            out.append({"src": name, "folder": "", "out": safe_out_name(os.path.splitext(name)[0]) + ".mkv", "off": True})
    return out


def naming_preview(naming: dict, folder_tpl: str = None) -> list:
    """Živý náhled pojmenování (Nastavení → Nové úlohy): několik filmů ze seznamu (nebo ukázky) → název výstupu,
    název verze 1080p podle zvolené cílové knihovny / šablony a název složky filmu (2.16.0-dev.6)."""
    nm = pr.sanitize_naming(naming)
    ftpl = folder_tpl if isinstance(folder_tpl, str) and folder_tpl.strip() else getattr(mc.AppState, "prep_folder_tpl", "")
    samples = []
    db = SessionLocal()
    try:
        for r in db.query(models.PrepSource).filter(models.PrepSource.status == "ready").order_by(models.PrepSource.id.desc()).limit(40).all():
            f = prep.film_of(r.rel_path, r.name, r.kind)
            if f.get("ep_label") or not f.get("title"):
                continue
            m = (_row_info(r).get("main") or {})
            w, h = int(m.get("width") or 0), int(m.get("height") or 0)
            if not w and str(m.get("res") or "").endswith("p"):
                h = int(str(m.get("res"))[:-1] or 0)
            samples.append((r.name, r.kind, w, h, str(m.get("hdr") or ""), f, r.rel_path))
            if len(samples) >= 3:
                break
    finally:
        db.close()
    for name, kind, w, h, hdr in _NAMING_SAMPLES:
        if len(samples) >= 3:
            break
        samples.append((name, kind, w, h, hdr, None, name))
    out = []
    for name, kind, w, h, hdr, film, rel in samples:
        film = film or mn.film_info(name, [], kind)
        parts = [x for x in str(rel or "").split("/") if x]
        task = {"Width": w, "Height": h, "VideoEncoder": {"ShortName": "x265_10bit"}}
        sti = {"Resolution": {"Width": w, "Height": h}}
        fields = pr.name_fields(film, task, sti, kind, name, parts[-2] if len(parts) >= 2 else "", hdr)
        stem = os.path.splitext(name)[0] if kind in ("file", "iso", "iso_bd", "iso_dvd") else name
        ext = ".mkv"
        out.append({"src": name, "out": pr.render_name(nm, fields, safe_out_name(stem)) + ext,
                    "out_1080p": pr.render_name(nm, fields, safe_out_name(stem), version="1080p") + ext,
                    "folder": pr.folder_name(ftpl, {"title": fields.get("title"), "year": fields.get("year")},
                                             safe_out_name(stem))})
    return out


# sken zaškrtnutého titulu doběhl → výběr titulů zdroje znovu (úloha z naskenovaného titulu), 2.16.0-dev.5
prep.ON_TITLES_SCANNED = _on_titles_scanned


def _on_disc_opened(sid: int):
    """ISO, které HandBrake neotevře, se čte jako disk (2.17.0-dev.8). Rozpracované úlohy z dřívějšího čtení (jeden soubor
    bez playlistu, jazyků a kapitol) k němu nepatří – jiná čísla a pořadí stop. Zahodí se, předvyplnění hned založí nové."""
    n = 0
    with _draft_lock, _tx() as db:
        for d in db.query(models.PrepItem).filter(models.PrepItem.source_id == int(sid), models.PrepItem.status == "draft").all():
            try:
                sti = json.loads(d.payload or "{}").get("SourceTitleInfo") or {}
            except (ValueError, AttributeError):
                sti = {}
            if not sti.get("Playlist"):
                db.delete(d)
                n += 1
        row = _source_row(db, sid)
        name = (row.name or row.rel_path or "?") if row is not None else "?"
    if n:
        mc.append_manager_log(mc.T("prep_log_disc_reread", name, n))
        mark_dirty([sid])


prep.ON_DISC_OPENED = _on_disc_opened
