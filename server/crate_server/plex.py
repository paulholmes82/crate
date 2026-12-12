"""Plex Media Server: scan a newly filed album straight away, and find it again for a "Play in Plexamp" link.

Crate and Plex see the library at different paths (Crate: /music inside its container; Plex: the Mac's own
/Volumes/LaCie/Music), so paths are translated before Plex sees them. Everything here is best effort: if Plex is
off, busy or not set up, Crate carries on exactly as before.
"""

from __future__ import annotations

import logging
import time
import urllib.parse

import httpx

from .library import norm

log = logging.getLogger(__name__)

WEB_LINK = "https://app.plex.tv/desktop/#!/server/{machine}/details?key=%2Flibrary%2Fmetadata%2F{key}"


class Plex:
    def __init__(self, url: str, token: str, crate_dir: str = "/music", plex_dir: str = "/Volumes/LaCie/Music",
                 link_template: str = "", client: httpx.AsyncClient | None = None, clock=time.time):
        self.url, self.token = url.rstrip("/"), token
        self.crate_dir, self.plex_dir = crate_dir.rstrip("/"), plex_dir.rstrip("/")
        self.link_template = link_template or WEB_LINK
        self.client = client or httpx.AsyncClient(timeout=15)
        self.clock = clock
        self._machine: str | None = None
        self._section: tuple[float, str | None] = (0.0, None)  # (when looked up, section id)

    @property
    def enabled(self) -> bool:
        return bool(self.url and self.token)

    async def _get(self, endpoint: str, **params) -> dict:
        r = await self.client.get(f"{self.url}{endpoint}", params=params,
                                  headers={"X-Plex-Token": self.token, "Accept": "application/json"})
        r.raise_for_status()
        return r.json().get("MediaContainer", {}) if r.content else {}

    def plex_path(self, crate_path: str) -> str:
        """/music/A/B (Crate) -> /Volumes/LaCie/Music/A/B (Plex)."""
        p = str(crate_path).rstrip("/")
        if p == self.crate_dir or p.startswith(self.crate_dir + "/"):
            return self.plex_dir + p[len(self.crate_dir):]
        return p

    async def machine(self) -> str:
        if not self._machine:
            self._machine = (await self._get("/identity")).get("machineIdentifier")
        return self._machine

    async def section(self) -> str | None:
        """The music library whose folder holds Crate's library (looked up at most hourly)."""
        when, sid = self._section
        if sid and self.clock() - when < 3600:
            return sid
        sid = None
        for d in (await self._get("/library/sections")).get("Directory", []):
            if d.get("type") != "artist":
                continue
            for loc in d.get("Location", []):
                path = (loc.get("path") or "").rstrip("/")
                if path and (self.plex_dir == path or self.plex_dir.startswith(path + "/")
                             or path.startswith(self.plex_dir + "/")):
                    sid = str(d["key"])
        if not sid:
            log.warning("no Plex music library covers %s", self.plex_dir)
        self._section = (self.clock(), sid)
        return sid

    async def scan(self, crate_folder: str) -> bool:
        """Ask Plex to scan just this album's folder, so it's in Plexamp in seconds."""
        if not self.enabled:
            return False
        try:
            sid = await self.section()
            if not sid:
                return False
            await self._get(f"/library/sections/{sid}/refresh", path=self.plex_path(crate_folder))
            return True
        except (httpx.HTTPError, ValueError, KeyError):
            log.warning("Plex scan of %s failed", crate_folder, exc_info=True)
            return False

    async def find_album(self, artist: str, album: str) -> dict | None:
        """The album in Plex, as {"key", "guid", "url"}; None if Plex doesn't have it (yet) or isn't set up."""
        if not self.enabled or not album:
            return None
        try:
            sid = await self.section()
            if not sid:
                return None
            found = (await self._get(f"/library/sections/{sid}/all", type=9, title=album)).get("Metadata", [])
            want_artist, want_album = norm(artist), norm(album)
            best = None
            for m in found:
                if norm(m.get("title")) != want_album:
                    continue
                if norm(m.get("parentTitle")) == want_artist:
                    best = m
                    break
                best = best or (m if len(found) == 1 else None)
            if not best:
                return None
            machine = await self.machine()
        except (httpx.HTTPError, ValueError, KeyError):
            log.warning("Plex lookup of %s – %s failed", artist, album, exc_info=True)
            return None
        key = str(best["ratingKey"])
        guid = best.get("guid") or ""
        fields = {"machine": machine, "key": key, "guid": guid, "guid_id": guid.rsplit("/", 1)[-1],
                  "guid_q": urllib.parse.quote(guid, safe="")}
        try:
            url = self.link_template.format(**fields)
        except (KeyError, IndexError, ValueError):
            log.warning("CRATE_PLEXAMP_LINK has an unknown placeholder; using the Plex web link")
            url = WEB_LINK.format(**fields)
        return {"key": key, "guid": guid, "url": url}
