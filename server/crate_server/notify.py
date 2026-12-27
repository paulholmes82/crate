"""Notifications.

Phones running the Crate app register a UnifiedPush endpoint (POST /devices). Each status change is then sent to
them as a small JSON event, encrypted as Web Push (RFC 8291), and the app shows its own notification. When no phone
is registered, or none of them took the event, it goes to the ntfy topic as plain text instead, so nothing arrives
twice and nothing is lost.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import time

import httpx
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives import serialization

log = logging.getLogger(__name__)

# What the app does with each kind is in the app (one notification channel per kind).
KINDS = {"imported", "needs_attention", "not_released", "retrying", "failed", "downloading", "test",
         "nowplaying", "plex_check", "unplayed", "new_picks", "weekly"}
PUSH_ONLY = {"downloading", "test", "nowplaying"}  # too chatty for the ntfy topic
# "nowplaying" is silent: it tells the home-screen widget to redraw. Only phones whose app said it understands it
# (features=["nowplaying"] when registering) get it; an older app would show it as a blank notification.

SCHEMA = """
CREATE TABLE IF NOT EXISTS devices(
  id INTEGER PRIMARY KEY AUTOINCREMENT, endpoint TEXT NOT NULL UNIQUE,
  p256dh TEXT, auth TEXT, name TEXT,
  created_at REAL NOT NULL, last_ok_at REAL, failures INTEGER NOT NULL DEFAULT 0);
