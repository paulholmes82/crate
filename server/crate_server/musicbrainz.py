"""MusicBrainz lookups: find the release group, then every release's tracklist."""

from __future__ import annotations

import asyncio
import re
import time

import httpx

from .matching import Release, Track, norm, title_sim

_LUCENE_SPECIAL = re.compile(r'([+\-&|!(){}\[\]^"~*?:\\/])')


def _lucene_escape(text: str) -> str:
    return _LUCENE_SPECIAL.sub(r"\\\1", text)

NON_AUDIO_MEDIA = {"DVD", "DVD-Video", "Blu-ray", "VHS", "Data CD"}


class MusicBrainz:
    def __init__(self, base_url: str, contact: str, client: httpx.AsyncClient | None = None):
        self.base = base_url.rstrip("/")
        self.http = client or httpx.AsyncClient(timeout=30, headers={
            "User-Agent": f"crate-server/0.1 ( {contact} )", "Accept": "application/json"})
        self._lock = asyncio.Lock()
        self._last = 0.0
        self._waiting = 0          # requests for the app (searches, album pages) waiting their turn
        self._last_app = -1e9      # when the app last asked for something

    BACKGROUND_GAP_S = 5.0       # background work waits this long after the app's last request
    BACKGROUND_INTERVAL_S = 3.0  # and leaves this long between its own requests

    async def _get(self, path: str, params: dict, *, background: bool = False) -> dict:
        """One request at a time, about one a second (MusicBrainz's limit). Background work (the weekly artist
        check) always lets the app's requests go first, retries included, runs at a third of the rate so the app has
        room, and gives up sooner when MusicBrainz is busy."""
        if not background:
            self._waiting += 1  # held until this request is done, retries and all
        try:
            return await self._attempts(path, params, background)
        finally:
            if not background:
                self._waiting -= 1
                self._last_app = time.monotonic()

    async def _attempts(self, path: str, params: dict, background: bool) -> dict:
        tries = 2 if background else 5
        gap = self.BACKGROUND_INTERVAL_S if background else 1.1
        r = None
        for attempt in range(tries):
            while True:
                if background:
                    while self._waiting or time.monotonic() - self._last_app < self.BACKGROUND_GAP_S:
                        await asyncio.sleep(0.5)
                await self._lock.acquire()
                if background and self._waiting:  # the app arrived while this waited: it goes first
                    self._lock.release()
                    await asyncio.sleep(0)
                    continue
                break
            try:
                wait = gap - (time.monotonic() - self._last)
                if wait > 0:
                    await asyncio.sleep(wait)
                r = await self.http.get(self.base + path, params={**params, "fmt": "json"})
                self._last = time.monotonic()
            finally:
                self._lock.release()
            if r.status_code in (429, 502, 503):  # busy or rate limited: back off, without holding the queue
                if attempt < tries - 1:
                    await asyncio.sleep(min(2 ** (attempt + 1), 10) * (3 if background else 1))
                continue
            r.raise_for_status()
            return r.json()
        r.raise_for_status()
        return {}

    async def find_release_group(self, artist: str, album: str) -> dict | None:
        q = f'releasegroup:"{album}" AND artist:"{artist}"'
        data = await self._get("/release-group", {"query": q, "limit": 10})
        best, best_score = None, 0.0
        for rg in data.get("release-groups", []):
            credit = "".join(c.get("name", "") + c.get("joinphrase", "") for c in rg.get("artist-credit", []))
            s = 0.6 * title_sim(album, rg["title"]) + 0.4 * title_sim(artist, credit)
            s += min(int(rg.get("score", 0)), 100) / 1000  # small tie-breaker from MB's own score
            if s > best_score:
                best, best_score = {"id": rg["id"], "title": rg["title"], "artist": credit,
                                    "type": rg.get("primary-type"),
                                    "date": rg.get("first-release-date") or ""}, s
        return best if best_score >= 0.75 else None

    async def search(self, text: str, limit: int = 25, *, field: str = "any", types: list[str] | None = None,
                     year_from: int | None = None, year_to: int | None = None,
                     studio_only: bool = False) -> list[dict]:
        """Album search for the app.

        field: "any" lists the artist's own releases (newest first) before anything else
        that matches; "artist" lists only releases by that artist; "album" matches titles only.
        types: primary types to keep, e.g. ["album", "ep"]. A 4-digit year in the text
        ("hammock 2026") works like year_from = year_to = 2026. studio_only drops
        compilations, live albums, remixes, soundtracks and the like.
        """
        words = text.split()
        years = [w for w in words if re.fullmatch(r"(19|20)\d\d", w)]
        rest = text
        if years and year_from is None and year_to is None:  # "hammock 2026"
            year_from = year_to = int(years[0])
            rest = " ".join(w for w in words if w not in years) or text
        filters = ""
        if year_from or year_to:
            lo = f"{year_from}" if year_from else "*"
            hi = f"{year_to}-12-31" if year_to else "*"
            filters += f" AND firstreleasedate:[{lo} TO {hi}]"
        kinds = [t.lower() for t in (types or []) if t.lower() in ("album", "ep", "single", "broadcast", "other")]
        if kinds:
            filters += " AND primarytype:(" + " OR ".join(kinds) + ")"
        esc = _lucene_escape(rest)

        exact: list[dict] = []
        if field in ("any", "artist"):
            by_artist = await self._get("/release-group", {"query": f'artist:"{esc}"{filters}', "limit": 100})
            exact = [rg for rg in by_artist.get("release-groups", [])
                     if any(norm(c.get("name", "")) == norm(rest)
                            or norm(c.get("artist", {}).get("name", "")) == norm(rest)
                            for c in rg.get("artist-credit", []))]
            exact.sort(key=lambda rg: rg.get("first-release-date") or "", reverse=True)
        general: dict = {}
        if field == "any":
            general = await self._get("/release-group", {"query": f"({esc}){filters}", "limit": limit})
        elif field == "album":
            general = await self._get("/release-group", {"query": f'releasegroup:"{esc}"{filters}', "limit": limit})

        seen, out = set(), []
        for rg in exact + general.get("release-groups", []):
            if rg["id"] in seen or (studio_only and rg.get("secondary-types")):
                continue
            seen.add(rg["id"])
            credit = "".join(c.get("name", "") + c.get("joinphrase", "") for c in rg.get("artist-credit", []))
            out.append({
                "id": rg["id"],
                "title": rg["title"],
                "artist": credit,
                "year": (rg.get("first-release-date") or "")[:4] or None,
                "date": rg.get("first-release-date") or None,
                "type": " + ".join(filter(None, [rg.get("primary-type")] + rg.get("secondary-types", []))) or None,
                "cover_url": f"https://coverartarchive.org/release-group/{rg['id']}/front-250",
            })
        return out[:60]

    async def release_group(self, rg_id: str) -> dict:
        rg = await self._get(f"/release-group/{rg_id}", {"inc": "artist-credits"})
        credit = "".join(c.get("name", "") + c.get("joinphrase", "") for c in rg.get("artist-credit", []))
        return {"id": rg["id"], "title": rg["title"], "artist": credit, "type": rg.get("primary-type"),
                "date": rg.get("first-release-date") or ""}

    async def releases(self, rg_id: str, artist: str) -> list[Release]:
        data = await self._get("/release", {"release-group": rg_id, "inc": "recordings+media", "limit": 100})
        out = []
        rels = data.get("releases", [])
        # Official releases first, then the earliest
        rels.sort(key=lambda r: (r.get("status") != "Official", r.get("date") or "9999"))
        for r in rels:
            tracks, pos = [], 0
            for m in r.get("media", []):
                if m.get("format") in NON_AUDIO_MEDIA:
                    continue
                for t in m.get("tracks", []):
                    pos += 1
                    rec = t.get("recording") or {}
                    try:
                        num = int(t.get("number") or t.get("position"))
                    except (TypeError, ValueError):
                        num = int(t.get("position") or pos)
                    tracks.append(Track(pos=pos, disc=int(m.get("position") or 1), number=num,
                                        title=t.get("title") or rec.get("title", ""),
                                        length_ms=t.get("length") or rec.get("length"),
                                        recording_id=rec.get("id")))
            if tracks:
                out.append(Release(id=r["id"], title=r["title"], artist=artist,
                                   date=r.get("date", ""), country=r.get("country", "") or "", tracks=tracks))
        return out

    async def artist_of_release_group(self, rg_id: str, background: bool = True) -> dict | None:
        """The (single) credited artist of a release group: {"id", "name"}, or None for collaborations."""
        rg = await self._get(f"/release-group/{rg_id}", {"inc": "artist-credits"}, background=background)
        credits = rg.get("artist-credit", [])
        if len(credits) != 1:
            return None
        a = credits[0].get("artist") or {}
        return {"id": a["id"], "name": a.get("name", "")} if a.get("id") else None

    async def find_artist(self, name: str) -> dict | None:
        """An artist by exact name. None when no one, or several artists, have that name (can't tell which)."""
        data = await self._get("/artist", {"query": f'artist:"{_lucene_escape(name)}"', "limit": 10},
                               background=True)
        exact = [a for a in data.get("artists", []) if norm(a.get("name", "")) == norm(name)
                 or any(norm(x.get("name", "")) == norm(name) for x in a.get("aliases", []) or [])]
        strong = [a for a in exact if int(a.get("score", 0)) >= 90]
        if len(strong) == 1:
            return {"id": strong[0]["id"], "name": strong[0].get("name", name)}
        return None

    async def new_release_groups(self, artist_id: str, date_from: str, date_to: str) -> list[dict]:
        """An artist's release groups first released between two dates (YYYY-MM-DD), studio releases only."""
        q = f"arid:{artist_id} AND firstreleasedate:[{date_from} TO {date_to}]"
        data = await self._get("/release-group", {"query": q, "limit": 50}, background=True)
        out = []
        for rg in data.get("release-groups", []):
            if rg.get("secondary-types"):
                continue  # live, compilation, remix, soundtrack...
            credit = "".join(c.get("name", "") + c.get("joinphrase", "") for c in rg.get("artist-credit", []))
            out.append({"id": rg["id"], "title": rg["title"], "artist": credit, "type": rg.get("primary-type"),
                        "date": rg.get("first-release-date") or None})
        return out

    async def search_artists(self, name: str) -> list[dict]:
        """Artists matching a name, for the app (asked straight away, not in the background)."""
        data = await self._get("/artist", {"query": f'artist:"{_lucene_escape(name)}"', "limit": 10})
        return [{"id": a["id"], "name": a.get("name", ""), "disambiguation": a.get("disambiguation") or None,
                 "country": a.get("country") or None, "score": int(a.get("score", 0)),
                 "aliases": [x.get("name", "") for x in a.get("aliases", []) or []]}
                for a in data.get("artists", [])]

    async def artist(self, artist_id: str, background: bool = False) -> dict:
        a = await self._get(f"/artist/{artist_id}", {}, background=background)
        return {"id": a["id"], "name": a.get("name", ""), "disambiguation": a.get("disambiguation") or None,
                "country": a.get("country") or None, "type": a.get("type") or None}

    async def artist_release_groups(self, artist_id: str, types: str = "album|ep",
                                    background: bool = False) -> list[dict]:
        """Every release group of an artist's, of these types (MusicBrainz's browse, 100 at a time, up to 400).
        Bootleg-only release groups are left out, as on MusicBrainz's own artist pages."""
        out: list[dict] = []
        while len(out) < 400:
            data = await self._get("/release-group", {"artist": artist_id, "type": types, "limit": 100,
                                                      "offset": len(out), "inc": "artist-credits",
                                                      "release-group-status": "website-default"},
                                   background=background)
            page = data.get("release-groups", [])
            out.extend(page)
            if len(page) < 100 or len(out) >= int(data.get("release-group-count", 0)):
                break
        return out

    async def release_track_counts(self, rg_id: str) -> list[tuple[str, int]]:
        """(status, audio track count) for each release in a release group, for spotting incomplete albums.
        Background work: the app's requests go first."""
        data = await self._get("/release", {"release-group": rg_id, "inc": "media", "limit": 100}, background=True)
        out = []
        for r in data.get("releases", []):
            n = sum(int(m.get("track-count") or 0) for m in r.get("media", [])
                    if m.get("format") not in NON_AUDIO_MEDIA)
            if n:
                out.append((r.get("status") or "", n))
        return out

    async def close(self) -> None:
        await self.http.aclose()



