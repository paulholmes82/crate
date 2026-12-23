"""Share to Crate: work out which album a shared link is about.

Links from Apple Music and Deezer carry the album's (or track's) ID, which their public APIs look up. Spotify,
Tidal and Bandcamp pages say what they are in their title tags (Bandcamp also in structured data), and YouTube has
oEmbed. A shared track counts as its album. Short links are followed, but only ever to these music sites, so a
shared link can't make the server fetch anything else.
"""

from __future__ import annotations

import html
import json
import logging
import re
import urllib.parse

import httpx

from .catalog import _SUFFIX

log = logging.getLogger(__name__)

URL = re.compile(r"https?://[^\s<>\"']+")
HOSTS = ("spotify.com", "spotify.link", "spotify.app.link", "apple.com", "deezer.com", "deezer.page.link",
         "bandcamp.com", "youtube.com", "youtu.be", "tidal.com")
BROWSER_UA = ("Mozilla/5.0 (Linux; Android 15; Pixel 9 Pro) AppleWebKit/537.36 (KHTML, like Gecko) "
              "Chrome/131.0 Mobile Safari/537.36")
MAX_PAGE = 3_000_000


def allowed(url: str) -> bool:
    u = urllib.parse.urlsplit(url)
    host = (u.hostname or "").lower()
    return u.scheme in ("http", "https") and any(host == h or host.endswith("." + h) for h in HOSTS)


def first_url(text: str) -> str | None:
    m = URL.search(text or "")
    return m.group(0).rstrip(").,;!?") if m else None


def _meta(page: str, prop: str) -> str | None:
    for pat in (rf'<meta[^>]+(?:property|name)="{re.escape(prop)}"[^>]+content="([^"]*)"',
                rf'<meta[^>]+content="([^"]*)"[^>]+(?:property|name)="{re.escape(prop)}"'):
        m = re.search(pat, page, re.I)
        if m:
            return html.unescape(m.group(1)).strip()
    return None


def _ld(page: str) -> list[dict]:
    out = []
    for m in re.finditer(r'<script[^>]+type="application/ld\+json"[^>]*>(.*?)</script>', page, re.S | re.I):
        try:
            d = json.loads(m.group(1))
        except ValueError:
            continue
        out.extend(d if isinstance(d, list) else [d])
    return out


def _clean(album: str | None) -> str | None:
    return _SUFFIX.sub("", album).strip() if album else album


def from_spotify(page: str, url: str) -> dict | None:
    # og:title: "Listen to Discovery - Album by Daft Punk | Spotify" (as served to a phone's browser), or just the
    # name; og:description: "Daft Punk · Album · 2001 · 14 songs" (album) or "Hammock · Universalis · Song · 2017"
    title, desc = _meta(page, "og:title"), _meta(page, "og:description") or ""
    parts = [p.strip() for p in desc.split("·")]
    if not title or len(parts) < 2:
        return None
    title = re.sub(r"^Listen to\s+", "", title)
    m = re.match(r"(.+?) - (?:Album|Single|EP|Compilation|Song) by .+? \| Spotify$", title)
    title = m.group(1) if m else re.sub(r"\s*\|\s*Spotify$", "", title)
    if "/track/" in url and len(parts) >= 3:
        return {"artist": parts[0], "album": parts[1], "track": title}
    return {"artist": parts[0], "album": title}


def from_bandcamp(page: str, url: str) -> dict | None:
    for d in _ld(page):
        kind = d.get("@type")
        by = (d.get("byArtist") or {}).get("name")
        if kind == "MusicAlbum" and d.get("name"):
            return {"artist": by or "", "album": d["name"]}
        if kind == "MusicRecording" and d.get("inAlbum"):
            alb = d["inAlbum"]
            return {"artist": by or (alb.get("byArtist") or {}).get("name", ""), "album": alb.get("name"),
                    "track": d.get("name")}
    t = _meta(page, "og:title") or ""
    m = re.match(r"(.+), by (.+)$", t)  # "Universalis, by Hammock"
    return {"artist": m.group(2), "album": m.group(1)} if m else None


