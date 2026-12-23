"""0.9 Share to Crate: the album a shared link is about, without fetching anything but the music sites."""

import asyncio
import json

import httpx
from fastapi.testclient import TestClient

from crate_server import db as D
from crate_server.api import create_app
from crate_server.config import Settings
from crate_server.share import Share, allowed, first_url, from_youtube
from crate_server.worker import Worker

SPOTIFY_ALBUM = """<html><head><meta property="og:title" content="Listen to Universalis - Album by Hammock | Spotify"/>
<meta property="og:description" content="Hammock · Album · 2017 · 12 songs."/></head></html>"""
SPOTIFY_TRACK = """<meta property="og:title" content="Mono No Aware"/>
<meta property="og:description" content="Hammock · Universalis · Song · 2017"/>"""
BANDCAMP_TRACK = """<script type="application/ld+json">{"@type":"MusicRecording","name":"Clarion Call",
"byArtist":{"name":"GLOK"},"inAlbum":{"@type":"MusicAlbum","name":"Alliance"}}</script>"""
BANDCAMP_ALBUM = """<meta property="og:title" content="Sod in Heaven, by MPTL Microplastics">"""
TIDAL = """<meta property="og:title" content="Universalis by Hammock on TIDAL" />"""


class Web:
    def __init__(self):
        self.asked = []

    def handler(self, req: httpx.Request) -> httpx.Response:
        u = str(req.url)
        self.asked.append(u)
        if req.url.host == "spotify.link":
            return httpx.Response(302, headers={"location": "https://open.spotify.com/album/1abc?si=x"})
        if req.url.host == "evil.link":
            return httpx.Response(302, headers={"location": "http://192.168.68.1/admin"})
        if req.url.host == "open.spotify.com":
            return httpx.Response(200, text=SPOTIFY_TRACK if "/track/" in u else SPOTIFY_ALBUM)
        if req.url.host == "itunes.apple.com":
            id_ = req.url.params["id"]
            if id_ == "1700000002":
                return httpx.Response(200, json={"results": [{"wrapperType": "track", "artistName": "Hammock",
                                                              "collectionName": "Silencia - EP", "trackName": "Tide"}]})
            return httpx.Response(200, json={"results": [{"wrapperType": "collection", "artistName": "Hammock",
                                                          "collectionName": "Universalis"}]})
        if req.url.host == "api.deezer.com":
            return httpx.Response(200, json={"title": "Universalis", "artist": {"name": "Hammock"}})
        if req.url.host.endswith("bandcamp.com"):
            return httpx.Response(200, text=BANDCAMP_TRACK if "/track/" in u else BANDCAMP_ALBUM)
        if req.url.host == "tidal.com":
            return httpx.Response(200, text=TIDAL)
        if req.url.host == "www.youtube.com":
            return httpx.Response(200, json={"title": "Album - Universalis", "author_name": "Hammock - Topic"})
        return httpx.Response(404)


def resolve(text):
    web = Web()
    return asyncio.run(Share(httpx.AsyncClient(transport=httpx.MockTransport(web.handler))).resolve(text)), web


def test_reads_each_kind_of_link():
    got, _ = resolve("Check this out! https://open.spotify.com/album/1abc?si=xyz")
    assert (got["artist"], got["album"], got["source"]) == ("Hammock", "Universalis", "spotify")
    got, _ = resolve("https://open.spotify.com/track/9zz")
    assert (got["artist"], got["album"], got["track"]) == ("Hammock", "Universalis", "Mono No Aware")
    got, web = resolve("Universalis by Hammock on Apple Music https://music.apple.com/gb/album/universalis/1234567890")
    assert (got["artist"], got["album"]) == ("Hammock", "Universalis")
    assert "id=1234567890" in web.asked[0] and "country=gb" in web.asked[0]
    got, _ = resolve("https://music.apple.com/gb/album/silencia-ep/1700000001?i=1700000002")
    assert (got["album"], got["track"]) == ("Silencia", "Tide")  # a shared song is its album; " - EP" dropped
    got, _ = resolve("https://www.deezer.com/en/album/302127")
    assert (got["artist"], got["album"]) == ("Hammock", "Universalis")
    got, _ = resolve("https://glok.bandcamp.com/track/clarion-call")
    assert (got["artist"], got["album"]) == ("GLOK", "Alliance")
    got, _ = resolve("https://mptlmicroplastics.bandcamp.com/album/sod-in-heaven")
    assert (got["artist"], got["album"]) == ("MPTL Microplastics", "Sod in Heaven")
    got, _ = resolve("https://tidal.com/browse/album/77646290")
    assert (got["artist"], got["album"]) == ("Hammock", "Universalis")
    got, _ = resolve("https://music.youtube.com/playlist?list=OLAK5uy_abc")
    assert (got["artist"], got["album"]) == ("Hammock", "Universalis")


