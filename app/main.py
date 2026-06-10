"""FastAPI application entry point.

Lifespan: create engine, (dev) create tables, seed defaults, build the bot
registry and set webhooks. On shutdown: delete webhooks, close bot sessions,
dispose the engine.

Run with: ``uvicorn app.main:app --host 0.0.0.0 --port 8000``
"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.bots.registry import BotRegistry
from app.config import get_settings
from app.db import models  # noqa: F401  (register models on Base.metadata)
from app.db.base import Base
from app.db.engine import dispose_engine, get_engine, get_sessionmaker, session_scope
from app.routers.webhooks import router as webhook_router
from app.seed import seed_defaults

logging.basicConfig(
    level=logging.INFO, format="%(asctime)s %(levelname)s [%(name)s] %(message)s"
)
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    logging.getLogger().setLevel(settings.log_level.upper())

    if not settings.bot_tokens:
        logger.warning(
            "No active language bots configured (check ACTIVE_LANGUAGES + tokens)."
        )

    engine = get_engine()
    sessionmaker = get_sessionmaker()

    # Dev convenience: create tables without running Alembic. Prod uses migrations.
    if settings.app_env == "dev":
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        logger.info("Dev mode: ensured tables exist (create_all).")

    async with session_scope() as session:
        await seed_defaults(session)
    logger.info("Default content seeded (idempotent).")

    registry = BotRegistry(settings, sessionmaker)
    app.state.registry = registry
    await registry.set_webhooks()
    logger.info(
        "Started. Active language bots: %s",
        ", ".join(lang.value for lang in registry.public_bots) or "(none)",
    )

    try:
        yield
    finally:
        await registry.delete_webhooks()
        await registry.close()
        await dispose_engine()
        logger.info("Shutdown complete: webhooks removed, sessions closed.")


app = FastAPI(title="Startup Bot Orchestrator", lifespan=lifespan)
app.include_router(webhook_router)
