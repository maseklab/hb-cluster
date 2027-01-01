from sqlalchemy import create_engine, event
from sqlalchemy.orm import declarative_base, sessionmaker
import os
import sqlite3
import sys
import threading
import time

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
SELFTEST = "--selftest" in sys.argv[1:]


# Datová složka Manageru v Dockeru: README / docker-compose.yml připojují ./data:/data (obraz má HB_DATA_DIR=/data).
DOCKER_DATA_DIR = "/data"


def _mount_points() -> set:
    """Přípojné body z /proc/self/mountinfo (najde i bind mount ze stejného disku, který os.path.ismount nepozná)."""
    pts = set()
    try:
        with open("/proc/self/mountinfo", "r", encoding="utf-8", errors="replace") as f:
            for ln in f:
                parts = ln.split()
                if len(parts) > 4:
                    pts.add(parts[4].replace("\\040", " ").replace("\\011", "\t").replace("\\134", "\\"))
    except Exception:
        pass
    return pts


def _is_mount(path: str) -> bool:
    try:
        if os.path.ismount(path):
            return True
    except Exception:
        pass
    try:
        return os.path.abspath(path) in _mount_points()
    except Exception:
        return False


def _on_mounted_volume(path: str) -> bool:
    """True, když složka nebo některá nadřazená složka (kromě /) je připojený svazek (bind mount / volume)."""
    try:
        p = os.path.abspath(path)
        while p and p != os.path.dirname(p):
            if _is_mount(p):
                return True
            p = os.path.dirname(p)
    except Exception:
        return True
    return False


def _resolve_manager_data_dir() -> str:
    """HB_DATA_DIR (v obrazu /data, nebo vlastní složka), bez ní /data, když existuje, jinak `data` vedle skriptu
    (místní spuštění, testy). Nepřipojenou /data v Dockeru hlídá DATA_DIR_PERSISTENT níže (varování v logu)."""
    env_dir = os.getenv("HB_DATA_DIR", "").strip()
    if env_dir:
        return env_dir
    if os.path.isdir(DOCKER_DATA_DIR):
        return DOCKER_DATA_DIR
    return os.path.join(BASE_DIR, "data")


DATA_DIR = _resolve_manager_data_dir()
if not SELFTEST:
    os.makedirs(DATA_DIR, exist_ok=True)
# V kontejneru bez připojené datové složky by databáze, nastavení i nástroje zmizely s další aktualizací – Manager varuje v logu.
IN_CONTAINER = os.path.exists("/.dockerenv") or os.path.exists("/run/.containerenv")
DATA_DIR_PERSISTENT = (not IN_CONTAINER) or _on_mounted_volume(DATA_DIR)

DB_PATH = os.path.join(DATA_DIR, "cluster.db")
SQLALCHEMY_DATABASE_URL = f"sqlite:///{DB_PATH}"


# ------------------------------------------------------------------------------
# Kdo drží databázi (2.18.0-dev.1). SQLite pustí k zápisu jen jednoho; když ho někdo drží dlouho, ostatní po 30 s skončí na
# „database is locked“ a z logu nebylo poznat, jestli nestíhá disk, nebo databázi drží něco v Manageru. Každá zápisová transakce
# má proto záznam: kdo (funkce, která si o zápis řekla), jak dlouho čekala na zámek, jak dlouho v ní běží práce a jak dlouho
# zápis na disk (commit). Čte ho hlídání v manager_core (DbWatch); tady se nic nezapisuje do logu ani na disk.
# ------------------------------------------------------------------------------
_TX_HELPERS = {"db_scope", "_tx", "__enter__", "__exit__", "set_tx_immediate"}
_active_tx = {}                       # id spojení → TxRecord
_active_tx_lock = threading.Lock()
_tx_done_cb = [None]                  # manager_core: funkce(záznam) po skončení transakce


class TxRecord:
    __slots__ = ("who", "thread_id", "wait_s", "since", "commit_since", "work_s", "commit_s", "changed", "after")

    def __init__(self, who: str, wait_s: float):
        self.who, self.wait_s, self.thread_id = who, wait_s, threading.get_ident()
        self.since, self.commit_since = time.monotonic(), 0.0       # commit_since: od kdy běží zápis na disk (0 = ještě ne)
        self.work_s = self.commit_s = 0.0
        self.changed = False                                        # opravdu něco zapsala
        self.after = []                                             # práce odložená na chvíli po uvolnění zámku (after_tx)


