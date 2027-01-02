# ==============================================================================
# HB CLUSTER MANAGER - DOPLŇKY HB CLUSTERU A ODCHYLKY OD NASTAVENÍ (addons.py, 2.16.0-dev.14)
# ==============================================================================
"""Doplňky HB Clusteru = kroky, které HandBrake sám neumí (rozhodnutí R14, 14. 12. 2026):
  lpcm   – LPCM 1:1 (LPCM / PCM se uloží beze změny; HandBrake LPCM z Blu-ray zkopírovat neumí),
  dts    – DTS-HD MA a jeho jádro: "merge" = sloučit do jedné stopy (BETA), "keep_both" = obě jako HandBrake,
  forced – vynucené titulky navíc jako samostatná stopa,
  clean  – prázdné titulky odstranit.
Záložní AC3 má vlastní pravidla (Nastavení → Příprava → pravidla stop, prep_rules) – stopa nese značku HBC.role "ac3".

Tři úrovně s předností úloha → preset → Nastavení:
  Nastavení – AppState (lpcm_passthru, dts_hd_mode, auto_extract_forced_subs, auto_clean_empty_subs),
  preset    – preset["HBCluster"]["addons"] (v dev.14 jen uložení v datech, ovládání v okně presetu dev.17); úloha si při
              vzniku uloží kopii do HBCluster.addons_preset (pozdější změna presetu ji nezmění),
  úloha     – HBCluster.addons (ruční volba v editoru; DTS i dřívější HBCluster.dts_hd_mode z 2.16.0-dev.3).
Úloha, která se řídí Nastavením, dostane jeho změnu i ve frontě (Manager posílá workeru hodnoty až při přidělení).

Odchylky od Nastavení (R5): statické (z dat úlohy – ruční volba, preset, odebraná záložní AC3, vypnuté odstranění
prokládání) z Job.hbc_meta (meta_of – počítá se při změně úlohy, karta pak nečte celé zadání); za běhu (Pre-Mux
neproběhl a proč, LPCM 1:1 přes HandBrake …) hlásí worker do Job.hbc_devs. Po dokončení se statické zmrazí. Obojí ukáže
karta úlohy ve Frontě i v Dokončených (serialize_job → devs); „Převést bez Pre-Muxu“ = sloupec Job.no_premux.

Jen čisté funkce nad daty úlohy; Nastavení čte z manager_core.AppState."""

import json
import re

import manager_core as mc
import hb_encoders as hbe  # po manager_core – ten přidá složku workers do cesty
import prep_rules as pr

KEYS = ("lpcm", "dts", "forced", "clean")
TRACK_FLAGS = ("hearing_impaired", "original", "comment", "visual_impaired")      # = klíče worker_core.TRACK_FLAGS
DTS_MODES = ("keep_both", "merge")
ORIGINS = ("settings", "preset", "manual")
NO_PREMUX_MIN_WORKER = "2.16.0-dev.14"     # „Převést bez Pre-Muxu“ a ruční LPCM 1:1 u stopy (copy:pcm) umí worker od dev.14


def _bool(v):
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)) and v in (0, 1):
        return bool(v)
    if isinstance(v, str) and v.strip().lower() in ("true", "false", "1", "0", "on", "off", "yes", "no"):
        return v.strip().lower() in ("true", "1", "on", "yes")
    return None


def _norm(key: str, v):
    if key == "dts":
        s = str(v or "").strip().lower()
        return s if s in DTS_MODES else None
    return _bool(v)


def sanitize(d, keys=KEYS) -> dict:
    """Jen známé doplňky s platnou hodnotou (z prohlížeče, presetu, úlohy)."""
    out = {}
    if isinstance(d, dict):
        for k in keys:
            if k in d:
                v = _norm(k, d[k])
                if v is not None:
                    out[k] = v
    return out


def settings_values() -> dict:
    a = mc.AppState
    return {"lpcm": bool(getattr(a, "lpcm_passthru", True)),
            "dts": "merge" if str(getattr(a, "dts_hd_mode", "keep_both")) == "merge" else "keep_both",
            "forced": bool(getattr(a, "auto_extract_forced_subs", True)),
            "clean": bool(getattr(a, "auto_clean_empty_subs", True))}


