"""Builds and owns every Bot + Dispatcher and manages their webhooks.

Public bots (KZ/EN, later RU) share ONE dispatcher; language is injected per
update from the receiving bot's id. The admin bot has its own dispatcher + FSM
storage so admin updates never reach public handlers. ``bot_for`` lets the
broadcast service route messages through the right language bot.
"""

from __future__ import annotations

import logging

from aiogram import Bot, Dispatcher
from aiogram.fsm.storage.memory import MemoryStorage
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.bots.admin_handlers import admin_router
from app.bots.middlewares import DbSessionMiddleware, LanguageMiddleware
from app.bots.public_handlers import public_router
from app.bots.storage import DatabaseStorage
from app.config import Settings
from app.enums import Language

logger = logging.getLogger(__name__)


class BotRegistry:
    def __init__(
        self, settings: Settings, sessionmaker: async_sessionmaker[AsyncSession]
    ) -> None:
        self.settings = settings

        self.public_bots: dict[Language, Bot] = {
            lang: Bot(token) for lang, token in settings.bot_tokens.items()
        }
        self.admin_bot = Bot(settings.admin_bot_token)

        bot_id_to_language = {bot.id: lang for lang, bot in self.public_bots.items()}

        # Shared dispatcher for all public bots.
        self.public_dp = Dispatcher()
        self.public_dp.update.middleware(DbSessionMiddleware(sessionmaker))
        self.public_dp.update.middleware(LanguageMiddleware(bot_id_to_language))
        self.public_dp.include_router(public_router)

        # Dedicated dispatcher + persistent storage for the admin bot in prod.
        admin_storage = (
            DatabaseStorage() if settings.app_env == "prod" else MemoryStorage()
        )
        self.admin_dp = Dispatcher(storage=admin_storage)
        self.admin_dp.update.middleware(DbSessionMiddleware(sessionmaker))
        self.admin_dp.include_router(admin_router)
        self.admin_dp["registry"] = self  # injected into admin handlers

    def bot_for(self, language: Language) -> Bot | None:
        return self.public_bots.get(language)

    def all_bots(self) -> list[Bot]:
        return [*self.public_bots.values(), self.admin_bot]

    async def set_webhooks(self) -> None:
        base = self.settings.base_url
        for lang, bot in self.public_bots.items():
            url = f"{base}/webhook/{lang.value}"
            await bot.set_webhook(
                url,
                secret_token=self.settings.webhook_secret_for(lang),
                allowed_updates=["message"],
                drop_pending_updates=True,
            )
            logger.info("Webhook set for %s bot -> %s", lang.value, url)
        admin_url = f"{base}/webhook/admin"
        await self.admin_bot.set_webhook(
            admin_url,
            secret_token=self.settings.admin_webhook_secret,
            allowed_updates=["message", "callback_query"],
            drop_pending_updates=True,
        )
        logger.info("Webhook set for admin bot -> %s", admin_url)

    async def delete_webhooks(self) -> None:
        for bot in self.all_bots():
            try:
                await bot.delete_webhook()
            except Exception:
                logger.warning("Failed to delete webhook for a bot", exc_info=True)

    async def close(self) -> None:
        try:
            await self.admin_dp.storage.close()
        except Exception:
            logger.warning("Failed to close admin FSM storage", exc_info=True)
        for bot in self.all_bots():
            try:
                await bot.session.close()
            except Exception:
                logger.warning("Failed to close a bot session", exc_info=True)
