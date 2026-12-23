"""Небольшой диск-кэш на SQLite (стандартная библиотека).

Используется для:
  * geo      — найденные границы города (надолго);
  * overpass — сырые ответы Overpass (несколько минут);
  * site     — результаты проверки «есть ли сайт» (надолго);
  * search   — ответы поисковых систем (неделя);
  * wikidata — официальные сайты из Wikidata (надолго).
"""
import json
import os
import sqlite3
import threading
import time

import runtime

CACHE_DIR = os.environ.get("TELEOSINT_CACHE_DIR") or os.path.join(runtime.APP_DIR, "cache")
DB_PATH = os.path.join(CACHE_DIR, "teleosint.sqlite3")

_local = threading.local()
_init_lock = threading.Lock()
_ready = False
_writes = 0


def _connect():
    os.makedirs(CACHE_DIR, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=20)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    return conn


def init():
    global _ready
    with _init_lock:
        if _ready:
            return
        conn = _connect()
        conn.execute(
            "CREATE TABLE IF NOT EXISTS kv ("
            " bucket TEXT NOT NULL, key TEXT NOT NULL, ts REAL NOT NULL, payload TEXT NOT NULL,"
            " PRIMARY KEY (bucket, key))"
        )
        conn.commit()
        conn.close()
        _ready = True


def _conn():
    if not hasattr(_local, "conn"):
        init()
        _local.conn = _connect()
    return _local.conn


def get(bucket, key, ttl=None):
    try:
        row = _conn().execute(
            "SELECT ts, payload FROM kv WHERE bucket=? AND key=?", (bucket, key)
        ).fetchone()
    except sqlite3.Error:
        return None
    if not row:
        return None
    ts, payload = row
    if ttl is not None and time.time() - ts > ttl:
        return None
    try:
        return json.loads(payload)
    except (TypeError, ValueError):
        return None


def set(bucket, key, payload):  # noqa: A001 - имя функции читается как cache.set
    global _writes
    try:
        conn = _conn()
        conn.execute(
            "INSERT OR REPLACE INTO kv (bucket, key, ts, payload) VALUES (?, ?, ?, ?)",
            (bucket, key, time.time(), json.dumps(payload, ensure_ascii=False)),
        )
        conn.commit()
        _writes += 1
        if _writes % 400 == 0:
            # редкая уборка: записи старше 120 дней
            conn.execute("DELETE FROM kv WHERE ts < ?", (time.time() - 120 * 86400,))
            conn.commit()
    except sqlite3.Error:
        pass


def delete(bucket, key):
    try:
        conn = _conn()
        conn.execute("DELETE FROM kv WHERE bucket=? AND key=?", (bucket, key))
        conn.commit()
    except sqlite3.Error:
        pass


def all(bucket):
    """Все записи бакета: [(key, payload), ...]."""
    try:
        rows = _conn().execute(
            "SELECT key, payload FROM kv WHERE bucket=?", (bucket,)
        ).fetchall()
    except sqlite3.Error:
        return []
    out = []
    for key, payload in rows:
        try:
            out.append((key, json.loads(payload)))
        except (TypeError, ValueError):
            continue
    return out
