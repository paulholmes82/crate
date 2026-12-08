"""HTTP-level tests for the slskd client and the API, plus the real file checks."""

import asyncio
import json
import shutil
import subprocess

import httpx
import pytest
from fastapi.testclient import TestClient

from crate_server import db as D
from crate_server.api import create_app
from crate_server.config import Settings
from crate_server.matching import Track
from crate_server.slskd import Slskd
from crate_server.verify import Verifier
from crate_server.worker import Worker


def test_slskd_search_and_downloads():
    calls = []

    def handler(req: httpx.Request):
        calls.append((req.method, req.url.path, req.headers.get("x-api-key")))
        if req.method == "POST" and req.url.path == "/api/v0/searches":
            assert json.loads(req.content)["searchText"] == "artist album"
            return httpx.Response(200, json={"id": "s1"})
        if req.url.path == "/api/v0/searches/s1" and req.method == "GET":
            return httpx.Response(200, json={"isComplete": True})
        if req.url.path == "/api/v0/searches/s1/responses":
            return httpx.Response(200, json=[{"username": "u", "files": []}])
        if req.url.raw_path == b"/api/v0/transfers/downloads/some%20user":
            return httpx.Response(200, json={"directories": [{"files": [{"id": "t1", "state": "InProgress"}]}]})
        return httpx.Response(204)

    c = Slskd("http://slskd:5030", "KEY", httpx.AsyncClient(transport=httpx.MockTransport(handler)))

    async def go():
        assert await c.search("artist album", 1) == [{"username": "u", "files": []}]
        assert (await c.user_downloads("some user"))[0]["id"] == "t1"
    asyncio.run(go())
    assert all(k == "KEY" for _, _, k in calls)
    assert ("DELETE", "/api/v0/searches/s1", "KEY") in calls


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
def test_verifier_checks_length_and_corruption(tmp_path):
    good = tmp_path / "good.flac"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=d=10", str(good)], check=True)
    broken = tmp_path / "broken.flac"
    broken.write_bytes(good.read_bytes()[: good.stat().st_size // 2])
    v = Verifier(duration_tolerance_s=3)
    t = Track(pos=1, disc=1, number=1, title="x", length_ms=10_000)
    assert asyncio.run(v.verify(str(good), t)) == (True, "ok")
    ok, why = asyncio.run(v.verify(str(good), Track(pos=1, disc=1, number=1, title="x", length_ms=60_000)))
    assert not ok and "length" in why
    assert not asyncio.run(v.verify(str(broken), t))[0]


def test_api_create_dedupe_and_auth(tmp_path):
    s = Settings(db_path=":memory:", api_token="secret")
    w = Worker(s, D.DB(":memory:"), None, None, None, None)
    with TestClient(create_app(s, worker=w, start_worker=False)) as client:
        assert client.post("/requests", json={"artist": "A", "album": "B"}).status_code == 401
        h = {"Authorization": "Bearer secret"}
        r = client.post("/requests", json={"artist": "A", "album": "B"}, headers=h)
        assert r.status_code == 201 and r.json()["status"] == "queued"
        assert client.get("/add?artist=a&album=b&token=secret").text.startswith("Already requested")
        detail = client.get(f"/requests/{r.json()['id']}", headers=h).json()
        assert detail["events"][0]["message"].startswith("requested")
        assert len(client.get("/requests", headers=h).json()) == 1


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
def test_tagging_writes_musicbrainz_fields(tmp_path):
    from mutagen.flac import FLAC
    from mutagen.id3 import ID3
    from crate_server.matching import Release
    from crate_server.tagging import tag_file
    rel = Release(id="rel-1", title="Album", artist="Artist", date="2020-05-01",
                  tracks=[Track(pos=1, disc=1, number=1, title="One", length_ms=1000, recording_id="rec-1")])
    for ext in ("flac", "mp3"):
        p = tmp_path / f"t.{ext}"
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=d=1", str(p)], check=True)
        tag_file(str(p), rel, rel.tracks[0], "rg-1", 1, 1)
    f = FLAC(tmp_path / "t.flac")
    assert f["ALBUM"] == ["Album"] and f["TITLE"] == ["One"] and f["MUSICBRAINZ_TRACKID"] == ["rec-1"]
    assert f["ARTIST"] == ["Artist"] and f["MUSICBRAINZ_RELEASEGROUPID"] == ["rg-1"]
    t = ID3(tmp_path / "t.mp3")
    assert str(t["TALB"]) == "Album" and str(t["TRCK"]) == "1/1"
    assert t.getall("UFID")[0].data == b"rec-1"
