"""Tiny SQLite state store (items, processed recordings, runs, event log)."""

import json
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS items(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  channel_id TEXT NOT NULL,
  source_path TEXT NOT NULL,
  file_size INTEGER,
  status TEXT NOT NULL,          -- review|planned|uploading|scheduled|failed|skipped|ignored
  title TEXT, description TEXT, tags TEXT, playlist_id TEXT,
  vars TEXT,
  publish_at TEXT,               -- UTC ISO, NULL = publish immediately
  video_id TEXT,
  error TEXT,
  edited INTEGER DEFAULT 0,
  attempts INTEGER DEFAULT 0,
  progress REAL DEFAULT 0,
  dry_run INTEGER DEFAULT 0,
  created_at TEXT, updated_at TEXT, uploaded_at TEXT,
  moved_to TEXT,                 -- where the source file went after upload (source.move_to)
  UNIQUE(channel_id, source_path)
);
CREATE TABLE IF NOT EXISTS processed(
  step_key TEXT, path TEXT, size INTEGER, ts TEXT, status TEXT, output TEXT,
  PRIMARY KEY(step_key, path)
);
CREATE TABLE IF NOT EXISTS events(
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, level TEXT, scope TEXT, message TEXT
);
CREATE TABLE IF NOT EXISTS runs(
  id INTEGER PRIMARY KEY AUTOINCREMENT, workflow_id TEXT, trigger TEXT,
  started_at TEXT, finished_at TEXT, status TEXT, summary TEXT
);
CREATE TABLE IF NOT EXISTS counters(
  channel_id TEXT, name TEXT, value INTEGER, PRIMARY KEY(channel_id, name)
);
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT);
"""


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


def iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    return dt.astimezone(timezone.utc).replace(microsecond=0).isoformat()


def parse_iso(s: str | None) -> datetime | None:
    return datetime.fromisoformat(s) if s else None


class DB:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.conn = sqlite3.connect(str(path), check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        with self.lock:
            self.conn.execute("PRAGMA journal_mode=WAL")
            self.conn.executescript(SCHEMA)
            cols = {r[1] for r in self.conn.execute("PRAGMA table_info(items)")}
            if "moved_to" not in cols:  # databases created before move_to existed
                self.conn.execute("ALTER TABLE items ADD COLUMN moved_to TEXT")
            self.conn.commit()

    def q(self, sql: str, args=()) -> list[dict]:
        with self.lock:
            return [dict(r) for r in self.conn.execute(sql, args).fetchall()]

    def one(self, sql: str, args=()) -> dict | None:
        rows = self.q(sql, args)
        return rows[0] if rows else None

    def x(self, sql: str, args=()) -> int:
        with self.lock:
            cur = self.conn.execute(sql, args)
            self.conn.commit()
            return cur.lastrowid

    # ---- helpers -------------------------------------------------------
    def update_item(self, item_id: int, **fields):
        fields["updated_at"] = iso(utcnow())
        for k in ("tags", "vars"):
            if k in fields and not isinstance(fields[k], str) and fields[k] is not None:
                fields[k] = json.dumps(fields[k], ensure_ascii=False, default=str)
        cols = ", ".join(f"{k}=?" for k in fields)
        self.x(f"UPDATE items SET {cols} WHERE id=?", (*fields.values(), item_id))

    def get_setting(self, key: str, default=None):
        r = self.one("SELECT value FROM settings WHERE key=?", (key,))
        return json.loads(r["value"]) if r else default

    def set_setting(self, key: str, value):
        self.x("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)", (key, json.dumps(value)))

    def next_counter(self, channel_id: str, name: str, start: int = 1) -> int:
        with self.lock:
            r = self.one("SELECT value FROM counters WHERE channel_id=? AND name=?", (channel_id, name))
            val = start if r is None else r["value"] + 1
            self.x("INSERT OR REPLACE INTO counters(channel_id,name,value) VALUES(?,?,?)", (channel_id, name, val))
            return val
