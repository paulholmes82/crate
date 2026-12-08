"""Picks: the newsletter posts each week's recommendations; the app lists them with In library / Get."""

import asyncio
import shutil

import pytest
from fastapi.testclient import TestClient

from crate_server import db as D
from crate_server.api import create_app
from crate_server.config import Settings
from crate_server.library import Library
from crate_server.picks import Picks
from crate_server.worker import Worker


class FakeMB:
    def __init__(self):
        self.asked = []

    async def find_release_group(self, artist, album):
        self.asked.append((artist, album))
        if album == "Heavy Debt":
            return {"id": "rg-debt", "title": album, "artist": artist, "type": "Album", "date": "2026-12-04"}
        return None


WEEK = {"week": "2026-12-04", "picks": [
    {"artist": "Hammock", "album": "A Moonrise Was the Second Coming", "mbid": "rg-moonrise",
     "blurb": "Ambient post-rock.", "score": "Album of the Week", "outlet": "A Closer Listen",
     "review_url": "https://acloserlisten.com/x"},
    {"artist": "Shane Butler", "album": "Heavy Debt", "blurb": "Psych-folk.", "outlet": "Silent Radio"},
    {"artist": "Theoxenia", "album": "Two"},
    {"artist": "  ", "album": "blank artist is dropped"},
]}


def app(tmp_path=None):
    s = Settings(db_path=":memory:", api_token="t")
    db = D.DB(":memory:")
    w = Worker(s, db, None, FakeMB(), None, None)
    return s, w, {"Authorization": "Bearer t"}


def test_a_week_of_picks_round_trips_and_missing_ids_are_looked_up():
    s, w, h = app()
    with TestClient(create_app(s, worker=w, start_worker=False)) as c:
        assert c.post("/picks", json=WEEK).status_code == 401
        assert c.post("/picks", json=WEEK, headers=h).json() == {"week": "2026-12-04", "picks": 3}
        # the background lookup runs inside the app's loop; give it a moment
        for _ in range(50):
            if len(w.mb.asked) == 2:
                break
            asyncio.run(asyncio.sleep(0.01))
        r = c.get("/picks", headers=h).json()
        assert r["weeks"] == ["2026-12-04"] and r["week"] == "2026-12-04"
        p = {x["album"]: x for x in r["picks"]}
        assert [x["album"] for x in r["picks"]] == ["A Moonrise Was the Second Coming", "Heavy Debt", "Two"]
        assert p["A Moonrise Was the Second Coming"]["cover_url"].endswith("/rg-moonrise/front-250")
        assert p["Heavy Debt"]["mbid"] == "rg-debt" and p["Heavy Debt"]["release_date"] == "2026-12-04"
        assert p["Two"]["mbid"] is None and p["Two"]["cover_url"] is None
        assert sorted(w.mb.asked) == [("Shane Butler", "Heavy Debt"), ("Theoxenia", "Two")]
        # each pick is looked up once, not on every post
        c.post("/picks", json=WEEK, headers=h)
        asyncio.run(asyncio.sleep(0.05))
        assert len(w.mb.asked) == 2


def test_resending_a_week_replaces_it_and_older_weeks_stay():
    s, w, h = app()
    with TestClient(create_app(s, worker=w, start_worker=False)) as c:
        c.post("/picks", json={"week": "2026-11-27", "picks": [{"artist": "A", "album": "Old"}]}, headers=h)
        c.post("/picks", json=WEEK, headers=h)
        c.post("/picks", json={"week": "2026-12-04", "picks": [
            {"artist": "Theoxenia", "album": "Two", "score": "8.0"},
            {"artist": "Hammock", "album": "A Moonrise Was the Second Coming"}]}, headers=h)
        r = c.get("/picks", headers=h).json()
        assert r["weeks"] == ["2026-12-04", "2026-11-27"]
        c.post("/picks", json={"week": "2026-12-06", "title": "AOTY Picks",
                               "picks": [{"artist": "Boards of Canada", "album": "Inferno"}]}, headers=h)
        r2 = c.get("/picks", headers=h).json()
        assert r2["title"] == "AOTY Picks" and r2["issues"][0] == {"week": "2026-12-06", "title": "AOTY Picks"}
        assert r2["issues"][1] == {"week": "2026-12-04", "title": "Music Picks"}
        assert [(x["album"], x["score"]) for x in r["picks"]] == [("Two", "8.0"),
                                                                 ("A Moonrise Was the Second Coming", None)]
        # an MBID sent before is kept when a re-send leaves it out
        assert r["picks"][1]["mbid"] == "rg-moonrise"
        assert [x["album"] for x in c.get("/picks?week=2026-11-27", headers=h).json()["picks"]] == ["Old"]
        assert c.post("/picks", json={"week": "4 Dec", "picks": []}, headers=h).status_code == 422


def test_picks_say_what_you_have_and_what_you_asked_for():
    s, w, h = app()
    with TestClient(create_app(s, worker=w, start_worker=False)) as c:
        c.post("/picks", json=WEEK, headers=h)
        jid = w.db.create_job("Theoxenia", "Two")
        w.db.update_job(jid, status=D.DOWNLOADING)
        w.db.c.execute("INSERT INTO library(path, mtime, artist, album, rg_mbid, scanned_at) "
                       "VALUES('/m/h', 0, 'Hammock', 'A Moonrise Was the Second Coming', 'rg-moonrise', 0)")
        p = {x["album"]: x for x in c.get("/picks", headers=h).json()["picks"]}
        assert p["A Moonrise Was the Second Coming"]["in_library"] == "mbid"
        assert (p["Two"]["request_id"], p["Two"]["request_status"]) == (jid, "downloading")
        assert p["Heavy Debt"]["in_library"] is None and p["Heavy Debt"]["request_id"] is None


def test_no_picks_yet():
    s, w, h = app()
    with TestClient(create_app(s, worker=w, start_worker=False)) as c:
        assert c.get("/picks", headers=h).json() == {"weeks": [], "issues": [], "week": None, "title": None, "picks": []}


class Cats:
    sources = []

    async def find(self, artist, album):
        return {"id": "deezer:5", "cover_url": "https://dz/c.jpg", "type": "Album", "date": "2026-11-20"} \
            if album == "Two" else None


def test_picks_musicbrainz_lacks_get_a_catalogue_cover_and_are_checked_again_later():
    db = D.DB(":memory:")
    p = Picks(db, clock=lambda: now[0])
    now = [1_796_000_000.0]  # 2026-12
    p.add_week("2026-12-04", [{"artist": "Theoxenia", "album": "Two"}])
    mb = FakeMB()
    asyncio.run(p.match_missing(mb, Cats()))
    row = p.week("2026-12-04")[0]
    assert (row["alt_id"], row["alt_cover"], row["release_date"]) == ("deezer:5", "https://dz/c.jpg", "2026-11-20")
    asked = len(mb.asked)
    asyncio.run(p.match_missing(mb, Cats()))
    assert len(mb.asked) == asked  # not again straight away
    now[0] += 4 * 86400
    asyncio.run(p.match_missing(mb, Cats()))
    assert len(mb.asked) == asked + 1  # but again a few days later
    now[0] += 90 * 86400
    asyncio.run(p.match_missing(mb, Cats()))
    assert len(mb.asked) == asked + 1  # and not once it's old news
