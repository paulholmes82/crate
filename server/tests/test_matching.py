from crate_server.matching import (Release, RemoteFile, Track, build_queries, group_folders, map_files, rank,
                                  title_sim)

TITLES = ["Intro", "Golden Hour (feat. Someone)", "Rivers", "Night Drive", "Outro"]
LENGTHS = [61, 214, 188, 245, 120]


def release(rid="r1", titles=TITLES, lengths=LENGTHS):
    return Release(id=rid, title="Album", artist="Artist", date="2021-03-01", tracks=[
        Track(pos=i + 1, disc=1, number=i + 1, title=t, length_ms=l * 1000, recording_id=f"rec{i}")
        for i, (t, l) in enumerate(zip(titles, lengths))])


def folder(user, path, names, ext="flac", lengths=LENGTHS, bitrate=None, free=True, queue=0):
    return {"username": user, "hasFreeUploadSlot": free, "queueLength": queue, "uploadSpeed": 1_500_000,
            "files": [{"filename": f"{path}\\{n}.{ext}", "size": 1000 + i, "extension": ext,
                       "bitRate": bitrate, "length": lengths[i] if i < len(lengths) else 200}
                      for i, n in enumerate(names)]}


def test_title_sim_handles_messy_names():
    assert title_sim("Rivers", "03 - Rivers") == 1.0
    assert title_sim("Rivers", "03. Artist - Rivers") == 1.0
    assert title_sim("Golden Hour (feat. Someone)", "02 golden hour") >= 0.9
    assert title_sim("Rivers", "04 - Night Drive") < 0.5


def test_build_queries_includes_album_only_variant():
    qs = build_queries("Björk", "Homogenic (Remastered)")
    assert qs[0] == "bjork homogenic"
    assert build_queries("X", "The Long Album Name")[1] == "the long album name"


def test_disc_folders_are_merged():
    r = [{"username": "u", "files": [
        {"filename": "m\\Alb\\CD1\\01 a.flac", "size": 1}, {"filename": "m\\Alb\\CD 2\\01 b.flac", "size": 1}]}]
    groups = group_folders(r)
    assert list(groups) == [("u", "m\\Alb")]
    assert len(groups[("u", "m\\Alb")][1]) == 2


def test_map_files_uses_titles_not_order():
    names = ["05 Outro", "01 Intro", "03 Rivers", "02 Golden Hour", "04 Night Drive"]
    files = [RemoteFile(f"x\\{n}.flac", 1, "flac", length_s=None) for n in names]
    m = map_files(release(), files)
    assert {pos: files[x.file_index].stem for pos, x in m.items()} == {
        1: "01 Intro", 2: "02 Golden Hour", 3: "03 Rivers", 4: "04 Night Drive", 5: "05 Outro"}


def test_rank_prefers_complete_flac_with_free_slot():
    good = [f"0{i+1} - {t}" for i, t in enumerate(TITLES)]
    responses = [
        folder("partial", "a\\Album", good[:3]),
        folder("mp3low", "b\\Album", good, ext="mp3", bitrate=128),     # rejected: below min bitrate
        folder("mp3ok", "c\\Album", good, ext="mp3", bitrate=320),
        folder("busy", "d\\Album", good, free=False, queue=40),
        folder("best", "e\\Album", good),
        folder("deluxe", "f\\Album", good + ["06 - Bonus 1", "07 - Bonus 2", "08 - Demo"]),
        folder("wronglen", "g\\Album", good, lengths=[30, 100, 90, 120, 60]),
    ]
    ranked = rank([release()], responses, ["flac", "mp3"])
    users = [c["username"] for c in ranked]
    assert users[0] == "best"
    assert "mp3low" not in users
    assert users.index("best") < users.index("deluxe") < users.index("partial")
    assert users.index("best") < users.index("mp3ok")
    assert users.index("best") < users.index("wronglen")
    assert ranked[0]["breakdown"]["coverage"] == 1.0


def test_rank_picks_matching_edition():
    deluxe = release("deluxe", TITLES + ["Bonus"], LENGTHS + [150])
    names = [f"0{i+1} {t}" for i, t in enumerate(TITLES + ["Bonus"])]
    ranked = rank([release("std"), deluxe], [folder("u", "x\\A", names, lengths=LENGTHS + [150])], ["flac"])
    assert ranked[0]["release_id"] == "deluxe"
