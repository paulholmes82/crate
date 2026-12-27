"""The fetch loop.

Each request (job) moves through:

  queued -> resolving (MusicBrainz) -> searching (slskd) -> downloading -> imported
                                                     \\-> needs_attention (weak matches: you pick)
  downloading -> waiting_retry (all sources failed; search again later) -> ... -> failed

While downloading, every source is watched. A source that stays queued, stalls,
errors, or sends a file that fails checks is cancelled. Tracks that already
arrived and passed checks are kept, and only the missing tracks are fetched
from the next best source.
"""

from __future__ import annotations

import asyncio
import calendar
import glob
import json
import logging
import os
import re
import shutil
import time
from pathlib import Path

from . import db as D
from .config import Settings
from .catalog import SOURCE_NAMES
from .matching import Release, RemoteFile, build_queries, map_files, norm, rank, rank_loose, split_path
from .tagging import tag_file

log = logging.getLogger(__name__)


def _release_day(date: str | None) -> float | None:
    """MusicBrainz date (YYYY, YYYY-MM or YYYY-MM-DD) -> start of that day, UTC."""
    if not date:
        return None
    parts = (date.split("-") + ["01", "01"])[:3]
    try:
        return calendar.timegm(time.strptime("-".join(parts), "%Y-%m-%d"))
    except ValueError:
        return None


def _safe(name: str) -> str:
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip().rstrip(".")
    return name[:150] or "_"


