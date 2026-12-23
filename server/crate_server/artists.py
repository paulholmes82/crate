"""Artist pages: an artist's albums and EPs from MusicBrainz, with what's in the library and requested marked.

Which MusicBrainz artist a name means is worked out the way the weekly new-releases check does it (an album of
theirs in the library tagged with its MusicBrainz ID is the most reliable), and remembered in the same table, so
the two agree. When a name could be several artists and nothing in the library says which, the app is given the
choice. Discographies are kept for a day.
"""

from __future__ import annotations

import json
import time

from .library import norm

SCHEMA = """
CREATE TABLE IF NOT EXISTS artist_pages(mbid TEXT PRIMARY KEY, json TEXT NOT NULL, fetched_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS watch_artists(
  key TEXT PRIMARY KEY, name TEXT NOT NULL, mbid TEXT, checked_at REAL NOT NULL);
"""

CACHE_S = 86400


def _credit(rg: dict) -> str:
    return "".join(c.get("name", "") + c.get("joinphrase", "") for c in rg.get("artist-credit", []))


class Artists:
    def __init__(self, db, mb, clock=time.time):
        self.c, self.mb, self.clock = db.c, mb, clock
        self.c.executescript(SCHEMA)

    async def resolve(self, name: str) -> tuple[str | None, list[dict]]:
        """(the artist's MusicBrainz ID, or None with the artists to choose from)."""
        k = norm(name)
        row = self.c.execute("SELECT mbid FROM watch_artists WHERE key=? AND mbid IS NOT NULL", (k,)).fetchone()
        if row:
            return row[0], []
        rgs = [r[0] for r in self.c.execute(
            "SELECT rg_mbid FROM library WHERE rg_mbid IS NOT NULL AND has_audio=1 AND artist IS NOT NULL "
            "AND lower(artist)=lower(?) LIMIT 2", (name,))] if self._has_library() else []
        for rg in rgs:
            a = await self.mb.artist_of_release_group(rg, background=False)
            if a and norm(a["name"]) == k:
                self._remember(k, a["name"], a["id"])
                return a["id"], []
        found = await self.mb.search_artists(name)
        exact = [a for a in found if norm(a["name"]) == k or any(norm(x) == k for x in a["aliases"])]
        strong = [a for a in exact if a["score"] >= 90]
        if len(strong) == 1:
            self._remember(k, strong[0]["name"], strong[0]["id"])
            return strong[0]["id"], []
        return None, [{x: a[x] for x in ("id", "name", "disambiguation", "country")} for a in (exact or found)[:8]]

    def _has_library(self) -> bool:
        return bool(self.c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='library'").fetchone())

    def _remember(self, k: str, name: str, mbid: str) -> None:
        self.c.execute("INSERT OR REPLACE INTO watch_artists(key, name, mbid, checked_at) VALUES(?,?,?,?)",
                       (k, name, mbid, self.clock()))

    def remember_choice(self, name: str, mbid: str, real_name: str) -> None:
        """The app picked which artist a name means: use it from now on (for the new-releases check too)."""
        self._remember(norm(name), real_name, mbid)

    async def page(self, mbid: str, background: bool = False) -> dict:
        """{"id", "name", "disambiguation", "albums": [...]}, albums newest first, as search results are."""
        row = self.c.execute("SELECT json, fetched_at FROM artist_pages WHERE mbid=?", (mbid,)).fetchone()
        if row and self.clock() - row[1] < CACHE_S:
            return json.loads(row[0])
        a = await self.mb.artist(mbid, background=background)
        albums = []
        for rg in await self.mb.artist_release_groups(mbid, background=background):
            secondary = rg.get("secondary-types") or []
            albums.append({
                "id": rg["id"], "title": rg["title"], "artist": _credit(rg) or a["name"],
                "year": (rg.get("first-release-date") or "")[:4] or None,
                "date": rg.get("first-release-date") or None,
                "type": " + ".join(filter(None, [rg.get("primary-type")] + secondary)) or None,
                "studio": not secondary,
                "cover_url": f"https://coverartarchive.org/release-group/{rg['id']}/front-250",
            })
        albums.sort(key=lambda r: r["date"] or "0000", reverse=True)
        out = {**a, "albums": albums}
        self.c.execute("INSERT OR REPLACE INTO artist_pages(mbid, json, fetched_at) VALUES(?,?,?)",
                       (mbid, json.dumps(out), self.clock()))
        return out
