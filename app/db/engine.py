"""Async SQLAlchemy engine + session helpers.

The engine and sessionmaker are created lazily so that importing this module
(e.g. from Alembic) does not require a live DB connection. Handlers get a
session via the aiogram ``DbSessionMiddleware``; background code (broadcast,
seeding) uses ``session_scope``.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy.engine import URL, make_url
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool

from app.config import get_settings

_engine: AsyncEngine | None = None
_sessionmaker: async_sessionmaker[AsyncSession] | None = None


def _database_url_for_engine(raw_url: str, *, prod: bool) -> URL:
    if raw_url.startswith("postgresql://"):
        raw_url = raw_url.replace("postgresql://", "postgresql+asyncpg://", 1)
    url = make_url(raw_url)
    if prod and url.drivername == "postgresql+asyncpg":
        url = url.update_query_dict({"prepared_statement_cache_size": "0"})
    return url


def get_engine() -> AsyncEngine:
    global _engine
    if _engine is None:
        settings = get_settings()
        kwargs: dict = {"pool_pre_ping": True}
        if settings.app_env == "prod":
            kwargs["poolclass"] = NullPool
            kwargs["connect_args"] = {"statement_cache_size": 0}
        url = _database_url_for_engine(
            settings.database_url, prod=settings.app_env == "prod"
        )
        _engine = create_async_engine(url, **kwargs)
    return _engine


def get_sessionmaker() -> async_sessionmaker[AsyncSession]:
    global _sessionmaker
    if _sessionmaker is None:
        _sessionmaker = async_sessionmaker(get_engine(), expire_on_commit=False)
    return _sessionmaker


@asynccontextmanager
async def session_scope() -> AsyncIterator[AsyncSession]:
    """Session that commits on success and rolls back on error."""
    async with get_sessionmaker()() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise


async def dispose_engine() -> None:
    global _engine, _sessionmaker
    if _engine is not None:
        await _engine.dispose()
    _engine = None
    _sessionmaker = None
