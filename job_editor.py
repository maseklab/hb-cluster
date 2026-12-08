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
import os
import re
import subprocess
import sys
import threading
import time
import uuid
from contextlib import contextmanager, nullcontext

import models
import manager_core as mc
import prep
import presets as ps
import job_builder as jb
import hb_catalog as hc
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
    "CustomColourspace", "ChromaSmooth", "ChromaSmoothTune", "CustomChromaSmooth", "VideoEncodeRateType",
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
    """Název výstupního souboru bez přípony: bez znaků, které Windows ani NAS nepřijmou."""
    n = re.sub(r'[\\/:*?"<>|\x00-\x1f]', " ", str(name or ""))
    n = re.sub(r"\s+", " ", n).strip().strip(".")
    return n[:OUT_NAME_MAX] or "output"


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
    return {"items": items, "builtin": BUILTINS.status(), "default": getattr(mc.AppState, "prep_default_preset", "auto"),
            "interlace_auto": bool(getattr(mc.AppState, "prep_interlace_auto", False)), "hb_version": prep.hb_version()}


def get_preset(key: str):
    """(preset ve formátu HandBrake, meta) nebo (None, None)."""
    k = str(key or "")
    if k.startswith("hbc:"):
        for x in ps.hbc_presets():
            if x["key"] == k:
                d = copy.deepcopy(x["data"])
                d["PresetDescription"] = ps.hbc_description(x["desc_key"], _lang())
                return d, _meta(x["key"], x["name"], x["folder"], "hbc", d, d["PresetDescription"], x["desc_key"],
                                ver=x["gen"])
        return None, None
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
    """Preset HB Clusteru, který se vrátil z HandBrake beze změny parametrů (popis a název se nepočítají)."""
    return all(data.get(k) == v for k, v in (hbc or {}).items() if k not in _PRESET_IGNORE_KEYS)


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
    if int(ver.get("VersionMajor") or 0) > ps.PRESET_VERSION["VersionMajor"] + 5:
        return {"ok": False, "error": "too_new", "detail": str(ver.get("VersionMajor"))}
    hb = prep.hb_binary()
    if not hb:
        return {"ok": False, "error": "hb_missing"}
    skipped, custom = [], []
    for folder, p in items:
        if int(p.get("Type", 1) or 0) == 0:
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
            data = copy.deepcopy(upgraded.get(p.get("PresetName")) or p)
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
        if replace_key.startswith("user:"):
            row = db.query(models.Preset).filter(models.Preset.id == int(replace_key.split(":", 1)[1])).first()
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
    if getattr(mc.AppState, "prep_default_preset", "") == key:      # výchozí preset pro filmy byl tento → podle roku
        mc.AppState.prep_default_preset = "auto"
        mc.save_manager_config()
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
        allowed = set((lst.get("filters") or {}).get(kind) or []) | {"off", "custom", "default", "none"}
        flt[kind] = [{"key": s, "name": d} for d, s in names if s in allowed]
    return {"video": video, "audio": audio, "mixdowns": [{"key": s, "name": d} for d, s in hc.MIXDOWNS],
            "samplerates": [{"key": n, "rate": r} for n, r in hc.SAMPLERATES], "filters": flt,
            "containers": hc.CONTAINERS, "bitrates": hc.AUDIO_BITRATES, "hb_version": prep.hb_version()}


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


def default_preset_for(sti: dict, names) -> dict:
    """{"key", "reason", "verify"}: podle Nastavení – konkrétní preset, vybrat ručně, nebo podle roku a rozlišení:
    4K zdroj → 4K, jinak 1080p; rok do 2001 Analog, 2002–2012 Analog + „ověřit“, od 2013 Digital; bez roku, DVD a SD
    → vybrat ručně."""
    setting = str(getattr(mc.AppState, "prep_default_preset", "auto") or "auto")
    if setting == "manual":
        return {"key": "", "reason": "manual", "verify": False}
    if setting != "auto":
        d, _ = get_preset(setting)
        if d is not None:
            return {"key": setting, "reason": "setting", "verify": False}
    res = sti.get("Resolution") or {}
    w, h = int(res.get("Width") or 0), int(res.get("Height") or 0)
    if int(sti.get("Type") if sti.get("Type") is not None else 3) == jb.DVD_TYPE or h < 700:
        return {"key": "", "reason": "sd", "verify": False}
    year = None
    for n in names or []:
        year = year_from_name(n) or year
        if year:
            break
    if not year:
        return {"key": "", "reason": "no_year", "verify": False}
    res_s = "4K" if (w > 1920 or h > 1080) else "1080p"
    prof = "Analog" if year <= 2012 else "Digital"
    return {"key": f"hbc:{res_s} {prof}", "reason": "year", "year": year, "verify": 2002 <= year <= 2012}


