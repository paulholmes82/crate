"""The library index, and upgrades to what's in it."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from .. import duplicates
from ..worker import Worker
from .common import W, auth, job_summary

router = APIRouter(dependencies=[Depends(auth)])


class UpgradeRequest(BaseModel):
    path: str              # the album folder, as the library index has it
    want: str = "flac"     # "flac" (a lossless copy) or "complete" (the whole album again, to fill gaps)


@router.get("/library/upgrades")
async def library_upgrades(w: Worker = Depends(W)):
    """Albums only in a lossy format, and albums missing tracks (from MusicBrainz, checked in the background),
    most played in Plex first."""
    return await w.upgrades.list()


@router.get("/library/unplayed")
async def library_unplayed(w: Worker = Depends(W)):
    """Albums Crate filed over a month ago that you've never played in Plex, oldest first."""
    return await w.upgrades.unplayed()


@router.get("/library/duplicates")
async def library_duplicates(w: Worker = Depends(W)):
    """Albums in the library more than once, each group's best copy first. "certain" is false when they only share
    a name and could be different albums."""
    return {"albums": duplicates.find(w.db.c, str(w.library.root), await w.upgrades.plays())}


@router.post("/library/upgrade", status_code=201)
def library_upgrade(req: UpgradeRequest, w: Worker = Depends(W)):
    try:
        job, new = w.upgrades.request(req.path, req.want)
    except LookupError as e:
        raise HTTPException(404, str(e)) from e
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
    return {**job_summary(w.db, w.db.job(job["id"])), "new": new}


@router.get("/library/status")
def library_status(w: Worker = Depends(W)):
    """Album count, when the library was last scanned, and progress while a scan runs."""
    return w.library.status()


@router.post("/library/scan", status_code=202)
async def library_scan(w: Worker = Depends(W)):
    """Rescans the library in the background (only changed folders are re-read)."""
    w.library.start_scan()
    return w.library.status()
