"""End-to-end runs of the worker against a simulated slskd and MusicBrainz."""

import asyncio
import os
from pathlib import Path

from crate_server import db as D
from crate_server.config import Settings
from crate_server.matching import Release, Track, split_path
from crate_server.worker import Worker

TITLES = ["One", "Two", "Three", "Four"]


class Clock:
    def __init__(self):
        self.t = 1_000_000.0

    def __call__(self):
        return self.t


class FakeMB:
    async def find_release_group(self, artist, album):
        return {"id": "rg1", "title": album, "artist": artist}

    async def releases(self, rg_id, artist):
        return [Release(id="rel1", title="Album", artist=artist, date="2020", tracks=[
            Track(pos=i + 1, disc=1, number=i + 1, title=t, length_ms=200_000, recording_id=f"r{i}")
            for i, t in enumerate(TITLES)])]


class FakeSlskd:
    """Each peer has a behaviour: 'ok', 'queued' (never starts), 'stall' (stops half way),
    'missing:N' (folder lacks track N), 'bad:N' (sends a file that fails checks)."""

    def __init__(self, download_dir, peers):
        self.dir, self.peers = Path(download_dir), peers
        self.transfers = {}  # username -> {filename: transfer}
        self.cancelled = []

    async def search(self, text, timeout_s):
        out = []
        for user, behaviour in self.peers.items():
            files = []
            for i, t in enumerate(TITLES):
                if behaviour == f"missing:{i+1}":
                    continue
                files.append({"filename": f"@@music\\{user}\\Artist - Album\\0{i+1} - {t}.flac",
                              "size": 5000, "extension": "flac", "length": 200})
            out.append({"username": user, "hasFreeUploadSlot": True, "queueLength": 0,
                        "uploadSpeed": {"a": 3e6, "b": 2e6, "c": 1e6, "d": 5e5}.get(user, 1e5), "files": files})
        return out

    async def enqueue(self, username, files):
        mine = self.transfers.setdefault(username, {})
        for fn, size in files:
            mine[fn] = {
                "id": f"{username}-{len(mine)}", "filename": fn, "size": size,
                "state": "Queued, Remotely", "bytesTransferred": 0}

    def advance(self):
        """Simulate one poll interval of network activity."""
        for user, ts in self.transfers.items():
            behaviour = self.peers[user]
            for t in ts.values():
                if t["state"].startswith("Completed"):
                    continue
                if behaviour == "queued":
                    continue
                if behaviour == "stall" and t["bytesTransferred"] >= 2000:
                    t["state"] = "InProgress"
                    continue
                t["state"] = "InProgress"
                t["bytesTransferred"] = min(t["size"], t["bytesTransferred"] + 2500)
                if t["bytesTransferred"] >= t["size"]:
                    t["state"] = "Completed, Succeeded"
                    parts = split_path(t["filename"])
                    p = self.dir / parts[-2] / parts[-1]
                    p.parent.mkdir(parents=True, exist_ok=True)
                    bad = behaviour.startswith("bad:") and parts[-1].startswith(f"0{behaviour[4:]}")
                    p.write_bytes(b"BAD" if bad else b"x" * t["size"])

    async def user_downloads(self, username):
        return list(self.transfers.get(username, {}).values())

    async def cancel(self, username, tid, remove=True):
        self.cancelled.append(tid)
        for t in self.transfers.get(username, {}).values():
            if t["id"] == tid and not t["state"].startswith("Completed"):
                t["state"] = "Completed, Cancelled"


class FakeVerifier:
    async def verify(self, path, track):
        return (False, "decode errors") if Path(path).read_bytes() == b"BAD" else (True, "ok")


class FakeNotifier:
    def __init__(self):
        self.sent = []

    async def send(self, title, message, **kw):
        self.sent.append(title)
        self.kinds = getattr(self, "kinds", []) + [kw.get("kind")]


def make(tmp_path, peers):
    clock = Clock()
    s = Settings(slskd_download_dir=str(tmp_path / "dl"), import_dir=str(tmp_path / "lib"),
                 db_path=":memory:", queue_timeout_min=10, stall_timeout_min=3, poll_interval_s=5)
    db = D.DB(":memory:", clock=clock)
    slskd = FakeSlskd(tmp_path / "dl", peers)
    w = Worker(s, db, slskd, FakeMB(), FakeNotifier(), FakeVerifier(), clock=clock)
    return w, db, slskd, clock


def run(w, slskd, clock, minutes=60, step_s=30):
    async def go():
        for _ in range(int(minutes * 60 / step_s)):
            await w.tick()
            slskd.advance()
            clock.t += step_s
    asyncio.run(go())