# ==============================================================================
# Úloha: normalizace údajů z editoru
# ==============================================================================
def _int(v, d=0):
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return d


def _num(v, d=0.0):
    try:
        f = float(v)
        return int(f) if f.is_integer() else f
    except (TypeError, ValueError):
        return d


def _bool(v):
    return v if isinstance(v, bool) else str(v).strip().lower() in ("1", "true", "yes", "on")


def _short(o, field="ShortName"):
    if isinstance(o, dict):
        return str(o.get(field) or o.get("Key") or o.get("ShortName") or "")
    return str(o or "")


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
              "CustomDenoise", "SharpenCustom", "CustomDeblock", "CustomColourspace", "CustomChromaSmooth"):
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
        nkind = "nlmeans" if dn == jb.DN_NLMEANS else "hqdn3d"
        t["DenoisePreset"] = hc.filter_obj(nkind, _short(t.get("DenoisePreset")) or "medium", "medium", "ShortName")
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
        tmpl = {"encoder": enc["ShortName"], "mixdown": a.get("MixDown") or None, "bitrate": _int(a.get("Bitrate"), 0),
                "samplerate": _num(a.get("SampleRate"), 0), "quality_mode": _int(a.get("EncoderRateType")) == 1,
                "quality": a.get("Quality"), "gain": _int(a.get("Gain")), "drc": _num(a.get("DRC"), 0)}
        fb = _short(t.get("AudioFallbackEncoder")) or "ac3"
        copy_mask = [_short(x) for x in (t.get("AudioPassthruOptions") or [])]
        tr = jb.make_audio_track(src, tmpl, copy_mask, fb, mux, False)
        if a.get("MixDown") and not tr["Encoder"]["IsPassthru"] and any(a["MixDown"] == s for _, s in hc.MIXDOWNS):
            tr["MixDown"] = a["MixDown"]
        name = _safe_text(a.get("TrackName"), TRACK_NAME_MAX)
        if name:
            tr["TrackName"] = name
        tracks.append(tr)
    t["AudioTracks"] = tracks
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
            "SrtOffset": int(offset or 0), "SubtitleType": 8 if ssa else 7, "CanBeForced": False, "CanBeBurned": True,
            "IsSrtSubtitle": True, "SrtPath": p, "SrtFileName": os.path.basename(p), "SrtLangCode": lc,
            "SrtLang": lc, "SrtCharCode": str(charset or "UTF-8")[:20],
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
                out.append({"path": e.path, "name": e.name, "lang": lang, "size": e.stat().st_size})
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
           "burn_in_mode": mc.AppState.burn_in_subs, "auto_extract_forced": bool(mc.AppState.auto_extract_forced_subs)}
    try:
        r = subprocess.run([sys.executable, "-I", script], input=json.dumps(req).encode("utf-8"), capture_output=True,
                           timeout=PREVIEW_TIMEOUT_S)
        out = json.loads((r.stdout or b"{}").decode("utf-8", "replace") or "{}")
        if r.returncode != 0 and not out.get("cli"):
            return {"cli": [], "dts_drop": [], "error": (r.stderr or b"").decode("utf-8", "replace")[-400:]}
        return out
    except (OSError, ValueError, subprocess.SubprocessError) as e:
        return {"cli": [], "dts_drop": [], "error": str(e)[:300]}


