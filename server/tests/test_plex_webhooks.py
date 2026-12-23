"""0.8.5: Plex's webhook (instant widget updates, imports checked sooner) and checking each import in Plex."""

import asyncio
import json

import httpx
from fastapi.testclient import TestClient

from crate_server import db as D
from crate_server.api import create_app
from crate_server.config import Settings
from crate_server.notify import Devices, Notifier
from crate_server.plex import Plex
from crate_server.plexcheck import PlexChecks, problems
from crate_server.worker import Worker

from .test_plex import FakePlex, plex


def multipart(event: dict, thumb: bool = True) -> tuple[bytes, str]:
    """What Plex actually sends: the event as JSON in a "payload" field, and sometimes a JPEG "thumb"."""
    b = "----PlexBoundary7d"
    parts = [f'--{b}\r\nContent-Disposition: form-data; name="payload"\r\nContent-Type: application/json\r\n\r\n'
             .encode() + json.dumps(event).encode() + b"\r\n"]
    if thumb:
        parts.append(f'--{b}\r\nContent-Disposition: form-data; name="thumb"; filename="image.jpg"\r\n'
                     f'Content-Type: image/jpeg\r\n\r\n'.encode() + b"\xff\xd8\xff\xe0JPEGDATA\r\n")
    return b"".join(parts) + f"--{b}--\r\n".encode(), f"multipart/form-data; boundary={b}"


PLAY = {"event": "media.play", "Player": {"title": "M21"},
        "Metadata": {"type": "track", "title": "Surely", "grandparentTitle": "Calum Builder"}}


def test_reads_the_event_out_of_plexs_multipart_post():
    body, ctype = multipart(PLAY)
    assert Plex.webhook_payload(body, ctype)["Metadata"]["title"] == "Surely"
    assert Plex.webhook_payload(*multipart(PLAY, thumb=False))["event"] == "media.play"
    assert Plex.webhook_payload(b"not a form", "text/plain") is None
    assert Plex.webhook_payload(b"--x\r\n\r\n--x--", "multipart/form-data; boundary=x") is None


class Pushes:
    """Stands in for the phones' push endpoints."""

    def __init__(self):
        self.sent = []

    def handler(self, req: httpx.Request) -> httpx.Response:
        self.sent.append((str(req.url), req.headers.get("TTL")))
        return httpx.Response(201)


def setup(tmp_path, token="t"):
    s = Settings(db_path=":memory:", api_token=token, import_dir=str(tmp_path), ntfy_url="")
    db = D.DB(":memory:")
    pushes = Pushes()
    devices = Devices(db)
    notifier = Notifier("", "crate", http=httpx.AsyncClient(transport=httpx.MockTransport(pushes.handler)),
                        devices=devices)
    w = Worker(s, db, None, None, notifier, None)
    w.plex = plex(FakePlex())
    return s, w, devices, pushes


def test_playback_wakes_only_the_phones_that_understand_it(tmp_path):
    s, w, devices, pushes = setup(tmp_path)
    devices.add("https://push.example/new-app", None, None, "Pixel", ["nowplaying"])
    devices.add("https://push.example/old-app", None, None, "Old phone")  # 0.8.4 and earlier: no features
    with TestClient(create_app(s, worker=w, start_worker=False)) as c:
        assert c.post("/plex/webhook", content=multipart(PLAY)[0]).status_code == 401  # no key
        assert c.post("/plex/webhook?key=wrong", content=multipart(PLAY)[0]).status_code == 401
        url = c.get("/plex/webhook/url", headers={"Authorization": "Bearer t"})
        assert url.status_code == 404  # the key is never handed out over the API, only to Plex itself
        key = __import__("hmac").new(b"t", b"plex-webhook", "sha256").hexdigest()[:32]
        body, ctype = multipart(PLAY)
        r = c.post(f"/plex/webhook?key={key}", content=body, headers={"content-type": ctype})
        assert r.json() == {"ok": True, "did": "nowplaying"}
        assert pushes.sent == [("https://push.example/new-app", "120")]  # short-lived: stale ones are useless

        body, ctype = multipart({**PLAY, "Metadata": {"type": "episode", "title": "Some TV"}})
        assert c.post(f"/plex/webhook?key={key}", content=body, headers={"content-type": ctype}).json()["did"] is None
        assert len(pushes.sent) == 1  # TV doesn't wake the music widget
        assert c.get("/nowplaying", headers={"Authorization": "Bearer t"}).json()["live"] is True