def test_happy_path(tmp_path):
    w, db, slskd, clock = make(tmp_path, {"a": "ok"})
    jid = db.create_job("Artist", "Album")
    run(w, slskd, clock, minutes=5)
    job = db.job(jid)
    assert job["status"] == D.IMPORTED, [e["message"] for e in db.events(jid)]
    files = sorted(os.listdir(tmp_path / "lib" / "Artist" / "Album (2020)"))
    assert files == ["Artist - Album - 01 - One.flac", "Artist - Album - 02 - Two.flac",
                     "Artist - Album - 03 - Three.flac", "Artist - Album - 04 - Four.flac"]
    # the emptied download folder is tidied away
    assert not (tmp_path / "dl" / "Artist - Album").exists()


def test_falls_back_through_queued_stalled_and_bad_sources_then_fills_gap(tmp_path):
    # Ranked a, b, d, c. a never leaves their queue; b stalls; d sends a corrupt track 2;
    # c (which lacks track 4) only needs to supply track 2.
    w, db, slskd, clock = make(tmp_path, {"a": "queued", "b": "stall", "c": "missing:4", "d": "bad:2"})
    jid = db.create_job("Artist", "Album")
    run(w, slskd, clock, minutes=60)
    events = [e["message"] for e in db.events(jid)]
    assert db.job(jid)["status"] == D.IMPORTED, events
    sources = {d["track_pos"]: d["username"] for d in db.downloads(jid, status="done")}
    assert sources == {1: "d", 2: "c", 3: "d", 4: "d"}
    assert any("a: nothing arrived" in e for e in events)
    assert any("b: stalled" in e for e in events)
    assert any("d: track 2" in e and "failed checks" in e for e in events)
    assert any("1 missing track" in e for e in events)
    assert "a-0" in slskd.cancelled  # the stuck queue entry was cleaned up in slskd


def test_bad_file_only_rejects_that_track(tmp_path):
    w, db, slskd, clock = make(tmp_path, {"a": "bad:2", "c": "ok"})
    jid = db.create_job("Artist", "Album")
    run(w, slskd, clock, minutes=30)
    assert db.job(jid)["status"] == D.IMPORTED
    by_track = {d["track_pos"]: d["username"] for d in db.downloads(jid, status="done")}
    assert by_track == {1: "a", 2: "c", 3: "a", 4: "a"}


def test_schedules_retry_when_everything_fails(tmp_path):
    w, db, slskd, clock = make(tmp_path, {"a": "queued", "b": "queued"})
    jid = db.create_job("Artist", "Album")
    run(w, slskd, clock, minutes=30)
    job = db.job(jid)
    assert job["status"] == D.WAITING_RETRY
    assert job["round"] == 1
    assert job["next_attempt_at"] > clock.t
    assert [t for t in w.notifier.sent if not t.startswith("Downloading")][0].startswith("Still looking")

    # A new peer shows up before the next round; it should be tried before the two that failed
    slskd.peers["e"] = "ok"
    run(w, slskd, clock, minutes=75)  # the retry is due 1h after the first round ended
    assert db.job(jid)["status"] == D.IMPORTED
    assert {d["username"] for d in db.downloads(jid, status="done")} == {"e"}


def test_low_score_asks_for_manual_pick(tmp_path):
    w, db, slskd, clock = make(tmp_path, {"a": "ok"})
    w.s.auto_accept_score = 1.5
    jid = db.create_job("Artist", "Album")
    run(w, slskd, clock, minutes=2)
    assert db.job(jid)["status"] == D.NEEDS_ATTENTION
    cand = db.candidates(jid)[0]
    asyncio.run(w.pick(jid, cand["id"]))
    run(w, slskd, clock, minutes=5)
    assert db.job(jid)["status"] == D.IMPORTED


def test_waits_for_release_day(tmp_path):
    import json as _json
    w, db, slskd, clock = make(tmp_path, {"a": "ok"})
    jid = db.create_job("Artist", "Album")
    # MusicBrainz says it's out in 4 days
    out = clock.t + 4 * 86400
    rel_date = __import__("time").strftime("%Y-%m-%d", __import__("time").gmtime(out))
    orig = w.mb.find_release_group

    async def future_rg(artist, album):
        rg = await orig(artist, album)
        return {**rg, "date": rel_date}
    w.mb.find_release_group = future_rg
    run(w, slskd, clock, minutes=5)
    job = db.job(jid)
    assert job["status"] == D.NOT_RELEASED and job["reason"].startswith("Not out until")
    assert w.notifier.sent == ["Noted: Artist – Album"]
    clock.t = out + 60  # release day arrives
    run(w, slskd, clock, minutes=5)
    assert db.job(jid)["status"] == D.IMPORTED
    assert w.notifier.sent.count("Noted: Artist – Album") == 1
