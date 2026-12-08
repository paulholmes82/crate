"""Notifications: Web Push to registered phones, the ntfy topic when there are none."""

import asyncio
import json

import httpx
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from fastapi.testclient import TestClient

from crate_server import db as D
from crate_server.api import create_app
from crate_server.config import Settings
from crate_server.notify import Devices, Notifier, _hmac, b64d, b64e, encrypt
from crate_server.worker import Worker

# RFC 8291 appendix A
RFC = dict(
    plaintext=b"When I grow up, I want to be a watermelon",
    as_private="yfWPiYE-n46HLnH0KqZOF1fJJU3MYrct3AELtAQ-oRw",
    ua_private="q1dXpw3UpT5VOmu_cf_v6ih07Aems3njxI-JWgLcM94",
    ua_public="BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcxaOzi6-AYWXvTBHm4bjyPjs7Vd8pZGH6SRpkNtoIAiw4",
    auth="BTBZMqHH6r4Tts7J_aSIgg",
    salt="DGv6ra1nlYgDCS1FRnbzlw",
    result="DGv6ra1nlYgDCS1FRnbzlwAAEABBBP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27mlmlMoZIIgDll6e3vCYLocInmYWAmS6TlzAC8wEqKK6PBru3jl7A_yl95bQpu6cVPTpK4Mqgkf1CXztLVBSt2Ks3oZwbuwXPXLWyouBWLVWGNWQexSgSxsj_Qulcy4a-fN",
)


def key(private_b64: str) -> ec.EllipticCurvePrivateKey:
    return ec.derive_private_key(int.from_bytes(b64d(private_b64), "big"), ec.SECP256R1())


def test_encryption_matches_the_rfc_8291_example():
    out = encrypt(RFC["plaintext"], RFC["ua_public"], RFC["auth"],
                  as_private=key(RFC["as_private"]), salt=b64d(RFC["salt"]))
    assert b64e(out) == RFC["result"]


def decrypt(body: bytes, ua: ec.EllipticCurvePrivateKey, auth: bytes) -> bytes:
    """What the phone does (the receiving side of RFC 8291)."""
    salt, idlen = body[:16], body[20]
    as_public, ciphertext = body[21:21 + idlen], body[21 + idlen:]
    ua_public = ua.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    secret = ua.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), as_public))
    ikm = _hmac(_hmac(auth, secret), b"WebPush: info\x00" + ua_public + as_public + b"\x01")
    prk = _hmac(salt, ikm)
    plain = AESGCM(_hmac(prk, b"Content-Encoding: aes128gcm\x00\x01")[:16]).decrypt(
        _hmac(prk, b"Content-Encoding: nonce\x00\x01")[:12], ciphertext, None)
    assert plain.endswith(b"\x02")
    return plain[:-1]


class Phone:
    """A registered phone: its keys, and the requests that reached its endpoint."""

    def __init__(self):
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.auth = b"0123456789abcdef"
        self.p256dh = b64e(self.key.public_key().public_bytes(serialization.Encoding.X962,
                                                              serialization.PublicFormat.UncompressedPoint))
        self.got: list[dict] = []
        self.status = 200

    def events(self):
        return [json.loads(decrypt(r["body"], self.key, self.auth)) for r in self.got]


def setup(*phones, ntfy=True):
    ntfy_got = []

    def handler(req: httpx.Request):
        url = str(req.url)
        if req.url.host == "ntfy.example":
            ntfy_got.append(json.loads(req.content))
            return httpx.Response(200)
        for i, p in enumerate(phones):
            if url == f"https://push.example/up{i}":
                p.got.append({"body": req.content, "headers": dict(req.headers)})
                return httpx.Response(p.status)
        return httpx.Response(404)

    db = D.DB(":memory:")
    devices = Devices(db)
    for i, p in enumerate(phones):
        devices.add(f"https://push.example/up{i}", p.p256dh, b64e(p.auth))
    n = Notifier("https://ntfy.example/" if ntfy else "", "crate", http=httpx.AsyncClient(
        transport=httpx.MockTransport(handler)), devices=devices)
    return n, db, ntfy_got