def test_a_new_device_registration_records_what_the_app_understands(tmp_path):
    s, w, devices, _ = setup(tmp_path)
    with TestClient(create_app(s, worker=w, start_worker=False)) as c:
        c.post("/devices", headers={"Authorization": "Bearer t"},
               json={"endpoint": "https://push.example/a", "features": ["nowplaying"]})
        c.post("/devices", headers={"Authorization": "Bearer t"}, json={"endpoint": "https://push.example/b"})
    assert [d["endpoint"] for d in devices.all("nowplaying")] == ["https://push.example/a"]
    assert len(devices.all()) == 2


ALBUM = {"ratingKey": 50, "title": "Universalis", "parentTitle": "Hammock", "leafCount": 10, "thumb": "/t/50",
         "addedAt": 100}


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


class Said:
    def __init__(self):
        self.sent = []

    async def send(self, title, message, **kw):
        self.sent.append((title, message, kw))
        return "push"


def checks(albums, clock=None):
    db = D.DB(":memory:")
    said = Said()
    pc = PlexChecks(db, plex(FakePlex(albums)), said, clock=clock or Clock(), link=lambda j: f"crate://requests/{j}")
    return db, pc, said


def test_what_counts_as_plex_getting_an_album_wrong():
    good = {"artist": "Hammock", "tracks": 10, "cover": True}
    assert problems(good, "Hammock", 10) == []
    assert problems({**good, "artist": "HAMMOCK"}, "Hammock", 10) == []  # just capitals
    assert problems({**good, "artist": "Hammock & Friends"}, "Hammock", 10) == ["Plex filed it under “Hammock & Friends”"]
    assert problems({**good, "tracks": 7}, "Hammock", 10) == ["Plex shows 7 of its 10 tracks"]
    assert problems({**good, "cover": False}, "Hammock", 10) == ["Plex has no cover for it"]
    assert problems(None, "Hammock", 10) == ["Plex hasn't added it"]


def test_a_good_import_is_only_noted():
    clock = Clock()
    db, pc, said = checks([ALBUM], clock)
    jid = db.create_job("Hammock", "Universalis")
    pc.schedule(jid, "Hammock", "Universalis", 10)
    asyncio.run(pc.run_due())
    assert pc.pending() and not said.sent  # not due for 3 minutes
    clock.t += 181
    asyncio.run(pc.run_due())
    assert pc.pending() == [] and said.sent == []
    assert "Plex has it: 10 tracks under Hammock" in db.events(jid)[-1]["message"]


def test_a_problem_is_tried_again_before_its_reported():
    clock = Clock()
    db, pc, said = checks([{**ALBUM, "parentTitle": "Hammock & Friends", "leafCount": 8}], clock)
    jid = db.create_job("Hammock", "Universalis")
    pc.schedule(jid, "Hammock", "Universalis", 10)
    for _ in range(2):  # Plex adds tracks over a minute or two, so two tries say nothing
        clock.t += 700
        asyncio.run(pc.run_due())
        assert not said.sent
    clock.t += 700
    asyncio.run(pc.run_due())
    (title, body, kw), = said.sent
    assert title == "Check in Plex: Hammock – Universalis"
    assert body.startswith("Plex filed it under “Hammock & Friends”; Plex shows 8 of its 10 tracks.")
    assert kw["kind"] == "plex_check" and "server/MACHINE/details" in kw["click"]
    assert pc.pending() == []


