"""Thin async client for slskd's REST API (v0)."""

from __future__ import annotations

import asyncio
import time
from urllib.parse import quote

import httpx


class SlskdError(Exception):
    pass


class Slskd:
    def __init__(self, base_url: str, api_key: str, client: httpx.AsyncClient | None = None):
        self.http = client or httpx.AsyncClient(timeout=30)
        self.base = base_url.rstrip("/") + "/api/v0"
        self.headers = {"X-API-Key": api_key} if api_key else {}

    async def _req(self, method: str, path: str, **kw) -> httpx.Response:
        r = await self.http.request(method, self.base + path, headers=self.headers, **kw)
        if r.status_code >= 400:
            raise SlskdError(f"{method} {path} -> {r.status_code}: {r.text[:200]}")
        return r

    async def connected(self) -> bool:
        """Is slskd logged in to the Soulseek network? False when the internet (or Soulseek) is down, and when
        slskd itself can't be reached."""
        try:
            s = (await self._req("GET", "/server")).json()
        except (SlskdError, httpx.HTTPError, ValueError):
            return False
        return bool(s.get("isLoggedIn")) or "LoggedIn" in str(s.get("state", ""))

    async def search(self, text: str, timeout_s: int = 45) -> list[dict]:
        """Run a search and return its responses (one per user)."""
        r = await self._req("POST", "/searches", json={
            "searchText": text,
            "searchTimeout": timeout_s * 1000,
            "responseLimit": 250,
            "fileLimit": 20000,
            "filterResponses": True,
            "minimumResponseFileCount": 1,
        })
        sid = r.json()["id"]
        deadline = time.monotonic() + timeout_s + 30
        while time.monotonic() < deadline:
            s = (await self._req("GET", f"/searches/{sid}")).json()
            if s.get("isComplete") or str(s.get("state", "")).startswith("Completed"):
                break
            await asyncio.sleep(2)
        responses = (await self._req("GET", f"/searches/{sid}/responses")).json()
        try:
            await self._req("DELETE", f"/searches/{sid}")
        except (SlskdError, httpx.HTTPError):
            pass
        return responses

    async def enqueue(self, username: str, files: list[tuple[str, int]]) -> None:
        await self._req("POST", f"/transfers/downloads/{quote(username, safe='')}",
                        json=[{"filename": f, "size": s} for f, s in files])

    async def user_downloads(self, username: str) -> list[dict]:
        """All download transfers from one user, flattened."""
        try:
            r = await self._req("GET", f"/transfers/downloads/{quote(username, safe='')}")
        except SlskdError as e:
            if "-> 404" in str(e):
                return []
            raise
        data = r.json()
        return [f for d in data.get("directories", []) for f in d.get("files", [])]

    async def cancel(self, username: str, transfer_id: str, remove: bool = True) -> None:
        try:
            await self._req("DELETE", f"/transfers/downloads/{quote(username, safe='')}/{transfer_id}",
                            params={"remove": str(remove).lower()})
        except SlskdError:
            pass  # already gone

    async def close(self) -> None:
        await self.http.aclose()