def from_text_or_link(text: str, url: str) -> dict | None:
    """When the page can't be read (Bandcamp shows scripts a bot check): the words shared with the link ("Universalis
    by Hammock"), else the link itself (hammock.bandcamp.com/album/universalis)."""
    words = URL.sub(" ", text or "")
    words = re.sub(r"^\s*(check out|listen to|i'm listening to|now playing:?)\s+", "", words.strip(), flags=re.I)
    m = re.match(r"[\"“]?(.+?)[\"”]?,? by (.+?)(?: on (?:Bandcamp|Spotify|Apple Music|TIDAL|Deezer))?[\s.!]*$",
                 words.strip(), re.I)
    if m:
        return {"artist": m.group(2).strip(), "album": m.group(1).strip()}
    u = urllib.parse.urlsplit(url)
    sub = (u.hostname or "").split(".")[0]
    slug = re.match(r"/(album|track)/([^/?#]+)", u.path)
    if (u.hostname or "").endswith("bandcamp.com") and slug and sub not in ("www", "bandcamp"):
        name = lambda x: urllib.parse.unquote(x).replace("-", " ").strip()
        found = {"artist": name(sub), "album": name(slug.group(2))}
        if slug.group(1) == "track":
            found = {"artist": found["artist"], "album": None, "track": found["album"]}
        return found
    return None


def from_tidal(page: str, url: str) -> dict | None:
    t = _meta(page, "og:title") or ""
    m = re.match(r"(.+?) by (.+?)(?: on TIDAL)?$", t)
    return {"artist": m.group(2), "album": m.group(1)} if m and "/album/" in url else None


def from_youtube(o: dict) -> dict | None:
    """oEmbed. An album playlist is "Album - Universalis" by "Hammock - Topic"; a Topic video is a track."""
    title, author = (o.get("title") or "").strip(), (o.get("author_name") or "").strip()
    topic = author.endswith(" - Topic")
    artist = author[: -len(" - Topic")] if topic else None
    m = re.match(r"Album\s*[-–]\s*(.+)$", title)
    if m:
        return {"artist": artist or "", "album": m.group(1)}
    if topic:
        return {"artist": artist, "album": None, "track": title}
    m = re.match(r"(.+?)\s*[-–]\s*(.+?)(?:\s*[\(\[](?:full album|official.*?)[\)\]])?$", title, re.I)
    return {"artist": m.group(1), "album": m.group(2) if re.search(r"full album", title, re.I) else None,
            "track": None if re.search(r"full album", title, re.I) else m.group(2)} if m else None


