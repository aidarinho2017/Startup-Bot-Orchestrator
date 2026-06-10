"""aiogram update-level middlewares: DB session + language injection."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from aiogram import BaseMiddleware
from aiogram.types import TelegramObject
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.enums import Language


class DbSessionMiddleware(BaseMiddleware):
    """Open one DB session per update; commit on success, rollback on error."""

    def __init__(self, sessionmaker: async_sessionmaker[AsyncSession]) -> None:
        self.sessionmaker = sessionmaker

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        async with self.sessionmaker() as session:
            data["session"] = session
            try:
                result = await handler(event, data)
                await session.commit()
                return result
            except Exception:
                await session.rollback()
                raise


class LanguageMiddleware(BaseMiddleware):
    """Inject ``language`` based on which (public) bot received the update."""

    def __init__(self, bot_id_to_language: dict[int, Language]) -> None:
        self.bot_id_to_language = bot_id_to_language

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        bot = data.get("bot")
        if bot is not None:
            language = self.bot_id_to_language.get(bot.id)
            if language is not None:
                data["language"] = language
        return await handler(event, data)
