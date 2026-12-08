"""Pure matching logic: compare Soulseek folders against MusicBrainz releases.

Nothing in here does I/O, so it is easy to test and tune.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import asdict, dataclass, field
from difflib import SequenceMatcher

DISC_DIR = re.compile(r"^(cd|disc|disk)\s*[-_.]?\s*\d{1,2}\b", re.I)
LEADING_NUM = re.compile(r"^\s*(\d{1,3})(?!\d)")
TRACK_PREFIX = re.compile(r"^\s*(\d{1,3}|[a-d]\d{1,2})[\s._)\-]+", re.I)
BRACKETS = re.compile(r"[\(\[\{][^\)\]\}]*[\)\]\}]")


# ---------------------------------------------------------------- data types

@dataclass
class Track:
    pos: int  # 1..N across the whole release
    disc: int
    number: int  # number within its disc
    title: str
    length_ms: int | None = None
    recording_id: str | None = None


@dataclass
class Release:
    id: str
    title: str
    artist: str
    date: str = ""
    country: str = ""
    tracks: list[Track] = field(default_factory=list)
    # Where the tracklist came from: musicbrainz, deezer, itunes, discogs, or soulseek (read from the folder itself)
    source: str = "musicbrainz"

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "Release":
        return cls(**{**d, "tracks": [Track(**t) for t in d["tracks"]]})

    def track(self, pos: int) -> Track:
        return next(t for t in self.tracks if t.pos == pos)


@dataclass
class RemoteFile:
    filename: str  # full remote path, as slskd reports it
    size: int
    ext: str
    bitrate: int | None = None
    length_s: float | None = None

    @property
    def stem(self) -> str:
        base = split_path(self.filename)[-1]
        return base.rsplit(".", 1)[0] if "." in base else base


@dataclass
class Peer:
    username: str
    free_slot: bool = False
    queue_length: int = 0
    upload_speed: int = 0


# ---------------------------------------------------------------- text helpers

def split_path(p: str) -> list[str]:
    return [x for x in re.split(r"[\\/]", p) if x]


def norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()
    s = s.lower().replace("&", " and ")
    s = re.sub(r"[^a-z0-9]+", " ", s)
    return " ".join(s.split())


def strip_brackets(s: str) -> str:
    return BRACKETS.sub(" ", s)


def title_sim(expected: str, found: str) -> float:
    """0..1 similarity between a track title and a filename stem (or another title)."""
    found_variants = {found, TRACK_PREFIX.sub("", found)}
    for v in list(found_variants):
        if " - " in v:
            found_variants.add(v.rsplit(" - ", 1)[-1])
    exp_variants = {norm(expected), norm(strip_brackets(expected))}
    best = 0.0
    for fv in found_variants:
        for f in {norm(fv), norm(strip_brackets(fv))}:
            for e in exp_variants:
                if not e or not f:
                    continue
                r = SequenceMatcher(None, e, f).ratio()
                if e == f or (len(e) >= 4 and f.endswith(" " + e)):
                    r = 1.0
                elif len(e) >= 4 and e in f:
                    r = max(r, 0.9)
                best = max(best, r)
    return best


def leading_number(stem: str) -> int | None:
    m = LEADING_NUM.match(stem)
    return int(m.group(1)) if m else None


def build_queries(artist: str, album: str) -> list[str]:
    """Soulseek search strings, most specific first.

    The album-only query matters: the Soulseek server silently blocks searches
    containing some artist names.
    """
    a, b = norm(strip_brackets(artist)), norm(strip_brackets(album))
    queries = [f"{a} {b}".strip()]
    if len(b) >= 8 and len(b.split()) >= 2:
        queries.append(b)
    full = norm(f"{artist} {album}")
    if full not in queries:
        queries.append(full)
    return [q for q in dict.fromkeys(queries) if q]


# ---------------------------------------------------------------- grouping

def group_folders(responses: list[dict]) -> dict[tuple[str, str], tuple[Peer, list[RemoteFile]]]:
    """slskd search responses -> {(username, folder): (peer, files)}.

    "CD1"/"Disc 2" sub-folders are merged into their parent folder.
    """
    out: dict[tuple[str, str], tuple[Peer, list[RemoteFile]]] = {}
    for r in responses:
        peer = Peer(
            username=r["username"],
            free_slot=bool(r.get("hasFreeUploadSlot")),
            queue_length=int(r.get("queueLength") or 0),
            upload_speed=int(r.get("uploadSpeed") or 0),
        )
        for f in r.get("files") or []:
            parts = split_path(f["filename"])
            parent = parts[:-1]
            if len(parent) > 1 and DISC_DIR.match(parent[-1]):
                parent = parent[:-1]
            folder = "\\".join(parent)
            ext = (f.get("extension") or "").lower().lstrip(".")
            if not ext and "." in parts[-1]:
                ext = parts[-1].rsplit(".", 1)[-1].lower()
            rf = RemoteFile(
                filename=f["filename"],
                size=int(f.get("size") or 0),
                ext=ext,
                bitrate=f.get("bitRate"),
                length_s=f.get("length"),
            )
            key = (peer.username, folder)
            if key not in out:
                out[key] = (peer, [])
            out[key][1].append(rf)
    return out


def choose_format(files: list[RemoteFile], prefs: list[str], min_mp3_bitrate: int) -> tuple[str, list[RemoteFile]] | None:
    """Pick the most preferred acceptable format present in the folder."""
    for fmt in prefs:
        ok = [
            f for f in files
            if f.ext == fmt and not (fmt == "mp3" and f.bitrate and f.bitrate < min_mp3_bitrate)
        ]
        if ok:
            return fmt, ok
    return None


# ---------------------------------------------------------------- matching

@dataclass
class Match:
    file_index: int
    title_sim: float
    duration_diff: float | None  # seconds, None if unknown


def map_files(release: Release, files: list[RemoteFile], tol_s: float = 7) -> dict[int, Match]:
    """Assign files to the release's tracks. Returns {track pos: Match}."""
    pairs = []
    for t in release.tracks:
        for i, f in enumerate(files):
            ts = title_sim(t.title, f.stem)
            dd = None
            if t.length_ms and f.length_s:
                dd = abs(t.length_ms / 1000 - f.length_s)
                ds = max(0.0, 1 - dd / (tol_s * 2))
            else:
                ds = 0.5
            n = leading_number(f.stem)
            ns = 1.0 if n is not None and n in (t.number, t.disc * 100 + t.number) else 0.0
            if ts >= 0.5 or (ns and ds >= 0.7):
                pairs.append((0.6 * ts + 0.25 * ds + 0.15 * ns, t.pos, i, ts, dd))
    pairs.sort(key=lambda p: p[0], reverse=True)
    mapping: dict[int, Match] = {}
    used: set[int] = set()
    for _, pos, i, ts, dd in pairs:
        if pos in mapping or i in used:
            continue
        mapping[pos] = Match(i, ts, dd)
        used.add(i)
    return mapping


