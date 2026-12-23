"""0.9 library upgrades: albums only as MP3, albums missing tracks, and upgrading them without losing anything."""

import asyncio
from pathlib import Path

from fastapi.testclient import TestClient

from crate_server import db as D
from crate_server.api import create_app
from crate_server.config import Settings
from crate_server.library import INDEX_VERSION, Library
from crate_server.upgrades import Upgrades, expected_tracks
from crate_server.worker import Worker


def album(root: Path, rel: str, n: int, ext: str = "flac", discs: int = 1) -> Path:
    folder = root / rel
    for d in range(1, discs + 1):
        where = folder / f"CD 0{d}" if discs > 1 else folder
        where.mkdir(parents=True, exist_ok=True)
        for i in range(1, n + 1):
            (where / f"{i:02d}.{ext}").write_bytes(b"x")
    return folder


def scanned(tmp_path) -> tuple[D.DB, Library, Path]:
    music = tmp_path / "music"
    album(music, "Hammock/Universalis (2017)", 10, "mp3")
    album(music, "Hammock/Mysterium (2017)", 7)
    album(music, "Interpol/Antics (2004)", 6, discs=2)
    db = D.DB(":memory:")
    lib = Library(db, str(music))
    asyncio.run(lib.scan())
    for path, rg in [("Hammock/Universalis (2017)", "rg-uni"), ("Hammock/Mysterium (2017)", "rg-mys"),
                     ("Interpol/Antics (2004)", "rg-antics")]:
        db.c.execute("UPDATE library SET rg_mbid=?, artist=?, album=? WHERE path=?",
                     (rg, path.split("/")[0], path.split("/")[1].split(" (")[0], str(music / path)))
    return db, lib, music


def test_the_index_records_each_albums_track_count_and_format(tmp_path):
    db, lib, music = scanned(tmp_path)
    by = {Path(r["path"]).name: r for r in db.c.execute("SELECT * FROM library")}
    assert (by["Universalis (2017)"]["tracks"], by["Universalis (2017)"]["fmt"], by["Universalis (2017)"]["lossless"]) \
        == (10, "mp3", 0)
    assert (by["Antics (2004)"]["tracks"], by["Antics (2004)"]["lossless"]) == (12, 1)  # both discs counted


def test_an_index_from_before_09_is_read_again_once(tmp_path):
    db, lib, music = scanned(tmp_path)
    assert lib._kv("library_index_version") == INDEX_VERSION
    assert asyncio.run(lib.scan())["read"] == 0  # nothing changed
    lib._set_kv("library_index_version", "1")
    assert asyncio.run(lib.scan())["read"] == 3  # the new columns get filled in


def test_an_old_index_is_read_again_at_start_up_even_if_a_scan_isnt_due(tmp_path):
    db, lib, music = scanned(tmp_path)
    lib._set_kv("library_index_version", "1")  # a recent scan, by an older version

    async def first_round():
        task = asyncio.create_task(lib.run_forever())
        for _ in range(100):
            await asyncio.sleep(0.01)
            if lib._kv("library_index_version") == INDEX_VERSION:
                break
        task.cancel()
    asyncio.run(first_round())
    assert lib._kv("library_index_version") == INDEX_VERSION


class FakeMB:
    def __init__(self, counts):
        self.counts, self.asked = counts, []

    async def release_track_counts(self, rg):
        self.asked.append(rg)
        return self.counts.get(rg, [])


class FakePlex:
    enabled = True

    async def album_stats(self):
        return {"hammock|universalis": {"plays": 40, "rating": None, "artist": "Hammock", "title": "Universalis",
                                        "key": "1", "added_at": 0},
                "interpol|antics": {"plays": 3, "rating": None, "artist": "Interpol", "title": "Antics", "key": "2",
                                    "added_at": 0}}

    async def album_plays(self):
        return {"hammock|universalis": 40, "interpol|antics": 3}


def test_expected_track_counts():
    assert expected_tracks([("Official", 12), ("Official", 10), ("Bootleg", 8)]) == 10
    assert expected_tracks([("", 9), ("Promotion", 11)]) == 9  # nothing official: any release
    assert expected_tracks([]) is None


def test_the_upgrades_list_most_played_first(tmp_path):
    db, lib, music = scanned(tmp_path)
    mb = FakeMB({"rg-mys": [("Official", 9), ("Official", 11)], "rg-uni": [("Official", 10)],
                 "rg-antics": [("Official", 12)]})
    up = Upgrades(db, mb, lib, FakePlex())
    assert asyncio.run(up.check_some()) == 3
    assert asyncio.run(up.check_some()) == 0  # not again for 90 days
    got = asyncio.run(up.list())
    assert [(a["album"], a["fmt"], a["plays"]) for a in got["lossy"]] == [("Universalis", "mp3", 40)]
    (inc,) = got["incomplete"]
    assert (inc["album"], inc["tracks"], inc["expected"], inc["missing"]) == ("Mysterium", 7, 9, 2)
    assert got["checked"] == 3 and got["to_check"] == 0


