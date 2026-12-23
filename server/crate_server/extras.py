"""0.11 extras: what Lidarr already has or is after, and tour dates for artist pages.

Lidarr: its albums are read every half hour (one request) and matched by MusicBrainz release-group ID, which is
what Lidarr calls foreignAlbumId. Search results, album pages, artist pages and picks then say "Lidarr is after
this" for albums it monitors but hasn't got, so the two don't fetch the same thing.

Tours: Ticketmaster's Discovery API, near the same places as the Mac's weekly tour alerts. Only events whose acts
include the artist by name count (not tribute acts), looked up when an artist page is opened and kept for 12 hours.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time

import httpx

log = logging.getLogger(__name__)

LIDARR_EVERY_S = 1800
TOURS_CACHE_S = 12 * 3600
TICKETMASTER = "https://app.ticketmaster.com/discovery/v2/events.json"


def _norm(name: str | None) -> str:
    return re.sub(r"[^a-z0-9]", "", (name or "").lower())


class Lidarr:
    def __init__(self, url: str, api_key: str, http: httpx.AsyncClient | None = None, clock=time.time):
        self.url, self.key = url.rstrip("/"), api_key
        self.http = http or httpx.AsyncClient(timeout=60)
        self.clock = clock
        self.albums: dict[str, str] = {}   # release-group ID -> "has" or "wanted"
        self.read_at: float | None = None
        self.error: str | None = None

    @property
    def enabled(self) -> bool:
        return bool(self.url and self.key)

    async def refresh(self) -> int:
        r = await self.http.get(f"{self.url}/api/v1/album", headers={"X-Api-Key": self.key})
        r.raise_for_status()
        out = {}
        for a in r.json():
            rg = a.get("foreignAlbumId")
            if not rg:
                continue
            files = (a.get("statistics") or {}).get("trackFileCount") or 0
            if files:
                out[rg] = "has"
            elif a.get("monitored"):
                out[rg] = "wanted"
        self.albums, self.read_at, self.error = out, self.clock(), None
        return len(out)

    async def run_forever(self) -> None:
        while True:
            try:
                n = await self.refresh()
                log.debug("Lidarr: %s albums", n)
            except Exception as e:
                self.error = f"{type(e).__name__}: {e}"[:200]
                log.warning("couldn't read Lidarr's albums: %s", self.error)
            await asyncio.sleep(LIDARR_EVERY_S)

    def state(self, rg_mbid: str | None) -> str | None:
        return self.albums.get(rg_mbid) if rg_mbid else None


def parse_places(spec: str) -> list[tuple[str, float, float, int]]:
    out = []
    for part in (spec or "").split(";"):
        bits = part.strip().split(":")
        if len(bits) == 4:
            try:
                out.append((bits[0].strip(), float(bits[1]), float(bits[2]), int(bits[3])))
            except ValueError:
                log.warning("ignoring tour place %r (want name:lat:lon:miles)", part)
    return out


class Tours:
    SCHEMA = "CREATE TABLE IF NOT EXISTS tours(artist TEXT PRIMARY KEY, json TEXT NOT NULL, fetched_at REAL NOT NULL)"

    def __init__(self, db, api_key: str, places: str, http: httpx.AsyncClient | None = None, clock=time.time):
        self.c, self.key, self.places = db.c, api_key, parse_places(places)
        self.http = http or httpx.AsyncClient(timeout=15)
        self.clock = clock
        self.c.execute(self.SCHEMA)

    @property
    def enabled(self) -> bool:
        return bool(self.key and self.places)

    async def _events(self, artist: str, lat: float, lon: float, miles: int) -> list[dict]:
        for attempt in range(3):
            r = await self.http.get(TICKETMASTER, params={
                "apikey": self.key, "keyword": artist, "latlong": f"{lat},{lon}", "radius": miles, "unit": "miles",
                "sort": "date,asc", "classificationName": "music", "size": 50})
            if r.status_code == 429 and attempt < 2:
                await asyncio.sleep(2 * (attempt + 1))
                continue
            r.raise_for_status()
            return (r.json().get("_embedded") or {}).get("events", [])
        return []

    async def for_artist(self, artist: str) -> list[dict]:
        """Upcoming shows near your places: [{"date", "time", "name", "venue", "city", "near", "url"}], soonest first."""
        k = _norm(artist)
        row = self.c.execute("SELECT json, fetched_at FROM tours WHERE artist=?", (k,)).fetchone()
        if row and self.clock() - row[1] < TOURS_CACHE_S:
            return json.loads(row[0])
        seen, out = set(), []
        for near, lat, lon, miles in self.places:
            for e in await self._events(artist, lat, lon, miles):
                acts = (e.get("_embedded") or {}).get("attractions") or []
                if e.get("id") in seen or not any(_norm(a.get("name")) == k for a in acts):
                    continue  # tribute acts, or the name only in the event's title
                seen.add(e["id"])
                venue = ((e.get("_embedded") or {}).get("venues") or [{}])[0]
                start = (e.get("dates") or {}).get("start") or {}
                out.append({"date": start.get("localDate"), "time": (start.get("localTime") or "")[:5] or None,
                            "name": e.get("name"), "venue": venue.get("name"),
                            "city": (venue.get("city") or {}).get("name"), "near": near, "url": e.get("url")})
            await asyncio.sleep(0.25)  # Ticketmaster allows 5 a second
        out.sort(key=lambda x: (x["date"] or "9999", x["time"] or ""))
        self.c.execute("INSERT OR REPLACE INTO tours(artist, json, fetched_at) VALUES(?,?,?)",
                       (k, json.dumps(out), self.clock()))
        return out
