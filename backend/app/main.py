from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from app.api import router
from app.db import init_db
from app.kafka_bus import ensure_topics
from app.orchestrator import Orchestrator
from app.security import SecurityHeadersMiddleware, redact
from app.settings import Settings
from app.supervisor import Supervisor

log = logging.getLogger("crashproof")
DIST = Path(__file__).resolve().parents[2] / "frontend" / "dist"


class _Redact(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = redact(record.msg, limit=None)
        return True


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings.from_env()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
        logging.getLogger().addFilter(_Redact())
        init_db(settings)
        supervisor = None
        orchestrator = None
        try:
            ensure_topics(settings)
        except Exception:
            log.exception("Kafka topics are not ready yet")
        if settings.workers_enabled:
            orchestrator = Orchestrator(settings)
            orchestrator.start()
            app.state.orchestrator = orchestrator
            supervisor = Supervisor(settings)
            supervisor.start()
            app.state.supervisor = supervisor
        yield
        if supervisor is not None:
            supervisor.stop()
            app.state.supervisor = None
        if orchestrator is not None:
            orchestrator.stop()
            app.state.orchestrator = None

    app = FastAPI(title="Crashproof", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    if settings.cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=list(settings.cors_origins),
            allow_credentials=False,
            allow_methods=["GET", "POST"],
            allow_headers=["Content-Type"],
        )
    app.add_middleware(SecurityHeadersMiddleware)
    app.state.settings = settings
    from app.security import RateLimiter

    app.state.limiter = RateLimiter(settings.rate_limit, settings.rate_window_seconds)
    app.state.supervisor = None
    app.state.orchestrator = None
    app.include_router(router)

    @app.exception_handler(RequestValidationError)
    async def validation_error(_request: Request, exc: RequestValidationError):
        parts: list[str] = []
        for err in exc.errors():
            loc = ".".join(str(item) for item in err.get("loc", []) if item != "body")
            message = err.get("msg", "invalid")
            parts.append(f"{loc}: {message}" if loc else str(message))
        return JSONResponse({"detail": "; ".join(parts) or "Invalid request"}, status_code=422)

    if DIST.exists():
        app.mount("/", StaticFiles(directory=DIST, html=True), name="frontend")
    else:

        @app.get("/")
        def frontend_missing():
            return JSONResponse(
                {"detail": "Frontend is not built yet. From the repo root run ./scripts/demo.sh"},
                status_code=503,
            )

    return app


app = create_app()
