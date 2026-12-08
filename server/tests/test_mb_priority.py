"""The app's MusicBrainz requests go ahead of the weekly artist check, and a busy MusicBrainz doesn't block them."""

import asyncio

import httpx

from crate_server.musicbrainz import MusicBrainz


def mb_with(handler):
    mb = MusicBrainz("https://mb.test/ws/2", "test", client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    mb.BACKGROUND_GAP_S = 0.3
    mb.BACKGROUND_INTERVAL_S = 1.1
    return mb


def test_app_requests_go_before_background_ones():
    order = []

    async def handler(req):
        order.append("bg" if "arid" in req.url.params.get("query", "") else "app")
        await asyncio.sleep(0.2)
        return httpx.Response(200, json={"release-groups": [], "artists": []})

    async def main():
        mb = mb_with(handler)
        bg = [asyncio.create_task(mb.new_release_groups(f"ar{i}", "2026-01-01", "2026-12-31")) for i in range(3)]
        await asyncio.sleep(0.1)  # the first background request is under way, two more are queued
        app = asyncio.create_task(mb.find_release_group("Hammock", "Mysterium"))
        await asyncio.gather(app, *bg)
        return order

    order = asyncio.run(main())
    # queued after three background requests (one already under way), it goes next
    assert order == ["bg", "app", "bg", "bg"]


def test_a_busy_musicbrainz_doesnt_hold_the_queue_for_background_retries():
    calls = []

    async def handler(req):
        bg = "arid" in req.url.params.get("query", "")
        calls.append("bg" if bg else "app")
        if bg:
            return httpx.Response(503)
        return httpx.Response(200, json={"release-groups": []})

    async def main():
        mb = mb_with(handler)
        bg = asyncio.create_task(mb.new_release_groups("ar1", "2026-01-01", "2026-12-31"))
        await asyncio.sleep(0.5)  # the background request has hit 503 and is backing off
        t = asyncio.get_running_loop().time()
        await mb.find_release_group("Hammock", "Mysterium")
        took = asyncio.get_running_loop().time() - t
        bg.cancel()
        return took

    took = asyncio.run(main())
    assert took < 2.0  # not stuck behind the background retry's back-off
    assert calls[:2] == ["bg", "app"]


def test_background_work_doesnt_slip_in_while_the_app_retries():
    calls = []
    busy = [2]

    async def handler(req):
        bg = "arid" in req.url.params.get("query", "")
        calls.append("bg" if bg else "app")
        if not bg and busy[0]:
            busy[0] -= 1
            return httpx.Response(503)
        return httpx.Response(200, json={"release-groups": []})

    async def main():
        mb = mb_with(handler)
        mb.BACKGROUND_GAP_S = 0.1
        app = asyncio.create_task(mb.find_release_group("Hammock", "Mysterium"))
        await asyncio.sleep(0.05)
        bg = asyncio.create_task(mb.new_release_groups("ar1", "2026-01-01", "2026-12-31"))
        await asyncio.gather(app, bg)

    asyncio.run(main())
    assert calls == ["app", "app", "app", "bg"]  # two busy replies and a retry, then the background request
