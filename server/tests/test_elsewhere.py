"""Albums MusicBrainz doesn't have: a tracklist from another catalogue, or Soulseek folders judged on their own."""

import asyncio
import os

from crate_server import db as D
from crate_server.matching import Release, Track, folder_release, rank_loose, RemoteFile
from crate_server.tagging import tag_file

from .test_worker import TITLES, make, run


class NoMB:
    def __init__(self):
        self.has = None  # what find_release_group returns: None until MusicBrainz "adds" it

    async def find_release_group(self, artist, album):
        return self.has

    async def release_group(self, rg_id):
        return self.has

    async def releases(self, rg_id, artist):
        return [Release(id="rel1", title=album_title(), artist=artist, date="2026", tracks=[
            Track(pos=i + 1, disc=1, number=i + 1, title=t, length_ms=200_000) for i, t in enumerate(TITLES)])]


def album_title():
    return "Album"


class FakeCatalogs:
    def __init__(self, release=None):
        self.release = release
        self.sources = []

    async def find_release(self, artist, album):
        if not self.release:
            return None
        return ({"id": self.release.id, "source": self.release.source, "title": "ALBUM", "artist": "ARTIST",
                 "date": "1970-01-02"}, self.release)


def deezer_release():
    return Release(id="deezer:1", title="ALBUM", artist="ARTIST", date="1970-01-02", source="deezer", tracks=[
        Track(pos=i + 1, disc=1, number=i + 1, title=t, length_ms=200_000) for i, t in enumerate(TITLES)])


def test_not_on_musicbrainz_uses_deezers_tracklist_and_keeps_your_spelling(tmp_path):
    w, db, slskd, clock = make(tmp_path, {"a": "ok"})
    w.mb, w.catalogs = NoMB(), FakeCatalogs(deezer_release())
    jid = db.create_job("Artist", "Album")
    run(w, slskd, clock, minutes=5)
    job = db.job(jid)
    events = [e["message"] for e in db.events(jid)]
    assert job["status"] == D.IMPORTED, events
    assert job["source"] == "deezer" and job["rg_mbid"] is None
    assert (job["artist"], job["album"]) == ("Artist", "Album")  # not "ARTIST – ALBUM"
    assert any("tracklist from Deezer" in e for e in events)
    assert sorted(os.listdir(tmp_path / "lib" / "Artist" / "Album (1970)"))[0] == "Artist - Album - 01 - One.flac"


def test_not_anywhere_asks_you_to_pick_a_folder_then_gets_it(tmp_path):
    w, db, slskd, clock = make(tmp_path, {"a": "ok", "b": "ok", "c": "missing:4"})
    w.mb, w.catalogs = NoMB(), FakeCatalogs(None)
    jid = db.create_job("Artist", "Album")
    run(w, slskd, clock, minutes=2)
    job = db.job(jid)
    assert job["status"] == D.NEEDS_ATTENTION and job["source"] == "soulseek"
    assert "you pick" in job["reason"]
    cands = db.candidates(jid, job["round"])
    assert len(cands) == 3
    # The two folders that agree on 4 tracks rank above the one with 3
    assert {cands[0]["username"], cands[1]["username"]} == {"a", "b"}
    assert w.notifier.kinds[-1] == "needs_attention"

    asyncio.run(w.pick(jid, cands[0]["id"]))
    run(w, slskd, clock, minutes=5)
    job = db.job(jid)
    assert job["status"] == D.IMPORTED, [e["message"] for e in db.events(jid)]
    assert sorted(os.listdir(tmp_path / "lib" / "Artist" / "Album")) == [
        "Artist - Album - 01 - One.flac", "Artist - Album - 02 - Two.flac",
        "Artist - Album - 03 - Three.flac", "Artist - Album - 04 - Four.flac"]


