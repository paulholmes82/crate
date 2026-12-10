"""When the drive misbehaves: vanished files are fetched again, errors back off, and a frozen drive only stalls
filing, never the app (2026-12-09: the LaCie froze and Crate stopped answering)."""

import asyncio
import shutil
import threading
import time
from pathlib import Path

from crate_server import db as D
from crate_server import worker as worker_mod

from .test_worker import make, run


def on_last_verify(w, action):
    """Runs `action(paths)` once every track has passed its checks, just before the album is filed."""
    real, seen = w.verifier.verify, {}

    async def verify(path, track):
        ok = await real(path, track)
        seen[track.pos] = Path(path)
        if len(seen) == 4 and not getattr(verify, "done", False):
            verify.done = True
            action(seen)
        return ok
    w.verifier.verify = verify


def test_a_file_that_vanished_before_filing_is_fetched_again(tmp_path):
    w, db, slskd, clock = make(tmp_path, {"a": "ok", "b": "ok"})
    on_last_verify(w, lambda paths: paths[1].unlink())
    jid = db.create_job("Artist", "Album")
    run(w, slskd, clock, minutes=10)
    events = [e["message"] for e in db.events(jid)]
    assert db.job(jid)["status"] == D.IMPORTED, events
    assert any("disappeared before they could be filed" in e for e in events)
    assert not any(e.startswith("error:") for e in events)  # no error loop
    assert len(list((tmp_path / "lib" / "Artist" / "Album (2020)").glob("*.flac"))) == 4
    assert {d["track_pos"]: d["username"] for d in db.downloads(jid, status="done")}[1] == "b"


def test_an_album_filed_part_way_before_is_finished_not_refetched(tmp_path):
    w, db, slskd, clock = make(tmp_path, {"a": "ok"})
    dest = tmp_path / "lib" / "Artist" / "Album (2020)"

    def filed_already(paths):  # an earlier attempt moved track 1, then stopped
        dest.mkdir(parents=True)
        shutil.move(str(paths[1]), dest / "Artist - Album - 01 - One.flac")
    on_last_verify(w, filed_already)
    jid = db.create_job("Artist", "Album")
    run(w, slskd, clock, minutes=5)
    assert db.job(jid)["status"] == D.IMPORTED, [e["message"] for e in db.events(jid)]
    assert len(list(dest.glob("*.flac"))) == 4
    assert len(db.downloads(jid, status="failed")) == 0


def test_a_missing_downloads_folder_waits_and_backs_off_instead_of_dropping_everything(tmp_path):
    w, db, slskd, clock = make(tmp_path, {"a": "ok"})
    dl, away = tmp_path / "dl", tmp_path / "dl-unplugged"
    on_last_verify(w, lambda paths: dl.rename(away))
    jid = db.create_job("Artist", "Album")
    run(w, slskd, clock, minutes=5)  # 10 polls with the drive "unplugged"
    errors = [e["message"] for e in db.events(jid) if e["message"].startswith("error:")]
    assert 1 <= len(errors) <= 3 and "isn't available" in errors[0]  # backs off: not one per poll
    assert len(db.downloads(jid, status="done")) == 4  # nothing counted as lost
    away.rename(dl)  # plugged back in
    run(w, slskd, clock, minutes=20)
    assert db.job(jid)["status"] == D.IMPORTED, [e["message"] for e in db.events(jid)]


def test_a_frozen_drive_doesnt_stop_the_server_answering(tmp_path, monkeypatch):
    w, db, slskd, clock = make(tmp_path, {"a": "ok"})
    thawed, moving = threading.Event(), threading.Event()
    real_move = shutil.move

    def frozen_move(*a, **kw):
        moving.set()
        thawed.wait(10)  # the drive doesn't answer
        return real_move(*a, **kw)
    monkeypatch.setattr(worker_mod.shutil, "move", frozen_move)
    jid = db.create_job("Artist", "Album")

    async def worker_loop():
        while db.job(jid)["status"] != D.IMPORTED:
            await w.tick()
            slskd.advance()
            clock.t += 30

    async def main():
        loop = asyncio.create_task(worker_loop())
        started = time.monotonic()
        while not moving.is_set():  # until filing reaches the frozen drive
            assert time.monotonic() - started < 5
            await asyncio.sleep(0.01)
        beats = 0
        for _ in range(20):  # meanwhile the app keeps being served
            await asyncio.sleep(0.01)
            beats += 1
        assert db.job(jid)["status"] != D.IMPORTED  # still waiting for the drive
        thawed.set()
        await asyncio.wait_for(loop, 5)
        return beats

    assert asyncio.run(main()) == 20
    assert db.job(jid)["status"] == D.IMPORTED, [e["message"] for e in db.events(jid)]
