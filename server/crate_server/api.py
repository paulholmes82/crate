"""REST API: what ntfy links, scripts and (later) the Android app talk to."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import urllib.parse
from pathlib import Path

import httpx
from contextlib import asynccontextmanager

from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, PlainTextResponse
from pydantic import BaseModel

from . import db as D
from .access import AccessVerifier, token_from, via_tunnel
from .albums import Albums
from .artists import Artists
from .catalog import Catalogs
from .config import Settings
from .library import Library, key as name_key
from .picks import WEEK, Picks
from .plex import Plex
from .plexcheck import ORIGIN_LABELS, PlexChecks
from .share import Share
from .extras import Lidarr, Tours
from .lyrics import Lyrics
from .status import Status
from .upgrades import Upgrades
from .suggest import TITLE as FOR_YOU_TITLE, Suggester
from .watch import TITLE as WATCH_TITLE, Watcher
from .musicbrainz import MusicBrainz
from .notify import Devices, Notifier
from .slskd import Slskd
from .verify import Verifier
from .worker import Worker

log = logging.getLogger(__name__)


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


class NewDevice(BaseModel):
    endpoint: str
    p256dh: str | None = None  # Web Push keys from the app's UnifiedPush registration
    auth: str | None = None
    name: str | None = None
    features: list[str] = []  # what the app understands beyond notifications, e.g. "nowplaying"


class NewRequest(BaseModel):
    artist: str = ""
    album: str = ""
    release_group_mbid: str | None = None
    # Where it came from, for the Plex label on the From Crate shelf: request (default), picks, new release, for you
    origin: str | None = None


class ManyRequests(BaseModel):
    requests: list[NewRequest]


class UpgradeRequest(BaseModel):
    path: str              # the album folder, as the library index has it
    want: str = "flac"     # "flac" (a lossless copy) or "complete" (the whole album again, to fill gaps)


class Shared(BaseModel):
    text: str  # what Android's share sheet handed the app: usually a link, often with a title around it


class ArtistChoice(BaseModel):
    name: str          # the name the app looked up
    id: str            # the MusicBrainz artist it means
    artist_name: str = ""


def job_summary(db: D.DB, row) -> dict:
    j = {k: row[k] for k in row.keys() if k != "releases_json"}
    total = None
    if row["release_id"] and row["releases_json"]:
        rel = next((r for r in json.loads(row["releases_json"]) if r["id"] == row["release_id"]), None)
        total = len(rel["tracks"]) if rel else None
    j["tracks_total"] = total
    j["tracks_done"] = len(db.downloads(row["id"], status="done"))
    j["tracks_downloading"] = len(db.downloads(row["id"], status="active"))
    j["cover_url"] = (f"https://coverartarchive.org/release-group/{row['rg_mbid']}/front-250"
                      if row["rg_mbid"] else None)
    return j


def annotate(results: list[dict], library: Library | None, jobs: list, lidarr=None) -> list[dict]:
    """Marks search results already in the library, or already requested (the newest request wins), and (0.11)
    whether Lidarr has it or is after it ("has", "wanted" or None)."""
    by_mbid, by_name = {}, {}
    for j in sorted(jobs, key=lambda j: j["created_at"]):
        if j["status"] == D.CANCELLED:
            continue
        if j["rg_mbid"]:
            by_mbid[j["rg_mbid"]] = j
        k = name_key(j["artist"], j["album"])
        if k:
            by_name[k] = j
    for r in results:
        r["in_library"] = library.match(r.get("id"), r.get("artist"), r.get("title")) if library else None
        j = by_mbid.get(r.get("id")) or by_name.get(name_key(r.get("artist"), r.get("title")) or "")
        r["request_id"] = j["id"] if j else None
        r["request_status"] = j["status"] if j else None
        r["lidarr"] = lidarr.state(r.get("id")) if lidarr and lidarr.enabled else None
    return results


def create_app(settings: Settings | None = None, worker: Worker | None = None, start_worker: bool = True,
               access: AccessVerifier | None = None) -> FastAPI:
    s = settings or Settings()
    if s.public_host and not (s.access_team_domain and s.access_aud):
        # Fail closed: never serve the public hostname without the Access check.
        raise RuntimeError("CRATE_PUBLIC_HOST is set but CRATE_ACCESS_TEAM_DOMAIN / CRATE_ACCESS_AUD are not")
    if access is None and s.access_team_domain and s.access_aud:
        access = AccessVerifier(s.access_team_domain, s.access_aud)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        nonlocal worker
        if worker is None:
            worker = Worker(s, D.DB(s.db_path), Slskd(s.slskd_url, s.slskd_api_key),
                            MusicBrainz(s.musicbrainz_url, s.contact),
                            Notifier(s.ntfy_url, s.ntfy_topic, s.ntfy_token),
                            Verifier(s.duration_tolerance_s, s.acoustid_key))
        if getattr(worker.notifier, "devices", False) is None:
            worker.notifier.devices = Devices(worker.db)
        if worker.library is None:
            worker.library = Library(worker.db, s.import_dir, s.library_scan_hours)
        if getattr(worker, "picks", None) is None:
            worker.picks = Picks(worker.db)
        if getattr(worker, "catalogs", None) is None:
            worker.catalogs = Catalogs.default(s.discogs_token, s.itunes_country)
        if getattr(worker, "plex", None) is None:
            worker.plex = Plex(s.plex_url, s.plex_token, s.import_dir, s.plex_music_dir, s.plexamp_link)
        if getattr(worker, "plex_checks", None) is None:
            worker.plex_checks = PlexChecks(worker.db, worker.plex, worker.notifier, link=worker._link,
                                            shelf=s.plex_shelf)
        if getattr(worker, "lidarr", None) is None and s.lidarr_api_key:
            worker.lidarr = Lidarr(s.lidarr_url, s.lidarr_api_key)
        if getattr(worker, "tours", None) is None and s.ticketmaster_api_key:
            worker.tours = Tours(worker.db, s.ticketmaster_api_key, s.tour_places)
        if getattr(worker, "lyrics", None) is None and s.lyrics:
            worker.lyrics = Lyrics()
        if getattr(worker, "status", None) is None:
            worker.status = Status(s, worker.slskd, worker.plex, lidarr=worker.lidarr)
        if getattr(worker, "upgrades", None) is None:
            worker.upgrades = Upgrades(worker.db, worker.mb, worker.library, worker.plex, notifier=worker.notifier)
        if getattr(worker, "share", None) is None:
            worker.share = Share(itunes_country=s.itunes_country)
        if getattr(worker, "artists", None) is None:
            worker.artists = Artists(worker.db, worker.mb)
        if getattr(worker, "albums", None) is None:
            worker.albums = Albums(worker.db, worker.mb, worker.catalogs)
        if getattr(worker, "watcher", None) is None:
            worker.watcher = Watcher(worker.db, worker.mb, worker.library, worker.picks, worker.db, worker.notifier,
                                     every_days=s.watch_every_days, types=s.watch_types, plex=worker.plex)
        if getattr(worker, "suggester", None) is None:
            worker.suggester = Suggester(worker.db, worker.mb, worker.library, worker.picks, worker.db,
                                         worker.notifier, worker.plex, worker.artists)
        app.state.worker = worker
        tasks = [asyncio.create_task(worker.run_forever()), asyncio.create_task(worker.library.run_forever())] \
            if start_worker else []
        if worker.mb is not None:  # cheap when there's nothing to match, so it runs in tests too
            tasks.append(asyncio.create_task(worker.picks.run_forever(worker.mb, worker.catalogs)))
        if start_worker and s.watch_enabled:
            tasks.append(asyncio.create_task(worker.watcher.run_forever()))
        if start_worker and worker.mb is not None:
            tasks.append(asyncio.create_task(worker.upgrades.run_forever()))
        if start_worker and worker.lidarr:
            tasks.append(asyncio.create_task(worker.lidarr.run_forever()))
        if start_worker and s.watch_enabled and worker.mb is not None:
            tasks.append(asyncio.create_task(worker.suggester.run_forever()))
        if start_worker and worker.plex_checks:
            async def shelf_later():
                await asyncio.sleep(600)
                try:
                    await worker.plex_checks.backfill_shelf()
                except Exception:
                    log.exception("putting earlier albums on Plex's From Crate shelf failed")
            tasks.append(asyncio.create_task(shelf_later()))
        yield
        for t in tasks:
            t.cancel()

    app = FastAPI(title="crate", lifespan=lifespan)

    @app.middleware("http")
    async def cloudflare_access(request: Request, call_next):
        """Through the tunnel, a valid Access token is required on top of the API token."""
        if via_tunnel(request.headers, s.public_host):
            if access is None:
                return JSONResponse({"detail": "Remote access isn't set up on this server"}, status_code=403)
            r = await access.verify(token_from(request.headers))
            if not r.ok:
                log.warning("refused a request through the tunnel: %s", r.why)
                return JSONResponse({"detail": f"Cloudflare Access check failed ({r.why})"}, status_code=403)
        return await call_next(request)

    def auth(request: Request) -> None:
        if not s.api_token:
            return
        header = request.headers.get("authorization", "")
        if header == f"Bearer {s.api_token}" or request.query_params.get("token") == s.api_token:
            return
        raise HTTPException(401, "bad or missing token")

    def W(request: Request) -> Worker:
        return request.app.state.worker

    def get_job(w: Worker, job_id: int):
        row = w.db.job(job_id)
        if not row:
            raise HTTPException(404, "no such request")
        return row

    def create(w: Worker, req: NewRequest) -> tuple[dict, bool]:
        if req.release_group_mbid and ":" in req.release_group_mbid:
            req.release_group_mbid = None  # deezer:/itunes:/discogs: IDs: found again by name
        if not req.release_group_mbid and not (req.artist and req.album):
            raise HTTPException(422, "give artist and album, or release_group_mbid")
        existing = w.db.find_open_job(req.artist, req.album) if req.artist else None
        if existing:
            return job_summary(w.db, existing), False
        jid = w.db.create_job(req.artist or "?", req.album or "?", req.release_group_mbid)
        origin = req.origin if req.origin in ORIGIN_LABELS and req.origin != "upgrade" else "request"
        w.db.update_job(jid, origin=origin)
        if w.lidarr and w.lidarr.state(req.release_group_mbid) == "wanted":
            w.db.log(jid, "note: Lidarr is also looking for this album; whichever finds it first, the other will "
                          "see it in the library")
        return job_summary(w.db, w.db.job(jid)), True

    def pick_origin(title: str | None) -> str:
        return {WATCH_TITLE: "new release", FOR_YOU_TITLE: "for you"}.get(title or "", "picks")

    @app.get("/health")
    def health():
        return {"ok": True}

    @app.get("/status", dependencies=[Depends(auth)])
    async def status(w: Worker = Depends(W)):
        """Soulseek, the drives, Plex, the Mac's memory and Crate's own, each ok / warn / bad / unknown."""
        return await w.status.report()

    @app.get("/search", dependencies=[Depends(auth)])
    async def search(q: str, field: str = "any", type: str = "", year_from: int | None = None,
                     year_to: int | None = None, studio_only: bool = False, w: Worker = Depends(W)):
        """Albums on MusicBrainz matching free text, for the app's search screen.
        type: comma-separated primary types (album,ep,single); field: any | artist | album."""
        q = q.strip()
        if len(q) < 2:
            return []
        if field not in ("any", "artist", "album"):
            raise HTTPException(422, "field must be any, artist or album")
        try:
            results = await w.mb.search(q, field=field, types=[t for t in type.split(",") if t],
                                        year_from=year_from, year_to=year_to, studio_only=studio_only)
            mb_answered = True
        except httpx.HTTPError:
            results, mb_answered = [], False
        if not results:
            # MusicBrainz is busy, or doesn't know it (yet): try Deezer and Apple Music (each result has "source")
            wanted = {t.strip().lower() for t in type.split(",") if t.strip()}
            results = [a for a in await w.catalogs.search(q)
                       if not wanted or (a["type"] or "album").lower() in wanted]
            if not results and not mb_answered:
                raise HTTPException(503, "MusicBrainz is busy or down. Try again in a minute.")
        return annotate(results, w.library, w.db.jobs(limit=100000), w.lidarr)

    async def album_page(w: Worker, id_: str) -> dict:
        try:
            d = dict(await w.albums.get(id_))
        except LookupError as e:
            raise HTTPException(404, str(e))
        except httpx.HTTPStatusError as e:
            if e.response.status_code in (400, 404):
                raise HTTPException(404, "No such album")
            raise HTTPException(503, "Couldn't reach the catalogue. Try again in a minute.")
        except httpx.HTTPError:
            raise HTTPException(503, "Couldn't reach the catalogue. Try again in a minute.")
        mark = annotate([{"id": d["id"], "artist": d["artist"], "title": d["title"]}], w.library,
                        w.db.jobs(limit=100000), w.lidarr)[0]
        return d | {k: mark[k] for k in ("in_library", "request_id", "request_status", "lidarr")}

    @app.get("/artists", dependencies=[Depends(auth)])
    async def artist_page(name: str = "", id: str = "", w: Worker = Depends(W)):
        """An artist's albums and EPs, newest first, marked In library / requested. By MusicBrainz id, or by name:
        if the name could be several artists, {"choose": [...]} lists them (POST /artists/choose remembers one)."""
        name, id = name.strip(), id.strip()
        if not (name or id):
            raise HTTPException(422, "give name or id")
        try:
            if not id:
                id, choose = await w.artists.resolve(name)
                if not id:
                    return {"choose": choose, "name": name}
            page = await w.artists.page(id)
        except httpx.HTTPStatusError as e:
            if e.response.status_code in (400, 404):
                raise HTTPException(404, "No such artist on MusicBrainz")
            raise HTTPException(503, "MusicBrainz is busy or down. Try again in a minute.")
        except httpx.HTTPError:
            raise HTTPException(503, "MusicBrainz is busy or down. Try again in a minute.")
        albums = annotate([dict(a) for a in page["albums"]], w.library, w.db.jobs(limit=100000), w.lidarr)
        return {**page, "albums": albums, "tours": bool(w.tours),
                "in_library": sum(1 for a in albums if a["in_library"]),
                "gaps": sum(1 for a in albums if a["studio"] and a.get("type", "").startswith("Album")
                            and not a["in_library"] and not a["request_id"])}

    @app.post("/share", dependencies=[Depends(auth)])
    async def share(body: Shared, w: Worker = Depends(W)):
        """Share to Crate: the album a shared Spotify, Apple Music, Bandcamp, Deezer, Tidal or YouTube link is about,
        with its catalogue id when one is found ({"found": false} if the link can't be read; the app then searches
        for the text instead)."""
        got = await w.share.resolve(body.text[:2000])
        if not got:
            return {"found": False}
        out = {"found": True, "artist": got["artist"], "album": got.get("album"), "track": got.get("track"),
               "source": got["source"], "id": None}
        if got.get("album"):
            try:
                out["id"] = await w.albums.find_id(got["artist"], got["album"])
            except httpx.HTTPError:
                pass  # the album page looks it up again by name
        return out

    @app.get("/artists/tours", dependencies=[Depends(auth)])
    async def artist_tours(name: str, w: Worker = Depends(W)):
        """Upcoming shows near you (Ticketmaster), soonest first: {"enabled", "shows": [...]}."""
        if not w.tours:
            return {"enabled": False, "shows": []}
        try:
            return {"enabled": True, "shows": await w.tours.for_artist(name.strip())}
        except httpx.HTTPError:
            raise HTTPException(503, "Couldn't reach Ticketmaster. Try again later.")

    @app.post("/artists/choose", dependencies=[Depends(auth)])
    def artist_choose(c: ArtistChoice, w: Worker = Depends(W)):
        w.artists.remember_choice(c.name, c.id, c.artist_name or c.name)
        return {"ok": True}

    @app.post("/requests/many", dependencies=[Depends(auth)], status_code=201)
    def new_requests(body: ManyRequests, w: Worker = Depends(W)):
        """Several at once (an artist page's Get the gaps). Ones already asked for are left as they are."""
        if len(body.requests) > 100:
            raise HTTPException(422, "at most 100 at a time")
        made = [create(w, r) for r in body.requests]
        return {"created": sum(1 for _, new in made if new), "existing": sum(1 for _, new in made if not new),
                "requests": [j for j, _ in made]}

    @app.get("/albums", dependencies=[Depends(auth)])
    async def album_by_name(artist: str, album: str, w: Worker = Depends(W)):
        """Album details by name: MusicBrainz first, then Deezer, Apple Music and Discogs."""
        try:
            id_ = await w.albums.find_id(artist.strip(), album.strip())
        except httpx.HTTPError:
            raise HTTPException(503, "MusicBrainz is busy or down. Try again in a minute.")
        if not id_:
            raise HTTPException(404, "Not on MusicBrainz, Deezer or Apple Music. Crate can still look on Soulseek.")
        return await album_page(w, id_)

    @app.get("/albums/{album_id}", dependencies=[Depends(auth)])
    async def album_by_id(album_id: str, w: Worker = Depends(W)):
        """Album details: a MusicBrainz release-group ID, or deezer:<id>, itunes:<id>, discogs:<id>.
        The tracklist (of the main edition), type, date, label, other editions, and In library / requested."""
        return await album_page(w, album_id)

    def devices(w: Worker) -> Devices:
        d = getattr(w.notifier, "devices", None)
        if d is None:
            raise HTTPException(503, "notifications aren't set up on this server")
        return d

    @app.post("/devices", dependencies=[Depends(auth)])
    def add_device(dev: NewDevice, w: Worker = Depends(W)):
        """A phone's UnifiedPush endpoint. Status changes go to it from now on (instead of the ntfy topic)."""
        if not dev.endpoint.startswith(("https://", "http://")):
            raise HTTPException(422, "endpoint must be an http(s) URL")
        if bool(dev.p256dh) != bool(dev.auth):
            raise HTTPException(422, "send both p256dh and auth, or neither")
        d = devices(w).add(dev.endpoint, dev.p256dh, dev.auth, dev.name, dev.features)
        return {"id": d["id"], "devices": len(devices(w).all())}

    @app.delete("/devices", dependencies=[Depends(auth)])
    def remove_device(endpoint: str, w: Worker = Depends(W)):
        return {"removed": devices(w).remove(endpoint), "devices": len(devices(w).all())}

    @app.post("/notifications/test", dependencies=[Depends(auth)])
    async def test_notification(w: Worker = Depends(W)):
        """Sends a test notification to every registered phone."""
        n = len(devices(w).all())
        if not n:
            return {"devices": 0, "delivered": 0}
        delivered = await w.notifier.push({"v": 1, "kind": "test", "title": "Crate notifications work",
                                           "body": "You'll hear from Crate here when something changes."})
        return {"devices": n, "delivered": delivered}

    @app.post("/picks", dependencies=[Depends(auth)])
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
            n = len(picks)
            body = ", ".join(f"{p['artist']} – {p['album']}" for p in picks[:6]) + (f" and {n - 6} more" if n > 6 else "")
            head = f"{title}: {n} {'pick' if n == 1 else 'picks'}"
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
        marks = annotate([{"id": p["rg_mbid"], "artist": p["artist"], "title": p["album"]} for p in rows],
                         w.library, w.db.jobs(limit=100000), w.lidarr)
        return [{
            "id": p["id"], "artist": p["artist"], "album": p["album"], "mbid": p["rg_mbid"],
            "blurb": p["blurb"], "score": p["score"], "outlet": p["outlet"], "review_url": p["review_url"],
            "release_date": p["release_date"], "type": p["type"],
            "cover_url": f"https://coverartarchive.org/release-group/{p['rg_mbid']}/front-250"
                         if p["rg_mbid"] else p["alt_cover"],
            "album_id": p["rg_mbid"] or p["alt_id"],
            "in_library": m["in_library"], "request_id": m["request_id"], "request_status": m["request_status"],
            "lidarr": m["lidarr"],
        } for p, m in zip(rows, marks)]

    def find_issue(w: Worker, week: str | None, title: str | None) -> tuple[list[dict], str | None, str | None]:
        """The issue asked for: by date and name, by date alone (its first issue), or the newest."""
        issues = w.picks.issues()
        hit = next((i for i in issues if (not week or i["week"] == week) and (not title or i["title"] == title)),
                   None)
        return issues, (hit["week"] if hit else week), (hit["title"] if hit else title)

    @app.get("/picks/issues", dependencies=[Depends(auth)])
    def picks_issues(w: Worker = Depends(W)):
        """Just the list of issues, newest first: cheap, for the app's "new picks" badge."""
        return w.picks.issues()

    @app.get("/picks", dependencies=[Depends(auth)])
    def get_picks(week: str | None = None, title: str | None = None, w: Worker = Depends(W)):
        """An issue's picks (the newest by default), marked In library / requested like search results."""
        issues, week, title = find_issue(w, week, title)
        rows = w.picks.issue(week, title) if week and title else []
        weeks = list(dict.fromkeys(i["week"] for i in issues))
        return {"weeks": weeks, "issues": issues, "week": week, "title": title, "picks": pick_out(w, rows)}

    @app.post("/picks/get", dependencies=[Depends(auth)])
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

    @app.post("/picks/{pick_id}/hide", dependencies=[Depends(auth)])
    def hide_pick(pick_id: int, hidden: bool = True, w: Worker = Depends(W)):
        """Not interested: hides a pick, and the new-release check won't suggest it again. hidden=false undoes it."""
        if not w.picks.hide(pick_id, hidden):
            raise HTTPException(404, "no such pick")
        return {"id": pick_id, "hidden": hidden}

    @app.get("/watch", dependencies=[Depends(auth)])
    def watch_status(w: Worker = Depends(W)):
        """The new-release check: when it last ran, what it found, and progress while it runs."""
        return {**w.watcher.status(), "enabled": s.watch_enabled}

    @app.post("/watch/run", dependencies=[Depends(auth)], status_code=202)
    async def watch_run(w: Worker = Depends(W)):
        """Checks your artists for new releases now, in the background."""
        w.watcher.start()
        return {**w.watcher.status(), "enabled": s.watch_enabled}

    @app.get("/plex", dependencies=[Depends(auth)])
    async def plex_album(artist: str, album: str, w: Worker = Depends(W)):
        """Where to play an album: {"enabled", "url"}. url is null if Plex isn't set up or doesn't have it yet."""
        p = getattr(w, "plex", None)
        if not p or not p.enabled:
            return {"enabled": False, "url": None}
        found = await p.find_album(artist.strip(), album.strip())
        return {"enabled": True, "url": found["url"] if found else None}

    @app.get("/nowplaying", dependencies=[Depends(auth)])
    async def now_playing(art: int = 240, w: Worker = Depends(W)):
        """For the phone's widget: what Plex is playing (covers inline, `art` pixels square, up to 800), and what
        Crate is downloading."""
        p = getattr(w, "plex", None)
        sessions, error = [], None
        if p and p.enabled:
            try:
                sessions = await p.now_playing(art_size=max(64, min(art, 800)))
            except (httpx.HTTPError, ValueError):
                error = "Can't reach Plex"
        for x in sessions:
            x["upgrade"] = upgrade_offer(w, x.pop("file", None))
            x.pop("codec", None)
        downloading = [{"id": j["id"], "artist": j["artist"], "album": j["album"],
                        "tracks_done": j["tracks_done"], "tracks_total": j["tracks_total"]}
                       for j in (job_summary(w.db, r) for r in w.db.jobs(D.DOWNLOADING))]
        # live: Plex's webhook has been heard from lately, so the widget gets a push on every change and can check
        # far less often itself
        live = bool(p and p.enabled and p.last_webhook_at and w.clock() - p.last_webhook_at < 86400)
        return {"enabled": bool(p and p.enabled), "error": error, "sessions": sessions, "downloading": downloading,
                "live": live}

    def upgrade_offer(w: Worker, file: str | None) -> dict | None:
        """For what's playing: {"want": "flac"|"complete", "path"} when the album in the library is lossy or missing
        tracks, with the request if one's open; None when there's nothing to offer (or Plex's path isn't Crate's)."""
        if not file or not w.library:
            return None
        folder = Path(file).parent
        a = w.library.album_at(str(folder)) or w.library.album_at(str(folder.parent))  # tracks may be in CD 01/
        if not a:
            return None
        if a["lossless"] == 0:
            want = "flac"
        else:
            m = w.db.c.execute("SELECT min_tracks FROM library_mb WHERE path=?", (a["path"],)).fetchone()
            if not (m and m[0] and a["tracks"] is not None and a["tracks"] < m[0]):
                return None
            want = "complete"
        asked = w.upgrades._open_upgrades().get(a["path"], {}) if getattr(w, "upgrades", None) else {}
        return {"want": want, "path": a["path"], **asked}

    def webhook_key() -> str:
        """The webhook's ?key=, made from the API token (Plex can't send Crate's Authorization header)."""
        return hmac.new(s.api_token.encode(), b"plex-webhook", hashlib.sha256).hexdigest()[:32] if s.api_token else ""

    def webhook_url() -> str:
        base = s.plex_webhook_url or f"http://localhost:{s.port}/plex/webhook"
        return f"{base}?key={webhook_key()}" if webhook_key() else base

    MEDIA_EVENTS = {"media.play", "media.pause", "media.resume", "media.stop"}

    @app.post("/plex/webhook")
    async def plex_webhook(request: Request, background: BackgroundTasks, key: str = "", w: Worker = Depends(W)):
        """Plex (Plex Pass) calls this on playback and library events: playback changes wake the phones' widgets,
        and a newly added album has its import check brought forward."""
        if not hmac.compare_digest(key, webhook_key()):
            raise HTTPException(401, "bad or missing key")
        body = await request.body()
        if len(body) > 8_000_000:
            raise HTTPException(413, "too big")
        p = getattr(w, "plex", None)
        event = Plex.webhook_payload(body, request.headers.get("content-type", ""))
        if not event or not p:
            raise HTTPException(400, "not a Plex webhook")
        p.last_webhook_at = w.clock()
        kind, m = event.get("event", ""), event.get("Metadata") or {}
        if kind in MEDIA_EVENTS and m.get("type") == "track":
            background.add_task(w.notifier.send, "", "", kind="nowplaying", ttl=120, feature="nowplaying")
            return {"ok": True, "did": "nowplaying"}
        if kind == "library.new" and m.get("type") in ("album", "track") and w.plex_checks:
            album = m.get("title") if m["type"] == "album" else m.get("parentTitle")
            artist = m.get("parentTitle") if m["type"] == "album" else m.get("grandparentTitle")
            return {"ok": True, "did": "checks", "checks": w.plex_checks.added(artist or "", album or "")}
        return {"ok": True, "did": None}

    @app.get("/plex/webhook", dependencies=[Depends(auth)])
    async def plex_webhook_status(w: Worker = Depends(W)):
        """Whether Plex calls Crate on playback (instant widget updates), and when it last did."""
        p = getattr(w, "plex", None)
        if not p or not p.enabled:
            return {"enabled": False, "registered": False, "last_event_at": None}
        try:
            registered = await p.webhook_registered(webhook_url())
        except httpx.HTTPError:
            registered = None
        return {"enabled": True, "registered": registered, "last_event_at": p.last_webhook_at or None}

    @app.post("/plex/webhook/setup", dependencies=[Depends(auth)])
    async def plex_webhook_setup(w: Worker = Depends(W)):
        """Adds Crate's webhook to the Plex account (needs Plex Pass), keeping any webhooks already there."""
        p = getattr(w, "plex", None)
        if not p or not p.enabled:
            raise HTTPException(409, "Plex isn't set up on the server")
        try:
            return {"ok": True, "result": await p.add_webhook(webhook_url())}
        except RuntimeError as e:
            raise HTTPException(502, str(e))
        except httpx.HTTPStatusError as e:
            raise HTTPException(502, f"Plex refused (HTTP {e.response.status_code}); webhooks need Plex Pass")
        except httpx.HTTPError:
            raise HTTPException(502, "Can't reach plex.tv")

    @app.post("/nowplaying/{player_id}/{command}", dependencies=[Depends(auth)])
    async def now_playing_command(player_id: str, command: str, w: Worker = Depends(W)):
        p = getattr(w, "plex", None)
        if not p or not p.enabled:
            raise HTTPException(409, "Plex isn't set up on the server")
        if command not in p.COMMANDS:
            raise HTTPException(400, f"Unknown command (use {', '.join(p.COMMANDS)})")
        try:
            return {"ok": True, "via": await p.command(player_id, command)}
        except LookupError as e:
            raise HTTPException(502, str(e))

    @app.get("/library/upgrades", dependencies=[Depends(auth)])
    async def library_upgrades(w: Worker = Depends(W)):
        """Albums only in a lossy format, and albums missing tracks (from MusicBrainz, checked in the background),
        most played in Plex first."""
        return await w.upgrades.list()

    @app.get("/library/unplayed", dependencies=[Depends(auth)])
    async def library_unplayed(w: Worker = Depends(W)):
        """Albums Crate filed over a month ago that you've never played in Plex, oldest first."""
        return await w.upgrades.unplayed()

    @app.post("/library/upgrade", dependencies=[Depends(auth)], status_code=201)
    def library_upgrade(req: UpgradeRequest, w: Worker = Depends(W)):
        try:
            job, new = w.upgrades.request(req.path, req.want)
        except LookupError as e:
            raise HTTPException(404, str(e))
        except ValueError as e:
            raise HTTPException(422, str(e))
        return {**job_summary(w.db, w.db.job(job["id"])), "new": new}

    @app.get("/library/status", dependencies=[Depends(auth)])
    def library_status(w: Worker = Depends(W)):
        """Album count, when the library was last scanned, and progress while a scan runs."""
        return w.library.status()

    @app.post("/library/scan", dependencies=[Depends(auth)], status_code=202)
    async def library_scan(w: Worker = Depends(W)):
        """Rescans the library in the background (only changed folders are re-read)."""
        w.library.start_scan()
        return w.library.status()

    @app.post("/requests", dependencies=[Depends(auth)], status_code=201)
    def new_request(req: NewRequest, w: Worker = Depends(W)):
        job, _ = create(w, req)
        return job

    @app.get("/add", dependencies=[Depends(auth)], response_class=PlainTextResponse)
    def add_via_link(artist: str = "", album: str = "", mbid: str | None = None, w: Worker = Depends(W)):
        """For a tap-to-request link in an ntfy notification or a browser bookmark."""
        job, created = create(w, NewRequest(artist=artist, album=album, release_group_mbid=mbid))
        return f"{'Queued' if created else 'Already requested'}: {job['artist']} – {job['album']} (#{job['id']})"

    @app.get("/requests", dependencies=[Depends(auth)])
    def list_requests(status: str | None = None, w: Worker = Depends(W)):
        return [job_summary(w.db, r) for r in w.db.jobs(status)]

    @app.get("/requests/{job_id}", dependencies=[Depends(auth)])
    def request_detail(job_id: int, w: Worker = Depends(W)):
        row = get_job(w, job_id)
        cands = [{k: c[k] for k in c.keys() if k != "files_json"}
                 | {"breakdown": json.loads(c["breakdown_json"]), "file_count": len(json.loads(c["files_json"]))}
                 for c in w.db.candidates(job_id, row["round"])]
        for c in cands:
            c.pop("breakdown_json")
        return {
            **job_summary(w.db, row),
            "candidates": cands,
            "downloads": [dict(d) for d in w.db.downloads(job_id)],
            "events": [dict(e) for e in w.db.events(job_id)],
        }

    @app.post("/requests/{job_id}/retry", dependencies=[Depends(auth)])
    def retry(job_id: int, w: Worker = Depends(W)):
        row = get_job(w, job_id)
        if row["status"] in (D.DOWNLOADING, D.RESOLVING, D.SEARCHING, D.NOT_RELEASED):
            raise HTTPException(409, f"already {row['status']}")
        fields = {}
        if row["source"] and not w.db.downloads(job_id, status="done"):
            # Not from MusicBrainz: look it up again from the start, in case MusicBrainz (or a catalogue) has it now
            fields = {"source": None, "releases_json": None, "release_id": None}
        w.db.update_job(job_id, status=D.QUEUED, next_attempt_at=None, reason=None,
                        round=row["round"] + (1 if row["status"] != D.QUEUED else 0), **fields)
        w.db.log(job_id, "retry requested")
        return job_summary(w.db, w.db.job(job_id))

    @app.post("/requests/{job_id}/candidates/{cid}/pick", dependencies=[Depends(auth)])
    async def pick(job_id: int, cid: int, w: Worker = Depends(W)):
        get_job(w, job_id)
        c = w.db.candidate(cid)
        if not c or c["job_id"] != job_id:
            raise HTTPException(404, "no such candidate")
        await w.pick(job_id, cid)
        return job_summary(w.db, w.db.job(job_id))

    @app.delete("/requests/{job_id}", dependencies=[Depends(auth)])
    async def cancel(job_id: int, w: Worker = Depends(W)):
        get_job(w, job_id)
        await w.cancel(job_id)
        return job_summary(w.db, w.db.job(job_id))

    return app


def main() -> None:
    import uvicorn
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    s = Settings()
    uvicorn.run(create_app(s), host="0.0.0.0", port=s.port)


if __name__ == "__main__":
    main()
