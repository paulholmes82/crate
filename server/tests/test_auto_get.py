"""Auto-get: new releases from chosen artists are requested without asking, and only those."""

import asyncio

from fastapi.testclient import TestClient

from crate_server.watch import AUTO_MAX, TITLE

from .test_watch import setup


def run(w):
    return asyncio.run(w.run())


def test_a_chosen_artists_new_album_is_requested_the_rest_go_to_picks():
    w, picks, mb, n, clock = setup()
    w.set_auto("ar-hammock", "Hammock", True)
    found = run(w)
    assert [p["album"] for p in found] == ["Heavy Debt"]  # Shane Butler isn't on auto-get
    job = next(j for j in w.jobs_db.jobs() if j["artist"] == "Hammock")
    assert (job["album"], job["rg_mbid"], job["origin"], job["status"]) == ("Undercurrents", "rg-new", "new release", "queued")
    assert len(w.jobs_db.jobs()) == 2  # with the one asked for before: no single, nothing already in the library
    title, body, click, kind, _ = n.sent[0]
    assert title == "New from your artists: 2 albums"
    assert body == "Getting: Hammock – Undercurrents\nShane Butler – Heavy Debt" and click.startswith("crate://picks")
    assert w.status()["last_found"] == 2
    run(w)
    assert len(w.jobs_db.jobs()) == 2 and len(n.sent) == 1  # not again next week


def test_one_already_in_picks_is_fetched_once_switched_on_unless_you_said_no():
    w, picks, mb, n, clock = setup()
    run(w)
    assert len(w.jobs_db.jobs()) == 1
    w.set_auto("ar-hammock", "Hammock", True)
    w.set_auto("ar-butler", "Shane Butler", True)
    debt = next(p for p in picks.issue(picks.issues()[0]["week"], TITLE) if p["album"] == "Heavy Debt")
    picks.hide(debt["id"])
    run(w)
    assert {j["album"] for j in w.jobs_db.jobs()} == {"Asked For", "Undercurrents"}
    assert n.sent[-1][2] == "crate://requests"


def test_switched_off_again_and_what_lidarr_is_after_is_left_to_picks():
    w, picks, mb, n, clock = setup()
    w.set_auto("ar-hammock", "Hammock", True)
    w.set_auto("ar-hammock", "Hammock", False)
    w.set_auto("ar-butler", "Shane Butler", True)
    w.lidarr = type("L", (), {"state": lambda self, rg: "wanted" if rg == "rg-debt" else None})()
    assert [p["album"] for p in run(w)] == ["Undercurrents", "Heavy Debt"]
    assert len(w.jobs_db.jobs()) == 1


def test_an_artist_you_have_nothing_by_yet_and_no_flood():
    w, picks, mb, n, clock = setup()
    w.set_auto("ar-new", "Brand New", True)
    real = mb.new_release_groups

    async def many(arid, a, b):
        if arid == "ar-new":
            return [{"id": f"rg-n{i}", "title": f"Vol {i}", "artist": "Brand New", "type": "EP", "date": "2026-12-01"}
                    for i in range(AUTO_MAX + 2)]
        return await real(arid, a, b)
    mb.new_release_groups = many
    found = run(w)
    assert sum(j["artist"] == "Brand New" for j in w.jobs_db.jobs()) == AUTO_MAX
    assert sum(p["artist"] == "Brand New" for p in found) == 2
    assert w.status()["checked"] == w.status()["artists"]  # "4 of 4 artists", not 5 of 4


def test_the_routes(tmp_path):
    from crate_server.api import create_app
    from crate_server.config import Settings

    s = Settings(db_path=str(tmp_path / "c.db"), import_dir=str(tmp_path), slskd_download_dir=str(tmp_path), _env_file=None)
    with TestClient(create_app(s, start_worker=False)) as c:
        assert c.post("/artists/auto", json={"id": "ar-1", "name": "Hammock", "on": True}).json() == {"id": "ar-1", "on": True}
        assert c.get("/watch").json()["auto_artists"] == [{"id": "ar-1", "name": "Hammock"}]
        assert c.post("/artists/auto", json={"id": "", "name": "x", "on": True}).status_code == 422
        c.post("/artists/auto", json={"id": "ar-1", "name": "Hammock", "on": False})
        assert c.get("/watch").json()["auto_artists"] == []
        assert c.get("/library/duplicates").json() == {"albums": []}
        assert c.get("/summary").json()["message"] == ""
        assert any(x["name"] == "Nightly backup" for x in c.get("/status").json()["checks"])


def test_an_artist_musicbrainz_cant_place_doesnt_stop_the_others_being_checked():
    w, picks, mb, n, clock = setup()
    real = w.artist_id
    first = []

    async def artist_id(k, name, rg_ids):
        if not first:
            first.append(name)
            return None
        return await real(k, name, rg_ids)
    w.artist_id = artist_id
    asked = []
    groups = mb.new_release_groups

    async def spy(arid, a, b):
        asked.append(arid)
        return await groups(arid, a, b)
    mb.new_release_groups = spy
    run(w)
    assert len(asked) >= 1 and w.status()["checked"] == w.status()["artists"]
