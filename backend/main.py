"""FastAPI application entrypoint for Dellivery NDR Rescue."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from backend.config import get_settings
from backend.database import SessionLocal, init_db
from backend.models import Conversation
from backend.routers.api import router as ops_router
from backend.routers.eval_hooks import router as eval_router
from backend.safety import PIIRedactingFilter
from backend.seed import _seed_async

# Attach PII redaction filter to root logger so zero phone/email enters logs
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
)
for handler in logging.getLogger().handlers:
    handler.addFilter(PIIRedactingFilter())

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    settings = get_settings()
    init_db()
    if settings.auto_seed_on_startup:
        db = SessionLocal()
        try:
            if db.query(Conversation).count() == 0:
                logger.info("Empty database detected; seeding sample NDR conversations...")
                await _seed_async(db, limit=24)
        except Exception as exc:
            logger.warning("Startup seed skipped: %s", exc)
        finally:
            db.close()
    yield


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        description="Multilingual AI NDR Rescue agent with resilient TMS integration, PII safety, and Ops Console API.",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.include_router(ops_router)
    app.include_router(eval_router)

    @app.get("/")
    def root():
        return {
            "service": settings.app_name,
            "version": settings.app_version,
            "docs": "/docs",
            "health": "/api/health",
        }

    return app


app = create_app()
