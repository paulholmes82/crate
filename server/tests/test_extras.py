"""0.11: synced lyrics on import, what Lidarr has or is after, and tour dates on artist pages."""

import asyncio

import httpx
from fastapi.testclient import TestClient

from crate_server import db as D
from crate_server.api import create_app
from crate_server.config import Settings
from crate_server.extras import Lidarr, Tours, parse_places
from crate_server.lyrics import Lyrics
from crate_server.worker import Worker

LRC = "[00:01.00] Hello\n[00:05.00] World"


def lrclib(handler_calls):
    def handler(request: httpx.Request):
        p = dict(request.url.params)
        handler_calls.append((request.url.path, p))
        if request.url.path == "/api/get":
            if p["track_name"] == "Exact":
                return httpx.Response(200, json={"syncedLyrics": LRC})
            return httpx.Response(404, json={})
        if p["track_name"] == "Fuzzy":
            return httpx.Response(200, json=[
                {"duration": 300, "syncedLyrics": "[00:00.00] live version"},
                {"duration": 203, "syncedLyrics": LRC},
                {"duration": 201, "plainLyrics": "no timings"}])
        if p["track_name"] == "Busy":
            return httpx.Response(200, json=[{"duration": 500, "syncedLyrics": "[00:00.00] wrong one"}])
        return httpx.Response(200, json=[])
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def test_lyrics_exact_match_then_closest_duration_never_overwriting(tmp_path):
    calls = []
    ly = Lyrics(http=lrclib(calls), pause_s=0)
    files = {}
    for name in ("Exact", "Fuzzy", "Busy", "Nothing", "Had"):
        files[name] = tmp_path / f"{name}.flac"
        files[name].write_bytes(b"x")
    (tmp_path / "Had.lrc").write_text("mine")
    tracks = [(files[n], n, 200_000) for n in ("Exact", "Fuzzy", "Busy", "Nothing", "Had")]
    saved, tried = asyncio.run(ly.for_album("Hammock", "Mysterium", tracks))
    assert (saved, tried) == (2, 4)
    assert (tmp_path / "Exact.lrc").read_text() == LRC
    assert (tmp_path / "Fuzzy.lrc").read_text() == LRC   # 203 s, not the 300 s live version
    assert not (tmp_path / "Busy.lrc").exists()           # only a version 5 minutes longer: not it
    assert (tmp_path / "Had.lrc").read_text() == "mine"
    assert calls[0] == ("/api/get", {"artist_name": "Hammock", "track_name": "Exact", "album_name": "Mysterium",
                                     "duration": "200"})


def test_lyrics_wait_and_try_again_when_lrclib_is_busy(tmp_path):
    n = []

    def handler(request):
        n.append(1)
        return httpx.Response(429) if len(n) == 1 else httpx.Response(200, json={"syncedLyrics": LRC})
    ly = Lyrics(http=httpx.AsyncClient(transport=httpx.MockTransport(handler)), pause_s=0)
    ly_sleep = asyncio.sleep

    async def no_wait(s):
        await ly_sleep(0)
    import crate_server.lyrics as L
    L.asyncio.sleep, real = no_wait, L.asyncio.sleep
    try:
        assert asyncio.run(ly.find("A", "B", "C", 100)) == LRC
    finally:
        L.asyncio.sleep = real


def test_lyrics_are_fetched_after_an_import(tmp_path):
    from .test_worker import make, run

    w, db, slskd, clock = make(tmp_path, {"a": "ok"})
    got = []

    class FakeLyrics:
        async def for_album(self, artist, album, tracks):
            got.append((artist, album, [(p.name, t) for p, t, _ in tracks]))
            return 3, 3
    w.lyrics = FakeLyrics()
    jid = db.create_job("Artist", "Album")
    run(w, slskd, clock, minutes=5)
    assert db.job(jid)["status"] == D.IMPORTED
    assert got and got[0][0:2] == ("Artist", "Album") and all(n.endswith(".flac") for n, _ in got[0][2])
    assert any("synced lyrics for 3 of 3 tracks" in e["message"] for e in db.events(jid))


# ------------------------------------------------------------------ Lidarr

def lidarr_client(albums):
    def handler(request):
        assert request.headers["X-Api-Key"] == "k" and request.url.path == "/api/v1/album"
        return httpx.Response(200, json=albums)
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


ALBUMS = [{"foreignAlbumId": "rg-has", "monitored": True, "statistics": {"trackFileCount": 10}},
          {"foreignAlbumId": "rg-wanted", "monitored": True, "statistics": {"trackFileCount": 0}},
          {"foreignAlbumId": "rg-ignored", "monitored": False, "statistics": {"trackFileCount": 0}}]


