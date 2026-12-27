"""The nightly copy: complete while the server is writing, once a day, old ones cleared, never half-written."""

import shutil
import sqlite3
import time

from crate_server import db as D
from crate_server.backup import Backups


def at(day: str) -> float:
    return time.mktime(time.strptime(day + " 00:05", "%Y-%m-%d %H:%M"))


def setup(tmp_path, day="2026-12-27", **kw):
    db = D.DB(str(tmp_path / "crate.db"))
    clock = [at(day)]
    return db, Backups(str(tmp_path / "crate.db"), clock=lambda: clock[0], **kw), clock


def test_a_copy_has_the_newest_changes_which_a_plain_file_copy_misses(tmp_path):
    db, b, _ = setup(tmp_path)
    db.c.execute("PRAGMA wal_autocheckpoint=0")
    db.create_job("Hammock", "Mysterium")
    shutil.copy(tmp_path / "crate.db", tmp_path / "naive.db")  # what the Mac's local backup copies: no -wal file
    try:
        naive = sqlite3.connect(tmp_path / "naive.db").execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
    except sqlite3.OperationalError:
        naive = 0
    assert naive == 0
    made = b.run()
    assert made.name == "crate-2026-12-27.db"
    assert [p.name for p in b.dir.iterdir()] == [made.name]  # one file, nothing beside it
    assert D.DB(str(made)).jobs()[0]["album"] == "Mysterium"
    db.create_job("Hammock", "Still working")  # and the server's own connection is untouched


def test_once_a_day_and_the_newest_seven_are_kept(tmp_path):
    db, b, clock = setup(tmp_path, "2026-12-01")
    assert b.run() and b.run() is None
    (b.dir / "mine.db").write_text("leave me")
    for d in range(2, 11):
        clock[0] = at(f"2026-12-{d:02}")
        assert b.run()
    assert [p.name[6:16] for p in b.files()] == [f"2026-12-{d:02}" for d in range(4, 11)]
    assert (b.dir / "mine.db").exists()
    assert b.status() == {"last": "2026-12-10", "count": 7, "error": None}


def test_a_half_written_copy_is_replaced_and_a_failure_is_reported_then_retried(tmp_path):
    db, b, _ = setup(tmp_path)
    b.dir.write_text("a file where the folder should be")
    assert b.run() is None and b.status()["error"]
    b.dir.unlink()
    b.dir.mkdir()
    (b.dir / "crate-2026-12-27.part").write_text("half")
    assert b.status()["last"] is None
    assert b.run()
    assert b.status() == {"last": "2026-12-27", "count": 1, "error": None}
    assert not Backups(":memory:").enabled and Backups(":memory:").run() is None
