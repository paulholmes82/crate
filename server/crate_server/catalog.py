"""Other places to find an album's tracklist when MusicBrainz doesn't have it yet.

New and small releases often reach Deezer and Apple Music (through their distributor) weeks before anyone adds
them to MusicBrainz. Discogs covers older and physical-only releases, and needs a free personal token.

Every source returns the same shape:
  find(artist, album) -> {"id": "deezer:123", "title", "artist", "type", "date", "cover_url", "tracks"} or None
  album(id)           -> (details dict, Release) with the full tracklist
"""

from __future__ import annotations

import asyncio
import logging
import re
import time

import httpx

from .matching import Release, Track, title_sim

log = logging.getLogger(__name__)

UA = "crate-server/0.8 ( https://github.com/paulholmes82/crate )"
MIN_MATCH = 0.75
_SUFFIX = re.compile(r"\s+-\s+(EP|Single)$", re.I)  # iTunes: "Name - EP"


def _score(artist: str, album: str, found_artist: str, found_album: str) -> float:
    return 0.6 * title_sim(album, found_album) + 0.4 * title_sim(artist, found_artist)


def _type(t: str | None) -> str | None:
    return {"album": "Album", "ep": "EP", "single": "Single", "compile": "Compilation"}.get((t or "").lower(), t)


class _Source:
    name = ""
    min_interval = 0.2

    def __init__(self, http: httpx.AsyncClient | None = None):
        self.http = http or httpx.AsyncClient(timeout=20, headers={"User-Agent": UA, "Accept": "application/json"})
        self._lock = asyncio.Lock()
        self._last = 0.0

    async def _get(self, url: str, params: dict | None = None) -> dict:
        async with self._lock:  # be polite: one request at a time, a little apart
            wait = self.min_interval - (time.monotonic() - self._last)
            if wait > 0:
                await asyncio.sleep(wait)
            r = await self.http.get(url, params=params)
            self._last = time.monotonic()
        r.raise_for_status()
        return r.json()

    def _best(self, artist: str, album: str, items: list[dict]) -> dict | None:
        best, best_score = None, 0.0
        for it in items:
            s = _score(artist, album, it["artist"], it["title"])
            if s > best_score:
                best, best_score = it, s
        return best if best_score >= MIN_MATCH else None


class Deezer(_Source):
    name = "deezer"
    base = "https://api.deezer.com"

    async def find(self, artist: str, album: str) -> dict | None:
        items = []
        for q in (f'artist:"{artist}" album:"{album}"', f"{artist} {album}"):
            data = await self._get(f"{self.base}/search/album", {"q": q, "limit": 10})
            items = [{"id": f"deezer:{a['id']}", "title": a["title"], "artist": a.get("artist", {}).get("name", ""),
                      "type": _type(a.get("record_type")), "date": None, "cover_url": a.get("cover_medium"),
                      "tracks": a.get("nb_tracks")} for a in data.get("data", [])]
            hit = self._best(artist, album, items)
            if hit:
                return hit
        return None

    async def search(self, q: str, limit: int = 20) -> list[dict]:
        """Free-text album search, for the app when MusicBrainz can't help (search-result shape)."""
        data = await self._get(f"{self.base}/search/album", {"q": q, "limit": limit})
        return [{"id": f"deezer:{a['id']}", "title": a["title"], "artist": a.get("artist", {}).get("name", ""),
                 "year": None, "date": None, "type": _type(a.get("record_type")), "cover_url": a.get("cover_medium"),
                 "source": self.name} for a in data.get("data", [])]

    async def album(self, id_: str) -> tuple[dict, Release]:
        n = id_.split(":", 1)[1]
        a = await self._get(f"{self.base}/album/{n}")
        if "error" in a:
            raise LookupError(a["error"].get("message", "not found on Deezer"))
        t = await self._get(f"{self.base}/album/{n}/tracks", {"limit": 300})
        artist = a.get("artist", {}).get("name", "")
        tracks = []
        for i, x in enumerate(t.get("data", []), 1):
            title = x.get("title") or x.get("title_short") or ""
            tracks.append(Track(pos=i, disc=int(x.get("disk_number") or 1), number=int(x.get("track_position") or i),
                                title=title, length_ms=(x.get("duration") or 0) * 1000 or None))
        rel = Release(id=id_, title=a["title"], artist=artist, date=a.get("release_date") or "", tracks=tracks,
                      source=self.name)
        return {"id": id_, "source": self.name, "title": a["title"], "artist": artist,
                "type": _type(a.get("record_type")), "date": a.get("release_date") or None,
                "label": a.get("label") or None, "cover_url": a.get("cover_big") or a.get("cover_medium"),
                "link": a.get("link")}, rel


