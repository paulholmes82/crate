"""Picks: the weekly newsletter's recommendations, for the app's Picks tab.

The newsletter run posts each week's picks (POST /picks), and Crate's own new-release check adds a "From your artists"
issue. An issue is a date plus a name. Picks it couldn't match to a MusicBrainz release group are matched here in the
background, so the app can show covers and request them by ID. A pick you hide stays hidden, and isn't suggested again.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import re
import time

log = logging.getLogger(__name__)

SCHEMA = """
CREATE TABLE IF NOT EXISTS picks(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  week TEXT NOT NULL,             -- the newsletter's date, YYYY-MM-DD
  title TEXT NOT NULL DEFAULT 'Music Picks',  -- which newsletter: "Music Picks", "AOTY Picks"...
  position INTEGER NOT NULL,      -- order within the week
  artist TEXT NOT NULL, album TEXT NOT NULL,
  rg_mbid TEXT, mbid_tried INTEGER NOT NULL DEFAULT 0,
  blurb TEXT, score TEXT, outlet TEXT, review_url TEXT, release_date TEXT, type TEXT,
  created_at REAL NOT NULL,
  alt_id TEXT, alt_cover TEXT, checked_at REAL,  -- alt_id: deezer:/itunes:/discogs: when MusicBrainz lacks it
  hidden INTEGER NOT NULL DEFAULT 0,             -- "Not interested"
  UNIQUE(week, title, artist, album));
