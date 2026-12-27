"""The status card: is everything Crate depends on working, and is the Mac short of memory?

Soulseek, the music drive, the downloads folder and Plex are checked from here. The Mac's own memory, swap and the
LaCie come from host-stats.json, written every minute by host/crate-host-stats.sh on the Mac (Crate runs in
OrbStack's Linux VM and can't see them). While the Mac is critically short of memory, the worker holds off starting
new downloads (hold_reason); transfers already running carry on.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from pathlib import Path

log = logging.getLogger(__name__)

STALE_S = 300           # host stats older than this aren't trusted (the launchd job has stopped)
LOW_SPACE_GB = 50       # less free than this on the music drive or the downloads folder is a warning
DRIVE_TIMEOUT_S = 5     # a drive that takes longer than this to answer is "not responding"
CRATE_WARN_MB = 1024    # Crate itself normally uses about 100 MB


def _gb(mb: float) -> str:
    return f"{mb / 1024:.1f} GB"


def _space(free_bytes: float) -> str:
    gb = free_bytes / 1024 ** 3
    return f"{gb / 1024:.1f} TB free" if gb >= 1024 else f"{gb:.0f} GB free"


def _check(name: str, level: str, detail: str) -> dict:
    """level: ok, warn, bad, or unknown."""
    return {"name": name, "level": level, "detail": detail}


def _own_rss_mb() -> float | None:
    try:
        for line in Path("/proc/self/status").read_text().splitlines():
            if line.startswith("VmRSS:"):
                return int(line.split()[1]) / 1024
    except OSError:
        pass
    return None


class Status:
    def __init__(self, settings, slskd=None, plex=None, clock=time.time, lidarr=None, backups=None):
        self.s, self.slskd, self.plex, self.clock = settings, slskd, plex, clock
        self.lidarr = lidarr
        self.backups = backups
        self.path = Path(getattr(settings, "host_stats_path", "") or "/data/host-stats.json")
        self._held_logged = False

    # The Mac (from host-stats.json)

    def host(self) -> dict | None:
        """The Mac's latest figures with their age in seconds, or None if the file is missing or unreadable."""
        try:
            h = json.loads(self.path.read_text())
        except (OSError, ValueError):
            return None
        if not isinstance(h, dict) or not isinstance(h.get("at"), (int, float)):
            return None
        h["age_s"] = max(0, int(self.clock() - h["at"]))
        return h

    def mac_level(self, h: dict | None) -> str:
        if not h or h["age_s"] > STALE_S:
            return "unknown"
        swap_gb = (h.get("swap_used_mb") or 0) / 1024
        if h.get("pressure") == "critical" or swap_gb >= self.s.swap_critical_gb:
            return "bad"
        if h.get("pressure") == "warn" or swap_gb >= self.s.swap_warn_gb:
            return "warn"
        return "ok"

    def hold_reason(self) -> str | None:
        """Why new downloads should wait, or None. Only a fresh, critical reading holds anything up."""
        h = self.host()
        if self.mac_level(h) != "bad":
            if self._held_logged:
                log.info("The Mac has memory to spare again: starting downloads")
                self._held_logged = False
            return None
        why = (f"the Mac is short of memory (swap {_gb(h.get('swap_used_mb') or 0)}, "
               f"pressure {h.get('pressure', 'unknown')})")
        if not self._held_logged:
            log.warning("Holding off new downloads: %s", why)
            self._held_logged = True
        return why

    def _mac_check(self, h: dict | None) -> dict:
        level = self.mac_level(h)
        if h is None:
            return _check("Mac memory", "unknown", "Not reported: the Mac's stats job isn't set up (host/README.md)")
        if level == "unknown":
            return _check("Mac memory", "unknown", f"Last reported {h['age_s'] // 60} minutes ago: is the stats job running?")
        swap = f"swap {_gb(h.get('swap_used_mb') or 0)}"
        pressure = {"normal": "pressure normal", "warn": "pressure high", "critical": "pressure critical"}.get(
            h.get("pressure"), "pressure unknown")
        biggest = ", ".join(f"{a['name']} {_gb(a['mb'])}" for a in (h.get("top") or [])[:3])
        detail = f"{pressure}, {swap}" + (f" · biggest: {biggest}" if biggest else "")
        if level == "bad":
            detail += " · new downloads are waiting"
        return _check("Mac memory", level, detail)

    # Things Crate can check itself

    async def _soulseek(self) -> dict:
        connected = getattr(self.slskd, "connected", None)
        if connected is None:
            return _check("Soulseek", "unknown", "Not set up")
        try:
            ok = await asyncio.wait_for(connected(), 10)
        except Exception:
            ok = False
        return _check("Soulseek", "ok", "Connected") if ok else \
            _check("Soulseek", "bad", "Not connected: is the internet or slskd down? Searches wait until it's back")

    async def _drive(self, name: str, path: str, h: dict | None, must_have_files: bool) -> dict:
        def look():
            st = os.statvfs(path)
            has = any(os.scandir(path)) if must_have_files else True
            return st.f_bavail * st.f_frsize, has
        try:
            free, has = await asyncio.wait_for(asyncio.to_thread(look), DRIVE_TIMEOUT_S)
        except asyncio.TimeoutError:
            return _check(name, "bad", f"Not responding (nothing back from {path} in {DRIVE_TIMEOUT_S} s)")
        except OSError as e:
            return _check(name, "bad", f"Can't read {path}: {e.strerror or e}")
        lacie = (h or {}).get("lacie") or {}
        if not has or lacie.get("mounted") is False:
            return _check(name, "bad", "The LaCie isn't mounted on the Mac" if lacie.get("mounted") is False
                          else f"{path} is empty: is the drive mounted?")
        if free < LOW_SPACE_GB * 1024 ** 3:
            return _check(name, "warn", f"Only {_space(free)}")
        return _check(name, "ok", _space(free))

    async def _plex(self) -> dict:
        if not self.plex or not self.plex.enabled:
            return _check("Plex", "unknown", "Not set up")
        try:
            await asyncio.wait_for(self.plex._get("/identity"), 10)
        except Exception as e:
            return _check("Plex", "bad", f"Not reachable ({type(e).__name__})")
        return _check("Plex", "ok", "Reachable")

    def _lidarr_check(self) -> dict:
        l = self.lidarr
        if l.error:
            return _check("Lidarr", "warn", f"Can't read its albums ({l.error})")
        if l.read_at is None:
            return _check("Lidarr", "unknown", "Not read yet")
        wanted = sum(1 for v in l.albums.values() if v == "wanted")
        return _check("Lidarr", "ok", f"{len(l.albums):,} albums known, {wanted:,} it's looking for")

    def _backup_check(self) -> dict:
        b = self.backups.status()
        if b["error"]:
            return _check("Nightly backup", "warn", f"The last one failed: {b['error']}")
        if not b["last"]:
            return _check("Nightly backup", "unknown", "No copy yet")
        age = self.clock() - time.mktime(time.strptime(b["last"], "%Y-%m-%d"))
        return _check("Nightly backup", "ok" if age < 2 * 86400 else "warn", f"Last copy {b['last']}, {b['count']} kept")

    def _crate_check(self, h: dict | None) -> dict:
        own = ((h or {}).get("containers") or {})
        crate, slskd = own.get("crate"), own.get("slskd")
        rss = crate if crate is not None else _own_rss_mb()
        parts = []
        if rss is not None:
            parts.append(f"Crate {rss:.0f} MB")
        if slskd is not None:
            parts.append(f"slskd {slskd:.0f} MB")
        if (h or {}).get("orbstack_mb"):
            parts.append(f"OrbStack {_gb(h['orbstack_mb'])}")
        if not parts:
            return _check("Crate's memory", "unknown", "Not known")
        level = "warn" if rss is not None and rss >= CRATE_WARN_MB else "ok"
        return _check("Crate's memory", level, ", ".join(parts))

    async def report(self) -> dict:
        h = self.host()
        soulseek, music, downloads, plex = await asyncio.gather(
            self._soulseek(),
            self._drive("Music drive", self.s.import_dir, h, must_have_files=True),
            self._drive("Downloads folder", self.s.slskd_download_dir, h, must_have_files=False),
            self._plex())
        checks = [soulseek, music, downloads, plex, self._mac_check(h), self._crate_check(h)]
        if self.lidarr and self.lidarr.enabled:
            checks.insert(4, self._lidarr_check())
        if self.backups and self.backups.enabled:
            checks.append(self._backup_check())
        levels = {c["level"] for c in checks}
        overall = "bad" if "bad" in levels else "warn" if "warn" in levels else "ok"
        mac = None
        if h:
            mac = {k: h.get(k) for k in ("memory_gb", "pressure", "free_pct", "swap_used_mb", "swap_total_mb",
                                         "orbstack_mb", "plex_mb", "top", "age_s")}
        return {"level": overall, "checks": checks, "held": self.hold_reason(), "mac": mac, "checked_at": self.clock()}
