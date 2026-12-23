"""The library index: which albums are already in /music, so search can say "In library".

One row per album folder (<library>/<Artist>/<Album (Year)>/, with or without CD 01/CD 02 inside).
For each, one audio file is read for its tags. An album matches a search result on its MusicBrainz
release-group ID when the files carry one (Crate's and Beets' imports do), otherwise on its
normalised artist and album name, from the tags and from the folder names.

The first scan reads every album. Later scans only re-read folders whose modification time changed.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import time
import unicodedata
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

log = logging.getLogger(__name__)

AUDIO = {".flac", ".mp3", ".m4a", ".mp4", ".ogg", ".oga", ".opus", ".wav", ".aif", ".aiff", ".wma", ".ape", ".wv"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS library(
  path TEXT PRIMARY KEY, mtime REAL NOT NULL,
  artist TEXT, album TEXT, year TEXT, rg_mbid TEXT, scanned_at REAL NOT NULL,
  has_audio INTEGER NOT NULL DEFAULT 1);  -- 0: a folder like Artwork, remembered so it isn't re-read
CREATE TABLE IF NOT EXISTS library_keys(key TEXT NOT NULL, path TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS ix_lib_rg ON library(rg_mbid);
CREATE INDEX IF NOT EXISTS ix_lib_key ON library_keys(key);
CREATE INDEX IF NOT EXISTS ix_lib_key_path ON library_keys(path);
CREATE TABLE IF NOT EXISTS settings_kv(k TEXT PRIMARY KEY, v TEXT);
"""
# Added in 0.9 for library upgrades: how many tracks, the most common format, and whether that format is lossless.
# Adding them makes the next scan read every album again (once), as the first scan did.
COLUMNS = {"tracks": "INTEGER", "fmt": "TEXT", "lossless": "INTEGER"}
INDEX_VERSION = "2"
LOSSLESS = {"flac", "alac", "wav", "aif", "aiff", "ape", "wv"}

_DASHES = dict.fromkeys(map(ord, "‐‑‒–—―−"), "-")
_BRACKETS = re.compile(r"\s*[\(\[\{][^\)\]\}]*[\)\]\}]")
_DISC = re.compile(r"\s*[-,:]?\s*\b(disc|disk|cd)\s*\d+\s*$")


def norm(name: str | None) -> str:
    """A name reduced to what matters for matching: "The Antics (Special Edition Disc 1)" -> "antics"."""
    if not name:
        return ""
    s = unicodedata.normalize("NFKD", name.translate(_DASHES))
    s = "".join(c for c in s if not unicodedata.combining(c)).casefold().strip()
    s = s.replace("&", " and ")
    unbracketed = _BRACKETS.sub("", s).strip()
    s = _DISC.sub("", unbracketed or s).strip()
    s = re.sub(r"^the\s+", "", s)
    s = re.sub(r",\s*the$", "", s)
    letters = "".join(c for c in s if c.isalnum())
    # Names made only of punctuation (the band !!!) keep it.
    return letters or re.sub(r"\s+", "", s)


def key(artist: str | None, album: str | None) -> str | None:
    a, b = norm(artist), norm(album)
    return f"{a}|{b}" if a and b else None


# ---------------------------------------------------------------------------- reading tags

def _first(tags, *names) -> str | None:
    """The first value of any of these tags. Names are matched loosely: case and punctuation are
    ignored, and a name also matches as the end of a longer key, so "musicbrainz release group id"
    finds FLAC's MUSICBRAINZ_RELEASEGROUPID, MP3's TXXX:MusicBrainz Release Group Id and
    M4A's ----:com.apple.iTunes:MusicBrainz Release Group Id."""
    if not tags:
        return None
    flat = {re.sub(r"[^a-z0-9]", "", str(k).lower()): v for k, v in tags.items()}
    for name in names:
        want = re.sub(r"[^a-z0-9]", "", name.lower())
        for k, v in flat.items():
            if k == want or (len(want) > 8 and k.endswith(want)):
                v = v.text if hasattr(v, "text") else v  # ID3 frames
                v = v[0] if isinstance(v, (list, tuple)) and v else v
                if isinstance(v, bytes):  # MP4 freeform
                    v = v.decode("utf-8", "replace")
                v = str(v).strip() if v is not None else ""
                if v:
                    return v
    return None


def _format(path: Path, f) -> str:
    """flac, mp3, ... and for .m4a, alac (lossless) or aac, from the file's codec."""
    ext = path.suffix.lower().lstrip(".")
    if ext in ("m4a", "mp4"):
        codec = str(getattr(getattr(f, "info", None), "codec", "") or "").lower()
        return "alac" if codec.startswith("alac") else "aac"
    return ext


