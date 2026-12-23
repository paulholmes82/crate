"""The library index: which albums are already in /music, for "In library" flags on search results."""

import asyncio
import os
import shutil
import subprocess

import pytest
from fastapi.testclient import TestClient
from mutagen.flac import FLAC
from mutagen.id3 import ID3, TALB, TPE1, TXXX
from mutagen.mp4 import MP4, MP4FreeForm

from crate_server import db as D
from crate_server.api import create_app
from crate_server.config import Settings
from crate_server.library import Library, norm
from crate_server.worker import Worker

needs_ffmpeg = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")


def test_names_are_normalised_for_matching():
    assert norm("Antics (Special Edition Disc 1)") == norm("Antics")
    assert norm("22‐20s") == norm("22-20s")              # a Unicode hyphen, as in a real folder name
    assert norm("The National") == norm("National, The") == norm("national")
    assert norm("Sigur Rós") == norm("Sigur Ros")
    assert norm("Simon & Garfunkel") == norm("Simon and Garfunkel")
    assert norm("Louden Up Now [Deluxe]") == norm("Louden Up Now")
    assert norm("Kid A CD 2") == norm("Kid A")
    assert norm("!!!") == "!!!"                          # a band named only in punctuation still matches
    assert norm("(I Can't Get No) Satisfaction") != ""


def audio(path, fmt="flac"):
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=d=0.2", "-y", str(path)], check=True)
    return path


def flac(path, **tags):
    audio(path)
    f = FLAC(path)
    for k, v in tags.items():
        f[k] = v
    f.save()


def library(tmp_path):
    music = tmp_path / "Music"
    # Tagged by Crate or Beets: has the release-group ID
    flac(music / "Hammock/The Second Coming Was a Moonrise (2026)/01.flac", ARTIST="Hammock",
         ALBUM="The Second Coming Was a Moonrise", MUSICBRAINZ_RELEASEGROUPID="rg-hammock")
    # Older rip, two discs, no IDs, an edition in the album tag
    flac(music / "Interpol/Antics (2004)/CD 01/01.flac", ARTIST="Interpol", ALBUM="Antics (Special Edition Disc 1)")
    flac(music / "Interpol/Antics (2004)/CD 02/01.flac", ARTIST="Interpol", ALBUM="Antics (Special Edition Disc 2)")
    # MP3 with the ID in a TXXX frame (Picard's way)
    mp3 = audio(music / "!!!/Louden Up Now/05.mp3")
    t = ID3()
    t.add(TPE1(encoding=3, text="!!!"))
    t.add(TALB(encoding=3, text="Louden Up Now"))
    t.add(TXXX(encoding=3, desc="MusicBrainz Release Group Id", text="rg-louden"))
    t.save(mp3)
    # M4A with the ID as an iTunes freeform atom
    m4a = audio(music / "Bjork/Debut (1993)/01.m4a")
    m = MP4(m4a)
    m["\xa9ART"], m["\xa9alb"] = ["Björk"], ["Debut"]
    m["----:com.apple.iTunes:MusicBrainz Release Group Id"] = [MP4FreeForm(b"rg-debut")]
    m.save()
    # No tags at all: the folder names are all there is
    audio(music / "22‐20s/22‐20s (2004)/01.flac")
    # macOS litter on an exFAT drive, and a folder with no audio
    (music / "Hammock/The Second Coming Was a Moonrise (2026)/._01.flac").write_bytes(b"\0" * 10)
    (music / "Hammock/Artwork").mkdir()
    (music / "Hammock/Artwork/cover.jpg").write_bytes(b"jpg")
    return music


@needs_ffmpeg
def test_scan_finds_albums_by_id_or_by_name(tmp_path):
    music = library(tmp_path)
    lib = Library(D.DB(":memory:"), str(music))
    result = asyncio.run(lib.scan())
    assert result["read"] == 6 and lib.status()["albums"] == 5  # Artwork has no audio

    assert lib.match("rg-hammock", "Someone Else", "Another Title") == "mbid"
    assert lib.match("rg-louden", "!!!", "Louden Up Now") == "mbid"
    assert lib.match("rg-debut", "Björk", "Debut") == "mbid"
    assert lib.match("rg-other", "Interpol", "Antics") == "name"
    assert lib.match(None, "22-20s", "22-20s") == "name"        # from the folders, ASCII hyphen
    assert lib.match("rg-x", "Bjork", "Debut") == "name"        # unaccented, a different MBID
    assert lib.match("rg-x", "Interpol", "Turn On the Bright Lights") is None
    assert lib.match(None, "Hammock", "Universalis") is None
    fmt = {r["album"]: (r["fmt"], r["lossless"], r["tracks"]) for r in lib.c.execute("SELECT * FROM library")}
    assert fmt["Debut"] == ("aac", 0, 1)            # a real .m4a, told apart from ALAC by its codec
    assert fmt["Louden Up Now"] == ("mp3", 0, 1)
    assert fmt["Antics (Special Edition Disc 1)"] == ("flac", 1, 2)  # CD 01 and CD 02


