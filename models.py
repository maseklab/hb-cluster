# ==============================================================================
# HB CLUSTER MANAGER - DATABASE MODELS (models.py v2.11.4K)
# ==============================================================================

from sqlalchemy import Column, Integer, BigInteger, String, Float, DateTime, Boolean, Index
from database import Base
import datetime
from sqlalchemy.ext.mutable import MutableDict
from sqlalchemy.types import JSON


class Job(Base):
    __tablename__ = "jobs"
    __table_args__ = (
        Index("ix_jobs_status_priority", "status", "priority", "created_at", "id"),
        Index("ix_jobs_status_completed", "status", "completed_at"),
        Index("ix_jobs_status_worker", "status", "worker_name"),
        # Čísla úloh se nikdy nepoužijí znovu (2.14): workery úlohy poznají jen podle čísla – bez AUTOINCREMENT by SQLite
        # po smazání posledních úloh dal novým úlohám stejná čísla a hotový výstup nebo rozběhnutý převod smazané úlohy
        # by se přiřadil nové. Starší databáze převede jednou manager_core.ensure_jobs_ids_never_reused().
        {"sqlite_autoincrement": True},
    )

    id = Column(Integer, primary_key=True, index=True)
    job_hash = Column(String, unique=True, index=True, nullable=True)
    original_filename = Column(String, index=True)
    source_path = Column(String)
    dest_path = Column(String)

    hb_json_payload = Column(MutableDict.as_mutable(JSON))
    hb_creation_time = Column(String, nullable=True)

    # WAITING, STAGING, PREMUX, IN_PROGRESS, COPYING, WAITING_DISK, PAUSED, COMPLETED, ERROR, CANCELLED
    status = Column(String, default="WAITING", index=True)
    is_paused = Column(Boolean, default=False)
    progress = Column(Float, default=0.0)

    worker_name = Column(String, nullable=True, index=True)
    worker_version = Column(String, nullable=True)
    priority = Column(Integer, default=10, index=True)
    attempt_count = Column(Integer, default=0)
    created_at = Column(DateTime, default=datetime.datetime.utcnow)

    # === Čisté číselné metriky průběhu převodu ===
    fps_current = Column(Float, default=0.0)
    fps_avg = Column(Float, default=0.0)
    speed_mbps = Column(Float, default=0.0)
    elapsed_sec = Column(Integer, default=0)
    eta_sec = Column(Integer, default=0)
    transferred_bytes = Column(BigInteger, default=0)
    is_net_fallback = Column(Boolean, default=False)
    net_fallback_reason = Column(String, nullable=True)

    # === Čisté číselné výsledky převodu (velikost a čas) ===
    src_size_bytes = Column(BigInteger, default=0)
    out_size_bytes = Column(BigInteger, default=0)
    duration_sec = Column(Integer, default=0)
    completed_at = Column(DateTime, nullable=True, index=True)

    # === Bitrate telemetrie (v kb/s) a pokročilý post-processing ===
    v_bitrate_in_kbps = Column(Integer, default=0)
    a_bitrate_in_kbps = Column(Integer, default=0)
    v_bitrate_out_kbps = Column(Integer, default=0)
    a_bitrate_out_kbps = Column(Integer, default=0)
    mkv_stats_written = Column(Boolean, default=False)
    lpcm_Tracks_muxed = Column(Integer, default=0)
    premux_applied = Column(Boolean, default=False)
    premux_status = Column(String, default="")        # OK, FALLBACK, OFF, TRYING
    disk_hold_reason = Column(String, nullable=True)  # Detail při pozdržení úlohy (WAITING_DISK)

    # === Strukturované stavy titulků a chyb ===
    subs_removed = Column(Integer, default=0)
    subs_status = Column(String, nullable=True)       # OK, CLEANED, ERROR, ANALYZE_ERR
    error_code = Column(String, nullable=True)        # ERR_SOURCE_MISSING, ERR_NAS_UNREACHABLE, ERR_NETWORK_LOST, ERR_HB_FAILED, ERR_ZOMBIE_TIMEOUT, ERR_LOST_CONNECTION
    error_detail = Column(String, nullable=True)

    # === Předpočítané parametry videa a stop (umožňují defer(hb_json_payload)) ===
    res_in = Column(String, nullable=True)
    res_out = Column(String, nullable=True)
    video_duration_sec = Column(Float, default=0.0)
    preset_name = Column(String, nullable=True, index=True)
    encoder_summary = Column(String, nullable=True)

    video_encoder = Column(String, nullable=True)
    video_preset = Column(String, nullable=True)
    video_rf = Column(Float, nullable=True)
    audio_count = Column(Integer, default=0)
    subs_count = Column(Integer, default=0)
    dup_key = Column(String, nullable=True, index=True)
    is_disc_source = Column(Boolean, default=False)
    burned_subs = Column(Integer, default=-1)
    range_duration_sec = Column(Float, default=-1.0)   # část filmu (s), 0 = celý film, -1 = ještě nespočítáno (2.14)
    eta_feat = Column(String, nullable=True)        # 2.14: rysy úlohy pro odhad času (pixely, filtry, víc průchodů)
    # 2.16.0-dev.14 (R5, R14): odchylky od Nastavení – souhrn zadání pro kartu (addons.meta_of), odchylky za běhu od
    # workeru a ruční „Převést bez Pre-Muxu“
    hbc_meta = Column(String, nullable=True)
    hbc_devs = Column(String, nullable=True)
    no_premux = Column(Boolean, default=False)
    # 2.16.0-dev.18 (N9): plán výsledku (stopy, které vzniknou – addons.plan_of) a skutečné stopy hotového souboru, jak je
    # worker přečetl při kontrole výstupu (addons.out_tracks)
    hbc_plan = Column(String, nullable=True)
    hbc_out = Column(String, nullable=True)
    hb_min = Column(String, nullable=True)        # 2.17.0-dev.1: úloha potřebuje HandBrake aspoň této verze („1.12“)
    # 2.19.0-dev.3: Zařazení ve frontě (chytrá fronta, smart_queue.py)
    run_when = Column(Integer, default=0)         # 0 podle plánu, 1 jako další, 2 hned teď, -1 až nakonec
    pin_mode = Column(String, default="")         # "only" = jen na workerech v pin_workers, "not" = kromě nich, "" = kdekoli
    pin_workers = Column(String, default="")      # JSON – jména workerů
    frozen_for = Column(Integer, default=0)       # převod pozastavený kvůli „Hned teď“ úlohy N; -N = uživatel ho mezitím pustil dál
    cut_ok = Column(Boolean, default=False)       # převést, i když zdroj není celý (2.20.0-dev.7, source_check.py)
    due_at = Column(Integer, default=0)           # 2.20.0-dev.4: Hotovo do – termín (sekundy od epochy), 0 = bez termínu
    enc_worker = Column(String, nullable=True)    # 2.20.0-dev.8: kdo film převedl, když hotový soubor drží jiný worker (handover.py)


