"""Plex: scan just the new album's folder (at Plex's path, not Crate's), and find the album for Plexamp."""

import asyncio

import httpx

from crate_server.plex import Plex


class FakePlex:
    def __init__(self, albums=None, down=False):
        self.calls, self.albums, self.down = [], albums or [], down

    def handler(self, req: httpx.Request) -> httpx.Response:
        self.calls.append(req)
        if self.down:
            return httpx.Response(503)
        assert req.headers["X-Plex-Token"] == "TOK"
        p = req.url.path
        if p == "/identity":
            return httpx.Response(200, json={"MediaContainer": {"machineIdentifier": "MACHINE"}})
        if p == "/library/sections":
            return httpx.Response(200, json={"MediaContainer": {"Directory": [
                {"key": "1", "type": "movie", "Location": [{"path": "/Volumes/LaCie/Films"}]},
                {"key": "4", "type": "artist", "Location": [{"path": "/Volumes/LaCie/Music"}]}]}})
        if p == "/library/sections/4/refresh":
            return httpx.Response(200)
        if p == "/library/sections/4/all":
            t = req.url.params["title"].lower()
            return httpx.Response(200, json={"MediaContainer": {
                "Metadata": [a for a in self.albums if t in a["title"].lower()]}})
        return httpx.Response(404)


def plex(fake, **kw):
    return Plex("http://plex:32400", "TOK", "/music", "/Volumes/LaCie/Music",
                client=httpx.AsyncClient(transport=httpx.MockTransport(fake.handler)), **kw)


def test_scan_asks_for_just_that_folder_at_plexs_path():
    fake = FakePlex()
    assert asyncio.run(plex(fake).scan("/music/GLOK & Timothy Clerkin/Alliance (2025)"))
    refresh = [c for c in fake.calls if c.url.path.endswith("/refresh")]
    assert len(refresh) == 1 and refresh[0].url.path == "/library/sections/4/refresh"
    assert refresh[0].url.params["path"] == "/Volumes/LaCie/Music/GLOK & Timothy Clerkin/Alliance (2025)"


def test_plex_down_or_not_set_up_never_breaks_anything():
    assert asyncio.run(plex(FakePlex(down=True)).scan("/music/A/B")) is False
    assert asyncio.run(plex(FakePlex(down=True)).find_album("A", "B")) is None
    off = Plex("", "", client=httpx.AsyncClient(transport=httpx.MockTransport(lambda r: 1 / 0)))
    assert not off.enabled
    assert asyncio.run(off.scan("/music/A/B")) is False


def test_finds_the_album_by_the_right_artist_and_builds_the_link():
    fake = FakePlex([
        {"ratingKey": 11, "title": "Alliance", "parentTitle": "Someone Else", "guid": "plex://album/aaa"},
        {"ratingKey": 12, "title": "Alliance", "parentTitle": "GLOK & Timothy Clerkin", "guid": "plex://album/bbb"},
        {"ratingKey": 13, "title": "Alliance (Remixes)", "parentTitle": "GLOK & Timothy Clerkin"}])
    found = asyncio.run(plex(fake).find_album("Glok & Timothy Clerkin", "Alliance"))
    assert found["key"] == "12"
    assert found["url"] == ("https://app.plex.tv/desktop/#!/server/MACHINE/details?key=%2Flibrary%2Fmetadata%2F12")
    custom = asyncio.run(plex(fake, link_template="https://listen.plex.tv/album/{guid_id}?source={machine}")
                         .find_album("Glok & Timothy Clerkin", "Alliance"))
    assert custom["url"] == "https://listen.plex.tv/album/bbb?source=MACHINE"


def test_an_album_plex_lacks_gives_no_link():
    fake = FakePlex([{"ratingKey": 1, "title": "Other", "parentTitle": "X"}])
    assert asyncio.run(plex(fake).find_album("X", "Alliance")) is None


def test_the_worker_asks_plex_to_scan_each_album_it_files(tmp_path):
    from crate_server import db as D
    from .test_worker import make, run

    class Spy:
        enabled = True

        def __init__(self, ok):
            self.ok, self.folders = ok, []

        async def scan(self, folder):
            self.folders.append(folder)
            if self.ok is None:
                raise AssertionError("scan errors must not be raised by Plex.scan")
            return self.ok

    w, db, slskd, clock = make(tmp_path, {"a": "ok"})
    w.plex = Spy(True)
    jid = db.create_job("Artist", "Album")
    run(w, slskd, clock, minutes=5)
    assert db.job(jid)["status"] == D.IMPORTED
    assert w.plex.folders == [str(tmp_path / "lib" / "Artist" / "Album (2020)")]
    assert any("asked Plex to scan it" in e["message"] for e in db.events(jid))