def preset_values(preset: dict) -> dict:
    """Výjimky presetu (preset["HBCluster"]["addons"]); export do HandBrake klíč HBCluster vynechá."""
    hbc = (preset or {}).get("HBCluster") if isinstance(preset, dict) else None
    return sanitize(hbc.get("addons")) if isinstance(hbc, dict) else {}


def preset_ac3_rules(preset: dict) -> dict:
    """Výjimka presetu pro záložní AC3 (preset["HBCluster"]["addons"]["ac3"] – klíče pravidel stop ac3_*)."""
    hbc = (preset or {}).get("HBCluster") if isinstance(preset, dict) else None
    a = (hbc or {}).get("addons") if isinstance(hbc, dict) else None
    d = (a or {}).get("ac3") if isinstance(a, dict) else None
    if not isinstance(d, dict):
        return {}
    out = {}
    for k in ("ac3", "ac3_scope", "ac3_2ch", "ac3_dts", "ac3_reuse"):
        if k in d:
            out[k] = d[k]
    return out


def item_of(payload):
    """Položka fronty (dict) i z úlohy uložené jako seznam."""
    if isinstance(payload, list):
        return payload[0] if payload and isinstance(payload[0], dict) else {}
    return payload if isinstance(payload, dict) else {}


def job_manual(item) -> dict:
    hbc = (item_of(item).get("HBCluster") or {})
    m = sanitize(hbc.get("addons"))
    if "dts" not in m and str(hbc.get("dts_hd_mode") or "") in DTS_MODES:
        m["dts"] = str(hbc["dts_hd_mode"])          # volba Sloučit / Rozdělit z 2.16.0-dev.3
    return m


def job_preset(item) -> dict:
    return sanitize((item_of(item).get("HBCluster") or {}).get("addons_preset"))


def effective(item, settings: dict = None) -> dict:
    """{klíč: {"v": hodnota, "o": původ, "s": Nastavení, "p": preset (None = preset ji nemá)}}."""
    s = settings or settings_values()
    p = job_preset(item)
    m = job_manual(item)
    out = {}
    for k in KEYS:
        if k in m:
            v, o = m[k], "manual"
        elif k in p:
            v, o = p[k], "preset"
        else:
            v, o = s[k], "settings"
        out[k] = {"v": v, "o": o, "s": s[k], "p": p.get(k)}
    return out


def values(item) -> dict:
    return {k: e["v"] for k, e in effective(item).items()}


def inherited(item, key: str):
    """Hodnota bez ruční volby (preset, jinak Nastavení) – ruční volba shodná s ní se neukládá."""
    p = job_preset(item)
    return p[key] if key in p else settings_values()[key]


def set_manual(item: dict, addons: dict):
    """Ruční volby z editoru (lpcm, forced, clean) do HBCluster.addons; volba shodná se zděděnou hodnotou se neukládá,
    aby úloha dál sledovala preset / Nastavení. DTS řídí dts_mode editoru (HBCluster.dts_hd_mode)."""
    hbo = item.setdefault("HBCluster", {})
    cur = sanitize(addons, ("lpcm", "forced", "clean"))
    keep = {k: v for k, v in cur.items() if v != inherited(item, k)}
    if keep:
        hbo["addons"] = keep
    else:
        hbo.pop("addons", None)


def snapshot_preset(item: dict, preset: dict):
    """Při vzniku úlohy z presetu: kopie výjimek presetu (pozdější změna presetu úlohu nezmění)."""
    pv = preset_values(preset)
    hbo = item.setdefault("HBCluster", {})
    if pv:
        hbo["addons_preset"] = pv
    else:
        hbo.pop("addons_preset", None)


def job_has_manual_pcm(item) -> bool:
    """Úloha má u stopy ruční „LPCM 1:1“ (copy:pcm) – umí ho worker od 2.16.0-dev.14 (starší by stopu z Blu-ray
    zahodil – HandBrake LPCM z disku zkopírovat neumí)."""
    t = item_of(item).get("Task") or {}
    for a in t.get("AudioTracks") or []:
        if str(((a or {}).get("Encoder") or {}).get("ShortName") or "") == "copy:pcm":
            return True
    return False


def worker_version_ok(version: str) -> bool:
    """Worker umí ruční LPCM 1:1 i „Převést bez Pre-Muxu“ (≥ 2.16.0-dev.14) – pak se obsah úlohy nemusí číst."""
    try:
        return mc._version_tuple(str(version or "")) >= mc._version_tuple(NO_PREMUX_MIN_WORKER)
    except Exception:
        return False


