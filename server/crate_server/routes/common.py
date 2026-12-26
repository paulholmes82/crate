"""What the routes share: the token check, the worker, and how requests and albums look to the app."""

from __future__ import annotations

import contextlib
import hmac
import json

import httpx
from fastapi import HTTPException, Request
from pydantic import BaseModel

from .. import db as D
from ..library import Library, key as name_key
from ..musicbrainz import cover_url
from ..plexcheck import ORIGIN_LABELS
from ..worker import Worker


class NewRequest(BaseModel):
    artist: str = ""
    album: str = ""
    release_group_mbid: str | None = None
    # Where it came from, for the Plex label on the From Crate shelf: request (default), picks, new release, for you
    origin: str | None = None


def auth(request: Request) -> None:
    token = request.app.state.settings.api_token
    if not token:
        return
    given = (request.headers.get("authorization", "").removeprefix("Bearer "), request.query_params.get("token") or "")
    if not any(hmac.compare_digest(g.encode(), token.encode()) for g in given):
        raise HTTPException(401, "bad or missing token")


def W(request: Request) -> Worker:
    return request.app.state.worker


@contextlib.contextmanager
def or_unavailable(detail: str, not_found: str | None = None, status: int = 503):
    """An outside service that can't be reached is a 503 with this message; with not_found, one that says there's no
    such thing is a 404."""
    try:
        yield
    except httpx.HTTPError as e:
        if not_found and isinstance(e, httpx.HTTPStatusError) and e.response.status_code in (400, 404):
            raise HTTPException(404, not_found) from e
        raise HTTPException(status, detail) from e


def job_summary(db: D.DB, row) -> dict:
    j = {k: row[k] for k in row.keys() if k != "releases_json"}
    total = None
    if row["release_id"] and row["releases_json"]:
        rel = next((r for r in json.loads(row["releases_json"]) if r["id"] == row["release_id"]), None)
        total = len(rel["tracks"]) if rel else None
    j["tracks_total"] = total
    j["tracks_done"] = len(db.downloads(row["id"], status="done"))
    j["tracks_downloading"] = len(db.downloads(row["id"], status="active"))
    j["cover_url"] = cover_url(row["rg_mbid"])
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


def mark(w: Worker, albums: list[dict]) -> list[dict]:
    """annotate(), against this server's library, requests and Lidarr."""
    return annotate(albums, w.library, w.db.jobs(limit=100000), w.lidarr)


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
    existing = w.db.find_open_job(req.artist, req.album, req.release_group_mbid)
    if existing:
        return job_summary(w.db, existing), False
    jid = w.db.create_job(req.artist or "?", req.album or "?", req.release_group_mbid)
    origin = req.origin if req.origin in ORIGIN_LABELS and req.origin != "upgrade" else "request"
    w.db.update_job(jid, origin=origin)
    if w.lidarr and w.lidarr.state(req.release_group_mbid) == "wanted":
        w.db.log(jid, "note: Lidarr is also looking for this album; whichever finds it first, the other will "
                      "see it in the library")
    return job_summary(w.db, w.db.job(jid)), True