def dts_info(task: dict, sti: dict, drop: list, mode: str, duration_s: float) -> dict:
    """Dvojice jádro DTS + DTS-HD MA téže stopy: které stopy sloučení vynechá a kolik místa ušetří (jádro × délka)."""
    tracks = task.get("AudioTracks") or []
    pairs = []
    save = 0
    for i in sorted(set(int(x) for x in (drop or []) if 0 <= int(x) < len(tracks))):
        sc = tracks[i].get("ScannedTrack") or {}
        br = int(sc.get("Bitrate") or 1536000)
        save += int(br / 8 * float(duration_s or 0))
        pairs.append({"index": i, "track": sc.get("TrackNumber"), "lang": sc.get("LanguageCode"), "bitrate": br})
    return {"pairs": pairs, "mode": mode, "save_bytes": save}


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
        db = SessionLocal()
        try:
            q = db.query(models.Job.id, models.Job.dest_path).filter(
                models.Job.status.in_(["WAITING", "PAUSED", "WAITING_DISK"] + list(mc.ACTIVE_JOB_STATUSES)))
            for jid, dp in q.all():
                if exclude_job_id and jid == exclude_job_id:
                    continue
                if os.path.basename(str(dp or "").replace("\\", "/")).lower() == dest.lower():
                    out.append({"code": "name_in_queue", "level": "warn", "job_id": jid})
                    break
        finally:
            db.close()
        od = mc.get_manager_outputs_dir()
        if od and os.path.exists(os.path.join(od, dest)):
            out.append({"code": "name_in_outputs", "level": "warn"})
    if not t.get("AudioTracks"):
        out.append({"code": "no_audio", "level": "warn"})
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
    return out


# ==============================================================================
# Model pro editor (stejný pro novou i čekající úlohu)
# ==============================================================================
def _out_name_of(item: dict) -> tuple:
    dest = str((item.get("Task") or {}).get("Destination") or "").replace("\\", "/")
    base = os.path.basename(dest)
    stem, ext = os.path.splitext(base)
    return stem or "output", ext or ".mkv"


def _sti_duration(sti: dict) -> float:
    d = (sti.get("HBC") or {}).get("DurationS")
    return float(d) if d else jb.hms_to_s(sti.get("Duration"))


def model(item: dict, preset_key: str, mode: str, ident, token: str = "", extra: dict = None,
          with_preview: bool = True) -> dict:
    t = item.get("Task") or {}
    sti = item.get("SourceTitleInfo") or {}
    base, meta = get_preset(preset_key) if preset_key else (None, None)
    mod = ps.modified_keys(t, base) if base else []
    dts_mode = ((item.get("HBCluster") or {}).get("dts_hd_mode")) or mc.AppState.dts_hd_mode
    pv = preview(item, "merge") if with_preview else {"cli": [], "dts_drop": []}
    stem, ext = _out_name_of(item)
    m = {"ok": True, "mode": mode, "id": ident, "token": token, "item": item, "preset_key": preset_key,
         "preset": meta, "modified": mod, "out_name": stem, "out_ext": ext,
         "dts": dts_info(t, sti, pv.get("dts_drop"), dts_mode, _sti_duration(sti)),
         "dts_setting": mc.AppState.dts_hd_mode,
         "cli": (preview(item, dts_mode).get("cli") if with_preview and dts_mode != "merge" else pv.get("cli")) or []}
    m.update(extra or {})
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
        try:
            prep.cache_save(row.cache_key, data)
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