def _it_type(name: str) -> str:
    m = _SUFFIX.search(name)
    return ("EP" if m.group(1).lower() == "ep" else "Single") if m else "Album"


def _itunes_art(url: str | None) -> str | None:
    return url.replace("100x100bb", "600x600bb") if url else None


class ITunes(_Source):
    name = "itunes"
    base = "https://itunes.apple.com"
    min_interval = 3.0  # Apple allows about 20 requests a minute

    def __init__(self, http=None, country: str = "GB"):
        super().__init__(http)
        self.country = country

    async def find(self, artist: str, album: str) -> dict | None:
        data = await self._get(f"{self.base}/search", {"term": f"{artist} {album}", "entity": "album", "limit": 10,
                                                       "country": self.country})
        items = []
        for c in data.get("results", []):
            name = c.get("collectionName", "")
            items.append({"id": f"itunes:{c['collectionId']}", "title": _SUFFIX.sub("", name),
                          "artist": c.get("artistName", ""), "type": _it_type(name),
                          "date": (c.get("releaseDate") or "")[:10] or None,
                          "cover_url": _itunes_art(c.get("artworkUrl100")), "tracks": c.get("trackCount")})
        return self._best(artist, album, items)

    async def search(self, q: str, limit: int = 20) -> list[dict]:
        data = await self._get(f"{self.base}/search", {"term": q, "entity": "album", "limit": limit,
                                                       "country": self.country})
        out = []
        for c in data.get("results", []):
            name = c.get("collectionName", "")
            date = (c.get("releaseDate") or "")[:10] or None
            out.append({"id": f"itunes:{c['collectionId']}", "title": _SUFFIX.sub("", name),
                        "artist": c.get("artistName", ""), "year": date[:4] if date else None, "date": date,
                        "type": _it_type(name), "cover_url": _itunes_art(c.get("artworkUrl100")),
                        "source": self.name})
        return out

    async def album(self, id_: str) -> tuple[dict, Release]:
        n = id_.split(":", 1)[1]
        data = await self._get(f"{self.base}/lookup", {"id": n, "entity": "song", "limit": 300,
                                                       "country": self.country})
        res = data.get("results", [])
        coll = next((r for r in res if r.get("wrapperType") == "collection"), None)
        if not coll:
            raise LookupError("not found on Apple Music")
        songs = sorted((r for r in res if r.get("wrapperType") == "track"),
                       key=lambda r: (r.get("discNumber") or 1, r.get("trackNumber") or 0))
        tracks = [Track(pos=i, disc=int(s.get("discNumber") or 1), number=int(s.get("trackNumber") or i),
                        title=s.get("trackName", ""), length_ms=s.get("trackTimeMillis"))
                  for i, s in enumerate(songs, 1)]
        name = coll.get("collectionName", "")
        title = _SUFFIX.sub("", name)
        date = (coll.get("releaseDate") or "")[:10]
        label = re.sub(r"^[℗©]\s*\d{4}\s*", "", coll.get("copyright") or "").strip() or None
        rel = Release(id=id_, title=title, artist=coll.get("artistName", ""), date=date, tracks=tracks,
                      source=self.name)
        return {"id": id_, "source": self.name, "title": title, "artist": coll.get("artistName", ""),
                "type": _it_type(name),
                "date": date or None, "label": label, "cover_url": _itunes_art(coll.get("artworkUrl100")),
                "link": (coll.get("collectionViewUrl") or "").split("?")[0] or None}, rel


_DISCOGS_POS = re.compile(r"^(?:CD|DISC)?\s*(\d+)[-.](\d+)$", re.I)
_DISCOGS_SUFFIX = re.compile(r"\s+\(\d+\)$")  # "Hammock (2)" -> "Hammock"


def _duration_ms(s: str | None) -> int | None:
    parts = (s or "").split(":")
    try:
        if len(parts) == 2:
            return (int(parts[0]) * 60 + int(parts[1])) * 1000
        if len(parts) == 3:
            return (int(parts[0]) * 3600 + int(parts[1]) * 60 + int(parts[2])) * 1000
    except ValueError:
        pass
    return None