def _format_summary(media: list[dict]) -> str:
    """[CD, CD] -> "2×CD"; [CD, DVD] -> "CD + DVD"."""
    counts: dict[str, int] = {}
    for m in media:
        f = m.get("format") or "Unknown"
        counts[f] = counts.get(f, 0) + 1
    return " + ".join(f"{n}×{f}" if n > 1 else f for f, n in counts.items())


async def album_details(mb: MusicBrainz, rg_id: str) -> dict:
    """A release group for the app's album page: the main edition's tracklist, plus the other editions."""
    rg = await mb._get(f"/release-group/{rg_id}", {"inc": "artist-credits"})
    credit = "".join(c.get("name", "") + c.get("joinphrase", "") for c in rg.get("artist-credit", []))
    data = await mb._get("/release", {"release-group": rg_id, "inc": "recordings+media+labels", "limit": 100})
    rels = data.get("releases", [])
    rels.sort(key=lambda r: (r.get("status") != "Official", r.get("date") or "9999"))

    def audio(r):
        return [m for m in r.get("media", []) if m.get("format") not in NON_AUDIO_MEDIA]

    def label(r):
        return next((li["label"]["name"] for li in r.get("label-info", []) if li.get("label")), None)

    main = next((r for r in rels if audio(r) and any(m.get("tracks") for m in audio(r))), None)
    tracks = []
    if main:
        media = audio(main)
        for m in media:
            for t in m.get("tracks", []):
                rec = t.get("recording") or {}
                tracks.append({"disc": int(m.get("position") or 1), "number": len(tracks) + 1,
                               "title": t.get("title") or rec.get("title", ""),
                               "length_ms": t.get("length") or rec.get("length")})
        # numbers within each disc
        per_disc: dict[int, int] = {}
        for t in tracks:
            per_disc[t["disc"]] = per_disc.get(t["disc"], 0) + 1
            t["number"] = per_disc[t["disc"]]
    editions, seen = [], set()
    for r in rels:
        fmt = _format_summary(r.get("media", []))
        n = sum(len(m.get("tracks", [])) for m in audio(r))
        key = (r.get("title"), fmt, n, (r.get("date") or "")[:4], label(r))
        if key in seen:
            continue
        seen.add(key)
        editions.append({"id": r["id"], "title": r.get("title"), "date": r.get("date") or None,
                         "country": r.get("country") or None, "format": fmt or None, "label": label(r),
                         "tracks": n, "status": r.get("status"),
                         "disambiguation": r.get("disambiguation") or None})
    kinds = " + ".join(filter(None, [rg.get("primary-type")] + rg.get("secondary-types", []))) or None
    return {"id": rg["id"], "source": "musicbrainz", "title": rg["title"], "artist": credit, "type": kinds,
            "date": rg.get("first-release-date") or None, "label": label(main) if main else None,
            "cover_url": f"https://coverartarchive.org/release-group/{rg['id']}/front-500",
            "link": f"https://musicbrainz.org/release-group/{rg['id']}", "tracks": tracks, "editions": editions[:20]}
