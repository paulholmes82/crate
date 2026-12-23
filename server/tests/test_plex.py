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


# ---------------------------------------------------------------- now playing (the phone's widget)

SESSIONS = {"MediaContainer": {"Metadata": [
    {"type": "episode", "title": "Some TV", "Player": {"machineIdentifier": "tv", "state": "playing"}},
    {"type": "track", "sessionKey": "5", "title": "No More Dying", "grandparentTitle": "MPTL Microplastics",
     "parentTitle": "Sod in Heaven", "parentThumb": "/library/metadata/9/thumb/1", "duration": 245000,
     "viewOffset": 61000, "Player": {"title": "Kitchen", "state": "paused", "machineIdentifier": "pi",
                                     "address": "192.168.68.151"}},
    {"type": "track", "sessionKey": "6", "title": "Alliance", "grandparentTitle": "Various Artists",
     "originalTitle": "GLOK", "parentTitle": "Alliance", "duration": 300000, "viewOffset": 150000,
     "Player": {"title": "Desk", "state": "playing", "machineIdentifier": "desk", "address": "192.168.68.20"}}]}}


class PlayingPlex(FakePlex):
    """FakePlex with sessions, cover art and players; `proxy_ok` says whether Plex can pass commands on."""

    def __init__(self, proxy_ok=True, player_ok=True):
        super().__init__()
        self.proxy_ok, self.player_ok = proxy_ok, player_ok

    def handler(self, req):
        p = req.url.path
        if req.url.host == "plex" and p == "/status/sessions":
            self.calls.append(req)
            return httpx.Response(200, json=SESSIONS)
        if req.url.host == "plex" and p == "/photo/:/transcode":
            self.calls.append(req)
            return httpx.Response(200, content=b"JPEG", headers={"content-type": "image/jpeg"})
        if p.startswith("/player/playback/"):
            self.calls.append(req)
            ok = self.proxy_ok if req.url.host == "plex" else self.player_ok
            return httpx.Response(200 if ok else 404)
        return super().handler(req)


def test_now_playing_lists_music_playing_first_with_covers_inline():
    fake = PlayingPlex()
    p = plex(fake)
    s = asyncio.run(p.now_playing())
    assert [x["title"] for x in s] == ["Alliance", "No More Dying"]  # TV left out, playing first
    assert s[0]["artist"] == "GLOK" and s[0]["player_id"] == "desk" and s[0]["art"] is None
    assert s[1]["art"] == "data:image/jpeg;base64,SlBFRw==" and s[1]["state"] == "paused"
    asyncio.run(p.now_playing())
    assert sum(c.url.path == "/photo/:/transcode" for c in fake.calls) == 1  # the cover is cached


def test_commands_go_through_plex_then_straight_to_the_player():
    fake = PlayingPlex()
    assert asyncio.run(plex(fake).command("desk", "next")) == "plex"
    sent = [c for c in fake.calls if c.url.path.startswith("/player/")][-1]
    assert sent.url.path == "/player/playback/skipNext" and sent.headers["X-Plex-Target-Client-Identifier"] == "desk"

    fake = PlayingPlex(proxy_ok=False)
    assert asyncio.run(plex(fake).command("desk", "previous")) == "direct"
    direct = [c for c in fake.calls if c.url.host == "192.168.68.20"][-1]
    assert str(direct.url).startswith("http://192.168.68.20:32500/player/playback/skipPrevious?type=music")

    fake = PlayingPlex(proxy_ok=False, player_ok=False)
    try:
        asyncio.run(plex(fake).command("desk", "pause"))
        raise AssertionError("expected LookupError")
    except LookupError as e:
        assert "can't be controlled" in str(e)


def test_the_widget_endpoints(tmp_path):
    from fastapi.testclient import TestClient
    from crate_server import db as D
    from crate_server.api import create_app
    from crate_server.config import Settings
    from crate_server.worker import Worker

    s = Settings(db_path=":memory:", api_token="t", import_dir=str(tmp_path))
    db = D.DB(":memory:")
    w = Worker(s, db, None, None, None, None)
    jid = db.create_job("Hammock", "Universalis")
    db.update_job(jid, status=D.DOWNLOADING)
    h = {"Authorization": "Bearer t"}
    with TestClient(create_app(s, worker=w, start_worker=False)) as c:
        off = c.get("/nowplaying", headers=h).json()  # Plex not set up: downloads still shown
        assert off["enabled"] is False and off["sessions"] == []
        assert [d["album"] for d in off["downloading"]] == ["Universalis"]
        assert c.post("/nowplaying/desk/next", headers=h).status_code == 409

        w.plex = plex(PlayingPlex())
        on = c.get("/nowplaying", headers=h).json()
        fake = PlayingPlex()
        w.plex = plex(fake)
        c.get("/nowplaying?art=5000", headers=h)  # the widget asks for a big cover; capped at 800
        sizes = {c_.url.params["width"] for c_ in fake.calls if c_.url.path == "/photo/:/transcode"}
        assert sizes == {"800"}
        assert on["enabled"] and [x["title"] for x in on["sessions"]] == ["Alliance", "No More Dying"]
        assert c.post("/nowplaying/desk/next", headers=h).json() == {"ok": True, "via": "plex"}
        assert c.post("/nowplaying/desk/explode", headers=h).status_code == 400
        assert c.get("/nowplaying").status_code == 401

        w.plex = plex(PlayingPlex(proxy_ok=False, player_ok=False))
        r = c.post("/nowplaying/desk/next", headers=h)
        assert r.status_code == 502 and "can't be controlled" in r.json()["detail"]
