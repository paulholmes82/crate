"""0.10: suggestions weighted by what you play, For you, the From Crate shelf, never played, and search fallback."""

import asyncio
import json

import httpx
from fastapi.testclient import TestClient

from crate_server import db as D
from crate_server.api import create_app
from crate_server.config import Settings
from crate_server.plex import Plex
from crate_server.plexcheck import SHELF, PlexChecks, shelf_label
from crate_server.suggest import TITLE as FOR_YOU, Suggester, stars
from crate_server.upgrades import Upgrades
from crate_server.worker import Worker

from .test_watch import FakeNotifier, setup as watch_setup


def stat(artist, title, plays=0, rating=None, key="1"):
    return {"plays": plays, "rating": rating, "artist": artist, "title": title, "key": key, "added_at": 0}


class FakePlex:
    enabled = True

    def __init__(self, stats, loved=None):
        self.stats, self.tagged, self.loved = stats, [], loved or {}

    async def album_stats(self):
        return self.stats

    async def loved_tracks(self, min_rating=8):
        return self.loved

    async def add_tags(self, rating_key, collection=None, label=None):
        self.tagged.append((rating_key, collection, label))
        return True


# ------------------------------------------------------------------ the weekly check, by plays

def test_new_releases_from_the_artists_you_play_most_come_first():
    w, picks, mb, n, clock = watch_setup()
    w.plex = FakePlex({"shane butler|old one": stat("Shane Butler", "Old One", plays=120),
                       "hammock|mysterium": stat("Hammock", "Mysterium", plays=4)})
    found = asyncio.run(w.run())
    assert [(p["artist"], p["album"]) for p in found] == [("Shane Butler", "Heavy Debt"), ("Hammock", "Undercurrents")]
    row = picks.issue(picks.issues()[0]["week"], "From your artists")[0]
    assert row["score"] == "120 plays" and "played them 120 times in Plex" in row["blurb"]


def test_without_plex_the_weekly_check_is_as_before():
    w, picks, mb, n, clock = watch_setup()
    found = asyncio.run(w.run())
    assert [p["album"] for p in found] == ["Undercurrents", "Heavy Debt"]


# ------------------------------------------------------------------ For you

class FakeArtists:
    def __init__(self, pages):
        self.pages = pages

    async def page(self, mbid, background=False):
        return self.pages[mbid]


def album(rg, title, artist, date, type_="Album", studio=True):
    return {"id": rg, "title": title, "artist": artist, "date": date, "year": date[:4], "type": type_,
            "studio": studio}


def for_you_setup(similar):
    w, picks, mb, n, clock = watch_setup()
    db = w.c
    db.execute("INSERT INTO watch_artists(key, name, mbid, checked_at) VALUES('hammock','Hammock','ar-hammock',0)")
    db.execute("INSERT INTO watch_artists(key, name, mbid, checked_at) VALUES('shanebutler','Shane Butler','ar-sb',0)")
    plex = FakePlex({"hammock|mysterium": stat("Hammock", "Mysterium", plays=300),
                     "shane butler|old one": stat("Shane Butler", "Old One", plays=2, rating=10)})
    artists = FakeArtists({
        "ar-leaf": {"albums": [album("rg-live", "Live", "The Album Leaf", "2024-01-01", "Album + Live", False),
                               album("rg-leaf", "Future Falling", "The Album Leaf", "2023-03-01")]},
        "ar-mogwai": {"albums": [album("rg-mog", "The Bad Fire", "Mogwai", "2025-01-24")]},
        "ar-sb": {"albums": [album("rg-asked", "Asked For", "Shane Butler", "2026-12-01"),
                             album("rg-sb2", "Second", "Shane Butler", "2022-01-01"),
                             album("rg-sb1", "First", "Shane Butler", "2020-01-01"),
                             album("rg-sb0", "Zeroth", "Shane Butler", "2018-01-01")]},
    })

    class Http:
        async def get(self, url, params=None):
            assert "labs.api.listenbrainz.org" in url
            return httpx.Response(200, json=similar.get(params["artist_mbids"], []),
                                  request=httpx.Request("GET", url))

    s = Suggester(_DB(w.c), None, w.library, picks, _DB(w.c), n, plex, artists,
                  http=Http(), pause_s=0, clock=lambda: clock[0])
    return s, picks, n


class _DB:
    """The suggester and the jobs list share Watcher's database."""
    def __init__(self, c):
        self.c = c

    def jobs(self, limit=100):
        return [dict(r) for r in self.c.execute("SELECT * FROM jobs")]