def test_an_album_plex_never_added_links_to_the_request():
    clock = Clock()
    db, pc, said = checks([], clock)
    jid = db.create_job("Hammock", "Universalis")
    pc.schedule(jid, "Hammock", "Universalis", 10)
    for _ in range(3):
        clock.t += 700
        asyncio.run(pc.run_due())
    (title, body, kw), = said.sent
    assert body.startswith("Plex hasn't added it 25 minutes after it was filed")
    assert kw["click"] == f"crate://requests/{jid}"


def test_plex_saying_its_added_the_album_brings_the_check_forward(tmp_path):
    s, w, devices, _ = setup(tmp_path)
    with TestClient(create_app(s, worker=w, start_worker=False)) as c:
        jid = w.db.create_job("Hammock", "Universalis")
        w.plex_checks.schedule(jid, "Hammock", "Universalis", 10)
        key = __import__("hmac").new(b"t", b"plex-webhook", "sha256").hexdigest()[:32]
        body, ctype = multipart({"event": "library.new",
                                 "Metadata": {"type": "album", "title": "Universalis", "parentTitle": "Hammock"}})
        r = c.post(f"/plex/webhook?key={key}", content=body, headers={"content-type": ctype})
        assert r.json() == {"ok": True, "did": "checks", "checks": 1}
        assert w.plex_checks.pending()[0]["due_at"] <= w.clock() + 20


class PlexTV:
    """plex.tv's webhook list for the account."""

    def __init__(self, urls, keeps_others=True):
        self.urls, self.keeps_others, self.posts = list(urls), keeps_others, []

    def handler(self, req: httpx.Request) -> httpx.Response:
        assert req.url.host == "plex.tv" and req.headers["X-Plex-Token"] == "TOK"
        if req.method == "GET":
            return httpx.Response(200, json=[{"url": u} for u in self.urls])
        sent = [v for k, v in httpx.QueryParams(req.content.decode()).multi_items() if k == "urls[]"]
        self.posts.append(sent)
        self.urls = sent if self.keeps_others or len(self.posts) > 1 else sent[-1:]
        return httpx.Response(201)


def tv_plex(tv):
    return Plex("http://plex:32400", "TOK", client=httpx.AsyncClient(transport=httpx.MockTransport(tv.handler)))


def test_setting_up_the_webhook_keeps_the_ones_already_there():
    tv = PlexTV(["http://192.168.68.151:8000/plex"])
    p = tv_plex(tv)
    assert asyncio.run(p.add_webhook("http://localhost:8689/plex/webhook?key=k")) == "added"
    assert tv.urls == ["http://192.168.68.151:8000/plex", "http://localhost:8689/plex/webhook?key=k"]
    assert asyncio.run(p.add_webhook("http://localhost:8689/plex/webhook?key=k")) == "already"
    assert len(tv.posts) == 1


def test_if_plex_drops_the_others_crate_puts_them_back():
    tv = PlexTV(["http://192.168.68.151:8000/plex"], keeps_others=False)
    try:
        asyncio.run(tv_plex(tv).add_webhook("http://localhost:8689/plex/webhook?key=k"))
        raise AssertionError("should have refused")
    except RuntimeError as e:
        assert "put the old list back" in str(e)
    assert tv.urls == ["http://192.168.68.151:8000/plex"]


def test_the_worker_schedules_a_plex_check_for_each_album_it_files(tmp_path):
    from .test_worker import make, run

    class Spy:
        enabled = True

        async def scan(self, folder):
            return True

    class Book:
        def __init__(self):
            self.booked = []

        def schedule(self, *a):
            self.booked.append(a)

        async def run_due(self):
            pass

    w, db, slskd, clock = make(tmp_path, {"a": "ok"})
    w.plex, w.plex_checks = Spy(), Book()
    jid = db.create_job("Artist", "Album")
    run(w, slskd, clock, minutes=5)
    assert db.job(jid)["status"] == D.IMPORTED
    (job_id, artist, album, tracks), = w.plex_checks.booked
    assert (job_id, artist, album) == (jid, "Artist", "Album") and tracks > 0
