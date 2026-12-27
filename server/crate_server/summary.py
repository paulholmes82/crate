"""The Sunday summary: one notification with the week's news.

What arrived in the library, what needs you, what's still being looked for, what gave up and new picks. Sent on Sunday
at 6 pm (the container's time). If Crate was off then, it's sent when it's next up, until Monday 6 pm. A week with
nothing to say sends nothing.
"""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime, timedelta

from . import db as D
from .notify import a_few, count

log = logging.getLogger(__name__)

HOUR = 18
LATE_H = 24
WEEK_S = 7 * 86400
LINK = "crate://requests"
LOOKING = (D.QUEUED, D.RESOLVING, D.SEARCHING, D.DOWNLOADING, D.WAITING_RETRY)


def last_sunday(now: float) -> float:
    """The most recent Sunday 6 pm, local time."""
    t = datetime.fromtimestamp(now)
    s = (t - timedelta(days=(t.weekday() + 1) % 7)).replace(hour=HOUR, minute=0, second=0, microsecond=0)
    if s > t:
        s -= timedelta(days=7)
    return s.timestamp()


class Summary:
    def __init__(self, db, picks, notifier, clock=time.time):
        self.db, self.c, self.picks, self.notifier, self.clock = db, db.c, picks, notifier, clock
        self.c.execute("CREATE TABLE IF NOT EXISTS settings_kv(k TEXT PRIMARY KEY, v TEXT)")

    async def run_forever(self) -> None:
        while True:
            try:
                await self.send_if_due()
            except Exception:
                log.exception("the Sunday summary failed")
            await asyncio.sleep(600)

    def due(self) -> bool:
        now, sunday = self.clock(), last_sunday(self.clock())
        row = self.c.execute("SELECT v FROM settings_kv WHERE k='summary_sent_at'").fetchone()
        return now - sunday < LATE_H * 3600 and (not row or float(row[0]) < sunday)

    async def send_if_due(self) -> bool:
        if not self.due():
            return False
        # Marked first: a notification that fails is missed for a week, not repeated every ten minutes.
        self.c.execute("INSERT OR REPLACE INTO settings_kv(k, v) VALUES('summary_sent_at', ?)", (str(self.clock()),))
        s = self.week()
        if not s["message"] or not self.notifier:
            return False
        await self.notifier.send(s["title"], s["message"], tags=["calendar"], click=LINK, kind="weekly",
                                 extra={"url": LINK})
        return True

    def week(self) -> dict:
        """The last seven days: {"title", "message", "arrived": [...], ...}. An empty message means nothing to say."""
        since = self.clock() - WEEK_S
        # When an album was filed is in the log. (jobs.updated_at also moves when it's put on the Plex shelf.)
        arrived = self._jobs("status=? AND id IN (SELECT job_id FROM events WHERE ts>=? AND message LIKE 'complete:%')",
                             D.IMPORTED, since)
        needs = self._jobs("status=?", D.NEEDS_ATTENTION)
        looking = self._jobs(f"status IN ({','.join('?' * len(LOOKING))})", *LOOKING)
        gave_up = self._jobs("status=? AND updated_at>=?", D.FAILED, since)
        picks = self.c.execute("SELECT COUNT(*) FROM picks WHERE created_at>=? AND hidden=0", (since,)).fetchone()[0]

        lines = []
        if arrived:
            lines.append(f"Arrived: {a_few(arrived, 3)}.")
        if needs:
            lines.append(f"Needs you: {a_few(needs, 2)}.")
        if gave_up:
            lines.append(f"Gave up on: {a_few(gave_up, 2)}.")
        if looking:
            lines.append(f"Still looking for {count(len(looking), 'album')}.")
        if picks:
            lines.append(f"{count(picks, 'new pick')} to look at.")
        # Only "still looking" isn't news: it was true last week too.
        news = arrived or needs or gave_up or picks
        title = f"Your week: {count(len(arrived), 'new album')}" if arrived else "Your week in Crate"
        return {"title": title, "message": "\n".join(lines) if news else "", "arrived": arrived, "needs_you": needs,
                "looking": looking, "gave_up": gave_up, "picks": picks}

    def _jobs(self, where: str, *args) -> list[dict]:
        return [dict(r) for r in self.c.execute(
            f"SELECT id, artist, album, status FROM jobs WHERE {where} ORDER BY id DESC", args)]