# Alias pro sjednocený přístup k LPCM atributu
if hasattr(Job, "lpcm_Tracks_muxed") and not hasattr(Job, "lpcm_tracks_muxed"):
    Job.lpcm_tracks_muxed = Job.lpcm_Tracks_muxed


class WorkerPolicy(Base):
    __tablename__ = "worker_policies"

    worker_name = Column(String, primary_key=True, index=True)
    max_slots = Column(Integer, default=4)
    capability = Column(String, default="all")
    allow_4k = Column(Boolean, default=True)
    prioritize_4k = Column(Boolean, default=False)
    is_enabled = Column(Boolean, default=True)
    use_local_temp = Column(Boolean, default=True)
    staging_mode = Column(String, default="Všechny formáty")
    power_mode = Column(String, default="AUTO")
    custom_cores = Column(String, default="")
    gpu_slots = Column(Integer, default=1)   # úlohy na grafice zároveň na každé grafice (2.14), 0 = grafiku nebere
    gpu_slots_dev = Column(String, nullable=True)   # 2.14: sloty po výrobcích grafiky, JSON {"nvidia": 1, "intel": 2}; chybí = gpu_slots
    # Servisní úlohy (2.16.0-dev.6, sken Nových úloh na workeru): „Pomáhat s přípravou úloh“ busy = i během převodu
    # (výchozí), idle = jen když nepřevádí, off = ne; svc_paused = i když má worker vypnutý příjem / NIGHT mimo svůj čas
    svc_help = Column(String, default="busy")
    svc_paused = Column(Boolean, default=False)
    night_hours = Column(String, default="")        # 2.19.0-dev.4: od–do režimu NIGHT („22:00-06:00“), prázdné = výchozí
    tune = Column(String, default="")               # 2.19.0-dev.6: výsledek krátkého testu rychlosti, JSON (worker_tune.py)