def test_lidarr_albums_by_release_group():
    l = Lidarr("http://lidarr:8686", "k", http=lidarr_client(ALBUMS))
    assert asyncio.run(l.refresh()) == 2
    assert (l.state("rg-has"), l.state("rg-wanted"), l.state("rg-ignored"), l.state(None)) == ("has", "wanted", None, None)
    assert not Lidarr("http://lidarr:8686", "").enabled


class OneResultMB:
    async def search(self, *a, **kw):
        return [{"id": "rg-wanted", "title": "Wanted", "artist": "X"}, {"id": "rg-other", "title": "O", "artist": "X"}]


def test_search_and_requests_mention_lidarr():
    s = Settings(db_path=":memory:", api_token="t")
    w = Worker(s, D.DB(":memory:"), None, OneResultMB(), None, None)
    w.lidarr = Lidarr("http://lidarr:8686", "k", http=lidarr_client(ALBUMS))
    asyncio.run(w.lidarr.refresh())
    with TestClient(create_app(s, worker=w, start_worker=False)) as c:
        h = {"Authorization": "Bearer t"}
        r = c.get("/search?q=wanted", headers=h).json()
        assert [(a["id"], a["lidarr"]) for a in r] == [("rg-wanted", "wanted"), ("rg-other", None)]
        j = c.post("/requests", headers=h, json={"release_group_mbid": "rg-wanted", "artist": "X", "album": "Wanted"}).json()
        assert any("Lidarr is also looking" in e["message"] for e in w.db.events(j["id"]))
        checks = {x["name"]: x for x in c.get("/status", headers=h).json()["checks"]}
        assert checks["Lidarr"]["detail"] == "2 albums known, 1 it's looking for"


# ------------------------------------------------------------------ tours

def event(id_, name, acts, date, city="London"):
    return {"id": id_, "name": name, "url": f"https://tm/{id_}",
            "dates": {"start": {"localDate": date, "localTime": "19:30:00"}},
            "_embedded": {"attractions": [{"name": a} for a in acts],
                          "venues": [{"name": "Venue", "city": {"name": city}}]}}


def test_tour_dates_near_your_places_real_acts_only_cached():
    calls = []

    def handler(request):
        p = dict(request.url.params)
        calls.append(p["latlong"])
        events = [event("1", "Hammock", ["Hammock"], "2027-03-02"),
                  event("2", "Hammock Tribute Night", ["The Hammock Experience"], "2027-02-01"),
                  event("3", "Hammock + Support", ["Hammock", "Support"], "2027-01-10", "Birmingham")]
        return httpx.Response(200, json={"_embedded": {"events": events}})
    db = D.DB(":memory:")
    now = [1_800_000_000.0]
    t = Tours(db, "key", "London:51.5:-0.12:20;Birmingham:52.48:-1.89:20",
              http=httpx.AsyncClient(transport=httpx.MockTransport(handler)), clock=lambda: now[0])
    import crate_server.extras as X
    real, X.asyncio.sleep = X.asyncio.sleep, (lambda s: real(0))
    try:
        shows = asyncio.run(t.for_artist("Hammock"))
        assert [(s["date"], s["city"], s["near"]) for s in shows] == [("2027-01-10", "Birmingham", "London"),
                                                                       ("2027-03-02", "London", "London")]
        assert shows[0]["time"] == "19:30"
        assert len(calls) == 2
        asyncio.run(t.for_artist("hammock"))
        assert len(calls) == 2  # cached
    finally:
        X.asyncio.sleep = real


def test_tour_places_and_the_endpoint_without_a_key():
    assert parse_places("A:1:2:3;bad;B:x:2:3") == [("A", 1.0, 2.0, 3)]
    s = Settings(db_path=":memory:", api_token="t")
    w = Worker(s, D.DB(":memory:"), None, None, None, None)

    class OnePage:
        async def page(self, id_):
            return {"id": id_, "name": "X", "albums": []}
    w.artists = OnePage()

    def artist_page(c):
        return c.get("/artists?id=x", headers={"Authorization": "Bearer t"}).json()
    with TestClient(create_app(s, worker=w, start_worker=False)) as c:
        assert c.get("/artists/tours?name=X", headers={"Authorization": "Bearer t"}).json() == {"enabled": False, "shows": []}
        assert artist_page(c)["tours"] is False  # artist pages say whether there are tour dates to ask for
        w.tours = object()
        assert artist_page(c)["tours"] is True
