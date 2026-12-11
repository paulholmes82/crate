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
        assert c.post("/picks", json=WEEK, headers=h).json() == {"week": "2026-12-04", "picks": 3, "notified": False}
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
        assert r2["title"] == "AOTY Picks" and r2["issues"][0] == {"week": "2026-12-06", "title": "AOTY Picks", "count": 1}
        assert r2["issues"][1] == {"week": "2026-12-04", "title": "Music Picks", "count": 2}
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
    row = p.issue("2026-12-04", "Music Picks")[0]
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


def test_two_issues_on_one_date_stay_apart_and_hidden_picks_go():
    s, w, h = app()
    with TestClient(create_app(s, worker=w, start_worker=False)) as c:
        c.post("/picks", json=WEEK, headers=h)
        c.post("/picks", json={"week": "2026-12-04", "title": "AOTY Picks",
                               "picks": [{"artist": "Theoxenia", "album": "Two"}]}, headers=h)
        music = c.get("/picks?week=2026-12-04&title=Music%20Picks", headers=h).json()
        aoty = c.get("/picks?week=2026-12-04&title=AOTY%20Picks", headers=h).json()
        assert len(music["picks"]) == 3 and [x["album"] for x in aoty["picks"]] == ["Two"]
        assert music["weeks"] == ["2026-12-04"]
        two = next(x for x in music["picks"] if x["album"] == "Two")
        assert c.post(f"/picks/{two['id']}/hide", headers=h).json() == {"id": two["id"], "hidden": True}
        after = c.get("/picks?week=2026-12-04&title=Music%20Picks", headers=h).json()
        assert [x["album"] for x in after["picks"]] == ["A Moonrise Was the Second Coming", "Heavy Debt"]
        assert {"week": "2026-12-04", "title": "Music Picks", "count": 2} in c.get("/picks/issues", headers=h).json()
        assert len(c.get("/picks?week=2026-12-04&title=AOTY%20Picks", headers=h).json()["picks"]) == 1
        # a re-sent newsletter keeps it hidden
        c.post("/picks", json=WEEK, headers=h)
        assert len(c.get("/picks?week=2026-12-04&title=Music%20Picks", headers=h).json()["picks"]) == 2
        c.post(f"/picks/{two['id']}/hide?hidden=false", headers=h)
        assert len(c.get("/picks?week=2026-12-04&title=Music%20Picks", headers=h).json()["picks"]) == 3
        assert c.post("/picks/999/hide", headers=h).status_code == 404


def test_get_all_requests_what_you_dont_have():
    s, w, h = app()
    with TestClient(create_app(s, worker=w, start_worker=False)) as c:
        c.post("/picks", json=WEEK, headers=h)
        w.db.create_job("Theoxenia", "Two")
        w.db.c.execute("INSERT INTO library(path, mtime, artist, album, rg_mbid, scanned_at) "
                       "VALUES('/m/h', 0, 'Hammock', 'A Moonrise Was the Second Coming', 'rg-moonrise', 0)")
        r = c.post("/picks/get?week=2026-12-04&title=Music%20Picks", headers=h).json()
        assert r["requested"] == 1
        assert w.db.job(r["ids"][0])["album"] == "Heavy Debt"
        assert c.post("/picks/get?week=2026-12-04&title=Music%20Picks", headers=h).json()["requested"] == 0


def test_an_old_database_is_migrated_to_date_and_name_issues():
    db = D.DB(":memory:")
    db.c.executescript("""CREATE TABLE picks(id INTEGER PRIMARY KEY AUTOINCREMENT, week TEXT NOT NULL,
      title TEXT NOT NULL DEFAULT 'Music Picks', position INTEGER NOT NULL, artist TEXT NOT NULL, album TEXT NOT NULL,
      rg_mbid TEXT, mbid_tried INTEGER NOT NULL DEFAULT 0, blurb TEXT, score TEXT, outlet TEXT, review_url TEXT,
      release_date TEXT, type TEXT, created_at REAL NOT NULL, UNIQUE(week, artist, album));
      INSERT INTO picks(week, position, artist, album, created_at) VALUES('2026-12-04', 0, 'A', 'B', 1);""")
    p = Picks(db)
    assert [x["album"] for x in p.issue("2026-12-04", "Music Picks")] == ["B"]
    p.add_week("2026-12-04", [{"artist": "A", "album": "B"}], "AOTY Picks")  # allowed now
    assert len(p.issues()) == 2
    Picks(db)  # and migrating twice is harmless


class Notes:
    def __init__(self):
        self.sent = []

    async def send(self, title, message, tags=None, click=None, priority=3, *, kind=None, job=None, extra=None):
        self.sent.append((title, message, click, kind, (extra or {}).get("url")))
        return "push"


def test_a_new_issue_notifies_once_and_opens_that_issue():
    s, w, h = app()
    w.notifier = Notes()
    with TestClient(create_app(s, worker=w, start_worker=False)) as c:
        r = c.post("/picks", json={**WEEK, "title": "AOTY Picks"}, headers=h).json()
        assert r["notified"] is True and r["picks"] == 3
        title, message, click, kind, url = w.notifier.sent[0]
        assert title == "AOTY Picks: 3 picks" and kind == "new_picks"
        assert message.startswith("Hammock – A Moonrise Was the Second Coming, Shane Butler – Heavy Debt")
        assert click == url == "crate://picks?week=2026-12-04&title=AOTY%20Picks"
        # sending the same issue again (a re-run) replaces it quietly
        assert c.post("/picks", json={**WEEK, "title": "AOTY Picks"}, headers=h).json()["notified"] is False
        assert len(w.notifier.sent) == 1
        # a quiet week still says the job ran
        assert c.post("/picks", json={"week": "2026-12-11", "picks": []}, headers=h).json()["notified"] is True
        assert w.notifier.sent[1][:2] == ("Music Picks: a quiet week", "Nothing new worth flagging this time.")