class WorkerInfo(Base):
    """Poslední známé údaje o workeru pro jeho kartu, když je offline (2.15.0-dev.21): systém, architektura, verze,
    procesor a grafika z posledního hlášení. Hlášení workerů drží Manager jen v paměti, takže po restartu u offline
    workeru nic nevěděl (karta ukazovala Windows, „v?“ a 8 vláken). Slouží jen k zobrazení – přidělování úloh se řídí
    živým hlášením workeru."""
    __tablename__ = "worker_info"

    worker_name = Column(String, primary_key=True, index=True)
    info = Column(String, default="")               # JSON: {"telemetry": {"diag": {…}, "cores": …}, "version": "…", "ts": …}
    updated_at = Column(DateTime, default=datetime.datetime.utcnow)


class EncodeSample(Base):
    """Jedna dokončená úloha pro odhad času převodu (2.14): rychlost workeru s daným kodérem a nastavením."""
    __tablename__ = "encode_samples"

    id = Column(Integer, primary_key=True, index=True)
    job_id = Column(Integer, index=True)
    worker_name = Column(String, index=True)
    encoder = Column(String, index=True)
    preset = Column(String, default="")
    rf = Column(Float, nullable=True)
    px = Column(Integer, default=0)                 # odhad pixelů výstupního snímku (po ořezu)
    filters = Column(String, default="")            # zapnuté náročné filtry (nlmeans, deint, …)
    multipass = Column(Boolean, default=False)
    dur_sec = Column(Float, default=0.0)            # převáděná délka videa (část filmu nebo celý)
    enc_sec = Column(Float, default=0.0)            # čistý čas převodu (bez kopírování a pauz)
    wall_sec = Column(Float, default=0.0)           # celý čas úlohy na workeru (vč. kopírování)
    src_bytes = Column(BigInteger, default=0)
    partial = Column(Boolean, default=False)
    conc = Column(Float, nullable=True)             # průměrný počet souběžných úloh ve stejné řadě (CPU / grafika)
    util = Column(Float, nullable=True)             # vytížení HandBrake (CPU nebo video kodér grafiky) v %
    io_bound = Column(Boolean, default=False)       # převod brzdilo něco jiného (síť, disk) – menší váha
    power_mode = Column(String, default="")
    threads = Column(Integer, default=0)
    legacy = Column(Boolean, default=False)         # doplněno z historie (méně přesné)
    pred_sec = Column(Float, default=-1.0)          # odhad v okamžiku přidělení (přesnost odhadů)
    # 2.19.0-dev.1: co ještě o délce převodu rozhoduje (eta_model.py) a jak dlouho trvaly ostatní fáze
    kind = Column(String, nullable=True)            # preset bez rozlišení („analog“, „digital“…)
    res_in = Column(String, default="")
    src_kbps = Column(Integer, default=0)           # datový tok obrazu zdroje
    thr_share = Column(Float, default=0.0)          # s jakým podílem vláken worker převáděl (režim výkonu), 0 = neví se
    series = Column(String, default="")             # díly jedné série mají stejný klíč
    src_key = Column(String, default="")            # stejný zdroj = stejný klíč
    stage_sec = Column(Float, nullable=True)        # kopie zdroje, Pre-Mux a uložení výsledku (NULL = neměřeno)
    premux_sec = Column(Float, nullable=True)
    save_sec = Column(Float, nullable=True)
    out_bytes = Column(BigInteger, default=0)
    # 2.20.0-dev.1: změřené zrno v rozlišení výsledku a střední jas filmu (NULL = neměřeno)
    grain = Column(Float, nullable=True)
    luma = Column(Float, nullable=True)
    opts = Column(String, nullable=True)            # nastavení kodéru, které se liší od presetů HB Clusteru (eta_model.opts_key, 2.20.0-dev.17), "" = neliší
    created_at = Column(DateTime, default=datetime.datetime.utcnow, index=True)


