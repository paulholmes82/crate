"""Picks: the weekly newsletter's recommendations, for the app's Picks tab.

The newsletter run posts each week's picks (POST /picks). Picks it couldn't match to a MusicBrainz release group
are matched here in the background, so the app can show covers and request them by ID.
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
  UNIQUE(week, artist, album));
CREATE INDEX IF NOT EXISTS ix_picks_week ON picks(week);
"""

RECHECK_EVERY_DAYS = 3
RECHECK_FOR_DAYS = 60  # stop re-checking picks older than this
WEEK = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class Picks:
    def __init__(self, db, clock=time.time):
        self.c = db.c
        self.c.executescript(SCHEMA)
        have = {r[1] for r in self.c.execute("PRAGMA table_info(picks)")}
        for col, kind in {"alt_id": "TEXT", "alt_cover": "TEXT", "checked_at": "REAL"}.items():
            if col not in have:  # alt_id: deezer:/itunes:/discogs: when MusicBrainz lacks it
                self.c.execute(f"ALTER TABLE picks ADD COLUMN {col} {kind}")
        self.clock = clock
        self._wake = asyncio.Event()
        self._lock = asyncio.Lock()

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
        """Stores a week's picks. Sending the same week again updates it (a re-run replaces the list)."""
        self.c.execute("BEGIN")
        try:
            keep = []
            for i, p in enumerate(picks):
                self.c.execute(
                    "INSERT INTO picks(week, title, position, artist, album, rg_mbid, blurb, score, outlet, review_url, "
                    "release_date, type, created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?) "
                    "ON CONFLICT(week, artist, album) DO UPDATE SET title=excluded.title, position=excluded.position, "
                    "rg_mbid=COALESCE(excluded.rg_mbid, picks.rg_mbid), blurb=excluded.blurb, score=excluded.score, "
                    "outlet=excluded.outlet, review_url=excluded.review_url, "
                    "release_date=COALESCE(excluded.release_date, picks.release_date), type=excluded.type",
                    (week, title, i, p["artist"], p["album"], p.get("mbid") or None, p.get("blurb"), p.get("score"),
                     p.get("outlet"), p.get("review_url"), p.get("release_date"), p.get("type"), self.clock()))
                keep.append((p["artist"], p["album"]))
            # Picks dropped from a re-sent week go
            rows = self.c.execute("SELECT id, artist, album FROM picks WHERE week=?", (week,)).fetchall()
            for r in rows:
                if (r["artist"], r["album"]) not in keep:
                    self.c.execute("DELETE FROM picks WHERE id=?", (r["id"],))
            self.c.execute("COMMIT")
        except Exception:
            self.c.execute("ROLLBACK")
            raise
        return len(picks)

    def weeks(self) -> list[str]:
        return [r[0] for r in self.c.execute("SELECT DISTINCT week FROM picks ORDER BY week DESC")]

    def issues(self) -> list[dict]:
        """Each week with its newsletter's name, newest first."""
        return [{"week": r[0], "title": r[1]} for r in self.c.execute(
            "SELECT week, MIN(title) FROM picks GROUP BY week ORDER BY week DESC")]

    def week(self, week: str) -> list[dict]:
        return [dict(r) for r in self.c.execute("SELECT * FROM picks WHERE week=? ORDER BY position", (week,))]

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
