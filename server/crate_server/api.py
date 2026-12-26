"""REST API: what the Android app, ntfy links and scripts talk to. The endpoints are in routes/."""

from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse

from .access import AccessVerifier, token_from, via_tunnel
from .config import Settings
from .routes import albums, devices, library, picks, plex, requests
from .routes.common import W, auth
from .services import attach_services, background_loops, build_worker
from .worker import Worker

log = logging.getLogger(__name__)


def create_app(settings: Settings | None = None, worker: Worker | None = None, start_worker: bool = True,
               access: AccessVerifier | None = None) -> FastAPI:
    s = settings or Settings()
    if s.public_host and not (s.access_team_domain and s.access_aud):
        # Fail closed: never serve the public hostname without the Access check.
        raise RuntimeError("CRATE_PUBLIC_HOST is set but CRATE_ACCESS_TEAM_DOMAIN / CRATE_ACCESS_AUD are not")
    if access is None and s.access_team_domain and s.access_aud:
        access = AccessVerifier(s.access_team_domain, s.access_aud)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.worker = worker or build_worker(s)
        attach_services(app.state.worker, s)
        tasks = [asyncio.create_task(loop) for loop in background_loops(app.state.worker, s, start_worker)]
        yield
        for t in tasks:
            t.cancel()

    app = FastAPI(title="crate", lifespan=lifespan)
    app.state.settings = s

    @app.middleware("http")
    async def cloudflare_access(request: Request, call_next):
        """Through the tunnel, a valid Access token is required on top of the API token."""
        if via_tunnel(request.headers, s.public_host):
            if access is None:
                return JSONResponse({"detail": "Remote access isn't set up on this server"}, status_code=403)
            r = await access.verify(token_from(request.headers))
            if not r.ok:
                log.warning("refused a request through the tunnel: %s", r.why)
                return JSONResponse({"detail": f"Cloudflare Access check failed ({r.why})"}, status_code=403)
        return await call_next(request)

    @app.get("/health")
    def health():
        return {"ok": True}

    @app.get("/status", dependencies=[Depends(auth)])
    async def status(w: Worker = Depends(W)):
        """Soulseek, the drives, Plex, the Mac's memory and Crate's own, each ok / warn / bad / unknown."""
        return await w.status.report()

    for router in (albums.router, requests.router, devices.router, picks.router, plex.router, plex.webhook,
                   library.router):
        app.include_router(router)
    return app


def main() -> None:
    import uvicorn
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    s = Settings()
    uvicorn.run(create_app(s), host="0.0.0.0", port=s.port)


if __name__ == "__main__":
    main()
