"""For you: weekly suggestions from what you play and rate in Plex.

- Because you play X: for the artists you play most, ListenBrainz's similar artists that aren't in your library,
  with their latest studio album each.
- Rated highly, few albums: artists whose tracks (or albums) you've rated 4 or 5 stars in Plex but own few albums
  of, with the studio albums you're missing.

They go into Picks as a "For you" issue, with a notification. Nothing is requested without you tapping Get, and
anything already suggested, requested or in the library is left out (a pick you hid is never suggested again).
"""

from __future__ import annotations

import asyncio
import logging
import time
import urllib.parse
from collections import defaultdict

import httpx

from .library import key, norm
from .watch import SKIP

log = logging.getLogger(__name__)

TITLE = "For you"
LB_SIMILAR = "https://labs.api.listenbrainz.org/similar-artists/json"
LB_ALGORITHM = "session_based_days_7500_session_300_contribution_5_threshold_10_limit_100_filter_True_skip_30"
UA = "crate-server/0.10 ( https://github.com/paulholmes82/crate )"

TOP_PLAYED = 10        # artists you play most (and loved-track artists), to find similar artists for
SIMILAR_PER_SEED = 25  # ListenBrainz's most similar artists considered for each
NEW_ARTISTS = 8        # new artists suggested in one issue
FAVOURITE_RATING = 8   # Plex ratings are 0-10: 8 is four stars
FAVOURITE_MIN_TRACKS = 2  # tracks rated 4-5 stars before an artist counts as a favourite
FAVOURITE_MAX_OWNED = 3
FAVOURITE_GAPS_EACH = 2
MOST = 15              # picks in one issue


def stars(rating: float) -> str:
    n = max(1, min(5, round(rating / 2)))
    return "★" * n