def _caller_name() -> str:
    """Nejbližší funkce Manageru mimo pomocné obaly transakcí (db_scope, _tx) a mimo tento soubor."""
    f = sys._getframe(1)
    while f is not None:
        fn = f.f_code.co_filename
        if fn != __file__ and f.f_code.co_name not in _TX_HELPERS and os.path.dirname(os.path.abspath(fn)) == BASE_DIR:
            return f.f_code.co_name
        f = f.f_back
    return "?"


def active_transactions() -> list:
    """Právě běžící zápisové transakce, naposledy získaný zámek první (ten databázi drží)."""
    with _active_tx_lock:
        return sorted(_active_tx.values(), key=lambda r: -r.since)


def after_tx(fn):
    """Zápis souboru s potvrzením disku (nastavení, seznam nahrávání) z místa, které zrovna drží zápisovou transakci: provede se
    hned po uvolnění zámku ve stejném vlákně, takže na disk nečeká celý Manager (2.18.0-dev.2). Stejná funkce jen jednou.
    Mimo transakci se provede hned."""
    me = threading.get_ident()
    with _active_tx_lock:
        rec = next((r for r in _active_tx.values() if r.thread_id == me), None)
        if rec is not None:
            if fn not in rec.after:
                rec.after.append(fn)
            return
    fn()


class WatchedConnection(sqlite3.Connection):
    """Spojení k SQLite, které ví, kdy transakce zapisuje na disk a kdy skončila."""
    _hb_changes = 0

    def _hb_begin(self, who: str, wait_s: float, wrote: bool = False):
        rec = TxRecord(who, wait_s)
        self._hb_changes = -1 if wrote else self.total_changes
        with _active_tx_lock:
            _active_tx[id(self)] = rec

    def _hb_end(self):
        with _active_tx_lock:
            rec = _active_tx.pop(id(self), None)
        cb = _tx_done_cb[0]
        if rec is None:
            return
        now = time.monotonic()
        rec.work_s = (rec.commit_since or now) - rec.since
        rec.commit_s = now - rec.commit_since if rec.commit_since else 0.0
        for fn in ([lambda: cb(rec)] if cb is not None else []) + rec.after:
            try:
                fn()
            except Exception:
                pass

    def commit(self):
        rec = _active_tx.get(id(self))
        if rec is None:
            return super().commit()
        rec.changed = self.total_changes != self._hb_changes
        rec.commit_since = time.monotonic()
        try:
            super().commit()
        except BaseException:
            rec.commit_since = 0.0            # transakce trvá dál (ukončí ji rollback)
            raise
        self._hb_end()

    def rollback(self):
        try:
            super().rollback()
        finally:
            if id(self) in _active_tx:
                self._hb_end()

    def close(self):
        try:
            super().close()
        finally:
            if id(self) in _active_tx:
                self._hb_end()


# 2.17.0-dev.3: spojení se otevírají předem (warm_pool) a zůstávají otevřená. Nové spojení k SQLite mění vlastníka souboru
# -shm (proces běží jako root) a to na zaseklém disku visí stejně jako zápis – web pak nedostal spojení ani pro čtení.
POOL_SIZE = 40
POOL_WARM = 32
engine = create_engine(
    SQLALCHEMY_DATABASE_URL,
    connect_args={"check_same_thread": False, "timeout": 30.0, "factory": WatchedConnection},
    pool_size=POOL_SIZE,
    max_overflow=40,
    pool_timeout=60.0,
    pool_pre_ping=True,
)


def warm_pool(n: int = POOL_WARM) -> int:
    """Otevře n spojení a vrátí je do poolu (zůstanou otevřená pro chvíle, kdy disk nestíhá). Vrací počet."""
    conns = []
    try:
        for _ in range(max(0, min(int(n), POOL_SIZE))):
            c = engine.raw_connection()
            conns.append(c)
            cur = c.cursor()            # první čtení otevře i soubory -wal a -shm (jinak až při prvním dotazu)
            try:
                cur.execute("SELECT count(*) FROM sqlite_master")
                cur.fetchall()
            finally:
                cur.close()
    except Exception:
        pass
    finally:
        for c in conns:
            try:
                c.close()
            except Exception:
                pass
    return len(conns)