class Share:
    def __init__(self, http: httpx.AsyncClient | None = None, itunes_country: str = "GB"):
        self.http = http or httpx.AsyncClient(timeout=12, follow_redirects=False)
        self.country = itunes_country

    async def _fetch(self, url: str, accept: str = "text/html") -> httpx.Response:
        """GET, following redirects only to the music sites."""
        for _ in range(6):
            if not allowed(url):
                raise ValueError(f"not a music link: {urllib.parse.urlsplit(url).hostname}")
            r = await self.http.get(url, headers={"User-Agent": BROWSER_UA, "Accept": accept,
                                                  "Accept-Language": "en-GB,en;q=0.8"})
            if r.is_redirect and r.headers.get("location"):
                url = urllib.parse.urljoin(url, r.headers["location"])
                continue
            r.raise_for_status()
            if len(r.content) > MAX_PAGE:
                raise ValueError("page too big")
            return r
        raise ValueError("too many redirects")

    async def resolve(self, text: str) -> dict | None:
        """{"artist", "album", "track"?, "source", "url"} for the first link in the text, or None."""
        url = first_url(text)
        if not url or not allowed(url):
            return None
        try:
            found = await self._resolve(url)
        except (httpx.HTTPError, ValueError, KeyError, IndexError) as e:
            log.info("couldn't read shared link %s: %s", url, e)
            found = None
        if not found and not (urllib.parse.urlsplit(url).hostname or "").endswith(("apple.com", "deezer.com")):
            guess = from_text_or_link(text, url)  # the APIs' answers are exact; pages can be unreadable
            found = self._tag(guess, "link", url) if guess else None
        if not found or not (found.get("artist") and (found.get("album") or found.get("track"))):
            return None
        found["album"] = _clean(found.get("album"))
        return found

    async def _resolve(self, url: str) -> dict | None:
        host = (urllib.parse.urlsplit(url).hostname or "").lower()
        if host.endswith(("spotify.link", "spotify.app.link", "deezer.page.link")) or host == "link.deezer.com":
            url = await self._final(url)
            host = (urllib.parse.urlsplit(url).hostname or "").lower()
        if host.endswith("apple.com"):
            return await self._apple(url)
        if host.endswith("deezer.com"):
            return await self._deezer(url)
        if host.endswith("youtube.com") or host == "youtu.be":
            r = await self._fetch("https://www.youtube.com/oembed?" + urllib.parse.urlencode(
                {"url": url.replace("music.youtube.com", "www.youtube.com"), "format": "json"}), "application/json")
            return self._tag(from_youtube(r.json()), "youtube", url)
        page = (await self._fetch(url)).text
        if host.endswith("spotify.com"):
            return self._tag(from_spotify(page, url), "spotify", url)
        if host.endswith("bandcamp.com"):
            return self._tag(from_bandcamp(page, url), "bandcamp", url)
        if host.endswith("tidal.com"):
            return self._tag(from_tidal(page, url), "tidal", url)
        return None

    async def _final(self, url: str) -> str:
        for _ in range(6):
            if not allowed(url):
                raise ValueError("short link leads off the music sites")
            r = await self.http.get(url, headers={"User-Agent": BROWSER_UA})
            if not (r.is_redirect and r.headers.get("location")):
                return url
            url = urllib.parse.urljoin(url, r.headers["location"])
        raise ValueError("too many redirects")

    @staticmethod
    def _tag(found: dict | None, source: str, url: str) -> dict | None:
        return {**found, "source": source, "url": url} if found else None

    async def _apple(self, url: str) -> dict | None:
        u = urllib.parse.urlsplit(url)
        song = urllib.parse.parse_qs(u.query).get("i", [None])[0]
        ids = re.findall(r"/(?:id)?(\d{5,})(?:$|[/?])", u.path + "/")
        id_ = song or (ids[-1] if ids else None)
        if not id_:
            return None
        cc = re.match(r"/([a-z]{2})/", u.path)
        r = await self.http.get("https://itunes.apple.com/lookup",
                                params={"id": id_, "country": cc.group(1) if cc else self.country})
        r.raise_for_status()
        res = r.json().get("results", [])
        if not res:
            return None
        x = res[0]
        out = {"artist": x.get("artistName"), "album": x.get("collectionName")}
        if x.get("wrapperType") == "track":
            out["track"] = x.get("trackName")
        return self._tag(out, "apple", url)

    async def _deezer(self, url: str) -> dict | None:
        m = re.search(r"/(album|track)/(\d+)", urllib.parse.urlsplit(url).path)
        if not m:
            return None
        r = await self.http.get(f"https://api.deezer.com/{m.group(1)}/{m.group(2)}")
        r.raise_for_status()
        d = r.json()
        if d.get("error"):
            return None
        if m.group(1) == "track":
            return self._tag({"artist": (d.get("artist") or {}).get("name"),
                              "album": (d.get("album") or {}).get("title"), "track": d.get("title")}, "deezer", url)
        return self._tag({"artist": (d.get("artist") or {}).get("name"), "album": d.get("title")}, "deezer", url)
