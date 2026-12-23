"""Library upgrades: albums you only have as MP3 (or AAC), and albums missing tracks.

The library index already knows each album's format and track count. For albums tagged with their MusicBrainz ID,
a slow background check compares the track count with MusicBrainz's: an album with fewer tracks than its shortest
official release is missing some. Albums you play most in Plex come first.

An upgrade is an ordinary request that may only be filled in FLAC (or, to fill gaps in an album you have as FLAC,
only FLAC; otherwise the usual formats). Once it's filed, the old copy is moved to <library>/.crate-replaced/, never
deleted: the library scan and Plex skip folders whose names start with a dot.
"""

from __future__ import annotations

import asyncio
import logging
import time

import httpx

from . import db as D
from .library import key

log = logging.getLogger(__name__)

SCHEMA = """
CREATE TABLE IF NOT EXISTS library_mb(
  path TEXT PRIMARY KEY, rg_mbid TEXT NOT NULL, min_tracks INTEGER, checked_at REAL NOT NULL);
"""
RECHECK_DAYS = 90
BATCH = 20            # albums checked each round
ROUND_S = 600         # between rounds: about 2,900 albums a day at most, well within MusicBrainz's limits
PLAYS_TTL_S = 6 * 3600
OPEN = (D.QUEUED, D.RESOLVING, D.SEARCHING, D.DOWNLOADING, D.NOT_RELEASED, D.WAITING_RETRY, D.NEEDS_ATTENTION)


def expected_tracks(counts: list[tuple[str, int]]) -> int | None:
    """The fewest tracks any official release has (any release, if none is marked official)."""
    official = [n for status, n in counts if status == "Official"] or [n for _, n in counts]
    return min(official) if official else None


class Upgrades:
    def __init__(self, db, mb, library, plex=None, clock=time.time):
        self.db, self.c, self.mb, self.library, self.plex, self.clock = db, db.c, mb, library, plex, clock
        self.c.executescript(SCHEMA)
        self._plays: tuple[float, dict[str, int]] = (0.0, {})

    # ------------------------------------------------------------ the background check
    async def run_forever(self) -> None:
        while True:
            try:
                await self.check_some()
            except Exception:
                log.exception("checking albums for missing tracks failed")
            await asyncio.sleep(ROUND_S)

    def due(self, limit: int = BATCH) -> list[dict]:
        old = self.clock() - RECHECK_DAYS * 86400
        return [dict(r) for r in self.c.execute(
            "SELECT l.path, l.rg_mbid FROM library l LEFT JOIN library_mb m ON m.path = l.path "
            "WHERE l.has_audio=1 AND l.rg_mbid IS NOT NULL AND l.tracks IS NOT NULL "
            "AND (m.path IS NULL OR m.rg_mbid != l.rg_mbid OR m.checked_at < ?) ORDER BY m.checked_at IS NOT NULL, "
            "m.checked_at LIMIT ?", (old, limit))]

    async def check_some(self, limit: int = BATCH) -> int:
        n = 0
        for a in self.due(limit):
            try:
                counts = await self.mb.release_track_counts(a["rg_mbid"])
            except httpx.HTTPStatusError as e:
                if e.response.status_code not in (400, 404):
                    break  # MusicBrainz busy: try again next round
                counts = []  # a release group that's gone: nothing to compare with
            except httpx.HTTPError:
                break
            self.c.execute("INSERT OR REPLACE INTO library_mb(path, rg_mbid, min_tracks, checked_at) VALUES(?,?,?,?)",
                           (a["path"], a["rg_mbid"], expected_tracks(counts), self.clock()))
            n += 1
        return n

    # ------------------------------------------------------------ the list
    async def plays(self) -> dict[str, int]:
        """Plex's play count for each album, by artist and album name (looked up at most every six hours)."""
        when, plays = self._plays
        if self.clock() - when < PLAYS_TTL_S or not (self.plex and self.plex.enabled):
            return plays
        try:
            plays = await self.plex.album_plays()
        except (httpx.HTTPError, ValueError, KeyError):
            log.warning("couldn't get play counts from Plex", exc_info=True)
        self._plays = (self.clock(), plays)
        return plays

    def _open_upgrades(self) -> dict[str, dict]:
        rows = self.c.execute(f"SELECT id, status, upgrade_of FROM jobs WHERE upgrade_of IS NOT NULL "
                              f"AND status IN ({','.join('?' * len(OPEN))})", OPEN).fetchall()
        return {r["upgrade_of"]: {"request_id": r["id"], "request_status": r["status"]} for r in rows}

    async def list(self) -> dict:
        plays = await self.plays()
        asked = self._open_upgrades()

        def item(r, **extra) -> dict:
            k = key(r["artist"], r["album"])
            return {"path": r["path"], "artist": r["artist"], "album": r["album"], "year": r["year"],
                    "rg_mbid": r["rg_mbid"], "tracks": r["tracks"], "fmt": r["fmt"],
                    "plays": plays.get(k or "", 0), "request_id": None, "request_status": None,
                    **asked.get(r["path"], {}), **extra}

        lossy = [item(r) for r in self.c.execute(
            "SELECT * FROM library WHERE has_audio=1 AND lossless=0")]
        incomplete = [item(r, expected=r["min_tracks"], missing=r["min_tracks"] - r["tracks"]) for r in self.c.execute(
            "SELECT l.*, m.min_tracks FROM library l JOIN library_mb m ON m.path = l.path "
            "WHERE l.has_audio=1 AND m.min_tracks IS NOT NULL AND l.tracks < m.min_tracks")]
        order = lambda a: (-a["plays"], (a["artist"] or "").casefold(), a["year"] or "")
        lossy.sort(key=order)
        incomplete.sort(key=order)
        checked = self.c.execute("SELECT COUNT(*) FROM library_mb").fetchone()[0]
        taggable = self.c.execute("SELECT COUNT(*) FROM library WHERE has_audio=1 AND rg_mbid IS NOT NULL").fetchone()[0]
        unread = self.c.execute("SELECT COUNT(*) FROM library WHERE has_audio=1 AND tracks IS NULL").fetchone()[0]
        return {"lossy": lossy, "incomplete": incomplete, "checked": checked, "to_check": max(taggable - checked, 0),
                "unread": unread}

    # ------------------------------------------------------------ asking for one
    def request(self, path: str, want: str) -> tuple[dict, bool]:
        """(the job, whether it's new). want: "flac" (a lossless copy) or "complete" (the whole album again)."""
        a = self.library.album_at(path)
        if not a:
            raise LookupError("That album isn't in the library index")
        if want not in ("flac", "complete"):
            raise ValueError("want must be flac or complete")
        open_one = self._open_upgrades().get(path)
        if open_one:
            return dict(self.db.job(open_one["request_id"])), False
        formats = "flac" if want == "flac" or a["lossless"] else None
        jid = self.db.create_job(a["artist"], a["album"], a["rg_mbid"])
        self.db.update_job(jid, upgrade_of=path, formats=formats)
        why = "a FLAC copy" if want == "flac" else f"the whole album ({a['tracks']} tracks here)"
        self.db.log(jid, f"upgrade: getting {why}; the copy in {path} is moved aside once it's filed")
        return dict(self.db.job(jid)), True