# Per-thread SQLite transaction mode: True -> BEGIN IMMEDIATE (wait up to busy_timeout instead of immediate SQLITE_BUSY).
_tx_local = threading.local()


def set_tx_immediate(enabled: bool) -> bool:
    prev = bool(getattr(_tx_local, "immediate", False))
    _tx_local.immediate = bool(enabled)
    _tx_local.who = _caller_name() if enabled else ""      # kdo si o zápis řekl (hlídání, kdo drží databázi)
    return prev


_wal_set = [False]


@event.listens_for(engine, "connect")
def _set_sqlite_pragma(dbapi_connection, connection_record):
    # Disable pysqlite implicit BEGIN so SQLAlchemy's "begin" event controls BEGIN vs BEGIN IMMEDIATE cleanly.
    dbapi_connection.isolation_level = None
    cursor = dbapi_connection.cursor()
    if not _wal_set[0]:
        # 2.17.0-dev.3: režim WAL je uložený v souboru databáze – stačí jednou. Dřív ho nastavovalo každé nové spojení
        # a čekalo přitom na zámek zápisu: když zápis visel (disk NASu nestíhal), nová spojení pro čtení (web) visela
        # s ním a stav, Dokončené ani Příprava se nenačetly.
        cursor.execute("PRAGMA journal_mode=WAL")
        _wal_set[0] = str((cursor.fetchone() or [""])[0]).lower() == "wal"
    cursor.execute("PRAGMA synchronous=NORMAL")
    cursor.execute("PRAGMA busy_timeout=30000")
    cursor.execute("PRAGMA cache_size=-16000")
    cursor.close()


def _holds_lock(raw) -> bool:
    """Drží tohle vlákno zápis už jiným spojením? Druhé BEGIN IMMEDIATE by čekalo samo na sebe a po 30 s skončilo na „database is locked“.
    Čtení vedle rozběhnutého zápisu WAL dovolí, vidí stav před ním (2.20.0-dev.16)."""
    me = threading.get_ident()
    with _active_tx_lock:
        return any(r.thread_id == me for k, r in _active_tx.items() if k != id(raw))


@event.listens_for(engine, "begin")
def _on_sqlite_begin(conn):
    if getattr(_tx_local, "immediate", False) and not _holds_lock(conn.connection.dbapi_connection):
        t0 = time.monotonic()
        conn.exec_driver_sql("BEGIN IMMEDIATE")
        raw = conn.connection.dbapi_connection
        if isinstance(raw, WatchedConnection):
            raw._hb_begin(getattr(_tx_local, "who", "") or _caller_name(), time.monotonic() - t0)
    else:
        conn.exec_driver_sql("BEGIN")


_WRITE_SQL = ("INSERT", "UPDATE", "DELETE", "REPLACE")


@event.listens_for(engine, "before_cursor_execute")
def _before_sql(conn, cursor, statement, parameters, context, executemany):
    if statement[:8].upper().startswith(_WRITE_SQL):
        conn.info["hb_t0"] = time.monotonic()


@event.listens_for(engine, "after_cursor_execute")
def _after_sql(conn, cursor, statement, parameters, context, executemany):
    """Transakce, která začala čtením a zapisuje až teď: zámek zápisu dostala právě tímhle příkazem."""
    if statement[:8].upper().startswith(_WRITE_SQL):
        raw = conn.connection.dbapi_connection
        if isinstance(raw, WatchedConnection) and id(raw) not in _active_tx:
            raw._hb_begin(_caller_name(), time.monotonic() - conn.info.get("hb_t0", time.monotonic()), wrote=True)


def run_sqlite_pragma(pragma_sql: str):
    """Spustí PRAGMA (např. journal_mode=WAL, wal_checkpoint) mimo transakci bez změny isolation_level poolu."""
    raw_conn = engine.raw_connection()
    try:
        raw_conn.isolation_level = None
        cur = raw_conn.cursor()
        try:
            cur.execute(pragma_sql)
            cur.fetchall()
        finally:
            cur.close()
    finally:
        raw_conn.close()


SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()
