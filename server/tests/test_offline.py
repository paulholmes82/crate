"""The house internet goes down: slskd keeps running but loses Soulseek. Searches then find nothing and downloads
stop moving, through no fault of the album or the peers, so none of that may use up a request's tries."""

from crate_server import db as D

from .test_worker import FakeSlskd, make, run


class FlakySlskd(FakeSlskd):
    """A FakeSlskd whose Soulseek connection can drop: searches find nothing and transfers stop while it's down."""

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.online = True
        self.searches = 0

    async def connected(self):
        return self.online

    async def search(self, text, timeout_s):
        self.searches += 1
        return await super().search(text, timeout_s) if self.online else []

    def advance(self):
        if self.online:
            super().advance()


def flaky(tmp_path, peers):
    w, db, _, clock = make(tmp_path, peers)
    w.slskd = slskd = FlakySlskd(tmp_path / "dl", peers)
    return w, db, slskd, clock


def test_no_searching_while_soulseek_is_offline_and_no_try_used(tmp_path):
    w, db, slskd, clock = flaky(tmp_path, {"a": "ok"})
    slskd.online = False
    jid = db.create_job("Artist", "Album")
    run(w, slskd, clock, minutes=90)  # an hour and a half without internet
    job = db.job(jid)
    assert slskd.searches == 0
    assert job["round"] == 0 and job["status"] == D.QUEUED, [e["message"] for e in db.events(jid)]
    assert any("Soulseek is offline" in e["message"] for e in db.events(jid))
    slskd.online = True
    run(w, slskd, clock, minutes=10)
    assert db.job(jid)["status"] == D.IMPORTED, [e["message"] for e in db.events(jid)]


def test_a_search_cut_short_by_the_connection_dropping_doesnt_count(tmp_path):
    w, db, slskd, clock = flaky(tmp_path, {"a": "ok"})
    jid = db.create_job("Artist", "Album")
    orig = slskd.search

    async def drops_mid_search(text, timeout_s):
        slskd.online = False
        return await orig(text, timeout_s)

    slskd.search = drops_mid_search
    run(w, slskd, clock, minutes=1)
    job = db.job(jid)
    assert job["round"] == 0 and job["status"] == D.QUEUED, [e["message"] for e in db.events(jid)]
    assert not db.candidates(jid, 0)
    slskd.search, slskd.online = orig, True
    run(w, slskd, clock, minutes=10)
    assert db.job(jid)["status"] == D.IMPORTED, [e["message"] for e in db.events(jid)]


def test_downloads_survive_an_outage_longer_than_the_stall_timeout(tmp_path):
    w, db, slskd, clock = flaky(tmp_path, {"a": "ok"})
    jid = db.create_job("Artist", "Album")
    run(w, slskd, clock, minutes=0.5)  # searched, and the first bytes are arriving
    assert db.job(jid)["status"] == D.DOWNLOADING
    slskd.online = False
    run(w, slskd, clock, minutes=45)  # far past the 3-minute stall and 10-minute queue timeouts
    assert not any(c["status"] == "failed" for c in db.candidates(jid, 0)), [e["message"] for e in db.events(jid)]
    slskd.online = True
    run(w, slskd, clock, minutes=10)
    job = db.job(jid)
    assert job["status"] == D.IMPORTED and job["round"] == 0, [e["message"] for e in db.events(jid)]
    assert {d["username"] for d in db.downloads(jid, status="done")} == {"a"}


def test_slskd_without_a_connection_check_is_treated_as_online(tmp_path):
    # The plain fake (like an older slskd client) has no connected(): nothing changes.
    w, db, slskd, clock = make(tmp_path, {"a": "ok"})
    jid = db.create_job("Artist", "Album")
    run(w, slskd, clock, minutes=5)
    assert db.job(jid)["status"] == D.IMPORTED


def test_transfers_that_errored_because_the_connection_dropped_are_asked_for_again(tmp_path):
    w, db, slskd, clock = flaky(tmp_path, {"a": "ok"})
    jid = db.create_job("Artist", "Album")
    run(w, slskd, clock, minutes=0.5)
    assert db.job(jid)["status"] == D.DOWNLOADING
    slskd.online = False
    for ts in slskd.transfers.values():  # what slskd does to transfers when it loses Soulseek
        for t in ts.values():
            if not t["state"].startswith("Completed"):
                t["state"] = "Completed, Errored"
    run(w, slskd, clock, minutes=20)
    slskd.online = True
    run(w, slskd, clock, minutes=10)
    job = db.job(jid)
    events = [e["message"] for e in db.events(jid)]
    assert job["status"] == D.IMPORTED and job["round"] == 0, events
    assert not any(c["status"] == "failed" for c in db.candidates(jid, 0)), events
    assert any("asked a for it again" in e for e in events), events


def test_a_peer_that_keeps_erroring_after_the_outage_is_only_asked_once_more(tmp_path):
    w, db, slskd, clock = flaky(tmp_path, {"a": "ok", "b": "ok"})
    jid = db.create_job("Artist", "Album")
    run(w, slskd, clock, minutes=0.5)
    first = {d["username"] for d in db.downloads(jid, status="active")}
    slskd.online = False
    run(w, slskd, clock, minutes=5)
    slskd.online = True
    orig_advance = slskd.advance

    def first_peer_keeps_failing():
        orig_advance()
        for u in first:
            for t in slskd.transfers.get(u, {}).values():
                if not t["state"].startswith("Completed"):
                    t["state"] = "Completed, Errored"

    slskd.advance = first_peer_keeps_failing
    run(w, slskd, clock, minutes=15)
    events = [e["message"] for e in db.events(jid)]
    asked_again = [e for e in events if "asked" in e and "for it again" in e]
    assert len(asked_again) <= 4, events  # once per file, not every few seconds
    assert db.job(jid)["status"] == D.IMPORTED, events
