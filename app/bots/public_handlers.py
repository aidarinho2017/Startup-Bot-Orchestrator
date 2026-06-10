"""Public bot handlers (shared by KZ/EN, language injected per update).

- /start: register user + send welcome (+ link block).
- text <= threshold chars: template reply (+ link block).
- text > threshold chars: short AI reply (+ link block), template on AI failure.
Any other content type: register + nudge to the assistants.
"""

from __future__ import annotations

import logging

from aiogram import F, Router
from aiogram.exceptions import TelegramForbiddenError
from aiogram.filters import CommandStart
from aiogram.types import Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.enums import Language
from app.services import ai
from app.services import content as content_service
from app.services import users

logger = logging.getLogger(__name__)

public_router = Router(name="public")


async def _register(message: Message, session: AsyncSession, language: Language) -> None:
    user = message.from_user
    await users.upsert_user(
        session,
        telegram_id=user.id,
        language=language,
        username=user.username,
        first_name=user.first_name,
    )


async def _safe_reply(
    message: Message, text: str, session: AsyncSession, language: Language
) -> None:
    try:
        await message.answer(text)
    except TelegramForbiddenError:
        await users.mark_blocked(
            session, telegram_id=message.from_user.id, language=language
        )
    except Exception:
        logger.exception("Failed to reply to user %s", message.from_user.id)


@public_router.message(CommandStart())
async def handle_start(message: Message, session: AsyncSession, language: Language) -> None:
    await _register(message, session, language)
    bundle = await content_service.get_bundle(session, language)
    text = content_service.assemble_message(bundle.welcome_text, bundle)
    await _safe_reply(message, text, session, language)


@public_router.message(F.text)
async def handle_text(message: Message, session: AsyncSession, language: Language) -> None:
    await _register(message, session, language)
    bundle = await content_service.get_bundle(session, language)
    incoming = message.text or ""

    if len(incoming) <= get_settings().long_message_threshold:
        body = bundle.template_text
    else:
        body = await ai.generate_body(bundle.gpt_system_prompt, incoming)
        if not body:
            body = bundle.template_text  # AI failed/timed out -> always reply

    await _safe_reply(message, content_service.assemble_message(body, bundle), session, language)


@public_router.message()
async def handle_other(message: Message, session: AsyncSession, language: Language) -> None:
    # Non-text content (photo/sticker/etc.): register and send the template.
    await _register(message, session, language)
    bundle = await content_service.get_bundle(session, language)
    await _safe_reply(
        message,
        content_service.assemble_message(bundle.template_text, bundle),
        session,
        language,
    )