def job(db):
    jid = db.create_job("Hammock", "Universalis", "rg-1")
    db.update_job(jid, release_date="2026-12-11")
    return db.job(jid)


def test_with_a_phone_registered_events_go_to_it_encrypted_and_not_to_ntfy():
    phone = Phone()
    n, db, ntfy = setup(phone)
    j = job(db)
    where = asyncio.run(n.send("Got it: Hammock – Universalis", "12 tracks", kind="imported", job=j))
    assert where == "push" and ntfy == []
    (e,) = phone.events()
    assert e | {} == {"v": 1, "kind": "imported", "title": "Got it: Hammock – Universalis", "body": "12 tracks",
                      "id": j["id"], "artist": "Hammock", "album": "Universalis", "date": "2026-12-11"}
    h = phone.got[0]["headers"]
    assert h["content-encoding"] == "aes128gcm" and h["urgency"] == "normal" and int(h["ttl"]) > 0
    asyncio.run(n.send("Needs a hand", "pick", kind="needs_attention", job=j, extra={"candidate": 5}))
    assert phone.events()[1]["candidate"] == 5 and phone.got[1]["headers"]["urgency"] == "high"


def test_with_no_phone_it_goes_to_ntfy_but_chatty_kinds_stay_quiet():
    n, db, ntfy = setup()
    j = job(db)
    assert asyncio.run(n.send("Got it", "12 tracks", click="crate://request/1", kind="imported", job=j)) == "ntfy"
    assert ntfy[0]["title"] == "Got it" and ntfy[0]["click"] == "crate://request/1"
    assert asyncio.run(n.send("Downloading", "from x", kind="downloading", job=j)) == "nowhere"
    assert len(ntfy) == 1


def test_a_gone_endpoint_is_removed_and_ntfy_takes_over():
    phone = Phone()
    phone.status = 410
    n, db, ntfy = setup(phone)
    assert asyncio.run(n.send("Got it", "x", kind="imported", job=job(db))) == "ntfy"
    assert n.devices.all() == [] and len(ntfy) == 1


def test_one_failing_phone_doesnt_stop_the_others_and_repeated_failures_drop_it():
    good, bad = Phone(), Phone()
    bad.status = 500
    n, db, ntfy = setup(good, bad)
    j = job(db)
    assert asyncio.run(n.send("Got it", "x", kind="imported", job=j)) == "push"
    assert len(good.events()) == 1 and ntfy == []
    for _ in range(Notifier.MAX_FAILURES):
        asyncio.run(n.send("Got it", "x", kind="imported", job=j))
    assert [d["endpoint"] for d in n.devices.all()] == ["https://push.example/up0"]


def test_device_api():
    phone = Phone()
    n, db, _ = setup(phone, ntfy=False)
    n.devices.remove("https://push.example/up0")
    s = Settings(db_path=":memory:", api_token="t")
    w = Worker(s, db, None, None, n, None)
    h = {"Authorization": "Bearer t"}
    with TestClient(create_app(s, worker=w, start_worker=False)) as client:
        assert client.post("/devices", json={"endpoint": "https://x"}).status_code == 401
        assert client.post("/notifications/test", headers=h).json() == {"devices": 0, "delivered": 0}
        dev = {"endpoint": "https://push.example/up0", "p256dh": phone.p256dh, "auth": b64e(phone.auth), "name": "Pixel"}
        assert client.post("/devices", json=dev, headers=h).json()["devices"] == 1
        assert client.post("/devices", json=dev, headers=h).json()["devices"] == 1   # re-registering is harmless
        assert client.post("/devices", json={**dev, "auth": None}, headers=h).status_code == 422
        assert client.post("/devices", json={"endpoint": "ftp://x"}, headers=h).status_code == 422
        assert client.post("/notifications/test", headers=h).json() == {"devices": 1, "delivered": 1}
        assert phone.events()[0]["kind"] == "test"
        r = client.request("DELETE", "/devices", params={"endpoint": dev["endpoint"]}, headers=h).json()
        assert r == {"removed": True, "devices": 0}