def _build_draft_item(row, data: dict, title: int, preset_key: str, out_name: str = "") -> tuple:
    titles = (data.get("hb") or {}).get("titles") or {}
    tj = titles.get(str(int(title)))
    if tj is None:
        tj = _scan_title_now(row, data, title)
        if tj is None:
            raise ValueError("scan_failed")
    abs_src = prep.resolve_rel(row.rel_path)
    disc_name = ((data.get("info") or {}).get("disc_name")) or ""
    sti = jb.sti_from_scan(tj, abs_src, row.name, disc_name or row.name, (data.get("hb") or {}).get("main") or 0)
    dflt = None
    if not preset_key:
        dflt = default_preset_for(sti, [row.name, row.rel_path])
        preset_key = dflt["key"]
    preset, meta = get_preset(preset_key) if preset_key else (None, None)
    if preset is None:
        preset_key = ""
        preset, meta = get_preset("hbc:1080p Digital")      # jen pro zobrazení – do fronty nepůjde bez volby presetu
    container = hc.container_from_fileformat(preset.get("FileFormat"))
    if not out_name:
        base = os.path.splitext(row.name)[0] if row.kind in ("file", "iso", "iso_bd", "iso_dvd") else row.name
        out_name = safe_out_name(base)
        res = sti.get("Resolution") or {}
        if preset_key and (int(res.get("Width") or 0) > 1920 or int(res.get("Height") or 0) > 1080) \
                and 0 < int(preset.get("PictureHeight") or 0) <= 1080:
            out_name = safe_out_name(out_name + " - 1080p")       # konvence autora: „Název (ROK) - 1080p“
    dest = os.path.join(mc.get_manager_outputs_dir(), out_name + container["ext"])
    task = jb.build_task(sti, preset, source=abs_src, destination=dest,
                         encoder_lists=_encoder_lists_for(str(preset.get("VideoEncoder") or "")),
                         interlace_auto=bool(getattr(mc.AppState, "prep_interlace_auto", False)))
    name = (meta or {}).get("name") or preset.get("PresetName") or ""
    item = jb.build_item(sti, task, name, abs_src, {"origin": "web", "prep_source": row.id,
                                                    "scan_hb": prep.hb_version(), "preset_key": preset_key})
    if preset_key:
        _set_preset_ref(item, preset_key, meta)
    return item, preset_key, dflt


def draft_open(source_id: int, title=None, preset_key: str = "", new: bool = False) -> dict:
    db = SessionLocal()
    try:
        row = _source_row(db, source_id)
        d = None
        if row is not None and not new:
            d = (db.query(models.PrepItem).filter(models.PrepItem.source_id == row.id, models.PrepItem.status == "draft")
                 .order_by(models.PrepItem.updated_at.desc()).first())
    finally:
        db.close()                      # jen čtení – sken a sestavení úlohy běží mimo transakci (viz _tx)
    if row is None:
        return {"ok": False, "error": "not_found"}
    if row.status != "ready":
        return {"ok": False, "error": "not_ready"}
    data = prep.cache_load(row.cache_key) or {}
    if not (data.get("hb") or {}).get("titles"):
        return {"ok": False, "error": "not_ready"}
    if d is not None and title is None and not preset_key:
        return model(json.loads(d.payload or "{}"), d.preset_key or "", "draft", d.id, extra=_draft_extra(row, data, d))
    t_no = int(title) if title is not None else int((data.get("hb") or {}).get("main") or
                                                    next(iter((data["hb"]["titles"]))))
    try:
        item, pk, dflt = _build_draft_item(row, data, t_no, preset_key)
    except ValueError as e:
        return {"ok": False, "error": str(e)}
    with _tx() as db:
        d2 = db.query(models.PrepItem).filter(models.PrepItem.id == d.id).first() if d is not None else None
        if d2 is None or d2.status != "draft":
            d2 = models.PrepItem(source_id=row.id, created_at=_now())
            db.add(d2)
        d2.title, d2.preset_key, d2.payload = t_no, pk, json.dumps(item, ensure_ascii=False)
        d2.out_name, d2.status, d2.updated_at = _out_name_of(item)[0], "draft", _now()
        if dflt:
            d2.notes = json.dumps({"default": dflt}, ensure_ascii=False)
        db.flush()
        extra = _draft_extra(row, data, d2)
        did = d2.id
    return model(item, pk, "draft", did, extra=extra)


def _draft_extra(row, data, d) -> dict:
    try:
        notes = json.loads(d.notes or "{}")
    except ValueError:
        notes = {}
    return {"source": {"id": row.id, "name": row.name, "rel": row.rel_path, "kind": row.kind},
            "titles": _titles_of(data), "title": d.title, "default": notes.get("default"),
            "srt_files": [{k: v for k, v in f.items()} for f in subtitle_files(prep.resolve_rel(row.rel_path))],
            "status": d.status, "job_id": d.job_id}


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


