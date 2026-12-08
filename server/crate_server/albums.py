"""Album details for the app: the tracklist and the rest, from MusicBrainz or (when it lacks the album) Deezer,
Apple Music or Discogs. Cached for a few days so browsing doesn't hammer anyone."""

from __future__ import annotations

import json
import time
from dataclasses import asdict

from .musicbrainz import album_details

SCHEMA = """
CREATE TABLE IF NOT EXISTS album_cache(id TEXT PRIMARY KEY, json TEXT NOT NULL, fetched_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS album_lookup(key TEXT PRIMARY KEY, album_id TEXT, fetched_at REAL NOT NULL);
"""
TTL = 3 * 86400
MISS_TTL = 86400  # "not found anywhere" is remembered for a day


class Albums:
    def __init__(self, db, mb, catalogs, clock=time.time):
        self.c = db.c
        self.c.executescript(SCHEMA)
        self.mb, self.catalogs, self.clock = mb, catalogs, clock

    def _cached(self, id_: str) -> dict | None:
        r = self.c.execute("SELECT json, fetched_at FROM album_cache WHERE id=?", (id_,)).fetchone()
        return json.loads(r[0]) if r and self.clock() - r[1] < TTL else None

    async def get(self, id_: str) -> dict:
        hit = self._cached(id_)
        if hit:
            return hit
        if ":" in id_:
            if not self.catalogs:
                raise LookupError("no other catalogues configured")
            meta, rel = await self.catalogs.album(id_)
            d = {**meta, "tracks": [{"disc": t.disc, "number": t.number, "title": t.title,
                                     "length_ms": t.length_ms} for t in rel.tracks], "editions": []}
        else:
            d = await album_details(self.mb, id_)
        d["discs"] = len({t["disc"] for t in d["tracks"]}) or 1
        d["length_ms"] = sum(t["length_ms"] or 0 for t in d["tracks"]) or None
        self.c.execute("INSERT OR REPLACE INTO album_cache(id, json, fetched_at) VALUES(?,?,?)",
                       (id_, json.dumps(d), self.clock()))
        return d

    async def find_id(self, artist: str, album: str) -> str | None:
        """MusicBrainz first, then the other catalogues."""
        key = f"{artist.lower()}\0{album.lower()}"
        r = self.c.execute("SELECT album_id, fetched_at FROM album_lookup WHERE key=?", (key,)).fetchone()
        if r and self.clock() - r[1] < (TTL if r[0] else MISS_TTL):
            return r[0]
        rg = await self.mb.find_release_group(artist, album)
        found = rg["id"] if rg else None
        if not found and self.catalogs:
            hit = await self.catalogs.find(artist, album)
            found = hit["id"] if hit else None
        self.c.execute("INSERT OR REPLACE INTO album_lookup(key, album_id, fetched_at) VALUES(?,?,?)",
                       (key, found, self.clock()))
        return found