"""
FEATURES_COLUMN = "features"  # comma-separated, e.g. "nowplaying"


def count(n: int, thing: str) -> str:
    return f"{n} {thing}" if n == 1 else f"{n} {thing}s"


def a_few(albums: list[dict], show: int) -> str:
    """"Artist – Album, Artist – Album and 3 more"."""
    more = len(albums) - show
    return ", ".join(f"{a['artist']} – {a['album']}" for a in albums[:show]) + (f" and {more} more" if more > 0 else "")


def b64d(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def b64e(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def _hmac(key: bytes, data: bytes) -> bytes:
    return hmac.new(key, data, hashlib.sha256).digest()


def encrypt(plaintext: bytes, p256dh: str, auth: str, *, as_private: ec.EllipticCurvePrivateKey | None = None,
            salt: bytes | None = None) -> bytes:
    """Web Push message encryption (RFC 8291, aes128gcm, one record). as_private and salt are for tests."""
    ua_public = b64d(p256dh)
    auth_secret = b64d(auth)
    as_private = as_private or ec.generate_private_key(ec.SECP256R1())
    salt = salt or os.urandom(16)
    as_public = as_private.public_key().public_bytes(serialization.Encoding.X962,
                                                     serialization.PublicFormat.UncompressedPoint)
    ua_key = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), ua_public)
    ecdh_secret = as_private.exchange(ec.ECDH(), ua_key)
    # HKDF with one block of output each time: HMAC(PRK, info || 0x01)
    prk_key = _hmac(auth_secret, ecdh_secret)
    ikm = _hmac(prk_key, b"WebPush: info\x00" + ua_public + as_public + b"\x01")
    prk = _hmac(salt, ikm)
    cek = _hmac(prk, b"Content-Encoding: aes128gcm\x00\x01")[:16]
    nonce = _hmac(prk, b"Content-Encoding: nonce\x00\x01")[:12]
    body = AESGCM(cek).encrypt(nonce, plaintext + b"\x02", None)  # 0x02: the last (only) record
    rs = 4096
    return salt + rs.to_bytes(4, "big") + bytes([len(as_public)]) + as_public + body


class Devices:
    def __init__(self, db, clock=time.time):
        self.c = db.c
        self.c.executescript(SCHEMA)
        if FEATURES_COLUMN not in {r[1] for r in self.c.execute("PRAGMA table_info(devices)")}:
            self.c.execute(f"ALTER TABLE devices ADD COLUMN {FEATURES_COLUMN} TEXT")
        self.clock = clock

    def add(self, endpoint: str, p256dh: str | None, auth: str | None, name: str | None = None,
            features: list[str] | None = None) -> dict:
        feats = ",".join(sorted({f.strip() for f in features or [] if f.strip()}))
        self.c.execute(
            "INSERT INTO devices(endpoint, p256dh, auth, name, created_at, features) VALUES(?,?,?,?,?,?) "
            "ON CONFLICT(endpoint) DO UPDATE SET p256dh=excluded.p256dh, auth=excluded.auth, name=excluded.name, "
            "features=excluded.features, failures=0", (endpoint, p256dh, auth, name, self.clock(), feats))
        return dict(self.c.execute("SELECT * FROM devices WHERE endpoint=?", (endpoint,)).fetchone())

    def remove(self, endpoint: str) -> bool:
        return self.c.execute("DELETE FROM devices WHERE endpoint=?", (endpoint,)).rowcount > 0

    def all(self, feature: str | None = None) -> list[dict]:
        rows = [dict(r) for r in self.c.execute("SELECT * FROM devices ORDER BY id")]
        if feature:
            rows = [r for r in rows if feature in (r.get("features") or "").split(",")]
        return rows

    def ok(self, did: int) -> None:
        self.c.execute("UPDATE devices SET last_ok_at=?, failures=0 WHERE id=?", (self.clock(), did))

    def failed(self, did: int) -> int:
        self.c.execute("UPDATE devices SET failures=failures+1 WHERE id=?", (did,))
        return self.c.execute("SELECT failures FROM devices WHERE id=?", (did,)).fetchone()[0]


class Notifier:
    """Sends each event to the registered phones, or to the ntfy topic when none takes it."""

    # A phone whose pushes keep failing (say, the app was uninstalled without telling us) is dropped.
    MAX_FAILURES = 20

    def __init__(self, url: str, topic: str, token: str = "", http: httpx.AsyncClient | None = None,
                 devices: Devices | None = None):
        self.url, self.topic, self.token = url.rstrip("/"), topic, token
        self.http = http or httpx.AsyncClient(timeout=15)
        self.devices = devices

    async def send(self, title: str, message: str, tags: list[str] | None = None,
                   click: str | None = None, priority: int = 3, *, kind: str | None = None,
                   job: dict | None = None, extra: dict | None = None, ttl: int | None = None,
                   feature: str | None = None) -> str:
        """Returns where it went: "push", "ntfy" or "nowhere"."""
        if kind and self.devices and self.devices.all(feature):
            event = {"v": 1, "kind": kind, "title": title, "body": message[:400], **(extra or {})}
            if job:
                event |= {"id": job["id"], "artist": job["artist"], "album": job["album"],
                          "date": job["release_date"] if "release_date" in job.keys() else None}
            if await self.push(event, urgent=kind in ("needs_attention", "failed"), ttl=ttl, feature=feature):
                return "push"
        if kind in PUSH_ONLY or not self.url:
            return "nowhere"
        body = {"topic": self.topic, "title": title, "message": message,
                "tags": tags or [], "priority": priority}
        if click:
            body["click"] = click
        headers = {"Authorization": f"Bearer {self.token}"} if self.token else {}
        try:
            await self.http.post(self.url, json=body, headers=headers)
            return "ntfy"
        except httpx.HTTPError as e:
            log.warning("ntfy failed: %s", e)
            return "nowhere"

    async def push(self, event: dict, urgent: bool = False, ttl: int | None = None, feature: str | None = None) -> int:
        """Sends the event to every registered phone (with `feature`, only those that have it). Returns how many
        took it. ttl: how long the distributor keeps it for a phone that's offline (a week by default)."""
        data = json.dumps(event, separators=(",", ":"), ensure_ascii=False).encode()
        delivered = 0
        for d in self.devices.all(feature):
            headers = {"TTL": str(ttl or 7 * 86400), "Urgency": "high" if urgent else "normal"}
            if d["p256dh"] and d["auth"]:
                body = encrypt(data, d["p256dh"], d["auth"])
                headers |= {"Content-Encoding": "aes128gcm", "Content-Type": "application/octet-stream"}
            else:  # a distributor that gave no keys: plain JSON
                body = data
                headers["Content-Type"] = "application/json"
            try:
                r = await self.http.post(d["endpoint"], content=body, headers=headers)
            except httpx.HTTPError as e:
                log.warning("push to device %s failed: %s", d["id"], e)
                self._failed(d)
                continue
            if r.status_code in (404, 410):  # the app unregistered: this endpoint is gone for good
                log.info("device %s is gone (%s); removing it", d["id"], r.status_code)
                self.devices.remove(d["endpoint"])
            elif r.is_success:
                self.devices.ok(d["id"])
                delivered += 1
            else:
                log.warning("push to device %s: HTTP %s", d["id"], r.status_code)
                self._failed(d)
        return delivered

    def _failed(self, d: dict) -> None:
        if self.devices.failed(d["id"]) >= self.MAX_FAILURES:
            log.info("device %s failed %s times in a row; removing it", d["id"], self.MAX_FAILURES)
            self.devices.remove(d["endpoint"])
