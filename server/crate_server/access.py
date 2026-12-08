"""Second lock behind Cloudflare Access (ported from Reads' src/access.js).

Requests that arrive through the tunnel (Host = public_host, or any Cloudflare header) must carry a
valid Cf-Access-Jwt-Assertion for Crate's Access app. If the Access app were ever removed, the API
stays closed rather than going public. Requests on the home network are not affected.

The Android app authenticates with an Access *service token*: it sends CF-Access-Client-Id /
CF-Access-Client-Secret, Cloudflare checks them at the edge and passes us a signed JWT whose
identity is in `common_name` (a person logging in through a browser gets `email` instead).
"""

from __future__ import annotations

import base64
import json
import time
from dataclasses import dataclass
from typing import Awaitable, Callable

import httpx
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa

CERT_TTL_S = 3600


def _b64url(part: str) -> bytes:
    return base64.urlsafe_b64decode(part + "=" * (-len(part) % 4))


def _jwk_to_key(k: dict) -> rsa.RSAPublicKey:
    n = int.from_bytes(_b64url(k["n"]), "big")
    e = int.from_bytes(_b64url(k["e"]), "big")
    return rsa.RSAPublicNumbers(e, n).public_key()


async def _fetch_certs(url: str) -> dict:
    async with httpx.AsyncClient(timeout=10) as c:
        r = await c.get(url)
        r.raise_for_status()
        return r.json()


@dataclass
class Result:
    ok: bool
    why: str = ""
    who: str = ""


class AccessVerifier:
    def __init__(self, team_domain: str, aud: str,
                 fetch_certs: Callable[[str], Awaitable[dict]] = _fetch_certs, clock=time.time):
        self.team, self.aud, self.fetch, self.clock = team_domain, aud, fetch_certs, clock
        self._keys: dict[str, rsa.RSAPublicKey] = {}
        self._at = 0.0

    async def _key(self, kid: str, force: bool) -> rsa.RSAPublicKey | None:
        if force or not self._keys or self.clock() - self._at > CERT_TTL_S:
            doc = await self.fetch(f"https://{self.team}/cdn-cgi/access/certs")
            self._keys = {k["kid"]: _jwk_to_key(k) for k in doc.get("keys", []) if k.get("kty") == "RSA"}
            self._at = self.clock()
        return self._keys.get(kid)

    async def verify(self, token: str | None) -> Result:
        if not token:
            return Result(False, "no token")
        parts = token.split(".")
        if len(parts) != 3:
            return Result(False, "malformed")
        try:
            header, payload = json.loads(_b64url(parts[0])), json.loads(_b64url(parts[1]))
            sig = _b64url(parts[2])
        except Exception:
            return Result(False, "malformed")
        if header.get("alg") != "RS256":
            return Result(False, "bad alg")
        try:
            key = await self._key(header.get("kid", ""), False) or await self._key(header.get("kid", ""), True)
        except Exception:
            return Result(False, "couldn't fetch Access keys")
        if key is None:
            return Result(False, "unknown key")
        try:
            key.verify(sig, f"{parts[0]}.{parts[1]}".encode(), padding.PKCS1v15(), hashes.SHA256())
        except InvalidSignature:
            return Result(False, "bad signature")
        auds = payload.get("aud") if isinstance(payload.get("aud"), list) else [payload.get("aud")]
        if self.aud not in auds:
            return Result(False, "wrong audience")
        if payload.get("iss") != f"https://{self.team}":
            return Result(False, "wrong issuer")
        now = int(self.clock())
        if not isinstance(payload.get("exp"), (int, float)) or payload["exp"] < now:
            return Result(False, "expired")
        if isinstance(payload.get("nbf"), (int, float)) and payload["nbf"] > now + 60:
            return Result(False, "not yet valid")
        return Result(True, who=payload.get("email") or payload.get("common_name") or "unknown")


def via_tunnel(headers, public_host: str) -> bool:
    """Did this request come through Cloudflare (the tunnel) rather than the home network?"""
    host = (headers.get("host") or "").lower().split(":")[0]
    return (bool(public_host) and host == public_host.lower()) or "cf-ray" in headers or "cf-connecting-ip" in headers


def token_from(headers) -> str | None:
    if headers.get("cf-access-jwt-assertion"):
        return headers["cf-access-jwt-assertion"]
    for part in (headers.get("cookie") or "").split(";"):
        k, _, v = part.strip().partition("=")
        if k == "CF_Authorization":
            return v
    return None
