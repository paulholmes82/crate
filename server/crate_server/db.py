"""SQLite storage for requests ("jobs"), candidate sources, downloads and an event log."""

from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  artist TEXT NOT NULL, album TEXT NOT NULL, rg_mbid TEXT,
  status TEXT NOT NULL, reason TEXT,
  round INTEGER NOT NULL DEFAULT 0, next_attempt_at REAL,
  release_id TEXT, releases_json TEXT, release_date TEXT,
  created_at REAL NOT NULL, updated_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS candidates(
  id INTEGER PRIMARY KEY AUTOINCREMENT, job_id INTEGER NOT NULL, round INTEGER NOT NULL,
  username TEXT NOT NULL, directory TEXT NOT NULL, release_id TEXT NOT NULL,
  score REAL NOT NULL, fmt TEXT NOT NULL, files_json TEXT NOT NULL, breakdown_json TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'pending', reason TEXT);
CREATE TABLE IF NOT EXISTS downloads(
  id INTEGER PRIMARY KEY AUTOINCREMENT, job_id INTEGER NOT NULL, candidate_id INTEGER NOT NULL,
  track_pos INTEGER NOT NULL, username TEXT NOT NULL, filename TEXT NOT NULL, size INTEGER NOT NULL,
  transfer_id TEXT, state TEXT, bytes INTEGER NOT NULL DEFAULT 0,
  started_at REAL NOT NULL, progress_at REAL NOT NULL,
  status TEXT NOT NULL DEFAULT 'active', reason TEXT, local_path TEXT);