def worker_ok_for(item, version: str, no_premux: bool = False) -> bool:
    """Dostane worker této verze úlohu? (ruční LPCM 1:1 u stopy, Převést bez Pre-Muxu → worker ≥ 2.16.0-dev.14)"""
    if not (no_premux or job_has_manual_pcm(item)):
        return True
    try:
        return mc._version_tuple(str(version or "")) >= mc._version_tuple(NO_PREMUX_MIN_WORKER)
    except Exception:
        return False


# ------------------------------------------------------------------------------ odchylky od Nastavení (R5)
def _is_pcm(st: dict) -> bool:
    try:
        import hb_catalog as hc
        return hc.is_pcm_source(st or {})
    except Exception:
        return False


def _enc_short(t: dict) -> str:
    e = t.get("Encoder")
    return str((e.get("ShortName") if isinstance(e, dict) else e) or "").strip().lower()


def meta_of(payload) -> str:
    """Souhrn dat úlohy pro odchylky (Job.hbc_meta) – počítá se, když se úloha změní (import, úprava, dokončení),
    karta úlohy pak nemusí číst celé zadání: {"m": ruční doplňky, "p": z presetu, "pcm": má LPCM, "pc": stop LPCM
    převedených na jiný kodek (volba u stopy), "an": záložních AC3 podle pravidel, "ac": záložních AC3 teď, "ao": preset
    záložní AC3 vypnul (True) nebo úloha „Přesně jako HandBrake“ ("manual"), "di": prokládaný bez filtru, "dn": není co slučovat}."""
    it = item_of(payload)
    if not it:
        return ""
    t = it.get("Task") or {}
    tracks = [a for a in (t.get("AudioTracks") or []) if isinstance(a, dict)]
    hbc = it.get("HBCluster") or {}
    sti = it.get("SourceTitleInfo") or {}
    m = {"m": job_manual(it), "p": job_preset(it),
         "pcm": any(_is_pcm(a.get("ScannedTrack") or {}) for a in tracks),
         "pc": sum(1 for a in tracks if _is_pcm(a.get("ScannedTrack") or {}) and (a.get("HBC") or {}).get("role") != "ac3"
                   and _enc_short(a) not in ("copy", "copy:pcm")),
         "an": int(hbc.get("ac3_n") or 0),
         "ac": sum(1 for a in tracks if (a.get("HBC") or {}).get("role") == "ac3"),
         "ao": "manual" if hbc.get("ac3_off_job") else bool(hbc.get("ac3_off_preset")),
         "di": bool((sti.get("HBC") or {}).get("InterlaceDetected") and not int(t.get("DeinterlaceFilter") or 0)
                    and hbc.get("origin") == "web")}
    if isinstance(hbc.get("grain"), dict) and hbc["grain"].get("s") is not None:
        m["gr"] = hbc["grain"]                  # změřené zrno pro Frontu a Dokončené (job_editor.grain_mark, 2.20.0-dev.17)
    if hbc.get("part"):
        m["part"] = str(hbc["part"])            # bonus nebo díl z disku (2.19.0-dev.7) – film po ní převedený není (prep._not_whole)
    if "dts" in m["m"] and not pr.dts_merged_cores({"AudioTracks": tracks}):
        m["dn"] = True                          # úloha žádné jádro DTS vedle DTS-HD MA nemá – volba nic nemění (2.16.0-dev.27)
    return json.dumps(m, separators=(",", ":"))