@needs_ffmpeg
def test_later_scans_reread_only_changed_folders_and_drop_removed_ones(tmp_path):
    music = library(tmp_path)
    lib = Library(D.DB(":memory:"), str(music))
    asyncio.run(lib.scan())
    assert asyncio.run(lib.scan())["read"] == 0

    flac(music / "Hammock/Universalis (2017)/01.flac", ARTIST="Hammock", ALBUM="Universalis")
    shutil.rmtree(music / "Interpol")
    r = asyncio.run(lib.scan())
    assert (r["read"], r["removed"]) == (1, 1)
    assert lib.match(None, "Hammock", "Universalis") == "name"
    assert lib.match(None, "Interpol", "Antics") is None

    # A track added inside a disc folder changes that folder's mtime, not the album's
    flac(music / "Interpol/Antics (2004)/CD 01/01.flac", ARTIST="Interpol", ALBUM="Antics")
    asyncio.run(lib.scan())
    later = (music / "Interpol/Antics (2004)/CD 01").stat().st_mtime + 10
    os.utime(music / "Interpol/Antics (2004)/CD 01", (later, later))
    assert asyncio.run(lib.scan())["read"] == 1


@needs_ffmpeg
def test_an_unmounted_drive_never_empties_the_index(tmp_path):
    music = library(tmp_path)
    lib = Library(D.DB(":memory:"), str(music))
    asyncio.run(lib.scan())
    shutil.rmtree(music)
    with pytest.raises(RuntimeError, match="mounted"):
        asyncio.run(lib.scan())
    assert lib.status()["albums"] == 5 and "mounted" in lib.status()["error"]
    music.mkdir()  # mounted but empty looks the same
    with pytest.raises(RuntimeError):
        asyncio.run(lib.scan())
    assert lib.status()["albums"] == 5


class FakeMB:
    async def search(self, q, **kw):
        return [
            {"id": "rg-hammock", "title": "The Second Coming Was a Moonrise", "artist": "Hammock"},
            {"id": "rg-antics", "title": "Antics", "artist": "Interpol"},
            {"id": "rg-univ", "title": "Universalis", "artist": "Hammock"},
            {"id": "rg-new", "title": "Brand New", "artist": "Hammock"},
            {"id": "rg-gone", "title": "Cancelled One", "artist": "Hammock"},
        ]


@needs_ffmpeg
def test_search_results_say_what_you_have_and_what_you_asked_for(tmp_path):
    music = library(tmp_path)
    s = Settings(db_path=":memory:", api_token="t", import_dir=str(music))
    db = D.DB(":memory:")
    w = Worker(s, db, None, FakeMB(), None, None)
    w.library = Library(db, str(music))
    asyncio.run(w.library.scan())
    univ = db.create_job("Hammock", "Universalis")            # requested by name
    new = db.create_job("Hammock", "Brand New", "rg-new")      # requested by MBID
    db.update_job(new, status=D.DOWNLOADING)
    gone = db.create_job("Hammock", "Cancelled One", "rg-gone")
    db.update_job(gone, status=D.CANCELLED)
    h = {"Authorization": "Bearer t"}
    with TestClient(create_app(s, worker=w, start_worker=False)) as client:
        r = {a["id"]: a for a in client.get("/search?q=hammock", headers=h).json()}
        assert r["rg-hammock"]["in_library"] == "mbid" and r["rg-hammock"]["request_id"] is None
        assert r["rg-antics"]["in_library"] == "name"
        assert (r["rg-univ"]["in_library"], r["rg-univ"]["request_id"], r["rg-univ"]["request_status"]) == \
            (None, univ, "queued")
        assert (r["rg-new"]["request_id"], r["rg-new"]["request_status"]) == (new, "downloading")
        assert r["rg-gone"]["request_id"] is None             # a cancelled request doesn't count

        st = client.get("/library/status", headers=h).json()
        assert st["albums"] == 5 and st["last_scan_at"] and not st["scanning"]
        assert client.post("/library/scan", headers=h).status_code == 202
        assert client.get("/library/status").status_code == 401