def draft_rebuild(draft_id: int, preset_key: str = None, title=None) -> dict:
    """Jiný preset nebo titul: úloha se sestaví znovu (jako v GUI – stopy podle nového presetu)."""
    d, row, data = _read_draft(draft_id)
    if d is None or row is None:
        return {"ok": False, "error": "not_found"}
    if d.status != "draft":
        return {"ok": False, "error": "queued"}
    item_old = json.loads(d.payload or "{}")
    t_no = int(title) if title is not None else int(d.title or 1)
    pk = preset_key if preset_key is not None else (d.preset_key or "")
    keep_name = _out_name_of(item_old)[0] if title is None else ""
    try:
        item, pk2, _ = _build_draft_item(row, data, t_no, pk, keep_name if preset_key is None else "")
    except ValueError as e:
        return {"ok": False, "error": str(e)}
    if pk and not pk2:
        return {"ok": False, "error": "preset_not_found"}
    hbo = item_old.get("HBCluster") or {}
    if hbo.get("dts_hd_mode"):
        item["HBCluster"]["dts_hd_mode"] = hbo["dts_hd_mode"]
    with _tx() as db:
        d2 = db.query(models.PrepItem).filter(models.PrepItem.id == d.id).first()
        if d2 is None or d2.status != "draft":
            return {"ok": False, "error": "not_found" if d2 is None else "queued"}
        d2.title, d2.preset_key, d2.payload, d2.updated_at = t_no, pk2, json.dumps(item, ensure_ascii=False), _now()
        d2.out_name = _out_name_of(item)[0]
        extra = _draft_extra(row, data, d2)
    return model(item, pk2, "draft", d.id, extra=extra)


def _apply_edits(item: dict, task_in: dict, out_name: str, dts_mode: str, changed: str, preset_key: str) -> dict:
    sti = item.get("SourceTitleInfo") or {}
    src = str((item.get("Task") or {}).get("Source") or "")
    srt_root = src if os.path.isdir(src) else os.path.dirname(src)
    t = normalize_task(item.get("Task") or {}, task_in, sti, changed, srt_root)
    cont = hc.CONTAINER_BY_ID.get(t.get("OutputFormat"), hc.CONTAINERS[0])
    if out_name is not None:
        stem = safe_out_name(out_name)
    else:
        stem = _out_name_of(item)[0]
    dest_dir = os.path.dirname(str((item.get("Task") or {}).get("Destination") or "").replace("\\", "/"))
    if (item.get("HBCluster") or {}).get("origin") == "web" or not dest_dir:
        dest_dir = mc.get_manager_outputs_dir()
        t["Destination"] = os.path.join(dest_dir, stem + cont["ext"])
    else:                                        # úloha z GUI: složka cíle jako v GUI (worker bere jen název)
        sep = "\\" if "\\" in str((item.get("Task") or {}).get("Destination") or "") else "/"
        t["Destination"] = dest_dir.replace("/", sep) + sep + stem + cont["ext"]
    item["Task"] = t
    hbo = item.setdefault("HBCluster", {})
    if dts_mode in mc.VALID_DTS_HD_MODES:
        if dts_mode == mc.AppState.dts_hd_mode:
            hbo.pop("dts_hd_mode", None)
        else:
            hbo["dts_hd_mode"] = dts_mode
    if not hbo:
        item.pop("HBCluster", None)
    base, meta = get_preset(preset_key) if preset_key else (None, None)
    name = (meta or {}).get("name") or ps.valid_name(item.get("SelectedPresetKey") or "")
    if base is not None and name:
        item["SelectedPresetKey"] = name + (" (Modified)" if ps.modified_keys(t, base) else "")
    return item


def draft_update(draft_id: int, task: dict, out_name: str = None, dts_mode: str = "", changed: str = "",
                 preset_key: str = None) -> dict:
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
    item = _apply_edits(json.loads(d.payload or "{}"), task, out_name, dts_mode, changed, pk)
    if meta is not None:
        _set_preset_ref(item, pk, meta)
    with _tx() as db:
        d2 = db.query(models.PrepItem).filter(models.PrepItem.id == d.id).first()
        if d2 is None or d2.status != "draft":
            return {"ok": False, "error": "not_found" if d2 is None else "queued"}
        d2.payload, d2.out_name, d2.updated_at = json.dumps(item, ensure_ascii=False), _out_name_of(item)[0], _now()
        d2.preset_key = pk
        extra = _draft_extra(row, data, d2)
    return model(item, pk, "draft", d.id, extra=extra)