def test_bandcamps_bot_check_falls_back_to_the_shared_words_or_the_link():
    class Challenge(Web):
        def handler(self, req):
            self.asked.append(str(req.url))
            return httpx.Response(200, text="<title>Client Challenge</title>JavaScript is disabled in your browser.")

    def via(text):
        web = Challenge()
        return asyncio.run(Share(httpx.AsyncClient(transport=httpx.MockTransport(web.handler))).resolve(text))

    got = via("Check out Sod in Heaven by MPTL Microplastics on Bandcamp https://mptl.bandcamp.com/album/sod-in-heaven")
    assert (got["artist"], got["album"]) == ("MPTL Microplastics", "Sod in Heaven")
    got = via("https://hammock.bandcamp.com/album/universalis")
    assert (got["artist"], got["album"]) == ("hammock", "universalis")  # the album lookup matches names loosely
    got = via("https://glok.bandcamp.com/track/clarion-call")
    assert (got["artist"], got.get("album"), got["track"]) == ("glok", None, "clarion call")


def test_short_links_are_followed_but_only_to_music_sites():
    got, web = resolve("https://spotify.link/AbCdEf")
    assert got["album"] == "Universalis" and web.asked[-1].startswith("https://open.spotify.com/album/1abc")
    got, web = resolve("https://evil.link/x")  # not a music site: not even asked
    assert got is None and web.asked == []
    assert not allowed("http://192.168.68.1/admin") and not allowed("https://spotify.com.evil.example/a")
    assert allowed("https://open.spotify.com/album/1") and allowed("https://glok.bandcamp.com/album/a")


def test_youtube_titles():
    assert from_youtube({"title": "Mono No Aware", "author_name": "Hammock - Topic"}) == \
        {"artist": "Hammock", "album": None, "track": "Mono No Aware"}
    assert from_youtube({"title": "Hammock - Universalis (Full Album)", "author_name": "someone"})["album"] == \
        "Universalis"


def test_finding_the_url_in_shared_text():
    assert first_url("Listen: https://open.spotify.com/album/1abc).") == "https://open.spotify.com/album/1abc"
    assert first_url("no link here") is None


def test_the_endpoint_finds_the_album_for_the_app(tmp_path):
    s = Settings(db_path=":memory:", api_token="t", import_dir=str(tmp_path))
    w = Worker(s, D.DB(":memory:"), None, None, None, None)
    web = Web()
    w.share = Share(httpx.AsyncClient(transport=httpx.MockTransport(web.handler)))

    class Albums:
        async def find_id(self, artist, album):
            return "rg-universalis" if (artist, album) == ("Hammock", "Universalis") else None

    with TestClient(create_app(s, worker=w, start_worker=False)) as c:
        w.albums = Albums()
        h = {"Authorization": "Bearer t"}
        r = c.post("/share", headers=h, json={"text": "https://open.spotify.com/album/1abc"}).json()
        assert r == {"found": True, "artist": "Hammock", "album": "Universalis", "track": None, "source": "spotify",
                     "id": "rg-universalis"}
        assert c.post("/share", headers=h, json={"text": "just some words"}).json() == {"found": False}
