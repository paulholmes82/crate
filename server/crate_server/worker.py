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
import json
import logging
import os
import re
import shutil
import time
from pathlib import Path

from . import db as D
from .config import Settings
from .matching import Release, RemoteFile, build_queries, map_files, rank, split_path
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
            await asyncio.sleep(self.s.poll_interval_s)

    async def tick(self) -> None:
        for job in self.db.jobs_due(self.clock()):
            await self._guarded(job["id"], self.start_round, retry_in=300)
        for job in self.db.jobs(D.DOWNLOADING):
            await self._guarded(job["id"], self.poll)

    async def _guarded(self, job_id: int, fn, retry_in: float | None = None) -> None:
        try:
            await fn(job_id)
        except Exception as e:
            log.exception("job %s failed in %s", job_id, fn.__name__)
            self.db.log(job_id, f"error: {e}")
            if retry_in is not None:  # e.g. MusicBrainz or slskd briefly unreachable
                self.db.update_job(job_id, status=D.QUEUED, next_attempt_at=self.clock() + retry_in)

    # ------------------------------------------------------------------ helpers
    def _releases(self, job) -> list[Release]:
        return [Release.from_dict(r) for r in json.loads(job["releases_json"] or "[]")]

    def _release(self, job, release_id: str) -> Release:
        return next(r for r in self._releases(job) if r.id == release_id)

    def _link(self, job_id: int) -> str:
        return f"crate://request/{job_id}"  # opens the request in the Crate app

    async def _attention(self, job_id: int, reason: str) -> None:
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
        if not job["releases_json"]:
            self.db.update_job(job_id, status=D.RESOLVING)
            if job["rg_mbid"]:
                rg = await self.mb.release_group(job["rg_mbid"])
            else:
                rg = await self.mb.find_release_group(job["artist"], job["album"])
            if not rg:
                return await self._attention(job_id, "Couldn't find this release on MusicBrainz. "
                                                     "Retry with its release-group ID.")
            releases = await self.mb.releases(rg["id"], rg["artist"])
            if not releases:
                return await self._attention(job_id, "MusicBrainz has no tracklist for this release.")
            self.db.update_job(job_id, rg_mbid=rg["id"], artist=rg["artist"] or job["artist"],
                               album=rg["title"], releases_json=json.dumps([r.to_dict() for r in releases]),
                               release_date=rg.get("date") or None)
            self.db.log(job_id, f"MusicBrainz: {rg['artist']} – {rg['title']} ({len(releases)} releases)")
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
            self.db.log(job_id, f'search "{q}": {len(responses)} users responded')
            for r in responses:
                m = merged.setdefault(r["username"], {**r, "files": []})
                have = {f["filename"] for f in m["files"]}
                m["files"].extend(f for f in r.get("files") or [] if f["filename"] not in have)

        cands = rank(self._releases(job), list(merged.values()), self.s.format_prefs,
                     self.s.min_mp3_bitrate, self.s.duration_tolerance_s)[:30]
        self.db.add_candidates(job_id, job["round"], cands)
        if not cands:
            return await self.retry_later(job_id, "no matching folders on Soulseek")
        best = cands[0]
        self.db.log(job_id, f"{len(cands)} candidate folders; best {best['score']:.2f} "
                            f"({best['fmt']}, {best['breakdown']['matched']}/{best['breakdown']['tracks']} tracks)")
        has_progress = bool(self.db.downloads(job_id, status="done"))
        if best["score"] < self.s.auto_accept_score and not has_progress:
            return await self._attention(
                job_id, f"Best match scored only {best['score']:.2f}. Pick a source in the app, or retry later.")
        self.db.update_job(job_id, status=D.DOWNLOADING)
        if job["status"] != D.DOWNLOADING and not has_progress:  # the first time only, not on every new round
            await self.notifier.send(f"Downloading: {job['artist']} – {job['album']}",
                                     f"From {best['username']} ({best['fmt']}).", click=self._link(job_id),
                                     kind="downloading", job=self.db.job(job_id))
        await self.next_source(job_id)

    # ------------------------------------------------------------------ choosing sources
    async def next_source(self, job_id: int, prefer: int | None = None) -> None:
        """Start the best untried source for whatever tracks are still missing."""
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
                continue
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
            for d in active:
                if d["username"] != username:
                    continue
                t = transfers.get(d["filename"])
                if t is None:
                    if now - d["started_at"] > 120:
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
                elif state.startswith("Completed"):
                    ended.append((d, f"transfer ended: {state}"))
        # Check finished files before cancelling anything, so nothing good is thrown away
        for d in succeeded:
            if self.db.download(d["id"])["status"] == "active":
                await self.on_downloaded(job_id, d["id"])
        for d, reason in ended:
            if self.db.download(d["id"])["status"] == "active":
                await self.fail_source(job_id, d["candidate_id"], reason)

        # Source-level watchdog: is each active source actually delivering?
        for cid in {d["candidate_id"] for d in self.db.downloads(job_id, status="active")}:
            rows = self.db.downloads(job_id, candidate_id=cid)
            started = min(r["started_at"] for r in rows)
            if not any(r["bytes"] for r in rows):
                if now - started > self.s.queue_timeout_min * 60:
                    await self.fail_source(job_id, cid, f"nothing arrived after {self.s.queue_timeout_min:g} min "
                                                        f"(stuck in their queue or unreachable)")
            elif now - max(r["progress_at"] for r in rows) > self.s.stall_timeout_min * 60:
                await self.fail_source(job_id, cid, f"stalled for {self.s.stall_timeout_min:g} min")

        # Sources that have finished everything they were asked for are used up
        for c in self.db.candidates(job_id, status="active"):
            if not self.db.downloads(job_id, status="active", candidate_id=c["id"]):
                self.db.update_candidate(c["id"], status="used")

        if not self.db.downloads(job_id, status="active"):
            await self.next_source(job_id)

    async def on_downloaded(self, job_id: int, did: int) -> None:
        d = self.db.download(did)
        job = self.db.job(job_id)
        track = self._release(job, job["release_id"]).track(d["track_pos"])
        path = self.locate(d["filename"], d["size"])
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
            os.remove(path)
        except OSError:
            pass
        c = self.db.candidate(d["candidate_id"])
        self.db.log(job_id, f"{c['username']}: track {track.pos} “{track.title}” failed checks ({why}); "
                            f"will get it elsewhere")

    def locate(self, remote: str, size: int) -> str | None:
        """slskd saves to <downloads>/<remote parent folder>/<file name>."""
        parts = split_path(remote)
        root = Path(self.s.slskd_download_dir)
        guess = root / parts[-2] / parts[-1] if len(parts) > 1 else root / parts[-1]
        if guess.is_file():
            return str(guess)
        for p in root.rglob(parts[-1]):
            if p.is_file() and (not size or p.stat().st_size == size):
                return str(p)
        return None

    async def fail_source(self, job_id: int, cid: int, reason: str) -> None:
        """Cancel everything still pending from this source; keep what already passed."""
        c = self.db.candidate(cid)
        for d in self.db.downloads(job_id, status="active", candidate_id=cid):
            if d["transfer_id"]:
                await self.slskd.cancel(d["username"], d["transfer_id"])
            self.db.update_download(d["id"], status="cancelled", reason=reason)
        if c["status"] != "failed":
            self.db.update_candidate(cid, status="failed", reason=reason)
            self.db.log(job_id, f"{c['username']}: {reason}; moving on")

    # ------------------------------------------------------------------ hand-off
    async def finish(self, job_id: int) -> None:
        """Tag, name and file the album like the rest of the library:
        <library>/<Artist>/<Album (Year)>/<Artist - Album - 01 - Title.flac>"""
        job = self.db.job(job_id)
        release = self._release(job, job["release_id"])
        year = (release.date or "")[:4]
        artist, album = job["artist"], job["album"]
        dest = Path(self.s.import_dir) / _safe(artist) / _safe(f"{album} ({year})" if year else album)
        dest.mkdir(parents=True, exist_ok=True)
        discs = len({t.disc for t in release.tracks})
        sources: set[Path] = set()
        for d in self.db.downloads(job_id, status="done"):
            t = release.track(d["track_pos"])
            src = Path(d["local_path"])
            sources.add(src.parent)
            number = f"{t.disc}-{t.number:02d}" if discs > 1 else f"{t.number:02d}"
            target = dest / _safe(f"{artist} - {album} - {number} - {t.title}{src.suffix.lower()}")
            if target.exists():
                target.unlink()  # a retry replacing its own earlier copy
            shutil.move(str(src), target)
            tag_file(str(target), release, t, job["rg_mbid"], len(release.tracks), discs)
            self.db.update_download(d["id"], local_path=str(target))
        self._carry_cover_and_tidy(sources, dest)
        if self.library:
            try:
                await self.library.index_folder(dest)
            except Exception:
                log.exception("couldn't add %s to the library index", dest)
        self.db.update_job(job_id, status=D.IMPORTED, reason=None)
        self.db.log(job_id, f"complete: {len(release.tracks)} tracks filed in {dest}")
        await self.notifier.send(f"Got it: {artist} – {album}",
                                 f"{len(release.tracks)} tracks checked, tagged and in your library.",
                                 tags=["white_check_mark"], click=self._link(job_id), priority=2,
                                 kind="imported", job=self.db.job(job_id))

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
        for c in {d["candidate_id"] for d in self.db.downloads(job_id, status="active")}:
            await self.fail_source(job_id, c, "request cancelled")
        self.db.update_job(job_id, status=D.CANCELLED)
        self.db.log(job_id, "cancelled")
