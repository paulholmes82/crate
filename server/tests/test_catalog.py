"""Deezer, Apple Music and Discogs: tracklists for albums MusicBrainz doesn't have (recorded responses)."""

import asyncio
import json
from pathlib import Path

import httpx

from crate_server.catalog import Catalogs, Deezer, Discogs, ITunes

FX = json.loads((Path(__file__).parent / "fixtures" / "catalog.json").read_text())


def client(routes):
    def handler(req: httpx.Request):
        for (path, needle), body in routes.items():
            if req.url.path == path and needle in str(req.url):
                return httpx.Response(200, json=body)
        return httpx.Response(404, json={"error": {"message": "nope"}})
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def test_deezer_finds_the_right_album_and_reads_its_tracklist():
    dz = Deezer(client({("/search/album", ""): FX["dz_search"], ("/album/1079750312", ""): FX["dz_album"],
                        ("/album/1079750312/tracks", ""): FX["dz_tracks"]}))
    hit = asyncio.run(dz.find("They Are Gutting a Body of Water", "Kool Faith/Loosies II"))
    assert hit["id"] == "deezer:1079750312" and hit["type"] == "Album"
    meta, rel = asyncio.run(dz.album(hit["id"]))
    assert meta["label"] == "ATO Records" and meta["date"] == "2026-10-16"
    assert meta["link"] == "https://www.deezer.com/album/1079750312"
    assert rel.source == "deezer" and len(rel.tracks) == 6
    t = rel.tracks[1]
    assert (t.pos, t.disc, t.number, t.title, t.length_ms) == (2, 1, 2, "paint the bride", 181_000)


def test_deezer_says_no_when_nothing_is_close():
    dz = Deezer(client({("/search/album", ""): FX["dz_search"]}))
    assert asyncio.run(dz.find("Theoxenia", "Two")) is None


def test_itunes_picks_the_exact_title_not_its_sibling():
    it = ITunes(client({("/search", ""): FX["it_search"], ("/lookup", ""): FX["it_lookup"]}))
    it.min_interval = 0
    hit = asyncio.run(it.find("Hammock", "A Moonrise Was the Second Coming"))
    assert hit["id"] == "itunes:6808768280" and hit["date"] == "2026-12-11"
    assert hit["cover_url"].endswith("600x600bb.jpg")
    meta, rel = asyncio.run(it.album(hit["id"]))
    assert meta["label"] == "Hammock Music" and meta["link"].startswith("https://music.apple.com/")
    assert [t.title for t in rel.tracks] == ["Bedevilments", "See Through Them", "Decreate", "It's Light I'm After"]
    assert rel.tracks[0].length_ms == 249280


def test_discogs_reads_vinyl_sides_and_multi_disc_positions():
    release = {"id": 99, "title": "Two", "artists": [{"name": "Theoxenia (2)"}], "released": "2026-11-00",
               "country": "US", "labels": [{"name": "Mississippi Records"}], "formats": [{"name": "Vinyl"}],
               "images": [{"type": "primary", "uri": "https://i.discogs.com/x.jpg"}],
               "uri": "https://www.discogs.com/release/99",
               "tracklist": [{"position": "A1", "type_": "track", "title": "Kalamatianos", "duration": "7:05"},
                             {"position": "", "type_": "heading", "title": "Side B"},
                             {"position": "B1", "type_": "track", "title": "The Dolphins", "duration": "1:02:03"},
                             {"position": "B2", "type_": "track", "title": "Drone", "duration": ""}]}
    search = {"results": [{"id": 99, "title": "Theoxenia (2) - Two", "year": "2026"}]}
    dc = Discogs("tok", client({("/database/search", "token=tok"): search, ("/releases/99", "token=tok"): release}))
    hit = asyncio.run(dc.find("Theoxenia", "Two"))
    assert hit["id"] == "discogs:99"
    meta, rel = asyncio.run(dc.album("discogs:99"))
    assert rel.artist == "Theoxenia" and rel.date == "2026-11" and meta["label"] == "Mississippi Records"
    assert [(t.pos, t.number, t.title, t.length_ms) for t in rel.tracks] == [
        (1, 1, "Kalamatianos", 425_000), (2, 2, "The Dolphins", 3_723_000), (3, 3, "Drone", None)]


def test_a_source_that_is_down_is_skipped():
    class Down:
        name = "deezer"

        async def find(self, a, b):
            raise httpx.ConnectError("down")

    it = ITunes(client({("/search", ""): FX["it_search"], ("/lookup", ""): FX["it_lookup"]}))
    it.min_interval = 0
    cats = Catalogs([Down(), it])
    meta, rel = asyncio.run(cats.find_release("Hammock", "A Moonrise Was the Second Coming"))
    assert meta["source"] == "itunes" and len(rel.tracks) == 4