def static_devs_from_meta(meta) -> list:
    """Odchylky z dat úlohy (ruční volba, preset) proti dnešnímu Nastavení: [{"k": kód, "o": původ}]. Kódy odpovídají
    textům dev_<k> (locales.js): lpcm_off / lpcm_on, lpcm_conv, dts_merge / dts_split, forced_on / forced_off, clean_on /
    clean_off, ac3_removed, ac3_off, deint_off."""
    try:
        d = json.loads(meta) if isinstance(meta, str) and meta else (meta or {})
    except ValueError:
        return []
    if not isinstance(d, dict):
        return []
    s = settings_values()
    man, pre = sanitize(d.get("m")), sanitize(d.get("p"))
    out = []
    for k in KEYS:
        if k in man:
            v, o = man[k], "manual"
        elif k in pre:
            v, o = pre[k], "preset"
        else:
            continue
        if v == s[k] or (k == "lpcm" and not d.get("pcm")) or (k == "dts" and d.get("dn")):
            continue
        code = ("dts_merge" if v == "merge" else "dts_split") if k == "dts" else "%s_%s" % (k, "on" if v else "off")
        out.append({"k": code, "o": o})
    # stopa LPCM převedená na jiný kodek (volba „Převést“ u stopy, nebo kodek z fronty HandBrake), i když LPCM 1:1 platí (V8)
    lp_on = man.get("lpcm", pre.get("lpcm", s["lpcm"]))
    if int(d.get("pc") or 0) and lp_on:
        out.append({"k": "lpcm_conv", "o": "manual", "p": {"n": int(d["pc"])}})
    if int(d.get("an") or 0) > int(d.get("ac") or 0):
        out.append({"k": "ac3_removed", "o": "manual"})
    if d.get("ao"):
        # záložní AC3 vypnutá presetem (okno presetu), nebo u úlohy „Přesně jako HandBrake“ (2.16.0-dev.17)
        out.append({"k": "ac3_off", "o": "manual" if d.get("ao") == "manual" else "preset"})
    if d.get("di") and bool(getattr(mc.AppState, "prep_interlace_auto", True)):
        out.append({"k": "deint_off", "o": "manual"})
    return out


def grain_of(meta) -> dict:
    """Změřené zrno úlohy pro web; {} = neměřilo se."""
    g = _store(meta).get("gr") if '"gr":' in (meta or "") else None
    return g if isinstance(g, dict) else {}


def static_devs(payload) -> list:
    return static_devs_from_meta(meta_of(payload))


# ------------------------------------------------------------------------------ plán výsledku (2.16.0-dev.18, N9)
PLAN_FORMAT = 1
DV_ENCODERS = ("x265_10bit", "svt_av1_10bit", "vt_h265_10bit")     # stejné jako HB_DV_ENCODERS workeru


def plan_of(payload) -> str:
    """Plán výsledku úlohy (Job.hbc_plan): stopy, které vzniknou, stejně jako v Přípravě (prep_rules.tracks_summary
    včetně LPCM 1:1, sloučení DTS a záložní AC3) + titul disku. Karta ve Frontě, detail úlohy a Dokončené pak ukazují
    totéž co Příprava a editor. Počítá se, když se úloha změní (jako hbc_meta); „“ = fronta bez rozpoznaných stop
    (formát libhb) – web ukáže jen počty."""
    it = item_of(payload)
    t = it.get("Task") if isinstance(it.get("Task"), dict) else {}
    if not isinstance(t.get("AudioTracks"), list):
        return ""
    eff = effective(it)
    ts = pr.tracks_summary(t, eff["lpcm"], eff["dts"], pr.forced_numbers(it.get("SourceTitleInfo")))
    # jen vyplněné údaje (plán jde do webu s každou úlohou fronty)
    d = {k: [{a: b for a, b in x.items() if b not in ("", 0, False, None)} for x in ts[k]] for k in ("audio", "subs")}
    d["f"] = PLAN_FORMAT
    sti = it.get("SourceTitleInfo") if isinstance(it.get("SourceTitleInfo"), dict) else {}
    try:
        n = int(t.get("Title") or sti.get("TitleNumber") or 0)
    except (TypeError, ValueError):
        n = 0
    if n > 0:
        d["title"] = n
    # Dolby Vision ve zdroji (sken HandBrake, i fronta z HandBrake GUI) a kodér, který ho umí zapsat (2.16.0-dev.28);
    # ne, když ji uživatel v editoru vypnul (Video → HDR: Žádná / jen HDR10+, 2.16.0-dev.30)
    hbc = it.get("HBCluster") if isinstance(it.get("HBCluster"), dict) else {}
    hdr = hbc.get("hdr")
    dv_off = isinstance(hdr, int) and not isinstance(hdr, bool) and hdr in (0, 2)
    if not dv_off and str(hbe.canonical_encoder_id(t.get("VideoEncoder")) or "") in DV_ENCODERS:
        if (sti.get("ColorInformation") if isinstance(sti.get("ColorInformation"), dict) else {}).get("DBV"):
            d["dv"] = 1
        elif hbc.get("disc_dv"):
            # UHD disk: Dolby Vision uvidí HandBrake až po Pre-Muxu – jen pro přidělení úlohy, web ho nevidí (plan_view)
            d["ddv"] = 1
    pl = str(sti.get("Playlist") or "").strip().lower()
    if pl:
        d["pl"] = pl[:24]
    return json.dumps(d, ensure_ascii=False, separators=(",", ":"))


