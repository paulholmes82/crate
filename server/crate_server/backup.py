"""Nightly copies of Crate's database.

The Mac's backup jobs copy Crate's data folder every night, but copying a database file while the server is using it
can miss the newest changes (they sit in a separate -wal file) or catch it half-written. So Crate writes its own
complete copy with SQLite's backup, checks it, and leaves it for those jobs to pick up:

  /data/backups/crate-2026-12-27.db

One a day, at the first check after midnight, so it's ready before those jobs run (from 1:30 am). The newest seven
are kept.
"""

from __future__ import annotations

import asyncio
import logging
import re
import sqlite3
import time
from contextlib import closing
from pathlib import Path

log = logging.getLogger(__name__)

NAME = re.compile(r"^crate-(\d{4}-\d{2}-\d{2})\.db$")
KEEP = 7
CHECK_S = 600


class Backups:
    def __init__(self, db_path: str, keep: int = KEEP, clock=time.time):
        self.db_path, self.keep, self.clock = db_path, keep, clock
        self.enabled = db_path != ":memory:"
        self.dir = Path(db_path).parent / "backups"
        self.error: str | None = None

    def files(self) -> list[Path]:
        """The copies there are, oldest first."""
        if not self.enabled or not self.dir.is_dir():
            return []
        return sorted(p for p in self.dir.iterdir() if NAME.match(p.name))

    def run(self) -> Path | None:
        """Makes today's copy unless there is one. Returns it, or None if there was nothing to do or it failed."""
        if not self.enabled:
            return None
        target = self.dir / f"crate-{time.strftime('%Y-%m-%d', time.localtime(self.clock()))}.db"
        if target.exists():
            return None
        part = target.with_suffix(".part")
        try:
            self.dir.mkdir(parents=True, exist_ok=True)
            part.unlink(missing_ok=True)  # left by a copy that was cut short
            # Its own connection: this runs in a thread, and mustn't share the server's.
            with closing(sqlite3.connect(f"file:{self.db_path}?mode=ro", uri=True, timeout=30)) as src, \
                    closing(sqlite3.connect(part)) as dst:
                src.backup(dst)
                dst.execute("PRAGMA journal_mode=DELETE")  # one self-contained file
                ok = dst.execute("PRAGMA integrity_check").fetchone()[0]
                if ok != "ok":
                    raise RuntimeError(f"the copy is damaged: {ok}")
                dst.execute("SELECT COUNT(*) FROM jobs").fetchone()
            part.rename(target)  # a file with the final name is always complete
            for old in self.files()[:-self.keep]:
                old.unlink(missing_ok=True)
        except Exception as e:
            self.error = str(e)
            log.exception("backing up the database failed")
            try:
                part.unlink(missing_ok=True)
            except OSError:
                pass
            return None
        self.error = None
        log.info("backed up the database to %s", target)
        return target

    async def run_forever(self) -> None:
        while True:
            await asyncio.to_thread(self.run)
            await asyncio.sleep(CHECK_S)

    def status(self) -> dict:
        files = self.files()
        return {"last": NAME.match(files[-1].name)[1] if files else None, "count": len(files), "error": self.error}
