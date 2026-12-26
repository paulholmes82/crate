"""Phones that get push notifications."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from ..notify import Devices
from ..worker import Worker
from .common import W, auth

router = APIRouter(dependencies=[Depends(auth)])


class NewDevice(BaseModel):
    endpoint: str
    p256dh: str | None = None  # Web Push keys from the app's UnifiedPush registration
    auth: str | None = None
    name: str | None = None
    features: list[str] = []  # what the app understands beyond notifications, e.g. "nowplaying"


def devices(w: Worker) -> Devices:
    d = getattr(w.notifier, "devices", None)
    if d is None:
        raise HTTPException(503, "notifications aren't set up on this server")
    return d


@router.post("/devices")
def add_device(dev: NewDevice, w: Worker = Depends(W)):
    """A phone's UnifiedPush endpoint. Status changes go to it from now on (instead of the ntfy topic)."""
    if not dev.endpoint.startswith(("https://", "http://")):
        raise HTTPException(422, "endpoint must be an http(s) URL")
    if bool(dev.p256dh) != bool(dev.auth):
        raise HTTPException(422, "send both p256dh and auth, or neither")
    d = devices(w).add(dev.endpoint, dev.p256dh, dev.auth, dev.name, dev.features)
    return {"id": d["id"], "devices": len(devices(w).all())}


@router.delete("/devices")
def remove_device(endpoint: str, w: Worker = Depends(W)):
    return {"removed": devices(w).remove(endpoint), "devices": len(devices(w).all())}


@router.post("/notifications/test")
async def test_notification(w: Worker = Depends(W)):
    """Sends a test notification to every registered phone."""
    n = len(devices(w).all())
    if not n:
        return {"devices": 0, "delivered": 0}
    delivered = await w.notifier.push({"v": 1, "kind": "test", "title": "Crate notifications work",
                                       "body": "You'll hear from Crate here when something changes."})
    return {"devices": n, "delivered": delivered}
