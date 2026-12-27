"""Finding albums: search, artist pages, album pages, and links shared from other apps."""

from __future__ import annotations

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from ..worker import Worker
from .common import W, auth, mark, or_unavailable

MB_BUSY = "MusicBrainz is busy or down. Try again in a minute."
CATALOGUE_DOWN = "Couldn't reach the catalogue. Try again in a minute."

router = APIRouter(dependencies=[Depends(auth)])


class Shared(BaseModel):
    text: str  # what Android's share sheet handed the app: usually a link, often with a title around it


class ArtistChoice(BaseModel):
    name: str          # the name the app looked up
    id: str            # the MusicBrainz artist it means
    artist_name: str = ""


class AutoGet(BaseModel):
    id: str = Field(min_length=1)    # the MusicBrainz artist
    name: str = Field(min_length=1)
    on: bool


@router.get("/search")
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
            raise HTTPException(503, MB_BUSY)
    return mark(w, results)


async def album_page(w: Worker, id_: str) -> dict:
    try:
        with or_unavailable(CATALOGUE_DOWN, not_found="No such album"):
            d = dict(await w.albums.get(id_))
    except LookupError as e:
        raise HTTPException(404, str(e)) from e
    marks = mark(w, [{"id": d["id"], "artist": d["artist"], "title": d["title"]}])[0]
    return d | {k: marks[k] for k in ("in_library", "request_id", "request_status", "lidarr")}


@router.get("/artists")
async def artist_page(request: Request, name: str = "", id: str = "", w: Worker = Depends(W)):
    """An artist's albums and EPs, newest first, marked In library / requested. By MusicBrainz id, or by name:
    if the name could be several artists, {"choose": [...]} lists them (POST /artists/choose remembers one)."""
    name, id = name.strip(), id.strip()
    if not (name or id):
        raise HTTPException(422, "give name or id")
    with or_unavailable(MB_BUSY, not_found="No such artist on MusicBrainz"):
        if not id:
            id, choose = await w.artists.resolve(name)
            if not id:
                return {"choose": choose, "name": name}
        page = await w.artists.page(id)
    albums = mark(w, [dict(a) for a in page["albums"]])
    # auto_get: null when the weekly check is off, as it would do nothing
    watching = request.app.state.settings.watch_enabled
    return {**page, "albums": albums, "tours": bool(w.tours),
            "auto_get": w.watcher.is_auto(page["id"]) if watching else None,
            "in_library": sum(1 for a in albums if a["in_library"]),
            "gaps": sum(1 for a in albums if a["studio"] and a.get("type", "").startswith("Album")
                        and not a["in_library"] and not a["request_id"])}


@router.post("/share")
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


@router.get("/artists/tours")
async def artist_tours(name: str, w: Worker = Depends(W)):
    """Upcoming shows near you (Ticketmaster), soonest first: {"enabled", "shows": [...]}."""
    if not w.tours:
        return {"enabled": False, "shows": []}
    with or_unavailable("Couldn't reach Ticketmaster. Try again later."):
        return {"enabled": True, "shows": await w.tours.for_artist(name.strip())}


@router.post("/artists/auto")
def artist_auto(a: AutoGet, w: Worker = Depends(W)):
    """Auto-get: request this artist's new albums and EPs without asking, or stop (on=false)."""
    w.watcher.set_auto(a.id, a.name.strip(), a.on)
    return {"id": a.id, "on": a.on}


@router.post("/artists/choose")
def artist_choose(c: ArtistChoice, w: Worker = Depends(W)):
    w.artists.remember_choice(c.name, c.id, c.artist_name or c.name)
    return {"ok": True}


@router.get("/albums")
async def album_by_name(artist: str, album: str, w: Worker = Depends(W)):
    """Album details by name: MusicBrainz first, then Deezer, Apple Music and Discogs."""
    with or_unavailable(MB_BUSY):
        id_ = await w.albums.find_id(artist.strip(), album.strip())
    if not id_:
        raise HTTPException(404, "Not on MusicBrainz, Deezer or Apple Music. Crate can still look on Soulseek.")
    return await album_page(w, id_)


@router.get("/albums/{album_id}")
async def album_by_id(album_id: str, w: Worker = Depends(W)):
    """Album details: a MusicBrainz release-group ID, or deezer:<id>, itunes:<id>, discogs:<id>.
    The tracklist (of the main edition), type, date, label, other editions, and In library / requested."""
    return await album_page(w, album_id)