def plan_view(raw) -> dict:
    """Uložený plán pro web ({} = není)."""
    d = _store(raw)
    return {k: d[k] for k in ("audio", "subs", "title", "pl", "dv") if k in d} if int(d.get("f") or 0) == PLAN_FORMAT else {}


def lpcm_kept(lpcm_muxed, devs_raw) -> int:
    """Kolik stop LPCM skončilo ve výsledku 1:1: vložené FFmpegem po převodu (hlášení workeru lpcm_tracks_muxed) a uložené
    kodekem PCM 24 bit HandBrake při převodu přímo z disku bez Pre-Muxu (odchylka za běhu „lpcm_hb“)."""
    try:
        n = max(0, int(lpcm_muxed or 0))
    except (TypeError, ValueError):
        n = 0
    for x in runtime_devs(_store(devs_raw).get("rt")):
        if x.get("k") == "lpcm_hb":
            try:
                n += max(1, int((x.get("p") or {}).get("n") or 1))
            except (TypeError, ValueError):
                n += 1
    return n


def freeze_plan(raw, lpcm_n=None) -> str:
    """Po dokončení: kroky „podle Nastavení“ (auto) nahradit tím, co platilo při převodu – pozdější změna Nastavení plán
    hotové úlohy nezmění. lpcm_n = počet stop LPCM, které ve výsledku zůstaly 1:1 (lpcm_kept; None = podle Nastavení)."""
    d = _store(raw)
    if int(d.get("f") or 0) != PLAN_FORMAT:
        return raw or ""
    s = settings_values()
    for a in d.get("audio") or []:
        if not isinstance(a, dict):
            continue
        if a.get("lpcm") == "auto":
            keep = s["lpcm"] if lpcm_n is None else int(lpcm_n) > 0
            a["lpcm"] = "keep" if keep else ("drop" if a.get("sib") else "conv")
        for k in ("core", "merged"):
            if a.get(k) == "auto":
                if s["dts"] == "merge":
                    a[k] = "drop"
                else:
                    a.pop(k)
    return json.dumps(d, ensure_ascii=False, separators=(",", ":"))


def out_tracks(d) -> str:
    """Skutečné stopy výsledku, jak je worker přečetl z hotového souboru (ffprobe při kontrole výstupu), a od 2.16.0-dev.29
    obraz (video: src = zdroj, exp = co HandBrake slíbil, out = soubor, why, warn) – jen známé tvary."""
    if not isinstance(d, dict):
        return ""
    def _s(x, n):
        return str(x or "").strip()[:n]
    def _i(x):
        try:
            return max(0, min(int(float(x or 0)), 100_000_000))
        except (TypeError, ValueError):
            return 0
    def _lg(x):
        # MKV může mít kód B („cze“), plán má T („ces“)
        v = _s(x, 8).lower().split("-")[0]
        return ds_lang.get(v, v) or "und"
    def _fl(x):
        # příznaky stopy ze zdroje (2.17.0-dev.7): pro neslyšící, původní, komentář, popis pro nevidomé
        lst = [k for k in TRACK_FLAGS if isinstance(x.get("fl"), list) and k in x["fl"]]
        return {"fl": lst} if lst else {}
    from disc_structure import _LANG_B_TO_T as ds_lang
    a = [{"lang": _lg(x.get("lang")), "codec": _s(x.get("codec"), 24), "ch": _i(x.get("ch")), "br": _i(x.get("br")),
          "title": _s(x.get("title"), 80), "def": bool(x.get("def")), **_fl(x), **({"gap": 1} if x.get("gap") else {})}
         for x in (d.get("audio") or [])[:40] if isinstance(x, dict)]
    b = [{"lang": _lg(x.get("lang")), "codec": _s(x.get("codec"), 24), "title": _s(x.get("title"), 80),
          "forced": bool(x.get("forced")), "def": bool(x.get("def")), **_fl(x)}
         for x in (d.get("subs") or [])[:60] if isinstance(x, dict)]
    # obraz (2.16.0-dev.29): zdroj, slib HandBrake a hotový soubor z kontroly obrazu workeru (picture_check)
    def _pic(x):
        x = x if isinstance(x, dict) else {}
        o = {k: _s(x.get(k), 8) for k in ("t", "p", "dv") if x.get(k)}
        if x.get("b"):
            o["b"] = min(_i(x.get("b")), 16)
        o.update({k: 1 for k in ("md", "cll", "h10p") if x.get(k)})
        return o
    v = d.get("video") if isinstance(d.get("video"), dict) else {}
    vid = {k: _pic(v.get(k)) for k in ("src", "exp", "out") if isinstance(v.get(k), dict)}
    if vid:
        why = {k: _s(x, 8) for k, x in (v.get("why") if isinstance(v.get("why"), dict) else {}).items() if k in ("dv", "h10p")}
        warn = list(dict.fromkeys(x for x in (v.get("warn") if isinstance(v.get("warn"), list) else [])
                                  if isinstance(x, str) and re.fullmatch(r"[a-z0-9_]{1,12}", x)))[:8]
        vid.update({k: x for k, x in (("why", why), ("warn", warn), ("frames", _i(v.get("frames")))) if x})
    out = {"audio": a, "subs": b, **({"video": vid} if vid else {})}
    return json.dumps(out, ensure_ascii=False, separators=(",", ":")) if (a or b or vid) else ""