def read_tags(path: Path) -> dict:
    import mutagen

    try:
        f = mutagen.File(path)
    except Exception as e:  # unreadable or not really audio
        log.debug("can't read %s: %s", path, e)
        return {}
    tags = getattr(f, "tags", None) if f else None
    return {
        "fmt": _format(path, f),
        "artist": _first(tags, "albumartist", "album_artist", "album artist", "TPE2", "aART")
        or _first(tags, "artist", "TPE1", "\xa9ART"),
        "track_artist": _first(tags, "artist", "TPE1", "\xa9ART"),
        "album": _first(tags, "album", "TALB", "\xa9alb"),
        "year": (_first(tags, "date", "originaldate", "year", "TDRC", "TYER", "\xa9day") or "")[:4] or None,
        "rg_mbid": _first(tags, "musicbrainz release group id", "musicbrainz_releasegroupid"),
    }


def _audio_in(folder: Path) -> list[Path]:
    try:
        return sorted(p for p in folder.iterdir()
                      if p.suffix.lower() in AUDIO and not p.name.startswith(".") and p.is_file())
    except OSError:
        return []


def _subdirs(folder: Path) -> list[Path]:
    try:
        return sorted(p for p in folder.iterdir() if p.is_dir() and not p.name.startswith("."))
    except OSError:
        return []


@dataclass
class Album:
    path: str
    mtime: float
    artist: str | None = None
    album: str | None = None
    year: str | None = None
    rg_mbid: str | None = None
    keys: set[str] = field(default_factory=set)
    has_audio: bool = True
    tracks: int | None = None
    fmt: str | None = None
    lossless: bool | None = None


def folder_mtime(folder: Path) -> float:
    """The album folder's mtime, or a disc folder's inside it if later (adding a track to CD 02
    changes CD 02's mtime, not the album folder's)."""
    times = [folder.stat().st_mtime] + [d.stat().st_mtime for d in _subdirs(folder)]
    return max(times)


def album_folders(root: Path) -> list[Path]:
    """<root>/<Artist>/<Album>, plus artist folders that hold tracks directly."""
    out = []
    for artist in _subdirs(root):
        out.extend(_subdirs(artist))
        if _audio_in(artist):
            out.append(artist)
    return out


def read_album(folder: Path, root: Path) -> Album:
    files = _audio_in(folder)
    every = list(files)
    for d in _subdirs(folder):  # CD 01, CD 02, ...
        inside = _audio_in(d)
        every.extend(inside)
        files = files or inside
    if not files:
        return Album(str(folder), folder_mtime(folder), has_audio=False)
    t = read_tags(files[0])
    exts = Counter(p.suffix.lower() for p in every)
    common = exts.most_common(1)[0][0].lstrip(".")
    fmt = t.get("fmt") if t.get("fmt") and Path(files[0]).suffix.lower() == "." + common else common
    if fmt in ("m4a", "mp4"):
        fmt = "aac"
    a = Album(str(folder), folder_mtime(folder), t.get("artist"), t.get("album"), t.get("year"), t.get("rg_mbid"),
              tracks=len(every), fmt=fmt, lossless=fmt in LOSSLESS)
    rel = folder.relative_to(root).parts
    folder_artist = rel[0]
    folder_album = re.sub(r"\s*\(\d{4}\)\s*$", "", rel[1]) if len(rel) > 1 else None
    for artist in {t.get("artist"), t.get("track_artist"), folder_artist}:
        for album in {t.get("album"), folder_album}:
            k = key(artist, album)
            if k:
                a.keys.add(k)
    a.artist = a.artist or folder_artist
    a.album = a.album or folder_album
    return a


# ---------------------------------------------------------------------------- the index

