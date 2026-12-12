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


def test_a_wrong_original_date_from_the_uploader_is_replaced(tmp_path):
    # Seen on MPTL Microplastics' Sod in Heaven (out 6 Feb 2026): 3 of 8 files carried ORIGINALDATE=2025-02-06,
    # so Plex showed the album as 2025.
    from mutagen.flac import FLAC
    from mutagen.id3 import ID3, TDOR, TYER
    from crate_server.matching import Release
    from crate_server.tagging import tag_file
    rel = Release(id="rel-1", title="Sod in Heaven", artist="MPTL Microplastics", date="2026-02-06",
                  tracks=[Track(pos=1, disc=1, number=1, title="One", length_ms=1000)])
    flac, mp3 = tmp_path / "t.flac", tmp_path / "t.mp3"
    for p in (flac, mp3):
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=d=1", str(p)], check=True)
    f = FLAC(flac)
    f["ORIGINALDATE"], f["ORIGINALYEAR"], f["YEAR"] = "2025-02-06", "2025", "2025"
    f.save()
    t = ID3()
    t.add(TDOR(encoding=3, text="2025-02-06"))
    t.add(TYER(encoding=3, text="2025"))
    t.save(mp3)
    for p in (flac, mp3):
        tag_file(str(p), rel, rel.tracks[0], "rg-1", 1, 1, first_release="2026-02-06")
    f = FLAC(flac)
    assert f["DATE"] == ["2026-02-06"] and f["YEAR"] == ["2026"]
    assert f["ORIGINALDATE"] == ["2026-02-06"] and f["ORIGINALYEAR"] == ["2026"]
    t = ID3(mp3)
    assert str(t["TDOR"]) == "2026-02-06" and not t.getall("TYER")

    # A reissue keeps the album's first release as its original date.
    re = Release(id="rel-2", title="Old", artist="A", date="2019-03-01",
                 tracks=[Track(pos=1, disc=1, number=1, title="One", length_ms=1000)])
    tag_file(str(flac), re, re.tracks[0], "rg-2", 1, 1, first_release="1999-10-04")
    f = FLAC(flac)
    assert f["DATE"] == ["2019-03-01"] and f["ORIGINALDATE"] == ["1999-10-04"] and f["ORIGINALYEAR"] == ["1999"]


def _mb_with(queries):
    from crate_server.musicbrainz import MusicBrainz

    def handler(req: httpx.Request):
        queries.append(req.url.params["query"])
        rgs = [
            {"id": "a", "title": "Universalis", "first-release-date": "2017-09-22", "primary-type": "Album",
             "artist-credit": [{"name": "Hammock", "artist": {"name": "Hammock"}}]},
            {"id": "b", "title": "Live in Nashville", "first-release-date": "2019", "primary-type": "Album",
             "secondary-types": ["Live"], "artist-credit": [{"name": "Hammock", "artist": {"name": "Hammock"}}]},
        ]
        return httpx.Response(200, json={"release-groups": rgs})

    mb = MusicBrainz("https://mb.test/ws/2", "test",
                     client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    mb._last = -10.0
    return mb


def test_search_filters_build_the_musicbrainz_query():
    queries = []
    mb = _mb_with(queries)
    out = asyncio.run(mb.search("hammock", field="artist", types=["album", "ep", "bogus"],
                                year_from=2015, year_to=2020, studio_only=True))
    assert queries == ['artist:"hammock" AND firstreleasedate:[2015 TO 2020-12-31] AND primarytype:(album OR ep)']
    assert [r["id"] for r in out] == ["a"]  # the live album is dropped

    queries.clear()
    asyncio.run(mb.search("hammock 2026"))  # a year in the text filters by that year
    assert queries[0] == 'artist:"hammock" AND firstreleasedate:[2026 TO 2026-12-31]'
    assert queries[1] == "(hammock) AND firstreleasedate:[2026 TO 2026-12-31]"

    queries.clear()
    asyncio.run(mb.search("1989", field="album", year_from=2014))  # explicit years keep "1989" as text
    assert queries == ['releasegroup:"1989" AND firstreleasedate:[2014 TO *]']
