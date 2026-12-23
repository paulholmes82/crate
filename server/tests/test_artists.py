"""0.9 artist pages: an artist's albums and EPs, marked In library and requested, and Get the gaps."""

import asyncio

from fastapi.testclient import TestClient

from crate_server import db as D
from crate_server.api import create_app
from crate_server.artists import Artists
from crate_server.config import Settings
from crate_server.library import Album, Library
from crate_server.worker import Worker

HAMMOCK = "d8b0cf45-0000-0000-0000-000000000001"
OTHER_HAMMOCK = "d8b0cf45-0000-0000-0000-000000000002"


def rg(id_, title, date, primary="Album", secondary=None):
    return {"id": id_, "title": title, "first-release-date": date, "primary-type": primary,
            "secondary-types": secondary or [], "artist-credit": [{"name": "Hammock", "joinphrase": ""}]}


class FakeMB:
    def __init__(self, ambiguous=False):
        self.calls, self.ambiguous = [], ambiguous

    async def search_artists(self, name):
        self.calls.append(("search", name))
        out = [{"id": HAMMOCK, "name": "Hammock", "disambiguation": "US ambient duo", "country": "US",
                "score": 100, "aliases": []}]
        if self.ambiguous:
            out.append({"id": OTHER_HAMMOCK, "name": "Hammock", "disambiguation": "Swedish punk band",
                        "country": "SE", "score": 100, "aliases": []})
        return out

    async def artist_of_release_group(self, rg_id, background=True):
        self.calls.append(("rg", rg_id, background))
        return {"id": HAMMOCK, "name": "Hammock"}

    async def artist(self, artist_id, background=False):
        self.calls.append(("artist", artist_id))
        return {"id": artist_id, "name": "Hammock", "disambiguation": "US ambient duo", "country": "US", "type": "Group"}

    async def artist_release_groups(self, artist_id, types="album|ep", background=False):
        self.calls.append(("albums", artist_id))
        return [rg("rg-1", "Raising Your Voice… Trying to Stop an Echo", "2006-01-17"),
                rg("rg-2", "Universalis", "2017-04-21"),
                rg("rg-3", "Mysterium", "2017-08-25"),
                rg("rg-4", "Silencia", "2014-01-01", "EP"),
                rg("rg-5", "Live at the Basilica", "2019-01-01", secondary=["Live"])]


def app(tmp_path, mb):
    s = Settings(db_path=":memory:", api_token="t", import_dir=str(tmp_path))
    db = D.DB(":memory:")
    w = Worker(s, db, None, mb, None, None)
    w.library = Library(db, str(tmp_path))
    return s, w


H = {"Authorization": "Bearer t"}


def test_the_page_marks_whats_owned_and_requested_and_counts_the_gaps(tmp_path):
    mb = FakeMB()
    s, w = app(tmp_path, mb)
    w.library._save(Album("/music/Hammock/Universalis (2017)", 1.0, "Hammock", "Universalis", "2017", "rg-2",
                          {"hammock|universalis"}))
    with TestClient(create_app(s, worker=w, start_worker=False)) as c:
        w.db.create_job("Hammock", "Mysterium", "rg-3")
        p = c.get("/artists?name=Hammock", headers=H).json()
        assert p["id"] == HAMMOCK and p["name"] == "Hammock"
        assert [a["title"] for a in p["albums"]] == ["Live at the Basilica", "Mysterium", "Universalis", "Silencia",
                                                     "Raising Your Voice… Trying to Stop an Echo"]  # newest first
        by = {a["title"]: a for a in p["albums"]}
        assert by["Universalis"]["in_library"] == "mbid"
        assert by["Mysterium"]["request_status"] == "queued"
        assert by["Live at the Basilica"]["studio"] is False and by["Silencia"]["type"] == "EP"
        assert p["in_library"] == 1 and p["gaps"] == 1  # only the 2006 studio album: not EPs, live, owned or asked

        c.get("/artists?name=Hammock", headers=H)
        assert [x for x in mb.calls if x[0] == "albums"] == [("albums", HAMMOCK)]  # kept for a day


def test_an_album_in_the_library_tagged_with_its_id_says_which_artist_it_is(tmp_path):
    mb = FakeMB(ambiguous=True)  # two bands called Hammock...
    s, w = app(tmp_path, mb)
    w.library._save(Album("/music/Hammock/Universalis (2017)", 1.0, "Hammock", "Universalis", "2017", "rg-2",
                          {"hammock|universalis"}))
    with TestClient(create_app(s, worker=w, start_worker=False)) as c:
        assert c.get("/artists?name=hammock", headers=H).json()["id"] == HAMMOCK  # ...but the library knows
    assert ("rg", "rg-2", False) in mb.calls  # asked straight away, not as background work
    assert not any(x[0] == "search" for x in mb.calls)


def test_when_the_name_could_be_several_artists_the_app_chooses_and_its_remembered(tmp_path):
    mb = FakeMB(ambiguous=True)
    s, w = app(tmp_path, mb)
    with TestClient(create_app(s, worker=w, start_worker=False)) as c:
        r = c.get("/artists?name=Hammock", headers=H).json()
        assert [a["disambiguation"] for a in r["choose"]] == ["US ambient duo", "Swedish punk band"]
        c.post("/artists/choose", headers=H, json={"name": "Hammock", "id": OTHER_HAMMOCK, "artist_name": "Hammock"})
        assert c.get("/artists?name=Hammock", headers=H).json()["id"] == OTHER_HAMMOCK
        assert c.get(f"/artists?id={HAMMOCK}", headers=H).json()["id"] == HAMMOCK  # by id: no question
        assert c.get("/artists", headers=H).status_code == 422


def test_get_the_gaps_asks_for_several_and_skips_ones_already_asked_for(tmp_path):
    s, w = app(tmp_path, FakeMB())
    with TestClient(create_app(s, worker=w, start_worker=False)) as c:
        w.db.create_job("Hammock", "Mysterium", "rg-3")
        r = c.post("/requests/many", headers=H, json={"requests": [
            {"artist": "Hammock", "album": "Mysterium", "release_group_mbid": "rg-3"},
            {"artist": "Hammock", "album": "Raising Your Voice… Trying to Stop an Echo", "release_group_mbid": "rg-1"}]})
        assert r.status_code == 201 and r.json()["created"] == 1 and r.json()["existing"] == 1
        assert len(w.db.jobs(limit=100)) == 2


def test_the_weekly_check_and_artist_pages_share_what_they_learn(tmp_path):
    db = D.DB(":memory:")
    a = Artists(db, FakeMB())
    assert asyncio.run(a.resolve("Hammock")) == (HAMMOCK, [])
    assert db.c.execute("SELECT mbid FROM watch_artists WHERE key='hammock'").fetchone()[0] == HAMMOCK