class Discogs(_Source):
    name = "discogs"
    base = "https://api.discogs.com"
    min_interval = 1.1  # 60 requests a minute with a token

    def __init__(self, token: str, http=None):
        super().__init__(http)
        self.token = token

    async def _get(self, url, params=None):
        return await super()._get(url, {**(params or {}), "token": self.token})

    async def find(self, artist: str, album: str) -> dict | None:
        data = await self._get(f"{self.base}/database/search",
                               {"type": "release", "artist": artist, "release_title": album, "per_page": 10})
        items = []
        for r in data.get("results", []):
            a, _, t = (r.get("title") or "").partition(" - ")
            items.append({"id": f"discogs:{r['id']}", "title": t or a, "artist": _DISCOGS_SUFFIX.sub("", a),
                          "type": None, "date": str(r["year"]) if r.get("year") else None,
                          "cover_url": r.get("cover_image") or r.get("thumb"), "tracks": None})
        return self._best(artist, album, items)

    async def album(self, id_: str) -> tuple[dict, Release]:
        n = id_.split(":", 1)[1]
        r = await self._get(f"{self.base}/releases/{n}")
        artist = " & ".join(_DISCOGS_SUFFIX.sub("", a.get("name", "")) for a in r.get("artists", [])) or ""
        tracks, count = [], 0
        for t in r.get("tracklist", []):
            if t.get("type_", "track") != "track":
                continue
            count += 1
            m = _DISCOGS_POS.match(t.get("position") or "")
            disc, num = (int(m.group(1)), int(m.group(2))) if m else (1, count)
            tracks.append(Track(pos=count, disc=disc, number=num, title=t.get("title", ""),
                                length_ms=_duration_ms(t.get("duration"))))
        date = r.get("released") or (str(r["year"]) if r.get("year") else "")
        date = re.sub(r"-00(-00)?$", "", date)
        rel = Release(id=id_, title=r.get("title", ""), artist=artist, date=date,
                      country=r.get("country") or "", tracks=tracks, source=self.name)
        img = next((i.get("uri") for i in r.get("images", []) if i.get("type") == "primary"), None)
        fmt = ", ".join(f.get("name", "") for f in r.get("formats", []))
        return {"id": id_, "source": self.name, "title": r.get("title", ""), "artist": artist,
                "type": fmt or None, "date": date or None,
                "label": (r.get("labels") or [{}])[0].get("name"), "cover_url": img,
                "link": r.get("uri")}, rel


SOURCE_NAMES = {"musicbrainz": "MusicBrainz", "deezer": "Deezer", "itunes": "Apple Music", "discogs": "Discogs",
                "soulseek": "Soulseek"}


class Catalogs:
    """Tries each source in turn. A source that is down is skipped, never fatal."""

    def __init__(self, sources: list[_Source]):
        self.sources = sources
        self.by_name = {s.name: s for s in sources}

    @classmethod
    def default(cls, discogs_token: str = "", itunes_country: str = "GB") -> "Catalogs":
        return cls([Deezer(), ITunes(country=itunes_country)] + ([Discogs(discogs_token)] if discogs_token else []))

    async def find(self, artist: str, album: str) -> dict | None:
        for s in self.sources:
            try:
                hit = await s.find(artist, album)
            except Exception as e:
                log.warning("%s lookup failed for %s – %s: %s", s.name, artist, album, e)
                continue
            if hit:
                return hit
        return None

    async def search(self, q: str, limit: int = 20) -> list[dict]:
        """Deezer's and Apple Music's results together (Deezer first, the same album once), for when MusicBrainz is
        busy or doesn't know it. Sources that are down are skipped."""
        from .library import key
        out, seen = [], set()
        for s in self.sources:
            if not hasattr(s, "search"):
                continue
            try:
                found = await s.search(q, limit)
            except Exception as e:
                log.warning("%s search failed for %r: %s", s.name, q, e)
                continue
            for a in found:
                k = key(a["artist"], a["title"])
                if k and k not in seen:
                    seen.add(k)
                    out.append(a)
        return out

    async def album(self, id_: str) -> tuple[dict, Release]:
        source = self.by_name.get(id_.split(":", 1)[0])
        if not source:
            raise LookupError(f"unknown album source in {id_!r}")
        return await source.album(id_)

    async def find_release(self, artist: str, album: str) -> tuple[dict, Release] | None:
        hit = await self.find(artist, album)
        if not hit:
            return None
        try:
            return await self.album(hit["id"])
        except Exception as e:
            log.warning("couldn't read %s: %s", hit["id"], e)
            return None
