"""FastAPI webhook endpoints (one per bot) + health check.

Telegram is configured with a per-bot secret token; each request must carry it
in the ``X-Telegram-Bot-Api-Secret-Token`` header or it is rejected. The admin
route is declared before the generic ``/webhook/{lang}`` so it always wins.
"""

from __future__ import annotations

from aiogram.types import Update
from fastapi import APIRouter, Header, HTTPException, Request
from sqlalchemy import text as sa_text

from app.db.engine import get_sessionmaker
from app.enums import Language

router = APIRouter()


@router.get("/health")
async def health(request: Request) -> dict:
    registry = request.app.state.registry
    db_ok = True
    try:
        async with get_sessionmaker()() as session:
            await session.execute(sa_text("SELECT 1"))
    except Exception:
        db_ok = False
    return {
        "status": "ok" if db_ok else "degraded",
        "db": db_ok,
        "active_languages": [lang.value for lang in registry.public_bots],
    }


@router.post("/webhook/admin")
async def admin_webhook(
    request: Request,
    x_telegram_bot_api_secret_token: str | None = Header(default=None),
) -> dict:
    registry = request.app.state.registry
    if x_telegram_bot_api_secret_token != registry.settings.admin_webhook_secret:
        raise HTTPException(status_code=403, detail="Invalid secret token")
    bot = registry.admin_bot
    update = Update.model_validate(await request.json(), context={"bot": bot})
    await registry.admin_dp.feed_webhook_update(bot, update)
    return {"ok": True}


@router.post("/webhook/{lang}")
async def public_webhook(
    lang: str,
    request: Request,
    x_telegram_bot_api_secret_token: str | None = Header(default=None),
) -> dict:
    registry = request.app.state.registry
    try:
        language = Language(lang.upper())
    except ValueError:
        raise HTTPException(status_code=404, detail="Unknown language")

    bot = registry.bot_for(language)
    if bot is None:
        raise HTTPException(status_code=404, detail="Language not active")
    if x_telegram_bot_api_secret_token != registry.settings.webhook_secret_for(language):
        raise HTTPException(status_code=403, detail="Invalid secret token")

    update = Update.model_validate(await request.json(), context={"bot": bot})
    await registry.public_dp.feed_webhook_update(bot, update)
    return {"ok": True}