def peer_score(p: Peer) -> float:
    return (
        0.5 * (1.0 if p.free_slot else 0.0)
        + 0.3 * (1 - min(p.queue_length, 50) / 50)
        + 0.2 * min(1.0, p.upload_speed / 2_000_000)
    )


def score_folder(release: Release, fmt: str, files: list[RemoteFile], peer: Peer,
                 prefs: list[str], tol_s: float = 7) -> tuple[float, dict]:
    n = len(release.tracks) or 1
    m = map_files(release, files, tol_s)
    coverage = len(m) / n
    title_avg = sum(x.title_sim for x in m.values()) / len(m) if m else 0.0
    known = [x.duration_diff for x in m.values() if x.duration_diff is not None]
    dur_ok = sum(1 for d in known if d <= tol_s) / len(known) if known else 0.5
    extra = max(0, len(files) - n)  # e.g. deluxe edition when you want the standard one
    extra_penalty = min(0.15, 0.03 * extra)
    fmt_score = max(0.0, 1 - 0.3 * prefs.index(fmt)) if fmt in prefs else 0.0
    ps = peer_score(peer)
    score = 0.5 * coverage + 0.15 * title_avg + 0.15 * dur_ok + 0.1 * fmt_score + 0.1 * ps - extra_penalty
    breakdown = {
        "coverage": round(coverage, 3), "titles": round(title_avg, 3), "durations": round(dur_ok, 3),
        "format": round(fmt_score, 3), "peer": round(ps, 3), "extra_files": extra,
        "matched": len(m), "tracks": n,
    }
    return round(score, 4), breakdown


def dedupe_releases(releases: list[Release]) -> list[Release]:
    """Many releases in a group share a tracklist; only score each tracklist once."""
    seen, out = set(), []
    for r in releases:
        sig = tuple(norm(t.title) for t in r.tracks)
        if sig not in seen:
            seen.add(sig)
            out.append(r)
    return out


def rank(releases: list[Release], responses: list[dict], prefs: list[str],
         min_mp3_bitrate: int = 256, tol_s: float = 7, min_coverage: float = 0.5) -> list[dict]:
    """Score every folder in the search results; best first."""
    releases = dedupe_releases(releases)
    out = []
    for (username, folder), (peer, files) in group_folders(responses).items():
        chosen = choose_format(files, prefs, min_mp3_bitrate)
        if not chosen:
            continue
        fmt, ffiles = chosen
        best = None
        for rel in releases:
            score, bd = score_folder(rel, fmt, ffiles, peer, prefs, tol_s)
            if bd["coverage"] >= min_coverage and (best is None or score > best[0]):
                best = (score, bd, rel)
        if best:
            out.append({
                "username": username, "directory": folder, "release_id": best[2].id,
                "score": best[0], "fmt": fmt, "breakdown": best[1],
                "files": [asdict(f) for f in ffiles],
            })
    out.sort(key=lambda c: c["score"], reverse=True)
    return out