def test_for_you_suggests_similar_artists_and_gaps_from_favourites():
    s, picks, n = for_you_setup({"ar-hammock": [
        {"artist_mbid": "ar-sb", "name": "Shane Butler"},          # in the library already: skipped
        {"artist_mbid": "ar-leaf", "name": "The Album Leaf"},
        {"artist_mbid": "ar-mogwai", "name": "Mogwai"}]})
    found = asyncio.run(s.run())
    assert [(p["artist"], p["album"]) for p in found] == [
        ("The Album Leaf", "Future Falling"),   # their latest studio album, not the live one
        ("Mogwai", "The Bad Fire"),
        ("Shane Butler", "Second"),             # rated 5 stars, owns 1: the gaps, not the one already asked for
        ("Shane Butler", "First")]
    assert found[0]["outlet"] == "Because you play Hammock" and found[0]["score"] == "300 plays"
    assert found[0]["blurb"] == "ListenBrainz listeners pair The Album Leaf with Hammock. This is their latest album."
    assert found[2]["blurb"] == "You rate Shane Butler ★★★★★ in Plex, and have 1 of their 4 studio albums."
    rows = picks.issue(picks.issues()[0]["week"], FOR_YOU)
    assert rows[0]["outlet"] == "Because you play Hammock"
    assert n.sent[0][0] == "For you: 4 albums to try" and n.sent[0][3] == "new_picks"
    assert not s.due()
    again = asyncio.run(s.run())  # never the same suggestion twice: the next gap instead
    assert [(p['artist'], p['album']) for p in again] == [('Shane Butler', 'Zeroth')]


def test_stars():
    assert (stars(10), stars(8), stars(7), stars(1)) == ("★★★★★", "★★★★", "★★★★", "★")


# ------------------------------------------------------------------ the From Crate shelf

def test_each_filed_album_goes_on_the_shelf_with_where_it_came_from():
    db = D.DB(":memory:")
    plex = FakePlex({"hammock|old": stat("Hammock", "Old", key="77")})
    checks = PlexChecks(db, plex, FakeNotifier(), shelf=True)
    jid = db.create_job("Hammock", "Mysterium")
    db.update_job(jid, origin="picks")
    assert asyncio.run(checks.shelve(jid, "55")) is True
    assert plex.tagged == [("55", SHELF, "Crate: Picks")]
    assert asyncio.run(checks.shelve(jid, "55")) is False  # once
    assert any("From Crate" in e["message"] for e in db.events(jid))
    # albums filed before 0.10, found by name
    old = db.create_job("Hammock", "Old")
    db.update_job(old, status=D.IMPORTED)
    gone = db.create_job("Hammock", "Not In Plex")
    db.update_job(gone, status=D.IMPORTED)
    assert asyncio.run(checks.backfill_shelf(pause_s=0)) == 1
    assert plex.tagged[-1] == ("77", SHELF, "Crate")
    assert db.job(gone)["shelved"] == 0 and asyncio.run(checks.backfill_shelf(pause_s=0)) == 0
    assert shelf_label("new release") == "Crate: New release"


def test_the_shelf_can_be_turned_off():
    db = D.DB(":memory:")
    plex = FakePlex({})
    jid = db.create_job("A", "B")
    assert asyncio.run(PlexChecks(db, plex, None, shelf=False).shelve(jid, "1")) is False and plex.tagged == []