class Worker:
    def __init__(self, s: Settings, db: D.DB, slskd, mb, notifier, verifier, clock=time.time):
        self.s, self.db, self.slskd, self.mb = s, db, slskd, mb
        self.notifier, self.verifier, self.clock = notifier, verifier, clock
        self.library = None  # set by the API: the library index, told about each album filed
        self.picks = None    # set by the API: the newsletter's weekly picks
        self.plex = None     # set by the API: Plex, told to scan each album filed
        self.plex_checks = None  # set by the API: checks Plex filed each album right
        self.catalogs = None  # set by the API: Deezer, Apple Music and Discogs, for albums MusicBrainz lacks
        self._last_recheck = 0.0
        self._backoff: dict[int, tuple[float, int]] = {}  # job id -> (skip until, errors in a row)
        self._online = True          # slskd logged in to Soulseek (false while the internet is down)
        self._online_since = 0.0     # when it last came back: download timeouts count from here
        self._told_offline: set[int] = set()  # requests already told they're waiting for the connection
        self._told_held: set[int] = set()     # ... and told they're waiting for the Mac to have memory to spare
        self.status = None                    # status.Status, set by the app: holds off new downloads when needed
        self.lyrics = None                    # lyrics.Lyrics, set by the app: .lrc files for each filed album
        self.lidarr = None                    # extras.Lidarr: what Lidarr has or is after (0.11)
        self.tours = None                     # extras.Tours: tour dates for artist pages (0.11)
        # The rest of the API's parts, also set by services.attach_services
        self.upgrades = self.share = self.artists = self.albums = self.watcher = self.suggester = None
        self.backups = self.summary = None
        self._requeued: set[int] = set()      # downloads asked for again after this outage (once each)

    # ------------------------------------------------------------------ loop
    def recover(self) -> None:
        """After a restart, re-run steps that were interrupted half way."""
        for status in (D.RESOLVING, D.SEARCHING):
            for job in self.db.jobs(status):
                self.db.update_job(job["id"], status=D.QUEUED)

    async def run_forever(self) -> None:
        self.recover()
        while True:
            try:
                await self.tick()
            except Exception:
                log.exception("tick failed")
            if self.plex_checks:
                try:
                    await self.plex_checks.run_due()
                except Exception:
                    log.exception("checking imports in Plex failed")
            if self.clock() - self._last_recheck > 3600:
                self._last_recheck = self.clock()
                try:
                    await self.recheck_missing()
                except Exception:
                    log.exception("re-checking MusicBrainz failed")
            await asyncio.sleep(self.s.poll_interval_s)

    async def check_online(self) -> bool:
        """Asks slskd whether it's logged in to Soulseek. When the house internet is down, searches would find
        nothing and downloads would look stalled, so Crate waits instead, and none of it uses up a try."""
        connected = getattr(self.slskd, "connected", None)
        if connected is None:
            return True
        try:
            ok = bool(await connected())
        except Exception:
            ok = False
        if ok and not self._online:
            self._online_since = self.clock()
            self._told_offline.clear()
            log.info("Soulseek is back")
        elif not ok and self._online:
            self._requeued.clear()
            log.warning("Soulseek is offline (no internet?): pausing searches and download timeouts")
        self._online = ok
        return ok

    async def tick(self) -> None:
        online = await self.check_online()
        held = self.status.hold_reason() if self.status else None
        if not held:
            self._told_held.clear()
        for job in self.db.jobs_due(self.clock()):
            if not online:
                if job["id"] not in self._told_offline:
                    self._told_offline.add(job["id"])
                    self.db.log(job["id"], "Soulseek is offline (is the internet down?); "
                                           "waiting to search until it's back")
                continue
            if held:
                if job["id"] not in self._told_held:
                    self._told_held.add(job["id"])
                    self.db.log(job["id"], f"waiting to start: {held}")
                continue
            await self._guarded(job["id"], self.start_round, retry_in=300)
        for job in self.db.jobs(D.DOWNLOADING):
            await self._guarded(job["id"], self.poll)

    ERROR_BACKOFF_S = (60, 300, 900)  # after 1, 2, 3+ errors in a row

    async def _guarded(self, job_id: int, fn, retry_in: float | None = None) -> None:
        until, _ = self._backoff.get(job_id, (0, 0))
        if self.clock() < until:
            return  # it went wrong just now: don't hammer it (or the log) every few seconds
        try:
            await fn(job_id)
            self._backoff.pop(job_id, None)
        except Exception as e:
            log.exception("job %s failed in %s", job_id, fn.__name__)
            self.db.log(job_id, f"error: {e}")
            n = self._backoff.get(job_id, (0, 0))[1] + 1
            self._backoff[job_id] = (self.clock() + self.ERROR_BACKOFF_S[min(n, 3) - 1], n)
            if retry_in is not None and not self._cancelled(job_id):  # e.g. MusicBrainz or slskd briefly unreachable
                self.db.update_job(job_id, status=D.QUEUED, next_attempt_at=self.clock() + retry_in)

    # ------------------------------------------------------------------ helpers
    def _cancelled(self, job_id: int) -> bool:
        """You can cancel a request while Crate waits for MusicBrainz or slskd: checked after each wait, before the
        next step would set the request going again."""
        return self.db.job(job_id)["status"] == D.CANCELLED

    def _releases(self, job) -> list[Release]:
        return [Release.from_dict(r) for r in json.loads(job["releases_json"] or "[]")]

    def _release(self, job, release_id: str) -> Release:
        return next(r for r in self._releases(job) if r.id == release_id)

    def _formats(self, job) -> list[str]:
        """The formats this request may come in: an upgrade's own (e.g. FLAC only), else CRATE_FORMATS."""
        own = job["formats"] if "formats" in job.keys() else None
        return [f.strip().lower() for f in own.split(",") if f.strip()] if own else self.s.format_prefs

    def _retire(self, old: Path) -> Path | None:
        """Moves an upgraded album's old copy to <library>/.crate-replaced/ (never deletes it). Only folders inside
        the library are moved. Returns where it went, or None if there was nothing to move."""
        root = Path(self.s.import_dir).resolve()
        try:
            rel = old.resolve().relative_to(root)
        except ValueError:
            log.warning("not moving %s: it isn't inside the library", old)
            return None
        if not old.is_dir() or not rel.parts or rel.parts[0] == ".crate-replaced":
            return None
        target = root / ".crate-replaced" / rel
        if target.exists():
            target = target.with_name(f"{target.name} ({int(self.clock())})")
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(old), str(target))
        return target

    def _link(self, job_id: int) -> str:
        return f"crate://request/{job_id}"  # opens the request in the Crate app

    async def _attention(self, job_id: int, reason: str) -> None:
        if self._cancelled(job_id):
            return
        job = self.db.job(job_id)
        self.db.update_job(job_id, status=D.NEEDS_ATTENTION, reason=reason)
        self.db.log(job_id, f"needs attention: {reason}")
        # The app's "Use best source" action picks this one.
        pending = self.db.candidates(job_id, job["round"], status="pending")
        best = max(pending, key=lambda c: c["score"])["id"] if pending else None
        await self.notifier.send(f"Needs a hand: {job['artist']} – {job['album']}", reason,
                                 tags=["warning"], click=self._link(job_id),
                                 kind="needs_attention", job=self.db.job(job_id), extra={"candidate": best})

    async def retry_later(self, job_id: int, reason: str) -> None:
        if self._cancelled(job_id):
            return
        job = self.db.job(job_id)
        hours = self.s.retry_hours
        r = job["round"]
        name = f"{job['artist']} – {job['album']}"
        if r < len(hours):
            when = self.clock() + hours[r] * 3600
            self.db.update_job(job_id, status=D.WAITING_RETRY, reason=reason, round=r + 1, next_attempt_at=when)
            self.db.log(job_id, f"{reason}; searching again in {hours[r]:g}h")
            if r == 0:
                await self.notifier.send(f"Still looking: {name}",
                                         f"{reason}. I'll keep searching over the next few days.",
                                         tags=["hourglass"], click=self._link(job_id), priority=2,
                                         kind="retrying", job=self.db.job(job_id))
        else:
            self.db.update_job(job_id, status=D.FAILED, reason=reason)
            self.db.log(job_id, f"gave up: {reason}")
            await self.notifier.send(f"Couldn't get {name}", reason, tags=["x"], click=self._link(job_id),
                                     kind="failed", job=self.db.job(job_id))

    # ------------------------------------------------------------------ resolve + search
    async def start_round(self, job_id: int) -> None:
        job = self.db.job(job_id)
        if not job["releases_json"] and job["source"] != "soulseek":
            self.db.update_job(job_id, status=D.RESOLVING)
            if job["rg_mbid"]:
                rg = await self.mb.release_group(job["rg_mbid"])
            else:
                rg = await self.mb.find_release_group(job["artist"], job["album"])
            if rg:
                releases = await self.mb.releases(rg["id"], rg["artist"])
                if not releases:
                    return await self._attention(job_id, "MusicBrainz has no tracklist for this release.")
                self.db.update_job(job_id, rg_mbid=rg["id"], artist=rg["artist"] or job["artist"],
                                   album=rg["title"], releases_json=json.dumps([r.to_dict() for r in releases]),
                                   release_date=rg.get("date") or None, source=None)
                self.db.log(job_id, f"MusicBrainz: {rg['artist']} – {rg['title']} ({len(releases)} releases)")
            else:
                await self._resolve_elsewhere(job)
            if self._cancelled(job_id):
                return
            job = self.db.job(job_id)

        out_on = _release_day(job["release_date"])
        if out_on and out_on > self.clock():
            day = time.strftime("%-d %b %Y", time.gmtime(out_on))
            first_time = job["status"] != D.NOT_RELEASED
            # Look from the day before release: copies often appear a little early
            self.db.update_job(job_id, status=D.NOT_RELEASED, reason=f"Not out until {day}",
                               next_attempt_at=max(out_on - 86400, self.clock() + 3600))
            if first_time:
                self.db.log(job_id, f"not released until {day}; will start looking then")
                await self.notifier.send(f"Noted: {job['artist']} – {job['album']}",
                                         f"It's out on {day}. I'll start looking for it then.",
                                         tags=["calendar"], click=self._link(job_id), priority=2,
                                         kind="not_released", job=self.db.job(job_id))
            return

        self.db.update_job(job_id, status=D.SEARCHING, reason=None)
        merged: dict[str, dict] = {}
        for q in build_queries(job["artist"], job["album"]):
            responses = await self.slskd.search(q, self.s.search_timeout_s)
            if self._cancelled(job_id):
                return
            self.db.log(job_id, f'search "{q}": {len(responses)} users responded')
            for r in responses:
                m = merged.setdefault(r["username"], {**r, "files": []})
                have = {f["filename"] for f in m["files"]}
                m["files"].extend(f for f in r.get("files") or [] if f["filename"] not in have)

        offline = not merged and not await self.check_online()
        if self._cancelled(job_id):
            return
        if offline:
            # The connection dropped during the search: that "nothing found" says nothing about the album.
            self.db.update_job(job_id, status=D.QUEUED, next_attempt_at=self.clock() + 60)
            self.db.log(job_id, "Soulseek went offline during the search; searching again once it's back")
            return

        has_progress = bool(self.db.downloads(job_id, status="done"))
        if job["source"] == "soulseek":
            return await self._loose_round(job, list(merged.values()), has_progress)
        cands = rank(self._releases(job), list(merged.values()), self._formats(job),
                     self.s.min_mp3_bitrate, self.s.duration_tolerance_s)[:30]
        self.db.add_candidates(job_id, job["round"], cands)
        if not cands:
            return await self.retry_later(job_id, "no matching folders on Soulseek")
        best = cands[0]
        self.db.log(job_id, f"{len(cands)} candidate folders; best {best['score']:.2f} "
                            f"({best['fmt']}, {best['breakdown']['matched']}/{best['breakdown']['tracks']} tracks)")
        if best["score"] < self.s.auto_accept_score and not has_progress:
            return await self._attention(
                job_id, f"Best match scored only {best['score']:.2f}. Pick a source in the app, or retry later.")
        self.db.update_job(job_id, status=D.DOWNLOADING)
        if job["status"] != D.DOWNLOADING and not has_progress:  # the first time only, not on every new round
            await self.notifier.send(f"Downloading: {job['artist']} – {job['album']}",
                                     f"From {best['username']} ({best['fmt']}).", click=self._link(job_id),
                                     kind="downloading", job=self.db.job(job_id))
        await self.next_source(job_id)

    async def _resolve_elsewhere(self, job) -> None:
        """Not on MusicBrainz: take the tracklist from Deezer, Apple Music or Discogs, else from Soulseek itself."""
        job_id, now = job["id"], self.clock()
        found = await self.catalogs.find_release(job["artist"], job["album"]) if self.catalogs else None
        if found and found[1].tracks:
            meta, rel = found
            # Keep your spelling when it's the same name (catalogues love CAPITALS)
            artist = job["artist"] if norm(job["artist"]) == norm(meta["artist"]) else meta["artist"] or job["artist"]
            album = job["album"] if norm(job["album"]) == norm(meta["title"]) else meta["title"]
            rel.artist, rel.title = artist, album
            self.db.update_job(job_id, artist=artist, album=album, releases_json=json.dumps([rel.to_dict()]),
                               release_date=meta.get("date") or None, source=meta["source"], mb_checked_at=now)
            self.db.log(job_id, f"not on MusicBrainz yet; tracklist from {SOURCE_NAMES[meta['source']]}: "
                                f"{meta['artist']} – {meta['title']} ({len(rel.tracks)} tracks)")
        else:
            elsewhere = ", ".join(SOURCE_NAMES[s.name] for s in self.catalogs.sources) if self.catalogs else ""
            self.db.update_job(job_id, source="soulseek", mb_checked_at=now)
            self.db.log(job_id, "not on MusicBrainz" + (f" or {elsewhere}" if elsewhere else "") +
                                "; Soulseek folders will be judged on their own, and you pick")

    async def _loose_round(self, job, responses: list[dict], has_progress: bool) -> None:
        """No tracklist anywhere: rank folders on their names and shape, and ask you to pick."""
        job_id = job["id"]
        cands, rels = rank_loose(job["artist"], job["album"], responses, self._formats(job),
                                 self.s.min_mp3_bitrate)
        cands, rels = cands[:30], rels[:30]
        known = {r.id: r for r in self._releases(job)}
        known.update({r.id: r for r in rels})
        self.db.update_job(job_id, releases_json=json.dumps([r.to_dict() for r in known.values()]))
        self.db.add_candidates(job_id, job["round"], cands)
        if not cands:
            return await self.retry_later(job_id, "no folders on Soulseek that look like this album")
        best = cands[0]
        self.db.log(job_id, f"{len(cands)} folders that look like it; best {best['score']:.2f} "
                            f"({best['fmt']}, {best['breakdown']['tracks']} tracks, "
                            f"{best['breakdown']['agree']} others with as many)")
        if has_progress:  # you already picked one; carry on filling the gaps
            self.db.update_job(job_id, status=D.DOWNLOADING)
            return await self.next_source(job_id)
        await self._attention(job_id, f"No tracklist anywhere to check against, so you pick: "
                                      f"{len(cands)} folder{'s' if len(cands) != 1 else ''} on Soulseek look right.")

    async def recheck_missing(self) -> None:
        """Every few days, see whether MusicBrainz has an album it didn't have before. When it does, the request
        starts again with MusicBrainz's tracklist (unless it's already part-way through downloading)."""
        now = self.clock()
        due = now - self.s.mb_recheck_days * 86400
        rows = self.db.c.execute(
            "SELECT * FROM jobs WHERE source IS NOT NULL AND rg_mbid IS NULL AND status IN (?,?,?,?,?) "
            "AND (mb_checked_at IS NULL OR mb_checked_at<?)",
            (D.NEEDS_ATTENTION, D.WAITING_RETRY, D.NOT_RELEASED, D.FAILED, D.QUEUED, due)).fetchall()
        for job in rows:
            self.db.update_job(job["id"], mb_checked_at=now)
            if self.db.downloads(job["id"], status="done") or self.db.downloads(job["id"], status="active"):
                continue
            rg = await self.mb.find_release_group(job["artist"], job["album"])
            if not rg or self._cancelled(job["id"]):
                continue
            self.db.update_job(job["id"], rg_mbid=rg["id"], source=None, releases_json=None, release_id=None,
                               status=D.QUEUED, reason=None, next_attempt_at=None, round=0)
            self.db.log(job["id"], f"MusicBrainz has it now ({rg['artist']} – {rg['title']}); "
                                   f"starting again with its tracklist")

    # ------------------------------------------------------------------ choosing sources
    async def next_source(self, job_id: int, prefer: int | None = None) -> None:
        """Start the best untried source for whatever tracks are still missing."""
        if self._cancelled(job_id):
            return
        job = self.db.job(job_id)
        if self.db.downloads(job_id, status="active"):
            return
        done = self.db.downloads(job_id, status="done")
        done_pos = {d["track_pos"] for d in done}
        locked = self._release(job, job["release_id"]) if job["release_id"] else None
        if locked and done_pos >= {t.pos for t in locked.tracks}:
            return await self.finish(job_id)

        done_fmt = None
        if done:
            done_fmt = self.db.candidate(done[0]["candidate_id"])["fmt"]

        round_cands = self.db.candidates(job_id, job["round"])
        tried = sum(1 for c in round_cands if c["status"] == "failed")
        pending = [c for c in round_cands if c["status"] == "pending"]
        # Peers that already let us down for this album (in earlier rounds) go to the back
        burned = {c["username"] for c in self.db.candidates(job_id, status="failed")}
        pending.sort(key=lambda c: (c["username"] in burned, -c["score"]))
        if prefer is not None:
            pending.sort(key=lambda c: c["id"] != prefer)

        for c in pending:
            forced = c["id"] == prefer
            if tried >= self.s.max_sources_per_round and not forced:
                break
            if done_fmt and c["fmt"] != done_fmt and not forced:
                self.db.update_candidate(c["id"], status="skipped", reason=f"not {done_fmt}")
                continue
            release = locked or self._release(job, c["release_id"])
            files = [RemoteFile(**f) for f in json.loads(c["files_json"])]
            mapping = map_files(release, files, self.s.duration_tolerance_s)
            needed = sorted(p for p in mapping if p not in done_pos)
            if not needed:
                self.db.update_candidate(c["id"], status="skipped", reason="has none of the missing tracks")
                continue
            if not locked:
                self.db.update_job(job_id, release_id=release.id)
            try:
                picks = [(p, files[mapping[p].file_index]) for p in needed]
                await self.slskd.enqueue(c["username"], [(f.filename, f.size) for _, f in picks])
            except Exception as e:
                self.db.update_candidate(c["id"], status="failed", reason=f"enqueue failed: {e}")
                self.db.log(job_id, f"{c['username']}: couldn't queue ({e})")
                tried += 1
                if self._cancelled(job_id):
                    return
                continue
            if self._cancelled(job_id):  # while slskd was taking them: take them back
                await self._stop_transfers(c["username"], {f.filename for _, f in picks})
                return
            for p, f in picks:
                self.db.add_download(job_id, c["id"], p, c["username"], f.filename, f.size)
            self.db.update_candidate(c["id"], status="active")
            self.db.update_job(job_id, status=D.DOWNLOADING, reason=None)
            what = "album" if not done_pos else f"{len(needed)} missing track(s)"
            self.db.log(job_id, f"downloading {what} from {c['username']} "
                                f"({c['fmt']}, score {c['score']:.2f}): {c['directory']}")
            return

        missing = (len(locked.tracks) - len(done_pos)) if locked else None
        reason = (f"ran out of sources with {missing} track(s) still missing" if missing
                  else "every source failed")
        await self.retry_later(job_id, reason)

    # ------------------------------------------------------------------ watching downloads
    async def poll(self, job_id: int) -> None:
        active = self.db.downloads(job_id, status="active")
        if not active:
            return await self.next_source(job_id)
        now = self.clock()
        succeeded, ended = [], []
        for username in {d["username"] for d in active}:
            transfers = {t["filename"]: t for t in await self.slskd.user_downloads(username)}
            if self._cancelled(job_id):
                return
            for d in active:
                if d["username"] != username:
                    continue
                t = transfers.get(d["filename"])
                if t is None:
                    if self._online and now - max(d["started_at"], self._online_since) > 120:
                        ended.append((d, "transfer vanished from slskd"))
                    continue
                state = str(t.get("state", ""))
                got = int(t.get("bytesTransferred") or 0)
                fields = {"state": state, "transfer_id": str(t.get("id", ""))}
                if got > d["bytes"]:
                    fields.update(bytes=got, progress_at=now)
                self.db.update_download(d["id"], **fields)
                if "Succeeded" in state:
                    succeeded.append(d)
                elif state.startswith("Completed") and d["id"] not in self._requeued \
                        and self._outage_casualty(state, now):
                    # Errored because the connection dropped, not because of the peer: wait for Soulseek, then
                    # ask the same peer again (their copy was good enough to start with).
                    if self._online:
                        self._requeued.add(d["id"])
                        await self.slskd.enqueue(username, [(d["filename"], d["size"])])
                        self.db.update_download(d["id"], state="Requeued", started_at=now, progress_at=now)
                        self.db.log(job_id, f"{username}: a transfer broke off while Soulseek was offline; "
                                            f"asked {username} for it again")
                elif state.startswith("Completed"):
                    ended.append((d, f"transfer ended: {state}"))
        # Check finished files before cancelling anything, so nothing good is thrown away
        for d in succeeded:
            if self.db.download(d["id"])["status"] == "active":
                await self.on_downloaded(job_id, d["id"])
        for d, reason in ended:
            if self.db.download(d["id"])["status"] == "active":
                await self.fail_source(job_id, d["candidate_id"], reason)

        # Source-level watchdog: is each active source actually delivering? Not while Soulseek is offline (nothing
        # can arrive), and after it's back the clocks restart, so peers get the same grace as a fresh download.
        for cid in {d["candidate_id"] for d in self.db.downloads(job_id, status="active")} if self._online else ():
            rows = self.db.downloads(job_id, candidate_id=cid)
            started = max(min(r["started_at"] for r in rows), self._online_since)
            if not any(r["bytes"] for r in rows):
                if now - started > self.s.queue_timeout_min * 60:
                    await self.fail_source(job_id, cid, f"nothing arrived after {self.s.queue_timeout_min:g} min "
                                                        f"(stuck in their queue or unreachable)")
            elif now - max(max(r["progress_at"] for r in rows), self._online_since) > self.s.stall_timeout_min * 60:
                await self.fail_source(job_id, cid, f"stalled for {self.s.stall_timeout_min:g} min")

        # Sources that have finished everything they were asked for are used up
        for c in self.db.candidates(job_id, status="active"):
            if not self.db.downloads(job_id, status="active", candidate_id=c["id"]):
                self.db.update_candidate(c["id"], status="used")

        if not self.db.downloads(job_id, status="active"):
            await self.next_source(job_id)

    def _outage_casualty(self, state: str, now: float) -> bool:
        """A transfer that errored or timed out during an outage, or in the few minutes after it."""
        if not any(w in state for w in ("Errored", "TimedOut")):
            return False
        return not self._online or now - self._online_since < self.s.queue_timeout_min * 60

    async def on_downloaded(self, job_id: int, did: int) -> None:
        d = self.db.download(did)
        job = self.db.job(job_id)
        track = self._release(job, job["release_id"]).track(d["track_pos"])
        path = await asyncio.to_thread(self.locate, d["filename"], d["size"])
        if not path:
            self.db.update_download(did, status="failed", reason="finished but not found on disk")
            return await self.fail_source(job_id, d["candidate_id"],
                                          "file not found in CRATE_SLSKD_DOWNLOAD_DIR (check the volume mount)")
        ok, why = await self.verifier.verify(path, track)
        if ok:
            self.db.update_download(did, status="done", local_path=path, progress_at=self.clock())
            return
        # Only this file is rejected: the source's other tracks are each checked on their own,
        # so let them keep coming. Another source fills this track afterwards.
        self.db.update_download(did, status="failed", reason=why)
        try:
            await asyncio.to_thread(os.remove, path)
        except OSError:
            pass
        c = self.db.candidate(d["candidate_id"])
        self.db.log(job_id, f"{c['username']}: track {track.pos} “{track.title}” failed checks ({why}); "
                            f"will get it elsewhere")

    def locate(self, remote: str, size: int) -> str | None:
        """slskd saves to <downloads>/<remote parent folder>/<file name>."""
        parts = [p for p in split_path(remote) if p not in (".", "..")]  # the name comes from a stranger's computer
        if not parts:
            return None
        root = Path(self.s.slskd_download_dir)
        guess = root / parts[-2] / parts[-1] if len(parts) > 1 else root / parts[-1]
        if guess.is_file():
            return str(guess)
        for p in root.rglob(glob.escape(parts[-1])):
            if p.is_file() and (not size or p.stat().st_size == size):
                return str(p)
        return None

    async def fail_source(self, job_id: int, cid: int, reason: str) -> None:
        """Cancel everything still pending from this source; keep what already passed."""
        c = self.db.candidate(cid)
        rows = self.db.downloads(job_id, status="active", candidate_id=cid)
        for d in rows:
            if d["transfer_id"]:
                await self.slskd.cancel(d["username"], d["transfer_id"])
            self.db.update_download(d["id"], status="cancelled", reason=reason)
        unseen = {d["filename"] for d in rows if not d["transfer_id"]}  # queued since the last poll: no ID yet
        if unseen:
            await self._stop_transfers(c["username"], unseen)
        if c["status"] != "failed":
            self.db.update_candidate(cid, status="failed", reason=reason)
            self.db.log(job_id, f"{c['username']}: {reason}; moving on")

    async def _stop_transfers(self, username: str, filenames: set[str]) -> None:
        """Cancels transfers Crate only knows by name. Best effort: a transfer that carries on does no harm."""
        try:
            for t in await self.slskd.user_downloads(username):
                if t["filename"] in filenames and t.get("id"):
                    await self.slskd.cancel(username, str(t["id"]))
        except Exception as e:
            log.warning("couldn't cancel transfers from %s: %s", username, e)

    # ------------------------------------------------------------------ hand-off
    async def finish(self, job_id: int) -> None:
        """Tag, name and file the album like the rest of the library:
        <library>/<Artist>/<Album (Year)>/<Artist - Album - 01 - Title.flac>
        The file work runs in a thread: if the drive is slow or freezes, only this album waits, not the app."""
        job = self.db.job(job_id)
        release = self._release(job, job["release_id"])
        year = (release.date or "")[:4]
        artist, album = job["artist"], job["album"]
        dest = Path(self.s.import_dir) / _safe(artist) / _safe(f"{album} ({year})" if year else album)
        discs = len({t.disc for t in release.tracks})
        plan = []
        for d in self.db.downloads(job_id, status="done"):
            t = release.track(d["track_pos"])
            src = Path(d["local_path"])
            number = f"{t.disc}-{t.number:02d}" if discs > 1 else f"{t.number:02d}"
            plan.append((d["id"], src, dest / _safe(f"{artist} - {album} - {number} - {t.title}{src.suffix.lower()}"), t))

        missing = await asyncio.to_thread(self._missing, plan)
        if missing:
            for did in missing:
                self.db.update_download(did, status="failed", reason="the downloaded file disappeared before filing")
            self.db.log(job_id, f"{len(missing)} downloaded file(s) disappeared before they could be filed; "
                                f"getting them again")
            return await self.next_source(job_id)

        old = job["upgrade_of"] if "upgrade_of" in job.keys() else None
        # Filed part-way by an earlier attempt: the old copy has gone already, and what's in the folder now is new
        resuming = await asyncio.to_thread(self._partly_filed, plan)
        moved = await asyncio.to_thread(self._retire, Path(old)) if old and not (resuming and Path(old) == dest) else None
        if moved:
            self.db.log(job_id, f"moved the old copy to {moved}")
            if self.library:
                self.library.forget(old)
        filed = await asyncio.to_thread(self._file, plan, dest, release, job["rg_mbid"], discs, job["release_date"])
        for did, target in filed:
            self.db.update_download(did, local_path=str(target))
        await asyncio.to_thread(self._carry_cover_and_tidy, {src.parent for _, src, _, _ in plan}, dest)
        if self.library:
            try:
                await self.library.index_folder(dest)
            except Exception:
                log.exception("couldn't add %s to the library index", dest)
        if moved and self.plex and self.plex.enabled and Path(old) != dest:
            await self.plex.scan(str(Path(old).parent))  # so Plex lets go of the old copy
        if self.plex and self.plex.enabled and await self.plex.scan(str(dest)):
            self.db.log(job_id, "asked Plex to scan it")
            if self.plex_checks:
                self.plex_checks.schedule(job_id, artist, album, len(release.tracks))
        self.db.update_job(job_id, status=D.IMPORTED, reason=None)
        self.db.log(job_id, f"complete: {len(release.tracks)} tracks filed in {dest}")
        if self.lyrics:
            tracks = [(target, t.title, t.length_ms) for _, _, target, t in plan]
            asyncio.get_running_loop().create_task(self._fetch_lyrics(job_id, artist, album, tracks))
        await self.notifier.send(f"Got it: {artist} – {album}",
                                 f"{len(release.tracks)} tracks checked, tagged and in your library."
                                 + (" The old copy is in .crate-replaced." if moved else ""),
                                 tags=["white_check_mark"], click=self._link(job_id), priority=2,
                                 kind="imported", job=self.db.job(job_id))

    async def _fetch_lyrics(self, job_id: int, artist: str, album: str, tracks) -> None:
        """In the background after filing: synced lyrics from LRCLIB, saved as .lrc files for Plexamp."""
        try:
            saved, tried = await self.lyrics.for_album(artist, album, tracks)
        except Exception as e:
            log.warning("lyrics for job %s failed: %s", job_id, e)
            return
        if tried:
            self.db.log(job_id, f"synced lyrics for {saved} of {tried} tracks (from LRCLIB)" if saved
                        else "no synced lyrics on LRCLIB for this album")

    def _missing(self, plan) -> list[int]:
        """Downloads whose file is gone (and wasn't already filed). Raises if the downloads folder itself is
        unavailable, so an unmounted drive never counts as every file having vanished."""
        if not Path(self.s.slskd_download_dir).is_dir():
            raise RuntimeError(f"the downloads folder {self.s.slskd_download_dir} isn't available "
                               f"(is the drive mounted?)")
        return [did for did, src, target, _ in plan if not src.is_file() and not target.is_file()]

    @staticmethod
    def _partly_filed(plan) -> bool:
        return any(target.is_file() and not src.is_file() for _, src, target, _ in plan)

    @staticmethod
    def _file(plan, dest: Path, release, rg_mbid, discs: int, first_release: str | None = None) -> list[tuple[int, Path]]:
        dest.mkdir(parents=True, exist_ok=True)
        filed = []
        for did, src, target, t in plan:
            if src.is_file():
                if target.exists():
                    target.unlink()  # a retry replacing its own earlier copy
                shutil.move(str(src), target)
            # else: filed already, by an earlier attempt that stopped part-way
            tag_file(str(target), release, t, rg_mbid, len(release.tracks), discs, first_release)
            filed.append((did, target))
        return filed

    def _carry_cover_and_tidy(self, sources: set[Path], dest: Path) -> None:
        """Bring cover art along, then remove download folders that are now empty
        (apart from macOS "._" files, which exFAT drives collect)."""
        root = Path(self.s.slskd_download_dir).resolve()
        for folder in sources:
            if not folder.is_dir():
                continue
            if not any(dest.glob("cover.*")):
                for f in sorted(folder.iterdir()):
                    if f.suffix.lower() in (".jpg", ".jpeg", ".png") and not f.name.startswith("._") \
                            and f.stem.lower() in ("cover", "folder", "front"):
                        shutil.copy2(f, dest / f"cover{f.suffix.lower()}")
                        break
            folder = folder.resolve()
            while folder != root and root in folder.parents:
                leftovers = [f for f in folder.iterdir() if not f.name.startswith("._")]
                if leftovers and any(not (f.is_file() and f.suffix.lower() in (".jpg", ".jpeg", ".png", ".txt",
                                                                                ".nfo", ".log", ".cue", ".m3u"))
                                     for f in leftovers):
                    break  # something else still lives here
                shutil.rmtree(folder, ignore_errors=True)
                folder = folder.parent

    # ------------------------------------------------------------------ actions from the API
    async def pick(self, job_id: int, cid: int) -> None:
        """You chose a source by hand: use it now, even if it scored low."""
        for c in {d["candidate_id"] for d in self.db.downloads(job_id, status="active")}:
            await self.fail_source(job_id, c, "replaced by your manual pick")
        cand = self.db.candidate(cid)
        if not self.db.downloads(job_id, status="done"):
            self.db.update_job(job_id, release_id=None)  # let the picked folder choose its edition
        self.db.update_job(job_id, round=cand["round"], status=D.DOWNLOADING)
        if cand["status"] != "pending":
            self.db.update_candidate(cid, status="pending", reason=None)
        self.db.log(job_id, f"manual pick: {cand['username']} {cand['directory']}")
        await self.next_source(job_id, prefer=cid)

    async def cancel(self, job_id: int) -> None:
        self.db.update_job(job_id, status=D.CANCELLED)  # first, so the loop leaves it alone from here on
        for c in {d["candidate_id"] for d in self.db.downloads(job_id, status="active")}:
            await self.fail_source(job_id, c, "request cancelled")
        self.db.log(job_id, "cancelled")
