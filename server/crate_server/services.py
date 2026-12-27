"""Puts the server together: every part the worker and the API use, and the loops that run in the background."""

from __future__ import annotations

import asyncio
import logging

from . import db as D
from .albums import Albums
from .artists import Artists
from .backup import Backups
from .catalog import Catalogs
from .config import Settings
from .extras import Lidarr, Tours
from .library import Library
from .lyrics import Lyrics
from .musicbrainz import MusicBrainz
from .notify import Devices, Notifier
from .picks import Picks
from .plex import Plex
from .plexcheck import PlexChecks
from .share import Share
from .slskd import Slskd
from .status import Status
from .suggest import Suggester
from .summary import Summary
from .upgrades import Upgrades
from .verify import Verifier
from .watch import Watcher
from .worker import Worker

log = logging.getLogger(__name__)


def build_worker(s: Settings) -> Worker:
    return Worker(s, D.DB(s.db_path), Slskd(s.slskd_url, s.slskd_api_key), MusicBrainz(s.musicbrainz_url, s.contact),
                  Notifier(s.ntfy_url, s.ntfy_topic, s.ntfy_token), Verifier(s.duration_tolerance_s, s.acoustid_key))


def attach_services(worker: Worker, s: Settings) -> None:
    """Fills in each part the worker doesn't have yet (tests bring some of their own). Later ones use earlier ones."""
    if getattr(worker.notifier, "devices", False) is None:
        worker.notifier.devices = Devices(worker.db)
    if worker.library is None:
        worker.library = Library(worker.db, s.import_dir, s.library_scan_hours)
    if worker.picks is None:
        worker.picks = Picks(worker.db)
    if worker.catalogs is None:
        worker.catalogs = Catalogs.default(s.discogs_token, s.itunes_country)
    if worker.plex is None:
        worker.plex = Plex(s.plex_url, s.plex_token, s.import_dir, s.plex_music_dir, s.plexamp_link)
    if worker.plex_checks is None:
        worker.plex_checks = PlexChecks(worker.db, worker.plex, worker.notifier, link=worker._link,
                                        shelf=s.plex_shelf)
    if worker.lidarr is None and s.lidarr_api_key:
        worker.lidarr = Lidarr(s.lidarr_url, s.lidarr_api_key)
    if worker.tours is None and s.ticketmaster_api_key:
        worker.tours = Tours(worker.db, s.ticketmaster_api_key, s.tour_places)
    if worker.lyrics is None and s.lyrics:
        worker.lyrics = Lyrics()
    if worker.backups is None:
        worker.backups = Backups(s.db_path)
    if worker.status is None:
        worker.status = Status(s, worker.slskd, worker.plex, lidarr=worker.lidarr, backups=worker.backups)
    if worker.upgrades is None:
        worker.upgrades = Upgrades(worker.db, worker.mb, worker.library, worker.plex, notifier=worker.notifier)
    if worker.share is None:
        worker.share = Share(itunes_country=s.itunes_country)
    if worker.artists is None:
        worker.artists = Artists(worker.db, worker.mb)
    if worker.albums is None:
        worker.albums = Albums(worker.db, worker.mb, worker.catalogs)
    if worker.watcher is None:
        worker.watcher = Watcher(worker.db, worker.mb, worker.library, worker.picks, worker.db, worker.notifier,
                                 every_days=s.watch_every_days, types=s.watch_types, plex=worker.plex,
                                 lidarr=worker.lidarr)
    if worker.summary is None:
        worker.summary = Summary(worker.db, worker.picks, worker.notifier)
    if worker.suggester is None:
        worker.suggester = Suggester(worker.db, worker.mb, worker.library, worker.picks, worker.db,
                                     worker.notifier, worker.plex, worker.artists)


def background_loops(worker: Worker, s: Settings, start_worker: bool) -> list:
    """The coroutines to keep running while the server is up."""
    loops = []
    if worker.mb is not None:  # cheap when there's nothing to match, so it runs in tests too
        loops.append(worker.picks.run_forever(worker.mb, worker.catalogs))
    if not start_worker:
        return loops
    loops += [worker.run_forever(), worker.library.run_forever(), worker.backups.run_forever()]
    if s.weekly_summary:
        loops.append(worker.summary.run_forever())
    if s.watch_enabled:
        loops.append(worker.watcher.run_forever())
    if worker.mb is not None:
        loops.append(worker.upgrades.run_forever())
    if worker.lidarr:
        loops.append(worker.lidarr.run_forever())
    if s.watch_enabled and worker.mb is not None:
        loops.append(worker.suggester.run_forever())
    if worker.plex_checks:
        loops.append(_shelf_later(worker))
    return loops


async def _shelf_later(worker: Worker) -> None:
    await asyncio.sleep(600)
    try:
        await worker.plex_checks.backfill_shelf()
    except Exception:
        log.exception("putting earlier albums on Plex's From Crate shelf failed")
