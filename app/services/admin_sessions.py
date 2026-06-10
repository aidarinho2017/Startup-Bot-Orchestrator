"""Persistent admin authentication sessions."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import AdminSession


def _now() -> datetime:
    return datetime.now(timezone.utc)


async def is_authenticated(session: AsyncSession, admin_id: int) -> bool:
    now = _now()
    await session.execute(delete(AdminSession).where(AdminSession.expires_at <= now))
    result = await session.execute(
        select(AdminSession.admin_id).where(
            AdminSession.admin_id == admin_id,
            AdminSession.expires_at > now,
        )
    )
    return result.scalar_one_or_none() is not None


async def mark_authenticated(
    session: AsyncSession, admin_id: int, *, ttl_minutes: int
) -> None:
    expires_at = _now() + timedelta(minutes=ttl_minutes)
    stmt = pg_insert(AdminSession).values(admin_id=admin_id, expires_at=expires_at)
    await session.execute(
        stmt.on_conflict_do_update(
            index_elements=["admin_id"],
            set_={"expires_at": stmt.excluded.expires_at, "updated_at": func.now()},
        )
    )
