"""Write MusicBrainz tags into finished files so Navidrome/Plex file them correctly.

Album-level fields and MusicBrainz IDs are always set from MusicBrainz. The track
artist is only filled in when the file has none (MusicBrainz track artists can
differ per track, e.g. features, and the file usually has them right).

Albums whose tracklist came from elsewhere (Deezer, Apple Music, Discogs) get the same names and numbers but no
MusicBrainz IDs. Albums judged from the Soulseek folder alone keep the file's own track titles when it has them.
"""

from __future__ import annotations

import logging
from pathlib import Path

from .matching import Release, Track

log = logging.getLogger(__name__)


def original_date(release: Release, first_release: str | None) -> str:
    """The album's first release: the release group's date, or this edition's, whichever is earlier."""
    dates = [d for d in (first_release, release.date) if d]
    return min(dates) if dates else ""


def tag_file(path: str, release: Release, track: Track, rg_mbid: str | None, total_tracks: int,
             total_discs: int, first_release: str | None = None) -> None:
    """first_release: the release group's first release date. The original-date tags are always rewritten from it
    (or the edition's date), so a stale or mistyped ORIGINALDATE from the uploader can't give Plex the wrong year."""
    try:
        ext = Path(path).suffix.lower()
        orig = original_date(release, first_release)
        if ext == ".flac":
            _flac(path, release, track, rg_mbid, total_tracks, total_discs, orig)
        elif ext == ".mp3":
            _mp3(path, release, track, rg_mbid, total_tracks, total_discs, orig)
    except Exception as e:  # tagging must never lose a finished album
        log.warning("could not tag %s: %s", path, e)


def _flac(path, release, track, rg_mbid, total_tracks, total_discs, orig=""):
    from mutagen.flac import FLAC
    f = FLAC(path)
    values = {
        "ALBUM": release.title,
        "ALBUMARTIST": release.artist,
        "TITLE": track.title,
        "TRACKNUMBER": str(track.number),
        "TRACKTOTAL": str(total_tracks),
        "DISCNUMBER": str(track.disc),
        "DISCTOTAL": str(total_discs),
    }
    if release.source == "musicbrainz":
        values["MUSICBRAINZ_ALBUMID"] = release.id
    if release.source == "soulseek" and f.get("TITLE"):
        del values["TITLE"]
    if release.date:
        values["DATE"] = release.date
        values["YEAR"] = release.date[:4]
    for k in ("ORIGINALDATE", "ORIGINALYEAR", "ORIGINAL_YEAR", "RELEASEDATE"):
        if k in f:
            del f[k]
    if orig:
        values["ORIGINALDATE"] = orig
        values["ORIGINALYEAR"] = orig[:4]
    if rg_mbid:
        values["MUSICBRAINZ_RELEASEGROUPID"] = rg_mbid
    if track.recording_id:
        values["MUSICBRAINZ_TRACKID"] = track.recording_id
    for k, v in values.items():
        f[k] = v
    if not f.get("ARTIST"):
        f["ARTIST"] = release.artist
    f.save()


def _mp3(path, release, track, rg_mbid, total_tracks, total_discs, orig=""):
    from mutagen.id3 import ID3, ID3NoHeaderError, TALB, TDOR, TDRC, TIT2, TPE1, TPE2, TPOS, TRCK, TXXX, UFID
    try:
        tags = ID3(path)
    except ID3NoHeaderError:
        tags = ID3()
    tags.setall("TALB", [TALB(encoding=3, text=release.title)])
    tags.setall("TPE2", [TPE2(encoding=3, text=release.artist)])
    if not (release.source == "soulseek" and tags.getall("TIT2")):
        tags.setall("TIT2", [TIT2(encoding=3, text=track.title)])
    tags.setall("TRCK", [TRCK(encoding=3, text=f"{track.number}/{total_tracks}")])
    tags.setall("TPOS", [TPOS(encoding=3, text=f"{track.disc}/{total_discs}")])
    if release.date:
        tags.setall("TDRC", [TDRC(encoding=3, text=release.date)])
    for frame in ("TDOR", "TORY", "TYER", "TXXX:originalyear", "TXXX:ORIGINALYEAR"):
        tags.delall(frame)
    if orig:
        tags.setall("TDOR", [TDOR(encoding=3, text=orig)])
    if not tags.getall("TPE1"):
        tags.add(TPE1(encoding=3, text=release.artist))
    if release.source == "musicbrainz":
        tags.add(TXXX(encoding=3, desc="MusicBrainz Album Id", text=release.id))
    if rg_mbid:
        tags.add(TXXX(encoding=3, desc="MusicBrainz Release Group Id", text=rg_mbid))
    if track.recording_id:
        tags.add(UFID(owner="http://musicbrainz.org", data=track.recording_id.encode()))
    tags.save(path)
