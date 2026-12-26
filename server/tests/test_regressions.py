"""Bugs found in the December 2026 review, each with the way it went wrong."""

import asyncio
import shutil

import httpx
import pytest
from fastapi.testclient import TestClient

from crate_server import db as D
from crate_server import worker as worker_mod
from crate_server.api import create_app
from crate_server.config import Settings
from crate_server.musicbrainz import MusicBrainz
from crate_server.worker import Worker

from .test_worker import make, run


# ------------------------------------------------------------------ a cancelled request stays cancelled

@pytest.mark.parametrize("cancel_during", ["find_release_group", "search", "enqueue", "user_downloads"])
def test_cancelling_while_crate_is_busy_with_the_request_sticks(tmp_path, cancel_during):
    """Cancel arrives while the worker waits for MusicBrainz or slskd; the worker then carried on regardless."""
    w, db, slskd, clock = make(tmp_path, {"a": "ok", "b": "ok"})
    jid = db.create_job("Artist", "Album")
    target = w.mb if cancel_during == "find_release_group" else slskd
    real, done = getattr(target, cancel_during), []

    async def and_cancel(*a, **kw):
        out = await real(*a, **kw)
        if not done:
            done.append(True)
            await w.cancel(jid)
        return out
    setattr(target, cancel_during, and_cancel)
    run(w, slskd, clock, minutes=10)
    assert done
    assert db.job(jid)["status"] == D.CANCELLED, [e["message"] for e in db.events(jid)]
    assert not db.downloads(jid, status="active")
    assert not (tmp_path / "lib").exists()


def test_an_error_after_cancelling_doesnt_requeue_it(tmp_path):
    w, db, slskd, clock = make(tmp_path, {"a": "ok"})
    jid = db.create_job("Artist", "Album")

    async def cancelled_then_down(*a):
        await w.cancel(jid)
        raise httpx.ConnectError("down")
    slskd.search = cancelled_then_down
    run(w, slskd, clock, minutes=1)
    assert db.job(jid)["status"] == D.CANCELLED


def test_a_cancelled_request_can_still_be_retried(tmp_path):
    w, db, slskd, clock = make(tmp_path, {"a": "ok"})
    jid = db.create_job("Artist", "Album")
    asyncio.run(w.cancel(jid))
    db.update_job(jid, status=D.QUEUED, next_attempt_at=None)  # what POST /requests/{id}/retry does
    run(w, slskd, clock, minutes=5)
    assert db.job(jid)["status"] == D.IMPORTED


# ------------------------------------------------------------------ finding and filing files

def test_a_file_with_brackets_in_its_name_is_found_anywhere(tmp_path):
    """slskd put it in another folder; [ ] in the name were read as a wildcard set."""
    w, *_ = make(tmp_path, {})
    f = tmp_path / "dl" / "renamed" / "01 - One [2011 Remaster].flac"
    f.parent.mkdir(parents=True)
    f.write_bytes(b"x" * 10)
    assert w.locate("@@m\\Album\\01 - One [2011 Remaster].flac", 10) == str(f)


def test_an_upgrade_that_stops_part_way_keeps_the_tracks_already_filed(tmp_path, monkeypatch):
    """The new copy goes in a folder of the same name. When filing was tried again, the half-filed new copy was
    taken for the old one and moved aside, and the album was then called complete without those tracks."""
    w, db, slskd, clock = make(tmp_path, {"a": "ok"})
    dest = tmp_path / "lib" / "Artist" / "Album (2020)"
    dest.mkdir(parents=True)
    (dest / "old.mp3").write_bytes(b"old")
    jid = db.create_job("Artist", "Album")
    db.update_job(jid, upgrade_of=str(dest))
    real_move, moves = shutil.move, []

    def move_failing_once(src, dst):
        if str(dst).endswith(".flac"):
            moves.append(dst)
            if len(moves) == 3:
                raise OSError("drive hiccup")
        return real_move(src, dst)
    monkeypatch.setattr(worker_mod.shutil, "move", move_failing_once)
    run(w, slskd, clock, minutes=10)
    assert db.job(jid)["status"] == D.IMPORTED
    assert len(list(dest.glob("*.flac"))) == 4
    assert [p.name for p in (tmp_path / "lib" / ".crate-replaced").rglob("*") if p.is_file()] == ["old.mp3"]


# ------------------------------------------------------------------ asking for albums

def test_the_same_album_by_id_alone_is_only_requested_once():
    s = Settings(db_path=":memory:", api_token="t")
    w = Worker(s, D.DB(":memory:"), None, None, None, None)
    with TestClient(create_app(s, worker=w, start_worker=False)) as c:
        h = {"Authorization": "Bearer t"}
        first = c.post("/requests", headers=h, json={"release_group_mbid": "rg-1"}).json()
        assert c.post("/requests", headers=h, json={"release_group_mbid": "rg-1"}).json()["id"] == first["id"]
        # The same album under the name another screen has for it
        again = c.post("/requests", headers=h, json={"release_group_mbid": "rg-1", "artist": "A", "album": "B"}).json()
        assert again["id"] == first["id"]
        w.db.update_job(first["id"], status=D.CANCELLED)
        assert c.post("/requests", headers=h, json={"release_group_mbid": "rg-1"}).json()["id"] != first["id"]


def test_quotes_in_a_title_dont_break_the_musicbrainz_search():
    queries = []

    def handler(req: httpx.Request):
        queries.append(req.url.params["query"])
        return httpx.Response(200, json={"release-groups": []})
    mb = MusicBrainz("https://mb.test/ws/2", "test", client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    asyncio.run(mb.find_release_group("David Bowie", '"Heroes"'))
    assert queries == [r'releasegroup:"\"Heroes\"" AND artist:"David Bowie"']