def draft_queue(draft_id: int, force: bool = False) -> dict:
    """Do fronty stejnou cestou jako import z GUI. Varování (stejný název…) projdou jen s force (druhé kliknutí)."""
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
        h = hashlib.md5(json.dumps(item, sort_keys=True).encode("utf-8")).hexdigest()
        added, _skipped = mc.import_queue_payloads_to_db([item])
        with _tx() as db:
            job = db.query(models.Job.id).filter(models.Job.job_hash == h).order_by(models.Job.id.desc()).first()
            jid = int(job[0]) if job else None
            d2 = db.query(models.PrepItem).filter(models.PrepItem.id == d.id).first()
            if jid is not None and d2 is not None:
                d2.status, d2.job_id, d2.updated_at = "queued", jid, _now()
                d2.payload = json.dumps(item, ensure_ascii=False)
    if jid is None:
        return {"ok": False, "error": "import_failed"}
    mc.append_manager_log(mc.T("prep_log_queued", row.name, jid))
    return {"ok": True, "added": added, "job_id": jid}


def draft_delete(draft_id: int) -> dict:
    with _tx() as db:
        d = db.query(models.PrepItem).filter(models.PrepItem.id == int(draft_id)).first()
        if d is not None and d.status == "draft":
            db.delete(d)
    return {"ok": True}


def drafts_by_source() -> dict:
    """{id zdroje: {"draft": id, "queued": počet}} pro tabulku Nových úloh."""
    db = SessionLocal()
    try:
        out = {}
        for sid, st, did in db.query(models.PrepItem.source_id, models.PrepItem.status, models.PrepItem.id).all():
            x = out.setdefault(int(sid), {"draft": None, "queued": 0})
            if st == "draft":
                x["draft"] = int(did)
            elif st == "queued":
                x["queued"] += 1
        return out
    finally:
        db.close()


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
EDITABLE_JOB_STATUSES = ("WAITING", "PAUSED")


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


def _job_base_item(payload: dict, rebuilt_item: dict = None) -> dict:
    """Položka úlohy ve frontě; po volbě jiného presetu (rebuilt_item z job_rebuild, zatím neuložená) nastavení
    z nového presetu – zdroj, titul a údaje o titulu zůstávají z úlohy."""
    item = copy.deepcopy(payload or {})
    if isinstance(rebuilt_item, dict) and isinstance(rebuilt_item.get("Task"), dict) and isinstance(item.get("Task"), dict):
        item["Task"] = {**copy.deepcopy(rebuilt_item["Task"]), "Source": item["Task"].get("Source"),
                        "Title": item["Task"].get("Title")}
        item["SelectedPresetKey"] = rebuilt_item.get("SelectedPresetKey") or item.get("SelectedPresetKey")
    return item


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
                 "titles": [], "srt_files": subtitle_files(full) if ok else [], "source_ok": bool(ok)}
        return model(item, pk, "job", j.id, token, extra)
    except Exception:
        job_close(j.id, token)                       # editor se neotevřel → zámek pustit hned, ne až po vypršení
        raise


def _check_token(job_id: int, token: str) -> bool:
    with _lock:
        lk = _edit_locks.get(int(job_id))
        return bool(lk and lk["token"] == token and lk["until"] >= time.time())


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
               preset_key: str = "", rebuilt_item: dict = None) -> dict:
    """Náhled změn (přepočet rozměrů, příkaz) – nic se neukládá."""
    if not _check_token(job_id, token):
        return {"ok": False, "error": "lock_lost"}
    job_keep(job_id, token)
    j = _read_job(job_id)
    if j is None or j.status not in EDITABLE_JOB_STATUSES:
        return {"ok": False, "error": "not_waiting"}
    item = _apply_edits(_job_base_item(j.hb_json_payload, rebuilt_item), task, out_name, dts_mode, changed, preset_key)
    return model(item, preset_key, "job", j.id, token, {"job": {"id": j.id, "status": j.status}})


