"""The Picks tab: newsletter issues, and the weekly new-release check that adds to them."""

from __future__ import annotations

import logging
import urllib.parse

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from ..musicbrainz import cover_url
from ..notify import a_few, count
from ..picks import WEEK
from ..suggest import TITLE as FOR_YOU_TITLE
from ..watch import TITLE as WATCH_TITLE
from ..worker import Worker
from .common import NewRequest, W, auth, create, mark

log = logging.getLogger(__name__)
router = APIRouter(dependencies=[Depends(auth)])


class Pick(BaseModel):
    artist: str
    album: str
    mbid: str | None = None          # MusicBrainz release group, if known; otherwise Crate looks it up
    blurb: str | None = None         # why it fits
    score: str | None = None         # "8.2", "Best New Music", "Album of the Week"...
    outlet: str | None = None        # who reviewed it
    review_url: str | None = None
    release_date: str | None = None  # YYYY-MM-DD
    type: str | None = None          # Album, EP, Single


class PicksWeek(BaseModel):
    week: str                        # the newsletter's date, YYYY-MM-DD
    title: str = "Music Picks"       # which newsletter
    picks: list[Pick]


@router.post("/picks")
async def add_picks(body: PicksWeek, w: Worker = Depends(W)):
    """A week of newsletter picks. Sending the same week again replaces it."""
    if not WEEK.match(body.week):
        raise HTTPException(422, "week must be YYYY-MM-DD")
    picks = [p.model_dump() for p in body.picks if p.artist.strip() and p.album.strip()]
    if len(picks) > 100:
        raise HTTPException(422, "at most 100 picks a week")
    title = body.title.strip() or "Music Picks"
    is_new = not any(i["week"] == body.week and i["title"] == title for i in w.picks.issues())
    n = w.picks.add_week(body.week, picks, title)
    w.picks.nudge()  # its loop looks up the ones sent without a MusicBrainz ID
    notified = await notify_issue(w, body.week, title, picks) if is_new else False
    return {"week": body.week, "picks": n, "notified": notified}


async def notify_issue(w: Worker, week: str, title: str, picks: list[dict]) -> bool:
    """The phone notification for a newsletter issue (it used to send its own through ntfy). Once per issue:
    a re-sent issue replaces the list quietly. A week with nothing still says so, so you know it ran."""
    if not w.notifier:
        return False
    link = f"crate://picks?week={week}&title={urllib.parse.quote(title)}"
    if picks:
        head, body = f"{title}: {count(len(picks), 'pick')}", a_few(picks, 6)
    else:
        head, body = f"{title}: a quiet week", "Nothing new worth flagging this time."
    try:
        where = await w.notifier.send(head, body, tags=["sparkles"], click=link, kind="new_picks",
                                      extra={"url": link})
    except Exception:
        log.exception("couldn't send the notification for %s %s", title, week)
        return False
    return where != "nowhere"


def pick_out(w: Worker, rows: list[dict]) -> list[dict]:
    marks = mark(w, [{"id": p["rg_mbid"], "artist": p["artist"], "title": p["album"]} for p in rows])
    return [{
        "id": p["id"], "artist": p["artist"], "album": p["album"], "mbid": p["rg_mbid"],
        "blurb": p["blurb"], "score": p["score"], "outlet": p["outlet"], "review_url": p["review_url"],
        "release_date": p["release_date"], "type": p["type"],
        "cover_url": cover_url(p["rg_mbid"]) or p["alt_cover"],
        "album_id": p["rg_mbid"] or p["alt_id"],
        "in_library": m["in_library"], "request_id": m["request_id"], "request_status": m["request_status"],
        "lidarr": m["lidarr"],
    } for p, m in zip(rows, marks)]


def find_issue(w: Worker, week: str | None, title: str | None) -> tuple[list[dict], str | None, str | None]:
    """Every issue, then the date and name of the one asked for: by date and name, by date alone (its first
    issue), or the newest."""
    issues = w.picks.issues()
    hit = next((i for i in issues if (not week or i["week"] == week) and (not title or i["title"] == title)),
               None)
    return issues, (hit["week"] if hit else week), (hit["title"] if hit else title)


@router.get("/picks/issues")
def picks_issues(w: Worker = Depends(W)):
    """Just the list of issues, newest first: cheap, for the app's "new picks" badge."""
    return w.picks.issues()


@router.get("/picks")
def get_picks(week: str | None = None, title: str | None = None, w: Worker = Depends(W)):
    """An issue's picks (the newest by default), marked In library / requested like search results."""
    issues, week, title = find_issue(w, week, title)
    rows = w.picks.issue(week, title) if week and title else []
    weeks = list(dict.fromkeys(i["week"] for i in issues))
    return {"weeks": weeks, "issues": issues, "week": week, "title": title, "picks": pick_out(w, rows)}


def pick_origin(title: str | None) -> str:
    return {WATCH_TITLE: "new release", FOR_YOU_TITLE: "for you"}.get(title or "", "picks")


@router.post("/picks/get")
def get_whole_issue(week: str, title: str, w: Worker = Depends(W)):
    """Requests every pick in an issue that isn't in the library or already requested."""
    rows = pick_out(w, w.picks.issue(week, title))
    made = []
    for p in rows:
        if p["in_library"] or p["request_id"]:
            continue
        job, created = create(w, NewRequest(artist=p["artist"], album=p["album"],
                                            release_group_mbid=p["mbid"], origin=pick_origin(title)))
        if created:
            made.append(job["id"])
    return {"requested": len(made), "ids": made}


@router.post("/picks/{pick_id}/hide")
def hide_pick(pick_id: int, hidden: bool = True, w: Worker = Depends(W)):
    """Not interested: hides a pick, and the new-release check won't suggest it again. hidden=false undoes it."""
    if not w.picks.hide(pick_id, hidden):
        raise HTTPException(404, "no such pick")
    return {"id": pick_id, "hidden": hidden}


def watch_report(request: Request, w: Worker) -> dict:
    return {**w.watcher.status(), "enabled": request.app.state.settings.watch_enabled,
            "auto_artists": w.watcher.auto_artists()}


@router.get("/watch")
def watch_status(request: Request, w: Worker = Depends(W)):
    """The new-release check: when it last ran, what it found, and progress while it runs."""
    return watch_report(request, w)


@router.get("/summary")
def summary(w: Worker = Depends(W)):
    """What the Sunday summary would say about the last seven days."""
    return w.summary.week()


@router.post("/watch/run", status_code=202)
async def watch_run(request: Request, w: Worker = Depends(W)):
    """Checks your artists for new releases now, in the background."""
    w.watcher.start()
    return watch_report(request, w)