class PrepSource(Base):
    """Zdroj v záložce Nové úlohy (2.16.0): soubor, ISO nebo složka disku v Inputs, který se načítá pro založení úloh
    ve webu. Souhrn pro tabulku (info) a časy fází (timings) jsou JSON; celá struktura a výsledek skenu HandBrake leží
    v mezipaměti /data/prep/cache (cache_key). Tabulka úloh se tím nemění."""
    __tablename__ = "prep_sources"

    id = Column(Integer, primary_key=True, index=True)
    rel_path = Column(String, unique=True, index=True)  # cesta relativně k Inputs (oddělovač /)
    kind = Column(String, default="file")          # file, bd, dvd, iso (před načtením), iso_bd, iso_dvd
    name = Column(String, default="")
    size_bytes = Column(BigInteger, default=0)
    mtime = Column(Float, default=0.0)
    status = Column(String, default="waiting", index=True)   # waiting, reading, scan_wait, scanning, ready, error, cancelled, missing
    detail = Column(String, default="")            # chyba / poznámka ke stavu
    info = Column(String, default="")              # JSON – souhrn pro řádek tabulky
    timings = Column(String, default="")           # JSON – časy fází v ms (struktura, sken HandBrake, mezipaměť)
    cache_key = Column(String, default="")
    sort_order = Column(Integer, default=0, index=True)
    added_at = Column(DateTime, default=datetime.datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.datetime.utcnow)
    missing_since = Column(Float, default=0.0)     # 2.16.0-dev.4: kdy zdroj zmizel z Inputs (automatický úklid seznamu)
    # 2.16.0-dev.5: výběr titulů disku (zaškrtnuté tituly, druh a název bonusů, edice, Přehrát vše, potvrzená verze
    # filmu, bonusový disk k filmu) a souhrn rozboru titulů pro tabulku – JSON (job_editor.sel_of)
    titles_sel = Column(String, default="")


class PrepDone(Base):
    """Převedený zdroj (2.16.0-dev.4): po dokončení každé úlohy (i importované z HandBrake GUI) se uloží cesta jejího
    zdroje. Stav „Převedeno“ v Nových úlohách pak nezávisí na mazání historie Dokončených."""
    __tablename__ = "prep_done"

    id = Column(Integer, primary_key=True, index=True)
    path_key = Column(String, index=True)          # cesta zdroje úlohy: malá písmena, oddělovač /, bez BDMV / VIDEO_TS
    job_id = Column(Integer, unique=True, index=True)
    out_name = Column(String, default="")          # název hotového souboru (bez složky)
    done_at = Column(DateTime, default=datetime.datetime.utcnow)
    part = Column(Integer, default=0)              # 1 = bonus nebo díl z disku (2.19.0-dev.7), 2 = jen kousek filmu na zkoušku (2.20.0-dev.17)


