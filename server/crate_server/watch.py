"""New releases from the artists in your library.

Once a week, for every artist in the library: find them on MusicBrainz (once, then remembered), then ask for their
albums and EPs first released from a few weeks ago to a few months ahead. Anything you don't have, haven't asked for,
and haven't been shown before goes into Picks as a "From your artists" issue, with a notification.
"""

from __future__ import annotations

import asyncio
import logging
import time
import urllib.parse
from collections import Counter

from .library import key, norm

log = logging.getLogger(__name__)

TITLE = "From your artists"
SCHEMA = """
CREATE TABLE IF NOT EXISTS watch_artists(
  key TEXT PRIMARY KEY,           -- normalised artist name, as the library groups them
  name TEXT NOT NULL,
  mbid TEXT,                      -- NULL: couldn't tell which MusicBrainz artist this is
  checked_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS settings_kv(k TEXT PRIMARY KEY, v TEXT);
"""
SKIP = {norm(n) for n in ("Various Artists", "Various", "VA", "Soundtrack", "Unknown Artist", "Unknown",
                          "Original Soundtrack")}
RETRY_UNKNOWN_DAYS = 30


def _day(t: float) -> str:
    return time.strftime("%Y-%m-%d", time.gmtime(t))


class Watcher:
    def __init__(self, db, mb, library, picks, jobs_db, notifier, *, every_days: float = 7, types: str = "album,ep",
                 back_days: int = 42, ahead_days: int = 183, pause_s: float = 2.0, clock=time.time, plex=None):
        self.plex = plex  # 0.10: new releases from the artists you play most come first
        self.c = db.c
        self.c.executescript(SCHEMA)
        self.mb, self.library, self.picks, self.jobs_db, self.notifier = mb, library, picks, jobs_db, notifier
        self.every_days, self.back_days, self.ahead_days, self.pause_s = every_days, back_days, ahead_days, pause_s
        self.types = {t.strip().lower() for t in types.split(",") if t.strip()}
        self.clock = clock
        self.progress: dict = {"running": False, "artists": 0, "checked": 0, "found": 0, "error": None}
        self._task: asyncio.Task | None = None

    # ------------------------------------------------------------ state
    def _get(self, k: str) -> str | None:
        r = self.c.execute("SELECT v FROM settings_kv WHERE k=?", (k,)).fetchone()
        return r[0] if r else None

    def _set(self, k: str, v: str) -> None:
        self.c.execute("INSERT OR REPLACE INTO settings_kv(k, v) VALUES(?,?)", (k, v))

    def status(self) -> dict:
        last = self._get("watch_last_run")
        return {**self.progress, "last_run_at": float(last) if last else None,
                "last_found": int(self._get("watch_last_found") or 0)}

    def due(self) -> bool:
        last = self._get("watch_last_run")
        return not last or self.clock() - float(last) >= self.every_days * 86400

    # ------------------------------------------------------------ running
    async def run_forever(self, check_every: float = 3600) -> None:
        await asyncio.sleep(60)  # let the server settle (and a first library scan start) before the first check
        while True:
            if self.due() and not self.progress["running"]:
                await self.run()
            await asyncio.sleep(check_every)

    def start(self) -> bool:
        """Check now, in the background. False if a check is already running."""
        if self.progress["running"]:
            return False
        self._task = asyncio.get_running_loop().create_task(self.run())
        return True

    async def run(self) -> list[dict]:
        self.progress = {"running": True, "artists": 0, "checked": 0, "found": 0, "error": None}
        try:
            found = await self._run()
            now = self.clock()
            self._set("watch_last_run", str(now))
            self._set("watch_last_found", str(len(found)))
            if found:
                week = _day(now)
                self.picks.append(week, found, TITLE)
                await self._notify(week, found)
            log.info("new releases: %s found from %s artists", len(found), self.progress["artists"])
            return found
        except Exception as e:
            log.exception("new-release check failed")
            self.progress["error"] = str(e)
            return []
        finally:
            self.progress["running"] = False

    def artists(self) -> list[tuple[str, str, list[str], int]]:
        """(key, name as spelled most often, the release-group IDs of their albums, album count), most albums first."""
        names: dict[str, Counter] = {}
        rgs: dict[str, list[str]] = {}
        for artist, rg in self.c.execute("SELECT artist, rg_mbid FROM library WHERE has_audio=1 AND artist IS NOT NULL"):
            k = norm(artist)
            if not k or k in SKIP:
                continue
            names.setdefault(k, Counter())[artist] += 1
            if rg:
                rgs.setdefault(k, []).append(rg)
        out = [(k, c.most_common(1)[0][0], rgs.get(k, []), sum(c.values())) for k, c in names.items()]
        out.sort(key=lambda a: -a[3])
        return out

    async def artist_id(self, k: str, name: str, rg_ids: list[str]) -> str | None:
        row = self.c.execute("SELECT mbid, checked_at FROM watch_artists WHERE key=?", (k,)).fetchone()
        if row and (row[0] or self.clock() - row[1] < RETRY_UNKNOWN_DAYS * 86400):
            return row[0]
        found = None
        for rg in rg_ids[:2]:  # most reliable: an album of theirs that's tagged with its MusicBrainz ID
            a = await self.mb.artist_of_release_group(rg)
            if a and norm(a["name"]) == k:
                found = a
                break
        if not found:
            found = await self.mb.find_artist(name)
        self.c.execute("INSERT OR REPLACE INTO watch_artists(key, name, mbid, checked_at) VALUES(?,?,?,?)",
                       (k, name, found["id"] if found else None, self.clock()))
        return found["id"] if found else None

    async def _run(self) -> list[dict]:
        now = self.clock()
        date_from, date_to = _day(now - self.back_days * 86400), _day(now + self.ahead_days * 86400)
        artists = self.artists()
        self.progress["artists"] = len(artists)
        seen_ids, seen_names = self.picks.seen()
        jobs = self.jobs_db.jobs(limit=100000)
        asked_ids = {j["rg_mbid"] for j in jobs if j["rg_mbid"]}
        asked_names = {key(j["artist"], j["album"]) for j in jobs}
        plays = await self.artist_plays()
        artists.sort(key=lambda a: -plays.get(a[0], 0))  # stable: most albums next
        found: list[dict] = []
        for k, name, rg_ids, count in artists:
            try:
                arid = await self.artist_id(k, name, rg_ids)
                if arid:
                    for rg in await self.mb.new_release_groups(arid, date_from, date_to):
                        if (rg["type"] or "").lower() not in self.types:
                            continue
                        nk = key(rg["artist"], rg["title"])
                        if rg["id"] in seen_ids or nk in seen_names or rg["id"] in asked_ids or nk in asked_names:
                            continue
                        if self.library and self.library.match(rg["id"], rg["artist"], rg["title"]):
                            continue
                        seen_ids.add(rg["id"])
                        seen_names.add(nk)
                        played = plays.get(k, 0)
                        found.append({"artist": rg["artist"], "album": rg["title"], "mbid": rg["id"],
                                      "type": rg["type"], "release_date": rg["date"], "plays": played,
                                      "score": f"{played} plays" if played else None,
                                      "blurb": f"New from {name}: you have {count} of their "
                                               f"{'albums' if count != 1 else 'album'}"
                                               + (f" and have played them {played} times in Plex." if played
                                                  else ".")})
                        self.progress["found"] = len(found)
            except Exception as e:  # MusicBrainz hiccup on one artist: carry on with the rest, after a breather
                log.warning("new-release check for %s failed: %s", name, e)
                if self.pause_s:
                    await asyncio.sleep(30)
            self.progress["checked"] += 1
            if self.pause_s:
                await asyncio.sleep(self.pause_s)  # leave MusicBrainz room for searches from the app
        found.sort(key=lambda p: p["release_date"] or "", reverse=True)
        found.sort(key=lambda p: -p["plays"])  # the artists you play most first, newest first within each
        return found

    async def artist_plays(self) -> dict[str, int]:
        """Plays in Plex per artist (normalised name); empty without Plex, or if Plex can't be reached."""
        if not self.plex or not getattr(self.plex, "enabled", False):
            return {}
        try:
            stats = await self.plex.album_stats()
        except Exception as e:
            log.warning("couldn't get play counts from Plex: %s", e)
            return {}
        out: dict[str, int] = {}
        for s in stats.values():
            k = norm(s["artist"])
            if k:
                out[k] = out.get(k, 0) + s["plays"]
        return out

    async def _notify(self, week: str, found: list[dict]) -> None:
        if not self.notifier:
            return
        link = f"crate://picks?week={week}&title={urllib.parse.quote(TITLE)}"
        n = len(found)
        names = ", ".join(f"{p['artist']} – {p['album']}" for p in found[:4]) + (f" and {n - 4} more" if n > 4 else "")
        try:
            await self.notifier.send(f"New from your artists: {n} {'album' if n == 1 else 'albums'}", names,
                                     tags=["sparkles"], click=link, kind="new_picks", extra={"url": link})
        except Exception:
            log.exception("couldn't send the new-release notification")
