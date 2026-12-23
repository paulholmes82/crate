"""The status card, and holding off new downloads while the Mac is short of memory."""

import asyncio
import json

from fastapi.testclient import TestClient

from crate_server import db as D
from crate_server.api import create_app
from crate_server.config import Settings
from crate_server.status import Status

NOW = 1_800_000_000


class Slskd:
    def __init__(self, ok=True):
        self.ok = ok

    async def connected(self):
        return self.ok


def host(tmp_path, **over):
    h = {"at": NOW - 30, "memory_gb": 8, "pressure": "normal", "free_pct": 45, "swap_used_mb": 2800,
         "swap_total_mb": 4096, "orbstack_mb": 3300, "plex_mb": 270,
         "top": [{"name": "OrbStack", "mb": 3300}, {"name": "Chrome", "mb": 1600}, {"name": "Claude", "mb": 340}],
         "containers": {"crate": 90, "slskd": 210}, "lacie": {"mounted": True, "total_gb": 7451, "free_gb": 2862}}
    h.update(over)
    (tmp_path / "host-stats.json").write_text(json.dumps(h))


def status(tmp_path, slskd=None, **settings):
    music = tmp_path / "music"
    (music / "Artist").mkdir(parents=True, exist_ok=True)
    (tmp_path / "dl").mkdir(exist_ok=True)
    s = Settings(db_path=":memory:", api_token="t", import_dir=str(music), slskd_download_dir=str(tmp_path / "dl"),
                 host_stats_path=str(tmp_path / "host-stats.json"), **settings)
    return Status(s, slskd or Slskd(), None, clock=lambda: NOW)


def by_name(report):
    return {c["name"]: (c["level"], c["detail"]) for c in report["checks"]}


def test_all_well(tmp_path):
    host(tmp_path)
    r = asyncio.run(status(tmp_path).report())
    c = by_name(r)
    assert c["Soulseek"] == ("ok", "Connected")
    assert c["Music drive"][0] == "ok" and "free" in c["Music drive"][1]
    assert c["Plex"][0] == "unknown"
    assert c["Mac memory"] == ("ok", "pressure normal, swap 2.7 GB · biggest: OrbStack 3.2 GB, Chrome 1.6 GB, "
                                     "Claude 0.3 GB")
    assert c["Crate's memory"] == ("ok", "Crate 90 MB, slskd 210 MB, OrbStack 3.2 GB")
    assert r["level"] == "ok" and r["held"] is None and r["mac"]["age_s"] == 30


def test_swap_at_the_watchdogs_level_holds_off_new_downloads(tmp_path):
    host(tmp_path, swap_used_mb=4300)
    st = status(tmp_path)
    assert by_name(asyncio.run(st.report()))["Mac memory"][0] == "warn" and st.hold_reason() is None
    host(tmp_path, swap_used_mb=5200)
    r = asyncio.run(st.report())
    assert r["level"] == "bad" and "new downloads are waiting" in by_name(r)["Mac memory"][1]
    assert st.hold_reason() == "the Mac is short of memory (swap 5.1 GB, pressure normal)"
    host(tmp_path, pressure="critical", swap_used_mb=100)
    assert st.hold_reason() is not None
    host(tmp_path)
    assert st.hold_reason() is None


def test_old_or_missing_mac_figures_hold_nothing_up(tmp_path):
    st = status(tmp_path)
    assert by_name(asyncio.run(st.report()))["Mac memory"][0] == "unknown" and st.hold_reason() is None
    host(tmp_path, at=NOW - 3600, swap_used_mb=9000)  # the job stopped long ago: don't trust it
    assert by_name(asyncio.run(st.report()))["Mac memory"] == ("unknown", "Last reported 60 minutes ago: is the "
                                                                          "stats job running?")
    assert st.hold_reason() is None
    (tmp_path / "host-stats.json").write_text("{not json")
    assert st.host() is None


def test_problems_with_soulseek_and_the_drives(tmp_path):
    host(tmp_path, lacie={"mounted": False})
    r = asyncio.run(status(tmp_path, Slskd(ok=False)).report())
    c = by_name(r)
    assert c["Soulseek"][0] == "bad" and c["Music drive"] == ("bad", "The LaCie isn't mounted on the Mac")
    assert r["level"] == "bad"
    st = status(tmp_path)
    st.s.import_dir = str(tmp_path / "nowhere")
    assert by_name(asyncio.run(st.report()))["Music drive"][0] == "bad"


def test_new_requests_wait_while_held_and_say_why(tmp_path):
    from .test_worker import make, run

    w, db, slskd, clock = make(tmp_path, {"a": "ok"})
    w.status = status(tmp_path)
    w.status.clock = clock
    host(tmp_path, at=clock(), swap_used_mb=6000)
    jid = db.create_job("Artist", "Album")
    asyncio.run(w.tick())
    asyncio.run(w.tick())
    assert db.job(jid)["status"] == D.QUEUED
    said = [e["message"] for e in db.events(jid) if "waiting to start" in e["message"]]
    assert said == ["waiting to start: the Mac is short of memory (swap 5.9 GB, pressure normal)"]  # once
    host(tmp_path, at=clock())
    run(w, slskd, clock, minutes=5)
    assert db.job(jid)["status"] == D.IMPORTED


def test_the_status_endpoint(tmp_path):
    host(tmp_path)
    st = status(tmp_path)
    from crate_server.worker import Worker
    w = Worker(st.s, D.DB(":memory:"), Slskd(), None, None, None)
    w.status = st
    with TestClient(create_app(st.s, worker=w, start_worker=False)) as c:
        assert c.get("/status").status_code == 401
        r = c.get("/status", headers={"Authorization": "Bearer t"}).json()
        assert [x["name"] for x in r["checks"]] == ["Soulseek", "Music drive", "Downloads folder", "Plex",
                                                    "Mac memory", "Crate's memory"]
