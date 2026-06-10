"""User persistence: upsert on every interaction, stats, broadcast audiences."""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import User
from app.enums import Language, UserStatus


@dataclass(frozen=True)
class BroadcastRecipient:
    telegram_id: int
    username: str | None
    language: Language


async def upsert_user(
    session: AsyncSession,
    *,
    telegram_id: int,
    language: Language,
    username: str | None,
    first_name: str | None,
) -> None:
    """Insert a user or refresh an existing one for this (telegram_id, language).

    Called on /start AND on every message, so ``last_activity`` always advances
    and a returning user is flipped back to active (they clearly un-blocked).
    """
    stmt = pg_insert(User).values(
        telegram_id=telegram_id,
        language=language,
        username=username,
        first_name=first_name,
    )
    stmt = stmt.on_conflict_do_update(
        constraint="uq_users_telegram_language",
        set_={
            "username": stmt.excluded.username,
            "first_name": stmt.excluded.first_name,
            "last_activity": func.now(),
            "status": UserStatus.ACTIVE,
        },
    )
    await session.execute(stmt)


async def mark_blocked(
    session: AsyncSession, *, telegram_id: int, language: Language
) -> None:
    await session.execute(
        User.__table__.update()
        .where(User.telegram_id == telegram_id, User.language == language)
        .values(status=UserStatus.BLOCKED)
    )


async def get_stats(session: AsyncSession) -> dict:
    """Return total users and per-language counts (all statuses)."""
    rows = await session.execute(
        select(User.language, func.count()).group_by(User.language)
    )
    by_language = {lang: 0 for lang in Language}
    for language, count in rows.all():
        by_language[language] = count
    return {"total": sum(by_language.values()), "by_language": by_language}


async def count_active(session: AsyncSession, language: Language) -> int:
    result = await session.execute(
        select(func.count()).where(
            User.language == language, User.status == UserStatus.ACTIVE
        )
    )
    return int(result.scalar_one())


async def list_active_ids(session: AsyncSession, language: Language) -> list[int]:
    """Telegram ids of active users for a language (broadcast targets)."""
    recipients = await list_active_recipients(session, language)
    return [recipient.telegram_id for recipient in recipients]


async def list_active_recipients(
    session: AsyncSession, language: Language, *, limit: int | None = None
) -> list[BroadcastRecipient]:
    """Active broadcast recipients with enough identity for delivery logs."""
    stmt = (
        select(User.telegram_id, User.username)
        .where(User.language == language, User.status == UserStatus.ACTIVE)
        .order_by(User.first_seen.asc(), User.id.asc())
    )
    if limit is not None:
        stmt = stmt.limit(limit)

    result = await session.execute(stmt)
    return [
        BroadcastRecipient(telegram_id=row[0], username=row[1], language=language)
        for row in result.all()
    ]