CREATE INDEX IF NOT EXISTS ix_picks_week ON picks(week);
"""
COLUMNS = ("id, week, title, position, artist, album, rg_mbid, mbid_tried, blurb, score, outlet, review_url, "
           "release_date, type, created_at, alt_id, alt_cover, checked_at, hidden")

RECHECK_EVERY_DAYS = 3
RECHECK_FOR_DAYS = 60  # stop re-checking picks older than this
WEEK = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class Picks:
    def __init__(self, db, clock=time.time):
        self.c = db.c
        self.c.executescript(SCHEMA)
        self._migrate()
        self.clock = clock
        self._wake = asyncio.Event()
        self._lock = asyncio.Lock()

    def _migrate(self) -> None:
        """Older databases: add columns, and key issues by date *and* name (two newsletters can share a date)."""
        have = {r[1] for r in self.c.execute("PRAGMA table_info(picks)")}
        for col, kind in {"alt_id": "TEXT", "alt_cover": "TEXT", "checked_at": "REAL",
                          "hidden": "INTEGER NOT NULL DEFAULT 0"}.items():
            if col not in have:
                self.c.execute(f"ALTER TABLE picks ADD COLUMN {col} {kind}")
        sql = self.c.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='picks'").fetchone()[0]
        if "UNIQUE(week, title, artist, album)" not in sql:
            self.c.execute("BEGIN")
            try:
                self.c.execute("ALTER TABLE picks RENAME TO picks_old")
                self.c.execute("DROP INDEX IF EXISTS ix_picks_week")
                # (executescript would commit part-way, so the table statement runs on its own)
                self.c.execute(SCHEMA.split(";")[0].replace("CREATE TABLE IF NOT EXISTS", "CREATE TABLE"))
                self.c.execute(f"INSERT INTO picks({COLUMNS}) SELECT {COLUMNS} FROM picks_old")
                self.c.execute("DROP TABLE picks_old")
                self.c.execute("CREATE INDEX IF NOT EXISTS ix_picks_week ON picks(week)")
                self.c.execute("COMMIT")
            except Exception:
                self.c.execute("ROLLBACK")
                raise

    def nudge(self) -> None:
        """New picks arrived: match them now rather than at the next round."""
        self._wake.set()

    async def run_forever(self, mb, catalogs=None, every: float = 600) -> None:
        """Matches picks on MusicBrainz when nudged, and every 10 minutes for any a busy MusicBrainz left over."""
        while True:
            self._wake.clear()
            try:
                await self.match_missing(mb, catalogs)
            except Exception:
                log.exception("matching picks on MusicBrainz failed")
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(self._wake.wait(), every)

    def add_week(self, week: str, picks: list[dict], title: str = "Music Picks") -> int:
        """Stores an issue's picks. Sending the same issue (date and name) again replaces its list."""
        self.c.execute("BEGIN")
        try:
            keep = []
            for i, p in enumerate(picks):
                self.c.execute(
                    "INSERT INTO picks(week, title, position, artist, album, rg_mbid, blurb, score, outlet, review_url, "
                    "release_date, type, created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?) "
                    "ON CONFLICT(week, title, artist, album) DO UPDATE SET position=excluded.position, "
                    "rg_mbid=COALESCE(excluded.rg_mbid, picks.rg_mbid), blurb=excluded.blurb, score=excluded.score, "
                    "outlet=excluded.outlet, review_url=excluded.review_url, "
                    "release_date=COALESCE(excluded.release_date, picks.release_date), type=excluded.type",
                    (week, title, i, p["artist"], p["album"], p.get("mbid") or None, p.get("blurb"), p.get("score"),
                     p.get("outlet"), p.get("review_url"), p.get("release_date"), p.get("type"), self.clock()))
                keep.append((p["artist"], p["album"]))
            # Picks dropped from a re-sent week go
            rows = self.c.execute("SELECT id, artist, album FROM picks WHERE week=? AND title=?",
                                  (week, title)).fetchall()
            for r in rows:
                if (r["artist"], r["album"]) not in keep:
                    self.c.execute("DELETE FROM picks WHERE id=?", (r["id"],))
            self.c.execute("COMMIT")
        except Exception:
            self.c.execute("ROLLBACK")
            raise
        return len(picks)

    def append(self, week: str, picks: list[dict], title: str) -> int:
        """Adds picks to the end of an issue, keeping what's there (a second check on the same day)."""
        start = self.c.execute("SELECT COALESCE(MAX(position) + 1, 0) FROM picks WHERE week=? AND title=?",
                               (week, title)).fetchone()[0]
        n = 0
        for i, p in enumerate(picks):
            n += self.c.execute(
                "INSERT INTO picks(week, title, position, artist, album, rg_mbid, mbid_tried, blurb, release_date, "
                "type, outlet, score, created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(week, title, artist, album) DO NOTHING",
                (week, title, start + i, p["artist"], p["album"], p.get("mbid") or None, int(bool(p.get("mbid"))),
                 p.get("blurb"), p.get("release_date"), p.get("type"), p.get("outlet"), p.get("score"),
                 self.clock())).rowcount
        return n

    def issues(self) -> list[dict]:
        """Every issue (date and name) with how many picks it shows, newest first."""
        return [{"week": r[0], "title": r[1], "count": r[2]} for r in self.c.execute(
            "SELECT week, title, SUM(hidden=0) FROM picks GROUP BY week, title ORDER BY week DESC, MIN(created_at) DESC")]

    def issue(self, week: str, title: str) -> list[dict]:
        """An issue's picks in order, without the hidden ones."""
        return [dict(r) for r in self.c.execute(
            "SELECT * FROM picks WHERE week=? AND title=? AND hidden=0 ORDER BY position", (week, title))]

    def pick(self, pick_id: int) -> dict | None:
        r = self.c.execute("SELECT * FROM picks WHERE id=?", (pick_id,)).fetchone()
        return dict(r) if r else None

    def hide(self, pick_id: int, hidden: bool = True) -> bool:
        return self.c.execute("UPDATE picks SET hidden=? WHERE id=?", (int(hidden), pick_id)).rowcount > 0

    def seen(self) -> tuple[set[str], set[str]]:
        """Everything already suggested: (MusicBrainz IDs, artist+album names). Hidden ones count too, so a
        pick you said no to is never suggested again."""
        from .library import key
        ids, names = set(), set()
        for r in self.c.execute("SELECT rg_mbid, artist, album FROM picks"):
            if r[0]:
                ids.add(r[0])
            k = key(r[1], r[2])
            if k:
                names.add(k)
        return ids, names

    def is_hidden(self, rg_mbid: str | None, name_key: str | None) -> bool:
        """Whether you said "Not interested" to this album in any issue."""
        from .library import key
        return any((rg_mbid and r[0] == rg_mbid) or (name_key and key(r[1], r[2]) == name_key)
                   for r in self.c.execute("SELECT rg_mbid, artist, album FROM picks WHERE hidden=1"))

    async def match_missing(self, mb, catalogs=None) -> int:
        """Finds MusicBrainz release groups for picks sent without one. A pick MusicBrainz doesn't have is looked
        for on Deezer / Apple Music (for its cover and tracklist), and tried on MusicBrainz again every few days
        while it's recent: new releases often get added a few weeks late."""
        async with self._lock:
            return await self._match_missing(mb, catalogs)

    async def _match_missing(self, mb, catalogs) -> int:
        found, now = 0, self.clock()
        rows = self.c.execute(
            "SELECT id, artist, album, alt_id FROM picks WHERE rg_mbid IS NULL AND "
            "(mbid_tried=0 OR (week>=? AND (checked_at IS NULL OR checked_at<?)))",
            (time.strftime("%Y-%m-%d", time.gmtime(now - RECHECK_FOR_DAYS * 86400)),
             now - RECHECK_EVERY_DAYS * 86400)).fetchall()
        for r in rows:
            try:
                rg = await mb.find_release_group(r["artist"], r["album"])
            except Exception as e:  # MusicBrainz busy: try again next time
                log.warning("couldn't match pick %s on MusicBrainz: %s", r["id"], e)
                continue
            if rg:
                self.c.execute("UPDATE picks SET rg_mbid=?, release_date=COALESCE(release_date, ?), "
                               "type=COALESCE(type, ?), mbid_tried=1 WHERE id=?",
                               (rg["id"], rg.get("date") or None, rg.get("type"), r["id"]))
                found += 1
            else:
                self.c.execute("UPDATE picks SET mbid_tried=1, checked_at=? WHERE id=?", (now, r["id"]))
                if catalogs and not r["alt_id"]:
                    hit = await catalogs.find(r["artist"], r["album"])
                    if hit:
                        self.c.execute("UPDATE picks SET alt_id=?, alt_cover=?, release_date=COALESCE(release_date, ?), "
                                       "type=COALESCE(type, ?) WHERE id=?",
                                       (hit["id"], hit.get("cover_url"), hit.get("date"), hit.get("type"), r["id"]))
        return found
