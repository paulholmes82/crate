"""Requests: asking for albums, following them, and stepping in when one needs a hand."""

from __future__ import annotations

import json

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel

from .. import db as D
from ..worker import Worker
from .common import NewRequest, W, auth, create, get_job, job_summary

router = APIRouter(dependencies=[Depends(auth)])


class ManyRequests(BaseModel):
    requests: list[NewRequest]


@router.post("/requests/many", status_code=201)
def new_requests(body: ManyRequests, w: Worker = Depends(W)):
    """Several at once (an artist page's Get the gaps). Ones already asked for are left as they are."""
    if len(body.requests) > 100:
        raise HTTPException(422, "at most 100 at a time")
    made = [create(w, r) for r in body.requests]
    return {"created": sum(1 for _, new in made if new), "existing": sum(1 for _, new in made if not new),
            "requests": [j for j, _ in made]}


@router.post("/requests", status_code=201)
def new_request(req: NewRequest, w: Worker = Depends(W)):
    job, _ = create(w, req)
    return job


@router.get("/add", response_class=PlainTextResponse)
def add_via_link(artist: str = "", album: str = "", mbid: str | None = None, w: Worker = Depends(W)):
    """For a tap-to-request link in an ntfy notification or a browser bookmark."""
    job, created = create(w, NewRequest(artist=artist, album=album, release_group_mbid=mbid))
    return f"{'Queued' if created else 'Already requested'}: {job['artist']} – {job['album']} (#{job['id']})"


@router.get("/requests")
def list_requests(status: str | None = None, w: Worker = Depends(W)):
    return [job_summary(w.db, r) for r in w.db.jobs(status)]


@router.get("/requests/{job_id}")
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


@router.post("/requests/{job_id}/retry")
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


@router.post("/requests/{job_id}/candidates/{cid}/pick")
async def pick(job_id: int, cid: int, w: Worker = Depends(W)):
    get_job(w, job_id)
    c = w.db.candidate(cid)
    if not c or c["job_id"] != job_id:
        raise HTTPException(404, "no such candidate")
    await w.pick(job_id, cid)
    return job_summary(w.db, w.db.job(job_id))


@router.delete("/requests/{job_id}")
async def cancel(job_id: int, w: Worker = Depends(W)):
    get_job(w, job_id)
    await w.cancel(job_id)
    return job_summary(w.db, w.db.job(job_id))