def test_musicbrainz_adding_it_later_restarts_the_request_with_its_tracklist(tmp_path):
    w, db, slskd, clock = make(tmp_path, {"a": "ok"})
    w.mb, w.catalogs = NoMB(), FakeCatalogs(None)
    jid = db.create_job("Artist", "Album")
    run(w, slskd, clock, minutes=1)
    assert db.job(jid)["status"] == D.NEEDS_ATTENTION

    asyncio.run(w.recheck_missing())  # too soon: not re-checked yet
    assert db.job(jid)["status"] == D.NEEDS_ATTENTION
    w.mb.has = {"id": "rg9", "title": "Album", "artist": "Artist", "date": "1970"}
    clock.t += 4 * 86400
    asyncio.run(w.recheck_missing())
    job = db.job(jid)
    assert job["status"] == D.QUEUED and job["rg_mbid"] == "rg9" and job["source"] is None
    run(w, slskd, clock, minutes=5)
    assert db.job(jid)["status"] == D.IMPORTED
    assert any("MusicBrainz has it now" in e["message"] for e in db.events(jid))


def files(names, length=200):
    return [RemoteFile(filename=f"@@m\\x\\Theoxenia - Two\\{n}", size=1, ext=n.rsplit(".", 1)[1], length_s=length)
            for n in names]


def test_a_folder_is_read_as_its_own_tracklist_in_order():
    rel = folder_release("u", "@@m\\x\\Theoxenia - Two",
                         files(["02 - Theoxenia - The Dolphins.flac", "01 Kalamatianos.flac", "03. Drone.flac"]),
                         "Theoxenia", "Two")
    assert rel.source == "soulseek" and rel.id.startswith("slsk:")
    assert [(t.number, t.title, t.length_ms) for t in rel.tracks] == [
        (1, "Kalamatianos", 200_000), (2, "The Dolphins", 200_000), (3, "Drone", 200_000)]


def test_loose_ranking_wants_the_right_name_and_complete_numbering():
    def resp(user, folder, names):
        return {"username": user, "hasFreeUploadSlot": True, "queueLength": 0, "uploadSpeed": 1e6,
                "files": [{"filename": f"@@m\\{folder}\\{n}", "size": 1, "extension": "flac", "length": 200}
                          for n in names]}
    good = ["01 A.flac", "02 B.flac", "03 C.flac"]
    responses = [resp("a", "Theoxenia\\Two", good), resp("b", "Theoxenia - Two (2026)", good),
                 resp("c", "Theoxenia - Two", ["01 A.flac", "03 C.flac"]),
                 resp("d", "Something Else Entirely", good)]
    cands, rels = rank_loose("Theoxenia", "Two", responses, ["flac", "mp3"])
    assert [c["username"] for c in cands][:2] in (["a", "b"], ["b", "a"])
    assert cands[-1]["username"] == "c" and "d" not in {c["username"] for c in cands}
    assert cands[0]["release_id"] == rels[0].id and cands[0]["breakdown"]["agree"] == 1


def test_tags_from_elsewhere_have_no_musicbrainz_ids_and_soulseek_keeps_file_titles(tmp_path):
    from mutagen.id3 import ID3, TIT2
    p = tmp_path / "x.mp3"
    p.write_bytes(b"\x00" * 100)
    tag_file(str(p), deezer_release(), deezer_release().tracks[0], None, 4, 1)
    tags = ID3(str(p))
    assert tags.getall("TIT2")[0].text == ["One"] and not tags.getall("TXXX")

    q = tmp_path / "y.mp3"
    q.write_bytes(b"\x00" * 100)
    t = ID3()
    t.add(TIT2(encoding=3, text="The Real Title (Live)"))
    t.save(str(q))
    rel = Release(id="slsk:1", title="Two", artist="Theoxenia", source="soulseek",
                  tracks=[Track(pos=1, disc=1, number=1, title="the real title")])
    tag_file(str(q), rel, rel.tracks[0], None, 1, 1)
    tags = ID3(str(q))
    assert tags.getall("TIT2")[0].text == ["The Real Title (Live)"] and tags.getall("TALB")[0].text == ["Two"]
