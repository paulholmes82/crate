"""Checks run on every downloaded file before it is accepted."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
import subprocess

import httpx

from .matching import Track, title_sim

log = logging.getLogger(__name__)


class Verifier:
    def __init__(self, duration_tolerance_s: float = 7, acoustid_key: str = "",
                 http: httpx.AsyncClient | None = None):
        self.tol = duration_tolerance_s
        self.acoustid_key = acoustid_key
        self.ffprobe = shutil.which("ffprobe")
        self.ffmpeg = shutil.which("ffmpeg")
        self.fpcalc = shutil.which("fpcalc")
        self.http = http or httpx.AsyncClient(timeout=20)
        if not self.ffprobe:
            log.warning("ffprobe not found: length and decode checks are disabled")

    async def verify(self, path: str, track: Track) -> tuple[bool, str]:
        if not os.path.exists(path) or os.path.getsize(path) == 0:
            return False, "file missing or empty"
        if self.ffprobe:
            dur = await asyncio.to_thread(self._duration, path)
            if dur is None:
                return False, "unreadable audio"
            if track.length_ms and abs(dur - track.length_ms / 1000) > self.tol:
                return False, f"length {dur:.0f}s, expected {track.length_ms / 1000:.0f}s"
        if self.ffmpeg and not await asyncio.to_thread(self._decodes_cleanly, path):
            return False, "decode errors (corrupt or truncated)"
        if self.acoustid_key and self.fpcalc:
            ok, why = await self._acoustid(path, track)
            if not ok:
                return False, why
        return True, "ok"

    def _duration(self, path: str) -> float | None:
        r = subprocess.run([self.ffprobe, "-v", "error", "-show_entries", "format=duration",
                            "-of", "default=nw=1:nk=1", path], capture_output=True, text=True, timeout=60)
        try:
            return float(r.stdout.strip())
        except ValueError:
            return None

    def _decodes_cleanly(self, path: str) -> bool:
        r = subprocess.run([self.ffmpeg, "-v", "error", "-xerror", "-i", path, "-f", "null", "-"],
                           capture_output=True, text=True, timeout=300)
        return r.returncode == 0 and not r.stderr.strip()

    async def _acoustid(self, path: str, track: Track) -> tuple[bool, str]:
        """Fail only when AcoustID confidently says this is a different song."""
        try:
            r = await asyncio.to_thread(subprocess.run, [self.fpcalc, "-json", path],
                                        capture_output=True, text=True, timeout=120)
            fp = json.loads(r.stdout)
            resp = await self.http.post("https://api.acoustid.org/v2/lookup", data={
                "client": self.acoustid_key, "meta": "recordings",
                "duration": int(fp["duration"]), "fingerprint": fp["fingerprint"]})
            results = resp.json().get("results", [])
        except Exception as e:  # never block a download on an AcoustID hiccup
            log.info("AcoustID lookup skipped for %s: %s", path, e)
            return True, "acoustid unavailable"
        confident = [x for x in results if x.get("score", 0) >= 0.9 and x.get("recordings")]
        if not confident:
            return True, "acoustid: no confident match"
        for res in confident:
            for rec in res["recordings"]:
                if rec.get("id") == track.recording_id or title_sim(track.title, rec.get("title", "")) >= 0.6:
                    return True, "acoustid: match"
        other = confident[0]["recordings"][0].get("title", "?")
        return False, f"fingerprint says this is “{other}”"
