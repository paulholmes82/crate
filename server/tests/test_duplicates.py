"""Albums filed twice: what's listed, what's only a maybe, and what isn't a duplicate at all."""

from crate_server import db as D
from crate_server import duplicates
from crate_server.library import Library


def lib(*rows):
    db = D.DB(":memory:")
    Library(db, "/music")
    for path, artist, album, year, rg, tracks, fmt in rows:
        db.c.execute("INSERT INTO library(path, mtime, artist, album, year, rg_mbid, scanned_at, has_audio, tracks, fmt, "
                     "lossless) VALUES(?,0,?,?,?,?,0,1,?,?,?)",
                     (f"/music/{path}", artist, album, year, rg, tracks, fmt, int(fmt == "flac")))
    return db.c


def names(found):
    return [(d["album"], d["certain"], [c["folder"] for c in d["copies"]]) for d in found]


def test_the_same_musicbrainz_album_is_certain_and_the_best_copy_is_first():
    c = lib(("Hammock/Mysterium (2017)", "Hammock", "Mysterium", "2017", "rg1", 11, "mp3"),
            ("Hammock/Mysterium (Deluxe) (2018)", "Hammock", "Mysterium (Deluxe Edition)", "2018", "rg1", 14, "flac"),
            ("Hammock/Universalis (2017)", "Hammock", "Universalis", "2017", "rg2", 10, "flac"))
    (d,) = duplicates.find(c, "/music", {"hammock|mysterium": 9})
    assert d["certain"] and d["plays"] == 9
    assert [x["folder"] for x in d["copies"]] == ["Hammock/Mysterium (Deluxe) (2018)", "Hammock/Mysterium (2017)"]


def test_an_untagged_copy_joins_the_tagged_one():
    c = lib(("Interpol/Antics (2004)", "Interpol", "Antics", "2004", "rg", 10, "flac"),
            ("Interpol/Antics", "Interpol", "Antics", None, None, 10, "mp3"))
    assert names(duplicates.find(c, "/music")) == [("Antics", True, ["Interpol/Antics (2004)", "Interpol/Antics"])]


def test_same_name_but_different_years_or_editions_is_only_a_maybe_and_comes_last():
    c = lib(("Peter Gabriel/Car (1977)", "Peter Gabriel", "Peter Gabriel", "1977", None, 9, "flac"),
            ("Peter Gabriel/Scratch (1978)", "Peter Gabriel", "Peter Gabriel", "1978", None, 11, "flac"),
            ("Zed/Z", "Zed", "Z", "2001", None, 9, "flac"), ("Zed/Z copy", "Zed", "Z", "2001", None, 9, "flac"))
    assert [(d["album"], d["certain"]) for d in duplicates.find(c, "/music")] == [("Z", True), ("Peter Gabriel", False)]


def test_what_is_not_a_duplicate():
    c = lib(("Weezer/Blue (1994)", "Weezer", "Weezer", "1994", "rg-blue", 10, "flac"),
            ("Weezer/Green (2001)", "Weezer", "Weezer", "2001", "rg-green", 10, "flac"),
            ("Weezer/Untagged", "Weezer", "Weezer", None, None, 10, "mp3"),   # could be either: not guessed at
            ("Box/Set (Disc 1)", "Box", "Set (Disc 1)", "2000", "rg-set", 9, "flac"),
            ("Box/Set (Disc 2)", "Box", "Set (Disc 2)", "2000", "rg-set", 9, "flac"),
            ("A/Greatest Hits", "A", "Greatest Hits", "2000", None, 9, "flac"),
            ("B/Greatest Hits", "B", "Greatest Hits", "2000", None, 9, "flac"))
    assert duplicates.find(c, "/music") == []
    assert duplicates.find(lib(), "/music") == []
