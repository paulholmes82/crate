"""ntfy notifications (no-op when not configured)."""

from __future__ import annotations

import logging

import httpx

log = logging.getLogger(__name__)


class Notifier:
    def __init__(self, url: str, topic: str, token: str = "", http: httpx.AsyncClient | None = None):
        self.url, self.topic, self.token = url.rstrip("/"), topic, token
        self.http = http or httpx.AsyncClient(timeout=15)

    async def send(self, title: str, message: str, tags: list[str] | None = None,
                   click: str | None = None, priority: int = 3) -> None:
        if not self.url:
            return
        body = {"topic": self.topic, "title": title, "message": message,
                "tags": tags or [], "priority": priority}
        if click:
            body["click"] = click
        headers = {"Authorization": f"Bearer {self.token}"} if self.token else {}
        try:
            await self.http.post(self.url, json=body, headers=headers)
        except httpx.HTTPError as e:
            log.warning("ntfy failed: %s", e)
