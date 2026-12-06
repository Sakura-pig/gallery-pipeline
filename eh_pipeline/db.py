# -*- coding: utf-8 -*-
"""SQLite persistence layer."""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterable

SCHEMA = """
CREATE TABLE IF NOT EXISTS gallery (
  gid INTEGER PRIMARY KEY,
  token TEXT NOT NULL,
  title TEXT, title_jpn TEXT,
  category TEXT, uploader TEXT,
  posted_at INTEGER,
  page_count INTEGER,
  size_bytes INTEGER,
  rating REAL,
  tags_json TEXT,
  raw_json TEXT,
  state TEXT NOT NULL DEFAULT 'NEW',
  created_at INTEGER NOT NULL,
  updated_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS torrent (
  infohash TEXT PRIMARY KEY,
  gid INTEGER NOT NULL,
  name TEXT,
  fsize INTEGER,
  tsize INTEGER,
  added_at INTEGER,
  file_count INTEGER,
  files_json TEXT,
  torrent_path TEXT,
  valid INTEGER NOT NULL DEFAULT 0,
  probe_state TEXT NOT NULL DEFAULT 'UNKNOWN',
  seeders INTEGER, leechers INTEGER, probed_at INTEGER,
  chosen INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS job (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  gid INTEGER NOT NULL,
  infohash TEXT,
  backend TEXT NOT NULL,
  state TEXT NOT NULL,
  save_path TEXT,
  content_path TEXT,
  progress REAL DEFAULT 0,
  downloaded INTEGER DEFAULT 0,
  total INTEGER DEFAULT 0,
  speed INTEGER DEFAULT 0,
  error TEXT,
  last_progress_at INTEGER,
  last_peers INTEGER DEFAULT 0,
  created_at INTEGER NOT NULL,
  updated_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS manual_item (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  gid INTEGER NOT NULL,
  reason TEXT NOT NULL,
  state TEXT NOT NULL DEFAULT 'TODO',
  payload_json TEXT,
  created_at INTEGER NOT NULL,
  updated_at INTEGER NOT NULL,
  UNIQUE(gid, reason)
);

CREATE TABLE IF NOT EXISTS scan_run (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  query TEXT NOT NULL,
  pages INTEGER NOT NULL,
  found INTEGER DEFAULT 0,
  wanted INTEGER DEFAULT 0,
  started_at INTEGER NOT NULL,
  finished_at INTEGER,
  status TEXT NOT NULL DEFAULT 'RUNNING'
);

CREATE TABLE IF NOT EXISTS catalog (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  path TEXT UNIQUE NOT NULL,
  name TEXT,
  size_bytes INTEGER,
  sha256 TEXT,
  page_count INTEGER,
  gid INTEGER,
  infohash TEXT,
  normalized_name TEXT,
  created_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS audit_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts INTEGER NOT NULL,
  actor TEXT,
  action TEXT NOT NULL,
  gid INTEGER,
  infohash TEXT,
  detail TEXT
);

CREATE TABLE IF NOT EXISTS settings (
  key TEXT PRIMARY KEY,
  value TEXT
);

CREATE TABLE IF NOT EXISTS tag_pref (
  tag TEXT PRIMARY KEY,
  weight INTEGER NOT NULL DEFAULT 10,
  watch INTEGER NOT NULL DEFAULT 0,
  hide INTEGER NOT NULL DEFAULT 0,
  color TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_gallery_state ON gallery(state);
CREATE INDEX IF NOT EXISTS idx_job_state ON job(state);
CREATE INDEX IF NOT EXISTS idx_manual_state ON manual_item(state);
CREATE INDEX IF NOT EXISTS idx_torrent_gid ON torrent(gid);
"""

JOB_FIELDS = {
    "state", "save_path", "content_path", "progress", "downloaded", "total",
    "speed", "error", "last_progress_at", "last_peers", "backend", "infohash",
}


def _now() -> int:
    return int(time.time())


def _json(value: Any) -> str | None:
    if value is None:
        return None
    return json.dumps(value, ensure_ascii=False)


class _LockedCursor:
    """Serialize cursor reads with the shared connection."""

    def __init__(self, cursor: sqlite3.Cursor, lock: threading.RLock):
        self._cursor = cursor
        self._lock = lock

    def fetchone(self):
        with self._lock:
            return self._cursor.fetchone()

    def fetchall(self):
        with self._lock:
            return self._cursor.fetchall()

    def fetchmany(self, size: int | None = None):
        with self._lock:
            return self._cursor.fetchmany(size) if size is not None else self._cursor.fetchmany()

    def __iter__(self):
        with self._lock:
            return iter(self._cursor.fetchall())

    def __getattr__(self, name: str) -> Any:
        return getattr(self._cursor, name)


