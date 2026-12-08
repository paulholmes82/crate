"""The Cloudflare Access second lock: tunnel requests need a valid Access JWT; LAN requests don't."""

import asyncio
import base64
import json
import time

import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from fastapi.testclient import TestClient

from crate_server import db as D
from crate_server.access import AccessVerifier
from crate_server.api import create_app
from crate_server.config import Settings
from crate_server.worker import Worker

TEAM, AUD = "team.cloudflareaccess.com", "aud-123"


def b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


class Keys:
    def __init__(self):
        self.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        pub = self.key.public_key().public_numbers()
        self.jwks = {"keys": [{"kty": "RSA", "kid": "k1", "alg": "RS256",
                               "n": b64(pub.n.to_bytes((pub.n.bit_length() + 7) // 8, "big")),
                               "e": b64(pub.e.to_bytes(3, "big"))}]}
        self.fetches = 0

    async def fetch(self, url):
        assert url == f"https://{TEAM}/cdn-cgi/access/certs"
        self.fetches += 1
        return self.jwks

    def token(self, signer=None, kid="k1", **claims):
        payload = {"aud": [AUD], "iss": f"https://{TEAM}", "exp": int(time.time()) + 600,
                   "common_name": "phone.access"} | claims
        head = b64(json.dumps({"alg": "RS256", "kid": kid}).encode())
        body = b64(json.dumps(payload).encode())
        sig = (signer or self.key).sign(f"{head}.{body}".encode(), padding.PKCS1v15(), hashes.SHA256())
        return f"{head}.{body}.{b64(sig)}"


def test_verifier_accepts_only_good_tokens():
    k = Keys()
    v = AccessVerifier(TEAM, AUD, fetch_certs=k.fetch)
    run = lambda t: asyncio.run(v.verify(t))
    good = run(k.token())
    assert good.ok and good.who == "phone.access"
    other = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    assert run(k.token(signer=other)).why == "bad signature"
    assert run(k.token(aud=["someone-else"])).why == "wrong audience"
    assert run(k.token(iss="https://evil.example")).why == "wrong issuer"
    assert run(k.token(exp=int(time.time()) - 5)).why == "expired"
    assert run(k.token(kid="nope")).why == "unknown key"
    assert run(None).why == "no token"
    assert run("a.b").why == "malformed"
    assert k.fetches >= 1


def app_with(keys, **settings):
    s = Settings(db_path=":memory:", api_token="t", public_host="crate.example.xyz",
                 access_team_domain=TEAM, access_aud=AUD, **settings)
    w = Worker(s, D.DB(":memory:"), None, None, None, None)
    return TestClient(create_app(s, worker=w, start_worker=False,
                                 access=AccessVerifier(TEAM, AUD, fetch_certs=keys.fetch)))


def test_tunnel_requests_need_an_access_token_lan_requests_dont():
    k = Keys()
    with app_with(k) as c:
        auth = {"Authorization": "Bearer t"}
        # Home network: the API token is enough
        assert c.get("/requests", headers=auth).status_code == 200
        # Through the tunnel without an Access token: refused, even with the API token
        r = c.get("/requests", headers=auth | {"Host": "crate.example.xyz"})
        assert r.status_code == 403 and "Access" in r.json()["detail"]
        assert c.get("/requests", headers=auth | {"cf-ray": "abc"}).status_code == 403
        # With a valid Access token: allowed, and the API token is still required
        jwt = {"Host": "crate.example.xyz", "Cf-Access-Jwt-Assertion": k.token()}
        assert c.get("/requests", headers=auth | jwt).status_code == 200
        assert c.get("/requests", headers=jwt).status_code == 401
        # A forged token is refused
        forged = k.token(signer=rsa.generate_private_key(public_exponent=65537, key_size=2048))
        assert c.get("/requests", headers=auth | {"Host": "crate.example.xyz",
                                                   "Cf-Access-Jwt-Assertion": forged}).status_code == 403


def test_refuses_to_start_with_public_host_but_no_access_settings():
    with pytest.raises(RuntimeError):
        create_app(Settings(db_path=":memory:", public_host="crate.example.xyz"), start_worker=False)


def test_tunnel_requests_refused_when_access_isnt_configured():
    s = Settings(db_path=":memory:", api_token="t")
    w = Worker(s, D.DB(":memory:"), None, None, None, None)
    with TestClient(create_app(s, worker=w, start_worker=False)) as c:
        assert c.get("/requests", headers={"Authorization": "Bearer t", "cf-connecting-ip": "1.2.3.4"}).status_code == 403