CREATE TABLE IF NOT EXISTS events(
  id INTEGER PRIMARY KEY AUTOINCREMENT, job_id INTEGER NOT NULL, ts REAL NOT NULL, message TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS ix_cand_job ON candidates(job_id, round);
CREATE INDEX IF NOT EXISTS ix_dl_job ON downloads(job_id, status);
"""

# Job statuses
QUEUED, RESOLVING, SEARCHING, DOWNLOADING = "queued", "resolving", "searching", "downloading"
NOT_RELEASED = "not_released"
WAITING_RETRY, NEEDS_ATTENTION = "waiting_retry", "needs_attention"
IMPORTED, FAILED, CANCELLED = "imported", "failed", "cancelled"


class DB:
    def __init__(self, path: str, clock=time.time):
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.c = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self.c.row_factory = sqlite3.Row
        self.c.execute("PRAGMA journal_mode=WAL")
        self.c.executescript(SCHEMA)
        self._add_columns("jobs", {
            # Where the tracklist came from (NULL = MusicBrainz): deezer, itunes, discogs or soulseek
            "source": "TEXT",
            # For albums not on MusicBrainz: when it was last checked again
            "mb_checked_at": "REAL",
            # Library upgrades (0.9): the album folder this replaces once filed, and the formats it may come in
            # (e.g. "flac"; NULL: the usual CRATE_FORMATS)
            "upgrade_of": "TEXT",
            "formats": "TEXT",
            # 0.10: where the request came from (request, picks, new release, for you, upgrade; NULL = before 0.10),
            # and whether the album is on Plex's From Crate shelf (1 yes, 0 not found in Plex, NULL not tried)
            "origin": "TEXT",
            "shelved": "INTEGER",
        })
        self.clock = clock

    def _add_columns(self, table: str, cols: dict[str, str]) -> None:
        have = {r[1] for r in self.c.execute(f"PRAGMA table_info({table})")}
        for name, kind in cols.items():
            if name not in have:
                self.c.execute(f"ALTER TABLE {table} ADD COLUMN {name} {kind}")

    # ------------------------------------------------------------ jobs
    def create_job(self, artist: str, album: str, rg_mbid: str | None = None) -> int:
        now = self.clock()
        cur = self.c.execute(
            "INSERT INTO jobs(artist, album, rg_mbid, status, created_at, updated_at) VALUES(?,?,?,?,?,?)",
            (artist, album, rg_mbid, QUEUED, now, now))
        self.log(cur.lastrowid, f"requested: {artist} – {album}")
        return cur.lastrowid

    def find_open_job(self, artist: str, album: str, rg_mbid: str | None = None) -> sqlite3.Row | None:
        """The newest live request for this album: by its MusicBrainz ID if there is one, else by name."""
        if rg_mbid:
            row = self.c.execute("SELECT * FROM jobs WHERE rg_mbid=? AND status NOT IN (?,?) ORDER BY id DESC LIMIT 1",
                                 (rg_mbid, FAILED, CANCELLED)).fetchone()
            if row:
                return row
        if not artist:
            return None
        return self.c.execute(
            "SELECT * FROM jobs WHERE lower(artist)=lower(?) AND lower(album)=lower(?) "
            "AND status NOT IN (?,?) ORDER BY id DESC LIMIT 1", (artist, album, FAILED, CANCELLED)).fetchone()

    def job(self, job_id: int) -> sqlite3.Row | None:
        return self.c.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()

    def jobs(self, status: str | None = None, limit: int = 200) -> list[sqlite3.Row]:
        if status:
            return self.c.execute("SELECT * FROM jobs WHERE status=? ORDER BY id DESC LIMIT ?",
                                  (status, limit)).fetchall()
        return self.c.execute("SELECT * FROM jobs ORDER BY id DESC LIMIT ?", (limit,)).fetchall()

    def jobs_due(self, now: float) -> list[sqlite3.Row]:
        return self.c.execute(
            "SELECT * FROM jobs WHERE status IN (?,?,?) AND (next_attempt_at IS NULL OR next_attempt_at<=?) "
            "ORDER BY id", (QUEUED, WAITING_RETRY, NOT_RELEASED, now)).fetchall()

    def update_job(self, job_id: int, **fields) -> None:
        fields["updated_at"] = self.clock()
        cols = ", ".join(f"{k}=?" for k in fields)
        self.c.execute(f"UPDATE jobs SET {cols} WHERE id=?", (*fields.values(), job_id))

    # ------------------------------------------------------------ candidates
    def add_candidates(self, job_id: int, round_: int, cands: list[dict]) -> None:
        self.c.executemany(
            "INSERT INTO candidates(job_id, round, username, directory, release_id, score, fmt, files_json, "
            "breakdown_json) VALUES(?,?,?,?,?,?,?,?,?)",
            [(job_id, round_, c["username"], c["directory"], c["release_id"], c["score"], c["fmt"],
              json.dumps(c["files"]), json.dumps(c["breakdown"])) for c in cands])

    def candidates(self, job_id: int, round_: int | None = None, status: str | None = None) -> list[sqlite3.Row]:
        q, args = "SELECT * FROM candidates WHERE job_id=?", [job_id]
        if round_ is not None:
            q += " AND round=?"
            args.append(round_)
        if status:
            q += " AND status=?"
            args.append(status)
        return self.c.execute(q + " ORDER BY score DESC, id", args).fetchall()

    def candidate(self, cid: int) -> sqlite3.Row | None:
        return self.c.execute("SELECT * FROM candidates WHERE id=?", (cid,)).fetchone()

    def update_candidate(self, cid: int, **fields) -> None:
        cols = ", ".join(f"{k}=?" for k in fields)
        self.c.execute(f"UPDATE candidates SET {cols} WHERE id=?", (*fields.values(), cid))

    # ------------------------------------------------------------ downloads
    def add_download(self, job_id: int, cand_id: int, track_pos: int, username: str,
                     filename: str, size: int) -> int:
        now = self.clock()
        return self.c.execute(
            "INSERT INTO downloads(job_id, candidate_id, track_pos, username, filename, size, state, "
            "started_at, progress_at) VALUES(?,?,?,?,?,?,?,?,?)",
            (job_id, cand_id, track_pos, username, filename, size, "Requested", now, now)).lastrowid

    def downloads(self, job_id: int, status: str | None = None, candidate_id: int | None = None) -> list[sqlite3.Row]:
        q, args = "SELECT * FROM downloads WHERE job_id=?", [job_id]
        if status:
            q += " AND status=?"
            args.append(status)
        if candidate_id is not None:
            q += " AND candidate_id=?"
            args.append(candidate_id)
        return self.c.execute(q + " ORDER BY track_pos", args).fetchall()

    def download(self, did: int) -> sqlite3.Row:
        return self.c.execute("SELECT * FROM downloads WHERE id=?", (did,)).fetchone()

    def update_download(self, did: int, **fields) -> None:
        cols = ", ".join(f"{k}=?" for k in fields)
        self.c.execute(f"UPDATE downloads SET {cols} WHERE id=?", (*fields.values(), did))

    # ------------------------------------------------------------ events
    def log(self, job_id: int, message: str) -> None:
        self.c.execute("INSERT INTO events(job_id, ts, message) VALUES(?,?,?)", (job_id, self.clock(), message))

    def events(self, job_id: int) -> list[sqlite3.Row]:
        return self.c.execute("SELECT ts, message FROM events WHERE job_id=? ORDER BY id", (job_id,)).fetchall()