class Library:
    def __init__(self, db, root: str, scan_hours: float = 24, clock=time.time):
        self.c = db.c
        self.c.executescript(SCHEMA)
        have = {r[1] for r in self.c.execute("PRAGMA table_info(library)")}
        for name, kind in COLUMNS.items():
            if name not in have:
                self.c.execute(f"ALTER TABLE library ADD COLUMN {name} {kind}")
        self.root = Path(root)
        self.scan_hours = scan_hours
        self.clock = clock
        self.scanning = False
        self.progress = (0, 0)  # done, to do
        self.error: str | None = None
        self._lock = asyncio.Lock()

    # ------------------------------------------------------------ status
    def _kv(self, k: str) -> str | None:
        r = self.c.execute("SELECT v FROM settings_kv WHERE k=?", (k,)).fetchone()
        return r[0] if r else None

    def _set_kv(self, k: str, v: str) -> None:
        self.c.execute("INSERT INTO settings_kv(k, v) VALUES(?, ?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", (k, v))

    def status(self) -> dict:
        last = self._kv("library_last_scan")
        return {
            "albums": self.c.execute("SELECT COUNT(*) FROM library WHERE has_audio=1").fetchone()[0],
            "last_scan_at": float(last) if last else None,
            "scanning": self.scanning,
            "scanned": self.progress[0],
            "to_scan": self.progress[1],
            "error": self.error,
        }

    # ------------------------------------------------------------ scanning
    async def run_forever(self) -> None:
        """Scans at start-up if one is due (the first scan reads everything), then once every scan_hours. An index
        from an older version is read again straight away. A failed scan (say, the drive isn't mounted) is tried
        again ten minutes later."""
        while True:
            last = self._kv("library_last_scan")
            due = self.clock() >= (float(last) if last else 0) + self.scan_hours * 3600
            if due or self._kv("library_index_version") != INDEX_VERSION:
                await self._scan_logged()
            await asyncio.sleep(600)

    def start_scan(self) -> bool:
        """Starts a scan in the background unless one is running. Returns whether it started."""
        if self.scanning:
            return False
        asyncio.get_running_loop().create_task(self._scan_logged())
        return True

    async def _scan_logged(self) -> None:
        try:
            await self.scan()
        except Exception:
            log.exception("library scan failed")

    async def scan(self, full: bool = False) -> dict:
        async with self._lock:
            self.scanning, self.error = True, None
            try:
                return await self._scan(full)
            except Exception as e:
                self.error = str(e)
                raise
            finally:
                self.scanning = False

    async def _scan(self, full: bool) -> dict:
        started = self.clock()

        def listing():
            if not self.root.is_dir():
                return None
            return {str(p): folder_mtime(p) for p in album_folders(self.root)}

        on_disk = await asyncio.to_thread(listing)
        known = dict(self.c.execute("SELECT path, mtime FROM library").fetchall())
        full = full or self._kv("library_index_version") != INDEX_VERSION  # new columns: read everything once
        if not on_disk:
            # An unmounted drive looks like an empty library: never wipe the index because of it.
            raise RuntimeError(f"No albums found in {self.root}. Is the drive mounted?")
        changed = [p for p, m in on_disk.items() if full or known.get(p) != m]
        gone = [p for p in known if p not in on_disk]
        self.progress = (0, len(changed))
        for i in range(0, len(changed), 50):
            chunk = changed[i:i + 50]
            albums = await asyncio.to_thread(lambda: [read_album(Path(p), self.root) for p in chunk])
            for a in albums:
                self._save(a)
            self.progress = (i + len(chunk), len(changed))
        for p in gone:
            self._remove(p)
        self._set_kv("library_last_scan", str(self.clock()))
        self._set_kv("library_index_version", INDEX_VERSION)
        result = {"albums": len(on_disk), "read": len(changed), "removed": len(gone),
                  "seconds": round(self.clock() - started, 1)}
        log.info("library scan: %s", result)
        return result

    async def index_folder(self, folder: str | Path) -> None:
        """Adds or refreshes one album folder, e.g. right after Crate files an album."""
        self._save(await asyncio.to_thread(read_album, Path(folder), self.root))

    def _save(self, a: Album) -> None:
        self.c.execute("BEGIN")
        try:
            self.c.execute(
                "INSERT INTO library(path, mtime, artist, album, year, rg_mbid, scanned_at, has_audio, tracks, fmt, "
                "lossless) VALUES(?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(path) DO UPDATE SET mtime=excluded.mtime, "
                "artist=excluded.artist, album=excluded.album, year=excluded.year, rg_mbid=excluded.rg_mbid, "
                "scanned_at=excluded.scanned_at, has_audio=excluded.has_audio, tracks=excluded.tracks, "
                "fmt=excluded.fmt, lossless=excluded.lossless",
                (a.path, a.mtime, a.artist, a.album, a.year, a.rg_mbid, self.clock(), int(a.has_audio), a.tracks,
                 a.fmt, None if a.lossless is None else int(a.lossless)))
            self.c.execute("DELETE FROM library_keys WHERE path=?", (a.path,))
            self.c.executemany("INSERT INTO library_keys(key, path) VALUES(?, ?)", [(k, a.path) for k in a.keys])
            self.c.execute("COMMIT")
        except Exception:
            self.c.execute("ROLLBACK")
            raise

    def forget(self, path: str) -> None:
        """An album folder that's gone (an upgrade moved the old copy away)."""
        self._remove(str(path))

    def album_at(self, path: str) -> dict | None:
        r = self.c.execute("SELECT * FROM library WHERE path=? AND has_audio=1", (str(path),)).fetchone()
        return dict(r) if r else None

    def _remove(self, path: str) -> None:
        self.c.execute("DELETE FROM library WHERE path=?", (path,))
        self.c.execute("DELETE FROM library_keys WHERE path=?", (path,))

    # ------------------------------------------------------------ lookups
    def match(self, rg_mbid: str | None, artist: str | None, album: str | None) -> str | None:
        """"mbid" or "name" if this album is in the library, else None."""
        if rg_mbid and self.c.execute("SELECT 1 FROM library WHERE rg_mbid=? LIMIT 1", (rg_mbid,)).fetchone():
            return "mbid"
        k = key(artist, album)
        if k and self.c.execute("SELECT 1 FROM library_keys WHERE key=? LIMIT 1", (k,)).fetchone():
            return "name"
        return None
