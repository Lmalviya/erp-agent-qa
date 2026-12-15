"""Factory for a mock ERP microservice: FastAPI app + tracing + logs + admin API."""
from __future__ import annotations

import logging
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass

from fastapi import FastAPI
from fastapi.responses import JSONResponse

from mock_erp.common.db import ServiceDB
from mock_erp.common.settings import DB_SERVICES, Settings
from mock_erp.common.telemetry import fastapi_app_kwargs, get_logger, init_tracing, install_server_middleware


@dataclass
class ServiceContext:
    name: str
    settings: Settings
    db: ServiceDB | None
    log: logging.Logger

    def peer_url(self, service: str) -> str:
        return self.settings.url(service)


def create_service(name: str, title: str) -> tuple[FastAPI, ServiceContext]:
    settings = Settings.from_env()
    settings.ensure_dirs()
    db = (
        ServiceDB(name, settings.db_path(name), settings.snapshot_path(name))
        if name in DB_SERVICES
        else None
    )
    log = get_logger(name, settings.log_path(name))
    ctx = ServiceContext(name=name, settings=settings, db=db, log=log)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        init_tracing(f"erp-{name}", settings.collector_url)
        if db is not None:
            db.build_baseline()
            db.restore_baseline()  # every boot starts from the golden baseline
        log.info("service started", extra={"fields": {"port": settings.port(name)}})
        yield

    app = FastAPI(title=title, lifespan=lifespan, **fastapi_app_kwargs())
    install_server_middleware(app, name)

    @app.get("/health")
    def health():
        return {"service": name, "status": "ok"}

    @app.post("/admin/reset")
    def admin_reset():
        """Restore the baseline snapshot. Instant, deterministic, id-counters included."""
        t0 = time.perf_counter()
        if db is not None:
            db.restore_baseline()
        return {"service": name, "reset": True, "elapsed_ms": round((time.perf_counter() - t0) * 1000, 3)}

    @app.exception_handler(LookupError)
    async def _not_found(_req, exc: LookupError):
        return JSONResponse(status_code=404, content={"error": "not_found", "detail": str(exc)})

    return app, ctx
