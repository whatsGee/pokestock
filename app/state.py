"""SQLite state. Writes hit disk only when something changes; `last_seen` timestamps are
batched in memory and written out by the engine's housekeeping thread."""
from __future__ import annotations

import sqlite3
import threading
import time
from dataclasses import dataclass


@dataclass
class Transition:
    key: str
    was: str
    now: str
    first_seen: bool
    was_qty: int | None = None


class State:
    def __init__(self, path: str):
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.lock = threading.Lock()
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=NORMAL")
        self.db.executescript(
            """
            CREATE TABLE IF NOT EXISTS items (
                key TEXT PRIMARY KEY, retailer TEXT, store_id TEXT, title TEXT, url TEXT,
                status TEXT, qty INTEGER, price REAL, first_seen REAL, last_seen REAL, last_change REAL);
            CREATE TABLE IF NOT EXISTS history (
                ts REAL, key TEXT, retailer TEXT, store_id TEXT, title TEXT, status TEXT, qty INTEGER);
            CREATE INDEX IF NOT EXISTS hist_ts ON history(ts);
            CREATE TABLE IF NOT EXISTS kv (k TEXT PRIMARY KEY, v TEXT);
            CREATE TABLE IF NOT EXISTS alerts (
                id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, kind TEXT, retailer TEXT,
                title TEXT, url TEXT, store_name TEXT, qty INTEGER, price REAL, note TEXT);
            """
        )
        cols = [r[1] for r in self.db.execute("PRAGMA table_info(items)")]
        if "store_name" not in cols:
            self.db.execute("ALTER TABLE items ADD COLUMN store_name TEXT DEFAULT ''")
            self.db.commit()
        # in-memory cache of (status, qty) so unchanged observations never touch the DB
        self._cache: dict[str, tuple[str, int | None]] = {
            k: (s, q) for k, s, q in self.db.execute("SELECT key, status, qty FROM items")
        }
        self._seen: dict[str, float] = {}

    def observe(self, key, retailer, store_id, title, url, status, qty=None, price=None, store_name="") -> Transition:
        now = time.time()
        cached = self._cache.get(key)
        if cached is None:
            with self.lock:
                self.db.execute("INSERT OR REPLACE INTO items (key,retailer,store_id,title,url,status,qty,price,first_seen,last_seen,last_change,store_name) "
                                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                                (key, retailer, store_id, title, url, status, qty, price, now, now, now, store_name or ""))
                self.db.execute("INSERT INTO history VALUES (?,?,?,?,?,?,?)",
                                (now, key, retailer, store_id, title, status, qty))
                self.db.commit()
            self._cache[key] = (status, qty)
            return Transition(key, "unknown", status, True)
        was, was_qty = cached
        if was == status and was_qty == qty:
            self._seen[key] = now                     # cheap; flushed later
            return Transition(key, was, status, False, was_qty)
        with self.lock:
            self.db.execute(
                "UPDATE items SET title=?, url=?, status=?, qty=?, price=?, last_seen=?, store_name=?, "
                "last_change=CASE WHEN status<>? THEN ? ELSE last_change END WHERE key=?",
                (title, url, status, qty, price, now, store_name or "", status, now, key))
            if was != status:
                self.db.execute("INSERT INTO history VALUES (?,?,?,?,?,?,?)",
                                (now, key, retailer, store_id, title, status, qty))
            self.db.commit()
        self._cache[key] = (status, qty)
        return Transition(key, was, status, False, was_qty)

    def flush(self):
        if not self._seen:
            return
        rows, self._seen = [(ts, k) for k, ts in self._seen.items()], {}
        with self.lock:
            self.db.executemany("UPDATE items SET last_seen=? WHERE key=?", rows)
            self.db.commit()

    def get(self, k, default=None):
        row = self.db.execute("SELECT v FROM kv WHERE k=?", (k,)).fetchone()
        return row[0] if row else default

    def set(self, k, v):
        with self.lock:
            self.db.execute("INSERT OR REPLACE INTO kv VALUES (?,?)", (k, v))
            self.db.commit()

    def add_history(self, ts, key, retailer, store_id, title, status, qty=None):
        with self.lock:
            self.db.execute("INSERT INTO history VALUES (?,?,?,?,?,?,?)", (ts, key, retailer, store_id, title, status, qty))
            self.db.commit()

    def restock_events(self, since_ts: float):
        return self.db.execute("SELECT ts, retailer, store_id, title FROM history WHERE status='in' AND ts>=? ORDER BY ts",
                               (since_ts,)).fetchall()

    def add_alert(self, kind, retailer, title, url, store_name="", qty=None, price=None, note=""):
        with self.lock:
            self.db.execute("INSERT INTO alerts (ts,kind,retailer,title,url,store_name,qty,price,note) VALUES (?,?,?,?,?,?,?,?,?)",
                            (time.time(), kind, retailer, title, url, store_name, qty, price, note))
            self.db.commit()

    def _rows(self, sql, args=()):
        cur = self.db.execute(sql, args)
        cols = [c[0] for c in cur.description]
        return [dict(zip(cols, r)) for r in cur.fetchall()]

    def alerts(self, limit=200):
        return self._rows("SELECT ts,kind,retailer,title,url,store_name,qty,price,note FROM alerts ORDER BY id DESC LIMIT ?", (limit,))

    def items(self):
        return self._rows("SELECT key,retailer,store_id,store_name,title,url,status,qty,price,first_seen,last_seen,last_change "
                          "FROM items ORDER BY status DESC, last_change DESC")

    def counts(self):
        row = self.db.execute("SELECT COUNT(*), SUM(status='in') FROM items").fetchone()
        return {"items": row[0] or 0, "in_stock": row[1] or 0}
