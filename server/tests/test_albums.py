"""The album page: tracklist and details from MusicBrainz, or from a catalogue when MusicBrainz lacks it."""

from fastapi.testclient import TestClient

from crate_server import db as D
from crate_server.api import create_app
from crate_server.config import Settings
from crate_server.matching import Release, Track
from crate_server.worker import Worker

H = {"Authorization": "Bearer t"}


class FakeMB:
    def __init__(self):
        self.calls = 0

    async def find_release_group(self, artist, album):
        return {"id": "rg-moon"} if album == "Mysterium" else None

    async def _get(self, path, params):
        self.calls += 1
        if path == "/release-group/rg-moon":
            return {"id": "rg-moon", "title": "Mysterium", "primary-type": "Album", "secondary-types": [],
                    "first-release-date": "2017-08-25", "artist-credit": [{"name": "Hammock", "joinphrase": ""}]}
        assert path == "/release" and params["release-group"] == "rg-moon"
        disc = lambda n, fmt="CD": {"format": fmt, "position": n, "tracks": [
            {"title": f"T{n}{i}", "length": 300_000} for i in range(1, 3)]}
        return {"releases": [
            {"id": "r-vinyl", "title": "Mysterium", "status": "Official", "date": "2017-09-01", "country": "US",
             "media": [disc(1, '12" Vinyl'), disc(2, '12" Vinyl')], "label-info": []},
            {"id": "r-cd", "title": "Mysterium", "status": "Official", "date": "2017-08-25", "country": "XW",
             "media": [disc(1), disc(2), {"format": "DVD-Video", "position": 3, "tracks": [{"title": "film"}]}],
             "label-info": [{"label": {"name": "Hammock Music"}}]},
            {"id": "r-cd2", "title": "Mysterium", "status": "Official", "date": "2017-08-25", "country": "GB",
             "media": [disc(1), disc(2), {"format": "DVD-Video", "position": 3, "tracks": [{"title": "film"}]}],
             "label-info": [{"label": {"name": "Hammock Music"}}]},
        ]}


class FakeCatalogs:
    sources = []

    async def find(self, artist, album):
        return {"id": "deezer:7", "title": album} if album == "Kool Faith" else None

    async def album(self, id_):
        assert id_ == "deezer:7"
        rel = Release(id=id_, title="Kool Faith", artist="TAGABOW", source="deezer", tracks=[
            Track(pos=1, disc=1, number=1, title="sport with Me", length_ms=38_000)])
        return {"id": id_, "source": "deezer", "title": "Kool Faith", "artist": "TAGABOW", "type": "Album",
                "date": "2026-10-16", "label": "ATO Records", "cover_url": "https://x/c.jpg",
                "link": "https://www.deezer.com/album/7"}, rel


def client():
    s = Settings(db_path=":memory:", api_token="t")
    db = D.DB(":memory:")
    w = Worker(s, db, None, FakeMB(), None, None)
    w.catalogs = FakeCatalogs()
    return w, TestClient(create_app(s, worker=w, start_worker=False))


def test_musicbrainz_album_page_has_the_main_editions_tracks_and_the_other_editions():
    w, c = client()
    with c:
        w.db.create_job("Hammock", "Mysterium", "rg-moon")
        r = c.get("/albums/rg-moon", headers=H).json()
        assert (r["title"], r["artist"], r["type"], r["date"], r["label"]) == (
            "Mysterium", "Hammock", "Album", "2017-08-25", "Hammock Music")
        # The earliest official release is the main one; its DVD is left out of the tracklist.
        # The GB pressing is the same edition as XW, so editions show it once
        assert [(t["disc"], t["number"], t["title"]) for t in r["tracks"]] == [
            (1, 1, "T11"), (1, 2, "T12"), (2, 1, "T21"), (2, 2, "T22")]
        assert r["discs"] == 2 and r["length_ms"] == 1_200_000
        assert [(e["format"], e["country"]) for e in r["editions"]] == [
            ("2×CD + DVD-Video", "XW"), ('2×12" Vinyl', "US")]
        assert r["request_status"] == "queued" and r["in_library"] is None
        assert r["cover_url"].endswith("/rg-moon/front-500")
        calls = w.mb.calls
        c.get("/albums/rg-moon", headers=H)
        assert w.mb.calls == calls  # cached


def test_an_album_musicbrainz_lacks_comes_from_the_catalogue_by_name():
    w, c = client()
    with c:
        r = c.get("/albums", params={"artist": "TAGABOW", "album": "Kool Faith"}, headers=H).json()
        assert r["id"] == "deezer:7" and r["source"] == "deezer" and r["label"] == "ATO Records"
        assert r["tracks"] == [{"disc": 1, "number": 1, "title": "sport with Me", "length_ms": 38_000}]
        assert c.get("/albums/deezer:7", headers=H).json()["title"] == "Kool Faith"
        nothing = c.get("/albums", params={"artist": "Theoxenia", "album": "Two"}, headers=H)
        assert nothing.status_code == 404 and "Soulseek" in nothing.json()["detail"]


def test_requesting_a_catalogue_album_requests_it_by_name():
    w, c = client()
    with c:
        j = c.post("/requests", json={"artist": "TAGABOW", "album": "Kool Faith", "release_group_mbid": "deezer:7"},
                   headers=H).json()
        assert j["rg_mbid"] is None and j["album"] == "Kool Faith"