def test_plex_tagging_keeps_the_albums_own_tags():
    seen = []

    def handler(request: httpx.Request):
        seen.append((request.method, request.url.path, dict(request.url.params)))
        if request.url.path == "/library/sections":
            return httpx.Response(200, json={"MediaContainer": {"Directory": [
                {"key": "3", "type": "artist", "Location": [{"path": "/Volumes/LaCie/Music"}]}]}})
        if request.url.path == "/library/metadata/55":
            return httpx.Response(200, json={"MediaContainer": {"Metadata": [
                {"Collection": [{"tag": "Ambient"}], "Label": [{"tag": "Crate"}]}]}})
        return httpx.Response(200)

    p = Plex("http://plex:32400", "tok", "/music", "/Volumes/LaCie/Music",
             client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    assert asyncio.run(p.add_tags("55", collection=SHELF, label="Crate")) is True
    method, path, params = seen[-1]
    assert method == "PUT" and path == "/library/sections/3/all"
    assert params == {"type": "9", "id": "55", "collection[0].tag.tag": "Ambient", "collection[1].tag.tag": SHELF}


# ------------------------------------------------------------------ never played

def test_albums_fetched_a_while_ago_and_never_played():
    db = D.DB(":memory:")
    now = [1_800_000_000.0]
    db.clock = lambda: now[0] - 40 * 86400
    old_unplayed = db.create_job("Hammock", "Mysterium")
    old_played = db.create_job("Mogwai", "Hardcore")
    not_in_plex = db.create_job("Nobody", "Nothing")
    for j in (old_unplayed, old_played, not_in_plex):
        db.update_job(j, status=D.IMPORTED)
    db.update_job(old_unplayed, origin="picks")
    db.clock = lambda: now[0] - 5 * 86400
    recent = db.create_job("Hammock", "Recent")
    db.update_job(recent, status=D.IMPORTED)
    plex = FakePlex({"hammock|mysterium": stat("Hammock", "Mysterium"),
                     "mogwai|hardcore": stat("Mogwai", "Hardcore", plays=3),
                     "hammock|recent": stat("Hammock", "Recent")})
    n = FakeNotifier()
    up = Upgrades(db, None, None, plex, clock=lambda: now[0], notifier=n)
    got = asyncio.run(up.unplayed())
    assert [(a["artist"], a["album"], a["origin"]) for a in got["albums"]] == [("Hammock", "Mysterium", "picks")]
    assert asyncio.run(up.notify_unplayed()) is False and n.sent == []  # the first month starts now
    now[0] += 31 * 86400
    assert asyncio.run(up.notify_unplayed()) is True
    title, body, click, kind, extra = n.sent[0]
    assert kind == "unplayed" and title == "Fetched but never played: 2 albums" and "Mysterium" in body
    assert asyncio.run(up.notify_unplayed()) is False  # once a month


# ------------------------------------------------------------------ search fallback

class BrokenMB:
    async def search(self, *a, **kw):
        raise httpx.ConnectError("busy")


class EmptyMB:
    async def search(self, *a, **kw):
        return []


class FakeCatalogs:
    async def search(self, q, limit=20):
        return [{"id": "deezer:1", "title": "Loosies", "artist": "Kool", "year": None, "date": None, "type": "Album",
                 "cover_url": None, "source": "deezer"},
                {"id": "itunes:2", "title": "A Single", "artist": "Kool", "year": "2026", "date": "2026-01-01",
                 "type": "Single", "cover_url": None, "source": "itunes"}]


def test_search_falls_back_to_deezer_and_apple_music():
    for mb in (BrokenMB(), EmptyMB()):
        s = Settings(db_path=":memory:", api_token="t")
        w = Worker(s, D.DB(":memory:"), None, mb, None, None)
        w.catalogs = FakeCatalogs()
        with TestClient(create_app(s, worker=w, start_worker=False)) as c:
            h = {"Authorization": "Bearer t"}
            r = c.get("/search?q=kool loosies", headers=h).json()
            assert [(a["id"], a["source"]) for a in r] == [("deezer:1", "deezer"), ("itunes:2", "itunes")]
            assert [a["id"] for a in c.get("/search?q=kool&type=album", headers=h).json()] == ["deezer:1"]


def test_search_says_so_when_nothing_answers():
    class NoCatalogs:
        async def search(self, q, limit=20):
            return []
    s = Settings(db_path=":memory:", api_token="t")
    w = Worker(s, D.DB(":memory:"), None, BrokenMB(), None, None)
    w.catalogs = NoCatalogs()
    with TestClient(create_app(s, worker=w, start_worker=False)) as c:
        assert c.get("/search?q=anything", headers={"Authorization": "Bearer t"}).status_code == 503


def test_requests_remember_where_they_came_from():
    s = Settings(db_path=":memory:", api_token="t")
    w = Worker(s, D.DB(":memory:"), None, EmptyMB(), None, None)
    w.catalogs = FakeCatalogs()
    with TestClient(create_app(s, worker=w, start_worker=False)) as c:
        h = {"Authorization": "Bearer t"}
        a = c.post("/requests", headers=h, json={"artist": "A", "album": "B"}).json()
        b = c.post("/requests", headers=h, json={"artist": "C", "album": "D", "origin": "picks"}).json()
        x = c.post("/requests", headers=h, json={"artist": "E", "album": "F", "origin": "nonsense"}).json()
        assert [w.db.job(j["id"])["origin"] for j in (a, b, x)] == ["request", "picks", "request"]


def test_favourites_from_tracks_you_rate_highly():
    s, picks, n = for_you_setup({})
    s.plex.stats["shane butler|old one"]["rating"] = None  # no album ratings: four 5-star tracks instead
    s.plex.loved = {"shanebutler": {"name": "Shane Butler", "tracks": 4}, "hammock": {"name": "Hammock", "tracks": 1}}
    found = asyncio.run(s.run())
    assert [(p["artist"], p["album"]) for p in found] == [("Shane Butler", "Second"), ("Shane Butler", "First")]
    assert found[0]["score"] == "4 loved tracks"
    assert found[0]["blurb"] == ("You've given 4 of Shane Butler's tracks 4 or 5 stars in Plex, and have 1 of their "
                                 "4 studio albums.")


def test_artists_similar_to_several_favourites_come_first():
    s, picks, n = for_you_setup({
        "ar-hammock": [{"artist_mbid": "ar-leaf", "name": "The Album Leaf", "score": 900},
                       {"artist_mbid": "ar-mogwai", "name": "Mogwai", "score": 300}],
        "ar-sb": [{"artist_mbid": "ar-mogwai", "name": "Mogwai", "score": 50}]})
    s.plex.loved = {"shanebutler": {"name": "Shane Butler", "tracks": 3}}
    found = asyncio.run(s.run())
    assert (found[0]["artist"], found[0]["outlet"]) == ("Mogwai", "Like 2 artists you play")
    assert "pair Mogwai with Shane Butler and Hammock" in found[0]["blurb"]
    assert found[1]["artist"] == "The Album Leaf"
