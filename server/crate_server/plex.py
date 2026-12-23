"""Plex Media Server: scan a newly filed album straight away, and find it again for a "Play in Plexamp" link.

Crate and Plex see the library at different paths (Crate: /music inside its container; Plex: the Mac's own
/Volumes/LaCie/Music), so paths are translated before Plex sees them. Everything here is best effort: if Plex is
off, busy or not set up, Crate carries on exactly as before.
"""

from __future__ import annotations

import base64
import json
import logging
import time
import urllib.parse
from collections import OrderedDict
from email import policy
from email.parser import BytesParser

import httpx

from .library import key, norm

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
        self._art: OrderedDict[str, str] = OrderedDict()  # thumb path -> data: URL (the last 50 covers)
        self._command_id = 0
        self.last_webhook_at = 0.0  # when Plex last called Crate's webhook (0: never, since Crate started)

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

    def crate_path(self, plex_path: str) -> str:
        """/Volumes/LaCie/Music/A/B (Plex) -> /music/A/B (Crate)."""
        p = str(plex_path).rstrip("/")
        if p == self.plex_dir or p.startswith(self.plex_dir + "/"):
            return self.crate_dir + p[len(self.plex_dir):]
        return p

    async def album_stats(self) -> dict[str, dict]:
        """Every album in the music library, by library key (artist|album): {"plays", "rating" (0-10, or None),
        "artist", "title", "key" (Plex's ratingKey), "added_at"}. One request (a few MB for 1,600 albums)."""
        sid = await self.section()
        if not sid:
            return {}
        out: dict[str, dict] = {}
        for m in (await self._get(f"/library/sections/{sid}/all", type=9)).get("Metadata", []):
            k = key(m.get("parentTitle"), m.get("title"))
            if not k:
                continue
            had = out.get(k)
            plays = int(m.get("viewCount") or 0) + (had["plays"] if had else 0)
            rating = m.get("userRating")
            out[k] = {"plays": plays, "rating": float(rating) if rating is not None else (had or {}).get("rating"),
                      "artist": m.get("parentTitle"), "title": m.get("title"), "key": str(m.get("ratingKey")),
                      "added_at": m.get("addedAt")}
        return out

    async def loved_tracks(self, min_rating: float = 8) -> dict[str, dict]:
        """Tracks you've rated 4 or 5 stars, counted per artist (normalised name): {"name", "tracks"}. Plex users
        often rate tracks rather than albums."""
        sid = await self.section()
        if not sid:
            return {}
        r = await self._get(f"/library/sections/{sid}/all", type=10, **{"userRating>": 0})
        out: dict[str, dict] = {}
        for m in r.get("Metadata", []):
            if float(m.get("userRating") or 0) < min_rating:
                continue
            name = m.get("originalTitle") or m.get("grandparentTitle")
            k = norm(name)
            if k:
                out.setdefault(k, {"name": name, "tracks": 0})["tracks"] += 1
        return out

    async def album_plays(self) -> dict[str, int]:
        """How many times each album has been played in Plex, by library key (artist|album)."""
        return {k: v["plays"] for k, v in (await self.album_stats()).items() if v["plays"]}

    async def add_tags(self, rating_key: str, collection: str | None = None, label: str | None = None) -> bool:
        """Adds a collection and/or a label to an album in Plex, keeping the ones it has. Returns whether anything
        changed (False if it already had them)."""
        sid = await self.section()
        if not sid:
            return False
        meta = ((await self._get(f"/library/metadata/{rating_key}")).get("Metadata") or [{}])[0]
        params: dict[str, str] = {"type": "9", "id": str(rating_key)}
        changed = False
        for field, want, plex_name in (("collection", collection, "Collection"), ("label", label, "Label")):
            if not want:
                continue
            have = [t.get("tag") for t in meta.get(plex_name) or [] if t.get("tag")]
            if want in have:
                continue
            for i, tag in enumerate(have + [want]):
                params[f"{field}[{i}].tag.tag"] = tag
            changed = True
        if changed:
            r = await self.client.put(f"{self.url}/library/sections/{sid}/all", params=params,
                                      headers={"X-Plex-Token": self.token, "Accept": "application/json"})
            r.raise_for_status()
        return changed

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

    async def _search_album(self, artist: str, album: str) -> tuple[dict | None, bool, int]:
        """(the album's Plex metadata, whether it's under this artist, how many albums have this title). With no album by this artist, the one with
        this title (if several, the one added last: likely the one Crate just filed under another artist).
        Raises on HTTP errors."""
        sid = await self.section()
        if not sid:
            return None, False, 0
        found = (await self._get(f"/library/sections/{sid}/all", type=9, title=album)).get("Metadata", [])
        want_artist, want_album = norm(artist), norm(album)
        same_title = [m for m in found if norm(m.get("title")) == want_album]
        for m in same_title:
            if norm(m.get("parentTitle")) == want_artist:
                return m, True, len(same_title)
        if not same_title:
            return None, False, 0
        return max(same_title, key=lambda m: m.get("addedAt") or 0), False, len(same_title)

    def _link(self, machine: str, m: dict) -> str:
        key = str(m["ratingKey"])
        guid = m.get("guid") or ""
        fields = {"machine": machine, "key": key, "guid": guid, "guid_id": guid.rsplit("/", 1)[-1],
                  "guid_q": urllib.parse.quote(guid, safe="")}
        try:
            return self.link_template.format(**fields)
        except (KeyError, IndexError, ValueError):
            log.warning("CRATE_PLEXAMP_LINK has an unknown placeholder; using the Plex web link")
            return WEB_LINK.format(**fields)

    async def find_album(self, artist: str, album: str) -> dict | None:
        """The album in Plex, as {"key", "guid", "url"}; None if Plex doesn't have it (yet) or isn't set up."""
        if not self.enabled or not album:
            return None
        try:
            best, by_artist, titled = await self._search_album(artist, album)
            if not best or not (by_artist or titled == 1):  # the only one with this title will do
                return None
            machine = await self.machine()
        except (httpx.HTTPError, ValueError, KeyError):
            log.warning("Plex lookup of %s – %s failed", artist, album, exc_info=True)
            return None
        return {"key": str(best["ratingKey"]), "guid": best.get("guid") or "", "url": self._link(machine, best)}

    async def album_details(self, artist: str, album: str) -> dict | None:
        """What Plex made of an album, for checking an import: {"key", "url", "artist", "title", "tracks",
        "cover"}, or None if Plex doesn't have it. Raises httpx.HTTPError if Plex can't be reached."""
        if not self.enabled or not album:
            return None
        m, _, _ = await self._search_album(artist, album)
        if not m:
            return None
        return {"key": str(m["ratingKey"]), "url": self._link(await self.machine(), m),
                "artist": m.get("parentTitle") or "", "title": m.get("title") or "",
                "tracks": int(m.get("leafCount") or 0), "cover": bool(m.get("thumb"))}

    # ------------------------------------------------------------------ webhooks (Plex Pass)
    @staticmethod
    def webhook_payload(body: bytes, content_type: str) -> dict | None:
        """Plex posts multipart/form-data with the event as JSON in the "payload" part (and sometimes a "thumb"
        image). Returns the event, or None if it isn't one."""
        try:
            if content_type.startswith("application/json"):
                return json.loads(body)
            if not content_type.startswith("multipart/"):
                return None
            msg = BytesParser(policy=policy.HTTP).parsebytes(
                b"Content-Type: " + content_type.encode("latin-1") + b"\r\n\r\n" + body)
            for part in msg.iter_parts():
                if part.get_param("name", header="content-disposition") == "payload":
                    return json.loads(part.get_payload(decode=True))
        except (ValueError, UnicodeError):
            return None
        return None

    PLEX_TV = "https://plex.tv/api/v2/user/webhooks"

    async def _webhooks(self) -> list[str]:
        r = await self.client.get(self.PLEX_TV, headers=self._tv_headers())
        r.raise_for_status()
        return [w["url"] for w in r.json() if w.get("url")]

    def _tv_headers(self) -> dict:
        return {"X-Plex-Token": self.token, "Accept": "application/json", "X-Plex-Client-Identifier": "crate-server",
                "X-Plex-Product": "Crate"}

    async def webhook_registered(self, url: str) -> bool:
        return url in await self._webhooks()

    async def add_webhook(self, url: str) -> str:
        """Adds Crate's webhook to the Plex account, keeping every webhook already there (Plex's API replaces the
        whole list, so Crate sends the old list plus its own, then reads it back). Returns "added" or "already";
        raises RuntimeError (after putting the old list back) if Plex didn't keep the others."""
        before = await self._webhooks()
        if url in before:
            return "already"
        await self._set_webhooks(before + [url])
        after = await self._webhooks()
        if url in after and all(u in after for u in before):
            return "added"
        await self._set_webhooks(before)
        raise RuntimeError("Plex didn't save the webhooks as expected, so Crate put the old list back")

    async def _set_webhooks(self, urls: list[str]) -> None:
        r = await self.client.post(self.PLEX_TV, headers=self._tv_headers(), data={"urls[]": urls})
        r.raise_for_status()

    # ------------------------------------------------------------------ now playing (the phone's widget)
    COMMANDS = {"previous": "skipPrevious", "next": "skipNext", "play": "play", "pause": "pause"}

    async def now_playing(self, art_size: int = 240) -> list[dict]:
        """Music playing (or paused) on any player, playing ones first, each with its cover inline (the phone
        never needs the Plex token)."""
        if not self.enabled:
            return []
        items = (await self._get("/status/sessions")).get("Metadata", [])
        out = []
        for m in items:
            p = m.get("Player") or {}
            if m.get("type") != "track" or not p.get("machineIdentifier"):
                continue
            thumb = m.get("parentThumb") or m.get("thumb")
            media = (m.get("Media") or [{}])[0]
            part = (media.get("Part") or [{}])[0]
            out.append({
                "file": self.crate_path(part["file"]) if part.get("file") else None,
                "codec": media.get("audioCodec"),
                "id": str(m.get("sessionKey") or p["machineIdentifier"]),
                "title": m.get("title") or "",
                "artist": m.get("originalTitle") or m.get("grandparentTitle") or "",
                "album": m.get("parentTitle") or "",
                "duration_ms": int(m.get("duration") or 0),
                "offset_ms": int(m.get("viewOffset") or 0),
                "state": p.get("state") or "playing",
                "player": p.get("title") or p.get("product") or "Player",
                "player_id": p["machineIdentifier"],
                "art": await self.art(thumb, art_size) if thumb else None,
            })
        out.sort(key=lambda s: s["state"] not in ("playing", "buffering"))
        return out

    async def art(self, thumb: str, size: int = 240) -> str | None:
        """A cover, resized by Plex, as a data: URL. Cached, since a track's cover doesn't change."""
        key = f"{thumb}@{size}"
        if key in self._art:
            self._art.move_to_end(key)
            return self._art[key]
        try:
            r = await self.client.get(f"{self.url}/photo/:/transcode", headers={"X-Plex-Token": self.token},
                                      params={"width": size, "height": size, "minSize": 1, "url": thumb})
            r.raise_for_status()
        except httpx.HTTPError:
            return None
        kind = r.headers.get("content-type", "image/jpeg").split(";")[0]
        self._art[key] = f"data:{kind};base64,{base64.b64encode(r.content).decode()}"
        while len(self._art) > 50:
            self._art.popitem(last=False)
        return self._art[key]

    async def command(self, player_id: str, command: str) -> str:
        """previous / next / play / pause, sent through Plex to the player, or straight to the player (port 32500)
        if Plex can't pass it on. Returns the route that worked; raises LookupError if neither did."""
        action = self.COMMANDS[command]
        self._command_id += 1
        params = {"type": "music", "commandID": self._command_id}
        headers = {"X-Plex-Token": self.token, "X-Plex-Target-Client-Identifier": player_id,
                   "X-Plex-Client-Identifier": "crate-server"}
        try:
            r = await self.client.get(f"{self.url}/player/playback/{action}", params=params, headers=headers)
            if r.status_code < 300:
                return "plex"
        except httpx.HTTPError:
            pass
        address = None
        try:
            for m in (await self._get("/status/sessions")).get("Metadata", []):
                if (m.get("Player") or {}).get("machineIdentifier") == player_id:
                    address = m["Player"].get("address")
        except httpx.HTTPError:
            pass
        if address:
            host = f"[{address}]" if ":" in address else address
            try:
                self._command_id += 1
                r = await self.client.get(f"http://{host}:32500/player/playback/{action}",
                                          params={**params, "commandID": self._command_id}, headers=headers)
                if r.status_code < 300:
                    return "direct"
            except httpx.HTTPError:
                pass
        raise LookupError("The player didn't accept the command (some players, like Plexamp on a phone, "
                          "can't be controlled remotely)")
