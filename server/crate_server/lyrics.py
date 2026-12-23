"""Synced lyrics on import: a .lrc file next to each track, which Plexamp shows as scrolling lyrics.

The same lookup as the Mac's nightly fetch-lyrics.py (which then skips these files): LRCLIB's exact match on artist,
title, album and duration first; failing that, its search on artist and title, taking the closest duration within
10 seconds (so a live version or a cover with the same title isn't used). Only synced lyrics are saved. Nothing is
ever overwritten.
"""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path

import httpx

log = logging.getLogger(__name__)

GET = "https://lrclib.net/api/get"
SEARCH = "https://lrclib.net/api/search"
TOLERANCE_S = 10
UA = "crate-server/0.11 ( https://github.com/paulholmes82/crate )"


def lrc_path(audio: Path) -> Path:
    return audio.with_suffix(".lrc")


def _duration_s(path: Path, length_ms: int | None) -> int | None:
    if length_ms:
        return round(length_ms / 1000)
    try:
        from mutagen import File
        f = File(str(path))
        return round(f.info.length) if f and f.info else None
    except Exception:
        return None


class Lyrics:
    def __init__(self, http: httpx.AsyncClient | None = None, pause_s: float = 0.5, retries: int = 3):
        self.http = http or httpx.AsyncClient(timeout=20, headers={"User-Agent": UA})
        self.pause_s, self.retries = pause_s, retries

    async def _get(self, url: str, params: dict) -> httpx.Response:
        backoff = 2.0
        for attempt in range(self.retries + 1):
            r = await self.http.get(url, params=params)
            if r.status_code in (429, 503) and attempt < self.retries:  # LRCLIB is busy: wait and try again
                await asyncio.sleep(backoff)
                backoff *= 2
                continue
            return r
        return r

    async def find(self, artist: str, title: str, album: str, duration: int | None) -> str | None:
        if duration:
            r = await self._get(GET, {"artist_name": artist, "track_name": title, "album_name": album,
                                      "duration": duration})
            if r.status_code == 200 and (r.json() or {}).get("syncedLyrics"):
                return r.json()["syncedLyrics"]
            if r.status_code not in (200, 404):
                r.raise_for_status()
        r = await self._get(SEARCH, {"artist_name": artist, "track_name": title})
        if r.status_code == 404:
            return None
        r.raise_for_status()
        found = [x for x in r.json() or [] if isinstance(x, dict) and x.get("syncedLyrics")]
        if duration:
            found = [x for x in found if abs((x.get("duration") or 0) - duration) <= TOLERANCE_S]
            found.sort(key=lambda x: abs((x.get("duration") or 0) - duration))
        else:
            return None  # without a duration, a same-titled live version or cover could slip in
        return found[0]["syncedLyrics"] if found else None

    async def for_album(self, artist: str, album: str, tracks: list[tuple[Path, str, int | None]]) -> tuple[int, int]:
        """tracks: (filed audio file, title, length in ms or None). Writes the .lrc files it can find.
        Returns (saved, looked up)."""
        saved = tried = 0
        for path, title, length_ms in tracks:
            lrc = lrc_path(path)
            if lrc.exists():
                continue
            tried += 1
            try:
                text = await self.find(artist, title, album, await asyncio.to_thread(_duration_s, path, length_ms))
            except (httpx.HTTPError, ValueError) as e:
                log.warning("lyrics for %s – %s: %s", artist, title, e)
                text = None
            if text:
                await asyncio.to_thread(lrc.write_text, text, "utf-8")
                saved += 1
            if self.pause_s:
                await asyncio.sleep(self.pause_s)
        return saved, tried
