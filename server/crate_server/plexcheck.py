"""After filing an album, check that Plex filed it right: under the right artist, with a cover and every track.

Plex sometimes matches an album to the wrong artist, splits an artist in two, or misses tracks, and you'd only
notice by chance in Plexamp. A check runs a few minutes after Crate asks Plex to scan the folder (sooner if Plex's
webhook says it has added the album), and is tried again before anything is reported, since Plex adds tracks over
a minute or two. Only problems are notified; a good import is just noted in the request's log.
"""

from __future__ import annotations

import asyncio
import logging
import time

import httpx

from .library import key, norm

log = logging.getLogger(__name__)

SCHEMA = """
CREATE TABLE IF NOT EXISTS plex_checks(
  job_id INTEGER PRIMARY KEY, artist TEXT NOT NULL, album TEXT NOT NULL, tracks INTEGER NOT NULL,
  due_at REAL NOT NULL, tries INTEGER NOT NULL DEFAULT 0);
"""


def problems(found: dict | None, artist: str, tracks: int) -> list[str]:
    """What's wrong with what Plex made of the album (empty: nothing)."""
    if found is None:
        return ["Plex hasn't added it"]
    out = []
    if norm(found["artist"]) != norm(artist):
        out.append(f"Plex filed it under “{found['artist']}”")
    if found["tracks"] < tracks:
        out.append(f"Plex shows {found['tracks']} of its {tracks} tracks")
    if not found["cover"]:
        out.append("Plex has no cover for it")
    return out


SHELF = "From Crate"
ORIGIN_LABELS = {"request": "Requested", "picks": "Picks", "new release": "New release", "for you": "For you",
                 "upgrade": "Upgrade"}


def shelf_label(origin: str | None) -> str:
    """The Plex label for an album Crate filed: "Crate: Picks", or just "Crate" for requests from before 0.10."""
    return f"Crate: {ORIGIN_LABELS[origin]}" if origin in ORIGIN_LABELS else "Crate"


class PlexChecks:
    FIRST_S = 180   # after the scan request
    AGAIN_S = 600   # between tries
    TRIES = 3       # so about 25 minutes before a problem is reported

    def __init__(self, db, plex, notifier, clock=time.time, link=None, shelf: bool = True):
        self.db, self.plex, self.notifier, self.clock = db, plex, notifier, clock
        self.link = link or (lambda job_id: None)
        self.shelf = shelf
        self.db.c.executescript(SCHEMA)

    def schedule(self, job_id: int, artist: str, album: str, tracks: int) -> None:
        self.db.c.execute(
            "INSERT INTO plex_checks(job_id, artist, album, tracks, due_at) VALUES(?,?,?,?,?) "
            "ON CONFLICT(job_id) DO UPDATE SET due_at=excluded.due_at, tries=0, tracks=excluded.tracks",
            (job_id, artist, album, tracks, self.clock() + self.FIRST_S))

    def pending(self) -> list[dict]:
        return [dict(r) for r in self.db.c.execute("SELECT * FROM plex_checks ORDER BY due_at")]

    def added(self, artist: str, album: str) -> int:
        """Plex says it added this album (its library.new webhook): check it in a few seconds. Returns how many
        checks that brings forward."""
        n = 0
        for c in self.pending():
            if norm(c["album"]) == norm(album) and c["due_at"] > self.clock() + 20:
                # Plex can't have filed it under a different album title, but the artist may well differ
                self.db.c.execute("UPDATE plex_checks SET due_at=? WHERE job_id=?", (self.clock() + 20, c["job_id"]))
                n += 1
        return n

    async def run_due(self) -> None:
        if not (self.plex and self.plex.enabled):
            return
        for c in self.pending():
            if c["due_at"] > self.clock():
                break
            await self.check(c)

    async def check(self, c: dict) -> None:
        job_id, tries = c["job_id"], c["tries"] + 1
        try:
            found = await self.plex.album_details(c["artist"], c["album"])
        except (httpx.HTTPError, ValueError, KeyError) as e:
            if tries >= self.TRIES:
                self._done(job_id, f"couldn't check it in Plex ({e.__class__.__name__}); not checking again")
            else:
                self._again(job_id, tries)
            return
        wrong = problems(found, c["artist"], c["tracks"])
        if found and found.get("key"):
            await self.shelve(job_id, found["key"])
        if not wrong:
            self._done(job_id, f"Plex has it: {found['tracks']} tracks under {found['artist']}, with its cover")
            return
        if tries < self.TRIES:
            self._again(job_id, tries)
            return
        self._done(job_id, "Plex check: " + "; ".join(wrong))
        what = "; ".join(wrong)
        if found:
            body = f"{what[0].upper()}{what[1:]}. Open it in Plex to fix it (⋯ → Fix Match, or Refresh Metadata)."
        else:
            body = (f"{what} 25 minutes after it was filed. Plex may not have noticed the folder: "
                    f"scan the music library in Plex.")
        url = found["url"] if found else self.link(job_id)
        await self.notifier.send(f"Check in Plex: {c['artist']} – {c['album']}", body, tags=["mag"], click=url,
                                 kind="plex_check", job=self.db.job(job_id), extra={"url": url} if url else None)

    async def shelve(self, job_id: int, rating_key: str) -> bool:
        """Puts a filed album on Plex's From Crate shelf: the collection, plus a label saying where it came from."""
        if not self.shelf:
            return False
        job = self.db.job(job_id)
        if not job or job["shelved"]:
            return False
        try:
            await self.plex.add_tags(rating_key, collection=SHELF, label=shelf_label(job["origin"]))
        except Exception as e:
            log.warning("couldn't add job %s to Plex's %s collection: %s", job_id, SHELF, e)
            return False
        self.db.update_job(job_id, shelved=1)
        self.db.log(job_id, f"added to Plex's “{SHELF}” collection ({shelf_label(job['origin'])})")
        return True

    async def backfill_shelf(self, pause_s: float = 0.5) -> int:
        """Puts albums Crate filed before 0.10 on the shelf too, once: matched by name against Plex's albums."""
        if not self.shelf or not self.plex or not self.plex.enabled:
            return 0
        todo = [dict(r) for r in self.db.c.execute(
            "SELECT id, artist, album FROM jobs WHERE status='imported' AND shelved IS NULL ORDER BY id")]
        if not todo:
            return 0
        stats = await self.plex.album_stats()
        done = 0
        for j in todo:
            found = stats.get(key(j["artist"], j["album"]) or "")
            if not found:
                self.db.update_job(j["id"], shelved=0)
                continue
            if await self.shelve(j["id"], found["key"]):
                done += 1
                if pause_s:
                    await asyncio.sleep(pause_s)
        log.info("put %s earlier albums on Plex's %s shelf", done, SHELF)
        return done

    def _again(self, job_id: int, tries: int) -> None:
        self.db.c.execute("UPDATE plex_checks SET tries=?, due_at=? WHERE job_id=?",
                          (tries, self.clock() + self.AGAIN_S, job_id))

    def _done(self, job_id: int, message: str) -> None:
        self.db.c.execute("DELETE FROM plex_checks WHERE job_id=?", (job_id,))
        self.db.log(job_id, message)
