"""New releases from your artists: weekly, into Picks, never the same suggestion twice."""

import asyncio

from crate_server import db as D
from crate_server.library import Library
from crate_server.picks import Picks
from crate_server.watch import TITLE, Watcher

NOW = 1_796_000_000.0  # 30 Nov 2026


class FakeMB:
    def __init__(self):
        self.calls = []

    async def artist_of_release_group(self, rg):
        self.calls.append(("rg", rg))
        return {"id": "ar-hammock", "name": "Hammock"} if rg == "rg-moonrise" else None

    async def find_artist(self, name):
        self.calls.append(("find", name))
        return {"id": "ar-butler", "name": "Shane Butler"} if name == "Shane Butler" else None

    async def new_release_groups(self, arid, date_from, date_to):
        self.calls.append(("new", arid, date_from, date_to))
        return {"ar-hammock": [
            {"id": "rg-new", "title": "Undercurrents", "artist": "Hammock", "type": "Album", "date": "2027-02-01"},
            {"id": "rg-single", "title": "A Single", "artist": "Hammock", "type": "Single", "date": "2026-12-01"},
            {"id": "rg-moonrise", "title": "A Moonrise Was the Second Coming", "artist": "Hammock", "type": "Album",
             "date": "2026-11-01"}],
            "ar-butler": [
            {"id": "rg-debt", "title": "Heavy Debt", "artist": "Shane Butler", "type": "EP", "date": "2026-11-20"},
            {"id": "rg-asked", "title": "Asked For", "artist": "Shane Butler", "type": "Album", "date": "2026-12-01"}],
        }.get(arid, [])


class FakeNotifier:
    def __init__(self):
        self.sent = []

    async def send(self, title, message, tags=None, click=None, priority=3, *, kind=None, job=None, extra=None):
        self.sent.append((title, message, click, kind, extra))
        return "push"


def setup():
    db = D.DB(":memory:")
    lib = Library(db, "/nowhere", 24)
    for path, artist, album, rg in [("/m/1", "Hammock", "A Moonrise Was the Second Coming", "rg-moonrise"),
                                     ("/m/2", "Hammock", "Mysterium", None),
                                     ("/m/3", "Shane Butler", "Old One", None),
                                     ("/m/4", "Various Artists", "Comp", None),
                                     ("/m/5", "Nobody Known", "X", None)]:
        db.c.execute("INSERT INTO library(path, mtime, artist, album, rg_mbid, scanned_at, has_audio) "
                     "VALUES(?,0,?,?,?,0,1)", (path, artist, album, rg))
    db.create_job("Shane Butler", "Asked For")
    clock = [NOW]
    picks = Picks(db, clock=lambda: clock[0])
    mb, n = FakeMB(), FakeNotifier()
    w = Watcher(db, mb, lib, picks, db, n, pause_s=0, clock=lambda: clock[0])
    return w, picks, mb, n, clock


def test_new_albums_by_library_artists_become_an_issue_with_a_notification():
    w, picks, mb, n, clock = setup()
    assert w.due()
    found = asyncio.run(w.run())
    assert [(p["artist"], p["album"]) for p in found] == [("Hammock", "Undercurrents"), ("Shane Butler", "Heavy Debt")]
    issue = picks.issues()[0]
    assert (issue["title"], issue["count"]) == (TITLE, 2)
    rows = picks.issue(issue["week"], TITLE)
    assert rows[0]["rg_mbid"] == "rg-new" and "2 of their albums" in rows[0]["blurb"]
    # the artist's tagged album found them; Butler by name; Various Artists skipped
    assert ("rg", "rg-moonrise") in mb.calls and ("find", "Shane Butler") in mb.calls
    assert not any(c[0] == "find" and c[1] == "Various Artists" for c in mb.calls)
    new = [c for c in mb.calls if c[0] == "new"]
    assert new[0][2:] == ("2026-10-19", "2027-06-01")  # six weeks back, six months ahead
    title, body, click, kind, extra = n.sent[0]
    assert title == "New from your artists: 2 albums" and kind == "new_picks"
    assert click == extra["url"] == f"crate://picks?week={issue['week']}&title=From%20your%20artists"
    assert not w.due()


def test_it_runs_weekly_remembers_artists_and_never_repeats_a_pick():
    w, picks, mb, n, clock = setup()
    asyncio.run(w.run())
    hidden = picks.issue(picks.issues()[0]["week"], TITLE)[0]
    picks.hide(hidden["id"])
    clock[0] += 7 * 86400
    assert w.due()
    mb.calls.clear()
    assert asyncio.run(w.run()) == []
    assert not any(c[0] in ("rg", "find") and c[1] != "Nobody Known" for c in mb.calls)  # artist IDs remembered
    assert len(n.sent) == 1  # nothing new: no notification
    assert w.status()["last_found"] == 0


def test_one_artist_failing_doesnt_stop_the_rest():
    w, picks, mb, n, clock = setup()

    async def boom(arid, a, b):
        if arid == "ar-hammock":
            raise RuntimeError("503")
        return await FakeMB.new_release_groups(mb, arid, a, b)
    mb.new_release_groups = boom
    found = asyncio.run(w.run())
    assert [p["album"] for p in found] == ["Heavy Debt"]