def runtime_devs(lst) -> list:
    """Odchylky za běhu od workeru – jen známé tvary, nejvýš 12."""
    out = []
    for x in lst if isinstance(lst, list) else []:
        if not isinstance(x, dict) or not str(x.get("k") or "").strip():
            continue
        p = x.get("p") if isinstance(x.get("p"), dict) else {}
        out.append({"k": str(x["k"])[:40], "info": bool(x.get("info")),
                    "p": {str(k)[:12]: (v if isinstance(v, (int, float)) and not isinstance(v, bool) else str(v)[:60])
                          for k, v in list(p.items())[:8]}})
    return out[:12]


def _store(raw) -> dict:
    try:
        d = json.loads(raw) if isinstance(raw, str) and raw else {}
    except ValueError:
        d = {}
    return d if isinstance(d, dict) else {}


def store_runtime(raw, lst) -> str:
    """Odchylky od workeru (hlášení průběhu / dokončení) do Job.hbc_devs; přepíše předchozí hlášení téhož běhu."""
    d = _store(raw)
    d["rt"] = runtime_devs(lst)
    d.pop("st", None)
    return json.dumps(d, ensure_ascii=False) if (d.get("rt") or d.get("pm")) else ""


def store_premux_known(raw, fail) -> str:
    """Pre-Mux, který se u tohoto titulu už nepovedl a teď se přeskočí (prep.premux_fail_for); None = zkusí se, záznam pryč."""
    d = _store(raw)
    d.pop("pm", None)
    if fail:
        d["pm"] = {"why": "clips"} if fail["why"] == "clips" else {"why": "known", "w": f"#{fail['job_id']}"}
    return json.dumps(d, ensure_ascii=False) if any(d.get(k) for k in ("rt", "st", "pm")) else ""


def freeze_static(raw, meta) -> str:
    """Po dokončení se statické odchylky zmrazí (Dokončené ukazují stav při převodu, ne dnešní Nastavení)."""
    d = _store(raw)
    d["st"] = static_devs_from_meta(meta)
    return json.dumps(d, ensure_ascii=False) if any(d.get(k) for k in ("rt", "st", "pm")) else ""


def job_devs(meta, raw, no_premux: bool = False) -> list:
    """Odchylky pro kartu úlohy: statické (zmrazené po dokončení, jinak proti dnešnímu Nastavení) + za běhu."""
    d = _store(raw)
    st = d["st"] if isinstance(d.get("st"), list) else static_devs_from_meta(meta)
    st = [x for x in st if isinstance(x, dict)]
    if no_premux and not any(x.get("k") == "premux_skip" for x in st):
        st = st + [{"k": "premux_skip", "o": "manual", "p": {"why": "user"}}]
    elif isinstance(d.get("pm"), dict):
        st = st + [{"k": "premux_skip", "p": d["pm"]}]
    seen = {(x.get("k"), (x.get("p") or {}).get("why", "")) for x in st}
    rt = [x for x in runtime_devs(d.get("rt")) if (x["k"], (x.get("p") or {}).get("why", "")) not in seen]
    return st + rt