class PremuxFail(Base):
    """Titul disku, u kterého se Smart Pre-Mux nepovedl z důvodu, který se zopakuje (2.19.0-dev.1). Další úloha ze stejného zdroje
    ho přeskočí, dokud ji nebere novější worker nebo není novější sada nástrojů; Načíst znovu v Přípravě záznam smaže."""
    __tablename__ = "premux_fails"

    id = Column(Integer, primary_key=True, index=True)
    path_key = Column(String, index=True)          # cesta zdroje jako v prep_done
    title_key = Column(String, default="")         # playlist („00800“), jinak číslo titulu („t3“)
    why = Column(String, default="")               # clips, mkvmerge, tracks, failed (viz worker_core.premux_skip_params)
    job_id = Column(Integer, index=True)
    worker_version = Column(String, default="")
    toolset = Column(String, default="")
    created_at = Column(DateTime, default=datetime.datetime.utcnow)


class Preset(Base):
    """Vlastní preset HandBrake (2.16.0-dev.3): import z HandBrake nebo uložený z editoru. Preset leží beze změny
    ve formátu HandBrake (data, JSON), doplňky HB Clusteru vedle (extras, JSON) – export vrátí do HandBrake totéž.
    Presety HB Clusteru a vestavěné presety HandBrake v tabulce nejsou (jsou v kódu / bere je HandBrakeCLI)."""
    __tablename__ = "presets"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, index=True)
    folder = Column(String, default="")
    data = Column(String, default="")
    extras = Column(String, default="")
    source = Column(String, default="import")      # import / web
    created_at = Column(DateTime, default=datetime.datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.datetime.utcnow)


class PrepItem(Base):
    """Rozpracovaná úloha v Nových úlohách (2.16.0-dev.3): položka fronty ve tvaru exportu z HandBrake GUI (payload),
    zdroj, titul a preset. Po odeslání do fronty zůstane jako záznam (status queued, job_id). Základ pro dávku (dev.4)."""
    __tablename__ = "prep_items"

    id = Column(Integer, primary_key=True, index=True)
    source_id = Column(Integer, index=True)
    title = Column(Integer, default=1)
    preset_key = Column(String, default="")
    payload = Column(String, default="")
    out_name = Column(String, default="")
    status = Column(String, default="draft", index=True)     # draft / queued
    job_id = Column(Integer, nullable=True)
    notes = Column(String, default="")             # JSON – např. jak vznikl výchozí preset
    created_at = Column(DateTime, default=datetime.datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.datetime.utcnow)


class SizeTest(Base):
    """Velikost souboru podle ukázek (2.20.0-dev.16, size_test.py): jeden řádek = film a jedno vyzkoušené nastavení; sig „-“ = datový tok zvuku filmu."""
    __tablename__ = "size_tests"

    id = Column(Integer, primary_key=True, index=True)
    film = Column(String, index=True)              # otisk souboru, titulu, playlistu a převáděné části
    sig = Column(String, default="")               # otisk nastavení obrazu (prep_frames.try_sig)
    rel = Column(String, default="")               # cesta v Inputs
    title = Column(Integer, default=0)
    part = Column(String, default="")              # převáděná část filmu („začátek+délka“ v s), prázdné = celý film
    data = Column(String, default="")              # JSON: místa, popis, volby úlohy, fakta pro odhad
    updated = Column(Float, default=0.0, index=True)


class EncodingStats(Base):
    __tablename__ = "encoding_stats"

    id = Column(Integer, primary_key=True, index=True)
    worker_name = Column(String, index=True)
    res_in = Column(String, index=True)
    res_out = Column(String, index=True)
    video_encoder = Column(String, index=True)
    video_preset = Column(String, index=True)
    video_rf = Column(Float, index=True, nullable=True)

    jobs_count = Column(Integer, default=0)
    total_src_bytes = Column(BigInteger, default=0)
    total_out_bytes = Column(BigInteger, default=0)
    total_encoding_sec = Column(Integer, default=0)
    total_video_duration_sec = Column(Float, default=0.0)
    avg_fps = Column(Float, default=0.0)
    avg_v_bitrate_in_kbps = Column(Integer, default=0)
    avg_v_bitrate_out_kbps = Column(Integer, default=0)
    updated_at = Column(DateTime, default=datetime.datetime.utcnow)