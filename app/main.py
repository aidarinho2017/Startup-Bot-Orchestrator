"""FastAPI application entry point.

Lifespan: create engine, (dev) create tables, optionally seed defaults, and
build the bot registry. Production webhook registration is handled by an
explicit deployment script so serverless shutdowns cannot unregister Telegram.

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

    if settings.should_seed_on_startup:
        async with session_scope() as session:
            await seed_defaults(session)
        logger.info("Default content seeded (idempotent).")
    else:
        logger.info("Startup seeding disabled; run python -m app.seed after migrations.")

    registry = BotRegistry(settings, sessionmaker)
    app.state.registry = registry
    if settings.should_manage_webhooks_on_startup:
        await registry.set_webhooks()
    else:
        logger.info("Startup webhook management disabled.")
    logger.info(
        "Started. Active language bots: %s",
        ", ".join(lang.value for lang in registry.public_bots) or "(none)",
    )

    try:
        yield
    finally:
        if settings.should_manage_webhooks_on_startup:
            await registry.delete_webhooks()
        await registry.close()
        await dispose_engine()
        logger.info("Shutdown complete: sessions closed.")


app = FastAPI(title="Startup Bot Orchestrator", lifespan=lifespan)
app.include_router(webhook_router)
