"""The Sunday summary: what it says, when it's sent, and that it's only sent once."""

import asyncio
from datetime import datetime

from crate_server import db as D
from crate_server.picks import Picks
from crate_server.summary import Summary, last_sunday

from .test_watch import FakeNotifier


def t(s: str) -> float:
    return datetime.strptime(s, "%Y-%m-%d %H:%M").timestamp()


def setup(now="2026-12-27 18:01"):  # a Sunday
    clock = [t("2026-12-01 12:00")]
    db = D.DB(":memory:", clock=lambda: clock[0])
    picks = Picks(db, clock=lambda: clock[0])
    n = FakeNotifier()
    s = Summary(db, picks, n, clock=lambda: clock[0])

    def job(when, artist, album, status, note=None):
        clock[0] = t(when)
        j = db.create_job(artist, album)
        db.update_job(j, status=status)
        if note:
            db.log(j, note)
        clock[0] = t(now)
        return j
    clock[0] = t(now)
    return db, picks, n, s, clock, job


def test_when_it_is_due():
    assert last_sunday(t("2026-12-27 18:00")) == t("2026-12-27 18:00")
    assert last_sunday(t("2026-12-27 17:59")) == t("2026-12-20 18:00")
    assert last_sunday(t("2026-12-30 09:00")) == t("2026-12-27 18:00")
    assert last_sunday(t("2027-03-28 18:30")) == t("2027-03-28 18:00")  # the day the clocks change
    _, _, _, s, clock, _ = setup()
    for when, due in [("2026-12-27 17:55", False), ("2026-12-27 18:05", True), ("2026-12-28 09:00", True),
                      ("2026-12-28 18:05", False), ("2026-12-31 12:00", False)]:
        clock[0] = t(when)
        assert s.due() is due, when


def test_it_says_what_happened_this_week_once():
    db, picks, n, s, clock, job = setup()
    job("2026-12-22 10:00", "Hammock", "Mysterium", D.IMPORTED, "complete: 11 tracks filed in /music/x")
    old = job("2026-12-02 10:00", "Old", "Album", D.IMPORTED, "complete: 9 tracks filed in /music/y")
    db.update_job(old, shelved=1)  # put on the Plex shelf today: that isn't arriving
    job("2026-12-10 10:00", "Stuck", "One", D.NEEDS_ATTENTION)
    job("2026-12-24 10:00", "Lost", "Cause", D.FAILED)
    job("2026-12-03 10:00", "Long", "Gone", D.FAILED)
    job("2026-12-24 10:00", "Look", "Ing", D.WAITING_RETRY)
    job("2026-12-24 10:00", "Not", "Out", D.NOT_RELEASED)
    picks.add_week("2026-12-25", [{"artist": "P", "album": "Q"}, {"artist": "R", "album": "S"}])
    picks.hide(1)
    assert asyncio.run(s.send_if_due())
    (title, body, click, kind, extra), = n.sent
    assert title == "Your week: 1 new album" and kind == "weekly" and click == "crate://requests"
    assert body == ("Arrived: Hammock – Mysterium.\nNeeds you: Stuck – One.\nGave up on: Lost – Cause.\n"
                    "Still looking for 1 album.\n1 new pick to look at.")
    clock[0] += 600
    assert not asyncio.run(s.send_if_due()) and len(n.sent) == 1
    clock[0] = t("2027-01-03 18:02")
    asyncio.run(s.send_if_due())
    assert len(n.sent) == 2 and "Hammock" not in n.sent[1][1] and "Stuck" in n.sent[1][1]


def test_a_quiet_week_sends_nothing():
    db, picks, n, s, clock, job = setup()
    job("2026-12-10 10:00", "Look", "Ing", D.WAITING_RETRY)
    assert not asyncio.run(s.send_if_due()) and n.sent == []