def test_asking_for_an_upgrade_makes_a_flac_only_request_once(tmp_path):
    db, lib, music = scanned(tmp_path)
    up = Upgrades(db, FakeMB({}), lib)
    path = str(music / "Hammock/Universalis (2017)")
    job, new = up.request(path, "flac")
    assert new and job["formats"] == "flac" and job["upgrade_of"] == path and job["rg_mbid"] == "rg-uni"
    again, new = up.request(path, "flac")
    assert not new and again["id"] == job["id"]
    gaps, _ = up.request(str(music / "Hammock/Mysterium (2017)"), "complete")
    assert gaps["formats"] == "flac"  # it's FLAC already: don't fill it with MP3s
    try:
        up.request(str(music / "Nobody/Nothing"), "flac")
        raise AssertionError("should refuse")
    except LookupError:
        pass


def test_an_upgrade_moves_the_old_copy_aside_and_only_takes_flac(tmp_path):
    from .test_worker import make, run

    w, db, slskd, clock = make(tmp_path, {"a": "ok"})
    lib = Library(db, str(tmp_path / "lib"))
    w.library = lib
    old = album(tmp_path / "lib", "Artist/Album (2020)", 3, "mp3")
    (old / "folder.jpg").write_bytes(b"jpg")
    asyncio.run(lib.scan())
    db.c.execute("UPDATE library SET artist='Artist', album='Album'")
    job, _ = Upgrades(db, FakeMB({}), lib).request(str(old), "flac")
    run(w, slskd, clock, minutes=5)
    assert db.job(job["id"])["status"] == D.IMPORTED, [e["message"] for e in db.events(job["id"])]
    kept = tmp_path / "lib" / ".crate-replaced" / "Artist" / "Album (2020)"
    assert sorted(p.name for p in kept.iterdir()) == ["01.mp3", "02.mp3", "03.mp3", "folder.jpg"]  # nothing lost
    new = tmp_path / "lib" / "Artist" / "Album (2020)"
    assert all(p.suffix == ".flac" for p in new.iterdir() if p.suffix in (".flac", ".mp3"))
    assert not any(p.suffix == ".mp3" for p in new.iterdir())
    assert any("moved the old copy to" in e["message"] for e in db.events(job["id"]))
    assert asyncio.run(lib.scan())["albums"] == 1  # .crate-replaced isn't part of the library


def test_an_flac_only_request_ignores_mp3_sources(tmp_path):
    from .test_worker import make

    w, db, slskd, clock = make(tmp_path, {"a": "ok"})
    jid = db.create_job("Artist", "Album")
    db.update_job(jid, formats="flac")
    assert w._formats(db.job(jid)) == ["flac"]
    db.update_job(jid, formats=None)
    assert w._formats(db.job(jid)) == w.s.format_prefs


def test_only_folders_inside_the_library_are_ever_moved(tmp_path):
    from .test_worker import make

    w, db, slskd, clock = make(tmp_path, {"a": "ok"})
    outside = album(tmp_path, "elsewhere/Album", 2)
    assert w._retire(outside) is None and outside.is_dir()


def test_whats_playing_offers_the_flac_when_the_library_has_an_mp3(tmp_path):
    db, lib, music = scanned(tmp_path)
    s = Settings(db_path=":memory:", api_token="t", import_dir=str(music))
    w = Worker(s, db, None, FakeMB({"rg-mys": [("Official", 9)]}), None, None)
    w.library = lib

    class Playing:
        enabled = True
        last_webhook_at = 0

        async def now_playing(self, art_size=240):
            def track(file):
                return {"id": file, "title": "t", "artist": "Hammock", "album": "a", "duration_ms": 1, "offset_ms": 0,
                        "state": "playing", "player": "M21", "player_id": "m21", "art": None, "file": file,
                        "codec": "mp3"}
            return [track(str(music / "Hammock/Universalis (2017)/01.mp3")),
                    track(str(music / "Hammock/Mysterium (2017)/01.flac")),
                    track(str(music / "Interpol/Antics (2004)/CD 02/01.flac")),
                    track("/somewhere/else.mp3")]

    w.plex = Playing()
    with TestClient(create_app(s, worker=w, start_worker=False)) as c:
        asyncio.run(w.upgrades.check_some())
        got = c.get("/nowplaying", headers={"Authorization": "Bearer t"}).json()["sessions"]
        assert [x["upgrade"] and x["upgrade"]["want"] for x in got] == ["flac", "complete", None, None]
        assert "file" not in got[0] and "codec" not in got[0]  # paths stay on the server
        r = c.post("/library/upgrade", headers={"Authorization": "Bearer t"},
                   json={"path": got[0]["upgrade"]["path"], "want": "flac"})
        assert r.status_code == 201 and r.json()["new"] is True
        again = c.get("/nowplaying", headers={"Authorization": "Bearer t"}).json()["sessions"][0]["upgrade"]
        assert again["request_status"] == "queued"