def job_rebuild(job_id: int, token: str, preset_key: str) -> dict:
    """Jiný preset u čekající úlohy: nastavení se sestaví znovu z údajů o titulu ve frontě (SourceTitleInfo).
    Nic se neukládá – prohlížeč si sestavenou položku (item) drží a pošle ji s uložením (rebuilt_item)."""
    if not _check_token(job_id, token):
        return {"ok": False, "error": "lock_lost"}
    job_keep(job_id, token)
    j = _read_job(job_id)
    if j is None or j.status not in EDITABLE_JOB_STATUSES:
        return {"ok": False, "error": "not_waiting"}
    item = copy.deepcopy(j.hb_json_payload or {})
    preset, meta = get_preset(preset_key)
    if preset is None:
        return {"ok": False, "error": "preset_not_found"}
    sti = item.get("SourceTitleInfo") or {}
    old = item.get("Task") or {}
    stem, _ = _out_name_of(item)
    cont = hc.container_from_fileformat(preset.get("FileFormat"))
    old_dest = str(old.get("Destination") or "")
    sep = "\\" if "\\" in old_dest else "/"
    dest_dir = os.path.dirname(old_dest.replace("\\", "/")).replace("/", sep) if old_dest else ""
    dest = (dest_dir + sep + stem + cont["ext"]) if dest_dir else os.path.join(mc.get_manager_outputs_dir(), stem + cont["ext"])
    task = jb.build_task(sti, preset, source=old.get("Source") or "", destination=dest,
                         encoder_lists=_encoder_lists_for(str(preset.get("VideoEncoder") or "")),
                         interlace_auto=bool(getattr(mc.AppState, "prep_interlace_auto", False)))
    task["Title"], task["Angle"] = old.get("Title", task["Title"]), old.get("Angle", 1)
    item["Task"] = task
    item["SelectedPresetKey"] = meta["name"]
    _set_preset_ref(item, preset_key, meta)
    return model(item, preset_key, "job", j.id, token, {"job": {"id": j.id, "status": j.status}})


def job_save(job_id: int, token: str, task: dict, out_name=None, dts_mode: str = "", preset_key: str = "",
             rebuilt_item: dict = None) -> dict:
    """Uložit úpravu čekající úlohy: stejné číslo i místo ve frontě, přepočet údajů pro kartu úlohy.
    Volat pod main.job_assignment_lock."""
    if not _check_token(job_id, token):
        return {"ok": False, "error": "lock_lost"}
    j = _read_job(job_id)
    if j is None:
        return {"ok": False, "error": "not_found"}
    if j.status not in EDITABLE_JOB_STATUSES:
        return {"ok": False, "error": "not_waiting", "status": j.status}
    rebuilt = isinstance(rebuilt_item, dict) and isinstance(rebuilt_item.get("Task"), dict)
    item = _apply_edits(_job_base_item(j.hb_json_payload, rebuilt_item if rebuilt else None), task, out_name, dts_mode,
                        "", preset_key)
    old_pk = ((j.hb_json_payload or {}).get("HBCluster") or {}).get("preset_key") or \
        find_preset_by_name((j.hb_json_payload or {}).get("SelectedPresetKey") or "")
    if preset_key and (rebuilt or preset_key != old_pk):   # nově zvolený / uložený preset: klíč a generace (tag MKV)
        _set_preset_ref(item, preset_key, get_preset(preset_key)[1])
    new_hash = hashlib.md5(json.dumps(item, sort_keys=True).encode("utf-8")).hexdigest()
    dest = str(item["Task"].get("Destination") or "")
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
    """Režim DTS pro konkrétní úlohu (Rozdělit / Sloučit v editoru), jinak nastavení Manageru."""
    try:
        v = ((payload or {}).get("HBCluster") or {}).get("dts_hd_mode")
    except AttributeError:
        v = None
    return v if v in mc.VALID_DTS_HD_MODES else mc.AppState.dts_hd_mode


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
    return {"preset": name, "preset_ver": ver}