class Suggester:
    def __init__(self, db, mb, library, picks, jobs_db, notifier, plex, artists, *, every_days: float = 7,
                 http: httpx.AsyncClient | None = None, pause_s: float = 1.0, clock=time.time):
        self.c, self.mb, self.library, self.picks = db.c, mb, library, picks
        self.jobs_db, self.notifier, self.plex, self.artists = jobs_db, notifier, plex, artists
        self.every_days, self.pause_s, self.clock = every_days, pause_s, clock
        self.http = http or httpx.AsyncClient(timeout=30, headers={"User-Agent": UA})
        self.c.execute("CREATE TABLE IF NOT EXISTS settings_kv(k TEXT PRIMARY KEY, v TEXT)")

    def _get_kv(self, k):
        row = self.c.execute("SELECT v FROM settings_kv WHERE k=?", (k,)).fetchone()
        return row[0] if row else None

    def due(self) -> bool:
        last = self._get_kv("suggest_last_run")
        return self.clock() >= (float(last) if last else 0) + self.every_days * 86400

    async def run_forever(self, check_every: float = 3600, first_wait: float = 900) -> None:
        await asyncio.sleep(first_wait)  # not in the busy first minutes after a restart
        while True:
            if self.due():
                try:
                    await self.run()
                except Exception:
                    log.exception("For you suggestions failed")
            await asyncio.sleep(check_every)

    async def similar(self, mbid: str) -> list[dict]:
        for attempt in range(2):
            try:
                r = await self.http.get(LB_SIMILAR, params={"artist_mbids": mbid, "algorithm": LB_ALGORITHM})
                r.raise_for_status()
                return [a for a in r.json() if isinstance(a, dict) and a.get("artist_mbid")]
            except (httpx.TimeoutException, httpx.HTTPStatusError):
                if attempt:
                    raise
                await asyncio.sleep(5)
        return []

    def _mbid(self, artist_key: str) -> str | None:
        row = self.c.execute("SELECT mbid FROM watch_artists WHERE key=?", (artist_key,)).fetchone()
        return row[0] if row else None

    def _owned(self) -> dict[str, int]:
        """Albums in the library per artist (normalised name)."""
        out: dict[str, int] = defaultdict(int)
        for (artist,) in self.c.execute("SELECT artist FROM library WHERE has_audio=1 AND artist IS NOT NULL"):
            k = norm(artist)
            if k and k not in SKIP:
                out[k] += 1
        return out

    async def run(self) -> list[dict]:
        if not self.plex or not self.plex.enabled:
            return []
        stats = await self.plex.album_stats()
        plays: dict[str, int] = defaultdict(int)
        ratings: dict[str, list[float]] = defaultdict(list)
        names: dict[str, str] = {}
        for s in stats.values():
            k = norm(s["artist"])
            if not k or k in SKIP:
                continue
            names.setdefault(k, s["artist"])
            plays[k] += s["plays"]
            if s["rating"]:
                ratings[k].append(s["rating"])
        owned = self._owned()
        seen_ids, seen_names = self.picks.seen()
        jobs = self.jobs_db.jobs(limit=100000)
        seen_ids |= {j["rg_mbid"] for j in jobs if j["rg_mbid"]}
        seen_names |= {key(j["artist"], j["album"]) for j in jobs}

        def fresh(rg_id: str, artist: str, title: str) -> bool:
            nk = key(artist, title)
            if rg_id in seen_ids or nk in seen_names:
                return False
            if self.library and self.library.match(rg_id, artist, title):
                return False
            seen_ids.add(rg_id)
            seen_names.add(nk)
            return True

        try:
            loved = await self.plex.loved_tracks(FAVOURITE_RATING)
        except Exception as e:
            log.warning("couldn't read track ratings from Plex: %s", e)
            loved = {}
        found: list[dict] = []
        found += await self._because_you_play(plays, loved, names, owned, fresh)
        found += await self._favourites(ratings, loved, plays, names, owned, fresh)
        found = found[:MOST]
        now = self.clock()
        self.c.execute("INSERT OR REPLACE INTO settings_kv(k, v) VALUES('suggest_last_run', ?)", (str(now),))
        if found:
            week = time.strftime("%Y-%m-%d", time.gmtime(now))
            self.picks.append(week, found, TITLE)
            await self._notify(week, found)
        log.info("For you: %s suggestions", len(found))
        return found

    async def _because_you_play(self, plays, loved, names, owned, fresh) -> list[dict]:
        """Seeds: the artists you play most and the ones whose tracks you rate 4-5 stars (more personal than the
        most played, which are often the most mainstream). Each seed's similar artists score by ListenBrainz's
        similarity; an artist similar to several of your seeds comes first."""
        top = sorted((k for k in plays if plays[k] > 0), key=lambda k: -plays[k])[:TOP_PLAYED]
        fav = sorted((k for k, v in loved.items() if v["tracks"] >= FAVOURITE_MIN_TRACKS), key=lambda k: -loved[k]["tracks"])
        seeds = list(dict.fromkeys(fav[:TOP_PLAYED] + top))
        scores: dict[str, float] = defaultdict(float)
        because: dict[str, list[str]] = defaultdict(list)
        cand: dict[str, dict] = {}
        best_score: dict[str, float] = defaultdict(float)
        for k in seeds:
            mbid = self._mbid(k)
            if not mbid:
                continue
            try:
                similar = (await self.similar(mbid))[:SIMILAR_PER_SEED]
            except (httpx.HTTPError, ValueError) as e:
                log.warning("ListenBrainz similar artists for %s failed: %s", names.get(k, k), type(e).__name__)
                continue
            best = max((a.get("score") or 0 for a in similar), default=0) or 1
            for a in similar:
                sk = norm(a.get("name"))
                if not sk or sk in owned or sk in SKIP or sk in seeds:
                    continue
                cand.setdefault(sk, a)
                scores[sk] += (a.get("score") or 0) / best
                best_score[sk] = max(best_score[sk], (a.get("score") or 0) / best)
                because[sk].append(k)
        # Take turns: each seed in order (loved-track artists first) offers its most similar artist not yet
        # taken, so one mainstream favourite can't fill the issue. Artists similar to several seeds rank higher
        # within a seed's list, but only a little: that's mostly a sign of a popular artist.
        per_seed: dict[str, list[str]] = defaultdict(list)
        for sk in sorted(scores, key=lambda sk: -(best_score[sk] + 0.1 * (len(because[sk]) - 1))):
            for k in because[sk]:
                per_seed[k].append(sk)
        ranked, taken = [], set()
        while any(per_seed.values()):
            for k in seeds:
                while per_seed.get(k):
                    sk = per_seed[k].pop(0)
                    if sk not in taken:
                        taken.add(sk)
                        ranked.append(sk)
                        break
        out = []
        for sk in ranked:
            if len(out) >= NEW_ARTISTS:
                break
            a = cand[sk]
            album = await self._latest_studio_album(a["artist_mbid"])
            if not album or not fresh(album["id"], album["artist"], album["title"]):
                continue
            seed = because[sk][0]
            seeds_for = [names.get(x) or loved.get(x, {}).get("name") or x for x in because[sk][:3]]
            like = seeds_for[0] if len(seeds_for) == 1 else ", ".join(seeds_for[:-1]) + f" and {seeds_for[-1]}"
            out.append({"artist": album["artist"], "album": album["title"], "mbid": album["id"],
                        "type": album["type"], "release_date": album["date"],
                        "outlet": f"Because you play {seeds_for[0]}" if len(seeds_for) == 1
                                  else f"Like {len(because[sk])} artists you play",
                        "score": f"{plays[seed]:,} plays" if plays.get(seed) else
                                 f"{loved[seed]['tracks']} loved tracks" if seed in loved else None,
                        "blurb": f"ListenBrainz listeners pair {a['name']} with {like}. This is their latest album."})
        return out

    async def _latest_studio_album(self, mbid: str) -> dict | None:
        try:
            page = await self.artists.page(mbid, background=True)
        except Exception as e:
            log.warning("couldn't look up artist %s: %s", mbid, type(e).__name__)
            return None
        for a in page.get("albums", []):  # newest first
            if a.get("studio") and a.get("type") == "Album" and a.get("date"):
                return a
        return None

    async def _favourites(self, ratings, loved, plays, names, owned, fresh) -> list[dict]:
        out = []
        why: dict[str, str] = {}
        for k, r in ratings.items():  # albums rated 4-5 stars on average
            if sum(r) / len(r) >= FAVOURITE_RATING:
                why[k] = f"You rate {names[k]} {stars(sum(r) / len(r))} in Plex"
        for k, v in loved.items():    # or several tracks rated 4-5 stars
            if v["tracks"] >= FAVOURITE_MIN_TRACKS and k not in why:
                names.setdefault(k, v["name"])
                why[k] = f"You've given {v['tracks']} of {v['name']}'s tracks 4 or 5 stars in Plex"
        favs = [k for k in why if owned.get(k, 0) <= FAVOURITE_MAX_OWNED]
        favs.sort(key=lambda k: (-(loved.get(k) or {}).get("tracks", 0), -plays.get(k, 0)))
        for k in favs[:8]:
            mbid = self._mbid(k)
            if not mbid:
                continue
            try:
                page = await self.artists.page(mbid, background=True)
            except Exception as e:
                log.warning("couldn't look up artist %s: %s", names[k], type(e).__name__)
                continue
            studio = [a for a in page.get("albums", []) if a.get("studio") and a.get("type") == "Album"]
            n = 0
            for a in studio:
                if not fresh(a["id"], a["artist"], a["title"]):
                    continue
                out.append({"artist": a["artist"], "album": a["title"], "mbid": a["id"], "type": a["type"],
                            "release_date": a["date"], "outlet": "Rated highly, few albums",
                            "score": f"{loved[k]['tracks']} loved tracks" if k in loved else
                                     stars(sum(ratings[k]) / len(ratings[k])),
                            "blurb": f"{why[k]}, and have {owned.get(k, 0)} of their {len(studio)} studio albums."})
                n += 1
                if n >= FAVOURITE_GAPS_EACH:
                    break
            if self.pause_s:
                await asyncio.sleep(self.pause_s)
        return out

    async def _notify(self, week: str, found: list[dict]) -> None:
        if not self.notifier:
            return
        link = f"crate://picks?week={week}&title={urllib.parse.quote(TITLE)}"
        n = len(found)
        names = ", ".join(f"{p['artist']} – {p['album']}" for p in found[:3]) + (f" and {n - 3} more" if n > 3 else "")
        try:
            await self.notifier.send(f"For you: {n} {'album' if n == 1 else 'albums'} to try", names,
                                     tags=["sparkles"], click=link, kind="new_picks", extra={"url": link})
        except Exception:
            log.exception("couldn't send the For you notification")