# ---------------------------------------------------------------- no tracklist anywhere: judge folders on their own

def _disc_of(filename: str) -> int:
    parts = split_path(filename)
    if len(parts) > 1 and DISC_DIR.match(parts[-2]):
        m = re.search(r"\d{1,2}", parts[-2])
        return int(m.group()) if m else 1
    return 1


def _clean_title(stem: str) -> str:
    t = TRACK_PREFIX.sub("", stem).strip()
    if " - " in t:  # "Artist - Album - 03 - Title" or "Artist - Title"
        t = t.rsplit(" - ", 1)[-1]
    return t.strip() or stem


def folder_release(username: str, folder: str, files: list[RemoteFile], artist: str, album: str) -> Release:
    """A tracklist read from the folder itself, for albums no catalogue knows: the files, in order."""
    import hashlib
    ordered = sorted(files, key=lambda f: (_disc_of(f.filename), leading_number(f.stem) or 999, f.filename.lower()))
    tracks, counters = [], {}
    for i, f in enumerate(ordered, 1):
        disc = _disc_of(f.filename)
        counters[disc] = counters.get(disc, 0) + 1
        n = leading_number(f.stem)
        number = n % 100 if n and n >= 100 else (n or counters[disc])
        tracks.append(Track(pos=i, disc=disc, number=number, title=_clean_title(f.stem),
                            length_ms=int(f.length_s * 1000) if f.length_s else None))
    rid = "slsk:" + hashlib.sha1(f"{username}\0{folder}".encode()).hexdigest()[:12]
    return Release(id=rid, title=album, artist=artist, tracks=tracks, source="soulseek")


def numbering_score(files: list[RemoteFile]) -> float:
    """1.0 when the tracks are numbered 1..N with nothing missing (per disc)."""
    by_disc: dict[int, set[int]] = {}
    for f in files:
        n = leading_number(f.stem)
        if n is None:
            continue
        n = n % 100 if n >= 100 else n
        by_disc.setdefault(_disc_of(f.filename), set()).add(n)
    if not by_disc:
        return 0.0
    want = sum(max(ns) for ns in by_disc.values())
    have = sum(len(ns) for ns in by_disc.values())
    return min(have, len(files)) / max(want, len(files))


def rank_loose(artist: str, album: str, responses: list[dict], prefs: list[str],
               min_mp3_bitrate: int = 256) -> tuple[list[dict], list[Release]]:
    """Rank folders when there is no tracklist to check them against.

    What counts: the folder's name matches the album (and artist), tracks numbered 1..N with none missing, other
    people sharing the same number of tracks (the real album tends to agree with itself), format and the peer.
    These are never downloaded without you picking one.
    """
    folders = []
    for (username, folder), (peer, files) in group_folders(responses).items():
        chosen = choose_format(files, prefs, min_mp3_bitrate)
        if not chosen:
            continue
        fmt, ffiles = chosen
        parts = split_path(folder)
        last = parts[-1] if parts else ""
        album_sim = max(title_sim(album, last), title_sim(f"{artist} {album}", last))
        if album_sim < 0.6:
            continue
        artist_sim = max([title_sim(artist, p) for p in parts[-3:]] + [title_sim(artist, f.stem) for f in ffiles[:3]]
                         + [0.0])
        folders.append((username, folder, peer, fmt, ffiles, album_sim, artist_sim))
    counts: dict[int, int] = {}
    for f in folders:
        counts[len(f[4])] = counts.get(len(f[4]), 0) + 1
    out, releases = [], []
    for username, folder, peer, fmt, ffiles, album_sim, artist_sim in folders:
        name = 0.65 * album_sim + 0.35 * min(1.0, artist_sim)
        numbering = numbering_score(ffiles)
        agree = counts[len(ffiles)] - 1  # other folders with the same number of tracks
        consensus = min(1.0, agree / 3)
        fmt_score = max(0.0, 1 - 0.3 * prefs.index(fmt)) if fmt in prefs else 0.0
        ps = peer_score(peer)
        score = round(0.4 * name + 0.2 * numbering + 0.15 * consensus + 0.1 * fmt_score + 0.15 * ps, 4)
        rel = folder_release(username, folder, ffiles, artist, album)
        releases.append(rel)
        out.append({
            "username": username, "directory": folder, "release_id": rel.id, "score": score, "fmt": fmt,
            "breakdown": {"name": round(name, 3), "numbering": round(numbering, 3), "agree": agree,
                          "format": round(fmt_score, 3), "peer": round(ps, 3), "matched": len(ffiles),
                          "tracks": len(ffiles), "coverage": 1.0, "loose": True},
            "files": [asdict(f) for f in ffiles],
        })
    order = sorted(range(len(out)), key=lambda i: out[i]["score"], reverse=True)
    return [out[i] for i in order], [releases[i] for i in order]