class _LockedConnection:
    """Serialize access to a single sqlite3 connection shared by worker threads."""

    def __init__(self, conn: sqlite3.Connection, lock: threading.RLock):
        self._conn = conn
        self._lock = lock

    def execute(self, *args: Any, **kwargs: Any):
        with self._lock:
            return _LockedCursor(self._conn.execute(*args, **kwargs), self._lock)

    def executemany(self, *args: Any, **kwargs: Any):
        with self._lock:
            return _LockedCursor(self._conn.executemany(*args, **kwargs), self._lock)

    def executescript(self, *args: Any, **kwargs: Any):
        with self._lock:
            return self._conn.executescript(*args, **kwargs)

    def commit(self) -> None:
        with self._lock:
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    @contextmanager
    def transaction(self):
        """Run several statements atomically under the connection lock."""
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                yield self._conn
            except Exception:
                self._conn.rollback()
                raise
            else:
                self._conn.commit()

    def __getattr__(self, name: str) -> Any:
        return getattr(self._conn, name)


class Database:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        raw = sqlite3.connect(
            str(self.path), timeout=30, check_same_thread=False,
            isolation_level=None,
        )
        raw.row_factory = sqlite3.Row
        raw.execute("PRAGMA journal_mode=WAL")
        raw.execute("PRAGMA foreign_keys=ON")
        raw.executescript(SCHEMA)
        raw.execute("PRAGMA user_version=1")
        self.conn = _LockedConnection(raw, self._lock)

    def close(self) -> None:
        self.conn.close()

    # ---------------------------------------------------------------- gallery
    def upsert_gallery(self, g: dict) -> None:
        now = _now()
        self.conn.execute(
            """
            INSERT INTO gallery (gid, token, title, title_jpn, category, uploader,
                posted_at, page_count, size_bytes, rating, tags_json, raw_json,
                state, created_at, updated_at)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(gid) DO UPDATE SET
              token=excluded.token,
              title=excluded.title,
              title_jpn=excluded.title_jpn,
              category=excluded.category,
              uploader=excluded.uploader,
              posted_at=excluded.posted_at,
              page_count=excluded.page_count,
              size_bytes=excluded.size_bytes,
              rating=excluded.rating,
              tags_json=excluded.tags_json,
              raw_json=excluded.raw_json,
              updated_at=excluded.updated_at
            """,
            (
                g["gid"], g.get("token", ""), g.get("title"), g.get("title_jpn"),
                g.get("category"), g.get("uploader"), g.get("posted_at"),
                g.get("page_count"), g.get("size_bytes"), g.get("rating"),
                _json(g.get("tags")), _json(g.get("raw")), g.get("state", "NEW"),
                now, now,
            ),
        )
        self.conn.commit()

    def get_gallery(self, gid: int) -> sqlite3.Row | None:
        return self.conn.execute("SELECT * FROM gallery WHERE gid=?", (gid,)).fetchone()

    def list_galleries(self, state: str | None = None, limit: int = 200) -> list[sqlite3.Row]:
        if state:
            return list(self.conn.execute(
                "SELECT * FROM gallery WHERE state=? ORDER BY posted_at DESC LIMIT ?",
                (state, limit),
            ))
        return list(self.conn.execute(
            "SELECT * FROM gallery ORDER BY posted_at DESC LIMIT ?", (limit,)
        ))

    def set_gallery_state(self, gid: int, state: str) -> None:
        self.conn.execute(
            "UPDATE gallery SET state=?, updated_at=? WHERE gid=?", (state, _now(), gid)
        )
        self.conn.commit()

    # ---------------------------------------------------------------- torrent
    def upsert_torrent(self, t: dict) -> None:
        self.conn.execute(
            """
            INSERT INTO torrent (infohash, gid, name, fsize, tsize, added_at,
                file_count, files_json, torrent_path, valid, probe_state,
                seeders, leechers, probed_at, chosen)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(infohash) DO UPDATE SET
              gid=excluded.gid,
              name=excluded.name,
              fsize=excluded.fsize,
              tsize=excluded.tsize,
              added_at=excluded.added_at,
              file_count=excluded.file_count,
              files_json=excluded.files_json,
              torrent_path=excluded.torrent_path,
              valid=excluded.valid,
              probe_state=excluded.probe_state,
              seeders=excluded.seeders,
              leechers=excluded.leechers,
              probed_at=excluded.probed_at,
              chosen=excluded.chosen
            """,
            (
                t["infohash"], t["gid"], t.get("name"), t.get("fsize"), t.get("tsize"),
                t.get("added_at"), t.get("file_count"), _json(t.get("files")),
                t.get("torrent_path"), int(bool(t.get("valid", 0))),
                t.get("probe_state", "UNKNOWN"), t.get("seeders"), t.get("leechers"),
                t.get("probed_at"), int(bool(t.get("chosen", 0))),
            ),
        )
        self.conn.commit()

    def get_torrent(self, infohash: str) -> sqlite3.Row | None:
        return self.conn.execute(
            "SELECT * FROM torrent WHERE infohash=?", (infohash,)
        ).fetchone()

    def list_torrents(self, gid: int) -> list[sqlite3.Row]:
        return list(self.conn.execute(
            "SELECT * FROM torrent WHERE gid=? ORDER BY chosen DESC, added_at DESC", (gid,)
        ))

    # ------------------------------------------------------------------- job
    def create_job(self, gid: int, infohash: str | None, backend: str,
                   save_path: str | None, state: str = "PLANNED") -> int:
        existing = self.conn.execute(
            "SELECT id FROM job WHERE gid=? AND state NOT IN ('FAILED','DEAD') "
            "ORDER BY id DESC LIMIT 1", (gid,),
        ).fetchone()
        if existing:
            return int(existing["id"])
        now = _now()
        cur = self.conn.execute(
            "INSERT INTO job (gid, infohash, backend, state, save_path, "
            "last_progress_at, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?)",
            (gid, infohash, backend, state, save_path, now, now, now),
        )
        self.conn.commit()
        return int(cur.lastrowid)

    def update_job(self, job_id: int, **fields: Any) -> None:
        bad = set(fields) - JOB_FIELDS
        if bad:
            raise ValueError(f"unknown job fields: {bad}")
        if not fields:
            return
        fields["updated_at"] = _now()
        sets = ", ".join(f"{k}=?" for k in fields)
        self.conn.execute(
            f"UPDATE job SET {sets} WHERE id=?", (*fields.values(), job_id)
        )
        self.conn.commit()

    def get_job(self, job_id: int) -> sqlite3.Row | None:
        return self.conn.execute("SELECT * FROM job WHERE id=?", (job_id,)).fetchone()

    def list_jobs(self, state: str | None = None, limit: int = 200) -> list[sqlite3.Row]:
        if state:
            return list(self.conn.execute(
                "SELECT * FROM job WHERE state=? ORDER BY id DESC LIMIT ?", (state, limit)
            ))
        return list(self.conn.execute(
            "SELECT * FROM job ORDER BY id DESC LIMIT ?", (limit,)
        ))

    def clear_jobs(self, states: tuple[str, ...] | None = ("COMPLETED", "DEAD", "STALLED", "FAILED")) -> int:
        """Delete job rows from the UI list; qBittorrent tasks are untouched."""
        if states:
            marks = ",".join("?" for _ in states)
            cur = self.conn.execute(f"DELETE FROM job WHERE state IN ({marks})", states)
        else:
            cur = self.conn.execute("DELETE FROM job")
        self.conn.commit()
        return int(cur.rowcount or 0)

    # ------------------------------------------------------------ manual item
    def add_manual(self, gid: int, reason: str, payload: dict | None = None,
                   reactivate: bool = False) -> None:
        now = _now()
        if reactivate:
            sql = (
                "INSERT INTO manual_item (gid, reason, state, payload_json, created_at, updated_at) "
                "VALUES (?,?,?,?,?,?) ON CONFLICT(gid, reason) DO UPDATE SET "
                "payload_json=excluded.payload_json, updated_at=excluded.updated_at, "
                "state=CASE WHEN manual_item.state IN ('DOWNLOADED','IMPORTED') "
                "THEN manual_item.state ELSE 'TODO' END"
            )
        else:
            sql = (
                "INSERT INTO manual_item (gid, reason, state, payload_json, created_at, updated_at) "
                "VALUES (?,?,?,?,?,?) ON CONFLICT(gid, reason) DO UPDATE SET "
                "payload_json=excluded.payload_json, updated_at=excluded.updated_at"
            )
        self.conn.execute(sql, (gid, reason, "TODO", _json(payload), now, now))
        self.conn.commit()

    def list_manual(self, state: str | None = None) -> list[sqlite3.Row]:
        if state:
            return list(self.conn.execute(
                "SELECT * FROM manual_item WHERE state=? ORDER BY id DESC", (state,)
            ))
        return list(self.conn.execute("SELECT * FROM manual_item ORDER BY id DESC"))

    def set_manual_state(self, item_id: int, state: str) -> None:
        self.conn.execute(
            "UPDATE manual_item SET state=?, updated_at=? WHERE id=?",
            (state, _now(), item_id),
        )
        self.conn.commit()

    def resolve_manual(self, gid: int, state: str = "IMPORTED") -> None:
        self.conn.execute(
            "UPDATE manual_item SET state=?, updated_at=? WHERE gid=? AND state='TODO'",
            (state, _now(), gid),
        )
        self.conn.commit()

    def clear_manual(self, include_all: bool = False) -> int:
        if include_all:
            cur = self.conn.execute("DELETE FROM manual_item")
        else:
            cur = self.conn.execute("DELETE FROM manual_item WHERE state='TODO'")
        self.conn.commit()
        return int(cur.rowcount or 0)

    def remove_manual(self, gid: int) -> int:
        cur = self.conn.execute(
            "DELETE FROM manual_item WHERE gid=? AND state='TODO'", (gid,)
        )
        self.conn.commit()
        return int(cur.rowcount or 0)

    # -------------------------------------------------------------- scan run
    def start_scan(self, query: str, pages: int) -> int:
        cur = self.conn.execute(
            "INSERT INTO scan_run (query, pages, started_at, status) VALUES (?,?,?,?)",
            (query, pages, _now(), "RUNNING"),
        )
        self.conn.commit()
        return int(cur.lastrowid)

    def finish_scan(self, run_id: int, found: int, wanted: int, status: str = "OK") -> None:
        self.conn.execute(
            "UPDATE scan_run SET found=?, wanted=?, finished_at=?, status=? WHERE id=?",
            (found, wanted, _now(), status, run_id),
        )
        self.conn.commit()

    # --------------------------------------------------------------- catalog
    def catalog_has(self, path: str) -> bool:
        row = self.conn.execute("SELECT 1 FROM catalog WHERE path=?", (path,)).fetchone()
        return row is not None

    def catalog_add(self, item: dict) -> None:
        self.conn.execute(
            "INSERT OR IGNORE INTO catalog (path, name, size_bytes, sha256, page_count, "
            "gid, infohash, normalized_name, created_at) VALUES (?,?,?,?,?,?,?,?,?)",
            (
                item["path"], item.get("name"), item.get("size_bytes"), item.get("sha256"),
                item.get("page_count"), item.get("gid"), item.get("infohash"),
                item.get("normalized_name"), _now(),
            ),
        )
        self.conn.commit()

    def catalog_find_name(self, name: str) -> list[sqlite3.Row]:
        return list(self.conn.execute(
            "SELECT * FROM catalog WHERE name=? OR normalized_name=?", (name, name)
        ))

    # ----------------------------------------------------------------- audit
    def get_setting(self, key: str, default: str | None = None) -> str | None:
        row = self.conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return row["value"] if row else default

    def set_setting(self, key: str, value: str) -> None:
        self.conn.execute(
            "INSERT INTO settings (key, value) VALUES (?,?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, str(value)),
        )
        self.conn.commit()

    def list_tag_prefs(self) -> list[sqlite3.Row]:
        return list(self.conn.execute("SELECT * FROM tag_pref ORDER BY tag"))

    def replace_tag_prefs(self, items: list[dict]) -> None:
        rows = []
        seen: set[str] = set()
        for item in items:
            tag = str(item["tag"])
            if tag in seen:
                raise ValueError(f"duplicate tag pref: {tag}")
            seen.add(tag)
            try:
                weight = int(item.get("weight", 10))
            except (TypeError, ValueError):
                weight = 10
            rows.append((
                tag, weight,
                int(bool(item.get("watch", 0))), int(bool(item.get("hide", 0))),
                str(item.get("color", "")),
            ))
        with self.conn.transaction() as conn:
            conn.execute("DELETE FROM tag_pref")
            conn.executemany(
                "INSERT INTO tag_pref (tag, weight, watch, hide, color) VALUES (?,?,?,?,?)",
                rows,
            )

    def audit(self, action: str, gid: int | None = None, infohash: str | None = None,
              actor: str = "system", detail: str | None = None) -> None:
        self.conn.execute(
            "INSERT INTO audit_log (ts, actor, action, gid, infohash, detail) "
            "VALUES (?,?,?,?,?,?)",
            (_now(), actor, action, gid, infohash, detail),
        )
        self.conn.commit()
