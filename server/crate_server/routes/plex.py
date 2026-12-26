"""Plex: links to play an album, what's playing (for the phone's widget), and Plex's webhook."""

from __future__ import annotations

import hashlib
import hmac
from pathlib import Path

import httpx
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request

from .. import db as D
from ..config import Settings
from ..plex import Plex
from ..worker import Worker
from .common import W, auth, job_summary

router = APIRouter(dependencies=[Depends(auth)])
webhook = APIRouter()  # Plex can't send Crate's token: checked by its ?key= instead

MEDIA_EVENTS = {"media.play", "media.pause", "media.resume", "media.stop"}


@router.get("/plex")
async def plex_album(artist: str, album: str, w: Worker = Depends(W)):
    """Where to play an album: {"enabled", "url"}. url is null if Plex isn't set up or doesn't have it yet."""
    p = w.plex
    if not p or not p.enabled:
        return {"enabled": False, "url": None}
    found = await p.find_album(artist.strip(), album.strip())
    return {"enabled": True, "url": found["url"] if found else None}


@router.get("/nowplaying")
async def now_playing(art: int = 240, w: Worker = Depends(W)):
    """For the phone's widget: what Plex is playing (covers inline, `art` pixels square, up to 800), and what
    Crate is downloading."""
    p = w.plex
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
    asked = w.upgrades._open_upgrades().get(a["path"], {}) if w.upgrades else {}
    return {"want": want, "path": a["path"], **asked}


def webhook_key(s: Settings) -> str:
    """The webhook's ?key=, made from the API token (Plex can't send Crate's Authorization header)."""
    return hmac.new(s.api_token.encode(), b"plex-webhook", hashlib.sha256).hexdigest()[:32] if s.api_token else ""


def webhook_url(s: Settings) -> str:
    base = s.plex_webhook_url or f"http://localhost:{s.port}/plex/webhook"
    return f"{base}?key={webhook_key(s)}" if s.api_token else base


@webhook.post("/plex/webhook")
async def plex_webhook(request: Request, background: BackgroundTasks, key: str = "", w: Worker = Depends(W)):
    """Plex (Plex Pass) calls this on playback and library events: playback changes wake the phones' widgets,
    and a newly added album has its import check brought forward."""
    if not hmac.compare_digest(key.encode(), webhook_key(request.app.state.settings).encode()):
        raise HTTPException(401, "bad or missing key")
    body = await request.body()
    if len(body) > 8_000_000:
        raise HTTPException(413, "too big")
    p = w.plex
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


@router.get("/plex/webhook")
async def plex_webhook_status(request: Request, w: Worker = Depends(W)):
    """Whether Plex calls Crate on playback (instant widget updates), and when it last did."""
    p = w.plex
    if not p or not p.enabled:
        return {"enabled": False, "registered": False, "last_event_at": None}
    try:
        registered = await p.webhook_registered(webhook_url(request.app.state.settings))
    except httpx.HTTPError:
        registered = None
    return {"enabled": True, "registered": registered, "last_event_at": p.last_webhook_at or None}


@router.post("/plex/webhook/setup")
async def plex_webhook_setup(request: Request, w: Worker = Depends(W)):
    """Adds Crate's webhook to the Plex account (needs Plex Pass), keeping any webhooks already there."""
    p = w.plex
    if not p or not p.enabled:
        raise HTTPException(409, "Plex isn't set up on the server")
    try:
        return {"ok": True, "result": await p.add_webhook(webhook_url(request.app.state.settings))}
    except RuntimeError as e:
        raise HTTPException(502, str(e)) from e
    except httpx.HTTPStatusError as e:
        raise HTTPException(502, f"Plex refused (HTTP {e.response.status_code}); webhooks need Plex Pass") from e
    except httpx.HTTPError as e:
        raise HTTPException(502, "Can't reach plex.tv") from e


@router.post("/nowplaying/{player_id}/{command}")
async def now_playing_command(player_id: str, command: str, w: Worker = Depends(W)):
    p = w.plex
    if not p or not p.enabled:
        raise HTTPException(409, "Plex isn't set up on the server")
    if command not in p.COMMANDS:
        raise HTTPException(400, f"Unknown command (use {', '.join(p.COMMANDS)})")
    try:
        return {"ok": True, "via": await p.command(player_id, command)}
    except LookupError as e:
        raise HTTPException(502, str(e)) from e
