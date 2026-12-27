"""Albums that are in the library twice: from Crate and from Lidarr, or as "Album" and "Album (Deluxe Edition)".

Two folders are the same album when they carry the same MusicBrainz ID. Without IDs to go on, the same artist and
album name counts, but that can be wrong (two different self-titled albums), so when the names or years differ the
group is marked as not certain. Folders that MusicBrainz says are different albums are never listed together, nor
are the discs of one set. This only lists them: Crate never deletes anything.
"""

from __future__ import annotations

import re
from collections import defaultdict
from pathlib import Path

from .library import key, norm

_DISC = re.compile(r"\b(?:disc|disk|cd)\s*(\d+)", re.I)


def _disc(row) -> str | None:
    m = _DISC.search(row["album"] or "") or _DISC.search(Path(row["path"]).name)
    return m[1].lstrip("0") if m else None


def _plain(name: str | None) -> str:
    return " ".join((name or "").casefold().split())


def _groups(rows: list) -> list[list]:
    out: list[list] = []
    by_rg, rest = defaultdict(list), defaultdict(list)
    for r in rows:
        k = key(r["artist"], r["album"])
        if r["rg_mbid"]:
            by_rg[r["rg_mbid"]].append(r)
        elif k:
            rest[k].append(r)
    # Untagged folders join the tagged album of the same name, when there's only one it could be.
    names = defaultdict(set)
    for rg, rs in by_rg.items():
        for r in rs:
            names[key(r["artist"], r["album"])].add(rg)
    for k, rs in rest.items():
        rgs = names.get(k, set())
        if len(rgs) == 1:
            by_rg[next(iter(rgs))].extend(rs)
        else:
            out.append(rs)
    out.extend(by_rg.values())
    return [g for g in out if len(g) > 1]


def _certain(group: list) -> bool:
    if len({r["rg_mbid"] for r in group}) == 1 and group[0]["rg_mbid"]:
        return True
    return len({_plain(r["album"]) for r in group}) == 1 and len({r["year"] for r in group if r["year"]}) <= 1


def find(c, root: str, plays: dict[str, int] | None = None) -> list[dict]:
    """[{"artist", "album", "certain", "plays", "copies": [...]}], certain ones first, then most played. Each group's
    best copy comes first: lossless, then most tracks, then tagged with its MusicBrainz ID."""
    rows = [dict(r) for r in c.execute("SELECT * FROM library WHERE has_audio=1 AND artist IS NOT NULL "
                                       "AND album IS NOT NULL ORDER BY path")]
    out = []
    for g in _groups(rows):
        discs = [_disc(r) for r in g]
        if all(discs) and len(set(discs)) == len(g):
            continue  # disc 1 and disc 2 of the same set, each in its own folder
        g.sort(key=lambda r: (-(r["lossless"] or 0), -(r["tracks"] or 0), not r["rg_mbid"], r["path"]))
        out.append({
            "artist": g[0]["artist"], "album": g[0]["album"], "certain": _certain(g),
            "plays": max(((plays or {}).get(key(r["artist"], r["album"]) or "", 0) for r in g), default=0),
            "copies": [{"path": r["path"], "folder": _under(r["path"], root), "album": r["album"], "year": r["year"],
                        "tracks": r["tracks"], "fmt": r["fmt"], "lossless": bool(r["lossless"]),
                        "tagged": bool(r["rg_mbid"])} for r in g]})
    out.sort(key=lambda d: (not d["certain"], -d["plays"], norm(d["artist"]), norm(d["album"])))
    return out


def _under(path: str, root: str) -> str:
    """The folder as you'd look for it in Finder: Artist/Album (Year)."""
    p = Path(path)
    return str(p.relative_to(root)) if p.is_relative_to(root) else path
