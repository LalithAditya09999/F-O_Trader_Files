"""SQLite storage. One connection, guarded by a re-entrant lock (ENGINE_LOCK)."""

import copy
import json
import sqlite3
import threading
from datetime import datetime, timezone, timedelta

from .config import DB_PATH, DATA_DIR, DEFAULT_SETTINGS

IST = timezone(timedelta(hours=5, minutes=30))

# Every state-changing engine operation (orders, fills, settings) holds this lock,
# so the background market loop and API requests never interleave half-way.
ENGINE_LOCK = threading.RLock()

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS orders (
    id               TEXT PRIMARY KEY,
    client_order_id  TEXT UNIQUE,
    parent_id        TEXT,               -- slice parent / bracket entry
    oco_group        TEXT,               -- bracket SL + target: one fills, other cancels
    role             TEXT DEFAULT 'ENTRY', -- ENTRY | EXIT | SL | TARGET | SQUAREOFF
    symbol           TEXT NOT NULL,
    expiry           TEXT NOT NULL,
    strike           INTEGER NOT NULL,
    opt_type         TEXT NOT NULL,      -- CE | PE
    side             TEXT NOT NULL,      -- BUY | SELL
    qty              INTEGER NOT NULL,
    filled_qty       INTEGER NOT NULL DEFAULT 0,
    order_type       TEXT NOT NULL,      -- MARKET | LIMIT | SL | SL-M
    product          TEXT NOT NULL,      -- NRML | MIS
    limit_paise      INTEGER,
    trigger_paise    INTEGER,
    avg_paise        INTEGER,
    status           TEXT NOT NULL,      -- OPEN | TRIGGER_PENDING | FILLED | CANCELLED | REJECTED
    reject_reason    TEXT,
    stop_loss_paise  INTEGER,            -- bracket instructions carried by an entry order
    target_paise     INTEGER,
    strategy         TEXT,
    tag              TEXT,
    note             TEXT,
    broker           TEXT NOT NULL,
    created_at       TEXT NOT NULL,
    updated_at       TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_orders_status ON orders(status);
CREATE INDEX IF NOT EXISTS ix_orders_created ON orders(created_at);

CREATE TABLE IF NOT EXISTS trades (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id     TEXT NOT NULL REFERENCES orders(id),
    symbol       TEXT NOT NULL,
    expiry       TEXT NOT NULL,
    strike       INTEGER NOT NULL,
    opt_type     TEXT NOT NULL,
    side         TEXT NOT NULL,
    qty          INTEGER NOT NULL,
    price_paise  INTEGER NOT NULL,
    charges_paise INTEGER NOT NULL DEFAULT 0,
    product      TEXT NOT NULL,
    ts           TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_trades_ts ON trades(ts);

CREATE TABLE IF NOT EXISTS alerts (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    kind        TEXT NOT NULL,
    params      TEXT NOT NULL,
    label       TEXT,
    active      INTEGER NOT NULL DEFAULT 1,
    armed       INTEGER NOT NULL DEFAULT 1,
    created_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS alert_events (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    alert_id  INTEGER,
    level     TEXT NOT NULL,     -- info | warn | crit
    message   TEXT NOT NULL,
    ts        TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS journal (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    ts          TEXT NOT NULL,
    order_id    TEXT,
    instrument  TEXT,
    setup       TEXT,
    reason      TEXT,
    emotion     TEXT,
    rating      INTEGER,
    lessons     TEXT,
    tags        TEXT
);

-- Append-only audit trail. Each row's hash covers the previous row's hash,
-- so editing or deleting any past row breaks the chain (see /api/audit/verify).
CREATE TABLE IF NOT EXISTS audit (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    ts         TEXT NOT NULL,
    actor      TEXT NOT NULL,
    action     TEXT NOT NULL,
    detail     TEXT NOT NULL,
    prev_hash  TEXT NOT NULL,
    hash       TEXT NOT NULL
);
CREATE TRIGGER IF NOT EXISTS audit_no_update BEFORE UPDATE ON audit
BEGIN SELECT RAISE(ABORT, 'audit log is append-only'); END;
CREATE TRIGGER IF NOT EXISTS audit_no_delete BEFORE DELETE ON audit
BEGIN SELECT RAISE(ABORT, 'audit log is append-only'); END;
"""

_conn = None


_clock = None   # demo replay: a function giving the replayed time (see replay.py)


def set_clock(fn):
    global _clock
    _clock = fn


def now_ist() -> datetime:
    return _clock() if _clock else datetime.now(IST)


def ts() -> str:
    return now_ist().isoformat(timespec="milliseconds")


def today_ist() -> str:
    return now_ist().strftime("%Y-%m-%d")


def conn() -> sqlite3.Connection:
    global _conn
    if _conn is None:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        _conn = sqlite3.connect(DB_PATH, check_same_thread=False, isolation_level=None)
        _conn.row_factory = sqlite3.Row
        _conn.execute("PRAGMA journal_mode=WAL")
        _conn.execute("PRAGMA foreign_keys=ON")
        _conn.executescript(SCHEMA)
    return _conn


def query(sql, params=()):
    with ENGINE_LOCK:
        return [dict(r) for r in conn().execute(sql, params).fetchall()]


def query_one(sql, params=()):
    rows = query(sql, params)
    return rows[0] if rows else None


def execute(sql, params=()):
    with ENGINE_LOCK:
        cur = conn().execute(sql, params)
        return cur.lastrowid


class transaction:
    """`with transaction():` groups writes so they land together or not at all."""

    def __enter__(self):
        ENGINE_LOCK.acquire()
        conn().execute("BEGIN IMMEDIATE")
        return conn()

    def __exit__(self, exc_type, exc, tb):
        try:
            conn().execute("ROLLBACK" if exc_type else "COMMIT")
        finally:
            ENGINE_LOCK.release()
        return False


# ── settings ─────────────────────────────────────────────────────────────────

def _deep_merge(base: dict, override: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (override or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def get_settings() -> dict:
    row = query_one("SELECT value FROM settings WHERE key='app'")
    stored = json.loads(row["value"]) if row else {}
    return _deep_merge(DEFAULT_SETTINGS, stored)


def save_settings(new: dict) -> dict:
    merged = _deep_merge(get_settings(), new)
    execute(
        "INSERT INTO settings(key,value) VALUES('app',?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (json.dumps(merged),),
    )
    return merged


def get_state(key: str, default=None):
    row = query_one("SELECT value FROM settings WHERE key=?", ("state:" + key,))
    return json.loads(row["value"]) if row else default


def set_state(key: str, value):
    execute(
        "INSERT INTO settings(key,value) VALUES(?,?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        ("state:" + key, json.dumps(value)),
    )
